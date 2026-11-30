"""Fixed-oracle prediction-copy differential; structural work only, no timings."""
from __future__ import annotations

import ast
from collections import Counter, deque
from contextlib import ExitStack, redirect_stdout
import copy
import inspect
import json
from pathlib import Path
import pickle
import random
import subprocess
import sys
import textwrap
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
NEXT = HERE.parents[2]
ORACLE = NEXT.parent / 'GTN-audit-source'
MAX_ROWS = 4096  # Probe admission bound, not the live log policy.
REPEAT_LOG = '玩家1使用轻，玩家2受到2D×2（H=30→28→26）'

sys.path.insert(0, str(HERE.parent / 'rules'))
from compare import PIN, install_readonly_audit, safe_env
sys.path.pop(0)


class TaggedLog(list):
    pass


class TaggedLine(str):
    pass


def eligible(attr, value, memo):
    return (attr == 'log' and type(memo) is dict and type(value) is list
            and len(value) <= MAX_ROWS and id(value) not in memo
            and all(type(row) is str and id(row) not in memo for row in value))


def make_trial(method, stats):
    """Replace one call expression in memory, not the class or file on disk."""
    def dispatch(attr, value, memo):
        if not eligible(attr, value, memo):
            if attr == 'log':
                stats['fallbacks'] += 1
            return copy.deepcopy(value, memo)
        clone_log = value.copy()
        memo[id(value)] = clone_log
        # Match this CPython deepcopy protocol, including visible memo bookkeeping.
        copy._keep_alive(value, memo)
        stats['accepted'] += 1
        stats['rows'] += len(value)
        return clone_log

    source, first_line = inspect.getsourcelines(method)
    tree = ast.parse(textwrap.dedent(''.join(source)))
    target = ast.parse('copy.deepcopy(value, memo)', mode='eval').body
    calls = [n for n in ast.walk(tree) if ast.dump(n) == ast.dump(target)]
    if len(calls) != 1 or not hasattr(copy, '_keep_alive'):
        raise AssertionError('unexpected oracle copy method or Python copy implementation')
    call, = calls
    call.func = ast.Name(id='_probe_dispatch', ctx=ast.Load())
    call.args.insert(0, ast.Name(id='attr', ctx=ast.Load()))
    ast.increment_lineno(ast.fix_missing_locations(tree), first_line - 1)
    code = compile(tree, method.__code__.co_filename, 'exec')
    namespace = {**method.__globals__, '_probe_dispatch': dispatch}
    exec(code, namespace)  # Compiles only the pinned upstream __deepcopy__ method.
    return namespace[method.__name__]


def snapshot(*objects):
    # Test-owned objects only: serialize to memory, never read or unpickle a save.
    return pickle.dumps(objects, protocol=pickle.HIGHEST_PROTOCOL)


def check_clone(check, live, clone):
    check.assertIs(type(clone), type(live))
    check.assertIsNot(clone.players, live.players)
    for attr in live.DEEPCOPY_SHARED_ATTRS:
        check.assertIs(getattr(clone, attr), getattr(live, attr), attr)
    for src, dst in zip(live.players, clone.players, strict=True):
        check.assertIsNot(dst, src)
        if hasattr(src, '_infinite_engine'):
            check.assertIs(src._infinite_engine, live)
            check.assertIs(dst._infinite_engine, clone)
        for attr in ('_enter_hand_callback', '_draw_callback', '_heal_callback', '_magic_gain_callback'):
            cb = getattr(dst, attr)
            check.assertIs(cb.__self__, clone, attr)
            check.assertIs(cb.__func__, getattr(src, attr).__func__, attr)


