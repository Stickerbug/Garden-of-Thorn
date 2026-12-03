/* Position the original home buttons on the four projected sign faces. */
(() => {
    'use strict';

    // BEGIN generated scene geometry
    const geometry = {"wide":{"width":960,"height":540,"controls":{"multiplayer":[[567.67,90.14],[895.72,92.56],[887.93,167.9],[566.07,163.72]],"story":[[700.96,230.45],[838.97,224.85],[854.56,338.75],[707.46,343.21]],"training":[[444.39,411.11],[624.46,416.92],[622.59,464.78],[444.85,458.4]],"leisure":[[744.23,406.46],[918.38,411.89],[920.23,480.99],[744.47,474.61]]},"avatar":{"x":287,"y":351.52,"ground":409,"width":121}},"portrait":{"width":600,"height":800,"controls":{"multiplayer":[[136.49,596.19],[466.08,589.39],[460.16,655.39],[142.39,662.78]],"story":[[352.71,226.95],[451.58,220.8],[458.22,309.02],[356.35,315.48]],"training":[[133.65,456.79],[278.11,454.6],[278.65,503.61],[137.77,506.03]],"leisure":[[340.92,447.13],[475.09,445.13],[476.06,500.59],[341.73,502.89]]},"avatar":{"x":148,"y":318.6,"ground":368,"width":104}}};
    // END generated scene geometry

    const root = document.documentElement;
    const view = document.getElementById('view-login');
    const scene = document.getElementById('garden-entry-scene');
    if (!view || !scene) return;

    const container = view.querySelector('.login-container');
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
    const obstacles = Array.from(view.querySelectorAll(
        '.title-main, .title-sub, #home-identity-widget button, #input-nickname, ' +
        '#account-warning-banner, #login-error, #garden-entry-tools button, #garden-entry-tools a, .home-copyright, .home-icp',
    ));
    if (toolbar) obstacles.push(...toolbar.querySelectorAll('.top-icon-btn'));
    const status = document.querySelector('#app > .status-bar');
    if (status) obstacles.push(status);
    const context = document.createElement('canvas').getContext('2d');
    const touch = window.matchMedia('(pointer: coarse)');
    const highContrast = window.matchMedia('(forced-colors: active)');
    const maxFont = { multiplayer: 76, story: 45, training: 42, leisure: 38 };
    const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
    const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
    const pixels = (value) => `${Math.round(value * 100) / 100}px`;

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
        return [...new Set([clamp(preferred, earliest, latest), earliest, latest])];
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

    function measureFace(control, points) {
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
        if (Math.min(top, bottom, hitHeight) < 44) return null;
        const plane = projectivePlane(points);
        if (!plane) return null;

        const text = control.button.textContent.trim();
        context.font = `700 32px ${getComputedStyle(control.button).fontFamily}`;
        const textWidth = Math.max(1, context.measureText(text).width);
        const spinnerWidth = control.button.classList.contains('is-loading') ? 26 : 0;
        const font = Math.floor(Math.min(
            maxFont[control.key], hitHeight * .69, 32 * (width - spinnerWidth) * .87 / textWidth,
        ));
        const readability = font * Math.min(top, bottom) / width;
        if (readability < (touch.matches ? 21 : 17)) return null;
        return { ...control, bounds: bounds(points), width, height, font, transform: plane.transform(width, height), origin: tl };
    }

    function visibleFace(control, x, y, viewBounds, blocked) {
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
            const face = measureFace(control, corners);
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

    let frame = 0;
    function update() {
        frame = 0;
        if (root.dataset.uiShell !== 'experimental') return;
        const width = scene.clientWidth;
        const height = scene.clientHeight;
        if (!width || !height) return;
        const style = getComputedStyle(scene);
        const sceneGeometry = geometry[style.getPropertyValue('--scene-layout').trim()];
        if (!sceneGeometry || !context) return;
        const scale = Math.max(width / sceneGeometry.width, height / sceneGeometry.height);
        const imageWidth = sceneGeometry.width * scale;
        const imageHeight = sceneGeometry.height * scale;
        const clip = scene.getBoundingClientRect();
        const localBounds = (r) => ({
            left: (r.left - clip.left) * width / clip.width,
            right: (r.right - clip.left) * width / clip.width,
            top: (r.top - clip.top) * height / clip.height,
            bottom: (r.bottom - clip.top) * height / clip.height,
        });
        const toolbarClip = toolbar?.getClientRects().length ? toolbar.getBoundingClientRect() : null;
        const toolbarBottom = toolbarClip ? localBounds(toolbarClip).bottom + 26 : 0;
        container.style.setProperty('--entry-toolbar-title-top', pixels(toolbarBottom));
        const blocked = obstacles.flatMap((element) => {
            if (!element.getClientRects().length || getComputedStyle(element).visibility !== 'visible') return [];
            if (toolbarClip && element.parentElement === toolbar) {
                const { left, right, top, bottom } = element.getBoundingClientRect();
                const visibleLeft = Math.max(left, toolbarClip.left);
                const visibleRight = Math.min(right, toolbarClip.right);
                return visibleRight > visibleLeft
                    ? [localBounds({ left: visibleLeft, right: visibleRight, top, bottom })]
                    : [];
            }
            if (!element.matches('.title-main, .title-sub, .home-copyright')) return [localBounds(element.getBoundingClientRect())];
            const text = document.createRange();
            text.selectNodeContents(element);
            return Array.from(text.getClientRects(), localBounds);
        });
        const bottom = Math.min(height - 76, ...blocked.filter((rect) => rect.top > height * .58).map((rect) => rect.top));
        const statusTop = status?.getClientRects().length
            ? localBounds(status.getBoundingClientRect()).top - 4
            : height;
        const viewBounds = { left: 8, top: 6, right: width - 8, bottom: Math.min(height - 6, statusTop) };
        const active = controls.filter(({ button }) => button.getClientRects().length)
            .map((control) => ({
                ...control, points: sceneGeometry.controls[control.key].map(([x, y]) => [x * scale, y * scale]),
            }));
        if (!active.length) return;
        const extent = bounds(active.flatMap(({ points }) => points));
        const alignmentX = Number(style.getPropertyValue('--scene-align-x'));
        const alignmentY = Number(style.getPropertyValue('--scene-align-y'));
        const cropX = cropOffsets(width, imageWidth, extent.left, extent.right, viewBounds.left, width - viewBounds.right, alignmentX);
        const cropY = cropOffsets(height, imageHeight, extent.top, extent.bottom, viewBounds.top, height - viewBounds.bottom, alignmentY);
        let placement = { x: cropX[0], y: cropY[0], faces: [] };
        if (!highContrast.matches) {
            for (const x of cropX) {
                for (const y of cropY) {
                    const faces = [];
                    for (const control of active) {
                        const face = visibleFace(control, x, y, viewBounds, blocked);
                        if (face && !faces.some((placed) => overlaps(face.bounds, placed.bounds, 0))) faces.push(face);
                    }
                    const clear = reserveFallbackSpace(faces, active.length, width, bottom, blocked);
                    if (clear.length > placement.faces.length) placement = { x, y, faces: clear };
                    if (placement.faces.length === active.length) break;
                }
                if (placement.faces.length === active.length) break;
            }
        }

        const { x, y, faces } = placement;
        container.style.setProperty('--entry-picture-width', pixels(imageWidth));
        container.style.setProperty('--entry-picture-height', pixels(imageHeight));
        container.style.setProperty('--entry-crop-x', pixels(x));
        container.style.setProperty('--entry-crop-y', pixels(y));
        container.style.setProperty('--entry-controls-bottom', pixels(height - bottom + 10));

        const { avatar } = sceneGeometry;
        const compactAvatar = style.getPropertyValue('--entry-compact-table-avatar').trim() === '1';
        const baseAvatarWidth = avatar.width || sceneGeometry.width * .12;
        const avatarWidth = compactAvatar ? baseAvatarWidth * .55 : baseAvatarWidth;
        const tabletopPosition = compactAvatar ? avatar.x + baseAvatarWidth * .64 : avatar.x;
        const avatarY = compactAvatar ? avatar.ground - avatarWidth * .48 : avatar.y;
        const avatarInset = Math.min(width * .5, avatarWidth * scale * .5 + 9);
        const avatarX = clamp(tabletopPosition, (avatarInset - x) / scale, (width - avatarInset - x) / scale);
        container.style.setProperty('--flower-x', avatarX / sceneGeometry.width);
        container.style.setProperty('--flower-y', avatarY / sceneGeometry.height);
        container.style.setProperty('--flower-ground', avatar.ground / sceneGeometry.height);
        container.style.setProperty('--flower-width', avatarWidth / sceneGeometry.width);

        const mounted = new Set(faces.map(({ row }) => row));
        for (const { row } of controls) row.toggleAttribute('data-entry-face', mounted.has(row));
        for (const face of faces) {
            face.row.style.setProperty('--entry-label-x', pixels(face.origin[0]));
            face.row.style.setProperty('--entry-label-y', pixels(face.origin[1]));
            face.row.style.setProperty('--entry-label-width', pixels(face.width));
            face.row.style.setProperty('--entry-label-height', pixels(face.height));
            face.row.style.setProperty('--entry-label-font', pixels(face.font));
            face.row.style.setProperty('--entry-label-transform', face.transform);
        }
        scene.dataset.entryLayout = faces.length === active.length ? 'projected' : faces.length ? 'mixed' : 'shelf';
    }

    function schedule() {
        if (!frame) frame = window.requestAnimationFrame(update);
    }

    window.addEventListener('resize', schedule);
    toolbar?.addEventListener('scroll', schedule, { passive: true });
    if (window.ResizeObserver) {
        const sizes = new ResizeObserver(schedule);
        sizes.observe(scene);
        obstacles.forEach((element) => sizes.observe(element));
    }
    const changes = new MutationObserver(schedule);
    changes.observe(root, { attributes: true, attributeFilter: ['data-ui-shell', 'class', 'lang'] });
    changes.observe(scene, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class', 'hidden'] });
    document.fonts?.ready.then(schedule);
    schedule();
})();
