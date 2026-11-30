"""批34 抽取：聊天 Socket 事件处理器。

处理器只依赖 ChatSocketPorts 显式端口；宿主 app.py 以惰性 lambda 注入，
因此测试仍可 patch app 模块全局。本模块只 import 标准库，绝不 import app。
"""

from __future__ import annotations

import copy
import json
import re
import secrets
import time
from datetime import datetime, timezone

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class ChatSocketPorts:
    """宿主能力端口：字段均为惰性 lambda，测试可继续 patch 宿主全局。"""

    chat_idle_separator_seconds: Callable[[], Any]
    chat_recall_max_ids: Callable[[], Any]
    chat_replay_ref_recheck_max: Callable[[], Any]
    chat_violation_mute_seconds: Callable[[], Any]
    db_available: Callable[[], Any]
    lobby_chat_visible_limit: Callable[[], Any]
    mention_rate_limit: Callable[[], Any]
    coop_demo_lock: Callable[[], Any]
    chat_recall_actor: Callable[..., Any]
    chat_role_for_account: Callable[..., Any]
    coop_chat_history_payload: Callable[..., Any]
    coop_chat_room_entry: Callable[..., Any]
    coop_chat_room_key: Callable[..., Any]
    current_account_user: Callable[..., Any]
    extract_lobby_mentions: Callable[..., Any]
    lobby_chat_history_payload_locked: Callable[..., Any]
    lobby_chat_scope_key: Callable[..., Any]
    lobby_chat_time_label: Callable[..., Any]
    lock: Callable[[], Any]
    mark_story_afk_activity: Callable[..., Any]
    security_illegal: Callable[..., Any]
    security_record: Callable[..., Any]
    story_chat_sender_profile: Callable[..., Any]
    story_lobby_chat_room: Callable[..., Any]
    validate_chat_text_for_sender: Callable[..., Any]
    admin_event: Callable[..., Any]
    append_admin_game_chat_locked: Callable[..., Any]
    append_lobby_chat_locked: Callable[..., Any]
    append_room_chat_locked: Callable[..., Any]
    attach_chat_replay_refs: Callable[..., Any]
    chat_mute_key: Callable[..., Any]
    chat_rate_key: Callable[..., Any]
    check_chat_rate_locked: Callable[..., Any]
    emit: Callable[..., Any]
    emit_lobby_chat_history_payloads: Callable[..., Any]
    is_beta_instance: Callable[..., Any]
    is_chat_limit_exempt: Callable[..., Any]
    is_muted: Callable[..., Any]
    is_user_muted_db: Callable[..., Any]
    join_room: Callable[..., Any]
    leave_room: Callable[..., Any]
    lobby_chat_history_payloads_locked: Callable[..., Any]
    lobby_chat_would_fold_locked: Callable[..., Any]
    measure_socket_action: Callable[..., Any]
    mute_remaining_seconds: Callable[..., Any]
    mute_user: Callable[..., Any]
    muted_error_payload: Callable[..., Any]
    normalize_message: Callable[..., Any]
    players: Callable[[], Any]
    rate_limiter: Callable[..., Any]
    recall_chat_messages_for_actor: Callable[..., Any]
    record_chat_message: Callable[..., Any]
    record_chat_violation: Callable[..., Any]
    refresh_chat_special_fields: Callable[..., Any]
    request: Callable[[], Any]
    room_player_nickname: Callable[..., Any]
    rooms: Callable[[], Any]
    set_user_mute: Callable[..., Any]
    socket_guard: Callable[..., Any]
    socketio: Callable[[], Any]
    special_public_fields: Callable[..., Any]
    update_lobby_chat_message_id_locked: Callable[..., Any]
    update_room_chat_message_id_locked: Callable[..., Any]
    validate_chat_replay_refs: Callable[..., Any]
    validate_int: Callable[..., Any]


_PORTS: ChatSocketPorts | None = None


__all__ = [
    "ChatSocketPorts",
    "install_chat_socket",
    "on_admin_chat_recall",
    "on_chat",
    "on_chat_check_replay_refs",
    "on_coop_chat_join",
    "on_coop_chat_send",
    "on_story_chat_join",
    "on_story_chat_send",
]


def on_story_chat_join(data=None):
    sid = _PORTS.request().sid
    if data is not None and not isinstance(data, dict):
        _PORTS.emit('server_error', {'message': '聊天连接参数无效'})
        return
    if not _PORTS.rate_limiter(f'story-chat-join:{sid}', limit=12, window=60):
        _PORTS.emit('server_error', {'message': '操作过于频繁，请稍后重试'})
        return
    user = _PORTS.current_account_user()
    if not user:
        _PORTS.emit('story_chat_auth_required', {'message': '请先登录账号'})
        return
    client_id = str((data or {}).get('client_id') or '').strip()
    if client_id and not re.fullmatch(r'[A-Za-z0-9._:-]{8,96}', client_id):
        _PORTS.emit('server_error', {'message': '故事模式页面标识无效'})
        return
    beta_mode = bool(_PORTS.is_beta_instance())
    _PORTS.join_room(_PORTS.story_lobby_chat_room(beta_mode))
    with _PORTS.lock():
        payload = _PORTS.lobby_chat_history_payload_locked(_PORTS.lobby_chat_visible_limit(), beta_mode)
    _PORTS.emit('lobby_chat_history', payload)
    _PORTS.emit('story_chat_ready', {'success': True})


