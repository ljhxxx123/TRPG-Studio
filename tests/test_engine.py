import asyncio
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock

from server.engine import Engine, apply_mechanics
from server.mechanics import MechanicsOutputError
from server.store import Store


STATE = {
    "party": [{"id": "luten", "name": "露弦", "hp": 19}],
    "scene": {"description": "夜色", "time": "初秋第 3 日 · 23:59:58", "weather": "微风晴朗"},
    "quests": [], "npcs": [], "inventory": [],
    "world": [],
}
PRIVATE = {"presets": {"default": "示例", "quiet": "克制"}, "opening": "雾中水声。"}


class FakeMedia:
    def map_asset(self, key):
        return None, "placeholder"

    def __init__(self, callback):
        pass

    def view(self, state):
        return {"background": None, "avatars": {}}

    async def ensure(self, state, speakers, **options):
        pass

    async def align_maps(self, state, **options):
        pass


class FakeRunner:
    def __init__(self):
        self.plan_calls = 0
        self.resolve_calls = 0
        self.narrate_calls = 0
        self.reconciling = asyncio.Event()
        self.commit_gate = asyncio.Event()
        self.commit_gate.set()
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.label = "原文"
        self.narration_chunks = None
        self.narration_requests = []
        self.reconcile_context = None
        self.fail = False
        self.candidates = []
        self.requests = []
        self.repair_started = asyncio.Event()
        self.repair_gate = asyncio.Event()
        self.repair_gate.set()

    async def plan(self, state, context, action):
        self.plan_calls += 1
        context["worldbook_requested"] = ["evidence.md"]
        context["narration_queries"] = ["票据与暗格"]
        return [{"label": "测试", "formula": "2d20"}]

    async def resolve(self, state, context, action, rolls):

        self.resolve_calls += 1
        repair = context.get("mechanics_repair")
        self.requests.append((deepcopy(state), deepcopy(rolls), deepcopy(context["worldbook_requested"]),
                              deepcopy(repair), deepcopy(context["narration_queries"])))
        if repair:
            self.repair_started.set()
            await self.repair_gate.wait()
        if self.candidates:
            result = self.candidates.pop(0)
            if isinstance(result, Exception):
                raise result
            return {"elapsed_seconds": 0, "time_reason": "无用时", **result}
        return {"summary": "规则问答", "elapsed_seconds": 6, "time_reason": "经过一轮",
                "changes": [{"path": ["party", 0, "hp"], "value": 17}]}

    async def narrate(self, state, context, action, resolution):
        self.narrate_calls += 1
        self.narration_requests.append({
            "history": [turn["id"] for turn in context["history"]],
            "memory": context["memory"].copy(),
            "preset": context["preset"], "director_mode": context["director_mode"],
            "resolution": deepcopy(resolution),
            "rolls": deepcopy(resolution["rolls"]),
        })
        if self.narration_chunks is not None:
            for chunk in self.narration_chunks:
                yield chunk
            return
        yield "@DM\n" + self.label
        self.started.set()
        await self.release.wait()
        if self.fail:
            raise RuntimeError("测试中断")
        yield "\n@tarka|塔珂\n快走。"

    async def reconcile(self, state, context, action, bubbles):
        self.reconcile_context = deepcopy(context)
        self.reconciling.set()
        await self.commit_gate.wait()
        return {"clues": [bubbles[0]["text"]], "npcs": [], "memory_note": bubbles[0]["text"]}


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "test.sqlite3"
        self.runner = FakeRunner()
        self.open_engine()

    def open_engine(self):
        self.engine = Engine(Store(self.path, STATE, "default"), PRIVATE, self.runner, FakeMedia, "mock")
        self.client = self.engine.attach()

    async def asyncTearDown(self):
        await self.engine.close()
        self.temp.cleanup()

    def dispatch(self, event_type, **kwargs):
        self.engine.dispatch({"type": event_type, **kwargs}, self.client)

    def act(self, request_id="first", mode="ic"):
        self.dispatch("player_action", request_id=request_id, text="行动", mode=mode)

    async def wait_turn(self):
        await asyncio.wait_for(self.engine.worker, 2)

    async def test_phase_three_token_position_rewinds_with_turn(self):
        before = self.engine.snapshot()
        self.assertNotIn("map", before["state"])
        self.runner.release.set()
        self.runner.reconcile = AsyncMock(return_value={"map_positions": [
            dict(id="luten", name="露弦", x=21, y=34, faction="self", label="吧台边")]})
        self.act()
        await self.wait_turn()
        after = self.engine.snapshot()
        self.assertEqual(after["map"]["local"]["tokens"][0]["label"], "吧台边")
        self.assertEqual(after["state"]["party"][0]["hp"], 17)
        self.dispatch("rewind_turn", target_turn_id=0)
        self.assertEqual(self.engine.snapshot()["map"], before["map"])
        self.assertEqual(self.engine.store.state(), before["state"])

    async def test_departure_replays_on_regeneration_and_rewind(self):
        member = dict(id="porter", name="搬运工", status="随队", accompanying=True)
        self.engine.store.update_current_state(lambda state: state["party"].append(member))
        self.runner.release.set()
        self.runner.label = "搬运工留下值守。"
        self.runner.reconcile = AsyncMock(return_value={"party_updates": [
            dict(id="porter", accompanying=False, location="货栈", status="留守", public_quote=self.runner.label)]})
        self.act()
        await self.wait_turn()
        departed = self.engine.snapshot()
        self.assertEqual(departed["state"]["party"][1]["location"], "货栈")
        self.assertNotIn("porter", departed["map"]["local"]["accompanying_ids"])
        self.assertNotIn("accompanying_ids", self.engine.store.state())
        self.assertEqual(departed["state"]["npcs"], [])

        self.runner.label = "一行人继续前行。"
        self.runner.reconcile = AsyncMock(return_value={})
        self.dispatch("regenerate_narrative", turn_id=departed["turns"][-1]["id"])
        await self.wait_turn()
        replayed = self.engine.snapshot()
        self.assertEqual(replayed["state"]["party"][1], member)
        self.assertIn("porter", replayed["map"]["local"]["accompanying_ids"])
        self.dispatch("rewind_turn", target_turn_id=0)
        self.assertEqual(self.engine.snapshot()["state"]["party"][1], member)

    async def test_map_redraw_validates_even_offline(self):
        self.client.get_nowait()
        for options in ({"map_kind": []}, {"map_kind": "local", "custom_hint": "a" * 601},
                        {"map_kind": "world", "custom_hint": 32}):
            self.dispatch("regenerate_map", **options)
            self.assertEqual(self.client.get_nowait()["type"], "error")
        self.dispatch("regenerate_map", map_kind="local")
        self.assertEqual(self.client.get_nowait()["status"], "offline")
        self.assertFalse(self.engine.media_tasks)

    async def test_reconnect_and_restart_reuse_dice_and_resolution(self):
        self.act()
        await asyncio.wait_for(self.runner.started.wait(), 2)
        payload = await self.engine.attach().get()
        pending = payload["pending"]
        self.assertEqual(pending["bubbles"][0]["text"], "原文")
        self.assertEqual(payload["state"]["party"][0]["hp"], 19)
        self.act()  # Transport retries use the same request_id.
        self.act("other")  # A distinct action cannot advance against an uncommitted state.
        self.assertFalse(self.engine.store.seen("other"))
        await self.engine.close()
        self.open_engine()
        self.assertEqual(self.engine.snapshot()["pending"]["phase"], "failed")
        self.runner.release.set()
        self.dispatch("retry_turn", request_id="first")
        await self.wait_turn()
        actual = self.engine.snapshot()
        self.assertEqual(actual["turns"][-1]["rolls"], pending["rolls"])
        self.assertEqual(actual["state"]["party"][0]["hp"], 17)
        self.assertEqual(actual["state"]["scene"]["time"], "初秋第 4 日 · 00:00:04")
        self.assertEqual((self.runner.plan_calls, self.runner.resolve_calls), (1, 1))
        self.act()
        self.assertEqual(len(self.engine.snapshot()["turns"]), 2)

    async def test_failed_regeneration_keeps_old_turn_and_success_replaces_it(self):
        self.runner.release.set()
        self.act()
        await self.wait_turn()
        original = self.engine.snapshot()["turns"][-1]
        self.runner.label = "改写"
        self.runner.fail = True
        self.dispatch("regenerate_narrative", turn_id=original["id"])
        with self.assertLogs("server.engine", level="ERROR"):
            await self.wait_turn()
        failed = self.engine.snapshot()
        self.assertEqual(failed["turns"][-1], original)
        self.assertEqual(failed["state"]["quests"], ["原文"])
        self.runner.fail = False
        self.dispatch("retry_turn")
        await self.wait_turn()
        actual = self.engine.snapshot()
        self.assertEqual(actual["turns"][-1]["rolls"], original["rolls"])
        self.assertEqual(actual["turns"][-1]["bubbles"][0]["text"], "改写")
        self.assertEqual(actual["state"]["quests"], ["改写"])
        self.assertEqual(actual["state"]["scene"]["time"], "初秋第 4 日 · 00:00:04")
        self.assertEqual(self.engine.store.memory(before=original["id"] + 1), ["改写"])
        self.assertEqual((self.runner.plan_calls, self.runner.resolve_calls), (1, 1))

    async def test_clock_only_advances_on_ic_and_rewind_restores_precise_time(self):
        self.runner.release.set()
        self.act()
        await self.wait_turn()
        first = self.engine.store.latest()
        time = "初秋第 4 日 · 00:00:04"
        self.assertEqual(first["post_state"]["scene"]["time"], time)
        self.act("question", "ooc")
        await self.wait_turn()
        self.assertEqual(self.engine.store.latest()["post_state"]["scene"]["time"], time)
        self.act("later")
        await self.wait_turn()
        self.assertEqual(self.engine.store.state()["scene"]["time"], "初秋第 4 日 · 00:00:10")
        self.dispatch("rewind_turn", target_turn_id=first["id"])
        self.assertEqual(self.engine.store.state()["scene"]["time"], time)
        self.act("replacement")
        await self.wait_turn()
        self.assertEqual(self.engine.store.state()["scene"]["time"], "初秋第 4 日 · 00:00:10")

    async def test_clock_fields_are_validated_and_repaired_with_same_rolls(self):
        self.runner.release.set()
        patch = {"path": ["scene", "time"], "value": "初秋第 3 日 · 10:00"}
        self.runner.candidates[:] = [
            {"summary": "无效时长", "elapsed_seconds": -5, "changes": [patch]},
            {"summary": "通过", "elapsed_seconds": 2, "time_reason": "查看目标", "changes": []},
        ]
        with self.assertLogs("server.engine", level="WARNING"):
            self.act()
            await self.wait_turn()
        turn = self.engine.store.latest()
        self.assertEqual(turn["post_state"]["scene"]["time"], "初秋第 4 日 · 00:00")
        errors = turn["mechanics_diagnostics"][0]["diagnostics"]
        self.assertEqual([error["code"] for error in errors], ["invalid_elapsed_seconds", "clock_managed"])
        self.assertEqual(self.runner.requests[0][1], self.runner.requests[1][1])

    async def test_restart_during_save_keeps_prose_and_durable_waiting_turn(self):
        self.runner.release.set()
        self.runner.commit_gate.clear()
        self.act()
        await asyncio.wait_for(self.runner.reconciling.wait(), 2)
        self.act("second")
        self.act("second")
        queued = self.engine.snapshot()["queued"]
        self.assertEqual(queued["request_id"], "second")
        await self.engine.close()
        self.open_engine()
        self.assertEqual(self.engine.snapshot()["queued"], queued)
        self.runner.label = "下一轮"
        self.runner.commit_gate.set()
        self.dispatch("retry_turn")
        await self.wait_turn()
        await self.wait_turn()
        snapshot = self.engine.snapshot()
        self.assertIsNone(snapshot["queued"])
        self.assertEqual([item["request_id"] for item in snapshot["turns"]], ["opening", "first", "second"])
        self.assertEqual(snapshot["turns"][1]["bubbles"][0]["text"], "原文")
        self.assertEqual(snapshot["turns"][2]["bubbles"][0]["text"], "下一轮")
        self.assertEqual(self.runner.narrate_calls, 2)


    async def test_auto_repairs_only_mechanics_with_frozen_inputs_and_audits_fault(self):
        self.runner.release.set()
        bad = {"summary": "原规则结论", "mechanical_outcome": "查验成立", "changes": [
            {"path": ["scene", "weather"], "value": "雾"},
            {"path": ["scene", "evidence", 0], "value": "铜哨"},
        ]}
        corrected = {**bad, "changes": [
            bad["changes"][0], {"path": ["scene", "evidence"], "value": ["铜哨"]},
        ]}
        self.runner.candidates[:] = [bad, corrected]
        with self.assertLogs("server.engine", level="WARNING") as logs:
            self.act()
            await self.wait_turn()
        self.assertIn("change_index=1 path=scene.evidence[0]", logs.output[0])
        self.assertNotIn("原规则结论", "\n".join(logs.output))
        first, second = self.runner.requests
        self.assertEqual(first[:3], second[:3])
        self.assertEqual(first[4], second[4])
        self.assertIsNone(first[3])
        self.assertEqual(second[3]["attempt"], 2)
        self.assertEqual(second[3]["previous_candidate"]["changes"][0]["value"], "雾")
        self.assertEqual(second[3]["previous_presentation"]["summary"], "原规则结论")
        stored = self.engine.store.latest()
        self.assertEqual(stored["post_state"]["scene"]["evidence"], ["铜哨"])
        self.assertEqual(stored["post_state"]["scene"]["weather"], "雾")
        self.assertEqual(stored["mechanics_diagnostics"][0]["diagnostics"][0]["code"], "invalid_path")
        self.assertNotIn("mechanics_feedback", stored)
        self.assertNotIn("mechanics_diagnostics", self.engine.snapshot()["turns"][-1])
        self.assertEqual((self.runner.plan_calls, self.runner.narrate_calls), (1, 1))

    async def test_exhaustion_is_atomic_then_manual_retry_keeps_roll_and_diagnostics(self):
        self.runner.release.set()
        bad = {"summary": "不应存档的结论", "changes": [
            {"path": ["scene", "weather"], "value": "雾"},
            {"path": ["party", 0, "hp"], "value": -1},
        ]}
        self.runner.candidates[:] = [bad, bad, bad]
        with self.assertLogs("server.engine", level="WARNING"):
            self.act()
            await self.wait_turn()
        failed = self.engine.store.pending()
        self.assertEqual(failed["phase"], "failed")
        self.assertEqual([item["attempt"] for item in failed["mechanics_diagnostics"]], [1, 2, 3])
        self.assertIn("changes[1] party[0].hp", failed["error"])
        self.assertEqual(self.engine.store.state(), STATE)
        self.assertIsNone(self.engine.store.latest())
        self.assertEqual((self.runner.plan_calls, self.runner.resolve_calls, self.runner.narrate_calls), (1, 3, 0))
        self.assertNotIn("mechanics_feedback", self.engine.snapshot()["pending"])
        await self.engine.close()
        self.open_engine()
        self.dispatch("retry_turn", request_id="first")
        await self.wait_turn()
        self.assertEqual(self.runner.requests[-1][1], failed["rolls"])
        self.assertEqual(self.runner.requests[-1][4], ["票据与暗格"])
        self.assertEqual(self.runner.requests[-1][3]["attempt"], 4)
        self.assertEqual(self.runner.requests[-1][3]["diagnostics"][0]["path"], ["party", 0, "hp"])
        self.assertEqual(self.engine.store.latest()["rolls"], failed["rolls"])

    async def test_interrupted_auto_repair_resumes_same_attempt_and_budget(self):
        self.runner.release.set()
        self.runner.repair_gate.clear()
        bad = {"changes": [{"path": ["party", 0, "hp"], "value": True}]}
        self.runner.candidates[:] = [bad, bad, bad]
        with self.assertLogs("server.engine", level="WARNING"):
            self.act()
            await asyncio.wait_for(self.runner.repair_started.wait(), 2)
        checkpoint = self.engine.store.pending()
        await self.engine.close()
        self.open_engine()
        self.runner.repair_gate.set()
        with self.assertLogs("server.engine", level="WARNING"):
            self.dispatch("retry_turn")
            await self.wait_turn()
        self.assertEqual(self.runner.requests[1], self.runner.requests[2])
        failed = self.engine.store.pending()
        self.assertEqual(failed["rolls"], checkpoint["rolls"])
        self.assertEqual(failed["mechanics_failures"], 3)
        self.assertEqual([item["attempt"] for item in failed["mechanics_diagnostics"]], [1, 2, 3])

    async def test_transport_failure_does_not_launch_auto_repair(self):
        self.runner.candidates[:] = [RuntimeError("provider disconnected")]
        with self.assertLogs("server.engine", level="ERROR"):
            self.act()
            await self.wait_turn()
        self.assertEqual(self.runner.resolve_calls, 1)
        self.assertNotIn("mechanics_diagnostics", self.engine.store.pending())


    async def test_missing_director_setting_defaults_and_backfills_without_changing_turns(self):
        self.runner.release.set()
        self.act()
        await self.wait_turn()
        record = self.engine.store.latest()
        with self.engine.store.db:
            self.engine.store.db.execute("DELETE FROM settings WHERE key = 'director_mode'")
        self.assertEqual(self.engine.snapshot()["director_mode"], "smooth")
        await self.engine.close()
        self.open_engine()
        row = self.engine.store.db.execute("SELECT value FROM settings WHERE key = 'director_mode'").fetchone()
        self.assertEqual(row[0], '"smooth"')
        self.assertEqual(self.engine.store.latest(), record)

    async def test_inspection_and_legacy_regeneration_use_current_director_mode(self):
        initial = self.engine.snapshot()
        self.assertEqual(initial["director_mode"], "smooth")
        self.assertEqual(initial["director_modes"], ["smooth", "proactive"])
        fact = "木箱里有一卷带蜡印的货单。"
        constraints = ["另一只箱子仍然封存。"]
        self.runner.candidates[:] = [{"summary": "查看结果", "mechanical_outcome": "查验成立",
                                     "revealed_facts": [fact], "hard_constraints": constraints, "changes": []}]
        self.runner.narration_chunks = ["@DM\n" + fact]
        self.act()
        await self.wait_turn()
        first = self.engine.store.latest()
        request = self.runner.narration_requests[-1]
        self.assertEqual(self.runner.narrate_calls, 1)
        self.assertEqual(request["director_mode"], "smooth")
        self.assertEqual(request["resolution"]["revealed_facts"], [fact])
        self.assertEqual(request["resolution"]["hard_constraints"], constraints)
        events = []
        while not self.client.empty():
            events.append(self.client.get_nowait())
        self.assertIn("Antigravity 正在叙事…", [e.get("message") for e in events])

        # Reopen an older saved direct-inspection turn, then rewrite its entire narrative.
        first["resolution"] = {"summary": "老裁决", "observation": fact, "observation_only": True, "changes": []}
        self.engine.store.finish(first)
        self.dispatch("switch_director_mode", director_mode="proactive")
        await self.engine.close()
        self.open_engine()
        self.assertEqual(self.engine.snapshot()["director_mode"], "proactive")
        self.client.get_nowait()
        self.dispatch("switch_director_mode", director_mode="incorrect")
        self.assertEqual(self.client.get_nowait()["message"], "未知推进模式。")
        self.runner.narration_chunks = ["@DM\n货单露出一角，封蜡仍在。"]
        self.dispatch("regenerate_narrative", turn_id=first["id"])
        await self.wait_turn()
        self.assertEqual(self.runner.narration_requests[-1]["director_mode"], "proactive")
        saved = self.engine.store.latest()
        self.assertEqual(saved["director_mode"], "proactive")
        self.assertEqual([b["text"] for b in saved["bubbles"]], ["货单露出一角，封蜡仍在。"])
        self.assertNotIn("director_mode", self.engine.store.records()[0])
        self.assertEqual((self.runner.plan_calls, self.runner.resolve_calls, self.runner.narrate_calls), (1, 1, 2))

    async def test_public_clue_updates_survive_save_retry_and_rewind_with_the_turn(self):
        previous = "确认货箱里的东西及其去向"
        unresolved = "调查头目的身份"
        clue = {"title": "封蜡货箱", "text": "货箱在码头。\n待查：里面是什么？运去哪？"}
        completed = {"title": "货箱内容", "text": "待查：货箱里是什么？"}
        untouched = {"title": "头目来历", "text": "待查：头目是什么人？"}
        initial = STATE | {"quests": [previous, unresolved], "clues": [clue, completed, untouched]}
        self.engine.store.set_setting("initial_state", initial)
        ruling = "货箱里是短铁管。"
        public = "木箱里躺着一排短铁管，戳记仍待调查。"
        self.runner.narration_chunks = ["@DM\n" + public]
        self.runner.candidates[:] = [{"summary": "查验", "narrator_brief": ruling, "changes": []}]
        quotes = {"ruling_quote": ruling, "public_quote": public}
        updated_clue = {"title": "装有短铁管的货箱", "text": "货箱在码头。里面是短铁管。\n待查：运去哪？"}
        changes = {
            "clues": ["无依据的旧提案"],
            "quest_updates": [
                {"previous": previous, "replacement": "查明短铁管的去向", **quotes},
                {"previous": "调查头目", "replacement": "", **quotes},
                {"previous": "", "replacement": "调查铁管上的戳记", **quotes},
                {"previous": unresolved, "replacement": "", **quotes, "public_quote": "头目是走私商"},
            ],
            "clue_updates": [
                {"previous_title": clue["title"], "previous_text": "旧版本", **quotes,
                 "title": "不应采用", "text": "不应采用"},
                {"previous_title": clue["title"], "previous_text": clue["text"], **updated_clue, **quotes},
                {"previous_title": completed["title"], "previous_text": completed["text"], **quotes,
                 "title": "", "text": ""},
                {"previous_title": untouched["title"], "previous_text": untouched["text"], **quotes,
                 "title": "", "text": "不应采用"},
                {"previous_title": untouched["title"], "previous_text": untouched["text"], **quotes,
                 "title": "不应采用", "text": ""},
                {"previous_title": "头目", "previous_text": untouched["text"], **quotes,
                 "title": "", "text": ""},
                {"previous_title": untouched["title"], "previous_text": untouched["text"], **quotes,
                 "title": "", "text": "", "public_quote": "头目是走私商"},
            ],
        }
        self.runner.reconcile = AsyncMock(side_effect=[RuntimeError("失败"), changes])
        self.act()
        with self.assertLogs("server.engine", level="ERROR"):
            await self.wait_turn()
        self.assertEqual(self.engine.store.state(), initial)
        self.dispatch("retry_turn")
        await self.wait_turn()
        saved = self.engine.store.latest()
        self.assertEqual(saved["pre_state"], initial)
        self.assertEqual(saved["post_state"]["quests"], ["查明短铁管的去向", unresolved, "调查铁管上的戳记"])
        self.assertEqual(saved["post_state"]["clues"], [updated_clue, untouched])
        self.assertEqual(self.runner.narrate_calls, 1)

        self.act("ooc", mode="ooc")
        await self.wait_turn()
        self.assertEqual(self.runner.reconcile.await_count, 2)
        self.assertEqual(self.engine.store.state(), saved["post_state"])
        self.dispatch("rewind_turn", target_turn_id=0)
        self.assertEqual(self.engine.store.state(), initial)

    async def test_only_streamed_text_is_presented_even_with_legacy_observation(self):
        observation = "箱子只剩空隔板。"
        self.runner.candidates[:] = [{"summary": "检查", "changes": [], "observation": observation,
                                      "observation_only": False}]
        self.runner.narration_chunks = ["@DM\n箱子", "只剩空隔板。", "\n",
                                        "风灯轻晃。\n@tarka|塔珂\n我守着桥口。"]
        self.act()
        await self.wait_turn()
        self.assertEqual(
            [bubble["text"] for bubble in self.engine.snapshot()["turns"][-1]["bubbles"]],
            [observation + "\n风灯轻晃。", "我守着桥口。"],
        )
        self.assertEqual(self.runner.narrate_calls, 1)

    async def test_narrated_archives_scene_and_calibrated_time_rewind_together(self):
        npc = {"id": "frewn", "name": "埃米克·弗雷温", "role": "抄写员", "location": "市场", "attitude": "中立", "hp": 9}
        competing = [{"id": "ann", "name": "安娜·琼斯"}, {"id": "ben", "name": "本杰明·琼斯"}]
        scene = STATE["scene"] | {"prisoners": [{"id": "martin", "name": "马丁·麦克", "hp": 4}]}
        faction = {"name": "抄写员公会", "attitude": "中立", "description": "负责公文。"}
        initial = STATE | {
            "npcs": [npc, *competing], "scene": scene, "factions": [faction],
            "world": [{"title": "旧钟楼", "text": "钟楼位于北区。"}],
        }
        self.engine.store.set_setting("initial_state", initial)
        observed = ("名册写明，弗雷温已调往旧钟楼，琼斯晌午出城。钟楼位于北区，现由抄写员公会用作档案库。"
                    "你亲眼见到马丁在门口值守，身旁站着第一次露面的馆长艾达·温特。")
        self.runner.candidates[:] = [{"summary": "查阅名册", "elapsed_seconds": 6, "changes": []}]
        self.runner.narration_chunks = ["@DM\n" + observed]
        quotes = {"public_quote": observed}
        self.runner.reconcile = AsyncMock(return_value={
            "elapsed_seconds": 600, "time_reason": "查阅、交谈并安顿用了十分钟。",
            "scene_description": "马丁与馆长在旧钟楼门口值守。",
            "clue_updates": [{"previous_title": "", "previous_text": "", "title": "档案库",
                              "text": "旧钟楼已改作档案库。", **quotes}],
            "npcs": [
                {**quotes, "id": "frewn", "name": "另一人", "role": "叛徒"},
                {**quotes, "id": "frewn", "name": npc["name"], "location": "旧钟楼",
                 "notes": "已调往旧钟楼。", "role": "", "hp": 0},
                {**quotes, "id": "frewn", "name": npc["name"], "attitude": "敌对", "public_quote": "敌对"},
                {**quotes, "id": "ann", "name": competing[0]["name"], "location": "城外"},
                {**quotes, "id": "martin", "name": "马丁·麦克", "location": "旧钟楼门口"},
                {**quotes, "id": "ida", "name": "艾达·温特", "role": "馆长"},
            ],
            "world_updates": [
                {**quotes, "title": "旧钟楼", "text": "钟楼位于北区，现作档案库。"},
                {**quotes, "title": "私密金库", "text": "地下有金库。", "public_quote": ""},
            ],
            "factions_updates": [
                {**quotes, "name": faction["name"], "description": "负责公文，在旧钟楼设立档案库。"},
            ],
        })
        self.act()
        await self.wait_turn()
        self.assertEqual(self.runner.narrate_calls, 1)
        saved = self.engine.store.state()
        self.assertEqual(saved["scene"]["description"], "马丁与馆长在旧钟楼门口值守。")
        self.assertEqual(saved["clues"], [{"title": "档案库", "text": "旧钟楼已改作档案库。"}])
        self.assertEqual(saved["scene"]["time"], "初秋第 4 日 · 00:09:58")
        self.assertEqual(self.engine.snapshot()["turns"][-1]["timing"], {
            "elapsed_seconds": 600, "reason": "查阅、交谈并安顿用了十分钟。", "end_time": saved["scene"]["time"]})
        self.assertEqual(saved["npcs"], [
            npc | {"location": "旧钟楼", "notes": "已调往旧钟楼。"}, *competing,
            {"id": "martin", "name": "马丁·麦克", "location": "旧钟楼门口"},
            {"id": "ida", "name": "艾达·温特", "role": "馆长"},
        ])
        self.assertEqual(saved["world"], [{"title": "旧钟楼", "text": "钟楼位于北区，现作档案库。"}])
        self.assertEqual(saved["factions"], [faction | {"description": "负责公文，在旧钟楼设立档案库。"}])

        self.act("ooc", mode="ooc")
        await self.wait_turn()
        self.assertEqual(self.runner.reconcile.await_count, 1)
        self.assertEqual(self.engine.store.state(), saved)
        self.dispatch("rewind_turn", target_turn_id=0)
        self.assertEqual(self.engine.store.state(), initial)

    async def test_new_archives_use_current_speaker_id_and_keep_distinct_identities(self):
        party = [{"id": "luten", "name": "露弦", "hp": 19}, {"id": "tarka", "name": "塔珂·石梁"}]
        old_npc = {"id": "old_mei", "name": "梅"}
        archived = [{"title": "旧桥", "text": "北桥。"}, {"title": "旧桥", "text": "南桥。"}]
        self.engine.store.set_setting("initial_state", STATE | {"npcs": [old_npc], "party": party, "world": archived})
        public = "雾港商会在北区设有信使站，守门人伊娜已答应代收信件。"
        self.runner.candidates[:] = [{"summary": "见面", "changes": []}]
        self.runner.narration_chunks = [
            "@DM\n" + public + "\n@ina|伊娜\n交给我吧。\n"
            "@other_mei|梅\n你好吗？\n@other_tarka|塔珂\n你好吗？",
        ]
        quotes = {"ruling_quote": public, "public_quote": public}
        self.runner.reconcile = AsyncMock(return_value={
            "npcs": [
                {**quotes, "id": "guessed_ina", "name": "伊娜", "role": "守门人"},
                {**quotes, "id": "ina", "name": "伊娜", "role": "守门人", "notes": "答应代收信件。"},
                {**quotes, "id": "other_mei", "name": "梅", "role": "守门人"},
                {**quotes, "id": "other_tarka", "name": "塔珂", "role": "守门人"},
                {**quotes, "id": "tarka", "name": "塔珂·石梁", "location": "北区"},
                {"id": "ina", "name": "伊娜", "attitude": "敌对"},
            ],
            "world_updates": [
                {**quotes, "title": "旧桥", "text": "属于雾港商会。"},
                {**quotes, "title": "北区信使站", "text": "由雾港商会开设。"},
            ],
            "factions_updates": [{**quotes, "name": "雾港商会", "description": "在北区设有信使站。"}],
        })
        self.act()
        await self.wait_turn()
        state = self.engine.store.state()
        self.assertEqual(state["party"], party)
        self.assertEqual(state["npcs"], [old_npc, {"id": "ina", "name": "伊娜", "role": "守门人", "notes": "答应代收信件。"}])
        self.assertEqual(state["world"], archived + [{"title": "北区信使站", "text": "由雾港商会开设。"}])
        self.assertEqual(state["factions"], [{"name": "雾港商会", "description": "在北区设有信使站。"}])

    async def test_routine_check_then_mixed_rp_rewrite_and_rewind_use_correct_route(self):
        self.runner.narration_chunks = ["@DM\n暗格里有一张写着地址的票据。"]
        result = {"summary": "检定完成", "revealed_facts": ["暗格里有一张写着地址的票据。"],
                  "changes": [{"path": ["inventory"], "value": ["票据"]}]}
        self.runner.candidates[:] = [result]
        self.dispatch("player_action", request_id="check", text="检查暗格，记下并收好票据", mode="ic")
        await self.wait_turn()
        routine = self.engine.store.latest()
        self.assertTrue(routine["rolls"])
        self.assertEqual(self.runner.narrate_calls, 1)
        self.assertEqual(self.engine.store.state()["inventory"], ["票据"])

        dramatic = {"summary": "找到票据后谈判", "revealed_facts": ["票据上的地址与他交代的一致。"], "changes": []}
        self.runner.candidates[:] = [dramatic]
        self.runner.narration_chunks = [
            "@tarka|塔珂\n那先告诉我们买家是谁。\n@fenwick|斐梧\n我来记。"
            "\n@smuggler_boss|头目\n先让我喝水。\n@ferrier|驳船手\n我不同意。"
            "\n@surveyor|测量员\n我守住门。\n@clerk|抄表员\n先听他说完。"
            "\n@tarka|塔珂\n好，那就让他说。",
        ]
        self.dispatch("player_action", request_id="mixed", text="确认票据的地址，再和头目谈交换条件", mode="ic")
        await self.wait_turn()
        first = self.engine.store.latest()
        self.assertEqual(self.runner.narrate_calls, 2)
        self.assertEqual(
            [b["speaker_id"] for b in first["bubbles"]],
            ["tarka", "fenwick", "smuggler_boss", "ferrier", "surveyor", "clerk", "tarka"],
        )
        self.assertEqual(self.runner.narration_requests[-1]["history"], [routine["id"]])

        self.dispatch("switch_preset", preset="quiet")
        self.runner.narration_chunks = ["@tarka|塔珂\n谁买的？"]
        self.dispatch("regenerate_narrative", turn_id=first["id"])
        await self.wait_turn()
        self.assertEqual(self.runner.narrate_calls, 3)
        self.assertEqual(self.runner.narration_requests[-1]["history"], [routine["id"]])
        self.assertEqual(self.runner.narration_requests[-1]["preset"], "quiet")
        self.assertEqual(self.runner.narration_requests[-1]["rolls"], first["rolls"])
        self.assertEqual((self.runner.plan_calls, self.runner.resolve_calls), (2, 2))
        self.assertEqual([b["text"] for b in self.engine.store.latest()["bubbles"]], ["谁买的？"])

        self.dispatch("rewind_turn", target_turn_id=routine["id"])
        self.runner.candidates[:] = [dramatic]
        self.dispatch("player_action", request_id="branch", text="我与塔珂讨论是否交出这张票据", mode="ic")
        await self.wait_turn()
        self.assertEqual(self.runner.narrate_calls, 4)
        self.assertEqual(self.runner.narration_requests[-1]["history"], [routine["id"]])
        self.assertEqual(self.runner.narration_requests[-1]["memory"], [routine["memory_note"]])
        self.assertEqual(self.engine.store.state()["inventory"], ["票据"])

    async def test_combat_and_invalid_overrides_preserve_phase_one_time(self):
        self.runner.narration_chunks = ["@DM\n钟响。"]
        for i, (combat, elapsed, reason) in enumerate([
            (True, 180, "一轮"), (False, True, "无效"), (False, -1, "无效"),
            (False, 8, " "), (False, 8, "时" * 301), (False, 2**53, "越界"),
        ]):
            with self.subTest(combat=combat, elapsed=elapsed, reason=reason[:3]):
                self.engine.store.set_setting("initial_state", STATE | {"scene": STATE["scene"] | {"in_combat": combat}})
                self.runner.reconcile = AsyncMock(return_value={"elapsed_seconds": elapsed, "time_reason": reason})
                self.act(f"time-{i}")
                await self.wait_turn()
                timing = self.engine.snapshot()["turns"][-1]["timing"]
                self.assertEqual(timing, {"elapsed_seconds": 6, "reason": "经过一轮",
                                          "end_time": "初秋第 4 日 · 00:00:04"})
                self.dispatch("rewind_turn", target_turn_id=0)

    async def test_ooc_does_not_mutate_campaign_and_rewind_retires_request(self):
        self.runner.release.set()
        self.act()
        await self.wait_turn()
        prior = self.engine.snapshot()
        self.act("ooc", "ooc")
        await self.wait_turn()
        self.assertEqual(self.runner.narrate_calls, 1)
        after = self.engine.snapshot()
        self.assertEqual(after["state"], prior["state"])
        self.assertEqual(after["turns"][-1]["bubbles"][0]["text"], "规则问答")
        self.assertEqual(after["turns"][-1]["rolls"], [])
        self.assertEqual(self.engine.store.memory(before=after["turns"][-1]["id"] + 1), ["原文"])
        self.dispatch("rewind_turn", target_turn_id=prior["turns"][-1]["id"])
        self.assertEqual(self.engine.snapshot()["turns"], prior["turns"])
        self.act("ooc", "ooc")
        self.assertEqual(self.engine.snapshot()["turns"], prior["turns"])
        self.dispatch("rewind_turn", target_turn_id=0)
        self.assertEqual(self.engine.snapshot()["state"], STATE)
        self.assertEqual(self.engine.store.memory(before=99), [])
        self.assertEqual([turn["id"] for turn in self.engine.snapshot()["turns"]], [0])


