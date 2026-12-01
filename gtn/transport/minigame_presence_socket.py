"""Socket.IO presence for the Leisure Garden minigames."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ContextManager

from flask_socketio import SocketIO


@dataclass(frozen=True)
class MinigamePresenceSocketPorts:
    sid: Callable[[], str]
    session_get: Callable[[str], Any]
    is_minigame: Callable[[str], bool]
    security_illegal: Callable[..., Any]
    enabled: Callable[[], bool]
    can_access_minigame: Callable[..., bool]
    admin_event: Callable[..., Any]
    lock: Callable[[], ContextManager[Any]]
    players: Callable[[], dict[str, dict[str, Any]]]
    now: Callable[[], float]
    is_free_entry_now: Callable[[], bool]
    resume_play_session: Callable[..., Any]
    get_db_connection: Callable[[], ContextManager[Any]]
    session_remaining_seconds: Callable[..., Any]
    lobby_chat_history: Callable[[bool], Any]
    broadcast_lobby: Callable[[], Any]
    pause_play_session: Callable[..., Any]
    emit: Callable[..., Any]


def install_minigame_presence_socket(
    socketio: SocketIO, *, ports: MinigamePresenceSocketPorts,
) -> tuple[Callable[..., None], Callable[..., None]]:
    @socketio.on('minigame_presence')
    def on_minigame_presence(data=None):
        """Track a registered minigame without taking over an active game session."""
        sid = ports.sid()
        payload = data if isinstance(data, dict) else {}
        game_key = str(payload.get('game') or '').strip()[:32]
        if not ports.is_minigame(game_key):
            ports.security_illegal(sid, 'minigame_presence', '未知小游戏', emit_error=False, severity='low')
            return
        user_id = ports.session_get('user_id')
        username = str(ports.session_get('username') or '')
        if not user_id:
            ports.emit('server_error', {'message': '请先登录', 'reason': 'minigame_login_required'})
            return
        if not ports.enabled():
            ports.emit('server_error', {'message': '小游戏暂不可用', 'reason': 'minigame_disabled'})
            return
        try:
            allowed = ports.can_access_minigame(user_id, username)
        except Exception as exc:
            ports.admin_event('error', f'2048 presence permission check failed: {exc}')
            allowed = False
        if not allowed:
            ports.emit('server_error', {'message': '小游戏暂时不可用，请稍后再试',
                                        'reason': 'minigame_denied'})
            return
        changed = False
        blocked_reason = ''
        with ports.lock():
            player = ports.players().get(sid)
            if player is None:
                return
            status = player.get('status')
            if status == 'lobby':
                player['status'] = 'minigame'
                player['minigame'] = game_key
                player['minigame_since'] = ports.now()
                changed = True
            elif status == 'minigame':
                player['minigame'] = game_key
                player['minigame_since'] = ports.now()
            else:
                blocked_reason = 'minigame_lower_priority'
        if blocked_reason:
            ports.emit('server_error', {
                'message': '当前状态优先于小游戏（对局 / 观战 / 重连中），小游戏状态未生效',
                'reason': blocked_reason,
            })
            return
        # Only a live ticket session allows paid entry. Presence already reflects the tab.
        if user_id and not ports.is_free_entry_now():
            try:
                ports.resume_play_session(user_id)
                with ports.get_db_connection() as conn:
                    remaining = ports.session_remaining_seconds(conn, user_id)
            except Exception as exc:
                ports.admin_event('error', f'leisure session check failed: {exc}')
                remaining = None
            if remaining is None or remaining <= 0:
                ports.emit('server_error', {
                    'message': '休闲花园需要门票：请先使用门票进入',
                    'reason': 'leisure_ticket_required',
                })
                return
        ports.emit('minigame_status', {'ok': True, 'game': game_key, 'status': 'minigame'})
        # Minigame players are absent from lobby_update and get their scoped history directly.
        with ports.lock():
            player = ports.players().get(sid)
            chat_scope_beta = bool((player or {}).get('beta_mode', False))
            chat_history_payload = ports.lobby_chat_history(chat_scope_beta)
        ports.emit('lobby_chat_history', chat_history_payload)
        if changed:
            ports.broadcast_lobby()

    @socketio.on('minigame_leave')
    def on_minigame_leave(data=None):
        sid = ports.sid()
        user_id = ports.session_get('user_id')
        changed = False
        with ports.lock():
            player = ports.players().get(sid)
            if player and player.get('status') == 'minigame':
                player['status'] = 'lobby'
                player.pop('minigame', None)
                player.pop('minigame_since', None)
                changed = True
        if changed:
            ports.broadcast_lobby()
        if user_id:
            try:
                ports.pause_play_session(user_id)
            except Exception as exc:
                ports.admin_event('error', f'leisure session pause failed: {exc}')

    return on_minigame_presence, on_minigame_leave
