"""Compare isolated native/Python training through real loopback WebSockets."""
from pathlib import Path
from contextlib import ExitStack
import sys
import os
import time
import random
import json
import hashlib
import resource
import tempfile
import subprocess
from select import select
from statistics import median

PROBE = Path(__file__).resolve()
REPO = PROBE.parents[3]
ACTIONS = ('solo_start', 'solo_play_card', 'solo_resolve_choice', 'solo_undo', 'solo_redo')
CLIENTS_PER_HOST = 4
SESSIONS_PER_CLIENT_LIMIT = 8
WATCH = ('game_phase', 'solo_state', 'choice_request', 'action_rejected', 'server_error', 'disconnect')


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def worker_local(svc, _):
    import eventlet
    from eventlet import wsgi
    from requests import Session
    import socketio
    import cards
    from gtn.rules import pile_placement

    backend = os.environ.get('GTN_RUST_RULES') == '1'
    plan = pile_placement._native_opening_exchange
    assert (plan is not None) == backend
    count = 0
    if plan is not None:
        def counted(*args):
            nonlocal count
            count += 1
            return plan(*args)
        pile_placement._native_opening_exchange = counted

    for key in ('ensure_event_loop_watchdog_started', 'ensure_lobby_idle_cleanup_started',
                'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started'):
        setattr(svc, key, lambda: None)
    listener = eventlet.listen(('127.0.0.1', 0))
    svc.GTN_PORT = listener.getsockname()[1]
    server = eventlet.spawn(wsgi.server, listener, svc.app, log_output=False)
    inbox = []
    timings = {action: [] for action in (*ACTIONS, 'session')}
    samples = {}

    def capture(name):
        def observed(value=None):
            inbox.append((time.perf_counter_ns(), name, value))
        return observed

    def submit(client, event, payload, expected, contract, timed):
        offset = len(inbox)
        start = time.perf_counter_ns()
        client.emit(event, payload)
        while len(inbox) < offset + len(expected) and time.perf_counter_ns() - start < 5_000_000_000:
            eventlet.sleep(0.0003)
        received = inbox[offset:]
        assert [name for _, name, _ in received] == expected, (event, [row[1:] for row in received])
        if timed:
            timings[event].append((received[-1][0] - start) / 1e6)
        state = None
        for _, name, value in received:
            if name == 'solo_state':
                state = value
                value = dict(value, match_key='<local-training-session>')
            contract.append([name, value])
        return state

    def session(client, seed, timed):
        random.seed(1780 + seed)
        cards._next_instance_id = 10000 + seed * 1000
        before_calls = count
        contract = []
        start = time.perf_counter_ns()
        submit(client, 'solo_start', {'deck0': ['MagicGoggles', 'Basic', 'Rose'] + ['Basic'] * 47,
                                     'deck1': (['Rose', 'Bone', 'Basic'] * 17)[:50]},
               ['game_phase', 'solo_state'], contract, timed)
        engine = svc.solo_sessions[client.get_sid()]
        engine.players[0].magic = 10
        card = next(row for row in engine.players[0].hand if row.def_id == 'MagicGoggles')
        submit(client, 'solo_play_card', {'card_instance_id': card.instance_id, 'target_player_id': 1},
               ['solo_state', 'choice_request'], contract, timed)
        old = [row.instance_id for row in engine.players[1].deck]
        new = [old[-1], *old[:-1]]
        submit(client, 'solo_resolve_choice', {'choice': {'new_order': [old[-1], old[0], old[-1], max(old) + 100]}},
               ['solo_state'], contract, timed)
        assert engine.pending_choice is None and [row.instance_id for row in engine.players[1].deck] == new
        submit(client, 'solo_undo', {}, ['solo_state', 'choice_request'], contract, timed)
        assert engine.pending_choice['choice_type'] == 'reorder_deck'
        assert [row.instance_id for row in engine.players[1].deck] == old
        submit(client, 'solo_redo', {}, ['solo_state'], contract, timed)
        assert engine.pending_choice is None and [row.instance_id for row in engine.players[1].deck] == new
        if timed:
            timings['session'].append((time.perf_counter_ns() - start) / 1e6)
            samples[seed] = hashlib.sha256(encode([contract, random.getstate(), cards._next_instance_id]).encode()).hexdigest()
        assert count - before_calls == (2 if backend else 0), (count, before_calls)
        inbox.clear()

    try:
        with ExitStack() as stack:
            clients = []
            for _ in range(CLIENTS_PER_HOST):
                http = stack.enter_context(Session())
                http.trust_env = False
                client = socketio.Client(reconnection=False, request_timeout=5, http_session=http)
                for name in WATCH:
                    client.on(name, capture(name))
                client.connect(f'http://127.0.0.1:{svc.GTN_PORT}', transports=['websocket'], wait_timeout=5)
                assert client.transport() == 'websocket'
                stack.callback(client.disconnect)
                clients.append(client)
            session(clients[0], 300, False)
            print('BENCH_READY', file=sys.__stdout__, flush=True)
            assert sys.stdin.readline().strip() == 'run'
            started = time.perf_counter_ns()
            for index, seed in enumerate(range(int(sys.argv[2]), int(sys.argv[3]))):
                session(clients[index % len(clients)], seed, True)
            end = time.perf_counter_ns()
    finally:
        server.kill()
        listener.close()
    return {'started': started, 'end': end, 'samples': samples, 'timings': timings,
            'rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            'native_opening_calls_including_warmup': count}


def run_group(cpus, native, total):
    rows = total // len(cpus)
    workers = []
    try:
        for offset, cpu in enumerate(cpus):
            safe_names = {'PATH', 'LANG', 'LC_ALL', 'PYTHONPATH', 'TMPDIR'}
            env = {name: value for name, value in os.environ.items() if name in safe_names}
            env.update(GTN_RUST_RULES=str(int(native)), PYTHONHASHSEED='0', PYTHONNOUSERSITE='1')
            process = subprocess.Popen(['taskset', '-c', str(cpu), sys.executable, '-B', str(PROBE),
                                        'worker', str(offset * rows), str((offset + 1) * rows)],
                                       cwd=REPO, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True)
            workers.append(process)
        for process in workers:
            if not select([process.stdout], [], [], 20)[0]:
                raise TimeoutError('Isolated training host did not reach the benchmark barrier')
            ready = process.stdout.readline().strip()
            if ready != 'BENCH_READY':
                output, errors = process.communicate(timeout=15)
                raise RuntimeError((ready, output, errors[-5500:]))
        for process in workers:
            process.stdin.write('run\n')
            process.stdin.flush()
        replies = []
        for process in workers:
            output, errors = process.communicate(timeout=35)
            if process.returncode != 0:
                raise RuntimeError(errors[-5500:])
            replies.append(json.loads(output))
    finally:
        for process in workers:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
    times = (min(reply['started'] for reply in replies), max(reply['end'] for reply in replies))
    report = {}
    for event in (*ACTIONS, 'session'):
        values = sorted(value for reply in replies for value in reply['timings'][event])
        report[event] = [round(median(values), 3), round(values[(len(values)*95 + 99)//100 - 1], 3)]
    sessions = {seed: digest for reply in replies for seed, digest in reply['samples'].items()}
    assert len(sessions) == total
    return {'sessions_per_second': round(total * 1e9 / (times[1] - times[0]), 2), 'p50_p95_ms': report,
            'peak_rss_sum_mib': round(sum(reply['rss_kib'] for reply in replies) / 1024, 1),
            'calls': sum(reply['native_opening_calls_including_warmup'] for reply in replies),
            'digest': hashlib.sha256(encode(sessions).encode()).hexdigest()}


if sys.argv[1] == 'worker':
    if os.environ.get('GTN_RUST_RULES') == '1':
        import _gtn_rules
    sys.path.insert(0, str(REPO / 'tests/compat/host'))
    import match_wire
    match_wire.run_local = worker_local
    with tempfile.TemporaryDirectory(prefix='gtn-wire-178-') as folder:
        match_wire.worker(REPO, Path(folder))
else:
    total, groups = int(sys.argv[1]), int(sys.argv[2])
    counts = [int(row) for row in sys.argv[3:]]
    available = sorted(os.sched_getaffinity(0))
    if (
        total < 4 or groups < 1 or not counts
        or any(count not in (1, 4) or count > len(available) or total % count for count in counts)
        or total // min(counts) + 1 > CLIENTS_PER_HOST * SESSIONS_PER_CLIENT_LIMIT
    ):
        raise SystemExit('Use up to 31 balanced sessions per host and request one or four available CPUs.')
    for group in range(groups):
        for cpus in counts:
            pair = {}
            for native in ([False, True] if group % 2 == 0 else [True, False]):
                arm = 'rust' if native else 'python'
                pair[arm] = run_group(available[:cpus], native, total)
            assert pair['rust']['digest'] == pair['python']['digest'], pair
            print(encode(dict(group=group, workers=cpus, n=total, **pair)), flush=True)
