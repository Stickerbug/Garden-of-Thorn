"""Weighted draft draws shared by the live game engines."""

from __future__ import annotations

import random
from collections.abc import Collection, Iterable, Sequence
from math import isfinite
from typing import TYPE_CHECKING, TypeVar

from mod_spec_v2 import FIRST_DRAFT_OFFER

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine


_Choice = TypeVar('_Choice')


def weighted_unique_sample(entries: Iterable[tuple[_Choice, float]], count: int) -> list[_Choice]:
    """Draw distinct entries without changing their relative order in the pool."""
    remaining = []
    weights = []
    for card, weight in entries:
        remaining.append(card)
        weights.append(weight)
    picked = []
    while remaining and len(picked) < count:
        index = random.choices(range(len(remaining)), weights=weights, k=1)[0]
        picked.append(remaining.pop(index))
        weights.pop(index)
    return picked


def _advance_draft_permutation_rng(entries: Collection[tuple[CardInstance, float]]) -> bool:
    total = 0.0
    for _, weight in entries:
        if weight <= 0:
            return False
        total += weight
    if not isfinite(total):
        return False
    # With positive finite weights, each step of the discarded permutation
    # consumes one uniform draw. Leave the PRNG at the start of the visible draw.
    for _ in entries:
        random.random()
    return True


def generate_draft_options(
    pool: Iterable[CardInstance],
    card_type: str,
    count: int = 3,
    exclude_def_ids: Iterable[str] | None = None,
    forbidden_def_ids: Iterable[str] | None = None,
) -> list[CardInstance]:
    forbidden = set(forbidden_def_ids or ())
    type_cards = [
        card for card in pool
        if card.card_def.card_type == card_type and card.def_id not in forbidden
    ]
    weighted: dict[str, tuple[CardInstance, float]] = {}
    for card in type_cards:
        first, total = weighted.get(card.def_id, (card, 0))
        weight = max(0.0, float(getattr(card, 'draft_weight', 1.0) or 0.0))
        weighted[card.def_id] = (first, total + weight)

    entries = weighted.values()
    if exclude_def_ids is None:
        preferred_entries = entries
    elif (
        type(count) is int and type(exclude_def_ids) is list
        and all(type(def_id) is str for def_id in exclude_def_ids)
        and all(type(def_id) is str for def_id in weighted)
    ):
        excluded = set(exclude_def_ids)
        preferred_entries = [entry for def_id, entry in weighted.items() if def_id not in excluded]
    else:
        preferred_entries = None
    # With enough preferred cards, the legacy permutation is discarded.
    if (
        preferred_entries is not None and len(preferred_entries) >= count
        and _advance_draft_permutation_rng(entries)
    ):
        return weighted_unique_sample(preferred_entries, count)

    # Fallbacks need the permutation's order or its original weight validation.
    unique_cards = weighted_unique_sample(entries, len(entries))
    exclude = set(exclude_def_ids) if exclude_def_ids else set()
    available = [card for card in unique_cards if card.def_id not in exclude]
    if len(available) >= count:
        preferred = (entry for def_id, entry in weighted.items() if def_id not in exclude)
        return weighted_unique_sample(preferred, count)
    if not available:
        return weighted_unique_sample(entries, count)
    fallback = (entry for def_id, entry in weighted.items() if def_id in exclude)
    return available + weighted_unique_sample(fallback, count - len(available))


def ensure_first_draft_offer(
    pool: Iterable[CardInstance],
    options: Sequence[CardInstance],
    card_type: str,
    previous_types: Sequence[str],
    forbidden_def_ids: Collection[str],
) -> list[CardInstance]:
    """Ensure the first draft of a type includes its first eligible declared offer."""
    result = list(options)
    if card_type in previous_types:
        return result
    guaranteed = next((
        card for card in pool
        if card.card_type == card_type
        and card.def_id not in forbidden_def_ids
        and card.card_def.v2_resource.get(FIRST_DRAFT_OFFER) is True
    ), None)
    if guaranteed is not None and all(card.def_id != guaranteed.def_id for card in result):
        result[-1:] = [guaranteed]
    return result


def _draft_action_error(engine: GameEngine, player_id: int) -> str | None:
    if player_id < 0 or player_id >= len(engine.players):
        return '无效玩家'
    if engine.phase != 'draft':
        return '不在选牌阶段'
    if not engine.player_draft_started[player_id]:
        return '该玩家尚未开始选牌'
    return None


def commit_draft_pick(
    engine: GameEngine, player_id: int, def_id: str, *, regenerate_empty_options: bool = False,
    record_reality_copy: bool = False,
) -> str | None:
    """Commit a validated pick, or return its rejection message."""
    error = _draft_action_error(engine, player_id)
    if error is not None:
        return error
    if len(engine.draft_picks[player_id]) >= engine.draft_target_count(player_id):
        return '选牌数已满'
    if regenerate_empty_options and not engine.draft_options[player_id]:
        engine._generate_draft_options_for_player(player_id)
    if not any(option.def_id == def_id for option in engine.draft_options[player_id]):
        return '该牌不在选项中'
    if engine._draft_unique_pick_is_duplicate(player_id, def_id):
        return '唯一牌已被选择'
    engine.draft_picks[player_id].append(def_id)
    if record_reality_copy:
        engine.reality_after_draft_pick(player_id, def_id)
    engine._generate_draft_options_for_player(player_id)
    return None


def commit_draft_reroll(engine: GameEngine, player_id: int) -> str | None:
    error = _draft_action_error(engine, player_id)
    if error is not None:
        return error
    if engine.draft_rerolls[player_id] <= 0:
        return '没有重选次数'
    if len(engine.draft_picks[player_id]) >= engine.draft_target_count(player_id):
        return '选牌数已满'
    engine._reroll_draft_options(player_id)
    return None
