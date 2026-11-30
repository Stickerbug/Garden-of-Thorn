import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { CAPABILITY, openReceiver, openSender } from './codec.mjs';
import { measure } from './measure.mjs';

const PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d';
const bytes = (json) => Buffer.byteLength(json, 'utf8');
const sum = (xs) => xs.reduce((a, b) => a + b, 0);
const pack = JSON.stringify;
const parse = JSON.parse;
const tx = (id) => openSender(CAPABILITY, id);
const rx = (id) => openReceiver(CAPABILITY, id);

function applied(client, wire, expected) {
    const calls = [];
    const result = client.receive(wire, (state, raw) => { calls.push({ state, raw }); return true; });
    assert.equal(result.status, 'applied');
    assert.equal(calls.length, 1);
    assert.equal(calls[0].raw, expected, 'byte-exact legacy JSON spelling');
    assert.deepEqual(calls[0].state, parse(expected), 'object delivered to the state consumer');
    return result.ack;
}

function refused(client, wire, status) {
    let called = false;
    const result = client.receive(wire, () => { called = true; return true; });
    assert.equal(result.status, status);
    assert.equal(called, false, 'nonaccepted frames must not enter the consumer');
    if (status !== 'duplicate') assert.equal(result.ack, undefined);
    return result;
}

function exactStream(id, raws) {
    const sender = tx(id), client = rx(id), wires = [], acks = [];
    for (const [index, raw] of raws.entries()) {
        const wire = sender.offer(raw, index * 10);
        const ack = applied(client, wire, raw);
        assert(sender.ack(ack));
        if (index === 0) assert.equal(parse(wire)[3], 0);
        wires.push(wire);
        acks.push(ack);
    }
    return { id, raws, wires, acks };
}

// Supplemental lexical check only, not included in corpus sizes or recovery claims.
function lexical() {
    const id = ['lexical', 1, 'test', 0];
    const head = '{"mode":"1v1","room_id":1,"match_key":"test","your_id":0,"log":[],"log_start":0,"log_total":0,';
    const esc = String.fromCharCode(92);
    const pad = 'p'.repeat(2000);
    const unchanged = '"pad":"' + pad + '","literal":"' + esc + 'u0061","nested":[{"z":"},]"}, -0]';
    const first = head + '"2":1,"gone":null,' + unchanged + '}';
    const second = head + unchanged + ',"2":1.0,"value":1e3}';
    const plan = exactStream(id, [first, second, second]);
    const [, , , base, token, [removed, updates, order]] = parse(plan.wires[1]);
    assert.equal(base, 1);
    assert.equal(token, 0);
    assert.deepEqual(removed, ['gone']);
    assert.deepEqual(updates, ['"2":1.0', '"value":1e3']);
    assert(order.includes('2'));
    assert.deepEqual(parse(plan.wires[2])[5], [[], [], null]);
    assert.throws(() => tx(id).offer(head + '"log_start":0}', 0), /invalid member sequence/);
    assert.throws(() => tx(id).offer(head + '"pad":"' + 'p'.repeat(270000) + '"}', 0), /bounded/);
}

function build(corpus) {
    assert.equal(corpus.oracle, PIN);
    const { seats, rooms, played, turns, refreshes } = corpus.counts;
    assert.deepEqual([seats, rooms, played, turns, refreshes], [2, 2, 12, 12, 4]);
    assert.equal(corpus.rooms.length, rooms);
    const plans = [];
    let deletedSnapshots = 0, reordered = 0, sliced = 0, unchanged = 0;
    for (const [index, steps] of corpus.rooms.entries()) {
        assert.deepEqual(steps.map((step) => step.kind), ['initial',
            ...Array.from({ length: 6 }, () => ['play_card', 'end_turn']).flat(), 'refresh']);
        for (const seat of [0, 1]) {
            const raws = steps.map((step) => step.packets[seat]);
            const boot = parse(raws[0]);
            const id = ['host-connection-' + seat, boot.room_id, boot.match_key, seat];
            assert.equal(boot.room_id, 970001 + index);
            assert.equal(boot.your_id, seat);
            const full = exactStream(id, raws); // real broadcast -> direct-send route tests field removal/order
            for (const [i, raw] of raws.entries()) {
                const p = parse(raw);
                assert.equal(p.opponent.hand_count >= 0, true);
                assert(!p.opponent.hand?.length && !p.opponent.revealed_hand?.length);
                if (0 < i && i < raws.length - 1 && p.log_start > 0) sliced++;
                const [, , , base, , patch] = parse(full.wires[i]);
                if (base && patch[2]) reordered++;
                if (i && raw === raws[i - 1]) unchanged++;
            }
            const del = parse(full.wires.at(-1));
            assert(Object.hasOwn(parse(raws.at(-2)), 'instance_port'));
            assert(!Object.hasOwn(parse(raws.at(-1)), 'instance_port'));
            if (del[3]) {
                assert(del[5][0].includes('instance_port'));
                deletedSnapshots++;
            }
            const normal = Object.fromEntries(Object.entries(full).map(([key, xs]) => [key, key === 'id' ? xs : xs.slice(0, -1)]));
            plans.push({ normal, refresh: raws.at(-1) });
        }
    }
    assert(deletedSnapshots > 0, 'exercise actual removal on a selected delta');
    assert(sliced > 0, 'exercise real per-seat log slices');
    return { plans, deletedSnapshots, reordered, sliced, unchanged };
}

