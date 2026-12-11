import json
import unittest
from copy import deepcopy
from tempfile import TemporaryDirectory

from server.library import BUILTIN_RULESET, DEFAULT_RULESET, Library, character, initialize_character, ruleset
from server.progression import level_up_character, progression_info


PHB_NAMES = """Actor|Alert|Athlete|Charger|Crossbow Expert|Defensive Duelist|Dual Wielder|Dungeon Delver|Durable|
Elemental Adept|Grappler|Great Weapon Master|Healer|Heavily Armored|Heavy Armor Master|Inspiring Leader|Keen Mind|
Lightly Armored|Linguist|Lucky|Mage Slayer|Magic Initiate|Martial Adept|Medium Armor Master|Mobile|Moderately Armored|
Mounted Combatant|Observant|Polearm Master|Resilient|Ritual Caster|Savage Attacker|Sentinel|Sharpshooter|Shield Master|
Skilled|Skulker|Spell Sniper|Tavern Brawler|Tough|War Caster|Weapon Master""".replace("\n", "").split("|")
TIDE = {"name": "潮声", "summary": "选择体质或感知 +1，可辨认潮汐。", "aliases": ["Tide", "听潮"],
        "prerequisite": "具备中甲熟练", "ability_options": ["CON", "WIS"]}
HOUSE = {"id": "port", "name": "港口规则", "feats": [TIDE]}


def fighter_state():
    actor = initialize_character(character({
        "id": "scout", "name": "斥候", "class_id": "fighter", "level": 3, "pending_level_ups": 1,
        "attributes": {"CON": 13}, "hp": 17, "max_hp": 22,
    }), {})
    return {"party": [actor], "ruleset_id": "port"}


def advance(state, feat, rule=HOUSE, **extra):
    return level_up_character(state, {"character_id": "scout", "expected_level": state["party"][0]["level"],
                                      "hp_mode": "fixed", "feat": feat, **extra}, rule)


