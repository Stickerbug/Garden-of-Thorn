"""Leisure ticket HTTP routes, installed together at their original host slot."""
from __future__ import annotations

from collections.abc import Callable
from sqlite3 import Connection
from typing import Protocol, TypedDict, cast

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


class AccountUser(TypedDict, total=False):
    id: int


class TicketService(Protocol):
    TicketError: type[Exception]

    def ticket_payload(self, conn: Connection, user_id: int | None) -> dict[str, object]: ...
    def session_remaining_seconds(self, conn: Connection, user_id: int | None) -> float | None: ...
    def start_play_session(self, user_id: int | None, *, resume_only: bool) -> dict[str, object] | None: ...
    def pause_play_session(self, user_id: int | None) -> dict[str, object] | None: ...
    def finish_play_session(self, user_id: int | None) -> dict[str, object] | None: ...
    def is_free_entry_now(self) -> bool: ...


class TicketSettlement(Protocol):
    def record_result_and_grant(
        self, user_id: int | None, game_key: str, score: int, best_tier: int,
    ) -> dict[str, object] | None: ...


class _TicketErrorFields(Protocol):
    code: str


def install_leisure_ticket_api(
    app: Flask,
    *,
    db_available: Callable[[], bool],
    db_init_error: Callable[[], str],
    current_account_user: Callable[[], AccountUser | None],
    get_db_connection: Callable[[], Connection],
    admin_event: Callable[[str, str], None],
    json_error: Callable[[str, int], ResponseReturnValue],
    ticket_service: Callable[[], TicketService],
    ticket_settlement: Callable[[], TicketSettlement],
) -> None:
    @app.route('/api/leisure/ticket', methods=['GET'])
    def api_leisure_ticket_status() -> ResponseReturnValue:
        """门票状态：余额、上限、当前是否免费时段、活动会话剩余时间。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            with get_db_connection() as conn:
                payload = ticket_service().ticket_payload(conn, user.get('id'))
                remaining = ticket_service().session_remaining_seconds(conn, user.get('id'))
                payload['session'] = (
                    {'remaining': round(remaining, 1)} if remaining is not None else None
                )
            return jsonify({'success': True, **payload})
        except Exception as exc:
            admin_event('error', f'leisure ticket status failed: {exc}')
            return json_error('门票状态读取失败', 500)


    @app.route('/api/leisure/ticket/enter', methods=['POST'])
    def api_leisure_ticket_enter() -> ResponseReturnValue:
        """进入休闲花园：免费时段直接放行；否则消耗 1 张门票开 10 分钟游玩期。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            with get_db_connection() as conn:
                payload = ticket_service().ticket_payload(conn, user.get('id'))
            if payload.get('free_entry'):
                # 免费时段：无会话也放行（不限时；不发奖励流程外的额外东西）。
                # 顺手暂停残留的活动门票会话（如关页时暂停信标没送达）——
                # 否则 _leisure_play_mode_for 会把免费时段的成绩记进限时档。
                try:
                    ticket_service().pause_play_session(user.get('id'))
                except Exception:
                    pass
                return jsonify({'success': True, 'mode': 'free', **payload})
            # #371：resume_only 用于「tab 切回/刷新」的静默恢复——有剩余时间的
            # 暂停会话则恢复，否则不动（绝不因此扣票）。
            resume_only = bool((request.get_json(silent=True) or {}).get('resume_only'))
            session_info = ticket_service().start_play_session(user.get('id'), resume_only=resume_only)
            if session_info is None:
                return jsonify({'success': True, 'mode': 'none'})
            with get_db_connection() as conn:
                payload = ticket_service().ticket_payload(conn, user.get('id'))
            return jsonify({'success': True, 'mode': 'ticket', 'session': session_info, **payload})
        except ticket_service().TicketError as exc:
            return jsonify({'success': False, 'error': str(exc), 'code': cast(_TicketErrorFields, exc).code}), 402
        except Exception as exc:
            admin_event('error', f'leisure ticket enter failed: {exc}')
            return json_error('进入失败', 500)


    @app.route('/api/leisure/ticket/leave', methods=['POST'])
    def api_leisure_ticket_leave() -> ResponseReturnValue:
        """离开小游戏页面：暂停会话倒计时（重连恢复），返回结算摘要。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            info = ticket_service().pause_play_session(user.get('id'))
            return jsonify({'success': True, 'session': info})
        except Exception as exc:
            admin_event('error', f'leisure ticket leave failed: {exc}')
            return json_error('暂停失败', 500)


    @app.route('/api/leisure/ticket/session', methods=['GET'])
    def api_leisure_ticket_session() -> ResponseReturnValue:
        """客户端轮询：剩余时间；到点返回 expired=true（客户端立即结算退出）。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            with get_db_connection() as conn:
                remaining = ticket_service().session_remaining_seconds(conn, user.get('id'))
            if remaining is None:
                return jsonify({'success': True, 'session': None})
            if remaining <= 0:
                info = ticket_service().finish_play_session(user.get('id'))
                return jsonify({'success': True, 'session': info, 'expired': True})
            return jsonify({'success': True, 'session': {'remaining': round(remaining, 1)}})
        except Exception as exc:
            admin_event('error', f'leisure ticket session failed: {exc}')
            return json_error('会话查询失败', 500)


    @app.route('/api/leisure/ticket/result', methods=['POST'])
    def api_leisure_ticket_result() -> ResponseReturnValue:
        """小游戏提交成绩：更新本游玩期最高分/最高档，并按档位发荆露（每期每档一次）。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        game_key = str(data.get('game') or '').strip().lower()
        if game_key not in ('2048', 'suika'):
            return json_error('未知小游戏', 400)
        try:
            score = max(0, int(data.get('score') or 0))
        except (TypeError, ValueError):
            return json_error('分数无效', 400)
        try:
            best_tier = max(0, int(data.get('best_tier') or 0))
        except (TypeError, ValueError):
            best_tier = 0
        try:
            # 设计确认：免费时段的成绩不发门票奖励（奖励只来自门票 10 分钟游玩期）。
            if ticket_service().is_free_entry_now():
                return jsonify({'success': True, 'granted': [], 'free_period': True})
            reward = ticket_settlement().record_result_and_grant(
                user.get('id'), game_key, score, best_tier,
            )
            return jsonify({'success': True, **(reward or {})})
        except Exception as exc:
            admin_event('error', f'leisure ticket result failed: {exc}')
            return json_error('成绩记录失败', 500)
