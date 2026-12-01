import unittest
from random import Random
from unittest.mock import patch

from cards import CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2


class FirstBloomSewageTests(unittest.TestCase):
    @staticmethod
    def prepare_engine(engine, previous_types=None):
        previous_types = list(previous_types or [])
        engine.phase = 'draft'
        engine.player_draft_started[0] = True
        engine.draft_type_order = previous_types + ['bloom']
        engine.draft_picks[0] = ['Basic'] * len(previous_types)
        engine.draft_pool = [
            CardInstance(def_id='Rose'),
            CardInstance(def_id='Fries'),
            CardInstance(def_id='ManaOrb'),
            CardInstance(def_id='Sewage'),
        ]
        return engine

    def test_first_bloom_replaces_rightmost_option_in_both_engines(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = self.prepare_engine(engine_type(), previous_types=['thorn'])
                generated = [
                    CardInstance(def_id='Rose'),
                    CardInstance(def_id='Fries'),
                    CardInstance(def_id='ManaOrb'),
                ]
                with patch('game_engine.generate_draft_options', return_value=generated):
                    engine._generate_draft_options_for_player(0)
                self.assertEqual(
                    [card.def_id for card in engine.draft_options[0]],
                    ['Rose', 'Fries', 'Sewage'],
                )

    def test_existing_sewage_is_not_moved_or_duplicated(self):
        engine = self.prepare_engine(GameEngine())
        generated = [
            CardInstance(def_id='Sewage'),
            CardInstance(def_id='Fries'),
            CardInstance(def_id='ManaOrb'),
        ]
        with patch('game_engine.generate_draft_options', return_value=generated):
            engine._generate_draft_options_for_player(0)
        self.assertEqual(
            [card.def_id for card in engine.draft_options[0]],
            ['Sewage', 'Fries', 'ManaOrb'],
        )

    def test_later_bloom_round_keeps_weighted_options(self):
        engine = self.prepare_engine(GameEngine(), previous_types=['bloom'])
        generated = [
            CardInstance(def_id='Rose'),
            CardInstance(def_id='Fries'),
            CardInstance(def_id='ManaOrb'),
        ]
        with patch('game_engine.generate_draft_options', return_value=generated):
            engine._generate_draft_options_for_player(0)
        self.assertEqual(
            [card.def_id for card in engine.draft_options[0]],
            ['Rose', 'Fries', 'ManaOrb'],
        )

    def test_normal_draft_preserves_legacy_rng_progress(self):
        engine = self.prepare_engine(GameEngine(), previous_types=['bloom'])
        engine.draft_pool = [CardInstance(def_id) for def_id in ('Sewage', 'ManaOrb', 'Coffee', 'Chilli')]
        actual = Random(1234)
        expected = Random(1234)
        # Four draws for the legacy permutation and three for the visible options.
        for _ in range(7):
            expected.random()

        with patch('gtn.rules.draft_options.random', actual):
            engine._generate_draft_options_for_player(0)

        self.assertEqual(len(engine.draft_options[0]), 3)
        self.assertEqual(actual.getstate(), expected.getstate())

    def test_reroll_of_first_bloom_returns_to_weighted_options(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = self.prepare_engine(engine_type())
                engine.draft_options[0] = [
                    CardInstance(def_id='Rose'),
                    CardInstance(def_id='Fries'),
                    CardInstance(def_id='Sewage'),
                ]
                generated = [
                    CardInstance(def_id='ManaOrb'),
                    CardInstance(def_id='Coffee'),
                    CardInstance(def_id='Chilli'),
                ]
                with patch('game_engine.generate_draft_options', return_value=generated):
                    result = engine.draft_reroll(0)
                success = result.get('success') if isinstance(result, dict) else result
                self.assertTrue(success)
                self.assertEqual(
                    [card.def_id for card in engine.draft_options[0]],
                    ['ManaOrb', 'Coffee', 'Chilli'],
                )

    def test_reroll_avoids_previous_options_when_enough_remain(self):
        for engine_type in (GameEngine, GameEngine2v2):
            with self.subTest(engine=engine_type.__name__):
                engine = self.prepare_engine(engine_type())
                engine.draft_pool.extend([CardInstance('Coffee'), CardInstance('Chilli')])
                engine.draft_options[0] = engine.draft_pool[:3]
                actual = Random(1234)
                expected = Random(1234)
                bloom_ids = {card.def_id for card in engine.draft_pool if card.card_type == 'bloom'}
                # The discarded permutation draws once per unique card, followed by three visible draws.
                for _ in range(len(bloom_ids) + 3):
                    expected.random()
                with patch('gtn.rules.draft_options.random', actual):
                    result = engine.draft_reroll(0)
                success = result.get('success') if isinstance(result, dict) else result
                self.assertTrue(success)
                self.assertCountEqual(
                    [card.instance_id for card in engine.draft_options[0]],
                    [card.instance_id for card in engine.draft_pool[3:]],
                )
                self.assertEqual(actual.getstate(), expected.getstate())


if __name__ == '__main__':
    unittest.main()
