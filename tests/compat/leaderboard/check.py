"""Read-only leaderboard differential; builds and mutates only synthetic temp clones."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASELINE = "0e233ac09f5f1802488981a897b0900b59b7fc7d"
ORACLE_FILES = ("db.py", "rank_system.py", "title_styles.py", "title_shop_catalog.py",
                "moderation.py", "minigame_2048.py", "minigame_2048_service.py")
TRIAL_ENV = "GTN_COMPAT_LEADERBOARD_REPLAY_TRIAL"

# Contract calls are made on separate clones, even when they share a fixture shape.
# This lets the rollover cases compare first-call traces and post-commit data.
CONTRACT = {
    "total-default": ("contract", None, 50, "total"),
    "season-default": ("contract", None, 50, "season"),
    "upper-total": ("contract", None, 3, "TOTAL"),
    "unknown-scope": ("contract", None, 2, "unexpected"),
    "clamp-low": ("contract", 0, -7, "total"),
    "threshold-empty": ("contract", 10000, 50, "total"),
    "empty-tables": ("empty", None, 50, "season"),
    "past-total": ("past", None, 50, "total"),
    "past-season": ("past", None, 50, "season"),
    "signed": ("signed", None, 50, "total"),
}
PERF = {
    "sparse-total50-audit": ("sparse", 5, 50, "total"),
    "dense-total50-public": ("dense", 20, 50, "total"),
    "dense-season50": ("dense", 8, 50, "season"),
    "dense-total100": ("dense", 20, 500, "total"),
    "dense-total1": ("dense", 20, 1, "total"),
}
WARMUP = 10
SAMPLES = 32
ROUNDS = 4
PERCENTILES = (50, 95, 99)


def equal(left: object, right: object, label: str) -> None:
    if left != right:
        raise AssertionError(f"{label}: mismatch")


def normalized(sql: str) -> str:
    return " ".join(sql.strip().split())


def preference(sql: str) -> bool:
    return sql.startswith("SELECT ") and "FROM user_title_preferences p" in sql


def load_db(source: Path, db_path: Path, *, packaged_titles: bool | None = None,
            packaged_rank: bool | None = None) -> ModuleType:
    # Runner subprocesses have a clean environment and temp cwd already.
    os.environ["GTN_DB_PATH"] = str(db_path)
    os.environ["GTN_TITLE_CATALOG_BACKUP_DIR"] = str(db_path.parent / "title-backup")
    sys.path.insert(0, str(HERE))
    sys.path.insert(0, str(source))
    if os.environ.get(TRIAL_ENV) == "1":
        from rejected_trial import load_rejected_trial

        db = load_rejected_trial(source / "db.py")
    else:
        db = importlib.import_module("db")
    moderation_paths = {"moderation": "moderation.py",
                        "gtn.content.text_moderation": "gtn/content/text_moderation.py"}
    moderation_layout = {name: path for name, path in moderation_paths.items() if (source / path).is_file()}
    equal(len(moderation_layout), 1, "exactly one text moderation module layout")
    module_files = {"db": "db.py", **moderation_layout}
    def add_layout(leaves: tuple[str, ...], domains: tuple[str, ...], packaged: bool | None) -> None:
        present = []
        for domain in domains:
            directory = Path(*domain.split(".")) if domain else Path(".")
            if any((source / directory / f"{leaf}.py").exists() for leaf in leaves):
                present.append((domain, directory))
        equal(len(present), 1, f"exactly one module layout for {leaves}")
        domain, directory = present[0]
        if packaged is not None:
            equal(bool(domain), packaged, f"root/package mode for {leaves}")
        if domain:
            module_files[domain] = (directory / "__init__.py").as_posix()
        module_files.update((f"{domain}.{leaf}" if domain else leaf, (directory / f"{leaf}.py").as_posix())
                            for leaf in leaves)

    add_layout(("rank_system",), ("", "gtn_rules", "gtn.rules"), packaged_rank)
    add_layout(("title_styles", "title_shop_catalog"), ("", "gtn_content", "gtn.content"), packaged_titles)
    for name, relative_path in module_files.items():
        equal(Path(sys.modules[name].__file__).resolve(), source / relative_path, f"{name} source path")
    equal(Path(db.DB_PATH).resolve(), db_path, "DB resolved beneath temp cwd")
    return db


def make_templates(db: ModuleType, cases: dict, directory: Path) -> None:
    from fixture import FrozenDateTime, SEASON, seed

    with patch.object(db, "datetime", FrozenDateTime):
        equal(db.current_gr_season()["id"], SEASON, "frozen season")
        for shape in sorted({test[0] for test in cases.values()}):
            path = directory / f"{shape}.sqlite3"
            db.DB_PATH = str(path)
            db.init_db()
            with closing(db.get_db_connection()) as conn:
                seed(conn, db, shape)
                conn.commit()
                equal(conn.execute("PRAGMA foreign_key_check").fetchall(), [], f"{shape} fixture FK check")
                equal(tuple(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()), (0, 0, 0),
                      f"{shape} fixture closed WAL")


def trace_list(db: ModuleType, args: tuple, read_only: bool) -> tuple[list, dict]:
    original = db.get_db_connection
    sql = []
    conns = []
    steps = 0

    def progress() -> int:
        nonlocal steps
        steps += 1
        return 0

    def traced() -> sqlite3.Connection:
        conn = original()
        conns.append(conn)
        if read_only:
            conn.execute("PRAGMA query_only=ON")
        conn.set_trace_callback(sql.append)
        conn.set_progress_handler(progress, 1)
        return conn

    try:
        with patch.object(db, "get_db_connection", traced):
            rows = db.list_leaderboard(*args)
            equal(len(conns), 1, "single connection")
            equal(conns[0].in_transaction, False, "no open transaction after list")
    finally:
        for conn in conns:
            conn.close()
    sql = [normalized(line) for line in sql]
    if read_only and any(not line.startswith("SELECT ") for line in sql):
        raise AssertionError(f"unexpected current-season execution: {sql}")
    return rows, {"selects": sum(s.startswith("SELECT ") for s in sql),
                  "preferences": sum(preference(s) for s in sql), "vm_steps": steps, "sql": sql}


def state(db: ModuleType) -> dict:
    """Independent connection sees committed effects; compare the whole logical DB hash."""
    with closing(db.get_db_connection()) as conn:
        digest = hashlib.sha256()
        for line in conn.iterdump():
            digest.update(line.encode() + b"\n")
        return {
            "logical_sha256": digest.hexdigest(),
            "past_users": [list(row) for row in conn.execute("""
                SELECT id, gr_season_id, season_gr, season_ranked_games FROM users
                WHERE id BETWEEN 20 AND 22 ORDER BY id
            """)],
            "archives": [list(row) for row in conn.execute("""
                SELECT user_id, era_id, season_id, season_gr, season_ranked_games
                FROM gr_rating_archives ORDER BY user_id, era_id, season_id
            """)],
            "snapshots": [list(row) for row in conn.execute("""
                SELECT user_id, season_id, season_gr, season_ranked_games
                FROM gr_daily_snapshots ORDER BY user_id, snapshot_date
            """)],
        }


def measure(db: ModuleType, args: tuple, expected: list) -> list[float]:
    for _ in range(WARMUP):
        db.list_leaderboard(*args)
    times = []
    for _ in range(SAMPLES):
        start = time.perf_counter_ns()
        rows = db.list_leaderboard(*args)
        times.append((time.perf_counter_ns() - start) / 1e6)
        equal(rows, expected, "every timed payload")
    return times


def worker(source: Path, templates: Path, group: str, *, packaged_titles: bool, packaged_rank: bool) -> dict:
    from fixture import FrozenDateTime

    directory = Path.cwd().resolve()
    db = load_db(source, directory / "initial.sqlite3", packaged_titles=packaged_titles,
                 packaged_rank=packaged_rank)
    cases = {**CONTRACT, **PERF} if group == "all-templates" else (
        CONTRACT if group in {"contract", "contract-templates"} else PERF)
    if group.endswith("-templates"):
        make_templates(db, cases, directory)
        return {"templates": len({test[0] for test in cases.values()})}
    result = {}
    with patch.object(db, "datetime", FrozenDateTime):
        for name, (shape, *args) in cases.items():
            path = directory / f"{name}.sqlite3"
            shutil.copyfile(templates / f"{shape}.sqlite3", path)
            db.DB_PATH = str(path)
            before = state(db) if group == "contract" else None
            rows, traced = trace_list(db, tuple(args), read_only=shape != "past")
            if group == "contract":
                after = state(db)
                if shape != "past":
                    equal(after, before, f"{name} stayed read-only")
                elif before == after:
                    raise AssertionError(f"{name}: rollover fixture did not write")
                result[name] = {"payload": rows, "trace": traced, "after": after}
            else:
                with closing(db.get_db_connection()) as conn:
                    query = next(sql for sql in traced["sql"] if preference(sql))
                    plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + query)]
                result[name] = {"payload": rows, "trace": traced, "ms": measure(db, tuple(args), rows),
                                "preference_plan": plan}
    return result


def isolated_env(directory: Path, flag: bool) -> dict[str, str]:
    host_names = ("SystemRoot", "WINDIR", "PATH", "SystemDrive", "COMSPEC", "PATHEXT")
    env = {key: os.environ[key] for key in host_names if key in os.environ}
    env.update({"TEMP": str(directory), "TMP": str(directory), "TMPDIR": str(directory)})
    if flag:
        from rejected_trial import FLAG

        env.update({TRIAL_ENV: "1", FLAG: "1"})
    return env


def run(source: Path, templates: Path, directory: Path, group: str, enabled: bool = False,
        *, packaged_titles: bool = False, packaged_rank: bool = False) -> dict:
    directory.mkdir()
    command = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker", str(source),
               str(templates), group]
    if packaged_titles:
        command.append("--packaged-titles")
    if packaged_rank:
        command.append("--packaged-rank")
    process = subprocess.run(
        command, cwd=directory, env=isolated_env(directory, enabled),
        capture_output=True, encoding="utf-8", timeout=180,
    )
    if process.returncode:
        raise RuntimeError(f"{directory.name} exited {process.returncode}\n{process.stdout}\n{process.stderr}")
    return json.loads(process.stdout)


def contract_anchors(result: dict) -> None:
    from fixture import GRADIENT, PREVIOUS, SEASON, THEME

    orders = {
        "total-default": [9, 1, 2, 3, 4, 5, 6, 7, 8],
        "season-default": [10, 1, 2, 3, 4, 5, 6, 7, 8, 16],
        "upper-total": [9, 1, 2], "unknown-scope": [10, 1], "clamp-low": [11],
        "threshold-empty": [], "empty-tables": [],
        "past-total": [21, 20, 9, 1, 2, 3, 4, 5, 6, 7, 8],
        "past-season": [21, 10, 1, 2, 3, 4, 5, 6, 7, 8, 16],
        "signed": [-1, 0, 9, 1, 2, 3, 4, 5, 6, 7, 8],
    }
    for name, order in orders.items():
        equal([row["id"] for row in result[name]["payload"]], order, f"{name} explicit rank order")
    rows = {row["id"]: row for row in result["total-default"]["payload"]}
    one = rows[1]
    equal(sorted(one), sorted(("id", "username", "player_id", "scope", "rank_info", "gr_season_id",
                               "games_played", "wins", "losses", "draws", "win_rate",
                               "equipped_titles", "name_style", "name_color")), "full payload field set")
    equal((one["username"], one["player_id"], one["scope"], one["gr_season_id"], one["win_rate"]),
          ("Synthetic-Tier", "T00001", "total", SEASON, 25.0), "identity and stats")
    equal([(title["id"], title["equipped_slot"]) for title in one["equipped_titles"]],
          [("ribbon", 1), ("prism", 2), ("ribbon", 3)], "equipment order and duplicate title")
    equal(one["name_style"], {"title_id": "ink", "segment_id": "ink-night", "title_name": "Ink",
                             "segment_text": "绘", "paint": THEME}, "owned unequipped name preference")
    equal(one["name_color"], "#CC2200", "theme light fallback")
    equal(rows[3]["name_style"], {"title_id": "prism", "segment_id": "prism-dusk", "title_name": "Prism",
                                 "segment_text": "暮", "paint": GRADIENT}, "selected, trimmed second segment")
    equal(rows[3]["name_color"], "#306090", "selected gradient first stop fallback")
    equal(rows[6]["name_color"], "#ABCDEF", "malformed legacy AST solid fallback")
    equal([(title["id"], title["equipped_slot"]) for title in rows[2]["equipped_titles"]],
          [("prism", 3)], "inactive and zero quantity equipment excluded")
    for uid in (2, 4, 5, 7, 8, 9):
        equal((rows[uid]["name_style"], rows[uid]["name_color"]), (None, None), f"invalid/no preference {uid}")
    equal(rows[7]["equipped_titles"], [], "no titles")
    signed = result["signed"]["payload"][:2]
    equal([(row["name_color"], row["equipped_titles"]) for row in signed],
          [("#306090", []), ("#CC2200", [])], "nonpositive SQLite IDs retain legacy name styles")
    for case in ("past-total", "past-season"):
        after = result[case]["after"]
        equal(after["past_users"], [[20, SEASON, 1110.0, 0], [21, SEASON, 1220.0, 9],
                                   [22, PREVIOUS, 1220.0, 9]], f"{case} committed rollover rows")
        equal(after["archives"], [[21, "legacy", "S1", 1220.0, 9]], f"{case} committed legacy archive")
        equal(after["snapshots"], [[20, SEASON, 1110.0, 0], [21, SEASON, 1220.0, 9]],
              f"{case} committed snapshots")
        tx = [line for line in result[case]["trace"]["sql"] if line in ("BEGIN", "COMMIT", "ROLLBACK")]
        equal(tx, ["BEGIN", "COMMIT"], f"{case} transaction boundaries")


def compare(a: dict, other: dict, use_batch: bool, label: str) -> None:
    for name, case in a.items():
        baseline, new = case["trace"], other[name]["trace"]
        # JSON serialization checks JSON value types as well as all array/key ordering.
        equal(json.dumps(other[name]["payload"]), json.dumps(case["payload"]),
              f"{label}/{name} full ordered payload")
        if "after" in case:
            equal(other[name]["after"], case["after"], f"{label}/{name} committed state")
        count = len(case["payload"])
        if use_batch and count > 1 and all(row["id"] > 0 for row in case["payload"]):
            equal(baseline["preferences"], count, f"{name} old preference queries")
            equal(new["preferences"], 1, f"{label}/{name} one batch preference query")
            equal(new["selects"], baseline["selects"] - count + 1, f"{label}/{name} total SELECT reduction")
            equal([s for s in new["sql"] if not preference(s)],
                  [s for s in baseline["sql"] if not preference(s)], f"{label}/{name} unchanged other SQL")
        else:
            equal(new, baseline, f"{label}/{name} identical old SQL and VM work")


def percentiles(samples: list[float]) -> dict[int, float]:
    ordered = sorted(samples)
    return {p: round(statistics.median(samples) if p == 50 else ordered[math.ceil(p * len(ordered) / 100)-1], 4)
            for p in PERCENTILES}


def run_parent(oracle: Path, candidate: Path, baseline_only: bool, check_only: bool, replay_trial: bool) -> dict:
    for args in (("rev-parse", "HEAD"), ("diff", "--exit-code", BASELINE, "--", *ORACLE_FILES)):
        git = subprocess.run(["git", "--no-optional-locks", "-C", str(oracle), *args],
                             check=True, capture_output=True, text=True, timeout=20)
        if args[0] == "rev-parse":
            equal(git.stdout.strip(), BASELINE, "frozen oracle commit")
    arms = {"old_a": (oracle, False), "old_b": (oracle, False)}
    if not baseline_only:
        arms["default"] = (candidate, False)
    if replay_trial:
        arms["batch"] = (candidate, True)
    report = {"baseline": BASELINE, "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
              "platform": platform.platform(), "contracts": {}, "bench": {}}
    from fixture import PERF_USERS

    with tempfile.TemporaryDirectory(prefix="gtn-leaderboard-") as temp:
        directory = Path(temp).resolve()
        templates = directory / "templates"
        run(oracle, templates, templates, "contract-templates" if check_only else "all-templates")
        equal(list(templates.glob("*.sqlite3-wal")), [], "no WAL sidecars after initializer exit")
        results = {
            arm: run(source, templates, directory / f"contract-{arm}", "contract", flag,
                     packaged_titles=arm in {"default", "batch"}, packaged_rank=arm in {"default", "batch"})
            for arm, (source, flag) in arms.items()
        }
        contract_anchors(results["old_a"])
        for arm in tuple(arms)[1:]:
            compare(results["old_a"], results[arm], arm == "batch", f"contract/{arm}")
        report["contracts"] = {
            name: {"rows": len(case["payload"]), "selects": {arm: data[name]["trace"]["selects"]
                                                            for arm, data in results.items()}}
            for name, case in results["old_a"].items()
        }
        if check_only:
            return report
        keys = list(arms)
        # Balanced order in batches, not one measure-all/then-candidate run.
        if replay_trial:
            orders = [[keys[i] for i in row] for row in
                      ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))]
        else:
            orders = [keys, keys[::-1], keys[1:] + keys[:1], keys[:1] + keys[1:][::-1]]
        equal(len(orders), ROUNDS, "benchmark round count")
        runs = {arm: [] for arm in arms}
        for index, order in enumerate(orders):
            for arm in order:
                source, flag = arms[arm]
                result = run(source, templates, directory / f"bench-{index}-{arm}", "perf", flag,
                             packaged_titles=arm in {"default", "batch"},
                             packaged_rank=arm in {"default", "batch"})
                runs[arm].append(result)
        reference = runs["old_a"][0]
        targets = dict(zip(PERF, (50, 50, 50, 100, 1)))
        for name, case in reference.items():
            equal(len(case["payload"]), targets[name], f"{name} limit")
            equal(case["trace"]["selects"], targets[name] + 3, f"{name} oracle SELECT count")
        for arm, rounds in runs.items():
            for result in rounds:
                compare(reference, result, arm == "batch", f"perf/{arm}")
        report["bench_meta"] = {"users_per_fixture": PERF_USERS, "warmup_per_clone": WARMUP,
                                "rounds": ROUNDS, "samples_per_arm": ROUNDS * SAMPLES,
                                "order": orders, "clock": "perf_counter_ns"}
        for name in PERF:
            stats = {arm: percentiles([t for result in rounds for t in result[name]["ms"]])
                     for arm, rounds in runs.items()}
            vm = {arm: rounds[0][name]["trace"]["vm_steps"] for arm, rounds in runs.items()}
            selects = {arm: rounds[0][name]["trace"]["selects"] for arm, rounds in runs.items()}
            aa_gap = {p: round(abs(stats["old_a"][p] - stats["old_b"][p]) / stats["old_a"][p], 4)
                      for p in (50, 95)}
            case_report = {"ms": stats, "selects": selects, "vm_steps": vm, "a_a_gap_fraction": aa_gap}
            if replay_trial:
                case_report["preference_plan"] = {arm: rounds[0][name]["preference_plan"]
                                                  for arm, rounds in runs.items()}
                # Coarse screening: no claimed time win if within old A/A spread; tail outside
                # this predeclared tolerance is grounds to keep the experiment out of db.py.
                regressions = [p for p in (50, 95) if stats["batch"][p] >
                               max(stats["old_a"][p], stats["old_b"][p], stats["default"][p]) *
                               (1 + max(0.10, 2 * aa_gap[p]))]
                case_report["timing_gate_fail_percentiles"] = regressions
                case_report["vm_increased"] = vm["batch"] > vm["old_a"]
            report["bench"][name] = case_report
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oracle", type=Path, default=ROOT.parent / "GTN-audit-source")
    parser.add_argument("--candidate", type=Path, default=ROOT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline-only", action="store_true")
    mode.add_argument("--replay-rejected-batch", action="store_true",
                      help="replay the rejected prototype in memory; the work gate exits nonzero")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--worker", nargs=3, metavar=("SOURCE", "TEMPLATES", "GROUP"), help=argparse.SUPPRESS)
    parser.add_argument("--packaged-titles", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--packaged-rank", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.path.insert(0, str(HERE))
    if args.worker:
        source, templates, group = args.worker
        output = worker(Path(source).resolve(), Path(templates).resolve(), group,
                        packaged_titles=args.packaged_titles, packaged_rank=args.packaged_rank)
        print(json.dumps(output, ensure_ascii=True))
        return 0
    output = run_parent(args.oracle.resolve(), args.candidate.resolve(), args.baseline_only,
                        args.check_only, args.replay_rejected_batch)
    print(json.dumps(output, ensure_ascii=True, indent=2))
    return int(any(result.get("timing_gate_fail_percentiles") or result.get("vm_increased")
                   for result in output["bench"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
