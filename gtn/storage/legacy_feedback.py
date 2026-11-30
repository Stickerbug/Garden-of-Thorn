"""SQLite legacy feedback storage with caller-provided account and database services."""

from collections.abc import Callable, Container, Mapping
from sqlite3 import Connection, Row
from typing import Protocol, TypedDict


_Payload = dict[str, object]
_Result = tuple[_Payload | None, str | None]
_Connect = Callable[[], Connection]
_UtcNow = Callable[[], str]
_RoleType = Callable[[Connection, int], str]
_UserRowIsDeleted = Callable[[Row], bool]
_BasicSocialUser = Callable[[Row, Connection], _Payload]
_RoleDefaults = Callable[[str], Mapping[str, object]]
_NormalizeRoleColor = Callable[[object, str], str]
_FeedbackUser = Callable[[Connection, int], _Payload | None]
_UnreadCount = Callable[[int], int]


class _SenderProfile(TypedDict, total=False):
    equipped_titles: list[_Payload]
    name_color: str | None


_SenderProfiles = Mapping[int, _SenderProfile]
_ReadSenderProfiles = Callable[[Connection, list[int]], _SenderProfiles]


class _ThreadToDict(Protocol):
    def __call__(
        self, conn: Connection, row: Row, /, *, viewer_user_id: int, staff_view: bool,
    ) -> _Payload | None: ...


class _MessageToDict(Protocol):
    def __call__(
        self, row: Row, /, *, sender_profiles: _SenderProfiles,
    ) -> _Payload | None: ...


class _ReadMessages(Protocol):
    def __call__(self, user_id: int, thread_id: int, /, *, mark_read: bool) -> _Result: ...


def _feedback_user(
    conn: Connection, user_id, *, user_row_is_deleted: _UserRowIsDeleted,
    basic_social_user: _BasicSocialUser, role_defaults: _RoleDefaults,
    normalize_role_color: _NormalizeRoleColor,
) -> _Payload | None:
    row = conn.execute('SELECT * FROM users WHERE id = ?', (int(user_id),)).fetchone()
    if row is None or user_row_is_deleted(row):
        return None
    data = basic_social_user(row, conn)
    role_row = conn.execute('SELECT * FROM user_roles WHERE user_id = ?', (int(user_id),)).fetchone()
    if role_row is not None and bool(role_row['visible']):
        role_type = str(role_row['role_type'] or 'none').strip().lower()
        defaults = role_defaults(role_type)
        data.update({
            'role_type': role_type,
            'role_title': '',
            'role_color': normalize_role_color(defaults.get('color'), 'neutral'),
        })
    else:
        data.update({'role_type': 'none', 'role_title': '', 'role_color': ''})
    return data


def _feedback_thread_to_dict(
    conn: Connection, row: Row | None, viewer_user_id=None, staff_view=False, *,
    feedback_user: _FeedbackUser,
) -> _Payload | None:
    if row is None:
        return None
    owner = feedback_user(conn, row['user_id'])
    last = conn.execute(
        '''
        SELECT * FROM feedback_messages
        WHERE thread_id = ? AND hidden = 0
        ORDER BY id DESC LIMIT 1
        ''',
        (row['id'],),
    ).fetchone()
    if staff_view:
        read_at = row['staff_read_at'] or ''
        unread_row = conn.execute(
            '''
            SELECT 1 FROM feedback_messages
            WHERE thread_id = ? AND hidden = 0 AND sender_user_id = ?
              AND (? = '' OR created_at > ?)
            LIMIT 1
            ''',
            (row['id'], row['user_id'], read_at, read_at),
        ).fetchone()
    else:
        read_at = row['user_read_at'] or ''
        unread_row = conn.execute(
            '''
            SELECT 1 FROM feedback_messages
            WHERE thread_id = ? AND hidden = 0 AND sender_user_id <> ?
              AND (? = '' OR created_at > ?)
            LIMIT 1
            ''',
            (row['id'], int(viewer_user_id or row['user_id']), read_at, read_at),
        ).fetchone()
    return {
        'id': row['id'],
        'user_id': row['user_id'],
        'replay_id': row['replay_id'] if 'replay_id' in row.keys() else None,
        'user': owner,
        'category': row['category'] or 'other',
        'title': row['title'] or '',
        'status': row['status'] or 'open',
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
        'closed_at': row['closed_at'],
        'last_message': last['message'] if last is not None else '',
        'last_message_at': last['created_at'] if last is not None else row['updated_at'],
        'unread': unread_row is not None,
    }


