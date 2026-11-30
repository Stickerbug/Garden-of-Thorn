const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const adapter = readFileSync(join(__dirname, 'capability-init.js'), 'utf8');
const detector = readFileSync(join(__dirname, '../../../../GTN-audit-source/static/js/card_compat.js'), 'utf8');
const plain = value => JSON.parse(JSON.stringify(value));

// This small double only tests the hook and actual script's decisions, not browser layout.
function harness() {
  class DOMRect {
    constructor(x, y, width, height) { Object.assign(this, {x, y, left: x, top: y, width, height}); }
  }
  class Element {
    constructor(tag, rect = new DOMRect(12, 5, 40, 20)) {
      this.tagName = tag.toUpperCase();
      this.nodeType = 1;
      this.children = [];
      this.style = {};
      this.attributes = new Map();
      this.classList = new Set();
      this.rect = rect;
      let cssText = '';
      Object.defineProperty(this.style, 'cssText', {get: () => cssText, set(css) {
        cssText = css;
        for (const entry of css.split(';').filter(Boolean)) {
          const [property, value] = entry.split(':');
          this[property.replace(/-([a-z])/g, (_match, char) => char.toUpperCase())] = value;
        }
      }});
    }
    get childElementCount() { return this.children.length; }
    getBoundingClientRect() { return this.rect; }
    matches() { return false; }
    querySelectorAll() { return []; }
    setAttribute(key, value) { this.attributes.set(key, value); }
    getAttribute(key) { return this.attributes.get(key); }
    appendChild(node) { this.children.push(node); node.parentElement = this; }
    removeChild(node) { this.children.splice(this.children.indexOf(node), 1); node.parentElement = null; }
  }
  const nativeCss = {
    supports(...args) {
      assert.equal(this, nativeCss);
      return args[0] !== 'unrelated';
    },
  };
  let created = 0;
  const sandbox = {CSS: nativeCss, Element, DOMRect, setInterval() {}, addEventListener() {},
    document: {readyState: 'complete', documentElement: new Element('html'), body: new Element('body'),
      createElement(tag) {
        const index = created++;
        return new Element(tag, index === 0 ? new DOMRect(-10000, 0, 100, 20)
          : index === 3 ? new DOMRect(-9955, 5, 10, 10) : undefined);
      }}};
  sandbox.window = sandbox;
  const context = vm.createContext(sandbox);
  return {context, sandbox, originalSupports: nativeCss.supports, originalRect: Element.prototype.getBoundingClientRect};
}

for (const cqiMissing of [false, true]) {
  for (const flexBroken of [false, true]) {
    test('real detector independent inputs: cqiMissing=' + cqiMissing + ', flexBroken=' + flexBroken, () => {
      const {context, sandbox, originalSupports, originalRect} = harness();
      vm.runInContext(adapter.trim() + '(' + JSON.stringify({cqiMissing, flexBroken}) + ');', context);
      const decoy = new sandbox.Element('span');
      sandbox.document.body.appendChild(decoy);
      assert.equal(decoy.getBoundingClientRect(), decoy.rect);
      assert.equal(sandbox.CSS.supports('unrelated', '1cqi'), false);
      assert.equal(sandbox.CSS.supports('width:1cqi'), true);
      vm.runInContext(detector, context);
      const {active, containerUnits, flexCenter} = sandbox.GTNCardCompatibility;
      assert.deepEqual([active, containerUnits, flexCenter], [cqiMissing || flexBroken, !cqiMissing, !flexBroken]);
      assert.deepEqual([...sandbox.document.documentElement.classList], [
        ...(active ? ['gtn-card-layout-legacy'] : []), ...(flexBroken ? ['gtn-card-flex-legacy'] : []),
      ]);
      const trace = plain(sandbox.GTNCapabilityProbeRestore());
      assert.deepEqual(trace, {queries: [
        {args: ['container-type', 'inline-size'], native: true, observed: true},
        {args: ['width', '1cqi'], native: true, observed: !cqiMissing},
      ], flex: [{host: [-10000, 0, 100, 20], native: [-9955, 5, 10, 10],
        observed: [-9955 + (flexBroken ? 8 : 0), 5, 10, 10]}], restored: true});
      assert.equal(sandbox.CSS.supports, originalSupports);
      assert.equal(sandbox.Element.prototype.getBoundingClientRect, originalRect);
      assert.equal(sandbox.CSS.supports('width', '1cqi'), true);
      assert.equal(sandbox.document.body.children.length, 1);
      assert.equal(sandbox.document.body.children[0], decoy);
      assert.equal(sandbox.GTNCapabilityProbeRestore, undefined);
    });
  }
}
