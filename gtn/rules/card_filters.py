"""Shared card filters for selectors, choice windows and play requirements."""

from __future__ import annotations

import math
from types import MethodType
from typing import TYPE_CHECKING, Any

from cards import ERROR_CARD_ID, CardInstance

if TYPE_CHECKING:
    from game_engine import GameEngine


_CARD_EQUALITY = CardInstance.__eq__
_PILE_NAMES = ('hand', 'deck', 'discard', 'exile')
_LIVE_FILTER_FIELDS = frozenset({
    'affordable', 'condition', 'exclude_self', 'max_cost_e', 'min_cost_e', 'max_e', 'min_e',
})


def filter_owner_id(self: GameEngine, filter_spec: Any, player_id: int, default_owner_id: int | None = None) -> int:
    spec = filter_spec if isinstance(filter_spec, dict) else {}
    owner_selector = spec.get('owner')
    if owner_selector is None:
        return default_owner_id if self._valid_player_id(default_owner_id) else player_id
    owner_id = self._resolve_target(player_id, owner_selector)
    if not self._valid_player_id(owner_id):
        return default_owner_id if self._valid_player_id(default_owner_id) else player_id
    return owner_id

def filter_zone_cards(self: GameEngine, owner_id: int, zone: str) -> list[CardInstance]:
    if not self._valid_player_id(owner_id):
        return []
    zone_name = str(zone or 'hand').strip().lower()
    player = self.players[owner_id]
    if zone_name not in ('equipment', 'equip'):
        return list(getattr(player, zone_name if zone_name in _PILE_NAMES else 'hand'))
    return [
        card for equipment in list(player.equipment)
        if isinstance(card := getattr(equipment, 'card_instance', None), CardInstance)
    ]

