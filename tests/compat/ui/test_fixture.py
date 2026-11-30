"""Network/manifest sentinels that run in the isolated Jinja-only audit venv."""

import json
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path

from fixture import serving

HERE = Path(__file__).resolve().parent


def request(server, method, target):
    client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        client.request(method, target)
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


class FixtureTests(unittest.TestCase):
    def test_anonymous_read_only_manifest(self):
        with tempfile.TemporaryDirectory(prefix="fixture-test-", dir=HERE) as tmp:
            root = Path(tmp).resolve()
            (root / "templates").mkdir()
            (root / "static" / "css").mkdir(parents=True)
            (root / "templates" / "index.html").write_text("{{ app_version }}", encoding="utf-8")
            for name in ("allowed.css", "not-in-manifest.css"):
                (root / "static" / "css" / name).write_text("html {}", encoding="utf-8")
            files = {"templates/index.html", "static/css/allowed.css"}
            with serving(root, files) as server:
                self.assertEqual(request(server, "GET", "/")[0], 200)
                status, body = request(server, "GET", "/api/auth/me")
                self.assertEqual((status, json.loads(body)), (200, {"authenticated": False}))
                self.assertEqual(request(server, "GET", "/static/css/allowed.css"), (200, b"html {}"))
                self.assertEqual(request(server, "GET", "/static/css/not-in-manifest.css")[0], 404)
                self.assertEqual(request(server, "POST", "/api/auth/me")[0], 404)
                self.assertEqual(request(server, "GET", "/api/auth/login")[0], 404)
                self.assertEqual(server.journal()["unexpected"], {
                    "GET /static/css/not-in-manifest.css": 1, "POST /api/auth/me": 1, "GET /api/auth/login": 1,
                })

    def test_deny_proxy_does_not_forward_http_or_connect(self):
        with serving() as proxy:
            self.assertEqual(request(proxy, "GET", "http://fixture-deny.invalid/")[0], 403)
            self.assertEqual(request(proxy, "CONNECT", "fixture-deny.invalid:443")[0], 403)
            self.assertEqual(proxy.journal()["denied"], {"GET fixture-deny.invalid": 1, "CONNECT fixture-deny.invalid": 1})


if __name__ == "__main__":
    unittest.main()
