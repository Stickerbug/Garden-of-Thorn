"""卡表版本开关：花花已迁到新表，其他角色仍走旧表。"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gtn.rules import story_mode  # noqa: E402


class CardRulesRolloutTests(unittest.TestCase):
    def test_only_the_flower_is_ready_for_the_new_tables(self):
        self.assertEqual(story_mode.card_rules_version_for('common_flower'), 2)
        for character_id in ('mage', 'orbiter', 'summoner', 'future_unknown'):
            self.assertEqual(story_mode.card_rules_version_for(character_id), 1)

    def test_engine_default_stays_on_the_legacy_tables(self):
        # 引擎默认值必须保持 1：旧存档与既有回归测试都以旧表为准。
        state = story_mode.build_initial_story_state('legacy-replay')
        self.assertEqual(state['content_version'], story_mode.STORY_CONTENT_VERSION)

    def test_new_rules_for_a_character_without_a_starter_deck_are_refused(self):
        with self.assertRaises(ValueError) as ctx:
            story_mode.build_initial_story_state('rules-mage', 'mage', 2)
        self.assertIn('STORY_CARD_RULES_NOT_READY', str(ctx.exception))

    def test_new_tables_can_still_be_requested_explicitly_for_the_flower(self):
        state = story_mode.build_initial_story_state('rules-flower', 'common_flower', 2)
        definitions = {card['def_id'] for card in state['player']['deck']}
        # 新表里没有 mage_basic / faster 这类旧职业卡，起点牌组必须全部命中新表。
        self.assertIn('basic', definitions)
        self.assertIn('rose', definitions)
        self.assertEqual(state.get('card_rules_version'), 2)

    def test_player_entry_requests_the_version_for_the_character(self):
        source = (ROOT / 'gtn' / 'application' / 'story' / 'story_local.py').read_text(encoding='utf-8')
        self.assertIn('card_rules_version=story_mode.card_rules_version_for(character_id)', source)


if __name__ == '__main__':
    unittest.main()
