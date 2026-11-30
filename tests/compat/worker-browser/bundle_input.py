"""Create an official Worker ZIP with the exact mounted route, without importing app."""
from __future__ import annotations

import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
from time import perf_counter
import zlib

PACKAGING = Path(__file__).resolve().parent.parent / 'packaging'
sys.path.insert(0, str(PACKAGING))
from compare import (  # noqa: E402 — reuse the task-12 route and exact ZIP checks
    FLAG, ROUTE, assert_tracked_mods, expected_tag, inventory, isolated,
    load_training_bundle, mount_route, route_fingerprint, sha,
)
from package_contract import load_contract, verify_official_inputs
sys.path.pop(0)

CACHE_IMPORTS_FLAG = 'GTN_SOLO_BUNDLE_CACHE_IMPORTS'


def run(tree: Path, scratch: Path, enabled: bool, *, cache_imports: bool = False,
        shared_counter: bool = False, turn_start: bool = False,
        structure_batch3: bool = False, structure_batch4: bool = False, namespace_layout: bool = False) -> dict:
    assert tree.resolve() == tree and tree.is_dir()
    assert scratch.resolve() == scratch and scratch.is_dir()
    frozen = load_contract(shared_counter=shared_counter, turn_start=turn_start,
                           structure_batch3=structure_batch3, structure_batch4=structure_batch4,
                           namespace_layout=namespace_layout)
    reference = frozen['cases']['official']
    assert_tracked_mods(tree)  # validates the direct-child names before reading any Mod bytes
    assert (tree / 'mods').resolve() == tree / 'mods'
    verify_official_inputs(tree, frozen)
    expected_route = route_fingerprint(tree.with_name('GTN-audit-source'))
    assert route_fingerprint(tree) == expected_route, 'fixture requires identical runtime route AST'

    # Never inherit either opt-in. The safety preflight must not prewarm the
    # import memoization before the first real route request.
    os.environ.pop(CACHE_IMPORTS_FLAG, None)
    if enabled:
        os.environ[FLAG] = '1'
    else:
        os.environ.pop(FLAG, None)
    isolated(scratch)  # deny child network, DB, subprocess, and writes outside this scratch
    bundle, code_files = load_training_bundle(tree, namespace_layout=namespace_layout)
    dependencies = bundle._python_dependencies()
    assert dependencies == frozen['dependencies'], 'unknown runtime dependency; refusing to boot'
    inputs = dict(cards=[], mods=[])
    client, alerts = mount_route(tree, bundle, inputs)

    assert bundle._CACHE['payload'] is None
    memo = getattr(bundle, '_IMPORT_CACHE', None)
    if cache_imports:
        assert enabled, 'fourth arm requires both packer flags'
        assert memo is not None and bundle._CACHE_IMPORTS_FLAG == CACHE_IMPORTS_FLAG, 'candidate lacks import cache'
        os.environ[CACHE_IMPORTS_FLAG] = '1'
    if memo is not None:
        assert not memo._entries, 'preflight prewarmed import cache'
    memo_at_first = {}
    timing, downloads = {}, []
    for state in ('empty_packer_cache', 'same_process_packer_hit'):
        start = perf_counter()
        response = client.get(ROUTE, base_url='http://127.0.0.1')
        payload = response.data
        timing[state] = round((perf_counter() - start) * 1000, 3)
        assert response.status_code == 200 and not alerts, (response.status_code, alerts)
        assert response.mimetype == 'application/zip', response.mimetype
        headers = {key: response.headers[key] for key in ('Content-Type', 'Content-Disposition', 'Cache-Control', 'ETag')}
        assert headers['Content-Disposition'] == 'inline; filename=solo-local-runtime.zip'
        assert headers['Cache-Control'] == 'private, max-age=300'
        downloads.append((payload, headers))
        if state == 'empty_packer_cache':
            cached = bundle._CACHE['payload']
            if cache_imports:
                memo_at_first = dict(memo._entries)
                assert sorted(name for name, _ in memo_at_first) == dependencies, 'route did not fill import cache'
        else:
            assert bundle._CACHE['payload'] is cached, 'second route request did not hit packer cache'
    memo_observation = None
    if cache_imports:
        assert memo_at_first.keys() == memo._entries.keys()
        assert all(memo._entries[key] is value for key, value in memo_at_first.items()), 'warm route rebuilt import entries'
        memo_observation = dict(before_first_route=0, after_first_route=len(memo_at_first),
                                after_same_process_hit=len(memo._entries), entries_reused=True)
    elif memo is not None:
        assert not memo._entries, 'flag-off arm unexpectedly used import cache'
    assert downloads[0] == downloads[1]
    payload, headers = downloads[1]  # Relay the hit body, validated byte-for-byte against the first response.
    assert response.get_etag() == (expected_tag(tree, dependencies, [], [], code_files), False)
    members = [{k: v for k, v in member.items() if k != 'mode'} for member in inventory(payload)]
    assert members == reference['members'], 'ordered/hashed inventory differs from the selected reviewed contract'
    (scratch / 'runtime.zip').write_bytes(payload)
    report = dict(arm_opt_in=enabled, arm_cache_imports=cache_imports, shared_counter=shared_counter, turn_start=turn_start,
                  import_cache_observation=memo_observation,
                  entries=len(members), bytes=len(payload), zip_sha256=sha(payload),
                  headers=headers, route_ast_sha256=expected_route, wsgi_observation_ms=timing,
                  python=sys.version.split()[0], flask=version('Flask'), werkzeug=version('Werkzeug'),
                  zlib=zlib.ZLIB_RUNTIME_VERSION,
                  packer_sha256={name: sha((tree / name).read_bytes()) for name in code_files},
                  official_manifest=reference['manifest'])
    if structure_batch3:
        report['structure_batch3'] = True
    if structure_batch4:
        report['structure_batch4'] = True
    if namespace_layout:
        report['namespace_layout'] = True
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tree', type=Path)
    parser.add_argument('scratch', type=Path)
    parser.add_argument('opt_in', choices=('0', '1'))
    parser.add_argument('--cache-imports', action='store_true')
    layout = parser.add_mutually_exclusive_group()
    layout.add_argument('--shared-counter', action='store_true')
    layout.add_argument('--turn-start', action='store_true')
    layout.add_argument('--structure-batch3', action='store_true')
    layout.add_argument('--structure-batch4', action='store_true')
    layout.add_argument('--namespace-layout', action='store_true')
    args = parser.parse_args()
    if args.cache_imports and args.opt_in != '1':
        parser.error('--cache-imports requires reuse opt_in=1 in this probe')
    print(json.dumps(run(args.tree, args.scratch, args.opt_in == '1', cache_imports=args.cache_imports,
                         shared_counter=args.shared_counter, turn_start=args.turn_start,
                         structure_batch3=args.structure_batch3,
                         structure_batch4=args.structure_batch4,
                         namespace_layout=args.namespace_layout), ensure_ascii=False))
