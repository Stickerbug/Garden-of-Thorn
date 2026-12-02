from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
GAME_JS = (ROOT / "static" / "js" / "game.js").read_text(encoding="utf-8")


def test_computed_icon_amounts_use_the_final_unit_color():
    assert "function matchComputedCardTextToken(value)" in GAME_JS
    assert "等同于(?:(?![，；。！？\\\\r\\\\n]).)+?的" in GAME_JS
    assert "向上取整|向下取整" in GAME_JS
    assert "层数|数量|数值|消耗|回复量" in GAME_JS
    assert "等量|对应|回复量" in GAME_JS
    assert "不少于|不超过|至多|至少" in GAME_JS
    assert "特殊效果超出初始值的层数总和一半的" in GAME_JS
    assert "renderComputedCardTextTokenHtml(computedToken)" in GAME_JS


def test_computed_tokens_render_nested_icons_without_exposing_markers():
    assert "function renderComputedCardTextTokenContent(value)" in GAME_JS
    assert r"/\[\[icon:([a-zA-Z0-9_:-]+)\]\]/gi" in GAME_JS
    assert "renderInlineIconHtml(match[1], match[1])" in GAME_JS


def test_computed_status_amounts_color_the_whole_phrase():
    assert "的易损层数" in GAME_JS
    assert "cls: 'status-fragile'" in GAME_JS
    assert "的护盾" in GAME_JS
    assert "cls: 'status-shield'" in GAME_JS


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is required for the card lookup')
def test_card_lookup_keeps_resource_precedence_and_first_matching_alias():
    start = GAME_JS.index('const cardCatalogueLookups =')
    end = GAME_JS.index('function localizedCardTypeFromCn(', start)
    probe = """
const assert = require('node:assert/strict');
const getCardName = card => card.name_en;
let CARD_DEFS = {
    first: {name_en: ' Shared ', name_i18n: {fr: 'fixture:alias'}},
    second: {name_en: 'Shared', resource_id: 'fixture:alias'},
    'fixture:direct': {name_en: 'Direct', v2_resource: {id: 'fixture:alias'}},
};
assert.equal(findCardDefIdByAnyName('Shared'), 'first');
assert.equal(localizedCardNameFromAny('Shared'), 'Shared');
assert.equal(findCardDefIdByAnyName('fixture:alias'), 'second');
assert.equal(findCardDefIdByAnyName('fixture:direct'), 'fixture:direct');
CARD_DEFS = {replacement: {name_en: 'Shared'}};
assert.equal(findCardDefIdByAnyName('Shared'), 'replacement');
assert.equal(findCardDefIdByAnyName('fixture:alias'), null);
"""
    result = subprocess.run(['node', '-'], input=GAME_JS[start:end] + probe,
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
