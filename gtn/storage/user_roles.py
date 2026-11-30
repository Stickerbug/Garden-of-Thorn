"""SQLite user-role reads and writes, with host hooks supplied by the DB facade."""

import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, TypedDict


_Row = sqlite3.Row | Mapping[str, Any]
_Payload = dict[str, Any]
_RoleAssignment = tuple[_Payload | None, _Payload | None, str | None]


class _TitleIdentity(TypedDict):
    equipped_titles: list[_Payload]
    name_style: _Payload | None
    name_color: str | None


@dataclass(frozen=True)
class UserRoleDependencies:
    get_db_connection: Callable[[], sqlite3.Connection]
    find_user_row_by_username_key: Callable[[sqlite3.Connection, str], sqlite3.Row | None]
    ensure_builtin_role_for_row: Callable[[sqlite3.Connection, sqlite3.Row], None]
    seed_builtin_user_roles: Callable[[sqlite3.Connection], None]
    title_identity_fields_conn: Callable[[sqlite3.Connection, int], _TitleIdentity]
    role_row_to_profile: Callable[
        [_Row | None, _Row | None, Iterable[_Payload] | None, _Payload | None], _Payload | None
    ]
    name_style_fallback_color: Callable[[object], str | None]
    role_defaults: Callable[[object], _Payload]
    normalize_role_color: Callable[[object, str], str]
    normalize_role_type: Callable[[object], str]
    sanitize_username: Callable[[object], str]
    normalize_username_key: Callable[[object], str]
    find_user_for_admin: Callable[[object], _Payload | None]
    utc_now: Callable[[], str]
    row_to_user: Callable[[sqlite3.Row | None], _Payload | None]
    admin_set_user_role: Callable[[object, object], _RoleAssignment]


def _role_row_to_profile(
    deps: UserRoleDependencies,
    user_row: _Row | None,
    role_row: _Row | None,
    equipped_titles: Iterable[_Payload] | None = None,
    name_style: _Payload | None = None,
) -> _Payload | None:
    if user_row is None:
        return None
    titles = list(equipped_titles or [])
    if role_row is None and not titles and not name_style:
        return None
    if role_row is None:
        return {
            'user_id': user_row['id'],
            'display_name': user_row['username'],
            'role_type': 'none',
            'special_role': '',
            'special_role_label': '',
            'special_role_color': '',
            'special_role_sort': 99,
            'is_admin_player': False,
            'can_direct_friend': False,
            'chat_exempt': False,
            'equipped_titles': titles,
            'name_style': name_style,
            'name_color': deps.name_style_fallback_color(name_style),
        }
    role_type = str(role_row['role_type'] or '').strip().lower()
    if role_type == 'none' or not bool(role_row['visible']):
        if not titles and not name_style:
            return None
        return deps.role_row_to_profile(user_row, None, titles, name_style)
    defaults = deps.role_defaults(role_type)
    role_key = str(defaults.get('role_key') or role_type).strip()
    color = deps.normalize_role_color(defaults.get('color'), 'neutral')
    is_admin = role_type == 'admin'
    return {
        'user_id': user_row['id'],
        'display_name': user_row['username'],
        'role_type': role_type,
        'special_role': role_key or role_type,
        'special_role_label': '',
        'special_role_color': color,
        'special_role_sort': int(defaults.get('sort_order', 99)),
        'is_admin_player': is_admin,
        'can_direct_friend': bool(defaults.get('can_direct_friend')),
        'chat_exempt': bool(defaults.get('chat_exempt')),
        'equipped_titles': titles,
        'name_style': name_style,
        'name_color': deps.name_style_fallback_color(name_style),
    }


def get_user_role_profile(deps: UserRoleDependencies, identifier: object) -> _Payload | None:
    token = str(identifier or '').strip()
    if not token:
        return None
    with deps.get_db_connection() as conn:
        user_row = None
        if isinstance(identifier, int) or token.isdigit():
            user_row = conn.execute('SELECT * FROM users WHERE id = ?', (int(token),)).fetchone()
        if user_row is None:
            user_row = deps.find_user_row_by_username_key(conn, token)
        if user_row is None:
            return None
        deps.ensure_builtin_role_for_row(conn, user_row)
        role_row = conn.execute('SELECT * FROM user_roles WHERE user_id = ?', (user_row['id'],)).fetchone()
        conn.commit()
        identity = deps.title_identity_fields_conn(conn, user_row['id'])
        return deps.role_row_to_profile(
            user_row, role_row, identity['equipped_titles'], identity.get('name_style')
        )


