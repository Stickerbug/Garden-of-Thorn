"""Validate and settle a manually activated equipment effect."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cards import card_trigger_ready_turns

if TYPE_CHECKING:
    from game_engine import GameEngine


def activate_equipment_trigger(
    engine: GameEngine, player_id: int, equipment_instance_id: int, requested_target: int,
) -> dict:
    owner = engine.players[player_id]
    equipment = owner.find_equipment(equipment_instance_id)
    if equipment is None:
        return {'success': False, 'error': '装备不存在'}
    if not engine._equipment_runtime_active(equipment):
        return {'success': False, 'error': '装备处于尘封状态'}
    card = equipment.card_instance
    definition = equipment.card_def
    has_trigger = engine._has_card_event(definition, 'equipment_trigger')
    if definition.trigger_cost_e < 0 and not has_trigger:
        return {'success': False, 'error': '该装备没有触发效果'}
    if equipment.turns_equipped < card_trigger_ready_turns(definition):
        return {'success': False, 'error': '装备需要装备一回合后才能触发'}

    cost_e = max(0, int(definition.trigger_cost_e or 0))
    resource = getattr(definition, 'v2_resource', None) or {}
    cost_m = max(0, int(getattr(definition, 'trigger_cost_m', 0) or resource.get('trigger_cost_m', 0) or 0))
    if cost_e > owner.elixir:
        return {'success': False, 'error': '能量不足'}
    if cost_m > owner.magic:
        return {'success': False, 'error': '魔力不足'}
    max_uses = engine._equipment_trigger_max_uses(equipment)
    if max_uses > 0 and int(getattr(equipment, 'uses_this_turn', 0)) >= max_uses:
        return {'success': False, 'error': f'该装备本回合最多触发{max_uses}次'}

    if engine._equipment_trigger_uses_effect_target(definition):
        target_id = engine._equipment_effect_target_id(equipment, player_id)
        target_available = (
            engine._valid_player_id(target_id)
            and int(getattr(engine.players[target_id], 'health', 0) or 0) > 0
        )
    else:
        target_id = engine._chosen_equipment_trigger_target(player_id, equipment, requested_target)
        target_available = engine._target_can_be_selected(player_id, target_id, allow_self=True)
    if not target_available:
        return {'success': False, 'error': '没有可选中的玩家'}
    if engine._equipment_trigger_forbids_self_target(definition) and target_id == player_id:
        return {'success': False, 'error': '不能选择自己作为目标'}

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
