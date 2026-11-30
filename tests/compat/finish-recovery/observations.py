"""Read the recovered synthetic generation over SQLite and verified loopback HTTPS."""
from __future__ import annotations

from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import json
import sqlite3
import zlib

from match_finish_records import ACCOUNT, participant_replay, rows, subset
from snapshot_support import Storage, capture_database, file_entry, json_bytes, require_equal, sha256


class FinishStorage(Storage):
    """The accepted real-match fixture's on-disk paths, not app defaults."""

    @property
    def database(self) -> Path:
        return self.root / 'synthetic.sqlite'

    @property
    def attachments(self) -> Path:
        return self.root / 'feedback'

    @property
    def replays(self) -> Path:
        return self.root / 'replay'

    @property
    def titles(self) -> Path:
        return self.root / 'titles'


PROTECTED = (
    'matches', 'match_participants', 'match_replays', 'replay_dependencies', 'replay_card_def_snapshots',
    'pvp_reward_settlements', 'pvp_reward_participants', 'pvp_economy_accounts',
    'user_currency_transactions', 'gr_match_results', 'gr_match_settlements',
    'user_achievements', 'battle_pass_progress', 'battle_pass_xp_ledger',
)
AUTH_FIELDS = ('id', 'username', 'player_id', 'games_played', 'wins', 'losses', 'draws',
               'play_seconds', 'thorn_dew_free', 'thorn_dew_paid', 'golden_dew')

# The frozen rewards-status GET may lazily initialize these unowned defaults.
# This is a test-side contract, not a call to the old writer's schema helpers.
REWARD_USER_COLUMNS = (
    ('leisure_tickets', 'INTEGER NOT NULL DEFAULT 0', 0),
    ('leisure_ticket_signin_date', 'TEXT', None),
    ('leisure_ticket_signin_streak', 'INTEGER NOT NULL DEFAULT 0', 0),
    ('leisure_ticket_channel_date', 'TEXT', None),
    ('leisure_ticket_channels', "TEXT NOT NULL DEFAULT ''", ''),
    ('card_skin', "TEXT DEFAULT ''", ''),
)
REWARD_CATALOG_DDL = '''CREATE TABLE card_skin_catalog (
            skin_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            price INTEGER NOT NULL,
            shop_weight INTEGER NOT NULL DEFAULT 0,
            special TEXT NOT NULL DEFAULT '',
            layout TEXT NOT NULL DEFAULT 'default',
            active INTEGER NOT NULL DEFAULT 1
        )'''
REWARD_CATALOG_ROWS = (
    ('区', '区', 50000, 1, 'back_as_front', 'default', 1),
    ('叶框', '叶框', 10000, 10, '', 'default', 1),
    ('金叶框', '金叶框', 20000, 5, '', 'default', 1),
    ('绷带', '绷带', 30000, 5, '', 'default', 1),
    ('标靶', '标靶', 15000, 3, '', 'default', 1),
    ('蠕虫', '蠕虫', 25000, 5, '', 'default', 1),
    ('阴阳', '阴阳', 10000, 10, '', 'default', 1),
    ('阴阳玉', '阴阳玉', 30000, 3, '', 'default', 1),
    ('tower_curse_ironclad', '铁甲战士', 0, 0, '', 'mana_on_star', 1),
    ('tower_curse_silent', '静默猎手', 0, 0, '', 'mana_on_star', 1),
    ('tower_curse_defect', '故障机器人', 0, 0, '', 'mana_on_star', 1),
    ('tower_curse_necrobinder', '亡灵契约师', 0, 0, '', 'mana_on_star', 1),
    ('tower_curse_regent', '储君', 0, 0, '', 'mana_on_star', 1),
)
Schema = dict[str, tuple[str, str, str | None]]


def schema_catalog(conn: sqlite3.Connection) -> Schema:
    return {name: (kind, table, sql) for kind, name, table, sql in conn.execute(
        'SELECT type, name, tbl_name, sql FROM sqlite_schema',
    )}


