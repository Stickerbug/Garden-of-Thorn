"""Fixed maintenance projection and optional in-process HTTP contract; no application import."""

from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path
from runpy import run_path
import os
import subprocess
import sys
from types import CodeType, SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
ORACLE = ROOT.with_name("GTN-audit-source")
PIN = "0e233ac09f5f1802488981a897b0900b59b7fc7d"
PORT = ROOT / "gtn" / "application" / "maintenance_notice.py"
ADMIN_RUNTIME = ROOT / "gtn" / "application" / "admin_command_runtime.py"
SITE_SHELL = ROOT / "gtn" / "transport" / "site_shell_http.py"
NAME = "maintenance_notice_payload"
ENDPOINT = "api_maintenance_notice"
PATH = "/api/maintenance/notice"
FIELDS = ("active", "message", "started_at", "expires_at", "seconds_remaining", "sequence")
TYPES = (bool, str, float, float, int, int)
VERIFY_CURRENT = False
CHECK_HTTP = False


def git(*args: str) -> bytes:
    return subprocess.check_output(
        ["git", "--no-lazy-fetch", "--no-replace-objects", "-C", str(ORACLE), *args], timeout=10,
    )


def function(tree: ast.Module, name: str) -> ast.FunctionDef:
    matches = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name == name]
    if len(matches) != 1 or not isinstance(matches[0], ast.FunctionDef):
        raise AssertionError(f"expected one synchronous top-level definition of {name}")
    return matches[0]


def code_for(function_node: ast.FunctionDef, source: str) -> CodeType:
    node = deepcopy(function_node)
    node.decorator_list.clear()
    return compile(ast.Module(body=[node], type_ignores=[]), source, "exec")


def keep_offline() -> None:
    forbidden = {"app", "db", "eventlet"}
    if not forbidden.isdisjoint(sys.modules):
        raise AssertionError("an application module was already imported")
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    mutations = {"os.mkdir", "os.rmdir", "os.remove", "os.rename", "os.chmod", "os.utime",
                 "os.truncate", "os.link", "os.symlink", "os.system", "os.spawn", "os.exec"}

    def guard(event: str, args: tuple[object, ...]) -> None:
        if ((event == "import" and str(args[0]).partition(".")[0] in forbidden)
                or event.startswith(("socket.", "sqlite3.", "subprocess.", "os.posix_spawn", "os.startfile"))
                or event in mutations or (event == "open" and isinstance(args[2], int) and args[2] & write_flags)):
            raise PermissionError(f"offline maintenance fixture blocked {event}")

    sys.addaudithook(guard)  # Applies after reading local Git objects, until script exit.


def verify_current_setter(host: ast.Module, frozen: ast.Module) -> None:
    name = "set_maintenance_notice"
    owner = "gtn.application.admin_command_runtime"
    imports = [alias for node in host.body if isinstance(node, ast.ImportFrom)
               and node.level == 0 and node.module == owner for alias in node.names if alias.name == name]
    if len(imports) != 1 or imports[0].asname not in (None, name):
        raise AssertionError("maintenance setter must bind to its current command owner")

    # These late-bound ports supply the same host values as the frozen function's globals.
    port_names = {
        "_MAINTENANCE_NOTICE_LOCK", "_MAINTENANCE_NOTICE", "maintenance_notice_payload",
        "socketio", "send_system_broadcast", "admin_event",
    }
    bindings = next(node.value for node in host.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == "_ADMIN_COMMAND_RUNTIME_PORTS"
                            for target in node.targets))
    assert isinstance(bindings, ast.Call)
    callbacks = {keyword.arg: keyword.value for keyword in bindings.keywords}
    for port_name in port_names:
        expected = ast.parse(f"lambda: {port_name}", mode="eval").body
        if ast.dump(callbacks[port_name]) != ast.dump(expected):
            raise AssertionError(f"unexpected maintenance command port binding: {port_name}")

    class UnwrapPorts(ast.NodeTransformer):
        def visit_Call(self, node: ast.Call) -> ast.AST:
            callee = node.func
            if (not node.args and not node.keywords and isinstance(callee, ast.Attribute)
                    and isinstance(callee.value, ast.Name) and callee.value.id == "_PORTS"
                    and callee.attr in port_names):
                return ast.Name(id=callee.attr, ctx=ast.Load())
            return self.generic_visit(node)

    runtime = ast.parse(ADMIN_RUNTIME.read_bytes(), filename=str(ADMIN_RUNTIME))
    current = UnwrapPorts().visit(function(runtime, name))
    if ast.dump(current) != ast.dump(function(frozen, name)):
        raise AssertionError("maintenance command behavior changed beyond resolving host ports")


