import unittest
import json
import pathlib
import zipfile

from cards import CardInstance
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2


ENGINE_TYPES = (GameEngine, GameEngine2v2)
ROOT = pathlib.Path(__file__).resolve().parents[1]


def jungle_status_defs() -> dict:
    """真实对局里由加载器填 ``engine.v2_status_defs``；测试里直接读官方包。

    Round 102 / 批次 CX：回合回复的结算改成**状态自带的 on_turn_start 事件**之后，
    测试必须能看到状态定义，否则事件根本不存在。
    """

    with zipfile.ZipFile(ROOT / "mods" / "Jungle Cards Addition.gtnmod") as archive:
        data = json.loads(archive.read("mod.json").decode("utf-8"))
    return {status["id"]: status for status in data["registries"].get("statuses") or []
            if isinstance(status, dict) and status.get("id")}


def jungle_card_steps(card_id: str) -> list:
    """取官方包里某张卡的 ``on_play`` 步骤（Round 102 / 批次 CX-2 起，「回合回复」
    的施加端就是这些步骤，不再有 ``apply_turn_regen`` 原子）。"""

    with zipfile.ZipFile(ROOT / "mods" / "Jungle Cards Addition.gtnmod") as archive:
        data = json.loads(archive.read("mod.json").decode("utf-8"))
    for card in data["registries"].get("cards") or []:
        if card.get("id") == card_id:
            event = (card.get("events") or {}).get("on_play") or {}
            return event.get("steps") if isinstance(event, dict) else list(event)
    raise AssertionError(f"包里没有卡 {card_id}")


class StatusImmunityApplicationTests(unittest.TestCase):
    @staticmethod
    def grant_status_immunity(engine, player_id=0):
        engine.players[player_id].custom_statuses["status_immune"] = 1

    @staticmethod
    def run_step(engine, kind, card, params, log="", choice=None, context=None):
        """Round 50 / 批次 AN：老测试直接调私有原子，现在改走真实数据步骤。

        ``kind`` 取 ``add`` / ``set``（``player_prop_change``）与 ``var_set``
        （``player_var_change``）——三者都是当年被合并掉的旧写法。
        """

        if kind in ("add", "set"):
            step = {"op": "player_prop_change", "mode": kind}
            step.update(params)
        else:
            step = {"op": "player_var_change", "mode": "set"}
            step.update(params)
        engine._run_effect_list(0, card, [step], None, {})

    def test_player_property_statuses_accumulate_while_suppressed(self):
        for engine_type in ENGINE_TYPES:
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                player = engine.players[0]
                card = CardInstance("Basic")
                player.poison = 3
                self.grant_status_immunity(engine)

                self.run_step(
                    engine, "add", card,
                    {"target": "self", "property": "poison", "amount": 2},
                    "",
                    None,
                    "play",
                )
                self.run_step(
                    engine, "add", card,
                    {"target": "self", "property": "dodge", "amount": 1},
                    "",
                    None,
                    "play",
                )

                self.assertEqual(player.poison, 5)
                self.assertEqual(player.dodge, 1)
                self.assertEqual(engine._get_player_property_value(0, "poison"), 0)
                self.assertEqual(engine._get_player_property_value(0, "dodge"), 0)
                self.assertEqual(
                    engine._get_player_property_value(0, "poison", include_suppressed=True),
                    5,
                )

                player.custom_statuses.clear()
                self.assertEqual(engine._get_player_property_value(0, "poison"), 5)
                self.assertEqual(engine._get_player_property_value(0, "dodge"), 1)

    def test_boolean_status_is_stored_but_inactive_during_immunity(self):
        for engine_type in ENGINE_TYPES:
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                player = engine.players[0]
                card = CardInstance("Basic")
                self.grant_status_immunity(engine)

                self.run_step(
                    engine, "set", card,
                    {"target": "self", "property": "untargetable", "value": 1},
                    "",
                    None,
                    "play",
                )

                self.assertTrue(player.untargetable)
                self.assertEqual(engine._get_player_property_value(0, "untargetable"), 0)
                player.custom_statuses.clear()
                self.assertEqual(engine._get_player_property_value(0, "untargetable"), 1)

    # 设计 2026-09-29：三角形状态已随改版废弃（原三角形免疫用例随之移除；
    # triangle_stacks 字段仅为旧回放兼容保留）。

    def test_named_builtin_and_custom_statuses_stack_while_suppressed(self):
        for engine_type in ENGINE_TYPES:
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                player = engine.players[0]
                card = CardInstance("Basic")
                self.grant_status_immunity(engine)

                engine._atomic_status_op(
                    0,
                    card,
                    {"action": "add", "target": "self", "status": "poison", "amount": 2},
                    "",
                    None,
                    "play",
                )
                engine._atomic_status_op(
                    0,
                    card,
                    {"action": "add", "target": "self", "status": "hel:blazing_fire", "amount": 3},
                    "",
                    None,
                    "play",
                )

                self.assertEqual(player.poison, 2)
                self.assertEqual(player.custom_statuses.get("hel:blazing_fire"), 3)
                self.assertEqual(engine._get_status_count(0, "poison"), 0)
                self.assertEqual(engine._get_status_count(0, "hel:blazing_fire"), 0)

                player.custom_statuses.pop("status_immune", None)
                self.assertEqual(engine._get_status_count(0, "poison"), 2)
                self.assertEqual(engine._get_status_count(0, "hel:blazing_fire"), 3)

    def test_turn_regen_stacks_and_decays_without_healing_while_suppressed(self):
        for engine_type in ENGINE_TYPES:
            with self.subTest(engine=engine_type.__name__):
                engine = engine_type()
                player = engine.players[0]
                engine.v2_status_defs = jungle_status_defs()
                player.health = 50
                player.max_health = 100
                self.grant_status_immunity(engine)

                # Round 102 / 批次 CX-2：施加端改成**真实卡步骤**（Data over code），
                # 这里直接跑大丽花的 on_play，测的就不再是引擎函数而是线上那份数据。
                from mod_runtime_v2 import run_v2_steps

                run_v2_steps(
                    engine,
                    {"source_player": 0, "target_player": 0, "vars": {},
                     "card": CardInstance("Basic"), "current_event": "on_play"},
                    jungle_card_steps("jungle:dahila"),
                )

                self.assertEqual(player.health, 50)
                self.assertEqual(
                    engine._custom_status_value(
                        0,
                        "jungle:turn_heal_turns",
                        "turn_heal_turns",
                    ),
                    2,
                )
                player.custom_statuses.pop("status_immune", None)
                # Round 102 / 批次 CX：回合回复的结算已从引擎函数搬进**状态自带的
                # on_turn_start 事件**——这里改走通用触发点（与引擎回合开始同一条路）。
                engine._trigger_v2_status_events_for_player(0, "on_turn_start", {"player_id": 0})
                self.assertEqual(player.health, 53)
                self.assertEqual(
                    engine._custom_status_value(
                        0,
                        "jungle:turn_heal_turns",
                        "turn_heal_turns",
                    ),
                    1,
                )


if __name__ == "__main__":
    unittest.main()
