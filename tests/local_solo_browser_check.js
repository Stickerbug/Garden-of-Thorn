/* Verify server-backed training in a real browser against an isolated loopback GTN host. */
const fs = require('fs');
const path = require('path');
const os = require('os');
const { spawn, spawnSync } = require('child_process');

const base = new URL(process.argv[2] || 'http://127.0.0.1:5127');
if (base.protocol !== 'http:' || base.hostname !== '127.0.0.1') {
  throw new Error('Training browser test only accepts a local fixture at 127.0.0.1.');
}
const browserBinary = process.env.GTN_TEST_BROWSER || (process.platform === 'win32'
  ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
  : '/usr/bin/chromium');
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'gtn-training-browser-'));
const browser = spawn(browserBinary, [
  '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run',
  '--no-default-browser-check', '--disable-background-networking',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
  '--disable-quic', '--remote-debugging-pipe', `--user-data-dir=${profile}`,
  ...(process.getuid?.() === 0 ? ['--no-sandbox'] : []),
  '--window-size=1440,1000', 'about:blank',
], { stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'], windowsHide: true });

let nextId = 0;
let inbound = '';
let sessionId = '';
const pending = new Map();
const eventWaiters = new Set();
const errors = [];
const requested = new Set();
let encodedBytes = 0;
let finishedRequests = 0;

let expectedGeneric404s = 0;
function expectedNoise(message) {
  const text = String(message || '');
  // Account endpoints return 401 for anonymous training; the legacy skin asset is optional.
  if (text.includes('status of 404') && expectedGeneric404s > 0) {
    expectedGeneric404s -= 1;
    return true;
  }
  return text.includes('status of 401') || text.includes('net::ERR_INTERNET_DISCONNECTED') || text.includes('net::ERR_NETWORK_CHANGED') || text.includes('%E5%88%9D%E5%A7%8B.svg');
}
function recordError(message) {
  if (!expectedNoise(message)) errors.push(String(message));
}
function expectedResponse(response) {
  const knownAsset404 = response.status === 404 && response.url.includes('%E5%88%9D%E5%A7%8B.svg');
  if (knownAsset404) expectedGeneric404s += 1;
  return response.status === 401 || knownAsset404;
}

browser.stderr.on('data', () => {});
browser.stdio[4].on('data', chunk => {
  inbound += chunk.toString('utf8');
  let boundary;
  while ((boundary = inbound.indexOf('\0')) >= 0) {
    const raw = inbound.slice(0, boundary);
    inbound = inbound.slice(boundary + 1);
    if (!raw) continue;
    const message = JSON.parse(raw);
    if (message.id) {
      const request = pending.get(message.id);
      if (!request) continue;
      pending.delete(message.id);
      clearTimeout(request.timer);
      if (message.error) request.reject(new Error(`${request.method}: ${message.error.message}`));
      else request.resolve(message.result || {});
      continue;
    }
    for (const waiter of [...eventWaiters]) {
      if (waiter.method === message.method && (!waiter.sessionId || waiter.sessionId === message.sessionId)) {
        eventWaiters.delete(waiter);
        clearTimeout(waiter.timer);
        waiter.resolve(message.params || {});
      }
    }
    if (message.sessionId && message.sessionId !== sessionId) continue;
    if (message.method === 'Runtime.exceptionThrown') {
      recordError(message.params?.exceptionDetails?.exception?.description || message.params?.exceptionDetails?.text || '页面脚本异常');
    } else if (message.method === 'Runtime.consoleAPICalled' && message.params?.type === 'error') {
      recordError((message.params.args || []).map(arg => arg.value || arg.description || '').join(' '));
    } else if (message.method === 'Log.entryAdded' && message.params?.entry?.level === 'error') {
      recordError(message.params.entry.text);
    } else if (message.method === 'Network.requestWillBeSent') {
      requested.add(message.params.request.url);
    } else if (message.method === 'Network.webSocketCreated') {
      requested.add(message.params.url);
    } else if (message.method === 'Network.responseReceived') {
      const response = message.params?.response;
      if (response) {
        if (response.status >= 400 && !expectedResponse(response)) recordError(`HTTP ${response.status}: ${response.url}`);
      }
    } else if (message.method === 'Network.loadingFailed' && !message.params?.canceled) {
      recordError(`资源加载失败: ${message.params?.errorText || 'unknown'}`);
    } else if (message.method === 'Network.loadingFinished') {
      encodedBytes += Number(message.params?.encodedDataLength || 0);
      finishedRequests += 1;
    }
  }
});
browser.once('exit', code => {
  for (const request of pending.values()) {
    clearTimeout(request.timer);
    request.reject(new Error(`浏览器提前退出 (${code})`));
  }
  pending.clear();
});

function send(method, params = {}, withSession = true) {
  const id = ++nextId;
  const message = { id, method, params };
  if (withSession && sessionId) message.sessionId = sessionId;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`${method} 验证超时`));
    }, 180000);
    pending.set(id, { resolve, reject, timer, method });
    browser.stdio[3].write(`${JSON.stringify(message)}\0`);
  });
}
function waitEvent(method, timeout = 180000) {
  return new Promise((resolve, reject) => {
    const waiter = { method, sessionId, resolve };
    waiter.timer = setTimeout(() => {
      eventWaiters.delete(waiter);
      reject(new Error(`${method} 等待超时`));
    }, timeout);
    eventWaiters.add(waiter);
  });
}
async function evaluate(expression) {
  const result = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result?.value;
}
function assert(value, message) {
  if (!value) throw new Error(message);
  console.log(`PASS ${message}`);
}
async function navigate(url) {
  const loaded = waitEvent('Page.loadEventFired');
  await send('Page.navigate', { url });
  await loaded;
  await evaluate(`Promise.all([...document.images].map(img => img.complete ? Promise.resolve() : new Promise(resolve => { img.addEventListener('load', resolve, { once: true }); img.addEventListener('error', resolve, { once: true }); }))).then(() => true)`);
}
async function waitFor(expression, timeoutMs = 45000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const value = await evaluate(expression);
    if (value) return value;
    await new Promise(resolve => setTimeout(resolve, 120));
  }
  throw new Error(`等待条件超时：${expression}`);
}