class FeatTests(unittest.TestCase):
    def test_phb_catalog_is_complete_and_normalized(self):
        entries = ruleset(BUILTIN_RULESET)["feats"]
        by_english = {entry["aliases"][0]: entry for entry in entries}
        assert len(entries) == len(PHB_NAMES) == 42
        assert set(by_english) == set(PHB_NAMES)
        assert entries == BUILTIN_RULESET["feats"]
        assert {name: entry["ability_options"] for name, entry in by_english.items() if "ability_options" in entry} == {
            "Actor": ["CHA"], "Athlete": ["STR", "DEX"], "Durable": ["CON"], "Heavily Armored": ["STR"],
            "Heavy Armor Master": ["STR"], "Keen Mind": ["INT"], "Lightly Armored": ["STR", "DEX"], "Linguist": ["INT"],
            "Moderately Armored": ["STR", "DEX"], "Observant": ["INT", "WIS"],
            "Resilient": ["STR", "DEX", "CON", "INT", "WIS", "CHA"], "Tavern Brawler": ["STR", "CON"],
            "Weapon Master": ["STR", "DEX"],
        }
        assert {name for name, entry in by_english.items() if entry.get("prerequisite")} == {
            "Defensive Duelist", "Elemental Adept", "Grappler", "Heavily Armored", "Heavy Armor Master", "Inspiring Leader",
            "Medium Armor Master", "Moderately Armored", "Ritual Caster", "Skulker", "Spell Sniper", "War Caster",
        }

    def test_feat_import_preview_persistence_index_and_legacy(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        lib = Library(directory.name)
        item = lib.preview("rulesets", {"filename": "port.json", "text": json.dumps({
            **HOUSE, "feats": [{**TIDE, "ability_options": ["体质", "wis"]}],
        })})
        assert item["feats"] == [TIDE]
        lib.create("rulesets", item)
        assert lib.get("rulesets", "port") == item
        old_path = lib.path("rulesets", "old")
        old_path.write_text('{"id":"old","name":"旧规则"}', encoding="utf-8")
        assert lib.get("rulesets", "old")["feats"] == ruleset({"name": "旧规则"})["feats"] == []
        index = lib.index()["rulesets"]
        assert {row["id"]: row["feat_count"] for row in index} == {DEFAULT_RULESET: 42, "port": 1, "old": 0}
        assert all("feats" not in row for row in index)
        assert lib.preview("characters", {"filename": "scout.md", "text": "# 斥候\n## 专长\n- 警觉\n- 潮声：辨认潮汐。"})["feats"] == [
            "警觉", {"name": "潮声", "summary": "辨认潮汐。"},
        ]

    def test_invalid_feat_catalog_rejected(self):
        for feats in [
            None, {}, ["Tide"], [{"name": " ", "summary": "x"}], [{"name": "Tide"}], [{**TIDE, "summary": 1}],
            [{**TIDE, "aliases": "x"}], [{**TIDE, "aliases": [" "]}], [{**TIDE, "aliases": [" 潮声"]}],
            [{**TIDE, "aliases": ["a", "A"]}], [TIDE, {**TIDE, "name": "TIDE", "aliases": []}],
            [TIDE, {**TIDE, "name": "Other", "aliases": [" tide "]}], [{**TIDE, "prerequisite": {}}],
            [{**TIDE, "ability_options": "CON"}], [{**TIDE, "ability_options": []}],
            [{**TIDE, "ability_options": ["CHA", "魅力"]}], [{**TIDE, "ability_options": ["other"]}],
        ]:
            with self.subTest(feats=feats), self.assertRaises(ValueError):
                ruleset({**HOUSE, "feats": feats})

    def test_partial_snapshots_only_inherit_missing_builtin_fields(self):
        state = fighter_state()
        actor = state["party"][0]
        for rule, total in [(None, 0), ({}, 0), ({"id": "legacy"}, 0), ({"id": DEFAULT_RULESET, "spells": []}, 42),
                            ({"id": DEFAULT_RULESET, "feats": []}, 0), ({"id": DEFAULT_RULESET, "feats": [TIDE]}, 1)]:
            info = progression_info(state, actor, rule)
            assert len(info["feat_options"]) == info["feat_list_source"]["total_feats"] == total
            if rule and "spells" in rule:
                assert info["spell_list_source"]["total_spells"] == 0
        state["ruleset_id"] = DEFAULT_RULESET
        assert progression_info(state, actor)["feat_list_source"]["total_feats"] == 42

    def test_catalog_alias_uses_authoritative_summary_and_recalculates_hp(self):
        state = fighter_state()
        actor = advance(state, {"name": "  TiDe ", "summary": "过期说明", "ability": "CON", "from_catalog": True,
                                "ruleset_id": "port"})
        learned = actor["feats"][0]
        assert learned == {"name": "潮声", "aliases": TIDE["aliases"], "summary": TIDE["summary"], "ability": "CON"}
        assert character(actor)["feats"] == [learned]
        assert actor["feature_notes"]["潮声"] == TIDE["summary"]
        assert actor["attributes"]["CON"] == 14 and actor["ability_modifiers"]["CON"] == 2
        assert actor["saving_throw_bonuses"]["CON"] == 4
        assert (actor["hp"], actor["max_hp"]) == (28, 33)  # d10 fixed 6 + CON 2 + three previous levels
        renamed = {**HOUSE, "feats": [{**TIDE, "name": "潮音", "aliases": ["TIDE"]}]}
        assert progression_info(state, actor, renamed)["feat_options"][0]["owned"]

    def test_imported_alias_blocks_catalog_and_manual_duplicates(self):
        state = fighter_state()
        actor = state["party"][0]
        for learned in [" tide ", {"name": "听潮", "summary": "旧说明"}]:
            actor["feats"] = [learned]
            info = progression_info(state, actor, HOUSE)
            assert info["feat_list_source"] == {"id": "port", "name": "港口规则", "total_feats": 1}
            assert info["feat_options"] == [{**TIDE, "owned": True}]
            for selection in [{"name": "潮声", "from_catalog": True, "ability": "WIS"}, {"name": "TiDe", "summary": "微调效果"}]:
                before = deepcopy(state)
                with self.subTest(learned=learned, selection=selection), self.assertRaisesRegex(ValueError, "已经拥有"):
                    advance(state, selection)
                assert state == before

    def test_invalid_selections_are_atomic(self):
        for changes, rule, extra in [
            ({"ruleset_id": "different"}, HOUSE, {}), ({}, {"id": "empty"}, {}),
            ({"name": "Alert"}, HOUSE, {}), ({"ability": None}, HOUSE, {}), ({"ability": "STR"}, HOUSE, {}),
            ({}, HOUSE, {"ability_increases": {"DEX": 2}}), ({"from_catalog": "true"}, HOUSE, {}),
            ({"from_catalog": False, "summary": "微调"}, HOUSE, {}),
            ({}, {**HOUSE, "feats": [{"name": "Tide", "summary": "普通专长"}]}, {}),
        ]:
            with self.subTest(changes=changes, rule=rule, extra=extra):
                state = fighter_state()
                before = deepcopy(state)
                selection = {"name": "Tide", "from_catalog": True, "ability": "CON", **changes}
                with self.assertRaises(ValueError):
                    advance(state, selection, rule, **extra)
                assert state == before

    def test_cap_and_non_asi_rejected_without_consuming_level(self):
        state = fighter_state()
        actor = state["party"][0]
        actor["attributes"]["CON"] = 20
        feat = {"name": "潮声", "from_catalog": True, "ability": "CON"}
        before = deepcopy(state)
        with self.assertRaisesRegex(ValueError, "20"):
            advance(state, feat)
        assert state == before
        actor["level"] = 4
        with self.assertRaisesRegex(ValueError, "本等级"):
            advance(state, feat)
        assert actor["pending_level_ups"] == 1

    def test_custom_and_non_half_feats_do_not_change_abilities(self):
        for feat, rule, expected in [
            ({"name": " Tide ", "summary": " 微调 "}, HOUSE, "微调"),
            ({"name": "房规", "summary": "自定义效果"}, {"id": "empty"}, "自定义效果"),
            ({"name": "Tide", "from_catalog": True}, {**HOUSE, "feats": [{"name": "Tide", "summary": "普通效果"}]}, "普通效果"),
        ]:
            with self.subTest(feat=feat, rule=rule, expected=expected):
                state = fighter_state()
                scores = state["party"][0]["attributes"].copy()
                actor = advance(state, feat, rule)
                assert actor["feats"] == [{"name": feat["name"].strip(), "summary": expected}]
                assert actor["attributes"] == scores
                assert actor["max_hp"] == 29
