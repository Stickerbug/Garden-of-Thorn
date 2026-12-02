"""Run the S0 synthetic WAL + object recovery baseline with Python -I -B."""

from __future__ import annotations

import sys

if not (sys.flags.isolated and sys.flags.dont_write_bytecode):
    raise SystemExit("run this baseline with the isolated audit interpreter and -I -B")

import argparse
import gc
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

TEST_DIR = Path(__file__).resolve().parent
CANDIDATE = TEST_DIR.parents[2]
ORACLE = CANDIDATE.with_name("GTN-audit-source")
sys.path.insert(0, str(TEST_DIR))

from snapshot_support import (
    Storage, capture_database, check_isolation, file_manifest, install_isolation, json_bytes,
    object_entries, require_equal, sha256, sqlite_backup,
)
from synthetic_fixture import App, COMMIT, PNG, STAMP, fixed_inputs, seed
from synthetic_readers import capture_readers


ACHIEVEMENT_AWARD_INDEX = (
    "index", "idx_currency_tx_achievement_awards", "user_currency_transactions",
    "CREATE INDEX idx_currency_tx_achievement_awards "
    "ON user_currency_transactions(user_id, source_id, free_delta, paid_delta) "
    "WHERE currency = 'thorn_dew' AND source_type = 'achievement'",
)


def copy_objects(source: Storage, target: Storage) -> None:
    for attr in ("attachments", "replays", "titles"):
        shutil.copytree(getattr(source, attr), getattr(target, attr))


