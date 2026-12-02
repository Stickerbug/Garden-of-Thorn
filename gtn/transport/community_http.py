"""Community HTTP routes. The host installs three groups in their original order."""
from __future__ import annotations

from collections.abc import Callable, Mapping
import sqlite3
from typing import Protocol, TypedDict

from flask import Flask, Response, jsonify, render_template, request
from flask.typing import ResponseReturnValue

from gtn.application.community_ops import (
    CommunityOpsError,
    cast_community_poll_vote,
    create_community_announcement,
    create_community_chain,
    create_community_poll,
    get_community_feed,
    join_community_chain,
    list_community_ops_workspace,
    mark_community_feed_read,
    mutate_community_announcement,
    mutate_community_chain,
    mutate_community_poll,
)


class CommunityActor(TypedDict):
    user_id: int
    username: str
    role_type: str
    ip: str


class RateLimiter(Protocol):
    def __call__(self, key: str, *, limit: int, window: int) -> bool: ...


AccountReader = Callable[[], Mapping[str, object] | None]
ActorReader = Callable[[], CommunityActor | None]
RequiredAccount = Callable[[], tuple[int | None, str | None, ResponseReturnValue | None]]


def install_community_page(
    app: Flask,
    *,
    title_editor_actor: ActorReader,
    static_version: Callable[[], str],
) -> None:
    @app.route('/community-ops')
    def community_ops_page() -> ResponseReturnValue:
        actor = title_editor_actor()
        if not actor:
            return 'Forbidden', 403
        return render_template(
            'community_ops.html',
            static_version=static_version(),
            actor_username=actor.get('username') or '',
            actor_role=actor.get('role_type') or '',
        )


def install_changelog_api(
    app: Flask,
    *,
    db_available: Callable[[], bool],
    current_account_user: AccountReader,
    community_csrf_token: Callable[[], str],
    changelog_version: Callable[[], str],
    read_changelog_items: Callable[[str | int], list[dict[str, str]]],
) -> None:
    @app.route('/api/changelog')
    def api_changelog() -> Response:
        version = changelog_version()
        user = current_account_user() if db_available() else None
        if db_available():
            feed = get_community_feed(user.get('id') if user else None, include_activities=False)
        else:
            feed = {'announcements': [], 'viewer': {'authenticated': False, 'read': {}}}
        response = jsonify({
            'success': True,
            'version': version,
            'items': read_changelog_items(request.args.get('limit', 20)),
            'announcements': feed.get('announcements') or [],
            'viewer': feed.get('viewer') or {},
            'csrf_token': community_csrf_token() if user else '',
        })
        # The browser keeps the changelog in localStorage under its content hash.
        # Do not let an HTTP cache from an older deployment replace that copy.
        response.headers['Cache-Control'] = 'private, no-store, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['X-GTN-Changelog-Version'] = version
        return response


def _community_json(payload: Mapping[str, object], status: int = 200) -> Response:
    response = jsonify(payload)
    response.status_code = int(status)
    response.headers['Cache-Control'] = 'private, no-store, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    return response


def _community_error(exc: Exception) -> Response:
    if isinstance(exc, CommunityOpsError):
        return _community_json({
            'success': False,
            'error': exc.message,
            'code': exc.code,
        }, exc.status)
    if isinstance(exc, sqlite3.OperationalError) and 'locked' in str(exc).lower():
        return _community_json({
            'success': False,
            'error': '社区功能暂时繁忙，请稍后再试',
            'code': 'DATABASE_BUSY',
        }, 503)
    raise exc


def _community_request_object() -> dict[str, object]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise CommunityOpsError('INVALID_REQUEST', '请求内容必须是对象')
    return data


def _community_boolean(data: Mapping[str, object], key: str, *, default: bool = False) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise CommunityOpsError('INVALID_REQUEST', f'{key}必须是布尔值')
    return value


