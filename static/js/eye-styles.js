/* Shop catalog and shared overlays for the eye styles drawn from SVG. */
(() => {
  const ART_REVISION = 4;
  const ART_SIZE = 512;
  const definitions = Object.freeze([
    Object.freeze({
      id: 'angry', asset: '/static/assets/eye-styles/angry.svg',
      socketAsset: '/static/assets/eye-styles/angry-socket.svg',
      whiteAsset: '/static/assets/eye-styles/angry-white.svg',
      names: Object.freeze({ zh: '愤怒', en: 'Angry', fr: 'Colère', ja: '怒り' }),
    }),
    Object.freeze({ id: 'coin', asset: '/static/assets/eye-styles/coin.svg', names: Object.freeze({ zh: '金币', en: 'Coin', fr: 'Pièce', ja: 'コイン' }) }),
    Object.freeze({ id: 'dizzy', asset: '/static/assets/eye-styles/dizzy.svg', tint: true, names: Object.freeze({ zh: '眩晕', en: 'Dizzy', fr: 'Vertige', ja: 'めまい' }) }),
  ]);
  const byId = new Map(definitions.map(item => [item.id, item]));
  const lookOffset = Object.freeze({ x: 2.8, y: 3.6 });

  function normalize(value) {
    const id = String(value || '').trim().toLowerCase();
    return byId.has(id) ? id : 'oval';
  }

  function get(value) {
    return byId.get(normalize(value)) || null;
  }

  function versioned(asset) {
    return `${asset}?v=${ART_REVISION}`;
  }

  function url(value) {
    const asset = get(value)?.asset;
    return asset ? versioned(asset) : '';
  }

  function render(value) {
    const definition = get(value);
    if (!definition) return '';
    if (definition.socketAsset) {
      return `<span class="skin-eye-art skin-eye-art-socket" aria-hidden="true" style="--skin-eye-socket-image:url('${versioned(definition.socketAsset)}')"><span class="skin-eye-art-white" style="--skin-eye-image:url('${versioned(definition.whiteAsset)}')"></span></span>`;
    }
    if (definition.tint) {
      return `<span class="skin-eye-art skin-eye-art-free skin-eye-art-ink" aria-hidden="true" style="--skin-eye-image:url('${url(value)}')"></span>`;
    }
    return `<img class="skin-eye-art skin-eye-art-free" src="${url(value)}" alt="" aria-hidden="true" draggable="false">`;
  }

  function artCanvas() {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = ART_SIZE;
    return canvas;
  }

  function tintMask(context, image, color, x = 0, y = 0) {
    context.drawImage(image, x, y, ART_SIZE, ART_SIZE);
    context.globalCompositeOperation = 'source-in';
    context.fillStyle = color;
    context.fillRect(0, 0, ART_SIZE, ART_SIZE);
    context.globalCompositeOperation = 'source-over';
  }

  // The merge game uses a fixed gaze. Compose the tinted art once when the
  // equipped skin loads, so rendering a ball only needs one drawImage call.
  async function prepareCanvasArt(value, { loadImage, look, feature, pupil }) {
    const definition = get(value);
    if (!definition) return null;
    const result = artCanvas();
    const context = result.getContext('2d');
    if (!context) return null;
    const x = look.x * lookOffset.x * ART_SIZE / 100;
    const y = look.y * lookOffset.y * ART_SIZE / 100;

    if (definition.socketAsset) {
      const [socket, highlight] = await Promise.all([
        loadImage(versioned(definition.socketAsset)),
        loadImage(versioned(definition.whiteAsset)),
      ]);
      const overlay = artCanvas();
      const overlayContext = overlay.getContext('2d');
      if (!overlayContext) return null;
      tintMask(context, socket, feature);
      tintMask(overlayContext, highlight, pupil, x, y);
      overlayContext.globalCompositeOperation = 'destination-in';
      overlayContext.drawImage(socket, 0, 0, ART_SIZE, ART_SIZE);
      context.drawImage(overlay, 0, 0);
    } else {
      const image = await loadImage(url(value));
      if (definition.tint) tintMask(context, image, feature, x, y);
      else context.drawImage(image, x, y, ART_SIZE, ART_SIZE);
    }
    return result;
  }

  window.GTNEyeStyles = Object.freeze({ definitions, lookOffset, normalize, get, url, render, prepareCanvasArt });
})();
