"""Battle-pass HTTP routes, installed together at their original host slot."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Container
from dataclasses import dataclass
from functools import wraps
from typing import Protocol, TypeVar, TypedDict, cast

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_Payload = dict[str, object]
_ServiceResult = tuple[_Payload | None, str | None]
_ChangeResult = TypeVar('_ChangeResult')


class _Account(TypedDict):
    id: int | str


class _RewardTrack(TypedDict):
    entries: list[_Payload]


def _hud_payload(state: _Payload) -> _Payload:
    next_level = cast(int, state['level']) + 1
    tracks = cast(dict[str, _RewardTrack], state['tracks'])
    next_rewards = {}
    for name, track in tracks.items():
        reward = next((entry for entry in track['entries'] if entry['level'] == next_level), None)
        entries = [] if reward is None else [{key: reward[key] for key in ('level', 'icon', 'text', 'type')}]
        next_rewards[name] = {'entries': entries}
    return {
        **{key: state[key] for key in ('golden', 'level', 'xp_per_level', 'xp_into_level', 'max_level')},
        'tracks': next_rewards,
    }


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

    def require_account(
        view: Callable[[_Account], ResponseReturnValue],
    ) -> Callable[[], ResponseReturnValue]:
        @wraps(view)
        def authenticated_view() -> ResponseReturnValue:
            if not ports.db_available():
                return jsonify({'success': False, 'error': ports.db_init_error()}), 503
            user = ports.current_account_user()
            if not user:
                return jsonify({'success': False, 'error': '请先登录账号'}), 401
            return view(user)

        return authenticated_view

    def failure_response(action: str, message: str, exc: Exception) -> ResponseReturnValue:
        database_busy = isinstance(exc, sqlite3.OperationalError)
        ports.admin_event('error', f'battle pass {action} failed: {exc}')
        if database_busy:
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        return jsonify({'success': False, 'error': message}), 500

    def write_pass(
        uid: int,
        change: Callable[[sqlite3.Connection], tuple[_ChangeResult, str | None]],
        response_payload: Callable[[_ChangeResult, _Payload], _Payload],
        *,
        action: str,
        failure_message: str,
    ) -> ResponseReturnValue:
        try:
            with ports.get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                result, error = change(conn)
                if error:
                    conn.rollback()
                    return jsonify({'success': False, 'error': error})
                conn.commit()
                payload = ports.battle_pass().state_payload(conn, uid)
            return jsonify(response_payload(result, payload))
        except Exception as exc:
            return failure_response(action, failure_message, exc)

    def refresh_account(uid: int, user: _Account) -> _Account:
        fresh = ports.get_user_by_id(uid) or user
        ports.set_account_session(fresh)
        return fresh

    @app.route('/api/battle-pass')
    @require_account
    def api_battle_pass_state(user: _Account) -> ResponseReturnValue:
        try:
            with ports.get_db_connection() as conn:
                payload = ports.battle_pass().state_payload(conn, int(user.get('id')))
            if request.args.get('view') == 'hud':
                payload = _hud_payload(payload)
            return jsonify({'success': True, **payload})
        except Exception as exc:
            return failure_response('state', '通行证加载失败', exc)

    @app.route('/api/battle-pass/purchase', methods=['POST'])
    @require_account
    def api_battle_pass_purchase(user: _Account) -> ResponseReturnValue:
        uid = int(user.get('id'))

        def respond(_purchase: _Payload | None, payload: _Payload) -> _Payload:
            fresh = refresh_account(uid, user)
            return {'success': True, **payload, 'user': ports.auth_user_payload(fresh)}

        return write_pass(
            uid, lambda conn: ports.battle_pass().purchase_golden(conn, uid), respond,
            action='purchase', failure_message='解锁失败',
        )

    @app.route('/api/battle-pass/buy-xp', methods=['POST'])
    @require_account
    def api_battle_pass_buy_xp(user: _Account) -> ResponseReturnValue:
        uid = int(user.get('id'))

        def respond(purchase: _Payload | None, payload: _Payload) -> _Payload:
            fresh = refresh_account(uid, user)
            return {
                'success': True, **payload, 'purchase': purchase,
                'user': ports.auth_user_payload(fresh),
            }

        return write_pass(
            uid, lambda conn: ports.battle_pass().buy_xp(conn, uid), respond,
            action='buy xp', failure_message='兑换失败',
        )

    @app.route('/api/battle-pass/claim', methods=['POST'])
    @require_account
    def api_battle_pass_claim(user: _Account) -> ResponseReturnValue:
        uid = int(user.get('id'))
        body = request.get_json(silent=True) or {}
        track = str(body.get('track') or '').strip()
        try:
            level = int(body.get('level'))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': '等级无效'}), 400
        return write_pass(
            uid, lambda conn: ports.battle_pass().claim(conn, uid, track, level),
            lambda result, payload: {'success': True, 'claimed': result, **payload},
            action='claim', failure_message='领取失败',
        )

    @app.route('/api/battle-pass/claim-all', methods=['POST'])
    @require_account
    def api_battle_pass_claim_all(user: _Account) -> ResponseReturnValue:
        uid = int(user.get('id'))
        body = request.get_json(silent=True) or {}
        track = str(body.get('track') or '').strip()
        if track not in ports.battle_pass().TRACKS:
            return jsonify({'success': False, 'error': '未知轨道'}), 400

        def claim_available(conn: sqlite3.Connection) -> tuple[list[int], None]:
            claimed_levels = []
            pending = ports.battle_pass().claimable_levels(conn, uid).get(track, [])
            for level in pending:
                _, error = ports.battle_pass().claim(conn, uid, track, level)
                if error:
                    break
                claimed_levels.append(level)
            # A service rejection stops the batch but retains the claimed prefix.
            return claimed_levels, None

        return write_pass(
            uid, claim_available,
            lambda levels, payload: {'success': True, 'claimed_levels': levels, **payload},
            action='claim-all', failure_message='领取失败',
        )