function recovery({ normal: plan, refresh }, { normal: otherSeat }, { normal: otherRoom }) {
    const { id, raws, wires, acks } = plan;
    assert.equal(parse(refresh).log_start, 0);
    const remote = rx(id);
    assert.equal(openSender(undefined, id), null);
    assert.equal(openReceiver('unknown', id), null);
    refused(remote, raws[0], 'unrecognized');
    refused(remote, otherSeat.wires[0], 'foreign');
    refused(remote, otherRoom.wires[0], 'foreign');
    const wrongMatch = parse(wires[0]);
    wrongMatch[1][2] = 'other-match';
    refused(remote, pack(wrongMatch), 'foreign');
    const mislabeled = parse(wires[0]);
    mislabeled[5] = otherSeat.raws[0];
    refused(rx(id), pack(mislabeled), 'invalid');

    assert.equal(applied(remote, wires[0], raws[0]), acks[0]);
    assert.equal(refused(remote, wires[0], 'duplicate').ack, acks[0]);
    const conflicting = parse(wires[0]);
    conflicting[5] = raws[1];
    refused(remote, pack(conflicting), 'conflicting-revision');
    const wrongBase = parse(wires[2]);
    assert.equal(wrongBase[3], 2);
    wrongBase[2] = 2; // next revision but requires a different base
    const wrongBaseClient = rx(id);
    applied(wrongBaseClient, wires[0], raws[0]);
    refused(wrongBaseClient, pack(wrongBase), 'nonadjacent');

    // Deliberately reorder a reference stream (a correct stop-and-wait sender wouldn't do this):
    // skip revision 2, then late 2, then normal full. Do not apply anything until correlated repair.
    const delayed = rx(id);
    applied(delayed, wires[0], raws[0]);
    const gap = refused(delayed, wires[2], 'nonadjacent');
    assert.equal(refused(delayed, wires[1], 'awaiting-full').request, gap.request);
    const laterFull = pack([CAPABILITY, id, 3, 0, 0, raws[2]]);
    refused(delayed, laterFull, 'awaiting-full');
    const malformed = parse(wires[1]);
    malformed[5] = [[], ['"x":1,"y":2'], null];
    const fresh = rx(id);
    applied(fresh, wires[0], raws[0]);
    refused(fresh, pack(malformed), 'invalid');

    // Silent final payload loss: receiver sees no frame and has no reason to ask for a refresh.
    // The sender remains on its last committed base, cannot send over the missing update, and
    // expires without a next message. An explicit external recovery signal is still required.
    const sender = tx(id), receiver = rx(id);
    for (const [i, raw] of raws.slice(0, -1).entries()) {
        const wire = sender.offer(raw, i * 10);
        assert(sender.ack(applied(receiver, wire, raw)));
    }
    const last = sender.offer(raws.at(-1), 200);
    assert(last);
    assert.equal(sender.ack(acks.at(-2)), false);
    assert.equal(sender.ack(otherSeat.acks.at(-1)), false);
    assert.equal(sender.offer(raws.at(-1), 204), null);
    assert.equal(sender.expire(1199), false);
    assert.equal(sender.expire(1200), true);
    assert.equal(sender.ack(acks.at(-1)), false, 'late ACK does not change state after expiry');
    assert.equal(sender.offer(raws.at(-1), 1201), null);
    const want = receiver.requestFull().request; // simulated external signal, NOT a legacy delivery guarantee
    const wrongRequest = rx(otherSeat.id).requestFull().request;
    assert.equal(sender.offerRefresh(wrongRequest, () => assert.fail('foreign fetch'), 1201), null);
    const sliced = raws.slice(1).find((raw) => parse(raw).log_start > 0);
    assert.throws(() => sender.offerRefresh(want, () => sliced, 1201), /unsliced log/);
    const full = sender.offerRefresh(want, () => refresh, 1201);
    const incorrectToken = parse(full);
    incorrectToken[4]++;
    refused(receiver, pack(incorrectToken), 'awaiting-full');
    refused(receiver, last, 'awaiting-full');
    assert(sender.ack(applied(receiver, full, refresh)));
    assert.equal(sender.offerRefresh(want, () => assert.fail('old repair reissued'), 1202), null);
    refused(receiver, last, 'stale');

    // Consumer failure must leave both sides unadvanced; only full repair is now admissible.
    const unconsumedTx = tx(id), unconsumedRx = rx(id);
    const offered = unconsumedTx.offer(raws[0], 0);
    const rejected = unconsumedRx.receive(offered, () => false);
    assert.equal(rejected.status, 'not-consumed');
    assert.equal(rejected.ack, undefined);
    assert.equal(unconsumedTx.offer(raws[1], 1), null);
    refused(unconsumedRx, offered, 'awaiting-full');
    const restored = unconsumedTx.offerRefresh(rejected.request, () => refresh, 2);
    assert(unconsumedTx.ack(applied(unconsumedRx, restored, refresh)));

    // Loss of ACK (as distinct from failure of delivery): identical wire may ACK again without
    // applying a second time. If still silent and unacknowledged, timeout cannot infer receipt.
    const ackTx = tx(id), ackRx = rx(id);
    const packet = ackTx.offer(raws[0], 0);
    const lostAck = applied(ackRx, packet, raws[0]);
    assert.equal(ackTx.offer(raws[1], 1), null);
    assert.equal(refused(ackRx, packet, 'duplicate').ack, lostAck);
    assert(ackTx.ack(lostAck));
    const lastAckFrame = ackTx.offer(raws[1], 10);
    applied(ackRx, lastAckFrame, raws[1]); // do not hand ACK to sender, no more state events
    assert(ackTx.expire(1010));

    // Model loss of the repair itself: no hidden advance or fabricated ACK, and fresh
    // authorized connection incarnation starts at a full snapshot (legacy reconnect not wired).
    const lostRepair = ackTx.offerRefresh(ackRx.requestFull().request, () => refresh, 1011);
    assert(lostRepair);
    assert(ackTx.expire(2011));
    assert.equal(ackTx.offer(refresh, 2012), null);
    const newId = ['reconnected-test', ...id.slice(1)];
    const newRx = rx(newId), newTx = tx(newId);
    refused(newRx, lostRepair, 'foreign');
    refused(newRx, lastAckFrame, 'foreign');
    const newFull = newTx.offer(refresh, 2013);
    assert.equal(parse(newFull)[2], 1);
    assert.equal(parse(newFull)[3], 0);
    const newAck = applied(newRx, newFull, refresh);
    assert.equal(newTx.ack(lostAck), false);
    assert(newTx.ack(newAck));

    return { cases: ['unknown capability', 'foreign seat/room/match/epoch', 'mislabeled body',
        'duplicate and conflicting revision', 'wrong base', 'skip/out of order/stale', 'malformed member',
        'silent final payload loss + expiry + correlated old full', 'unconsumed state',
        'lost ACK + duplicate re-ACK without a second delivery', 'lost repair + fresh bootstrap'],
    repair_request_json_bytes: bytes(want), repair_full_json_bytes: bytes(full),
    repair_old_raw_json_bytes: bytes(refresh), repair_ack_json_bytes: bytes(pack([CAPABILITY, id, 'ack', parse(full)[2]])) };
}

