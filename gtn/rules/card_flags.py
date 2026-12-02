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


def _tag_op_card_payload(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict, log: str | bool | None,
    choice: dict | None, context: dict | None, *, legacy: bool = False,
) -> None:
    """Round 31 / 批次 Z：卡内标签族的单卡一半（``mode`` 选加/减/清空）。

    覆盖 ``add_tag``（默认）/ ``remove_tag``（``mode:"remove"``）/
    ``clear_tags``（``mode:"clear"``，把所有有效标签压进 ``disabled_flags``
    再清空 ``instance_flags``）。默认模式与默认战报逐字保留。
    """

    mode = str(params.get('mode', 'add') or 'add').strip().lower()
    mode = {'+': 'add', 'add_tag': 'add', 'remove_tag': 'remove', 'del': 'remove',
            'delete': 'remove', 'unset': 'remove', 'clear_tags': 'clear',
            'reset': 'clear', 'none': 'clear'}.get(mode, mode)
    if not legacy and self._reject_unknown_enum(
        'tag_op', 'mode', mode, {'add', 'remove', 'clear'}, player_id, card,
    ):
        return
    target_card = self._resolve_card_ref(player_id, params.get('card', {'ref': 'current_card'}), card)
    if target_card is None:
        return
    if not legacy:
        # Round 39 / 批次 AE: data-driven guards, so "apply tag X only when the
        # card has/lacks tag Y" no longer needs its own atom.
        when_tag = normalize_card_flag(params.get('when_tag', ''))
        if when_tag and when_tag not in self._effective_card_flags(target_card):
            return
        unless_tag = normalize_card_flag(params.get('unless_tag', ''))
        if unless_tag and unless_tag in self._effective_card_flags(target_card):
            return
    if mode == 'clear':
        all_flags = self._effective_card_flags(target_card)
        target_card.instance_flags = set()
        target_card.disabled_flags = set(getattr(target_card, 'disabled_flags', set()) or set())
        target_card.disabled_flags.update(all_flags)
        if log:
            self.log_msg(log)
        return
    tag = normalize_card_flag(params.get('tag', ''))
    if not tag:
        return
    if mode == 'remove':
        if hasattr(target_card, 'instance_flags'):
            had_tag = not legacy and tag in (getattr(target_card, 'instance_flags', set()) or set())
            target_card.instance_flags.discard(tag)
            if had_tag and getattr(self, 'v2_event_hooks', None):
                # Round 59 / 批次 AW：``on_tag_removed``（真实移除时触发一次）。
                self._run_v2_event_hooks(
                    'on_tag_removed',
                    {'source_player': player_id, 'target_player': None,
                     'vars': {'tag': tag, 'card': target_card},
                     'current_action': {'tag': tag}},
                    tag,
                )
        if self._step_silent(params, log):
            return
        self.log_msg(log or f"{target_card.name_cn}移除{self._card_flag_log_text(tag)}")
        return
    target_card.instance_flags = getattr(target_card, 'instance_flags', set())
    notify_add = not legacy and tag not in (target_card.instance_flags or set())
    target_card.instance_flags.add(tag)
    if notify_add and getattr(self, 'v2_event_hooks', None):
        # Round 59 / 批次 AW：``on_tag_added``（真正加上新标签时触发一次）。
        self._run_v2_event_hooks(
            'on_tag_added',
            {'source_player': player_id, 'target_player': None,
             'vars': {'tag': tag, 'card': target_card},
             'current_action': {'tag': tag}},
            tag,
        )
    return_log = params.get('return_log')
    if isinstance(return_log, str) and return_log:
        custom = getattr(target_card, 'custom_vars', None)
        if isinstance(custom, dict):
            custom[f'{tag}_log'] = return_log
    if self._step_silent(params, log):
        return
    self.log_msg(log or f"{target_card.name_cn}获得{self._card_flag_log_text(tag)}")


