import pathlib
import re
import shutil
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
STORY_JS = ROOT / "static" / "js" / "story.js"
STORY_CSS = ROOT / "static" / "css" / "story.css"
STORY_TEMPLATE = ROOT / "templates" / "story.html"


class StoryMobileCombatFitTest(unittest.TestCase):
    def test_first_combat_render_measures_after_showing_the_board(self):
        source = STORY_JS.read_text(encoding="utf-8")
        self.assertIn("showView('story-combat');\n        fitVisibleStoryCombat({ selectionOnly });", source)

    def test_crowded_combat_keeps_cards_and_enemies_reachable(self):
        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError as exc:
            if exc.name != "playwright":
                raise
            self.skipTest("Playwright is needed for browser geometry")

        source = STORY_JS.read_text(encoding="utf-8")
        fitting = source[source.index("    function syncStoryEnemyGroupLayout()"):
                         source.index("    function ensureStorySummonedActor(")]
        fitting += source[source.index("    function fitVisibleStoryCombat("):
                          source.index("    function scheduleStoryViewportLayout()")]
        template = STORY_TEMPLATE.read_text(encoding="utf-8")
        board = re.search(r'<section id="story-combat".*?</section>', template, re.S)[0]
        stylesheet = STORY_CSS.read_text(encoding="utf-8")
        with sync_playwright() as playwright:
            chromium = shutil.which("chromium")
            if not chromium and not pathlib.Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is needed for browser geometry")
            with playwright.chromium.launch(executable_path=chromium) as browser:
                for width, height, scale in (
                    (844, 390, 0.7), (390, 844, 0.7), (568, 320, 0.7),
                    (844, 390, 1), (568, 320, 1), (320, 568, 1),
                ):
                    with self.subTest(width=width, height=height, scale=scale):
                        html = (
                            '<!doctype html><html lang="zh-CN" data-ui-style="classic">'
                            f'<meta name="viewport" content="width=device-width, initial-scale={scale}, viewport-fit=cover">'
                            f'<style>{stylesheet}</style>'
                            f'<div class="story-app"><main class="story-main">{board}</main></div>'
                        )
                        page = browser.new_page(
                            viewport={"width": width, "height": height},
                            is_mobile=True, has_touch=True, reduced_motion="reduce",
                        )
                        try:
                            page.route("**/*", lambda route: route.fulfill(
                                body=html, content_type="text/html"
                            ) if route.request.is_navigation_request() else route.abort())
                            page.goto("http://story-layout.invalid/")
                            page.add_script_tag(content="const $ = id => document.getElementById(id);\n" + fitting)
                            geometry = page.evaluate(CROWDED_FIT)
                        finally:
                            page.close()
                        self.assertLessEqual(geometry["nineCardStep"], geometry["eightCardStep"] + 1)
                        self.assertGreaterEqual(geometry["enemyToHandGap"], 7)
                        self.assertEqual(geometry["reachableEnemyCount"], 6)
                        self.assertTrue(geometry["lastCardInView"])
                        self.assertEqual(geometry["reachableCardCount"], 10)


CROWDED_FIT = """() => {
    const hand = $('story-hand');
    const enemies = $('story-enemy-group');
    $('story-combat').classList.remove('hidden');
    function addCard() {
        const card = document.createElement('div');
        card.className = 'story-hand-card';
        card.innerHTML = '<button class="story-card card thorn card-has-english card-no-art">'
            + '<div class="card-costs"><span class="cost-e">1</span><span class="card-name">基本</span><span class="cost-m">0</span></div>'
            + '<div class="card-english-name">Basic</div>'
            + '<div class="card-type-label-wrap"><span class="card-type-label">Thorn</span></div>'
            + '<div class="card-effect">对目标造成六点伤害，然后获得额外护盾</div></button>';
        hand.append(card);
    }
    for (let i = 0; i < 8; i++) addCard();
    for (let i = 0; i < 6; i++) {
        const actor = document.createElement('article');
        actor.className = 'story-actor story-actor-enemy classic-fighter';
        actor.innerHTML = '<div class="story-actor-name classic-fighter-name">测试怪物</div>'
            + '<div class="story-portrait story-enemy-placeholder">?</div>'
            + '<div class="story-health-wrap"><div class="story-health-track"></div>64/64</div>'
            + '<div class="story-intent"><span class="story-intent-entry is-attack">攻击×4</span></div>';
        enemies.append(actor);
    }
    function fitFan() {
        const center = (hand.children.length - 1) / 2;
        [...hand.children].forEach((card, index) => {
            const distance = index - center;
            const rotation = Math.max(-13, Math.min(13, distance * 4.2));
            card.style.setProperty('--fan-rot', rotation + 'deg');
            card.style.setProperty('--fan-rot-inverse', -rotation + 'deg');
            card.style.setProperty('--fan-y', -Math.max(0, 18 - Math.abs(distance) * 4) + 'px');
            card.style.setProperty('--fan-z', String(100 + Math.round(20 - Math.abs(distance))));
        });
        fitVisibleStoryCombat();
    }
    const step = () => hand.children[1].offsetLeft - hand.firstElementChild.offsetLeft;
    fitFan();
    const eightCardStep = step();
    addCard();
    fitFan();
    const nineCardStep = step();
    addCard();
    hand.lastElementChild.classList.add('is-selected');
    fitFan();

    const handBox = hand.getBoundingClientRect();
    const lastCardBox = hand.lastElementChild.firstElementChild.getBoundingClientRect();
    const handClips = hand.classList.contains('is-scrollable');
    const visibleLeft = handClips ? handBox.left : 0;
    const visibleRight = handClips ? handBox.right : innerWidth;
    const reachableEnemyCount = [...enemies.children].filter((actor) => {
        enemies.scrollTop = actor.offsetTop;
        const portrait = actor.querySelector('.story-portrait').getBoundingClientRect();
        return document.elementFromPoint(portrait.x + portrait.width / 2, portrait.y + portrait.height / 2)
            ?.closest('.story-actor-enemy') === actor;
    }).length;
    const reachableCardCount = [...hand.children].filter((card) => {
        hand.scrollLeft = Math.max(0, card.offsetLeft - hand.clientWidth / 2);
        const bounds = card.firstElementChild.getBoundingClientRect();
        for (let y = Math.max(4, bounds.top + 4); y < Math.min(bounds.bottom, innerHeight) - 4; y += 5) {
            for (let x = Math.max(bounds.left + 3, handBox.left + 2, 3);
                x < Math.min(bounds.right, handBox.right, innerWidth) - 3; x += 3) {
                if (document.elementFromPoint(x, y)?.closest('.story-hand-card') === card) return true;
            }
        }
        return false;
    }).length;
    return {
        reachableCardCount,
        eightCardStep,
        nineCardStep,
        enemyToHandGap: handBox.top - enemies.getBoundingClientRect().bottom,
        reachableEnemyCount,
        lastCardInView: lastCardBox.width > 0
            && lastCardBox.left >= visibleLeft - 1 && lastCardBox.right <= visibleRight + 1,
    };
}"""


if __name__ == "__main__":
    unittest.main()
