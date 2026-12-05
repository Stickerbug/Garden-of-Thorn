"""Dispatch scheduled effects at a player's future rule events."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

from mod_spec_v2 import SCHEDULE_EVENTS, SCHEDULE_MAX_OCCURRENCES, TURN_SCHEDULE_EVENTS

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


_MAX_PENDING = 200
PLAYER_VARS_RESET_ON_TURN_START = '_turn_reset_vars'


def reset_turn_player_vars(player) -> None:
    for name in player.custom_vars.pop(PLAYER_VARS_RESET_ON_TURN_START, ()):
        player.custom_vars.pop(name, None)


def begin_turn_event(self: GameEngine, player_id: int, phase: str = 'normal') -> None:
    self._turn_boundary_claim(('schedule_started', TURN_SCHEDULE_EVENTS[phase], player_id))


def register_timed_effect(
    self: GameEngine, owner_id: int, target_id: int, event: str, repeat: int,
    effects: list, card: CardInstance | None = None, condition: object = None,
    *, after: int = 1, skip_play: int | None = None,
) -> None:
    if event not in SCHEDULE_EVENTS or not all(1 <= n <= SCHEDULE_MAX_OCCURRENCES for n in (after, repeat)):
        raise ValueError(f'无效的定时规则: {event!r}, after={after}, repeat={repeat}')
    if len(self.timed_effects) >= _MAX_PENDING:
        raise ValueError('定时规则数量超出上限')
    self._timed_effect_serial += 1
    entry = {
        '_timer_id': self._timed_effect_serial,
        'owner_id': owner_id,
        'target_id': target_id,
        'trigger': event,
        'wait': after,
        'remaining': repeat,
        'effects': deepcopy(effects),
        'condition': deepcopy(condition),
        'card_instance_id': getattr(card, 'instance_id', None),
    }
    if ('schedule_started', event, target_id) in self._turn_boundary_processed_sources:
        entry['skip_boundary'] = self._turn_boundary_id
    if skip_play is not None:
        entry['skip_play'] = skip_play
    self.timed_effects.append(entry)


def schedule_effect(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, choice: dict | None, context: dict | None,
) -> None:
    targets = self._step_target_ids(player_id, card, params, context, op='schedule')
    if len(self.timed_effects) + len(targets) > _MAX_PENDING:
        raise ValueError('定时规则数量超出上限')
    after = self._eval_int(player_id, params.get('after', 1), card)
    repeat = self._eval_int(player_id, params.get('repeat', 1), card)
    event = params['event']
    # on_play runs before this same card dispatches its completed play event.
    skip_play = None
    if card and event == 'card_played' and (context or {}).get('current_event') == 'on_play':
        skip_play = card.instance_id
    for target in targets:
        self._register_timed_effect(
            player_id, target, event, repeat, params['body'], card,
            condition=params.get('when'), after=after, skip_play=skip_play if target == player_id else None,
        )


def run_timed_effects_for_turn(self: GameEngine, current_player: int, phase: str = 'normal') -> None:
    event = TURN_SCHEDULE_EVENTS[phase]
    self._begin_timed_turn_event(current_player, phase)
    if self._turn_boundary_claim(('schedule_dispatched', event, current_player)):
        boundary = self._turn_boundary_id if self._turn_boundary_active else None
        run_scheduled_event(self, current_player, event, boundary=boundary)


def run_scheduled_event(
    engine: GameEngine, player_id: int, event: str,
    *, boundary: int | None = None, event_card: CardInstance | None = None,
) -> None:
    if not engine.timed_effects:
        return
    # Fix the ready set before running any body. Scheduling during a body waits
    # for a later occurrence even if turn-start settlement re-enters this phase.
    event_card_id = getattr(event_card, 'instance_id', None)
    ready = []
    kept = []
    for entry in engine.timed_effects:
        if (
            entry['trigger'] != event or entry['target_id'] != player_id
            or boundary is not None and entry.get('skip_boundary') == boundary
        ):
            kept.append(entry)
            continue
        if event_card_id is not None and event_card_id == entry.get('skip_play'):
            del entry['skip_play']
            kept.append(entry)
            continue
        entry['wait'] = max(0, entry['wait'] - 1)
        if entry['wait']:
            kept.append(entry)
            continue
        entry['remaining'] -= 1
        ready.append(entry)
        if entry['remaining']:
            kept.append(entry)
    engine.timed_effects = kept
    for entry in ready:
        engine._consume_action_work()
        source = entry['owner_id']
        card = engine._find_card_by_instance_id(entry['card_instance_id'])
        context = {
            'event': event, 'source_id': source, 'target_id': player_id,
            'timer_current_player': player_id, 'timer_remaining': entry['remaining'] + 1,
            'event_card_instance_id': event_card_id,
        }
        condition = entry['condition']
        if condition is None or engine._loop_iteration_allows(source, card, condition, context):
            engine._run_effect_list(source, card, entry['effects'], None, context)
