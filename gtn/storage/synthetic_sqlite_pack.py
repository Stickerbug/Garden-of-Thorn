"""SQLite-only point-in-time recovery for an owned synthetic test workspace."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path, PureWindowsPath
from typing import Iterator, TypedDict

_DATABASE = "snapshot.sqlite3"
_MANIFEST = "manifest.json"
_FORMAT = "gtn-synthetic-sqlite-pack-v1"
_SIDECARS = ("-wal", "-shm", "-journal")
_SQLITE_HEADER = b"SQLite format 3\x00"


class SyntheticPackError(ValueError):
    """The input is out of scope or cannot be reconciled as one SQLite generation."""


class FileEvidence(TypedDict):
    bytes: int
    sha256: str


class TableEvidence(TypedDict):
    rows: int
    rows_sha256: str
    primary_key_sha256: str | None


class DatabaseEvidence(TypedDict):
    schema_sha256: str
    user_version: int
    application_id: int
    integrity_check: str
    foreign_key_violations: int
    tables: dict[str, TableEvidence]
    sqlite_sequence: list[tuple[str, int]]


class SyntheticPackManifest(TypedDict):
    format: str
    database_file: FileEvidence
    database: DatabaseEvidence


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _file_evidence(path: Path) -> FileEvidence:
    with path.open("rb") as handle:
        return {"bytes": os.fstat(handle.fileno()).st_size, "sha256": hashlib.file_digest(handle, "sha256").hexdigest()}


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _cell(value: str | int | float | bytes | None) -> object:
    if isinstance(value, bytes):
        return ["blob", len(value), _digest(value)]
    if isinstance(value, float):
        return ["real", value.hex()]
    return value  # JSON preserves TEXT, INTEGER and NULL as distinct types.


def _multiset(rows: list[bytes]) -> str:
    return _digest(b"[" + b",".join(sorted(rows)) + b"]")


def _database_evidence(conn: sqlite3.Connection) -> DatabaseEvidence:
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise SyntheticPackError("SQLite integrity_check failed")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise SyntheticPackError("SQLite foreign_key_check failed")

    ddl = conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name").fetchall()
    if not ddl:
        raise SyntheticPackError("expected a populated SQLite schema")
    structure = {}
    tables: dict[str, TableEvidence] = {}
    for kind, name, _, _ in ddl:
        if kind != "table" or name.startswith("sqlite_"):
            continue
        quoted = _quoted(name)
        columns = conn.execute(f"PRAGMA table_xinfo({quoted})").fetchall()
        structure[name] = [columns, conn.execute(f"PRAGMA foreign_key_list({quoted})").fetchall()]
        # Select an explicit projection so SELECT * hiding virtual/generated columns
        # cannot silently shift the index of the primary-key projection.
        projection = ",".join(_quoted(column[1]) for column in columns)
        pk = sorted((column[5], index) for index, column in enumerate(columns) if column[5])
        rows, keys = [], []
        for row in conn.execute(f"SELECT {projection} FROM {quoted}"):
            cells = [_cell(value) for value in row]
            rows.append(_json(cells))
            if pk:
                keys.append(_json([cells[index] for _, index in pk]))
        tables[name] = {"rows": len(rows), "rows_sha256": _multiset(rows),
                        "primary_key_sha256": _multiset(keys) if pk else None}

    sequence = []
    if any(kind == "table" and name == "sqlite_sequence" for kind, name, *_ in ddl):
        sequence = conn.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name, seq").fetchall()
        if any(type(name) is not str or type(seq) is not int for name, seq in sequence):
            raise SyntheticPackError("invalid sqlite_sequence entries")
    return {
        "schema_sha256": _digest(_json([ddl, structure])),
        "user_version": conn.execute("PRAGMA user_version").fetchone()[0],
        "application_id": conn.execute("PRAGMA application_id").fetchone()[0],
        "integrity_check": "ok",
        "foreign_key_violations": 0,
        "tables": tables,
        "sqlite_sequence": sequence,
    }


def _read_only(path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    uri = path.as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    conn = sqlite3.connect(uri, uri=True, timeout=0.25)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
    except BaseException:
        conn.close()
        raise
    return conn


def _capture_source(path: Path) -> sqlite3.Connection:
    # Read the format bytes, not the data, before deciding which VFS open is safe.
    # Opening a closed WAL database normally can create sidecars despite mode=ro.
    with path.open("rb") as handle:
        header = handle.read(100)
    if len(header) != 100 or not header.startswith(_SQLITE_HEADER):
        raise SyntheticPackError("capture source is not a SQLite database")
    wal, shm, journal = (path.with_name(path.name + suffix) for suffix in _SIDECARS)
    if os.path.lexists(journal):
        raise SyntheticPackError("capture source has a rollback journal")
    present = (os.path.lexists(wal), os.path.lexists(shm))
    if present == (True, True) and header[18:20] == b"\x02\x02":
        for sidecar in (wal, shm):
            _plain_file(sidecar)
        return _read_only(path)
    if any(present):
        raise SyntheticPackError("capture source has unexpected or incomplete WAL sidecars")
    # The caller owns this workspace and keeps a sidecar-free source quiescent.
    return _read_only(path, immutable=True)


def _backup_progress(status: int, _remaining: int, _total: int) -> None:
    if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        raise SyntheticPackError("SQLite capture source is busy or locked")


def _manifest(database: Path, evidence: FileEvidence) -> SyntheticPackManifest:
    with closing(_read_only(database, immutable=True)) as conn:
        return {"format": _FORMAT, "database_file": evidence, "database": _database_evidence(conn)}


def _plain_file(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve(strict=True) != path:
        raise SyntheticPackError("expected a plain, unlinked SQLite pack/source file")


def _pack_files(pack: Path) -> tuple[Path, Path]:
    if {child.name for child in pack.iterdir()} != {_DATABASE, _MANIFEST}:
        raise SyntheticPackError("SQLite pack must contain exactly the database and manifest, without sidecars")
    database, manifest = pack / _DATABASE, pack / _MANIFEST
    for path in (database, manifest):
        _plain_file(path)
    return database, manifest


def _verify(pack: Path) -> SyntheticPackManifest:
    database, manifest = _pack_files(pack)
    recorded = manifest.read_bytes()
    try:
        parsed = json.loads(recorded)
    except (ValueError, RecursionError) as exc:
        raise SyntheticPackError("invalid synthetic SQLite pack manifest JSON") from exc
    if not isinstance(parsed, dict) or parsed.get("format") != _FORMAT:
        raise SyntheticPackError("not a supported synthetic SQLite pack manifest")
    evidence = _file_evidence(database)
    if parsed.get("database_file") != evidence:
        raise SyntheticPackError("SQLite pack database byte fingerprint differs")
    rebuilt = _manifest(database, evidence)
    if recorded != _json(rebuilt) + b"\n":
        raise SyntheticPackError("SQLite pack manifest differs from canonical database evidence")
    return rebuilt


class SyntheticSQLiteWorkspace:
    """Use via synthetic_sqlite_workspace(); callers provide only synthetic files."""

    def __init__(self, root: Path) -> None:
        self._root = Path(tempfile.mkdtemp(prefix=".gtn-synthetic-sqlite-", dir=root)).resolve(strict=True)

    @property
    def root(self) -> Path:
        return self._root

    def _member(self, path: Path) -> None:
        if path == self._root or not path.is_relative_to(self._root) or path.resolve(strict=True) != path:
            raise SyntheticPackError("SQLite path must be a canonical descendant of the synthetic workspace")

    def capture(self, source: Path) -> Path:
        """Back up the source into a fresh pack generated under the workspace."""
        try:
            self._member(source)
            _plain_file(source)
            with ExitStack() as on_failure:
                with closing(_capture_source(source)) as reader:
                    pack = Path(tempfile.mkdtemp(prefix="pack-", dir=self._root))
                    on_failure.callback(shutil.rmtree, pack)
                    database = pack / _DATABASE
                    with closing(sqlite3.connect(database)) as writer:
                        reader.backup(writer, progress=_backup_progress)
                (pack / _MANIFEST).write_bytes(_json(_manifest(database, _file_evidence(database))) + b"\n")
                _pack_files(pack)
                on_failure.pop_all()
        except (OSError, sqlite3.Error, UnicodeError) as exc:
            raise SyntheticPackError("could not capture synthetic SQLite pack") from exc
        return pack

    def verify(self, pack: Path) -> SyntheticPackManifest:
        """Require exact files and recompute the canonical manifest read-only."""
        try:
            self._member(pack)
            return _verify(pack)
        except (OSError, sqlite3.Error, UnicodeError) as exc:
            raise SyntheticPackError("could not verify synthetic SQLite pack") from exc

    def restore_new(self, pack: Path, filename: str) -> Path:
        """Publish a checked SQLite file to a new basename; never replace any file."""
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.sqlite3", filename)
                or PureWindowsPath(filename).is_reserved()):
            raise SyntheticPackError("restore requires a simple new .sqlite3 basename")
        target = self._root / filename
        if any(os.path.lexists(target.with_name(filename + suffix)) for suffix in ("", *_SIDECARS)):
            raise SyntheticPackError("restore target or a SQLite sidecar already exists")
        try:
            self._member(pack)
            database, manifest = _pack_files(pack)
            with tempfile.TemporaryDirectory(prefix=".restore-", dir=self._root) as temp:
                stage = Path(temp)
                shutil.copyfile(database, stage / _DATABASE)
                shutil.copyfile(manifest, stage / _MANIFEST)
                _verify(stage)
                # Same-filesystem, no-clobber publication; no replace/copy fallback.
                os.link(stage / _DATABASE, target)
        except (OSError, sqlite3.Error, UnicodeError) as exc:
            raise SyntheticPackError("could not restore synthetic SQLite pack to a new target") from exc
        return target


@contextmanager
def synthetic_sqlite_workspace(parent: Path) -> Iterator[SyntheticSQLiteWorkspace]:
    """Allocate a new isolated root under a caller-owned local test directory."""
    workspace = SyntheticSQLiteWorkspace(parent.resolve(strict=True))
    try:
        yield workspace
    finally:
        shutil.rmtree(workspace.root)
