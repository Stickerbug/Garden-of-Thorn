"""Isolated maintenance banner oracle comparison. No game service or real server fetches."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
ORACLE = REPO.with_name("GTN-audit-source")
sys.path.insert(0, str(HERE.with_name("ui")))
from fixture import PINNED, serving
from probe import EDGE, git, guard_proxy, restore_temp

ORIGIN = "http://gtn-banner-fixture.invalid"
SCRIPT = "/static/js/maintenance-banner.js"
STYLE = "/static/css/maintenance-banner.css"
TEMPLATES = ("templates/index.html", "templates/story.html")
NOW = 1700000000
LONG = "计划维护公告：请保存进度，服务将在倒计时结束后暂时关闭。" * 3


def banner_tags(repo, template):
    html = (repo / template).read_text(encoding="utf-8")
    tags = re.findall(r'<(?:link|script)\b[^>]*?/static/(?:css|js)/maintenance-banner\.[^>]*>', html)
    assert len(tags) == 2 and STYLE in tags[0] and SCRIPT in tags[1], (template, tags)
    return tags


def fixture_html(defer):
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<link rel="icon" href="data:,"><link rel="stylesheet" href="{STYLE}?v=fixture">
<style>
body {{ margin: 0; background: #e2dbd0; font: 16px sans-serif }}
.home-footer, #gtn-tips, #phase-chat-panel {{ position: fixed; bottom: 8px; padding: 4px; background: #fee9b3 }}
.home-footer {{ left: 42%; }} #gtn-tips {{ left: 8px; }} #phase-chat-panel {{ right: 8px; }}
</style></head><body><p>合成维护公告测试</p><div class="home-footer">页脚</div><div id="gtn-tips">提示</div>
<div id="phase-chat-panel">面板</div><script>bannerFixture.mark()</script>
<script src="{SCRIPT}?v=fixture"{' defer' if defer else ''}></script><script>bannerFixture.mark()</script></body></html>'''


def drive(page, folder, defer):
    def call(expr, data=None):
        return page.evaluate(expr, data)

    def payload(sequence, message, expires_at):
        return {"active": True, "sequence": sequence, "message": message, "expires_at": expires_at}

    def snapshot(name, *, visible=False, text=None, clock=None, shot=False):
        state = call("() => bannerFixture.snapshot()")
        assert state["api"] == ["show", "hide", "poll"], (name, state)
        if visible:
            assert state["hidden"] is False and state["display"] == "flex", (name, state)
            assert state["aria"] == ["status", "assertive"], (name, state)
            assert state["root"] == "gtn-maintenance-active", (name, state)
            assert abs(state["box"]["bottom"] - state["viewport"][1]) < 0.01, (name, state)
            assert state["heightVar"] and len(set(state["lifts"])) == 1 and state["lifts"][0] != "none", (name, state)
        elif state["html"] is not None:
            assert state["hidden"] is True and state["display"] == "none", (name, state)
            assert state["sequence"] is None and state["expiry"] is None, (name, state)
            assert state["root"] == state["heightVar"] == "" and state["lifts"] == ["none"] * 3, (name, state)
        if text is not None:
            assert state["text"] == text, (name, state)
        if clock is not None:
            assert state["clock"] == "剩余 " + clock, (name, state)
        if shot:
            page.screenshot(path=folder / (name + ".png"), animations="allow")
        states[name] = state
        return state

    def advance(ms):
        call("ms => bannerFixture.advance(ms)", ms)

    def poll():
        call("() => GtnMaintenanceBanner.poll()")

    def reply(value=None, *, kind="ok", index=0):
        call("reply => bannerFixture.reply(reply)", {"kind": kind, "payload": value, "index": index})

    def show(value):
        call("value => GtnMaintenanceBanner.show(value)", value)

    states = {}
    page.goto(ORIGIN + "/", wait_until="load", timeout=10000)
    boot = snapshot("initial", shot=True)
    fetch = ["fetch", "/api/maintenance/notice", {"credentials": "same-origin", "cache": "no-store"},
             0, "interactive", not defer]
    assert boot["events"] == [["mark", "loading", False], ["mark", "loading", not defer],
                              fetch, ["set", 1, 15000, 0]], boot
    assert boot["pending"] == 1 and boot["html"] is None, boot
    reply(payload(1, LONG, NOW + 29.6))
    wide = snapshot("polled-wide", visible=True, text=LONG, clock="0:30", shot=True)
    assert wide["timers"] == [[1, 15000, 15000], [2, 1000, 1000]], wide
    assert wide["heightReads"] == 1, wide

    page.set_viewport_size({"width": 360, "height": 680})
    page.wait_for_function("h => document.documentElement.style.getPropertyValue('--gtn-maintenance-h') !== h",
                           arg=wide["heightVar"], timeout=4000)
    narrow = snapshot("resized-narrow", visible=True, text=LONG, clock="0:30", shot=True)
    assert narrow["box"]["height"] > wide["box"]["height"], narrow
    assert narrow["heightReads"] > wide["heightReads"], narrow
    advance(1000)
    tick = snapshot("first-tick", visible=True, text=LONG, clock="0:29")
    show(payload("1", "同一序列不替换文案", str(NOW + 50)))
    same = snapshot("same-sequence", visible=True, text=LONG, clock="0:49", shot=True)
    assert same["expiry"] == str(NOW + 50) and same["sequence"] == "1", same
    assert same["timers"] == tick["timers"] and same["events"] == tick["events"], same
    assert same["heightReads"] == tick["heightReads"], same
    advance(13999)
    before = snapshot("before-period", visible=True, text=LONG, clock="0:36")
    assert before["pending"] == 0, before
    advance(1)
    for kind in ("network", "http", "decode", "ok"):
        if kind != "network":
            poll()
        reply(kind=kind)
        retained = snapshot("failure-" + kind, visible=True, text=LONG, clock="0:35")
        assert retained["pending"] == 0 and retained["timers"][1][0] == 2, retained
    failures = retained["events"][len(same["events"]):]
    assert [e[0] for e in failures] == ["fetch", "fetch", "fetch", "json", "fetch", "json"], failures
    assert all(e[:4] == fetch[:3] + [15000] for e in failures if e[0] == "fetch"), failures

    poll()
    poll()
    reply(payload(3, "新的维护公告", NOW + 60), index=1)
    snapshot("resolved-newer", visible=True, text="新的维护公告", clock="0:45")
    reply(payload(2, "较早请求后返回", NOW + 17))
    older = snapshot("resolved-older", visible=True, text="较早请求后返回", clock="0:02", shot=True)
    assert older["sequence"] == "2" and older["timers"][1][0] == 4, older
    advance(2000)
    expired = snapshot("expired", shot=True)
    assert expired["timers"] == [[1, 15000, 30000]], expired

    show({"active": "yes", "message": 42, "expires_at": "not a number"})
    coercion = snapshot("coercion", visible=True, text="42")
    assert coercion["sequence"] == coercion["expiry"] == "0", coercion
    assert coercion["clock"] == "剩余 0:01", coercion  # Retained legacy text with missing/invalid expiry.
    show(payload(0, "ignored same-sequence text", NOW + 16))
    hidden = snapshot("same-sequence-already-expired")
    assert hidden["timers"] == [[1, 15000, 30000]], hidden
    show(payload(5, "expired on arrival", NOW + 16))
    hidden = snapshot("new-sequence-already-expired")
    assert hidden["timers"] == [[1, 15000, 30000], [6, 1000, 18000]], hidden
    call("() => GtnMaintenanceBanner.hide()")
    assert snapshot("explicit-hide")["timers"] == [[1, 15000, 30000]]

    show(payload(7, "原节点", NOW + 80))
    call("() => document.getElementById('gtn-maintenance-banner').remove()")
    show(payload(7, "重新连接的新节点", NOW + 80))
    snapshot("detached-node-replaced", visible=True, text="重新连接的新节点", clock="1:03", shot=True)
    poll()
    reply({"active": False})
    assert snapshot("inactive-poll", shot=True)["timers"] == [[1, 15000, 30000]]
    return states


def browser_side(browser, repo, folder, defer):
    folder.mkdir()
    routes = {ORIGIN + "/": ("text/html", fixture_html(defer)),
              ORIGIN + SCRIPT + "?v=fixture": ("application/javascript", (repo / SCRIPT[1:]).read_bytes()),
              ORIGIN + STYLE + "?v=fixture": ("text/css", (repo / STYLE[1:]).read_bytes())}
    requests, unexpected, errors = [], [], []
    with browser.new_context(viewport={"width": 1120, "height": 720}, service_workers="block",
                             locale="zh-CN", device_scale_factor=1) as context:
        def route_http(route):
            url = route.request.url
            if url not in routes or route.request.method != "GET":
                unexpected.append((route.request.method, url))
                route.abort()
                return
            requests.append(url[len(ORIGIN):])
            media, body = routes[url]
            route.fulfill(status=200, content_type=media + "; charset=utf-8", body=body)

        def route_ws(socket):
            unexpected.append(("WebSocket", socket.url))
            socket.close()

        context.route("**/*", route_http)
        context.route_web_socket("**/*", route_ws)
        context.add_init_script(path=HERE / "browser-fixture.js")
        page = context.new_page()
        page.set_default_timeout(10000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            states = drive(page, folder, defer)
        finally:
            assert not errors and not unexpected, (errors, unexpected)
        assert requests[0] == "/" and sorted(requests[1:]) == sorted([SCRIPT + "?v=fixture", STYLE + "?v=fixture"]), requests
        save(folder / "states.json", {"requests": requests, "states": states})
        return states


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--aa", action="store_true")
    parser.add_argument("--edge", type=Path, default=EDGE)
    args = parser.parse_args()
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.run), "Use a new short run name"
    assert ORACLE.resolve(strict=True) == ORACLE and git(ORACLE, "rev-parse", "HEAD") == PINNED
    assert not git(ORACLE, "status", "--porcelain", "--untracked-files=all", "--", SCRIPT[1:], STYLE[1:], *TEMPLATES)
    assert (ORACLE / STYLE[1:]).read_bytes() == (REPO / STYLE[1:]).read_bytes()
    for template, defer in zip(TEMPLATES, (False, True)):
        old = banner_tags(ORACLE, template)
        assert banner_tags(REPO, template) == old and (" defer>" in old[1]) == defer, (template, old)
    candidate = ORACLE if args.aa else REPO
    runs = HERE / ".runs"
    runs.mkdir(exist_ok=True)
    assert runs.resolve() == runs
    out = runs / args.run
    out.mkdir()
    report = {"oracle": PINNED, "candidate": git(candidate, "rev-parse", "HEAD"),
              "sha256": [sha256((repo / SCRIPT[1:]).read_bytes()).hexdigest() for repo in (ORACLE, candidate)]}
    with ExitStack() as stack:
        temp = stack.enter_context(TemporaryDirectory(dir=out))
        keys = ("TMP", "TEMP", "TMPDIR")
        stack.callback(restore_temp, {key: os.environ.get(key) for key in keys})
        os.environ.update(dict.fromkeys(keys, temp))
        proxy = stack.enter_context(serving())
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(executable_path=str(args.edge.resolve(strict=True)), headless=True, timeout=15000,
            proxy={"server": proxy.origin, "bypass": "<-loopback>"},
            args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--disable-quic",
                  "--disable-background-networking", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                  "--disable-gpu", "--force-color-profile=srgb", "--run-all-compositor-stages-before-draw"])
        stack.callback(browser.close)
        report["edge"] = browser.version
        try:
            guard_proxy(browser, proxy)
            for name, defer in (("index-blocking", False), ("story-defer", True)):
                case = out / name
                case.mkdir()
                order = [("oracle", ORACLE), ("candidate", candidate)]
                results = {side: browser_side(browser, repo, case / side, defer)
                           for side, repo in (reversed(order) if defer else order)}
                old, new = results["oracle"], results["candidate"]
                assert old.keys() == new.keys()
                changes = [step for step in old if old[step] != new[step]]
                shots = sorted(path.name for path in (case / "oracle").glob("*.png"))
                assert shots and shots == sorted(path.name for path in (case / "candidate").glob("*.png"))
                pixels = {}
                for shot in shots:
                    with Image.open(case / "oracle" / shot) as a, Image.open(case / "candidate" / shot) as b:
                        assert a.size == b.size
                        pixels[shot] = ImageChops.difference(a.convert("RGB"), b.convert("RGB")).getbbox() is None
                report[name] = {"states": len(old), "changedStates": changes, "pixelEqual": pixels}
                assert not changes and all(pixels.values()), (name, report[name])
                print(f"{name}: {len(old)} equal states, {len(shots)} exact RGB pairs")
        finally:
            report["denyProxy"] = proxy.journal()["denied"]
            save(out / "report.json", report)


if __name__ == "__main__":
    main()
