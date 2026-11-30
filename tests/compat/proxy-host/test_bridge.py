"""Offline checks of the fixture envelope; no certificate, app import, or sockets."""
from collections import deque
import unittest

from bridge import (ADMISSION, IP, Bridge, Exchange, FixtureRejected, Stream, check_auth_body,
                    cookie_names, forwarded, poll_sid, select)

ORIGIN = 'https://127.0.0.1:45000'
AUDIENCE = 'unit-fixture-audience'
BASE = [('Host', '127.0.0.1:45000'), ('Origin', ORIGIN), (ADMISSION, AUDIENCE)]


class ScriptedInput:
    def __init__(self, *chunks):
        self.chunks = deque(chunks)

    def recv(self, length):
        if not self.chunks:
            return b''
        chunk = self.chunks.popleft()
        if len(chunk) > length:
            self.chunks.appendleft(chunk[length:])
        return chunk[:length]


class EnvelopeTests(unittest.TestCase):
    def test_only_scenario_routes(self):
        cases = [('POST', '/api/auth/register', 'register'), ('POST', '/api/auth/login', 'login'),
                 ('GET', '/api/auth/me', 'first_me'),
                 ('GET', '/socket.io/?transport=polling&EIO=4&t=1.2', 'polling_open'),
                 ('GET', '/socket.io/?transport=websocket&EIO=4&sid=unit-id&t=1.2', 'ws_upgrade')]
        for method, target, kind in cases:
            with self.subTest(target=target):
                self.assertEqual(select(method, target).kind, kind)
        for method, target in [('GET', '/'), ('GET', '/api/auth/login'), ('GET', '/api/auth/me?test=1'),
                               ('GET', '/socket.io/?transport=websocket&EIO=4')]:
            with self.subTest(target=target), self.assertRaises(FixtureRejected):
                select(method, target)

    def test_post_preserves_cookie_names_and_derives_one_hop(self):
        route = select('POST', '/api/auth/login')
        rows = BASE + [('Content-Length', '52'), ('Content-Type', 'application/json'),
                       ('Cookie', 'session=unit; gtn_remember=unit')]
        outbound, length = forwarded(rows, route, ORIGIN, IP, AUDIENCE, 'POST')
        sent = dict(outbound)
        self.assertEqual(length, 52)
        self.assertNotIn(ADMISSION, sent)
        self.assertEqual({name: value for name, value in outbound if name.startswith('X-')},
                         {'X-Forwarded-For': IP, 'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': '127.0.0.1:45000'})
        self.assertEqual(cookie_names(sent['Cookie']), ('gtn_remember', 'session'))
        self.assertEqual(sent['Connection'], 'close')

    def test_admission_is_local_and_specific(self):
        route = select('GET', '/api/auth/me')
        for rows, peer in [(BASE[:2], IP), (BASE, '192.0.2.1'),
                           ([('Host', '127.0.0.1:45001'), *BASE[1:]], IP)]:
            with self.subTest(peer=peer, names=[k for k, _ in rows]), self.assertRaises(FixtureRejected):
                forwarded(rows, route, ORIGIN, peer, AUDIENCE, 'GET')

    def test_valid_upgrade_envelope_and_polling_open(self):
        route = select('GET', '/socket.io/?transport=websocket&EIO=4&sid=unit-id')
        ws_fields = [('Connection', 'Upgrade'), ('Upgrade', 'websocket'), ('Sec-WebSocket-Version', '13'),
                     ('Sec-WebSocket-Key', 'dGhlIHNhbXBsZSBub25jZQ==')]
        outgoing, size = forwarded(BASE + ws_fields, route, ORIGIN, IP, AUDIENCE, 'GET')
        self.assertEqual(size, 0)
        self.assertEqual(outgoing[-4:], ws_fields)
        self.assertEqual(poll_sid(b'0{"sid":"unit-id","upgrades":["websocket"]}'), route.sid)

    def test_upstream_no_query_is_allowed_only_from_matched_socket(self):
        bridge = Bridge.__new__(Bridge)
        bridge.origin = ORIGIN
        route = select('POST', '/api/auth/register')
        entry = Exchange('POST', route, (), 'TLSv1.2')
        bridge.links = {(IP, 45001): entry}
        statuses = []
        app = bridge.site(lambda env, start_response: [b'unit'])
        env = {'REMOTE_ADDR': IP, 'REMOTE_PORT': '45001', 'wsgi.url_scheme': 'http',
               'REQUEST_METHOD': 'POST', 'PATH_INFO': route.path, 'HTTP_HOST': '127.0.0.1:45000',
               'HTTP_X_FORWARDED_HOST': '127.0.0.1:45000', 'HTTP_ORIGIN': ORIGIN,
               'HTTP_X_FORWARDED_PROTO': 'https', 'HTTP_X_FORWARDED_FOR': IP}
        start = lambda status, headers: statuses.append(status)
        self.assertEqual(app({**env, 'REMOTE_PORT': '45002'}, start), [b''])
        self.assertEqual(statuses, ['403 Forbidden'])
        self.assertFalse(entry.upstream_seen)
        with self.assertRaisesRegex(AssertionError, 'upstream query differs'):
            app({**env, 'QUERY_STRING': 'not-empty=1'}, start)
        self.assertFalse(entry.upstream_seen)
        self.assertEqual(app(env, start), [b'unit'])
        self.assertTrue(entry.upstream_seen)

    def test_prefetched_bytes_survive_split_head(self):
        stream = Stream(ScriptedInput(b'HTTP/1.1 101 Switching Protocols\r\nUpgr',
                                     b'ade: websocket\r\n\r\n\x81\x04pong'))
        start, headers = stream.head()
        self.assertEqual(start, 'HTTP/1.1 101 Switching Protocols')
        self.assertEqual(headers, [('Upgrade', 'websocket')])
        self.assertEqual(stream.read(6), b'\x81\x04pong')
        self.assertEqual(stream.recv(6), b'')

    def test_auth_posts_are_only_the_designated_synthetic_fixture(self):
        route = select('POST', '/api/auth/register')
        pair = ('unit-owner', 'unit-password')
        check_auth_body(route, b'{"username":"unit-owner","password":"unit-password"}', pair)
        with self.assertRaises(FixtureRejected):
            check_auth_body(route, b'{"username":"ordinary-nonfixture","password":"unit-password"}', pair)


if __name__ == '__main__':
    unittest.main()
