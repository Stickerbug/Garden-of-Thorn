"""Run with installed Jinja2, Pillow and Playwright; see docs/refactor/ui-baseline.md."""

import argparse
import json
import os
import platform
import re
import statistics
import subprocess
import tempfile
from collections import Counter
from contextlib import ExitStack
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageChops
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from fixture import API, CARD_ID, PINNED, serving

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
ORACLE = CANDIDATE.with_name("GTN-audit-source")
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
PROFILES = {"wide": (1280, 900, 1, False, 8), "narrow": (390, 844, 2, True, 2)}
STYLES = ("classic", "minimal")
HOME = {
    "#view-login h1": "Garden of Thorn",
    "#view-login h2": "荆棘花园",
    "#guest-divider-label": "游客模式",
    "#input-nickname": "",
    "#btn-connect": "多人游戏",
    "#btn-story-mode": "故事模式",
    "#btn-solo-training": "单人训练场",
    "#btn-minigame-2048": "休闲花园",
    "#btn-open-settings": None,
}
BATTLE = {
    "classic": ("#classic-end-turn", "#classic-fighter-self .classic-fighter-name", "#classic-fighter-enemy .classic-fighter-name"),
    "minimal": ("#btn-end-turn", "#you-label", "#opp-label"),
}
BOOT = r"""
({style, cores}) => {
  const storage = {gtn_seen_intro:'1', gtn_home_ui:'simple', gtn_lang:'zh', gtn_theme:'light', gtn_landscape_mode:'0'};
  if (style === 'minimal') storage.gtn_ui_style = 'minimal'; // classic is the actual clean default
  for (const [key, value] of Object.entries(storage)) localStorage.setItem(key, value);
  Object.defineProperty(Navigator.prototype, 'deviceMemory', {get: () => cores, configurable: true});
  Object.defineProperty(Navigator.prototype, 'hardwareConcurrency', {get: () => cores, configurable: true});
  // Repeatable tip choice (and other random presentation) without freezing frame or wall clocks.
  let seed = 0x5eeda11;
  Math.random = () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296);
}
"""
READY = """() => {
  const app = document.querySelector('#app');
  const login = document.querySelector('#view-login');
  return app?.style.visibility === 'visible' && login && !login.classList.contains('hidden') && performance.now();
}"""


def git(repo, *args):
    return subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args], check=True,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8", timeout=20).stdout.strip()


def ui_manifest(repo):
    # ls-files -z preserves path bytes. Include nonignored new files in the candidate worktree.
    options = ("--others", "--exclude-standard") if repo == CANDIDATE else ()
    return frozenset(git(repo, "ls-files", "-z", "--cached", *options, "--", "templates", "static").split("\0"))


