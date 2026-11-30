"""Classic Edge Worker → real Flask story verification → recovery, in two isolated trees."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import importlib.util
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from queue import Empty, Queue
import subprocess
import sys
import tempfile
from threading import Lock, Thread

HERE = Path(__file__).resolve().parent


def load_probe(path: Path, name: str):
    """Load a reviewed fixture by exact path; preserve Python -I isolation."""
    if not path.is_file() or path.resolve() != path:
        raise ImportError(f'Expected a local probe file: {path}')
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f'Cannot load probe file: {path}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_api = load_probe(HERE / 'api_fixture.py', '_story_api_fixture')
CHECKPOINT, LOGIN, RESUME, START = _api.CHECKPOINT, _api.LOGIN, _api.RESUME, _api.START
MAX_BODY, POSTS = _api.MAX_BODY, _api.POSTS
USERNAME, PASSWORD = _api.USERNAME, _api.PASSWORD
NEXT = HERE.parents[2]
ORACLE = NEXT.with_name('GTN-audit-source')
PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
BRIDGE = 'static/js/story-local.js'
WORKER = 'static/story-engine/engine-worker.js'
_layout = load_probe(HERE.parent / 'story_source_layout.py', '_story_source_layout')
SOURCE_NAMES = _layout.STORY_SOURCE_NAMES
SOURCES = tuple('static/story-engine/src/' + name for name in SOURCE_NAMES)
PYODIDE = 'static/pyodide/'
VENDOR = tuple(PYODIDE + name for name in ('pyodide.js', 'pyodide.asm.js', 'pyodide.asm.wasm',
                                          'python_stdlib.zip', 'pyodide-lock.json'))
DEPLOYED = (BRIDGE, WORKER, *VENDOR, *SOURCES)
DENY_NAME = 'story-worker-deny.invalid'
CANARIES = {('GET', DENY_NAME), ('CONNECT', DENY_NAME)}


def git(tree: Path, *args: str) -> str:
    return subprocess.check_output(['git', '--no-optional-locks', '--no-lazy-fetch', '-c',
        'core.fsmonitor=false', '-C', str(tree), *args], encoding='utf-8', timeout=30).strip()


def stable_bytes(tree: Path, paths: tuple[str, ...]) -> dict[str, bytes]:
    assert not git(tree, 'status', '--porcelain=v1', '--untracked-files=all', '--', *paths), (tree, paths)
    assert git(tree, 'ls-files', '--', *paths).splitlines() == sorted(paths), (tree, paths)
    for name in paths:
        path = tree / name
        assert path.is_file() and path.resolve() == path, path
    return {name: (tree / name).read_bytes() for name in paths}


def fixture_assets(tree: Path, frozen_roots: dict[str, bytes] | None = None) -> dict:
    assert git(tree, 'rev-parse', 'HEAD') == PIN, tree
    if tree == ORACLE:
        assert not git(tree, 'status', '--porcelain=v1', '--untracked-files=all'), 'frozen oracle is not clean'
    mods = tuple(git(tree, 'ls-files', '--', 'mods').splitlines())
    assert mods
    assert {item.relative_to(tree).as_posix() for item in (tree / 'mods').iterdir()} == set(mods), (
        'refuse unexpected or nested Mod entries', tree)
    stable_bytes(tree, mods)
    inputs = stable_bytes(tree, DEPLOYED)
    roots = (stable_bytes(tree, SOURCE_NAMES) if frozen_roots is None
             else _layout.checked_candidate_story_sources(tree, frozen_roots))
    return {'assets': inputs, 'roots': roots, 'mods': mods,
            'pyodide': json.loads(inputs[PYODIDE + 'pyodide-lock.json'])['info']}


def sha(content: bytes) -> str:
    import hashlib
    return hashlib.sha256(content).hexdigest()


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
                    encoding='utf-8')


def child_environment(scratch: Path) -> dict[str, str]:
    os_keys = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'LANG'}
    return {**{k: v for k, v in os.environ.items() if k.upper() in os_keys},
            **dict.fromkeys(('TEMP', 'TMP', 'TMPDIR', 'HOME', 'USERPROFILE'), str(scratch)),
            'EVENTLET_NO_GREENDNS': 'yes', 'GTN_DB_PATH': str(scratch / 'fixture.sqlite3'),
            'GTN_DATA_DIR': str(scratch), 'GTN_DRAIN_FILE': str(scratch / 'drain'),
            'GTN_TITLE_CATALOG_BACKUP_DIR': str(scratch / 'title-backups'),
            'GTN_STORY_LOCAL_MODE_FILE': str(scratch / 'mode-does-not-exist'),
            'GTN_DB_MAINTENANCE_ENABLED': '0', 'GTN_DISABLE_PUBLIC_CACHE_PREWARM': '1',
            'GTN_TRUSTED_HOSTS': '127.0.0.1', 'GTN_TRUSTED_PROXY_HOPS': '0',
            'GTN_SESSION_COOKIE_SECURE': '0', 'GTN_STATIC_VERSION': 'story-worker-fixture',
            'SECRET_KEY': os.urandom(32).hex()}


class Child:
    def __init__(self, process, log_path: Path):
        self.process = process
        self.log_path = log_path
        self.queue = Queue()
        self.lock = Lock()
        self.reader = Thread(target=self.read_stdout, daemon=True)
        self.reader.start()

    def read_stdout(self):
        try:
            for line in self.process.stdout:
                self.queue.put(line)
        finally:
            self.queue.put(None)

    def receive(self, timeout=30):
        try:
            line = self.queue.get(timeout=timeout)
        except Empty as exc:
            raise RuntimeError(f'fixture child timed out; see {self.log_path}') from exc
        if line is None:
            raise RuntimeError(f'fixture child ended ({self.process.poll()}); see {self.log_path}')
        return json.loads(line)

    def send(self, request):
        self.process.stdin.write(json.dumps(request) + '\n')
        self.process.stdin.flush()

    def post(self, *, origin, path, headers, body):
        with self.lock:
            self.send({'op': 'post', 'origin': origin, 'path': path, 'headers': headers, 'body': body})
            return self.receive()


@contextmanager
def api_process(python: Path, tree: Path, arm_dir: Path):
    log_path = arm_dir / 'api-fixture.log'
    command = [str(python), '-BI', '-X', 'utf8', '-u', str(HERE / 'api_fixture.py'), str(tree)]
    with tempfile.TemporaryDirectory(prefix='flask-', dir=arm_dir) as temp, log_path.open('wb') as log:
        scratch = Path(temp).resolve()
        proc = subprocess.Popen(command, cwd=scratch, env=child_environment(scratch), text=True, encoding='utf-8',
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)
        child = Child(proc, log_path)
        try:
            yield child, child.receive(timeout=90)
            child.send({'op': 'stop'})
            assert proc.wait(timeout=15) == 0, f'fixture child failed; see {log_path}'
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=15)
            child.reader.join(timeout=5)
            proc.stdin.close()
            proc.stdout.close()


def browser_isolation():
    """Reuse the training probe's auditably deny-only proxy and temp-profile setup."""
    return load_probe(HERE.parent / 'worker-browser' / 'run.py', '_story_training_isolation')


