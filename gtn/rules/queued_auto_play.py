"""Queue automatic plays for follow-up actions and turn boundaries."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from typing import TYPE_CHECKING, Optional

from cards import CARD_DEFS, CardInstance
from gtn.rules.game_engine_state import fresh_card_copy_from_dict

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import PlayerState


AUTO_PLAY_QUEUE_KEY = 'auto_play_queue'
AUTO_PLAY_QUEUE_LEGACY_KEYS = ('ocean_auto_cards',)
AUTO_PLAY_QUEUE_MARKER = 'auto_play_no_queue'
AUTO_PLAY_QUEUE_MAX_ENTRIES = 32
AUTO_PLAY_DYNAMIC_TARGETS = (
    'lowest_health_enemy',
    'lowest_health_enemy_player',
    'random_selectable',
    'random_selectable_player',
)


_AUTO_PLAY_QUEUE_KEY = 'bio_auto_play_queue'
_COPY_OPTIONS = frozenset({
    'fission_level', 'swift_value', 'unique_copy_penalty', 'hand_full', 'flags', 'setup_modifiers',
})


def _auto_play_waiting(engine: GameEngine) -> bool:
    return (
        engine.pending_response is not None
        or engine.pending_choice is not None
        or bool(getattr(engine, 'pending_v2_ui', None))
    )


def _play_needs_input(result: dict) -> bool:
    return bool(result.get('needs_response') or result.get('needs_choice') or result.get('needs_v2_ui'))


@contextmanager
def _automatic_play_context(
    engine: GameEngine, player_id: int,
    *, no_cost: bool, out_of_turn: bool = True, resolve_choices: bool = True,
) -> Iterator[None]:
    previous_actor = getattr(engine, '_allow_out_of_turn_auto_play_for', None)
    previous_choice = getattr(engine, '_auto_resolve_choices_for', None)
    previous_cost = getattr(engine, '_auto_play_no_cost_for', None)
    if out_of_turn:
        engine._allow_out_of_turn_auto_play_for = player_id
    if resolve_choices:
        engine._auto_resolve_choices_for = player_id
    if no_cost:
        engine._auto_play_no_cost_for = player_id
    try:
        yield
    finally:
        engine._allow_out_of_turn_auto_play_for = previous_actor
        engine._auto_resolve_choices_for = previous_choice
        engine._auto_play_no_cost_for = previous_cost


def dispatch_automatic_play(
    engine: GameEngine, player_id: int, instance_id: int, choice: dict | None, *, target_id: int | None = None,
) -> dict:
    """Keep the selected seat explicit for the team engine's play entry point."""
    if not hasattr(engine, 'num_players'):
        return engine.play_card(player_id, instance_id, choice)
    if target_id is None:
        target_id = engine._choice_target_from_choice(choice, -1)
    return engine.play_card(player_id, instance_id, target_player_id=target_id, choice=choice)


def _bio_queue_auto_play(self: GameEngine, player_id: int, card: CardInstance, choice: Optional[dict],
                         no_cost: bool = False, source: str = '') -> None:
    if not self._valid_player_id(player_id) or card is None:
        return
    ps = self.players[player_id]
    # 牌已经因手牌溢出被弃掉（或本就躺在别的区域）时不再塞回手牌，否则同
    # 一张实例会被重复放进弃牌堆（反馈 #78 爆牌的副产物）。
    if (
        ps.find_hand_card(card.instance_id) is None
        and self._find_card_by_instance_id(card.instance_id) is None
    ):
        ps.add_to_hand(card)
    _append_play(self, {
        'player_id': player_id,
        'instance_id': int(card.instance_id),
        'choice': dict(choice or {}),
        'no_cost': bool(no_cost),
        'source': str(source or ''),
    })


def _append_play(engine: GameEngine, entry: dict) -> None:
    queue = engine.custom_vars.setdefault(_AUTO_PLAY_QUEUE_KEY, [])
    if not isinstance(queue, list):
        queue = []
        engine.custom_vars[_AUTO_PLAY_QUEUE_KEY] = queue
    queue.append(entry)


