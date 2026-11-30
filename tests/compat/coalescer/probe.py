"""Compare 60 ms and opt-in 25 ms on legal synthetic 1v1 loopback traffic."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import wraps
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

HOST = Path(__file__).resolve().parents[1] / 'host'
sys.path.insert(0, str(HOST))
import match_wire as wire

DELAY_ENV = 'GTN_ROOM_STATE_BROADCAST_DELAY_SECONDS'
VARIANTS = {
    'oracle60': ('oracle', 60), 'candidate60': ('candidate', 60),
    'candidate25': ('candidate', 25), 'oracle60_repeat': ('oracle', 60),
}
WATCH = (*wire.WATCH, 'response_request', 'choice_request', 'v2_ui_request')
TIMER, STATE, PLAY, REQUEST = 'turn_timer_update', 'state_update', 'card_played', 'response_request'
SERIAL_ROOMS = 4
WARM, MEASURED = 1, 3


@dataclass
class Step:
    cursors: list[int]
    requests: list[int] = field(default_factory=list)
    workers: list[int] = field(default_factory=list)
    finishes: list[int] = field(default_factory=list)
    engine_settles: list[tuple[str, int | None, float, int, dict]] = field(default_factory=list)
    sent: tuple[float, int] | None = None


def packet_contract(name, data, port):
    data = wire.normalize(name, data, port)
    pending = data.get('pending_response') if name == STATE else None
    if isinstance(pending, dict):
        # Opening assertions inspect the real absolute fields and their durations.
        stamps = {'_created_at', 'forced_deadline', 'window_deadline'} & pending.keys()
        data = dict(data, pending_response={**pending, **dict.fromkeys(stamps, '<wall-time>')})
    return [name, data]


class Probe:
    def __init__(self, svc, port, sleep):
        self.svc, self.port, self.sleep = svc, port, sleep
        self.clients, self.sids = [], []
        self.inboxes = [[], [], [], []]
        self.logins = [None] * 4
        self.traces, self.engines = {}, {}
        self.contracts = {}
        self.metrics = defaultdict(lambda: defaultdict(list))
        self.overlaps = defaultdict(list)

    def until(self, predicate, label):
        deadline = time.monotonic() + 8
        while not predicate():
            assert time.monotonic() < deadline, (label, [[p[1] for p in box[-8:]] for box in self.inboxes])
            self.sleep(.001)

    def connect(self, stack):
        from requests import Session
        import socketio

        for index in range(4):
            http = stack.enter_context(Session())
            http.trust_env = False
            client = socketio.Client(request_timeout=4, reconnection=False, http_session=http)
            for event in WATCH:
                def capture(packet, *, label=event, seat=index):
                    self.inboxes[seat].append((time.perf_counter_ns(), label, packet))
                client.on(event, capture)

            def logged(packet, *, seat=index):
                self.logins[seat] = packet

            client.on('login_ok', logged)
            client.connect(f'{wire.URL}:{self.port}', transports=['websocket'], wait_timeout=4)
            stack.callback(client.disconnect)
            assert client.transport() == 'websocket'
            client.emit('login', {'nickname': f'TimingGuest{index + 1}', 'mode': '1v1'})
            self.until(lambda: self.logins[index] is not None, f'guest login {index}')
            self.sids.append(self.logins[index]['sid'])
            self.clients.append(client)
        assert len(set(self.sids)) == 4

    def instrument(self, stack):
        svc = self.svc

        @wraps(svc.broadcast_game_state)
        def request(room):
            if step := self.traces.get(room.room_id):
                step.requests.append(time.perf_counter_ns())
            return broadcast(room)

        @wraps(svc._broadcast_game_state_now)
        def worker(room, *args, **kwargs):
            step = self.traces.get(room.room_id)
            if step:
                step.workers.append(time.perf_counter_ns())
            try:
                return broadcast_now(room, *args, **kwargs)
            finally:
                if step:
                    step.finishes.append(time.perf_counter_ns())

        def settled(name):
            original = getattr(svc.GameEngine, name)

            @wraps(original)
            def record(engine, *args, **kwargs):
                step = self.traces.get(self.engines.get(id(engine)))
                at_wall, at_perf = time.time(), time.perf_counter_ns()
                result = original(engine, *args, **kwargs)
                if step and result.get('success'):
                    card_id = args[1] if name == 'handle_response' else None
                    step.engine_settles.append((name, card_id, at_wall, at_perf, result))
                return result

            stack.enter_context(patch.object(svc.GameEngine, name, record))

        broadcast, broadcast_now = svc.broadcast_game_state, svc._broadcast_game_state_now
        stack.enter_context(patch.object(svc, 'broadcast_game_state', request))
        stack.enter_context(patch.object(svc, '_broadcast_game_state_now', worker))
        settled('handle_response')
        settled('resolve_forced_response')

    def open(self, stack, index, pair, *, scenario=None):
        import cards

        seats = (pair * 2, pair * 2 + 1)
        sids = [self.sids[i] for i in seats]
        room = wire.make_room(self.svc, sids, index)
        stack.callback(wire.remove_room, self.svc, room, sids)
        self.engines[id(room.engine)] = room.room_id
        stack.callback(self.engines.pop, id(room.engine))
        stack.callback(self.traces.pop, room.room_id, None)
        assert room.engine.response_pacing is True
        if scenario:
            # Seed the action-phase hand, not a pending interaction. The ordinary
            # real handlers validate and play all cards; no clock is patched.
            room.engine.players[0].hand = [cards.CardInstance('Basic')]
            defender = 'Leaf' if scenario == 'privacy' else 'Bubble'
            assert {'Basic', defender} <= room.match_allowed_card_ids
            room.engine.players[1].hand = [cards.CardInstance(defender)]
        boxes = [self.inboxes[i] for i in seats]
        step = self.begin(room, boxes)
        self.svc.broadcast_game_state(room)
        states, _ = self.collect(room, boxes, step, f'{index}/initial', [[STATE], [STATE]])
        return room, seats, boxes, states

    def begin(self, room, boxes):
        step = Step([len(box) for box in boxes])
        assert not room.state_broadcast_pending
        self.traces[room.room_id] = step
        return step

    def emit(self, seat, event, observed, step, **data):
        data.update(room_id=observed['room_id'], match_key=observed['match_key'])
        step.sent = time.time(), time.perf_counter_ns()
        self.clients[seat].emit(event, data)

    def collect(self, room, boxes, step, key, expected):
        def drained():
            return (not room.state_broadcast_pending and all(
                any(packet[1] == STATE for packet in box[cursor:])
                for box, cursor in zip(boxes, step.cursors)
            ))
        self.until(drained, key)
        received = [box[pos:] for box, pos in zip(boxes, step.cursors)]
        names = [[name for _, name, _ in box] for box in received]
        assert names == expected, (key, names, expected)
        assert len(step.requests) == len(step.workers) == len(step.finishes) == 1, (key, step)
        assert step.requests[0] <= step.workers[0] <= step.finishes[0], (key, step)
        for box in received:
            assert all(data['room_id'] == room.room_id for _, _, data in box), key
        states = [wire.check_view(box, i, room, self.svc) for i, box in enumerate(received)]
        assert all(state['instance_port'] == self.port for state in states), key
        self.contracts[key] = [[packet_contract(name, data, self.port) for _, name, data in box] for box in received]
        return states, received

    def measure(self, label, step, packets, sender=0):
        now_ms = self.metrics[label]
        now_ms['enqueue_to_worker_ms'].append((step.workers[0] - step.requests[0]) / 1e6)
        now_ms['worker_ms'].append((step.finishes[0] - step.workers[0]) / 1e6)
        if step.sent:
            for who, seat in [('sender', sender), ('peer', 1 - sender)]:
                arrival = next(at for at, name, _ in packets[seat] if name == STATE)
                now_ms[f'{who}_state_ms'].append((arrival - step.sent[1]) / 1e6)

    def check_actions(self, room, expected):
        replay = self.svc.room_replay_data(room)
        actions = replay['actions']
        observed = [(a['type'], a['actor'], a['payload'].get('def_id', '')) for a in actions]
        assert observed == expected and not replay['truncated'], (room.room_id, observed)
        assert all(type(a['t']) is int and a['t'] >= 0 for a in actions), room.room_id
        self.contracts[f'{room.room_id}/action_receipts'] = [(a['i'], a['seq'], *item) for a, item in zip(actions, observed)]

    def ordinary(self, indices):
        paired = len(indices) == 2
        label = 'paired' if paired else 'serial'
        with ExitStack() as rooms:
            matches = [self.open(rooms, index, pair) for pair, index in enumerate(indices)]
            action_lists = [[] for _ in matches]
            for i in range(WARM + MEASURED):
                for event in ('play_card', 'end_turn'):
                    # In the paired case enqueue both normal commands before
                    # waiting for either room's resulting state.
                    pending = []
                    for room, seats, boxes, states in matches:
                        actor = states[0]['current_player']
                        assert room.engine.current_player == actor
                        step = self.begin(room, boxes)
                        card = next(c for c in states[actor]['you']['hand'] if c['def_id'] == 'Leaf') if event == 'play_card' else None
                        data = {'card_instance_id': card['instance_id'], 'target_player_id': actor} if card else {}
                        self.emit(seats[actor], event, states[actor], step, **data)
                        pending.append((step, actor, card))
                    for j, ((room, seats, boxes, _), (step, actor, card)) in enumerate(zip(matches, pending)):
                        spec = [TIMER, PLAY, STATE] if card else [TIMER, STATE]
                        key = f'{indices[j]}/{i}/{event}'
                        states, packets = self.collect(room, boxes, step, key, [spec, spec])
                        assert room.engine.pending_response is None
                        if card:
                            assert all(c['instance_id'] != card['instance_id'] for c in states[actor]['you']['hand'])
                            assert any(eq.card_instance.instance_id == card['instance_id'] for eq in room.engine.players[actor].equipment)
                            assert all(packet[1][2]['has_response_window'] is False for packet in packets)
                        else:
                            assert room.engine.current_player == 1 - actor
                        if i >= WARM:
                            self.measure(f'{label}/{event}', step, packets, actor)
                        matches[j] = room, seats, boxes, states
                        action_lists[j].append((event, actor, 'Leaf' if card else ''))
                    if paired:
                        steps = [record[0] for record in pending]
                        # Positive values prove real overlap of queue residence;
                        # simultaneous emits alone do not prove it.
                        ms = (min(t.workers[0] for t in steps) - max(t.requests[0] for t in steps)) / 1e6
                        self.overlaps[event].append(ms)
            for (room, _, _, _), actions in zip(matches, action_lists):
                self.check_actions(room, actions)

    def windows(self):
        # Each scenario gets its own opening and genuine settlement. Four
        # clients allow the two 2 s window cases to overlap on one host.
        for batch in (('privacy', 'early_counter'), ('expiry',)):
            with ExitStack() as rooms:
                trials = []
                for pair, kind in enumerate(batch):
                    index = {'privacy': 6, 'early_counter': 7, 'expiry': 8}[kind]
                    room, seats, boxes, states = self.open(rooms, index, pair, scenario=kind)
                    trials.append((kind, room, seats, boxes, states))
                opening, settled = {}, {}
                for kind, room, seats, boxes, states in trials:
                    step = opening[kind] = self.begin(room, boxes)
                    attack = states[0]['you']['hand'][0]
                    self.emit(seats[0], 'play_card', states[0], step,
                              card_instance_id=attack['instance_id'], target_player_id=1)
                for kind, room, seats, boxes, _ in trials:
                    spec = [[TIMER, PLAY, STATE], [TIMER, PLAY, STATE]]
                    if kind != 'privacy':
                        spec[1] = [TIMER, PLAY, REQUEST, STATE]
                    step = opening[kind]
                    states, packets = self.collect(room, boxes, step, f'{kind}/open', spec)
                    pending = room.engine.pending_response
                    privacy = kind == 'privacy'
                    assert pending and pending['forced_wait'] is privacy, kind
                    clock = 'forced_deadline' if privacy else 'window_deadline'
                    start = pending['_created_at']
                    duration = 2 if privacy else 5
                    assert step.sent and step.sent[0] <= start <= time.time(), (kind, start, step.sent)
                    assert math.isclose(pending[clock] - start, duration, rel_tol=0, abs_tol=.075), (kind, pending)
                    for seat, box in enumerate(packets):
                        assert box[0][2]['turn_timer_paused'] is True, kind
                        assert box[1][2]['has_response_window'] is True, kind
                        public = states[seat]['pending_response']
                        assert public['forced_wait'] is privacy and public['_created_at'] == start
                        assert public[clock] == pending[clock] and public['card']['def_id'] == 'Basic'
                    assert room.engine.players[1].health == 100 and len(room.engine.players[1].hand) == 1, kind
                    self.measure(f'{kind}/open', step, packets)
                    final = self.begin(room, boxes)
                    request = None
                    if not privacy:
                        request = packets[1][2][2]
                        offered = request['counter_cards']
                        defender_hand, = states[1]['you']['hand']
                        offered_card, = offered
                        assert offered_card['def_id'] == 'Bubble' and offered_card['instance_id'] == defender_hand['instance_id']
                        assert request['target_player_id'] == 1 and request['card']['def_id'] == 'Basic'
                    settled[kind] = final, start, request
                if 'early_counter' in settled:
                    _, _, seats, _, _ = next(trial for trial in trials if trial[0] == 'early_counter')
                    final, start, request = settled['early_counter']
                    self.sleep(.25)
                    self.emit(seats[1], 'response', request, final, card_instance_id=request['counter_cards'][0]['instance_id'])
                    assert .20 <= final.sent[0] - start < 1, final.sent[0] - start
                for kind, room, _, boxes, _ in trials:
                    final, start, request = settled[kind]
                    states, packets = self.collect(room, boxes, final, f'{kind}/settle', [[TIMER, STATE], [TIMER, STATE]])
                    assert all(box[0][2]['turn_timer_paused'] is False for box in packets), kind
                    assert all(s['pending_response'] is None for s in states), kind
                    assert room.engine.pending_response is None
                    ((method, card, settled_at, settled_perf, result),) = final.engine_settles
                    if kind == 'early_counter':
                        assert (method, card) == ('handle_response', request['counter_cards'][0]['instance_id'])
                        assert result.get('countered') and room.engine.players[1].health == 100
                        assert any(c.instance_id == card for c in room.engine.players[1].discard)
                        assert not states[1]['you']['hand']
                        receipts = [('play_card', 0, 'Basic'), ('response', 1, 'Bubble')]
                    else:
                        # The pinned scheduler first tries a server-driven pass
                        # even on forced_wait; resolve_forced_response is its fallback.
                        assert (method, card) == ('handle_response', None), (kind, method, card)
                        assert room.engine.players[1].health == 92 and len(states[1]['you']['hand']) == 1
                        receipts = [('play_card', 0, 'Basic')]
                    self.check_actions(room, receipts)
                    duration = 5 if kind == 'expiry' else 2
                    real_hold = settled_at - start
                    # Wall-clock jitter/slow host tolerance is not a product target.
                    assert duration - .035 <= real_hold <= duration + .60, (kind, real_hold)
                    self.measure(f'{kind}/settle', final, packets, 1)
                    timing = self.metrics[f'{kind}/settle']
                    timing['open_to_engine_settle_ms'].append(real_hold * 1000)
                    timing['open_send_to_both_final_states_ms'].append(
                        (max(box[-1][0] for box in packets) - opening[kind].sent[1]) / 1e6)
                    timing['engine_settle_to_both_final_states_ms'].append(
                        (max(box[-1][0] for box in packets) - settled_perf) / 1e6)
                    if final.sent:
                        timing['open_to_response_send_ms'].append((final.sent[0] - start) * 1000)


def run_local(svc, log_enabled):
    import eventlet
    from eventlet import wsgi

    assert not log_enabled and getattr(svc, '_CASUAL_1V1_LOG_SLICE', None) is None
    for name in ('ensure_event_loop_watchdog_started', 'ensure_lobby_idle_cleanup_started',
                 'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started'):
        setattr(svc, name, lambda: None)
    listener = eventlet.listen(('127.0.0.1', 0))
    svc.GTN_PORT = port = listener.getsockname()[1]
    server = eventlet.spawn(wsgi.server, listener, svc.app, log_output=False)
    try:
        with ExitStack() as stack:
            probe = Probe(svc, port, eventlet.sleep)
            probe.connect(stack)
            probe.instrument(stack)
            for i in range(SERIAL_ROOMS):
                probe.ordinary((i,))
            probe.ordinary((SERIAL_ROOMS, SERIAL_ROOMS + 1))
            probe.windows()
    finally:
        server.kill()
        listener.close()
    overlap = {name: {'pairs': len(samples), 'positive': sum(x > 0 for x in samples),
                      'max_ms': round(max(samples), 4)} for name, samples in probe.overlaps.items()}
    assert all(value['positive'] for value in overlap.values()), overlap
    counts = {'seats': len(probe.clients), 'ordinary_rooms': SERIAL_ROOMS + 2,
              'ordinary_plays': (SERIAL_ROOMS + 2) * (WARM + MEASURED),
              'ordinary_turns': (SERIAL_ROOMS + 2) * (WARM + MEASURED), 'paced_rooms': 3}
    return dict(contracts=probe.contracts, counts=counts, overlap=overlap, metrics={
        label: {measure: wire.distrib(values) for measure, values in data.items()}
        for label, data in probe.metrics.items()
    })


def source(kind):
    candidate = wire.CANDIDATE.resolve()
    oracle = (candidate.parent / 'GTN-audit-source').resolve()
    assert candidate != oracle
    return oracle if kind == 'oracle' else candidate


def child(variant):
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    with tempfile.TemporaryDirectory(prefix='gtn-coalescer-') as directory:
        args = (sys.executable, '-P', '-B', str(Path(__file__).resolve()), '--worker', variant)
        proc = subprocess.run(args, cwd=directory, env=env, encoding='utf-8', capture_output=True, timeout=90)
    if proc.returncode:
        raise RuntimeError(f'{variant}: exit {proc.returncode}\n{proc.stderr[-8000:]}')
    result = json.loads(proc.stdout)
    assert result['coalesce_ms'] == VARIANTS[variant][1], (variant, result['coalesce_ms'])
    return result


def main():
    if not __debug__:
        raise RuntimeError('This test requires assertions; do not use -O')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=VARIANTS, help='single-arm diagnostic; default runs all arms')
    parser.add_argument('--worker', choices=VARIANTS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        assert Path.cwd().name.startswith('gtn-coalescer-'), 'worker needs a private temp cwd'
        assert not os.environ.get(DELAY_ENV), 'do not inherit coalescer tuning'
        kind, expected = VARIANTS[args.worker]
        if expected == 25:
            os.environ[DELAY_ENV] = '0.025'
        with patch.object(wire, 'run_local', run_local):
            wire.worker(source(kind), Path.cwd())
        return
    oracle = source('oracle')
    with patch.dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0'):
        wire.check_oracle(oracle)
    arms = {}
    baseline = None
    for variant in (args.variant,) if args.variant else VARIANTS:
        result = child(variant)
        if baseline is None:
            baseline = result
        for key in ('environment', 'counts', 'contracts'):
            diff = wire.first_diff(baseline[key], result[key], key)
            assert diff is None, f'{variant}: {diff}'
        arms[variant] = {k: v for k, v in result.items() if k not in ('environment', 'counts', 'contracts')}
    with patch.dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0'):
        wire.check_oracle(oracle)
    print(json.dumps(dict(oracle=wire.PIN, environment=baseline['environment'], counts=baseline['counts'],
                          contract_sha256=wire.digest(baseline['contracts']), arms=arms), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
