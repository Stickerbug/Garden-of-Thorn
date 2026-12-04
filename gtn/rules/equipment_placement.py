"""Place equipment and refresh its derived player state."""

from __future__ import annotations

import random
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING

from gtn.rules.card_declarations import equipment_projection_declaration
from gtn.rules.equipment_draw_damage import arm_draw_damage
from gtn.rules.game_engine_state import EquipmentInstance
from gtn.rules.pile_placement import place_card_in_pile, resolve_card_position
from mod_spec_v2 import EQUIPMENT_CAPACITY_STATS

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import PlayerState


TRANSFORMED_EQUIPMENT_CARD_ID = '_transformed_equipment_card_id'

# Keep the existing player-state keys used by snapshots and the wire format.
_PROJECTED_ARMOR = 'desert_topaz_armor_applied'
_STATUS_ARMOR = 'garden_magic_disc_armor_applied'
_PROJECTED_IMMUNITY = 'desert_topaz_immunity_applied'
_PREEXISTING_IMMUNITY = 'desert_topaz_had_external_immunity'
_CAPACITY_TARGET = 'jurassic_magic_soil_applied_target'


def initialize_equipment_durability(card: CardInstance) -> None:
    durability = getattr(card.card_def, 'durability', 0)
    card.durability = durability if durability > 0 else 3


def register_equipment(
    engine: GameEngine, owner_id: int, equipment: EquipmentInstance, *,
    apply_scripted_rules: bool = True, position: str | int = 'bottom',
) -> None:
    place_card_in_pile(engine.players[owner_id].equipment, equipment, position, randint=random.randint)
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
    log: str | bool | None = None,
) -> None:
    if log is not False:
        engine.log_msg(log or f"{engine.pn(owner_id)}装备了{card.name_cn}")
    arm_draw_damage(engine, equipment)


