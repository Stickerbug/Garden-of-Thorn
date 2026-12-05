"""Positions in ordered card piles for both multiplayer and story."""

from collections.abc import Callable
from typing import TypeVar


_Card = TypeVar('_Card')


def place_card_in_pile(
    pile: list[_Card],
    card: _Card,
    position: str | int,
    *,
    randint: Callable[[int, int], int] | None = None,
    top_at_end: bool = False,
) -> None:
    if isinstance(position, int):
        index = len(pile) + 1 - position if top_at_end else position - 1
    elif position == 'random':
        if randint is None:
            raise ValueError('A random position requires a random number source')
        index = randint(0, len(pile))
    else:
        bottom = position == 'bottom'
        index = len(pile) if bottom != top_at_end else 0
    pile.insert(index, card)
