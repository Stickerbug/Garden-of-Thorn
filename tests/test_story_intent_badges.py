"""怪物出招提示（头顶徽标）与药丸不免疫护盾的回归。"""

import io
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gtn.rules import story_engine  # noqa: E402
from gtn.rules.story_mode import build_initial_story_state  # noqa: E402

STORY_JS = ROOT / 'static' / 'js' / 'story.js'
STORY_CSS = ROOT / 'static' / 'css' / 'story.css'
ICON_DIR = ROOT / 'static' / 'assets' / 'story-intent'

INTENT_ICONS = {
    'card': '塞牌',
    'debuff': '上debuff',
    'buff': '获得强化',
    'shield': '获得护盾',
    'stun': '眩晕',
    'charge': '蓄力',
    'special': '特殊行动',
    'attack-light': '轻微攻击',
    'attack-normal': '普通攻击',
    'attack-heavy': '沉重攻击',
}


def _combat_state(seed='intent-badges'):
    state = build_initial_story_state(seed, 'common_flower', card_rules_version=2)
    state['stage'] = 1
    state['biome'] = 'garden'
    state['difficulty'] = 'normal'
    story_engine._start_combat(
        state,
        {'type': 'combat'},
        seed,
        [],
        encounter_override=[{'def_id': 'soldier_ant'}],
    )
    return state


class IntentIconAssetsTests(unittest.TestCase):
    def test_every_intent_category_has_an_icon_file(self):
        missing = [
            name for name in INTENT_ICONS
            if not (ICON_DIR / f'{name}.svg').is_file()
            or (ICON_DIR / f'{name}.svg').stat().st_size < 200
        ]
        self.assertEqual(missing, [])
        self.assertEqual(
            sorted(path.stem for path in ICON_DIR.glob('*.svg') if not path.stem.startswith('danger-')),
            sorted(INTENT_ICONS),
        )

    def test_story_js_maps_categories_to_the_icon_pack(self):
        source = io.open(STORY_JS, encoding='utf-8').read()
        missing = [
            needle for needle in (
                'const STORY_INTENT_ICONS = Object.freeze({',
                "'/static/assets/story-intent/card.svg'",
                "'/static/assets/story-intent/attack-light.svg'",
                "'/static/assets/story-intent/attack-normal.svg'",
                "'/static/assets/story-intent/attack-heavy.svg'",
                'function storyIntentCategory(entry) {',
                'function storyIntentEntryLabel(entry) {',
                'function createStoryIntentHead(entries, options = {}) {',
                'list.forEach((entry) => {',
                "item.dataset.intentCategory = category;",
                'const intentHead = createStoryIntentHead(structuredEntries, { danger: enemy.intent?.danger });',
            )
            if needle not in source
        ]
        self.assertEqual(missing, [])

    def test_attack_severity_thresholds_match_the_spec(self):
        source = io.open(STORY_JS, encoding='utf-8').read()
        match = re.search(
            r'function storyIntentCategory\(entry\) \{(?P<body>.*?)\n    \}',
            source,
            re.S,
        )
        self.assertIsNotNone(match)
        body = match.group('body')
        self.assertIn("if (total <= 10) return 'attack-light';", body)
        self.assertIn("if (total <= 30) return 'attack-normal';", body)
        self.assertIn("return 'attack-heavy';", body)
        for kind in ('defend', "'card'", "'status'", "'stun'"):
            self.assertIn(kind, body)

    def test_stylesheet_styles_the_head_badge(self):
        style = io.open(STORY_CSS, encoding='utf-8').read()
        missing = [
            needle for needle in (
                '.story-intent-head {',
                '.story-intent-head-item {',
                '.story-intent-head-item img {',
                '.story-intent-head-item.is-attack-heavy',
                '.story-intent-entry[data-intent-category="debuff"]',
                '.story-intent-entry[data-intent-category="shield"]',
            )
            if needle not in style
        ]
        self.assertEqual(missing, [])


class PillShieldTests(unittest.TestCase):
    def test_pill_still_blocks_statuses_but_not_shield(self):
        state = _combat_state('pill-status')
        state['player']['relics'] = list(state['player'].get('relics') or []) + ['pill']
        combat = state['combat']
        events = []

        story_engine._apply_status(state, combat, 'weak', 2, events, source='card')
        self.assertEqual(int(combat.get('weak') or 0), 0)
        self.assertTrue(any(
            event.get('type') == 'status_blocked'
            and event.get('status') == 'weak'
            for event in events
        ))

        events.clear()
        story_engine._apply_status(state, combat, 'shield', 5, events, source='card')
        self.assertEqual(int(combat.get('shield') or 0), 5)
        self.assertFalse(any(
            event.get('type') == 'status_blocked' and event.get('status') == 'shield'
            for event in events
        ))

    def test_pill_still_blocks_negative_statuses_on_the_player(self):
        state = _combat_state('pill-poison')
        state['player']['relics'] = list(state['player'].get('relics') or []) + ['pill']
        events = []
        story_engine._apply_status(
            state, state['combat'], 'poison', 3, events, source='enemy',
        )
        self.assertEqual(int(state['combat'].get('poison') or 0), 0)


if __name__ == '__main__':
    unittest.main()
