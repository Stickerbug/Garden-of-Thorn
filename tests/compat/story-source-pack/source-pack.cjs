'use strict';

// Test-only consumer. Release is an independent trusted build input in this
// fixture, not a value obtained from the pack or authenticated by its hash.
const {createHash} = require('node:crypto');
const magic = Buffer.from('GTNSTORYSRC\x01', 'ascii');
const maxIndex = 4096;
const maxPack = 2 * 1024 * 1024;
const digest = body => createHash('sha256').update(body).digest('hex');
const canonical = x => x === null || typeof x !== 'object' ? JSON.stringify(x)
    : Array.isArray(x) ? '[' + x.map(canonical).join(',') + ']'
    : '{' + Object.keys(x).sort().map(k => JSON.stringify(k) + ':' + canonical(x[k])).join(',') + '}';
const hashPattern = /^[0-9a-f]{64}$/;
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const exact = (value, ...keys) => object(value) && keys.length === Object.keys(value).length
    && keys.every(key => Object.hasOwn(value, key));

class PackRejected extends Error {
    constructor(code) { super(code); this.name = 'PackRejected'; this.code = code; }
}

function check(condition, code) {
    if (!condition) throw new PackRejected(code);
}

const packPath = (epoch, hash) => '/static/story-engine/source-pack/' + epoch + '/' + hash + '.bin';

async function stageSources(release, bindings, assetInventory, names, get) {
    // A known/trusted release and one launch must agree before any request.
    check(exact(release, 'epoch', 'descriptor') && typeof release.epoch === 'string'
        && hashPattern.test(release.epoch), 'release_shape');
    const {epoch, descriptor: d} = release;
    check(exact(d, 'schema', 'assets', 'pack', 'members') && d.schema === 1
        && digest(canonical(d)) === epoch, 'release_descriptor');
    check(exact(bindings, 'page', 'bridge', 'worker')
        && Object.values(bindings).every(value => value === epoch), 'release_epoch');
    check(canonical(d.assets) === canonical(assetInventory), 'release_assets');
    check(exact(d.pack, 'bytes', 'sha256') && Number.isSafeInteger(d.pack.bytes)
        && d.pack.bytes >= magic.length + 4 && d.pack.bytes <= maxPack
        && typeof d.pack.sha256 === 'string' && hashPattern.test(d.pack.sha256), 'pack_metadata');
    check(Array.isArray(d.members) && d.members.length === names.length && d.members.every((m, i) =>
        exact(m, 'bytes', 'name', 'sha256') && m.name === names[i]
        && Number.isSafeInteger(m.bytes) && m.bytes > 0 && m.bytes <= maxPack
        && typeof m.sha256 === 'string' && hashPattern.test(m.sha256)), 'release_members');

    const {bytes: expectedLength, sha256: expectedDigest} = d.pack;
    const members = d.members.map(member => ({...member}));
    const expectedIndex = Buffer.from(canonical({members, schema: 1}), 'ascii');
    const url = packPath(epoch, expectedDigest);
    let response;
    try { response = await get(url); }
    catch { throw new PackRejected('pack_fetch'); }
    if (response === null || response?.status === 404) throw new PackRejected('pack_missing');
    check(response?.status === 200 && response.url === url && !response.redirected, 'pack_response');
    check(Buffer.isBuffer(response.body) && response.body.length === expectedLength, 'pack_length');
    const body = Buffer.from(response.body); // own the verified bytes; no borrowed mutable slices
    check(digest(body) === expectedDigest, 'pack_digest');
    check(body.subarray(0, magic.length).equals(magic), 'pack_magic');
    const start = magic.length + 4;
    const indexBytes = body.readUInt32BE(magic.length);
    check(indexBytes > 0 && indexBytes <= maxIndex && start + indexBytes <= body.length, 'pack_index_length');
    let offset = start + indexBytes;
    check(body.subarray(start, offset).equals(expectedIndex), 'pack_index');
    const staged = new Map();
    for (const m of members) {
        const end = offset + m.bytes;
        check(end <= body.length, 'pack_member_length:' + m.name);
        const original = body.subarray(offset, end);
        check(digest(original) === m.sha256, 'pack_member_digest:' + m.name);
        staged.set(m.name, original);
        offset = end;
    }
    check(offset === body.length, 'pack_trailing_bytes');
    // Nothing is returned until the whole response and all members pass. The
    // caller cannot mutate bytes it will read later, including via a read copy.
    return Object.freeze({has: name => staged.has(name), get: name => {
        const member = staged.get(name);
        return member === undefined ? undefined : Buffer.from(member);
    }});
}

module.exports = {canonical, digest, packPath, PackRejected, stageSources};