@contextmanager
def story_site(guard, inputs: dict[str, bytes], api: Child):
    html = ('<!doctype html><meta charset=utf-8><link rel=icon href="data:,">'
            '<title>Classic story Worker fixture</title><script defer src="/' + BRIDGE + '"></script>')
    types = {**guard.TYPES, '.py': 'text/plain; charset=utf-8'}
    fixed_headers = {'Content-Security-Policy': guard.CSP, 'Cache-Control': 'no-store'}
    content = {'/': (html.encode('utf-8'), {**fixed_headers, 'Content-Type': 'text/html; charset=utf-8'}),
               **{'/' + name: (data, {**fixed_headers, 'Content-Type': types[Path(name).suffix]})
                  for name, data in inputs.items()}}

    class Handler(guard.Handler):
        def do_POST(self):
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                length = -1
            if (self.headers.get('Host') != self.server.authority or self.path not in POSTS
                    or not 0 < length <= MAX_BODY or self.headers.get_content_type() != 'application/json'
                    or self.headers.get('Origin') != self.server.origin
                    or self.headers.get('Sec-Fetch-Site') != 'same-origin'):
                self.close_connection = True
                self.server.record('unexpected', self.command, self.path)
                self.reply(404, b'Unknown fixture request', {'Connection': 'close'})
                return
            headers = {name: self.headers[name] for name in ('Cookie', 'Origin', 'Referer', 'Sec-Fetch-Site')
                       if name in self.headers}
            try:
                request_body = self.rfile.read(length).decode('utf-8')
                result = api.post(origin=self.server.origin, path=self.path, headers=headers, body=request_body)
            except Exception as exc:
                self.server.relay_errors.append(str(exc))
                self.reply(502, b'Local fixture test-client error', {})
                return
            cookies_issued = [cookie.partition('=')[0] for cookie in result['cookies']]
            cookie_present = any(part.strip().startswith('session=') for part in headers.get('Cookie', '').split(';'))
            self.server.api_events.append({'path': self.path, 'status': result['status'], 'session': cookie_present,
                                           'cookie_names': cookies_issued})
            if self.path == CHECKPOINT:
                self.server.checkpoint_posts.append(json.loads(request_body))
            body = json.dumps(result['payload'], allow_nan=False).encode('utf-8')
            self.send_response(result['status'])
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            for cookie in result['cookies']:
                self.send_header('Set-Cookie', cookie)
            self.end_headers()
            self.wfile.write(body)

    server = guard.bind_fixture(content)
    server.RequestHandlerClass = Handler
    server.relay_errors, server.api_events, server.checkpoint_posts = [], [], []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def browser_run(guard, edge: Path, arm_dir: Path, inputs: dict[str, bytes], api: Child, matched):
    from playwright.sync_api import Error as BrowserError, sync_playwright

    script = (HERE / 'case.js').read_text(encoding='utf-8')
    reload_script = (HERE / 'restore.js').read_text(encoding='utf-8')
    with guard.serving() as proxy, story_site(guard, inputs, api) as site, guard.temp_env(arm_dir), sync_playwright() as pw:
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
                        page.goto(f'{scheme}://{DENY_NAME}/', wait_until='commit', timeout=3500)
                    except BrowserError:
                        pass
            proxy_before = proxy.snapshot()
            assert CANARIES <= proxy_before.keys(), ('deny proxy canaries missing', proxy_before)
            with browser.new_context(service_workers='block') as context:
                page = context.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(site.origin + '/', wait_until='load', timeout=10000)
                output = page.evaluate(script, {'username': USERNAME, 'password': PASSWORD, 'matched': matched})
                page.reload(wait_until='load', timeout=10000)
                output['fresh_document'] = page.evaluate(reload_script, output['continuity'])
                assert not errors, errors
            version_info = {'edge': browser.version, 'ua': output.pop('ua'), 'playwright': version('playwright')}
        finally:
            browser.close()
        assert not site.relay_errors, site.relay_errors
        journal = site.snapshot()
        expected = {('served', 'GET', '/'): 2, **{
            ('served', 'GET', '/' + key): 2 if key == BRIDGE else 1 for key in DEPLOYED}}
        assert journal == expected, journal
        source_order = [path for tag, method, path in journal if path.startswith('/static/story-engine/src/')]
        assert source_order == ['/' + path for path in SOURCES], source_order
        assert [event['path'] for event in site.api_events] == [LOGIN, START, RESUME, CHECKPOINT, RESUME, START, RESUME]
        assert all(event['status'] == 200 for event in site.api_events), site.api_events
        login, *gated = site.api_events
        assert not login['session'] and 'session' in login['cookie_names'] and all(e['session'] for e in gated)
        assert len(site.checkpoint_posts) == 1
        request = site.checkpoint_posts[0]
        expected_request = {'run_id': output['continuity']['runId'], 'seq': 1, 'kind': 'floor', 'floor': 1,
                            'actions': [output['matched_input']['action']], 'client_digest': output['continuity']['digest'],
                            'prev_digest': ''}
        assert request == expected_request, 'relay HTTP payload differs from raw Worker receipt'
        proxy_after = proxy.snapshot()
        assert all(proxy_after[key] == proxy_before[key] for key in CANARIES)
        return output, {**version_info, 'gets': {path: n for (_, _, path), n in journal.items()},
                        'source_order': source_order, 'http': site.api_events,
                        'canaries': {' '.join(k): proxy_after[k] for k in sorted(CANARIES)},
                        'other_denials_during_fixture': sum(proxy_after.get(k, 0) - proxy_before.get(k, 0)
                                                           for k in proxy_after if k not in CANARIES)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server-python', required=True, type=Path, help='local CPython with the existing Flask stack')
    parser.add_argument('--edge', type=Path, help='installed local msedge.exe (required for the complete gate)')
    parser.add_argument('--preflight-only', action='store_true', help='verify sources and default/login Flask only; no Edge')
    args = parser.parse_args()
    if not __debug__ or not sys.dont_write_bytecode:
        parser.error('run with -B and without -O')
    if not args.preflight_only and args.edge is None:
        parser.error('--edge is required outside --preflight-only')
    python = args.server_python.resolve(strict=True)
    edge = args.edge.resolve(strict=True) if args.edge else None
    assert python.is_file() and (edge is None or edge.is_file())
    a = fixture_assets(ORACLE)
    b = fixture_assets(NEXT, a['roots'])
    assert all(a[key] == b[key] for key in ('assets', 'mods', 'pyodide')), (
        'tracked Worker delivery inputs or official Mod inventory differ across arms')
    arms = {'frozen': (ORACLE, a), 'candidate': (NEXT, b)}
    # Keep the delivered Worker frozen and identify the actual server counterparts.
    provenance = {
        name: {'delivered': sha(a['assets'][path]), 'root': sha(a['roots'][name]),
               'candidate_root': sha(b['roots'][name]),
               'candidate_path': _layout.SERVER_SOURCE_PATHS[name]}
        for name, path in zip(SOURCE_NAMES, SOURCES, strict=True)
    }
    scratch = HERE / '.runs'
    scratch.mkdir(exist_ok=True)
    assert scratch.resolve() == scratch
    out = Path(tempfile.mkdtemp(prefix='preflight-' if args.preflight_only else 'compare-', dir=scratch))
    print('report_dir:', out, flush=True)
    summary = {'pin': PIN, 'preflight_only': args.preflight_only, 'os': platform.platform(),
               'browser_driver_python': platform.python_version(), 'sources': provenance,
               'candidate_story_leaves': {name: sha((NEXT / name).read_bytes())
                                          for name in sorted(_layout.STORY_JOURNAL_SOURCES | _layout.STORY_CARD_SOURCES)},
               'assets': {name: {'sha256': sha(data), 'bytes': len(data)} for name, data in a['assets'].items()},
               'official_mod_count': len(a['mods']), 'pyodide': a['pyodide'], 'arms': {}}
    matched = None
    matched_result = None
    continuity = None
    guard = None if args.preflight_only else browser_isolation()
    for label, (tree, data) in arms.items():
        arm_dir = out / label
        arm_dir.mkdir()
        with api_process(python, tree, arm_dir) as (child, preflight):
            arm = summary['arms'][label] = {'server': preflight}
            if guard is not None:
                output, transport = browser_run(guard, edge, arm_dir, data['assets'], child, matched)
                if matched is None:
                    matched = output['matched_input']
                    matched_result = output['matched_result']
                    continuity = output['contract']
                assert output['matched_result'] == matched_result, f'{label}: identical-input native result differs'
                assert output['contract'] == continuity, f'{label}: ordered legal contract differs'
                assert output['contract']['contentVersion'] == preflight['content_version']
                assert output['fresh_document']['digest'] == output['continuity']['digest']
                write_json(arm_dir / 'transcript.json', output)
                arm.update({'browser': transport, 'timing_ms': output['timing_ms'], 'contract': output['contract'],
                            'verified': {'digest': output['continuity']['digest'], 'seq': output['continuity']['seq'],
                                         'chain_digest': output['continuity']['chain'],
                                         'matched_digest': output['matched_result']['digest']}})
        print(label + ':', json.dumps(arm, ensure_ascii=True), flush=True)
    assert not git(ORACLE, 'status', '--porcelain=v1', '--untracked-files=all'), 'frozen oracle dirtied'
    write_json(out / 'report.json', summary)
    print('PASS (only static/Flask preflight; no Worker)' if args.preflight_only else 'PASS (native classic Worker + verified reload)')


if __name__ == '__main__':
    main()
