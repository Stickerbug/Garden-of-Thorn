"""Frozen oracle vs candidate, using the real Flask route and ZIP (no app import)."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from importlib import import_module
from importlib.metadata import version
from io import BytesIO
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch
import zipfile
import zlib

from package_contract import (RULES_DELTA, STRUCTURE_BATCH3_DELTA, STRUCTURE_BATCH4_DELTA, TURN_START_DELTA,
                              NAMESPACE_RETIRED_ROOT_SOURCES, NAMESPACE_REWRITTEN_SOURCES,
                              NAMESPACE_SOURCES, load_contract, verify_official_inputs)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
try:
    from training_bundle_layout import load_training_bundle
finally:
    sys.path.pop(0)

PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
FLAG = 'GTN_SOLO_BUNDLE_REUSE_INPUTS'
IMPORT_FLAG = 'GTN_SOLO_BUNDLE_CACHE_IMPORTS'
CANDIDATE = HERE.parents[2]
ROUTE = '/api/solo-local-runtime'
DISABLED_CARDS = ['fixture_base:blocked', '文字夹具:不存在', 'fixture_base:blocked']
DISABLED_MODS = ['A Package.gtnmod', '找不到.json', 'A Package.gtnmod']
STAMP_NS = 1_700_000_000_000_000_000
RESULT = 'GTN_PACKAGING_RESULT='
# Frozen legal counter transcript (only random local match_key replaced).
# CPython consumes Python JSON directly; the real JS Worker round-trips Number.
COUNTER_RECEIPT_SHA256 = {
    'cpython': 'b8813cae2c3bfda823cef99cf0704ac42ded1af478d142747786b5443ffe928b',
    'pyodide': '8c045fe56268e426aa9b17c3747c2f62fbdae350c6ffd0fc41c97824f56ea3e5',
}


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(tree, *args):
    return subprocess.check_output(['git', '--no-optional-locks', '-C', str(tree), *args],
                                   encoding='utf-8', timeout=30).strip()


def assert_tracked_mods(tree):
    expected = {p for p in git(tree, 'ls-files', '-z', '--', 'mods').split('\0')
                if Path(p).parent == Path('mods') and Path(p).suffix.lower() in ('.json', '.gtnmod')}
    actual = {p.relative_to(tree).as_posix() for p in (tree / 'mods').iterdir()
              if p.suffix.lower() in ('.json', '.gtnmod')}
    assert actual == expected and actual, (tree, actual - expected, expected - actual)
    assert not git(tree, 'status', '--porcelain', '--untracked-files=all', '--', 'mods'), tree


def env():
    keep = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    value = {k: v for k, v in os.environ.items() if k.upper() in keep}
    value.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1')
    return value


def isolated(base):
    flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def in_scratch(path):
        return isinstance(path, (str, bytes, os.PathLike)) and Path(os.fsdecode(path)).resolve().is_relative_to(base)

    def audit(event, args):
        if event.startswith(('socket.', 'sqlite3.', 'subprocess.')) or event in (
                'os.system', 'os.exec', 'os.posix_spawn', 'os.startfile'):
            raise PermissionError('packaging test is offline, without DB or external commands: ' + event)
        if event == 'open' and int(args[2] or 0) & flags and not in_scratch(args[0]):
            raise PermissionError('packaging test writes only to its scratch directory')
        if event in ('os.mkdir', 'os.rmdir', 'os.remove', 'os.chmod', 'os.utime', 'os.truncate') and not in_scratch(args[0]):
            raise PermissionError('packaging test writes only to its scratch directory')
        if event in ('os.rename', 'os.link', 'os.symlink') and not all(in_scratch(p) for p in args[:2]):
            raise PermissionError('packaging test writes only to its scratch directory')

    sys.addaudithook(audit)


def _runtime_http_source(tree: Path) -> Path:
    path = tree / 'gtn' / 'transport' / 'solo_local_http.py'
    if not path.exists() and not path.is_symlink():
        path = tree / 'app.py'
    assert path.is_file() and path.resolve() == path, ('non-local runtime HTTP source', path)
    return path


def _runtime_route_node(source: Path) -> ast.FunctionDef:
    nodes = ast.parse(source.read_text(encoding='utf-8'), filename=str(source)).body
    if source.name == 'solo_local_http.py':
        installer, = (node for node in nodes if isinstance(node, ast.FunctionDef)
                      and node.name == 'install_solo_local_api')
        nodes = installer.body
    node, = (node for node in nodes if isinstance(node, ast.FunctionDef) and node.name == 'api_solo_local_runtime')
    return node


def route_fingerprint(tree: Path) -> str:
    # The candidate's three injected route bindings replace old host globals.
    # Normalize only those references; the body and decorator must still match.
    class _LegacyBindings(ast.NodeTransformer):
        def visit_Attribute(self, node):
            if (isinstance(node.value, ast.Name) and node.value.id == 'ports'
                    and node.attr in ('runtime_disabled_content', 'admin_event')):
                return ast.Name(id=node.attr, ctx=node.ctx)
            return self.generic_visit(node)

        def visit_Call(self, node):
            func = node.func
            if (isinstance(func, ast.Attribute) and func.attr == 'solo_local_bundle'
                    and isinstance(func.value, ast.Name) and func.value.id == 'ports'
                    and not node.args and not node.keywords):
                return ast.Name(id=func.attr, ctx=ast.Load())
            return self.generic_visit(node)

    source = _runtime_http_source(tree)
    node = _runtime_route_node(source)
    if source.name == 'solo_local_http.py':
        node = _LegacyBindings().visit(node)
    return sha(ast.dump(node).encode())


def mount_route(tree, bundle, disabled):
    # Mount the exact handler; no host import, database or stub route body.
    from flask import Flask, jsonify, send_file
    app = Flask(__name__, static_folder=None)
    app.testing = True
    alerts = []

    def settings(mode):
        assert mode == 'solo'
        return disabled

    def record(*args):
        alerts.append(args)

    source = _runtime_http_source(tree)
    if source.name == 'solo_local_http.py':
        module = import_module('gtn.transport.solo_local_http')
        assert Path(module.__file__).resolve() == source, module.__file__

        def unexpected(*args, **kwargs):
            raise AssertionError('non-runtime host port entered the isolated ZIP probe')

        bindings = dict.fromkeys(module.SoloLocalHttpPorts.__dataclass_fields__, unexpected)
        bindings.update(admin_event=record, runtime_disabled_content=settings,
                        solo_local_bundle=lambda: bundle)
        module.install_solo_local_api(app, ports=module.SoloLocalHttpPorts(**bindings))
    else:
        node = _runtime_route_node(source)
        namespace = dict(app=app, jsonify=jsonify, send_file=send_file, io=SimpleNamespace(BytesIO=BytesIO),
                         solo_local_bundle=bundle, runtime_disabled_content=settings, admin_event=record)
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), namespace)
    return app.test_client(), alerts


def package(mod_id, cards, requires=()):
    return {'format_version': 2, 'manifest': {
        'id': mod_id, 'name': mod_id, 'version': '1.0.0', 'api_version': '2.0',
        'capabilities': ['cards'], 'dependencies': [{'id': dep, 'version': '>=1.0.0'} for dep in requires],
    }, 'registries': {'cards': [{'id': f'{mod_id}:{name}', 'type': 'bloom', 'name_cn': name,
                                'cost_e': 0, 'count': 3, 'events': {}} for name in cards]}}


def synthetic_tree(tree, base, dependencies, code_files):
    root = base / 'synthetic'
    mods = root / 'mods'
    mods.mkdir(parents=True)
    for name in [*dependencies, *code_files]:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tree / name, target)
        os.utime(target, ns=(STAMP_NS, STAMP_NS))
    (mods / 'Z Base.json').write_bytes(json_bytes(package('fixture_base', ['allowed', 'blocked'])))
    with zipfile.ZipFile(mods / 'A Package.gtnmod', 'w') as archive:
        archive.writestr(zipfile.ZipInfo('mod.json', (2023, 11, 14, 22, 0, 0)),
                         json_bytes(package('fixture_package', ['hidden'], ['fixture_base'])))
    (mods / 'Ignored.txt').write_text('not packaged', encoding='utf-8')
    (mods / 'Upper.JSON').write_bytes(json_bytes(package('fixture_upper', ['ignored_by_loader'])))
    for path in mods.iterdir():
        os.utime(path, ns=(STAMP_NS, STAMP_NS))
    return root


def inventory(payload):
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        assert archive.testzip() is None
        return [{'name': info.filename, 'bytes': info.file_size, 'compression': info.compress_type,
                 'mode': info.external_attr, 'sha256': sha(archive.read(info))} for info in archive.infolist()]


def expected_tag(root, dependencies, cards, mods, code_files):
    """Legacy recipe, with the selected layout's packer inputs explicit."""
    value = hashlib.sha256()
    for name in [*dependencies, *code_files]:
        value.update(name.encode('utf-8'))
        value.update((root / name).read_bytes())
    for path in sorted((root / 'mods').glob('*')):
        if path.suffix.lower() in ('.json', '.gtnmod'):
            stat = path.stat()
            value.update(f'{path.name}:{stat.st_mtime_ns}:{stat.st_size}'.encode('utf-8'))
    for group in (cards, mods):
        value.update(repr(sorted(set(group))).encode('utf-8'))
    return value.hexdigest()


