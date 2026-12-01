"""Place cards in an equipment zone through the common rule path."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gtn.rules.game_engine_state import EquipmentInstance

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


TRANSFORMED_EQUIPMENT_CARD_ID = '_transformed_equipment_card_id'


def initialize_equipment_durability(card: CardInstance) -> None:
    durability = getattr(card.card_def, 'durability', 0)
    card.durability = durability if durability > 0 else 3


def register_equipment(engine: GameEngine, owner_id: int, equipment: EquipmentInstance) -> None:
    engine.players[owner_id].equipment.append(equipment)
    engine._note_equipment_equipped(getattr(equipment, 'owner', owner_id), equipment)
    if engine._equipment_uses_non_stack_rule(equipment):
        engine._ensure_non_stack_equipment_order(equipment)
    engine._note_achievement_equipment_count(owner_id)
    engine._refresh_hand_limit_bonuses()
    engine._refresh_equipment_derived_player_flags(owner_id)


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
        engine.log_msg(log or f"{engine.pn(owner_id)}装备了{target_card.name_cn}")
        if engine._card_has_flag(target_card, 'electric_web_arm_on_place'):
            arm_target = int(getattr(equipment, 'effect_target', owner_id))
            if not 0 <= arm_target < len(engine.players):
                arm_target = owner_id
            engine._apply_electric_web_arm(owner_id, equipment, arm_target, 2)

    if target_card is card:
        card._placed_as_equipment = True
        card._placed_as_equipment_owner = owner_id
