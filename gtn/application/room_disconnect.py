"""Room disconnect blockers, timeout state and terminal outcomes.

The host still owns locking, session matching, timer scheduling and emission.
This module mutates the room/engine supplied by its caller; it owns no room or
session registry and starts no work on import.
"""

import math
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from .pending_response_projection import _counter_card_responder_id
from .response_recovery import team_response_pass_stalled


def _room_player_dead(room, player_index):
    try:
        if player_index < 0 or player_index >= len(getattr(room.engine, 'players', [])):
            return False
        return getattr(room.engine.players[player_index], 'health', 1) <= 0
    except Exception:
        return False


def _mark_player_defeated_state(room, player_index, state):
    if not isinstance(state, dict):
        return
    defeated = (
        getattr(room, 'mode', None) == '2v2'
        and _room_player_dead(room, player_index)
        and not getattr(room.engine, 'game_over', False)
    )
    state['player_defeated'] = defeated
    state['you_defeated'] = defeated


def _room_blocking_player_sids(room):
    if getattr(room, 'mode', None) == '2v2':
        timeout_defeated = set(getattr(room, 'disconnect_timeout_defeated', set()) or set())
        return [
            psid for idx, psid in enumerate(room.player_sids)
            if idx not in timeout_defeated and not _room_player_dead(room, idx)
        ]
    return list(room.player_sids)


def _room_all_blocking_players_disconnected(room):
    blocking_sids = _room_blocking_player_sids(room)
    return bool(blocking_sids) and all(s in room.disconnected_players for s in blocking_sids)


def _room_has_blocking_disconnect(room):
    if room is None:
        return False
    disconnected = getattr(room, 'disconnected_players', {}) or {}
    if not disconnected:
        return False
    return any(sid in disconnected for sid in _room_blocking_player_sids(room))


def _clear_engine_turn_card_tracking(engine, player_index=None):
    clear_tracking = getattr(engine, '_clear_turn_card_tracking', None)
    if callable(clear_tracking):
        try:
            clear_tracking(player_index)
            return
        except Exception:
            traceback.print_exc()
    players_to_clear = getattr(engine, 'players', []) if player_index is None else []
    if player_index is not None:
        try:
            players_to_clear = [engine.players[int(player_index)]]
        except (AttributeError, IndexError, TypeError, ValueError):
            players_to_clear = []
    for player_state in players_to_clear:
        player_state.cards_played_this_turn = {}
        player_state.cards_played_this_turn_instance_ids = []


def _force_player_death_ignoring_saves(room, player_index, nickname='', reason='强制死亡', log=True, check_game_over=True):
    """Set a player to dead without triggering Bandage, Yggdrasil, or invincible saves."""
    e = getattr(room, 'engine', None)
    if e is None or player_index < 0 or player_index >= len(getattr(e, 'players', [])):
        return False
    ps = e.players[player_index]
    was_alive = int(getattr(ps, 'health', 0) or 0) > 0
    ps.health = 0
    ps.invincible = False
    ps.bandage_active = False
    ps.bandage_death_pending = False
    ps.skip_turn = 0
    _clear_engine_turn_card_tracking(e, player_index)
    if hasattr(e, '_clear_invincible_state'):
        try:
            e._clear_invincible_state(player_index)
        except Exception:
            ps.invincible = False
    fatal_reactions_enabled = getattr(e, '_fatal_reactions_enabled', True)
    try:
        e._fatal_reactions_enabled = False
        if getattr(room, 'mode', None) == '2v2' and hasattr(e, '_on_player_death'):
            e._on_player_death(player_index)
        elif check_game_over and hasattr(e, '_check_game_over'):
            e._check_game_over()
    finally:
        e._fatal_reactions_enabled = fatal_reactions_enabled
    ps.health = 0
    ps.invincible = False
    ps.bandage_active = False
    ps.bandage_death_pending = False
    if log and was_alive:
        e.log_msg(f"{nickname or e.pn(player_index)}{reason}，已判定阵亡。")
    return was_alive


def _clear_room_pending_on_forfeit(room):
    e = room.engine
    e.pending_response = None
    e.pending_choice = None
    if hasattr(e, 'pending_v2_ui'):
        e.pending_v2_ui = None
    if hasattr(e, 'pending_ally_request'):
        e.pending_ally_request = None
    room.pending_surrender_request = None


