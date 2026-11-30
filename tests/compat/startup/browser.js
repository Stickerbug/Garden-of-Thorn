// Injected only by the isolated startup runner, before the real Jinja document scripts.
(config) => {
    if (location.origin !== config.origin) return;
    const clock = () => Math.round(performance.now() * 10) / 10;
    const trace = [];
    const probe = window.__startupProbe = { trace, lcp: [], paints: [], pending: 0, dataPending: 0 };
    const note = (event, detail = {}) => trace.push({ t: clock(), event, ...detail });
    // game.js declares a lexical localStorage facade; bind this probe to native Storage explicitly.
    const browserStorage = window.localStorage;
    const rawGet = Storage.prototype.getItem;
    const rawSet = Storage.prototype.setItem;
    const readRaw = key => rawGet.call(browserStorage, key);
    for (const [key, value] of Object.entries(config.storage)) rawSet.call(browserStorage, key, value);
    Object.defineProperty(Navigator.prototype, 'deviceMemory', { get: () => 2, configurable: true });
    Object.defineProperty(Navigator.prototype, 'hardwareConcurrency', { get: () => 2, configurable: true });
    let seed = 0x5eeda11;
    Math.random = () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296);
    const cache = /^gtn_(cards|opening_events)_cache_/;
    const preference = /^(gtn_(known_official_mods|disabled_mods(_ranked)?|v11_dlc_default_v1|official_mod_default_v[23]|account_user|settings_sync_at))$/;
    Storage.prototype.getItem = function (key) {
        const value = rawGet.call(this, key);
        if (this === browserStorage && cache.test(key)) note('cache:read', { key, hit: value !== null });
        return value;
    };
    Storage.prototype.setItem = function (key, value) {
        const result = rawSet.call(this, key, value);
        if (this === browserStorage && (cache.test(key) || preference.test(key))) {
            note('storage:write', { key, ...(cache.test(key) || key === 'gtn_account_user' ? {} : { value }) });
        }
        return result;
    };
    const main = new Set(['/api/mods', '/api/cards', '/api/opening-events', '/api/auth/me']);
    const nativeFetch = window.fetch.bind(window);
    window.fetch = (input, options) => {
        const url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url, location.href);
        if (!url.pathname.startsWith('/api/')) return nativeFetch(input, options);
        const seq = trace.length;
        const method = options?.method || input?.method || 'GET';
        const tracked = main.has(url.pathname);
        note('http:start', { seq, method, path: url.pathname, query: url.search });
        if (tracked) probe.pending++;
        const promise = nativeFetch(input, options);
        promise.then(
            response => note('http:headers', { seq, status: response.status, epoch: response.headers.get('x-fixture-epoch') }),
            error => note('http:error', { seq, message: String(error) }),
        ).finally(() => { if (tracked) probe.pending--; });
        return promise;
    };
    const observe = (type, callback) => {
        try {
            new PerformanceObserver(list => list.getEntries().forEach(callback)).observe({ type, buffered: true });
        } catch (error) { note('observe:error', { type, message: String(error) }); }
    };
    observe('largest-contentful-paint', entry => probe.lcp.push({
        ms: entry.startTime, element: entry.element?.id || entry.element?.tagName || null, size: entry.size,
    }));
    observe('paint', entry => probe.paints.push({ name: entry.name, ms: entry.startTime }));
    document.addEventListener('DOMContentLoaded', () => {
        const snapshot = () => ({
            cards: Object.keys(CARD_DEFS || {}).sort(),
            events: (openingEvents || []).map(e => e.id),
            magic: (openingEventMagicPool || []).map(e => e.id),
            active: [activeCardDataCacheKey, activeOpeningEventsCacheKey],
            account: currentAccount ? { id: currentAccount.id, user: currentAccount.username } : null,
            disabled: readRaw('gtn_disabled_mods'),
            known: readRaw('gtn_known_official_mods'),
        });
        probe.snapshot = snapshot;
        probe.cache = () => Object.fromEntries(Object.keys(browserStorage).filter(k => cache.test(k)).sort().map(key => {
            const { ts, data } = JSON.parse(readRaw(key));
            return [key, { data, written: ts > 1 }];
        }));
        const app = document.querySelector('#app');
        const home = document.querySelector('#view-login');
        const loader = document.querySelector('#boot-loader');
        const detect = () => {
            if (!probe.ready && app?.style.visibility === 'visible' && !home.classList.contains('hidden')) {
                probe.ready = { ms: clock(), state: snapshot(), loaderHidden: loader.classList.contains('hidden') };
                note('ui:ready');
            }
            if (probe.ready && !probe.uncovered && loader.classList.contains('hidden')) {
                probe.uncovered = clock();
                note('ui:loader-hidden');
            }
        };
        const watcher = new MutationObserver(detect);
        for (const target of [app, home, loader]) watcher.observe(target, { attributes: true, attributeFilter: ['style', 'class'] });
        note('dom:content-loaded');
        document.fonts.ready.then(() => note('fonts:ready', { status: document.fonts.status }));
        const baseStep = bootLoader.step;
        bootLoader.step = function (text, percent) {
            note('boot:step', { text, percent });
            return baseStep.call(this, text, percent);
        };
        const baseMods = loadSettingsMods;
        loadSettingsMods = async (...args) => {
            note('mods:apply:enter');
            const result = await baseMods(...args);
            note('mods:apply:exit', { settings: settingsMods.map(m => m.filename), ...snapshot() });
            return result;
        };
        const baseCards = fetchCardDefs;
        fetchCardDefs = async (...args) => {
            note('cards:apply:enter');
            const result = await baseCards(...args);
            note('cards:apply:exit', snapshot());
            if (config.shift) {
                // Controlled in-flight preference change; no account or UI interaction.
                writeDisabledModsPreference(config.shift);
                note('experiment:selection-shift', snapshot());
            }
            return result;
        };
        const baseOpening = fetchOpeningEvents;
        fetchOpeningEvents = async (...args) => {
            note('opening:apply:enter');
            const result = await baseOpening(...args);
            note('opening:apply:exit', snapshot());
            return result;
        };
        const baseAuth = refreshAuthMe;
        refreshAuthMe = async (...args) => {
            note('auth:apply:enter');
            const result = await baseAuth(...args);
            note('auth:apply:exit', snapshot());
            return result;
        };
        const trackAppliedReply = (kind, original) => async (...args) => {
            probe.dataPending++;
            try { return await original(...args); }
            finally {
                note('data:refresh:settled', { kind });
                probe.dataPending--;
            }
        };
        refreshCardDefsFromServer = trackAppliedReply('cards', refreshCardDefsFromServer);
        refreshOpeningEventsFromServer = trackAppliedReply('opening_events', refreshOpeningEventsFromServer);
        const baseRefresh = refreshCardDataViews;
        refreshCardDataViews = (...args) => {
            note('views:refresh', snapshot());
            return baseRefresh(...args);
        };
        const identity = url => ({
            url, key: getDataCacheKey('opening_events'), revision: modSettingsPreferenceRevision,
            source: new URL(url, location.href).searchParams.get('mod_source'),
        });
        const basePublic = fetchPublicDataJson;
        let held = null;
        let attempted = false;
        fetchPublicDataJson = (url) => {
            if (!config.experiment) return basePublic(url);
            if (url.startsWith('/api/cards?') && !attempted) {
                attempted = true;
                const cardsPromise = basePublic(url); // Original card request starts first.
                // Use the card request's actual post-reconciliation query, not a guessed/default URL.
                const opening = url.replace('/api/cards?', '/api/opening-events?');
                const tag = identity(opening);
                const warm = readRaw(getDataCacheKey('cards')) !== null || readRaw(tag.key) !== null;
                if (tag.source !== 'official' || !settingsMods.length || warm) {
                    note('experiment:skip', { reason: warm ? 'local-cache' : 'unresolved-official-selection' });
                } else {
                    note('experiment:read-ahead', tag);
                    // Separate, one-shot raw response escrow; the application's pending URL map is untouched.
                    // HTTP no-store is fixture policy; production lacks a shared dataset epoch fence.
                    const promise = fetch(opening, { cache: 'default', credentials: 'same-origin' })
                        .then(response => {
                            if (!response.ok) throw new Error('HTTP ' + response.status);
                            return response.json();
                        })
                        .then(value => {
                            note('experiment:read-complete');
                            return { ok: true, value };
                        }, error => {
                            note('experiment:read-failed', { error: String(error) });
                            return { ok: false, error };
                        });
                    held = { tag, promise };
                }
                return cardsPromise;
            }
            if (held && url.startsWith('/api/opening-events?')) {
                const { tag, promise } = held;
                held = null;
                const now = identity(url);
                if (now.url === tag.url && now.key === tag.key && now.revision === tag.revision) {
                    note('experiment:consume-read-ahead', now);
                    return promise.then(result => {
                        if (!result.ok) throw result.error; // Original consumer handles failure, no duplicate request.
                        return result.value;
                    });
                }
                note('experiment:discard-scope', { captured: tag, current: now });
            }
            return basePublic(url);
        };
    }, { capture: true, once: true });
}
