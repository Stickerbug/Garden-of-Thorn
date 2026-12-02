"""SQLite direct messages, with connection and shared social policy supplied by the caller."""

import sqlite3
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from contextlib import closing
from datetime import datetime, timedelta
from typing import Protocol, TypedDict


_Connect = Callable[[], sqlite3.Connection]
_Payload = dict[str, object]
_Result = tuple[_Payload | None, str | None]
_TitlesByUser = dict[int, list[_Payload]]
_UserDeleted = Callable[[sqlite3.Row], bool]
_FriendshipStatus = Callable[[sqlite3.Connection, int, int], str]
_SlowLog = Callable[[str, float, str], None]


class _SenderProfile(TypedDict, total=False):
    sender_name: str
    sender_role: str
    equipped_titles: list[_Payload]
    name_style: _Payload | None
    name_color: str | None


_SenderProfiles = Mapping[int, _SenderProfile]
_ReadSenderProfiles = Callable[[sqlite3.Connection, list[int]], _SenderProfiles]
_RoleType = Callable[[sqlite3.Connection, int], str]


class _SocialUser(Protocol):
    def __call__(
        self, row: sqlite3.Row, conn: sqlite3.Connection,
        titles_by_user: _TitlesByUser | None = None, /,
    ) -> _Payload | None: ...


class _ReadMessages(Protocol):
    def __call__(
        self, user_id: int, thread_id: int, /, *, mark_read: bool, limit: int,
    ) -> _Result: ...


def _dm_user_pair(user_a, user_b) -> tuple[int, int]:
    a = int(user_a)
    b = int(user_b)
    return (a, b) if a < b else (b, a)


def _cleanup_old_dm_messages(
    conn: sqlite3.Connection, *, utc_now_dt: Callable[[], datetime],
    utc_iso: Callable[[datetime], str], retention_days: int,
) -> None:
    cutoff = utc_iso(utc_now_dt() - timedelta(days=retention_days))
    conn.execute('DELETE FROM dm_messages WHERE created_at < ?', (cutoff,))


def cleanup_old_dm_messages_once(
    *, get_db_connection: _Connect, utc_now_dt: Callable[[], datetime],
    utc_iso: Callable[[datetime], str], retention_days: int,
    perf_counter: Callable[[], float], db_slow_log: _SlowLog,
) -> tuple[bool, str | None]:
    try:
        with get_db_connection() as conn:
            started = perf_counter()
            _cleanup_old_dm_messages(
                conn, utc_now_dt=utc_now_dt, utc_iso=utc_iso, retention_days=retention_days,
            )
            conn.commit()
            db_slow_log('dm_cleanup', (perf_counter() - started) * 1000, 'dm_cleanup')
            return True, None
    except sqlite3.OperationalError as exc:
        return False, str(exc)


def _utf8_dm_thread_sizes(conn: sqlite3.Connection, thread_id: int) -> sqlite3.Row | None:
    # The total and the eviction candidates need the same transaction snapshot.
    if not conn.in_transaction or conn.text_factory is not str:
        return None
    if conn.execute('PRAGMA encoding').fetchone()[0] != 'UTF-8':
        return None
    sizes = conn.execute(
        '''SELECT COALESCE(SUM(length(CAST(message AS BLOB))), 0) AS byte_total,
                  MAX(typeof(message) != 'text') AS contains_non_text,
                  MAX(id) AS newest_id
           FROM dm_messages WHERE thread_id = ?''',
        (thread_id,),
    ).fetchone()
    return None if sizes['contains_non_text'] else sizes


def _dm_trim_prefix_ids(rows: Iterable[sqlite3.Row | tuple[int, int]], excess: int) -> list[int]:
    delete_ids = []
    for message_id, byte_count in rows:
        if excess <= 0:
            break
        delete_ids.append(message_id)
        excess -= byte_count
    return delete_ids


