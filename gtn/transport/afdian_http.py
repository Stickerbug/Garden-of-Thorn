"""Afdian HTTP routes and order projection, installed around the version route."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
import re
import sqlite3
from typing import Protocol, cast

from flask import Flask, Request, Response
from flask.typing import ResponseReturnValue


Payload = dict[str, object]
_ORDER_NUMBER = re.compile(r'[A-Za-z0-9_-]{1,128}')


class AfdianService(Protocol):
    def bind_code_for(self, user_id: int, /) -> str: ...
    def public_plans(self) -> list[Payload]: ...
    def get_page_url(self) -> str: ...
    def sponsor_progress(self, user_id: int, /) -> Payload: ...
    def ledger_for_user(self, user_id: int, /) -> Iterable[Mapping[str, object]]: ...
    def reset_bind_code(self, user_id: int, /) -> str: ...
    def requery_recent(self, *, pages: int) -> Payload: ...
    def webhook_route_matches(self, route_key: str, /) -> bool: ...
    def ingest_webhook_order(self, out_trade_no: str, /) -> Payload | None: ...


class _RenderTemplate(Protocol):
    def __call__(self, template: str, /, **context: str) -> str: ...


class _RateLimit(Protocol):
    def __call__(self, key: str, bucket: str, /, *, limit: int, window: int) -> bool: ...


@dataclass(frozen=True)
class AfdianHttpPorts:
    service: Callable[[], AfdianService]
    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    require_account_json: Callable[[], tuple[int | None, str | None, ResponseReturnValue | None]]
    db_busy_response: Callable[[sqlite3.OperationalError], ResponseReturnValue]
    rate_limited: _RateLimit
    json_error: Callable[[str, int], ResponseReturnValue]
    current_request: Callable[[], Request]
    jsonify: Callable[[], Callable[[Payload], Response]]
    log_exception: Callable[[str], None]


def install_afdian_page(
    app: Flask,
    *,
    static_version: Callable[[], str],
    render_template: Callable[[], _RenderTemplate],
) -> None:
    """Install the sponsor page at its slot before the version route."""

    @app.route('/afdian')
    def afdian_page() -> str:
        return render_template()('afdian.html', static_version=static_version())


def _afdian_orders_payload(service: Callable[[], AfdianService], user_id: int) -> list[Payload]:
    status_names = {'credited': '已到账', 'unmatched': '留言无绑定码', 'unmapped': '待配置方案',
                    'manual': '人工入账', 'pending': '处理中'}
    out = []
    for row in service().ledger_for_user(user_id):
        out.append({
            'out_trade_no': row.get('out_trade_no'),
            'plan_name': row.get('plan_name') or row.get('plan_id'),
            'month': row.get('month'),
            'total_amount': row.get('total_amount'),
            'dew_amount': row.get('dew_amount'),
            'status': row.get('status'),
            'status_text': status_names.get(str(row.get('status')), str(row.get('status'))),
            'created_at': row.get('order_created_at') or row.get('received_at'),
        })
    return out


def install_afdian_api(app: Flask, *, ports: AfdianHttpPorts) -> None:
    """Install the sponsor APIs at their slot after the version route."""

    @app.route('/api/afdian/status')
    def api_afdian_status() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        user_id = cast(int, user_id)
        try:
            return ports.jsonify()({'success': True,
                            'bind_code': ports.service().bind_code_for(user_id),
                            'plans': ports.service().public_plans(),
                            'page_url': ports.service().get_page_url(),
                            'api_configured': bool(ports.service().config()['token']),
                            'sponsor': ports.service().sponsor_progress(user_id),
                            'orders': _afdian_orders_payload(ports.service, user_id)})
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/afdian/bind/reset', methods=['POST'])
    def api_afdian_bind_reset() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        user_id = cast(int, user_id)
        try:
            return ports.jsonify()({'success': True,
                            'bind_code': ports.service().reset_bind_code(user_id)})
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/afdian/requery', methods=['POST'])
    def api_afdian_requery() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        user_id = cast(int, user_id)
        if ports.rate_limited(f'uid:{user_id}', 'afdian_requery', limit=1, window=60):
            return ports.json_error('查询太频繁，请一分钟后再试', 429)
        result = ports.service().requery_recent(pages=2)
        if not result.get('ok'):
            return ports.json_error(str(result.get('error') or '查询失败'), 502)
        return ports.jsonify()({'success': True, 'counted': result.get('counted') or {},
                        'sponsor': ports.service().sponsor_progress(user_id),
                        'orders': _afdian_orders_payload(ports.service, user_id)})


    @app.route('/api/afdian/webhook/<secret>', methods=['POST'])
    def api_afdian_webhook(secret: str) -> ResponseReturnValue:
        """收到无签名的通知后，向爱发电核验订单再入账。"""
        if not ports.service().webhook_route_matches(secret):
            return ports.jsonify()({'ec': 403, 'em': 'forbidden'}), 403
        if not ports.db_available():
            return ports.jsonify()({'ec': 500, 'em': 'db unavailable'}), 500
        try:
            payload = ports.current_request().get_json(silent=True)
            data = payload.get('data') if isinstance(payload, Mapping) else None
            if isinstance(data, Mapping) and data.get('type') == 'order':
                order = data.get('order')
                number = order.get('out_trade_no') if isinstance(order, Mapping) else None
                if not isinstance(number, str) or not _ORDER_NUMBER.fullmatch(number):
                    return ports.jsonify()({'ec': 400, 'em': 'invalid order number'}), 400
                result = ports.service().ingest_webhook_order(number)
                if result is None:
                    return ports.jsonify()({'ec': 503, 'em': 'order not verified'}), 503
                if result.get('status') == 'error':
                    return ports.jsonify()({'ec': 500, 'em': 'settlement failed'}), 500
        except sqlite3.OperationalError as exc:
            if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
                return ports.jsonify()({'ec': 500, 'em': 'busy'}), 500
            ports.log_exception('afdian webhook error')
            return ports.jsonify()({'ec': 500, 'em': 'error'}), 500
        except Exception:
            ports.log_exception('afdian webhook error')
            return ports.jsonify()({'ec': 500, 'em': 'error'}), 500
        return ports.jsonify()({'ec': 200, 'em': ''})