def queue_copy_play(
    engine: GameEngine,
    player_id: int,
    card: CardInstance | None,
    params: dict,
    log: str | bool | None,
) -> None:
    """Prepare a copy of the played card, to be materialized on its own turn in the queue."""
    if card is None or not engine._valid_player_id(player_id):
        return
    copy_options = params.get('copy')
    if not isinstance(copy_options, dict):
        raise ValueError('auto_play(mode="copy") requires an object in copy')

    unknown = copy_options.keys() - _COPY_OPTIONS
    if unknown:
        raise ValueError(f'unsupported auto_play copy option: {", ".join(sorted(unknown))}')
    options = dict(copy_options, source='pre_play_snapshot', target='self', zone='hand')
    for key, default in (('fission_level', 1), ('swift_value', 0)):
        if options.get(key) is not None:
            options[key] = engine._eval_int(player_id, options[key], card, default)
    snapshot = getattr(card, '_bio_pre_play_snapshot', None)
    raw_choice = params.get('auto_choice')
    _append_play(engine, {
        'player_id': player_id,
        'choice': dict(raw_choice) if isinstance(raw_choice, dict) else {},
        'no_cost': bool(params.get('no_cost', False)),
        'source': str(params.get('source_name') or 'auto_play_card'),
        'copy': {
            'snapshot': deepcopy(snapshot) if isinstance(snapshot, dict) else card.to_dict(),
            'options': deepcopy(options),
            'log': log,
        },
    })
    engine._bio_drain_auto_play_queue()


def _materialize_copy(engine: GameEngine, player_id: int, request: dict) -> int | None:
    snapshot = request['snapshot']
    source = CardInstance.from_dict(snapshot)
    source._bio_pre_play_snapshot = snapshot
    context = {}
    engine._consume_action_work(2)
    engine._atomic_copy_card_instance(player_id, source, request['options'], False, None, context)
    instance_id = context.get('last_created_card_instance_id')
    if instance_id is not None and request['log']:
        name = engine.pn(player_id)
        engine.log_msg(engine._format_step_log(request['log'], target=name, source=name))
    return instance_id


def _bio_drain_auto_play_queue(self: GameEngine) -> None:
    if getattr(self, '_bio_draining_auto_play', False):
        return
    if _auto_play_waiting(self):
        return
    queue = self.custom_vars.get(_AUTO_PLAY_QUEUE_KEY)
    if not isinstance(queue, list) or not queue:
        self.custom_vars.pop(_AUTO_PLAY_QUEUE_KEY, None)
        return
    self._bio_draining_auto_play = True
    try:
        while queue and not self.game_over:
            self._consume_action_work(20)
            if _auto_play_waiting(self):
                break
            entry = queue.pop(0)
            player_id = int(entry.get('player_id', -1))
            if not self._valid_player_id(player_id) or self.players[player_id].health <= 0:
                continue
            instance_id = entry.get('instance_id')
            if 'copy' in entry:
                instance_id = _materialize_copy(self, player_id, entry['copy'])
            card = self.players[player_id].find_hand_card(instance_id)
            if card is None:
                continue
            with _automatic_play_context(self, player_id, no_cost=bool(entry.get('no_cost'))):
                result = dispatch_automatic_play(self, player_id, card.instance_id, entry.get('choice'))
            if isinstance(result, dict) and _play_needs_input(result):
                break
        if not queue:
            self.custom_vars.pop(_AUTO_PLAY_QUEUE_KEY, None)
    finally:
        self._bio_draining_auto_play = False

