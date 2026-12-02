import unittest
from contextlib import ExitStack

from cards import CardInstance
from compat.engine_rules_fixture import load_shipped_rules
from game_engine import EquipmentInstance, GameEngine
from game_engine_2v2 import GameEngine2v2


class ShippedCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        cls.rules = load_shipped_rules(stack)

    def make_engine(self, engine_class=GameEngine):
        engine = engine_class()
        self.rules.apply(engine)
        engine.phase = 'action'
        engine.current_player = 0
        engine.players[0].elixir = engine.players[0].magic = 20
        return engine


def _equip(engine, pid, def_id='Disc'):
    eq = EquipmentInstance(CardInstance(def_id), owner=pid)
    engine.players[pid].equipment.append(eq)
    return eq


class SewageTargetingTests(ShippedCardTests):
    def test_own_equipment_target_is_destroyed(self):
        engine = self.make_engine()
        own = _equip(engine, 0)
        sewage = CardInstance('Sewage')
        engine.players[0].hand.append(sewage)

        target = engine.play_card(0, sewage.instance_id)
        self.assertEqual(target['choice_type'], 'choose_target')
        self.assertTrue(target['choice_params']['include_self'])
        equipment = engine.resolve_choice(0, {'target_player_id': 0})
        self.assertEqual(equipment['choice_type'], 'choose_equipment')
        result = engine.resolve_choice(0, {'target_instance_id': own.card_instance.instance_id})

        self.assertTrue(result.get('success'))
        self.assertEqual(len(engine.players[0].equipment), 0)

    def test_opponent_equipment_target_still_destroyed(self):
        engine = self.make_engine()
        enemy = _equip(engine, 1)
        sewage = CardInstance('Sewage')
        engine.players[0].hand.append(sewage)

        result = engine.play_card(0, sewage.instance_id, {
            'target_player_id': 1, 'target_instance_id': enemy.card_instance.instance_id,
        })

        self.assertTrue(result.get('success'))
        self.assertEqual(len(engine.players[1].equipment), 0)

    def test_team_mode_allows_targeting_own_equipment(self):
        engine = self.make_engine(GameEngine2v2)
        own = _equip(engine, 0)
        sewage = CardInstance('Sewage')
        engine.players[0].hand.append(sewage)

        result = engine.play_card(0, sewage.instance_id, target_player_id=0, choice={
            'target_instance_id': own.card_instance.instance_id,
        })

        self.assertTrue(result.get('needs_response'))
        self.assertTrue(engine.resolve_forced_response().get('success'))
        self.assertEqual(engine.players[0].equipment, [])

    def test_empty_field_blocks_play(self):
        engine = self.make_engine()
        sewage = CardInstance('Sewage')
        engine.players[0].hand.append(sewage)

        can_play, reason = engine.can_play_card(0, sewage)

        self.assertFalse(can_play)
        self.assertIn('没有可摧毁的装备', reason)

    def test_own_equipment_only_still_allows_play(self):
        engine = self.make_engine()
        _equip(engine, 0)
        sewage = CardInstance('Sewage')

        can_play, reason = engine.can_play_card(0, sewage)

        self.assertTrue(can_play, reason)

    def test_auto_choice_only_hits_enemy_side(self):
        engine = self.make_engine()
        engine._auto_resolve_choices_for = 0
        _equip(engine, 0)
        protected = _equip(engine, 1)
        protected.card_instance.instance_flags.add('indestructible')
        _equip(engine, 1)
        sewage = CardInstance('Sewage')
        engine.players[0].hand.append(sewage)

        result = engine.play_card(0, sewage.instance_id)
        self.assertEqual(result.get('choice_type'), 'choose_equipment')
        choice = engine._default_choice_for_pending(engine.pending_choice)
        result = engine.resolve_choice(0, choice)

        self.assertTrue(result.get('success'))
        self.assertEqual(len(engine.players[0].equipment), 1)
        self.assertEqual(engine.players[1].equipment, [protected])

    def test_indestructible_only_field_blocks_play(self):
        engine = self.make_engine()
        enemy = _equip(engine, 1)
        enemy.card_instance.instance_flags.add('indestructible')
        sewage = CardInstance('Sewage')
        engine.players[0].hand.append(sewage)

        result = engine.play_card(0, sewage.instance_id, {
            'target_player_id': 1, 'target_instance_id': enemy.card_instance.instance_id,
        })

        self.assertFalse(result.get('success'))
        self.assertIn('没有可摧毁的装备', result.get('error', ''))

    def test_indestructible_target_keeps_other_equipment_destroyable(self):
        engine = self.make_engine()
        enemy = _equip(engine, 1)
        enemy.card_instance.instance_flags.add('indestructible')
        _equip(engine, 1)
        sewage = CardInstance('Sewage')
        engine.players[0].hand.append(sewage)

        can_play, _ = engine.can_play_card(0, sewage)
        self.assertTrue(can_play)
        result = engine.play_card(0, sewage.instance_id, {
            'target_player_id': 1, 'target_instance_id': enemy.card_instance.instance_id,
        })

        self.assertTrue(result.get('success'))
        self.assertEqual(len(engine.players[1].equipment), 2)