def restore_temp(previous):
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def new_out(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", name):
        raise ValueError("--run must be a new short name with letters, numbers, hyphen or underscore")
    folder = HERE / ".runs"
    folder.mkdir(exist_ok=True)
    if folder.resolve() != folder:
        raise ValueError("Refusing linked .runs directory")
    out = folder / name
    out.mkdir()  # Never overwrite a past run or update expected output.
    return out


def journal_delta(before, after):
    return {key: count for key, count in (Counter(after) - Counter(before)).items()}


def check(condition, message, failures):
    if not condition:
        failures.append(message)


def shown(node):
    return bool(node and node["visible"])


def verify_home(home, profile, style, failures):
    w, h, dpr, touch, _ = PROFILES[profile]
    check(home["activeViews"] == ["view-login"], "Expected only the guest login view", failures)
    screen = home["viewport"]
    # Chrome mobile may lay out wider than the configured screen when the original page overflows.
    # A touchscreen Windows host can still report touchPoints on a fine-pointer desktop context.
    check((screen["screenWidth"], screen["screenHeight"], screen["dpr"], screen["coarse"]) == (w, h, dpr, touch)
          and (not touch or screen["touchPoints"] > 0), f"Unexpected screen/input: {screen}", failures)
    theme = {"style": style, "theme": "light", "lang": "zh", "motion": "low" if touch else "full"}
    check(home["html"] == theme, f"Expected {theme}, got {home['html']}", failures)
    for selector, text in HOME.items():
        actual = home["primary"].get(selector)
        check(shown(actual), f"Missing visible homepage element {selector}", failures)
        if shown(actual) and text is not None:
            check(actual["text"] == text, f"{selector}: expected text {text!r}, got {actual['text']!r}", failures)
    check((home["primary"].get("#input-nickname") or {}).get("name") == "昵称", "Nickname lost its label", failures)


def verify_battle(state, profile, style, opponent_turn, failures):
    classic = style == "classic"
    classic_surface = state["surfaces"]["#battle-classic"]
    minimal_surface = state["surfaces"]["#view-game .game-container"]
    check(state["activeViews"] == ["view-game"], "Expected only the battle view", failures)
    check(shown(classic_surface) is classic and (classic_surface or {}).get("ariaHidden") == str(not classic).lower(),
          f"Wrong visibility/aria-hidden on classic surface for {style}", failures)
    check(shown(minimal_surface) is not classic, f"Wrong visibility on minimal surface for {style}", failures)
    end, you, opponent = BATTLE[style]
    for selector in (end, you, opponent):
        check(shown(state["controls"][selector]), f"Missing visible battle control {selector}", failures)
    button = state["controls"][end] or {}
    check(button.get("inViewport"), f"{end} is outside the viewport", failures)
    check(button.get("disabled") is opponent_turn, f"{end} disabled state on opponent_turn={opponent_turn}", failures)
    for selector, text in ((you, "基线甲"), (opponent, "基线乙")):
        check(text in (state["controls"][selector] or {}).get("text", ""), f"{selector} missing {text!r}", failures)
    ids = [card.get("instanceId") for card in state["hand"]]
    check(ids == [str(i) for i in range(1, 11)], f"Unexpected mounted hand IDs/order: {ids}", failures)
    check(all(card.get("label") == "基线测试牌" for card in state["hand"]), "Synthetic card label changed", failures)
    # Measured in the pinned oracle: classic in this portrait fixture (unrotated) has mounted 0×0 cards.
    # Keep the limitation visible, not classified as a usable mobile hand.
    expected_boxes = 0 if profile == "narrow" and classic else 10
    boxes = sum(card["renderedBox"] for card in state["hand"])
    check(boxes == expected_boxes, f"Expected {expected_boxes} laid-out cards; saw {boxes}", failures)


def make_case(browser, site, out, side, profile, style, samples, adapter):
    width, height, dpr, touch, cores = PROFILES[profile]
    stage = "new isolated browser context"
    failures = []
    blocked = Counter()
    sockets = []
    errors = []
    data = {"failures": failures, "pageErrors": errors, "blockedWebSockets": sockets}
    initial = site.journal()
    origin = urlsplit(site.origin).netloc
    context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=dpr,
                                  is_mobile=touch, has_touch=touch, locale="zh-CN", timezone_id="Asia/Shanghai",
                                  color_scheme="light", reduced_motion="no-preference", service_workers="block")
    context.set_default_timeout(12000)

    def intercept(route):
        req = route.request
        target = urlsplit(req.url)
        if target.scheme == "http" and target.netloc == origin and req.method in ("GET", "HEAD"):
            route.continue_()
        else:
            blocked[f"{req.method} {target.scheme}://{target.netloc}{target.path}"] += 1
            route.abort("blockedbyclient")

    def intercept_socket(ws):
        sockets.append(ws.url)
        ws.close(code=1008, reason="S0 loopback fixture blocks WebSocket")

    def console(msg):
        if msg.type == "error" and "ERR_BLOCKED_BY_CLIENT" not in msg.text:
            detail = f"console: {msg.text} ({msg.location.get('url', '')})"
            if detail not in errors:
                errors.append(detail)

    try:
        context.route("**/*", intercept)
        context.route_web_socket("**/*", intercept_socket)
        context.add_init_script(f"({BOOT})({json.dumps(dict(style=style, cores=cores))});")
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", console)
        stage = "anonymous homepage boot"
        response = page.goto(site.origin + "/", wait_until="domcontentloaded")
        if not response or response.status != 200:
            raise RuntimeError(f"Homepage HTTP status: {response.status if response else None}")
        ready_ms = page.wait_for_function(READY).json_value()
        page.evaluate(adapter)
        page.locator("#boot-loader").wait_for(state="hidden")
        page.evaluate("S0UIProbe.settle()")
        data["navigation"] = {"readyMs": ready_ms, **page.evaluate("""() => ({
            fcpMs: performance.getEntriesByName('first-contentful-paint')[0]?.startTime ?? null,
            domContentLoadedMs: performance.getEntriesByType('navigation')[0].domContentLoadedEventEnd,
        })""")}
        stage = "homepage visible structure and screenshot"
        home = page.evaluate("S0UIProbe.home()")
        data["home"] = home
        verify_home(home, profile, style, failures)
        page.screenshot(path=out / f"{side}-home.png", animations="disabled", caret="hide", scale="device")
        stage = "keyboard focus or touch activation"
        settings = page.locator("#btn-open-settings")
        if touch:
            settings.tap()
            data["interaction"] = {"input": "touch", "activated": "btn-open-settings"}
        else:
            page.locator("#input-nickname").focus()
            page.keyboard.press("Tab")
            focus = page.evaluate("S0UIProbe.focus()")
            check(focus == {"id": "btn-connect", "focusVisible": True}, f"Unexpected Tab focus: {focus}", failures)
            settings.focus()
            page.keyboard.press("Enter")
            data["interaction"] = {"input": "keyboard", "tab": focus, "activated": "btn-open-settings"}
        page.locator("#settings-panel").wait_for(state="visible")
        page.evaluate("S0UIProbe.settle()")
        panel = page.evaluate("S0UIProbe.settings()")
        data["interaction"]["settings"] = panel
        check(shown(panel["controls"]["#settings-ui-style-select"]) and panel["value"] == style,
              f"Settings did not expose the active style {style}", failures)
        page.mouse.move(0, 0)
        stage = "synthetic own-turn battlefield and screenshot"
        page.evaluate("card => S0UIProbe.enter(card)", CARD_ID)
        page.evaluate("S0UIProbe.settle()")
        state = page.evaluate("style => S0UIProbe.battle(style)", style)
        data["battle"] = state
        if not all(card["renderedBox"] for card in state["hand"]) or len(state["hand"]) != 10:
            data["handDiagnostic"] = page.evaluate("style => S0UIProbe.handDiagnostic(style)", style)
        verify_battle(state, profile, style, False, failures)
        page.screenshot(path=out / f"{side}-battle.png", animations="disabled", caret="hide", scale="device")
        stage = "opponent-turn structure"
        page.evaluate("card => S0UIProbe.turn(card, 1)", CARD_ID)
        page.evaluate("S0UIProbe.settle()")
        state = page.evaluate("style => S0UIProbe.battle(style)", style)
        data["opponentTurn"] = state
        verify_battle(state, profile, style, True, failures)
        stage = "battle timing (not a parity gate)"
        try:
            page.evaluate("card => S0UIProbe.turn(card, 0)", CARD_ID)
            data["battleTiming"] = page.evaluate("([card, n]) => S0UIProbe.measure(card, n)", [CARD_ID, samples])
        except BrowserError as exc:
            data["timingError"] = str(exc)
    except (BrowserError, RuntimeError, KeyError) as exc:
        failures.append(f"{stage}: {exc}")
    finally:
        context.close()
    journal = site.journal()
    data["requests"] = journal_delta(initial["requests"], journal["requests"])
    data["unexpectedRequests"] = journal_delta(initial["unexpected"], journal["unexpected"])
    data["blockedHttp"] = dict(sorted(blocked.items()))
    check(not errors, f"Uncaught/browser console errors: {errors!r}", failures)
    check(not sockets, f"Unexpected WebSocket attempt: {sockets!r}", failures)
    writes = [key for key in blocked if not key.startswith(("GET ", "HEAD "))]
    check(not writes, f"Non-read requests blocked: {writes!r}", failures)
    check(not data["unexpectedRequests"], f"Fixture misses: {data['unexpectedRequests']!r}", failures)
    # These routes guard against accidental fallback, uninitialized data or an auth workflow.
    missing = [path for path in API if "GET " + path not in data["requests"]]
    check(not missing, f"Required synthetic GETs not seen: {missing!r}", failures)
    return data


