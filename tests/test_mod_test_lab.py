import json
from pathlib import Path
import subprocess
import sys

import pytest


RUNNER = Path(__file__).resolve().parents[1] / 'tools' / 'mod_test_lab.py'


def run_lab(mode, generated_card=None, *, delayed=False, turns=0, steps=None,
            card='lab:maker', players=None, actions=(), components=(), event_fields=None, extra_cards=(),
            patches=(), hooks=(), tags=(), opening_events=()):
    create = {'op': 'create_card', 'card': generated_card, 'zone': 'deck', 'position': 2,
              'tags': ['vanilla:exile'], 'properties': {'charge_value': 2}}
    step = {'op': 'schedule', 'event': 'target_turn_end', 'body': [create]} if delayed else create
    request = {
        'mode': mode, 'card': card, 'turns': turns, 'actions': actions,
        'players': [{'elixir': 5, 'magic': 2, 'deck': ['vanilla:basic']}] if players is None else players,
        'mod': {
            'format_version': 2,
            'manifest': {'id': 'lab', 'version': '1.0.0', 'api_version': '2.0', 'name': 'Lab'},
            'registries': {'cards': [{
                'id': 'lab:maker', 'name_cn': '试作', 'cost_e': 2,
                'events': {'on_play': {**(event_fields or {}), 'steps': [step] if steps is None else steps}},
            }, *extra_cards], 'ui_components': components, 'tags': tags, 'opening_events': opening_events},
            'patches': patches,
            'event_hooks': hooks,
        },
    }
    completed = subprocess.run([sys.executable, '-I', '-B', str(RUNNER)], input=json.dumps(request),
                               text=True, capture_output=True, timeout=15, check=True)
    return json.loads(completed.stdout)


@pytest.mark.parametrize('mode, seats', [('1v1', 2), ('2v2', 4)])
def test_lab_pays_for_and_resolves_a_play_with_the_real_engine(mode, seats):
    report = run_lab(mode, 'vanilla:manaorb')
    assert report['success'], report['errors']
    assert not report['pending']
    assert len(report['after']) == seats
    assert report['before'][0]['elixir'] == 5
    player = report['after'][0]
    assert player['elixir'] == 3 and not player['hand']
    assert [card['def_id'] for card in player['deck']] == ['Basic', 'ManaOrb']
    orb = player['deck'][1]
    assert orb['charge_value'] == 2 and set(orb['instance_flags']) == {'charge', 'exile'}
    assert any('试作' in line for line in report['log'])
    trace, = report['trace']
    assert (trace['event'], trace['op'], trace['seat'], trace['outcome']) == ('on_play', 'create_card', 0, 'settled')
    assert trace['changes']['cards'][str(orb['instance_id'])]['after']['id'] == 'vanilla:manaorb'


def test_lab_runs_authored_opening_recovery_in_the_selected_seats_turn():
    event_id = 'lab:recovery'
    report = run_lab(
        '1v1', steps=[], players=[{}, {'elixir': 2, 'magic': 0, 'hand': ['vanilla:rose'], 'opening_event': event_id}],
        actions=[{'action': 'end_turn', 'seat': 0}, {'action': 'play', 'seat': 1, 'target': 1, 'index': 0}],
        opening_events=[{'id': event_id, 'payment_bonus': {'resource': 'm', 'amount': 2}, 'events': {
            'on_apply': {'steps': [{'op': 'log', 'message': '回能事件已应用'}]},
            'on_elixir_recovery': {
                'condition': {'op': 'compare', 'a': {'op': 'event_value'}, 'operator': '=', 'b': 5},
                'steps': [{'op': 'modify_event_value', 'mode': 'add', 'value': 2}],
            },
        }}],
    )
    assert report['success'], report['errors']
    assert report['after'][1]['elixir'] == 8 and report['after'][1]['magic'] == 2
    assert [(step['event'], step['seat']) for step in report['trace'] if step['event'].startswith('opening_event.')] == [
        ('opening_event.on_apply', 1), ('opening_event.on_elixir_recovery', 1),
        ('opening_event.payment_bonus', 1),
    ]


def test_lab_creates_and_copies_equipment_at_an_instance_position():
    destination = {'zone': 'equipment', 'target': 2}
    last_created = {'ref': 'last_created_card'}
    report = run_lab('2v2', steps=[
        {'op': 'create_card', 'card': 'vanilla:leaf', **destination},
        {'op': 'create_card', 'card': 'vanilla:yucca', **destination, 'effect_target': 3,
         'position': {'before': last_created}, 'properties': {'charge_value': 2}},
        {'op': 'copy_card', 'card': last_created, **destination,
         'position': {'after': last_created}, 'tags': ['vanilla:exile']},
    ])
    assert report['success'], report['errors']
    equipment = report['after'][2]['equipment']
    assert [card['def_id'] for card in equipment] == ['Yucca', 'Yucca', 'Leaf']
    assert [card['charge_value'] for card in equipment[:2]] == [2, 2]
    assert equipment[0]['instance_id'] != equipment[1]['instance_id']
    assert set(equipment[1]['instance_flags']) == {'charge', 'exile'}
    for row, card, target in zip(report['trace'], (equipment[2], *equipment[:2]), (2, 3, 2), strict=True):
        change = row['changes']['cards'][str(card['instance_id'])]
        assert change['after']['equipment']['effect_target'] == target


def test_lab_moves_and_reorders_the_same_equipment_instance():
    destination = {'zone': 'equipment', 'target': 2}
    instance = {'ref': 'last_created_card'}
    report = run_lab('2v2', steps=[
        {'op': 'create_card', 'card': 'vanilla:leaf', **destination},
        {'op': 'create_card', 'card': 'vanilla:yucca', 'zone': 'hand'},
        {'op': 'move_card', 'card': instance, **destination, 'effect_target': 3,
         'position': 'top', 'log': False},
        {'op': 'move_card', 'card': instance, **destination, 'position': 'bottom'},
    ])
    assert report['success'], report['errors']
    leaf, yucca = report['after'][2]['equipment']
    assert (leaf['def_id'], yucca['def_id']) == ('Leaf', 'Yucca')
    card_key = str(yucca['instance_id'])
    _, create_card, place_card, reorder_card = report['trace']
    assert card_key in create_card['changes']['cards']
    placed = place_card['changes']['cards'][card_key]
    assert placed['zone'] == {'before': 'hand', 'after': 'equipment'}
    assert placed['equipment']['after']['effect_target'] == 3
    reordered = reorder_card['changes']['cards'][card_key]
    assert reordered == {'index': {'before': 0, 'after': 1}}
    assert not any('装备了丝兰' in line for line in report['log'])


def test_lab_randomly_moves_only_a_matching_card_and_applies_its_tags():
    report = run_lab('1v1', steps=[{
        'op': 'move_card', 'mode': 'random', 'zone': 'hand', 'source_zone': 'deck',
        'amount': 1, 'filter': {'card_type': 'bloom'}, 'tags': ['vanilla:exile'], 'log': False,
    }], players=[{'deck': ['vanilla:basic', 'vanilla:rose', 'vanilla:leaf']}])
    assert report['success'], report['errors']
    player = report['after'][0]
    assert [card['def_id'] for card in player['deck']] == ['Basic', 'Leaf']
    moved, = player['hand']
    assert moved['def_id'] == 'Rose' and 'exile' in moved['instance_flags']


def test_lab_rejects_ambiguous_and_retired_movement_fields():
    report = run_lab('1v1', steps=[
        {'op': 'move_card', 'mode': 'move_set', 'zone': 'deck'},
        {'op': 'move_card', 'zone': 'deck', 'target_zone': 'discard', 'owner': 'self', 'silent': True},
        {'op': 'move_card', 'mode': 'random', 'zone': 'hand', 'source_zone': 'deck', 'count': 2, 'tag': 'charge'},
        {'op': 'move_card', 'mode': 'batch', 'zone': 'discard', 'source_zone': 'hand',
         'cards': {'ref': 'selected_cards'}},
    ])
    assert not report['success']
    for index, fields in enumerate((('mode',), ('target_zone', 'owner', 'silent'), ('count', 'tag'), ('cards',))):
        for field in fields:
            assert any(f'steps[{index}].{field}' in error for error in report['errors'])


def test_lab_draws_and_changes_a_selected_card_with_canonical_values():
    card = {'selector': 'zone_card', 'zone': 'hand', 'owner': 'self',
            'filter': {'def_id': 'vanilla:basic'}}
    report = run_lab('1v1', steps=[
        {'op': 'draw', 'amount': 2, 'as': 'drawn'},
        {'op': 'card_prop_change', 'mode': 'add', 'card': card,
         'property': 'power_value', 'value': {'op': 'var', 'name': 'drawn'}},
        {'op': 'card_prop_change', 'mode': 'mul', 'card': card, 'property': 'power_value', 'value': 2},
    ], players=[{'deck': ['vanilla:basic', 'vanilla:rose']}])
    assert report['success'], report['errors']
    assert len(report['after'][0]['hand']) == 2
    assert next(card for card in report['after'][0]['hand'] if card['def_id'] == 'Basic')['power_value'] == 4


