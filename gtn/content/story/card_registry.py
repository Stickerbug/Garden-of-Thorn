"""Version-aware story card registry.

Legacy journeys (``card_rules_version < 2``) keep reading the legacy card table that
ships inside :mod:`gtn.content.story.story_content`. The 2026-12-03 redesign (96
cards) is selected per action through a context variable so every existing call
site can keep writing ``STORY_CARDS[card_id]`` without threading a version
parameter through the engine.

The engine activates the version once, at the top of
``gtn.rules.story_engine.apply_story_action``, from ``state['card_rules_version']``.
Outside of an action the registry answers with the legacy table, which keeps
content payloads and all pre-redesign tests unchanged.
"""

from __future__ import annotations

import contextvars
from typing import Any, Dict, Iterator, Mapping

from gtn.content.story.card_runtime_v2 import build_cards as _build_redesigned
from gtn.content.story.story_content import STORY_CARDS as _LEGACY_CARDS

_VERSION: contextvars.ContextVar = contextvars.ContextVar("gtn_story_card_version", default=0)
# These definitions are produced by existing enemies, encounters and events.
# Their special rarity keeps them out of ordinary rewards and shop stock.
_STORY_REDESIGN_SPECIAL_CARDS = (
    'startled', 'fatigued', 'slimed', 'injury', 'unrelenting', 'dandelion_seed',
    'sand_dust', 'confused', 'static_electricity', 'corruption', 'factory_waste',
)
_REDESIGNED_CARDS: Dict[str, Dict[str, Any]] = {
    **_build_redesigned(),
    **{card_id: _LEGACY_CARDS[card_id] for card_id in _STORY_REDESIGN_SPECIAL_CARDS},
}


def activate(version: Any) -> Any:
    """Switch the registry to ``version`` for the current context; returns a token."""
    return _VERSION.set(int(version or 0))


def deactivate(token: Any) -> None:
    _VERSION.reset(token)


def active_version() -> int:
    return int(_VERSION.get() or 0)


def active_cards() -> Mapping[str, Dict[str, Any]]:
    return _REDESIGNED_CARDS if active_version() >= 2 else _LEGACY_CARDS


def legacy_cards() -> Mapping[str, Dict[str, Any]]:
    return _LEGACY_CARDS


def redesigned_cards() -> Mapping[str, Dict[str, Any]]:
    return _REDESIGNED_CARDS


class _CardTable(Mapping):
    """A read-only mapping that follows :func:`active_cards`."""

    def __getitem__(self, key: str) -> Dict[str, Any]:
        return active_cards()[key]

    def get(self, key: str, default: Any = None) -> Any:
        return active_cards().get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in active_cards()

    def __iter__(self) -> Iterator[str]:
        return iter(active_cards())

    def __len__(self) -> int:
        return len(active_cards())

    def keys(self):
        return active_cards().keys()

    def items(self):
        return active_cards().items()

    def values(self):
        return active_cards().values()


STORY_CARDS: Mapping[str, Dict[str, Any]] = _CardTable()
