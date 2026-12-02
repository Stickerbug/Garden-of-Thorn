"""Leave an equipment zone and settle its derived effects."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance, PlayerState


def _has_other_equipment_targeting(
    engine: GameEngine, target_id: int, flag: str, exclude_eq: EquipmentInstance | None,
) -> bool:
    if not (0 <= target_id < len(engine.players)):
        return False
    for owner_id, player in enumerate(engine.players):
        for candidate in getattr(player, 'equipment', []) or []:
            if candidate is exclude_eq:
                continue
            if not engine._equipment_runtime_active(candidate):
                continue
            if not engine._card_has_flag(getattr(candidate, 'card_instance', None), flag):
                continue
            if engine._equipment_effect_target_id(candidate, owner_id) == target_id:
                return True
    return False


def has_other_pill_targeting(
    engine: GameEngine, target_id: int, exclude_eq: EquipmentInstance | None = None,
) -> bool:
    return _has_other_equipment_targeting(engine, target_id, 'status_immune_equipment', exclude_eq)


def has_other_sponge_targeting(
    engine: GameEngine, target_id: int, exclude_eq: EquipmentInstance | None = None,
) -> bool:
    return _has_other_equipment_targeting(engine, target_id, 'sponge_active_projection', exclude_eq)


def cleanup_equipment_derived_effects(
    engine: GameEngine, owner_id: int, eq: EquipmentInstance, *, run_destroy_event: bool = True,
) -> None:
    if not (0 <= owner_id < len(engine.players)) or eq is None:
        return
    effect_target_id = engine._equipment_effect_target_id(eq, owner_id)
    was_sealed_suspended = bool((getattr(eq, 'custom_vars', {}) or {}).get('_sewers_sealed_suspended'))
    non_stack_active = engine._non_stack_equipment_is_active(eq)
    if engine._card_has_flag(getattr(eq, 'card_instance', None), 'tracked_max_health_projection'):
        engine._remove_jurassic_magic_soil_bonus(eq)
    if engine._card_has_flag(getattr(eq, 'card_instance', None), 'electric_web_cleanup'):
        engine._cleanup_electric_web_draw_damage(eq)
    from gtn.rules.declared_card_effects import apply_equipment_projection
    apply_equipment_projection(engine, owner_id, eq, 'cleanup',
                               run_destroy_event=run_destroy_event,
                               was_sealed=was_sealed_suspended)
    is_pill = engine._card_has_flag(getattr(eq, 'card_instance', None), 'status_immune_equipment')
    has_destroy_script = engine._has_card_event(eq.card_def, 'equipment_destroy')
    # Keep the legacy Sponge fallback when the script does not dispatch.
    if run_destroy_event and has_destroy_script and non_stack_active:
        engine._run_card_event(owner_id, eq.card_instance, 'equipment_destroy', None,
                             {'source_id': owner_id, 'target_id': effect_target_id,
                              'equipment_owner_id': owner_id})
    elif (
        engine._card_has_flag(getattr(eq, 'card_instance', None), 'sponge_destroy_effect')
        and non_stack_active
        and engine.players[effect_target_id].sponge_active
        and not engine._has_other_sponge_targeting(effect_target_id, exclude_eq=eq)
    ):
        target_state = engine.players[effect_target_id]
        poison_layers = target_state.poison
        target_state.sponge_active = False
        target_state.poison = 0
        if poison_layers > 0:
            physical_dmg = poison_layers * 2
            old_health = target_state.health
            target_state.health -= physical_dmg
            engine._apply_shield_clamp_to_health(target_state, effect_target_id, old_health)
            health_lost = max(
                0,
                int(old_health or 0) - max(0, int(target_state.health or 0)),
            )
            engine._bio_stem_cell_after_health_loss(effect_target_id, health_lost)
            engine._note_achievement_health(effect_target_id)
            engine.log_msg(f"海绵被摧毁！{engine.pn(effect_target_id)}去除{poison_layers}层中毒，受到{physical_dmg}点物理伤害")
            engine._check_yggdrasil(effect_target_id)
        else:
            engine.log_msg("海绵被摧毁！无中毒层数")

    if is_pill:
        other_pill_covers_target = engine._has_other_pill_targeting(
            effect_target_id,
            exclude_eq=eq,
        )
        if (
            not (run_destroy_event and has_destroy_script)
            and not other_pill_covers_target
        ):
            engine._clear_status_immune_aliases(effect_target_id)
            engine.log_msg("药丸被摧毁！状态免疫失效")
        # Clean up immunity that may have been applied to the equipment owner by older
        # owner-derived Pill logic. Keep it if another active Pill still targets them.
        if owner_id != effect_target_id and not engine._has_other_pill_targeting(owner_id, exclude_eq=eq):
            engine._clear_status_immune_aliases(owner_id)

    root_layers = 0
    try:
        root_layers = int((getattr(eq, 'custom_vars', {}) or {}).get('jungle_root_layers', 0) or 0)
    except Exception:
        root_layers = 0
    if root_layers > 0 and not was_sealed_suspended:
        current = engine._custom_status_value(effect_target_id, 'jungle:root_status', 'jungle:root', 'root_status')
        engine._set_custom_status_alias_group(
            effect_target_id,
            'jungle:root_status',
            ('jungle:root_status', 'jungle:root', 'root_status'),
            max(0, current - root_layers),
        )
    if root_layers > 0:
        eq.custom_vars['jungle_root_layers'] = 0
    eq.custom_vars.pop('_sewers_sealed_suspended', None)
    eq.custom_vars.pop('_sewers_sealed_skip_boundary', None)
    eq.custom_vars.pop('sewers_sealed', None)

    engine._apply_prop_snapshot_restore_on_leave(effect_target_id, eq)


def _settle_equipment_removal(
    engine: GameEngine, owner_id: int, owner: PlayerState, equipment: EquipmentInstance,
    source_id: int | None, *, forced_exile: bool,
) -> None:
    engine._cleanup_equipment_derived_effects(owner_id, equipment, run_destroy_event=True)
    if not forced_exile or equipment in owner.equipment:
        owner.equipment.remove(equipment)
    if forced_exile or 'exile' in engine._effective_card_flags(equipment.card_instance):
        engine._put_card_in_exile(owner_id, equipment.card_instance)
    else:
        engine._discard_card(owner, equipment.card_instance)
    engine._refresh_equipment_derived_player_flags(owner_id)
    engine._refresh_hand_limit_bonuses()
    if not forced_exile:
        engine._note_achievement_equipment_destroyed(source_id)
    engine._note_achievement_equipment_count(owner_id)
    engine._dispatch_card_event(
        'equipment_destroyed', owner_id if source_id is None else source_id,
        equipment.card_instance, target_id=owner_id, equipment=equipment, equipment_owner_id=owner_id,
    )


def destroy_equipment(
    engine: GameEngine, owner_id: int, eq: EquipmentInstance,
    check_protection: bool = True, source_id: int | None = None,
) -> bool:
    owner = engine.players[owner_id]
    if 'indestructible' in eq.card_instance.flags:
        return False
    if check_protection and int(getattr(eq, 'armor', 0) or 0) > 0:
        eq.armor = max(0, int(getattr(eq, 'armor', 0) or 0) - 1)
        engine.log_msg(f"{engine.pn(owner_id)}的{eq.card_def.name_cn}装备护甲抵消了摧毁（剩余{eq.armor}）")
        return False
    if check_protection and owner.equipment_protection > 0:
        owner.equipment_protection -= 1
        engine.log_msg(f"{engine.pn(owner_id)}的装备保护抵消了摧毁！")
        return False
    _settle_equipment_removal(engine, owner_id, owner, eq, source_id, forced_exile=False)
    return True


def exile_equipment_instance(
    engine: GameEngine, owner_id: int, eq: EquipmentInstance | None, source_id: int | None = None,
) -> bool:
    """Exile the equipment even if it was protected or already left the zone."""
    if eq is None or not engine._valid_player_id(owner_id):
        return False
    owner = engine.players[owner_id]
    _settle_equipment_removal(engine, owner_id, owner, eq, source_id, forced_exile=True)
    return True