def test_lab_rejects_retired_numeric_step_parameters():
    report = run_lab('1v1', steps=[
        {'op': 'draw', 'count': 2, 'use_hooks': False},
        {'op': 'card_prop_change', 'mode': 'add', 'prop': 'power_value', 'amount': 2},
        {'op': 'resource_op', 'mode': 'spend', 'resource': 'magic', 'delta': 2},
        {'op': 'snapshot', 'owner': 'self', 'max_base': 1},
    ])
    assert not report['success']
    for index, fields in enumerate((('count', 'use_hooks'), ('prop', 'amount'), ('resource', 'delta'),
                                    ('owner', 'max_base'))):
        for field in fields:
            assert any(f'steps[{index}].{field}' in error for error in report['errors'])


def test_lab_activates_magic_corruption_before_removing_the_unique_duplicate():
    report = run_lab('1v1', card='void:magic_corruption', steps=[],
                     players=[{'magic': 10, 'hand': ['vanilla:corruption']}])
    assert report['success'], report['errors']
    player = report['after'][0]
    assert not player['equipment']
    assert [card['def_id'] for card in player['hand']] == ['Corruption', 'Void']
    create, activate = [row for row in report['trace'] if row['op'] in ('create_card', 'equipment_prop_change')]
    instance = next(card for card in player['exile'] if card['def_id'] == 'Corruption')
    instance_id = str(instance['instance_id'])
    assert create['changes']['cards'][instance_id]['after']['zone'] == 'equipment'
    effect_change = activate['changes']['cards'][instance_id]['equipment']['corruption_active']
    assert effect_change == {'before': False, 'after': True}


@pytest.mark.parametrize('mode, target', [('1v1', 1), ('2v2', 2)])
@pytest.mark.parametrize('health, lethal', [(3, True), (30, False)])
def test_lab_requires_a_lethal_unopposed_play_for_an_authored_response(mode, target, health, lethal):
    players = [{} for _ in range(target + 1)]
    players[target] = {'health': health, 'hand': ['lab:last_resort']}
    report = run_lab(mode, card='vanilla:basic', players=players, steps=[],
                     actions=[{'action': 'response', 'seat': target, 'index': 0}] if lethal else [],
                     extra_cards=[{
                         'id': 'lab:last_resort', 'card_type': 'guard', 'response_trigger': 'targeted',
                         'events': {'on_response': {'requires_lethal': True,
                                                   'steps': [{'op': 'log', 'message': '反制已结算'}]}},
                     }])
    assert report['success'], report['errors']
    assert not report['pending']
    assert bool(report['after'][target]['hand']) is not lethal
    assert any('反制已结算' in line for line in report['log']) is lethal
    if lethal:
        assert report['replay'][-1]['success']


def test_lab_traces_stacking_armor_and_independent_immunity_from_authored_equipment():
    projections = {
        'lab:shield': {'armor': 3},
        'lab:ward': {
            'armor': 2, 'status_immunity': 2,
            'max_health': 6, 'max_elixir': 2, 'max_magic': 4,
        },
    }
    report = run_lab(
        '2v2',
        steps=[{'op': 'create_card', 'zone': 'equipment', 'card': card} for card in projections],
        extra_cards=[{
            'id': card, 'card_type': 'root',
            'events': {'on_equipment_projection': {'while_equipped': projection}},
        } for card, projection in projections.items()],
    )
    assert report['success'], report['errors']
    first, second = [row['changes']['players']['0'] for row in report['trace']]
    assert first['armor'] == {'before': 0, 'after': 3}
    assert 'statuses' not in first
    assert second['armor'] == {'before': 3, 'after': 5}
    assert second['statuses']['status_immune'] == {'before': None, 'after': 2}
    for stat, amount in (('base_max_health', 6), ('max_health', 6), ('max_elixir', 2), ('max_magic', 4)):
        change = second[stat]
        assert change['after'] - change['before'] == amount
    assert second.keys().isdisjoint({'health', 'elixir', 'magic'})


def test_lab_reports_invalid_equipment_projection_fields_before_play():
    report = run_lab('1v1', 'vanilla:manaorb', extra_cards=[{
        'id': 'lab:ward', 'card_type': 'root', 'events': {'on_equipment_projection': {
            'while_equipped': {'armor': -1, 'status_immunity': True, 'unknown': False},
        }},
    }])
    assert not report['success']
    for field in ('armor', 'status_immunity', 'unknown'):
        assert any(f'registries.cards[1].events.on_equipment_projection.while_equipped.{field}' in error
                   for error in report['errors'])


def test_lab_applies_armor_from_a_declared_status_and_keeps_spent_armor():
    anchor = {'op': 'create_card', 'zone': 'equipment', 'card': 'lab:anchor'}
    report = run_lab('2v2', steps=[
        {'op': 'create_card', 'zone': 'equipment', 'card': 'lab:conditional'},
        {'op': 'status_op', 'action': 'add', 'status': 'hel:luck', 'amount': 1},
        anchor,
        {'op': 'player_stat_change', 'mode': 'set', 'stat': 'armor', 'value': 1},
        anchor,
    ], extra_cards=[
        {'id': 'lab:conditional', 'card_type': 'root', 'events': {'on_equipment_projection': {
            'while_equipped': {'armor_by_status': {'status': 'hel:luck', 'present': 5, 'absent': 2}},
        }}},
        {'id': 'lab:anchor', 'card_type': 'root'},
    ])
    assert report['success'], report['errors']
    armor_changes = [
        armor for row in report['trace']
        if (armor := row['changes'].get('players', {}).get('0', {}).get('armor'))
    ]
    assert armor_changes == [
        {'before': 0, 'after': 2}, {'before': 2, 'after': 5}, {'before': 5, 'after': 1},
    ]
    assert report['after'][0]['armor'] == 1