def _feedback_message_to_dict(
    row: Row | None, sender_profiles: _SenderProfiles | None = None,
) -> _Payload | None:
    if row is None:
        return None
    try:
        sender_id = int(row['sender_user_id'])
    except (TypeError, ValueError):
        sender_id = 0
    sender_profile = (sender_profiles or {}).get(sender_id) or {}
    return {
        'id': row['id'],
        'thread_id': row['thread_id'],
        'sender_user_id': row['sender_user_id'],
        'sender_name': row['sender_name'],
        'sender_role': row['sender_role'] or 'none',
        'equipped_titles': list(sender_profile.get('equipped_titles') or []),
        'name_color': sender_profile.get('name_color'),
        'message': row['message'],
        'risk_level': int(row['risk_level'] or 0),
        'created_at': row['created_at'],
        'hidden': bool(row['hidden']),
    }


def feedback_unread_count(
    user_id, *, get_db_connection: _Connect, role_type_for_user: _RoleType,
) -> int:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return 0
    with get_db_connection() as conn:
        is_staff = role_type_for_user(conn, uid) in {'admin', 'staff'}
        if is_staff:
            rows = conn.execute(
                '''
                SELECT t.id, t.user_id, COALESCE(t.staff_read_at, '') AS read_at
                FROM feedback_threads t
                WHERE t.status <> 'closed'
                  AND t.category NOT IN ('bug', 'suggestion', 'other')
                '''
            ).fetchall()
            count = 0
            for row in rows:
                found = conn.execute(
                    '''
                    SELECT 1 FROM feedback_messages
                    WHERE thread_id = ? AND hidden = 0 AND sender_user_id = ?
                      AND (? = '' OR created_at > ?)
                    LIMIT 1
                    ''',
                    (row['id'], row['user_id'], row['read_at'], row['read_at']),
                ).fetchone()
                if found is not None:
                    count += 1
            return count
        row = conn.execute(
            '''
            SELECT COUNT(*) AS count
            FROM feedback_messages m
            JOIN feedback_threads t ON t.id = m.thread_id
            WHERE t.user_id = ? AND m.sender_user_id <> ? AND m.hidden = 0
              AND t.category NOT IN ('bug', 'suggestion', 'other')
              AND (t.user_read_at IS NULL OR m.created_at > t.user_read_at)
            ''',
            (uid, uid),
        ).fetchone()
        return int(row['count'] or 0) if row else 0


def list_feedback_threads(
    user_id, staff_view=False, status='', limit=50, *,
    get_db_connection: _Connect, user_row_is_deleted: _UserRowIsDeleted,
    role_type_for_user: _RoleType, statuses: Container[str],
    thread_to_dict: _ThreadToDict, unread_count: _UnreadCount,
) -> _Result:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    safe_limit = max(1, min(int(limit or 50), 100))
    with get_db_connection() as conn:
        viewer = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if viewer is None or user_row_is_deleted(viewer):
            return None, '请先登录账号'
        can_staff = role_type_for_user(conn, uid) in {'admin', 'staff'}
        if staff_view and not can_staff:
            return None, '权限不足'
        status_key = str(status or '').strip().lower()
        params = []
        where = []
        where.append("category NOT IN ('bug', 'suggestion', 'other')")
        if staff_view:
            if status_key in statuses:
                where.append('status = ?')
                params.append(status_key)
        else:
            where.append('user_id = ?')
            params.append(uid)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ''
        rows = conn.execute(
            f'''
            SELECT * FROM feedback_threads
            {where_sql}
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            ''',
            (*params, safe_limit),
        ).fetchall()
        items = [thread_to_dict(conn, row, viewer_user_id=uid, staff_view=staff_view) for row in rows]
        return {
            'items': [item for item in items if item],
            'is_staff': can_staff,
            'unread_count': unread_count(uid),
        }, None


