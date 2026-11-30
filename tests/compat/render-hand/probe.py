"""Compare actual opponent-hand rendering in the sealed local Edge/Jinja fixture."""

import argparse
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import ExitStack
from importlib.metadata import version
from pathlib import Path
from urllib.parse import quote, urlsplit

from PIL import Image
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
UI = HERE.with_name("ui")
sys.path.insert(0, str(UI))
# Reuse the closed UI fixture's serving, browser controls, profile and exact comparators.
from probe import (API, BOOT, CANDIDATE, CARD_ID, EDGE, ORACLE, PINNED, PROFILES, READY,
                   changes, git, guard_proxy, journal_delta, pixel_diff, restore_temp, serving, ui_manifest)

MATRIX = (("wide", "minimal", False), ("narrow", "minimal", False),
          ("wide", "classic", False), ("wide", "minimal", True))
LEGACY_INIT = r"""
(() => {
  const supports = CSS.supports.bind(CSS);
  // Force one feature query in the real card_compat detector, not its decision or render path.
  CSS.supports = (...args) => args.length === 2 && args[0] === 'width' && args[1] === '1cqi'
    ? false : supports(...args);
})();
"""
FLAG = "gtn_exp_stable_opp_hand"
DEFAULT_BACK = "/static/assets/card-skins/back/初始.svg"
PREVIEW = ".floating-card-preview"


