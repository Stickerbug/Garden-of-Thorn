"""SQLite-backed social identity projections with caller-supplied account and title ports."""

from collections.abc import Callable, Iterable, Mapping
from sqlite3 import Connection, Row
from typing import Any, TypedDict


_Payload = dict[str, Any]
_Row = Row | Mapping[str, Any]
_TitlesByUser = Mapping[int, Iterable[_Payload] | None]
_RolesByUser = Mapping[int, _Row | None]


class _TitleIdentity(TypedDict):
    equipped_titles: list[_Payload]
    name_style: _Payload | None
    name_color: str | None


class _BasicSocialUser(_TitleIdentity):
    id: int
    username: str
    player_id: str | None


class _PublicSocialUser(_BasicSocialUser):
    created_at: str | None
    last_login_at: str | None
    games_played: int
    wins: int
    losses: int
    draws: int
    win_rate: float
    role: _Payload | None


class _SenderProfile(_TitleIdentity):
    sender_name: str
    sender_role: str


_RowToUser = Callable[[_Row | None], _Payload | None]
_TitleIdentityFor = Callable[[Connection, int], _TitleIdentity]
_TitleMapProjection = Callable[[Any, _TitlesByUser | None], _TitleIdentity]
_NameStyleFor = Callable[[Connection, int], _Payload | None]
_NameColorFor = Callable[[_Payload | None], str | None]
_RoleProjection = Callable[[_Payload, _Row | None, list[_Payload], _Payload | None], _Payload | None]
_RoleLookup = Callable[[int], _Payload | None]
_EquippedTitlesFor = Callable[[Connection, list[int]], Mapping[int, list[_Payload]]]


def account_win_rate(games_played: Any, wins: Any) -> float:
    games = int(games_played or 0)
    won = int(wins or 0)
    return round(won / games * 100, 1) if games else 0.0


def public_account_fields(row: Row | None) -> _Payload | None:
    """Read the account fields used by an accepted friend's public profile."""
    if row is None:
        return None
    return {
        'id': row['id'],
        'username': row['username'],
        'player_id': row['player_id'] if 'player_id' in row.keys() else None,
        'created_at': row['created_at'],
        'last_login_at': row['last_login_at'],
        'games_played': row['games_played'],
        'wins': row['wins'],
        'losses': row['losses'],
        'draws': row['draws'],
        'win_rate': account_win_rate(row['games_played'], row['wins']),
    }


def identity_from_title_map(user_id: Any, titles_by_user: _TitlesByUser | None) -> _TitleIdentity:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return {'equipped_titles': [], 'name_style': None, 'name_color': None}
    titles = list((titles_by_user or {}).get(uid) or [])
    return {
        'equipped_titles': titles,
        'name_style': None,
        'name_color': None,
    }


def public_social_user(
    row: _Row | None,
    conn: Connection | None = None,
    titles_by_user: _TitlesByUser | None = None,
    role_by_user: _RolesByUser | None = None,
    *,
    row_to_admin_user: _RowToUser,
    identity_from_title_map: _TitleMapProjection,
    title_identity_fields_conn: _TitleIdentityFor,
    title_name_style_conn: _NameStyleFor,
    name_style_fallback_color: _NameColorFor,
    role_row_to_profile: _RoleProjection,
    get_user_role_profile: _RoleLookup,
) -> _PublicSocialUser | None:
    user = row_to_admin_user(row)
    if not user:
        return None
    if conn is not None:
        identity = (
            identity_from_title_map(user['id'], titles_by_user)
            if titles_by_user is not None
            else title_identity_fields_conn(conn, user['id'])
        )
        if titles_by_user is not None:
            identity['name_style'] = title_name_style_conn(conn, user['id'])
            identity['name_color'] = name_style_fallback_color(identity['name_style'])
        role_row = (
            (role_by_user or {}).get(int(user['id']))
            if role_by_user is not None
            else conn.execute('SELECT * FROM user_roles WHERE user_id = ?', (user['id'],)).fetchone()
        )
        role_profile = role_row_to_profile(
            user, role_row, identity['equipped_titles'], identity.get('name_style')
        )
    else:
        role_profile = get_user_role_profile(user['id'])
        identity = {
            'equipped_titles': list((role_profile or {}).get('equipped_titles') or []),
            'name_style': (role_profile or {}).get('name_style'),
            'name_color': (role_profile or {}).get('name_color'),
        }
    return {
        'id': user['id'],
        'username': user['username'],
        'player_id': user.get('player_id'),
        'created_at': user.get('created_at'),
        'last_login_at': user.get('last_login_at'),
        'games_played': user.get('games_played') or 0,
        'wins': user.get('wins') or 0,
        'losses': user.get('losses') or 0,
        'draws': user.get('draws') or 0,
        'win_rate': user.get('win_rate') or 0.0,
        'role': role_profile,
        **identity,
    }


