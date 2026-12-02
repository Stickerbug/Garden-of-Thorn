# -*- coding: utf-8 -*-
"""故事引擎热路径优化的行为与性能契约。"""

import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from gtn.rules import story_engine as engine
from gtn.rules import story_journal
from gtn.rules.story_mode import build_initial_story_state


class StoryPerformanceHotspotTests(unittest.TestCase):
    def test_presentation_expands_new_actors_and_writes_effect_resets(self):
        state = {'player': {'health': 60}, 'combat': {'enemies': []}}
        events = engine._StoryEventList(state)
        enemy = {'id': 'new-enemy', 'health': 31, 'max_health': 40, 'shield': 3, 'weak': '0'}
        state['combat']['enemies'].append(enemy)
        events.append({'type': 'enemy_summoned', 'enemy_id': enemy['id']})

        entry = events[-1]['presentation_patch']['enemies'][enemy['id']]
        self.assertEqual(entry['health'], 31)
        self.assertEqual(entry['max_health'], 40)
        self.assertEqual(tuple(entry['effects']), story_journal._PRESENTATION_EFFECT_KEYS)
        self.assertEqual(entry['effects']['shield'], 3)
        self.assertEqual(entry['effects']['weak'], 0)
        entry['effects']['power'] = 99

        enemy.update(shield='0', poison=2)
        events.append({'type': 'status', 'enemy_id': enemy['id'], 'status': 'poison'})

        patch = events[-1]['presentation_patch']['enemies'][enemy['id']]
        self.assertEqual(patch, {'effects': {'shield': 0, 'poison': 2}})

        state['combat']['enemies'].clear()
        events.append({'type': 'enemy_defeated', 'enemy_id': enemy['id']})

        self.assertEqual(events[-1]['presentation_patch']['enemies'], {enemy['id']: None})

    def test_story_copy_preserves_shared_values_and_mixed_legacy_seat_keys(self):
        hand = [{'def_id': 'basic'}]
        player = {'deck': hand}
        effects = ({'type': 'damage', 'amount': 9},)
        state = {
            'player': player,
            'players': [player],
            'combat': {'hand': hand, 'seat_states': {'0': {}, 0: {'hand': hand}}},
            'generated': effects,
            'other_generated': effects,
        }

        snapshot = engine._checkpoint_snapshot(state)

        self.assertEqual(snapshot['combat'], state['combat'])
        self.assertEqual(list(snapshot['combat']['seat_states']), ['0', 0])
        self.assertIs(snapshot['player'], snapshot['players'][0])
        self.assertIs(snapshot['combat']['hand'], snapshot['combat']['seat_states'][0]['hand'])
        self.assertIs(snapshot['combat']['hand'], snapshot['player']['deck'])
        self.assertIs(snapshot['generated'], snapshot['other_generated'])
        snapshot['generated'][0]['amount'] = 1
        snapshot['combat']['hand'].clear()
        self.assertEqual(effects[0]['amount'], 9)
        self.assertEqual(hand, [{'def_id': 'basic'}])

    def test_story_copy_preserves_legacy_object_deepcopy(self):
        calls = []

        class LegacyValue:
            def __deepcopy__(self, memo):
                calls.append(self)
                return {'detached': True}

        value = LegacyValue()
        snapshot = engine._checkpoint_snapshot({'left': [value], 'right': [value]})

        self.assertEqual(calls, [value])
        self.assertIs(snapshot['left'][0], snapshot['right'][0])
        self.assertEqual(snapshot['left'][0], {'detached': True})

    def test_checkpoint_excludes_old_checkpoints_before_deepcopy(self):
        player = {'deck': [{'def_id': 'basic', 'instance_id': 'card-1'}]}
        state = {
            'player': player,
            'players': [player],
            'map': {'floors': [{'nodes': []}]},
            'last_events': [{'type': 'old-event'}],
            'recovery_checkpoint': {'state': {'large': list(range(100))}},
            'floor_entry_checkpoint': {'state': {'large': list(range(100))}},
        }
        expected = copy.deepcopy(state)
        expected.pop('recovery_checkpoint', None)
        expected.pop('floor_entry_checkpoint', None)
        expected['last_events'] = []

        with patch('gtn.rules.story_engine.copy.deepcopy', wraps=copy.deepcopy) as deepcopy_mock:
            snapshot = engine._checkpoint_snapshot(state)

        copied_input = deepcopy_mock.call_args_list[0].args[0]
        self.assertNotIn('recovery_checkpoint', copied_input)
        self.assertNotIn('floor_entry_checkpoint', copied_input)
        self.assertEqual(copied_input['last_events'], [])
        self.assertEqual(snapshot, expected)
        self.assertIs(snapshot['player'], snapshot['players'][0])
        self.assertIsNot(snapshot['map'], state['map'])

    def test_end_turn_replaces_old_recovery_and_keeps_the_floor_checkpoint(self):
        seed = 'story-copy-end-turn'
        state = build_initial_story_state(seed)
        engine._start_combat(
            state, {'type': 'combat'}, seed, [], encounter_override=[{'def_id': 'soldier_ant'}],
        )
        state['combat']['opening_redraw_pending'] = False
        engine._capture_floor_entry_checkpoint(state)
        engine._capture_recovery_checkpoint(state, 'combat_entry')
        state['last_events'] = [{'type': 'previous-event'}]
        before = copy.deepcopy(state)

        with patch.object(engine.copy, 'deepcopy', wraps=copy.deepcopy) as deepcopy_mock:
            updated, events = engine.apply_story_action(state, 'end_turn', {}, seed)

        copied_input = deepcopy_mock.call_args_list[0].args[0]
        self.assertIsNone(copied_input['recovery_checkpoint'])
        self.assertEqual(copied_input['last_events'], [])
        self.assertEqual(state, before)
        self.assertEqual(updated['last_events'], events)
        self.assertEqual(updated['recovery_checkpoint']['kind'], 'combat_progress')
        self.assertEqual(updated['floor_entry_checkpoint'], before['floor_entry_checkpoint'])
        self.assertIsNot(updated['floor_entry_checkpoint'], state['floor_entry_checkpoint'])

    def test_damage_prediction_only_calculates_distinct_physical_hit_values(self):
        state = {
            'player': {'relics': []},
            'combat': {'elixir': 3, 'magic': 0, 'turn_damage_multiplier': 1},
        }
        enemy = {'id': 'enemy-1', 'health': 30, 'shield': 0}
        for modifiers, expected_hits, expected_calls in (
            ({}, [2, 2, 2, 2], 1),
            ({'damage_bonus': 3}, [5, 2, 2, 2], 2),
        ):
            with self.subTest(modifiers=modifiers):
                card = {'def_id': 'sand', 'instance_id': 'card-sand', 'modifiers': modifiers}
                with patch.object(engine, '_player_attack_hit_amount', wraps=engine._player_attack_hit_amount) as compute:
                    prediction = engine._card_damage_prediction(state, card, enemy)
                self.assertEqual(prediction['hits'], expected_hits)
                self.assertEqual(compute.call_count, expected_calls)

    def test_damage_prediction_spends_evil_eye_only_in_preview(self):
        state = {
            'player': {'relics': []},
            'combat': {'elixir': 3, 'power': 10},
        }
        card = {'def_id': 'sand', 'instance_id': 'card-sand', 'upgraded': False}
        enemy = {'id': 'enemy-1', 'health': 60, 'evil_eye': 1, 'intent': {'entries': []}}

        prediction = engine._card_damage_prediction(state, card, enemy)

        self.assertEqual(prediction['hits'], [3, 12, 12, 12])
        self.assertEqual(enemy['evil_eye'], 1)
        self.assertEqual(engine._card_damage_prediction(state, card, enemy), prediction)

    def test_multi_target_predictions_share_only_the_attacker_calculation(self):
        card = {
            'instance_id': 'status-attack',
            'def_id': 'titan:fixture',
            'generated': {
                'type': 'thorn', 'target': 'enemy', 'cost_e': 1,
                'effects': ({'type': 'damage_per_status', 'amount': 6, 'base_hits': 1},),
            },
            'modifiers': {'damage_bonus': 4},
        }
        enemies = [
            {'id': 'unmarked', 'def_id': 'soldier_ant', 'health': 60},
            {'id': 'vulnerable', 'def_id': 'soldier_ant', 'health': 60, 'vulnerable': 1, 'shield': 2},
            {'id': 'defended', 'def_id': 'soldier_ant', 'health': 60, 'evade': 1, 'evil_eye': 2},
        ]
        combat = {'turn': 'player', 'elixir': 3, 'power': 4, 'hand': [card], 'enemies': enemies}
        state = {'player': {'relics': []}, 'combat': combat}
        expected = {enemy['id']: engine._card_damage_prediction(state, card, enemy) for enemy in enemies}

        with patch.object(engine, '_player_attack_hit_amount', wraps=engine._player_attack_hit_amount) as compute:
            engine._refresh_combat_projections(state)

        self.assertEqual(compute.call_count, 3)
        self.assertEqual(combat['damage_predictions'][card['instance_id']]['by_target'], expected)
        self.assertEqual(expected['unmarked']['hits'], [14])
        self.assertEqual(expected['vulnerable']['hits'], [19, 15, 15])
        self.assertEqual(expected['defended']['hits'], [0, 1, 1])
        self.assertEqual(enemies[-1]['evil_eye'], 2)

    def test_projection_parses_each_hand_card_once(self):
        enemy_def_id = next(iter(engine.STORY_ENEMIES))
        state = {
            'player': {'relics': []},
            'combat': {
                'turn': 'player',
                'elixir': 3,
                'magic': 0,
                'hand': [
                    {'def_id': 'basic', 'instance_id': 'card-1', 'upgraded': False},
                    {'def_id': 'basic', 'instance_id': 'card-2', 'upgraded': False},
                ],
                'enemies': [{
                    'id': 'enemy-1', 'def_id': enemy_def_id,
                    'health': 30, 'max_health': 30, 'shield': 0, 'move_index': 0,
                }],
            },
        }
        with patch('gtn.rules.story_engine._card_values', wraps=engine._card_values) as values_mock:
            engine._refresh_combat_projections(state)
        self.assertEqual(values_mock.call_count, 2)
        self.assertIn('card-1', state['combat']['damage_predictions'])
        self.assertIn('card-2', state['combat']['damage_predictions'])

    def test_projection_reuses_bulb_targets_and_refreshes_hands_after_state_changes(self):
        hand = [
            {'instance_id': 'normal', 'def_id': 'basic'},
            {'instance_id': 'wide', 'def_id': 'lightning'},
            {'instance_id': 'priority', 'def_id': 'demon_plague'},
        ]
        enemies = [
            {'id': 'normal-enemy', 'def_id': 'soldier_ant', 'health': 60},
            {'id': 'bulb-enemy', 'def_id': 'soldier_ant', 'health': 60, 'bulb': '1'},
            {'id': 'dead-enemy', 'def_id': 'soldier_ant', 'health': 0},
        ]
        combat = {'turn': 'player', 'elixir': 5, 'hand': hand, 'enemies': enemies}
        state = {'player': {'relics': []}, 'combat': combat}

        with patch.object(engine, '_bulb_restricted_targets', wraps=engine._bulb_restricted_targets) as bulb_scan:
            engine._refresh_combat_projections(state)
        self.assertEqual(bulb_scan.call_count, 1)
        predictions = combat['damage_predictions']
        self.assertEqual(list(predictions['normal']['by_target']), ['bulb-enemy'])
        self.assertEqual(list(predictions['wide']['by_target']), ['normal-enemy', 'bulb-enemy'])
        self.assertEqual(combat['playable_card_ids'], ['priority'])

        combat.update(elixir=3, blind_active=True)
        engine._refresh_combat_projections(state)

        self.assertEqual(combat['damage_predictions'], {})
        self.assertEqual(combat['playable_card_ids'], ['normal', 'wide'])

    def test_opening_pile_classifies_each_card_once_and_preserves_shuffle_order(self):
        seed = 'story-innate-partition'
        state = build_initial_story_state(seed)
        deck = [
            {'instance_id': 'ordinary-a', 'def_id': 'basic'},
            {'instance_id': 'native', 'def_id': 'mage_cotton', 'upgraded': True},
            {'instance_id': 'ordinary-b', 'def_id': 'rose'},
            {'instance_id': 'granted', 'def_id': 'basic', 'modifiers': {'extra_tags': ['innate']}},
        ]
        state['player']['deck'] = deck
        shuffled = list(deck)
        engine._rng(copy.deepcopy(state), seed, 'combat_start').shuffle(shuffled)
        innate = {'native', 'granted'}
        expected = [card for card in shuffled if card['instance_id'] not in innate]
        expected.extend(card for card in shuffled if card['instance_id'] in innate)

        with patch.object(engine, '_card_has_tag', wraps=engine._card_has_tag) as has_tag:
            fields = engine._initial_seat_combat_fields(state, seed, 0)

        self.assertEqual(fields['draw_pile'], expected)
        self.assertEqual(has_tag.call_count, len(deck))
        for card, original in zip(fields['draw_pile'], expected):
            self.assertIsNot(card, original)

    def test_generated_card_tag_read_keeps_settlement_effects_detached(self):
        card = {
            'def_id': 'titan:fixture',
            'generated': {'tags': ('innate',), 'effects': ({'type': 'damage', 'amount': 9},)},
        }

        self.assertTrue(engine._card_has_tag(card, 'innate'))
        values = engine._card_values(card)
        values['effects'][0]['amount'] = 2

        self.assertEqual(card['generated']['effects'][0]['amount'], 9)

    def test_magic_gain_reads_equipment_once_and_preserves_trigger_order(self):
        enemy = {'id': 'enemy-1', 'health': 20}
        equipment = [
            {'def_id': 'magic_nether_lightning'},
            {'def_id': 'magic_elemental_force'},
            {'def_id': 'mage_chromosome'},
        ]
        combat = {'magic': 3, 'enemies': [enemy], 'equipment': equipment}
        state = {'combat': combat, 'journey_seed': 'story-magic-hooks'}
        events = []

        with patch.object(engine, '_card_values', wraps=engine._card_values) as values:
            engine._gain_magic(state, 2, events)

        self.assertEqual(values.call_count, len(equipment))
        self.assertEqual(
            [event.get('status', event['type']) for event in events],
            ['magic', 'shield', 'temporary_power', 'static', 'static'],
        )
        self.assertEqual(combat['shield'], 4)
        self.assertEqual(combat['temporary_power'], 2)
        self.assertEqual(enemy['static'], 6)
        self.assertEqual(state['rng_streams'], {'magic_random_static': 2})

    def test_playable_check_has_no_unused_hand_projection(self):
        source = Path(engine.__file__).read_text(encoding='utf-8')
        block = source.split('def _is_card_playable(', 1)[1].split('def _selected_cards(', 1)[0]
        self.assertNotIn('selectable_hand', block)


if __name__ == '__main__':
    unittest.main()
