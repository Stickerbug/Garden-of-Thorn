"""账号/认证/会话/封禁/IP 事件与 remember-token 存储（batch 38 自 db.py 拆出）。

SQL 文本、参数顺序、提交/回滚、返回结构与异常语义与迁移前 db.py 逐字一致。
宿主连接、时钟、行转换、校验/规范化、角色与封禁读取函数全部由调用方以
frozen dataclass 端口注入；本模块只依赖标准库，不 import db/app/gtn 宿主。
"""


import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable


_Connect = Callable[[], sqlite3.Connection]
_HostFn = Callable[..., Any]
_ClockIso = Callable[[], str]
_ClockDt = Callable[[], datetime]


@dataclass(frozen=True)
class UserAccountDependencies:
    get_db_connection: _Connect
    utc_now: _ClockIso
    utc_now_dt: _ClockDt
    utc_iso: _HostFn
    row_to_user: _HostFn
    sanitize_username: _HostFn
    normalize_username_key: _HostFn
    validate_username: _HostFn
    validate_password: _HostFn
    normalize_skin_config: _HostFn
    generate_player_id: _HostFn
    generate_password_hash: _HostFn
    check_password_hash: _HostFn
    format_duration_zh: _HostFn
    ensure_current_gr_season_for_conn: _HostFn
    find_user_row_by_username_key: _HostFn
    ensure_builtin_role_for_row: _HostFn
    clear_expired_user_ban: _HostFn
    get_user_ban_status: _HostFn
    remaining_seconds_until: _HostFn
    dummy_login_password_hash: str
    player_id_re: Any
    remember_token_days: int
    initialize_user_conn: _HostFn
    list_owned_player_skins: _HostFn
    list_owned_eye_shapes: _HostFn
    list_owned_mouth_shapes: _HostFn


def create_user(deps: UserAccountDependencies, username, password):
    name = deps.sanitize_username(username)
    ok, error = deps.validate_username(name)
    if not ok:
        return None, error
    ok, error = deps.validate_password(password)
    if not ok:
        return None, error
    now = deps.utc_now()
    password_hash = deps.generate_password_hash(str(password))
    try:
        with deps.get_db_connection() as conn:
            if deps.find_user_row_by_username_key(conn, name) is not None:
                return None, '用户名已存在'
            existing_ids = [row['player_id'] for row in conn.execute('SELECT player_id FROM users WHERE player_id IS NOT NULL').fetchall()]
            player_id = deps.generate_player_id(existing_ids)
            cur = conn.execute(
                '''
                INSERT INTO users (username, username_lower, password_hash, created_at, player_id)
                VALUES (?, ?, ?, ?, ?)
                ''',
                (name, deps.normalize_username_key(name), password_hash, now, player_id),
            )
            row = conn.execute('SELECT * FROM users WHERE id = ?', (cur.lastrowid,)).fetchone()
            deps.initialize_user_conn(conn, cur.lastrowid, now)
            deps.ensure_builtin_role_for_row(conn, row)
            conn.commit()
            row = conn.execute('SELECT * FROM users WHERE id = ?', (cur.lastrowid,)).fetchone()
            return deps.row_to_user(row), None
    except sqlite3.IntegrityError:
        return None, '用户名已存在'


def verify_user(deps: UserAccountDependencies, username, password):
    name = deps.sanitize_username(username)
    if not name:
        deps.check_password_hash(deps.dummy_login_password_hash, str(password or ''))
        return None, '用户名或密码错误'
    with deps.get_db_connection() as conn:
        row = deps.find_user_row_by_username_key(conn, name)
        password_hash = row['password_hash'] if row is not None else deps.dummy_login_password_hash
        password_ok = deps.check_password_hash(password_hash, str(password or ''))
        if row is None or not password_ok:
            return None, '用户名或密码错误'
        if 'deleted_at' in row.keys() and row['deleted_at']:
            return None, '账号已注销'
        row = deps.clear_expired_user_ban(conn, row)
        ban_status = deps.get_user_ban_status(user_id=row['id'])
        if ban_status.get('banned'):
            reason = ban_status.get('reason') or ''
            remaining = ban_status.get('remaining_seconds')
            if remaining is None:
                suffix = '永久'
            else:
                suffix = f'剩余{deps.format_duration_zh(remaining)}'
            return None, f'账号已被封禁（{suffix}）：{reason}' if reason else f'账号已被封禁（{suffix}）'
        return deps.row_to_user(row), None


