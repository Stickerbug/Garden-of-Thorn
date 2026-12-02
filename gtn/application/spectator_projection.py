"""Build a shared spectator frame and apply the selected-seat overlay."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, SupportsIndex, SupportsInt

from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.rules.player_projection import project_duel_state, project_team_state


SpectatorState = dict[str, object]
Perspective = str | bytes | bytearray | SupportsInt | SupportsIndex | None
SpectatorPlayerPresentation = tuple[str, object, dict[str, float], str, Mapping[str, object]]

_PLAYER_STATE_PROJECTORS = {
    GameEngine: ('1v1', 2, GameEngine.get_public_state, project_duel_state),
    GameEngine2v2: ('2v2', 4, GameEngine2v2.get_public_state, project_team_state),
}


class _SpectatorPlayer(Protocol):
    def to_dict(self, *, include_private: bool) -> SpectatorState: ...


class _SpectatorEngine(Protocol):
    @property
    def players(self) -> Sequence[_SpectatorPlayer]: ...

    def get_public_state(self, for_player: int, /) -> SpectatorState: ...

    def _redact_error_cards_from_payload(self, payload: SpectatorState, /) -> SpectatorState: ...


class SpectatorRoom(Protocol):
    @property
    def engine(self) -> _SpectatorEngine: ...

    @property
    def player_sids(self) -> Sequence[str]: ...

    @property
    def room_id(self) -> int | str: ...

    @property
    def mode(self) -> str: ...


@dataclass(frozen=True)
class SpectatorFramePorts:
    player_nickname: Callable[[SpectatorRoom, str, str], str]
    player_skin: Callable[[str, SpectatorRoom], object]
    player_skin_look: Callable[[str, SpectatorRoom], object]
    player_avatar_kind: Callable[[str, SpectatorRoom], str]
    player_is_admin: Callable[[str, SpectatorRoom], bool]
    player_special_fields: Callable[[str, SpectatorRoom], Mapping[str, object]]
    match_payload: Callable[[SpectatorRoom], Mapping[str, object]]
    match_key: Callable[[SpectatorRoom], str]
    spectator_count: Callable[[SpectatorRoom], int]
    spectator_players: Callable[[SpectatorRoom], Sequence[Mapping[str, object]]]
    spectator_chat_history: Callable[[SpectatorRoom], Mapping[str, object]]
    mod_payload: Callable[[SpectatorRoom], Mapping[str, object]]
    disconnect_state_payload: Callable[[SpectatorRoom], Mapping[str, object]]


def build_spectator_frame(
    room: SpectatorRoom, *, ports: SpectatorFramePorts, include_chat: bool = True,
    replace_seat_views: bool = False,
    player_presentation: Callable[[SpectatorRoom, str, str], SpectatorPlayerPresentation] | None = None,
) -> SpectatorState:
    """Capture state and metadata after the host has authorized spectating."""
    engine = room.engine
    get_public_state = engine.get_public_state
    projector = _PLAYER_STATE_PROJECTORS.get(type(engine)) if replace_seat_views else None
    base = None
    if projector is not None:
        mode, seats, original, project = projector
        if (
            room.mode == mode and len(room.player_sids) == len(engine.players) == seats
            and getattr(get_public_state, '__func__', None) is original
        ):
            # The selected-seat overlay supplies all seat views in a complete room.
            base = project(engine, 0, include_seat_views=False)
    if base is None:
        base = get_public_state(0)
    full_players = []
    if len(room.player_sids) != len(engine.players):
        player_presentation = None
    skin_looks = []
    avatar_kinds = []
    for i, ps in enumerate(engine.players):
        if i >= len(room.player_sids):
            break
        psid = room.player_sids[i]
        pdata = ps.to_dict(include_private=True)
        engine._redact_error_cards_from_payload(pdata)
        pdata['player_id'] = i
        if player_presentation is None:
            pdata['name'] = ports.player_nickname(room, psid, f'P{i + 1}')
            pdata['skin'] = ports.player_skin(psid, room)
            pdata['skin_look'] = ports.player_skin_look(psid, room)
            pdata['avatar_kind'] = ports.player_avatar_kind(psid, room)
            pdata['is_admin_player'] = ports.player_is_admin(psid, room)
            pdata.update(ports.player_special_fields(psid, room))
        else:
            name, skin, skin_look, avatar_kind, special = player_presentation(room, psid, f'P{i + 1}')
            pdata['name'] = name
            pdata['skin'] = skin
            pdata['skin_look'] = skin_look
            pdata['avatar_kind'] = avatar_kind
            pdata['is_admin_player'] = bool(special.get('is_admin_player'))
            pdata.update(special)
            skin_looks.append(dict(skin_look))
            avatar_kinds.append(avatar_kind)
        full_players.append(pdata)
    base['spectate_players'] = full_players
    if player_presentation is None:
        skin_looks = [ports.player_skin_look(psid, room) for psid in room.player_sids]
        avatar_kinds = [ports.player_avatar_kind(psid, room) for psid in room.player_sids]
    base['player_skin_looks'] = skin_looks
    base['player_avatar_kinds'] = avatar_kinds
    base['player_names'] = [p.get('name', f'P{i + 1}') for i, p in enumerate(full_players)]
    for i, pdata in enumerate(full_players):
        base[f'player{i + 1}_name'] = pdata.get('name', f'P{i + 1}')
    base['mode'] = room.mode
    base.update(ports.match_payload(room))
    base['room_id'] = room.room_id
    base['match_key'] = ports.match_key(room)
    base['spectator_count'] = ports.spectator_count(room)
    base['spectator_players'] = ports.spectator_players(room)
    # Live sends replace this slot with each recipient's late chat snapshot.
    base['room_chat_history'] = ports.spectator_chat_history(room) if include_chat else None
    base.update(ports.mod_payload(room))
    base.update(ports.disconnect_state_payload(room))
    if getattr(room, 'ai_match', False):
        base['ai_match'] = True
        base['ai_test'] = True
        base['ai_player_id'] = int(getattr(room, 'ai_player_id', 1))
        base['ai_policy_label'] = str(getattr(room, 'ai_policy_label', None) or 'Phelren V2.2')
    if getattr(engine, 'game_over', False) or getattr(engine, 'phase', None) == 'game_over':
        base['match_summary'] = getattr(room, '_match_summary', None)
    return base


def project_spectator_state(
    frame: Mapping[str, object],
    full_players: Sequence[SpectatorState],
    perspective: Perspective,
    *,
    mode: str,
    special_fields: Callable[[SpectatorState], SpectatorState],
    get_teammate: Callable[[int], int] | None = None,
    get_all_enemies: Callable[[int], Iterable[int]] | None = None,
) -> SpectatorState:
    """Return a fresh top-level state; nested snapshots are shared and read-only here."""
    base = dict(frame)
    try:
        seat = int(perspective or 0)
    except (TypeError, ValueError):
        seat = 0
    if seat < 0 or seat >= len(full_players):
        seat = 0
    base['spectate_perspective'] = seat
    if mode == '2v2' and len(full_players) >= 4:
        teammate_id = get_teammate(seat) if get_teammate is not None else (seat ^ 1)
        enemy_ids = (
            get_all_enemies(seat) if get_all_enemies is not None
            else [i for i in range(4) if i not in (seat, teammate_id)]
        )
        enemy_ids = [i for i in enemy_ids if 0 <= i < len(full_players)]
        if len(enemy_ids) < 2:
            enemy_ids = [i for i in range(len(full_players)) if i not in (seat, teammate_id)]
        base['you'] = full_players[seat]
        base['teammate'] = full_players[teammate_id] if 0 <= teammate_id < len(full_players) else {}
        base['opponent'] = full_players[enemy_ids[0]]
        base['opponent2'] = full_players[enemy_ids[1]]
        base['your_id'] = seat
        base['teammate_id'] = teammate_id
        base['enemy_ids'] = enemy_ids[:2]
        base['your_name'] = full_players[seat]['name']
        base['your_is_admin_player'] = full_players[seat].get('is_admin_player', False)
        base['your_special'] = special_fields(full_players[seat])
        teammate_payload = full_players[teammate_id] if 0 <= teammate_id < len(full_players) else {}
        base['teammate_name'] = teammate_payload.get('name', '?')
        base['teammate_is_admin_player'] = teammate_payload.get('is_admin_player', False)
        base['teammate_special'] = special_fields(teammate_payload)
        base['opponent_names'] = [full_players[enemy_ids[0]]['name'], full_players[enemy_ids[1]]['name']]
        base['opponent_admin_flags'] = [full_players[enemy_ids[0]].get('is_admin_player', False), full_players[enemy_ids[1]].get('is_admin_player', False)]
        base['opponent_specials'] = [special_fields(full_players[enemy_ids[0]]), special_fields(full_players[enemy_ids[1]])]
    elif len(full_players) >= 2:
        opponent_id = 1 - seat if seat in (0, 1) else 1
        base['you'] = full_players[seat]
        base['opponent'] = full_players[opponent_id]
        base['your_id'] = seat
        base['your_name'] = full_players[seat]['name']
        base['your_is_admin_player'] = full_players[seat].get('is_admin_player', False)
        base['your_special'] = special_fields(full_players[seat])
        base['opponent_name'] = full_players[opponent_id]['name']
        base['opponent_is_admin_player'] = full_players[opponent_id].get('is_admin_player', False)
        base['opponent_special'] = special_fields(full_players[opponent_id])
    return base
