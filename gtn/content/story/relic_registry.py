"""故事天赋表的版本化注册表。

背景：2026-12-03 起故事模式按新设计表重置天赋（`relic_catalog.RELICS`，72 条），
但引擎里有 50 余处按**旧 id** 写死的行为分支（`_has_relic(state, 'blade')` 等）。
逐条重写这些分支既危险又浪费，因此采用「别名 + 合并表」：

- v1（`card_rules_version < 2`）：只暴露旧表 `story_content.STORY_RELICS`，行为完全不变。
- v2（`>= 2`）：暴露「旧表 ∪ 新表」的合并视图。新条目的文案、稀有度、池子取自新表；
  `script` / `amount` 从同名别名对应的旧条目继承，于是旧的获得效果（升级、移除、
  附魔、发金币、加生命上限等）对新 id 依然成立，旧代码分支靠 `story_relics.LEGACY_ALIAS`
  的别名解析也能命中。

池子语义（新表 `pool` 字段）：
- `initial` 角色初始天赋，只在开局赠送；
- `common` 普通掉落池；`boss` 首领三选一；`special` 特殊事件；`easy` 简单模式；
- `limited` 限一次（如传染）。
"""
from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from functools import lru_cache
from typing import Dict, List, Optional

from gtn.content.story.relic_catalog import RELICS, RELICS_BY_ID
from gtn.content.story.story_content import STORY_RELICS as LEGACY_RELICS

_VERSION: ContextVar[int] = ContextVar('gtn_story_relic_version', default=1)

# 新表 `pool` → 引擎沿用的 `rarity` 词汇（`_random_relic` 只认 common/rare/ultra）。
_POOL_TO_RARITY = {
    'initial': 'special',
    'special': 'special',
    'common': 'common',
    'boss': 'ultra',
    'easy': 'special',
    'limited': 'special',
}


def _legacy_alias() -> Dict[str, str]:
    # 延迟导入：story_relics 依赖引擎，引擎又依赖本模块。
    from gtn.rules import story_relics

    return story_relics.LEGACY_ALIAS


def active_version() -> int:
    return int(_VERSION.get() or 1)


def activate(version) -> object:
    try:
        normalized = int(version or 0)
    except (TypeError, ValueError):
        normalized = 0
    return _VERSION.set(normalized if normalized >= 2 else 1)


def deactivate(token) -> None:
    try:
        _VERSION.reset(token)
    except (LookupError, ValueError):
        _VERSION.set(1)


def _build_v2() -> Dict[str, dict]:
    alias = _legacy_alias()
    table: Dict[str, dict] = {}
    for relic in RELICS:
        relic_id = str(relic.get('id') or '')
        if not relic_id:
            continue
        name = str(relic.get('name') or relic_id)
        entry = {
            'name': {'zh': name, 'en': name},
            'description': {'zh': str(relic.get('effect') or ''), 'en': ''},
            'rarity': _POOL_TO_RARITY.get(str(relic.get('pool') or 'common'), 'common'),
            'script': None,
            'amount': 0,
            'stackable': str(relic.get('stack_limit') or '') != '1',
            'shop_excluded': bool(relic.get('shop_excluded')),
            'pool': str(relic.get('pool') or 'common'),
        }
        legacy = LEGACY_RELICS.get(alias.get(relic_id, '')) or {}
        if legacy:
            entry['script'] = legacy.get('script')
            entry['amount'] = legacy.get('amount') or 0
        table[relic_id] = entry
    return table


_V2_CACHE: Optional[Dict[str, dict]] = None


def redesigned_relics() -> Dict[str, dict]:
    global _V2_CACHE
    if _V2_CACHE is None:
        _V2_CACHE = _build_v2()
    return _V2_CACHE


@lru_cache(maxsize=1)
def merged_relics() -> Dict[str, dict]:
    table = dict(LEGACY_RELICS)
    table.update(redesigned_relics())
    return table


def active_relics() -> Dict[str, dict]:
    return merged_relics() if active_version() >= 2 else LEGACY_RELICS


def pool_ids(pool: str) -> List[str]:
    if active_version() < 2:
        from gtn.content.story.story_content import (
            STORY_BOSS_RELIC_IDS,
            STORY_EASY_RELIC_IDS,
        )

        if pool == 'boss':
            return list(STORY_BOSS_RELIC_IDS)
        if pool == 'easy':
            return list(STORY_EASY_RELIC_IDS)
        return [
            relic_id
            for relic_id, relic in LEGACY_RELICS.items()
            if relic.get('rarity') != 'special'
        ]
    wanted = str(pool or '')
    return [
        str(relic.get('id') or '')
        for relic in RELICS
        if str(relic.get('pool') or '') == wanted and relic.get('id')
    ]


def natural_pool_ids() -> List[str]:
    return pool_ids('common') if active_version() >= 2 else pool_ids('natural')


def boss_pool_ids() -> List[str]:
    return pool_ids('boss')


def initial_ids() -> List[str]:
    return pool_ids('initial')


def new_id_for(legacy_id: str) -> str:
    """旧 id → 新 id（无对应关系时原样返回）。"""
    legacy_id = str(legacy_id or '')
    from gtn.rules import story_relics

    for new_id, old_id in story_relics.LEGACY_ALIAS.items():
        if old_id == legacy_id:
            return new_id
    return legacy_id


def initial_relics_for(legacy_ids) -> List[str]:
    """角色表里的初始天赋 id：v2 时换成同义的新 id，并保留顺序。"""
    ids = [str(item) for item in (legacy_ids or []) if item]
    if active_version() < 2:
        return ids
    remapped: List[str] = []
    for legacy_id in ids:
        remapped.append(new_id_for(legacy_id))
    return remapped


class _RelicTable(Mapping):
    """始终解析当前版本的只读表代理，供引擎以 `STORY_RELICS[...]` 方式使用。"""

    def __getitem__(self, key):
        return active_relics()[key]

    def __iter__(self):
        return iter(active_relics())

    def __len__(self):
        return len(active_relics())

    def get(self, key, default=None):
        return active_relics().get(key, default)

    def __contains__(self, key):
        return key in active_relics()

    def items(self):
        return active_relics().items()

    def keys(self):
        return active_relics().keys()

    def values(self):
        return active_relics().values()


STORY_RELICS = _RelicTable()
