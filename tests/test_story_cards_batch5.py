"""故事卡牌改版 · 第 5 批（抽牌/战斗结束/新原语）接线测试（2026-12-03）。"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from gtn.content.story import card_registry, card_runtime_v2
from gtn.rules import story_engine


ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE_SOURCE = (ROOT / "gtn/rules/story_engine.py").read_text(encoding="utf-8")

BATCH5 = (
    "powder",
    "magic_assembler",
    "sponge",
    "disc",
    "cotton",
    "rice",
    "trident",
    "magic_shell",
    "rmb",
    "mark",
)


def _equipment(def_id, **effect):
    return {
        "instance_id": f"eq-{def_id}",
        "def_id": def_id,
        "upgraded": False,
        "effects": [dict({"type": "equipment"}, **effect)],
    }


class BatchFiveWiringTests(unittest.TestCase):
    def setUp(self):
        self.token = card_registry.activate(2)

    def tearDown(self):
        card_registry.deactivate(self.token)

    def test_engine_exposes_new_hooks_and_ops(self):
        needles = (
            "def _run_draw_equipment(state, card, seed, events):",
            "def _run_combat_end_equipment(state, events):",
            "_run_draw_equipment(state, card, seed, events)",
            "_run_combat_end_equipment(state, events)",
            "elif effect_type == 'grant_draw_shield':",
            "elif effect_type == 'swift_all_hand':",
            "elif effect_type == 'self_to_draw_top':",
            "'card_to_draw_top'",
            "combat['draw_shield_amount'] = 0",
        )
        missing = [needle for needle in needles if needle not in ENGINE_SOURCE]
        self.assertEqual(missing, [], f"引擎缺少接线：{missing}")

    def test_batch_cards_are_implemented(self):
        for card_id in BATCH5:
            with self.subTest(card=card_id):
                self.assertIn(card_id, card_runtime_v2.RUNTIME)
                self.assertNotIn(card_id, card_runtime_v2.PENDING)

    def test_card_values(self):
        runtime = card_runtime_v2.RUNTIME

        self.assertEqual(
            runtime["powder"]["effects"][0],
            {"type": "equipment", "script": "turn_elixir", "amount": 2},
        )
        self.assertEqual(
            runtime["powder"]["upgrade"]["effects"][0],
            {"type": "equipment", "script": "turn_elixir", "amount": 3},
        )
        self.assertEqual(
            runtime["trident"]["effects"][0],
            {"type": "equipment", "script": "draw_power_every", "amount": 1, "every": 5},
        )
        self.assertEqual(runtime["trident"]["upgrade"]["effects"][0]["every"], 4)
        self.assertEqual(
            runtime["rmb"]["effects"][0],
            {"type": "equipment", "script": "combat_end_gold", "amount": 25},
        )
        self.assertEqual(runtime["rmb"]["upgrade"]["effects"][0]["amount"], 35)
        self.assertEqual(runtime["cotton"]["effects"][0], {"type": "gain_shield", "amount": 10})
        self.assertEqual(runtime["cotton"]["effects"][1], {"type": "swift_all_hand", "amount": 1})
        self.assertEqual(runtime["cotton"]["upgrade"]["cost_e"], 1)
        self.assertEqual(runtime["magic_shell"]["effects"][0], {"type": "grant_draw_shield", "amount": 2})
        self.assertEqual(runtime["magic_shell"]["effects"][1], {"type": "draw", "amount": 3})
        self.assertEqual(runtime["magic_shell"]["upgrade"]["effects"][1], {"type": "draw", "amount": 4})
        self.assertEqual(runtime["rice"]["effects"][0], {"type": "damage", "amount": 7})
        self.assertEqual(runtime["rice"]["upgrade"]["effects"][0]["amount"], 11)
        self.assertEqual(runtime["mark"]["effects"][0], {"type": "status", "status": "stun", "amount": 1})
        self.assertEqual(runtime["mark"]["upgrade"]["cost_e"], 2)
        self.assertEqual(
            runtime["disc"]["effects"][0],
            {"type": "temporary_effect", "script": "disc_active"},
        )

    def test_trident_counts_draws(self):
        state = {
            "card_rules_version": 2,
            "phase": "combat",
            "combat": {
                "hand": [],
                "draw_pile": [],
                "discard_pile": [],
                "equipment": [_equipment("trident", script="draw_power_every", amount=1, every=5)],
                "power": 0,
            },
        }
        events = []
        for index in range(5):
            story_engine._run_draw_equipment(
                state, {"instance_id": f"c{index}", "def_id": "basic", "upgraded": False}, 1, events,
            )
        self.assertEqual(state["combat"]["power"], 1)
        self.assertIn("equipment_triggered", [event.get("type") for event in events])

    def test_magic_shell_shields_every_draw(self):
        state = {
            "card_rules_version": 2,
            "phase": "combat",
            "combat": {
                "hand": [],
                "draw_pile": [],
                "discard_pile": [],
                "equipment": [],
                "power": 0,
                "shield": 0,
                "draw_shield_amount": 2,
            },
        }
        story_engine._run_draw_equipment(
            state, {"instance_id": "c1", "def_id": "basic", "upgraded": False}, 1, [],
        )
        self.assertEqual(state["combat"]["shield"], 2)

    def test_rmb_pays_out_after_combat(self):
        state = {
            "card_rules_version": 2,
            "phase": "combat",
            "player": {"gold": 10},
            "combat": {
                "hand": [],
                "draw_pile": [],
                "discard_pile": [],
                "equipment": [_equipment("rmb", script="combat_end_gold", amount=25)],
                "power": 0,
            },
        }
        events = []
        story_engine._run_combat_end_equipment(state, events)
        self.assertEqual(state["player"]["gold"], 35)
        self.assertEqual(events[0]["type"], "gold_gained")
        self.assertEqual(events[0]["amount"], 25)


if __name__ == "__main__":
    unittest.main()