def _cancel_room_reconnect_timers(room):
    for timer in list(getattr(room, 'reconnect_timers', {}).values()):
        try:
            timer.cancel()
        except Exception:
            pass
    room.reconnect_timers.clear()
    both_timer = getattr(room, 'both_dc_timer', None)
    if both_timer:
        try:
            both_timer.cancel()
        except Exception:
            pass
        room.both_dc_timer = None


def _room_team_for_player(room, player_index):
    e = room.engine
    if room.mode == '2v2' and hasattr(e, 'team_of'):
        try:
            return int(e.team_of(player_index))
        except Exception:
            return -1
    if player_index in (0, 1):
        return int(player_index)
    return -1


def _room_disconnected_teams(room):
    teams_seen = set()
    for dc_info in getattr(room, 'disconnected_players', {}).values():
        try:
            pidx = int(dc_info.get('player_index', -1))
        except Exception:
            pidx = -1
        team = _room_team_for_player(room, pidx)
        if team >= 0:
            teams_seen.add(team)
    return teams_seen


def _blocking_disconnect_start(room: Any, dc_info: Any, now: float) -> tuple[int, float] | None:
    try:
        pidx = int(dc_info.get('player_index', -1))
    except Exception:
        return None
    if pidx < 0 or (getattr(room, 'mode', None) == '2v2' and _room_player_dead(room, pidx)):
        return None
    try:
        disconnected_at = float(dc_info.get('disconnect_time') or now)
    except Exception:
        disconnected_at = now
    return pidx, disconnected_at


def _set_room_draw(room, log_message):
    e = room.engine
    e.game_over = True
    e.winner = -1
    if hasattr(e, 'winning_team'):
        e.winning_team = -1
    e.phase = 'game_over'
    _clear_engine_turn_card_tracking(e)
    e.log_msg(log_message)
    return True


def _set_room_winner(engine: Any, winner: int, *, team_result: bool = False) -> None:
    engine.game_over = True
    if team_result:
        engine.winning_team = winner
    engine.winner = winner
    engine.phase = 'game_over'
    _clear_engine_turn_card_tracking(engine)


def _finish_room_by_health_tiebreak(room, reason='双方中途退出'):
    e = room.engine
    if getattr(e, 'game_over', False):
        return False
    _clear_room_pending_on_forfeit(room)
    if room.mode == '2v2' and hasattr(e, 'teams'):
        try:
            team_h = [
                sum(int(getattr(e.players[pidx], 'health', 0)) for pidx in e.teams[0]),
                sum(int(getattr(e.players[pidx], 'health', 0)) for pidx in e.teams[1]),
            ]
        except Exception:
            team_h = [0, 0]
        if team_h[0] == team_h[1]:
            return _set_room_draw(room, f"{reason}，双方队伍H总和相同（{team_h[0]}），平局！")
        winner_team = 0 if team_h[0] > team_h[1] else 1
        _set_room_winner(e, winner_team, team_result=True)
        e.log_msg(f"{reason}，按队伍H总和判定：队伍{winner_team + 1}获胜（{team_h[0]}:{team_h[1]}）！")
        return True
    if len(getattr(e, 'players', [])) < 2:
        return False
    h0 = int(getattr(e.players[0], 'health', 0))
    h1 = int(getattr(e.players[1], 'health', 0))
    if h0 == h1:
        return _set_room_draw(room, f"{reason}，双方H相同（{h0}），平局！")
    winner = 0 if h0 > h1 else 1
    _set_room_winner(e, winner)
    e.log_msg(f"{reason}，按当前H判定：{e.pn(winner)}获胜（{h0}:{h1}）！")
    return True


def _finish_room_by_forfeit(room, player_index, nickname, reason='中途退出'):
    e = room.engine
    if getattr(e, 'game_over', False):
        return False
    if player_index < 0 or player_index >= len(getattr(e, 'players', [])):
        return False
    _clear_room_pending_on_forfeit(room)
    if room.mode == '2v2' and hasattr(e, 'team_of'):
        losing_team = _room_team_for_player(room, player_index)
        if losing_team < 0:
            return False
        _force_player_death_ignoring_saves(room, player_index, nickname, reason, log=False, check_game_over=False)
        winning_team = 1 - losing_team
        _set_room_winner(e, winning_team, team_result=True)
        e.log_msg(f"{nickname}{reason}，队伍{winning_team + 1}获胜！")
        return True
    winner = 1 - player_index
    _force_player_death_ignoring_saves(room, player_index, nickname, reason, log=False, check_game_over=False)
    _set_room_winner(e, winner)
    e.log_msg(f"{nickname}{reason}，{e.pn(winner)}获胜！")
    return True


