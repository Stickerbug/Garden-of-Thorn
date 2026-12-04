// 左下角 Tips 小贴士。
// 数据：/static/data/tips.json（可编辑，随包发布）。
// 抽取：最近 50 条不重复 + 候选池内均匀随机；状态存 localStorage。
// 富文本：[[card:xxx]] / [[icon:xxx]] / [[status:xxx]] 复用 game.js 的 colorizeCardText，
//        卡牌 chip 的悬停预览由 bindInlineCardChips 绑定。
(function () {
    'use strict';

    var VIEWS = ['view-login', 'view-lobby', 'view-draft', 'view-event-select'];
    var STATE_KEY = 'gtn_tips_state_v1';
    var MIN_INTERVAL_MS = 30000;
    var LOAD_RETRY_MS = 1500;
    var ROTATE_MS = 15000;
    var FADE_MS = 160;
    var MAX_RECENT = 50;
    var LONG_PRESS_MS = 400;
    var AUTHOR_HOLD_MS = 1800;

    var box = null;
    var textEl = null;
    var authorEl = null;
    var labelEl = null;
    var tips = [];
    var fileVersion = '';
    var loaded = false;
    var loading = false;
    var current = null;
    var lastDrawAt = 0;
    var activeView = null;
    var loadRetryTimer = 0;
    var loadRetried = false;
    var authorTimer = 0;
    var authorHideTimer = 0;
    var rotateTimer = 0;
    var fadeTimer = 0;
    var suppressClick = false;

    function $(id) {
        return document.getElementById(id);
    }

    function viewShowsTips() {
        return VIEWS.indexOf(activeView) >= 0;
    }

    function lang() {
        var raw = String(document.documentElement.getAttribute('lang') || 'zh').toLowerCase().slice(0, 2);
        return /^(zh|en|fr|ja)$/.test(raw) ? raw : 'zh';
    }

    function escapeHtml(value) {
        if (typeof window.escapeHtml === 'function') return window.escapeHtml(value);
        return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    // ---- 状态 ----

    function readState() {
        try {
            var raw = window.GTN_STORAGE.getItem(STATE_KEY);
            var parsed = raw ? JSON.parse(raw) : null;
            if (parsed && parsed.v === 1 && Array.isArray(parsed.recent)) {
                return { v: 1, file: String(parsed.file || ''), recent: parsed.recent.filter(function (id) { return typeof id === 'string'; }) };
            }
        } catch (e) { /* 隐私模式 / 脏数据：当作空状态 */ }
        return { v: 1, file: '', recent: [] };
    }

    function writeState(state) {
        window.GTN_STORAGE.setItem(STATE_KEY, JSON.stringify(state));
    }

    // ---- 抽取 ----

    function draw(animate) {
        if (!tips.length) return;
        var state = readState();
        var known = {};
        tips.forEach(function (tip) { known[tip.id] = true; });
        var recent = state.recent.filter(function (id) { return known[id]; });
        var pool = tips.filter(function (tip) { return recent.indexOf(tip.id) < 0; });
        if (!pool.length) {
            recent = [];
            pool = tips.slice();
        }
        var picked = pool[Math.floor(Math.random() * pool.length)];
        recent.unshift(picked.id);
        state.recent = recent.slice(0, Math.min(MAX_RECENT, tips.length - 1));
        state.file = fileVersion;
        writeState(state);
        current = picked;
        lastDrawAt = Date.now();
        render(picked, animate);
    }

    // ---- 渲染 ----

    function colorize(segment) {
        if (typeof window.colorizeCardText === 'function') {
            try {
                return window.colorizeCardText(segment, { terms: false });
            } catch (e) { /* 落到纯文本 */ }
        }
        return escapeHtml(segment);
    }

    // 链接文字：解码后通常短得多（wiki 那条是中文路径），仍然过长就退化成域名。
    function linkLabel(href) {
        var shown = href;
        try {
            shown = decodeURI(href);
        } catch (e) { /* 编码不规范就保留原样 */ }
        if (shown.length > 64) {
            try {
                shown = new URL(href).host + '/…';
            } catch (e) {
                shown = shown.slice(0, 61) + '…';
            }
        }
        return shown;
    }

    // 形如「这里[这是一个可点击的链接，指向https://…]」：中括号里是给链接写的说明，
    // 显示时整段说明丢掉，改成让紧挨在前的几个字变成超链接。
    // 若说明里写了「显示在”机会“上」，则只把引号里那两个字做成链接，前面的字保持普通文本。
    var ANNOTATED_LINK = /([^\s\[\]<>"']{0,12})\[([^\]]+)\]/g;
    var ANNOTATION_URL = /https?:\/\/[^\s\]'"<>]+/;
    var ANNOTATION_LABEL = /显示在\s*["“”「『']([^"“”「」『』']{1,12})["“”」』']/;

    function extractAnnotatedLinks(text) {
        var links = [];
        var rest = String(text || '').replace(ANNOTATED_LINK, function (match, prefix, body) {
            var urlMatch = body.match(ANNOTATION_URL);
            if (!urlMatch) return match;
            var href = urlMatch[0].replace(/[.,;:!?]+$/, '');
            var named = body.match(ANNOTATION_LABEL);
            var label;
            var before;
            if (named) {
                label = named[1];
                before = prefix.slice(-label.length) === label
                    ? prefix.slice(0, prefix.length - label.length)
                    : prefix;
            } else {
                // 没点名时，前面那几个字整体变成链接，不吃多余字符
                label = prefix;
                before = '';
            }
            if (!label) return match;
            links.push({ label: label, href: href });
            return before + '\u0000' + (links.length - 1) + '\u0000';
        });
        return { text: rest, links: links };
    }

    // 裸链接（例如 wiki 那条）自动变成可点击的 <a>，其余片段交给 colorizeCardText。
    function renderBody(text) {
        var extracted = extractAnnotatedLinks(text);
        var parts = extracted.text.split(/(https?:\/\/[^\s<>"'）)】\]]+)/g);
        var html = '';
        for (var i = 0; i < parts.length; i += 1) {
            var part = parts[i];
            if (!part) continue;
            if (i % 2 === 1) {
                var href = part.replace(/[.,;:!?]+$/, '');
                var tail = part.slice(href.length);
                html += '<a class="gtn-tips-link" href="' + escapeHtml(href) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(linkLabel(href)) + '</a>' + escapeHtml(tail);
            } else {
                html += colorize(part);
            }
        }
        return html.replace(/\u0000(\d+)\u0000/g, function (match, index) {
            var link = extracted.links[Number(index)];
            if (!link) return '';
            return '<a class="gtn-tips-link" href="' + escapeHtml(link.href) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(link.label) + '</a>';
        });
    }

    function textFor(tip) {
        var body = tip && tip.text;
        if (typeof body === 'string') return body;
        if (!body || typeof body !== 'object') return '';
        return body[lang()] || body.zh || '';
    }

    function paint(tip) {
        if (!box || !textEl) return;
        var text = textFor(tip);
        if (!text) {
            box.classList.add('hidden');
            return;
        }
        textEl.innerHTML = renderBody(text);
        if (typeof window.bindInlineCardChips === 'function') {
            try {
                window.bindInlineCardChips(textEl, { interactive: true });
            } catch (e) { /* chip 交互绑不上不影响展示 */ }
        }
        if (labelEl) labelEl.textContent = 'Tip:';
        if (authorEl) authorEl.textContent = tip.author ? '—— ' + tip.author : '';
        box.classList.remove('hidden');
        box.classList.add('is-visible');
        hideAuthor();
        syncChatLift();
    }

    // animate=true 时先淡出再换内容，避免 15 秒轮换时文字硬切。
    function render(tip, animate) {
        if (!box || !viewShowsTips()) return;
        if (fadeTimer) {
            window.clearTimeout(fadeTimer);
            fadeTimer = 0;
        }
        if (!animate || box.classList.contains('hidden') || !box.classList.contains('is-visible')) {
            paint(tip);
            return;
        }
        box.classList.add('is-fading');
        fadeTimer = window.setTimeout(function () {
            fadeTimer = 0;
            paint(tip);
            box.classList.remove('is-fading');
        }, FADE_MS);
    }

    function hide() {
        if (fadeTimer) {
            window.clearTimeout(fadeTimer);
            fadeTimer = 0;
        }
        if (box) {
            box.classList.remove('is-fading');
            box.classList.add('hidden');
            box.classList.remove('is-visible');
        }
        hideAuthor();
        stopRotate();
    }

    // ---- 轮换：每 15 秒自动换一条，点一下也能立刻换 ----

    function stopRotate() {
        if (rotateTimer) {
            window.clearInterval(rotateTimer);
            rotateTimer = 0;
        }
    }

    function startRotate() {
        stopRotate();
        if (!(ROTATE_MS > 0) || !viewShowsTips() || !loaded || !tips.length) return;
        rotateTimer = window.setInterval(function () {
            if (document.hidden) return;
            if (fadeTimer) return;
            if (!loaded || !tips.length) return;
            if (box && box.classList.contains('hidden')) return;
            draw(true);
        }, ROTATE_MS);
    }

    // 手动换一条：立即抽，并把 15 秒计时重新起算。
    function rotateNow() {
        if (!loaded || !tips.length) return;
        if (box && box.classList.contains('hidden')) return;
        draw(true);
        startRotate();
    }

    // ---- 避开右下角浮动的聊天面板 ----

    // 选牌 / 配装页右下角浮着 #phase-chat-panel，手机上面板铺满整行会压住 Tips。
    // 这里按实际矩形把 Tips 抬到面板上沿之上（桌面面板在右侧、不相交时不会触发）。
    function syncChatLift() {
        var root = document.documentElement;
        if (!box || !root) return;
        root.style.removeProperty('--gtn-chat-lift');
        if (box.classList.contains('hidden')) return;
        var panel = document.getElementById('phase-chat-panel');
        if (!panel || !panel.offsetWidth) return;
        var style = window.getComputedStyle(panel);
        if (style.display === 'none' || style.visibility === 'hidden') return;
        var bounds = window.GtnExperimentalUi && window.GtnExperimentalUi.layoutBounds;
        var panelRect = bounds ? bounds(panel) : panel.getBoundingClientRect();
        var tipRect = bounds ? bounds(box) : box.getBoundingClientRect();
        if (!panelRect.height || !tipRect.height) return;
        var overlapsX = tipRect.left < panelRect.right && tipRect.right > panelRect.left;
        var overlapsY = tipRect.bottom > panelRect.top && tipRect.top < panelRect.bottom;
        if (!overlapsX || !overlapsY) return;
        var lift = Math.round(tipRect.bottom - panelRect.top) + 12;
        if (lift > 0) root.style.setProperty('--gtn-chat-lift', lift + 'px');
    }

    // ---- 作者：桌面悬停 / 移动端长按 ----

    function showAuthor() {
        if (!authorEl || !current || !current.author) return;
        if (authorHideTimer) {
            window.clearTimeout(authorHideTimer);
            authorHideTimer = 0;
        }
        authorEl.classList.add('is-visible');
    }

    function hideAuthor() {
        if (authorTimer) {
            window.clearTimeout(authorTimer);
            authorTimer = 0;
        }
        if (authorHideTimer) {
            window.clearTimeout(authorHideTimer);
            authorHideTimer = 0;
        }
        if (authorEl) authorEl.classList.remove('is-visible');
    }

    function bindAuthorTriggers() {
        if (!textEl) return;
        textEl.addEventListener('mouseenter', showAuthor);
        textEl.addEventListener('mouseleave', hideAuthor);
        textEl.addEventListener('touchstart', function () {
            suppressClick = false;
            hideAuthor();
            authorTimer = window.setTimeout(function () {
                authorTimer = 0;
                showAuthor();
                suppressClick = true; // 长按看作者，抬手后的 click 不当作「换一条」
                authorHideTimer = window.setTimeout(hideAuthor, AUTHOR_HOLD_MS);
            }, LONG_PRESS_MS);
        }, { passive: true });
        ['touchend', 'touchcancel', 'touchmove'].forEach(function (name) {
            textEl.addEventListener(name, function () {
                if (authorTimer) {
                    window.clearTimeout(authorTimer);
                    authorTimer = 0;
                }
            }, { passive: true });
        });
        // 点一下换一条；点到卡牌 chip 或链接时不拦截，交给它们自己处理。
        textEl.addEventListener('click', function (event) {
            var target = event.target;
            if (target && target.closest && target.closest('.inline-card-chip, a')) return;
            if (suppressClick) {
                suppressClick = false;
                return;
            }
            hideAuthor();
            rotateNow();
        });
    }

    // ---- 数据加载 ----

    function normalize(raw) {
        var list = raw && Array.isArray(raw.tips) ? raw.tips : [];
        fileVersion = String((raw && raw.version) || '');
        var out = [];
        var seenId = {};
        list.forEach(function (item, index) {
            if (!item || typeof item !== 'object') return;
            var id = String(item.id || ('t' + (index + 1))).trim();
            if (!id || seenId[id]) return;
            var body = item.text;
            if (typeof body === 'string') body = { zh: body };
            if (!body || typeof body !== 'object') return;
            var has = false;
            ['zh', 'en', 'fr', 'ja'].forEach(function (key) {
                if (typeof body[key] === 'string' && body[key].trim()) {
                    body[key] = body[key].trim();
                    has = true;
                }
            });
            if (!has) return;
            seenId[id] = true;
            out.push({ id: id, author: String(item.author || '').trim(), text: body });
        });
        return out;
    }

    function load() {
        if (loaded || loading || loadRetryTimer || !viewShowsTips()) return;
        loading = true;
        var version = (box && box.getAttribute('data-version')) || document.documentElement.getAttribute('data-static-version') || '';
        var url = '/static/data/tips.json' + (version ? '?v=' + encodeURIComponent(version) : '');
        window.fetch(url, { credentials: 'same-origin' })
            .then(function (res) {
                if (!res.ok) throw new Error('tips.json ' + res.status);
                return res.json();
            })
            .then(function (raw) {
                tips = normalize(raw);
                loaded = true;
                loading = false;
                if (viewShowsTips()) onView(activeView, true);
            })
            .catch(function () {
                loading = false;
                if (!viewShowsTips() || loadRetried) return;
                loadRetried = true;
                loadRetryTimer = window.setTimeout(function () {
                    loadRetryTimer = 0;
                    load();
                }, LOAD_RETRY_MS);
            });
    }

    // ---- 对外接口 ----

    function onView(viewId, force) {
        if (!box) return;
        var viewChanged = viewId !== activeView;
        activeView = viewId;
        if (!viewShowsTips()) {
            if (loadRetryTimer) window.clearTimeout(loadRetryTimer);
            loadRetryTimer = 0;
            loadRetried = false;
            hide();
            return;
        }
        box.setAttribute('data-view', viewId);
        if (!loaded) {
            if (viewChanged) load();
            return;
        }
        if (!tips.length) {
            hide();
            return;
        }
        if (!force && !viewChanged && !box.classList.contains('hidden')) return;
        var now = Date.now();
        if (!current || force || now - lastDrawAt >= MIN_INTERVAL_MS) {
            draw();
        } else {
            render(current);
        }
        startRotate();
    }

    function refreshCurrentTip() {
        try {
            if (current) render(current);
        } catch (e) { /* ignore */ }
    }

    function init() {
        box = $('gtn-tips');
        if (!box) return;
        textEl = $('gtn-tips-text');
        authorEl = $('gtn-tips-author');
        labelEl = $('gtn-tips-label');
        bindAuthorTriggers();
        window.addEventListener('resize', syncChatLift);
        // 切回标签页时重新起算 15 秒，避免一回来就立刻换一条。
        document.addEventListener('visibilitychange', function () {
            if (document.hidden) stopRotate();
            else if (loaded) startRotate();
            else load();
        });
        if (window.ResizeObserver) {
            var panel = document.getElementById('phase-chat-panel');
            if (panel) {
                try {
                    new window.ResizeObserver(syncChatLift).observe(panel);
                } catch (e) { /* 观察不到就只在切视图时校正 */ }
            }
        }
        var visible = document.querySelector('.view:not(.hidden)');
        if (visible && visible.id) onView(visible.id);
    }

    window.GtnTips = {
        onView: function (viewId) {
            try { onView(viewId); } catch (e) { /* 展示模块绝不能影响视图切换 */ }
        },
        onLang: refreshCurrentTip,
        onCardsReady: refreshCurrentTip
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
