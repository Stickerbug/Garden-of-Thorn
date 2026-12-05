"""Compare the shared outgoing attack-hit scaling against the fixed rules.

The default A/B checks the unchanged T79 manifest and the original exact
parity contract. --current checks this checkout's approved rules, and
--source-check checks wiring without importing the engine.
"""
from __future__ import annotations

import argparse
import ast
import copy
from contextlib import ExitStack, redirect_stdout
from functools import wraps
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
NEXT = HERE.parents[2]
ORACLE = NEXT.parent / 'GTN-audit-source'
PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
GOLD = HERE / 'oracle-digests.json'
ENTRIES = (('game_engine.py', 'GameEngine'), ('game_engine_2v2.py', 'GameEngine2v2'))


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


SCALING = 'scale_outgoing_attack_hit_after_power'
FROZEN_SLICE = '2bdde5fccf7ecf0e2c726a9a84cab182b7cc0cce7fb65eda3c4c31090e7bae2b'


def source_check() -> dict:
    """Verify the frozen scaling kernel and its position in both hit loops."""
    path = NEXT / 'gtn' / 'rules' / 'attack_damage.py'
    module = ast.parse(path.read_text(encoding='utf-8-sig'), path.name)
    helper, = (n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == SCALING)
    assert [a.arg for a in helper.args.args] == ['engine', 'dmg', 'attacker_id']
    scope = helper.body[1:] if ast.get_docstring(helper) is not None else helper.body
    assert isinstance(scope[-1], ast.Return) and ast.unparse(scope[-1].value) == 'dmg'

    class InlineEngine(ast.NodeTransformer):
        def visit_Name(self, node):
            if node.id == 'engine':
                node.id = 'self'
            return node

    lifted = [InlineEngine().visit(copy.deepcopy(n)) for n in scope[:-1]]
    helper_digest = hash_text('\n'.join(ast.dump(n, include_attributes=False) for n in lifted))
    assert helper_digest == FROZEN_SLICE, 'shared formula is not the task-79 slice'
    driver, = (n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == '_resolve_attack')
    scaling, = (n for n in ast.walk(driver) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name) and n.func.id == SCALING)
    settlement, = (n for n in ast.walk(driver) if isinstance(n, ast.Call)
                   and isinstance(n.func, ast.Name) and n.func.id == 'settle_attack_hit')
    assert ast.unparse(scaling) == f'{SCALING}(engine, dmg, attacker_id)'
    assert scaling.lineno < settlement.lineno
    verified = {}
    for filename, class_name in ENTRIES:
        module = ast.parse((NEXT / filename).read_text(encoding='utf-8'))
        cls, = (n for n in module.body if isinstance(n, ast.ClassDef) and n.name == class_name)
        methods = {node.name: node for node in cls.body if isinstance(node, ast.FunctionDef)}
        if class_name == 'GameEngine2v2':
            assert [ast.unparse(base) for base in cls.bases] == ['GameEngine']
            assert 'deal_attack_damage' not in methods
            policy = methods['_normalize_damage_target']
            guard, = (n for n in ast.walk(policy) if isinstance(n, ast.Call)
                      and ast.unparse(n.func) == 'self._is_valid_player_id')
            verified[filename] = {'entry_line': verified['game_engine.py']['entry_line'],
                                  'target_policy_line': guard.lineno}
            continue
        method = methods['deal_attack_damage']
        target, = (n for n in ast.walk(method) if isinstance(n, ast.Call)
                   and ast.unparse(n.func) == 'self._normalize_damage_target')
        call, = (n for n in ast.walk(method) if isinstance(n, ast.Call)
                 and ast.unparse(n.func) == 'deal_attack_damage')
        assert target.lineno < call.lineno
        verified[filename] = {'entry_line': call.lineno}
    return {'frozen_formula_sha256': helper_digest, 'entrypoints': verified,
            'scaling_line': scaling.lineno, 'settlement_line': settlement.lineno}


def dependencies():
    sys.path.insert(0, str(NEXT / 'tests' / 'compat' / 'rules'))
    from compare import check_oracle, digest, first_difference, git, install_readonly_audit, safe_env
    from scenarios import Trace, canonical, encoded, target
    return SimpleNamespace(**locals())


def guard_packages(tree: Path, dep, *, frozen: bool) -> None:
    tracked = set(dep.git(tree, 'ls-files', '--', 'mods').splitlines())
    packages = [p for p in (tree / 'mods').iterdir() if p.name.endswith(('.gtnmod', '.json'))]
    if not packages or any(p.is_symlink() or not p.is_file() or p.relative_to(tree).as_posix() not in tracked
                           for p in packages):
        raise RuntimeError('refusing Mod packages outside the pinned tracked inputs: ' + str(tree))
    if frozen and dep.git(tree, 'diff', PIN, '--name-only', '--', 'mods'):
        raise RuntimeError('refusing Mod packages which differ from the pinned inputs: ' + str(tree))


