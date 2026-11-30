"""Account social and direct-message routes at their original host slots."""
from __future__ import annotations

from collections.abc import Callable, Mapping, MutableMapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
import sqlite3
from typing import Literal, Protocol, TypedDict

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_UserId = int | None
_Payload = dict[str, object]
_DbResult = tuple[_Payload | None, str | None]
_RequireAccount = Callable[[], tuple[_UserId, str | None, ResponseReturnValue | None]]
_DbBusyResponse = Callable[[sqlite3.OperationalError], ResponseReturnValue]
_DbSlowLog = Callable[[str, float, str], None]


class _DmCacheEntry(TypedDict):
    at: float
    data: _Payload


class _MuteInfo(TypedDict, total=False):
    muted_until: str


class _ChatRisk(TypedDict, total=False):
    risk_level: int
    risk_action: str
    normalized_message: str


class _SentMessage(TypedDict, total=False):
    recipient_user_id: int


class _SendDmResult(TypedDict, total=False):
    sent_message: _SentMessage
    thread: _Payload
    messages: list[_Payload]
    unread_count: int


class _ListDmThreads(Protocol):
    def __call__(self, user_id: _UserId, /, *, limit: int) -> _DbResult: ...


class _GetDmMessages(Protocol):
    def __call__(self, user_id: _UserId, thread_id: object, /, *, mark_read: bool, limit: int) -> _DbResult: ...


class _SendDmMessage(Protocol):
    def __call__(
        self, user_id: _UserId, /, *, target_identifier: object, target_user_id: object,
        message: str, normalized_message: str, risk_level: int, hidden: bool,
    ) -> tuple[_SendDmResult | None, str | None]: ...


class _MuteErrorPayload(Protocol):
    def __call__(self, remaining_seconds: int, /, *, message: str = ...) -> _Payload: ...


class _RateLimiter(Protocol):
    def __call__(self, key: str, /, *, limit: int, window: int) -> bool: ...


class _ChatValidator(Protocol):
    def __call__(self, raw_text: object, /, *, exempt: bool) -> tuple[str, _ChatRisk] | tuple[None, None]: ...


class _ChatViolationRecorder(Protocol):
    def __call__(
        self, actor_key: str, risk_level: int, /, *, user_id: _UserId, username: str | None, source: str,
    ) -> Literal['warn', 'mute'] | None: ...


@dataclass(frozen=True)
class SocialPorts:
    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    require_account_json: _RequireAccount
    db_busy_response: _DbBusyResponse
    db_slow_log: _DbSlowLog
    perf_counter: Callable[[], float]
    list_friends_off_loop: Callable[[_UserId, bool], _DbResult]
    mark_friend_notifications_read_for_user: Callable[[_UserId], tuple[bool, str | None]]
    social_unread_counts_cached: Callable[[_UserId], _DbResult]
    add_friend_request: Callable[[_UserId, object], _DbResult]
    respond_friend_request: Callable[[_UserId, object, object], _DbResult]
    remove_friend: Callable[[_UserId, object], _DbResult]
    pop_social_notify_user_ids: Callable[[_Payload | None], list[int]]
    emit_dm_update_for_user: Callable[[_UserId], None]
    update_user_social_settings: Callable[[_UserId, object], _DbResult]
    state_lock: Callable[[], AbstractContextManager[object]]
    players: Callable[[], Mapping[str, MutableMapping[str, object]]]
    get_user_by_id: Callable[[_UserId], _Payload | None]
    auth_user_payload: Callable[[_Payload | None], _Payload | None]


@dataclass(frozen=True)
class SocialDmPorts:
    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    require_account_json: _RequireAccount
    db_busy_response: _DbBusyResponse
    db_slow_log: _DbSlowLog
    perf_counter: Callable[[], float]
    monotonic: Callable[[], float]
    dm_threads_cache: Callable[[], MutableMapping[tuple[int, int], _DmCacheEntry]]
    list_dm_threads: _ListDmThreads
    get_dm_messages: _GetDmMessages
    send_dm_message: _SendDmMessage
    emit_dm_update_for_user: Callable[[_UserId], None]
    is_user_muted_db: Callable[[_UserId], tuple[Literal[True], _MuteInfo] | tuple[Literal[False], None]]
    parse_mute_until: Callable[[str], datetime]
    utc_now: Callable[[], datetime]
    muted_error_payload: _MuteErrorPayload
    chat_exempt_from_user_id: Callable[[_UserId], bool]
    rate_limiter: _RateLimiter
    chat_rate_limit: Callable[[], int]
    chat_rate_window_seconds: Callable[[], int]
    validate_chat_text_for_sender: _ChatValidator
    normalize_message: Callable[[str], str]
    record_chat_violation: _ChatViolationRecorder
    chat_violation_mute_seconds: Callable[[], int]
    set_user_mute: Callable[[_UserId, str, int, str, str], object]
    admin_event: Callable[[str, str], None]