def _bio_after_card_used(self: GameEngine, player_id: int, card: CardInstance, target_id: int,
                         choice: Optional[dict]) -> None:
    if not self._valid_player_id(player_id) or card is None:
        return
    ps = self.players[player_id]
    flags = self._effective_card_flags(card)
    card_type = getattr(card, 'card_type', '')
    paid_e = max(0, int(getattr(card, '_paid_e_this_play', 0) or 0))
    if (
        card_type in ('thorn', 'bloom')
        and 'exile' not in flags
        and 'unique' not in flags
        and paid_e > 0
        and 'bio_magic_cancer_copy' not in (getattr(card, 'setup_modifiers', set()) or set())
    ):
        cancers = list(self._bio_active_equipment_targeting_flag(player_id, 'magic_cancer_echo'))
        for _ in cancers:
            cost_m = paid_e * 2
            if ps.magic < cost_m:
                continue
            ps.magic -= cost_m
            snapshot = getattr(card, '_bio_pre_play_snapshot', None)
            copy_card = fresh_card_copy_from_dict(snapshot if isinstance(snapshot, dict) else card.to_dict(), card.def_id)
            copy_card.setup_modifiers.add('bio_magic_cancer_copy')
            self._bio_queue_auto_play(player_id, copy_card, choice, no_cost=True, source='magic_cancer')
            self.log_msg(f"{self.pn(player_id)}的魔法癌细胞消耗{cost_m}M，额外打出{card.name_cn}")

    if card_type == 'thorn' and not bool(ps.custom_vars.get('bio_opal_used_this_turn')):
        opals = list(self._bio_active_equipment_targeting_flag(player_id, 'opal_auto_play_deck_thorn'))
        if opals:
            ps.custom_vars['bio_opal_used_this_turn'] = True
            top_index = next((i for i, c in enumerate(ps.deck) if getattr(c, 'card_type', '') == 'thorn'), -1)
            queued = None
            if top_index >= 0:
                candidate = ps.deck[top_index]
                previous_temp_swift = max(0, int(getattr(candidate, 'temp_swift_value', 0) or 0))
                had_temp_swift_flag = 'temp_swift' in getattr(candidate, 'instance_flags', set())
                candidate.temp_swift_value = max(0, int(getattr(candidate, 'temp_swift_value', 0) or 0)) + 1
                candidate.instance_flags.add('temp_swift')
                can_auto_play, _ = self.can_play_card(player_id, candidate)
                if can_auto_play:
                    queued = ps.deck.pop(top_index)
                else:
                    candidate.temp_swift_value = previous_temp_swift
                    if not had_temp_swift_flag:
                        candidate.instance_flags.discard('temp_swift')
            fallback_card = None
            for _, opal_eq in opals:
                fallback_card = self._declared_card_value(
                    getattr(opal_eq, 'card_instance', None), 'fallback_card')
                if fallback_card:
                    break
            if queued is None and fallback_card and str(fallback_card) in CARD_DEFS:
                queued = CardInstance(str(fallback_card))
                queued.instance_flags.add('exile')
            if queued is not None:
                auto_target = self._default_auto_target_choice(
                    player_id,
                    allow_self='self_target' in self._effective_card_flags(queued),
                )
                auto_choice = dict(choice or {})
                if auto_target >= 0:
                    auto_choice.update({
                        'target_player': auto_target,
                        'target_player_id': auto_target,
                        'target_id': auto_target,
                    })
                self._bio_queue_auto_play(player_id, queued, auto_choice, no_cost=False, source='opal')
                self.log_msg(f"{self.pn(player_id)}的蛋白石自动打出{queued.name_cn}")
    self._bio_drain_auto_play_queue()


def _normalize_turn_start_entry(self: GameEngine, entry) -> dict | None:
    """Upgrade a queue entry written by an older build to the current shape."""
    if not isinstance(entry, dict):
        return None
    normalised = dict(entry)
    normalised.setdefault(
        'source',
        'instance' if normalised.get('card_instance_id') is not None else 'snapshot',
    )
    # Older entries always exiled the played copy.
    normalised.setdefault('exile', True)
    normalised.setdefault('each_turn', True)
    normalised.setdefault('cost', 'normal')
    normalised.setdefault('marker', self.AUTO_PLAY_QUEUE_MARKER)
    normalised.setdefault('require_selectable', True)
    normalised.setdefault('allow_self', False)
    normalised.setdefault('swift_value', 0)
    normalised.setdefault('magic_swift_value', 0)
    normalised.setdefault('log', '')
    normalised.setdefault('target_id', -1)
    return normalised


def _turn_start_queue_entries(self: GameEngine, ps: PlayerState, create: bool = False) -> list:
    """Return this player's auto-play queue, migrating the legacy key once."""
    queue = ps.custom_vars.get(self.AUTO_PLAY_QUEUE_KEY)
    if not isinstance(queue, list):
        queue = []
    for legacy_key in self.AUTO_PLAY_QUEUE_LEGACY_KEYS:
        legacy = ps.custom_vars.get(legacy_key)
        if isinstance(legacy, list) and legacy is not queue:
            for raw_entry in legacy:
                entry = _normalize_turn_start_entry(self, raw_entry)
                if entry is not None:
                    queue.append(entry)
    if create or queue or self.AUTO_PLAY_QUEUE_KEY in ps.custom_vars:
        ps.custom_vars[self.AUTO_PLAY_QUEUE_KEY] = queue
        for legacy_key in self.AUTO_PLAY_QUEUE_LEGACY_KEYS:
            # Deprecated alias pointing at the same list: one queue, one
            # play per entry, no matter which name a reader uses.
            ps.custom_vars[legacy_key] = queue
    return queue


