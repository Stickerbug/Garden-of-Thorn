"""Old/new HTTP contracts and normal Socket.IO handshakes, on synthetic state only."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
from importlib import import_module
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
FEATURE = 'GTN_HTTP_TIMING'
CONTENT = '/api/maintenance/notice'
ASSET = '/static/js/card_compat.js'
URL = 'http://127.0.0.1'
EXPECTED_TIMING = re.compile(r'gtn_app;dur=[0-9]+(?:\.[0-9]+)?\Z')


def load_replay_module(tree: Path):
    """Use the one replay implementation installed in the selected worktree."""
    tree = tree.resolve()
    layouts = (
        ('replay_core', tree / 'replay_core.py'),
        ('gtn.storage.replay_core', tree / 'gtn' / 'storage' / 'replay_core.py'),
    )
    present = [(name, p) for name, p in layouts if p.exists() or p.is_symlink()]
    if len(present) != 1:
        raise RuntimeError('expected exactly one replay module layout in ' + str(tree))
    name, path = present[0]
    if not path.is_file() or path.resolve() != path:
        raise RuntimeError('replay source is not a regular in-tree file: ' + str(path))
    module = import_module(name)
    if Path(module.__file__).resolve() != path:
        raise RuntimeError('replay module loaded from outside its selected worktree: ' + name)
    if any(other != name and other in sys.modules for other, _ in layouts):
        raise RuntimeError('more than one replay module layout was imported')
    return module


def install_audit(base):
    listeners = []
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def private_path(path):
        return isinstance(path, (str, bytes, os.PathLike)) and Path(os.fsdecode(path)).resolve().is_relative_to(base)

    def guard(event, args):
        if event == 'socket.bind' and args[1] == ('127.0.0.1', 0):
            listeners.append(args[0])
            return
        if event in ('socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyname_ex') and args[0] in ('127.0.0.1', b'127.0.0.1'):
            return
        if event == 'socket.connect' and isinstance(args[1], tuple) and args[1][0] == '127.0.0.1':
            for listener in listeners:
                try:
                    if listener.getsockname() == args[1]:
                        return
                except OSError:
                    pass
        if event in ('socket.bind', 'socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname',
                     'socket.gethostbyname_ex', 'socket.gethostbyaddr', 'socket.sendto'):
            raise PermissionError('test host blocked network event: ' + event)
        if event.startswith('subprocess.') or event in ('os.system', 'os.exec', 'os.posix_spawn', 'os.spawn', 'os.startfile'):
            raise PermissionError('test host blocked external command: ' + event)
        if event == 'sqlite3.connect' and args[0] != ':memory:' and not private_path(args[0]):
            raise PermissionError('test host requires synthetic SQLite')
        if event == 'open' and int(args[2] or 0) & write_flags and not private_path(args[0]):
            raise PermissionError('test host disallows writes outside its temp directory')
        if event in ('os.mkdir', 'os.rmdir', 'os.remove', 'os.chmod', 'os.utime', 'os.truncate') and not private_path(args[0]):
            raise PermissionError('test host disallows filesystem mutation outside its temp directory')
        if event in ('os.rename', 'os.link', 'os.symlink') and not all(private_path(p) for p in args[:2]):
            raise PermissionError('test host disallows filesystem mutation outside its temp directory')

    sys.addaudithook(guard)


def configure(base, enabled):
    for subdir in ('data', 'replay', 'feedback', 'titles'):
        (base / subdir).mkdir()
    os.environ.update({
        'GTN_DB_PATH': str(base / 'synthetic.sqlite'),
        'GTN_BIND_HOST': '127.0.0.1', 'GTN_PORT': '0', 'GTN_GIT_SHA': PIN,
        'GTN_TRUSTED_HOSTS': '127.0.0.1', 'GTN_AI_1V1_TEST_ENABLED': '0',
        'GTN_AI_HUMAN_CAPTURE_ENABLED': '0', 'GTN_STORY_LOCAL_MODE': 'off',
        'GTN_STORY_LOCAL_MODE_FILE': str(base / 'data' / 'story-mode'),
        'GTN_DRAIN_FILE': str(base / 'data' / 'absent-drain'),
        'GTN_DISABLE_PUBLIC_CACHE_PREWARM': '1', 'GTN_DB_MAINTENANCE_ENABLED': '0',
        'GTN_DATA_DIR': str(base / 'data'), 'GTN_TITLE_CATALOG_BACKUP_DIR': str(base / 'titles'),
        'GTN_REPLAY_BLOB_DIR': str(base / 'replay'), 'GTN_REPLAY_EXPORT_DIR': str(base / 'replay'),
        'GTN_FEEDBACK_ATTACHMENTS_DIR': str(base / 'feedback'), 'NO_PROXY': '127.0.0.1',
        'SECRET_KEY': 'synthetic-test-only-not-a-deployed-secret',
    })
    if enabled:
        os.environ[FEATURE] = '1'


def stat_samples(samples):
    ordered = sorted(samples)
    return {'n': len(ordered), 'p50_ms': round(statistics.median(ordered), 4),
            'p95_ms': round(ordered[math.ceil(len(ordered) * .95) - 1], 4)}


def normalized_response(response, *, timed=False, static=False):
    values = response.headers.getlist('Server-Timing')
    if timed:
        assert len(values) == 1 and EXPECTED_TIMING.fullmatch(values[0]), values
    else:
        assert not values, values
    headers = []
    for key, value in response.headers.to_wsgi_list():
        low = key.lower()
        if low == 'server-timing':
            continue
        if low == 'content-security-policy':
            assert 'nonce-' in value
            value = re.sub(r"'nonce-[^']+'", "'nonce-<per-request>'", value)
        if low == 'allow':
            # Werkzeug forms this HTTP method list from a set. Preserve each
            # token (including multiplicity); process order is not a contract.
            value = ', '.join(sorted(method.strip() for method in value.split(',')))
        if static and low in ('etag', 'last-modified', 'date'):
            value = '<opaque checkout or response timestamp>'
        headers.append([low, value])
    body = response.get_data()
    return {'status': response.status_code, 'headers': sorted(headers),
            'body_sha256': hashlib.sha256(body).hexdigest()}


def http_routes(svc, enabled):
    client = svc.app.test_client()

    def request(path, method='GET', headers=None):
        return client.open(path, method=method, headers=headers, base_url=URL,
                           environ_overrides={'REMOTE_ADDR': '127.0.0.1'})

    notice = request(CONTENT)
    assert notice.status_code == 200 and notice.headers['Cache-Control'] == 'no-store'
    assert notice.json == {'active': False, 'message': '', 'started_at': 0.0,
                           'expires_at': 0.0, 'seconds_remaining': 0, 'sequence': 0}, notice.json
    cases = {'notice': normalized_response(notice, timed=enabled)}
    head = request(CONTENT, 'HEAD')
    assert head.status_code == 200 and head.get_data() == b''
    cases['notice_head'] = normalized_response(head, timed=enabled)
    for key, path, method, expected in (
        ('notice_options', CONTENT, 'OPTIONS', 200),
        ('notice_post', CONTENT, 'POST', 405),
        ('version', '/api/version', 'GET', 200),
        ('ordinary_missing', '/__compat_test_missing__', 'GET', 404),
        ('unauthenticated_admin', '/api/admin/status', 'GET', 401),
    ):
        response = request(path, method)
        assert response.status_code == expected, (key, response.status_code)
        if key in ('notice_options', 'notice_post'):
            assert sorted(method.strip() for field in response.headers.getlist('Allow')
                          for method in field.split(',')) == ['GET', 'HEAD', 'OPTIONS'], (key, response.headers)
        cases[key] = normalized_response(response)
    asset = request(ASSET)
    assert asset.status_code == 200 and asset.headers['ETag']
    cases['static'] = normalized_response(asset, static=True)
    conditional = request(ASSET, headers={'If-None-Match': asset.headers['ETag']})
    assert conditional.status_code == 304 and conditional.get_data() == b''
    cases['static_conditional'] = normalized_response(conditional, static=True)

    # Freeze only the application's wall-clock binding for these synthetic
    # snapshots; keep all actual Flask hooks, serialization and lock reads.
    now = 1_700_000_000.0
    actual_clock = svc.time

    class ReadClock:
        def time(self):
            return now

        def __getattr__(self, key):
            return getattr(actual_clock, key)

    with svc._MAINTENANCE_NOTICE_LOCK:
        saved = dict(svc._MAINTENANCE_NOTICE)
    try:
        with patch.object(svc, 'time', ReadClock()):
            for key, offset, active, remaining in (
                ('active', 1.25, True, 2), ('active_zero', 0.0005, True, 0),
                ('expired', 0.0, False, 0),
            ):
                message = '本地维护公告'
                snapshot = {'message': message, 'started_at': now - 5, 'expires_at': now + offset,
                            'sequence': 3}
                with svc._MAINTENANCE_NOTICE_LOCK:
                    svc._MAINTENANCE_NOTICE.update(snapshot)
                response = request(CONTENT)
                head = request(CONTENT, 'HEAD')
                assert response.status_code == head.status_code == 200
                assert response.headers['Cache-Control'] == head.headers['Cache-Control'] == 'no-store'
                assert response.headers['Content-Length'] == head.headers['Content-Length']
                assert not head.get_data()
                assert response.json == {**snapshot, 'active': active, 'seconds_remaining': remaining,
                                         'message': message if active else ''}, (key, response.json)
                cases['notice_' + key] = normalized_response(response, timed=enabled)
                cases['notice_' + key + '_head'] = normalized_response(head, timed=enabled)
                with svc._MAINTENANCE_NOTICE_LOCK:
                    assert svc._MAINTENANCE_NOTICE == snapshot
    finally:
        with svc._MAINTENANCE_NOTICE_LOCK:
            svc._MAINTENANCE_NOTICE.clear()
            svc._MAINTENANCE_NOTICE.update(saved)

    # Exercise the real editor vocabulary assembly after the registry extraction.
    schema = request('/api/mod-studio/schema')
    assert schema.status_code == 200 and schema.is_json
    assert schema.headers['Cache-Control'] == 'public, max-age=300'
    payload = schema.get_json()
    assert payload['success'] is True and payload['count'] == 183
    for key, count in (('engineAtoms', 46), ('ops', 183), ('coreOps', 190),
                       ('publicAtoms', 45), ('internalHandlers', 8), ('unregisteredAtoms', 0)):
        assert len(payload[key]) == count and payload[key] == sorted(set(payload[key])), key
    assert payload['macros'] and payload['officialStatuses']
    cases['mod_studio_schema'] = normalized_response(schema)

    # Small warm in-process times only; no TCP/DNS/TLS or transport throughput.
    for _ in range(8):
        assert request(CONTENT).status_code == 200
    samples = []
    for _ in range(24):
        start = time.perf_counter_ns()
        response = request(CONTENT)
        samples.append((time.perf_counter_ns() - start) / 1e6)
        assert response.status_code == 200
    return cases, stat_samples(samples)


def wire(svc):
    import eventlet
    from eventlet import wsgi
    from requests import Session
    import socketio

    for name in ('ensure_event_loop_watchdog_started', 'ensure_lobby_idle_cleanup_started',
                 'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started'):
        setattr(svc, name, lambda: None)
    listener = eventlet.listen(('127.0.0.1', 0))
    svc.GTN_PORT = listener.getsockname()[1]
    server = eventlet.spawn(wsgi.server, listener, svc.app, log_output=False)
    url = f'{URL}:{svc.GTN_PORT}'
    cases, timings = {}, {}
    try:
        for transports, expected in ((['polling'], 'polling'), (['polling', 'websocket'], 'websocket'),
                                     (['websocket'], 'websocket')):
            with Session() as http:
                http.trust_env = False
                sio = socketio.Client(request_timeout=4, reconnection=False, http_session=http)
                packets = []
                sio.on('latency_pong', packets.append)
                case = '+'.join(transports)
                try:
                    start = time.perf_counter_ns()
                    sio.connect(url, transports=transports, wait_timeout=4)
                    handshake_ms = round((time.perf_counter_ns() - start) / 1e6, 4)
                    assert sio.transport() == expected, (transports, sio.transport())
                    samples = []
                    for number in (20, 21, 22):
                        start = time.perf_counter_ns()
                        deadline = time.monotonic() + 4
                        sio.emit('latency_ping', {'t': number})
                        expected_count = number - 19
                        while len(packets) < expected_count and time.monotonic() < deadline:
                            eventlet.sleep(.001)
                        assert len(packets) == expected_count, (case, number, packets)
                        reply = packets[-1]
                        assert list(reply) == ['t', 'server_time'], reply
                        assert type(reply['t']) is int and reply['t'] == number, reply
                        assert type(reply['server_time']) is int and reply['server_time'] > 0, reply
                        samples.append((time.perf_counter_ns() - start) / 1e6)
                    assert len(packets) == 3, packets
                    cases[case] = {'transport': sio.transport(),
                                   'echoes': [packet['t'] for packet in packets],
                                   'fields': list(packets[0])}
                    timings[case] = {'connect_ms': handshake_ms, 'rtt': stat_samples(samples)}
                finally:
                    if sio.connected:
                        sio.disconnect()
    finally:
        server.kill()
        listener.close()
    return cases, timings


def worker(tree, base, enabled, with_wire):
    # Windows Temp can use an 8.3 alias; audit checks resolved absolute paths.
    base = base.resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    configure(base, enabled)
    install_audit(base)
    with redirect_stdout(sys.stderr):
        start = time.perf_counter_ns()
        import app as svc
        import sqlite3
        import db
        import flask
        from importlib.metadata import version
        startup = (time.perf_counter_ns() - start) / 1e6
        assert svc.DB_AVAILABLE and Path(db.DB_PATH).resolve().is_relative_to(base)
        cases, perf = http_routes(svc, enabled)
        meta = {'python': sys.version.split()[0], 'flask': version('flask'), 'sqlite': sqlite3.sqlite_version,
                'eventlet': version('eventlet'), 'socketio': version('python-socketio'),
                'engineio': version('python-engineio'), 'async_mode': svc.socketio.async_mode}
        assert isinstance(svc.app, flask.Flask)
        result = {'meta': meta, 'http': cases, 'timings': {'startup_ms': round(startup, 1), 'http': perf}}
        if with_wire:
            result['wire'], result['timings']['wire'] = wire(svc)
            result['meta']['websocket-client'] = version('websocket-client')
        print(json.dumps(result, sort_keys=True), file=sys.__stdout__, flush=True)


def check_oracle(tree):
    def git(*args):
        return subprocess.check_output(['git', '--no-optional-locks', '-C', str(tree), *args],
                                       encoding='utf-8', timeout=30).strip()
    assert git('rev-parse', 'HEAD') == PIN, 'oracle SHA mismatch'
    assert not git('status', '--porcelain', '--untracked-files=all'), 'oracle is not clean'


def child(tree, enabled=False, wire_enabled=False):
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    with tempfile.TemporaryDirectory(prefix='gtn-host-compat-') as directory:
        args = ['--worker', str(tree), '1' if enabled else '0', '1' if wire_enabled else '0']
        proc = subprocess.run((sys.executable, str(Path(__file__).resolve()), *args), cwd=directory, env=env,
                              encoding='utf-8', capture_output=True, timeout=125, check=False)
    if proc.returncode:
        raise RuntimeError(f'{tree.name}/enabled={enabled}: exit {proc.returncode}\n{proc.stderr[-10000:]}')
    return json.loads(proc.stdout)


def compare(expected, actual, label):
    for section in ('meta', 'http', 'wire'):
        left, right = expected.get(section, {}), actual.get(section, {})
        diffs = [key for key in sorted(left.keys() | right.keys()) if left.get(key) != right.get(key)]
        if diffs:
            key = diffs[0]
            raise AssertionError(f'{label} {section}/{key} differs\nold: {left.get(key)}\nnew: {right.get(key)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle', type=Path, default=CANDIDATE.parent / 'GTN-audit-source')
    parser.add_argument('--candidate', type=Path, default=CANDIDATE)
    parser.add_argument('--wire', action='store_true')
    parser.add_argument('--timing-enabled', action='store_true')
    args = parser.parse_args()
    old, new = args.oracle.resolve(), args.candidate.resolve()
    assert old != new, 'need independent worktrees'
    check_oracle(old)
    oracle = child(old, wire_enabled=args.wire)
    candidate = child(new, wire_enabled=args.wire)
    compare(oracle, candidate, 'default disabled')
    result = {'oracle': PIN, 'environment': oracle['meta'], 'http_cases': list(oracle['http']),
              'socket_cases': list(oracle.get('wire', {})), 'old': oracle['timings'], 'new_off': candidate['timings']}
    if args.timing_enabled:
        opt_in = child(new, enabled=True, wire_enabled=args.wire)
        compare(oracle, opt_in, 'opt-in')
        result['new_on'] = opt_in['timings']
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    if len(sys.argv) == 5 and sys.argv[1] == '--worker':
        worker(Path(sys.argv[2]), Path.cwd(), sys.argv[3] == '1', sys.argv[4] == '1')
    else:
        main()
