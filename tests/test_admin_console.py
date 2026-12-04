import gc
import os
from datetime import datetime, timedelta, timezone
import shlex
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import app
from gtn.application import account_integrity
import db


class AdminCredentialConfigurationTests(unittest.TestCase):
    def test_console_uses_shared_admin_hash_when_its_own_hash_is_missing(self):
        with mock.patch.object(app.os, 'environ', {'ADMIN_PASSWORD_HASH': 'shared-hash'}):
            configured = app._configured_credential_hash(
                'ADMIN_CONSOLE_PASSWORD_HASH',
                fallback_name='ADMIN_PASSWORD_HASH',
            )

        self.assertEqual(configured, 'shared-hash')

    def test_console_specific_hash_takes_precedence(self):
        with mock.patch.object(app.os, 'environ', {
            'ADMIN_PASSWORD_HASH': 'shared-hash',
            'ADMIN_CONSOLE_PASSWORD_HASH': 'console-hash',
        }):
            configured = app._configured_credential_hash(
                'ADMIN_CONSOLE_PASSWORD_HASH',
                fallback_name='ADMIN_PASSWORD_HASH',
            )

        self.assertEqual(configured, 'console-hash')

    def test_missing_shared_and_console_hashes_still_fail_closed(self):
        with (
            mock.patch.object(app.os, 'environ', {}),
            mock.patch.object(app.secrets, 'token_urlsafe', return_value='disabled-secret'),
            mock.patch.object(app, 'generate_password_hash', return_value='disabled-hash') as hasher,
        ):
            configured = app._configured_credential_hash(
                'ADMIN_CONSOLE_PASSWORD_HASH',
                fallback_name='ADMIN_PASSWORD_HASH',
            )

        self.assertEqual(configured, 'disabled-hash')
        hasher.assert_called_once_with('disabled-secret')


