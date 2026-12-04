"""Compare the real oracle and candidate Mod v2 discovery without a game host.

Run as an isolated Python script with -I -B. No golden generation mode. A/A
must match the previously frozen receipt before the actual candidate imports.
"""
from __future__ import annotations

import argparse
import ast
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict
import hashlib
import importlib
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
from typing import Any


HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
FROZEN_TRACE = '7b2865f73abf97dc758220bfeeaa24b32be225039ed59f96d7b45262fc6e548e'
PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
ANCHORS = {
    'engineAtoms': (46, '2677b2df25521bd603565616322a6a8bac4ea4b5885ca2196ddc1cbaee6f5eb7'),
    'ops': (183, '857f4ba1771dce1fb7096a5acaffd60bc02988cec78c40466de4cdf016fa1045'),
    'coreOps': (190, 'ad600b77ee1fefedd2fc6f74aa122d6366b381e2d8ebb6dcacfc9043b0b0530e'),
    'publicAtoms': (45, '4385cbb3b37e3fc47e682177e662b4b7cd0909e3d88479d1ad87309b139f0036'),
    'internalHandlers': (8, 'f6f285882b0210ef981cb1767eeb3cbb51324648f17388a44e5452c7aec353e0'),
    'unregisteredAtoms': (0, '4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945'),
}
ROOT_MODULES = (
    'atomic_registry', 'cards', 'damage_types', 'game_engine', 'game_engine_2v2',
    'game_engine_urf', 'mod_i18n', 'mod_runtime_v2', 'mod_spec_v2',
    'mod_validator_v2', 'official_statuses', 'reality_events', 'runtime_budget', 'runtime_errors',
)
ORACLE_ONLY_ROOT_MODULES = (
    'atomic_registry', 'damage_types', 'game_engine_urf', 'mod_i18n', 'mod_validator_v2', 'official_statuses',
    'reality_events', 'runtime_budget', 'runtime_errors',
)
CLASSES = (('1v1', 'game_engine', 'GameEngine'), ('2v2', 'game_engine_2v2', 'GameEngine2v2'))
HANDLER_PARAMS = ('self', 'player_id', 'card', 'params', 'log', 'choice', 'context')
RETIRED_PRIVATE_ATOM = 'place_as_equip'


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def check_explicit(names):
    require(isinstance(names, tuple), 'atom table must be a tuple')
    require(all(type(name) is str and re.fullmatch(r'[a-z][a-z0-9_]*', name) for name in names),
            'one atom name is not a canonical ASCII identifier')
    require(len(names) == len(set(names)), 'duplicate atom name')
    require(list(names) == sorted(names), 'atom table must be in lexical order')


