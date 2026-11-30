"""Compare synthetic rule traces against the exact clean upstream worktree.

No feature flags, expected snapshots or fixtures in the two engines are changed.
Use the candidate-side adapter on both sides while the entrypoints are shared.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from scenarios import SCENARIOS, encoded, run_scenario


PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
GOLD = HERE / 'oracle-digests.json'
LIMIT_SECONDS = 85


def install_readonly_audit():
    fs_mutations = {
        'os.remove', 'os.rename', 'os.rmdir', 'os.mkdir', 'os.link',
        'os.symlink', 'os.chmod', 'os.chown', 'os.truncate', 'os.utime',
    }
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def guard(event, args):
        if event == 'open' and int(args[2] or 0) & write_flags:
            raise PermissionError('rule worker is read-only')
        if (event in fs_mutations or event.startswith(('subprocess.', 'sqlite3.', 'socket.'))
                or event in ('os.system', 'os.startfile', 'os.exec', 'os.spawn', 'os.posix_spawn')):
            raise PermissionError('rule worker denies: ' + event)

    sys.addaudithook(guard)


def worker(tree, scenario):
    sys.dont_write_bytecode = True
    os.chdir(tree)
    sys.path.insert(0, str(Path(tree).resolve()))
    install_readonly_audit()
    with redirect_stdout(sys.stderr):
        trace = run_scenario(scenario)
    print(encoded(trace), flush=True)


def safe_env():
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
               GTN_AI_HUMAN_CAPTURE_ENABLED='0', GTN_DISABLE_PUBLIC_CACHE_PREWARM='1')
    return env


def git(tree, *args):
    return subprocess.check_output(('git', '--no-optional-locks', '-C', str(tree), *args),
                                   encoding='utf-8', timeout=30).strip()


def check_oracle(tree):
    if git(tree, 'rev-parse', 'HEAD') != PIN:
        raise RuntimeError('oracle HEAD must be ' + PIN)
    if git(tree, 'status', '--porcelain', '--untracked-files=all'):
        raise RuntimeError('oracle worktree is not clean')


def child(tree, name):
    try:
        executed = subprocess.run((sys.executable, str(Path(__file__).resolve()), '--worker', str(tree), name),
                                  cwd=tree, env=safe_env(), encoding='utf-8', capture_output=True,
                                  timeout=LIMIT_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'{tree.name}/{name}: exceeded {LIMIT_SECONDS}s') from exc
    if executed.returncode:
        raise RuntimeError(f'{tree.name}/{name}: exit {executed.returncode}\n{executed.stderr[-9000:]}')
    try:
        return json.loads(executed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f'{tree.name}/{name}: invalid trace\n{executed.stderr[-2000:]}') from exc


def digest(value):
    return hashlib.sha256(encoded(value).encode('utf-8')).hexdigest()


def first_difference(expected, actual, loc='$'):
    if type(expected) is not type(actual):
        return loc, expected, actual
    if isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            if key not in expected or key not in actual:
                return f'{loc}.{key}', expected.get(key, '<missing>'), actual.get(key, '<missing>')
            diff = first_difference(expected[key], actual[key], f'{loc}.{key}')
            if diff is not None:
                return diff
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            return f'{loc}.length', len(expected), len(actual)
        for index, (a, b) in enumerate(zip(expected, actual)):
            diff = first_difference(a, b, f'{loc}[{index}]')
            if diff is not None:
                return diff
    elif encoded(expected) != encoded(actual):
        return loc, expected, actual
    return None


def summary(trace):
    return {
        'steps': len(trace['steps']),
        'rng_calls': sum(len(frame['tape']['rng']) for frame in trace['steps']),
        'clock_reads': sum(len(frame['tape']['clock']) for frame in trace['steps']),
        'events': sum(len(frame['tape']['events']) for frame in trace['steps']),
        'sha256': digest(trace),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle', type=Path, default=CANDIDATE.parent / 'GTN-audit-source')
    parser.add_argument('--candidate', type=Path, default=CANDIDATE)
    parser.add_argument('--only', action='append', choices=SCENARIOS)
    parser.add_argument('--show-verified-digests', action='store_true',
                        help='emit checked manifests (does not write or bless files)')
    options = parser.parse_args()
    oracle, candidate = options.oracle.resolve(), options.candidate.resolve()
    if oracle == candidate:
        parser.error('oracle and candidate must be separate worktrees')
    check_oracle(oracle)
    candidates = options.only or SCENARIOS
    known = json.loads(GOLD.read_text(encoding='utf-8')) if GOLD.is_file() else None
    if known and known['oracle'] != PIN:
        raise RuntimeError('committed digest manifest pin differs from oracle pin')
    if not known and not options.show_verified_digests:
        raise RuntimeError('committed digest manifest missing')
    result = {}
    for scenario in candidates:
        expected = child(oracle, scenario)
        stats = summary(expected)
        if known and stats != known['scenarios'].get(scenario):
            raise RuntimeError(f'{scenario}: frozen trace changed, inspect environment and adapter')
        result[scenario] = stats
        if scenario == 'training_dispatch':
            # Retain the removed Worker contract without exercising it on the candidate.
            print(f'{scenario} (pinned oracle only): {stats}', file=sys.stderr, flush=True)
            continue
        actual = child(candidate, scenario)
        if stats['sha256'] != digest(actual):
            diff = first_difference(expected, actual)
            if diff:
                path, old, new = diff
                raise RuntimeError(f'{scenario} differs at {path}\noracle: {encoded(old)[:420]}\n'
                                   f'candidate: {encoded(new)[:420]}')
            raise RuntimeError(scenario + ': digest mismatch')
        print(f'{scenario}: {stats}', file=sys.stderr, flush=True)
    if options.show_verified_digests:
        print(json.dumps({'oracle': PIN, 'scenarios': result}, ensure_ascii=False, indent=2))
    else:
        live = len(result) - int('training_dispatch' in result)
        print(f'matched {live} live scenarios against {PIN}')
        if 'training_dispatch' in result:
            print('verified retired training_dispatch on the pinned oracle')


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--worker':
        worker(sys.argv[2], sys.argv[3])
    else:
        main()
