'use strict';

// Verification only, pinned local Node 24; never used by the build or game.
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const acorn = require('internal/deps/acorn/acorn/dist/acorn');
const repo = resolve(__dirname, '../../..');
for (const root of [resolve(repo, '../GTN-audit-source'), repo]) {
    const source = readFileSync(resolve(root, 'static/js/maintenance-banner.js'), 'utf8');
    const ast = acorn.parse(source, { ecmaVersion: 5, sourceType: 'script' });
    const [statement] = ast.body;
    const call = statement?.expression;
    if (ast.body.length !== 1 || call?.type !== 'CallExpression' ||
        call.callee.type !== 'FunctionExpression' || call.callee.body.body[0]?.directive !== 'use strict') {
        throw new Error('Expected a classic ES5 IIFE with its own strict pragma');
    }
    console.log(root + ': classic ES5 IIFE (Acorn ' + acorn.version + ')');
}