def basic_social_user(
    row: _Row | None,
    conn: Connection | None = None,
    titles_by_user: _TitlesByUser | None = None,
    *,
    row_to_user: _RowToUser,
    identity_from_title_map: _TitleMapProjection,
    title_identity_fields_conn: _TitleIdentityFor,
    title_name_style_conn: _NameStyleFor,
    name_style_fallback_color: _NameColorFor,
    get_user_role_profile: _RoleLookup,
) -> _BasicSocialUser | None:
    user = row_to_user(row)
    if not user:
        return None
    if conn is not None:
        identity = (
            identity_from_title_map(user['id'], titles_by_user)
            if titles_by_user is not None
            else title_identity_fields_conn(conn, user['id'])
        )
        if titles_by_user is not None:
            identity['name_style'] = title_name_style_conn(conn, user['id'])
            identity['name_color'] = name_style_fallback_color(identity['name_style'])
    else:
        profile = get_user_role_profile(user['id']) or {}
        identity = {
            'equipped_titles': list(profile.get('equipped_titles') or []),
            'name_style': profile.get('name_style'),
            'name_color': profile.get('name_color'),
        }
    return {
        'id': user['id'],
        'username': user['username'],
        'player_id': user.get('player_id'),
        **identity,
    }


def user_row_is_deleted(row: _Row | None) -> bool:
    if row is None:
        return True
    try:
        return bool(row['deleted_at']) if 'deleted_at' in row.keys() else False
    except Exception:
        return False


def message_sender_profiles_conn(
    conn: Connection,
    user_ids: Iterable[Any] | None,
    *,
    equipped_titles_by_user_conn: _EquippedTitlesFor,
    title_name_style_conn: _NameStyleFor,
    name_style_fallback_color: _NameColorFor,
    is_known_role: Callable[[str], bool],
) -> dict[int, _SenderProfile]:
    normalized_ids = []
    for value in user_ids or []:
        try:
            uid = int(value)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in normalized_ids:
            normalized_ids.append(uid)
    if not normalized_ids:
        return {}
    placeholders = ','.join('?' for _ in normalized_ids)
    rows = conn.execute(
        f'''
        SELECT u.id, u.username, r.role_type, r.visible
        FROM users u
        LEFT JOIN user_roles r ON r.user_id = u.id
        WHERE u.id IN ({placeholders})
        ''',
        normalized_ids,
    ).fetchall()
    titles_by_user = equipped_titles_by_user_conn(conn, normalized_ids)
    result = {}
    for row in rows:
        uid = int(row['id'])
        titles = titles_by_user.get(uid, [])
        name_style = title_name_style_conn(conn, uid)
        role = str(row['role_type'] or 'none').strip().lower()
        if not bool(row['visible']) or not is_known_role(role):
            role = 'none'
        result[uid] = {
            'sender_name': str(row['username'] or ''),
            'sender_role': role,
            'equipped_titles': titles,
            'name_style': name_style,
            'name_color': name_style_fallback_color(name_style),
        }
    return result
