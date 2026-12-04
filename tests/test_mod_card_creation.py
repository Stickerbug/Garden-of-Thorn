from dataclasses import replace
from pathlib import Path

import pytest

from cards import CARD_DEFS, DRAW_PER_TURN, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.content.mod_validation import validate_mod_v2
from mod_loader import load_mod
from mod_runtime_v2 import V2RuntimeError, eval_v2_value, run_v2_steps


@pytest.fixture
def vanilla(monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'mods' / 'Vanilla Cards.gtnmod'
    pack = load_mod(str(path), resolve_assets=False)
    assert not pack.errors, pack.errors
    for card in pack.cards:
        monkeypatch.setitem(CARD_DEFS, card.id, card.to_card_def())


@pytest.mark.parametrize('engine_type, target', [(GameEngine, 1), (GameEngine2v2, 2)])
def test_magic_yucca_creates_tagged_orbs_for_its_target_before_draw(vanilla, engine_type, target):
    engine = engine_type()
    engine.phase = 'action'
    engine.current_player = 0
    engine.round_num = 2
    owner = engine.players[0]
    recipient = engine.players[target]
    owner.elixir = 5
    owner.hand = [CardInstance('MagicYucca')]
    yucca_id = owner.hand[0].instance_id
    choice = {'target_player_id': target}
    maximum = recipient.max_magic
    if engine_type is GameEngine2v2:
        result = engine.play_card(0, yucca_id, target, choice)
    else:
        result = engine.play_card(0, yucca_id, choice)
    assert result['success'], result
    assert recipient.max_magic == maximum + 5
    flags = {'symbiosis', 'exile', 'ethereal', 'void'}
    assert [(card.def_id, card.instance_flags) for card in recipient.hand] == [('ManaOrb', flags)]

    recipient.deck = [CardInstance('Basic') for _ in range(4)]
    engine._start_player_turn(target)

    assert [(card.def_id, card.instance_flags) for card in recipient.hand[:2]] == [('ManaOrb', flags)] * 2
    assert [card.def_id for card in recipient.hand[2:]] == ['Basic'] * DRAW_PER_TURN
    assert not any(card.def_id == 'ManaOrb' for card in owner.hand)
    assert CARD_DEFS['ManaOrb'].flags == set()


@pytest.mark.parametrize('engine_type', [GameEngine, GameEngine2v2])
def test_created_instance_attributes_are_present_at_the_requested_position(vanilla, engine_type):
    engine = engine_type()
    player = engine.players[0]
    first, second, third = [CardInstance('Basic') for _ in range(3)]
    player.deck = [first, second, third]
    result = run_v2_steps(engine, {'source_player': 0}, [{
        'op': 'create_card', 'card': 'vanilla:manaorb', 'zone': 'deck', 'position': 3,
        'tags': ['vanilla:exile'], 'properties': {'charge_value': 2, 'cost_e': 0},
    }])
    assert result['success'], result
    orb = player.deck[2]
    assert player.deck == [first, second, orb, third]
    assert (orb.def_id, orb.charge_value, orb.cost_e) == ('ManaOrb', 2, 0)
    assert {'charge', 'exile'} <= orb.instance_flags


def test_hand_entry_observes_initialized_properties(vanilla):
    engine = GameEngine()
    entered = []
    engine.players[0]._enter_hand_callback = lambda owner, card: entered.append(
        (owner, card.charge_value, card.instance_flags.copy())
    )
    run_v2_steps(engine, {'source_player': 0}, [{
        'op': 'create_card', 'card': 'vanilla:manaorb', 'zone': 'hand',
        'properties': {'charge_value': 2}, 'tags': ['vanilla:ethereal'],
    }])
    assert entered == [(0, 2, {'charge', 'ethereal'})]


def test_invalid_destination_keeps_existing_card_in_its_zone(vanilla, monkeypatch):
    engine = GameEngine()
    player = engine.players[0]
    source, anchor = CardInstance('ManaOrb'), CardInstance('Basic')
    player.hand = [source]
    player.deck = [anchor]
    errors = []
    monkeypatch.setattr(engine, '_log_mod_runtime_error', lambda op, error, *_: errors.append(str(error)))
    step = {'op': 'move_card', 'zone': 'deck', 'position': 3, 'card': {'ref': 'current_card'}}
    engine._run_effect_list(0, source, [step], None, {})
    assert player.hand == [source] and player.deck == [anchor]
    assert len(errors) == 1
    step['position'] = {'before': {'ref': 'card_instance', 'instance_id': anchor.instance_id}}
    engine._run_effect_list(0, source, [step], None, {})
    assert player.hand == [] and player.deck == [source, anchor]


@pytest.mark.parametrize('zone, overflow, entered', [
    ('hand', 'skip', False), ('discard', 'discard', False), ('discard', 'enter', True),
])
def test_created_card_has_an_explicit_full_hand_policy(vanilla, zone, overflow, entered):
    engine = GameEngine()
    player = engine.players[0]
    player.hand = [CardInstance('Basic') for _ in range(player.hand_limit())]
    calls = []
    player._enter_hand_callback = lambda *args: calls.append(args)
    run_v2_steps(engine, {'source_player': 0}, [{
        'op': 'create_card', 'card': 'vanilla:manaorb', 'zone': 'hand', 'overflow': overflow,
    }])
    assert bool(calls) is entered
    assert [card.def_id for card in getattr(player, zone)].count('ManaOrb') == int(overflow != 'skip')


def test_mod_validation_reports_unsupported_creation_fields():
    document = {
        'format_version': 2, 'manifest': {'id': 'test', 'version': '1.0.0', 'name': 'Test'},
        'registries': {'cards': [{'id': 'test:maker', 'events': {'on_play': {'steps': [{
            'op': 'create_card', 'card': 'ManaOrb', 'zone': 'hand', 'position': 0,
            'count': 3, 'properties': {'typo': 2},
        }]}}}]},
    }
    errors = validate_mod_v2(document).errors
    assert all(any(field in error for error in errors) for field in (
        'on_play.steps[0].card', 'on_play.steps[0].position',
        'on_play.steps[0].count', 'on_play.steps[0].properties.typo',
    ))


@pytest.mark.parametrize(('old_op', 'current_op'), [
    ('damage', 'deal_damage'),
    ('defer_death_checks', 'defer_game_over'),
])
def test_retired_operations_report_the_canonical_name_on_both_paths(monkeypatch, old_op, current_op):
    step = {'op': old_op}
    document = {
        'format_version': 2, 'manifest': {'id': 'test', 'version': '1.0.0', 'name': 'Test'},
        'registries': {'cards': [{'id': 'test:maker', 'events': {'on_play': {'steps': [step]}}}]},
    }
    expected = f'已改名: {old_op}，请改用 {current_op}'
    assert any(expected in error for error in validate_mod_v2(document).errors)
    engine = GameEngine()
    with pytest.raises(V2RuntimeError, match=expected):
        run_v2_steps(engine, {'source_player': 0}, [step])
    errors = []
    monkeypatch.setattr(engine, '_log_mod_runtime_error', lambda op, error, *_: errors.append((op, str(error))))
    engine._run_effect_list(0, None, [step], None, {})
    assert errors == [(old_op, expected)]


def test_creation_and_count_resolve_namespaced_ids_by_the_declared_resource(vanilla, monkeypatch):
    definition = replace(CARD_DEFS['ManaOrb'], id='fixture:orb', v2_resource={'id': 'fixture:orb'})
    monkeypatch.setitem(CARD_DEFS, 'fixture:alias', definition)
    monkeypatch.setitem(CARD_DEFS, 'fixture:orb', definition)
    engine = GameEngine()
    errors = []
    monkeypatch.setattr(engine, '_log_mod_runtime_error', lambda _, error, *args: errors.append(str(error)))
    ctx = {'source_player': 0}

    for reference in ('ManaOrb', 'fixture:alias', 'fixture:orb'):
        run_v2_steps(engine, ctx, [{'op': 'create_card', 'zone': 'hand',
                                    'card': {'op': 'const', 'value': reference}}])

    assert [card.def_id for card in engine.players[0].hand] == ['fixture:orb']
    wanted = {'op': 'zone_count', 'zone': 'hand', 'filter': {'def_id': 'fixture:orb'}}
    assert eval_v2_value(engine, ctx, wanted) == 1
    assert eval_v2_value(engine, ctx, {**wanted, 'filter': {'def_id': 'fixture:alias'}}) == 0
    assert len(errors) == 2 and all(ref in err for ref, err in zip(('ManaOrb', 'fixture:alias'), errors))


@pytest.mark.parametrize('alias', ['legacy_id', 'def_id', 'runtime_id'])
def test_card_resource_rejects_alternate_definition_ids(alias):
    report = validate_mod_v2({
        'format_version': 2,
        'manifest': {'id': 'test', 'version': '1.0.0', 'name': 'Test'},
        'registries': {'cards': [{'id': 'test:maker', alias: 'Maker'}]},
    })
    assert any(f'registries.cards[0].{alias}' in error for error in report.errors)


def test_card_definition_id_and_snapshot_id_are_usable(vanilla):
    definition = CARD_DEFS['ManaOrb']
    assert definition.id == 'vanilla:manaorb'
    snapshot = CardInstance(definition.id).to_dict()
    assert snapshot['def_id'] == 'ManaOrb'
    assert CardInstance.from_dict(snapshot).card_def is definition


@pytest.mark.parametrize('engine_type, enemy', [(GameEngine, 1), (GameEngine2v2, 2)])
@pytest.mark.parametrize('source_id, extra_hits, count, swift, magic_swift', [
    ('Grapes', 4, 7, 0, 0), ('MagicGrapes', 0, 3, 0, 0),
    ('Peas', 30, 20, 0, 0), ('MagicPeas', 1, 4, 0, 0),
    ('Seed', 0, 1, 2, 0), ('MagicSeed', 0, 1, 0, 3),
])
def test_jungle_cards_grow_new_instances_on_top_of_the_deck(
    vanilla, monkeypatch, engine_type, enemy, source_id, extra_hits, count, swift, magic_swift,
):
    pack = load_mod(str(Path(__file__).resolve().parents[1] / 'mods' / 'Jungle Cards Addition.gtnmod'),
                    resolve_assets=False)
    assert not pack.errors, pack.errors
    for definition in pack.cards:
        monkeypatch.setitem(CARD_DEFS, definition.id, definition.to_card_def())
    engine = engine_type()
    engine.current_player = 0
    engine.phase = 'action'
    engine.round_num = 2
    player = engine.players[0]
    player.elixir = player.magic = 10
    source = CardInstance(source_id, extra_hits=extra_hits, power_value=9)
    player.hand = [source]
    previous_top = CardInstance('Basic')
    player.deck = [previous_top]
    target = 0 if source_id in ('Seed', 'MagicSeed') else enemy
    choice = {'target_player_id': target}
    if engine_type is GameEngine2v2:
        result = engine.play_card(0, source.instance_id, target, choice)
    else:
        result = engine.play_card(0, source.instance_id, choice)
    assert result['success'], result
    if result.get('needs_response'):
        assert engine.resolve_forced_response()['success']
    assert player.deck[-1] is previous_top
    assert len(player.deck) == count + 1
    for new_card in player.deck[:-1]:
        assert new_card.def_id == source_id and new_card is not source
        assert (new_card.extra_hits, new_card.power_value) == (0, 0)
        assert (new_card.swift_value, new_card.magic_swift_value) == (swift, magic_swift)
        assert {'sprout', 'exile'} <= new_card.flags


@pytest.mark.parametrize('engine_type', [GameEngine, GameEngine2v2])
def test_count_and_pick_use_the_same_resource_and_tag_filters(vanilla, engine_type):
    engine = engine_type()
    player = engine.players[0]
    first, plain, second = [CardInstance('ManaOrb') for _ in range(3)]
    first.instance_flags.add('charge')
    second.instance_flags.add('charge')
    player.hand = [first, plain, second]
    filters = {'def_id': 'vanilla:manaorb', 'require_flags': ['vanilla:charge']}
    count = {'op': 'zone_count', 'zone': 'hand', 'filter': filters}
    assert eval_v2_value(engine, {'source_player': 0}, count) == engine._eval_expr(0, count) == 2
    engine._run_effect_list(0, None, [{
        'op': 'move_card', 'zone': 'deck',
        'card': {'selector': 'zone_card', 'zone': 'hand', 'owner': 'self', 'filter': filters, 'index': 2},
    }], None, {})
    assert player.hand == [first, plain]
    assert player.deck[0] is second


def test_validation_rejects_ambiguous_count_filters():
    document = {
        'format_version': 2, 'manifest': {'id': 'test', 'version': '1.0.0', 'name': 'Test'},
        'registries': {'cards': [{'id': 'test:reader', 'events': {'on_play': {'steps': [{
            'op': 'set_var', 'name': 'count',
            'value': {'op': 'zone_count', 'zone': 'hand', 'filter': {'card_type': 'any'}},
        }]}}}]},
    }
    errors = validate_mod_v2(document).errors
    assert any('on_play.steps[0].value.filter.card_type' in error for error in errors)
