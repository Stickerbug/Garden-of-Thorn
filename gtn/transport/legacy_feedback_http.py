"""Legacy account feedback HTTP routes, installed at their original host slot."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import sqlite3
from typing import Any, Literal, Protocol, TypedDict

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue

from gtn.content.text_moderation import VALID_REPORT_OBJECT_TYPES, report_category_allowed
from gtn.infrastructure.security import validate_str


_UserId = int | None
_Payload = dict[str, object]
_DbResult = tuple[_Payload | None, str | None]


class _MuteInfo(TypedDict, total=False):
    muted_until: str


class _ChatRisk(TypedDict, total=False):
    risk_level: int
    risk_action: str
    normalized_message: str


class _FeedbackThread(TypedDict, total=False):
    id: int


class _SentFeedback(TypedDict, total=False):
    thread: _FeedbackThread | None
    messages: list[_Payload]
    is_staff: bool
    unread_count: int


class _ListThreads(Protocol):
    def __call__(self, user_id: _UserId, /, *, staff_view: bool, status: str, limit: int) -> _DbResult: ...


class _GetMessages(Protocol):
    def __call__(self, user_id: _UserId, thread_id: object, /, *, mark_read: bool, limit: int) -> _DbResult: ...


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


class _AdminEvent(Protocol):
    def __call__(self, kind: str, message: str, /, *, user_id: _UserId = ...) -> None: ...


class _SendFeedback(Protocol):
    def __call__(
        self, user_id: _UserId, text: str, /, *, thread_id: object, category: str, title: object,
        normalized_message: str, risk_level: int, replay_id: int | None,
    ) -> tuple[_SentFeedback | None, str | None]: ...


class _HoldReplay(Protocol):
    def __call__(self, replay_id: int, /, *, days: int, reason: str, created_by: str) -> object: ...


@dataclass(frozen=True)
class LegacyFeedbackPorts:
    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    require_account_json: Callable[[], tuple[_UserId, str | None, ResponseReturnValue | None]]
    db_busy_response: Callable[[sqlite3.OperationalError], ResponseReturnValue]
    feedback_is_staff: Callable[[_UserId], bool]
    feedback_unread_count: Callable[[_UserId], int]
    list_feedback_threads: _ListThreads
    get_feedback_messages: _GetMessages
    is_user_muted_db: Callable[[_UserId], tuple[Literal[True], _MuteInfo] | tuple[Literal[False], None]]
    parse_mute_until: Callable[[str], datetime]
    utc_now: Callable[[], datetime]
    muted_error_payload: _MuteErrorPayload
    chat_exempt_from_user_id: Callable[[_UserId], bool]
    rate_limiter: _RateLimiter
    normalize_replay_id: Callable[[object], int]
    replay_visible_to_user: Callable[[int, _UserId, str | None], bool]
    validate_chat_text_for_sender: _ChatValidator
    record_chat_violation: _ChatViolationRecorder
    chat_violation_mute_seconds: Callable[[], int]
    set_user_mute: Callable[[_UserId, str, int, str, str], object]
    admin_event: _AdminEvent
    send_feedback_message: _SendFeedback
    format_replay_id: Callable[[int], str]
    normalize_message: Callable[[str], str]
    hold_replay: _HoldReplay
    update_feedback_status: Callable[[_UserId, object, object], _DbResult]


def install_report_submit_api(
    app: Flask,
    *,
    db_available: Callable[[], bool],
    db_unavailable_response: Callable[[], ResponseReturnValue],
    require_account_json: Callable[[], tuple[_UserId, str | None, ResponseReturnValue | None]],
    json_error: Callable[[str, int], ResponseReturnValue],
    target_user: Callable[[object, object], tuple[_UserId, str | None]],
    collect_evidence: Callable[..., list[dict[str, Any]]],
    create_report_entry: Callable[..., _DbResult],
    record_suspicious_event: Callable[..., object],
    client_ip: Callable[[], str],
    admin_event: _AdminEvent,
) -> Callable[[], ResponseReturnValue]:
    """Register account report submission at its legacy host slot."""

    @app.route('/api/report', methods=['POST'])
    def api_report():
        if not db_available():
            return db_unavailable_response()
        user_id, username, error_response = require_account_json()
        if error_response:
            return error_response
        data = request.get_json(silent=True) or {}
        try:
            object_type = validate_str(data.get('object_type', ''), min_len=1, max_len=40, pattern=r'[A-Za-z0-9_.:\-]+', name='object_type')
            object_id = validate_str(data.get('object_id', ''), min_len=1, max_len=120, name='object_id')
            category = validate_str(data.get('category', ''), min_len=1, max_len=60, pattern=r'[A-Za-z0-9_.:\-]+', name='category')
            reason_text = validate_str(data.get('reason_text', ''), max_len=300, name='reason_text', truncate=True)
        except ValueError as exc:
            return json_error(str(exc), 400)
        if object_type not in VALID_REPORT_OBJECT_TYPES:
            return json_error('举报对象类型无效', 400)
        if not report_category_allowed(object_type, category):
            return json_error('举报分类无效', 400)
        target_user_id, target_username = target_user(data.get('target_user_id'), data.get('target_username', ''))
        risk_level = 0
        evidence = collect_evidence(object_type, object_id, reporter_user_id=user_id)
        for item in evidence:
            if item.get('evidence_type') != 'chat_context':
                continue
            message = (item.get('data') or {}).get('message') or {}
            risk_level = max(risk_level, int(message.get('risk_level') or 0))
            if not target_user_id and message.get('sender_user_id'):
                target_user_id = message.get('sender_user_id')
            if not target_username and message.get('sender_name'):
                target_username = message.get('sender_name')
        report, error = create_report_entry(
            user_id,
            object_type,
            object_id,
            category,
            reason_text=reason_text,
            target_user_id=target_user_id,
            target_username=target_username,
            risk_level=risk_level,
            evidence=evidence,
        )
        if error:
            record_suspicious_event('report_rejected', error, user_id=user_id, ip=client_ip(), severity='low', extra={
                'object_type': object_type,
                'object_id': object_id,
                'category': category,
            })
            return json_error(error, 429 if '频繁' in error or '上限' in error or '重复' in error else 400)
        admin_event('report', f"{username} reported {object_type}:{object_id} category={category}", user_id=user_id)
        return jsonify({'success': True, 'report': report})

    return api_report


def install_legacy_feedback_api(app: Flask, *, ports: LegacyFeedbackPorts) -> None:
    """Register the six legacy routes in order, with live host dependencies."""

    @app.route('/api/feedback/summary')
    def api_feedback_summary():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            return jsonify({
                'success': True,
                'is_staff': bool(ports.feedback_is_staff(user_id)),
                'unread_count': int(ports.feedback_unread_count(user_id) or 0),
            })
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/feedback/threads')
    def api_feedback_threads():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        staff_view = str(request.args.get('staff') or '').lower() in ('1', 'true', 'yes')
        try:
            limit = max(1, min(int(request.args.get('limit', 50) or 50), 100))
        except Exception:
            limit = 50
        try:
            data, error = ports.list_feedback_threads(
                user_id,
                staff_view=staff_view,
                status=request.args.get('status', ''),
                limit=limit,
            )
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, **(data or {})})


    @app.route('/api/feedback/messages')
    def api_feedback_messages():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            limit = max(1, min(int(request.args.get('limit', 100) or 100), 200))
        except Exception:
            limit = 100
        try:
            data, error = ports.get_feedback_messages(user_id, request.args.get('thread_id'), mark_read=False, limit=limit)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, **(data or {})})


    @app.route('/api/feedback/messages/read', methods=['POST'])
    def api_feedback_messages_read():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            limit = max(1, min(int(data.get('limit', 100) or 100), 200))
            result, error = ports.get_feedback_messages(
                user_id,
                data.get('thread_id'),
                mark_read=True,
                limit=limit,
            )
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, **(result or {})})


    @app.route('/api/feedback/send', methods=['POST'])
    def api_feedback_send():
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
        exempt = ports.chat_exempt_from_user_id(user_id)
        if not exempt:
            if not ports.rate_limiter(f'feedback:{user_id}:fast', limit=1, window=2):
                return jsonify({'success': False, 'error': '发送过快'}), 429
            if not ports.rate_limiter(f'feedback:{user_id}:minute', limit=8, window=60):
                return jsonify({'success': False, 'error': '发送过快'}), 429
        data = request.get_json(silent=True) or {}
        thread_id = data.get('thread_id')
        category = str(data.get('category', 'other') or 'other').strip().lower()
        replay_id = None
        if thread_id in (None, ''):
            raw_replay_id = data.get('replay_id')
            if category == 'appeal' and raw_replay_id in (None, ''):
                return jsonify({'success': False, 'error': '对局申诉需要填写回放 ID'}), 400
            if raw_replay_id not in (None, ''):
                try:
                    replay_id = ports.normalize_replay_id(raw_replay_id)
                except ValueError as exc:
                    return jsonify({'success': False, 'error': str(exc)}), 400
                if not ports.feedback_is_staff(user_id) and not ports.replay_visible_to_user(replay_id, user_id, user):
                    return jsonify({'success': False, 'error': '回放不存在，或你不是该局参与者'}), 403
        try:
            text, chat_risk = ports.validate_chat_text_for_sender(data.get('text', ''), exempt=exempt)
        except ValueError as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        if not text:
            return jsonify({'success': False, 'error': '消息不能为空'}), 400
        risk_level = int(chat_risk.get('risk_level') or 0)
        escalation = ports.record_chat_violation(
            f'user:{user_id}', risk_level, user_id=user_id, username=user, source='feedback_message',
        )
        if escalation == 'mute':
            return jsonify({
                'success': False,
                **ports.muted_error_payload(ports.chat_violation_mute_seconds(), message='多次发送违禁内容，已被临时禁言'),
            }), 403
        if str(chat_risk.get('risk_action') or '') == 'reject_mute' or risk_level >= 4:
            try:
                ports.set_user_mute(user_id, user or '', 300, 'severe feedback risk', 'system')
            except Exception as exc:
                ports.admin_event('error', f'failed to persist severe feedback mute: {exc}')
            return jsonify({'success': False, **ports.muted_error_payload(300, message='消息包含高风险内容，已被拦截并临时禁言')}), 403
        try:
            result, error = ports.send_feedback_message(
                user_id,
                text,
                thread_id=thread_id,
                category=category,
                title=data.get('title', '') or (f'对局申诉 {ports.format_replay_id(replay_id)}' if replay_id else ''),
                normalized_message=chat_risk.get('normalized_message') or ports.normalize_message(text),
                risk_level=risk_level,
                replay_id=replay_id,
            )
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        if replay_id:
            try:
                thread = (result or {}).get('thread') or {}
                ports.hold_replay(
                    replay_id,
                    days=180,
                    reason=f'feedback:{thread.get("id") or "appeal"}',
                    created_by=f'user:{user_id}',
                )
            except Exception as exc:
                ports.admin_event('error', f'failed to hold appealed replay {replay_id}: {exc}', user_id=user_id)
        return jsonify({'success': True, **(result or {})})


    @app.route('/api/feedback/status', methods=['POST'])
    def api_feedback_status():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            result, error = ports.update_feedback_status(user_id, data.get('thread_id'), data.get('status'))
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, **(result or {})})
