"""Card placement and reordering within an ordered pile."""

import os
from collections.abc import Callable
from typing import TypeVar

from cards import CardInstance

_Item = TypeVar('_Item')


def _load_native_opening_exchange():
    if os.getenv('GTN_RUST_RULES') != '1':
        return None
    from _gtn_rules import ABI_VERSION, exchange_opening_cards

    if (
        type(ABI_VERSION) is not int or ABI_VERSION != 6
        or not callable(exchange_opening_cards)
    ):
        raise RuntimeError('Unsupported GTN Rust rules ABI')
    return exchange_opening_cards


_native_opening_exchange = _load_native_opening_exchange()


def prepare_opening_exchange(
    pile: list[CardInstance], count: int, returned: list[CardInstance],
) -> tuple[list[CardInstance], list[CardInstance]] | None:
    if _native_opening_exchange is None or type(pile) is not list or not 0 < count <= len(pile):
        return None
    return _native_opening_exchange(pile, returned, count)


def reorder_deck(pile: list[CardInstance], requested_ids: list[int]) -> list[CardInstance]:
    if type(requested_ids) is list and not requested_ids:
        return list(pile)
    by_id = {card.instance_id: card for card in pile}
    ordered = []
    for instance_id in requested_ids:
        if instance_id in by_id:
            ordered.append(by_id.pop(instance_id))
    ordered.extend(by_id.values())
    return ordered


def place_card_in_pile(
    pile: list[_Item],
    card: _Item,
    position: str | int,
    *,
    randint: Callable[[int, int], int],
) -> None:
    if isinstance(position, int):
        pile.insert(position - 1, card)
    elif position == 'random':
        pile.insert(randint(0, len(pile)), card)
    elif position == 'bottom':
        pile.append(card)
    else:
        # A single card placed at random_top needs no shuffle.
        pile.insert(0, card)


def place_cards_in_pile(
    pile: list[CardInstance],
    cards: list[CardInstance],
    position: str,
    *,
    randint: Callable[[int, int], int],
    shuffle: Callable[[list[CardInstance]], None],
) -> None:
    """Place a batch in selection order, with optional in-place shuffle at the top."""
    if position == 'random':
        for card in cards:
            place_card_in_pile(pile, card, position, randint=randint)
        return

    bottom = position == 'bottom'
    if not bottom and position == 'random_top':
        shuffle(cards)
    if bottom:
        pile.extend(cards)
    else:
        pile[0:0] = cards
