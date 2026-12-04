"""Single-card move and copy effects share placement without changing RNG use."""

from unittest.mock import patch

import pytest

from cards import CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2


@pytest.mark.parametrize('engine_class', (GameEngine, GameEngine2v2))
@pytest.mark.parametrize('effect,zone', (
    ({'op': 'move_card', 'zone': 'deck'}, 'deck'),
    ({'op': 'move_card', 'zone': 'discard'}, 'discard'),
    ({'op': 'move_card', 'zone': 'exile'}, 'exile'),
    ({'op': 'create_card', 'zone': 'deck', 'card': 'vanilla:basic'}, 'deck'),
    ({'op': 'copy_card', 'zone': 'deck'}, 'deck'),
    ({'op': 'copy_card', 'zone': 'discard'}, 'discard'),
))
@pytest.mark.parametrize('position', ('top', 'bottom', 'random_top', 'random'))
def test_single_card_placement_through_effects(engine_class, effect, zone, position):
    engine = engine_class()
    player = engine.players[0]
    source = CardInstance('Basic', power_value=3)
    player.hand = [source]
    existing = [CardInstance('Basic'), CardInstance('Basic')]
    setattr(player, zone, existing[:])
    context = {}

    with patch('game_engine.random.randint', return_value=1) as randint:
        engine._run_effect_list(
            0, source, [{**effect, 'position': position, 'log': 'placed'}], {}, context,
        )

    pile = getattr(player, zone)
    assert len(pile) == 3
    if position == 'random':
        randint.assert_called_once_with(0, 2)
        assert (pile[0], pile[2]) == tuple(existing)
        placed = pile[1]
    else:
        randint.assert_not_called()
        if position == 'bottom':
            assert pile[:2] == existing
            placed = pile[-1]
        else:
            assert pile[1:] == existing
            placed = pile[0]
    assert placed.def_id == 'Basic'
    if effect['op'] == 'move_card' and 'mode' not in effect:
        assert placed is source
        assert not player.hand
        assert 'last_created_card_instance_id' not in context
    else:
        assert player.hand == [source]
        assert placed.instance_id != source.instance_id
        assert context['last_created_card_instance_id'] == placed.instance_id
        if effect['op'] == 'copy_card':
            assert placed.power_value == source.power_value
    assert engine.log[-1].endswith('placed')


@pytest.mark.parametrize('engine_class', (GameEngine, GameEngine2v2))
def test_random_copy_consumes_one_draw_even_when_discard_is_empty(engine_class):
    engine = engine_class()
    player = engine.players[0]
    player.discard.clear()
    source = CardInstance('Basic')

    with patch('game_engine.random.randint', return_value=0) as randint:
        engine._run_effect_list(0, source, [{
            'op': 'copy_card', 'zone': 'discard', 'position': 'random',
        }], {}, {})

    randint.assert_called_once_with(0, 0)
    assert [card.def_id for card in player.discard] == ['Basic']


def test_copy_inserts_at_an_instance_anchor_in_the_recipients_hand():
    engine = GameEngine2v2()
    source = CardInstance('Basic', power_value=3)
    first, second = CardInstance('Basic'), CardInstance('Basic')
    engine.players[0].hand = [source]
    engine.players[2].hand = [first, second]
    engine._run_effect_list(0, source, [{
        'op': 'copy_card', 'target': 2, 'zone': 'hand',
        'position': {'before': {'ref': 'card_instance', 'instance_id': second.instance_id}},
        'basis': 'printed', 'properties': {'cost_e': 0}, 'tags': ['vanilla:exile'],
    }], {'target_instance_id': first.instance_id}, {})

    assert engine.players[0].hand == [source]
    left, copy, right = engine.players[2].hand
    assert (left, right) == (first, second)
    assert copy.instance_id not in (source.instance_id, first.instance_id, second.instance_id)
    assert (copy.def_id, copy.cost_e, copy.power_value, copy.instance_flags) == ('Basic', 0, 0, {'exile'})


def test_move_reorders_a_full_hand_without_reentering_it():
    engine = GameEngine()
    player = engine.players[0]
    player.hand = [CardInstance('Basic') for _ in range(player.hand_limit())]
    before = player.hand.copy()
    entered = []
    player._enter_hand_callback = lambda _, card: entered.append(card)
    engine._run_effect_list(0, before[-1], [{
        'op': 'move_card', 'zone': 'hand', 'card': {'ref': 'current_card'},
        'position': {'before': {'ref': 'card_instance', 'instance_id': before[0].instance_id}},
    }], None, {})

    assert player.hand == [before[-1], *before[:-1]]
    assert entered == []


@pytest.mark.parametrize('zone', ('hand', 'deck', 'discard', 'exile', 'equipment'))
def test_move_uses_the_same_target_field_for_every_zone(zone):
    engine = GameEngine2v2()
    card = CardInstance('Leaf')
    engine.players[0].hand = [card]
    engine._run_effect_list(0, card, [{
        'op': 'move_card', 'zone': zone, 'target': 2, 'log': False,
    }], None, {})

    assert not engine.players[0].hand
    received = getattr(engine.players[2], zone)[0]
    assert (received.card_instance if zone == 'equipment' else received) is card
    assert engine.log == []


def test_batch_move_combines_a_zone_query_and_picked_cards_in_order():
    engine = GameEngine()
    player = engine.players[0]
    from_discard, picked, untouched = [CardInstance('Basic') for _ in range(3)]
    player.hand = [picked, untouched]
    player.discard = [from_discard]
    player.deck = []
    engine._run_effect_list(0, None, [{
        'op': 'move_card', 'mode': 'batch', 'zone': 'deck',
        'cards': [
            {'selector': 'zone_cards', 'zone': 'discard', 'owner': 'self'},
            {'ref': 'selected_cards'},
            {'ref': 'card_instance', 'instance_id': from_discard.instance_id},
        ],
    }], None, {'chosen_cards': [picked]})

    assert player.deck == [from_discard, picked]
    assert player.hand == [untouched]
    assert player.discard == []


@pytest.mark.parametrize('engine_class', (GameEngine, GameEngine2v2))
@pytest.mark.parametrize('position', ('top', 'bottom', 'random_top', 'random'))
def test_batch_move_preserves_pick_order_and_random_calls(engine_class, position):
    engine = engine_class()
    player = engine.players[0]
    source = CardInstance('Basic')
    first, second, old_top, old_bottom = [CardInstance('Basic') for _ in range(4)]
    player.hand = [source, first, second]
    player.deck = [old_top, old_bottom]
    effect = {'op': 'move_card', 'mode': 'batch', 'zone': 'deck', 'position': position}

    with (
        patch('game_engine.random.randint', side_effect=[0, 3]) as randint,
        patch('game_engine.random.shuffle', side_effect=list.reverse) as shuffle,
    ):
        engine._run_effect_list(0, source, [effect], {}, {'chosen_cards': [second, first]})

    assert player.hand == [source]
    if position == 'random':
        assert [call.args for call in randint.call_args_list] == [(0, 2), (0, 3)]
        assert player.deck == [second, old_top, old_bottom, first]
    else:
        randint.assert_not_called()
        assert player.deck == {
            'top': [second, first, old_top, old_bottom],
            'bottom': [old_top, old_bottom, second, first],
            'random_top': [first, second, old_top, old_bottom],
        }[position]
    assert shuffle.call_count == (1 if position == 'random_top' else 0)
