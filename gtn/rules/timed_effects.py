"""Register and resolve the delayed card effects shared by both PvP modes."""

from __future__ import annotations

import json
from collections import deque
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


_MAX_STORED_TIMERS = 200
_MAX_DUE_TIMERS = 512

_TARGET_PHASES = {
    'target_turn_start': 'normal',
    'turn_start': 'normal',
    'target_turn_start_after_status_clear': 'after_status_clear',
    'target_turn_start_after_draw': 'after_turn_start_draw',
    'target_turn_end': 'turn_end',
    'turn_end': 'turn_end',
}


def _owner_trigger_matches(
    self: GameEngine, trigger: str, owner_id: int, current_player: int, phase: str,
) -> bool:
    if trigger == 'owner_turn_end':
        return phase == 'turn_end' and current_player == owner_id
    if trigger == 'any_turn_end':
        return phase == 'turn_end'
    if phase != 'normal':
        return False
    if trigger == 'owner_turn_start':
        return current_player == owner_id
    if trigger == 'friendly_turn_start':
        return self._same_timer_side(owner_id, current_player)
    if trigger == 'enemy_turn_start':
        return self._opposite_timer_side(owner_id, current_player)
    if trigger == 'any_turn_start':
        return True
    return False


def timer_targets(self: GameEngine, player_id: int, target: object) -> list[int]:
    if target in ('global', 'team'):
        return [player_id]
    try:
        ids = self._resolve_targets(player_id, target)
    except Exception:
        ids = [player_id]
    ids = [int(pid) for pid in ids if isinstance(pid, int) and 0 <= pid < len(self.players)]
    return ids or [player_id]


def _clone_timer_effects(effects: list) -> list:
    try:
        return json.loads(json.dumps(effects or [], ensure_ascii=False))
    except Exception:
        return list(effects or [])


def register_timed_effect(
    self: GameEngine, owner_id: int, target_id: int, trigger: str, duration: int,
    effects: list, card: CardInstance | None = None, condition: object = None,
) -> None:
    if duration <= 0 or not effects:
        return
    if not hasattr(self, 'timed_effects') or not isinstance(self.timed_effects, list):
        self.timed_effects = []
    timer_serial = int(getattr(self, '_timed_effect_serial', 0) or 0) + 1
    self._timed_effect_serial = timer_serial
    entry = {
        '_timer_id': timer_serial,
        'owner_id': owner_id,
        'target_id': target_id,
        'trigger': trigger or 'target_turn_start',
        'remaining': max(1, min(int(duration), 999)),
        'effects': _clone_timer_effects(effects),
    }
    if condition is not None:
        cloned_condition = _clone_timer_effects([condition])
        entry['condition'] = cloned_condition[0] if cloned_condition else condition
    if card is not None and getattr(card, 'instance_id', None) is not None:
        entry['card_instance_id'] = card.instance_id
    self.timed_effects.append(entry)
    if len(self.timed_effects) > _MAX_STORED_TIMERS:
        self.timed_effects = self.timed_effects[-_MAX_STORED_TIMERS:]


def run_timed_effects_for_turn(self: GameEngine, current_player: int, phase: str = 'normal') -> None:
    """Process due timers in order, including new registrations in the same pass."""
    if not getattr(self, 'timed_effects', None):
        return
    pending = deque(self.timed_effects)
    self.timed_effects = []
    kept = []
    processed_count = 0
    while pending and processed_count < _MAX_DUE_TIMERS:
        entry = pending.popleft()
        if not isinstance(entry, dict):
            continue
        trigger = str(entry.get('trigger') or 'target_turn_start')
        owner_id = int(entry.get('owner_id', current_player))
        target_id = int(entry.get('target_id', owner_id))
        target_phase = _TARGET_PHASES.get(trigger)
        if target_phase is not None:
            due = phase == target_phase and current_player == target_id
        else:
            due = _owner_trigger_matches(self, trigger, owner_id, current_player, phase)
        if not due:
            kept.append(entry)
            continue
        timer_id = entry.get('_timer_id')
        if timer_id is None:
            timer_id = int(getattr(self, '_timed_effect_serial', 0) or 0) + 1
            self._timed_effect_serial = timer_id
            entry['_timer_id'] = timer_id
        if bool(getattr(self, '_turn_boundary_active', False)):
            key = ('timed_effect', str(phase or ''), int(current_player), int(timer_id))
            if not self._turn_boundary_claim(key):
                kept.append(entry)
                continue
        remaining = int(entry.get('remaining', 0))
        card_instance_id = entry.get('card_instance_id')
        timer_card = self._find_card_by_instance_id(card_instance_id) if card_instance_id is not None else None
        timer_context = {
            'event': 'timed_effect',
            'source_id': owner_id,
            'target_id': target_id,
            'timer_current_player': current_player,
            'timer_remaining': remaining,
        }
        condition = entry.get('condition')
        condition_holds = True
        if condition is not None:
            condition_holds = self._loop_iteration_allows(owner_id, timer_card, condition, timer_context)
        if condition_holds:
            self._run_effect_list(
                owner_id,
                timer_card,
                entry.get('effects', []),
                None,
                timer_context,
            )
        entry['remaining'] = remaining - 1
        if entry['remaining'] > 0:
            kept.append(entry)
        processed_count += 1
        if self.timed_effects:
            pending.extend(self.timed_effects)
            self.timed_effects = []
    if pending:
        kept.extend(pending)
    if self.timed_effects:
        kept.extend(self.timed_effects)
    self.timed_effects = kept[-_MAX_STORED_TIMERS:]
