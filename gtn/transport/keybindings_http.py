"""Account keybindings HTTP route, installed at its legacy host slot."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_UserId = int | str | None
_Payload = dict[str, object]


@dataclass(frozen=True)
class KeybindingsHttpPorts:
    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    require_account_json: Callable[[], tuple[_UserId, str | None, ResponseReturnValue | None]]
    get_user_keybindings: Callable[[_UserId], _Payload | None]
    update_user_keybindings: Callable[[_UserId, _Payload, object], tuple[_Payload | None, str | None]]
    get_user_by_id: Callable[[_UserId], _Payload | None]
    auth_user_payload: Callable[[_Payload | None], _Payload | None]
    db_busy_response: Callable[[sqlite3.OperationalError], ResponseReturnValue]


def install_keybindings_api(app: Flask, *, ports: KeybindingsHttpPorts) -> None:
    """Register the GET/POST keybindings route on the host Flask app."""

    @app.route('/api/account/keybindings', methods=['GET', 'POST'])
    def api_account_keybindings() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            if request.method == 'GET':
                config = ports.get_user_keybindings(user_id)
                if config is None:
                    return jsonify({'success': False, 'error': '请先登录账号'}), 401
                return jsonify({'success': True, 'keybindings': config})

            data = request.get_json(silent=True) or {}
            config, error = ports.update_user_keybindings(
                user_id,
                data.get('keybindings') if isinstance(data.get('keybindings'), dict) else data,
                data.get('expected_revision'),
            )
            if error == 'revision_conflict':
                return jsonify({
                    'success': False,
                    'code': 'KEYBINDINGS_REVISION_CONFLICT',
                    'error': '快捷键已在其他页面更新',
                    'keybindings': config,
                }), 409
            if error == 'payload_too_large':
                return jsonify({'success': False, 'error': '快捷键设置数据过大'}), 400
            if error:
                return jsonify({'success': False, 'error': '请先登录账号'}), 401
            user = ports.get_user_by_id(user_id)
            return jsonify({
                'success': True,
                'keybindings': config,
                'user': ports.auth_user_payload(user),
            })
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
