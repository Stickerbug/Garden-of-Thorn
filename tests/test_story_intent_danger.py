"""危险度：表格标注 → 引擎意图 → 前端渲染。"""

import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gtn.content.story import enemy_danger, enemy_registry  # noqa: E402
from gtn.rules import story_engine  # noqa: E402
from gtn.rules.story_mode import build_initial_story_state  # noqa: E402

DANGER_DIR = ROOT / 'static' / 'assets' / 'story-intent'
STORY_JS = ROOT / 'static' / 'js' / 'story.js'
STORY_CSS = ROOT / 'static' / 'css' / 'story.css'


def _intent(enemy_id, move_index):
    token = enemy_registry.activate(2)
    try:
        state = build_initial_story_state('danger', 'common_flower', card_rules_version=2)
        state['combat'] = {
            'enemies': [{
                'id': 'e1',
                'def_id': enemy_id,
                'health': 100,
                'max_health': 100,
                'shield': 0,
                'power': 0,
                'temporary_power': 0,
                'frenzy': 0,
                'move_index': move_index,
                'forced_move_index': move_index,
            }],
        }
        return story_engine._enemy_intent(state, state['combat']['enemies'][0])
    finally:
        enemy_registry.deactivate(token)


class DangerousIntentTests(unittest.TestCase):
    def test_danger_table_covers_the_sheet_marks(self):
        self.assertEqual(len(enemy_danger.DANGER), 24)
        self.assertEqual(enemy_danger.move_danger('spider_yoba', 2)['scope'], 'action')
        self.assertEqual(enemy_danger.move_danger('spider_yoba', 2)['level'], 'heavy')
        self.assertEqual(enemy_danger.move_danger('termite_overmind', 0)['scope'], 'effect')
        self.assertEqual(enemy_danger.move_danger('termite_overmind', 0)['statuses'], ['blockade'])

    def test_action_danger_sits_on_the_whole_intent(self):
        intent = _intent('spider_yoba', 2)
        self.assertEqual(intent['danger'], 'heavy')
        self.assertTrue(all(not entry.get('danger') for entry in intent['entries']))

    def test_effect_danger_marks_only_that_status(self):
        intent = _intent('termite_overmind', 0)
        self.assertEqual(intent['danger'], '')
        marked = [entry for entry in intent['entries'] if entry.get('danger')]
        self.assertEqual([entry.get('status') for entry in marked], ['blockade'])
        self.assertEqual(marked[0]['danger'], 'light')

    def test_effect_danger_falls_back_to_the_action_when_no_entry_matches(self):
        intent = _intent('ant_queen', 3)
        self.assertEqual(intent['danger'], 'heavy')

    def test_plain_moves_carry_no_danger(self):
        intent = _intent('centipede', 0)
        self.assertEqual(intent['danger'], '')
        self.assertTrue(all(not entry.get('danger') for entry in intent['entries']))

    def test_icons_exist_on_disk(self):
        for level in ('light', 'heavy'):
            path = DANGER_DIR / ('danger-%s.svg' % level)
            self.assertTrue(path.exists(), path)
            text = io.open(path, encoding='utf-8').read()
            self.assertIn('<svg', text)
            self.assertGreater(len(text), 200)

    def test_frontend_renders_both_placements(self):
        js = io.open(STORY_JS, encoding='utf-8').read()
        needles = [
            'const STORY_DANGER_ICONS = {',
            'function storyDangerIconUrl(level) {',
            'function createStoryIntentHead(entries, options = {}) {',
            'item.classList.add(\'has-danger\', `is-danger-${danger}`);',
            'story-intent-head-danger is-${actionDanger}',
            'createStoryIntentHead(structuredEntries, { danger: enemy.intent?.danger })',
        ]
        missing = [needle for needle in needles if needle not in js]
        self.assertEqual(missing, [])
        css = io.open(STORY_CSS, encoding='utf-8').read()
        css_needles = [
            '.story-intent-head-item.has-danger::after {',
            '.story-intent-head-item.has-danger.is-danger-light::after {',
            '.story-intent-head-item.has-danger.is-danger-heavy::after {',
            '.story-intent-head-danger img {',
        ]
        missing = [needle for needle in css_needles if needle not in css]
        self.assertEqual(missing, [])


if __name__ == '__main__':
    unittest.main()
