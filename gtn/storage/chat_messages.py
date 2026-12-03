"""SQLite chat-message storage using caller-provided connections and UTC clock."""

import json
import time
from datetime import datetime
from sqlite3 import Connection
from typing import Callable


def record_chat_message(
    room_id, channel, sender_user_id, sender_name, message,
    normalized_message='', risk_level=0, hidden=False, *,
    get_db_connection: Callable[[], Connection],
    utc_now: Callable[[], str],
):
    now = utc_now()
    try:
        uid = int(sender_user_id) if sender_user_id is not None else None
    except (TypeError, ValueError):
        uid = None
    with get_db_connection() as conn:
        cur = conn.execute(
            '''
            INSERT INTO chat_messages (
                room_id, channel, sender_user_id, sender_name, message,
                normalized_message, risk_level, created_at, hidden
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                str(room_id) if room_id is not None else None,
                str(channel or 'public')[:40],
                uid,
                str(sender_name or '')[:80],
                str(message or '')[:1000],
                str(normalized_message or '')[:1000],
                int(risk_level or 0),
                now,
                1 if hidden else 0,
            ),
        )
        conn.commit()
        return cur.lastrowid


def recall_chat_message(
    message_id, *, actor_user_id=0, actor_name='',
    get_db_connection: Callable[[], Connection],
    utc_now: Callable[[], str],
):
    """管理员撤回一条聊天消息（软删除：只置 hidden，原文保留便于追责）。

    返回被撤回消息的定位信息（room_id/channel/发送者），供广播与占位提示使用。
    """
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM chat_messages WHERE id = ?', (mid,)).fetchone()
        if row is None:
            return None
        if not int(row['hidden'] or 0):
            updated = conn.execute(
                '''
                UPDATE chat_messages
                SET hidden = 1, recalled_at = ?, recalled_by = ?
                WHERE id = ? AND COALESCE(hidden, 0) = 0
                ''',
                (
                    utc_now(),
                    str(actor_name or actor_user_id or '')[:80],
                    mid,
                ),
            )
            if not updated.rowcount:
                return None
            conn.commit()
        else:
            # 反馈 #233：已撤回的消息再撤 → 返回 None，不再重复广播占位。
            return None
        return {
            'message_id': mid,
            'room_id': row['room_id'],
            'channel': row['channel'],
            'sender_user_id': row['sender_user_id'],
            'sender_name': row['sender_name'],
            'hidden': int(row['hidden'] or 0),
        }


def get_chat_message_info(message_id, *, get_db_connection: Callable[[], Connection]):
    """只读查询一条聊天消息的定位信息（撤回前的权限判定用）。"""
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM chat_messages WHERE id = ?', (mid,)).fetchone()
    if row is None:
        return None
    try:
        created_dt = datetime.fromisoformat(str(row['created_at'] or '').replace('Z', '+00:00'))
        created_ts = created_dt.timestamp()
    except Exception:
        created_ts = 0.0
    return {
        'message_id': mid,
        'room_id': row['room_id'],
        'channel': row['channel'],
        'sender_user_id': row['sender_user_id'],
        'sender_name': row['sender_name'],
        'hidden': int(row['hidden'] or 0),
        'recalled_at': row['recalled_at'],
        'recalled_by': row['recalled_by'],
        'created_ts': created_ts,
    }


def recall_chat_messages_from_sender(sender_name, limit=20, *, get_db_connection: Callable[[], Connection]):
    """按昵称（或玩家号）取最近的消息 id，供控制台批量撤回。"""
    name = str(sender_name or '').strip()
    if not name:
        return []
    safe_limit = max(1, min(int(limit or 20), 100))
    with get_db_connection() as conn:
        rows = conn.execute(
            '''
            SELECT id FROM chat_messages
            WHERE sender_name = ? AND hidden = 0
            ORDER BY id DESC
            LIMIT ?
            ''',
            (name, safe_limit),
        ).fetchall()
    return [int(row['id']) for row in rows]


def list_lobby_chat_entries(
    beta_mode=False, limit=500, *,
    get_db_connection: Callable[[], Connection],
    utc_now: Callable[[], str],
):
    """大厅聊天历史：未撤回的消息照常返回；已撤回的返回原位占位（不带原文）。"""
    scope = 'beta' if beta_mode else 'release'
    safe_limit = max(1, min(int(limit or 500), 500))
    room_id = f'lobby:{scope}'
    with get_db_connection() as conn:
        rows = conn.execute(
            '''
            SELECT *
            FROM chat_messages
            WHERE room_id = ? AND (hidden = 0 OR recalled_at IS NOT NULL)
            ORDER BY id DESC
            LIMIT ?
            ''',
            (room_id, safe_limit),
        ).fetchall()

    entries = []
    for row in reversed(rows):
        created_at = row['created_at'] or utc_now()
        try:
            ts = datetime.fromisoformat(str(created_at).replace('Z', '+00:00')).timestamp()
        except Exception:
            ts = time.time()
        if int(row['hidden'] or 0) and row['recalled_at'] is not None:
            entries.append({
                'type': 'chat',
                'id': row['id'],
                'message_id': row['id'],
                'user_id': row['sender_user_id'],
                'nickname': row['sender_name'] or '',
                'text': '',
                'chat_channel': row['channel'] or 'public',
                'risk_level': 0,
                'time': created_at,
                'ts': ts,
                'repeat_count': 1,
                'beta_mode': bool(beta_mode),
                'recalled': 1,
                'recalled_by': row['recalled_by'] or '',
                'recalled_at': row['recalled_at'],
            })
            continue
        entry = {
            'type': 'chat',
            'id': row['id'],
            'message_id': row['id'],
            'user_id': row['sender_user_id'],
            'nickname': row['sender_name'] or '',
            'text': row['message'] or '',
            'chat_channel': row['channel'] or 'public',
            'risk_level': int(row['risk_level'] or 0),
            'time': created_at,
            'ts': ts,
            'repeat_count': 1,
            'beta_mode': bool(beta_mode),
        }
        raw_payload = row['normalized_message'] or ''
        if raw_payload.startswith('{'):
            try:
                payload = json.loads(raw_payload)
                if isinstance(payload, dict):
                    payload.setdefault('id', row['id'])
                    payload.setdefault('message_id', row['id'])
                    payload.setdefault('time', created_at)
                    payload.setdefault('ts', ts)
                    payload['beta_mode'] = bool(beta_mode)
                    entry.update(payload)
            except Exception:
                pass
        entries.append(entry)
    return entries


def _row_to_chat_message(row):
    if row is None:
        return None
    return {
        'id': row['id'],
        'room_id': row['room_id'],
        'channel': row['channel'],
        'sender_user_id': row['sender_user_id'],
        'sender_name': row['sender_name'],
        'message': row['message'],
        'normalized_message': row['normalized_message'],
        'risk_level': row['risk_level'],
        'created_at': row['created_at'],
        'hidden': bool(row['hidden']),
    }


def get_chat_message_with_context(
    message_id, context_limit=8, *, get_db_connection: Callable[[], Connection],
):
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM chat_messages WHERE id = ?', (mid,)).fetchone()
        if row is None:
            return None
        room_id = row['room_id']
        created_at = row['created_at']
        if room_id:
            before = conn.execute(
                '''
                SELECT * FROM chat_messages
                WHERE room_id = ? AND created_at <= ?
                ORDER BY created_at DESC
                LIMIT ?
                ''',
                (room_id, created_at, max(1, int(context_limit))),
            ).fetchall()
            after = conn.execute(
                '''
                SELECT * FROM chat_messages
                WHERE room_id = ? AND created_at > ?
                ORDER BY created_at ASC
                LIMIT ?
                ''',
                (room_id, created_at, max(1, int(context_limit // 2))),
            ).fetchall()
        else:
            before = [row]
            after = []
        items = [_row_to_chat_message(item) for item in reversed(before)] + [_row_to_chat_message(item) for item in after]
        return {'message': _row_to_chat_message(row), 'context': items}
