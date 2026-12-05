"""Authoring helpers for repeated card effect definitions."""


def discard_choice(count: int, *, exact: bool = False) -> dict:
    return {
        'type': 'move_cards', 'from_zone': 'hand', 'zone': 'discard_pile',
        'active_discard': True, 'save': 'discarded',
        'selection': {'count': count, 'exact': exact, 'take_all_if_few': exact},
    }