def _is_dynamic_turn_start_target(self: GameEngine, target_spec) -> bool:
    return self._selector_ref(target_spec) in self.AUTO_PLAY_DYNAMIC_TARGETS


def _resolve_turn_start_auto_target(self: GameEngine, player_id: int, entry: dict) -> int:
    """Resolve the target of a queued entry (dynamic entries at trigger time)."""
    if not isinstance(entry, dict):
        return -1
    target_spec = entry.get('target_ref')
    if target_spec is None:
        target_spec = entry.get('target')
    if target_spec is not None and _is_dynamic_turn_start_target(self, target_spec):
        return self._resolve_target(player_id, target_spec)
    try:
        target_id = int(entry.get('target_id', -1))
    except (TypeError, ValueError):
        target_id = -1
    return target_id


def _remove_turn_start_entry(entries: list, entry) -> None:
    for index, candidate in enumerate(entries):
        if candidate is entry:
            del entries[index]
            return


def run_arctic_ready_cards_turn_start(self: GameEngine, player_id: int) -> None:
    if not self._valid_player_id(player_id) or self.game_over or self.phase != 'action':
        return
    ps = self.players[player_id]
    queue = ps.custom_vars.get('arctic_ready_queue')
    if not isinstance(queue, list):
        queue = [
            int(card.instance_id)
            for card in list(ps.hand)
            if 'arctic:ready' in self._effective_card_flags(card)
        ]
        ps.custom_vars['arctic_ready_queue'] = queue
    while queue and not self.game_over and self.phase == 'action':
        if _auto_play_waiting(self):
            return
        instance_id = int(queue.pop(0))
        card = ps.find_hand_card(instance_id)
        if card is None or 'arctic:ready' not in self._effective_card_flags(card):
            continue
        can_play, _ = self.can_play_card(player_id, card)
        if not can_play:
            continue
        target_id = self._default_auto_target_choice(
            player_id,
            allow_self='self_target' in self._effective_card_flags(card),
        )
        choice = {}
        if target_id >= 0:
            choice = {'target_player_id': target_id, 'target_player': target_id, 'target_id': target_id}
        with _automatic_play_context(self, player_id, no_cost=False):
            result = dispatch_automatic_play(self, player_id, instance_id, choice, target_id=target_id)
        if not result.get('success'):
            continue
        if _play_needs_input(result):
            return
    ps.custom_vars.pop('arctic_ready_queue', None)


