import asyncio
import json
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from server.campaign import load_campaign
from server.engine import Engine
from server.main import app
from server.mechanics import MechanicsOutputError, apply_mechanics, mechanics_contract
from server.progression import level_up_character, progression_info, update_prepared_spells
from server.store import Store, encode

from test_api import ROUTE, receive_until
from test_engine import FakeMedia, FakeRunner


def actor(state, character_id):
    return next(person for person in state["party"] if person["id"] == character_id)


def change(path, value):
    return {"path": path, "value": value}


def level_request(character_id="tarka", expected_level=2, **choices):
    return {
        "type": "level_up_character",
        "character_id": character_id,
        "expected_level": expected_level,
        "hp_mode": "fixed",
        **choices,
    }


def preparation_request():
    return {"type": "update_prepared_spells", "character_id": "fenwick", "expected_level": 2,
            "prepared_spells": ["护盾术"]}


class ProgressionRulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            cls.imported, _ = load_campaign(media_dir=Path(directory, "assets"))

    def setUp(self):
        self.state = deepcopy(self.imported)

    def upgrade(self, character_id, **choices):
        character = actor(self.state, character_id)
        if character.get("progression_mode", self.state.get("progression_mode", "milestone")) != "xp":
            character["pending_level_ups"] = max(1, character.get("pending_level_ups", 0))
        info = progression_info(self.state, character)
        if info["subclass_options"]:
            choices.setdefault("subclass", info["subclass_options"][0])
        if info["asi"]:
            choices.setdefault("ability_increases", {"CON": 2})
        if "feat" in choices:
            choices.pop("ability_increases", None)
        level_up_character(self.state, level_request(character_id, character["level"], **choices))
        return actor(self.state, character_id)

    def test_fixed_fighter_hp_and_constitution_retroactivity(self):
        tarka = actor(self.state, "tarka")
        baseline = deepcopy(tarka)
        third = self.upgrade("tarka")
        self.assertEqual(third["level"], 3)
        self.assertTrue(third["subclass"])
        self.assertEqual(third["max_hp"], baseline["max_hp"] + 6 + 3)
        self.assertEqual(third["hp"], baseline["hp"] + 6 + 3)
        self.assertEqual(third["max_hit_dice"], 3)
        self.assertEqual(third["action_surge"], baseline["action_surge"])
        third_max_hp = third["max_hp"]
        fourth = self.upgrade("tarka", ability_increases={"CON": 2})
        self.assertEqual(fourth["max_hp"], third_max_hp + 6 + 3 + 4)
        self.assertEqual(fourth["attributes"]["CON"], 18)
        self.assertEqual(fourth["ability_modifiers"]["CON"], 4)
        self.assertEqual(fourth["saving_throw_bonuses"]["CON"], 6)
        fifth = self.upgrade("tarka")
        self.assertEqual(fifth["proficiency_bonus"], 3)
        self.assertEqual(fifth["saving_throw_bonuses"]["CON"], 7)
        self.assertEqual(fifth["weapon_attacks"]["战斧"]["attack_bonus"], 6)

    def test_roll_is_authoritative_and_failed_choices_leave_state_untouched(self):
        before = deepcopy(self.state)
        with self.assertRaises(ValueError):
            level_up_character(self.state, level_request(subclass="x" * 81))
        self.assertEqual(self.state, before)
        info = progression_info(self.state, actor(self.state, "tarka"))
        self.assertIn(info["rolled_hp"], range(1, 11))
        third = self.upgrade("tarka", hp_mode="roll")
        self.assertEqual(third["max_hp"], actor(before, "tarka")["max_hp"] + info["rolled_hp"] + 3)

    def test_level_advancement_applies_hp_increase_to_zero_current_hp(self):
        actor(self.state, "tarka")["hp"] = 0
        third = self.upgrade("tarka")
        self.assertEqual(third["hp"], 9)

    def test_asi_and_feat_choices_are_exclusive(self):
        self.upgrade("tarka")
        before = deepcopy(self.state)
        for invalid in ({"STR": 3}, {"STR": True}, {"UNKNOWN": 2}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                level_up_character(self.state, level_request(expected_level=3, ability_increases=invalid))
            self.assertEqual(self.state, before)
        with self.assertRaises(ValueError):
            level_up_character(self.state, level_request(expected_level=3, ability_increases={"STR": 2}, feat="警觉"))
        self.assertEqual(self.state, before)
        fourth = self.upgrade("tarka", feat={"name": "警觉", "summary": "记录测试"})
        self.assertEqual(fourth["attributes"], actor(before, "tarka")["attributes"])
        self.assertIn("警觉", str(fourth["feats"]))

    def test_fighter_subclass_unlocks_resources_and_accepts_custom_names(self):
        before = deepcopy(self.state)
        third = self.upgrade("tarka", subclass="战斗大师")
        self.assertEqual(third["subclass"], "战斗大师")
        self.assertIn("战斗卓越", third["feature_notes"])
        self.assertEqual((third["superiority_dice"], third["max_superiority_dice"]), (4, 4))
        self.assertEqual(third["superiority_die"], "1d8")
        self.assertEqual(third["maneuver_dc"], 13)
        self.assertEqual(mechanics_contract(self.state)["resource_caps"]["superiority_dice"], "max_superiority_dice")
        path = ["party", self.state["party"].index(third), "superiority_dice"]
        spent = apply_mechanics(self.state, {"changes": [change(path, 3)]})
        self.assertEqual(actor(spent, "tarka")["superiority_dice"], 3)
        with self.assertRaises(MechanicsOutputError) as raised:
            apply_mechanics(spent, {"changes": [change(path, 5)]})
        self.assertEqual(raised.exception.diagnostics[0]["code"], "resource_cap")
        with self.assertRaises(ValueError):
            level_up_character(self.state, level_request(expected_level=3, subclass="冠军勇士", feat="警觉"))
        self.assertEqual(actor(self.state, "tarka")["subclass"], "战斗大师")
        self.state = before
        third = self.upgrade("tarka", subclass="城防冠军")
        self.assertEqual(third["subclass"], "城防冠军")

    def test_bard_replaces_one_known_spell_and_increases_inspiration_die(self):
        luten = actor(self.state, "luten")
        old_spell = luten["spells"][0]
        if isinstance(old_spell, dict):
            old_spell = old_spell["name"]
        third = self.upgrade(
            "luten", new_spells=[{"name": "暗示术", "level": 2}],
            replace_spell={"old": old_spell, "new": {"name": "隐形术", "level": 2}},
        )
        spell_names = [spell["name"] if isinstance(spell, dict) else spell for spell in third["spells"]]
        self.assertIn("暗示术", spell_names)
        self.assertIn("隐形术", spell_names)
        self.assertNotIn(old_spell, spell_names)
        self.assertEqual(third["max_spell_slots_lv2"], 2)
        self.upgrade("luten", ability_increases={"CHA": 1, "DEX": 1})
        fifth = self.upgrade("luten")
        self.assertIn("d8", fifth["inspiration_die"])
        self.assertEqual(fifth["spell_attack"], 7)
        self.assertEqual(fifth["spell_dc"], 15)

    def test_spellbook_preparation_and_slots_through_ninth_level(self):
        third = self.upgrade("fenwick", new_spells=[{"name": "迷踪步", "level": 2},
                                                 {"name": "蛛网术", "level": 2}])
        self.assertEqual((third["spell_slots_lv1"], third["max_spell_slots_lv1"]), (4, 4))
        self.assertEqual((third["spell_slots_lv2"], third["max_spell_slots_lv2"]), (2, 2))
        self.assertIn("迷踪步", str(third["spellbook"]))
        message = {"character_id": "fenwick", "expected_level": 3, "prepared_spells": ["迷踪步", "护盾术"]}
        update_prepared_spells(self.state, message)
        self.assertEqual(actor(self.state, "fenwick")["prepared_spells"], message["prepared_spells"])
        before = deepcopy(self.state)
        info = progression_info(self.state, actor(self.state, "fenwick"))
        over_limit = [entry["name"] for entry in info["preparation_options"]]
        self.assertGreater(len(over_limit), info["preparation_limit"])
        for invalid in (["未知法术"], ["迷踪步", "迷踪步"], ["火焰箭"], over_limit):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                update_prepared_spells(self.state, {**message, "prepared_spells": invalid})
            self.assertEqual(self.state, before)
        with self.assertRaises(ValueError):
            update_prepared_spells(self.state, {"character_id": "fenwick", "expected_level": 3})
        self.assertEqual(self.state, before)
        for current_level in range(3, 20):
            if current_level in (3, 7, 11, 15, 18):
                self.upgrade("fenwick", feat={"name": f"专长 {current_level}", "summary": "记录测试"})
            else:
                self.upgrade("fenwick")
        fenwick = actor(self.state, "fenwick")
        expected = (4, 3, 3, 3, 3, 2, 2, 1, 1)
        self.assertEqual(tuple(fenwick[f"max_spell_slots_lv{level}"] for level in range(1, 10)), expected)
        self.assertFalse(progression_info(self.state, fenwick)["can_level_up"])

    def test_xp_gates_only_when_selected_and_respects_character_overrides(self):
        tarka = actor(self.state, "tarka")
        self.assertFalse(progression_info(self.state, tarka)["can_level_up"])
        tarka["pending_level_ups"] = 1
        self.assertTrue(progression_info(self.state, tarka)["can_level_up"])
        tarka["pending_level_ups"] = 0
        tarka.pop("xp", None)
        self.state.update(progression_mode="xp", xp=899)
        gate = progression_info(self.state, tarka)
        self.assertEqual(gate["next_level_xp"], 900)
        self.assertFalse(gate["can_level_up"])
        with self.assertRaises(ValueError):
            level_up_character(self.state, level_request(subclass=gate["subclass_options"][0]))
        self.state["xp"] = 900
        tarka["xp"] = 899
        self.assertFalse(progression_info(self.state, tarka)["can_level_up"])
        tarka.update(progression_mode="milestone", pending_level_ups=1)
        milestone = progression_info(self.state, tarka)
        self.assertTrue(milestone["can_level_up"])
        self.assertEqual(milestone["xp"], 899)
        tarka.update(progression_mode="xp", xp=900, pending_level_ups=0)
        self.assertTrue(progression_info(self.state, tarka)["can_level_up"])
        tarka["next_level_xp"] = 1500
        custom = progression_info(self.state, tarka)
        self.assertEqual(custom["next_level_xp"], 1500)
        self.assertFalse(custom["can_level_up"])
        tarka["xp"] = 1500
        self.assertTrue(progression_info(self.state, tarka)["can_level_up"])


class ProgressionMechanicsTests(unittest.TestCase):
    def setUp(self):
        self.state = {"party": [{"id": "luten", "xp": 300}],
                      "scene": {"enemies": [{"id": "foe", "name": "Foe", "hp": 1}]}, "inventory": []}

    def test_party_xp_uses_its_own_inclusive_integer_bounds(self):
        for xp in (0, 10001, 355000):
            with self.subTest(xp=xp):
                edited = apply_mechanics(self.state, {"changes": [change(["party", 0, "xp"], xp)]})
                self.assertEqual(edited["party"][0]["xp"], xp)
                self.assertEqual(self.state["party"][0]["xp"], 300)
        for xp in (-1, 355001, True, 12.5, "300"):
            with self.subTest(xp=xp), self.assertRaises(MechanicsOutputError) as raised:
                apply_mechanics(self.state, {"changes": [change(["party", 0, "xp"], xp)]})
            self.assertEqual(raised.exception.diagnostics[0]["path"], ["party", 0, "xp"])

    def test_xp_exception_does_not_widen_any_other_path(self):
        for path in (["xp"], ["scene", "xp"], ["party", 0, "gold"], ["scene", "round"],
                     ["scene", "enemies", 0, "hp"]):
            with self.subTest(path=path):
                with self.assertRaises(MechanicsOutputError):
                    apply_mechanics(self.state, {"changes": [change(path, 10001)]})
        edited = apply_mechanics(self.state, {"changes": [change(["party", 0, "gold"], 10000)]})
        self.assertEqual(edited["party"][0]["gold"], 10000)

    def test_high_level_spell_slot_caps_use_the_ordinary_resource_validation(self):
        edited = apply_mechanics(self.state, {"changes": [change(["party", 0, "max_spell_slots_lv9"], 1),
                                                           change(["party", 0, "spell_slots_lv9"], 1)]})
        with self.assertRaises(MechanicsOutputError) as raised:
            apply_mechanics(edited, {"changes": [change(["party", 0, "spell_slots_lv9"], 2)]})
        self.assertEqual(raised.exception.diagnostics[0]["path"], ["party", 0, "spell_slots_lv9"])


class ProgressionStoreTests(unittest.TestCase):
    def test_legacy_backfill_preserves_edited_spell_lists_and_spent_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            state, _ = load_campaign(media_dir=Path(directory, "assets"))
            fenwick = actor(state, "fenwick")
            fenwick.update(hp=2, ac=12, xp=0, spell_slots_lv1=0, spellbook=[], prepared_spells=[])
            fenwick.pop("hit_die_type")
            fenwick.pop("spellcasting_type")
            path = Path(directory, "legacy.sqlite3")
            with closing(Store(path, default_preset="default")) as store, store.db:
                store.db.execute("INSERT INTO settings VALUES ('initial_state', ?)", (encode(state),))
                record = {"pre_state": state, "post_state": state}
                store.db.executemany(
                    "INSERT INTO turns(request_id, active, record) VALUES (?, ?, ?)",
                    [("active", 1, encode(record)), ("rewound", 0, encode(record))],
                )
                store.db.execute("INSERT INTO pending VALUES (1, ?)", (encode({"pre_state": state}),))

            with closing(Store(path)) as upgraded:
                snapshots = [upgraded.setting("initial_state"), upgraded.pending()["pre_state"]]
                for (payload,) in upgraded.db.execute("SELECT record FROM turns"):
                    record = json.loads(payload)
                    snapshots.extend((record["pre_state"], record["post_state"]))
                for snapshot in snapshots:
                    revised = actor(snapshot, "fenwick")
                    self.assertEqual(revised["class_id"], "wizard")
                    self.assertEqual(revised["spellcasting_type"], "prepared")
                    for key in ("hp", "ac", "xp", "spell_slots_lv1", "spellbook", "prepared_spells"):
                        self.assertEqual(revised[key], fenwick[key])
            with closing(Store(path)) as reopened:
                self.assertEqual(reopened.db.total_changes, 0)

    def test_current_snapshot_persists_before_and_after_a_turn(self):
        initial = {"campaign_id": "test", "party": [{"id": "alix", "level": 2}], "scene": {}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "progression.sqlite3")
            with closing(Store(path, initial, "default")) as store:
                store.update_current_state(lambda state: state["party"][0].update(level=3))
                before_turn = store.state()
                self.assertEqual(before_turn["party"][0]["level"], 3)
                job = {"request_id": "first", "regenerate": False, "pre_state": before_turn}
                store.begin(job)
                record = {"id": job["id"], "pre_state": before_turn, "post_state": before_turn,
                          "rolls": [{"total": 13}]}
                store.finish(record)
                with store.db:
                    store.db.execute("UPDATE turns SET record = json_remove(record, '$.id') WHERE id = ?", (job["id"],))
                store.update_current_state(lambda state: state["party"][0].update(level=4))
                self.assertEqual(store.latest()["pre_state"], before_turn)
                self.assertEqual(store.latest()["rolls"], [{"total": 13}])

            with closing(Store(path)) as reopened:
                self.assertEqual(reopened.state()["party"][0]["level"], 4)
                reopened.rewind(0)
                self.assertEqual(reopened.state(), before_turn)
                self.assertEqual(reopened.records(), [])

    def test_failed_current_snapshot_edit_is_atomic(self):
        initial = {"campaign_id": "test", "party": [{"id": "alix", "level": 2}]}

        def broken_edit(state):
            state["party"][0]["level"] = 3
            raise ValueError("bad progression choice")

        with tempfile.TemporaryDirectory() as directory:
            with closing(Store(Path(directory, "atomic.sqlite3"), initial, "default")) as store:
                with self.assertRaisesRegex(ValueError, "bad progression choice"):
                    store.update_current_state(broken_edit)
                self.assertEqual(store.state(), initial)


class ProgressionWebSocketTests(unittest.TestCase):
    def test_upgrade_broadcasts_and_rolls_back_with_the_active_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory, "progression.sqlite3")

            def loader():
                state, private = load_campaign(media_dir=Path(directory, "assets"))
                actor(state, "tarka").update(xp=0, pending_level_ups=1, milestone_reason="解开潮钟谜团")
                return state, private

            self.enterContext(patch.dict("os.environ", {"TRPG_MODE": "mock", "TRPG_DB_PATH": str(db)}))
            self.enterContext(patch("server.main.load_campaign", loader))
            with TestClient(app, base_url="http://127.0.0.1") as client:
                with client.websocket_connect(ROUTE) as first, client.websocket_connect(ROUTE) as second:
                    baseline = receive_until(first, "init_state")
                    receive_until(second, "init_state")
                    self.assertEqual(set(baseline["progression"]), {"fenwick", "tarka", "luten"})
                    self.assertTrue(baseline["progression"]["tarka"]["can_level_up"])
                    first.send_json({"type": "player_action", "mode": "ic", "text": "我查看箱子",
                                     "request_id": "progression-action"})
                    turn = receive_until(first, "turn_saved")["turn"]
                    receive_until(second, "turn_saved")
                    before = client.get("/api/state").json()
                    subclass = before["progression"]["tarka"]["subclass_options"][0]
                    first.send_json(level_request(subclass=subclass, request_id="upgrade"))
                    saved = receive_until(first, "init_state")
                    self.assertEqual(receive_until(second, "init_state")["state"], saved["state"])
                    self.assertEqual(receive_until(first, "character_updated")["request_id"], "upgrade")
                    self.assertEqual(actor(saved["state"], "tarka")["level"], 3)
                    self.assertEqual(saved["turns"], before["turns"])
                    self.assertEqual(saved["turns"][-1]["id"], turn["id"])
                    first.send_json(level_request(subclass=subclass, request_id="stale"))
                    error = first.receive_json()
                    self.assertEqual(error["type"], "error")
                    self.assertEqual(error["request_id"], "stale")
                    self.assertEqual(client.get("/api/state").json()["state"], saved["state"])
                    first.send_json(preparation_request())
                    prepared = receive_until(first, "init_state")
                    self.assertEqual(receive_until(second, "init_state")["state"], prepared["state"])
                    receive_until(first, "character_updated")
                    self.assertEqual(actor(prepared["state"], "fenwick")["prepared_spells"], ["护盾术"])
                    export = client.get("/api/export").text
                    self.assertIn("3 级", export)
                    self.assertIn(subclass, export)
                    self.assertIn("里程碑", export)
                    self.assertIn("XP 0", export)
                    self.assertIn("已准备法术 · 护盾术", export)
                    self.assertIn("法术书", export)

                    first.send_json({"type": "regenerate_narrative", "turn_id": turn["id"]})
                    regenerated = receive_until(first, "turn_saved")
                    self.assertEqual(regenerated["state"]["party"], prepared["state"]["party"])
                    self.assertEqual(regenerated["turn"]["rolls"], turn["rolls"])

            with TestClient(app, base_url="http://127.0.0.1") as client, client.websocket_connect(ROUTE) as ws:
                reopened = receive_until(ws, "init_state")
                self.assertEqual(reopened["state"], regenerated["state"])
                ws.send_json({"type": "rewind_turn", "target_turn_id": 0})
                self.assertEqual(receive_until(ws, "init_state")["state"], baseline["state"])


class ProgressionEngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_unsupported_class_exposes_inherited_xp_without_enabling_player_edits(self):
        state = {
            "campaign_id": "test",
            "progression_mode": "xp",
            "xp": 900,
            "party": [{"id": "alix", "name": "Alix", "level": 2, "class_id": "rogue", "next_level_xp": 1200}],
            "scene": {},
        }
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory, "xp-only.sqlite3"), state, "default")
            engine = Engine(store, {"presets": {"default": "default"}}, FakeRunner(), FakeMedia, "mock")
            try:
                info = engine.snapshot()["progression"]["alix"]
                self.assertIs(info["xp_only"], True)
                self.assertFalse(info["can_level_up"])
                self.assertEqual(info["xp_mode"], "xp")
                self.assertEqual(info["xp"], 900)
                self.assertEqual(info["next_level_xp"], 1200)
                with self.assertRaises(ValueError):
                    level_up_character(state, level_request("alix"))
                with self.assertRaises(ValueError):
                    update_prepared_spells(state, {**preparation_request(), "character_id": "alix"})
                self.assertEqual(actor(state, "alix")["level"], 2)
            finally:
                await engine.close()

    async def test_busy_and_failed_pending_jobs_reject_progression(self):
        with tempfile.TemporaryDirectory() as directory:
            state, private = load_campaign(media_dir=Path(directory, "assets"))
            runner = FakeRunner()
            store = Store(Path(directory, "blocked.sqlite3"), state, private["default_preset"])
            engine = Engine(store, private, runner, FakeMedia, "mock")
            try:
                observer = engine.attach()
                baseline = await observer.get()
                direct_client = asyncio.Queue()
                subclass = baseline["progression"]["tarka"]["subclass_options"][0]
                runner.fail = True
                engine.dispatch({"type": "player_action", "text": "我驻足", "request_id": "busy"}, observer)
                await asyncio.wait_for(runner.started.wait(), 2)
                self.assertTrue(engine.busy())
                for message in (level_request(subclass=subclass), preparation_request()):
                    engine.dispatch(message, direct_client)
                    self.assertEqual(direct_client.get_nowait()["type"], "error")
                self.assertEqual(store.state(), baseline["state"])

                runner.release.set()
                await asyncio.wait_for(engine.worker, 2)
                self.assertFalse(engine.busy())
                self.assertEqual(store.pending()["phase"], "failed")
                for message in (level_request(subclass=subclass), preparation_request()):
                    engine.dispatch(message, direct_client)
                    self.assertEqual(direct_client.get_nowait()["type"], "error")
                self.assertEqual(store.state(), baseline["state"])
            finally:
                await engine.close()

