"""第 6 批卡牌：13 张从 PENDING 提升为可跑，并验证闪击升级档位。"""

from __future__ import annotations

import unittest

from gtn.content.story import card_catalog_v2, card_runtime_v2
from gtn.rules import story_flash


BATCH6 = (
    "triangle",
    "fragment",
    "chloroplast",
    "beeswax",
    "rna",
    "nuke",
    "magic_torch",
    "golden_leaf",
    "lightning",
    "brick",
    "iron_shard",
    "nail",
    "vine",
)

ENGINE_NEEDLES = (
    "copy_card",
    "move_cards",
)


class Batch6RuntimeTests(unittest.TestCase):
    def test_batch6_cards_are_implemented(self) -> None:
        coverage = card_runtime_v2.coverage()
        missing = [card for card in BATCH6 if card not in coverage["implemented"]]
        self.assertEqual(missing, [])
        still_pending = [card for card in BATCH6 if card in coverage["pending"]]
        self.assertEqual(still_pending, [])

    def test_coverage_stays_disjoint_and_complete(self) -> None:
        coverage = card_runtime_v2.coverage()
        implemented = set(coverage["implemented"])
        pending = set(coverage["pending"])
        catalog = {entry["id"] for entry in card_catalog_v2.CARDS}
        self.assertEqual(implemented & pending, set())
        self.assertEqual(implemented | pending, catalog)
        self.assertGreaterEqual(len(implemented), 81)

    def test_new_ops_exist_in_the_engine(self) -> None:
        import inspect

        from gtn.rules import story_engine

        source = inspect.getsource(story_engine)
        missing = [
            name for name in ENGINE_NEEDLES
            if name not in story_engine.STORY_EFFECT_TYPES
            and f"effect_type == '{name}'" not in source
        ]
        self.assertEqual(missing, [])
        self.assertIn("_equipment_effects(state['combat'], 'rna_debuff_shield')", source)

    def test_triangle_uses_conditional_power(self) -> None:
        effects = card_runtime_v2.RUNTIME["triangle"]["effects"]
        self.assertEqual(effects[0], {"type": "damage", "amount": 12})
        self.assertEqual(effects[1]["amount"], 1)
        self.assertEqual(effects[1]["then"][0]["when"], {"fields": ("power",), "offset": -4})
        upgraded = card_runtime_v2.RUNTIME["triangle"]["upgrade"]["effects"][1]
        self.assertEqual(upgraded["amount"], 2)

    def test_beeswax_doubles_only_when_upgraded(self) -> None:
        base = card_runtime_v2.RUNTIME["beeswax"]["effects"][0]
        upgraded = card_runtime_v2.RUNTIME["beeswax"]["upgrade"]["effects"][0]
        self.assertEqual(base["steps"][0]["amount"]["offset"], 13)
        self.assertNotIn("factor", base["steps"][0]["amount"])
        self.assertEqual(upgraded["steps"][0]["amount"]["factor"], 2)

    def test_magic_torch_scales_with_discarded_cards(self) -> None:
        base = card_runtime_v2.RUNTIME["magic_torch"]["effects"][0]
        upgraded = card_runtime_v2.RUNTIME["magic_torch"]["upgrade"]["effects"][0]
        self.assertEqual((base["then"][0]["amount"]["factor"], base["then"][1]["amount"]), (7, 2))
        self.assertEqual((upgraded["then"][0]["amount"]["factor"], upgraded["then"][1]["amount"]), (9, 3))

    def test_nuke_penalises_its_copy(self) -> None:
        effects = card_runtime_v2.RUNTIME["nuke"]["effects"]
        self.assertEqual(effects[0], {"type": "damage", "amount": 18})
        self.assertEqual(effects[1]["type"], "copy_card")
        self.assertEqual(effects[1]["modifiers"]["damage_bonus"], -6)


class FlashUpgradeTests(unittest.TestCase):
    def _combat(self, card: dict) -> dict:
        return {
            "cards_played_this_turn": 0,
            "hand": [card],
            "flash_bonus": {},
            "enemies": [{"id": "enemy-1", "health": 100}],
        }

    def _pending(self, card: dict) -> list:
        combat = self._combat(card)
        combat["cards_played_this_turn"] = 1
        return story_flash.pending(combat, card)

    def test_upgraded_golden_leaf_keeps_flashing_until_three(self) -> None:
        base = {"def_id": "golden_leaf", "instance_id": "c1", "upgraded": False}
        upgraded = {"def_id": "golden_leaf", "instance_id": "c2", "upgraded": True}
        self.assertEqual([entry["threshold"] for entry in self._pending(base)], [1])

        combat = self._combat(upgraded)
        for position in (1, 2, 3, 4):
            combat["cards_played_this_turn"] = position
            thresholds = [entry["threshold"] for entry in story_flash.pending(combat, upgraded)]
            expected = [3] if position <= 3 else []
            self.assertEqual(thresholds, expected, position)

    def test_upgraded_iron_shard_widens_the_window(self) -> None:
        upgraded = {"def_id": "iron_shard", "instance_id": "c1", "upgraded": True}
        combat = self._combat(upgraded)
        for position, expected in ((1, [3]), (3, [3]), (4, [])):
            combat["cards_played_this_turn"] = position
            thresholds = [entry["threshold"] for entry in story_flash.pending(combat, upgraded)]
            self.assertEqual(thresholds, expected, position)

    def test_upgraded_brick_and_vine_raise_amounts(self) -> None:
        self.assertIn("upgrade_threshold", story_flash.FLASH_TABLE["golden_leaf"][0])
        self.assertIn("upgrade_threshold", story_flash.FLASH_TABLE["iron_shard"][0])

        for card_id in ("brick", "vine"):
            entry = story_flash.FLASH_TABLE[card_id][0]
            self.assertIn("upgrade_effects", entry, card_id)

        brick_up = story_flash.FLASH_TABLE["brick"][0]["upgrade_effects"]
        self.assertEqual([effect["amount"] for effect in brick_up], [2, 2])

    def test_pending_uses_upgrade_effects(self) -> None:
        upgraded = {"def_id": "brick", "instance_id": "c1", "upgraded": True}
        combat = self._combat(upgraded)
        combat["cards_played_this_turn"] = 1
        entries = story_flash.pending(combat, upgraded)
        self.assertEqual(len(entries), 1)
        self.assertEqual([effect["amount"] for effect in entries[0]["effects"]], [2, 2])


if __name__ == "__main__":
    unittest.main()
