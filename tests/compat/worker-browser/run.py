"""Compare actual module-Worker transcripts from frozen and candidate ZIPs."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from errno import EADDRINUSE
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from random import SystemRandom
import subprocess
import tempfile
from threading import Lock, Thread
from time import perf_counter
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError, sync_playwright

HERE = Path(__file__).resolve().parent
NEXT = HERE.parents[2]
ORACLE = NEXT.with_name('GTN-audit-source')
PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
ROUTE = '/api/solo-local-runtime'
WORKER = 'static/js/solo-local-worker.js'
VENDOR = 'static/vendor/pyodide/'
PACKAGE = VENDOR + 'package.json'
VENDOR_ASSETS = tuple(VENDOR + name for name in (
    'pyodide.esm.js', 'pyodide.asm.esm.js', 'pyodide.asm.wasm', 'python_stdlib.zip', 'pyodide-lock.json',
))
TYPES = {'.js': 'text/javascript; charset=utf-8', '.wasm': 'application/wasm',
         '.zip': 'application/zip', '.json': 'application/json'}
CSP = ("default-src 'none'; script-src 'self' 'unsafe-eval'; worker-src 'self'; "
       "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'")
CANARIES = {('GET', 'worker-browser-deny.invalid'), ('CONNECT', 'worker-browser-deny.invalid')}
BROWSER_FIXTURE_PORTS = range(49152, 65536)
BROWSER_PORT_ATTEMPTS = 32


def digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def git(tree: Path, *args: str) -> str:
    return subprocess.check_output(['git', '-C', str(tree), *args], encoding='utf-8').strip()


def assets(tree: Path) -> dict[str, bytes]:
    paths = (WORKER, *VENDOR_ASSETS, PACKAGE)
    assert not git(tree, 'status', '--porcelain=v1', '--untracked-files=all', '--', *paths), 'uncommitted Worker/vendor asset'
    assert git(tree, 'ls-files', '--', *paths).splitlines() == sorted(paths), 'untracked Worker/vendor asset'
    for name in paths:
        path = tree / name
        assert path.resolve() == path and path.is_file(), path
    return {name: (tree / name).read_bytes() for name in paths}


def make_zip(python: Path, tree: Path, run_dir: Path, opt_in: bool, *, cache_imports: bool = False,
             shared_counter: bool = False, turn_start: bool = False,
             structure_batch3: bool = False, structure_batch4: bool = False, namespace_layout: bool = False) -> dict:
    command = [str(python), '-BI', '-X', 'utf8', str(HERE / 'bundle_input.py'),
               str(tree), str(run_dir), '1' if opt_in else '0']
    if cache_imports:
        command.append('--cache-imports')
    if shared_counter:
        command.append('--shared-counter')
    if turn_start:
        command.append('--turn-start')
    if structure_batch3:
        command.append('--structure-batch3')
    if structure_batch4:
        command.append('--structure-batch4')
    if namespace_layout:
        command.append('--namespace-layout')
    result = subprocess.run(command, cwd=HERE, text=True, encoding='utf-8', capture_output=True, timeout=90, check=False)
    if result.returncode:
        raise RuntimeError('packer subprocess failed (' + str(result.returncode) + '):\n' + result.stdout + result.stderr)
    report = json.loads(result.stdout)
    selected = (report['arm_opt_in'], report['arm_cache_imports'], report['shared_counter'], report['turn_start'],
                report.get('structure_batch3', False), report.get('structure_batch4', False),
                report.get('namespace_layout', False))
    assert selected == (opt_in, cache_imports, shared_counter, turn_start, structure_batch3, structure_batch4,
                        namespace_layout), (
        'packer arm mismatch')
    return report


class FixtureHTTP(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, allowed: dict[str, tuple[bytes, dict[str, str]]] | None, *, port: int):
        super().__init__(('127.0.0.1', port), Handler)
        self.allowed = allowed
        self.journal: Counter[tuple[str, ...]] = Counter()
        self.lock = Lock()
        self.authority = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.authority

    def record(self, *key: str) -> None:
        with self.lock:
            self.journal[key] += 1

    def snapshot(self) -> dict[tuple[str, ...], int]:
        with self.lock:
            return dict(self.journal)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server: FixtureHTTP

    def log_message(self, fmt, *args):
        pass

    def reply(self, status: int, body: bytes, headers: dict[str, str]) -> None:
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def deny(self) -> None:
        try:
            hostname = urlsplit(('//' if self.command == 'CONNECT' else '') + self.path).hostname
        except ValueError:
            hostname = None
        self.server.record(self.command, hostname or '<unknown>')
        self.close_connection = True
        self.reply(403, b'Deny-only proxy; never forwards', {'Connection': 'close'})

    def serve(self) -> None:
        if self.server.allowed is None:
            self.deny()
            return
        if self.headers.get('Host') != self.server.authority or self.path not in self.server.allowed:
            self.server.record('unexpected', self.command, self.path)
            self.reply(404, b'Unknown fixture path', {})
            return
        if self.command != 'GET':
            self.server.record('unexpected', self.command, self.path)
            self.reply(405, b'Only GET is allowed', {})
            return
        content, headers = self.server.allowed[self.path]
        self.server.record('served', self.command, self.path)
        self.reply(200, content, headers)

    do_GET = do_HEAD = do_CONNECT = do_POST = do_OPTIONS = serve


def bind_fixture(allowed: dict[str, tuple[bytes, dict[str, str]]] | None) -> FixtureHTTP:
    # Some host ephemeral pools include browser-restricted ports (e.g. 6665).
    # Bind directly in the dynamic/private range; do not override Edge's policy
    # or release a socket between choosing the endpoint and using it.
    last_collision = None
    for port in SystemRandom().sample(BROWSER_FIXTURE_PORTS, BROWSER_PORT_ATTEMPTS):
        try:
            return FixtureHTTP(allowed, port=port)
        except OSError as exc:
            if exc.errno != EADDRINUSE and getattr(exc, 'winerror', None) != 10048:
                raise
            last_collision = exc
    raise RuntimeError('No free high loopback port for Edge fixture') from last_collision


@contextmanager
def serving(allowed: dict[str, tuple[bytes, dict[str, str]]] | None = None):
    server = bind_fixture(allowed)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@contextmanager
def temp_env(run_dir: Path):
    with tempfile.TemporaryDirectory(prefix='edge-', dir=run_dir) as tmp:
        keys = ('TEMP', 'TMP', 'TMPDIR')
        original = {key: os.environ.get(key) for key in keys}
        os.environ.update(dict.fromkeys(keys, tmp))
        try:
            yield
        finally:
            for key, value in original.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def rendered_run(run_dir: Path, edge: Path, inputs: dict[str, bytes], pack: dict, action_script: str) -> tuple[dict, dict]:
    runtime = (run_dir / 'runtime.zip').read_bytes()
    assert len(runtime) == pack['bytes'] and digest(runtime) == pack['zip_sha256']
    content = {
        '/': (b'<!doctype html><meta charset=utf-8><link rel=icon href="data:,"><title>Training Worker fixture</title>',
              {'Content-Type': 'text/html; charset=utf-8', 'Content-Security-Policy': CSP}),
        ROUTE: (runtime, pack['headers']),
        **{'/' + name: (inputs[name], {'Content-Type': TYPES[Path(name).suffix], 'Content-Security-Policy': CSP})
           for name in (WORKER, *VENDOR_ASSETS)},
    }
    with serving() as proxy, serving(content) as site, temp_env(run_dir), sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(edge), headless=True, timeout=20000,
            proxy={'server': proxy.origin, 'bypass': '<-loopback>,' + site.authority},
            args=['--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', '--disable-quic',
                  '--disable-background-networking', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
                  '--disable-gpu'])
        try:
            with browser.new_context(service_workers='block') as canary:
                page = canary.new_page()
                for scheme in ('http', 'https'):
                    try:
                        page.goto(f'{scheme}://worker-browser-deny.invalid/', wait_until='commit', timeout=3500)
                    except BrowserError:
                        pass  # A blocked CONNECT must also be confirmed in the proxy journal.
            proxy_before = proxy.snapshot()
            assert CANARIES <= proxy_before.keys(), ('deny proxy canary missing', proxy_before)
            with browser.new_context(service_workers='block') as context:
                page = context.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(site.origin + '/', wait_until='load', timeout=10000)
                output = page.evaluate(action_script, {'bytes': pack['bytes'], 'officialManifest': pack['official_manifest']})
                assert not errors, errors
            observations = site.snapshot()
            expected = {('served', 'GET', path) for path in content}
            assert observations.keys() == expected and all(n == 1 for n in observations.values()), observations
            proxy_after = proxy.snapshot()
            assert all(proxy_after[key] == proxy_before[key] for key in CANARIES)
            return output, {
                'browser_version': browser.version, 'edge_user_agent': context_user_agent(output),
                'fixture_port': site.server_port, 'deny_proxy_port': proxy.server_port,
                'fixture_gets': {route: observations['served', 'GET', route] for route in content},
                'deny_proxy_canaries': {' '.join(key): proxy_after[key] for key in sorted(CANARIES)},
                # Background Chromium attempts, if any, can never be forwarded by this server.
                'other_denials_during_fixture': sum(proxy_after.get(k, 0) - proxy_before.get(k, 0)
                                                    for k in proxy_after if k not in CANARIES),
            }
        finally:
            browser.close()


def context_user_agent(output: dict) -> str:
    return output.pop('userAgent')


def normalize(transcript: dict) -> dict:
    selected = deepcopy({key: transcript[key] for key in ('boot', 'warmBoot', 'init', 'notices', 'actions')})
    for action in selected['actions']:
        for name, payload in action['reply']['result']['events']:
            if name == 'solo_state':
                # actions.js first validates the shape and that it remains stable throughout the match.
                payload['match_key'] = '<per-match-random-key>'
    return selected


def shared_counter_comparison(selected: dict, packaged_bytes: int) -> dict:
    """Compare across reviewed inventories without hiding a bad download receipt."""
    notice = selected['notices'][3]  # actions.js validates the exact ordered boot stages.
    assert type(packaged_bytes) is int and packaged_bytes > 0
    assert type(notice.get('bytes')) is int and notice == {
        'type': 'status', 'stage': 'bundle_buffer', 'bytes': packaged_bytes,
    }, 'Worker buffer notice must match the actual reviewed archive'
    notices = selected['notices'].copy()
    notices[3] = {**notice, 'bytes': '<verified-official-zip-size>'}
    return {**selected, 'notices': notices}


def first_diff(expected, actual, path: str = '$') -> str | None:
    if type(expected) is not type(actual):
        return f'{path}: differing types {type(expected).__name__} != {type(actual).__name__}'
    if isinstance(expected, dict):
        if expected.keys() != actual.keys():
            return f'{path}: missing {sorted(expected.keys() - actual.keys())}, extra {sorted(actual.keys() - expected.keys())}'
        for key in expected:
            if detail := first_diff(expected[key], actual[key], f'{path}.{key}'):
                return detail
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            return f'{path}: lengths {len(expected)} != {len(actual)}'
        for i, (a, b) in enumerate(zip(expected, actual, strict=True)):
            if detail := first_diff(a, b, f'{path}[{i}]'):
                return detail
    elif expected != actual:
        return f'{path}: {str(expected)[:240]} != {str(actual)[:240]}'
    return None


def json_file(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def report_stages(output: dict) -> dict:
    at = {entry['message']: entry['at_ms'] for entry in output['stages']}
    spans = (('pyodide_load', 'python', 'bundle'), ('zip_to_headers', 'bundle', 'bundle_response'),
             ('zip_to_buffer', 'bundle_response', 'bundle_buffer'), ('unzip', 'bundle_buffer', 'bundle_unpack'),
             ('runner_import', 'bundle_unpack', 'bundle_import'))
    return {'receipts_from_worker_create_ms': {name: round(t, 2) for name, t in at.items()},
            'receipt_spans_ms': {name: round(at[last] - at[first], 2) for name, first, last in spans},
            'page_worker_roundtrips_ms': {name: round(t, 2) for name, t in output['rtts'].items()}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--edge', required=True, type=Path, help='installed, local msedge.exe')
    parser.add_argument('--packer-python', required=True, type=Path, help='installed CPython venv (Flask/Werkzeug)')
    parser.add_argument('--with-import-cache', action='store_true',
                        help='append a fourth candidate arm with both packer flags enabled')
    layout = parser.add_mutually_exclusive_group()
    layout.add_argument('--shared-counter', action='store_true',
                        help='require the first reviewed ZIP layout on all candidate arms')
    layout.add_argument('--turn-start', action='store_true',
                         help='require the second reviewed ZIP layout on all candidate arms')
    layout.add_argument('--structure-batch3', action='store_true',
                         help='require the third reviewed ZIP layout on all candidate arms')
    layout.add_argument('--structure-batch4', action='store_true',
                         help='require the fourth reviewed ZIP layout on all candidate arms')
    layout.add_argument('--namespace-layout', action='store_true',
                        help='require the reviewed gtn namespace ZIP layout on all candidate arms')
    args = parser.parse_args()
    if not __debug__:
        parser.error('do not disable assertions')
    edge, python = args.edge.resolve(strict=True), args.packer_python.resolve(strict=True)
    assert edge.is_file() and python.is_file()
    out_root = HERE / '.runs'
    out_root.mkdir(exist_ok=True)
    assert out_root.resolve() == out_root
    prefix = 'compare-cache-' if args.with_import_cache else 'compare-'
    if args.structure_batch3:
        prefix = 'batch3-' + prefix
    if args.structure_batch4:
        prefix = 'batch4-' + prefix
    if args.namespace_layout:
        prefix = 'namespace-' + prefix
    out = Path(tempfile.mkdtemp(prefix=prefix, dir=out_root)).resolve()
    print('Run output:', out, flush=True)
    begin = perf_counter()
    report = {'ok': False, 'arms': {}, 'with_import_cache': args.with_import_cache,
              'candidate_shared_counter': args.shared_counter, 'candidate_turn_start': args.turn_start,
              'environment': {'os': platform.platform(), 'python': platform.python_version(),
                               'playwright': version('playwright'), 'edge': str(edge), 'packer_python': str(python)}}
    if args.structure_batch3:
        report['candidate_structure_batch3'] = True
    if args.structure_batch4:
        report['candidate_structure_batch4'] = True
    if args.namespace_layout:
        report['candidate_namespace_layout'] = True
    try:
        assert ORACLE.resolve() == ORACLE and git(ORACLE, 'rev-parse', 'HEAD') == PIN
        assert not git(ORACLE, 'status', '--porcelain=v1', '--untracked-files=all'), 'frozen tree is dirty'
        report['oracle_head'] = PIN
        report['candidate_head'] = git(NEXT, 'rev-parse', 'HEAD')
        pinned, candidate = assets(ORACLE), assets(NEXT)
        assert candidate == pinned, 'Worker/vendor bytes differ from frozen checkout'
        action_script = (HERE / 'actions.js').read_text(encoding='utf-8')
        report['worker_and_vendor_sha256'] = {name: digest(value) for name, value in pinned.items()}
        report['environment']['pyodide'] = json.loads(pinned[PACKAGE])['version']
        report['environment']['wasm_runtime'] = json.loads(pinned[VENDOR + 'pyodide-lock.json'])['info']
        configs = [('oracle', ORACLE, False, False), ('candidate-default', NEXT, False, False),
                   ('candidate-opt-in', NEXT, True, False)]
        if args.with_import_cache:
            configs.append(('candidate-reuse-plus-import-cache', NEXT, True, True))
        baseline = None
        candidate_packer = None
        for name, tree, opt_in, cache_imports in configs:
            path = out / name
            path.mkdir()
            packer = make_zip(python, tree, path, opt_in, cache_imports=cache_imports,
                              shared_counter=args.shared_counter and tree == NEXT,
                              turn_start=args.turn_start and tree == NEXT,
                              structure_batch3=args.structure_batch3 and tree == NEXT,
                              structure_batch4=args.structure_batch4 and tree == NEXT,
                              namespace_layout=args.namespace_layout and tree == NEXT)
            arm = report['arms'][name] = {'packer': packer}
            if tree == NEXT:
                if candidate_packer is None:
                    candidate_packer = packer
                else:
                    assert packer['packer_sha256'] == candidate_packer['packer_sha256'], 'candidate packer changed during run'
                    assert packer['headers'] == candidate_packer['headers'], 'candidate mode changed HTTP headers or ETag'
                    assert (packer['bytes'], packer['entries']) == (candidate_packer['bytes'], candidate_packer['entries']), (
                        'candidate mode changed ZIP size or member count')
            output, arm['guard'] = rendered_run(path, edge, pinned if tree == ORACLE else candidate,
                                                arm['packer'], action_script)
            json_file(path / 'transcript.json', output)
            arm.update(report_stages(output))
            arm['turns'] = output['turns']
            arm['event_order'] = {a['label']: [event for event, _ in a['reply']['result']['events']]
                                  for a in output['actions']}
            actual = normalize(output)
            arm['normalized_sha256'] = digest(json.dumps(actual, ensure_ascii=False, sort_keys=True).encode('utf-8'))
            if args.shared_counter or args.turn_start or args.structure_batch3 or args.structure_batch4 or args.namespace_layout:
                # The packer validated the inventory; rendered_run checked the actual SHA/size.
                arm['official_zip_notice_bytes'] = actual['notices'][3]['bytes']
                actual = shared_counter_comparison(actual, packer['bytes'])
                arm['comparison_sha256'] = digest(json.dumps(actual, ensure_ascii=False, sort_keys=True).encode('utf-8'))
            if baseline is None:
                baseline = actual
            elif difference := first_diff(baseline, actual):
                raise AssertionError(f'{name} semantic mismatch: {difference}')
            print(f'{name}: Edge {arm["guard"]["browser_version"]}; {len(output["actions"])} actions; '
                  f'ZIP {arm["packer"]["bytes"]} bytes; transcript {arm["normalized_sha256"]}', flush=True)
        report['ok'] = True
    except Exception as exc:
        report['error'] = str(exc)
        raise
    finally:
        report['elapsed_s'] = round(perf_counter() - begin, 2)
        json_file(out / 'report.json', report)


if __name__ == '__main__':
    main()
