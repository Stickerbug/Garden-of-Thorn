"""Choose and enter the pregame phase for a newly formed or rematched room."""

from __future__ import annotations

import math

from collections.abc import Callable, Container, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from sqlite3 import Connection
from typing import TYPE_CHECKING, Any, ContextManager, Protocol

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


class _PhaseEmitter(Protocol):
    def __call__(self, room: GameRoom, sid: str, phase: str, **extra: Any) -> None: ...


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
    emit_game_phase: _PhaseEmitter
    send_mod_draw_state: Callable[[GameRoom], None]
    broadcast_lobby: Callable[[], None]


_SavedDeck = Mapping[str, Any]
_ActiveDeckLookup = Callable[[Connection, int | str], _SavedDeck | None]


class _DeckLaunchFailure(Protocol):
    def __call__(self, sids: list[str], message: str, *, reason: str) -> None: ...


@dataclass(frozen=True)
class CustomDeckLaunchPorts:
    players: Callable[[], Mapping[str, dict[str, Any]]]
    get_db_connection: Callable[[], Connection]
    active_fancy_deck: _ActiveDeckLookup
    active_ordered_deck: _ActiveDeckLookup
    fancy_deck_size: Callable[[], int]
    validate_ordered_cards: Callable[[list[str]], str]
    emit_start_failed: _DeckLaunchFailure
    record_keyframe: Callable[[GameRoom, str], None]
    schedule_pregame: Callable[[GameRoom, int], None]
    start_prepared_game: Callable[[GameRoom], bool]
    wall_now: Callable[[], float]
    match_mode: Callable[[GameRoom], str]
    report_event: Callable[..., None]
    emit_game_phase: Callable[[GameRoom, str, str], None]
    broadcast_game_state: Callable[[GameRoom], None]
    emit_initial_interaction: Callable[[GameRoom], None]
    broadcast_lobby: Callable[[], None]


