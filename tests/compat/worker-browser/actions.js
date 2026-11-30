// Evaluated only in the guarded loopback fixture page. The Worker and its imports
// are loaded by Edge from their original URLs, not patched/wrapped/intercepted.
async ({ bytes, officialManifest }) => {
    const check = (condition, detail) => { if (!condition) throw new Error(detail); };
    const same = (actual, expected, detail) => {
        check(JSON.stringify(actual) === JSON.stringify(expected),
            detail + ': got ' + JSON.stringify(actual) + ', want ' + JSON.stringify(expected));
    };
    const worker = new Worker('/static/js/solo-local-worker.js', { type: 'module' });
    const started = performance.now();
    const notices = [];
    const turns = [];
    const actions = [];
    const stages = [];
    const rtts = {};
    let matchKey, logGen, accumulatedLog = [];
    let active = null, fatal = null, nextId = 0;
    function fail(error) {
        fatal = error;
        active?.reject(error);
    }
    worker.addEventListener('error', e => fail(new Error('Worker error: ' + e.message)));
    worker.addEventListener('messageerror', () => fail(new Error('Worker structured clone error')));
    worker.addEventListener('message', ({ data }) => {
        if (data.id == null) {
            notices.push(data);
            stages.push({ message: data.stage || data.type, at_ms: performance.now() - started });
            return;
        }
        if (!active || active.id !== data.id) {
            fail(new Error('Unsolicited Worker reply: ' + JSON.stringify(data)));
        } else if (data.type === 'error') {
            fail(new Error(data.stack || data.message));
        } else {
            active.resolve(data);
        }
    });
    function send(label, type, fields = {}) {
        if (fatal) return Promise.reject(fatal);
        const id = ++nextId;
        const begin = performance.now();
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => reject(new Error('Worker timeout: ' + label + ' ' + JSON.stringify(notices))), 90000);
            active = { id, resolve, reject };
            worker.postMessage({ id, type, ...fields });
            // Clear the timer on the first terminal event, including error.
            for (const key of ['resolve', 'reject']) {
                const finish = active[key];
                active[key] = value => { clearTimeout(timer); finish(value); };
            }
        }).then(reply => {
            check(reply.type === type + '_result', label + ': unexpected reply type ' + reply.type);
            rtts[label] = performance.now() - begin;
            return reply;
        }).finally(() => { active = null; });
    }
    function stateOf(label, events, viewer, current, round, full) {
        const state = events.find(([name]) => name === 'solo_state')?.[1];
        check(state && state.phase === 'action' && state.solo === true && state.local_engine === true &&
            state.game_over === false, label + ': expected active local state, got ' + state?.phase);
        same([state.your_id, state.current_player, state.round_num, state.you.player_id, state.opponent.player_id],
            [viewer, current, round, viewer, 1 - viewer], label + ': viewer/current/round');
        const names = ['Player A', 'Player B'];
        same([state.your_name, state.opponent_name], [names[viewer], names[1 - viewer]], label + ': seat names');
        for (const zone of ['hand', 'deck', 'discard', 'exile']) {
            check(Array.isArray(state.you[zone]), label + ': missing owner zone ' + zone);
            check(!(zone in state.opponent) && Number.isInteger(state.opponent[zone + '_count']),
                label + ': opponent zone leak/missing count: ' + zone);
        }
        for (const privateField of ['custom_vars', 'revealed_hand', 'revealed_tag_cards', 'deck_ordered', 'discard_ordered']) {
            check(!(privateField in state.opponent), label + ': unexpected opponent field ' + privateField);
        }
        check(state.you.hand.every(c => c.owner_id === viewer), label + ': hand owner metadata');
        check(/^solo-local:[0-9a-f]{12}$/.test(state.match_key), label + ': bad match_key');
        matchKey ??= state.match_key;
        check(state.match_key === matchKey, label + ': match_key changed mid-match');
        check(Number.isInteger(state.log_gen) && Number.isInteger(state.log_start) &&
            Array.isArray(state.log) && state.log_start + state.log.length === state.log_total,
            label + ': invalid log generation/range');
        // An exposed log row can be rewritten by response resolution. A new
        // generation replaces (rather than extends) the client's accumulated log.
        check(logGen === undefined || state.log_gen >= logGen, label + ': log generation regressed');
        if (full || state.log_gen !== logGen) {
            same(state.log_start, 0, label + ': new/full log generation returned partial log');
            if (state.log_gen === logGen) same(state.log, accumulatedLog, label + ': resync differs from accumulated log');
            logGen = state.log_gen;
            accumulatedLog = state.log.slice();
        } else {
            same(state.log_start, accumulatedLog.length, label + ': non-contiguous log delta');
            accumulatedLog.push(...state.log);
        }
        turns.push({ label, viewer, current, round, health: [state.you.health, state.opponent.health],
            elixir: [state.you.elixir, state.opponent.elixir], hand: state.you.hand.map(c => c.def_id),
            other_hand_count: state.opponent.hand_count, log_start: state.log_start, log_total: state.log_total });
        return state;
    }
    async function action(label, eventName, payload, eventNames, viewer, current, round = 1, full = false) {
        const reply = await send(label, 'action', { eventName, payload });
        const { events } = reply.result;
        same(events.map(([event]) => event), eventNames, label + ': event order');
        actions.push({ label, eventName, payload, reply });
        return [stateOf(label, events, viewer, current, round, full), events.at(-1)[1]];
    }
    function card(zone, id) {
        const result = zone.find(c => c.def_id === id);
        check(result && Number.isInteger(result.instance_id), 'No live ' + id + ' in ' + JSON.stringify(zone.map(c => c.def_id)));
        return result;
    }
    function settled(state, detail) {
        same([state.pending_choice, state.pending_response, state.pending_v2_ui], [null, null, null],
            detail + ': pending window left open');
    }
    try {
        const boot = await send('cold_worker_boot', 'boot');
        const warmBoot = await send('same_worker_boot', 'boot');
        same(boot.result, { success: true }, 'boot result');
        same(warmBoot.result, boot.result, 'boot memoization result');
        same(notices.map(n => n.stage || n.type), ['python', 'bundle', 'bundle_response', 'bundle_buffer',
            'bundle_unpack', 'bundle_import', 'ready'], 'boot messages');
        same(notices[3].bytes, bytes, 'downloaded byte count');
        const init = await send('initialize', 'initialize', { config: {} });
        same([init.result.success, init.result.card_count, init.result.allowed_count], [true, 353, 353], 'official initialization');
        same(init.result.manifest, officialManifest, 'ZIP manifest seen by runner');

        // Synthetic *ordered decks* made solely of official cards. No seed override,
        // engine injection, opening events, resources, or unknown Mod script.
        const deck0 = ['Compass', 'Basic', 'Leaf', ...Array(8).fill('Basic'), 'Rose', ...Array(3).fill('Basic')];
        const deck1 = ['Basic', ...Array(14).fill('Bubble')];
        const [start] = await action('start_a', 'solo_start', { deck0, deck1 }, ['game_phase', 'solo_state'], 0, 0, 1, true);
        same(actions[0].reply.result.events[0][1], { phase: 'playing', solo: true, local_engine: true }, 'game_phase');
        settled(start, 'start');
        const [choosing, choice] = await action('compass_choice', 'solo_play_card', { card_instance_id: card(start.you.hand, 'Compass').instance_id },
            ['solo_state', 'choice_request'], 0, 0);
        same([choosing.pending_choice?.player_id, choice.choice_type, choice.card?.def_id], [0, 'choose_from_deck', 'Compass'], 'official choice');
        const rose = card(choosing.you.deck, 'Rose').instance_id;
        const [chosen] = await action('compass_resolved', 'solo_resolve_choice', { choice: { target_instance_id: rose } }, ['solo_state'], 0, 0);
        settled(chosen, 'Compass resolved');
        same(card(chosen.you.hand, 'Rose').instance_id, rose, 'chosen Rose moved to hand');
        check(!chosen.you.deck.some(c => c.instance_id === rose), 'Rose still in deck');
        same(chosen.you.elixir, start.you.elixir - 1, 'Compass cost');

        const [window, counter] = await action('basic_to_b', 'solo_play_card',
            { card_instance_id: card(chosen.you.hand, 'Basic').instance_id, target_player_id: 1 },
            ['solo_state', 'response_request'], 1, 0);
        same([window.pending_response?.player_id, counter.player_id, counter.target_player_id, counter.card?.def_id],
            [0, 0, 1, 'Basic'], 'actual pending Basic response/responder');
        check(counter.damage_prediction && Object.keys(counter.damage_prediction).length > 0, 'missing response damage prediction');
        const bubble = card(counter.counter_cards, 'Bubble').instance_id;
        check(window.you.hand.some(c => c.instance_id === bubble), 'offered Bubble not in B hand');
        const [dodged] = await action('bubble_response', 'solo_response', { card_instance_id: bubble }, ['solo_state'], 0, 0);
        settled(dodged, 'Bubble resolved');
        same(dodged.opponent.health, window.you.health, 'Bubble prevented Basic damage');
        same(dodged.opponent.elixir, window.you.elixir - 2, 'Bubble cost');

        const [equipped] = await action('leaf_to_a', 'solo_play_card',
            { card_instance_id: card(dodged.you.hand, 'Leaf').instance_id, target_player_id: 0 }, ['solo_state'], 0, 0);
        settled(equipped, 'Leaf played');
        check(equipped.you.equipment.some(c => c.card_instance?.def_id === 'Leaf'), 'Leaf was not equipped to A');
        same(equipped.you.elixir, dodged.you.elixir - 1, 'Leaf cost');
        const [b] = await action('end_a', 'solo_end_turn', {}, ['solo_state'], 1, 1);
        settled(b, 'B turn');
        const [hit] = await action('basic_to_a', 'solo_play_card',
            { card_instance_id: card(b.you.hand, 'Basic').instance_id, target_player_id: 0 }, ['solo_state'], 1, 1);
        settled(hit, 'unopposed Basic');
        same(hit.opponent.health, b.opponent.health - 8, 'unopposed Basic damage');
        const [a2] = await action('end_b', 'solo_end_turn', {}, ['solo_state'], 0, 0, 2);
        settled(a2, 'next A turn');
        same(a2.you.health, hit.opponent.health + 1, 'Leaf turn-start heal');
        const [secondWindow, secondCounter] = await action('second_window', 'solo_play_card',
            { card_instance_id: card(a2.you.hand, 'Basic').instance_id, target_player_id: 1 },
            ['solo_state', 'response_request'], 1, 0, 2);
        card(secondCounter.counter_cards, 'Bubble');
        // The app's 5s UI countdown is not running in this probe. Wait that
        // long on the test page, then explicitly dispatch the no-counter choice.
        const waitBegin = performance.now();
        await new Promise(resolve => setTimeout(resolve, 5100));
        const pass_wait_ms = performance.now() - waitBegin;
        check(notices.length === 7 && !fatal, 'unexpected autonomous message before explicit pass');
        const [passed] = await action('pass_b', 'solo_response', { card_instance_id: null }, ['solo_state'], 0, 0, 2);
        settled(passed, 'explicit no-counter');
        same(passed.opponent.health, secondWindow.you.health - 8, 'declined response resolves Basic damage');
        await action('full_resync', 'request_game_state', {}, ['solo_state'], 0, 0, 2, true);
        check(notices.length === 7 && !fatal, 'unexpected late Worker messages');
        return { boot, warmBoot, init, notices, actions, turns, stages, rtts, pass_wait_ms,
            log: accumulatedLog, userAgent: navigator.userAgent };
    } finally {
        worker.terminate();
    }
}
