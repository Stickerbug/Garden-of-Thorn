"""Offline comparison of real recipient projections; no application import or I/O.

The experiment reuses a 2v2 teammate's already serialized cards only within one
get_public_state invocation. Neither frozen source tree is edited or monkeypatched
on disk. Synthetic in-memory card definitions do not run mod code.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from contextlib import ExitStack
import hashlib
import inspect
import json
from pathlib import Path
import pickle
import random
from statistics import median
import subprocess
import sys
import textwrap
from time import perf_counter_ns
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
NEXT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / 'rules'))
from compare import check_oracle, install_readonly_audit, safe_env  # noqa: E402

ZONES = ('hand', 'deck', 'discard', 'exile')
SEED = 410662
REPEAT_LOG = '玩家1使用轻，玩家2受到2D×2（H=30→28→26）'


def encoded(value):
    # Preserve field and list order, strings, and every emitted value.
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def model_bytes(engine):
    return pickle.dumps(engine, protocol=5)


def modified_method(function):
    body = ast.parse(textwrap.dedent(inspect.getsource(function)))
    assert len(body.body) == 1 and isinstance(body.body[0], ast.FunctionDef)
    return body.body[0]


def compile_function(node, filename, globals_):
    program = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
    namespace = dict(globals_)
    exec(compile(program, filename, 'exec'), namespace)
    return namespace[node.name]


def prototype(base_cls, team_method):
    # Keep the real visibility predicate; only replace the value calculation
    # after that predicate. Refuse to run when the expected source shape drifts.
    visibility = modified_method(base_cls._visible_card_dicts)
    visibility.name = '_visible_cards_from_this_teammate_payload'
    assert len(visibility.body) == 1 and isinstance(visibility.body[0], ast.Return)
    result = visibility.body[0].value
    assert isinstance(result, ast.ListComp) and len(result.generators) == 1
    loop = result.generators[0]
    assert ast.unparse(loop.target) == 'c' and ast.unparse(loop.iter) == 'cards'
    assert isinstance(result.elt, ast.Dict) and ast.unparse(result.elt.values[0]) == 'c.to_dict()'
    visibility.args.kwonlyargs.append(ast.arg(arg='serialized'))
    visibility.args.kw_defaults.append(None)
    loop.target = ast.parse('offset, c = 0').body[0].targets[0]
    loop.iter = ast.parse('enumerate(cards)', mode='eval').body
    result.elt.values[0] = ast.parse('serialized[offset]', mode='eval').body
    consume = compile_function(visibility, '<projection visibility experiment>',
                               base_cls._visible_card_dicts.__globals__)

    method = modified_method(team_method)
    engine = method.args.args[0].arg
    old = (f"{engine}._visible_card_dicts(getattr({engine}.players[teammate_id], zone, []), "
           "for_player, teammate_id)")
    redact = f'{engine}._redact_error_cards_from_payload(teammate_data)'
    replacements = 0
    captured = 0
    for node in ast.walk(method):
        if isinstance(node, ast.If):
            for index, statement in enumerate(node.body[:]):
                if isinstance(statement, ast.Expr) and ast.unparse(statement.value) == redact:
                    node.body.insert(index, ast.parse(
                        "serialized_zones = {z: teammate_data[z] for z in ('hand', 'deck', 'discard', 'exile')}",
                    ).body[0])
                    captured += 1
                    break
        if isinstance(node, ast.Assign) and ast.unparse(node.value) == old:
            assert len(node.targets) == 1 and ast.unparse(node.targets[0]) == 'teammate_data[zone]'
            node.value = ast.parse(
                f'_visible_cards_from_this_teammate_payload({engine}, '
                f'getattr({engine}.players[teammate_id], zone, []), for_player, teammate_id, '
                'serialized=serialized_zones[zone])', mode='eval',
            ).body
            replacements += 1
    assert replacements == captured == 1
    return compile_function(method, '<projection teammate experiment>', {
        **team_method.__globals__, consume.__name__: consume,
    })


def named_function(path, name):
    # This runs only the specified checked-in function, never app.py top level.
    program = ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path))
    nodes = [node for node in program.body if isinstance(node, ast.FunctionDef) and node.name == name]
    assert len(nodes) == 1
    return compile_function(nodes[0], str(path), {})


def register(cards):
    def define(name, flags=(), events=None):
        cards.CARD_DEFS[name] = cards.CardDef(name, name, name, 2, 0, 'thorn', 1, 'common', '', '',
                                            flags=set(flags), v2_events=events or {})

    for name in ('ProjectionA', 'ProjectionZ'):
        define(name)
    define('ProjectionSecret', ('sublime', 'revealed'))
    define('ProjectionShown', ('revealed',))
    define('ProjectionLens', ('continuous_deck_reveal',))
    define('ProjectionFeelers', ('continuous_hand_reveal',))
    define('ProjectionSponge', ('sponge_active_projection',))
    define('ProjectionFee', events={'on_cost_refresh': {
        'legacy_vars': ['old_empty', 'old_first', 'old_second'],
        'reset': ['cost_e_override', 'cost_m_override'],
    }})


def make_engine(cls, cards, *, scale=False):
    from game_engine import EquipmentInstance

    engine = cls()
    engine.phase, engine.current_player, engine.round_num = 'action', 0, 2
    engine.log_msg('投影夹具：起始行')
    dimensions = (5, 36, 24, 12) if scale else (4, 5, 3, 2)
    for seat, player in enumerate(engine.players):
        player.elixir, player.magic = 15, 4
        for zone, count in zip(ZONES, dimensions):
            pile = []
            for offset in range(count):
                idx = seat * 10000 + ZONES.index(zone) * 100 + offset + 1
                card_id = ('ProjectionZ', 'ProjectionA', 'ProjectionShown', 'ProjectionSecret')[offset % 4]
                card = cards.CardInstance(card_id, idx)
                card.custom_vars = {'fixture': {'owner': seat, 'marker': [zone, idx]}}
                pile.append(card)
            if not scale:
                pile.append(cards.CardInstance(cards.ERROR_CARD_ID, seat * 10000 + 900 + ZONES.index(zone)))
            setattr(player, zone, pile)
        player.custom_vars['fixture_player'] = {'seat': seat}
        player.cards_played_this_turn = {'ProjectionA': seat + 1}
        player.cards_played_this_turn_instance_ids = [seat * 10000 + 2]
    if not scale:
        equipment = EquipmentInstance(cards.CardInstance('ProjectionSponge', 70001), 0)
        equipment.effect_target = 1
        engine.players[0].equipment.append(equipment)
        engine._garden_initial_deck_reveal = [None]  # legacy short storage
    return engine


def cost_and_effects(base_cls, cards):
    engine = make_engine(base_cls, cards)
    last_card = None
    for n, zone in enumerate(ZONES):
        last_card = cards.CardInstance('ProjectionFee', 81000 + n, cost_e_override=8, cost_m_override=3)
        last_card.custom_vars = {'old_empty': None, 'old_first': 1, 'old_second': 2, 'kept': 3}
        getattr(engine.players[0], zone).insert(0, last_card)
    engine.players[0].deck[-2].cost_e_override = 6  # not a fee-declaration card
    players = engine.players
    engine.players[1].hand.extend(cards.CardInstance('ProjectionA', 82000 + i) for i in range(20))
    overflow_before = len(players[1].discard)
    assert last_card is not None
    assert '_effective_status_index' not in vars(engine)
    assert not players[1].sponge_active
    first = engine.get_public_state(0)
    assert hasattr(engine, '_effective_status_index') and players[1].sponge_active
    assert len(engine._garden_initial_deck_reveal) == len(players)
    assert len(players[1].discard) > overflow_before and players[1].rule_hand_size() <= players[1].hand_limit()
    assert first['you']['deck'][-2]['cost_e_override'] == 6
    for zone in ZONES:
        found = next(card for card in first['you'][zone] if card['def_id'] == 'ProjectionFee')
        assert found['cost_e_override'] is None and found['cost_m_override'] is None
        assert found['custom_vars'] == {'old_second': 2, 'kept': 3}
    second = engine.get_public_state(0)
    assert last_card.custom_vars == {'kept': 3} and first != second
    assert second == engine.get_public_state(0)

    # The play guard has its own cleanup, without any prior state projection.
    fresh = make_engine(base_cls, cards)
    action = cards.CardInstance('ProjectionFee', 83000, cost_e_override=99)
    action.custom_vars = {'old_first': 1}
    fresh.players[0].hand = [action]
    assert fresh.can_play_card(0, action)[0] and action.cost_e_override is None and not action.custom_vars

    # Taking a snapshot sets the floor that protects a published line from merging.
    orig = base_cls()
    orig.log_msg(REPEAT_LOG)
    visible, not_visible = (pickle.loads(model_bytes(orig)) for _ in range(2))
    visible.get_public_state(0)
    visible.log_msg(REPEAT_LOG)
    not_visible.log_msg(REPEAT_LOG)
    assert len(visible.log) == 2 and len(not_visible.log) == 1
    assert visible._log_rewrite_generation == 0 and not_visible._log_rewrite_generation == 1
    return {
        'first_second_distinct': first != second,
        'overflow': len(players[1].discard) - overflow_before,
        'read_vs_unread_log_lengths': [len(visible.log), len(not_visible.log)],
        'view_sha256': digest(encoded([first, second]).encode()),
    }


def team_fixture(team_cls, cards, stage):
    from game_engine import EquipmentInstance

    game = make_engine(team_cls, cards)
    game.pending_choice = {'player_id': 0, 'choice_type': 'choose_from_enemy_hand', 'target_player_id': 2,
                           'choice_params': {'zone': 'hand'}, 'fixture_private_marker': 'choose-seat-0'}
    if stage in ('blind', 'reveal'):
        game.players[1].blind = 2
    if stage == 'reveal':
        for idx, owner, target, card in ((1, 0, 1, 'ProjectionFeelers'), (2, 0, 1, 'ProjectionLens'),
                                        (3, 1, 2, 'ProjectionFeelers'), (4, 1, 3, 'ProjectionLens')):
            equipment = EquipmentInstance(cards.CardInstance(card, 86000 + idx), owner)
            equipment.effect_target = target
            game.players[owner].equipment.append(equipment)
    return game


def equal_round(raw, baseline, trial, order):
    results = []
    seed_state = random.getstate()
    try:
        for method in (baseline, trial):
            random.setstate(seed_state)
            game = pickle.loads(raw)
            series = []
            for seat in order:
                payload = method(game, seat)
                series.append((encoded(payload), digest(model_bytes(game)), random.getstate(), payload))
            results.append(series)
    finally:
        random.setstate(seed_state)
    assert [x[:3] for x in results[0]] == [x[:3] for x in results[1]]
    return [row[3] for row in results[0]]


def team_comparison(team_cls, cards, trial):
    traces = []
    for stage in ('normal', 'blind', 'reveal'):
        raw = model_bytes(team_fixture(team_cls, cards, stage))
        a, b, c, d, again = equal_round(raw, team_cls.get_public_state, trial, (0, 1, 2, 3, 0))
        equal_round(raw, team_cls.get_public_state, trial, (3, 2, 1, 0))
        assert a == again and b['you']['player_id'] == 1 and d['you']['player_id'] == 3
        assert a['pending_choice']['fixture_private_marker'] == 'choose-seat-0'
        assert c['pending_choice'] == {'player_id': 0, 'choice_type': 'choose_from_enemy_hand', 'private': True}
        assert [card['def_id'] for card in a['opponent']['hand']] == ['ProjectionZ', 'ProjectionA', 'ProjectionShown']
        assert 'hand' not in b['opponent']
        teammate = a['teammate']
        assert teammate['deck_count'] == 5 and len(teammate['deck']) == 4  # sublime counts; Error does not
        assert teammate['deck_order_hidden'] is True
        assert [card['def_id'] for card in teammate['deck']] == sorted(card['def_id'] for card in teammate['deck'])
        assert teammate['custom_vars']['fixture_player'] == {'seat': 1}
        assert teammate['cards_played_this_turn_instance_ids'] == [10002]
        assert a['you']['hand'][3]['def_id'] == 'ProjectionSecret'  # no teammate filtering of own zones
        if stage == 'blind':
            assert teammate['hand_hidden_by_blind'] and len(teammate['hand']) == 4
            assert all(row == {'card_type': '', '__blind_for_teammate': True, '__blind_level': 2} for row in teammate['hand'])
        if stage == 'reveal':
            assert 'hand_hidden_by_blind' not in teammate and teammate['hand'] == teammate['revealed_hand']
            assert [card['def_id'] for card in teammate['deck_ordered']][:2] == ['ProjectionZ', 'ProjectionA']
            assert 'revealed_hand' in a['opponent'] and 'deck_ordered' in a['opponent2']
        traces.extend([a, b, c, d])

    # A teammate payload owns its copy, even if another seat subsequently sees
    # the same card as their own. Only mutate this synthetic outgoing payload.
    model = pickle.loads(model_bytes(team_fixture(team_cls, cards, 'normal')))
    first = trial(model, 0)['teammate']['deck'][0]
    iid = first['instance_id']
    first['custom_vars']['fixture']['marker'].append('not-shared')
    other = next(row for row in trial(model, 1)['you']['deck'] if row['instance_id'] == iid)
    again = trial(model, 0)['teammate']['deck'][0]
    assert first is not other and first is not again
    assert other['custom_vars']['fixture']['marker'] == again['custom_vars']['fixture']['marker'] == ['deck', iid]

    # Same synthetic legacy fee markers in the 2v2 candidate; even an otherwise
    # identical repeated read is not idempotent. Preserve caller order, not just the set of views.
    fee_game = make_engine(team_cls, cards, scale=True)
    fee = cards.CardInstance('ProjectionFee', 87321, cost_e_override=7)
    fee.custom_vars = {'old_first': 1, 'old_second': 2}
    fee_game.players[1].deck.append(fee)
    before, after = equal_round(model_bytes(fee_game), team_cls.get_public_state, trial, (0, 1))
    first_fee = next(card for card in before['teammate']['deck'] if card['instance_id'] == 87321)
    second_fee = next(card for card in after['you']['deck'] if card['instance_id'] == 87321)
    assert first_fee['custom_vars'] == {'old_second': 2} and second_fee['custom_vars'] == {}
    return digest(encoded(traces).encode())


def cursor_trace(base_cls, slicer):
    engine, results = base_cls(), []

    def send(key, start=0, full=False, lines=None):
        before_call = list(engine.log)
        rows = engine.log[start:] if lines is None else lines
        payload = {'log': rows, 'log_start': start, 'log_total': len(engine.log)}
        slicer(payload, engine, key, force_full=full)
        assert engine.log == before_call
        results.append((key, payload, dict(getattr(engine, '_log_sent_totals', {}))))
        return payload

    # Direct log copies here intentionally do not mark the rows visible;
    # the equal-length rewrite is exercised with the real engine log writer.
    engine.log_msg(REPEAT_LOG)
    assert send('p:same')['log'] == engine.log
    assert send('p:same')['log'] == []
    assert send('spec:same')['log'] == engine.log
    assert send('owner:same')['log'] == engine.log
    engine.log_msg(REPEAT_LOG)
    assert len(engine.log) == 1 and send('p:same')['log_gen'] == 1
    assert send('spec:same')['log'] == engine.log
    assert send('p:new-after-rejoin')['log'] == engine.log
    engine.log_msg('游标夹具：增量')
    assert send('p:same')['log'] == ['游标夹具：增量']
    assert send('p:same', full=True)['log'] == engine.log
    assert 'log_gen' not in send('owner:same', lines=[])
    engine.log_msg('游标夹具：中新窗口')
    assert send('owner:same', start=2)['log_start'] == 2  # last < window start
    assert send('p:same', lines=engine.log[:1])['log'] == engine.log[:1]  # last > window end
    return results


def log_copy_counts(team_cls, slicer):
    engine = team_cls()
    engine.log = [f'Synthetic log row {i}' for i in range(4096)]
    outcomes = []
    for _ in range(2):
        packets = [engine.get_public_state(seat) for seat in range(4)]
        assert len({id(packet['log']) for packet in packets}) == 4
        assert all(packet['log'] is not engine.log for packet in packets)
        before = sum(len(packet['log']) for packet in packets)
        for seat, packet in enumerate(packets):
            slicer(packet, engine, f'p:local-{seat}')
            assert packet['log_total'] == len(engine.log)
        outcomes.append([before, sum(len(packet['log']) for packet in packets)])
    assert outcomes == [[16384, 16384], [16384, 0]]
    return outcomes


def operation_counts(engine, method, cards, runtime):
    counts = Counter()
    serialize, declaration = cards.CardInstance.to_dict, runtime._data_declaration

    def count_card(card):
        counts['serialize'] += 1
        return serialize(card)

    def count_declaration(card_def, event):
        if event == runtime.COST_REFRESH_EVENT:
            counts['fee_lookup'] += 1
        return declaration(card_def, event)

    with patch.object(cards.CardInstance, 'to_dict', count_card), patch.object(runtime, '_data_declaration', count_declaration):
        for seat in range(len(engine.players)):
            method(engine, seat)
    return dict(counts)


def sample_timings(raw, base, trial):
    def batch(method, engine):
        begin = perf_counter_ns()
        for _ in range(5):
            for seat in range(4):
                method(engine, seat)
        return (perf_counter_ns() - begin) / 5 / 1000  # microseconds per four-seat pass

    data = {'a1': [], 'a2': [], 'b': []}
    methods = {'a1': base, 'a2': base, 'b': trial}
    engines = {key: pickle.loads(raw) for key in methods}
    for key, method in methods.items():
        batch(method, engines[key])
    order = list(methods)
    for index in range(9):
        for key in order[index % 3:] + order[:index % 3]:
            data[key].append(batch(methods[key], engines[key]))
    return {key: {'n': len(rows), 'median_us': round(median(rows)), 'min_us': round(min(rows)),
                  'max_us': round(max(rows))} for key, rows in data.items()}


def worker(tree):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    install_readonly_audit()
    import cards
    import engine_runtime_support as runtime
    from game_engine import GameEngine
    from game_engine_2v2 import GameEngine2v2
    from game_engine_urf import GameEngineInfiniteFire

    random.seed(SEED)
    register(cards)
    if (tree / 'gtn/rules/team_projection.py').is_file():
        from gtn.rules.team_projection import project_team_state

        team_method = project_team_state
    else:
        team_method = GameEngine2v2.get_public_state
    trial = prototype(GameEngine, team_method)
    effects = cost_and_effects(GameEngine, cards)
    team = team_comparison(GameEngine2v2, cards, trial)
    urf = make_engine(GameEngineInfiniteFire, cards)
    special = urf.get_public_state(1)
    assert special['you']['deck_count'] == special['opponent']['deck_count'] == '∞'
    assert special['mode'] == 'urf' and special['you']['player_id'] == 1
    legacy = named_function(tree / 'app.py', '_slice_state_log_for_recipient')
    cursors = cursor_trace(GameEngine, legacy)
    log_entries = log_copy_counts(GameEngine2v2, legacy)
    adapter_exists = (tree / 'gtn' / 'transport' / 'log_delivery.py').is_file()
    if adapter_exists:
        from gtn.transport.log_delivery import slice_state_log_for_recipient
        assert cursors == cursor_trace(GameEngine, slice_state_log_for_recipient)

    duel = make_engine(GameEngine, cards, scale=True)
    scale = make_engine(GameEngine2v2, cards, scale=True)
    raw = model_bytes(scale)
    cases = {
        '1v1_base': operation_counts(duel, GameEngine.get_public_state, cards, runtime),
        '2v2_base': operation_counts(pickle.loads(raw), GameEngine2v2.get_public_state, cards, runtime),
        '2v2_trial': operation_counts(pickle.loads(raw), trial, cards, runtime),
    }
    assert cases == {'1v1_base': {'fee_lookup': 308, 'serialize': 156},
                     '2v2_base': {'fee_lookup': 1232, 'serialize': 856},
                     '2v2_trial': {'fee_lookup': 1232, 'serialize': 624}}, cases
    equal_round(raw, GameEngine2v2.get_public_state, trial, range(4))
    print(json.dumps({'contract': {'effects': effects, 'team_sha256': team, 'counts': cases,
                                   'urf_sha256': digest(encoded(special).encode()),
                                   'cursor_sha256': digest(encoded(cursors).encode()), 'log_entries': log_entries},
                      's4_log_adapter_matches': adapter_exists,
                      'timing': sample_timings(raw, GameEngine2v2.get_public_state, trial)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker.resolve())
        return
    oracle = NEXT.parent / 'GTN-audit-source'
    check_oracle(oracle)
    results = []
    for tree in (oracle, NEXT):
        run = subprocess.run((sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(tree)),
                             cwd=tree, env=safe_env(), encoding='utf-8', capture_output=True, timeout=30)
        if run.returncode != 0:
            raise RuntimeError(f'{tree.name}: execution failed ({run.returncode}):\n{run.stderr}')
        result = json.loads(run.stdout)
        results.append(result)
        print(tree.name, json.dumps(result, ensure_ascii=False, sort_keys=True))
    check_oracle(oracle)
    assert results[0]['contract'] == results[1]['contract']
    print('PASS: frozen oracle and GTN-next; recipient payloads, authoritative snapshots and cursor trace')


if __name__ == '__main__':
    main()
