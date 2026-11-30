'use strict';

const { createHash } = require('node:crypto');
const { copyFileSync, readFileSync } = require('node:fs');
const { join } = require('node:path');

const generated = join(__dirname, 'dist', 'maintenance-banner.js');
const served = join(__dirname, '..', 'static', 'js', 'maintenance-banner.js');
const args = process.argv.slice(2);
if (args.length === 1 && args[0] === '--update') {
    copyFileSync(generated, served);
} else if (args.length !== 0) {
    throw new Error('Usage: node static-artifact.cjs [--update]');
}

const expected = readFileSync(generated);
if (!expected.equals(readFileSync(served))) {
    throw new Error('Static artifact differs from the TypeScript build; run pnpm run update:static and review the diff.');
}
console.log('maintenance-banner.js sha256: ' + createHash('sha256').update(expected).digest('hex'));
