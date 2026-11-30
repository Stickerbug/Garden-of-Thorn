async ({username, password, matched}) => {
    function require(ok, message) { if (!ok) throw new Error('story fixture: ' + message); }
    function canonical(value) {
        if (value === null || typeof value !== 'object') return JSON.stringify(value);
        if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
        return '{' + Object.keys(value).sort().map(key => JSON.stringify(key) + ':' + canonical(value[key])).join(',') + '}';
    }
    function same(actual, expected, message) { require(canonical(actual) === canonical(expected), message); }
    function splitTiming({bootMs, ms, ...reply}) { return reply; }
    const DIGEST = /^sha256:[0-9a-f]{64}$/;
    const bridge = window.GtnStoryLocal;
    require(bridge && !bridge.isActive(), 'original bridge did not load');
    const opened = await fetch('/api/auth/login', {
        method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({username, password}),
    });
    require(opened.ok && (await opened.json()).success, 'real Flask login failed');
    const started = await bridge.start('common_flower');
    require(started.success && started.created && /^[0-9a-f]{32}$/.test(started.run.id)
        && /^[0-9a-f]{32}$/.test(started.run.seed), 'unexpected new run response');
    const initial = started.state;
    require(initial.phase === 'journey_setup' && initial.character_id === 'common_flower' && initial.current_floor === 1
        && initial.dev_mode === false, 'new run not at intended normal setup');
    require(initial.room.biomes.includes('garden') && initial.room.difficulties.includes('normal')
        && initial.room.modes.includes('standard'), 'requested ordinary journey is not offered');
    const action = {type: 'start_journey', payload: {biome: 'garden', difficulty: 'normal', mode: 'standard'}};
    const initView = bridge.snapshot();
    require(initView.active && initView.seq === 0 && initView.pendingActions === 0 && initView.digest === '',
        'initial checkpoint must not exist');

    // Observe exactly what the native Worker returned before the bridge consumes it.
    // The subclass changes neither URL/options, sender, message nor worker assets.
    const NativeWorker = window.Worker;
    const packets = [];
    const creations = [];
    let worker;
    window.Worker = class extends NativeWorker {
        constructor(...args) {
            super(...args);
            worker = this;
            creations.push(args);
            this.addEventListener('message', event => packets.push(structuredClone(event.data)));
        }
    };
    const timing = {};
    let t = performance.now();
    let boot;
    try {
        boot = await bridge.boot();
    } finally {
        window.Worker = NativeWorker;
    }
    timing.cold_boot_page_ms = performance.now() - t;
    same(creations, [['/static/story-engine/engine-worker.js']], 'Worker must be a single native classic Worker');
    require(worker instanceof NativeWorker && boot.type === 'ready' && Number.isInteger(boot.bootMs)
        && boot.bootMs >= 0, 'unexpected readiness packet');
    same(packets, [boot], 'expected a single initial ready packet');

    t = performance.now();
    const applied = await bridge.apply(action.type, action.payload);
    timing.warm_step_page_ms = performance.now() - t;
    require(applied.local && packets.length === 2 && packets[1].type === 'result' && packets[1].id === 1,
        'bridge did not produce a native step result');
    const raw = packets[1].result;
    require(DIGEST.test(raw.digest) && raw.phase === 'blessing' && raw.floor === 1 && raw.bootMs === boot.bootMs
        && Number.isInteger(raw.ms) && raw.ms >= 0, 'unexpected raw step receipt');
    same(raw.state, applied.run.state, 'bridge changed Worker state');
    same(raw.events, applied.events, 'bridge changed Worker events');
    require(raw.state.stage === 1 && raw.state.blessing_options.length === 3
        && raw.events.filter(event => event.type === 'journey_started').length === 1, 'missing story transition or options');
    const journey = raw.events.find(event => event.type === 'journey_started');
    require(journey.stage === 1 && journey.biome === 'garden' && journey.difficulty === 'normal'
        && journey.mode === 'standard', 'unexpected ordered story event fields');
    const pending = bridge.snapshot();
    require(pending.digest === raw.digest && pending.floor === 1 && pending.phase === 'blessing'
        && pending.seq === 0 && pending.pendingActions === 1, 'bridge did not preserve raw digest or manual checkpoint requirement');

    t = performance.now();
    const verified = await bridge.checkpoint('floor');
    timing.checkpoint_page_ms = performance.now() - t;
    const receipt = verified.checkpoint;
    require(verified.success && verified.seq === 1 && verified.server_digest === raw.digest && receipt.seq === 1
        && receipt.floor === 1 && receipt.kind === 'floor' && receipt.action_count === 1 && receipt.prev_digest === ''
        && receipt.verify_status === 'verified' && receipt.verify_reason === '' && receipt.client_digest === raw.digest
        && receipt.server_digest === raw.digest && DIGEST.test(receipt.chain_digest), 'server did not really verify/store the exact Worker digest');
    same(receipt.actions, [action], 'server did not store the exact legal action');
    same(receipt.state, raw.state, 'server verified state differs from Worker state');
    const afterCheckpoint = bridge.snapshot();
    require(afterCheckpoint.seq === 1 && afterCheckpoint.pendingActions === 0 && afterCheckpoint.lastError === '',
        'bridge did not advance/clear acknowledged action');

    t = performance.now();
    const resumed = await bridge.resume();
    timing.resume_page_ms = performance.now() - t;
    const checkpoint = {seq: 1, floor: 1, server_digest: raw.digest};
    require(resumed.success && resumed.run.id === started.run.id && resumed.run.seed === started.run.seed,
        'resume did not return the same run');
    same(resumed.checkpoint, checkpoint, 'resume did not load verified seq=1');
    same(resumed.state, raw.state, 'restored state differs from original Worker state');
    same(bridge.snapshot(), afterCheckpoint, 'bridge did not restore acknowledged snapshot');

    t = performance.now();
    const warm = await bridge.boot();
    timing.same_worker_warm_boot_page_ms = performance.now() - t;
    same(warm, boot, 'same live Worker did not reuse original boot result');
    const primaryPacketOrder = packets.map(packet => packet.type);
    same(primaryPacketOrder, ['ready', 'result', 'ready'], 'unexpected primary Worker receipt order');

    // Random seeds are real. In the second browser, send the first browser's
    // exact normal input through an additional pure step on the same live Worker
    // to compare all output bytes semantically, separate from the Flask runs.
    let matchedResult = splitTiming(raw);
    if (matched !== null) {
        const id = 9901;
        matchedResult = splitTiming(await new Promise((resolve, reject) => {
            const timeout = setTimeout(() => {
                worker.removeEventListener('message', receive);
                reject(new Error('fixed-input step timed out'));
            }, 10000);
            function receive(event) {
                const packet = event.data || {};
                if (packet.id !== id) return;
                clearTimeout(timeout);
                worker.removeEventListener('message', receive);
                if (packet.type === 'result') resolve(packet.result);
                else reject(new Error(String(packet.message || 'fixed-input step failed')));
            }
            worker.addEventListener('message', receive);
            worker.postMessage({type: 'step', id, payload: {state: matched.state, seed: matched.seed,
                action_type: matched.action.type, payload: matched.action.payload}});
        }));
    }
    worker.terminate();
    return {
        ua: navigator.userAgent,
        contract: {character: initial.character_id, contentVersion: started.run.content_version,
            transition: [[initial.phase, initial.current_floor], [raw.phase, raw.floor]], action,
            orderedEvents: raw.events.map(event => event.type), blessingOptionsCount: raw.state.blessing_options.length,
            primaryPacketOrder, pendingBeforeAfter: [pending.pendingActions, afterCheckpoint.pendingActions],
            verifiedSeq: verified.seq, verifiedStatus: receipt.verify_status, verifiedFloor: receipt.floor},
        timing_ms: {...timing, worker_pyodide_before_sources: boot.bootMs, worker_apply: raw.ms,
            server_verify: verified.verify_ms},
        matched_input: {state: initial, seed: started.run.seed, action}, matched_result: matchedResult,
        native_result: splitTiming(raw),
        continuity: {runId: started.run.id, seed: started.run.seed, contentVersion: started.run.content_version,
            seq: verified.seq, digest: raw.digest, chain: receipt.chain_digest, state: raw.state},
    };
}