def output_dir(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", name):
        raise ValueError("--run must be a new short name with letters, numbers, hyphen or underscore")
    folder = HERE / ".runs"
    folder.mkdir(exist_ok=True)
    if folder.resolve() != folder:
        raise ValueError("Refusing linked .runs directory")
    path = folder / name
    path.mkdir()
    return path


def back(skin):
    return f"/static/assets/card-skins/back/{quote(skin)}.svg?v=11"


def verify(data, style, profile, legacy):
    scenes = data["scenes"]
    failures = data["failures"]

    def check(ok, why):
        if not ok:
            failures.append(why)

    def cards(scene, surface="primary"):
        return scenes[scene]["hands"][surface]["cards"]

    def test_backs(scene, count, src, surface="primary"):
        values = cards(scene, surface)
        check(len(values) == count and all(c["kind"] == "back" and c["src"] == src
              and not c["text"] and c["id"] is None for c in values),
              f"{scene}/{surface}: expected {count} anonymous backs with {src!r}")

    initial = scenes["initial"]
    width, height, dpr, touch, _ = PROFILES[profile]
    env = initial["profile"]
    check((env["screen"], env["dpr"], env["coarse"], env["style"], env["motion"], env["legacyCompat"], env["legacyClass"])
          == ([width, height], dpr, touch, style, "low" if touch else "full", legacy, legacy),
          f"Unexpected browser/input/runtime style: {env}")
    active = "classic1" if style == "classic" else "primary"
    inactive = "legacy" if style == "classic" else "classic"
    check(not initial["surfaces"][inactive]["visible"], f"Inactive {inactive} battle shell is visible")
    if legacy:
        for name in ("initial", "health-only"):
            test_backs(name, 5, DEFAULT_BACK)
            check(any(c["layout"]["inViewport"] for c in cards(name)), f"{name}: no visible forced-legacy backs")
        return
    if not touch and style == "minimal":
        test_backs("hovered-redraw", 5, DEFAULT_BACK)
        hover = data["hoverBefore"]
        check(hover and hover["transform"] != "none" and hover["shadow"] != "none",
              "Hover redraw must start with a real transformed and shadowed default back")
    for name, n in (("initial", 5), ("health-only", 5), ("count-change", 7), ("skin-fallback", 7),
                    ("new-match", 5), ("plain-again", 5), ("seat-change-default", 5)):
        test_backs(name, n, DEFAULT_BACK)
        if style == "classic":
            test_backs(name, n, None, "classic1")
    for name in ("skin-lookup", "skin-repeat"):
        test_backs(name, 7, back("叶框"))
        if style == "classic":
            test_backs(name, 7, back("叶框"), "classic1")
    for name in ("seat-change", "owner-fallback"):
        test_backs(name, 5, back("标靶"))
    if style == "classic":
        test_backs("seat-change", 5, back("标靶"), "classic1")
        test_backs("owner-fallback", 5, None, "classic1")  # Classic only reads the explicit player_id.
    for name in ("two-seats", "two-seat-health"):
        test_backs(name, 5, back("叶框"))
        test_backs(name, 3, back("标靶"), "secondary")
        secondary = "secondary" if style == "minimal" else "classic2"
        if style == "classic":
            test_backs(name, 5, back("叶框"), "classic1")
            test_backs(name, 3, back("标靶"), "classic2")
        check(any(c["layout"]["inViewport"] for c in cards(name, secondary)),
              f"{name}: no second-seat cards in the active viewport")
    test_backs("spectate-two", 3, DEFAULT_BACK, "secondary")
    for name in ("initial", "count-change", "skin-lookup", "blind", "partial", "revealed", "spectate-one"):
        check(any(c["layout"]["inViewport"] for c in cards(name, active)),
              f"{name}: no cards in the active viewport")
    markers = cards("blind")
    check([(c["kind"], c["text"], c["ariaLabel"]) for c in markers] == [("unknown", "?", "?")],
          "Blind hand must expose only its accessible '?' marker")
    if style == "classic":
        check([(c["kind"], c["text"]) for c in cards("blind", "classic1")] == [("unknown", "?")],
              "Classic blind view must expose only its '?' marker")

    def composition(scene, surface, kinds, labels):
        values = cards(scene, surface)
        check([c["kind"] for c in values] == kinds and [c["label"] for c in values if c["label"]] == labels,
              f"{scene}/{surface}: card form, order or visible label changed")
        return values

    for name in ("partial", "spectate-two"):
        values = composition(name, "primary", ["chip"] * 2 + ["back"] * 3, ["明牌甲", "明牌乙"])
        check(not any(c["revealedFlag"] for c in values), f"{name}: partial chip must hide the revealed tag")
        if style == "classic":
            composition(name, "classic1", ["back"] * 3 + ["tile"] * 2, ["明牌甲", "明牌乙"])
    full = composition("revealed", "primary", ["chip"] * 2, ["明牌乙", "明牌甲"])
    check(all(c["revealedFlag"] for c in full), "Full reveal is in supplied order and keeps the revealed flags")
    spectator = composition("spectate-one", "primary", ["card"] * 2, ["明牌乙", "明牌甲"])
    check([c["id"] for c in spectator] == ["32", "11"], "1v1 spectator uses full cards in supplied order")
    if style == "classic":
        for name in ("revealed", "spectate-one"):
            composition(name, "classic1", ["tile"] * 2, ["明牌乙", "明牌甲"])
    preview = scenes["partial-preview"]["preview"]
    check(preview and preview["label"] == "明牌甲" and preview["revealedFlag"]
          and preview["layout"]["inViewport"], "The real partial-card preview must show its suppressed chip tag")
    check(data["revealPreviewCleanup"] == {"hadPreview": True, "hasPreview": False}
          and scenes["revealed"]["preview"] is None, "Reveal redraw did not dismiss the prior preview")
    cleanup = data["defaultPreviewCleanup"]
    check(cleanup == {"before": True, "after": False}, "Default-back draw did not dismiss an open preview")


def run_case(browser, site, directory, side, profile, style, legacy, experiment, samples, adapters):
    width, height, dpr, touch, cores = PROFILES[profile]
    stage = "create an isolated guest browser context"
    errors, sockets = [], []
    blocked = Counter()
    data = {"scenes": {}, "mutations": {}, "failures": [], "pageErrors": errors, "blockedWebSockets": sockets}
    before = site.journal()
    origin = urlsplit(site.origin).netloc
    with browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=dpr,
                             is_mobile=touch, has_touch=touch, locale="zh-CN", timezone_id="Asia/Shanghai",
                             color_scheme="light", reduced_motion="no-preference", service_workers="block") as ctx:
        ctx.set_default_timeout(12000)

        def intercept(route):
            req = route.request
            target = urlsplit(req.url)
            if target.scheme == "http" and target.netloc == origin and req.method in ("GET", "HEAD"):
                route.continue_()
            else:
                blocked[f"{req.method} {target.scheme}://{target.netloc}{target.path}"] += 1
                route.abort("blockedbyclient")

        def socket(ws):
            sockets.append(ws.url)
            ws.close(code=1008, reason="Opponent-hand fixture blocks WebSocket")

        def console(msg):
            if msg.type == "error" and "ERR_BLOCKED_BY_CLIENT" not in msg.text:
                url = msg.location.get("url", "").removeprefix(site.origin)
                detail = f"console: {msg.text} ({url})"
                if detail not in errors:
                    errors.append(detail)

        try:
            ctx.route("**/*", intercept)
            ctx.route_web_socket("**/*", socket)
            init = f"({BOOT})({json.dumps(dict(style=style, cores=cores))});"
            if legacy:
                init += LEGACY_INIT
            if experiment:
                init += f"localStorage.setItem({json.dumps(FLAG)}, '1');"
            ctx.add_init_script(init)
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", console)
            stage = "guest home boot"
            response = page.goto(site.origin + "/", wait_until="domcontentloaded")
            if not response or response.status != 200:
                raise RuntimeError(f"Guest homepage HTTP status: {response.status if response else None}")
            page.wait_for_function(READY)
            for adapter in adapters:
                page.evaluate(adapter)
            page.locator("#boot-loader").wait_for(state="hidden")
            page.evaluate("S0UIProbe.settle()")

            def capture(name, expect_preview=False):
                if not (touch and expect_preview):
                    page.evaluate("OppHandProbe.settle()")
                data["scenes"][name] = page.evaluate("OppHandProbe.snapshot()")
                if not legacy and not (touch and expect_preview):
                    # Touch's separate 600ms term-intro hold can obscure a floating-preview screenshot.
                    # Compare preview DOM/geometry in its interval; screenshot all stable touch scenes.
                    page.screenshot(path=directory / f"{side}-{name}.png", caret="initial", scale="device")

            touch_session = None
            names = ("initial", "health-only") if legacy else page.evaluate("OppHandProbe.steps")
            for name in names:
                stage = name
                draw = page.evaluate("([id, name]) => OppHandProbe.draw(id, name)", [CARD_ID, name])
                data["mutations"][name] = draw.pop("mutations")
                if name == "revealed":
                    data["revealPreviewCleanup"] = draw  # Synchronous, before a new hover can re-open it.
                    if touch_session:
                        touch_session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                        touch_session.detach()
                        touch_session = None
                    elif not touch:
                        page.mouse.move(0, 0)
                capture(name)
                if name == "health-only" and not legacy:
                    stage = "same-count default draw with existing preview"
                    cleanup = page.evaluate("OppHandProbe.sameDefaultDrawWithOpenPreview()")
                    data["mutations"]["preview-cleanup"] = cleanup.pop("mutations")
                    data["defaultPreviewCleanup"] = cleanup
                    capture("preview-cleanup")
                    if not touch and style == "minimal":
                        stage = "real hover on a default back followed by a health-only draw"
                        page.locator("#opp-hand > .card-facedown").first.hover()
                        page.evaluate("OppHandProbe.settle()")
                        draw = page.evaluate("id => OppHandProbe.draw(id, 'hovered-redraw')", CARD_ID)
                        data["hoverBefore"] = draw["hoverBefore"]
                        data["mutations"]["hovered-redraw"] = draw["mutations"]
                        page.mouse.move(0, 0)
                        capture("hovered-redraw")
                if name == "partial":
                    stage = "touch hold opening preview" if touch else "mouse hover opening preview"
                    selector = ("#classic-fighter-enemy .classic-card-tile:not(.classic-card-tile-back)"
                                if style == "classic" else "#opp-hand .opp-hand-chip")
                    anchor = page.locator(selector).first
                    if touch:
                        box = anchor.bounding_box()
                        if not box:
                            raise RuntimeError("No visible touch anchor for partial reveal")
                        touch_session = ctx.new_cdp_session(page)
                        point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
                        touch_session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
                    else:
                        anchor.hover()
                    page.wait_for_function("s => {const n = document.querySelector(s); return n && getComputedStyle(n).opacity === '1';}",
                                           arg=PREVIEW, timeout=2500)
                    capture("partial-preview", expect_preview=True)
            stage = "fixed branch assertions"
            verify(data, style, profile, legacy)
            stage = "sample health-only renders separately"
            if samples and not legacy:
                data["timings"] = page.evaluate("([id, n]) => OppHandProbe.measure(id, n)", [CARD_ID, samples])
        except (BrowserError, RuntimeError, KeyError, TypeError) as exc:
            data["failures"].append(f"{stage}: {exc}")
    journal = site.journal()
    data["requests"] = journal_delta(before["requests"], journal["requests"])
    data["unexpectedRequests"] = journal_delta(before["unexpected"], journal["unexpected"])
    data["blockedHttp"] = dict(sorted(blocked.items()))
    for condition, detail in ((errors, "Page errors"), (sockets, "Unexpected WebSocket attempts"),
                              (blocked, "Out-of-fixture browser requests"),
                              (data["unexpectedRequests"], "Unexpected local route/asset")):
        if condition:
            data["failures"].append(f"{detail}: {condition!r}")
    missing = [p for p in API if "GET " + p not in data["requests"]]
    if missing:
        data["failures"].append(f"Missing required fixture GETs: {missing!r}")
    return data