def equipment_defs(trace, stack) -> dict[str, str]:
    import mod_spec_v2

    # The frozen oracle uses its original fixture. Current rules declare
    # the same bonuses and blocking criteria on otherwise inert equipment.
    outgoing = {'dizzy': {'percent': 50}, 'cutter': {'flat': 2}}
    supports_projection = 'block_attack' in getattr(mod_spec_v2, 'WHILE_EQUIPPED_FIELDS', ())
    defs = {}
    ids = {}
    for name, flags in (('dizzy', set()), ('cutter', set()), ('corrupt', {'corruption_source'}),
                        ('plank', {'blocks_cheap_attacks'}), ('ordinary', set())):
        key = 'audit_damage:' + name
        ids[name] = key
        projection = {}
        if supports_projection:
            if name in outgoing:
                projection['outgoing_damage'] = outgoing[name]
            if name == 'plank':
                flags = set()
                projection['while_equipped'] = {'block_attack': {'card_type': 'thorn', 'max_paid_e': 1}}
        events = {'on_equipment_projection': projection} if projection else {}
        defs[key] = trace.cards.CardDef(key, name, name, 1, 0, 'root', 1, 'test', '', '', flags=flags,
                                       v2_events=events)
    key = ids['cheap'] = 'audit_damage:cheap'
    defs[key] = trace.cards.CardDef(key, 'cheap', 'cheap', 1, 0, 'thorn', 1, 'test', '', '', damage=3)
    stack.enter_context(patch.dict(trace.cards.CARD_DEFS, defs))
    return ids


def equip(trace, engine, card_id: str, owner: int, target: int, *, corruption: bool = False):
    module = sys.modules[trace.duel.__module__]
    eq = module.EquipmentInstance(trace.card(card_id), owner)
    eq.effect_target = target
    eq.corruption_active = corruption
    engine.players[owner].equipment.append(eq)
    return eq


def observed_state(engine) -> dict:
    stash = getattr(engine, '_deferred_attack_hits', None)
    if isinstance(stash, dict):
        stash = dict(stash)
        if stash.get('source_card') is not None:
            stash['source_card'] = stash['source_card'].to_dict()
    return {'damage_stash': stash,
            'retaliation_source': dict(getattr(engine, '_last_attacker', {})),
            'defer_depth': engine._game_over_defer_depth,
            'positive_hits': list(engine._last_positive_damage_hits),
            'turn_index': getattr(engine, 'turn_index', None),
            'hp': [p.health for p in engine.players],
            'multiplier': [p.damage_multiplier for p in engine.players],
            'puppeteer': [p.custom_vars.get('void_puppeteer_damage_multiplier') for p in engine.players],
            'out': [p.achievement_total_damage_output for p in engine.players],
            'taken': [p.total_damage_taken for p in engine.players],
            'dealt': [p.total_damage_dealt for p in engine.players]}


def tap(stack, trace, engine):
    # Only observe the actual action engine. Trace takes separate, isolated audience copies.
    funcs = {
        '_consume_action_work': ('work', lambda a, k: [*a]),
        '_apply_corruption_multiplier_to_damage': ('corrupt', lambda a, k: [a[0], k.get('log', True)]),
        '_apply_damage_dealt_equipment_multiplier': ('equipment', lambda a, k: [a[0], a[1]]),
        '_run_v2_damage_modifiers': ('v2-damage', lambda a, k: [a[0]['source_player'], a[0]['target_player'], a[1]]),
        '_hel_apply_lucky_crit_to_damage': ('crit', lambda a, k: [a[0], a[1]]),
        '_apply_attack_damage_halving': ('halve', lambda a, k: [*a]),
        '_effective_armor': ('armor', lambda a, k: [a[0]]),
        '_set_nazar_status_value': ('nazar', lambda a, k: [*a]),
        '_apply_universal_damage_shields': ('shield', lambda a, k: [*a]),
        '_record_achievement_damage_output': ('achievement', lambda a, k: [*a]),
        '_record_damage': ('damage-record', lambda a, k: [*a, dict(k)]),
        '_run_v2_after_damage_hooks': ('after-damage', lambda a, k: [a[0]['target_player'], a[1]]),
        '_check_yggdrasil': ('yggdrasil', lambda a, k: [*a]),
        '_check_game_over': ('game-over', lambda a, k: []),
        '_on_player_death': ('death', lambda a, k: [*a]),
    }

    def wrap(original, label, project):
        @wraps(original)
        def observed(self, *args, **kwargs):
            if self is not engine:
                return original(self, *args, **kwargs)
            readback = [self.players[0].damage_multiplier, self._game_over_defer_depth]
            params = project(args, kwargs)
            trace.events.append(['damage-order', label, 'enter', params, readback])
            result = original(self, *args, **kwargs)
            trace.events.append(['damage-order', label, 'exit', result])
            return result
        return observed

    cls = type(engine)
    for name, (label, project) in funcs.items():
        original = getattr(cls, name, None)
        if original is not None:
            stack.enter_context(patch.object(cls, name, wrap(original, label, project)))


