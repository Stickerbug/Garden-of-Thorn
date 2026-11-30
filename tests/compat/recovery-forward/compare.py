"""Synthetic single-writer forward recovery with a frozen old reader. No live paths."""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing, redirect_stdout
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
ORACLE = CANDIDATE.with_name('GTN-audit-source')
sys.path[:0] = [str(HERE.parent / 'data'), str(HERE.parent)]
from run_local_gates import clean_environment, git
from snapshot_restore import copy_objects
from snapshot_support import (Storage, capture_database, check_isolation, file_manifest,
                              install_isolation, json_bytes, require_equal, sha256, sqlite_backup)
from synthetic_fixture import ACCOUNTS, App, COMMIT, Fixture, PNG, STAMP, fixed_inputs, seed
from synthetic_readers import capture_readers, read_accounts, read_assets, read_story

ARM_PHASES = {'advance-oracle', 'advance-candidate', 'read-oracle', 'read-candidate'}
CHANGES = {
    'matches': 1, 'match_participants': 2, 'match_replays': 1,
    'public_issues': 1, 'public_issue_status_history': 1, 'feedback_attachments': 1,
    'story_bank_accounts': 0,
}


def import_app(source: Path, storage: Storage) -> App:
    storage.configure()
    sys.path.insert(0, str(source))
    app = App.import_from(source)
    require_equal(Path(app.db.DB_PATH).resolve(), storage.database, 'owned absolute SQLite path')
    return app


def restore(archive: Storage, target: Storage, trusted: dict) -> None:
    """Only an unoccupied fixture root; verify the parent-owned receipt before and after copy."""
    require_equal(file_manifest(archive), trusted, 'anchored joint generation')
    target.root.mkdir(exist_ok=False)
    target.database.parent.mkdir()
    with archive.database.open('rb') as source, target.database.open('xb') as dest:
        shutil.copyfileobj(source, dest)
    copy_objects(archive, target)
    require_equal(file_manifest(target), trusted, 'exact restored bytes and object inventory')


def freeze(keeper, live: Storage, archive: Storage) -> dict:
    archive.root.mkdir(exist_ok=False)
    # No other application/timer/worker writes or removes objects during this fixture.
    sqlite_backup(keeper, archive.database)
    copy_objects(live, archive)
    return file_manifest(archive)


def logical(app: App) -> dict:
    with closing(app.db.get_db_connection()) as conn:
        return capture_database(conn)


def object_readers(app: App, storage: Storage, fixture: Fixture, late: dict | None) -> dict:
    """Compare old and added objects through their existing readers, not path existence alone."""
    replay_ids = (fixture.external, fixture.inline) + ((late['replay'],) if late else ())
    attachments = [(fixture.attachment, fixture.issue, fixture.alice, fixture.attachment_token)]
    if late:
        attachments.append((late['attachment'], late['issue'], fixture.bob, late['token']))
    replays, uploads = {}, {}
    with closing(app.db.get_db_connection()) as conn:
        for rid in replay_ids:
            meta = app.replay.get_replay(rid)
            row = conn.execute('SELECT * FROM match_replays WHERE id=?', (rid,)).fetchone()
            package = app.replay.build_replay_download_package(rid)
            require_equal((meta['id'], meta['match_id'], package['sha256']),
                          (rid, row['match_id'], row['replay_sha256']), 'legacy replay identity and payload digest')
            require_equal([r[0] for r in conn.execute('SELECT user_id FROM match_participants '
                          'WHERE match_id=? ORDER BY user_id', (row['match_id'],))],
                          [fixture.alice, fixture.bob], 'replay match participant IDs')
            require_equal(meta['players'], [a[0] for a in ACCOUNTS], 'replay player display names')
            if late and rid == late['replay']:
                require_equal((row['match_id'], bool(row['replay_blob_path'])), (late['match'], True),
                              'forward external replay points at its new match')
            replays[str(rid)] = {'match': row['match_id'], 'key': row['replay_blob_path'],
                                 'raw_sha256': package['sha256'], 'package_sha256': sha256(package['payload'])}
        for ident, issue, owner, token in attachments:
            row = conn.execute('SELECT uploader_user_id, issue_id, filename, token, size_bytes '
                               'FROM feedback_attachments WHERE id=?', (ident,)).fetchone()
            name = f'{token}.png'
            require_equal(tuple(row), (owner, issue, name, token, len(PNG)), 'attachment identity and ownership')
            listed = app.attachment.attachments_for_issue(issue)
            require_equal(listed, [{'url': f'/feedback-attachments/{token}', 'mime': 'image/png',
                                    'size_bytes': len(PNG)}], 'issued attachment can be listed')
            path, mime = app.attachment.open_attachment_file(token)
            require_equal((Path(path).resolve(), mime), (storage.attachments / name, 'image/png'), 'native file reader')
            require_equal(Path(path).read_bytes(), PNG, 'correct attachment bytes')
            issue_view = app.feedback.get_public_issue(viewer_user_id=owner, issue_id=issue)
            rid = late['replay'] if late and ident == late['attachment'] else fixture.external
            require_equal(issue_view['replay_id'], app.replay.get_replay(rid)['replay_ref'], 'issue replay reference')
            uploads[str(ident)] = {'owner': owner, 'issue': issue, 'replay': rid, 'sha256': sha256(PNG)}
    return {'replays': replays, 'attachments': uploads}


