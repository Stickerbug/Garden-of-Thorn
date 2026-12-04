"""A/A and source/candidate turn-start contract, without any host or DB."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, redirect_stdout
from dataclasses import replace
from functools import wraps
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
BASE = CANDIDATE.parent
SUPPORT = HERE.parent / 'rules'
GOLD = HERE / 'oracle.json'

PREHOOK = '_run_v2_event_hooks'
STATUS = '_trigger_v2_status_events_for_player'
JUNGLE = '_apply_jungle_turn_start_statuses'
DECAY = '_apply_declared_status_decay'
ZONE = '_run_zone_owner_turn_start_events'
TIMERS = '_run_timed_effects_for_turn'
EQUIPMENT = '_run_owner_turn_start_action_status_equipment'
COMMON = (JUNGLE, DECAY, ZONE, TIMERS)
ZONE_NAMES = ('hand', 'discard', 'deck')


def load_support():
    sys.path.insert(0, str(SUPPORT))
    import compare
    import scenarios
    for module in (compare, scenarios):
        if Path(module.__file__).resolve().parent != SUPPORT:
            raise RuntimeError('unexpected rule gate dependencies')
    return compare, scenarios


def add_var(name: str, target: str) -> dict:
    return {'op': 'player_var_change', 'mode': 'add', 'target': target, 'name': name, 'value': 1}


def fields(engine, seat: int) -> list:
    ps = engine.players[seat]
    return [ps.untargetable, ps.custom_statuses.get('fragile'), ps.to_dict()['custom_vars'].get('electric_web_draw_damage'),
            [ps.custom_vars.get('turn_probe_' + zone, 0) for zone in ZONE_NAMES],
            ps.custom_vars.get('turn_probe_due', 0), ps.health, ps.magic, ps.elixir,
            engine.game_over, bool(engine.pending_v2_ui)]


def run(scenarios: object) -> dict:
    results = []
    with ExitStack() as outer:
        trace = scenarios.Trace(outer)
        # Nonpublished, deterministic V2 zone fixtures using the authority's actual V2 dispatch.
        definitions = trace.cards.CARD_DEFS
        cards = {}
        for zone in ZONE_NAMES:
            cid = 'fixture:turn_probe_' + zone
            assert cid not in definitions
            cards[zone] = cid
            definitions[cid] = replace(
                definitions['Basic'], id=cid, name_en='Turn test ' + zone, name_cn='回合测试' + zone,
                v2_events={'on_' + zone + '_owner_turn_start': {'steps': [add_var('turn_probe_' + zone, 'target')]}},
                effects=[], scripts={},
            )
            outer.callback(definitions.pop, cid)

        def settle(mode: str, cls: type, case: str, layers: int) -> None:
            engine = trace.arena(cls)
            engine.first_player = 0
            seat = 2 if mode == 'team' else 1
            if mode == 'team':
                engine.turn_order, engine.turn_index = [0, seat, 1, 3], 0
            controlled, unaffected = engine.players[seat], engine.players[0]
            for actor in (controlled, unaffected):
                actor.untargetable = layers if actor is controlled else 7
                actor.custom_statuses['fragile'] = 3
                seed = actor.to_dict()
                seed['custom_vars']['electric_web_draw_damage'] = 4
                actor.custom_vars = type(actor).from_dict(seed).custom_vars
                for zone in ZONE_NAMES:
                    setattr(actor, zone, [trace.card(cards[zone])])
            if case == 'shovel':
                controlled.shovel_active = True
            # Only test scheduler activation here; per-mode effect targeting is
            # intentionally not part of the common turn-start seam.
            engine._register_timed_effect(seat, seat, 'target_turn_start', 1, [add_var('turn_probe_due', 'self')])
            engine._register_timed_effect(0, 0, 'target_turn_start', 1, [add_var('turn_probe_nonmatching', 'self')])
            initial = [fields(engine, i) for i in range(len(engine.players))]
            gate = {'hook-pending': PREHOOK, 'status-terminal': STATUS, 'zone-pending': ZONE}.get(case)
            flow = []

            # Record entry and exit state around the real methods. Only designated cases
            # inject a stop flag, after the real method. This is not a malformed request.
            with ExitStack() as wraps_stack:
                def watch(name, original):
                    @wraps(original)
                    def watched(self, *args, **kwargs):
                        if self is not engine:
                            return original(self, *args, **kwargs)
                        phase = args[0] if name == PREHOOK else (args[1] if len(args) > 1 else None)
                        flow.append([name, 'enter', phase, fields(self, seat)])
                        answer = original(self, *args, **kwargs)
                        if name == gate and (name not in (PREHOOK, STATUS) or phase in ('turn_start', 'on_turn_start')):
                            if case == 'status-terminal':
                                self.game_over, self.winner = True, 0
                            else:
                                self.pending_v2_ui = {
                                    'player_id': seat, 'owner_id': seat, 'request_id': 'turn-probe',
                                    'kind': 'fixture-pause', 'type': 'fixture-pause',
                                }
                            flow.append([name, 'stop', phase, fields(self, seat)])
                        flow.append([name, 'exit', phase, fields(self, seat)])
                        return answer
                    return watched

                for name in (PREHOOK, STATUS, *COMMON, EQUIPMENT):
                    attribute = name
                    if name == EQUIPMENT:
                        attribute = next((candidate for candidate in (
                            '_run_turn_start_before_draw', '_run_owner_turn_start_before_draw',
                        ) if hasattr(trace.duel, candidate)), name)
                    if name == JUNGLE and hasattr(trace.duel, '_expire_draw_damage'):
                        attribute = '_expire_draw_damage'
                    orig = getattr(trace.duel, attribute)
                    wraps_stack.enter_context(patch.object(trace.duel, attribute, watch(name, orig)))
                if case == 'end-turn':
                    result = trace.step(mode + '/' + case, lambda: engine.end_turn(0), engine)
                    assert result['success'] and engine.current_player == seat, (mode, result)
                else:
                    start = engine._apply_turn_start_effects_2v2 if mode == 'team' else engine._apply_turn_start_effects
                    engine.current_player = seat
                    trace.step(mode + '/' + case, lambda: start(seat), engine)
            # Keep any old boundary re-drain in the trace, but assert the first
            # common start pass separately from the prior actor's end or later drain.
            period = [name for name, edge, phase, _ in flow if edge == 'enter' and name in COMMON
                      and (name != DECAY or phase == 'turn_start')
                      and (name != TIMERS or phase in (None, 'normal'))]
            stops_before_common = case in ('hook-pending', 'status-terminal')
            expected_period = [] if stops_before_common else list(COMMON)
            assert period[:len(COMMON)] == expected_period, (mode, case, period)
            assert all(name not in (JUNGLE, DECAY) for name in period[len(COMMON):]), (mode, case, period)
            if case != 'end-turn':
                assert period == expected_period, (mode, case, period)
            hook_followed = any(name == STATUS and edge == 'enter' and phase == 'on_turn_start'
                                for name, edge, phase, _ in flow)
            assert hook_followed == (mode == 'duel' or case != 'hook-pending'), (mode, case, flow)
            for zone, key in cards.items():
                value = controlled.custom_vars.get('turn_probe_' + zone, 0)
                assert value == int(not stops_before_common), (mode, case, key, value, flow)
            assert controlled.custom_vars.get('turn_probe_due', 0) == int(not stops_before_common), (
                mode, case, [v for v in flow if v[0] == TIMERS])
            assert unaffected.custom_vars.get('turn_probe_nonmatching', 0) == 0
            assert [entry['_timer_id'] for entry in engine.timed_effects] == ([1, 2] if stops_before_common else [2])
            assert unaffected.untargetable == 7 and unaffected.custom_statuses.get('fragile') == 3
            assert controlled.custom_statuses.get('fragile') == (3 if stops_before_common else None)
            assert fields(engine, seat)[2] == (4 if stops_before_common else 0)
            expected_layers = layers if stops_before_common else max(0, layers - 1)
            if mode == 'urf' and case == 'shovel':
                assert controlled.untargetable is False
            else:
                assert controlled.untargetable == expected_layers, (mode, case, controlled.untargetable)
            expiry = [line for line in engine.log if '的不可选中效果结束' in line]
            assert len(expiry) == int(layers == 1 and not stops_before_common), (mode, case, expiry)
            if not stops_before_common:
                timer_before = next(v[3] for v in flow if v[0] == TIMERS and v[1] == 'enter' and v[2] in (None, 'normal'))
                assert timer_before[:5] == [layers, None, 0, [1, 1, 1], 0], (mode, case, timer_before)
            assert bool(engine.pending_v2_ui) == (case in ('hook-pending', 'zone-pending'))
            assert engine.game_over == (case == 'status-terminal')
            results.append({'mode': mode, 'case': case, 'start': initial, 'pipeline': flow,
                            'remaining_timers': scenarios.canonical(engine.timed_effects), 'trace': trace.frames.pop()})

        for mode, cls in [('duel', trace.duel), ('team', trace.teams), ('urf', trace.urf)]:
            for case, layers in [('end-turn', 1), ('empty-layer', 0), ('keep-layer', 2), ('shovel', 2),
                                 ('hook-pending', 1), ('status-terminal', 1), ('zone-pending', 1)]:
                settle(mode, cls, case, layers)
        return {'oracle_version': 1, 'content': trace.content, 'bootstrap': trace.bootstrap, 'results': results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--oracle', type=Path, default=BASE / 'GTN-audit-source')
    parser.add_argument('--candidate', type=Path, default=CANDIDATE)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--aa', action='store_true', help='only repeat source, not candidate')
    args = parser.parse_args()
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit('run with -I -B')
    compare, scenarios = load_support()
    if args.worker:
        tree = args.worker.resolve(strict=True)
        os.chdir(tree)
        sys.path.insert(0, str(tree))
        compare.install_readonly_audit()
        with redirect_stdout(sys.stderr):
            response = run(scenarios)
        print(scenarios.encoded(response))
        return
    oracle, candidate = args.oracle.resolve(strict=True), args.candidate.resolve(strict=True)
    if oracle == candidate:
        raise SystemExit('oracle and candidate must be separate trees')
    compare.check_oracle(oracle)

    def child(tree: Path) -> dict:
        job = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--worker', str(tree)],
                             cwd=tree, env=compare.safe_env(), encoding='utf-8', capture_output=True, timeout=45, check=False)
        if job.returncode != 0:
            raise RuntimeError(f'{tree.name} exit {job.returncode}\n{job.stderr[-14000:]}')
        return json.loads(job.stdout)

    baseline = child(oracle)
    for label, root in (('oracle repeat', oracle), *((('candidate', candidate),) if not args.aa else ())):
        diff = compare.first_difference(baseline, child(root))
        if diff:
            path, old, new = diff
            raise AssertionError(f'{label} first differs at {path}: {repr(old)[:400]} != {repr(new)[:400]}')
    frames = [v['trace'] for v in baseline['results']]
    summary = {'pin': compare.PIN, 'sha256': compare.digest(baseline), 'cases': len(frames),
               'event_calls': sum(len(f['tape']['events']) for f in frames),
               'rng_calls': sum(len(f['tape']['rng']) for f in frames),
               'clock_reads': sum(len(f['tape']['clock']) for f in frames),
               'profiles': [{'name': f['step'], 'sha256': compare.digest(f)} for f in frames]}
    assert summary == json.loads(GOLD.read_text('utf-8')), ('frozen turn-start digest drift', summary)
    compare.check_oracle(oracle)
    print(json.dumps({'pass': 'A/A' if args.aa else 'A/A/B', **summary}, ensure_ascii=False))


if __name__ == '__main__':
    main()
