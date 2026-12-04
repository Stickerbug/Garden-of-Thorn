/* 休闲花园 ·「合成大花花」页面层。

   规则核心在 `suika_core.js`（纯逻辑、可重放），这里只负责：
   贴图归一化 → canvas 渲染 → 输入（拖动/键盘）→ 本地存档 → 界面状态。
   物理用 vendor 的 matter.js（UMD，页面用 <script> 先加载，挂到 window.Matter）。 */

import {
  ARENA,
  DROP_COOLDOWN_MS,
  MAX_TIER,
  RULES_VERSION,
  SPAWN_GATE_SCORES,
  SuikaGame,
  TIERS,
  seedFromText,
  tierDef,
} from './suika_core.js';

const CONFIG = (() => {
  const node = document.getElementById('sk-config');
  if (!node) return {};
  try { return JSON.parse(node.textContent || '{}') || {}; } catch (_) { return {}; }
})();

const USER_KEY = String(CONFIG.userId || '0');
const SAVE_KEY = `gtn_suika.v1.save.u${USER_KEY}`;
const BEST_KEY = `gtn_suika.v1.best.u${USER_KEY}`;
const LEGEND_KEY = 'gtn_suika.v1.prefs';

const {
  DEFAULT_SKIN_CONFIG, DEFAULT_SKIN_LOOK: PLAYER_LOOK, SKIN_RIM_PERCENT,
  SKIN_LOOK_OFFSET_X_PERCENT, SKIN_LOOK_OFFSET_Y_PERCENT, SKIN_MOUTH_NORMAL_POINTS,
  MOUTH_VIEWBOX, faceGeometry, normalizeSkinConfig, deriveSkinBorderColor, skinLuminance,
  renderSkinAvatarMarkup,
} = window.GTNPlayerSkins;

/* 每档的**兜底底色**：只在"贴图没加载出来"或"第 10 档玩家球"时用到。
   有贴图的档位不再画底色圆和描边——贴图本身就是这颗球的外框。 */
const TIER_COLORS = [
  { bg: '#d9e9f5', edge: '#a7c8dc' },   // Bubble
  { bg: '#f7f0dc', edge: '#d6c6a1' },   // Ant Egg
  { bg: '#e8453f', edge: '#b8332f' },   // Ladybug
  { bg: '#b08a5c', edge: '#7e5c34' },   // Ant Hole
  { bg: '#971c25', edge: '#6e1219' },   // Dark Ladybug
  { bg: '#35b455', edge: '#1e7f3c' },   // Cactus
  { bg: '#ede12a', edge: '#b4ab1d' },   // Uranium Barrel
  { bg: '#2f6e52', edge: '#1e4b38' },   // Gambler
  { bg: '#e6e85b', edge: '#c0c23c' },   // Shiny Ladybug
  { bg: '#b4b6b8', edge: '#8a8c8e' },   // Mecha Flower
  { bg: '#ffe763', edge: '#cfbb50' },   // Player（用皮肤色覆盖）
];

const SCAN = 256;
/* 贴图墨迹占球直径的比例：1 = 图片外框正好等于物理半径画出来的圆，
   这样"看上去挨住"就是"真的碰到"（没有底色圆兜着，缩小会让手感对不上）。 */
const BOX_FILL = 1;
/* 柔和投影直接烘焙进缓存贴图：运行时逐球设 shadowBlur 是每帧一次的软件模糊，
   低端机上正是卡顿主因（反馈：性能较差的设备会比较卡）。2026-09-24 反馈
   「碰撞箱比看起来的要小」：光晕会在球沿外再溢出约一个 blur 的暗圈，把球的
   视觉轮廓撑大——从 0.22×半径 收到 0.11×半径，保住柔影又不放大视觉外沿。 */
const SHADOW_BAKE_MARGIN = Math.ceil(SCAN * 0.16);

const canvas = document.getElementById('sk-canvas');
const ctx = canvas ? canvas.getContext('2d') : null;
const scoreEl = document.getElementById('sk-score');
const bestEl = document.getElementById('sk-best');
/* ---------- 多语言（2026-09-25）：跟随 gtn_lang（zh/en/fr/ja） ---------- */
const currentLang = (() => {
  try {
    const v = localStorage.getItem('gtn_lang');
    return ['zh', 'en', 'fr', 'ja'].includes(v) ? v : 'zh';
  } catch (_) { return 'zh'; }
})();
function lt(texts, fallback = '') {
  if (!texts || typeof texts !== 'object') return String(fallback || '');
  return texts[currentLang] || texts.en || texts.zh || fallback || '';
}

(() => {
  if (currentLang === 'zh') return;
  const note = document.querySelector('.sk-guest-note');
  if (note) note.innerHTML = {
    en: 'Guest mode · <a class="sk-login-link" href="/?login=1" target="_blank" rel="noopener">Sign up / Log in</a> to rank',
    fr: 'Mode visiteur · <a class="sk-login-link" href="/?login=1" target="_blank" rel="noopener">Inscription / Connexion</a> pour être classé',
    ja: 'ゲストモード · <a class="sk-login-link" href="/?login=1" target="_blank" rel="noopener">ログイン / 登録</a>でランキングに載れます',
  }[currentLang] || note.innerHTML;
})();

const statusEl = document.getElementById('sk-status');
const verifiedEl = document.getElementById('sk-verified');
const rankBodyEl = document.getElementById('sk-rank-body');
const rankNoteEl = document.getElementById('sk-rank-note');
const nextChipEl = document.getElementById('sk-next-chip');
const nextNameEl = document.getElementById('sk-next-name');
const nextHintEl = document.getElementById('sk-next-hint');
const legendEl = document.getElementById('sk-legend-grid');
const overlayEl = document.getElementById('sk-overlay');
const overlayTitleEl = document.getElementById('sk-overlay-title');
const overlayTextEl = document.getElementById('sk-overlay-text');
const overlayScoreEl = document.getElementById('sk-overlay-score');
const overlayPrimaryEl = document.getElementById('sk-overlay-primary');
const overlaySecondaryEl = document.getElementById('sk-overlay-secondary');
const newButtonEl = document.getElementById('sk-new');
const animToggle = document.getElementById('sk-anim');
const aimToggle = document.getElementById('sk-aim');

const Matter = window.Matter || null;
const art = new Array(TIERS.length).fill(null);
const pops = [];
let playerSkin = DEFAULT_SKIN_CONFIG;
let playerIsPhelren = false;
let playerFace = faceGeometry(playerSkin.eye_shape, playerSkin.mouth_shape);
let phelrenFrame = null;
let playerSkinTexture = null;
let playerSkinDecoration = null;
let playerEyeArt = null;
let playerMouthArt = null;
let playerEyeSocketArt = null;
let playerEyeWhiteArt = null;
let playerEyeClipPath = null;
let playerEyeViewBox = 283.5;
let game = null;
let aimX = ARENA.width / 2;
let dragging = false;
let animationsEnabled = true;
const reducedMotionQuery = window.matchMedia
  ? window.matchMedia('(prefers-reduced-motion: reduce)')
  : null;
function systemMotionReduced() {
  return Boolean(
    (reducedMotionQuery && reducedMotionQuery.matches)
    || window.GTNMotion?.isReduced?.(),
  );
}
let aimGuideEnabled = true;
let bestScore = 0;
let lastFrameAt = 0;
let lastDropAt = 0;
let overlayMode = '';
let pendingAction = null;

/* 云同步状态：每颗球落定/每次分数增加都上传（失败进重试，离线不阻塞游玩）。 */
let guestMode = !CONFIG.userId;
let playPeriodExpired = false;
const syncState = {
  gameUid: '',
  acked: 0,          // 服务端已确认的投放数
  verified: 0,       // 已验证入榜的最高分
  gameOverSynced: false, // 结束标记是否已上报（荆露结算每局只发一次）
  gameOverFullLogAttempted: false, // 终局被拒后是否已经补传过完整投放日志
  timer: null,
  syncAt: 0,
  inflight: false,
};

/* 进行中的云端重开。syncNow 要先等它落地：否则第一次同步会从 /state 领到
   「分数更高的旧局」，新一局立刻被判「分数回退」，到下次投放前都进不了榜。 */
let cloudRestartPromise = null;

/* ---------- 小工具 ---------- */

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function readStored(key) {
  try { return window.localStorage.getItem(key); } catch (_) { return null; }
}

function writeStored(key, value) {
  try { window.localStorage.setItem(key, value); return true; } catch (_) { return false; }
}

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(`图片加载失败：${src}`));
    img.src = src;
  });
}

function setStatus(text, { offline = false } = {}) {
  if (!statusEl) return;
  statusEl.textContent = text;
  statusEl.classList.toggle('is-offline', !!offline);
}

/* ---------- 贴图：加载 + 墨迹归一化 ---------- */

