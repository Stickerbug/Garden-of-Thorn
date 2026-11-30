// Passive observation only: no app handlers, clocks, socket sends or DOM are replaced.
window.__browserMatch = (() => {
    const watched = new Set(['game_phase', 'state_update', 'turn_timer_update', 'card_played',
        'action_rejected', 'server_error', 'opponent_disconnected', 'opponent_reconnected', 'game_over']);
    const actions = new Set(['request_game_state', 'play_card', 'end_turn']);
    const rx = [], tx = [], disconnects = [];
    const stamp = () => performance.timeOrigin + performance.now();
    const text = el => el?.textContent?.trim().replace(/\s+/g, ' ') || '';
    const at = selector => document.querySelector(selector);
    const list = selector => [...document.querySelectorAll(selector)];
    const visible = selector => {
        const element = at(selector);
        return !!(element && !element.closest('.hidden,[hidden]') && element.getClientRects().length);
    };
    const handIds = player => (player?.hand || []).map(card => card.instance_id);
    const describe = el => el instanceof Element ? {tag: el.tagName, id: el.id || null,
        instanceId: el.closest('[data-instance-id]')?.dataset.instanceId ?? null} : null;
    const focus = () => describe(document.activeElement);
    let attached = false, touchFocus = null;

    function project() {
        const state = gameState || {};
        const classic = visible('#battle-classic');
        const handSelector = classic ? '#classic-hand-fan .classic-hand-card[data-instance-id]'
            : '#you-hand .card[data-instance-id]';
        const button = classic ? '#classic-end-turn' : '#btn-end-turn';
        return {
            socketConnected: !!window.gtnSocket?.connected,
            transport: window.gtnSocket?.io?.engine?.transport?.name || '',
            recovering: document.documentElement.classList.contains('socket-recovering'),
            focus: focus(),
            gameVisible: visible('#view-game'), loginVisible: visible('#view-login'),
            phase: state.phase ?? null, roomId: state.room_id ?? null, matchKey: state.match_key ?? null,
            seat: state.your_id ?? null, turn: state.current_player ?? null,
            hand: handIds(state.you), opponentCount: state.opponent?.hand_count ?? null,
            logTotal: state.log_total ?? null,
            game: !visible('#view-game') ? null : {
                style: classic ? 'classic' : 'minimal',
                names: (classic ? ['#classic-fighter-self .classic-fighter-name', '#classic-fighter-enemy .classic-fighter-name']
                    : ['#you-label', '#opp-label']).map(selector => text(at(selector))),
                hand: list(handSelector).map(element => Number(element.dataset.instanceId)),
                playable: list(handSelector).filter(element => !element.classList.contains('card-disabled'))
                    .map(element => Number(element.dataset.instanceId)),
                opponentBacks: list(classic ? '#classic-fighter-enemy .classic-card-tile-back' : '#opp-hand > *').length,
                endTurnEnabled: visible(button) && !at(button).disabled,
                pending: document.body.classList.contains('server-action-pending'),
                selection: {id: selectedPlayCardId ?? null,
                    cards: list(classic ? '#classic-hand-fan .classic-hand-card.is-selected' : '#you-hand .tap-selected')
                        .map(element => Number(element.dataset.instanceId)),
                    touchConfirm: visible('#mobile-play-confirm'),
                    targets: list('.target-pickable[data-player-target-region]').map(el => Number(el.dataset.playerId))},
            },
        };
    }

    function startTouchFocus() {
        const bar = at('#mobile-play-confirm');
        // Match the two real minimal target regions bound by syncPlayerRegionTargets.
        const players = ['.player-section[data-player-target-region]', '.opp-half.opp-left[data-player-target-region]'].map(at);
        if (touchFocus || !bar || players.some(region => !region)) throw new Error('Missing touch surfaces');
        const rows = [];
        // Class reads do not force style/layout during focus event dispatch.
        const classes = () => [bar.classList.contains('hidden'), ...players.map(el => el.classList.contains('target-pickable'))];
        const record = (kind, extra = {}) => rows.push({kind, at: stamp(), focus: focus(), classes: classes(), ...extra});
        let previous = classes();
        const observer = new MutationObserver(() => {
            const next = classes();
            if (next.some((value, index) => value !== previous[index])) record('visibility-classes');
            previous = next;
        });
        for (const el of [bar, ...players]) observer.observe(el, {attributes: true, attributeFilter: ['class']});
        const onFocus = event => record(event.type, {target: describe(event.target), related: describe(event.relatedTarget)});
        for (const type of ['focusin', 'focusout']) document.addEventListener(type, onFocus, {capture: true, passive: true});
        // Observe before the app's document capture listener. Its 90 ms target
        // feedback can outlive Playwright's tap(), which is not a send receipt.
        const onPointer = event => {
            if (!event.target.closest?.('#you-label')) return;
            const region = event.target.closest('.player-section.target-pickable[data-player-target-region]');
            if (!region) return;
            record('target-pointerdown', {trusted: event.isTrusted, pointerType: event.pointerType, player: Number(region.dataset.playerId)});
            observer.disconnect(); // only observe visual class changes up to the actual input
        };
        window.addEventListener('pointerdown', onPointer, {capture: true, passive: true});
        touchFocus = {record, stop() {
            observer.disconnect();
            window.removeEventListener('pointerdown', onPointer, true);
            for (const type of ['focusin', 'focusout']) document.removeEventListener(type, onFocus, true);
            touchFocus = null;
            return rows;
        }};
        record('before-confirm');
    }

    function sampleTouchFocus(kind) {
        const view = project();
        const observed = {focus: view.focus, selection: view.game.selection};
        touchFocus.record(kind, {observed});
        return observed;
    }

    function stopTouchFocus() {
        touchFocus.record('after-target-tap');
        return touchFocus.stop();
    }

    function attach() {
        const socket = window.gtnSocket;
        if (attached || !socket?.connected || typeof socket.prependAny !== 'function'
            || typeof socket.onAnyOutgoing !== 'function') throw new Error('Socket.IO observation unavailable');
        attached = true;
        socket.onAnyOutgoing((name, data) => {
            if (actions.has(name)) tx.push({name, packet: structuredClone(data ?? null), at: stamp()});
        });
        socket.prependAny((name, data) => {
            if (!watched.has(name)) return;
            const row = {name, at: stamp(), packet: structuredClone(data ?? null)};
            rx.push(row);
            if (name !== 'state_update') return;
            // The normal handler runs synchronously after prependAny. A microtask and two RAFs
            // give dispatch and a render opportunity, not a claim of physical display/presentation.
            queueMicrotask(() => {
                row.appliedAt = stamp();
                row.applied = {roomId: gameState?.room_id, hand: handIds(gameState?.you), logTotal: gameState?.log_total};
                requestAnimationFrame(() => requestAnimationFrame(() => { row.twoRafAt = stamp(); }));
            });
        });
        socket.on('disconnect', reason => disconnects.push(reason));
    }

    const offset = () => [rx.length, tx.length, disconnects.length];
    const trace = ([r, t, d]) => ({rx: rx.slice(r), tx: tx.slice(t), disconnects: disconnects.slice(d), view: project()});
    const readySince = r => rx.slice(r).some(row => row.name === 'state_update' && row.twoRafAt != null);
    return {attach, offset, project, trace, readySince, startTouchFocus, sampleTouchFocus, stopTouchFocus};
})();
