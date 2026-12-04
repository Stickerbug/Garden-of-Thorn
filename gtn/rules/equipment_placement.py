"""Place equipment and refresh its derived player state."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING

from gtn.rules.card_declarations import equipment_projection_declaration
from gtn.rules.game_engine_state import EquipmentInstance

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


TRANSFORMED_EQUIPMENT_CARD_ID = '_transformed_equipment_card_id'

# Keep the existing player-state keys used by snapshots and the wire format.
_PROJECTED_ARMOR = 'desert_topaz_armor_applied'
_PROJECTED_IMMUNITY = 'desert_topaz_immunity_applied'
_PREEXISTING_IMMUNITY = 'desert_topaz_had_external_immunity'


def initialize_equipment_durability(card: CardInstance) -> None:
    durability = getattr(card.card_def, 'durability', 0)
    card.durability = durability if durability > 0 else 3


def register_equipment(
    engine: GameEngine, owner_id: int, equipment: EquipmentInstance, *, apply_scripted_rules: bool = True,
) -> None:
    engine.players[owner_id].equipment.append(equipment)
    engine._note_equipment_equipped(equipment.owner, equipment)
    if apply_scripted_rules and engine._equipment_uses_non_stack_rule(equipment):
        engine._ensure_non_stack_equipment_order(equipment)
    engine._note_achievement_equipment_count(owner_id)
    engine._refresh_hand_limit_bonuses()
    if apply_scripted_rules:
        engine._refresh_equipment_derived_player_flags(owner_id)


def equip_played_card(
    engine: GameEngine, owner_id: int, card: CardInstance, choice: dict | None,
) -> None:
    if engine._find_equipment_for_card(owner_id, card) is not None:
        return
    equipment = EquipmentInstance(card, owner_id)
    target_id = engine._choice_target_from_choice(choice)
    if 0 <= target_id < len(engine.players):
        equipment.effect_target = target_id
    # Automatic entry after normal resolution has its own timing for derived rules.
    register_equipment(engine, owner_id, equipment, apply_scripted_rules=False)
    if engine._card_has_flag(card, 'continuous_deck_reveal'):
        target_id = engine._equipment_effect_target_id(equipment, owner_id)
        engine.log_msg(f"{engine.pn(owner_id)}给{engine.pn(target_id)}启用了牌堆查看")
    _announce_equipment_placement(engine, owner_id, card, equipment)


def _announce_equipment_placement(
    engine: GameEngine, owner_id: int, card: CardInstance, equipment: EquipmentInstance,
    log: str | None = None,
) -> None:
    engine.log_msg(log or f"{engine.pn(owner_id)}装备了{card.name_cn}")
    if not engine._card_has_flag(card, 'electric_web_arm_on_place'):
        return
    target_id = int(getattr(equipment, 'effect_target', owner_id))
    if not 0 <= target_id < len(engine.players):
        target_id = owner_id
    engine._apply_electric_web_arm(owner_id, equipment, target_id, 2)


def place_equipment(
    engine: GameEngine, player_id: int, card: CardInstance, params: dict,
    log: str | None, context: dict | None,
) -> None:
    target_card = engine._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
    if target_card is None:
        return
    if isinstance(context, dict) and context.get(TRANSFORMED_EQUIPMENT_CARD_ID) == target_card.instance_id:
        owner_id, equipment = engine._find_equipment_by_card_instance_id(target_card.instance_id)
        if equipment is not None:
            # The transformed card already occupies its original equipment slot.
            initialize_equipment_durability(target_card)
            engine._refresh_hand_limit_bonuses()
            engine._refresh_equipment_derived_player_flags(owner_id)
            return
    owner_selector = params.get('owner', params.get('equip_owner'))
    owner_id = engine._resolve_target(player_id, owner_selector) if owner_selector is not None else player_id
    if not 0 <= owner_id < len(engine.players):
        owner_id = player_id

    hand = engine.players[player_id].hand
    if target_card in hand:
        hand.remove(target_card)
    else:
        engine._remove_card_from_current_zone(target_card)

    if engine._find_equipment_for_card(owner_id, target_card) is None:
        initialize_equipment_durability(target_card)
        equipment = EquipmentInstance(target_card, owner_id)

        if 'effect_target' in params:
            target_id = engine._resolve_target(player_id, params.get('effect_target'))
        else:
            target_id = engine._selected_choice_target(-1)
        if not 0 <= target_id < len(engine.players) and isinstance(context, dict):
            try:
                target_id = int(context.get('target_id', -1))
            except Exception:
                target_id = -1
        if 0 <= target_id < len(engine.players):
            equipment.effect_target = target_id

        register_equipment(engine, owner_id, equipment)
        _announce_equipment_placement(engine, owner_id, target_card, equipment, log)

    if target_card is card:
        card._placed_as_equipment = True
        card._placed_as_equipment_owner = owner_id


def _active_equipment_targets(engine: GameEngine) -> Iterator[tuple[int, int, EquipmentInstance]]:
    for owner_id, owner_state in enumerate(engine.players):
        equipment = getattr(owner_state, 'equipment', ())
        if type(equipment) is list and not equipment:
            continue
        # Activity checks and consumers can change an owner's equipment while this scan runs.
        for eq in list(equipment):
            if not engine._non_stack_equipment_is_active(eq):
                continue
            try:
                effect_target = int(getattr(eq, 'effect_target', owner_id))
            except (TypeError, ValueError):
                effect_target = owner_id
            # Keep explicit out-of-range targets for the legacy targeting query.
            yield owner_id, effect_target, eq


def iter_equipment_targeting_player(
    engine: GameEngine, player_id: int,
) -> Iterator[tuple[int, EquipmentInstance]]:
    for owner_id, target_id, equipment in _active_equipment_targets(engine):
        if target_id == player_id:
            yield owner_id, equipment


def has_targeted_equipment(
    engine: GameEngine, player_id: int, flag: str | None, *, marks: tuple[str, ...] | None = None,
) -> bool:
    """Find a flag or a legacy mark on equipment affecting a seat."""
    if not 0 <= player_id < len(engine.players) or marks == ():
        return False
    for owner_id, owner in enumerate(engine.players):
        # These existence queries read the live zone in equipment order.
        for equipment in getattr(owner, 'equipment', ()) or ():
            if not engine._non_stack_equipment_is_active(equipment):
                continue
            try:
                target_id = getattr(equipment, 'effect_target', owner_id)
                if type(target_id) is not int:
                    target_id = int(target_id)
            except Exception:
                target_id = owner_id
            if target_id != player_id:
                continue
            if marks is None:
                if engine._card_has_flag(getattr(equipment, 'card_instance', None), flag):
                    return True
            else:
                for mark in marks:
                    if engine._equipment_has_mark(equipment, mark):
                        return True
    return False


def has_equipment(engine: GameEngine, player_id: int, *marks: str) -> bool:
    return has_targeted_equipment(engine, player_id, None, marks=marks)


def _count_targeted_flags(engine: GameEngine, *flags: str) -> tuple[list[int], ...]:
    seats = len(engine.players)
    counts = tuple([0] * seats for _ in flags)
    flag_counts = tuple(zip(flags, counts))
    for _, target_id, equipment in _active_equipment_targets(engine):
        if not 0 <= target_id < seats:
            continue
        card = getattr(equipment, 'card_instance', None)
        for flag, count_by_seat in flag_counts:
            if engine._card_has_flag(card, flag):
                count_by_seat[target_id] += 1
    return counts


def _while_equipped_projection(equipment: EquipmentInstance) -> dict:
    values = equipment_projection_declaration(equipment).get('while_equipped')
    return values if isinstance(values, dict) else {}


def has_projected_status_immunity(engine: GameEngine, target_id: int) -> bool:
    if not (0 <= target_id < len(engine.players)):
        return False
    return bool(sum(
        _while_equipped_projection(eq).get('status_immunity') is True
        for _, eq in engine._iter_equipment_targeting_player(target_id)
    ))


def _refresh_projected_player_bonuses(
    engine: GameEngine, armor_by_seat: Sequence[int], immunity_by_seat: Sequence[bool],
) -> None:
    for target_id, ps in enumerate(engine.players):
        custom_vars = getattr(ps, 'custom_vars', {}) or {}
        custom_statuses = getattr(ps, 'custom_statuses', {}) or {}
        old_armor = max(0, int(custom_vars.get(_PROJECTED_ARMOR, 0) or 0))
        new_armor = armor_by_seat[target_id]
        ps.armor = max(0, int(getattr(ps, 'armor', 0) or 0) - old_armor) + new_armor
        if new_armor > 0:
            custom_vars[_PROJECTED_ARMOR] = new_armor
        else:
            custom_vars.pop(_PROJECTED_ARMOR, None)

        projected_immunity = bool(custom_vars.get(_PROJECTED_IMMUNITY))
        if immunity_by_seat[target_id]:
            if not projected_immunity:
                custom_vars[_PREEXISTING_IMMUNITY] = any(
                    int(custom_statuses.get(key, 0) or 0) > 0
                    for key in ('status_immune', 'immune', '状态免疫')
                )
            custom_vars[_PROJECTED_IMMUNITY] = True
            custom_statuses['status_immune'] = max(
                1,
                int(custom_statuses.get('status_immune', 0) or 0),
            )
        elif projected_immunity:
            had_external = bool(custom_vars.pop(_PREEXISTING_IMMUNITY, False))
            custom_vars.pop(_PROJECTED_IMMUNITY, None)
            if not had_external and not engine._has_other_immunity_equipment_targeting(target_id):
                engine._clear_status_immune_aliases(target_id)
        ps.custom_vars = custom_vars
        ps.custom_statuses = custom_statuses


def refresh_garden_magic_disc_bonuses(
    engine: GameEngine, counts: Sequence[int] | None = None,
) -> None:
    if counts is None:
        counts, = _count_targeted_flags(engine, 'armor_per_copy_shield_scaled')
    for target_id, ps in enumerate(engine.players):
        old_bonus = max(0, int(ps.custom_vars.get('garden_magic_disc_armor_applied', 0) or 0))
        count = counts[target_id]
        shield = engine._custom_status_value(target_id, 'jungle:shield', 'shield')
        new_bonus = count * (3 if shield > 0 else 1)
        if old_bonus != new_bonus:
            ps.armor = max(0, int(ps.armor or 0) - old_bonus) + new_bonus
        if new_bonus > 0:
            ps.custom_vars['garden_magic_disc_armor_applied'] = new_bonus
        else:
            ps.custom_vars.pop('garden_magic_disc_armor_applied', None)


def apply_jurassic_magic_soil_bonus(engine: GameEngine, eq: EquipmentInstance, target_id: int) -> None:
    if eq is None or not engine._valid_player_id(target_id):
        return
    custom = getattr(eq, 'custom_vars', {}) or {}
    try:
        applied_target = int(custom.get('jurassic_magic_soil_applied_target', -1))
    except Exception:
        applied_target = -1
    if applied_target == target_id:
        return
    target = engine.players[target_id]
    target.max_health += 40
    target.base_max_health += 40
    target.max_magic += 10
    custom['jurassic_magic_soil_applied_target'] = target_id
    eq.custom_vars = custom


def remove_jurassic_magic_soil_bonus(engine: GameEngine, eq: EquipmentInstance) -> None:
    if eq is None:
        return
    custom = getattr(eq, 'custom_vars', {}) or {}
    try:
        target_id = int(custom.get('jurassic_magic_soil_applied_target', -1))
    except Exception:
        target_id = -1
    if not engine._valid_player_id(target_id):
        custom.pop('jurassic_magic_soil_applied_target', None)
        eq.custom_vars = custom
        return
    target = engine.players[target_id]
    target.max_health = max(1, int(target.max_health) - 40)
    target.base_max_health = max(1, int(target.base_max_health) - 40)
    target.max_magic = max(0, int(target.max_magic) - 10)
    target.health = min(int(target.health), int(target.base_max_health))
    target.magic = min(int(target.magic), int(target.max_magic))
    custom.pop('jurassic_magic_soil_applied_target', None)
    eq.custom_vars = custom


def refresh_jurassic_magic_soil_bonuses(engine: GameEngine) -> None:
    for owner_id, owner_state in enumerate(getattr(engine, 'players', []) or []):
        for eq in getattr(owner_state, 'equipment', []) or []:
            if not engine._card_has_flag(getattr(eq, 'card_instance', None), 'tracked_max_health_projection'):
                continue
            target_id = engine._equipment_effect_target_id(eq, owner_id)
            try:
                applied = int((getattr(eq, 'custom_vars', {}) or {}).get('jurassic_magic_soil_applied_target', -1))
            except Exception:
                applied = -1
            if not engine._equipment_runtime_active(eq):
                if applied >= 0:
                    engine._remove_jurassic_magic_soil_bonus(eq)
                continue
            if applied >= 0 and applied != target_id:
                engine._remove_jurassic_magic_soil_bonus(eq)
            engine._apply_jurassic_magic_soil_bonus(eq, target_id)


def refresh_equipment_derived_player_flags(engine: GameEngine, player_id: int = -1) -> None:
    for ps in engine.players:
        ps.sponge_active = False
    for owner_id, owner_state in enumerate(engine.players):
        for eq in list(getattr(owner_state, 'equipment', []) or []):
            if not engine._card_has_flag(getattr(eq, 'card_instance', None), 'sponge_active_projection'):
                continue
            if not engine._non_stack_equipment_is_active(eq):
                continue
            target_id = engine._equipment_effect_target_id(eq, owner_id)
            if engine._status_application_blocked(target_id, 'sponge_active'):
                continue
            engine.players[target_id].sponge_active = True

    engine._refresh_jurassic_magic_soil_bonuses()
    seats = len(engine.players)
    armor_by_seat = [0] * seats
    immunity_by_seat = [False] * seats
    disc_counts = [0] * seats
    for _, target_id, equipment in _active_equipment_targets(engine):
        if not 0 <= target_id < seats:
            continue
        projection = _while_equipped_projection(equipment)
        armor_by_seat[target_id] += projection.get('armor', 0)
        immunity_by_seat[target_id] |= projection.get('status_immunity') is True
        if engine._card_has_flag(getattr(equipment, 'card_instance', None), 'armor_per_copy_shield_scaled'):
            disc_counts[target_id] += 1
    _refresh_projected_player_bonuses(engine, armor_by_seat, immunity_by_seat)
    refresh_garden_magic_disc_bonuses(engine, disc_counts)

    # Pill applies status immunity through its card event to the chosen effect target.
    # Equipment itself stays in the user's equipment area, so deriving the status from
    # the equipment owner would incorrectly make both players immune.
    for pid in range(len(engine.players)):
        engine._hel_sync_crit_multiplier_display(pid)
