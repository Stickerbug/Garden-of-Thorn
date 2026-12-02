"""Canonical card flags and membership for stored declarations."""

from __future__ import annotations

from collections.abc import Iterable, Set
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cards import CardInstance
    from game_engine import GameEngine

CARD_FLAG_ALIASES = {
    'tag_troll_cards:exile': 'exile',
    'troll_cards:exile': 'exile',
    'tag_troll_cards_exile': 'exile',
    'troll_cards_exile': 'exile',
    'sticky': 'rebound',
    'tag_sticky': 'rebound',
    'tag_thorn_cards_supplement_1:sticky': 'rebound',
    'thorn_cards_supplement_1:sticky': 'rebound',
    'tag_thorn_cards_supplement_1_sticky': 'rebound',
    'thorn_cards_supplement_1_sticky': 'rebound',
    'copy': 'copy',
    'unique': 'unique',
    'swift': 'swift',
    'stealth': 'stealth',
    'hidden': 'stealth',
    'revealed': 'revealed',
    'wide_strike': 'wide_strike',
    'tag_wide_strike': 'wide_strike',
    'waves': 'wide_strike',
    'tag_waves': 'wide_strike',
    'ocean:wide_strike': 'wide_strike',
    'tag_ocean:wide_strike': 'wide_strike',
    'tag_ocean_wide_strike': 'wide_strike',
    'self_target': 'self_target',
    'tag_self_target': 'self_target',
    'blade': 'self_target',
    'tag_blade': 'self_target',
    'ocean:self_target': 'self_target',
    'tag_ocean:self_target': 'self_target',
    'tag_ocean_self_target': 'self_target',
    '自刃': 'self_target',
    '广域打击': 'wide_strike',
    'floating': 'floating',
    'tag_floating': 'floating',
    'void:floating': 'floating',
    'tag_void:floating': 'floating',
    'tag_void_floating': 'floating',
    '漂浮': 'floating',
    'temp_magic_heavy': 'temp_magic_heavy',
    'tag_temp_magic_heavy': 'temp_magic_heavy',
    'void:temp_magic_heavy': 'temp_magic_heavy',
    'tag_void:temp_magic_heavy': 'temp_magic_heavy',
    'tag_void_temp_magic_heavy': 'temp_magic_heavy',
    '暂时魔力沉重': 'temp_magic_heavy',
    'heavy': 'heavy',
    'tag_heavy': 'heavy',
    '沉重': 'heavy',
    '吸附': 'attract',
    # 双加数体系（设计 2026-10-01）：「不灭:属性」写入路由标签——该属性对
    # 暂时位的一切写操作改为对留存位。规范名 unfading_power / unfading_fission；
    # 旧名 amplify / preserve_fission 仅作为输入别名保留（存量卡数据与旧回放兼容）。
    'unfading_power': 'unfading_power',
    'unfading:power': 'unfading_power',
    'tag_unfading_power': 'unfading_power',
    '不灭：威力': 'unfading_power',
    '不灭:威力': 'unfading_power',
    'amplify': 'unfading_power',
    'tag_amplify': 'unfading_power',
    'unfading_fission': 'unfading_fission',
    'unfading:fission': 'unfading_fission',
    'tag_unfading_fission': 'unfading_fission',
    '不灭：裂变': 'unfading_fission',
    '不灭:裂变': 'unfading_fission',
    'preserve_fission': 'unfading_fission',
    'tag_preserve_fission': 'unfading_fission',
    'ocean:preserve_fission': 'unfading_fission',
    'flag_ocean:preserve_fission': 'unfading_fission',
}

# Known vanilla flags that can be referenced by namespace-prefixed tags
_VANILLA_FLAGS = {
    'precision', 'exile', 'non_stackable', 'indestructible', 'sprout',
    'symbiosis', 'attract', 'ethereal', 'void', 'self_only', 'uncancellable',
    'rebound', 'copy', 'unique',
    'swift', 'stealth', 'revealed', 'rebound', 'nothingness',
    'team_limited', 'team_unique', 'power', 'magic_swift',
    'temp_swift', 'temp_heavy', 'temp_magic_heavy', 'heavy', 'wide_strike', 'self_target',
    'floating', 'charge', 'ocean_blinded', 'sublime', 'unfading_power', 'unfading_fission', 'stand_ready',
}


def normalize_card_flag(flag: Any) -> str:
    text = str(flag or '').strip()
    if not text:
        return ''
    lower = text.lower()
    if lower in CARD_FLAG_ALIASES:
        return CARD_FLAG_ALIASES[lower]
    # Auto-strip namespace prefix for known vanilla flags (e.g. "factory:rebound" -> "rebound")
    if ':' in lower:
        _, local = lower.split(':', 1)
        if local in _VANILLA_FLAGS:
            return local
    return text


def _raw_flags(flags: Any) -> Iterable[Any]:
    """Expand a nonempty flag container without normalizing the values."""
    if isinstance(flags, str):
        return flags.replace(',', ' ').split()
    if isinstance(flags, dict):
        return (name for name, enabled in flags.items() if enabled)
    return flags


def normalize_card_flags(flags: Any) -> set[str]:
    if not flags:
        return set()
    return {name for raw in _raw_flags(flags) if (name := normalize_card_flag(raw))}


def card_flags_include(flags: Any, flag: str) -> bool:
    """Test a canonical flag without creating a normalized set."""
    if not flag or not flags:
        return False
    for raw in _raw_flags(flags):
        if normalize_card_flag(raw) == flag:
            return True
    return False



def card_flags_include_any(flags: Any, canonical_flags: Set[str]) -> bool:
    """Test several canonical flags in one pass over the stored declarations."""
    if not flags:
        return False
    for raw in _raw_flags(flags):
        if normalize_card_flag(raw) in canonical_flags:
            return True
    return False


def effective_card_flags(self: GameEngine, target_card: CardInstance | None) -> set[str]:
    """Layer instance flags and turn effects over the card definition."""
    if target_card is None:
        return set()
    flags = normalize_card_flags(getattr(target_card.card_def, 'flags', None) or ())
    added_flags = getattr(target_card, 'instance_flags', None)
    if added_flags:
        flags.update(normalize_card_flags(added_flags))
    setup_modifiers = getattr(target_card, 'setup_modifiers', None)
    if setup_modifiers:
        setup_modifiers = set(setup_modifiers)
        if 'desert_citron_precision_play' in setup_modifiers:
            flags.add('precision')
        if 'desert_citron_stealth_play' in setup_modifiers:
            flags.add('stealth')
    disabled_flags = getattr(target_card, 'disabled_flags', None)
    if disabled_flags:
        flags.difference_update(normalize_card_flags(disabled_flags))
    if getattr(self, '_ordered_all_exile', False):
        flags.add('exile')
    return flags
