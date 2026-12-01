"""Target selectors shared by the native 1v1 and 2v2 effect paths."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from game_engine import GameEngine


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
