"""Replace a card in its current zone and rerun a transformed equipment's play effects."""

from __future__ import annotations

import random
from collections.abc import Iterable
from typing import TYPE_CHECKING

from cards import CARD_DEFS, ERROR_CARD_ID, CardDef, CardInstance, _new_instance_id, clamp_card_layer
from gtn.rules.card_declarations import (
    card_is_sublime, card_selectable_by_action, definition_is_sublime, registered_card_record_id,
)
from gtn.rules.card_flags import card_flags_include_any
from gtn.rules.equipment_placement import TRANSFORMED_EQUIPMENT_CARD_ID

if TYPE_CHECKING:
    from game_engine import GameEngine
    from gtn.rules.game_engine_state import EquipmentInstance


_TEAM_EXCLUDED_FLAGS = frozenset({'sublime'})
_NON_TEAM_EXCLUDED_FLAGS = frozenset({'sublime', 'team_limited'})
_FRESH_CARD_INIT = CardInstance.__init__
_FRESH_CARD_POST_INIT = CardInstance.__post_init__
_FRESH_CARD_DEFINITION = CardInstance.card_def
_FRESH_CARD_FLAGS = CardInstance.flags
_FRESH_CARD_INSTANCE_ID = _new_instance_id


def choose_weighted_card_id(
    card_type: str | None, exclude: set[str] | None, allowed_ids: Iterable[str] | None, *, for_teams: bool,
) -> str | None:
    """Choose from the live registry in definition order, with one entry per copy."""
    exclude = exclude or set()
    allowed_ids = set(allowed_ids or ()) if allowed_ids is not None else None
    excluded_flags = _TEAM_EXCLUDED_FLAGS if for_teams else _NON_TEAM_EXCLUDED_FLAGS
    weighted = []
    for def_id, card_def in CARD_DEFS.items():
        if def_id == ERROR_CARD_ID or def_id in exclude:
            continue
        if allowed_ids is not None and def_id not in allowed_ids:
            continue
        if card_type and getattr(card_def, 'card_type', '') != card_type:
            continue
        count = int(getattr(card_def, 'count', 0) or 0)
        if count > 0 and not card_flags_include_any(getattr(card_def, 'flags', None), excluded_flags):
            weighted.extend([def_id] * count)
    return random.choice(weighted) if weighted else None


def dna_replacement_candidates(engine: GameEngine, card: CardInstance | None) -> list[str]:
    """List allowed replacements at one more energy, with one entry per copy."""
    if card is None or not engine._card_selectable_by_action(card):
        return []
    current_elixir = max(0, int(getattr(card, 'cost_e', 0) or 0))
    if current_elixir > 4:
        return []
    replacement_cost = current_elixir + 1
    can_read_definitions = (
        CardInstance.__init__ is _FRESH_CARD_INIT
        and CardInstance.__post_init__ is _FRESH_CARD_POST_INIT
        and CardInstance.card_def is _FRESH_CARD_DEFINITION
        and CardInstance.flags is _FRESH_CARD_FLAGS
        and _new_instance_id is _FRESH_CARD_INSTANCE_ID
    )
    candidates = []
    for def_id, definition in CARD_DEFS.items():
        if not engine._card_allowed(def_id) or def_id == ERROR_CARD_ID:
            continue
        cost = getattr(definition, 'cost_e', 0)
        if type(cost) is int and cost != replacement_cost:
            # Previously an unused temporary card occupied this instance ID.
            # Keep later visible IDs in the same sequence.
            _new_instance_id()
            continue
        if (
            can_read_definitions and type(cost) is int and type(def_id) is str and def_id
            and type(definition) is CardDef
            and type(definition.fission_level) is int and type(definition.fusion_level) is int
            and type(definition.charge_value) is int
            and type(definition.flags) is set and all(type(flag) is str for flag in definition.flags)
            and getattr(engine._card_selectable_by_action, '__func__', None) is card_selectable_by_action
            and getattr(engine._card_is_sublime, '__func__', None) is card_is_sublime
        ):
            # Matching definitions used to occupy a temporary ID too.
            _new_instance_id()
            selectable = not definition_is_sublime(definition)
        else:
            # Keep the selectability check before converting non-integer legacy costs.
            selectable = engine._card_selectable_by_action(CardInstance(def_id))
        if not selectable:
            continue
        if int(cost or 0) != replacement_cost:
            continue
        weight = max(0, int(getattr(definition, 'count', 0) or 0))
        candidates.extend([def_id] * weight)
    return candidates


