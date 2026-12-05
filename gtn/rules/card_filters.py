"""Shared card filters for selectors, choice windows and play requirements."""

from __future__ import annotations

import math
import random
from types import MethodType
from typing import TYPE_CHECKING, Any

from cards import ERROR_CARD_ID, CardInstance
from gtn.rules.card_declarations import card_resource_id
from gtn.rules.card_flags import normalize_card_flag
from mod_runtime_v2 import normalize_zone_name
from mod_spec_v2 import is_namespaced_id

if TYPE_CHECKING:
    from game_engine import GameEngine


_CARD_EQUALITY = CardInstance.__eq__
_PILE_NAMES = ('hand', 'deck', 'discard', 'exile')
_LIVE_FILTER_FIELDS = frozenset({
    'affordable', 'condition', 'exclude_self', 'max_cost_e', 'min_cost_e', 'max_e', 'min_e', 'max_paid_e',
})


def selected_attack_is_valid(
    self: GameEngine, player_id: int, source_card: CardInstance, choice: dict | None, *, sapphire: bool = True,
) -> bool:
    if not self._valid_player_id(player_id) or not isinstance(choice, dict):
        return False
    if sapphire:
        target_id = self._choice_target_from_choice(choice, -1)
        if not self._target_can_be_selected(player_id, target_id, allow_self=True):
            return False
    try:
        selected_id = int(choice.get('target_instance_id'))
    except (TypeError, ValueError):
        return False
    selected = self.players[player_id].find_hand_card(selected_id)
    if selected is None:
        return False
    candidates = (
        self._ocean_sapphire_selectable_attacks(player_id, source_card) if sapphire
        else self._arctic_ruby_selectable_attacks(player_id, source_card)
    )
    for candidate in candidates:
        if getattr(candidate, 'instance_id', None) == selected_id:
            return True
    return False


def arctic_ruby_choice_is_valid(
    self: GameEngine, player_id: int, source_card: CardInstance, choice: dict | None,
) -> bool:
    return selected_attack_is_valid(self, player_id, source_card, choice, sapphire=False)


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

def count_zone_cards(
    self: GameEngine, owner_id: int, zone: str, filters: dict | None,
    player_id: int, source_card: CardInstance | None,
) -> int:
    if not filters:
        return len(getattr(self.players[owner_id], zone))
    # Counting includes unselectable cards unless the query asks for playable choices.
    spec = {'require_selectable': False, **filters}
    return sum(
        self._card_matches_filter(card, spec, player_id, source_card)
        for card in self._filter_zone_cards(owner_id, zone)
    )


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
            if normalize_card_flag(flag) in flags:
                return False
        for flag in required_flags:
            if normalize_card_flag(flag) not in flags:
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
    if spec.get('max_paid_e') is not None:
        limit = self._eval_int(player_id, spec['max_paid_e'], source_card, 0)
        if self._actual_card_elixir_cost(card) > limit:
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
        if allowed_ids and card_resource_id(card) not in allowed_ids:
            if card.def_id not in allowed_ids or is_namespaced_id(card.def_id):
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


def _can_index_candidates(self: GameEngine, spec: dict) -> bool:
    match_filter = self._card_matches_filter
    return (
        CardInstance.__eq__ is _CARD_EQUALITY and type(spec) is dict
        and spec.keys().isdisjoint(_LIVE_FILTER_FIELDS)
        and type(match_filter) is MethodType and match_filter.__func__ is card_matches_filter
    )


def filter_candidates(
    self: GameEngine, filter_spec: Any, player_id: int, source_card: CardInstance | None = None,
    default_owner_id: int | None = None,
) -> list[CardInstance]:
    spec = filter_spec if isinstance(filter_spec, dict) else {}
    owner_id = self._filter_owner_id(spec, player_id, default_owner_id)
    candidates = []
    # Distinct ordinary IDs cannot compare equal. Repeated IDs use card equality.
    seen_ids = set() if _can_index_candidates(self, spec) else None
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


def zone_card_filter_spec(cls: type[GameEngine], selector: dict) -> dict:
    spec = {}
    raw_filter = selector.get('filter')
    if isinstance(raw_filter, dict):
        spec.update({key: value for key, value in raw_filter.items() if value is not None})
    for key in cls.ZONE_CARD_FILTER_KEYS:
        if key in selector and key not in spec and selector.get(key) is not None:
            spec[key] = selector[key]
    for alias, key in (
        ('selectable', 'require_selectable'), ('exclude_tags', 'exclude_flags'), ('require_tags', 'require_flags'),
    ):
        if alias in spec:
            spec.setdefault(key, spec.pop(alias))
    return spec


