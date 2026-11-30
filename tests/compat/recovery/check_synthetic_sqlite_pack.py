"""Exercise the synthetic SQLite pack with either fixed worktree reader, never live data."""

from __future__ import annotations

import sys

if not (sys.flags.isolated and sys.flags.dont_write_bytecode):
    raise SystemExit("run the synthetic recovery checks with the audit interpreter and -I -B")

import argparse
import gc
import json
import os
import shutil
import sqlite3
import struct
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import url2pathname

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
DATA = HERE.parent / "data"
sys.path[:0] = [str(CANDIDATE), str(DATA)]

from gtn.storage.synthetic_sqlite_pack import SyntheticPackError, synthetic_sqlite_workspace
from snapshot_support import Storage, capture_database, file_entry, sha256
from synthetic_fixture import App, COMMIT, PNG, STAMP, fixed_inputs, seed
from synthetic_readers import read_accounts, read_assets, read_story


def guard_synthetic_process(scratch: Path) -> None:
    """Guard audited connects/writes/process creation in this test process, not a sandbox."""
    os.environ.clear()
    os.environ.update(dict.fromkeys(("TMP", "TEMP", "TMPDIR", "HOME", "USERPROFILE"), str(scratch)))
    os.environ["GTN_REPLAY_EXTERNAL_BLOBS"] = "1"

    def in_scratch(path: object) -> None:
        if isinstance(path, (str, bytes, os.PathLike)) and Path(os.fsdecode(path)).resolve().is_relative_to(scratch):
            return
        raise PermissionError("recovery check disallows writes/connections outside its scratch directory")

    def guard(event: str, args: tuple[object, ...]) -> None:
        if event.startswith(("socket.", "subprocess.", "ctypes.")) or event in {
            "urllib.Request", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.forkpty",
            "os.startfile", "os.startfile/2", "_winapi.CreateProcess",
        }:
            raise PermissionError("recovery check disallows networking, child processes and ctypes")
        if event == "sqlite3.connect":
            path = os.fsdecode(args[0])
            if path.startswith("file:"):
                uri = urlsplit(path)
                if uri.netloc or uri.query not in ("mode=ro", "mode=ro&immutable=1"):
                    raise PermissionError("recovery check accepts only local read-only SQLite URIs")
                path = url2pathname(uri.path)
            in_scratch(path)
        elif event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            in_scratch(args[0])
        elif event in ("os.mkdir", "os.chmod"):
            in_scratch(args[0])
        elif event in ("os.rename", "os.link"):
            in_scratch(args[0])
            in_scratch(args[1])

    sys.addaudithook(guard)


