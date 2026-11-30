"""Current Flask/Eventlet positive contract through a private, real TLS hop."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bridge import Bridge, IP  # noqa: E402


def load_reconnect_helpers():
    name = '_gtn_proxy_reconnect_fixture'
    spec = spec_from_file_location(name, HERE.parent / 'reconnect' / 'probe.py')
    assert spec is not None and spec.loader is not None
    helper = module_from_spec(spec)
    sys.modules[name] = helper
    spec.loader.exec_module(helper)
    return helper


reconnect = load_reconnect_helpers()
wire = reconnect.wire
ROUNDS = 3
KEEP = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}


def account_cookie_names(svc):
    # Normal registration and password login both issue the persistent device cookie.
    return {svc.app.config['SESSION_COOKIE_NAME'], svc.REMEMBER_COOKIE_NAME, 'gtn_device'}


class ProxyProbe(reconnect.Probe):
    def __init__(self, svc, backend_port, sleep, bridge):
        super().__init__(svc, backend_port, sleep)
        self.bridge = bridge
        self.url = bridge.origin  # Port retained in self.port is the actual application port.
        self.contract = {}

    def http(self, stack):
        http = super().http(stack)  # Only our temporary CA; trust_env=False and an empty cookie jar.
        http.headers.update({'Origin': self.url, **self.bridge.client_headers})
        return http

    def cookie_envelope(self, http):
        names = {cookie.name for cookie in http.cookies}
        assert names == account_cookie_names(self.svc), ('account cookie names', sorted(names))
        out = []
        for cookie in sorted(http.cookies, key=lambda c: c.name):
            assert cookie.secure and cookie.domain == IP and not cookie.domain_specified and cookie.path == '/'
            assert cookie.has_nonstandard_attr('HttpOnly') and cookie.get_nonstandard_attr('SameSite') == 'Lax'
            assert cookie.expires is not None, ('persistent account cookie', cookie.name)
            out.append({'name': cookie.name, 'secure': True, 'http_only': True, 'same_site': 'Lax',
                        'host_only': True, 'path': '/', 'persistent': cookie.expires is not None})
        return out

    def first_me(self, http, account, i):
        at = time.perf_counter_ns()
        reply = http.get(f'{self.url}/api/auth/me', timeout=8, allow_redirects=False)
        self.record('first_me_ms', time.perf_counter_ns() - at)
        assert reply.status_code == 200, ('first account lookup', reply.status_code)
        assert reply.headers['Content-Type'] == 'application/json'
        payload = reply.json()
        assert payload.keys() == {'authenticated', 'db_available', 'user'}
        assert payload['authenticated'] is True and payload['db_available'] is True
        user = payload['user']
        assert self.identity(user) == account and user['display_name'] == reconnect.OWNER
        self.contract[f'{i}/first_lookup'] = {
            'status': reply.status_code,
            'content_type': reply.headers['Content-Type'],
            'cache_control': reply.headers.get('Cache-Control'),
            'vary': reply.headers.get('Vary'),
            'authenticated': True, 'db_available': True,
            'user': dict(username=user['username'], display_name=user['display_name'],
                         id=user['id'], player_id='<same-login-persistent-id>', keys=sorted(user)),
            'cookie_envelope': self.cookie_envelope(http),
        }

    def open_socket(self, stack, http, label, *, account):
        import socketio
        from eventlet.green import ssl

        endpoint = reconnect.Peer(socketio.Client(
            request_timeout=8, reconnection=False, http_session=http, ssl_verify=True,
            websocket_extra_options={
                'origin': self.url,
                'sslopt': {'ca_certs': self.cert, 'cert_reqs': ssl.CERT_REQUIRED, 'check_hostname': True},
            },
        ))
        for event in reconnect.WATCH:
            endpoint.watch(event)
        first = len(self.bridge.exchanges)
        at = time.perf_counter_ns()
        endpoint.client.connect(self.url, headers=self.bridge.client_headers,
                                transports=['polling', 'websocket'], wait_timeout=8)
        self.record(f"{label.rsplit('/', 1)[-1]}_polling_to_wss_ms", time.perf_counter_ns() - at)
        stack.callback(endpoint.client.disconnect)
        again = self.bridge.exchanges[first:]
        assert [(e.route.kind, e.status) for e in again] == [('polling_open', 200), ('ws_upgrade', 101)]
        polling, upgrade = again
        engine_sid = endpoint.client.sid
        assert polling.opened_sid == engine_sid == upgrade.route.sid and not self.bridge.polls
        assert all(e.upstream_seen for e in again)
        assert all(v > 0 for v in upgrade.relayed.values()), 'no bidirectional WebSocket relay'
        assert endpoint.client.transport() == self.svc.socketio.server.eio.transport(engine_sid) == 'websocket'
        expected = account_cookie_names(self.svc) if account else set()
        assert set(polling.cookies) == set(upgrade.cookies) == expected
        self.contract[label] = {'polling_status': 200, 'upstream_upgrade_status': 101,
                                'same_engineio_session': True, 'transport': 'websocket',
                                'bidirectional': True, 'cookie_names': sorted(expected)}
        return endpoint

    def play_and_refresh(self, i, account):
        with ExitStack() as stack:
            owner_http = self.http(stack)
            identity, duration = self.auth(owner_http, 'login')
            assert identity == account
            self.record('password_login_ms', duration)
            self.cookie_envelope(owner_http)
            self.first_me(owner_http, account, i)
            owner = self.open_socket(stack, owner_http, f'{i}/owner', account=True)
            self.save(f'{i}/owner_login', [self.login(owner, '', account=account)])
            peer = self.open_socket(stack, self.http(stack), f'{i}/peer', account=False)
            self.save(f'{i}/peer_login', [self.login(peer, reconnect.PEER, peer=owner)])
            assert owner.sid != peer.sid
            room = wire.make_room(self.svc, [owner.sid, peer.sid], i)
            stack.callback(wire.remove_room, self.svc, room, [owner.sid, peer.sid])
            room.engine.player_names = [reconnect.OWNER, reconnect.PEER]
            self.svc.broadcast_game_state(room)
            opening = self.expect('opening', (owner, (reconnect.STATE,)), (peer, (reconnect.STATE,)), idle=room)
            self.save(f'{i}/opening', opening)
            state = [self.view(box, room, seat) for seat, box in enumerate(opening)]
            expected = []
            for j, command in enumerate(('play_card', 'end_turn') * 2):
                expected.append((command, state[0]['current_player'], 'Leaf' if command == 'play_card' else ''))
                state = self.play(f'{i}/prepare/{j}', room, (owner, peer), state, command)
            assert all(0 < s['log_start'] <= s['log_total'] for s in state), 'need non-initial log delta'
            before = self.receipts(room, expected)
            self.refresh(f'{i}/owner_refresh', owner, peer, room, 0, state[0])
            self.refresh(f'{i}/peer_refresh', peer, owner, room, 1, state[1])
            assert self.receipts(room, expected) == before, 'refresh must not create replay actions'
            self.contract[f'{i}/full_log_rows'] = len(room.engine.log)
            self.sleep(0.080)  # Longer than the 60 ms normal coalescing delay; no ignored watched spillover.
            self.expect('no extra watched events', (owner, ()), (peer, ()))

    def result(self):
        expected = [('register', 200)] + ([('login', 200), ('first_me', 200), ('polling_open', 200),
                                           ('ws_upgrade', 101), ('polling_open', 200), ('ws_upgrade', 101)] * ROUNDS)
        assert [(e.route.kind, e.status) for e in self.bridge.exchanges] == expected
        assert all(e.upstream_seen for e in self.bridge.exchanges) and not self.bridge.polls
        assert not self.bridge.issues, self.bridge.issues
        return {
            'contract': {'http_and_transports': [
                {'kind': e.route.kind, 'method': e.method, 'status': e.status, 'tls': e.tls,
                 'paired_plain_upstream': e.upstream_seen, 'cookie_names': e.cookies}
                for e in self.bridge.exchanges], 'scenario': self.contract, 'packets': self.events},
            'counts': {'register': 1, 'password_logins': ROUNDS, 'first_lookups': ROUNDS,
                       'rooms': ROUNDS, 'polling_opens': ROUNDS * 2, 'upstream_101': ROUNDS * 2,
                       'targeted_full_refreshes': ROUNDS * 2, 'legal_preparation_actions': ROUNDS * 4},
            'timings_ms': {name: wire.distrib(values) for name, values in self.metrics.items()},
        }


def run_local(svc, log_enabled):
    import eventlet
    from eventlet import wsgi
    from eventlet.green import ssl

    assert not log_enabled and svc.app.config['SESSION_COOKIE_SECURE'] is True
    assert svc.app.config['TRUSTED_HOSTS'] == [IP] and svc.SOCKET_ALLOWED_ORIGINS is None
    assert svc.GTN_TRUSTED_PROXY_HOPS == 1 and svc.GTN_TRUSTED_PROXY_CIDRS == ('127.0.0.1/32',)
    for key in ('GTN_HTTP_ALLOWED_ORIGINS', 'GTN_SOCKET_ALLOWED_ORIGINS',
                'GTN_RELEASE_PUBLIC_URL', 'GTN_BETA_PUBLIC_URL', 'GTN_SESSION_COOKIE_SECURE'):
        assert key not in os.environ, key
    for name in ('ensure_event_loop_watchdog_started', 'ensure_lobby_idle_cleanup_started',
                 'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started'):
        setattr(svc, name, lambda: None)
    with ExitStack() as stack:
        upstream = stack.enter_context(eventlet.listen((IP, 0), backlog=8))
        svc.GTN_PORT = upstream.getsockname()[1]
        bridge = Bridge(upstream.getsockname(), Path.cwd(), account=(reconnect.OWNER, reconnect.PASSWORD),
                        cookies=account_cookie_names(svc))
        server = eventlet.spawn(wsgi.server, upstream, bridge.site(svc.app), log_output=False,
                                debug=False, socket_timeout=10, max_size=8)
        stack.callback(server.kill)
        stack.callback(bridge.close)
        bridge.start()
        probe = ProxyProbe(svc, svc.GTN_PORT, eventlet.sleep, bridge)
        try:
            with ExitStack() as register:
                http = probe.http(register)
                account, elapsed = probe.auth(http, 'register')
                probe.cookie_envelope(http)
                probe.record('register_ms', elapsed)
            for i in range(ROUNDS):
                probe.play_and_refresh(i, account)
        except BaseException:
            print('bridge witness:', [(e.route.kind, e.status, e.upstream_seen) for e in bridge.exchanges],
                  'issues:', bridge.issues, file=sys.stderr)
            raise
    out = probe.result()
    out['ssl'] = ssl.OPENSSL_VERSION
    return out


def source(arm):
    candidate = wire.CANDIDATE.resolve()
    oracle = (candidate.parent / 'GTN-audit-source').resolve()
    assert candidate != oracle
    return oracle if arm == 'oracle' else candidate


def fresh_env():
    env = {k: v for k, v in os.environ.items() if k.upper() in KEEP}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    return env


def child(arm):
    tree = source(arm)
    app = tree / 'app.py'
    digest = hashlib.sha256(app.read_bytes()).hexdigest()
    env = fresh_env()
    pwsh = shutil.which('pwsh', path=env.get('PATH'))
    if pwsh is None:
        raise RuntimeError('Existing PowerShell 7.4+ required; nothing is fetched or installed')
    with tempfile.TemporaryDirectory(prefix='gtn-reconnect-') as directory:
        prepare = subprocess.run((pwsh, '-NoLogo', '-NoProfile', '-NonInteractive', '-File',
                                  str(HERE.parent / 'reconnect' / 'loopback-cert.ps1'),
                                  '-OutputDirectory', directory), cwd=directory, env=env,
                                 capture_output=True, encoding='utf-8', timeout=30)
        if prepare.returncode:
            raise RuntimeError(f'local TLS helper exit {prepare.returncode}\n{prepare.stderr[-4000:]}')
        proc = subprocess.run((sys.executable, '-P', '-B', str(Path(__file__).resolve()), '--worker', arm),
                              cwd=directory, env=env, encoding='utf-8', capture_output=True, timeout=120)
        if proc.returncode:
            raise RuntimeError(f'{arm}: exit {proc.returncode}\n{proc.stderr[-14000:]}')
    assert hashlib.sha256(app.read_bytes()).hexdigest() == digest, 'app.py changed during arm'
    result = json.loads(proc.stdout)
    result['app_sha256'] = digest
    assert result['coalesce_ms'] == 60.0
    return result


def fingerprint(result):
    # JSON round-trips list values (not raw Python tuples); timings are not part of this digest.
    return wire.digest(result['contract'])


def summarize(result):
    return {**{k: v for k, v in result.items() if k != 'contract'}, 'contract_sha256': fingerprint(result)}


def same(first, other):
    assert first['counts'] == other['counts']
    difference = wire.first_diff(first['contract'], other['contract'])
    assert difference is None, difference
    assert fingerprint(first) == fingerprint(other)


def main():
    if not __debug__:
        raise RuntimeError('Assertions are required for this fixture; do not use -O')
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--stage', choices=('aa', 'ab'))
    mode.add_argument('--worker', choices=('oracle', 'candidate'), help=argparse.SUPPRESS)
    parser.add_argument('--expect-aa', help='contract SHA-256 emitted by a successful frozen A/A')
    args = parser.parse_args()
    if args.worker:
        arm_dir = Path.cwd()
        assert arm_dir.name.startswith('gtn-reconnect-') and all((arm_dir / name).is_file() for name in
                                                                 ('ca.pem', 'server.pem', 'server-key.pem'))
        assert not any(k.startswith('GTN_') for k in os.environ)
        os.environ.update(GTN_TRUSTED_PROXY_HOPS='1', GTN_TRUSTED_PROXY_CIDRS='127.0.0.1/32')
        with patch.object(wire, 'run_local', run_local):
            wire.worker(source(args.worker), arm_dir)
        return
    if args.stage == 'ab' and not re.fullmatch('[0-9a-f]{64}', args.expect_aa or ''):
        parser.error('--stage ab requires --expect-aa from a successful fixed A/A')
    if args.stage == 'aa' and args.expect_aa:
        parser.error('--expect-aa only applies to A/B')
    with patch.dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0'):
        wire.check_oracle(source('oracle'))
    first = child('oracle')
    print(json.dumps({'arm': 'oracle_first', **summarize(first)}, ensure_ascii=False, sort_keys=True), flush=True)
    if args.stage == 'ab':
        assert fingerprint(first) == args.expect_aa, 'current fixed contract differs from A/A gate'
        arm, label = 'candidate', 'candidate_default'
    else:
        arm, label = 'oracle', 'oracle_repeat'
    second = child(arm)
    print(json.dumps({'arm': label, **summarize(second)}, ensure_ascii=False, sort_keys=True), flush=True)
    same(first, second)
    print(f'{args.stage.upper()} PASS {fingerprint(first)}')


if __name__ == '__main__':
    main()
