"""Strict full-viewport card capability differential on the sealed S0 fixture."""

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import ExitStack
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
UI = HERE.with_name("ui")
sys.path.insert(0, str(UI))
from probe import (API, BOOT, CANDIDATE, CARD_ID, EDGE, ORACLE, PINNED, PROFILES, READY,
                   changes, check, git, guard_proxy, journal_delta, pixel_diff, restore_temp,
                   serving, ui_manifest, verify_battle)
sys.path.pop(0)

LAYOUTS = (("wide", "classic"), ("narrow", "minimal"))
CAPABILITIES = {"native": (False, False), "no-cqi": (True, False),
                "bad-flex": (False, True), "no-cqi-bad-flex": (True, True)}


def verify_oracle():
    if ORACLE.resolve() != ORACLE or git(ORACLE, "rev-parse", "HEAD") != PINNED:
        raise RuntimeError(f"Expected physical, adjacent frozen checkout at {PINNED}")
    if git(ORACLE, "status", "--porcelain=v1", "--untracked-files=all"):
        raise RuntimeError("Frozen oracle checkout is not clean")


def out_dir(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", name):
        raise ValueError("--run must be a short fresh name containing only letters, digits, hyphen, underscore")
    root = HERE / ".runs"
    root.mkdir(exist_ok=True)
    if root.resolve() != root:
        raise ValueError("Refusing linked .runs directory")
    out = root / name
    out.mkdir()
    return out


def center_delta(host, label):
    return label[0] + label[2] / 2 - host[0] - host[2] / 2


def verify_signal(evidence, cqi_missing, flex_broken, failures):
    queries = [{"args": ["container-type", "inline-size"], "native": True, "observed": True},
               {"args": ["width", "1cqi"], "native": True, "observed": not cqi_missing}]
    check(evidence.get("queries") == queries, "The two real container queries did not isolate cqi", failures)
    check(evidence.get("restored") is True, "Pre-render native hooks were not restored", failures)
    flex = evidence.get("flex", [])
    if len(flex) != 1:
        failures.append(f"Expected one real hidden flex-label measure, found {len(flex)}")
        return
    host, native, observed = (flex[0][key] for key in ("host", "native", "observed"))
    check(host[2] >= 99 and native[2] > 0 and abs(center_delta(host, native)) <= 1,
          f"Native flex sample did not pass the real detector: {flex}", failures)
    check(observed == [native[0] + (8 if flex_broken else 0), *native[1:]] and
          (abs(center_delta(host, observed)) > 1) is flex_broken,
          f"Did not independently exercise the requested flex condition: {flex}", failures)


def positive_px(value):
    if not value.endswith("px"):
        return False
    try:
        return 0 < float(value[:-2]) < float("inf")
    except ValueError:
        return False


def fixture_face_matches(card):
    definition = API["/api/cards"][CARD_ID]
    # The S0 fixture has desc_cn but no effect_text(_i18n). The frozen
    # getCardEffectText falls back to name_en, not to desc_cn.
    return (card["title"]["text"], card["elixir"]["text"], card["magic"]["text"], card["effect"]["text"]) == (
        definition["name_cn"], "1", "0", definition["name_en"])


def verify_scene(scene, profile, style, cqi_missing, flex_broken, failures):
    legacy = cqi_missing or flex_broken
    expected = {"containerUnits": not cqi_missing, "flexCenter": not flex_broken, "active": legacy,
                "refresh": "function", "schedule": "function", "sizeClass": legacy,
                "flexClass": flex_broken, "nativeCqiAfterRestore": True}
    check(scene["capabilities"] == expected,
          f"Unexpected real detector/roots: {scene['capabilities']!r}, expected {expected!r}", failures)
    w, h, dpr, touch, _ = PROFILES[profile]
    layout = scene["layout"]
    check(layout["ui"] == style and layout["lang"] == "zh" and layout["screen"] == [w, h, dpr] and
          layout["coarse"] is touch and (not touch or layout["touch"] > 0), f"Wrong layout: {layout!r}", failures)
    verify_battle(scene["battle"], profile, style, True, failures)
    cards = scene["cards"]
    check([x["id"] for x in cards] == [str(i) for i in range(1, 11)], "Missing ordered, rendered card faces", failures)
    check(any(x["inViewport"] for x in cards), "The hand has no card intersecting the visual viewport", failures)
    for card in cards:
        p = f"{style} card {card['id']}"
        parts = ("header", "title", "elixir", "magic", "type", "effect")
        body = card["body"]
        check(min(body["box"][2:]) >= 20 and body["visibility"] == "visible" and float(body["opacity"]) > 0,
              f"{p} is not laid out and visible", failures)
        if not all(card[k] and min(card[k]["box"][2:]) > 0 for k in parts):
            failures.append(f"{p} misses a header, title, cost, type or effect box")
            continue
        check(fixture_face_matches(card), f"{p} does not show the original synthetic face", failures)
        check(all(positive_px(v) if legacy else v == "" for v in card["inline"].values()),
              f"{p} did not apply the requested real px metric branch: {card['inline']}", failures)
        check(card["header"]["display"] == ("block" if flex_broken else "flex") and
              all((card[k]["position"] == "absolute") is flex_broken for k in ("title", "elixir", "magic")),
              f"{p} did not paint the requested header layout", failures)


def capture(browser, site, directory, arm, profile, style, cqi_missing, flex_broken, scripts):
    width, height, dpr, touch, cores = PROFILES[profile]
    s0, stimulus, observer = scripts
    before = site.journal()
    blocked = Counter()
    websocket, errors, failures = [], [], []
    data = {"failures": failures, "pageErrors": errors, "blockedWebSockets": websocket}
    origin = urlsplit(site.origin).netloc
    stage = "browser context"
    with browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=dpr,
                             is_mobile=touch, has_touch=touch, locale="zh-CN", timezone_id="Asia/Shanghai",
                             color_scheme="light", reduced_motion="no-preference", service_workers="block") as ctx:
        def http(route):
            request = route.request
            target = urlsplit(request.url)
            if (target.scheme, target.netloc) == ("http", origin) and request.method in ("GET", "HEAD"):
                route.continue_()
            else:
                blocked[f"{request.method} {target.scheme}://{target.netloc}{target.path}"] += 1
                route.abort("blockedbyclient")

        def socket(ws):
            websocket.append(ws.url)
            ws.close(code=1008, reason="Card capability fixture blocks WebSocket")

        def console(message):
            if message.type == "error" and "ERR_BLOCKED_BY_CLIENT" not in message.text:
                errors.append(f"console: {message.text} ({message.location.get('url', '')})")

        ctx.set_default_timeout(12000)
        ctx.route("**/*", http)
        ctx.route_web_socket("**/*", socket)
        sign = {"cqiMissing": cqi_missing, "flexBroken": flex_broken}
        ctx.add_init_script(f"({BOOT})({json.dumps(dict(style=style, cores=cores))});\n"
                            f"{stimulus.strip()}({json.dumps(sign)});")
        page = ctx.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", console)
        try:
            stage = "boot and restore capability inputs"
            response = page.goto(site.origin + "/", wait_until="domcontentloaded")
            if not response or response.status != 200:
                raise RuntimeError(f"Homepage HTTP status {response.status if response else None}")
            page.wait_for_function("() => Boolean(window.GTNCardCompatibility)")
            data["stimulus"] = page.evaluate("() => window.GTNCapabilityProbeRestore()")
            verify_signal(data["stimulus"], cqi_missing, flex_broken, failures)
            page.wait_for_function(READY)
            page.locator("#boot-loader").wait_for(state="hidden")
            page.wait_for_function("id => getCardDef(id) && document.documentElement.classList.contains('fonts-loaded-main')",
                                   arg=CARD_ID)
            page.evaluate(s0)
            page.evaluate(observer)
            page.mouse.move(0, 0)
            stage = "visible opponent-turn hand"
            page.evaluate("card => { S0UIProbe.enter(card); S0UIProbe.turn(card, 1); }", CARD_ID)
            page.evaluate("GTNCardCapabilitiesProbe.settle()")
            data["scene"] = page.evaluate("layout => GTNCardCapabilitiesProbe.capture(layout)", style)
            verify_scene(data["scene"], profile, style, cqi_missing, flex_broken, failures)
            page.screenshot(path=directory / f"{arm}.png", animations="disabled", caret="hide", scale="device")
        except Exception as exc:
            failures.append(f"{stage}: {type(exc).__name__}: {exc}")
    after = site.journal()
    data["network"] = {"requests": journal_delta(before["requests"], after["requests"]),
                       "unexpected": journal_delta(before["unexpected"], after["unexpected"]),
                       "denied": journal_delta(before["denied"], after["denied"]), "blocked": dict(blocked)}
    required = (*API, "/", "/static/js/card_compat.js", "/static/css/card_compat.css", "/static/js/game.js")
    missing = [p for p in required if not data["network"]["requests"].get(f"GET {p}")]
    for label, issue in (("fixture misses", data["network"]["unexpected"]), ("denied asset origin", data["network"]["denied"]),
                         ("blocked HTTP", blocked), ("blocked WebSocket", websocket), ("page errors", errors),
                         ("missing real fixture paths", missing)):
        if issue:
            failures.append(f"{label}: {issue!r}")
    return data


