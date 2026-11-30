'use strict';

// Offline functional probe, not a browser transport, a deployable loader or a timer.
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join, resolve} = require('node:path');
const vm = require('node:vm');
const {canonical, digest: sha, packPath, PackRejected, stageSources} = require('./source-pack.cjs');

const out = resolve(process.argv[2]);
const mode = process.argv[3];
const fingerprint = value => sha(canonical(value));
const readJson = name => JSON.parse(readFileSync(join(out, name), 'utf8'));
const fixture = readJson('fixture.json');
const workerUrl = '/' + fixture.worker;
const bridgeUrl = '/' + fixture.bridge;
const pyodideUrl = '/static/pyodide/';
const sourceUrl = '/static/story-engine/src/';
const home = '/home/pyodide/';
const names = fixture.names;
const seed = 'e0ed5d9011c8029de9d113f31364be0c'; // task-40's synthetic fixed-input arm
const action = {type: 'start_journey', payload: {biome: 'garden', difficulty: 'normal', mode: 'standard'}};
const nativeInput = 'd445862b06adec1a7288ac079f65ae411088b594dcc3f4280c2b63901b10e50c';
const nativeResult = '3c884ad1fca42ac19f34b74ac7edfc277b9addc13ac2aca9604c314ce3d4b19d';
const nativeStoryDigest = 'sha256:0da97a72af47fc0600656fd2890ef8eab788a6ba3a01b3fae8fbdf8e3ccfe4b9';

// Node v24's file/child permissions do NOT constrain network. This reviewed
// probe and pinned vendor take local paths only, with expected native JS network
// entry points denied in this process. The VM itself receives no Node API.
function denyNetwork() {
    let attempts = 0;
    const reject = () => { attempts++; throw new Error('network forbidden in offline story fixture'); };
    globalThis.fetch = reject;
    for (const name of ['WebSocket', 'EventSource', 'XMLHttpRequest', 'WebTransport']) globalThis[name] = reject;
    const net = require('node:net');
    const dns = require('node:dns');
    net.connect = net.createConnection = net.Socket.prototype.connect = net.Server.prototype.listen = reject;
    dns.lookup = dns.lookupService = dns.resolve = dns.promises.lookup = dns.promises.resolve = reject;
    for (const mod of ['node:http', 'node:https']) require(mod).request = require(mod).get = reject;
    require('node:dgram').createSocket = reject;
    return () => attempts;
}

function loadPinned(rel) {
    assert(Object.hasOwn(fixture.provenance, rel), 'unexpected input ' + rel);
    const data = readFileSync(join(out, rel));
    assert.deepEqual({bytes: data.length, sha256: sha(data)}, fixture.provenance[rel], rel);
    return data;
}

function utf8(body) {
    return new TextDecoder('utf-8').decode(body); // WHATWG Fetch text(), including BOM handling
}

const shipped = new Map(names.map(name => [name, loadPinned(sourceUrl.slice(1) + name)]));
const workerBytes = loadPinned(fixture.worker);
const bridgeBytes = loadPinned(fixture.bridge);
const runtimeInfo = JSON.parse(loadPinned('static/pyodide/pyodide-lock.json')).info;

async function browserRuntime() {
    // Run the same vendored browser files with a synthetic origin and an in-memory
    // exact file allowlist. No real URL is opened. No native process/require is in the VM.
    const origin = 'http://127.0.0.1:37901';
    const location = new URL(workerUrl, origin);
    const assets = new Map(fixture.vendor.map(rel => ['/' + rel, loadPinned(rel)]));
    const accessed = [];
    function lookup(address) {
        const url = new URL(address, location);
        assert.equal(url.origin, origin, 'unexpected vendor origin');
        assert(!url.search && !url.hash && assets.has(url.pathname), 'unexpected vendor URL ' + url.pathname);
        accessed.push(url.pathname);
        return [url.pathname, assets.get(url.pathname)];
    }
    const vendor = {location, URL, Response, Headers, performance, TextEncoder, TextDecoder, atob, btoa, structuredClone,
        crypto: require('node:crypto').webcrypto, console, setTimeout, clearTimeout, setInterval, clearInterval,
        async fetch(address) {
            const [path, body] = lookup(address);
            const type = path.endsWith('.wasm') ? 'application/wasm' : 'application/octet-stream';
            return new Response(body, {headers: {'Content-Type': type}});
        },
    };
    vendor.self = vendor;
    const context = vm.createContext(vendor);
    vendor.importScripts = address => {
        const [path, body] = lookup(address);
        assert(path === pyodideUrl + 'pyodide.js' || path === pyodideUrl + 'pyodide.asm.js');
        vm.runInContext(utf8(body), context, {filename: path});
    };
    vendor.importScripts(pyodideUrl + 'pyodide.js');
    const interpreter = await vendor.loadPyodide({indexURL: pyodideUrl});
    assert.deepEqual([...accessed].sort(), [...assets.keys()].sort(), 'unexpected runtime asset inventory');
    return interpreter;
}

