"""卡表版本切换：payload 同时下发两套表，前端按 run 的版本选用。"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gtn.content.story import card_registry  # noqa: E402
from gtn.content.story import story_content  # noqa: E402


class CardTablePayloadTests(unittest.TestCase):
    def test_payload_ships_both_card_tables(self):
        payload = story_content.story_content_payload()
        legacy = payload['cards']
        redesigned = payload['cards_v2']
        self.assertGreaterEqual(len(legacy), 200)
        self.assertEqual(redesigned['corruption']['type'], 'curse')
        self.assertNotIn('mage_basic', redesigned)
        self.assertIn('basic', redesigned)
        # 同名 id 在两套表里含义不同，必须保持各自独立的数值。
        self.assertNotEqual(legacy['basic'].get('description'), redesigned['basic'].get('description'))

    def test_redesigned_table_matches_the_registry(self):
        payload = story_content.story_content_payload()
        self.assertEqual(set(payload['cards_v2']), set(card_registry.redesigned_cards()))

    def test_client_switches_tables_by_run_version(self):
        source = (ROOT / 'static' / 'js' / 'story.js').read_text(encoding='utf-8')
        for needle in (
            'function rememberStoryCardTables(payload)',
            'function applyStoryCardTables(version)',
            "content[key + '_v2']",
            'applyStoryCardTables(run?.state?.card_rules_version);',
        ):
            self.assertIn(needle, source)


if __name__ == '__main__':
    unittest.main()