def take(dep, trace, name, engine, fn, *, elapsed=250):
    result = trace.step(name, fn, engine, elapsed=elapsed)
    f = trace.frames[-1]
    before = trace.consume()
    assert not any(before.values()), before
    f['damage_observation'] = dep.canonical(observed_state(engine))
    after = trace.consume()
    assert not any(after.values()), after
    return result


def stage(trace, label: str, edge: str = 'enter') -> list:
    return [e for e in trace.frames[-1]['tape']['events'] if e[:3] == ['damage-order', label, edge]]


def case(dep, trace, cls, ids, note, metrics, *, shared_settlement: bool):
    team = cls is trace.teams
    legacy_team_achievement = team and not shared_settlement
    resumable_hits = hasattr(cls, '_finish_attack_hit')
    mode, victim = ('2v2', 2) if team else ('1v1', 1)
    name = mode + ' ' + note
    e = trace.arena(cls)
    actor, target = e.players[0], e.players[victim]
    card = trace.card('Sand' if note == 'sand' else 'Basic')
    with ExitStack() as stack:
        if note == 'pause':
            original = cls._run_v2_damage_modifiers

            @wraps(original)
            def pause_once(self, context, amount):
                result = original(self, context, amount)
                if self is e and self.pending_v2_ui is None and not state['paused']:
                    state['paused'] = True
                    self._store_v2_ui_pause({
                        'request_id': 'audit-damage-ui', 'target_player': victim,
                        'component': {'id': 'audit-damage-ui', 'type': 'confirm', 'title': 'Continue?',
                                      'controls': [], 'buttons': [{'id': 'ok', 'role': 'confirm', 'text': 'OK'}]},
                        'context': {'source_player': victim, 'target_player': victim},
                    })
                return result

            state = {'paused': False}
            stack.enter_context(patch.object(cls, '_run_v2_damage_modifiers', pause_once))
        tap(stack, trace, e)

        def attack(amount, hits=1, source=card, attacker_id=0):
            return e.deal_attack_damage(victim, amount, hits, attacker_id=attacker_id, source_card=source)

        def step(label, fn, elapsed=250):
            setup = trace.consume()
            value = take(dep, trace, name + ':' + label, e, fn, elapsed=elapsed)
            trace.frames[-1]['setup_tape'] = setup
            return value

        if note == 'sand':
            e.response_pacing = True
            card.power_value, card.fission_level = 6, 3
            target.armor = 2
            e._set_nazar_status_value(victim, 3)
            actor.hand = [card]
            choice = dep.target(victim)
            play = (lambda: e.play_card(0, card.instance_id, victim, choice)) if team else (
                lambda: e.play_card(0, card.instance_id, choice))
            assert step('play', play)['needs_response'] and e.pending_response['forced_wait']
            assert target.health == 100
            result = step('forced at +2000ms', e.resolve_forced_response, 2000)
            assert result['success'] and target.health == 99 and e._nazar_status_value(victim) == 3
            metrics[name] = {'hp': target.health, 'nazar': e._nazar_status_value(victim)}
        elif note == 'scale':
            card.power_value = 2
            actor.damage_multiplier = 1.25
            actor.custom_vars['void_puppeteer_damage_multiplier'] = 1.3
            target.armor = 2
            e._set_nazar_status_value(victim, 1)
            equip(trace, e, ids['corrupt'], victim, victim, corruption=True)
            equip(trace, e, ids['dizzy'], victim, 0)
            equip(trace, e, ids['cutter'], 0, 0)
            dealt = step('two hits', lambda: attack(3, 2))
            assert [row[3] for row in stage(trace, 'corrupt')] == [[10, False], [4, False]]
            assert [row[4][0] for row in stage(trace, 'corrupt')] == [1.0, 1.0]
            assert [row[3][0] for row in stage(trace, 'equipment')] == [15, 6]
            assert [row[3][-1] for row in stage(trace, 'v2-damage')] == [25, 11]
            assert (dealt, target.health, e._nazar_status_value(victim)) == (23, 77, 0)
            assert actor.custom_vars['void_puppeteer_damage_multiplier'] == 1.3
            assert actor.achievement_total_damage_output == (23 if legacy_team_achievement else 36)
            metrics[name] = {'v2': [25, 11], 'dealt': dealt, 'hp': target.health,
                             'achievement': actor.achievement_total_damage_output}
        elif note == 'dodge':
            target.dodge, card.power_value, actor.damage_multiplier = 1, 2, 1.25
            dealt = step('first missed', lambda: attack(3, 2))
            assert [row[3][-1] for row in stage(trace, 'v2-damage')] == [4]
            assert (dealt, target.health, target.dodge, actor.damage_multiplier) == (4, 96, 0, 1.0)
            assert target.achievement_dodge_damage_prevented == (3 if legacy_team_achievement else 7)
            assert actor.achievement_total_damage_output == (4 if legacy_team_achievement else 11)
            metrics[name] = {'dealt': dealt, 'dodge_prevented': target.achievement_dodge_damage_prevented,
                             'achievement': actor.achievement_total_damage_output}
        elif note == 'plank':
            card = trace.card(ids['cheap'])
            card.power_value, actor.damage_multiplier = 2, 1.25
            equip(trace, e, ids['plank'], victim, victim)
            dealt = step('block after scale', lambda: attack(3, source=card))
            assert [row[3] for row in stage(trace, 'equipment', 'exit')] == [7]
            assert [row[3][-1] for row in stage(trace, 'v2-damage')] == [0]
            assert (dealt, target.health, actor.damage_multiplier) == (0, 100, 1.0)
            assert actor.achievement_total_damage_output == (0 if legacy_team_achievement else 7)
            metrics[name] = {'dealt': dealt, 'achievement': actor.achievement_total_damage_output}
        elif note == 'reality6':
            e.reality_events.add(6)
            e.reality_vars['titan_damage_multiplier'] = 2.0
            dealt = step('explicit attacker', lambda: attack(3))
            assert dealt == (3 if team and not resumable_hits else 6)
            metrics[name] = {'dealt': dealt}
        elif note == 'budget':
            try:
                from gtn.infrastructure.runtime_budget import ActionWorkBudgetExceeded
            except ImportError:  # the frozen oracle tree keeps the declaration at the root
                ActionWorkBudgetExceeded = importlib.import_module(
                    'runtime_budget').ActionWorkBudgetExceeded

            def bounded():
                e._begin_action_work_budget(4)
                try:
                    try:
                        result = {'dealt': attack(5, 3)}
                    except ActionWorkBudgetExceeded as exc:
                        result = {'error_type': type(exc).__name__, 'error': str(exc)}
                    result['remaining'] = e._action_work_budget_remaining
                finally:
                    result_used = e._end_action_work_budget()
                return {**result, 'used': result_used}

            result = step('three hits, budget 4', bounded)
            if team:
                assert result == {'dealt': 15, 'remaining': 4, 'used': 0} and target.health == 85
            else:
                assert result == {'error_type': 'ActionWorkBudgetExceeded',
                                  'error': 'isolated action work budget exceeded',
                                  'remaining': -4, 'used': 8} and target.health == 95
            metrics[name] = result
        elif note == 'pause':
            card.power_value, actor.damage_multiplier = 2, 1.25
            dealt = step('pause before hp', lambda: attack(5, 2))
            assert dealt == 0 and target.health == 100 and actor.damage_multiplier == 1.0
            assert [row[3][-1] for row in stage(trace, 'v2-damage')] == [9]
            had_stash = bool(getattr(e, '_deferred_attack_hits', None))
            assert had_stash == (resumable_hits or not team)
            assert e.pending_v2_ui is not None
            result = step('real confirm handler', lambda: e.handle_v2_ui_response(
                victim, 'audit-damage-ui', {'button': 'ok', 'values': {}}))
            assert result['success'] and e.pending_v2_ui is None
            if resumable_hits:
                assert target.health == 86
                assert [row[3][-1] for row in stage(trace, 'v2-damage')] == [5]
            else:
                assert target.health == (100 if team else 88)
            metrics[name] = {'hp_after_confirm': target.health, 'had_stash': had_stash}
        elif note == 'death':
            target.health = 4
            eq = equip(trace, e, ids['ordinary'], victim, victim)
            dealt = step('lethal with equipment', lambda: attack(5, 2))
            assert dealt == 5 and target.health <= 0 and e._game_over_defer_depth == 0
            if team:
                assert eq not in target.equipment and not e.game_over and stage(trace, 'death')
            else:
                assert e.game_over and e.winner == 0
            metrics[name] = {'dealt': dealt, 'ended': e.game_over, 'equipment_remains': eq in target.equipment}
        elif note == 'blood-shield':
            target.health, target.blood_shield = 6, 5
            dealt = step('record raw but clamp health', lambda: attack(8))
            assert (dealt, target.total_damage_taken, target.health) == (8, 8, 5)
            metrics[name] = {'dealt': dealt, 'health_lost': 1, 'raw_taken': target.total_damage_taken}
        else:
            raise AssertionError(note)


