(() => {
    const epoch = 1700000000000;
    let now = epoch;
    let timerId = 0;
    let heightReads = 0;
    const timers = new Map();
    const events = [];
    const pending = [];
    const originalRect = Element.prototype.getBoundingClientRect;
    const measure = el => originalRect.call(el);
    Date.now = () => now;
    Element.prototype.getBoundingClientRect = function () {
        if (this.id === 'gtn-maintenance-banner') heightReads++;
        return measure(this);
    };
    window.setInterval = (callback, interval) => {
        const id = ++timerId;
        events.push(['set', id, interval, now - epoch]);
        timers.set(id, { callback, interval, due: now + interval });
        return id;
    };
    window.clearInterval = id => {
        events.push(['clear', id, now - epoch]);
        timers.delete(id);
    };
    window.fetch = (url, options) => new Promise((resolve, reject) => {
        events.push(['fetch', url, options, now - epoch, document.readyState, !!window.GtnMaintenanceBanner]);
        pending.push({ resolve, reject });
    });

    const settle = () => new Promise(resolve => setTimeout(resolve, 0));
    const quietFrame = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    window.bannerFixture = {
        mark() {
            events.push(['mark', document.readyState, !!window.GtnMaintenanceBanner]);
        },
        advance(ms) {
            const end = now + ms;
            for (;;) {
                const next = [...timers.values()].filter(timer => timer.due <= end)
                    .sort((a, b) => a.due - b.due)[0];
                if (!next) break;
                now = next.due;
                next.due += next.interval;
                next.callback();
            }
            now = end;
        },
        async reply({ kind, payload, index = 0 }) {
            const [item] = pending.splice(index, 1);
            if (!item) throw new Error('Expected a pending synthetic fetch');
            if (kind === 'network') item.reject(new Error('synthetic network failure'));
            else item.resolve({ ok: kind !== 'http', json() {
                events.push(['json', kind, now - epoch]);
                return kind === 'decode' ? Promise.reject(new SyntaxError('synthetic malformed JSON')) : Promise.resolve(payload);
            } });
            await settle();
        },
        async snapshot() {
            await quietFrame();
            const node = document.getElementById('gtn-maintenance-banner');
            if (node) await Promise.all(node.getAnimations().map(animation => animation.finished));
            await quietFrame();
            return {
                html: node && node.outerHTML,
                hidden: node && node.hidden,
                display: node && getComputedStyle(node).display,
                text: node && node.firstElementChild.textContent,
                clock: node && node.lastElementChild.textContent,
                sequence: node && node.getAttribute('data-sequence'),
                expiry: node && node.getAttribute('data-expires-at'),
                aria: node && [node.getAttribute('role'), node.getAttribute('aria-live')],
                root: document.documentElement.className,
                heightVar: document.documentElement.style.getPropertyValue('--gtn-maintenance-h'),
                viewport: [innerWidth, innerHeight],
                box: node && measure(node).toJSON(),
                lifts: ['.home-footer', '#gtn-tips', '#phase-chat-panel'].map(sel => getComputedStyle(document.querySelector(sel)).translate),
                heightReads,
                pending: pending.length,
                api: Object.keys(window.GtnMaintenanceBanner),
                timers: [...timers].map(([id, timer]) => [id, timer.interval, timer.due - epoch]),
                events: events.slice()
            };
        }
    };
})();