def require_schema(actual: Schema, expected: Schema, label: str) -> None:
    bad = sorted(name for name in actual.keys() | expected.keys() if actual.get(name) != expected.get(name))
    require_equal(bad, [], f'{label}: unexpected SQLite schema entries')


def expected_reward_schema(before: Schema) -> tuple[Schema, list[str]]:
    # Let the same SQLite runtime serialize ALTER TABLE against the captured
    # users DDL; no other table/index/trigger/view is allowed to change.
    with closing(sqlite3.connect(':memory:')) as conn:
        sql = before['users'][2]
        assert sql is not None
        conn.execute(sql)
        present = {row[1] for row in conn.execute('PRAGMA table_xinfo(users)')}
        added = []
        for name, column, _ in REWARD_USER_COLUMNS:
            if name not in present:
                conn.execute(f'ALTER TABLE users ADD COLUMN {name} {column}')
                added.append(name)
        if 'card_skin_catalog' not in before:
            conn.execute(REWARD_CATALOG_DDL)
        model = schema_catalog(conn)
    new_catalog = {key: value for key, value in model.items() if value[1] == 'card_skin_catalog'}
    assert not new_catalog.keys() & before.keys()
    return {**before, 'users': model['users'], **new_catalog}, added


def reward_initialization(conn: sqlite3.Connection, added: list[str], users: list[dict[str, Any]]) -> dict[str, Any]:
    for name, _, default in REWARD_USER_COLUMNS:
        if name in added:
            actual = [tuple(row) for row in conn.execute(f'SELECT id, {name} FROM users ORDER BY id')]
            require_equal(actual, [(user['id'], default) for user in users], f'rewards added {name} with default only')
    catalog = [tuple(row) for row in conn.execute(
        'SELECT skin_id, name, price, shop_weight, special, layout, active FROM card_skin_catalog ORDER BY skin_id',
    )]
    require_equal(catalog, sorted(REWARD_CATALOG_ROWS), 'complete frozen card-skin catalog rows')
    return {'catalog_rows': len(catalog), 'catalog_sha256': sha256(json_bytes(catalog))}


def require_row_scope(before: dict[str, Any], after: dict[str, Any], allowed: set[str], label: str) -> None:
    for key in ('row_sha256', 'row_counts'):
        old, new = before[key], after[key]
        unexpected = sorted(name for name in old.keys() | new.keys()
                            if name not in allowed and old.get(name) != new.get(name))
        require_equal(unexpected, [], f'{label}: unexpected {key} changes')
    for key in ('pragma', 'sequence', 'quick_check', 'foreign_key_errors'):
        require_equal(after[key], before[key], f'{label}: {key}')


def open_read(path: Path) -> sqlite3.Connection:
    assert path.is_file(), path
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA query_only = ON')
    return conn


def whole_database(path: Path) -> dict[str, Any]:
    with closing(open_read(path)) as conn:
        return capture_database(conn)


def match_waterline(conn: sqlite3.Connection) -> list[int]:
    return [conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            for table in ('matches', 'match_participants', 'pvp_reward_settlements', 'match_replays')]


def financial_view(path: Path, logical: dict[str, Any], ids: list[int]) -> dict[str, Any]:
    columns = ', '.join(dict.fromkeys((*ACCOUNT, *AUTH_FIELDS)))
    with closing(open_read(path)) as conn:
        accounts = rows(conn, f'SELECT {columns} FROM users ORDER BY id')
        require_equal([row['id'] for row in accounts], ids, 'exact restored ordinary account IDs')
        assert all(row['player_id'] for row in accounts) and len({r['player_id'] for r in accounts}) == 2
        ledger = rows(conn, '''SELECT id, user_id, source_type, reason, created_at,
                                      free_delta, paid_delta, balance_free_after, balance_paid_after
                               FROM user_currency_transactions WHERE currency='thorn_dew' ORDER BY id''')
    return {
        'accounts': accounts, 'ledger': ledger,
        'protected_rows': {name: (logical['row_counts'].get(name, 0), logical['row_sha256'].get(name))
                           for name in PROTECTED},
        'match_watermarks': subset(logical['sequence'], ('matches', 'match_replays')),
    }


