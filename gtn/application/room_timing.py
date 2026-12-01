"""批37 抽取：app.py 房间动作计时/开局与事件计时/待决交互 watchdog。

从 app.py 迁出 39 个顶层函数：待决交互时间戳与截止计算、房间动作计时器、
开局选牌与事件截止计时、断线与开局重发计时、房间计时 worker 及其启停入口。
宿主全局（socketio、锁、rooms/players 表、计时秒数常量、业务函数、两个
worker 启动标志等）不在导入期捕获，全部通过 RoomTimingPorts 端口对象在调用
时惰性解析，保持迁移前的 monkeypatch 语义与模块初始化顺序。本模块依赖
标准库和同包的反制推进判定。
"""
import math
import threading
import time

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from .response_recovery import team_response_pass_stalled

if TYPE_CHECKING:
    from .room import GameRoom

@dataclass(frozen=True)
class RoomTimingPorts:
    """宿主全局端口集合：每个字段是无参可调用对象，调用时读取宿主当前绑定。"""

    ACTION_TURN_CARD_BONUS_SECONDS: Callable[[], Any]
    ACTION_TURN_SECONDS: Callable[[], Any]
    DB_AVAILABLE: Callable[[], Any]
    DECK_SIZE: Callable[[], Any]
    DRAFT_INITIAL_TIMEOUT_SECONDS: Callable[[], Any]
    DRAFT_PICK_BONUS_SECONDS: Callable[[], Any]
    DRAFT_TIMEOUT_SECONDS: Callable[[], Any]
    EVENT_REVEAL_TIMEOUT_SECONDS: Callable[[], Any]
    EVENT_SELECT_TIMEOUT_SECONDS: Callable[[], Any]
    EVENT_SUB_CHOICE_TIMEOUT_SECONDS: Callable[[], Any]
    FLORAL_ARRANGEMENT_TIMEOUT_BONUS_SECONDS: Callable[[], Any]
    PREGAME_DISCONNECT_CLOSE_SECONDS: Callable[[], Any]
    PREGAME_DISCONNECT_FORCE_SECONDS: Callable[[], Any]
    PREGAME_STATE_RESEND_SECONDS: Callable[[], Any]
    ROOM_TIMER_TICK_SECONDS: Callable[[], Any]
    _cancel_v2_ui_timeout: Callable[[], Any]
    _complete_mod_draw_locked: Callable[[], Any]
    _complete_reality_ban_locked: Callable[[], Any]
    _disconnect_info_timeout: Callable[[], Any]
    _expire_pending_response_locked: Callable[[], Any]
    _lock: Callable[[], Any]
    _opening_event_by_id: Callable[[], Any]
    _pending_interaction_watchdog_started: Callable[[], Any]
    _pending_response_responder_ids: Callable[[], Any]
    _phelren_room_native_completion_pending: Callable[[], Any]
    _recover_stale_phelren_capacity: Callable[[], Any]
    _room_has_blocking_disconnect: Callable[[], Any]
    _room_player_dead: Callable[[], Any]
    _room_rank_tier_for: Callable[[], Any]
    _room_timer_worker_started: Callable[[], Any]
    _schedule_game_over_cleanup: Callable[[], Any]
    _stamp_pending_interactions: Callable[[], Any]
    admin_event: Callable[[], Any]
    broadcast_game_state: Callable[[], Any]
    emit_pending_interaction_after_state_change: Callable[[], Any]
    emit_pending_response_requests: Callable[[], Any]
    enqueue_card_draft_pick: Callable[[], Any]
    enqueue_opening_event_pick: Callable[[], Any]
    fancy_decks: Callable[[], Any]
    players: Callable[[], Any]
    reconnect_timeout: Callable[[], Any]
    record_player_timeout_reputation: Callable[[], Any]
    record_room_replay_action: Callable[[], Any]
    record_room_replay_keyframe: Callable[[], Any]
    room_card_draft_stats_mode: Callable[[], Any]
    room_match_key: Callable[[], Any]
    room_player_session_is_current: Callable[[], Any]
    room_spectator_session_is_current: Callable[[], Any]
    rooms: Callable[[], Any]
    schedule_pregame_state: Callable[[], Any]
    schedule_start_game: Callable[[], Any]
    send_mod_draw_state: Callable[[], Any]
    set_pending_interaction_watchdog_started: Callable[[], Callable[[Any], None]]
    set_room_timer_worker_started: Callable[[], Callable[[Any], None]]
    socketio: Callable[[], Any]

_PORTS = None


def _pending_created_at(pending):
    if not isinstance(pending, dict):
        return None
    value = pending.get('_created_at')
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _room_is_terminal(room):
    engine = getattr(room, 'engine', None) if room is not None else None
    return bool(
        engine is not None
        and (
            getattr(engine, 'game_over', False)
            or getattr(engine, 'phase', '') == 'game_over'
        )
    )


@dataclass(frozen=True)
class GameOverCleanupPorts:
    is_terminal: Callable[["GameRoom"], bool]
    timer: Callable[[float, Callable[[], None]], threading.Timer]
    timeout_seconds: Callable[[], float]
    room_event_context: Callable[["GameRoom"], dict[str, Any]]
    drop_solo_session_locked: Callable[[str], None]
    broadcast_lobby: Callable[[], None]


_CleanupMessage = tuple[str, dict[str, Any], str]


