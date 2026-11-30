// Derive the legal HTTP save input from the pinned browser physics, with no browser.
// Usage: node suika-vector.mjs /absolute/path/to/GTN-audit-source
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const source = resolve(process.argv[2] ?? 'GTN-audit-source');
const require = createRequire(import.meta.url);
const Matter = require(resolve(source, 'static/vendor/matter.min.js'));
const core = await import(pathToFileURL(resolve(source, 'static/js/suika_core.js')).href);
const seed = 987654321;
const positions = [300, 280, 340, 250, 320, 300, 310, 260, 380, 325, 275, 290, 350, 305, 300, 330, 365, 315, 287, 303, 330, 285, 358, 315];
const game = new core.SuikaGame(Matter, { seed });
const parts = [];
for (const [index, x] of positions.entries()) {
  game.seekTo(index * 1600);
  if (!game.drop(x).ok) throw new Error('fixture stops before game over');
  game.seekTo(index * 1600 + 1500);
  if ([7, 15, 23].includes(index)) {
    const { score, maxTierSeen, gameOver, dropLog, rulesVersion } = game.snapshot();
    parts.push({ score, best: maxTierSeen, gameOver, drops: dropLog, browserRules: rulesVersion });
  }
}
console.log(JSON.stringify({ seed, parts }, null, 2));
