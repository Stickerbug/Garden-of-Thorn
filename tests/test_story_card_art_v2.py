"""新卡表（v2）卡面复用的守门测试。"""

import pathlib
import unittest

from gtn.content.story import card_catalog_v2, card_runtime_v2

ROOT = pathlib.Path(__file__).resolve().parents[1]
ART_DIR = ROOT / "static" / "assets" / "story-card-art-v2"

# 全部 96 张新卡都有卡面；若将来有卡暂时缺图，把 id 加到这里并说明原因。
MISSING_ART = set()


class CardArtReuseTests(unittest.TestCase):
    def test_every_card_maps_to_an_existing_file(self):
        cards = card_runtime_v2.build_cards()
        with_art = {card_id for card_id, card in cards.items() if card.get("image_url")}
        self.assertEqual(with_art, set(cards) - MISSING_ART)
        for card_id in with_art:
            url = cards[card_id]["image_url"]
            self.assertEqual(url, f"/static/assets/story-card-art-v2/{card_id}.svg")
            self.assertTrue((ART_DIR / f"{card_id}.svg").is_file(), url)

    def test_art_directory_has_no_orphans(self):
        cards = card_runtime_v2.build_cards()
        on_disk = {path.stem for path in ART_DIR.glob("*.svg")}
        self.assertEqual(on_disk, set(cards) - MISSING_ART)

    def test_catalog_ids_stay_complete(self):
        cards = card_runtime_v2.build_cards()
        self.assertEqual(set(cards), {entry["id"] for entry in card_catalog_v2.CARDS})
        self.assertEqual(len(cards), 96)


if __name__ == "__main__":
    unittest.main()