def clean_scratch(scratch: Path) -> None:
    # Absolute paths keep cleanup verifiable when shutil would use dir_fd on POSIX.
    gc.collect()
    for path in sorted(scratch.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_dir() and not path.is_symlink():
            path.rmdir()
        else:
            path.unlink()
    scratch.rmdir()


def bank_from_file(path: Path, uid: int) -> int:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT deposit FROM story_bank_accounts WHERE user_id=?", (uid,)).fetchone()[0]


def bank_set(app: App, uid: int, amount: int) -> None:
    require_equal(app.db.set_story_bank(uid, amount), amount, "story bank write")


def exercise(
    app: App, scratch: Path, live: Storage, *, compatible_index: tuple[str, str, str, str] | None = None,
) -> dict[str, Any]:
    snapshot, restored = (Storage(scratch / name) for name in ("snapshot", "restored"))
    app.init()
    db = app.db
    with closing(db.get_db_connection()) as keeper:
        fixture = seed(app)
        require_equal(tuple(keeper.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()),
                      (0, 0, 0), "accepted checkpoint before WAL-only write")
        bank_set(app, fixture.alice, 29)
        if not Path(f"{live.database}-wal").stat().st_size:
            raise AssertionError("expected uncheckpointed WAL before backup")
        main_only = scratch / "main-only.sqlite3"
        shutil.copyfile(live.database, main_only)
        require_equal(bank_from_file(main_only, fixture.alice), 23, "main-only copy misses committed WAL")
        with closing(db.get_db_connection()) as conn:
            expected_db = capture_database(conn, compatible_index=compatible_index)
            max_match = conn.execute("SELECT MAX(id) FROM matches").fetchone()[0]
            require_equal(expected_db["sequence"]["matches"], fixture.deleted_match_seq, "deleted match high-water mark")
            if max_match >= fixture.deleted_match_seq:
                raise AssertionError("fixture must leave an AUTOINCREMENT gap")
            expected_readers = capture_readers(app, live, fixture, bank=29)
            require_equal(capture_database(conn, compatible_index=compatible_index), expected_db,
                          "legacy reads do not mutate snapshot data")
            # No other writer runs while capturing this generation. SQLite backup
            # handles WAL; application objects are copied before writes resume.
            expected_objects = object_entries(live)
            sqlite_backup(conn, snapshot.database)
            copy_objects(live, snapshot)
        archived = file_manifest(snapshot)
        require_equal(archived["objects"], expected_objects, "object bytes in snapshot")
        bank_set(app, fixture.alice, 31)
        late_match = db.save_match_summary({"mode": "s0-late-write", "ended_at": STAMP})
        late_attachment, late_url = app.attachment.save_attachment(fixture.alice, PNG)
        require_equal(db.get_story_bank(fixture.alice), 31, "post-snapshot DB write reached live")
        if len(object_entries(live)["attachments"]) != 2:
            raise AssertionError("post-snapshot object did not reach live")

    restored.configure()
    shutil.copyfile(snapshot.database, restored.database)
    copy_objects(snapshot, restored)
    require_equal(file_manifest(restored), archived, "byte-for-byte DB/object restore before readers")
    # POINT-IN-TIME restore, not replay of post-snapshot writes onto the restore.
    db.DB_PATH = str(restored.database)
    with closing(db.get_db_connection()) as conn:
        require_equal(capture_database(conn, compatible_index=compatible_index), expected_db,
                      "restored schema, row hashes and sequences")
        require_equal(capture_readers(app, restored, fixture, bank=29), expected_readers, "restored legacy readers")
        require_equal(capture_database(conn, compatible_index=compatible_index), expected_db,
                      "restored readers leave data unchanged")
        require_equal(conn.execute("SELECT 1 FROM matches WHERE id=?", (late_match,)).fetchone(), None,
                      "post-snapshot match not in recovery generation")
        require_equal(conn.execute("SELECT 1 FROM feedback_attachments WHERE id=?", (late_attachment,)).fetchone(),
                      None, "post-snapshot attachment row not in recovery generation")
        require_equal(app.attachment.open_attachment_file(late_url.rsplit("/", 1)[-1]), None,
                      "post-snapshot attachment object not in recovery generation")
        require_equal(object_entries(restored), archived["objects"], "legacy readers leave object bytes unchanged")
        next_match = db.save_match_summary({"mode": "s0-restore-probe", "ended_at": STAMP})
        require_equal(next_match, fixture.deleted_match_seq + 1, "native match writer honors restored high-water mark")
        require_equal(conn.execute("SELECT seq FROM sqlite_sequence WHERE name='matches'").fetchone()[0], next_match,
                      "new restored sequence")
        require_equal([tuple(row) for row in conn.execute("PRAGMA foreign_key_check")], [], "new write FK check")
    require_equal(file_manifest(snapshot), archived, "archive unmodified by restore or probe writes")
    return {
        "database": expected_db,
        "readers": expected_readers,
        "versions": {"story_content": app.story.STORY_CONTENT_VERSION, "story_rules": app.story.STORY_RULES_VERSION,
                     "coop_story_content": app.coop.COOP_STORY_CONTENT_VERSION},
        "recovery": {"bank_main_only": 23, "bank_in_wal_snapshot": 29, "bank_after_snapshot": 31,
                     "max_existing_match_id": max_match, "match_high_water_mark": fixture.deleted_match_seq,
                     "next_match_id_after_restore": next_match, "archive_matches_copy_at_open": True,
                     "late_db_and_object_write_excluded": True},
        "snapshot_files": {"attachments": len(archived["objects"]["attachments"]),
                           "external_replays": len(archived["objects"]["replays"]),
                           "title_backups": len(archived["objects"]["title_backups"])},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("oracle", "candidate"), required=True)
    parser.add_argument("--details", action="store_true", help="emit the deterministic logical manifest")
    options = parser.parse_args()
    source = (ORACLE if options.source == "oracle" else CANDIDATE).resolve(strict=True)
    scratch = Path(tempfile.mkdtemp(dir=TEST_DIR, prefix=".s0-snapshot-")).resolve(strict=True)
    try:
        install_isolation(scratch)
        isolation = check_isolation(scratch)
        live = Storage(scratch / "live")
        live.configure()
        sys.path.insert(0, str(source))
        app = App.import_from(source)
        require_equal(Path(app.db.DB_PATH).resolve(), live.database, "application DB stays in scratch")
        with fixed_inputs(app):
            compatible_index = ACHIEVEMENT_AWARD_INDEX if options.source == "candidate" else None
            manifest = exercise(app, scratch, live, compatible_index=compatible_index)
    except BaseException as exc:
        # The native with-connection blocks may leave SQLite handles referenced
        # by exception frames until stack unwinding. Print them first, then drop
        # those references before trying to unlink the scratch DB on Windows.
        import traceback

        traceback.print_exception(exc)
        manifest = None
    finally:
        clean_scratch(scratch)
    if manifest is None:
        raise SystemExit(1)
    manifest["isolation"] = isolation
    oracle = json.loads((TEST_DIR / "oracle_manifest.json").read_text(encoding="utf-8"))
    require_equal(oracle["oracle_commit"], COMMIT, "pinned oracle commit")
    expected = oracle["manifest"]
    actual_bytes, expected_bytes = json_bytes(manifest), json_bytes(expected)
    fingerprint = sha256(actual_bytes)
    if actual_bytes != expected_bytes:
        sections = [key for key in sorted(manifest.keys() | expected.keys())
                    if key not in manifest or key not in expected
                    or json_bytes(manifest[key]) != json_bytes(expected[key])]
        raise AssertionError(
            f"S0 oracle difference in {sections}: expected {sha256(expected_bytes)}, got {fingerprint}",
        )
    summary = {
        "status": "PASS", "source": options.source, "fixture_oracle_commit": COMMIT,
        "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
        "logical_manifest_sha256": fingerprint,
        "schema_sha256": manifest["database"]["schema_sha256"],
        "schema_counts": manifest["database"]["schema_counts"],
        "populated_tables": len(manifest["database"]["row_counts"]),
        "foreign_key_errors": manifest["database"]["foreign_key_errors"],
        "recovery": manifest["recovery"], "snapshot_files": manifest["snapshot_files"], "isolation": isolation,
    }
    if options.details:
        summary["manifest"] = manifest
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
