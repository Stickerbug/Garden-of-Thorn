"""Cosmetic shop HTTP routes, installed at their original site by the host."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, MutableMapping
from contextlib import AbstractContextManager
import sqlite3
from types import ModuleType

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_Account = Mapping[str, object]


def install_cosmetics_api(
    app: Flask,
    *,
    db_available: Callable[[], bool],
    db_init_error: Callable[[], str],
    current_account_user: Callable[[], _Account | None],
    get_user_by_id: Callable[[object], _Account | None],
    set_account_session: Callable[[_Account], None],
    auth_user_payload: Callable[[_Account], _Account | None],
    get_db_connection: Callable[[], sqlite3.Connection],
    public_skin_config: Callable[[object], dict[str, object]],
    live_players_lock: Callable[[], AbstractContextManager[object]],
    live_player_items: Callable[[], Iterable[tuple[str, MutableMapping[str, object]]]],
    admin_event: Callable[[str, str], None],
    player_skins: ModuleType,
    eye_styles: ModuleType,
    mouth_styles: ModuleType,
    backgrounds: ModuleType,
    get_card_skin_shop: Callable[[object], tuple[dict[str, object] | None, str | None]],
    refresh_card_skin_shop: Callable[[object], tuple[dict[str, object] | None, str | None]],
    purchase_card_skin_offer: Callable[
        [object, object, object], tuple[dict[str, object] | None, str | None]
    ],
    set_user_card_skin: Callable[
        [object, object], tuple[dict[str, object] | None, str | None]
    ],
    card_skins: ModuleType,
) -> None:

    @app.route('/api/card-skins/shop')
    def api_card_skin_shop():
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            shop, error = get_card_skin_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            return jsonify({'success': True, 'shop': shop})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'card skin shop failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'card skin shop failed: {exc}')
            return jsonify({'success': False, 'error': '读取失败'}), 500


    @app.route('/api/card-skins/shop/refresh', methods=['POST'])
    def api_card_skin_shop_refresh():
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            shop, error = refresh_card_skin_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, 'shop': shop, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'card skin refresh failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'card skin refresh failed: {exc}')
            return jsonify({'success': False, 'error': '刷新失败'}), 500


    @app.route('/api/card-skins/shop/purchase', methods=['POST'])
    def api_card_skin_shop_purchase():
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            result, error = purchase_card_skin_offer(
                user.get('id'), data.get('set_id'), data.get('slot')
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, **(result or {}), 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'card skin purchase failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'card skin purchase failed: {exc}')
            return jsonify({'success': False, 'error': '购买失败'}), 500


    @app.route('/api/card-skins')
    def api_card_skins_inventory():
        """外观页：已拥有列表 + 装备态 + 默认卡背。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            with get_db_connection() as conn:
                payload = card_skins.card_skin_payload(conn, user.get('id'))
            return jsonify({'success': True, **payload})
        except Exception as exc:
            admin_event('error', f'card skins inventory failed: {exc}')
            return jsonify({'success': False, 'error': '读取失败'}), 500


    @app.route('/api/card-skins/equip', methods=['POST'])
    def api_card_skins_equip():
        """装备/卸载（skin_id 传空卸载）。成功后刷新在线会话的 card_skin。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            payload, error = set_user_card_skin(user.get('id'), data.get('skin_id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            equipped = str(fresh.get('card_skin') or '')
            with live_players_lock():
                for sid, player in live_player_items():
                    if player.get('user_id') == user.get('id'):
                        player['card_skin'] = equipped
            return jsonify({'success': True, **payload, 'equipped': equipped, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'card skin equip failed: {exc}')
            return jsonify({'success': False, 'error': '暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'card skin equip failed: {exc}')
            return jsonify({'success': False, 'error': '装备失败'}), 500


    @app.route('/api/player-skins')
    def api_player_skins_inventory() -> ResponseReturnValue:
        """玩家皮肤商店：当前三槽商品组、拥有记录与装备。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            payload, error = player_skins.get_player_skin_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            return jsonify({'success': True, 'shop': payload})
        except Exception as exc:
            admin_event('error', f'player skins inventory failed: {exc}')
            return jsonify({'success': False, 'error': '读取失败'}), 500


    @app.route('/api/player-skins/refresh', methods=['POST'])
    def api_player_skins_refresh() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            payload, error = player_skins.refresh_player_skin_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'player skin refresh failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'player skin refresh failed: {exc}')
            return jsonify({'success': False, 'error': '刷新失败'}), 500


    @app.route('/api/player-skins/purchase', methods=['POST'])
    def api_player_skins_purchase() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            payload, error = player_skins.purchase_player_skin_offer(
                user.get('id'), data.get('set_id'), data.get('slot')
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'player skin purchase failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'player skin purchase failed: {exc}')
            return jsonify({'success': False, 'error': '购买失败'}), 500


    @app.route('/api/player-skins/equip', methods=['POST'])
    def api_player_skins_equip() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            with get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                error = player_skins.equip_player_skin(conn, user.get('id'), data.get('skin_id'))
                if error:
                    conn.rollback()
                    return jsonify({'success': False, 'error': error}), 400
                conn.commit()
            payload, shop_error = player_skins.get_player_skin_shop(user.get('id'))
            if shop_error:
                return jsonify({'success': False, 'error': shop_error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            normalized_skin = public_skin_config(fresh.get('skin'))
            with live_players_lock():
                for sid, player in live_player_items():
                    if player.get('user_id') == user.get('id'):
                        player['skin'] = normalized_skin
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'player skin equip failed: {exc}')
            return jsonify({'success': False, 'error': '暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'player skin equip failed: {exc}')
            return jsonify({'success': False, 'error': '装备失败'}), 500


    @app.route('/api/eye-styles')
    def api_eye_styles_inventory() -> ResponseReturnValue:
        """眼睛商店：三槽商品组、永久拥有记录与当前装备。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            payload, error = eye_styles.get_eye_style_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            return jsonify({'success': True, 'shop': payload})
        except Exception as exc:
            admin_event('error', f'eye styles inventory failed: {exc}')
            return jsonify({'success': False, 'error': '读取失败'}), 500


    @app.route('/api/eye-styles/refresh', methods=['POST'])
    def api_eye_styles_refresh() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            payload, error = eye_styles.refresh_eye_style_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'eye style refresh failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'eye style refresh failed: {exc}')
            return jsonify({'success': False, 'error': '刷新失败'}), 500


    @app.route('/api/eye-styles/purchase', methods=['POST'])
    def api_eye_styles_purchase() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            payload, error = eye_styles.purchase_eye_style_offer(
                user.get('id'), data.get('set_id'), data.get('slot')
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'eye style purchase failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'eye style purchase failed: {exc}')
            return jsonify({'success': False, 'error': '购买失败'}), 500


    @app.route('/api/eye-styles/equip', methods=['POST'])
    def api_eye_styles_equip() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            with get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                error = eye_styles.equip_eye_style(conn, user.get('id'), data.get('eye_shape'))
                if error:
                    conn.rollback()
                    return jsonify({'success': False, 'error': error}), 400
                conn.commit()
            payload, shop_error = eye_styles.get_eye_style_shop(user.get('id'))
            if shop_error:
                return jsonify({'success': False, 'error': shop_error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            normalized_skin = public_skin_config(fresh.get('skin'))
            with live_players_lock():
                for sid, player in live_player_items():
                    if player.get('user_id') == user.get('id'):
                        player['skin'] = normalized_skin
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'eye style equip failed: {exc}')
            return jsonify({'success': False, 'error': '暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'eye style equip failed: {exc}')
            return jsonify({'success': False, 'error': '装备失败'}), 500


    @app.route('/api/mouth-styles')
    def api_mouth_styles_inventory() -> ResponseReturnValue:
        """嘴型商店：三槽商品组、永久拥有记录与当前装备。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            payload, error = mouth_styles.get_mouth_style_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            return jsonify({'success': True, 'shop': payload})
        except Exception as exc:
            admin_event('error', f'mouth styles inventory failed: {exc}')
            return jsonify({'success': False, 'error': '读取失败'}), 500


    @app.route('/api/mouth-styles/refresh', methods=['POST'])
    def api_mouth_styles_refresh() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            payload, error = mouth_styles.refresh_mouth_style_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'mouth style refresh failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'mouth style refresh failed: {exc}')
            return jsonify({'success': False, 'error': '刷新失败'}), 500


    @app.route('/api/mouth-styles/purchase', methods=['POST'])
    def api_mouth_styles_purchase() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            payload, error = mouth_styles.purchase_mouth_style_offer(
                user.get('id'), data.get('set_id'), data.get('slot')
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'mouth style purchase failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'mouth style purchase failed: {exc}')
            return jsonify({'success': False, 'error': '购买失败'}), 500


    @app.route('/api/mouth-styles/equip', methods=['POST'])
    def api_mouth_styles_equip() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            with get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                error = mouth_styles.equip_mouth_style(conn, user.get('id'), data.get('mouth_shape'))
                if error:
                    conn.rollback()
                    return jsonify({'success': False, 'error': error}), 400
                conn.commit()
            payload, shop_error = mouth_styles.get_mouth_style_shop(user.get('id'))
            if shop_error:
                return jsonify({'success': False, 'error': shop_error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            normalized_skin = public_skin_config(fresh.get('skin'))
            with live_players_lock():
                for sid, player in live_player_items():
                    if player.get('user_id') == user.get('id'):
                        player['skin'] = normalized_skin
            return jsonify({'success': True, 'shop': payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'mouth style equip failed: {exc}')
            return jsonify({'success': False, 'error': '暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'mouth style equip failed: {exc}')
            return jsonify({'success': False, 'error': '装备失败'}), 500


    @app.route('/api/backgrounds')
    def api_backgrounds() -> ResponseReturnValue:
        """主题与战斗背景目录、拥有记录和当前装备；游客返回默认目录。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        try:
            with get_db_connection() as conn:
                payload = backgrounds.get_background_payload(conn, user.get('id') if user else None)
            return jsonify({'success': True, **payload})
        except Exception as exc:
            admin_event('error', f'background inventory failed: {exc}')
            return jsonify({'success': False, 'error': '读取失败'}), 500


    @app.route('/api/backgrounds/purchase', methods=['POST'])
    def api_backgrounds_purchase() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            payload, error = backgrounds.purchase_background(
                user.get('id'), data.get('kind'), data.get('set_id'), data.get('slot'),
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, **payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'background purchase failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'background purchase failed: {exc}')
            return jsonify({'success': False, 'error': '购买失败'}), 500


    @app.route('/api/backgrounds/refresh', methods=['POST'])
    def api_backgrounds_refresh() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            payload, error = backgrounds.refresh_background_shop(user.get('id'), data.get('kind'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, **payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'background refresh failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'background refresh failed: {exc}')
            return jsonify({'success': False, 'error': '刷新失败'}), 500


    @app.route('/api/backgrounds/equip', methods=['POST'])
    def api_backgrounds_equip() -> ResponseReturnValue:
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            with get_db_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                error = backgrounds.equip_background(
                    conn, user.get('id'), data.get('kind'), data.get('background_id'),
                )
                if error:
                    conn.rollback()
                    return jsonify({'success': False, 'error': error}), 400
                conn.commit()
                payload = backgrounds.get_background_payload(conn, user.get('id'))
            fresh = get_user_by_id(user.get('id')) or user
            set_account_session(fresh)
            return jsonify({'success': True, **payload, 'user': auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            admin_event('error', f'background equip failed: {exc}')
            return jsonify({'success': False, 'error': '暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            admin_event('error', f'background equip failed: {exc}')
            return jsonify({'success': False, 'error': '装备失败'}), 500