class AdminSurfaceAuthenticationTests(unittest.TestCase):
    def setUp(self):
        app.app.config.update(TESTING=True)
        self.client = app.app.test_client()
        shared_hash = app.generate_password_hash('shared-admin-password')
        self.patchers = [
            mock.patch.object(app, 'ADMIN_PASSWORD_HASH', shared_hash),
            mock.patch.object(app, 'ADMIN_CONSOLE_PASSWORD_HASH', shared_hash),
            mock.patch.object(app, 'should_rate_limit_admin_login', return_value=False),
            mock.patch.object(app, 'record_admin_login_failure'),
            mock.patch.object(app, 'clear_admin_login_failures'),
            mock.patch.object(app, 'admin_event'),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()

    def test_shared_password_authenticates_both_surfaces_and_runs_commands(self):
        admin_login = self.client.post(
            '/api/admin/login',
            json={'password': 'shared-admin-password'},
        )
        self.assertEqual(admin_login.status_code, 200)
        admin_csrf = admin_login.get_json()['csrf_token']

        console_login = self.client.post(
            '/api/adminconsole/login',
            json={'password': 'shared-admin-password'},
        )
        self.assertEqual(console_login.status_code, 200)
        console_csrf = console_login.get_json()['csrf_token']

        self.assertTrue(self.client.get('/api/admin/me').get_json()['authenticated'])
        self.assertTrue(self.client.get('/api/adminconsole/me').get_json()['authenticated'])

        admin_command = self.client.post(
            '/api/admin/command',
            json={'line': 'help'},
            headers={'X-Admin-CSRF': admin_csrf},
        )
        self.assertEqual(admin_command.status_code, 200)
        self.assertTrue(admin_command.get_json()['success'])

        console_command = self.client.post(
            '/api/adminconsole/command',
            json={'line': 'help', 'request_id': 'shared-auth-test'},
            headers={'X-Admin-Console-CSRF': console_csrf},
        )
        self.assertEqual(console_command.status_code, 200)
        self.assertTrue(console_command.get_json()['success'])

    def test_status_views_keep_distinct_counts_and_require_admin_session(self):
        path = '/api/admin/status'
        self.assertEqual(self.client.get(path).status_code, 401)
        console_login = self.client.post('/api/adminconsole/login', json={'password': 'shared-admin-password'})
        self.assertEqual(console_login.status_code, 200)
        self.assertEqual(self.client.get(path).status_code, 401)
        admin_login = self.client.post('/api/admin/login', json={'password': 'shared-admin-password'})
        self.assertEqual(admin_login.status_code, 200)

        ghost_skin = {'skin_id': 'ghost', 'eye_shape': 'diamond', 'mouth_shape': 'cat'}
        lobby_players = {
            'release': {'status': 'lobby', 'user_id': 4, 'skin': ghost_skin},
            'beta': {'status': 'spectating', 'user_id': 8, 'beta_mode': True},
        }
        presences = [
            {'user_id': 4, 'last_seen': 100},
            {'user_id': 99, 'last_seen': 99, 'skin': {'skin_id': 'right_angle'}},
        ]
        room_profiles = {
            'release': {'nickname': 'Garden', 'skin': ghost_skin},
            'offline': {'nickname': 'Thorn', 'skin': {'skin_id': 'nazar'}},
        }
        release_room = SimpleNamespace(
            beta_mode=False, mode='1v1', engine=object(), spectators=[],
            player_sids=list(room_profiles), get_player_profile=room_profiles.__getitem__,
        )
        with (
            mock.patch.object(app, 'is_beta_instance', return_value=False),
            mock.patch.object(app, 'players', lobby_players),
            mock.patch.object(app, 'rooms', {1: release_room, 2: SimpleNamespace(beta_mode=True)}),
            mock.patch.object(app, '_active_story_presences', return_value=presences),
            mock.patch.object(app, 'MATCH_HISTORY', [{'match_id': i} for i in range(85)]),
            mock.patch.object(app, 'ADMIN_EVENTS', [{'kind': 'fixture'}] * 125),
            mock.patch.object(app, 'recent_suspicious_events', return_value=[]),
            mock.patch.object(app, 'get_runtime_metrics', return_value={'time': 'fixture'}),
            mock.patch.object(app, '_ADMIN_STATUS_CACHE', {'ts': 0.0, 'data': None}),
        ):
            full = self.client.get(path + '?full=1').get_json()
            light = self.client.get(path).get_json()

        self.assertEqual(full['instance'], light['instance'])
        self.assertEqual(full['metrics'], {'time': 'fixture'})
        self.assertEqual(light['metrics'], full['metrics'])
        common = {'online_players': 2, 'lobby_players': 1, 'story_players': 2}
        self.assertEqual(full['summary'], {**common, 'rooms': 1, 'spectators': 1, 'history_count': 80})
        self.assertEqual(light['summary'], {**common, 'rooms': 2, 'spectators': 0, 'history_count': 85})
        self.assertEqual(set(light), {'success', 'light', 'instance', 'metrics', 'summary'})
        self.assertEqual([player['sid'] for player in full['players']], ['release', 'story:99'])
        self.assertEqual([player['skin'] for player in full['players']], [ghost_skin, {'skin_id': 'right_angle'}])
        room = full['rooms'][0]
        self.assertEqual(room['players'], ['Garden', 'Thorn'])
        self.assertEqual(room['disconnected'], [False, True])
        self.assertEqual(room['player_avatars'], [
            {'skin': ghost_skin, 'avatar_kind': ''},
            {'skin': {'skin_id': 'nazar'}, 'avatar_kind': ''},
        ])
        self.assertEqual(len(full['events']), 120)

    def test_status_caches_share_refresh_semantics_and_keep_returned_values_isolated(self):
        entries = (
            ('_RUNTIME_METRICS', '_collect_runtime_metrics', app.get_runtime_metrics),
            ('_ADMIN_STATUS', 'get_admin_status_payload', app.get_admin_status_payload_cached),
        )
        for prefix, loader_name, read in entries:
            with self.subTest(cache=prefix):
                lock = app.threading.Lock()
                now = [20.0]
                loader = mock.Mock(side_effect=[
                    {'nested': ['first']},
                    {'nested': ['second']},
                    RuntimeError('fixture refresh failed'),
                ])
                bindings = {
                    prefix + '_CACHE': {'data': None, 'ts': 0.0},
                    prefix + '_LOCK': lock,
                    prefix + '_CACHE_SECONDS': 5,
                    loader_name: loader,
                }
                with mock.patch.multiple(app, **bindings), mock.patch.object(app.time, 'time', side_effect=lambda: now[0]):
                    read()['nested'].append('changed')
                    self.assertEqual(read(), {'nested': ['first'], 'cached': True})
                    now[0] += 6
                    with lock:
                        self.assertEqual(read(), {'nested': ['first'], 'cached': True, 'stale': True})
                    loader.assert_called_once()
                    self.assertEqual(read(), {'nested': ['second']})
                    now[0] += 6
                    with self.assertRaisesRegex(RuntimeError, 'fixture refresh failed'):
                        read()
                    self.assertFalse(lock.locked())

    def test_status_and_console_report_live_counts_when_metrics_collection_fails(self):
        admin = self.client.post('/api/admin/login', json={'password': 'shared-admin-password'})
        self.assertEqual(admin.status_code, 200)
        console = self.client.post('/api/adminconsole/login', json={'password': 'shared-admin-password'})
        self.assertEqual(console.status_code, 200)
        with (
            mock.patch.object(app, 'get_runtime_metrics', side_effect=RuntimeError('fixture collector failure')),
            mock.patch.object(app, 'build_admin_players', return_value=[{'status': 'lobby'}]),
            mock.patch.object(app, 'build_admin_rooms', side_effect=RuntimeError('fixture room listing failure')),
            mock.patch.object(app, 'rooms', {}),
            mock.patch.object(app, '_ADMIN_STATUS_CACHE', {'ts': 0.0, 'data': None}),
        ):
            path = '/api/admin/status'
            full = self.client.get(path + '?full=1').get_json()
            light = self.client.get(path).get_json()
            diagnose = self.client.post(
                '/api/adminconsole/command',
                json={'line': 'server diagnose server', 'request_id': 'status-failure-fixture'},
                headers={'X-Admin-Console-CSRF': console.get_json()['csrf_token']},
            )

        for view in (full, light):
            self.assertTrue(view['success'])
            self.assertEqual(view['summary']['lobby_players'], 1)
            self.assertEqual(view['metrics']['metrics_error'], 'fixture collector failure')
            self.assertIsInstance(view['metrics']['uptime_seconds'], int)
            self.assertTrue(view['metrics']['time'].endswith('Z'))
        self.assertEqual(full['metrics']['status_errors'], [
            'metrics: fixture collector failure', 'rooms: fixture room listing failure',
        ])
        self.assertEqual(light['metrics']['status_errors'], ['metrics: fixture collector failure'])
        self.assertEqual(full['rooms'], [])
        self.assertEqual(diagnose.status_code, 200)
        self.assertTrue(diagnose.get_json()['success'])
        self.assertIn('players=1 lobby=1', diagnose.get_json()['output'])
        app.admin_event.assert_any_call('error', 'admin status failed: metrics collector raised RuntimeError')

    def test_replay_reads_keep_admin_guard_and_original_output(self):
        list_path = '/api/adminconsole/command'
        list_line = 'replay list player="Fixture One" mode=1v1 limit=105'
        detail = {
            'id': 42, 'replay_prefix': 'P', 'match_id': 12, 'mode': '1v1',
            'created_at': '2026-11-01T00:00:00Z', 'players': ['Fixture One', 'Fixture Two'],
            'player_ids': [101], 'result': 'complete', 'winner_name': 'Fixture One',
            'round_num': 4, 'duration_ms': 1300, 'replay_size': 7,
        }
        with mock.patch.multiple(
            app, DB_AVAILABLE=True, list_replays=mock.DEFAULT, get_replay_admin_detail=mock.DEFAULT,
        ) as replay:
            replay['list_replays'].return_value = {'items': [detail], 'has_more': True}
            replay['get_replay_admin_detail'].return_value = detail
            guest = self.client.post(list_path, json={'line': list_line})
            self.assertEqual(guest.status_code, 401)
            login = self.client.post('/api/adminconsole/login', json={'password': 'shared-admin-password'})
            self.assertEqual(login.status_code, 200)
            missing_csrf = self.client.post(list_path, json={'line': list_line})
            self.assertEqual(missing_csrf.status_code, 403)
            replay['list_replays'].assert_not_called()
            replay['get_replay_admin_detail'].assert_not_called()

            headers = {'X-Admin-Console-CSRF': login.get_json()['csrf_token']}
            listed = self.client.post(list_path, json={'line': list_line}, headers=headers)
            self.assertEqual(listed.status_code, 200)
            self.assertTrue(listed.get_json()['success'])
            self.assertEqual(
                listed.get_json()['output'],
                '回放：1 条，还有更多\nP-42  1v1  Fixture One / Fixture Two  2026-11-01T00:00:00Z',
            )
            replay['list_replays'].assert_called_once_with(limit=100, offset=0, mode='1v1', player='Fixture One')

            opened = self.client.post(list_path, json={'line': 'replay open p-42'}, headers=headers)
            self.assertEqual(opened.status_code, 200)
            self.assertTrue(opened.get_json()['success'])
            self.assertEqual(opened.get_json()['output'].splitlines(), [
                'P-42 | match=12 | 1v1 | 2026-11-01T00:00:00Z',
                '玩家：Fixture One (uid=101) / Fixture Two',
                '结果：complete | 胜者=Fixture One | 回合=4 | 时长=1.3s',
                '模组：official', '大小：7 bytes | 保留：无',
                '摘要接口：/api/replays/P-42?admin=1', '时间线接口：/api/replays/P-42/timeline?admin=1',
            ])
            replay['get_replay_admin_detail'].assert_called_once_with(42)

class AdminConsoleCommandTests(unittest.TestCase):
    def test_every_visible_leaf_has_an_execution_mapping(self):
        missing = []

        def walk(node, path=()):
            for name, meta in node.items():
                if meta.get('hidden'):
                    continue
                current = path + (name,)
                children = {
                    child_name: child
                    for child_name, child in (meta.get('children') or {}).items()
                    if not child.get('hidden')
                }
                if children:
                    walk(children, current)
                elif (
                    current != ('help',)
                    and not meta.get('internal_parts')
                    and current[:2] != ('game', 'player')
                ):
                    missing.append(current)

        walk(app.ADMIN_COMMAND_TREE)
        self.assertEqual(missing, [])

    def test_structured_commands_translate_to_existing_handlers(self):
        cases = {
            'player list': 'players',
            'account dew get Alice': 'dew get Alice',
            'account dew getgolden Alice': 'dew getgolden Alice',
            'account dew txgolden Alice': 'dew txgolden Alice',
            'account dew addgolden Alice': 'dew addgolden Alice',
            'account xp get Alice': 'xp get Alice',
            'account xp add Alice 120 补偿': "xp add Alice 120 '补偿'",
            'account xp spend Alice 50': 'xp spend Alice 50',
            'account xp txstory Alice': 'xp txstory Alice',
            'account xp addcheckin Alice 30': 'xp addcheckin Alice 30',
            'account identity set Alice staff': 'identity set Alice staff',
            'account title equip Alice a,b': 'title equip Alice a,b',
            'account title namecolor Alice styled left': 'title namecolor Alice styled left',
            'account title catalog style styled {rainbow}Title{/}': "title catalog style styled '{rainbow}Title{/}'",
            'account title preview {color:#FF0000}Title{/}': "title preview '{color:#FF0000}Title{/}'",
            'game action draftfill 7': 'draftfill 7',
            'game pending get 7': 'gamepending 7',
            'game player 7 1 status add poison 3': 'gamestatus 7 1 add poison 3',
            'moderation warning edit 4 3600 test': 'warningedit 4 3600 test',
            'moderation report get 5': 'reportget 5',
            'data cardsbackfill preview all': 'cardsbackfill preview all',
            'data storage vacuum confirm': 'storage-vacuum confirm',
            'data storage community-delete community/trash/a.zip confirm':
                'storage-community-delete community/trash/a.zip confirm',
            'server pull confirm': 'gitpull confirm',
            # 运维快捷命令族（原先对 help 隐藏）
            'room list': 'rooms',
            'room get 7': 'roomget 7',
            'room players 7': 'roomplayers 7',
            'room log 7 20': 'roomlog 7 20',
            'room chat 7 10': 'roomchat 7 10',
            'room state 7': 'roomstate 7',
            'room skip 7': 'skip 7',
            'room end 7 1': 'endgame 7 1',
            'room set 7 0 h 12': 'set 7 0 h 12',
            'room history 5': 'history 5',
            'card add 7 0 Basic 2': 'givecard 7 0 Basic 2',
            'card remove 7 0 hand all': 'delcard 7 0 hand all',
            'mod list': 'modlist',
            'mod loadout Alice': 'modloadout Alice',
            'rating season': 'rating-season',
            'rating list season 10': 'rating-list season 10',
            'rating info Alice': 'rating-info Alice',
            'rating set Alice both 1200 补偿': "rating-set Alice both 1200 '补偿'",
            'rating add Alice season +30': 'rating-add Alice season +30',
            'rating snapshot Alice': 'rating-snapshot Alice',
            'rating rebuild preview': 'rating-rebuild preview',
            'chat broadcast hello': 'broadcast hello',
            'chat lobby 20': 'lobbychat 20',
            'chat mute Alice 600': 'mutechat Alice 600',
            'storage summary': 'storagesummary',
            'storage draftstats 1v1': 'draftstat 1v1',
            'storage rebuildstats confirm': 'rebuildstats confirm',
            'storage dewbackfill preview': 'dewbackfill preview',
            'storage achievementbackfill confirm': 'achievementbackfill confirm',
            'report suspicious 5': 'suspicious 5',
            'diagnose server': 'diagnose-server',
            'diagnose room 7': 'diagnose-room 7',
            'diagnose player Alice': 'diagnose-player Alice',
            'diagnose stuck': 'diagnose-stuck',
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                translated, help_text = app._translate_structured_admin_command(shlex.split(line))
                self.assertEqual(translated, expected)
                self.assertIsNone(help_text)

    def test_root_help_lists_the_operator_families(self):
        text = app.render_admin_help([])
        for name in ('room', 'card', 'mod', 'rating', 'chat', 'storage', 'report', 'diagnose'):
            with self.subTest(name=name):
                self.assertIn(f'/{name}', text)
        self.assertIn('运维快捷命令', text)
        self.assertEqual([k for k, v in app.ADMIN_COMMAND_TREE.items() if v.get('hidden')], [])

    def test_operator_families_have_usage_and_summary(self):
        for name in ('room', 'card', 'mod', 'rating', 'chat', 'storage', 'report', 'diagnose'):
            meta = app.ADMIN_COMMAND_TREE[name]
            with self.subTest(name=name):
                self.assertTrue(meta.get('summary'))
                self.assertTrue(meta.get('usage'))
                for child_name, child in (meta.get('children') or {}).items():
                    self.assertTrue(child.get('summary'), f'{name} {child_name}')
                    self.assertTrue(child.get('usage'), f'{name} {child_name}')
                    self.assertTrue(child.get('internal_parts'), f'{name} {child_name}')

    def test_report_resolution_options_are_strict_and_preserve_notes(self):
        options = app.parse_report_resolution_options([
            'target=warn',
            'reporter=none',
            'duration=3600',
            '重复骚扰',
        ])
        self.assertEqual(options['target_action'], 'warn')
        self.assertEqual(options['reporter_action'], 'none')
        self.assertEqual(options['duration_seconds'], 3600)
        self.assertEqual(options['note'], '重复骚扰')

        with self.assertRaises(ValueError):
            app.parse_report_resolution_options(['target=erase'])
        with self.assertRaises(ValueError):
            app.parse_report_resolution_options(['duration=tomorrow'])

    def test_sensitive_commands_are_redacted_and_not_backgrounded(self):
        line = 'account password Bob Secret123!'
        self.assertNotIn('Secret123!', app.redact_admin_command_line(line))
        self.assertFalse(app.admin_console_command_runs_in_background(line))
        self.assertTrue(
            app.admin_console_command_runs_in_background(
                'data storage community-delete community/trash/a.zip confirm'
            )
        )


class AdminConsoleRouteTests(unittest.TestCase):
    def setUp(self):
        app.app.config.update(TESTING=True)
        self.client = app.app.test_client()
        self.console_session_id = f'test-console-{time.time_ns()}'
        self.csrf = 'test-csrf-token'
        self._authenticate()

    def tearDown(self):
        with app._ADMIN_CONSOLE_JOBS_GUARD:
            stale_ids = [
                job_id
                for job_id, job in app._ADMIN_CONSOLE_JOBS.items()
                if job.get('session_id') == self.console_session_id
            ]
            for job_id in stale_ids:
                app._ADMIN_CONSOLE_JOBS.pop(job_id, None)
        with app._ADMIN_CONSOLE_COMMAND_LOCKS_GUARD:
            app._ADMIN_CONSOLE_COMMAND_LOCKS.pop(self.console_session_id, None)

    def _authenticate(self, login_time=None, last_seen=None):
        now = time.time()
        with self.client.session_transaction() as session:
            session['admin_console_authenticated'] = True
            session['admin_console_login_time'] = now if login_time is None else login_time
            session['admin_console_last_seen'] = now if last_seen is None else last_seen
            session['admin_console_session_id'] = self.console_session_id
            session['admin_console_csrf'] = self.csrf

    def test_command_requires_csrf(self):
        response = self.client.post(
            '/api/adminconsole/command',
            json={'line': 'help', 'request_id': 'csrf-test'},
        )
        self.assertEqual(response.status_code, 403)

    def test_command_returns_trace_and_elapsed_time(self):
        response = self.client.post(
            '/api/adminconsole/command',
            json={'line': 'help', 'request_id': 'trace-test'},
            headers={'X-Admin-Console-CSRF': self.csrf},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload['success'])
        self.assertEqual(payload['request_id'], 'trace-test')
        self.assertGreaterEqual(payload['elapsed_ms'], 0)

    def test_busy_session_rejects_parallel_command(self):
        command_lock = app.admin_console_command_lock_for_session(self.console_session_id)
        command_lock.acquire()
        try:
            response = self.client.post(
                '/api/adminconsole/command',
                json={'line': 'help', 'request_id': 'busy-test'},
                headers={'X-Admin-Console-CSRF': self.csrf},
            )
        finally:
            command_lock.release()
        self.assertEqual(response.status_code, 409)

    def test_expired_session_is_cleared(self):
        expired = time.time() - app.ADMIN_CONSOLE_MAX_SESSION_SECONDS - 5
        self._authenticate(login_time=expired, last_seen=expired)
        response = self.client.get('/api/adminconsole/me')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()['authenticated'])
        with self.client.session_transaction() as session:
            self.assertNotIn('admin_console_authenticated', session)

    def test_completion_returns_structured_items(self):
        response = self.client.get('/api/adminconsole/complete?line=moderation%20warning%20')
        self.assertEqual(response.status_code, 200)
        items = response.get_json()['items']
        self.assertTrue(items)
        self.assertTrue(all(isinstance(item, dict) for item in items))
        self.assertIn('list', [item['value'] for item in items])

    def test_background_job_is_scoped_and_can_be_cancelled_while_queued(self):
        with mock.patch.object(app.socketio, 'start_background_task') as starter:
            response = self.client.post(
                '/api/adminconsole/command',
                json={
                    'line': 'data storage community-delete community/trash/test.zip confirm',
                    'request_id': 'background-test',
                },
                headers={'X-Admin-Console-CSRF': self.csrf},
            )
        self.assertEqual(response.status_code, 202)
        payload = response.get_json()
        self.assertTrue(payload['accepted'])
        self.assertEqual(payload['status'], 'queued')
        starter.assert_called_once()

        job_id = payload['job_id']
        other = app.app.test_client()
        with other.session_transaction() as session:
            now = time.time()
            session['admin_console_authenticated'] = True
            session['admin_console_login_time'] = now
            session['admin_console_last_seen'] = now
            session['admin_console_session_id'] = f'{self.console_session_id}-other'
            session['admin_console_csrf'] = self.csrf
        self.assertEqual(other.get(f'/api/adminconsole/jobs/{job_id}').status_code, 404)
        denied = other.post(f'/api/adminconsole/jobs/{job_id}/cancel', json={},
                            headers={'X-Admin-Console-CSRF': self.csrf})
        self.assertEqual(denied.status_code, 404)
        status = self.client.get(f'/api/adminconsole/jobs/{job_id}')
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.get_json()['status'], 'queued')

        cancelled = self.client.post(
            f'/api/adminconsole/jobs/{job_id}/cancel',
            json={},
            headers={'X-Admin-Console-CSRF': self.csrf},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.get_json()['status'], 'cancelled')


class AdminWarningPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, 'warnings.sqlite3')
        db.init_db()
        self.user, error = db.create_user('WarningTester', 'Aa1!aaaa')
        self.assertIsNone(error)
        now = db.utc_now()
        with db.get_db_connection() as connection:
            cursor = connection.execute(
                '''
                INSERT INTO moderation_actions (
                    admin_username, target_user_id, target_username, action_type,
                    reason, duration_seconds, created_at, expires_at
                ) VALUES (?, ?, ?, 'warn', ?, 3600, ?, ?)
                ''',
                (
                    'test',
                    self.user['id'],
                    self.user['username'],
                    '原始警告原因',
                    now,
                    '2999-01-01T00:00:00Z',
                ),
            )
            self.warning_id = cursor.lastrowid
            connection.commit()

    def tearDown(self):
        db.DB_PATH = self.old_db_path
        gc.collect()
        self.temp_dir.cleanup()

    def test_ending_warning_preserves_reason(self):
        item, error = db.update_user_warning(
            self.warning_id,
            reason='',
            duration_seconds=0,
            active=False,
        )
        self.assertIsNone(error)
        self.assertEqual(item['reason'], '原始警告原因')
        self.assertFalse(item['active'])


class ReputationConsoleCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, 'reputation.sqlite3')
        db.init_db()
        self.user, error = db.create_user('ReputationUser', 'Aa1!aaaa')
        self.assertIsNone(error)
        with db.get_db_connection() as connection:
            account_integrity.initialize_user_conn(connection, self.user['id'])
            connection.commit()

    def tearDown(self):
        db.DB_PATH = self.old_db_path
        gc.collect()
        self.temp_dir.cleanup()

    def run_command(self, line):
        return app.execute_admin_command(line, actor='test-console')

    def test_reputation_info_ledger_add_set(self):
        info = self.run_command(f'account reputation info {self.user["username"]}')
        self.assertTrue(info['success'], info['output'])
        self.assertIn('85/100', info['output'])

        added = self.run_command(
            f'account reputation add {self.user["username"]} -5 控制台测试扣分',
        )
        self.assertTrue(added['success'], added['output'])
        self.assertIn('80', added['output'])
        profile = account_integrity.get_reputation_profile(self.user['id'])
        self.assertEqual(profile['value'], 80)

        ledger = self.run_command(
            f'account reputation ledger {self.user["username"]} 5',
        )
        self.assertTrue(ledger['success'], ledger['output'])
        self.assertIn('控制台测试扣分', ledger['output'])

        settled = self.run_command(
            f'account reputation set {self.user["username"]} 100 测试修正',
        )
        self.assertTrue(settled['success'], settled['output'])
        self.assertIn('100', settled['output'])

    def test_reputation_recover_preview_and_confirm(self):
        preview = self.run_command(
            f'account reputation recover {self.user["username"]} preview',
        )
        self.assertTrue(preview['success'], preview['output'])
        self.assertIn('每日信誉恢复预览', preview['output'])

        confirmed = self.run_command(
            f'account reputation recover {self.user["username"]} confirm',
        )
        self.assertTrue(confirmed['success'], confirmed['output'])
        self.assertIn('每日信誉恢复已执行', confirmed['output'])


