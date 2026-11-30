"""Live arm; only called by the guarded, explicitly opted-in probe worker."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from functools import wraps
import time
from types import ModuleType
from unittest.mock import patch

from contract import (PHASE, PLAY, REQUEST, STATE, TIMER, WATCH, Packet, card_keys,
                      check_log_slice, check_open_projection, check_projection, packet_contract)
from fixture import SEATS, Start, make_start

SEEDS = (2, 5)
ROLES = ((0, 3), (3, 1))
NAMES = [f'TeamWire{seat + 1}' for seat in SEATS]
Cursor = tuple[list[int], int]


class LiveProbe:
    def __init__(self, svc: ModuleType, port: int, sleep: Callable[[float], None]):
        self.svc, self.port, self.sleep = svc, port, sleep
        self.clients = []
        self.sids: list[str] = []
        self.inbox: list[list[Packet]] = [[] for _ in SEATS]
        self.logins: dict[int, tuple[str, dict]] = {}
        self.emitted: list[tuple[str, str]] = []
        self.settles: list[tuple[int, int | None, float, bool]] = []
        self.legacy_log_calls: list[tuple[str, bool]] = []
        self.adapter_calls = 0
        self.start: Start | None = None

    def until(self, ready: Callable[[], bool], label: str) -> None:
        deadline = time.monotonic() + 8.0
        while not ready():
            assert time.monotonic() < deadline, (label, [[n for n, _ in box[-6:]] for box in self.inbox])
            self.sleep(.001)

    def connect(self, stack: ExitStack) -> None:
        from requests import Session
        import socketio

        for seat in SEATS:
            http = stack.enter_context(Session())
            http.trust_env = False
            client = socketio.Client(request_timeout=4, reconnection=False, http_session=http)
            for event in WATCH:
                def capture(data, *, label=event, index=seat):
                    assert isinstance(data, dict), (index, label, type(data))
                    self.inbox[index].append((label, data))

                client.on(event, capture)
            for event in ('login_ok', 'login_fail'):
                def login_result(data, *, label=event, index=seat):
                    self.logins[index] = label, data

                client.on(event, login_result)
            client.connect(f'http://127.0.0.1:{self.port}', transports=['websocket'], wait_timeout=4)
            stack.callback(client.disconnect)
            assert client.transport() == 'websocket'
            client.emit('login', {'nickname': NAMES[seat], 'mode': '2v2', 'match_mode': 'casual_2v2'})
            self.until(lambda: seat in self.logins, f'guest login {seat}')
            label, packet = self.logins[seat]
            assert label == 'login_ok', (seat, label, packet)
            assert packet['authenticated'] is False and packet['beta_mode'] is False
            assert (packet['mode'], packet['match_type'], packet['match_mode']) == ('2v2', 'casual', 'casual_2v2')
            self.sids.append(packet['sid'])
            self.clients.append(client)
        assert len(set(self.sids)) == 4 and not any(self.inbox), self.inbox

    def observe(self, stack: ExitStack, adapter: Callable | None) -> None:
        original_emit = self.svc.socketio.emit
        original_response = self.svc.GameEngine2v2.handle_response
        original_legacy = self.svc._slice_state_log_for_recipient

        @wraps(original_emit)
        def tap_emit(event, data=None, *args, **kwargs):
            if self.start is not None and event in WATCH:
                self.emitted.append((event, kwargs.get('to') or kwargs.get('room')))
            return original_emit(event, data, *args, **kwargs)

        @wraps(original_response)
        def tap_response(engine, seat, card_id):
            if self.start is None or engine is not self.start.room.engine:
                return original_response(engine, seat, card_id)
            at = time.time()
            result = original_response(engine, seat, card_id)
            self.settles.append((seat, card_id, at, bool(result.get('success'))))
            return result

        @wraps(original_legacy)
        def tap_legacy(state, engine, key, *, force_full=False):
            if self.start is not None and engine is self.start.room.engine:
                self.legacy_log_calls.append((key, force_full))
            return original_legacy(state, engine, key, force_full=force_full)

        stack.enter_context(patch.object(self.svc.socketio, 'emit', tap_emit))
        stack.enter_context(patch.object(self.svc.GameEngine2v2, 'handle_response', tap_response))
        stack.enter_context(patch.object(self.svc, '_slice_state_log_for_recipient', tap_legacy))
        if adapter is not None:
            @wraps(adapter)
            def tap_adapter(*args, **kwargs):
                self.adapter_calls += 1
                return adapter(*args, **kwargs)

            stack.enter_context(patch.object(self.svc, '_CASUAL_1V1_LOG_SLICE', tap_adapter))

    def cursor(self) -> Cursor:
        return [len(box) for box in self.inbox], len(self.emitted)

    def collect(self, start: Start, stage: str, cursor: Cursor, expected: list[list[str]],
                *, broadcast: bool) -> list[list[Packet]]:
        boxes, emissions = cursor
        room = start.room

        def drained() -> bool:
            require = zip(self.inbox, boxes, expected)
            return (not broadcast or not room.state_broadcast_pending) and all(
                len(box) >= offset + len(names) for box, offset, names in require)

        self.until(drained, stage)
        if not broadcast:
            # Give the other connected clients a chance to consume any stray packet.
            # The separate actual emit tap also proves the exact recipient set.
            self.sleep(.05)
        actual = [box[offset:] for box, offset in zip(self.inbox, boxes)]
        assert [[name for name, _ in box] for box in actual] == expected, (stage, actual)
        directed = self.emitted[emissions:]
        assert all(sid in self.sids for _, sid in directed), (stage, directed)
        assert [[event for event, target in directed if target == sid] for sid in self.sids] == expected, (stage, directed)
        for box in actual:
            for name, data in box:
                assert data['room_id'] == room.room_id, (stage, name)
                if name != PLAY:
                    assert data['match_key'] == self.svc.room_match_key(room), (stage, name)
        return actual

    def state(self, start: Start, seat: int, box: list[Packet], log_start: int, *,
              direct: bool = False) -> dict:
        state = next(data for name, data in box if name == STATE)
        assert state['your_id'] == seat and state['your_name'] == NAMES[seat]
        assert state['teammate_name'] == NAMES[seat ^ 1]
        assert state['opponent_names'] == [NAMES[enemy] for enemy in state['enemy_ids']]
        if direct:
            assert 'instance_port' not in state
        else:
            assert state['instance_port'] == self.port
        check_projection(state, start, seat)
        check_log_slice(state, start, log_start)
        return state

    def command(self, seat: int, event: str, observed: dict, **data) -> float:
        payload = {**data, 'room_id': observed['room_id'], 'match_key': observed['match_key']}
        at = time.time()
        self.clients[seat].emit(event, payload)
        return at

    @staticmethod
    def replay(start: Start) -> list[list]:
        rows = start.room._replay_actions
        assert len(rows) == 2, rows
        actual = [[r['type'], r['actor'], r['payload']['def_id'], r['payload']['card_instance_id']] for r in rows]
        assert actual == [['play_card', start.attacker, 'Basic', start.attack_id],
                          ['response', start.defender, 'Bubble', start.counter_id]], actual
        assert rows[0]['payload']['target_player_id'] == start.defender
        assert [r['i'] for r in rows] == [0, 1] and 0 < rows[0]['seq'] < rows[1]['seq']
        return [[*entry, row['i'], row['seq'], row['phase'], row['round'], row['current_player']]
                for entry, row in zip(actual, rows)]

    def flow(self, index: int, seed: int) -> tuple[dict, dict]:
        start = make_start(self.svc, self.sids, NAMES, index, seed)
        room, attacker, defender = start.room, start.attacker, start.defender
        assert (attacker, defender) == ROLES[index], (seed, attacker, defender)
        self.start = start
        with self.svc._lock:
            self.svc.rooms[room.room_id] = room
            for seat, sid in enumerate(self.sids):
                player = self.svc.players[sid]
                assert player['nickname'] == NAMES[seat] and not player['is_registered_user']
                assert player['mode'] == '2v2' and player['match_mode'] == 'casual_2v2'
                player.update(room_id=room.room_id, status='in_game')
                room.store_player_profile(sid, seat, player)
                self.svc.socketio.server.enter_room(sid, room.room_id, namespace='/')
                assert self.svc.room_player_session_is_current(room, sid)
        try:
            return self.actions(start, seed)
        finally:
            self.start = None
            with self.svc._lock:
                self.svc.rooms.pop(room.room_id)
                for sid in self.sids:
                    self.svc.socketio.server.leave_room(sid, room.room_id, namespace='/')
                    self.svc.players[sid].update(room_id=None, status='lobby')

    def actions(self, start: Start, seed: int) -> tuple[dict, dict]:
        room, attacker, defender = start.room, start.attacker, start.defender
        steps: dict[str, list] = {}
        logs, settle_count = len(self.legacy_log_calls), len(self.settles)
        initial = self.cursor()
        player = room.engine.players[defender]
        hp, elixir = player.health, player.elixir

        def remember(stage: str, packets: list[list[Packet]], *, open_window: bool = False) -> None:
            steps[stage] = [[packet_contract(p, self.port, open_window=open_window) for p in box] for box in packets]

        self.svc.broadcast_game_state(room)
        packets = self.collect(start, 'initial', initial, [[STATE] for _ in SEATS], broadcast=True)
        states = [self.state(start, seat, box, 0) for seat, box in enumerate(packets)]
        assert all(s['pending_response'] is None and s['turn_timer_paused'] is False for s in states)
        assert all(card_keys(s['teammate']['deck']) != card_keys(states[s['teammate_id']]['you']['deck']) for s in states)
        remember('initial', packets)
        previous = (states[0]['log_total'], states[0]['log_gen'])

        def tail_offset() -> int:
            current_gen = int(getattr(room.engine, '_log_rewrite_generation', 0) or 0)
            return previous[0] if previous[1] == current_gen else 0

        opening = self.cursor()
        own = states[attacker]
        attack_id = next(c['instance_id'] for c in own['you']['hand'] if c['def_id'] == 'Basic')
        assert attack_id == start.attack_id and defender in own['enemy_ids']
        sent = self.command(attacker, 'play_card', own, card_instance_id=attack_id, target_player_id=defender)
        wanted = [[TIMER, PLAY, REQUEST, STATE] if seat == defender else [TIMER, PLAY, STATE] for seat in SEATS]
        packets = self.collect(start, 'opening', opening, wanted, broadcast=True)
        states = [self.state(start, seat, box, tail_offset()) for seat, box in enumerate(packets)]
        assert len(self.settles) == settle_count
        previous = (states[0]['log_total'], states[0]['log_gen'])
        opened, deadline = set(), set()
        for seat, (box, state) in enumerate(zip(packets, states)):
            timer, play = box[0][1], box[1][1]
            assert timer['turn_timer_paused'] is True and state['turn_timer_paused'] is True
            assert (play['actor_id'], play['target_id'], play['has_response_window']) == (attacker, defender, True)
            assert card_keys([play['card']]) == [(attack_id, 'Basic')]
            pending = check_open_projection(state, start, seat)
            opened.add(pending['_created_at'])
            deadline.add(pending['window_deadline'])
        assert len(opened) == len(deadline) == 1
        created = opened.pop()
        assert sent - .035 <= created <= time.time() and 4.925 <= deadline.pop() - created <= 5.075
        request = packets[defender][2][1]
        assert (request['player_id'], request['target_player_id']) == (attacker, defender)
        assert card_keys([request['card']]) == [(attack_id, 'Basic')]
        assert card_keys(request['counter_cards']) == card_keys(states[defender]['pending_response']['counter_cards'])
        assert all(c['responder_id'] == defender for c in request['counter_cards'])
        counter_id = next(c['instance_id'] for c in request['counter_cards'] if c['def_id'] == 'Bubble')
        assert counter_id == start.counter_id
        remember('opening', packets, open_window=True)

        self.sleep(.25)
        closing = self.cursor()
        response_at = self.command(defender, 'response', request, card_instance_id=counter_id)
        assert .15 <= response_at - created < 1.50, (seed, response_at - created)
        packets = self.collect(start, 'settled', closing, [[TIMER, STATE] for _ in SEATS], broadcast=True)
        states = [self.state(start, seat, box, tail_offset()) for seat, box in enumerate(packets)]
        assert len(self.settles) == settle_count + 1 and len(room.engine.log) > previous[0]
        seat, card_id, resolved, success = self.settles[-1]
        assert (seat, card_id, success) == (defender, counter_id, True)
        assert 1.965 <= resolved - created <= 2.60, (seed, resolved - created)
        assert room.engine.pending_response is None and player.elixir == elixir - 2 and player.health == hp
        assert player.find_hand_card(counter_id) is None and any(c.instance_id == counter_id for c in player.discard)
        assert all(s['pending_response'] is None and s['turn_timer_paused'] is False for s in states)
        assert all(box[0][1]['turn_timer_paused'] is False for box in packets)
        remember('settled', packets)

        for seat in SEATS:
            refill = self.cursor()
            self.clients[seat].emit('request_game_state', {})
            expected = [[PHASE, STATE] if i == seat else [] for i in SEATS]
            packets = self.collect(start, f'refill {seat}', refill, expected, broadcast=False)
            phase = packets[seat][0][1]
            assert (phase['phase'], phase['mode'], phase['match_type'], phase['match_mode']) == (
                'action', '2v2', 'casual', 'casual_2v2')
            assert phase['instance_port'] == self.port
            state = self.state(start, seat, packets[seat], 0, direct=True)
            assert state['pending_response'] is None and state['turn_timer_paused'] is False
            remember(f'refill_{seat}', packets)

        assert self.legacy_log_calls[logs:] == ([(f'p:{sid}', False) for sid in self.sids] * 3
                                                + [(f'p:{sid}', True) for sid in self.sids])
        assert len(self.emitted) - initial[1] == 33
        assert [len(box) - offset for box, offset in zip(self.inbox, initial[0])] == [
            9 if seat == defender else 8 for seat in SEATS]
        assert self.adapter_calls == 0
        return {'seed': seed, 'roles': [attacker, defender], 'steps': steps, 'replay': self.replay(start)}, {
            'seed': seed, 'retained_log_rows': len(room.engine.log),
            'response_submit_ms': round((response_at - created) * 1000, 2),
            'response_resolve_ms': round((resolved - created) * 1000, 2),
        }


def run_local(svc: ModuleType, log_enabled: bool) -> dict:
    import eventlet
    from eventlet import wsgi

    adapter = getattr(svc, '_CASUAL_1V1_LOG_SLICE', None)
    assert callable(adapter) if log_enabled else adapter is None
    with ExitStack() as stack:
        for name in ('ensure_event_loop_watchdog_started', 'ensure_lobby_idle_cleanup_started',
                     'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started'):
            stack.enter_context(patch.object(svc, name, lambda: None))
        # A real native response deadline task and state coalescer continue to run.
        listener = eventlet.listen(('127.0.0.1', 0))
        stack.callback(listener.close)
        port = listener.getsockname()[1]
        stack.enter_context(patch.object(svc, 'GTN_PORT', port))
        server = eventlet.spawn(wsgi.server, listener, svc.app, log_output=False)
        stack.callback(server.kill)
        probe = LiveProbe(svc, port, eventlet.sleep)
        probe.connect(stack)
        probe.observe(stack, adapter)
        combined = [probe.flow(index, seed) for index, seed in enumerate(SEEDS)]
    contracts, timing = zip(*combined)
    return {'contracts': list(contracts), 'timing': list(timing), 'feature_active': log_enabled,
            'adapter_calls': probe.adapter_calls, 'legacy_log_calls': len(probe.legacy_log_calls),
            'counts': {'guests': 4, 'rooms': 2, 'plays': 2, 'responses': 2, 'direct_refills': 8,
                       'packets': sum(map(len, probe.inbox))}}
