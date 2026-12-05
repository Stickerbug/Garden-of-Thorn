import json
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from gtn.content.card_record_ids import card_record_id
from cards import CARD_DEFS, CardInstance
from game_engine import EquipmentInstance, GameEngine, reset_card_after_play
from game_engine_2v2 import GameEngine2v2
from mod_loader import load_mod


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "mods" / "Desert Cards DLC.gtnmod"
NEW_CARD_IDS = {
    "MagicCompass",
    "Marble",
    "Emerald",
    "Topaz",
    "Citron",
    "MagicYggdrasil",
}


class DesertNewCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_mod(str(PACKAGE))
        if cls.mod.errors:
            raise AssertionError(cls.mod.errors)
        cls.mod_cards = {card.id: card for card in cls.mod.cards}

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
            player.elixir = 30
            player.magic = 30
            player.health = 100
            player.max_health = 100
        return engine

    def test_package_metadata_and_card_definitions(self):
        self.assertEqual(self.mod.info.author, "NetherDog, XinYu")
        self.assertTrue(NEW_CARD_IDS <= self.mod_cards.keys())
        expected_counts = {
            "MagicCompass": 5,
            "Marble": 3,
            "Emerald": 3,
            "Topaz": 2,
            "Citron": 2,
            "MagicYggdrasil": 2,
        }
        for card_id, expected_count in expected_counts.items():
            self.assertEqual(self.mod_cards[card_id].count, expected_count)
        self.assertIn("self_target", self.mod_cards["Marble"].flags)
        self.assertEqual(self.mod_cards["MagicYggdrasil"].cost_e, 2)
        self.assertEqual(self.mod_cards["MagicYggdrasil"].cost_m, 10)
        self.assertIn("exile", self.mod_cards["MagicYggdrasil"].flags)

    def test_new_cards_bundle_their_art(self):
        expected_art = {
            "MagicCompass": "card-art/magic compass.svg",
            "Marble": "card-art/marble.svg",
            "Emerald": "card-art/emerald.svg",
            "Topaz": "card-art/topaz.svg",
            "Citron": "card-art/citron.svg",
            "MagicYggdrasil": "card-art/magic yggdrasil.svg",
        }
        with zipfile.ZipFile(PACKAGE) as archive:
            package_files = set(archive.namelist())
            spec = json.loads(archive.read("mod.json"))
            cards = {
                card_record_id(card["id"]): card
                for card in spec["registries"]["cards"]
                if card_record_id(card["id"]) in expected_art
            }
            self.assertEqual(set(cards), set(expected_art))
            for card_id, image_path in expected_art.items():
                self.assertEqual(cards[card_id]["assets"]["image"], image_path)
                self.assertIn(image_path, package_files)
                self.assertGreater(len(archive.read(image_path)), 100)

    def test_magic_compass_accepts_zero_or_moves_selected_cards_to_deck_top(self):
        engine = self.action_engine()
        compass = CardInstance("MagicCompass")
        first = CardInstance("Basic")
        second = CardInstance("Rose")
        engine.players[0].hand = [compass]
        engine.players[0].discard = [first, second]

        queued = engine.play_card(0, compass.instance_id)
        self.assertTrue(queued.get("needs_choice"))
        self.assertEqual(queued.get("choice_type"), "choose_cards_from_discard")

        with patch("game_engine.random.shuffle", side_effect=lambda cards: cards.reverse()):
            result = engine.resolve_choice(
                0,
                {"target_instance_ids": [first.instance_id, second.instance_id]},
            )
        self.assertTrue(result.get("success"))
        self.assertEqual(engine.players[0].deck[:2], [second, first])
        self.assertNotIn(first, engine.players[0].discard)
        self.assertNotIn(second, engine.players[0].discard)

        compass_zero = CardInstance("MagicCompass")
        remaining = CardInstance("Fries")
        engine.players[0].hand.append(compass_zero)
        engine.players[0].discard.append(remaining)
        queued = engine.play_card(0, compass_zero.instance_id)
        self.assertTrue(queued.get("needs_choice"))
        result = engine.resolve_choice(0, {"target_instance_ids": []})
        self.assertTrue(result.get("success"))
        self.assertIn(remaining, engine.players[0].discard)

    def test_marble_triggers_one_random_extra_hit_per_actual_primary_hit(self):
        engine = self.action_engine()
        marble = CardInstance("Marble")
        marble.fission_level = 2
        marble.fission_count = 1
        engine.players[0].hand = [marble]

        with patch("game_engine.random.choice", side_effect=lambda candidates: candidates[0]):
            result = engine.play_card(
                0,
                marble.instance_id,
                {"target_player": 1, "target_player_id": 1, "target_id": 1},
            )

        self.assertTrue(result.get("success"))
        self.assertEqual(engine.players[1].health, 78)
        self.assertEqual(engine.players[0].health, 88)
        self.assertIn("受到12D", "\n".join(engine.log))

    def test_marble_extra_damage_scales_with_fusion_and_power(self):
        engine = self.action_engine()
        marble = CardInstance("Marble")
        marble.fission_level = 2
        marble.fission_count = 1
        marble.fusion_level = 3
        marble.power_value = 4
        engine.players[0].hand = [marble]

        with patch("game_engine.random.choice", side_effect=lambda candidates: candidates[0]):
            result = engine.play_card(
                0,
                marble.instance_id,
                {"target_player": 1, "target_player_id": 1, "target_id": 1},
            )

        self.assertTrue(result.get("success"))
        # 设计 2026-09-29：威力只加整次出牌的第一段（裂变后续迭代不带），
        # 旧口径按裂变份数切分（ceil(P/L)/份）时的期望 25 改为 33。
        self.assertEqual(engine.players[1].health, 33)
        self.assertEqual(engine.players[0].health, 61)

    def test_marble_extra_damage_uses_current_precision(self):
        engine = self.action_engine()
        marble = CardInstance("Marble")
        marble.instance_flags.add("precision")
        engine.players[0].dodge = 1
        engine.players[0].hand = [marble]

        with patch("game_engine.random.choice", side_effect=lambda candidates: candidates[0]):
            result = engine.play_card(
                0,
                marble.instance_id,
                {"target_player": 1, "target_player_id": 1, "target_id": 1},
            )

        self.assertTrue(result.get("success"))
        self.assertEqual(engine.players[1].health, 91)
        self.assertEqual(engine.players[0].health, 88)
        self.assertEqual(engine.players[0].dodge, 0)

    def test_emerald_accumulates_actual_energy_spend_per_equipment(self):
        engine = self.action_engine()
        engine.players[0].magic = 0
        emerald = CardInstance("Emerald")
        engine.players[0].hand = [emerald]
        result = engine.play_card(
            0,
            emerald.instance_id,
            {"target_player": 1, "target_player_id": 1, "target_id": 1},
        )
        self.assertTrue(result.get("success"))
        self.assertEqual(engine.players[0].magic, 0)

        engine._spend_resource(1, "elixir", 1)
        self.assertEqual(engine.players[0].magic, 0)
        engine._spend_resource(1, "elixir", 1)
        self.assertEqual(engine.players[0].magic, 1)
        engine._spend_resource(1, "elixir", 5)
        self.assertEqual(engine.players[0].magic, 3)
        eq = engine.players[0].equipment[0]
        self.assertEqual(eq.custom_vars.get("desert_emerald_e_spent"), 1)

    def test_card_event_keeps_its_roster_and_context_across_listeners(self):
        engine = self.action_engine()
        source_card = CardInstance('Basic')
        source_card._paid_e_this_play = 2
        first, second, late = (CardInstance('Emerald') for _ in range(3))
        engine.players[0].equipment = [EquipmentInstance(first, 0)]
        engine.players[1].equipment = [EquipmentInstance(second, 1)]
        seen = []

        def observe(owner, card, event, choice, context):
            seen.append((owner, card.instance_id, context.get('selected_equipment_instance_id'),
                         context['event_card_cost_e'], context['target_id']))
            if card is first:
                engine.players[1].equipment.clear()
                engine.players[1].hand.append(late)
                source_card._paid_e_this_play = 8

        with patch.object(engine, '_run_card_event', side_effect=observe):
            engine._dispatch_card_event('resource_spent', 0, source_card, target_id=1)

        self.assertEqual(seen, [
            (0, first.instance_id, first.instance_id, 2, 1),
            (1, second.instance_id, None, 2, 1),
        ])

    def test_stat_listener_can_change_immunity_before_later_stats_are_reported(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(mode=engine_type.__name__):
                engine = engine_type()
                player = engine.players[0]
                player.poison = 4
                player.fire = 3
                before = engine._snapshot_player_stats()
                player.poison = 5
                next_player = engine.players[1]
                next_health = next_player.health
                observed = []

                def listener(event, source, card, *, target_id, extra_context):
                    self.assertEqual(event, 'player_stat_changed')
                    prop = extra_context['property']
                    observed.append((target_id, prop, extra_context['old_value'], extra_context['new_value']))
                    if prop == 'poison':
                        player.custom_statuses['status_immune'] = 1
                        next_player.health -= 3

                with patch.object(engine, '_dispatch_card_event', side_effect=listener):
                    engine._dispatch_player_stat_changes(before, 0)

                self.assertEqual(observed, [
                    (0, 'poison', 4, 5),
                    (0, 'fire', 3, 0),
                    (1, 'health', next_health, next_health - 3),
                ])
                self.assertEqual(player.fire, 3)

    def test_non_stackable_equipment_respects_namespaced_and_disabled_flags(self):
        engine = self.action_engine()
        first = EquipmentInstance(CardInstance('Topaz'), 0)
        second = EquipmentInstance(CardInstance('Topaz'), 1)
        first.card_instance.instance_flags.add('addon:non_stackable')
        second.card_instance.instance_flags.add('vanilla:non_stackable')
        engine.players[0].equipment = [first]
        engine.players[1].equipment = [second]

        self.assertTrue(engine._non_stack_equipment_is_active(first))
        self.assertFalse(engine._non_stack_equipment_is_active(second))
        second.card_instance.disabled_flags.add('addon:non_stackable')
        self.assertTrue(engine._non_stack_equipment_is_active(second))

    def test_declared_equipment_target_survives_a_separate_play_selection(self):
        definition = CARD_DEFS['Topaz']
        steps = [
            {'op': 'request', 'type': 'target', 'allowed': 'enemy'},
            {'op': 'move_card', 'zone': 'equipment', 'effect_target': 'self'},
        ]
        definition = replace(definition, v2_events={**definition.v2_events, 'on_play': {'steps': steps}})
        with patch.dict(CARD_DEFS, {'Topaz': definition}):
            for engine_type, enemy_id in ((GameEngine, 1), (GameEngine2v2, 2)):
                with self.subTest(mode=engine_type.__name__):
                    engine = self.action_engine(engine_type)
                    card = CardInstance('Topaz')
                    owner = engine.players[0]
                    owner.hand = [card]
                    choice = {'target_player': enemy_id}
                    if engine_type is GameEngine2v2:
                        result = engine.play_card(0, card.instance_id, enemy_id, choice)
                    else:
                        result = engine.play_card(0, card.instance_id, choice)
                    self.assertTrue(result.get('success'), result)
                    if (engine.pending_response or {}).get('forced_wait'):
                        self.assertTrue(engine.resolve_forced_response().get('success'))

                    equipment = owner.find_equipment(card.instance_id)
                    self.assertIsNotNone(equipment)
                    self.assertEqual(equipment.effect_target, 0)
                    self.assertEqual(owner.armor, 4)
                    self.assertTrue(engine._is_status_immune(0))
                    self.assertFalse(engine._is_status_immune(enemy_id))

    def test_topaz_stacks_and_reverts_derived_armor_and_immunity(self):
        engine = self.action_engine()
        first = CardInstance("Topaz")
        second = CardInstance("Topaz")
        engine.players[0].hand = [first, second]
        target_choice = {"target_player": 1, "target_player_id": 1, "target_id": 1}

        self.assertTrue(engine.play_card(0, first.instance_id, target_choice).get("success"))
        self.assertTrue(engine.play_card(0, second.instance_id, target_choice).get("success"))
        self.assertEqual(engine.players[1].armor, 8)
        self.assertEqual(engine._get_status_count(1, 'status_immune'), 2)

        first_eq = engine.players[0].equipment[0]
        self.assertTrue(engine._destroy_equipment(0, first_eq, check_protection=False))
        self.assertEqual(engine.players[1].armor, 4)
        self.assertEqual(engine._get_status_count(1, 'status_immune'), 1)
        second_eq = engine.players[0].equipment[0]
        self.assertTrue(engine._destroy_equipment(0, second_eq, check_protection=False))
        self.assertEqual(engine.players[1].armor, 0)
        self.assertFalse(engine._is_status_immune(1))

    def test_topaz_and_pill_keep_layers_from_independent_sources(self):
        vanilla = load_mod(str(ROOT / 'mods' / 'Vanilla Cards.gtnmod'))
        pill_definition = next(card.to_card_def() for card in vanilla.cards if card.id == 'Pill')
        self.enterContext(patch.dict(CARD_DEFS, {'Pill': pill_definition}))
        engine = self.action_engine()
        target = engine.players[1]
        topaz, pill = CardInstance('Topaz'), CardInstance('Pill')
        engine.players[0].hand = [topaz, pill]
        for card in (topaz, pill):
            result = engine.play_card(0, card.instance_id, {'target_player': 1})
            self.assertTrue(result.get('success'), result)
        engine._apply_status_op(0, {}, False, 'add', 1, 'status_immune', 2)
        self.assertEqual(target.status_immunity_layers, 4)
        restored = type(target).from_dict(target.to_dict())
        self.assertEqual(restored.custom_statuses['status_immune'], 2)
        self.assertEqual(restored.status_immunity_layers, 4)

        equipment = engine.players[0].find_equipment(topaz.instance_id)
        engine._apply_sealed_to_equipment(0, equipment, 1)
        self.assertEqual(target.status_immunity_layers, 3)
        self.assertEqual(target.armor, 0)
        engine._start_new_turn_boundary()
        engine._decay_sealed_equipment_for_owner_turn(0)
        engine._finish_sealed_equipment_turn_start(0)
        self.assertEqual(target.status_immunity_layers, 4)
        self.assertEqual(target.armor, 4)
        self.assertTrue(engine._destroy_equipment(0, equipment, check_protection=False))
        self.assertEqual(target.status_immunity_layers, 3)
        engine._apply_status_op(0, {}, False, 'remove', 1, 'status_immune', 1)
        self.assertEqual(target.status_immunity_layers, 2)

    def test_citron_grants_temporary_precision_then_stealth(self):
        engine = self.action_engine()
        attack = CardInstance("Basic")
        first = CardInstance("Citron")
        second = CardInstance("Citron")
        for card in (first, second):
            engine.players[0].hand = [card]
            result = engine.play_card(
                0,
                card.instance_id,
                {"target_player": 0, "target_player_id": 0, "target_id": 0},
            )
            self.assertTrue(result.get("success"))

        engine._prepare_desert_citron_play_flags(0, attack)
        flags = engine._effective_card_flags(attack)
        self.assertIn("precision", flags)
        self.assertIn("stealth", flags)
        reset_card_after_play(attack)
        self.assertNotIn("desert_citron_precision_play", attack.setup_modifiers)
        self.assertNotIn("desert_citron_stealth_play", attack.setup_modifiers)

    def test_magic_yggdrasil_uses_normal_hand_overflow(self):
        engine = self.action_engine()
        magic_yggdrasil = CardInstance("MagicYggdrasil")
        engine.players[0].hand = [magic_yggdrasil]
        engine.players[1].hand = [CardInstance("Basic") for _ in range(7)]

        result = engine.play_card(
            0,
            magic_yggdrasil.instance_id,
            {"target_player": 1, "target_player_id": 1, "target_id": 1},
        )
        self.assertTrue(result.get("success"))
        self.assertEqual(len(engine.players[1].hand), 7)
        self.assertEqual(engine.players[1].discard[-1].def_id, "Yggdrasil")
        self.assertIn(magic_yggdrasil, engine.players[0].exile)

    def test_2v2_marble_random_targets_join_response_target_list(self):
        engine = self.action_engine(GameEngine2v2)
        marble = CardInstance("Marble")
        choice = {
            "target_player": 0,
            "target_player_id": 0,
            "target_id": 0,
            "_desert_marble_targets": [2, 2, 3],
        }
        self.assertEqual(
            engine._response_target_ids_for_card(0, marble, choice),
            [0, 2, 3],
        )

    def test_frontend_has_desert_support(self):
        game_js = (ROOT / "static" / "js" / "game.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn("choiceType === 'choose_cards_from_discard'", game_js)
        self.assertIn("distinguishCancel", game_js)
        self.assertIn(":scope > .card-costs > .card-name, :scope > .card-english-name, :scope > .card-effect", game_js)
        self.assertIn("var(--card-name-multiplier, 1) * var(--card-text-fit, 1)", css)
        self.assertIn("classic-card-tile-name-wrapped", css)


if __name__ == "__main__":
    unittest.main()
