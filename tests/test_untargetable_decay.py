"""Targetability from responses expires at the next own turn."""

import pytest

from cards import CARD_DEFS, CardDef, CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2


ATTACK_TEST_CARD_ID = "__test_untargetable_attack__"
CUCUMBER_TEST_CARD_ID = "__test_untargetable_cucumber__"


def setup_module():
    # 攻击牌：任意一张攻击本人对手的“荆棘”牌都会开响应窗口（与
    CARD_DEFS[ATTACK_TEST_CARD_ID] = CardDef(
        id=ATTACK_TEST_CARD_ID,
        name_en="Untargetable Attack Test",
        name_cn="不可选中攻击测试",
        cost_e=1,
        cost_m=0,
        card_type="thorn",
        count=1,
        quality="test",
        description="",
        effect_text="",
        flags=set(),
        damage=1,
    )
    # 反制牌：字段与 ``ocean:cucumber`` 的数据声明一致（mods/Ocean Cards
    # Addition.gtnmod → mod.json 的 events.on_response）。
    CARD_DEFS[CUCUMBER_TEST_CARD_ID] = CardDef(
        id=CUCUMBER_TEST_CARD_ID,
        name_en="Cucumber Layer Test",
        name_cn="黄瓜层数测试",
        cost_e=1,
        cost_m=0,
        card_type="guard",
        count=1,
        quality="test",
        description="",
        effect_text="",
        flags={"exile"},
        response_trigger="targeted",
        v2_events={
            "on_response": {
                "steps": [],
                "resolution": {
                    "suppress_responder_untargetable": True,
                    "after_resolution": [
                        {"op": "status_op", "action": "add", "status": "untargetable", "amount": 1},
                    ],
                },
            },
        },
    )


def teardown_module():
    CARD_DEFS.pop(ATTACK_TEST_CARD_ID, None)
    CARD_DEFS.pop(CUCUMBER_TEST_CARD_ID, None)


def make_engine(engine_cls):
    engine = engine_cls()
    engine.phase = "action"
    engine.round_num = 1
    engine.first_player = 0
    engine.current_player = 0
    for player in engine.players:
        player.health = 100
        player.max_health = 100
        player.elixir = 100
        player.magic = 100
        player.hand = []
        player.deck = []
        player.discard = []
        player.exile = []
        player.equipment = []
    return engine


def turn_start_log(engine):
    return "\n".join(str(entry) for entry in getattr(engine, "log", []) or [])


@pytest.mark.parametrize("engine_cls", [GameEngine, GameEngine2v2])
def test_untargetable_layer_decays_on_own_turn_start_in_every_mode(engine_cls):
    """三引擎对照：本人回合开始时一层不可选中必须衰减为 0。"""
    engine = make_engine(engine_cls)
    engine.players[0].untargetable = 1

    engine._apply_turn_start_effects(0)

    assert engine.players[0].untargetable == 0
    assert "不可选中效果结束" in turn_start_log(engine)
    # 对手不该被牵连
    assert int(getattr(engine.players[1], "untargetable", 0) or 0) == 0


@pytest.mark.parametrize("engine_cls", [GameEngine, GameEngine2v2])
def test_untargetable_layers_decay_one_per_turn(engine_cls):
    """多层不可选中每回合只掉一层，且中途不写“结束”日志。"""
    engine = make_engine(engine_cls)
    engine.players[1].untargetable = 2

    engine._apply_turn_start_effects(1)
    assert engine.players[1].untargetable == 1
    assert "不可选中效果结束" not in turn_start_log(engine)

    engine._apply_turn_start_effects(1)
    assert engine.players[1].untargetable == 0
    assert "不可选中效果结束" in turn_start_log(engine)
