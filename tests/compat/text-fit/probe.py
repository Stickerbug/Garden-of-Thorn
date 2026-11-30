"""Test-only text-fit parity against the pinned, sealed UI fixture. No performance sampling."""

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
sys.path.insert(0, str(HERE.with_name("ui")))
from probe import (BOOT, CARD_ID, EDGE, ORACLE, PINNED, PROFILES, READY,
                   changes, git, guard_proxy, journal_delta, pixel_diff, restore_temp, serving, ui_manifest)

# Same feature-query override as the render-hand probe; real card_compat still makes the decision.
LEGACY = """(() => {
  const supports = CSS.supports.bind(CSS);
  CSS.supports = (...args) => args.length === 2 && args[0] === 'width' && args[1] === '1cqi'
    ? false : supports(...args);
})();"""
MATRIX = {"wide-classic": ("wide", "classic", False), "wide-minimal": ("wide", "minimal", False),
          "narrow-minimal": ("narrow", "minimal", False), "wide-legacy": ("wide", "classic", True)}
STAGES = ("draw", "prediction", "fallback-font", "loaded-font", "viewport", "preset")


def variant():
    if ORACLE.resolve() != ORACLE or git(ORACLE, "rev-parse", "HEAD") != PINNED:
        raise RuntimeError(f"Expected a physical adjacent oracle at {PINNED}")
    if git(ORACLE, "status", "--porcelain=v1", "--untracked-files=all", "--", "templates", "static"):
        raise RuntimeError("Oracle templates/static are not clean")
    driver = Path(find_spec("playwright").submodule_search_locations[0]) / "driver"
    node = driver / ("node.exe" if os.name == "nt" else "node")
    subprocess.run([str(node), "--check", str(HERE / "probe-browser.js")], check=True, timeout=20)
    return subprocess.run([str(node), "--expose-internals", str(HERE / "ast-variant.cjs"),
                           str(ORACLE / "static/js/game.js"), "--emit"], check=True,
                          stdout=subprocess.PIPE, timeout=20).stdout


