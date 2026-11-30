/* Test-only adapter for the sealed UI fixture. Never shipped by the game. */
(() => {
  'use strict';
  const select = (s) => document.querySelector(s);
  const art = '/static/assets/ui-icons/hit-point.svg'; // Existing tracked art; no /static/cards fixture needed.
  const roots = {
    primary: '#opp-hand', secondary: '#opp2-hand',
    classic1: '#classic-fighter-enemy .classic-card-tile-slot',
    classic2: '#classic-fighter-enemy-2 .classic-card-tile-slot',
  };
  const targets = Object.keys(roots);
  const shown = [ [32, '明牌乙'], [11, '明牌甲'] ]; // Deliberately not in instance order.
  const steps = {
    initial: {},
    'health-only': {health: 91},
    'count-change': {count: 7},
    'skin-lookup': {count: 7, skins: ['', '叶框']},
    'skin-repeat': {count: 7, skins: ['', '叶框'], health: 88},
    'skin-fallback': {count: 7, skins: ['', '叶框'], hideOthers: true},
    blind: {count: 7, blind: 3},
    partial: {partial: true},
    revealed: {revealed: true},
    'plain-again': {},
    'new-match': {match: 'fixture-match-b'},
    'seat-change-default': {match: 'fixture-match-b', reverse: true},
    'seat-change': {match: 'fixture-match-b', reverse: true, skins: ['标靶', '']},
    'owner-fallback': {match: 'fixture-match-b', reverse: true, omitOpponentId: true, skins: ['标靶', '']},
    'spectate-one': {spectate: true, revealed: true, blind: 3},
    'two-seats': {team: true, skins: ['', '', '叶框', '标靶']},
    'two-seat-health': {team: true, skins: ['', '', '叶框', '标靶'], health: 89},
    'spectate-two': {team: true, spectate: true, partial: true, blind: 3},
  };

  const auxiliary = { 'hovered-redraw': {health: 92} };

  function hoveredBack() {
    const back = select('#opp-hand > .card-facedown:hover');
    if (!back) return null;
    const css = getComputedStyle(back);
    return {transform: css.transform, shadow: css.boxShadow};
  }

  function card(defId, owner, id, name) {
    return {def_id: defId, instance_id: id, owner_id: owner, cost_e: 1, cost_m: 0, image_url: art,
      ...(name ? {custom_vars: {display_name_cn: name}, instance_flags: ['revealed']} : {})};
  }

  function state(defId, option) {
    const your = option.reverse ? 1 : 0;
    const enemy = option.team ? 2 : 1 - your;
    const player = (id, count) => ({
      player_id: id, health: id === your ? (option.health ?? 95) : 87, max_health: 100,
      elixir: 6, max_elixir: 10, magic: 2, max_magic: 10, hand_count: count,
      deck_count: 20, discard_count: 0, equipment: [], statuses: {}, hand: [],
    });
    const you = player(your, 3);
    you.hand = [1, 2, 3].map(id => card(defId, your, id));
    you.blind = option.blind || 0;
    const opponent = player(enemy, option.revealed ? shown.length : (option.count ?? 5));
    if (option.omitOpponentId) delete opponent.player_id;
    const cards = shown.map(([id, name]) => card(defId, enemy, id, name));
    if (option.partial) opponent.revealed_tag_cards = cards;
    if (option.revealed) opponent.revealed_hand = cards;
    const snap = {mode: option.team ? '2v2' : '1v1', phase: 'action', current_player: your,
      your_id: your, round: 2, you, opponent, your_name: '样本甲', opponent_name: '样本乙', log: [],
      match_key: option.match || 'fixture-match-a',
      player_card_skins: option.skins || [], spectating: !!option.spectate};
    if (option.team) Object.assign(snap, {
      teammate_id: 1, enemy_ids: [2, 3], teammate: {...player(1, 1), hand: [card(defId, 1, 41)]},
      opponent2: player(3, 3), opponent_names: ['样本乙', '样本丙'], teammate_name: '样本丁',
    });
    if (option.spectate && option.team) Object.assign(snap, {
      spectate_perspective: your, spectate_players: [you, snap.teammate, opponent, snap.opponent2],
    });
    return snap;
  }

  // No patched render functions. Observe only the synchronous draw's child-list records. The classic
  // rows also have a visible, separate renderer; off-tree construction is not counted by an observer.
  function observe(draw) {
    const observations = targets.map(key => {
      const node = select(roots[key]);
      if (!node) return {key};
      const observer = new MutationObserver(() => {});
      observer.observe(node, {childList: true, subtree: true});
      return {key, node, observer, before: Array.from(node.children)};
    });
    try {
      draw();
      return Object.fromEntries(observations.map(({key, node, observer, before}) => {
        if (!observer) return [key, null]; // Classic slots are created at the first mount.
        const records = observer.takeRecords();
        return [key, {
          records: records.length,
          added: records.reduce((sum, m) => sum + m.addedNodes.length, 0),
          removed: records.reduce((sum, m) => sum + m.removedNodes.length, 0),
          retainedDirect: before.filter(child => child.parentNode === node).length,
        }];
      }));
    } finally {
      for (const {observer} of observations) observer?.disconnect();
    }
  }

  async function settleCaptureAnimations() {
    // Let the real 180ms classic transform and the card frame transition unmount their
    // compositor layers. Artificially finishing them in the screenshot path can change
    // border rasterization even when all DOM boxes already match.
    document.documentElement.getBoundingClientRect();
    const active = document.getAnimations().filter(a => {
      const end = a.effect?.getComputedTiming().endTime;
      return Number.isFinite(end) && end <= 350 && a.playbackRate > 0 && a.playState === 'running';
    });
    let deadline;
    try {
      await Promise.race([Promise.allSettled(active.map(a => a.finished)), new Promise((_, reject) => {
        deadline = setTimeout(() => reject(new Error('Capture transitions did not settle')), 1000);
      })]);
    } finally {
      clearTimeout(deadline);
    }
  }

  function geometry(node) {
    const {x, y, width, height, right, bottom} = node.getBoundingClientRect();
    const cs = getComputedStyle(node);
    return {box: [x, y, width, height], display: cs.display, visibility: cs.visibility,
      visible: width > 0 && height > 0 && cs.visibility === 'visible',
      inViewport: width > 0 && height > 0 && cs.visibility === 'visible' &&
        x < innerWidth && y < innerHeight && right > 0 && bottom > 0,
      pointerEvents: cs.pointerEvents, cursor: cs.cursor};
  }

  function hand(selector) {
    const node = select(selector);
    if (!node) return null;
    const row = node.querySelector('.classic-card-tile-row') || node;
    return {dom: node.outerHTML, layout: geometry(node), cards: Array.from(row.children, item => ({
      text: item.textContent.trim(),
      label: item.querySelector('.choice-card-name, .card-name, .classic-card-tile-name')?.textContent.trim() || null,
      ariaLabel: item.getAttribute('aria-label'), id: item.dataset.instanceId || null,
      src: item.querySelector('img')?.getAttribute('src') || null,
      kind: item.matches('.card-facedown, .classic-card-tile-back') ? 'back'
        : item.matches('.unknown-hand-marker, .classic-card-tile-unknown') ? 'unknown'
        : item.matches('.opp-hand-card') ? 'card'
        : item.matches('.opp-hand-chip') ? 'chip' : 'tile',
      revealedFlag: !!item.querySelector('.card-flag.revealed'),
      layout: geometry(item),
      tileInner: item.querySelector('.classic-card-tile-inner')
        ? geometry(item.querySelector('.classic-card-tile-inner')) : null,
    }))};
  }

  window.OppHandProbe = {
    steps: Object.keys(steps),
    hoveredBack,
    draw(defId, name) {
      const option = steps[name] || auxiliary[name];
      if (!option) throw new Error('Unknown opponent-hand scene: ' + name);
      const snapshot = state(defId, option);
      // Same prefs and snapshot gold inputs on both sides; compensate for not entering a real room.
      if (option.hideOthers) localStorage.setItem('gtn_show_others_skins', '0');
      else localStorage.removeItem('gtn_show_others_skins');
      playerId = snapshot.your_id;
      isSpectating = snapshot.spectating;
      gameState = snapshot;
      const hadPreview = !!select('.floating-card-preview');
      const hoverBefore = name === 'hovered-redraw' ? hoveredBack() : null;
      const mutations = observe(() => renderGame(snapshot));
      return {mutations, hadPreview, hasPreview: !!select('.floating-card-preview'),
        ...(name === 'hovered-redraw' ? {hoverBefore} : {})};
    },
    sameDefaultDrawWithOpenPreview() {
      // Seed an actual card preview outside the opponent hand; only renderOppHand may clear it here.
      const anchor = document.querySelector('#you-hand .card');
      showFloatingCardPreview(gameState.you.hand[0], anchor);
      const before = !!select('.floating-card-preview');
      const mutations = observe(() => renderOppHand(gameState.opponent));
      return {before, after: !!select('.floating-card-preview'), mutations};
    },
    async settle() {
      await S0UIProbe.settle();
      await settleCaptureAnimations();
      // Decode just the visible fixture assets before the pixel capture. Hidden classic/minimal
      // siblings and offscreen lazy images are not forced and their load state is not compared.
      const selectors = [...Object.values(roots), '.floating-card-preview'];
      const images = new Set(selectors.flatMap(s => Array.from(select(s)?.querySelectorAll('img') || [])));
      const decoded = Promise.all(Array.from(images).filter(img => geometry(img).inViewport).map(img => img.decode()));
      let deadline;
      try {
        await Promise.race([decoded, new Promise((_, reject) => {
          deadline = setTimeout(() => reject(new Error('Opponent hand images did not decode within 5s')), 5000);
        })]);
      } finally {
        clearTimeout(deadline);
      }
      await S0UIProbe.settle();
    },
    async measure(defId, n) {
      const samples = [];
      localStorage.removeItem('gtn_show_others_skins');
      playerId = 0;
      isSpectating = false;
      for (let i = -2; i < n; i++) {
        const snap = state(defId, {health: 90 + (i + 2) % 4});
        gameState = snap;
        let start, syncMs;
        const mutations = observe(() => {
          start = performance.now();
          renderGame(snap);
          syncMs = performance.now() - start;
        });
        await S0UIProbe.settle();
        if (i >= 0) samples.push({syncMs, twoRafMs: performance.now() - start, mutations});
      }
      return samples;
    },
    snapshot() {
      const preview = select('.floating-card-preview');
      const html = document.documentElement;
      return {
        surfaces: {legacy: geometry(select('#view-game .game-container')),
          classic: geometry(select('#battle-classic'))},
        profile: {viewport: [innerWidth, innerHeight], screen: [screen.width, screen.height],
          dpr: devicePixelRatio, visualScale: visualViewport.scale,
          visualBox: [visualViewport.offsetLeft, visualViewport.offsetTop, visualViewport.width, visualViewport.height],
          coarse: matchMedia('(hover: none) and (pointer: coarse)').matches,
          style: html.dataset.uiStyle, motion: html.dataset.gtnMotion,
          legacyCompat: window.GTNCardCompatibility?.active ?? null,
          legacyClass: html.classList.contains('gtn-card-layout-legacy'),
          blind: document.body.dataset.blindLevel ?? null},
        hands: Object.fromEntries(targets.map(k => [k, hand(roots[k])])),
        focus: S0UIProbe.focus(),
        preview: preview ? {dom: preview.outerHTML, layout: geometry(preview),
          label: preview.querySelector('.card-name')?.textContent.trim() || null,
          revealedFlag: !!preview.querySelector('.card-flag.revealed')} : null,
      };
    },
  };
})();
