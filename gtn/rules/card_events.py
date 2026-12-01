"""Dispatch battle card listeners and V2 damage hooks."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from cards import CardInstance
from gtn.rules.damage_types import (
    DAMAGE_TAG_BATTERY, DAMAGE_TAG_FIRE, DAMAGE_TAG_POISON, DAMAGE_TYPE_MAGIC, DAMAGE_TYPE_PHYSICAL,
    damage_type_tag, infer_damage_type,
)

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance


_MISSING = object()
_PACKAGE_HOOK_NAMES = {
    'resource_spent': 'on_resource_spent',
    'player_stat_changed': 'on_player_stat_changed',
    'equipment_triggered': 'on_equipment_trigger',
    'equipment_destroyed': 'on_equipment_destroy',
}


def _listener_roster(engine: GameEngine) -> list[tuple[int, CardInstance]]:
    roster = []
    seen = set()
    for owner_id, player in enumerate(engine.players):
        for equipment in player.equipment:
            if not engine._non_stack_equipment_is_active(equipment):
                continue
            card = getattr(equipment, 'card_instance', None)
            instance_id = getattr(card, 'instance_id', None)
            if card is not None and instance_id not in seen:
                roster.append((owner_id, card))
                seen.add(instance_id)
        for card in player.hand:
            instance_id = getattr(card, 'instance_id', None)
            if card is not None and instance_id not in seen:
                roster.append((owner_id, card))
                seen.add(instance_id)
    return roster


def _event_cost(card: CardInstance | None, paid_attr: str, cost_attr: str) -> int:
    if card is None:
        return 0
    paid = getattr(card, paid_attr, _MISSING)
    value = getattr(card, cost_attr, 0) if paid is _MISSING else paid
    return int(value or 0)


def _listener_context(
    source_id: int, target_id: int, event_card: CardInstance | None, equipment: EquipmentInstance | None,
    equipment_owner_id: int | None, choice: dict | None, extra_context: dict | None,
) -> dict:
    card_type = getattr(event_card, 'card_type', _MISSING)
    if card_type is _MISSING:
        card_type = getattr(getattr(event_card, 'card_def', None), 'card_type', '')
    context = {
        'source_id': source_id,
        'target_id': target_id,
        'event_card': event_card,
        'event_choice': dict(choice) if isinstance(choice, dict) else {},
        'event_card_instance_id': getattr(event_card, 'instance_id', None),
        'event_card_def_id': getattr(event_card, 'def_id', ''),
        'event_card_type': card_type,
        'event_card_cost_e': _event_cost(event_card, '_paid_e_this_play', 'cost_e'),
        'event_card_cost_m': _event_cost(event_card, '_paid_m_this_play', 'cost_m'),
    }
    if equipment is not None:
        context['selected_equipment_instance_id'] = getattr(getattr(equipment, 'card_instance', None), 'instance_id', None)
        context['selected_equipment_owner_id'] = source_id if equipment_owner_id is None else equipment_owner_id
    if isinstance(extra_context, dict):
        context.update(extra_context)
    return context


def dispatch_card_event(
    engine: GameEngine, event_name: str, source_id: int, event_card: CardInstance | None = None,
    target_id: int | None = None, equipment: EquipmentInstance | None = None,
    equipment_owner_id: int | None = None, choice: dict | None = None, extra_context: dict | None = None,
) -> None:
    engine._consume_action_work()
    try:
        card_user_id = int(source_id)
    except (TypeError, ValueError):
        card_user_id = -1
    card_used = event_name == 'card_used' and event_card is not None
    default_target = source_id if target_id is None else target_id
    if card_used:
        if 0 <= card_user_id < len(engine.players):
            player = engine.players[card_user_id]
            player.achievement_total_card_plays = max(0, int(getattr(player, 'achievement_total_card_plays', 0) or 0)) + 1
        used_target = extra_context.get('target_id', default_target) if isinstance(extra_context, dict) else default_target

    event_card_id = getattr(event_card, 'instance_id', None)
    context = None
    last_without_event = None
    for owner_id, card in _listener_roster(engine):
        engine._consume_action_work(2)
        if getattr(card, 'instance_id', None) == event_card_id:
            continue
        definition = card.card_def
        if definition is last_without_event:
            continue
        if not engine._has_card_event(definition, event_name):
            last_without_event = definition
            continue
        # Re-evaluate declarations after a callback can alter the live cards.
        last_without_event = None
        if context is None:
            context = _listener_context(
                source_id, default_target, event_card, equipment, equipment_owner_id, choice, extra_context,
            )
        listener_context = dict(context)
        listener_equipment = engine._find_equipment_for_card(owner_id, card)
        if listener_equipment is not None:
            listener_context['selected_equipment_instance_id'] = listener_equipment.card_instance.instance_id
            listener_context['selected_equipment_owner_id'] = owner_id
        engine._run_card_event(owner_id, card, event_name, choice, listener_context)

    if card_used:
        # Older saves can still carry arctic_snowballs registrations.
        engine._arctic_trigger_snowballs_after_play(card_user_id, event_card)
        engine._run_play_listeners(card_user_id, event_card)
        engine._bio_after_card_used(card_user_id, event_card, int(used_target), choice)
        from gtn.rules.formal_logic_runtime import finalize_card_used
        finalize_card_used(engine, card_user_id, event_card)
    elif event_name == 'equipment_triggered' and event_card is not None:
        from gtn.rules.formal_logic_runtime import on_equipment_triggered
        on_equipment_triggered(engine, card_user_id, event_card)

    hook_name = _PACKAGE_HOOK_NAMES.get(event_name)
    if hook_name is not None:
        engine._run_card_event_package_hook(hook_name, event_card, source_id, target_id, extra_context)


def dispatch_zone_owner_events(
    engine: GameEngine, player_id: int, zone_events: Iterable[tuple[str, str]],
) -> None:
    if not (0 <= player_id < len(engine.players)):
        return
    player = engine.players[player_id]
    for zone_name, event in zone_events:
        zone = getattr(player, zone_name, [])
        for card in list(zone):
            # An earlier listener can move cards out of this snapshot's zone.
            if engine._has_card_event(card.card_def, event) and card in zone:
                engine._run_card_event(player_id, card, event, None,
                                       {'source_id': player_id, 'target_id': player_id, 'zone': zone_name})


def _turn_boundary_processed_count(engine: GameEngine) -> int:
    processed = getattr(engine, '_turn_boundary_processed_sources', None)
    return len(processed) if isinstance(processed, set) else 0


def drain_turn_boundary_sources(
    engine: GameEngine, player_id: int, dispatch: Callable[[GameEngine, int], None],
) -> None:
    """Let newly eligible events run in the same boundary, within the existing pass limit."""
    if not getattr(engine, '_turn_boundary_active', False):
        return
    for _ in range(64):
        before = _turn_boundary_processed_count(engine)
        dispatch(engine, player_id)
        if engine.game_over or engine.pending_choice is not None or getattr(engine, 'pending_v2_ui', None):
            return
        if _turn_boundary_processed_count(engine) <= before:
            return


# Keep the ordered legacy probes, including the repeated fire tag.
_V2_DAMAGE_TAG_SUFFIX = (DAMAGE_TAG_FIRE, DAMAGE_TAG_FIRE, DAMAGE_TAG_POISON, DAMAGE_TAG_BATTERY)


def v2_active_damage_card(engine: GameEngine) -> CardInstance | None:
    card = getattr(engine, '_active_v2_card', None)
    if isinstance(card, CardInstance):
        return card
    context = getattr(engine, '_active_effect_context', None)
    if isinstance(context, dict):
        for key in ('event_card', 'used_card', 'trigger_card', 'card'):
            value = context.get(key)
            if isinstance(value, CardInstance):
                return value
    return None


def v2_damage_tags(
    engine: GameEngine, damage_kind: str, damage_tag: str, source: str = '',
    damage_type: str = DAMAGE_TYPE_PHYSICAL,
) -> list[str]:
    tags = []
    type_tag = damage_type_tag(damage_type)
    for value in (type_tag, damage_tag, damage_kind):
        text = str(value or '').strip()
        if text and text not in tags:
            tags.append(text)
    source_text = str(source or '')
    source_tag = None
    if '灼' in source_text:
        source_tag = DAMAGE_TAG_FIRE
    elif '毒' in source_text:
        source_tag = DAMAGE_TAG_POISON
    elif '电池' in source_text or '電池' in source_text:
        source_tag = DAMAGE_TAG_BATTERY
    for tag in _V2_DAMAGE_TAG_SUFFIX:
        if tag not in tags:
            tags.append(tag)
    if source_tag is not None and source_tag not in tags:
        tags.append(source_tag)
    return tags


def v2_damage_context(
    engine: GameEngine, target_id: int, amount: int, source_id: int | None = None, *,
    damage_kind: str = 'attack', damage_tag: str = 'gtn:physical', source: str = '',
    is_battery: bool = False, is_precision: bool = False,
    card: CardInstance | None = None, damage_type: str | None = None,
) -> dict:
    if card is None:
        card = engine._v2_active_damage_card()
    source_player = source_id if isinstance(source_id, int) and 0 <= source_id < len(engine.players) else target_id
    resolved_damage_type = infer_damage_type(source, damage_kind, damage_tag, damage_type)
    tags = engine._v2_damage_tags(damage_kind, damage_tag, source, resolved_damage_type)
    primary_tag = str(damage_tag or '').strip() or (tags[0] if tags else '')
    room = getattr(engine, 'room', None)
    loadout = getattr(engine, 'v2_loadout', None)
    variables = {
        'amount': amount,
        'original_amount': amount,
        'damage_kind': damage_kind,
        'damage_type': resolved_damage_type,
        'damage_tag': primary_tag,
        'damage_tags': tags,
        'source': source,
        'is_battery': bool(is_battery),
        'is_precision': bool(is_precision),
    }
    action = variables.copy()
    # Custom arguments are coerced separately for each map.
    if type(is_battery) is not bool:
        action['is_battery'] = bool(is_battery)
    if type(is_precision) is not bool:
        action['is_precision'] = bool(is_precision)
    return {
        'source_player': source_player,
        'target_player': target_id,
        'card': card,
        'room': room,
        'loadout': loadout,
        'vars': variables,
        'last_damage': 0,
        'current_event': 'damage',
        'current_action': action,
    }


def coerce_v2_damage_value(engine: GameEngine, value: object, fallback: int) -> int:
    try:
        return max(0, int(math.floor(float(value))))
    except Exception:
        try:
            return max(0, int(fallback))
        except Exception:
            return 0


def run_v2_damage_modifiers(
    engine: GameEngine, context: dict, amount: int, *, resume_at_modify_damage: bool = False,
) -> int:
    action = context.get('current_action', {}) if isinstance(context, dict) else {}
    vars_dict = context.get('vars', {}) if isinstance(context, dict) else {}
    damage_type = action.get('damage_type') or vars_dict.get('damage_type')
    if infer_damage_type(damage_type=damage_type) == DAMAGE_TYPE_MAGIC:
        return max(0, int(amount or 0))
    if not getattr(engine, 'v2_event_hooks', None):
        return max(0, int(amount or 0))
    context.setdefault('vars', {})
    context.setdefault('current_action', {})
    hook_names = ('modify_damage',) if resume_at_modify_damage else ('before_damage', 'modify_damage')
    for hook_name in hook_names:
        context['current_event'] = hook_name
        context['vars']['amount'] = amount
        context['vars']['event_value'] = amount
        context['current_action']['amount'] = amount
        value = engine._run_v2_event_hooks(hook_name, context, amount)
        amount = engine._coerce_v2_damage_value(value, amount)
        if getattr(engine, 'pending_v2_ui', None):
            break
    return max(0, int(amount or 0))


def run_v2_after_damage_hooks(engine: GameEngine, context: dict, dealt: int) -> None:
    if not getattr(engine, 'v2_event_hooks', None):
        return
    context.setdefault('vars', {})
    context.setdefault('current_action', {})
    context['last_damage'] = dealt
    context['vars']['dealt'] = dealt
    context['vars']['actual_damage'] = dealt
    context['vars']['event_value'] = dealt
    context['current_action']['dealt'] = dealt
    context['current_action']['actual_damage'] = dealt
    context['current_event'] = 'after_damage'
    engine._run_v2_event_hooks('after_damage', context, dealt)
