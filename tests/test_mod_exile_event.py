from pathlib import Path

import pytest

from cards import CARD_DEFS, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from mod_loader import load_mod
from mod_runtime_v2 import eval_v2_value


@pytest.fixture
def antimatter(monkeypatch):
    package = Path(__file__).resolve().parents[1] / 'mods' / 'Void Card Addition.gtnmod'
    pack = load_mod(str(package), resolve_assets=False)
    assert not pack.errors, pack.errors
    rule = next(card for card in pack.cards if card.id == 'Antimatter')
    monkeypatch.setitem(CARD_DEFS, rule.id, rule.to_card_def())


@pytest.mark.parametrize('engine_type, target', [(GameEngine, 1), (GameEngine2v2, 2)])
def test_antimatter_uses_a_canonical_previous_play_and_exiles_on_second_play(antimatter, engine_type, target):
    engine = engine_type()
    engine.current_player = 0
    engine.round_num = 2
    engine.phase = 'action'
    owner = engine.players[0]
    owner.elixir = 10
    first, second = CardInstance('Antimatter'), CardInstance('Antimatter')
    owner.hand = [first, second]

    for card in (first, second):
        choice = {'target_player_id': target}
        if engine_type is GameEngine2v2:
            result = engine.play_card(0, card.instance_id, target, choice)
        else:
            result = engine.play_card(0, card.instance_id, choice)
        assert result['success'], result
        if result.get('needs_response'):
            assert engine.resolve_forced_response()['success']
        value = eval_v2_value(engine, {'source_player': 0}, {'op': 'last_played_card'})
        assert value == 'void:antimatter'

    assert [card.instance_id for card in owner.discard] == [first.instance_id]
    assert [card.instance_id for card in owner.exile] == [second.instance_id]
    assert engine.players[target].health == 70


@pytest.mark.parametrize('engine_type', [GameEngine, GameEngine2v2])
def test_exile_event_fires_once_and_does_not_inherit_antimatters_hit_count_or_precision(antimatter, engine_type):
    engine = engine_type()
    card = CardInstance('Antimatter', instance_flags={'precision'}, extra_hits=3)
    anchor = CardInstance('Basic')
    engine.players[0].exile = [anchor]
    dodging = engine.players[-1]
    dodging.dodge = 1

    engine._put_card_in_exile(0, card)
    engine._put_card_in_exile(0, card)
    engine._run_effect_list(0, card, [{
        'op': 'move_card', 'zone': 'exile', 'card': {'ref': 'current_card'},
        'position': {'before': {'ref': 'card_instance', 'instance_id': anchor.instance_id}},
    }], None, {})

    assert engine.players[0].exile == [card, anchor]
    assert dodging.health == 100 and dodging.dodge == 0
    assert engine.players[0].health == 100
    assert [player.health for player in engine.players[1:-1]] == [90] * (len(engine.players) - 2)