async function prepareArt(index) {
  const def = tierDef(index);
  if (!def.art) return null;
  const img = await loadImage(def.art);
  const buffer = document.createElement('canvas');
  buffer.width = SCAN;
  buffer.height = SCAN;
  const bufferCtx = buffer.getContext('2d');
  bufferCtx.drawImage(img, 0, 0, SCAN, SCAN);
  const data = bufferCtx.getImageData(0, 0, SCAN, SCAN).data;
  let minX = SCAN;
  let minY = SCAN;
  let maxX = -1;
  let maxY = -1;
  let sumR = 0;
  let sumG = 0;
  let sumB = 0;
  let count = 0;
  for (let y = 0; y < SCAN; y += 1) {
    for (let x = 0; x < SCAN; x += 1) {
      const offset = (y * SCAN + x) * 4;
      if (data[offset + 3] < 24) continue;
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
      sumR += data[offset];
      sumG += data[offset + 1];
      sumB += data[offset + 2];
      count += 1;
    }
  }
  if (!count) return { img, box: { cx: 0.5, cy: 0.5, w: 1, h: 1 }, avg: '#cccccc' };
  const ink = { cx: (minX + maxX + 1) / 2 / SCAN, cy: (minY + maxY + 1) / 2 / SCAN, w: (maxX - minX + 1) / SCAN, h: (maxY - minY + 1) / SCAN };
  /* 带投影的缓存贴图：墨迹居中放进"SCAN + 2×margin"的画布，阴影一次性画好。
     box 相对整张烘焙图重算，drawSprite 缩放时墨迹仍精确落在物理半径上。 */
  const size = SCAN + SHADOW_BAKE_MARGIN * 2;
  const baked = document.createElement('canvas');
  baked.width = size;
  baked.height = size;
  const bakedCtx = baked.getContext('2d');
  bakedCtx.shadowColor = 'rgba(24, 34, 28, 0.32)';
  bakedCtx.shadowBlur = Math.max(3, SCAN * 0.055);
  bakedCtx.drawImage(img, SHADOW_BAKE_MARGIN, SHADOW_BAKE_MARGIN, SCAN, SCAN);
  return {
    img: baked,
    box: {
      cx: (SHADOW_BAKE_MARGIN + ink.cx * SCAN) / size,
      cy: (SHADOW_BAKE_MARGIN + ink.cy * SCAN) / size,
      w: (ink.w * SCAN) / size,
      h: (ink.h * SCAN) / size,
    },
    avg: rgbToHex({ r: sumR / count, g: sumG / count, b: sumB / count }),
  };
}

async function loadAllArt() {
  await Promise.all(TIERS.map(async (def, index) => {
    try {
      art[index] = await prepareArt(index);
    } catch (error) {
      console.warn('[suika] 贴图加载失败', def.id, error);
      art[index] = null;
    }
  }));
}

function drawSprite(target, sprite, x, y, radius, rotation = 0, alpha = 1) {
  if (!sprite) return;
  const { img, box } = sprite;
  const size = radius * 2 * BOX_FILL;
  const full = size / Math.max(box.w, box.h);
  target.save();
  target.globalAlpha = alpha;
  target.translate(x, y);
  if (rotation) target.rotate(rotation);
  // 用整张图当源（3 参数形式）：不依赖 naturalWidth —— SVG 的固有尺寸可能是 0，
  // 那样 9 参数写法会算出一个画布外的源矩形，浏览器会**静默**什么都不画。
  // 柔和投影已在 prepareArt 里烘焙进缓存图（原先逐帧 shadowBlur 是低端设备卡顿主因）。
  target.drawImage(img, -box.cx * full, -box.cy * full, full, full);
  target.restore();
}

/* ---------- 玩家档：把皮肤画成球 ---------- */

function eyePath(target, shape, cx, cy, w, h) {
  target.beginPath();
  const left = cx - w / 2;
  const top = cy - h / 2;
  if (shape === 'diamond') {
    target.moveTo(cx, top);
    target.lineTo(cx + w / 2, cy);
    target.lineTo(cx, cy + h / 2);
    target.lineTo(left, cy);
    target.closePath();
    return;
  }
  if (shape === 'hexagon') {
    target.moveTo(left + w * 0.22, top);
    target.lineTo(left + w * 0.78, top);
    target.lineTo(left + w, cy);
    target.lineTo(left + w * 0.78, top + h);
    target.lineTo(left + w * 0.22, top + h);
    target.lineTo(left, cy);
    target.closePath();
    return;
  }
  if (shape === 'rectangle') {
    /* 游戏里矩形眼是 2px 圆角、瞳孔 1px 圆角：按球径折算，小圆角而不是直角 */
    const radius = Math.min(w, h) * 0.16;
    if (typeof target.roundRect === 'function') target.roundRect(left, top, w, h, radius);
    else target.rect(left, top, w, h);
    return;
  }
  target.ellipse(cx, cy, w / 2, h / 2, 0, 0, Math.PI * 2);
}

/* 脸（眼睛+瞳孔+嘴），以球心 (x,y)、半径 radius 画。canvas 与 SVG 预览共用同一几何表。 */
function drawSkinFace(target, x, y, radius, feature, pupilColor, showEyes = true, showMouth = true) {
  const shape = playerIsPhelren ? 'oval' : playerSkin.eye_shape;
  const { eye, pupil, mouth } = playerFace;
  const unit = radius * 2 / 100;
  const eyeW = unit * eye.width;
  const eyeH = unit * eye.height;
  const eyeY = y - radius + unit * eye.top + eyeH / 2;
  const leftX = x - radius + unit * eye.inset + eyeW / 2;
  const rightX = x + radius - unit * eye.inset - eyeW / 2;

  const pupilW = eyeW * pupil.width / 100;
  const pupilH = eyeH * pupil.height / 100;
  const offsetX = PLAYER_LOOK.x * pupilW * SKIN_LOOK_OFFSET_X_PERCENT / 100;
  const offsetY = PLAYER_LOOK.y * pupilH * SKIN_LOOK_OFFSET_Y_PERCENT / 100;

  const eyeLook = window.GTNEyeStyles?.lookOffset || { x: 3.192, y: 6.048 };
  const artSize = radius * 2;
  const artBaseX = x - radius;
  const artBaseY = y - radius + (eyeY - y);
  const artOffsetX = PLAYER_LOOK.x * artSize * eyeLook.x / 100;
  const artOffsetY = PLAYER_LOOK.y * artSize * eyeLook.y / 100;
  const hasSplitEyeArt = playerEyeSocketArt && playerEyeWhiteArt && playerEyeClipPath;
  if (showEyes && hasSplitEyeArt) {
    /* 眼眶固定；眼白按原版瞳孔位移，并用同一 SVG 路径裁切。 */
    target.drawImage(playerEyeSocketArt, artBaseX, artBaseY, artSize, artSize);
    target.save();
    target.translate(artBaseX, artBaseY);
    const artScale = artSize / playerEyeViewBox;
    target.scale(artScale, artScale);
    target.clip(playerEyeClipPath);
    target.drawImage(playerEyeWhiteArt, artOffsetX / artScale, artOffsetY / artScale, playerEyeViewBox, playerEyeViewBox);
    target.restore();
  } else if (showEyes && playerEyeArt) {
    /* 金币、眩晕为无眼眶眼睛，整体遵循眼白位移，不做眼眶裁切。 */
    target.drawImage(playerEyeArt, artBaseX + artOffsetX, artBaseY + artOffsetY, artSize, artSize);
  } else if (showEyes) {
    for (const eyeX of [leftX, rightX]) {
      target.save();
      eyePath(target, shape, eyeX, eyeY, eyeW, eyeH);
      target.fillStyle = feature;
      target.fill();
      target.clip();
      eyePath(target, shape, eyeX + offsetX, eyeY + offsetY, pupilW, pupilH);
      target.fillStyle = pupilColor;
      target.fill();
      target.restore();
    }
  }

  if (showMouth) {
    const { width, height } = MOUTH_VIEWBOX;
    const scale = unit * Math.min(mouth.width / width, mouth.height / height);
    const mouthTop = y - radius + unit * mouth.top + (unit * mouth.height - height * scale) / 2;
    if (playerMouthArt) {
      target.drawImage(playerMouthArt, x - width * scale / 2, mouthTop, width * scale, height * scale);
    } else {
      const [startX, startY, controlX1, controlY1, controlX2, controlY2, endX, endY] = SKIN_MOUTH_NORMAL_POINTS;
      target.save();
      target.translate(x, mouthTop + startY * scale);
      target.scale(scale * mouth.scaleX, scale * mouth.scaleY);
      target.translate(-width / 2, -startY);
      target.beginPath();
      target.moveTo(startX, startY);
      target.bezierCurveTo(controlX1, controlY1, controlX2, controlY2, endX, endY);
      target.lineWidth = mouth.stroke;
      target.strokeStyle = feature;
      target.lineCap = 'round';
      target.lineJoin = 'round';
      target.stroke();
      target.restore();
    }
  }
}

