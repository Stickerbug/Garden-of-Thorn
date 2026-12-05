from pathlib import Path
import io
import re
import unittest

PATH = Path(__file__).resolve().parents[1] / 'static' / 'js' / 'story.js'


class StoryShopDewUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = io.open(PATH, encoding="utf-8").read()

    def test_helpers_exist(self):
        for needle in (
            "const STORY_DEW_PER_GOLD = 10;",
            "function storyHasTalent(player, talentId)",
            "function storyDewBalance(player)",
            "function storyGoldAffordable(player, price, options = {})",
            "player.relics.includes(talentId)",
            "'reality_control'",
        ):
            self.assertIn(needle, self.source)

    def test_shop_uses_dew_aware_affordability(self):
        self.assertIn("const allowDew = storyHasTalent(player, 'reality_control');", self.source)
        self.assertEqual(
            self.source.count("!storyGoldAffordable(player,"),
            5,
            "cards / talents / books / remove / upgrade 五处价格判定都要走荆露感知",
        )
        leftovers = re.findall(r"Number\(player\.gold \|\| 0\) < Number\((?:item|room)\.(?:price|remove_price|upgrade_price)", self.source)
        self.assertEqual(leftovers, [], "商店里不应再残留只看金币的禁用判定")

    def test_refresh_offers_dew_button(self):
        self.assertIn("room.refresh_price_dew", self.source)
        self.assertIn("'用荆露刷新' : 'Refresh with dew'", self.source)
        self.assertIn("const canPayDew = allowDew && dewPrice > 0 && storyDewBalance(player) >= dewPrice;", self.source)

    def test_shop_shows_the_exchange_hint(self):
        self.assertIn("story-shop-dew-hint", self.source)
        self.assertIn("荆露 = 1 金币抵扣", self.source)


if __name__ == "__main__":
    unittest.main()
