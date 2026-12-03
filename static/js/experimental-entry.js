/* Position the original home buttons on the four projected sign faces. */
(() => {
    'use strict';

    // BEGIN generated scene geometry
    const geometry = {"wide":{"width":960,"height":540,"controls":{"multiplayer":[[533.18,90.14],[860.36,92.56],[853.24,167.9],[532.21,163.72]],"story":[[718.74,230.45],[856.97,224.85],[873.74,338.75],[726.39,343.21]],"training":[[444.39,411.11],[624.46,416.92],[622.59,464.78],[444.85,458.4]],"leisure":[[744.23,406.46],[918.39,411.89],[920.24,481.0],[744.47,474.61]]},"avatar":{"x":273,"y":351.52,"ground":409,"width":121,"shadow":[-0.6067,0.128]}},"portrait":{"width":600,"height":800,"controls":{"multiplayer":[[107.1,597.03],[437.58,590.21],[432.67,656.28],[114.07,663.7]],"story":[[369.23,226.95],[468.08,220.8],[475.22,309.02],[373.38,315.48]],"training":[[128.05,485.77],[283.21,483.24],[283.65,535.02],[132.62,537.79]],"leisure":[[340.92,447.14],[475.09,445.13],[476.06,500.59],[341.73,502.89]]},"avatar":{"x":134,"y":296.6,"ground":346,"width":104,"shadow":[-0.5686,0.1171]}}};
    // END generated scene geometry

    const root = document.documentElement;
    const view = document.getElementById('view-login');
    const scene = document.getElementById('garden-entry-scene');
    if (!view || !scene) return;
    const mobilePointer = window.matchMedia('(pointer: coarse)');
    const initialScale = Number(document.querySelector('meta[name="viewport"]')?.content.match(/initial-scale=([\d.]+)/)?.[1]) || 1;
    const stageScaleProperty = '--entry-stage-scale';
    let stageScale = 1;

    function syncStageScale() {
        // Keep the stage in the phone's original viewport units even when browser zoom changes the layout viewport.
        // Pinch zoom only changes the visual viewport and stays independent of the scene layout.
        const scale = mobilePointer.matches && CSS.supports('zoom', '1') && window.screen.width > 0
            ? window.innerWidth * initialScale / window.screen.width : 1;
        stageScale = Math.abs(scale - 1) < .005 || scale <= 0 ? 1 : scale;
        const value = String(stageScale);
        if (root.style.getPropertyValue(stageScaleProperty) !== value) {
            root.style.setProperty(stageScaleProperty, value);
            return true;
        }
        return false;
    }

    const container = view.querySelector('.login-container');
    const profile = document.getElementById('home-identity-widget');
    const avatarButton = document.getElementById('home-id-avatar');
    if (!profile || !avatarButton) return;
    const profileParts = Array.from(profile.querySelectorAll('.home-id-card, .home-id-avatar, .home-id-name'));
    const controlKey = {
        'garden-entry-multiplayer': 'multiplayer',
        'story-mode-entry-row': 'story',
        'solo-training-entry-row': 'training',
        'minigame-2048-entry-row': 'leisure',
    };
    const controls = Array.from(scene.children).map((row) => ({
        row, button: row.querySelector('button'), key: controlKey[row.id],
    })).filter(({ button, key }) => button && key);
    const toolbar = root.querySelector('#app > .top-action-buttons');
    const pass = document.getElementById('btn-pass-top');
    const title = view.querySelector('.title-main');
    const tip = document.getElementById('gtn-tips');
    let wallet;
    const obstacles = Array.from(view.querySelectorAll(
        '.title-main, .title-sub, .beta-mode-badge, ' +
        '#account-warning-banner, #login-error, #garden-entry-tools button, #garden-entry-tools a, .home-copyright, .home-icp',
    ));
    if (toolbar) obstacles.push(...toolbar.querySelectorAll('.top-icon-btn'));
    const status = document.querySelector('#app > .status-bar');
    if (status) obstacles.push(status);
    const context = document.createElement('canvas').getContext('2d');
    const textPainter = window.GTNExperimentalEntryText;
    const highContrast = window.matchMedia('(forced-colors: active)');
    const maxFont = { multiplayer: 76, story: 45, training: 42, leisure: 38 };
    const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
    const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
    const pixels = (value) => `${Math.round(value * 100) / 100}px`;
    let fontRevision = 0;

    function bounds(points) {
        return {
            left: Math.min(...points.map((point) => point[0])),
            right: Math.max(...points.map((point) => point[0])),
            top: Math.min(...points.map((point) => point[1])),
            bottom: Math.max(...points.map((point) => point[1])),
        };
    }

    function fits(a, b) {
        const rounding = .1;
        return a.left >= b.left - rounding && a.right <= b.right + rounding &&
            a.top >= b.top - rounding && a.bottom <= b.bottom + rounding;
    }

    function overlaps(a, b, gap = 3) {
        return a.left < b.right + gap && a.right > b.left - gap &&
            a.top < b.bottom + gap && a.bottom > b.top - gap;
    }

    function cropOffsets(canvas, image, min, max, leading, trailing, alignment) {
        const overflow = Math.max(0, image - canvas);
        const preferred = -overflow * alignment;
        const earliest = Math.max(-overflow, leading - min);
        const latest = Math.min(0, canvas - trailing - max);
        if (earliest > latest) return [...new Set([preferred, -overflow, 0])];
        return [...new Set([clamp(preferred, earliest, latest), earliest, latest, (earliest + latest) / 2])];
    }

    function artScales(cover, minimum, contentSize, artSpan, preferFramed = false) {
        const framed = clamp((contentSize - 14) / artSpan, minimum, (cover + minimum) / 2);
        return [...new Set(preferFramed ? [framed, cover, minimum] : [cover, framed, minimum])];
    }

    function projectivePlane(points) {
        // Unit rectangle-to-quad homography, relative to the projected top-left corner.
        const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = points;
        const dx1 = x1 - x2;
        const dx2 = x3 - x2;
        const dx3 = x0 - x1 + x2 - x3;
        const dy1 = y1 - y2;
        const dy2 = y3 - y2;
        const dy3 = y0 - y1 + y2 - y3;
        const determinant = dx1 * dy2 - dx2 * dy1;
        if (Math.abs(determinant) < 0.01) return null;
        const g = (dx3 * dy2 - dx2 * dy3) / determinant;
        const h = (dx1 * dy3 - dx3 * dy1) / determinant;
        const a = (1 + g) * (x1 - x0);
        const b = (1 + h) * (x3 - x0);
        const d = (1 + g) * (y1 - y0);
        const e = (1 + h) * (y3 - y0);
        return {
            point(u, v) {
                const divisor = 1 + g * u + h * v;
                return [x0 + (a * u + b * v) / divisor, y0 + (d * u + e * v) / divisor];
            },
            transform(width, height) {
                const matrix = [
                    a / width, d / width, 0, g / width,
                    b / height, e / height, 0, h / height,
                    0, 0, 1, 0, 0, 0, 0, 1,
                ];
                return `matrix3d(${matrix.map((value) => Math.round(value * 1e7) / 1e7).join(',')})`;
            },
        };
    }

    function measureLabel(control) {
        const text = control.button.textContent.trim().replace(/\s+/gu, ' ');
        const style = getComputedStyle(control.button);
        context.font = `700 32px ${style.fontFamily}`;
        const textWidth = Math.max(1, context.measureText(text).width);
        const words = text.split(/\s+/u);
        const pieces = words.length === 1 && /[\u3000-\u9fff]/u.test(text) ? Array.from(text) : words;
        const joiner = words.length === 1 ? '' : ' ';
        let twoLineWidth = textWidth;
        let twoLines = [text];
        for (let i = 1; i < pieces.length; i += 1) {
            const lines = [pieces.slice(0, i).join(joiner), pieces.slice(i).join(joiner)];
            const lineWidth = Math.max(...lines.map((line) => context.measureText(line).width));
            if (lineWidth < twoLineWidth) {
                twoLineWidth = lineWidth;
                twoLines = lines;
            }
        }
        return {
            ...control, text, textWidth, twoLines, twoLineWidth, hasWordBreaks: words.length > 1,
            fontFamily: style.fontFamily, fill: style.color, loading: control.button.classList.contains('is-loading'),
        };
    }

    function captionLayout(control, width, height, limit) {
        const spinnerWidth = control.loading ? 22 : 0;
        const available = Math.max(1, (width - spinnerWidth) * .85);
        const singleLine = Math.min(limit, height * .69, 32 * available / control.textWidth);
        const twoLine = Math.min(limit, height * .42, 32 * available / control.twoLineWidth);
        const wrap = twoLine >= singleLine + 3 && (control.hasWordBreaks || singleLine < 22);
        const font = Math.floor(Math.max(1, wrap ? twoLine : singleLine));
        return {
            wrap, font, spinnerWidth,
            lines: wrap ? control.twoLines : [control.text],
            inkWidth: font * (wrap ? control.twoLineWidth : control.textWidth) / 32,
        };
    }

    function measureFace(control, points, targetSize) {
        const [tl, tr, br, bl] = points;
        const top = distance(tl, tr);
        const bottom = distance(bl, br);
        const left = distance(tl, bl);
        const right = distance(tr, br);
        const width = (top + bottom) / 2;
        const height = (left + right) / 2;
        // Measure the perpendicular height as well as the slanted side length.
        const perpendicular = (a, b, c) => Math.abs(
            (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]),
        ) / distance(a, b);
        const hitHeight = Math.min(perpendicular(tl, tr, bl), perpendicular(bl, br, tr));
        if (Math.min(top, bottom, hitHeight) < targetSize) return null;
        const plane = projectivePlane(points);
        if (!plane) return null;

        const caption = captionLayout(control, width, hitHeight, maxFont[control.key]);
        const readability = caption.font * Math.min(top, bottom) / width;
        if (readability < 15) return null;
        return { row: control.row, bounds: bounds(points), width, height, caption, transform: plane.transform(width, height), origin: tl };
    }

    function paintCaption(control, face, compact, stageWidth, stageHeight) {
        const { button, row } = control;
        if (!textPainter || highContrast.matches || !control.text) {
            button.removeAttribute('data-entry-caption-painted');
            return;
        }
        const width = face?.width ?? button.offsetWidth;
        const height = face?.height ?? button.offsetHeight;
        const fallbackSize = compact && stageHeight <= 380
            ? clamp(stageWidth * .033, 17, 21)
            : clamp(window.innerWidth / stageScale * .0245, 21, 32);
        const { font, lines, spinnerWidth, inkWidth } = face?.caption
            ?? captionLayout(control, width, height, fallbackSize);
        const { fontFamily, fill } = control;
        const canvas = row.querySelector('.garden-mode-caption') || document.createElement('canvas');
        if (!canvas.parentNode) {
            canvas.className = 'garden-painted-layer garden-mode-caption';
            canvas.setAttribute('aria-hidden', 'true');
            row.appendChild(canvas);
        }
        const key = JSON.stringify([font, fontFamily, fill, lines, spinnerWidth, fontRevision]);
        const drawn = textPainter.paint(canvas, width, height, key, (ctx) => {
            ctx.font = `700 ${font}px ${fontFamily}`;
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillStyle = fill;
            if (control.key === 'multiplayer') {
                ctx.shadowColor = '#452617';
                ctx.shadowOffsetY = 2;
            }
            lines.forEach((line, i) => {
                const dy = (i - (lines.length - 1) / 2) * font * 1.08;
                ctx.fillText(line, (width + spinnerWidth) / 2, height / 2 + dy);
            });
        });
        button.toggleAttribute('data-entry-caption-painted', drawn);
        if (drawn && control.loading) {
            row.style.setProperty('--entry-caption-spinner-left', pixels((width - inkWidth - spinnerWidth) / 2));
        }
    }

    function visibleFace(control, x, y, viewBounds, blocked, targetSize) {
        const points = control.points.map(([px, py]) => [px + x, py + y]);
        const plane = projectivePlane(points);
        if (!plane) return null;
        // First try the full face. A shallow inset leaves the label on its plane
        // when decoration or a neighboring tool is near the edge of the plaque.
        for (const [left, top, right, bottom] of [
            [0, 0, 1, 1],
            [.06, 0, .94, 1],
            [.05, 0, .95, .85],
            [.05, .08, .95, 1],
        ]) {
            const corners = [
                plane.point(left, top), plane.point(right, top),
                plane.point(right, bottom), plane.point(left, bottom),
            ];
            const footprint = bounds(corners);
            if (!fits(footprint, viewBounds) || blocked.some((block) => overlaps(footprint, block))) continue;
            const face = measureFace(control, corners, targetSize);
            if (face) return face;
        }
        return null;
    }

    function reserveFallbackSpace(faces, count, width, bottom, blocked) {
        // The mixed layout uses a single narrow column at the left of the scene.
        while (faces.length && faces.length < count) {
            const unplaced = count - faces.length;
            const dock = {
                left: 12,
                right: 18 + Math.min(width * .34, 240),
                top: bottom - unplaced * 82,
                bottom: bottom - 10,
            };
            if (blocked.some((block) => overlaps(block, dock))) return [];
            const clear = faces.filter((face) => !overlaps(face.bounds, dock));
            if (clear.length === faces.length) break;
            faces = clear;
        }
        return faces;
    }

    function spacePortraitTip(portrait, height, localBounds, active) {
        if (!portrait || tip?.dataset.view !== view.id || !tip.getClientRects().length) return;
        const previous = Number.parseFloat(root.style.getPropertyValue('--entry-tip-lift')) || 0;
        const current = localBounds(tip.getBoundingClientRect());
        const original = { ...current, top: current.top + previous, bottom: current.bottom + previous };
        const buttons = active.map(({ button }) => localBounds(button.getBoundingClientRect()))
            .sort((first, second) => second.bottom - first.bottom);
        let lift = 0;
        for (const rect of buttons) {
            const shifted = { ...original, top: original.top - lift, bottom: original.bottom - lift };
            if (overlaps(shifted, rect, 8)) lift = original.bottom - rect.top + 8;
        }
        const next = original.top - lift >= height * .48 ? pixels(lift) : '0px';
        if (root.style.getPropertyValue('--entry-tip-lift') !== next) root.style.setProperty('--entry-tip-lift', next);
    }

    let frame = 0;
    function update() {
        frame = 0;
        if (root.dataset.uiShell !== 'experimental' || view.classList.contains('hidden')) return;
        if (syncStageScale()) schedule();
        const width = scene.clientWidth;
        const height = scene.clientHeight;
        if (!width || !height || !context) return;
        const portrait = width <= height;
        const composition = portrait ? 'portrait' : 'wide';
        const compact = !portrait && (height <= 650 || width / height >= 2.2);
        const tight = compact && height <= 380;
        const { width: artWidth, height: artHeight, controls: props, avatar } = geometry[composition];
        const fillX = width / artWidth;
        const fillY = height / artHeight;
        const cover = Math.max(fillX, fillY);
        if (view.dataset.entryScene !== composition) view.dataset.entryScene = composition;
        view.toggleAttribute('data-entry-compact', compact);
        view.toggleAttribute('data-entry-tight', tight);
        const profileSize = Math.min(avatar.width * cover * (compact ? .88 : 1.09), width * .37);
        container.style.setProperty('--entry-profile-size', pixels(profileSize));
        const clip = scene.getBoundingClientRect();
        if (!clip.width || !clip.height) return;
        const localBounds = (r) => ({
            left: (r.left - clip.left) * width / clip.width,
            right: (r.right - clip.left) * width / clip.width,
            top: (r.top - clip.top) * height / clip.height,
            bottom: (r.bottom - clip.top) * height / clip.height,
        });
        if (!wallet) {
            wallet = document.getElementById('dew-hud');
            if (wallet) sizes?.observe(wallet);
        }
        const walletBounds = wallet?.getClientRects().length ? localBounds(wallet.getBoundingClientRect()) : null;
        if (toolbar) {
            const walletSpace = portrait && walletBounds ? clamp(width - walletBounds.left + 4, 0, width * .37) : 0;
            toolbar.style.setProperty('--entry-wallet-space', pixels(walletSpace));
        }
        const toolbarClip = toolbar?.getClientRects().length ? toolbar.getBoundingClientRect() : null;
        const toolbarBottom = toolbarClip ? localBounds(toolbarClip).bottom + 36 : 0;
        container.style.setProperty('--entry-toolbar-title-top', pixels(toolbarBottom));
        const passBounds = pass?.getClientRects().length ? localBounds(pass.getBoundingClientRect()) : null;
        let titleLane = width;
        if (passBounds && title && passBounds.bottom + 12 > localBounds(title.getBoundingClientRect()).top) {
            const leftPadding = Number.parseFloat(getComputedStyle(container).paddingLeft) || 0;
            titleLane = passBounds.left - leftPadding - 14;
            if (titleLane < 140) {
                titleLane = width;
                container.style.setProperty('--entry-toolbar-title-top', pixels(Math.max(toolbarBottom, passBounds.bottom + 34)));
            }
        }
        container.style.setProperty('--entry-title-lane', pixels(titleLane));
        textPainter?.sync();
        const fixedObstacles = obstacles.flatMap((element) => {
            if (!element.getClientRects().length || getComputedStyle(element).visibility !== 'visible') return [];
            if (toolbarClip && element.parentElement === toolbar && element !== pass) {
                const { left, right, top, bottom } = element.getBoundingClientRect();
                const visibleLeft = Math.max(left, toolbarClip.left);
                const visibleRight = Math.min(right, toolbarClip.right);
                return visibleRight > visibleLeft
                    ? [localBounds({ left: visibleLeft, right: visibleRight, top, bottom })]
                    : [];
            }
            const painted = textPainter?.bounds(element);
            if (painted) return [localBounds(painted)];
            if (!element.matches('.title-main, .title-sub')) return [localBounds(element.getBoundingClientRect())];
            const text = document.createRange();
            text.selectNodeContents(element);
            return Array.from(text.getClientRects(), localBounds);
        });
        if (walletBounds) fixedObstacles.push(walletBounds);
        const statusTop = status?.getClientRects().length
            ? localBounds(status.getBoundingClientRect()).top - 4
            : height;
        const style = getComputedStyle(scene);
        const safe = (edge, minimum) => Math.max(
            minimum, Number.parseFloat(style.getPropertyValue(`--entry-safe-${edge}`)) || 0,
        );
        const viewBounds = {
            left: safe('left', 8), top: safe('top', 6), right: width - safe('right', 8),
            bottom: Math.min(height - safe('bottom', 6), statusTop),
        };
        container.style.setProperty('--entry-shelf-bottom', pixels(height - viewBounds.bottom + 8));
        const active = controls.filter(({ button }) => button.getClientRects().length)
            .map(measureLabel);
        if (!active.length) return;
        const profileBounds = localBounds(profile.getBoundingClientRect());
        const profileWidth = profileBounds.right - profileBounds.left;
        const profileHeight = profileBounds.bottom - profileBounds.top;
        const avatarBounds = localBounds(avatarButton.getBoundingClientRect());
        const avatarHeight = avatarBounds.bottom - avatarBounds.top;
        const profileObstacles = profileParts.filter((element) => element.getClientRects().length)
            .map((element) => localBounds(element.getBoundingClientRect()));
        const extent = bounds(active.flatMap(({ key }) => props[key]));
        const alignmentX = Number(style.getPropertyValue('--scene-align-x'));
        const alignmentY = Number(style.getPropertyValue('--scene-align-y'));
        const targetSize = clamp(Math.min(width, height) * .08, 34, 44);
        const preferFramed = portrait && cover > fillX * 1.55;
        const scales = fillX < fillY
            ? artScales(cover, fillX, viewBounds.right - viewBounds.left, extent.right - extent.left, preferFramed).map((sx) => [sx, cover])
            : artScales(cover, fillY, viewBounds.bottom - viewBounds.top, extent.bottom - extent.top).map((sy) => [cover, sy]);
        const profileBottom = viewBounds.bottom - (tight ? 6 : 0);
        const dockRight = 18 + Math.min(width * .34, 240);
        let placement;
        // On tall screens leave more of the table in frame. The buttons always follow the art scale.
        search: for (const [sx, sy] of scales) {
            const imageWidth = sx * artWidth;
            const imageHeight = sy * artHeight;
            const cropX = cropOffsets(width, imageWidth, extent.left * sx, extent.right * sx,
                viewBounds.left, width - viewBounds.right, alignmentX);
            const cropY = cropOffsets(height, imageHeight, extent.top * sy, extent.bottom * sy,
                viewBounds.top, height - viewBounds.bottom, alignmentY);
            const projected = active.map((control) => ({
                ...control, points: props[control.key].map(([x, y]) => [x * sx, y * sy]),
            }));
            for (const x of cropX) {
                for (const y of cropY) {
                    const inset = profileWidth / 2 + (compact ? 4 : 10);
                    const leftEdge = Math.min(width / 2, viewBounds.left + inset);
                    const rightEdge = Math.max(width / 2, viewBounds.right - inset);
                    const avatarX = compact ? avatar.x - avatar.width * .17 : avatar.x;
                    const profileX = clamp(x + avatarX * sx, leftEdge, rightEdge);
                    const profileTop = clamp(y + avatar.ground * sy - avatarHeight,
                        viewBounds.top, Math.max(viewBounds.top, profileBottom - profileHeight));
                    const dx = profileX - profileWidth / 2 - profileBounds.left;
                    const dy = profileTop - profileBounds.top;
                    const blocked = fixedObstacles.concat(profileObstacles.map((rect) => ({
                        left: rect.left + dx, right: rect.right + dx, top: rect.top + dy, bottom: rect.bottom + dy,
                    })));
                    const bottom = Math.min(height - 76, ...blocked
                        .filter((rect) => rect.top > height * .58 && rect.left < dockRight)
                        .map((rect) => rect.top));
                    const faces = [];
                    if (!highContrast.matches) {
                        for (const control of projected) {
                            const face = visibleFace(control, x, y, viewBounds, blocked, targetSize);
                            if (face && !faces.some((placed) => overlaps(face.bounds, placed.bounds, 0))) faces.push(face);
                        }
                    }
                    const clear = reserveFallbackSpace(faces, active.length, width, bottom, blocked);
                    if (!placement || clear.length > placement.faces.length) {
                        placement = { x, y, imageWidth, imageHeight, profileX, profileTop, bottom, faces: clear };
                    }
                    if (highContrast.matches || clear.length === active.length) break search;
                }
            }
        }

        const { x, y, imageWidth, imageHeight, profileX, profileTop, bottom, faces } = placement;
        container.style.setProperty('--entry-picture-width', pixels(imageWidth));
        container.style.setProperty('--entry-picture-height', pixels(imageHeight));
        container.style.setProperty('--entry-crop-x', pixels(x));
        container.style.setProperty('--entry-crop-y', pixels(y));
        container.style.setProperty('--entry-controls-bottom', pixels(height - bottom + 10));

        container.style.setProperty('--entry-profile-left', pixels(profileX));
        container.style.setProperty('--entry-profile-top', pixels(profileTop));
        const [shadowX, shadowY] = avatar.shadow;
        const cropAspect = (imageWidth / artWidth) / (imageHeight / artHeight);
        container.style.setProperty('--entry-shadow-shear', (shadowX * cropAspect).toFixed(4));
        container.style.setProperty('--entry-shadow-depth', shadowY);

        const mounted = new Map(faces.map((face) => [face.row, face]));
        for (const { row } of controls) row.toggleAttribute('data-entry-face', mounted.has(row));
        for (const face of faces) {
            face.row.toggleAttribute('data-entry-face-wrap', face.caption.wrap);
            face.row.style.setProperty('--entry-label-x', pixels(face.origin[0]));
            face.row.style.setProperty('--entry-label-y', pixels(face.origin[1]));
            face.row.style.setProperty('--entry-label-width', pixels(face.width));
            face.row.style.setProperty('--entry-label-height', pixels(face.height));
            face.row.style.setProperty('--entry-label-font', pixels(face.caption.font));
            face.row.style.setProperty('--entry-label-transform', face.transform);
        }
        scene.dataset.entryLayout = faces.length === active.length ? 'projected' : faces.length ? 'mixed' : 'shelf';
        for (const control of active) paintCaption(control, mounted.get(control.row), compact, width, height);
        spacePortraitTip(portrait, height, localBounds, active);
    }

    function schedule() {
        if (!frame) frame = window.requestAnimationFrame(update);
    }

    window.addEventListener('resize', schedule);
    window.addEventListener('focus', schedule);
    window.addEventListener('pageshow', schedule);
    document.addEventListener('visibilitychange', schedule);
    mobilePointer.addEventListener?.('change', schedule);
    window.screen.orientation?.addEventListener?.('change', schedule);
    highContrast.addEventListener?.('change', schedule);
    const sizes = window.ResizeObserver ? new ResizeObserver(schedule) : null;
    if (sizes) {
        sizes.observe(scene);
        sizes.observe(profile);
        if (toolbar) sizes.observe(toolbar);
        if (tip) sizes.observe(tip);
        obstacles.forEach((element) => sizes.observe(element));
        controls.forEach(({ button }) => sizes.observe(button));
    }
    const changes = new MutationObserver(schedule);
    changes.observe(root, { attributes: true, attributeFilter: ['data-ui-shell', 'class', 'lang'] });
    changes.observe(view, { attributes: true, attributeFilter: ['class'] });
    changes.observe(scene, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class', 'hidden'] });
    const onFontsUpdated = () => {
        fontRevision += 1;
        schedule();
    };
    document.fonts?.ready.then(onFontsUpdated);
    document.fonts?.addEventListener('loadingdone', onFontsUpdated);
    schedule();
})();
