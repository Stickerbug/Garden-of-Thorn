"""Compare real 2048/Suika Flask routes and SQLite before/after package moves."""

from __future__ import annotations

import argparse
from contextlib import closing, redirect_stdout
from importlib import import_module
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
ORACLE = CANDIDATE.with_name('GTN-audit-source')
PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
MODULES = ('minigame_2048', 'minigame_2048_service', 'minigame_suika_service', 'minigame_registry')

# -I omits the script directory. These helpers do not import application code.
sys.path[:0] = [str(HERE), str(HERE.parent / 'data')]
from scenario import PUBLIC_ROUTES, prepare, sample
from snapshot_support import check_isolation, json_bytes, sha256, sqlite_backup


def install_app_isolation(private: Path) -> None:
    """Constrain Python-auditable effects; Windows Flask/Click can load kernel32."""
    os.environ.clear()
    sys.dont_write_bytecode = True
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def inside(path: object) -> None:
        if not isinstance(path, (str, bytes, os.PathLike)):
            raise PermissionError('S0 write without a verifiable scratch path')
        if not Path(os.fsdecode(path)).resolve().is_relative_to(private):
            raise PermissionError('S0 effect outside private fixture')

    def guard(event: str, args: tuple) -> None:
        if event in {'socket.bind', 'socket.connect', 'socket.sendto', 'socket.getaddrinfo',
                     'socket.gethostbyname', 'socket.gethostbyname_ex', 'socket.gethostbyaddr',
                     'socket.getnameinfo', 'urllib.Request', 'os.system', 'os.exec', 'os.spawn',
                     'os.posix_spawn', 'os.fork', 'os.forkpty', 'os.startfile', 'os.startfile/2',
                     '_winapi.CreateProcess'} or event.startswith('subprocess.'):
            raise PermissionError(f'S0 blocked application event: {event}')
        if event == 'sqlite3.connect':
            path = os.fsdecode(args[0])
            if not Path(path).is_absolute() or path.startswith('file:'):
                raise PermissionError('S0 requires an absolute non-URI SQLite path')
            inside(path)
        elif event == 'open' and int(args[2] or 0) & write_flags:
            inside(args[0])
        elif event in {'os.mkdir', 'os.rmdir', 'os.remove', 'os.chmod', 'os.utime'}:
            inside(args[0])
        elif event == 'os.rename':
            inside(args[0])
            inside(args[1])
        elif event in {'os.link', 'os.symlink', 'os.truncate'}:
            raise PermissionError(f'S0 blocked application event: {event}')

    sys.addaudithook(guard)


def git(tree: Path, *args: str) -> str:
    return subprocess.check_output(
        ('git', '--no-optional-locks', '-C', str(tree), *args),
        encoding='utf-8', timeout=30,
    ).strip()


def check_oracle() -> None:
    assert git(ORACLE, 'rev-parse', 'HEAD') == PIN, 'frozen oracle SHA mismatch'
    assert not git(ORACLE, 'status', '--porcelain', '--untracked-files=all'), 'frozen oracle is not clean'


def load_app(tree: Path, private: Path, layout: str):
    sys.path.insert(0, str(tree))
    for name in ('data', 'replay', 'feedback', 'titles'):
        (private / name).mkdir()
    os.environ.update({
        'GTN_DB_PATH': str(private / 'synthetic.sqlite'),
        'GTN_BIND_HOST': '127.0.0.1', 'GTN_PORT': '0', 'GTN_GIT_SHA': PIN,
        'GTN_TRUSTED_HOSTS': '127.0.0.1', 'GTN_AI_1V1_TEST_ENABLED': '0',
        'GTN_AI_HUMAN_CAPTURE_ENABLED': '0', 'GTN_STORY_LOCAL_MODE': 'off',
        'GTN_STORY_LOCAL_MODE_FILE': str(private / 'data' / 'story-mode'),
        'GTN_DRAIN_FILE': str(private / 'data' / 'no-drain'),
        'GTN_DISABLE_PUBLIC_CACHE_PREWARM': '1', 'GTN_DB_MAINTENANCE_ENABLED': '0',
        'GTN_DATA_DIR': str(private / 'data'), 'GTN_TITLE_CATALOG_BACKUP_DIR': str(private / 'titles'),
        'GTN_REPLAY_BLOB_DIR': str(private / 'replay'), 'GTN_REPLAY_EXPORT_DIR': str(private / 'replay'),
        'GTN_FEEDBACK_ATTACHMENTS_DIR': str(private / 'feedback'), 'NO_PROXY': '127.0.0.1',
        'SECRET_KEY': 'synthetic-minigame-contract-only',
    })
    for env_key in ('TEMP', 'TMP', 'TMPDIR'):
        os.environ[env_key] = str(private)
    mod_loader = import_module('mod_loader')
    mod_loader.STATIC_MOD_ASSET_DIR = str(private / 'mod-card-art')
    app = import_module('app')
    db = import_module('db')
    assert Path(app.__file__).resolve() == tree / 'app.py' and app.DB_AVAILABLE, app.DB_INIT_ERROR
    assert Path(db.DB_PATH).resolve() == private / 'synthetic.sqlite'
    if layout == 'package':
        assert not any((tree / f'{name}.py').is_file() for name in MODULES), 'root shim or duplicate remains'
    loaded = {}
    for name in MODULES:
        module_name = name if layout == 'root' else f'gtn.minigames.{name}'
        module = import_module(module_name)
        directory = tree if layout == 'root' else tree / 'gtn' / 'minigames'
        assert Path(module.__file__).resolve() == directory / f'{name}.py', module.__file__
        assert getattr(app, name) is module, f'app does not use {module_name}'
        loaded[name] = module_name
    if layout == 'package':
        assert not set(MODULES).intersection(sys.modules), 'root modules imported on package path'
        transport = 'gtn.transport.minigame_http'
        assert Path(sys.modules[transport].__file__).resolve() == tree / 'gtn' / 'transport' / 'minigame_http.py'
        for _, endpoint in PUBLIC_ROUTES:
            view = app.app.view_functions[endpoint]
            assert view.__module__ == transport and view.__name__ == endpoint, endpoint
            assert endpoint not in vars(app), f'root view or forwarding alias remains: {endpoint}'
        loaded['minigame_http'] = transport
    app.app.config['TESTING'] = True
    return app, db, loaded


