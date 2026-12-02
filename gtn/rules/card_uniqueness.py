"""Unique-card ownership and the opening team-unique rule for PvP."""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from types import MethodType
from typing import TYPE_CHECKING

from cards import CARD_DEFS, CardDef, CardInstance
from gtn.rules.card_flags import effective_card_flags, normalize_card_flag

if TYPE_CHECKING:
    from game_engine import GameEngine
    from game_engine_2v2 import GameEngine2v2
    from gtn.rules.game_engine_state import PlayerState


def _active_piles(player: PlayerState) -> tuple[list[CardInstance], ...]:
    return player.hand, player.deck, player.discard


def _plain_definition_flags(card: CardInstance | None) -> set[object] | None:
    if type(card) is not CardInstance:
        return None
    definition = card.card_def
    if type(definition) is not CardDef:
        return None
    flags = getattr(definition, 'flags', None)
    added = getattr(card, 'instance_flags', None)
    modifiers = getattr(card, 'setup_modifiers', None)
    disabled = getattr(card, 'disabled_flags', None)
    if (type(flags) is set and type(added) is set and not added
            and type(modifiers) is set and not modifiers and type(disabled) is set and not disabled):
        return flags
    return None


def _definition_has_flag(flags: set[object], flag: str, memo: dict[str, bool] | None = None) -> bool | None:
    matched = False
    for raw in flags:
        # Non-string values use full normalization even after a match.
        if type(raw) is not str:
            return None
        if not matched:
            if memo is None:
                matched = normalize_card_flag(raw) == flag
            else:
                matches = memo.get(raw)
                if matches is None:
                    matches = normalize_card_flag(raw) == flag
                    memo[raw] = matches
                matched = matches
    return matched


def has_uniqueness_flag(self: GameEngine, card: CardInstance | None, *, team: bool = False) -> bool:
    flag = 'team_unique' if team else 'unique'
    effective_flags = self._effective_card_flags
    if type(effective_flags) is MethodType and effective_flags.__func__ is effective_card_flags:
        flags = _plain_definition_flags(card)
        if flags is not None:
            matches = _definition_has_flag(flags, flag)
            if matches is not None:
                return matches
    return flag in effective_flags(card)


def _uniqueness_lookup(self: GameEngine, *, team: bool = False) -> Callable[[CardInstance], bool]:
    """Cache normalized flag names while still reading each card's live flags."""
    direct_check = self._has_uniqueness_flag
    effective_flags = self._effective_card_flags
    flag = 'team_unique' if team else 'unique'

    def check_live(card: CardInstance) -> bool:
        if team:
            return self._has_uniqueness_flag(card, team=True)
        return self._has_uniqueness_flag(card)

    if (type(direct_check) is not MethodType or direct_check.__func__ is not has_uniqueness_flag
            or type(effective_flags) is not MethodType or effective_flags.__func__ is not effective_card_flags):
        return check_live

    memo: dict[str, bool] | None = {}

    def check(card: CardInstance) -> bool:
        nonlocal memo
        if memo is not None:
            flags = _plain_definition_flags(card)
            if flags is not None:
                if not flags:
                    return False
                matches = _definition_has_flag(flags, flag, memo)
                if matches is not None:
                    return matches
        # Custom cards and legacy overlays use the authoritative live lookup.
        memo = None
        return check_live(card)

    return check


def iter_player_owned_cards(self: GameEngine, player_id: int) -> Iterator[CardInstance]:
    if not (0 <= player_id < len(self.players)):
        return
    ps = self.players[player_id]
    for zone in (*_active_piles(ps), ps.exile):
        for owned in list(zone or []):
            if isinstance(owned, CardInstance):
                yield owned
    for equipment in list(ps.equipment or []):
        owned = getattr(equipment, 'card_instance', None)
        if isinstance(owned, CardInstance):
            yield owned


