interface Window {
    GtnMaintenanceBanner?: {
        show(payload: unknown): void;
        hide(): void;
        poll(): void;
    };
}

(function () {
    'use strict';

    // 服务端公告横幅：更新前 5 分钟的提示要一直贴在屏幕最底端，
    // 刷新页面、切到故事页也都得看得到，所以这里既轮询接口也接受 socket 推送。
    var POLL_INTERVAL_MS = 15000;
    var BANNER_ID = 'gtn-maintenance-banner';

    interface BannerNodes {
        node: HTMLDivElement;
        message: HTMLSpanElement;
        clock: HTMLSpanElement;
    }

    var banner: BannerNodes | null = null;
    var tickTimer: number | null = null;

    function ensureNode(): BannerNodes {
        if (banner && banner.node.isConnected) {
            return banner;
        }
        var node = document.createElement('div');
        node.id = BANNER_ID;
        node.className = 'gtn-maintenance-banner';
        node.setAttribute('role', 'status');
        node.setAttribute('aria-live', 'assertive');
        node.hidden = true;

        var message = document.createElement('span');
        message.className = 'gtn-maintenance-message';
        var clock = document.createElement('span');
        clock.className = 'gtn-maintenance-clock';

        banner = { node: node, message: message, clock: clock };
        node.appendChild(message);
        node.appendChild(clock);
        (document.body || document.documentElement).appendChild(node);
        return banner;
    }

    function formatClock(seconds: number): string {
        var total = Math.max(0, Math.round(Number(seconds) || 0));
        var minutes = Math.floor(total / 60);
        var rest = total % 60;
        return minutes + ':' + (rest < 10 ? '0' : '') + rest;
    }

    function stopTicking(): void {
        if (tickTimer) {
            window.clearInterval(tickTimer);
            tickTimer = null;
        }
    }

    function hide(): void {
        stopTicking();
        if (!banner) {
            return;
        }
        banner.node.hidden = true;
        banner.node.classList.remove('is-visible');
        banner.node.removeAttribute('data-expires-at');
        banner.node.removeAttribute('data-sequence');
        document.documentElement.classList.remove('gtn-maintenance-active');
        syncHeight();
    }

    // 横幅高度会随文案换行变化，这里把实测高度交给 CSS，让左下角的 Tips 正好让开。
    function syncHeight(): void {
        var root = document.documentElement;
        if (!banner || banner.node.hidden) {
            root.style.removeProperty('--gtn-maintenance-h');
            return;
        }
        root.style.setProperty('--gtn-maintenance-h', Math.ceil(banner.node.getBoundingClientRect().height) + 'px');
    }

    window.addEventListener('resize', syncHeight);

    function tick(): void {
        if (!banner || banner.node.hidden) {
            return;
        }
        var expiresAt = Number(banner.node.getAttribute('data-expires-at') || 0);
        if (!expiresAt) {
            return;
        }
        var remaining = expiresAt - Date.now() / 1000;
        if (remaining <= 0) {
            hide();
            return;
        }
        banner.clock.textContent = '剩余 ' + formatClock(remaining);
    }

    function expiryAttribute(payload: object): string {
        return String(Number('expires_at' in payload ? payload.expires_at : undefined) || 0);
    }

    function show(payload: unknown): void {
        // 只检查读取所需结构；保留公告载荷原有的真值、String 和 Number 转换。
        if (!payload || (typeof payload !== 'object' && typeof payload !== 'function') ||
            !('active' in payload) || !payload.active || !('message' in payload) || !payload.message) {
            hide();
            return;
        }
        var nodes = ensureNode();
        var node = nodes.node;
        var sequence = String(('sequence' in payload ? payload.sequence : undefined) || 0);
        if (node.getAttribute('data-sequence') === sequence && !node.hidden) {
            node.setAttribute('data-expires-at', expiryAttribute(payload));
            tick();
            return;
        }
        node.setAttribute('data-sequence', sequence);
        node.setAttribute('data-expires-at', expiryAttribute(payload));
        nodes.message.textContent = String(payload.message);
        node.hidden = false;
        node.classList.add('is-visible');
        document.documentElement.classList.add('gtn-maintenance-active');
        syncHeight();
        tick();
        stopTicking();
        tickTimer = window.setInterval(tick, 1000);
    }

    function poll(): void {
        fetch('/api/maintenance/notice', { credentials: 'same-origin', cache: 'no-store' })
            .then(function (response): Promise<unknown> | null {
                return response.ok ? response.json() : null;
            })
            .then(function (payload) {
                if (payload) {
                    show(payload);
                }
            })
            .catch(function () {
                // 网络抖动时保留当前横幅，下一次轮询再对齐。
            });
    }

    function start(): void {
        poll();
        window.setInterval(poll, POLL_INTERVAL_MS);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', start);
    } else {
        start();
    }

    window.GtnMaintenanceBanner = { show: show, hide: hide, poll: poll };
})();
