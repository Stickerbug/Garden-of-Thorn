"""故事卡牌改版 · 装备类（root）接线测试（2026-12-03）。"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from gtn.content.story import card_registry, card_runtime_v2
from gtn.rules import story_engine, story_flash


ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE_SOURCE = (ROOT / "gtn/rules/story_engine.py").read_text(encoding="utf-8")


def _equipment(def_id, script, amount):
    return {
        "instance_id": f"eq-{def_id}",
        "def_id": def_id,
        "upgraded": False,
        "effects": [{"type": "equipment", "script": script, "amount": amount}],
    }


class EquipmentWiringTests(unittest.TestCase):
    def setUp(self):
        self.token = card_registry.activate(2)

    def tearDown(self):
        card_registry.deactivate(self.token)

    def test_engine_exposes_flash_equipment_hook(self):
        needles = (
            "STORY_EQUIPMENT_V2_SCRIPTS = (",
            "def _run_flash_equipment(state, card, seed, events):",
            "_run_flash_equipment(state, card, seed, events)",
            "equipment_script == 'dead_branch'",
            "azalea5",
            "azalea6",
        )
        missing = [needle for needle in needles if needle not in ENGINE_SOURCE]
        self.assertEqual(missing, [], f"引擎缺少接线：{missing}")

    def test_card_entries_carry_equipment_scripts(self):
        runtime = card_runtime_v2.RUNTIME

        def script_of(card_id, key="effects"):
            entry = runtime[card_id][key]
            if key == "upgrade":
                entry = entry["effects"]
            return entry[0]

        expected = {
            ("shell", "effects"): {"type": "equipment", "script": "start_shield", "amount": 7},
            ("shell", "upgrade"): {"type": "equipment", "script": "start_shield", "amount": 10},
            ("crystal_leaf", "effects"): {"type": "equipment", "script": "start_power", "amount": 2},
            ("pearl", "effects"): {"type": "equipment", "script": "pearl", "amount": 5},
            ("pearl", "upgrade"): {"type": "equipment", "script": "pearl", "amount": 7},
            ("magic_pearl", "effects"): {"type": "equipment", "script": "magic_pearl", "amount": 3},
            ("dead_branch", "effects"): {"type": "equipment", "script": "dead_branch", "amount": 1},
            ("silk_thread", "effects"): {"type": "equipment", "script": "silk_thread", "amount": 1},
            ("pig_iron", "effects"): {"type": "equipment", "script": "pig_iron", "amount": 2},
        }
        for (card_id, key), value in expected.items():
            with self.subTest(card=card_id, key=key):
                self.assertEqual(script_of(card_id, key), value)

        for card_id in ("dead_branch", "silk_thread", "pig_iron"):
            with self.subTest(card=card_id, cost="upgrade"):
                self.assertEqual(runtime[card_id]["upgrade"]["cost_e"], 0)

        azalea = runtime["azalea"]["effects"]
        self.assertEqual(azalea[0], {"type": "gain_shield", "amount": 11})
        self.assertEqual(azalea[1], {"type": "equipment", "script": "azalea5", "amount": 5})
        for card_id in ("shell", "crystal_leaf", "pearl", "magic_pearl", "dead_branch", "silk_thread", "pig_iron", "azalea"):
            with self.subTest(card=card_id, pending=False):
                self.assertNotIn(card_id, card_runtime_v2.PENDING)

    def test_silk_thread_draws_one_card_on_flash(self):
        state = {
            "card_rules_version": 2,
            "phase": "combat",
            "combat": {
                "hand": [],
                "draw_pile": [{"instance_id": "d1", "def_id": "basic", "upgraded": False}],
                "discard_pile": [],
                "equipment": [_equipment("silk_thread", "silk_thread", 1)],
                "power": 0,
                "temporary_power": 0,
            },
        }
        events = []
        story_engine._run_flash_equipment(
            state, {"instance_id": "c1", "def_id": "basic", "upgraded": False}, 1, events,
        )
        self.assertEqual(len(state["combat"]["hand"]), 1)
        self.assertIn("draw", [event.get("type") for event in events])

    def test_pig_iron_buffs_attack_and_skill(self):
        state = {
            "card_rules_version": 2,
            "phase": "combat",
            "combat": {
                "hand": [],
                "draw_pile": [],
                "discard_pile": [],
                "equipment": [_equipment("pig_iron", "pig_iron", 2)],
                "power": 0,
                "temporary_power": 0,
            },
        }
        story_engine._run_flash_equipment(
            state, {"instance_id": "c1", "def_id": "basic", "upgraded": False}, 1, [],
        )
        self.assertEqual(state["combat"]["temporary_power"], 2)
        story_engine._run_flash_equipment(
            state, {"instance_id": "c2", "def_id": "rose", "upgraded": False}, 1, [],
        )
        self.assertEqual(state["combat"]["endurance"], 1)

    def test_dead_branch_raises_flash_thresholds_after_a_discard(self):
        hand_card = {"instance_id": "h1", "def_id": "basic", "upgraded": False}
        state = {
            "card_rules_version": 2,
            "phase": "combat",
            "combat": {
                "hand": [hand_card, {"instance_id": "h2", "def_id": "rose", "upgraded": False}],
                "draw_pile": [],
                "discard_pile": [],
                "equipment": [_equipment("dead_branch", "dead_branch", 1)],
                "power": 0,
            },
        }
        story_engine._actively_discard_cards(
            state, [hand_card], 1, [], source="test",
        )
        self.assertEqual(story_flash.threshold_bonus(state["combat"], "h2"), 1)


if __name__ == "__main__":
    unittest.main()