class GameOverCleanupRuntime:
    """Own the timer claim and ordered release of a terminal room's sessions."""

    def __init__(self, timing: RoomTimingPorts, cleanup: GameOverCleanupPorts):
        self.timing = timing
        self.cleanup = cleanup

    def _return_player_to_lobby_locked(
        self, room: "GameRoom", sid: str, pending_emits: list[_CleanupMessage],
    ) -> None:
        if self.timing.room_player_session_is_current()(room, sid):
            self.timing.players()[sid]['room_id'] = None
            self.timing.players()[sid]['status'] = 'lobby'
            pending_emits.append(('game_phase', {
                'phase': 'lobby',
                **self.cleanup.room_event_context(room),
            }, sid))

    def _schedule_game_over_cleanup(self, room):
        timing, cleanup = self.timing, self.cleanup

        def _cleanup():
            pending_emits = []
            retry_guarded = False
            try:
                with timing._lock():
                    rid = room.room_id
                    if (
                        timing.rooms().get(rid) is not room
                        or getattr(room, '_game_over_cleanup_timer', None) is not timer
                    ):
                        return
                    if not cleanup.is_terminal(room):
                        room._game_over_cleanup_timer = None
                        return
                    if (
                        getattr(room, 'ai_match', False)
                        and timing._phelren_room_native_completion_pending()(room)
                    ):
                        retry_guarded = True
                    elif getattr(room, 'ai_match', False):
                        owner_sid = getattr(room, 'ai_owner_sid', None)
                        if owner_sid:
                            self._return_player_to_lobby_locked(room, owner_sid, pending_emits)
                            cleanup.drop_solo_session_locked(owner_sid)
                        if timing.rooms().get(rid) is room:
                            timing.rooms().pop(rid, None)
                    else:
                        for psid in room.player_sids:
                            self._return_player_to_lobby_locked(room, psid, pending_emits)
                        for spid in list(room.spectators):
                            if timing.room_spectator_session_is_current()(room, spid):
                                timing.players()[spid]['spectating_room'] = None
                                timing.players()[spid]['spectate_perspective'] = 0
                                timing.players()[spid]['status'] = 'lobby'
                                pending_emits.append(('spectate_leave', cleanup.room_event_context(room), spid))
                        timing.rooms().pop(rid, None)
                    if not retry_guarded:
                        timing.admin_event()('game', f'room {rid} auto-cleaned after game_over timeout')
                if retry_guarded:
                    retry_timer = cleanup.timer(0.25, _cleanup)
                    retry_timer.daemon = True
                    retry_timer.start()
                    return
            except Exception as exc:
                timing.admin_event()('error', f'game_over_cleanup error: {exc}')
                with timing._lock():
                    if getattr(room, '_game_over_cleanup_timer', None) is timer:
                        room._game_over_cleanup_timer = None
                return
            for emit_item in pending_emits:
                try:
                    timing.socketio().emit(emit_item[0], emit_item[1], room=emit_item[2])
                except Exception as exc:
                    timing.admin_event()('error', f'game_over_cleanup emit error: {exc}')
            cleanup.broadcast_lobby()

        timer = cleanup.timer(float(cleanup.timeout_seconds()), _cleanup)
        timer.daemon = True
        # Claim the timer before starting so concurrent callers cannot schedule
        # multiple cleanups and a zero-delay callback sees its own claim.
        with timing._lock():
            rid = getattr(room, 'room_id', None)
            if timing.rooms().get(rid) is not room:
                return False
            if getattr(room, '_game_over_cleanup_timer', None) is not None:
                return False
            room._game_over_cleanup_timer = timer
        try:
            timer.start()
        except Exception:
            with timing._lock():
                if getattr(room, '_game_over_cleanup_timer', None) is timer:
                    room._game_over_cleanup_timer = None
            raise
        return True


def _cancel_game_over_cleanup_timer(room):
    timer = getattr(room, '_game_over_cleanup_timer', None)
    if timer is not None:
        timer.cancel()
        room._game_over_cleanup_timer = None


def _pending_interaction_watchdog_worker():
    while True:
        try:
            try:
                _PORTS.socketio().sleep(10)
            except Exception:
                time.sleep(10)
            now = time.time()
            pending_emits = []
            with _PORTS._lock():
                for room in list(_PORTS.rooms().values()):
                    if getattr(room, 'ai_match', False):
                        # Phelren rooms have their own action, pregame, and
                        # reconnect timers.  The multiplayer watchdog does not
                        # take their session action lock, so letting it resolve
                        # pending engine state could race a native mutation.
                        if _PORTS._phelren_room_native_completion_pending()(room):
                            continue
                        if (
                            _room_is_terminal(room)
                            and getattr(room, '_game_over_cleanup_timer', None) is None
                        ):
                            pending_emits.append(('game_over_cleanup', room))
                        continue
                    engine = getattr(room, 'engine', None)
                    if engine is None:
                        continue
                    if _room_is_terminal(room):
                        # State broadcasts normally arm this timer, but a room
                        # whose action lock is wedged cannot reach the broadcast
                        # path.  Always give terminal rooms an independent way
                        # to leave the in-memory registry.
                        if getattr(room, '_game_over_cleanup_timer', None) is None:
                            pending_emits.append(('game_over_cleanup', room))
                        continue
                    _PORTS._stamp_pending_interactions()(room)
                    if getattr(engine, 'phase', None) == 'mulligan':
                        # 2026-11-19：有人断线时暂停开局调度倒计时，等重连/兜底超时再恢复。
                        if _mulligan_force_due_locked(room, now):
                            try:
                                engine.force_finish_mulligan()
                                room._mulligan_deadline = None
                                _clear_mulligan_deadline_pause(room)
                                _PORTS.record_room_replay_keyframe()(room, 'mulligan_done')
                                _PORTS.admin_event()(
                                    'warning',
                                    f'force_finish_mulligan room={room.room_id}',
                                    room_id=room.room_id,
                                )
                                pending_emits.append(('state', room))
                            except Exception as exc:
                                _PORTS.admin_event()(
                                    'error',
                                    f'force_finish_mulligan failed room={room.room_id}: {exc}',
                                    room_id=room.room_id,
                                )
                    pending_response = getattr(engine, 'pending_response', None)
                    created = _pending_created_at(pending_response)
                    if pending_response and created:
                        age = now - created
                        last_notice = float(pending_response.get('_last_watchdog_notice', 0) or 0)
                        if age >= 120:
                            try:
                                if pending_response.get('forced_wait'):
                                    engine.resolve_forced_response()
                                elif room.mode == '2v2':
                                    while getattr(engine, 'pending_response', None) is pending_response:
                                        responders = _PORTS._pending_response_responder_ids()(room, pending_response)
                                        if not responders:
                                            raise RuntimeError('2v2 response window has no eligible responder')
                                        before_count = len(pending_response.get('counter_cards') or [])
                                        result = engine.handle_response(responders[0], None)
                                        after_count = len(pending_response.get('counter_cards') or [])
                                        if team_response_pass_stalled(
                                            pending_response, getattr(engine, 'pending_response', None),
                                            result, before_count, after_count=after_count,
                                        ):
                                            raise RuntimeError('2v2 response pass made no progress')
                                else:
                                    responder = 1 - int(pending_response.get('player_id', 0))
                                    engine.handle_response(responder, None)
                                _PORTS.admin_event()('warning', f'auto_resolve_pending_response room={room.room_id} age={age:.1f}', room_id=room.room_id)
                                pending_emits.append(('state', room))
                            except Exception as exc:
                                _PORTS.admin_event()('error', f'auto_resolve_pending_response failed room={room.room_id}: {exc}', room_id=room.room_id)
                                engine.pending_response = None
                                pending_emits.append(('state', room))
                        elif age >= 60 and now - last_notice >= 20:
                            pending_response['_last_watchdog_notice'] = now
                            _PORTS.admin_event()('warning', f'resend_pending_response room={room.room_id} age={age:.1f}', room_id=room.room_id)
                            pending_emits.append(('response', room))

                    pending_choice = getattr(engine, 'pending_choice', None)
                    created = _pending_created_at(pending_choice)
                    if pending_choice and created and now - created >= 120:
                        try:
                            player_id = int(pending_choice.get('player_id', getattr(engine, 'current_player', 0)))
                            result = engine.resolve_choice(player_id, {'cancel': True})
                            _PORTS.admin_event()('warning', f'auto_cancel_pending_choice room={room.room_id} result={result}', room_id=room.room_id)
                        except Exception as exc:
                            _PORTS.admin_event()('error', f'auto_cancel_pending_choice failed room={room.room_id}: {exc}', room_id=room.room_id)
                            engine.pending_choice = None
                        pending_emits.append(('state', room))

                    pending_ui = getattr(engine, 'pending_v2_ui', None)
                    created = _pending_created_at(pending_ui)
                    if pending_ui and created and now - created >= 120:
                        try:
                            player_id = int(pending_ui.get('player_id', getattr(engine, 'current_player', 0)))
                            request_id = pending_ui.get('request_id')
                            if request_id:
                                _PORTS._cancel_v2_ui_timeout()(('room', room.room_id), request_id)
                            result = engine.handle_v2_ui_response(player_id, request_id, {'button': 'cancel', 'values': {}})
                            _PORTS.admin_event()('warning', f'auto_cancel_pending_v2_ui room={room.room_id} result={result}', room_id=room.room_id)
                        except Exception as exc:
                            _PORTS.admin_event()('error', f'auto_cancel_pending_v2_ui failed room={room.room_id}: {exc}', room_id=room.room_id)
                            engine.pending_v2_ui = None
                        pending_emits.append(('state', room))
                    for old_sid, dc_info in list((getattr(room, 'disconnected_players', {}) or {}).items()):
                        try:
                            disconnected_pidx = int(dc_info.get('player_index', -1))
                        except Exception:
                            disconnected_pidx = -1
                        if getattr(room, 'mode', None) == '2v2' and _PORTS._room_player_dead()(room, disconnected_pidx):
                            continue
                        try:
                            disconnected_at = float(dc_info.get('disconnect_time') or now)
                        except Exception:
                            disconnected_at = now
                        if now - disconnected_at >= _PORTS._disconnect_info_timeout()(dc_info):
                            _PORTS.admin_event()('warning', f'reconnect_timeout watchdog room={room.room_id} sid={old_sid}', room_id=room.room_id)
                            pending_emits.append(('reconnect_timeout', room.room_id, old_sid))
            for item in pending_emits:
                kind = item[0]
                if kind == 'reconnect_timeout':
                    _PORTS.reconnect_timeout()(item[1], item[2])
                    continue
                if kind == 'game_over_cleanup':
                    _PORTS._schedule_game_over_cleanup()(item[1])
                    continue
                room = item[1]
                if kind == 'response':
                    _PORTS.emit_pending_response_requests()(room)
                _PORTS.broadcast_game_state()(room)
            _PORTS._recover_stale_phelren_capacity()()
        except Exception as exc:
            _PORTS.admin_event()('error', f'pending interaction watchdog error: {exc}')


