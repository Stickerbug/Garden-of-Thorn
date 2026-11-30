"""Training ZIP warm-work baseline and optional import-cache differential."""
from __future__ import annotations

import argparse
import ast
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'packaging'))
import compare as pack

FLAG = 'GTN_SOLO_BUNDLE_CACHE_IMPORTS'
RESULT = 'GTN_IMPORT_CACHE_RESULT='


def measure(bundle, samples):
    parsed = []
    real_parse = ast.parse

    def parse(source, filename='<unknown>', *args, **kwargs):
        parsed.append(filename)
        return real_parse(source, filename, *args, **kwargs)

    def one():
        parsed.clear()
        before = time.perf_counter_ns()
        payload = bundle.runtime_bundle()
        elapsed = (time.perf_counter_ns() - before) / 1e6
        return elapsed, len(parsed), payload

    with patch.object(ast, 'parse', parse):
        cold_ms, cold_parses, original = one()
        warm = []
        for _ in range(samples):
            duration, count, payload = one()
            assert payload is original, 'warm call rebuilt payload'
            warm.append((duration, count))
    times = sorted(ms for ms, _ in warm)
    return dict(cold_first_ms=round(cold_ms, 4), cold_first_parses=cold_parses,
                warm_parse_counts=sorted({count for _, count in warm}), n=samples,
                p50_ms=round(median(times), 4), p95_ms=round(times[math.ceil(.95 * samples) - 1], 4),
                minimum_ms=round(times[0], 4), maximum_ms=round(times[-1], 4),
                warm_ms=[round(ms, 4) for ms, _ in warm])