def worker(tree: Path, dep) -> None:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    shared_settlement = (tree / 'gtn/rules/attack_damage.py').is_file()
    dep.install_readonly_audit()
    with redirect_stdout(sys.stderr), ExitStack() as stack:
        trace = dep.Trace(stack)
        if (tree / 'gtn/rules/pending_card_effects.py').is_file():
            from gtn.rules import pending_card_effects as pending
        else:
            import engine_runtime_support as pending
        # Make response queue and window identifiers deterministic.
        stack.enter_context(patch.object(pending, 'uuid', SimpleNamespace(uuid4=trace.uuid4)))
        ids = equipment_defs(trace, stack)
        metrics = {}
        for cls in (trace.duel, trace.teams):
            for note in ('sand', 'scale', 'dodge', 'plank', 'reality6', 'budget', 'pause', 'death'):
                case(dep, trace, cls, ids, note, metrics, shared_settlement=shared_settlement)
        case(dep, trace, trace.teams, ids, 'blood-shield', metrics, shared_settlement=shared_settlement)
    print(dep.encoded({'bootstrap': trace.bootstrap, 'metrics': metrics, 'steps': trace.frames}))


def child(tree: Path, dep, *, frozen: bool = True) -> dict:
    guard_packages(tree, dep, frozen=frozen)
    r = subprocess.run((sys.executable, '-s', '-B', str(Path(__file__).resolve()), '--worker', str(tree)),
                       cwd=tree, env=dep.safe_env(), encoding='utf-8', capture_output=True,
                       timeout=4, check=False)
    if r.returncode:
        raise RuntimeError(f'{tree.name} damage worker exit {r.returncode}:\n{r.stderr[-8000:]}')
    return json.loads(r.stdout)


