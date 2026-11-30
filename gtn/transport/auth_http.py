"""Account authentication HTTP routes, installed at their legacy host slots.

Database availability, account sessions, remember cookies, login rate limits,
the online-player cache and lobby lock all belong to the host composition
root; they are injected through the frozen dataclasses below and resolved at
request time, so these handlers never import the host application module.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, request, session
from flask.typing import ResponseReturnValue


_User = dict[str, Any]
_UserResult = tuple[_User | None, str | None]
_BanStatus = dict[str, Any]


@dataclass(frozen=True)
class AuthHttpPorts:
    """Host dependencies for the seven account-mutation auth routes."""

    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    client_ip: Callable[[], str]
    rate_limiter: Callable[..., bool]
    rate_limit_response: Callable[..., ResponseReturnValue]
    record_suspicious_event: Callable[..., None]
    admin_event: Callable[..., None]
    count_ip_newbie_accounts: Callable[[str], tuple[int, Any]]
    create_user: Callable[[str, str], _UserResult]
    verify_user: Callable[[str, str], _UserResult]
    normalize_username_key: Callable[[str], str]
    should_rate_limit_auth_login: Callable[[str], bool]
    record_auth_login_failure: Callable[[str], None]
    clear_auth_login_failures: Callable[[str], None]
    get_user_ban_status: Callable[..., _BanStatus]
    ban_error_payload: Callable[..., _BanStatus]
    begin_user_online_session: Callable[[Any], None]
    record_user_ip_event: Callable[..., None]
    get_user_by_id: Callable[[Any], _User | None]
    set_account_session: Callable[[_User], None]
    current_account_user: Callable[..., _User | None]
    clear_account_session: Callable[[], None]
    prepare_account_identity: Callable[[_User, str], None]
    auth_user_payload: Callable[[_User], _User]
    attach_remember_cookie: Callable[..., ResponseReturnValue]
    clear_remember_cookie: Callable[..., ResponseReturnValue]
    disconnect_account_sockets: Callable[..., int]
    change_user_password: Callable[..., _UserResult]
    change_username: Callable[..., _UserResult]
    soft_delete_user: Callable[..., _UserResult]
    update_user_skin: Callable[..., _UserResult]
    public_skin_config: Callable[[Any], Any]
    broadcast_lobby: Callable[[], None]
    user_has_active_player_session: Callable[[Any], bool]
    enqueue_user_last_seen: Callable[[Any], None]
    auth_skin_save_last_at: Callable[[], dict[int, float]]
    players: Callable[[], dict[str, _User]]
    lobby_lock: Callable[[], Any]


@dataclass(frozen=True)
class AuthSessionHttpPorts:
    """Host dependencies for the read-only /api/auth/me session probe."""

    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    current_account_user: Callable[..., _User | None]
    clear_account_session: Callable[[], None]
    clear_remember_cookie: Callable[..., ResponseReturnValue]
    get_user_ban_status: Callable[..., _BanStatus]
    ban_error_payload: Callable[..., _BanStatus]
    get_user_by_id: Callable[[Any], _User | None]
    set_account_session: Callable[[_User], None]
    prepare_account_identity: Callable[[_User, str], None]
    auth_user_payload: Callable[[_User], _User]
    attach_remember_cookie: Callable[..., ResponseReturnValue]
    remember_cookie_name: Callable[[], str]


def install_auth_api(app: Flask, *, ports: AuthHttpPorts) -> None:
    """Register the seven account routes in their original order on the host app."""

    @app.route('/api/auth/register', methods=['POST'])
    def api_auth_register() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        ip = ports.client_ip()
        if not ports.rate_limiter(f'auth-register:{ip}', limit=5, window=300):
            ports.record_suspicious_event('auth_register_rate', 'register rate limited', ip=ip, severity='high')
            return ports.rate_limit_response('注册过于频繁，请稍后再试', retry_after=300)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            # 同登录：兼容丢失 Content-Type 的国产 WebView（QQ 浏览器等）
            data = request.get_json(force=True, silent=True)
        if not isinstance(data, dict):
            return jsonify({'success': False, 'error': '请求格式无效，请更换浏览器重试'}), 400
        username = data.get('username', '')
        password = data.get('password', '')
        if not isinstance(username, str) or len(username) > 128:
            return jsonify({'success': False, 'error': '用户名格式无效'}), 400
        if not isinstance(password, str) or len(password) > 128:
            return jsonify({'success': False, 'error': '密码格式无效'}), 400
        if 'password_confirm' in data and str(password) != str(data.get('password_confirm', '')):
            return jsonify({'success': False, 'error': '两次输入的密码不一致'}), 400
        # 平衡/风控 2026-10-02：同一 IP 下游玩时长不足 5 小时的账号最多 3 个，
        # 已满则拒绝注册（删除的账号 48 小时后才释放名额）。
        try:
            newbie_count, _blocking = ports.count_ip_newbie_accounts(ip)
            if newbie_count >= 3:
                ports.record_suspicious_event('register_ip_newbie_limit', f'ip newbie accounts full: {newbie_count}', ip=ip, severity='medium')
                return jsonify({'success': False, 'error': '该网络下低游玩时长的账号数量已达上限，无法继续注册'}), 400
        except Exception as exc:
            ports.admin_event('warning', f'ip newbie limit check failed: {exc}')
        user, error = ports.create_user(username, password)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        ports.begin_user_online_session(user.get('id'))
        try:
            ports.record_user_ip_event(user.get('id'), user.get('username'), ip, source='register')
        except Exception as exc:
            ports.admin_event('warning', f'record register ip failed: {exc}')
        user = ports.get_user_by_id(user.get('id')) or user
        ports.set_account_session(user)
        ports.prepare_account_identity(user, 'register')
        return ports.attach_remember_cookie(jsonify({'success': True, 'user': ports.auth_user_payload(user)}), user)


    @app.route('/api/auth/login', methods=['POST'])
    def api_auth_login() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        ip = ports.client_ip()
        if not ports.rate_limiter(f'auth-login:{ip}', limit=30, window=300):
            ports.record_suspicious_event('auth_login_rate', 'login request rate limited', ip=ip, severity='high')
            return ports.rate_limit_response('登录过于频繁，请稍后再试', retry_after=300)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            # 部分国产浏览器 WebView（如 QQ 浏览器）发送登录请求时会丢失
            # Content-Type——头缺失但请求体仍是 JSON 时强制解析兜底。
            data = request.get_json(force=True, silent=True)
        if not isinstance(data, dict):
            return jsonify({'success': False, 'error': '请求格式无效，请更换浏览器重试'}), 400
        username = data.get('username', '')
        password = data.get('password', '')
        if not isinstance(username, str) or len(username) > 128:
            return jsonify({'success': False, 'error': '用户名格式无效'}), 400
        if not isinstance(password, str) or len(password) > 128:
            return jsonify({'success': False, 'error': '密码格式无效'}), 400
        username_key = ports.normalize_username_key(username) or 'empty'
        account_failure_identity = f'account:{username_key}'
        if ports.should_rate_limit_auth_login(f'ip:{ip}') or ports.should_rate_limit_auth_login(account_failure_identity):
            return ports.rate_limit_response('登录失败次数过多，请稍后再试', retry_after=300)
        user, error = ports.verify_user(username, password)
        if error:
            ports.record_auth_login_failure(f'ip:{ip}')
            ports.record_auth_login_failure(account_failure_identity)
            if str(error).startswith('账号已被封禁'):
                status = ports.get_user_ban_status(username=username)
                payload = ports.ban_error_payload(status, reason_key='error') if status.get('banned') else {'error': error}
                payload['success'] = False
                return jsonify(payload), 401
            return jsonify({'success': False, 'error': error}), 401
        ports.clear_auth_login_failures(account_failure_identity)
        ports.begin_user_online_session(user.get('id'))
        try:
            ports.record_user_ip_event(user.get('id'), user.get('username'), ip, source='login')
        except Exception as exc:
            ports.admin_event('warning', f'record login ip failed: {exc}')
        user = ports.get_user_by_id(user.get('id')) or user
        ports.set_account_session(user)
        ports.prepare_account_identity(user, 'login')
        return ports.attach_remember_cookie(jsonify({'success': True, 'user': ports.auth_user_payload(user)}), user)


    @app.route('/api/auth/change-password', methods=['POST'])
    def api_auth_change_password() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        current_user = ports.current_account_user(allow_remember=False)
        user_id = current_user.get('id') if current_user else None
        if not user_id:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        old_password = data.get('old_password', '')
        new_password = data.get('new_password', '')
        if str(new_password) != str(data.get('new_password_confirm', '')):
            return jsonify({'success': False, 'error': '两次输入的密码不一致'}), 400
        user, error = ports.change_user_password(user_id, old_password, new_password)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        kicked = ports.disconnect_account_sockets(
            user_id,
            '密码已修改，所有已登录设备已退出。\n请重新登录。',
            code='password_changed',
        )
        ports.admin_event('security', f'password changed for account {user.get("username")}#{user_id}; invalidated {kicked} socket session(s)')
        ports.clear_account_session()
        response = jsonify({
            'success': True,
            'logged_out': True,
            'message': '密码已修改，请重新登录',
            'user': ports.auth_user_payload(user),
            'kicked': kicked,
        })
        return ports.clear_remember_cookie(response)


    @app.route('/api/auth/change-username', methods=['POST'])
    def api_auth_change_username() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        current_user = ports.current_account_user(allow_remember=False)
        user_id = current_user.get('id') if current_user else None
        if not user_id:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        user, error = ports.change_username(user_id, data.get('username', data.get('new_username', '')))
        if error:
            return jsonify({'success': False, 'error': error}), 400
        ports.set_account_session(user)
        payload = ports.auth_user_payload(user)
        normalized_skin = ports.public_skin_config(user.get('skin'))
        updated_sids = []
        acquired = ports.lobby_lock().acquire(timeout=0.05)
        if acquired:
            try:
                for sid, player in ports.players().items():
                    if player.get('user_id') == user.get('id'):
                        player['nickname'] = user.get('username')
                        player['display_name'] = payload.get('display_name') or user.get('username')
                        player['skin'] = normalized_skin
                        player['card_skin'] = str(user.get('card_skin') or '')
                        updated_sids.append(sid)
            finally:
                ports.lobby_lock().release()
        else:
            ports.admin_event('warning', f'skip online username cache update for user {user_id}: lobby lock busy')
        if updated_sids:
            ports.broadcast_lobby()
        return jsonify({'success': True, 'user': payload})


    @app.route('/api/auth/delete-account', methods=['POST'])
    def api_auth_delete_account() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        current_user = ports.current_account_user(allow_remember=False)
        user_id = current_user.get('id') if current_user else None
        if not user_id:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        password = str(data.get('password') or '')
        if not password or len(password) > 128:
            return jsonify({'success': False, 'error': '请输入当前密码'}), 400
        user, error = ports.soft_delete_user(user_id, password)
        if error:
            return jsonify({'success': False, 'error': error}), 400
        ports.clear_account_session()
        response = jsonify({'success': True, 'user': ports.auth_user_payload(user)})
        return ports.clear_remember_cookie(response)


    @app.route('/api/auth/skin', methods=['POST'])
    def api_auth_skin() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        current_user = ports.current_account_user(allow_remember=False)
        user_id = current_user.get('id') if current_user else None
        if not user_id:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            user_id_int = int(user_id)
        except Exception:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        now_mono = time.monotonic()
        last_save = float(ports.auth_skin_save_last_at().get(user_id_int) or 0)
        if now_mono - last_save < 2:
            user = ports.get_user_by_id(user_id)
            return jsonify({'success': True, 'user': ports.auth_user_payload(user), 'skin': ports.public_skin_config((user or {}).get('skin'))})
        ports.auth_skin_save_last_at()[user_id_int] = now_mono
        data = request.get_json(silent=True) or {}
        skin = data.get('skin', data)
        try:
            user, error = ports.update_user_skin(user_id, skin)
        except Exception as exc:
            ports.admin_event('error', f'update_user_skin failed: {exc}')
            return jsonify({'success': False, 'error': '皮肤保存失败，请稍后重试'}), 503
        if error:
            return jsonify({'success': False, 'error': error}), 400
        ports.set_account_session(user)
        normalized_skin = ports.public_skin_config(user.get('skin'))
        acquired = ports.lobby_lock().acquire(timeout=0.05)
        if acquired:
            try:
                for sid, player in ports.players().items():
                    if player.get('user_id') == user_id:
                        player['skin'] = normalized_skin
                        player['card_skin'] = str(user.get('card_skin') or '')
            finally:
                ports.lobby_lock().release()
        else:
            ports.admin_event('warning', f'skip online skin cache update for user {user_id}: lobby lock busy')
        return jsonify({'success': True, 'user': ports.auth_user_payload(user), 'skin': normalized_skin})


    @app.route('/api/auth/logout', methods=['POST'])
    def api_auth_logout() -> ResponseReturnValue:
        if ports.db_available() and session.get('user_id'):
            try:
                user_id = session.get('user_id')
                if not ports.user_has_active_player_session(user_id):
                    ports.enqueue_user_last_seen(user_id)
            except Exception as exc:
                ports.admin_event('error', f"failed to enqueue last seen on logout: {exc}")
        ports.clear_account_session()
        return ports.clear_remember_cookie(jsonify({'success': True}))


def install_auth_session_api(app: Flask, *, ports: AuthSessionHttpPorts) -> None:
    """Register the /api/auth/me session probe at its original rank follow-up slot."""

    @app.route('/api/auth/me')
    def api_auth_me() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'authenticated': False, 'db_available': False, 'error': ports.db_init_error()})
        user = ports.current_account_user()
        if not user:
            ports.clear_account_session()
            return ports.clear_remember_cookie(jsonify({'authenticated': False, 'db_available': True}))
        if user.get('banned'):
            ports.clear_account_session()
            status = ports.get_user_ban_status(user_id=user.get('id'), username=user.get('username'))
            payload = ports.ban_error_payload(status, reason_key='error') if status.get('banned') else {'error': '账号已被封禁'}
            payload.update({'authenticated': False, 'db_available': True})
            return ports.clear_remember_cookie(jsonify(payload))
        user = ports.get_user_by_id(user.get('id')) or user
        ports.set_account_session(user)
        ports.prepare_account_identity(user, 'session')
        response = jsonify({'authenticated': True, 'db_available': True, 'user': ports.auth_user_payload(user)})
        if not request.cookies.get(ports.remember_cookie_name()):
            return ports.attach_remember_cookie(response, user)
        return response