def append(app: App, f: Fixture) -> dict:
    db = app.db
    require_equal(db.set_story_bank(f.alice, 31), 31, 'new ordinary bank deposit')
    summary = {'mode': 'duel', 'players': [a[0] for a in ACCOUNTS], 'player_ids': [f.alice, f.bob],
               'winner_index': 1, 'rounds': 2, 'duration_seconds': 42, 'ended_at': STAMP,
               'replay': {'actions': [{'i': 1, 't': 4, 'action': 's5-forward-fixture'}]}}
    mid = db.save_match_summary(summary)
    require_equal(mid, f.deleted_match_seq + 1, 'new match does not reuse the pre-handoff deleted ID')
    token = 'ForwardSynthetic000001'
    with patch.object(app.replay, 'uuid', SimpleNamespace(uuid4=lambda: UUID(int=100))), patch.object(
        app.attachment, 'secrets', SimpleNamespace(token_urlsafe=lambda _: token),
    ):
        rid = app.replay.save_replay_snapshot(mid, summary, game_version='s5-forward-fixture', git_sha=COMMIT)
        issue = app.feedback.create_public_issue(
            f.bob, kind='bug', title='S5 synthetic report', body='S5 synthetic next generation',
            replay_id=app.replay.get_replay(rid)['replay_ref'], game_version='s5-forward-fixture',
        )['id']
        aid, url = app.attachment.save_attachment(f.bob, PNG, declared_name='new-fixture.png')
        require_equal(url.rsplit('/', 1)[-1], token, 'new independent fixture key')
        app.attachment.attach_to_issue(aid, issue)
    return {'match': mid, 'replay': rid, 'issue': issue, 'attachment': aid, 'token': token}


def observe(app: App, live: Storage, f: Fixture, bank: int, late: dict | None) -> dict:
    return {'accounts': read_accounts(app, f), 'assets': read_assets(app, f),
            'story': read_story(app, f, bank), 'objects': object_readers(app, live, f, late)}