def manifest(data, dep) -> dict:
    return {'oracle': PIN, 'cases': len(data['metrics']), 'steps': len(data['steps']),
            'metrics': data['metrics'], 'sha256': dep.digest(data),
            'action_events': sum(len(f['tape']['events']) for f in data['steps']),
            'rng_calls': sum(len(f['tape']['rng']) for f in data['steps']),
            'clock_calls': sum(len(f['tape']['clock']) for f in data['steps']),
            'step_sha256': {f['step']: dep.digest(f) for f in data['steps']}}


def assert_same(expected, actual, dep, arms):
    if dep.encoded(expected) == dep.encoded(actual):
        return
    where, old, new = dep.first_difference(expected, actual)
    raise AssertionError(f'{arms} disagree at {where}: {dep.encoded(old)[:500]} != {dep.encoded(new)[:500]}')


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    choices = cli.add_mutually_exclusive_group()
    choices.add_argument('--source-check', action='store_true', help='verify the scaling kernel and its call sites')
    choices.add_argument('--current', action='store_true', help='check scenarios against current rules and tracked packs')
    choices.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = cli.parse_args()
    if args.source_check:
        print(json.dumps(source_check(), ensure_ascii=False, sort_keys=True, indent=2))
        return
    dep = dependencies()
    if args.worker:
        worker(args.worker.resolve(), dep)
        return
    if args.current:
        current = child(NEXT, dep, frozen=False)
        print(dep.encoded({'cases': len(current['metrics']), 'steps': len(current['steps'])}), flush=True)
        return
    dep.check_oracle(ORACLE)
    fixed = child(ORACLE, dep)
    gold = manifest(fixed, dep)
    assert_same(json.loads(GOLD.read_text(encoding='utf-8')), gold, dep, 'frozen manifest/fixed oracle')
    assert_same(fixed, child(NEXT, dep), dep, 'oracle/candidate')
    visible = ('oracle', 'cases', 'steps', 'action_events', 'clock_calls', 'rng_calls', 'sha256')
    print(dep.encoded({k: gold[k] for k in visible}), flush=True)


if __name__ == '__main__':
    main()