def ensure_pending_interaction_watchdog_started():
    global _pending_interaction_watchdog_started
    if _PORTS._pending_interaction_watchdog_started():
        return
    _PORTS.set_pending_interaction_watchdog_started()(True)
    try:
        _PORTS.socketio().start_background_task(_pending_interaction_watchdog_worker)
    except Exception:
        threading.Thread(target=_pending_interaction_watchdog_worker, name='pending-interaction-watchdog', daemon=True).start()


def _room_current_action_player_disconnected(room, engine) -> bool:
    if room is None or engine is None:
        return False
    try:
        current = int(getattr(engine, 'current_player', -1))
    except Exception:
        current = -1
    sids = list(getattr(room, 'player_sids', []) or [])
    if current < 0 or current >= len(sids):
        return False
    current_sid = sids[current]
    return bool(current_sid and current_sid in getattr(room, 'disconnected_players', {}))


def _pending_player_id(pending, fallback=None):
    if not isinstance(pending, dict):
        return fallback
    for key in ('player_id', 'target_player_id', 'responder_id'):
        if key in pending:
            try:
                return int(pending.get(key))
            except Exception:
                return fallback
    return fallback


def _room_action_timer_paused(engine, room=None):
    try:
        current = int(getattr(engine, 'current_player', -1))
    except Exception:
        current = -1
    pending_choice = getattr(engine, 'pending_choice', None)
    if pending_choice and _pending_player_id(pending_choice, current) != current:
        return True
    pending_v2_ui = getattr(engine, 'pending_v2_ui', None)
    if pending_v2_ui and _pending_player_id(pending_v2_ui, current) != current:
        return True
    return bool(
        getattr(engine, 'pending_response', None)
        or getattr(engine, 'pending_ally_request', None)
        or _room_current_action_player_disconnected(room, engine)
        or _PORTS._room_has_blocking_disconnect()(room)
    )


def _clear_room_action_timer(room):
    room.action_timer_player = None
    room.action_timer_remaining = float(_PORTS.ACTION_TURN_SECONDS())
    room.action_timer_last_tick = time.time()


def _recover_started_room_action_phase(room):
    """Repair an opening turn left in the transient ``playing`` phase."""
    engine = getattr(room, 'engine', None)
    if (
        engine is None
        or getattr(room, 'started_at', None) is None
        or getattr(engine, 'game_over', False)
        or getattr(engine, 'phase', None) != 'playing'
    ):
        return False
    current = getattr(engine, 'current_player', None)
    try:
        current = int(current)
    except (TypeError, ValueError):
        return False
    if not 0 <= current < len(getattr(engine, 'players', []) or []):
        return False
    engine.phase = 'action'
    if not getattr(room, '_opening_action_phase_recovered', False):
        room._opening_action_phase_recovered = True
        _PORTS.admin_event()(
            'warning',
            f'recovered timerless opening turn room={getattr(room, "room_id", "?")} current={current}',
            room_id=getattr(room, 'room_id', None),
        )
    return True


def _sync_room_action_timer_after_state_change(room, now=None):
    """Reset the turn timer when engine-side auto flow changed the active player."""
    now = now or time.time()
    engine = getattr(room, 'engine', None)
    _recover_started_room_action_phase(room)
    if engine is None or getattr(engine, 'game_over', False) or getattr(engine, 'phase', None) != 'action':
        _clear_room_action_timer(room)
        return None
    current = getattr(engine, 'current_player', None)
    if current is None or current < 0:
        _clear_room_action_timer(room)
        return None
    if getattr(room, 'action_timer_player', None) != current:
        room.action_timer_player = current
        room.action_timer_remaining = float(_PORTS.ACTION_TURN_SECONDS())
        room.action_timer_last_tick = now
    return current


def _ensure_room_action_timer_locked(room, now=None):
    now = now or time.time()
    engine = getattr(room, 'engine', None)
    _recover_started_room_action_phase(room)
    if engine is None or getattr(engine, 'game_over', False) or getattr(engine, 'phase', None) != 'action':
        _clear_room_action_timer(room)
        return None
    current = getattr(engine, 'current_player', None)
    if current is None or current < 0:
        _clear_room_action_timer(room)
        return None
    return _sync_room_action_timer_after_state_change(room, now)


