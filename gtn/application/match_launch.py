"""Choose and enter the pregame phase for a newly formed or rematched room."""

from __future__ import annotations

from collections.abc import Callable, Container
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from gtn.rules.reality_events import REALITY_EVENTS, REALITY_EVENT_COUNT

if TYPE_CHECKING:
    from .room import GameRoom

_ModProfile = dict[str, Any]
_UnlockState = dict[str, Any]
_REALITY_BAN_DEADLINE = (-1, 'reality_ban')
_REALITY_BAN_SECONDS = 30


class _SeatEmitter(Protocol):
    def __call__(self, event: str, payload: dict[str, Any], *, room: str) -> None: ...


class _AbortToLobby(Protocol):
    def __call__(self, room: GameRoom, message: str, *, reason: str = ...) -> None: ...


@dataclass(frozen=True)
class EventSelectPorts:
    record_replay_keyframe: Callable[[GameRoom, str], None]
    emit_game_phase: Callable[[GameRoom, str, str], None]
    send_event_state: Callable[[GameRoom, int], None]
    broadcast_lobby: Callable[[], None]


@dataclass(frozen=True)
class RealityBanPorts:
    sample_candidates: Callable[[list[int], int], list[int]]
    wall_now: Callable[[], float]
    iso_now: Callable[[], str]
    emit_game_phase: Callable[[GameRoom, str, str, dict[str, Any]], None]
    record_replay_keyframe: Callable[[GameRoom, str], None]
    record_replay_action: Callable[[GameRoom, str, int | None, dict[str, Any]], None]
    report_error: Callable[[str], None]
    begin_event_select: Callable[[GameRoom], None]


@dataclass(frozen=True)
class MatchLaunchPorts:
    """Host policies and delivery hooks, resolved at their legacy use sites."""

    match_mode: Callable[[GameRoom], str]
    mod_draw_modes: Callable[[], Container[str]]
    begin_reality_ban: Callable[[GameRoom], None]
    begin_event_select: Callable[[GameRoom], None]
    resolve_shared_profile: Callable[[GameRoom], _ModProfile]
    copy_profile: Callable[[_ModProfile], _ModProfile]
    abort_to_lobby: Callable[[], _AbortToLobby]
    official_filenames: Callable[[], list[str]]
    refresh_unlock: Callable[[str], _UnlockState]
    seat_emitter: Callable[[], _SeatEmitter]
    vanilla_filename: Callable[[], str]
    retired_official_mods: Callable[[], Container[str]]
    design_locked_mods: Callable[[], Container[str]]
    match_key: Callable[[GameRoom], str]
    match_payload: Callable[[GameRoom], dict[str, str | bool]]
    apply_loadout: Callable[[GameRoom, _ModProfile, list[str]], dict[str, Any]]
    candidate_limit: Callable[[], int]
    sample_candidates: Callable[[list[str], int], list[str]]
    wall_now: Callable[[], float]
    draw_timeout_seconds: Callable[[], float]
    emit_game_phase: Callable[[GameRoom, str, str], None]
    send_mod_draw_state: Callable[[GameRoom], None]
    broadcast_lobby: Callable[[], None]


def begin_event_select(room: GameRoom, *, ports: EventSelectPorts) -> None:
    room.engine.start_event_select_first()
    ports.record_replay_keyframe(room, 'event_select_start')
    for pidx in range(len(room.player_sids)):
        sid = room.player_sids[pidx]
        ports.emit_game_phase(room, sid, 'event_select')
        ports.send_event_state(room, pidx)
    ports.broadcast_lobby()


def _send_reality_ban_state(room: GameRoom, ports: RealityBanPorts) -> None:
    candidates = getattr(room, 'reality_candidates', []) or []
    payload = {
        'candidates': [{'id': cid, **REALITY_EVENTS.get(cid, {})} for cid in candidates],
        'submitted': dict(getattr(room, 'reality_submitted', {}) or {}),
        'bans': {str(seat): ban for seat, ban in (getattr(room, 'reality_bans', {}) or {}).items()},
        'deadline': (getattr(room, 'pregame_deadlines', {}) or {}).get(_REALITY_BAN_DEADLINE),
    }
    for sid in room.player_sids:
        ports.emit_game_phase(room, sid, 'reality_ban', payload)


def begin_reality_ban(room: GameRoom, *, ports: RealityBanPorts) -> None:
    """Open the phase under the caller's room lock."""
    candidates = sorted(ports.sample_candidates(list(REALITY_EVENTS), REALITY_EVENT_COUNT))
    room.reality_ban_active = True
    room.reality_candidates = candidates
    room.reality_bans = {}
    room.reality_submitted = {}
    if hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines[_REALITY_BAN_DEADLINE] = ports.wall_now() + _REALITY_BAN_SECONDS
    ports.record_replay_keyframe(room, 'reality_ban_start')
    _send_reality_ban_state(room, ports)