def graph_contract(check, engine_type, mode, cards, solo):
    live = engine_type()
    solo._apply_loadout(live, solo.initialize.v2_loadout)
    live.allowed_card_ids = set(solo.initialize.allowed_card_ids)
    card = cards.CardInstance('Basic')
    check.assertIs(card.card_def, cards.CARD_DEFS['Basic'])
    live.players[0].hand = [card]
    node = {'card': card, 'queue': ['status']}
    node['cycle'] = node
    card.custom_vars['node'] = node
    live.players[0].custom_vars['node'] = node
    live.pending_response = {'node': node}
    live.pending_choice = {'node': node}
    live.pending_v2_ui = {'node': node}
    chunk = [{'immutable_by_convention': ['history']}]
    live._solo_undo_stack = deque(chunk, maxlen=100)
    live._solo_redo_stack = deque(chunk, maxlen=100)
    logs = [f'离线夹具历史行 {i}' for i in range(MAX_ROWS if mode == 'at-bound' else 2)]
    memo = {}
    if mode == 'at-bound':
        logs[-1] = REPEAT_LOG
    elif mode == 'over-bound':
        logs *= MAX_ROWS // 2 + 1
    elif mode == 'empty':
        logs.clear()
    elif mode == 'typed-list':
        logs = TaggedLog(logs)
        logs.note = ['list-subclass']
    elif mode == 'typed-row':
        line = TaggedLine(logs[-1])
        line.note = ['str-subclass']
        logs[-1] = line
    elif mode == 'mutable-row':
        logs.append(node)
    elif mode == 'memo-log':
        memo[id(logs)] = ['preseeded list']
    elif mode == 'memo-row':
        memo[id(logs[-1])] = 'preseeded row'
    if mode == 'early-alias':
        del live.log
        live._probe_early_log_alias = logs  # Copy list before the loop reaches log.
    live.log = logs
    live._probe_late_log_alias = live.log
    live._log_compaction_floor, live._log_rewrite_generation = 1, 7
    clone = copy.deepcopy(live, memo)
    check_clone(check, live, clone)
    check.assertIs(memo[id(live)], clone)
    check.assertIs(memo[id(logs)], clone.log)
    check.assertIs(clone._probe_late_log_alias, clone.log)
    check.assertIsNot(clone.log, live.log)
    check.assertIs(type(clone.log), type(live.log))
    if mode == 'early-alias':
        check.assertIs(clone._probe_early_log_alias, clone.log)
    check.assertEqual((clone._log_compaction_floor, clone._log_rewrite_generation), (1, 7))
    for attr in ('_solo_undo_stack', '_solo_redo_stack'):
        check.assertIsNot(getattr(clone, attr), getattr(live, attr))
        check.assertEqual(getattr(clone, attr).maxlen, 100)
        check.assertIs(getattr(clone, attr)[0], chunk[0])
    cloned_card, = clone.players[0].hand
    cloned_node = cloned_card.custom_vars['node']
    check.assertIsNot(cloned_card, card)
    check.assertIs(cloned_card.card_def, card.card_def)
    check.assertIsNot(cloned_node, node)
    for attrs in (clone.players[0].custom_vars, clone.pending_response, clone.pending_choice, clone.pending_v2_ui):
        check.assertIs(attrs['node'], cloned_node)
    check.assertIs(cloned_node['card'], cloned_card)
    check.assertIs(cloned_node['cycle'], cloned_node)
    check.assertIsNot(cloned_node['queue'], node['queue'])
    if mode == 'mutable-row':
        check.assertIs(clone.log[-1], cloned_node)
    if mode in ('typed-row', 'typed-list'):
        before, after = ((live.log[-1], clone.log[-1]) if mode == 'typed-row' else (live.log, clone.log))
        check.assertIs(type(after), type(before))
        check.assertEqual(after.note, before.note)
        check.assertIsNot(after.note, before.note)
    if mode != 'memo-log':
        check.assertEqual(sum(obj is logs for obj in memo[id(memo)]), 1)
    log_values = [row if type(row) is str else type(row).__name__ for row in clone.log]
    if mode == 'at-bound':
        visible = len(live.players) == 4
        if visible:
            clone._mark_log_visible()
        clone.log_msg(REPEAT_LOG)
        check.assertEqual(len(clone.log), MAX_ROWS + int(visible))
        check.assertEqual(clone._log_rewrite_generation, 7 + int(not visible))
        check.assertEqual((len(live.log), live.log[-1], live._log_rewrite_generation), (MAX_ROWS, REPEAT_LOG, 7))
        log_values.extend([clone.log[-1], str(clone._log_rewrite_generation)])
    clone.log.append('only clone')
    cloned_node['queue'].append('only clone')
    check.assertNotIn('only clone', (row for row in live.log if type(row) is str))
    check.assertEqual(node['queue'], ['status'])
    return log_values