def capture(browser, site, directory, arm, case, source, adapter):
    profile, style, legacy = case
    width, height, dpr, touch, cores = PROFILES[profile]
    data = {"scenes": {}, "errors": [], "failures": []}
    blocked = Counter()
    websocket = []
    changed_scripts = []
    origin = urlsplit(site.origin).netloc
    before = site.journal()
    stage = "context"
    with browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=dpr,
                             is_mobile=touch, has_touch=touch, locale="zh-CN", timezone_id="Asia/Shanghai",
                             color_scheme="light", reduced_motion="no-preference", service_workers="block") as ctx:
        def intercept(route):
            req = route.request
            target = urlsplit(req.url)
            if target.scheme != "http" or target.netloc != origin or req.method not in ("GET", "HEAD"):
                blocked[f"{req.method} {target.scheme}://{target.netloc}{target.path}"] += 1
                route.abort("blockedbyclient")
            elif arm == "B" and req.method == "GET" and target.path == "/static/js/game.js":
                changed_scripts.append(target.path)
                route.fulfill(status=200, body=source, content_type="application/javascript; charset=utf-8",
                              headers={"Cache-Control": "no-store"})
            else:
                route.continue_()

        def intercept_ws(ws):
            websocket.append(ws.url)
            ws.close(code=1008, reason="Local text-fit fixture blocks WebSocket")

        def console(msg):
            if msg.type == "error" and "ERR_BLOCKED_BY_CLIENT" not in msg.text:
                data["errors"].append(f"console: {msg.text} ({msg.location.get('url', '')})")

        ctx.set_default_timeout(12000)
        ctx.route("**/*", intercept)
        ctx.route_web_socket("**/*", intercept_ws)
        ctx.add_init_script(f"({BOOT})({json.dumps(dict(style=style, cores=cores))});" + (LEGACY if legacy else ""))
        page = ctx.new_page()
        page.on("pageerror", lambda e: data["errors"].append(str(e)))
        page.on("console", console)
        try:
            stage = "guest boot"
            res = page.goto(site.origin + "/", wait_until="domcontentloaded")
            if not res or res.status != 200:
                raise RuntimeError(f"Guest HTTP status {res.status if res else None}")
            page.wait_for_function(READY)
            page.locator("#boot-loader").wait_for(state="hidden")
            page.wait_for_function("id => getCardDef(id) && window.GTNCardCompatibility && "
                                   "document.documentElement.classList.contains('fonts-loaded-main')", arg=CARD_ID)
            page.evaluate(adapter)
            page.evaluate("GtnTextFitProbe.settle()")

            for stage in STAGES:
                if stage == "viewport":
                    page.set_viewport_size({"width": width - (230 if profile == "wide" else 30), "height": height})
                    # The frozen resize hook debounces for 80 ms; this one frame is post-debounce.
                    page.wait_for_timeout(140)
                frame = page.evaluate("""([stage, style, id, allow]) => {
                    const p = GtnTextFitProbe;
                    if (stage === 'draw') p.draw(id, allow);
                    else if (stage === 'prediction') p.predict();
                    else if (stage === 'preset') p.preset(style);
                    else if (stage.endsWith('-font')) p.font(stage === 'loaded-font');
                    return p.checkpoint(style);
                }""", [stage, style, CARD_ID, profile == "wide" and style == "classic" and not legacy])
                page.evaluate("GtnTextFitProbe.settle()")
                steady = page.evaluate("s => GtnTextFitProbe.snapshot(s)", style)
                data["scenes"][stage] = {"frame": frame, "steady": steady}
                page.screenshot(path=directory / f"{arm}-{stage}.png", caret="initial", scale="device")
            data["dispatch"] = page.evaluate("GtnTextFitProbe.metrics")
        except Exception as exc:
            data["failures"].append(f"{stage}: {type(exc).__name__}: {exc}")

    after = site.journal()
    data["network"] = {"blocked": dict(blocked), "websocket": websocket, "replacement": len(changed_scripts),
                       "denied": journal_delta(before["denied"], after["denied"]),
                       "unexpected": journal_delta(before["unexpected"], after["unexpected"]),
                       "local": journal_delta(before["requests"], after["requests"])}
    for key in ("blocked", "websocket", "denied", "unexpected"):
        if data["network"][key]:
            data["failures"].append(f"Network {key}: {data['network'][key]}")
    if len(changed_scripts) != (arm == "B"):
        data["failures"].append(f"Expected one route replacement only for B; got {changed_scripts}")
    if not all(f"GET {p}" in data["network"]["local"] for p in ("/", "/api/cards")):
        data["failures"].append("Missing fixture home/card reads")
    if data["errors"]:
        data["failures"].append("Guest page errors")
    if all(stage in data["scenes"] for stage in STAGES):
        successes = {stage: snapshots["steady"] for stage, snapshots in data["scenes"].items()}
        draw = successes["draw"]["cards"]
        pred = successes["prediction"]["cards"]
        if any(len(s["cards"]) != 12 or s["legacy"] != legacy or
               any(min(c["card"]["rect"][2:]) < 20 for c in s["cards"]) for s in successes.values()):
            data["failures"].append("Expected 12 laid-out real cards and the requested size branch in every stage")
        if not any(c["scale"] not in (None, "1", "preset") for c in draw):
            data["failures"].append("The original fit predicate never reached iterative writes")
        if any(c["prediction"] for c in draw) or sum(c["prediction"] for c in pred) != 8:
            data["failures"].append("The real prediction refresh did not populate eight of twelve cards")
        if (successes["fallback-font"]["rootFont"] or not successes["loaded-font"]["rootFont"] or
                [c["effect"]["font"][0] for c in successes["fallback-font"]["cards"]] ==
                [c["effect"]["font"][0] for c in successes["loaded-font"]["cards"]]):
            data["failures"].append("Font family did not change on the real effect elements")
        if (successes["draw"]["viewport"][0] == successes["viewport"]["viewport"][0] or
                [c["card"]["rect"][2] for c in draw] ==
                [c["card"]["rect"][2] for c in successes["viewport"]["cards"]]):
            data["failures"].append("Viewport resize did not change the card geometry")
        if len(successes["preset"]["cards"]) == 12 and successes["preset"]["cards"][5]["scale"] != "preset":
            data["failures"].append("Original preset branch did not run")
        if arm == "B":
            dispatch = data["dispatch"]
            should_batch = profile == "wide" and style == "classic" and not legacy
            if should_batch and (dispatch["largest"] < 10 or not dispatch["writeRounds"] or not dispatch["original"]):
                data["failures"].append(f"Both batched writes and original fallback were not exercised: {dispatch}")
            if not should_batch and (dispatch["batched"] or not dispatch["original"]):
                data["failures"].append(f"Noneligible branch did not stay original: {dispatch}")
    return data


