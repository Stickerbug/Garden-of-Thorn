"""Card placement and reordering within an ordered pile."""

import os
from collections.abc import Callable

from cards import CardInstance


def _load_native_deck_reorder():
    if os.getenv('GTN_RUST_RULES') != '1':
        return None
    from _gtn_rules import ABI_VERSION, reorder_deck_indices

    if type(ABI_VERSION) is not int or ABI_VERSION != 1 or not callable(reorder_deck_indices):
        raise RuntimeError('Unsupported GTN Rust rules ABI')
    return reorder_deck_indices


_native_deck_reorder = _load_native_deck_reorder()


def reorder_deck(pile: list[CardInstance], requested_ids: list[int]) -> list[CardInstance]:
    if type(requested_ids) is list and not requested_ids:
        return list(pile)
    if (
        _native_deck_reorder is not None
        and type(pile) is list and type(requested_ids) is list
        and all(type(card) is CardInstance for card in pile)
    ):
        positions = _native_deck_reorder([card.instance_id for card in pile], requested_ids)
        if positions is not None:
            return [pile[index] for index in positions]

    by_id = {card.instance_id: card for card in pile}
    ordered = []
    for instance_id in requested_ids:
        if instance_id in by_id:
            ordered.append(by_id.pop(instance_id))
    ordered.extend(by_id.values())
    return ordered


def place_card_in_pile(
    pile: list[CardInstance],
    card: CardInstance,
    position: str,
    *,
    randint: Callable[[int, int], int],
) -> None:
    """Insert at a random inclusive gap, the bottom, or the top by default."""
    if position == 'random':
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
    elif position == 'bottom':
        pile.extend(cards)
    else:
        if position == 'random_top':
            shuffle(cards)
        pile[0:0] = cards