def _tick_room_action_timer_locked(room, now=None):
    now = now or time.time()
    engine = getattr(room, 'engine', None)
    current = _ensure_room_action_timer_locked(room, now)
    if current is None:
        return False
    if _room_action_timer_paused(engine, room):
        room.action_timer_last_tick = now
        return False
    elapsed = max(0.0, now - float(getattr(room, 'action_timer_last_tick', now) or now))
    room.action_timer_last_tick = now
    room.action_timer_remaining = max(0.0, float(getattr(room, 'action_timer_remaining', _PORTS.ACTION_TURN_SECONDS()) or 0) - elapsed)
    return room.action_timer_remaining <= 0


def _add_room_action_timer_bonus(room, seconds=None, expected_player=None):
    seconds = _PORTS.ACTION_TURN_CARD_BONUS_SECONDS() if seconds is None else seconds
    with _PORTS._lock():
        current = _ensure_room_action_timer_locked(room)
        if current is None:
            return
        if expected_player is not None and current != expected_player:
            return
        room.action_timer_remaining = max(0.0, float(room.action_timer_remaining or 0) + float(seconds))


def _room_timer_payload(room):
    engine = getattr(room, 'engine', None)
    if engine is None or getattr(engine, 'game_over', False) or getattr(engine, 'phase', None) != 'action':
        return {'turn_timer_remaining': None, 'turn_timer_total': int(_PORTS.ACTION_TURN_SECONDS())}
    current = getattr(engine, 'current_player', None)
    if getattr(room, 'action_timer_player', None) != current:
        room.action_timer_player = current
        room.action_timer_remaining = float(_PORTS.ACTION_TURN_SECONDS())
        room.action_timer_last_tick = time.time()
    remaining = int(math.ceil(max(0.0, float(getattr(room, 'action_timer_remaining', _PORTS.ACTION_TURN_SECONDS()) or 0))))
    return {
        'turn_timer_remaining': remaining,
        'turn_timer_total': int(_PORTS.ACTION_TURN_SECONDS()),
        'turn_timer_player': getattr(room, 'action_timer_player', None),
        'turn_timer_paused': _room_action_timer_paused(engine, room),
    }


def emit_turn_timer_update(room):
    """Send only timer fields so countdown ticks do not re-render the battle UI."""
    try:
        engine = getattr(room, 'engine', None)
        payload = {
            'room_id': getattr(room, 'room_id', None),
            'match_key': _PORTS.room_match_key()(room),
            'phase': getattr(engine, 'phase', None),
            'current_player': getattr(engine, 'current_player', None),
            **_room_timer_payload(room),
        }
        for sid in list(getattr(room, 'player_sids', []) or []):
            if _PORTS.room_player_session_is_current()(room, sid):
                _PORTS.socketio().emit('turn_timer_update', payload, room=sid)
        for sid in list(getattr(room, 'spectators', []) or []):
            if _PORTS.room_spectator_session_is_current()(room, sid):
                _PORTS.socketio().emit('turn_timer_update', payload, room=sid)
    except Exception as exc:
        _PORTS.admin_event()('error', f'turn_timer_update failed room={getattr(room, "room_id", "?")}: {exc}', room_id=getattr(room, 'room_id', None))


def _selected_opening_event_names(engine):
    names = {}
    for idx, picked_id in enumerate(getattr(engine, 'opening_event_picks', []) or []):
        if picked_id is None:
            continue
        ev = _PORTS._opening_event_by_id()(engine, picked_id)
        if ev:
            names[idx] = {
                'id': picked_id,
                'name': ev.get('name') or ev.get('name_cn') or ev.get('name_en') or str(picked_id),
                'name_cn': ev.get('name_cn') or ev.get('name') or str(picked_id),
                'name_en': ev.get('name_en') or ev.get('name') or str(picked_id),
            }
    return names


def _reset_pregame_deadline(room, pidx, status):
    if hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines.pop((pidx, status), None)


def _pause_pregame_deadlines_locked(room, now=None):
    """Keep pregame countdowns visually frozen while a blocking player reconnects."""
    if room is None or not hasattr(room, 'pregame_deadlines'):
        return
    now = now or time.time()
    last = getattr(room, 'pregame_pause_last_tick', None)
    room.pregame_pause_last_tick = now
    if last is None:
        return
    delta = max(0.0, now - float(last))
    if delta <= 0:
        return
    for key, deadline in list(room.pregame_deadlines.items()):
        try:
            room.pregame_deadlines[key] = float(deadline) + delta
        except Exception:
            continue


def _clear_pregame_deadline_pause(room):
    if room is None:
        return
    if hasattr(room, 'pregame_pause_last_tick'):
        try:
            delattr(room, 'pregame_pause_last_tick')
        except Exception:
            room.pregame_pause_last_tick = None


def _pause_mulligan_deadline_locked(room, now=None):
    """开局调度倒计时遇到有人断线时冻结：把 60 秒兜底截止时间按暂停时长顺延。"""
    if room is None:
        return
    deadline = getattr(room, '_mulligan_deadline', None)
    if deadline is None:
        return
    now = now or time.time()
    last = getattr(room, '_mulligan_pause_last_tick', None)
    room._mulligan_pause_last_tick = now
    if last is None:
        return
    delta = max(0.0, now - float(last))
    if delta <= 0:
        return
    try:
        room._mulligan_deadline = float(deadline) + delta
    except Exception:
        pass


def _clear_mulligan_deadline_pause(room):
    if room is None:
        return
    if hasattr(room, '_mulligan_pause_last_tick'):
        try:
            delattr(room, '_mulligan_pause_last_tick')
        except Exception:
            room._mulligan_pause_last_tick = None


def _mulligan_force_due_locked(room, now):
    """开局调度是否该被 60 秒兜底强制结束；有人断线时暂停、不强制。"""
    if _PORTS._room_has_blocking_disconnect()(room):
        _pause_mulligan_deadline_locked(room, now)
        return False
    _clear_mulligan_deadline_pause(room)
    deadline = getattr(room, '_mulligan_deadline', None)
    return bool(deadline) and now >= float(deadline)


def _draft_timer_total_for_player(engine, pidx):
    try:
        picks = getattr(engine, 'draft_picks', []) or []
        picked_count = len(picks[pidx] or []) if 0 <= int(pidx) < len(picks) else 0
    except Exception:
        picked_count = 0
    total = float(_PORTS.DRAFT_INITIAL_TIMEOUT_SECONDS()) + float(_PORTS.DRAFT_PICK_BONUS_SECONDS()) * max(0, picked_count)
    if _PORTS.DRAFT_TIMEOUT_SECONDS() is not None:
        total = min(float(_PORTS.DRAFT_TIMEOUT_SECONDS()), total)
    return max(1.0, total)


def _event_sub_choice_timeout_for_player(room=None, pidx=None):
    timeout = float(_PORTS.EVENT_SUB_CHOICE_TIMEOUT_SECONDS())
    if room is None or pidx is None:
        return timeout
    engine = getattr(room, 'engine', None)
    picks = getattr(engine, 'opening_event_picks', []) if engine is not None else []
    try:
        event_id = picks[int(pidx)]
    except (IndexError, TypeError, ValueError):
        event_id = None
    if str(event_id) == '11':
        timeout += float(_PORTS.FLORAL_ARRANGEMENT_TIMEOUT_BONUS_SECONDS())
    return max(1.0, timeout)


