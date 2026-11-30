"""Positive synthetic minigame traffic and durable observables from the actual host."""

from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from itertools import count
import json
from pathlib import Path
import re
import time
from unittest.mock import patch
import uuid

BASE = 'https://127.0.0.1'
PASSWORD = 'Minigame-fixture-only-28'
NAMES = ('CompatGardenA', 'CompatGardenB')
PLAYER_IDS = ('704A82', '704A83')
EPOCH = datetime(2026, 11, 24, 9, tzinfo=timezone.utc)
SUIKA_SEED = 987654321
# suika-vector.mjs at browser rules v5; the host already rounds t to 0.1 ms.
SUIKA_X = (300, 280, 340, 250, 320, 300, 310, 260, 380, 325, 275, 290,
           350, 305, 300, 330, 365, 315, 287, 303, 330, 285, 358, 315)
SUIKA_T = (0, 1583.3, 3200, 4800, 6383.3, 7983.3, 9583.3, 11200,
           12800, 14400, 16000, 17600, 19200, 20783.3, 22383.3, 23983.3,
           25583.3, 27183.3, 28783.3, 30383.3, 31983.3, 33583.3, 35183.3, 36783.3)
DROPS = [{'t': t, 'x': x} for t, x in zip(SUIKA_T, SUIKA_X, strict=True)]
SUIKA_STEPS = {8: (25, 3), 16: (62, 4), 24: (127, 5)}
SQL_CLOCK = '<checked SQLite UTC clock: YYYY-MM-DD HH:MM:SS>'


class Clock:
    def __init__(self, seconds: int) -> None:
        self.seconds = seconds

    def advance(self, seconds: int) -> None:
        self.seconds += seconds

    def now(self) -> datetime:
        return EPOCH + timedelta(seconds=self.seconds)


@contextmanager
def logical_inputs(app, db, *, seed: bool):
    clock = Clock(0 if seed else 60)
    ids = count(0x206000 if seed else 0x206100)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(clock.now().timestamp(), tz=tz)

    def next_uuid():
        return uuid.UUID(int=next(ids) << 64, version=4)

    with ExitStack() as stack:
        for module in (db, app.minigame_2048_service, app.minigame_suika_service):
            stack.enter_context(patch.object(module, 'datetime', FixedDateTime))
        stack.enter_context(patch.object(time, 'time', lambda: clock.now().timestamp()))
        stack.enter_context(patch.object(uuid, 'uuid4', next_uuid))
        yield clock


def movements(game, seed_start: int, length: int) -> dict:
    """Derive legal changed-board moves once from the official oracle alone."""
    for seed in range(seed_start, seed_start + 64):
        state = game.initial_state(seed)
        ops = ''
        snapshots = {}
        for i in range(length):
            choice = next((direction for offset in range(4)
                           if (result := game.step(state, direction := (i + offset) % 4))['changed']), None)
            if choice is None:
                break
            state = result
            ops += game.DIRECTION_CHARS[choice]
            if len(ops) in {8, 64, length}:
                snapshots[str(len(ops))] = {key: result[key] for key in ('cells', 'score', 'rng_state')}
        if len(ops) == length and state['score'] >= 50 and not game.is_game_over(state['cells']):
            return {'seed': seed, 'ops': ops, 'snapshots': snapshots}
    raise AssertionError('could not obtain a positive nonterminal 2048 trace')


def suika_payload(uid: str, start: int, end: int) -> dict:
    score, tier = SUIKA_STEPS[end]
    return {'game_uid': uid, 'from_index': start, 'drops': DROPS[start:end],
            'claimed_score': score, 'claimed_max_tier': tier}