def install_social_api(app: Flask, *, ports: SocialPorts) -> None:
    """Register the six account social routes before keybindings."""

    @app.route('/api/social/friends')
    def api_social_friends():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        mark_read = str(request.args.get('mark_read') or '').lower() in ('1', 'true', 'yes')
        try:
            started = ports.perf_counter()
            # 好友列表要按好友逐条拼最近对局（JSON 解析），实测 300-850ms。放进线程池，
            # 避免 SQLite/序列化把单进程事件循环按住（历史上好友列表 2.8s 卡全服）。
            data, error = ports.list_friends_off_loop(user_id, False)
            ports.db_slow_log('/api/social/friends', (ports.perf_counter() - started) * 1000, 'friend_list')
            if error:
                return jsonify({'success': False, 'error': error}), 400
            if mark_read:
                _, mark_error = ports.mark_friend_notifications_read_for_user(user_id)
                if mark_error:
                    return jsonify({'success': False, 'error': mark_error}), 400
                data['unread_count'] = 0
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if mark_read:
            ports.emit_dm_update_for_user(user_id)
        return jsonify({'success': True, **(data or {})})


    @app.route('/api/social/unread')
    def api_social_unread():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            started = ports.perf_counter()
            data, error = ports.social_unread_counts_cached(user_id)
            ports.db_slow_log('/api/social/unread', (ports.perf_counter() - started) * 1000, 'social_unread')
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, **(data or {})})


    @app.route('/api/social/friends/add', methods=['POST'])
    def api_social_friend_add():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            started = ports.perf_counter()
            result, error = ports.add_friend_request(user_id, data.get('identifier', ''))
            ports.db_slow_log('/api/social/friends/add', (ports.perf_counter() - started) * 1000, 'friend_add')
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        notify_user_ids = ports.pop_social_notify_user_ids(result)
        for notify_user_id in notify_user_ids:
            ports.emit_dm_update_for_user(notify_user_id)
        return jsonify({'success': True, **(result or {})})


    @app.route('/api/social/friends/respond', methods=['POST'])
    def api_social_friend_respond():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            result, error = ports.respond_friend_request(user_id, data.get('request_id'), data.get('action'))
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        notify_user_ids = ports.pop_social_notify_user_ids(result)
        for notify_user_id in notify_user_ids:
            ports.emit_dm_update_for_user(notify_user_id)
        return jsonify({'success': True, **(result or {})})


    @app.route('/api/social/friends/remove', methods=['POST'])
    def api_social_friend_remove():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            result, error = ports.remove_friend(user_id, data.get('user_id'))
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        notify_user_ids = ports.pop_social_notify_user_ids(result)
        for notify_user_id in notify_user_ids:
            ports.emit_dm_update_for_user(notify_user_id)
        return jsonify({'success': True, **(result or {})})


    @app.route('/api/social/settings', methods=['POST'])
    def api_social_settings_update():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        settings, error = ports.update_user_social_settings(user_id, data)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        with ports.state_lock():
            for player in ports.players().values():
                if player.get('user_id') != user_id:
                    continue
                player['accept_game_invites'] = bool(settings.get('accept_game_invites', True))
                player['allow_guest_spectators'] = bool(settings.get('allow_guest_spectators', False))
        user = ports.get_user_by_id(user_id)
        return jsonify({'success': True, 'settings': settings, 'user': ports.auth_user_payload(user)})


