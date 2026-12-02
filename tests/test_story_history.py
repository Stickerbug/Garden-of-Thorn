# -*- coding: utf-8 -*-
"""故事模式「旅程历史」（2026-10-09）：摘要落库、弃局挂钩、列表与详情。

跑在独立临时库上，不碰真实旅程数据。
"""

from __future__ import annotations

import gc
import os
import tempfile
import unittest
from contextlib import closing

import db
from gtn.application import battle_pass
from gtn.rules import story_engine
from gtn.rules.story_mode import generate_boss_rush_map, generate_story_map
from gtn.storage import story_history


def _make_state(phase='journey_setup', character_id='orbiter', floor=12, gold=233):
    return {
        'schema_version': 1,
        'content_version': 'story-redesign-10-test',
        'phase': phase,
        'character_id': character_id,
        'difficulty': 'hard',
        'journey_mode': 'standard',
        'stage': 2,
        'current_floor': floor,
        'current_node_id': 'n-1',
        'journey_seed': 'seed-abc',
        'player': {
            'health': 44,
            'max_health': 80,
            'gold': gold,
            'deck': [
                {'def_id': 'basic', 'upgraded': False},
                {'def_id': 'web', 'upgraded': True},
                {'def_id': 'knife', 'upgraded': True},
            ],
            'relics': ['orbital_surround', 'energetic'],
        },
        'map': {
            'floors': [
                {'nodes': [
                    {'id': 'n-1', 'type': 'combat', 'status': 'completed', 'floor': 1},
                    {'id': 'n-2', 'type': 'elite', 'status': 'available', 'floor': 1},
                ]},
            ],
            'edges': [{'from': 'n-1', 'to': 'n-2'}],
        },
    }


class _TempDbCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, 'story-history.sqlite3')
        db.init_db()
        self.user_a, _ = db.create_user('HistTesterA', 'Aa1!aaaa')
        self.user_b, _ = db.create_user('HistTesterB', 'Aa1!aaaa')
        self.uid_a = int(self.user_a['id'])
        self.uid_b = int(self.user_b['id'])

    def tearDown(self):
        db.DB_PATH = self.old_db_path
        gc.collect()   # Windows：释放连接池对临时库文件的占用
        self.temp_dir.cleanup()


class StageArchiveTests(unittest.TestCase):
    """换幕归档必须记「旧幕」的幕号（2026-11-10 修复的 off-by-one）。"""

    def test_stage_switch_archives_the_map_under_its_own_stage(self):
        from gtn.rules import story_engine

        state = {
            'stage': 1,
            'biome': 'garden',
            'map': {'floors': [{'nodes': [{'id': 'n-1'}]}], 'edges': []},
        }
        story_engine._enter_stage(state, 2, 'desert')
        self.assertEqual(state['stage'], 2)
        self.assertEqual(state['biome'], 'desert')
        self.assertEqual([item['stage'] for item in state['past_maps']], [1])
        self.assertEqual(state['past_maps'][0]['biome'], 'garden')

        state['map'] = {'floors': [{'nodes': [{'id': 'n-2'}]}], 'edges': []}
        story_engine._enter_stage(state, 3, 'ocean')
        self.assertEqual([item['stage'] for item in state['past_maps']], [1, 2])
        self.assertEqual(state['stage'], 3)


