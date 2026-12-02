import json
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from cards import CARD_DEFS, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.application.room import create_live_room_engine
from mod_loader import load_mod


ROOT = Path(__file__).resolve().parents[1]
ARCTIC_PACKAGE = ROOT / "mods" / "Arctic Cards Addition.gtnmod"
FACTORY_PACKAGE = ROOT / "mods" / "Factory Cards DLC.gtnmod"
FACTORY_PARENT_PACKAGE = ROOT / "mods" / "Factory Cards Addition.gtnmod"
NEW_CARD_IDS = {"Icicle", "Pinecone", "Ruby", "Lithium", "Assembler"}


class ArcticFactoryNewCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arctic = load_mod(str(ARCTIC_PACKAGE))
        cls.factory = load_mod(str(FACTORY_PACKAGE))
        cls.factory_parent = load_mod(str(FACTORY_PARENT_PACKAGE))
        if cls.arctic.errors or cls.factory.errors or cls.factory_parent.errors:
            raise AssertionError(cls.arctic.errors + cls.factory.errors + cls.factory_parent.errors)
        cls.mod_cards = {
            card.id: card
            for card in [*cls.arctic.cards, *cls.factory.cards, *cls.factory_parent.cards]
        }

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
            player.elixir = 50
            player.magic = 50
            player.health = 100
            player.max_health = 100
            player.armor = 0
            player.custom_statuses = {}
            player.custom_vars = {}
        return engine

    def test_icicle_automatically_hits_enemy_at_turn_start_in_both_modes(self):
        for engine_type, defender_id in ((GameEngine, 1), (GameEngine2v2, 2)):
            with self.subTest(mode=engine_type.__name__):
                engine = self.action_engine(engine_type)
                icicle = CardInstance("Icicle")
                engine.players[0].hand = [icicle]

                engine._start_player_turn(0)

                if engine_type is GameEngine2v2:
                    pending = engine.pending_response
                    self.assertIsNotNone(pending)
                    self.assertEqual(pending["target_player_id"], defender_id)
                    self.assertTrue(pending["forced_wait"])
                    self.assertTrue(engine.resolve_forced_response()["success"])
                    self.assertEqual(engine.players[1].health, 100)
                self.assertEqual(engine.players[defender_id].health, 94)
                self.assertNotIn(icicle, engine.players[0].hand)
                self.assertEqual([card.def_id for card in engine.players[0].discard], ["Icicle", "Icicle"])

    @staticmethod
    def target_choice(target_id):
        return {
            "target_player": target_id,
            "target_player_id": target_id,
            "target_id": target_id,
        }

    def test_package_metadata_assets_and_locales(self):
        self.assertEqual(self.arctic.info.author, "huanxiang0273, Eric, XinYu")
        self.assertEqual(self.arctic.info.version, "1.1.0")
        self.assertEqual(self.factory.info.author, "Eric, XinYu, AArcC")
        self.assertEqual(self.factory.info.version, "1.0.0")
        self.assertEqual(self.mod_cards["Pinecone"].count, 3)
        self.assertEqual(self.mod_cards["Ruby"].count, 3)
        self.assertEqual(self.mod_cards["Lithium"].count, 3)

        expected_assets = {
            ARCTIC_PACKAGE: {"card-art/pinecone.svg", "card-art/ruby.svg"},
            FACTORY_PACKAGE: {"card-art/Lithium.svg"},
        }
        expected_locale_ids = {
            ARCTIC_PACKAGE: {"arctic:pinecone", "arctic:ruby"},
            FACTORY_PACKAGE: {"factory:lithium"},
        }
        for package, assets in expected_assets.items():
            with zipfile.ZipFile(package) as archive:
                names = set(archive.namelist())
                self.assertTrue(assets <= names)
                for locale in ("zh", "en", "fr", "ja"):
                    payload = json.loads(archive.read(f"locales/{locale}.json"))
                    self.assertTrue(expected_locale_ids[package] <= payload["cards"].keys())

    def test_pinecone_extra_copy_does_not_recurse_and_schedules_fragile_per_hit(self):
        engine = self.action_engine()
        pinecone = CardInstance("Pinecone")
        engine.players[0].hand = [pinecone]

        result = engine.play_card(0, pinecone.instance_id, self.target_choice(1))

        self.assertTrue(result.get("success"), result)
        self.assertEqual(engine.players[0].health, 91)
        self.assertEqual(engine.players[1].health, 84)
        self.assertEqual(len(engine.players[0].exile), 1)
        self.assertIn(
            "arctic_pinecone_copy",
            engine.players[0].exile[0].setup_modifiers,
        )
        self.assertFalse(engine.custom_vars.get("bio_auto_play_queue"))
        self.assertEqual(len(engine.timed_effects), 7)

        engine._run_timed_effects_for_turn(1, "after_status_clear")
        self.assertEqual(
            engine._custom_status_value(1, "jungle:fragile", "fragile"),
            4,
        )
        engine._run_timed_effects_for_turn(0, "after_status_clear")
        self.assertEqual(
            engine._custom_status_value(0, "jungle:fragile", "fragile"),
            3,
        )

    def test_pinecone_does_nothing_extra_when_damage_is_fully_blocked(self):
        engine = self.action_engine()
        pinecone = CardInstance("Pinecone")
        engine.players[0].hand = [pinecone]
        engine.players[1].armor = 7

        result = engine.play_card(0, pinecone.instance_id, self.target_choice(1))

        self.assertTrue(result.get("success"), result)
        self.assertEqual(engine.players[1].health, 100)
        self.assertEqual(engine.players[1].armor, 7)
        self.assertFalse(engine.players[0].exile)
        self.assertFalse(engine.custom_vars.get("bio_auto_play_queue"))
        self.assertFalse(engine.timed_effects)

    def test_ruby_filters_by_actual_cost_and_spends_before_adding_fusion(self):
        engine = self.action_engine()
        ruby = CardInstance("Ruby")
        attack = CardInstance("Pinecone")
        attack.cost_e_override = 3
        attack.cost_m_override = 2
        engine.players[0].elixir = 7
        engine.players[0].magic = 5
        engine.players[0].hand = [ruby, attack]

        self.assertEqual(engine._arctic_ruby_selectable_attacks(0, ruby), [attack])
        result = engine.play_card(
            0,
            ruby.instance_id,
            {"target_instance_id": attack.instance_id},
        )

        self.assertTrue(result.get("success"), result)
        # Ruby pays half of the actual cost, rounded up for both resources.
        self.assertEqual(engine.players[0].elixir, 5)
        self.assertEqual(engine.players[0].magic, 4)
        self.assertEqual(attack.fusion_level, 2)
        self.assertEqual(attack.fusion_multiplier, 2.0)
        self.assertIn("revealed", attack.instance_flags)
        self.assertIn(ruby, engine.players[0].exile)

        unaffordable_ruby = CardInstance("Ruby")
        unaffordable_attack = CardInstance("Pinecone")
        unaffordable_attack.cost_e_override = 99
        engine.players[0].hand = [unaffordable_ruby, unaffordable_attack]
        can_play, reason = engine.can_play_card(0, unaffordable_ruby)
        self.assertFalse(can_play)
        self.assertIn("没有可支付消耗", reason)

    def test_automatic_ruby_does_not_target_an_enemy_in_live_matches(self):
        ocean = load_mod(str(ROOT / "mods" / "Ocean Cards Addition.gtnmod"), resolve_assets=False)
        self.assertEqual(ocean.errors, [])
        nitro_def = next(card.to_card_def() for card in ocean.cards if card.id == "Nitro")
        with patch.dict(CARD_DEFS, {"Nitro": nitro_def}):
            for mode, opponent_id in (("1v1", 1), ("2v2", 2)):
                with self.subTest(mode=mode):
                    engine = create_live_room_engine(mode)
                    engine.phase, engine.round_num = "action", 2
                    engine.current_player = 0
                    for player in engine.players:
                        player.health = player.max_health = 100
                        player.elixir = player.magic = 30
                    ruby, attack, nitro = CardInstance("Ruby"), CardInstance("Basic"), CardInstance("Nitro")
                    actor, opponent = engine.players[0], engine.players[opponent_id]
                    actor.hand = [ruby, attack]
                    opponent.hand = [nitro]

                    engine._bio_queue_auto_play(0, ruby, None)
                    with patch("game_engine.time.time", return_value=1000.0):
                        engine._bio_drain_auto_play_queue()

                    pending = engine.pending_response
                    self.assertIsNotNone(pending)
                    self.assertTrue(pending["forced_wait"], pending)
                    self.assertEqual(pending["forced_deadline"], 1000.0 + engine.FORCED_WAIT_SECONDS)
                    self.assertEqual(pending["target_player_id"], 0)
                    self.assertEqual(pending["original_choice"]["target_instance_id"], attack.instance_id)
                    self.assertTrue(engine.resolve_forced_response()["success"])
                    self.assertEqual(attack.fusion_level, 2)
                    self.assertEqual(opponent.hand, [nitro])

    def test_ruby_reserves_its_frost_cost_and_finishes_two_step_choice(self):
        engine = self.action_engine()
        ruby = CardInstance("Ruby")
        attack = CardInstance("Pinecone")
        attack.cost_e_override = 1
        engine.players[0].custom_statuses["arctic:frost"] = 20
        engine.players[0].elixir = 3
        engine.players[0].hand = [ruby, attack]

        self.assertEqual(engine._get_extra_e_for_card(0, ruby), 2)
        self.assertEqual(engine._get_extra_e_for_card(0, attack), 2)
        self.assertEqual(engine._arctic_ruby_selectable_attacks(0, ruby), [])
        can_play, reason = engine.can_play_card(0, ruby)
        self.assertFalse(can_play)
        self.assertIn("没有可支付消耗", reason)
        blocked = engine.play_card(
            0,
            ruby.instance_id,
            {"target_instance_id": attack.instance_id},
        )
        self.assertFalse(blocked.get("success"), blocked)
        self.assertIn(ruby, engine.players[0].hand)
        self.assertNotIn(ruby, engine.players[0].exile)
        self.assertEqual(attack.fusion_level, 1)

        engine.players[0].elixir = 5
        self.assertEqual(engine._arctic_ruby_selectable_attacks(0, ruby), [attack])
        queued = engine.play_card(0, ruby.instance_id)
        self.assertTrue(queued.get("needs_choice"), queued)
        resolved = engine.resolve_choice(0, {"target_instance_id": attack.instance_id})

        self.assertTrue(resolved.get("success"), resolved)
        self.assertFalse(resolved.get("needs_choice"), resolved)
        self.assertIsNone(engine.pending_choice)
        # Ruby costs 2E from frost, then the chosen attack costs ceil(3/2)=2E.
        self.assertEqual(engine.players[0].elixir, 1)
        self.assertEqual(attack.fusion_level, 2)
        self.assertNotIn(ruby, engine.players[0].hand)
        self.assertIn(ruby, engine.players[0].exile)

    def test_lithium_damages_on_play_and_owner_turn_start(self):
        engine = self.action_engine()
        lithium = CardInstance("Lithium")
        engine.players[0].hand = [lithium]

        result = engine.play_card(0, lithium.instance_id, self.target_choice(1))

        self.assertTrue(result.get("success"), result)
        self.assertEqual(engine.players[1].health, 95)
        self.assertEqual(len(engine.players[0].equipment), 1)
        equipment = engine.players[0].equipment[0]
        self.assertEqual(equipment.effect_target, 1)

        engine._run_card_event(
            0,
            equipment.card_instance,
            "owner_turn_start",
            None,
            {"source_id": 0, "target_id": 1},
        )
        self.assertEqual(engine.players[1].health, 90)

    def test_assembler_choice_keeps_only_one_card_use_log(self):
        engine = self.action_engine()
        assembler = CardInstance("Assembler")
        target_card = CardInstance("Basic")
        engine.players[0].hand = [assembler]
        engine.players[1].hand = [target_card]

        play_result = engine.play_card(
            0,
            assembler.instance_id,
            self.target_choice(1),
        )
        self.assertTrue(play_result.get("needs_choice"), play_result)

        resolve_result = engine.resolve_choice(
            0,
            {"target_instance_id": target_card.instance_id},
        )

        self.assertTrue(resolve_result.get("success"), resolve_result)
        visible_log = [engine._strip_card_log_markers(line) for line in engine.log]
        use_lines = [line for line in visible_log if line.startswith("玩家1使用了重构机")]
        self.assertEqual(use_lines, ["玩家1使用了重构机"])
        self.assertFalse(any("重构机×2" in line for line in visible_log))

if __name__ == "__main__":
    unittest.main()