def crop_regions(scene, size):
    # Browser getBoundingClientRect is in layout CSS pixels; translate the visual viewport to PNG pixels.
    ox, oy, width, height = scene["profile"]["visualBox"]
    sx, sy = size[0] / width, size[1] / height
    active = ("primary", "secondary") if scene["profile"]["style"] == "minimal" else ("classic1", "classic2")
    layouts = {key: [layout for card in (scene["hands"][key] or {}).get("cards", ())
                     for layout in (card["layout"], card["tileInner"]) if layout and layout["inViewport"]]
               for key in active}
    if scene["preview"]:
        layouts["preview"] = [scene["preview"]["layout"]]
    for key, layout in layouts.items():
        if not layout:
            continue
        boxes = [item["box"] for item in layout]
        x1 = max(0, math.floor((min(x for x, _, _, _ in boxes) - 2 - ox) * sx))
        y1 = max(0, math.floor((min(y for _, y, _, _ in boxes) - 2 - oy) * sy))
        x2 = min(size[0], math.ceil((max(x + w for x, _, w, _ in boxes) + 2 - ox) * sx))
        y2 = min(size[1], math.ceil((max(y + h for _, y, _, h in boxes) + 2 - oy) * sy))
        if x1 < x2 and y1 < y2:
            yield key, (x1, y1, x2, y2)


