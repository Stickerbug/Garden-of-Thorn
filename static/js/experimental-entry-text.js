/* Keep the garden's painted captions on their original scales. */
(() => {
    'use strict';

    const frames = new WeakMap();

    function paint(canvas, width, height, key, draw) {
        if (!(width > 0 && height > 0)) return false;
        const pageZoom = window.GtnExperimentalUi?.layoutViewport()?.zoom || 1;
        const density = Math.round((window.devicePixelRatio || 1) / pageZoom * 1000) / 1000;
        const scale = Math.max(1, Math.min(density, 2));
        const previous = frames.get(canvas);
        if (previous && previous.key === key && previous.width === width && previous.height === height && previous.scale === scale) {
            return true;
        }
        const context = canvas.getContext('2d');
        if (!context) return false;
        const pixelWidth = Math.ceil(width * scale);
        const pixelHeight = Math.ceil(height * scale);
        if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
        if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
        context.setTransform(pixelWidth / width, 0, 0, pixelHeight / height, 0, 0);
        context.clearRect(0, 0, width, height);
        context.save();
        try {
            draw(context);
        } catch {
            frames.delete(canvas);
            return false;
        } finally {
            context.restore();
        }
        frames.set(canvas, { key, width, height, scale });
        return true;
    }

    const root = document.documentElement;
    const view = document.getElementById('view-login');
    if (!view) return;

    const contrast = window.matchMedia('(forced-colors: active)');
    const nickname = document.getElementById('account-nickname-display');
    const hud = document.getElementById('pass-hud');
    const guestInput = document.getElementById('input-nickname');
    const nameSlot = document.getElementById('home-id-name');
    const tips = document.getElementById('gtn-tips');
    const notices = [document.getElementById('login-error'), document.getElementById('account-warning-banner')].filter(Boolean);
    const badgeButtons = Array.from(document.querySelectorAll('.top-action-buttons :is(.friends-top-btn, .changelog-top-btn)'));
    const nativeText = [
        guestInput, tips?.querySelector('.gtn-tips-panel'), tips?.querySelector('.gtn-tips-author'),
        ...notices,
    ].filter(Boolean).map((element) => ({ element }));
    nativeText.push(...badgeButtons.map((element) => ({ element, pseudo: '::after' })));
    const targets = [
        ['.title-main', '--entry-title-size', 'main'],
        ['.title-sub', '--entry-title-sub-size', 'sub'],
        ['#home-id-titles', '--entry-name-size', 'name'],
        ['#pass-hud-level', '--entry-pass-level-size', 'level'],
        ['#pass-hud-next-text', '--entry-pass-reward-size', 'reward'],
        ['#pass-hud-golden-text', '--entry-pass-reward-size', 'reward'],
        ['#pass-hud-xp', '--entry-pass-xp-size', 'xp'],
        ['#beta-mode-badge', '--entry-beta-size', 'label'],
        ['#btn-public-feedback-center', '--entry-tool-size', 'label'],
        ['#btn-open-about', '--entry-tool-size', 'label'],
        ['.home-copyright', '--entry-footer-size', 'footer'],
        ['.home-icp', '--entry-footer-size', 'footer'],
        ['#status-text', '--entry-status-size', 'status'],
    ].map(([selector, size, kind]) => ({ host: document.querySelector(selector), size, kind }))
        .filter(({ host }) => host);
    const titleBounds = new WeakMap();
    const makeLayer = (tag) => {
        const element = document.createElement(tag);
        element.setAttribute('aria-hidden', 'true');
        return element;
    };

    const guestRuler = makeLayer('span');
    guestRuler.style.cssText = 'position:absolute;inset:0 auto auto 0;visibility:hidden;width:var(--entry-name-size);height:0';
    let currencyValues = [];

    function syncNativeText(enabled) {
        if (!CSS.supports('zoom', '1')) return;
        if (enabled && !currencyValues.length) {
            currencyValues = Array.from(document.querySelectorAll('#dew-hud [data-dew-hud-value]'), (element) => ({ element }));
        }
        // Preserve native text input and links while compensating for the browser's rendered font size.
        for (const { element, pseudo } of [...nativeText, ...currencyValues]) {
            const active = enabled && (!pseudo || element.classList.contains('has-badge')) && element.getClientRects().length
                && (!tips?.contains(element) || tips.dataset.view === view.id);
            if (!active) {
                element.style.removeProperty('--entry-font-zoom');
                continue;
            }
            const style = getComputedStyle(element, pseudo);
            let size = parseFloat(style.getPropertyValue('--entry-native-text-size'));
            if (element === guestInput && nameSlot?.contains(guestInput)) {
                if (!guestRuler.parentNode) nameSlot.appendChild(guestRuler);
                size = parseFloat(getComputedStyle(guestRuler).width);
            }
            const actual = parseFloat(style.fontSize);
            const zoom = size > 0 && actual > 0 ? String(Math.round(size / actual * 1e5) / 1e5) : '';
            if (element.style.getPropertyValue('--entry-font-zoom') !== zoom) {
                element.style.setProperty('--entry-font-zoom', zoom);
            }
        }
    }

    function prepare(target) {
        const { host, kind, size } = target;
        if (!target.canvas) {
            target.canvas = makeLayer('canvas');
            target.canvas.className = 'garden-painted-layer';
            target.canvas.hidden = true;
            target.probe = makeLayer('span');
            target.probe.style.cssText = `position:absolute;display:block;visibility:hidden;pointer-events:none;inset:0 auto auto 0;width:var(${size});height:0`;
        }
        if (kind === 'name') {
            target.source = nickname;
        } else if (target.source?.parentNode !== host) {
            target.source = document.createElement('span');
            target.source.append(...Array.from(host.childNodes).filter((node) => node !== target.canvas && node !== target.probe));
            host.prepend(target.source);
        }
        target.source.dataset.gardenTextSource = '';
        if (target.canvas.parentNode !== host) host.append(target.canvas, target.probe);
    }

    function styleFor(element) {
        const style = getComputedStyle(element);
        return {
            family: style.fontFamily,
            weight: style.fontWeight,
            color: style.color,
            gradient: element.classList.contains('title-paint-gradient') ? style.backgroundImage : '',
            badge: element.classList.contains('reputation-badge') ? style.backgroundColor : '',
        };
    }

    function selectFont(context, style, size, spacing = 0) {
        context.font = `${style.weight} ${style.badge ? size * .75 : size}px ${style.family}`;
        if ('letterSpacing' in context) context.letterSpacing = `${spacing}px`;
    }

    function compactText(context, text, width) {
        if (context.measureText(text).width <= width) return text;
        const glyphs = Array.from(text);
        while (glyphs.length && context.measureText(`${glyphs.join('')}…`).width > width) glyphs.pop();
        return glyphs.length ? `${glyphs.join('')}…` : '…';
    }

    function drawPlain(target, context, text, style, size, width, height) {
        const { host, kind } = target;
        const title = kind === 'main' || kind === 'sub';
        const outlined = title || kind === 'footer';
        const spacing = kind === 'main' ? -.025 : kind === 'sub' ? .12 : 0;
        selectFont(context, style, size, spacing * size + (kind === 'xp' ? .2 : 0));
        if (title) {
            const measured = context.measureText(text).width;
            const fitted = Math.min(size, size * Math.max(1, width - 4) / Math.max(1, measured));
            selectFont(context, style, fitted, spacing * fitted);
            titleBounds.set(host, Math.ceil(context.measureText(text).width) + 3);
            context.shadowColor = '#392719';
            context.shadowBlur = 4;
            context.shadowOffsetY = 3;
        } else if (kind === 'level' || kind === 'xp') {
            const measured = context.measureText(text).width;
            selectFont(context, style, Math.min(size, size * width / Math.max(1, measured)));
            context.shadowColor = kind === 'level' ? 'rgba(255, 255, 255, .7)' : 'rgba(0, 0, 0, .5)';
            context.shadowOffsetY = 1;
            context.shadowBlur = kind === 'xp' ? 2 : 0;
        }
        context.fillStyle = style.color;
        context.textAlign = outlined ? 'left' : 'center';
        context.textBaseline = 'middle';
        const x = outlined ? 1 : width / 2;
        if (kind === 'reward' || kind === 'footer' || kind === 'status') {
            text = compactText(context, text, width - 2);
        }
        if (outlined) {
            context.strokeStyle = '#423022';
            context.lineWidth = title ? 2 : 1.2;
            context.lineJoin = 'round';
            context.strokeText(text, x, height / 2);
        }
        context.fillText(text, x, height / 2);
    }

    function nameRuns(source) {
        const result = [];
        const walker = document.createTreeWalker(source, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            if (!node.textContent) continue;
            result.push({
                ...styleFor(node.parentElement),
                text: node.textContent,
                nickname: !!node.parentElement.closest('.player-name-value'),
            });
        }
        return result;
    }

    function richWidth(context, run, text, size) {
        selectFont(context, run, size);
        return context.measureText(text).width + (run.badge ? size * .7 : 0);
    }

    const nameLineHeight = 1.16;
    const nameSegmenter = typeof Intl.Segmenter === 'function'
        ? new Intl.Segmenter(undefined, { granularity: 'grapheme' }) : null;

    function wrapName(context, runs, size, width, limit, keepSegments) {
        const lines = [[]];
        let remaining = width;
        for (const run of runs) {
            const fullWidth = richWidth(context, run, run.text, size);
            if (fullWidth <= remaining || (fullWidth <= width && (keepSegments || run.badge))) {
                // Keep paint segments and badges intact whenever they fit on a line.
                if (fullWidth > remaining) {
                    if (lines.length === limit) return null;
                    lines.push([]);
                    remaining = width;
                }
                lines.at(-1).push(run);
                remaining -= fullWidth;
                continue;
            }
            if (run.badge) return null;
            const glyphs = nameSegmenter
                ? Array.from(nameSegmenter.segment(run.text), ({ segment }) => segment)
                : Array.from(run.text);
            let part = '';
            for (const glyph of glyphs) {
                if (context.measureText(part + glyph).width > remaining) {
                    if (lines.length === limit || context.measureText(glyph).width > width) return null;
                    if (part) lines.at(-1).push({ ...run, text: part });
                    lines.push([]);
                    remaining = width;
                    part = '';
                }
                part += glyph;
            }
            if (part) {
                lines.at(-1).push({ ...run, text: part });
                remaining -= context.measureText(part).width;
            }
        }
        return lines;
    }

    function nameLines(context, runs, size, width, height) {
        const minimum = Math.min(size, 11);
        const fit = (parts) => {
            for (let font = size; ; font = Math.max(minimum, font - .5)) {
                const limit = Math.max(1, Math.min(3, Math.floor((height - 3) / (font * nameLineHeight))));
                const lines = wrapName(context, parts, font, width, limit, true)
                    || wrapName(context, parts, font, width, limit, false);
                if (lines) return { size: font, lines };
                if (font === minimum) return null;
            }
        };
        const full = fit(runs);
        if (full) return full;

        // The real button keeps the whole decorated name. If the frame cannot
        // fit every title at a readable size, give the nickname the space.
        const identity = runs.some((run) => run.nickname) ? runs.filter((run) => run.nickname || run.badge) : runs;
        const shortened = fit(identity);
        if (shortened) return shortened;

        const identityWidth = identity.reduce((sum, run) => sum + richWidth(context, run, run.text, minimum), 0);
        return { size: minimum * Math.min(1, width / Math.max(1, identityWidth)), lines: [identity] };
    }

    function nameColor(context, run, left, center, width, size) {
        const fallback = run.color === 'rgba(0, 0, 0, 0)' ? '#29241d' : run.color;
        const match = /^linear-gradient\(([-\d.]+)deg,\s*(.*)\)$/.exec(run.gradient);
        if (!match) return fallback;
        const colors = match[2].match(/(?:rgba?|hsla?|oklab|oklch|color)\([^)]*\)|#[0-9a-f]+|\b[a-z]+\b/gi);
        if (!colors || colors.length < 2) return fallback;
        const angle = Number(match[1]) * Math.PI / 180;
        const dx = Math.sin(angle);
        const dy = -Math.cos(angle);
        const span = (width * Math.abs(dx) + size * Math.abs(dy)) / 2;
        const middle = left + width / 2;
        const gradient = context.createLinearGradient(middle - dx * span, center - dy * span,
            middle + dx * span, center + dy * span);
        colors.forEach((color, index) => gradient.addColorStop(index / (colors.length - 1), color));
        return gradient;
    }

    function drawName(context, runs, size, width, height) {
        const layout = nameLines(context, runs, size, Math.max(1, width - 10), height);
        const lineSize = layout.size;
        const lineHeight = lineSize * nameLineHeight;
        context.textBaseline = 'middle';
        for (const [index, line] of layout.lines.entries()) {
            const widths = line.map((run) => richWidth(context, run, run.text, lineSize));
            let x = (width - widths.reduce((sum, value) => sum + value, 0)) / 2;
            const y = height / 2 + (index - (layout.lines.length - 1) / 2) * lineHeight;
            line.forEach((run, runIndex) => {
                const span = widths[runIndex];
                if (run.badge) {
                    context.fillStyle = run.badge;
                    context.beginPath();
                    if (context.roundRect) context.roundRect(x, y - lineSize / 2, span - lineSize * .25, lineSize, 3);
                    else context.rect(x, y - lineSize / 2, span - lineSize * .25, lineSize);
                    context.fill();
                }
                selectFont(context, run, lineSize);
                context.fillStyle = nameColor(context, run, x, y, span, lineSize);
                context.fillText(run.text, x + (run.badge ? lineSize * .22 : 0), y);
                x += span;
            });
        }
    }

    let fontVersion = 0;
    let observing = false;
    function sync() {
        const enabled = root.dataset.uiShell === 'experimental' && !view.classList.contains('hidden') && !contrast.matches;
        if (enabled !== observing) {
            observing = enabled;
            if (enabled) observeText();
            else changes.disconnect();
        }
        syncNativeText(enabled);
        for (const target of targets) {
            const { host, kind } = target;
            const visible = enabled && host.getClientRects().length && (kind !== 'name' || nickname?.parentNode === host);
            if (!visible) {
                host.removeAttribute('data-garden-text-painted');
                if (target.canvas) target.canvas.hidden = true;
                continue;
            }
            prepare(target);
            const text = target.source.textContent.trim().replace(/\s+/g, ' ');
            if (!text) {
                host.removeAttribute('data-garden-text-painted');
                target.canvas.hidden = true;
                continue;
            }
            const size = parseFloat(getComputedStyle(target.probe).width) || parseFloat(getComputedStyle(host).fontSize);
            const style = styleFor(target.source);
            if (kind === 'footer' || kind === 'label') {
                const context = target.canvas.getContext('2d');
                if (!context) continue;
                context.save();
                selectFont(context, style, size);
                const width = Math.ceil(context.measureText(text).width) + 2;
                context.restore();
                const hostStyle = getComputedStyle(host);
                const outerWidth = width + ['paddingLeft', 'paddingRight', 'borderLeftWidth', 'borderRightWidth']
                    .reduce((sum, name) => sum + parseFloat(hostStyle[name]), 0);
                host.style.setProperty('--entry-ink-width', `${outerWidth}px`);
            }
            host.dataset.gardenTextPainted = '';
            const width = host.clientWidth;
            const height = host.clientHeight;
            const runs = kind === 'name' ? nameRuns(target.source) : null;
            const key = JSON.stringify([fontVersion, size, text, runs || style]);
            const painted = paint(target.canvas, width, height, key, (context) => {
                if (runs) drawName(context, runs, size, width, height);
                else drawPlain(target, context, text, style, size, width, height);
            });
            host.toggleAttribute('data-garden-text-painted', painted);
            target.canvas.hidden = !painted;
        }
        changes.takeRecords();
    }

    function bounds(element) {
        const width = titleBounds.get(element);
        if (!width || !element.hasAttribute('data-garden-text-painted')) return null;
        const { left, top, right, bottom } = element.getBoundingClientRect();
        const scale = (right - left) / Math.max(1, element.clientWidth);
        return { left, top, right: Math.min(right, left + width * scale), bottom };
    }

    let frame = 0;
    function schedule() {
        if (frame) return;
        frame = window.requestAnimationFrame(() => {
            frame = 0;
            sync();
        });
    }

    const changes = new MutationObserver(schedule);
    const content = { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class', 'hidden', 'style'] };
    function observeText() {
        for (const { host } of targets) changes.observe(host, content);
        if (hud) changes.observe(hud, { attributes: true, attributeFilter: ['hidden'] });
        for (const reward of hud?.querySelectorAll('.pass-hud-next, .pass-hud-golden') ?? []) changes.observe(reward, content);
        if (guestInput) changes.observe(guestInput, { attributes: true, attributeFilter: ['class'] });
        for (const element of notices) changes.observe(element, content);
        for (const element of badgeButtons) changes.observe(element, { attributes: true, attributeFilter: ['class', 'data-badge'] });
    }

    const shell = new MutationObserver(schedule);
    shell.observe(root, { attributes: true, attributeFilter: ['data-ui-shell', 'data-theme', 'lang', 'class'] });
    shell.observe(view, { attributes: true, attributeFilter: ['class'] });
    if (tips) shell.observe(tips, { attributes: true, attributeFilter: ['class', 'data-view'] });
    if (window.ResizeObserver) {
        const sizes = new ResizeObserver(schedule);
        for (const { host } of targets) sizes.observe(host);
        const fontRuler = makeLayer('span');
        fontRuler.textContent = 'MMMM';
        fontRuler.style.cssText = 'position:absolute;inset:0 auto auto 0;visibility:hidden;pointer-events:none;width:max-content;white-space:nowrap;font:10px/1 Arial';
        view.appendChild(fontRuler);
        sizes.observe(fontRuler);
    }
    window.addEventListener('resize', schedule);
    window.addEventListener('focus', schedule);
    window.addEventListener('pageshow', schedule);
    document.addEventListener('DOMContentLoaded', schedule, { once: true });
    document.addEventListener('visibilitychange', schedule);
    contrast.addEventListener?.('change', schedule);
    document.fonts?.addEventListener?.('loadingdone', () => { fontVersion += 1; schedule(); });
    document.fonts?.ready.then(() => { fontVersion += 1; schedule(); });
    window.GTNExperimentalEntryText = { paint, sync, bounds };
    schedule();
})();
