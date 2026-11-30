"""Compare the isolated legacy state-log helper to the transport adapter."""

from __future__ import annotations

import ast
import builtins
from copy import deepcopy
from pathlib import Path
import subprocess
from types import SimpleNamespace
from typing import Any
import unittest

from gtn.transport.log_delivery import slice_state_log_for_recipient


_PIN = "0e233ac09f5f1802488981a897b0900b59b7fc7d"
_ORACLE = Path(__file__).resolve().parents[4] / "GTN-audit-source"
_LEGACY_FUNCTION = "_slice_state_log_for_recipient"
_PLAYER = "p:synthetic"
_SPECTATOR = "spec:synthetic"


def _load_oracle():
    git = ["git", "--no-lazy-fetch", "--no-replace-objects", "-C", str(_ORACLE)]
    head = subprocess.check_output([*git, "rev-parse", "HEAD"]).decode("ascii").strip()
    if head != _PIN:
        raise AssertionError(f"Expected frozen oracle {_PIN}, found {head} in {_ORACLE}")
    source_path = f"{_PIN}:app.py"
    source = subprocess.check_output([*git, "cat-file", "blob", source_path])
    tree = ast.parse(source, filename=source_path)
    matches = [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == _LEGACY_FUNCTION
    ]
    if len(matches) != 1 or not isinstance(matches[0], ast.FunctionDef):
        raise AssertionError(f"Expected one synchronous definition of {_LEGACY_FUNCTION}")
    if matches[0] not in tree.body or matches[0].decorator_list:
        raise AssertionError("Expected a top-level, undecorated legacy helper")
    module = ast.Module(body=matches, type_ignores=[])
    # Evaluate only this AST node, without app imports or surrounding statements.
    names = ("Exception", "dict", "getattr", "int", "isinstance", "len", "list", "max")
    scope: dict[str, Any] = {"__builtins__": {name: getattr(builtins, name) for name in names}}
    exec(compile(module, source_path, "exec"), scope)
    return scope[_LEGACY_FUNCTION]


def _engines(**attrs: object) -> tuple[SimpleNamespace, SimpleNamespace]:
    return SimpleNamespace(**deepcopy(attrs)), SimpleNamespace(**deepcopy(attrs))


def _window(*lines: str, start: int = 0) -> dict[str, Any]:
    return {"log": list(lines), "log_start": start, "log_total": start + len(lines), "phase": "play"}


class LogDeliveryContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.oracle = staticmethod(_load_oracle())

    def check_step(
        self,
        engines: tuple[object, object],
        source: dict[str, Any],
        *,
        key: str = _PLAYER,
        force_full: bool = False,
        rows: list[str] | None = None,
        start: int | None = None,
        generation: int | None = None,
    ) -> None:
        expected = deepcopy(source)
        if rows is not None:
            expected["log"] = rows
        if start is not None:
            expected["log_start"] = start
        if generation is not None:
            expected["log_gen"] = generation

        outcomes = []
        for send, engine in zip((self.oracle, slice_state_log_for_recipient), engines):
            state = deepcopy(source)
            original_log = state.get("log")
            self.assertIsNone(send(state, engine, key, force_full=force_full))
            # Spectator payloads can be shallow copies of a shared base window.
            self.assertEqual(original_log, source.get("log"))
            if rows is None:
                self.assertIs(state.get("log"), original_log)
            else:
                self.assertIsNot(state["log"], original_log)
            self.assertEqual(state, expected)
            outcomes.append((state, getattr(engine, "__dict__", {})))
        self.assertEqual(*outcomes)

    def check_cursors(self, engines: tuple[SimpleNamespace, SimpleNamespace], expected: dict) -> None:
        for engine in engines:
            self.assertEqual(engine._log_sent_totals, expected)

    def test_empty_missing_and_non_list_logs_leave_state_and_cursors_untouched(self) -> None:
        empty = _engines(_log_rewrite_generation=9)
        prior = {_PLAYER: {"total": 4, "gen": 1}}
        existing = _engines(_log_rewrite_generation=9, _log_sent_totals=prior)
        for state in ({"phase": "play"}, _window(start=4), {"log": "普通文本", "log_gen": 1}):
            with self.subTest(state=state):
                self.check_step(empty, state)
                self.check_step(existing, state, force_full=True)
                self.check_cursors(existing, prior)
        for engine in empty:
            self.assertFalse(hasattr(engine, "_log_sent_totals"))

    def test_first_append_unchanged_and_caller_owned_total(self) -> None:
        engines = _engines()
        initial = _window("开场", "准备")
        del initial["log_total"]
        self.check_step(engines, initial, generation=0)
        self.check_cursors(engines, {_PLAYER: {"total": 2, "gen": 0}})
        maps = [engine._log_sent_totals for engine in engines]
        appended = {**_window("开场", "准备", "行动"), "log_total": 20}
        self.check_step(engines, appended, rows=["行动"], start=2, generation=0)
        self.check_step(engines, appended, rows=[], start=3, generation=0)
        self.check_cursors(engines, {_PLAYER: {"total": 3, "gen": 0}})
        for engine, cursors in zip(engines, maps):
            self.assertIs(engine._log_sent_totals, cursors)

    def test_truncation_and_rolling_windows(self) -> None:
        engines = _engines()
        self.check_step(engines, _window("动作甲", "动作乙", "动作丙", start=4), generation=0)
        self.check_step(engines, _window("动作甲", start=4), generation=0)
        self.check_cursors(engines, {_PLAYER: {"total": 5, "gen": 0}})
        self.check_step(engines, _window("动作丙", "动作丁", start=6), generation=0)
        self.check_step(engines, _window("动作丁", "动作戊", start=7), rows=["动作戊"], start=8, generation=0)
        self.check_step(engines, _window("动作己", start=9), generation=0)
        self.check_cursors(engines, {_PLAYER: {"total": 10, "gen": 0}})

    def test_same_length_rewrite_then_force_full_and_append(self) -> None:
        engines = _engines(_log_rewrite_generation=3)
        self.check_step(engines, _window("准备", "操作一次"), generation=3)
        for engine in engines:
            engine._log_rewrite_generation = 4
        rewritten = _window("准备", "操作两次")
        self.check_step(engines, rewritten, generation=4)
        self.check_step(engines, rewritten, rows=[], start=2, generation=4)
        restated = _window("准备", "操作两次", "补记")
        self.check_step(engines, restated, force_full=True, generation=4)
        self.check_cursors(engines, {_PLAYER: {"total": 3, "gen": 4}})
        self.check_step(
            engines, _window("准备", "操作两次", "补记", "结束"), rows=["结束"], start=3, generation=4,
        )

    def test_recipient_isolation_new_sid_resync_and_independent_match(self) -> None:
        engines = _engines()
        self.check_step(engines, _window("开场"), generation=0)
        state = _window("开场", "行动")
        self.check_step(engines, state, key=_SPECTATOR, generation=0)
        self.check_step(engines, state, rows=["行动"], start=1, generation=0)
        reconnected = "p:synthetic-new"
        successor = _window("开场", "行动", "结束")
        self.check_step(engines, successor, key=reconnected, generation=0)
        self.check_step(engines, successor, key=reconnected, force_full=True, generation=0)
        prior = {
            _PLAYER: {"total": 2, "gen": 0},
            _SPECTATOR: {"total": 2, "gen": 0},
            reconnected: {"total": 3, "gen": 0},
        }
        self.check_cursors(engines, prior)
        new_match = _engines()
        self.check_step(new_match, _window("新局", "准备", "行动"), key=reconnected, generation=0)
        self.check_cursors(new_match, {reconnected: {"total": 3, "gen": 0}})
        self.check_cursors(engines, prior)

    def test_cursor_replacement_and_read_only_engine_fallback(self) -> None:
        engines = _engines(_log_sent_totals=None, _log_rewrite_generation="2")
        key = "owner:synthetic"
        self.check_step(engines, _window("开场"), key=key, generation=2)
        self.check_cursors(engines, {key: {"total": 1, "gen": 2}})

        class ReadOnlyEngine:
            __slots__ = ()
            _log_rewrite_generation = 2

        read_only = (ReadOnlyEngine(), ReadOnlyEngine())
        self.check_step(read_only, _window("开场"), key=key, generation=2)
        for engine in read_only:
            self.assertFalse(hasattr(engine, "_log_sent_totals"))