def worker(phase: str, scratch_path: str, nonce: str) -> dict:
    scratch = Path(scratch_path).resolve(strict=True)
    assert scratch.parent == Path(tempfile.gettempdir()).resolve(strict=True)
    assert scratch.name.startswith('gtn-forward-') and (scratch / 'owner').read_text(encoding='ascii') == nonce
    request = json.load(sys.stdin)
    install_isolation(scratch)
    require_equal(check_isolation(scratch), dict.fromkeys(('network', 'process', 'filesystem', 'sqlite'), 'blocked'),
                  'active Python guard')
    archive0 = Storage(scratch / 'archive0')
    if phase == 'seed':
        live = Storage(scratch / 'seed-live')
        assert not live.root.exists()
        app = import_app(ORACLE, live)
        with fixed_inputs(app):
            app.init()
            f = seed(app)
            require_equal(app.db.set_story_bank(f.alice, 29), 29, 'initial cutover waterline')
            capture_readers(app, live, f, 29)
            expected = observe(app, live, f, 29, None)
            baseline = logical(app)
            with closing(app.db.get_db_connection()) as keeper:
                files0 = freeze(keeper, live, archive0)
        return {'fixture': asdict(f), 'logical': baseline, 'view': expected, 'files': files0}

    arm = phase.split('-', 1)[1]
    live = Storage(scratch / phase)
    archive1 = Storage(scratch / ('archive1-' + arm))
    base = request['base']
    f = Fixture(**base['fixture'])
    if phase.startswith('advance-'):
        restore(archive0, live, base['files'])
        app = import_app(CANDIDATE if arm == 'candidate' else ORACLE, live)
        with fixed_inputs(app), closing(app.db.get_db_connection()) as keeper:
            require_equal(logical(app), base['logical'], 'point-in-time initial SQL and IDs')
            require_equal(observe(app, live, f, 29, None), base['view'], 'read before taking ownership')
            require_equal(tuple(keeper.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()), (0, 0, 0),
                          'clean initial WAL boundary')
            late = append(app, f)
            assert Path(str(live.database) + '-wal').stat().st_size > 0
            main_only = scratch / f'main-only-{arm}.sqlite3'
            shutil.copyfile(live.database, main_only)
            with closing(sqlite3.connect(main_only)) as conn:
                require_equal(conn.execute('SELECT deposit FROM story_bank_accounts WHERE user_id=?',
                                           (f.alice,)).fetchone()[0], 29, 'main-only copy misses forward deposit')
            expected = observe(app, live, f, 31, late)
            updated = logical(app)
            files1 = freeze(keeper, live, archive1)
        require_equal(file_manifest(archive0), base['files'], 'do not overwrite initial archive')
        return {'late': late, 'logical': updated, 'view': expected, 'files': files1}

    # Arm always restores to a fresh location and is read by the frozen old application.
    update = request['update']
    refused = Storage(scratch / ('stale-target-' + arm))
    try:
        restore(archive0, refused, update['files'])
    except AssertionError as exc:
        assert str(exc).startswith('anchored joint generation:') and not refused.root.exists()
    else:
        raise AssertionError('the initial archive cannot stand in for the latest generation')
    restore(archive1, live, update['files'])
    try:
        restore(archive1, live, update['files'])
    except FileExistsError:
        require_equal(file_manifest(live), update['files'], 'no clobber on replayed recovery')
    else:
        raise AssertionError('recovery overwrote an existing target')
    app = import_app(ORACLE, live)
    with fixed_inputs(app):
        require_equal(logical(app), update['logical'], 'all schema, rows, and sequences on the old reader')
        require_equal(observe(app, live, f, 31, update['late']), update['view'], 'old reader sees forward writes')
        require_equal(logical(app), update['logical'], 'old reader does not mutate recovered logical state')
        mid = app.db.save_match_summary({'mode': 's5-restore-probe', 'ended_at': STAMP})
        require_equal(mid, update['late']['match'] + 1, 'safe new old-writer sequence after recovery')
        require_equal(logical(app)['sequence']['matches'], mid, 'persisted high-water mark')
    require_equal(file_manifest(archive1), update['files'], 'next generation remains unchanged')
    require_equal(file_manifest(archive0), base['files'], 'original archive remains unchanged')
    return {'next_match_id': mid, 'stale_rejected': True, 'overwrite_rejected': True}