def replay_payload(storage: Storage, trace: dict[str, Any]) -> tuple[dict, bytes, dict, dict]:
    result = trace['summary']
    with closing(open_read(storage.database)) as conn:
        row, = rows(conn, 'SELECT * FROM match_replays WHERE id=? AND match_id=?',
                    (result['replay_id'], result['match_id']))
    key = row['replay_blob_path']
    assert key and not row['replay_blob'], 'this gate requires a genuinely external replay'
    root = storage.replays.resolve(strict=True)
    file = root / key
    resolved = file.resolve(strict=True)
    assert resolved.is_relative_to(root) and resolved == file and not file.is_symlink() and file.is_file()
    blob = file.read_bytes()
    raw = zlib.decompress(blob)
    require_equal(len(blob), row['replay_size'], 'on-disk replay length')
    require_equal(sha256(raw), row['replay_sha256'], 'on-disk replay payload digest')
    witness = {'key': key, 'file': file_entry(file), 'raw_sha256': row['replay_sha256']}
    return row, blob, json.loads(raw), witness


@dataclass(frozen=True)
class HttpSeat:
    session: Any
    origin: str

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        assert path.startswith('/api/')
        response = self.session.request(method, self.origin + path, timeout=12, allow_redirects=False, **kwargs)
        assert response.status_code == 200, (method, path, response.status_code)
        return response

    def get(self, path: str, *, base_url: str) -> Any:
        """Narrow adapter for the accepted two-seat participant replay assertions."""
        assert base_url == 'http://127.0.0.1'  # Fixture's logical host; actual socket is the owned TLS listener.
        response = self.request('GET', path)
        return ReplayResponse(response)


@dataclass(frozen=True)
class ReplayResponse:
    response: Any

    @property
    def data(self) -> bytes:
        return self.response.content

    @property
    def status_code(self) -> int:
        return self.response.status_code

    @property
    def mimetype(self) -> str:
        return self.response.headers['Content-Type'].split(';', 1)[0]

    @property
    def headers(self) -> Any:
        return self.response.headers

    def json(self) -> Any:
        return self.response.json()


def success(response: Any) -> dict[str, Any]:
    data = response.json()
    assert data.get('success') is True, 'expected successful JSON response'
    return data


