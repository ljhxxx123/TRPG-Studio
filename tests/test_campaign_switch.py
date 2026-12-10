import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from server.main import CAMPAIGN, app, exclusive_server


class CampaignSwitchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"TRPG_DATA_ROOT": str(self.root), "TRPG_MODE": "mock"}))
        os.environ.pop("TRPG_DB_PATH", None)
        self.sessions = self.enterContext(ExitStack())
        self.client = self.sessions.enter_context(self.session())

    def session(self):
        return TestClient(app, base_url="http://127.0.0.1")

    def create(self, kind, value):
        response = self.client.post("/api/library/" + kind, json=value)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def switch(self, target, expected=None):
        payload = {"id": target}
        if expected:
            payload["campaign_id"] = expected
        return self.client.post("/api/campaigns/switch", json=payload)

    def test_switch_broadcast_reopen_rules_party_and_isolated_assets(self):
        rule = self.create("rulesets", {"id": "mist", "name": "迷雾", "rules_contract": "检定投两骰。"})
        actor = self.create("characters", {"id": "mage", "name": "灯塔学徒", "class_id": "wizard",
                                            "attributes": {"INT": 16}, "spellbook": [{"name": "照明", "level": 1}]})
        self.create("campaigns", {"id": "harbor", "name": "雾港", "scene": {"location": "高塔"}})
        original = self.client.get("/api/state").json()["state"]
        with self.client.websocket_connect("ws://127.0.0.1/ws/" + CAMPAIGN) as ws:
            self.assertEqual(ws.receive_json()["campaign"]["id"], CAMPAIGN)
            result = self.switch("harbor", CAMPAIGN)
            self.assertEqual(result.status_code, 200, result.text)
            snapshot = ws.receive_json()
            self.assertEqual(snapshot["type"], "init_state")
            self.assertEqual(snapshot["campaign"]["id"], "harbor")
            self.assertEqual(snapshot["map"]["world"]["title"], "雾港")
            self.assertEqual([pin["name"] for pin in snapshot["map"]["world"]["pins"]], ["高塔"])
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        with self.assertRaises(WebSocketDisconnect), self.client.websocket_connect("ws://127.0.0.1/ws/" + CAMPAIGN):
            pass
        self.assertEqual(self.client.post("/api/campaigns/party", json={"id": actor["id"], "campaign_id": CAMPAIGN}).status_code, 409)
        with self.client.websocket_connect("ws://127.0.0.1/ws/harbor") as ws:
            ws.receive_json()
            self.assertEqual(self.client.post("/api/campaigns/ruleset", json={"id": rule["id"]}).status_code, 200)
            self.assertEqual(ws.receive_json()["campaign"]["ruleset_id"], "mist")
            self.assertEqual(self.client.post("/api/campaigns/party", json={"id": "mage"}).status_code, 201)
            state = ws.receive_json()
            self.assertEqual(state["state"]["party"][0]["spellcasting_type"], "prepared")
            self.assertIn("mage", state["progression"])
            self.assertEqual(self.client.post("/api/campaigns/party", json={"id": "mage"}).status_code, 409)
            ws.send_json({"type": "player_action", "mode": "ic", "text": "查看灯塔。", "request_id": "only-harbor"})
            while True:
                event = ws.receive_json()
                self.assertNotEqual(event["type"], "error", event)
                if event["type"] == "turn_saved":
                    break
        export = self.client.get("/api/export")
        self.assertIn("filename*=UTF-8''%E9%9B%BE%E6%B8%AF.md", export.headers["content-disposition"])
        self.assertIn("# 雾港", export.text)
        asset = self.root / "campaigns/harbor/assets/map.png"
        asset.write_bytes(b"isolated")
        self.assertEqual(self.client.get("/campaign-assets/harbor/map.png").content, b"isolated")
        self.assertEqual(self.client.get("/campaign-assets/harbor/%2e%2e%2fseed.json").status_code, 404)
        self.assertEqual(self.switch(CAMPAIGN).json()["state"], original)
        self.assertNotIn("only-harbor", self.client.get("/api/export").text)
        state = self.switch("harbor").json()
        self.assertEqual(state["turns"][-1]["request_id"], "only-harbor")
        self.assertEqual(state["state"]["ruleset_id"], rule["id"])
        self.sessions.close()
        with self.session() as reopened:
            state = reopened.get("/api/state").json()
            self.assertEqual(state["campaign"]["id"], "harbor")
            self.assertEqual(state["campaign"]["ruleset_id"], "mist")
            self.assertEqual(state["turns"][-1]["request_id"], "only-harbor")
        self.assertFalse(list(self.root.rglob("studio.sqlite3")))

    def test_switch_conflicts_preserve_active_store_and_lock(self):
        self.create("campaigns", {"id": "locked", "name": "测试"})
        path = self.root / "campaigns/locked/studio.mock.sqlite3"
        with exclusive_server(path):
            self.assertEqual(self.switch("locked").status_code, 409)
            self.assertEqual(self.client.get("/api/state").json()["campaign"]["id"], CAMPAIGN)
        with patch.object(app.state.engine, "busy", return_value=True):
            self.assertEqual(self.switch("locked").status_code, 409)
            self.assertEqual(self.client.post("/api/campaigns/party", json={"character": {"name": "甲"}}).status_code, 409)
        self.assertEqual(self.switch("../outside").status_code, 422)
        duplicate = self.client.post("/api/library/campaigns", json={"id": CAMPAIGN, "name": "替换"})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self.switch("locked").status_code, 200)
        with exclusive_server(self.root / "campaigns" / CAMPAIGN / path.name):
            self.assertEqual(self.switch(CAMPAIGN).status_code, 409)

    def test_settings_endpoint_validates_and_updates_active_components(self):
        settings = self.client.get("/api/settings/models").json()
        self.assertEqual(set(settings), {"agents", "model_roles", "probes"})
        self.assertEqual(set(settings["model_roles"]), {"prep", "state", "narration", "map", "image"})
        state_binding = settings["model_roles"]["state"].copy()
        settings["model_roles"]["prep"]["model"] = "local-test-model"
        settings["model_roles"]["map"]["model"] = "local-map-model"
        runner, media = app.state.engine.runner, app.state.engine.media
        with patch.object(runner, "update_settings", wraps=runner.update_settings) as update_runner, \
                patch.object(media, "update_settings", wraps=media.update_settings) as update_media:
            response = self.client.put("/api/settings/models", json=settings)
            self.assertEqual(response.status_code, 200, response.text)
            updated_roles = response.json()["model_roles"]
            self.assertEqual(updated_roles["state"], state_binding)
            self.assertEqual(updated_roles["map"]["model"], "local-map-model")
            self.assertEqual(update_runner.call_count, 1)
            self.assertEqual(update_media.call_count, 1)
        stored = (self.root / "config.yaml").read_bytes()
        self.assertIn(b"local-test-model", stored)
        self.assertIn(b"local-map-model", stored)
        settings["model_roles"]["prep"]["agent"] = "undefined"
        self.assertEqual(self.client.put("/api/settings/models", json=settings).status_code, 422)
        self.assertEqual(self.client.put("/api/settings/models", json=settings,
                                        headers={"Origin": "https://elsewhere.test"}).status_code, 403)
        self.assertEqual((self.root / "config.yaml").read_bytes(), stored)