def _trim_dm_thread_bytes(conn: sqlite3.Connection, thread_id, *, thread_max_bytes: int) -> None:
    try:
        tid = int(thread_id)
    except (TypeError, ValueError):
        return
    sizes = _utf8_dm_thread_sizes(conn, tid)
    if sizes is None:
        # Preserve Python's UTF-8 sizing for legacy encodings and non-TEXT values.
        rows = conn.execute('SELECT id, message FROM dm_messages WHERE thread_id = ? ORDER BY id', (tid,))
        legacy_lengths = [(row['id'], len(str(row['message'] or '').encode('utf-8'))) for row in rows]
        excess = sum(byte_count for _, byte_count in legacy_lengths) - thread_max_bytes
        delete_ids = _dm_trim_prefix_ids(legacy_lengths[:-1], excess)
    else:
        excess = sizes['byte_total'] - thread_max_bytes
        if excess <= 0:
            return
        with closing(conn.execute(
            '''SELECT id, length(CAST(message AS BLOB))
               FROM dm_messages WHERE thread_id = ? AND id < ? ORDER BY id''',
            (tid, sizes['newest_id']),
        )) as rows:
            delete_ids = _dm_trim_prefix_ids(rows, excess)
    if delete_ids:
        placeholders = ','.join('?' for _ in delete_ids)
        conn.execute(f'DELETE FROM dm_messages WHERE id IN ({placeholders})', delete_ids)


def _dm_unread_count_conn(conn: sqlite3.Connection, user_id) -> int:
    row = conn.execute(
        '''
        SELECT COUNT(*) AS count
        FROM dm_messages m
        JOIN users u ON u.id = m.sender_user_id
        WHERE m.recipient_user_id = ?
          AND m.read_at IS NULL
          AND m.hidden = 0
          AND u.deleted_at IS NULL
        ''',
        (int(user_id),),
    ).fetchone()
    return int(row['count'] or 0) if row else 0


def _get_or_create_dm_thread(
    conn: sqlite3.Connection, user_a, user_b, *, utc_now: Callable[[], str],
) -> sqlite3.Row:
    low, high = _dm_user_pair(user_a, user_b)
    now = utc_now()
    row = conn.execute(
        'SELECT * FROM dm_threads WHERE user_low_id = ? AND user_high_id = ?',
        (low, high),
    ).fetchone()
    if row is not None:
        return row
    cur = conn.execute(
        '''
        INSERT INTO dm_threads (user_low_id, user_high_id, created_at, updated_at)
        VALUES (?, ?, ?, ?)
        ''',
        (low, high, now, now),
    )
    return conn.execute('SELECT * FROM dm_threads WHERE id = ?', (cur.lastrowid,)).fetchone()


def _dm_message_row_to_dict(
    row: sqlite3.Row | None, conn: sqlite3.Connection | None = None,
    sender_profiles: _SenderProfiles | None = None, *,
    sender_profiles_conn: _ReadSenderProfiles, role_type_for_user: _RoleType,
) -> _Payload | None:
    if row is None:
        return None
    sender_name = ''
    sender_role = 'none'
    sender_titles = []
    sender_name_style = None
    sender_name_color = None
    try:
        sender_id = int(row['sender_user_id'])
    except (TypeError, ValueError):
        sender_id = 0
    sender_profile = (sender_profiles or {}).get(sender_id)
    if sender_profile is None and conn is not None and sender_id:
        sender_profile = sender_profiles_conn(conn, [sender_id]).get(sender_id)
    if sender_profile is not None:
        sender_name = sender_profile.get('sender_name') or ''
        sender_role = sender_profile.get('sender_role') or 'none'
        sender_titles = list(sender_profile.get('equipped_titles') or [])
        sender_name_style = sender_profile.get('name_style')
        sender_name_color = sender_profile.get('name_color')
    elif conn is not None:
        try:
            sender = conn.execute('SELECT * FROM users WHERE id = ?', (sender_id,)).fetchone()
            if sender is not None:
                sender_name = sender['username'] or ''
                sender_role = role_type_for_user(conn, sender['id'])
        except Exception:
            sender_name = ''
            sender_role = 'none'
    return {
        'id': row['id'],
        'thread_id': row['thread_id'],
        'sender_user_id': row['sender_user_id'],
        'recipient_user_id': row['recipient_user_id'],
        'sender_name': sender_name,
        'sender_role': sender_role,
        'equipped_titles': sender_titles,
        'name_style': sender_name_style,
        'name_color': sender_name_color,
        'message': row['message'],
        'risk_level': row['risk_level'],
        'created_at': row['created_at'],
        'read_at': row['read_at'],
        'hidden': bool(row['hidden']),
    }


