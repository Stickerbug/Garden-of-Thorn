/* 实验性 UI 开关（实验版界面外壳）
 * - 管理开关、外壳属性和各页面按需加载的实验样式。
 * - 独立保存到 gtn_ui_shell，不影响对局界面风格 gtn_ui_style；
 *   关掉开关即回到原版界面，不清空牌组、旅程或帐号偏好。
 * - 仅管理员 / staff / tester 可在设置里看到并勾选；无权限时强制回落原版。 */
(function () {
    'use strict';

    var SHELL_KEY = 'gtn_ui_shell';
    var SHELL_EXPERIMENTAL = 'experimental';
    var SHELL_STANDARD = 'standard';
    var ROLE_ALLOWED = { admin: true, staff: true, tester: true };
    var ROW_ID = 'settings-experimental-ui-row';
    var INPUT_ID = 'settings-experimental-ui';
    var optionalStyles = Array.prototype.map.call(
        document.querySelectorAll('meta[name="gtn-experimental-style"]'), function (marker) {
            var style = document.createElement('link');
            style.rel = 'stylesheet';
            style.href = marker.content;
            style.setAttribute('blocking', 'render');
            return style;
        }
    );

    const root = document.documentElement;
    const viewport = document.querySelector('meta[name="viewport"]');
    const originalViewport = viewport?.content;
    const touchViewport = window.matchMedia('(pointer: coarse)');
    const portraitViewport = window.matchMedia('(orientation: portrait)');
    const client = window.navigator;
    const agent = client?.userAgent || '';
    const mobileBrowser = client?.userAgentData?.mobile === true
        || client?.userAgentData?.platform === 'Android'
        || /Android|iPhone|iPad|iPod/.test(agent)
        || (client?.platform === 'MacIntel' && client.maxTouchPoints > 1);
    const desktopBrowser = !mobileBrowser
        && (client?.userAgentData?.mobile === false || /Windows NT|Macintosh|X11|CrOS/.test(agent));
    let useTouchLayout = mobileBrowser;
    const viewportStyle = document.createElement('link');
    const viewportStyleUrl = new URL(document.currentScript.src);
    viewportStyleUrl.pathname = '/static/css/experimental-viewport.css';
    viewportStyle.rel = 'stylesheet';
    viewportStyle.href = viewportStyleUrl.href;
    viewportStyle.setAttribute('blocking', 'render');
    const viewportOptions = (originalViewport || '').split(',').map(option => option.trim()).filter(option =>
        option && !/^(width|initial-scale|minimum-scale|maximum-scale|user-scalable)\s*=/i.test(option),
    );
    const changedText = new Set();
    const adjustedStyles = new WeakMap();
    let fontProbes;
    let fontProbeObserver;
    let textObserver;
    let fontFrame = 0;
    let fontMinimum = 1;
    let fontScale = 1;
    let desktopZoom = 1;
    let desktopDisplay = '';
    let desktopDensity = 1;
    let desktopWidthRatio = 1;
    let desktopResolution;
    let mobileLayout;
    let mobileViewportSample;
    let layoutStylesActive = false;
    const layoutSheets = new WeakMap();
    const mobileWidth = 'var(--gtn-mobile-stage-width)';
    const mobileHeight = 'var(--gtn-mobile-stage-height)';
    const viewportLength = /(-?(?:\d*\.)?\d+)((?:[dsl])?v(?:min|max|[whib]))\b/g;
    const viewportCondition = /\([^()]*\)/g;
    const viewportDimension = /(?:^|[\s(])(?:(?:min|max)-)?(?:width|height)(?=\s|:|[<>=)])/;
    const zoomLevels = [.25, 1 / 3, .5, 2 / 3, .75, .8, .9, 1, 1.1, 1.2, 1.25, 4 / 3, 1.5, 1.7, 1.75, 2, 2.4, 2.5, 3, 4, 5];

    const storage = window.GTNClientStorage.create({ beta: !!window.__GTN_BETA_MODE__ });
    window.GTN_STORAGE ||= storage;

    function readShell() {
        return storage.getItem(SHELL_KEY) === SHELL_EXPERIMENTAL ? SHELL_EXPERIMENTAL : SHELL_STANDARD;
    }

    function writeShell(value) {
        storage.setItem(SHELL_KEY, value);
    }

    function roleOf(account) {
        if (!account) return '';
        return String(account.role_type || account.role || '').toLowerCase();
    }

    function isAvailable(account) {
        return !!ROLE_ALLOWED[roleOf(account)];
    }

    function isEnabled() {
        return readShell() === SHELL_EXPERIMENTAL;
    }

    function fontAdjustment(style) {
        const intended = parseFloat(style.getPropertyValue('--gtn-designed-font-size'));
        if (!Number.isFinite(intended) || intended < 0) return '';
        const enlarged = Math.max(intended * fontScale, fontMinimum);
        if (Math.abs(intended - enlarged) < .01) return '';
        return `${(100 * intended / enlarged).toFixed(5)}%`;
    }

    function applyTextMetrics() {
        fontFrame = 0;
        const roots = Array.from(changedText);
        changedText.clear();
        const measurements = [];
        for (const scope of roots) {
            if (!scope.isConnected || roots.some(other => other !== scope && other.contains(scope))) continue;
            for (const element of [scope, ...scope.querySelectorAll('*')]) {
                if (!element.style || element.matches('head, head *, script, style, img, canvas, [data-gtn-font-probe]')) continue;
                if (element.ownerSVGElement && !element.matches('text, tspan')) continue;
                const metrics = [['--gtn-font-adjust', fontAdjustment(getComputedStyle(element))]];
                for (const side of ['before', 'after']) {
                    const style = getComputedStyle(element, '::' + side);
                    const text = /^["']\s*[^"'\s]/.test(style.content);
                    metrics.push([`--gtn-font-${side}`, text ? fontAdjustment(style) : '']);
                }
                if (element.matches('input[placeholder], textarea[placeholder]')) {
                    metrics.push(['--gtn-font-placeholder', fontAdjustment(getComputedStyle(element, '::placeholder'))]);
                }
                measurements.push([element, metrics]);
            }
        }
        // Measure the rendered tree first so text updates do not cause one reflow per label.
        for (const [element, metrics] of measurements) {
            let changed = false;
            for (const [property, ratio] of metrics) {
                if (element.style.getPropertyValue(property) === ratio) continue;
                if (ratio) element.style.setProperty(property, ratio);
                else element.style.removeProperty(property);
                changed = true;
            }
            if (changed) adjustedStyles.set(element, element.getAttribute('style'));
        }
    }

    function scheduleTextMetrics(scope) {
        if (!(scope instanceof Element) || changedText.has(root)) return;
        if (scope === root) changedText.clear();
        changedText.add(scope);
        if (!fontFrame) fontFrame = requestAnimationFrame(applyTextMetrics);
    }

    function onTextChanged(mutations) {
        for (const mutation of mutations) {
            const element = mutation.target;
            if (mutation.type === 'attributes' && mutation.attributeName === 'style'
                && adjustedStyles.get(element) === element.getAttribute('style')) continue;
            scheduleTextMetrics(element);
        }
    }

    function syncBrowserTextMetrics() {
        if (!document.body || root.dataset.uiShell !== SHELL_EXPERIMENTAL) {
            textObserver?.disconnect();
            fontProbeObserver?.disconnect();
            fontProbes?.forEach(probe => probe.remove());
            fontProbes = null;
            if (fontFrame) cancelAnimationFrame(fontFrame);
            fontFrame = 0;
            changedText.clear();
            return;
        }
        if (!fontProbes) {
            fontProbes = [1, 100].map(size => {
                const probe = document.createElement('span');
                probe.dataset.gtnFontProbe = '';
                probe.setAttribute('aria-hidden', 'true');
                probe.style.cssText = 'position:fixed;left:-200px;top:0;visibility:hidden;pointer-events:none;white-space:nowrap;'
                    + `font:${size}px/1 Arial !important;-webkit-text-size-adjust:none !important;text-size-adjust:none !important;`;
                probe.textContent = 'M';
                document.body.append(probe);
                return probe;
            });
            if (window.ResizeObserver) {
                fontProbeObserver = new ResizeObserver(syncBrowserTextMetrics);
                fontProbes.forEach(probe => fontProbeObserver.observe(probe));
            }
        }
        const [minimum, sample] = fontProbes.map(probe => parseFloat(getComputedStyle(probe).fontSize));
        const wasAdjusted = fontMinimum > 1.01 || Math.abs(fontScale - 1) > .001;
        fontMinimum = minimum || 1;
        fontScale = sample ? sample / 100 : 1;
        const needsAdjustment = fontMinimum > 1.01 || Math.abs(fontScale - 1) > .001;
        if (needsAdjustment || wasAdjusted) scheduleTextMetrics(root);
        if (needsAdjustment) {
            if (!textObserver && window.MutationObserver) textObserver = new MutationObserver(onTextChanged);
            textObserver?.observe(root, {
                subtree: true, childList: true, attributes: true,
                attributeFilter: ['class', 'style', 'hidden', 'open', 'placeholder', 'lang', 'data-theme', 'data-ui-style'],
            });
        } else {
            textObserver?.disconnect();
        }
    }

    function desktopPageZoom() {
        const { screen, devicePixelRatio, outerWidth, innerWidth, visualViewport } = window;
        if (!outerWidth || !innerWidth || !devicePixelRatio) return 1;
        const display = `${screen.width}:${screen.height}`;
        const contentWidth = visualViewport?.width * visualViewport?.scale || innerWidth;
        const widthRatio = outerWidth / contentWidth;
        if (!desktopDisplay) {
            // The browser reports the full window here, including any sidebar.
            const closest = zoomLevels.reduce((best, level) =>
                Math.abs(level - widthRatio) < Math.abs(best - widthRatio) ? level : best, 1);
            desktopDensity = devicePixelRatio / closest;
        } else if (display !== desktopDisplay) {
            const predictedChange = devicePixelRatio / desktopDensity / desktopZoom;
            const widthChange = widthRatio / desktopWidthRatio;
            if (Math.abs(widthChange / predictedChange - 1) > .08) {
                // Moving to another display can change the base pixel density without page zoom.
                desktopDensity = devicePixelRatio / desktopZoom;
            }
        }
        // Keep the density reference when the browser resizes its content area around a sidebar.
        desktopDisplay = display;
        desktopWidthRatio = widthRatio;
        return devicePixelRatio / desktopDensity;
    }

    function layoutSheetRules(sheet) {
        if (layoutSheets.has(sheet)) return layoutSheets.get(sheet);
        let rules;
        try { rules = sheet.cssRules; } catch { return null; }
        if (!rules) return null;
        const lengths = [];
        const queries = [];
        function visit(children) {
            for (const rule of children) {
                if (rule.type === CSSRule.MEDIA_RULE && viewportDimension.test(rule.conditionText)) {
                    queries.push([rule.media, rule.media.mediaText]);
                }
                if (rule.style) for (const property of Array.from(rule.style)) {
                    const value = rule.style.getPropertyValue(property);
                    const desktop = value.replace(viewportLength, length => `calc(${length} * var(--gtn-desktop-page-zoom))`);
                    if (desktop === value) continue;
                    const mobile = value.replace(viewportLength, (_, size, unit) => {
                        const suffix = unit.replace(/^[dsl]?v/, '');
                        const dimension = suffix === 'min' || suffix === 'max'
                            ? `${suffix}(${mobileWidth}, ${mobileHeight})`
                            : suffix === 'w' || suffix === 'i' ? mobileWidth : mobileHeight;
                        return `calc(${Number(size) / 100} * ${dimension})`;
                    });
                    lengths.push({ style: rule.style, property, native: value, desktop, mobile, priority: rule.style.getPropertyPriority(property) });
                }
                if (rule.cssRules) visit(rule.cssRules);
            }
        }
        visit(rules);
        const result = { lengths, queries, mode: 'native', widthScale: 1, heightScale: 1 };
        layoutSheets.set(sheet, result);
        return result;
    }

    function syncDesktopViewport(enabled) {
        if (!enabled || !desktopResolution?.matches) {
            desktopResolution?.removeEventListener?.('change', syncPresentation);
            desktopResolution = enabled && window.devicePixelRatio
                ? window.matchMedia(`(resolution: ${window.devicePixelRatio}dppx)`) : null;
            desktopResolution?.addEventListener?.('change', syncPresentation);
        }
        const zoom = enabled && window.CSS?.supports('zoom', '1') ? desktopPageZoom() : 1;
        if (!enabled) desktopDisplay = '';
        if (Math.abs(zoom - 1) < .001 && desktopZoom === 1) return;
        desktopZoom = Math.abs(zoom - 1) < .001 ? 1 : zoom;
        const property = '--gtn-desktop-page-zoom';
        if (desktopZoom === 1) root.style.removeProperty(property);
        else if (root.style.getPropertyValue(property) !== String(desktopZoom)) root.style.setProperty(property, String(desktopZoom));
    }

    function syncLayoutStyles() {
        const mode = mobileLayout ? 'mobile' : desktopZoom === 1 ? 'native' : 'desktop';
        const active = mode !== 'native';
        if (!active && !layoutStylesActive) return;
        layoutStylesActive = active;
        const widthScale = mobileLayout ? window.innerWidth / mobileLayout.width : 1 / desktopZoom;
        const heightScale = mobileLayout ? window.innerHeight / mobileLayout.height : 1 / desktopZoom;
        for (const sheet of document.styleSheets) {
            const rules = active ? layoutSheetRules(sheet) : layoutSheets.get(sheet);
            if (!rules || (rules.mode === mode && rules.widthScale === widthScale && rules.heightScale === heightScale)) continue;
            if (rules.mode !== mode) {
                for (const length of rules.lengths) {
                    length.style.setProperty(length.property, length[mode], length.priority);
                }
            }
            for (const [media, original] of rules.queries) {
                media.mediaText = !active ? original : original.replace(viewportCondition, condition => {
                    if (!viewportDimension.test(condition)) return condition;
                    const scale = /\bheight\b/.test(condition) ? heightScale : widthScale;
                    return condition.replace(/(\d+(?:\.\d+)?)(px|em|rem)\b/g, (_, size, unit) =>
                        `${Number((Number(size) * scale).toFixed(5))}${unit}`);
                });
            }
            rules.mode = mode;
            rules.widthScale = widthScale;
            rules.heightScale = heightScale;
        }
    }

    function setMobileLayout(layout) {
        if (!layout && !mobileLayout) return;
        if (Boolean(layout) !== Boolean(mobileLayout)) root.toggleAttribute('data-gtn-mobile-stage', Boolean(layout));
        if (!layout) mobileViewportSample = null;
        mobileLayout = layout;
        const properties = {
            '--gtn-mobile-stage-width': layout && `${layout.width}px`,
            '--gtn-mobile-stage-height': layout && `${layout.height}px`,
            '--gtn-mobile-page-zoom': layout && String(layout.zoom),
        };
        for (const [key, value] of Object.entries(properties)) {
            if (!value) root.style.removeProperty(key);
            else if (root.style.getPropertyValue(key) !== value) root.style.setProperty(key, value);
        }
    }

    function syncViewport() {
        const enabled = root.dataset.uiShell === SHELL_EXPERIMENTAL;
        if (enabled && !viewportStyle.parentNode) document.head.appendChild(viewportStyle);
        if (!enabled) viewportStyle.remove();
        if (!viewport) return;

        let content = originalViewport;
        // Font preferences and input devices can change the primary pointer during a session.
        // Keep the original mobile stage once the browser has reported touch input.
        const usesMobileViewport = client?.maxTouchPoints > 0 && window.visualViewport?.scale < 1;
        useTouchLayout ||= !desktopBrowser && (touchViewport.matches || usesMobileViewport);
        syncDesktopViewport(enabled && !useTouchLayout);
        let layout = null;
        if (enabled && useTouchLayout) {
            const portrait = portraitViewport.matches;
            const width = portrait ? 540 : 1160;
            // Visual viewport width and scale change inversely during a pinch.
            const visual = window.visualViewport;
            const availableWidth = Math.round(visual?.width * visual?.scale) || window.screen.width;
            const availableHeight = Math.round(visual?.height * visual?.scale);
            if (availableWidth > 0 && availableHeight > 0 && window.CSS?.supports('zoom', '1')) {
                // Keep the browser viewport independent of the game's logical dimensions.
                content = ['width=device-width', 'initial-scale=1', ...viewportOptions].join(', ');
                const changingViewport = viewport.content !== content;
                const { devicePixelRatio, innerWidth } = window;
                if (changingViewport || mobileViewportSample?.availableWidth !== availableWidth
                    || mobileViewportSample?.devicePixelRatio !== devicePixelRatio
                    || mobileViewportSample?.innerWidth !== innerWidth) {
                    // Native zoom can change the viewport's base scale along with its width or pixel density.
                    // A pinch keeps those measurements stable and retains that base scale.
                    mobileViewportSample = { availableWidth, devicePixelRatio, innerWidth, scale: changingViewport ? 1 : visual.scale };
                }
                if (changingViewport) {
                    window.requestAnimationFrame?.(() => {
                        mobileViewportSample = null;
                        syncViewport();
                    });
                }
                const unitsPerPixel = width / availableWidth;
                layout = {
                    width,
                    height: Math.max(1, Math.floor(availableHeight * unitsPerPixel)),
                    zoom: unitsPerPixel * mobileViewportSample.scale,
                };
            } else {
                const initial = `initial-scale=${(availableWidth / width).toFixed(6)}`;
                content = [`width=${width}`, initial, ...viewportOptions].join(', ');
            }
            root.dataset.uiViewport = portrait ? 'portrait' : 'landscape';
        } else {
            delete root.dataset.uiViewport;
        }
        if (viewport.content !== content) viewport.content = content;
        setMobileLayout(layout);
        syncLayoutStyles();
    }

    function layoutViewport() {
        if (root.dataset.uiShell !== SHELL_EXPERIMENTAL) return null;
        if (mobileLayout) return mobileLayout;
        if (desktopZoom !== 1) {
            const visual = window.visualViewport;
            return {
                width: Math.round((visual ? visual.width * visual.scale : window.innerWidth) * desktopZoom),
                height: Math.round((visual ? visual.height * visual.scale : window.innerHeight) * desktopZoom),
                zoom: desktopZoom,
            };
        }
        return { width: window.innerWidth, height: window.innerHeight };
    }

    function layoutBounds(element) {
        const rect = element.getBoundingClientRect();
        const zoom = mobileLayout?.zoom ?? desktopZoom;
        if (zoom === 1) return rect;
        return new DOMRect(rect.x * zoom, rect.y * zoom, rect.width * zoom, rect.height * zoom);
    }

    function apply() {
        root.setAttribute('data-ui-shell', isEnabled() ? SHELL_EXPERIMENTAL : SHELL_STANDARD);
        syncViewport();
        syncBrowserTextMetrics();
    }

    function setEnabled(enabled) {
        writeShell(enabled ? SHELL_EXPERIMENTAL : SHELL_STANDARD);
        apply();
        // 两种外壳的 DOM 结构差异不只样式，整页重载最稳，也避免半切换状态。
        try {
            window.location.reload();
        } catch (err) {
            /* ignore */
        }
    }

    function isSignedIn(account) {
        if (!account || typeof account !== 'object') return false;
        return Boolean(account.user_id || account.id || account.username || account.username_lower);
    }

    function syncOptionalStyles(enabled) {
        optionalStyles.forEach(function (style) {
            if (enabled && !style.parentNode) document.head.appendChild(style);
            if (!enabled && style.parentNode) style.parentNode.removeChild(style);
        });
    }

    function syncAccount(account) {
        var available = isAvailable(account);
        var row = document.getElementById(ROW_ID);
        var input = document.getElementById(INPUT_ID);
        if (row) row.classList.toggle('hidden', !available);
        if (input) input.checked = isEnabled();
        // 只在「确实已登录但没有权限」时回落原版；游客对象与未恢复的登录态都保留
        // 上一次的选择，否则刷新时帐号还没恢复就会把开关冲掉。
        if (isSignedIn(account) && !available && isEnabled()) {
            writeShell(SHELL_STANDARD);
            apply();
        }
        syncOptionalStyles(available && isEnabled());
    }

    function onToggle(event) {
        if (!event || !event.target) return;
        if (event.target.id !== INPUT_ID) return;
        setEnabled(!!event.target.checked);
    }

    apply();
    touchViewport.addEventListener?.('change', syncViewport);
    portraitViewport.addEventListener?.('change', syncViewport);
    window.addEventListener('orientationchange', syncViewport);
    function syncPresentation() {
        syncViewport();
        syncBrowserTextMetrics();
    }

    window.addEventListener('resize', syncPresentation);
    window.addEventListener('pageshow', syncPresentation);
    window.visualViewport?.addEventListener?.('resize', () => {
        if (useTouchLayout && root.dataset.uiShell === SHELL_EXPERIMENTAL) syncViewport();
    }, { passive: true });
    viewportStyle.addEventListener?.('load', syncBrowserTextMetrics);
    document.addEventListener('DOMContentLoaded', syncPresentation);
    document.addEventListener('load', event => {
        if (event.target.rel === 'stylesheet') syncLayoutStyles();
    }, true);
    window.addEventListener('focus', syncPresentation);
    document.addEventListener('change', onToggle, true);

    window.GtnExperimentalUi = {
        KEY: SHELL_KEY,
        isEnabled: isEnabled,
        isAvailable: isAvailable,
        setEnabled: setEnabled,
        syncAccount: syncAccount,
        layoutViewport: layoutViewport,
        layoutBounds: layoutBounds,
        apply: apply
    };
})();

/* 第二批增强：公告筛选/搜索/逐条已读、商店购买确认。
 * 只在实验外壳启用时接管；关掉开关后完全回到原行为。 */
(function () {
    'use strict';

    const READ_KEY = 'gtn_ui_ann_read_v1';
    const shellOn = () => document.documentElement.dataset.uiShell === 'experimental';
    const labels = {
        zh: ['全部', '公告', '更新', '活动', '搜索标题与正文', '没有符合条件的条目。', '选择一条消息', '消息目录', '上一条', '下一条'],
        en: ['All', 'Notices', 'Updates', 'Events', 'Search titles and text', 'No matching messages.', 'Choose a message', 'Message list', 'Previous', 'Next'],
        fr: ['Tout', 'Annonces', 'Mises à jour', 'Événements', 'Chercher un titre ou un texte', 'Aucun résultat.', 'Choisir un message', 'Liste des messages', 'Précédent', 'Suivant'],
        ja: ['すべて', 'お知らせ', '更新', 'イベント', '見出しと本文を検索', '該当する項目がありません。', 'メッセージを選択', '一覧', '前へ', '次へ'],
    };

    function readSet() {
        try {
            const value = JSON.parse(window.GTN_STORAGE.getItem(READ_KEY) || '[]');
            return new Set(Array.isArray(value) ? value : []);
        } catch {
            return new Set();
        }
    }

    function itemKey(item) {
        const title = item.querySelector('.ann-title')?.textContent || '';
        return [item.dataset.kind || '', item.dataset.time || '', title].join('|');
    }

    function element(tag, className, text) {
        const node = document.createElement(tag);
        node.className = className;
        if (text) node.textContent = text;
        if (tag === 'button') node.type = 'button';
        return node;
    }

    function mountAnnouncementReader(pop, list) {
        const words = labels[document.documentElement.lang] || labels.en;
        const layout = element('div', 'xui-ann-layout');
        const directory = element('div', 'xui-ann-directory');
        const controls = element('div', 'xui-ann-tools');
        const tabs = element('div', 'xui-ann-tabs');
        const search = element('input', 'xui-ann-search');
        search.type = 'search';
        search.placeholder = words[4];
        search.setAttribute('aria-label', words[4]);
        const count = element('span', 'xui-ann-count');
        const empty = element('p', 'xui-ann-empty', words[5]);

        const reader = element('section', 'xui-ann-reader');
        const back = element('button', 'xui-ann-back', `‹ ${words[7]}`);
        const title = element('h3', 'xui-ann-heading', words[6]);
        title.tabIndex = -1;
        const meta = element('p', 'xui-ann-meta');
        const content = element('div', 'xui-ann-content');
        const footer = element('nav', 'xui-ann-navigation');
        const previous = element('button', 'xui-ann-previous', `‹ ${words[8]}`);
        const position = element('span', 'xui-ann-position');
        const next = element('button', 'xui-ann-next', `${words[9]} ›`);
        footer.append(previous, position, next);
        reader.append(back, title, meta, content, footer);

        pop.insertBefore(layout, list);
        controls.append(tabs, search, count);
        directory.append(controls, list, empty);
        layout.append(directory, reader);

        let selected = null;
        let filter = 'all';
        let matches = [];
        const read = readSet();
        const rows = () => Array.from(list.querySelectorAll(':scope > details.ann-item'));

        function select(item, focus = false) {
            const old = selected;
            const sameKey = old?.dataset.key === item?.dataset.key;
            const scrollTop = sameKey ? content.scrollTop : 0;
            if (old && old !== item) {
                const body = content.firstElementChild;
                if (body) old.appendChild(body);
                old.open = false;
            }
            selected = item || null;
            if (item) {
                item.open = true;
                const body = item.querySelector(':scope > .ann-body');
                if (body) content.appendChild(body);
                const key = itemKey(item);
                if (!read.has(key)) {
                    read.add(key);
                    window.GTN_STORAGE.setItem(READ_KEY, JSON.stringify(Array.from(read).slice(-400)));
                }
                item.classList.add('is-read');
            }
            layout.classList.toggle('has-article', Boolean(item));
            title.textContent = item?.querySelector('.ann-title')?.textContent || words[6];
            meta.textContent = item?.querySelector('.ann-meta')?.textContent || '';
            const index = matches.indexOf(item);
            footer.hidden = index < 0;
            previous.disabled = index <= 0;
            next.disabled = index < 0 || index >= matches.length - 1;
            position.textContent = index < 0 ? '' : `${index + 1} / ${matches.length}`;
            content.scrollTop = scrollTop;
            if (focus) title.focus({ preventScroll: true });
        }

        function refresh() {
            if (!shellOn()) return;
            const query = search.value.trim().toLowerCase();
            matches = rows().filter(item => {
                const kind = item.dataset.kind;
                const kindMatches = filter === 'all' || filter === kind
                    || (filter === 'events' && (kind === 'poll' || kind === 'chain'));
                const contentText = item === selected ? content.textContent : '';
                const matches = kindMatches && (!query || `${item.textContent} ${contentText}`.toLowerCase().includes(query));
                item.hidden = !matches;
                item.classList.toggle('is-read', read.has(itemKey(item)));
                return matches;
            });
            count.textContent = String(matches.length);
            empty.hidden = matches.length > 0;
            const current = selected && matches.find(item => item.dataset.key === selected.dataset.key);
            rows().forEach(item => { if (item !== current && item.open) item.open = false; });
            select(current);
        }

        ['all', 'announcement', 'changelog', 'events'].forEach((kind, index) => {
            const button = element('button', 'xui-ann-tab', words[index]);
            button.setAttribute('aria-pressed', String(kind === filter));
            button.addEventListener('click', () => {
                filter = kind;
                Array.from(tabs.children).forEach(tab => tab.setAttribute('aria-pressed', String(tab === button)));
                refresh();
            });
            tabs.appendChild(button);
        });
        search.addEventListener('input', refresh);
        list.addEventListener('click', event => {
            const summary = event.target.closest('.ann-summary');
            const item = summary?.parentElement;
            if (!shellOn() || item?.parentElement !== list) return;
            event.preventDefault();
            select(item, true);
        });
        back.addEventListener('click', () => {
            const summary = selected?.querySelector('.ann-summary');
            select(null);
            summary?.focus();
        });
        previous.addEventListener('click', () => select(matches[matches.indexOf(selected) - 1], true));
        next.addEventListener('click', () => select(matches[matches.indexOf(selected) + 1], true));

        const listObserver = new MutationObserver(refresh);
        listObserver.observe(list, { childList: true });
        const shellObserver = new MutationObserver(() => {
            if (shellOn()) return;
            select(null);
            rows().forEach(item => { item.hidden = false; });
            layout.before(list);
            layout.remove();
            listObserver.disconnect();
            shellObserver.disconnect();
        });
        shellObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-ui-shell'] });
        refresh();
    }

    function mountSuikaLayout() {
        const frame = document.querySelector('.sk-frame');
        const board = frame?.querySelector('.sk-main');
        const scores = frame?.querySelector('.sk-scores');
        const next = document.getElementById('sk-next-chip')?.closest('.sk-card');
        const chain = document.getElementById('sk-legend-grid')?.closest('.sk-card');
        const rank = document.getElementById('sk-rank-body')?.closest('.sk-card');
        const settings = document.getElementById('sk-anim')?.closest('.sk-card');
        const help = next?.nextElementSibling;
        const play = board?.querySelector('.sk-play');
        const canvas = play?.querySelector('.sk-canvas-holder');
        const chat = document.getElementById('sk-chat-toggle');
        if (!canvas || !scores || !next || !chain || !rank || !help || !settings || !chat) return;
        const viewport = window.matchMedia('(orientation: portrait)');

        const controls = element('nav', 'garden-suika-tabs');
        controls.setAttribute('aria-label', '排行榜、玩法和聊天');
        controls.appendChild(chat);
        rank.after(help, controls);
        chain.before(scores);
        const arena = element('div', 'garden-suika-board');
        canvas.before(arena);
        arena.appendChild(canvas);
        play.prepend(next);

        const preferences = element('details', 'garden-suika-settings');
        const settingsLabel = element('summary', 'garden-suika-settings-label', settings.querySelector('h2').textContent);
        preferences.append(settingsLabel, settings);
        frame.querySelector('.sk-topbar').appendChild(preferences);

        next.classList.add('garden-suika-next');
        chain.classList.add('garden-suika-chain');
        rank.classList.add('garden-suika-rank');
        help.classList.add('garden-suika-help');
        frame.classList.add('garden-suika-layout');

        const buttons = [rank, help].map(panel => {
            panel.id = panel === rank ? 'garden-suika-ranking' : 'garden-suika-rules';
            const button = element('button', 'sk-btn garden-suika-tab', panel.querySelector('h2').textContent);
            button.setAttribute('aria-controls', panel.id);
            controls.insertBefore(button, chat);
            return { panel, button };
        });
        let opened = null;
        function showPanels() {
            buttons.forEach(({ panel, button }) => {
                const visible = !viewport.matches || opened === panel;
                panel.hidden = !visible;
                button.setAttribute('aria-expanded', String(visible));
            });
        }
        buttons.forEach(({ panel, button }) => {
            button.addEventListener('click', () => {
                opened = opened === panel ? null : panel;
                showPanels();
                opened?.scrollIntoView({ block: 'nearest' });
            });
        });
        viewport.addEventListener('change', showPanels);
        showPanels();
    }

    var CONFIRM_SELECTOR = '[data-title-shop-buy], [data-player-skin-buy], [data-eye-style-buy], [data-mouth-style-buy], [data-background-buy]';

    function confirmPurchase(event) {
        var button = event.target && event.target.closest ? event.target.closest(CONFIRM_SELECTOR) : null;
        if (!button || button.disabled) return;
        if (button.dataset.xuiConfirmed === '1') {
            delete button.dataset.xuiConfirmed;
            return;
        }
        if (button.getAttribute('data-xui-skip-confirm') === '1') return;
        event.preventDefault();
        event.stopImmediatePropagation();
        var price = (button.textContent || '').replace(/\s+/g, ' ').trim();
        var card = button.closest('.title-shop-item');
        var name = card ? (card.querySelector('.title-shop-preview-name') || {}).textContent || '' : '';
        var message = (name ? name + '：' : '') + (price || '确认购买') + '\n购买后立即扣除，无法撤销。';
        var confirmFn = window.gameConfirm;
        var done = function (ok) {
            if (!ok) return;
            button.dataset.xuiConfirmed = '1';
            button.click();
        };
        if (typeof confirmFn === 'function') {
            confirmFn('确认购买', message).then(done);
        } else if (window.confirm(message)) {
            done(true);
        }
    }

    function init() {
        if (!shellOn()) return;
        const pop = document.getElementById('changelog-popover');
        const list = document.getElementById('ann-list');
        if (pop && list) mountAnnouncementReader(pop, list);
        mountSuikaLayout();
        document.addEventListener('click', event => {
            if (shellOn()) confirmPurchase(event);
        }, true);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
