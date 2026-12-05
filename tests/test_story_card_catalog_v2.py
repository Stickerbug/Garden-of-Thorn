"""Tests for the 2026-12-03 story card redesign catalog (data layer only)."""

from pathlib import Path
import io
import re
import unittest

from gtn.content.story import card_catalog_v2 as catalog

TSV = Path(__file__).resolve().parents[1] / 'docs' / '故事卡牌-改版数据表.tsv'

TYPES = {"thorn", "bloom", "root", "guard"}
RARITIES = {"basic", "super", "common", "rare", "ultimate"}
POOLS = {"flower", "neutral"}


class CardCatalogTest(unittest.TestCase):
    def test_every_redesign_card_is_listed_once(self):
        self.assertEqual(len(catalog.CARDS), 96)
        ids = [card["id"] for card in catalog.CARDS]
        self.assertEqual(len(ids), len(set(ids)))
        for card_id in ids:
            self.assertRegex(card_id, r"^[a-z][a-z0-9_]*$")

    def test_required_fields_are_filled(self):
        for card in catalog.CARDS:
            with self.subTest(card=card["id"]):
                self.assertTrue(card["name_en"])
                self.assertTrue(card["name_cn"])
                self.assertIsInstance(card["cost_e"], int)
                self.assertIsInstance(card["cost_m"], int)
                self.assertGreaterEqual(card["cost_e"], 0)
                self.assertGreaterEqual(card["cost_m"], 0)
                self.assertIn(card["type"], TYPES)
                self.assertIn(card["rarity"], RARITIES)
                self.assertIn(card["pool"], POOLS)
                self.assertTrue(card["effect"])

    def test_pool_split_matches_the_sheet(self):
        self.assertEqual(catalog.pool_counts(), {"flower": 79, "neutral": 17})
        neutral = {card["name_cn"] for card in catalog.cards_for_pool("neutral")}
        self.assertIn("咖啡", neutral)
        self.assertIn("聚变", neutral)
        self.assertIn("裂变", neutral)
        self.assertNotIn("基本", neutral)

    def test_crossed_out_class_cards_are_absent(self):
        ids = set(catalog.CARDS_BY_ID)
        for excluded in ("magic_basic", "magic_rose", "quantum", "opal", "third_eye"):
            self.assertNotIn(excluded, ids)

    def test_flash_triggers_are_parsed(self):
        flash = {card["id"]: card for card in catalog.flash_cards()}
        self.assertEqual(len(flash), 13)
        self.assertEqual([t["threshold"] for t in flash["golden_leaf"]["flash"]], [1])
        self.assertEqual([t["threshold"] for t in flash["lightning"]["flash"]], [2])
        self.assertEqual([t["threshold"] for t in flash["prism_stone"]["flash"]], [1, 3, 5])
        self.assertEqual([t["threshold"] for t in flash["brick"]["flash"]], [2])
        self.assertEqual(flash["prism_stone"]["flash"][0]["text"], "抽2张牌")
        for card in catalog.flash_cards():
            thresholds = [t["threshold"] for t in card["flash"]]
            self.assertEqual(thresholds, sorted(thresholds))
            self.assertTrue(all(t >= 1 for t in thresholds))
            self.assertTrue(all(t["text"] for t in card["flash"]))

    def test_upgrades_keep_their_own_flash_thresholds(self):
        flash = {card["id"]: card for card in catalog.flash_cards()}
        # 五彩石升级后仍是 2/4/6 三档
        self.assertEqual([t["threshold"] for t in flash["prism_stone"]["upgrade_flash"]], [2, 4, 6])
        # 铁片 [闪击]1 → 升级 [闪击]3
        self.assertEqual([t["threshold"] for t in flash["iron_shard"]["flash"]], [1])
        self.assertEqual([t["threshold"] for t in flash["iron_shard"]["upgrade_flash"]], [3])

    def test_tsv_export_matches_the_module(self):
        lines = io.open(TSV, encoding="utf-8").read().splitlines()
        self.assertEqual(len(lines), 97)
        header = lines[0].split("\t")
        self.assertEqual(len(header), 13)
        self.assertEqual(header[0], "id")
        ids = {line.split("\t")[0] for line in lines[1:]}
        self.assertEqual(ids, set(catalog.CARDS_BY_ID))
        for line in lines[1:]:
            self.assertEqual(len(line.split("\t")), 13)

    def test_helpers(self):
        self.assertIsNone(catalog.card_by_id("nope"))
        self.assertEqual(catalog.card_by_id("basic")["name_cn"], "基本")
        self.assertTrue(re.search(r"[A-Za-z]", catalog.CARDS_BY_ID["basic"]["name_en"]))


if __name__ == "__main__":
    unittest.main()