class ConsoleBroadcastCommandTests(unittest.TestCase):
    def run_command(self, line):
        return app.execute_admin_command(line, actor='test-console')

    def test_lobby_broadcast_does_not_leak_shell_quoting(self):
        with (
            mock.patch.object(app, 'send_system_broadcast') as send,
            mock.patch.object(app, 'admin_event'),
        ):
            result = self.run_command('lobby broadcast notice(test)!')

        self.assertTrue(result['success'], result['output'])
        self.assertEqual(send.call_args[0][0], 'notice(test)!')

    def test_lobby_broadcast_unquotes_typed_single_quoted_phrase(self):
        with (
            mock.patch.object(app, 'send_system_broadcast') as send,
            mock.patch.object(app, 'admin_event'),
        ):
            result = self.run_command("lobby broadcast 'hello world'")

        self.assertTrue(result['success'], result['output'])
        self.assertEqual(send.call_args[0][0], 'hello world')

    def test_game_message_does_not_leak_shell_quoting(self):
        with (
            mock.patch.object(
                app,
                'send_admin_game_chat_message',
                return_value=({'sent': 0, 'text': 'ok'}, None),
            ) as send,
            mock.patch.object(app, 'admin_event'),
        ):
            result = self.run_command('game message notice(test)!')

        self.assertTrue(result['success'], result['output'])
        self.assertEqual(send.call_args[0][0], 'notice(test)!')


class AdminDewStatsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, 'admin-dew-stats.sqlite3')
        db.init_db()
        self.user, error = db.create_user('DewStatsUser', 'Aa1!aaaa')
        self.assertIsNone(error)
        self.empty_user, error = db.create_user('NoDewStatsUser', 'Aa1!aaaa')
        self.assertIsNone(error)
        self.now = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
        transactions = [
            (100, 0, self.now),
            (0, 20, self.now),
            (70, 0, self.now - timedelta(days=6)),
            (30, 0, self.now - timedelta(days=8)),
            (0, 5, self.now - timedelta(days=8)),
            (40, 0, self.now - timedelta(days=20)),
            (50, 0, self.now - timedelta(days=31)),
            (0, 10, self.now - timedelta(days=31)),
            (-999, 0, self.now),
            (0, -50, self.now),
        ]
        with db.get_db_connection() as conn:
            conn.execute(
                'UPDATE users SET thorn_dew_free = 1000, thorn_dew_paid = 200 WHERE id = ?',
                (self.user['id'],),
            )
            conn.executemany(
                '''
                INSERT INTO user_currency_transactions (
                    user_id, currency, free_delta, paid_delta, reason, created_at
                ) VALUES (?, 'thorn_dew', ?, ?, 'admin-stats-test', ?)
                ''',
                [
                    (self.user['id'], free_delta, paid_delta, db.utc_iso(created_at))
                    for free_delta, paid_delta, created_at in transactions
                ],
            )
            conn.execute('UPDATE users SET golden_dew = 36 WHERE id = ?', (self.user['id'],))
            golden_transactions = [
                (6, self.now),
                (4, self.now - timedelta(days=6)),
                (2, self.now - timedelta(days=8)),
                (3, self.now - timedelta(days=20)),
                (5, self.now - timedelta(days=31)),
                (-99, self.now),
            ]
            conn.executemany(
                '''
                INSERT INTO user_currency_transactions (
                    user_id, currency, free_delta, paid_delta, reason, created_at
                ) VALUES (?, 'golden_dew', ?, 0, 'admin-golden-stats-test', ?)
                ''',
                [
                    (self.user['id'], delta, db.utc_iso(created_at))
                    for delta, created_at in golden_transactions
                ],
            )
            conn.commit()

    def tearDown(self):
        db.release_wal_keeper()
        db.DB_PATH = self.old_db_path
        gc.collect()
        self.temp_dir.cleanup()

    def assert_dew_stats(self, user, earned_total=325, current_total=1200):
        self.assertEqual(user['dew_earned_total'], earned_total)
        self.assertEqual(user['dew_current_total'], current_total)
        expected_avg_7d = 27.14 if earned_total else 0.0
        expected_avg_30d = 8.83 if earned_total else 0.0
        self.assertEqual(user['dew_daily_avg_7d'], expected_avg_7d)
        self.assertEqual(user['dew_daily_avg_30d'], expected_avg_30d)
        self.assertEqual(user['golden_dew_earned_total'], 20 if earned_total else 0)
        self.assertEqual(user['golden_dew_current_total'], 36 if current_total else 0)
        self.assertEqual(user['golden_dew_daily_avg_7d'], 1.43 if earned_total else 0.0)
        self.assertEqual(user['golden_dew_daily_avg_30d'], 0.5 if earned_total else 0.0)

    def test_rolling_averages_exclude_spending_and_old_income(self):
        with db.get_db_connection() as conn:
            stats = db._dew_stats_for_users(conn, [self.user['id']], now=self.now)
        self.assertEqual(stats, {
            self.user['id']: {
                'dew_earned_total': 325,
                'dew_daily_avg_7d': 27.14,
                'dew_daily_avg_30d': 8.83,
                'golden_dew_earned_total': 20,
                'golden_dew_daily_avg_7d': 1.43,
                'golden_dew_daily_avg_30d': 0.5,
            },
        })

    def test_list_and_detail_include_stats_without_per_user_queries(self):
        with (
            mock.patch.object(db, 'utc_now_dt', return_value=self.now),
            mock.patch.object(db, '_dew_stats_for_users', wraps=db._dew_stats_for_users) as aggregate,
        ):
            result = db.list_admin_users(query='', limit=50)
        self.assertEqual(aggregate.call_count, 1)
        self.assertEqual(
            set(aggregate.call_args.args[1]),
            {self.user['id'], self.empty_user['id']},
        )
        listed = {user['id']: user for user in result['users']}
        self.assert_dew_stats(listed[self.user['id']])
        self.assert_dew_stats(listed[self.empty_user['id']], earned_total=0, current_total=0)

        with mock.patch.object(db, 'utc_now_dt', return_value=self.now):
            detail = db.get_admin_user_detail(self.user['id'])
            empty_detail = db.get_admin_user_detail(self.empty_user['id'])
        self.assert_dew_stats(detail['user'])
        self.assert_dew_stats(empty_detail['user'], earned_total=0, current_total=0)

    def test_admin_script_displays_all_dew_metrics(self):
        script_path = os.path.join(os.path.dirname(db.__file__), 'static', 'js', 'admin.js')
        with open(script_path, encoding='utf-8') as script_file:
            script = script_file.read()
        template_path = os.path.join(os.path.dirname(db.__file__), 'templates', 'admin_stats.html')
        with open(template_path, encoding='utf-8') as template_file:
            template = template_file.read()
        for field in (
            'dew_earned_total',
            'dew_current_total',
            'dew_daily_avg_7d',
            'dew_daily_avg_30d',
            'golden_dew_earned_total',
            'golden_dew_current_total',
            'golden_dew_daily_avg_7d',
            'golden_dew_daily_avg_30d',
        ):
            self.assertIn(field, script)
            self.assertIn(f'<option value="{field}">', template)
        for label in (
            '总荆露流水', '目前荆露', '近 7 天日均', '近 30 天日均',
            '总金露流水', '目前金露', '近 7 天日均金露', '近 30 天日均金露',
        ):
            self.assertIn(label, script)

    def test_dew_sorts_apply_before_pagination(self):
        high_user, error = db.create_user('DewSortHighUser', 'Aa1!aaaa')
        self.assertIsNone(error)
        with db.get_db_connection() as conn:
            conn.execute(
                '''
                UPDATE users
                SET thorn_dew_free = 5000, thorn_dew_paid = 0,
                    last_login_at = '2020-01-01T00:00:00Z'
                WHERE id = ?
                ''',
                (high_user['id'],),
            )
            conn.execute(
                'UPDATE users SET last_login_at = ? WHERE id = ?',
                (db.utc_iso(self.now), self.user['id']),
            )
            conn.execute(
                "UPDATE users SET last_login_at = '2025-01-01T00:00:00Z' WHERE id = ?",
                (self.empty_user['id'],),
            )
            conn.executemany(
                '''
                INSERT INTO user_currency_transactions (
                    user_id, currency, free_delta, paid_delta, reason, created_at
                ) VALUES (?, 'thorn_dew', ?, 0, 'admin-sort-test', ?)
                ''',
                [
                    (high_user['id'], 700, db.utc_iso(self.now - timedelta(days=20))),
                    (high_user['id'], 1, db.utc_iso(self.now)),
                ],
            )
            conn.commit()

        with mock.patch.object(db, 'utc_now_dt', return_value=self.now):
            high_result = db.list_admin_users(sort='dew_earned_total', order='desc', limit=1)
            high_stats = high_result['users'][0]
            self.assertEqual(high_stats['id'], high_user['id'])
            self.assertEqual(high_stats['dew_earned_total'], 701)
            self.assertEqual(high_stats['dew_current_total'], 5000)
            self.assertEqual(high_stats['dew_daily_avg_7d'], 0.14)
            self.assertEqual(high_stats['dew_daily_avg_30d'], 23.37)

            expected_leaders = {
                'dew_earned_total': high_user['id'],
                'dew_current_total': high_user['id'],
                'dew_daily_avg_7d': self.user['id'],
                'dew_daily_avg_30d': high_user['id'],
            }
            for sort, leader_id in expected_leaders.items():
                with self.subTest(sort=sort, order='desc'):
                    result = db.list_admin_users(sort=sort, order='desc', limit=1)
                    self.assertEqual(result['sort'], sort)
                    self.assertEqual(result['total'], 3)
                    self.assertEqual(len(result['users']), 1)
                    self.assertEqual(result['users'][0]['id'], leader_id)
                with self.subTest(sort=sort, order='asc'):
                    result = db.list_admin_users(sort=sort, order='asc', limit=1)
                    self.assertEqual(result['users'][0]['id'], self.empty_user['id'])
                    self.assertEqual(result['users'][0][sort], 0)
    def test_golden_dew_sorts_apply_before_pagination(self):
        high_user, error = db.create_user('GoldenSortHigh', 'Aa1!aaaa')
        self.assertIsNone(error)
        with db.get_db_connection() as conn:
            conn.execute('UPDATE users SET golden_dew = 90 WHERE id = ?', (high_user['id'],))
            conn.executemany(
                '''
                INSERT INTO user_currency_transactions (
                    user_id, currency, free_delta, paid_delta, reason, created_at
                ) VALUES (?, 'golden_dew', ?, 0, 'admin-golden-sort-test', ?)
                ''',
                [
                    (high_user['id'], 50, db.utc_iso(self.now - timedelta(days=20))),
                    (high_user['id'], 2, db.utc_iso(self.now)),
                ],
            )
            conn.commit()

        with mock.patch.object(db, 'utc_now_dt', return_value=self.now):
            high_result = db.list_admin_users(sort='golden_dew_earned_total', order='desc', limit=1)
            high_stats = high_result['users'][0]
            self.assertEqual(high_stats['id'], high_user['id'])
            self.assertEqual(high_stats['golden_dew_earned_total'], 52)
            self.assertEqual(high_stats['golden_dew_current_total'], 90)
            self.assertEqual(high_stats['golden_dew_daily_avg_7d'], 0.29)
            self.assertEqual(high_stats['golden_dew_daily_avg_30d'], 1.73)

            expected_leaders = {
                'golden_dew_earned_total': high_user['id'],
                'golden_dew_current_total': high_user['id'],
                'golden_dew_daily_avg_7d': self.user['id'],
                'golden_dew_daily_avg_30d': high_user['id'],
            }
            for sort, leader_id in expected_leaders.items():
                with self.subTest(sort=sort, order='desc'):
                    result = db.list_admin_users(sort=sort, order='desc', limit=1)
                    self.assertEqual(result['sort'], sort)
                    self.assertEqual(result['total'], 3)
                    self.assertEqual(len(result['users']), 1)
                    self.assertEqual(result['users'][0]['id'], leader_id)
                with self.subTest(sort=sort, order='asc'):
                    result = db.list_admin_users(sort=sort, order='asc', limit=1)
                    self.assertEqual(result['users'][0]['id'], self.empty_user['id'])
                    self.assertEqual(result['users'][0][sort], 0)