function classicBootTrace(bodies, {missing = null, failWrite = null} = {}) {
    const events = [];
    const packets = [];
    const written = [];
    let interpreter;
    const self = {postMessage(packet) { packets.push(JSON.parse(JSON.stringify(packet))); }};
    const run = vm.createContext({self, performance,
        importScripts(url) { assert.equal(url, pyodideUrl + 'pyodide.js'); events.push(['script', url]); },
        async loadPyodide(options) {
            assert.equal(options.indexURL, pyodideUrl);
            events.push(['runtime', pyodideUrl]);
            interpreter = await browserRuntime();
            assert.deepEqual(residentSources(), [], 'new interpreter already has story sources');
            return {
                FS: {writeFile(path, str) {
                    const name = path.slice(home.length);
                    assert.equal(path, home + names[written.length]);
                    assert.equal(typeof str, 'string');
                    if (name === failWrite) throw new Error('fixture: local FS write failed: ' + name);
                    assert.deepEqual(Buffer.from(str, 'utf8'), bodies.get(name), 'Fetch text roundtrip differs');
                    interpreter.FS.writeFile(path, str);
                    assert.deepEqual(Buffer.from(interpreter.FS.readFile(path)), bodies.get(name), 'FS bytes differ');
                    events.push(['write', path]);
                    written.push(name);
                }},
                globals: {set(...args) { interpreter.globals.set(...args); }},
                runPython(src) { events.push(['python', written.length]); return interpreter.runPython(src); },
            };
        },
        async fetch(url) {
            assert.equal(url, sourceUrl + names[written.length]);
            events.push(['get', url]);
            const name = url.slice(sourceUrl.length);
            if (name === missing) return {ok: false, status: 404};
            assert(bodies.has(name));
            return {ok: true, status: 200, async text() { return utf8(bodies.get(name)); }};
        },
    });
    vm.runInContext(utf8(workerBytes), run, {filename: workerUrl});
    async function send(packet) {
        const before = packets.length;
        await self.onmessage({data: packet});
        assert.equal(packets.length, before + 1, 'one reply per command');
        return packets.at(-1);
    }
    function initial() {
        interpreter.globals.set('fixture_seed', seed);
        return JSON.parse(interpreter.runPython([
            'from story_mode import build_initial_story_state',
            "_fixture = build_initial_story_state(fixture_seed, character_id='common_flower')",
            "_fixture['dev_mode'] = False",
            'json.dumps(_fixture, ensure_ascii=False, allow_nan=False)',
        ].join('\n')));
    }
    function residentSources() {
        assert(interpreter);
        return names.filter(name => interpreter.FS.analyzePath(home + name).exists).map(name => ({
            name, sha256: sha(Buffer.from(interpreter.FS.readFile(home + name))),
        }));
    }
    return {send, initial, events, written, packets, residentSources};
}

function legacyBridgePath() {
    const template = utf8(loadPinned(fixture.template));
    assert(template.includes('<script src="' + bridgeUrl + '?v={{ static_version }}" defer></script>'));
    let call;
    const window = {};
    const run = vm.createContext({window, setTimeout, clearTimeout, Worker: class {
        constructor(...args) { assert(!call); call = args; }
        postMessage(packet) {
            assert.equal(packet.type, 'boot');
            this.onmessage({data: {type: 'ready', bootMs: 0}});
        }
    }});
    vm.runInContext(utf8(bridgeBytes), run, {filename: bridgeUrl});
    return window.GtnStoryLocal.boot().then(packet => {
        assert.equal(packet.type, 'ready');
        assert.deepEqual(call, [workerUrl]); // no module flag, query, blob URL or source-pack flag
        return [bridgeUrl + '?v={{ static_version }}', ...call];
    });
}

