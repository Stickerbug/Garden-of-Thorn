"""Resolve declared defenses between incoming damage and health loss."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gtn.rules.runtime_inputs import card_event_declaration
from mod_runtime_v2 import event_condition_allows, run_v2_event
from mod_spec_v2 import DAMAGE_PRE_EVENT

if TYPE_CHECKING:
    from game_engine import GameEngine


def _run_card_defenses(
    engine: GameEngine, base: dict, damage: int, zone: str, stage: str, used_groups: set[str],
) -> int:
    if damage <= 0:
        return damage
    target = base['target_id']
    if zone == 'equipment':
        sources = (
            (owner, equipment.card_instance, equipment)
            for owner, equipment in engine._iter_equipment_targeting_player(target)
        )
    else:
        sources = ((target, card, None) for card in engine.players[target].hand)
    candidates = []
    for owner, card, equipment in sources:
        event = card_event_declaration(card.card_def, DAMAGE_PRE_EVENT)
        if event and event.get('zone') == zone and event.get('stage', 'after_status') == stage:
            candidates.append((owner, card, equipment, event))
    if not candidates:
        return damage

    active = getattr(engine, '_active_damage_defenses', None)
    if active is None:
        active = engine._active_damage_defenses = set()
    for owner, card, equipment, event in sorted(candidates, key=lambda row: row[3].get('priority', 0)):
        if damage <= 0:
            break
        key, group = card.instance_id, event.get('group')
        if key in active or group in used_groups:
            continue
        if equipment is None:
            if card not in engine.players[owner].hand:
                continue
        elif (equipment not in engine.players[owner].equipment
              or not engine._non_stack_equipment_is_active(equipment)
              or engine._equipment_effect_target_id(equipment, owner) != target):
            continue
        context = {**base, 'card': card, 'event_value': damage, 'vars': {**base['vars'], 'event_value': damage}}
        if equipment is not None:
            context.update(current_equipment=equipment, selected_equipment_owner_id=owner,
                           selected_equipment_instance_id=card.instance_id)
        if not event_condition_allows(engine, context, event):
            continue
        if group:
            used_groups.add(group)
        active.add(key)
        try:
            result = run_v2_event(engine, context, event)
        finally:
            active.remove(key)
        if result.get('needs_v2_ui'):
            engine._log_mod_runtime_error(
                DAMAGE_PRE_EVENT, ValueError('damage modifiers cannot wait for a choice'), target, card,
            )
        else:
            damage = engine._coerce_v2_damage_value(context['event_value'], damage)
    return damage


def apply_damage_modifiers(
    engine: GameEngine, target_id: int, damage: int, source_id: int | None, source: str, damage_type: str,
    *, damage_tag: str = '', reason: str = '',
) -> int:
    if damage <= 0 or not engine._valid_player_id(target_id):
        return max(0, int(damage or 0))
    base = {
        'source_player': target_id, 'target_player': target_id, 'target_player_explicit': True,
        'source_id': source_id, 'target_id': target_id, 'damage_source': source_id,
        'room': getattr(engine, 'room', None), 'loadout': getattr(engine, 'v2_loadout', None),
        'current_event': DAMAGE_PRE_EVENT,
        # The enclosing damage step publishes the final player stat changes.
        '_defer_stat_events': True,
        'vars': {'damage_type': damage_type, 'damage_tag': damage_tag, 'damage_reason': reason, 'source_label': source},
    }
    used_groups: set[str] = set()
    damage = _run_card_defenses(engine, base, damage, 'equipment', 'before_status', used_groups)
    damage = engine._run_declared_damage_pre(target_id, damage, source_id, source, damage_type, damage_tag, reason)
    damage = _run_card_defenses(engine, base, damage, 'equipment', 'after_status', used_groups)
    return _run_card_defenses(engine, base, damage, 'hand', 'after_status', used_groups)
