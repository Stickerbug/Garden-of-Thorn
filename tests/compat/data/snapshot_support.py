"""Test-only isolation, hashing and backup helpers. No application imports here."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def require_equal(actual: Any, expected: Any, label: str) -> None:
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def install_isolation(scratch: Path) -> None:
    """Deny Python networking/child creation and confine audited writes/connects.

    This is a guard for this known Python workload, not an OS security sandbox.
    """
    os.environ.clear()
    for name in ("TMP", "TEMP", "TMPDIR"):
        os.environ[name] = str(scratch)
    os.environ["GTN_REPLAY_EXTERNAL_BLOBS"] = "1"
    sys.dont_write_bytecode = True

    def inside(path: object) -> None:
        if not isinstance(path, (str, bytes, os.PathLike)):
            raise PermissionError("S0 write without a verifiable scratch path")
        decoded = os.fsdecode(path)
        if not Path(decoded).resolve().is_relative_to(scratch):
            raise PermissionError(f"S0 write outside scratch: {decoded}")

    def guard(event: str, args: tuple[Any, ...]) -> None:
        if event.startswith(("socket.", "subprocess.", "ctypes.")) or event in {
            "urllib.Request", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork",
            "os.forkpty", "os.startfile", "os.startfile/2", "_winapi.CreateProcess",
        }:
            raise PermissionError(f"S0 disallows network/process/native escape: {event}")
        if event == "open":
            path, _, flags = args
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                inside(path)
        elif event == "sqlite3.connect":
            path = os.fsdecode(args[0])
            if not Path(path).is_absolute() or path.startswith("file:"):
                raise PermissionError("S0 requires an absolute non-URI SQLite path")
            inside(path)
        elif event in {"os.symlink", "os.link", "os.truncate"}:
            raise PermissionError(f"S0 disallows links and direct truncation: {event}")
        elif event == "os.rename":
            inside(args[0])
            inside(args[1])
        elif event in {"os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.utime"}:
            inside(args[0])

    sys.addaudithook(guard)


def check_isolation(scratch: Path) -> dict[str, str]:
    # Synthetic audit events exercise the hook without attempting an actual process,
    # network connection, or out-of-scope file write if an interpreter lacks auditing.
    probes = {
        "network": ("socket.connect", None, ("127.0.0.1", 1)),
        "process": ("subprocess.Popen", "never-run", [], None, None),
        "filesystem": ("open", str(scratch.parent / "never-write"), "wb", os.O_WRONLY),
        "sqlite": ("sqlite3.connect", str(scratch.parent / "never-open.sqlite3")),
    }
    result = {}
    for name, (event, *args) in probes.items():
        try:
            sys.audit(event, *args)
        except PermissionError as exc:
            if not str(exc).startswith("S0 "):
                raise
            result[name] = "blocked"
        else:
            raise AssertionError(f"isolation probe unexpectedly allowed: {name}")
    return result


@dataclass(frozen=True)
class Storage:
    root: Path

    @property
    def database(self) -> Path:
        return self.root / "sqlite" / "gtn.sqlite3"

    @property
    def attachments(self) -> Path:
        return self.root / "attachments"

    @property
    def replays(self) -> Path:
        return self.root / "replay-blobs"

    @property
    def titles(self) -> Path:
        return self.root / "title-backups"

    def configure(self) -> None:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        os.environ.update({
            "GTN_DB_PATH": str(self.database),
            "GTN_FEEDBACK_ATTACHMENTS_DIR": str(self.attachments),
            "GTN_REPLAY_BLOB_DIR": str(self.replays),
            "GTN_TITLE_CATALOG_BACKUP_DIR": str(self.titles),
        })


def file_entry(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    return {"bytes": len(data), "sha256": sha256(data)}


def file_set(root: Path) -> dict[str, dict[str, Any]]:
    return {
        item.relative_to(root).as_posix(): file_entry(item)
        for item in sorted(root.rglob("*")) if item.is_file()
    }


def object_entries(storage: Storage) -> dict[str, Any]:
    return {
        "attachments": file_set(storage.attachments),
        "replays": file_set(storage.replays),
        "title_backups": file_set(storage.titles),
    }


def file_manifest(storage: Storage) -> dict[str, Any]:
    return {"db_file": file_entry(storage.database), "objects": object_entries(storage)}


def sqlite_backup(source: sqlite3.Connection, dest: Path) -> None:
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(dest)) as target:
        source.backup(target)


def pack_sqlite(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"blob_bytes": len(value), "blob_sha256": sha256(value)}
    return value


def quote_sqlite(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def capture_database(
    conn: sqlite3.Connection, *, compatible_index: tuple[str, str, str, str] | None = None,
) -> dict[str, Any]:
    """Capture schema and full synthetic row multiset, without SQLite page layout."""
    modes = {
        key: conn.execute(f"PRAGMA {key}").fetchone()[0]
        for key in ("journal_mode", "foreign_keys", "user_version", "application_id")
    }
    require_equal(modes["journal_mode"], "wal", "journal mode")
    require_equal(modes["foreign_keys"], 1, "FK checking enabled")
    quick_check = [row[0] for row in conn.execute("PRAGMA quick_check")]
    foreign_keys = [tuple(row) for row in conn.execute("PRAGMA foreign_key_check")]
    require_equal(quick_check, ["ok"], "SQLite quick_check")
    require_equal(foreign_keys, [], "SQLite foreign_key_check")

    ddl = [list(row) for row in conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name",
    )]
    if compatible_index is not None:
        expected = list(compatible_index)
        actual = [entry for entry in ddl if entry[1] == compatible_index[1]]
        require_equal(actual, [expected], "additional performance index definition")
        ddl.remove(expected)
    catalog = {"table": 0, "index": 0, "autoindex": 0, "trigger": 0, "view": 0}
    structure = {}
    populated = {}
    for kind, name, _, sql in ddl:
        if kind == "index" and sql is None:
            catalog["autoindex"] += 1
            continue
        if name.startswith("sqlite_"):
            continue
        catalog[kind] += 1
        if kind != "table":
            continue
        table = quote_sqlite(name)
        structure[name] = {
            pragma: [list(row) for row in conn.execute(f"PRAGMA {pragma}({table})")]
            for pragma in ("table_xinfo", "foreign_key_list")
        }
        rows = sorted(
            json_bytes([pack_sqlite(value) for value in row])
            for row in conn.execute(f"SELECT * FROM {table}")
        )
        if rows:
            populated[name] = {"rows": len(rows), "sha256": sha256(b"[" + b",".join(rows) + b"]")}

    sequence = dict(conn.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name"))
    return {
        "pragma": modes,
        "quick_check": quick_check,
        "foreign_key_errors": len(foreign_keys),
        "schema_sha256": sha256(json_bytes({"ddl": ddl, "structure": structure})),
        "schema_counts": catalog,
        "row_counts": dict(Counter({name: row["rows"] for name, row in populated.items()})),
        "row_sha256": {name: row["sha256"] for name, row in populated.items()},
        "sequence": sequence,
    }