def predict(check, engine_type, actor, target, cards, solo, *, response=False, hide_pending=False):
    live = engine_type()
    solo._apply_loadout(live, solo.initialize.v2_loadout)
    live.allowed_card_ids = set(solo.initialize.allowed_card_ids)
    live.phase, live.current_player, live.round_num = 'action', actor, 2
    for player in live.players:
        player.health = player.max_health = player.base_max_health = 100
        player.elixir = player.magic = 30
    attack = cards.CardInstance('Basic')
    live.players[actor].hand = [attack]
    live.log = [f'合成预测历史 {i}' for i in range(1200)]
    live._mark_log_visible()
    choice = dict.fromkeys(('target_player', 'target_player_id', 'target_id'), target)
    if response:
        bubble = cards.CardInstance('Bubble')
        live.players[target].hand = [bubble]
        result = live.play_card(actor, attack.instance_id, target, choice)
        check.assertTrue(result.get('needs_response'), result)
        # Duplicate shapes deliberately preserve branch count, including the overwrite.
        options = [bubble, {'instance_id': str(bubble.instance_id)}, {'instance_id': 'not-a-number'}]
        run = lambda: live.build_response_damage_prediction(target, options)
    else:
        if hide_pending:
            live.pending_response = live.pending_choice = live.pending_v2_ui = {'old': [attack]}
        run = lambda: live.simulate_card_play_prediction(actor, attack.instance_id, choice)
    before = snapshot(live, cards.CARD_DEFS, choice)
    rng_state, next_id = random.getstate(), cards._next_instance_id
    tape = []
    with ExitStack() as stack:
        def tap(name):
            original = getattr(random._inst, name)
            def captured(*args):
                result = original(*args)
                tape.append([name, list(args), result])
                return result
            return captured
        for primitive in ('random', 'getrandbits'):
            wrapped = tap(primitive)
            stack.enter_context(patch.object(random._inst, primitive, wrapped))
            stack.enter_context(patch.object(random, primitive, wrapped))
        predicted = run()
    check.assertTrue(before == snapshot(live, cards.CARD_DEFS, choice), 'prediction mutated live state or definitions')
    check.assertEqual((random.getstate(), cards._next_instance_id, tape), (rng_state, next_id, []))
    if response:
        check.assertEqual(predicted['no_counter']['total'], 8)
        check.assertEqual(predicted['counters'][str(bubble.instance_id)]['after']['total'], 0)
        check.assertIn('outcome', predicted['no_counter'])
    else:
        check.assertTrue(predicted.get('ok') and predicted.get('played'), predicted)
        check.assertEqual(predicted['players'][str(target)]['damage_parts'], [8])
    return predicted


