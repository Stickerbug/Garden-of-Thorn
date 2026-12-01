"""Weighted draft draws shared by the live game engines."""

from __future__ import annotations

import random
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from cards import CardInstance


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

    # Keep the full first draw for its fallback ordering and RNG consumption.
    unique_cards = weighted_unique_sample(weighted.values(), len(weighted))
    exclude = set(exclude_def_ids) if exclude_def_ids else set()
    available = [card for card in unique_cards if card.def_id not in exclude]
    if len(available) >= count:
        preferred = (entry for def_id, entry in weighted.items() if def_id not in exclude)
        return weighted_unique_sample(preferred, count)
    if not available:
        return weighted_unique_sample(weighted.values(), count)
    fallback = (entry for def_id, entry in weighted.items() if def_id in exclude)
    return available + weighted_unique_sample(fallback, count - len(available))


def ensure_first_bloom_draft_includes_sewage(
    pool: Iterable[CardInstance],
    options: Sequence[CardInstance],
    card_type: str,
    previous_types: Sequence[str],
) -> list[CardInstance]:
    result = list(options or [])
    if card_type != 'bloom' or 'bloom' in (previous_types or []):
        return result
    if any(card.def_id == 'Sewage' for card in result):
        return result
    sewage = next((card for card in pool if card.def_id == 'Sewage'), None)
    if sewage is None:
        return result
    if result:
        result[-1] = sewage
    else:
        result.append(sewage)
    return result