def test_lab_links_conditioned_armor_to_a_known_status_before_play():
    report = run_lab('1v1', 'vanilla:manaorb', extra_cards=[{
        'id': 'lab:conditional', 'card_type': 'root', 'events': {'on_equipment_projection': {
            'while_equipped': {'armor_by_status': {'status': 'lab:missing', 'present': 2}},
        }},
    }])
    assert not report['success']
    assert any('while_equipped.armor_by_status.status' in error and 'lab:missing' in error
               for error in report['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_resolves_declared_equipment_at_each_turn_start_phase(mode, enemy):
    phases = {
        'before_draw': {'op': 'create_card', 'card': 'vanilla:manaorb', 'target': 'target',
                        'zone': 'deck', 'position': 'top'},
        'after_draw': {'op': 'log', 'message': '{target}已抽牌'},
        'before_status_damage': {'op': 'health_op', 'mode': 'heal', 'target': 'target', 'amount': 3},
        'normal': {'op': 'health_op', 'mode': 'heal', 'target': 'target', 'amount': 2},
    }
    players = [{} for _ in range(enemy)]
    players.append({'health': 60, 'poison': 4, 'deck': ['vanilla:basic', 'vanilla:basic']})
    report = run_lab(mode, players=players, actions=[{'action': 'end_turn', 'seat': 0}],
                     steps=[{'op': 'create_card', 'zone': 'equipment', 'card': f'lab:{timing}',
                             'effect_target': enemy} for timing in phases],
                     extra_cards=[{'id': f'lab:{timing}', 'card_type': 'root', 'events': {
                         'on_target_turn_start': {'timing': timing, 'steps': [effect]},
                     }} for timing, effect in phases.items()])
    assert report['success'], report['errors']
    assert report['after'][enemy]['hand'][0]['def_id'] == 'ManaOrb'
    events = [event for event in report['trace'] if event['event'] == 'on_target_turn_start']
    assert [event['op'] for event in events] == ['create_card', 'log', 'health_op', 'health_op']
    before_damage, normal = [event['changes']['players'][str(enemy)]['health'] for event in events[2:]]
    assert before_damage == {'before': 60, 'after': 63}
    assert normal['before'] < before_damage['after']
    assert normal['after'] == normal['before'] + 2


def test_lab_rejects_unsupported_equipment_turn_start_timing():
    report = run_lab('1v1', 'vanilla:manaorb', event_fields={'timing': 'before_draw'}, extra_cards=[{
        'id': 'lab:ward', 'card_type': 'root', 'events': {
            'on_target_turn_start': {'timing': 'draw_end', 'steps': []},
        },
    }])
    assert not report['success']
    for event in ('on_play', 'on_target_turn_start'):
        assert any(f'.events.{event}.timing' in error for error in report['errors'])


def test_lab_rejects_retired_equipment_turn_start_events():
    report = run_lab('1v1', 'vanilla:manaorb', extra_cards=[{
        'id': 'lab:ward', 'card_type': 'root', 'events': {
            'on_owner_turn_start': {'steps': []},
            'on_target_turn_before_draw': {'steps': []},
            'target_turn_start_after_draw': {'steps': []},
        },
    }])
    assert not report['success']
    for field in ('on_owner_turn_start', 'on_target_turn_before_draw', 'target_turn_start_after_draw'):
        assert any(f'.events.{field} 已移除' in error for error in report['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_stacks_authored_draw_damage_as_one_hit_per_draw(mode, enemy):
    players = [{'hand': ['lab:trap']}, *[{} for _ in range(enemy - 1)]]
    players.append({'health': 60, 'deck': ['vanilla:basic']})
    report = run_lab(
        mode, card='lab:trap', steps=[], players=players,
        actions=[{'action': 'play', 'seat': 0, 'target': enemy, 'index': 0},
                 {'action': 'end_turn', 'seat': 0}],
        extra_cards=[{'id': 'lab:trap', 'name_cn': '测试藤蔓', 'card_type': 'root', 'events': {
            'on_play': {'steps': [{'op': 'move_card', 'zone': 'equipment', 'effect_target': enemy}]},
            'on_equipment_projection': {
                'draw_damage': {'amount': 3, 'damage_tag': 'lab:vine'},
            },
            'on_target_turn_start': {'timing': 'before_draw', 'steps': [
                {'op': 'equipment_op', 'mode': 'arm_draw_damage'},
            ]},
        }}],
    )
    assert report['success'], report['errors']
    assert report['after'][enemy]['health'] == 54
    assert [line for line in report['log'] if '点测试藤蔓伤害' in line] == [
        f'玩家{enemy + 1}受到6点测试藤蔓伤害（H=60→54）',
    ]
    assert [row['op'] for row in report['trace'] if row['event'] == 'on_target_turn_start'] == [
        'equipment_op', 'equipment_op',
    ]


def test_lab_validates_draw_damage_before_running_its_projection():
    report = run_lab('1v1', 'vanilla:manaorb', extra_cards=[{
        'id': 'lab:trap', 'card_type': 'root', 'events': {'on_equipment_projection': {
            'draw_damage': {'amount': -1, 'damage_tag': 'vine', 'damage_type': 'electric',
                            'source_text': '', 'unknown': True},
        }},
    }])
    assert not report['success']
    for field in ('amount', 'damage_tag', 'damage_type', 'source_text', 'unknown'):
        assert any(f'on_equipment_projection.draw_damage.{field}' in error for error in report['errors'])


def test_lab_applies_next_turn_target_exclusions_from_authored_selectors():
    report = run_lab('2v2', steps=[{
        'op': 'turn_control', 'mode': 'exclude_targets', 'target': 'all_enemies',
        'exclude': ['self', 'teammate'],
    }], players=[{'elixir': 5}, {}, {'hand': ['vanilla:basic'], 'deck': ['vanilla:basic']}], actions=[
        {'action': 'end_turn', 'seat': 0},
        {'action': 'play', 'seat': 2, 'target': 1, 'index': 0},
    ])
    trace, = report['trace']
    assert (trace['op'], trace['outcome']) == ('turn_control', 'settled')
    assert [action['success'] for action in report['replay']] == [True, False]
    assert report['errors'] == ['没有可选中的玩家']
    assert len(report['after'][2]['hand']) == 2


def test_lab_rejects_unknown_turn_modes_and_malformed_exclusions():
    report = run_lab('1v1', steps=[
        {'op': 'turn_control', 'mode': 'skip_turn'},
        {'op': 'turn_control', 'mode': 'exclude_targets', 'exclude': [], 'duration': 2},
    ])
    assert not report['success']
    for path in ('steps[0].mode', 'steps[1].target', 'steps[1].exclude', 'steps[1].duration'):
        assert any(path in error for error in report['errors'])


def test_lab_reports_real_runtime_errors_from_the_draft():
    report = run_lab('1v1', {'op': 'literal', 'value': 'lab:missing'})
    assert not report['success']
    assert any('lab:missing' in error for error in report['errors'])
    assert report['trace'][0]['outcome'] == 'error'


def test_lab_validates_only_the_status_action_and_amount_spellings():
    report = run_lab('1v1', steps=[{
        'op': 'status_op', 'action': 'stack', 'status': 'poison', 'mode': 'set', 'layers': 2,
    }])
    assert not report['success']
    for field in ('action', 'mode', 'layers'):
        assert any(f'on_play.steps[0].{field}' in error for error in report['errors'])


def test_lab_validates_tag_actions_by_the_selected_scope():
    report = run_lab('1v1', steps=[
        {'op': 'tag_op', 'action': 'toggle', 'tag': 'vanilla:exile', 'mode': 'add'},
        {'op': 'tag_op', 'action': 'clear', 'zone': 'hand', 'summary_log': True},
    ])
    assert not report['success']
    for path in ('steps[0].action', 'steps[0].mode', 'steps[1].action', 'steps[1].summary_log'):
        assert any(path in error for error in report['errors'])


def test_lab_rejects_legacy_equipment_operations_and_selection_fields():
    report = run_lab('1v1', steps=[
        {'op': 'equipment_op', 'mode': 'break', 'destroy': 'self', 'action': 'destroy'},
        {'op': 'equipment_op', 'mode': 'destroy', 'pick': 'this', 'scope': 'board', 'filter': 'breakable',
         'card': {'ref': 'current_card'}},
        {'op': 'equipment_op', 'mode': 'place', 'pick': 'choice', 'equip_owner': 'self'},
        {'op': 'equipment_op', 'mode': 'each', 'body': []},
        {'op': 'equipment_op', 'mode': 'give', 'card': 'vanilla:leaf'},
        {'op': 'create_card', 'card': 'vanilla:leaf', 'zone': 'hand', 'effect_target': 'enemy'},
        {'op': 'move_card', 'zone': 'equipment', 'owner': 'enemy', 'position': 0},
        {'op': 'equipment_op', 'mode': 'transform', 'into': 'vanilla:leaf'},
        {'op': 'move_card', 'mode': 'transform', 'into': 'vanilla:leaf', 'run_equip_effects': 'false'},
    ])
    assert not report['success']
    for index, fields in enumerate((('mode', 'destroy', 'action'), ('pick', 'scope', 'filter', 'card'),
                                   ('mode', 'pick', 'equip_owner'), ('mode',), ('mode',), ('effect_target',),
                                   ('owner', 'position'), ('mode',), ('run_equip_effects',))):
        for field in fields:
            assert any(f'steps[{index}].{field}' in error for error in report['errors'])


def test_lab_iterates_filtered_equipment_through_the_shared_card_query():
    steps = [{'op': 'create_card', 'zone': 'equipment', 'card': card}
             for card in ('vanilla:leaf', 'vanilla:yucca', 'vanilla:yucca')]
    steps.append({
        'op': 'for_each', 'source': {'selector': 'zone_cards', 'zone': 'equipment', 'owner': 'self',
                                    'filter': {'id': 'vanilla:yucca', 'require_selectable': False}},
        'as': 'equipped_card', 'body': [
            {'op': 'equipment_prop_change', 'mode': 'add', 'equipment': {'ref': 'equipped_card'},
             'property': 'turns_equipped', 'value': 2},
        ],
    })
    report = run_lab('2v2', steps=steps)
    assert report['success'], report['errors']
    changes = [row['changes']['cards'] for row in report['trace'] if row['op'] == 'equipment_prop_change']
    yuccas = report['after'][0]['equipment'][1:]
    assert [list(change) for change in changes] == [[str(card['instance_id'])] for card in yuccas]
    assert [next(iter(change.values()))['equipment']['turns_equipped'] for change in changes] == [
        {'before': 0, 'after': 2}, {'before': 0, 'after': 2},
    ]


def test_lab_random_equipment_exile_can_select_the_second_equipment():
    report = run_lab('1v1', steps=[
        {'op': 'create_card', 'zone': 'equipment', 'card': 'vanilla:leaf', 'target': 'enemy'},
        {'op': 'create_card', 'zone': 'equipment', 'card': 'vanilla:yucca', 'target': 'enemy'},
        {'op': 'equipment_op', 'mode': 'exile', 'pick': 'random', 'target': 'enemy'},
    ])
    assert report['success'], report['errors']
    assert [card['def_id'] for card in report['after'][1]['equipment']] == ['Leaf']
    assert [card['def_id'] for card in report['after'][1]['exile']] == ['Yucca']


@pytest.mark.parametrize('step, field', [
    ({'op': 'create_card', 'card': 'lab:missing', 'zone': 'deck'}, 'card'),
    ({'op': 'move_card', 'mode': 'transform', 'into': 'lab:missing'}, 'into'),
    ({'op': 'create_card', 'zone': 'deck',
      'card': {'op': 'random_card', 'exclude': ['lab:missing']}}, 'card.exclude[0]'),
    ({'op': 'set_var', 'name': 'count',
      'value': {'op': 'zone_count', 'zone': 'hand', 'filter': {'def_id': 'lab:missing'}}},
     'value.filter.def_id'),
    ({'op': 'on_event', 'trigger': 'play', 'exclude_card_ids': ['lab:missing'], 'body': []},
     'exclude_card_ids[0]'),
])
def test_lab_links_literal_card_references_before_play(step, field):
    report = run_lab('1v1', steps=[step])
    assert not report['success']
    assert any(f'cards.lab:maker.events.on_play.steps[0].{field}' in error and 'lab:missing' in error
               for error in report['errors'])


def test_lab_transforms_cards_and_equipment_using_full_ids():
    created = {'ref': 'last_created_card'}
    report = run_lab('2v2', steps=[
        {'op': 'create_card', 'card': 'vanilla:basic', 'zone': 'deck', 'position': 2},
        {'op': 'move_card', 'mode': 'transform', 'card': created, 'into': 'vanilla:rose'},
        {'op': 'create_card', 'zone': 'equipment', 'card': 'vanilla:disc'},
        {'op': 'move_card', 'mode': 'transform', 'card': created, 'into': 'jurassic:magic_soil'},
    ])
    assert report['success'], report['errors']
    assert [card['def_id'] for card in report['after'][0]['deck']] == ['Basic', 'Rose']
    equipment, = report['after'][0]['equipment']
    assert equipment['def_id'] == 'MagicSoil'


def test_lab_can_replace_equipment_without_running_its_play_event():
    report = run_lab('1v1', steps=[
        {'op': 'create_card', 'card': 'vanilla:leaf', 'zone': 'equipment'},
        {'op': 'move_card', 'mode': 'transform', 'card': {'ref': 'last_created_card'},
         'into': 'lab:replacement', 'run_equip_effects': False},
    ], extra_cards=[{
        'id': 'lab:replacement', 'card_type': 'root',
        'events': {'on_play': {'steps': [{'op': 'log', 'message': '打出新装备'}]}},
    }])
    assert report['success'], report['errors']
    equipment, = report['after'][0]['equipment']
    assert equipment['def_id'] == 'lab:replacement'
    assert not any('打出新装备' in line for line in report['log'])


def test_lab_uses_a_weighted_full_resource_id_to_generate_a_card():
    report = run_lab('1v1', {'op': 'random_card', 'card_type': 'guard', 'exclude': ['vanilla:bubble']})
    assert report['success'], report['errors']
    produced = report['after'][0]['deck'][1]
    trace, = report['trace']
    resource_id = trace['changes']['cards'][str(produced['instance_id'])]['after']['id']
    assert ':' in resource_id and resource_id != 'vanilla:bubble'


def test_lab_play_listener_excludes_only_the_named_resource():
    listener = {
        'op': 'on_event', 'trigger': 'play', 'target': 'self',
        'exclude_card_ids': ['lab:maker', 'vanilla:basic'],
        'body': [{'op': 'log', 'message': '监听命中'}],
    }
    report = run_lab(
        '1v1', steps=[listener], players=[{'hand': ['vanilla:basic', 'lab:basic']}],
        extra_cards=[{'id': 'lab:basic', 'name_cn': '另一张基本', 'card_type': 'bloom'}],
        actions=[
            {'action': 'play', 'index': 0, 'target': 1},
            {'action': 'play', 'index': 0},
        ],
    )
    assert report['success'], report['errors']
    assert sum('监听命中' in line for line in report['log']) == 1


def test_lab_rejects_a_short_id_in_play_listener_exclusions():
    report = run_lab('1v1', steps=[{
        'op': 'on_event', 'trigger': 'play', 'exclude_card_ids': ['Basic'], 'body': [],
    }])
    assert not report['success']
    assert any('exclude_card_ids' in error and '完整卡牌 ID' in error for error in report['errors'])


@pytest.mark.parametrize('reference, diagnostic', [
    ('ManaOrb', '完整 ID'),
    ('lab:missing', '不存在的卡牌'),
])
def test_lab_reports_invalid_card_links_in_text(reference, diagnostic):
    report = run_lab('1v1', steps=[{'op': 'log', 'message': f'获得 [[card:{reference}|flag=exile]]'}])
    assert not report['success']
    assert any('.message' in error and reference in error and diagnostic in error for error in report['errors'])


@pytest.mark.parametrize('op, role', [('zone_count', '取值表达式'), ('on_target_turn_start', '事件名')])
def test_lab_detects_non_step_operations_before_play(op, role):
    report = run_lab('1v1', steps=[{'op': op}])
    assert not report['success']
    assert any('on_play.steps[0].op' in error and role in error for error in report['errors'])


def test_lab_rejects_nested_step_params_in_a_damage_callback():
    report = run_lab('1v1', steps=[{
        'op': 'deal_damage', 'amount': 2,
        'on_hit': [{'op': 'log', 'params': {'message': '旧步骤'}}],
    }])

    assert not report['success']
    assert any('on_play.steps[0].on_hit[0].params' in error for error in report['errors'])


@pytest.mark.parametrize('op, retired, field', [
    ('for_each', 'steps', 'body'),
    ('on_event', 'effects', 'body'),
    ('status_op', 'after', 'body'),
    ('move_card', 'on_card', 'per_card'),
    ('move_card', 'after_each', 'per_card'),
])
def test_lab_rejects_retired_body_fields(op, retired, field):
    report = run_lab('1v1', steps=[{'op': op, retired: [{'op': 'log', 'message': '旧步骤'}]}])

    assert not report['success']
    assert any(f'on_play.steps[0].{retired} 已移除' in error and f'写入 {field}' in error
               for error in report['errors'])


def test_lab_runs_nested_bodies_and_dispatches_each_schedule_in_order():
    report = run_lab('2v2', turns=1, steps=[
        {'op': 'for_each', 'source': 'self', 'body': [
            {'op': 'log', 'message': '循环体'},
        ]},
        {'op': 'repeat', 'times': 2, 'body': [
            {'op': 'schedule', 'event': 'target_turn_end', 'target': 'self', 'body': [
                {'op': 'log', 'message': '延迟结算'},
            ]},
        ]},
    ])

    assert report['success'], report['errors']
    assert [line for line in report['log'] if line in {'循环体', '延迟结算'}] == [
        '循环体', '延迟结算', '延迟结算',
    ]
    assert not report['scheduled']


def test_lab_preserves_the_loop_condition_across_ui_responses():
    report = run_lab('2v2', players=[{'elixir': 5}], components=[{
        'id': 'lab:ask', 'type': 'confirm', 'title': '继续循环？',
        'buttons': [{'id': 'done', 'role': 'confirm', 'text': '继续'}],
    }], steps=[{
        'op': 'for_each', 'source': 'all_players', 'as': 'seat',
        'condition': {'op': 'compare', 'a': {'op': 'var', 'name': 'seat'}, 'operator': '!=', 'b': 1},
        'body': [
            {'op': 'request_ui', 'component': 'lab:ask'},
            {'op': 'resource_op', 'resource': 'e', 'target': 'self', 'delta': 1},
        ],
    }], actions=[{'action': 'ui', 'seat': 0, 'input': {'button': 'done'}}] * 3)

    assert report['success'] and not report['pending'], report['errors']
    assert report['after'][0]['elixir'] == 6


def test_lab_rejects_old_loop_source_and_binding_names():
    report = run_lab('1v1', steps=[{
        'op': 'for_each', 'items': 'self', 'var': 'who', 'binding': 'target', 'body': [],
    }])

    assert not report['success']
    assert all(any(f'on_play.steps[0].{field} ' in error for error in report['errors'])
               for field in ('items', 'var', 'binding'))


@pytest.mark.parametrize('mode, donor_magic, balances', [
    ('2v2', 2, [5, 0]),
    ('2v2', 1, [2, 1]),
    ('1v1', 2, [2, 2]),
])
def test_lab_transfers_resources_only_when_the_selected_donor_can_pay(mode, donor_magic, balances):
    report = run_lab(mode, players=[{'elixir': 5, 'magic': 2}, {'magic': donor_magic}], steps=[{
        'op': 'resource_op', 'mode': 'transfer', 'resource': 'm',
        'source': 'teammate', 'target': 'self', 'amount': 2, 'receive': 3,
    }])

    assert report['success'], report['errors']
    assert [player['magic'] for player in report['after'][:2]] == balances
    assert report['trace'][0]['op'] == 'resource_op'


def test_lab_validates_event_patch_steps_before_applying_them():
    patch = {'op': 'prepend_event_steps', 'target_type': 'card', 'target': 'lab:maker'}
    original = {'op': 'log', 'message': '本体'}
    inserted = {'op': 'log', 'message': '补丁'}

    report = run_lab('1v1', steps=[original], patches=[{**patch, 'steps': [inserted]}])
    assert report['success'], report['errors']
    assert [line for line in report['log'] if line in ('补丁', '本体')] == ['补丁', '本体']

    invalid = run_lab('1v1', steps=[original], patches=[{
        **patch, 'steps': [{'type': 'log', 'params': {'message': '补丁'}}],
    }])
    assert not invalid['success']
    assert any('patches[0].steps[0].params' in error for error in invalid['errors'])

    retired = run_lab('1v1', steps=[original], patches=[
        {**patch, 'event': 'on_owner_turn_start', 'steps': [inserted]},
        {**patch, 'event_name': 'on_play', 'steps': [inserted]},
    ])
    assert not retired['success']
    assert any('patches[0].event 的 on_owner_turn_start 已移除' in error for error in retired['errors'])
    assert any('patches[1].event_name 已移除' in error for error in retired['errors'])


def test_lab_can_advance_a_turn_and_observe_a_scheduled_effect():
    staged = run_lab('1v1', 'vanilla:manaorb', delayed=True)
    resolved = run_lab('1v1', 'vanilla:manaorb', delayed=True, turns=1)
    assert staged['success'] and resolved['success']
    assert staged['scheduled'] == [{'event': 'target_turn_end', 'target': 0, 'after': 1, 'repeat': 1}]
    assert [card['def_id'] for card in staged['after'][0]['deck']] == ['Basic']
    assert resolved['scheduled'] == []
    assert [card['def_id'] for card in resolved['after'][0]['deck']] == ['Basic', 'ManaOrb']
    assert [(entry['event'], entry['op']) for entry in resolved['trace']] == [
        ('on_play', 'schedule'), ('target_turn_end', 'create_card'),
    ]


def test_lab_traces_combined_equipment_reactions_once_per_attack_hit():
    equipment = {
        'id': 'lab:reaction', 'card_type': 'root',
        'events': {'on_attack_damage_dealt': {
            'combine_copies': True,
            'require': {'relation': 'enemy'},
            'steps': [{'op': 'status_op', 'target': 'event_source', 'status': 'jungle:shield',
                       'amount': {'op': 'var', 'name': 'equipment_copies'}}],
        }},
    }
    report = run_lab('2v2', extra_cards=[equipment], steps=[
        {'op': 'create_card', 'card': 'lab:reaction', 'zone': 'equipment', 'amount': 2},
        {'op': 'deal_damage', 'target': 2, 'amount': 3, 'hits': 2},
    ])
    assert report['success'], report['errors']
    assert report['after'][0]['statuses']['jungle:shield'] == 4
    assert [(entry['event'], entry['op']) for entry in report['trace']].count(
        ('on_attack_damage_dealt', 'status_op'),
    ) == 2


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_moves_the_settled_play_through_an_equipment_listener(mode, enemy):
    listener = {
        'id': 'lab:listener', 'card_type': 'root', 'events': {'on_target_card_settled': {
            'require': {'during_own_turn': True, 'in_own_zone': True, 'event_card_zone': 'deck'},
            'steps': [
                {'op': 'move_card', 'card': {'ref': 'event_card'}, 'zone': 'hand', 'overflow': 'enter', 'log': False},
                {'op': 'log', 'message': '{target}取回{event_card_name}'},
            ],
        }},
    }
    played = {'id': 'lab:played', 'name_cn': '归手测试牌', 'events': {'on_play': {'steps': [
        {'op': 'move_card', 'card': {'ref': 'current_card'}, 'zone': 'deck', 'position': 1, 'log': False},
    ]}}}
    report = run_lab(mode, players=[{}, *[{} for _ in range(enemy - 1)], {'hand': ['lab:played']}], steps=[
        {'op': 'create_card', 'card': 'lab:listener', 'zone': 'equipment', 'effect_target': enemy},
    ], extra_cards=[listener, played], actions=[
        {'action': 'end_turn', 'seat': 0},
        {'action': 'play', 'seat': enemy, 'index': 0},
    ])

    assert report['success'], report['errors']
    assert [card['def_id'] for card in report['after'][enemy]['hand']] == ['lab:played']
    assert report['after'][enemy]['deck'] == []
    assert f'玩家{enemy + 1}取回归手测试牌' in report['log']
    assert [item['op'] for item in report['trace'] if item['event'] == 'on_target_card_settled'] == [
        'move_card', 'log',
    ]


def test_lab_traces_actual_health_loss_after_armor_and_overkill():
    equipment = {'id': 'lab:health_meter', 'card_type': 'root', 'events': {'on_target_health_lost': {'steps': [
        {'op': 'equipment_prop_change', 'mode': 'add', 'property': 'lost',
         'value': {'op': 'var', 'name': 'health_lost'}},
    ]}}}
    report = run_lab('1v1', players=[{}, {'health': 5, 'armor': 9}], extra_cards=[equipment], steps=[
        {'op': 'create_card', 'card': 'lab:health_meter', 'zone': 'equipment', 'effect_target': 1},
        {'op': 'deal_damage', 'target': 1, 'amount': 12, 'hits': 2},
    ])

    assert report['success'], report['errors']
    losses = [
        card['equipment']['custom_vars']['lost']['after']
        for step in report['trace'] if step['event'] == 'on_target_health_lost'
        for card in step['changes']['cards'].values()
    ]
    assert losses == [3, 5]


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_preserves_follow_up_order_and_rolls_back_rejected_deck_cost(mode, enemy):
    unaffordable = {'id': 'lab:slow', 'name_cn': '高费攻击', 'cost_e': 30, 'card_type': 'thorn'}
    setup = {'id': 'lab:setup', 'card_type': 'root', 'events': {'on_play': {'steps': [
        {'op': 'create_card', 'card': 'bio:opal', 'zone': 'equipment', 'amount': 2, 'log': False},
        {'op': 'create_card', 'card': 'bio:magic_cancer', 'zone': 'equipment', 'log': False},
    ]}}}
    owner = {'hand': ['vanilla:basic', 'vanilla:basic'], 'deck': ['lab:slow', 'vanilla:bone']}
    report = run_lab(
        mode, card='lab:setup', players=[owner, *[{} for _ in range(enemy - 1)], {'health': 80}],
        extra_cards=[unaffordable, setup], steps=[],
        actions=[{'action': 'play', 'seat': 0, 'target': enemy, 'index': 0}] * 2,
    )

    assert report['success'], report['errors']
    assert report['after'][enemy]['health'] == 44
    assert report['after'][0]['magic'] == 2
    assert [line for line in report['log'] if '额外打出' in line or '自动打出' in line] == [
        '玩家1的魔法癌细胞消耗2M，额外打出基本',
        '玩家1的蛋白石自动打出轻',
        '玩家1的魔法癌细胞消耗6M，额外打出基本',
    ]
    deck = report['after'][0]['deck']
    assert [item['def_id'] for item in deck] == ['lab:slow', 'Bone']
    assert not deck[0]['temp_swift_value'] and 'temp_swift' not in deck[0]['instance_flags']


def test_lab_checks_follow_up_event_scope_and_auto_play_parameters():
    report = run_lab('1v1', steps=[
        {'op': 'auto_play', 'mode': 'play'},
        {'op': 'auto_play', 'default_target': 'yes', 'source_zone': 'equipment', 'add_properties': {'power': 1}},
    ], extra_cards=[{'id': 'lab:listener', 'card_type': 'root', 'events': {
        'on_target_card_used': {'once_per_target_turn': 'unnamed', 'priority': True, 'steps': []},
    }}])

    assert not report['success']
    for field in ('mode', 'default_target', 'source_zone', 'add_properties', 'once_per_target_turn', 'priority'):
        assert any(f'.{field} ' in error for error in report['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_traces_filtered_damage_reactions_with_a_shared_owner_limit(mode, enemy):
    report = run_lab(mode, players=[{'magic': 0}], extra_cards=[{
        'id': 'lab:listener', 'card_type': 'root', 'events': {'on_damage_taken': {
            'require': {'damage_kind': 'attack'},
            'limit': {'key': 'lab:shared', 'scope': 'owner', 'count': 3,
                      'reset': {'1v1': ['round_start'], '2v2': ['turn_start']}},
            'steps': [{'op': 'resource_op', 'target': 'equipment_owner', 'resource': 'm', 'delta': 1,
                       'log': '{target}的测试装备：+1M'}],
        }},
    }], steps=[
        {'op': 'create_card', 'card': 'lab:listener', 'zone': 'equipment', 'effect_target': enemy, 'amount': 2},
        {'op': 'direct_damage', 'target': enemy, 'amount': 3, 'damage_type': 'physical'},
        {'op': 'deal_damage', 'target': enemy, 'amount': 3, 'hits': 2},
    ])
    assert report['success'], report['errors']
    assert report['after'][0]['magic'] == 3
    assert report['after'][enemy]['magic'] == report['before'][enemy]['magic']
    assert [item['op'] for item in report['trace'] if item['event'] == 'on_damage_taken'] == ['resource_op'] * 3
    assert '玩家1的测试装备：+1M' in report['log']


def test_lab_rejects_invalid_event_limits_and_damage_result_condition():
    report = run_lab('1v1', steps=[{
        'op': 'direct_damage', 'target': 'enemy', 'amount': 1, 'record_result': 'false',
    }], event_fields={'limit': {}}, extra_cards=[{
        'id': 'lab:listener', 'card_type': 'root', 'events': {'on_damage_taken': {
            'limit': {'key': 'unnamed', 'scope': 'enemy', 'count': True, 'reset': ['turn_end', 'turn_end']},
            'steps': [],
        }},
    }])
    assert not report['success']
    for field in ('on_play.limit', 'limit.key', 'limit.scope', 'limit.count', 'limit.reset', 'record_result'):
        assert any(f'.{field} ' in error for error in report['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_composes_declared_damage_changes_in_hand_order(mode, enemy):
    report = run_lab(mode, players=[{}] * enemy + [{'hand': ['lab:brace', 'lab:cushion']}], steps=[
        {'op': 'deal_damage', 'target': enemy, 'amount': 12},
    ], extra_cards=[
        {'id': 'lab:brace', 'events': {'on_damage_pre': {'zone': 'hand', 'steps': [
            {'op': 'modify_event_value', 'mode': 'sub', 'value': 4},
        ]}}},
        {'id': 'lab:cushion', 'events': {'on_damage_pre': {'zone': 'hand', 'steps': [
            {'op': 'modify_event_value', 'mode': 'div', 'value': 2},
        ]}}},
    ])
    assert report['success'], report['errors']
    assert report['after'][enemy]['health'] == report['before'][enemy]['health'] - 4
    assert [entry['op'] for entry in report['trace'] if entry['event'] == 'on_damage_pre'] == [
        'modify_event_value', 'modify_event_value',
    ]


def test_lab_validates_attack_block_filters_and_synchronous_damage_steps():
    report = run_lab('1v1', steps=[], extra_cards=[{'id': 'lab:invalid', 'events': {
        'on_equipment_projection': {'while_equipped': {'block_attack': {'max_paid_e': -1}}},
        'on_damage_pre': {'zone': 'hand', 'stage': 'before_status', 'group': 'short_id',
                          'steps': [{'op': 'if_else', 'condition': True, 'then': [
            {'op': 'request', 'type': 'target'},
        ]}]},
    }}], patches=[{
        'op': 'append_event_steps', 'target_type': 'cards', 'target': 'lab:maker',
        'event': 'on_damage_pre', 'steps': [{'op': 'request', 'type': 'target'}],
    }])
    assert not report['success']
    assert any('block_attack.max_paid_e' in error for error in report['errors'])
    assert any('on_damage_pre.stage' in error for error in report['errors'])
    assert any('on_damage_pre.group' in error for error in report['errors'])
    for path in ('on_damage_pre.steps[0].then[0]', 'patches[0].steps[0]'):
        assert any(path in error and '同步结算' in error for error in report['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_runs_the_same_pre_damage_event_across_equipment_statuses_and_hand(mode, enemy):
    report = run_lab(mode, players=[{}] * enemy + [{'hand': ['lab:hand_guard']}], steps=[
        {'op': 'create_card', 'card': 'lab:reducer', 'zone': 'equipment', 'effect_target': enemy},
        {'op': 'create_card', 'card': 'lab:redirector', 'zone': 'equipment', 'effect_target': enemy, 'amount': 2},
        {'op': 'status_op', 'status': 'jungle:shield', 'target': enemy, 'amount': 4},
        {'op': 'deal_damage', 'target': enemy, 'amount': 16},
    ], extra_cards=[
        {'id': 'lab:redirector', 'card_type': 'root', 'events': {'on_damage_pre': {
            'zone': 'equipment', 'stage': 'before_status', 'group': 'lab:one_reduction',
            'steps': [{'op': 'modify_event_value', 'mode': 'div', 'value': 2}],
        }}},
        {'id': 'lab:reducer', 'card_type': 'root', 'events': {'on_damage_pre': {
            'zone': 'equipment', 'steps': [{'op': 'modify_event_value', 'mode': 'sub', 'value': 1}],
        }}},
        {'id': 'lab:hand_guard', 'events': {'on_damage_pre': {
            'zone': 'hand', 'steps': [{'op': 'modify_event_value', 'mode': 'div', 'value': 3}],
        }}},
    ])
    assert report['success'], report['errors']
    assert report['after'][enemy]['health'] == report['before'][enemy]['health'] - 1
    modifiers = [item for item in report['trace'] if item['event'] == 'on_damage_pre'
                 and item['op'] == 'modify_event_value']
    assert len(modifiers) == 4
    assert [item['changes']['variables']['local']['event_value']['after'] for item in modifiers] == [8, 4, 3, 1]


def test_lab_keeps_the_damage_reason_across_a_response():
    scenario = dict(players=[{'elixir': 9, 'hand': ['void:horn', 'lab:ward']}], steps=[
        {'op': 'direct_damage', 'target': 'self', 'amount': 8, 'reason': 'lab:echo'},
    ], extra_cards=[{'id': 'lab:ward', 'events': {'on_damage_pre': {
        'zone': 'hand',
        'condition': {'op': 'compare', 'a': {'op': 'var', 'name': 'damage_reason'},
                      'operator': '==', 'b': 'lab:echo'},
        'steps': [{'op': 'modify_event_value', 'mode': 'sub', 'value': 5}],
    }}}])
    paused = run_lab('1v1', **scenario)
    assert paused['success'] and paused['pending'] == ['pending_v2_ui']
    assert paused['after'][0]['health'] == paused['before'][0]['health']

    report = run_lab('1v1', **scenario, actions=[
        {'action': 'ui', 'seat': 0, 'input': {'button': 'cancel'}},
    ])
    assert report['success'] and not report['pending'], report['errors']
    assert report['after'][0]['health'] == report['before'][0]['health'] - 3
    assert any(item['event'] == 'on_damage_pre' and item['op'] == 'modify_event_value' for item in report['trace'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_uses_the_host_rule_to_settle_an_automatic_counter(mode, enemy):
    report = run_lab(mode, card='vanilla:basic', steps=[],
                     players=[{}] * enemy + [{'elixir': 7, 'hand': ['lab:automatic']}],
                     extra_cards=[{'id': 'lab:automatic', 'cost_e': 1, 'card_type': 'guard',
                                   'response_trigger': 'thorn', 'events': {'on_response': {
                                       'automatic': True, 'steps': [{'op': 'log', 'message': '自动反制已执行'}],
                                   }}}])
    assert report['success'] and not report['pending'], report['errors']
    assert report['after'][enemy]['elixir'] == 6
    assert not report['after'][enemy]['hand']
    assert report['log'].count('自动反制已执行') == 1
    assert any(row['event'] == 'on_response' and row['op'] == 'log' for row in report['trace'])


def test_lab_rejects_automatic_response_metadata_on_other_events():
    report = run_lab('1v1', steps=[], event_fields={'automatic': True}, extra_cards=[{
        'id': 'lab:invalid', 'card_type': 'guard', 'events': {'on_response': {'automatic': 'true'}},
    }])
    assert not report['success']
    assert any('on_play.automatic' in error and 'on_response' in error for error in report['errors'])
    assert any('on_response.automatic' in error and '布尔值' in error for error in report['errors'])


def test_lab_traces_hand_recording_and_clears_declared_variables_on_play():
    marker = {'ref': 'current_card'}
    report = run_lab('1v1', steps=[
        {'op': 'direct_damage', 'target': 1, 'amount': 6},
    ], players=[{}, {'hand': ['lab:marker']}], extra_cards=[{
        'id': 'lab:marker', 'card_type': 'thorn', 'reset_variables': ['accumulated'],
        'events': {'on_damage_taken': {'zone': 'hand', 'stage': 'record', 'steps': [
            {'op': 'card_var_change', 'card': marker, 'name': 'accumulated',
             'value': {'op': 'event_value'}},
        ]}},
    }], actions=[
        {'action': 'end_turn', 'seat': 0},
        {'action': 'play', 'seat': 1, 'target': 0, 'index': 0},
    ])
    assert report['success'], report['errors']
    marker_id = str(report['before'][1]['hand'][0]['instance_id'])
    recorded, = [row for row in report['trace'] if row['event'] == 'on_damage_taken']
    assert recorded['changes']['cards'][marker_id]['custom_vars']['accumulated']['after'] == 6
    assert not report['after'][1]['discard'][0]['custom_vars']


@pytest.mark.parametrize('timing', [{'zone': 'hand'}, {'stage': 'settled', 'scope': 'other_targets'}])
def test_lab_rejects_prompts_patched_into_synchronous_damage(timing):
    report = run_lab('1v1', steps=[], extra_cards=[{
        'id': 'lab:marker', 'events': {'on_damage_taken': {**timing, 'steps': []}},
    }], patches=[{
        'target': 'lab:marker', 'target_type': 'card', 'op': 'append_event_steps', 'event': 'on_damage_taken',
        'steps': [{'op': 'request', 'type': 'target'}],
    }])
    assert not report['success']
    assert any('lab:marker.events.on_damage_taken.steps' in error and '同步结算' in error
               for error in report['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_traces_poison_recovery_to_the_equipment_target(mode, enemy):
    report = run_lab(mode, players=[{'health': 99}] + [{}] * (enemy - 1) + [{'health': 4}], steps=[
        {'op': 'create_card', 'card': 'sewers:neem', 'zone': 'equipment', 'target': enemy, 'effect_target': 0},
        {'op': 'create_card', 'card': 'sewers:neem', 'zone': 'equipment', 'effect_target': enemy},
        {'op': 'direct_damage', 'target': enemy, 'amount': 10, 'damage_tag': 'gtn:poison'},
    ])
    assert report['success'], report['errors']
    assert report['after'][0]['health'] == 100
    assert report['after'][enemy]['health'] <= 0
    assert report['log'].count(f'玩家{enemy + 1}的苦楝使玩家1回复1H') == 1
    reactions = [row for row in report['trace'] if row['event'] == 'on_damage_taken']
    assert [(row['op'], row['seat']) for row in reactions] == [('health_op', enemy)]


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_traces_indictment_conversion_per_hit_before_shields(mode, enemy):
    report = run_lab(mode, card='lab:two_types', steps=[],
                     players=[{}] * enemy + [{'hand': ['bio:indictment']}],
                     actions=[{'action': 'response', 'seat': enemy, 'index': 0}],
                     extra_cards=[{'id': 'lab:two_types', 'card_type': 'thorn', 'events': {'on_play': {'steps': [
                         {'op': 'deal_damage', 'target': 'target', 'amount': 4, 'hits': 2},
                         {'op': 'direct_damage', 'target': 'target', 'damage_tag': 'gtn:battery', 'amount': 5},
                     ]}}}])
    assert report['success'] and not report['pending'], report['errors']
    assert report['after'][enemy]['health'] == report['before'][enemy]['health']
    assert report['after'][enemy]['statuses']['jungle:shield'] == 13
    conversions = [row for row in report['trace'] if row['event'] == 'on_damage_pre'
                   and row['op'] == 'modify_event_value']
    assert [row['changes']['variables']['local']['event_value']['before'] for row in conversions] == [4, 4, 5]


def test_lab_validates_damage_scope_and_synchronous_package_hooks():
    report = run_lab('1v1', steps=[], hooks=[{
        'hook': 'on_damage_pre', 'filter': {'card_var': []}, 'steps': [{'op': 'request', 'type': 'target'}],
    }], extra_cards=[{
        'id': 'lab:listener', 'events': {'on_damage_taken': {'zone': 'hand', 'scope': 'any_target', 'stage': 'after_hooks'}},
    }])
    assert not report['success']
    for detail in ('on_damage_taken.stage', 'on_damage_taken.scope', 'filter.card_var', '同步结算'):
        assert any(detail in error for error in report['errors']), report['errors']


def test_lab_filters_builtin_card_hooks_by_full_resource_id():
    hook = {'hook': 'after_play_card', 'filter': {'card_id': 'vanilla:basic'},
            'steps': [{'op': 'log', 'message': '完整卡牌 ID 的钩子生效'}]}
    report = run_lab('1v1', card='vanilla:basic', steps=[], hooks=[hook])
    assert report['success'], report['errors']
    assert '完整卡牌 ID 的钩子生效' in report['log']
    invalid = run_lab('1v1', steps=[], hooks=[{**hook, 'filter': {'card_id': 'Basic'}}])
    assert not invalid['success']
    assert any('filter.card_id' in error for error in invalid['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_traces_capped_gain_conversion_in_a_fresh_match(mode, enemy):
    report = run_lab(mode, players=[{'elixir': 5, 'magic': 2}] + [{}] * (enemy - 1) + [{'health': 45}], steps=[
        {'op': 'create_card', 'card': 'jurassic:magic_tooth', 'zone': 'equipment',
         'target': enemy, 'effect_target': 0},
        *[{'op': 'resource_op', 'mode': 'gain', 'resource': 'm', 'delta': 5} for _ in range(3)],
    ])
    assert report['success'] and not report['pending'], report['errors']
    assert report['after'][0]['magic'] == 7
    assert report['after'][enemy]['health'] == 25
    attacks = [row for row in report['trace'] if row['event'] == 'on_gain_pre' and row['op'] == 'deal_damage']
    assert [row['changes']['players'][str(enemy)]['health']['after'] for row in attacks] == [30, 25]


def test_lab_requires_synchronous_gain_events_and_player_scoped_expiry():
    report = run_lab('1v1', steps=[], extra_cards=[{
        'id': 'lab:listener', 'events': {'on_gain_pre': {'resource': 'life', 'steps': [
            {'op': 'request', 'type': 'target'},
            {'op': 'player_var_change', 'target': 'team', 'name': 'total', 'value': 1, 'reset': 'turn_end'},
        ]}},
    }])
    assert not report['success']
    for detail in ('on_gain_pre.resource', '同步结算', '.reset 必须', '.reset 只能用于玩家变量'):
        assert any(detail in error for error in report['errors']), report['errors']


@pytest.mark.parametrize('mode, seat', [('1v1', 1), ('2v2', 2)])
def test_lab_uses_declared_tags_to_play_affordable_hand_cards_at_turn_start(mode, seat):
    tag = 'lab:ready'
    report = run_lab(mode, steps=[], turns=1, tags=[{'id': tag, 'turn_start_auto_play': True}],
                     players=[{}] * seat + [{'hand': ['lab:blocked', 'lab:ready_card', 'lab:ordinary']}],
                     extra_cards=[
                         {'id': 'lab:blocked', 'cost_e': 40, 'tags': [tag]},
                         {'id': 'lab:ordinary'},
                         {'id': 'lab:ready_card', 'cost_e': 1, 'tags': [tag], 'events': {'on_play': {
                             'steps': [{'op': 'log', 'message': '手牌在回合初自动打出'}],
                         }}},
                     ])
    assert report['success'] and not report['pending'], report['errors']
    assert [card['def_id'] for card in report['after'][seat]['hand']] == ['lab:blocked', 'lab:ordinary']
    assert [card['def_id'] for card in report['after'][seat]['discard']] == ['lab:ready_card']
    assert report['log'].count('手牌在回合初自动打出') == 1
    assert any(row['event'] == 'on_play' and row['seat'] == seat for row in report['trace'])


def test_lab_rejects_a_non_boolean_automatic_play_tag():
    report = run_lab('1v1', steps=[], tags=[{'id': 'lab:ready', 'turn_start_auto_play': 'yes'}])
    assert not report['success']
    assert any('turn_start_auto_play' in error and '布尔值' in error for error in report['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_resolves_exile_by_cause_then_notifies_equipment_in_order(mode, enemy):
    report = run_lab(mode, turns=2, steps=[
        {'op': 'create_card', 'card': 'lab:listener', 'zone': 'equipment', 'effect_target': enemy, 'amount': 2},
        {'op': 'create_card', 'card': 'lab:subject', 'target': enemy, 'zone': 'hand'},
        {'op': 'move_card', 'card': {'ref': 'last_created_card'}, 'target': enemy, 'zone': 'exile'},
        {'op': 'create_card', 'card': 'lab:subject', 'target': enemy, 'zone': 'hand'},
    ], extra_cards=[{
        'id': 'lab:subject', 'name_cn': '待放逐牌', 'flags': ['void'], 'events': {'on_exile': {
            'require': {'exile_reason': 'void'},
            'steps': [{'op': 'log', 'message': '牌自身的放逐效果'}],
        }},
    }, {
        'id': 'lab:listener', 'card_type': 'root', 'events': {'on_card_exiled': {
            'require': {'exile_reason': ['void']},
            'limit': {'scope': 'owner', 'key': 'lab:exile', 'count': 1, 'reset': ['turn_start']},
            'steps': [
                {'op': 'move_card', 'card': {'ref': 'event_card'}, 'target': 'event_source', 'zone': 'discard', 'log': False},
                {'op': 'log', 'message': '{target}的装备响应放逐'},
            ],
        }},
    }], hooks=[{
        'hook': 'on_card_exiled',
        'filter': {'exile_reason': reason},
        'steps': [{'op': 'log', 'message': message}],
    } for reason, message in [('effect', '包级普通放逐'), ('void', '包级虚无放逐')]])

    assert report['success'], report['errors']
    assert [card['def_id'] for card in report['after'][enemy]['exile']] == ['lab:subject']
    assert [card['def_id'] for card in report['after'][enemy]['discard']] == ['lab:subject']
    messages = ['包级普通放逐', '包级虚无放逐', '牌自身的放逐效果', f'玩家{enemy + 1}的装备响应放逐']
    assert [line for line in report['log'] if line in messages] == messages
    assert [item['op'] for item in report['trace'] if item['event'] == 'on_exile'] == ['log']
    assert [item['op'] for item in report['trace'] if item['event'] == 'on_card_exiled'] == [
        'log', 'log', 'move_card', 'log',
    ]


def test_lab_rejects_retired_exile_events_and_unknown_exile_reasons():
    report = run_lab('1v1', steps=[], extra_cards=[{'id': 'lab:listener', 'card_type': 'root', 'events': {
        'on_void_exile': {'steps': []},
        'on_exile': {'require': {'exile_reason': 'unknown'}, 'steps': []},
        'on_card_exiled': {'require': {'exile_reason': []}, 'steps': []},
    }}], hooks=[{'hook': 'after_play_card', 'filter': {'exile_reason': 'void'}, 'steps': []}])
    assert not report['success']
    for field in ('on_void_exile', 'on_exile.require.exile_reason', 'on_card_exiled.require.exile_reason',
                  'event_hooks[0].filter.exile_reason'):
        assert any(field in error for error in report['errors'])


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_turn_end_skips_cards_already_exiled_by_an_earlier_effect(mode, enemy):
    report = run_lab(mode, turns=1, players=[{'hand': [
        'void:magic_blood_scythe', 'void:relativity', 'void:zodiac', 'void:scar',
    ]}], steps=[
        {'op': 'create_card', 'card': 'void:singularity', 'zone': 'equipment', 'effect_target': enemy},
    ])
    assert report['success'], report['errors']
    assert [card['def_id'] for card in report['after'][0]['exile']] == [
        'MagicBloodScythe', 'Relativity', 'Zodiac', 'Scar',
    ]
    assert [card['def_id'] for card in report['after'][0]['hand']] == ['Void', 'Void']
    assert report['after'][enemy]['health'] == report['before'][enemy]['health'] - 4
    assert [item['op'] for item in report['trace'] if item['event'] == 'on_card_exiled'] == [
        'direct_damage', 'direct_damage',
    ]


@pytest.mark.parametrize('mode, enemy', [('1v1', 1), ('2v2', 2)])
def test_lab_resumes_equipment_hand_picks_and_keeps_the_selected_instance(mode, enemy):
    report = run_lab(mode, players=[{}] * enemy + [{'hand': ['vanilla:basic', 'vanilla:bone']}], steps=[
        {'op': 'create_card', 'card': 'bio:dna', 'zone': 'equipment', 'effect_target': enemy, 'amount': 2},
    ], actions=[
        {'action': 'end_turn', 'seat': 0},
        {'action': 'choice', 'seat': enemy, 'select': {'index': 0}},
        {'action': 'choice', 'seat': enemy, 'select': {'index': 0}},
    ])
    assert report['success'], report['errors']
    assert report['pending'] == []
    before, after = [report[phase][enemy]['hand'] for phase in ('before', 'after')]
    assert [card['instance_id'] for card in after] == [card['instance_id'] for card in before]
    assert after[0]['def_id'] != 'Basic' and after[0]['temp_swift_value'] == 1
    assert after[1]['def_id'] == 'Bone'
    assert [item['op'] for item in report['trace'] if item['event'] == 'on_turn_start_choice'] == [
        'move_card', 'card_prop_change', 'log',
    ] * 2


def test_lab_validates_hand_choice_filters_and_weighted_pool_arguments():
    report = run_lab('1v1', steps=[], extra_cards=[{'id': 'lab:picker', 'card_type': 'root', 'events': {
        'on_turn_start_choice': {
            'control': {'type': 'card_picker', 'filter': {'card_type': 'any'}},
            'steps': [{'op': 'move_card', 'mode': 'transform', 'card': {'ref': 'selected_card'},
                       'preserve_instance_id': 'yes', 'into': {'op': 'random_choice', 'values': {
                           'op': 'card_pool', 'base_cost_e': -2, 'exclude': ['Bone'],
                       }}}],
        },
    }}])
    assert not report['success']
    for field in ('control.filter.card_type', 'preserve_instance_id', 'base_cost_e', 'exclude[0]'):
        assert any(field in error for error in report['errors'])


def test_lab_hand_picker_filter_reads_the_equipment_target():
    report = run_lab('1v1', players=[{'health': 40}, {'health': 70, 'hand': ['vanilla:basic']}], steps=[
        {'op': 'create_card', 'card': 'lab:picker', 'zone': 'equipment', 'effect_target': 1},
    ], extra_cards=[{'id': 'lab:picker', 'card_type': 'root', 'events': {'on_turn_start_choice': {
        'control': {'type': 'card_picker', 'filter': {'condition': {
            'op': 'compare', 'operator': '==',
            'a': {'op': 'player_stat', 'target': 'target', 'stat': 'health'}, 'b': 70,
        }}},
        'steps': [{'op': 'log', 'target': 'target', 'message': '{target}完成选择'}],
    }}}], actions=[
        {'action': 'end_turn', 'seat': 0},
        {'action': 'choice', 'seat': 1, 'select': {'index': 0}},
    ])
    assert report['success'], report['errors']
    assert '玩家2完成选择' in report['log']


def test_lab_traces_executed_branches_bindings_and_skipped_steps():
    report = run_lab('1v1', None, steps=[
        {'op': 'set_var', 'name': 'gain', 'value': 3},
        {'op': 'if_else', 'condition': {'op': 'compare', 'a': {'op': 'var', 'name': 'gain'},
                                      'operator': '==', 'b': 3},
         'then': [{'op': 'resource_op', 'mode': 'gain', 'resource': 'm',
                   'delta': {'op': 'var', 'name': 'gain'}}],
         'else': [{'op': 'log', 'message': '没有执行'}]},
        {'op': 'log', 'run_if': {'op': 'compare', 'a': 0, 'operator': '==', 'b': 1},
         'message': '跳过的战报'},
    ])
    assert report['success'], report['errors']
    assert [(item['op'], item['depth'], item['outcome']) for item in report['trace']] == [
        ('set_var', 0, 'settled'), ('if_else', 0, 'settled'),
        ('resource_op', 1, 'settled'), ('log', 0, 'skipped'),
    ]
    assert report['trace'][0]['changes']['variables']['local']['gain']['after'] == 3
    assert report['trace'][2]['changes']['players']['0']['magic'] == {'before': 2, 'after': 5}


@pytest.mark.parametrize('mode', ['1v1', '2v2'])
def test_lab_resumes_a_real_card_choice_by_zone_index(mode):
    scenario = {
        'players': [{'hand': ['vanilla:rose']}],
        'steps': [
            {'op': 'request', 'type': 'card', 'zone': 'hand'},
            {'op': 'move_card', 'zone': 'deck', 'card': {'ref': 'selected_card'}},
        ],
    }
    paused = run_lab(mode, **scenario)
    assert paused['pending'] == ['pending_choice']
    index = next(index for index, card in enumerate(paused['after'][0]['hand']) if card['def_id'] == 'Rose')
    report = run_lab(mode, **scenario, actions=[
        {'action': 'choice', 'seat': 0, 'select': {'zone': 'hand', 'index': index}},
    ])
    assert report['success'] and not report['pending'], report['errors']
    assert [card['def_id'] for card in report['after'][0]['deck']] == ['Rose']
    assert report['trace'][-1]['op'] == 'move_card'


def test_lab_traces_selection_price_and_copy_followup():
    scenario = dict(
        players=[{'hand': ['vanilla:rose'], 'magic': 4}],
        event_fields={'selection_price': {'magic': 3}},
        steps=[
            {'op': 'request', 'type': 'card', 'target': 'self', 'zone': 'hand',
             'filter': {'zone': 'hand', 'exclude_self': True}},
            {'op': 'copy_card', 'card': {'ref': 'selected_card'}, 'pay_selection': True,
             'then': [{'op': 'resource_op', 'resource': 'e', 'delta': 1}]},
        ],
    )
    paused = run_lab('1v1', **scenario)
    index = next(index for index, card in enumerate(paused['after'][0]['hand']) if card['def_id'] == 'Rose')
    report = run_lab('1v1', **scenario, actions=[
        {'action': 'choice', 'seat': 0, 'select': {'zone': 'hand', 'index': index}},
    ])
    assert report['success'] and not report['pending'], report['errors']
    assert report['after'][0]['magic'] == 1
    assert [card['def_id'] for card in report['after'][0]['hand']] == ['Rose', 'Rose']
    assert {(item['op'], item['depth']) for item in report['trace']} >= {('copy_card', 0), ('resource_op', 1)}


def test_lab_can_continue_or_cancel_a_real_ui_pause():
    scenario = {
        'components': [{
            'id': 'lab:ask', 'type': 'confirm', 'title': '继续造牌？', 'controls': [],
            'buttons': [{'id': 'done', 'role': 'confirm', 'text': '继续'}],
        }],
        'steps': [
            {'op': 'request_ui', 'component': 'lab:ask'},
            {'op': 'create_card', 'card': 'vanilla:manaorb', 'zone': 'hand'},
        ],
    }
    paused = run_lab('1v1', **scenario)
    assert paused['pending'] == ['pending_v2_ui']
    assert paused['trace'][-1]['outcome'] == 'waiting'
    for button, expected_cards in [('done', ['ManaOrb']), ('cancel', [])]:
        report = run_lab('1v1', **scenario, actions=[
            {'action': 'ui', 'seat': 0, 'input': {'button': button}},
        ])
        assert report['success'] and not report['pending'], report['errors']
        assert [card['def_id'] for card in report['after'][0]['hand']] == expected_cards


def test_lab_replays_an_authoritative_team_counter():
    scenario = {'card': 'vanilla:manaorb', 'steps': [],
                'players': [{}, {}, {'hand': ['vanilla:magicnazar']}]}
    paused = run_lab('2v2', **scenario)
    assert paused['pending'] == ['pending_response']
    report = run_lab('2v2', **scenario, actions=[
        {'action': 'response', 'seat': 2, 'index': 0},
    ])
    assert report['success'] and not report['pending'], report['errors']
    assert report['after'][2]['statuses'].get('magic_nazar') == 1
    assert any('被魔法邪眼反制，失效' in line for line in report['log'])
