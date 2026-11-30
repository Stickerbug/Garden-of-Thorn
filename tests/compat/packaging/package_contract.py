"""Pin the legacy training ZIP and each separately reviewed source delta.

Pure file checks: also usable from a materialized release image without Git.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
HERE = Path(__file__).resolve().parent
FROZEN_SHA256 = '35931f90944165d5dc396fb500f581b541796b42aa9e2f8641e8d75a475c42f7'
SHARED_COUNTER_SHA256 = '173961435f7362498b1c912a1f320c752d403f3e8ca9da546d3cf1f5df5b2d05'
TURN_START_SHA256 = '3aad3d01f4337daa61cec425c64ce114f0cf60a7d5b887e4b6507554018e2ca1'
STRUCTURE_BATCH3_SHA256 = '5920916b982b3019440b22b3833899d0bd736db9aa9eb2d0abe909cdb79efffa'
STRUCTURE_BATCH4_SHA256 = 'd69b058b1e838922b5ea7a96aa10239bbdf293764bd0d3ecdd2ba15c58fd1815'
RULES_DELTA = ('game_engine.py', 'gtn_rules/__init__.py', 'gtn_rules/counter_resolution.py')
TURN_START_DELTA = ('game_engine.py', 'gtn_rules/turn_start.py')
STRUCTURE_BATCH3_DELTA = ('atomic_registry.py', 'game_engine.py', 'gtn_rules/atomic_catalog.py',
                          'gtn_rules/attack_hit_scaling.py')
STRUCTURE_BATCH4_DELTA = ('game_engine.py', 'gtn_rules/battle_log.py', 'gtn_rules/damage_log.py')
NAMESPACE_LAYOUT_SHA256 = '7edd3cdbf4145ad799b7315bcb541ab2883ce0e5a7be4318b0f1321742ca12d8'
NAMESPACE_SOURCES = (
    'atomic_registry.py',
    'cards.py',
    'engine_runtime_support.py',
    'game_engine.py',
    'gtn/__init__.py',
    'gtn/content/__init__.py',
    'gtn/content/card_i18n.py',
    'gtn/content/mod_i18n.py',
    'gtn/content/text_moderation.py',
    'gtn/infrastructure/__init__.py',
    'gtn/infrastructure/runtime_budget.py',
    'gtn/infrastructure/runtime_errors.py',
    'gtn/rules/__init__.py',
    'gtn/rules/atomic_catalog.py',
    'gtn/rules/attack_hit_scaling.py',
    'gtn/rules/battle_log.py',
    'gtn/rules/counter_resolution.py',
    'gtn/rules/damage_log.py',
    'gtn/rules/damage_types.py',
    'gtn/rules/formal_logic.py',
    'gtn/rules/formal_logic_runtime.py',
    'gtn/rules/game_engine_state.py',
    'gtn/rules/official_statuses.py',
    'gtn/rules/reality_events.py',
    'gtn/rules/turn_start.py',
    'mod_loader.py',
    'mod_loadout_v2.py',
    'mod_runtime_v2.py',
    'mod_spec_v2.py',
    'mod_validator_v2.py',
    'solo_local_runner.py',
)
NAMESPACE_RETIRED_ROOT_SOURCES = frozenset({
    'card_i18n.py', 'damage_types.py', 'formal_logic.py', 'formal_logic_runtime.py', 'mod_i18n.py',
    'moderation.py', 'official_statuses.py', 'reality_events.py',
    'runtime_budget.py', 'runtime_errors.py',
})
NAMESPACE_REWRITTEN_SOURCES = frozenset({
    'atomic_registry.py', 'game_engine.py', 'mod_loader.py', 'mod_runtime_v2.py', 'mod_validator_v2.py',
    'solo_local_runner.py',
})


def _read_pinned(name: str, digest: str) -> dict:
    data = (HERE / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == digest, ('training ZIP receipt changed', name)
    receipt = json.loads(data)
    assert receipt['oracle_sha'] == PIN
    return receipt


def _apply_overlay(contract: dict, rows: list[dict], names: tuple[str, ...], *, replacements: int = 1) -> None:
    # The approved prefix replaces existing members; additions come only from
    # the approved suffix, never from a candidate directory discovery.
    assert tuple(row['name'] for row in rows) == names and len(set(names)) == len(names)
    for row in rows:
        assert set(row) == {'name', 'bytes', 'sha256'}
        assert type(row['bytes']) is int and row['bytes'] >= 0
        assert re.fullmatch('[0-9a-f]{64}', row['sha256'])
        if row['name'] == 'gtn_rules/__init__.py':
            assert row['bytes'] == 0 and row['sha256'] == hashlib.sha256(b'').hexdigest()
        else:
            assert row['bytes'] > 0
    delta = {row['name']: dict(row, compression=8) for row in rows}
    old = contract['dependencies']
    replaced, added = names[:replacements], names[replacements:]
    assert set(replaced).issubset(old) and set(added).isdisjoint(old)
    dependencies = contract['dependencies'] = sorted([*old, *added])
    for case in contract['cases'].values():
        size = len(old)
        assert [row['name'] for row in case['members'][:size]] == old
        python = {row['name']: row for row in case['members'][:size]}
        case['members'] = [delta[name] if name in delta else python[name] for name in dependencies] + case['members'][size:]


def _apply_namespace_layout(contract: dict, rows: list[dict]) -> None:
    # All source bytes are pinned independently of the historical candidate
    # overlays. Only the unchanged manifest, Mods and registration come from
    # the frozen oracle, in their original order.
    assert tuple(row['name'] for row in rows) == NAMESPACE_SOURCES
    sources = []
    for row in rows:
        assert set(row) == {'name', 'bytes', 'sha256'}
        assert type(row['bytes']) is int and re.fullmatch('[0-9a-f]{64}', row['sha256'])
        if row['name'] in ('gtn/__init__.py', 'gtn/rules/__init__.py'):
            assert (row['bytes'], row['sha256']) == (0, hashlib.sha256(b'').hexdigest())
        else:
            assert row['bytes'] > 0
        sources.append(dict(row, compression=8))
    old = contract['dependencies']
    assert set(old) - set(NAMESPACE_SOURCES) == NAMESPACE_RETIRED_ROOT_SOURCES
    for case in contract['cases'].values():
        size = len(old)
        assert [row['name'] for row in case['members'][:size]] == old
        case['members'] = [row.copy() for row in sources] + case['members'][size:]
    contract['dependencies'] = list(NAMESPACE_SOURCES)


def load_contract(*, shared_counter: bool = False, turn_start: bool = False,
                  structure_batch3: bool = False, structure_batch4: bool = False,
                  namespace_layout: bool = False) -> dict:
    """Select explicitly; reviewed layouts build on pinned receipts, not the live tree."""
    if sum((shared_counter, turn_start, structure_batch3, structure_batch4, namespace_layout)) > 1:
        raise ValueError('select only one candidate training ZIP layout')
    result = _read_pinned('frozen-oracle.json', FROZEN_SHA256)
    if namespace_layout:
        receipt = _read_pinned('namespace-layout-members.json', NAMESPACE_LAYOUT_SHA256)
        assert set(receipt) == {'oracle_sha', 'layout', 'sources'} and receipt['layout'] == 'namespace-layout'
        _apply_namespace_layout(result, receipt['sources'])
        return result
    if shared_counter or turn_start or structure_batch3 or structure_batch4:
        overlay = _read_pinned('shared-counter-members.json', SHARED_COUNTER_SHA256)
        assert set(overlay) == {'oracle_sha', 'sources'}
        _apply_overlay(result, overlay['sources'], RULES_DELTA)
    if turn_start or structure_batch3 or structure_batch4:
        overlay = _read_pinned('turn-start-members.json', TURN_START_SHA256)
        assert set(overlay) == {'oracle_sha', 'base_layout', 'base_overlay_sha256', 'sources'}
        assert overlay['base_layout'] == 'shared-counter' and overlay['base_overlay_sha256'] == SHARED_COUNTER_SHA256
        _apply_overlay(result, overlay['sources'], TURN_START_DELTA)
    if structure_batch3 or structure_batch4:
        overlay = _read_pinned('structure-batch3-members.json', STRUCTURE_BATCH3_SHA256)
        assert set(overlay) == {'oracle_sha', 'base_layout', 'base_overlay_sha256', 'sources'}
        assert overlay['base_layout'] == 'turn-start' and overlay['base_overlay_sha256'] == TURN_START_SHA256
        _apply_overlay(result, overlay['sources'], STRUCTURE_BATCH3_DELTA, replacements=2)
    if structure_batch4:
        overlay = _read_pinned('structure-batch4-members.json', STRUCTURE_BATCH4_SHA256)
        assert set(overlay) == {'oracle_sha', 'base_layout', 'base_overlay_sha256', 'sources'}
        assert overlay['base_layout'] == 'structure-batch3' and overlay['base_overlay_sha256'] == STRUCTURE_BATCH3_SHA256
        _apply_overlay(result, overlay['sources'], STRUCTURE_BATCH4_DELTA)
    return result


def verify_official_inputs(tree: Path, contract: dict) -> None:
    """Check exactly the expected source and Mod bytes before running an interpreter."""
    tree = tree.resolve()
    for member in contract['cases']['official']['members']:
        if member['name'] == 'solo_local_manifest.json':
            continue  # checked in the actual ZIP instead of on disk
        path = tree / member['name']
        assert path.is_file() and path.resolve() == path, ('non-local or missing runtime input', path)
        data = path.read_bytes()
        assert (len(data), hashlib.sha256(data).hexdigest()) == (member['bytes'], member['sha256']), (
            'unexpected official runtime input', path)