def get_feedback_messages(
    user_id, thread_id, mark_read=True, limit=100, *,
    get_db_connection: _Connect, role_type_for_user: _RoleType,
    deprecated_public_categories: Container[str], utc_now: _UtcNow,
    sender_profiles_conn: _ReadSenderProfiles, thread_to_dict: _ThreadToDict,
    message_to_dict: _MessageToDict, unread_count: _UnreadCount,
) -> _Result:
    try:
        uid = int(user_id)
        tid = int(thread_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    safe_limit = max(1, min(int(limit or 100), 200))
    with get_db_connection() as conn:
        thread = conn.execute('SELECT * FROM feedback_threads WHERE id = ?', (tid,)).fetchone()
        if thread is None:
            return None, '反馈不存在'
        if str(thread['category'] or '').lower() in deprecated_public_categories:
            return None, '反馈不存在'
        can_staff = role_type_for_user(conn, uid) in {'admin', 'staff'}
        is_owner = int(thread['user_id']) == uid
        if not is_owner and not can_staff:
            return None, '权限不足'
        if mark_read:
            now = utc_now()
            if can_staff and not is_owner:
                conn.execute('UPDATE feedback_threads SET staff_read_at = ? WHERE id = ?', (now, tid))
            elif is_owner:
                conn.execute('UPDATE feedback_threads SET user_read_at = ? WHERE id = ?', (now, tid))
        rows = conn.execute(
            '''
            SELECT * FROM feedback_messages
            WHERE thread_id = ? AND hidden = 0
            ORDER BY id DESC
            LIMIT ?
            ''',
            (tid, safe_limit),
        ).fetchall()
        conn.commit()
        sender_profiles = sender_profiles_conn(
            conn,
            [row['sender_user_id'] for row in rows],
        )
        return {
            'thread': thread_to_dict(conn, thread, viewer_user_id=uid, staff_view=can_staff and not is_owner),
            'messages': [
                message_to_dict(row, sender_profiles=sender_profiles)
                for row in reversed(rows)
            ],
            'is_staff': can_staff,
            'unread_count': unread_count(uid),
        }, None


def send_feedback_message(
    user_id, text, thread_id=None, category='other', title='',
    normalized_message='', risk_level=0, replay_id=None, *,
    get_db_connection: _Connect, user_row_is_deleted: _UserRowIsDeleted,
    role_type_for_user: _RoleType, utc_now: _UtcNow, categories: Container[str],
    deprecated_public_categories: Container[str], read_feedback_messages: _ReadMessages,
) -> _Result:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    message = str(text or '').strip()
    if not message:
        return None, '消息不能为空'
    category_key = str(category or 'other').strip().lower()
    if category_key not in categories:
        category_key = 'other'
    if thread_id in (None, '') and category_key in deprecated_public_categories:
        return None, 'Bug 与建议请到主页“反馈中心”提交'
    saved_thread_id = None
    with get_db_connection() as conn:
        user = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if user is None or user_row_is_deleted(user):
            return None, '请先登录账号'
        role = role_type_for_user(conn, uid)
        can_staff = role in {'admin', 'staff'}
        now = utc_now()
        thread = None
        if thread_id not in (None, ''):
            try:
                tid = int(thread_id)
            except (TypeError, ValueError):
                return None, '反馈不存在'
            thread = conn.execute('SELECT * FROM feedback_threads WHERE id = ?', (tid,)).fetchone()
            if thread is None:
                return None, '反馈不存在'
            if str(thread['category'] or '').lower() in deprecated_public_categories:
                return None, '反馈不存在'
            if int(thread['user_id']) != uid and not can_staff:
                return None, '权限不足'
        if thread is None:
            safe_title = str(title or '').strip()[:80] or message[:40]
            cur = conn.execute(
                '''
                INSERT INTO feedback_threads (
                    user_id, replay_id, category, title, status, created_at, updated_at, user_read_at
                )
                VALUES (?, ?, ?, ?, 'open', ?, ?, ?)
                ''',
                (uid, int(replay_id) if replay_id not in (None, '') else None, category_key, safe_title, now, now, now),
            )
            thread = conn.execute('SELECT * FROM feedback_threads WHERE id = ?', (cur.lastrowid,)).fetchone()
        sender_name = str(user['username'] or '')[:80]
        conn.execute(
            '''
            INSERT INTO feedback_messages (
                thread_id, sender_user_id, sender_name, sender_role, message,
                normalized_message, risk_level, created_at, hidden
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            ''',
            (
                thread['id'], uid, sender_name, role, message,
                str(normalized_message or '')[:1000],
                int(risk_level or 0), now,
            ),
        )
        next_status = 'pending' if can_staff else 'open'
        conn.execute(
            '''
            UPDATE feedback_threads
            SET updated_at = ?, status = ?, user_read_at = CASE WHEN user_id = ? THEN ? ELSE user_read_at END,
                staff_read_at = CASE WHEN user_id <> ? THEN ? ELSE staff_read_at END
            WHERE id = ?
            ''',
            (now, next_status, uid, now, uid, now, thread['id']),
        )
        conn.commit()
        saved_thread_id = int(thread['id'])
    return read_feedback_messages(uid, saved_thread_id, mark_read=False)


def update_feedback_status(
    user_id, thread_id, status, *, get_db_connection: _Connect,
    role_type_for_user: _RoleType, utc_now: _UtcNow, statuses: Container[str],
    deprecated_public_categories: Container[str], read_feedback_messages: _ReadMessages,
) -> _Result:
    try:
        uid = int(user_id)
        tid = int(thread_id)
    except (TypeError, ValueError):
        return None, '参数错误'
    status_key = str(status or '').strip().lower()
    if status_key not in statuses:
        return None, '状态不正确'
    with get_db_connection() as conn:
        if role_type_for_user(conn, uid) not in {'admin', 'staff'}:
            return None, '权限不足'
        row = conn.execute('SELECT * FROM feedback_threads WHERE id = ?', (tid,)).fetchone()
        if row is None or str(row['category'] or '').lower() in deprecated_public_categories:
            return None, '反馈不存在'
        now = utc_now()
        conn.execute(
            'UPDATE feedback_threads SET status = ?, updated_at = ?, closed_at = ? WHERE id = ?',
            (status_key, now, now if status_key == 'closed' else None, tid),
        )
        conn.commit()
        data, error = read_feedback_messages(uid, tid, mark_read=False)
        return data, error