def dm_unread_count(user_id, *, get_db_connection: _Connect) -> int:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return 0
    with get_db_connection() as conn:
        row = conn.execute(
            '''
            SELECT COUNT(*) AS count
            FROM dm_messages m
            JOIN users u ON u.id = m.sender_user_id
            WHERE m.recipient_user_id = ?
              AND m.read_at IS NULL
              AND m.hidden = 0
              AND u.deleted_at IS NULL
            ''',
            (uid,),
        ).fetchone()
        return int(row['count'] or 0) if row else 0


def list_dm_threads(
    user_id, limit=50, *, get_db_connection: _Connect,
    perf_counter: Callable[[], float], db_slow_log: _SlowLog,
    user_row_is_deleted: _UserDeleted,
    equipped_titles_by_user: Callable[[sqlite3.Connection, list[int]], _TitlesByUser],
    basic_social_user: _SocialUser, friendship_status: _FriendshipStatus,
) -> _Result:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    safe_limit = max(1, min(int(limit or 50), 50))
    with get_db_connection() as conn:
        started = perf_counter()
        self_row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if self_row is None or user_row_is_deleted(self_row):
            return None, '请先登录账号'
        rows = conn.execute(
            '''
            SELECT t.*,
                   latest.message AS last_message,
                   latest.created_at AS last_message_at,
                   (
                       SELECT COUNT(*) FROM dm_messages m
                       WHERE m.thread_id = t.id AND m.recipient_user_id = ? AND m.read_at IS NULL AND m.hidden = 0
                   ) AS unread_count
            FROM dm_threads t
            LEFT JOIN dm_messages latest ON latest.id = (
                SELECT MAX(m.id)
                FROM dm_messages m
                WHERE m.thread_id = t.id AND m.hidden = 0
            )
            WHERE t.user_low_id = ? OR t.user_high_id = ?
            ORDER BY COALESCE(last_message_at, t.updated_at) DESC, t.id DESC
            LIMIT ?
            ''',
            (uid, uid, uid, safe_limit),
        ).fetchall()
        other_ids = list(dict.fromkeys(
            int(row['user_high_id'] if row['user_low_id'] == uid else row['user_low_id'])
            for row in rows
        ))
        titles_by_user = equipped_titles_by_user(conn, other_ids)
        items = []
        for row in rows:
            other_id = row['user_high_id'] if row['user_low_id'] == uid else row['user_low_id']
            other = conn.execute('SELECT * FROM users WHERE id = ?', (other_id,)).fetchone()
            if other is None or user_row_is_deleted(other):
                continue
            items.append({
                'thread_id': row['id'],
                'user': basic_social_user(other, conn, titles_by_user),
                'last_message': row['last_message'] or '',
                'last_message_at': row['last_message_at'] or row['updated_at'],
                'unread_count': int(row['unread_count'] or 0),
                'friend_status': friendship_status(conn, uid, other_id),
            })
        total_unread = _dm_unread_count_conn(conn, uid)
        db_slow_log('social', (perf_counter() - started) * 1000, 'dm_threads')
        return {'threads': items, 'unread_count': total_unread}, None


