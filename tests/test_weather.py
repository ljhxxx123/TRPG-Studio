import unittest

from server.mechanics import MechanicsOutputError, apply_mechanics, is_missing_weather
from server.runners import Runner


class WeatherTests(unittest.TestCase):
    def test_recognizes_placeholders_and_concrete_weather(self):
        for value in (None, 0, [], "", "   ", "北区天气未记录", "天气未知", "未说明", "未提及", "未明确",
                      "暂无", "无记录", "待定", "无天气", "不详", "天气UNKNOWN", "unrecorded", "N/A", "none", "TBD"):
            with self.subTest(value=value):
                self.assertTrue(is_missing_weather(value))
        for value in ("海面浓雾", "秋夜微凉，薄雾轻笼", "微雨微凉", "晴朗微风", "阴雨连绵"):
            with self.subTest(value=value):
                self.assertFalse(is_missing_weather(value))

    def test_rejects_explicit_placeholder_even_with_valid_starting_weather(self):
        state = {"party": [], "scene": {"weather": "海面浓雾"}}
        for value in ("", "北区天气未记录", None):
            with self.subTest(value=value), self.assertRaises(MechanicsOutputError) as caught:
                apply_mechanics(state, {"changes": [{"path": ["scene", "weather"], "value": value}]})
            error, = caught.exception.diagnostics
            self.assertEqual((error["code"], error["path"], error["change_index"]),
                             ("invalid_weather", ["scene", "weather"], 0))
            self.assertEqual(state["scene"]["weather"], "海面浓雾")

    def test_missing_weather_requires_a_concrete_patch(self):
        for scene in ({"weather": "北区天气未记录"}, {"weather": None}, {"location": "北区"}, {"time": "清晨"}):
            state = {"scene": scene, "party": []}
            with self.subTest(scene=scene), self.assertRaises(MechanicsOutputError) as caught:
                apply_mechanics(state, {"changes": []})
            error, = caught.exception.diagnostics
            self.assertEqual((error["code"], error["path"]), ("missing_weather", ["scene", "weather"]))
            updated = apply_mechanics(state, {"changes": [{"path": ["scene", "weather"], "value": "微雨微凉"}]})
            self.assertEqual(updated["scene"]["weather"], "微雨微凉")

    def test_no_weather_patch_needed_for_known_weather_or_minimal_fixture(self):
        for scene in ({"weather": "海面浓雾"}, {}, {"enemies": []}):
            state = {"party": [], "scene": scene, "inventory": []}
            with self.subTest(scene=scene):
                self.assertEqual(apply_mechanics(state, {"changes": []}), state)

    def test_saved_rulings_can_replay_before_next_adjudication(self):
        state = {"scene": {"location": "北区"}, "party": []}
        self.assertEqual(apply_mechanics(state, {}, replay_saved=True), state)
        ruling = {"changes": [{"path": ["scene", "weather"], "value": "北区天气未记录"}]}
        replayed = apply_mechanics(state, ruling, replay_saved=True)
        with self.assertRaises(MechanicsOutputError) as caught:
            apply_mechanics(replayed, {"changes": []})
        self.assertEqual(caught.exception.diagnostics[0]["code"], "missing_weather")


class MockWeatherTests(unittest.IsolatedAsyncioTestCase):
    async def test_mock_fills_weather_once_during_in_character_play(self):
        runner = Runner("mock")
        state = {"party": [], "scene": {"location": "旧码头", "weather": "暂无"}}
        action = {"mode": "ic", "text": "四下张望"}
        ooc = await runner.resolve(state, {}, {**action, "mode": "ooc"}, [])
        self.assertEqual(ooc["changes"], [])
        ruling = await runner.resolve(state, {}, action, [])
        updated = apply_mechanics(state, ruling, fresh=True)
        self.assertFalse(is_missing_weather(updated["scene"]["weather"]))
        following = await runner.resolve(updated, {}, action, [])
        self.assertEqual(following["changes"], [])
