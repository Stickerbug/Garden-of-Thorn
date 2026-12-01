"""Regression tests for the match↔player lookup index (social panel slowness).

Background: ``list_friends`` used to scan the ``matches`` table once per friend
(falling back to a ``player_names_json LIKE '%name%'`` full scan), which blocked
the single-process eventlet server for seconds.  ``_recent_matches_for_user``
now resolves through ``match_participants(user_id, match_id DESC)``.
"""

import gc
import json
import os
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import db
from gtn.application.match_outcome import MatchOutcome, collect_match_participants, resolve_match_outcome
from gtn.application.match_mode import room_match_key, room_match_payload
from gtn.application.match_summary import MatchSummaryPorts, add_match_summary_stats, build_match_record


class MatchOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.profiles = {
            'a': {'nickname': 'Alpha', 'user_id': 17},
            'b': {},
            'c': {'nickname': 'Gamma', 'user_id': '0042'},
            'd': {'nickname': 'Zero', 'user_id': 0},
        }

    def test_profiles_and_indexed_users_keep_seat_order(self):
        reads = []

        def lookup(sid):
            reads.append(sid)
            return self.profiles[sid]

        participants = collect_match_participants(['d', 'a', 'b', 'c'], profile_for_sid=lookup)
        self.assertEqual(reads, ['d', 'a', 'b', 'c'])
        self.assertEqual(participants.names, ['Zero', 'Alpha', '?', 'Gamma'])
        self.assertEqual(participants.user_ids, [0, 17, None, '0042'])
        self.assertEqual(participants.registered_user_ids, [17, '0042'])
        self.assertIs(participants.profiles[0], self.profiles['d'])

    def test_result_keeps_legacy_team_precedence_and_winner_shapes(self):
        participants = collect_match_participants(self.profiles, profile_for_sid=self.profiles.__getitem__)
        cases = (
            (SimpleNamespace(winner=2), MatchOutcome('Gamma', 2, [2], ['0042'], 'win')),
            (SimpleNamespace(winner=1), MatchOutcome('?', 1, [1], [], 'win')),
            (SimpleNamespace(winner=-1), MatchOutcome('draw', None, [], [], 'draw')),
            (SimpleNamespace(winner=None), MatchOutcome('draw', None, [], [], 'draw')),
            (SimpleNamespace(winner='2'), MatchOutcome('2', None, [], [], 'win')),
            (SimpleNamespace(winner=8), MatchOutcome('8', None, [], [], 'win')),
            (
                SimpleNamespace(winner=2, winning_team='0', teams=[[3, 0, 8, -1, 3], [2, 1]]),
                MatchOutcome('Zero / Alpha / Zero', 0, [3, 0, 3], [0, 17, 0], 'win'),
            ),
            (
                SimpleNamespace(winner=2, winning_team=4, teams=[]),
                MatchOutcome('team 5', 4, [], [], 'win'),
            ),
        )
        for engine, expected in cases:
            with self.subTest(engine=engine):
                self.assertEqual(resolve_match_outcome(engine, participants), expected)

        with self.assertRaises(ValueError):
            resolve_match_outcome(SimpleNamespace(winner=2, winning_team='invalid'), participants)