def worker():
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(ORACLE), str(NEXT / 'tests')]
    install_readonly_audit()
    with redirect_stdout(sys.stderr), ExitStack() as stack:
        import cards
        import game_engine
        import game_engine_2v2
        import game_engine_urf
        import mod_loader
        import solo_local_runner as solo
        from compat.prediction.scenario import load_shipped_rules, sand_prediction_trace
        for mod in (game_engine, game_engine_2v2, game_engine_urf, cards, solo, mod_loader):
            if Path(mod.__file__).resolve().parent != ORACLE:
                raise AssertionError(f'unexpected oracle import {mod.__file__}')
        load_shipped_rules(stack)
        check = unittest.TestCase()
        base, team, urf = game_engine.GameEngine, game_engine_2v2.GameEngine2v2, game_engine_urf.GameEngineInfiniteFire
        incumbent = base.__deepcopy__
        graph_cases = ('at-bound', 'over-bound', 'empty', 'typed-list', 'typed-row', 'mutable-row',
                       'early-alias', 'memo-log', 'memo-row')

        def trace(trial):
            calls, stats = Counter(), Counter()
            method = make_trial(incumbent, stats) if trial else incumbent
            def observed(live, memo):
                clone = method(live, memo)
                calls['clones'] += 1
                calls['source_rows'] += len(live.log)
                check_clone(check, live, clone)
                return clone
            cards._next_instance_id = 100
            random.seed(410662)
            with patch.object(base, '__deepcopy__', observed), patch.object(time, 'time', return_value=1700000000):
                graphs = {(engine_type.__name__, mode): graph_contract(check, engine_type, mode, cards, solo)
                          for engine_type, mode in [(base, case) for case in graph_cases] + [(team, 'at-bound'), (urf, 'empty')]}
                before = calls.copy()
                sand = sand_prediction_trace(check)
                calls['sand_clones'] = calls['clones'] - before['clones']
                check.assertEqual(calls['sand_clones'], 4)  # Includes two real settlement controls.
                before = calls.copy()
                old_pending = predict(check, base, 0, 1, cards, solo, hide_pending=True)
                calls['hover_clones'] = calls['clones'] - before['clones']
                calls['hover_rows'] = calls['source_rows'] - before['source_rows']
                check.assertEqual(calls['hover_clones'], 1)
                before = calls.copy()
                teammate_response = predict(check, team, 0, 2, cards, solo, response=True)
                calls['response_clones'] = calls['clones'] - before['clones']
                calls['response_rows'] = calls['source_rows'] - before['source_rows']
                # Each valid counter recursively needs its own no-counter damage context.
                check.assertEqual(calls['response_clones'], 5)
            return (graphs, sand, old_pending, teammate_response, calls), dict(stats)

        a1, _ = trace(False)
        a2, _ = trace(False)
        b, stats = trace(True)
        check.assertTrue(a1 == a2, 'fixed oracle A1/A2 diverged')
        check.assertTrue(a2 == b, 'in-memory candidate differs from fixed oracle')
        # 11 graph variants (7 fallbacks), 4 Sand clones, 1 hover and 5 response clones.
        check.assertEqual((stats['accepted'], stats['fallbacks']), (14, 7))
    print(json.dumps({'oracle': PIN, 'python': sys.version.split()[0], 'a_a_b_equal': True,
                      'graph_cases': len(a1[0]), 'sand_cases': len(a1[1]), 'structure': a1[-1],
                      'trial': stats, 'pvp_response_total': a1[3]['no_counter']['total'],
                      'pvp_counter_total': next(iter(a1[3]['counters'].values()))['after']['total']},
                     ensure_ascii=False, sort_keys=True))
    return 0


def main():
    deadline = time.monotonic() + 9.0  # Control budget only; no performance measurement.
    def invoke(args):
        return subprocess.run(args, cwd=ORACLE, env=safe_env(), encoding='utf-8',
                              capture_output=True, timeout=max(0.01, deadline - time.monotonic()), check=True)
    def git(*args):
        return invoke(('git', '--no-optional-locks', *args)).stdout.strip()
    if git('rev-parse', 'HEAD') != PIN or git('status', '--porcelain', '--untracked-files=all'):
        raise AssertionError('oracle worktree is not at the exact clean pin')
    tracked = set(git('ls-files', '--', 'mods').splitlines())
    packages = [path for path in (ORACLE / 'mods').iterdir() if path.name.endswith(('.json', '.gtnmod'))]
    if not packages or any(path.is_symlink() or not path.is_file() or
                           path.relative_to(ORACLE).as_posix() not in tracked for path in packages):
        raise AssertionError('refusing to load any mods outside the pinned tracked inputs')
    try:
        result = invoke((sys.executable, '-s', '-B', str(Path(__file__).resolve()), '--worker'))
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, end='', file=sys.stderr)
        raise
    print(result.stdout, end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(worker() if sys.argv[1:] == ['--worker'] else main())
