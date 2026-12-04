/* 玩家形象的共享皮肤目录。贴图在五官下方，装饰在五官上方；
   游戏、故事模式与合成小游戏共用，避免各页面款式不一致。 */
(() => {
  /* 玩家皮肤贴图版本号：换图/改 viewBox 时 bump，让浏览器的缓存失效。
     只跟玩家皮肤素材挂钩，不随整体静态版本每次部署变化。 */
  const PLAYER_SKIN_ART_REVISION = 3;

  function withArtRevision(url) {
    if (!url || url.startsWith('data:')) return url || '';
    return `${url}${url.includes('?') ? '&' : '?'}v=${PLAYER_SKIN_ART_REVISION}`;
  }

  const SKIN_RIM_PERCENT = 7.5;
  const BODY_VIEWBOX_SIZE = 283.46;
  const BODY_STROKE = BODY_VIEWBOX_SIZE * SKIN_RIM_PERCENT / 100;
  const BODY_PAINT = `fill="__FILL__" stroke="__STROKE__" stroke-width="${BODY_STROKE.toFixed(2)}"`;
  const BODY_CENTER = BODY_VIEWBOX_SIZE / 2;
  const BODY_RADIUS = ((BODY_VIEWBOX_SIZE - BODY_STROKE) / 2).toFixed(2);
  const CIRCLE_BODY = `<circle cx="${BODY_CENTER}" cy="${BODY_CENTER}" r="${BODY_RADIUS}" ${BODY_PAINT}/>`;
  const ART = Object.freeze({
    circle: CIRCLE_BODY,
    ghost: `<g opacity=".1">${CIRCLE_BODY}</g>`,
    brainDamage: `<path d="M268.64 148.08c-1.02 9.51-.41 18.51-2.43 26.36-7.32 28.45-18.11 41.86-37.05 71.18-10.1 15.64-41.19 11.17-76.57 18.96-26.39 5.81-33.58-6.33-68.3-31.09C24.25 190.67-12.87 123.42 27.14 91.66c21.86-17.35 34.71-33.2 45.25-44.94 17.92-19.95 10.04-25.57 36-30.84 9.94-2.01 37.39 6.37 62.81 14.32 47.82 14.94 89.27 31.31 97.87 57.03 7.79 23.31 1.97 38.42-.44 60.85Z" ${BODY_PAINT} stroke-miterlimit="10"/>`,
  });
  const definitions = [
    {
      id: 'classic',
      names: { zh: '经典', en: 'Classic', fr: 'Classique', ja: 'クラシック' },
      texture: '',
      decoration: '',
    },
    {
      id: 'faceless',
      names: { zh: '无脸', en: 'Faceless', fr: 'Sans visage', ja: '無顔' },
      texture: '/static/assets/player-avatars/faceless-body.svg',
      art: ART.circle,
      decoration: '',
      bodyArt: true,
      hideEyes: true,
      lookRotateOffset: 90,
      hideMouth: true,
    },
    {
      id: 'ghost',
      names: { zh: '幽灵', en: 'Ghost', fr: 'Fantôme', ja: 'ゴースト' },
      texture: '/static/assets/player-avatars/ghost-body.svg',
      art: ART.ghost,
      decoration: '',
      bodyArt: true,
    },
    {
      id: 'brain_damage',
      names: { zh: '脑损伤', en: 'Brain Damage', fr: 'Lésion cérébrale', ja: '脳損傷' },
      texture: '/static/assets/player-avatars/brain-damage-body.svg',
      art: ART.brainDamage,
      decoration: '',
      bodyArt: true,
      faceRotate: 18,
    },
    {
      id: 'corrupted',
      names: { zh: '腐化', en: 'Corrupted', fr: 'Corrompu', ja: '腐化' },
      texture: '/static/assets/player-avatars/corrupted-body.svg',
      decoration: '',
      bodyArt: true,
      fixedColor: true,
    },
    {
      id: 'mark',
      names: { zh: '标记', en: 'Mark', fr: 'Marque', ja: 'マーク' },
      texture: '/static/assets/player-avatars/mark-body.svg',
      decoration: '',
      bodyArt: true,
      fixedColor: true,
    },
    {
      id: 'nazar',
      names: { zh: '邪眼', en: 'Nazar', fr: 'Nazar', ja: 'ナザール' },
      texture: '/static/assets/player-avatars/nazar-body.svg',
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      lookRotateOffset: 90,
      hideMouth: true,
    },
    {
      id: 'right_angle',
      names: { zh: '直角', en: 'Right Angle', fr: 'Angle droit', ja: '直角' },
      texture: '/static/assets/player-avatars/right-angle-body.svg',
      art: ART.circle,
      decoration: '',
      bodyArt: true,
      faceRotate: -90,
    },
    {
      id: 'centipede_head',
      names: { zh: '蜈蚣头', en: 'Centipede Head', fr: 'Tête de mille-pattes', ja: 'ムカデの頭' },
      texture: '/static/assets/player-avatars/centipede-head.svg',
      lookRotateOffset: 45,
      smoothLook: true,
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      hideMouth: true,
      textureRotate: 90,
    },
    {
      id: 'desert_centipede_head',
      names: { zh: '沙漠蜈蚣头', en: 'Desert Centipede Head', fr: 'Tête de mille-pattes du désert', ja: '砂漠ムカデの頭' },
      texture: '/static/assets/player-avatars/desert-centipede-head.svg',
      lookRotateOffset: 45,
      smoothLook: true,
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      hideMouth: true,
      textureRotate: 90,
    },
    {
      id: 'evil_centipede_head',
      names: { zh: '邪恶蜈蚣头', en: 'Evil Centipede Head', fr: 'Tête de mille-pattes maléfique', ja: '邪悪なムカデの頭' },
      texture: '/static/assets/player-avatars/evil-centipede-head.svg',
      lookRotateOffset: 45,
      smoothLook: true,
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      hideMouth: true,
      textureRotate: 90,
    },
    // 赛季「塔之诅咒」角色皮肤：不进商店，由赛季/活动系统单独发放。
    {
      id: 'tower_curse_ironclad',
      names: { zh: '铁甲战士', en: 'Ironclad', fr: 'Le Ferrailleur', ja: 'アイアンクラッド' },
      texture: '/static/assets/player-avatars/tower-curse-ironclad.svg',
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      lookRotateOffset: 90,
      hideMouth: true,
    },
    {
      id: 'tower_curse_silent',
      names: { zh: '静默猎手', en: 'Silent', fr: 'La Silencieuse', ja: 'サイレント' },
      texture: '/static/assets/player-avatars/tower-curse-silent.svg',
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      lookRotateOffset: 90,
      hideMouth: true,
    },
    {
      id: 'tower_curse_defect',
      names: { zh: '故障机器人', en: 'Defect', fr: 'Le Défectueux', ja: 'ディフェクト' },
      texture: '/static/assets/player-avatars/tower-curse-defect.svg',
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      lookRotateOffset: 90,
      hideMouth: true,
    },
    {
      id: 'tower_curse_necrobinder',
      names: { zh: '亡灵契约师', en: 'Necrobinder', fr: 'Le Nécrolieur', ja: 'ネクロバインダー' },
      texture: '/static/assets/player-avatars/tower-curse-necrobinder.svg',
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      lookRotateOffset: 90,
      hideMouth: true,
    },
    {
      id: 'tower_curse_regent',
      names: { zh: '储君', en: 'Regent', fr: 'Le Régent', ja: 'リージェント' },
      texture: '/static/assets/player-avatars/tower-curse-regent.svg',
      decoration: '',
      bodyArt: true,
      fixedColor: true,
      hideEyes: true,
      lookRotateOffset: 90,
      hideMouth: true,
    },
  ].map((item) => Object.freeze({
    ...item,
    names: Object.freeze({ ...item.names }),
  }));
  const byId = new Map(definitions.map((item) => [item.id, item]));

  function normalize(value) {
    const id = String(value || '').trim().toLowerCase();
    return byId.has(id) ? id : 'classic';
  }

  function get(value) {
    return byId.get(normalize(value)) || byId.get('classic');
  }

  function normalizeColor(value, fallback) {
    const text = String(value || '').trim();
    return /^#[0-9a-fA-F]{6}$/.test(text) ? text.toUpperCase() : fallback;
  }

  function textureUrl(value, mainColor, borderColor) {
    const definition = get(value);
    if (!definition.art || definition.fixedColor) return withArtRevision(definition.texture);
    const fill = normalizeColor(mainColor, '#F2EA00');
    const stroke = normalizeColor(borderColor, '#DCDC00');
    const art = definition.art.replace(/__FILL__/g, fill).replace(/__STROKE__/g, stroke);
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${BODY_VIEWBOX_SIZE} ${BODY_VIEWBOX_SIZE}">${art}</svg>`;
    return `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`;
  }

  function renderLayers(value, options = {}) {
    const definition = get(value);
    const textureSource = textureUrl(value, options.mainColor, options.borderColor);
    const textureRotate = Number(definition.textureRotate) || 0;
    const textureStyle = textureRotate ? ` style="--skin-texture-rotate:${textureRotate}deg"` : '';
    const texture = textureSource
      ? `<img class="skin-texture-layer" src="${textureSource}" alt="" aria-hidden="true" draggable="false"${textureStyle}>`
      : '';
    const decoration = definition.decoration
      ? `<img class="skin-decoration-layer" src="${withArtRevision(definition.decoration)}" alt="" aria-hidden="true" draggable="false">`
      : '';
    return `${texture}${decoration}`;
  }

  function layerClass(value) {
    const definition = get(value);
    const classes = [];
    if (definition.texture || definition.decoration) classes.push('skin-has-layers');
    if (definition.bodyArt) classes.push('skin-has-body-art');
    if (definition.fixedColor) classes.push('skin-fixed-color');
    if (definition.hideEyes) classes.push('skin-hide-eyes');
    if (definition.hideMouth) classes.push('skin-hide-mouth');
    if (definition.smoothLook) classes.push('skin-smooth-look');
    classes.push(`skin-preset-${definition.id}`);
    return ` ${classes.join(' ')}`;
  }

  function faceStyle(value) {
    const rotate = Number(get(value).faceRotate);
    return Number.isFinite(rotate) && rotate ? `--skin-face-transform:rotate(${rotate}deg);` : '';
  }

  function lookRotation(look, skinValue) {
    const x = Number(look?.x);
    const y = Number(look?.y);
    if (!Number.isFinite(x) || !Number.isFinite(y) || Math.hypot(x, y) < 0.001) return 0;
    // 默认 0° 就是正右方；只有贴图本身横转 90° 的蜈蚣系列额外补 45°，
    // 让它们在默认视线（右上 45°）时正好回到正位。
    const offset = Number(get(skinValue).lookRotateOffset) || 0;
    return Math.atan2(y, x) * 180 / Math.PI + offset;
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  const DEFAULT_SKIN_CONFIG = Object.freeze({ primary_color: '#FFE763', eye_shape: 'oval', mouth_shape: 'original', skin_id: 'classic' });
  const SKIN_EYE_SHAPES = new Set(['oval', 'rectangle', 'diamond', 'hexagon', 'angry', 'coin', 'dizzy']);
  const SKIN_MOUTH_SHAPES = new Set(['original', 'cat', 'smirk', 'open', 'angry']);
  const DEFAULT_SKIN_LOOK = Object.freeze({ x: 0.707, y: -0.707 });
  const SKIN_LOOK_OFFSET_X_PERCENT = 38;
  const SKIN_LOOK_OFFSET_Y_PERCENT = 56;
  const SKIN_MOUTH_NORMAL_POINTS = Object.freeze([20, 18, 36, 32, 64, 32, 80, 18]);
  const SKIN_MOUTH_HURT_POINTS = Object.freeze([20, 26, 36, 12, 64, 12, 80, 26]);

  /* Geometry is relative to the inner circle. DOM avatars and the merge game's
     Canvas use these same proportions, including the inset on textured bodies. */
  const EYES = {
    oval: { width: 14.5, height: 27.2, top: 25.9, inset: 27.75 },
    rectangle: { width: 14.6, height: 24.4, top: 27.5, inset: 27.7, corner: 16 },
    diamond: {
      width: 18.2, height: 27, top: 26, inset: 25.9,
      points: [[48, 0], [52, 0], [100, 47], [100, 53], [52, 100], [48, 100], [0, 53], [0, 47]],
    },
    hexagon: {
      width: 16.6, height: 24, top: 27.5, inset: 26.7,
      points: [[25, 0], [75, 0], [100, 50], [75, 100], [25, 100], [0, 50]],
    },
    phelren: { width: 8.5, height: 17, top: 35, inset: 35 },
  };
  const PUPILS = {
    standard: { width: 84, height: 54 },
    rectangle: { width: 75, height: 55 },
    diamond: { width: 64, height: 62 },
    hexagon: { width: 69, height: 58 },
  };
  const MOUTH_VIEWBOX = Object.freeze({ width: 100, height: 56 });
  const originalMouth = { width: 38, height: 20, top: 65.25, stroke: 6.6, scaleX: 1.06, scaleY: 1.02 };
  const MOUTHS = {
    original: originalMouth,
    alternative: { ...originalMouth, top: 63 },
    phelren: { width: 33, height: 17, top: 62.5, stroke: 5.6, scaleX: 1, scaleY: 1 },
  };
  Object.values(EYES).forEach(Object.freeze);
  Object.values(PUPILS).forEach(Object.freeze);
  Object.values(MOUTHS).forEach(Object.freeze);

  function faceGeometry(eyeShape, mouthShape, phelren = false) {
    if (phelren) return { eye: EYES.phelren, pupil: PUPILS.standard, mouth: MOUTHS.phelren };
    const shape = SKIN_EYE_SHAPES.has(eyeShape) ? eyeShape : 'oval';
    const eye = EYES[shape] || EYES.oval;
    const pupil = PUPILS[shape] || PUPILS.standard;
    const mouth = mouthShape === 'original' ? MOUTHS.original : MOUTHS.alternative;
    return { eye, pupil, mouth };
  }

  function faceGeometryStyle({ eye, pupil, mouth }) {
    const mouthPivotY = SKIN_MOUTH_NORMAL_POINTS[1] / MOUTH_VIEWBOX.height * 100;
    const eyeOutline = eye.points
      ? `--skin-eye-clip:polygon(${eye.points.map(([x, y]) => `${x}% ${y}%`).join(',')});--skin-eye-radius:0;`
      : eye.corner ? `--skin-eye-radius:${eye.corner}%;` : '';
    return `--skin-rim:${SKIN_RIM_PERCENT};--skin-eye-width:${eye.width}%;--skin-eye-height:${eye.height}%;--skin-eye-top:${eye.top}%;--skin-eye-inset:${eye.inset}%;`
      + `--skin-pupil-width:${pupil.width}%;--skin-pupil-height:${pupil.height}%;`
      + `--skin-mouth-width:${mouth.width}%;--skin-mouth-height:${mouth.height}%;--skin-mouth-top:${mouth.top}%;`
      + `--skin-mouth-stroke:${mouth.stroke};--skin-mouth-scale:${mouth.scaleX} ${mouth.scaleY};--skin-mouth-pivot-y:${mouthPivotY}%;`
      + eyeOutline;
  }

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
    skin.skin_id = normalize(data.skin_id || data.skinId);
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

  function tintCanvasMask(context, image, color, x = 0, y = 0) {
    const { width, height } = context.canvas;
    context.save();
    context.drawImage(image, x, y, width, height);
    context.globalCompositeOperation = 'source-in';
    context.fillStyle = color;
    context.fillRect(0, 0, width, height);
    context.restore();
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

  function skinEyeLookVars({ x, y }, hasEyeArt) {
    const style = {
      '--skin-look-x': `${(x * SKIN_LOOK_OFFSET_X_PERCENT).toFixed(1)}%`,
      '--skin-look-y': `${(y * SKIN_LOOK_OFFSET_Y_PERCENT).toFixed(1)}%`,
    };
    if (hasEyeArt && window.GTNEyeStyles) {
      const offset = window.GTNEyeStyles.lookOffset;
      style['--skin-eye-art-x'] = `${(x * offset.x).toFixed(3)}%`;
      style['--skin-eye-art-y'] = `${(y * offset.y).toFixed(3)}%`;
    }
    return style;
  }

  function skinLookCssVars(rawLook, mirrorX, skinId, hasEyeArt) {
    const look = normalizeSkinLook(rawLook);
    if (mirrorX) look.x = -look.x;
    const style = skinEyeLookVars(look, hasEyeArt);
    style['--skin-look-rotate'] = `${lookRotation(look, skinId).toFixed(2)}deg`;
    return Object.entries(style).map(([key, value]) => `${key}:${value}`).join(';');
  }

  const HEAD_TURN_MS = 240;
  const headTurns = new WeakMap();

  function shortestTurn(from, to) {
    return (((to - from + 180) % 360) + 360) % 360 - 180;
  }

  function easedTurnAngle(turn, now) {
    const progress = Math.max(0, Math.min(1, (now - turn.start) / HEAD_TURN_MS));
    return turn.from + (turn.to - turn.from) * (1 - (1 - progress) ** 3);
  }

  function paintSkinRotation(avatar, angle) {
    avatar.style.setProperty('--skin-look-rotate', `${angle.toFixed(2)}deg`);
    syncTabletopShadow(avatar);
  }

  function motionReduced() {
    return window.GTNMotion?.isReduced?.() ?? window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
  }

  function turnSkinTowards(avatar, angle) {
    const previous = headTurns.get(avatar);
    const now = performance.now();
    const from = previous ? easedTurnAngle(previous, now) : (parseFloat(avatar.style.getPropertyValue('--skin-look-rotate')) || 0);
    const delta = shortestTurn(from, angle);
    if (!avatar.classList.contains('skin-smooth-look') || !avatar.isConnected || motionReduced() || Math.abs(delta) < .01) {
      if (previous) {
        cancelAnimationFrame(previous.frame);
        headTurns.delete(avatar);
      }
      paintSkinRotation(avatar, angle);
      return;
    }
    if (previous) {
      if (Math.abs(shortestTurn(previous.to, angle)) >= .01) {
        Object.assign(previous, { from, to: from + delta, start: now });
      }
      return;
    }
    const turn = { from, to: from + delta, start: now, frame: 0 };
    headTurns.set(avatar, turn);
    const step = (time) => {
      if (!avatar.isConnected) {
        headTurns.delete(avatar);
        return;
      }
      const done = time >= turn.start + HEAD_TURN_MS || motionReduced();
      paintSkinRotation(avatar, done ? turn.to : easedTurnAngle(turn, time));
      if (done) headTurns.delete(avatar);
      else turn.frame = requestAnimationFrame(step);
    };
    turn.frame = requestAnimationFrame(step);
  }

  function setAvatarLook(avatar, rawLook) {
    if (!avatar) return;
    const look = normalizeSkinLook(rawLook);
    if (avatar.dataset.mirrorLookX === '1') look.x = -look.x;
    if (avatar.classList.contains('skin-hide-eyes')) {
      const preset = Array.from(avatar.classList).find(name => name.startsWith('skin-preset-'));
      turnSkinTowards(avatar, lookRotation(look, preset?.slice('skin-preset-'.length)));
      return;
    }
    for (const [key, value] of Object.entries(skinEyeLookVars(look, avatar.classList.contains('skin-has-eye-art')))) {
      avatar.style.setProperty(key, value);
    }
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
    const skinLayers = phelren ? '' : renderLayers(skin.skin_id, { mainColor, borderColor: border });
    const skinLayerClass = phelren ? '' : layerClass(skin.skin_id);
    const rotationStyle = phelren ? '' : faceStyle(skin.skin_id);
    const geometryStyle = faceGeometryStyle(faceGeometry(eyeShape, mouthShape, phelren));
    const eyeArt = phelren ? '' : (window.GTNEyeStyles?.render(eyeShape) || '');
    const eyeArtClass = eyeArt ? ' skin-has-eye-art' : '';
    const mouthArt = phelren ? '' : (window.GTNMouthStyles?.render(mouthShape) || '');
    const defeatStyle = defeatRotation === null ? '' : `--skin-defeat-rotate:${defeatRotation}deg;`;
    const style = `--skin-main:${mainColor};--skin-border:${border};${defeatStyle}${rotationStyle}${geometryStyle}${skinLookCssVars(look, mirrorX, skin.skin_id, !!eyeArt)}`;
    const ownerAttr = playerId != null
      ? ` data-player-id="${escapeHtml(playerId)}"`
      : lookOwner ? ` data-look-owner="${escapeHtml(lookOwner)}"` : '';
    const mirrorAttr = mirrorX ? ' data-mirror-look-x="1"' : '';
    const frame = phelren
      ? `<img class="phelren-avatar-frame" src="/static/assets/player-avatars/phelren-frame${corrupted ? '-corrupted' : ''}.svg" alt="" aria-hidden="true">`
      : '';
    const stateClass = corrupted ? ' is-corrupted' : '';
    return `
      <div class="skin-avatar skin-eye-shape-${escapeHtml(eyeShape)} skin-mouth-shape-${escapeHtml(mouthShape)}${avatarKindClass}${invertedClass}${escapeHtml(classes)}${stateClass}${skinLayerClass}${eyeArtClass}"${ownerAttr}${mirrorAttr} style="${escapeHtml(style)}">
        ${frame}${skinLayers}
        <div class="skin-face">
          ${eyeArt}
          <div class="skin-eye skin-eye-left"><span class="skin-pupil"></span></div>
          <div class="skin-eye skin-eye-right"><span class="skin-pupil"></span></div>
          ${mouthArt}
          <svg class="skin-mouth" viewBox="0 0 ${MOUTH_VIEWBOX.width} ${MOUTH_VIEWBOX.height}" aria-hidden="true" focusable="false">
            <path class="skin-mouth-line" d="${skinMouthPathAt(mouthT)}"></path>
          </svg>
        </div>
      </div>
    `;
  }

  const tabletopAvatars = new WeakMap();
  const tabletopOutlines = new Map();

  function tabletopOutline(texture) {
    const key = texture.src;
    if (tabletopOutlines.has(key)) return tabletopOutlines.get(key);
    const edge = 48;
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = edge;
    const context = canvas.getContext('2d');
    if (!context) return [];
    const scale = edge / Math.max(texture.naturalWidth, texture.naturalHeight);
    const width = texture.naturalWidth * scale;
    const height = texture.naturalHeight * scale;
    context.drawImage(texture, (edge - width) / 2, (edge - height) / 2, width, height);
    let pixels;
    try {
      pixels = context.getImageData(0, 0, edge, edge).data;
    } catch {
      return [];
    }
    const points = [];
    for (let y = 0; y < edge; y += 1) {
      let left = 0;
      let right = edge - 1;
      while (left <= right && pixels[(y * edge + left) * 4 + 3] < 20) left += 1;
      if (left > right) continue;
      while (pixels[(y * edge + right) * 4 + 3] < 20) right -= 1;
      // Only the ends of each opaque row can be the lowest point after rotation.
      const fy = (y + .5) / edge - .5;
      points.push([(left + .5) / edge - .5, fy], [(right + .5) / edge - .5, fy]);
    }
    tabletopOutlines.set(key, points);
    return points;
  }

  function syncTabletopShadow(avatar) {
    const state = tabletopAvatars.get(avatar);
    if (!state?.texture || !avatar.isConnected) return;
    const { shadow, texture } = state;
    const turn = avatar.classList.contains('skin-hide-eyes')
      ? parseFloat(avatar.style.getPropertyValue('--skin-look-rotate')) || 0 : 0;
    const tilt = parseFloat(texture.style.getPropertyValue('--skin-texture-rotate')) || 0;
    const angle = turn + tilt;
    if (state.angle === angle) return;
    state.angle = angle;
    const radians = angle * Math.PI / 180;
    const cos = Math.cos(radians);
    const sin = Math.sin(radians);
    let contactX = 0;
    let contactY = state.points.length ? -Infinity : .5;
    for (const [x, y] of state.points) {
      const rotatedY = x * sin + y * cos;
      if (rotatedY > contactY) {
        contactX = x * cos - y * sin;
        contactY = rotatedY;
      }
    }
    shadow.style.setProperty('--skin-shadow-angle', `${angle}deg`);
    shadow.style.setProperty('--skin-shadow-contact-x', contactX.toFixed(4));
    shadow.style.setProperty('--skin-shadow-contact', contactY.toFixed(4));
    avatar.dispatchEvent(new Event('gtn-tabletop-contact', { bubbles: true }));
  }

  function mountTabletopShadow(avatar) {
    if (!avatar || tabletopAvatars.has(avatar)) return;
    const shadow = document.getElementById('garden-avatar-shadow');
    if (!shadow) return;
    const texture = avatar.classList.contains('skin-has-body-art') ? avatar.querySelector('.skin-texture-layer') : null;
    const state = { texture, shadow, points: [], angle: null };
    tabletopAvatars.set(avatar, state);
    shadow.hidden = false;
    shadow.classList.toggle('skin-tabletop-art-shadow', Boolean(texture));
    if (!texture) {
      shadow.style.removeProperty('--skin-shadow-contact-x');
      shadow.style.removeProperty('--skin-shadow-contact');
      shadow.style.removeProperty('--skin-tabletop-image');
      avatar.dispatchEvent(new Event('gtn-tabletop-contact', { bubbles: true }));
      return;
    }

    const mask = `url(${JSON.stringify(texture.src)})`;
    shadow.style.setProperty('--skin-tabletop-image', mask);
    syncTabletopShadow(avatar);
    const ready = () => {
      if (!texture.naturalWidth || !texture.naturalHeight) return;
      state.points = tabletopOutline(texture);
      state.angle = null;
      syncTabletopShadow(avatar);
    };
    if (texture.complete) ready();
    else texture.addEventListener('load', ready, { once: true });
  }

  window.GTNPlayerSkins = Object.freeze({
    definitions: Object.freeze(definitions),
    normalize,
    get,
    textureUrl,
    renderLayers,
    layerClass,
    faceStyle,
    lookRotation,
    DEFAULT_SKIN_CONFIG,
    DEFAULT_SKIN_LOOK,
    SKIN_LOOK_OFFSET_X_PERCENT,
    SKIN_LOOK_OFFSET_Y_PERCENT,
    SKIN_MOUTH_NORMAL_POINTS,
    SKIN_RIM_PERCENT,
    MOUTH_VIEWBOX,
    faceGeometry,
    normalizeSkinConfig,
    deriveSkinBorderColor,
    skinLuminance,
    tintCanvasMask,
    normalizeSkinLook,
    skinMouthPathAt,
    renderSkinAvatarMarkup,
    setAvatarLook,
    mountTabletopShadow,
    syncTabletopShadow,
  });
})();
