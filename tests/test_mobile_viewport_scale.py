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
