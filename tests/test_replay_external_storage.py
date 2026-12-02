import gc
import hashlib
import json
import os
import sqlite3
import struct
import tempfile
import unittest
import zlib
from collections import OrderedDict
from unittest.mock import patch

import db
from gtn.storage import replay_core, replay_timeline
from scripts import migrate_replay_blobs


class ReplayExternalStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        self.old_blob_dir = os.environ.get('GTN_REPLAY_BLOB_DIR')
        db.DB_PATH = os.path.join(self.temp_dir.name, 'gtn.sqlite3')
        os.environ['GTN_REPLAY_BLOB_DIR'] = os.path.join(self.temp_dir.name, 'replay-blobs')
        replay_core._TIMELINE_CACHE.clear()
        db.init_db()

    def tearDown(self):
        replay_core._TIMELINE_CACHE.clear()
        db.DB_PATH = self.old_db_path
        if self.old_blob_dir is None:
            os.environ.pop('GTN_REPLAY_BLOB_DIR', None)
        else:
            os.environ['GTN_REPLAY_BLOB_DIR'] = self.old_blob_dir
        gc.collect()
        self.temp_dir.cleanup()

    def _summary(self, ended_at='2026-07-31T00:00:00Z'):
        return {
            'mode': '1v1',
            'players': ['ReplayOne', 'ReplayTwo'],
            'winner_name': 'ReplayOne',
            'winner_index': 0,
            'rounds': 2,
            'duration_seconds': 30,
            'ended_at': ended_at,
            'replay': {
                'keyframes': [{
                    'seq': 0,
                    'round': 1,
                    'state': {'round_num': 1, 'players': ['ReplayOne', 'ReplayTwo']},
                }],
                'actions': [{
                    'seq': 1,
                    'round': 2,
                    'type': 'game_over',
                    'state': {'round_num': 2, 'game_over': True},
                }],
            },
        }

    def test_new_replay_uses_external_blob_and_remains_readable(self):
        replay_id = replay_core.save_replay_snapshot(1, self._summary())
        with db.get_db_connection() as conn:
            row = conn.execute(
                '''
                SELECT replay_blob, replay_blob_path, replay_size
                FROM match_replays WHERE id = ?
                ''',
                (replay_id,),
            ).fetchone()

        self.assertEqual(bytes(row['replay_blob']), b'')
        self.assertTrue(row['replay_blob_path'])
        self.assertEqual(len(replay_core.load_replay_blob(row)), row['replay_size'])

        package = replay_core.build_replay_download_package(replay_id)
        self.assertTrue(package['payload'].startswith(replay_core.REPLAY_DOWNLOAD_MAGIC))
        timeline = replay_core.replay_timeline(replay_id)
        self.assertGreaterEqual(timeline['total_frames'], 1)

    def test_personal_replay_cache_keeps_old_candidates_and_current_ownership(self):
        user_id = 42
        match_id = db.save_match_summary({'player_ids': [user_id]})
        replay_id = replay_core.save_replay_snapshot(match_id, self._summary(db.utc_now()))
        quoted_match_id = db.save_match_summary({'player_ids': [str(user_id)]})
        replay_core.save_replay_snapshot(quoted_match_id, self._summary(db.utc_now()))

        with (
            patch.object(replay_core, '_USER_MATCH_IDS_CACHE', OrderedDict()),
            patch.object(replay_core, 'get_db_connection', wraps=db.get_db_connection) as connect,
        ):
            first = replay_core.list_replays(player_user_id=user_id)
            self.assertEqual([item['id'] for item in first['items']], [replay_id])
            self.assertEqual(connect.call_count, 2)
            self.assertEqual(replay_core.list_replays(player_user_id=user_id), first)
            self.assertEqual(connect.call_count, 3)

            self.assertEqual(replay_core.list_replays(player_user_id=43)['items'], [])
            self.assertEqual(connect.call_count, 4)
            self.assertEqual(replay_core.list_replays(player_user_id=43)['items'], [])
            self.assertEqual(connect.call_count, 4)

            with db.get_db_connection() as conn:
                conn.execute("UPDATE matches SET player_ids_json = '[43]' WHERE id = ?", (match_id,))
                conn.commit()
            self.assertEqual(replay_core.list_replays(player_user_id=user_id), first)
            self.assertEqual(replay_core.replay_ids_visible_to_user([replay_id], user_id, 'ReplayOne'), set())
            _, candidates = replay_core._USER_MATCH_IDS_CACHE[user_id]
            replay_core._USER_MATCH_IDS_CACHE[user_id] = (0, candidates)
            self.assertEqual(replay_core.list_replays(player_user_id=user_id)['items'], [])

    def test_paging_rebuilds_legacy_and_delta_frames_with_the_same_opening(self):
        opening = {
            'round_num': 1, 'player_names': ['ReplayOne', 'ReplayTwo'],
            'perspectives': [{'you': {'hand': [{'def_id': 'Basic', 'instance_id': 1}]}}],
            'board': {'tokens': [1, 2], 'expired': True},
        }
        summary = self._summary()
        summary['replay'] = {
            'keyframes': [
                {'t': 5, 'phase': 'action', 'label': 'game_start', 'state': opening},
                {'t': 30, 'phase': 'action', 'state': {'compact': True, 'round_num': 3}},
            ],
            'actions': [
                {'t': 0, 'type': 'select_opening_event', 'actor': 0, 'payload': {'event_id': 7}},
                {'t': 5, 'type': 'game_start', 'phase': 'action', 'state': {**opening, 'round_num': 2}},
                {'t': 20, 'type': 'end_turn', 'phase': 'action', 'state': {
                    'delta': True, 'patch': {'$dict': {'board': {'$dict': {
                        'tokens': {'$list': {'start': 1, 'items': [3]}},
                    }, '$remove': ['expired']}}},
                }},
                {'t': 40, 'type': 'game_over', 'phase': 'game_over'},
            ],
        }
        replay_id = replay_core.save_replay_snapshot(1, summary)
        whole = replay_core.replay_timeline(replay_id)['timeline']
        replay_core._TIMELINE_CACHE.clear()

        self.assertEqual([frame['t'] for frame in whole], [0, 5, 20, 30, 40])
        self.assertEqual(whole[0]['state']['round_num'], 1)
        self.assertEqual(whole[0]['setup_summary']['players'][0]['event_id'], 7)
        self.assertEqual(whole[0]['setup_summary']['players'][0]['hand'][0]['def_id'], 'Basic')
        self.assertEqual(whole[-1]['state']['board'], {'tokens': [1, 3]})
        self.assertEqual(whole[-1]['state']['round_num'], 3)
        for offset in (3, 0, 2, 4, 5):
            with self.subTest(offset=offset):
                page = replay_core.replay_timeline(replay_id, offset=offset, limit=2)
                self.assertEqual(page['timeline'], whole[offset:offset + 2])
                self.assertEqual(page['total_frames'], len(whole))
                self.assertEqual(page['has_more'], offset + 2 < len(whole))

    def test_warm_pages_skip_verified_frames_and_reset_when_the_blob_changes(self):
        summary = self._summary()
        actions = [
            {
                't': turn, 'type': 'end_turn', 'phase': 'action',
                'state': {'round_num': turn} if turn % 5 == 1 else {
                    'delta': True, 'patch': {'$dict': {'round_num': {'$set': turn}}},
                },
            }
            for turn in range(1, 21)
        ]
        summary['replay'] = {
            'keyframes': [{
                't': 0, 'label': 'game_start', 'phase': 'action', 'state': {'round_num': 0},
            }],
            'actions': actions,
        }
        replay_id = replay_core.save_replay_snapshot(1, summary)
        whole = replay_core.replay_timeline(replay_id)['timeline']
        replay_core._TIMELINE_CACHE.clear()

        with patch.object(replay_timeline, 'merge_frame_state', wraps=replay_timeline.merge_frame_state) as merge:
            first_page = replay_core.replay_timeline(replay_id, offset=0, limit=18)
            merge.reset_mock()
            next_page = replay_core.replay_timeline(replay_id, offset=18, limit=2)
            self.assertEqual(merge.call_count, 3)
        self.assertEqual(first_page['timeline'] + next_page['timeline'], whole[:20])
        replay_core._TIMELINE_CACHE.clear()

        with patch.object(replay_timeline, 'merge_frame_state', wraps=replay_timeline.merge_frame_state) as merge:
            first = replay_core.replay_timeline(replay_id, offset=18, limit=2)
            first_merges = merge.call_count
            merge.reset_mock()
            repeated = replay_core.replay_timeline(replay_id, offset=18, limit=2)
            repeated_merges = merge.call_count

        self.assertEqual(first, repeated)
        self.assertEqual(first['timeline'], whole[18:20])
        self.assertEqual(repeated_merges, 3)
        self.assertGreater(first_merges, repeated_merges + 10)
        with patch.object(replay_timeline, 'merge_frame_state', wraps=replay_timeline.merge_frame_state) as merge:
            earlier = replay_core.replay_timeline(replay_id, offset=3, limit=2)
            self.assertEqual(merge.call_count, 3)
        self.assertEqual(earlier['timeline'], whole[3:5])

        # A different saved generation must still read the earlier deltas.
        summary['replay']['keyframes'][0]['state']['round_num'] = 99
        actions[1]['state']['patch']['$remove'] = 7
        replacement = replay_core.save_replay_snapshot(2, summary)
        with db.get_db_connection() as conn:
            conn.execute(
                '''
                UPDATE match_replays
                SET (replay_sha256, replay_size, replay_blob, replay_blob_path) =
                    (SELECT replay_sha256, replay_size, replay_blob, replay_blob_path
                     FROM match_replays WHERE id = ?)
                WHERE id = ?
                ''',
                (replacement, replay_id),
            )
        opening = replay_core.replay_timeline(replay_id, offset=0, limit=1)
        self.assertEqual(opening['timeline'][0]['state']['round_num'], 99)
        with self.assertRaises(TypeError):
            replay_core.replay_timeline(replay_id, offset=18, limit=2)

    def test_phelren_replay_keeps_its_prefix_in_lists_timeline_and_download(self):
        summary = self._summary()
        summary['replay_prefix'] = 'P'
        replay_id = replay_core.save_replay_snapshot(7, summary)

        item = replay_core.get_replay(replay_id)
        self.assertEqual(item['replay_prefix'], 'P')
        self.assertEqual(item['replay_ref'], f'P-{replay_id}')

        timeline = replay_core.replay_timeline(replay_id)
        self.assertEqual(timeline['replay']['replay_prefix'], 'P')
        self.assertEqual(timeline['replay']['replay_ref'], f'P-{replay_id}')

        package = replay_core.build_replay_download_package(replay_id)
        self.assertEqual(package['filename'], f'GTN-P-{replay_id}.gtnreplay')
        header_start = len(replay_core.REPLAY_DOWNLOAD_MAGIC)
        header_size = struct.unpack(
            '>I',
            package['payload'][header_start:header_start + 4],
        )[0]
        header = json.loads(
            package['payload'][header_start + 4:header_start + 4 + header_size].decode('utf-8')
        )
        self.assertEqual(header['replay_prefix'], 'P')
        self.assertEqual(header['replay_ref'], f'P-{replay_id}')

    def test_regular_and_phelren_replays_share_one_non_repeating_sequence(self):
        regular_id = replay_core.save_replay_snapshot(10, self._summary())
        phelren_summary = self._summary()
        phelren_summary['replay_prefix'] = 'P'
        phelren_id = replay_core.save_replay_snapshot(11, phelren_summary)
        next_regular_id = replay_core.save_replay_snapshot(12, self._summary())

        self.assertGreater(regular_id, 0)
        self.assertEqual(phelren_id, regular_id + 1)
        self.assertEqual(next_regular_id, phelren_id + 1)

        with db.get_db_connection() as conn:
            conn.execute('DELETE FROM match_replays WHERE id = ?', (phelren_id,))
            conn.commit()

        later_phelren_summary = self._summary()
        later_phelren_summary['replay_prefix'] = 'P'
        later_phelren_id = replay_core.save_replay_snapshot(13, later_phelren_summary)
        self.assertEqual(later_phelren_id, next_regular_id + 1)

    def test_replay_reference_prefix_must_match_stored_prefix(self):
        regular_id = replay_core.save_replay_snapshot(20, self._summary())
        phelren_summary = self._summary()
        phelren_summary['replay_prefix'] = 'P'
        phelren_id = replay_core.save_replay_snapshot(21, phelren_summary)

        self.assertEqual(replay_core.get_replay(f'R-{regular_id}')['id'], regular_id)
        self.assertEqual(replay_core.get_replay(f'P-{phelren_id}')['id'], phelren_id)
        self.assertIsNone(replay_core.get_replay(f'P-{regular_id}'))
        self.assertIsNone(replay_core.get_replay(f'R-{phelren_id}'))

    def test_timeline_preflight_skips_blob_and_keeps_independent_reads(self):
        replay_id = replay_core.save_replay_snapshot(22, self._summary())
        opened = []
        statements = []

        def connect():
            conn = db.get_db_connection()
            opened.append(conn)
            conn.set_trace_callback(statements.append)
            return conn

        with patch.object(replay_core, 'get_db_connection', side_effect=connect):
            with replay_core.open_replay_timeline(replay_id, f'P-{replay_id}') as reader:
                self.assertIsNone(reader)
            selects = [sql for sql in statements if sql.startswith('SELECT')]
            self.assertEqual(selects, [f'SELECT replay_prefix FROM match_replays WHERE id = {replay_id}'])
            statements.clear()
            opened.clear()

            with replay_core.open_replay_timeline(replay_id, f'R-{replay_id}') as reader:
                self.assertIsNotNone(reader)
                with db.get_db_connection() as writer:
                    writer.execute('UPDATE match_replays SET duration_ms = ? WHERE id = ?', (45000, replay_id))
                timeline = reader(offset=0, limit=1)

        self.assertEqual(len(opened), 1)
        self.assertEqual(sum(sql.startswith('SELECT') for sql in statements), 2)
        self.assertFalse(any(sql.startswith('BEGIN') for sql in statements))
        self.assertEqual(timeline['replay']['duration_ms'], 45000)

    def test_cached_inline_timeline_omits_blob_only_for_the_current_generation(self):
        def payload(generation):
            replay = self._summary()['replay']
            replay['meta'] = {'generation': generation}
            return zlib.compress(json.dumps(replay).encode())

        original = payload(1)
        replacement = payload(9)
        with db.get_db_connection() as writer:
            replay_id = writer.execute(
                '''INSERT INTO match_replays (match_id, created_at, replay_version,
                    replay_sha256, replay_size, replay_blob) VALUES (?, ?, ?, ?, ?, ?)''',
                (42, db.utc_now(), 2, hashlib.sha256(original).hexdigest(), len(original), original),
            ).lastrowid

        selected_blobs = []
        evict = False

        def row_factory(cursor, values):
            row = sqlite3.Row(cursor, values)
            if 'replay_blob' in row.keys():
                selected_blobs.append(row['replay_blob'])
                if evict:
                    replay_core._TIMELINE_CACHE.clear()
            return row

        def connect():
            conn = db.get_db_connection()
            conn.row_factory = row_factory
            return conn

        with patch.object(replay_core, 'get_db_connection', side_effect=connect):
            partial = replay_core.replay_timeline(replay_id, offset=0, limit=2)
            whole = replay_core.replay_timeline(replay_id)
            self.assertEqual(partial['timeline'], whole['timeline'][:2])
            self.assertEqual(whole['replay']['meta']['generation'], 1)

            with replay_core.open_replay_timeline(replay_id, f'R-{replay_id}') as read:
                with db.get_db_connection() as writer:
                    writer.execute(
                        'UPDATE match_replays SET replay_sha256 = ?, replay_size = ?, replay_blob = ? WHERE id = ?',
                        (hashlib.sha256(replacement).hexdigest(), len(replacement), replacement, replay_id),
                    )
                fresh = read(offset=0, limit=1)
            self.assertEqual(fresh['replay']['meta']['generation'], 9)

            evict = True
            self.assertEqual(replay_core.replay_timeline(replay_id, offset=0, limit=1), fresh)

        self.assertEqual(selected_blobs, [original, None, replacement, None])

    def test_cleanup_removes_external_blob_file(self):
        replay_id = replay_core.save_replay_snapshot(
            1,
            self._summary(ended_at='2020-01-01T00:00:00Z'),
        )
        with db.get_db_connection() as conn:
            row = conn.execute(
                'SELECT replay_blob_path FROM match_replays WHERE id = ?',
                (replay_id,),
            ).fetchone()
        blob_path = replay_core._replay_blob_full_path(row['replay_blob_path'])
        self.assertTrue(os.path.isfile(blob_path))

        result = replay_core.cleanup_old_replays(retention_days=1)

        self.assertEqual(result['deleted_replays'], 1)
        self.assertEqual(result['deleted_external_files'], 1)
        self.assertFalse(os.path.exists(blob_path))

    def test_legacy_sqlite_blob_still_loads(self):
        payload = b'legacy-replay'
        row = {
            'replay_blob': payload,
            'replay_blob_path': None,
            'replay_size': len(payload),
        }
        self.assertEqual(replay_core.load_replay_blob(row), payload)

    def test_migration_externalizes_legacy_sqlite_blob(self):
        payload = b'legacy-compressed-replay'
        with db.get_db_connection() as conn:
            replay_id = conn.execute(
                '''
                INSERT INTO match_replays (
                    match_id, created_at, replay_version, replay_sha256,
                    replay_size, replay_blob
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ''',
                (1, '2026-07-31T00:00:00Z', 2, 'legacy-sha', len(payload), payload),
            ).lastrowid
            conn.commit()

        result = migrate_replay_blobs.migrate(batch_size=1)

        self.assertEqual(result['migrated'], 1)
        with db.get_db_connection() as conn:
            row = conn.execute(
                '''
                SELECT replay_blob, replay_blob_path, replay_size
                FROM match_replays WHERE id = ?
                ''',
                (replay_id,),
            ).fetchone()
        self.assertEqual(bytes(row['replay_blob']), b'')
        self.assertTrue(row['replay_blob_path'])
        self.assertEqual(replay_core.load_replay_blob(row), payload)


if __name__ == '__main__':
    unittest.main()
