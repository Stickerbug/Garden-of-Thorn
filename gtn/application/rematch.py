"""Restart a finished match in its live room once all rematch votes are in."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from game_engine_urf import GameEngineInfiniteFire

from .match_mode import MOD_DRAW_MATCH_MODES, room_match_mode

if TYPE_CHECKING:
    from .room import GameRoom

_ModProfile = dict[str, Any]
_UnlockState = dict[str, Any]
_ModSnapshot = tuple[set[str], _ModProfile]


@dataclass(frozen=True)
class RematchPorts:
    """Host capabilities used during a restart, with no session or room registry."""

    refresh_mod_unlock: Callable[[str], _UnlockState]
    resolve_mod_snapshot: Callable[[GameRoom], _ModSnapshot]
    card_pool_issue: Callable[[set[str], str], str]
    builtin_setup_card_ids: Callable[[str], set[str]]
    apply_mod_snapshot: Callable[[GameEngine, _ModProfile, str], None]
    player_nickname: Callable[[GameRoom, str, str], str]
    cancel_game_over_cleanup: Callable[[GameRoom], None]
    wall_now: Callable[[], float]
    reset_replay: Callable[[GameRoom], None]
    record_replay_keyframe: Callable[[GameRoom, str], None]
    begin_mod_draw: Callable[[GameRoom], None]
    start_random_deck: Callable[[GameRoom], None]
    start_ordered: Callable[[GameRoom], bool]
    start_fancy: Callable[[GameRoom], bool]
    begin_reality_ban: Callable[[GameRoom], None]
    publish_playing: Callable[[GameRoom], None]
    broadcast_game_state: Callable[[GameRoom], None]
    publish_pregame: Callable[[GameRoom], None]


@dataclass(frozen=True)
class RematchRejection:
    reason: Literal[
        'mod_unlock_choice_required',
        'mod_snapshot_unavailable',
        'content_temporarily_disabled',
        'setup_already_reported',
    ]
    message: str = ''
    pending_unlocks: tuple[tuple[str, _UnlockState], ...] = ()


def _rebuild_room(room: GameRoom, snapshot: _ModSnapshot | None, ports: RematchPorts) -> None:
    room._rematch_votes = set()
    room._returned_lobby_sids = set()
    room._returned_lobby_names = {}
    room.pending_surrender_request = None
    ports.cancel_game_over_cleanup(room)
    if room.mode == '2v2':
        room.engine = GameEngine2v2()
    elif room.mode == 'urf':
        room.engine = GameEngineInfiniteFire()
    else:
        room.engine = GameEngine()
    room.engine.response_pacing = True
    room.engine.available_builtin_setup_card_ids = ports.builtin_setup_card_ids(room.mode)
    room._history_recorded = False
    room.match_seq = int(getattr(room, 'match_seq', 1) or 1) + 1
    room.created_at = ports.wall_now()
    room.started_at = None
    room.pregame_deadlines = {}
    room.pregame_state_last_resend = 0.0
    room.disconnect_attempt_counts = [0 for _ in room.player_sids]
    room.disconnect_timeout_defeated = set()
    room.chat_history = []
    room.chat_sequence = 0
    ports.reset_replay(room)
    if snapshot is None:
        room.engine.allowed_card_ids = None
        room.match_allowed_card_ids = None
        room.match_mod_profile = {}
    else:
        allowed, profile = snapshot
        room.engine.allowed_card_ids = set(allowed)
        ports.apply_mod_snapshot(room.engine, profile, room.mode)
    room.engine.player_names = [
        ports.player_nickname(room, sid, f'Player {pidx + 1}')
        for pidx, sid in enumerate(room.player_sids)
    ]


def restart_voted_room_locked(room: GameRoom, *, ports: RematchPorts) -> RematchRejection | None:
    """Run under the caller's room-registry lock; return any refusal to publish."""
    # Ranked draw rooms re-enter Mod draw; other modes reuse the saved loadout.
    redraw_mods = room_match_mode(room) in MOD_DRAW_MATCH_MODES
    snapshot = None
    if redraw_mods:
        pending = []
        for sid in room.player_sids:
            state = ports.refresh_mod_unlock(sid)
            if state.get('has_pending_choice'):
                pending.append((sid, state))
        if pending:
            room._rematch_votes = set()
            return RematchRejection('mod_unlock_choice_required', pending_unlocks=tuple(pending))
    else:
        try:
            allowed, profile = ports.resolve_mod_snapshot(room)
        except ValueError as exc:
            room._rematch_votes = set()
            return RematchRejection('mod_snapshot_unavailable', str(exc))
        issue = ports.card_pool_issue(allowed, room.mode) if allowed is not None else ''
        if issue:
            room._rematch_votes = set()
            return RematchRejection('content_temporarily_disabled', issue)
        snapshot = (allowed, profile)

    _rebuild_room(room, snapshot, ports)
    if redraw_mods:
        ports.begin_mod_draw(room)
    elif room.mode == 'urf':
        if hasattr(room.engine, 'log'):
            room.engine.log = []
        if hasattr(room.engine, '_log_compaction_floor'):
            room.engine._log_compaction_floor = 0
        room.engine.start_game(mulligan=False)
        room.started_at = ports.wall_now()
        ports.record_replay_keyframe(room, 'game_start')
        ports.publish_playing(room)
        ports.broadcast_game_state(room)
    elif room.mode == 'random_deck':
        ports.start_random_deck(room)
    elif room_match_mode(room) == 'casual_1v1' and getattr(room, 'ordered_mode', False):
        if not ports.start_ordered(room):
            room._rematch_votes = set()
            return RematchRejection('setup_already_reported')
    elif room_match_mode(room) == 'casual_1v1' and getattr(room, 'fancy_mode', False):
        if not ports.start_fancy(room):
            room._rematch_votes = set()
            return RematchRejection('setup_already_reported')
    elif room_match_mode(room) == 'casual_1v1' and getattr(room, 'reality_mode', False):
        room.engine.reality_events = set()
        ports.begin_reality_ban(room)
    else:
        room.engine.start_event_select_first()
        ports.record_replay_keyframe(room, 'event_select_start')
        ports.publish_pregame(room)
    return None