def prepare(app, db) -> dict:
    """Seed positive current slots through native services; add one scoped closed v1 fixture."""
    g, ce, sk = app.minigame_2048, app.minigame_2048_service, app.minigame_suika_service
    normal_moves = movements(g, 1031, 26)
    ticket_moves = movements(g, 90125, 84)
    with logical_inputs(app, db, seed=True) as clock:
        names = iter(PLAYER_IDS)
        users = []
        with patch.object(db, 'generate_player_id', lambda _existing: next(names)):
            for name in NAMES:
                user, error = db.create_user(name, PASSWORD)
                assert user is not None and error is None, error
                users.append(int(user['id']))
        a, b = users
        with closing(db.get_db_connection()) as conn:
            sk.ensure_schema(conn)
            for user in users:
                app.leisure_ticket.grant_tickets(conn, user, 2)
            conn.commit()
            old = ce.create_game(conn, a, seed=7781, now=clock.now() - timedelta(days=1))['game']
            legacy_grid = [2, 8, 4, 16, 4, 32, 16, 8, 32, 4, 128, 16, 2, 16, 32, 2]
            conn.execute(
                'UPDATE minigame_2048_games SET rules_version=1, status=\'closed\', '
                'closed_at=updated_at, score=999, max_tile=128, checkpoint_cells=? WHERE id=?',
                (json.dumps(legacy_grid), old['game_id']),
            )
            conn.execute('''INSERT INTO minigame_2048_records
                (user_id, game_id, score, max_tile, op_index, rules_version, verified_at, source, created_at, game_key, play_mode)
                VALUES (?, ?, 999, 128, 0, 1, ?, 'online', ?, '2048', 'normal')''',
                         (a, old['game_id'], old['updated_at'], old['updated_at']))
            conn.commit()
            state = ce.create_game(conn, a, seed=normal_moves['seed'])
            normal_ce = state['game']
            normal_game = ce.sync_progress(conn, a, normal_ce['game_uid'], 0, normal_moves['ops'])
            assert normal_game['status'] == 'ok', normal_game
            normal_sk = sk.create_game(conn, b, seed=SUIKA_SEED)
            result = sk.sync_progress(conn, b, **suika_payload(normal_sk['game_uid'], 0, 24))
            assert result['status'] == 'ok' and result['verified'] and result['game']['score'] == 127, result
    return {'users': users, 'old': {**old, 'score': 999, 'checkpoint_cells': legacy_grid},
            'normal_ce': normal_game, 'normal_ce_id': normal_ce['game_id'],
            'normal_sk': result['game'], 'ticket_ce': ticket_moves}


def real_sql_clock(value: str, started: datetime) -> str:
    # force_settle_now uses SQLite datetime('now'), not the Python fixture clock.
    # Validate freshness + exact shape, then remove only the unavoidable wall-clock value.
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', value), value
    parsed = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    assert started.replace(microsecond=0) <= parsed <= datetime.now(timezone.utc), value
    return SQL_CLOCK