def compare(directory, a, b, left, right):
    keys = ("stimulus", "scene")
    diff = changes({k: left.get(k) for k in keys}, {k: right.get(k) for k in keys})
    pixels = pixel_diff(directory / f"{a}.png", directory / f"{b}.png", directory / f"{a}-{b}-diff.png")
    return {"pass": not (left["failures"] or right["failures"] or diff) and pixels["equal"],
            "differences": diff, "pixels": pixels}


def run(edge, out):
    cases = {f"{profile}-{style}-{name}": {"request": {"profile": profile, "style": style,
                                                       "cqiMissing": cqi, "flexBroken": flex},
                                            "arms": {}, "gates": {}}
             for profile, style in LAYOUTS for name, (cqi, flex) in CAPABILITIES.items()}
    report = {"oracle": PINNED, "cases": cases, "pass": False, "candidateCaptured": False}
    try:
        verify_oracle()
        report["candidateHead"] = git(CANDIDATE, "rev-parse", "HEAD")
        report["candidateUiStatus"] = git(CANDIDATE, "status", "--porcelain=v1", "--untracked-files=all", "--", "templates", "static")
        report["runtime"] = {"platform": platform.platform(), "python": platform.python_version(),
                             "playwright": version("playwright"), "edgeExecutable": str(edge.resolve(strict=True))}
        scripts = tuple(p.read_text(encoding="utf-8") for p in
                        (UI / "probe-browser.js", HERE / "capability-init.js", HERE / "probe-browser.js"))
        with ExitStack() as stack:
            temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="edge-", dir=out))
            keys = ("TEMP", "TMP", "TMPDIR")
            stack.callback(restore_temp, {key: os.environ.get(key) for key in keys})
            os.environ.update(dict.fromkeys(keys, temp))
            proxy = stack.enter_context(serving())
            old, candidate = (stack.enter_context(serving(repo, ui_manifest(repo))) for repo in (ORACLE, CANDIDATE))
            pw = stack.enter_context(sync_playwright())
            browser = pw.chromium.launch(executable_path=report["runtime"]["edgeExecutable"], headless=True, timeout=15000,
                proxy={"server": proxy.origin, "bypass": "<-loopback>," + ",".join(urlsplit(s.origin).netloc for s in (old, candidate))},
                args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--disable-quic",
                      "--disable-background-networking", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                      "--disable-gpu", "--force-color-profile=srgb", "--run-all-compositor-stages-before-draw"])
            stack.callback(browser.close)
            report["runtime"]["edgeVersion"] = browser.version
            try:
                guard_proxy(browser, proxy)
                for label, left, right, site in (("A/A", "A1", "A2", old), ("A/B", "A1", "B", candidate)):
                    if label == "A/B":
                        if not all(case["gates"]["A/A"]["pass"] for case in cases.values()):
                            break
                        report["candidateCaptured"] = True
                    for name, case in cases.items():
                        path = out / name
                        request = case["request"]
                        params = (request["profile"], request["style"], request["cqiMissing"], request["flexBroken"], scripts)
                        if left not in case["arms"]:
                            path.mkdir()
                            case["arms"][left] = capture(browser, site, path, left, *params)
                        case["arms"][right] = capture(browser, site, path, right, *params)
                        gate = compare(path, left, right, case["arms"][left], case["arms"][right])
                        print(f"{label} {name}: {'PASS' if gate['pass'] else 'FAIL'}, "
                              f"RGB changes={gate['pixels'].get('changedPixels', 'n/a')}", flush=True)
                        case["gates"][label] = gate
                report["pass"] = report["candidateCaptured"] and all(case["gates"]["A/B"]["pass"] for case in cases.values())
            finally:
                report["proxyDenied"] = proxy.journal()["denied"]
        verify_oracle()
    except Exception as exc:
        report.update({"fatal": f"{type(exc).__name__}: {exc}", "pass": False})
    finally:
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if "fatal" in report:
        print(report["fatal"], file=sys.stderr)
    print(f"{'PASS' if report['pass'] else 'FAIL'}: {out / 'report.json'}", flush=True)
    return report["pass"]


def offline_checks():
    verify_oracle()
    driver = Path(find_spec("playwright").submodule_search_locations[0]) / "driver"
    node = driver / ("node.exe" if os.name == "nt" else "node")
    subprocess.run([str(node), "--check", str(HERE / "probe-browser.js")], check=True, timeout=15)
    subprocess.run([str(node), "--test", str(HERE / "test-capability-init.cjs")], check=True, timeout=15)
    subprocess.run([sys.executable, "-B", str(HERE / "test_probe.py")], check=True, timeout=15)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", type=Path, default=EDGE)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="offline syntax and unit checks, no browser")
    action.add_argument("--run", help="fresh run name under .runs (exclusive Edge window required)")
    args = parser.parse_args()
    return 0 if (offline_checks() if args.check else run(args.edge, out_dir(args.run))) else 1


if __name__ == "__main__":
    sys.exit(main())
