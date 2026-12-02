"""Compare legal replay HTTP responses; inject only test-owned dependency failures."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch
from zlib import decompress

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / 'host'))
from compare import PIN, check_oracle, configure, install_audit, load_replay_module, normalized_response

API = '/api/replays'
BASE_URL = 'https://127.0.0.1'
PASSWORD = 'LocalFixture-421!'
SENTINEL = 'synthetic replay dependency failure marker'


def seed(db, replay_core, anchor):
    accounts = []
    for name in ('ReplayOwner', 'ReplayPeer', 'ReplayOther'):
        user, error = db.create_user(name, PASSWORD)
        assert not error, error
        accounts.append(user)
    owner, peer, other = accounts

    def replay(first, age, prefix):
        ended = anchor - timedelta(days=age)
        summary = {
            'mode': '1v1', 'replay_prefix': prefix,
            'players': [first['username'], peer['username']],
            'player_ids': [first['id'], peer['id']],
            'winner_name': first['username'], 'winner_index': 0, 'rounds': 2,
            'started_at': (ended - timedelta(seconds=30)).isoformat().replace('+00:00', 'Z'),
            'ended_at': ended.isoformat().replace('+00:00', 'Z'),
            'duration_seconds': 30, 'mod_source': 'official',
            'replay': {
                'keyframes': [{'seq': 0, 't': 0, 'round': 1, 'state': {'round_num': 1}}],
                'actions': [{'seq': 1, 't': 30000, 'round': 2, 'type': 'game_over',
                             'state': {'round_num': 2, 'game_over': True}}],
            },
        }
        match_id = db.save_match_summary(summary)
        return f'{prefix}-{replay_core.save_replay_snapshot(match_id, summary)}'

    return owner, replay(other, 1, 'R'), replay(owner, 2, 'P'), replay(owner, 45, 'R')


def http_signature(response):
    result = normalized_response(response)

    def time_value(value):
        assert parsedate_to_datetime(value).tzinfo is not None, value
        return '<http-date>'

    for entry in result['headers']:
        key, value = entry
        if key in ('date', 'expires'):
            entry[1] = time_value(value)
        elif key == 'set-cookie':
            cookie, attributes = value.split(';', 1)
            payload, timestamp, signature = cookie.rsplit('.', 2)
            assert timestamp and signature
            attributes = re.sub(r'Expires=([^;]+)', lambda m: 'Expires=' + time_value(m[1]), attributes)
            entry[1] = f'{payload}.<signed-at>.<signature>;{attributes}'
    return result


def exercise(svc, db, replay_core, anchor, inject_failures):
    owner, newest, owned, aged = seed(db, replay_core, anchor)
    guest, member = svc.app.test_client(), svc.app.test_client()
    cases = {}

    def request(client, path, **kwargs):
        return client.open(path, base_url=BASE_URL, environ_overrides={'REMOTE_ADDR': '127.0.0.1'}, **kwargs)

    def check(key, client, path, status):
        response = request(client, path)
        assert response.status_code == status, (key, response.status_code, status)
        cases[key] = http_signature(response)
        return response

    def error(key, client, path, status, message):
        response = check(key, client, path, status)
        assert response.is_json and response.json == {'success': False, 'error': message}, key

    for suffix in ('', f'/{owned}', f'/{owned}/timeline', f'/{owned}/download'):
        error('guest' + suffix, guest, API + suffix, 401, 'unauthorized')

    login = request(member, '/api/auth/login', method='POST', json={
        'username': owner['username'], 'password': PASSWORD,
    })
    assert login.status_code == 200 and login.json.get('success') is True, 'synthetic login failed'

    for suffix in ('', '/timeline', '/download'):
        error('bad_ref' + suffix, member, f'{API}/not-a-replay-id{suffix}', 400, '回放 ID 格式无效')
        error('missing' + suffix, member, f'{API}/R-9999{suffix}', 404, '回放不存在')
        wrong_prefix = 'R-' + owned.split('-', 1)[1]
        error('prefix_mismatch' + suffix, member, f'{API}/{wrong_prefix}{suffix}', 404, '回放不存在')

    def listing(key, query, refs, offset=0, more=False):
        result = check(key, member, f'{API}?limit=1&{query}', 200).json
        assert result['success'] is True and [item['replay_ref'] for item in result['items']] == refs, key
        assert result['offset'] == offset and result['limit'] == 1, key
        assert result['next_offset'] == offset + len(refs) and result['has_more'] is more, key

    listing('mine_first', 'offset=0', [owned], more=True)
    listing('mine_second', 'offset=1', [aged], offset=1)
    listing('public_first', 'scope=public', [newest], more=True)
    listing('public_second', 'scope=public&offset=1', [owned], offset=1)
    listing('public_exact', f'scope=public&replay_id={owned}', [owned])
    listing('public_retention', f'scope=public&replay_id={aged}', [])

    detail = check('detail', member, f'{API}/{owned}', 200).json
    assert detail['success'] is True and detail['replay']['replay_ref'] == owned
    assert detail['replay']['players'] == [owner['username'], 'ReplayPeer']
    timeline_path = f'{API}/{owned}/timeline'
    full = check('timeline_full', member, timeline_path, 200).json
    assert full['success'] is True and full['replay']['replay_ref'] == owned
    assert len(full['timeline']) == full['total_frames'] == full['limit'] == 3  # setup, keyframe, action
    assert full['offset'] == 0 and full['has_more'] is False
    for offset in (0, 2):
        page = check(f'timeline_{offset}', member, f'{timeline_path}?offset={offset}&limit=1', 200).json
        assert page['success'] is True and page['replay'] == full['replay']
        assert page['timeline'] == full['timeline'][offset:offset + 1]
        assert page['total_frames'] == 3 and page['offset'] == offset and page['limit'] == 1
        assert page['has_more'] is (offset == 0)

    download = check('download', member, f'{API}/{owned}/download', 200)
    assert download.mimetype == 'application/vnd.gtn.replay'
    assert download.headers['Content-Disposition'] == f'attachment; filename=GTN-{owned}.gtnreplay'
    assert download.headers['Cache-Control'] == 'private, no-store'
    assert download.headers['X-Content-Type-Options'] == 'nosniff'
    payload = download.get_data()
    magic = replay_core.REPLAY_DOWNLOAD_MAGIC
    assert payload.startswith(magic)
    header_end = len(magic) + 4
    header_size = int.from_bytes(payload[len(magic):header_end], 'big')
    replay_bytes = decompress(payload[header_end + header_size:])
    assert download.headers['X-GTN-Replay-SHA256'] == sha256(replay_bytes).hexdigest()

    # Initial match IDs are already cached. Recheck current account IDs and retain
    # the name fallback only for old rows that have no positive account IDs.
    with db.get_db_connection() as conn:
        conn.executemany(
            '''
            UPDATE matches SET player_ids_json = ?
            WHERE id = (SELECT match_id FROM match_replays WHERE id = ?)
            ''',
            [(json.dumps([owner['id'] + 1]), replay_core.normalize_replay_id(owned)),
             ('[]', replay_core.normalize_replay_id(aged))],
        )
        conn.commit()
    refreshed_scope = check('mine_recheck_membership', member, f'{API}?limit=2', 200).json
    assert [item['replay_ref'] for item in refreshed_scope['items']] == [aged]
    assert refreshed_scope['next_offset'] == 2 and not refreshed_scope['has_more']

    fault_cases = []
    if inject_failures:
        for dependency, path in (
            ('list_replays', f'{API}?limit=1&offset=0'),
            ('replay_timeline', f'{timeline_path}?offset=0&limit=1'),
        ):
            # The same authorized requests already succeeded with the real dependency above.
            with patch.object(svc, dependency, side_effect=RuntimeError(SENTINEL)) as inner:
                response = request(member, path)
            inner.assert_called_once()
            assert response.status_code == 500 and response.mimetype == 'application/json', dependency
            assert SENTINEL.encode() not in response.get_data(), dependency
            assert all(SENTINEL not in value for _, value in response.headers), dependency
            assert response.json == {'success': False, 'error': '请稍后重试'}, dependency
            fault_cases.append(dependency)
    return {'legal': cases, 'faults': fault_cases}


def worker(tree, anchor, inject_failures):
    base = Path.cwd().resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    configure(base, enabled=False)
    install_audit(base)
    with redirect_stdout(sys.stderr):
        import app as svc
        import db

        replay_core = load_replay_module(tree)

        assert Path(svc.__file__).resolve() == tree / 'app.py'
        assert svc.DB_AVAILABLE and Path(db.DB_PATH).resolve() == base / 'synthetic.sqlite'
        result = exercise(svc, db, replay_core, datetime.fromisoformat(anchor), inject_failures)
    print(json.dumps(result, sort_keys=True))


def child(tree, anchor, inject_failures):
    runtime_env = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {k: v for k, v in os.environ.items() if k.upper() in runtime_env}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    with tempfile.TemporaryDirectory(prefix='gtn-replay-compat-') as directory:
        proc = subprocess.run(
            [sys.executable, '-B', str(HERE / 'compare.py'), '--worker', str(tree), anchor,
             '1' if inject_failures else '0'],
            cwd=directory, env=env, encoding='utf-8', capture_output=True, timeout=125,
        )
    if proc.returncode:
        raise RuntimeError(f'{tree.name}: exit {proc.returncode}\n{proc.stderr[-6000:]}')
    return json.loads(proc.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--legal-only', action='store_true', help='Skip test-only fault injection for baseline collection')
    args = parser.parse_args()
    oracle = (CANDIDATE.parent / 'GTN-audit-source').resolve()
    check_oracle(oracle)
    anchor = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    expected = child(oracle, anchor, False)
    candidate = child(CANDIDATE, anchor, not args.legal_only)
    assert expected['legal'].keys() == candidate['legal'].keys()
    for case, contract in expected['legal'].items():
        actual = candidate['legal'][case]
        assert contract == actual, (case, contract, actual)
    check_oracle(oracle)
    print(json.dumps({'oracle': PIN, 'identical_legal_cases': sorted(expected['legal']),
                      'candidate_faults': candidate['faults']}, indent=2))


if __name__ == '__main__':
    if len(sys.argv) == 5 and sys.argv[1] == '--worker':
        worker(Path(sys.argv[2]).resolve(), sys.argv[3], sys.argv[4] == '1')
    else:
        main()