def install_community_api(
    app: Flask,
    *,
    db_available: Callable[[], bool],
    db_init_error: Callable[[], str],
    current_account_user: AccountReader,
    require_account_json: RequiredAccount,
    title_editor_actor: ActorReader,
    community_csrf_token: Callable[[], str],
    community_csrf_valid: Callable[[], bool],
    community_ops_csrf_token: Callable[[], str],
    community_ops_csrf_valid: Callable[[], bool],
    rate_limiter: RateLimiter,
    client_ip: Callable[[], str],
) -> None:
    def _community_ops_actor() -> CommunityActor:
        actor = title_editor_actor()
        if not actor:
            raise CommunityOpsError('FORBIDDEN', '权限不足', 403)
        if not community_ops_csrf_valid():
            raise CommunityOpsError('CSRF_FAILED', '安全令牌已失效，请刷新页面', 403)
        return actor


    @app.route('/api/community/feed')
    def api_community_feed() -> Response:
        if not db_available():
            return _community_json({'success': False, 'error': db_init_error()}, 503)
        user = current_account_user()
        user_id = user.get('id') if user else None
        try:
            actor = title_editor_actor() if user else None
            feed = get_community_feed(user_id, can_manage=bool(actor))
            return _community_json({
                'success': True,
                **feed,
                'csrf_token': community_csrf_token() if user else '',
            })
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/read', methods=['POST'])
    def api_community_read() -> ResponseReturnValue:
        user_id, _, error = require_account_json()
        if error:
            return error
        if not community_csrf_valid():
            return _community_json({
                'success': False,
                'error': '安全令牌已失效，请刷新公告',
                'code': 'CSRF_FAILED',
            }, 403)
        if not rate_limiter(f'community-read-user:{user_id}', limit=30, window=60):
            return _community_json({
                'success': False,
                'error': '操作过于频繁',
                'code': 'RATE_LIMITED',
            }, 429)
        try:
            data = _community_request_object()
            content_types = data.get('types')
            if content_types is not None:
                if not isinstance(content_types, list) or any(
                    str(value) not in {'announcement', 'poll', 'chain'} for value in content_types
                ):
                    raise CommunityOpsError('INVALID_REQUEST', '已读内容类型无效')
            feed = mark_community_feed_read(user_id, content_types=content_types)
            return _community_json({
                'success': True,
                'viewer': feed.get('viewer') or {},
            })
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/polls/<int:poll_id>/vote', methods=['POST'])
    def api_community_poll_vote(poll_id: int) -> ResponseReturnValue:
        user_id, _, error = require_account_json()
        if error:
            return error
        if not community_csrf_valid():
            return _community_json({
                'success': False,
                'error': '安全令牌已失效，请刷新公告',
                'code': 'CSRF_FAILED',
            }, 403)
        if not rate_limiter(f'community-vote-user:{user_id}', limit=20, window=60):
            return _community_json({'success': False, 'error': '操作过于频繁', 'code': 'RATE_LIMITED'}, 429)
        if not rate_limiter(f'community-vote-ip:{client_ip()}', limit=60, window=60):
            return _community_json({'success': False, 'error': '操作过于频繁', 'code': 'RATE_LIMITED'}, 429)
        try:
            data = _community_request_object()
            poll, duplicate = cast_community_poll_vote(user_id, poll_id, data.get('option_id'))
            return _community_json({
                'success': True,
                'duplicate': bool(duplicate),
                'poll': poll,
            })
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/ops/workspace')
    def api_community_ops_workspace() -> Response:
        if not db_available():
            return _community_json({'success': False, 'error': db_init_error()}, 503)
        actor = title_editor_actor()
        if not actor:
            return _community_json({'success': False, 'error': '权限不足', 'code': 'FORBIDDEN'}, 403)
        try:
            workspace = list_community_ops_workspace(audit_limit=120)
            workspace.pop('changelog_drafts', None)
            return _community_json({
                'success': True,
                'workspace': workspace,
                'csrf_token': community_ops_csrf_token(),
                'actor': {
                    'username': actor['username'],
                    'role_type': actor['role_type'],
                },
                'permissions': {
                    'can_manage_announcements': True,
                    'can_manage_polls': True,
                    'can_manage_chains': True,
                    'can_manage_changelog_drafts': False,
                },
            })
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/ops/announcements', methods=['POST'])
    def api_community_ops_create_announcement() -> Response:
        try:
            actor = _community_ops_actor()
            if not rate_limiter(f'community-ops-announcement:{actor["user_id"]}', limit=30, window=3600):
                raise CommunityOpsError('RATE_LIMITED', '一小时内公告操作次数过多', 429)
            data = _community_request_object()
            if _community_boolean(data, 'changelog_draft'):
                raise CommunityOpsError('CHANGELOG_DISABLED', '运营后台不支持更新日志操作', 403)
            announcement = create_community_announcement(
                actor,
                title=data.get('title'),
                body=data.get('body'),
                starts_at=data.get('starts_at'),
                ends_at=data.get('ends_at'),
                pinned=_community_boolean(data, 'pinned'),
                publish=_community_boolean(data, 'publish'),
                changelog_draft=False,
            )
            return _community_json({'success': True, 'announcement': announcement}, 201)
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/ops/announcements/<int:announcement_id>/action', methods=['POST'])
    def api_community_ops_announcement_action(announcement_id: int) -> Response:
        try:
            actor = _community_ops_actor()
            if not rate_limiter(f'community-ops-announcement:{actor["user_id"]}', limit=30, window=3600):
                raise CommunityOpsError('RATE_LIMITED', '一小时内公告操作次数过多', 429)
            data = _community_request_object()
            announcement, duplicate = mutate_community_announcement(
                actor,
                announcement_id,
                data.get('action'),
                starts_at=data.get('starts_at'),
                ends_at=data.get('ends_at'),
            )
            return _community_json({
                'success': True,
                'duplicate': bool(duplicate),
                'announcement': announcement,
            })
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/ops/polls', methods=['POST'])
    def api_community_ops_create_poll() -> Response:
        try:
            actor = _community_ops_actor()
            if not rate_limiter(f'community-ops-poll:{actor["user_id"]}', limit=20, window=3600):
                raise CommunityOpsError('RATE_LIMITED', '一小时内投票操作次数过多', 429)
            data = _community_request_object()
            poll = create_community_poll(
                actor,
                question=data.get('question'),
                options=data.get('options'),
                starts_at=data.get('starts_at'),
                ends_at=data.get('ends_at'),
                reminder_hours=data.get('reminder_hours', 24),
                publish=_community_boolean(data, 'publish'),
            )
            return _community_json({'success': True, 'poll': poll}, 201)
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/ops/polls/<int:poll_id>/action', methods=['POST'])
    def api_community_ops_poll_action(poll_id: int) -> Response:
        try:
            actor = _community_ops_actor()
            if not rate_limiter(f'community-ops-poll:{actor["user_id"]}', limit=20, window=3600):
                raise CommunityOpsError('RATE_LIMITED', '一小时内投票操作次数过多', 429)
            data = _community_request_object()
            poll, duplicate = mutate_community_poll(
                actor,
                poll_id,
                data.get('action'),
                starts_at=data.get('starts_at'),
                ends_at=data.get('ends_at'),
            )
            return _community_json({
                'success': True,
                'duplicate': bool(duplicate),
                'poll': poll,
            })
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/chains/<int:chain_id>/join', methods=['POST'])
    def api_community_chain_join(chain_id: int) -> ResponseReturnValue:
        user_id, _, error = require_account_json()
        if error:
            return error
        if not community_csrf_valid():
            return _community_json({
                'success': False,
                'error': '安全令牌已失效，请刷新公告',
                'code': 'CSRF_FAILED',
            }, 403)
        if not rate_limiter(f'community-chain-join-user:{user_id}', limit=20, window=60):
            return _community_json({'success': False, 'error': '操作过于频繁', 'code': 'RATE_LIMITED'}, 429)
        if not rate_limiter(f'community-chain-join-ip:{client_ip()}', limit=60, window=60):
            return _community_json({'success': False, 'error': '操作过于频繁', 'code': 'RATE_LIMITED'}, 429)
        try:
            data = _community_request_object()
            chain, duplicate = join_community_chain(
                user_id,
                chain_id,
                data.get('content'),
            )
            return _community_json({
                'success': True,
                'duplicate': bool(duplicate),
                'chain': chain,
            })
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/ops/chains', methods=['POST'])
    def api_community_ops_create_chain() -> Response:
        try:
            actor = _community_ops_actor()
            if not rate_limiter(f'community-ops-chain:{actor["user_id"]}', limit=20, window=3600):
                raise CommunityOpsError('RATE_LIMITED', '一小时内接龙操作次数过多', 429)
            data = _community_request_object()
            chain = create_community_chain(
                actor,
                title=data.get('title'),
                description=data.get('description'),
                starts_at=data.get('starts_at'),
                ends_at=data.get('ends_at'),
                publish=_community_boolean(data, 'publish'),
            )
            return _community_json({'success': True, 'chain': chain}, 201)
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/ops/chains/<int:chain_id>/action', methods=['POST'])
    def api_community_ops_chain_action(chain_id: int) -> Response:
        try:
            actor = _community_ops_actor()
            if not rate_limiter(f'community-ops-chain:{actor["user_id"]}', limit=20, window=3600):
                raise CommunityOpsError('RATE_LIMITED', '一小时内接龙操作次数过多', 429)
            data = _community_request_object()
            chain, duplicate = mutate_community_chain(
                actor,
                chain_id,
                data.get('action'),
                starts_at=data.get('starts_at'),
                ends_at=data.get('ends_at'),
            )
            return _community_json({
                'success': True,
                'duplicate': bool(duplicate),
                'chain': chain,
            })
        except Exception as exc:
            return _community_error(exc)


    @app.route('/api/community/ops/changelog-drafts/<int:draft_id>/action', methods=['POST'])
    def api_community_ops_changelog_draft_action(draft_id: int) -> Response:
        try:
            _community_ops_actor()
            raise CommunityOpsError('CHANGELOG_DISABLED', '运营后台不支持更新日志操作', 403)
        except Exception as exc:
            return _community_error(exc)
