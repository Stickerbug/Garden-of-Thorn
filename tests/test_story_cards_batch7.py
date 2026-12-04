"""第 7 批卡牌：10 张从 PENDING 提升，覆盖弃牌换抽、力量倍率、额外回合与抽牌阶段钩子。"""

from __future__ import annotations

import inspect
import unittest

from gtn.content.story import card_catalog_v2, card_runtime_v2
from gtn.rules import story_engine, story_flash


BATCH7 = (
    "enchanted_amulet",
    "heavy",
    "maple",
    "daisy",
    "nitro",
    "magic_feather",
    "saw_blade",
    "wind",
    "prism_stone",
    "soul_splitter",
)

NEW_OPS = (
    "draw_and_power_from_selected",
    "damage_other_enemies_same",
    "discard_costly_draw_same",
)


class Batch7CoverageTests(unittest.TestCase):
    def test_batch7_cards_are_implemented(self) -> None:
        coverage = card_runtime_v2.coverage()
        missing = [card for card in BATCH7 if card not in coverage["implemented"]]
        self.assertEqual(missing, [])
        self.assertEqual([card for card in BATCH7 if card in coverage["pending"]], [])

    def test_coverage_totals_ninety_one(self) -> None:
        coverage = card_runtime_v2.coverage()
        implemented = set(coverage["implemented"])
        pending = set(coverage["pending"])
        catalog = {entry["id"] for entry in card_catalog_v2.CARDS}
        self.assertEqual(implemented & pending, set())
        self.assertEqual(implemented | pending, catalog)
        self.assertGreaterEqual(len(implemented), 91)
        for card in ("ankh", "assembler", "dry_grass", "mjolnir", "sewage"):
            self.assertIn(card, implemented | pending)

    def test_new_ops_exist_in_the_engine(self) -> None:
        source = inspect.getsource(story_engine)
        missing = [name for name in NEW_OPS if f"effect_type == '{name}'" not in source]
        self.assertEqual(missing, [])


class Batch7CardTests(unittest.TestCase):
    def test_heavy_multiplies_power(self) -> None:
        base = card_runtime_v2.RUNTIME["heavy"]["effects"][0]
        upgraded = card_runtime_v2.RUNTIME["heavy"]["upgrade"]["effects"][0]
        self.assertEqual((base["amount"], base["power_scale"]), (32, 6))
        self.assertEqual((upgraded["amount"], upgraded["power_scale"]), (36, 8))

    def test_enchanted_amulet_discards_then_scales(self) -> None:
        effects = card_runtime_v2.RUNTIME["enchanted_amulet"]["effects"]
        self.assertEqual([effect["type"] for effect in effects], [
            "damage",
            "active_discard",
            "draw_and_power_from_selected",
        ])
        self.assertEqual(effects[1]["amount"], 3)
        upgraded = card_runtime_v2.RUNTIME["enchanted_amulet"]["upgrade"]["effects"]
        self.assertEqual(upgraded[0]["amount"], 25)
        self.assertEqual(upgraded[1]["amount"], 4)

    def test_maple_caps_extra_hits(self) -> None:
        base = card_runtime_v2.RUNTIME["maple"]["effects"][1]
        upgraded = card_runtime_v2.RUNTIME["maple"]["upgrade"]["effects"][1]
        self.assertEqual(base["type"], "random_damage_per_discards")
        self.assertEqual((base["amount"], base["divisor"], base["max_hits"]), (7, 2, 5))
        self.assertEqual((upgraded["amount"], upgraded["max_hits"]), (9, 7))

    def test_nitro_grants_extra_turn_with_broken(self) -> None:
        effects = card_runtime_v2.RUNTIME["nitro"]["effects"]
        self.assertEqual(effects[0], {"type": "damage", "amount": 14})
        self.assertEqual(effects[1], {"type": "immediate_extra_turn", "amount": 2})
        upgraded = card_runtime_v2.RUNTIME["nitro"]["upgrade"]["effects"][1]
        self.assertEqual(upgraded["amount"], 1)

    def test_magic_feather_upgrade_drops_cannot_draw(self) -> None:
        base = card_runtime_v2.RUNTIME["magic_feather"]["effects"]
        upgraded = card_runtime_v2.RUNTIME["magic_feather"]["upgrade"]["effects"]
        self.assertIn({"type": "cannot_draw"}, base)
        self.assertNotIn({"type": "cannot_draw"}, upgraded)
        self.assertEqual(upgraded, [{"type": "elixir_from_hand", "amount": 1}])

    def test_soul_splitter_is_an_equipment_limit(self) -> None:
        base = card_runtime_v2.RUNTIME["soul_splitter"]["effects"][0]
        upgraded = card_runtime_v2.RUNTIME["soul_splitter"]["upgrade"]["effects"][0]
        self.assertEqual(base, {"type": "equipment", "script": "soul_splitter", "amount": 1})
        self.assertEqual(upgraded["amount"], 2)

    def test_prism_stone_triggers_on_play_instead_of_draw_phase(self) -> None:
        source = inspect.getsource(story_engine)
        # 表5《卡牌》R50：五彩石只在打出时按[闪击]结算，抽牌阶段结束不再自动弃置。
        self.assertNotIn("if item.get('def_id') == 'prism_stone'", source)
        entry = story_flash.FLASH_TABLE["prism_stone"]
        self.assertEqual([item["threshold"] for item in entry], [1, 3, 5])


class Batch7FlashTests(unittest.TestCase):
    def test_daisy_defers_damage_to_next_turn(self) -> None:
        entry = story_flash.FLASH_TABLE["daisy"][0]
        self.assertEqual(entry["threshold"], 2)
        self.assertEqual(
            entry["effects"][0],
            {"type": "delayed_all_enemy_damage", "amount": 12},
        )

    def test_saw_blade_hits_other_enemies_with_upgrade(self) -> None:
        entry = story_flash.FLASH_TABLE["saw_blade"][0]
        self.assertEqual(entry["effects"][0]["type"], "damage_other_enemies_same")
        self.assertEqual(entry["effects"][0]["amount"], 16)
        self.assertEqual(entry["upgrade_effects"][0]["amount"], 21)

    def test_wind_discards_costly_cards(self) -> None:
        entry = story_flash.FLASH_TABLE["wind"][0]
        self.assertEqual(entry["threshold"], 3)
        self.assertEqual(entry["effects"][0], {"type": "discard_costly_draw_same"})


if __name__ == "__main__":
    unittest.main()
