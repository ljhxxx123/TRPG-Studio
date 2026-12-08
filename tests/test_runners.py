import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image

from server.campaign import load_campaign
from server.dice import roll
from server.media import MediaManager
from server.mechanics import MechanicsOutputError
from server.narration_context import (cast_candidates, fact_candidates, narration_bundle,
                                      reference_candidates, selection_snapshot)
from server.runners import PLAN_SCHEMA, Runner, RunnerError
from server.script import ScriptParser


def bubbles(chunks):
    parser = ScriptParser({"斐梧·铜刻": "fenwick"}, player={"id": "luten", "name": "露弦·桥音"})
    events = []
    for chunk in chunks:
        events.extend(parser.feed(chunk))
    events.extend(parser.finish())
    output = {}
    for item in events:
        if item["type"] == "bubble_start":
            output[item["bubble_id"]] = [item["speaker_id"], ""]
        if item["type"] == "bubble_delta":
            output[item["bubble_id"]][1] += item["delta"]
    return list(output.values())


class AutomaticRollPlanTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runner = Runner("real")
        self.runner.codex.ask = AsyncMock()
        self.state, _ = load_campaign()
        self.action = {"mode": "ic", "text": "展开调查"}

    @staticmethod
    def check(actor_id, kind, check="", **fields):
        return {"label": "任意显示文字", "actor_id": actor_id, "kind": kind, "check": check,
                "die": "1d20", "adjustment": 0, "condition": "", "formula": "", **fields}

    async def plan(self, *items, context=None):
        self.runner.codex.ask.return_value = {
            "rolls": items, "worldbook": ["INDEX.md"], "narration_queries": ["  旧约  "],
        }
        return await self.runner.plan(self.state, {} if context is None else context, self.action)

    async def test_real_planner_materializes_saved_bonuses(self):
        context = {}
        rolls = await self.plan(
            self.check("fenwick", "skill", "调查"),
            self.check("tarka", "ability", "STR"),
            self.check("luten", "skill", "说服"),
            self.check("luten", "skill", "游说", die="adv"),
            self.check("luten", "skill", "察觉"),
            self.check("tarka", "skill", "潜行", die="dis"),
            self.check("luten", "ability", "敏捷"),
            self.check("luten", "initiative"),
            self.check("fenwick", "save", "INT", die="adv"),
            self.check("tarka", "save", "DEX", adjustment=-2),
            self.check("fenwick", "skill", "历史", condition="工匠学识"),
            self.check("fenwick", "skill", "历史"),
            self.check("luten", "spell_attack"),
            self.check("tarka", "weapon_attack", "战斧", adjustment=2),
            self.check("luten", "ability", "STR"),
            context=context,
        )
        self.assertEqual([die["formula"] for die in rolls], [
            "1d20+5", "1d20+3", "1d20+5", "adv+5", "1d20+3", "dis+1", "1d20+3",
            "1d20+3", "adv+5", "1d20-1", "1d20+7", "1d20+5", "1d20+5", "1d20+7", "1d20",
        ])
        self.assertTrue(all(die["label"] == "任意显示文字" for die in rolls))
        self.assertEqual(context, {"worldbook_requested": ["INDEX.md"], "narration_queries": ["旧约"]})
        prompt, schema = self.runner.codex.ask.call_args.args
        self.assertIs(schema, PLAN_SCHEMA)
        self.assertIn('"skill_bonuses"', prompt)
        self.assertIn('"id":"fenwick"', prompt)

    async def test_uses_saved_value_and_rejects_missing_bonus(self):
        fenwick = next(actor for actor in self.state["party"] if actor["id"] == "fenwick")
        fenwick["skill_bonuses"]["调查"] = 8
        inquiry = self.check("fenwick", "skill", "调查", die="adv", adjustment=-1)
        self.assertEqual((await self.plan(inquiry))[0]["formula"], "adv+7")
        del fenwick["skill_bonuses"]["调查"]
        with self.assertRaisesRegex(RunnerError, "缺少角色 fenwick 的存档加值"):
            await self.plan(inquiry)
        with self.assertRaisesRegex(RunnerError, "找不到队伍角色"):
            await self.plan(self.check("unknown", "skill", "调查"))
        with self.assertRaisesRegex(RunnerError, "无效条件"):
            await self.plan(self.check("luten", "skill", "历史", condition="工匠学识"))
        with self.assertRaisesRegex(RunnerError, "临时加值无效"):
            await self.plan(self.check("luten", "skill", "说服", adjustment=True))

    async def test_free_dice_and_legacy_plan_payload(self):
        items = [
            self.check("", "free", die="", formula="5d8"),
            self.check("", "free", die="", formula="dis-2"),
            {"label": "旧式规划", "formula": "1D20+4"},
        ]
        self.assertEqual([die["formula"] for die in await self.plan(*items)], [
            "5d8", "dis-2", "1d20+4",
        ])

    async def test_free_dice_reject_structured_fields(self):
        free = self.check("", "free", die="", formula="1d20")
        for field, value in {
            "actor_id": "fenwick", "check": "调查", "die": "adv",
            "condition": "工匠学识", "adjustment": 2,
        }.items():
            with self.subTest(field=field):
                with self.assertRaisesRegex(RunnerError, "自由骰不能同时提供"):
                    await self.plan(free | {field: value})

    async def test_mock_and_ooc(self):
        mock = Runner("mock")
        for text, formula in [
            ("审问走私者", "1d20+5"),
            ("我调查木箱", "1d20+1"),
            ("斐梧调查木箱", "1d20+5"),
            ("让斐梧来调查", "1d20+5"),
            ("斐梧进行智力（调查）检定", "1d20+5"),
            ("露弦调查，斐梧协助", "1d20+1"),
            ("在斐梧协助下，我调查", "1d20+1"),
            ("斐梧协助我调查", "1d20+1"),
            ("塔珂做力量检定", "1d20+3"),
            ("露弦做察觉检定，有优势", "adv+3"),
            ("斐梧做历史检定，使用工匠学识", "1d20+7"),
        ]:
            with self.subTest(text=text):
                result = await mock.plan(self.state, {}, {"mode": "ic", "text": text})
                self.assertEqual(result[0]["formula"], formula)
        action = {"mode": "ooc", "text": "怎么用工匠学识做历史检定？"}
        self.assertEqual(await mock.plan(self.state, {}, action), [])
        self.assertEqual(await self.runner.plan(self.state, {}, action), [])
        self.runner.codex.ask.assert_not_awaited()