def mark_user_last_seen(deps: UserAccountDependencies, user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    with deps.get_db_connection() as conn:
        now = deps.utc_now()
        row = conn.execute('SELECT online_session_started_at FROM users WHERE id = ?', (uid,)).fetchone()
        add_seconds = 0
        if row is not None and row['online_session_started_at']:
            try:
                start = datetime.fromisoformat(str(row['online_session_started_at']).replace('Z', '+00:00'))
                end = datetime.fromisoformat(now.replace('Z', '+00:00'))
                add_seconds = max(0, int((end - start).total_seconds()))
            except Exception:
                add_seconds = 0
        conn.execute(
            '''
            UPDATE users
            SET last_login_at = ?,
                online_seconds = COALESCE(online_seconds, 0) + ?,
                online_session_started_at = NULL
            WHERE id = ?
            ''',
            (now, add_seconds, uid),
        )
        conn.commit()
        return True


def begin_user_online_session(deps: UserAccountDependencies, user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT online_session_started_at FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None or row['online_session_started_at']:
            return bool(row is not None)
        conn.execute(
            '''
            UPDATE users
            SET online_session_started_at = ?
            WHERE id = ? AND online_session_started_at IS NULL
            ''',
            (deps.utc_now(), uid),
        )
        conn.commit()
        return True


def change_user_password(deps: UserAccountDependencies, user_id, old_password, new_password):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    ok, error = deps.validate_password(new_password)
    if not ok:
        return None, error
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return None, '请先登录账号'
        if not deps.check_password_hash(row['password_hash'], str(old_password or '')):
            return None, '原密码错误'
        changed_at = deps.utc_now()
        conn.execute(
            'UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?',
            (deps.generate_password_hash(str(new_password)), changed_at, uid),
        )
        conn.execute('DELETE FROM remember_tokens WHERE user_id = ?', (uid,))
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        return deps.row_to_user(row), None


def change_username(deps: UserAccountDependencies, user_id, new_username):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    name = deps.sanitize_username(new_username)
    ok, error = deps.validate_username(name)
    if not ok:
        return None, error
    now_dt = deps.utc_now_dt()
    now = deps.utc_iso(now_dt)
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None or ('deleted_at' in row.keys() and row['deleted_at']):
            return None, '请先登录账号'
        last_change = row['last_username_change_at'] if 'last_username_change_at' in row.keys() else None
        if last_change:
            try:
                last_dt = datetime.fromisoformat(str(last_change).replace('Z', '+00:00'))
            except Exception:
                last_dt = None
            if last_dt is not None:
                remaining = timedelta(days=14) - (now_dt - last_dt)
                if remaining.total_seconds() > 0:
                    return None, f'用户名每14天只能更改一次，还需等待{deps.format_duration_zh(int(remaining.total_seconds()))}'
        existing = deps.find_user_row_by_username_key(conn, name)
        if existing is not None and int(existing['id']) != uid:
            return None, '用户名已存在'
        conn.execute(
            'UPDATE users SET username = ?, username_lower = ?, last_username_change_at = ? WHERE id = ?',
            (name, deps.normalize_username_key(name), now, uid),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        deps.ensure_builtin_role_for_row(conn, row)
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        return deps.row_to_user(row), None


def soft_delete_user(deps: UserAccountDependencies, user_id, password):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    now = deps.utc_now()
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return None, '请先登录账号'
        if not deps.check_password_hash(row['password_hash'], str(password or '')):
            return None, '当前密码错误'
        if 'deleted_at' in row.keys() and row['deleted_at']:
            return deps.row_to_user(row), None
        conn.execute(
            '''
            UPDATE users
            SET deleted_at = ?, banned = 1, ban_reason = COALESCE(ban_reason, 'account deleted'), banned_at = ?, ban_until = NULL
            WHERE id = ?
            ''',
            (now, now, uid),
        )
        conn.execute('DELETE FROM remember_tokens WHERE user_id = ?', (uid,))
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        return deps.row_to_user(row), None


def update_user_skin(deps: UserAccountDependencies, user_id, skin_config):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    skin = deps.normalize_skin_config(skin_config)
    skin_json = json.dumps(skin, ensure_ascii=False, separators=(',', ':'))
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return None, '请先登录账号'
        if skin['skin_id'] != 'classic':
            if skin['skin_id'] not in deps.list_owned_player_skins(conn, uid):
                return None, '尚未拥有该玩家皮肤'
        if skin['eye_shape'] not in {'oval', 'rectangle', 'diamond', 'hexagon'}:
            if skin['eye_shape'] not in deps.list_owned_eye_shapes(conn, uid):
                return None, '尚未拥有这款眼睛'
        if skin['mouth_shape'] != 'original':
            if skin['mouth_shape'] not in deps.list_owned_mouth_shapes(conn, uid):
                return None, '尚未拥有这款嘴型'
        if str(row['skin_json'] or '') != skin_json:
            conn.execute(
                'UPDATE users SET skin_json = ? WHERE id = ?',
                (skin_json, uid),
            )
            conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        return deps.row_to_user(row), None


def find_user_for_admin(deps: UserAccountDependencies, identifier):
    token = str(identifier or '').strip()
    if not token:
        return None
    with deps.get_db_connection() as conn:
        row = None
        if token.isdigit():
            row = conn.execute('SELECT * FROM users WHERE id = ?', (int(token),)).fetchone()
        if row is None and deps.player_id_re.fullmatch(token.upper()):
            row = conn.execute('SELECT * FROM users WHERE player_id = ?', (token.upper(),)).fetchone()
        if row is None:
            name = deps.sanitize_username(token)
            if name:
                row = deps.find_user_row_by_username_key(conn, name)
        return deps.row_to_user(row)


def admin_change_username(deps: UserAccountDependencies, identifier, new_username):
    user = find_user_for_admin(deps, identifier)
    if not user:
        return None, '账号不存在'
    name = deps.sanitize_username(new_username)
    ok, error = deps.validate_username(name)
    if not ok:
        return None, error
    now = deps.utc_now()
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        if row is None or ('deleted_at' in row.keys() and row['deleted_at']):
            return None, '账号不存在'
        existing = deps.find_user_row_by_username_key(conn, name)
        if existing is not None and int(existing['id']) != int(user['id']):
            return None, '用户名已存在'
        conn.execute(
            'UPDATE users SET username = ?, username_lower = ?, last_username_change_at = ? WHERE id = ?',
            (name, deps.normalize_username_key(name), now, user['id']),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        deps.ensure_builtin_role_for_row(conn, row)
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        return deps.row_to_user(row), None


def admin_change_user_password(deps: UserAccountDependencies, identifier, new_password):
    user = find_user_for_admin(deps, identifier)
    if not user:
        return None, '账号不存在'
    ok, error = deps.validate_password(new_password)
    if not ok:
        return None, error
    with deps.get_db_connection() as conn:
        changed_at = deps.utc_now()
        conn.execute(
            'UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?',
            (deps.generate_password_hash(str(new_password)), changed_at, user['id']),
        )
        conn.execute('DELETE FROM remember_tokens WHERE user_id = ?', (user['id'],))
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        return deps.row_to_user(row), None


def admin_set_user_ban(deps: UserAccountDependencies, identifier, banned=True, reason='', duration_seconds=None):
    user = find_user_for_admin(deps, identifier)
    if not user:
        return None, '账号不存在'
    reason_text = str(reason or '').strip()[:200]
    banned_at = deps.utc_now() if banned else None
    ban_until = None
    if banned and duration_seconds is not None:
        try:
            duration = int(duration_seconds)
        except (TypeError, ValueError):
            duration = 0
        if duration > 0:
            duration = min(duration, 60 * 60 * 24 * 1000)
            ban_until = deps.utc_iso(deps.utc_now_dt() + timedelta(seconds=duration))
    with deps.get_db_connection() as conn:
        conn.execute(
            '''
            UPDATE users
            SET banned = ?, ban_reason = ?, banned_at = ?, ban_until = ?
            WHERE id = ?
            ''',
            (1 if banned else 0, reason_text if banned else None, banned_at, ban_until if banned else None, user['id']),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        return deps.row_to_user(row), None


def admin_restore_deleted_user(deps: UserAccountDependencies, identifier):
    """恢复玩家自行注销的账号：注销是软删除（数据全保留），清掉标记即可。

    只动注销/封禁标记，不改密码——恢复后用原密码登录。
    """
    user = find_user_for_admin(deps, identifier)
    if not user:
        return None, '账号不存在'
    if not user.get('deleted_at') and not user.get('deleted'):
        return None, '该账号未注销，无需恢复'
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        if row is None:
            return None, '账号不存在'
        if 'deleted_at' not in row.keys() or not row['deleted_at']:
            return None, '该账号未注销，无需恢复'
        conn.execute(
            '''
            UPDATE users
            SET deleted_at = NULL, banned = 0, ban_reason = NULL, banned_at = NULL, ban_until = NULL
            WHERE id = ?
            ''',
            (user['id'],),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        return deps.row_to_user(row), None


def update_active_user_ban(deps: UserAccountDependencies, identifier, reason='', duration_seconds=None):
    user = find_user_for_admin(deps, identifier)
    if not user:
        return None, '账号不存在'
    if not bool(user.get('banned')):
        return None, '该账号当前未被封禁'
    reason_text = str(reason or '').strip()[:200]
    ban_until = None
    if duration_seconds is not None:
        try:
            duration = int(duration_seconds)
        except (TypeError, ValueError):
            duration = 0
        if duration > 0:
            duration = min(duration, 60 * 60 * 24 * 1000)
            ban_until = deps.utc_iso(deps.utc_now_dt() + timedelta(seconds=duration))
    with deps.get_db_connection() as conn:
        conn.execute(
            'UPDATE users SET ban_reason = ?, ban_until = ? WHERE id = ? AND banned = 1',
            (reason_text, ban_until, user['id']),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        return deps.row_to_user(row), None


def get_user_by_id(deps: UserAccountDependencies, user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    with deps.get_db_connection() as conn:
        deps.ensure_current_gr_season_for_conn(conn, [uid])
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        row = deps.clear_expired_user_ban(conn, row)
        conn.commit()
        return deps.row_to_user(row)


def get_user_by_id_for_session(deps: UserAccountDependencies, user_id):
    """Read the session identity without turning a request into maintenance.

    Season rollover and expired-ban cleanup remain in ``get_user_by_id`` and
    scheduled/admin flows. Hot authenticated reads only need the current user
    row and must not acquire a write lock merely to validate a cookie.
    """

    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
    user = deps.row_to_user(row)
    if not user or not user.get('banned') or not user.get('ban_until'):
        return user
    remaining = deps.remaining_seconds_until(user.get('ban_until'))
    if remaining is not None and remaining <= 0:
        user.update({
            'banned': False,
            'ban_reason': None,
            'banned_at': None,
            'ban_until': None,
        })
    return user


def get_user_by_username(deps: UserAccountDependencies, username):
    name = deps.sanitize_username(username)
    if not name:
        return None
    with deps.get_db_connection() as conn:
        row = deps.find_user_row_by_username_key(conn, name)
        if row is not None:
            deps.ensure_current_gr_season_for_conn(conn, [row['id']])
            row = conn.execute('SELECT * FROM users WHERE id = ?', (row['id'],)).fetchone()
        row = deps.clear_expired_user_ban(conn, row)
        conn.commit()
        return deps.row_to_user(row)


def _remember_token_hash(deps: UserAccountDependencies, token):
    return hashlib.sha256(str(token or '').encode('utf-8')).hexdigest()


def _split_remember_cookie(deps: UserAccountDependencies, value):
    text = str(value or '').strip()
    if not text or '.' not in text:
        return '', ''
    selector, token = text.split('.', 1)
    return selector.strip(), token.strip()


def create_remember_token(deps: UserAccountDependencies, user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return ''
    selector = secrets.token_urlsafe(18)
    token = secrets.token_urlsafe(32)
    now = deps.utc_now()
    expires_at = deps.utc_iso(deps.utc_now_dt() + timedelta(days=deps.remember_token_days))
    with deps.get_db_connection() as conn:
        row = conn.execute('SELECT id, deleted_at FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return ''
        if 'deleted_at' in row.keys() and row['deleted_at']:
            return ''
        conn.execute(
            '''
            INSERT INTO remember_tokens (selector, user_id, token_hash, created_at, expires_at, last_used_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (selector, uid, _remember_token_hash(deps, token), now, expires_at, now),
        )
        conn.commit()
    return f'{selector}.{token}'


def verify_remember_token(deps: UserAccountDependencies, cookie_value):
    selector, token = _split_remember_cookie(deps, cookie_value)
    if not selector or not token:
        return None
    now = deps.utc_now()
    with deps.get_db_connection() as conn:
        cleanup_cutoff_key = '_last_expired_remember_cleanup'
        last_cleanup = getattr(verify_remember_token, cleanup_cutoff_key, 0.0)
        do_cleanup = time.monotonic() - float(last_cleanup or 0) >= 3600
        if do_cleanup:
            conn.execute('DELETE FROM remember_tokens WHERE expires_at < ?', (now,))
            setattr(verify_remember_token, cleanup_cutoff_key, time.monotonic())
        row = conn.execute(
            '''
            SELECT rt.*, u.*
            FROM remember_tokens rt
            JOIN users u ON u.id = rt.user_id
            WHERE rt.selector = ?
            ''',
            (selector,),
        ).fetchone()
        if row is None or row['token_hash'] != _remember_token_hash(deps, token):
            conn.commit()
            return None
        is_banned = bool(row['banned']) if 'banned' in row.keys() else False
        is_deleted = bool(row['deleted_at']) if 'deleted_at' in row.keys() else False
        if is_banned or is_deleted:
            conn.execute('DELETE FROM remember_tokens WHERE selector = ?', (selector,))
            conn.commit()
            return None
        try:
            last_used = datetime.fromisoformat(str(row['last_used_at'] or '').replace('Z', '+00:00'))
        except Exception:
            last_used = None
        should_touch = last_used is None or (deps.utc_now_dt() - last_used).total_seconds() >= 3600
        if should_touch:
            conn.execute('UPDATE remember_tokens SET last_used_at = ? WHERE selector = ?', (now, selector))
            conn.commit()
        elif do_cleanup:
            conn.commit()
        return deps.row_to_user(row)


def revoke_remember_token(deps: UserAccountDependencies, cookie_value):
    selector, _ = _split_remember_cookie(deps, cookie_value)
    if not selector:
        return False
    with deps.get_db_connection() as conn:
        conn.execute('DELETE FROM remember_tokens WHERE selector = ?', (selector,))
        conn.commit()
    return True
