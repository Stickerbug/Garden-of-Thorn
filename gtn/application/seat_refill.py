"""Send one live room's current state and pending interaction to one seat."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast


State = dict[str, Any]
Payload = Mapping[str, Any]


class _SeatEngine(Protocol):
    @property
    def phase(self) -> str: ...

    @property
    def pending_choice(self) -> Payload | None: ...

    @property
    def pending_v2_ui(self) -> Payload | None: ...

    def get_public_state(self, for_player: int, /) -> State: ...


class _TeamSeatEngine(_SeatEngine, Protocol):
    def get_teammate(self, player_id: int, /) -> int: ...

    def get_all_enemies(self, player_id: int, /) -> Sequence[int]: ...


class SeatRefillRoom(Protocol):
    @property
    def player_sids(self) -> Sequence[str]: ...

    @property
    def engine(self) -> _SeatEngine: ...

    @property
    def mode(self) -> str: ...

    @property
    def room_id(self) -> int | str: ...


class _SendPregameState(Protocol):
    def __call__(self, room: SeatRefillRoom, pidx: int, /, *, allow_sub_choice: bool) -> object: ...


class _SliceStateLog(Protocol):
    def __call__(
        self, state: State, engine: _SeatEngine, recipient_key: str, /, *, force_full: bool,
    ) -> object: ...


class _EmitPendingResponses(Protocol):
    def __call__(self, room: SeatRefillRoom, /, *, only_player_index: int) -> object: ...


@dataclass(frozen=True)
class SeatRefillPorts:
    """Host operations for an addressed refill, without a registry or broadcast interface."""

    room_player_session_is_current: Callable[[SeatRefillRoom, str], bool]
    emit_room_game_phase: Callable[[SeatRefillRoom, str, str], object]
    send_mod_draw_state: Callable[[SeatRefillRoom, list[int]], object]
    send_pregame_state: _SendPregameState
    sync_disconnected_revived_players: Callable[[SeatRefillRoom], object]
    sync_room_action_timer_after_state_change: Callable[[SeatRefillRoom], object]
    room_match_key: Callable[[SeatRefillRoom], str]
    room_spectator_count: Callable[[SeatRefillRoom], int]
    room_spectator_players: Callable[[SeatRefillRoom], Sequence[Payload]]
    room_chat_history_for_sid: Callable[[SeatRefillRoom, str], Payload]
    room_timer_payload: Callable[[SeatRefillRoom], Payload]
    room_mod_payload: Callable[[SeatRefillRoom], Payload]
    slice_state_log_for_recipient: _SliceStateLog
    room_disconnect_state_payload: Callable[[SeatRefillRoom, str], Payload]
    room_rematch_payload: Callable[[SeatRefillRoom, str], Payload]
    mark_player_defeated_state: Callable[[SeatRefillRoom, int, State], object]
    room_player_nickname: Callable[[SeatRefillRoom, str], str]
    player_is_admin: Callable[[str, SeatRefillRoom], bool]
    player_special_fields: Callable[[str, SeatRefillRoom], Payload]
    inject_player_skins: Callable[[State, SeatRefillRoom, int], object]
    emit_state_update: Callable[[State, str], object]
    emit_pending_response_requests: _EmitPendingResponses
    emit_pending_choice_request: Callable[[SeatRefillRoom], object]
    emit_room_v2_ui_request: Callable[[SeatRefillRoom], object]


def send_game_state_to(
    room: SeatRefillRoom,
    pidx: int,
    recover_pending: bool = True,
    force_full_log: bool = False,
    *,
    ports: SeatRefillPorts,
) -> None:
    sid = room.player_sids[pidx]
    if not ports.room_player_session_is_current(room, sid):
        return
    if getattr(room, 'mod_draw_active', False):
        ports.emit_room_game_phase(room, sid, 'mod_draw')
        ports.send_mod_draw_state(room, [pidx])
        return
    phase = room.engine.phase
    if phase in ('event_select', 'event_reveal', 'draft'):
        ports.send_pregame_state(room, pidx, allow_sub_choice=True)
    else:
        ports.emit_room_game_phase(room, sid, phase)
        ports.sync_disconnected_revived_players(room)
        ports.sync_room_action_timer_after_state_change(room)
        state = room.engine.get_public_state(pidx)
        state['your_id'] = pidx
        state['mode'] = room.mode
        state['room_id'] = room.room_id
        state['match_key'] = ports.room_match_key(room)
        state['spectator_count'] = ports.room_spectator_count(room)
        state['spectator_players'] = ports.room_spectator_players(room)
        state['room_chat_history'] = ports.room_chat_history_for_sid(room, sid)
        state.update(ports.room_timer_payload(room))
        state.update(ports.room_mod_payload(room))
        ports.slice_state_log_for_recipient(state, room.engine, f'p:{sid}', force_full=force_full_log)
        state.update(ports.room_disconnect_state_payload(room, sid))
        if room.engine.phase == 'game_over':
            state.update(ports.room_rematch_payload(room, sid))
        ports.mark_player_defeated_state(room, pidx, state)
        if room.mode == '2v2':
            engine = cast(_TeamSeatEngine, room.engine)
            teammate_id = engine.get_teammate(pidx)
            enemy_ids = engine.get_all_enemies(pidx)
            state['your_name'] = ports.room_player_nickname(room, sid)
            state['your_is_admin_player'] = ports.player_is_admin(sid, room)
            state['your_special'] = ports.player_special_fields(sid, room)
            if teammate_id >= 0 and teammate_id < len(room.player_sids):
                tm_sid = room.player_sids[teammate_id]
                state['teammate_name'] = ports.room_player_nickname(room, tm_sid)
                state['teammate_is_admin_player'] = ports.player_is_admin(tm_sid, room)
                state['teammate_special'] = ports.player_special_fields(tm_sid, room)
            state['opponent_names'] = []
            state['opponent_admin_flags'] = []
            state['opponent_specials'] = []
            for eid in enemy_ids:
                if eid < len(room.player_sids):
                    e_sid = room.player_sids[eid]
                    state['opponent_names'].append(ports.room_player_nickname(room, e_sid))
                    state['opponent_admin_flags'].append(ports.player_is_admin(e_sid, room))
                    state['opponent_specials'].append(ports.player_special_fields(e_sid, room))
        else:
            opp_pidx = 1 - pidx
            opp_sid = room.player_sids[opp_pidx]
            state['opponent_name'] = ports.room_player_nickname(room, opp_sid)
            state['opponent_is_admin_player'] = ports.player_is_admin(opp_sid, room)
            state['opponent_special'] = ports.player_special_fields(opp_sid, room)
            state['your_name'] = ports.room_player_nickname(room, sid)
            state['your_is_admin_player'] = ports.player_is_admin(sid, room)
            state['your_special'] = ports.player_special_fields(sid, room)
        ports.inject_player_skins(state, room, pidx)
        ports.emit_state_update(state, sid)
        if recover_pending:
            engine = room.engine
            if getattr(engine, 'pending_response', None):
                ports.emit_pending_response_requests(room, only_player_index=pidx)
            elif getattr(engine, 'pending_choice', None):
                try:
                    choice_player_id = int(cast(Payload, engine.pending_choice).get('player_id', -1))
                except (TypeError, ValueError):
                    choice_player_id = -1
                if choice_player_id == pidx:
                    ports.emit_pending_choice_request(room)
            elif getattr(engine, 'pending_v2_ui', None):
                try:
                    v2_player_id = int(cast(Payload, engine.pending_v2_ui).get('player_id', -1))
                except (TypeError, ValueError):
                    v2_player_id = -1
                if v2_player_id == pidx:
                    ports.emit_room_v2_ui_request(room)
