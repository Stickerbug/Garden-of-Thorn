"""Pinned startup baseline + optional read-ahead diagnostic. See docs/refactor/startup-readiness.md."""

import argparse
import json
import os
import platform
import re
import statistics
import tempfile
from contextlib import ExitStack
from importlib.metadata import version
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from startup_fixture import ACCOUNT, CASES, COOKIE_NAME, COOKIE_VALUE, EXTRA, STARTUP, key, reset, site_for
from fixture import PINNED, serving
from probe import EDGE, ORACLE, changes, git, guard_proxy, pixel_diff, restore_temp, sync_playwright, ui_manifest

HERE = Path(__file__).resolve().parent
NET = {"offline": False, "latency": 120, "downloadThroughput": 200000,
       "uploadThroughput": 100000, "connectionType": "cellular3g"}
CPU = 4
CAPTURE = """() => {
    const probe = window.__startupProbe;
    const visible = id => {
        const el = document.getElementById(id);
        return !!(el && el.getClientRects().length && getComputedStyle(el).visibility === 'visible');
    };
    const ids = ['view-login','input-nickname','btn-connect','btn-story-mode','btn-solo-training',
                 'btn-open-settings','boot-loader'];
    return { trace: probe.trace, ready: probe.ready, loaderHiddenMs: probe.uncovered,
             navigation: performance.getEntriesByType('navigation')[0].toJSON(),
             paints: probe.paints, lcp: probe.lcp, settled: probe.snapshot(), cache: probe.cache(),
             visible: Object.fromEntries(ids.map(id => [id, visible(id)])) };
}"""


def expect(condition, text, arm):
    if not condition:
        arm["failures"].append(text)


