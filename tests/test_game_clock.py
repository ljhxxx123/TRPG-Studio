import unittest

from server.game_clock import advance_time
from server.mechanics import MechanicsOutputError, apply_mechanics
from server.runners import MockRunner


class ClockTests(unittest.TestCase):
    def test_time_addition_preserves_seconds_and_does_not_guess_old_labels(self):
        self.assertEqual(advance_time("初秋第 5 日 · 07:30", 3661), "初秋第 5 日 · 08:31:01")
        self.assertEqual(advance_time("初秋第 5 日 · 08:31:01", 59), "初秋第 5 日 · 08:32")
        self.assertEqual(advance_time("初秋第 5 日 · 23:59:59", 86401), "初秋第 7 日 · 00:00")
        for old_time in ("22:47", "初秋第 5 日 · 清晨", "初秋第 5 日 · 25:20"):
            with self.subTest(old_time=old_time):
                self.assertEqual(advance_time(old_time, 3600), old_time)

    def test_old_ruling_replays_and_timed_ruling_uses_pre_state(self):
        state = {"party": [], "scene": {"time": "初秋第 5 日 · 07:30", "weather": "薄雾微凉"}}
        legacy = {"changes": [{"path": ["scene", "time"], "value": "夜晚"}]}
        self.assertEqual(apply_mechanics(state, legacy)["scene"]["time"], "夜晚")
        timed = {**legacy, "elapsed_seconds": 60, "time_reason": "清点装备"}
        self.assertEqual(apply_mechanics(state, timed)["scene"]["time"], "初秋第 5 日 · 07:31")
        self.assertEqual(state["scene"]["time"], "初秋第 5 日 · 07:30")

    def test_new_rulings_require_valid_duration_and_reason(self):
        state = {"party": [], "scene": {"time": "初秋第 5 日 · 07:30", "weather": "薄雾微凉"}}
        for fields in ({}, {"elapsed_seconds": True, "time_reason": "清点装备"},
                       {"elapsed_seconds": 1.0, "time_reason": "清点装备"},
                       {"elapsed_seconds": 0, "time_reason": "   "}):
            with self.subTest(fields=fields), self.assertRaises(MechanicsOutputError):
                apply_mechanics(state, fields, fresh=True)


class MockClockTests(unittest.IsolatedAsyncioTestCase):
    async def test_mock_resolves_different_durations_and_parallel_activity(self):
        runner = MockRunner()
        cases = (
            ("我问他是谁。", 15),
            ("等待十分钟，同时由斐梧抄录一小时。", 3600),
            ("等待十分钟，然后抄录半小时。", 2400),
            ("从码头区步行去海滨区。", 900),
            ("对方说昨天等了2小时。", 15),
            ("我问他要等2小时吗？", 15),
        )
        for text, elapsed in cases:
            with self.subTest(text=text):
                ruling = await runner.resolve({"scene": {}}, {}, {"mode": "ic", "text": text}, [])
                self.assertEqual(ruling["elapsed_seconds"], elapsed)
                self.assertTrue(ruling["time_reason"])
        combat = await runner.resolve({"scene": {"in_combat": True}}, {},
                                      {"mode": "ic", "text": "两人一起攻击。"}, [])
        self.assertEqual(combat["elapsed_seconds"], 6)