CLASS_FILES = tuple(module + '.py' for _, module, _ in CLASSES)
CATALOG = 'gtn/rules/atomic_catalog.py'
ENGINE_HELPERS = (
    'gtn/rules/card_state_copy.py', 'gtn/rules/draft_options.py', 'gtn/rules/pile_placement.py',
    'gtn/rules/player_snapshots.py',
    'gtn/rules/prediction_outcome.py', 'gtn/rules/queued_auto_play.py', 'gtn/rules/player_projection.py',
    'gtn/rules/card_uniqueness.py', 'gtn/rules/prediction.py', 'gtn/rules/timed_effects.py', 'gtn/rules/turn_end.py',
    'gtn/rules/card_declarations.py', 'gtn/rules/runtime_inputs.py', 'gtn/rules/status_projection.py',
    'gtn/rules/equipment_removal.py', 'gtn/rules/match_ending.py', 'gtn/rules/status_events.py',
    'gtn/rules/response_windows.py',
    'gtn/rules/effect_values.py',
)
# Engine binding imports cards.py, which now reads the bundled Vanilla package.
# These inputs are blocked during candidate discovery.
CARD_PACKAGE_INPUTS = (
    'mod_loader.py', 'gtn/content/mod_archive.py', 'mods/Vanilla Cards.gtnmod',
)
ENGINE_STATE = 'gtn/rules/game_engine_state.py'
CANDIDATE_ONLY = (
    'gtn/__init__.py', 'gtn/content/__init__.py', 'gtn/content/mod_i18n.py', 'gtn/content/mod_validation.py',
    'gtn/rules/official_statuses.py',
    'gtn/rules/__init__.py', 'gtn/infrastructure/__init__.py', CATALOG,
    'gtn/rules/attack_damage.py', 'gtn/rules/battle_log.py',
    'gtn/rules/card_events.py', 'gtn/rules/card_flags.py', 'gtn/rules/card_play.py',
    'gtn/rules/counter_resolution.py', 'gtn/rules/damage_log.py', 'gtn/rules/damage_types.py', 'gtn/rules/direct_damage.py',
    'gtn/rules/card_filters.py', 'gtn/rules/card_movement.py', 'gtn/rules/card_transform.py',
    'gtn/rules/effect_targets.py', 'gtn/rules/equipment_placement.py',
    'gtn/rules/equipment_triggers.py',
    'gtn/rules/match_opening.py',
    'gtn/rules/reality_events.py', 'gtn/rules/stat_events.py', 'gtn/rules/turn_start.py',
    'gtn/infrastructure/runtime_budget.py', 'gtn/infrastructure/runtime_errors.py', ENGINE_STATE, *ENGINE_HELPERS,
    *CARD_PACKAGE_INPUTS,
)
RUNTIME_FILES = (CATALOG, 'mod_spec_v2.py')
ALLOWED_ENV = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'TEMP', 'TMP', 'PATHEXT', 'COMSPEC'}


def clean_environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name.upper() in ALLOWED_ENV}


def input_paths(tree: Path, *, candidate: bool) -> dict[str, Path]:
    modules = ROOT_MODULES if not candidate else tuple(
        name for name in ROOT_MODULES if name not in ORACLE_ONLY_ROOT_MODULES)
    names = tuple(name + '.py' for name in modules) + (CANDIDATE_ONLY if candidate else ())
    result = {name: tree / name for name in names}
    require(tree.resolve() == tree and all(p.resolve() == p and p.is_file() for p in result.values()),
            'all inputs must be regular files at their expected source paths')
    return result


def input_revisions(tree: Path, *, candidate: bool) -> dict[str, dict[str, int | str]]:
    rows = {}
    for name, path in input_paths(tree, candidate=candidate).items():
        data = path.read_bytes()
        rows[name] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    return rows


def catalog_literals(source: str, expected_names: tuple[str, ...]) -> tuple[str, ...]:
    tree = ast.parse(source, filename=CATALOG)
    require(len(tree.body) == 2 and ast.get_docstring(tree) is not None,
            'catalog must contain only its docstring and literal declaration')
    decl = tree.body[1]
    require(isinstance(decl, ast.AnnAssign) and decl.simple == 1 and isinstance(decl.target, ast.Name)
            and decl.target.id == 'ENGINE_ATOM_NAMES' and ast.unparse(decl.annotation) == 'tuple[str, ...]'
            and isinstance(decl.value, ast.Tuple) and all(isinstance(n, ast.Constant) for n in decl.value.elts),
            'catalog must be an annotated tuple of literal names')
    names = ast.literal_eval(decl.value)
    check_explicit(names)
    require(names == expected_names, 'atom catalog differs from the expected entries')
    return names


