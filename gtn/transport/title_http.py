"""Title HTTP handlers, registered on the host at their original slots."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol, TypedDict

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_Account = Mapping[str, object]
_Payload = dict[str, object]
_TitleResult = tuple[_Payload | None, str | None]


class _TitleEditorActor(TypedDict):
    user_id: int
    username: str
    role_type: str
    ip: str


class _CatalogReceipt(TypedDict):
    revision_id: int
    affected_user_ids: list[int]


_CatalogResult = tuple[_CatalogReceipt | None, str | None]


class _EditorActor(Protocol):
    def __call__(self, *, require_admin: bool = False) -> _TitleEditorActor | None: ...


class _RateLimiter(Protocol):
    def __call__(self, key: str, /, *, limit: int, window: int) -> bool: ...


class _WorkspaceReader(Protocol):
    def __call__(self, user_id: int, /, *, history_limit: int) -> _Payload: ...


class _DraftDiscarder(Protocol):
    def __call__(self, user_id: int, /, *, actor: _TitleEditorActor) -> bool: ...


class _DraftPublisher(Protocol):
    def __call__(self, user_id: int, /, *, actor: _TitleEditorActor, message: object) -> _CatalogResult: ...


class _CatalogRollback(Protocol):
    def __call__(
        self, user_id: int, revision_id: object, /, *, actor: _TitleEditorActor, message: object,
    ) -> _CatalogResult: ...


class _StyleParser(Protocol):
    def __call__(self, markup: str, /, *, fallback_color: str) -> _Payload: ...


@dataclass(frozen=True)
class _AccountTitleHttpPorts:
    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    current_account_user: Callable[[], _Account | None]
    get_user_by_id: Callable[[object], _Account | None]
    set_account_session: Callable[[_Account], None]
    auth_user_payload: Callable[[_Account], _Payload | None]
    refresh_online_user_titles: Callable[[object], None]
    admin_event: Callable[[str, str], None]


@dataclass(frozen=True)
class TitleHttpPorts(_AccountTitleHttpPorts):
    set_user_equipped_titles: Callable[[object, list[object]], _TitleResult]
    set_user_title_name_style: Callable[[object, object, object], _TitleResult]
    title_editor_actor: _EditorActor
    title_editor_csrf_token: Callable[[], str]
    title_editor_csrf_valid: Callable[[], bool]
    rate_limiter: _RateLimiter
    get_title_editor_workspace: _WorkspaceReader
    discard_title_editor_draft: _DraftDiscarder
    save_title_editor_draft: Callable[[int, object, object], _TitleResult]
    publish_title_editor_draft: _DraftPublisher
    rollback_title_catalog_revision: _CatalogRollback
    title_color_tokens: Callable[[], Iterable[str]]
    parse_title_style: _StyleParser
    title_style_plain_text: Callable[[_Payload], str]
    title_style_fallback_color: Callable[[_Payload], str]
    title_style_json: Callable[[_Payload], str]


@dataclass(frozen=True)
class TitleShopHttpPorts(_AccountTitleHttpPorts):
    get_user_title_shop: Callable[[object], _TitleResult]
    refresh_user_title_shop: Callable[[object], _TitleResult]
    set_user_title_shop_locked: Callable[[object, bool], _TitleResult]
    purchase_user_title_shop_offer: Callable[[object, object, object], _TitleResult]


def install_title_api(app: Flask, *, ports: TitleHttpPorts) -> None:
    """Register account-title mutations and editor routes before community routes."""

    @app.route('/api/titles/equip', methods=['POST'])
    def api_titles_equip() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        title_ids = data.get('title_ids')
        if not isinstance(title_ids, list):
            return jsonify({'success': False, 'error': '称号顺序格式错误'}), 400
        try:
            center, error = ports.set_user_equipped_titles(user.get('id'), title_ids)
            if error:
                return jsonify({'success': False, 'error': error}), 400
            ports.refresh_online_user_titles(user.get('id'))
            fresh = ports.get_user_by_id(user.get('id')) or user
            ports.set_account_session(fresh)
            return jsonify({
                'success': True,
                'titles': center,
                'user': ports.auth_user_payload(fresh),
            })
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'title equip failed: {exc}')
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'title equip failed: {exc}')
            return jsonify({'success': False, 'error': '称号设置失败'}), 500


    @app.route('/api/titles/name-style', methods=['POST'])
    def api_titles_name_style() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            center, error = ports.set_user_title_name_style(
                user.get('id'), data.get('title_id') or '', data.get('segment_id') or ''
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            ports.refresh_online_user_titles(user.get('id'))
            fresh = ports.get_user_by_id(user.get('id')) or user
            ports.set_account_session(fresh)
            return jsonify({
                'success': True,
                'titles': center,
                'user': ports.auth_user_payload(fresh),
            })
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'title name style failed: {exc}')
            return jsonify({'success': False, 'error': '后台暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'title name style failed: {exc}')
            return jsonify({'success': False, 'error': '昵称颜色设置失败'}), 500


    @app.route('/api/title-editor/workspace')
    def api_title_editor_workspace() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        actor = ports.title_editor_actor()
        if not actor:
            return jsonify({'success': False, 'error': '权限不足'}), 403
        try:
            workspace = ports.get_title_editor_workspace(actor['user_id'], history_limit=80)
            return jsonify({
                'success': True,
                'workspace': workspace,
                'csrf_token': ports.title_editor_csrf_token(),
                'permissions': {
                    'can_edit': True,
                    'can_publish': actor['role_type'] == 'admin',
                    'can_rollback': actor['role_type'] == 'admin',
                },
                'actor': {
                    'username': actor['username'],
                    'role_type': actor['role_type'],
                },
                'color_tokens': list(ports.title_color_tokens()),
            })
        except Exception as exc:
            ports.admin_event('error', f'title editor workspace failed: {exc}')
            return jsonify({'success': False, 'error': '称号目录加载失败'}), 500


    @app.route('/api/title-editor/preview', methods=['POST'])
    def api_title_editor_preview() -> ResponseReturnValue:
        actor = ports.title_editor_actor()
        if not actor:
            return jsonify({'success': False, 'error': '权限不足'}), 403
        if not ports.title_editor_csrf_valid():
            return jsonify({'success': False, 'error': '安全令牌已失效，请刷新页面'}), 403
        data = request.get_json(silent=True) or {}
        markup = str(data.get('style_markup') or '')
        if len(markup) > 1000:
            return jsonify({'success': False, 'error': '样式语法过长'}), 400
        try:
            style = ports.parse_title_style(markup, fallback_color=str(data.get('fallback_color') or 'neutral'))
        except ValueError as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        return jsonify({
            'success': True,
            'style': style,
            'name': ports.title_style_plain_text(style),
            'color': ports.title_style_fallback_color(style),
            'style_json': ports.title_style_json(style),
        })


    @app.route('/api/title-editor/draft', methods=['POST', 'DELETE'])
    def api_title_editor_draft() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        actor = ports.title_editor_actor()
        if not actor:
            return jsonify({'success': False, 'error': '权限不足'}), 403
        if not ports.title_editor_csrf_valid():
            return jsonify({'success': False, 'error': '安全令牌已失效，请刷新页面'}), 403
        if request.method == 'DELETE':
            try:
                discarded = ports.discard_title_editor_draft(actor['user_id'], actor=actor)
                return jsonify({'success': True, 'discarded': bool(discarded)})
            except Exception as exc:
                ports.admin_event('error', f'title editor discard failed: {exc}')
                return jsonify({'success': False, 'error': '放弃草稿失败'}), 500
        if not ports.rate_limiter(f'title-editor-draft:{actor["user_id"]}', limit=120, window=60):
            return jsonify({'success': False, 'error': '保存过于频繁，请稍后重试'}), 429
        data = request.get_json(silent=True) or {}
        try:
            draft, error = ports.save_title_editor_draft(
                actor['user_id'], data.get('base_revision_id'), data.get('catalog')
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            return jsonify({'success': True, 'draft': draft})
        except Exception as exc:
            ports.admin_event('error', f'title editor draft save failed: {exc}')
            return jsonify({'success': False, 'error': '草稿保存失败'}), 500


    @app.route('/api/title-editor/publish', methods=['POST'])
    def api_title_editor_publish() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        actor = ports.title_editor_actor(require_admin=True)
        if not actor:
            return jsonify({'success': False, 'error': '仅管理员可以发布'}), 403
        if not ports.title_editor_csrf_valid():
            return jsonify({'success': False, 'error': '安全令牌已失效，请刷新页面'}), 403
        if not ports.rate_limiter(f'title-editor-publish:{actor["user_id"]}', limit=10, window=3600):
            ports.admin_event('security', f'title editor publish rate limited for {actor["username"]}')
            return jsonify({'success': False, 'error': '一小时内发布次数过多，请稍后再试'}), 429
        data = request.get_json(silent=True) or {}
        if str(data.get('confirm') or '').lower() != 'publish':
            return jsonify({'success': False, 'error': '缺少发布确认'}), 400
        try:
            result, error = ports.publish_title_editor_draft(
                actor['user_id'], actor=actor, message=data.get('message') or ''
            )
            if error:
                return jsonify({'success': False, 'error': error}), 409 if '其他人' in error else 400
            for user_id in result.get('affected_user_ids') or []:
                ports.refresh_online_user_titles(user_id)
            ports.admin_event(
                'security',
                f'title catalog revision {result.get("revision_id")} published by {actor["username"]}',
            )
            return jsonify({'success': True, 'result': result})
        except Exception as exc:
            ports.admin_event('error', f'title editor publish failed: {exc}')
            return jsonify({'success': False, 'error': '发布失败，线上目录未改变'}), 500


    @app.route('/api/title-editor/rollback', methods=['POST'])
    def api_title_editor_rollback() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        actor = ports.title_editor_actor(require_admin=True)
        if not actor:
            return jsonify({'success': False, 'error': '仅管理员可以回退'}), 403
        if not ports.title_editor_csrf_valid():
            return jsonify({'success': False, 'error': '安全令牌已失效，请刷新页面'}), 403
        if not ports.rate_limiter(f'title-editor-rollback:{actor["user_id"]}', limit=6, window=3600):
            ports.admin_event('security', f'title editor rollback rate limited for {actor["username"]}')
            return jsonify({'success': False, 'error': '一小时内回退次数过多，请稍后再试'}), 429
        data = request.get_json(silent=True) or {}
        if str(data.get('confirm') or '').lower() != 'rollback':
            return jsonify({'success': False, 'error': '缺少回退确认'}), 400
        try:
            result, error = ports.rollback_title_catalog_revision(
                actor['user_id'], data.get('revision_id'), actor=actor,
                message=data.get('message') or '',
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            for user_id in result.get('affected_user_ids') or []:
                ports.refresh_online_user_titles(user_id)
            ports.admin_event(
                'security',
                f'title catalog revision {result.get("revision_id")} rollback published by {actor["username"]}',
            )
            return jsonify({'success': True, 'result': result})
        except Exception as exc:
            ports.admin_event('error', f'title editor rollback failed: {exc}')
            return jsonify({'success': False, 'error': '回退失败，线上目录未改变'}), 500


def install_title_shop_api(app: Flask, *, ports: TitleShopHttpPorts) -> None:
    """Register title shop routes between community and card-skin shop routes."""

    @app.route('/api/title-shop')
    def api_title_shop() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            shop, error = ports.get_user_title_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            return jsonify({'success': True, 'shop': shop})
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'title shop load failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'title shop load failed: {exc}')
            return jsonify({'success': False, 'error': '商店加载失败'}), 500


    @app.route('/api/title-shop/refresh', methods=['POST'])
    def api_title_shop_refresh() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        try:
            shop, error = ports.refresh_user_title_shop(user.get('id'))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            fresh = ports.get_user_by_id(user.get('id')) or user
            ports.set_account_session(fresh)
            return jsonify({'success': True, 'shop': shop, 'user': ports.auth_user_payload(fresh)})
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'title shop refresh failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'title shop refresh failed: {exc}')
            return jsonify({'success': False, 'error': '刷新商店失败'}), 500


    @app.route('/api/title-shop/lock', methods=['POST'])
    def api_title_shop_lock() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            shop, error = ports.set_user_title_shop_locked(user.get('id'), bool(data.get('locked')))
            if error:
                return jsonify({'success': False, 'error': error}), 400
            return jsonify({'success': True, 'shop': shop})
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'title shop lock failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'title shop lock failed: {exc}')
            return jsonify({'success': False, 'error': '锁定商店失败'}), 500


    @app.route('/api/title-shop/purchase', methods=['POST'])
    def api_title_shop_purchase() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'error': ports.db_init_error()}), 503
        user = ports.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        data = request.get_json(silent=True) or {}
        try:
            result, error = ports.purchase_user_title_shop_offer(
                user.get('id'), data.get('set_id'), data.get('slot')
            )
            if error:
                return jsonify({'success': False, 'error': error}), 400
            ports.refresh_online_user_titles(user.get('id'))
            fresh = ports.get_user_by_id(user.get('id')) or user
            ports.set_account_session(fresh)
            return jsonify({
                'success': True,
                **(result or {}),
                'user': ports.auth_user_payload(fresh),
            })
        except sqlite3.OperationalError as exc:
            ports.admin_event('error', f'title shop purchase failed: {exc}')
            return jsonify({'success': False, 'error': '商店暂时不可用，请稍后再试'}), 503
        except Exception as exc:
            ports.admin_event('error', f'title shop purchase failed: {exc}')
            return jsonify({'success': False, 'error': '购买失败'}), 500
