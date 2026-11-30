"""Admin and admin-console session HTTP views installed at their legacy host slot.

Every handler keeps its original in-handler authentication and CSRF checks."""

from __future__ import annotations

import secrets
import time

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, session
from flask.typing import ResponseReturnValue

from werkzeug.security import check_password_hash


@dataclass(frozen=True)
class AdminAuthHttpPorts:
    """Resolve each admin session host dependency only at its original use site."""

    is_admin_authenticated: Callable[..., Any]
    admin_csrf_token: Callable[..., Any]
    admin_idle_timeout_seconds: Callable[[], Any]
    admin_max_session_seconds: Callable[[], Any]
    client_ip: Callable[..., Any]
    should_rate_limit_admin_login: Callable[..., Any]
    admin_event: Callable[..., Any]
    bounded_credential_from_request: Callable[..., Any]
    admin_password_hash: Callable[[], Any]
    clear_admin_login_failures: Callable[..., Any]
    record_admin_login_failure: Callable[..., Any]
    clear_admin_session: Callable[..., Any]
    is_admin_console_authenticated: Callable[..., Any]
    admin_console_csrf_token: Callable[..., Any]
    admin_console_idle_timeout_seconds: Callable[[], Any]
    admin_console_max_session_seconds: Callable[[], Any]
    admin_console_password_hash: Callable[[], Any]
    admin_console_csrf_valid: Callable[..., Any]
    clear_admin_console_session: Callable[..., Any]


def install_admin_auth_api(app: Flask, *, ports: AdminAuthHttpPorts) -> None:
    """Register the six admin and admin-console session views in their original order."""

    @app.route('/api/admin/me')
    def admin_me():
        authenticated = ports.is_admin_authenticated()
        return jsonify({
            'authenticated': authenticated,
            'csrf_token': ports.admin_csrf_token() if authenticated else '',
            'idle_timeout_seconds': ports.admin_idle_timeout_seconds(),
            'max_session_seconds': ports.admin_max_session_seconds(),
        })

    @app.route('/api/admin/login', methods=['POST'])
    def admin_login():
        ip = ports.client_ip()
        if ports.should_rate_limit_admin_login(ip):
            ports.admin_event('security', f'admin login rate limited from {ip}')
            return jsonify({'success': False, 'error': 'too many attempts'}), 429
        password = ports.bounded_credential_from_request('password')
        if password and check_password_hash(ports.admin_password_hash(), password):
            now = time.time()
            session['admin_authenticated'] = True
            session['admin_login_time'] = now
            session['admin_last_seen'] = now
            session['admin_csrf'] = secrets.token_urlsafe(24)
            ports.clear_admin_login_failures(ip)
            ports.admin_event('security', f'admin login success from {ip}')
            return jsonify({'success': True, 'csrf_token': session['admin_csrf']})
        ports.record_admin_login_failure(ip)
        ports.admin_event('security', f'admin login failed from {ip}')
        return jsonify({'success': False, 'error': 'invalid password'}), 401

    @app.route('/api/admin/logout', methods=['POST'])
    def admin_logout():
        ports.clear_admin_session()
        ports.admin_event('security', 'admin logout')
        return jsonify({'success': True})

    @app.route('/api/adminconsole/me')
    def admin_console_me():
        authenticated = ports.is_admin_console_authenticated()
        return jsonify({
            'authenticated': authenticated,
            'admin': ports.is_admin_authenticated(),
            'csrf_token': ports.admin_console_csrf_token() if authenticated else '',
            'idle_timeout_seconds': ports.admin_console_idle_timeout_seconds(),
            'max_session_seconds': ports.admin_console_max_session_seconds(),
        })

    @app.route('/api/adminconsole/login', methods=['POST'])
    def admin_console_login():
        ip = ports.client_ip()
        rate_key = f'adminconsole:{ip}'
        if ports.should_rate_limit_admin_login(rate_key):
            ports.admin_event('security', f'admin console login rate limited from {ip}')
            return jsonify({'success': False, 'error': 'too many attempts'}), 429
        password = ports.bounded_credential_from_request('password')
        if password and check_password_hash(ports.admin_console_password_hash(), password):
            now = time.time()
            session['admin_console_authenticated'] = True
            session['admin_console_login_time'] = now
            session['admin_console_last_seen'] = now
            session['admin_console_session_id'] = secrets.token_urlsafe(18)
            session['admin_console_csrf'] = secrets.token_urlsafe(24)
            ports.clear_admin_login_failures(rate_key)
            ports.admin_event('security', f'admin console login success from {ip}')
            return jsonify({'success': True, 'csrf_token': session['admin_console_csrf']})
        ports.record_admin_login_failure(rate_key)
        ports.admin_event('security', f'admin console login failed from {ip}')
        return jsonify({'success': False, 'error': 'invalid password'}), 401

    @app.route('/api/adminconsole/logout', methods=['POST'])
    def admin_console_logout():
        if ports.is_admin_console_authenticated() and not ports.admin_console_csrf_valid():
            return jsonify({'success': False, 'error': 'csrf validation failed'}), 403
        ports.clear_admin_console_session()
        ports.admin_event('security', 'admin console logout')
        return jsonify({'success': True})
