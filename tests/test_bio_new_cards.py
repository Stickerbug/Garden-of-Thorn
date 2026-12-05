import json
import math
import unittest
import zipfile
from pathlib import Path

from cards import CARD_DEFS, CardInstance
from game_engine import EquipmentInstance, GameEngine
from game_engine_2v2 import GameEngine2v2
from mod_loader import load_mod

from gtn.rules import official_statuses


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "mods" / "Bio Cards Addition.gtnmod"
NEW_CARDS_PACKAGE = ROOT / "mods" / "Bio Cards DLC.gtnmod"
JURASSIC_PACKAGE = ROOT / "mods" / "Jurassic Cards Addition.gtnmod"
GAME_JS = (ROOT / "static" / "js" / "game.js").read_text(encoding="utf-8")
NEW_CARD_IDS = {"BloodSugar", "CyanidePill", "StemCell", "Mitochondria"}


class BioNewCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_mod(str(PACKAGE))
        cls.new_cards_mod = load_mod(str(NEW_CARDS_PACKAGE))
        if cls.mod.errors or cls.new_cards_mod.errors:
            raise AssertionError(cls.mod.errors + cls.new_cards_mod.errors)
        cls.mod_cards = {card.id: card for card in [*cls.mod.cards, *cls.new_cards_mod.cards]}

    def setUp(self):
        self.previous_defs = {card_id: CARD_DEFS.get(card_id) for card_id in NEW_CARD_IDS}
        for card_id in NEW_CARD_IDS:
            CARD_DEFS[card_id] = self.mod_cards[card_id].to_card_def()

    def tearDown(self):
        for card_id, previous in self.previous_defs.items():
            if previous is None:
                CARD_DEFS.pop(card_id, None)
            else:
                CARD_DEFS[card_id] = previous

    @staticmethod
    def action_engine(engine_type=GameEngine):
        engine = engine_type()
        engine.phase = "action"
        engine.current_player = 0
        for player in engine.players:
            player.hand = []
            player.deck = []
            player.discard = []
            player.exile = []
            player.equipment = []
            player.health = 100
            player.max_health = 100
            player.base_max_health = 100
            player.elixir = 30
            player.magic = 30
            player.armor = 0
            player.poison = 0
            player.fire = 0
            player.heal_block = 0
            player.custom_statuses = {}
            player.custom_vars = {}
        return engine

    @staticmethod
    def target_choice(target_id):
        return {
            "target_player": target_id,
            "target_player_id": target_id,
            "target_id": target_id,
        }

    def test_package_metadata_assets_status_and_locales(self):
        self.assertEqual(self.new_cards_mod.info.author, "huanxiang0273, Eric, XinYu, AArcC")
        self.assertEqual(self.new_cards_mod.info.version, "1.0.0")
        self.assertTrue(NEW_CARD_IDS <= self.mod_cards.keys())
        self.assertEqual(self.mod_cards["CyanidePill"].count, 3)
        self.assertEqual(self.mod_cards["StemCell"].count, 3)
        self.assertEqual(self.mod_cards["Mitochondria"].count, 3)
        self.assertTrue({"wide_strike", "self_target"} <= self.mod_cards["CyanidePill"].flags)
        self.assertEqual(self.mod_cards["StemCell"].trigger_cost_m, 6)

        with zipfile.ZipFile(NEW_CARDS_PACKAGE) as archive, zipfile.ZipFile(JURASSIC_PACKAGE) as jurassic:
            self.assertIsNone(archive.testzip())
            files = set(archive.namelist())
            self.assertTrue({
                "card-art/cyanide pill.svg",
                "card-art/stem cell.svg",
                "card-art/mitochondria.svg",
                "status-icons/shield_conversion.svg",
            } <= files)
            self.assertEqual(
                archive.read("status-icons/shield_conversion.svg"),
                jurassic.read("card-art/amulet.svg"),
            )
            self.assertEqual(
                (ROOT / "static" / "assets" / "status-icons" / "shield_conversion.svg").read_bytes(),
                jurassic.read("card-art/amulet.svg"),
            )
            spec = json.loads(archive.read("mod.json"))
            # Round 107 / 批次 DE：护盾转化改成内置状态（声明与四语言文案搬进
            # official_statuses.py），包里不再重复声明。
            self.assertEqual(
                official_statuses.get_status("bio:shield_conversion")["icon"], "shield_conversion"
            )
            declared = {
                item["id"] for item in (spec.get("registries") or {}).get("statuses") or []
            }
            self.assertNotIn("bio:shield_conversion", declared)
            for locale in ("zh", "en", "fr", "ja"):
                translated = json.loads(archive.read(f"locales/{locale}.json"))
                self.assertNotIn("bio:shield_conversion", translated.get("statuses") or {})
                status_text = official_statuses.get_status("bio:shield_conversion")
                self.assertTrue(status_text["name_i18n"].get(locale))
                self.assertTrue(status_text["desc_i18n"].get(locale))
                for card_id in ("bio:cyanide_pill", "bio:stem_cell", "bio:mitochondria"):
                    self.assertIn(card_id, translated["cards"])

    def test_cyanide_pill_clears_poison_and_fire_from_every_target(self):
        engine = self.action_engine()
        for player in engine.players:
            player.poison = 12
            player.fire = 8
        engine.players[1].custom_statuses["status_immune"] = 1
        card = CardInstance("CyanidePill")
        engine.players[0].hand = [card]

        result = engine.play_card(0, card.instance_id, {})

        self.assertTrue(result.get("success"), result)
        self.assertEqual([(p.poison, p.fire) for p in engine.players], [(0, 0), (0, 0)])

    def test_stem_cell_tracks_actual_health_loss_and_uses_its_fixed_target(self):
        engine = self.action_engine()
        card = CardInstance("StemCell")
        equipment = EquipmentInstance(card, owner=0)
        equipment.effect_target = 1
        engine.players[0].equipment.append(equipment)
        engine.players[1].armor = 3

        engine.deal_attack_damage(1, 10, attacker_id=0)
        engine._set_custom_status_alias_group(1, "jungle:shield", ("jungle:shield", "shield"), 4)
        engine._deal_direct_damage(1, 10, "测试", 0)

        self.assertEqual(engine.players[1].health, 87)
        self.assertEqual(equipment.custom_vars.get("layers"), 13)

        engine.players[1].health = 20
        equipment.custom_vars["layers"] = 5
        equipment.turns_equipped = 1
        engine.players[0].magic = 10
        result = engine.use_trigger(0, card.instance_id, target_player_id=0)

        self.assertTrue(result.get("success"), result)
        self.assertEqual(engine.players[1].health, 20 + math.ceil(5 * 0.75))
        self.assertEqual(engine.players[0].magic, 4)
        self.assertNotIn(equipment, engine.players[0].equipment)

    def test_stem_cell_tracks_cross_player_damage_in_2v2(self):
        engine = self.action_engine(GameEngine2v2)
        card = CardInstance("StemCell")
        equipment = EquipmentInstance(card, owner=0)
        equipment.effect_target = 2
        engine.players[0].equipment.append(equipment)
        engine._set_custom_status_alias_group(2, "jungle:shield", ("jungle:shield", "shield"), 3)

        engine._deal_direct_damage(2, 8, "测试", 1)

        self.assertEqual(engine.players[2].health, 95)
        self.assertEqual(equipment.custom_vars.get("layers"), 5)

    def test_shield_conversion_runs_after_heal_reduction_and_before_health_cap(self):
        engine = self.action_engine()
        target = engine.players[1]
        target.health = 50
        engine._set_custom_status_value(1, "bio:extra_healing", 2)
        engine._set_custom_status_value(1, "bio:shield_conversion", 2)

        target.heal(5)

        self.assertEqual(target.health, 50)
        self.assertEqual(engine._custom_status_value(1, "jungle:shield", "shield"), 14)
        self.assertEqual(engine._custom_status_value(1, "bio:shield_conversion"), 0)

        target.heal_block = 2
        engine._set_custom_status_value(1, "bio:shield_conversion", 2)
        target.heal(5)
        self.assertEqual(engine._custom_status_value(1, "bio:shield_conversion"), 2)
        self.assertEqual(engine._custom_status_value(1, "jungle:shield", "shield"), 14)

    def test_status_immunity_suspends_but_does_not_clear_shield_conversion(self):
        engine = self.action_engine()
        target = engine.players[1]
        target.health = 50
        engine._set_custom_status_value(1, "bio:shield_conversion", 2)
        target.custom_statuses["status_immune"] = 1

        target.heal(5)

        self.assertEqual(target.health, 55)
        self.assertEqual(engine._custom_status_value(1, "bio:shield_conversion"), 2)
        self.assertEqual(engine._custom_status_value(1, "jungle:shield", "shield"), 0)

    def test_blood_sugar_prompts_after_target_and_respects_damage_assignment(self):
        target_choice = self.target_choice(1)
        expected_health = {
            "electric_target": [50, 55],
            "physical_target": [55, 50],
        }

        for mode, expected in expected_health.items():
            with self.subTest(mode=mode):
                engine = self.action_engine()
                for player in engine.players:
                    player.health = 50
                    player.armor = 1
                card = CardInstance("BloodSugar")
                engine.players[0].hand = [card]

                play_result = engine.play_card(0, card.instance_id, target_choice)

                self.assertTrue(play_result.get("success"), play_result)
                self.assertTrue(play_result.get("needs_choice"), play_result)
                self.assertEqual(play_result.get("choice_type"), "bio_blood_sugar_mode")
                self.assertEqual(
                    engine.pending_choice.get("original_choice", {}).get("target_player_id"),
                    1,
                )
                self.assertEqual([player.health for player in engine.players], [50, 50])

                resolve_result = engine.resolve_choice(
                    0,
                    {"bio_blood_sugar_mode": mode},
                )

                self.assertTrue(resolve_result.get("success"), resolve_result)
                self.assertEqual([player.health for player in engine.players], expected)
                self.assertIsNone(engine.pending_choice)

    def test_frontend_contains_matching_bio_hooks(self):
        self.assertIn("'shield_conversion'", GAME_JS)


if __name__ == "__main__":
    unittest.main()