def setUpModule() -> None:
    global FROZEN, CANDIDATE, ROUTE, BUILD
    if not (sys.flags.isolated and sys.dont_write_bytecode):
        raise AssertionError("run this contract with -I -B")
    if git("rev-parse", "HEAD").decode("ascii").strip() != PIN:
        raise AssertionError(f"expected frozen oracle at {PIN}")
    source = f"{PIN}:app.py"
    tree = ast.parse(git("cat-file", "blob", source), filename=source)
    original = function(tree, NAME)
    route = function(tree, ENDPOINT)
    registration = ast.parse(f"app.route({PATH!r}, methods=['GET'])", mode="eval").body
    if [ast.dump(item) for item in route.decorator_list] != [ast.dump(registration)]:
        raise AssertionError("unexpected frozen route registration")

    # There is no policy added to the projection: keep the old statement order verbatim.
    projection = function(ast.parse(PORT.read_bytes(), filename=str(PORT)), "build_maintenance_notice_payload")
    if [ast.dump(s) for s in projection.body[1:]] != [ast.dump(s) for s in original.body[2:]]:
        raise AssertionError("projection is not the frozen body after clock resolution")
    splice = deepcopy(original)
    delegate = ast.parse("return build_maintenance_notice_payload(notice, current=current)").body[0]
    splice.body = splice.body[:2] + [delegate]
    if VERIFY_CURRENT:
        path = ROOT / "app.py"
        current = ast.parse(path.read_bytes(), filename=str(path))
        imports = [alias for node in current.body if isinstance(node, ast.ImportFrom) and node.level == 0
                   and node.module == "gtn.application.maintenance_notice"
                   for alias in node.names if alias.name == "build_maintenance_notice_payload" and alias.asname is None]
        if len(imports) != 1:
            raise AssertionError("expected one direct builder import in the current app")
        candidate = function(current, NAME)
        if ast.dump(candidate) != ast.dump(splice):
            raise AssertionError("current wrapper must keep its signature and original clock resolution")
        for name in ("current_maintenance_notice", "send_system_broadcast"):
            if ast.dump(function(current, name)) != ast.dump(function(tree, name)):
                raise AssertionError(f"maintenance host behavior changed: {name}")
        verify_current_setter(current, tree)
        splice = candidate

    keep_offline()
    BUILD = run_path(str(PORT))["build_maintenance_notice_payload"]
    FROZEN = code_for(original, source)
    CANDIDATE = code_for(splice, "maintenance projection splice")
    ROUTE = code_for(route, source)


def project(code: CodeType, notice: object, now: object = None, *, clock=None):
    if clock is None:
        def clock():
            raise AssertionError("explicit now must not read the clock")

    namespace = {"__builtins__": {"str": str, "float": float, "bool": bool, "int": int, "max": max},
                 "time": SimpleNamespace(time=clock), "build_maintenance_notice_payload": BUILD}
    exec(code, namespace)
    return namespace[NAME](notice, now=now)


class Notice:
    """Only dict-like, not a dict or Mapping; records short-circuit/read order."""

    def __init__(self, values, trace, *, truthy=True):
        self.values, self.trace, self.truthy = values, trace, truthy

    def __bool__(self):
        self.trace.append("bool")
        return self.truthy

    def get(self, key):
        self.trace.append(key)
        return self.values.get(key)


class BrokenMessage:
    def __str__(self):
        raise ValueError("message conversion")