class MechanicsTests(unittest.TestCase):
    def test_reject_invalid_and_identity_changes(self):
        for path, value in (
            (["party", 0, "id"], "other"), (["party", 0], {}),
            (["party", 0, "hp"], -1), (["party", 0, "hp"], True),
            (["scene", "in_combat"], 1), (["scene", "weather"], ["rain"]),
        ):
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                apply_mechanics(STATE, {"changes": [{"path": path, "value": value}]})
        with self.assertRaises(ValueError):
            apply_mechanics(STATE, {"changes": [
                {"path": ["party", 0, "max_hp"], "value": 19},
                {"path": ["party", 0, "hp"], "value": 20},
            ]})


    def test_reports_nested_properties_indices_and_shapes_together(self):
        state = deepcopy(STATE)
        state["scene"]["initiative"] = []
        with self.assertRaises(MechanicsOutputError) as caught:
            apply_mechanics(state, {"changes": [
                {"path": ["scene", "prisoners"], "value": [
                    {"id": "captive", "name": "Smith", "hp": -1},
                    {"id": "captive", "name": 2},
                ]},
                {"path": ["scene", "initiative", 2, "status"], "value": "asleep"},
                {"path": ["scene", "箱子"], "value": 1},
                {"path": ["party", 0, "hp"]},
                None,
                {"path": ["party", True, "hp"], "value": 0},
            ]})
        expected = [
            (0, ["scene", "prisoners", 0, "hp"], "out_of_bounds"),
            (0, ["scene", "prisoners", 1, "id"], "duplicate_id"),
            (0, ["scene", "prisoners", 1, "name"], "wrong_type"),
            (1, ["scene", "initiative", 2, "status"], "invalid_index"),
            (2, ["scene", "箱子"], "invalid_path"),
            (3, ["party", 0, "hp"], "missing_value"),
            (4, [], "wrong_type"),
            (5, ["party", "?", "hp"], "invalid_path"),
        ]
        self.assertEqual([(d["change_index"], d["path"], d["code"])
                          for d in caught.exception.diagnostics], expected)
        self.assertIn("0 至 10000", caught.exception.diagnostics[0]["expected"])

    def test_resource_cap_locates_related_edit_and_bound(self):
        with self.assertRaises(MechanicsOutputError) as caught:
            apply_mechanics(STATE, {"changes": [
                {"path": ["party", 0, "max_hp"], "value": 18},
            ]})
        diagnostic = caught.exception.diagnostics[0]
        self.assertEqual(diagnostic["change_index"], 0)
        self.assertEqual(diagnostic["path"], ["party", 0, "hp"])
        self.assertIn("party[0].max_hp（18）", diagnostic["expected"])

    def test_replace_inventory(self):
        ruled = apply_mechanics(STATE, {"changes": [{"path": ["inventory"], "value": ["尖哨"]}]})
        self.assertEqual(ruled["inventory"], ["尖哨"])
        self.assertEqual(STATE["inventory"], [])


if __name__ == "__main__":
    unittest.main()
