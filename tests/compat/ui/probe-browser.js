/* Test-only adapter evaluated on the anonymous loopback page, not shipped by GTN. */
(() => {
  'use strict';
  const el = (selector) => document.querySelector(selector);
  const normalize = (value) => (value || '').replace(/\s+/g, ' ').trim();
  const children = (selector) => Array.from(document.querySelectorAll(selector));
  function visible(node) {
    if (!node) return false;
    const box = node.getBoundingClientRect(); // Flush the current layout before visibility inspection.
    return box.width > 0 && box.height > 0 && getComputedStyle(node).visibility === 'visible';
  }
  function describe(node) {
    if (!node) return null;
    const displayed = visible(node);
    const box = node.getBoundingClientRect();
    return {
      id: node.id || null,
      tag: node.tagName.toLowerCase(),
      text: displayed ? normalize(node.innerText) : '',
      name: normalize(node.getAttribute('aria-label') || Array.from(node.labels || [], l => l.textContent).join(' ')),
      role: node.getAttribute('role'),
      ariaHidden: node.getAttribute('aria-hidden'),
      visible: displayed,
      inViewport: displayed && box.right > 0 && box.bottom > 0 && box.left < innerWidth && box.top < innerHeight,
      disabled: node.matches(':disabled, [aria-disabled="true"]'),
    };
  }
  const map = (selectors) => Object.fromEntries(selectors.map(s => [s, describe(el(s))]));
  const short = (nodes) => nodes.filter(visible).map(describe);
  const frames = (n = 2) => new Promise((resolve, reject) => {
    let id;
    const deadline = setTimeout(() => {
      cancelAnimationFrame(id);
      reject(new Error('Frame callbacks did not settle within 5s'));
    }, 5000);
    const next = () => {
      if (--n > 0) id = requestAnimationFrame(next);
      else { clearTimeout(deadline); resolve(); }
    };
    id = requestAnimationFrame(next);
  });
  const byStyle = {
    classic: {
      hand: '#classic-hand-fan .classic-hand-card',
      controls: ['#classic-mode', '#classic-round', '#classic-phase', '#classic-action-hint',
        '#classic-fighter-self .classic-fighter-name', '#classic-fighter-enemy .classic-fighter-name',
        '#classic-e-orbs', '#classic-m-orbs', '#classic-log-toggle', '#classic-end-turn'],
    },
    minimal: {
      hand: '#you-hand .card',
      controls: ['#status-text', '#you-label', '#opp-label', '#you-bars', '#opp-bars',
        '#battle-panel-tabs [data-battle-panel-tab="log"]', '#btn-end-turn'],
    },
  };
  const own = '基线甲';
  const other = '基线乙';
  const count = 10;
  function snapshot(card, turn, health) {
    const player = (id) => ({
      player_id: id, health: id === 0 ? health : 87, max_health: 100,
      elixir: 6, max_elixir: 10, magic: 2, max_magic: 10, hand_count: count,
      deck_count: 20, discard_count: 0, equipment: [], statuses: {},
      hand: id === 0 ? Array.from({length: count}, (_, i) => ({
        instance_id: i + 1, def_id: card, cost_e: 1, cost_m: 0,
      })) : [],
    });
    return {mode: '1v1', phase: 'action', current_player: turn, your_id: 0, round: 2,
      you: player(0), opponent: player(1), your_name: own, opponent_name: other, log: []};
  }
  function draw(state) {
    gameState = state;
    renderGame(state);
  }
  window.S0UIProbe = {
    async settle() {
      await document.fonts.ready;
      await frames();
    },
    home() {
      const root = document.documentElement;
      return {
        activeViews: short(children('.view')).map(n => n.id),
        viewport: {width: innerWidth, height: innerHeight, dpr: devicePixelRatio,
          screenWidth: screen.width, screenHeight: screen.height, visualScale: visualViewport.scale,
          coarse: matchMedia('(hover: none) and (pointer: coarse)').matches,
          touchPoints: navigator.maxTouchPoints},
        html: {style: root.dataset.uiStyle, theme: root.dataset.theme, lang: root.lang,
          motion: root.dataset.gtnMotion},
        font: {title: getComputedStyle(el('#view-login h1')).fontFamily,
          loaded: Array.from(document.fonts).filter(f => f.status === 'loaded').map(f => [f.family, f.weight]).sort()},
        primary: map(['#view-login h1', '#view-login h2', '#guest-divider-label', '#input-nickname',
          '#btn-connect', '#btn-story-mode', '#btn-solo-training', '#btn-minigame-2048', '#btn-open-settings']),
        guestControls: short(children('#view-login :is(input, button, a)')),
      };
    },
    focus() {
      return {id: document.activeElement?.id, focusVisible: document.activeElement?.matches(':focus-visible')};
    },
    settings() {
      return {controls: map(['#settings-panel', '#settings-ui-style-select']),
        value: el('#settings-ui-style-select')?.value};
    },
    enter(card) {
      // Close the test-opened settings without the mod-settings write path; no socket or Worker.
      closeSettings();
      playerId = 0;
      draw(snapshot(card, 0, 95));
    },
    turn(card, turn) {
      draw(snapshot(card, turn, 95));
    },
    battle(style) {
      const cfg = byStyle[style];
      return {
        activeViews: short(children('.view')).map(n => n.id),
        surfaces: map(['#battle-classic', '#view-game .game-container']),
        controls: map(cfg.controls),
        hand: children(cfg.hand).map(card => ({
          instanceId: card.dataset.instanceId, disabled: card.classList.contains('card-disabled'),
          renderedBox: visible(style === 'classic' ? card.querySelector('.card') : card),
          label: normalize(card.querySelector('.card-name')?.textContent),
        })),
      };
    },
    handDiagnostic(style) {
      const cards = children(byStyle[style].hand);
      function layout(node) {
        const cs = getComputedStyle(node);
        const r = node.getBoundingClientRect();
        return {id: node.id, className: node.className, width: r.width, height: r.height,
          display: cs.display, visibility: cs.visibility, opacity: cs.opacity, animations: node.getAnimations().length};
      }
      const first = cards[0];
      const nodes = first ? [first, first.querySelector('.card'), first.parentElement] : [];
      return {count: cards.length, first: nodes.filter(Boolean).map(layout)};
    },
    async measure(card, samples) {
      const observer = new MutationObserver(() => {});
      observer.observe(el('#view-game'), { childList: true, subtree: true });
      const result = [];
      try {
        for (let i = -2; i < samples; i++) {
          const state = snapshot(card, 0, 92 + (i + 2) % 4);
          await frames(1);
          observer.takeRecords();
          const start = performance.now();
          draw(state);
          const syncMs = performance.now() - start;
          const mutations = observer.takeRecords();
          await frames();
          if (i >= 0) result.push({
            syncMs, twoRafMs: performance.now() - start,
            added: mutations.reduce((n, m) => n + m.addedNodes.length, 0),
            removed: mutations.reduce((n, m) => n + m.removedNodes.length, 0),
          });
        }
      } finally {
        observer.disconnect();
      }
      return result;
    },
  };
})();
