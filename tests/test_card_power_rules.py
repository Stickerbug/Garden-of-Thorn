import unittest
from pathlib import Path

from cards import CARD_DEFS, MAX_CARD_POWER, CardDef, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from mod_loader import load_mod


def make_card_def(def_id, card_type, *, v2_events=None, flags=None):
    return CardDef(
        def_id,
        def_id,
        def_id,
        0,
        0,
        card_type,
        1,
        'Common',
        '',
        '',
        v2_events=dict(v2_events or {}),
        flags=set(flags or []),
    )


class CardPowerRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package = Path(__file__).resolve().parents[1] / 'mods' / 'Jurassic Cards Addition.gtnmod'
        mod = load_mod(str(package), resolve_assets=False)
        if mod.errors:
            raise AssertionError(mod.errors)
        cls.amber_def = next(card.to_card_def() for card in mod.cards if card.v2_resource['id'] == 'jurassic:amber')

    def setUp(self):
        self.test_ids = {'jurassic:amber', 'sewers:broccoli', 'test:ripening'}
        self.previous_defs = {key: CARD_DEFS.get(key) for key in self.test_ids}
        CARD_DEFS['jurassic:amber'] = self.amber_def
        CARD_DEFS['sewers:broccoli'] = make_card_def(
            'sewers:broccoli',
            'thorn',
            # mirror the shipped ``mark:sewers:broccoli`` data flag
            flags={'mark:sewers:broccoli'},
            v2_events={'on_play': {'steps': [
                {'op': 'deal_damage', 'target': 'target', 'amount': 10},
                {
                    # Round 50 / 批次 AN：``if`` 早已并进 ``if_else``。
                    'op': 'if_else',
                    'condition': {'op': 'play_was_countered'},
                    'then': [{'op': 'deal_damage', 'target': 'target', 'amount': 3, 'hits': 2}],
                },
            ]}},
        )
        CARD_DEFS['test:ripening'] = CardDef.from_resource({
            'id': 'test:ripening', 'card_type': 'thorn', 'property_caps': {'power_value': 18},
        })

    def tearDown(self):
        for key, old_value in self.previous_defs.items():
            if old_value is None:
                CARD_DEFS.pop(key, None)
            else:
                CARD_DEFS[key] = old_value

    def test_amber_clears_power_when_entering_hand(self):
        engine = GameEngine()
        card = CardInstance('jurassic:amber')
        card.power_value = -9
        card.instance_flags.add('power')

        engine.players[0].add_to_hand(card)

        self.assertEqual(card.power_value, 0)
        self.assertNotIn('power', card.instance_flags)

    def test_amber_does_not_lose_power_without_reducing_damage(self):
        engine = GameEngine()
        card = CardInstance('jurassic:amber')
        card.power_value = -6
        card.instance_flags.add('power')
        engine.players[0].hand.append(card)

        remaining = engine._apply_universal_damage_shields(0, 4, 1, '测试', 'physical')

        self.assertEqual(remaining, 4)
        self.assertEqual(card.power_value, -6)

    def test_disabled_amber_does_not_lose_more_power(self):
        engine = GameEngine()
        card = CardInstance('jurassic:amber')
        card.power_value = -12
        card.instance_flags.add('power')
        engine.players[0].hand.append(card)

        remaining = engine._apply_universal_damage_shields(0, 20, 1, '测试', 'physical')

        self.assertEqual(remaining, 20)
        self.assertEqual(card.power_value, -12)

    def test_amber_loses_power_for_actual_prevented_damage(self):
        engine = GameEngine()
        card = CardInstance('jurassic:amber')
        engine.players[0].hand.append(card)

        remaining = engine._apply_universal_damage_shields(0, 10, 1, '测试', 'physical')

        self.assertEqual(remaining, 8)
        self.assertEqual(card.power_value, -6)

    def test_amber_keeps_the_power_tag_when_reaching_exactly_zero(self):
        engine = GameEngine()
        card = CardInstance('jurassic:amber')
        card.power_value = 6
        engine.players[0].hand.append(card)

        remaining = engine._apply_universal_damage_shields(0, 10, 1, '测试', 'physical')

        self.assertEqual((remaining, card.power_value), (8, 0))
        self.assertIn('power', card.instance_flags)
        self.assertNotIn('power', card.disabled_flags)

    def test_broccoli_power_also_applies_to_counter_damage(self):
        engine = GameEngine()
        card = CardInstance('sewers:broccoli')
        card.power_value = 6
        card.instance_flags.add('power')
        card._sewers_was_countered_this_play = True
        engine.players[1].health = 100

        # The card's own data steps own the 10D + countered 3D x2 effect.
        engine._apply_card_effect(0, card, {'target_player': 1, 'target_id': 1})

        # 10D (+6 Power) plus the countered 3D x2 (+6 Power each).
        self.assertEqual(engine.players[1].health, 72)
        # Power is no longer cleared mid-play; the normal post-play cleanup owns it.
        self.assertEqual(card.power_value, 6)
        self.assertIn('power', card.instance_flags)

    def test_power_is_capped_when_card_state_is_loaded(self):
        card = CardInstance.from_dict({
            'def_id': 'sewers:broccoli',
            'instance_id': 999001,
            'power_value': MAX_CARD_POWER + 500,
        })

        self.assertEqual(card.power_value, MAX_CARD_POWER)

    def test_v2_power_addition_uses_global_cap(self):
        engine = GameEngine()
        card = CardInstance('sewers:broccoli')
        card.power_value = MAX_CARD_POWER - 1

        # Round 50 / 批次 AN：``card_prop_add`` 已并进
        # ``card_prop_change(mode:"add")``（Round 29/31），老测试改走真实步骤。
        engine._run_effect_list(
            0, card,
            [{'op': 'card_prop_change', 'mode': 'add', 'property': 'power_value',
              'value': 10, 'card': {'ref': 'current_card'}}],
            None, {},
        )

        self.assertEqual(card.power_value, MAX_CARD_POWER)
        self.assertIn('power', card.instance_flags)

    def test_declared_power_cap_applies_to_arbitrary_card(self):
        engine = GameEngine()
        card = CardInstance('test:ripening')
        card.power_value = 17

        engine._run_effect_list(
            0, card,
            [{'op': 'card_prop_change', 'mode': 'add', 'property': 'power_value',
              'value': 10, 'card': {'ref': 'current_card'}}],
            None, {},
        )

        self.assertEqual(card.power_value, 18)

    def test_damage_clamps_in_memory_power_in_1v1_and_2v2(self):
        for engine, target_id in ((GameEngine(), 1), (GameEngine2v2(), 2)):
            card = CardInstance('sewers:broccoli')
            card.power_value = MAX_CARD_POWER + 500
            engine.players[target_id].max_health = 2000
            engine.players[target_id].health = 2000

            dealt = engine.deal_attack_damage(
                target_id,
                0,
                1,
                attacker_id=0,
                source_card=card,
            )

            self.assertEqual(dealt, MAX_CARD_POWER)


if __name__ == '__main__':
    unittest.main()
