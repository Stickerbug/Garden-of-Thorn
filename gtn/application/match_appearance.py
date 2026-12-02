"""Resolve seat cosmetics and attach them to each match state view."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from sqlite3 import Connection
from typing import Any, Protocol, TypedDict


_Profile = Mapping[str, Any]
_Skin = dict[str, Any]
_Look = dict[str, float]


class _MatchSkinPayload(TypedDict):
    player_skins: list[_Skin]
    player_skin_looks: list[_Look]
    player_avatar_kinds: list[str]
    player_card_skins: list[str]


class _CardSkinLookup(Protocol):
    def __call__(self, profile: _Profile, *, connect: Callable[[], Connection] | None = None) -> str: ...


@dataclass(frozen=True)
class MatchAppearancePorts:
    profile: Callable[[object, str], _Profile]
    skin_config: Callable[[object], _Skin]
    skin_look: Callable[[object], _Look]
    avatar_kind: Callable[[object], str]
    connect: Callable[[], Connection]
    equipped_card_skin: Callable[[Connection, int], str]
    card_skin_for_profile: _CardSkinLookup
    shared_payload: Callable[[object], _MatchSkinPayload]
    default_skin: Callable[[], _Skin]
    default_look: Callable[[], _Look]


def public_avatar_kind(value: object) -> str:
    return 'phelren' if str(value or '').strip().lower() == 'phelren' else ''


def _assign_skin(
    target: object, seat: int, skins: list[_Skin], looks: list[_Look],
    avatar_kinds: list[str] | None = None,
) -> None:
    if isinstance(target, dict) and 0 <= seat < len(skins):
        target['skin'] = skins[seat]
        target['skin_look'] = looks[seat]
        if avatar_kinds is not None:
            target['avatar_kind'] = avatar_kinds[seat]


class MatchAppearance:
    def __init__(self, ports: MatchAppearancePorts) -> None:
        self._ports = ports

    def card_skin_for_profile(self, profile: _Profile, *, connect: Callable[[], Connection] | None = None) -> str:
        skin_id = str(profile.get('card_skin') or '').strip()
        if skin_id:
            return skin_id
        uid = profile.get('user_id')
        if uid:
            try:
                with (self._ports.connect if connect is None else connect)() as conn:
                    return self._ports.equipped_card_skin(conn, uid)
            except Exception:
                return ''
        return ''

    def player_card_skin_for_sid(self, sid: str, room: object = None) -> str:
        return self._ports.card_skin_for_profile(self._ports.profile(room, sid))

    def player_skin_for_sid(self, sid: str, room: object = None) -> _Skin:
        return self._ports.skin_config(self._ports.profile(room, sid).get('skin'))

    def player_skin_look_for_sid(self, sid: str, room: object = None) -> _Look:
        return self._ports.skin_look(self._ports.profile(room, sid).get('skin_look'))

    def player_avatar_kind_for_sid(self, sid: str, room: object = None) -> str:
        return self._ports.avatar_kind(self._ports.profile(room, sid).get('avatar_kind'))

    def build_player_skin_payload(
        self, room: object, *, profiles: Iterable[_Profile] | None = None,
    ) -> _MatchSkinPayload:
        if profiles is None:
            profiles = [self._ports.profile(room, sid) for sid in getattr(room, 'player_sids', []) or []]
        skin_connection = None

        def connect_for_skin() -> Connection:
            nonlocal skin_connection
            if skin_connection is None:
                skin_connection = self._ports.connect()
            return skin_connection

        try:
            return {
                'player_skins': [self._ports.skin_config(profile.get('skin')) for profile in profiles],
                'player_skin_looks': [self._ports.skin_look(profile.get('skin_look')) for profile in profiles],
                'player_avatar_kinds': [self._ports.avatar_kind(profile.get('avatar_kind')) for profile in profiles],
                # Keep each SELECT independent and in seat order while reusing its connection.
                'player_card_skins': [self._ports.card_skin_for_profile(profile, connect=connect_for_skin) for profile in profiles],
            }
        finally:
            if skin_connection is not None:
                skin_connection.close()

    def inject_player_skins(
        self, state: object, room: object, perspective: Any, shared_payload: _MatchSkinPayload | None = None,
    ) -> Any:
        if not isinstance(state, dict) or room is None:
            return state
        payload = shared_payload or self._ports.shared_payload(room)
        player_skins = list(payload['player_skins'])
        player_skin_looks = list(payload['player_skin_looks'])
        player_avatar_kinds = list(payload['player_avatar_kinds'])
        state['player_skins'] = player_skins
        state['player_skin_looks'] = player_skin_looks
        state['player_avatar_kinds'] = player_avatar_kinds
        state['player_card_skins'] = list(payload['player_card_skins'])
        try:
            pidx = int(perspective)
        except (TypeError, ValueError):
            pidx = -1
        if 0 <= pidx < len(player_skins):
            _assign_skin(state.get('you'), pidx, player_skins, player_skin_looks, player_avatar_kinds)
        if getattr(room, 'mode', '') == '2v2':
            engine = getattr(room, 'engine', None)
            teammate_id = getattr(engine, 'get_teammate', lambda _p: -1)(pidx) if pidx >= 0 else -1
            enemy_ids = getattr(engine, 'get_all_enemies', lambda _p: [])(pidx) if pidx >= 0 else []
            _assign_skin(state.get('teammate'), teammate_id, player_skins, player_skin_looks, player_avatar_kinds)
            opponent = state.get('opponent')
            if isinstance(opponent, dict) and len(enemy_ids) > 0:
                _assign_skin(opponent, enemy_ids[0], player_skins, player_skin_looks, player_avatar_kinds)
            opponent2 = state.get('opponent2')
            if isinstance(opponent2, dict) and len(enemy_ids) > 1:
                _assign_skin(opponent2, enemy_ids[1], player_skins, player_skin_looks, player_avatar_kinds)
        else:
            _assign_skin(state.get('opponent'), 1 - pidx, player_skins, player_skin_looks, player_avatar_kinds)
        return state

    def inject_solo_skins(
        self, state: object, owner_skin: object = None, perspective: Any = 0, owner_card_skin: object = '',
    ) -> Any:
        if not isinstance(state, dict):
            return state
        skins = [self._ports.skin_config(owner_skin), dict(self._ports.default_skin())]
        looks = [dict(self._ports.default_look()), dict(self._ports.default_look())]
        state['player_skins'] = skins
        state['player_skin_looks'] = looks
        # Training opponents use the player's card frame and back.
        own_skin = str(owner_card_skin or '').strip()
        state['player_card_skins'] = [own_skin, own_skin]
        try:
            pidx = int(perspective)
        except (TypeError, ValueError):
            pidx = 0
        _assign_skin(state.get('you'), pidx, skins, looks)
        _assign_skin(state.get('opponent'), 1 - pidx, skins, looks)
        return state