def compare_mutants(names: tuple[str, ...]) -> dict[str, str]:
    samples = {
        'omitted': (names[1:], 'atom catalog differs from the expected entries'),
        'duplicate': ((names[1], *names[1:]), 'duplicate atom name'),
        'noncanonical': (('!', *names[1:]), 'one atom name is not a canonical ASCII identifier'),
        'reordered': ((names[1], names[0], *names[2:]), 'atom table must be in lexical order'),
        'same-count-wrong-name': (tuple(sorted(('atomic_preflight_replacement', *names[1:]))),
                                  'atom catalog differs from the expected entries'),
    }
    bad = {label: ('"""mutation fixture"""\nENGINE_ATOM_NAMES: tuple[str, ...] = ' + repr(value), reason)
           for label, (value, reason) in samples.items()}
    bad['computed-tuple'] = ('"""mutation fixture"""\nENGINE_ATOM_NAMES: tuple[str, ...] = tuple()\n',
                             'catalog must be an annotated tuple of literal names')
    bad['import'] = ('"""mutation fixture"""\nimport game_engine\nENGINE_ATOM_NAMES: tuple[str, ...] = ()\n',
                     'catalog must contain only its docstring and literal declaration')
    observed = {}
    for label, (mutant, reason) in bad.items():
        try:
            catalog_literals(mutant, names)
        except AssertionError as exc:
            require(str(exc) == reason, f'{label}: unexpected rejection: {exc}')
            observed[label] = str(exc)
        else:
            raise AssertionError(f'{label}: mutated catalog was accepted')
    return observed


