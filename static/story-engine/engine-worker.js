/* Pyodide story engine worker.
 *
 * Runs the exact same Python modules the server uses so a browser checkpoint
 * and a server replay produce the same digest. Classic worker on purpose:
 * ``python -m http.server`` serves .mjs as octet-stream, so module imports of
 * pyodide.mjs are rejected by the browser; pyodide.js exposes loadPyodide()
 * through importScripts() instead.
 */

const PYODIDE_URL = '/static/pyodide/';
const RULES_URL = '/api/story/engine.zip';

const REPLAY_SCRIPT = `
import json, time
from gtn.rules import story_verify
from gtn.rules.story_engine import apply_story_action
from gtn.rules.story_mode import build_initial_story_state, story_content_version_for_state

def replay_for_worker(raw):
    payload = json.loads(raw)
    started = time.perf_counter()
    state = build_initial_story_state(
        payload['seed'],
        character_id=payload['character_id'],
        card_rules_version=payload.get('card_rules_version'),
    )
    state['event_bank'] = int(payload.get('event_bank') or 0)
    for action in payload['actions']:
        state, _events = apply_story_action(state, action['type'], action.get('payload') or {}, payload['seed'])
    return json.dumps({
        'digest': story_verify.state_digest(json.loads(json.dumps(state, ensure_ascii=False))),
        'ms': round((time.perf_counter() - started) * 1000, 1),
        'floor': state.get('current_floor'),
        'phase': state.get('phase'),
        'rng_counter': state.get('rng_counter'),
    }, ensure_ascii=False)
`;

const APPLY_SCRIPT = `
import json
from gtn.rules import story_verify
from gtn.rules.story_engine import apply_story_action
from gtn.rules.story_mode import story_content_version_for_state

def step_in_worker(raw):
    payload = json.loads(raw)
    state = payload['state']
    if story_content_version_for_state(state) != state.get('content_version'):
        raise ValueError('STORY_CONTENT_VERSION_OLD')
    new_state, events = apply_story_action(
        state,
        payload['action_type'],
        payload.get('payload') or {},
        payload['seed'],
    )
    projected = json.loads(json.dumps(new_state, ensure_ascii=False))
    return json.dumps({
        'state': projected,
        'events': list(events or []),
        'digest': story_verify.state_digest(projected),
        'phase': new_state.get('phase'),
        'floor': new_state.get('current_floor'),
    }, ensure_ascii=False)
`;

let pyodideReady = null;

async function boot() {
  const started = performance.now();
  importScripts(PYODIDE_URL + 'pyodide.js');
  const pyodide = await loadPyodide({ indexURL: PYODIDE_URL });
  const bootMs = Math.round(performance.now() - started);
  const response = await fetch(RULES_URL, { cache: 'no-cache' });
  if (!response.ok) throw new Error('story rules unavailable: ' + response.status);
  pyodide.FS.writeFile('/story-rules.zip', new Uint8Array(await response.arrayBuffer()));
  const engineDigest = pyodide.runPython(
    "import hashlib, sys\nsys.path.insert(0, '/story-rules.zip')\n"
    + "with open('/story-rules.zip', 'rb') as archive:\n    engine_digest = hashlib.sha256(archive.read()).hexdigest()\n"
    + "engine_digest"
  );
  pyodide.runPython(REPLAY_SCRIPT);
  pyodide.runPython(APPLY_SCRIPT);
  return { pyodide, bootMs, engineDigest };
}

async function step(request) {
  const ready = pyodideReady || (pyodideReady = boot());
  const { pyodide, bootMs } = await ready;
  pyodide.globals.set('payload_json', JSON.stringify(request));
  const started = performance.now();
  const raw = pyodide.runPython('step_in_worker(payload_json)');
  const parsed = JSON.parse(raw);
  parsed.bootMs = bootMs;
  parsed.ms = Math.round(performance.now() - started);
  return parsed;
}

async function replay(request) {
  const ready = pyodideReady || (pyodideReady = boot());
  const { pyodide, bootMs } = await ready;
  pyodide.globals.set('payload_json', JSON.stringify(request));
  const started = performance.now();
  const raw = pyodide.runPython('replay_for_worker(payload_json)');
  const totalMs = Math.round(performance.now() - started);
  const parsed = JSON.parse(raw);
  parsed.bootMs = bootMs;
  parsed.totalMs = totalMs;
  return parsed;
}

self.onmessage = async (event) => {
  const message = event.data || {};
  try {
    if (message.type === 'boot') {
      const ready = pyodideReady || (pyodideReady = boot());
      const { bootMs, engineDigest } = await ready;
      self.postMessage({ type: 'ready', id: message.id, bootMs, engineDigest });
      return;
    }
    if (message.type === 'step') {
      const result = await step(message.payload);
      self.postMessage({ type: 'result', id: message.id, result });
      return;
    }
    if (message.type === 'run') {
      const result = await replay(message.payload);
      self.postMessage({ type: 'result', id: message.id, result });
      return;
    }
    self.postMessage({ type: 'error', message: 'unknown message type' });
  } catch (error) {
    self.postMessage({ type: 'error', id: message.id, message: String((error && error.stack) || error) });
  }
};