def topology(tree, base, bundle, codes, *, namespace_layout=False):
    root = base / 'synthetic'
    root.mkdir()
    for relative in codes:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((tree / relative).read_bytes())
    bundle.ROOT = root
    entry, a, b, c = (root / name for name in (
        'solo_local_runner.py', 'branch_a.py', 'branch_b.py', 'late_leaf.py'))
    stamp = pack.STAMP_NS

    def write(path, data):
        path.write_bytes(data)
        os.utime(path, ns=(stamp, stamp))

    write(entry, '# 注释\r\nimport branch_a\r\nfrom late_leaf import x\r\n'.encode())
    write(a, b'import branch_b\r\n')
    write(b, b'import branch_a\n')
    bundle._CACHE.update(key=None, payload=None)
    steps = {}

    def capture(label, expected):
        expected = sorted(expected)
        payload, tag = bundle.runtime_bundle(['bad', 'bad'], ['never.gtnmod'])
        names = [item['name'] for item in pack.inventory(payload)]
        assert names == [*expected, 'solo_local_manifest.json'], (label, names)
        tag_oracle = pack.expected_tag(root, expected, ['bad'], ['never.gtnmod'], codes)
        assert tag == tag_oracle
        steps[label] = [tag, pack.sha(payload)]

    capture('initial_cycle', ['branch_a.py', 'branch_b.py', 'solo_local_runner.py'])
    capture('repeat', ['branch_a.py', 'branch_b.py', 'solo_local_runner.py'])
    assert steps['initial_cycle'] == steps['repeat']
    write(c, b'x = 42\n')
    capture('newly_present', ['branch_a.py', 'branch_b.py', 'late_leaf.py', 'solo_local_runner.py'])
    c.unlink()
    capture('now_absent', ['branch_a.py', 'branch_b.py', 'solo_local_runner.py'])
    assert steps['now_absent'] == steps['initial_cycle']
    prior = a.stat()
    write(a, b'import branch_z\r\n')
    changed = a.stat()
    assert (changed.st_mtime_ns, changed.st_size) == (prior.st_mtime_ns, prior.st_size)
    capture('same_size_same_time', ['branch_a.py', 'solo_local_runner.py'])
    write(a, b'import (error)\r\n')
    try:
        bundle.runtime_bundle()
    except SyntaxError as exc:
        assert exc.filename == 'branch_a.py' and exc.lineno == 1
        steps['syntax_error'] = [exc.filename, exc.lineno, exc.offset, exc.msg, exc.text]
    else:
        raise AssertionError('stale import cache swallowed a syntax error')
    write(a, b'\xff\r\n')
    try:
        bundle.runtime_bundle()
    except UnicodeDecodeError as exc:
        steps['invalid_utf8'] = [exc.encoding, exc.start, exc.reason]
    else:
        raise AssertionError('invalid UTF-8 was masked')
    write(a, b'import branch_b\r\n')
    capture('restored', ['branch_a.py', 'branch_b.py', 'solo_local_runner.py'])
    assert steps['restored'] == steps['initial_cycle']

    # Reuse the same payload and literal-import caches throughout. Deliberately
    # preserve size and mtime where only source bytes or graph edges should matter.
    flat = ['branch_a.py', 'branch_b.py', 'solo_local_runner.py']
    before = entry.read_bytes()
    module = 'gtn.rules' if namespace_layout else 'gtn_rules'
    prefix = module.replace('.', '/')
    pkg = root / prefix
    pkg.mkdir(parents=True)
    init, handler, leaf_a, leaf_b = (pkg / name for name in ('__init__.py', 'handler.py', 'leaf_a.py', 'leaf_b.py'))
    write(entry, before + f'from {module} import handler\r\n'.encode('ascii'))
    write(handler, b'from . import leaf_a\r\n')
    write(leaf_b, b'value = 9\n')
    parents = []
    if namespace_layout:
        parent = root / 'gtn/__init__.py'
        fallback = root / 'gtn.py'
        capture('namespace_missing_initializer', flat)
        write(fallback, b'pass\n')
        capture('namespace_flat_fallback', [*flat, 'gtn.py'])
        write(parent, b'')
        parents.append('gtn/__init__.py')
    without_rules = [*flat, *parents]
    capture('rules_missing_initializer', without_rules)
    write(init, b'')
    sources = [*without_rules, f'{prefix}/__init__.py', f'{prefix}/handler.py']
    capture('rules_initializer_added', sources)
    assert steps['rules_initializer_added'] != steps['rules_missing_initializer']
    write(leaf_a, b'value = 1\n')
    a_files = [*sources, f'{prefix}/leaf_a.py']
    capture('rules_leaf_added', a_files)
    stat = leaf_a.stat()
    write(leaf_a, b'value = 2\n')
    assert (leaf_a.stat().st_size, leaf_a.stat().st_mtime_ns) == (stat.st_size, stat.st_mtime_ns)
    capture('rules_same_size_mtime_bytes', a_files)
    assert all(a != b for a, b in zip(steps['rules_leaf_added'], steps['rules_same_size_mtime_bytes']))
    stat = handler.stat()
    write(handler, b'from . import leaf_b\r\n')
    assert (handler.stat().st_size, handler.stat().st_mtime_ns) == (stat.st_size, stat.st_mtime_ns)
    b_files = [*sources, f'{prefix}/leaf_b.py']
    capture('rules_same_size_mtime_import', b_files)
    assert all(a != b for a, b in zip(steps['rules_same_size_mtime_bytes'], steps['rules_same_size_mtime_import']))
    cached = bundle._CACHE['payload']
    write(leaf_a, b'invalid [unused syntax\n')
    capture('rules_unreachable_unchanged', b_files)
    assert bundle._CACHE['payload'] is cached
    assert steps['rules_unreachable_unchanged'] == steps['rules_same_size_mtime_import']
    write(leaf_b, b'import [\n')
    try:
        bundle.runtime_bundle()
    except SyntaxError as exc:
        assert exc.filename == f'{prefix}/leaf_b.py' and exc.lineno == 1
        steps['rules_syntax_error'] = [exc.filename, exc.lineno, exc.offset, exc.msg, exc.text]
    else:
        raise AssertionError('stale nested import metadata swallowed a syntax error')
    assert bundle._CACHE['payload'] is cached
    write(leaf_b, b'value = 9\n')
    capture('rules_leaf_restored', b_files)
    assert bundle._CACHE['payload'] is cached
    assert steps['rules_leaf_restored'] == steps['rules_same_size_mtime_import']
    leaf_b.unlink()
    capture('rules_leaf_removed', sources)
    assert steps['rules_leaf_removed'][0] != steps['rules_leaf_restored'][0]
    init.unlink()
    capture('rules_initializer_removed', without_rules)
    assert steps['rules_initializer_removed'] == steps['rules_missing_initializer']
    if namespace_layout:
        write(init, b'')
        parent.unlink()
        capture('namespace_initializer_removed', [*flat, 'gtn.py'])
        assert steps['namespace_initializer_removed'] == steps['namespace_flat_fallback']
        fallback.unlink()
        capture('namespace_fallback_removed', flat)
        assert steps['namespace_fallback_removed'] == steps['namespace_missing_initializer']
    write(entry, before)
    capture('rules_unreferenced_restored', flat)
    assert steps['rules_unreferenced_restored'] == steps['initial_cycle']
    return steps


def child(tree, base, mode, samples, *, namespace_layout=False):
    pack.isolated(base)
    if mode in ('imports', 'both'):
        os.environ[FLAG] = '1'
    if mode == 'both':
        os.environ[pack.FLAG] = '1'
    bundle, codes = pack.load_training_bundle(tree, namespace_layout=namespace_layout)
    clock = SimpleNamespace(time=lambda: pack.STAMP_NS / 1e9, localtime=time.localtime)
    with patch.object(pack.zipfile, 'time', clock):
        timing = measure(bundle, samples)
        payload, tag = bundle.runtime_bundle()
        official = dict(tag=tag, raw_sha256=pack.sha(payload), inventory=pack.inventory(payload))
        disabled = dict(cards=[], mods=[])
        client, alerts = pack.mount_route(tree, bundle, disabled)
        assert pack.download(client, alerts, bundle, disabled, codes) == (payload, tag)
        transitions = topology(tree, base, bundle, codes, namespace_layout=namespace_layout)
    print(RESULT + json.dumps(dict(mode=mode, timing=timing, official=official, transitions=transitions)))


