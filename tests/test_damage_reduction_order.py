from contextlib import ExitStack
import unittest
from unittest.mock import patch

from cards import CARD_DEFS, CardDef, CardInstance
from compat.prediction.scenario import load_shipped_rules, sand_prediction_trace
from game_engine import EquipmentInstance, GameEngine
from game_engine_2v2 import GameEngine2v2


class DamageReductionOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The existing Nazar tests also depend on the shipped status aliases.
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        cls.shipped_rules = load_shipped_rules(stack)

    def build_engine(self, *, armor=0, fragile=0, nazar=1):
        engine = GameEngine()
        target = engine.players[1]
        target.health = 100
        target.armor = armor
        if fragile:
            target.custom_statuses['jungle:fragile'] = fragile
        if nazar:
            target.custom_statuses['nazar'] = nazar
        return engine

    def test_fragile_increases_damage_before_nazar(self):
        engine = self.build_engine(fragile=3)

        dealt = engine.deal_attack_damage(1, 8, attacker_id=0)

        self.assertEqual(dealt, 2)
        self.assertEqual(engine.players[1].health, 98)
        self.assertEqual(engine._nazar_status_value(1), 0)

    def test_armor_reduces_damage_before_nazar(self):
        engine = self.build_engine(armor=5)

        dealt = engine.deal_attack_damage(1, 12, attacker_id=0)

        self.assertEqual(dealt, 1)
        self.assertEqual(engine.players[1].health, 99)
        self.assertEqual(engine._nazar_status_value(1), 1)

    def test_fully_blocked_damage_does_not_consume_nazar(self):
        engine = self.build_engine(armor=10)

        dealt = engine.deal_attack_damage(1, 8, attacker_id=0)

        self.assertEqual(dealt, 0)
        self.assertEqual(engine.players[1].health, 100)
        self.assertEqual(engine._nazar_status_value(1), 1)

    def test_2v2_uses_the_same_reduction_order(self):
        engine = GameEngine2v2()
        target = engine.players[1]
        target.health = 100
        target.custom_statuses['nazar'] = 1
        target.custom_statuses['jungle:fragile'] = 3

        dealt = engine.deal_attack_damage(1, 8, attacker_id=0)

        self.assertEqual(dealt, 2)
        self.assertEqual(target.health, 98)
        self.assertEqual(engine._nazar_status_value(1), 0)

    def test_dodge_consumes_one_stack_per_multihit_segment(self):
        engine = self.build_engine(nazar=0)
        engine.players[1].dodge = 1

        dealt = engine.deal_attack_damage(1, 5, hits=3, attacker_id=0)

        self.assertEqual(dealt, 10)
        self.assertEqual(engine.players[1].health, 90)
        self.assertEqual(engine.players[1].dodge, 0)

    def test_multiple_dodge_stacks_prevent_the_same_number_of_hits(self):
        engine = self.build_engine(nazar=0)
        engine.players[1].dodge = 2

        dealt = engine.deal_attack_damage(1, 5, hits=3, attacker_id=0)

        self.assertEqual(dealt, 5)
        self.assertEqual(engine.players[1].health, 95)
        self.assertEqual(engine.players[1].dodge, 0)

    def test_outgoing_modifier_is_declared_by_equipment_and_applies_to_its_target(self):
        modifier = CardDef.from_resource({
            'id': 'test:lens', 'card_type': 'root',
            'events': {'on_equipment_projection': {'outgoing_damage': {
                'percent': 50, 'flat': 2, 'damage_tag': 'gtn:physical',
            }}},
        })
        namesake = CardDef.from_resource({'id': 'test:cutter', 'card_type': 'root'})
        with patch.dict(CARD_DEFS, {card.id: card for card in (modifier, namesake)}):
            for engine_type, victim in ((GameEngine, 1), (GameEngine2v2, 2)):
                with self.subTest(engine=engine_type.__name__):
                    engine = engine_type()
                    engine.players[victim].health = 100
                    equipment = EquipmentInstance(CardInstance('test:lens'), victim)
                    equipment.effect_target = 0
                    engine.players[victim].equipment.append(equipment)
                    engine.players[0].equipment.append(EquipmentInstance(CardInstance('test:cutter'), 0))

                    self.assertEqual(engine.deal_attack_damage(victim, 5, attacker_id=0), 10)
                    self.assertEqual(engine._deal_direct_damage(victim, 5, source_id=0), 5)
                    equipment.custom_vars['sewers_sealed'] = 1
                    self.assertEqual(engine.deal_attack_damage(victim, 5, attacker_id=0), 5)

    def test_precision_halves_only_the_hit_that_consumes_dodge(self):
        engine = self.build_engine(nazar=0)
        engine.players[1].dodge = 1

        dealt = engine.deal_attack_damage(
            1,
            5,
            hits=2,
            is_precision=True,
            attacker_id=0,
        )

        self.assertEqual(dealt, 8)
        self.assertEqual(engine.players[1].health, 92)
        self.assertEqual(engine.players[1].dodge, 0)

    def test_2v2_dodge_also_consumes_one_stack_per_multihit_segment(self):
        engine = GameEngine2v2()
        engine.players[1].health = 100
        engine.players[1].dodge = 1

        dealt = engine.deal_attack_damage(1, 5, hits=3, attacker_id=0)

        self.assertEqual(dealt, 10)
        self.assertEqual(engine.players[1].health, 90)
        self.assertEqual(engine.players[1].dodge, 0)

    def test_attack_output_includes_armor_nazar_and_shield(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                target_id = 2 if engine_type is GameEngine2v2 else 1
                target = engine.players[target_id]
                target.health = 100
                target.armor = 3
                target.custom_statuses['nazar'] = 1
                target.custom_statuses['jungle:shield'] = 4

                self.assertEqual(engine.deal_attack_damage(target_id, 20, attacker_id=0), 4)
                self.assertEqual(target.health, 96)
                self.assertEqual(engine._nazar_status_value(target_id), 0)
                self.assertEqual(engine.players[0].total_damage_dealt, 4)
                self.assertEqual(engine.players[0].achievement_total_damage_output, 20)

    def test_dodged_attack_credits_same_scaled_damage_in_both_modes(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                target_id = 2 if engine_type is GameEngine2v2 else 1
                target = engine.players[target_id]
                target.health = 100
                target.dodge = 1
                attacker = engine.players[0]
                attacker.damage_multiplier = 1.25
                card = CardInstance('Basic')
                card.power_value = 2

                self.assertEqual(engine.deal_attack_damage(target_id, 4, attacker_id=0, source_card=card), 0)
                self.assertEqual(target.health, 100)
                self.assertEqual(attacker.damage_multiplier, 1.25)
                self.assertEqual(target.achievement_dodge_damage_prevented, 8)
                self.assertEqual(attacker.achievement_total_damage_output, 8)

    def test_paused_attack_keeps_each_prepared_hit(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                target_id = 2 if engine_type is GameEngine2v2 else 1
                target = engine.players[target_id]
                target.health = 100
                target.dodge = 2
                engine.players[0].damage_multiplier = 1.25
                card = CardInstance('Basic')
                card.power_value = 2
                incoming = []

                def pause(context, amount):
                    incoming.append(amount)
                    if len(incoming) == 2:
                        engine._store_v2_ui_pause({
                            'request_id': 'damage-window', 'target_player': target_id,
                            'component': {'controls': [], 'buttons': [{'id': 'ok', 'role': 'confirm'}]},
                        })
                    return amount

                with patch.object(engine, '_run_v2_damage_modifiers', side_effect=pause):
                    dealt = engine.deal_attack_damage(
                        target_id, 5, hits=3, attacker_id=0, source_card=card, is_precision=True,
                    )
                    self.assertEqual((dealt, target.health), (5, 95))
                    self.assertIsNotNone(engine.pending_v2_ui)
                    result = engine.handle_v2_ui_response(target_id, 'damage-window', {'button': 'ok', 'values': {}})

                self.assertTrue(result['success'], result)
                self.assertIsNone(engine.pending_v2_ui)
                self.assertEqual(incoming, [9, 5, 5])
                self.assertEqual((target.health, target.dodge), (87, 0))
                self.assertEqual(engine._last_positive_damage_hits[target_id], 3)

    def test_horn_responses_apply_attack_titan_multiplier_once(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                engine.reality_events = {6}
                engine.reality_vars['titan_damage_multiplier'] = 2.0
                target = engine.players[0]
                target.health = 100
                target.elixir = target.magic = 10
                target.hand = [CardInstance('Horn')]

                self.assertEqual(engine.deal_attack_damage(0, 3, attacker_id=0), 0)
                pending = engine.pending_v2_ui
                self.assertIsNotNone(pending)
                result = engine.handle_v2_ui_response(0, pending['request_id'], {
                    'button': 'confirm', 'values': {'response': 'pass'},
                })

                self.assertTrue(result['success'], result)
                self.assertEqual(target.health, 94)

    def test_post_hit_windows_resume_remaining_hits_in_order(self):
        engine = GameEngine2v2()
        target = engine.players[2]
        target.health = 100
        landed = []

        def open_window(context, damage):
            landed.append(damage)
            if len(landed) < 3:
                engine._store_v2_ui_pause({
                    'request_id': f'hit-{len(landed)}', 'target_player': 2,
                    'component': {'controls': [], 'buttons': [
                        {'id': 'ok', 'role': 'confirm'}, {'id': 'cancel', 'role': 'cancel'},
                    ]},
                })

        with patch.object(engine, '_run_v2_after_damage_hooks', side_effect=open_window):
            self.assertEqual(engine.deal_attack_damage(2, 5, hits=3, attacker_id=0), 5)
            self.assertEqual((target.health, landed), (95, [5]))
            first = engine.handle_v2_ui_response(2, 'hit-1', {'button': 'ok', 'values': {}})
            self.assertTrue(first.get('needs_v2_ui'), first)
            self.assertEqual((target.health, landed), (90, [5, 5]))
            last = engine.handle_v2_ui_response(2, 'hit-2', {'button': 'cancel', 'values': {}})

        self.assertTrue(last.get('cancelled'), last)
        self.assertIsNone(engine.pending_v2_ui)
        self.assertEqual((target.health, landed), (85, [5, 5, 5]))

    def test_server_sand_prediction_matches_no_counter_settlement(self):
        sand_prediction_trace(self, self.shipped_rules)


if __name__ == '__main__':
    unittest.main()
