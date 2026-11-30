"""Offline fixed-value and pinned AST checks; never import either app or security module."""

from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path
from runpy import run_path
import subprocess
import sys
from types import CodeType, SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[3]
ORACLE = ROOT.with_name("GTN-audit-source")
PIN = "0e233ac09f5f1802488981a897b0900b59b7fc7d"
SECONDS = 1_700_000_000.1259766
MILLIS = 1_700_000_000_125
SYNTHETIC_SID = "synthetic-latency-sid"


def oracle_git(*args: str) -> bytes:
    return subprocess.check_output(
        ["git", "--no-lazy-fetch", "--no-replace-objects", "-C", str(ORACLE), *args], timeout=10,
    )


def get_definition(tree: ast.Module, path: str, name: str) -> ast.FunctionDef:
    matches = [node for node in tree.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name]
    if len(matches) != 1 or not isinstance(matches[0], ast.FunctionDef):
        raise AssertionError(f"expected one synchronous top-level {name} in {path}")
    return matches[0]


def code_for(node: ast.FunctionDef, path: str) -> CodeType:
    node = deepcopy(node)
    node.decorator_list.clear()
    return compile(ast.Module(body=[node], type_ignores=[]), path, "exec")


class LatencyPongContract(unittest.TestCase):
    verify_current = False

    @classmethod
    def setUpClass(cls) -> None:
        if not sys.flags.isolated or not sys.dont_write_bytecode:
            raise AssertionError("run this contract with -I -B")
        if oracle_git("rev-parse", "HEAD").decode("ascii").strip() != PIN:
            raise AssertionError(f"expected pinned oracle {PIN}")

        app_path = f"{PIN}:app.py"
        security_path = f"{PIN}:security.py"
        app_tree = ast.parse(oracle_git("cat-file", "blob", app_path), filename=app_path)
        security_tree = ast.parse(oracle_git("cat-file", "blob", security_path), filename=security_path)
        frozen = get_definition(app_tree, app_path, "on_latency_ping")
        validator = get_definition(security_tree, security_path, "validate_int")
        registration = ast.parse("socketio.on('latency_ping')", mode="eval").body
        if [ast.dump(d) for d in frozen.decorator_list] != [ast.dump(registration)] or validator.decorator_list:
            raise AssertionError("unexpected frozen handler registration or validator decorator")

        # Only substitute the final send argument. The rest of the frozen body, including
        # the order of validation and the exception/fallback branch, remains independent.
        splice = deepcopy(frozen)
        splice.body[-1] = ast.parse("emit('latency_pong', build_latency_pong(safe_t, now=time.time))").body[0]
        if cls.verify_current:
            current = ROOT / "app.py"
            current_tree = ast.parse(current.read_bytes(), filename=str(current))
            imports = [alias for node in current_tree.body if isinstance(node, ast.ImportFrom)
                       and node.level == 0 and node.module == "gtn.transport.latency_pong"
                       for alias in node.names if alias.name == "build_latency_pong" and alias.asname is None]
            if len(imports) != 1:
                raise AssertionError("expected one direct import of build_latency_pong")
            candidate = get_definition(current_tree, str(current), "on_latency_ping")
            if ast.dump(candidate) != ast.dump(splice):
                raise AssertionError("current latency handler differs outside the intended payload splice")
            splice = candidate
        cls.legacy_code = code_for(frozen, app_path)
        cls.candidate_code = code_for(splice, "latency payload splice")
        cls.validator_code = code_for(validator, security_path)
        namespace = run_path(str(ROOT / "gtn" / "transport" / "latency_pong.py"))
        cls.build_payload = staticmethod(namespace["build_latency_pong"])

    def test_fixed_payload_and_one_clock_call_per_fresh_result(self) -> None:
        calls: list[str] = []

        def clock() -> float:
            calls.append("clock")
            return SECONDS if len(calls) == 1 else 1_700_000_070.987793

        first = self.build_payload(20, now=clock)
        self.assertEqual(first, {"t": 20, "server_time": MILLIS})
        self.assertEqual(calls, ["clock"])
        second = self.build_payload(None, now=clock)
        self.assertEqual(second, {"t": None, "server_time": 1_700_000_070_987})
        self.assertEqual(calls, ["clock", "clock"])
        self.assertIsNot(first, second)
        self.assertIs(type(first["server_time"]), int)
        self.assertIs(type(second["server_time"]), int)

    def run_case(self, code: CodeType, data: object, allow: bool) -> tuple[list[str], list[tuple[str, dict]]]:
        calls: list[str] = []
        sends: list[tuple[str, dict]] = []
        scope = {"__builtins__": {"ValueError": ValueError, "TypeError": TypeError, "bool": bool,
                                  "dict": dict, "int": int, "isinstance": isinstance}}
        exec(self.validator_code, scope)
        original_validate = scope["validate_int"]

        def budget(key: str, *, limit: int, window: int) -> bool:
            self.assertEqual((key, limit, window), (f"socket:sid:{SYNTHETIC_SID}:latency_ping", 120, 60))
            calls.append("budget")
            return allow

        def validate(value: object, **options: object) -> int:
            self.assertEqual(options, {"default": None, "minimum": 0, "maximum": 10**16, "name": "t"})
            calls.append("validate")
            try:
                result = original_validate(value, **options)
            except ValueError:
                calls.append("fallback")
                raise
            calls.append("validated")
            return result

        def record(event: str, _message: str, *, sid: str, severity: str) -> None:
            self.assertEqual((event, sid, severity), ("latency_ping_rate", SYNTHETIC_SID, "low"))
            calls.append("budget-denied")

        def illegal(sid: str, event: str, _message: str, *, emit_error: bool, severity: str) -> None:
            self.assertEqual((sid, event, emit_error, severity), (SYNTHETIC_SID, "latency_ping", False, "low"))
            calls.append("format-denied")

        def clock() -> float:
            calls.append("clock")
            return SECONDS

        def emit(event: str, payload: dict) -> None:
            calls.append("emit")
            self.assertIn(type(payload["t"]), (int, type(None)))
            self.assertIs(type(payload["server_time"]), int)
            sends.append((event, payload))

        scope.update(request=SimpleNamespace(sid=SYNTHETIC_SID), rate_limiter=budget,
                     _security_record=record, _security_illegal=illegal, validate_int=validate,
                     time=SimpleNamespace(time=clock), emit=emit, build_latency_pong=self.build_payload)
        exec(code, scope)
        self.assertIsNone(scope["on_latency_ping"](data))
        return calls, sends

    def test_frozen_and_splice_match_literal_values_and_clock_order(self) -> None:
        success = ["budget", "validate", "validated", "clock", "emit"]
        fallback = ["budget", "validate", "fallback", "clock", "emit"]
        absent = ["budget", "clock", "emit"]
        cases = (
            ("ordinary", {"t": 20}, True, 20, success),
            ("coerced legacy string", {"t": "21"}, True, 21, success),
            ("zero", {"t": 0}, True, 0, success),
            ("upper bound", {"t": 10**16}, True, 10**16, success),
            ("no request payload", None, True, None, absent),
            ("missing t", {}, True, None, absent),
            ("null t", {"t": None}, True, None, absent),
            ("unparseable t", {"t": "example"}, True, None, fallback),
            ("boolean t", {"t": True}, True, None, fallback),
            ("above upper bound", {"t": 10**16 + 1}, True, None, fallback),
            ("wrong envelope", [], True, None, ["budget", "format-denied"]),
            ("budget exhausted", {"t": 20}, False, None, ["budget", "budget-denied"]),
        )
        for label, data, allow, echo, expected_calls in cases:
            expected_sends = [("latency_pong", {"t": echo, "server_time": MILLIS})] if "emit" in expected_calls else []
            for role, code in (("frozen", self.legacy_code), ("splice", self.candidate_code)):
                with self.subTest(case=label, role=role):
                    calls, sends = self.run_case(code, data, allow)
                    self.assertEqual(calls, expected_calls)
                    self.assertEqual(sends, expected_sends)


if __name__ == "__main__":
    if "--verify-current" in sys.argv:
        sys.argv.remove("--verify-current")
        LatencyPongContract.verify_current = True
    unittest.main()