def pixel_diff(old_path, new_path, diff_path):
    if not old_path.is_file() or not new_path.is_file():
        return {"equal": False, "missing": [p.name for p in (old_path, new_path) if not p.is_file()]}
    with Image.open(old_path) as left, Image.open(new_path) as right:
        old, new = left.convert("RGB"), right.convert("RGB")
    if old.size != new.size:
        return {"equal": False, "oldSize": old.size, "candidateSize": new.size}
    channels = ImageChops.difference(old, new).split()
    mask = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
    changed = sum(mask.histogram()[1:])
    result = {"equal": changed == 0, "size": old.size, "changedPixels": changed,
              "maxChannelDelta": mask.getextrema()[1], "bbox": mask.getbbox()}
    if changed:
        diff = ImageChops.blend(old, Image.new("RGB", old.size), 0.55)
        diff.paste((255, 52, 85), mask=mask.point(lambda x: 255 if x else 0))
        diff.save(diff_path)
        result["overlay"] = diff_path.name
    return result


def changes(old, new, path="$", limit=40):
    differences = []

    def walk(a, b, loc):
        if len(differences) >= limit:
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(a.keys() | b.keys()):
                if key not in a or key not in b:
                    add(a.get(key, "<missing>"), b.get(key, "<missing>"), f"{loc}/{key}")
                else:
                    walk(a[key], b[key], f"{loc}/{key}")
        elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            for i, (left, right) in enumerate(zip(a, b)):
                walk(left, right, f"{loc}/{i}")
        elif type(a) is not type(b) or a != b:
            add(a, b, loc)

    def add(a, b, loc):
        if len(differences) < limit:
            differences.append({"path": loc, "old": a, "candidate": b})

    walk(old, new, path)
    return differences


