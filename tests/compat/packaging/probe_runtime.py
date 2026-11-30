"""Read-only smoke and registration evidence from a newly extracted runtime."""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import random
from pathlib import Path
import re
import sys
import zipfile


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def registration(case, init):
    import atomic_registry
    import mod_loader
    import mod_spec_v2
    import solo_local_runner as runner

    assert init['success']
    loadout = runner.initialize.v2_loadout
    assert loadout.ok
    files = [mod.filename for mod in mod_loader.load_all_mods(force=False)]
    allowed = runner.initialize.allowed_card_ids
    if case == 'official':
        assert 'Basic' in allowed and 'Vanilla Cards.gtnmod' in files
    else:
        assert files == ['A Package.gtnmod', 'Z Base.json'], files
        assert loadout.load_order == ['fixture_base', 'fixture_package'], loadout.load_order
        assert list(loadout.registries['cards']) == ['fixture_base:allowed', 'fixture_base:blocked', 'fixture_package:hidden']
        assert 'fixture_base:allowed' in allowed
        assert {'fixture_base:blocked', 'fixture_package:hidden', 'fixture_upper:ignored_by_loader'}.isdisjoint(allowed)
        assert runner._DISABLED_MOD_IDS == {'fixture_package'}
    root = Path(runner.__file__).resolve().parent
    assert Path(atomic_registry.__file__).resolve().parent == root
    modules = [name for name, module in sys.modules.items()
               if getattr(module, '__file__', None) and Path(module.__file__).resolve().parent == root]
    assert all(name not in sys.modules for name in ('app', 'solo_local_bundle', 'gtn.content.solo_local_bundle'))
    atoms = sorted(atomic_registry.engine_atomic_ops())
    valid_logic = sorted(mod_spec_v2.VALID_LOGIC_OPS)
    assert atoms and valid_logic
    return dict(init=init, mod_load_order=loadout.load_order, mod_files=files,
                atomic_source_files=[(name, (root / name).is_file()) for name in atomic_registry.ENGINE_MODULES],
                engine_atoms=len(atoms), engine_atoms_sha256=digest(atoms),
                valid_logic=len(valid_logic), valid_logic_sha256=digest(valid_logic),
                loadout_sha256=loadout.loadout_hash, allowed_sha256=digest(sorted(allowed)),
                ordered_registries_sha256=digest([(key, list(rows)) for key, rows in loadout.registries.items()]),
                ordered_card_defs_sha256=digest(list(runner.CARD_DEFS)), runtime_modules=modules)


def deck(case, *, counter=False):
    card = 'Basic' if case == 'official' else 'fixture_base:allowed'
    return {'deck0': [card] * 15, 'deck1': ['Bubble' if counter else card] * 15}


def counter_state(result, names, viewer, *, current=0, round_num=1):
    events = result['events']
    assert [event for event, _ in events] == names, events
    state = dict(events)['solo_state']
    assert state['phase'] == 'action' and state['solo'] is True and state['local_engine'] is True
    assert (state['your_id'], state['current_player'], state['round_num']) == (viewer, current, round_num)
    assert (state['you']['player_id'], state['opponent']['player_id']) == (viewer, 1 - viewer)
    for zone in ('hand', 'deck', 'discard', 'exile'):
        assert isinstance(state['you'][zone], list) and zone not in state['opponent']
        assert type(state['opponent'][zone + '_count']) is int
    assert re.fullmatch('solo-local:[0-9a-f]{12}', state['match_key'])
    assert state['log_start'] + len(state['log']) == state['log_total']
    return state


def response_card(cards, name):
    card = next(card for card in cards if card['def_id'] == name)
    assert type(card['instance_id']) is int
    return card['instance_id']


def counter_play(start):
    state = counter_state(start, ['game_phase', 'solo_state'], 0)
    assert all(state.get(key) is None for key in ('pending_choice', 'pending_response', 'pending_v2_ui'))
    return {'card_instance_id': response_card(state['you']['hand'], 'Basic'), 'target_player_id': 1}


def counter_response(played, *, round_num=1):
    state = counter_state(played, ['solo_state', 'response_request'], 1, round_num=round_num)
    request = played['events'][-1][1]
    assert (request['player_id'], request['target_player_id'], request['card']['def_id']) == (0, 1, 'Basic')
    assert state['pending_response']['player_id'] == 0 and request['damage_prediction']
    bubble = response_card(request['counter_cards'], 'Bubble')
    assert any(card['def_id'] == 'Bubble' and card['instance_id'] == bubble for card in state['you']['hand'])
    return {'card_instance_id': bubble}