def complete_reality_ban(room: GameRoom, *, ports: RealityBanPorts) -> bool:
    if not getattr(room, 'reality_ban_active', False):
        return False
    room.reality_ban_active = False
    candidates = list(getattr(room, 'reality_candidates', []) or [])
    banned = {int(ban) for ban in (getattr(room, 'reality_bans', {}) or {}).values() if ban}
    active = [cid for cid in candidates if cid not in banned]
    result = {'candidates': candidates, 'banned': sorted(banned), 'active': active}
    room.reality_last_result = {**result, 'completed_at': ports.iso_now()}
    if hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines.pop(_REALITY_BAN_DEADLINE, None)
    room.reality_candidates = []
    room.reality_bans = {}
    room.reality_submitted = {}
    try:
        room.engine.reality_events = {int(cid) for cid in active}
    except Exception as exc:
        ports.report_error(f'reality apply failed: {exc}')
    for sid in room.player_sids:
        ports.emit_game_phase(room, sid, 'reality_ban_complete', result)
    ports.record_replay_action(room, 'reality_events', None, {'active': list(active)})
    ports.begin_event_select(room)
    return True


def submit_reality_ban(
    room: GameRoom, seat: int, raw_ban: Any, *, ports: RealityBanPorts,
) -> dict[str, str] | None:
    """Submit for a current seat in an active ban phase under the room lock."""
    if (getattr(room, 'reality_submitted', {}) or {}).get(seat):
        return {'message': '已提交禁用，无法再修改', 'reason': 'reality_ban_submitted'}
    try:
        ban = int(raw_ban) if raw_ban else 0
    except (TypeError, ValueError):
        ban = 0
    if ban and ban not in (getattr(room, 'reality_candidates', []) or []):
        return {'message': '无效的禁用事件', 'reason': 'reality_ban_invalid'}

    room.reality_bans[seat] = ban or None
    room.reality_submitted[seat] = True
    _send_reality_ban_state(room, ports)
    if all(room.reality_submitted.get(index) for index in range(len(room.player_sids))):
        complete_reality_ban(room, ports=ports)
    return None


def start_match_pregame(room: GameRoom, shared_profile: _ModProfile | None = None, *,
                        rematch: bool = False, ports: MatchLaunchPorts) -> None:
    """Start ranked Mod draw, or hand off to the applicable non-draw phase."""
    if ports.match_mode(room) not in ports.mod_draw_modes():
        if ports.match_mode(room) == 'casual_1v1' and getattr(room, 'reality_mode', False):
            ports.begin_reality_ban(room)
            return
        ports.begin_event_select(room)
        return
    try:
        if rematch:
            shared = ports.resolve_shared_profile(room)
        else:
            if shared_profile is None:
                shared = ports.resolve_shared_profile(room)
            else:
                shared = ports.copy_profile(shared_profile)
            room.casual_shared_mod_profile = ports.copy_profile(shared)
    except Exception as exc:
        ports.abort_to_lobby()(room, str(exc), reason='mod_mismatch')
        return
    ordered_official = ports.official_filenames()
    common_official = set(ordered_official)
    pending_unlock_sids = []
    for psid in room.player_sids:
        state = ports.refresh_unlock(psid)
        if state.get('has_pending_choice'):
            pending_unlock_sids.append((psid, state))
        common_official.intersection_update(state.get('unlocked_official') or [])
    if pending_unlock_sids:
        for pending_sid, state in pending_unlock_sids:
            ports.seat_emitter()('mod_unlock_required', {
                'match_mode': ports.match_mode(room),
                **state,
            }, room=pending_sid)
        ports.abort_to_lobby()(
            room,
            '需要先选择要解锁的官方模组，才能进入天梯 1v1/2v2。',
            reason='mod_unlock_choice_required',
        )
        return
    common_official.discard(ports.vanilla_filename())
    candidates = [name for name in ordered_official if name in common_official]
    # 临时停用（数值重做锁定）与已退役的官方包不进入模组抽选池——它们在
    # 任何 loadout 里都会被强制禁用，出现在候选/可禁用列表里纯属干扰
    candidates = [
        name for name in candidates
        if name not in ports.retired_official_mods() and name not in ports.design_locked_mods()
    ]
    room.mod_draw_active = False
    room.mod_draw_candidates = []
    room.mod_draw_bans = {}
    room.mod_draw_submitted = {}
    room.mod_draw_last_tick = 0.0
    room.mod_draw_last_result = {}
    if not candidates:
        for pidx, sid in enumerate(room.player_sids):
            ports.seat_emitter()('mod_draw_skipped', {
                'room_id': room.room_id,
                'match_key': ports.match_key(room),
                'your_id': pidx,
                **ports.match_payload(room),
                'only_vanilla': True,
            }, room=sid)
        try:
            ports.apply_loadout(room, shared, [])
        except Exception as exc:
            ports.abort_to_lobby()(room, f'本局模组组合无法生成：{exc}')
            return
        ports.begin_event_select(room)
        return
    candidate_limit = min(ports.candidate_limit(), len(candidates))
    drawn = ports.sample_candidates(candidates, candidate_limit)
    drawn_set = set(drawn)
    drawn = [name for name in ordered_official if name in drawn_set]
    now = ports.wall_now()
    room.mod_draw_active = True
    room.mod_draw_candidates = drawn
    room.mod_draw_bans = {pidx: [] for pidx in range(len(room.player_sids))}
    room.mod_draw_protections = {pidx: [] for pidx in range(len(room.player_sids))}
    room.mod_draw_submitted = {pidx: False for pidx in range(len(room.player_sids))}
    room.mod_draw_started_at = now
    if not hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines = {}
    room.pregame_deadlines[(-1, 'mod_draw')] = now + float(ports.draw_timeout_seconds())
    for _, sid in enumerate(room.player_sids):
        ports.emit_game_phase(room, sid, 'mod_draw')
    ports.send_mod_draw_state(room)
    ports.broadcast_lobby()