def download(client, alerts, bundle, disabled, code_files, headers=None):
    def request(method='GET', headers=None):
        return client.open(ROUTE, method=method, headers=headers, base_url='http://127.0.0.1')

    response = request(headers=headers)
    assert response.status_code == 200 and not alerts, (response.status_code, alerts)
    assert response.mimetype == 'application/zip'
    assert response.headers['Content-Disposition'] == 'inline; filename=solo-local-runtime.zip'
    assert response.headers['Cache-Control'] == 'private, max-age=300'
    tag, weak = response.get_etag()
    assert not weak and re.fullmatch('[0-9a-f]{64}', tag)
    # If-None-Match goes through send_file *before* the route sets its own ETag.
    matching = request(headers={'If-None-Match': response.headers['ETag']})
    assert matching.status_code == 200 and matching.data == response.data and matching.get_etag() == (tag, False)
    different = request(headers={'If-None-Match': '"unrelated-version"'})
    assert different.status_code == 200 and different.data == response.data
    head = request('HEAD')
    assert head.status_code == 200 and head.data == b'' and head.get_etag() == (tag, False)
    assert int(head.headers['Content-Length']) == len(response.data)
    partial = request(headers={'Range': 'bytes=0-15'})
    assert partial.status_code == 206 and partial.data == response.data[:16]
    assert partial.headers['Content-Range'] == f'bytes 0-15/{len(response.data)}'
    assert partial.get_etag() == (tag, False)
    assert tag == expected_tag(bundle.ROOT, bundle._python_dependencies(), disabled['cards'],
                               disabled['mods'], code_files)
    assert bundle._cache_key(disabled['cards'], disabled['mods']) == tag
    return response.data, tag


