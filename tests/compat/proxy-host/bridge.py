"""Private, two-listener transport fixture; deliberately not a reusable proxy."""
from __future__ import annotations

from dataclasses import dataclass, field
import hmac
from http import HTTPStatus
from http.client import HTTPResponse
from http.cookies import CookieError, SimpleCookie
import json
import re
import secrets
from urllib.parse import parse_qsl

IP = '127.0.0.1'
ADMISSION = 'X-GTN-Proxy-Fixture'
HEAD_LIMIT = 16 * 1024
HTTP_LIMIT = 64 * 1024
WS_LIMIT = 2 * 1024 * 1024
TOKEN = re.compile(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+\Z")
SID = re.compile(r'[A-Za-z0-9_-]{1,96}\Z')
STAMP = re.compile(r'[0-9.]{1,40}\Z')
AUTH = {('POST', '/api/auth/register'): 'register', ('POST', '/api/auth/login'): 'login',
        ('GET', '/api/auth/me'): 'first_me'}
HTTP_RESPONSE_HEADERS = {'content-type', 'cache-control', 'vary', 'set-cookie',
                         'access-control-allow-origin', 'access-control-allow-credentials', 'server-timing'}


class FixtureRejected(ValueError):
    """The request is outside this one scenario, not an application response."""


@dataclass(frozen=True)
class Route:
    kind: str
    path: str
    query: str = ''
    sid: str | None = None


def select(method, target):
    path, delim, query = target.partition('?')
    if not delim and (method, path) in AUTH:
        return Route(AUTH[method, path], path)
    if method != 'GET' or path != '/socket.io/' or not delim or len(query) > 256:
        raise FixtureRejected('not a fixture route')
    try:
        pairs = parse_qsl(query, strict_parsing=True, keep_blank_values=True, max_num_fields=4)
    except ValueError as exc:
        raise FixtureRejected('not a fixture Engine.IO query') from exc
    data = dict(pairs)
    if (len(data) != len(pairs) or data.get('EIO') != '4' or
            not STAMP.fullmatch(data.get('t', '0'))):
        raise FixtureRejected('not a fixture Engine.IO query')
    keys = set(data) - {'t'}
    if keys == {'EIO', 'transport'} and data['transport'] == 'polling':
        return Route('polling_open', path, query)
    if (keys == {'EIO', 'transport', 'sid'} and data['transport'] == 'websocket'
            and SID.fullmatch(data['sid'])):
        return Route('ws_upgrade', path, query, data['sid'])
    raise FixtureRejected('not a polling open or matching upgrade')


def header(rows, name, default=''):
    values = [value for key, value in rows if key.lower() == name.lower()]
    if len(values) > 1:
        raise FixtureRejected('duplicate fixture header: ' + name.lower())
    return values[0] if values else default


def connection_tokens(rows):
    return {x.strip().lower() for x in header(rows, 'Connection').split(',')}


def fixture_cookies(value):
    pairs = [part.strip() for part in value.split(';') if part.strip()]
    jar = SimpleCookie()
    try:
        jar.load(value)
    except CookieError as exc:
        raise FixtureRejected('invalid fixture cookie envelope') from exc
    if len(pairs) != len(jar) or any(part.partition('=')[0] not in jar for part in pairs):
        raise FixtureRejected('invalid fixture cookie envelope')
    return tuple((name, morsel.value) for name, morsel in sorted(jar.items()))


def cookie_names(value):
    return tuple(name for name, _ in fixture_cookies(value))


def forwarded(rows, route, origin, peer_ip, admission, method):
    """Pure request envelope. This is only called on an accepted TLS socket."""
    if peer_ip != IP or header(rows, 'Host') != origin.removeprefix('https://'):
        raise FixtureRejected('fixture host/listener mismatch')
    if header(rows, 'Origin') != origin or not hmac.compare_digest(header(rows, ADMISSION), admission):
        raise FixtureRejected('not a fixture audience')
    if any(key.lower() in {'forwarded', 'transfer-encoding', 'expect'} or
           key.lower().startswith('x-forwarded-') for key, _ in rows):
        raise FixtureRejected('not a fixture header')
    declared = header(rows, 'Content-Length', '0')
    if not re.fullmatch(r'[0-9]{1,5}', declared) or int(declared) > HTTP_LIMIT:
        raise FixtureRejected('not a fixture body length')
    length = int(declared)
    if method == 'POST':
        if not length or header(rows, 'Content-Type') != 'application/json':
            raise FixtureRejected('expected a small JSON fixture POST')
    elif length:
        raise FixtureRejected('fixture GET does not use a request body')
    outgoing = [('Host', origin.removeprefix('https://')), ('Origin', origin),
                ('X-Forwarded-For', peer_ip), ('X-Forwarded-Proto', 'https'),
                ('X-Forwarded-Host', origin.removeprefix('https://'))]
    for name in ('Cookie', 'Content-Type', 'User-Agent'):
        if (value := header(rows, name)):
            outgoing.append((name, value))
    if length:
        outgoing.append(('Content-Length', str(length)))
    if route.kind == 'ws_upgrade':
        if (header(rows, 'Upgrade').lower() != 'websocket' or 'upgrade' not in connection_tokens(rows)
                or header(rows, 'Sec-WebSocket-Version') != '13'):
            raise FixtureRejected('not a WebSocket upgrade envelope')
        key = header(rows, 'Sec-WebSocket-Key')
        if not re.fullmatch(r'[A-Za-z0-9+/]{22}==', key):
            raise FixtureRejected('not a WebSocket handshake key')
        outgoing.extend((('Connection', 'Upgrade'), ('Upgrade', 'websocket'),
                         ('Sec-WebSocket-Version', '13'), ('Sec-WebSocket-Key', key)))
    else:
        if header(rows, 'Upgrade') or 'upgrade' in connection_tokens(rows):
            raise FixtureRejected('upgrade outside reserved fixture route')
        outgoing.append(('Connection', 'close'))
    return outgoing, length


class Stream:
    """Keep any bytes already read past a head for the raw upgraded relay."""
    def __init__(self, sock):
        self.sock = sock
        self.pending = b''

    def head(self):
        while b'\r\n\r\n' not in self.pending:
            if len(self.pending) >= HEAD_LIMIT:
                raise FixtureRejected('oversized fixture head')
            got = self.sock.recv(min(4096, HEAD_LIMIT - len(self.pending)))
            if not got:
                raise EOFError('closed before fixture head')
            self.pending += got
        raw, self.pending = self.pending.split(b'\r\n\r\n', 1)
        start, *fields = raw.decode('ascii').split('\r\n')
        if len(fields) > 32 or any(ord(c) < 32 or ord(c) > 126 for c in start):
            raise FixtureRejected('not a fixture start line')
        rows = []
        for field in fields:
            name, delim, value = field.partition(':')
            if not delim or not TOKEN.fullmatch(name) or any(ord(c) < 32 or ord(c) > 126 for c in value):
                raise FixtureRejected('not a fixture header line')
            rows.append((name, value.strip()))
        return start, rows

    def recv(self, size):
        if self.pending:
            out, self.pending = self.pending[:size], self.pending[size:]
            return out
        return self.sock.recv(size)

    def read(self, length):
        out = bytearray()
        while len(out) < length:
            got = self.recv(length - len(out))
            if not got:
                raise EOFError('closed before fixture body')
            out.extend(got)
        return bytes(out)


def send(sock, start, rows, body=b''):
    head = ''.join(f'{k}: {v}\r\n' for k, v in rows)
    sock.sendall((start + '\r\n' + head + '\r\n').encode('latin-1') + body)


def check_auth_body(route, body, account):
    if route.kind in {'register', 'login'}:
        try:
            data = json.loads(body)
        except (UnicodeError, ValueError) as exc:
            raise FixtureRejected('not fixture account JSON') from exc
        if data != {'username': account[0], 'password': account[1]}:
            raise FixtureRejected('not the designated synthetic account')


def poll_sid(body):
    try:
        marker, rest = body[:1], body[1:].split(b'\x1e', 1)[0]
        data = json.loads(rest)
    except (UnicodeError, ValueError) as exc:
        raise AssertionError('polling response was not an Engine.IO OPEN packet') from exc
    assert marker == b'0' and isinstance(data, dict), 'expected an Engine.IO OPEN packet'
    assert 'websocket' in data.get('upgrades', []), 'upstream did not advertise the upgrade'
    sid = data.get('sid')
    assert isinstance(sid, str) and SID.fullmatch(sid), 'invalid Engine.IO session identifier'
    return sid


@dataclass
class Exchange:
    method: str
    route: Route
    cookies: tuple[str, ...]
    tls: str
    upstream_seen: bool = False
    status: int | None = None
    opened_sid: str | None = None
    relayed: dict[str, int] = field(default_factory=lambda: dict(to_upstream=0, to_client=0))


class Bridge:
    def __init__(self, upstream, ca_dir, *, account, cookies):
        from eventlet import GreenPool, listen
        from eventlet.green import ssl

        assert upstream[0] == IP and type(upstream[1]) is int and upstream[1] > 0
        self.upstream = upstream
        self.account = account
        self.cookies = frozenset(cookies)
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_cert_chain(str(ca_dir / 'server.pem'), str(ca_dir / 'server-key.pem'))
        self.listener = listen((IP, 0), backlog=8)
        self.origin = f'https://{IP}:{self.listener.getsockname()[1]}'
        assert self.listener.getsockname() != self.upstream
        self.admission = secrets.token_urlsafe(24)
        self.links, self.polls = {}, {}
        self.exchanges, self.issues = [], []
        self.pool = GreenPool(8)
        self.acceptor = None

    def start(self):
        from eventlet import spawn

        def accept():
            while True:
                sock, peer = self.listener.accept()
                try:
                    self.pool.spawn_n(self.handle, sock, peer)
                except BaseException:
                    sock.close()
                    raise
        self.acceptor = spawn(accept)

    def close(self):
        from eventlet import Timeout

        if self.acceptor is not None:
            self.acceptor.kill()
        self.listener.close()
        # The client(s) disconnect before this. A leaked relay fails the arm.
        with Timeout(4):
            self.pool.waitall()
        assert not self.links, 'upstream connection was not released'

    def site(self, app):
        """Observe the real plain HTTP leg; accept only its paired bridge socket."""
        def serve(environ, start_response):
            link = (environ.get('REMOTE_ADDR'), int(environ.get('REMOTE_PORT', 0)))
            entry = self.links.get(link)
            if entry is None:
                start_response('403 Forbidden', [('Content-Type', 'text/plain'), ('Content-Length', '0')])
                return [b'']
            assert not entry.upstream_seen and environ['wsgi.url_scheme'] == 'http', 'not plain upstream HTTP'
            assert environ['REQUEST_METHOD'] == entry.method and environ['PATH_INFO'] == entry.route.path
            # WSGI may omit QUERY_STRING when empty; Eventlet does for an ordinary no-query route.
            assert environ.get('QUERY_STRING', '') == entry.route.query, 'upstream query differs'
            host = self.origin.removeprefix('https://')
            assert environ.get('HTTP_HOST') == environ.get('HTTP_X_FORWARDED_HOST') == host
            assert environ.get('HTTP_ORIGIN') == self.origin
            assert environ.get('HTTP_X_FORWARDED_PROTO') == 'https' and environ.get('HTTP_X_FORWARDED_FOR') == IP
            assert 'HTTP_X_GTN_PROXY_FIXTURE' not in environ
            assert cookie_names(environ.get('HTTP_COOKIE', '')) == entry.cookies
            entry.upstream_seen = True
            return app(environ, start_response)
        return serve

    @property
    def client_headers(self):
        return {ADMISSION: self.admission}

    def handle(self, raw, peer):
        from eventlet import Timeout

        front = None
        entry = None
        try:
            with Timeout(24):
                if peer[0] != IP or len(self.exchanges) >= 32:
                    raise FixtureRejected('fixture peer or request budget')
                raw.settimeout(10)
                front = self.tls.wrap_socket(raw, server_side=True)
                version = front.version()
                assert version in {'TLSv1.2', 'TLSv1.3'}, 'expected a negotiated TLS connection'
                client = Stream(front)
                line, rows = client.head()
                fields = line.split(' ')
                if len(fields) != 3 or fields[2] != 'HTTP/1.1':
                    raise FixtureRejected('fixture requires ordinary HTTP/1.1')
                method, target, _ = fields
                route = select(method, target)
                outbound, length = forwarded(rows, route, self.origin, peer[0], self.admission, method)
                cookie_pairs = fixture_cookies(header(rows, 'Cookie'))
                cookies = tuple(name for name, _ in cookie_pairs)
                if not set(cookies) <= self.cookies:
                    raise FixtureRejected('not a fixture cookie name')
                if route.kind == 'ws_upgrade':
                    previous = self.polls.pop(route.sid, None)
                    if previous != cookie_pairs:
                        raise FixtureRejected('upgrade not paired to fixture polling')
                body = client.read(length)
                check_auth_body(route, body, self.account)
                if client.pending:
                    raise FixtureRejected('fixture accepts one HTTP request per TLS connection')
                entry = Exchange(method, route, cookies, version)
                self.exchanges.append(entry)
                self.forward(client, entry, outbound, body, target)
        except (Timeout, OSError, EOFError, ValueError, AssertionError) as exc:
            kind = entry.route.kind if entry else 'admission/head'
            self.issues.append(f'{kind}: {type(exc).__name__}: {exc}')
            if front is not None and (entry is None or entry.status is None):
                error = 400 if isinstance(exc, FixtureRejected) else 502
                try:
                    send(front, f'HTTP/1.1 {error} {HTTPStatus(error).phrase}',
                         [('Content-Length', '0'), ('Connection', 'close')])
                except OSError:
                    pass
        finally:
            (front if front is not None else raw).close()

    def forward(self, client, entry, headers, body, target):
        from eventlet.green import socket

        with socket.create_connection(self.upstream, timeout=10) as upstream:
            link = upstream.getsockname()
            assert link[0] == IP and link not in self.links
            self.links[link] = entry
            try:
                send(upstream, f'{entry.method} {target} HTTP/1.1', headers, body)
                if entry.route.kind == 'ws_upgrade':
                    self.upgrade(client, Stream(upstream), entry)
                else:
                    self.http(client, upstream, entry, fixture_cookies(header(headers, 'Cookie')))
            finally:
                self.links.pop(link)

    def http(self, client, upstream, entry, cookie_pairs):
        # HTTPResponse handles normal Content-Length or chunked upstream framing.
        with HTTPResponse(upstream, method=entry.method) as response:
            response.begin()
            body = response.read(HTTP_LIMIT + 1)
            assert len(body) <= HTTP_LIMIT, 'oversized fixture upstream response'
            assert entry.upstream_seen, f'no matching request on the upstream listener (HTTP {response.status})'
            entry.status = response.status
            if entry.route.kind == 'polling_open' and entry.status == 200:
                entry.opened_sid = poll_sid(body)
                assert entry.opened_sid not in self.polls
                self.polls[entry.opened_sid] = cookie_pairs
            # Preserve multiple Set-Cookie lines and their opaque values; no redirects are enabled.
            rows = [(k, v) for k, v in response.getheaders() if k.lower() in HTTP_RESPONSE_HEADERS]
            rows.extend((('Content-Length', str(len(body))), ('Connection', 'close')))
            send(client.sock, f'HTTP/1.1 {entry.status} {HTTPStatus(entry.status).phrase}', rows, body)

    def upgrade(self, client, upstream, entry):
        start, rows = upstream.head()
        parts = start.split(' ', 2)
        assert len(parts) == 3 and parts[0] == 'HTTP/1.1' and parts[1].isdigit(), 'invalid upstream status line'
        assert entry.upstream_seen, 'no matching upgrade on the upstream listener'
        code = int(parts[1])
        if code != 101:
            raise AssertionError(f'expected upstream 101; got {code}')
        assert header(rows, 'Upgrade').lower() == 'websocket' and 'upgrade' in connection_tokens(rows)
        assert header(rows, 'Sec-WebSocket-Accept'), 'upstream did not return a WebSocket handshake'
        entry.status = code
        send(client.sock, start, rows)  # This is the actual upstream 101, not generated by the test.
        self.relay(client, upstream, entry)

    @staticmethod
    def relay(client, upstream, entry):
        from eventlet import Event, spawn

        finished, errors = Event(), []

        def pump(src, dest, key):
            try:
                while chunk := src.recv(4096):
                    if entry.relayed[key] + len(chunk) > WS_LIMIT:
                        raise ValueError('fixture relay byte budget exceeded')
                    dest.sock.sendall(chunk)
                    entry.relayed[key] += len(chunk)
            except (OSError, ValueError) as exc:
                errors.append(exc)
            finally:
                if not finished.ready():
                    finished.send()

        pumps = (spawn(pump, client, upstream, 'to_upstream'), spawn(pump, upstream, client, 'to_client'))
        try:
            finished.wait()
            if errors:
                raise errors[0]
        finally:
            for pump_thread in pumps:
                if not pump_thread.dead:
                    pump_thread.kill()
