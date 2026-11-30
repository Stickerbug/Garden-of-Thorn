"""Infinite-fire card eligibility and ordered weighted pools."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, TypedDict

from cards import CardDef, normalize_card_flags

if TYPE_CHECKING:
    from game_engine import PlayerState
    from game_engine_urf import GameEngineInfiniteFire


URF_WEIGHT_OVERRIDES = {
    'sewage': 6,
    'vanilla:sewage': 6,
}


INFINITE_EXCLUDED_IDS = {
    'Triangle',
    'MagicBone', 'MagicStinger', 'MagicSewage', 'MagicLeaf', 'MagicYucca',
    'MagicBattery', 'MagicNazar', 'MagicBubble',
    'ManaOrb', 'Chromosome', 'Chilli', 'GoldenLeaf', 'Compass', 'Magnet', 'Mimic',
}

INFINITE_EXCLUDED_EFFECTS = {
    # Round 29 / 批次 X：取牌族合并成 choose_from_zone(zone=...)，清单同步。
    # Round 36 / 批次 AD-1：取牌族再并进 ``request`` 伞，伞写法由下面的
    # ``type:"zone"`` / ``type:"card"`` 判别（见 ``_is_infinite_excluded``）。
    # Round 31 / 批次 Z：``reveal_deck_top`` / ``put_card_to_deck`` 已删除
    # （``reveal_card_set`` / ``move_card`` 承接），名字从清单里移除。
    'draw', 'choose_from_deck', 'choose_from_zone',
    # Round 24：mod_draw / mod_m_regen 与 equip_reduce_*_draw 各自合并成
    # turn_mod_add / equip_reduce_draw，清单按新名字同步。
    # Round 42 / 批次 AF：``turn_mod_add`` 已删除（它写的字段零读取方），
    # 从清单里移除。
    'shuffle_discard_into_deck', 'give_card_to_deck',
    'equip_reduce_draw',
    'gain_m', 'trigger_on_self_magic_heal_cumulative',
}


def _compact_card_key(value) -> str:
    return re.sub(r'[^a-z0-9]+', '', str(value or '').lower())


def _card_identity_keys(card_def) -> set:
    raw_id = str(getattr(card_def, 'id', '') or '')
    tail_id = raw_id.split(':')[-1]
    name_en = str(getattr(card_def, 'name_en', '') or '')
    return {
        raw_id.lower(),
        tail_id.lower(),
        _compact_card_key(raw_id),
        _compact_card_key(tail_id),
        _compact_card_key(name_en),
    }


def is_infinite_excluded(card_def) -> bool:
    if not card_def:
        return True
    flags = normalize_card_flags(getattr(card_def, 'flags', set()) or set())
    if 'infinite_exclude' in flags or 'team_limited' in flags:
        return True
    excluded_keys = {key.lower() for key in INFINITE_EXCLUDED_IDS}
    excluded_keys.update(_compact_card_key(key) for key in INFINITE_EXCLUDED_IDS)
    if _card_identity_keys(card_def) & excluded_keys:
        return True
    if card_def.cost_m > 0:
        return True
    tail_id = str(getattr(card_def, 'id', '') or '').split(':')[-1]
    if tail_id.startswith('Magic') or card_def.name_en.startswith('Magic '):
        return True
    effects = list(getattr(card_def, 'effects', []) or [])
    effects.extend(getattr(card_def, 'trigger_effects', []) or [])
    for effect in effects:
        if not isinstance(effect, dict):
            effect_type = effect
        else:
            effect_type = effect.get('op') or effect.get('type')
            params = effect.get('params') if isinstance(effect.get('params'), dict) else effect
            request_kind = str(params.get('type') or '').strip().lower()
            if effect_type == 'request' and request_kind in ('zone', 'card'):
                # 请求伞里的"从区域取牌 / 弹选牌"两类别与旧 choose_from_zone /
                # choose_card_from_hand 同义，仍算无限火力排除项。
                return True
        if effect_type in INFINITE_EXCLUDED_EFFECTS:
            return True
    return False


def get_infinite_weight(card_def) -> int:
    if not card_def:
        return 0
    override_keys = _card_identity_keys(card_def)
    for key, value in URF_WEIGHT_OVERRIDES.items():
        if key.lower() in override_keys or _compact_card_key(key) in override_keys:
            return max(0, int(value))
    try:
        return max(0, int(getattr(card_def, 'count', 0) or 0))
    except (TypeError, ValueError):
        return 0


class _WeightedPool(TypedDict):
    ids: list[str]
    weights: list[int]


def build_infinite_pool(
    card_defs: Iterable[tuple[str, CardDef]],
    is_allowed: Callable[[str], bool],
    is_excluded: Callable[[CardDef], bool],
    weight_of: Callable[[CardDef], int],
) -> tuple[list[str], list[int]]:
    ids = []
    weights = []
    for def_id, card_def in card_defs:
        if not is_allowed(def_id) or is_excluded(card_def):
            continue
        weight = weight_of(card_def)
        if weight <= 0:
            continue
        ids.append(def_id)
        weights.append(weight)
    return ids, weights


def build_infinite_by_type(
    ids: list[str],
    card_defs: Mapping[str, CardDef],
    weight_of: Callable[[CardDef], int],
) -> dict[str, _WeightedPool]:
    by_type: dict[str, _WeightedPool] = {}
    for def_id in ids:
        card_def = card_defs[def_id]
        card_type = card_def.card_type
        pool = by_type.setdefault(card_type, {'ids': [], 'weights': []})
        pool['ids'].append(def_id)
        pool['weights'].append(weight_of(card_def))
    return by_type


def active_unique_card_ids(player: PlayerState) -> set[str]:
    active_cards = list(getattr(player, 'hand', []) or [])
    active_cards.extend(
        equipment.card_instance
        for equipment in (getattr(player, 'equipment', []) or [])
        if getattr(equipment, 'card_instance', None) is not None
    )
    return {
        card.def_id
        for card in active_cards
        if 'unique' in normalize_card_flags(getattr(card, 'flags', set()) or set())
    }


def available_infinite_candidates(
    ids: list[str],
    weights: list[int],
    blocked_unique_ids: set[str],
    excluded_def_ids: set[str] | None,
) -> tuple[list[str], list[int]]:
    excluded_ids = set(excluded_def_ids or set())
    if not blocked_unique_ids and not excluded_ids:
        return ids, weights
    available_ids = []
    available_weights = []
    for def_id, weight in zip(ids, weights):
        if def_id in blocked_unique_ids or def_id in excluded_ids:
            continue
        available_ids.append(def_id)
        available_weights.append(weight)
    return available_ids, available_weights


def select_infinite_candidates(
    engine: GameEngineInfiniteFire,
    card_type: str | None,
    player_id: int | None,
    excluded_def_ids: set[str] | None,
) -> tuple[list[str], list[int]] | None:
    if not engine.infinite_card_pool:
        engine._build_infinite_pool()
    if card_type:
        pool = engine.infinite_by_type.get(card_type) or {}
        ids = pool.get('ids') or []
        weights = pool.get('weights') or []
    else:
        # Unlike a typed draw, an empty unrestricted pool skips the filter hook.
        if not engine.infinite_card_pool:
            return None
        ids = engine.infinite_card_pool
        weights = engine.infinite_card_weights
    ids, weights = engine._available_infinite_candidates(
        ids,
        weights,
        player_id,
        excluded_def_ids=excluded_def_ids,
    )
    return (ids, weights) if ids else None
