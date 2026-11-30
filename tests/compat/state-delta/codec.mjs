// Test-only protocol; not imported by the host or client. State is the *already projected* old JSON.
export const CAPABILITY = 'gtnsd1';
const MAX_JSON = 256 * 1024; // UTF-16 code units, not a claimed WS byte limit
const MAX_WIRE = 2 * MAX_JSON + 4096;
const MAX_MEMBERS = 256;
const ACK_MS = 1000; // virtual test deadline, not a production timer budget
const { parse, stringify } = JSON;

function need(condition, message) {
    if (!condition) throw new Error(message);
}

const revision = (v) => Number.isSafeInteger(v) && v > 0;
const nonnegative = (v) => v === 0 || revision(v);
const boundedText = (v) => typeof v === 'string' && v.length > 0 && v.length <= 128;

function localBinding(capability, binding) {
    if (capability !== CAPABILITY) return null; // no negotiation, no new frame
    need(Array.isArray(binding) && binding.length === 4 && boundedText(binding[0]) && revision(binding[1]) &&
        boundedText(binding[2]) && (binding[3] === 0 || binding[3] === 1), 'invalid local channel binding');
    return Object.freeze(binding.slice()); // [connection epoch, room ID, match key, seat]
}

function sameBinding(a, b) {
    return Array.isArray(a) && a.length === b.length && b.every((v, i) => a[i] === v);
}

function unpack(wire) {
    if (typeof wire !== 'string' || wire.length > MAX_WIRE) return null;
    try {
        const data = parse(wire);
        return Array.isArray(data) && data[0] === CAPABILITY ? data : null;
    } catch {
        return null;
    }
}

function pack(binding, ...tail) {
    const wire = stringify([CAPABILITY, binding, ...tail]);
    need(wire.length <= MAX_WIRE, 'wire budget exceeded');
    return wire;
}

// Pairs retain their entire raw spelling (including value escapes, key order of nested objects,
// numeric lexemes, and nested whitespace). The old Socket.IO encoder uses compact separators.
function endString(raw, from) {
    for (let i = from + 1; i < raw.length; i++) {
        if (raw[i] === '"') return i + 1;
        if (raw.charCodeAt(i) === 92) i++; // escaped character
    }
    throw new Error('unterminated string');
}

function readKey(raw, from) {
    need(raw[from] === '"', 'expected compact member key');
    const end = endString(raw, from);
    need(raw[end] === ':', 'expected compact member separator');
    return [parse(raw.slice(from, end)), end + 1];
}

function endValue(raw, from) {
    let depth = 0;
    for (let i = from; i < raw.length; i++) {
        const c = raw[i];
        if (c === '"') i = endString(raw, i) - 1;
        else if (c === '[' || c === '{') depth++;
        else if (c === ']' || c === '}') {
            if (depth === 0) return i;
            depth--;
        } else if (c === ',' && depth === 0) return i;
    }
    return raw.length;
}

function split(raw) {
    const pairs = new Map();
    const limit = raw.length - 1;
    for (let from = 1; from < limit;) {
        const [key, start] = readKey(raw, from);
        const end = endValue(raw, start);
        need(!pairs.has(key) && pairs.size < MAX_MEMBERS && end > start &&
            (raw[end] === ',' || end === limit), 'invalid member sequence');
        pairs.set(key, raw.slice(from, end));
        from = end + 1;
    }
    return pairs;
}

function snapshot(raw, binding) {
    need(typeof raw === 'string' && raw.length <= MAX_JSON && raw[0] === '{' && raw.at(-1) === '}',
        'expected bounded compact object JSON');
    const state = parse(raw);
    need(state.mode === '1v1' && state.room_id === binding[1] && state.match_key === binding[2] &&
        state.your_id === binding[3], 'snapshot not scoped to channel');
    need(Array.isArray(state.log) && nonnegative(state.log_start) && nonnegative(state.log_total) &&
        state.log_start + state.log.length === state.log_total &&
        (!Object.hasOwn(state, 'log_gen') || nonnegative(state.log_gen)), 'invalid old log window');
    return { state, pairs: split(raw) };
}

function diff(oldPairs, nextPairs) {
    const removed = [...oldPairs.keys()].filter((key) => !nextPairs.has(key));
    const updates = [];
    const nextOrder = [...nextPairs.keys()];
    const defaultOrder = [...oldPairs.keys()].filter((key) => nextPairs.has(key));
    for (const [key, pair] of nextPairs) {
        if (oldPairs.get(key) !== pair) updates.push(pair);
        if (!oldPairs.has(key)) defaultOrder.push(key);
    }
    return [removed, updates, nextOrder.every((key, i) => key === defaultOrder[i]) ? null : nextOrder];
}

function apply(oldPairs, delta) {
    need(Array.isArray(delta) && delta.length === 3, 'invalid patch');
    const [removed, updates, order] = delta;
    need(Array.isArray(removed) && Array.isArray(updates) && removed.length <= MAX_MEMBERS &&
        updates.length <= MAX_MEMBERS, 'patch exceeds member budget');
    const pairs = new Map(oldPairs);
    const touched = new Set();
    for (const key of removed) {
        need(pairs.delete(key), 'missing or repeated deletion');
        touched.add(key);
    }
    for (const pair of updates) {
        need(typeof pair === 'string' && pair.length <= MAX_JSON, 'expected raw member');
        const [key, start] = readKey(pair, 0);
        need(!touched.has(key) && start < pair.length && endValue(pair, start) === pair.length,
            'ambiguous replacement');
        touched.add(key);
        pairs.set(key, pair);
    }
    const keys = order === null ? [...pairs.keys()] : order;
    need(Array.isArray(keys) && keys.length === pairs.size && keys.length <= MAX_MEMBERS &&
        new Set(keys).size === keys.length && keys.every((key) => pairs.has(key)), 'invalid member order');
    let length = keys.length ? keys.length + 1 : 2; // braces and commas
    for (const key of keys) {
        length += pairs.get(key).length;
        need(length <= MAX_JSON, 'rebuilt JSON exceeds budget');
    }
    return '{' + keys.map((key) => pairs.get(key)).join(',') + '}';
}

