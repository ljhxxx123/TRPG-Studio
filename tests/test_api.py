import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from server.campaign import load_campaign
from server.main import app


ROUTE = "ws://127.0.0.1/ws/waterdeep-tidebell"


def receive_until(ws, kind):
    for _ in range(250):
        event = ws.receive_json()
        if event["type"] == "error":
            raise AssertionError(event)
        if event["type"] == kind:
            return event
    raise AssertionError(f"Did not receive {kind}")


class EndToEndTests(unittest.TestCase):
    def test_shutdown_acknowledges_and_requests_graceful_exit(self):
        origin = "http://127.0.0.1"
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict("os.environ", {"TRPG_MODE": "mock", "TRPG_DATA_ROOT": folder, "TRPG_DB_PATH": ""}),
            patch.object(app.state, "managed_exit", create=True) as stop,
            TestClient(app, base_url=origin, client=("127.0.0.1", 50000)) as client,
        ):
            generation = client.get("/api/app/status").json()["generation"]
            response = client.post("/api/app/shutdown", json={}, headers={"Origin": origin})
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json(), {"action": "shutdown", "generation": generation})
            stop.assert_called_once_with("shutdown")

    def test_lifecycle_commands_are_same_origin_and_idempotent(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {
            "TRPG_MODE": "mock", "TRPG_DATA_ROOT": folder, "TRPG_DB_PATH": "",
        }), TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
            good_origin = {"Origin": "http://127.0.0.1"}
            status = client.get("/api/app/status")
            generation = status.json()["generation"]
            self.assertEqual(status.headers["cache-control"], "no-store")
            self.assertFalse(status.json()["restart_supported"])
            self.assertEqual(client.post("/api/app/restart", json={}, headers=good_origin).status_code, 409)
            with patch.object(app.state, "managed_exit", create=True) as stop:
                route = "/api/app/restart"
                self.assertTrue(client.get("/api/app/status").json()["restart_supported"])
                self.assertEqual(client.post(route, json={}).status_code, 403)
                self.assertEqual(client.post(route, json={}, headers={"Origin": "https://other.example"}).status_code, 403)
                self.assertEqual(client.post(route, headers=good_origin).status_code, 415)
                remote = TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.1", 50000))
                self.assertEqual(remote.post(route, json={}, headers=good_origin).status_code, 403)
                stop.assert_not_called()
                for _ in range(2):
                    response = client.post(route, json={}, headers=good_origin)
                    self.assertEqual(response.status_code, 202)
                    self.assertEqual(response.json(), {"action": "restart", "generation": generation})
                self.assertEqual(client.get("/api/app/status").json()["action"], "restart")
                self.assertEqual(client.post("/api/app/shutdown", json={}, headers=good_origin).status_code, 409)
                stop.assert_called_once_with("restart")

    def test_mock_campaign_and_reopen_without_source(self):
        with tempfile.TemporaryDirectory() as folder:
            assets = Path(folder, "assets")
            static_assets = next(route.app for route in app.routes if getattr(route, "path", "") == "/assets")
            self.enterContext(patch.dict("os.environ", {"TRPG_MODE": "mock",
                                                       "TRPG_DB_PATH": str(Path(folder, "game.sqlite3"))}))
            self.enterContext(patch("server.main.load_campaign", partial(load_campaign, media_dir=assets)))
            self.enterContext(patch("server.media.MEDIA_DIR", assets))
            self.enterContext(patch.object(static_assets, "directory", assets))
            self.enterContext(patch.object(static_assets, "all_directories", [assets]))
            with TestClient(app, base_url="http://127.0.0.1") as client:
                baseline = client.get("/api/state").json()
                self.assertIn("06:20", baseline["state"]["scene"]["time"])
                self.assertTrue(baseline["turns"][0]["bubbles"][0]["text"])
                self.assertEqual(baseline["assets"]["status"], "offline")
                self.assertEqual(baseline["assets"]["avatars"], {})
                with client.websocket_connect(ROUTE) as ws:
                    self.assertEqual(receive_until(ws, "init_state")["mode"], "mock")
                    self.assertEqual(baseline["director_mode"], "smooth")
                    ws.send_json({"type": "switch_director_mode", "director_mode": "proactive"})
                    self.assertEqual(receive_until(ws, "init_state")["director_mode"], "proactive")
                    self.assertEqual(baseline["canon_mode"], "strict")
                    self.assertEqual(baseline["canon_modes"], ["strict", "sandbox"])
                    ws.send_json({"type": "switch_canon_mode", "canon_mode": "invalid"})
                    self.assertEqual(ws.receive_json()["message"], "未知考据模式。")
                    ws.send_json({"type": "switch_canon_mode", "canon_mode": "sandbox"})
                    self.assertEqual(receive_until(ws, "init_state")["canon_mode"], "sandbox")
                    ws.send_json({"type": "manual_roll", "formula": "1d1+2"})
                    self.assertEqual(receive_until(ws, "manual_roll_result")["rolls"][0]["total"], 3)
                    ws.send_json({"type": "player_action", "mode": "ic", "text": "我调查潮尺",
                                  "request_id": "smoke-1"})
                    turn = receive_until(ws, "turn_saved")["turn"]
                    self.assertGreaterEqual(len(turn["bubbles"]), 2)
                    self.assertGreater(turn["timing"]["elapsed_seconds"], 0)
                    self.assertEqual(turn["timing"]["end_time"], client.get("/api/state").json()["state"]["scene"]["time"])
                    ws.send_json({"type": "regenerate_narrative", "turn_id": turn["id"]})
                    regenerated = receive_until(ws, "turn_saved")["turn"]
                    self.assertEqual([r["formula"] for r in regenerated["rolls"]], [r["formula"] for r in turn["rolls"]])
                    self.assertEqual(regenerated["id"], turn["id"])
                    self.assertEqual(regenerated["timing"], turn["timing"])
                export = client.get("/api/export")
                self.assertTrue(export.headers["content-type"].startswith("text/markdown"))
                self.assertIn("我调查潮尺", export.text)
            with patch("server.main.load_campaign", side_effect=AssertionError("Unexpected source reread")):
                with TestClient(app, base_url="http://127.0.0.1") as client, client.websocket_connect(ROUTE) as ws:
                    state = receive_until(ws, "init_state")
                    self.assertEqual(state["canon_mode"], "sandbox")
                    self.assertEqual(state["director_mode"], "proactive")
                    self.assertEqual(state["turns"][-1]["request_id"], "smoke-1")
                    self.assertEqual(state["turns"][-1]["timing"], turn["timing"])
                    ws.send_json({"type": "rewind_turn", "target_turn_id": 0})
                    self.assertEqual(receive_until(ws, "init_state")["state"], baseline["state"])