class AccountRestoreCommandTests(unittest.TestCase):
    """account restore：恢复玩家自行注销的账号（软删除，数据全保留）。"""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, 'restore.sqlite3')
        db.init_db()
        self.user, _ = db.create_user('RestoreMe', 'Passw0rd!xyz')
        db.soft_delete_user(self.user['id'], 'Passw0rd!xyz')

    def tearDown(self):
        db.release_wal_keeper()
        db.DB_PATH = self.old_db_path
        gc.collect()
        self.temp_dir.cleanup()

    def test_structured_translation_maps_restore(self):
        translated, help_text = app._translate_structured_admin_command(
            shlex.split('account restore RestoreMe'),
        )
        self.assertEqual(translated, 'restoreuser RestoreMe')
        self.assertIsNone(help_text)

    def test_restore_clears_deleted_marker_and_ban(self):
        user, error = db.admin_restore_deleted_user('RestoreMe')
        self.assertIsNone(error)
        self.assertIsNotNone(user)
        self.assertFalse(user.get('deleted'))
        self.assertIsNone(user.get('deleted_at'))
        self.assertFalse(user.get('banned'))
        with db.get_db_connection() as conn:
            row = conn.execute(
                'SELECT * FROM users WHERE id = ?', (self.user['id'],),
            ).fetchone()
            self.assertIsNone(row['deleted_at'])
            self.assertEqual(int(row['banned'] or 0), 0)

    def test_restore_rejects_active_and_missing_accounts(self):
        db.admin_restore_deleted_user('RestoreMe')
        _, error = db.admin_restore_deleted_user('RestoreMe')
        self.assertEqual(error, '该账号未注销，无需恢复')
        _, error = db.admin_restore_deleted_user('NoSuchUser')
        self.assertEqual(error, '账号不存在')

    def test_deleted_accounts_visible_and_marked(self):
        """注销号要在列表/详情里可见且带标记：列表含注销号，过滤参数各司其职。"""
        active, _ = db.create_user('StillHere', 'Passw0rd!xyz')

        all_users = db.list_admin_users(query='', limit=50).get('users', [])
        names = {user['username'] for user in all_users}
        self.assertIn('RestoreMe', names)
        self.assertIn('StillHere', names)

        deleted_only = db.list_admin_users(query='', limit=50, deleted=True).get('users', [])
        self.assertEqual({user['username'] for user in deleted_only}, {'RestoreMe'})
        active_only = db.list_admin_users(query='', limit=50, deleted=False).get('users', [])
        self.assertNotIn('RestoreMe', {user['username'] for user in active_only})
        self.assertIn('StillHere', {user['username'] for user in active_only})

        result = app.execute_admin_command('account list')
        self.assertTrue(result.get('success'))
        self.assertIn('RestoreMe[已注销]', result.get('output', ''))
        self.assertIn('StillHere', result.get('output', ''))
        self.assertNotIn('StillHere[已注销]', result.get('output', ''))

        detail = app.admin_player_get_output('RestoreMe')
        self.assertIn('已注销', detail)
        self.assertIn('account restore', detail)
        self.assertIn('状态=正常', app.admin_player_get_output('StillHere'))

    def test_restore_completion_only_lists_deleted_accounts(self):
        """account restore 的补全只出注销号；其他账号命令补全全部并给注销号打标。"""
        db.create_user('StillHere', 'Passw0rd!xyz')

        restore_items = app.admin_console_completion_items('account restore ')
        restore_values = [item['value'] for item in restore_items]
        self.assertIn('RestoreMe', restore_values)
        self.assertNotIn('StillHere', restore_values)
        self.assertTrue(all(
            item.get('detail') == '已注销账号' for item in restore_items
            if item['value'] == 'RestoreMe'
        ))

        get_items = app.admin_console_completion_items('account get ')
        get_values = [item['value'] for item in get_items]
        self.assertIn('RestoreMe', get_values)
        self.assertIn('StillHere', get_values)
        restore_detail = {
            item['value']: item.get('detail')
            for item in get_items
        }
        self.assertEqual(restore_detail.get('RestoreMe'), '已注销账号')
        self.assertNotEqual(restore_detail.get('StillHere'), '已注销账号')

    def test_unban_on_deleted_account_hints_restore(self):
        result = app.execute_admin_command('account unban RestoreMe')
        self.assertTrue(result.get('success'))
        self.assertIn('account restore RestoreMe', result.get('output', ''))


if __name__ == '__main__':
    unittest.main()