def measure(bundle, samples):
    parsed = Counter()
    globs = Counter()
    parse, glob = ast.parse, Path.glob
    concrete_path = type(bundle.ROOT)

    def parse_probe(source, filename='<unknown>', *args, **kwargs):
        parsed[filename] += 1
        return parse(source, filename, *args, **kwargs)

    def glob_probe(root, pattern, *args, **kwargs):
        if root == bundle.ROOT and pattern == '*.py':
            globs['python_glob'] += 1
        if root == bundle.ROOT / 'mods' and pattern == '*':
            globs['mod_glob'] += 1
        return glob(root, pattern, *args, **kwargs)

    result = {}
    with patch.object(ast, 'parse', parse_probe), patch.object(concrete_path, 'glob', glob_probe):
        for case in ('cold', 'warm'):
            durations = []
            steps = []
            for _ in range(samples):
                if case == 'cold':
                    bundle._CACHE.update(key=None, payload=None)
                parsed.clear()
                globs.clear()
                start = time.perf_counter_ns()
                bundle.runtime_bundle()
                durations.append((time.perf_counter_ns() - start) / 1_000_000)
                steps.append((sum(parsed.values()), globs['python_glob'], globs['mod_glob']))
            values = sorted(durations)
            assert len(set(steps)) == 1, steps
            result[case] = dict(n=len(values), ast=steps[0][0], python_glob=steps[0][1], mod_glob=steps[0][2],
                                p50_ms=round(statistics.median(values), 3),
                                p95_ms=round(values[math.ceil(.95 * len(values)) - 1], 3),
                                p99_ms=round(values[math.ceil(.99 * len(values)) - 1], 3))
    return result