def worker(role: str, private: Path) -> dict:
    assert private.is_absolute() and private.parent.parent == HERE and private.parent.name.startswith('.gate-')
    tree = CANDIDATE if role == 'candidate' else ORACLE
    # A worker cannot attach to another arm's DB, launch commands, or even use loopback.
    install_app_isolation(private)
    isolation = check_isolation(private)
    app = db = None
    try:
        with redirect_stdout(sys.stderr):
            app, db, modules = load_app(tree, private, 'package' if role == 'candidate' else 'root')
            if role == 'seed':
                fixture = prepare(app, db)
                with closing(db.get_db_connection()) as connection:
                    sqlite_backup(connection, private / 'seed.sqlite')
                return fixture
            fixture = json.loads((private / 'fixture.json').read_text(encoding='utf-8'))
            return {
                'module_paths': modules,
                'isolation': isolation,
                'observed': sample(app, db, fixture),
            }
    finally:
        if db is not None:
            db.release_wal_keeper()


def invoke(role: str, private: Path) -> dict:
    keep = {'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT'}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    proc = subprocess.run(
        (sys.executable, '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--worker', role, str(private)),
        cwd=private, env=env, encoding='utf-8', errors='replace', capture_output=True, timeout=180,
        check=False,
    )
    if proc.returncode:
        raise RuntimeError(f'{role}: worker exit {proc.returncode}\n{proc.stderr[-14000:]}')
    return json.loads(proc.stdout)


def first_difference(left, right, path='observed'):
    if type(left) is not type(right):
        return path, left, right
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return path + '/keys', sorted(left.keys()), sorted(right.keys())
        for key in sorted(left):
            diff = first_difference(left[key], right[key], f'{path}/{key}')
            if diff:
                return diff
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return path + '/length', len(left), len(right)
        for i, (a, b) in enumerate(zip(left, right, strict=True)):
            diff = first_difference(a, b, f'{path}/{i}')
            if diff:
                return diff
        return None
    return None if left == right else (path, left, right)


def compare(left: dict, right: dict, label: str) -> None:
    diff = first_difference(left, right)
    if diff:
        path, before, after = diff
        raise AssertionError(f'{label}: {path} differs\nold: {repr(before)[:1200]}\nnew: {repr(after)[:1200]}')


def run(oracle_only: bool) -> None:
    check_oracle()
    candidate = None if oracle_only else {
        'head': git(CANDIDATE, 'rev-parse', 'HEAD'),
        'branch': git(CANDIDATE, 'branch', '--show-current'),
    }
    if candidate:
        assert candidate['branch'] == 'refactor/next', candidate
    with tempfile.TemporaryDirectory(prefix='.gate-', dir=HERE) as raw:
        workspace = Path(raw).resolve()
        seed = workspace / 'seed'
        seed.mkdir()
        fixture = invoke('seed', seed)
        seed_db = seed / 'seed.sqlite'
        backed_up = sha256(seed_db.read_bytes())
        def sample_arm(label: str, role: str) -> dict:
            private = workspace / label
            private.mkdir()
            dest = private / 'synthetic.sqlite'
            shutil.copyfile(seed_db, dest)
            assert sha256(dest.read_bytes()) == backed_up
            (private / 'fixture.json').write_bytes(json_bytes(fixture))
            return invoke(role, private)

        matrix = {label: sample_arm(label, 'oracle') for label in ('oracle-a', 'oracle-b')}
        compare(matrix['oracle-a'], matrix['oracle-b'], 'oracle A/A')
        observed = matrix['oracle-a']['observed']
        if not oracle_only:
            matrix['candidate'] = sample_arm('candidate', 'candidate')
            compare(observed, matrix['candidate']['observed'], 'oracle/candidate A/B')
            compare(matrix['oracle-a']['isolation'], matrix['candidate']['isolation'], 'worker isolation')

    check_oracle()
    print(json.dumps({
        'oracle_pin': PIN,
        'candidate': candidate,
        'python': sys.version.split()[0],
        'sqlite': sqlite3.sqlite_version,
        'oracle_a_a': 'equal',
        'oracle_candidate_a_b': 'not-run' if oracle_only else 'equal',
        'seed_private_copy_sha256': backed_up,
        'observed_sha256': sha256(json_bytes(observed)),
        'observation_counts': {'http': len(observed['http']), 'sqlite_tables': len(observed['after']['tables'])},
        'arms': {label: value['module_paths'] for label, value in matrix.items()},
        'isolation': matrix['oracle-a']['isolation'],
        'outcomes': observed['outcomes'],
    }, ensure_ascii=True, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle-only', action='store_true', help='run frozen oracle twice, no candidate import')
    parser.add_argument('--worker', nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        role, raw = args.worker
        assert role in {'seed', 'oracle', 'candidate'}
        print(json.dumps(worker(role, Path(raw).resolve()), ensure_ascii=True, allow_nan=False))
    else:
        run(args.oracle_only)


if __name__ == '__main__':
    main()