async function count(event, direction = 'in') {
  return evaluate(`window.__trainingWire.filter(row => row.event === ${JSON.stringify(event)} && row.direction === ${JSON.stringify(direction)}).length`);
}

async function waitForEvent(event, previous) {
  await waitFor(`window.__trainingWire.filter(row => row.event === ${JSON.stringify(event)} && row.direction === 'in').length > ${previous}`);
}

async function socketAction(event, payload = '{}') {
  await evaluate(`new Promise((resolve, reject) => {
    socket.timeout(6000).emit(${JSON.stringify(event)}, ${payload}, error => {
      if (error) reject(error);
      else resolve();
    });
  })`);
}

async function stateAction(event, payload) {
  const previous = await count('solo_state');
  const errorsBefore = await count('server_error') + await count('soft_reject');
  await socketAction(event, payload);
  if (await count('solo_state') === previous) {
    const error = await evaluate(`window.__trainingWire.filter(row => row.event === 'server_error' || row.event === 'soft_reject').slice(${errorsBefore}).at(-1)?.data`);
    throw new Error(`训练操作 ${event} 未返回新状态: ${JSON.stringify(error)}`);
  }
}

async function run() {
  const created = await send('Target.createTarget', { url: 'about:blank' }, false);
  const attached = await send('Target.attachToTarget', { targetId: created.targetId, flatten: true }, false);
  sessionId = attached.sessionId;
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Log.enable');
  await send('Network.enable');
  await send('Network.setBypassServiceWorker', { bypass: true });
  await send('Page.addScriptToEvaluateOnNewDocument', {
    source: `localStorage.setItem('gtn_seen_intro', '1');`,
  });
  await navigate(base.origin + '/');
  await waitFor(`typeof startSoloTraining === 'function' && typeof io === 'function'`);
  await evaluate(`(() => {
    window.__trainingWire = [];
    const connect = window.io;
    const events = new Set(['login', 'login_ok', 'game_phase', 'request_game_state', 'predict_hand', 'play_predictions', 'server_error', 'soft_reject',
      'draft_state', 'event_select', 'event_reveal', 'mulligan_state']);
    const record = (direction, event, data) => {
      if (!events.has(event) && !event.startsWith('solo_')) return;
      // Do not add the login payload or account data to test diagnostics.
      window.__trainingWire.push({ direction, event, data: event === 'login' || event === 'login_ok' ? null : data });
    };
    window.io = (...args) => {
      const connection = connect(...args);
      connection.onAny((name, data) => record('in', name, data));
      connection.onAnyOutgoing((name, data) => record('out', name, data));
      return connection;
    };
    const deck = Array(15).fill('Basic');
    localStorage.setItem('gtn_solo_decks', JSON.stringify({ deck0: deck, deck1: deck, event0: 7, sub0: { stale: true } }));
    $('btn-solo-training').click();
    return true;
  })()`);
  await waitFor(`activeViewId === 'view-solo' && $('solo-deck-a-count').textContent === '15/50'`);
  assert(await evaluate(`!$('solo-event-a') && !$('solo-event-b')`), '旧配牌可以读入，训练不显示开局事件选择');
  assert(await evaluate(`!window.gtnSocket`), '打开配牌页不创建专用下载或连接');

  // Delay the normal card refresh to exercise cancelling before the socket send.
  await evaluate(`(() => {
    const refresh = refreshCardDefsFromServer;
    refreshCardDefsFromServer = () => new Promise(resolve => {
      window.finishTrainingRefresh = () => { refreshCardDefsFromServer = refresh; resolve(); };
    });
    $('btn-solo-start').click();
    $('btn-solo-back').click();
    window.finishTrainingRefresh();
    return true;
  })()`);
  await waitFor(`activeViewId === 'view-login' && !pendingSoloStart`);
  assert(await count('solo_start', 'out') === 0, '返回主页会取消尚未发送的开始请求');

  await evaluate(`$('btn-solo-training').click()`);
  await waitFor(`activeViewId === 'view-solo' && $('solo-deck-a-count').textContent === '15/50'`);
  await evaluate(`(() => { $('btn-solo-start').click(); $('btn-solo-start').click(); })()`);
  await waitFor(`activeViewId === 'view-game' && gameState?.solo && gameState.phase === 'action'`);
  assert(await count('solo_start', 'out') === 1 && await count('login', 'out') === 0, '首页游客只通过 Socket.IO 开始一次训练');
  assert(await evaluate(`(() => {
    const data = window.__trainingWire.find(row => row.direction === 'out' && row.event === 'solo_start').data;
    return data.deck0.length === 15 && data.deck1.length === 15
      && ['event0', 'event1', 'sub0', 'sub1'].every(key => !(key in data))
      && gameState.round_num === 1 && !gameState.local_engine && gameState.player_skins.length === 2;
  })()`), '保留双套牌组，进入服务端首回合');
  for (const setup of ['draft_state', 'event_select', 'event_reveal', 'mulligan_state']) {
    assert(await count(setup) === 0, `开局无需 ${setup}`);
  }

  const firstSeat = await evaluate('gameState.your_id');
  assert(firstSeat === 0 || firstSeat === 1, '首回合响应包含可用席位');
  const guestSid = await evaluate('socket.id');
  await stateAction('solo_play_card', '{ card_instance_id: gameState.you.hand[0].instance_id }');
  if (await evaluate('!!gameState.pending_response')) {
    await stateAction('solo_response', '{ card_instance_id: null }');
  }
  await stateAction('solo_end_turn');
  assert(await evaluate(`gameState.your_id !== ${firstSeat}`), '出牌和结束回合由服务端处理，玩家可操控另一席');

  const previousPrediction = await count('play_predictions');
  await socketAction('predict_hand', `{ cards: [{
    player_id: gameState.your_id, instance_id: gameState.you.hand[0].instance_id, target_player_id: 1 - gameState.your_id
  }] }`);
  await waitForEvent('play_predictions', previousPrediction);
  assert(await evaluate(`(() => {
    const result = window.__trainingWire.filter(row => row.event === 'play_predictions').at(-1).data;
    return result.match_key === gameState.match_key && result.solo_revision === gameState.solo_revision
      && Object.values(result.predictions).some(item => item.ok === true);
  })()`), '当前席位的手牌获得与当前状态对应的服务端预测');
  await stateAction('solo_undo');
  await stateAction('solo_redo');
  await stateAction('solo_set_next_draw', "{ def_ids: ['Basic'] }");
  const previousResync = await count('solo_state');
  await evaluate(`new Promise((resolve, reject) => {
    const emit = socket.emit;
    socket.emit = function (event, ...args) {
      if (event !== 'request_game_state') return emit.call(this, event, ...args);
      this.emit = emit;
      this.timeout(6000);
      return emit.call(this, event, ...args, error => error ? reject(error) : resolve());
    };
    requestFullGameState('training_browser_test');
    if (socket.emit !== emit) {
      socket.emit = emit;
      reject(new Error('首次同步请求未发送'));
    }
  })`);
  await waitForEvent('solo_state', previousResync);
  assert(await count('request_game_state', 'out') > 0, '撤销、重做、抽牌顺序和状态补发使用 Socket.IO');

  await socketAction('solo_pause');
  await waitFor(`activeViewId === 'view-solo' && !soloMode`);
  assert(await count('solo_paused') === 1, '暂停回到配牌页');
  await evaluate(`$('btn-solo-start').click()`);
  await waitFor(`activeViewId === 'view-game' && gameState?.solo`);
  assert(await evaluate('socket.id') === guestSid, '再次开始训练复用当前连接');
  await socketAction('solo_pause');
  await waitFor(`activeViewId === 'view-solo' && !soloMode`);

  await evaluate(`(async () => {
    const username = 'Train' + Date.now().toString(36);
    const password = 'FixtureTraining9!';
    const data = await authRequest('/api/auth/register', { username, password, password_confirm: password });
    currentAccount = data.user;
    $('btn-solo-start').click();
  })()`);
  await waitFor(`activeViewId === 'view-game' && gameState?.solo && !!currentAccount`);
  assert(await evaluate(`(() => {
    const login = window.__trainingWire.findIndex(row => row.event === 'login_ok' && row.direction === 'in');
    const starts = window.__trainingWire.filter(row => row.event === 'solo_start' && row.direction === 'out');
    return starts.length === 3 && login >= 0 && window.__trainingWire.indexOf(starts[2]) > login;
  })()`), '账号训练等身份就绪后再开始');
  assert(await evaluate('socket.id') !== guestSid, '登录后使用取得最新会话的连接');
  await evaluate('void socket.disconnect()');
  await waitFor(`activeViewId === 'view-solo' && !pendingSoloStart && !soloMode`);
  assert(await count('solo_start', 'out') === 3 && await evaluate(`$('solo-deck-a-count').textContent === '15/50'`),
    '训练断开后返回配牌页，保留牌组且不自动另开一局');

  assert(await count('server_error') === 0, '浏览器训练请求均收到服务端的正常结果');
  assert([...requested].some(url => url.startsWith('ws://') && url.includes('/socket.io/')), '检测到真实的 Socket.IO WebSocket');
  assert([...requested].every(url => !/\/(?:api\/solo-local-|static\/js\/solo-local|static\/vendor\/pyodide\/)/.test(url)),
    '训练入口与操作没有请求旧训练包、训练 Worker 或 Pyodide');
  console.log(`METRICS ${JSON.stringify({ finishedRequests, encodedBytes })}`);
  assert(errors.length === 0, `浏览器控制台无意外错误${errors.length ? ': ' + errors.join(' | ') : ''}`);
}

function browserProcessAlive() {
  try { process.kill(browser.pid, 0); return true; }
  catch (_) { return false; }
}
async function waitForBrowserExit(timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (browser.exitCode === null && browser.signalCode === null && Date.now() < deadline) {
    if (!browserProcessAlive()) return true;
    await new Promise(resolve => setTimeout(resolve, 50));
  }
  return browser.exitCode !== null || browser.signalCode !== null || !browserProcessAlive();
}

run().catch(error => {
  recordError(error.stack || error.message || error);
  console.error(errors.join('\n'));
  process.exitCode = 1;
}).finally(async () => {
  try {
    if (browser.exitCode === null && browser.signalCode === null) {
      await Promise.race([
        send('Browser.close', {}, false),
        new Promise(resolve => setTimeout(resolve, 2500)),
      ]);
    }
  } catch (_) {}
  if (!await waitForBrowserExit(2500)) {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/PID', String(browser.pid), '/T', '/F'], { stdio: 'ignore' });
    } else {
      browser.kill('SIGKILL');
    }
  }
  const stopped = await waitForBrowserExit(5000);
  try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 4, retryDelay: 150 }); } catch (_) {}
  console.log(`Browser stopped: ${stopped}`);
  if (!stopped) process.exitCode = 1;
});