def install_social_dm_api(app: Flask, *, ports: SocialDmPorts) -> None:
    """Register the four direct-message routes after public feedback."""

    @app.route('/api/social/dm/threads')
    def api_social_dm_threads():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            limit = max(1, min(int(request.args.get('limit', 50) or 50), 50))
        except Exception:
            limit = 50
        cache_key = (int(user_id), limit)
        now_mono = ports.monotonic()
        cached = ports.dm_threads_cache().get(cache_key)
        if cached and now_mono - cached.get('at', 0) < 3:
            return jsonify({'success': True, **(cached.get('data') or {})})
        try:
            started = ports.perf_counter()
            data, error = ports.list_dm_threads(user_id, limit=limit)
            ports.db_slow_log('/api/social/dm/threads', (ports.perf_counter() - started) * 1000, 'dm_threads')
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        ports.dm_threads_cache()[cache_key] = {'at': now_mono, 'data': data or {}}
        return jsonify({'success': True, **(data or {})})


    @app.route('/api/social/dm/messages')
    def api_social_dm_messages():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            limit = max(1, min(int(request.args.get('limit', 50) or 50), 50))
        except Exception:
            limit = 50
        try:
            data, error = ports.get_dm_messages(
                user_id,
                request.args.get('thread_id'),
                mark_read=False,
                limit=limit,
            )
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, **(data or {})})


    @app.route('/api/social/dm/messages/read', methods=['POST'])
    def api_social_dm_messages_read():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            limit = max(1, min(int(data.get('limit', 50) or 50), 50))
            result, error = ports.get_dm_messages(
                user_id,
                data.get('thread_id'),
                mark_read=True,
                limit=limit,
            )
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        for key in list(ports.dm_threads_cache().keys()):
            try:
                if int(key[0]) == int(user_id):
                    ports.dm_threads_cache().pop(key, None)
            except Exception:
                continue
        ports.emit_dm_update_for_user(user_id)
        return jsonify({'success': True, **(result or {})})


    @app.route('/api/social/dm/send', methods=['POST'])
    def api_social_dm_send():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, user, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        muted, mute_info = ports.is_user_muted_db(user_id)
        if muted:
            remaining = 0
            try:
                until_dt = ports.parse_mute_until(str(mute_info.get('muted_until') or '').replace('Z', '+00:00'))
                remaining = max(0, int((until_dt - ports.utc_now()).total_seconds()))
            except Exception:
                remaining = 0
            return jsonify({'success': False, **ports.muted_error_payload(remaining)}), 403
        data = request.get_json(silent=True) or {}
        exempt = ports.chat_exempt_from_user_id(user_id)
        rate_key = f'dm:{user_id}'
        if not exempt:
            if not ports.rate_limiter(f'{rate_key}:fast', limit=1, window=2):
                return jsonify({'success': False, 'error': '聊天发送过快'}), 429
            if not ports.rate_limiter(f'{rate_key}:burst', limit=5, window=10):
                return jsonify({'success': False, 'error': '聊天发送过快'}), 429
            if not ports.rate_limiter(f'{rate_key}:minute', limit=ports.chat_rate_limit(), window=ports.chat_rate_window_seconds()):
                return jsonify({'success': False, 'error': '聊天发送过快'}), 429
        try:
            text, chat_risk = ports.validate_chat_text_for_sender(data.get('text', ''), exempt=exempt)
        except ValueError as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        if not text:
            return jsonify({'success': False, 'error': '消息不能为空'}), 400
        risk_level = int(chat_risk.get('risk_level') or 0)
        risk_action = str(chat_risk.get('risk_action') or '')
        normalized_message = chat_risk.get('normalized_message') or ports.normalize_message(text)
        escalation = ports.record_chat_violation(
            f'user:{user_id}', risk_level, user_id=user_id, username=user, source='dm',
        )
        if escalation == 'mute':
            return jsonify({
                'success': False,
                **ports.muted_error_payload(ports.chat_violation_mute_seconds(), message='多次发送违禁内容，已被临时禁言'),
            }), 403
        if risk_action == 'reject_mute' or risk_level >= 4:
            try:
                ports.set_user_mute(user_id, user or '', 300, 'severe private message risk', 'system')
            except Exception as exc:
                ports.admin_event('error', f'failed to persist severe dm mute: {exc}')
            return jsonify({'success': False, **ports.muted_error_payload(300, message='消息包含高风险内容，已被拦截并临时禁言')}), 403
        try:
            result, error = ports.send_dm_message(
                user_id,
                target_identifier=data.get('identifier'),
                target_user_id=data.get('target_user_id'),
                message=text,
                normalized_message=normalized_message,
                risk_level=risk_level,
                hidden=False,
            )
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        recipient_id = None
        sent = (result or {}).get('sent_message') or {}
        try:
            recipient_id = int(sent.get('recipient_user_id'))
        except Exception:
            recipient_id = None
        for key in list(ports.dm_threads_cache().keys()):
            try:
                if int(key[0]) in (int(user_id), int(recipient_id or -1)):
                    ports.dm_threads_cache().pop(key, None)
            except Exception:
                continue
        ports.emit_dm_update_for_user(user_id)
        ports.emit_dm_update_for_user(recipient_id)
        return jsonify({'success': True, **(result or {})})