def on_chat_check_replay_refs(data=None):
    """客户端批量复检对局编号（未来编号在对局生成后升级为可点 chip）。"""
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard('chat_check_replay_refs', data, require_player=False, allow_empty=True)
    if data is None:
        return
    if not _PORTS.rate_limiter(f'chat-refs:{sid}', limit=30, window=10):
        return
    raw_refs = data.get('refs') if isinstance(data, dict) else None
    if not isinstance(raw_refs, list):
        return
    refs = [str(item) for item in raw_refs[:_PORTS.chat_replay_ref_recheck_max()]]
    validity = _PORTS.validate_chat_replay_refs(refs)
    if validity:
        _PORTS.emit('chat_check_replay_refs_result', {'refs': validity})


def on_coop_chat_join(data=None):
    """合作爬塔队伍聊天：进入房间（仅同队成员收到）。

    channel='team'（默认）进队伍频道（无房间时回退公共）；channel='global'
    切到公共故事聊天。切换时会离开另一频道，避免同时收到两边的消息。"""
    if not _PORTS.rate_limiter(f'coop-chat-join:{_PORTS.request().sid}', limit=10, window=10):
        return
    user = _PORTS.current_account_user()
    if not user:
        _PORTS.emit('server_error', {'message': '请先登录账号'})
        return
    channel = str((data or {}).get('channel') or 'team').strip().lower()
    beta_mode = bool(_PORTS.is_beta_instance())
    code, room = _PORTS.coop_chat_room_entry(user)
    if room is None or channel == 'global':
        # 全局频道（或没有联机房间时回退）：离开队伍频道，进公共聊天。
        if code:
            _PORTS.leave_room(_PORTS.coop_chat_room_key(code))
        _PORTS.join_room(_PORTS.story_lobby_chat_room(beta_mode))
        with _PORTS.lock():
            payload = _PORTS.lobby_chat_history_payload_locked(_PORTS.lobby_chat_visible_limit(), beta_mode)
        _PORTS.emit('lobby_chat_history', payload)
        _PORTS.emit('story_chat_ready', {'success': True})
        return
    _PORTS.leave_room(_PORTS.story_lobby_chat_room(beta_mode))
    _PORTS.join_room(_PORTS.coop_chat_room_key(code))
    _PORTS.emit('lobby_chat_history', _PORTS.coop_chat_history_payload(room))
    _PORTS.emit('story_chat_ready', {'success': True, 'team_chat': True})