def compare(old, new, folder):
    keys = ("home", "interaction", "battle", "opponentTurn", "blockedHttp")
    return {
        "structure": changes({k: old.get(k) for k in keys}, {k: new.get(k) for k in keys}),
        "pixels": {scene: pixel_diff(folder / f"old-{scene}.png", folder / f"candidate-{scene}.png",
                                     folder / f"diff-{scene}.png") for scene in ("home", "battle")},
    }


def timing_line(data):
    nav = data.get("navigation", {})
    rows = data.get("battleTiming") or []
    if not rows:
        return f"ready={nav.get('readyMs')} timing unavailable"
    med = lambda key: statistics.median(row[key] for row in rows)
    fcp = nav.get("fcpMs")
    return (f"ready={nav['readyMs']:.0f} FCP={'n/a' if fcp is None else round(fcp)} ms; n={len(rows)} "
            f"sync={med('syncMs'):.1f} two-rAF={med('twoRafMs'):.1f} ms; "
            f"mutations=+{med('added'):g}/-{med('removed'):g}")


def guard_proxy(browser, proxy):
    with browser.new_context(service_workers="block") as context:
        page = context.new_page()
        for scheme in ("http", "https"):
            try:
                page.goto(f"{scheme}://s0-ui-block.invalid/", wait_until="commit", timeout=3500)
            except BrowserError:
                pass  # HTTPS CONNECT rejection is expected; journal is authoritative.
    denied = proxy.journal()["denied"]
    missing = {"GET s0-ui-block.invalid", "CONNECT s0-ui-block.invalid"} - denied.keys()
    if missing:
        raise RuntimeError(f"Deny-only proxy did not observe both canaries: missing={sorted(missing)}, journal={denied}")