def player_owns_card_def(
    self: GameEngine,
    player_id: int,
    def_id: str,
    *,
    excluding_instance_id: int | None = None,
    excluding_card: CardInstance | None = None,
) -> bool:
    for owned in self._iter_player_owned_cards(player_id) or ():
        if excluding_card is not None:
            if owned is excluding_card:
                continue
        elif excluding_instance_id is not None and int(getattr(owned, 'instance_id', -1)) == int(excluding_instance_id):
            continue
        if getattr(owned, 'def_id', None) == def_id:
            return True
    return False


def can_normally_acquire_card(self: GameEngine, player_id: int, card: CardInstance | None) -> bool:
    if card is None or not self._has_uniqueness_flag(card):
        return True
    return not self._player_owns_card_def(
        player_id,
        card.def_id,
        excluding_card=card,
    )


def forced_unique_copy_needs_penalty(
    self: GameEngine,
    player_id: int,
    copied_card: CardInstance | None,
    *,
    source_owned: bool = False,
) -> bool:
    if copied_card is None or not self._has_uniqueness_flag(copied_card):
        return False
    return bool(
        source_owned
        or self._player_owns_card_def(
            player_id,
            copied_card.def_id,
            excluding_card=copied_card,
        )
    )


def exile_unique_duplicate_grant_void(
    self: GameEngine,
    player_id: int,
    card: CardInstance,
    message: str | None = None,
    *,
    remove_owned: bool = True,
) -> bool:
    """2026-10-19 设计：获得唯一牌时若已拥有同名牌——新获得的副本放逐，
    一张虚空加入手中（取代旧规则"保留副本+虚空进牌组/直接没收"）。"""
    if not (0 <= player_id < len(self.players)) or card is None:
        return False
    if remove_owned:
        self._remove_owned_card_instance(player_id, card)
    self._put_card_in_exile(player_id, card, trigger=False)
    from gtn.rules.card_declarations import VOID_CARD_ID

    void_def_id = self._void_resolve_card_def_id(VOID_CARD_ID)
    if not void_def_id or void_def_id not in CARD_DEFS:
        self.log_msg(f"{self.pn(player_id)}已拥有唯一牌{card.name_cn}，新获得的副本被放逐")
        return True
    self.players[player_id].add_to_hand(CardInstance(void_def_id))
    self.log_msg(message or (
        f"{self.pn(player_id)}已拥有唯一牌{card.name_cn}，"
        "新获得的副本被放逐，将1张虚空加入手中"
    ))
    return True


def apply_forced_unique_copy_penalty(
    self: GameEngine,
    player_id: int,
    copied_card: CardInstance | None,
    *,
    source_owned: bool = False,
    message: str | None = None,
) -> bool:
    if not self._forced_unique_copy_needs_penalty(
        player_id,
        copied_card,
        source_owned=source_owned,
    ):
        return False
    # 2026-10-19 设计：不再保留额外副本——副本放逐 + 虚空加入手中。
    return self._exile_unique_duplicate_grant_void(player_id, copied_card, message=message)


def add_forced_copy_to_hand(
    self: GameEngine,
    player_id: int,
    copied_card: CardInstance,
    *,
    source_owned: bool = False,
    trigger_enter_hand: bool = True,
) -> bool:
    needs_penalty = self._forced_unique_copy_needs_penalty(
        player_id,
        copied_card,
        source_owned=source_owned,
    )
    self.players[player_id].add_to_hand(
        copied_card,
        trigger_enter_hand=trigger_enter_hand,
    )
    if needs_penalty:
        self._apply_forced_unique_copy_penalty(
            player_id,
            copied_card,
            source_owned=True,
        )
    return needs_penalty


