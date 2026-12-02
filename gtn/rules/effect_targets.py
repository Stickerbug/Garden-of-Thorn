"""Target selectors shared by the native 1v1 and 2v2 effect paths."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine
    from game_engine_2v2 import GameEngine2v2


IMPLICIT_EVENT_TARGET = 1
CHOSEN_EVENT_TARGET = 2
_ALL_EVENT_TARGET_TYPES = IMPLICIT_EVENT_TARGET | CHOSEN_EVENT_TARGET


def event_target_references(value: Any, *, stop_after_first: bool = False) -> int:
    """Read which target selectors occur in a card's effect tree."""
    return _scan_target_references(value, 0, True, stop_after_first)


def _scan_target_references(
    value: Any, depth: int, include_implicit: bool, stop_after_first: bool,
) -> int:
    if depth > 20:
        return 0
    if isinstance(value, str):
        if value in ('choice_target', 'chosen_target', 'selected_target'):
            return CHOSEN_EVENT_TARGET
        if include_implicit and value in ('target', 'event_target'):
            return IMPLICIT_EVENT_TARGET
        return 0

    references = 0
    if isinstance(value, dict):
        for key, child in value.items():
            # A request's type and a step's name are not implicit target selectors.
            child_include_implicit = include_implicit and key not in ('op', 'type')
            references |= _scan_target_references(child, depth + 1, child_include_implicit, stop_after_first)
            if references and (stop_after_first or references == _ALL_EVENT_TARGET_TYPES):
                break
    elif isinstance(value, (list, tuple)):
        for child in value:
            references |= _scan_target_references(child, depth + 1, include_implicit, stop_after_first)
            if references and (stop_after_first or references == _ALL_EVENT_TARGET_TYPES):
                break
    return references


def resolve_bound_target(
    engine: GameEngine, player_id: int, selector: Any,
) -> int | list[int] | None:
    """Resolve selectors bound to a play, equipment, card, or effect value."""
    if not isinstance(selector, (str, dict)):
        return None
    ref = engine._selector_ref(selector)
    if ref in engine.BOUNCE_SELECTOR_REFS:
        return engine._resolve_bounce_sequence(player_id, selector)
    if engine._is_random_selectable_selector(selector):
        return engine._random_selectable_target(player_id, selector if isinstance(selector, dict) else {})
    if ref in engine.LOWEST_HEALTH_ENEMY_SELECTORS:
        return engine._jurassic_lowest_selectable_enemy(player_id)
    if ref in engine.EQUIPMENT_TARGET_SELECTORS:
        return engine._resolve_equipment_target_selector(player_id, selector)
    if ref in engine.EQUIPMENT_OWNER_SELECTORS:
        return engine._resolve_equipment_owner_selector(player_id)
    if ref in engine.TEAM_MEMBERS_SELECTORS:
        return engine._resolve_team_members_selector(player_id, selector)
    if not isinstance(selector, dict):
        return None
    context_target = engine._resolve_context_var_target(selector)
    if context_target is not None:
        return context_target
    raw_player = engine._resolve_raw_player_selector(selector)
    if raw_player is not None:
        return raw_player
    if selector.get('ref') == 'card_owner':
        card = engine._resolve_card_ref(player_id, selector.get('card'), None)
        owner_id, _, _ = engine._find_card_location(card)
        return player_id if owner_id is None else owner_id
    return None


def recorded_play_targets(engine: GameEngine, context: Any) -> list[int]:
    """Read the chosen seats in recorded order, ignoring invalid or repeated IDs."""
    wide = context.get('wide_strike_targets') if isinstance(context, dict) else None
    if not isinstance(wide, list):
        return []
    targets = []
    for raw_target in wide:
        try:
            target_id = int(raw_target)
        except (TypeError, ValueError):
            continue
        if engine._valid_player_id(target_id) and target_id not in targets:
            targets.append(target_id)
    return targets


def _resolution_targets_for_actor(engine: GameEngine, player_id: int) -> dict | None:
    snapshot = getattr(engine, '_card_resolution_target_snapshot', None)
    if (
        isinstance(snapshot, dict)
        and int(getattr(engine, '_card_resolution_depth', 0) or 0) > 0
        and snapshot.get('player_id') == player_id
    ):
        return snapshot
    return None


def is_locked_team_target(engine: GameEngine2v2, player_id: int, target_id: int) -> bool:
    snapshot = _resolution_targets_for_actor(engine, player_id)
    return bool(
        snapshot is not None and snapshot.get('selected_target') == target_id
        and engine._is_valid_player_id(target_id)
    )


def wide_strike_target_ids(
    engine: GameEngine, player_id: int, card: CardInstance | None, *, effective_flags: set[str] | None = None,
) -> list[int]:
    """Read a committed spread or select its seats in their original order."""
    num_players = len(getattr(engine, 'players', ()) or ())
    snapshot = _resolution_targets_for_actor(engine, player_id)
    locked_target = None
    if snapshot is not None:
        targets = snapshot.get('wide_targets')
        if isinstance(targets, list) and snapshot.get('card_instance_id') == getattr(card, 'instance_id', None):
            return [int(target_id) for target_id in targets if isinstance(target_id, int) and 0 <= target_id < num_players]
        if engine.KEEP_SELECTED_TARGET_DURING_RESOLUTION:
            locked_target = snapshot.get('selected_target')

    if effective_flags is None:
        effective_flags = engine._effective_card_flags(card)
    allow_self = 'self_target' in effective_flags
    return [
        target_id for target_id in range(num_players)
        if (target_id != player_id or allow_self)
        and (
            (target_id == locked_target and engine._is_valid_player_id(target_id))
            or engine._target_can_be_selected(player_id, target_id, allow_self=allow_self)
        )
    ]


def resolve_group_targets(engine: GameEngine, player_id: int, selector: str) -> list[int] | None:
    if selector in ('all_players', 'all'):
        return list(range(len(engine.players)))
    if selector in ('all_others', 'all_except_self', 'everyone_else'):
        return [
            target_id for target_id in range(len(engine.players))
            if engine._target_can_be_selected(player_id, target_id, allow_self=False)
        ]
    if selector in ('all_selectable', 'all_targets', 'every_selectable'):
        return [
            target_id for target_id in range(len(engine.players))
            if engine._target_can_be_selected(player_id, target_id, allow_self=True)
        ]
    if selector in ('play_targets', 'action_targets', 'chosen_targets', 'target_players'):
        recorded = recorded_play_targets(engine, getattr(engine, '_active_effect_context', None))
        if recorded:
            return recorded
        target_id = engine._resolve_target(player_id, 'target')
        return [target_id] if engine._valid_player_id(target_id) else []
    if selector == 'all_friendlies':
        # Team membership survives elimination. Only selectable groups filter it.
        return [
            target_id for target_id in range(len(engine.players))
            if engine._same_timer_side(player_id, target_id)
        ]
    return None