def child(tree, base, samples, mode, *, namespace_layout=False):
    isolated(base)
    bundle, codes = load_training_bundle(tree, namespace_layout=namespace_layout)
    assert mode in ('off', 'reuse', 'both') and FLAG not in os.environ and IMPORT_FLAG not in os.environ
    if mode != 'off':
        os.environ[FLAG] = '1'
    dependencies = bundle._python_dependencies()
    assert type(dependencies) is list and dependencies == sorted(set(dependencies))
    assert 'solo_local_runner.py' in dependencies and 'app.py' not in dependencies
    if mode == 'both':
        os.environ[IMPORT_FLAG] = '1'
        assert samples == 1  # first-use cold, not repeated misses using a prewarmed memo
        assert bundle._CACHE_IMPORTS_FLAG == IMPORT_FLAG and not bundle._IMPORT_CACHE._entries
    timing = measure(bundle, samples)
    disabled = dict(cards=[], mods=[])
    client, alerts = mount_route(tree, bundle, disabled)
    report = {'timings': timing, 'dependencies': dependencies, 'cases': {}, 'probe': {},
              'implementation': sha((tree / codes[0]).read_bytes()),
              'environment': dict(python=platform.python_version(), flask=version('Flask'),
                                  werkzeug=version('Werkzeug'), zlib=zlib.ZLIB_RUNTIME_VERSION,
                                  platform=platform.platform(), processor=platform.processor())}
    if mode == 'both':
        memo = bundle._IMPORT_CACHE._entries
        assert sorted(name for name, _ in memo) == dependencies
        report['import_memo'] = dict(before=0, after=len(memo))
    # Freeze only the wall-time clock ZIP uses for the generated manifest in
    # the byte-for-byte probe. from_file still uses each actual file's mtime.
    fixed_clock = SimpleNamespace(time=lambda: STAMP_NS / 1e9, localtime=time.localtime)
    with patch.object(zipfile, 'time', fixed_clock):
        for name in ('official', 'synthetic'):
            bundle._CACHE.update(key=None, payload=None)
            if name == 'synthetic':
                bundle.ROOT = synthetic_tree(tree, base, dependencies, codes)
                disabled.update(cards=DISABLED_CARDS, mods=DISABLED_MODS)
            payload, tag = download(client, alerts, bundle, disabled, codes)
            members = inventory(payload)
            names = [member['name'] for member in members]
            assert names[:len(dependencies)] == dependencies
            assert names[len(dependencies)] == 'solo_local_manifest.json'
            content_sources = set() if not namespace_layout else {
                'gtn/content/__init__.py', 'gtn/content/card_i18n.py', 'gtn/content/mod_i18n.py',
                'gtn/content/text_moderation.py',
            }
            assert {source for source in names if source.startswith('gtn/content/')} == content_sources
            assert not any(source.startswith('gtn_content/') or source in ('solo_local_bundle.py', 'app.py')
                           for source in names)
            with zipfile.ZipFile(BytesIO(payload)) as archive:
                manifest = dict(format=1, disabled_card_ids=sorted(set(disabled['cards'])),
                                disabled_mod_files=sorted(set(disabled['mods'])))
                assert archive.read('solo_local_manifest.json') == json_bytes(manifest)
            (base / f'{name}.zip').write_bytes(payload)
            report['cases'][name] = {'members': members, 'bytes': len(payload), 'raw_sha256': sha(payload),
                                     'tag': tag, 'manifest': manifest}
            if name == 'synthetic':
                assert set(names[len(dependencies) + 1:]) == {'mods/A Package.gtnmod', 'mods/Upper.JSON', 'mods/Z Base.json'}
                assert bundle.runtime_bundle(list(reversed(DISABLED_CARDS)), set(DISABLED_MODS)) == (payload, tag)
                _, without_disabled = bundle.runtime_bundle()
                assert without_disabled != tag
                for name in codes[1:]:
                    code = bundle.ROOT / name
                    before = code.read_bytes()
                    code.write_bytes(before + b'\n# synthetic packer version change\n')
                    same_zip, new_version = bundle.runtime_bundle(DISABLED_CARDS, DISABLED_MODS)
                    assert same_zip == payload and new_version != tag
                    code.write_bytes(before)
                    assert bundle.runtime_bundle(DISABLED_CARDS, DISABLED_MODS) == (payload, tag)
                suffix = bundle.ROOT / 'mods' / 'Z Base.json'
                os.utime(suffix, ns=(STAMP_NS, STAMP_NS + 1_000_000_000))
                _, touched_mod = bundle.runtime_bundle(DISABLED_CARDS, DISABLED_MODS)
                assert touched_mod != tag
                os.utime(suffix, ns=(STAMP_NS, STAMP_NS))
                assert bundle.runtime_bundle(DISABLED_CARDS, DISABLED_MODS) == (payload, tag)
                runner = bundle.ROOT / 'solo_local_runner.py'
                runner.write_bytes(runner.read_bytes() + b'\nimport temporary_dependency\n')
                (bundle.ROOT / 'temporary_dependency.py').write_bytes(b'data = 1\n')
                changed = bundle._python_dependencies()
                assert changed == sorted([*dependencies, 'temporary_dependency.py'])
                changed_payload, changed_tag = bundle.runtime_bundle(DISABLED_CARDS, DISABLED_MODS)
                assert changed_tag != tag and 'temporary_dependency.py' in [i['name'] for i in inventory(changed_payload)]
                (bundle.ROOT / 'temporary_dependency.py').unlink()
                assert bundle._python_dependencies() == dependencies
                removed_payload, removed_tag = bundle.runtime_bundle(DISABLED_CARDS, DISABLED_MODS)
                assert removed_tag != changed_tag and 'temporary_dependency.py' not in [i['name'] for i in inventory(removed_payload)]
    print(RESULT + json.dumps(report, ensure_ascii=False))