def _pregame_timeout_for_status(status, room=None, pidx=None):
    if status == 'event_select':
        return _PORTS.EVENT_SELECT_TIMEOUT_SECONDS()
    if status == 'event_reveal':
        return _PORTS.EVENT_REVEAL_TIMEOUT_SECONDS()
    if status == 'drafting':
        if room is not None and pidx is not None:
            engine = getattr(room, 'engine', None)
            if engine is not None:
                return _draft_timer_total_for_player(engine, pidx)
        return _PORTS.DRAFT_TIMEOUT_SECONDS()
    if status == 'sub_choice':
        return _event_sub_choice_timeout_for_player(room, pidx)
    return None


def _add_draft_pick_time_bonus(room, pidx, now=None):
    if not hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines = {}
    now = now or time.time()
    key = (pidx, 'drafting')
    deadline = room.pregame_deadlines.get(key)
    if deadline is None:
        deadline = now + _draft_timer_total_for_player(getattr(room, 'engine', None), pidx)
    else:
        deadline = float(deadline) + float(_PORTS.DRAFT_PICK_BONUS_SECONDS())
    max_deadline = now + _draft_timer_total_for_player(getattr(room, 'engine', None), pidx)
    room.pregame_deadlines[key] = min(deadline, max_deadline)


def _pregame_timer_payload(room, pidx, status=None, now=None):
    engine = getattr(room, 'engine', None)
    if engine is None:
        return {'pregame_timer_remaining': None, 'pregame_timer_total': None, 'pregame_timer_status': None, 'pregame_timer_paused': False}
    status = status or (engine.get_player_status(pidx) if hasattr(engine, 'get_player_status') else None)
    timeout = _pregame_timeout_for_status(status, room, pidx)
    if timeout is None:
        return {'pregame_timer_remaining': None, 'pregame_timer_total': None, 'pregame_timer_status': status, 'pregame_timer_paused': _PORTS._room_has_blocking_disconnect()(room)}
    now = now or time.time()
    if not hasattr(room, 'pregame_deadlines'):
        room.pregame_deadlines = {}
    key = (pidx, status)
    deadline = room.pregame_deadlines.get(key)
    if deadline is None:
        deadline = now + float(timeout)
        room.pregame_deadlines[key] = deadline
    return {
        'pregame_timer_remaining': int(math.ceil(max(0.0, float(deadline) - now))),
        'pregame_timer_total': int(timeout),
        'pregame_timer_status': status,
        'pregame_timer_paused': _PORTS._room_has_blocking_disconnect()(room),
    }


def _watched_pregame_timer_payload(room, pidx, now=None):
    engine = getattr(room, 'engine', None)
    if engine is None or not hasattr(engine, 'get_player_status'):
        return {}
    try:
        own_status = engine.get_player_status(pidx)
    except Exception:
        own_status = None
    if own_status != 'ready':
        return {}
    player_count = len(getattr(room, 'player_sids', []) or getattr(engine, 'players', []) or [])
    candidates = []
    for other_idx in range(player_count):
        if other_idx == pidx:
            continue
        try:
            status = engine.get_player_status(other_idx)
        except Exception:
            continue
        if status and status != 'ready':
            candidates.append((other_idx, status))
    if not candidates:
        return {
            'watching_pregame_timers': [],
            'watching_pregame_timer_player': None,
            'watching_pregame_timer_name': None,
            'watching_pregame_timer_status': None,
            'watching_pregame_timer_remaining': None,
            'watching_pregame_timer_total': None,
        }
    status_priority = {
        'event_select': 0,
        'event_reveal': 1,
        'drafting': 2,
        'sub_choice': 3,
    }
    names = getattr(engine, 'player_names', []) or []
    watching_timers = []
    for target_idx, target_status in sorted(
        candidates,
        key=lambda item: (status_priority.get(item[1], 99), item[0]),
    ):
        timer = _pregame_timer_payload(room, target_idx, target_status, now=now)
        watching_timers.append({
            'player': target_idx,
            'name': names[target_idx] if target_idx < len(names) else f'P{target_idx + 1}',
            'status': timer.get('pregame_timer_status'),
            'remaining': timer.get('pregame_timer_remaining'),
            'total': timer.get('pregame_timer_total'),
            'paused': timer.get('pregame_timer_paused'),
        })
    if not watching_timers:
        return {}
    first = watching_timers[0]
    return {
        'watching_pregame_timers': watching_timers,
        'watching_pregame_timer_player': first.get('player'),
        'watching_pregame_timer_name': first.get('name'),
        'watching_pregame_timer_status': first.get('status'),
        'watching_pregame_timer_remaining': first.get('remaining'),
        'watching_pregame_timer_total': first.get('total'),
        'watching_pregame_timer_paused': first.get('paused'),
    }


def emit_pregame_timer_update(room, pidx, status=None):
    try:
        if pidx < 0 or pidx >= len(getattr(room, 'player_sids', []) or []):
            return
        sid = room.player_sids[pidx]
        if not sid:
            return
        engine = getattr(room, 'engine', None)
        if status is None and engine is not None and hasattr(engine, 'get_player_status'):
            status = engine.get_player_status(pidx)
        payload = {
            'room_id': getattr(room, 'room_id', None),
            'match_key': _PORTS.room_match_key()(room),
            'your_id': pidx,
            'your_status': status,
            **_pregame_timer_payload(room, pidx, status),
        }
        payload.update(_watched_pregame_timer_payload(room, pidx))
        _PORTS.socketio().emit('pregame_timer_update', payload, room=sid)
    except Exception as exc:
        _PORTS.admin_event()('error', f'pregame_timer_update failed room={getattr(room, "room_id", "?")} pidx={pidx}: {exc}', room_id=getattr(room, 'room_id', None))


def _default_event_sub_choice(engine, pidx):
    event_id = str(getattr(engine, 'opening_event_picks', [None])[pidx])
    if event_id == '3':
        candidates = list(getattr(engine, 'draft_picks', [[]])[pidx] or [])
        selected = [
            str(def_id) for def_id in candidates
            if engine._opening_light_source_allowed(str(def_id))
        ][:5]
        return {'convert_def_ids': selected}
    if event_id == '5':
        for def_id in list(engine.fated_draw_pool_defs() if hasattr(engine, 'fated_draw_pool_defs') else []):
            if engine._card_allowed_for_fated_draw(str(def_id)):
                return {'add_def_ids': [str(def_id)]}
        return {}
    if event_id == '8':
        for def_id in list(getattr(engine, 'draft_picks', [[]])[pidx] or []):
            if str(def_id) != 'Yggdrasil':
                return {'yggdrasil_convert_def_id': str(def_id)}
        return {}
    if event_id == '11':
        candidates = list(engine.opening_event_topdeck_candidates(pidx)) if hasattr(engine, 'opening_event_topdeck_candidates') else []
        return {'deck_order_def_ids': candidates}
    return {}


