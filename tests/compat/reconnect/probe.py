"""Freeze same-account casual 1v1 recovery using verified loopback HTTPS/WSS."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'host'))
import match_wire as wire

OWNER = 'LoopbackOwner'
PASSWORD = 'Synthetic-Reconnect-Only-631!'
PEER = 'LoopbackPeer'
ROUNDS = 3
LOOPBACK = '127.0.0.1'
PHASE, STATE = 'game_phase', 'state_update'
OFFER, JOINED = 'reconnect_available', 'opponent_reconnected'
DISCONNECTED = 'opponent_disconnected'
WATCH = (*wire.WATCH, 'login_ok', 'login_fail', OFFER, JOINED, DISCONNECTED,
         'reconnect_timeout', 'account_session_replaced', 'kicked', 'response_request',
         'choice_request', 'v2_ui_request')
VARIANTS = {'oracle': ('oracle', False), 'candidate-default': ('candidate', False),
            'candidate-log': ('candidate', True), 'oracle-repeat': ('oracle', False)}


class TLSListener:
    """Keep the audited raw bind live; TLS only wraps each accepted connection."""

    def __init__(self, listener, context):
        self.listener, self.context = listener, context

    def __getattr__(self, name):
        return getattr(self.listener, name)

    def accept(self):
        sock, address = self.listener.accept()
        try:
            return self.context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), address
        except BaseException:
            sock.close()
            raise


@dataclass
class Peer:
    client: object
    events: list[tuple[int, str, dict]] = field(default_factory=list)
    cursor: int = 0
    sid: str = ''

    def watch(self, name):
        def record(data):
            self.events.append((time.perf_counter_ns(), name, data))
        self.client.on(name, record)


class Probe:
    def __init__(self, svc, port, sleep):
        self.svc, self.port, self.sleep = svc, port, sleep
        self.url = f'https://{LOOPBACK}:{port}'
        self.cert = str(Path.cwd() / 'ca.pem')
        self.metrics = defaultdict(list)
        self.events = {}
        self.log_rows = []

    def record(self, label, duration):
        assert duration >= 0, label
        self.metrics[label].append(duration / 1e6)

    def http(self, stack):
        from requests import Session

        http = stack.enter_context(Session())
        http.trust_env = False
        http.verify = self.cert
        assert not list(http.cookies)
        return http

    def auth(self, http, route):
        assert route in ('register', 'login')
        assert not list(http.cookies), 'always use an empty cookie jar before HTTP authentication'
        at = time.perf_counter_ns()
        reply = http.post(f'{self.url}/api/auth/{route}', json={'username': OWNER, 'password': PASSWORD},
                          headers={'Origin': self.url}, timeout=8, allow_redirects=False)
        assert reply.status_code == 200, (route, reply.status_code)
        data = reply.json()
        assert data.get('success') is True, route
        cookie, = [c for c in http.cookies if c.name == self.svc.app.config['SESSION_COOKIE_NAME']]
        assert cookie.secure and cookie.domain == LOOPBACK, 'the normal first-party Secure cookie is required'
        uid, player_id = self.identity(data['user'])
        return (uid, player_id), time.perf_counter_ns() - at

    @staticmethod
    def identity(user):
        assert user['username'] == OWNER
        assert type(user['id']) is int and user['id'] > 0
        assert isinstance(user['player_id'], str) and user['player_id']
        return user['id'], user['player_id']

    def open_socket(self, stack, http):
        import socketio

        endpoint = Peer(socketio.Client(request_timeout=8, reconnection=False, http_session=http,
                                       ssl_verify=True))
        for event in WATCH:
            endpoint.watch(event)
        at = time.perf_counter_ns()
        endpoint.client.connect(self.url, transports=['websocket'], wait_timeout=8)
        elapsed = time.perf_counter_ns() - at
        stack.callback(endpoint.client.disconnect)
        assert endpoint.client.transport() == 'websocket'
        return endpoint, elapsed

    def expect(self, label, *pairs, idle=None):
        # Never reset cursors to the end of a receive buffer between steps. Late
        # extra/wrong-seat watched packets then fail at the next checked step.
        deadline = time.monotonic() + 8
        while True:
            packets = [endpoint.events[endpoint.cursor:] for endpoint, _ in pairs]
            names = [tuple(name for _, name, _ in box) for box in packets]
            specs = [spec for _, spec in pairs]
            assert all(got == spec[:len(got)] for got, spec in zip(names, specs)), (label, names, specs)
            if names == specs and (idle is None or not idle.state_broadcast_pending):
                for (endpoint, _), box in zip(pairs, packets):
                    endpoint.cursor += len(box)
                return packets
            assert time.monotonic() < deadline, (label, names, specs)
            self.sleep(.003)

    def login(self, endpoint, nickname, *, account=None, peer=None, observed=None):
        data = {'nickname': nickname, 'mode': '1v1', 'match_mode': 'casual_1v1',
                'account_login': account is not None, 'beta_mode': False, 'mod_source': 'official'}
        if observed is not None:
            data.update({f'desired_{key}': str(observed[key])
                         for key in ('room_id', 'match_key', 'instance_id', 'instance_port')})
        sent = time.perf_counter_ns()
        endpoint.client.emit('login', data)
        spec = (OFFER, 'login_ok') if observed is not None else ('login_ok',)
        pairs = [(endpoint, spec)] + ([(peer, ())] if peer else [])
        first = self.expect('registered/guest login', *pairs)[0]
        success = first[-1][2]
        endpoint.sid = success['sid']
        assert endpoint.sid == endpoint.client.get_sid('/')
        assert success['instance_id'] == 'synthetic-loopback' and success['instance_port'] == self.port
        assert success['match_mode'] == 'casual_1v1' and success['authenticated'] is (account is not None)
        assert success['nickname'] == (OWNER if account else nickname)
        assert success['status'] == ('reconnecting' if observed else 'lobby')
        if account is not None:
            assert self.identity(success['user']) == account
        if observed is not None:
            self.record('socket_login_to_offer_ms', first[0][0] - sent)
        return first

    def save(self, key, groups, retired_sid=None):
        def canonical(name, data):
            if name == OFFER:
                assert data['old_sid'] == retired_sid
                return dict(data, old_sid='<disconnected-owner-sid>')
            if name == 'login_ok':
                return {field: data[field] for field in
                        ('authenticated', 'nickname', 'status', 'mode', 'match_type', 'match_mode', 'instance_id')}
            return wire.normalize(name, data, self.port)

        self.events[key] = [[[name, canonical(name, data)] for _, name, data in box] for box in groups]

    @staticmethod
    def check_stable(room):
        engine = room.engine
        assert engine.phase == 'action' and not engine.game_over
        assert not engine.pending_response and not engine.pending_choice and not getattr(engine, 'pending_v2_ui', None)
        assert not room.state_broadcast_pending

    def view(self, box, room, seat):
        state = wire.check_view(box, seat, room, self.svc)
        assert not state.get('pending_response') and not state.get('pending_choice') and not state.get('pending_v2_ui')
        assert state['phase'] == 'action' and not state['game_over']
        assert state['log_total'] == len(room.engine.log)
        assert state['log'] == room.engine.log[state['log_start']:]
        if room.engine.log:
            assert state['log_gen'] == int(getattr(room.engine, '_log_rewrite_generation', 0) or 0)
        return state

    def full(self, box, room, seat, before):
        phase = box[0][2]
        state = self.view(box, room, seat)
        assert phase['phase'] == 'action' and phase['room_id'] == state['room_id'] and phase['match_key'] == state['match_key']
        assert 'instance_port' not in state and phase['instance_port'] == self.port
        assert state['log_start'] == 0 and state['log'] and state['log'] == room.engine.log
        keys = ('room_id', 'match_key', 'your_id', 'your_name', 'opponent_name', 'you', 'opponent',
                'phase', 'current_player', 'round_num', 'log_gen', 'log_total')
        assert all(state.get(k) == before.get(k) for k in keys), [k for k in keys if state.get(k) != before.get(k)]
        return state

    def play(self, label, room, endpoints, states, command):
        actor = states[0]['current_player']
        payload = {key: states[actor][key] for key in ('room_id', 'match_key')}
        played = None
        if command == 'play_card':
            played = next(c for c in states[actor]['you']['hand'] if c['def_id'] == 'Leaf')
            payload.update(card_instance_id=played['instance_id'], target_player_id=actor)
        endpoints[actor].client.emit(command, payload)
        spec = tuple(wire.EXPECTED_BY_ACTION[command])
        groups = self.expect(label, *((endpoint, spec) for endpoint in endpoints), idle=room)
        self.check_stable(room)
        states = [self.view(box, room, seat) for seat, box in enumerate(groups)]
        if played is not None:
            assert room.engine.current_player == actor
            assert all(box[1][2]['has_response_window'] is False for box in groups)
            assert all(c['instance_id'] != played['instance_id'] for c in states[actor]['you']['hand'])
            assert any(eq.card_instance.instance_id == played['instance_id'] for eq in room.engine.players[actor].equipment)
        else:
            assert room.engine.current_player == 1 - actor
        self.save(label, groups)
        return states

    def receipts(self, room, expected):
        replay = self.svc.room_replay_data(room)
        rows = replay['actions']
        assert not replay['truncated']
        contract = [(a['type'], a['actor'], a['payload'].get('def_id', '')) for a in rows]
        assert contract == expected, (room.room_id, contract)
        assert all(type(row['t']) is int and row['t'] >= 0 for row in rows)
        return [(row['i'], row['seq'], *action) for row, action in zip(rows, contract)]

    def refresh(self, label, owner, peer, room, seat, before):
        start = time.perf_counter_ns()
        owner.client.emit('request_game_state', {})  # same body as the classic client
        groups = self.expect(label, (owner, (PHASE, STATE)), (peer, ()))
        self.full(groups[0], room, seat, before)
        self.record('owner_refresh_ms' if seat == 0 else 'peer_refresh_ms', groups[0][-1][0] - start)
        self.save(label, groups)

    def flow(self, index, account):
        svc = self.svc
        with ExitStack() as stack:
            old_http = self.http(stack)
            identity, _ = self.auth(old_http, 'login')
            assert identity == account
            old, _ = self.open_socket(stack, old_http)
            self.login(old, '', account=account)
            peer, _ = self.open_socket(stack, self.http(stack))
            self.login(peer, PEER, peer=old)
            endpoints = (old, peer)
            assert old.sid != peer.sid
            room = wire.make_room(svc, [old.sid, peer.sid], index)
            stack.callback(lambda: wire.remove_room(svc, room, list(room.player_sids)))
            stack.callback(svc._cancel_room_reconnect_timers, room)
            room.engine.player_names = [OWNER, PEER]
            svc.broadcast_game_state(room)
            opening = self.expect('opening', (old, (STATE,)), (peer, (STATE,)), idle=room)
            self.save(f'{index}/opening', opening)
            states = [self.view(box, room, seat) for seat, box in enumerate(opening)]
            expected = []
            for i, command in enumerate(('play_card', 'end_turn') * 2):
                expected.append((command, states[0]['current_player'], 'Leaf' if command == 'play_card' else ''))
                states = self.play(f'{index}/before/{i}', room, endpoints, states, command)
            pre = self.receipts(room, expected)
            assert len(pre) == 4 and room.engine.current_player == 0
            assert all(0 < s['log_start'] <= s['log_total'] for s in states), 'need a non-initial delta before recovery'
            previous_log = list(room.engine.log)
            self.check_stable(room)

            marked = time.perf_counter_ns()
            old.client.disconnect()  # close the actual WSS connection, not a handler mock
            left = self.expect('disconnect delivery', (old, ()), (peer, (DISCONNECTED,)))
            self.record('disconnect_to_peer_notice_ms', left[1][0][0] - marked)
            notice = left[1][0][2]
            assert notice['room_id'] == room.room_id and notice['match_key'] == states[0]['match_key']
            assert (notice['opponent_nickname'], notice['reconnect_timeout'], notice['disconnect_attempt'],
                    notice['wait_forever']) == (OWNER, 120, 1, False)
            self.save(f'{index}/disconnect', left)
            assert not old.client.connected and old.sid not in svc.players
            assert room.player_sids == [old.sid, peer.sid] and set(room.disconnected_players) == {old.sid}
            assert room.disconnected_players[old.sid]['user_id'] == account[0]
            assert room.disconnected_players[old.sid]['account_player_id'] == account[1]
            assert old.sid in room.reconnect_timers

            # Credentials are entered again as the same rightful owner. No cookies
            # from registration or the retired connection are copied or reused.
            http = self.http(stack)
            identity, duration = self.auth(http, 'login')
            assert identity == account
            self.record('fresh_http_login_ms', duration)
            returning, duration = self.open_socket(stack, http)
            self.record('fresh_websocket_connect_ms', duration)
            login = self.login(returning, '', account=account, peer=peer, observed=states[0])
            assert returning.sid not in (old.sid, peer.sid)
            offer = login[0][2]
            assert (offer['room_id'], offer['match_key'], offer['old_sid'], offer['opponent_nickname']) == (
                room.room_id, states[0]['match_key'], old.sid, PEER)
            self.save(f'{index}/offer', [login, []], retired_sid=old.sid)
            assert room.player_sids[0] == old.sid and room.engine.log == previous_log
            accepted = time.perf_counter_ns()
            returning.client.emit('reconnect_accept', {key: offer[key] for key in ('room_id', 'old_sid')})
            recovered = self.expect('reconnect delivery', (returning, (PHASE, STATE)), (peer, (JOINED,)), (old, ()))
            self.record('accept_to_owner_state_ms', recovered[0][-1][0] - accepted)
            self.record('disconnect_to_owner_state_ms', recovered[0][-1][0] - marked)
            assert recovered[1][0][2] == {}, 'the online peer gets the ordinary notice, not a private state'
            assert room.player_sids == [returning.sid, peer.sid] and svc.rooms[room.room_id] is room
            assert not room.disconnected_players and not room.reconnect_timers
            assert old.sid not in room.player_profiles and old.sid not in svc.players
            assert svc.players[returning.sid]['room_id'] == room.room_id and svc.players[returning.sid]['status'] == 'in_game'
            restored = self.full(recovered[0], room, 0, states[0])
            assert room.engine.log == previous_log and self.receipts(room, expected) == pre
            self.log_rows.append(len(restored['log']))
            self.save(f'{index}/reconnect', recovered)
            self.refresh(f'{index}/owner-refresh', returning, peer, room, 0, states[0])
            self.refresh(f'{index}/peer-refresh', peer, returning, room, 1, states[1])
            assert self.receipts(room, expected) == pre

            for i, command in enumerate(('play_card', 'end_turn')):
                expected.append((command, states[0]['current_player'], 'Leaf' if command == 'play_card' else ''))
                states = self.play(f'{index}/after/{i}', room, (returning, peer), states, command)
            post = self.receipts(room, expected)
            assert post[:4] == pre and len(post) == 6
            self.events[f'{index}/receipts'] = post
            self.sleep(.12)  # bounded quiet observation after both final states
            self.expect('no extra watched events', (old, ()), (returning, ()), (peer, ()))


def run_local(svc, log_enabled):
    import eventlet
    from eventlet.green import ssl
    from eventlet import wsgi

    assert svc.app.config['SESSION_COOKIE_SECURE'] is True
    assert (getattr(svc, '_CASUAL_1V1_LOG_SLICE', None) is not None) == log_enabled
    for name in ('ensure_event_loop_watchdog_started', 'ensure_lobby_idle_cleanup_started',
                 'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started'):
        setattr(svc, name, lambda: None)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain('server.pem', 'server-key.pem')
    listener = eventlet.listen((LOOPBACK, 0))
    svc.GTN_PORT = port = listener.getsockname()[1]
    # Eventlet infers the scheme from the listening socket, which stays raw
    # for the inherited audit hook. Every accepted socket above really is TLS.
    server = eventlet.spawn(wsgi.server, TLSListener(listener, context), svc.app, log_output=False,
                            environ={'wsgi.url_scheme': 'https', 'HTTPS': 'on'}, debug=False)
    probe = Probe(svc, port, eventlet.sleep)
    try:
        with ExitStack() as register:
            account, _ = probe.auth(probe.http(register), 'register')
        for index in range(ROUNDS):
            probe.flow(index, account)
    finally:
        server.kill()
        listener.close()
    return {'contract': probe.events, 'counts': {'rooms': ROUNDS, 'auth_relogins': ROUNDS, 'refreshes': ROUNDS * 2,
                                                'before_actions': ROUNDS * 4, 'after_actions': ROUNDS * 2},
            'recovered_log_rows': probe.log_rows, 'metrics': {key: wire.distrib(values) for key, values in probe.metrics.items()}}


def source(kind):
    candidate = wire.CANDIDATE.resolve()
    oracle = (candidate.parent / 'GTN-audit-source').resolve()
    assert candidate != oracle
    return oracle if kind == 'oracle' else candidate


def run_child(variant):
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    pwsh = shutil.which('pwsh')
    if pwsh is None:
        raise RuntimeError('PowerShell 7.4+ is required to issue a temporary test-only loopback certificate')
    with tempfile.TemporaryDirectory(prefix='gtn-reconnect-') as directory:
        cert = subprocess.run((pwsh, '-NoLogo', '-NoProfile', '-NonInteractive', '-File', str(HERE / 'loopback-cert.ps1'),
                               '-OutputDirectory', directory), cwd=directory, env=env, encoding='utf-8',
                              capture_output=True, timeout=30)
        if cert.returncode:
            raise RuntimeError(f'local TLS certificate helper: exit {cert.returncode}\n{cert.stderr[-4000:]}')
        args = (sys.executable, '-P', '-B', str(Path(__file__).resolve()), '--worker', variant)
        result = subprocess.run(args, cwd=directory, env=env, encoding='utf-8', capture_output=True, timeout=125)
    if result.returncode:
        raise RuntimeError(f'{variant}: exit {result.returncode}\n{result.stderr[-9000:]}')
    data = json.loads(result.stdout)
    assert data['coalesce_ms'] == 60.0
    return data


def main():
    if not __debug__:
        raise RuntimeError('This test requires assertions; do not use -O')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=VARIANTS, help='single-arm diagnostic; default compares all arms')
    parser.add_argument('--worker', choices=VARIANTS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        assert Path.cwd().name.startswith('gtn-reconnect-') and Path('ca.pem').is_file()
        assert wire.LOG_FEATURE not in os.environ
        kind, log_enabled = VARIANTS[args.worker]
        if log_enabled:
            os.environ[wire.LOG_FEATURE] = '1'
        with patch.object(wire, 'run_local', run_local):
            wire.worker(source(kind), Path.cwd())
        return
    oracle = source('oracle')
    with patch.dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0'):
        wire.check_oracle(oracle)
    base = None
    arms = {}
    for variant in (args.variant,) if args.variant else VARIANTS:
        result = run_child(variant)
        if base is None:
            base = result
        for key in ('contract', 'counts', 'environment', 'recovered_log_rows'):
            diff = wire.first_diff(base[key], result[key], key)
            assert diff is None, f'{variant}: {diff}'
        arms[variant] = {key: result[key] for key in ('metrics', 'coalesce_ms')}
    with patch.dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0'):
        wire.check_oracle(oracle)
    print(json.dumps({'oracle': wire.PIN, 'environment': base['environment'], 'counts': base['counts'],
                      'recovered_log_rows': base['recovered_log_rows'],
                      'contract_sha256': wire.digest(base['contract']), 'arms': arms}, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