def run(args, *, cwd, timeout=180):
    result = subprocess.run(args, cwd=cwd, env=env(), capture_output=True, text=True, encoding='utf-8', timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'{args[-1]}: exit {result.returncode}\n{result.stderr[-6000:]}\n{result.stdout[-3000:]}')
    # Runtime modules can emit normal initialization notices before the data.
    records = [line[len(RESULT):] for line in result.stdout.splitlines() if line.startswith(RESULT)]
    if len(records) != 1:
        raise RuntimeError(f'{args[-1]}: expected one result, got {len(records)}\n'
                           f'{result.stderr[-4000:]}\n{result.stdout[-4000:]}')
    return json.loads(records[0])


def expected_worker_control(report, case, probe):
    """Verify exact Worker receipts; only the independently verified length may vary by layout."""
    worker = probe['worker_control']
    assert set(worker) == {'boot', 'initialize', 'warm_boot', 'notices', 'action_replies'}
    size, notices = report['cases'][case]['bytes'], worker['notices']
    expected = [{'type': 'status', 'stage': stage} for stage in (
        'python', 'bundle', 'bundle_response', 'bundle_buffer', 'bundle_unpack', 'bundle_import',
    )] + [{'type': 'ready'}]
    expected[3]['bytes'] = size
    assert notices == expected and type(notices[3]['bytes']) is int, ('actual Worker control events', case)
    assert worker['boot'] == {'id': 1, 'type': 'boot_result', 'result': {'success': True}}
    assert worker['warm_boot'] == {**worker['boot'], 'id': 10}
    assert worker['initialize'] == {'id': 2, 'type': 'initialize_result', 'result': probe['init']}
    actions = ['solo_start'] if case == 'synthetic' else [
        'solo_start', 'solo_play_card', 'solo_response', 'solo_end_turn', 'solo_end_turn',
        'solo_play_card', 'solo_response',
    ]
    assert [row['eventName'] for row in worker['action_replies']] == actions
    assert all(row['id'] == idx and row['type'] == 'action_result'
               for idx, row in enumerate(worker['action_replies'], start=3))
    expected[3]['bytes'] = '<verified-zip-size>'
    return {**worker, 'notices': expected}


def compare(left, right, label, *, expect_same_tag=False):
    assert left['environment'] == right['environment'], label
    assert left['dependencies'] == right['dependencies'], label
    for name, expected in left['cases'].items():
        actual = right['cases'][name]
        for key in ('members', 'manifest'):
            assert expected[key] == actual[key], (label, name, key)
        if name == 'synthetic':  # same mtimes, ZIP writer version and manifest clock
            assert expected['raw_sha256'] == actual['raw_sha256'], (label, name, 'wire ZIP bytes')
        if expect_same_tag and name == 'synthetic':
            assert expected['tag'] == actual['tag'], (label, name, 'etag')
    for case, probes in left['probe'].items():
        for engine, probe in probes.items():
            if 'worker_control' in probe:
                expected_worker_control(left, case, probe)
                expected_worker_control(right, case, right['probe'][case][engine])
    assert left['probe'] == right['probe'], (label, 'extracted runtime')


def verify_inventory(report, frozen):
    assert frozen['oracle_sha'] == PIN and frozen['dependencies'] == report['dependencies'], 'unexpected Python closure'
    assert frozen['cases'].keys() == report['cases'].keys()
    for label, case in report['cases'].items():
        reference = frozen['cases'][label]
        members = [{k: v for k, v in row.items() if k != 'mode'} for row in case['members']]
        assert members == reference['members'] and case['manifest'] == reference['manifest'], label


def verify_frozen(report, frozen):
    verify_inventory(report, frozen)
    for label, reference in frozen['cases'].items():
        for engine, probe in report['probe'][label].items():
            registration = {k: v for k, v in probe.items()
                            if k not in ('python', 'runtime_modules', 'counter', 'counter_abi',
                                         'turn_start', 'turn_start_abi', 'attack', 'attack_abi',
                                         'catalog_abi', 'worker_control', 'synthetic_start', 'text_moderation')}
            assert registration == reference['registration'], (label, engine, 'frozen registration')


