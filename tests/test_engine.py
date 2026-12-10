import asyncio
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, patch

from server.agent_config import BUILTINS, DEFAULT_BINDINGS
from server.engine import MAX_NARRATION_ROLL_ROUNDS, MAX_NARRATION_ROLLS, Engine, apply_mechanics
from server.mechanics import MechanicsOutputError
from server.runners import STATE_PATCH_SCHEMA, RECONCILE_SCHEMA, Runner
from server.store import Store


STATE = {
    "party": [{"id": "luten", "name": "露弦", "hp": 19}],
    "scene": {"description": "夜色", "time": "初秋第 3 日 · 23:59:58", "weather": "晴朗微风"},
    "quests": [], "npcs": [], "inventory": [],
    "world": [],
}
PRIVATE = {"presets": {"default": "示例", "quiet": "克制"}, "opening": "雾中水声。"}
FREE_NARRATION_ROLL = '@ROLL {"label":"店主辨认纹章","kind":"free","formula":"1d1+2"}'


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
        self.prepare_calls = 0
        self.compile_calls = 0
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

    async def prepare(self, state, context, action):
        self.prepare_calls += 1
        return {"state": deepcopy(state), "narration_queries": ["票据与暗格"]}

    async def resolve(self, state, context, action, rolls):
        assert action["mode"] == "ooc"
        return {"summary": "规则问答", "changes": []}

    async def compile_directives(self, state, context, action, rolls, directives, bubbles):
        self.compile_calls += 1
        repair = context.get("mechanics_repair")
        self.requests.append((deepcopy(state), deepcopy(rolls), deepcopy(directives),
                              deepcopy(repair), deepcopy(bubbles)))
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

    async def test_planned_weapon_damage_reaches_ruling_and_saved_turn(self):
        self.runner.release.set()
        attack = {"label": "长剑攻击", "kind": "weapon_attack", "actor_id": "luten", "check": "长剑",
                  "die": "1d20", "condition": "", "adjustment": 0, "formula": ""}
        basic = {"label": "长剑伤害", "formula": "1d8+3"}
        check_damage = {**basic, "label": "长剑攻击检定 · 伤害"}
        extra = {"label": "神圣斩击额外伤害", "formula": "2d8"}
        added = {**extra, "label": "附加伤害"}
        cases = (
            ("普通命中", attack, [], [14, 5], ["1d20+5", "1d8+3"], [19, 8]),
            ("可能未命中", attack, [], [1, 5], ["1d20+5", "1d8+3"], [6, 8]),
            ("优势重击", {**attack, "die": "adv"}, [], [8, 20, 2, 5], ["adv+5", "2d8+3"], [25, 10]),
            ("劣势舍弃自然20", {**attack, "die": "dis"}, [], [20, 8, 5], ["dis+5", "1d8+3"], [13, 8]),
            ("双骰伤害重击", {**attack, "check": "巨剑"}, [], [20, 1, 2, 3, 4], ["1d20+5", "4d6+3"], [25, 13]),
            ("已有基础伤害", attack, [basic], [14, 5], ["1d20+5", "1d8+3"], [19, 8]),
            ("基础伤害标签带检定", attack, [check_damage], [14, 5], ["1d20+5", "1d8+3"], [19, 8]),
            ("已有基础伤害的重击", attack, [basic], [20, 2, 5], ["1d20+5", "2d8+3"], [25, 10]),
            ("已有双倍基础伤害", attack, [{**basic, "formula": "2d8+3"}], [20, 2, 5],
             ["1d20+5", "2d8+3"], [25, 10]),
            ("额外伤害", attack, [extra], [14, 5, 4, 2], ["1d20+5", "1d8+3", "2d8"], [19, 8, 6]),
            ("附加伤害", attack, [added], [14, 5, 4, 2], ["1d20+5", "1d8+3", "2d8"], [19, 8, 6]),
            ("带伤害字样的独立检定", attack, [{"label": "避免伤害", "formula": "dis+2"}], [14, 5, 4, 2],
             ["1d20+5", "1d8+3", "dis+2"], [19, 8, 4]),
        )
        self.engine.store.update_current_state(lambda state: state["party"][0].update(weapon_attacks={
            "长剑": {"attack_bonus": 5, "damage": " 1D8 + 3 "},
            "巨剑": {"attack_bonus": 5, "damage": "2d6+3"},
        }))
        for name, planned_attack, following, points, formulas, totals in cases:
            with self.subTest(name=name):
                async def narrate(state, context, action, resolution):
                    if resolution["rolls"]:
                        yield '出剑。\n@DIRECTIVES {"state_directives":["结算伤害"]}'
                    else:
                        yield "".join("@ROLL " + json.dumps(item) + "\n" for item in [planned_attack, *following])
                self.runner.narrate = narrate
                with patch("server.dice._RNG") as rng:
                    rng.randint.side_effect = points
                    self.act(request_id=name)
                    await self.wait_turn()
                    self.assertEqual(rng.randint.call_count, len(points))
                rolls = self.engine.store.latest()["rolls"]
                self.assertEqual(self.runner.requests[-1][1], rolls)
                self.assertEqual([item["formula"] for item in rolls], formulas)
                self.assertEqual([item["total"] for item in rolls], totals)
                if following and following[0]["label"] in {basic["label"], check_damage["label"]}:
                    label = following[0]["label"]
                    remaining = following[1:]
                else:
                    damage_label = "重击伤害" if rolls[0]["critical"] == "success" else "伤害"
                    label = f"{planned_attack['label']} · {damage_label}（未命中则忽略）"
                    remaining = following
                self.assertEqual([item["label"] for item in rolls],
                                 [planned_attack["label"], label, *(item["label"] for item in remaining)])

    async def test_archive_repairs_after_streaming_without_replaying_rolls_or_dialogue(self):
        runner = Runner("real", settings={"agents": BUILTINS, "model_roles": DEFAULT_BINDINGS})
        self.engine.runner = runner
        runner.prepare = AsyncMock(return_value={"state": STATE})
        runner.agy = type("Narrator", (), {})()
        prompts = []

        async def stream(prompt):
            prompts.append(prompt)
            if len(prompts) == 1:
                yield '查验木箱。\n' + FREE_NARRATION_ROLL
            else:
                yield ('徽章完好。\n@DIRECTIVES {"summary":"徽章已查验","elapsed_seconds":60,'
                       '"time_reason":"查验木箱","state_directives":["登记徽章"],"memory_note":"原地复位。"}')

        runner.agy.stream = stream
        patch_calls = []
        async def ask(prompt, schema):
            if schema is RECONCILE_SCHEMA:
                return {"memory_note": "软档案备忘。"}
            self.assertIs(schema, STATE_PATCH_SCHEMA)
            bundle = json.loads(prompt.split("以下是本次所需的资料（JSON）\n")[1])
            patch_calls.append(bundle)
            if len(patch_calls) == 1:
                return {"changes": [{"path": ["scene", "evidence", 0], "value_json": '"章"'}], "visual_key": None}
            return {"changes": [{"path": ["scene", "evidence"], "value_json": '["徽章"]'}], "visual_key": None}
        runner.state_runner.ask = ask
        self.act()
        await self.wait_turn()
        record = self.engine.store.latest()
        self.assertEqual(record["memory_note"], "原地复位。")
        self.assertEqual(record["post_state"]["scene"]["evidence"], ["徽章"])
        self.assertEqual([b["text"] for b in record["bubbles"]], ["查验木箱。", "徽章完好。"])
        self.assertEqual(len(prompts), 2)
        self.assertEqual(len(patch_calls), 2)
        self.assertEqual(patch_calls[1]["authoritative_rolls"], record["rolls"])
        self.assertEqual(patch_calls[1]["bubbles"], record["bubbles"])
        self.assertIn("mechanics_repair", patch_calls[1])
        phases = [e["phase"] for e in list(self.client._queue) if e["type"] == "phase_status"]
        self.assertEqual(phases, ["prep", "narrating", "saving", "saving", "idle"])
        self.assertNotIn("prep_context", self.engine.snapshot()["turns"][-1])

    async def test_warm_session_only_sends_new_dice_and_reopens_with_full_checkpoint(self):
        runner = Runner("real", settings={"agents": BUILTINS, "model_roles": DEFAULT_BINDINGS})
        self.engine.runner = runner
        marker = "仅冷启动需要的世界书原文"
        runner.prepare = AsyncMock(return_value={"state": STATE, "worldbook": {"scene.md": marker}})
        runner.state_runner.ask = AsyncMock(return_value={})
        prompts = []
        sessions = []

        @asynccontextmanager
        async def open_session():
            sessions.append([])
            turns = sessions[-1]

            async def send(prompt):
                turns.append(prompt)
                prompts.append(prompt)
                if len(prompts) == 1:
                    yield "来到柜台。\n" + FREE_NARRATION_ROLL
                elif len(prompts) == 2:
                    raise RuntimeError("进程中断")
                elif len(prompts) == 3:
                    yield "徽章是铜制的。\n" + FREE_NARRATION_ROLL
                else:
                    yield '店主点头。\n@DIRECTIVES {"summary":"查验完毕","elapsed_seconds":8,"time_reason":"查验"}'
            yield send

        runner.agy.open_session = open_session
        self.act()
        with self.assertLogs("server.engine", "ERROR"):
            await self.wait_turn()
        frozen = self.engine.store.pending()["rolls"]
        self.assertEqual(len(frozen), 1)
        self.dispatch("retry_turn")
        await self.wait_turn()
        self.assertEqual([len(t) for t in sessions], [2, 2])
        for prompt in (prompts[0], prompts[2]):
            self.assertIn(marker, prompt)
        for prompt in (prompts[1], prompts[3]):
            self.assertNotIn(marker, prompt)
            self.assertNotIn("prior_narration", prompt)
            self.assertIn("new_rolls", prompt)
        cold = json.loads(prompts[2].split("以下是本次所需的资料（JSON）\n")[1])
        self.assertEqual(cold["narration_continuation"]["new_rolls"], frozen)
        self.assertEqual(cold["narration_continuation"]["prior_narration"][0]["text"], "来到柜台。")
        saved = self.engine.store.latest()
        self.assertEqual(saved["rolls"][:1], frozen)
        self.assertEqual([b["text"] for b in saved["bubbles"]], ["来到柜台。", "徽章是铜制的。", "店主点头。"])
        self.assertEqual(saved["timing"]["elapsed_seconds"], 8)
        runner.prepare.assert_awaited_once()
        self.assertIs(runner.state_runner.ask.await_args.args[1], RECONCILE_SCHEMA)
        runner.state_runner.ask.assert_awaited_once()

    async def test_invalid_directives_use_safe_defaults_without_a_bubble(self):
        runner = Runner("real", settings={"agents": BUILTINS, "model_roles": DEFAULT_BINDINGS})
        self.engine.runner = runner
        runner.prepare = AsyncMock(return_value={"state": STATE})
        runner.agy = type("Narrator", (), {})()

        async def stream(prompt):
            yield "查看后放回。\n@DI"
            yield 'RECTIVES {"elapsed_seconds":-9,"state_directives":"伪造"}'
        runner.agy.stream = stream
        runner.state_runner.ask = AsyncMock(return_value={})
        with self.assertLogs("server.engine", "WARNING"):
            self.act()
            await self.wait_turn()
        saved = self.engine.store.latest()
        self.assertEqual(saved["post_state"], STATE)
        self.assertEqual(saved["timing"]["elapsed_seconds"], 0)
        self.assertEqual(saved["directives"]["state_directives"], [])
        self.assertEqual([b["text"] for b in saved["bubbles"]], ["查看后放回。"])
        runner.state_runner.ask.assert_awaited_once()

    async def test_missing_weather_requests_repair_and_commits_corrected_turn(self):
        self.engine.show_model_names({"agents": BUILTINS, "model_roles": DEFAULT_BINDINGS})
        self.engine.store.update_current_state(lambda state: state["scene"].update(weather="北区天气未记录"))
        self.runner.candidates.extend([
            {"summary": "继续赶路", "changes": []},
            {"summary": "继续赶路", "changes": [{"path": ["scene", "weather"], "value": "秋夜微凉，薄雾轻笼"}]},
        ])
        self.runner.release.set()
        self.act()
        await self.wait_turn()
        self.assertEqual(self.runner.prepare_calls, 1)
        self.assertEqual(self.runner.compile_calls, 2)
        repair = self.runner.requests[1][3]
        self.assertEqual(repair["diagnostics"][0]["code"], "missing_weather")
        self.assertEqual(repair["diagnostics"][0]["path"], ["scene", "weather"])
        self.assertEqual(self.engine.store.state()["scene"]["weather"], "秋夜微凉，薄雾轻笼")
        events = [self.client.get_nowait() for _ in range(self.client.qsize())]
        self.assertIn("Codex CLI · gpt-6.2-sol 正在修正无效的状态补丁（1/2），沿用已保存的骰点…",
                      [e.get("message") for e in events])

    async def test_milestone_eligibility_rewinds_with_turn(self):
        self.engine.store.update_current_state(lambda state: state["party"][0].update(class_id="fighter", level=1))
        self.runner.release.set()
        self.runner.candidates.append({
            "summary": "案件结案",
            "changes": [
                {"path": ["party", 0, "pending_level_ups"], "value": 1},
                {"path": ["party", 0, "milestone_reason"], "value": "完成调查"},
            ],
        })
        before = self.engine.snapshot()["state"]["party"][0]
        self.act()
        await self.wait_turn()
        actor = self.engine.snapshot()["state"]["party"][0]
        self.assertEqual(actor["pending_level_ups"], 1)
        self.assertEqual(actor["milestone_reason"], "完成调查")
        self.dispatch("rewind_turn", target_turn_id=0)
        self.assertEqual(self.engine.snapshot()["state"]["party"][0], before)

    async def test_retry_replays_legacy_resolution_with_direct_class_level_edit(self):
        self.runner.candidates.append({"summary": "旧版升级", "changes": [
            {"path": ["party", 0, "level"], "value": 2},
        ]})
        self.act()
        await asyncio.wait_for(self.runner.started.wait(), 2)
        self.engine.worker.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.wait_turn()
        pending = self.engine.store.pending()
        pending["pre_state"]["party"][0].update(class_id="fighter", level=1)
        pending["resolution"] = self.runner.candidates.pop()
        pending.pop("prep_context", None)
        pending["phase"] = "failed"
        self.engine.store.checkpoint(pending)
        self.runner.release.set()
        self.dispatch("retry_turn")
        await self.wait_turn()
        self.assertEqual(self.runner.compile_calls, 0)
        self.assertEqual(self.engine.store.latest()["post_state"]["party"][0]["level"], 2)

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
        self.assertEqual((self.runner.prepare_calls, self.runner.compile_calls), (1, 1))
        self.act()
        self.assertEqual(len(self.engine.snapshot()["turns"]), 2)

    async def test_narration_rolls_pause_stream_and_archive_complete_narration(self):
        self.engine.store.update_current_state(lambda state: state["party"].append(
            {"id": "fenwick", "name": "斐梧", "skill_bonuses": {"察觉": 4}}
        ))
        skill = '@ROLL {"label":"侦听","actor_id":"fenwick","kind":"skill","check":"察觉","die":"1d20"}'
        requests = []

        async def narrate(state, context, action, resolution):
            requests.append(deepcopy(context["narration_continuation"]))
            if len(requests) == 1:
                yield f"@DM\n店主端详徽章。\n{FREE_NARRATION_ROLL}\n"
                yield f"{skill}\n@DM\n未获骰点的猜测。\n{FREE_NARRATION_ROLL}\n"
                yield "未获骰点的后续正文也应被忽略。"
            else:
                pending = self.engine.store.pending()
                self.assertEqual(pending["rolls"], resolution["rolls"])
                self.assertEqual(requests[-1]["new_rolls"], pending["rolls"])
                self.assertEqual(requests[-1]["prior_narration"], pending["narration_bubbles"])
                self.assertEqual(pending["narration_roll_rounds"], 1)
                yield "@fenwick|斐梧\n我听见楼上的脚步。"

        self.runner.narrate = narrate
        self.runner.reconcile = AsyncMock(return_value={"clues": ["我听见楼上的脚步。"]})
        self.act()
        await self.wait_turn()
        record = self.engine.store.latest()
        self.assertEqual([item["formula"] for item in record["rolls"]], ["1d1+2", "1d20+4"])
        self.assertEqual([item["source"] for item in record["rolls"]], ["narration", "narration"])
        self.assertEqual(record["rolls"][0]["total"], 3)
        self.assertEqual(requests[0]["remaining_rolls"], MAX_NARRATION_ROLLS)
        self.assertEqual(requests[1]["remaining_rolls"], MAX_NARRATION_ROLLS - 2)
        self.assertTrue(requests[1]["can_request_rolls"])
        self.assertEqual([b["bubble_id"] for b in record["bubbles"]], ["b1", "b2"])
        self.assertEqual([b["text"] for b in record["bubbles"]], ["店主端详徽章。", "我听见楼上的脚步。"])
        _, reconcile_context, _, reconcile_bubbles = self.runner.reconcile.await_args.args
        self.assertEqual(reconcile_bubbles, record["bubbles"])
        self.assertEqual(reconcile_context["rolls"], record["rolls"])
        self.assertEqual(self.engine.store.state()["quests"], ["我听见楼上的脚步。"])
        events = [self.client.get_nowait() for _ in range(self.client.qsize())]
        self.assertEqual([event["rolls"] for event in events if event["type"] == "dice_results"],
                         [record["rolls"]])
        self.assertEqual([event["bubble_id"] for event in events if event["type"] == "bubble_start"], ["b1", "b2"])
        self.assertEqual([event["type"] for event in events if event["type"] in {"bubble_end", "dice_results"}],
                         ["bubble_end", "dice_results", "bubble_end"])
        self.assertEqual(next(event["turn"]["bubbles"] for event in events if event["type"] == "turn_saved"),
                         record["bubbles"])

    async def test_narration_roll_limits_and_invalid_requests_preserve_prose(self):
        for first_count, second_count in ((1, 1), (MAX_NARRATION_ROLLS + 1, 0)):
            with self.subTest(first_count=first_count, second_count=second_count):
                segments = []

                async def narrate(state, context, action, resolution):
                    continuation = context["narration_continuation"]
                    segments.append(continuation)
                    if len(segments) == 1:
                        yield "开场。\n@ROLL {broken}\n继续开场。\n"
                        yield (FREE_NARRATION_ROLL + "\n") * first_count
                    elif len(segments) <= MAX_NARRATION_ROLL_ROUNDS and second_count:
                        yield "中场。\n" + (FREE_NARRATION_ROLL + "\n") * second_count
                    else:
                        yield f"收尾。\n{FREE_NARRATION_ROLL}\n照常结束。"

                self.runner.narrate = narrate
                with self.assertLogs("server.engine", level="WARNING") as logs:
                    self.act(f"roll-limits-{first_count}")
                    await self.wait_turn()
                self.assertTrue(any("ignored invalid narration dice request" in line for line in logs.output))
                self.assertTrue(any("ignored narration dice request above the limit" in line for line in logs.output))
                self.assertEqual(len(segments), MAX_NARRATION_ROLL_ROUNDS + 1 if second_count else 2)
                self.assertFalse(segments[-1]["can_request_rolls"])
                self.assertEqual(segments[-1]["remaining_rolls"], 0)
                record = self.engine.store.latest()
                self.assertEqual(len(record["rolls"]), min(first_count + (MAX_NARRATION_ROLL_ROUNDS - 1) * second_count, MAX_NARRATION_ROLLS))
                texts = [b["text"] for b in record["bubbles"]]
                self.assertEqual(texts[:2], ["开场。", "继续开场。"])
                self.assertEqual(texts[-2:], ["收尾。", "照常结束。"])
                self.dispatch("rewind_turn", target_turn_id=0)

    async def test_narration_roll_restart_retries_without_reroll_then_regenerates_and_rewinds(self):
        stream_stalled = asyncio.Event()
        contexts = []

        async def narrate(state, context, action, resolution):
            continuation = deepcopy(context["narration_continuation"])
            contexts.append(continuation)
            if not continuation["prior_narration"]:
                yield f"掀开徽章。\n{FREE_NARRATION_ROLL}\n"
            else:
                stream_stalled.set()
                await self.runner.release.wait()
                yield "徽章上有港口公会的标记。"

        self.runner.narrate = narrate
        self.act()
        await asyncio.wait_for(stream_stalled.wait(), 2)
        pending = self.engine.store.pending()
        self.assertEqual(pending["narration_roll_rounds"], 1)
        self.assertEqual(pending["narration_new_rolls"], pending["rolls"])
        events = [self.client.get_nowait() for _ in range(self.client.qsize())]
        self.assertEqual([event["rolls"] for event in events if event["type"] == "dice_results"][-1], pending["rolls"])
        await self.engine.close()
        self.open_engine()
        self.assertEqual(self.engine.snapshot()["pending"]["bubbles"], pending["narration_bubbles"])
        self.runner.release.set()
        self.dispatch("retry_turn", request_id="first")
        await self.wait_turn()
        original = self.engine.store.latest()
        self.assertEqual(len(contexts), 3)
        self.assertEqual(contexts[-1]["new_rolls"], pending["narration_new_rolls"])
        self.assertEqual(contexts[-1]["prior_narration"], pending["narration_bubbles"])
        self.assertEqual(original["rolls"], pending["rolls"])
        self.assertEqual([b["bubble_id"] for b in original["bubbles"]], ["b1", "b2"])

        async def rewritten(state, context, action, resolution):
            self.assertEqual(resolution["rolls"], [])
            self.assertEqual(context["narration_continuation"]["prior_narration"], [])
            yield "店主把徽章收回口袋。"

        self.runner.narrate = rewritten
        self.dispatch("regenerate_narrative", turn_id=original["id"])
        await self.wait_turn()
        replacement = self.engine.store.latest()
        self.assertEqual(replacement["rolls"], [])
        self.assertEqual([b["text"] for b in replacement["bubbles"]], ["店主把徽章收回口袋。"])
        self.assertEqual((self.runner.prepare_calls, self.runner.compile_calls), (1, 2))
        self.dispatch("rewind_turn", target_turn_id=0)
        self.assertIsNone(self.engine.store.latest())
        self.assertEqual(self.engine.store.state(), STATE)

    async def test_regeneration_replaces_damage_and_keeps_subsequent_upgrade(self):
        def initial(state):
            state["party"][0].update(level=1, max_hp=19, spell_slots_lv1=2, max_spell_slots_lv1=2)
        self.engine.store.update_current_state(initial)
        self.runner.release.set()
        self.runner.candidates.append({"changes": [
            {"path": ["party", 0, "hp"], "value": 10},
            {"path": ["party", 0, "spell_slots_lv1"], "value": 1}]})
        self.act()
        await self.wait_turn()
        turn = self.engine.store.latest()
        self.engine.store.update_current_state(lambda state: state["party"][0].update(
            level=2, hp=15, max_hp=24, max_spell_slots_lv1=3, spell_slots_lv1=2))
        self.runner.candidates.append({"changes": [{"path": ["party", 0, "hp"], "value": 12}]})
        self.dispatch("regenerate_narrative", turn_id=turn["id"])
        await self.wait_turn()
        member = self.engine.store.latest()["post_state"]["party"][0]
        self.assertEqual((member["level"], member["hp"], member["max_hp"], member["spell_slots_lv1"]),
                         (2, 17, 24, 3))
        self.assertEqual(self.runner.prepare_calls, 1)
        self.dispatch("rewind_turn", target_turn_id=0)
        self.assertEqual(self.engine.store.state(), turn["pre_state"])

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
        self.assertEqual((self.runner.prepare_calls, self.runner.compile_calls), (1, 2))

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
        self.assertEqual((self.runner.prepare_calls, self.runner.narrate_calls), (1, 1))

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
        self.assertEqual((self.runner.prepare_calls, self.runner.compile_calls, self.runner.narrate_calls), (1, 3, 1))
        self.assertNotIn("mechanics_feedback", self.engine.snapshot()["pending"])
        await self.engine.close()
        self.open_engine()
        self.dispatch("retry_turn", request_id="first")
        await self.wait_turn()
        self.assertEqual(self.runner.requests[-1][1], failed["rolls"])
        self.assertEqual(self.runner.requests[-1][4], failed["completed_bubbles"])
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
        self.runner.release.set()
        self.runner.candidates[:] = [RuntimeError("provider disconnected")]
        with self.assertLogs("server.engine", level="ERROR"):
            self.act()
            await self.wait_turn()
        self.assertEqual(self.runner.compile_calls, 1)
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
        self.assertEqual(request["resolution"], {"rolls": []})
        events = []
        while not self.client.empty():
            events.append(self.client.get_nowait())
        self.assertIn("主持与叙事模型正在演出…", [e.get("message") for e in events])

        # Reopen an older saved direct-inspection turn, then rewrite its entire narrative.
        first.pop("prep_context")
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
        self.assertEqual((self.runner.prepare_calls, self.runner.compile_calls, self.runner.narrate_calls), (2, 2, 2))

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
        npc = {"id": "owen", "name": "欧文·霍尔特", "role": "抄写员", "location": "市场", "attitude": "中立", "hp": 9}
        competing = [{"id": "ann", "name": "安娜·琼斯"}, {"id": "ben", "name": "本杰明·琼斯"}]
        scene = STATE["scene"] | {"prisoners": [{"id": "martin", "name": "马丁·麦克", "hp": 4}]}
        faction = {"name": "抄写员公会", "attitude": "中立", "description": "负责公文。"}
        initial = STATE | {
            "npcs": [npc, *competing], "scene": scene, "factions": [faction],
            "world": [{"title": "旧钟楼", "text": "钟楼位于北区。"}],
        }
        self.engine.store.set_setting("initial_state", initial)
        observed = ("名册写明，欧文已调往旧钟楼，琼斯晌午出城。钟楼位于北区，现由抄写员公会用作档案库。"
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
                {**quotes, "id": "owen", "name": "另一人", "role": "叛徒"},
                {**quotes, "id": "owen", "name": npc["name"], "location": "旧钟楼",
                 "notes": "已调往旧钟楼。", "role": "", "hp": 0},
                {**quotes, "id": "owen", "name": npc["name"], "attitude": "敌对", "public_quote": "敌对"},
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
        self.assertEqual(routine["rolls"], [])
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
        self.assertEqual((self.runner.prepare_calls, self.runner.compile_calls), (2, 3))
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
    def test_milestone_patch_validates_types_bounds_and_combined_cap(self):
        state = deepcopy(STATE)
        state["party"][0].update(class_id="fighter", level=19)
        eligibility = {"path": ["party", 0, "pending_level_ups"], "value": 1}
        reason = {"path": ["party", 0, "milestone_reason"], "value": "结案"}
        updated = apply_mechanics(state, {"changes": [eligibility, reason]})
        self.assertEqual(updated["party"][0]["pending_level_ups"], 1)
        self.assertEqual(updated["party"][0]["milestone_reason"], "结案")
        for change, code in (
            ({**eligibility, "value": True}, "wrong_type"),
            ({**eligibility, "value": 1.0}, "wrong_type"),
            ({**eligibility, "value": -1}, "out_of_bounds"),
            ({**eligibility, "value": 20}, "out_of_bounds"),
            ({**eligibility, "value": 2}, "progression_cap"),
            ({**reason, "value": "长" * 201}, "too_long"),
        ):
            with self.subTest(change=change), self.assertRaises(MechanicsOutputError) as caught:
                apply_mechanics(state, {"changes": [change, {"path": ["party", 0, "hp"], "value": 10}]})
            self.assertEqual(caught.exception.diagnostics[0]["code"], code)
            self.assertEqual(state["party"][0]["hp"], 19)
            self.assertNotIn("pending_level_ups", state["party"][0])

    def test_class_template_level_edits_require_the_level_up_flow(self):
        state = deepcopy(STATE)
        state["party"][0].update(class_id="fighter", level=1)
        resolution = {"changes": [{"path": ["party", 0, "level"], "value": 2}]}
        with self.assertRaises(MechanicsOutputError) as caught:
            apply_mechanics(state, resolution)
        self.assertEqual(caught.exception.diagnostics[0]["code"], "level_managed")
        self.assertEqual(apply_mechanics(state, resolution, allow_legacy_level_edits=True)["party"][0]["level"], 2)
        del state["party"][0]["class_id"]
        self.assertEqual(apply_mechanics(state, resolution)["party"][0]["level"], 2)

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