class ScriptTests(unittest.TestCase):
    def test_boundaries_and_canonical_names(self):
        text = ("石阶很滑。\r\n\r\n有人在等。\r\n"
                "@luten|露弦·桥音\r\n玩家内容不能显示。\r\n"
                "@clockmaker|斐梧·铜刻\r\n“等等。”\r\n"
                "@DM\r\n雾中传来一声水响。")
        expected = [["dm", "石阶很滑。\n\n有人在等。"], ["fenwick", "“等等。”"],
                    ["dm", "雾中传来一声水响。"]]
        self.assertEqual(bubbles([text]), expected)
        self.assertEqual(bubbles(text), expected)
        for i in range(len(text) + 1):
            self.assertEqual(bubbles([text[:i], text[i:]]), expected)

    def test_inline_dm_prefix_preserves_the_current_speaker(self):
        text = ("@DM 石阶很滑。\r\n"
                "@fenwick|斐梧·铜刻\r\n@dm： “等等。”正文里的 @DM 保留。\r\n"
                "@DM \r\n雾中传来一声水响。")
        expected = [["dm", "石阶很滑。"], ["fenwick", "“等等。”正文里的 @DM 保留。"],
                    ["dm", "雾中传来一声水响。"]]
        self.assertEqual(bubbles([text]), expected)
        self.assertEqual(bubbles(text), expected)

    def test_inline_dm_prefix_does_not_buffer_the_body(self):
        parser = ScriptParser()
        self.assertEqual(parser.feed("@D"), [])
        self.assertEqual(parser.feed("M "), [])
        self.assertEqual(parser.feed("目前")[-1]["delta"], "目前")

    def test_prose_is_emitted_before_line_ends(self):
        parser = ScriptParser()
        self.assertEqual(parser.feed("目前"), [
            {"type": "bubble_start", "bubble_id": "b1", "speaker_id": "dm", "speaker_name": "地下城主"},
            {"type": "bubble_delta", "bubble_id": "b1", "delta": "目前"},
        ])