async function legal(worker) {
    const ready = await worker.send({type: 'boot'});
    assert.equal(ready.type, 'ready', ready.message);
    assert(Number.isInteger(ready.bootMs) && ready.bootMs >= 0);
    assert.deepEqual(worker.written, names);
    assert.deepEqual(worker.residentSources(), names.map(name => ({name, sha256: sha(shipped.get(name))})));
    assert.deepEqual(worker.events.slice(0, -3), [['script', pyodideUrl + 'pyodide.js'], ['runtime', pyodideUrl],
        ...names.flatMap(name => [['get', sourceUrl + name], ['write', home + name]])]);
    assert.deepEqual(worker.events.slice(-3), Array(3).fill(['python', 7]));
    const initial = worker.initial();
    assert.equal(initial.phase, 'journey_setup');
    assert.equal(initial.current_floor, 1);
    assert.equal(fingerprint({state: initial, seed, action}), nativeInput, 'prior true-Edge fixed input differs');
    const reply = await worker.send({type: 'step', id: 1, payload: {
        state: initial, seed, action_type: action.type, payload: action.payload,
    }});
    assert.equal(reply.type, 'result', reply.message);
    assert.equal(reply.id, 1);
    const {bootMs, ms, ...result} = reply.result;
    assert.equal(bootMs, ready.bootMs);
    assert(Number.isInteger(ms) && ms >= 0);
    assert.equal(result.digest, nativeStoryDigest);
    assert.equal(fingerprint(result), nativeResult, 'prior true-Edge full fixed result differs');
    assert.deepEqual(result.events.map(event => event.type), ['journey_started']);
    assert.equal(result.phase, 'blessing');
    assert.equal(result.floor, 1);
    assert.equal(result.state.blessing_options.length, 3);
    const before = worker.events.length;
    assert.deepEqual(await worker.send({type: 'boot'}), ready);
    assert.equal(worker.events.length, before, 'warm same-file Worker touched resources');
    assert.deepEqual(worker.packets.map(packet => packet.type), ['ready', 'result', 'ready']);
    return {action, input_sha256: nativeInput, output_sha256: nativeResult, full_result: result,
        packet_order: ['ready', 'result', 'ready'], content_version: initial.content_version};
}

async function failedClassic(worker, error) {
    const reply = await worker.send({type: 'boot'});
    assert.equal(reply.type, 'error');
    assert(reply.message.includes(error), reply.message);
    assert.deepEqual(worker.written, names.slice(0, 2));
    assert.deepEqual(worker.residentSources(), names.slice(0, 2).map(name => ({name, sha256: sha(shipped.get(name))})));
    assert(!worker.events.some(([kind]) => kind === 'python'), 'Python ran after partial writes');
    const before = worker.events.length;
    const again = await worker.send({type: 'boot'});
    assert.deepEqual(again, reply);
    assert.equal(worker.events.length, before, 'old ready promise did not memoize the rejection');
    return {first_error: reply.message.split('\n')[0], requests: worker.events.filter(([kind]) => kind === 'get'),
        source_writes: [...worker.written], python_calls: 0, same_worker_retry_new_events: 0};
}

async function baseline() {
    const bridge = await legacyBridgePath();
    const a = classicBootTrace(shipped);
    const first = await legal(a);
    const a2 = classicBootTrace(shipped);
    assert.deepEqual(await legal(a2), first);
    assert.deepEqual(a.events, a2.events);
    const missing = await failedClassic(classicBootTrace(shipped, {missing: names[2]}),
        'fetch failed: ' + names[2] + ' 404');
    return {bridge, worker_sha256: sha(workerBytes), pyodide: runtimeInfo, node: process.version,
        cold_classic_sources: a.events.filter(([kind]) => kind === 'get'), cold_trace: a.events,
        same_worker_warm_source_gets: 0, missing_third_legacy: missing, legal: first};
}

