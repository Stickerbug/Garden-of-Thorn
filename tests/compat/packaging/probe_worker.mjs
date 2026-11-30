// Execute the actual (unmodified) Worker source. Only module resolution and
// fetch are provided by this Node harness; all Pyodide assets are local files.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { registerHooks } from 'node:module';
import { join, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { SourceTextModule, SyntheticModule } from 'node:vm';

const [tree, archive, scenario, mode] = process.argv.slice(2);
assert([undefined, 'oracle-counter', 'shared-counter', 'oracle-turn-start', 'turn-start',
  'oracle-structure-batch3', 'structure-batch3', 'namespace-layout'].includes(mode));
const namespaceLayout = mode === 'namespace-layout';
const candidateBatch3 = mode === 'structure-batch3' || namespaceLayout;
const batch3 = candidateBatch3 || mode === 'oracle-structure-batch3';
const counter = mode !== undefined && scenario === 'official';
const turn = counter && (batch3 || ['oracle-turn-start', 'turn-start'].includes(mode));
const candidateTurn = candidateBatch3 || mode === 'turn-start';
const payload = await readFile(archive);
const vendor = join(tree, 'static', 'vendor', 'pyodide');
const worker = join(tree, 'static', 'js', 'solo-local-worker.js');
let fetchCount = 0;
globalThis.fetch = async (input, options) => {
  assert.equal(input, '/api/solo-local-runtime', 'only the synthetic ZIP resource is routable');
  assert.deepEqual(options, { credentials: 'same-origin' });
  fetchCount++;
  return new Response(payload, { status: 200, headers: { 'Content-Type': 'application/zip' } });
};

// Pyodide's Node-specific bootstrap imports the optional npm ws adapter.
// Browser Workers don't use this adapter; fail closed if the offline probe
// attempts to construct a socket instead of resolving an installed package.
const offlineWs = 'export class WebSocket { constructor() { throw new Error("offline Worker: socket forbidden"); } } export default WebSocket;';
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === 'ws') return { url: 'data:text/javascript,' + encodeURIComponent(offlineWs), shortCircuit: true };
    return nextResolve(specifier, context);
  }
});