function drawPlayerBall(target, x, y, radius) {
  const color = playerSkin.primary_color;
  const definition = playerIsPhelren ? null : window.GTNPlayerSkins.get(playerSkin.skin_id);
  const hasBodyArt = !!definition?.bodyArt;
  const inverted = !playerIsPhelren && skinLuminance(color) < 0.22;
  const feature = playerIsPhelren ? '#231815' : (inverted ? '#fff' : '#111');
  const pupil = inverted ? '#111' : '#fff';
  const diameter = radius * 2;
  const borderWidth = diameter * SKIN_RIM_PERCENT / 100;

  target.save();
  const lookRotation = definition?.hideEyes ? window.GTNPlayerSkins.lookRotation(PLAYER_LOOK, playerSkin.skin_id) : 0;
  if (lookRotation) {
    target.translate(x, y);
    target.rotate(lookRotation * Math.PI / 180);
    target.translate(-x, -y);
  }
  if (playerIsPhelren && phelrenFrame) {
    target.drawImage(phelrenFrame, x - radius, y - radius, diameter, diameter);
  } else if (!hasBodyArt) {
    target.beginPath();
    target.arc(x, y, radius, 0, Math.PI * 2);
    target.fillStyle = playerIsPhelren ? '#898989' : color;
    target.fill();
    // The stroke stays inside the collision circle, like the CSS border.
    target.lineWidth = borderWidth;
    target.strokeStyle = playerIsPhelren ? '#727171' : deriveSkinBorderColor(color);
    target.beginPath();
    target.arc(x, y, radius - borderWidth / 2, 0, Math.PI * 2);
    target.stroke();
  }

  /* 皮肤贴图在五官下方；装饰在五官上方，和主站 DOM 渲染层级一致。 */
  if (playerSkinTexture) {
    target.save();
    if (!hasBodyArt) {
      target.beginPath();
      target.arc(x, y, radius - borderWidth / 2, 0, Math.PI * 2);
      target.clip();
    }
    const textureRotate = Number(definition?.textureRotate) || 0;
    if (textureRotate) {
      target.translate(x, y);
      target.rotate(textureRotate * Math.PI / 180);
      target.translate(-x, -y);
    }
    target.drawImage(playerSkinTexture, x - radius, y - radius, diameter, diameter);
    target.restore();
  }

  // The face occupies the inner circle on both painted and textured bodies.
  if (!definition?.hideEyes || !definition?.hideMouth) {
    target.save();
    target.translate(x, y);
    target.rotate((Number(definition?.faceRotate) || 0) * Math.PI / 180);
    target.translate(-x, -y);
    drawSkinFace(
      target, x, y, playerIsPhelren ? radius : radius - borderWidth, feature, pupil,
      !definition?.hideEyes, !definition?.hideMouth,
    );
    target.restore();
  }
  if (playerSkinDecoration) {
    const decorationSize = diameter * 1.24;
    target.drawImage(playerSkinDecoration, x - decorationSize / 2, y - decorationSize / 2, decorationSize, decorationSize);
  }
  target.restore();
}

function tierColors(index) {
  if (index === MAX_TIER) {
    const color = playerSkin.primary_color;
    return { bg: color, edge: deriveSkinBorderColor(color) };
  }
  return TIER_COLORS[index] || TIER_COLORS[0];
}

/* ---------- 渲染 ---------- */