class MatchRecordTests(unittest.TestCase):
    def setUp(self):
        self.room = SimpleNamespace(
            room_id=6, mode='1v1', player_sids=['a', 'b'],
            created_at=150.9, started_at=165.8, reality_mode=True,
            match_mod_profile={
                'mod_source': 'community',
                'community_mod_hash': 'community-hash',
                'mods_hash': 'mod-hash',
                'community_mods': ({'name': 'Fixture'},),
            },
        )
        self.engine = SimpleNamespace(winner=0, round_num=3, phase='game_over', teams=[[0], [1]])
        self.participants = collect_match_participants(
            self.room.player_sids,
            profile_for_sid=lambda sid: {
                'nickname': sid, 'loadout_hash': 'old-loadout', 'user_id': 17 if sid == 'a' else None,
            },
        )
        self.outcome = resolve_match_outcome(self.engine, self.participants)
        self.history = []
        self.ports = MatchSummaryPorts(
            wall_time=lambda: 222.1, iso_now=lambda: '1970-01-01T00:03:42Z',
            ranking_eligibility=lambda *_: (False, 'casual_match'),
            stats_eligibility=lambda *_: True,
            match_payload=room_match_payload,
            match_key=room_match_key,
            player_card_skin=lambda sid, room: f'skin-{sid}',
            valid_actions_by_side=lambda room: [2, 4],
            capture_summary=lambda room: {},
            player_rank_tiers=lambda room: [6, 0],
            achievement_flags=lambda *_: {'17': []},
        )

    def test_history_is_published_before_detailed_room_reads(self):
        def append_history(entry):
            self.history.append(entry)
            self.room.fancy_mode = True

        record = build_match_record(
            self.room, self.engine, self.participants, self.outcome, 'finished',
            append_history=append_history, ports=self.ports,
        )
        self.assertIs(record.history_entry, self.history[0])
        self.assertEqual(record.history_entry['result'], 'finished')
        self.assertEqual(record.history_entry['special_modes'], ['reality'])
        self.assertEqual(record.history_entry['created_at'], '1970-01-01T00:02:30Z')
        self.assertEqual(record.summary['result'], 'win')
        self.assertEqual(record.summary['special_modes'], ['reality', 'fancy'])
        self.assertEqual(record.summary['started_at'], '1970-01-01T00:02:45Z')
        self.assertEqual(record.summary['duration_seconds'], 56)
        self.assertEqual(record.summary['mod_hash'], 'community-hash')
        self.assertEqual(record.summary['community_mods'], [{'name': 'Fixture'}])
        self.assertEqual(record.summary['player_card_skins'], ['skin-a', 'skin-b'])
        self.assertIs(record.player_draft_cards, record.summary['draft_card_ids_by_player'])

    def test_detailed_read_failure_leaves_the_published_history(self):
        def failing_skin(sid, room):
            raise RuntimeError('skin unavailable')

        with self.assertRaisesRegex(RuntimeError, 'skin unavailable'):
            build_match_record(
                self.room, self.engine, self.participants, self.outcome, 'disconnect',
                append_history=self.history.append, ports=replace(self.ports, player_card_skin=failing_skin),
            )
        self.assertEqual(len(self.history), 1)
        self.assertEqual(self.history[0]['result'], 'disconnect')
        self.assertNotIn('match_id', self.history[0])


class MatchSummaryStatsTests(unittest.TestCase):
    def test_seat_totals_and_shared_user_metrics_keep_legacy_draft_shapes(self):
        def card_plays(seat):
            if seat == 1:
                raise ValueError('no engine metric')
            return ('4', None, 3, -1, 0)[seat]

        raw_draft_picks = {0: ['A'], '0': ['ignored'], '1': ('B',), 2: {'C'}, 3: 'invalid'}
        engine = SimpleNamespace(
            achievement_total_card_plays=card_plays,
            players=[
                SimpleNamespace(achievement_dodge_damage_prevented=2, achievement_total_damage_output=5),
                SimpleNamespace(
                    achievement_total_card_plays='6',
                    achievement_dodge_damage_prevented=-2,
                    achievement_total_damage_output='7',
                ),
                SimpleNamespace(),
            ],
            draft_picks=raw_draft_picks,
            opening_event_picks=[5, None, '11'],
        )
        summary = {'mode': '2v2'}
        draft = add_match_summary_stats(summary, engine, 5, [17, '17', None, 0])

        expected = {
            'mode': '2v2',
            'cards_played_by_player': [4, 6, 3, 0, 0],
            'dodge_damage_prevented_by_player': [2, 0, 0, 0, 0],
            'damage_output_by_player': [5, 7, 0, 0, 0],
            'achievement_metric_deltas_by_user': {
                '17': {'cards_played_total': 10, 'dodge_damage_prevented_total': 2, 'damage_output_total': 12},
            },
            'draft_card_ids_by_player': [['A'], ['B'], ['C'], [], []],
            'opening_event_ids_by_player': ['5', '', '11'],
        }
        self.assertEqual(summary, expected)
        self.assertEqual(list(summary), list(expected))
        self.assertIs(draft, summary['draft_card_ids_by_player'])
        self.assertIsNot(draft[0], raw_draft_picks[0])

    def test_legacy_sequential_draft_preserves_missing_seats_and_truncates_opening_events(self):
        engine = SimpleNamespace(
            players=[SimpleNamespace(achievement_total_card_plays=2)],
            draft_picks=(('A', 'B'),),
            opening_event_picks=[9, None, 'extra'],
        )
        summary = {}
        self.assertEqual(add_match_summary_stats(summary, engine, 2, [0]), [['A', 'B'], []])
        self.assertEqual(summary['opening_event_ids_by_player'], ['9', ''])
        self.assertEqual(summary['achievement_metric_deltas_by_user'], {'0': {'cards_played_total': 2}})


class MatchParticipantsIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, 'match-participants.sqlite3')
        db.init_db()
        self.alice, error = db.create_user('IndexAlice', 'Aa1!aaaa')
        self.assertIsNone(error)
        self.bob, error = db.create_user('IndexBob', 'Aa1!aaaa')
        self.assertIsNone(error)

    def tearDown(self):
        db.DB_PATH = self.old_db_path
        gc.collect()
        self.temp_dir.cleanup()

    def save_match(self, player_ids, names, winner='IndexAlice'):
        return db.save_match_summary({
            'mode': '1v1',
            'started_at': '2026-09-11T00:00:00Z',
            'ended_at': '2026-09-11T00:05:00Z',
            'duration_seconds': 300,
            'players': names,
            'player_ids': player_ids,
            'winner_name': winner,
            'winner_index': 0,
            'rounds': 5,
            'mod_source': 'official',
            'mod_hash': 'hash',
            'result': 'win',
            'valid_for_ranking': False,
        })

    def _assert_rebuild_keeps_its_initial_history(self, rebuild, field, per_match):
        self.assertEqual(rebuild()['matches'], 0)
        ids = [self.alice['id'], self.bob['id']]
        names = [self.alice['username'], self.bob['username']]
        original_history = [self.save_match(ids, names) for _ in range(2)]
        resolve_player_ids = db._match_player_ids_for_stats
        seen = []
        appended = []

        def append_during_scan(conn, row, user_ids, username_keys):
            if not seen:
                appended.append(self.save_match(ids, names))
            seen.append(row['id'])
            return resolve_player_ids(conn, row, user_ids, username_keys)

        with db.get_db_connection() as conn:
            self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
        with patch.object(db, '_match_player_ids_for_stats', side_effect=append_during_scan):
            first = rebuild()
        self.assertEqual(seen, original_history)
        self.assertEqual(first['matches'], 2)
        self.assertEqual(first['counted_matches'], 2)
        self.assertEqual(len(appended), 1)
        with db.get_db_connection() as conn:
            rows = conn.execute('SELECT * FROM users ORDER BY id').fetchall()
            self.assertEqual([row[field] for row in rows], [2 * per_match] * 2)

        second = rebuild()
        self.assertEqual(second['matches'], 3)
        self.assertEqual(second['counted_matches'], 3)
        with db.get_db_connection() as conn:
            rows = conn.execute('SELECT * FROM users ORDER BY id').fetchall()
            self.assertEqual([row[field] for row in rows], [3 * per_match] * 2)

    def test_account_stats_rebuild_excludes_wal_append_until_next_scan(self):
        self._assert_rebuild_keeps_its_initial_history(db.rebuild_user_stats_from_matches, 'games_played', 1)

    def test_play_time_rebuild_excludes_wal_append_until_next_scan(self):
        self._assert_rebuild_keeps_its_initial_history(db.rebuild_user_play_seconds_from_matches, 'play_seconds', 300)

    def test_save_match_summary_indexes_every_participant(self):
        match_id = self.save_match(
            [self.alice['id'], self.bob['id']],
            [self.alice['username'], self.bob['username']],
        )

        with db.get_db_connection() as conn:
            rows = conn.execute(
                'SELECT match_id, user_id FROM match_participants ORDER BY user_id'
            ).fetchall()
            self.assertEqual(
                [(int(row['match_id']), int(row['user_id'])) for row in rows],
                [
                    (match_id, int(self.alice['id'])),
                    (match_id, int(self.bob['id'])),
                ],
            )
            recent = db._recent_matches_for_user(
                conn, self.alice['id'], self.alice['username'], 5,
            )
            self.assertEqual([int(row['id']) for row in recent], [match_id])

    def test_write_preserves_raw_player_slots_and_indexes_only_positive_ids(self):
        positive_id = self.alice['id']
        player_ids = [None, str(positive_id), positive_id, 0, -3, 'bad', 9000]
        players = ['训练访客', self.alice['username'], self.bob['username']]
        match_id = self.save_match(player_ids, players)

        with db.get_db_connection() as conn:
            match = conn.execute('SELECT * FROM matches WHERE id = ?', (match_id,)).fetchone()
            self.assertEqual(match['player_names_json'], json.dumps(players, ensure_ascii=False))
            self.assertEqual(match['player_ids_json'], json.dumps(player_ids, ensure_ascii=False))
            self.assertEqual(json.loads(match['summary_json'])['player_ids'], player_ids)
            indexed = conn.execute(
                'SELECT user_id FROM match_participants WHERE match_id = ? ORDER BY user_id', (match_id,),
            ).fetchall()
            self.assertEqual([row['user_id'] for row in indexed], [positive_id, 9000])

    def test_index_failure_rolls_back_match_and_earlier_participant(self):
        with db.get_db_connection() as conn:
            conn.execute('''
                CREATE TRIGGER fail_index_write BEFORE INSERT ON match_participants
                WHEN NEW.user_id = 9000
                BEGIN
                    SELECT RAISE(ABORT, 'test index failure');
                END
            ''')
            conn.commit()

        with self.assertRaisesRegex(sqlite3.IntegrityError, 'test index failure'):
            self.save_match([self.alice['id'], 9000], [self.alice['username'], 'FixtureUser'])

        with db.get_db_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM matches').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM match_participants').fetchone()[0], 0)

    def test_recent_matches_are_not_limited_to_the_newest_forty_rows(self):
        # 旧实现只扫最近 40 场，对局被挤出去就查不到，还会退化成整表 LIKE。
        old_match_id = self.save_match(
            [self.alice['id'], self.bob['id']],
            [self.alice['username'], self.bob['username']],
        )
        other_names = [f'Filler{i}' for i in range(60)]
        other_ids = [9000 + i for i in range(60)]
        for index in range(60):
            self.save_match(
                [other_ids[index], other_ids[(index + 1) % 60]],
                [other_names[index], other_names[(index + 1) % 60]],
                winner=other_names[index],
            )

        with db.get_db_connection() as conn:
            recent = db._recent_matches_for_user(
                conn, self.alice['id'], self.alice['username'], 5,
            )
            self.assertEqual([int(row['id']) for row in recent], [old_match_id])

    def test_legacy_matches_are_backfilled_into_the_index(self):
        with db.get_db_connection() as conn:
            cursor = conn.execute(
                '''
                INSERT INTO matches (
                    mode, started_at, ended_at, duration_seconds,
                    player_names_json, player_ids_json, winner_name,
                    winner_index, rounds, mod_source, mod_hash, result, summary_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    '1v1', '2026-09-10T00:00:00Z', '2026-09-10T00:05:00Z', 300,
                    json.dumps(['IndexAlice', 'IndexBob'], ensure_ascii=False),
                    json.dumps([self.alice['id'], self.bob['id']], ensure_ascii=False),
                    'IndexAlice', 0, 5, 'official', 'hash', 'win', '{}',
                ),
            )
            legacy_match_id = int(cursor.lastrowid)
            conn.commit()
            self.assertEqual(
                conn.execute('SELECT COUNT(*) AS n FROM match_participants').fetchone()['n'],
                0,
            )

            created = db._backfill_match_participants_conn(conn)
            self.assertEqual(created, 2)

            recent = db._recent_matches_for_user(conn, self.bob['id'], self.bob['username'], 5)
            self.assertEqual([int(row['id']) for row in recent], [legacy_match_id])

            # 幂等：第二次回填不应该重复插入或报错。
            self.assertEqual(db._backfill_match_participants_conn(conn), 0)

    def test_name_only_legacy_matches_are_backfilled_by_username(self):
        with db.get_db_connection() as conn:
            cursor = conn.execute(
                '''
                INSERT INTO matches (
                    mode, started_at, ended_at, duration_seconds,
                    player_names_json, player_ids_json, winner_name,
                    winner_index, rounds, mod_source, mod_hash, result, summary_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    '1v1', '2026-08-01T00:00:00Z', '2026-08-01T00:05:00Z', 300,
                    json.dumps(['IndexAlice', 'IndexBob'], ensure_ascii=False),
                    '', 'IndexAlice', 0, 5, 'official', 'hash', 'win', '{}',
                ),
            )
            legacy_match_id = int(cursor.lastrowid)
            conn.commit()

            self.assertEqual(db._backfill_match_participants_conn(conn), 2)
            recent = db._recent_matches_for_user(conn, self.alice['id'], self.alice['username'], 5)
            self.assertEqual([int(row['id']) for row in recent], [legacy_match_id])

    def test_lookup_uses_the_participants_index(self):
        user_ids = [self.alice['id'], self.bob['id']]
        names = [self.alice['username'], self.bob['username']]
        older = self.save_match(user_ids, names)
        newer = self.save_match(user_ids, names)
        with db.get_db_connection() as conn:
            conn.execute('INSERT INTO match_participants(match_id, user_id) VALUES (?, ?)', (newer + 1, user_ids[0]))
            statements = []
            conn.set_trace_callback(statements.append)
            try:
                recent = db._recent_matches_for_user(conn, user_ids[0], names[0], limit=2)
            finally:
                conn.set_trace_callback(None)
            self.assertEqual([row['id'] for row in recent], [newer, older])
            self.assertEqual(len(statements), 1)
            plan = conn.execute('EXPLAIN QUERY PLAN ' + statements[0]).fetchall()
        details = ' '.join(str(row['detail']) for row in plan)
        self.assertIn('idx_match_participants_user', details)
        self.assertNotIn('TEMP B-TREE', details)