def compare_shared_counter(oracle, candidate, *, turn_start=False, structure_batch3=False, structure_batch4=False,
                           namespace_layout=False):
    """Compare approved inventories only; every field except verified helper evidence stays equal."""
    assert oracle['environment'] == candidate['environment']
    batch3_receipts = structure_batch3 or structure_batch4 or namespace_layout
    turn_start = turn_start or batch3_receipts
    if namespace_layout:
        assert tuple(candidate['dependencies']) == NAMESPACE_SOURCES
        additions = set(NAMESPACE_SOURCES) - set(oracle['dependencies'])
        removals = NAMESPACE_RETIRED_ROOT_SOURCES
        assert set(oracle['dependencies']) - set(NAMESPACE_SOURCES) == removals
        delta = additions | removals | NAMESPACE_REWRITTEN_SOURCES
        rules_package, rules_path = 'gtn.rules', 'gtn/rules'
    else:
        delta = set(RULES_DELTA).union(TURN_START_DELTA if turn_start else (),
                                      STRUCTURE_BATCH3_DELTA if batch3_receipts else (),
                                      STRUCTURE_BATCH4_DELTA if structure_batch4 else ())
        assert candidate['dependencies'] == sorted(set(oracle['dependencies']) | delta)
        additions = delta - set(oracle['dependencies'])
        removals = set()
        rules_package, rules_path = 'gtn_rules', 'gtn_rules'
    abi_fields = {'counter_abi', 'turn_start_abi'} if turn_start else {'counter_abi'}
    turn_abi = dict(module=f'{rules_package}.turn_start', path=f'{rules_path}/turn_start.py', calls=1,
                    signature="(engine: '_TurnStartEngine', player_id: 'int', player: '_Participant') -> 'None'")
    attack_abi = dict(module=f'{rules_package}.attack_hit_scaling', path=f'{rules_path}/attack_hit_scaling.py', calls=1,
                      signature="(engine: '_AttackHitScalingEngine', dmg: 'int', attacker_id: 'int') -> 'int'")
    catalog_abi = dict(module=f'{rules_package}.atomic_catalog', path=f'{rules_path}/atomic_catalog.py', atoms=46)
    for label, case in oracle['cases'].items():
        after = candidate['cases'][label]
        assert case['manifest'] == after['manifest']
        assert [row for row in case['members'] if row['name'] not in delta] == [
            row for row in after['members'] if row['name'] not in delta], (label, 'unrelated ZIP members')
        assert len(after['members']) == len(case['members']) + len(additions) - len(removals), label
        assert after['raw_sha256'] != case['raw_sha256']
        before_probe, after_probe = oracle['probe'][label], candidate['probe'][label]
        assert set(before_probe) == set(after_probe) == {'cpython', 'pyodide'}
        for engine, left in before_probe.items():
            right = after_probe[engine]
            if label == 'official':
                assert left['counter']['sha256'] == COUNTER_RECEIPT_SHA256[engine], (engine, 'frozen counter receipt')
                assert left['counter_abi'] is None
                assert right['counter_abi']['calls'] == 1
                assert right['counter_abi']['module'] == f'{rules_package}.counter_resolution'
                assert right['counter_abi']['path'] == f'{rules_path}/counter_resolution.py'
                if turn_start:
                    assert left['turn_start_abi'] == [None, None]
                    assert right['turn_start_abi'] == [turn_abi, turn_abi], (engine, 'two extracted turn-start calls')
            else:
                assert not abi_fields.intersection(left) and not abi_fields.intersection(right), label
            verified_fields = set(abi_fields)
            if batch3_receipts:
                assert left['catalog_abi'] is None and right['catalog_abi'] == catalog_abi
                verified_fields.add('catalog_abi')
                if label == 'official':
                    assert left['attack_abi'] is None and right['attack_abi'] == attack_abi
                    verified_fields.add('attack_abi')
                else:
                    assert 'attack_abi' not in left and 'attack_abi' not in right
                if engine == 'pyodide':
                    assert expected_worker_control(oracle, label, left) == expected_worker_control(candidate, label, right)
                    verified_fields.add('worker_control')
                else:
                    assert 'worker_control' not in left and 'worker_control' not in right
            if namespace_layout:
                # registration() reports only direct ZIP-root imports. The
                # Worker samples after the first solo_start, unlike CPython.
                moved_roots = {'card_i18n', 'damage_types', 'mod_i18n',
                               'official_statuses', 'reality_events', 'runtime_budget', 'runtime_errors'}
                if engine == 'pyodide':
                    moved_roots |= {'formal_logic', 'formal_logic_runtime'}
                assert moved_roots.issubset(left['runtime_modules']), (label, engine, 'oracle root imports')
                assert right['runtime_modules'] == [
                    name for name in left['runtime_modules'] if name not in moved_roots
                ], (label, engine, 'unreviewed ZIP root import change')
                verified_fields.add('runtime_modules')
            expected = {k: v for k, v in left.items() if k not in verified_fields}
            observed = {k: v for k, v in right.items() if k not in verified_fields}
            assert expected == observed, (label, engine, 'extracted ABI/behavior',
                                          sorted(k for k in expected.keys() | observed.keys()
                                                 if k not in expected or k not in observed or expected[k] != observed[k]))
        if label == 'official':
            # Everything, including numeric fields, has equal JSON values. Keep the
            # separately pinned byte receipts: JS renders float 1.0 as Number 1.
            assert after_probe['cpython']['counter']['transcript'] == after_probe['pyodide']['counter']['transcript']
            assert after_probe['cpython']['counter_abi'] == after_probe['pyodide']['counter_abi']
            if turn_start:
                assert after_probe['cpython']['turn_start']['transcript'] == after_probe['pyodide']['turn_start']['transcript']
            if batch3_receipts:
                assert after_probe['cpython']['attack']['transcript'] == after_probe['pyodide']['attack']['transcript']
        elif batch3_receipts:
            assert after_probe['cpython']['synthetic_start']['transcript'] == after_probe['pyodide']['synthetic_start']['transcript']


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--samples', type=int, default=20)
    cli.add_argument('--oracle', type=Path, default=CANDIDATE.parent / 'GTN-audit-source')
    cli.add_argument('--candidate', type=Path, default=CANDIDATE)
    cli.add_argument('--node', type=Path, help='optional existing Node executable for vendored Pyodide')
    cli.add_argument('--baseline', action='store_true', help='require old implementation in both trees')
    layout = cli.add_mutually_exclusive_group()
    layout.add_argument('--shared-counter', action='store_true', help='require the first reviewed candidate ZIP layout')
    layout.add_argument('--turn-start', action='store_true', help='require the second reviewed candidate ZIP layout')
    layout.add_argument('--structure-batch3', action='store_true', help='require the third reviewed candidate ZIP layout')
    layout.add_argument('--structure-batch4', action='store_true', help='require the fourth reviewed candidate ZIP layout')
    layout.add_argument('--namespace-layout', action='store_true', help='require the reviewed gtn namespace ZIP layout')
    cli.add_argument('--inventory', action='store_true', help='also print ordered SHA-256 inventory and full action receipts')
    options = cli.parse_args()
    assert options.samples > 0
    both_arm = options.structure_batch3 or options.structure_batch4 or options.namespace_layout
    packaged_rules = options.shared_counter or options.turn_start or both_arm
    if both_arm and options.samples != 1:
        flag = ('--namespace-layout' if options.namespace_layout else
                '--structure-batch4' if options.structure_batch4 else '--structure-batch3')
        cli.error(f'{flag} measures one first-use and one steady sample; use --samples 1')
    if packaged_rules and (options.baseline or not options.node or not options.node.is_file()):
        cli.error('a candidate rules layout requires an installed --node and is incompatible with --baseline')
    old, new = options.oracle.resolve(), options.candidate.resolve()
    assert old != new and git(old, 'rev-parse', 'HEAD') == PIN
    assert route_fingerprint(old) == route_fingerprint(new), 'runtime route AST differs after binding normalization'
    assert not git(old, 'status', '--porcelain', '--untracked-files=all'), 'oracle is not clean'
    contracts = {old: load_contract(), new: load_contract(shared_counter=options.shared_counter,
                                                        turn_start=options.turn_start,
                                                        structure_batch3=options.structure_batch3,
                                                        structure_batch4=options.structure_batch4,
                                                        namespace_layout=options.namespace_layout)}
    for tree, contract in contracts.items():
        assert_tracked_mods(tree)
        verify_official_inputs(tree, contract)
    variants = [('oracle', old, 'off'), ('candidate_default', new, 'off')]
    if not options.baseline:
        variants.append(('candidate_opt_in', new, 'reuse'))
        variants.append(('candidate_both', new, 'both') if both_arm
                        else ('candidate_after_rollback', new, 'off'))
    reports = {}
    with tempfile.TemporaryDirectory(prefix='gtn-pkg-compat-') as temp:
        for label, tree, mode in variants:
            scratch = Path(temp) / label
            scratch.mkdir()
            print(f'{label}: cold/warm and Flask ZIP', file=sys.stderr, flush=True)
            namespace_child = ['--namespace-layout'] if options.namespace_layout and tree == new else []
            report = run([sys.executable, '-B', __file__, '--child', str(tree), str(options.samples), mode,
                          *namespace_child], cwd=scratch, timeout=600)
            print(f'{label}: {json.dumps(report["timings"])}', file=sys.stderr, flush=True)
            # Do not unpack or run any unexpected member, even on the opt-in / rollback arms.
            verify_inventory(report, contracts[tree])
            for case in report['cases']:
                print(f'{label}: extract and run {case}', file=sys.stderr, flush=True)
                artifact = scratch / f'{case}.zip'
                extracted = scratch / case
                response_mode = []
                if options.namespace_layout:
                    response_mode = ['oracle-structure-batch3' if tree == old else 'namespace-layout']
                elif both_arm:
                    # Batch 4 exercises the same legal sequence; exact ZIP membership is checked above.
                    response_mode = ['oracle-structure-batch3' if tree == old else 'structure-batch3']
                elif options.turn_start:
                    response_mode = ['oracle-turn-start' if tree == old else 'turn-start']
                elif options.shared_counter:
                    response_mode = ['oracle-counter' if tree == old else 'shared-counter']
                report['probe'][case] = {'cpython': run([sys.executable, '-BI', '-X', 'utf8', str(HERE / 'probe_runtime.py'),
                                                         str(artifact), str(extracted), case, *response_mode], cwd=scratch)}
                if options.node:
                    report['probe'][case]['pyodide'] = run([str(options.node.resolve()), '--experimental-vm-modules', str(HERE / 'probe_worker.mjs'),
                                                           str(tree), str(artifact), case, *response_mode], cwd=scratch)
            reports[label] = report
    oracle, default = reports['oracle'], reports['candidate_default']
    verify_frozen(oracle, contracts[old])
    if packaged_rules:
        verify_frozen(default, contracts[new])
        compare_shared_counter(oracle, default, turn_start=options.turn_start,
                               structure_batch3=options.structure_batch3, structure_batch4=options.structure_batch4,
                               namespace_layout=options.namespace_layout)
    else:
        compare(oracle, default, 'default', expect_same_tag=options.baseline)
    if options.baseline:
        assert oracle['implementation'] == default['implementation'], 'A/A requires identical old implementation'
        for report in (oracle, default):
            for case, scans in (('cold', 2), ('warm', 1)):
                assert_scan_count(report, case, scans)
    else:
        final_label = 'candidate_both' if both_arm else 'candidate_after_rollback'
        for label in ('candidate_opt_in', final_label):
            compare(default, reports[label], label, expect_same_tag=True)
            for field in ('tag', 'raw_sha256'):
                assert reports[label]['cases']['official'][field] == default['cases']['official'][field]
        for report in (oracle, default):
            assert_scan_count(report, 'cold', 2)
            assert_scan_count(report, 'warm', 1)
        final = reports[final_label]
        if both_arm:
            assert_scan_count(final, 'cold', 1)
            assert_scan_count(final, 'warm', 1, memo_hit=True)
            assert final['import_memo'] == dict(before=0, after=len(final['dependencies']))
        else:
            assert_scan_count(final, 'cold', 2)
            assert_scan_count(final, 'warm', 1)
        assert_scan_count(reports['candidate_opt_in'], 'cold', 1)
        assert_scan_count(reports['candidate_opt_in'], 'warm', 1)
        assert default['cases']['synthetic']['tag'] != oracle['cases']['synthetic']['tag']
    assert not git(old, 'status', '--porcelain', '--untracked-files=all'), 'oracle was modified'
    if not options.inventory:
        for report in reports.values():
            for label, case in report['cases'].items():
                case['entries'] = len(case.pop('members'))
                for probe in report['probe'][label].values():
                    for key in ('counter', 'turn_start', 'attack', 'synthetic_start'):
                        if key in probe:
                            probe[key].pop('transcript')
    print(json.dumps({'oracle_sha': PIN, 'reports': reports}, ensure_ascii=False, indent=2))


def assert_scan_count(report, case, scans, *, memo_hit=False):
    result = report['timings'][case]
    assert result['ast'] == (0 if memo_hit else scans * len(report['dependencies'])), (case, result)
    assert result['python_glob'] == result['mod_glob'] == scans, (case, result)


if __name__ == '__main__':
    if len(sys.argv) in (5, 6) and sys.argv[1] == '--child':
        mode = {'0': 'off', '1': 'reuse'}.get(sys.argv[4], sys.argv[4])
        layout = sys.argv[5:]
        assert layout in ([], ['--namespace-layout'])
        child(Path(sys.argv[2]), Path.cwd().resolve(), int(sys.argv[3]), mode, namespace_layout=bool(layout))
    else:
        main()
