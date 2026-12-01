"""SQLite friendship and recent-match storage with hooks supplied by the db facade."""

import sqlite3
from collections.abc import Callable, Mapping
from re import Pattern
from typing import Protocol


_Connect = Callable[[], sqlite3.Connection]
_UserId = int | str | None
_Payload = dict[str, object]
_Result = tuple[_Payload | None, str | None]
_Settings = dict[str, bool]
_TitlesByUser = dict[int, list[_Payload]]
_RolesByUser = dict[int, sqlite3.Row]
_UserDeleted = Callable[[sqlite3.Row | None], bool]
_ReadFriends = Callable[[int], _Result]
_ReadRecentMatches = Callable[[sqlite3.Connection, _UserId, str | None, int], list[_Payload]]


class _FindUserByName(Protocol):
    def __call__(
        self, conn: sqlite3.Connection, username: str, /, *, searchable_by_nickname: bool,
    ) -> sqlite3.Row | None: ...


class _ProjectMatch(Protocol):
    def __call__(
        self, row: sqlite3.Row, /, *, perspective_username: str | None,
        perspective_user_id: int | None,
    ) -> _Payload: ...


def is_auto_friend_requester(
    row: sqlite3.Row | None, conn: sqlite3.Connection | None = None, *,
    ensure_builtin_role_for_row: Callable[[sqlite3.Connection, sqlite3.Row], None],
    role_row_to_profile: Callable[[sqlite3.Row, sqlite3.Row | None], _Payload | None],
    user_role_can_direct_friend: Callable[[sqlite3.Row], bool],
) -> bool:
    if row is None:
        return False
    if conn is not None:
        ensure_builtin_role_for_row(conn, row)
        role_row = conn.execute('SELECT * FROM user_roles WHERE user_id = ?', (row['id'],)).fetchone()
        profile = role_row_to_profile(row, role_row)
        return bool(profile and profile.get('can_direct_friend'))
    return user_role_can_direct_friend(row)


def mark_friend_notifications_read(
    conn: sqlite3.Connection, user_id: int, *, utc_now: Callable[[], str],
) -> None:
    now = utc_now()
    conn.execute(
        '''
        UPDATE friendships
        SET addressee_read_at = COALESCE(addressee_read_at, ?)
        WHERE addressee_id = ?
          AND addressee_read_at IS NULL
          AND (status = ? OR notice_type = ?)
        ''',
        (now, user_id, 'pending', 'auto_add'),
    )
    conn.execute(
        '''
        UPDATE friendships
        SET requester_read_at = COALESCE(requester_read_at, ?)
        WHERE requester_id = ?
          AND requester_read_at IS NULL
          AND status = ?
        ''',
        (now, user_id, 'accepted'),
    )


def friend_unread_count(conn: sqlite3.Connection, user_id: int) -> int:
    row = conn.execute(
        '''
        SELECT
            SUM(
                CASE
                    WHEN f.addressee_id = ?
                     AND f.addressee_read_at IS NULL
                     AND (f.status = ? OR f.notice_type = ?)
                    THEN 1 ELSE 0
                END
            )
            +
            SUM(
                CASE
                    WHEN f.requester_id = ?
                     AND f.requester_read_at IS NULL
                     AND f.status = ?
                    THEN 1 ELSE 0
                END
            ) AS count
        FROM friendships f
        JOIN users requester ON requester.id = f.requester_id
        JOIN users addressee ON addressee.id = f.addressee_id
        WHERE (f.requester_id = ? OR f.addressee_id = ?)
          AND requester.deleted_at IS NULL
          AND addressee.deleted_at IS NULL
        ''',
        (user_id, 'pending', 'auto_add', user_id, 'accepted', user_id, user_id),
    ).fetchone()
    return int(row['count'] or 0) if row else 0