def _tag_op_zone_payload(
    self: GameEngine, player_id: int, card: CardInstance | None, params: dict, log: str | bool | None,
    choice: dict | None, context: dict | None, *, legacy: bool = False,
) -> None:
    # Round 33 / 批次 AC：``tag_op`` 的区域段实现体（旧 ``add_tag_to_zone``：
    # ``mode`` 选 add/remove/toggle，区域名走统一词表）。
    """Add a tag to all cards in one or more zones, optionally filtered by card_type.

    ``zone`` takes a single zone (hand/deck/discard/exile) and ``zones`` a list,
    which may also contain ``equipment`` (the attached equipment cards).
    ``summary`` collapses the per-zone reports into one combined battle-log
    line, e.g. "玩家1使玩家2的12张攻击牌获得被揭示".

    Round 14 / batch 2: 区域名走统一词表（见 mod_runtime_v2.ZONE_NAMES），
    未知区域显式报错；``target`` 与 ``add_tag_to_zone`` 的其它同族 op 共用
    ``first``/``exclude``/``relation``/``allow_self``/``filter`` 修饰键。
    """
    targets = self._step_target_ids(
        player_id, card, params, context, op='add_tag_to_zone', default='enemy',
    )
    if not targets:
        return
    zone_names = self._step_zone_names(params, op='add_tag_to_zone', default='hand')
    tag = str(params.get('tag', '')).strip()
    card_type_filter = str(params.get('card_type', '') or '').strip().lower()
    if not tag or not zone_names:
        return
    tag = normalize_card_flag(tag)
    mode = str(params.get('mode', 'add') or 'add').strip().lower()
    mode = {'+': 'add', 'add_tag': 'add', 'add': 'add',
            'remove_tag': 'remove', 'remove': 'remove', 'del': 'remove', 'delete': 'remove',
            'toggle': 'toggle', 'flip': 'toggle', 'toggle_tag': 'toggle'}.get(mode, mode)
    if not legacy and self._reject_unknown_enum(
        'tag_op', 'mode', mode, {'add', 'remove', 'toggle'}, player_id, card,
    ):
        return
    if mode == 'toggle':
        # Round 31 / 批次 Z：旧 ``toggle_tag_in_zone`` 的逐张翻转。
        log_value = log
        for target_id in targets:
            ps = self.players[target_id]
            changed = 0
            for zone_name in zone_names:
                for candidate in self._player_zone_cards(ps, zone_name) or ():
                    if candidate is None:
                        continue
                    if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                        continue
                    if tag in self._effective_card_flags(candidate):
                        candidate.instance_flags.discard(tag)
                        candidate.disabled_flags.add(tag)
                    else:
                        candidate.instance_flags.add(tag)
                        candidate.disabled_flags.discard(tag)
                    changed += 1
            if changed <= 0 or not log_value:
                continue
            self.log_msg(self._format_step_log(
                log_value, target=self.pn(target_id), count=changed, tag=tag,
            ))
        return
    if mode == 'remove':
        # Round 31 / 批次 Z：旧 ``remove_tag_from_zone`` 的"区域摘标签"。
        counts = {}
        for target_id in targets:
            ps = self.players[target_id]
            count = 0
            for zone_name in zone_names:
                for candidate in self._player_zone_cards(ps, zone_name):
                    if candidate is None:
                        continue
                    if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                        continue
                    if tag in getattr(candidate, 'instance_flags', set()):
                        candidate.instance_flags.discard(tag)
                        count += 1
                    candidate.disabled_flags.discard(tag)
            counts[target_id] = count
        if self._step_silent(params, log):
            return
        if log:
            for target_id in targets:
                self.log_msg(self._format_step_log(
                    log, target=self.pn(target_id), source=self.pn(player_id),
                    count=counts.get(target_id, 0),
                ))
            return
        zone_desc = '/'.join(self._zone_log_label(zone_name) for zone_name in zone_names)
        for target_id in targets:
            self.log_msg(
                f"{self.pn(player_id)}使{self.pn(target_id)}{zone_desc}中的"
                f"{counts.get(target_id, 0)}张牌失去{self._card_flag_log_text(tag)}"
            )
        return
    summary = bool(
        params.get('summary')
        or params.get('summary_log')
        or str(params.get('log_mode', '') or '').strip().lower() == 'summary'
    )
    counts = {}
    for target_id in targets:
        ps = self.players[target_id]
        count = 0
        for zone_name in zone_names:
            for candidate in self._player_zone_cards(ps, zone_name) or ():
                if candidate is None:
                    continue
                if card_type_filter and getattr(candidate, 'card_type', '') != card_type_filter:
                    continue
                if tag not in candidate.flags:
                    candidate.instance_flags.add(tag)
                    candidate.disabled_flags.discard(tag)
                    count += 1
        counts[target_id] = count
    if self._step_silent(params, log):
        return
    if log:
        for target_id in targets:
            self.log_msg(self._format_step_log(
                log,
                target=self.pn(target_id),
                source=self.pn(player_id),
                count=counts.get(target_id, 0),
                amount=counts.get(target_id, 0),
            ))
        return
    type_desc = self._card_type_log_label(card_type_filter)
    for target_id in targets:
        count = counts.get(target_id, 0)
        if summary:
            tag_desc = self._card_flag_log_label(tag)
            self.log_msg(f"{self.pn(player_id)}使{self.pn(target_id)}的{count}张{type_desc}获得{tag_desc}")
            continue
        zone_desc = self._zone_log_label(zone_names[0])
        flag_text = self._card_flag_log_text(tag)
        self.log_msg(
            f"{self.pn(player_id)}使{self.pn(target_id)}{zone_desc}中的"
            f"{count}张{type_desc}获得{flag_text}"
        )
