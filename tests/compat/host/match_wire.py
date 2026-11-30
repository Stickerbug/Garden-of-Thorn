"""Trace a legal 1v1 action/turn from two actual loopback Socket.IO clients."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack, redirect_stdout
from functools import wraps
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from compare import CANDIDATE, PIN, URL, check_oracle, configure, install_audit


LOG_FEATURE = 'GTN_CASUAL_1V1_LOG_ADAPTER'
WATCH = ('state_update', 'turn_timer_update', 'card_played', 'game_phase', 'action_rejected', 'server_error')
EXPECTED_BY_ACTION = {'play_card': ['turn_timer_update', 'card_played', 'state_update'],
                      'end_turn': ['turn_timer_update', 'state_update']}
ROUNDS, PLAYS_PER_ROOM, WARM_PER_ROOM = 6, 6, 2


def stable_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(stable_json(value).encode('utf-8')).hexdigest()


def distrib(values):
    values = sorted(values)
    if not values:
        return None
    return {'n': len(values), 'p50': round(statistics.median(values), 4),
            'p95': round(values[math.ceil(.95 * len(values)) - 1], 4),
            'p99': round(values[math.ceil(.99 * len(values)) - 1], 4)}


def normalize(name, data, port):
    # The bound TCP port is chosen by the OS; retain the key and verify its type/value.
    if name == 'game_phase' or (name == 'state_update' and 'instance_port' in data):
        assert data['instance_port'] == port, data.get('instance_port')
        return dict(data, instance_port='<bound-local-port>')
    return data


def instrument(stack, svc, engine_type, active):
    def timed(owner, name, key, belongs):
        original = getattr(owner, name)

        @wraps(original)
        def wrapped(obj, *args, **kwargs):
            current = active[0]
            if current is None or not belongs(current, obj):
                return original(obj, *args, **kwargs)
            # No mocking of behavior: record before/after, then return or raise unchanged.
            block = current['spans'].setdefault(key, [])
            begin = time.perf_counter_ns()
            try:
                return original(obj, *args, **kwargs)
            except Exception as exc:
                current.setdefault('errors', []).append((key, type(exc).__name__, str(exc)))
                raise
            finally:
                block.append((begin, time.perf_counter_ns()))

        stack.enter_context(patch.object(owner, name, wrapped))

    is_room = lambda trace, obj: obj is trace['room']
    is_engine = lambda trace, obj: obj is trace['room'].engine
    timed(svc, 'broadcast_game_state', 'broadcast_request', is_room)
    timed(svc, '_broadcast_game_state_now', 'broadcast', is_room)
    timed(svc, 'record_room_replay_action', 'replay', is_room)
    timed(engine_type, 'play_card', 'engine', is_engine)
    timed(engine_type, 'end_turn', 'engine', is_engine)


def make_room(svc, sids, index):
    import cards

    random.seed(7313 + index)
    cards._next_instance_id = index * 1000
    room = svc.GameRoom(970001 + index, sids, {'Leaf', 'Basic'}, mode='1v1')
    # Start from an active-turn fixture instead of automating lobby/draft/mulligan.
    # In particular, room response_pacing and the broadcast coalescing stay enabled.
    room.created_at = 1_700_000_000.0 + index
    room.engine.phase = 'action'
    room.engine.current_player = 0
    for player in room.engine.players:
        player.health = player.max_health = 100
        player.elixir = 10
        player.magic = 3
        player.hand = [cards.CardInstance('Leaf') for _ in range(4)]
        player.deck = [cards.CardInstance('Basic') for _ in range(16)]
    with svc._lock:
        # Use the same post-draw freeze as a normal casual match, with a
        # deterministic official-vanilla result and no community source.
        svc._apply_casual_room_loadout_locked(room, {'mod_source': 'official'}, ())
        assert room.match_mod_profile.get('loadout_hash')
        assert {'Leaf', 'Basic'} <= room.match_allowed_card_ids
        svc.rooms[room.room_id] = room
        for sid in sids:
            svc.players[sid].update(room_id=room.room_id, status='in_game')
    return room


def remove_room(svc, room, sids):
    with svc._lock:
        svc.rooms.pop(room.room_id, None)
        for sid in sids:
            if sid in svc.players:
                svc.players[sid].update(room_id=None, status='lobby')


def check_view(received, seat, room, svc):
    states = [data for _, name, data in received if name == 'state_update']
    assert len(states) == 1, (seat, [p[1] for p in received])
    state = states[0]
    me, them = room.engine.players[seat], room.engine.players[1 - seat]
    assert state['room_id'] == room.room_id and state['match_key'] == svc.room_match_key(room)
    assert state['your_id'] == seat and state['current_player'] == room.engine.current_player
    assert [c['instance_id'] for c in state['you']['hand']] == [c.instance_id for c in me.hand]
    assert state['opponent']['hand_count'] == len(them.hand)
    assert not state['opponent'].get('hand') and not state['opponent'].get('revealed_hand')
    assert state['log_start'] + len(state['log']) == state['log_total']
    return state


def check_views(packets, room, svc):
    for seat, received in enumerate(packets):
        assert 'instance_port' in check_view(received, seat, room, svc)


def run_local(svc, log_enabled):
    import eventlet
    from eventlet import wsgi
    from requests import Session
    import socketio

    for name in ('ensure_event_loop_watchdog_started', 'ensure_lobby_idle_cleanup_started',
                 'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started'):
        setattr(svc, name, lambda: None)
    listener = eventlet.listen(('127.0.0.1', 0))
    svc.GTN_PORT = port = listener.getsockname()[1]
    server = eventlet.spawn(wsgi.server, listener, svc.app, log_output=False)
    clients, sids = [], []
    inbox, login = [[], []], [None, None]
    active = [None]
    metrics = defaultdict(lambda: defaultdict(list))
    contracts = {}
    adapter_calls = []

    def until(predicate, label):
        deadline = time.monotonic() + 5
        while not predicate():
            assert time.monotonic() < deadline, (label, [[p[1] for p in i[-8:]] for i in inbox])
            eventlet.sleep(.001)

    def capture(seat, name):
        def callback(packet):
            inbox[seat].append((time.perf_counter_ns(), name, packet))
        return callback

    def logged(seat):
        def callback(packet):
            login[seat] = packet
        return callback

    def delivered(room, cursors):
        return (not room.state_broadcast_pending and all(any(p[1] == 'state_update' for p in inbox[i][pos:])
                                                          for i, pos in enumerate(cursors)))

    try:
        with ExitStack() as stack:
            for seat in range(2):
                http = stack.enter_context(Session())
                http.trust_env = False
                client = socketio.Client(request_timeout=4, reconnection=False, http_session=http)
                clients.append(client)
                for name in WATCH:
                    client.on(name, capture(seat, name))
                client.on('login_ok', logged(seat))
                client.connect(f'{URL}:{port}', transports=['websocket'], wait_timeout=4)
                stack.callback(client.disconnect)
                assert client.transport() == 'websocket'
                client.emit('login', {'nickname': f'WireProbe{seat + 1}', 'mode': '1v1'})
                until(lambda: login[seat] is not None, f'guest login seat {seat}')
                sids.append(login[seat]['sid'])
            assert len(set(sids)) == 2
            instrument(stack, svc, svc.GameEngine, active)
            adapter = getattr(svc, '_CASUAL_1V1_LOG_SLICE', None)
            assert (adapter is not None) == log_enabled
            if log_enabled:
                from gtn.transport.log_delivery import slice_state_log_for_recipient

                assert adapter is slice_state_log_for_recipient

                def counted(state, engine, key, *, force_full=False):
                    adapter_calls.append((key, force_full))
                    return adapter(state, engine, key, force_full=force_full)

                stack.enter_context(patch.object(svc, '_CASUAL_1V1_LOG_SLICE', counted))
            for index in range(ROUNDS):
                room = make_room(svc, sids, index)
                try:
                    offset = [len(box) for box in inbox]
                    svc.broadcast_game_state(room)
                    until(lambda: delivered(room, offset), 'initial full state')
                    check_views([box[pos:] for box, pos in zip(inbox, offset)], room, svc)
                    for i in range(PLAYS_PER_ROOM):
                        seat = room.engine.current_player
                        engine_player = room.engine.players[seat]
                        played = next(card for card in engine_player.hand if card.def_id == 'Leaf')
                        for command in ('play_card', 'end_turn'):
                            data = svc.room_event_context(room)
                            if command == 'play_card':
                                data.update(card_instance_id=played.instance_id, target_player_id=seat)
                            offset = [len(box) for box in inbox]
                            trace = {'room': room, 'spans': {}}
                            active[0] = trace
                            first_broadcast_sample = len(svc.SOCKET_BROADCAST_SAMPLES)
                            send_at = time.perf_counter_ns()
                            clients[seat].emit(command, data)
                            until(lambda: delivered(room, offset), command)
                            active[0] = None
                            packets = [box[pos:] for box, pos in zip(inbox, offset)]
                            check_views(packets, room, svc)
                            for recv in packets:
                                names = [p[1] for p in recv]
                                assert names == EXPECTED_BY_ACTION[command], (command, names)
                            if command == 'play_card':
                                assert all(c.instance_id != played.instance_id for c in engine_player.hand)
                                assert any(e.card_instance.instance_id == played.instance_id for e in engine_player.equipment)
                                assert room.engine.pending_response is None
                            else:
                                assert room.engine.current_player == 1 - seat
                            entry = [[(name, normalize(name, payload, port)) for _, name, payload in box] for box in packets]
                            contracts[f'{index:02d}/{i:02d}/{command}'] = entry
                            assert trace['spans'].keys() == {'engine', 'replay', 'broadcast_request', 'broadcast'}
                            assert all(len(span) == 1 for span in trace['spans'].values()), trace['spans']
                            action = svc.SOCKET_ACTION_SAMPLES[-1]
                            # Independent lobby broadcasts also write the global ring.
                            events = list(svc.SOCKET_BROADCAST_SAMPLES)[first_broadcast_sample:]
                            own = [event for event in events if event['room_id'] == room.room_id]
                            assert action['ok'] and action['event'] == command and action['room_id'] == room.room_id
                            assert len(own) == 1 and own[0]['recipients'] == 2, (
                                command, room.room_id, events, trace.get('errors'),
                            )
                            emitted = own[0]
                            if i >= WARM_PER_ROOM:
                                spans = {k: v[0] for k, v in trace['spans'].items()}
                                ns_ms = lambda value: value / 1e6
                                profile = {'handler_ms': action['duration_ms'], 'broadcast_ms': emitted['duration_ms'],
                                           'engine_ms': ns_ms(spans['engine'][1] - spans['engine'][0]),
                                           'replay_ms': ns_ms(spans['replay'][1] - spans['replay'][0]),
                                           'scheduled_to_worker_ms': ns_ms(spans['broadcast'][0] - spans['broadcast_request'][0]),
                                           'sender_received_ms': ns_ms(packets[seat][-1][0] - send_at),
                                           'peer_received_ms': ns_ms(packets[1 - seat][-1][0] - send_at),
                                           'sender_received_after_worker_ms': ns_ms(packets[seat][-1][0] - spans['broadcast'][1]),
                                           'peer_received_after_worker_ms': ns_ms(packets[1 - seat][-1][0] - spans['broadcast'][1]),
                                           'state_json_bytes_two_seats': sum(len(stable_json(box[-1][2]).encode('utf-8')) for box in packets)}
                                for key, value in profile.items():
                                    metrics[command][key].append(value)
                    # Exercise the ordinary in-room request from each guest in turn.
                    # This is not a reconnect or loss injection; expect the full current log window.
                    for seat in range(2):
                        offset = [len(box) for box in inbox]
                        before = len(svc.SOCKET_ACTION_SAMPLES)
                        clients[seat].emit('request_game_state', {})
                        until(lambda: len(svc.SOCKET_ACTION_SAMPLES) > before and any(
                            name == 'state_update' for _, name, _ in inbox[seat][offset[seat]:]
                        ), 'explicit state refresh')
                        received = inbox[seat][offset[seat]:]
                        assert [name for _, name, _ in received] == ['game_phase', 'state_update']
                        assert not inbox[1 - seat][offset[1 - seat]:], 'cross-seat refresh delivery'
                        copied = check_view(received, seat, room, svc)
                        assert ('instance_port' not in copied and copied['log_start'] == 0
                                and copied['log'] and copied['log'] == room.engine.log)
                        mark = svc.SOCKET_ACTION_SAMPLES[-1]
                        assert mark['event'] == 'request_game_state' and mark['ok'] and mark['room_id'] == room.room_id
                        contracts[f'{index:02d}/refresh/{seat}'] = [
                            (name, normalize(name, payload, port)) for _, name, payload in received
                        ]
                    replay = svc.room_replay_data(room)
                    assert [a['type'] for a in replay['actions']] == ['play_card', 'end_turn'] * PLAYS_PER_ROOM
                    assert not replay['truncated'] and replay['keyframes']
                    for key in ('actions', 'keyframes'):
                        for item in replay[key]:
                            assert type(item['t']) is int and item['t'] >= 0
                        replay[key] = [dict(item, t='<elapsed-replay-ms>') for item in replay[key]]
                    contracts[f'{index:02d}/replay'] = replay
                finally:
                    remove_room(svc, room, sids)
    finally:
        server.kill()
        listener.close()
    expected_keys = [(f'p:{sid}', False) for sid in sids] * (ROUNDS * (1 + 2 * PLAYS_PER_ROOM))
    assert adapter_calls == (expected_keys if log_enabled else []), len(adapter_calls)
    return {'contracts': contracts, 'counts': {'seats': len(sids), 'rooms': ROUNDS, 'played': ROUNDS * PLAYS_PER_ROOM,
                                               'turns': ROUNDS * PLAYS_PER_ROOM, 'refreshes': ROUNDS * 2},
            'log_adapter_calls': len(adapter_calls),
            'metrics': {command: {key: distrib(values) for key, values in m.items()} for command, m in metrics.items()}}


def worker(tree, base):
    from importlib.metadata import version

    base = base.resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    configure(base, False)
    os.environ['GTN_INSTANCE_ID'] = 'synthetic-loopback'
    install_audit(base)
    with redirect_stdout(sys.stderr):
        import eventlet

        eventlet.monkey_patch()
        import mod_loader

        # Asset URLs participate in the loadout digest. Let the real extractor
        # run in an empty, writable temp cache for every worker; do not fall
        # back based on either checkout's generated assets or permissions.
        mod_loader.STATIC_MOD_ASSET_DIR = str(base / 'mod-card-art')
        import app as svc
        import db

        assert Path(svc.__file__).resolve().parent == tree and svc.DB_AVAILABLE
        assert Path(db.DB_PATH).resolve().is_relative_to(base)
        assert any((base / 'mod-card-art').glob('*.svg')), 'asset extraction must use the temp cache'
        assert svc.socketio.async_mode == 'eventlet'
        result = run_local(svc, os.environ.get(LOG_FEATURE) == '1')
        result['coalesce_ms'] = svc.ROOM_STATE_BROADCAST_DELAY_SECONDS * 1000
        result['environment'] = {'python': sys.version.split()[0], 'eventlet': version('eventlet'),
                                 'python-socketio': version('python-socketio'), 'python-engineio': version('python-engineio'),
                                 'websocket-client': version('websocket-client')}
        print(stable_json(result), file=sys.__stdout__, flush=True)


def child(tree, *, log_enabled=False):
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    if log_enabled:
        env[LOG_FEATURE] = '1'
    with tempfile.TemporaryDirectory(prefix='gtn-match-wire-') as directory:
        proc = subprocess.run((sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(tree)),
                              cwd=directory, env=env, encoding='utf-8', capture_output=True, timeout=125, check=False)
    if proc.returncode:
        raise RuntimeError(f'{tree.name}: exit {proc.returncode}\n{proc.stderr[-12000:]}')
    return json.loads(proc.stdout)


def first_diff(a, b, path='contract'):
    if type(a) is type(b) and isinstance(a, dict):
        for key in sorted(a.keys() | b.keys()):
            if key not in a or key not in b:
                return f'{path}/{key} missing in one trace'
            if (difference := first_diff(a[key], b[key], f'{path}/{key}')) is not None:
                return difference
    elif type(a) is type(b) and isinstance(a, list):
        if len(a) != len(b):
            return f'{path} length: old={len(a)} new={len(b)}'
        for i, (x, y) in enumerate(zip(a, b)):
            if (difference := first_diff(x, y, f'{path}/{i}')) is not None:
                return difference
    elif type(a) is not type(b) or a != b:
        return f'{path}: old={repr(a)[:300]} new={repr(b)[:300]}'
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle', type=Path, default=CANDIDATE.parent / 'GTN-audit-source')
    parser.add_argument('--candidate', type=Path, default=CANDIDATE)
    parser.add_argument('--aa', action='store_true', help='also repeat the frozen oracle')
    parser.add_argument('--with-log-adapter', action='store_true', help='also compare opt-in candidate')
    args = parser.parse_args()
    old, new = args.oracle.resolve(), args.candidate.resolve()
    assert old != new, 'need separate worktrees'
    check_oracle(old)
    baseline = child(old)
    results = {'oracle': PIN, 'coalesce_ms': baseline['coalesce_ms'], 'environment': baseline['environment'],
               'counts': baseline['counts'], 'contract_sha256': digest(baseline['contracts']),
               'metrics_old': baseline['metrics']}
    variants = [('old_repeat', old, False)] if args.aa else []
    variants.append(('candidate', new, False))
    if args.with_log_adapter:
        variants.append(('candidate_log_adapter', new, True))
    for name, tree, log_enabled in variants:
        compare_to = child(tree, log_enabled=log_enabled)
        for key in ('coalesce_ms', 'environment', 'counts', 'contracts'):
            difference = first_diff(baseline[key], compare_to[key], key)
            assert difference is None, f'{name}: {difference}'
        results[f'metrics_{name}'] = compare_to['metrics']
        results[f'log_adapter_calls_{name}'] = compare_to['log_adapter_calls']
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        worker(Path(sys.argv[2]), Path.cwd())
    else:
        main()