class ProjectionContract(unittest.TestCase):
    def test_literal_payloads_preserve_fields_and_legacy_rounding(self) -> None:
        blank = (False, "", 0.0, 0.0, 0, 0)
        base = {"message": "维护", "started_at": 997.5, "sequence": 7}
        cases = (
            ("no snapshot", None, 1000, blank),
            ("empty", {}, 1000, blank),
            ("falsey non-mapping", [], 1000, blank),
            ("falsey values", {"message": 0, "expires_at": False, "started_at": "", "sequence": None}, 1000, blank),
            ("active", dict(base, expires_at=1002.25), 1000, (True, "维护", 997.5, 1002.25, 3, 7)),
            ("sub-millisecond remainder", dict(base, expires_at=1000.0005), 1000,
             (True, "维护", 997.5, 1000.0005, 0, 7)),
            ("over rounding threshold", dict(base, expires_at=1000.0015), 1000,
             (True, "维护", 997.5, 1000.0015, 1, 7)),
            ("below next-second threshold", dict(base, expires_at=1001.0005), 1000,
             (True, "维护", 997.5, 1001.0005, 1, 7)),
            ("over next-second threshold", dict(base, expires_at=1001.0015), 1000,
             (True, "维护", 997.5, 1001.0015, 2, 7)),
            ("equal expiry", dict(base, expires_at=1002.25), 1002.25, (False, "", 997.5, 1002.25, 0, 7)),
            ("past expiry", dict(base, expires_at=1002.25), 1003, (False, "", 997.5, 1002.25, 0, 7)),
            ("no message", dict(base, expires_at=1002.25, message=""), 1000, (False, "", 997.5, 1002.25, 0, 7)),
            ("future start is not a gate", dict(base, expires_at=1002, started_at=1001), 1000,
             (True, "维护", 1001.0, 1002.0, 2, 7)),
            ("host coercions", {"message": 7, "expires_at": "1002.25", "started_at": "997", "sequence": "014"},
             "1000", (True, "7", 997.0, 1002.25, 3, 14)),
        )
        for role, code in (("frozen", FROZEN), ("splice", CANDIDATE)):
            for label, notice, now, expected in cases:
                with self.subTest(role=role, case=label):
                    before = deepcopy(notice)
                    result = project(code, notice, now)
                    self.assertEqual(tuple(result.items()), tuple(zip(FIELDS, expected)))
                    self.assertEqual(tuple(map(type, result.values())), TYPES)
                    self.assertEqual(notice, before)

    def test_dict_like_get_and_clock_order(self) -> None:
        for code in (FROZEN, CANDIDATE):
            trace = []

            def clock():
                trace.append("clock")
                return 1000.0

            value = Notice({"message": "maintenance", "expires_at": 1003, "started_at": 999, "sequence": 2}, trace)
            self.assertEqual(project(code, value, clock=clock), dict(zip(FIELDS, (True, "maintenance", 999.0, 1003.0, 3, 2))))
            self.assertEqual(trace, ["clock", "bool", "message", "bool", "expires_at", "bool", "started_at", "bool", "sequence"])
            trace.clear()
            self.assertEqual(project(code, Notice({}, trace, truthy=False), now=1000), dict(zip(FIELDS, (False, "", 0.0, 0.0, 0, 0))))
            self.assertEqual(trace, ["bool"] * 4)

    def test_ordered_errors_are_not_swallowed_or_normalized(self) -> None:
        visited = ["bool", "message", "bool", "expires_at", "bool", "started_at", "bool", "sequence"]
        base = {"message": "maintenance", "expires_at": 1003, "started_at": 999, "sequence": 2}
        cases = (
            ("bad now", dict(base, message=BrokenMessage()), "bad-now", ValueError, "bad-now", []),
            ("bad message", dict(base, message=BrokenMessage(), expires_at="bad-expires"), 1000,
             ValueError, "message conversion", visited[:2]),
            ("bad expiry", dict(base, expires_at="bad-expires", started_at="bad-start"), 1000,
             ValueError, "bad-expires", visited[:4]),
            ("bad inactive start", dict(base, message="", started_at="bad-start", sequence="bad-seq"), 1000,
             ValueError, "bad-start", visited[:6]),
            ("duration overflow before sequence", dict(base, expires_at=float("inf"), sequence="bad-seq"), 1000,
             OverflowError, "infinity", visited[:6]),
            ("bad inactive sequence", dict(base, message="", sequence="bad-seq"), 1000,
             ValueError, "bad-seq", visited),
        )
        for role, code in (("frozen", FROZEN), ("splice", CANDIDATE)):
            for label, notice, now, kind, text, expected_trace in cases:
                with self.subTest(role=role, case=label):
                    trace = []
                    with self.assertRaisesRegex(kind, text):
                        project(code, Notice(notice, trace), now)
                    self.assertEqual(trace, expected_trace)
            with self.assertRaisesRegex(AttributeError, "get"):
                project(code, ["truthy non-mapping"], now=1000)


def invoke_asgi(app, method: str) -> tuple[int, dict[str, str], bytes]:
    """Drive a finite ASGI request directly; fail if fixture work yields for I/O."""
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1", "method": method, "scheme": "http", "root_path": "",
        "path": PATH, "raw_path": PATH.encode("ascii"), "query_string": b"",
        "headers": [(b"host", b"fixture.invalid")], "server": ("fixture.invalid", 80), "client": None,
    }
    sent = []
    received = False

    async def receive():
        nonlocal received
        if received:
            return {"type": "http.disconnect"}
        received = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    request = app(scope, receive, send)
    try:
        request.send(None)
    except StopIteration:
        pass
    else:
        raise AssertionError("local fixture unexpectedly suspended")
    finally:
        request.close()
    if ([message["type"] for message in sent] != ["http.response.start", "http.response.body"]
            or sent[1].get("more_body")):
        raise AssertionError(f"unexpected finite ASGI response: {sent!r}")
    headers = {key.decode("ascii").lower(): value.decode("latin-1") for key, value in sent[0]["headers"]}
    return sent[0]["status"], headers, sent[1]["body"]