def card_matches_filter(
    self: GameEngine, card: CardInstance | None, filter_spec: Any, player_id: int,
    source_card: CardInstance | None = None,
) -> bool:
    if not isinstance(card, CardInstance):
        return False
    spec = filter_spec if isinstance(filter_spec, dict) else {}
    card_types = spec.get('card_type', spec.get('card_types'))
    if card_types:
        allowed = card_types if isinstance(card_types, (list, tuple, set)) else [card_types]
        allowed_types = {
            str(item).strip().lower() for item in allowed if str(item or '').strip()
        }
        if allowed_types and str(getattr(card, 'card_type', '') or '').lower() not in allowed_types:
            return False
    if spec.get('require_selectable', True) and not self._card_selectable_by_action(card):
        return False
    excluded_flags = spec.get('exclude_flags') or ()
    required_flags = spec.get('require_flags') or spec.get('include_flags') or ()
    if excluded_flags or required_flags:
        flags = self._effective_card_flags(card)
        for flag in excluded_flags:
            if str(flag) in flags:
                return False
        for flag in required_flags:
            if str(flag) not in flags:
                return False
    if spec.get('exclude_self'):
        reference = self._resolve_card_ref(
            player_id, spec.get('source_card', {'ref': 'current_card'}), source_card
        )
        if reference is not None and getattr(reference, 'instance_id', None) == getattr(card, 'instance_id', None):
            return False
    if spec.get('max_base_cost_e') is not None:
        try:
            limit = int(spec.get('max_base_cost_e'))
        except Exception:
            limit = None
        if limit is not None and int(getattr(card.card_def, 'cost_e', 0) or 0) > limit:
            return False
    # Live cost bounds include card modifiers and can use expressions.
    if spec.get('max_cost_e', spec.get('max_e')) is not None:
        limit = self._eval_int(player_id, spec.get('max_cost_e', spec.get('max_e')), source_card, 0)
        if int(getattr(card, 'cost_e', 0) or 0) > limit:
            return False
    if spec.get('min_cost_e', spec.get('min_e')) is not None:
        floor = self._eval_int(player_id, spec.get('min_cost_e', spec.get('min_e')), source_card, 0)
        if int(getattr(card, 'cost_e', 0) or 0) < floor:
            return False
    if spec.get('exclude_error', spec.get('exclude_error_cards')):
        if str(getattr(card, 'def_id', '') or '') == ERROR_CARD_ID:
            return False
    if spec.get('affordable'):
        try:
            ratio = float(spec.get('pay_ratio', 1.0) or 1.0)
        except Exception:
            ratio = 1.0
        ratio = min(1.0, max(0.0, ratio))
        owner_id = self._filter_owner_id(spec, player_id)
        if not self._valid_player_id(owner_id):
            return False
        available_e = max(0, int(self.players[owner_id].elixir))
        available_m = max(0, int(self.players[owner_id].magic))
        if spec.get('reserve_source_cost'):
            reference = self._resolve_card_ref(
                player_id, spec.get('source_card', {'ref': 'current_card'}), source_card
            )
            if reference is not None and reference in self.players[owner_id].hand:
                available_e = max(
                    0,
                    available_e - max(
                        0,
                        int(reference.cost_e) + self._get_extra_e_for_card(owner_id, reference),
                    ),
                )
                available_m = max(0, available_m - max(0, int(reference.cost_m)))
        cost_e = max(0, int(card.cost_e) + self._get_extra_e_for_card(owner_id, card))
        cost_m = max(0, int(card.cost_m))
        if math.ceil(cost_e * ratio) > available_e:
            return False
        if math.ceil(cost_m * ratio) > available_m:
            return False
    wanted_ids = spec.get('def_ids', spec.get('ids'))
    if wanted_ids is None:
        wanted_ids = spec.get('def_id', spec.get('id'))
    if wanted_ids is not None:
        if isinstance(wanted_ids, (list, tuple, set)):
            allowed_ids = {str(item) for item in wanted_ids if str(item or '')}
        else:
            allowed_ids = {str(wanted_ids)}
        if allowed_ids and str(getattr(card, 'def_id', '') or '') not in allowed_ids:
            return False
    name_filter = spec.get('name_contains', spec.get('name'))
    if name_filter:
        if str(name_filter) not in str(getattr(card, 'name_cn', '') or ''):
            return False
    card_condition = spec.get('condition')
    if isinstance(card_condition, dict) and card_condition:
        live_context = getattr(self, '_active_effect_context', None)
        child = dict(live_context) if isinstance(live_context, dict) else {}
        child['card'] = card
        binding = dict(child.get('vars') or {})
        binding['card'] = card
        binding['item'] = card
        child['vars'] = binding
        previous = getattr(self, '_active_effect_context', None)
        self._active_effect_context = child
        try:
            if not self._eval_condition(player_id, card_condition, card):
                return False
        finally:
            self._active_effect_context = previous
    return True

def filter_candidates(
    self: GameEngine, filter_spec: Any, player_id: int, source_card: CardInstance | None = None,
    default_owner_id: int | None = None,
) -> list[CardInstance]:
    spec = filter_spec if isinstance(filter_spec, dict) else {}
    owner_id = self._filter_owner_id(spec, player_id, default_owner_id)
    candidates = []
    match_filter = self._card_matches_filter
    # Different ordinary instance IDs cannot compare equal. Preserve the exact
    # equality check for repeated IDs in old state and for custom filters.
    seen_ids = set() if (
        CardInstance.__eq__ is _CARD_EQUALITY and type(spec) is dict
        and spec.keys().isdisjoint(_LIVE_FILTER_FIELDS)
        and type(match_filter) is MethodType and match_filter.__func__ is card_matches_filter
    ) else None
    for candidate in self._filter_zone_cards(owner_id, spec.get('zone', 'hand')):
        if seen_ids is not None and (type(candidate) is not CardInstance or type(candidate.instance_id) is not int):
            seen_ids = None
        if not self._card_matches_filter(candidate, spec, player_id, source_card):
            continue
        if seen_ids is not None and candidate.instance_id not in seen_ids:
            seen_ids.add(candidate.instance_id)
            candidates.append(candidate)
            continue
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates
