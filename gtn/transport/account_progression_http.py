"""Account progression HTTP routes, installed together at their legacy slots."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

from flask import Flask, jsonify, request, session
from flask.typing import ResponseReturnValue

from gtn.application.reward_status import RewardStatusPorts, build_reward_status_payload

if TYPE_CHECKING:
    from sqlite3 import OperationalError


_AccountId = int | str
_Payload = dict[str, object]
_ClientSettings = dict[str, object]


class _Account(TypedDict, total=False):
    id: _AccountId


@dataclass(frozen=True)
class AccountProgressionHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    current_account_user: Callable[[], _Account | None]
    require_account_json: Callable[
        [], tuple[_AccountId | None, str | None, ResponseReturnValue | None]
    ]
    get_client_settings: Callable[[_AccountId | None], _ClientSettings | None]
    save_client_settings: Callable[[_AccountId | None, Mapping[str, object]], bool]
    rate_limiter: Callable[..., bool]
    rate_limit_response: Callable[..., ResponseReturnValue]
    json_error: Callable[..., ResponseReturnValue]
    admin_event: Callable[[str, str], None]
    sqlite_operational_error: Callable[[], type[OperationalError]]
    db_module: Callable[[], Any]
    get_db_connection: Callable[[], Any]
    run_off_event_loop: Callable[..., _Payload]
    leisure_ticket: Callable[[], Any]
    card_skins: Callable[[], Any]
    battle_pass: Callable[[], Any]
    list_reward_title_inventory: Callable[[_AccountId | None], list[dict[str, str]]]
    load_mod_unlock_state: Callable[[_AccountId | None], _Payload | None]
    get_story_progress: Callable[[_AccountId | None], _Payload | None]
    story_characters: Callable[[], Mapping[str, Mapping[str, Any]]]


@dataclass(frozen=True)
class AchievementHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    current_account_user: Callable[[], _Account | None]
    get_user_achievement_center: Callable[..., _Payload]
    get_user_thorn_dew_center: Callable[[_AccountId | None], _Payload | None]
    get_user_title_center: Callable[[_AccountId | None], _Payload | None]
    admin_event: Callable[[str, str], None]
    sqlite_operational_error: Callable[[], type[OperationalError]]


def _reward_status_ports(ports: AccountProgressionHttpPorts) -> RewardStatusPorts:
    """Adapt the live host ports to the pure reward-status projection."""
    return RewardStatusPorts(
        get_thorn_dew_reward_updates=lambda user_id, after_id, **kwargs: (
            ports.db_module().get_thorn_dew_reward_updates(user_id, after_id, **kwargs)
        ),
        get_db_connection=lambda: ports.get_db_connection(),
        get_ticket_balance=lambda conn, user_id: (
            ports.leisure_ticket().get_ticket_balance(conn, user_id)
        ),
        list_reward_card_skin_inventory=lambda conn, user_id: (
            ports.card_skins().list_reward_card_skin_inventory(conn, user_id)
        ),
        get_xp_reward_updates=lambda conn, user_id, after_id: (
            ports.battle_pass().xp_reward_updates(conn, user_id, after_id)
        ),
        list_reward_title_inventory=lambda user_id: ports.list_reward_title_inventory(user_id),
        load_mod_unlock_state=lambda user_id: ports.load_mod_unlock_state(user_id),
        get_story_progress=lambda user_id: ports.get_story_progress(user_id),
        story_characters=lambda: ports.story_characters(),
        rank_cards_payload=lambda user_id: ports.db_module().rank_cards_payload(user_id),
    )


def install_account_progression_api(
    app: Flask, *, ports: AccountProgressionHttpPorts,
) -> None:
    """Register client-settings and reward-status views in their original order."""
    reward_ports = _reward_status_ports(ports)

    @app.route('/api/client-settings')
    def api_client_settings_get() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        uid, _, error = ports.require_account_json()
        if error:
            return error
        stored = ports.get_client_settings(uid) or {'settings': {}, 'updated_at': ''}
        return jsonify({
            'success': True,
            'settings': stored['settings'],
            'updated_at': stored['updated_at'],
        })

    @app.route('/api/client-settings', methods=['PUT'])
    def api_client_settings_put() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        uid, _, error = ports.require_account_json()
        if error:
            return error
        if not ports.rate_limiter(f'client-settings:{uid}', limit=20, window=60):
            return ports.rate_limit_response('同步过于频繁，请稍后重试', retry_after=60)
        data = request.get_json(silent=True)
        settings = data.get('settings') if isinstance(data, dict) else None
        if not isinstance(settings, dict):
            return ports.json_error('设置格式无效', 400, code='INVALID_CLIENT_SETTINGS')
        if not ports.save_client_settings(uid, settings):
            return ports.json_error('设置内容超出限制', 400, code='CLIENT_SETTINGS_TOO_LARGE')
        stored = ports.get_client_settings(uid) or {'settings': {}, 'updated_at': ''}
        return jsonify({'success': True, 'updated_at': stored['updated_at']})

    @app.route('/api/rewards/status')
    def api_rewards_status() -> ResponseReturnValue:
        """长期奖励统一增量接口：荆露正向流水游标、门票与段位卡库存。"""
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        after_raw = request.args.get('after')
        try:
            after_id = None if after_raw is None else max(0, int(after_raw))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': '奖励游标无效'}), 400
        xp_after_raw = request.args.get('xp_after')
        try:
            xp_after_id = None if xp_after_raw is None else max(0, int(xp_after_raw))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': '奖励游标无效'}), 400
        try:
            payload = ports.run_off_event_loop(
                build_reward_status_payload, reward_ports, user,
                after_id=after_id, xp_after_id=xp_after_id,
            )
            return jsonify(payload)
        except Exception as exc:
            ports.admin_event('error', f'reward status failed: {exc}')
            return jsonify({'success': False, 'error': '奖励信息加载失败'}), 500


def install_achievement_api(app: Flask, *, ports: AchievementHttpPorts) -> None:
    """Register the achievement center view at its legacy host slot."""

    @app.route('/api/achievements')
    def api_achievements() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        lang = str(request.args.get('lang') or session.get('lang') or 'zh').lower()
        if lang not in {'zh', 'en', 'fr', 'ja'}:
            lang = 'zh'
        try:
            achievements = ports.get_user_achievement_center(user.get('id'), lang=lang)
            dew = ports.get_user_thorn_dew_center(user.get('id'))
            titles = ports.get_user_title_center(user.get('id'))
            return jsonify({'success': True, **achievements, 'dew': dew, 'titles': titles})
        except ports.sqlite_operational_error() as exc:
            ports.admin_event('error', f'achievements failed: {exc}')
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'achievements failed: {exc}')
            return jsonify({'success': False, 'error': '成就加载失败'}), 500
