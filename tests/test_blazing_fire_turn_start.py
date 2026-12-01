"""烈火在 1v1 和 2v2 普通回合及预知恢复时转换为灼烧（反馈 #113）。"""

import pytest

from cards import CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2


def make_engine(engine_cls):
    engine = engine_cls()
    engine.phase = 'action'
    engine.round_num = 1
    engine.first_player = 0
    engine.current_player = 0
    for player in engine.players:
        player.health = 100
        player.max_health = 100
        player.elixir = 100
        player.magic = 100
        player.fire = 0
        player.poison = 0
        player.custom_statuses = {}
        player.hand = []
        player.deck = []
        player.discard = []
        player.exile = []
        player.equipment = []
    return engine


@pytest.mark.parametrize('engine_cls', [GameEngine, GameEngine2v2])
@pytest.mark.parametrize('foresight', [False, True])
def test_blazing_fire_converts_to_burn_on_own_turn_start(engine_cls, foresight):
    engine = make_engine(engine_cls)
    player = engine.players[0]
    player.custom_statuses['hel:blazing_fire'] = 3
    if foresight:
        engine.round_num = 2
        player.foresight = 1
        player.hand = [CardInstance('Basic')]
        player.deck = [CardInstance('Bone') for _ in range(3)]

    engine._start_player_turn(0)
    if foresight:
        assert engine.pending_choice['choice_type'] == 'foresight_replace'
        assert (player.fire, player.health) == (0, 100)
        assert engine.resolve_choice(0, {'selected_instance_ids': []})['success']

    assert player.fire == 3
    # 1v1 的既有语义：烈火转换出的 F 在同一回合开始结算。
    assert player.health == 97
    assert sum('烈火施加3层灼烧' in str(line) for line in engine.log) == 1
    assert engine.players[1].fire == 0