def run(args, out, report):
    if ORACLE.resolve() != ORACLE or not ORACLE.is_dir():
        raise RuntimeError(f"Expected adjacent physical oracle checkout: {ORACLE}")
    head = git(ORACLE, "rev-parse", "HEAD")
    if head != PINNED:
        raise RuntimeError(f"Oracle HEAD {head} != {PINNED}")
    dirty = git(ORACLE, "status", "--porcelain=v1", "--untracked-files=all", "--", "templates", "static")
    if dirty:
        raise RuntimeError(f"Oracle templates/static are not clean: {dirty}")
    report["oracleHead"] = head
    report["candidateHead"] = git(CANDIDATE, "rev-parse", "HEAD")
    report["candidateUiStatus"] = git(CANDIDATE, "status", "--porcelain=v1", "--untracked-files=all", "--", "templates", "static")
    edge = args.edge.resolve(strict=True)
    report["runtime"] = {"os": platform.platform(), "python": platform.python_version(),
                         "playwright": version("playwright"), "jinja2": version("jinja2"), "pillow": version("pillow"), "edge": str(edge)}
    adapter = (HERE / "probe-browser.js").read_text(encoding="utf-8")
    passed = True
    with ExitStack() as stack:
        temp_dir = stack.enter_context(tempfile.TemporaryDirectory(prefix="edge-", dir=out))
        temp_environment = dict.fromkeys(("TEMP", "TMP", "TMPDIR"), temp_dir)
        stack.callback(restore_temp, {key: os.environ.get(key) for key in temp_environment})
        os.environ.update(temp_environment)
        proxy = stack.enter_context(serving())
        sites = {side: stack.enter_context(serving(repo, ui_manifest(repo)))
                 for side, repo in (("old", ORACLE), ("candidate", CANDIDATE))}
        pw = stack.enter_context(sync_playwright())
        # The Playwright driver also creates the browser profile. Direct driver and browser temporary files
        # into the scoped run folder, not Edge's regular signed-in profile or a shared workspace.
        browser = pw.chromium.launch(executable_path=str(edge), headless=True, timeout=15000,
            proxy={"server": proxy.origin, "bypass": "<-loopback>," + ",".join(urlsplit(s.origin).netloc for s in sites.values())},
            args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--disable-quic",
                  "--disable-background-networking", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                  "--disable-gpu", "--force-color-profile=srgb"])
        stack.callback(browser.close)
        report["runtime"]["browserVersion"] = browser.version
        try:
            guard_proxy(browser, proxy)
            for index, (profile, style) in enumerate((p, s) for p in PROFILES for s in STYLES):
                name = f"{profile}-{style}"
                path = out / name
                path.mkdir()
                order = ("old", "candidate") if index % 2 == 0 else ("candidate", "old")
                case = report["cases"][name] = {"order": order}
                for side in order:
                    case[side] = make_case(browser, sites[side], path, side, profile, style, args.samples, adapter)
                diff = case["comparison"] = compare(case["old"], case["candidate"], path)
                ok = (not any(case[side]["failures"] for side in order) and not diff["structure"]
                      and all(x["equal"] for x in diff["pixels"].values()))
                passed &= ok
                pixel_counts = "/".join(str(x.get("changedPixels", "n/a")) for x in diff["pixels"].values())
                print(f"{name}: {'PASS' if ok else 'FAIL'}; structural differences={len(diff['structure'])}; home/battle changed pixels={pixel_counts}")
                for side in ("old", "candidate"):
                    for failure in case[side]["failures"]:
                        print(f"  {side}: {failure.splitlines()[0]}")
                    print(f"  {side}: {timing_line(case[side])}")
                    if "timingError" in case[side]:
                        print(f"  {side} timing warning: {case[side]['timingError'].splitlines()[0]}")
        finally:
            report["denyProxy"] = proxy.journal()["denied"]
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="new run name under tests/compat/ui/.runs")
    parser.add_argument("--edge", type=Path, default=EDGE, help="installed local Edge executable (no download)")
    parser.add_argument("--samples", type=int, default=12, help="battle timing samples per profile/style/checkout, 1–60")
    args = parser.parse_args()
    if not 1 <= args.samples <= 60:
        parser.error("--samples must be 1–60")
    try:
        out = new_out(args.run)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report = {"cases": {}, "samplesPerCase": args.samples, "profiles": {
        name: {"viewport": [w, h], "dpr": dpr, "touch": touch, "logicalCoresAndDeviceMemory": cores}
        for name, (w, h, dpr, touch, cores) in PROFILES.items()
    }}
    try:
        report["pass"] = run(args, out, report)
    except (BrowserError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        report["pass"] = False
        report["harnessError"] = f"{type(exc).__name__}: {exc}"
        print(report["harnessError"])
    finally:
        summary = out / "report.json"
        summary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Report: {summary}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