def get_dm_messages(
    user_id, thread_id, mark_read=True, limit=50, *, get_db_connection: _Connect,
    user_row_is_deleted: _UserDeleted, monotonic: Callable[[], float],
    mark_read_last_at: MutableMapping[tuple[int, int], float], utc_now: Callable[[], str],
    sender_profiles_conn: _ReadSenderProfiles, role_type_for_user: _RoleType,
    basic_social_user: _SocialUser, friendship_status: _FriendshipStatus,
) -> _Result:
    try:
        uid = int(user_id)
        tid = int(thread_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    safe_limit = max(1, min(int(limit or 50), 50))
    with get_db_connection() as conn:
        thread = conn.execute(
            'SELECT * FROM dm_threads WHERE id = ? AND (user_low_id = ? OR user_high_id = ?)',
            (tid, uid, uid),
        ).fetchone()
        if thread is None:
            return None, '会话不存在'
        other_id = thread['user_high_id'] if thread['user_low_id'] == uid else thread['user_low_id']
        other = conn.execute('SELECT * FROM users WHERE id = ?', (other_id,)).fetchone()
        if other is None or user_row_is_deleted(other):
            return None, '账号不存在'
        if mark_read:
            mark_key = (uid, tid)
            now_monotonic = monotonic()
            last_mark = float(mark_read_last_at.get(mark_key) or 0)
            if now_monotonic - last_mark >= 5:
                unread_row = conn.execute(
                    '''
                    SELECT 1 FROM dm_messages
                    WHERE thread_id = ? AND recipient_user_id = ? AND read_at IS NULL AND hidden = 0
                    LIMIT 1
                    ''',
                    (tid, uid),
                ).fetchone()
                if unread_row is not None:
                    conn.execute(
                        'UPDATE dm_messages SET read_at = ? WHERE thread_id = ? AND recipient_user_id = ? AND read_at IS NULL',
                        (utc_now(), tid, uid),
                    )
                    mark_read_last_at[mark_key] = now_monotonic
        rows = conn.execute(
            '''
            SELECT * FROM dm_messages
            WHERE thread_id = ? AND hidden = 0
            ORDER BY id DESC
            LIMIT ?
            ''',
            (tid, safe_limit),
        ).fetchall()
        conn.commit()
        unread_count = _dm_unread_count_conn(conn, uid)
        sender_profiles = sender_profiles_conn(
            conn,
            [row['sender_user_id'] for row in rows],
        )
        return {
            'thread_id': tid,
            'user': basic_social_user(other, conn),
            'friend_status': friendship_status(conn, uid, other_id),
            'messages': [
                _dm_message_row_to_dict(
                    row, sender_profiles=sender_profiles,
                    sender_profiles_conn=sender_profiles_conn, role_type_for_user=role_type_for_user,
                )
                for row in reversed(rows)
            ],
            'unread_count': unread_count,
        }, None


def send_dm_message(
    sender_user_id, target_identifier=None, target_user_id=None,
    message='', normalized_message='', risk_level=0, hidden=False, *,
    get_db_connection: _Connect, user_row_is_deleted: _UserDeleted,
    find_social_target: Callable[[sqlite3.Connection, object], sqlite3.Row | None],
    friendship_status: _FriendshipStatus, utc_now: Callable[[], str],
    thread_max_bytes: int, get_dm_messages: _ReadMessages,
    sender_profiles_conn: _ReadSenderProfiles, role_type_for_user: _RoleType,
) -> _Result:
    try:
        sender_id = int(sender_user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    text = str(message or '').strip()
    if not text:
        return None, '消息不能为空'
    with get_db_connection() as conn:
        sender = conn.execute('SELECT * FROM users WHERE id = ?', (sender_id,)).fetchone()
        if sender is None or user_row_is_deleted(sender):
            return None, '请先登录账号'
        target = None
        if target_user_id is not None:
            try:
                target = conn.execute('SELECT * FROM users WHERE id = ? AND deleted_at IS NULL', (int(target_user_id),)).fetchone()
            except (TypeError, ValueError):
                target = None
        if target is None:
            target = find_social_target(conn, target_identifier)
        if target is None:
            return None, '账号不存在'
        if user_row_is_deleted(target):
            return None, '账号不存在'
        target_id = int(target['id'])
        if target_id == sender_id:
            return None, '不能给自己发私信'
        friend_status = friendship_status(conn, sender_id, target_id)
        thread = _get_or_create_dm_thread(conn, sender_id, target_id, utc_now=utc_now)
        if friend_status != 'accepted':
            sent_row = conn.execute(
                '''
                SELECT id FROM dm_messages
                WHERE thread_id = ? AND sender_user_id = ? AND hidden = 0
                LIMIT 1
                ''',
                (thread['id'], sender_id),
            ).fetchone()
            if sent_row is not None:
                return None, '对方尚未同意好友，只能发送一条私信'
        now = utc_now()
        cur = conn.execute(
            '''
            INSERT INTO dm_messages (
                thread_id, sender_user_id, recipient_user_id, message,
                normalized_message, risk_level, created_at, hidden
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                thread['id'], sender_id, target_id, text,
                str(normalized_message or '')[:1000],
                int(risk_level or 0), now, 1 if hidden else 0,
            ),
        )
        conn.execute('UPDATE dm_threads SET updated_at = ? WHERE id = ?', (now, thread['id']))
        _trim_dm_thread_bytes(conn, thread['id'], thread_max_bytes=thread_max_bytes)
        conn.commit()
        row = conn.execute('SELECT * FROM dm_messages WHERE id = ?', (cur.lastrowid,)).fetchone()
        data, _ = get_dm_messages(sender_id, thread['id'], mark_read=False, limit=100)
        data = data or {}
        data['sent_message'] = _dm_message_row_to_dict(
            row, conn, sender_profiles_conn=sender_profiles_conn, role_type_for_user=role_type_for_user,
        )
        return data, None
