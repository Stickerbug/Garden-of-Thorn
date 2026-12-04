import unittest

import app
from cards import CardInstance
from game_engine import GameEngine


class ChoicePayloadValidationTests(unittest.TestCase):
    def test_card_instance_ids_can_cross_one_million(self):
        payload = {
            'target_instance_id': 1_000_466,
            'selected_instance_ids': [1_000_467, 1_000_468],
        }

        self.assertEqual(app.validate_choice_payload(payload), payload)

    def test_regular_choice_integer_keeps_tighter_limit(self):
        with self.assertRaisesRegex(ValueError, 'must be <= 1000000'):
            app.validate_choice_payload({'selection_index': 1_000_001})

    def test_card_instance_id_still_has_a_finite_limit(self):
        with self.assertRaisesRegex(ValueError, 'must be <= 1000000000000'):
            app.validate_choice_payload({'target_instance_id': 10**12 + 1})

    def test_selection_quotes_reserve_play_cost_and_only_reach_the_actor(self):
        engine = GameEngine()
        engine.phase = 'action'
        engine.current_player = 0
        source, candidate = CardInstance('Mimic'), CardInstance('Basic')
        source.cost_e_override = 1
        candidate.bonus_damage = 5
        engine.players[0].hand = [source, candidate]
        engine.players[0].elixir = 3

        result = engine.play_card(0, source.instance_id)
        expected = {candidate.instance_id: {'elixir': 3, 'disabled': True}}
        self.assertEqual(app.build_choice_request_payload(result)['selection_quotes'], expected)
        self.assertEqual(engine._public_pending_choice(0)['selection_quotes'], expected)
        self.assertNotIn('selection_quotes', engine._public_pending_choice(1))

        declined = engine.resolve_choice(0, {'target_instance_id': candidate.instance_id})
        self.assertFalse(declined['success'], declined)
        self.assertEqual(engine.players[0].elixir, 3)
        self.assertEqual([item.instance_id for item in engine.players[0].hand], [source.instance_id, candidate.instance_id])


if __name__ == '__main__':
    unittest.main()