def on_coop_chat_send(data=None):
    """合作爬塔队伍聊天：与故事聊天同一套审核管线（禁言/限速/违禁/升级），
    但只广播给同队成员；消息保留在房间内存（对局存续期可见）。"""
    sid = _PORTS.request().sid
    if not isinstance(data, dict):
        _PORTS.emit('server_error', {'message': '聊天内容无效'})
        return
    user = _PORTS.current_account_user()
    if not user:
        _PORTS.emit('server_error', {'message': '请先登录账号'})
        return
    code, room = _PORTS.coop_chat_room_entry(user)
    if room is None:
        _PORTS.emit('server_error', {'message': '没有进行中的联机对局'})
        return
    profile = _PORTS.story_chat_sender_profile(user)
    user_id = profile.get('user_id')
    nickname = profile.get('nickname', '?')
    mute_key = _PORTS.chat_mute_key(sid, profile)
    if _PORTS.is_muted(mute_key):
        _PORTS.emit('server_error', _PORTS.muted_error_payload(_PORTS.mute_remaining_seconds(mute_key)))
        return
    if _PORTS.db_available() and user_id:
        try:
            muted, mute_info = _PORTS.is_user_muted_db(user_id)
        except Exception:
            muted, mute_info = False, {}
        if muted:
            remaining = 0
            try:
                until_dt = datetime.fromisoformat(str(mute_info.get('muted_until') or '').replace('Z', '+00:00'))
                remaining = max(0, int((until_dt - datetime.now(timezone.utc)).total_seconds()))
            except Exception:
                remaining = 0
            _PORTS.emit('server_error', _PORTS.muted_error_payload(remaining))
            return
    exempt = _PORTS.is_chat_limit_exempt(profile)
    if not exempt:
        if not _PORTS.rate_limiter(f'chat-fast:{mute_key}', limit=1, window=2):
            _PORTS.emit('server_error', {'message': '聊天发送过快'})
            return
        if not _PORTS.rate_limiter(f'chat-burst:{mute_key}', limit=5, window=10):
            _PORTS.emit('server_error', {'message': '聊天发送过快'})
            return
    try:
        text, chat_risk = _PORTS.validate_chat_text_for_sender(data.get('text', ''), exempt=exempt)
    except ValueError as exc:
        _PORTS.emit('server_error', {'message': str(exc)})
        return
    if not text:
        return
    risk = chat_risk.get('risk') or {}
    risk_level = int(chat_risk.get('risk_level') or 0)
    if risk_level >= 4:
        _PORTS.emit('server_error', _PORTS.muted_error_payload(
            _PORTS.chat_violation_mute_seconds(), message='消息包含高风险内容，已被拦截并临时禁言',
        ))
        return
    escalation = _PORTS.record_chat_violation(
        f'user:{user_id}' if user_id else f'sid:{sid}',
        risk_level,
        user_id=user_id,
        username=nickname,
        source='coop_chat',
    )
    if escalation == 'mute':
        _PORTS.emit('server_error', _PORTS.muted_error_payload(
            _PORTS.chat_violation_mute_seconds(), message='多次发送违禁内容，已被临时禁言',
        ))
        return
    if escalation == 'warn':
        _PORTS.emit('server_broadcast', {'message': '你短时间内多次发送违禁内容，已被记录'})
    chat_data = {
        'nickname': nickname,
        'text': text,
        'is_spectator': False,
        'risk_level': risk_level,
        'risk_action': str(chat_risk.get('risk_action') or ''),
        'user_id': user_id,
        'chat_origin': 'coop_team',
        'time': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
    }
    chat_data.update(_PORTS.special_public_fields(profile))
    chat_data['sender_role'] = _PORTS.chat_role_for_account(profile.get('user_id'), profile)
    message_id = secrets.token_hex(8)
    chat_data['message_id'] = message_id
    # 与 append_lobby_chat_locked 相同的规范化：前端 appendStoryChatEntry 只渲染
    # type=='chat' 的条目（缺 type 的消息会被静默丢弃），时间分隔条/去重字段同款。
    now = time.time()
    chat_data['type'] = 'chat'
    chat_data['ts'] = now
    chat_data['repeat_count'] = 1
    with _PORTS.coop_demo_lock():
        buffer = room.setdefault('chat', [])
        room['chat_seq'] = int(room.get('chat_seq') or 0) + 1
        chat_data['id'] = room['chat_seq']
        last = buffer[-1] if buffer else None
        last_chat = last if isinstance(last, dict) and last.get('type') == 'chat' else None
        if last_chat is not None and now - float(last_chat.get('ts') or now) >= _PORTS.chat_idle_separator_seconds():
            room['chat_seq'] += 1
            buffer.append({
                'type': 'time',
                'id': room['chat_seq'],
                'time': chat_data['time'],
                'display_time': _PORTS.lobby_chat_time_label(now),
                'ts': now,
            })
        buffer.append(chat_data)
        del buffer[:-50]
    _PORTS.socketio().emit('lobby_chat_history', _PORTS.coop_chat_history_payload(room),
                  room=_PORTS.coop_chat_room_key(code))


