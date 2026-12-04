from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("template_name", ["index.html", "story.html"])
def test_player_pages_use_seventy_percent_initial_mobile_scale(template_name):
    source = (ROOT / "templates" / template_name).read_text(encoding="utf-8")

    viewport_line = next(
        line for line in source.splitlines() if 'name="viewport"' in line
    )

    assert "width=device-width" in viewport_line
    assert "initial-scale=0.7" in viewport_line
    assert "maximum-scale" not in viewport_line


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for viewport behavior")
def test_experimental_viewport_fits_the_screen_without_resetting_a_pinch():
    subprocess.run(
        ["node", "-"], cwd=ROOT, check=True, text=True,
        input=r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const original = 'width=device-width, initial-scale=1, maximum-scale=1, viewport-fit=cover';
const meta = { content: original };
const root = { dataset: {}, setAttribute(_, value) { this.dataset.uiShell = value; } };
const head = { appendChild(element) { element.parentNode = this; } };
const document = {
    documentElement: root, head, readyState: 'loading',
    currentScript: { src: 'http://localhost/static/js/experimental-ui.js?v=fixture' },
    querySelector: () => meta,
    querySelectorAll: () => [],
    getElementById: () => null,
    addEventListener() {},
    createElement: () => ({ setAttribute() {}, remove() { this.parentNode = null; } }),
};
const events = new Map();
const coarse = { matches: true, addEventListener() {} };
const portrait = { matches: true, addEventListener() {} };
let shell = 'standard';
const window = {
    matchMedia: query => query.includes('pointer') ? coarse : portrait,
    addEventListener: (type, handler) => events.set(type, handler),
    GTNClientStorage: { create: () => ({
        getItem: () => shell,
        setItem: (_, value) => { shell = value; },
    }) },
    location: { reload() {} }, screen: { width: 390 },
    innerWidth: 540, innerHeight: 1169,
    visualViewport: { width: 390, scale: 1 },
};
vm.runInNewContext(fs.readFileSync('static/js/experimental-ui.js', 'utf8'), { window, document, URL });
assert.equal(meta.content, original);
window.GtnExperimentalUi.setEnabled(true);
const portraitStage = meta.content;
assert.equal(portraitStage, 'width=540, initial-scale=0.722222, viewport-fit=cover');
assert.equal(root.dataset.uiViewport, 'portrait');

// Updating the browser font preference can temporarily drop the coarse pointer.
coarse.matches = false;
events.get('focus')();
assert.equal(meta.content, portraitStage);
assert.equal(root.dataset.uiViewport, 'portrait');

window.visualViewport = { width: 195, scale: 2 };
events.get('resize')();
assert.equal(meta.content, portraitStage);
assert.equal(window.GtnExperimentalUi.layoutViewport().width, 540);
assert.equal(window.GtnExperimentalUi.layoutViewport().height, 1169);

window.visualViewport = { width: 780, scale: 1 };
events.get('resize')();
assert.match(meta.content, /^width=540, initial-scale=1.444444/);

portrait.matches = false;
window.visualViewport = { width: 840, scale: 1 };
events.get('orientationchange')();
assert.match(meta.content, /^width=1160, initial-scale=0.724138/);
assert.equal(root.dataset.uiViewport, 'landscape');

window.GtnExperimentalUi.syncAccount({ id: 1, role_type: 'none' });
assert.equal(meta.content, original);
assert.equal(root.dataset.uiViewport, undefined);
assert.equal(window.GtnExperimentalUi.layoutViewport(), null);
''',
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for viewport behavior")
def test_experimental_desktop_layout_keeps_its_dimensions_through_browser_zoom():
    subprocess.run(
        ["node", "-"], cwd=ROOT, check=True, text=True,
        input=r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const props = new Map();
const events = new Map();
const root = {
    dataset: {},
    style: {
        setProperty: (key, value) => props.set(key, value),
        getPropertyValue: key => props.get(key) || '',
        removeProperty: key => props.delete(key),
    },
    setAttribute(_, value) { this.dataset.uiShell = value; },
};
const media = { mediaText: '(max-width: 850px)' };
let value = 'min(100vw, 25dvh)';
const style = Object.assign(['width'], {
    getPropertyValue: () => value,
    getPropertyPriority: () => 'important',
    setProperty(name, next, priority) {
        assert.equal(name, 'width');
        assert.equal(priority, 'important');
        value = next;
    },
});
const document = {
    documentElement: root,
    head: { appendChild(element) { element.parentNode = this; } },
    styleSheets: [{ cssRules: [{ type: 4, media, conditionText: media.mediaText, cssRules: [{ style }] }] }],
    readyState: 'loading',
    currentScript: { src: 'http://localhost/static/js/experimental-ui.js?v=fixture' },
    querySelector: () => ({ content: 'width=device-width, initial-scale=0.7' }),
    querySelectorAll: () => [],
    getElementById: () => null,
    addEventListener() {},
    createElement: () => ({ setAttribute() {}, remove() { this.parentNode = null; } }),
};
let shell = 'experimental';
const window = {
    CSS: { supports: () => true },
    navigator: { userAgentData: { mobile: false }, maxTouchPoints: 5 },
    matchMedia: query => ({ matches: query === '(pointer: coarse)', addEventListener() {} }),
    addEventListener: (type, handler) => events.set(type, handler),
    GTNClientStorage: { create: () => ({ getItem: () => shell, setItem: (_, next) => { shell = next; } }) },
    screen: { width: 1440, height: 900 },
    outerWidth: 1100, innerWidth: 880, innerHeight: 608, devicePixelRatio: 1.875,
    visualViewport: { width: 880, height: 608, scale: 1 },
};
vm.runInNewContext(fs.readFileSync('static/js/experimental-ui.js', 'utf8'), { window, document, URL, CSSRule: { MEDIA_RULE: 4 } });
assert.equal(root.dataset.uiViewport, undefined);
assert.equal(props.get('--gtn-desktop-page-zoom'), '1.25');
assert.equal(media.mediaText, '(max-width: 680px)');
assert.equal(value, 'min(calc(100vw * var(--gtn-desktop-page-zoom)), calc(25dvh * var(--gtn-desktop-page-zoom)))');

window.devicePixelRatio = 2.25;
window.innerWidth = 733;
window.innerHeight = 507;
window.visualViewport = { width: 1100 / 1.5, height: 760 / 1.5, scale: 1 };
events.get('resize')();
assert.equal(props.get('--gtn-desktop-page-zoom'), '1.5');
assert.equal(media.mediaText, '(max-width: 566.66667px)');
assert.equal(window.GtnExperimentalUi.layoutViewport().width, 1100);
assert.equal(window.GtnExperimentalUi.layoutViewport().height, 760);

window.visualViewport = { width: 1100 / 3, height: 760 / 3, scale: 2 };
events.get('resize')();
assert.equal(window.GtnExperimentalUi.layoutViewport().width, 1100);
assert.equal(window.GtnExperimentalUi.layoutViewport().height, 760);

// A browser sidebar changes the content width without changing the window width.
window.innerWidth = 600;
window.visualViewport = { width: 600, height: 760 / 1.5, scale: 1 };
events.get('resize')();
assert.equal(window.GtnExperimentalUi.layoutViewport().width, 900);

window.devicePixelRatio = .75;
window.innerWidth = 1800;
window.innerHeight = 1520;
window.visualViewport = { width: 1800, height: 1520, scale: 1 };
events.get('resize')();
assert.equal(props.get('--gtn-desktop-page-zoom'), '0.5');
assert.equal(media.mediaText, '(max-width: 1700px)');
assert.equal(window.GtnExperimentalUi.layoutViewport().width, 900);
assert.equal(window.GtnExperimentalUi.layoutViewport().height, 760);

window.screen = { width: 1920, height: 1080 };
window.devicePixelRatio = .5;
events.get('resize')();
assert.equal(props.get('--gtn-desktop-page-zoom'), '0.5');
assert.equal(window.GtnExperimentalUi.layoutViewport().width, 900);

window.GtnExperimentalUi.syncAccount({ id: 1, role_type: 'none' });
assert.equal(window.GtnExperimentalUi.layoutViewport(), null);
assert.equal(props.has('--gtn-desktop-page-zoom'), false);
assert.equal(media.mediaText, '(max-width: 850px)');
assert.equal(value, 'min(100vw, 25dvh)');
''',
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for viewport behavior")
def test_experimental_mobile_stage_fits_the_visible_area_when_the_layout_viewport_is_larger():
    subprocess.run(
        ["node", "-"], cwd=ROOT, check=True, text=True,
        input=r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const changes = new Map();
const props = new Map();
const root = {
    dataset: {},
    style: {
        getPropertyValue: key => props.get(key),
        setProperty: (key, value) => props.set(key, value),
        removeProperty: key => props.delete(key),
    },
    setAttribute(_, value) { this.dataset.uiShell = value; },
    toggleAttribute() {},
};
const original = 'width=device-width, initial-scale=0.7, viewport-fit=cover';
const meta = { content: original };
const document = {
    documentElement: root, readyState: 'loading', styleSheets: [],
    head: { appendChild(element) { element.parentNode = this; } },
    currentScript: { src: 'http://localhost/static/js/experimental-ui.js' },
    createElement: () => ({ setAttribute() {}, remove() {} }),
    getElementById: () => null,
    querySelector: () => meta,
    querySelectorAll: () => [],
    addEventListener() {},
};
let setting = 'experimental';
const window = {
    navigator: { userAgentData: { mobile: true } },
    GTNClientStorage: { create: () => ({ getItem: () => setting, setItem: (_, value) => { setting = value; } }) },
    CSS: { supports: () => true },
    matchMedia: () => ({ matches: true, addEventListener() {} }),
    addEventListener() {},
    screen: { width: 400, height: 832 },
    innerWidth: 560, innerHeight: 780, devicePixelRatio: 2,
    visualViewport: {
        width: 400, height: 640, scale: 1,
        addEventListener: (name, callback) => changes.set(name, callback),
    },
};
vm.runInNewContext(fs.readFileSync('static/js/experimental-ui.js', 'utf8'), { document, window, URL });
assert.equal(meta.content, 'width=device-width, initial-scale=1, viewport-fit=cover');
const stage = () => ({ ...window.GtnExperimentalUi.layoutViewport() });
assert.deepEqual(stage(), { width: 540, height: 864, zoom: 1.35 });
assert.equal(props.get('--gtn-mobile-stage-height'), '864px');

Object.assign(window, { innerWidth: 1120, innerHeight: 1560 });
Object.assign(window.visualViewport, { width: 800, height: 1280 });
changes.get('resize')();
assert.deepEqual(stage(), { width: 540, height: 864, zoom: .675 });

Object.assign(window.visualViewport, { width: 400, height: 640, scale: 2 });
changes.get('resize')();
assert.deepEqual(stage(), { width: 540, height: 864, zoom: .675 });

// A browser zoom can also change the base page scale while keeping the physical view unchanged.
window.devicePixelRatio = 1;
changes.get('resize')();
assert.deepEqual(stage(), { width: 540, height: 864, zoom: 1.35 });

window.visualViewport.height = 600;
changes.get('resize')();
assert.equal(stage().height, 810);
window.GtnExperimentalUi.syncAccount({ id: 1, role_type: 'none' });
assert.equal(meta.content, original);
assert.equal(props.has('--gtn-mobile-stage-height'), false);
''',
    )
