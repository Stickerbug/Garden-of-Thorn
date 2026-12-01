"""Queue and settle follow-up plays while preserving each response window."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Optional

from cards import CARD_DEFS, CardInstance
from gtn.rules.game_engine_state import fresh_card_copy_from_dict

if TYPE_CHECKING:
    from game_engine import GameEngine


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
            previous_auto_actor = getattr(self, '_allow_out_of_turn_auto_play_for', None)
            previous_auto_choice = getattr(self, '_auto_resolve_choices_for', None)
            previous_no_cost = getattr(self, '_auto_play_no_cost_for', None)
            self._allow_out_of_turn_auto_play_for = player_id
            self._auto_resolve_choices_for = player_id
            self._auto_play_no_cost_for = player_id if entry.get('no_cost') else previous_no_cost
            try:
                if hasattr(self, 'num_players'):
                    target_id = self._choice_target_from_choice(entry.get('choice'), -1)
                    result = self.play_card(player_id, card.instance_id, target_player_id=target_id, choice=entry.get('choice'))
                else:
                    result = self.play_card(player_id, card.instance_id, entry.get('choice'))
            finally:
                self._allow_out_of_turn_auto_play_for = previous_auto_actor
                self._auto_resolve_choices_for = previous_auto_choice
                self._auto_play_no_cost_for = previous_no_cost
            if isinstance(result, dict) and (
                result.get('needs_response') or result.get('needs_choice') or result.get('needs_v2_ui')
            ):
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
