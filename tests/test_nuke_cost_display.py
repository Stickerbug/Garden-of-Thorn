from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
GAME_JS = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is required to evaluate the display helpers')
def test_multiplayer_nuke_displays_x_without_changing_numeric_cost_logic():
    start = GAME_JS.index('function getCardLocalIds(')
    end = GAME_JS.index('function getFlagLabel(', start)
    checks = """
const assert = require('node:assert/strict');
for (const id of ['Nuke', 'arctic:nuke']) {
    const card = { def_id: id };
    assert.equal(getCardDisplayCostELabel(card, {}, 4), 'X');
    assert.equal(getCardDisplayCostELabel(card, {}, 4, getCardLocalIds(card, {})), 'X');
}
assert.equal(getCardDisplayCostELabel({ def_id: 'void:void' }, {}, 4), '?');
assert.equal(getCardDisplayCostELabel({ def_id: 'Normal' }, {}, 4), 4);
"""
    result = subprocess.run(['node', '-'], input=GAME_JS[start:end] + checks,
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr

    assert 'const displayCostE = getCardDisplayCostELabel(cardDict, cardDef, totalE, localIds);' in GAME_JS
    assert 'const displayCostE = getCardDisplayCostELabel(cardDict, cardDef, costs.totalE, localIds);' in GAME_JS
    assert 'getCardDisplayCostELabel({ def_id: defId }, cd, cd.cost_e)' in GAME_JS
    assert 'const { totalE, totalM } = getCardDisplayCosts(cardDict, cardDef, you);' in GAME_JS
