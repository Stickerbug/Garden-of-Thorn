"""Replace a card in its current zone and rerun a transformed equipment's play effects."""

from __future__ import annotations

import random
from collections.abc import Iterable
from typing import TYPE_CHECKING

from cards import CARD_DEFS, ERROR_CARD_ID, CardInstance, clamp_card_layer
from gtn.rules.card_declarations import registered_card_record_id
from gtn.rules.card_flags import card_flags_include_any
from gtn.rules.equipment_placement import TRANSFORMED_EQUIPMENT_CARD_ID

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance


_TEAM_EXCLUDED_FLAGS = frozenset({'sublime'})
_NON_TEAM_EXCLUDED_FLAGS = frozenset({'sublime', 'team_limited'})


def choose_weighted_card_id(
    card_type: str | None, exclude: set[str] | None, allowed_ids: Iterable[str] | None, *, for_teams: bool,
) -> str | None:
    """Choose from the live registry in definition order, with one entry per copy."""
    excluded_flags = _TEAM_EXCLUDED_FLAGS if for_teams else _NON_TEAM_EXCLUDED_FLAGS
    weighted = weighted_card_pool(card_type, exclude, allowed_ids, excluded_flags=excluded_flags)
    return random.choice(weighted) if weighted else None


def weighted_card_pool(
    card_type: str | None, exclude: set[str] | None, allowed_ids: Iterable[str] | None, *,
    base_cost_e: int | None = None, excluded_flags: frozenset[str] = _TEAM_EXCLUDED_FLAGS,
) -> list[str]:
    """Read eligible definitions without allocating instances or consuming randomness."""
    exclude = exclude or set()
    allowed_ids = set(allowed_ids or ()) if allowed_ids is not None else None
    weighted = []
    for def_id, card_def in CARD_DEFS.items():
        if def_id == ERROR_CARD_ID or def_id in exclude:
            continue
        if allowed_ids is not None and def_id not in allowed_ids:
            continue
        if card_type and getattr(card_def, 'card_type', '') != card_type:
            continue
        if base_cost_e is not None and int(getattr(card_def, 'cost_e', 0) or 0) != base_cost_e:
            continue
        count = int(getattr(card_def, 'count', 0) or 0)
        if count > 0 and not card_flags_include_any(getattr(card_def, 'flags', None), excluded_flags):
            weighted.extend([def_id] * count)
    return weighted


def _replacement_card(def_id: str, instance_id: int | None = None) -> CardInstance:
    card = CardInstance(def_id)
    if instance_id is not None:
        card.instance_id = instance_id
    card_def = card.card_def
    card.fission_level = clamp_card_layer(getattr(card_def, 'fission_level', 1) or 1)
    card.fusion_level = clamp_card_layer(getattr(card_def, 'fusion_level', 1) or 1)
    card.fission_count = max(0, card.fission_level - 1)
    card.fusion_multiplier = float(card.fusion_level)
    return card


def _replacement_def_id(engine: GameEngine, player_id: int, card: CardInstance | None, reference: object) -> str | None:
    resource_id = engine._step_text_value(player_id, card, reference)
    if resource_id is None or resource_id == '':
        return None
    def_id = registered_card_record_id(resource_id)
    if def_id is None:
        raise ValueError(f'变形找不到卡牌定义: {resource_id!r}')
    return def_id if engine._card_allowed(def_id) else None


def transform_card(
    engine: GameEngine, player_id: int, card: CardInstance | None, params: dict, log: str | None,
) -> None:
    """Replace an instance in its live slot using the new definition's intrinsic properties."""
    reference = engine._resolve_card_ref(player_id, params.get('card'), card)
    owner_id, zone, target_card = engine._find_card_location(reference)
    if owner_id is None:
        return
    new_def_id = _replacement_def_id(engine, player_id, card, params['into'])
    if new_def_id is None:
        return
    if zone == 'equipment':
        equipment = engine._find_equipment_for_card(owner_id, target_card)
        if equipment is None:
            return
        _replace_equipment(
            engine, owner_id, equipment, new_def_id, replay_effects=params.get('run_equip_effects') is not False,
            preserve_instance_id=params.get('preserve_instance_id') is True,
        )
    else:
        pile = getattr(engine.players[owner_id], zone)
        instance_id = target_card.instance_id if params.get('preserve_instance_id') is True else None
        pile[pile.index(target_card)] = _replacement_card(new_def_id, instance_id)
    engine._refresh_hand_limit_bonuses()
    if log:
        engine.log_msg(log)


def _replace_equipment(
    engine: GameEngine, owner_id: int, equipment: EquipmentInstance, def_id: str, *, replay_effects: bool,
    preserve_instance_id: bool = False,
) -> None:
    """Keep the equipment slot and armor while replacing the card and resetting its state."""
    armor = getattr(equipment, 'armor', 0)
    target = getattr(equipment, 'effect_target', owner_id)
    engine._cleanup_equipment_derived_effects(owner_id, equipment, run_destroy_event=False)
    instance_id = equipment.card_instance.instance_id if preserve_instance_id else None
    equipment.card_instance = _replacement_card(def_id, instance_id)
    equipment.armor = armor
    equipment.turns_equipped = 0
    equipment.uses_this_turn = 0
    equipment.corruption_active = False
    equipment.custom_vars = {}
    flags = engine._effective_card_flags(equipment.card_instance)
    equipment.effect_target = owner_id if 'self_only' in flags else target
    if engine._equipment_uses_non_stack_rule(equipment):
        engine._ensure_non_stack_equipment_order(equipment)
    if replay_effects:
        _replay_equipment_effects(engine, owner_id, equipment)


def _replay_equipment_effects(engine: GameEngine, owner_id: int, equipment: EquipmentInstance) -> None:
    event = engine._get_v2_event_def(equipment.card_def, 'on_play')
    raw_steps = event.get('steps', event.get('effects', [])) if isinstance(event, dict) else event
    if not isinstance(raw_steps, list):
        return
    steps = [step for step in raw_steps if not engine._is_target_request_step(step)]
    if not steps:
        return
    card = equipment.card_instance
    target_id = engine._equipment_effect_target_id(equipment, owner_id)
    if engine._card_is_self_only(card):
        target_id = owner_id
    choice = {'target_player': target_id, 'target_player_id': target_id, 'target_id': target_id}
    engine._run_v2_card_event(
        owner_id,
        card,
        'on_play',
        choice,
        {
            'source_id': owner_id,
            'target_id': target_id,
            'target_player': target_id,
            'target_player_explicit': True,
            'equipment_owner_id': owner_id,
            TRANSFORMED_EQUIPMENT_CARD_ID: card.instance_id,
        },
        {'steps': steps},
    )
