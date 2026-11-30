"""Exercise legal same-room follow-ups while another 1v1 room broadcasts.

The input sends only ordinary accepted actions. This is not a capacity test and
never changes the default delay. A raw grouping difference is a reason to hold,
not an alternative definition of protocol compatibility.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from functools import partial
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Explicit local sibling under -P.
from probe import DELAY_ENV, PLAY, STATE, TIMER, VARIANTS, Probe, packet_contract, source, wire

FAST, STAGGERED = 'fast', 'staggered'
GAP_NS = 44_000_000
ROUNDS_PER_PAIR = 4
PACKETS_BY_GROUP = {
    'merged': [TIMER, PLAY, TIMER, STATE, STATE],
    'split': [TIMER, PLAY, STATE, TIMER, STATE],
}


def full_view(previous, states, port):
    """Reconstruct the complete log without changing any non-log state fields."""
    log = previous['log']
    assert previous['log_start'] == 0  # This fixture is smaller than the server/browser log caps.
    generation = previous.get('log_gen', 0)  # Empty opening frames omit this optional field.
    for state in states:
        start, current = state['log_start'], state['log_gen']
        assert (current == generation and 0 <= start <= len(log)) or start == 0
        log = log[:start] + state['log']
        assert len(log) == state['log_total']
        generation = current
    result = dict(states[-1], log_start=0, log=log)
    return wire.normalize(STATE, result, port)


def card_from(state):
    return next(card['instance_id'] for card in state['you']['hand'] if card['def_id'] == 'Leaf')


class Mix(Probe):
    def __init__(self, svc, port, sleep):
        super().__init__(svc, port, sleep)
        self.final = {}
        self.groups = defaultdict(Counter)

    def prepare(self, match):
        room, seats, boxes, states = match
        actor = states[0]['current_player']
        assert actor == room.engine.current_player
        step = self.begin(room, boxes)
        card = card_from(states[actor])
        self.emit(seats[actor], 'play_card', states[actor], step,
                  card_instance_id=card, target_player_id=actor)
        return step, actor, card

    def follow_up(self, match, tag, label):
        room, seats, boxes, states = match
        step, actor, _ = tag
        self.until(lambda: bool(step.requests), f'{label}/first accepted action')
        target = step.requests[0] + (GAP_NS if label == STAGGERED else 0)
        while (remaining := target - time.perf_counter_ns()) > 0:
            self.sleep(remaining / 1e9)
        stamp = time.perf_counter_ns()
        self.clients[seats[actor]].emit('end_turn', {
            'room_id': states[actor]['room_id'], 'match_key': states[actor]['match_key'],
        })
        return stamp

    def collect_mix(self, match, primary, adjacent, key, label, sent_end):
        room, seats, boxes, previous = match
        step, actor, card = primary
        self.until(lambda: not room.state_broadcast_pending and len(step.requests) == 2 and all(
            len(box) >= cursor + 5 for box, cursor in zip(boxes, step.cursors)
        ), f'{key}/two broadcasts')
        expected_flip = 1 - actor
        assert room.engine.current_player == expected_flip and room.engine.pending_response is None
        assert len(step.workers) == len(step.finishes) == 2
        assert step.requests[0] < step.requests[1]
        assert all(a <= b for a, b in zip(step.workers, step.finishes))
        assert step.requests[0] <= step.workers[0] <= step.finishes[0] <= step.workers[1]
        assert step.requests[1] <= step.workers[1]
        received = [box[cursor:] for box, cursor in zip(boxes, step.cursors)]
        grouping = 'merged' if step.requests[1] < step.workers[0] else 'split'
        new_states = []
        for side, packets in enumerate(received):
            assert [name for _, name, _ in packets] == PACKETS_BY_GROUP[grouping], (key, side, grouping)
            assert all(payload['room_id'] == room.room_id for _, _, payload in packets), (key, side)
            assert [payload['current_player'] for _, name, payload in packets if name == TIMER] == [actor, expected_flip]
            _, _, played = next(packet for packet in packets if packet[1] == PLAY)
            assert played['actor_id'] == played['target_id'] == actor and played['has_response_window'] is False
            recorded = [packet for packet in packets if packet[1] == STATE]
            assert [payload['current_player'] for _, _, payload in recorded] == [
                expected_flip if grouping == 'merged' else actor, expected_flip,
            ]
            assert all(payload['match_key'] == self.svc.room_match_key(room) and payload['your_id'] == side
                       and not payload['opponent'].get('hand') and not payload['opponent'].get('revealed_hand')
                       and payload['instance_port'] == self.port for _, _, payload in recorded)
            final = wire.check_view(recorded[-1:], side, room, self.svc)
            rebuilt = full_view(previous[side], [packet[2] for packet in recorded], self.port)
            assert rebuilt['log'] == room.engine.log
            new_states.append(dict(final, log_start=0, log=rebuilt['log']))
        assert card not in [c['instance_id'] for c in new_states[actor]['you']['hand']]
        assert any(eq.card_instance.instance_id == card for eq in room.engine.players[actor].equipment)
        self.final[key] = [wire.normalize(STATE, data, self.port) for data in new_states]
        self.contracts[key] = [[packet_contract(name, payload, self.port) for _, name, payload in box] for box in received]
        self.groups[label][grouping] += 1
        metrics = self.metrics[label]
        other = adjacent[0]
        assert len(other.requests) == len(other.workers) == 1
        overlap = min(step.workers[0], other.workers[0]) - max(step.requests[0], other.requests[0])
        for name, value in {
            'first_queue_ms': (step.workers[0] - step.requests[0]) / 1e6,
            'actual_enqueue_gap_ms': (step.requests[1] - step.requests[0]) / 1e6,
            'cross_room_queue_overlap_ms': overlap / 1e6,
            'end_send_to_both_final_states_ms': (max(box[-1][0] for box in received) - sent_end) / 1e6,
            'two_seat_state_json_bytes': sum(len(wire.stable_json(payload).encode('utf-8'))
                                             for box in received for _, name, payload in box if name == STATE),
        }.items():
            metrics[name].append(value)
        return room, seats, boxes, new_states

    def run_pairs(self, pairs):
        for index in range(pairs):
            with ExitStack() as rooms:
                first = self.open(rooms, 10 + 2 * index, 0)
                second = self.open(rooms, 11 + 2 * index, 1)
                first_actions, second_actions = [], []
                for i in range(ROUNDS_PER_PAIR):
                    # Balance both legal cadences across both active seats.
                    label = (FAST, STAGGERED, STAGGERED, FAST)[(i + index) % 4]
                    key = f'{index}/{i}/{label}'
                    main, side = self.prepare(first), self.prepare(second)
                    end_sent = self.follow_up(first, main, label)
                    actor = side[1]
                    states, _ = self.collect(second[0], second[2], side[0], key+'/other/play', [[TIMER, PLAY, STATE]] * 2)
                    first = self.collect_mix(first, main, side, key, label, end_sent)
                    second = second[0], second[1], second[2], states
                    finish = self.begin(second[0], second[2])
                    self.emit(second[1][actor], 'end_turn', states[actor], finish)
                    states, _ = self.collect(second[0], second[2], finish, key+'/other/end', [[TIMER, STATE]] * 2)
                    second = second[0], second[1], second[2], states
                    first_actions.extend([('play_card', main[1], 'Leaf'), ('end_turn', main[1], '')])
                    second_actions.extend([('play_card', actor, 'Leaf'), ('end_turn', actor, '')])
                for match, actions in ((first, first_actions), (second, second_actions)):
                    self.check_actions(match[0], actions)


def run_local(svc, log_enabled, *, pairs):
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
        with ExitStack() as resources:
            probe = Mix(svc, port, eventlet.sleep)
            probe.connect(resources)
            probe.instrument(resources)
            probe.run_pairs(pairs)
    finally:
        server.kill()
        listener.close()
    overlaps = {name: sum(v > 0 for v in samples['cross_room_queue_overlap_ms'])
                for name, samples in probe.metrics.items()}
    assert all(overlaps.values()), overlaps
    stable = {key: trace for key, trace in probe.contracts.items() if key not in probe.final}
    groups = {name: {group: counts[group] for group in PACKETS_BY_GROUP} for name, counts in probe.groups.items()}
    return {'contracts': {'stable': stable, 'final': probe.final, 'raw': probe.contracts},
            'counts': {'guest_sids': len(probe.sids), 'room_pairs': pairs,
                       'legal_actions': pairs * ROUNDS_PER_PAIR * 4, 'simultaneously_open_rooms': 2},
            'grouping': groups, 'overlapping_queues': overlaps,
            'metrics': {name: {stat: wire.distrib(values) for stat, values in samples.items()}
                        for name, samples in probe.metrics.items()}}


def child(variant, pairs):
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    with tempfile.TemporaryDirectory(prefix='gtn-coalescer-mix-') as directory:
        args = (sys.executable, '-P', '-B', str(Path(__file__).resolve()), '--worker', variant, '--pairs', str(pairs))
        proc = subprocess.run(args, cwd=directory, env=env, encoding='utf-8', capture_output=True, timeout=100)
    if proc.returncode:
        raise RuntimeError(f'{variant}: exit {proc.returncode}\n{proc.stderr[-8000:]}')
    result = json.loads(proc.stdout)
    assert result['coalesce_ms'] == VARIANTS[variant][1]
    return result


def main():
    if not __debug__:
        raise RuntimeError('This test requires assertions; do not use -O')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pairs', type=int, choices=range(1, 7), default=6)
    parser.add_argument('--variant', choices=VARIANTS, help='single-arm diagnostic')
    parser.add_argument('--worker', choices=VARIANTS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        assert Path.cwd().name.startswith('gtn-coalescer-mix-') and DELAY_ENV not in os.environ
        kind, delay = VARIANTS[args.worker]
        if delay == 25:
            os.environ[DELAY_ENV] = '0.025'
        with patch.object(wire, 'run_local', partial(run_local, pairs=args.pairs)):
            wire.worker(source(kind), Path.cwd())
        return
    raw_ref, baseline = None, None
    arms = {}
    variants = (args.variant,) if args.variant else ('oracle60', 'candidate60', 'candidate25', 'oracle60_repeat')
    with patch.dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0'):
        wire.check_oracle(source('oracle'))
        for variant in variants:
            result = child(variant, args.pairs)
            recorded = result.pop('contracts')
            if baseline is None:
                baseline = {'environment': result['environment'], 'counts': result['counts'],
                            'stable': recorded['stable'], 'final': recorded['final']}
                raw_ref = recorded['raw']
            for key in ('environment', 'counts', 'stable', 'final'):
                value = result[key] if key in result else recorded[key]
                diff = wire.first_diff(baseline[key], value, key)
                assert diff is None, f'{variant}: {diff}'
            differing = sorted(key for key, trace in recorded['raw'].items() if trace != raw_ref[key])
            arms[variant] = {**{key: value for key, value in result.items() if key not in ('environment', 'counts')},
                             'raw_sha256': wire.digest(recorded['raw']),
                             'different_raw_waves_vs_first_arm': differing}
        wire.check_oracle(source('oracle'))
    print(json.dumps(dict(oracle=wire.PIN, environment=baseline['environment'], counts=baseline['counts'],
                          settled_sha256=wire.digest((baseline['stable'], baseline['final'])), arms=arms),
                     ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