class CustomDeckLaunchRuntime:
    """Prepare and start casual matches that use saved custom decks."""

    def __init__(self, ports: CustomDeckLaunchPorts):
        self.ports = ports

    def _active_deck_for_seat(self, sid: str, load_active: _ActiveDeckLookup) -> _SavedDeck | None:
        user_id = (self.ports.players().get(sid) or {}).get('user_id')
        if user_id:
            with closing(self.ports.get_db_connection()) as conn:
                return load_active(conn, user_id)
        return None

    def _fancy_start_game(self, room):
        """Start a prepared custom-deck match after setup choices are complete."""
        ports = self.ports
        engine = room.engine
        if getattr(engine, 'phase', None) not in ('event_select', 'event_reveal', 'draft'):
            return False
        if not all(bool(engine.player_ready[pidx]) for pidx in range(len(room.player_sids))):
            return False
        for sid in getattr(room, 'player_sids', []) or []:
            if sid in ports.players():
                ports.players()[sid]['status'] = 'in_game'
                ports.players()[sid]['room_id'] = room.room_id
        if hasattr(engine, 'log'):
            engine.log = []
        if hasattr(engine, '_log_compaction_floor'):
            engine._log_compaction_floor = 0
        if engine.start_game(skip_pregame_validation=True, mulligan=True) is False:
            ports.report_event('warning', f'ignored duplicate fancy game start room={room.room_id}', room_id=room.room_id)
            return False
        if getattr(engine, 'phase', None) == 'mulligan':
            room._mulligan_deadline = ports.wall_now() + 60.0
        room.started_at = ports.wall_now()
        ports.record_keyframe(room, 'game_start')
        mode_name = 'ordered' if ports.match_mode(room) == 'casual_1v1' and getattr(room, 'ordered_mode', False) else 'fancy'
        ports.report_event('game', f'room {room.room_id} started mode={mode_name}')
        for psid in room.player_sids:
            ports.emit_game_phase(room, psid, 'playing')
        ports.broadcast_game_state(room)
        ports.emit_initial_interaction(room)
        ports.broadcast_lobby()
        return True

    def _fancy_start_match(self, room):
        """Prepare custom decks while retaining normal event setup processing."""
        ports = self.ports
        engine = room.engine
        engine.start_event_select_first()
        engine._fancy_prebuilt_deck = True
        engine.draft_picks = [[], []]
        engine.draft_pool = []
        engine.opening_event_picks = [None, None]
        for pidx, psid in enumerate(room.player_sids):
            deck = self._active_deck_for_seat(psid, ports.active_fancy_deck)
            if not deck:
                ports.emit_start_failed(
                    [psid], '你没有启用中的花样百出卡组，请先在娱乐1v1邀请窗口组卡组并启用',
                    reason='fancy_deck_missing',
                )
                return False
            from cards import CARD_DEFS
            unknown = [c for c in deck['cards'] if c not in CARD_DEFS]
            if len(deck['cards']) != ports.fancy_deck_size() or unknown:
                ports.emit_start_failed(
                    [psid], '你的花样百出卡组包含当前不可用的卡牌，请重新保存',
                    reason='fancy_deck_invalid',
                )
                return False
            engine.draft_picks[pidx] = list(deck['cards'])
            try:
                event_id = int(deck.get('opening_event_id') or 0) or None
            except (TypeError, ValueError):
                event_id = None
            if event_id is not None:
                options = engine.opening_event_options[pidx] or []
                if not any(str(option.get('id')) == str(event_id) for option in options if isinstance(option, dict)):
                    base_event = engine.OPENING_EVENTS.get(event_id)
                    if not base_event:
                        ports.emit_start_failed(
                            [psid], '你的花样百出卡组包含当前不可用的配装，请重新保存',
                            reason='fancy_deck_invalid',
                        )
                        return False
                    engine.opening_event_options[pidx] = [*options, dict(base_event)]
                engine.opening_event_picks[pidx] = event_id
            engine.player_draft_started[pidx] = True

        # The custom deck replaces the draft. Setup sub-choices remain interactive.
        engine.phase = 'draft'
        for pidx in range(len(room.player_sids)):
            engine.player_ready[pidx] = not engine.needs_sub_choice(pidx)
        ports.record_keyframe(room, 'fancy_setup_start')
        for pidx in range(len(room.player_sids)):
            ports.schedule_pregame(room, pidx)
        if all(engine.player_ready):
            ports.start_prepared_game(room)
        return True

    def _ordered_start_match(self, room):
        """乱中有序：40 张自组卡组，无天赋、无选卡，直接开局。"""
        ports = self.ports
        engine = room.engine
        engine._ordered_all_exile = True
        engine._ordered_skip_opening_events = True
        engine.draft_picks = [[], []]
        engine.draft_pool = []
        engine.opening_event_options = [[], []]
        engine.opening_event_picks = [None, None]
        engine.opening_event_sub_choices = [{}, {}]
        for pidx, psid in enumerate(room.player_sids):
            deck = self._active_deck_for_seat(psid, ports.active_ordered_deck)
            if not deck:
                ports.emit_start_failed(
                    [psid], '你没有启用中的乱中有序卡组，请先组40张卡组并启用',
                    reason='ordered_deck_missing',
                )
                return False
            validation_error = ports.validate_ordered_cards(deck['cards'])
            if validation_error:
                ports.emit_start_failed(
                    [psid], f'你的乱中有序卡组无效：{validation_error}',
                    reason='ordered_deck_invalid',
                )
                return False
            engine.draft_picks[pidx] = list(deck['cards'])
            engine.player_draft_started[pidx] = True
            engine.player_ready[pidx] = True
        engine.phase = 'draft'
        ports.record_keyframe(room, 'ordered_setup_start')
        return ports.start_prepared_game(room)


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


@dataclass(frozen=True)
class ModDrawPorts:
    ban_limits: Callable[[], Mapping[str, int]]
    protect_limit: Callable[[], int]
    timeout_seconds: Callable[[], float]
    wall_now: Callable[[], float]
    load_all_mods: Callable[[], list[Any]]
    match_key: Callable[[GameRoom], str]
    match_payload: Callable[[GameRoom], dict[str, Any]]
    room_mod_payload: Callable[[GameRoom], dict[str, Any]]
    ban_limit: Callable[[GameRoom], int]
    protection_limit: Callable[[GameRoom], int]
    mod_payloads: Callable[[Iterable[str]], list[dict[str, str]]]
    has_blocking_disconnect: Callable[[GameRoom], bool]
    is_current_session: Callable[[GameRoom, str], bool]
    state_payload: Callable[[GameRoom, int], dict[str, Any]]
    seat_emit: _SeatEmitter
    lock: Callable[[], ContextManager[Any]]
    players: Callable[[], Mapping[str, dict[str, Any]]]
    rooms: Callable[[], Mapping[int | str, GameRoom]]
    emit_error: Callable[[dict[str, str]], None]
    normalize_selection: Callable[..., tuple[list[str], list[str]]]
    send_state: Callable[[GameRoom], None]
    complete_draw: Callable[[GameRoom], bool]
    launch_ports: Callable[[], MatchLaunchPorts]
    iso_now: Callable[[], str]
    report_error: Callable[[str], None]