class SQLitePackChecks(unittest.TestCase):
    scratch: Path
    reader_root: Path

    def setUp(self) -> None:
        self.workspace = self.enterContext(synthetic_sqlite_workspace(self.scratch))
        # Legacy with-connection callers commit/roll back but do not close.
        self.addCleanup(gc.collect)

    def small_source(self, name: str = "source.sqlite3", *, wal: bool = False) -> Path:
        source = self.workspace.root / name
        with closing(sqlite3.connect(source)) as conn:
            if wal:
                self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            conn.executescript('''
                PRAGMA user_version=12;
                PRAGMA application_id=13;
                CREATE TABLE mixed (id INTEGER PRIMARY KEY AUTOINCREMENT, value);
                CREATE TABLE "duplicate rows" (value);
                CREATE TABLE empty (x TEXT, y TEXT, PRIMARY KEY (x, y)) WITHOUT ROWID;
                CREATE INDEX byvalue ON mixed(value);
                INSERT INTO mixed (value) VALUES (NULL), (1), (1.0), ('1'), (x'0031'), ('模型');
                INSERT INTO "duplicate rows" VALUES ('same'), ('same');
                DELETE FROM mixed WHERE id=6;
            ''')
        return source

    def assert_failed_restore(self, pack: Path, message: str) -> None:
        with self.assertRaisesRegex(SyntheticPackError, message):
            self.workspace.verify(pack)
        before = set(self.workspace.root.iterdir())
        with self.assertRaisesRegex(SyntheticPackError, message):
            self.workspace.restore_new(pack, "untouched.sqlite3")
        self.assertEqual(set(self.workspace.root.iterdir()), before)

    def test_reproducible_mixed_storage_and_sequence(self) -> None:
        source = self.small_source("quiescent #%.sqlite3", wal=True)
        untouched = {p: file_entry(p) for p in self.workspace.root.iterdir()}
        captured = self.workspace.capture(source)
        second = self.workspace.capture(source)
        self.assertNotEqual(captured, second)
        self.assertEqual((captured / "manifest.json").read_bytes(), (second / "manifest.json").read_bytes())
        self.assertEqual({p: file_entry(p) for p in self.workspace.root.iterdir() if p.is_file()}, untouched)
        evidence = self.workspace.verify(captured)["database"]
        self.assertEqual((evidence["user_version"], evidence["application_id"]), (12, 13))
        self.assertEqual((evidence["integrity_check"], evidence["foreign_key_violations"]), ("ok", 0))
        self.assertEqual(evidence["sqlite_sequence"], [("mixed", 6)])
        self.assertEqual({t: item["rows"] for t, item in evidence["tables"].items()},
                         {"mixed": 5, "duplicate rows": 2, "empty": 0})
        self.assertIsNotNone(evidence["tables"]["empty"]["primary_key_sha256"])
        self.assertIsNone(evidence["tables"]["duplicate rows"]["primary_key_sha256"])
        target = self.workspace.restore_new(captured, "restored.sqlite3")
        self.assertEqual(file_entry(target), self.workspace.verify(captured)["database_file"])
        with closing(sqlite3.connect(target)) as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            self.assertEqual(conn.execute("SELECT typeof(value) FROM mixed ORDER BY id").fetchall(),
                             [("null",), ("integer",), ("real",), ("text",), ("blob",)])
            self.assertEqual(conn.execute("INSERT INTO mixed (value) VALUES ('probe')").lastrowid, 7)
            conn.commit()
        self.assertEqual(self.workspace.verify(captured)["database"], evidence)
        with closing(sqlite3.connect(source)) as conn:
            conn.execute("UPDATE mixed SET value = '1' WHERE id = 2")
            conn.commit()
        changed = self.workspace.verify(self.workspace.capture(source))["database"]
        self.assertEqual(changed["schema_sha256"], evidence["schema_sha256"])
        self.assertEqual(changed["tables"]["mixed"]["primary_key_sha256"], evidence["tables"]["mixed"]["primary_key_sha256"])
        self.assertNotEqual(changed["tables"]["mixed"]["rows_sha256"], evidence["tables"]["mixed"]["rows_sha256"])

    def test_incomplete_or_extra_pack_files_are_rejected(self) -> None:
        pack = self.workspace.capture(self.small_source())
        database = pack / "snapshot.sqlite3"
        manifest = pack / "manifest.json"
        for missing in (database, manifest):
            with self.subTest(missing=missing.name):
                saved = missing.read_bytes()
                missing.unlink()
                self.assert_failed_restore(pack, "exactly the database and manifest")
                missing.write_bytes(saved)
        for extra in ("snapshot.sqlite3-wal", "snapshot.sqlite3-shm", "snapshot.sqlite3-journal", "other-object"):
            with self.subTest(extra=extra):
                (pack / extra).write_bytes(b"not part of the generation")
                self.assert_failed_restore(pack, "exactly the database and manifest")
                (pack / extra).unlink()
        self.assertTrue(self.workspace.restore_new(pack, "untouched.sqlite3").is_file())

    @staticmethod
    def refresh_database_fingerprint(pack: Path) -> None:
        manifest = pack / "manifest.json"
        recorded = json.loads(manifest.read_bytes())
        recorded["database_file"] = file_entry(pack / "snapshot.sqlite3")
        manifest.write_bytes(json.dumps(recorded, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n")

    def test_invalid_or_inconsistent_packs_are_rejected(self) -> None:
        source = self.small_source()
        with self.subTest(problem="malformed manifest"):
            pack = self.workspace.capture(source)
            (pack / "manifest.json").write_bytes(b"not JSON")
            self.assert_failed_restore(pack, "synthetic SQLite pack")
        with self.subTest(problem="unsupported manifest version"):
            pack = self.workspace.capture(source)
            (pack / "manifest.json").write_text('{"format":"unknown"}', encoding="utf-8")
            self.assert_failed_restore(pack, "not a supported")
        with self.subTest(problem="contents changed"):
            pack = self.workspace.capture(source)
            (pack / "snapshot.sqlite3").write_bytes(b"not SQLite")
            self.assert_failed_restore(pack, "byte fingerprint differs")
        with self.subTest(problem="invalid SQLite contents despite a matching file hash"):
            pack = self.workspace.capture(source)
            database = pack / "snapshot.sqlite3"
            # Append a physically present but unreferenced SQLite page.
            contents = bytearray(database.read_bytes())
            page_size = int.from_bytes(contents[16:18], "big")
            page_size = 65536 if page_size == 1 else page_size
            contents[28:32] = (len(contents) // page_size + 1).to_bytes(4, "big")
            database.write_bytes(contents + bytes(page_size))
            self.refresh_database_fingerprint(pack)
            self.assert_failed_restore(pack, "integrity_check failed")
        with self.subTest(problem="mixing valid generations"):
            old = self.workspace.capture(source)
            with closing(sqlite3.connect(source)) as conn:
                conn.execute("UPDATE mixed SET value = 'new generation' WHERE id=1")
                conn.commit()
            new = self.workspace.capture(source)
            # Refresh the byte checksum but retain the old schema/rows/IDs evidence.
            self.workspace.verify(new)
            shutil.copyfile(new / "snapshot.sqlite3", old / "snapshot.sqlite3")
            self.refresh_database_fingerprint(old)
            self.assert_failed_restore(old, "manifest differs from canonical database evidence")

    def test_bad_capture_leaves_no_pack_and_safe_retry_works(self) -> None:
        source = self.workspace.root / "fixture.sqlite3"
        source.write_bytes(b"garbage")
        with self.assertRaisesRegex(SyntheticPackError, "not a SQLite database"):
            self.workspace.capture(source)
        self.assertEqual(list(self.workspace.root.iterdir()), [source])
        source.unlink()
        with closing(sqlite3.connect(source)) as conn:
            conn.executescript("CREATE TABLE parent (id PRIMARY KEY); CREATE TABLE child (id REFERENCES parent(id));"
                               "INSERT INTO child VALUES (5);")
        before = file_entry(source)
        with self.assertRaisesRegex(SyntheticPackError, "foreign_key_check failed"):
            self.workspace.capture(source)
        self.assertEqual(list(self.workspace.root.iterdir()), [source])
        self.assertEqual(file_entry(source), before)
        with closing(sqlite3.connect(source)) as conn:
            conn.execute("INSERT INTO parent VALUES (5)")
            conn.commit()
        recovered = self.workspace.capture(source)
        self.assertEqual(self.workspace.verify(recovered)["database"]["foreign_key_violations"], 0)

    def test_rejects_unclean_source_sidecars_without_writing(self) -> None:
        source = self.small_source(wal=True)
        for suffix, message in (("-wal", "incomplete WAL sidecars"), ("-shm", "incomplete WAL sidecars"),
                                ("-journal", "rollback journal")):
            with self.subTest(suffix=suffix):
                sidecar = source.with_name(source.name + suffix)
                sidecar.write_bytes(b"keep this file")
                before = {p: file_entry(p) for p in self.workspace.root.iterdir()}
                with self.assertRaisesRegex(SyntheticPackError, message):
                    self.workspace.capture(source)
                self.assertEqual({p: file_entry(p) for p in self.workspace.root.iterdir()}, before)
                sidecar.unlink()
        self.assertTrue(self.workspace.capture(source).is_dir())

    def test_path_guards_and_no_overwrite_at_publication(self) -> None:
        source = self.small_source()
        pack = self.workspace.capture(source)
        before = file_entry(source)
        with synthetic_sqlite_workspace(self.scratch) as outside:
            outside_source = outside.root / source.name
            shutil.copyfile(source, outside_source)
            outside_pack = outside.capture(outside_source)
            with self.assertRaisesRegex(SyntheticPackError, "canonical descendant"):
                self.workspace.capture(outside_source)
            with self.assertRaisesRegex(SyntheticPackError, "canonical descendant"):
                self.workspace.verify(outside_pack)
            with self.assertRaisesRegex(SyntheticPackError, "canonical descendant"):
                self.workspace.restore_new(outside_pack, "failed.sqlite3")
        for bad in (self.workspace.root / ".." / source.name, Path(source.name)):
            with self.assertRaises(SyntheticPackError):
                self.workspace.capture(bad)
            with self.assertRaises(SyntheticPackError):
                self.workspace.verify(bad)
            with self.assertRaises(SyntheticPackError):
                self.workspace.restore_new(bad, "failed.sqlite3")
        for bad in (source.name, "../gone.sqlite3", str(source), "NUL.sqlite3", "some/path.sqlite3", "file:bad.sqlite3"):
            with self.subTest(filename=bad), self.assertRaises(SyntheticPackError):
                self.workspace.restore_new(pack, bad)
        self.assertEqual(file_entry(source), before)
        sidecar = self.workspace.root / "blocked.sqlite3-wal"
        sidecar.write_bytes(b"keep")
        with self.assertRaisesRegex(SyntheticPackError, "sidecar already exists"):
            self.workspace.restore_new(pack, "blocked.sqlite3")
        self.assertEqual(sidecar.read_bytes(), b"keep")
        self.assertFalse((self.workspace.root / "blocked.sqlite3").exists())
        alias = self.workspace.root / "alias.sqlite3"
        os.link(source, alias)
        try:
            with self.assertRaisesRegex(SyntheticPackError, "plain, unlinked"):
                self.workspace.capture(alias)
        finally:
            alias.unlink()

        actual_link = os.link
        winner = self.workspace.root / "new.sqlite3"

        def racing_publisher(staged: Path, target: Path) -> None:
            target.write_bytes(b"another writer wins")
            actual_link(staged, target)

        with patch("gtn.storage.synthetic_sqlite_pack.os.link", side_effect=racing_publisher):
            with self.assertRaisesRegex(SyntheticPackError, "could not restore"):
                self.workspace.restore_new(pack, winner.name)
        self.assertEqual(winner.read_bytes(), b"another writer wins")
        self.assertEqual(list(self.workspace.root.glob(".restore-*")), [])

    def assert_database(self, actual: dict, expected: dict) -> None:
        for section in expected:
            with self.subTest(section=section):
                self.assertEqual(actual[section], expected[section])

    def test_wal_pack_and_legacy_read_contract_keep_newer_writes(self) -> None:
        live = Storage(self.workspace.root / "live")
        self.enterContext(patch.dict(os.environ))
        live.configure()
        app = App.import_from(self.reader_root)
        db = app.db
        self.addCleanup(db.release_wal_keeper)
        self.assertEqual(Path(db.DB_PATH).resolve(), live.database)
        golden = json.loads((DATA / "oracle_manifest.json").read_bytes())
        self.assertEqual(golden["oracle_commit"], COMMIT)
        expected = golden["manifest"]
        with fixed_inputs(app), ExitStack() as handles:
            app.init()
            keeper = handles.enter_context(closing(db.get_db_connection()))
            fixture = seed(app)
            self.assertEqual(tuple(keeper.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()), (0, 0, 0))
            self.assertEqual(db.set_story_bank(fixture.alice, 29), 29)
            main_only = self.workspace.root / "main-only.sqlite3"
            shutil.copyfile(live.database, main_only)
            with closing(sqlite3.connect(main_only)) as conn:
                self.assertEqual(conn.execute("SELECT deposit FROM story_bank_accounts WHERE user_id=?",
                                              (fixture.alice,)).fetchone(), (23,))

            def source_file_evidence() -> list[dict]:
                return [file_entry(live.database), file_entry(live.database.with_name(live.database.name + "-wal"))]

            before = source_file_evidence()
            self.assert_database(capture_database(keeper), expected["database"])
            self.assertGreater(before[1]["bytes"], 0)
            pack = self.workspace.capture(live.database)
            self.assertEqual(source_file_evidence(), before)
            evidence = self.workspace.verify(pack)
            pack_files = {p: file_entry(p) for p in pack.iterdir()}
            self.assertIn(("matches", fixture.deleted_match_seq), evidence["database"]["sqlite_sequence"])
            self.assertEqual(len(evidence["database"]["tables"]), expected["database"]["schema_counts"]["table"])

            self.assertEqual(db.set_story_bank(fixture.alice, 31), 31)
            late_match = db.save_match_summary({"mode": "s5-late-synthetic", "ended_at": STAMP})
            late_attachment, _ = app.attachment.save_attachment(fixture.alice, PNG)
            newer_files = source_file_evidence()
            newer_attachment_files = {p: file_entry(p) for p in live.attachments.iterdir()}
            target = self.workspace.restore_new(pack, "restored.sqlite3")
            self.assertEqual(file_entry(target), evidence["database_file"])
            empty_objects = self.workspace.root / "unrestored-objects"
            with patch.object(db, "DB_PATH", str(target)), patch.dict(os.environ, {
                "GTN_REPLAY_BLOB_DIR": str(empty_objects / "replays"),
                "GTN_FEEDBACK_ATTACHMENTS_DIR": str(empty_objects / "attachments"),
                "GTN_TITLE_CATALOG_BACKUP_DIR": str(empty_objects / "title-backups"),
            }):
                with closing(db.get_db_connection()) as restored:
                    self.assert_database(capture_database(restored), expected["database"])
                    self.assertEqual(read_accounts(app, fixture), expected["readers"]["accounts"])
                    self.assertEqual(read_assets(app, fixture), expected["readers"]["assets"])
                    self.assertEqual(read_story(app, fixture, bank=29), expected["readers"]["story"])
                    package = app.replay.build_replay_download_package(fixture.inline)
                    payload = package["payload"]
                    self.assertEqual(payload[:8], b"GTNRPL1\n")
                    header_len = struct.unpack_from(">I", payload, 8)[0]
                    compressed = payload[12 + header_len:]
                    inline = expected["readers"]["replays"][str(fixture.inline)]
                    self.assertEqual(package["sha256"], inline["raw_sha256"])
                    self.assertEqual({"bytes": len(compressed), "sha256": sha256(compressed)}, inline["compressed"])
                    self.assert_database(capture_database(restored), expected["database"])
                    self.assertIsNone(restored.execute("SELECT 1 FROM matches WHERE id=?", (late_match,)).fetchone())
                    self.assertIsNone(restored.execute("SELECT 1 FROM feedback_attachments WHERE id=?",
                                                      (late_attachment,)).fetchone())
                    self.assertEqual(db.save_match_summary({"mode": "s5-restore-probe", "ended_at": STAMP}),
                                     fixture.deleted_match_seq + 1)
            self.assertEqual(source_file_evidence(), newer_files)
            self.assertEqual(db.get_story_bank(fixture.alice), 31)
            self.assertIsNotNone(keeper.execute("SELECT 1 FROM matches WHERE id=?", (late_match,)).fetchone())
            self.assertIsNotNone(keeper.execute("SELECT 1 FROM feedback_attachments WHERE id=?",
                                               (late_attachment,)).fetchone())
            self.assertEqual(len(newer_attachment_files), 2)
            self.assertEqual({p: file_entry(p) for p in live.attachments.iterdir()}, newer_attachment_files)
            self.assertEqual({p: file_entry(p) for p in pack.iterdir()}, pack_files)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, choices=("oracle", "candidate"))
    source = parser.parse_args().source
    SQLitePackChecks.reader_root = CANDIDATE if source == "candidate" else CANDIDATE.with_name("GTN-audit-source")
    sys.path.insert(0, str(SQLitePackChecks.reader_root))
    with tempfile.TemporaryDirectory(prefix=".s5-synthetic-recovery-", dir=HERE) as directory:
        SQLitePackChecks.scratch = Path(directory).resolve(strict=True)
        guard_synthetic_process(SQLitePackChecks.scratch)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(SQLitePackChecks)
        print(f"reader={source} python={sys.version.split()[0]} sqlite={sqlite3.sqlite_version}", flush=True)
        outcome = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if outcome.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
