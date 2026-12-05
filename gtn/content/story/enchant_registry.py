"""按 `card_rules_version` 切换附魔书表。

旧内容（版本 < 2）读 `story_content.STORY_ENCHANTMENT_BOOKS`；改版内容读
`enchant_catalog_v2.BOOKS`。两张表的 id 相同，只有数值与措辞不同，因此切换只影响
本次对局的结算与展示，不影响已存档的书籍实例。
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any, Dict, Iterator, Mapping

from gtn.content.story import story_content
from gtn.content.story.enchant_catalog_v2 import BOOKS as _REDESIGNED

VERSION_CUTOFF = 2

_VERSION: ContextVar[int] = ContextVar("gtn_story_enchant_version", default=0)


def activate(version: Any) -> Token:
    try:
        value = int(version or 0)
    except (TypeError, ValueError):
        value = 0
    return _VERSION.set(value)


def deactivate(token: Token) -> None:
    _VERSION.reset(token)


def active_version() -> int:
    return int(_VERSION.get() or 0)


def legacy_books() -> Dict[str, Dict[str, Any]]:
    return story_content.STORY_ENCHANTMENT_BOOKS


def redesigned_books() -> Dict[str, Dict[str, Any]]:
    return _REDESIGNED


def _card_use_rules(books):
    hooks = {'target': [], 'player': []}
    clear_on_use = []
    hide_on_use = []
    for book_id, definition in books.items():
        if definition.get('clear_on_use'):
            clear_on_use.append(definition['clear_on_use'])
        if definition.get('hide_on_use'):
            hide_on_use.append(definition['script'])
        recipe = definition.get('post_use')
        if recipe:
            group, order, steps = recipe
            hooks[group].append((order, 'enchantment_' + definition['script'], book_id, steps))
    return (
        {group: tuple(hook[1:] for hook in sorted(entries)) for group, entries in hooks.items()},
        tuple(clear_on_use),
        tuple(hide_on_use),
    )


_CARD_USE_RULES = (
    _card_use_rules(story_content.STORY_ENCHANTMENT_BOOKS),
    _card_use_rules(_REDESIGNED),
)


def card_use_rules():
    return _CARD_USE_RULES[active_version() >= VERSION_CUTOFF]


class _BookTable(Mapping):
    """只读映射；每次访问按当前版本解析。"""

    def _table(self) -> Mapping:
        if active_version() >= VERSION_CUTOFF:
            return _REDESIGNED
        return story_content.STORY_ENCHANTMENT_BOOKS

    def __getitem__(self, key: str):
        return self._table()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._table())

    def __len__(self) -> int:
        return len(self._table())

    def get(self, key, default=None):
        return self._table().get(key, default)


BOOKS: _BookTable = _BookTable()
