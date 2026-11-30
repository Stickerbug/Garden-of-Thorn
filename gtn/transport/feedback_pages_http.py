"""Feedback pages and attachment routes, installed at two legacy host slots."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
import re
import sqlite3
from typing import Protocol, TypedDict

from flask import Flask, Request, Response
from flask.typing import ResponseReturnValue


class _FeedbackAccount(TypedDict, total=False):
    id: int


class _RenderTemplate(Protocol):
    def __call__(self, template: str, /, **context: str) -> str: ...


class _SaveAttachment(Protocol):
    def __call__(self, user_id: int | None, data: bytes, /, *, declared_name: str) -> tuple[int, str]: ...


@dataclass(frozen=True)
class FeedbackPagePorts:
    current_account_user: Callable[[], _FeedbackAccount | None]
    feedback_is_staff: Callable[[int | None], bool]
    static_version: Callable[[], str]
    render_template: _RenderTemplate
    redirect: Callable[[str], Response]


def install_feedback_pages(
    app: Flask,
    *,
    pages: FeedbackPagePorts,
    db_available: Callable[[], bool],
    db_init_error: Callable[[], str],
    save_attachment: _SaveAttachment,
    open_attachment_file: Callable[[str], tuple[str, str] | None],
    public_feedback_error: Callable[[], type[ValueError]],
    admin_event: Callable[[str, str], None],
    handling_authenticated: Callable[[], bool],
    handling_csrf_token: Callable[[], str],
    current_request: Callable[[], Request],
    jsonify: Callable[[dict[str, object]], Response],
) -> None:
    @app.route('/api/feedback/attachments', methods=['POST'])
    def api_feedback_attachment_upload() -> ResponseReturnValue:
        """上传一张反馈配图：仅登录；PNG/JPEG/WebP/GIF；≤300KB。返回 {id, url}。"""
        if not db_available():
            return jsonify({'success': False, 'error': db_init_error()}), 503
        user = pages.current_account_user()
        if not user:
            return jsonify({'success': False, 'error': '请先登录账号'}), 401
        file = current_request().files.get('file')
        if file is None:
            return jsonify({'success': False, 'error': '缺少文件'}), 400
        data = file.read()
        try:
            attachment_id, url = save_attachment(
                user.get('id'), data, declared_name=file.filename or '',
            )
        except public_feedback_error() as exc:
            return jsonify({'success': False, 'error': exc.args[1] if len(exc.args) > 1 else str(exc)}), 400
        except Exception as exc:
            admin_event('error', f'feedback attachment save failed: {exc}')
            return jsonify({'success': False, 'error': '上传失败'}), 500
        return jsonify({'success': True, 'id': attachment_id, 'url': url})


    @app.route('/feedback-attachments/<token>')
    def feedback_attachment_serve(token: str) -> ResponseReturnValue:
        attachment = open_attachment_file(token)
        if attachment is None:
            return jsonify({'success': False, 'error': 'not found'}), 404
        path, mime = attachment
        with open(path, 'rb') as fh:
            data = fh.read()
        response = app.response_class(data, mimetype=mime)
        response.headers['Content-Disposition'] = 'inline'
        response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        return response


    @app.route('/handling')
    def feedback_handling_page() -> ResponseReturnValue:
        # 举报处理独立页（原 /feedback/handling-pane）；权限口径不变：仅 staff/admin
        if not handling_authenticated():
            return 'Forbidden', 403
        return pages.render_template(
            'feedback_handling.html',
            static_version=pages.static_version(),
            csrf_token=handling_csrf_token(),
        )


    @app.route('/feedback/handling-pane')
    def feedback_handling_pane() -> ResponseReturnValue:
        if not handling_authenticated():
            return 'Forbidden', 403
        return pages.redirect('/handling')


    @app.route('/feedback-center')
    def feedback_center_redirect() -> Response:
        return pages.redirect('/feedback-center/bug')


    @app.route('/feedback-center/bug')
    @app.route('/feedback-center/suggestion')
    @app.route('/feedback-center/internal')
    def feedback_center_browse(kind: str | None = None) -> ResponseReturnValue:
        kind = kind or str(current_request().path).rstrip('/').split('/')[-1]
        if kind not in ('bug', 'suggestion', 'internal'):
            return pages.redirect('/feedback-center/bug')
        if kind == 'internal':
            user = pages.current_account_user()
            if not user or not pages.feedback_is_staff(user.get('id')):
                return pages.redirect('/feedback-center/bug')
        return pages.render_template(
            'feedback_center.html',
            static_version=pages.static_version(),
        )


    @app.route('/feedback-center/appeal')
    def feedback_center_appeal() -> str:
        # 「管理员/申诉」对话已从主页弹窗迁入反馈中心（2026-10-07）：本路由是
        # 该视图的直达入口（主页按钮新标签页打开），线程与历史对话接口同源。
        return pages.render_template(
            'feedback_center.html',
            static_version=pages.static_version(),
        )


    @app.route('/feedback-center/messages')
    def feedback_center_messages() -> str:
        return pages.render_template(
            'feedback_center.html',
            static_version=pages.static_version(),
        )


def install_feedback_issue_page(
    app: Flask,
    *,
    pages: FeedbackPagePorts,
    get_db_connection: Callable[[], sqlite3.Connection],
) -> None:
    @app.route('/feedback-center/issues/<path:issue_key>')
    def feedback_center_issue_page(issue_key: str) -> ResponseReturnValue:
        key = str(issue_key or '').strip()
        if not re.fullmatch(r'(?:GB|GS|GI)-\d+', key):
            return pages.redirect('/feedback-center/bug')
        if key.startswith('GI-'):
            user = pages.current_account_user()
            viewer_id = user.get('id') if user else None
            allowed = bool(viewer_id and pages.feedback_is_staff(viewer_id))
            if not allowed and viewer_id:
                # 2026-10-25修复：作者本人也可打开自己的不公开反馈页面。
                try:
                    issue_id = int(key.split('-', 1)[1])
                    with closing(get_db_connection()) as conn:
                        row = conn.execute(
                            'SELECT author_user_id FROM public_issues WHERE id = ?',
                            (issue_id,),
                        ).fetchone()
                    allowed = bool(row and int(row['author_user_id']) == int(viewer_id))
                except Exception:
                    allowed = False
            if not allowed:
                return pages.redirect('/feedback-center/bug')
        return pages.render_template(
            'feedback_center.html',
            static_version=pages.static_version(),
        )
