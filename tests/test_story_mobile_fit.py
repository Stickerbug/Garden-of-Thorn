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
        self.assertIn("showView('story-combat');\n        fitVisibleStoryCombat();", source)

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
        fitting += source[source.index("    function fitVisibleStoryCombat()"):
                          source.index("    function scheduleStoryViewportLayout()")]
        template = STORY_TEMPLATE.read_text(encoding="utf-8")
        board = re.search(r'<section id="story-combat".*?</section>', template, re.S)[0]
        html = (
            '<!doctype html><html lang="zh-CN" data-ui-style="classic">'
            '<meta name="viewport" content="width=device-width, initial-scale=0.7, viewport-fit=cover">'
            f'<style>{STORY_CSS.read_text(encoding="utf-8")}</style>'
            f'<div class="story-app"><main class="story-main">{board}</main></div>'
        )
        with sync_playwright() as playwright:
            chromium = shutil.which("chromium")
            if not chromium and not pathlib.Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is needed for browser geometry")
            with playwright.chromium.launch(executable_path=chromium) as browser:
                for width, height in ((844, 390), (390, 844), (568, 320)):
                    with self.subTest(width=width, height=height):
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


CROWDED_FIT = """() => {
    const hand = $('story-hand');
    const enemies = $('story-enemy-group');
    $('story-combat').classList.remove('hidden');
    function addCard() {
        const card = document.createElement('div');
        card.className = 'story-hand-card';
        card.innerHTML = '<button class="story-card card">测试牌</button>';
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
    const step = () => hand.children[1].offsetLeft - hand.firstElementChild.offsetLeft;
    fitVisibleStoryCombat();
    const eightCardStep = step();
    addCard();
    fitVisibleStoryCombat();
    const nineCardStep = step();
    addCard();
    hand.lastElementChild.classList.add('is-selected');
    fitVisibleStoryCombat();

    const handBox = hand.getBoundingClientRect();
    const lastCardBox = hand.lastElementChild.getBoundingClientRect();
    const reachableEnemyCount = [...enemies.children].filter((actor) => {
        actor.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        const portrait = actor.querySelector('.story-portrait').getBoundingClientRect();
        return document.elementFromPoint(portrait.x + portrait.width / 2, portrait.y + portrait.height / 2)
            ?.closest('.story-actor-enemy') === actor;
    }).length;
    return {
        eightCardStep,
        nineCardStep,
        enemyToHandGap: handBox.top - enemies.getBoundingClientRect().bottom,
        reachableEnemyCount,
        lastCardInView: lastCardBox.width > 0 && lastCardBox.right <= handBox.right + 1,
    };
}"""


if __name__ == "__main__":
    unittest.main()
