(() => {
    'use strict';

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    const TITLE_COLORS = Object.freeze({
        admin: '#C0392B',
        thorn: 'var(--thorn)',
        bloom: 'var(--bloom)',
        root: 'var(--root)',
        guard: 'var(--guard)',
        curse: '#704B87',
        infect: '#7E9638',
        health: '#2ECC71',
        elixir: '#F1C40F',
        energy: '#F1C40F',
        magic: '#3498DB',
        damage: '#C0392B',
        electric: '#4BA3FF',
        poison: '#8E44AD',
        fire: '#E67E22',
        armor: '#95A5A6',
        precision: '#546E7A',
        banish: '#6C3483',
        indestructible: '#D4AC0D',
        critical: '#D4AC0D',
        primary: '#7EEF6D',
        common: '#7EEF6D',
        unusual: '#FFE65D',
        rare: '#4D52E3',
        epic: '#861FDE',
        legendary: '#DE1F1F',
        mythic: '#1FDBDE',
        ultra: '#FF2B75',
        super: '#2BFFA3',
        omega: '#F329D9',
        eternal: '#EEEEEE',
        unique: '#555555',
        milestone: '#5AA469',
        hidden: '#7257A8',
        neutral: 'var(--text-secondary)',
        spectator: 'var(--text-muted)',
    });
    const TITLE_COLOR_VARIABLES = new Set(Object.values(TITLE_COLORS).filter(color => color.startsWith('var(')));

    function titleColorCss(color) {
        const key = String(color || '').trim().toLowerCase();
        if (Object.prototype.hasOwnProperty.call(TITLE_COLORS, key)) return TITLE_COLORS[key];
        if (TITLE_COLOR_VARIABLES.has(key)) return key;
        if (/^#[0-9a-f]{6}(?:[0-9a-f]{2})?$/i.test(key)) return key;
        return '';
    }

    function normalizeTitlePaint(paint, fallbackColor = 'neutral') {
        if (!paint || typeof paint !== 'object') {
            return { kind: 'solid', color: titleColorCss(paint || fallbackColor) || titleColorCss(fallbackColor) };
        }
        const kind = String(paint.kind || '').toLowerCase();
        if (kind === 'solid') {
            return { kind, color: titleColorCss(paint.color) || titleColorCss(fallbackColor) };
        }
        if (kind === 'gradient' || kind === 'rainbow') {
            const colors = (Array.isArray(paint.colors) ? paint.colors : [])
                .map(titleColorCss)
                .filter(Boolean)
                .slice(0, 12);
            if (colors.length < 2) return { kind: 'solid', color: titleColorCss(fallbackColor) };
            const numericAngle = Number(paint.angle);
            const angle = Number.isFinite(numericAngle) ? ((numericAngle % 360) + 360) % 360 : 90;
            return { kind, colors, angle };
        }
        if (kind === 'theme') {
            return {
                kind,
                light: normalizeTitlePaint(paint.light, fallbackColor),
                dark: normalizeTitlePaint(paint.dark, fallbackColor),
            };
        }
        return { kind: 'solid', color: titleColorCss(fallbackColor) };
    }

    function titlePaintPresentation(rawPaint) {
        const paint = normalizeTitlePaint(rawPaint);
        if (paint.kind === 'gradient' || paint.kind === 'rainbow') {
            return {
                className: 'title-paint-gradient',
                style: `--title-paint-gradient:linear-gradient(${paint.angle}deg,${paint.colors.join(',')})`,
            };
        }
        if (paint.kind === 'theme') {
            const light = paint.light?.color || titleColorCss('neutral');
            const dark = paint.dark?.color || titleColorCss('neutral');
            return {
                className: 'title-paint-theme',
                style: `--title-paint-light:${light};--title-paint-dark:${dark};background-image:none;-webkit-text-fill-color:currentColor`,
            };
        }
        return {
            className: 'title-paint-solid',
            style: `color:${paint.color || titleColorCss('neutral')};background-image:none;-webkit-text-fill-color:currentColor`,
        };
    }

    function applyTitlePaint(el, paint) {
        if (!el) return;
        const presentation = titlePaintPresentation(paint);
        el.classList.remove('title-paint-solid', 'title-paint-gradient', 'title-paint-theme');
        if (presentation.className) el.classList.add(presentation.className);
        el.style.removeProperty('color');
        el.style.removeProperty('background-image');
        el.style.removeProperty('background-clip');
        el.style.removeProperty('-webkit-background-clip');
        el.style.removeProperty('-webkit-text-fill-color');
        el.style.removeProperty('--title-paint-gradient');
        el.style.removeProperty('--title-paint-light');
        el.style.removeProperty('--title-paint-dark');
        presentation.style.split(';').filter(Boolean).forEach(rule => {
            const separator = rule.indexOf(':');
            if (separator > 0) el.style.setProperty(rule.slice(0, separator), rule.slice(separator + 1));
        });
    }

    function titleStyleSegments(title) {
        const segments = title?.style?.segments;
        if (Array.isArray(segments) && segments.some(item => item && item.text != null)) {
            return segments.filter(item => item?.text != null).slice(0, 24).map((item, index) => ({
                id: String(item.id || `s${index + 1}`),
                text: String(item.text || ''),
                paint: normalizeTitlePaint(item.paint, title?.color || 'neutral'),
            }));
        }
        return [{
            id: 'legacy',
            text: String(title?.name || ''),
            paint: normalizeTitlePaint({ kind: 'solid', color: title?.color || 'neutral' }),
        }];
    }

    function appendStyledTitle(parent, title, bracketed = true, className = 'player-title-inline') {
        const segments = titleStyleSegments(title);
        segments.forEach((segment, index) => {
            const span = document.createElement('span');
            span.className = `${className} title-style-segment`;
            span.dataset.titleSegment = segment.id;
            span.textContent = `${bracketed && index === 0 ? '[' : ''}${segment.text}${bracketed && index === segments.length - 1 ? ']' : ''}`;
            applyTitlePaint(span, segment.paint);
            parent.appendChild(span);
        });
    }

    function styledTitleHtml(title, bracketed = true, className = 'player-title-inline') {
        const segments = titleStyleSegments(title);
        return segments.map((segment, index) => {
            const presentation = titlePaintPresentation(segment.paint);
            const text = `${bracketed && index === 0 ? '[' : ''}${segment.text}${bracketed && index === segments.length - 1 ? ']' : ''}`;
            return `<span class="${escapeHtml(className)} title-style-segment ${presentation.className}" data-title-segment="${escapeHtml(segment.id)}" style="${escapeHtml(presentation.style)}">${escapeHtml(text)}</span>`;
        }).join('');
    }

    function getPlayerNamePaint(player) {
        if (player?.name_style?.paint) return normalizeTitlePaint(player.name_style.paint);
        if (player?.name_color) return normalizeTitlePaint({ kind: 'solid', color: player.name_color });
        if (player?.console_player || player?.special_role === 'console') {
            return normalizeTitlePaint({ kind: 'solid', color: 'admin' });
        }
        return null;
    }

    function getEquippedTitles(player) {
        if (!player) return [];
        const titles = Array.isArray(player.equipped_titles)
            ? player.equipped_titles
                .filter(item => item && item.name)
                .slice(0, 3)
                .map((item, index) => ({
                    id: String(item.id || `title-${index + 1}`),
                    name: String(item.name || ''),
                    color: String(item.color || ''),
                    style: item.style && typeof item.style === 'object' ? item.style : null,
                    equipped_slot: index + 1,
                }))
            : [];
        return titles;
    }

    function styledPlayerNameHtml(player, name) {
        const namePaint = getPlayerNamePaint(player);
        const namePresentation = namePaint ? titlePaintPresentation(namePaint) : null;
        return `<span class="player-name-value${namePresentation ? ` ${namePresentation.className}` : ''}"${namePresentation ? ` style="${escapeHtml(namePresentation.style)}"` : ''}>`
            + `${escapeHtml(name)}</span>`;
    }

    window.GTNPlayerIdentity = Object.freeze({
        titleColorCss, normalizeTitlePaint, titlePaintPresentation, applyTitlePaint,
        titleStyleSegments, appendStyledTitle, styledTitleHtml, getPlayerNamePaint, getEquippedTitles,
        styledPlayerNameHtml,
    });
})();