def inspect(case, arm, experiment):
    trace = arm["trace"]
    by_event = {}
    for i, row in enumerate(trace):
        by_event.setdefault(row["event"], []).append((i, row))

    def point(name):
        return next((i for i, _ in by_event.get(name, [])), -1)

    def requested(path):
        return [(i, row) for i, row in by_event.get("http:start", []) if row["path"] == path]

    def headers(path):
        seqs = {row["seq"] for _, row in requested(path)}
        return [(i, row) for i, row in by_event.get("http:headers", []) if row["seq"] in seqs]

    def check(ok, text):
        expect(ok, text, arm)

    # Event list order is proof even when several marks share a rounded millisecond.
    checkpoints = [point(n) for n in ("mods:apply:enter", "mods:apply:exit", "cards:apply:enter",
                   "cards:apply:exit", "opening:apply:enter", "opening:apply:exit",
                   "auth:apply:enter", "auth:apply:exit", "ui:ready", "ui:loader-hidden")]
    check(all(0 <= l < r for l, r in zip(checkpoints, checkpoints[1:])), f"Application marker order: {checkpoints}")
    expected_steps = [10, 24, 36, 48, *([] if case.warm else [60, 78]), 90, 100]
    steps = [row["percent"] for _, row in by_event.get("boot:step", [])]
    check(steps == expected_steps, f"Progress states {steps} != {expected_steps}")
    all_requests = {p: requested(p) for p in STARTUP}
    all_headers = {p: headers(p) for p in STARTUP}
    eligible = experiment and not case.warm and "/api/mods" not in case.failures
    for path, rows in all_requests.items():
        n = 2 if case.shift and eligible and path == STARTUP[2] else 1
        check(len(rows) == n, f"{path}: {len(rows)} HTTP starts != {n}")
        check(len(all_headers[path]) == n and all(row["status"] == case.failures.get(path, 200)
                                                    for _, row in all_headers[path]), f"{path}: unexpected responses")
    if not all(all_requests.values()) or not all(all_headers.values()):
        return
    req = [all_requests[path][0][0] for path in STARTUP]
    hdr = [all_headers[path][-1][0] for path in STARTUP]
    check(point("fonts:ready") < req[0] < hdr[0] < point("mods:apply:exit") < req[1],
          "Mods must wait for fonts and reconcile before Cards is requested")
    check(req[1] < req[2] < req[3] < hdr[3] < point("ui:ready"), "Request dispatch/auth/UI ready order")
    check(arm["ready"]["loaderHidden"] is False and arm["loaderHiddenMs"] > arm["ready"]["ms"], "Ready must precede loader hidden")
    if case.warm:
        check(point("ui:ready") < min(hdr[1], hdr[2]), "Warm cache did not make UI ready before both background replies")
    elif eligible:
        check(req[2] < hdr[1], "Read-ahead did not overlap Cards")
        event = "experiment:discard-scope" if case.shift else "experiment:consume-read-ahead"
        check(point("opening:apply:enter") < point(event) < point("opening:apply:exit"), f"Missing/early {event}")
        check(max(hdr[1:3]) < req[3], "Auth advanced in read-ahead")
    else:
        check(hdr[1] < req[2] < hdr[2] < req[3], "Cold baseline did not block on both data replies")
    check((point("experiment:read-ahead") >= 0) == eligible, "Experiment eligibility mismatch")
    if experiment and not eligible:
        check(point("experiment:skip") > req[1], "Expected explicit experiment skip")
    disabled = case.after_mods
    if STARTUP[0] in case.failures:
        # Clean official fallback list is used if summary fails, rather than our synthetic manifest.
        disabled = tuple(parse_qs(all_requests[STARTUP[1]][0][1]["query"].lstrip("?"))["disabled_mods"][0].split(","))
        check(EXTRA not in disabled and "Garden Cards DLC.gtnmod" in disabled, "Real fallback list was not observed")
    opening_disabled = () if case.shift else disabled
    for path, expected in ((STARTUP[1], disabled), (STARTUP[2], opening_disabled)):
        query = parse_qs(all_requests[path][-1][1]["query"].lstrip("?"), keep_blank_values=True)
        check(query.get("disabled_mods") == [",".join(expected)], f"{path}: effective loadout mismatch {query}")
    if case.name == "reconcile-session":
        disabled_write = next((i for i, row in by_event.get("storage:write", [])
                               if row["key"] == "gtn_disabled_mods" and EXTRA in row["value"]), -1)
        check(hdr[0] < disabled_write < req[1], "New bundled Mod was not disabled by reconciliation before Cards")

    def payload_state(path, selection, epoch):
        if epoch is None:
            return []
        payload = case.payload(path, selection, epoch)
        return sorted(payload) if path == STARTUP[1] else [e["id"] for e in payload["events"]]

    for path, kind, field, selection in ((STARTUP[1], "cards", "cards", disabled),
                                           (STARTUP[2], "opening_events", "events", opening_disabled)):
        failure = path in case.failures
        epoch = None if failure else ("e2" if path == STARTUP[2] and case.rollover and not experiment else "e1")
        initial_epoch = "seed" if case.warm else epoch
        final_epoch = "seed" if case.warm and failure else epoch
        k = key(kind, selection)
        check(arm["ready"]["state"][field] == payload_state(path, selection, initial_epoch), f"UI ready {kind} payload mismatch")
        check(arm["settled"][field] == payload_state(path, selection, final_epoch), f"Final {kind} payload mismatch")
        stored = arm["cache"].get(k)
        relevant = [cache_key for cache_key in arm["cache"] if cache_key.startswith(f"gtn_{kind}_cache_")]
        check(relevant == ([k] if final_epoch else []), f"Unexpected {kind} cache key(s): {relevant}")
        if final_epoch:
            check(stored == {"data": case.payload(path, selection, final_epoch), "written": not failure},
                  f"{kind} cache body/retention mismatch")
        writes = [(i, row) for i, row in by_event.get("storage:write", []) if row["key"].startswith(f"gtn_{kind}_cache_")]
        check(len(writes) == (0 if failure else 1), f"{kind} cache wrote {len(writes)} times")
        settled = [i for i, row in by_event.get("data:refresh:settled", []) if row["kind"] == kind]
        check(len(settled) == 1, f"{kind}: expected exactly one finished refresh")
        if writes and settled:
            consumer = "cards" if path == STARTUP[1] else "opening"
            after = max(hdr[STARTUP.index(path)], point(f"{consumer}:apply:enter"))
            check(after < writes[0][0] < settled[0] and writes[0][1]["key"] == k,
                  f"{kind} wrote before its consumer/response, after settle, or under the wrong key")
        reads = [row for _, row in by_event.get("cache:read", []) if row["key"].startswith(f"gtn_{kind}_cache_")]
        check(bool(reads) and reads[0]["key"] == k and reads[0]["hit"] == case.warm, f"{kind}: initial localStorage source mismatch")
    account = {"id": ACCOUNT["id"], "user": ACCOUNT["username"]} if case.session else None
    check(arm["ready"]["state"]["account"] == account and arm["settled"]["account"] == account, "Synthetic/guest auth fallback mismatch")
    if case.session:
        check(all(any(row["path"] == path and row["syntheticCookie"] for row in arm["serverTimeline"])
                  for path in (STARTUP[3], "/api/client-settings", "/api/social/friends")), "Synthetic cookie/account readers not observed")
    check(arm["visible"]["view-login"] and arm["visible"]["btn-open-settings"] and not arm["visible"]["boot-loader"],
          "Settled homepage/loader visibility mismatch")
    check(bool(arm["lcp"]), "No LCP observer candidate recorded")


