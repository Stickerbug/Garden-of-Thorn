"""Four legal casual 2v2 seats on an explicitly opted-in isolated wire test.

Default/fixture mode never binds, connects or resolves a host. Run the loopback
arm only while holding the test suite's exclusive listener lease.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from types import ModuleType
from unittest.mock import patch

from fixture import SEATS, check_native_actions, make_start
from live import NAMES, ROLES, SEEDS, run_local

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'host'))
import match_wire as wire  # noqa: E402

FEATURE = wire.LOG_FEATURE
KEEP_ENV = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}


def offline_fixture(svc: ModuleType, log_enabled: bool) -> dict:
    assert not log_enabled
    sids = [f'offline-seat-{seat}' for seat in SEATS]
    checked = {}
    for index, seed in enumerate(SEEDS):
        start = make_start(svc, sids, NAMES, index, seed)
        assert (start.attacker, start.defender) == ROLES[index]
        checked[index] = {'seed': seed, **check_native_actions(svc, start)}
    return {'native_fixture': checked}


def check_pin(tree: Path) -> None:
    with patch.dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0'):
        wire.check_oracle(tree)


def run_arm(tree: Path, worker_mode: str, label: str, *, feature: bool = False) -> dict:
    env = {k: v for k, v in os.environ.items() if k.upper() in KEEP_ENV}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    if feature:
        env[FEATURE] = '1'
    since = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='gtn-team-wire-') as directory:
        proc = subprocess.run((sys.executable, '-B', str(Path(__file__).resolve()), '--worker', worker_mode, str(tree)),
                              cwd=directory, env=env, encoding='utf-8', capture_output=True, timeout=60, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f'{label}: exit {proc.returncode}\n{proc.stderr[-10000:]}')
    result = json.loads(proc.stdout)
    return {**result, 'arm': label, 'elapsed_s': round(time.monotonic() - since, 3)}


def summary(arm: dict) -> dict:
    assert arm['coalesce_ms'] == 60.0 and arm['adapter_calls'] == 0, arm['arm']
    assert arm['counts'] == {'guests': 4, 'rooms': 2, 'plays': 2, 'responses': 2,
                             'direct_refills': 8, 'packets': 66}, arm['arm']
    assert arm['legacy_log_calls'] == 32, arm['arm']
    return {key: value for key, value in arm.items() if key != 'contracts'}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument('--fixture-only', action='store_true', help='offline native draft/action checks on the pinned oracle (default)')
    opts.add_argument('--loopback', choices=('oracle-aa', 'candidate'),
                      help='requires an exclusive loopback lease; confirm A/A before candidate')
    opts.add_argument('--worker', nargs=2, help=argparse.SUPPRESS)
    parser.add_argument('--oracle-aa-sha', help='contract_sha256 from the completed frozen A/A result')
    args = parser.parse_args()
    candidate = wire.CANDIDATE.resolve()
    oracle = (candidate.parent / 'GTN-audit-source').resolve()
    assert oracle != candidate
    if args.loopback == 'candidate':
        if not re.fullmatch('[0-9a-f]{64}', args.oracle_aa_sha or ''):
            parser.error('candidate requires --oracle-aa-sha from a successful frozen A/A run')
    elif args.oracle_aa_sha is not None:
        parser.error('--oracle-aa-sha is only for the candidate matrix')
    if args.worker:
        mode, source = args.worker
        tree = Path(source).resolve()
        if tree not in (oracle, candidate) or (mode == 'fixture' and tree != oracle):
            parser.error('worker must use its fixed local worktree')
        if tree == oracle and os.environ.get(FEATURE) is not None:
            parser.error('oracle worker must not enable the candidate feature')
        if mode == 'fixture':
            network_attempts: list[tuple[str, str]] = []
            denied_ipv6_checks: list[str] = []

            def prohibit_network(event, args):
                if not event.startswith('socket.') or event == 'socket.__new__':
                    return
                frame = sys._getframe(1)
                if (event == 'socket.bind' and args[1] == ('::1', 0)
                        and frame.f_globals.get('__name__') == 'urllib3.util.connection'
                        and frame.f_code.co_name == '_has_ipv6'):
                    # requests' import checks whether an IPv6 bind is possible.
                    # This operation is DENIED too, just as with the host audit.
                    denied_ipv6_checks.append(event)
                else:
                    network_attempts.append((event, repr(args[1:])))
                raise PermissionError(f'offline fixture forbids {event}')

            sys.addaudithook(prohibit_network)

            def offline(svc, enabled):
                result = offline_fixture(svc, enabled)
                assert not network_attempts and len(denied_ipv6_checks) <= 1, (network_attempts, denied_ipv6_checks)
                return {**result, 'denied_ipv6_import_checks': len(denied_ipv6_checks), 'other_network_attempts': 0}

            wire.run_local = offline
        elif mode == 'loopback':
            wire.run_local = run_local
        else:
            parser.error('unknown worker mode')
        wire.worker(tree, Path.cwd())
        return
    check_pin(oracle)
    if args.loopback is None:
        result = run_arm(oracle, 'fixture', 'oracle-fixture')
    else:
        if args.loopback == 'oracle-aa':
            arms = [run_arm(oracle, 'loopback', name) for name in ('oracle', 'oracle-repeat')]
            assert not any(a['feature_active'] for a in arms)
        else:
            arms = [run_arm(candidate, 'loopback', f'candidate-{name}', feature=enabled)
                    for name, enabled in (('off', False), ('on', True))]
            assert [a['feature_active'] for a in arms] == [False, True]
        summaries = [summary(a) for a in arms]
        for key in ('contracts', 'counts', 'environment', 'coalesce_ms'):
            difference = wire.first_diff(arms[0][key], arms[1][key], key)
            assert difference is None, f'{arms[1]["arm"]}: {difference}'
        digest = wire.digest(arms[0]['contracts'])
        if args.loopback == 'candidate':
            assert digest == args.oracle_aa_sha, f'candidate contract {digest} != oracle A/A {args.oracle_aa_sha}'
        result = {'mode': args.loopback, 'contract_sha256': digest, 'arms': summaries}
    check_pin(oracle)
    print(wire.stable_json({'oracle_sha': wire.PIN, **result}), flush=True)


if __name__ == '__main__':
    main()
