"""Pure synthetic S0 fixtures. No app import, persistence or network.

These adapters deliberately pin OLD engine entrypoints. A new engine can gain a
separate adapter once its commands are mapped; don't change the frozen traces.
"""

from __future__ import annotations

import copy
import json
import random
import uuid
from contextlib import ExitStack
from dataclasses import fields, is_dataclass
from functools import wraps
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine_rules_fixture import load_shipped_rules, pinned_training_runner
sys.path.pop(0)


SEED = 410662
EPOCH_MS = 1_700_000_000_000
SCENARIOS = (
    'duel_to_lethal',
    'duel_armor_and_privacy',
    'team_rounds',
    'team_responders',
    'urf_native',
    'training_dispatch',
)


def canonical(value):
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            text = str(key)
            if not isinstance(key, (int, str)) or text in result:
                raise TypeError('noncanonical map key: ' + repr(key))
            result[text] = canonical(item)
        return result
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((canonical(item) for item in value), key=encoded)
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: canonical(getattr(value, f.name)) for f in fields(value)}
    raise TypeError('no rules normalization for ' + type(value).__name__)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))


def target(player):
    return {'target_player': player, 'target_player_id': player, 'target_id': player}


class Trace:
    def __init__(self, stack, *, historical_training=False):
        import cards
        import game_engine as duel
        import game_engine_2v2 as teams
        import game_engine_urf as urf

        self.cards = cards
        self.duel = duel.GameEngine
        self.teams = teams.GameEngine2v2
        self.urf = urf.GameEngineInfiniteFire
        self.ms = EPOCH_MS
        self.clock_calls = []
        self.draws = []
        self.ids = []
        self.events = []
        self.frames = []
        self.next_rng = 0
        self.next_uuid = 0
        self.global_rng = random._inst  # CPython's module-level RNG, not a gameplay API
        self.global_rng.seed(SEED)

        def wrap_primitive(name):
            orig = getattr(self.global_rng, name)

            def primitive(*args):
                value = orig(*args)
                self.draws.append(['global', name, list(args), value])
                return value

            stack.enter_context(patch.object(self.global_rng, name, primitive))
            stack.enter_context(patch.object(random, name, primitive))

        for name in ('random', 'getrandbits'):
            wrap_primitive(name)

        trace = self

        class LocalRandom(random.Random):
            def __init__(self, seed=None):
                if seed is None:
                    raise AssertionError('fixture encountered an unseeded Random()')
                trace.next_rng += 1
                self.label = 'seeded:' + str(trace.next_rng)
                trace.draws.append([self.label, 'seed', [seed], None])
                super().__init__(seed)

            def random(self):
                value = super().random()
                trace.draws.append([self.label, 'random', [], value])
                return value

            def getrandbits(self, count):
                value = super().getrandbits(count)
                trace.draws.append([self.label, 'getrandbits', [count], value])
                return value

        stack.enter_context(patch.object(random, 'Random', LocalRandom))
        for module in (duel, teams):
            stack.enter_context(patch.object(module, 'time', SimpleNamespace(time=self.wall_time)))
        self.solo = pinned_training_runner() if historical_training else None
        if self.solo is not None:
            stack.enter_context(patch.object(self.solo, 'uuid', SimpleNamespace(uuid4=self.uuid4)))
        self.install_event_tap(stack, '_dispatch_card_event', self.card_event)
        self.install_event_tap(stack, '_run_v2_event_hooks', self.v2_event)
        self.install_event_tap(stack, '_trigger_v2_status_events_for_player', self.status_event)
        self.rules = load_shipped_rules(stack)
        self.content = self.rules.content
        assert self.content['success'] and self.content['card_count'] >= 300, self.content
        self.bootstrap = self.consume()

    def wall_time(self):
        self.clock_calls.append(self.ms)
        return self.ms / 1000

    def uuid4(self):
        self.next_uuid += 1
        # Deterministic test entropy; preserves UUID format and call count.
        value = uuid.UUID(int=(self.next_uuid << 80) | (4 << 76) | (2 << 62))
        self.ids.append(value.hex)
        return value

    def install_event_tap(self, stack, name, observe):
        original = getattr(self.duel, name)

        @wraps(original)
        def tapped(engine, *args, **kwargs):
            self.events.append(observe(*args, **kwargs))
            return original(engine, *args, **kwargs)

        stack.enter_context(patch.object(self.duel, name, tapped))

    @staticmethod
    def card_event(event_name, source_id, event_card=None, target_id=None, *args, **kwargs):
        return ['card', event_name, source_id, target_id,
                getattr(event_card, 'def_id', None), getattr(event_card, 'instance_id', None)]

    @staticmethod
    def v2_event(hook_name, context=None, event_value=None):
        context = context or {}
        return ['mod-hook', hook_name, context.get('source_player'), context.get('target_player')]

    @staticmethod
    def status_event(player_id, event_name, extra=None):
        return ['status-hook', player_id, event_name]

    def consume(self):
        result = canonical({'rng': self.draws, 'clock': self.clock_calls, 'uuid': self.ids, 'events': self.events})
        self.draws.clear()
        self.clock_calls.clear()
        self.ids.clear()
        self.events.clear()
        return result

    def snapshot(self, engine):
        if engine is None:
            return None
        # Legacy projection refreshes derived state and can allocate temporary IDs.
        # Probe each view on a copy; don't change the authoritative action timeline.
        saved_rng, saved_ids = self.global_rng.getstate(), self.cards._next_instance_id
        saved_local_rng, saved_uuid = self.next_rng, self.next_uuid
        try:
            frozen = copy.deepcopy(engine)
            pending = frozen.pending_response
            state = {
                'phase': frozen.phase, 'round': frozen.round_num,
                'first': frozen.first_player, 'current': frozen.current_player,
                'winner': frozen.winner, 'over': frozen.game_over,
                'winning_team': getattr(frozen, 'winning_team', None),
                'turn_order': getattr(frozen, 'turn_order', None),
                'log': list(frozen.log), 'log_generation': getattr(frozen, '_log_rewrite_generation', 0),
                'mulligan': copy.deepcopy(frozen.mulligan_picks),
                'pending': canonical(pending), 'choice': canonical(frozen.pending_choice),
                'pending_v2_ui': canonical(frozen.pending_v2_ui),
                'players': [canonical(p.to_dict(include_private=True)) for p in frozen.players],
                'private': [canonical({
                    'vars': p.custom_vars, 'statuses': p.custom_statuses,
                    'zones': {name: getattr(p, name) for name in ('hand', 'deck', 'discard', 'exile')},
                    'shield': getattr(p, 'blood_shield', None), 'skip': getattr(p, 'skip_turn', None),
                    'honey': getattr(p, 'honey_control_turns', None),
                    'damage': getattr(frozen, '_last_damage_value', None),
                }) for p in frozen.players],
                'views': [canonical(copy.deepcopy(frozen).get_public_state(i)) for i in range(len(frozen.players))],
            }
            return state
        finally:
            self.global_rng.setstate(saved_rng)
            self.cards._next_instance_id = saved_ids
            self.next_rng, self.next_uuid = saved_local_rng, saved_uuid

    def step(self, name, action, engine, *, elapsed=250):
        self.ms += elapsed
        result = canonical(action())
        action_tape = self.consume()
        snapshot = self.snapshot(engine() if callable(engine) else engine)
        view_tape = self.consume()
        self.frames.append({'step': name, 'ms': self.ms - EPOCH_MS, 'result': result,
                            'tape': action_tape, 'view_tape': view_tape, 'state': snapshot})
        return result

    def new_match(self, cls):
        engine = cls()
        self.rules.apply(engine)
        return engine

    def arena(self, cls):
        engine = self.new_match(cls)
        engine.phase = 'action'
        engine.current_player = 0
        engine.round_num = 2
        for p in engine.players:
            p.health = p.max_health = p.base_max_health = 100
            p.elixir = p.magic = 30
        return engine

    def card(self, name):
        if name not in self.cards.CARD_DEFS:
            raise AssertionError('missing fixture card: ' + name)
        return self.cards.CardInstance(name)

    def start_and_mulligan(self, engine):
        engine.draft_picks = [['Basic'] * 16 for _ in engine.players]
        assert self.step('start from synthetic draft', lambda: engine.start_game(skip_pregame_validation=True), engine)
        assert engine.phase == 'mulligan'
        for seat, player in enumerate(engine.players):
            selected = [player.hand[0].instance_id] if seat == 0 and player.hand else []
            result = self.step(f'mulligan seat {seat}', lambda: engine.submit_mulligan(seat, selected), engine)
            assert result['success'], result
        assert engine.phase == 'action'

    def duel_to_lethal(self):
        engine = self.new_match(self.duel)
        self.start_and_mulligan(engine)
        attacks = 0
        for turn in range(52):
            actor = engine.current_player
            card = next((c for c in engine.players[actor].hand if c.def_id == 'Basic'
                         and engine.can_play_card(actor, c)[0]), None)
            if card is not None:
                result = self.step(f'turn {turn}: seat {actor} attack',
                                   lambda: engine.play_card(actor, card.instance_id, target(1 - actor)), engine)
                assert result['success'] and not engine.pending_response, result
                attacks += 1
                if engine.game_over:
                    break
            assert self.step(f'turn {turn}: seat {actor} end', lambda: engine.end_turn(actor), engine)['success']
            if engine.game_over:
                break
        assert attacks > 5 and engine.game_over and engine.winner in (0, 1), (attacks, engine.winner)

    def duel_armor_and_privacy(self):
        engine = self.arena(self.duel)
        engine.response_pacing = True
        engine.players[1].armor = 2
        engine._set_nazar_status_value(1, 3)
        attack = self.card('Sand')
        attack.power_value, attack.fission_level = 6, 3
        engine.players[0].hand = [attack]
        result = self.step('Sand: power 6 fission 3 vs armor 2 Nazar 3',
                           lambda: engine.play_card(0, attack.instance_id, target(1)), engine)
        assert result['needs_response'] and engine.pending_response['forced_wait']
        assert engine.pending_response['forced_deadline'] == self.ms / 1000 + 2
        assert engine.players[1].health == 100
        assert self.step('settle at exactly the privacy delay', engine.resolve_forced_response,
                         engine, elapsed=2000)['success']
        assert engine.players[1].health == 99 and engine._nazar_status_value(1) == 3

    def team_rounds(self):
        engine = self.new_match(self.teams)
        self.start_and_mulligan(engine)
        for elapsed_turns in range(12):
            actor = engine.current_player
            assert self.step(f'four-seat turn {elapsed_turns}: {actor} ends',
                             lambda: engine.end_turn(actor), engine)['success']
            quarters = max(0, 4 - engine.round_num)
            assert [p.blood_shield for p in engine.players] == [p.max_health * quarters // 4 for p in engine.players]
        assert engine.round_num == 4
        assert self.step('four-seat surrender', lambda: engine.surrender(0), engine)['success']
        assert engine.winning_team == 1

    def team_responders(self):
        engine = self.arena(self.teams)
        attacks = [self.card('Basic'), self.card('Basic')]
        bubble = self.card('Bubble')
        engine.players[0].hand = attacks[:]
        engine.players[2].hand = [bubble]
        for index, attack in enumerate(attacks):
            result = self.step(f'four-seat attack {index + 1}',
                               lambda: engine.play_card(0, attack.instance_id, 2, target(2)), engine)
            assert result['needs_response'], result
            assert {int(c['responder_id']) for c in engine.pending_response['counter_cards']} == {2}
            response = None if index == 0 else bubble.instance_id
            assert self.step('target passes' if response is None else 'target counters',
                             lambda: engine.handle_response(2, response), engine)['success']
            assert engine.pending_response is None
            if response is None:
                assert engine.players[2].health == 92
        assert bubble in engine.players[2].discard

    def urf_native(self):
        engine = self.new_match(self.urf)
        self.step('URF native start', engine.start_game, engine)
        assert engine.phase == 'action'
        assert all(not p.deck and p.hand for p in engine.players)
        for turn in range(4):
            actor = engine.current_player
            assert self.step(f'URF turn {turn}: end', lambda: engine.end_turn(actor), engine)['success']
        controlled = self.arena(self.urf)
        card = self.card('Basic')
        victim = controlled.players[1]
        victim.hand, victim.skip_turn, victim.honey_control_turns = [card], 1, 1
        self.step('URF stunned honey turn starts', lambda: controlled._start_player_turn(1), controlled)
        assert not victim.skip_turn and not victim.honey_control_turns and card in victim.hand

    def training_dispatch(self):
        def step(name, data):
            return self.step(name, lambda: json.loads(self.solo.dispatch(name, data)), lambda: self.solo._ENGINE)

        opened = step('solo_start', {'deck0': ['Basic'] * 15, 'deck1': ['Bubble'] * 15})
        assert [event[0] for event in opened['events']][:2] == ['game_phase', 'solo_state']
        engine = self.solo._ENGINE
        attack = next(c for c in engine.players[engine.current_player].hand
                      if c.def_id == 'Basic' and engine.can_play_card(engine.current_player, c)[0])
        requested = step('solo_play_card', {'card_instance_id': attack.instance_id})
        counter_window = next(payload for name, payload in requested['events'] if name == 'response_request')
        bubble = next(c for c in counter_window['counter_cards'] if c['def_id'] == 'Bubble')
        assert 'damage_prediction' in counter_window
        resolved = step('solo_response', {'card_instance_id': bubble['instance_id']})
        assert not self.solo._ENGINE.pending_response
        for name, result in [('solo_response', resolved), *[(event, step(event, {})) for event in
                ('solo_end_turn', 'solo_undo', 'solo_redo', 'request_game_state')]]:
            assert all(e[0] != 'server_error' for e in result['events']), (name, result)
        assert step('solo_pause', {})['events'] == [['solo_paused', {}]]


def run_scenario(name):
    if name not in SCENARIOS:
        raise ValueError('unknown scenario: ' + name)
    with ExitStack() as stack:
        trace = Trace(stack, historical_training=name == 'training_dispatch')
        getattr(trace, name)()
        return {'scenario': name, 'seed': SEED, 'content': trace.content,
                'bootstrap': trace.bootstrap, 'steps': trace.frames}
