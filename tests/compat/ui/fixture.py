"""Loopback-only anonymous UI fixture; never imports the application or opens a DB."""

import gzip
import json
import mimetypes
from collections import Counter
from contextlib import contextmanager
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import unquote, urlsplit

from jinja2 import Environment, FileSystemLoader, TemplateNotFound, select_autoescape
from jinja2.loaders import split_template_path

PINNED = "0e233ac09f5f1802488981a897b0900b59b7fc7d"
ASSET_DIRS = {"assets", "audio", "css", "fonts", "js", "vendor"}
ASSET_SUFFIXES = set(".js .mjs .css .svg .ico .png .jpeg .jpg .avif .webp .gif .woff .woff2 .ttf .otf .wav .ogg .mp3 .webm .mp4".split())
CARD_ID = "s0-ui-card"
API = {
    "/api/auth/me": {"authenticated": False},
    "/api/mods": [],
    "/api/cards": {CARD_ID: {
        "id": CARD_ID, "name_cn": "基线测试牌", "name_en": "S0 fixture card",
        "desc_cn": "只用于回环 UI 测试", "desc_en": "Only for the loopback UI fixture",
        "card_type": "thorn", "rarity": "common", "cost_e": 1, "cost_m": 0,
        "effects": [], "tags": [],
    }},
    "/api/opening-events": {"events": [], "magic_pool": [], "custom_tags": [], "custom_statuses": []},
    "/api/maintenance/notice": {"active": False},
}
# Guest-safe optional readers (their schedules vary); none represents an authenticated account.
OPTIONAL_API = {
    "/api/backgrounds": {"success": False},
    "/api/card-skins": {"success": True, "items": []},
    "/api/changelog": {"version": "s0-local", "items": []},
    "/api/community/feed": {"success": True, "announcements": [], "events": []},
    "/api/rank/season-settlement": {"success": False, "settlement": None},
    "/api/rewards/status": {"success": False},
    "/api/thorn-dew": {"success": False},
    "/api/version": {"version": PINNED[:12]},
}


def web_root(repo, subdir):
    root = repo / subdir
    if not root.is_dir() or root.resolve() != root:
        raise ValueError(f"Expected a physical directory in {repo}: {subdir}")
    return root


class ContainedLoader(FileSystemLoader):
    def __init__(self, root, files):
        super().__init__(str(root))
        self.files = files

    def get_source(self, environment, template):
        path = Path(self.searchpath[0]).joinpath(*split_template_path(template))
        if ("templates/" + template not in self.files or path.resolve() != path
                or not path.is_relative_to(self.searchpath[0])):
            raise TemplateNotFound(template)
        return super().get_source(environment, template)


def render_home(repo, files):
    root = web_root(repo, "templates")
    env = Environment(loader=ContainedLoader(root, files), autoescape=select_autoescape())
    return env.get_template("index.html").render(
        csp_nonce="s0-local", static_version=PINNED[:12], app_version=PINNED[:12],
        changelog_version="s0-local", instance_id="s0-local", beta_mode=False,
        minigame_available=True, minigame_2048_available=True, ai_public_entry_enabled=False,
    ).encode("utf-8")


@lru_cache(maxsize=256)
def static_asset(root, path):
    parts = path.split("/")
    if any(not p or p in (".", "..") or ":" in p or "\\" in p for p in parts):
        return None
    special = path == "data/tips.json"
    if not special and (parts[0] not in ASSET_DIRS or len(parts) < 2):
        return None
    file = root.joinpath(*parts)
    if (file.resolve() != file or not file.is_file()
            or not (special or file.suffix.lower() in ASSET_SUFFIXES)):
        return None
    ext = file.suffix.lower()
    kind = "text/javascript" if ext in (".js", ".mjs") else mimetypes.guess_type(file.name)[0]
    content = file.read_bytes()
    compressed = gzip.compress(content, compresslevel=5, mtime=0) if ext in (".js", ".mjs", ".css", ".svg") else None
    return kind or "application/octet-stream", content, compressed


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def body(self, code, content, kind="text/plain", compressed=False):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionError):
                pass

    def record(self, bucket, key):
        with self.server.audit_lock:
            bucket[key] += 1

    def deny(self):
        # This proxy never forwards, even for numeric IPs or other loopback ports.
        target = urlsplit("//" + self.path if self.command == "CONNECT" else self.path)
        self.record(self.server.denied, (self.command, target.hostname or "<unknown>"))
        self.close_connection = True
        self.body(403, b"Local fixture: destination denied")

    def serve(self):
        if self.server.repo is None:
            return self.deny()
        target = urlsplit(self.path)
        host = f"127.0.0.1:{self.server.server_port}"
        if target.scheme or target.netloc or self.headers.get("Host") != host:
            return self.deny()
        path = unquote(target.path)
        key = (self.command, path)
        self.record(self.server.requests, key)
        if self.command in ("GET", "HEAD"):
            if path == "/":
                return self.body(200, self.server.home, "text/html; charset=utf-8")
            payload = API.get(path, OPTIONAL_API.get(path))
            if payload is not None:
                return self.body(200, json.dumps(payload).encode(), "application/json")
            rel = path.removeprefix("/static/") if path.startswith("/static/") else path.removeprefix("/") if path.startswith("/fonts/") else None
            asset = static_asset(self.server.static, rel) if rel and "static/" + rel in self.server.files else None
            if asset:
                kind, content, zipped = asset
                use_gzip = zipped is not None and "gzip" in self.headers.get("Accept-Encoding", "")
                return self.body(200, zipped if use_gzip else content, kind, use_gzip)
        self.record(self.server.unexpected, key)
        self.close_connection = True
        self.body(404, b"Not part of the synthetic UI fixture")

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = serve
    do_CONNECT = deny


class Server(ThreadingHTTPServer):
    def __init__(self, repo, files):
        self.repo = repo
        self.files = files
        self.audit_lock = Lock()
        self.requests = Counter()
        self.unexpected = Counter()
        self.denied = Counter()
        if repo is not None:
            self.static = web_root(repo, "static")
            self.home = render_home(repo, files)
        super().__init__(("127.0.0.1", 0), Handler)

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server_port}"

    def journal(self):
        with self.audit_lock:
            return {
                label: {f"{method} {target}": count for (method, target), count in sorted(counter.items())}
                for label, counter in (("requests", self.requests), ("unexpected", self.unexpected), ("denied", self.denied))
            }


@contextmanager
def serving(repo=None, files=frozenset()):
    with Server(repo, files) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