def on_story_chat_send(data=None):
    sid = _PORTS.request().sid
    if not isinstance(data, dict):
        _PORTS.emit('server_error', {'message': '聊天内容无效'})
        return
    user = _PORTS.current_account_user()
    if not user:
        _PORTS.emit('story_chat_auth_required', {'message': '请先登录账号'})
        return
    profile = _PORTS.story_chat_sender_profile(user)
    user_id = profile.get('user_id')
    nickname = profile.get('nickname', '?')
    mute_key = _PORTS.chat_mute_key(sid, profile)
    if _PORTS.is_muted(mute_key):
        _PORTS.emit('server_error', _PORTS.muted_error_payload(_PORTS.mute_remaining_seconds(mute_key)))
        return
    if _PORTS.db_available() and user_id:
        try:
            muted, mute_info = _PORTS.is_user_muted_db(user_id)
        except Exception as exc:
            _PORTS.admin_event('error', f'failed to check story chat mute: {exc}')
            muted, mute_info = False, {}
        if muted:
            remaining = 0
            try:
                until_dt = datetime.fromisoformat(str(mute_info.get('muted_until') or '').replace('Z', '+00:00'))
                remaining = max(0, int((until_dt - datetime.now(timezone.utc)).total_seconds()))
            except Exception:
                remaining = 0
            _PORTS.emit('server_error', _PORTS.muted_error_payload(remaining))
            return

    exempt = _PORTS.is_chat_limit_exempt(profile)
    if not exempt:
        if not _PORTS.rate_limiter(f'chat-fast:{mute_key}', limit=1, window=2):
            _PORTS.emit('server_error', {'message': '聊天发送过快'})
            return
        if not _PORTS.rate_limiter(f'chat-burst:{mute_key}', limit=5, window=10):
            _PORTS.emit('server_error', {'message': '聊天发送过快'})
            return
    try:
        text, chat_risk = _PORTS.validate_chat_text_for_sender(data.get('text', ''), exempt=exempt)
    except ValueError as exc:
        _PORTS.emit('server_error', {'message': str(exc)})
        return
    if not text:
        return

    risk = chat_risk.get('risk') or {}
    risk_level = int(chat_risk.get('risk_level') or 0)
    risk_action = str(chat_risk.get('risk_action') or '')
    matched_rules = list(chat_risk.get('matched_rules') or [])
    normalized_message = chat_risk.get('normalized_message') or _PORTS.normalize_message(text)
    beta_mode = bool(profile.get('beta_mode', False))
    escalation = _PORTS.record_chat_violation(
        f'user:{user_id}' if user_id else f'sid:{sid}',
        risk_level,
        user_id=user_id,
        username=nickname,
        source='story_chat',
    )
    if escalation == 'mute':
        _PORTS.emit('server_error', _PORTS.muted_error_payload(
            _PORTS.chat_violation_mute_seconds(), message='多次发送违禁内容，已被临时禁言',
        ))
        return
    if escalation == 'warn':
        _PORTS.emit('server_broadcast', {'message': '你短时间内多次发送违禁内容，已被记录'})
    chat_data = {
        'nickname': nickname,
        'text': text,
        'is_spectator': False,
        'risk_level': risk_level,
        'risk_action': risk_action,
        'user_id': user_id,
        'chat_origin': 'story',
    }
    if matched_rules:
        chat_data['matched_rules'] = matched_rules[:5]
    chat_data.update(_PORTS.special_public_fields(profile))
    chat_data['sender_role'] = _PORTS.chat_role_for_account(profile.get('user_id'), profile)
    _PORTS.attach_chat_replay_refs(chat_data, text)

    if risk_action == 'reject_mute' or risk_level >= 4:
        if _PORTS.db_available():
            try:
                _PORTS.record_chat_message(
                    f'lobby:{_PORTS.lobby_chat_scope_key(beta_mode)}',
                    'public',
                    user_id,
                    nickname,
                    text,
                    json.dumps(chat_data, ensure_ascii=False, separators=(',', ':')),
                    risk_level,
                    hidden=True,
                )
            except Exception as exc:
                _PORTS.admin_event('error', f'failed to record rejected story chat: {exc}')
        _PORTS.mute_user(mute_key, 300, 'severe chat risk')
        if _PORTS.db_available() and user_id:
            try:
                _PORTS.set_user_mute(user_id, nickname, 300, 'severe chat risk', 'system')
            except Exception as exc:
                _PORTS.admin_event('error', f'failed to persist severe story chat mute: {exc}')
        _PORTS.security_record(
            'chat_rejected',
            'severe story chat risk rejected',
            sid=sid,
            severity='high',
            extra={'rules': matched_rules},
        )
        _PORTS.emit('server_error', _PORTS.muted_error_payload(300, message='消息包含高风险内容，已被拦截并临时禁言'))
        return
    if risk_action == 'mask_flag' or risk_level >= 3:
        text = risk.get('sanitized_text') or text
        chat_data['text'] = text

    error_payload = None
    security_note = None
    lobby_payloads = None
    lobby_local_id = None
    if not _PORTS.lock().acquire(timeout=0.2):
        _PORTS.emit('server_error', {'message': '服务器正在处理上一项操作，请稍后重试'})
        return
    try:
        mentions = _PORTS.extract_lobby_mentions(text, beta_mode=beta_mode)
        if mentions and not exempt:
            mention_key = f'mention:{_PORTS.chat_rate_key(sid, profile)}'
            if not _PORTS.rate_limiter(mention_key, limit=_PORTS.mention_rate_limit(), window=60):
                security_note = 'story lobby mention rate limited'
                error_payload = {'message': '@发送过快'}
        if not error_payload:
            if mentions:
                chat_data['mentions'] = [
                    {
                        'user_id': item.get('user_id'),
                        'nickname': item.get('nickname'),
                        'player_id': item.get('player_id'),
                    }
                    for item in mentions
                ]
                chat_data['mention_user_ids'] = [
                    item.get('user_id') for item in mentions if item.get('user_id')
                ]
                chat_data['mention_names'] = [
                    item.get('nickname') for item in mentions if item.get('nickname')
                ]
            will_fold = _PORTS.lobby_chat_would_fold_locked(chat_data, time.time(), beta_mode=beta_mode)
            if not will_fold and not _PORTS.check_chat_rate_locked(sid, profile, time.time()):
                security_note = 'story lobby chat rate limited'
                error_payload = {'message': '聊天发送过快'}
                _PORTS.mute_user(mute_key, 60, 'chat rate limit')
            else:
                now = time.time()
                lobby_local_id = _PORTS.append_lobby_chat_locked(chat_data, now, beta_mode=beta_mode)
                _PORTS.append_admin_game_chat_locked(chat_data, now, scope='lobby')
                lobby_payloads = _PORTS.lobby_chat_history_payloads_locked(
                    _PORTS.lobby_chat_visible_limit(),
                    beta_mode=beta_mode,
                )
    finally:
        _PORTS.lock().release()

    if security_note:
        _PORTS.security_record('chat_rate', security_note, sid=sid, severity='medium')
    if error_payload:
        _PORTS.emit('server_error', error_payload)
        return

    chat_message_id = None
    if _PORTS.db_available():
        try:
            persisted_payload = copy.deepcopy(chat_data)
            persisted_payload['type'] = 'chat'
            chat_message_id = _PORTS.record_chat_message(
                f'lobby:{_PORTS.lobby_chat_scope_key(beta_mode)}',
                'public',
                user_id,
                nickname,
                text,
                json.dumps(persisted_payload, ensure_ascii=False, separators=(',', ':')),
                risk_level,
                hidden=False,
            )
        except Exception as exc:
            _PORTS.admin_event('error', f'failed to persist story lobby chat: {exc}')
    if chat_message_id:
        chat_data['message_id'] = chat_message_id
        if _PORTS.lock().acquire(timeout=0.2):
            try:
                _PORTS.update_lobby_chat_message_id_locked(beta_mode, lobby_local_id, chat_message_id)
                lobby_payloads = _PORTS.lobby_chat_history_payloads_locked(
                    _PORTS.lobby_chat_visible_limit(),
                    beta_mode=beta_mode,
                )
            finally:
                _PORTS.lock().release()
        else:
            _PORTS.admin_event('warning', 'story chat message id cache update skipped: lock busy')
    _PORTS.emit_lobby_chat_history_payloads(lobby_payloads)
    client_id = str(data.get('client_id') or '').strip()
    if re.fullmatch(r'[A-Za-z0-9._:-]{8,96}', client_id):
        _PORTS.mark_story_afk_activity(user_id, client_id)


