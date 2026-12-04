import pytest

from cards import CARD_DEFS, CardDef, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.content.mod_validation import validate_mod_v2
from mod_runtime_v2 import run_v2_steps


@pytest.mark.parametrize('engine_type, other_seat', [(GameEngine, 1), (GameEngine2v2, 2)])
def test_schedule_counts_only_later_completed_plays(engine_type, other_seat, monkeypatch):
    gate = {'op': 'eq', 'a': {'op': 'var', 'name': 'ready'}, 'b': 1}
    timer = {'op': 'schedule', 'event': 'card_played', 'after': 3, 'when': gate,
             'body': [{'op': 'player_var_change', 'mode': 'add', 'name': 'fired', 'value': 1}]}
    for name, steps in [('timer', [timer]), ('filler', [])]:
        card_id = f'fixture:{name}'
        monkeypatch.setitem(CARD_DEFS, card_id, CardDef(
            card_id, name, name, 0, 0, 'bloom', 1, 'common', '', '',
            v2_events={'on_play': {'steps': steps}},
        ))
    engine = engine_type()
    engine.phase = 'action'
    engine.round_num = 2

    def play(seat, card_id):
        engine.current_player = seat
        card = CardInstance(card_id)
        engine.players[seat].hand.append(card)
        if engine_type is GameEngine2v2:
            result = engine.play_card(seat, card.instance_id, seat)
        else:
            result = engine.play_card(seat, card.instance_id)
        assert result['success'] and card not in engine.players[seat].hand, result
        if result.get('needs_response'):
            assert engine.resolve_forced_response()['success']

    play(0, 'fixture:timer')
    assert len(engine.timed_effects) == 1
    play(other_seat, 'fixture:filler')
    play(0, 'fixture:filler')
    play(0, 'fixture:filler')
    assert 'fired' not in engine.players[0].custom_vars
    engine.players[0].custom_vars['ready'] = 1
    play(0, 'fixture:filler')
    assert engine.players[0].custom_vars.get('fired') == 1
    assert engine.timed_effects == []


def test_schedule_during_turn_start_can_only_fire_on_a_future_turn():
    engine = GameEngine()
    engine._ensure_turn_boundary()
    engine._begin_timed_turn_event(0)
    result = run_v2_steps(engine, {'source_player': 0}, [{
        'op': 'schedule', 'event': 'target_turn_start',
        'body': [{'op': 'log', 'message': 'scheduled start'}],
    }])
    assert result['success'], result
    engine._run_timed_effects_for_turn(0)
    assert 'scheduled start' not in engine.log
    engine._finish_turn_boundary()
    engine._ensure_turn_boundary()
    engine._run_timed_effects_for_turn(0)
    assert 'scheduled start' in engine.log


def test_schedule_rejects_ambiguous_timing_and_empty_bodies():
    document = {
        'format_version': 2, 'manifest': {'id': 'test', 'version': '1.0.0', 'api_version': '2.0', 'name': 'Test'},
        'registries': {'cards': [{'id': 'test:timer', 'events': {'on_play': {'steps': [{
            'op': 'schedule', 'event': 'owner_turn_start', 'after': 0, 'duration': 1, 'body': [],
        }]}}}]},
    }
    errors = validate_mod_v2(document).errors
    assert all(any(f'on_play.steps[0].{field}' in error for error in errors)
               for field in ('event', 'after', 'duration', 'body'))