def place_equipment(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict,
    log: str | bool | None, context: dict | None,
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
    if params.get('target') is not None:
        owners = engine._step_target_ids(player_id, card, params, context, op='move_card', keys=('target',))
        if not owners:
            return
        owner_id = owners[0]
    else:
        holder, _, _ = engine._find_card_location(target_card)
        owner_id = player_id if holder is None else holder

    position = 'bottom'
    if (requested := params.get('position')) is not None:
        pile = engine._card_zone_cards(owner_id, 'equipment')
        position = resolve_card_position(engine, player_id, card, pile, requested, moving=target_card)
        if 'effect_target' not in params and (equipment := engine._find_equipment_for_card(owner_id, target_card)):
            equipped = engine.players[owner_id].equipment
            equipped.remove(equipment)
            place_card_in_pile(equipped, equipment, position, randint=random.randint)
            return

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

        register_equipment(engine, owner_id, equipment, position=position)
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


def _replace_projected_armor(player: PlayerState, key: str, amount: int, *, refill: bool = False) -> None:
    previous = max(0, int(player.custom_vars.get(key, 0) or 0))
    if refill or previous != amount:
        player.armor = max(0, int(player.armor or 0) - previous) + amount
    if amount > 0:
        player.custom_vars[key] = amount
    else:
        player.custom_vars.pop(key, None)


def _refresh_projected_player_bonuses(
    engine: GameEngine, armor_by_seat: Sequence[int], immunity_by_seat: Sequence[bool],
) -> None:
    for target_id, ps in enumerate(engine.players):
        custom_vars = ps.custom_vars
        custom_statuses = getattr(ps, 'custom_statuses', {}) or {}
        _replace_projected_armor(ps, _PROJECTED_ARMOR, armor_by_seat[target_id], refill=True)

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
        ps.custom_statuses = custom_statuses


def _apply_status_armor(
    engine: GameEngine, rules_by_seat: Sequence[list[dict]],
) -> None:
    for target_id, player in enumerate(engine.players):
        presence = {}
        bonus = 0
        for rule in rules_by_seat[target_id]:
            status = rule['status']
            if status not in presence:
                presence[status] = engine._status_stack_value(target_id, status, ignore_immunity=True) > 0
            bonus += rule['present'] if presence[status] else rule.get('absent', 0)
        _replace_projected_armor(player, _STATUS_ARMOR, bonus)


def refresh_armor_after_status_group_write(
    engine: GameEngine, primary: str, aliases: tuple[str, ...],
) -> None:
    watched = {
        rule['status']
        for player in engine.players
        for equipment in player.equipment
        if (rule := _while_equipped_projection(equipment).get('armor_by_status'))
    }
    if not watched:
        return
    changed = {(engine._get_v2_status_def(name) or {}).get('id', name) for name in (primary, *aliases)}
    if watched.isdisjoint(changed):
        return
    rules_by_seat = [[] for _ in engine.players]
    for _, target_id, equipment in _active_equipment_targets(engine):
        if 0 <= target_id < len(rules_by_seat):
            rule = _while_equipped_projection(equipment).get('armor_by_status')
            if rule:
                rules_by_seat[target_id].append(rule)
    _apply_status_armor(engine, rules_by_seat)


def _adjust_capacity(player: PlayerState, capacity: str, delta: int) -> None:
    resource = capacity.removeprefix('max_')
    is_health = resource == 'health'
    minimum = 1 if is_health else 0
    limit = int(getattr(player, capacity)) + delta
    setattr(player, capacity, max(minimum, limit) if delta < 0 else limit)
    if is_health:
        limit = int(player.base_max_health) + delta
        player.base_max_health = max(1, limit) if delta < 0 else limit
    if delta < 0:
        limit = player.base_max_health if is_health else getattr(player, capacity)
        setattr(player, resource, min(int(getattr(player, resource)), limit))


def sync_equipment_capacity(
    engine: GameEngine, owner_id: int, equipment: EquipmentInstance, *, inactive: bool = False,
) -> None:
    projection = _while_equipped_projection(equipment)
    if not projection:
        return
    amounts = {stat: projection[stat] for stat in EQUIPMENT_CAPACITY_STATS if projection.get(stat)}
    if not amounts:
        return
    active = not inactive and engine._non_stack_equipment_is_active(equipment)
    target = engine._equipment_effect_target_id(equipment, owner_id) if active else -1
    variables = equipment.custom_vars
    try:
        previous = int(variables.get(_CAPACITY_TARGET, -1))
    except (TypeError, ValueError, OverflowError):
        previous = -1
    if target == previous:
        return
    if engine._valid_player_id(previous):
        for stat, amount in amounts.items():
            _adjust_capacity(engine.players[previous], stat, -amount)
        variables.pop(_CAPACITY_TARGET, None)
    if engine._valid_player_id(target):
        for stat, amount in amounts.items():
            _adjust_capacity(engine.players[target], stat, amount)
        variables[_CAPACITY_TARGET] = target


def refresh_equipment_derived_player_flags(engine: GameEngine, player_id: int = -1) -> None:
    for ps in engine.players:
        ps.sponge_active = False
    for owner_id, owner_state in enumerate(engine.players):
        for eq in list(getattr(owner_state, 'equipment', []) or []):
            card = getattr(eq, 'card_instance', None)
            if engine._card_has_flag(card, 'sponge_active_projection') and engine._non_stack_equipment_is_active(eq):
                target_id = engine._equipment_effect_target_id(eq, owner_id)
                if not engine._status_application_blocked(target_id, 'sponge_active'):
                    engine.players[target_id].sponge_active = True
            sync_equipment_capacity(engine, owner_id, eq)
    seats = len(engine.players)
    armor_by_seat = [0] * seats
    immunity_by_seat = [False] * seats
    rules_by_seat = [[] for _ in range(seats)]
    for _, target_id, equipment in _active_equipment_targets(engine):
        if not 0 <= target_id < seats:
            continue
        projection = _while_equipped_projection(equipment)
        armor_by_seat[target_id] += projection.get('armor', 0)
        immunity_by_seat[target_id] |= projection.get('status_immunity') is True
        rule = projection.get('armor_by_status')
        if rule:
            rules_by_seat[target_id].append(rule)
    _refresh_projected_player_bonuses(engine, armor_by_seat, immunity_by_seat)
    _apply_status_armor(engine, rules_by_seat)

    # Pill applies status immunity through its card event to the chosen effect target.
    # Equipment itself stays in the user's equipment area, so deriving the status from
    # the equipment owner would incorrectly make both players immune.
    for pid in range(len(engine.players)):
        engine._hel_sync_crit_multiplier_display(pid)