def run_arm(browser, site, case, adapter, png_path, experiment):
    reset(site)
    context = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                  is_mobile=True, has_touch=True, locale="zh-CN", timezone_id="Asia/Shanghai",
                                  color_scheme="light", reduced_motion="no-preference", service_workers="block")
    arm = {"failures": [], "consoleErrors": [], "pageErrors": [], "blockedHttp": [], "blockedSockets": []}
    origin = urlsplit(site.origin).netloc
    context.set_default_timeout(30000)

    def intercept(route):
        req = route.request
        url = urlsplit(req.url)
        allowed = req.method in ("GET", "HEAD") or (case.session and req.method == "PUT" and url.path == "/api/client-settings")
        if url.scheme == "http" and url.netloc == origin and allowed:
            route.continue_()
        else:
            arm["blockedHttp"].append(f"{req.method} {url.scheme}://{url.netloc}{url.path}")
            route.abort("blockedbyclient")

    def block_socket(ws):
        arm["blockedSockets"].append(ws.url)
        ws.close(code=1008, reason="Startup tests never forward WebSocket")

    def console(msg):
        if msg.type != "error":
            return
        where = urlsplit(msg.location.get("url", "")).path
        expected = ((where in case.failures and str(case.failures[where]) in msg.text)
                    or (STARTUP[1] in case.failures and msg.text.startswith("Failed to fetch card defs:"))
                    or (STARTUP[2] in case.failures and msg.text.startswith("Failed to fetch opening events:")))
        arm["consoleErrors"].append({"path": where, "text": msg.text, "scripted": expected})

    stage = "isolated context/policy"
    try:
        context.route("**/*", intercept)  # Intentionally disables HTTP cache; warm == app localStorage only.
        context.route_web_socket("**/*", block_socket)
        if case.session:
            context.add_cookies([{"url": site.origin, "name": COOKIE_NAME, "value": COOKIE_VALUE, "httpOnly": True}])
        config = {"origin": site.origin, "storage": case.storage(), "experiment": experiment,
                  "shift": [] if case.shift else None}
        context.add_init_script(f"({adapter})({json.dumps(config)});")
        page = context.new_page()
        page.on("pageerror", lambda error: arm["pageErrors"].append(error.stack or str(error)))
        page.on("console", console)
        cdp = context.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Network.emulateNetworkConditions", NET)
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": CPU})
        stage = "Jinja homepage navigation / app ready"
        response = page.goto(site.origin + "/", wait_until="domcontentloaded")
        expect(response is not None and response.status == 200, "Expected Jinja homepage HTTP 200", arm)
        page.wait_for_function("window.__startupProbe?.ready && window.__startupProbe?.uncovered")
        stage = "background replies + next-paint observation"
        page.wait_for_function("window.__startupProbe.pending === 0 && window.__startupProbe.dataPending === 0")
        page.evaluate("async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); }")
        arm.update(page.evaluate(CAPTURE))
        stage = "settled homepage screenshot"
        page.screenshot(path=png_path, animations="disabled", caret="hide", scale="device")
    except Exception as exc:
        arm["failures"].append(f"{stage}: {type(exc).__name__}: {exc}")
        if 'page' in locals() and not page.is_closed():
            try:
                arm["partialTrace"] = page.evaluate("window.__startupProbe?.trace")
            except Exception:
                pass
    finally:
        context.close()
    arm["serverTimeline"] = site.timeline
    arm["server"] = site.journal()
    for field in ("blockedHttp", "blockedSockets", "pageErrors"):
        expect(not arm[field], f"Unexpected {field}: {arm[field]}", arm)
    expect(not arm["server"]["unexpected"] and not arm["server"]["denied"], f"Unexpected loopback: {arm['server']['unexpected']}", arm)
    expect(all(msg["scripted"] for msg in arm["consoleErrors"]), "Unexpected console errors", arm)
    if "trace" in arm:
        inspect(case, arm, experiment)
    return arm