def on_admin_chat_recall(data=None):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard('admin_chat_recall', data, require_player=False)
    if data is None:
        return
    actor = _PORTS.chat_recall_actor(sid)
    if not actor:
        _PORTS.emit('server_error', {'message': '没有撤回聊天的权限'})
        return
    raw_ids = data.get('message_ids')
    if raw_ids is None:
        raw_ids = [data.get('message_id')]
    message_ids = []
    for item in list(raw_ids or [])[:_PORTS.chat_recall_max_ids()]:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value not in message_ids:
            message_ids.append(value)
    if not message_ids:
        _PORTS.emit('server_error', {'message': '缺少消息 id'})
        return
    result = _PORTS.recall_chat_messages_for_actor(actor, message_ids)
    _PORTS.emit('admin_chat_recall_result', {
        'success': bool(result['recalled']),
        'recalled': result['recalled'],
        'denied': result['denied'],
    })


def on_chat(data):
    sid = _PORTS.request().sid
    data = _PORTS.socket_guard('chat', data, require_player=True, allow_empty=False)
    if data is None:
        return
    now = time.time()
    if not _PORTS.lock().acquire(timeout=0.2):
        _PORTS.admin_event('warning', 'chat skipped: global lock busy')
        _PORTS.emit('server_error', {'message': '服务器正在处理上一项操作，请稍后重试'})
        return
    try:
        if sid not in _PORTS.players():
            return
        player_snapshot = copy.deepcopy(_PORTS.players()[sid])
    finally:
        _PORTS.lock().release()

    mute_key = _PORTS.chat_mute_key(sid, player_snapshot)
    if _PORTS.is_muted(mute_key):
        _PORTS.emit('server_error', _PORTS.muted_error_payload(_PORTS.mute_remaining_seconds(mute_key)))
        _PORTS.security_record('chat_muted_attempt', 'muted player tried to chat', sid=sid, severity='low')
        return
    if _PORTS.db_available() and player_snapshot.get('user_id'):
        try:
            muted, mute_info = _PORTS.is_user_muted_db(player_snapshot.get('user_id'))
        except Exception as exc:
            _PORTS.admin_event('error', f'failed to check chat mute: {exc}')
            muted, mute_info = False, {}
        if muted:
            remaining = 0
            try:
                until_dt = datetime.fromisoformat(str(mute_info.get('muted_until') or '').replace('Z', '+00:00'))
                remaining = max(0, int((until_dt - datetime.now(timezone.utc)).total_seconds()))
            except Exception:
                remaining = 0
            _PORTS.emit('server_error', _PORTS.muted_error_payload(remaining))
            _PORTS.security_record('chat_muted_attempt', 'db-muted player tried to chat', sid=sid, severity='low', extra=mute_info)
            return

    exempt = _PORTS.is_chat_limit_exempt(player_snapshot)
    if not exempt:
        if not _PORTS.rate_limiter(f'chat-fast:{mute_key}', limit=1, window=2):
            _PORTS.security_record('chat_fast_rate', 'chat sent faster than 1 per 2 seconds', sid=sid, severity='low')
            _PORTS.emit('server_error', {'message': '聊天发送过快'})
            return
        if not _PORTS.rate_limiter(f'chat-burst:{mute_key}', limit=5, window=10):
            _PORTS.security_record('chat_burst_rate', 'chat sent faster than 5 per 10 seconds', sid=sid, severity='medium')
            _PORTS.emit('server_error', {'message': '聊天发送过快'})
            return
    try:
        text, chat_risk = _PORTS.validate_chat_text_for_sender(data.get('text', ''), exempt=exempt)
    except ValueError as exc:
        _PORTS.security_illegal(sid, 'chat', str(exc), severity='low')
        return
    if not text:
        return

    risk = chat_risk.get('risk') or {}
    risk_level = int(chat_risk.get('risk_level') or 0)
    risk_action = str(chat_risk.get('risk_action') or '')
    matched_rules = list(chat_risk.get('matched_rules') or [])
    normalized_message = chat_risk.get('normalized_message') or _PORTS.normalize_message(text)
    escalation = _PORTS.record_chat_violation(
        f'user:{player_snapshot.get("user_id")}' if player_snapshot.get('user_id') else f'sid:{sid}',
        risk_level,
        user_id=player_snapshot.get('user_id'),
        username=player_snapshot.get('nickname', ''),
        source='chat',
    )
    if escalation == 'mute':
        _PORTS.emit('server_error', _PORTS.muted_error_payload(
            _PORTS.chat_violation_mute_seconds(), message='多次发送违禁内容，已被临时禁言',
        ))
        return
    if escalation == 'warn':
        _PORTS.emit('server_broadcast', {'message': '你短时间内多次发送违禁内容，已被记录'})
    if risk_action == 'reject_mute' or risk_level >= 4:
        if _PORTS.db_available():
            try:
                room_id = player_snapshot.get('room_id')
                spectating_room = player_snapshot.get('spectating_room')
                _PORTS.record_chat_message(
                    f'room:{room_id}' if room_id is not None else ('spectate' if spectating_room is not None else f'lobby:{_PORTS.lobby_chat_scope_key(player_snapshot.get("beta_mode", False))}'),
                    str(data.get('channel') or 'public')[:40],
                    player_snapshot.get('user_id'),
                    player_snapshot.get('nickname', ''),
                    text,
                    normalized_message,
                    risk_level,
                    hidden=True,
                )
            except Exception as exc:
                _PORTS.admin_event('error', f'failed to record rejected chat: {exc}')
        _PORTS.mute_user(mute_key, 300, 'severe chat risk')
        if _PORTS.db_available() and player_snapshot.get('user_id'):
            try:
                _PORTS.set_user_mute(player_snapshot.get('user_id'), player_snapshot.get('nickname', ''), 300, 'severe chat risk', 'system')
            except Exception as exc:
                _PORTS.admin_event('error', f'failed to persist severe chat mute: {exc}')
        _PORTS.security_record('chat_rejected', 'severe chat risk rejected', sid=sid, severity='high', extra={'rules': matched_rules})
        _PORTS.emit('server_error', _PORTS.muted_error_payload(300, message='消息包含高风险内容，已被拦截并临时禁言'))
        return
    if risk_action == 'mask_flag' or risk_level >= 3:
        text = risk.get('sanitized_text') or text

    nickname = player_snapshot.get('nickname', '')
    is_spectator = player_snapshot.get('status') == 'spectating'
    chat_data = {
        'nickname': nickname,
        'text': text,
        'is_spectator': is_spectator,
        'risk_level': risk_level,
        'risk_action': risk_action,
        'user_id': player_snapshot.get('user_id'),
    }
    if matched_rules:
        chat_data['matched_rules'] = matched_rules[:5]
    chat_data.update(_PORTS.special_public_fields(player_snapshot))
    chat_data['sender_role'] = _PORTS.chat_role_for_account(
        player_snapshot.get('user_id'),
        player_snapshot,
    )
    # 对局编号校验（R-12345/P-12345）：只识别存在+前缀正确+30天内的；
    # 暂不存在的记 pending 供客户端复检升级。
    _PORTS.attach_chat_replay_refs(chat_data, text)

    def player_name_at(room, pidx):
        if not isinstance(pidx, int) or pidx < 0 or pidx >= len(room.player_sids):
            return '?'
        psid = room.player_sids[pidx]
        return _PORTS.room_player_nickname(room, psid, '?')

    record_room_key = None
    record_channel = 'public'
    recipients = []
    lobby_payloads = None
    error_payload = None
    security_note = None
    security_severity = 'medium'
    room_scope = None
    room_scope_id = None
    room_chat_local_id = None
    lobby_scope_beta = None
    lobby_local_id = None

    if not _PORTS.lock().acquire(timeout=0.2):
        _PORTS.admin_event('warning', 'chat route skipped: global lock busy')
        _PORTS.emit('server_error', {'message': '服务器正在处理上一项操作，请稍后重试'})
        return
    try:
        if sid not in _PORTS.players():
            return
        player = _PORTS.players()[sid]
        room_id = player.get('room_id')
        spectating_room = player.get('spectating_room')
        if room_id is not None and room_id in _PORTS.rooms():
            room = _PORTS.rooms()[room_id]
            pidx = room.player_index(sid)
            recipients = list(room.player_sids) + list(room.spectators)
            channel = str(data.get('channel') or 'public')
            if room.mode == '2v2' and pidx >= 0:
                if channel not in ('public', 'team', 'enemy', 'private'):
                    channel = 'public'
                chat_data['chat_channel'] = channel
                teammate_id = room.engine.get_teammate(pidx) if hasattr(room.engine, 'get_teammate') else -1
                enemy_ids = room.engine.get_all_enemies(pidx) if hasattr(room.engine, 'get_all_enemies') else []
                if channel == 'team':
                    recipients = [sid]
                    if 0 <= teammate_id < len(room.player_sids):
                        recipients.append(room.player_sids[teammate_id])
                elif channel == 'enemy':
                    recipients = [sid] + [room.player_sids[eid] for eid in enemy_ids if 0 <= eid < len(room.player_sids)]
                elif channel == 'private':
                    try:
                        target_pidx = _PORTS.validate_int(data.get('target_player_id'), default=-1, minimum=-1, maximum=16, name='target_player_id')
                    except ValueError:
                        target_pidx = -1
                    if target_pidx not in enemy_ids or target_pidx < 0 or target_pidx >= len(room.player_sids):
                        _PORTS.security_illegal(sid, 'chat', 'Invalid chat target', severity='medium')
                        return
                    chat_data['chat_target_player_id'] = target_pidx
                    chat_data['chat_target_name'] = player_name_at(room, target_pidx)
                    recipients = [sid, room.player_sids[target_pidx]]
            if not _PORTS.check_chat_rate_locked(sid, player, now):
                security_note = 'room chat rate limited'
                error_payload = {'message': '聊天发送过快'}
                _PORTS.mute_user(mute_key, 60, 'chat rate limit')
            else:
                record_room_key = f'room:{room.room_id}'
                record_channel = chat_data.get('chat_channel') or channel or 'public'
                room_scope = 'room'
                room_scope_id = room.room_id
                _PORTS.append_admin_game_chat_locked(chat_data, now, scope='room', room_id=room.room_id)
                room_chat_local_id = _PORTS.append_room_chat_locked(
                    room,
                    chat_data,
                    now,
                    recipients=recipients,
                    spectator_visible=(record_channel == 'public'),
                    pregame=room.engine.phase in ('draft', 'event_select', 'event_reveal', 'event_sub_choice', 'sub_choice'),
                )
        elif spectating_room is not None and spectating_room in _PORTS.rooms():
            room = _PORTS.rooms()[spectating_room]
            if room.mode == '2v2':
                chat_data['chat_channel'] = 'public'
            if not _PORTS.check_chat_rate_locked(sid, player, now):
                security_note = 'spectator chat rate limited'
                error_payload = {'message': '聊天发送过快'}
                _PORTS.mute_user(mute_key, 60, 'chat rate limit')
            else:
                recipients = list(room.player_sids) + list(room.spectators)
                record_room_key = f'room:{room.room_id}:spectate'
                record_channel = chat_data.get('chat_channel') or 'public'
                room_scope = 'spectate'
                room_scope_id = room.room_id
                _PORTS.append_admin_game_chat_locked(chat_data, now, scope='spectate', room_id=room.room_id)
                room_chat_local_id = _PORTS.append_room_chat_locked(
                    room,
                    chat_data,
                    now,
                    recipients=recipients,
                    spectator_visible=True,
                    pregame=room.engine.phase in ('draft', 'event_select', 'event_reveal', 'event_sub_choice', 'sub_choice'),
                )
        else:
            beta_mode = bool(player.get('beta_mode', False))
            # 休闲花园（小游戏）里发的消息算「休闲」来源：由**服务端**按在线状态判定，
            # 任何小游戏页只要把状态设成 'minigame' 就自动生效，不必各自实现。
            # 前缀 [休闲] 由各端按 chat_origin 渲染（与 [多人]/[故事] 同一套），
            # 所以这里只标来源，不再往正文里塞文字，避免两端前缀重复。
            is_leisure = str(player.get('status') or '') == 'minigame'
            chat_data['chat_origin'] = 'leisure' if is_leisure else 'multiplayer'
            mentions = _PORTS.extract_lobby_mentions(text, beta_mode=beta_mode)
            if mentions and not exempt:
                mention_key = f"mention:{_PORTS.chat_rate_key(sid, player)}"
                if not _PORTS.rate_limiter(mention_key, limit=_PORTS.mention_rate_limit(), window=60):
                    security_note = 'lobby mention rate limited'
                    error_payload = {'message': '@发送过快'}
            if not error_payload:
                if mentions:
                    chat_data['mentions'] = [
                        {
                            'user_id': item.get('user_id'),
                            'nickname': item.get('nickname'),
                            'player_id': item.get('player_id'),
                        }
                        for item in mentions
                    ]
                    chat_data['mention_user_ids'] = [item.get('user_id') for item in mentions if item.get('user_id')]
                    chat_data['mention_names'] = [item.get('nickname') for item in mentions if item.get('nickname')]
                will_fold = _PORTS.lobby_chat_would_fold_locked(chat_data, now, beta_mode=beta_mode)
                if not will_fold and not _PORTS.check_chat_rate_locked(sid, player, now):
                    security_note = 'lobby chat rate limited'
                    error_payload = {'message': '聊天发送过快'}
                    _PORTS.mute_user(mute_key, 60, 'chat rate limit')
                else:
                    record_room_key = f'lobby:{_PORTS.lobby_chat_scope_key(beta_mode)}'
                    record_channel = 'public'
                    lobby_scope_beta = beta_mode
                    lobby_local_id = _PORTS.append_lobby_chat_locked(chat_data, now, beta_mode=beta_mode)
                    _PORTS.append_admin_game_chat_locked(chat_data, now, scope='lobby')
                    lobby_payloads = _PORTS.lobby_chat_history_payloads_locked(_PORTS.lobby_chat_visible_limit(), beta_mode=beta_mode)
    finally:
        _PORTS.lock().release()

    if security_note:
        _PORTS.security_record('chat_rate', security_note, sid=sid, severity=security_severity)
    if error_payload:
        _PORTS.emit('server_error', error_payload)
        return

    chat_message_id = None
    if _PORTS.db_available() and record_room_key:
        try:
            persisted_chat_payload = _PORTS.refresh_chat_special_fields(chat_data)
            persisted_chat_payload['type'] = 'chat'
            chat_message_id = _PORTS.record_chat_message(
                record_room_key,
                record_channel,
                player_snapshot.get('user_id'),
                nickname,
                text,
                json.dumps(persisted_chat_payload, ensure_ascii=False, separators=(',', ':')),
                risk_level,
                hidden=False,
            )
        except Exception as exc:
            _PORTS.admin_event('error', f'failed to record chat message: {exc}')
    if chat_message_id:
        chat_data['message_id'] = chat_message_id
        if room_scope in ('room', 'spectate') and room_scope_id is not None and room_chat_local_id is not None:
            if _PORTS.lock().acquire(timeout=0.2):
                try:
                    cached_room = _PORTS.rooms().get(room_scope_id)
                    _PORTS.update_room_chat_message_id_locked(cached_room, room_chat_local_id, chat_message_id)
                finally:
                    _PORTS.lock().release()
            else:
                _PORTS.admin_event('warning', f'chat message id cache update skipped: lock busy room={room_scope_id}')
        elif lobby_scope_beta is not None:
            if _PORTS.lock().acquire(timeout=0.2):
                try:
                    _PORTS.update_lobby_chat_message_id_locked(lobby_scope_beta, lobby_local_id, chat_message_id)
                    lobby_payloads = _PORTS.lobby_chat_history_payloads_locked(
                        _PORTS.lobby_chat_visible_limit(),
                        beta_mode=lobby_scope_beta,
                    )
                finally:
                    _PORTS.lock().release()
            else:
                _PORTS.admin_event('warning', 'lobby chat message id cache update skipped: lock busy')

    if lobby_payloads is not None:
        _PORTS.emit_lobby_chat_history_payloads(lobby_payloads)
    elif recipients:
        seen = set()
        for target_sid in recipients:
            if target_sid in seen:
                continue
            seen.add(target_sid)
            _PORTS.socketio().emit('chat', chat_data, room=target_sid)


def install_chat_socket(
    socketio,
    *,
    ports: ChatSocketPorts,
) -> None:
    """按原注册顺序把 7 个聊天事件挂到宿主 socketio 上。"""
    global _PORTS
    _PORTS = ports
    socketio.on('story_chat_join')(on_story_chat_join)
    socketio.on('chat_check_replay_refs')(on_chat_check_replay_refs)
    socketio.on('coop_chat_join')(on_coop_chat_join)
    socketio.on('coop_chat_send')(on_coop_chat_send)
    socketio.on('story_chat_send')(on_story_chat_send)
    socketio.on('admin_chat_recall')(ports.measure_socket_action('admin_chat_recall')(on_admin_chat_recall))
    socketio.on('chat')(on_chat)
