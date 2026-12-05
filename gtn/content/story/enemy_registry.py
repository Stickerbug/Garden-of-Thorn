"""爬塔怪物表的版本化视图。

`card_rules_version >= 2` 时，花园 / 丛林 / 工厂 的怪物改用 `enemy_catalog_v2` 的血量与技能数值；
特性、脚本、行动顺序、初始状态仍从旧定义继承，避免一次性重写全部机制。
"""

from contextvars import ContextVar
from functools import lru_cache
from typing import Any, Dict, Iterable, Mapping

from gtn.content.story import enemy_catalog_v2
from gtn.content.story import story_content

VERSION_CUTOFF = 2

# 表格里的特性写法与引擎 id 的对应关系（只影响判定与展示用的 id）。
TRAIT_ALIAS = {
    'rage': 'frenzied',
    'recycle': 'recycling',
    'reconstruct': 'reconstruction',
    'summon_when_hurt': 'injured_summon',
    'psionic_binding': 'psionic_sustain',
}


def canonical_traits(traits):
    return tuple(TRAIT_ALIAS.get(str(trait), str(trait)) for trait in traits or () if str(trait))

_VERSION: ContextVar[int] = ContextVar("story_enemy_rules_version", default=1)


def activate(version: Any) -> Any:
    try:
        value = int(version or 1)
    except (TypeError, ValueError):
        value = 1
    return _VERSION.set(value if value >= VERSION_CUTOFF else 1)


def deactivate(token: Any) -> None:
    if token is not None:
        _VERSION.reset(token)


def active_version() -> int:
    return _VERSION.get()


def legacy_enemies() -> Mapping[str, Dict[str, Any]]:
    return story_content.STORY_ENEMIES


@lru_cache(maxsize=1)
def redesigned_enemies() -> Mapping[str, Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for enemy_id, base in story_content.STORY_ENEMIES.items():
        override = enemy_catalog_v2.ENEMIES.get(enemy_id)
        if not override:
            continue
        entry = dict(base)
        entry["max_health"] = int(override["max_health"])
        if override.get("lunatic_max_health"):
            entry["lunatic_max_health"] = int(override["lunatic_max_health"])
        if override.get("traits"):
            entry["traits"] = canonical_traits(override["traits"])
        entry["moves"] = tuple(
            {"name": dict(move.get("name") or {}), "effects": [dict(effect) for effect in move.get("effects") or ()]}
            for move in override["moves"]
        )
        merged[enemy_id] = entry
    return merged


@lru_cache(maxsize=1)
def _merged_enemies() -> Dict[str, Dict[str, Any]]:
    return {**story_content.STORY_ENEMIES, **redesigned_enemies()}


class _EnemyTable(Mapping):
    def _table(self) -> Dict[str, Dict[str, Any]]:
        return _merged_enemies() if active_version() >= VERSION_CUTOFF else legacy_enemies()

    def __getitem__(self, key: str) -> Dict[str, Any]:
        return self._table()[key]

    def __iter__(self) -> Iterable[str]:
        return iter(self._table())

    def __len__(self) -> int:
        return len(self._table())

    def get(self, key: str, default: Any = None) -> Any:
        return self._table().get(key, default)


ENEMIES = _EnemyTable()