function resizeCanvas() {
  if (!canvas) return;
  const dpr = Math.max(1, Math.min(3, window.devicePixelRatio || 1));
  canvas.width = Math.round(ARENA.width * dpr);
  canvas.height = Math.round(ARENA.height * dpr);
  if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

/* 主题色读一次就缓存：每帧都 getComputedStyle 太浪费，明暗切换时再刷新。 */
let themeColors = null;

function refreshThemeColors() {
  const styles = getComputedStyle(document.documentElement);
  const read = (name, fallback) => (styles.getPropertyValue(name) || '').trim() || fallback;
  themeColors = {
    arena: read('--sk-arena', '#E4E9E2'),
    board: read('--sk-board', '#CCD5CF'),
    edge: read('--sk-board-edge', '#B3BFB7'),
    danger: read('--sk-danger', '#C0392B'),
    accent: read('--sk-accent', '#4B3F8F'),
    text: read('--sk-text', '#2C3E50'),
  };
}

/** 当前瞄准位置（按下一颗的半径夹进可投放范围）。 */
function currentAimX() {
  if (!game) return ARENA.width / 2;
  const def = tierDef(game.nextTier);
  return clamp(aimX, ARENA.wall + def.radius, ARENA.width - ARENA.wall - def.radius);
}

function drawArena() {
  const { width, height, wall, loseLineY, dropLineY } = ARENA;
  if (!themeColors) refreshThemeColors();
  const { arena, board, edge, danger, accent, text } = themeColors;

  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = board;
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = arena;
  ctx.fillRect(wall, 0, width - wall * 2, height - wall);

  // 地板与侧墙
  ctx.fillStyle = edge;
  ctx.fillRect(0, height - wall, width, wall);
  ctx.fillRect(0, 0, wall, height);
  ctx.fillRect(width - wall, 0, wall, height);

  // 顶部：半透明大分数水印（画在失败线上方的空档里）。
  // 中文没有真斜体，合成斜体字形会发虚——用站内字体常规字重 + 更淡的透明度。
  if (game) {
    ctx.save();
    ctx.globalAlpha = 0.10;
    ctx.fillStyle = text;
    ctx.font = '400 54px Kreadon, "PingFang SC", "Microsoft YaHei", system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(String(game.score), width / 2, loseLineY / 2 - 2);
    ctx.restore();
  }

  // 失败线 + 线上文字
  const inDanger = !!(game && game.danger);
  ctx.save();
  ctx.setLineDash([14, 12]);
  ctx.lineWidth = 4;
  ctx.strokeStyle = inDanger ? danger : 'rgba(196, 92, 74, 0.55)';
  ctx.beginPath();
  ctx.moveTo(wall, loseLineY);
  ctx.lineTo(width - wall, loseLineY);
  ctx.stroke();
  ctx.restore();
  ctx.save();
  ctx.globalAlpha = inDanger ? 0.95 : 0.7;
  ctx.fillStyle = danger;
  ctx.font = 'bold 15px "PingFang SC", "Microsoft YaHei", system-ui, sans-serif';
  ctx.textAlign = 'left';
  ctx.textBaseline = 'bottom';
  ctx.fillText('失败线', wall + 10, loseLineY - 6);
  ctx.restore();

  // 落点预测：虚线 + 落点圆圈 + 顶部那颗待投放的球
  if (aimGuideEnabled && game && !game.gameOver) {
    const def = tierDef(game.nextTier);
    const x = currentAimX();
    const land = game.predictLanding(x, game.nextTier);
    // 刚投放过的一小段时间里淡入，避免和老球的位置对不上
    const sinceDrop = performance.now() - lastDropAt;
    const alpha = lastDropAt ? Math.max(0, Math.min(1, (sinceDrop - 180) / 220)) : 1;
    if (alpha > 0.02) {
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.setLineDash([9, 9]);
      ctx.lineWidth = 3;
      ctx.strokeStyle = accent;
      ctx.beginPath();
      ctx.moveTo(x, dropLineY + def.radius);
      ctx.lineTo(land.x, land.y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.arc(land.x, land.y, def.radius, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
    const sprite = art[game.nextTier];
    if (game.nextTier === MAX_TIER) {
      ctx.save();
      ctx.globalAlpha = 0.9;
      drawPlayerBall(ctx, x, dropLineY + def.radius, def.radius);
      ctx.restore();
    } else if (sprite) {
      drawSprite(ctx, sprite, x, dropLineY + def.radius, def.radius, 0, 0.9);
    } else {
      ctx.save();
      ctx.globalAlpha = 0.9;
      ctx.beginPath();
      ctx.arc(x, dropLineY + def.radius, def.radius, 0, Math.PI * 2);
      ctx.fillStyle = tierColors(game.nextTier).bg;
      ctx.fill();
      ctx.restore();
    }
  }
}

function drawBalls() {
  if (!game) return;
  for (const record of game.balls) {
    const tier = record.tier;
    const def = tierDef(tier);
    const isPlayer = tier === MAX_TIER;
    const x = record.body.position.x;
    const y = record.body.position.y;
    // 有贴图的档位：只画贴图，贴图自己就是球的外框（不再叠一层底色圆）。
    if (isPlayer) {
      drawPlayerBall(ctx, x, y, def.radius);
    } else if (art[tier]) {
      drawSprite(ctx, art[tier], x, y, def.radius, record.body.angle || 0, 1);
    } else {
      const colors = tierColors(tier);
      ctx.save();
      ctx.beginPath();
      ctx.arc(x, y, def.radius, 0, Math.PI * 2);
      ctx.fillStyle = colors.bg;
      ctx.fill();
      ctx.lineWidth = Math.max(2, def.radius * 0.14);
      ctx.strokeStyle = colors.edge;
      ctx.stroke();
      ctx.fillStyle = 'rgba(0,0,0,0.45)';
      ctx.font = `700 ${Math.round(def.radius * 0.5)}px system-ui, sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(def.en, x, y);
      ctx.restore();
    }
  }
}

function drawPops(now) {
  if (!animationsEnabled) return;
  for (let i = pops.length - 1; i >= 0; i -= 1) {
    const pop = pops[i];
    const age = now - pop.at;
    if (age > 320) { pops.splice(i, 1); continue; }
    const t = age / 320;
    const radius = pop.radius * (0.9 + t * 0.5);
    ctx.save();
    ctx.globalAlpha = (1 - t) * 0.75;
    ctx.lineWidth = Math.max(2, pop.radius * 0.16 * (1 - t));
    ctx.strokeStyle = '#ffffff';
    ctx.beginPath();
    ctx.arc(pop.x, pop.y, radius, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }
}

function render(now = performance.now()) {
  if (!ctx) return;
  drawArena();
  drawBalls();
  drawPops(now);
}

/* ---------- 界面状态 ---------- */

let lastShownScore = null;
let lastShownBest = null;

function updateScore() {
  const score = game ? game.score : 0;
  /* 每帧调用但只在变化时写 DOM / 标脏（画布大分数水印也要跟着重画） */
  if (score !== lastShownScore) {
    lastShownScore = score;
    if (scoreEl) scoreEl.textContent = String(score);
    markRenderDirty();
  }
  if (score > bestScore) {
    bestScore = score;
    writeStored(BEST_KEY, String(bestScore));
  }
  if (bestEl && bestScore !== lastShownBest) {
    lastShownBest = bestScore;
    bestEl.textContent = String(bestScore);
  }
}

function updateNextChip(refreshPlayer = false) {
  if (!game) return;
  // 投放线上已经画着 queue[0]（这一枚）；"下一枚"芯片显示其后那颗（反馈：
  // 此前读 nextTier，显示的和手里那颗是同一颗）。
  const tier = game.upcomingTier;
  const def = tierDef(tier);
  if (nextChipEl) {
    if (def.art) {
      // 有贴图就直接显示贴图本身（不套底色圆/描边）
      nextChipEl.style.backgroundImage = `url("${def.art}")`;
      nextChipEl.style.backgroundColor = 'transparent';
      nextChipEl.style.borderColor = 'transparent';
      nextChipEl.classList.remove('sk-player-preview');
      nextChipEl.innerHTML = '';
    } else if (tier === MAX_TIER) {
      // 玩家档：换成与游戏一致的带脸小预览（之前只剩一个底色圆）
      nextChipEl.style.backgroundImage = 'none';
      nextChipEl.style.backgroundColor = 'transparent';
      nextChipEl.style.borderColor = 'transparent';
      if (refreshPlayer || !nextChipEl.classList.contains('sk-player-preview')) {
        nextChipEl.classList.add('sk-player-preview');
        nextChipEl.innerHTML = renderSkinAvatarMarkup(playerSkin, { phelren: playerIsPhelren });
      }
    } else {
      nextChipEl.classList.remove('sk-player-preview');
      nextChipEl.innerHTML = '';
      const colors = tierColors(tier);
      nextChipEl.style.backgroundImage = 'none';
      nextChipEl.style.backgroundColor = colors.bg;
      nextChipEl.style.borderColor = colors.edge;
    }
  }
  if (nextNameEl) nextNameEl.textContent = def.en;
  if (nextHintEl) {
    // 显示"下一档什么时候解锁"，不是当前分数（当前分只是已经越过的门槛）。
    const maxTier = game.maxSpawnTier;
    const gateIndex = SPAWN_GATE_SCORES.findIndex((score) => score > game.score);
    nextHintEl.textContent = gateIndex >= 0
      ? `当前最大可出 ${tierDef(maxTier).en} · ${SPAWN_GATE_SCORES[gateIndex]} 分后解锁更大档位`
      : `当前最大可出 ${tierDef(maxTier).en} · 已全部解锁`;
  }
}

function buildLegend() {
  if (!legendEl) return;
  legendEl.textContent = '';
  TIERS.forEach((def, index) => {
    const item = document.createElement('div');
    item.className = 'sk-chain-item';
    item.dataset.tier = String(index);
    const ball = document.createElement('span');
    ball.className = 'sk-chain-ball';
    if (def.art) {
      ball.style.backgroundColor = 'transparent';
      ball.style.borderColor = 'transparent';
      ball.style.backgroundImage = `url("${def.art}")`;
    } else if (index === MAX_TIER) {
      ball.classList.add('sk-player-preview');
      ball.innerHTML = renderSkinAvatarMarkup(playerSkin, { phelren: playerIsPhelren });
    } else {
      ball.style.backgroundColor = tierColors(index).bg;
      ball.style.borderRadius = '50%';
    }
    const name = document.createElement('span');
    name.className = 'sk-chain-name';
    name.textContent = def.en;
    const score = document.createElement('span');
    score.className = 'sk-chain-score';
    score.textContent = `${def.score} 分`;
    item.append(ball, name, score);
    legendEl.append(item);
  });
  markNextInLegend();
}

/** 合成路线里高亮"下一枚"那一档。 */
function markNextInLegend() {
  if (!legendEl || !game) return;
  // 与"下一枚"芯片同口径：投放线上那颗（queue[0]）已经在场，高亮其后那颗。
  const next = String(game.upcomingTier);
  legendEl.querySelectorAll('.sk-chain-item').forEach((item) => {
    item.classList.toggle('is-next', item.dataset.tier === next);
  });
}

function showOverlay(mode) {
  if (!overlayEl) return;
  overlayMode = mode;
  overlayEl.hidden = false;
  if (mode === 'gameover') {
    if (overlayTitleEl) overlayTitleEl.textContent = lt({ zh: '游戏结束', en: 'Game Over', fr: 'Partie terminée', ja: 'ゲームオーバー' });
    if (overlayTextEl) overlayTextEl.textContent = lt({ zh: '有花花在判负线上停满 1 秒了。', en: 'A flower sat on the lose line for a full second.', fr: 'Une fleur est restée sur la ligne de défaite pendant une seconde.', ja: '花が敗北ライン上に1秒間止まりました。' });
    if (overlayScoreEl) overlayScoreEl.textContent = String(game ? game.score : 0);
    if (overlayPrimaryEl) overlayPrimaryEl.textContent = lt({ zh: '再来一局', en: 'Play Again', fr: 'Rejouer', ja: 'もう一度プレイ' });
    if (overlaySecondaryEl) overlaySecondaryEl.hidden = true;
  } else if (mode === 'confirm') {
    if (overlayTitleEl) overlayTitleEl.textContent = lt({ zh: '重新开始？', en: 'Restart?', fr: 'Recommencer ?', ja: 'リスタートしますか？' });
    if (overlayTextEl) overlayTextEl.textContent = lt({ zh: '当前这一局的进度会被丢弃。', en: 'Progress of this run will be discarded.', fr: 'La progression de cette partie sera perdue.', ja: 'この局の進捗は破棄されます。' });
    if (overlayScoreEl) overlayScoreEl.textContent = String(game ? game.score : 0);
    if (overlayPrimaryEl) overlayPrimaryEl.textContent = lt({ zh: '重新开始', en: 'Restart', fr: 'Recommencer', ja: 'リスタート' });
    if (overlaySecondaryEl) {
      overlaySecondaryEl.hidden = false;
      overlaySecondaryEl.textContent = lt({ zh: '取消', en: 'Cancel', fr: 'Annuler', ja: 'キャンセル' });
    }
  }
}

function hideOverlay() {
  if (overlayEl) overlayEl.hidden = true;
  overlayMode = '';
}

/* ---------- 存档 ---------- */

function saveLocal({ gameOver = false } = {}) {
  if (!game) return;
  const payload = {
    v: RULES_VERSION,
    seed: game.seed,
    score: game.score,
    gameOver: gameOver || playPeriodExpired || game.gameOver,
    timeMs: Math.round(game.timeMs),
    drops: game.dropLog.map((entry) => ({ t: entry.t, x: entry.x })),
    gameUid: syncState.gameUid,
    acked: syncState.acked,
    savedAt: Date.now(),
  };
  const ok = writeStored(SAVE_KEY, JSON.stringify(payload));
  if (ok) setStatus(overlayMode === 'gameover' ? lt({ zh: '本局结束', en: 'Game over', fr: 'Partie terminée', ja: 'ゲーム終了' }) : lt({ zh: '已保存到本机', en: 'Saved locally', fr: 'Sauvegardé localement', ja: 'ローカルに保存しました' }));
  else setStatus(lt({ zh: '无法写入本机存储：进度不会保留', en: 'Cannot write local storage: progress will not persist', fr: 'Impossible d’écrire le stockage local : progression non conservée', ja: 'ローカル保存に失敗：進捗は保持されません' }), { offline: true });
}

function loadLocal() {
  const raw = readStored(SAVE_KEY);
  if (!raw) return null;
  try {
    const data = JSON.parse(raw);
    // 结构必须有 seed + drops。规则版本旧的存档不作废（规则 v4 起球半径变了）：
    // 调用方对旧版本只继承分数、盘面重开；比当前版本新的存档（降级/换设备）不认。
    if (!data || !Array.isArray(data.drops) || !data.seed) return null;
    if (!(Number(data.v) > 0) || Number(data.v) > RULES_VERSION) return null;
    return data;
  } catch (_) {
    return null;
  }
}

function newSeed() {
  const text = `${USER_KEY}:${Date.now()}:${Math.random().toString(36).slice(2, 10)}`;
  return seedFromText(text) >>> 0;
}

function startGame({ seed = newSeed(), drops = [], uptoMs = 0, restored = false, carriedScore = 0 } = {}) {
  if (playPeriodExpired) return;
  game = new SuikaGame(Matter, { seed });
  if (drops.length) {
    game.seekTo(0);
    for (const entry of drops) {
      game.seekTo(Number(entry.t) || 0);
      game.drop(Number(entry.x) || 0);
    }
    // 存档记的是"最后一次投放之后又过了多久"：重放到同一时刻，球就停在刷新前的位置。
    game.seekTo(Number(uptoMs) || 0);
    game.takeEvents();
  }
  if (carriedScore > 0) {
    // 规则迁移（如 v4 半径 95%）：旧档只保留分数。只抬分数，盘面/投放序列全新；
    // 生成门槛按分数解锁（SPAWN_GATE_SCORES），继承分数后口径一致。
    game.score = Math.floor(carriedScore);
  }
  pops.length = 0;
  aimX = ARENA.width / 2;
  lastAimRenderX = null;
  markRenderDirty();
  hideOverlay();
  updateScore();
  updateNextChip();
  if (restored) {
    setStatus(lt({ zh: `已恢复上一局（${drops.length} 次投放）`, en: `Restored last run (${drops.length} drops)`, fr: `Dernière partie restaurée (${drops.length} lâchers)`, ja: `前の局を復元（${drops.length} 回投下）` }));
  } else if (carriedScore > 0) {
    // 不调 restartCloudGame：沿用旧云端局（uid 不变、acked 清零），同步时
    // from_index=0 重放新投放，服务端按旧分数做增量校验——分数无缝延续。
    setStatus(lt({ zh: '规则已更新：已保留上一局的分数，盘面重新开始', en: 'Rules updated: previous score kept, board restarted', fr: 'Règles mises à jour : score conservé, plateau relancé', ja: 'ルール更新：前回のスコアを保持し、盤面を再開しました' }));
    saveLocal();
    scheduleSync(400);
  } else {
    syncState.gameUid = '';
    syncState.acked = 0;
    syncState.gameOverSynced = false;
    syncState.gameOverFullLogAttempted = false;
    setStatus(lt({ zh: '新的一局，已保存到本机', en: 'New run, saved locally', fr: 'Nouvelle partie, sauvegardée localement', ja: '新しい局、ローカルに保存しました' }));
    saveLocal();
    // 云端也跟着开新局（页面里的「新游戏 / 再来一局」都走这里）：否则新局的同步
    // 会拿 0 分去对老局的云端分数，被判「分数回退」，这一局直到刷新页面都进不了榜。
    void restartCloudGame().then(() => { scheduleSync(400); });
  }
}

function requestNewGame() {
  if (playPeriodExpired) return;
  const played = game && (game.totalDrops > 0) && !game.gameOver;
  if (played) {
    pendingAction = () => { startGame(); };
    showOverlay('confirm');
    return;
  }
  startGame();
}

/* ---------- 输入 ---------- */

function canvasXFromEvent(event) {
  const rect = canvas.getBoundingClientRect();
  const ratio = ARENA.width / rect.width;
  return clamp((event.clientX - rect.left) * ratio, 0, ARENA.width);
}

function updateAim(clientX) {
  if (!game) return;
  const def = tierDef(game.nextTier);
  aimX = clamp(clientX, ARENA.wall + def.radius, ARENA.width - ARENA.wall - def.radius);
}

function dropAtAim() {
  if (!game || game.gameOver || playPeriodExpired) return;
  const result = game.drop(aimX);
  if (!result.ok) {
    if (result.reason === 'cooldown') setStatus(lt({ zh: `投放间隔 ${(DROP_COOLDOWN_MS / 1000).toFixed(1)} 秒`, en: `Drop cooldown ${(DROP_COOLDOWN_MS / 1000).toFixed(1)}s`, fr: `Rechargement ${(DROP_COOLDOWN_MS / 1000).toFixed(1)} s`, ja: `投下クールダウン ${(DROP_COOLDOWN_MS / 1000).toFixed(1)} 秒` }));
    return;
  }
  game.takeEvents();
  updateScore();
  updateNextChip();
  markNextInLegend();
  lastDropAt = performance.now();
  saveLocal();
  scheduleSync();
}

/* ---------------- 云同步 + 榜单 ---------------- */

function setVerifiedText() {
  if (!verifiedEl) return;
  verifiedEl.textContent = lt({ zh: `上榜最佳 ${syncState.verified}`, en: `Best ranked ${syncState.verified}`, fr: `Record classé ${syncState.verified}`, ja: `ランキング最高 ${syncState.verified}` });
}

function scheduleSync(delay = 1200) {
  if (guestMode || playPeriodExpired) return;
  const dueAt = performance.now() + delay;
  if (syncState.timer !== null) {
    if (syncState.syncAt <= dueAt) return;
    window.clearTimeout(syncState.timer);
  }
  syncState.syncAt = dueAt;
  syncState.timer = window.setTimeout(() => { void syncNow(); }, delay);
}

/** 本地是全新一局（没有本地存档）时，云端也开一局新的：否则会和上一局的云端存档对不上，
   服务端会把上报判成"分数回退"，表现就是"未通过验证"。 */
async function restartCloudGame() {
  if (cloudRestartPromise) return cloudRestartPromise;
  const restarting = game;
  if (!restarting || guestMode || playPeriodExpired) return;
  const run = (async () => {
    try {
      const request = {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ seed: restarting.seed }),
      };
      let response = await fetch('/api/minigame/suika/restart', request);
      if (response.status === 409 && game === restarting && !playPeriodExpired) {
        response = await fetch('/api/minigame/suika/restart', request);
      }
      if (response.status === 401 && game === restarting) {
        guestMode = true;
        setStatus(lt({ zh: '游客模式：本地游玩，登录后成绩上榜', en: 'Guest mode: playing locally. Sign in to rank.', fr: 'Mode visiteur : jeu local. Connectez-vous pour le classement.', ja: 'ゲストモード：ローカルでプレイ。ログインするとランキングに載ります' }));
      }
      if (!response.ok) return;
      const data = await response.json();
      const remote = data && data.game;
      if (game === restarting && !playPeriodExpired && remote?.game_uid) {
        syncState.gameUid = String(remote.game_uid);
        syncState.acked = 0;
        syncState.gameOverSynced = false;
        syncState.gameOverFullLogAttempted = false;
        saveLocal();
      }
    } catch (_) { /* 离线：保留本机盘面，稍后用同一个种子重试。 */ }
  })();
  cloudRestartPromise = run;
  try {
    await run;
  } finally {
    if (cloudRestartPromise === run) cloudRestartPromise = null;
  }
}

function adoptCloudGame(remote) {
  const compatible = Number(remote.rules_version) === RULES_VERSION;
  const drops = compatible && Array.isArray(remote.drops) ? remote.drops : [];
  syncState.gameUid = String(remote.game_uid);
  syncState.acked = drops.length;
  syncState.verified = Math.max(syncState.verified, Number(remote.score) || 0);
  syncState.gameOverSynced = false;
  syncState.gameOverFullLogAttempted = false;
  startGame({
    seed: Number(remote.seed),
    drops,
    uptoMs: drops[drops.length - 1]?.t || 0,
    restored: true,
    carriedScore: compatible ? 0 : Number(remote.score) || 0,
  });
  setVerifiedText();
  saveLocal();
}

/** 把"新增投放 + 新总分"立刻上传；服务端落库后再启发式校验能否入榜。
 *  fullLog: 终局补传 —— 服务端判定本批不合格时，从 0 重传整段 dropLog，
 *  让结算按真实分数走，而不是停在最后一次通过校验的分数上。 */
async function syncNow(options = {}) {
  const fullLog = !!(options && options.fullLog);
  if (syncState.timer !== null) { window.clearTimeout(syncState.timer); syncState.timer = null; }
  if (!game || syncState.inflight || guestMode || playPeriodExpired) return;
  if (fullLog && syncState.gameOverFullLogAttempted) return;
  const syncing = game;
  if (!syncState.gameUid) {
    // Establish a cloud game with this board's seed before sending any drops.
    await restartCloudGame();
    if (game !== syncing || guestMode || playPeriodExpired || syncState.inflight) return;
    if (!syncState.gameUid) {
      scheduleSync(8000);
      return;
    }
  }
  const fromIndex = fullLog ? 0 : syncState.acked;
  const drops = game.dropLog.slice(fromIndex).map((entry) => ({ t: entry.t, x: entry.x }));
  // 结束标记还没上报过的话，即使没有新投放/新分数也要同步一次（结算荆露）。
  const gameOverPending = !!(game && game.gameOver) && !syncState.gameOverSynced;
  if (!drops.length && !gameOverPending) return;
  if (fullLog) syncState.gameOverFullLogAttempted = true;
  syncState.inflight = true;
  const sentScore = game.score;
  const sentDropCount = game.dropLog.length;
  const sentGameOver = game.gameOver;
  let received = false;
  try {
    const response = await fetch('/api/minigame/suika/sync', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        game_uid: syncState.gameUid,
        from_index: fromIndex,
        drops,
        claimed_score: sentScore,
        claimed_max_tier: Math.max(0, Math.min(MAX_TIER, Number(game.maxTierSeen) || 0)),
        source: navigator.onLine === false ? 'offline' : 'online',
        game_over: sentGameOver,
        full_log: fullLog,
      }),
    });
    if (!response.ok) throw new Error(`http ${response.status}`);
    const data = await response.json();
    if (syncing !== game || playPeriodExpired) return;
    if (data && data.status === 'retry') {
      // 终局批被拒：服务端没动存档也没结算，等完整 dropLog 补传（只补一次）。
      window.setTimeout(() => {
        if (game === syncing) void syncNow({ fullLog: true });
      }, 80);
      return;
    }
    received = true;
    const remote = data && data.game;
    if (remote) {
      if (remote.game_uid && remote.game_uid !== syncState.gameUid) {
        adoptCloudGame(remote);
        return;
      }
      syncState.acked = Math.max(0, Number(remote.drop_index) || 0);
      if (Number(remote.score) > syncState.verified) syncState.verified = Number(remote.score);
      // 只有真正验证通过（或服务端确认已按旧分结算）才算结束标记上齐；
      // 单纯 HTTP ok 不算 —— 否则被拒的那一局再也不会补传。
      if (data.status === 'ok' && (data.verified === true || data.settled === true)) {
        syncState.gameOverSynced = syncState.gameOverSynced || sentGameOver;
      }
      setVerifiedText();
      saveLocal();
    }
    const dewAwarded = Number((data && data.dew_awarded) || 0);
    if (dewAwarded > 0) {
      setStatus(lt({ zh: `本局结算：+${dewAwarded} 荆露已到账`, en: `Run reward: +${dewAwarded} Thorn Dew`, fr: `Récompense : +${dewAwarded} rosée d'épine`, ja: `報酬：+${dewAwarded} 荆露` }));
    } else if (data && data.verified === false) {
      setStatus(lt({ zh: '本批成绩未通过校验，未计入排行榜（进度已保留）', en: 'Batch failed verification — not ranked (progress kept)', fr: 'Lot non validé — non classé (progression conservée)', ja: '検証に失敗したためランキングに反映されません（進捗は保持）' }), { offline: true });
    } else if (data && data.verified) {
      setStatus(lt({ zh: '成绩已上榜', en: 'Score ranked', fr: 'Score classé', ja: 'スコアをランキングに反映しました' }));
      scheduleLeaderboardRefresh();
    }
  } catch (_) {
    // 补传本身失败（断网/超时）：放开一次性标记，下一轮还能再试。
    if (fullLog) syncState.gameOverFullLogAttempted = false;
    setStatus(lt({ zh: '网络不可用：进度已存在本机，稍后自动重试', en: 'Network unavailable: progress saved locally, retrying soon', fr: 'Réseau indisponible : progression sauvegardée, nouvel essai bientôt', ja: 'ネットワーク不可：進捗はローカル保存済み、後で再試行します' }), { offline: true });
    scheduleSync(8000);
  } finally {
    syncState.inflight = false;
    if (received && syncing === game &&
        (game.dropLog.length !== sentDropCount || game.gameOver !== sentGameOver)) {
      scheduleSync(300);
    }
  }
}

let rankWindowMode = '14d';

/* 榜单刷新节流：有新成绩时最多 15 秒刷一次，避免连续合成时每次加分都打一发
   /leaderboard。切窗口/进页面/切页签仍然立即刷新（与 2048 页同一套）。 */
let leaderboardRefreshTimer = null;

function scheduleLeaderboardRefresh(delay = 15000) {
  if (leaderboardRefreshTimer) return;
  leaderboardRefreshTimer = window.setTimeout(() => {
    leaderboardRefreshTimer = null;
    void refreshLeaderboard();
  }, delay);
}

async function refreshLeaderboard() {
  if (!rankBodyEl) return;
  try {
    const response = await fetch(`/api/minigame/suika/leaderboard?window=${encodeURIComponent(rankWindowMode)}&limit=50`,
      { credentials: 'same-origin' });
    if (response.status === 401) {
      guestMode = true;
      rankBodyEl.textContent = '游客不上榜——登录后即可参与排行。';
      return;
    }
    if (!response.ok) throw new Error(`http ${response.status}`);
    const data = await response.json();
    const rows = (data && data.table && data.table.entries) || [];
    const me = data && data.me;
    if (!rows.length) {
      rankBodyEl.textContent = lt({ zh: '还没有已验证的成绩。', en: 'No verified scores yet.', fr: 'Aucun score vérifié pour le moment.', ja: '認証済みのスコアはまだありません。' });
    } else {
      rankBodyEl.textContent = '';
      const meId = me ? String(me.user_id) : '';
      rows.forEach((row) => {
        const item = document.createElement('div');
        item.className = 'sk-rank-row' + (meId && String(row.user_id) === meId ? ' is-me' : '');
        const no = document.createElement('span');
        no.className = 'sk-rank-no';
        no.textContent = `${row.rank}.`;
        const name = document.createElement('span');
        name.className = 'sk-rank-name';
        name.textContent = String(row.username || '?');
        const sub = document.createElement('span');
        sub.className = 'sk-rank-sub';
        sub.textContent = tierDef(Math.max(0, Math.min(MAX_TIER, Number(row.max_tile) || 0))).en;
        const score = document.createElement('span');
        score.className = 'sk-rank-score';
        score.textContent = String(row.score);
        item.append(no, name, sub, score);
        // 离线申报的成绩照常上榜（物理游戏没法逐位重放），但给个标记让来源可见
        if (String(row.source || '') === 'offline') {
          const tag = document.createElement('span');
          tag.className = 'sk-rank-offline';
          tag.textContent = '离线';
          tag.title = '这条成绩是断网时打的，恢复网络后补报';
          item.append(tag);
        }
        rankBodyEl.append(item);
      });
      if (me && !rows.some((row) => String(row.user_id) === meId)) {
        const item = document.createElement('div');
        item.className = 'sk-rank-row is-me';
        item.textContent = `我的名次 ${me.rank} · ${me.score} 分`;
        rankBodyEl.append(item);
      }
    }
    if (rankNoteEl) {
      const prizes = (data && data.champion_prizes) || {};
      const p1 = Number(prizes[1]) || 1000;
      const p2 = Number(prizes[2]) || 500;
      const p3 = Number(prizes[3]) || 200;
      const need = Number(data && data.champion_min_accounts) || 3;
      rankNoteEl.textContent = `每周一按最近 14 天成绩发奖：第一名 ${p1}、第二名 ${p2}、第三名 ${p3} 荆露。`;
      rankNoteEl.title = `每周一 00:00（UTC+8）结算；同分并列均分该名次奖金；至少 ${need} 个有效账号才发放。`;
    }
  } catch (_) {
    rankBodyEl.textContent = guestMode
      ? lt({ zh: '游客不上榜——登录后即可参与排行。', en: 'Guests do not rank — sign in to compete.', fr: 'Les visiteurs ne sont pas classés — connectez-vous pour figurer au classement.', ja: 'ゲストはランキングに載りません。ログインして参加しましょう。' })
      : lt({ zh: '读取榜单失败（可能是离线）。', en: 'Failed to load the leaderboard (possibly offline).', fr: 'Échec du chargement du classement (peut-être hors ligne).', ja: 'ランキングの取得に失敗しました（オフラインの可能性）。' });
  }
}

function bindInput() {
  if (!canvas) return;
  canvas.addEventListener('pointerdown', (event) => {
    if (event.button != null && event.button !== 0 && event.pointerType === 'mouse') return;
    dragging = true;
    updateAim(canvasXFromEvent(event));
    try { canvas.setPointerCapture(event.pointerId); } catch (_) { /* 忽略 */ }
    event.preventDefault();
  });
  canvas.addEventListener('pointermove', (event) => {
    if (!dragging && event.pointerType !== 'mouse') return;
    updateAim(canvasXFromEvent(event));
    if (dragging) event.preventDefault();
  });
  const finish = (event) => {
    if (!dragging) return;
    dragging = false;
    updateAim(canvasXFromEvent(event));
    dropAtAim();
    event.preventDefault();
  };
  canvas.addEventListener('pointerup', finish);
  canvas.addEventListener('pointercancel', (event) => {
    dragging = false;
    event.preventDefault();
  });
  canvas.addEventListener('contextmenu', (event) => event.preventDefault());

  window.addEventListener('keydown', (event) => {
    const target = event.target;
    // BUTTON 也要排除：点过「新游戏」后焦点留在按钮上，空格会同时投放 + 再点一次按钮
    if (target instanceof HTMLElement
        && (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON'].includes(target.tagName))) return;
    if (overlayMode) return;   // 「重新开始？」等弹窗开着时不接受棋盘键盘
    if (!game || game.gameOver) return;
    const step = event.shiftKey ? 48 : 16;
    const key = event.key;
    if (key === 'ArrowLeft' || key === 'a' || key === 'A') { aimX = clamp(aimX - step, ARENA.wall, ARENA.width - ARENA.wall); event.preventDefault(); return; }
    if (key === 'ArrowRight' || key === 'd' || key === 'D') { aimX = clamp(aimX + step, ARENA.wall, ARENA.width - ARENA.wall); event.preventDefault(); return; }
    if (key === ' ' || key === 'Spacebar' || key === 'ArrowDown' || key === 'Enter') {
      dropAtAim();
      event.preventDefault();
    }
  });
}

/* ---------- 事件与循环 ---------- */

function handleEvents(events) {
  for (const event of events) {
    if (event.type === 'merge') {
      if (animationsEnabled) {
        pops.push({ x: event.x, y: event.y, radius: tierDef(event.nextTier).radius, at: performance.now() });
      }
      updateScore();
      if (game.dropLog.length > syncState.acked) scheduleSync();
    } else if (event.type === 'game_over') {
      saveLocal({ gameOver: true });
      showOverlay('gameover');
      if (window.GtnLeisureTicket && CONFIG.userId) {
        void window.GtnLeisureTicket.recordResult('suika', game.score || 0, game.maxTierSeen || 0);
      }
      // 结束立刻同步：服务端按已验证分数结算荆露（每局一次）。
      scheduleSync(300);
    }
  }
}

/* ---------- 脏标记渲染：静止时整帧跳过重画（低端设备的占用大头） ----------
   需要重画：有球在动 / 合成波纹未完 / 投放后引导线淡入窗口 / 瞄准位置变了 /
   外部要求（resize、主题、字体加载完成）。canvas 不重画就保留上一帧。
   探针可读 window.__skRenderStats 观察绘制/跳过比例。 */
let renderDirty = true;
let lastAimRenderX = null;
const renderStats = { frames: 0, draws: 0 };

function markRenderDirty() {
  renderDirty = true;
}

function sceneNeedsRedraw(now) {
  if (renderDirty) return true;
  if (pops.length) return true;
  if (game && game.gameOver) return false;   // 终局棋盘静止（结算弹窗是 DOM）
  if (lastDropAt && now - lastDropAt < 700) return true;   // 引导线淡入/落定窗口
  const aimXNow = currentAimX();
  if (lastAimRenderX === null || Math.abs(aimXNow - lastAimRenderX) > 0.5) {
    lastAimRenderX = aimXNow;
    return true;
  }
  if (game) {
    for (const record of game.balls) {
      const v = record.body.velocity;
      if (Math.abs(v.x) + Math.abs(v.y) > 0.08) return true;
    }
  }
  return false;
}

let frameHandle = null;

function scheduleFrame() {
  if (frameHandle === null) frameHandle = requestAnimationFrame(frame);
}

function frame(now) {
  frameHandle = null;
  if (!lastFrameAt) lastFrameAt = now;
  const dt = Math.min(120, Math.max(0, now - lastFrameAt));
  lastFrameAt = now;
  // Hidden tabs no longer spin a perpetual RAF. Reset the clock so returning
  // does not advance Matter by the entire time spent in the background.
  if (document.hidden || playPeriodExpired) return;
  if (game) {
    handleEvents(game.advance(dt));
    updateScore();
  }
  renderStats.frames += 1;
  if (sceneNeedsRedraw(now)) {
    renderDirty = false;
    renderStats.draws += 1;
    render(now);
  }
  scheduleFrame();
}

/* ---------- 玩家皮肤 ---------- */

async function loadPlayerSkin() {
  try {
    const response = await fetch('/api/auth/me', { credentials: 'same-origin' });
    if (!response.ok) return;
    const data = await response.json();
    const user = data && data.user ? data.user : null;
    if (!user) return;
    playerSkin = normalizeSkinConfig(user.skin);
    playerIsPhelren = user.avatar_kind === 'phelren';
    playerFace = faceGeometry(playerSkin.eye_shape, playerSkin.mouth_shape, playerIsPhelren);
    if (playerIsPhelren) {
      phelrenFrame = await loadImage('/static/assets/player-avatars/phelren-frame.svg').catch(() => null);
    } else {
      const definition = window.GTNPlayerSkins.get(playerSkin.skin_id);
      const textureUrl = window.GTNPlayerSkins.textureUrl(
        playerSkin.skin_id, playerSkin.primary_color, deriveSkinBorderColor(playerSkin.primary_color),
      );
      [playerSkinTexture, playerSkinDecoration] = await Promise.all([
        textureUrl ? loadImage(textureUrl).catch(() => null) : Promise.resolve(null),
        definition.decoration ? loadImage(definition.decoration).catch(() => null) : Promise.resolve(null),
      ]);
    }
    const eyeDefinition = playerIsPhelren ? null : window.GTNEyeStyles?.get(playerSkin.eye_shape);
    playerEyeArt = null;
    playerEyeSocketArt = null;
    playerEyeWhiteArt = null;
    playerEyeClipPath = null;
    if (eyeDefinition?.socketAsset && eyeDefinition?.whiteAsset && eyeDefinition.clipPaths?.length && typeof Path2D === 'function') {
      const [socketImage, whiteImage] = await Promise.all([
        loadImage(eyeDefinition.socketAsset).catch(() => null),
        loadImage(eyeDefinition.whiteAsset).catch(() => null),
      ]);
      if (socketImage && whiteImage) {
        playerEyeSocketArt = socketImage;
        playerEyeWhiteArt = whiteImage;
        playerEyeClipPath = new Path2D(eyeDefinition.clipPaths.join(' '));
        playerEyeViewBox = Number(eyeDefinition.viewBox) || 283.5;
      }
    }
    /* 分层资源不可用时保留整张眼睛贴图兜底。 */
    if (!playerEyeSocketArt && eyeDefinition?.asset) {
      playerEyeArt = await loadImage(eyeDefinition.asset).catch(() => null);
    }
    const mouthArtUrl = playerIsPhelren ? '' : window.GTNMouthStyles?.url(playerSkin.mouth_shape);
    playerMouthArt = mouthArtUrl ? await loadImage(mouthArtUrl).catch(() => null) : null;
  } catch (error) {
    console.warn('[suika] 读取皮肤失败，用初始皮肤', error);
  }
  TIER_COLORS[MAX_TIER] = tierColors(MAX_TIER);
  buildLegend();
  updateNextChip(true);
  markRenderDirty();   // 皮肤就绪后棋盘上的玩家球（若在场）要换新顔
}

/* ---------- 偏好 ---------- */

function loadPrefs() {
  try {
    const data = JSON.parse(readStored(LEGEND_KEY) || '{}');
    if (typeof data.animations === 'boolean') animationsEnabled = data.animations;
    if (typeof data.aim === 'boolean') aimGuideEnabled = data.aim;
  } catch (_) { /* 用默认值 */ }
  // Respect the operating-system preference even when an older local setting
  // had animations enabled.
  if (systemMotionReduced() || window.GTNMotion?.isLowPerformance?.()) animationsEnabled = false;
  if (animToggle) animToggle.checked = animationsEnabled;
  if (aimToggle) aimToggle.checked = aimGuideEnabled;
}

function savePrefs() {
  writeStored(LEGEND_KEY, JSON.stringify({ animations: animationsEnabled, aim: aimGuideEnabled }));
}

/* ---------- 启动 ---------- */

function bindUi() {
  if (newButtonEl) newButtonEl.addEventListener('click', () => requestNewGame());
  if (overlayPrimaryEl) {
    overlayPrimaryEl.addEventListener('click', () => {
      const action = overlayMode === 'confirm' ? pendingAction : null;
      pendingAction = null;
      hideOverlay();
      if (action) action();
      else startGame();
    });
  }
  if (overlaySecondaryEl) {
    overlaySecondaryEl.addEventListener('click', () => {
      pendingAction = null;
      if (overlayMode === 'confirm') hideOverlay();
    });
  }
  if (animToggle) {
    animToggle.addEventListener('change', () => {
      animationsEnabled = animToggle.checked && !systemMotionReduced();
      animToggle.checked = animationsEnabled;
      savePrefs();
      markRenderDirty();
    });
  }
  if (window.GTNMotion?.onChange) {
    window.GTNMotion.onChange((motion) => {
      if (motion.isReduced() || motion.isLowPerformance()) {
        animationsEnabled = false;
        if (animToggle) animToggle.checked = false;
      }
      markRenderDirty();
    });
  }
  if (aimToggle) {
    aimToggle.addEventListener('change', () => {
      aimGuideEnabled = aimToggle.checked;
      savePrefs();
      markRenderDirty();   // 静止时辅助线的出现/消失也要立即重画
    });
  }
  if (canvas) {
    canvas.addEventListener('pointermove', (event) => {
      if (event.pointerType === 'mouse' && !dragging) updateAim(canvasXFromEvent(event));
    });
  }
  window.addEventListener('beforeunload', () => saveLocal());
  window.addEventListener('online', () => { setStatus('网络已恢复'); scheduleSync(300); });
  window.addEventListener('offline', () => setStatus('离线：本机已保存', { offline: true }));
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    lastFrameAt = 0;
    scheduleFrame();
    void syncNow();
    void refreshLeaderboard();
  });
  document.querySelectorAll('[data-sk-window]').forEach((button) => {
    button.addEventListener('click', () => {
      rankWindowMode = button.dataset.skWindow === 'all' ? 'all' : (button.dataset.skWindow === 'timed' ? 'timed' : '14d');
      document.querySelectorAll('[data-sk-window]').forEach((other) => {
        const active = other === button;
        other.setAttribute('aria-pressed', active ? 'true' : 'false');
        other.classList.toggle('secondary', !active);
      });
      void refreshLeaderboard();
    });
  });
  window.addEventListener('resize', () => { resizeCanvas(); markRenderDirty(); });
  try {
    new MutationObserver(() => { refreshThemeColors(); markRenderDirty(); })
      .observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  } catch (_) { /* 浏览器不支持就算了，颜色退回默认值 */ }
}

async function boot() {
  if (!canvas || !ctx) return;
  if (!Matter) {
    setStatus('物理引擎没有加载出来，刷新试试', { offline: true });
    return;
  }
  // 休闲花园门票（设计 2026-09-26）：登录玩家进入前过门票门（免费时段直通）。
  let freshTicketPeriod = false;
  if (window.GtnLeisureTicket && CONFIG.userId) {
    const gate = await window.GtnLeisureTicket.enterGate();
    if (!gate) return;
    freshTicketPeriod = gate.session?.new_period === true;
    document.addEventListener('leisure:expired', () => {
      playPeriodExpired = true;
      saveLocal({ gameOver: true });
    }, { once: true });
    window.GtnLeisureTicket.startTimer();
  }
  loadPrefs();
  resizeCanvas();
  refreshThemeColors();
  bestScore = Number(readStored(BEST_KEY) || '0') || 0;
  if (bestEl) bestEl.textContent = String(bestScore);
  buildLegend();
  await loadAllArt();
  if (playPeriodExpired) return;
  const saved = freshTicketPeriod ? null : loadLocal();
  if (saved && !saved.gameOver && saved.drops.length && Number(saved.v) === RULES_VERSION) {
    syncState.gameUid = String(saved.gameUid || '');
    syncState.acked = Math.max(0, Number(saved.acked) || 0);
    startGame({ seed: saved.seed, drops: saved.drops, uptoMs: saved.timeMs, restored: true });
  } else if (saved && !saved.gameOver && Number(saved.score) > 0) {
    // 旧规则版本的存档：不作废，只保留分数。沿用旧云端局（uid 不变）、acked 清零，
    // 盘面重开——旧 drops 在新物理下重放会对不上，直接弃置。
    syncState.gameUid = String(saved.gameUid || '');
    syncState.acked = 0;
    startGame({ carriedScore: Math.floor(Number(saved.score) || 0) });
  } else {
    startGame();
  }
  updateNextChip();
  setVerifiedText();
  void refreshLeaderboard();
  scheduleSync(400);
  bindInput();
  bindUi();
  loadPlayerSkin();
  attachPresence();
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/minigame/suika/sw.js', { scope: '/minigame/suika' })
      .catch(() => { /* 缓存不可用不影响游玩 */ });
  }
  // Kreadon 是 font-display:swap：加载完成后画布文字（分数水印/失败线）要重画一次
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => { markRenderDirty(); }).catch(() => {});
  }
  // 浏览器探针用的只读钩子（不参与玩法）
  window.__skSnapshot = () => (game ? game.snapshot() : null);
  window.__skArt = () => art.map((item) => (item ? { avg: item.avg, w: item.box.w, h: item.box.h } : null));
  window.__skRenderStats = renderStats;
  window.__skBooted = true;
  scheduleFrame();
}

/** 在线状态 + 对局邀请：走休闲花园共用的 minigame-presence.js（服务端认注册表里的 gameKey）。 */
function attachPresence() {
  const presence = window.GtnMinigamePresence;
  if (!presence) return;
  presence.attach({
    gameKey: CONFIG.gameKey || 'suika',
    nickname: CONFIG.username || '',
    userId: CONFIG.userId,
    inviteBoxId: 'sk-invite',
    inviteTextId: 'sk-invite-text',
    acceptBtnId: 'sk-invite-accept',
    declineBtnId: 'sk-invite-decline',
    declineToggleId: 'sk-decline-invites',
    // 连接类信息不抢状态栏（那里在显示存档状态），只有被拒绝/出错才提示
    onStatus: (text, kind) => {
      if (kind === 'denied' || kind === 'error') setStatus(text, { offline: true });
    },
    // 接受邀请前先把这一局存好（云同步接入后这里会顺便等一次上传）
    beforeAccept: async () => { saveLocal(); },
    // 大厅聊天：和多人游戏 / 2048 是同一条，用共用渲染模块
    onSocket: (socket) => { attachChat(socket); },
  });
}

/** 大厅聊天（共用 minigame-chat.js；渲染规则与多人游戏大厅一致）。 */
function attachChat(socket) {
  const factory = window.GtnMinigameChat;
  if (!factory || !socket) return;
  const chat = factory.attach({
    socket,
    gameKey: CONFIG.gameKey || 'suika',
    userId: CONFIG.userId,
    username: CONFIG.username,
    chatRole: CONFIG.chatRole || 'player',
    toggleId: 'sk-chat-toggle',
    panelId: 'sk-chat',
    closeId: 'sk-chat-close',
    logId: 'sk-chat-log',
    formId: 'sk-chat-form',
    inputId: 'sk-chat-input',
    unreadId: 'sk-chat-unread',
    emptyHtml: '<p class="sk-hint">还没有人说话。</p>',
  });
  window.__skChat = chat;   // 浏览器探针用
  socket.on('lobby_chat_history', (payload) => {
    try {
      chat.render(payload && payload.items);
    } catch (error) {
      window.__skChatError = String((error && error.stack) || error);
    }
  });
  socket.on('chat', (payload) => {
    try {
      chat.append(payload);   // 面板收起时外壳自动计未读红点
    } catch (error) {
      window.__skChatError = String((error && error.stack) || error);
    }
  });
  socket.on('chat_recall', (payload) => {
    chat.recall(payload);     // 行移除 + 转义提示都在外壳里
  });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => { boot(); });
} else {
  boot();
}


// ---- 休闲对局服务端心跳（2026-10-12 安全增强）----
// 服务器对每局保持 10 分钟计时并要求 10 秒一跳；断联/超时由服务器强制结算。
(function startLeisureHeartbeat() {
  'use strict';
  function beat() {
    try {
      fetch('/api/minigame/heartbeat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
        keepalive: true,
      }).catch(function () {});
    } catch (err) { /* 心跳失败本身由服务器超时判定兜底 */ }
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { beat(); setInterval(beat, 10000); });
  } else {
    beat();
    setInterval(beat, 10000);
  }
  window.addEventListener('pagehide', function () { beat(); });
})();

// 退出按钮：先让服务器立刻结算本局，再回休闲花园主页。
(function bindSuikaExit() {
  'use strict';
  const exitLink = document.getElementById('sk-exit');
  if (!exitLink) return;
  exitLink.addEventListener('click', (event) => {
    event.preventDefault();
    const href = exitLink.getAttribute('href') || '/minigame';
    fetch('/api/minigame/exit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
      keepalive: true,
    }).catch(function () {}).then(function () { window.location.href = href; });
  });
})();