def compare(case, base, alt, folder):
    result = {"failures": []}
    if not all("ready" in arm for arm in (base, alt)):
        result["status"] = "missing"
        return result
    result["stateDiff"] = changes(
        {"ready": base["ready"]["state"], "settled": base["settled"], "cache": base["cache"], "visible": base["visible"]},
        {"ready": alt["ready"]["state"], "settled": alt["settled"], "cache": alt["cache"], "visible": alt["visible"]},
    )
    result["pixels"] = pixel_diff(folder / "baseline.png", folder / "read-ahead.png", folder / "diff.png")
    if case.rollover:
        # The case PASS denotes that the negative control actually disproved equivalence.
        expect(bool(result["stateDiff"]) and base["settled"]["events"] != alt["settled"]["events"],
               "Epoch rollover negative control did not expose a stale opening payload", result)
        result["status"] = "negative-control-confirmed" if not result["failures"] else "negative-control-missing"
    else:
        expect(not result["stateDiff"], "Settled/ready data or cache diverged", result)
        expect(result["pixels"]["equal"], "Settled screenshot differs", result)
        result["status"] = "stable-fixture-match" if not result["failures"] else "mismatch"
    return result


def execute(args, folder, report):
    if ORACLE.resolve() != ORACLE or git(ORACLE, "rev-parse", "HEAD") != PINNED:
        raise RuntimeError(f"Expected physical pinned oracle at {ORACLE}")
    if git(ORACLE, "status", "--porcelain=v1", "--untracked-files=all", "--", "templates", "static"):
        raise RuntimeError("Pinned oracle templates/static must be clean")
    edge = args.edge.resolve(strict=True)
    files = ui_manifest(ORACLE)
    adapter = (HERE / "browser.js").read_text(encoding="utf-8")
    report.update({"oracle": str(ORACLE), "head": PINNED, "network": NET, "cpuRate": CPU, "httpCache": "disabled",
                   "runtime": {"os": platform.platform(), "python": platform.python_version(), "edge": str(edge),
                               "playwright": version("playwright"), "jinja2": version("jinja2"), "pillow": version("pillow")}})
    names = args.case or list(CASES)
    passed = True
    with ExitStack() as stack:
        tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=folder, prefix="edge-"))
        env = dict.fromkeys(("TMP", "TEMP", "TMPDIR"), tmp)
        stack.callback(restore_temp, {k: os.environ.get(k) for k in env})
        os.environ.update(env)
        proxy = stack.enter_context(serving())
        sites = {name: stack.enter_context(site_for(ORACLE, files, CASES[name])) for name in names}
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(executable_path=str(edge), headless=True, timeout=15000,
            proxy={"server": proxy.origin, "bypass": "<-loopback>," + ",".join(urlsplit(s.origin).netloc for s in sites.values())},
            args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--disable-quic",
                  "--disable-background-networking", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                  "--disable-gpu", "--force-color-profile=srgb"])
        stack.callback(browser.close)
        report["runtime"]["edgeVersion"] = browser.version
        try:
            guard_proxy(browser, proxy)
            for iteration in range(args.repeat):
                for index, name in enumerate(names):
                    location = folder / f"{iteration+1:02}-{name}"
                    location.mkdir()
                    case = CASES[name]
                    order = ["baseline"] if not args.experiment else ["baseline", "read-ahead"]
                    if (iteration + index) % 2:
                        order.reverse()
                    pair = {"case": name, "iteration": iteration + 1, "order": order, "arms": {}}
                    report["cases"].append(pair)
                    for arm in order:
                        pair["arms"][arm] = run_arm(browser, sites[name], case, adapter, location / f"{arm}.png", arm == "read-ahead")
                    if args.experiment:
                        pair["comparison"] = compare(case, pair["arms"]["baseline"], pair["arms"]["read-ahead"], location)
                    errors = [(side, err) for side, data in pair["arms"].items() for err in data["failures"]]
                    errors.extend(("comparison", err) for err in pair.get("comparison", {}).get("failures", []))
                    passed &= not errors
                    timings = " / ".join(
                        f"{side}:ready={data.get('ready', {}).get('ms')},LCP={data.get('lcp', [{}])[-1].get('ms') if data.get('lcp') else None}"
                        for side, data in pair["arms"].items()
                    )
                    print(f"{location.name}: {'PASS' if not errors else 'FAIL'} {pair.get('comparison', {}).get('status','baseline')} {timings}", flush=True)
                    for side, err in errors:
                        print(f"  {side}: {err.splitlines()[0]}", flush=True)
        finally:
            report["denyProxy"] = proxy.journal()["denied"]
    for name in names:
        metric = report["medians"][name] = {}
        for side in ("baseline", "read-ahead"):
            arms = [pair["arms"][side] for pair in report["cases"] if pair["case"] == name and side in pair["arms"]]
            if arms and all("ready" in arm and arm["lcp"] for arm in arms):
                metric[side] = {"n": len(arms), "readyMs": statistics.median(a["ready"]["ms"] for a in arms),
                                "lateObservedLcpMs": statistics.median(a["lcp"][-1]["ms"] for a in arms)}
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="new name in tests/compat/startup/.runs; never overwrite")
    parser.add_argument("--case", choices=list(CASES), action="append", help="repeatable; default all cases")
    parser.add_argument("--experiment", action="store_true", help="compare held opening read-ahead, including negative controls")
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--edge", type=Path, default=EDGE)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.run) or len(set(args.case or [])) != len(args.case or []):
        parser.error("--run must be a short fresh name; --case choices may not be duplicated")
    root = HERE / ".runs"
    root.mkdir(exist_ok=True)
    if root.resolve() != root:
        parser.error("refusing linked run directory")
    folder = root / args.run
    try:
        folder.mkdir()
    except FileExistsError:
        parser.error("--run already exists; evidence is never overwritten")
    report = {"cases": [], "medians": {}, "experiment": args.experiment, "passed": False}
    try:
        report["passed"] = execute(args, folder, report)
    except Exception as exc:
        report["fatal"] = f"{type(exc).__name__}: {exc}"
        print(report["fatal"])
    finally:
        with (folder / "report.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        print(f"Report: {folder / 'report.json'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