@dataclass(frozen=True)
class ModDrawRuntime:
    """Apply protected choices and deliver the ranked mod-draw phase by seat."""

    ports: ModDrawPorts

    def mod_draw_ban_limit(self, room):
        return int(self.ports.ban_limits().get(getattr(room, 'mode', '1v1'), 1))

    def mod_draw_protect_limit(self, room):
        return int(self.ports.protect_limit())

    def _normalize_mod_draw_selection(self, room, raw_bans, raw_protections, pidx):
        """归一化禁用/保留选择：候选内去重、限上限；同一模组同席不可既禁又留（保留优先）。"""
        candidates = set(getattr(room, 'mod_draw_candidates', []) or [])
        protections = []
        for item in (raw_protections if isinstance(raw_protections, (list, tuple)) else ()):
            name = str(item or '').strip()
            if not name or name not in candidates or name in protections:
                continue
            protections.append(name)
        protections = protections[:self.ports.protection_limit(room)]
        banned = []
        for item in (raw_bans if isinstance(raw_bans, (list, tuple)) else ()):
            name = str(item or '').strip()
            if not name or name not in candidates or name in banned or name in protections:
                continue
            banned.append(name)
        banned = banned[:self.ports.ban_limit(room)]
        return banned, protections

    @staticmethod
    def _format_mod_candidate(filename: str, catalog: Iterable[Any]) -> dict[str, str]:
        name = filename
        name_cn = filename
        name_en = filename
        info = None
        for mod in catalog:
            if str(getattr(mod, 'filename', '') or '') != filename:
                continue
            info = getattr(mod, 'info', None)
            break
        if info is not None:
            name = str(getattr(info, 'name', '') or filename)
            name_cn = str(getattr(info, 'name_cn', '') or name)
            name_en = str(getattr(info, 'name_en', '') or name)
        return {
            'filename': filename,
            'name': name,
            'name_cn': name_cn,
            'name_en': name_en,
        }

    def mod_draw_mod_payload(self, filename):
        return self._format_mod_candidate(filename, self.ports.load_all_mods())

    def mod_draw_mod_payloads(self, filenames: Iterable[str]) -> list[dict[str, str]]:
        # Keep this snapshot within one seat's payload. A later seat can see a
        # changed catalog after the preceding packet has been sent.
        catalog = None
        payloads = []
        for filename in filenames:
            if catalog is None:
                catalog = self.ports.load_all_mods()
            payloads.append(self._format_mod_candidate(filename, catalog))
        return payloads

    def mod_draw_state_payload(self, room, pidx, *, skipped=False, only_vanilla=False, now=None):
        now = float(now if now is not None else self.ports.wall_now())
        deadline = None
        if hasattr(room, 'pregame_deadlines'):
            deadline = room.pregame_deadlines.get((-1, 'mod_draw'))
        remaining = None
        if deadline is not None:
            remaining = int(math.ceil(max(0.0, float(deadline) - now)))
        bans = getattr(room, 'mod_draw_bans', {}) or {}
        protections = getattr(room, 'mod_draw_protections', {}) or {}
        submitted = getattr(room, 'mod_draw_submitted', {}) or {}
        return {
            'room_id': room.room_id,
            'match_key': self.ports.match_key(room),
            'mode': room.mode,
            **self.ports.match_payload(room),
            'your_id': pidx,
            'player_names': list(getattr(room.engine, 'player_names', []) or []),
            'candidates': self.ports.mod_payloads(getattr(room, 'mod_draw_candidates', []) or []),
            'bans': {
                # 只下发自己的禁用清单——不再向对局双方泄露彼此的选择；
                # 其他玩家只给数量（ban_counts），最终启用清单由服务器结算
                str(pidx): list(bans.get(pidx, []) or []),
            },
            'ban_counts': {
                str(index): len(list(values or []))
                for index, values in bans.items()
            },
            'protections': {
                str(pidx): list(protections.get(pidx, []) or []),
            },
            'protection_counts': {
                str(index): len(list(values or []))
                for index, values in protections.items()
            },
            'submitted': {
                str(index): bool(value)
                for index, value in submitted.items()
            },
            'max_bans': self.ports.ban_limit(room),
            'max_protections': self.ports.protection_limit(room),
            'your_bans': list(bans.get(pidx, []) or []),
            'your_protections': list(protections.get(pidx, []) or []),
            'remaining': remaining,
            'total': self.ports.timeout_seconds(),
            'paused': self.ports.has_blocking_disconnect(room),
            'skipped': bool(skipped),
            'only_vanilla': bool(only_vanilla),
            **self.ports.room_mod_payload(room),
        }

    def send_mod_draw_state(self, room, targets=None):
        if not getattr(room, 'mod_draw_active', False):
            return
        if targets is None:
            targets = range(len(getattr(room, 'player_sids', []) or []))
        for pidx in targets:
            if pidx < 0 or pidx >= len(room.player_sids):
                continue
            sid = room.player_sids[pidx]
            if not self.ports.is_current_session(room, sid):
                continue
            self.ports.seat_emit('mod_draw_state', self.ports.state_payload(room, pidx), room=sid)

    def complete_mod_draw(self, room: GameRoom) -> bool:
        if not getattr(room, 'mod_draw_active', False):
            return False
        candidates = list(getattr(room, 'mod_draw_candidates', []) or [])
        banned = set()
        for values in (getattr(room, 'mod_draw_bans', {}) or {}).values():
            banned.update(str(name) for name in (values or []) if name)
        # A protection from any seat overrides a ban.
        protected = set()
        for values in (getattr(room, 'mod_draw_protections', {}) or {}).values():
            protected.update(str(name) for name in (values or []) if name)
        banned -= protected
        official_enabled = [name for name in candidates if name not in banned]
        launch = self.ports.launch_ports()
        shared_profile = launch.resolve_shared_profile(room)
        try:
            launch.apply_loadout(room, shared_profile, official_enabled)
        except Exception as exc:
            self.ports.report_error(f'mod draw loadout failed room={getattr(room, "room_id", "?")}: {exc}')
            launch.abort_to_lobby()(room, f'本局模组组合无法生成：{exc}')
            return False
        room.mod_draw_active = False
        room.mod_draw_candidates = []
        room.mod_draw_bans = {}
        room.mod_draw_protections = {}
        room.mod_draw_submitted = {}
        room.mod_draw_last_tick = 0.0
        if hasattr(room, 'pregame_deadlines'):
            room.pregame_deadlines.pop((-1, 'mod_draw'), None)
        selection = {
            'official_mods': list(official_enabled),
            'banned_mods': sorted(banned),
            'protected_mods': sorted(protected),
        }
        room.mod_draw_last_result = {
            **{field: mods.copy() for field, mods in selection.items()},
            'completed_at': self.ports.iso_now(),
        }
        for sid in room.player_sids:
            launch.emit_game_phase(room, sid, 'mod_draw_complete', **{
                field: mods.copy() for field, mods in selection.items()
            })
        if launch.match_mode(room) == 'casual_1v1' and getattr(room, 'reality_mode', False):
            launch.begin_reality_ban(room)
            return True
        launch.begin_event_select(room)
        return True

    def apply_choice(self, sid, data, *, submit):
        # Updates require a bans list before room lookup. Submission may keep the current choice.
        raw_bans = None
        if not submit:
            raw_bans = (data or {}).get('bans')
            if not isinstance(raw_bans, (list, tuple)):
                self.ports.emit_error({'message': '禁用选择格式错误', 'reason': 'mod_draw_invalid_bans'})
                return
        with self.ports.lock():
            player = self.ports.players().get(sid)
            room = self.ports.rooms().get(player.get('room_id')) if player else None
            if room is None or not getattr(room, 'mod_draw_active', False):
                self.ports.emit_error({'message': '本局不在模组抽取阶段', 'reason': 'mod_draw_inactive'})
                return
            pidx = room.player_index(sid)
            if pidx < 0 or not self.ports.is_current_session(room, sid):
                return
            if (getattr(room, 'mod_draw_submitted', {}) or {}).get(pidx):
                self.ports.emit_error({'message': '已提交禁用选择，无法再修改', 'reason': 'mod_draw_already_submitted'})
                return
            if submit:
                raw_bans = (data or {}).get('bans')
            if (
                not submit
                or isinstance(raw_bans, (list, tuple))
                or isinstance((data or {}).get('protections'), (list, tuple))
            ):
                banned, protections = self.ports.normalize_selection(
                    room, raw_bans, (data or {}).get('protections'), pidx,
                )
                room.mod_draw_bans[pidx] = banned
                if not hasattr(room, 'mod_draw_protections'):
                    room.mod_draw_protections = {}
                room.mod_draw_protections[pidx] = protections
            if submit:
                room.mod_draw_submitted[pidx] = True
            self.ports.send_state(room)
            if submit:
                submitted = getattr(room, 'mod_draw_submitted', {}) or {}
                if all(bool(submitted.get(index)) for index in range(len(room.player_sids))):
                    self.ports.complete_draw(room)