def guard_worker(tree: Path, *, candidate: bool) -> tuple[list[str], Callable[[], None]]:
    for name in os.environ.keys() - clean_environment().keys():
        del os.environ[name]
    cache = HERE / '.absent-atomic-registry-pycache'
    require(not cache.exists(), 'the isolated test requires an absent bytecode-cache path')
    sys.pycache_prefix = str(cache)
    source_files = set(input_paths(tree, candidate=candidate).values())
    binding_files = {
        tree / name for name in (*CLASS_FILES, 'cards.py', ENGINE_STATE, *ENGINE_HELPERS, *CARD_PACKAGE_INPUTS)
    }
    base = Path(sys.base_prefix).resolve()
    lib = Path(sysconfig.get_path('stdlib')).resolve()
    stdlib = (base / 'Lib', base / 'DLLs', lib)
    zip_name = f'python{sys.version_info.major}{sys.version_info.minor}.zip'
    stdzips = {base / zip_name, lib.parent / zip_name}
    denied: list[str] = []
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    mutations = {'os.remove', 'os.rename', 'os.rmdir', 'os.mkdir', 'os.link', 'os.symlink',
                 'os.chmod', 'os.chown', 'os.truncate', 'os.utime', 'os.system', 'os.startfile',
                 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.chflags', 'os.fork'}
    hold_engine_reads = candidate

    def fail(reason: str) -> None:
        denied.append(reason)
        raise PermissionError(f'atomic comparison denied: {reason}')

    def audit(event: str, args: tuple) -> None:
        if event in mutations or event.startswith(('socket.', 'sqlite3.', 'subprocess.', 'ctypes.')):
            fail(event)
        if event == 'open':
            path, _, flags = args
            if (flags or 0) & write_flags:
                fail('filesystem write')
            if isinstance(path, int):
                return
            resolved = Path(os.fsdecode(path)).resolve()
            if hold_engine_reads and resolved in binding_files:
                fail(f'discovery attempted to read a binding input: {resolved.relative_to(tree)}')
            if resolved in source_files or resolved == Path(__file__).resolve() or resolved in stdzips:
                return
            if resolved.is_relative_to(cache):
                return  # nonexistent by precheck, creation and mutating opens denied
            if (any(resolved.is_relative_to(root) for root in stdlib)
                    and not {'site-packages', 'dist-packages'}.intersection(resolved.parts)):
                return
            if resolved.is_relative_to(tree):
                fail(f'non-fixture read: {resolved.relative_to(tree)}')
            fail('non-fixture read')

    def permit_binding_imports() -> None:
        nonlocal hold_engine_reads
        hold_engine_reads = False

    sys.addaudithook(audit)
    return denied, permit_binding_imports


def check_oracle_registry(registry: Any) -> list[str]:
    first = registry.engine_atomic_ops()
    second = registry.engine_atomic_ops()
    require(type(first) is set and type(second) is set and first is not second and first == second,
            'registry must return fresh sets')
    sentinel = 'atomic_preflight_sentinel'
    first.add(sentinel)
    require(sentinel not in second and registry.engine_atomic_ops() == second, 'registry cache escaped by reference')
    require(registry.merge_public_ops(iter([sentinel])) == (second | {sentinel}),
            'merge did not union the caller iterable and registered names')
    registry.clear_cache()
    require(registry._engine_ops_cache is None, 'clear_cache did not invalidate discovery')
    fresh = registry.engine_atomic_ops()
    require(fresh == second and fresh is not second, 'cached and uncached discovery differ')
    return sorted(fresh)


def make_package(steps):
    # Synthetic official-format example, not an official asset and not read from another package.
    card_id = 'atomic_preflight:probe_card'
    return {
        'format_version': 2,
        'manifest': {'id': 'atomic_preflight', 'name': 'Probe', 'version': '1.0.0',
                     'api_version': '2.0', 'category': 'official', 'capabilities': ['cards', 'logic.basic']},
        'registries': {'cards': [{'id': card_id, 'name_cn': '探针卡', 'effect_text': '仅用于离线比较',
                                 'type': 'bloom', 'cost_e': 1, 'count': 1,
                                 'events': {'on_play': {'steps': steps}}}],
                       'statuses': [], 'tags': [], 'opening_events': [], 'ui_components': []},
        'patches': [], 'compatibility': [], 'event_hooks': [],
        'locales': {'zh': {'manifest': {'name': '探针', 'description': '离线合成'},
                           'cards': {card_id: {'name': '探针卡', 'effect_text': '仅用于离线比较',
                                               'description': '离线合成'}}}},
    }


def validator_cases(validator, *, current_spec=False):
    cases = (
        ('normal-atom', {'op': 'log', 'message': '离线日志'}, None),
        ('legacy-type', {'type': 'log', 'message': '离线日志'}, None),
        ('op-precedence', {'op': 'log', 'type': 'atomic_preflight_unknown', 'message': '离线日志'}, None),
        ('runtime-step-and-value', {'op': 'set_var', 'name': 'v', 'value': {'op': 'zone_count', 'zone': 'hand'}}, None),
        ('condition-in-place', {'op': 'log', 'condition': {'op': 'has_status', 'status': '眩晕'}}, None),
        ('random-step', {'op': 'random', 'a': [], 'b': []}, None),
        ('random-value', {'op': 'set_var', 'name': 'v', 'value': {'op': 'random', 'a': 1, 'b': 2}}, None),
        ('macro-damage', {'op': 'damage', 'amount': 1, 'target': 'target'}, '请改用 deal_damage' if current_spec else None),
        # Legacy publishes this macro in the macro map but does not accept it as an authored v2 step.
        ('macro-defer', {'op': 'defer_death_checks', 'steps': [{'op': 'log', 'message': '离线日志'}]},
         '请改用 defer_game_over' if current_spec else '不在 DSL 白名单中'),
        ('internal-resume', {'op': 'deck_catalog_pick_resume'}, None),
        ('unlisted-resume-spelling', {'op': '_deck_catalog_pick_resume'}, '不在 DSL 白名单中'),
        ('renamed', {'op': 'cogwheel_mark'}, '已改名'),
        ('removed-with-implementation', {'op': 'copy_card_instance'}, '已移除'),
        ('unknown', {'op': 'atomic_preflight_unknown'}, '不在 DSL 白名单中'),
        ('value-as-step', {'op': 'zone_count', 'zone': 'hand'}, '是取值表达式算子'),
        ('condition-as-step', {'op': 'has_status'}, '是条件算子'),
    )
    out = {}
    for label, step, error in cases:
        data = make_package([step])
        before = canonical(data)
        response = validator(data, source='atomic_preflight', allow_reserved_namespaces=True)
        require(canonical(data) == before, f'{label}: input mutated')
        require(response.ok == (error is None), f'{label}: unexpected validation errors {response.errors!r}')
        require(error is None or any(error in message for message in response.errors),
                f'{label}: error classification did not match {response.errors!r}')
        out[label] = {**asdict(response), 'ok': response.ok}
    return out


def observe_bindings(classes, names):
    owner = classes[0][1]
    owned = {k.removeprefix('_atomic_') for k in vars(owner) if k.startswith('_atomic_') and inspect.isfunction(vars(owner)[k])}
    require(owned == set(names), 'manifest is not an exact inventory of the pinned provider')
    out = {}
    for label, actual in classes:
        require(issubclass(actual, owner), 'wrong engine hierarchy')
        probe = object.__new__(actual)  # Bind descriptors without constructing a game or invoking a handler.
        rows = {}
        for name in sorted(names):
            attr = '_atomic_' + name
            fn = vars(owner)[attr]
            bound = getattr(probe, attr)
            require(inspect.getattr_static(actual, attr) is fn and inspect.ismethod(bound)
                    and bound.__func__ is fn and bound.__self__ is probe, f'{label}/{attr}: binding mismatch')
            sig = inspect.signature(fn)
            require(tuple(sig.parameters) == HANDLER_PARAMS and all(
                p.kind == inspect.Parameter.POSITIONAL_OR_KEYWORD and p.default is inspect.Parameter.empty
                for p in sig.parameters.values()), f'{label}/{attr}: signature mismatch')
            rows[name] = [fn.__module__, fn.__qualname__, str(sig), str(inspect.signature(bound))]
        out[label] = {'engine': [actual.__module__, actual.__qualname__], 'methods': rows}
    return out


def worker(tree: Path, *, candidate: bool) -> dict:
    require(sys.flags.isolated and sys.dont_write_bytecode and sys.flags.no_site, 'worker requires -I -B -S')
    denied, permit_binding_imports = guard_worker(tree, candidate=candidate)
    sys.path.insert(0, str(tree))
    require(not (set(sys.modules) & (set(ROOT_MODULES) | {'gtn', 'gtn.rules', 'gtn.rules.atomic_catalog'})), 'worker not fresh')
    if not candidate:
        names = check_oracle_registry(importlib.import_module('atomic_registry'))
    spec = importlib.import_module('mod_spec_v2')
    if candidate:
        catalog = sys.modules.get('gtn.rules.atomic_catalog')
        require(catalog is not None and 'atomic_registry' not in sys.modules,
                'the spec must load the packaged atom names directly')
        require(Path(catalog.__file__).resolve() == tree / CATALOG, 'catalog came from outside the tested tree')
        check_explicit(catalog.ENGINE_ATOM_NAMES)
        require(type(spec.ENGINE_ATOM_OPS) is frozenset and spec.ENGINE_ATOM_OPS == frozenset(catalog.ENGINE_ATOM_NAMES),
                'the spec must expose the explicit names as a frozenset')
        names = list(catalog.ENGINE_ATOM_NAMES)
        require(not denied and not (set(sys.modules) & {module for _, module, _ in CLASSES}),
                'the candidate discovery read or imported an engine module')
    permit_binding_imports()
    validator = importlib.import_module('gtn.content.mod_validation' if candidate else 'mod_validator_v2')
    if candidate:
        require('mod_validator_v2' not in sys.modules, 'validator must not retain a root module')
        locales = sys.modules.get('gtn.content.mod_i18n')
        require(locales is not None and 'mod_i18n' not in sys.modules, 'validator must use the packaged locales')
        require(Path(locales.__file__).resolve() == tree / 'gtn/content/mod_i18n.py', 'locale source escaped tested tree')
        require(validator.normalize_locales is locales.normalize_locales, 'validator locale binding differs')
    importlib.import_module('mod_runtime_v2')
    classes = [(tag, getattr(importlib.import_module(module), cls)) for tag, module, cls in CLASSES]
    schema = {
        'count': len(spec.VALID_LOGIC_OPS), 'coreOps': sorted(spec._CORE_LOGIC_OPS),
        'engineAtoms': names, 'ops': sorted(spec.VALID_LOGIC_OPS),
        'publicAtoms': sorted(spec.PUBLIC_ATOMS), 'internalHandlers': sorted(spec.INTERNAL_HANDLERS),
        'macros': getattr(spec, 'ATOMIC_OP_MACROS', {}),
        'unregisteredAtoms': sorted(set(names) - set(spec._CORE_LOGIC_OPS)),
    }
    if not candidate:
        for key, expected in ANCHORS.items():
            require((len(schema[key]), digest(schema[key])) == expected, f'{key}: independently pinned anchor failed')
    require(sorted(spec.ENGINE_ATOM_OPS) == names, 'spec froze a different provider')
    subsets = {name: sorted(getattr(spec, name)) for name in (
        'RUNTIME_STEP_OPS', 'EXPRESSION_OPS', 'CONDITION_OPS', 'EVENT_HOOK_OPS', 'VALID_EVENT_HOOKS',
        'DUAL_STEP_AND_EXPRESSION_OPS', 'MULTI_CLASS_EXPRESSION_AND_CONDITION_OPS', 'UNCLASSIFIED_LOGIC_OPS',
    )}
    groups = {name: sorted(members) for name, members in spec.logic_op_groups().items()}
    group_names = set().union(*map(set, groups.values()), set(spec._CORE_LOGIC_OPS))
    atom_layers = spec.ATOM_LAYERS if candidate else spec.A_B_C_LAYERS
    trace = {'pin': PIN, 'schemaVocabularyOnly': schema, 'subsets': subsets,
             'firstClassification': {op: spec.logic_op_group(op) for op in sorted(group_names)},
             'fiveGroupOrder': [label for label, _ in spec.LOGIC_OP_GROUPS],
             'fiveGroupMembers': groups,
             'layerNames': [[label, sorted(members)] for label, members in atom_layers],
             'renamed': dict(spec.RENAMED_ATOMIC_OPS), 'removed': dict(spec.REMOVED_ATOMIC_OPS),
             'realModValidation': validator_cases(validator.validate_mod_v2, current_spec=candidate),
             'actualClassBindings': observe_bindings(classes, names)}
    require(not denied, f'worker attempted forbidden access: {denied!r}')
    require(not (set(sys.modules) & {'app', 'db', 'eventlet', 'flask', 'sqlite3', 'socketio',
                                    'solo_local_runner', 'story_engine', 'story_mode',
                                     'gtn.rules.story_engine', 'gtn.rules.story_mode'}),
            'unexpected hosted component loaded')
    for rel, path in input_paths(tree, candidate=candidate).items():
        if path.suffix != '.py':
            continue
        name = rel.removesuffix('.py').replace('/__init__', '').replace('/', '.')
        if name in sys.modules:
            require(Path(sys.modules[name].__file__).resolve() == path, f'{name}: imported from outside proven tree')
    return trace





def differences(a, b, path='$'):
    if type(a) is not type(b):
        return path
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return f'{path}: different keys'
        for k in sorted(a):
            if found := differences(a[k], b[k], f'{path}.{k}'):
                return found
    elif isinstance(a, list):
        if len(a) != len(b):
            return f'{path}: different lengths'
        for i, (i_a, i_b) in enumerate(zip(a, b)):
            if found := differences(i_a, i_b, f'{path}[{i}]'):
                return found
    elif a != b:
        return path
    return None


def git(oracle: Path, *args: str) -> str:
    env = dict(clean_environment(), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0')
    result = subprocess.run(['git', '--no-optional-locks', '-C', str(oracle), *args], env=env, cwd=HERE,
                            stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', timeout=8, check=True)
    return result.stdout.strip()


def verify_oracle(oracle: Path) -> None:
    require(oracle != CANDIDATE and not oracle.is_relative_to(CANDIDATE)
            and not CANDIDATE.is_relative_to(oracle), 'oracle and candidate must be separate trees')
    require(git(oracle, 'rev-parse', 'HEAD') == PIN, 'oracle HEAD does not match the independent reference')
    require(not git(oracle, 'status', '--porcelain', '--untracked-files=all'), 'oracle must remain clean')


def launch(tree: Path, arm: str) -> dict:
    result = subprocess.run([sys.executable, '-I', '-B', '-S', '-X', 'utf8', str(Path(__file__).resolve()),
                             '--worker', arm, '--tree', str(tree)], cwd=HERE, env=clean_environment(),
                            stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', timeout=13)
    require(result.returncode == 0, f'{arm} worker exited {result.returncode}\n{result.stderr}')
    require(not result.stderr, f'{arm} worker did not exit quietly: {result.stderr}')
    return json.loads(result.stdout)


def expected_candidate_trace(oracle_trace: dict) -> dict:
    trace = deepcopy(oracle_trace)
    name = RETIRED_PRIVATE_ATOM
    # Formal Logic now calls the same equipment placement function as the engine.
    # Keep its existing public removal diagnostic and all authored logic vocabulary.
    for key in ('coreOps', 'engineAtoms', 'internalHandlers'):
        trace['schemaVocabularyOnly'][key].remove(name)
    group = trace['firstClassification'].pop(name)
    trace['fiveGroupMembers'][group].remove(name)
    dict(trace['layerNames'])['内部处理器（保留实现，数据写不出来）'].remove(name)
    for bindings in trace['actualClassBindings'].values():
        del bindings['methods'][name]
    return trace


def compare(oracle: Path) -> dict:
    verify_oracle(oracle)
    old_inputs = input_revisions(oracle, candidate=False)
    new_inputs = input_revisions(CANDIDATE, candidate=True)
    traces = {}
    for arm in ('A1', 'A2'):
        traces[arm] = launch(oracle, arm)
        require(digest(traces[arm]) == FROZEN_TRACE, f'{arm} diverged from the independent 46-name oracle')
    expected = expected_candidate_trace(traces['A1'])
    expected_names = tuple(expected['schemaVocabularyOnly']['engineAtoms'])
    literal = catalog_literals((CANDIDATE / CATALOG).read_text(encoding='utf-8'), expected_names)
    negative = compare_mutants(literal)
    traces['B'] = launch(CANDIDATE, 'B')
    actual = traces['B']
    mismatch = differences(expected, actual)
    require(mismatch is None, f'expected candidate vs B differs at {mismatch}')
    verify_oracle(oracle)
    require(old_inputs == input_revisions(oracle, candidate=False)
            and new_inputs == input_revisions(CANDIDATE, candidate=True), 'inputs changed during comparison')
    return {
        'frozenSource': PIN,
        'oracleSourceSetSha256': digest(old_inputs),
        'candidateSourceSetSha256': digest(new_inputs),
        'candidateRuntimeFiles': {name: new_inputs[name] for name in RUNTIME_FILES},
        'armTraceSha256': {arm: digest(trace) for arm, trace in traces.items()},
        'counts': {name: len(actual['schemaVocabularyOnly'][name]) for name in ANCHORS},
        'retiredPrivateHandler': RETIRED_PRIVATE_ATOM,
        'validationCases': len(actual['realModValidation']),
        'validatorAccepted': sum(row['ok'] for row in actual['realModValidation'].values()),
        'concreteBindings': sum(len(row['methods']) for row in actual['actualClassBindings'].values()),
        'strictCatalogMutations': negative,
        'candidateDiscoveryWithoutEngineSources': True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle', type=Path, default=CANDIDATE.parent / 'GTN-audit-source')
    parser.add_argument('--worker', choices=('A1', 'A2', 'B'), help=argparse.SUPPRESS)
    parser.add_argument('--tree', type=Path, help=argparse.SUPPRESS)
    opts = parser.parse_args()
    if not (sys.flags.isolated and sys.dont_write_bytecode):
        parser.error('run with Python -I -B')
    if bool(opts.worker) != bool(opts.tree):
        parser.error('incomplete internal worker invocation')
    if opts.worker:
        trace = worker(opts.tree.resolve(strict=True), candidate=opts.worker == 'B')
        print(canonical(trace))
    else:
        print(json.dumps(compare(opts.oracle.resolve(strict=True)), ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
