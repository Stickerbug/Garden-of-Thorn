"""Battle-pass HTTP routes, installed together at their original host slot."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Container
from dataclasses import dataclass
from typing import Protocol, TypedDict

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_Payload = dict[str, object]
_ServiceResult = tuple[_Payload | None, str | None]


class _Account(TypedDict):
    id: int | str


class _BattlePassService(Protocol):
    @property
    def TRACKS(self) -> Container[str]: ...

    def state_payload(self, conn: sqlite3.Connection, user_id: int, /) -> _Payload: ...
    def purchase_golden(self, conn: sqlite3.Connection, user_id: int, /) -> _ServiceResult: ...
    def buy_xp(self, conn: sqlite3.Connection, user_id: int, /) -> _ServiceResult: ...
    def claim(self, conn: sqlite3.Connection, user_id: int, track: str, level: int, /) -> _ServiceResult: ...
    def claimable_levels(self, conn: sqlite3.Connection, user_id: int, /) -> dict[str, list[int]]: ...


@dataclass(frozen=True)
class BattlePassHttpPorts:
    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    current_account_user: Callable[[], _Account | None]
    get_db_connection: Callable[[], sqlite3.Connection]
    get_user_by_id: Callable[[int], _Account | None]
    set_account_session: Callable[[_Account], None]
    auth_user_payload: Callable[[_Account], _Payload | None]
    admin_event: Callable[[str, str], None]
    battle_pass: Callable[[], _BattlePassService]


def install_battle_pass_api(app: Flask, *, ports: BattlePassHttpPorts) -> None:
    """Register the five views using the host and service's live bindings."""

    @app.route('/api/battle-pass')
    def api_battle_pass_state() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            with ports.get_db_connection() as conn:
                payload = ports.battle_pass().state_payload(conn, int(user.get('id')))
            return jsonify({'success': True, **payload})
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'battle pass state failed: {exc}')
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'battle pass state failed: {exc}')
            return jsonify({'success': False, 'error': '通行证加载失败'}), 500


    @app.route('/api/battle-pass/purchase', methods=['POST'])
    def api_battle_pass_purchase() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        uid = int(user.get('id'))
        try:
            with ports.get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                _, error = ports.battle_pass().purchase_golden(conn, uid)
                if error:
                    conn.rollback()
                    return jsonify({'success': False, 'error': error})
                conn.commit()
                payload = ports.battle_pass().state_payload(conn, uid)
            fresh = ports.get_user_by_id(uid) or user
            ports.set_account_session(fresh)
            return jsonify({'success': True, **payload, 'user': ports.auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'battle pass purchase failed: {exc}')
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'battle pass purchase failed: {exc}')
            return jsonify({'success': False, 'error': '解锁失败'}), 500


    @app.route('/api/battle-pass/buy-xp', methods=['POST'])
    def api_battle_pass_buy_xp() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        uid = int(user.get('id'))
        try:
            with ports.get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                purchase, error = ports.battle_pass().buy_xp(conn, uid)
                if error:
                    conn.rollback()
                    return jsonify({'success': False, 'error': error})
                conn.commit()
                payload = ports.battle_pass().state_payload(conn, uid)
            fresh = ports.get_user_by_id(uid) or user
            ports.set_account_session(fresh)
            return jsonify({
                'success': True,
                **payload,
                'purchase': purchase,
                'user': ports.auth_user_payload(fresh),
            })
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'battle pass buy xp failed: {exc}')
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'battle pass buy xp failed: {exc}')
            return jsonify({'success': False, 'error': '兑换失败'}), 500


    @app.route('/api/battle-pass/claim', methods=['POST'])
    def api_battle_pass_claim() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        uid = int(user.get('id'))
        body = request.get_json(silent=True) or {}
        track = str(body.get('track') or '').strip()
        try:
            level = int(body.get('level'))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': '等级无效'}), 400
        try:
            with ports.get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                result, error = ports.battle_pass().claim(conn, uid, track, level)
                if error:
                    conn.rollback()
                    return jsonify({'success': False, 'error': error})
                conn.commit()
                payload = ports.battle_pass().state_payload(conn, uid)
            return jsonify({'success': True, 'claimed': result, **payload})
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'battle pass claim failed: {exc}')
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'battle pass claim failed: {exc}')
            return jsonify({'success': False, 'error': '领取失败'}), 500


    @app.route('/api/battle-pass/claim-all', methods=['POST'])
    def api_battle_pass_claim_all() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        uid = int(user.get('id'))
        body = request.get_json(silent=True) or {}
        track = str(body.get('track') or '').strip()
        if track not in ports.battle_pass().TRACKS:
            return jsonify({'success': False, 'error': '未知轨道'}), 400
        try:
            claimed_levels = []
            with ports.get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                pending = ports.battle_pass().claimable_levels(conn, uid).get(track, [])
                for level in pending:
                    _, error = ports.battle_pass().claim(conn, uid, track, level)
                    if error:
                        break
                    claimed_levels.append(level)
                # A service rejection stops the batch but retains the claimed prefix.
                conn.commit()
                payload = ports.battle_pass().state_payload(conn, uid)
            return jsonify({'success': True, 'claimed_levels': claimed_levels, **payload})
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'battle pass claim-all failed: {exc}')
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'battle pass claim-all failed: {exc}')
            return jsonify({'success': False, 'error': '领取失败'}), 500
