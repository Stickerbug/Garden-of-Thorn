"""Loopback fixture, deny-only proxy and isolated browser profile."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from errno import EADDRINUSE
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from random import SystemRandom
import tempfile
from threading import Lock, Thread
from urllib.parse import urlsplit


TYPES = {'.js': 'text/javascript; charset=utf-8', '.wasm': 'application/wasm',
         '.zip': 'application/zip', '.json': 'application/json'}
CSP = ("default-src 'none'; script-src 'self' 'unsafe-eval'; worker-src 'self'; "
       "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'")
BROWSER_FIXTURE_PORTS = range(49152, 65536)
BROWSER_PORT_ATTEMPTS = 32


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
    raise RuntimeError('No free high loopback port for browser fixture') from last_collision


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
    # Chromium's profile socket uses a short filesystem path on Linux.
    profile_parent = run_dir if os.name == 'nt' else None
    with tempfile.TemporaryDirectory(prefix='browser-', dir=profile_parent) as tmp:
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