def register_turn_start_auto_play(self: GameEngine, player_id, card, params, log, choice, context) -> None:
    """Register a card so it is played automatically at the owner's turn start."""
    if not self._valid_player_id(player_id):
        return
    source_card = self._resolve_card_ref(
        player_id, params.get('card', {'ref': 'current_card'}), card
    )
    if source_card is None:
        source_card = card
    if source_card is None:
        return
    markers = set(getattr(source_card, 'instance_flags', set()) or set())
    if markers & {'ocean_no_auto', self.AUTO_PLAY_QUEUE_MARKER}:
        # A copy produced by the queue never registers itself again.
        return
    if bool(params.get('once_per_play', True)):
        try:
            if int(getattr(source_card, 'fission_hit', 0) or 0) > 0:
                # Fission replays the same play; only the first hit queues.
                return
        except Exception:
            pass
    ps = self.players[player_id]
    queue = _turn_start_queue_entries(self, ps, create=True)
    if bool(params.get('dedupe', False)):
        # 表格14 R170（魔法珍珠）：效果是"每个回合开始时自动对其打出1张"，
        # 不是"本局每打出过1次就多1张"。同一张牌的旧队列项先移除，只保留
        # 最新一次（目标也会跟着更新到最近一次选择）。
        source_def = str(getattr(source_card, 'def_id', '') or '')
        queue[:] = [
            existing for existing in queue
            if not (
                isinstance(existing, dict)
                and str(existing.get('def_id') or '') == source_def
            )
        ]
    max_entries = max(
        1,
        self._eval_int(
            player_id,
            params.get('max_entries', self.AUTO_PLAY_QUEUE_MAX_ENTRIES),
            card,
            self.AUTO_PLAY_QUEUE_MAX_ENTRIES,
        ),
    )
    if len(queue) >= max_entries:
        return
    target_spec = params.get('target', 'target')
    target_ref = None
    if _is_dynamic_turn_start_target(self, target_spec):
        target_id = -1
        target_ref = target_spec
    else:
        target_id = self._resolve_target(player_id, target_spec)
    source = str(params.get('source', 'snapshot') or 'snapshot').strip().lower()
    if source not in ('snapshot', 'instance'):
        source = 'snapshot'
    entry = {
        'def_id': str(getattr(source_card, 'def_id', '') or ''),
        'source': source,
        'target_id': int(target_id),
        'target_ref': target_ref,
        'swift_value': self._eval_int(player_id, params.get('swift_value', 0), card, 0),
        'magic_swift_value': self._eval_int(
            player_id, params.get('magic_swift_value', 0), card, 0
        ),
        'exile': bool(params.get('exile', False)),
        'each_turn': bool(params.get('each_turn', True)),
        'cost': str(params.get('cost', 'normal') or 'normal').strip().lower(),
        'marker': str(params.get('marker') or self.AUTO_PLAY_QUEUE_MARKER),
        'require_selectable': bool(params.get('require_selectable', True)),
        'allow_self': bool(params.get('allow_self', False)),
        'log': str(params.get('log') or ''),
        'no_auto': True,
    }
    if source == 'instance':
        entry['card_instance_id'] = int(getattr(source_card, 'instance_id', -1) or -1)
    else:
        entry['card'] = source_card.to_dict() if hasattr(source_card, 'to_dict') else None
    queue.append(entry)


def run_turn_start_auto_play(self: GameEngine, player_id: int) -> None:
    """Play every queued auto-play entry of ``player_id`` for this turn."""
    if not self._valid_player_id(player_id):
        return
    ps = self.players[player_id]
    entries = _turn_start_queue_entries(self, ps)
    if not isinstance(entries, list) or not entries:
        return
    for entry in list(entries):
        if not isinstance(entry, dict):
            _remove_turn_start_entry(entries, entry)
            continue
        if self.game_over or self.phase != 'action':
            break
        if bool(getattr(self, '_turn_boundary_active', False)) and not self._turn_boundary_claim(
            ('ocean_auto_card', int(player_id), id(entry))
        ):
            continue
        entry_def = str(entry.get('def_id') or '')
        entry_exile = bool(entry.get('exile', True))
        entry_each_turn = bool(entry.get('each_turn', True))
        target_id = _resolve_turn_start_auto_target(self, player_id, entry)
        if bool(entry.get('require_selectable', True)) and not self._target_can_be_selected(
            player_id,
            target_id,
            allow_self=bool(entry.get('allow_self', False)),
        ):
            if not entry_each_turn:
                _remove_turn_start_entry(entries, entry)
            continue
        uses_exiled_card = entry.get('card_instance_id') is not None
        if uses_exiled_card:
            try:
                instance_id = int(entry.get('card_instance_id', -1))
            except (TypeError, ValueError):
                instance_id = -1
            auto_card = next(
                (
                    candidate
                    for candidate in ps.exile
                    if int(getattr(candidate, 'instance_id', -1)) == instance_id
                ),
                None,
            )
        else:
            snapshot = entry.get('card')
            if not isinstance(snapshot, dict):
                snapshot = {'def_id': entry_def}
            auto_card = fresh_card_copy_from_dict(snapshot, entry_def)
            auto_card.swift_value = max(
                int(getattr(auto_card, 'swift_value', 0) or 0),
                max(0, int(entry.get('swift_value', 0) or 0)),
            )
            auto_card.magic_swift_value = max(
                int(getattr(auto_card, 'magic_swift_value', 0) or 0),
                max(0, int(entry.get('magic_swift_value', 0) or 0)),
            )
        if auto_card is None:
            if not entry_each_turn:
                _remove_turn_start_entry(entries, entry)
            continue
        marker = str(entry.get('marker') or self.AUTO_PLAY_QUEUE_MARKER)
        if marker:
            auto_card.instance_flags.add(marker)
        if entry_exile:
            # ``ocean_no_auto`` + the ``exile`` flag send the played copy
            # to the exile pile once the play finishes (legacy machinery),
            # and suppress a second registration from older card data.
            auto_card.instance_flags.add('ocean_no_auto')
            auto_card.instance_flags.add('exile')
        auto_card.disabled_flags.add('rebound')
        can_auto_play, _ = self.can_play_card(player_id, auto_card)
        if not can_auto_play:
            if not entry_each_turn:
                _remove_turn_start_entry(entries, entry)
            continue
        if uses_exiled_card:
            ps.exile.remove(auto_card)
        # Move the exact physical card directly to hand so a full hand does
        # not treat the automatic play as an overflow draw.
        ps.hand.append(auto_card)
        auto_choice = {'target_player_id': target_id, 'target_player': target_id, 'target_id': target_id}
        no_cost = str(entry.get('cost', 'normal') or 'normal').strip().lower() == 'free'
        with _automatic_play_context(self, player_id, no_cost=no_cost):
            try:
                result = dispatch_automatic_play(self, player_id, auto_card.instance_id, auto_choice, target_id=target_id)
            except Exception:
                if auto_card in ps.hand:
                    ps.hand.remove(auto_card)
                    if entry_exile:
                        self._put_card_in_exile(player_id, auto_card)
                raise
        needs_input = _play_needs_input(result)
        if auto_card in ps.hand and not needs_input:
            ps.hand.remove(auto_card)
            if entry_exile:
                self._put_card_in_exile(player_id, auto_card)
        if not entry_each_turn:
            _remove_turn_start_entry(entries, entry)
        if not result.get('success') and not needs_input:
            continue
        if _auto_play_waiting(self):
            break


