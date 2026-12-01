"""Compare accepted-counter phases against a frozen, clean upstream checkout."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, redirect_stdout
from dataclasses import replace
from functools import wraps
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
ORACLE = CANDIDATE.parent / 'GTN-audit-source'
GOLD = HERE / 'oracle-digests.json'
sys.path.insert(0, str(HERE.parent / 'rules'))
from compare import PIN, check_oracle, digest, first_difference, git, install_readonly_audit, safe_env
from scenarios import Trace, encoded, target
sys.path.pop(0)


CASE_LABELS = (
    'basic', 'precision', 'immune', 'negate-bloom', 'nitro', 'after-steps', 'not-payable',
)
COMMON_STAGES = (
    'spent', 'spent', 'logged', 'achievement', 'own-countered', 'declaration',
    'prepare-charge', 'self-damage', 'counter-effect',
)


def ordered(actual, *expected):
    index = 0
    for tag in expected:
        try:
            index = actual.index(tag, index) + 1
        except ValueError:
            raise AssertionError((tuple(expected), list(actual))) from None


def runtime_modules(trace):
    tree = Path(trace.cards.__file__).resolve().parent
    if (tree / 'gtn/rules/card_declarations.py').is_file():
        from gtn.rules import card_declarations, declared_card_effects

        return card_declarations, declared_card_effects
    import engine_runtime_support as support

    return support, support


def resolution_taps(stack, trace, engine, counter):
    """Capture action stage/observations only for the real engine, not predictions/views."""
    declarations, effects = runtime_modules(trace)

    methods = {
        '_spend_resource': 'spent',
        '_note_achievement_counter_success': 'achievement',
        '_dispatch_own_card_countered': 'own-countered',
        '_prepare_ocean_charge_for_play': 'prepare-charge',
        '_atomic_charge_self_damage': 'self-damage',
        '_execute_counter_effect': 'counter-effect',
        '_is_status_immune': 'status-immune',
        '_execute_card_effect': 'settle',
        '_execute_card_effect_half_damage': 'half',
        '_clamp_response_props': 'clamp',
        '_counter_card_after_resolution': 'duel-card-tail',
        '_after_response_result': 'result',
        '_reopen_response_for_others': 'reopen',
        '_finalize_deferred_card_deaths': 'death-cleanup',
        '_on_player_death': 'death',
        '_check_game_over': 'game-over',
        '_advance_dead_current_player_if_ready': 'advance',
        'log_msg': 'logged',
    }

    def record(tag, detail=None):
        trace.events.append(['accepted-counter', tag, engine._game_over_defer_depth,
                             engine.pending_response is not None,
                             [p.health for p in engine.players], detail])

    def tap(original, tag):
        @wraps(original)
        def wrapped(owner, *args, **kwargs):
            if owner is engine:
                if tag == 'spent':
                    # Ignore resource changes by responding effects themselves.
                    if len(args) >= 4 and args[3] is counter:
                        player_id = args[0]
                        in_hand = counter in owner.players[player_id].hand
                        resource, amount = args[1:3]
                        record(tag, [resource, amount, getattr(owner.players[player_id], resource), in_hand])
                elif tag == 'logged':
                    if args and args[0].endswith('进行反制！'):
                        record(tag, [args[0], any(counter in p.hand for p in owner.players)])
                elif tag == 'own-countered':
                    record(tag, [args[0], args[1], args[2]._play_was_countered_this_play])
                elif tag == 'settle':
                    record(tag, [args[0], args[1].def_id, [p.untargetable for p in owner.players]])
                elif tag == 'death-cleanup':
                    record(tag, args[0] if args else None)
                elif tag == 'death':
                    record(tag, args[0])
                else:
                    record(tag)
            return original(owner, *args, **kwargs)
        return wrapped

    cls = type(engine)
    for name, tag in methods.items():
        if hasattr(cls, name):
            stack.enter_context(patch.object(cls, name, tap(getattr(cls, name), tag)))

    read_declaration = declarations.response_resolution_declaration
    run_after = effects.run_response_after_resolution

    @wraps(read_declaration)
    def declaration(card):
        if card is counter:
            record('declaration')
        return read_declaration(card)

    @wraps(run_after)
    def after(owner, responder, response, original, steps, **kwargs):
        if owner is engine:
            record('after-steps', [responder, response is counter, getattr(original, 'def_id', ''),
                                   owner.players[responder].untargetable, bool(steps)])
        return run_after(owner, responder, response, original, steps, **kwargs)

    stack.enter_context(patch.object(declarations, 'response_resolution_declaration', declaration))
    stack.enter_context(patch.object(effects, 'run_response_after_resolution', after))


def play(trace, engine, seat, card, label):
    if len(engine.players) == 4:
        action = lambda: engine.play_card(0, card.instance_id, seat, target(seat))
    else:
        action = lambda: engine.play_card(0, card.instance_id, target(seat))
    result = trace.step(label + ': play', action, engine)
    assert result['success'] and result['needs_response'], (label, result)


def respond(trace, engine, seat, counter, label):
    with ExitStack() as stack:
        resolution_taps(stack, trace, engine, counter)
        result = trace.step(label + ': respond', lambda: engine.handle_response(seat, counter.instance_id), engine)
    events = [row for row in trace.frames[-1]['tape']['events'] if row[0] == 'accepted-counter']
    return result, events, [row[1] for row in events]


def shipments(trace):
    declarations, _ = runtime_modules(trace)

    definitions = trace.cards.CARD_DEFS
    assert 'Basic' in definitions and 'Bubble' in definitions
    # Match shipped declarations rather than adding a new production card/atom.
    bloom_guards = [card.id for card in definitions.values()
                    if card.response_trigger == 'bloom'
                    and declarations.response_resolution_declaration(card).get('negate_bloom')]
    nitros = [card.id for card in definitions.values() if 'mark:ocean:nitro' in card.flags]
    assert len(bloom_guards) == len(nitros) == 1, (bloom_guards, nitros)
    return bloom_guards[0], nitros[0]


def one_case(trace, cls, kind, bloom_counter, nitro):
    engine = trace.arena(cls)
    team = len(engine.players) == 4
    seat = 2 if team else 1
    player = engine.players[seat]
    label = ('team' if team else 'duel') + '/' + kind
    primary = trace.card('Basic')
    counter = trace.card('Bubble')
    if kind == 'precision':
        # Precision can be acquired at runtime; keep Basic's known two 4D hits.
        primary.instance_flags.add('precision')
    elif kind == 'immune':
        player.custom_statuses['status_immune'] = 1
    elif kind == 'negate-bloom':
        # A simple targeted skill with a harmless effect, registered only in-process.
        primary = trace.card('CounterFixtureBloom')
        counter = trace.card(bloom_counter)
    elif kind == 'nitro':
        counter = trace.card(nitro)
    elif kind == 'after-steps':
        primary = trace.card('CounterFixtureBloom')
        counter = trace.card('CounterFixtureAfter')
        player.untargetable = 0
    engine.players[0].hand = [primary]
    player.hand = [counter]
    if kind == 'not-payable':
        player.elixir = max(1, counter.cost_e)
        player.magic = max(1, counter.cost_m)
    play(trace, engine, seat, primary, label)
    if kind == 'not-payable':
        assert counter.cost_e > 0 or counter.cost_m > 0
        player.elixir = player.magic = 0
        pending = engine.pending_response
        result, _, stages = respond(trace, engine, seat, counter, label)
        assert 'achievement' not in stages and 'counter-effect' not in stages and counter in player.hand
        if team:
            assert result == {'error': '资源不足，无法反制', 'success': False} and engine.pending_response is pending
            assert trace.step(label + ': pass', lambda: engine.handle_response(seat, None), engine)['success']
        else:
            assert result['success'] and not result.get('countered') and engine.pending_response is None
        assert player.health == 92
        return
    before = (player.elixir, player.magic, counter.cost_e, counter.cost_m)
    result, events, stages = respond(trace, engine, seat, counter, label)
    assert result['success'] and engine.pending_response is None and engine._game_over_defer_depth == 0, (label, result)
    ordered(stages, *COMMON_STAGES, 'after-steps', *(('duel-card-tail',) if not team else ()), 'result', 'game-over')
    assert ('duel-card-tail' in stages) is not team
    charges = [event[-1] for event in events if event[1] == 'spent']
    assert charges[:2] == [['elixir', before[2], before[0], True], ['magic', before[3], before[1], True]], charges
    assert [event[-1][1] for event in events if event[1] == 'logged'] == [False]
    assert player.achievement_counter_successes == 1 and counter not in player.hand
    # Bubble merges the response line with dodge/precision details in the battle log.
    assert any('使用' + counter.name_cn in line for line in engine.log), (label, ascii(engine.log))
    if team:
        ordered(stages, 'counter-effect', 'reopen', 'after-steps', 'result', 'game-over', 'advance')
    if kind in ('basic', 'precision', 'immune'):
        dmg = {'basic': 0, 'precision': 4, 'immune': 8}[kind]
        # The legacy immune branch takes full damage and does not clamp the granted dodge.
        assert 100 - player.health == dmg and player.dodge == int(kind == 'immune'), (label, player.health, player.dodge)
        assert primary.instance_id in {card.instance_id for card in engine.players[0].discard}
        assert counter in player.discard
        if kind == 'immune':
            assert not result.get('countered') and 'clamp' not in stages and 'half' not in stages
        else:
            assert result.get('countered') and bool(result.get('precision_halved')) is (kind == 'precision')
            ordered(stages, 'half' if kind == 'precision' else 'settle', 'clamp', 'after-steps', 'result')
    elif kind == 'negate-bloom':
        assert engine.players[0].armor == 0 and engine.negated_card is False
    elif kind == 'nitro':
        assert counter.temp_heavy_value == (0 if team else 1), (label, counter.temp_heavy_value)
        assert primary.instance_id in {card.instance_id for card in engine.players[0].exile}
    elif kind == 'after-steps':
        settlement = [row[-1] for row in events if row[1] == 'settle']
        replay_after = [row[-1] for row in events if row[1] == 'after-steps']
        assert settlement[0][2][seat] == 0 and replay_after[0][-2:] == [1, True], (label, settlement, replay_after)
        assert engine.players[0].armor in (3, 4) and player.untargetable == 2, (label, player.untargetable)
        assert trace.frames[-1]['tape']['rng'], 'legal V2 effect must exercise RNG'


def team_wide(trace, *, lethal):
    engine = trace.arena(trace.teams)
    label = 'team/wide-lethal' if lethal else 'team/wide-second-counter'
    primary, first, second = (trace.card(name) for name in ('Basic', 'Bubble', 'Bubble'))
    primary.instance_flags.add('wide_strike')
    engine.players[0].hand = [primary]
    engine.players[2].hand = [first]
    engine.players[3].hand = [second]
    if lethal:
        engine.players[2].health = 2
        first.charge_value = 4
    play(trace, engine, 2, primary, label)
    assert {entry['responder_id'] for entry in engine.pending_response['counter_cards']} == {2, 3}
    result, events, stages = respond(trace, engine, 2, first, label + ': first')
    assert result['success'] and result.get('needs_response') and result.get('countered')
    assert not engine.players[0].discard and engine.players[3].health == 100
    assert engine.pending_response['window_deadline'] == trace.ms / 1000 + engine.FORCED_RESPONSE_WINDOW_SECONDS
    assert {entry['responder_id'] for entry in engine.pending_response['counter_cards']} == {3}
    ordered(stages, *COMMON_STAGES, 'reopen', 'after-steps', 'result')
    assert 'settle' not in stages and 'clamp' not in stages and 'duel-card-tail' not in stages
    if lethal:
        ordered(stages, 'self-damage', 'counter-effect', 'reopen', 'after-steps', 'result',
                'death-cleanup', 'death', 'game-over', 'advance')
        death = next(row for row in events if row[1] == 'death-cleanup')
        assert death[2:4] == [1, True] and death[-1] == [False, False, True, False], death
        assert engine.players[2].health <= 0 and not engine.game_over and engine._game_over_defer_depth == 0
        result = trace.step(label + ': second passes', lambda: engine.handle_response(3, None), engine)
    else:
        result, _, stages = respond(trace, engine, 3, second, label + ': second')
        assert result.get('countered') and not result.get('needs_response')
        ordered(stages, *COMMON_STAGES, 'reopen', 'settle', 'clamp', 'after-steps', 'result')
        assert second in engine.players[3].discard
    assert result['success'] and engine.pending_response is None
    assert primary.instance_id in {card.instance_id for card in engine.players[0].discard}


def fixture_defs(trace, stack):
    values = dict(count=0, quality='Common', description='', effect_text='')
    bloom_steps = [{'op': 'player_stat_change', 'mode': 'add', 'stat': 'armor',
                    'amount': {'op': 'random', 'min': 3, 'max': 4}, 'target': 'self'}]
    spell = trace.cards.CardDef('CounterFixtureBloom', 'Fixture bloom', '夹具技能', 1, 1, 'bloom',
                                **values, v2_events={'on_play': {'steps': bloom_steps}})
    counter = trace.cards.CardDef('CounterFixtureAfter', 'Fixture guard', '夹具反制', 2, 3, 'guard', **values,
                                  response_trigger='bloom', v2_events={'on_response': {
                                      'steps': [{'op': 'status_op', 'action': 'add', 'status': 'untargetable', 'amount': 1, 'target': 'self'}],
                                      'resolution': {'suppress_responder_untargetable': True,
                                                     'after_resolution': [{'op': 'status_op', 'action': 'add', 'status': 'untargetable', 'amount': 1, 'target': 'self'}]},
                                  }})
    fixtures = {d.id: d for d in (spell, counter)}
    stack.enter_context(patch.dict(trace.cards.CARD_DEFS, fixtures))
    trace.rules = replace(trace.rules, allowed_card_ids=trace.rules.allowed_card_ids | frozenset(fixtures))


def worker(tree):
    sys.path.insert(0, str(tree))
    install_readonly_audit()
    with ExitStack() as stack, redirect_stdout(sys.stderr):
        trace = Trace(stack)
        for cls in (trace.duel, trace.teams):
            module = sys.modules[cls.__module__]
            assert Path(module.__file__).resolve().parent == tree, module.__file__
        bloom_counter, nitro = shipments(trace)
        fixture_defs(trace, stack)
        for cls in (trace.duel, trace.teams):
            for kind in CASE_LABELS:
                one_case(trace, cls, kind, bloom_counter, nitro)
        team_wide(trace, lethal=False)
        team_wide(trace, lethal=True)
    print(encoded({'bootstrap': trace.bootstrap, 'cases': 2 * len(CASE_LABELS) + 2, 'steps': trace.frames}))


def guard_shipped_mods(tree):
    tracked = set(git(tree, 'ls-files', '--', 'mods').splitlines())
    packages = [p for p in (tree / 'mods').iterdir() if p.name.endswith(('.json', '.gtnmod'))]
    if not packages or any(p.is_symlink() or not p.is_file() or p.relative_to(tree).as_posix() not in tracked
                           for p in packages):
        raise RuntimeError('refusing a tree containing a Mod package outside the tracked fixtures: ' + str(tree))
    if git(tree, 'diff', PIN, '--name-only', '--', 'mods'):
        raise RuntimeError('refusing tracked Mod packages that differ from the fixed oracle: ' + str(tree))


def child(tree):
    guard_shipped_mods(tree)
    result = subprocess.run((sys.executable, '-s', '-B', str(Path(__file__).resolve()), '--worker', str(tree)),
                            cwd=tree, env=safe_env(), encoding='utf-8', capture_output=True, timeout=25)
    if result.returncode:
        raise RuntimeError(f'{tree.name} rule probe exit {result.returncode}:\n{result.stderr[-10000:]}')
    return json.loads(result.stdout)


def manifest(trace):
    return {'oracle': PIN, 'cases': trace['cases'], 'steps': len(trace['steps']),
            'events': sum(len(f['tape']['events']) for f in trace['steps']),
            'clock_reads': sum(len(f['tape']['clock']) for f in trace['steps']),
            'rng_calls': sum(len(f['tape']['rng']) for f in trace['steps']),
            'sha256': digest(trace),
            'step_sha256': {f['step']: digest(f) for f in trace['steps']}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle-manifest', action='store_true',
                        help='print A/A-verified oracle evidence; never modify the manifest')
    options = parser.parse_args()
    check_oracle(ORACLE)
    expected = child(ORACLE)
    checked = manifest(expected)
    if options.oracle_manifest:
        a2 = child(ORACLE)
        if encoded(expected) != encoded(a2):
            raise AssertionError('oracle A/A mismatch: ' + repr(first_difference(expected, a2)))
        print(json.dumps(checked, ensure_ascii=False, sort_keys=True, indent=2))
        return
    if checked != json.loads(GOLD.read_text(encoding='utf-8')):
        raise AssertionError('fixed oracle trace differed from the pre-change manifest')
    actual = child(CANDIDATE)
    if encoded(expected) != encoded(actual):
        where, old, new = first_difference(expected, actual)
        raise AssertionError(f'mismatch at {where}\noracle={encoded(old)[:500]}\ncandidate={encoded(new)[:500]}')
    print(encoded({k: v for k, v in checked.items() if k != 'step_sha256'}))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        worker(Path(sys.argv[2]).resolve())
    else:
        main()
