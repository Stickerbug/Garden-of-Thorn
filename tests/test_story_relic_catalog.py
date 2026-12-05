import re
import unittest
from pathlib import Path

from gtn.content.story import relic_catalog as catalog


ROOT = Path(__file__).resolve().parents[1]


class StoryRelicCatalogTests(unittest.TestCase):
    def test_catalog_holds_every_talent_from_the_sheet(self):
        self.assertEqual(len(catalog.RELICS), 72)
        self.assertEqual(len(catalog.RELICS_BY_ID), 72)
        self.assertEqual(dict(catalog.pool_counts()), {
            "initial": 3,
            "special": 4,
            "common": 31,
            "boss": 25,
            "easy": 6,
            "limited": 3,
        })

    def test_ids_are_unique_snake_case(self):
        ids = [relic["id"] for relic in catalog.RELICS]
        self.assertEqual(len(ids), len(set(ids)))
        for relic_id in ids:
            self.assertRegex(relic_id, r"^[a-z][a-z0-9_]*$", relic_id)

    def test_every_talent_carries_name_and_effect(self):
        for relic in catalog.RELICS:
            self.assertTrue(relic["name"].strip(), relic["id"])
            self.assertTrue(relic["effect"].strip(), relic["id"])
            self.assertEqual(relic["effect"], relic["effect"].strip())
            self.assertIn(relic["pool"], catalog.ALL_POOLS)

    def test_icon_markers_survive_the_import(self):
        energetic = catalog.relic_by_id("energetic")
        self.assertIn("[[icon:H]]", energetic["effect"])
        self.assertIn("4", energetic["effect"])

    def test_initial_pool_is_the_three_starting_talents(self):
        self.assertEqual(
            [relic["name"] for relic in catalog.relics_for_pool("initial")],
            ["精力充沛", "魔力源泉", "环绕轨道"],
        )

    def test_limited_pool_keeps_its_three_conditions(self):
        self.assertEqual(
            [relic["name"] for relic in catalog.limited_relics()],
            ["安慰", "地雷", "奇迹之春"],
        )

    def test_shop_exclusion_and_stack_limit_only_touch_the_flagged_rows(self):
        excluded = [relic["name"] for relic in catalog.RELICS if relic["shop_excluded"]]
        self.assertEqual(excluded, ["富裕"])
        stacked = [relic["name"] for relic in catalog.RELICS if relic["stack_limit"]]
        self.assertEqual(stacked, ["传染"])
        self.assertEqual(catalog.relic_by_id("contagion")["stack_limit"], 1)

    def test_shop_pool_skips_excluded_and_non_purchasable_rows(self):
        shop_names = {relic["name"] for relic in catalog.shop_relics()}
        self.assertNotIn("富裕", shop_names)
        self.assertNotIn("懦夫才防", shop_names)  # BOSS
        self.assertNotIn("奇迹", shop_names)      # EZ Mode
        self.assertNotIn("安慰", shop_names)      # limited
        self.assertIn("讨价还价", shop_names)

    def test_design_sheet_is_checked_in(self):
        tsv = (ROOT / "docs" / "故事天赋-设计表.tsv").read_text(encoding="utf-8")
        lines = [line for line in tsv.splitlines() if line.strip()]
        self.assertEqual(lines[0].split("\t")[:4], ["id", "名称", "效果", "池子"])
        self.assertEqual(len(lines) - 1, 72)
        for line in lines[1:]:
            self.assertEqual(len(line.split("\t")), 8)


if __name__ == "__main__":
    unittest.main()