function traffic({ id, raws, wires, acks }) {
    const baseline = sum(raws.map(bytes));
    const candidate = sum(wires.map(bytes));
    const ack = sum(acks.map(bytes));
    return { room: id[1], seat: id[3], n: raws.length, old_json: baseline, candidate_json: candidate,
        ack_json: ack, candidate_with_ack_json: candidate + ack,
        full_frames: wires.filter((wire) => parse(wire)[3] === 0).length };
}

function main() {
    assert.equal(process.versions.node.split('.')[0], '24');
    if (process.argv.includes('--smoke')) { lexical(); console.log('codec lexical smoke OK'); return; }
    const corpus = parse(readFileSync(0, 'utf8'));
    lexical();
    const { plans, ...semantic } = build(corpus);
    const failure = recovery(...plans);
    const channels = plans.map(({ normal }) => traffic(normal));
    const total = Object.fromEntries(['n', 'old_json', 'candidate_json', 'ack_json', 'candidate_with_ack_json', 'full_frames']
        .map((key) => [key, sum(channels.map((channel) => channel[key]))]));
    const traceHash = createHash('sha256').update(pack(corpus.rooms)).digest('hex');
    console.log(pack({ oracle: PIN, node: process.version, trace_sha256: traceHash, counts: corpus.counts,
        exact_payloads: total.n + corpus.counts.refreshes, semantic, failure, channels, total }));
    if (process.argv.includes('--measure')) console.log(pack({ codec_cost: measure(plans) }));
}

main();
