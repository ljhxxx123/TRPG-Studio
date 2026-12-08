import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from server.character_bonuses import CAMPAIGN_ID
from server.library import DEFAULT_RULESET, Library
from server.progression import add_progression_defaults, progression_info, update_prepared_spells
from server.store import Store


class LibraryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.library = Library(self.root)

    def test_builtin_rows_and_waterdeep_loader_are_preserved(self):
        index = self.library.index()
        self.assertEqual(index["rulesets"][0]["id"], DEFAULT_RULESET)
        self.assertEqual(index["campaigns"][0]["id"], CAMPAIGN_ID)
        state, private = self.library.load_campaign(CAMPAIGN_ID)
        self.assertEqual([a["id"] for a in state["party"]], ["luten", "fenwick", "tarka"])
        self.assertEqual(state["campaign_id"], CAMPAIGN_ID)
        self.assertEqual(private["ruleset"]["id"], DEFAULT_RULESET)

    def test_preview_and_concurrent_creation_do_not_overwrite(self):
        data = self.library.preview("rulesets", {
            "filename": "House.md",
            "text": "---\nid: house\nprogression_mode: xp\n---\n# House\nRoll it.\n",
        })
        self.assertEqual(data["reference_text"], "Roll it.")
        self.assertEqual(list(self.root.iterdir()), [])

        def persist(name):
            try:
                return self.library.create("rulesets", {**data, "name": name})
            except FileExistsError:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            saved = [entry for entry in executor.map(persist, ["House A", "House B"]) if entry]
        self.assertEqual(len(saved), 1)
        self.assertEqual(self.library.get("rulesets", "house"), saved[0])
        self.assertEqual(self.library.index()["rulesets"][1]["name"], saved[0]["name"])
        self.assertEqual(len(list((self.root / "library" / "rulesets").iterdir())), 1)

    def test_chinese_and_english_character_markdown(self):
        chinese = """# 林 — 玩家角色卡
- **职业 / 等级**：Lv.2 吟游诗人
| 力量 STR | 敏捷 DEX | 体质 CON | 智力 INT | 感知 WIS | 魅力 CHA |
| --- | --- | --- | --- | --- | --- |
| 8 (-1) | 14 (+2) | 12 (+1) | 10 (+0) | 13 (+1) | 16 (+3) |
- **生命值（HP）**：10 / 15
- **熟练技能（+2）**：
  - 杂技 +4｜游说 +5
- **非熟练检定**：威吓 +4
- **1 环已知法术**：
  - 《动物交谈》（仪式）
"""
        parsed = self.library.preview("characters", {"filename": "sheet.md", "text": chinese})
        self.assertEqual(parsed["name"], "林")
        self.assertEqual(parsed["class_id"], "bard")
        self.assertEqual(parsed["attributes"]["CHA"], 16)
        self.assertEqual(parsed["level"], 2)
        self.assertEqual((parsed["hp"], parsed["max_hp"]), (10, 15))
        self.assertEqual(parsed["skill_proficiencies"], ["杂技", "游说"])
        self.assertEqual(parsed["spells"], [{"name": "动物交谈", "level": 1, "ritual": True}])
        english = """# Character Sheet: Rowan
- Class & Level: Wizard 3
- Armor Class: 12
- Skill Proficiencies: Arcana, History
| Ability | Score |
| --- | --- |
| Intelligence | 16 (+3) |
## Spellbook
- Shield
"""
        parsed = self.library.preview("characters", {"filename": "rowan.md", "text": english})
        self.assertEqual(parsed["name"], "Rowan")
        self.assertEqual(parsed["class_id"], "wizard")
        self.assertEqual(parsed["level"], 3)
        self.assertEqual(parsed["attributes"]["INT"], 16)
        self.assertEqual(parsed["skill_proficiencies"], ["奥秘", "历史"])
        self.assertEqual(parsed["spellbook"], [{"name": "Shield"}])

    def test_markdown_character_prose_features_bonuses_and_inline_stats_survive_editing(self):
        source = """# 苏叶
- 职业：3 级牧师
- HP 11 / 20 · AC 16 · Speed 25 ft.
## 背景
苏叶曾在边境替旅人带路。

她现在在寻找一位失踪的朋友。
## 特性
- **守护**：随身携带一枚银铃。
- **敏锐感官**
  她能辨认林中的鸟鸣。
## 熟练技能
- 察觉 +6、隐匿 −1
## 技能
| 技能 | 加值 |
| --- | --- |
| 奥秘 | +3 |
## Saving Throws
- Wisdom +5, Strength -2
## 豁免熟练
- 感知 +5
"""
        before = self.library.preview("characters", {"text": source, "filename": "su.md"})
        self.assertEqual((before["hp"], before["max_hp"], before["ac"], before["speed"]), (11, 20, 16, 25))
        self.assertEqual(before["background"], "苏叶曾在边境替旅人带路。\n\n她现在在寻找一位失踪的朋友。")
        self.assertEqual(before["feature_notes"], {"守护": "随身携带一枚银铃。", "敏锐感官": "她能辨认林中的鸟鸣。"})
        self.assertEqual(before["skill_bonuses"], {"察觉": 6, "隐匿": -1, "奥秘": 3})
        self.assertEqual(before["saving_throw_bonuses"], {"WIS": 5, "STR": -2})
        self.assertEqual(before["saving_proficiencies"], ["WIS"])
        edited = {**before, "name": "苏叶·银铃", "ac": 17}
        self.assertEqual(self.library.preview("characters", {"data": edited}), edited)
        saved = self.library.create("characters", edited)
        self.assertEqual(self.library.get("characters", saved["id"]), edited)
        actor = self.library.add_character({"party": []}, saved)
        self.assertEqual(actor["saving_throw_bonuses"]["STR"], -2)
        self.assertEqual(actor["skill_bonuses"]["察觉"], 6)

    def test_markdown_module_metadata_and_rules_plain_text_survive_editing(self):
        raw_rule = "只有失败会带来后果时才要求检定。\n\n队伍先说明行动目标。"
        rule = self.library.preview("rulesets", {"text": raw_rule, "filename": "local.txt"})
        self.assertEqual(rule["reference_text"], raw_rule)
        rule = {**rule, "name": "调查规则", "progression_mode": "xp"}
        self.assertEqual(self.library.create("rulesets", rule), rule)
        module = """---
id: lighthouse
ruleset_id: local
scene:
  location: 旧港灯塔
  time: 第 2 日 · 18:00
  weather: 海雾
worldbook:
  lighthouse.md: 灯塔由守夜人维护。
quests:
  - 调查失落的信件
presets:
  harbor: 多写来自海岸的声音。
---
# 灯塔传讯

灯塔的门突然合上。
"""
        before = self.library.preview("campaigns", {"text": module, "filename": "lighthouse.md"})
        self.assertEqual(before["scene"]["description"], "灯塔的门突然合上。")
        self.assertEqual(before["scene"]["weather"], "海雾")
        self.assertEqual(before["progression_mode"], "xp")
        edited = {**before, "scene": {**before["scene"], "weather": "雨雾"}}
        self.assertEqual(self.library.preview("campaigns", {"data": edited}), edited)
        self.assertEqual(self.library.create("campaigns", edited), edited)
        state, private = self.library.load_campaign("lighthouse")
        self.assertEqual(state["scene"]["weather"], "雨雾")
        self.assertEqual(private["worldbook"]["lighthouse.md"], "灯塔由守夜人维护。")
        self.assertEqual(private["ruleset"]["reference_text"], raw_rule)

    def test_library_character_with_legacy_id_and_name_is_not_backfilled(self):
        state = {"campaign_id": CAMPAIGN_ID, "party": []}
        actor = self.library.add_character(state, {
            "id": "luten", "name": "露弦·桥音", "level": 2, "class_id": "fighter",
            "attributes": {"STR": 18}, "weapon_attacks": {"刺剑": {"attack_bonus": 3, "damage": "1d8"}},
        })
        add_progression_defaults(state)
        self.assertEqual(actor["class_id"], "fighter")
        self.assertEqual(actor["role"], "fighter")
        self.assertEqual(actor["saving_proficiencies"], ["STR", "CON"])
        self.assertNotIn("casting_ability", actor)
        self.assertNotIn("feature_notes", actor)

    def test_campaign_seed_binding_and_prepared_spell_roundtrip(self):
        rule = self.library.create("rulesets", {
            "name": "House Rules", "id": "house", "system": "House D&D",
            "progression_mode": "xp", "rules_contract": "Use the agreed modifications.",
        })
        hero = self.library.create("characters", {
            "name": "Mira", "class_id": "wizard", "level": 3, "attributes": {"INT": 16, "DEX": 14},
            "skill_proficiencies": ["Arcana"], "spell_slots_lv1": 2, "max_spell_slots_lv1": 4,
            "spellbook": [{"name": "Shield", "level": 1}, {"name": "Alarm", "level": 1, "ritual": True}],
            "prepared_spells": ["Shield"],
        })
        self.library.create("campaigns", {
            "id": "hollow", "name": "The Hollow", "ruleset_id": rule["id"], "character_ids": [hero["id"]],
            "scene": {"location": "The woods", "time": "第 2 日 · 12:00", "weather": "Rain", "description": "Mist."},
            "world": {"Woods": "A landmark."}, "worldbook": {"secret.md": "DM text"},
            "presets": {"noir": "Spare prose."},
        })
        directory = self.library.campaign_directory("hollow")
        self.assertTrue((directory / "assets").is_dir())
        store = Store(directory / "studio.mock.sqlite3", campaign_loader=lambda: self.library.load_campaign("hollow"))
        self.addCleanup(store.close)
        state = store.setting("initial_state")
        private = store.setting("private_context")
        self.assertEqual(state["campaign_id"], "hollow")
        self.assertEqual(state["campaign_name"], "The Hollow")
        self.assertEqual(state["progression_mode"], "xp")
        self.assertEqual(state["ruleset_id"], "house")
        self.assertNotIn("worldbook", state)
        self.assertEqual(private["worldbook"], {"secret.md": "DM text"})
        self.assertEqual(private["ruleset"], rule)
        self.assertEqual(store.setting("preset"), "noir")
        actor = state["party"][0]
        self.assertEqual(actor["initiative_bonus"], 2)
        self.assertEqual(actor["skill_bonuses"]["奥秘"], 5)
        self.assertEqual(actor["spell_dc"], 13)
        self.assertEqual(actor["spell_slots_lv1"], 2)
        self.assertEqual(actor["spell_slots_lv2"], 2)
        self.assertEqual(actor["rituals"], ["Alarm"])
        self.assertEqual(progression_info(state, actor)["preparation_limit"], 6)
        update_prepared_spells(state, {"character_id": "mira", "expected_level": 3, "prepared_spells": ["Alarm"]})
        self.assertEqual(actor["spells"], ["Alarm"])
        self.assertEqual(self.library.load_campaign("hollow")[0]["party"][0]["spells"], ["Shield"])

    def test_rejects_unsafe_ids_and_malformed_nested_inputs(self):
        for identifier in ("../outside", "foo/bar", "C:\\outside", "con", "x.", "UPPER", 0):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                self.library.create("characters", {"id": identifier, "name": "Hero"})
        for invalid in (
            {"scene": {"enemies": ["Not an actor"]}},
            {"scene": {"initiative": [{"id": "enemy", "initiative": True}]}},
            {"npcs": [{"name": "Foe", "hp": 20, "max_hp": 10}]},
            {"world": [{"title": "Missing text"}]},
            {"factions": [{"name": "Invalid", "description": {"bad": True}}]},
            {"worldbook": {"chapter.md": ["Invalid"]}},
            {"presets": {"../invalid": "Oops"}},
            {"presets": {"good": "Text"}, "default_preset": "missing"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.library.create("campaigns", {"name": "Invalid", **invalid})
        with self.assertRaises(FileNotFoundError):
            self.library.create("campaigns", {"name": "Invalid", "ruleset_id": "missing"})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_party_conflict_does_not_mutate_state(self):
        state = {"party": [], "scene": {"enemies": [{"id": "mira"}]}, "npcs": []}
        with self.assertRaises(FileExistsError):
            self.library.add_character(state, {"id": "mira", "name": "Mira"})
        self.assertEqual(state["party"], [])