class TargetedCardPlayGateTests(ShippedCardTests):
    """同类问题排查：目标选择牌空目标时的服务端出牌门槛（UI 之外的兜底）。"""

    def _engine_with_hand(self, *def_ids):
        engine = self.make_engine()
        hand = [CardInstance(def_id) for def_id in def_ids]
        engine.players[0].hand.extend(hand)
        return engine, hand

    def test_fission_without_attack_card_is_rejected(self):
        engine, hand = self._engine_with_hand('Fission', 'Rose')
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertFalse(can_play)
        self.assertIn('没有可选择的目标牌', reason)

    def test_fission_with_attack_card_is_allowed(self):
        engine, hand = self._engine_with_hand('Fission', 'Basic')
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertTrue(can_play, reason)

    def test_fusion_without_pair_is_rejected(self):
        engine, hand = self._engine_with_hand('Fusion', 'Basic', 'Bone')
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertFalse(can_play)
        self.assertIn('同名攻击牌', reason)

    def test_fusion_with_pair_is_allowed(self):
        engine, hand = self._engine_with_hand('Fusion', 'Basic', 'Basic')
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertTrue(can_play, reason)

    def test_fallback_reads_live_instance_marks(self):
        engine, hand = self._engine_with_hand('Rose')
        card = hand[0]
        self.assertEqual(engine.can_play_card(0, card), (True, ''))

        card.instance_flags.add('mark:fusion')
        self.assertEqual(engine.can_play_card(0, card), (False, '手中没有2张同名攻击牌'))

        card.disabled_flags.add('mark:fusion')
        self.assertEqual(engine.can_play_card(0, card), (True, ''))

    def test_mimic_without_other_card_is_rejected(self):
        engine, hand = self._engine_with_hand('Mimic')
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertFalse(can_play)
        self.assertIn('没有可复制的牌', reason)

    def test_mimic_with_other_card_is_allowed(self):
        engine, hand = self._engine_with_hand('Mimic', 'Rose')
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertTrue(can_play, reason)

    def test_chromosome_with_empty_discard_is_rejected(self):
        engine, hand = self._engine_with_hand('Chromosome')
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertFalse(can_play)
        self.assertIn('弃牌堆没有可选择的目标牌', reason)

    def test_chromosome_with_discard_card_is_allowed(self):
        engine, hand = self._engine_with_hand('Chromosome')
        engine.players[0].discard.append(CardInstance('Rose'))
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertTrue(can_play, reason)

    def test_filter_keeps_distinct_cards_from_legacy_id_collisions(self):
        engine, hand = self._engine_with_hand('Chromosome')
        original = CardInstance('Rose')
        same = CardInstance('Rose', instance_id=original.instance_id)
        changed = CardInstance('Rose', instance_id=original.instance_id, bonus_damage=2)
        separate = CardInstance('Rose')
        engine.players[0].discard.extend((original, same, changed, original, separate))

        candidates = engine._filter_candidates({'zone': 'discard'}, 0, source_card=hand[0])

        self.assertEqual([id(item) for item in candidates], [id(original), id(changed), id(separate)])

    def test_magicsewage_without_equipment_is_rejected(self):
        engine, hand = self._engine_with_hand('MagicSewage')
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertFalse(can_play)
        self.assertIn('没有可摧毁的装备', reason)

    def test_magicsewage_with_equipment_is_allowed(self):
        engine, hand = self._engine_with_hand('MagicSewage')
        _equip(engine, 1)
        can_play, reason = engine.can_play_card(0, hand[0])
        self.assertTrue(can_play, reason)


if __name__ == '__main__':
    unittest.main()
