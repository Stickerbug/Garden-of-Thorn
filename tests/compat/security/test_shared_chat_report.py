"""Offline frontend contract for the shared chat report dialog (V9)."""

import unittest
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape


ROOT = Path(__file__).resolve().parents[3]
STATIC = ROOT / "static"
ORIGIN = "http://127.0.0.1:18189"
SHORT_MESSAGE = "收获记录：2 < 3 & 4 > 1；“晴天”，O'Neill。"
LONG_MESSAGE = SHORT_MESSAGE + "每周花圃回顾。" * 8
REASON = "聊天室记录，“请复核” & 备注。"
ERROR = "暂未受理；请重试。"
MESSAGE_ID = 701
SENDER_ID = 307
SENDER_NAME = "示例园丁"
CATEGORIES = [
    ["abusive_language", "辱骂 / 攻击性语言"],
    ["sexual_content", "色情内容"],
    ["spam", "刷屏 / 广告"],
    ["privacy_leak", "泄露隐私"],
    ["harassment", "骚扰"],
    ["other", "其他"],
]

# Replace only the transport. The real templates and page/component scripts
# register handlers and render the fixture message through their normal paths.
SOCKET_FIXTURE = """
(() => {
  const listeners = new Map();
  const socket = {
    connected: true,
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, []);
      listeners.get(name).push(fn);
      return socket;
    },
    emit() { return socket; },
  };
  window.io = () => socket;
  window.v9SocketFixture = {
    ready: () => listeners.has('lobby_chat_history'),
    receive: (name, data) => (listeners.get(name) || []).forEach(fn => fn(data)),
  };
})();
"""


class SharedChatReportContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError as exc:
            if exc.name != "playwright":
                raise
            raise unittest.SkipTest("Run with the prepared Python that has Playwright") from exc

        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)
        cls.templates = Environment(
            loader=FileSystemLoader(ROOT / "templates"),
            autoescape=select_autoescape(),
            undefined=StrictUndefined,
        )
        print(f"Chromium {cls.browser.version}", flush=True)

    def open_page(self, url_path, template_name, touch):
        html = self.templates.get_template(template_name).render(
            account={"id": 42, "username": "测试访客", "display_name": "测试访客"},
            story_dev_tools=False,
            static_version="v9-fixture",
            csp_nonce="v9-fixture",
            back_href="/",
            username="",
            user_id=None,
            chat_role="player",
            minigame_window_days=14,
            champion_prizes={1: 3, 2: 2, 3: 1},
            champion_min_accounts=0,
            rarity_table=[],
        )
        context = self.browser.new_context(
            viewport={"width": 390, "height": 844} if touch else {"width": 1200, "height": 850},
            has_touch=touch,
            is_mobile=touch,
            service_workers="block",
        )
        self.addCleanup(context.close)
        reports = []

        def intercept(route):
            request = route.request
            parsed = urlsplit(request.url)
            if f"{parsed.scheme}://{parsed.netloc}" != ORIGIN:
                route.abort("blockedbyclient")
            elif parsed.path == url_path:
                route.fulfill(content_type="text/html; charset=utf-8", body=html)
            elif parsed.path == "/static/vendor/socket.io.min.js":
                route.fulfill(content_type="text/javascript", body=SOCKET_FIXTURE)
            elif parsed.path == "/api/report":
                reports.append((request.method, request.headers.get("content-type"), request.post_data_json))
                if len(reports) == 1:
                    route.fulfill(status=400, json={"success": False, "error": ERROR})
                else:
                    route.fulfill(json={"success": True})
            elif parsed.path == "/api/story/content":
                route.fulfill(json={"content": {}, "content_version": "fixture"})
            elif parsed.path == "/api/story/run":
                route.fulfill(json={"run": None})
            elif parsed.path == "/api/version":
                route.fulfill(json={"version": "v9-fixture"})
            elif parsed.path.startswith("/static/"):
                asset = (ROOT / parsed.path.lstrip("/")).resolve()
                if asset.is_relative_to(STATIC) and asset.is_file():
                    route.fulfill(path=asset)
                else:
                    route.fulfill(status=404)
            elif parsed.path == "/api/minigame/2048/state":
                route.fulfill(status=401, json={})  # Exercise the actual guest startup path.
            else:
                route.fulfill(status=404, json={})

        # Every request is fulfilled locally or blocked; no server, login or database.
        context.route("**/*", intercept)
        context.route_web_socket("**/*", lambda socket: socket.close())
        page = context.new_page()
        page.set_default_timeout(8000)
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.goto(f"{ORIGIN}{url_path}")
        from playwright.sync_api import TimeoutError as BrowserTimeout

        try:
            page.wait_for_function("window.v9SocketFixture?.ready()")
        except BrowserTimeout as exc:
            raise AssertionError(f"{url_path}: chat did not subscribe; page errors: {page_errors}") from exc
        return page, reports, page_errors

    def check_report(self, url_path, template_name, prefix, interaction, message):
        from playwright.sync_api import expect

        page, reports, page_errors = self.open_page(url_path, template_name, interaction == "tap")
        page.evaluate(
            "data => window.v9SocketFixture.receive('lobby_chat_history', data)",
            {"items": [{"type": "chat", "message_id": MESSAGE_ID, "text": message,
                        "sender_user_id": SENDER_ID, "nickname": SENDER_NAME}]},
        )
        page.locator(f"#{prefix}-chat-toggle").click()
        report = page.locator(f"#{prefix}-chat-log").get_by_role("button", name="举报", exact=True)
        expect(report).to_have_attribute("title", "举报")
        if prefix == "story":
            expect(report).to_have_attribute("aria-label", "举报")
        else:
            expect(report).to_have_attribute("data-chat-report", str(MESSAGE_ID))

        overlay = page.locator(".gtn-chat-report-overlay")
        dialog = overlay.get_by_role("dialog", name="举报聊天消息")
        category = dialog.get_by_role("combobox", name="类型", exact=True)
        reason = dialog.get_by_role("textbox", name="补充说明", exact=True)
        cancel = dialog.get_by_role("button", name="取消", exact=True)
        submit = dialog.get_by_role("button", name="提交举报", exact=True)
        error = dialog.locator(".gtn-chat-report-error")

        def open_report():
            if interaction == "keyboard":
                report.focus()
                page.keyboard.press("Enter")
                expect(report).to_be_focused()  # No programmatic focus transfer on open.
            elif interaction == "tap":
                report.tap()
            else:
                report.click()
            expect(dialog).to_be_visible()

        open_report()
        expect(overlay).to_have_css("position", "fixed")
        expect(dialog).to_have_class("gtn-chat-report-modal")
        expect(dialog).to_have_attribute("aria-modal", "true")
        expect(dialog.get_by_role("heading", name="举报聊天消息")).to_have_count(1)
        self.assertEqual(dialog.evaluate("""node => Array.from(node.children, child =>
            [child.localName, child.className])"""), [
            ["h3", ""],
            ["p", "gtn-chat-report-target"],
            ["label", "gtn-chat-report-field"],
            ["label", "gtn-chat-report-field"],
            ["p", "gtn-chat-report-error"],
            ["div", "gtn-chat-report-actions"],
        ])
        target = dialog.locator(".gtn-chat-report-target")
        self.assertEqual(target.evaluate("""node => Array.from(node.childNodes, child =>
            [child.nodeType, child.nodeType === Node.TEXT_NODE ? child.data : child.localName])"""),
                         [[3, "对象："], [1, "strong"]])
        # This suite uses BMP-only ordinary text so Python slicing matches the JS code-unit count.
        self.assertEqual(target.locator("strong").evaluate("""node => Array.from(node.childNodes,
            child => [child.nodeType, child.textContent])"""), [[3, message[:60]]])
        expect(category).to_have_class("gtn-chat-report-category")
        expect(category).to_have_value("abusive_language")
        self.assertEqual(category.locator("option").evaluate_all("options => options.map(o => [o.value, o.text])"), CATEGORIES)
        expect(reason).to_have_class("gtn-chat-report-reason")
        expect(reason).to_have_attribute("maxlength", "300")
        expect(reason).to_have_attribute("placeholder", "可以补充说明情况（选填）")
        expect(error).to_be_hidden()

        if interaction == "keyboard":
            category.focus()
            page.keyboard.press("Tab")
            expect(reason).to_be_focused()
            cancel.focus()
            page.keyboard.press("Enter")
        else:
            cancel.click()
        expect(overlay).to_have_count(0)
        open_report()
        overlay.click(position={"x": 8, "y": 8})
        expect(overlay).to_have_count(0)
        self.assertEqual(reports, [])

        open_report()
        category.select_option("other")
        reason.fill(REASON)
        submit.click()
        expect(error).to_be_visible()
        expect(error).to_have_text(ERROR)
        expect(submit).to_be_enabled()
        submit.click()
        expect(overlay).to_have_count(0)
        self.assertEqual(reports, [("POST", "application/json", {
            "object_type": "chat_message",
            "object_id": str(MESSAGE_ID),
            "category": "other",
            "reason_text": REASON,
            "target_user_id": SENDER_ID,
            "target_username": SENDER_NAME,
        })] * 2)
        self.assertEqual(page_errors, [])

    def test_story_keyboard(self):
        self.check_report("/story", "story.html", "story", "keyboard", LONG_MESSAGE)

    def test_2048_mouse(self):
        self.check_report("/minigame/2048", "minigame_2048.html", "mg", "mouse", SHORT_MESSAGE)

    def test_suika_tap(self):
        self.check_report("/minigame/suika", "minigame_suika.html", "sk", "tap", LONG_MESSAGE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