def _random_auto_play_target(
    self: GameEngine, actor_id: int, top_card: CardInstance, flags: set[str], *, needs_target: bool,
) -> int:
    """Random legal target for a card that is played automatically.

    The card decides what it needs: ``wide_strike``/``self_only`` cards need
    no target, attack cards hit an enemy (plus the player itself when they
    carry ``self_target``) and every other card follows the ``allowed``
    value of its own target request.
    """
    if not needs_target or 'wide_strike' in flags or 'self_only' in flags:
        return -1
    from gtn.rules.declared_card_effects import forced_random_target

    if top_card.card_type == 'thorn':
        if hasattr(self, 'get_enemies'):
            candidate_ids = list(self.get_enemies(actor_id))
        else:
            candidate_ids = [pid for pid in range(len(self.players)) if pid != actor_id]
        if 'self_target' in flags:
            candidate_ids.append(actor_id)
        candidates = [
            tid for tid in dict.fromkeys(candidate_ids)
            if self._target_can_be_selected(actor_id, tid, allow_self='self_target' in flags)
        ]
        return forced_random_target(self, actor_id, candidates)
    request = self._get_choice_request(top_card)
    request_params = self._effect_params(request) if isinstance(request, dict) else {}
    allowed = str(request_params.get('allowed', 'any') or 'any').strip().lower()
    if allowed in ('self', 'owner'):
        candidate_ids = [actor_id]
    elif allowed in ('enemy', 'enemies', 'opponent', 'opponents'):
        candidate_ids = list(self.get_enemies(actor_id)) if hasattr(self, 'get_enemies') else [pid for pid in range(len(self.players)) if pid != actor_id]
    elif allowed in ('friendly', 'ally', 'allies'):
        candidate_ids = [pid for pid in range(len(self.players)) if self._same_timer_side(actor_id, pid)]
    else:
        candidate_ids = list(range(len(self.players)))
    candidates = [
        tid for tid in dict.fromkeys(candidate_ids)
        if self._target_can_be_selected(actor_id, tid, allow_self=True)
    ]
    return forced_random_target(self, actor_id, candidates)