class MatchSummaryProjectionTests(unittest.TestCase):
    def setUp(self):
        self.row = {
            'id': 17, 'mode': '1v1', 'started_at': '2026-09-11T00:00:00Z',
            'ended_at': '2026-09-11T00:05:00Z', 'duration_seconds': 300,
            'player_names_json': json.dumps(['Index-Alice', 'IndexBob']),
            'player_ids_json': '[10,11]', 'winner_name': 'Index-Alice', 'winner_index': 0,
            'rounds': 5, 'mod_source': 'official', 'mod_hash': 'fixture',
            'result': 'finished', 'summary_json': '{"valid_for_ranking":false,"room_id":"R-1"}',
        }

    def test_legacy_row_without_ids_uses_normalized_username(self):
        del self.row['player_ids_json']
        conn = sqlite3.connect(':memory:')
        try:
            conn.row_factory = sqlite3.Row
            columns = ', '.join(f'? AS {column}' for column in self.row)
            row = conn.execute('SELECT ' + columns, tuple(self.row.values())).fetchone()
        finally:
            conn.close()
        result = db._row_to_match_summary(row, perspective_username=' index_ALICE ', perspective_user_id=10)
        self.assertEqual(list(result.items()), list({
            'id': 17, 'mode': '1v1', 'started_at': '2026-09-11T00:00:00Z',
            'ended_at': '2026-09-11T00:05:00Z', 'duration_seconds': 300,
            'players': ['Index-Alice', 'IndexBob'], 'player_ids': [],
            'winner_name': 'Index-Alice', 'winner_index': 0, 'rounds': 5,
            'mod_source': 'official', 'mod_hash': 'fixture', 'result': 'win',
            'result_raw': 'finished', 'valid_for_ranking': False,
            'ranking_invalid_reason': '', 'gr_result': None, 'room_id': 'R-1',
        }.items()))
        self.assertEqual(db._row_to_match_summary(row, 'IndexBob')['result'], 'loss')

    def test_winner_ids_precede_legacy_names_and_team_index(self):
        self.row.update(mode='2v2', player_ids_json='[10,11,12,13]', winner_index=1,
                        summary_json='{"winner_user_ids":[10,"11","invalid"]}')
        project = db._row_to_match_summary
        self.assertEqual(project(self.row, 'IndexBob', '10')['result'], 'win')
        self.assertEqual(project(self.row, 'Index-Alice', 12)['result'], 'loss')
        self.row['summary_json'] = '{}'
        self.assertEqual(project(self.row, 'Index-Alice', 12)['result'], 'win')
        self.assertEqual(project(self.row, 'Index-Alice', 10)['result'], 'loss')

    def test_draw_and_invalid_json_keep_the_original_defaults(self):
        self.row.update(winner_index=-1, player_names_json='{', summary_json='{')
        result = db._row_to_match_summary(self.row, perspective_user_id=11)
        self.assertEqual((result['result'], result['result_raw']), ('draw', 'finished'))
        self.assertEqual((result['players'], result['player_ids']), ([], [10, 11]))
        self.assertIs(result['valid_for_ranking'], True)
        self.assertEqual(db._row_to_match_summary(self.row)['result'], 'finished')
        self.assertIsNone(db._row_to_match_summary(None))


if __name__ == '__main__':
    unittest.main()
