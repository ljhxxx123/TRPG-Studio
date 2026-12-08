import tempfile
import unittest
from pathlib import Path

from server.engine import public_turn
from server.store import Store


class TurnTimingTests(unittest.TestCase):
    def test_only_public_timing_is_projected_for_completed_story_turns(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "game.sqlite3")
            try:
                def save(request_id, mode, time, resolution, **extra):
                    record = {
                        "request_id": request_id, "mode": mode, "text": "", "rolls": [], "bubbles": [],
                        "post_state": {"scene": {"time": time, "private_note": "隐藏记录"}},
                        "resolution": resolution, **extra,
                    }
                    store.reserve(record)
                    store.finish(record)
                    return record["id"]

                end_time = "初秋第 2 日 · 00:00:06"
                resolution = {"elapsed_seconds": 6, "time_reason": "完成一个战斗轮", "private_note": "隐藏裁决"}
                timed = save("timed", "ic", end_time, resolution)
                zero = save("zero", "ic", end_time, {"elapsed_seconds": 0})
                vague = save("vague", "ic", "拜访家宅", resolution)
                legacy = save("legacy", "ic", "拜访家宅", {})
                ooc = save("ooc", "ooc", end_time, resolution)
                malformed = save("malformed", "ic", end_time, {"elapsed_seconds": True})

                calibrated = save("calibrated", "ic", end_time, resolution, timing={
                    "elapsed_seconds": 0, "reason": "同时进行", "end_time": end_time, "private_note": "隐藏记录"})
                bad_override = save("bad-override", "ic", end_time, resolution, timing={"elapsed_seconds": False})
                visible = {record["id"]: public_turn(record) for record in store.records(include_timing=True)}
                self.assertEqual(visible[timed]["timing"], {
                    "elapsed_seconds": 6, "reason": "完成一个战斗轮", "end_time": end_time,
                })
                self.assertEqual(visible[calibrated]["timing"], {
                    "elapsed_seconds": 0, "reason": "同时进行", "end_time": end_time})
                self.assertEqual(visible[bad_override]["timing"], visible[timed]["timing"])
                self.assertEqual(visible[zero]["timing"], {"elapsed_seconds": 0, "end_time": end_time})
                self.assertEqual(visible[vague]["timing"], {"elapsed_seconds": 6, "reason": "完成一个战斗轮"})
                for turn_id in (legacy, ooc, malformed):
                    self.assertNotIn("timing", visible[turn_id])
                self.assertNotIn("resolution", visible[timed])
                self.assertNotIn("post_state", visible[timed])
                self.assertTrue(all("timing" not in record for record in store.records(before=ooc)))
            finally:
                store.close()