def play_zone_top(self: GameEngine, player_id: int, params: dict, log: str | bool | None) -> None:
    """Make a player play the first selectable card of one of their zones.

    Used by equipment that forces another player to keep playing cards; the
    default parameters reproduce the void Kitty behaviour (deck top, free
    play, random legal target, card returned to its zone when it cannot be
    played).
    """
    if not self._valid_player_id(player_id):
        return
    require_turn_player = params.get('require_turn_player', 'self')
    if require_turn_player is not None:
        turn_player_id = (
            player_id
            if str(require_turn_player).strip().lower() in ('self', 'owner', 'source')
            else self._resolve_target(player_id, require_turn_player)
        )
        if int(getattr(self, 'current_player', -1)) != int(turn_player_id):
            return
        if getattr(self, '_turn_start_skipped_player_id', None) == turn_player_id:
            return
        owner = self.players[turn_player_id] if self._valid_player_id(turn_player_id) else None
        if owner is not None and (
            int(getattr(owner, 'skip_turn', 0) or 0) > 0
            or int(getattr(owner, 'forced_skip_turn', 0) or 0) > 0
        ):
            return
    actor_selector = params.get('actor', {'ref': 'equipment_target'})
    actor_id = self._resolve_target(player_id, actor_selector)
    if not self._valid_player_id(actor_id) or self.players[actor_id].health <= 0:
        return
    if bool(params.get('skip_when_actor_skipped', True)):
        actor = self.players[actor_id]
        if (
            int(getattr(actor, 'skip_turn', 0) or 0) > 0
            or int(getattr(actor, 'forced_skip_turn', 0) or 0) > 0
        ):
            return
    zone = str(params.get('zone', 'deck') or 'deck').strip().lower()
    actor_ps = self.players[actor_id]
    live_zone = {
        'deck': actor_ps.deck,
        'discard': actor_ps.discard,
        'exile': actor_ps.exile,
    }.get(zone, actor_ps.hand)
    card_index = -1
    for index, candidate in enumerate(list(live_zone)):
        if self._card_selectable_by_action(candidate):
            card_index = index
            break
    if card_index < 0:
        return
    top_card = live_zone[card_index]
    flags = self._effective_card_flags(top_card)
    target_id = -1
    if bool(params.get('random_target', True)):
        needs_target = top_card.card_type == 'thorn' or (
            'self_only' not in flags
            and (
                self._v2_play_requires_choice_target(top_card)
                or self._root_play_requires_owner_target(top_card)
            )
        )
        target_id = _random_auto_play_target(self, actor_id, top_card, flags, needs_target=needs_target)
        if needs_target and 'wide_strike' not in flags and 'self_only' not in flags and target_id < 0:
            return
    else:
        target_id = self._resolve_target(actor_id, params.get('target', 'target'))
    if top_card not in live_zone:
        return
    live_zone.remove(top_card)
    self.players[actor_id].add_to_hand(
        top_card,
        trigger_enter_hand=bool(params.get('enter_hand_trigger', False)),
    )
    card_name = top_card.name_cn
    self.log_msg(self._format_step_log(
        log or "小猫使{actor}自动打出{card}",
        target=self.pn(actor_id),
        source=self.pn(player_id),
        name=card_name,
        card=card_name,
        actor=self.pn(actor_id),
        count=1,
    ))
    auto_choice = {'_ally_approved': True}
    if target_id >= 0:
        auto_choice.update({'target_player_id': target_id, 'target_player': target_id, 'target_id': target_id})
    free_play = str(params.get('cost', 'free') or 'free').strip().lower() == 'free'
    with _automatic_play_context(
        self, actor_id, no_cost=free_play,
        out_of_turn=bool(params.get('out_of_turn', True)),
        resolve_choices=bool(params.get('auto_resolve_choices', True)),
    ):
        result = dispatch_automatic_play(self, actor_id, top_card.instance_id, auto_choice, target_id=target_id)
    failure_mode = str(params.get('on_failure', 'return') or 'return').strip().lower()
    pending_windows = result is not None and _play_needs_input(result)
    if (
        failure_mode != 'keep_hand'
        and not pending_windows
        and top_card in self.players[actor_id].hand
    ):
        # The play did not consume the card: put it back where it came from
        # so a forced play can never strand a card in the actor's hand.
        self.players[actor_id].hand.remove(top_card)
        index = min(max(0, card_index), len(live_zone))
        live_zone.insert(index, top_card)
