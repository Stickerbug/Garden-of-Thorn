"""Offline story source pack comparison; never launch a browser or application."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
NEXT = HERE.parents[2]
FROZEN = NEXT.with_name('GTN-audit-source')
PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
TEMPLATE = 'templates/story.html'
BRIDGE = 'static/js/story-local.js'
WORKER = 'static/story-engine/engine-worker.js'
SOURCE_DIR = 'static/story-engine/src'
NAMES = ('story_verify.py', 'story_content_model.py', 'story_character_content.py',
         'story_events_12.py', 'story_content.py', 'story_engine.py', 'story_mode.py')
SOURCES = tuple(f'{SOURCE_DIR}/{name}' for name in NAMES)
VENDOR = tuple('static/pyodide/' + name for name in (
    'pyodide.js', 'pyodide.asm.js', 'pyodide.asm.wasm', 'python_stdlib.zip', 'pyodide-lock.json'))
MATERIALS = (TEMPLATE, BRIDGE, WORKER, *VENDOR, *SOURCES)
MAGIC = b'GTNSTORYSRC\x01'


def git(tree: Path, *args: str) -> bytes:
    return subprocess.run(['git', '--no-optional-locks', '--no-lazy-fetch', '-c', 'core.fsmonitor=false',
                           '-C', str(tree), *args], check=True, capture_output=True, timeout=30).stdout


def git_head(tree: Path) -> str:
    return git(tree, 'rev-parse', 'HEAD').decode('ascii').strip()


def verify_frozen() -> None:
    assert git_head(FROZEN) == PIN, 'wrong oracle revision'
    assert not git(FROZEN, 'status', '--porcelain=v1', '--untracked-files=all'), 'oracle not clean'


def assets() -> dict[str, bytes]:
    verify_frozen()
    frozen = {name: git(FROZEN, 'cat-file', 'blob', f'{PIN}:{name}') for name in MATERIALS}
    for tree in (FROZEN, NEXT):
        assert not git(tree, 'status', '--porcelain=v1', '--untracked-files=all', '--',
                       *MATERIALS, SOURCE_DIR), f'changed story source path: {tree}'
        inventory = git(tree, 'ls-files', '--', SOURCE_DIR).decode('ascii').splitlines()
        assert inventory == sorted(SOURCES), (tree, inventory)
        for name, expected in frozen.items():
            local = tree / name
            assert local.is_file() and local.resolve() == local, f'unexpected file type: {local}'
            assert local.read_bytes() == expected, f'checkout not byte-identical to frozen Git blob: {local}'
    return frozen


def sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def build_pack(ordered: tuple[tuple[str, bytes], ...]) -> tuple[bytes, list[dict]]:
    assert tuple(name for name, _ in ordered) == NAMES, 'release source inventory/order changed'
    members = [{'bytes': len(data), 'name': name, 'sha256': sha(data)} for name, data in ordered]
    index = canonical({'members': members, 'schema': 1})
    assert len(index) <= 4096
    blob = MAGIC + struct.pack('>I', len(index)) + index + b''.join(data for _, data in ordered)
    assert len(blob) <= 2 * 1024 * 1024
    return blob, members


def copy_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def run_node(node: Path, out: Path, mode: str) -> dict:
    # No Node startup overrides, child processes, addons, workers, or file writes.
    local_os = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'LANG'}
    env = {key: value for key, value in os.environ.items() if key.upper() in local_os}
    env.update(dict.fromkeys(('TMP', 'TEMP', 'TMPDIR', 'HOME', 'USERPROFILE'), str(out)))
    proc = subprocess.run([str(node), '--permission', f'--allow-fs-read={HERE}', f'--allow-fs-read={out}',
                           str(HERE / 'classic.cjs'), str(out), mode], cwd=out, env=env,
                          capture_output=True, encoding='utf-8', errors='replace', timeout=90)
    if proc.returncode != 0:
        raise RuntimeError(f'{mode}: Node exit {proc.returncode}\n{proc.stderr[:3000]}\n{proc.stdout[:1000]}')
    assert not proc.stderr, proc.stderr[:3000]
    return json.loads(proc.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', required=True, type=Path, help='existing local Node executable (v24+ with --permission)')
    parser.add_argument('--baseline-only', action='store_true', help='run only the unchanged classic A/A and failure trace')
    args = parser.parse_args()
    if not __debug__ or not sys.dont_write_bytecode or not sys.flags.isolated:
        parser.error('run with -BI, without -O')
    node = args.node.resolve(strict=True)
    assert node.is_file()
    materials = assets()
    scratch = HERE / '.runs'
    scratch.mkdir(exist_ok=True)
    assert scratch.resolve() == scratch
    out = Path(tempfile.mkdtemp(prefix='baseline-' if args.baseline_only else 'compare-', dir=scratch))
    print('report_dir:', out, flush=True)
    for name, data in materials.items():
        copy_bytes(out / name, data)
    provenance = {name: {'bytes': len(data), 'sha256': sha(data)} for name, data in materials.items()}
    config = {'names': NAMES, 'provenance': provenance, 'pin': PIN,
              'template': TEMPLATE, 'bridge': BRIDGE, 'worker': WORKER, 'vendor': VENDOR}
    copy_bytes(out / 'fixture.json', canonical(config))
    reference = run_node(node, out, 'baseline')
    report = {'pin': PIN, 'candidate_head': git_head(NEXT), 'os': platform.platform(),
              'python': sys.version.split()[0], 'provenance': provenance, 'baseline': reference}
    if not args.baseline_only:
        ordered = tuple((name, materials[path]) for name, path in zip(NAMES, SOURCES, strict=True))
        blob, members = build_pack(ordered)
        assert build_pack(ordered) == (blob, members), 'non-reproducible pack'
        descriptor = {'schema': 1, 'assets': {name: provenance[name] for name in (TEMPLATE, BRIDGE, WORKER, *VENDOR)},
                      'pack': {'bytes': len(blob), 'sha256': sha(blob)}, 'members': members}
        # This test descriptor is a separate, trusted build input, NOT read from inside the pack.
        release = {'epoch': sha(canonical(descriptor)), 'descriptor': descriptor}
        copy_bytes(out / 'release.json', canonical(release))
        copy_bytes(out / f'{sha(blob)}.bin', blob)
        packed = run_node(node, out, 'pack')
        assert packed['legal'] == reference['legal'], 'A/A/B legal receipt differs'
        report.update({'release': release, 'pack': packed,
                       'volume': {'source_bytes': sum(len(data) for _, data in ordered), 'pack_bytes': len(blob),
                                  'separate_gzip_bytes': sum(len(gzip.compress(data, mtime=0)) for _, data in ordered),
                                  'pack_gzip_bytes': len(gzip.compress(blob, mtime=0))}})
    verify_frozen()
    copy_bytes(out / 'report.json', json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False).encode('utf-8') + b'\n')
    print('PASS: offline classic A/A' if args.baseline_only else 'PASS: offline classic A/A/B and fail-closed pack cases')


if __name__ == '__main__':
    main()
