"""S5 local-only cross-generation witness; fixed fixture, no caller-supplied data paths."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
import zlib
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
ORACLE = CANDIDATE.with_name('GTN-audit-source')
sys.path.insert(0, str(HERE.parent / 'data'))
from snapshot_support import Storage, check_isolation, install_isolation, require_equal, sha256, sqlite_backup
from snapshot_restore import clean_scratch, copy_objects
from synthetic_fixture import App, PNG, fixed_inputs, seed
from synthetic_readers import read_other_objects, read_replays


def capture(name: str, scratch: Path, database: Storage, objects: Storage) -> Storage:
    target = Storage(scratch / name)
    assert not target.root.exists()
    # This DB is explicitly in the scratch fixture, never opened by a production service.
    with closing(sqlite3.connect(database.database)) as conn:
        sqlite_backup(conn, target.database)
    copy_objects(objects, target)
    return target


def object_path(root: Path, key: str, pattern: str) -> Path:
    # These are generated keys, not a backup importer or arbitrary path interface.
    assert re.fullmatch(pattern, key)
    path = root / key
    assert path.resolve() == path and path.is_relative_to(root)
    return path


def reconcile(storage: Storage) -> tuple[dict, list[str]]:
    result = {'replay': {}, 'feedback': {}}
    missing = []
    with closing(sqlite3.connect(storage.database)) as conn:
        conn.execute('PRAGMA query_only=ON')
        require_equal(conn.execute('PRAGMA integrity_check').fetchall(), [('ok',)], 'SQLite integrity')
        require_equal(conn.execute('PRAGMA foreign_key_check').fetchall(), [], 'SQLite foreign keys')
        for ident, key, size, digest in conn.execute(
            "SELECT id,replay_blob_path,replay_size,replay_sha256 FROM match_replays "
            "WHERE COALESCE(replay_blob_path, '') <> '' ORDER BY id"
        ):
            path = object_path(storage.replays, key, r'[0-9a-f]{2}/[0-9a-f]{12}-[0-9a-f]{32}\.zlib')
            if not path.is_file():
                missing.append(f'replay:{ident}')
                continue
            # Known bounded synthetic fixtures. This is not a public replay decoder.
            assert 0 < size <= 65536 and path.stat().st_size == size
            compressed = path.read_bytes()
            decoder = zlib.decompressobj()
            decoded = decoder.decompress(compressed, 256 * 1024 + 1)
            assert len(decoded) <= 256 * 1024 and decoder.eof and not decoder.unused_data
            require_equal(sha256(decoded), digest, 'stored replay JSON digest')
            result['replay'][str(ident)] = sha256(compressed)
        for ident, name, size in conn.execute(
            'SELECT id,filename,size_bytes FROM feedback_attachments ORDER BY id'
        ):
            path = object_path(storage.attachments, name, r'[A-Za-z0-9]{20,24}\.png')
            if not path.is_file():
                missing.append(f'feedback:{ident}')
                continue
            assert 0 < size <= 307200 and path.stat().st_size == size
            result['feedback'][str(ident)] = sha256(path.read_bytes())
    return result, missing


def grayscale_png(gray: int) -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))

    header = struct.pack('>IIBBBBB', 1, 1, 8, 4, 0, 0, 0)
    signature = b'\x89PNG\r\n\x1a\n'
    pixels = zlib.compress(bytes((0, gray, 255)))
    return signature + chunk(b'IHDR', header) + chunk(b'IDAT', pixels) + chunk(b'IEND', b'')


def exercise(app: App, scratch: Path, live: Storage) -> dict:
    app.init()
    f = seed(app)
    with closing(app.db.get_db_connection()) as keeper:
        require_equal(tuple(keeper.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()),
                      (0, 0, 0), 'initial drained WAL')
        coherent = capture('coherent', scratch, live, live)
        trusted, missing = reconcile(coherent)
        require_equal(missing, [], 'quiesced coherent generation')
        require_equal((len(trusted['replay']), len(trusted['feedback'])), (1, 1), 'tracked sidecars')

        old_stamp = '2001-01-01T00:00:00Z'
        summary = {'mode': 'duel', 'players': ['Synthetic Alice', 'Synthetic Bob'],
                   'player_ids': [f.alice, f.bob], 'winner_index': 1, 'rounds': 1, 'ended_at': old_stamp}
        match_id = app.db.save_match_summary(summary)
        late_replay = app.replay.save_replay_snapshot(match_id, summary, game_version='synthetic-epoch')
        late_attachment, late_url = app.attachment.save_attachment(f.alice, PNG)
        assert Path(f'{live.database}-wal').stat().st_size > 0, 'late writes must reach the open WAL'

        # Cross DB commit boundary in the other direction: old object tree, later DB.
        objects_first = capture('objects-first', scratch, live, coherent)
        _, missing_on_create = reconcile(objects_first)
        require_equal(missing_on_create, [f'replay:{late_replay}', f'feedback:{late_attachment}'],
                      'copy-first loses newly committed objects with a valid SQLite file')

        pre_prune = capture('pre-prune', scratch, live, live)
        _, pre_prune_missing = reconcile(pre_prune)
        require_equal(pre_prune_missing, [], 'coherent snapshot after append')
        # Real retention code on known synthetic rows only: the first replay is held.
        with patch.object(app.replay, '_cutoff_iso', return_value='2020-01-01T00:00:00Z'):
            preview = app.replay.cleanup_old_replays(retention_days=1, dry_run=True)
            require_equal(preview['deleted_replays'], 1, 'one scratch replay expires')
            prune = app.replay.cleanup_old_replays(retention_days=1)
        require_equal((prune['deleted_replays'], prune['deleted_external_files'], prune['external_file_delete_errors']),
                      (1, 1, 0), 'retention prunes the scratch object')
        db_first = capture('db-first', scratch, pre_prune, live)
        _, missing_on_cleanup = reconcile(db_first)
        require_equal(missing_on_cleanup, [f'replay:{late_replay}'], 'object copy after cleanup misses a snapshotted object')
        _, live_missing = reconcile(live)
        require_equal(live_missing, [], 'live generation internally coherent after cleanup')
        require_equal(app.replay.get_replay(late_replay), None, 'live retention stays effective')
        assert app.attachment.open_attachment_file(late_url.rsplit('/', 1)[-1]) is not None

    restored = capture('new-restore', scratch, coherent, coherent)
    restored.configure()
    app.db.DB_PATH = str(restored.database)
    read_replays(app, restored, f)
    attachment = read_other_objects(app, restored, f)['attachment']
    actual, missing = reconcile(restored)
    require_equal((actual, missing), (trusted, []), 'old readers and coherent object witness on restore')

    # A different valid, same-length PNG in an isolated archive copy: keeping
    # size and MIME from the old DB alone is not equivalent to an anchored digest.
    damaged = capture('same-size-substitution', scratch, coherent, coherent)
    replacement = grayscale_png(67)
    require_equal(len(replacement), attachment['bytes'], 'same-size benign fixture PNG')
    assert replacement != PNG
    (damaged.attachments / attachment['key']).write_bytes(replacement)
    different, missing = reconcile(damaged)
    require_equal((different['replay'], missing), (trusted['replay'], []), 'DB/replay/length checks alone still pass')
    assert different['feedback'] != trusted['feedback'], 'snapshot-time SHA identifies different bytes'
    require_equal(reconcile(coherent), (trusted, []), 'prior good snapshot was not replaced')
    return {'coherent_object_counts': {key: len(items) for key, items in trusted.items()},
            'late_commits_lost': len(missing_on_create), 'pruned_object_lost': len(missing_on_cleanup),
            'same_size_detected_by_frozen_manifest': True, 'archive_unchanged': True}


def main() -> None:
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode):
        raise SystemExit('run with the local pinned interpreter and -I -B')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', choices=('oracle', 'candidate'), required=True)
    args = parser.parse_args()
    source = (ORACLE if args.source == 'oracle' else CANDIDATE).resolve(strict=True)
    base = Path(tempfile.mkdtemp(prefix='gtn-object-epoch-')).resolve(strict=True)
    try:
        install_isolation(base)
        require_equal(set(check_isolation(base).values()), {'blocked'}, 'fixture isolation')
        live = Storage(base / 'live')
        live.configure()
        sys.path.insert(0, str(source))
        app = App.import_from(source)
        require_equal(Path(app.db.DB_PATH).resolve(), live.database, 'app uses the owned fixture DB')
        with fixed_inputs(app):
            result = exercise(app, base, live)
    except Exception as error:
        import traceback
        traceback.print_exception(error)
        result = None
    finally:
        clean_scratch(base)
    if result is None:
        raise SystemExit(1)
    print(json.dumps({'status': 'PASS', 'tree': args.source, **result}, sort_keys=True))


if __name__ == '__main__':
    main()