def remove_owned_card_instance(self: GameEngine, player_id: int, card: CardInstance) -> bool:
    if not (0 <= player_id < len(self.players)):
        return False
    ps = self.players[player_id]
    # 快照复制可能沿用 instance_id。目标对象仍在区域内时必须先按身份移除，
    # 否则会把同编号的原始卡删掉、把真正的重复副本留下来。
    for zone in (*_active_piles(ps), ps.exile):
        for index, owned in enumerate(list(zone or [])):
            if owned is card:
                del zone[index]
                return True
    for index, equipment in enumerate(list(ps.equipment or [])):
        if getattr(equipment, 'card_instance', None) is card:
            self._cleanup_equipment_derived_effects(player_id, equipment, run_destroy_event=False)
            del ps.equipment[index]
            self._refresh_equipment_derived_player_flags(player_id)
            self._refresh_hand_limit_bonuses()
            return True
    # 选择窗口等流程可能只持有反序列化后的引用，此时再按实例编号定位。
    for zone in (*_active_piles(ps), ps.exile):
        for index, owned in enumerate(list(zone or [])):
            if getattr(owned, 'instance_id', None) == getattr(card, 'instance_id', None):
                del zone[index]
                return True
    for index, equipment in enumerate(list(ps.equipment or [])):
        owned = getattr(equipment, 'card_instance', None)
        if owned is not None and getattr(owned, 'instance_id', None) == getattr(card, 'instance_id', None):
            self._cleanup_equipment_derived_effects(player_id, equipment, run_destroy_event=False)
            del ps.equipment[index]
            self._refresh_equipment_derived_player_flags(player_id)
            self._refresh_hand_limit_bonuses()
            return True
    return False


def enforce_unique_cards_for_player(
    self: GameEngine, player_id: int, preferred_card: CardInstance | None = None,
) -> bool:
    """同名唯一牌在可用区域最多保留一张，多余副本放逐并补偿虚空。

    放逐区是重复副本的处理终点，不参与全局扫描，避免每次结算都重复补偿。
    """
    if not (0 <= player_id < len(self.players)):
        return False
    if preferred_card is None:
        ps = self.players[player_id]
        active_cards = [
            owned
            for zone in _active_piles(ps)
            for owned in list(zone or [])
            if isinstance(owned, CardInstance)
        ]
        active_cards.extend(
            equipment.card_instance
            for equipment in list(ps.equipment or [])
            if isinstance(getattr(equipment, 'card_instance', None), CardInstance)
        )
        seen_def_ids = set()
        has_unique_flag = _uniqueness_lookup(self)
        for owned in active_cards:
            if not has_unique_flag(owned):
                continue
            if owned.def_id in seen_def_ids:
                self._enforce_unique_cards_for_player(player_id, preferred_card=owned)
                # Exile and enter-hand callbacks can change later cards or flags.
                has_unique_flag = _uniqueness_lookup(self)
            else:
                seen_def_ids.add(owned.def_id)
        return True
    if not self._has_uniqueness_flag(preferred_card):
        return True
    if not self._player_owns_card_def(
        player_id,
        preferred_card.def_id,
        excluding_card=preferred_card,
    ):
        return True
    removed = self._remove_owned_card_instance(player_id, preferred_card)
    if removed:
        self._exile_unique_duplicate_grant_void(player_id, preferred_card, remove_owned=False)
    return not removed


def enforce_unique_cards_for_all(self: GameEngine) -> None:
    for pid in range(len(self.players)):
        self._enforce_unique_cards_for_player(pid)


def enforce_team_unique_cards(self: GameEngine2v2) -> None:
    for team in self.teams:
        grouped = {}
        has_unique_flag = _uniqueness_lookup(self, team=True)
        for pid in team:
            ps = self.players[pid]
            for zone in _active_piles(ps):
                for card in list(zone):
                    if has_unique_flag(card):
                        grouped.setdefault(card.def_id, []).append((pid, zone, card))
        for _def_id, entries in grouped.items():
            if len(entries) <= 1:
                continue
            keep = random.choice(entries)
            for pid, zone, card in entries:
                if (pid, zone, card) == keep:
                    continue
                if card in zone:
                    zone.remove(card)
                    self.players[pid].exile.append(card)
                    self.log_msg(f"{self.pn(pid)}的{card.name_cn}因队伍独一被放逐")