class _AdminEvent(Protocol):
    def __call__(self, kind: str, message: str, /, **extra: Any) -> None: ...


@dataclass(frozen=True, slots=True)
class RoomDisconnect:
    """Host seams for room disconnect helpers requiring application services.

    Callback getters resolve their host bindings at the original call sites.
    Callers continue to own the locks on the room, engine and live player view.
    """

    wall_now: Callable[[], float]
    get_player_nickname: Callable[[], Callable[[Any, str, str], str]]
    default_timeout_seconds: Callable[[], int]
    get_online_player_indices: Callable[[], Callable[[Any], set[int]]]
    get_pending_response_responders: Callable[[], Callable[[Any, Any], list[int]]]
    get_admin_event: Callable[[], _AdminEvent]
    get_clear_mulligan_pause: Callable[[], Callable[[Any], None]]
    get_record_replay_keyframe: Callable[[], Callable[[Any, str], object]]

    def _resolve_pending_response_for_disconnect(self, room, player_index):
        """Prevent a disconnected responder from leaving a card permanently pending."""
        engine = getattr(room, 'engine', None)
        pending = getattr(engine, 'pending_response', None) if engine is not None else None
        if not pending:
            return False
        try:
            disconnected_idx = int(player_index)
        except Exception:
            return False

        if room.mode == '2v2':
            if not any(
                _counter_card_responder_id(card) == disconnected_idx
                for card in (pending.get('counter_cards') or [])
            ):
                return False
            try:
                before_count = len(pending.get('counter_cards') or [])
                result = engine.handle_response(disconnected_idx, None)
                if team_response_pass_stalled(
                    pending, getattr(engine, 'pending_response', None), result, before_count,
                ):
                    raise RuntimeError('2v2 disconnected response pass made no progress')
                while getattr(engine, 'pending_response', None) is pending:
                    remaining_responders = self.get_pending_response_responders()(room, pending)
                    online_indices = self.get_online_player_indices()(room)
                    if any(ridx in online_indices for ridx in remaining_responders):
                        break
                    if not remaining_responders:
                        raise RuntimeError('2v2 response window has no eligible responder')
                    before_count = len(pending.get('counter_cards') or [])
                    result = engine.handle_response(remaining_responders[0], None)
                    if team_response_pass_stalled(
                        pending, getattr(engine, 'pending_response', None), result, before_count,
                    ):
                        raise RuntimeError('2v2 disconnected response pass made no progress')
            except Exception as exc:
                self.get_admin_event()('error', f'auto-resolve pending 2v2 response failed: {exc}', room_id=getattr(room, 'room_id', None))
                engine.pending_response = None
            return True

        try:
            player_id = int(pending.get('player_id', -1))
        except Exception:
            player_id = -1
        responder_id = 1 - player_id
        if disconnected_idx != responder_id:
            return False
        try:
            engine.handle_response(responder_id, None)
        except Exception as exc:
            self.get_admin_event()('error', f'auto-resolve pending response failed: {exc}', room_id=getattr(room, 'room_id', None))
            engine.pending_response = None
        return True

    def _resolve_pending_ally_request_for_disconnect(self, room, player_index):
        engine = getattr(room, 'engine', None)
        req = getattr(engine, 'pending_ally_request', None) if engine is not None else None
        if not req:
            return False
        try:
            disconnected_idx = int(player_index)
        except Exception:
            return False
        if req.get('target_player_id') == disconnected_idx:
            try:
                engine.handle_ally_consent(disconnected_idx, False)
            except Exception as exc:
                self.get_admin_event()('error', f'auto-decline ally request failed: {exc}', room_id=getattr(room, 'room_id', None))
                engine.pending_ally_request = None
            return True
        if req.get('player_id') == disconnected_idx:
            engine.pending_ally_request = None
            return True
        return False

    def _resolve_disconnect_blockers(self, room, player_index):
        changed = False
        if self._resolve_pending_ally_request_for_disconnect(room, player_index):
            changed = True
        if self._resolve_pending_response_for_disconnect(room, player_index):
            changed = True
        return self._submit_disconnected_mulligan(room, player_index) or changed

    def _submit_disconnected_mulligan(self, room, player_index):
        engine = getattr(room, 'engine', None)
        submit = getattr(engine, 'submit_mulligan', None)
        if getattr(engine, 'phase', None) != 'mulligan' or not callable(submit):
            return False
        try:
            idx = int(player_index)
        except (TypeError, ValueError):
            return False
        picks = getattr(engine, 'mulligan_picks', None) or []
        if not 0 <= idx < len(picks) or picks[idx] is not None:
            return False
        result = submit(idx, [])
        if not isinstance(result, dict) or not result.get('success'):
            return False
        if result.get('resolved'):
            room._mulligan_deadline = None
            self.get_clear_mulligan_pause()(room)
            self.get_record_replay_keyframe()(room, 'mulligan_done')
        return True

    def _force_2v2_disconnect_death(self, room, player_index, nickname, reason='断线超时'):
        engine = room.engine
        if room.mode != '2v2' or not 0 <= player_index < len(getattr(engine, 'players', [])):
            return False
        phase = getattr(engine, 'phase', None)
        if phase in ('event_select', 'event_reveal', 'draft'):
            # The opening decks and hands must exist before settling a defeat.
            return False
        was_alive = _force_player_death_ignoring_saves(room, player_index, nickname, reason, log=True)
        if getattr(engine, 'game_over', False):
            return was_alive
        if phase == 'mulligan':
            # The first seat has been chosen, but the first turn has not started.
            self._submit_disconnected_mulligan(room, player_index)
        elif getattr(engine, 'current_player', None) == player_index:
            advance = getattr(engine, '_advance_turn', None)
            if callable(advance):
                advance()
            else:
                engine.phase = 'action'
        elif getattr(engine, 'phase', None) in ('response', 'choice'):
            engine.phase = 'action'
        return was_alive

    def _apply_pregame_disconnect_timeout_deaths(self, room):
        """Apply setup-time 2v2 forfeits after decks and opening hands exist."""
        if getattr(room, 'mode', None) != '2v2':
            return
        defeated = sorted(set(getattr(room, 'disconnect_timeout_defeated', set()) or set()))
        for player_index in defeated:
            if getattr(room.engine, 'game_over', False):
                break
            if _room_player_dead(room, player_index):
                continue
            sid = room.player_sids[player_index] if 0 <= player_index < len(room.player_sids) else None
            nickname = self.get_player_nickname()(room, sid, f'P{player_index + 1}') if sid is not None else f'P{player_index + 1}'
            self._force_2v2_disconnect_death(room, player_index, nickname)

    def _disconnect_info_timeout(self, dc_info):
        try:
            return max(0.0, float((dc_info or {}).get('reconnect_timeout', self.default_timeout_seconds())))
        except (TypeError, ValueError):
            return float(self.default_timeout_seconds())

    def _room_timed_out_disconnected_teams(self, room, now=None):
        """Return teams whose blocking player has been disconnected for the full timeout."""
        now = now or self.wall_now()
        teams_seen = set()
        for dc_info in getattr(room, 'disconnected_players', {}).values():
            timing = _blocking_disconnect_start(room, dc_info, now)
            if timing is None:
                continue
            pidx, disconnected_at = timing
            if now - disconnected_at < self._disconnect_info_timeout(dc_info):
                continue
            team = _room_team_for_player(room, pidx)
            if team >= 0:
                teams_seen.add(team)
        return teams_seen

    def _room_disconnect_state_payload(self, room, viewer_sid=None):
        now = self.wall_now()
        entries = []
        min_timeout = None
        disconnected = getattr(room, 'disconnected_players', None)
        for dc_sid, dc_info in list(disconnected.items()) if disconnected else ():
            if viewer_sid is not None and dc_sid == viewer_sid:
                continue
            timing = _blocking_disconnect_start(room, dc_info, now)
            if timing is None:
                continue
            pidx, disconnected_at = timing
            timeout = self._disconnect_info_timeout(dc_info)
            remaining = int(math.ceil(max(0.0, timeout - (now - disconnected_at))))
            nickname = dc_info.get('nickname') or self.get_player_nickname()(room, dc_sid, f'P{pidx + 1}')
            timeout_seconds = int(timeout)
            entries.append({
                'sid': dc_sid,
                'player_index': pidx,
                'nickname': nickname,
                'disconnect_time': disconnected_at,
                'remaining': remaining,
                'timeout': timeout_seconds,
                'attempt': int(dc_info.get('disconnect_attempt', 1) or 1),
            })
            if min_timeout is None or timeout_seconds < min_timeout:
                min_timeout = timeout_seconds
        if len(entries) > 1:
            entries.sort(key=lambda item: (item['remaining'], item['player_index']))
        default_timeout = self.default_timeout_seconds()
        return {
            'disconnect_state': {
                'active': bool(entries),
                'players': entries,
                'reconnect_timeout': min_timeout if entries else default_timeout,
                'wait_forever': False,
            }
        }