def _auto_complete_draft_locked(room, pidx):
    engine = room.engine
    changed = False
    target_count = engine.draft_target_count(pidx) if hasattr(engine, 'draft_target_count') else _PORTS.DECK_SIZE()
    guard = 0
    while len(engine.draft_picks[pidx]) < target_count and guard < max(1, target_count + 5):
        guard += 1
        if not engine.draft_options[pidx]:
            engine._generate_draft_options_for_player(pidx)
        options = engine.draft_options[pidx] or []
        if not options:
            break
        def_id = getattr(options[0], 'def_id', None)
        if not def_id:
            break
        options_before = [getattr(card, 'def_id', '') for card in options]
        pick_result = engine.draft_pick(pidx, def_id)
        success = bool(pick_result.get('success')) if isinstance(pick_result, dict) else bool(pick_result)
        if not success:
            break
        changed = True
        if (
            _PORTS.DB_AVAILABLE()
            and room.mode in ('1v1', '2v2')
            and getattr(room, 'record_pregame_stats', True)
        ):
            try:
                _PORTS.enqueue_card_draft_pick()(_PORTS.room_card_draft_stats_mode()(room), options_before, def_id, rank_tier=_PORTS._room_rank_tier_for()(room, pidx))
            except Exception as exc:
                _PORTS.admin_event()('error', f'auto draft stats enqueue failed: {exc}', room_id=room.room_id)
        _PORTS.record_room_replay_action()(room, 'draft_pick', pidx, {'def_id': def_id, 'auto': True})
    if changed:
        if len(engine.draft_picks[pidx]) >= target_count and not engine.needs_sub_choice(pidx):
            engine.player_ready[pidx] = True
        _reset_pregame_deadline(room, pidx, 'drafting')
        _PORTS.admin_event()('game', f'auto_complete_draft room={room.room_id} pidx={pidx}', room_id=room.room_id)
    return changed


def _auto_select_opening_event_locked(room, pidx):
    engine = room.engine
    if getattr(engine, 'opening_event_picks', [None])[pidx] is not None:
        return False
    options = getattr(engine, 'opening_event_options', [[]])[pidx] or []
    first = next((ev for ev in options if ev), None)
    if not first:
        return False
    event_id = first.get('id')
    if not engine.select_opening_event(pidx, event_id):
        return False
    if getattr(room, 'record_pregame_stats', True):
        try:
            _PORTS.enqueue_opening_event_pick()(_PORTS.room_card_draft_stats_mode()(room), [str(ev.get('id')) for ev in options if ev and ev.get('id') is not None], event_id)
        except Exception as exc:
            _PORTS.admin_event()('error', f'auto opening event stats enqueue failed: {exc}', room_id=room.room_id)
    _PORTS.record_room_replay_action()(room, 'select_opening_event', pidx, {
        'event_id': event_id,
        'sub_choice': None,
        'auto': True,
    })
    _reset_pregame_deadline(room, pidx, 'event_select')
    _PORTS.admin_event()('game', f'auto_select_opening_event room={room.room_id} pidx={pidx} event={event_id}', room_id=room.room_id)
    return True


def _auto_confirm_opening_reveal_locked(room, pidx):
    engine = room.engine
    if getattr(engine, 'opening_event_picks', [None])[pidx] is None:
        return False
    if not all(pick is not None for pick in getattr(engine, 'opening_event_picks', [])):
        return False
    started = getattr(engine, 'player_draft_started', [False] * len(getattr(room, 'player_sids', []) or []))
    if pidx < len(started) and started[pidx]:
        return False
    engine.start_draft_for_player(pidx)
    _PORTS.record_room_replay_action()(room, 'confirm_opening_reveal', pidx, {'auto': True})
    _PORTS.record_room_replay_keyframe()(room, 'draft_start')
    _reset_pregame_deadline(room, pidx, 'event_reveal')
    _PORTS.admin_event()('game', f'auto_confirm_opening_reveal room={room.room_id} pidx={pidx}', room_id=room.room_id)
    return True


def _event_sub_choice_sequence_issue(engine, pidx):
    player_count = len(getattr(engine, 'players', []) or [])
    if pidx < 0 or pidx >= player_count:
        return 'invalid_player'
    if getattr(engine, 'phase', None) != 'draft':
        return 'not_draft_phase'
    if getattr(engine, 'opening_event_picks', [None] * player_count)[pidx] is None:
        return 'opening_event_missing'
    if not bool(getattr(engine, 'player_draft_started', [False] * player_count)[pidx]):
        return 'draft_not_started'
    picks = getattr(engine, 'draft_picks', [[] for _ in range(player_count)])[pidx]
    target = engine.draft_target_count(pidx) if hasattr(engine, 'draft_target_count') else _PORTS.DECK_SIZE()
    if getattr(engine, '_fancy_prebuilt_deck', False) and len(picks) == _PORTS.fancy_decks().FANCY_DECK_SIZE:
        target = len(picks)
    if len(picks) != target:
        return 'draft_incomplete'
    requires = getattr(engine, 'opening_event_requires_sub_choice', None)
    if not callable(requires) or not requires(pidx):
        return 'event_has_no_sub_choice'
    if bool(getattr(engine, 'player_ready', [False] * player_count)[pidx]):
        return 'already_ready'
    return None


def _pregame_security_details(engine, pidx, reason):
    player_count = len(getattr(engine, 'players', []) or [])
    picks = getattr(engine, 'draft_picks', [[] for _ in range(player_count)])
    event_picks = getattr(engine, 'opening_event_picks', [None] * player_count)
    started = getattr(engine, 'player_draft_started', [False] * player_count)
    ready = getattr(engine, 'player_ready', [False] * player_count)
    target = None
    if 0 <= pidx < player_count and hasattr(engine, 'draft_target_count'):
        target = engine.draft_target_count(pidx)
    return {
        'hard_illegal': False,
        'reason': reason,
        'pidx': pidx,
        'phase': getattr(engine, 'phase', None),
        'event_id': event_picks[pidx] if 0 <= pidx < len(event_picks) else None,
        'draft_started': bool(started[pidx]) if 0 <= pidx < len(started) else False,
        'draft_count': len(picks[pidx]) if 0 <= pidx < len(picks) else None,
        'draft_target': target,
        'ready': bool(ready[pidx]) if 0 <= pidx < len(ready) else False,
    }


def _auto_submit_event_sub_choice_locked(room, pidx):
    engine = room.engine
    if _event_sub_choice_sequence_issue(engine, pidx) is not None:
        return False
    if not engine.needs_sub_choice(pidx):
        return False
    sub_choice = _default_event_sub_choice(engine, pidx)
    engine.opening_event_sub_choices[pidx] = sub_choice or {}
    engine.player_ready[pidx] = True
    _PORTS.record_room_replay_action()(room, 'submit_event_sub_choice', pidx, {
        'event_id': engine.opening_event_picks[pidx],
        'sub_choice': sub_choice or {},
        'auto': True,
    })
    _reset_pregame_deadline(room, pidx, 'sub_choice')
    _PORTS.admin_event()('game', f'auto_submit_event_sub_choice room={room.room_id} pidx={pidx}', room_id=room.room_id)
    return True