def counter_receipt(start, played, resolved):
    a, b = start['events'][-1][1], played['events'][0][1]
    after = counter_state(resolved, ['solo_state'], 0)
    assert all(after.get(key) is None for key in ('pending_choice', 'pending_response', 'pending_v2_ui'))
    assert after['opponent']['health'] == b['you']['health'] and after['opponent']['elixir'] == b['you']['elixir'] - 2
    assert after['log_gen'] > b['log_gen'] and after['log_start'] == 0
    assert a['match_key'] == b['match_key'] == after['match_key']
    for state in (a, b, after):
        state['match_key'] = 'solo-local:<normalized>'
    raw = json.dumps([start, played, resolved], sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return dict(sha256=hashlib.sha256(raw).hexdigest(), transcript=[start, played, resolved],
                event_names=[[name for name, _ in item['events']] for item in (start, played, resolved)],
                viewers=[a['your_id'], b['your_id'], after['your_id']],
                defender_health=[b['you']['health'], after['opponent']['health']],
                defender_elixir=[b['you']['elixir'], after['opponent']['elixir']],
                log_generations=[a['log_gen'], b['log_gen'], after['log_gen']])


def turn_start_receipt(resolved, end_a, end_b):
    before = counter_state(resolved, ['solo_state'], 0)
    b = counter_state(end_a, ['solo_state'], 1, current=1)
    a = counter_state(end_b, ['solo_state'], 0, current=0, round_num=2)
    previous = before
    for state in (b, a):
        assert state['game_over'] is False
        assert all(state[key] is None for key in ('pending_choice', 'pending_response', 'pending_v2_ui'))
        assert state['match_key'] == before['match_key']
        assert state['log_gen'] >= previous['log_gen']
        assert state['log_start'] == (previous['log_total'] if state['log_gen'] == previous['log_gen'] else 0)
        previous = state
    assert (b['you']['health'], b['opponent']['health']) == (before['opponent']['health'], before['you']['health'])
    assert (a['you']['health'], a['opponent']['health']) == (b['opponent']['health'], b['you']['health'])
    for state in (b, a):
        state['match_key'] = 'solo-local:<normalized>'
    raw = json.dumps([end_a, end_b], sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return dict(sha256=hashlib.sha256(raw).hexdigest(), transcript=[end_a, end_b],
                event_names=[[name for name, _ in item['events']] for item in (end_a, end_b)],
                viewers=[b['your_id'], a['your_id']], rounds=[b['round_num'], a['round_num']],
                log_generations=[b['log_gen'], a['log_gen']])


def synthetic_start_receipt(started):
    state = counter_state(started, ['game_phase', 'solo_state'], 0)
    state['match_key'] = 'solo-local:<normalized>'
    raw = json.dumps(started, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return dict(sha256=hashlib.sha256(raw).hexdigest(), transcript=started)


def next_attack_play(ended):
    state = counter_state(ended, ['solo_state'], 0, round_num=2)
    return {'card_instance_id': response_card(state['you']['hand'], 'Basic'), 'target_player_id': 1}


def attack_receipt(ended, played, resolved):
    before = counter_state(ended, ['solo_state'], 0, round_num=2)
    b = counter_state(played, ['solo_state', 'response_request'], 1, round_num=2)
    a = counter_state(resolved, ['solo_state'], 0, round_num=2)
    assert all(a[key] is None for key in ('pending_choice', 'pending_response', 'pending_v2_ui'))
    assert b['you']['health'] == before['opponent']['health'] == 100 and a['opponent']['health'] == 92
    assert a['opponent']['elixir'] == b['you']['elixir']
    assert a['you']['elixir'] == before['you']['elixir'] - 1
    assert before['match_key'] == b['match_key'] == a['match_key']
    for previous, state in ((before, b), (b, a)):
        assert not state['game_over'] and state['log_gen'] >= previous['log_gen']
        assert state['log_start'] == (previous['log_total'] if state['log_gen'] == previous['log_gen'] else 0)
    for state in (b, a):
        state['match_key'] = 'solo-local:<normalized>'
    raw = json.dumps([played, resolved], sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return dict(sha256=hashlib.sha256(raw).hexdigest(), transcript=[played, resolved],
                event_names=[[name for name, _ in item['events']] for item in (played, resolved)],
                viewers=[b['your_id'], a['your_id']], defender_health=[b['you']['health'], a['opponent']['health']],
                defender_elixir=[b['you']['elixir'], a['opponent']['elixir']],
                log_generations=[b['log_gen'], a['log_gen']])


def rules_module(name, namespace_layout):
    return f'gtn.rules.{name}' if namespace_layout else f'gtn_rules.{name}'


def extracted_rule_module(name):
    import solo_local_runner

    root = Path(solo_local_runner.__file__).resolve().parent
    package = name.rpartition('.')[0]
    if package == 'gtn.rules':
        initializer = root / 'gtn/__init__.py'
        assert Path(sys.modules['gtn'].__file__).resolve() == initializer and initializer.read_bytes() == b''
        assert 'gtn_rules' not in sys.modules
    pkg, module = sys.modules[package], sys.modules[name]
    initializer = root.joinpath(*package.split('.'), '__init__.py')
    helper = root.joinpath(*name.split('.')).with_suffix('.py')
    assert Path(pkg.__file__).resolve() == initializer and initializer.read_bytes() == b''
    assert Path(module.__file__).resolve() == helper
    return root, helper, module


def atomic_catalog_receipt(expect_rules, *, namespace_layout=False):
    import atomic_registry

    name = rules_module('atomic_catalog', namespace_layout)
    if not expect_rules:
        assert name not in sys.modules and not hasattr(atomic_registry, 'ENGINE_ATOM_NAMES')
        return None
    root, helper, module = extracted_rule_module(name)
    names = module.ENGINE_ATOM_NAMES
    assert names is atomic_registry.ENGINE_ATOM_NAMES and type(names) is tuple
    assert len(names) == len(set(names)) == 46
    assert atomic_registry.engine_atomic_ops() == set(names).union(atomic_registry.EXTRA_PUBLIC_OPS)
    return dict(module=name, path=helper.relative_to(root).as_posix(), atoms=len(names))


def observe_rule(name, function_name, expect_rules):
    import game_engine

    if not expect_rules:
        assert name.rpartition('.')[0] not in sys.modules and name not in sys.modules
        return lambda: None

    root, helper, module = extracted_rule_module(name)
    function = getattr(module, function_name)
    assert function is getattr(game_engine, function_name) and function.__module__ == name
    assert Path(function.__code__.co_filename).resolve() == helper
    calls = 0

    def observe(frame, event, arg):
        nonlocal calls
        if event == 'call' and frame.f_code is function.__code__:
            calls += 1

    assert sys.getprofile() is None
    sys.setprofile(observe)

    def receipt():
        sys.setprofile(None)
        assert calls == 1, ('extracted helper calls', name, calls)
        return dict(module=name, path=helper.relative_to(root).as_posix(),
                    signature=str(inspect.signature(function)), calls=calls)

    return receipt


def observe_response(expect_rules, *, namespace_layout=False):
    return observe_rule(rules_module('counter_resolution', namespace_layout), 'resolve_accepted_counter', expect_rules)


def observe_turn_start(expect_rules, *, namespace_layout=False):
    return observe_rule(rules_module('turn_start', namespace_layout), 'apply_common_turn_start', expect_rules)


def observe_attack(expect_rules, *, namespace_layout=False):
    return observe_rule(rules_module('attack_hit_scaling', namespace_layout),
                        'scale_outgoing_attack_hit_after_power', expect_rules)


def event_names(result):
    names = [entry[0] for entry in result['events']]
    assert names[0] == 'game_phase' and 'solo_state' in names and 'server_error' not in names, names
    return names


def text_moderation_receipt(*, namespace_layout: bool) -> dict:
    """Check the lazy runtime policy against the ZIP's existing no-assets fallback."""
    from mod_runtime_v2 import _moderate_ui_text
    from solo_local_runner import __file__ as runner_file

    root = Path(runner_file).resolve().parent
    ordinary, synthetic = 'Basic card', 'test contact 13900000000'
    results = {
        'clear': list(_moderate_ui_text(ordinary, 'mask')),
        'masked': list(_moderate_ui_text(synthetic, 'mask')),
        'rejected': list(_moderate_ui_text(synthetic, 'reject')),
        'bypassed': list(_moderate_ui_text(synthetic, 'off')),
    }
    assert results == {
        'clear': [True, ordinary], 'masked': [True, 'test contact ***'],
        'rejected': [False, 'rejected'], 'bypassed': [True, synthetic],
    }, results
    names = ('moderation', 'gtn.content.text_moderation')
    name, other = names[::(-1 if namespace_layout else 1)]
    helper = sys.modules[name]  # loaded by the actual lazy call, not this probe
    assert other not in sys.modules
    assert Path(helper.__file__).resolve() == root / (name.replace('.', '/') + '.py')
    for attr, asset in (('DEFAULT_RULES_PATH', 'moderation_rules.json'),
                        ('DEFAULT_MANUAL_PATH', 'moderation_manual.json'),
                        ('DEFAULT_T2S_PATH', 'moderation_t2s.json')):
        path = Path(getattr(helper, attr)).resolve()
        assert path == root / 'static' / 'data' / asset and not path.exists(), path
    return {**results, 'bundled_assets': False}


def main():
    archive, extract_to, case = sys.argv[1:4]
    modes = sys.argv[4:]
    assert modes in ([], ['oracle-counter'], ['shared-counter'], ['oracle-turn-start'], ['turn-start'],
                     ['oracle-structure-batch3'], ['structure-batch3'], ['namespace-layout'])
    mode = modes[0] if modes else None
    namespace_layout = mode == 'namespace-layout'
    counter = mode is not None and case == 'official'
    candidate_batch3 = mode in ('structure-batch3', 'namespace-layout')
    batch3 = candidate_batch3 or mode == 'oracle-structure-batch3'
    turn = counter and (batch3 or mode in ('oracle-turn-start', 'turn-start'))
    candidate_turn = candidate_batch3 or mode == 'turn-start'
    scratch = Path.cwd().resolve()
    flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def audit(event, args):
        if event.startswith(('socket.', 'sqlite3.', 'subprocess.')) or event in (
                'os.system', 'os.exec', 'os.posix_spawn', 'os.startfile'):
            raise PermissionError('runtime smoke must be offline and contain no DB: ' + event)
        if event == 'open' and int(args[2] or 0) & flags:
            if not Path(os.fsdecode(args[0])).resolve().is_relative_to(scratch):
                raise PermissionError('runtime smoke writes only to scratch')

    sys.addaudithook(audit)
    with zipfile.ZipFile(archive) as handle:
        assert handle.testzip() is None
        handle.extractall(extract_to)
    sys.path.insert(0, extract_to)
    import solo_local_runner as runner
    assert Path(runner.__file__).resolve().parent == Path(extract_to).resolve()
    init = json.loads(runner.initialize('{}'))
    result = registration(case, init)
    if batch3:
        result['catalog_abi'] = atomic_catalog_receipt(candidate_batch3, namespace_layout=namespace_layout)
    random.seed(42)
    def dispatch(event, payload):
        return json.loads(runner.dispatch(event, json.dumps(payload)))

    started = dispatch('solo_start', deck(case, counter=counter))
    result['start_event_names'] = event_names(started)
    if batch3 and not counter:
        result['synthetic_start'] = synthetic_start_receipt(started)
    if counter:
        played = dispatch('solo_play_card', counter_play(started))
        payload = counter_response(played)
        finish = observe_response(mode == 'shared-counter' or candidate_turn, namespace_layout=namespace_layout)
        resolved = dispatch('solo_response', payload)
        result['counter_abi'] = finish()
        if turn:
            turns, abis = [], []
            for _ in range(2):
                finish_turn = observe_turn_start(candidate_turn, namespace_layout=namespace_layout)
                turns.append(dispatch('solo_end_turn', {}))
                abis.append(finish_turn())
            if batch3:
                attack = dispatch('solo_play_card', next_attack_play(turns[-1]))
                counter_response(attack, round_num=2)  # a real Bubble was offered, not used
                finish_attack = observe_attack(candidate_batch3, namespace_layout=namespace_layout)
                hit = dispatch('solo_response', {'card_instance_id': None})
                result['attack_abi'] = finish_attack()
                result['attack'] = attack_receipt(turns[-1], attack, hit)
            result['turn_start'] = turn_start_receipt(resolved, *turns)
            result['turn_start_abi'] = abis
        result['counter'] = counter_receipt(started, played, resolved)
    result['text_moderation'] = text_moderation_receipt(namespace_layout=namespace_layout)
    result['python'] = list(sys.version_info[:3])
    print('GTN_PACKAGING_RESULT=' + json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