def scene_pixels(directory, name, baseline):
    images = {side: directory / f"{side}-{name}.png" for side in ("old", "candidate")}
    if not baseline or any(not file.is_file() for file in images.values()):
        return {"equal": False, "missing": [side for side, file in images.items() if not file.is_file()]}
    with Image.open(images["old"]) as old, Image.open(images["candidate"]) as other:
        if old.size != other.size:
            return {"equal": False, "oldSize": old.size, "candidateSize": other.size}
        results = {}
        for key, box in crop_regions(baseline, old.size):
            left = directory / f"old-{name}-{key}.png"
            right = directory / f"candidate-{name}-{key}.png"
            old.crop(box).save(left)
            other.crop(box).save(right)
            results[key] = {"crop": box, **pixel_diff(left, right, directory / f"diff-{name}-{key}.png")}
        return {"equal": bool(results) and all(r["equal"] for r in results.values()), "regions": results}


def compare(old, other, directory, touch, legacy):
    declared = old["scenes"].keys() | other["scenes"].keys()
    side_effects = ("defaultPreviewCleanup", "revealPreviewCleanup", "hoverBefore")
    return {"structure": changes(old["scenes"], other["scenes"]),
            "inputs": changes({key: old.get(key) for key in side_effects},
                              {key: other.get(key) for key in side_effects}),
            "pixels": {scene: scene_pixels(directory, scene, old["scenes"].get(scene))
                       for scene in sorted(declared) if not legacy and not (touch and scene == "partial-preview")}}


