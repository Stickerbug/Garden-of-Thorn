"""Loadout selection and snapshots for hosted multiplayer rooms.

The host owns participant lookup, card-pool validation, and the lifecycle of
rooms and matches. Resolve its live bindings at their original use sites,
including calls between these operations, to preserve host overrides.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from mod_loader import Mod, V2Mod

    from .mod_loadout_runtime import BuildModLoadout
    from .room import GameRoom


_Payload = dict[str, Any]
_PlayersOrSids = Iterable[_Payload | str] | None
_CasualLoadout = tuple[_Payload, _Payload, list[str]]


def _community_loadout_hint(profile: _Payload) -> _Payload:
    return {
        'mod_source': profile.get('mod_source', 'official') or 'official',
        'community_mods': list(profile.get('community_mods', []) or []),
        'community_mod_url': profile.get('community_mod_url', '') or '',
        'community_mod_hash': profile.get('community_mod_hash', '') or '',
        'community_mod_name': profile.get('community_mod_name', '') or '',
    }


class _SharedSignature(Protocol):
    def __call__(self, profile_or_player: _Payload | None, include_entertainment: bool = True) -> tuple[
        tuple[str, ...], tuple[str, ...],
    ]: ...


class _SameSharedPreference(Protocol):
    def __call__(self, players_or_sids: _PlayersOrSids, include_entertainment: bool = True) -> bool: ...


class _BuildCasualLoadout(Protocol):
    def __call__(
        self, player: _Payload | None, disabled_mods: object = None,
        community_payload: _Payload | None = None, match_mode: str | None = None,
    ) -> _CasualLoadout: ...


class _ApplyModLoadout(Protocol):
    def __call__(
        self, player: _Payload, loadout: _Payload, community_fields: _Payload, /, *,
        preferred_disabled_mods: list[str],
    ) -> None: ...


@dataclass(frozen=True)
class RoomMatchLoadoutPorts:
    """Getters for the registries, policies, and overrides supplied by app."""

    player_mod_unlock_state: Callable[[], Callable[[_Payload], _Payload]]
    entertainment_mod_filenames: Callable[[], Callable[[], Collection[str]]]
    casual_shared_mod_profile: Callable[[], Callable[[_Payload | None], _Payload]]
    players: Callable[[], Mapping[str, _Payload]]
    casual_shared_mod_signature: Callable[[], _SharedSignature]
    normalize_pvp_match_mode: Callable[[], Callable[[object], str]]
    mod_draw_match_modes: Callable[[], Collection[str]]
    same_casual_shared_mod_preference: Callable[[], _SameSharedPreference]
    player_loadout_hash: Callable[[], Callable[[_Payload | None], str]]
    player_match_mode: Callable[[], Callable[[_Payload], str]]
    pvp_match_mode_parts: Callable[[], Callable[[str], tuple[str, str, str]]]
    normalize_disabled_mods: Callable[[], Callable[[object], list[str]]]
    official_mod_filenames: Callable[[], Callable[[], Collection[str]]]
    load_all_mods: Callable[[], Callable[[], list[Mod | V2Mod]]]
    resolve_community_loadout: Callable[[], Callable[[_Payload], tuple[_Payload, list[Mod | V2Mod]]]]
    build_mod_loadout: Callable[[], BuildModLoadout]
    build_casual_mode_loadout: Callable[[], _BuildCasualLoadout]
    apply_mod_loadout_to_player: Callable[[], _ApplyModLoadout]
    deepcopy: Callable[[], Callable[[Any], Any]]
    validated_match_allowed_card_ids: Callable[[], Callable[[_Payload, str], set[str]]]
    capture_room_match_loadout: Callable[[], Callable[[GameRoom, _Payload], _Payload]]
    apply_runtime_content_filter: Callable[[], Callable[[set[str], str], set[str]]]
    room_match_mode: Callable[[], Callable[[GameRoom], str]]
    vanilla_mod_filename: Callable[[], str]
    runtime_card_pool_issue: Callable[[], Callable[[set[str], str], str]]
    apply_v2_loadout_to_engine: Callable[[], Callable[[Any, _Payload, str], None]]


class RoomMatchLoadoutRuntime:
    def __init__(self, ports: RoomMatchLoadoutPorts) -> None:
        self._ports = ports

    def _catalog_filenames(self) -> list[str]:
        return [
            str(getattr(mod, 'filename', '') or '')
            for mod in self._ports.load_all_mods()()
            if getattr(mod, 'filename', None)
        ]

    def casual_shared_mod_profile(self, player):
        """Return the (official-independent) entertainment/community selection."""
        player = player or {}
        state = self._ports.player_mod_unlock_state()(player)
        entertainment = set(player.get('entertainment_mods') or [])
        if not state.get('entertainment_unlocked'):
            entertainment = set()
        entertainment = sorted(entertainment.intersection(self._ports.entertainment_mod_filenames()()))
        community_mods = []
        if state.get('community_unlocked') and str(player.get('mod_source') or 'official') == 'community':
            for entry in list(player.get('community_mods') or []):
                if not isinstance(entry, dict):
                    continue
                sha256 = str(entry.get('sha256') or '').strip().lower()
                public_url = str(entry.get('public_url') or '').strip()
                if not sha256 or not public_url:
                    continue
                community_mods.append({
                    'public_url': public_url,
                    'sha256': sha256,
                    'name': str(entry.get('name') or '').strip(),
                    'uploaded_at': str(entry.get('uploaded_at') or '').strip(),
                })
            community_mods.sort(key=lambda item: item['sha256'])
        return {
            'entertainment_mods': entertainment,
            'community_mods': community_mods,
            'community_mod_hash': str(player.get('community_mod_hash') or '') if community_mods else '',
            'community_mod_url': str(player.get('community_mod_url') or '') if community_mods else '',
            'community_mod_name': str(player.get('community_mod_name') or '') if community_mods else '',
            'mod_source': 'community' if community_mods else 'official',
        }


    def casual_shared_mod_signature(self, profile_or_player, include_entertainment=True):
        source = profile_or_player or {}
        if 'entertainment_mods' in source or 'community_mods' in source:
            profile = source
        else:
            profile = self._ports.casual_shared_mod_profile()(source)
        community_hashes = tuple(sorted(
            str(entry.get('sha256') or '').strip().lower()
            for entry in (profile.get('community_mods') or [])
            if isinstance(entry, dict) and str(entry.get('sha256') or '').strip()
        ))
        # include_entertainment=False：天梯抽选用——娱乐模组在天梯被自动禁用，
        # 玩家各自的娱乐选择差异不应挡住天梯匹配，只比对社区模组
        entertainment = (
            tuple(sorted(str(name) for name in (profile.get('entertainment_mods') or []) if name))
            if include_entertainment else ()
        )
        return (entertainment, community_hashes)


    def same_casual_shared_mod_preference(self, players_or_sids, include_entertainment=True):
        signatures = []
        for item in players_or_sids or ():
            player = self._ports.players().get(item) if isinstance(item, str) else item
            if not player:
                return False
            signatures.append(self._ports.casual_shared_mod_signature()(player, include_entertainment=include_entertainment))
        return bool(signatures) and all(signature == signatures[0] for signature in signatures)


    def same_match_mod_preference(self, match_mode, players_or_sids):
        canonical = self._ports.normalize_pvp_match_mode()(match_mode)
        if canonical in self._ports.mod_draw_match_modes():
            return self._ports.same_casual_shared_mod_preference()(
                players_or_sids,
                include_entertainment=not canonical.startswith('ranked_'),
            )
        hashes = []
        for item in players_or_sids or ():
            player = self._ports.players().get(item) if isinstance(item, str) else item
            if not player:
                return False
            hashes.append(self._ports.player_loadout_hash()(player))
        return bool(hashes) and all(value == hashes[0] for value in hashes)


    def build_casual_mode_loadout(
        self,
        player,
        disabled_mods=None,
        community_payload=None,
        match_mode=None,
    ):
        """Build the lobby-side casual loadout used before the room draw."""
        player = player or {}
        canonical_match_mode = self._ports.normalize_pvp_match_mode()(match_mode or self._ports.player_match_mode()(player))
        engine_mode, _, _ = self._ports.pvp_match_mode_parts()(canonical_match_mode)
        requested_disabled = self._ports.normalize_disabled_mods()(
            player.get('preferred_disabled_mods', player.get('disabled_mods', []))
            if disabled_mods is None else disabled_mods
        )
        payload = dict(community_payload or {})
        if not payload:
            payload = _community_loadout_hint(player)
        payload['_runtime_mode'] = engine_mode
        payload['_match_mode'] = canonical_match_mode
        state = self._ports.player_mod_unlock_state()(player)
        # 2026-10-27 娱乐模式解禁：娱乐1v1/2v2 全部官方模组可用（天梯仍按段位门槛，
        # 见 mod_unlocks.rank_tier_state）。
        if canonical_match_mode in ('casual_1v1', 'casual_2v2'):
            state = dict(state)
            state['unlocked_official'] = list(self._ports.official_mod_filenames()())
            state['entertainment_unlocked'] = True
        all_filenames = self._catalog_filenames()
        all_filename_set = set(all_filenames)
        requested_disabled_set = set(requested_disabled)
        requested_enabled = {
            name for name in all_filenames
            if name and name not in requested_disabled_set
        }
        enabled_entertainment = (
            requested_enabled.intersection(self._ports.entertainment_mod_filenames()())
            if state.get('entertainment_unlocked')
            else set()
        )
        enabled_official = {
            name for name in (state.get('unlocked_official') or [])
            if name in all_filename_set
        }
        keep_enabled = enabled_official.union(enabled_entertainment)
        disabled = sorted(name for name in all_filenames if name and name not in keep_enabled)
        if not state.get('community_unlocked'):
            payload.update({
                'mod_source': 'official',
                'community_mods': [],
                'community_mod_url': '',
                'community_mod_hash': '',
                'community_mod_name': '',
            })
        community_fields, community_mod = self._ports.resolve_community_loadout()(payload)
        loadout = self._ports.build_mod_loadout()(
            disabled,
            community_mod=community_mod,
            community_hash=community_fields.get('community_mod_hash', ''),
            runtime_mode=engine_mode,
            match_mode=canonical_match_mode,
        )
        return community_fields, loadout, requested_disabled


    def _apply_casual_room_loadout_locked(
        self, room: GameRoom, shared_profile: _Payload, official_enabled: Iterable[str],
    ) -> _Payload:
        payload = _community_loadout_hint(shared_profile)
        payload['_runtime_mode'] = room.mode
        payload['_match_mode'] = room.match_mode
        community_fields, community_mod = self._ports.resolve_community_loadout()(payload)
        all_filenames = self._catalog_filenames()
        keep_enabled = {self._ports.vanilla_mod_filename()}
        keep_enabled.update(name for name in official_enabled if name)
        keep_enabled.update(str(name) for name in (shared_profile.get('entertainment_mods') or []) if name)
        disabled = sorted(name for name in all_filenames if name and name not in keep_enabled)
        loadout = self._ports.build_mod_loadout()(
            disabled,
            community_mod=community_mod,
            community_hash=community_fields.get('community_mod_hash', ''),
            runtime_mode=room.mode,
            match_mode=room.match_mode,
        )
        allowed = set(loadout['allowed_card_ids'])
        pool_issue = self._ports.runtime_card_pool_issue()(allowed, room.mode)
        if pool_issue:
            raise ValueError(pool_issue)
        room.engine.allowed_card_ids = allowed
        room.match_allowed_card_ids = frozenset(allowed)
        profile = {
            'disabled_mods': list(loadout['disabled_mods']),
            'preferred_disabled_mods': list(loadout['disabled_mods']),
            'mods_hash': loadout['mods_hash'],
            'loadout_hash': loadout['loadout_hash'],
            'v2_loadout_hash': loadout.get('v2_loadout_hash', ''),
            'v2_load_order': list(loadout.get('v2_load_order', []) or []),
            'v2_mod_hashes': dict(loadout.get('v2_mod_hashes', {}) or {}),
            'v2_ui_components': self._ports.deepcopy()(loadout.get('v2_ui_components', {}) or {}),
            'v2_loadout': loadout.get('v2_loadout'),
            'v2_tag_defs': self._ports.deepcopy()(loadout.get('v2_tag_defs', {}) or {}),
            'v2_status_defs': self._ports.deepcopy()(loadout.get('v2_status_defs', {}) or {}),
            'v2_opening_event_defs': self._ports.deepcopy()(loadout.get('v2_opening_event_defs', {}) or {}),
            'mods_list': list(loadout.get('mods_list', []) or []),
            'entertainment_mods': list(loadout.get('entertainment_mods', []) or []),
            'allowed_card_ids': set(allowed),
            'mod_source': community_fields.get('mod_source', 'official') or 'official',
            'community_mod_url': community_fields.get('community_mod_url', '') or '',
            'community_mod_hash': community_fields.get('community_mod_hash', '') or '',
            'community_mod_name': community_fields.get('community_mod_name', '') or '',
            'community_mods': self._ports.deepcopy()(community_fields.get('community_mods', []) or []),
        }
        self._ports.capture_room_match_loadout()(room, profile)
        self._ports.apply_v2_loadout_to_engine()(room.engine, profile, room.mode)
        room.casual_final_official_mods = list(official_enabled)
        return loadout


    def apply_casual_mode_loadout_to_player(self, player, disabled_mods=None, community_payload=None, match_mode=None):
        community_fields, loadout, requested_disabled = self._ports.build_casual_mode_loadout()(
            player,
            disabled_mods=disabled_mods,
            community_payload=community_payload,
            match_mode=match_mode,
        )
        self._ports.apply_mod_loadout_to_player()(
            player,
            loadout,
            community_fields,
            preferred_disabled_mods=requested_disabled,
        )
        return community_fields, loadout


    def player_mod_match_payload(self, player):
        player = player or {}
        return {
            'disabled_mods': list(player.get('disabled_mods', []) or []),
            'mod_source': player.get('mod_source', 'official') or 'official',
            'community_mods': list(player.get('community_mods', []) or []),
            'community_mod_url': player.get('community_mod_url', '') or '',
            'community_mod_hash': player.get('community_mod_hash', '') or '',
            'community_mod_name': player.get('community_mod_name', '') or '',
            'loadout_hash': self._ports.player_loadout_hash()(player),
            'mods_list': list(player.get('mods_list', []) or []),
            'entertainment_mods': list(player.get('entertainment_mods', []) or []),
        }


    def capture_room_match_loadout(self, room, player):
        player = player or {}
        allowed = getattr(getattr(room, 'engine', None), 'allowed_card_ids', None)
        if allowed is None:
            allowed = player.get('allowed_card_ids')
        if allowed is None:
            raise ValueError('房间缺少本局卡池快照，请返回大厅后重新开始')
        snapshot = {
            'disabled_mods': list(player.get('disabled_mods', []) or []),
            'mods_hash': player.get('mods_hash', '') or '',
            'loadout_hash': self._ports.player_loadout_hash()(player),
            'v2_loadout_hash': player.get('v2_loadout_hash', '') or '',
            'v2_load_order': list(player.get('v2_load_order', []) or []),
            'v2_mod_hashes': dict(player.get('v2_mod_hashes', {}) or {}),
            'v2_ui_components': self._ports.deepcopy()(player.get('v2_ui_components', {}) or {}),
            'v2_loadout': player.get('v2_loadout'),
            'v2_tag_defs': self._ports.deepcopy()(player.get('v2_tag_defs', {}) or {}),
            'v2_status_defs': self._ports.deepcopy()(player.get('v2_status_defs', {}) or {}),
            'v2_opening_event_defs': self._ports.deepcopy()(player.get('v2_opening_event_defs', {}) or {}),
            'mods_list': list(player.get('mods_list', []) or []),
            'entertainment_mods': list(player.get('entertainment_mods', []) or []),
            'allowed_card_ids': set(allowed),
            'mod_source': player.get('mod_source', 'official') or 'official',
            'community_mod_url': player.get('community_mod_url', '') or '',
            'community_mod_hash': player.get('community_mod_hash', '') or '',
            'community_mod_name': player.get('community_mod_name', '') or '',
            'community_mods': self._ports.deepcopy()(player.get('community_mods', []) or []),
        }
        room.match_allowed_card_ids = frozenset(allowed)
        room.match_mod_profile = snapshot
        return snapshot


    def resolve_room_rematch_loadout(self, room):
        allowed = getattr(room, 'match_allowed_card_ids', None)
        if allowed is None:
            allowed = getattr(getattr(room, 'engine', None), 'allowed_card_ids', None)

        profile = dict(getattr(room, 'match_mod_profile', {}) or {})
        fallback_player = None
        if not profile or allowed is None:
            for psid in getattr(room, 'player_sids', []) or []:
                if psid in self._ports.players():
                    fallback_player = self._ports.players()[psid]
                    break

        if allowed is None:
            if not fallback_player:
                raise ValueError('房间缺少本局卡池快照，请返回大厅后重新开始')
            allowed = self._ports.validated_match_allowed_card_ids()(fallback_player, room.mode)

        if not profile:
            if not fallback_player:
                raise ValueError('房间缺少本局模组快照，请返回大厅后重新开始')
            profile = self._ports.capture_room_match_loadout()(room, fallback_player)
        else:
            room.match_allowed_card_ids = frozenset(allowed)

        return self._ports.apply_runtime_content_filter()(set(allowed), room.mode), profile


    def casual_room_shared_profile_for_room(self, room):
        profile = getattr(room, 'casual_shared_mod_profile', None)
        if isinstance(profile, dict):
            return self._ports.deepcopy()(profile)
        # 天梯抽选：娱乐模组自动禁用，只比社区模组；娱乐模式仍全量比对
        include_entertainment = not str(self._ports.room_match_mode()(room) or '').startswith('ranked_')
        shared_profiles = [
            self._ports.casual_shared_mod_profile()(self._ports.players().get(psid, {}))
            for psid in (getattr(room, 'player_sids', []) or [])
        ]
        if not shared_profiles:
            return {}
        reference = shared_profiles[0]
        if any(
            self._ports.casual_shared_mod_signature()(item, include_entertainment=include_entertainment)
            != self._ports.casual_shared_mod_signature()(reference, include_entertainment=include_entertainment)
            for item in shared_profiles[1:]
        ):
            raise ValueError('娱乐模组或社区模组选择不一致')
        return reference
