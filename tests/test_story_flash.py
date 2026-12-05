"""Tests for the [闪击] (flash) trigger framework."""

from pathlib import Path
import io
import unittest

from gtn.rules import story_flash as flash

ENGINE = Path(__file__).resolve().parents[1] / 'gtn' / 'rules' / 'story_engine.py'


class FlashTableTest(unittest.TestCase):
    def test_thirteen_cards_carry_flash_text(self):
        self.assertEqual(len(flash.FLASH_TABLE), 14)
        self.assertEqual(len(flash.PASSIVE_TABLE), 5)

    def test_thresholds_match_the_sheet(self):
        self.assertEqual(flash.flash_thresholds("golden_leaf"), [1])
        self.assertEqual(flash.flash_thresholds("lightning"), [2])
        self.assertEqual(flash.flash_thresholds("prism_stone"), [1, 3, 5])
        self.assertEqual(flash.flash_thresholds("brick"), [2])
        self.assertEqual(flash.flash_thresholds("iron_shard"), [1])
        self.assertEqual(flash.flash_thresholds("wind"), [3])
        self.assertEqual(flash.flash_thresholds("basic"), [])

    def test_every_entry_is_well_formed(self):
        for card_id, entries in flash.FLASH_TABLE.items():
            with self.subTest(card=card_id):
                self.assertTrue(entries)
                last = 0
                for entry in entries:
                    self.assertGreaterEqual(entry["threshold"], 1)
                    self.assertGreaterEqual(entry["threshold"], last)
                    last = entry["threshold"]
                    if entry.get("repeat"):
                        self.assertFalse(entry.get("effects"))
                    else:
                        self.assertTrue(entry.get("effects"), "empty flash effect list")


class PendingTest(unittest.TestCase):
    def combat(self, played, bonus=None):
        return {"cards_played_this_turn": played, "flash_bonus": bonus or {}}

    def test_first_card_triggers_a_threshold_of_one(self):
        card = {"def_id": "golden_leaf", "instance_id": "c1"}
        entries = flash.pending(self.combat(1), card)
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["repeat"])
        self.assertEqual(entries[0]["position"], 1)

    def test_threshold_gates_the_trigger(self):
        card = {"def_id": "lightning", "instance_id": "c2"}
        self.assertEqual(len(flash.pending(self.combat(1), card)), 1)
        self.assertEqual(len(flash.pending(self.combat(2), card)), 1)
        self.assertEqual(flash.pending(self.combat(3), card), [])

    def test_every_satisfied_threshold_fires_in_order(self):
        # 「前 X 张」= 本回合第 position 张时 position <= X 即算满足，
        # 「每一档都触发」：所以第 1 张打出时 1/3/5 三档全部满足；
        # 第 3 张时只剩 3/5，第 5 张只剩 5（用户 2026-12-03 的裁定）。
        card = {"def_id": "prism_stone", "instance_id": "c3"}
        self.assertEqual([e["threshold"] for e in flash.pending(self.combat(1), card)], [1, 3, 5])
        self.assertEqual([e["threshold"] for e in flash.pending(self.combat(2), card)], [3, 5])
        self.assertEqual([e["threshold"] for e in flash.pending(self.combat(3), card)], [3, 5])
        self.assertEqual([e["threshold"] for e in flash.pending(self.combat(5), card)], [5])
        self.assertEqual(flash.pending(self.combat(6), card), [])

    def test_per_instance_bonus_raises_the_threshold(self):
        card = {"def_id": "brick", "instance_id": "c4"}
        self.assertEqual(flash.pending(self.combat(3), card), [])
        combat = self.combat(3, bonus={"c4": 3})
        entries = flash.pending(combat, card)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["effective_threshold"], 5)

    def test_zero_or_missing_counter_triggers_nothing(self):
        card = {"def_id": "golden_leaf", "instance_id": "c5"}
        self.assertEqual(flash.pending({}, card), [])
        self.assertEqual(flash.pending({"cards_played_this_turn": 0}, card), [])

    def test_unknown_cards_and_instances_are_safe(self):
        self.assertEqual(flash.pending(self.combat(3), {"def_id": "basic"}), [])
        self.assertEqual(flash.pending(self.combat(3), {}), [])

    def test_grant_and_reset(self):
        combat = {}
        flash.grant_threshold_bonus(combat, ["a", "b", "a"], 3)
        self.assertEqual(combat["flash_bonus"], {"a": 6, "b": 3})
        flash.grant_threshold_bonus(combat, ["c"], 0)
        self.assertNotIn("c", combat["flash_bonus"])
        flash.reset_turn(combat)
        self.assertEqual(combat["cards_played_this_turn"], 0)


class EngineHookTest(unittest.TestCase):
    def test_engine_imports_and_fires_flash(self):
        source = io.open(ENGINE, encoding="utf-8").read()
        self.assertIn("from gtn.rules import story_flash as flash_effects", source)
        self.assertIn("flash_effects.pending(combat, card)", source)
        self.assertIn("'type': 'flash_triggered'", source)
        self.assertIn("'type': 'flash_error'", source)
        # 触发必须发生在出牌计数 +1 之后
        hook = source.index("flash_effects.pending(combat, card)")
        counter = source.index("combat['cards_played_this_turn'] = int(combat.get('cards_played_this_turn') or 0) + 1")
        self.assertGreater(hook, counter)


if __name__ == "__main__":
    unittest.main()
