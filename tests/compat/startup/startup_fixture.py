"""Scripted startup responses atop the read-only S0 loopback fixture."""

import json
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from fixture import API, CARD_ID, Handler, Server  # noqa: E402

VANILLA = "Vanilla Cards.gtnmod"
EXTRA = "Startup Fixture Expansion.gtnmod"
ACCOUNT = {"id": 918273, "username": "startup_synthetic", "nickname": "Startup fixture only"}
COOKIE_NAME, COOKIE_VALUE = "startup_session", "fixture-only"
STARTUP = ("/api/mods", "/api/cards", "/api/opening-events", "/api/auth/me")
SESSION_READS = {
    "/api/battle-pass": {"success": True, "active": False},
    "/api/client-settings": {"settings": {}, "updated_at": ""},
    "/api/social/friends": {"friends": [], "incoming": [], "outgoing": [], "unread_count": 0},
    "/api/social/unread": {"unread_count": 0},
    "/api/feedback/summary": {"is_staff": False, "unread_count": 0},
}
DELAYS = {"/api/mods": .165, "/api/cards": .65, "/api/opening-events": .35, "/api/auth/me": .17}
BASE_STORAGE = {"gtn_seen_intro": "1", "gtn_home_ui": "simple", "gtn_lang": "zh",
                "gtn_theme": "light", "gtn_landscape_mode": "0"}


@dataclass(frozen=True)
class Case:
    name: str
    disabled: tuple | None = None
    warm: bool = False
    session: bool = False
    cached_account: bool = False
    shift: bool = False
    rollover: bool = False
    failures: dict = field(default_factory=dict)

    @property
    def selected(self):
        # None is a clean official default. An empty tuple explicitly enables every Mod.
        return (EXTRA,) if self.disabled is None else self.disabled

    @property
    def after_mods(self):
        return (EXTRA,) if self.name == "reconcile-session" else self.selected

    def payload(self, url_path, disabled, epoch):
        label = "base" if EXTRA in disabled else "extra"
        if url_path == "/api/cards":
            cardid = f"startup-card-{label}-{epoch}"
            return {cardid: {**API["/api/cards"][CARD_ID], "id": cardid}}
        return {"events": [{"id": f"startup-event-{label}-{epoch}", "name_cn": "合成开局事件"}],
                "magic_pool": [{"id": f"startup-magic-{label}-{epoch}"}],
                "custom_tags": [], "custom_statuses": []}

    def storage(self):
        values = dict(BASE_STORAGE)
        if self.disabled is not None:
            values.update({"gtn_disabled_mods": json.dumps(self.disabled, separators=(",", ":")),
                           "gtn_v11_dlc_default_v1": "1", "gtn_official_mod_default_v2": "1",
                           "gtn_official_mod_default_v3": "1", "preferred_mode": "ranked_1v1",
                           "gtn_known_official_mods": json.dumps([VANILLA] if self.name == "reconcile-session"
                                                                else [EXTRA, VANILLA], separators=(",", ":"))})
        if self.warm:
            for path, kind in (("/api/cards", "cards"), ("/api/opening-events", "opening_events")):
                values[key(kind, self.after_mods)] = json.dumps({"ts": 1, "data": self.payload(path, self.after_mods, "seed")})
        if self.cached_account:
            values["gtn_account_user"] = json.dumps(ACCOUNT)
        return values


def key(kind, disabled):
    label = ",".join(sorted(disabled)) or "none"
    return f"gtn_{kind}_cache_v12_casual_1v1_{label}_official"


CASES = {c.name: c for c in (
    Case("cold-stable"),
    Case("warm-mod", disabled=(), warm=True),
    Case("cold-opening-503", failures={"/api/opening-events": 503}),
    Case("cold-upstream-503", failures={"/api/mods": 503, "/api/cards": 503}),
    Case("warm-fault-session", disabled=(), warm=True, session=True, cached_account=True,
         failures={"/api/cards": 503, "/api/opening-events": 503, "/api/auth/me": 503}),
    Case("reconcile-session", disabled=(), session=True),
    Case("selection-shift", shift=True),
    Case("epoch-rollover", rollover=True),
)}


class StartupHandler(Handler):
    def serve(self):
        server = self.server
        parsed = urlsplit(self.path)
        origin = urlsplit(server.origin).netloc
        if parsed.netloc or parsed.scheme or self.headers.get("Host") != origin:
            return self.deny()
        path = parsed.path
        if path not in STARTUP and path not in SESSION_READS:
            return super().serve()
        case = server.case
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE_NAME)
        except CookieError:
            cookie = None
        signed = bool(case.session and cookie and cookie.value == COOKIE_VALUE)
        methods = ("GET", "PUT") if path == "/api/client-settings" and signed else ("GET",)
        if self.command not in methods or (path in SESSION_READS and not signed):
            self.record(server.unexpected, (self.command, path))
            return self.body(403, b"Synthetic test only")
        self.record(server.requests, (self.command, path))
        if self.command == "PUT":
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16000:
                return self.body(413, b"Synthetic settings too large")
            self.rfile.read(size)  # Never stored or echoed.
        query = parse_qs(parsed.query, keep_blank_values=True)
        data_path = path in STARTUP[1:3]
        if data_path and (set(query) != {"disabled_mods", "match_mode", "mode", "mod_source"}
                          or any(len(v) != 1 for v in query.values())
                          or query["match_mode"] != ["casual_1v1"] or query["mode"] != ["1v1"]
                          or query["mod_source"] != ["official"]):
            self.record(server.unexpected, (self.command, path))
            return self.body(400, b"Unexpected official startup loadout")
        with server.audit_lock:
            epoch = server.epoch
            event = {"method": self.command, "path": path, "query": parsed.query, "epoch": epoch if data_path else None,
                     "recvMs": round(time.perf_counter() * 1000, 2), "syntheticCookie": bool(signed)}
            server.timeline.append(event)
        delay = DELAYS.get(path, 0)
        if case.warm and data_path:
            delay += .65  # Both background replies remain outstanding when auth settles/UI is ready.
        time.sleep(delay)
        status = case.failures.get(path, 200)
        if status != 200:
            payload = {"success": False, "error": "Scripted loopback fault"}
        elif path == "/api/mods":
            payload = [{"filename": f, "category": "official", "card_type_counts": dict.fromkeys(("thorn", "bloom", "root", "guard"), 1)}
                       for f in (VANILLA, EXTRA)]
        elif data_path:
            payload = case.payload(path, tuple(query["disabled_mods"][0].split(",")), epoch)
        elif path == "/api/auth/me":
            payload = {"authenticated": True, "user": ACCOUNT} if signed else API[path]
        else:
            payload = SESSION_READS[path]
        with server.audit_lock:
            event.update({"status": status, "replyMs": round(time.perf_counter() * 1000, 2)})
            if case.rollover and path == "/api/cards":
                server.epoch = "e2"  # Earlier requests use e1, later ones e2. Query does not encode this.
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if data_path:
            self.send_header("X-Fixture-Epoch", epoch)  # Diagnostic only; not a production feature.
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionError):
            pass

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = serve


@contextmanager
def site_for(repo, files, case):
    with Server(repo, files) as server:
        server.RequestHandlerClass = StartupHandler
        server.case = case
        server.timeline = []
        server.epoch = "e1"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def reset(site):
    with site.audit_lock:
        site.requests.clear()
        site.unexpected.clear()
        site.denied.clear()
        site.timeline = []
        site.epoch = "e1"
