"""Validate and settle a manually activated equipment effect."""

from __future__ import annotations

from typing import Any, NamedTuple, TYPE_CHECKING

from gtn.rules.runtime_inputs import equipment_trigger_parameters, equipment_trigger_ready_turns

if TYPE_CHECKING:
    from cards import CardDef
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance


class EquipmentTriggerPlan(NamedTuple):
    equipment: EquipmentInstance
    target_id: int
    cost_e: int
    cost_m: int
    has_trigger: bool


def _uses_event_target(value: Any) -> bool:
    if isinstance(value, str):
        return value in ('event_target', 'target', 'choice_target', 'selected_target', 'chosen_target')
    if isinstance(value, list):
        return any(_uses_event_target(item) for item in value)
    if isinstance(value, dict):
        # Instruction names and request kinds are not target selectors.
        return any(_uses_event_target(item) for key, item in value.items() if key not in ('op', 'type'))
    return False


def _chosen_trigger_forbids_self(definition: CardDef) -> bool:
    if 'self_only' in getattr(definition, 'flags', set()):
        return False
    resource = getattr(definition, 'v2_resource', None) or {}
    if isinstance(resource, dict) and resource.get('trigger_allow_self'):
        return False
    events = getattr(definition, 'v2_events', None) or {}
    return _uses_event_target(events.get('on_equipment_trigger'))


def _max_trigger_uses(params: dict) -> int:
    value = params.get('max_uses_per_turn', params.get('max_uses', 0))
    try:
        return max(0, int(value or 0))
    except Exception:
        return 0


def plan_equipment_trigger(
    engine: GameEngine, player_id: int, equipment_instance_id: int, requested_target: int,
) -> tuple[EquipmentTriggerPlan | None, str]:
    """Resolve the same legal target and costs for previews and execution."""
    owner = engine.players[player_id]
    equipment = owner.find_equipment(equipment_instance_id)
    if equipment is None:
        return None, '装备不存在'
    if not engine._equipment_runtime_active(equipment):
        return None, '装备处于尘封状态'
    definition = equipment.card_def
    has_trigger = engine._has_card_event(definition, 'equipment_trigger')
    if definition.trigger_cost_e < 0 and not has_trigger:
        return None, '该装备没有触发效果'
    params = equipment_trigger_parameters(definition)
    if equipment.turns_equipped < equipment_trigger_ready_turns(params):
        return None, '装备需要装备一回合后才能触发'

    cost_e = max(0, int(definition.trigger_cost_e or 0))
    resource = getattr(definition, 'v2_resource', None) or {}
    cost_m = max(0, int(getattr(definition, 'trigger_cost_m', 0) or resource.get('trigger_cost_m', 0) or 0))
    if cost_e > owner.elixir:
        return None, '能量不足'
    if cost_m > owner.magic:
        return None, '魔力不足'
    max_uses = _max_trigger_uses(params)
    if max_uses > 0 and int(getattr(equipment, 'uses_this_turn', 0)) >= max_uses:
        return None, f'该装备本回合最多触发{max_uses}次'

    uses_effect_target = isinstance(resource, dict) and bool(resource.get('trigger_uses_effect_target'))
    if uses_effect_target:
        target_id = engine._equipment_effect_target_id(equipment, player_id)
        target_available = (
            engine._valid_player_id(target_id)
            and int(getattr(engine.players[target_id], 'health', 0) or 0) > 0
        )
    else:
        target_id = engine._chosen_equipment_trigger_target(player_id, equipment, requested_target)
        target_available = engine._target_can_be_selected(player_id, target_id, allow_self=True)
    if not target_available:
        return None, '没有可选中的玩家'
    if target_id == player_id and not uses_effect_target and _chosen_trigger_forbids_self(definition):
        return None, '不能选择自己作为目标'
    return EquipmentTriggerPlan(equipment, target_id, cost_e, cost_m, has_trigger), ''


def activate_equipment_trigger(
    engine: GameEngine, player_id: int, equipment_instance_id: int, requested_target: int,
) -> dict:
    plan, error = plan_equipment_trigger(engine, player_id, equipment_instance_id, requested_target)
    if plan is None:
        return {'success': False, 'error': error}
    equipment, target_id, cost_e, cost_m, has_trigger = plan
    card = equipment.card_instance
    pending_before = getattr(engine, 'pending_v2_ui', None)
    engine._spend_resource(player_id, 'elixir', cost_e, card)
    engine._spend_resource(player_id, 'magic', cost_m, card)
    equipment.uses_this_turn = int(getattr(equipment, 'uses_this_turn', 0)) + 1
    engine._log_equipment_trigger(player_id, equipment)
    if has_trigger:
        choice = {'target_player': target_id, 'target_player_id': target_id, 'target_id': target_id}
        engine._run_card_event(
            player_id, card, 'equipment_trigger', choice, {'source_id': player_id, 'target_id': target_id},
        )
    engine._dispatch_card_event('equipment_triggered', player_id, card,
                                target_id=target_id, equipment=equipment, equipment_owner_id=player_id)
    engine._check_game_over()
    result = {'success': True, 'target_player_id': target_id}
    pending = getattr(engine, 'pending_v2_ui', None)
    if not engine.game_over and pending is not None and pending is not pending_before:
        result['needs_v2_ui'] = True
    return result
