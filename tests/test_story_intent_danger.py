"""危险度：表格标注 → 引擎意图（一律行动级）→ 前端（意图末尾图标 + 特性图标背景）。"""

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

    def test_every_danger_is_rendered_as_an_action(self):
        for enemy_id, index, level in (
            ('spider_yoba', 2, 'heavy'),
            ('termite_overmind', 0, 'light'),
            ('ant_queen', 3, 'heavy'),
            ('termite_soldier', 3, 'light'),
        ):
            intent = _intent(enemy_id, index)
            self.assertEqual(intent['danger'], level, enemy_id)
            self.assertTrue(all(not entry.get('danger') for entry in intent['entries']), enemy_id)

    def test_plain_moves_carry_no_danger(self):
        intent = _intent('centipede', 0)
        self.assertEqual(intent['danger'], '')

    def test_trait_danger_is_published_for_the_codex(self):
        from gtn.content.story.story_content import story_content_payload

        payload = story_content_payload(asset_version='test-1')
        traits = payload.get('enemy_danger_traits') or {}
        self.assertEqual(traits.get('hive', {}).get('frenzied'), 'heavy')
        self.assertEqual(traits.get('hive', {}).get('nourish'), 'light')
        self.assertEqual(traits.get('mechanical_flower', {}).get('mechanical_track'), 'heavy')
        self.assertEqual(traits.get('centipede', {}).get('adjacent'), 'light')
        self.assertEqual(payload.get('enemy_traits_v2', {}).get('hive'), ['angry_swarm', 'nourish'])

    def test_icons_exist_on_disk(self):
        for level in ('light', 'heavy'):
            path = DANGER_DIR / ('danger-%s.svg' % level)
            self.assertTrue(path.exists(), path)
            text = io.open(path, encoding='utf-8').read()
            self.assertIn('<svg', text)
            self.assertGreater(len(text), 200)

    def test_frontend_renders_action_and_trait_placements(self):
        js = io.open(STORY_JS, encoding='utf-8').read()
        needles = [
            'const STORY_DANGER_ICONS = {',
            'function storyDangerIconUrl(level) {',
            'function storyTraitDangerLevel(enemyId, traitId) {',
            'function createStoryIntentHead(entries, options = {}) {',
            'story-intent-head-danger is-${actionDanger}',
            'createStoryIntentHead(structuredEntries, { danger: enemy.intent?.danger })',
            'button.classList.add(\'has-danger\', `is-danger-${traitDanger}`);',
            'storyContent?.enemy_danger_traits',
        ]
        missing = [needle for needle in needles if needle not in js]
        self.assertEqual(missing, [])
        css = io.open(STORY_CSS, encoding='utf-8').read()
        css_needles = [
            '.story-intent-head-danger img {',
            '.story-codex-trait.has-danger.is-danger-light img {',
            '.story-codex-trait.has-danger.is-danger-heavy img {',
            '.story-effect.story-trait.has-danger img {',
            'align-self: center;',
        ]
        missing = [needle for needle in css_needles if needle not in css]
        self.assertEqual(missing, [])

    def test_new_traits_are_published_as_effects_with_icons(self):
        from gtn.content.story.story_content import STORY_TRAITS, story_content_payload

        expected = [
            'enrage', 'loyalty', 'for_the_queen', 'angry_swarm',
            'sacrifice_strike', 'sacrifice_guard', 'deflagrate',
            'stress_response', 'light',
        ]
        for trait_id in expected:
            self.assertIn(trait_id, STORY_TRAITS, trait_id)
            url = STORY_TRAITS[trait_id].get('image_url') or ''
            self.assertTrue(url.startswith('/static/assets/story-trait-icons/'), url)
            path = ROOT / url.lstrip('/').replace('/', '\\')
            self.assertTrue(path.exists(), path)
            self.assertGreater(path.stat().st_size, 200, path)
        payload = story_content_payload(asset_version='test-1')
        for trait_id in expected:
            self.assertIn(trait_id, payload.get('traits') or {}, trait_id)

    def test_battle_effect_chips_carry_the_trait_danger(self):
        js = io.open(STORY_JS, encoding='utf-8').read()
        needles = [
            'const danger = storyTraitDangerLevel(actor?.def_id, key);',
            "chip.classList.add('has-danger', `is-danger-${danger}`);",
            'const traitsV2 = storyContent?.enemy_traits_v2?.[enemy.def_id] || [];',
            '...(definition.traits || []), ...traitsV2',
            "button.className = 'story-codex-trait story-effect story-trait';",
        ]
        missing = [needle for needle in needles if needle not in js]
        self.assertEqual(missing, [])
        css = io.open(STORY_CSS, encoding='utf-8').read()
        css_needles = [
            '.story-codex-enemy-traits .story-effect.story-trait {',
            '.story-codex-enemy-traits .story-effect.story-trait img {',
        ]
        missing = [needle for needle in css_needles if needle not in css]
        self.assertEqual(missing, [])


if __name__ == '__main__':
    unittest.main()