def user_role_can_direct_friend(deps: UserRoleDependencies, user_row_or_id: sqlite3.Row | int | str) -> bool:
    with deps.get_db_connection() as conn:
        if isinstance(user_row_or_id, sqlite3.Row):
            user_row = user_row_or_id
        else:
            try:
                uid = int(user_row_or_id)
            except (TypeError, ValueError):
                return False
            user_row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if user_row is None:
            return False
        deps.ensure_builtin_role_for_row(conn, user_row)
        role_row = conn.execute('SELECT * FROM user_roles WHERE user_id = ?', (user_row['id'],)).fetchone()
        conn.commit()
        identity = deps.title_identity_fields_conn(conn, user_row['id'])
        profile = deps.role_row_to_profile(
            user_row, role_row, identity['equipped_titles'], identity.get('name_style')
        )
        return bool(profile and profile.get('can_direct_friend'))


def list_user_roles(deps: UserRoleDependencies, query: object = '', limit: int | str = 100) -> list[_Payload]:
    try:
        safe_limit = max(1, min(int(limit), 300))
    except (TypeError, ValueError):
        safe_limit = 100
    name = deps.sanitize_username(query)
    where = 'WHERE r.role_type <> ?'
    params = ['none']
    if name:
        where += ' AND (u.username_lower LIKE ? OR u.player_id LIKE ? OR r.role_type LIKE ?)'
        params.extend([f'%{name.lower()}%', f'%{str(query or "").strip().upper()}%', f'%{name.lower()}%'])
    with deps.get_db_connection() as conn:
        deps.seed_builtin_user_roles(conn)
        conn.commit()
        rows = conn.execute(
            f'''
            SELECT u.*, r.role_type, r.visible
            FROM user_roles r
            JOIN users u ON u.id = r.user_id
            {where}
            ORDER BY r.sort_order ASC, u.username_lower ASC
            LIMIT ?
            ''',
            params + [safe_limit],
        ).fetchall()
        result = []
        for row in rows:
            if not bool(row['visible']):
                continue
            result.append({
                'user_id': row['id'],
                'username': row['username'],
                'player_id': row['player_id'],
                'role_type': row['role_type'],
                'can_direct_friend': bool(deps.role_defaults(row['role_type']).get('can_direct_friend')),
                'chat_exempt': bool(deps.role_defaults(row['role_type']).get('chat_exempt')),
            })
        return result


def admin_set_user_role(deps: UserRoleDependencies, identifier: object, role_type: object) -> _RoleAssignment:
    user = deps.find_user_for_admin(identifier)
    if not user:
        return None, None, '账号不存在'
    normalized_type = deps.normalize_role_type(role_type)
    if not normalized_type:
        return None, None, '身份类型必须是 admin/staff/tester/contributor/sponsor/none'
    user_key = deps.normalize_username_key(user['username'])
    # 2026-10-25：解除管理员身份的账号白名单限制（ADMIN_ROLE_USERNAME_KEYS
    # 仅保留给历史数据校验用）——任意账号可被授予管理员。
    if user_key == 'stickerbug' and normalized_type != 'admin':
        return None, None, 'Stickerbug 必须保持管理员身份'
    defaults = deps.role_defaults(normalized_type)
    role_key_text = str(defaults.get('role_key') or normalized_type).strip()[:40]
    color_text = deps.normalize_role_color(defaults.get('color'), 'neutral')
    order_value = int(defaults.get('sort_order', 99))
    direct = bool(defaults.get('can_direct_friend'))
    chat = bool(defaults.get('chat_exempt'))
    now = deps.utc_now()
    with deps.get_db_connection() as conn:
        conn.execute(
            '''
            INSERT INTO user_roles (
                user_id, role_type, role_key, title, color, sort_order,
                can_direct_friend, chat_exempt, visible, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                role_type = excluded.role_type,
                role_key = excluded.role_key,
                title = excluded.title,
                color = excluded.color,
                sort_order = excluded.sort_order,
                can_direct_friend = excluded.can_direct_friend,
                chat_exempt = excluded.chat_exempt,
                visible = excluded.visible,
                updated_at = excluded.updated_at
            ''',
            (
                user['id'],
                normalized_type,
                role_key_text,
                # 默认称号来自角色默认值（如测试人员），管理员可另行覆盖。
                str(defaults.get('title') or ''),
                color_text,
                order_value,
                1 if direct else 0,
                1 if chat else 0,
                1 if normalized_type != 'none' else 0,
                now,
                now,
            ),
        )
        user_row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        role_row = conn.execute('SELECT * FROM user_roles WHERE user_id = ?', (user['id'],)).fetchone()
        conn.commit()
        identity = deps.title_identity_fields_conn(conn, user['id'])
        return deps.row_to_user(user_row), deps.role_row_to_profile(
            user_row, role_row, identity['equipped_titles'], identity.get('name_style')
        ), None


def admin_clear_user_role(deps: UserRoleDependencies, identifier: object) -> tuple[_Payload | None, str | None]:
    user = deps.find_user_for_admin(identifier)
    if not user:
        return None, '账号不存在'
    if deps.normalize_username_key(user['username']) == 'stickerbug':
        return None, '不能清除 Stickerbug 的管理员身份'
    _, _, error = deps.admin_set_user_role(user['id'], 'none')
    if error:
        return None, error
    return user, None
