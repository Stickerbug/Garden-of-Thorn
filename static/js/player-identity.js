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

    const DEFAULT_SKIN_CONFIG = Object.freeze({ primary_color: '#FFE763', eye_shape: 'oval', mouth_shape: 'original', skin_id: 'classic' });
    const SKIN_EYE_SHAPES = new Set(['oval', 'rectangle', 'diamond', 'hexagon', 'angry', 'coin', 'dizzy']);
    const SKIN_MOUTH_SHAPES = new Set(['original', 'cat', 'smirk', 'open', 'angry']);
    const DEFAULT_SKIN_LOOK = Object.freeze({ x: 0.707, y: -0.707 });
    const SKIN_LOOK_OFFSET_X_PERCENT = 38;
    const SKIN_LOOK_OFFSET_Y_PERCENT = 56;
    const SKIN_MOUTH_NORMAL_POINTS = Object.freeze([20, 18, 36, 32, 64, 32, 80, 18]);
    const SKIN_MOUTH_HURT_POINTS = Object.freeze([20, 26, 36, 12, 64, 12, 80, 26]);

    function normalizeSkinConfig(raw) {
        let data = raw;
        if (typeof data === 'string') {
            try { data = JSON.parse(data); } catch (_) { data = {}; }
        }
        if (!data || typeof data !== 'object') data = {};
        const skin = { ...DEFAULT_SKIN_CONFIG };
        const color = String(data.primary_color || data.primaryColor || '').trim();
        if (/^#[0-9a-fA-F]{6}$/.test(color)) skin.primary_color = color.toUpperCase();
        const eyeShape = String(data.eye_shape || data.eyeShape || '').trim().toLowerCase();
        if (SKIN_EYE_SHAPES.has(eyeShape)) skin.eye_shape = eyeShape;
        const mouthShape = String(data.mouth_shape || data.mouthShape || '').trim().toLowerCase();
        if (SKIN_MOUTH_SHAPES.has(mouthShape)) skin.mouth_shape = mouthShape;
        skin.skin_id = window.GTNPlayerSkins?.normalize(data.skin_id || data.skinId) || 'classic';
        return skin;
    }

    function hexToRgb(hex) {
        const text = String(hex || '').replace('#', '');
        if (!/^[0-9a-fA-F]{6}$/.test(text)) return { r: 255, g: 231, b: 99 };
        return {
            r: parseInt(text.slice(0, 2), 16),
            g: parseInt(text.slice(2, 4), 16),
            b: parseInt(text.slice(4, 6), 16),
        };
    }

    function rgbToHex(rgb) {
        return `#${[rgb.r, rgb.g, rgb.b].map(v => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0')).join('')}`.toUpperCase();
    }

    function deriveSkinBorderColor(color) {
        const rgb = hexToRgb(color);
        return rgbToHex({ r: rgb.r * 0.81, g: rgb.g * 0.81, b: rgb.b * 0.81 });
    }

    function skinLuminance(color) {
        const { r, g, b } = hexToRgb(color);
        const srgb = [r, g, b].map(v => {
            const c = v / 255;
            return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * srgb[0] + 0.7152 * srgb[1] + 0.0722 * srgb[2];
    }

    function normalizeSkinLook(raw) {
        if (!raw || typeof raw !== 'object') return { ...DEFAULT_SKIN_LOOK };
        let x = Number(raw.x || 0);
        let y = Number(raw.y || 0);
        if (!Number.isFinite(x) || !Number.isFinite(y)) return { ...DEFAULT_SKIN_LOOK };
        const length = Math.hypot(x, y);
        if (length < 0.001) return { ...DEFAULT_SKIN_LOOK };
        x = Math.max(-1, Math.min(1, x / length));
        y = Math.max(-1, Math.min(1, y / length));
        return {
            x: Math.round(x * 1000) / 1000,
            y: Math.round(y * 1000) / 1000,
        };
    }

    function skinLookCssVars(rawLook, mirrorX = false, skinId = '') {
        const look = normalizeSkinLook(rawLook);
        const lookX = mirrorX ? -look.x : look.x;
        const rotation = window.GTNPlayerSkins?.lookRotation({ x: lookX, y: look.y }, skinId) || 0;
        const eyeLook = window.GTNEyeStyles?.lookOffset || { x: 3.192, y: 6.048 };
        return `--skin-look-x:${(lookX * SKIN_LOOK_OFFSET_X_PERCENT).toFixed(1)}%;--skin-look-y:${(look.y * SKIN_LOOK_OFFSET_Y_PERCENT).toFixed(1)}%;--skin-look-rotate:${rotation.toFixed(2)}deg;--skin-eye-art-x:${(lookX * eyeLook.x).toFixed(3)}%;--skin-eye-art-y:${(look.y * eyeLook.y).toFixed(3)}%`;
    }

    function skinMouthPathAt(t) {
        const amount = Math.max(0, Math.min(1, Number(t) || 0));
        const values = SKIN_MOUTH_NORMAL_POINTS.map((base, index) => {
            const next = SKIN_MOUTH_HURT_POINTS[index];
            return Number((base + (next - base) * amount).toFixed(2));
        });
        return `M ${values[0]} ${values[1]} C ${values[2]} ${values[3]} ${values[4]} ${values[5]} ${values[6]} ${values[7]}`;
    }

    function renderSkinAvatarMarkup(skin, {
        mainColor = skin.primary_color,
        phelren = false, corrupted = false, look = DEFAULT_SKIN_LOOK, mirrorX = false,
        mouthT = 0, classes = '', playerId = null, lookOwner = '', defeatRotation = null,
    } = {}) {
        const border = phelren ? '#727171' : deriveSkinBorderColor(mainColor);
        const invertedClass = !phelren && skinLuminance(mainColor) < 0.22 ? ' is-inverted' : '';
        const avatarKindClass = phelren ? ' phelren-avatar' : '';
        const eyeShape = phelren ? 'oval' : skin.eye_shape;
        const mouthShape = phelren ? 'original' : skin.mouth_shape;
        const skinLayers = phelren ? '' : (window.GTNPlayerSkins?.renderLayers(skin.skin_id, { mainColor, borderColor: border }) || '');
        const skinLayerClass = phelren ? '' : (window.GTNPlayerSkins?.layerClass(skin.skin_id) || '');
        const faceStyle = phelren ? '' : (window.GTNPlayerSkins?.faceStyle(skin.skin_id) || '');
        const eyeArt = phelren ? '' : (window.GTNEyeStyles?.render(eyeShape) || '');
        const mouthArt = phelren ? '' : (window.GTNMouthStyles?.render(mouthShape) || '');
        const defeatStyle = defeatRotation === null ? '' : `--skin-defeat-rotate:${defeatRotation}deg;`;
        const style = `--skin-main:${mainColor};--skin-border:${border};${defeatStyle}${faceStyle}${skinLookCssVars(look, mirrorX, skin.skin_id)}`;
        const ownerAttr = playerId != null
            ? ` data-player-id="${escapeHtml(playerId)}"`
            : lookOwner ? ` data-look-owner="${escapeHtml(lookOwner)}"` : '';
        const mirrorAttr = mirrorX ? ' data-mirror-look-x="1"' : '';
        const frame = phelren
            ? `<img class="phelren-avatar-frame" src="/static/assets/player-avatars/phelren-frame${corrupted ? '-corrupted' : ''}.svg" alt="" aria-hidden="true">`
            : '';
        const stateClass = corrupted ? ' is-corrupted' : '';
        return `
            <div class="skin-avatar skin-eye-shape-${escapeHtml(eyeShape)} skin-mouth-shape-${escapeHtml(mouthShape)}${avatarKindClass}${invertedClass}${escapeHtml(classes)}${stateClass}${skinLayerClass}"${ownerAttr}${mirrorAttr} style="${escapeHtml(style)}">
                ${frame}${skinLayers}
                <div class="skin-face">
                    ${eyeArt}
                    <div class="skin-eye skin-eye-left"><span class="skin-pupil"></span></div>
                    <div class="skin-eye skin-eye-right"><span class="skin-pupil"></span></div>
                    ${mouthArt}
                    <svg class="skin-mouth" viewBox="0 0 100 56" aria-hidden="true" focusable="false">
                        <path class="skin-mouth-line" d="${skinMouthPathAt(mouthT)}"></path>
                    </svg>
                </div>
            </div>
        `;
    }

    window.GTNPlayerIdentity = Object.freeze({
        DEFAULT_SKIN_CONFIG, DEFAULT_SKIN_LOOK, SKIN_LOOK_OFFSET_X_PERCENT, SKIN_LOOK_OFFSET_Y_PERCENT,
        normalizeSkinConfig, normalizeSkinLook, skinMouthPathAt, renderSkinAvatarMarkup,
        titleColorCss, normalizeTitlePaint, titlePaintPresentation, applyTitlePaint,
        titleStyleSegments, appendStyledTitle, styledTitleHtml, getPlayerNamePaint, getEquippedTitles,
        styledPlayerNameHtml,
    });
})();