def read_through_https(svc: Any, ca_dir: Path, adapter: type, names: tuple[str, str], password: str,
                       trace: dict[str, Any], finance: dict[str, Any], replay: tuple[dict, bytes, dict, dict],
                       database: Path, boot_state: dict[str, Any]
                       ) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    import eventlet
    from eventlet import wsgi
    from eventlet.green import ssl
    from requests import Session

    assert svc.app.config['SESSION_COOKIE_SECURE'] is True, 'do not weaken the old secure session'
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(ca_dir / 'server.pem'), str(ca_dir / 'server-key.pem'))
    with closing(open_read(database)) as conn, ExitStack() as stack:
        require_equal(capture_database(conn), boot_state, 'stable old host state before HTTPS')
        before = current = schema_catalog(conn)
        expected_schema, added = expected_reward_schema(before)
        schema_report = {
            'users_columns_added': added,
            'catalog_entries_added': sorted(expected_schema.keys() - before.keys()),
        }
        listener = stack.enter_context(eventlet.listen(('127.0.0.1', 0), backlog=8))
        port = listener.getsockname()[1]
        origin = f'https://127.0.0.1:{port}'
        svc.GTN_PORT = port
        server = eventlet.spawn(wsgi.server, adapter(listener, context), svc.app, log_output=False, debug=False,
                                socket_timeout=12, max_size=4, keepalive=False,
                                environ={'wsgi.url_scheme': 'https', 'HTTPS': 'on'})
        stack.callback(server.kill)
        observations = []
        for seat, (username, expected_user) in enumerate(zip(names, finance['accounts'], strict=True)):
            http = stack.enter_context(Session())
            http.trust_env = False
            http.verify = str(ca_dir / 'ca.pem')
            http.headers['Origin'] = origin
            endpoint = HttpSeat(http, origin)
            login = success(endpoint.request('POST', '/api/auth/login', json={'username': username, 'password': password}))
            require_equal(subset(login['user'], AUTH_FIELDS), subset(expected_user, AUTH_FIELDS), 'old real HTTP account')
            cookie_names = {svc.app.config['SESSION_COOKIE_NAME'], svc.REMEMBER_COOKIE_NAME, 'gtn_device'}
            assert {cookie.name for cookie in http.cookies} == cookie_names
            assert all(cookie.secure and cookie.domain == '127.0.0.1' and not cookie.domain_specified
                       for cookie in http.cookies)
            require_schema(schema_catalog(conn), current, f'seat {seat} login')
            before_reward = capture_database(conn)
            initial_users = rows(conn, 'SELECT * FROM users ORDER BY id')
            rewards = success(endpoint.request('GET', '/api/rewards/status?after=0'))
            require_schema(schema_catalog(conn), expected_schema, f'seat {seat} rewards-status')
            current = expected_schema
            after_reward = capture_database(conn)
            allowed = set()
            if seat == 0 and added:
                allowed.add('users')
            if seat == 0 and schema_report['catalog_entries_added']:
                allowed.add('card_skin_catalog')
            require_row_scope(before_reward, after_reward, allowed, f'seat {seat} rewards-status')
            prior_fields = initial_users[0].keys()
            current_users = rows(conn, 'SELECT * FROM users ORDER BY id')
            assert [subset(row, prior_fields) for row in current_users] == initial_users, 'reward read changed prior users fields'
            seeds = reward_initialization(conn, added, finance['accounts'])
            if seat == 0:
                schema_report.update(seeds)
            else:
                require_equal(seeds, subset(schema_report, seeds.keys()), 'second reward read did not change catalog')
            positive = [row for row in finance['ledger'] if row['user_id'] == expected_user['id']
                        and (row['free_delta'] > 0 or row['paid_delta'] > 0)]
            assert positive, 'missing restored positive ledger'
            expected = [{**subset(row, ('id', 'source_type', 'reason', 'created_at')),
                         'amount': row['free_delta'] + row['paid_delta']} for row in positive]
            require_equal(rewards['dew_rewards'], expected, 'old real HTTP complete positive dew ledger')
            require_equal((rewards['user_id'], rewards['dew_cursor']), (expected_user['id'], positive[-1]['id']),
                          'old authenticated reward user and cursor')
            require_equal(rewards['golden_dew_rewards'], [], 'no additional positive golden dew in this fixture')
            checked = participant_replay((endpoint,), success, trace['summary'], trace['terminal'][seat],
                                         trace['actions'], *replay[:3])
            require_equal(checked, {**trace['replay'], 'mine_both_seats': [trace['replay']['mine_both_seats'][seat]]},
                          f'old real HTTP replay from seat {seat}')
            require_schema(schema_catalog(conn), current, f'seat {seat} replay reads')
            after_replay = capture_database(conn)
            require_row_scope(after_reward, after_replay, set(), f'seat {seat} replay reads')
            observations.append({'account': {k: expected_user[k] for k in ('id', 'username', 'games_played', 'wins',
                                                                            'losses', 'thorn_dew_free', 'thorn_dew_paid')},
                                 'dew_cursor': rewards['dew_cursor'],
                                 'transaction_ids': [row['id'] for row in expected],
                                 'replay_ref': checked['detail']['replay_ref'],
                                 'frame_count': len(checked['frames']), 'final_hp': checked['timeline_terminal_health'],
                                 'verified_secure_session': True})
        return observations, schema_report, after_replay