class StoryHistoryServiceTests(_TempDbCase):
    def test_xp_history_index_adopts_existing_ledger_and_preserves_first_story_row(self):
        run_id = 'legacy-xp-run'
        source_key = f'story:{run_id}'
        index_page = "SELECT rootpage FROM sqlite_master WHERE name = 'idx_battle_pass_story_source_key'"
        with closing(db.get_db_connection()) as conn, conn:
            self.assertEqual(story_history._story_xp_multiplier(conn, run_id), 1.0)
            self.assertIsNone(conn.execute(index_page).fetchone())
            battle_pass.ensure_pass_schema(conn)
            self.assertIsNotNone(conn.execute(index_page).fetchone())
            conn.execute('DROP INDEX idx_battle_pass_story_source_key')
            conn.executemany(
                '''INSERT INTO battle_pass_xp_ledger
                   (user_id, season_id, source, source_key, xp, multiplier, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, '2026-11-11T00:00:00Z')''',
                [
                    (self.uid_a, 'old', 'match', source_key, 50, 9.0),
                    (self.uid_b, 'old', 'story', source_key, 0, 4.5),
                    (self.uid_a, 'new', 'story', source_key, 50, 3.0),
                ],
            )
            self.assertEqual(story_history._story_xp_multiplier(conn, run_id), 4.5)

        db.init_db()
        with closing(db.get_db_connection()) as conn:
            adopted = conn.execute(index_page).fetchone()[0]
            self.assertEqual(story_history._story_xp_multiplier(conn, run_id), 4.5)
            self.assertEqual(story_history._story_xp_multiplier(conn, 'absent'), 1.0)

        db.init_db()
        with closing(db.get_db_connection()) as conn:
            self.assertEqual(conn.execute(index_page).fetchone()[0], adopted)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM battle_pass_xp_ledger').fetchone()[0], 3)

    def test_record_and_list_with_filters(self):
        with db.get_db_connection() as conn:
            story_history.record_run_summary_conn(
                conn, 'run-a', self.uid_a, _make_state(phase='complete'),
                started_at='2026-10-09T01:00:00Z', ended_at='2026-10-09T02:30:00Z',
                result='victory',
            )
            story_history.record_run_summary_conn(
                conn, 'run-b', self.uid_a, _make_state(phase='game_over', character_id='mage', floor=5),
                started_at='2026-10-09T03:00:00Z', ended_at='2026-10-09T03:20:00Z',
                result='defeat',
            )
            conn.commit()
            rows = story_history.list_history(conn, self.uid_a)
        self.assertEqual([row['run_id'] for row in rows], ['run-b', 'run-a'])
        victory = next(row for row in rows if row['run_id'] == 'run-a')
        self.assertEqual(victory['result'], 'victory')
        self.assertEqual(victory['character_id'], 'orbiter')
        self.assertEqual(victory['stage_reached'], 2)
        self.assertEqual(victory['floor_reached'], 12)
        self.assertEqual(victory['deck_size'], 3)
        self.assertEqual(victory['upgrade_count'], 2)
        self.assertEqual(victory['relic_count'], 2)
        self.assertEqual(victory['gold'], 233)
        self.assertEqual(victory['duration_seconds'], 5400)
        with db.get_db_connection() as conn:
            only_defeat = story_history.list_history(conn, self.uid_a, result='defeat')
            only_mage = story_history.list_history(conn, self.uid_a, character_id='mage')
            others = story_history.list_history(conn, 99999)
        self.assertEqual([row['run_id'] for row in only_defeat], ['run-b'])
        self.assertEqual([row['run_id'] for row in only_mage], ['run-b'])
        self.assertEqual(others, [])

    def test_abandon_hook_records_defeat_and_abandoned(self):
        state_over = _make_state(phase='game_over')
        state_mid = _make_state(phase='room', character_id='mage')
        run1, _ = db.create_story_run(self.uid_a, 'seed-1', 'story-redesign-10-test', state_over)
        run2, _ = db.create_story_run(self.uid_b, 'seed-2', 'story-redesign-10-test', state_mid)
        self.assertTrue(db.abandon_story_run(self.uid_a, run1['id']))
        self.assertTrue(db.abandon_story_run(self.uid_b, run2['id']))
        with db.get_db_connection() as conn:
            rows7 = story_history.list_history(conn, self.uid_a)
            rows8 = story_history.list_history(conn, self.uid_b)
        self.assertEqual(len(rows7), 1)
        self.assertEqual(rows7[0]['result'], 'defeat')      # game_over → 战败
        self.assertEqual(len(rows8), 1)
        self.assertEqual(rows8[0]['result'], 'abandoned')   # 中途弃局

    def test_abandon_does_not_overwrite_existing_summary(self):
        state = _make_state(phase='complete')
        run, _ = db.create_story_run(self.uid_a, 'seed-3', 'story-redesign-10-test', state)
        with db.get_db_connection() as conn:
            story_history.record_run_summary_conn(
                conn, run['id'], self.uid_a, state,
                started_at='2026-10-09T01:00:00Z', ended_at='2026-10-09T01:10:00Z',
                result='victory',
            )
            conn.commit()
        db.abandon_story_run(self.uid_a, run['id'])  # 通关后 UI 关闭旧局
        with db.get_db_connection() as conn:
            rows = story_history.list_history(conn, self.uid_a)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['result'], 'victory')      # 不被覆盖

    def test_detail_includes_deck_relics_map_route(self):
        state = _make_state(phase='game_over')
        run, _ = db.create_story_run(self.uid_a, 'seed-4', 'story-redesign-10-test', state)
        db.abandon_story_run(self.uid_a, run['id'])
        with db.get_db_connection() as conn:
            detail = story_history.get_history_detail(conn, self.uid_a, run['id'])
            missing = story_history.get_history_detail(conn, self.uid_a, 'no-such-run')
        self.assertIsNone(missing)
        self.assertEqual(detail['summary']['result'], 'defeat')
        self.assertEqual(len(detail['deck']), 3)
        self.assertEqual(detail['deck'][1], {'def_id': 'web', 'upgraded': True, 'modifiers': {}})
        self.assertEqual(detail['relics'], ['orbital_surround', 'energetic'])
        self.assertEqual(detail['map']['current_node_id'], 'n-1')
        self.assertEqual(detail['route']['completed_nodes'], 1)
        self.assertEqual(detail['route']['visited'], [
            {'stage': 2, 'floor': 1, 'type': 'combat', 'final': False,
             'enemies': [], 'event_id': None, 'cards_gained': []},
        ])

    def test_detail_preserves_card_display_fields_from_the_saved_snapshot(self):
        state = _make_state(phase='game_over')
        hammer = {'instance_id': 'sc-00001', 'def_id': 'mjolnir', 'upgraded': True, 'upgrade_level': 16}
        first = {'instance_id': 'sc-00002', 'def_id': 'mjolnir', 'upgraded': False}
        second = {'instance_id': 'sc-00003', 'def_id': 'mjolnir', 'upgraded': False}
        state['player']['deck'] = [hammer, first, second, {'def_id': 'web', 'upgraded': True}]
        state['player']['next_card_serial'] = 4
        forged = story_engine._forge_story_cards(state, first, second, [], 'titan')
        forged['generated']['non_display_fixture'] = 'must not leave the snapshot'
        run, _ = db.create_story_run(self.uid_a, 'seed-card-history', 'story-redesign-10-test', state)
        db.abandon_story_run(self.uid_a, run['id'])

        with closing(db.get_db_connection()) as conn:
            detail = story_history.get_history_detail(conn, self.uid_a, run['id'])
            self.assertIsNone(story_history.get_history_detail(conn, self.uid_b, run['id']))

        self.assertEqual(detail['deck'][0], {
            'def_id': 'mjolnir', 'upgraded': True, 'modifiers': {}, 'upgrade_level': 16,
        })
        self.assertEqual(detail['deck'][1], {'def_id': 'web', 'upgraded': True, 'modifiers': {}})
        self.assertEqual(detail['deck'][2]['def_id'], forged['def_id'])
        definition = detail['deck'][2]['generated']
        for key in ('name', 'description', 'image_halves', 'source_card_defs'):
            self.assertEqual(definition[key], forged['generated'][key])
        self.assertEqual(definition['effects'], list(forged['generated']['effects']))
        self.assertNotIn('non_display_fixture', definition)
        self.assertNotIn('instance_id', detail['deck'][2])

    def test_detail_appends_unfinished_final_node(self):
        state = _make_state(phase='game_over')
        state['current_node_id'] = 'n-2'
        run, _ = db.create_story_run(self.uid_a, 'seed-5', 'story-redesign-10-test', state)
        db.abandon_story_run(self.uid_a, run['id'])
        with db.get_db_connection() as conn:
            detail = story_history.get_history_detail(conn, self.uid_a, run['id'])
        self.assertEqual(detail['route']['completed_nodes'], 1)
        self.assertEqual(detail['route']['visited'], [
            # 2026-10-14：路线条目带幕号（及战斗/事件/卡牌细节字段）。
            {'stage': 2, 'floor': 1, 'type': 'combat', 'final': False,
             'enemies': [], 'event_id': None, 'cards_gained': []},
            {'stage': 2, 'floor': 1, 'type': 'elite', 'final': True,
             'enemies': [], 'event_id': None, 'cards_gained': []},
        ])


    def test_detail_maps_are_labelled_with_their_own_stage(self):
        """详情返回的多幕地图，幕号与地图本身一一对应（1、2、3 幕不再整体 +1）。"""
        state = _make_state(phase='game_over')
        state['past_maps'] = [
            {'stage': 1, 'biome': 'garden', 'map': {'floors': [], 'edges': []}},
            {'stage': 2, 'biome': 'desert', 'map': {'floors': [], 'edges': []}},
        ]
        state['stage'] = 3
        state['biome'] = 'ocean'
        run, _ = db.create_story_run(self.uid_a, 'seed-6', 'story-redesign-10-test', state)
        with db.get_db_connection() as conn:
            story_history.record_run_summary_conn(
                conn, run['id'], self.uid_a, state,
                started_at='2026-11-10T01:00:00Z', ended_at='2026-11-10T02:00:00Z',
                result='defeat',
            )
            conn.commit()
            detail = story_history.get_history_detail(conn, self.uid_a, run['id'])
        self.assertEqual([section['stage'] for section in detail['maps']], [1, 2, 3])
        self.assertEqual(detail['maps'][0]['biome'], 'garden')
        self.assertEqual(detail['maps'][1]['biome'], 'desert')

    def test_detail_preserves_map_labels_in_old_archives(self):
        biomes = ('garden', 'jungle', 'factory')
        for mode, generate_map in (('standard', generate_story_map), ('boss_rush', generate_boss_rush_map)):
            with self.subTest(mode=mode):
                seed = f'old-stage-archive-{mode}'
                state = _make_state(phase='game_over')
                state.update(stage=3, biome=biomes[2], journey_mode=mode, current_node_id='')
                state['map'] = generate_map(seed, 3, biomes[2])
                # The old writer stamped the next stage and biome on the previous map.
                state['past_maps'] = [
                    {'stage': stage + 1, 'biome': biomes[stage], 'map': generate_map(seed, stage, biomes[stage - 1])}
                    for stage in (1, 2)
                ]
                run, _ = db.create_story_run(self.uid_a, seed, state['content_version'], state)
                self.assertTrue(db.abandon_story_run(self.uid_a, run['id']))
                with closing(db.get_db_connection()) as conn:
                    saved = conn.execute('SELECT state_json FROM story_runs WHERE id = ?', (run['id'],)).fetchone()[0]
                    detail = story_history.get_history_detail(conn, self.uid_a, run['id'])
                    self.assertIsNone(story_history.get_history_detail(conn, self.uid_b, run['id']))
                    self.assertEqual(
                        conn.execute('SELECT state_json FROM story_runs WHERE id = ?', (run['id'],)).fetchone()[0],
                        saved,
                    )
                self.assertEqual(detail['summary']['stage_reached'], 3)
                self.assertEqual([(item['stage'], item['biome']) for item in detail['maps']],
                                 list(enumerate(biomes, start=1)))
                self.assertEqual([item['map'] for item in detail['maps'][:2]],
                                 [item['map'] for item in state['past_maps']])


if __name__ == '__main__':
    unittest.main()