class DiceTests(unittest.TestCase):
    def test_advantage_and_disadvantage(self):
        with patch("server.dice._RNG.randint", side_effect=[1, 20, 17, 1]):
            advantaged = roll("adv+5", "侦查")
            disadvantaged = roll("dis-1")
        self.assertEqual((advantaged["label"], advantaged["total"], advantaged["critical"]),
                         ("侦查", 25, "success"))
        self.assertEqual((disadvantaged["total"], disadvantaged["critical"]), (0, "fail"))

    def test_normal_roll_and_validation(self):
        with patch("server.dice._RNG.randint", side_effect=[6, 5, 7, 4, 6]):
            self.assertEqual(roll("5d8")["total"], 28)
        with self.assertRaises(ValueError):
            roll("1d20 + 1d8")


class ImageTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_avatar_cache_and_forced_replacement(self):
        view = {"scene": {}, "party": [{"id": "fenwick", "name": "斐梧", "appearance": "铜边眼镜"}]}
        calls, events = [], []

        async def event(value):
            events.append(value)

        async def generate(group, key, prompt):
            await asyncio.sleep(0.02)
            calls.append(prompt)
            image = io.BytesIO()
            Image.new("RGB", (350, 300), "red").save(image, "PNG")
            manager._commit_image(group, key, image.getvalue())

        with tempfile.TemporaryDirectory() as directory:
            manager = MediaManager(event)
            manager.root = Path(directory)
            with patch.object(manager, "_generate", side_effect=generate):
                await asyncio.gather(manager.ensure(view, {"fenwick"}, ensure_maps=False),
                                     manager.ensure(view, {"fenwick"}, ensure_maps=False))
                self.assertEqual(len(calls), 1)
                first = manager.view(view)["avatars"]["fenwick"]
                await manager.ensure(view, {"fenwick"}, ensure_maps=False)
                self.assertEqual(len(calls), 1)
                await manager.ensure(view, {"fenwick"}, force_avatar="fenwick")
                second = manager.view(view)["avatars"]["fenwick"]
                self.assertNotEqual(first, second)
                self.assertTrue((Path(directory) / "avatars" / "fenwick_original.png").is_file())
                original = manager.view(view)["avatar_originals"]["fenwick"]
                self.assertIn("/fenwick_original.png?", original)
                self.assertEqual(events[-1]["original_url"], original)
                with Image.open(Path(directory) / "avatars" / "fenwick.webp") as file:
                    self.assertEqual(file.size, (256, 256))
                self.assertEqual(events[-1]["url"], second)

    async def test_legacy_api_provider_uses_cli_and_offline_does_not_generate(self):
        state = {"scene": {"visual_key": "pier"}, "party": []}
        received = []

        async def capture(event):
            received.append(event)

        for offline, expected in ((False, "ready"), (True, "disabled")):
            with self.subTest(offline=offline), tempfile.TemporaryDirectory() as directory:
                with patch.dict("os.environ", {"TRPG_IMAGE_PROVIDER": "api"}, clear=True):
                    manager = MediaManager(capture, offline=offline)
                manager.root = Path(directory)
                with patch.object(manager, "_generate_codex", new=AsyncMock(return_value=b"image")) as generate:
                    with patch.object(manager, "_commit_image"):
                        await manager.ensure(state, set(), force_background=True)
                self.assertEqual(generate.await_count, int(not offline))
                self.assertEqual(manager.view(state)["status"], expected)
                if offline:
                    self.assertEqual(received[-1]["status"], expected)


class ResolutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runner = Runner("real")
        self.state = {"party": [{"hp": 17, "max_hp": 19}],
                      "scene": {"evidence": ["existing"], "visual_key": "pier"},
                      "inventory": []}
        self.action = {"mode": "ic", "text": "Record the new clue."}
        self.protocol = {"elapsed_seconds": 6, "time_reason": "检查", "revealed_facts": [],
                         "hard_constraints": [], "narration_selection": {
                             "participant_ids": [], "fact_ids": [], "episode_ids": [], "voice_ids": []}}
        self.rolls = [{"label": "Perception", "formula": "1d20+3", "rolls": [13],
                       "modifier": 3, "total": 16}]

    async def test_repair_prompt_carries_locked_rolls_and_diagnostics(self):
        path = ["scene", "evidence", 1]
        feedback = {"attempt": 1, "previous_candidate": {"changes": [{"path": path}]},
                    "previous_presentation": {"summary": "Previously found clue", "mechanical_outcome": "Found."},
                    "diagnostics": [{"change_index": 0, "path": path, "code": "bad_path",
                                     "reason": "Replace whole list", "expected": "list[str]"}]}
        response = {**self.protocol, "summary": "Previously found clue", "mechanical_outcome": "Found.", "visual_key": None,
                    "changes": [{"path": ["scene", "evidence"], "value_json": '["existing","new"]'}]}
        with patch.object(self.runner.codex, "ask", new=AsyncMock(return_value=response)) as ask:
            result = await self.runner.resolve(self.state, {"mechanics_repair": feedback},
                                               self.action, self.rolls)
        prompt = ask.call_args.args[0]
        bundle = json.loads(prompt.split("以下是本次所需的资料（JSON）\n", 1)[1])
        self.assertEqual(bundle["mechanics_repair"], feedback)
        self.assertEqual(bundle["authoritative_rolls"], self.rolls)
        self.assertIn("editable_mechanics", bundle)
        self.assertIn("scene.evidence", prompt)
        self.assertEqual(result["changes"], [{"path": ["scene", "evidence"],
                                              "value": ["existing", "new"]}])

    async def test_malformed_patch_keeps_valid_entries_for_repair(self):
        response = {**self.protocol, "summary": "summary", "mechanical_outcome": "success", "visual_key": None,
                    "changes": [
                        {"path": ["party", 0, "hp"], "value_json": "18"},
                        {"path": ["scene", "evidence"], "value_json": "not JSON" + "x" * 2000},
                        {"path": ["scene", "round"], "value_json": "1e999"},
                    ]}
        with patch.object(self.runner.codex, "ask", new=AsyncMock(return_value=response)):
            with self.assertRaises(MechanicsOutputError) as caught:
                await self.runner.resolve(self.state, {}, self.action, self.rolls)
        self.assertEqual([item["change_index"] for item in caught.exception.diagnostics], [1, 2])
        self.assertEqual(caught.exception.candidate["changes"][0],
                         {"path": ["party", 0, "hp"], "value": 18})
        invalid = caught.exception.candidate["changes"][1]
        self.assertEqual(invalid["path"], ["scene", "evidence"])
        self.assertEqual(len(invalid["value_json"]), 1000)
        self.assertTrue(invalid["value_json"].startswith("not JSON"))

    async def test_invalid_patch_shapes_use_structured_diagnostics(self):
        response = {**self.protocol, "summary": "summary", "mechanical_outcome": "success", "visual_key": None,
                    "changes": [None, {"path": "scene.evidence", "value_json": []}]}
        with patch.object(self.runner.codex, "ask", new=AsyncMock(return_value=response)):
            with self.assertRaises(MechanicsOutputError) as caught:
                await self.runner.resolve(self.state, {}, self.action, self.rolls)
        self.assertEqual([item["code"] for item in caught.exception.diagnostics],
                         ["invalid_change_shape", "invalid_path", "invalid_value_json"])
        self.assertNotIn("value_json", caught.exception.candidate["changes"][1])

    async def test_inspection_uses_targeted_sources_and_delivers_facts_and_limits(self):
        action = {"mode": "ic", "text": "查看箱子里的东西"}
        docs = {"current_scene": "- 码头处的木箱原来封好。\n- 露弦的装备一览。",
                "clues": "- 待查问题：箱内究竟是旧浮标还是废铜铃？\n- 明早核查钟声。",
                "npcs": "Unrelated NPC spoilers"}
        response = {**self.protocol, "summary": "找到一排短铁管", "mechanical_outcome": "查验成立",
                    "revealed_facts": ["木箱里躺着一排短铁管。"], "hard_constraints": ["其余木箱保持密封"],
                    "visual_key": None,
                    "changes": [{"path": ["scene", "evidence"], "value_json": '["existing","short tubes"]'}]}
        with patch.object(self.runner.codex, "ask", new=AsyncMock(return_value=response)) as ask:
            result = await self.runner.resolve(self.state, {"private": {"documents": docs}}, action, [])
            current = self.state | {"clues": [{"title": "箱子", "text": "货箱里是短铁管。"}]}
            await self.runner.resolve(current, {"private": {"documents": docs}}, action, [])
        prompt = ask.call_args_list[0].args[0]
        bundle = json.loads(prompt.split("以下是本次所需的资料（JSON）\n", 1)[1])
        self.assertEqual(bundle["historical_inspection_references"], {
            "current_scene": ["- 码头处的木箱原来封好。"],
            "clues": ["- 待查问题：箱内究竟是旧浮标还是废铜铃？"],
        })
        self.assertEqual(result["revealed_facts"], ["木箱里躺着一排短铁管。"])
        self.assertEqual(result["hard_constraints"], ["其余木箱保持密封"])
        self.assertIn("真实阻碍", prompt)
        current_prompt = ask.call_args_list[1].args[0]
        current_bundle = json.loads(current_prompt.split("以下是本次所需的资料（JSON）\n", 1)[1])
        self.assertEqual(current_bundle["historical_inspection_references"], {
            "current_scene": ["- 码头处的木箱原来封好。"],
        })
        self.assertEqual(current_bundle["state"]["clues"], current["clues"])
        self.assertNotIn("旧浮标", current_prompt)

    async def test_real_resolution_requires_typed_boundaries_and_selection(self):
        valid = {**self.protocol, "summary": "裁决", "mechanical_outcome": "行动成立", "changes": [], "visual_key": None}
        for field, value in (("mechanical_outcome", None), ("revealed_facts", "错误"),
                             ("hard_constraints", [1]), ("elapsed_seconds", True), ("narration_selection", None)):
            with self.subTest(field=field), patch.object(self.runner.codex, "ask", new=AsyncMock(return_value=valid | {field: value})):
                with self.assertRaises(MechanicsOutputError) as caught:
                    await self.runner.resolve(self.state, {}, self.action, self.rolls)
                self.assertEqual(caught.exception.diagnostics[0]["path"][0], field)

    async def test_ooc_bypasses_repair_payload(self):
        with patch.object(self.runner.codex, "ask", new=AsyncMock(return_value={"summary": "rules"})) as ask:
            result = await self.runner.resolve(self.state, {"mechanics_repair": {"attempt": 1}},
                                               {"mode": "ooc", "text": "Rules?"}, [])
        self.assertEqual(result, {"summary": "rules", "changes": []})
        self.assertNotIn("mechanics_repair", ask.call_args.args[0])

    async def test_ooc_current_time_uses_saved_clock_and_mixed_question_uses_model(self):
        state = {"scene": {"time": "初秋第 5 日 · 13:08:09", "description": "太阳还没升起"}}
        with patch.object(self.runner.codex, "ask", new=AsyncMock(return_value={"summary": "rules"})) as ask:
            current = await self.runner.resolve(state, {}, {"mode": "ooc", "text": "现在是几点？"}, [])
            ask.assert_not_called()
            self.assertEqual(current, {"summary": "现在是初秋第 5 日 · 13:08:09。", "changes": []})
            await self.runner.resolve(state, {}, {"mode": "ooc", "text": "现在几点？短休要多久？"}, [])
        self.assertIn("以 state.scene.time 为准", ask.call_args.args[0])

    async def test_reconcile_only_receives_public_archive_fields_and_current_evidence(self):
        state = {
            "quests": [], "party": [{"id": "luten", "name": "露弦", "hp": 19}],
            "npcs": [{"id": "mei", "name": "梅", "notes": "约定守门", "private_note": "密谋"}],
            "scene": {"prisoners": [{"id": "lin", "name": "林", "hp": 3}], "secret": "秘密地图"},
        }
        context = {
            "private": {"summary": "私有摘要"}, "memory": ["旧记忆"],
            "resolution": {"summary": "梅在守门。", "hard_constraints": ["不得擅自通过大门。"]},
        }
        bubbles = [{"speaker_id": "dm", "name": "地下城主", "text": "梅在守门。"}]
        with patch.object(self.runner.codex, "ask", new=AsyncMock(return_value={})) as ask:
            await self.runner.reconcile(state, context, {"mode": "ic"}, bubbles)
        prompt, schema = ask.call_args.args
        source = json.loads(prompt.split("以下是本轮公开资料（JSON）\n", 1)[1])
        self.assertEqual(source["state"]["npcs"], [{"id": "mei", "name": "梅", "notes": "约定守门"}])
        self.assertEqual(source["scene_cast"], [{"id": "lin", "name": "林"}])
        self.assertEqual(source["bubbles"], bubbles)
        self.assertEqual(source["authoritative_resolution"]["hard_constraints"], ["不得擅自通过大门。"])
        self.assertNotIn("ruling_quote", str(schema))
        self.assertNotIn("私有摘要", prompt)
        self.assertNotIn("旧记忆", prompt)
        self.assertNotIn("秘密地图", prompt)
        self.assertIn("world_updates", schema["properties"])
        self.assertIn("factions_updates", schema["properties"])


class NarrationContextTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "party": [{"id": "luten", "name": "露弦·桥音"}, {"id": "tarka", "name": "塔珂·石梁", "role": "战士"}],
            "npcs": [{"id": f"speaker_{i}", "name": "角色" + str(i)} for i in range(6)],
            "scene": {"location": "栈桥", "evidence": ["潮位表"], "description": "风灯照着栈板。"},
            "inventory": ["PRIVATE PACK CONTENT"],
        }
        self.action = {"mode": "ic", "text": "问问塔珂，港口开市答应的蓝旗和约定还算数吗？"}
        self.context = {
            "preset": "default",
            "private": {
                "logs": {
                    "log_01_t1_3.md": (
                        "=== [Turn 1 | USER (露弦) | 2026-12-06] ===\n"
                        "我答应港口开市留蓝旗。\n第二句也是当场说的。\n"
                        "=== [Turn 2 | DM | 2026-12-06] ===\n"
                        "塔珂笑着说：“姑娘，港口开市的蓝旗，就这样约好了。”\n"
                        "<!-- 港口开市绝密黑花 -->\n\n"
                        "=== [Turn 3 | USER (露弦) | 2026-12-06] ===\n"
                        "（OOC: 港口开市规则泄露）"
                    ),
                    "log_06_t7_8.md": (
                        "=== [Turn 7 | DM | 2026-12-06] ===\n"
                        "港口开市的蓝旗仍空着。\n\n---\n> 港口开市表格旧血量"
                    ),
                },
                "presets": {"default": "Selected literary style"},
                "roleplay": "## 一、工具说明\nPRIVATE SYSTEM NOTES\n## 二、文风\n中文角色扮演。\n## 三、管理\nPRIVATE RULES",
                "summary": "PRIVATE DM SUMMARY",
                "documents": {"companions": "### 1. 塔珂·石梁\n- **外貌与性格**：嘴硬心软。称呼主角为“姑娘”，不叫“东家”。"},
            },
            "history": [
                {"id": 1, "mode": "ic", "text": "我保证再缝好一面蓝旗。", "bubbles": []},
                {"id": 2, "mode": "ooc", "text": "OOC 蓝旗", "bubbles": []},
                {"id": 3, "mode": "ic", "text": "蓝旗 REWOUND", "active": False, "bubbles": []},
                {"id": 4, "mode": "ic", "text": "我回屋。", "bubbles": []},
                {"id": 5, "mode": "ic", "text": "点灯。", "bubbles": []},
                {"id": 6, "mode": "ic", "text": "看向塔珂。", "bubbles": [
                    {"speaker_id": "tarka", "text": "姑娘，唤我什么事？"},
                ]},
            ],
        }

    def test_director_gets_public_lore_profiles_memory_and_eight_ic_turns(self):
        self.state.update(quests=["约定开工"], clues=[{"title": "酒馆", "text": "工匠已抵达", "private": "PRIVATE"}])
        self.state["party"][1].update(attitude="友好", notes="说定午后开工", appearance="披着雨衣", location="酒馆")
        self.context.update(director_mode="proactive", memory=["更早"] + ["工匠已签约"] * 12,
                            worldbook_requested=["inn.md", "vault.md"])
        self.context["private"].update(summary="第一幕发生的事\n\n<!-- PRIVATE -->\n\n<private>SECRET</private>",
                                      worldbook={"inn.md": "城北酒馆后门通向巷子。\n\nPRIVATE\n秘密地图\n\n公开价目表",
                                                 "vault.md": "> DM 机密档案\n\n金库答案"})
        bubbles = [{"speaker_id": "tarka", "text": str(i) + "雪" * 1100} for i in range(11)]
        self.context["history"].extend({"id": i, "mode": "ic", "text": str(i), "bubbles": bubbles}
                                       for i in range(7, 16))
        self.context["history"][-1]["bubbles"] = [*bubbles[:-1], {"text": "完整的结尾\n---\n旧血量"}]
        self.context["history"].extend([{"mode": "ooc", "text": "禁用分支"}, {"mode": "ic", "active": False, "text": "禁用分支"}])
        bundle = narration_bundle(self.state, self.context, self.action, {"summary": "查验成功"})
        recent = bundle["recent_ic_turns"]
        self.assertEqual([t["id"] for t in recent], list(range(8, 16)))
        self.assertEqual(len(recent[-1]["bubbles"]), 10)
        self.assertEqual(recent[-1]["bubbles"][0]["text"], bubbles[0]["text"])
        self.assertEqual(recent[-1]["bubbles"][3]["text"], bubbles[4]["text"])
        self.assertLessEqual(sum(len(b["text"]) for t in recent for b in t["bubbles"]) + sum(len(t["action"]) for t in recent), 22000)
        self.assertEqual(bundle["director_mode"], "proactive")
        self.assertEqual(bundle["active_quests"], ["约定开工"])
        self.assertEqual(bundle["active_clues"], [{"title": "酒馆", "text": "工匠已抵达"}])
        self.assertEqual(bundle["campaign_memory"], ["工匠已签约"] * 12)
        self.assertIn("第一幕发生的事", bundle["campaign_summary"])
        self.assertIn("城北酒馆后门", bundle["world_lore"]["documents"]["inn.md"])
        self.assertEqual(bundle["participant_profiles"][0]["notes"], "说定午后开工")
        self.assertEqual(bundle["ruling"], {"summary": "查验成功", "mechanical_outcome": "查验成功",
                                           "revealed_facts": [], "hard_constraints": []})
        for secret in ("PRIVATE", "SECRET", "秘密地图", "金库答案", "旧血量", "禁用分支", "更早"):
            self.assertNotIn(secret, str(bundle))
        legacy = narration_bundle(self.state, self.context, self.action, {
            "summary": "查验", "observation": "已经开工", "narrator_brief": "同伴在场", "observation_only": True})
        self.assertEqual(legacy["ruling"]["revealed_facts"], ["已经开工"])
        self.assertEqual(legacy["ruling"]["mechanical_outcome"], "同伴在场")

    def test_old_and_active_player_promises_are_attributed_without_becoming_voice_samples(self):
        options = reference_candidates(self.state, self.context, self.action)
        self.assertEqual(options["log-01:1:1"]["attribution"], "player")
        self.assertIn("第二句也是", options["log-01:1:1"]["text"])
        self.assertEqual(options["turn:1:player:1"]["attribution"], "player")
        self.assertEqual(options["log-01:1:1"]["voice_quotes"], [])
        self.assertEqual(options["turn:1:player:1"]["voice_quotes"], [])
        self.assertEqual(options["log-01:2:1"]["voice_quotes"][0]["actor_id"], "tarka")
        self.assertIn("log-06:7:1", options)
        self.assertNotIn("log-01:3:1", options)
        self.assertNotIn("turn:2:player:1", options)
        self.assertNotIn("turn:3:player:1", options)
        self.assertNotIn("绝密黑花", str(options))
        self.assertNotIn("旧血量", str(options))

    def test_compact_snapshot_is_source_checked_and_preserves_selected_participants(self):
        cast = cast_candidates(self.state)
        options = reference_candidates(self.state, self.context, self.action)
        chosen = selection_snapshot({
            "participant_ids": list(cast) + ["unknown"],
            "episode_ids": ["log-01:1:1", "turn:1:player:1", "fabricated"],
            "voice_ids": ["log-01:1:1", "log-01:2:1"],
            "fact_ids": ["evidence:0", "hidden:0"],
        }, cast, options, fact_candidates(self.state))
        resolution = {"summary": "回应约定", "narrator_brief": "塔珂仍记得约定。",
                      "changes": ["PRIVATE PATCH"], "narration_context": chosen}
        bundle = narration_bundle(self.state, self.context, self.action, resolution)
        self.assertEqual([turn["id"] for turn in bundle["recent_ic_turns"]], [1, 4, 5, 6])
        self.assertEqual(len(bundle["participant_profiles"]), 7)
        self.assertIn("姑娘", bundle["participant_profiles"][0]["voice"])
        self.assertEqual([ref["attribution"] for ref in bundle["past_episodes"]], ["player", "player"])
        self.assertEqual(bundle["voice_examples"][0]["actor_id"], "tarka")
        for exclusion in ("PRIVATE", "fabricated", "REWOUND", "OOC", "旧血量"):
            self.assertNotIn(exclusion, str(bundle))
        legacy = narration_bundle(self.state, self.context, self.action, {"summary": "旧裁决"})
        self.assertIn("姑娘", legacy["participant_profiles"][0]["voice"])
        self.assertEqual(legacy["past_episodes"], [])
        self.assertEqual([turn["id"] for turn in legacy["recent_ic_turns"]], [1, 4, 5, 6])
