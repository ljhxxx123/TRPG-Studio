from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from server.campaign import load_campaign
from server.character_bonuses import CAMPAIGN_ID
from server.library import Library
from server.mechanics import MechanicsOutputError, apply_mechanics
from server.narration_context import narration_bundle
from server.progression import progression_info
from server.store import Store


class PublicCampaignTests(TestCase):
    def setUp(self):
        self.state, self.private = load_campaign()

    def test_new_campaign_uses_public_cards_with_empty_history(self):
        self.assertEqual(self.state["campaign_id"], CAMPAIGN_ID)
        self.assertEqual(self.state["scene"]["round"], 0)
        self.assertFalse(self.state["scene"]["in_combat"])
        self.assertEqual(self.private["logs"], {})
        self.assertEqual(self.private["opening"], self.state["scene"]["description"])
        self.assertIn(self.private["default_preset"], self.private["presets"])
        self.assertTrue(self.private["worldbook"])
        self.assertNotIn("worldbook", self.state)
        for key in ("clues", "npcs", "world", "quests"):
            self.assertTrue(self.state[key])
        with TemporaryDirectory() as root:
            library = Library(Path(root))
            entries = library.index()["characters"]
            self.assertEqual([e["id"] for e in entries], [p["id"] for p in self.state["party"]])
            self.assertEqual(library.load_campaign(CAMPAIGN_ID), (self.state, self.private))
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_uninvestigated_bell_is_kept_out_of_public_narration(self):
        context = {"private": self.private, "worldbook_requested": ["02_tide_table.md"]}
        brief = narration_bundle(self.state, context, {"text": "我观察潮尺"}, {"summary": "查看潮位"})
        lore = brief["world_lore"]["documents"]["02_tide_table.md"]
        self.assertIn("白线", lore)
        self.assertNotIn("水下的旧钟", str(brief))
        self.assertNotIn("水下的旧钟", str(self.state))

    def test_character_checks_and_full_starting_resources(self):
        bard, mage, guard = self.state["party"]
        self.assertEqual([p["class_id"] for p in (bard, mage, guard)], ["bard", "wizard", "fighter"])
        for actor in (bard, mage, guard):
            self.assertEqual(actor["level"], 2)
            self.assertEqual(actor["hp"], actor["max_hp"])
            self.assertEqual(len(actor["saving_throw_bonuses"]), 6)
            self.assertEqual(len(actor["ability_check_bonuses"]), 6)
            self.assertEqual(len(actor["skill_bonuses"]), 18)
        self.assertEqual((bard["hp"], mage["hp"], guard["hp"]), (17, 14, 22))
        self.assertEqual((bard["skill_bonuses"]["游说"], bard["spell_dc"]), (5, 13))
        self.assertEqual((len(bard["cantrips"]), len(bard["spells"]), bard["inspiration"]), (2, 5, 3))
        self.assertEqual((mage["spellcasting_type"], len(mage["spellbook"])), ("prepared", 8))
        self.assertEqual((len(mage["prepared_spells"]), len(mage["rituals"])), (5, 3))
        self.assertEqual(progression_info(self.state, mage)["preparation_limit"], 5)
        self.assertEqual((guard["ac"], guard["second_wind"], guard["action_surge"]), (18, 1, 1))
        info = progression_info(self.state, guard)
        self.assertFalse(info["can_level_up"])
        self.assertEqual(info["pending_level_ups"], 0)

    def test_campaign_and_saved_state_are_independent(self):
        self.state["party"][0]["hp"] = 1
        with TemporaryDirectory() as root:
            path = Path(root) / "game.sqlite3"
            with closing(Store(path, campaign_loader=load_campaign)) as first:
                self.assertEqual(first.state()["party"][0]["hp"], 17)
                first.update_current_state(lambda state: state["party"][0].update(hp=8))
            with closing(Store(path)) as reopened:
                self.assertEqual(reopened.state()["party"][0]["hp"], 8)
            self.assertEqual(load_campaign()[0]["party"][0]["hp"], 17)

    def test_dossier_fields_cannot_be_overwritten_by_a_ruling(self):
        for key in ("belongings", "spell_details", "skill_proficiencies", "feature_notes", "personal_goal"):
            with self.subTest(key=key), self.assertRaises(MechanicsOutputError):
                apply_mechanics(self.state, {"changes": [{"path": ["party", 0, key], "value": "覆盖"}]})