let interpreter;
const { loadPyodide } = await import(pathToFileURL(join(vendor, 'pyodide.esm.js')));
const link = new SyntheticModule(['loadPyodide'], function () {
  this.setExport('loadPyodide', async (options) => {
    assert.deepEqual(options, { indexURL: '/static/vendor/pyodide/' });
    interpreter = await loadPyodide({ indexURL: vendor + sep, packageBaseUrl: vendor + sep });
    interpreter.runPython([
      'import sys',
      'def offline_audit(event, args):',
      '    if event.startswith(("socket.", "sqlite3.", "subprocess.")) or event == "os.system":',
      '        raise PermissionError("offline Worker test: " + event)',
      'sys.addaudithook(offline_audit)',
    ].join('\n'));
    return interpreter;
  });
});
const module = new SourceTextModule(await readFile(worker, 'utf8'), { identifier: worker });
await module.link((specifier) => {
  assert.equal(specifier, '/static/vendor/pyodide/pyodide.esm.js');
  return link;
});
const notices = [];
const pending = new Map();
globalThis.self = {
  postMessage(message) {
    if (message.id == null) { notices.push(message); return; }
    const { resolve, reject } = pending.get(message.id);
    pending.delete(message.id);
    if (message.type === 'error') reject(new Error(message.stack || message.message));
    else resolve(message);
  }
};
await module.evaluate();
function send(id, type, rest = {}) {
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    self.onmessage({ data: { id, type, ...rest } });
  });
}
// A bounded timer handles a broken Worker which posts no terminal message.
let timer;
try {
  await Promise.race([
    (async () => {
      const boot = await send(1, 'boot');
      assert.equal(boot.type, 'boot_result');
      assert.equal(boot.result.success, true);
      const init = await send(2, 'initialize', { config: {} });
      assert.equal(init.type, 'initialize_result');
      assert.equal(init.result.success, true);
      interpreter.runPython('import random; random.seed(42)');
      interpreter.globals.set('probe_source', await readFile(new URL('./probe_runtime.py', import.meta.url), 'utf8'));
      interpreter.globals.set('probe_scenario', scenario);
      interpreter.globals.set('probe_init', JSON.stringify(init.result));
      interpreter.globals.set('probe_counter', counter);
      interpreter.globals.set('probe_expect_counter', mode === 'shared-counter' || candidateTurn);
      interpreter.globals.set('probe_expect_turn_start', candidateTurn);
      interpreter.globals.set('probe_expect_batch3', candidateBatch3);
      interpreter.globals.set('probe_namespace_layout', namespaceLayout);
      interpreter.runPython([
        'import json, sys',
        'probe = {"__name__": "packaging_probe"}',
        'exec(probe_source, probe)',
      ].join('\n'));
      const toPayload = (expr) => JSON.parse(interpreter.runPython('json.dumps(' + expr + ')'));
      const actionReplies = [];
      const act = async (id, eventName, payload) => {
        const msg = await send(id, 'action', { eventName, payload });
        assert.equal(msg.type, 'action_result');
        if (batch3) {
          assert.deepEqual(Object.keys(msg).sort(), ['id', 'result', 'type']);
          assert.equal(msg.id, id);
          // Each result body is retained unchanged apart from the validated random match key.
          actionReplies.push({ id: msg.id, type: msg.type, eventName, payload });
        }
        return msg;
      };
      const action = await act(3, 'solo_start', toPayload('probe["deck"](probe_scenario, counter=probe_counter)'));
      assert.equal(action.type, 'action_result');
      assert.equal(fetchCount, 1);
      const stages = notices.map(({ stage, type }) => stage || type);
      assert.deepEqual(stages, ['python', 'bundle', 'bundle_response', 'bundle_buffer',
        'bundle_unpack', 'bundle_import', 'ready']);
      assert.equal(notices[3].bytes, payload.length);
      interpreter.globals.set('probe_action', JSON.stringify(action.result));
      interpreter.runPython([
        'started = json.loads(probe_action)',
        'receipt = {**probe["registration"](probe_scenario, json.loads(probe_init)),',
        '           "python": list(sys.version_info[:3]),',
        '           "start_event_names": probe["event_names"](started)}',
      ].join('\n'));
      if (counter) {
        const played = await act(4, 'solo_play_card', toPayload('probe["counter_play"](started)'));
        interpreter.globals.set('probe_played', JSON.stringify(played.result));
        interpreter.runPython('played = json.loads(probe_played)');
        const responsePayload = toPayload('probe["counter_response"](played)');
        interpreter.runPython('finish_response = probe["observe_response"](probe_expect_counter, namespace_layout=probe_namespace_layout)');
        const response = await act(5, 'solo_response', responsePayload);
        interpreter.globals.set('probe_response', JSON.stringify(response.result));
        interpreter.runPython('receipt["counter_abi"] = finish_response(); resolved = json.loads(probe_response)');
        if (turn) {
          interpreter.runPython('turns, abis = [], []');
          for (const id of [6, 7]) {
            interpreter.runPython('finish_turn = probe["observe_turn_start"](probe_expect_turn_start, namespace_layout=probe_namespace_layout)');
            const ended = await act(id, 'solo_end_turn', {});
            interpreter.globals.set('probe_ended', JSON.stringify(ended.result));
            interpreter.runPython('abis.append(finish_turn()); turns.append(json.loads(probe_ended))');
          }
          if (batch3) {
            const attack = await act(8, 'solo_play_card', toPayload('probe["next_attack_play"](turns[-1])'));
            interpreter.globals.set('probe_attack', JSON.stringify(attack.result));
            interpreter.runPython([
              'attack = json.loads(probe_attack)',
              'probe["counter_response"](attack, round_num=2)',
              'finish_attack = probe["observe_attack"](probe_expect_batch3, namespace_layout=probe_namespace_layout)',
            ].join('\n'));
            const hit = await act(9, 'solo_response', { card_instance_id: null });
            interpreter.globals.set('probe_hit', JSON.stringify(hit.result));
            interpreter.runPython([
              'receipt["attack_abi"] = finish_attack()',
              'receipt["attack"] = probe["attack_receipt"](turns[-1], attack, json.loads(probe_hit))',
            ].join('\n'));
          }
          interpreter.runPython([
            'receipt["turn_start"] = probe["turn_start_receipt"](resolved, *turns)',
            'receipt["turn_start_abi"] = abis',
          ].join('\n'));
        }
        interpreter.runPython('receipt["counter"] = probe["counter_receipt"](started, played, resolved)');
        assert.equal(fetchCount, 1);
      }
      if (batch3) {
        interpreter.runPython('receipt["catalog_abi"] = probe["atomic_catalog_receipt"](probe_expect_batch3, namespace_layout=probe_namespace_layout)');
        if (!counter) {
          interpreter.runPython('receipt["synthetic_start"] = probe["synthetic_start_receipt"](started)');
        }
        const warmBoot = await send(10, 'boot');
        assert.deepEqual(boot, { id: 1, type: 'boot_result', result: { success: true } });
        assert.deepEqual(warmBoot, { ...boot, id: 10 });
        assert.equal(fetchCount, 1);
        assert.deepEqual(notices.map(n => n.stage || n.type), stages);
        interpreter.globals.set('probe_control', JSON.stringify({ boot, initialize: init, warm_boot: warmBoot,
          notices, action_replies: actionReplies }));
        interpreter.runPython('receipt["worker_control"] = json.loads(probe_control)');
      }
      interpreter.runPython('receipt["text_moderation"] = probe["text_moderation_receipt"](namespace_layout=probe_namespace_layout)');
      const result = interpreter.runPython('json.dumps(receipt, ensure_ascii=False)');
      console.log('GTN_PACKAGING_RESULT=' + result);
    })(),
    new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Worker smoke timed out')), 90_000); }),
  ]);
} finally {
  clearTimeout(timer);
}
