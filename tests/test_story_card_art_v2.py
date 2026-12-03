"""新卡表（v2）复用旧卡美术的守门测试。"""

import pathlib
import unittest

from gtn.content.story import card_catalog_v2, card_runtime_v2

ROOT = pathlib.Path(__file__).resolve().parents[1]
ART_DIR = ROOT / "static" / "assets" / "story-card-art"

EXPECTED = {
    "enchanted_amulet": "enchanted-amulet.svg",
    "shell": "shell.svg",
    "magic_shell": "magic-shell.svg",
    "magic_acid": "magic-acid.svg",
    "moon_rock": "moon-rock.svg",
    "soul_splitter": "soul-splitter.svg",
    "magic_feather": "magic-feather.svg",
    "magic_assembler": "magic-assembler.svg",
    "rmb": "rmb.svg",
}


class CardArtReuseTests(unittest.TestCase):
    def test_only_the_reused_cards_carry_art(self):
        cards = card_runtime_v2.build_cards()
        with_art = {card_id for card_id, card in cards.items() if card.get("image_url")}
        self.assertEqual(with_art, set(EXPECTED))

    def test_reused_urls_point_at_real_files(self):
        cards = card_runtime_v2.build_cards()
        for card_id, filename in EXPECTED.items():
            url = cards[card_id]["image_url"]
            self.assertEqual(url, f"/static/assets/story-card-art/{filename}")
            # URL 指向的文件必须真实存在，避免收益图变成 404。
            self.assertTrue((ART_DIR / filename).is_file(), url)

    def test_catalog_ids_stay_complete(self):
        cards = card_runtime_v2.build_cards()
        self.assertEqual(set(cards), {entry["id"] for entry in card_catalog_v2.CARDS})
        self.assertEqual(len(cards), 96)


if __name__ == "__main__":
    unittest.main()
