# -*- coding: utf-8 -*-
"""卡牌与配装统计的天梯、娱乐原版及特殊娱乐模式筛选。"""

import gc
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

import app
import db


ROOT = Path(__file__).resolve().parents[1]


class CardDraftModeFilterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, 'card-draft-mode-filters.sqlite3')
        db.init_db()
        self.samples = {
            '1v1': (1, 0),
            '1v1:ranked': (10, 4),
            '2v2:ranked': (20, 6),
            '1v1:original': (30, 9),
            '1v1:reality': (40, 12),
            '1v1:fancy': (50, 15),
            '1v1:ordered': (60, 18),
            '1v1:reality+fancy': (70, 21),
        }
        for mode, counts in self.samples.items():
            self.assertTrue(db.record_card_draft_counts(mode, {'alpha': counts}))
            self.assertTrue(db.record_card_draft_win_result(mode, [['alpha']], [0]))
            self.assertTrue(db.record_opening_event_pick_counts(mode, {'event_a': counts}))
            self.assertTrue(db.record_opening_event_win_result(mode, ['event_a'], [0]))

    def tearDown(self):
        db.release_wal_keeper()
        db.DB_PATH = self.old_db_path
        gc.collect()
        self.temp_dir.cleanup()

    @staticmethod
    def modes(data):
        return {item['mode'] for item in data['items']}

    def test_ranked_and_original_filters_include_only_expected_modes(self):
        self.assertEqual(self.modes(db.list_card_draft_stats(mode='ranked')), {'1v1:ranked', '2v2:ranked'})
        self.assertEqual(self.modes(db.list_card_draft_stats(mode='original')), {'1v1:original'})

    def test_special_filters_and_combinations_count_each_enabled_mode(self):
        self.assertEqual(
            self.modes(db.list_card_draft_stats(mode='reality')),
            {'1v1:reality', '1v1:reality+fancy'},
        )
        self.assertEqual(
            self.modes(db.list_card_draft_stats(mode='fancy')),
            {'1v1:fancy', '1v1:reality+fancy'},
        )
        self.assertEqual(self.modes(db.list_card_draft_stats(mode='ordered')), {'1v1:ordered'})

    def test_engine_mode_filter_includes_all_variants_and_legacy_data(self):
        self.assertEqual(
            self.modes(db.list_card_draft_stats(mode='1v1')),
            {
                '1v1', '1v1:ranked', '1v1:original', '1v1:reality',
                '1v1:fancy', '1v1:ordered', '1v1:reality+fancy',
            },
        )
        merged = db.list_card_draft_stats(mode='reality', merge_modes=True)
        self.assertEqual(len(merged['items']), 1)
        self.assertEqual(merged['items'][0]['shown_count'], 110)
        self.assertEqual(merged['items'][0]['picked_count'], 33)

    def test_merged_totals_follow_page_scope_and_net_wins(self):
        self.assertTrue(db.record_card_draft_win_result('1v1:reality', [['win-only']], [0]))
        with db.get_db_connection() as conn:
            conn.execute(
                'UPDATE card_draft_win_stats SET win_games = -1 WHERE mode = ? AND card_id = ?',
                ('1v1:reality+fancy', 'alpha'),
            )
            conn.commit()

        filters = dict(mode='reality', merge_modes=True, card_ids=['alpha', 'win-only'], limit=1)
        draft = db.list_card_draft_stats(**filters)
        winners = db.list_card_draft_stats(**filters, winner_only=True)
        self.assertEqual((draft['total'], [row['card_id'] for row in draft['items']]), (1, ['alpha']))
        self.assertEqual((winners['total'], [row['card_id'] for row in winners['items']]), (1, ['win-only']))
        for winner_only in (False, True):
            result = db.list_card_draft_stats(**filters, winner_only=winner_only, offset=1)
            self.assertEqual((result['total'], result['items']), (1, []))

    def test_unmerged_stats_include_each_mode_once_across_rank_tiers(self):
        mode, other_mode = '1v1:reality', '1v1:reality+fancy'
        card_id, winner_only_id = 'rank-card', 'rank-winner-only'
        for recorded_mode, rank, shown, picked in (
            (mode, 1, 40, 10), (mode, 2, 60, 20), (mode, 5, 300, 90),
            (other_mode, 1, 9, 3),
        ):
            self.assertTrue(db.record_card_draft_counts(recorded_mode, {card_id: (shown, picked)}, rank_tier=rank))
        for recorded_mode, rank, card, copies in (
            (mode, 1, card_id, 2), (mode, 3, card_id, 1), (mode, 5, card_id, 4),
            (other_mode, 1, card_id, 1), (mode, 4, winner_only_id, 2),
        ):
            self.assertTrue(db.record_card_draft_win_result(
                recorded_mode, [[card] * copies], [0], player_rank_tiers=[rank],
            ))

        filters = dict(mode='reality', card_ids=[card_id, winner_only_id])
        for scope in ('total', 'week'):
            with self.subTest(scope=scope):
                draft = db.list_card_draft_stats(**filters, scope=scope, rank_min=1, rank_max=4)
                self.assertEqual(draft['total'], 2)
                by_mode = {row['mode']: row for row in draft['items']}
                self.assertEqual(set(by_mode), {mode, other_mode})
                row = by_mode[mode]
                self.assertEqual((row['shown_count'], row['picked_count'], row['win_games']), (100, 30, 3))
                self.assertEqual((row['picked_games'], row['card_win_rate'], row['winner_pick_rate']), (2, 10.0, 25.0))
                winners = db.list_card_draft_stats(**filters, scope=scope, rank_min=1, rank_max=4, winner_only=True)
                self.assertEqual(winners['total'], 3)
                win_only = next(row for row in winners['items'] if row['card_id'] == winner_only_id)
                self.assertEqual((win_only['shown_count'], win_only['win_games']), (0, 2))

        all_ranks = db.list_card_draft_stats(**filters)
        self.assertEqual(all_ranks['total'], 2)
        row = next(row for row in all_ranks['items'] if row['mode'] == mode)
        self.assertEqual((row['shown_count'], row['picked_count'], row['win_games']), (400, 120, 7))

    def test_week_and_opening_event_filters_follow_same_rules(self):
        weekly = db.list_card_draft_stats(mode='reality', scope='week')
        self.assertEqual(self.modes(weekly), {'1v1:reality', '1v1:reality+fancy'})
        opening = db.list_opening_event_stats(mode='reality')
        self.assertEqual(self.modes(opening), {'1v1:reality', '1v1:reality+fancy'})
        opening_week = db.list_opening_event_stats(mode='fancy', scope='week')
        self.assertEqual(self.modes(opening_week), {'1v1:fancy', '1v1:reality+fancy'})
        opening_original = db.list_opening_event_stats(mode='original')
        self.assertEqual(self.modes(opening_original), {'1v1:original'})

    def test_mode_key_normalization_and_summary_mapping(self):
        self.assertEqual(db.card_draft_stats_mode_key('1v1:fancy+reality'), '1v1:reality+fancy')
        self.assertEqual(db.card_draft_stats_mode_key('1v1:unknown'), '')
        self.assertEqual(db._card_draft_stats_mode_from_summary({'match_mode': 'ranked_2v2'}, '2v2'), '2v2:ranked')
        self.assertEqual(
            db._card_draft_stats_mode_from_summary({'special_modes': ['fancy', 'reality']}, '1v1'),
            '1v1:reality+fancy',
        )
        self.assertEqual(db._card_draft_stats_mode_from_summary({}, '1v1'), '1v1')

    def test_app_room_mode_mapping(self):
        self.assertEqual(app.room_card_draft_stats_mode(SimpleNamespace(mode='1v1', match_mode='ranked_1v1')), '1v1:ranked')
        self.assertEqual(app.room_card_draft_stats_mode(SimpleNamespace(mode='1v1', match_mode='casual_1v1')), '1v1:original')
        self.assertEqual(
            app.room_card_draft_stats_mode(SimpleNamespace(
                mode='1v1', match_mode='casual_1v1', reality_mode=True, fancy_mode=True,
            )),
            '1v1:reality+fancy',
        )
        self.assertEqual(app.room_card_draft_stats_mode(SimpleNamespace(mode='2v2', match_mode='casual_2v2')), '2v2:original')

    def test_template_options_labels_and_script_version(self):
        template = (ROOT / 'templates/admin_stats.html').read_text(encoding='utf-8')
        for value, label in (
            ('ranked', '天梯'), ('original', '娱乐原版'), ('reality', '操纵现实'),
            ('fancy', '花样百出'), ('ordered', '乱中有序'),
        ):
            self.assertIn(f'<option value="{value}">', template)
            self.assertIn(label, template)
        self.assertIn('/static/js/admin.js?v={{ static_version|', template)
        script = (ROOT / 'static/js/admin.js').read_text(encoding='utf-8')
        self.assertIn('function draftStatsModeLabel', script)
        self.assertIn('draftStatsModeLabel(item.mode)', script)


if __name__ == '__main__':
    unittest.main()
