"""Thorn-dew HTTP routes, installed together at their original host slot."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import TypedDict

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_AccountId = int | str
_Payload = dict[str, object]
_ServiceResult = tuple[_Payload | None, str | None]


class _Account(TypedDict, total=False):
    id: _AccountId
    thorn_dew_total: int
    golden_dew: int


@dataclass(frozen=True)
class ThornDewHttpPorts:
    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    current_account_user: Callable[[], _Account | None]
    get_user_thorn_dew_center: Callable[[_AccountId | None], _Payload]
    convert_user_dew: Callable[[_AccountId | None, str, int], _ServiceResult]
    claim_user_daily_checkin: Callable[[_AccountId | None], _ServiceResult]
    get_user_by_id: Callable[[_AccountId | None], _Account | None]
    set_account_session: Callable[[_Account], None]
    auth_user_payload: Callable[[_Account], _Payload | None]
    admin_event: Callable[[str, str], None]


def install_thorn_dew_api(app: Flask, *, ports: ThornDewHttpPorts) -> None:
    """Register the three views using the host's live bindings."""

    def requires_dew_account(
        view: Callable[[_Account], ResponseReturnValue],
    ) -> Callable[[], ResponseReturnValue]:
        @wraps(view)
        def checked() -> ResponseReturnValue:
            if not ports.db_available():
                return jsonify({'success': False, 'error': ports.db_init_error()}), 503
            user = ports.current_account_user()
            if not user:
                return jsonify({'success': False, 'error': '请先登录账号'}), 401
            return view(user)

        return checked

    def failed(operation: str, exc: Exception, fallback: str) -> ResponseReturnValue:
        ports.admin_event('error', f'thorn dew {operation} failed: {exc}')
        if isinstance(exc, sqlite3.OperationalError):
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        return jsonify({'success': False, 'error': fallback}), 500

    def refresh_session(user: _Account) -> _Account:
        fresh = ports.get_user_by_id(user.get('id')) or user
        ports.set_account_session(fresh)
        return fresh

    @app.route('/api/thorn-dew')
    @requires_dew_account
    def api_thorn_dew(user: _Account) -> ResponseReturnValue:
        if request.args.get('view') == 'hud':
            return jsonify({
                'success': True,
                'balance': {'total': int(user.get('thorn_dew_total') or 0)},
                'golden_balance': int(user.get('golden_dew') or 0),
            })
        try:
            center = ports.get_user_thorn_dew_center(user.get('id'))
            return jsonify({'success': True, **center})
        except Exception as exc:
            return failed('center', exc, '荆露信息加载失败')

    @app.route('/api/thorn-dew/convert', methods=['POST'])
    @requires_dew_account
    def api_thorn_dew_convert(user: _Account) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        direction = str(data.get('direction') or '')
        amount = data.get('amount')
        if not isinstance(amount, int) or isinstance(amount, bool):
            return jsonify({'success': False, 'error': '数量必须是正整数'}), 400
        try:
            conversion, error = ports.convert_user_dew(user.get('id'), direction, amount)
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = refresh_session(user)
            center = ports.get_user_thorn_dew_center(user.get('id'))
            return jsonify({
                'success': True,
                'conversion': conversion,
                'user': ports.auth_user_payload(fresh),
                **center,
            })
        except Exception as exc:
            return failed('conversion', exc, '兑换失败，请稍后再试')

    @app.route('/api/thorn-dew/checkin', methods=['POST'])
    @requires_dew_account
    def api_thorn_dew_checkin(user: _Account) -> ResponseReturnValue:
        try:
            center, error = ports.claim_user_daily_checkin(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error, **(center or {})})
            fresh = refresh_session(user)
            return jsonify({'success': True, **(center or {}), 'user': ports.auth_user_payload(fresh)})
        except Exception as exc:
            return failed('checkin', exc, '签到失败')
