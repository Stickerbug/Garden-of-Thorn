"""Main public-feedback HTTP routes, installed at their original host slot."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import sqlite3
from typing import Protocol, TypedDict

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


class FeedbackAccount(TypedDict, total=False):
    id: int


UserId = int | None
RequiredAccount = Callable[[], tuple[UserId, str | None, ResponseReturnValue | None]]
Payload = dict[str, object]


class PublicFeedbackService(Protocol):
    """Only the operations, constants and error type used by these routes."""

    @property
    def PublicFeedbackError(self) -> type[ValueError]: ...
    @property
    def PUBLIC_ISSUE_PAGE_SIZE(self) -> int: ...
    @property
    def ISSUE_TITLE_MAX(self) -> int: ...
    @property
    def ISSUE_BODY_MAX(self) -> int: ...
    @property
    def COMMENT_MAX(self) -> int: ...
    @property
    def PRIVATE_MAX(self) -> int: ...

    def viewer_has_internal_issues(self, viewer_id: UserId, /) -> bool: ...
    def public_feedback_author_unread_count(self, user_id: UserId, /) -> int: ...
    def public_feedback_staff_unread_count(self) -> int: ...
    def public_feedback_watcher_unread_count(self, user_id: UserId, /) -> int: ...
    def public_feedback_notifications(self, user_id: UserId, /, *, limit: str | int) -> Payload: ...
    def list_public_issues(
        self, viewer_id: UserId, /, *, kind: str, status: str, search: str,
        include_hidden: bool, sort: str, page: str | int, per_page: str | int,
    ) -> Payload: ...
    def get_public_issue(self, viewer_id: UserId, issue_id: int, /, *, include_hidden: bool) -> Payload: ...
    def create_public_issue(
        self, user_id: UserId, /, *, kind: str, title: str, body: str, replay_id: str | None,
        game_version: str, normalized_body: str, risk_level: int,
    ) -> Payload: ...
    def post_public_comment(
        self, user_id: UserId, issue_id: int, body: str, /, *,
        normalized_body: str, risk_level: int, parent_comment_id: object,
    ) -> Payload: ...
    def edit_public_comment(
        self, user_id: UserId, comment_id: int, body: str, /, *, normalized_body: str, risk_level: int,
    ) -> Payload: ...
    def remove_public_comment(self, user_id: UserId, comment_id: int, /) -> Payload: ...
    def toggle_public_vote(self, user_id: UserId, issue_id: int, /) -> Payload: ...
    def toggle_public_watch(self, user_id: UserId, issue_id: int, /) -> Payload: ...
    def submit_public_reopen_request(
        self, user_id: UserId, issue_id: int, message: str, /, *, replay_id: str | None,
    ) -> Payload: ...
    def list_public_issue_private(self, user_id: UserId, issue_id: int, /) -> Payload: ...
    def send_public_issue_private(
        self, user_id: UserId, issue_id: int, message: str, /, *, normalized_message: str, risk_level: int,
    ) -> Payload: ...
    def mark_public_feedback_read(self, user_id: UserId, issue_id: int, /) -> Payload: ...
    def set_public_issue_status(self, user_id: UserId, issue_id: int, status: object, /, *, reason: object) -> Payload: ...
    def set_public_issue_priority(
        self, user_id: UserId, issue_id: int, /, *, priority: object, pinned: object, sort_order: object,
    ) -> Payload: ...
    def set_public_issue_tags(self, user_id: UserId, issue_id: int, tags: object, /) -> Payload: ...
    def link_public_issues(
        self, user_id: UserId, issue_id: int, to_issue_id: object, /, *, relation: object, note: object,
    ) -> Payload: ...
    def unlink_public_issue(self, user_id: UserId, link_id: int, /) -> Payload: ...
    def set_public_issue_fix_version(self, user_id: UserId, issue_id: int, fix_version: object, /) -> Payload: ...
    def review_public_reopen_request(
        self, user_id: UserId, request_id: int, action: object, /, *, reason: object, reopen_status: object,
    ) -> Payload: ...
    def hide_public_issue(self, user_id: UserId, issue_id: int, /, *, hidden: bool) -> Payload: ...
    def hide_public_comment(self, user_id: UserId, comment_id: int, /, *, hidden: bool) -> Payload: ...
    def _add_staff_note(self, user_id: UserId, issue_id: int, note: object, /) -> Payload: ...
    def invalidate_public_vote(
        self, user_id: UserId, issue_id: int, target_user_id: int, /, *, restore: bool,
    ) -> Payload: ...


class MuteError(Protocol):
    def __call__(self, user_id: UserId, /, *, message: str) -> ResponseReturnValue | None: ...


class RateLimiter(Protocol):
    def __call__(self, key: str, /, *, limit: int, window: int) -> bool: ...


class ContentValidator(Protocol):
    def __call__(
        self, user_id: UserId, username: str | None, raw_text: object, /, *,
        maximum: int, label: str, allow_newlines: bool,
    ) -> tuple[str, str, int]: ...


class ReplayHolder(Protocol):
    def __call__(self, replay_id: str, /, *, days: int, reason: str, created_by: str) -> object: ...


class AdminEvent(Protocol):
    def __call__(self, kind: str, message: str, /, *, user_id: UserId) -> None: ...


@dataclass(frozen=True)
class PublicFeedbackPorts:
    feedback: Callable[[], PublicFeedbackService]
    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    db_busy_response: Callable[[sqlite3.OperationalError], ResponseReturnValue]
    current_account_user: Callable[[], FeedbackAccount | None]
    require_account_json: RequiredAccount
    require_staff_account_json: RequiredAccount
    feedback_is_staff: Callable[[UserId], bool]
    current_public_game_version: Callable[[], str]
    public_feedback_mute_error: MuteError
    chat_exempt_from_user_id: Callable[[UserId], bool]
    rate_limiter: RateLimiter
    validate_public_feedback_content: ContentValidator
    normalize_replay_id: Callable[[object], str]
    replay_visible_to_user: Callable[[str, UserId, str | None], bool]
    public_feedback_max_attachments: Callable[[], int]
    attach_to_issue: Callable[[int, object], None]
    hold_replay: ReplayHolder
    admin_event: AdminEvent
    public_feedback_error_response: Callable[[ValueError], ResponseReturnValue]


def install_public_feedback_api(app: Flask, *, ports: PublicFeedbackPorts) -> None:
    """Register these routes in legacy order using live host dependencies."""

    @app.route('/api/public-feedback/summary')
    def api_public_feedback_summary():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        user_id = user.get('id') if user else None
        try:
            is_staff = bool(user_id and ports.feedback_is_staff(user_id))
            return jsonify({
                'success': True,
                'authenticated': bool(user),
                'is_staff': is_staff,
                # 2026-10-26：提交过不公开反馈的作者可见不公开标签页。
                'has_internal_issues': bool(
                    user_id and ports.feedback().viewer_has_internal_issues(user_id)
                ),
                'author_unread_count': (
                    ports.feedback().public_feedback_author_unread_count(user_id)
                    if user_id
                    else 0
                ),
                'staff_unread_count': (
                    ports.feedback().public_feedback_staff_unread_count()
                    if is_staff
                    else 0
                ),
                'watcher_unread_count': (
                    ports.feedback().public_feedback_watcher_unread_count(user_id)
                    if user_id
                    else 0
                ),
                'game_version': ports.current_public_game_version(),
            })
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/notifications')
    def api_public_feedback_notifications():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            result = ports.feedback().public_feedback_notifications(
                user_id,
                limit=request.args.get('limit', 50),
            )
            return jsonify({'success': True, **result})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues')
    def api_public_feedback_issues():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        viewer_id = user.get('id') if user else None
        include_hidden = (
            str(request.args.get('include_hidden') or '').lower() in ('1', 'true', 'yes')
            and bool(viewer_id and ports.feedback_is_staff(viewer_id))
        )
        try:
            result = ports.feedback().list_public_issues(
                viewer_id,
                kind=request.args.get('kind', 'all'),
                status=request.args.get('status', ''),
                search=request.args.get('q', request.args.get('search', '')),
                include_hidden=include_hidden,
                sort=request.args.get('sort', 'priority'),
                page=request.args.get('page', 1),
                per_page=request.args.get('per_page', ports.feedback().PUBLIC_ISSUE_PAGE_SIZE),
            )
            return jsonify({'success': True, **result})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues/<int:issue_id>')
    def api_public_feedback_issue_detail(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user = ports.current_account_user()
        viewer_id = user.get('id') if user else None
        include_hidden = (
            str(request.args.get('include_hidden') or '').lower() in ('1', 'true', 'yes')
            and bool(viewer_id and ports.feedback_is_staff(viewer_id))
        )
        try:
            payload = ports.feedback().get_public_issue(
                viewer_id,
                issue_id,
                include_hidden=include_hidden,
            )
            return jsonify({'success': True, 'issue': payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues', methods=['POST'])
    def api_public_feedback_issue_create():
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, user, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        muted_response = ports.public_feedback_mute_error(user_id, message='当前无法发送反馈')
        if muted_response is not None:
            return muted_response
        exempt = ports.chat_exempt_from_user_id(user_id)
        if not exempt:
            if not ports.rate_limiter(f'public-feedback-create:{user_id}:fast', limit=1, window=10):
                return jsonify({'success': False, 'error': '发送过快'}), 429
            if not ports.rate_limiter(f'public-feedback-create:{user_id}:day', limit=30, window=86400):
                return jsonify({'success': False, 'error': '今日发布数量已达上限'}), 429
        data = request.get_json(silent=True) or {}
        try:
            kind = str(data.get('kind') or 'bug').strip().lower()
            title, _, _ = ports.validate_public_feedback_content(
                user_id,
                user,
                data.get('title', ''),
                maximum=ports.feedback().ISSUE_TITLE_MAX,
                label='标题',
                allow_newlines=False,
            )
            body, normalized_body, risk_level = ports.validate_public_feedback_content(
                user_id,
                user,
                data.get('body', ''),
                maximum=ports.feedback().ISSUE_BODY_MAX,
                label='内容',
                allow_newlines=True,
            )
            replay_id = data.get('replay_id')
            if replay_id not in (None, ''):
                try:
                    replay_id = ports.normalize_replay_id(replay_id)
                except ValueError as exc:
                    return jsonify({'success': False, 'error': str(exc)}), 400
                if not ports.feedback_is_staff(user_id) and not ports.replay_visible_to_user(replay_id, user_id, user):
                    return jsonify({'success': False, 'error': '回放不存在，或你不是该局参与者'}), 403
            payload = ports.feedback().create_public_issue(
                user_id,
                kind=kind,
                title=title,
                body=body,
                replay_id=replay_id,
                game_version=ports.current_public_game_version(),
                normalized_body=normalized_body,
                risk_level=risk_level,
            )
            # #235：挂上反馈图片附件（严格限制：≤300KB/张、≤3张、上传时已校验）。
            attachment_ids = data.get('attachment_ids') or []
            if isinstance(attachment_ids, list) and attachment_ids:
                try:
                    valid_ids = [int(aid) for aid in attachment_ids[:ports.public_feedback_max_attachments()]]
                    for aid in valid_ids:
                        ports.attach_to_issue(aid, payload.get('id'))
                except (TypeError, ValueError) as exc:
                    ports.admin_event('warning', f'feedback attachment link failed: {exc}', user_id=user_id)
            if replay_id:
                try:
                    ports.hold_replay(
                        replay_id,
                        days=365,
                        reason=f'public-feedback:{payload.get("id")}',
                        created_by=f'user:{user_id}',
                    )
                except Exception as exc:
                    ports.admin_event('error', f'failed to hold public feedback replay {replay_id}: {exc}', user_id=user_id)
            return jsonify({'success': True, 'issue': payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues/<int:issue_id>/comments', methods=['POST'])
    def api_public_feedback_comment_create(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, user, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        muted_response = ports.public_feedback_mute_error(user_id, message='当前无法发表评论')
        if muted_response is not None:
            return muted_response
        exempt = ports.chat_exempt_from_user_id(user_id)
        if not exempt:
            if not ports.rate_limiter(f'public-feedback-comment:{user_id}:fast', limit=1, window=5):
                return jsonify({'success': False, 'error': '发送过快'}), 429
            if not ports.rate_limiter(f'public-feedback-comment:{user_id}:minute', limit=30, window=60):
                return jsonify({'success': False, 'error': '发送过快'}), 429
        data = request.get_json(silent=True) or {}
        try:
            body, normalized_body, risk_level = ports.validate_public_feedback_content(
                user_id,
                user,
                data.get('body', ''),
                maximum=ports.feedback().COMMENT_MAX,
                label='评论',
                allow_newlines=True,
            )
            payload = ports.feedback().post_public_comment(
                user_id,
                issue_id,
                body,
                normalized_body=normalized_body,
                risk_level=risk_level,
                parent_comment_id=data.get('parent_comment_id'),
            )
            return jsonify({'success': True, 'comment': payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/comments/<int:comment_id>', methods=['PATCH', 'DELETE'])
    def api_public_feedback_comment_mutate(comment_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, user, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        muted_response = ports.public_feedback_mute_error(user_id, message='当前无法操作评论')
        if muted_response is not None:
            return muted_response
        exempt = ports.chat_exempt_from_user_id(user_id)
        if not exempt:
            if not ports.rate_limiter(f'public-feedback-comment-mutate:{user_id}:fast', limit=1, window=2):
                return jsonify({'success': False, 'error': '操作过快'}), 429
        try:
            if request.method == 'PATCH':
                data = request.get_json(silent=True) or {}
                body, normalized_body, risk_level = ports.validate_public_feedback_content(
                    user_id,
                    user,
                    data.get('body', ''),
                    maximum=ports.feedback().COMMENT_MAX,
                    label='评论',
                    allow_newlines=True,
                )
                payload = ports.feedback().edit_public_comment(
                    user_id,
                    comment_id,
                    body,
                    normalized_body=normalized_body,
                    risk_level=risk_level,
                )
                return jsonify({'success': True, 'comment': payload})
            payload = ports.feedback().remove_public_comment(user_id, comment_id)
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues/<int:issue_id>/vote', methods=['POST'])
    def api_public_feedback_vote(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        if not ports.rate_limiter(f'public-feedback-vote:{user_id}:fast', limit=1, window=2):
            return jsonify({'success': False, 'error': '操作过快'}), 429
        if not ports.rate_limiter(f'public-feedback-vote:{user_id}:minute', limit=60, window=60):
            return jsonify({'success': False, 'error': '操作过快'}), 429
        try:
            payload = ports.feedback().toggle_public_vote(user_id, issue_id)
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues/<int:issue_id>/watch', methods=['POST'])
    def api_public_feedback_watch(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        if not ports.rate_limiter(f'public-feedback-watch:{user_id}:fast', limit=1, window=2):
            return jsonify({'success': False, 'error': '操作过快'}), 429
        try:
            payload = ports.feedback().toggle_public_watch(user_id, issue_id)
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues/<int:issue_id>/not-fixed', methods=['POST'])
    def api_public_feedback_not_fixed(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, user, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        muted_response = ports.public_feedback_mute_error(user_id, message='当前无法提交“仍未修复”')
        if muted_response is not None:
            return muted_response
        exempt = ports.chat_exempt_from_user_id(user_id)
        if not exempt:
            if not ports.rate_limiter(f'public-feedback-reopen:{user_id}:fast', limit=1, window=15):
                return jsonify({'success': False, 'error': '发送过快'}), 429
            if not ports.rate_limiter(f'public-feedback-reopen:{user_id}:day', limit=10, window=86400):
                return jsonify({'success': False, 'error': '今日提交次数已达上限'}), 429
        data = request.get_json(silent=True) or {}
        try:
            message, _, _ = ports.validate_public_feedback_content(
                user_id,
                user,
                data.get('message', ''),
                maximum=1000,
                label='仍未修复说明',
                allow_newlines=True,
            )
            replay_id = data.get('replay_id')
            if replay_id not in (None, ''):
                try:
                    replay_id = ports.normalize_replay_id(replay_id)
                except ValueError as exc:
                    return jsonify({'success': False, 'error': str(exc)}), 400
                if not ports.feedback_is_staff(user_id) and not ports.replay_visible_to_user(replay_id, user_id, user):
                    return jsonify({'success': False, 'error': '回放不存在，或你不是该局参与者'}), 403
            payload = ports.feedback().submit_public_reopen_request(
                user_id,
                issue_id,
                message,
                replay_id=replay_id,
            )
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues/<int:issue_id>/private')
    def api_public_feedback_private_list(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            payload = ports.feedback().list_public_issue_private(user_id, issue_id)
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues/<int:issue_id>/private', methods=['POST'])
    def api_public_feedback_private_send(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, user, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        muted_response = ports.public_feedback_mute_error(user_id, message='当前无法发送私密补充')
        if muted_response is not None:
            return muted_response
        exempt = ports.chat_exempt_from_user_id(user_id)
        if not exempt:
            if not ports.rate_limiter(f'public-feedback-private:{user_id}:fast', limit=1, window=5):
                return jsonify({'success': False, 'error': '发送过快'}), 429
            if not ports.rate_limiter(f'public-feedback-private:{user_id}:minute', limit=20, window=60):
                return jsonify({'success': False, 'error': '发送过快'}), 429
        data = request.get_json(silent=True) or {}
        try:
            message, normalized_message, risk_level = ports.validate_public_feedback_content(
                user_id,
                user,
                data.get('message', ''),
                maximum=ports.feedback().PRIVATE_MAX,
                label='私密补充',
                allow_newlines=True,
            )
            payload = ports.feedback().send_public_issue_private(
                user_id,
                issue_id,
                message,
                normalized_message=normalized_message,
                risk_level=risk_level,
            )
            return jsonify({'success': True, 'message': payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/issues/<int:issue_id>/read', methods=['POST'])
    def api_public_feedback_read(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_account_json()
        if auth_error:
            return auth_error
        try:
            payload = ports.feedback().mark_public_feedback_read(user_id, issue_id)
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/issues/<int:issue_id>/status', methods=['POST'])
    def api_public_feedback_admin_status(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            payload = ports.feedback().set_public_issue_status(
                user_id,
                issue_id,
                data.get('status', ''),
                reason=data.get('reason', ''),
            )
            return jsonify({'success': True, 'issue': payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/issues/<int:issue_id>/priority', methods=['POST'])
    def api_public_feedback_admin_priority(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            payload = ports.feedback().set_public_issue_priority(
                user_id,
                issue_id,
                priority=data.get('priority') if 'priority' in data else None,
                pinned=data.get('pinned') if 'pinned' in data else None,
                sort_order=data.get('sort_order') if 'sort_order' in data else None,
            )
            return jsonify({'success': True, 'issue': payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/issues/<int:issue_id>/tags', methods=['POST'])
    def api_public_feedback_admin_tags(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            payload = ports.feedback().set_public_issue_tags(
                user_id,
                issue_id,
                data.get('tags', []),
            )
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/issues/<int:issue_id>/links', methods=['POST'])
    def api_public_feedback_admin_links(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            payload = ports.feedback().link_public_issues(
                user_id,
                issue_id,
                data.get('to_issue_id', ''),
                relation=data.get('relation', 'related'),
                note=data.get('note', ''),
            )
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/links/<int:link_id>', methods=['DELETE'])
    def api_public_feedback_admin_unlink(link_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        try:
            payload = ports.feedback().unlink_public_issue(user_id, link_id)
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/issues/<int:issue_id>/fix-version', methods=['POST'])
    def api_public_feedback_admin_fix_version(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            payload = ports.feedback().set_public_issue_fix_version(
                user_id,
                issue_id,
                data.get('fix_version', ''),
            )
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/reopen-requests/<int:request_id>', methods=['POST'])
    def api_public_feedback_admin_reopen_review(request_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            payload = ports.feedback().review_public_reopen_request(
                user_id,
                request_id,
                data.get('action', ''),
                reason=data.get('reason', ''),
                reopen_status=data.get('reopen_status', 'confirmed'),
            )
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/issues/<int:issue_id>/hide', methods=['POST'])
    def api_public_feedback_admin_hide_issue(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            hidden = bool(data.get('hidden', True))
            payload = ports.feedback().hide_public_issue(user_id, issue_id, hidden=hidden)
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/comments/<int:comment_id>/hide', methods=['POST'])
    def api_public_feedback_admin_hide_comment(comment_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            hidden = bool(data.get('hidden', True))
            payload = ports.feedback().hide_public_comment(user_id, comment_id, hidden=hidden)
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route('/api/public-feedback/admin/issues/<int:issue_id>/notes', methods=['GET', 'POST'])
    def api_public_feedback_admin_notes(issue_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        try:
            if request.method == 'POST':
                data = request.get_json(silent=True) or {}
                note = ports.feedback()._add_staff_note(user_id, issue_id, data.get('note', ''))
                return jsonify({'success': True, 'note': note})
            detail = ports.feedback().get_public_issue(user_id, issue_id, include_hidden=True)
            return jsonify({'success': True, 'notes': detail.get('staff_notes') or []})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)


    @app.route(
        '/api/public-feedback/admin/issues/<int:issue_id>/votes/<int:target_user_id>',
        methods=['POST'],
    )
    def api_public_feedback_admin_vote_mutate(issue_id, target_user_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        user_id, _, auth_error = ports.require_staff_account_json()
        if auth_error:
            return auth_error
        data = request.get_json(silent=True) or {}
        try:
            restore = bool(data.get('restore', False))
            payload = ports.feedback().invalidate_public_vote(
                user_id,
                issue_id,
                target_user_id,
                restore=restore,
            )
            return jsonify({'success': True, **payload})
        except ports.feedback().PublicFeedbackError as exc:
            return ports.public_feedback_error_response(exc)
        except sqlite3.OperationalError as exc:
            return ports.db_busy_response(exc)
