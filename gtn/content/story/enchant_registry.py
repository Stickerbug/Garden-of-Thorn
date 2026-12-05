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