def _auto_complete_timed_out_pregame_player_locked(room, pidx):
    """Advance a timed-out setup slot without bypassing normal game startup."""
    engine = getattr(room, 'engine', None)
    if engine is None or not hasattr(engine, 'get_player_status'):
        return False
    changed = False
    # A player can move through event selection, reveal, draft, and an event
    # sub-choice. Stop when another player's input is required.
    for _ in range(8):
        status = engine.get_player_status(pidx)
        if status == 'ready':
            break
        if status == 'event_select':
            advanced = _auto_select_opening_event_locked(room, pidx)
        elif status == 'event_reveal':
            advanced = _auto_confirm_opening_reveal_locked(room, pidx)
        elif status == 'drafting':
            advanced = _auto_complete_draft_locked(room, pidx)
        elif status == 'sub_choice':
            advanced = _auto_submit_event_sub_choice_locked(room, pidx)
        else:
            break
        changed = bool(advanced) or changed
        if not advanced:
            break
    return changed


def _room_timer_worker():
    while True:
        try:
            try:
                _PORTS.socketio().sleep(max(0.25, _PORTS.ROOM_TIMER_TICK_SECONDS()))
            except Exception:
                time.sleep(max(0.25, _PORTS.ROOM_TIMER_TICK_SECONDS()))
            now = time.time()
            expired_turns = []
            timer_broadcast_rooms = set()
            pregame_timer_updates = set()
            pregame_updates = set()
            start_rooms = set()
            mod_draw_updates = set()
            mod_draw_completions = []
            response_expired_rooms = set()
            with _PORTS._lock():
                for room in list(_PORTS.rooms().values()):
                    # Phelren rooms are driven by _run_ai_test_match_timer.
                    # Running the multiplayer timer as well would mutate the
                    # same engine without the Phelren session action lock.
                    if getattr(room, 'ai_match', False):
                        continue
                    engine = getattr(room, 'engine', None)
                    if engine is None or getattr(engine, 'game_over', False):
                        continue
                    if getattr(room, 'reality_ban_active', False):
                        # 操纵现实：ban 阶段到点自动结算（未提交者视为跳过）。
                        if not _PORTS._room_has_blocking_disconnect()(room):
                            _clear_pregame_deadline_pause(room)
                            reality_deadline = (
                                room.pregame_deadlines.get((-1, 'reality_ban'))
                                if hasattr(room, 'pregame_deadlines') else None
                            )
                            if reality_deadline is not None and now >= float(reality_deadline):
                                _PORTS._complete_reality_ban_locked()(room)
                        continue
                    if getattr(room, 'mod_draw_active', False):
                        if _PORTS._room_has_blocking_disconnect()(room):
                            _pause_pregame_deadlines_locked(room, now)
                        else:
                            _clear_pregame_deadline_pause(room)
                            deadline = (
                                room.pregame_deadlines.get((-1, 'mod_draw'))
                                if hasattr(room, 'pregame_deadlines') else None
                            )
                            if deadline is not None and now >= float(deadline):
                                mod_draw_completions.append(room)
                        last_tick = float(getattr(room, 'mod_draw_last_tick', 0.0) or 0.0)
                        if now - last_tick >= 1.0:
                            room.mod_draw_last_tick = now
                            mod_draw_updates.add(room)
                        continue
                    # 响应窗口有服务端时限：客户端挂起/掉线时也能自动「不反制」，
                    # 否则出牌方会一直停在「等待响应」。
                    if _PORTS._expire_pending_response_locked()(room, now):
                        response_expired_rooms.add(room)
                        continue
                    was_action = getattr(engine, 'phase', None) == 'action'
                    if _tick_room_action_timer_locked(room, now):
                        expired_turns.append((room, getattr(engine, 'current_player', None)))
                    elif was_action:
                        timer_broadcast_rooms.add(room)
                    player_count = len(getattr(room, 'player_sids', []) or [])
                    if _PORTS._room_has_blocking_disconnect()(room):
                        # 断线会暂停 pregame 倒计时（等重连），但**不能无限冻结**：
                        # 此前一场选牌阶段有人断线，整局就永久卡死、房间变幽灵。
                        # 部分离线超过 PREGAME_DISCONNECT_FORCE_SECONDS：把这些玩家的
                        # 槽位标记 timeout_defeated，走既有 auto-complete 机器代替打完；
                        # 全员离线超过 PREGAME_DISCONNECT_CLOSE_SECONDS：直接关房。
                        since = getattr(room, '_pregame_blocking_since', None)
                        if since is None:
                            room._pregame_blocking_since = now
                            since = now
                        blocked_seconds = now - float(since)
                        online_sids = [
                            sid for sid in (room.player_sids or [])
                            if sid in (_PORTS.players() or {})
                        ]
                        if blocked_seconds >= _PORTS.PREGAME_DISCONNECT_CLOSE_SECONDS() and not online_sids:
                            room_id = getattr(room, 'room_id', '?')
                            for psid in (room.player_sids or []):
                                info = _PORTS.players().get(psid)
                                if info is not None:
                                    info['room_id'] = None
                                    if info.get('status') == 'minigame':
                                        pass
                                    else:
                                        info['status'] = 'lobby'
                            _PORTS.rooms().pop(getattr(room, 'room_id', None), None)
                            _PORTS.admin_event()('game', f'pregame room {room_id} closed: all players offline {blocked_seconds:.0f}s', room_id=room_id)
                            continue
                        if blocked_seconds >= _PORTS.PREGAME_DISCONNECT_FORCE_SECONDS():
                            disconnected_indexes = {
                                pidx for pidx, sid in enumerate(room.player_sids or [])
                                if sid not in (_PORTS.players() or {})
                            }
                            defeated = set(getattr(room, 'disconnect_timeout_defeated', set()) or set())
                            defeated |= disconnected_indexes
                            room.disconnect_timeout_defeated = defeated
                            _clear_pregame_deadline_pause(room)
                            # 落到下方常规 deadline 处理：defeated 槽位立即 force_progress
                        else:
                            _pause_pregame_deadlines_locked(room, now)
                            if hasattr(engine, 'get_player_status'):
                                for pidx in range(player_count):
                                    try:
                                        status = engine.get_player_status(pidx)
                                    except Exception:
                                        status = None
                                    if _pregame_timeout_for_status(status, room, pidx) is not None:
                                        pregame_timer_updates.add((room, pidx, status))
                            continue
                    _clear_pregame_deadline_pause(room)
                    room._pregame_blocking_since = None
                    pregame_statuses = []
                    timeout_defeated = set(getattr(room, 'disconnect_timeout_defeated', set()) or set())
                    for pidx in range(player_count):
                        status = engine.get_player_status(pidx) if hasattr(engine, 'get_player_status') else None
                        pregame_statuses.append(status)
                        timeout = _pregame_timeout_for_status(status, room, pidx)
                        if timeout is None:
                            continue
                        force_progress = pidx in timeout_defeated
                        key = (pidx, status)
                        deadline = room.pregame_deadlines.get(key) if hasattr(room, 'pregame_deadlines') else None
                        if deadline is None:
                            deadline = now if force_progress else now + float(timeout)
                            room.pregame_deadlines[key] = deadline
                            pregame_timer_updates.add((room, pidx, status))
                            if not force_progress:
                                continue
                        pregame_timer_updates.add((room, pidx, status))
                        if not force_progress and now < deadline:
                            continue
                        changed = False
                        if status == 'event_select':
                            changed = _auto_select_opening_event_locked(room, pidx)
                        elif status == 'event_reveal':
                            changed = _auto_confirm_opening_reveal_locked(room, pidx)
                        elif status == 'drafting':
                            changed = _auto_complete_draft_locked(room, pidx)
                        elif status == 'sub_choice':
                            changed = _auto_submit_event_sub_choice_locked(room, pidx)
                        if changed:
                            for pi in range(len(room.player_sids)):
                                pregame_updates.add((room, pi))
                            if all(engine.player_ready[pi] for pi in range(len(room.player_sids))):
                                start_rooms.add(room)
                    if any(status and status != 'ready' for status in pregame_statuses):
                        for pidx, status in enumerate(pregame_statuses):
                            if status == 'ready':
                                pregame_timer_updates.add((room, pidx, None))
                        last_resend = float(getattr(room, 'pregame_state_last_resend', 0.0) or 0.0)
                        if now - last_resend >= max(1.0, float(_PORTS.PREGAME_STATE_RESEND_SECONDS())):
                            room.pregame_state_last_resend = now
                            for pi in range(len(room.player_sids)):
                                pregame_updates.add((room, pi))
                    elif pregame_statuses and all(status == 'ready' for status in pregame_statuses):
                        if getattr(engine, 'phase', None) in ('event_select', 'event_reveal', 'draft'):
                            start_rooms.add(room)
            for room in mod_draw_updates:
                _PORTS.send_mod_draw_state()(room)
            for room in mod_draw_completions:
                with _PORTS._lock():
                    if getattr(room, 'mod_draw_active', False):
                        _PORTS._complete_mod_draw_locked()(room)
            for room, pidx in expired_turns:
                if pidx is None:
                    continue
                action_lock = getattr(room, 'action_lock', None)
                acquired = action_lock.acquire(blocking=False) if action_lock is not None else True
                if not acquired:
                    continue
                try:
                    with _PORTS._lock():
                        engine = getattr(room, 'engine', None)
                        if (
                            engine is None
                            or getattr(engine, 'game_over', False)
                            or getattr(engine, 'phase', None) != 'action'
                            or getattr(engine, 'current_player', None) != pidx
                            or _room_action_timer_paused(engine, room)
                        ):
                            continue
                        pending_choice = getattr(engine, 'pending_choice', None)
                        if pending_choice:
                            try:
                                pending_player_id = int(pending_choice.get('player_id', pidx))
                            except Exception:
                                pending_player_id = pidx
                            if pending_player_id == pidx:
                                result = engine.resolve_choice(pidx, {'cancelled': True})
                                _PORTS._stamp_pending_interactions()(room)
                                _PORTS.admin_event()('game', f'auto_cancel_choice_before_end_turn room={room.room_id} pidx={pidx} result={result}', room_id=room.room_id)
                                if getattr(engine, 'pending_choice', None) is not None:
                                    continue
                        pending_ui = getattr(engine, 'pending_v2_ui', None)
                        if pending_ui:
                            try:
                                pending_player_id = int(pending_ui.get('player_id', pidx))
                            except Exception:
                                pending_player_id = pidx
                            if pending_player_id == pidx:
                                request_id = str(pending_ui.get('request_id') or '')
                                if request_id:
                                    _PORTS._cancel_v2_ui_timeout()(('room', room.room_id), request_id)
                                result = engine.handle_v2_ui_response(pidx, request_id, {'button': 'cancel', 'values': {}})
                                _PORTS._stamp_pending_interactions()(room)
                                _PORTS.admin_event()('game', f'auto_cancel_v2_ui_before_end_turn room={room.room_id} pidx={pidx} result={result}', room_id=room.room_id)
                                if getattr(engine, 'pending_v2_ui', None) is not None:
                                    continue
                        result = engine.end_turn(pidx)
                        _PORTS._stamp_pending_interactions()(room)
                        _clear_room_action_timer(room)
                        if result.get('success'):
                            _sync_room_action_timer_after_state_change(room)
                    if result.get('success'):
                        _PORTS.record_room_replay_action()(room, 'end_turn', pidx, {'auto': True})
                        try:
                            _PORTS.record_player_timeout_reputation()(room, pidx)
                        except Exception as reputation_exc:
                            _PORTS.admin_event()('error', f'timeout reputation failed: {reputation_exc}', room_id=room.room_id)
                        _PORTS.admin_event()('game', f'auto_end_turn room={room.room_id} pidx={pidx}', room_id=room.room_id)
                    _PORTS.broadcast_game_state()(room)
                except Exception as exc:
                    _PORTS.admin_event()('error', f'auto_end_turn failed room={getattr(room, "room_id", "?")}: {exc}', room_id=getattr(room, 'room_id', None))
                finally:
                    if action_lock is not None:
                        action_lock.release()
            for room in response_expired_rooms:
                emit_turn_timer_update(room)
                _PORTS.broadcast_game_state()(room)
                _PORTS.emit_pending_interaction_after_state_change()(room, reason='response_expired')
            for room in timer_broadcast_rooms:
                if room not in {item[0] for item in expired_turns}:
                    emit_turn_timer_update(room)
            for room, pidx, _status in pregame_timer_updates:
                # A timeout may have advanced this player since the tuple was
                # queued. Emit the current status rather than the stale one.
                emit_pregame_timer_update(room, pidx)
            for room in start_rooms:
                _PORTS.schedule_start_game()(room)
            for room, pidx in pregame_updates:
                if room not in start_rooms:
                    _PORTS.schedule_pregame_state()(room, pidx, allow_sub_choice=True)
        except Exception as exc:
            _PORTS.admin_event()('error', f'room timer worker error: {exc}')


def ensure_room_timer_worker_started():
    global _room_timer_worker_started
    if _PORTS._room_timer_worker_started():
        return
    _PORTS.set_room_timer_worker_started()(True)
    try:
        _PORTS.socketio().start_background_task(_room_timer_worker)
    except Exception:
        threading.Thread(target=_room_timer_worker, name='room-timer-worker', daemon=True).start()


def install_room_timing(ports: RoomTimingPorts) -> None:
    """安装宿主端口：必须在使用本模块任何函数前调用一次（app 模块导入期调用）。"""
    global _PORTS
    _PORTS = ports