def zone_card_candidates(
    self: GameEngine, player_id: int, selector: dict, current_card: CardInstance | None = None,
    context: dict | None = None, prefer_runtime: bool = False,
) -> list[CardInstance]:
    owner_id = self._zone_card_owner_id(player_id, selector, context, prefer_runtime)
    if not self._valid_player_id(owner_id):
        return []
    spec = self._zone_card_filter_spec(selector)
    zones = selector.get('zones', selector.get('zone', 'hand'))
    if not isinstance(zones, (list, tuple, set)):
        zones = (zones,)
    single_zone = type(zones) in (list, tuple, set) and len(zones) == 1
    candidates: list[CardInstance] = []
    seen_ids = None if single_zone else set()
    for zone in zones:
        name = normalize_zone_name(zone or 'hand', allow_equipment=True, op='zone_card', param='zone')
        collect = self._filter_candidates
        matched = collect(
            {**spec, 'zone': name, 'owner': owner_id}, player_id,
            source_card=current_card, default_owner_id=owner_id,
        )
        # The stock filter has already deduplicated this stable snapshot.
        if (
            (single_zone or seen_ids is not None)
            and type(collect) is MethodType and collect.__func__ is filter_candidates
            and _can_index_candidates(self, spec)
            and all(type(card) is CardInstance and type(card.instance_id) is int for card in matched)
        ):
            if single_zone:
                return matched
            zone_ids = {card.instance_id for card in matched}
            if seen_ids.isdisjoint(zone_ids):
                candidates.extend(matched)
                seen_ids.update(zone_ids)
                continue
            seen_ids.update(zone_ids)
        else:
            seen_ids = None
        for candidate in matched:
            if candidate not in candidates:
                candidates.append(candidate)
    return candidates


def zone_card_pick_value(self: GameEngine, target_card: CardInstance, prop: str) -> int | str:
    """Numeric (or textual) sort key for one card, for ``pick.by``."""
    prop = str(prop or 'cost_e').strip()
    prop = self.ZONE_CARD_PICK_ALIASES.get(prop.lower(), prop)
    if prop in ('name', 'name_cn', 'name_en', 'def_id', 'id', 'card_type', 'quality'):
        if prop in ('name', 'id'):
            prop = 'name_cn' if prop == 'name' else 'def_id'
        return str(getattr(target_card, prop, '') or '')
    if prop.startswith('base_'):
        card_def = getattr(target_card, 'card_def', None)
        value = getattr(card_def, prop[len('base_'):], None)
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
    if prop in ('cost_e', 'cost_m'):
        value = getattr(target_card, prop, None)
        if value is None:
            return self._get_card_property_numeric_value(target_card, prop)
        try:
            return int(value)
        except (TypeError, ValueError):
            return self._get_card_property_numeric_value(target_card, prop)
    value = getattr(target_card, prop, None)
    if value is None:
        card_def = getattr(target_card, 'card_def', None)
        value = getattr(card_def, prop, None)
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def zone_card_pick(self: GameEngine, candidates: list[CardInstance], selector: dict) -> CardInstance | None:
    """Reduce the candidate pool to one card (``pick.by`` / ``mode`` / ``tie``)."""
    if not candidates:
        return None
    raw_pick = selector.get('pick')
    by = selector.get('pick_by', 'cost_e')
    mode = selector.get('pick_mode', 'max')
    tie = selector.get('pick_tie', 'first')
    if isinstance(raw_pick, str):
        text = raw_pick.strip()
        lowered = text.lower()
        for prefix in ('max_', 'min_'):
            if lowered.startswith(prefix):
                mode, by = prefix[:-1], text[len(prefix):]
                break
        else:
            by = text or by
    elif isinstance(raw_pick, dict):
        by = raw_pick.get('by', raw_pick.get('property', raw_pick.get('prop',
             raw_pick.get('key', raw_pick.get('order_by', by)))))
        mode = raw_pick.get('mode', raw_pick.get('order', raw_pick.get('direction',
               raw_pick.get('dir', mode))))
        tie = raw_pick.get('tie', raw_pick.get('tiebreak', raw_pick.get('tie_break', tie)))
    mode = str(mode or 'max').strip().lower()
    tie = str(tie or ('random' if mode in ('random', 'any') else 'first')).strip().lower()
    if mode in ('random', 'any', 'shuffle'):
        return random.choice(candidates)
    keys = [self._zone_card_pick_value(candidate, by) for candidate in candidates]
    try:
        best = min(keys) if mode in ('min', 'lowest', 'least', 'smallest', 'asc') else max(keys)
    except TypeError:
        # Mixed keys use the first key for the tie group.
        best = keys[0]
    tied = [candidate for candidate, value in zip(candidates, keys) if value == best]
    if not tied:
        tied = list(candidates)
    if tie in ('last', 'latest', 'newest', 'end'):
        return tied[-1]
    if tie in ('random', 'rand', 'any', 'shuffle'):
        return random.choice(tied)
    return tied[0]
