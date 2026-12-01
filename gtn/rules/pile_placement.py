"""Placement of one card in an ordered pile."""

from collections.abc import Callable

from cards import CardInstance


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
