/* Loaded only by the sealed fixture. No layout reads in the candidate dispatcher. */
(() => {
  'use strict';
  const count = 12;
  const texts = [
    'Deal 3. 造成3点伤害。',
    'Deal 7, then draw 2 cards. 造成7点伤害，然后抽两张牌。',
    'If you have at least 2 magic, spend 1 magic. 造成伤害，抽两张牌，选择一个目标，然后获得护甲。',
    '造成伤害，然后获得护甲。\nDamage 11 / Draw 3 / Heal 2.\n目标拥有中毒时，再次触发此效果。',
    ('先选择目标，再计算伤害。如果本回合已经使用过一张荆棘牌，则抽牌并获得护甲。 ' +
      'Thorn damage and resource changes. ').repeat(3),
    'Draw\nDraw\nDraw\nDraw\nDraw\nDraw\nDraw\nDraw\nDraw\nDraw\nDraw\nDraw',
  ];
  const ids = new Set(Array.from({length: count}, (_, i) => String(i + 1)));
  const metrics = {original: 0, batched: 0, largest: 0, writeRounds: 0};
  let allowBatch = false;
  const selector = '#classic-hand-fan > .classic-hand-card > .classic-fan-card-inner.card';
  const forbidden = '.card-facedown, .card-effect-scale-preset, .card-skin-backed, .hand-card-animating';

  function eligible(card) {
    return allowBatch && window.GTNCardCompatibility?.active === false && card?.isConnected &&
      ids.has(card.parentElement?.dataset.instanceId) && card.matches(selector) && !card.matches(forbidden) &&
      !card.closest('.hidden, .is-selected, .hand-card-animating, .classic-hand-card:hover, .battle-classic.has-selected-card');
  }

  function dispatch(cards, original, steps) {
    let group = [];
    function flush() {
      if (group.length === 1) {
        metrics.original++;
        original(group[0]);
      } else if (group.length > 1) {
        metrics.batched += group.length;
        metrics.largest = Math.max(metrics.largest, group.length);
        let active = group.map(card => steps(card));
        for (const iterator of active) {
          const reset = iterator.next();
          if (reset.done || reset.value !== 'reset') throw Error('Unexpected reset barrier');
        }
        while (active.length) {
          // Read all using the original fit decisions. Finished iterators need no write.
          active = active.filter(iterator => {
            const read = iterator.next();
            if (!read.done && read.value !== 'read') throw Error('Unexpected read barrier');
            return !read.done;
          });
          if (active.length) metrics.writeRounds++;
          for (const iterator of active) {
            const write = iterator.next();
            if (write.done || write.value !== 'write') throw Error('Unexpected write barrier');
          }
        }
      }
      group = [];
    }
    for (const card of cards) {
      if (eligible(card)) group.push(card);
      else {
        flush(); // Never move a batch across an out-of-scope card in the real queue.
        metrics.original++;
        original(card);
      }
    }
    flush();
  }

  function draw(defId, batch) {
    allowBatch = batch;
    closeSettings();
    playerId = 0;
    const player = id => ({player_id: id, health: id === 0 ? 95 : 87, max_health: 100,
      elixir: 6, max_elixir: 10, magic: 2, max_magic: 10, hand_count: count,
      deck_count: 20, discard_count: 0, equipment: [], statuses: {}, hand: id === 0 ?
        Array.from({length: count}, (_, i) => ({instance_id: i + 1, def_id: defId, cost_e: 1, cost_m: 0,
          custom_vars: {display_effect_text_cn: texts[i % texts.length]}})) : []});
    gameState = {mode: '1v1', phase: 'action', current_player: 0, your_id: 0, round: 2,
      you: player(0), opponent: player(1), your_name: '基线甲', opponent_name: '基线乙', log: []};
    for (const card of gameState.you.hand) {
      for (const target of [1, 0, null]) playPredictionCache.set(playPredictionKey(0, card.instance_id, target), {ok: true});
    }
    renderGame(gameState);
  }

  function faceUp(style) {
    return Array.from(document.querySelectorAll(style === 'classic' ? selector : '#you-hand > .card'));
  }

  function predict() {
    for (const card of gameState.you.hand) {
      const n = card.instance_id;
      const prediction = n % 3 ? {ok: true, players: {
        1: {damage_parts: [n, 1], poison: 2}, 0: {heal: 3, elixir: 1},
      }} : {ok: true};
      for (const target of [1, 0, null]) playPredictionCache.set(playPredictionKey(0, n, target), prediction);
    }
    refreshVisiblePlayPredictions();
  }

  const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
  async function settle() {
    await document.fonts.ready;
    await frame();
    await frame();
    const transitions = document.getAnimations().filter(a => a.playState === 'running' &&
      a.effect?.target?.closest?.('#view-game') && Number.isFinite(a.effect.getComputedTiming().endTime) &&
      a.effect.getComputedTiming().endTime <= 750);
    await Promise.allSettled(transitions.map(a => a.finished));
    await frame();
    await frame();
  }

  const box = r => [r.x, r.y, r.width, r.height];
  function layout(node) {
    if (!node) return null;
    const s = getComputedStyle(node);
    return {rect: box(node.getBoundingClientRect()),
      clients: [node.clientWidth, node.clientHeight, node.scrollWidth, node.scrollHeight, node.scrollTop],
      style: [s.display, s.visibility, s.opacity, s.width, s.height, s.boxSizing, s.aspectRatio, s.containerType,
        s.overflowX, s.overflowY, s.color, s.transform],
      font: [s.fontFamily, s.fontSize, s.lineHeight], padding: [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft]};
  }

  function snapshot(style) {
    return {legacy: window.GTNCardCompatibility?.active, viewport: [innerWidth, innerHeight, devicePixelRatio],
      rootFont: document.documentElement.classList.contains('fonts-loaded-main'),
      cards: faceUp(style).map(card => {
        const effect = card.querySelector(':scope > .card-effect');
        const range = document.createRange();
        range.selectNodeContents(effect);
        return {html: card.outerHTML, scale: card.dataset.effectFitScale ?? null,
          prediction: card.classList.contains('card-effect-fit-prediction'), card: layout(card),
          shell: layout(card.parentElement), effect: layout(effect), sibling: layout(effect.nextElementSibling),
          lines: Array.from(range.getClientRects(), box)};
      })};
  }

  window.GtnTextFitProbe = {dispatch, metrics, draw, predict, settle, snapshot,
    async checkpoint(style) { await frame(); return snapshot(style); },
    preset(style) {
      // The real preset helper and fit request, with a test fixture card in the middle.
      addPresetCardEffectScaleClass(faceUp(style)[5], 'card-effect-gentle-small');
      scheduleVisibleCardEffectFits();
    },
    font(loaded) {
      document.documentElement.classList.toggle('fonts-loaded-main', loaded);
      scheduleVisibleCardEffectFits();
    },
  };
})();
