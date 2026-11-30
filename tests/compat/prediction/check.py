"""Compare normal Sand prediction and settlement in two read-only workers."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, redirect_stdout
import json
from pathlib import Path
import subprocess
import sys
import unittest


HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]

# Reuse the S0 rules gate's pin, isolated environment, and audit guard.
sys.path.insert(0, str(HERE.parent / 'rules'))
from compare import PIN, check_oracle, install_readonly_audit, safe_env
sys.path.pop(0)


def worker(tree: Path, mode: str) -> int:
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(tree), str(CANDIDATE / 'tests')]
    install_readonly_audit()
    with redirect_stdout(sys.stderr), ExitStack() as stack:
        import cards
        import game_engine
        from compat.prediction.scenario import load_shipped_rules, sand_prediction_trace

        for module in (cards, game_engine):
            if Path(module.__file__).resolve().parent != tree:
                raise RuntimeError(f'unexpected engine import: {module.__file__}')
        if mode == 'suite':
            if tree != CANDIDATE:  # The new suite initializes itself; the oracle does not.
                load_shipped_rules(stack)
            suite = unittest.defaultTestLoader.discover(str(tree / 'tests'),
                                                        pattern='test_damage_reduction_order.py')
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            return int(not result.wasSuccessful() or result.testsRun != 9)
        rules = load_shipped_rules(stack)
        trace = sand_prediction_trace(unittest.TestCase(), rules)
    print(json.dumps(trace, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return 0


def run_child(tree: Path, mode: str) -> subprocess.CompletedProcess:
    return subprocess.run((sys.executable, '-s', '-B', str(Path(__file__).resolve()), '--worker', str(tree), mode),
                          cwd=tree, env=safe_env(), encoding='utf-8', capture_output=True, timeout=60)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle', type=Path, default=CANDIDATE.parent / 'GTN-audit-source')
    parser.add_argument('--suite', choices=('oracle', 'candidate'),
                        help='run just the nine damage-order unit tests in the selected tree')
    args = parser.parse_args()
    oracle = args.oracle.resolve()
    if oracle == CANDIDATE:
        parser.error('oracle and candidate must be separate worktrees')
    check_oracle(oracle)
    if args.suite:
        executed = run_child(oracle if args.suite == 'oracle' else CANDIDATE, 'suite')
        print(executed.stderr, file=sys.stderr, end='')
        return executed.returncode

    traces = []
    for tree in (oracle, CANDIDATE):
        executed = run_child(tree, 'trace')
        if executed.returncode != 0:
            raise RuntimeError(f'{tree.name}: exit {executed.returncode}\n{executed.stderr}')
        traces.append(executed.stdout)
    if traces[0] != traces[1]:
        raise AssertionError(f'Sand trace differs from {PIN}\noracle: {traces[0]}candidate: {traces[1]}')
    oracle_trace = json.loads(traces[0])
    for case, trace in oracle_trace.items():
        parts = trace['prediction']['players']['1']['damage_parts']
        print(f'{case}: real hits={trace["actual_hits"]}, predicted parts={parts}, {trace["settlement"]}')
    print(f'matched {len(oracle_trace)} Sand cases against {PIN}')
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--worker':
        raise SystemExit(worker(Path(sys.argv[2]).resolve(), sys.argv[3]))
    raise SystemExit(main())