def _replacement_card(def_id: str) -> CardInstance:
    card = CardInstance(def_id)
    card_def = card.card_def
    card.fission_level = clamp_card_layer(getattr(card_def, 'fission_level', 1) or 1)
    card.fusion_level = clamp_card_layer(getattr(card_def, 'fusion_level', 1) or 1)
    card.fission_count = max(0, card.fission_level - 1)
    card.fusion_multiplier = float(card.fusion_level)
    return card


def _replacement_def_id(engine: GameEngine, player_id: int, card: CardInstance, reference: object) -> str | None:
    resource_id = engine._step_text_value(player_id, card, reference)
    if resource_id is None or resource_id == '':
        return None
    def_id = registered_card_record_id(resource_id)
    if def_id is None:
        raise ValueError(f'变形找不到卡牌定义: {resource_id!r}')
    return def_id if engine._card_allowed(def_id) else None


def transform_zone_card(
    engine: GameEngine, player_id: int, card: CardInstance, params: dict, log: str | None,
) -> None:
    """Replace a card in place using only the new definition's intrinsic properties."""
    target_card = engine._resolve_card_ref(player_id, params.get('card'), card)
    if target_card is None:
        return
    owner_id, zone_name, _ = engine._find_card_location(target_card)
    if owner_id is None or zone_name not in ('hand', 'deck', 'discard', 'exile'):
        return
    zone = getattr(engine.players[owner_id], zone_name)
    if not isinstance(zone, list) or target_card not in zone:
        return
    new_def_id = _replacement_def_id(engine, player_id, card, params['into'])
    if new_def_id is None:
        return
    index = zone.index(target_card)
    zone[index] = _replacement_card(new_def_id)
    engine._refresh_hand_limit_bonuses()
    if log:
        engine.log_msg(log)


def transform_equipment(
    engine: GameEngine, player_id: int, card: CardInstance, params: dict, log: str | None,
) -> None:
    """Keep the equipment slot and armor while replacing the card and resetting its state."""
    equipment = engine._resolve_equipment_ref(player_id, params.get('equipment', {'ref': 'current_equipment'}), card)
    if equipment is None:
        return
    owner_id = int(getattr(equipment, 'owner', player_id))
    if not engine._valid_player_id(owner_id):
        owner_id = player_id
    new_def_id = _replacement_def_id(engine, player_id, card, params['into'])
    if new_def_id is None:
        return

    armor = getattr(equipment, 'armor', 0)
    target = getattr(equipment, 'effect_target', owner_id)
    engine._cleanup_equipment_derived_effects(owner_id, equipment, run_destroy_event=False)
    equipment.card_instance = _replacement_card(new_def_id)
    equipment.armor = armor
    equipment.turns_equipped = 0
    equipment.uses_this_turn = 0
    equipment.corruption_active = False
    equipment.custom_vars = {}
    flags = engine._effective_card_flags(equipment.card_instance)
    equipment.effect_target = owner_id if 'self_only' in flags else target
    if engine._equipment_uses_non_stack_rule(equipment):
        engine._ensure_non_stack_equipment_order(equipment)
    if params.get('run_equip_effects', True) is not False:
        _replay_equipment_effects(engine, owner_id, equipment)
    engine._refresh_hand_limit_bonuses()
    if log:
        engine.log_msg(log)


def _replay_equipment_effects(engine: GameEngine, owner_id: int, equipment: EquipmentInstance) -> None:
    event = engine._get_v2_event_def(equipment.card_def, 'on_play')
    raw_steps = event.get('steps', event.get('effects', [])) if isinstance(event, dict) else event
    if not isinstance(raw_steps, list):
        return
    steps = [
        step for step in raw_steps
        if not engine._is_target_request_step(step) and engine._effect_type(step) != 'place_as_equip'
    ]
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