// Only one ACKed base and one pending snapshot. Never speculate on emit success and never accept
// a newer normal packet while pending (old log windows cannot be silently coalesced here).
export function openSender(capability, identity) {
    const binding = localBinding(capability, identity);
    if (!binding) return null;
    let seq = 0, acknowledged = null, pending = null, lastRepair = 0, timedOut = false;

    function emit(raw, now, repair) {
        need(Number.isFinite(now), 'invalid clock');
        const { state, pairs } = snapshot(raw, binding);
        // For this pinned ordinary 1v1 path, force_full_log=True leaves the engine's start=0.
        need(!repair || state.log_start === 0, 'repair requires original unsliced log');
        const next = seq + 1;
        need(revision(next), 'revision exhausted');
        let wire = pack(binding, next, 0, repair, raw);
        if (!repair && acknowledged) {
            const change = pack(binding, next, acknowledged.rev, 0, diff(acknowledged.pairs, pairs));
            // Length is in code units; actual UTF-8 bytes of both alternatives are measured separately.
            if (change.length < wire.length) wire = change;
        }
        seq = next;
        pending = { rev: seq, pairs, deadline: now + ACK_MS };
        return wire;
    }

    return {
        offer(raw, now) {
            if (pending || timedOut) return null;
            return emit(raw, now, 0);
        },
        ack(wire) {
            const msg = unpack(wire);
            if (!msg || msg.length !== 4 || !sameBinding(msg[1], binding) || msg[2] !== 'ack' ||
                !pending || msg[3] !== pending.rev || timedOut) return false;
            const { rev, pairs } = pending;
            acknowledged = { rev, pairs };
            pending = null;
            return true;
        },
        expire(now) {
            need(Number.isFinite(now), 'invalid clock');
            if (!timedOut && pending && now >= pending.deadline) timedOut = true;
            return timedOut;
        },
        offerRefresh(request, authorizedLegacyRefresh, now) {
            const msg = unpack(request);
            if (!msg || msg.length !== 5 || !sameBinding(msg[1], binding) || msg[2] !== 'repair' ||
                !revision(msg[3]) || msg[3] <= lastRepair || !nonnegative(msg[4]) || msg[4] > seq) return null;
            // The caller must supply the *current* authorized legacy refresh, not a normal
            // broadcast or the snapshot shipped at some other revision. This is an offline seam.
            const wire = emit(authorizedLegacyRefresh(), now, msg[3]);
            lastRepair = msg[3];
            timedOut = false;
            return wire;
        },
    };
}

export function openReceiver(capability, identity) {
    const binding = localBinding(capability, identity);
    if (!binding) return null;
    let seq = 0, pairs = null, last = null, nextRepair = 0, repair = 0;

    function requestFull(reason) {
        if (!repair) {
            nextRepair++;
            need(revision(nextRepair), 'repair token exhausted');
            repair = nextRepair;
        }
        return { status: reason, request: pack(binding, 'repair', repair, seq) };
    }

    return {
        // May be triggered by an out-of-band signal. Silence does not itself tell the receiver
        // that the last packet is missing; no such signal/timer exists in the old path.
        requestFull() { return requestFull('requested'); },
        receive(wire, consume) {
            const msg = unpack(wire);
            if (!msg) return { status: 'unrecognized' };
            if (!sameBinding(msg[1], binding)) return { status: 'foreign' };
            if (msg.length !== 6) return requestFull('invalid');
            const [, , next, base, token, body] = msg;
            if (!revision(next) || !nonnegative(base) || !nonnegative(token)) return requestFull('invalid');
            if (next < seq) return { status: 'stale' };
            const ack = () => pack(binding, 'ack', next);
            if (next === seq) {
                if (wire === last) return { status: 'duplicate', ack: ack() };
                return requestFull('conflicting-revision');
            }
            if (repair && (token !== repair || base !== 0)) return requestFull('awaiting-full');
            if (!repair && (token || next !== seq + 1 || (base && (!pairs || base !== seq)))) {
                return requestFull('nonadjacent');
            }
            let raw, decoded;
            try {
                raw = base ? apply(pairs, body) : body;
                decoded = snapshot(raw, binding);
                need(!token || decoded.state.log_start === 0, 'repair requires original unsliced log');
            } catch {
                return requestFull('invalid');
            }
            // The sink must explicitly accept, synchronously here. No ACK on rejected/thrown or
            // async consumption; only this prototype's cache update is atomic with the ACK.
            try {
                if (consume(decoded.state, raw) !== true) return requestFull('not-consumed');
            } catch {
                return requestFull('not-consumed');
            }
            seq = next;
            pairs = decoded.pairs;
            last = wire;
            repair = 0;
            return { status: 'applied', ack: ack() };
        },
    };
}