def recent_matches_for_user(
    conn: sqlite3.Connection, user_id: _UserId, username: str | None = '', limit: int | None = 5, *,
    row_to_match_summary: _ProjectMatch,
) -> list[_Payload]:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        uid = None
    safe_limit = max(1, min(int(limit or 5), 20))
    rows = []
    if uid is not None:
        # 走 match_participants 索引（见 init_db / save_match_summary）。
        # 旧实现是"扫最近 40 场再逐条 JSON 解析"，好友不在最近 40 场时还会
        # 退化成 player_names_json 的整表 LIKE —— 每个好友一次全表扫描。
        # 按参与索引的 match_id 排序，取够 LIMIT 后即可停止读取。
        rows = conn.execute(
            '''
            SELECT m.* FROM matches m
            JOIN match_participants p ON p.match_id = m.id
            WHERE p.user_id = ?
            ORDER BY p.match_id DESC
            LIMIT ?
            ''',
            (uid, safe_limit),
        ).fetchall()
    if not rows and uid is None and username:
        # 只有"按用户名查"的老路径保留整表搜索（没有用户 id 可索引）；
        # list_friends 这类热路径一律走上面的索引查询。
        pattern = f'%"{username}"%'
        rows = conn.execute(
            '''
            SELECT * FROM matches
            WHERE player_names_json LIKE ?
            ORDER BY id DESC
            LIMIT ?
            ''',
            (pattern, safe_limit),
        ).fetchall()
    return [row_to_match_summary(row, perspective_username=username, perspective_user_id=uid) for row in rows]


def get_user_social_settings(
    user_id: _UserId, *, get_user_by_id: Callable[[_UserId], _Payload | None],
) -> _Settings | None:
    user = get_user_by_id(user_id)
    if not user:
        return None
    return {
        'accept_friend_requests': bool(user.get('accept_friend_requests')),
        'accept_game_invites': bool(user.get('accept_game_invites', True)),
        'searchable_by_nickname': bool(user.get('searchable_by_nickname')),
        'searchable_by_player_id': bool(user.get('searchable_by_player_id')),
        'allow_guest_spectators': bool(user.get('allow_guest_spectators')),
    }