def compare(directory, a, b, left, right):
    result = {"differences": changes(left["scenes"], right["scenes"], limit=24), "pixels": {}}
    for stage in STAGES:
        result["pixels"][stage] = pixel_diff(directory / f"{a}-{stage}.png", directory / f"{b}-{stage}.png",
                                                directory / f"{a}-{b}-{stage}-diff.png")
    result["pass"] = not (left["failures"] or right["failures"] or result["differences"]) and all(
        row["equal"] for row in result["pixels"].values())
    return result


def run(args, source):
    out = HERE / ".runs"
    # Keep each driver profile and artifact inside the owned scope. Never overwrite evidence.
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.run):
        raise ValueError("--run must be a new short alphanumeric name with optional hyphen or underscore")
    out.mkdir(exist_ok=True)
    if out.resolve() != out:
        raise ValueError("Refusing linked .runs directory")
    out /= args.run
    out.mkdir()
    cases = {name: {"arms": {}, "comparisons": {}} for name in args.only or MATRIX}
    adapter = (HERE / "probe-browser.js").read_text(encoding="utf-8")
    report = {"oracle": PINNED, "runtime": {"python": platform.python_version(), "playwright": version("playwright")},
              "cases": cases, "passes": False}
    try:
        with ExitStack() as stack:
            temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="edge-", dir=out))
            keys = ("TEMP", "TMP", "TMPDIR")
            stack.callback(restore_temp, {key: os.environ.get(key) for key in keys})
            os.environ.update(dict.fromkeys(keys, temp))
            proxy = stack.enter_context(serving())
            site = stack.enter_context(serving(ORACLE, ui_manifest(ORACLE)))
            pw = stack.enter_context(sync_playwright())
            browser = pw.chromium.launch(executable_path=str(args.edge.resolve(strict=True)), headless=True, timeout=15000,
                proxy={"server": proxy.origin, "bypass": "<-loopback>," + urlsplit(site.origin).netloc},
                args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--disable-quic",
                      "--disable-background-networking", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                      "--disable-gpu", "--force-color-profile=srgb"])
            stack.callback(browser.close)
            report["runtime"]["edge"] = browser.version
            guard_proxy(browser, proxy)
            report["canaries"] = proxy.journal()["denied"]
            for name, case in cases.items():
                directory = out / name
                directory.mkdir()
                for arm in ("A1", "A2"):
                    case["arms"][arm] = capture(browser, site, directory, arm, MATRIX[name], source, adapter)
                case["comparisons"]["A/A"] = compare(directory, "A1", "A2", case["arms"]["A1"], case["arms"]["A2"])
            if all(case["comparisons"]["A/A"]["pass"] for case in cases.values()):
                for name, case in cases.items():
                    directory = out / name
                    case["arms"]["B"] = capture(browser, site, directory, "B", MATRIX[name], source, adapter)
                    case["comparisons"]["A/B"] = compare(directory, "A1", "B", case["arms"]["A1"], case["arms"]["B"])
                report["passes"] = all(case["comparisons"]["A/B"]["pass"] for case in cases.values())
            report["proxyUnexpected"] = journal_delta(report["canaries"], proxy.journal()["denied"])
            report["passes"] = report["passes"] and not report["proxyUnexpected"]
    except Exception as exc:
        report["fatal"] = f"{type(exc).__name__}: {exc}"
        report["passes"] = False
    finally:
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"path": str(out / "report.json"), "passes": report["passes"], "fatal": report.get("fatal"),
                      "cases": {name: {"gates": {k: {"pass": v["pass"],
                                                     "firstDifferences": [d["path"] for d in v["differences"][:4]],
                                                     "changedPixels": {s: p.get("changedPixels", "missing")
                                                                       for s, p in v["pixels"].items() if not p["equal"]}}
                                                for k, v in case["comparisons"].items()},
                                      "failures": {k: v["failures"] for k, v in case["arms"].items()},
                                      "dispatch": case["arms"].get("B", {}).get("dispatch")}
                                for name, case in cases.items()}}, ensure_ascii=True, indent=2))
    return report["passes"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true", help="Validate the frozen AST and adapter without starting Edge")
    modes.add_argument("--run", help="Execute parity only, with a new artifact directory name")
    parser.add_argument("--edge", type=Path, default=EDGE)
    parser.add_argument("--only", action="append", choices=MATRIX)
    options = parser.parse_args()
    payload = variant()
    if options.check:
        print(f"Pinned {PINNED}; frozen AST and browser adapter validated without Edge ({len(payload)} in-memory bytes).")
    else:
        sys.exit(0 if run(options, payload) else 1)