const bindingsFor = epoch => ({page: epoch, bridge: epoch, worker: epoch});
const releaseFor = descriptor => ({epoch: fingerprint(descriptor), descriptor});

async function launchPacked(release, bindings, actualAssets, transport, launch) {
    const staged = await stageSources(release, bindings, actualAssets, names, transport);
    return launch(staged); // the original Worker VM and its FS do not exist before this point
}

async function packed() {
    const release = readJson('release.json');
    const pack = readFileSync(join(out, release.descriptor.pack.sha256 + '.bin'));
    const bindings = bindingsFor(release.epoch);
    const actualAssets = Object.fromEntries([fixture.template, fixture.bridge, fixture.worker, ...fixture.vendor]
        .map(path => { const bytes = loadPinned(path); return [path, {bytes: bytes.length, sha256: sha(bytes)}]; }));
    const originalUrl = packPath(release.epoch, release.descriptor.pack.sha256);
    const deliver = (url, body) => ({status: 200, url, redirected: false, body});
    const supplied = Buffer.from(pack);
    const packGets = [];
    const b = await launchPacked(release, bindings, actualAssets, async url => {
        assert.equal(url, originalUrl);
        packGets.push(url);
        return deliver(url, supplied);
    }, sources => {
        assert.deepEqual(names.map(name => sources.get(name)), names.map(name => shipped.get(name)));
        // Deliberately mutate only the in-memory transport buffer and one read copy
        // after validation. The staged originals used by the Worker must not move.
        supplied.fill(0);
        sources.get(names[0]).fill(0);
        return classicBootTrace(sources);
    });
    const receipt = await legal(b);
    assert.deepEqual(packGets, [originalUrl]);
    const adapterReads = b.events.filter(([kind]) => kind === 'get');
    assert.equal(adapterReads.length, names.length);

    const negatives = {};
    async function refused(label, code, expectedGets, {target = release, epochs = bindingsFor(target.epoch),
        respond = url => deliver(url, pack)} = {}) {
        const requests = [];
        const started = [];
        await assert.rejects(launchPacked(target, epochs, actualAssets, async url => {
            assert.equal(url, packPath(target.epoch, target.descriptor.pack.sha256));
            requests.push(url);
            return respond(url);
        }, sources => {
            const worker = classicBootTrace(sources);
            started.push(worker);
            return worker;
        }), error => error instanceof PackRejected && error.code === code, label);
        assert.equal(requests.length, expectedGets, label);
        assert.equal(started.length, 0, label + ' cannot create a Worker VM/FS');
        negatives[label] = {code, pack_requests: requests.length, workers: 0, source_writes: 0, python_calls: 0};
    }

    // A distinct synthetic release label represents one previous delivery descriptor;
    // its differing bridge bytes are not read or executed. No real historical release.
    const former = releaseFor({...release.descriptor, assets: {...actualAssets,
        [fixture.bridge]: {...actualAssets[fixture.bridge], sha256: sha('different synthetic bridge generation')}}});
    assert.notEqual(former.epoch, release.epoch);
    for (const piece of Object.keys(bindings)) {
        await refused('other_epoch_' + piece, 'release_epoch', 0,
            {epochs: {...bindings, [piece]: former.epoch}});
    }
    await refused('all_other_labels_actual_assets_unchanged', 'release_assets', 0, {target: former});
    await refused('missing_worker_epoch', 'release_epoch', 0, {epochs: {page: bindings.page, bridge: bindings.bridge}});
    await refused('descriptor_tag_mismatch', 'release_descriptor', 0,
        {target: {...release, epoch: former.epoch}});
    await refused('release_member_order_changed', 'release_members', 0,
        {target: releaseFor({...release.descriptor, members: [...release.descriptor.members].reverse()})});
    await refused('missing_pack', 'pack_missing', 1, {respond: url => ({status: 404, url})});
    await refused('transport_failure', 'pack_fetch', 1, {respond: () => { throw new Error('offline fixture unavailable'); }});
    await refused('redirect_to_previous_url_even_if_same_bytes', 'pack_response', 1,
        {respond: () => ({...deliver(packPath(former.epoch, former.descriptor.pack.sha256), pack), redirected: true})});
    await refused('previous_url_even_if_same_bytes', 'pack_response', 1,
        {respond: () => deliver(packPath(former.epoch, former.descriptor.pack.sha256), pack)});
    await refused('truncated_pack', 'pack_length', 1, {respond: url => deliver(url, pack.subarray(0, -1))});
    const changed = Buffer.from(pack);
    const start = Buffer.byteLength('GTNSTORYSRC\x01', 'ascii') + 4;
    const payload = start + changed.readUInt32BE(start - 4);
    changed[payload + release.descriptor.members[0].bytes + release.descriptor.members[1].bytes] ^= 1;
    await refused('equal_length_changed_source', 'pack_digest', 1, {respond: url => deliver(url, changed)});

    // Model a bad offline publisher, not an attacker: bind the whole blob to the
    // trusted descriptor anew, while retaining the expected member descriptors.
    // Length/hash alone must not let malformed metadata or member bytes through.
    async function badBuild(label, code, blob) {
        const target = releaseFor({...release.descriptor, pack: {bytes: blob.length, sha256: sha(blob)}});
        await refused(label, code, 1, {target, respond: url => deliver(url, blob)});
    }
    const wrongMagic = Buffer.from(pack);
    wrongMagic[0] ^= 1;
    await badBuild('wrong_magic_with_new_outer_hash', 'pack_magic', wrongMagic);
    const largeIndex = Buffer.from(pack);
    largeIndex.writeUInt32BE(4097, start - 4);
    await badBuild('oversize_index_with_new_outer_hash', 'pack_index_length', largeIndex);
    const alteredIndex = Buffer.from(pack);
    alteredIndex[start] = 32;
    await badBuild('noncanonical_index_with_new_outer_hash', 'pack_index', alteredIndex);
    await badBuild('member_bytes_differ_with_new_outer_hash', 'pack_member_digest:' + names[2], changed);
    await badBuild('last_member_truncated_with_new_outer_hash', 'pack_member_length:' + names.at(-1), pack.subarray(0, -1));
    await badBuild('trailing_byte_with_new_outer_hash', 'pack_trailing_bytes', Buffer.concat([pack, Buffer.of(0)]));

    // Separately model failure *during* application, not a rejected pack. Writes
    // in that private FS are not atomic. Never resume or fill that Worker from old
    // URLs; a deliberate rollback discards it and boots a whole fresh legacy VM.
    const broken = await launchPacked(release, bindings, actualAssets, url => deliver(url, pack),
        sources => classicBootTrace(sources, {failWrite: names[2]}));
    const applicationFailure = await failedClassic(broken, 'fixture: local FS write failed: ' + names[2]);
    const legacy = classicBootTrace(shipped);
    assert.deepEqual(legacy.written, []);
    assert.deepEqual(await legal(legacy), receipt);
    assert.deepEqual(legacy.residentSources(), b.residentSources());
    return {legal: receipt, staged_source_members: names.map(name => ({name, sha256: sha(shipped.get(name))})),
        pack_requests: packGets, original_worker_source_lookups_in_memory: adapterReads,
        same_worker_warm_source_gets: 0, negatives,
        application_failure_private_vm: applicationFailure,
        explicit_fresh_legacy_rollback: {fresh_vm: true, cold_source_requests: legacy.events.filter(([kind]) => kind === 'get'),
            source_hashes: legacy.residentSources(), output_sha256: receipt.output_sha256, digest: receipt.full_result.digest}};
}

async function main() {
    assert(process.permission, 'use Node filesystem permissions');
    assert(!process.permission.has('fs.write') && !process.permission.has('child') && !process.permission.has('worker'));
    const networkAttemptCount = denyNetwork();
    assert(['baseline', 'pack'].includes(mode), 'unknown probe mode');
    const result = await (mode === 'baseline' ? baseline() : packed());
    assert.equal(networkAttemptCount(), 0, 'unexpected Node network attempt');
    process.stdout.write(JSON.stringify({...result, node_network_attempts: 0}) + '\n');
}

main().catch(error => { console.error(String(error.stack || error).split('\n').slice(0, 16).join('\n')); process.exitCode = 1; });
