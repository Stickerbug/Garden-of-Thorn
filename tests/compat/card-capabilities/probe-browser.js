/* After native hooks are restored: observe the actual renderGame hand, no styling overrides. */
(() => {
  'use strict';
  const metricNames = ['--gtn-legacy-card-height', '--gtn-card-header-height', '--card-cost-size',
    '--card-name-font-scale', '--gtn-card-title-side-space'];
  const rect = r => [r.x, r.y, r.width, r.height];
  const geometry = node => {
    if (!node) return null;
    const style = getComputedStyle(node);
    return {box: rect(node.getBoundingClientRect()), text: node.textContent.trim(),
      display: style.display, visibility: style.visibility, position: style.position, opacity: style.opacity,
      size: [style.width, style.height, style.aspectRatio], padding: [style.paddingTop, style.paddingLeft],
      font: [style.fontFamily, style.fontSize, style.lineHeight], transform: style.transform,
      aria: [node.getAttribute('aria-label'), node.getAttribute('aria-hidden')]};
  };

  async function settle() {
    await S0UIProbe.settle();
    const active = document.getAnimations().filter(a => {
      const end = a.effect?.getComputedTiming().endTime;
      return Number.isFinite(end) && end <= 400 && a.playbackRate > 0 && a.playState === 'running';
    });
    let deadline;
    try {
      await Promise.race([Promise.allSettled(active.map(a => a.finished)), new Promise((_, reject) => {
        deadline = setTimeout(() => reject(new Error('Card transitions did not settle')), 1200);
      })]);
    } finally {
      clearTimeout(deadline);
    }
    await S0UIProbe.settle();
  }

  function capture(layout) {
    const classic = layout === 'classic';
    const root = document.documentElement;
    const api = window.GTNCardCompatibility;
    const viewport = visualViewport;
    const cards = Array.from(document.querySelectorAll(classic
      ? '#classic-hand-fan > .classic-hand-card > .classic-fan-card-inner.card' : '#you-hand > .card'));
    return {
      layout: {ui: root.dataset.uiStyle, motion: root.dataset.gtnMotion, lang: root.lang,
        screen: [screen.width, screen.height, devicePixelRatio], touch: navigator.maxTouchPoints,
        coarse: matchMedia('(hover: none) and (pointer: coarse)').matches,
        visual: [viewport.offsetLeft, viewport.offsetTop, viewport.width, viewport.height, viewport.scale]},
      capabilities: {containerUnits: api?.containerUnits, flexCenter: api?.flexCenter, active: api?.active,
        refresh: typeof api?.refresh, schedule: typeof api?.scheduleCard,
        sizeClass: root.classList.contains('gtn-card-layout-legacy'),
        flexClass: root.classList.contains('gtn-card-flex-legacy'),
        nativeCqiAfterRestore: CSS.supports('width', '1cqi')},
      battle: S0UIProbe.battle(layout),
      cards: cards.map(card => {
        const position = card.getBoundingClientRect();
        const selector = s => geometry(card.querySelector(s));
        const shell = classic ? card.parentElement : card;
        return {id: shell.dataset.instanceId, html: shell.outerHTML, body: geometry(card),
          inViewport: position.right > viewport.offsetLeft && position.bottom > viewport.offsetTop &&
            position.left < viewport.offsetLeft + viewport.width && position.top < viewport.offsetTop + viewport.height,
          inline: Object.fromEntries(metricNames.map(key => [key, card.style.getPropertyValue(key)])),
          header: selector('.card-costs'), title: selector('.card-costs .card-name'),
          elixir: selector('.card-costs .cost-e'), magic: selector('.card-costs .cost-m'),
          english: selector('.card-english-name'), type: selector('.card-type-label'), effect: selector('.card-effect')};
      }),
    };
  }

  window.GTNCardCapabilitiesProbe = {settle, capture};
})();