def subprocess_arm(tree, temp, mode, n, *, namespace_layout=False):
    command = [sys.executable, '-X', 'utf8', '-B', str(Path(__file__).resolve()), '--child', str(tree), mode, str(n)]
    if namespace_layout:
        command.append('--namespace-layout')
    result = subprocess.run(command, cwd=temp, env=pack.env(), capture_output=True,
                            text=True, encoding='utf-8', timeout=150)
    if result.returncode:
        raise RuntimeError(f'{mode} failed ({result.returncode})\n{result.stdout}\n{result.stderr}')
    encoded, = [line.removeprefix(RESULT) for line in result.stdout.splitlines() if line.startswith(RESULT)]
    return json.loads(encoded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', action='store_true', help='measure the disabled path twice (A/A)')
    layout = parser.add_mutually_exclusive_group()
    layout.add_argument('--shared-counter', action='store_true', help='require the first reviewed training ZIP layout')
    layout.add_argument('--turn-start', action='store_true', help='require the second reviewed training ZIP layout')
    layout.add_argument('--structure-batch3', action='store_true', help='require the third reviewed training ZIP layout')
    layout.add_argument('--structure-batch4', action='store_true', help='require the fourth reviewed training ZIP layout')
    layout.add_argument('--namespace-layout', action='store_true', help='require the unified gtn package layout')
    parser.add_argument('--samples', type=int, default=12)
    args = parser.parse_args()
    if not 2 <= args.samples <= 40:
        parser.error('--samples must be from 2 to 40')
    tree = pack.CANDIDATE.resolve()
    source = tree.with_name('GTN-audit-source').resolve()
    assert source != tree and pack.git(source, 'rev-parse', 'HEAD') == pack.PIN
    assert not pack.git(source, 'status', '--porcelain', '--untracked-files=all')
    pack.assert_tracked_mods(tree)
    contract = pack.load_contract(shared_counter=args.shared_counter, turn_start=args.turn_start,
                                  structure_batch3=args.structure_batch3, structure_batch4=args.structure_batch4,
                                  namespace_layout=args.namespace_layout)
    pack.verify_official_inputs(tree, contract)
    expected_members = contract['cases']['official']['members']
    modes = ['off', 'off'] if args.baseline else ['off', 'imports', 'both', 'off']
    reports = []
    with tempfile.TemporaryDirectory(prefix='gtn-import-cache-') as temp:
        for idx, mode in enumerate(modes):
            base = Path(temp).resolve() / str(idx)
            base.mkdir()
            reports.append(subprocess_arm(tree, base, mode, args.samples, namespace_layout=args.namespace_layout))
    for report in reports:
        assert report['official'] == reports[0]['official'] and report['transitions'] == reports[0]['transitions']
        frozen_fields = lambda rows: [{k: v for k, v in member.items() if k != 'mode'} for member in rows]
        assert frozen_fields(report['official']['inventory']) == expected_members
        n = sum(item['name'].endswith('.py') for item in report['official']['inventory'])
        expected = (n * 2, [n]) if report['mode'] == 'off' else (n, [0])
        timing = report['timing']
        assert (timing['cold_first_parses'], timing['warm_parse_counts']) == expected, timing
        print(json.dumps(dict(mode=report['mode'], timing=timing, entries=len(expected_members),
                              topology=list(report['transitions']), tag=report['official']['tag'])), flush=True)
    if not args.baseline and args.samples >= 12:
        fast_off = min(reports[0]['timing']['p50_ms'], reports[-1]['timing']['p50_ms'])
        slow_on = max(report['timing']['p50_ms'] for report in reports[1:-1])
        assert slow_on <= fast_off * .65, ('warm latency threshold', fast_off, slow_on)
    assert not pack.git(source, 'status', '--porcelain', '--untracked-files=all')
    layout_name = next((name for name, selected in (
        ('shared-counter', args.shared_counter), ('turn-start', args.turn_start),
        ('structure-batch3', args.structure_batch3), ('structure-batch4', args.structure_batch4),
        ('namespace-layout', args.namespace_layout),
    ) if selected), 'legacy')
    print(f'PASS: ordered official entries, real ZIP route, content transitions, parse counts ({layout_name})')


if __name__ == '__main__':
    if len(sys.argv) in (5, 6) and sys.argv[1] == '--child' and sys.argv[5:] in ([], ['--namespace-layout']):
        child(Path(sys.argv[2]).resolve(), Path.cwd().resolve(), sys.argv[3], int(sys.argv[4]),
              namespace_layout=len(sys.argv) == 6)
    else:
        main()
