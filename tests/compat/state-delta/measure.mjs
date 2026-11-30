// CPU/allocation proxy only. No Socket.IO, HTTP, Python serialization, DOM, or network timing.
import assert from 'node:assert/strict';
import { performance } from 'node:perf_hooks';
import { CAPABILITY, openReceiver, openSender } from './codec.mjs';

const ROUNDS = 9, REPEATS = 6;
const { parse, stringify } = JSON;
const round = (n) => Math.round(n * 100) / 100;

function dist(numbers) {
    const ordered = numbers.toSorted((a, b) => a - b);
    const at = (p) => round(ordered[Math.ceil(p * ordered.length) - 1]);
    return { n: ordered.length, p50: at(.5), p95: at(.95), p99: at(.99) };
}

export function measure(plans) {
    assert.equal(typeof global.gc, 'function');
    const groups = plans.map(({ normal }) => ({ ...normal, objects: normal.raws.map((raw) => parse(raw)) }));
    const count = groups.reduce((a, group) => a + group.raws.length, 0);
    const fromState = (state) => state.room_id + state.log.length;
    const work = {
        encode: [
            (group) => group.objects.reduce((acc, state) => acc + stringify(state).length, 0),
            ({ id, raws, acks }) => {
                const sender = openSender(CAPABILITY, id);
                let checksum = 0;
                for (const [i, raw] of raws.entries()) {
                    checksum += sender.offer(raw, i).length;
                    if (!sender.ack(acks[i])) throw new Error('measure sender lost sequence');
                }
                return checksum;
            },
        ],
        decode: [
            (group) => group.raws.reduce((acc, raw) => acc + fromState(parse(raw)), 0),
            ({ id, wires }) => {
                const receiver = openReceiver(CAPABILITY, id);
                let checksum = 0;
                const consume = (state) => { checksum += fromState(state); return true; };
                for (const wire of wires) {
                    if (receiver.receive(wire, consume).status !== 'applied') throw new Error('measure receiver lost sequence');
                }
                return checksum;
            },
        ],
    };
    let checksum = 0;
    const run = (fn, repeats) => {
        for (let i = 0; i < repeats; i++) for (const group of groups) checksum += fn(group);
    };
    const result = {};
    for (const [phase, [legacy, candidate]] of Object.entries(work)) {
        const arms = [{ name: 'legacy_a1', fn: legacy }, { name: 'legacy_a2', fn: legacy },
            { name: 'candidate', fn: candidate }];
        for (const { fn } of arms) run(fn, 4); // fixed warmup, untimed
        const rows = Object.fromEntries(arms.map(({ name }) => [name, { cpu: [], wall: [] }]));
        for (let i = 0; i < ROUNDS; i++) {
            for (let j = 0; j < arms.length; j++) {
                const { name, fn } = arms[(i + j) % arms.length];
                const begin = performance.now();
                const cpu = process.cpuUsage();
                run(fn, REPEATS);
                const used = process.cpuUsage(cpu);
                rows[name].wall.push(1e3 * (performance.now() - begin) / (REPEATS * count));
                rows[name].cpu.push((used.user + used.system) / (REPEATS * count));
            }
        }
        result[phase] = Object.fromEntries(Object.entries(rows).map(([name, row]) => [name,
            { cpu_us_per_payload: dist(row.cpu), wall_us_per_payload: dist(row.wall) }]));

        // Separate allocation probe: one GC before each arm; sample after a channel ends,
        // not a high-water profiler. V8 high watermark, GC and RSS cross-arm attribution are unknown.
        for (const { name, fn } of arms) {
            global.gc();
            const before = process.memoryUsage();
            let sample = before.heapUsed;
            for (let i = 0; i < REPEATS; i++) for (const group of groups) {
                checksum += fn(group);
                sample = Math.max(sample, process.memoryUsage().heapUsed);
            }
            global.gc();
            const after = process.memoryUsage();
            result[phase][name].sampled_heap_growth_KiB = round((sample - before.heapUsed) / 1024);
            result[phase][name].post_gc_heap_delta_KiB = round((after.heapUsed - before.heapUsed) / 1024);
            result[phase][name].process_rss_after_KiB = round(after.rss / 1024);
        }
    }
    assert(checksum > 0);
    return { samples_per_arm: ROUNDS, payloads_per_sample: REPEATS * count, ...result };
}
