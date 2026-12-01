"""State and lifecycle of an individual live match room."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol

from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2

from .match_mode import parse_pvp_match_mode, pvp_match_mode_parts


def create_live_room_engine(mode: str) -> GameEngine:
    if mode == '1v1':
        engine = GameEngine()
    elif mode == '2v2':
        engine = GameEngine2v2()
    else:
        raise ValueError('不支持此对局模式')
    # Solo and AI engines settle immediately. Live rooms preserve response timing.
    engine.response_pacing = True
    # Response previews may share encoded startup decks across isolated copies.
    engine.compact_initial_decks_on_write = True
    return engine


_ProfileRow = dict[str, Any]


class _BuildProfile(Protocol):
    def __call__(
        self, source: _ProfileRow | None, /, *, sid: str, player_index: int, room: GameRoom,
    ) -> _ProfileRow: ...


@dataclass(frozen=True)
class RoomPorts:
    """Narrow host callbacks; supplies no session or room registry to the room."""

    # None requests the built-in setup pool; an explicit empty pool stays empty.
    filter_content: Callable[[Iterable[str] | None, str], set[str]]
    chat_cache_limit: Callable[[], int]
    action_turn_seconds: Callable[[], float]
    wall_now: Callable[[], float]
    reset_replay: Callable[[GameRoom], None]
    reconnect_timeouts: Callable[[], Sequence[int]]
    # Store uses truthiness; Get needs to distinguish an empty row from absence.
    get_live_profile: Callable[[str], _ProfileRow | None]
    lookup_live_profile: Callable[[str], tuple[bool, _ProfileRow | None]]
    build_profile: _BuildProfile


class GameRoom:
    default_ports: ClassVar[RoomPorts | None] = None

    def __init__(
        self,
        room_id,
        player_sids,
        allowed_card_ids=None,
        mode='1v1',
        beta_mode=False,
        match_type='casual',
        match_mode=None,
        *,
        ports: RoomPorts | None = None,
    ):
        ports = self.default_ports if ports is None else ports
        if ports is None:
            raise RuntimeError("GameRoom requires room ports outside the hosted app")
        self._ports = ports
        self.room_id = room_id
        self.player_sids = list(player_sids)
        self.mode = mode
        requested_match_mode = match_mode or f'{match_type}_{mode}'
        canonical_match_mode = parse_pvp_match_mode(requested_match_mode)
        if canonical_match_mode is None:
            raise ValueError('不支持此对局模式')
        canonical_mode, canonical_type, canonical_match_mode = pvp_match_mode_parts(canonical_match_mode)
        if canonical_mode != mode:
            raise ValueError('对局类型与引擎模式不一致')
        self.match_type = canonical_type
        self.match_mode = canonical_match_mode
        self.beta_mode = bool(beta_mode)
        self.engine = create_live_room_engine(mode)
        self.engine.allowed_card_ids = (
            ports.filter_content(allowed_card_ids, mode) if allowed_card_ids is not None else None
        )
        self.match_allowed_card_ids = (
            frozenset(self.engine.allowed_card_ids)
            if self.engine.allowed_card_ids is not None
            else None
        )
        self.match_mod_profile = {}
        self.engine.available_builtin_setup_card_ids = ports.filter_content(None, mode)
        self.spectators = []
        self.disconnected_players = {}
        # Durable per-slot metadata. Socket.IO sid changes on reconnect; this
        # snapshot keeps lobby, spectate, replay, and reconnect matching from
        # degrading to "?" / "P1" if the online player row is deleted first.
        self.player_profiles = {}
        self.reconnect_timers = {}
        self.disconnect_attempt_counts = [0 for _ in self.player_sids]
        self.disconnect_timeout_defeated = set()
        self._rematch_votes = set()
        self._returned_lobby_sids = set()
        self._returned_lobby_names = {}
        self.pending_surrender_request = None
        self.chat_history = deque(maxlen=ports.chat_cache_limit())
        self.chat_sequence = 0
        self.action_lock = threading.Lock()
        self.state_broadcast_lock = threading.Lock()
        self.state_broadcast_pending = False
        self.state_broadcast_dirty = False
        self.action_timer_player = None
        self.action_timer_remaining = float(ports.action_turn_seconds())
        self.action_timer_last_tick = ports.wall_now()
        self.pregame_deadlines = {}
        self.pregame_state_last_resend = 0.0
        self.team_assignments = None
        self._history_recorded = False
        self.created_at = ports.wall_now()
        self.match_seq = 1
        self.started_at = None
        ports.reset_replay(self)
        if mode == '2v2' and len(player_sids) == 4:
            self.team_assignments = [[0, 1], [2, 3]]
        for idx, psid in enumerate(self.player_sids):
            self.store_player_profile(psid, idx)

    def player_index(self, sid):
        if sid in self.player_sids:
            return self.player_sids.index(sid)
        return -1

    def allocate_reconnect_timeout(self, player_index):
        if player_index < 0:
            return 0, 0
        while len(self.disconnect_attempt_counts) <= player_index:
            self.disconnect_attempt_counts.append(0)
        attempt = max(0, int(self.disconnect_attempt_counts[player_index] or 0)) + 1
        self.disconnect_attempt_counts[player_index] = attempt
        timeouts = self._ports.reconnect_timeouts()
        timeout = timeouts[attempt - 1] if attempt <= len(timeouts) else 0
        return attempt, int(timeout)

    def store_player_profile(self, sid, player_index=None, source=None):
        if player_index is None:
            player_index = self.player_index(sid)
        source = source or self._ports.get_live_profile(sid) or self.disconnected_players.get(sid) or {}
        profile = self._ports.build_profile(source, sid=sid, player_index=player_index, room=self)
        self.player_profiles[sid] = profile
        return profile

    def get_player_profile(self, sid):
        present, live_profile = self._ports.lookup_live_profile(sid)
        if present:
            return self._ports.build_profile(live_profile, sid=sid, player_index=self.player_index(sid), room=self)
        if sid in self.disconnected_players:
            return self._ports.build_profile(self.disconnected_players[sid], sid=sid, player_index=self.player_index(sid), room=self)
        profile = self.player_profiles.get(sid)
        if profile:
            return profile
        return self._ports.build_profile({}, sid=sid, player_index=self.player_index(sid), room=self)
