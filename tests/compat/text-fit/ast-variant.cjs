// Test-only: emit one in-memory variant of the pinned script; never rewrite the checkout.
'use strict';
const {readFileSync} = require('node:fs');
const {createHash} = require('node:crypto');
const assert = require('node:assert/strict');
// Bundled with the already-installed Playwright Node driver; no package install or fetch.
const {parse} = require('internal/deps/acorn/acorn/dist/acorn');
const [, , path, mode] = process.argv;
assert(path && ['--emit', '--check'].includes(mode));
const bytes = readFileSync(path);
const digest = createHash('sha256').update(bytes).digest('hex');
assert.equal(digest, 'e7b636972ca988c01f84b6d4f7633528fce1815fa3d5b78cd6a05905219113d3', 'Unknown frozen game.js');
const source = bytes.toString('utf8');
const options = {ecmaVersion: 'latest', sourceType: 'script'};
const tree = parse(source, options);
function unique(nodes, test) {
  const matches = nodes.filter(test);
  assert.equal(matches.length, 1);
  return matches[0];
}
const text = (node) => source.slice(node.start, node.end);
const exact = (nodes, expected) => unique(nodes, node => text(node) === expected);
const declaration = (name) => unique(tree.body, n => n.type === 'FunctionDeclaration' && n.id.name === name);
const fit = declaration('fitCardEffectText');
const statements = fit.body.body;
const initWrite = exact(statements, "cardEl.dataset.effectFitScale = '1';");
const loop = unique(statements, n => n.type === 'ForStatement');
const pass = loop.body.body;
const firstStyle = exact(pass, 'effectEl.style.fontSize = `${baseFontSize * scale}px`;');
const endWrite = exact(pass, 'cardEl.dataset.effectFitScale = scale.toFixed(3);');
assert.equal(pass.indexOf(endWrite) - pass.indexOf(firstStyle), 5);
const schedule = declaration('scheduleCardEffectFit');
const raf = unique(schedule.body.body, n => n.type === 'ExpressionStatement' &&
  n.expression.type === 'AssignmentExpression' && n.expression.right.type === 'CallExpression' &&
  n.expression.right.callee.name === 'requestAnimationFrame');
const callback = raf.expression.right.arguments[0];
assert.equal(callback.type, 'ArrowFunctionExpression');
const statementsInFrame = callback.body.body;
const dispatch = exact(statementsInFrame, 'cards.forEach(fitCardEffectText);');
const skin = exact(statementsInFrame, 'cards.forEach(applySkinTextContrast);');
assert.equal(statementsInFrame.indexOf(skin), statementsInFrame.indexOf(dispatch) + 1);

let clone = text(fit);
const edits = [
  [fit.start, fit.id.end, 'function* __gtnTextFitSteps'],
  [initWrite.end, initWrite.end, "\n    yield 'reset';"],
  [firstStyle.start, firstStyle.start, "yield 'read';\n        "],
  [endWrite.end, endWrite.end, "\n        yield 'write';"],
];
for (const [start, end, replacement] of edits.reverse()) {
  clone = clone.slice(0, start - fit.start) + replacement + clone.slice(end - fit.start);
}
const replacement = 'if (window.GtnTextFitProbe) {' +
  ' window.GtnTextFitProbe.dispatch(cards, fitCardEffectText, __gtnTextFitSteps);' +
  ' } else { cards.forEach(fitCardEffectText); }';
const variant = source.slice(0, dispatch.start) + replacement + source.slice(dispatch.end) + '\n' + clone + '\n';
parse(variant, options);
if (mode === '--emit') process.stdout.write(variant);
else console.log('Pinned game.js parsed; original fitter retained; one rAF dispatch and three generator boundaries checked.');