def update_user_social_settings(
    user_id: _UserId, settings: Mapping[str, object] | None, *,
    get_db_connection: _Connect, get_user_social_settings: Callable[[int], _Settings | None],
) -> tuple[_Settings | None, str | None]:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    allowed = {
        'accept_friend_requests',
        'accept_game_invites',
        'searchable_by_nickname',
        'searchable_by_player_id',
        'allow_guest_spectators',
    }
    updates = []
    params = []
    for key in allowed:
        if key in (settings or {}):
            updates.append(f'{key} = ?')
            params.append(1 if bool(settings.get(key)) else 0)
    if not updates:
        return get_user_social_settings(uid), None
    params.append(uid)
    with get_db_connection() as conn:
        row = conn.execute('SELECT id FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return None, '请先登录账号'
        conn.execute(f'UPDATE users SET {", ".join(updates)} WHERE id = ?', params)
        conn.commit()
    return get_user_social_settings(uid), None


def find_social_target(
    conn: sqlite3.Connection, identifier: object, *, player_id_re: Pattern[str],
    sanitize_username: Callable[[object], str], find_user_row_by_username_key: _FindUserByName,
    user_row_is_deleted: _UserDeleted,
) -> sqlite3.Row | None:
    token = str(identifier or '').strip()
    if not token:
        return None
    player_id = token.upper()
    if player_id_re.fullmatch(player_id):
        row = conn.execute(
            'SELECT * FROM users WHERE player_id = ? AND searchable_by_player_id = 1 AND deleted_at IS NULL',
            (player_id,),
        ).fetchone()
        if row is not None:
            return row
    name = sanitize_username(token)
    if name:
        row = find_user_row_by_username_key(conn, name, searchable_by_nickname=True)
        return None if user_row_is_deleted(row) else row
    return None


def list_friends(
    user_id: _UserId, mark_read: bool = False, *, get_db_connection: _Connect,
    perf_counter: Callable[[], float], db_slow_log: Callable[[str, float, str], None],
    user_row_is_deleted: _UserDeleted,
    equipped_titles_by_user: Callable[[sqlite3.Connection, list[int]], _TitlesByUser],
    friend_unread_count: Callable[[sqlite3.Connection, int], int],
    public_social_user: Callable[[sqlite3.Row, sqlite3.Connection, _TitlesByUser, _RolesByUser], _Payload | None],
    basic_social_user: Callable[[sqlite3.Row, sqlite3.Connection, _TitlesByUser], _Payload | None],
    recent_matches_for_user: _ReadRecentMatches,
) -> _Result:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    with get_db_connection() as conn:
        started = perf_counter()
        self_row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if self_row is None or user_row_is_deleted(self_row):
            return None, '请先登录账号'
        rows = conn.execute(
            '''
            SELECT f.*
            FROM friendships f
            WHERE f.requester_id = ? OR f.addressee_id = ?
            ORDER BY f.updated_at DESC, f.id DESC
            ''',
            (uid, uid),
        ).fetchall()
        other_ids = list(dict.fromkeys(
            int(row['addressee_id'] if row['requester_id'] == uid else row['requester_id'])
            for row in rows
        ))
        titles_by_user = equipped_titles_by_user(conn, other_ids)
        role_by_user = {}
        if other_ids:
            placeholders = ','.join('?' for _ in other_ids)
            role_rows = conn.execute(
                f'SELECT * FROM user_roles WHERE user_id IN ({placeholders})',
                other_ids,
            ).fetchall()
            role_by_user = {int(role_row['user_id']): role_row for role_row in role_rows}
        unread_count = friend_unread_count(conn, uid)
        friends = []
        incoming = []
        outgoing = []
        for row in rows:
            other_id = row['addressee_id'] if row['requester_id'] == uid else row['requester_id']
            other = conn.execute('SELECT * FROM users WHERE id = ?', (other_id,)).fetchone()
            if other is None or user_row_is_deleted(other):
                continue
            addressee_unread = (
                row['addressee_id'] == uid
                and not (row['addressee_read_at'] if 'addressee_read_at' in row.keys() else None)
            )
            requester_unread = (
                row['requester_id'] == uid
                and row['status'] == 'accepted'
                and not (row['requester_read_at'] if 'requester_read_at' in row.keys() else None)
            )
            item = {
                'request_id': row['id'],
                'status': row['status'],
                'notice_type': row['notice_type'] if 'notice_type' in row.keys() else 'request',
                'is_unread': addressee_unread or requester_unread,
                'direction': 'incoming' if row['addressee_id'] == uid else 'outgoing',
                'user': (
                    public_social_user(other, conn, titles_by_user, role_by_user)
                    if row['status'] == 'accepted'
                    else basic_social_user(other, conn, titles_by_user)
                ),
                'matches': recent_matches_for_user(conn, other['id'], other['username'], 5) if row['status'] == 'accepted' else [],
                'created_at': row['created_at'],
                'updated_at': row['updated_at'],
                'expires_at': row['expires_at'] if 'expires_at' in row.keys() else None,
            }
            if row['status'] == 'accepted':
                friends.append(item)
                if item['notice_type'] == 'auto_add' and addressee_unread:
                    incoming.append({**item, 'status': 'notice'})
                elif requester_unread:
                    incoming.append({**item, 'status': 'notice', 'notice_type': 'accepted'})
            elif row['status'] == 'pending' and row['addressee_id'] == uid:
                incoming.append(item)
            elif row['status'] == 'pending':
                outgoing.append(item)
        result = {
            'settings': {
                'accept_friend_requests': bool(self_row['accept_friend_requests']),
                'accept_game_invites': bool(self_row['accept_game_invites']) if 'accept_game_invites' in self_row.keys() else True,
                'searchable_by_nickname': bool(self_row['searchable_by_nickname']),
                'searchable_by_player_id': bool(self_row['searchable_by_player_id']),
                'allow_guest_spectators': bool(self_row['allow_guest_spectators']) if 'allow_guest_spectators' in self_row.keys() else False,
            },
            'friends': friends,
            'incoming': incoming,
            'outgoing': outgoing,
            'unread_count': unread_count,
        }
        db_slow_log('social', (perf_counter() - started) * 1000, 'friend_list')
        return result, None


def add_friend_request(
    user_id: _UserId, identifier: object, *, get_db_connection: _Connect, utc_now: Callable[[], str],
    user_row_is_deleted: _UserDeleted,
    find_social_target: Callable[[sqlite3.Connection, object], sqlite3.Row | None],
    is_auto_friend_requester: Callable[[sqlite3.Row, sqlite3.Connection], bool],
    friend_request_expires_at: Callable[[], str], list_friends: _ReadFriends,
) -> _Result:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    now = utc_now()
    return_friend_list = False
    notify_user_ids = []
    with get_db_connection() as conn:
        requester = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if requester is None or user_row_is_deleted(requester):
            return None, '请先登录账号'
        target = find_social_target(conn, identifier)
        if target is None:
            return None, '账号不存在'
        if user_row_is_deleted(target):
            return None, '账号不存在'
        if int(target['id']) == uid:
            return None, '不能添加自己为好友'
        target_id = int(target['id'])
        auto_add = is_auto_friend_requester(requester, conn)
        if not auto_add and not bool(target['accept_friend_requests']):
            return None, '对方暂不接受好友请求'
        existing = conn.execute(
            '''
            SELECT * FROM friendships
            WHERE (requester_id = ? AND addressee_id = ?)
               OR (requester_id = ? AND addressee_id = ?)
            ORDER BY id DESC
            LIMIT 1
            ''',
            (uid, target['id'], target['id'], uid),
        ).fetchone()
        if existing is not None:
            if existing['status'] == 'accepted':
                return_friend_list = True
            elif existing['status'] == 'pending' and existing['addressee_id'] == uid:
                conn.execute(
                    '''
                    UPDATE friendships
                    SET status = ?, updated_at = ?,
                        addressee_read_at = COALESCE(addressee_read_at, ?),
                        requester_read_at = NULL
                    WHERE id = ?
                    ''',
                    ('accepted', now, now, existing['id']),
                )
                conn.commit()
                return_friend_list = True
                notify_user_ids.extend((uid, int(existing['requester_id'])))
            elif auto_add:
                conn.execute(
                    '''
                    UPDATE friendships
                    SET status = ?, updated_at = ?, notice_type = ?, expires_at = NULL,
                        addressee_read_at = NULL, requester_read_at = ?
                    WHERE id = ?
                    ''',
                    ('accepted', now, 'auto_add', now, existing['id']),
                )
                conn.commit()
                return_friend_list = True
                notify_user_ids.extend((uid, target_id))
            else:
                return_friend_list = True
        else:
            status = 'accepted' if auto_add else 'pending'
            notice_type = 'auto_add' if auto_add else 'request'
            expires_at = None if auto_add else friend_request_expires_at()
            conn.execute(
                '''
                INSERT INTO friendships (
                    requester_id, addressee_id, status, created_at, updated_at,
                    expires_at, addressee_read_at, requester_read_at, notice_type
                )
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
                ''',
                (uid, target_id, status, now, now, expires_at, now if auto_add else None, notice_type),
            )
            conn.commit()
            return_friend_list = True
            notify_user_ids.extend((uid, target_id))
    if return_friend_list:
        result = list_friends(uid)[0] or {}
        result['_notify_user_ids'] = list(dict.fromkeys(notify_user_ids))
        return result, None
    return None, '添加好友失败'


def respond_friend_request(
    user_id: _UserId, request_id: _UserId, action: object, *, get_db_connection: _Connect,
    utc_now: Callable[[], str], list_friends: _ReadFriends,
) -> _Result:
    try:
        uid = int(user_id)
        rid = int(request_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    action_text = str(action or '').lower()
    now = utc_now()
    notify_user_ids = [uid]
    with get_db_connection() as conn:
        row = conn.execute(
            'SELECT * FROM friendships WHERE id = ? AND addressee_id = ? AND status = ?',
            (rid, uid, 'pending'),
        ).fetchone()
        if row is None:
            return None, '好友请求不存在'
        requester_id = int(row['requester_id'])
        notify_user_ids.append(requester_id)
        if action_text == 'ignore':
            conn.execute(
                'UPDATE friendships SET addressee_read_at = COALESCE(addressee_read_at, ?), updated_at = ? WHERE id = ?',
                (now, now, rid),
            )
        elif action_text == 'accept':
            conn.execute(
                '''
                UPDATE friendships
                SET status = ?, updated_at = ?,
                    addressee_read_at = COALESCE(addressee_read_at, ?),
                    requester_read_at = NULL
                WHERE id = ?
                ''',
                ('accepted', now, now, rid),
            )
        else:
            conn.execute('DELETE FROM friendships WHERE id = ?', (rid,))
        conn.commit()
    result = list_friends(uid)[0] or {}
    result['_notify_user_ids'] = list(dict.fromkeys(notify_user_ids))
    return result, None


def remove_friend(
    user_id: _UserId, friend_user_id: _UserId, *,
    get_db_connection: _Connect, list_friends: _ReadFriends,
) -> _Result:
    try:
        uid = int(user_id)
        fid = int(friend_user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    with get_db_connection() as conn:
        conn.execute(
            '''
            DELETE FROM friendships
            WHERE status = ? AND (
                (requester_id = ? AND addressee_id = ?)
                OR (requester_id = ? AND addressee_id = ?)
            )
            ''',
            ('accepted', uid, fid, fid, uid),
        )
        conn.commit()
    result = list_friends(uid)[0] or {}
    result['_notify_user_ids'] = list(dict.fromkeys((uid, fid)))
    return result, None


def friendship_status(conn: sqlite3.Connection, user_a: int, user_b: int) -> str:
    row = conn.execute(
        '''
        SELECT * FROM friendships
        WHERE ((requester_id = ? AND addressee_id = ?)
            OR (requester_id = ? AND addressee_id = ?))
        ORDER BY id DESC
        LIMIT 1
        ''',
        (user_a, user_b, user_b, user_a),
    ).fetchone()
    return row['status'] if row is not None else ''
