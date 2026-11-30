"""Account integrity HTTP routes, installed at their legacy host slot.

The host keeps account/database gating, rate limiting and the online reputation
refresh; the handlers moved here only resolve those live dependencies through
the injected ports object at their original use sites.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType
from typing import Protocol

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_RequireAccountJson = Callable[
    [], tuple[object | None, object | None, ResponseReturnValue | None],
]


class _RateLimiter(Protocol):
    def __call__(self, key: str, /, *, limit: int, window: int) -> bool: ...


class _BackgroundTaskStarter(Protocol):
    def start_background_task(self, target: Callable[[], object]) -> object: ...


@dataclass(frozen=True)
class AccountIntegrityHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    require_account_json: _RequireAccountJson
    require_staff_account_json: _RequireAccountJson
    rate_limiter: _RateLimiter
    rate_limit_response: Callable[..., ResponseReturnValue]
    account_integrity: ModuleType
    socketio: _BackgroundTaskStarter
    refresh_online_reputation: Callable[[], object]


def install_account_integrity_api(app: Flask, *, ports: AccountIntegrityHttpPorts) -> None:
    """Register the three account integrity helpers and six views in order."""

    def _integrity_response(operation):
        try:
            response = jsonify({'success': True, **operation()})
            if request.method == 'POST':
                ports.socketio.start_background_task(ports.refresh_online_reputation)
            response.headers['Cache-Control'] = 'private, no-store'
            return response
        except ports.account_integrity.IntegrityRuleError as exc:
            return jsonify({'success': False, 'error': str(exc), 'code': exc.code}), exc.status
        except sqlite3.OperationalError:
            return jsonify({'success': False, 'error': '信誉服务暂时忙碌，请稍后重试', 'code': 'INTEGRITY_BUSY'}), 503


    def _integrity_body(allowed, required=None):
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data)-set(allowed) or set(required or allowed)-set(data):
            raise ports.account_integrity.IntegrityRuleError('INVALID_REQUEST', '请求字段无效')
        return data


    def _integrity_account(staff=False):
        if not ports.db_available():
            return None, ports.db_unavailable_response()
        uid, _, error = ports.require_staff_account_json() if staff else ports.require_account_json()
        if error:
            return None, error
        if not ports.rate_limiter(f'integrity:{uid}', limit=30, window=60):
            return None, ports.rate_limit_response('操作过于频繁，请稍后重试', retry_after=60)
        return uid, None


    @app.route('/api/account-integrity', methods=['GET'])
    def api_account_integrity():
        uid, error = _integrity_account()
        if error:
            return error
        return _integrity_response(lambda: ports.account_integrity.get_account_integrity_center(uid))


    @app.route('/api/account-integrity/team-reports', methods=['POST'])
    def api_integrity_report_create():
        uid, error = _integrity_account()
        if error:
            return error
        def operation():
            data = _integrity_body({'match_id','target_user_id','reason'})
            return {'report': ports.account_integrity.create_team_report(uid,data['match_id'],data['target_user_id'],data['reason'])}
        return _integrity_response(operation)


    @app.route('/api/account-integrity/team-reports/<int:report_id>/<action>', methods=['POST'])
    def api_integrity_report_action(report_id, action):
        uid, error = _integrity_account(staff=action == 'revoke')
        if error:
            return error
        def operation():
            data = _integrity_body({'reason'} if action == 'revoke' else set())
            report = (ports.account_integrity.revoke_team_report(uid,report_id,data['reason']) if action == 'revoke'
                      else ports.account_integrity.mutate_team_report(uid,report_id,action))
            return {'report':report}
        return _integrity_response(operation)


    @app.route('/api/account-integrity/appeal', methods=['POST'])
    def api_integrity_appeal():
        uid, error = _integrity_account()
        if error:
            return error
        def operation():
            data = _integrity_body({'reason'})
            return {'appeal':ports.account_integrity.appeal_account_link(uid,data['reason'])}
        return _integrity_response(operation)


    @app.route('/api/account-integrity/staff', methods=['GET'])
    def api_integrity_staff():
        uid, error = _integrity_account(staff=True)
        if error:
            return error
        return _integrity_response(lambda: {**ports.account_integrity.list_account_link_cases(uid),
                                            'reports':ports.account_integrity.list_team_reports(uid,admin=True)})


    @app.route('/api/account-integrity/staff/<action>', methods=['POST'])
    def api_integrity_staff_action(action):
        uid, error = _integrity_account(staff=True)
        if error:
            return error
        def operation():
            if action == 'merge':
                data = _integrity_body({'user_ids','reason'})
                return {'result':ports.account_integrity.admin_merge_accounts(uid,data['user_ids'],data['reason'])}
            if action == 'unlink':
                data = _integrity_body({'user_id','starting_reputation','reason'})
                return {'result':ports.account_integrity.admin_unlink_account(uid,data['user_id'],data['starting_reputation'],data['reason'])}
            if action == 'resolve-appeal':
                data = _integrity_body({'appeal_id','accepted','reason','starting_reputation'}, {'appeal_id','accepted','reason'})
                return {'result':ports.account_integrity.resolve_account_link_appeal(uid,data['appeal_id'],data['accepted'],data['reason'],starting_reputation=data.get('starting_reputation'))}
            raise ports.account_integrity.IntegrityRuleError('INVALID_ACTION','操作无效')
        return _integrity_response(operation)