class HttpFixtureContract(unittest.TestCase):
    def test_read_only_get_and_head(self) -> None:
        if not CHECK_HTTP:
            self.skipTest("pass --http with the isolated Flask and Starlette dependencies")
        import json

        from flask import Flask, jsonify
        from starlette.applications import Starlette
        from starlette.requests import Request
        from starlette.responses import Response
        from starlette.routing import Route

        current_shell = run_path(str(SITE_SHELL)) if VERIFY_CURRENT else None
        cases = (
            ("blank", None, 1000.0,
             b'{"active":false,"expires_at":0.0,"message":"","seconds_remaining":0,"sequence":0,"started_at":0.0}\n'),
            ("active", {"message": "维护", "started_at": 997.5, "expires_at": 1002.25, "sequence": 7}, 1000.0,
             br'{"active":true,"expires_at":1002.25,"message":"\u7ef4\u62a4","seconds_remaining":3,"sequence":7,"started_at":997.5}' + b"\n"),
            ("active with zero seconds", {"message": "维护", "started_at": 997.5, "expires_at": 1000.0005, "sequence": 7},
             1000.0, br'{"active":true,"expires_at":1000.0005,"message":"\u7ef4\u62a4","seconds_remaining":0,"sequence":7,"started_at":997.5}' + b"\n"),
            ("expired", {"message": "维护", "started_at": 997.5, "expires_at": 1002.25, "sequence": 7}, 1002.25,
             b'{"active":false,"expires_at":1002.25,"message":"","seconds_remaining":0,"sequence":7,"started_at":997.5}\n'),
        )
        for label, snapshot, now, expected in cases:
            before = deepcopy(snapshot)
            reads = []

            def frozen_snapshot():
                reads.append("wsgi")
                return project(FROZEN, snapshot, now)

            flask_app = Flask("__maintenance_fixture__", static_folder=None)
            namespace = {"__builtins__": {}, "jsonify": jsonify, "current_maintenance_notice": frozen_snapshot}
            exec(ROUTE, namespace)
            flask_app.add_url_rule(PATH, view_func=namespace[ENDPOINT], methods=["GET"])
            client = flask_app.test_client(use_cookies=False)
            current_client = None
            if current_shell is not None:
                def current_snapshot():
                    reads.append("current")
                    return project(CANDIDATE, snapshot, now)

                current_app = Flask("__current_maintenance_fixture__", static_folder=None)
                ports = current_shell["MaintenanceNoticeHttpPorts"](current_maintenance_notice=current_snapshot)
                current_shell["install_maintenance_notice_api"](current_app, ports=ports)
                self.assertEqual(
                    [(rule.rule, rule.endpoint, rule.methods) for rule in current_app.url_map.iter_rules()],
                    [(PATH, ENDPOINT, {"GET", "HEAD", "OPTIONS"})],
                )
                current_client = current_app.test_client(use_cookies=False)

            async def notice(request: Request) -> Response:
                reads.append("asgi")
                payload = BUILD(snapshot, current=now)
                # Fixture-only explicit legacy JSON representation; Starlette defaults differ.
                body = (json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
                # Emit no ASGI body for HEAD while retaining the GET representation length.
                return Response(content=b"" if request.method == "HEAD" else body, media_type="application/json",
                                headers={"Cache-Control": "no-store", "Content-Length": str(len(body))})

            native = Starlette(routes=[Route(PATH, notice, methods=["GET"])])
            for method in ("GET", "HEAD"):
                with self.subTest(case=label, method=method):
                    old = client.open(PATH, method=method)
                    new_status, new_headers, new_body = invoke_asgi(native, method)
                    old_headers = {key.lower(): value for key, value in old.headers}
                    want_headers = {"cache-control": "no-store", "content-type": "application/json",
                                    "content-length": str(len(expected))}
                    want_body = b"" if method == "HEAD" else expected
                    responses = [(old.status_code, old_headers, old.data), (new_status, new_headers, new_body)]
                    if current_client is not None:
                        current_response = current_client.open(PATH, method=method)
                        headers = {key.lower(): value for key, value in current_response.headers}
                        responses.append((current_response.status_code, headers, current_response.data))
                    for status, headers, body in responses:
                        self.assertEqual(status, 200)
                        self.assertEqual({key: headers.get(key) for key in want_headers}, want_headers)
                        self.assertNotIn("set-cookie", headers)
                        self.assertEqual(body, want_body)
            expected_reads = ["wsgi", "asgi"]
            if current_client is not None:
                expected_reads.append("current")
            self.assertEqual(reads, expected_reads * 2)
            self.assertEqual(snapshot, before)


if __name__ == "__main__":
    if "--verify-current" in sys.argv:
        sys.argv.remove("--verify-current")
        VERIFY_CURRENT = True
    if "--http" in sys.argv:
        sys.argv.remove("--http")
        CHECK_HTTP = True
    unittest.main()