def mutation_gate(left, right, style, legacy, experiment):
    # Keep the scoped deterministic mutation contract distinct from DOM/layout/pixel parity.
    expected = {name: {k: v.copy() if v is not None else None for k, v in roots.items()}
                for name, roots in left.items()}
    if experiment and not legacy and style == "minimal" and "preview-cleanup" in expected:
        for name in ("health-only", "preview-cleanup"):
            expected[name]["primary"] = {"records": 0, "added": 0, "removed": 0, "retainedDirect": 5}
    return changes(expected, right)


def timing_summary(rows):
    if not rows:
        return None
    return {key: {"p50": statistics.median(row[key] for row in rows),
                  "min": min(row[key] for row in rows), "max": max(row[key] for row in rows)}
            for key in ("syncMs", "twoRafMs")}


def run(args, out, report):
    if ORACLE.resolve() != ORACLE or not ORACLE.is_dir():
        raise RuntimeError(f"Expected adjacent physical oracle checkout: {ORACLE}")
    report["oracleHead"] = git(ORACLE, "rev-parse", "HEAD")
    if report["oracleHead"] != PINNED:
        raise RuntimeError(f"Oracle HEAD {report['oracleHead']} != {PINNED}")
    paths = ("--", "templates", "static")
    dirty = git(ORACLE, "status", "--porcelain=v1", "--untracked-files=all", *paths)
    if dirty:
        raise RuntimeError(f"Oracle templates/static are not clean: {dirty}")
    candidate = ORACLE if args.aa else CANDIDATE
    report["candidateHead"] = git(candidate, "rev-parse", "HEAD")
    report["candidateUiStatus"] = git(candidate, "status", "--porcelain=v1", "--untracked-files=all", *paths)
    edge = args.edge.resolve(strict=True)
    report["runtime"] = {"os": platform.platform(), "python": platform.python_version(), "edge": str(edge),
                         **{key: version(key) for key in ("playwright", "jinja2", "pillow")}}
    adapters = [(p / "probe-browser.js").read_text(encoding="utf-8") for p in (UI, HERE)]
    passed = True
    with ExitStack() as stack:
        temporary = stack.enter_context(tempfile.TemporaryDirectory(prefix="edge-", dir=out))
        keys = ("TEMP", "TMP", "TMPDIR")
        stack.callback(restore_temp, {key: os.environ.get(key) for key in keys})
        os.environ.update(dict.fromkeys(keys, temporary))
        proxy = stack.enter_context(serving())
        sites = {side: stack.enter_context(serving(repo, ui_manifest(repo)))
                 for side, repo in (("old", ORACLE), ("candidate", candidate))}
        playwright = stack.enter_context(sync_playwright())
        bypass = "<-loopback>," + ",".join(urlsplit(s.origin).netloc for s in sites.values())
        browser = playwright.chromium.launch(executable_path=str(edge), headless=True, timeout=15000,
            proxy={"server": proxy.origin, "bypass": bypass},
            args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--disable-quic",
                  "--disable-background-networking", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                  "--disable-gpu", "--force-color-profile=srgb", "--run-all-compositor-stages-before-draw"])
        stack.callback(browser.close)
        report["runtime"]["browserVersion"] = browser.version
        try:
            guard_proxy(browser, proxy)
            for i, (profile, style, legacy) in enumerate(MATRIX):
                name = f"{profile}-{style}" + ("-forced-legacy" if legacy else "")
                directory = out / name
                directory.mkdir()
                order = ("candidate", "old") if i % 2 else ("old", "candidate")
                case = report["cases"][name] = {"order": order, "forcedLegacy": legacy}
                for side in order:
                    case[side] = run_case(browser, sites[side], directory, side, profile, style, legacy,
                                          args.enable_experiment and side == "candidate", args.samples, adapters)
                old, other = case["old"], case["candidate"]
                diff = case["comparison"] = compare(old, other, directory, PROFILES[profile][3], legacy)
                case["mutationDifferences"] = mutation_gate(old["mutations"], other["mutations"],
                                                           style, legacy, args.enable_experiment)
                case["timingSummary"] = {side: timing_summary(case[side].get("timings")) for side in order}
                bad_pixels = [scene for scene, value in diff["pixels"].items() if not value["equal"]]
                parity = not (old["failures"] or other["failures"] or (not legacy and not diff["pixels"])
                              or diff["structure"] or diff["inputs"] or bad_pixels)
                mutation_ok = not case["mutationDifferences"]
                passed &= parity and mutation_ok
                print(f"{name}: parity={'PASS' if parity else 'FAIL'}, mutation={'PASS' if mutation_ok else 'FAIL'}; "
                      f"{len(diff['pixels'])} pixel pairs ({len(bad_pixels)} different); "
                      f"structure/input differences={len(diff['structure'])}/{len(diff['inputs'])}", flush=True)
                for side in ("old", "candidate"):
                    for failure in case[side]["failures"]:
                        print(f"  {side}: {failure.splitlines()[0]}", flush=True)
                    m = case[side]["mutations"].get("health-only", {}).get("primary")
                    timings = case["timingSummary"][side]
                    print(f"  {side}: #opp-hand health-only {m}; "
                          + (f"n={args.samples}, sync/two-rAF P50={timings['syncMs']['p50']:.1f}/"
                             f"{timings['twoRafMs']['p50']:.1f} ms" if timings else "timing unavailable"), flush=True)
                if case["mutationDifferences"]:
                    print(f"  mutation differences: {case['mutationDifferences'][:5]}", flush=True)
                if diff["structure"] or diff["inputs"] or bad_pixels:
                    print(f"  first DOM/input paths: {[v['path'] for v in (diff['structure'] + diff['inputs'])[:5]]}; pixel scenes: {bad_pixels}", flush=True)
        finally:
            report["denyProxy"] = proxy.journal()["denied"]
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="fresh run name below tests/compat/render-hand/.runs")
    parser.add_argument("--edge", type=Path, default=EDGE, help="installed local Edge executable (no download)")
    parser.add_argument("--aa", action="store_true", help="run both sides against the same frozen oracle")
    parser.add_argument("--enable-experiment", action="store_true", help=f"seed candidate-only {FLAG}=1; expect scoped reuse")
    parser.add_argument("--samples", type=int, default=12, help="health-only timing samples per case and side (0–60)")
    args = parser.parse_args()
    if not 0 <= args.samples <= 60 or (args.aa and args.enable_experiment):
        parser.error("--samples must be 0–60; --aa cannot enable a candidate flag")
    try:
        out = output_dir(args.run)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report = {"mode": "A/A" if args.aa else "A/B", "experiment": args.enable_experiment,
              "samplesPerCase": args.samples, "cases": {}}
    try:
        report["pass"] = run(args, out, report)
    except (BrowserError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        report["pass"] = False
        report["harnessError"] = f"{type(exc).__name__}: {exc}"
        print(report["harnessError"], flush=True)
    finally:
        path = out / "report.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Report: {path}", flush=True)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