def invoke(phase: str, scratch: Path, nonce: str, request: dict) -> dict:
    args = (sys.executable, '-I', '-X', 'utf8', '-B', str(Path(__file__).resolve()),
            '--worker', phase, str(scratch), nonce)
    result = subprocess.run(args, env=clean_environment(), timeout=100, input=json_bytes(request), capture_output=True)
    if result.returncode:
        raise RuntimeError(f'{phase} exit {result.returncode}: {result.stderr[-5500:].decode("utf-8", errors="replace")}')
    return json.loads(result.stdout)


def verify_delta(base: dict, update: dict) -> None:
    prior, new = base['logical'], update['logical']
    require_equal(new['schema_sha256'], prior['schema_sha256'], 'no schema changes')
    tables = prior['row_sha256'].keys() | new['row_sha256'].keys()
    require_equal({t for t in tables if prior['row_sha256'].get(t) != new['row_sha256'].get(t)},
                  set(CHANGES), 'only expected synthetic tables changed')
    for table, delta in CHANGES.items():
        require_equal(new['row_counts'][table] - prior['row_counts'].get(table, 0), delta, table)
    for category, old in base['view'].items():
        expected = update['view'][category]
        if category == 'story':
            require_equal(expected, {**old, 'bank': 31}, 'original story state, history and save preserved')
        elif category == 'objects':
            for domain, rows in old.items():
                require_equal({key: expected[domain][key] for key in rows}, rows, f'older named {domain} unchanged')
        else:
            require_equal(expected, old, f'original {category} preserved')
    for domain, files in base['files']['objects'].items():
        newer = update['files']['objects'][domain]
        require_equal({key: newer[key] for key in files}, files, f'older {domain} bytes unchanged')
        require_equal(len(newer) - len(files), 0 if domain == 'title_backups' else 1, f'expected new {domain}')


def main() -> None:
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.optimize == 0):
        raise SystemExit('use the audit interpreter with -I -X utf8 -B (assertions enabled)')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', nargs=3, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.worker:
        assert options.worker[0] in ARM_PHASES | {'seed'}
        with redirect_stdout(sys.stderr):
            report = worker(*options.worker)
        print(json_bytes(report).decode('utf-8'))
        return
    assert CANDIDATE != ORACLE.resolve(strict=True)
    require_equal(git(ORACLE, 'rev-parse', 'HEAD').strip(), COMMIT.encode('ascii'), 'frozen commit')
    require_equal(git(ORACLE, 'status', '--porcelain=v1', '--untracked-files=all'), b'', 'clean oracle before')
    with tempfile.TemporaryDirectory(prefix='gtn-forward-') as name:
        root = Path(name).resolve(strict=True)
        from secrets import token_hex
        nonce = token_hex(16)
        (root / 'owner').write_text(nonce, encoding='ascii')
        base = invoke('seed', root, nonce, {})
        updates = {}
        for arm in ('oracle', 'candidate'):
            update = invoke('advance-' + arm, root, nonce, {'base': base})
            verify_delta(base, update)
            recovered = invoke('read-' + arm, root, nonce, {'base': base, 'update': update})
            updates[arm] = {**update, 'recovered': recovered}
        # SQLite page headers need not match between arms; each was separately anchored and copied.
        equivalent = {arm: {k: v for k, v in row.items() if k != 'files'} for arm, row in updates.items()}
        require_equal(equivalent['candidate'], equivalent['oracle'], 'frozen write vs candidate write and rollback')
        require_equal(updates['candidate']['files']['objects'], updates['oracle']['files']['objects'], 'same object bytes')
    require_equal(git(ORACLE, 'status', '--porcelain=v1', '--untracked-files=all'), b'', 'clean oracle after')
    print(json.dumps({'status': 'PASS', 'workers': 5, 'sha256': sha256(json_bytes(equivalent['candidate'])),
                      'bank': [29, 31], 'last_deleted_match': base['fixture']['deleted_match_seq'],
                      'forward_match': updates['candidate']['late']['match'],
                      'changed_tables': sorted(CHANGES), **updates['candidate']['recovered']}, sort_keys=True))


if __name__ == '__main__':
    main()