def durable(db, users: list[int], started: datetime) -> dict:
    with closing(db.get_db_connection()) as conn:
        quick_check = [row[0] for row in conn.execute('PRAGMA quick_check')]
        foreign_keys = [list(row) for row in conn.execute('PRAGMA foreign_key_check')]
        assert quick_check == ['ok'] and foreign_keys == [], (quick_check, foreign_keys)
        schema = [list(row) for row in conn.execute('''SELECT type,name,tbl_name,sql FROM sqlite_schema
            WHERE tbl_name GLOB 'minigame_*' OR tbl_name GLOB 'leisure_*'
            ORDER BY type,name''')]
        tables = {}
        for kind, table, _, _ in schema:
            if kind != 'table':
                continue
            assert re.fullmatch(r'[a-zA-Z0-9_]+', table)
            rows = [dict(row) for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
            if table in ('minigame_2048_games', 'minigame_suika_games'):
                for row in rows:
                    if row['status'] == 'closed' and row['play_mode'] == 'ticket':
                        assert row['updated_at'] == row['closed_at'], row
                        row['closed_at'] = row['updated_at'] = real_sql_clock(row['closed_at'], started)
            tables[table] = rows
        seq = {row[0]: row[1] for row in conn.execute('SELECT name,seq FROM sqlite_sequence ORDER BY name')
               if row[0] in tables or row[0] == 'user_currency_transactions'}
        balances = [list(row) for row in conn.execute('''SELECT id,player_id,thorn_dew_free,thorn_dew_paid
            FROM users WHERE id IN (?,?) ORDER BY id''', users)]
        ledger = [dict(row) for row in conn.execute('''SELECT * FROM user_currency_transactions
            WHERE user_id IN (?,?) ORDER BY id''', users)]
        return {'quick_check': quick_check, 'foreign_key_check': foreign_keys,
                'schema': schema, 'tables': tables, 'sequence': seq, 'balances': balances, 'ledger': ledger}


PUBLIC_ROUTES = (
    ('/minigame', 'minigame_hub_page'),
    ('/minigame/2048', 'minigame_2048_page'),
    ('/minigame/suika', 'minigame_suika_page'),
    ('/minigame/suika/sw.js', 'minigame_suika_service_worker'),
    ('/minigame/2048/sw.js', 'minigame_2048_service_worker'),
)


def public_routes(flask_app) -> list:
    rules = list(flask_app.url_map.iter_rules())
    paths = {path for path, _ in PUBLIC_ROUTES}
    surface = [(rule.rule, rule.endpoint, sorted(rule.methods), rule.strict_slashes)
               for rule in rules if rule.rule in paths]
    assert surface == [(path, endpoint, ['GET', 'HEAD', 'OPTIONS'], True)
                       for path, endpoint in PUBLIC_ROUTES], surface
    order = [rule.endpoint for rule in rules]
    for first, endpoints, last in (
        ('coop_demo_action', PUBLIC_ROUTES[:3], 'api_minigame_suika_state'),
        ('api_minigame_suika_leaderboard', PUBLIC_ROUTES[3:], 'api_leisure_ticket_status'),
    ):
        indexes = [order.index(name) for name in (first, *(ep for _, ep in endpoints), last)]
        assert indexes == sorted(indexes), (first, endpoints, last)
    return surface


def public_headers(response) -> dict:
    headers = {key: response.headers[key] for key in (
        'Content-Security-Policy', 'Content-Encoding', 'Vary', 'Strict-Transport-Security',
        'X-Content-Type-Options', 'X-Frame-Options', 'Referrer-Policy', 'Permissions-Policy',
    ) if key in response.headers}
    policy = headers['Content-Security-Policy']
    nonces = re.findall(r"'nonce-([A-Za-z0-9_-]+)'", policy)
    assert len(nonces) == 2 and len(set(nonces)) == 1, 'missing or inconsistent host CSP nonce'
    if response.mimetype == 'text/html' and response.request.method == 'GET' and response.status_code == 200:
        inline = re.findall(r'nonce="([^"]*)"', response.get_data(as_text=True))
        assert inline and set(inline) == set(nonces), 'HTML/CSP nonce mismatch'
    headers['Content-Security-Policy'] = policy.replace(f"'nonce-{nonces[0]}'", "'nonce-<per-request>'")
    assert headers['Strict-Transport-Security'] == 'max-age=31536000; includeSubDomains'
    cookies = []
    for cookie in response.headers.getlist('Set-Cookie'):
        pair, sep, attrs = cookie.partition(';')
        name, equals, value = pair.partition('=')
        assert equals, 'invalid Set-Cookie name/value'
        attrs = re.sub(r'(?i)\bExpires=[^;]*', 'Expires=<clock>', attrs)
        cookies.append(name + '=' + ('<value>' if value else '') + sep + attrs)
    headers['Set-Cookie'] = cookies
    return headers


def sample(app, db, fixture: dict) -> dict:
    started = datetime.now(timezone.utc)
    users = fixture['users']
    a, b = users
    http = {}
    anon = app.app.test_client()
    ce = app.app.test_client()
    sk = app.app.test_client()
    for name in ('2048', 'suika'):
        assert name in app.minigame_registry.MINIGAMES

    def observe(label, response, *, url, status=200, anchors=(), public=False):
        assert label not in http
        assert response.status_code == status, (label, response.status_code, response.get_data(as_text=True)[:800])
        headers = {key: response.headers[key] for key in (
            'Content-Type', 'Cache-Control', 'Location', 'Service-Worker-Allowed',
        ) if key in response.headers}
        if public:
            headers.update(public_headers(response))
        if response.is_json:
            body = response.get_json()
            if url.startswith('/api/minigame/history'):
                for row in body['records']:
                    if row['status'] == 'closed' and row['play_mode'] == 'ticket':
                        row['updated_at'] = real_sql_clock(row['updated_at'], started)
        else:
            content = response.get_data(as_text=True)
            for anchor in anchors:
                assert anchor in content, (label, anchor)
            if response.mimetype == 'text/html':
                # Request-specific CSP nonce; do not erase output order, markup, or URLs.
                content = re.sub(r'nonce="[A-Za-z0-9_\-+/=]+"', 'nonce="<per-request>"', content)
                body_bytes = content.encode('utf-8')
            else:
                body_bytes = response.get_data()
            body = {'body_sha256': hashlib.sha256(body_bytes).hexdigest()}
        http[label] = {'status': status, 'headers': headers, 'body': body}
        return body

    def request(label, client, url, *, payload=None, status=200, anchors=(), public=False):
        # Same origin and scheme throughout; real Flask Secure-cookie sessions. No network.
        response = (client.get(url, base_url=BASE) if payload is None else
                    client.post(url, base_url=BASE, headers={'Origin': BASE}, json=payload))
        return observe(label, response, url=url, status=status, anchors=anchors, public=public)

    def worker_script(name):
        scope = f'/minigame/{name}'
        url = scope + '/sw.js'
        label = f'{name} service worker'
        get = anon.get(url, base_url=BASE)
        observe(label, get, url=url, public=True)
        assert get.mimetype == 'application/javascript'
        assert get.get_data() == (Path(app.app.static_folder) / f'minigame-{name}' / 'sw.js').read_bytes()
        etag, modified = get.headers['ETag'], get.headers['Last-Modified']
        assert etag and modified
        head = anon.head(url, base_url=BASE)
        observe(label + ' HEAD', head, url=url, public=True)
        assert not head.get_data() and head.mimetype == get.mimetype
        for key in ('Content-Length', 'ETag', 'Last-Modified'):
            assert head.headers[key] == get.headers[key], key
        options = anon.options(url, base_url=BASE)
        observe(label + ' OPTIONS', options, url=url, public=True)
        allow = sorted(method.strip() for value in options.headers.getlist('Allow') for method in value.split(','))
        assert allow == ['GET', 'HEAD', 'OPTIONS'], allow
        http[label + ' OPTIONS']['headers']['Allow'] = allow
        unchanged = anon.get(url, base_url=BASE, headers={'If-None-Match': etag})
        observe(label + ' 304', unchanged, url=url, status=304, public=True)
        assert unchanged.headers['ETag'] == etag and not unchanged.get_data()
        for response in (get, head, unchanged):
            assert response.headers['Service-Worker-Allowed'] == scope
            assert response.headers['Cache-Control'] == 'no-cache'

    prefix = '/api/minigame'
    ticket = '/api/leisure/ticket'
    with logical_inputs(app, db, seed=False) as clock:
        request('guest hub lobby return', anon, '/minigame?from=lobby', public=True,
                anchors=('href="/?enter_lobby=1"', '/minigame/2048?from=lobby', '/minigame/suika?from=lobby'))
        for name, tag in (('2048', 'mg-config'), ('suika', 'sk-config')):
            request(f'guest {name} page', anon, f'/minigame/{name}?from=lobby', public=True,
                    anchors=(f'id="{tag}"', 'href="/minigame?from=lobby"'))
            request(f'guest {name} save', anon, f'{prefix}/{name}/state', status=401)
            worker_script(name)
        for client, name, user in zip((ce, sk), NAMES, users, strict=True):
            logged_in = request(f'{name} login', client, '/api/auth/login', public=True,
                                payload={'username': name, 'password': PASSWORD})
            assert logged_in['success'] and logged_in['user']['id'] == user, logged_in
            cookies = http[f'{name} login']['headers']['Set-Cookie']
            assert {cookie.split('=', 1)[0] for cookie in cookies} == {
                app.app.config['SESSION_COOKIE_NAME'], app.REMEMBER_COOKIE_NAME, 'gtn_device',
            }
            assert all({'Secure', 'HttpOnly', 'SameSite=Lax', 'Path=/'} <= set(c.split('; ')) for c in cookies)
        request('account hub lobby return', ce, '/minigame?from=lobby', public=True,
                anchors=('id="mh-ticket-bar"', 'id="mh-history"'))
        request('account 2048 page', ce, '/minigame/2048?from=lobby', public=True, anchors=(NAMES[0],))
        request('account suika page', sk, '/minigame/suika?from=lobby', public=True, anchors=(NAMES[1],))
        with patch.object(app, 'MINIGAME_2048_ENABLED', False):
            for path, _ in PUBLIC_ROUTES[:3]:
                request(f'disabled {path}', anon, path, status=503, public=True)
            for path, _ in PUBLIC_ROUTES[3:]:
                request(f'disabled but public {path}', anon, path, public=True)
        # Both arms must see old saves in the same imported SQLite snapshot before writes.
        old_ce = request('normal 2048 restored', ce, f'{prefix}/2048/state')
        assert old_ce['game']['game_uid'] == fixture['normal_ce']['game_uid']
        assert old_ce['board']['cells'] == fixture['normal_ce']['cells']
        assert old_ce['verified'] == fixture['normal_ce']['verified']
        versions = tuple(old_ce['rules'][key] for key in ('protocol_version', 'rules_version', 'save_version'))
        assert versions == (1, 2, 1), versions
        old_sk = request('normal suika restored', sk, f'{prefix}/suika/state')
        assert old_sk['game'] == fixture['normal_sk']
        assert old_sk['rules']['rules_version'] == 2 and old_sk['game']['save_version'] == 1
        history = request('old native history', ce, f'{prefix}/history')
        assert any(row['score'] == 999 and row['status'] == 'closed' for row in history['records'])
        before = durable(db, users, started)

        prefs = request('2048 preferences saved', ce, f'{prefix}/2048/prefs',
                        payload={'decline_invites': True, 'show_numbers': True})
        assert prefs['prefs'] == {'decline_invites': True, 'show_numbers': True}
        shared = request('shared invite preference', ce, f'{prefix}/prefs')
        assert shared['decline_invites'] is True
        denied = request('ticket required', ce, f'{prefix}/2048/restart', payload={'seed': 7}, status=403)
        assert denied['code'] == 'LEISURE_TICKET_REQUIRED'
        for name, client in (('2048', ce), ('suika', sk)):
            entry = request(f'{name} ticket entry', client, f'{ticket}/enter', payload={})
            assert entry['mode'] == 'ticket' and entry['tickets'] == 1 and entry['session']['remaining'] == 600, entry

        moves = fixture['ticket_ce']
        restart_ce = request('ticket 2048 restart', ce, f'{prefix}/2048/restart', payload={'seed': moves['seed']})
        ce_game = restart_ce['game']
        assert ce_game['play_mode'] == 'ticket' and ce_game['seed'] == moves['seed']
        ce_body = {'game_uid': ce_game['game_uid']}
        for start, end in ((0, 64), (64, 84)):
            clock.advance(45)
            expected = moves['snapshots'][str(end)]
            payload = {**ce_body, 'from_index': start, 'ops': moves['ops'][start:end],
                       'claimed_score': expected['score'], 'claimed_cells': expected['cells']}
            out_ce = request(f'2048 sync {end}', ce, f'{prefix}/2048/sync', payload=payload)
            assert out_ce['status'] == 'ok' and out_ce['op_index'] == end and out_ce['applied'] == end - start
            assert {key: out_ce[key] for key in expected} == expected
        ce_score = out_ce['score']
        repeated = request('2048 sync acknowledged overlap', ce, f'{prefix}/2048/sync', payload=payload)
        assert repeated['applied'] == 0 and repeated['score'] == ce_score and repeated['op_index'] == 84
        reload = request('ticket 2048 save checkpoint and tail', ce, f'{prefix}/2048/state')
        assert reload['game']['checkpoint_index'] == 64 and reload['game']['op_index'] == 84
        assert {key: reload['board'][key] for key in expected} == expected

        restart_sk = request('ticket suika restart', sk, f'{prefix}/suika/restart', payload={'seed': SUIKA_SEED})
        sk_game = restart_sk['game']
        assert sk_game['play_mode'] == 'ticket' and sk_game['seed'] == SUIKA_SEED
        for start, end in ((0, 8), (8, 16), (16, 24)):
            clock.advance(17)
            out_sk = request(f'suika sync {end}', sk, f'{prefix}/suika/sync',
                             payload=suika_payload(sk_game['game_uid'], start, end))
            assert out_sk['status'] == 'ok' and out_sk['verified'] is True, out_sk
            score, tier = SUIKA_STEPS[end]
            assert (out_sk['game']['drop_index'], out_sk['game']['score'], out_sk['game']['max_tier']) == (end, score, tier)
        sk_score = out_sk['game']['score']
        reload = request('ticket suika save reload', sk, f'{prefix}/suika/state')
        assert reload['game']['drops'] == DROPS and reload['game']['score'] == sk_score
        for name, client in (('2048', ce), ('suika', sk)):
            heartbeat = request(f'{name} active heartbeat', client, f'{prefix}/heartbeat', payload={})
            assert heartbeat['active'] and 0 < heartbeat['remaining_seconds'] < 600
            paid = request(f'{name} force settle', client, f'{prefix}/exit', payload={})
            assert paid['settled'] is True and paid['ticket_remaining'] == 0, paid
            duplicate = request(f'{name} repeated exit', client, f'{prefix}/exit', payload={})
            assert duplicate['settled'] is False and duplicate['ticket_remaining'] == 0, duplicate
            stopped = request(f'{name} idle heartbeat', client, f'{prefix}/heartbeat', payload={})
            assert stopped['active'] is False and stopped['remaining_seconds'] is None

        # The two games share ledger and leaderboard tables but not score rows.
        # One second beyond the last verified_at to enter the rolling cutoff, which is exclusive.
        clock.advance(2)
        for game, client, key, user, normal_id, timed_id in (
            ('2048', ce, 'leaderboard', a, fixture['normal_ce_id'], ce_game['game_id']),
            ('suika', sk, 'table', b, fixture['normal_sk']['game_id'], sk_game['game_id']),
        ):
            for window, game_id in (('14d', normal_id), ('timed', timed_id)):
                response = request(f'{game} leaderboard {window}', client, f'{prefix}/{game}/leaderboard?window={window}')
                items = response[key]['entries']
                assert [(row['user_id'], row['game_id']) for row in items] == [(user, game_id)], (game, window, items)
                assert response['me']['game_id'] == game_id
                expected_score = (fixture['normal_ce']['score'] if window == '14d' else ce_score) if game == '2048' else sk_score
                assert items[0]['score'] == expected_score, (game, window, items)
        ce_again = request('normal 2048 slot preserved', ce, f'{prefix}/2048/state')
        sk_again = request('normal suika slot preserved', sk, f'{prefix}/suika/state')
        assert ce_again['game'] == old_ce['game'] and ce_again['board'] == old_ce['board']
        assert sk_again['game'] == old_sk['game']
        expected_awards = {('2048', a, ce_game['game_id']): ce_score // 50,
                           ('suika', b, sk_game['game_id']): sk_score // 10}
        for (game, user, _), amount in expected_awards.items():
            hist = request(f'{game} own settled history', ce if user == a else sk, f'{prefix}/history')
            assert sum(row['play_mode'] == 'ticket' and row['game'] == game and row['status'] == 'closed'
                       and row['dew'] == amount for row in hist['records']) == 1, hist
            assert all(row['game'] == game for row in hist['records']), hist
        after = durable(db, users, started)

    expected_delta = {u: amount for (_, u, _), amount in expected_awards.items()}
    assert all(value > 0 for value in expected_delta.values())
    old_amounts = {user_id: (free, paid) for user_id, _, free, paid in before['balances']}
    for user_id, _, free, paid in after['balances']:
        assert (free, paid) == (old_amounts[user_id][0] + expected_delta[user_id], old_amounts[user_id][1])
    rows = [row for row in after['ledger'] if row['source_type'] in {'minigame_2048_gameover', 'minigame_suika_gameover'}]
    assert len(rows) == 2, rows
    rewards = after['tables']['minigame_2048_rewards']
    for (game, user, game_id), amount in expected_awards.items():
        key = f'gameover-{game}-{game_id}'
        assert [(row['user_id'], row['free_delta'], row['paid_delta']) for row in rows if row['source_id'] == key] == [(user, amount, 0)]
        assert [(row['user_id'], row['amount']) for row in rewards if row['period_key'] == key] == [(user, amount)]
    for table, game_id in (('minigame_2048_games', ce_game['game_id']), ('minigame_suika_games', sk_game['game_id'])):
        game = next(row for row in after['tables'][table] if row['id'] == game_id)
        assert game['status'] == 'closed' and game['play_mode'] == 'ticket' and game['closed_at'] == SQL_CLOCK, game
    old_id = fixture['old']['game_id']
    old_row = lambda snapshot: next(row for row in snapshot['tables']['minigame_2048_games'] if row['id'] == old_id)
    assert old_row(after) == old_row(before) and old_row(after)['rules_version'] == 1
    assert json.loads(old_row(after)['checkpoint_cells']) == fixture['old']['checkpoint_cells']
    return {'public_routes': public_routes(app.app), 'http': http,
            'before': before, 'after': after, 'outcomes': {
        'legacy_2048': {'rules': 1, 'cells': 16, 'retained_score': 999, 'current_board_excluded': True},
        'ticket_2048': {'game_id': ce_game['game_id'], 'checkpoint': 64, 'operations': 84,
                        'score': ce_score, 'dew': expected_delta[a]},
        'ticket_suika': {'game_id': sk_game['game_id'], 'drops': 24, 'score': sk_score,
                         'dew': expected_delta[b], 'browser_rules': 5, 'host_rules': 2},
        'settlement_ledger_rows': len(rows),
        'game_keys': sorted({row['game_key'] for row in after['tables']['minigame_2048_records']}),
    }}
