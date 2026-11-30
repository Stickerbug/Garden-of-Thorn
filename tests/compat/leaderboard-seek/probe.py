"""Offline work and behavior evidence for the rejected leaderboard page seek."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(HERE.parent / "leaderboard")]

import check as compat
from fixture import FrozenDateTime, PERF_USERS, STAMP
from seek import SELECT_PREFIX, variant
from wal_witness import compare_visibility

Case = tuple[str, int | None, int, str]
WORK: dict[str, Case] = {
    f"{density}-total{size}": (density, 20, size, "total")
    for density in ("sparse", "mixed", "dense") for size in (2, 10, 50, 100)
}
WORK.update({"sparse-total50-audit": ("sparse", 5, 50, "total"),
             "dense-season50": ("dense", 8, 50, "season"),
             "dense-total1": ("dense", 20, 1, "total")})
ARMS = ("old_a", "old_b", "unchanged", "seek")


def make_templates(db: ModuleType, directory: Path) -> None:
    compat.make_templates(db, {**compat.CONTRACT, **{key: case for key, case in WORK.items()
                                                     if case[0] != "mixed"}}, directory)
    path = directory / "mixed.sqlite3"
    shutil.copyfile(directory / "dense.sqlite3", path)
    db.DB_PATH = str(path)
    with closing(db.get_db_connection()) as conn:
        with conn:
            conn.execute("DELETE FROM user_title_equipment WHERE user_id % 17 > 8")
            conn.execute("DELETE FROM user_title_preferences WHERE user_id % 17 >= 11")
            conn.execute("""
                INSERT INTO user_titles(user_id, title_id, quantity, acquired_at)
                SELECT id, 'inactive', 1, ? FROM users WHERE id % 17 BETWEEN 5 AND 7
                """, (STAMP,))
            conn.execute("""
                UPDATE user_title_preferences SET name_title_id='inactive', name_segment_id='inactive-segment'
                WHERE user_id % 17 BETWEEN 5 AND 7
                """)
            conn.execute("""
                UPDATE user_title_preferences SET name_segment_id='synthetic-missing-segment'
                WHERE user_id % 17 BETWEEN 8 AND 10
                """)
        compat.equal(conn.execute("PRAGMA foreign_key_check").fetchall(), [], "mixed fixture foreign keys")
        compat.equal(tuple(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()), (0, 0, 0),
                     "mixed fixture WAL checkpoint")


def is_preference(sql: str) -> bool:
    return compat.preference(sql) or sql.startswith(SELECT_PREFIX)


def preference_plan(db: ModuleType, sql: list[str]) -> list[str]:
    with closing(db.get_db_connection()) as conn:
        conn.execute("PRAGMA query_only=ON")
        query = next(sql_line for sql_line in sql if is_preference(sql_line))
        return [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + query)]


def worker(source: Path, templates: Path, group: str, arm: str) -> dict:
    directory = Path.cwd().resolve()
    if (not templates.parent.name.startswith("gtn-leaderboard-seek-") or templates.name != "templates"
            or directory.parent != templates.parent):
        raise ValueError("worker must run under the parent runner's synthetic temp root")
    db = compat.load_db(source, directory / "initial.sqlite3")
    if group == "templates":
        make_templates(db, directory)
        return {}
    if group == "visibility":
        return compare_visibility(db, templates / "contract.sqlite3", directory)
    cases: dict[str, Case] = {"contract": compat.CONTRACT, "work": WORK}[group]
    result = {}
    with patch.object(db, "datetime", FrozenDateTime), variant(db, arm == "seek"):
        for name, (shape, *args) in cases.items():
            path = directory / f"{name}.sqlite3"
            shutil.copyfile(templates / f"{shape}.sqlite3", path)
            db.DB_PATH = str(path)
            before = compat.state(db) if group == "contract" else None
            payload, trace = compat.trace_list(db, tuple(args), read_only=shape != "past")
            entry = {"payload": payload, "trace": trace}
            if group == "contract":
                after = compat.state(db)
                if shape == "past":
                    if before == after:
                        raise AssertionError(f"{name} did not exercise rollover writes")
                else:
                    compat.equal(after, before, f"{name} stayed read-only")
                entry["after"] = after
            else:
                entry["preference_plan"] = preference_plan(db, trace["sql"])
            result[name] = entry
    return result


def run(source: Path, templates: Path, directory: Path, group: str, arm: str = "old_a") -> dict:
    directory.mkdir()
    process = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker", str(source),
         str(templates), group, arm], cwd=directory, env=compat.isolated_env(directory, False),
        capture_output=True, encoding="utf-8", timeout=180,
    )
    if process.returncode:
        raise RuntimeError(f"{directory.name} exited {process.returncode}\n{process.stdout}\n{process.stderr}")
    return json.loads(process.stdout)


def same_payload(before: list, after: list, label: str) -> None:
    compat.equal(json.dumps(after), json.dumps(before), f"{label} exact ordered JSON payload")


def compare(reference: dict, actual: dict, arm: str) -> None:
    for name, old in reference.items():
        new = actual[name]
        label = f"{arm}/{name}"
        same_payload(old["payload"], new["payload"], label)
        if "after" in old:
            compat.equal(new["after"], old["after"], f"{label} whole synthetic DB state after commit")
        base, trace = old["trace"], new["trace"]
        size = len(old["payload"])
        if arm != "seek" or size <= 1:
            compat.equal(trace, base, f"{label} unchanged SQL/VM")
            continue
        compat.equal(base["preferences"], size, f"{label} old one preference query per row")
        compat.equal(trace["preferences"], 0, f"{label} no legacy preference queries")
        compat.equal(sum(s.startswith(SELECT_PREFIX) for s in trace["sql"]), 1, f"{label} one page seek")
        compat.equal(trace["selects"], base["selects"] - size + 1, f"{label} fewer total SELECTs")
        compat.equal([s for s in trace["sql"] if not is_preference(s)],
                     [s for s in base["sql"] if not is_preference(s)], f"{label} unchanged other SQL order")


def validate_plan(plan: list[str], size: int, switched: bool) -> None:
    loops = [step for step in plan if step.startswith(("SCAN ", "SEARCH "))]
    leading = [f"SCAN {size} CONSTANT ROWS", "SCAN page"] if switched else []
    compat.equal(len(loops), len(leading) + 3, "preference plan loop count")
    compat.equal(loops[:-3], leading, "bounded VALUES driver")
    compat.equal(loops[-3], "SEARCH p USING INTEGER PRIMARY KEY (rowid=?)", "preference PK seek")
    inventory = loops[-2]
    if not inventory.startswith("SEARCH ut USING INDEX ") or not inventory.endswith(
            ("(user_id=? AND title_id=?)", "(title_id=? AND user_id=?)")):
        raise AssertionError(f"expected inventory composite-key lookup, found {inventory}")
    compat.equal(loops[-1], "SEARCH c USING INDEX sqlite_autoindex_title_catalog_1 (title_id=?)",
                 "catalog primary-key lookup, never a catalog-driven scan")


def git(source: Path, *args: str) -> str:
    proc = subprocess.run(["git", "--no-optional-locks", "-C", str(source), *args],
                          check=True, capture_output=True, text=True, timeout=20)
    return proc.stdout.strip()


def probe(oracle: Path, candidate: Path) -> dict:
    compat.equal(git(oracle, "rev-parse", "HEAD"), compat.BASELINE, "immutable oracle HEAD")
    git(oracle, "diff", "--exit-code", compat.BASELINE, "--", *compat.ORACLE_FILES)
    paths = {"old_a": oracle, "old_b": oracle, "unchanged": candidate, "seek": candidate}
    report = {"oracle": compat.BASELINE, "candidate_head": git(candidate, "rev-parse", "HEAD"),
              "platform": platform.platform(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version}
    with tempfile.TemporaryDirectory(prefix="gtn-leaderboard-seek-") as temp:
        directory = Path(temp).resolve()
        templates = directory / "templates"
        run(oracle, templates, templates, "templates")
        compat.equal(list(templates.glob("*.sqlite3-wal")), [], "closed fixture WALs")
        for group in ("contract", "work"):
            outputs = {arm: run(paths[arm], templates, directory / f"{group}-{arm}", group, arm) for arm in ARMS}
            reference = outputs["old_a"]
            if group == "contract":
                compat.contract_anchors(reference)
            for arm in ARMS[1:]:
                compare(reference, outputs[arm], arm)
            rows = {}
            for name, entry in reference.items():
                size = len(entry["payload"])
                extracts = {arm: outputs[arm][name] for arm in ARMS}
                common = {"rows": size, "styles": sum(row["name_style"] is not None for row in entry["payload"]),
                          "equipped": sum(bool(row["equipped_titles"]) for row in entry["payload"]),
                          "selects": {arm: item["trace"]["selects"] for arm, item in extracts.items()}}
                if group == "work":
                    compat.equal(size, WORK[name][2], f"{name} desired page width")
                    compat.equal(entry["trace"]["selects"], size + 3, f"{name} frozen SELECT count")
                    common["vm_steps"] = {arm: item["trace"]["vm_steps"] for arm, item in extracts.items()}
                    common["plan"] = {arm: item["preference_plan"] for arm, item in extracts.items()}
                    for arm, plan in common["plan"].items():
                        validate_plan(plan, size, arm == "seek" and size > 1)
                rows[name] = common
            report[group] = rows
        report["visibility"] = run(oracle, templates, directory / "visibility", "visibility")
    report["users_per_work_fixture"] = PERF_USERS
    report["gate"] = {
        "multirow_vm_not_lower": [name for name, case in report["work"].items()
                                  if case["rows"] > 1 and case["vm_steps"]["seek"] >= case["vm_steps"]["old_a"]],
        "timing_measured": False,
        "same_interleaved_visibility": report["visibility"]["legacy"]["segments_during"] ==
                                       report["visibility"]["seek"]["segments_during"],
        "runtime_integration_in_scope": False,
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oracle", type=Path, default=ROOT.parent / "GTN-audit-source")
    parser.add_argument("--candidate", type=Path, default=ROOT)
    parser.add_argument("--worker", nargs=4, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        source, templates, group, arm = args.worker
        result = worker(Path(source).resolve(), Path(templates).resolve(), group, arm)
        print(json.dumps(result))
    else:
        report = probe(args.oracle.resolve(), args.candidate.resolve())
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
