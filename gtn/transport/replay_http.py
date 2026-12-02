"""Official replay HTTP queries, registered at their legacy host slot."""
from __future__ import annotations

import io
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol, TypedDict

from flask import Flask, jsonify, request, send_file, session
from flask.typing import ResponseReturnValue


ReplayItem = dict[str, object]


class ReplayList(TypedDict, total=False):
    items: list[ReplayItem]
    next_offset: int
    has_more: bool
    limit: int
    offset: int


class ReplayDownload(TypedDict):
    filename: str
    payload: bytes
    sha256: str | None


class ListReplays(Protocol):
    def __call__(
        self, *, limit: str | int, offset: str | int, mode: str, player: str,
        mod_source: str, player_user_id: int | str | None, retention_days: int | None, replay_ref: str,
    ) -> ReplayList: ...


class ReplayTimeline(Protocol):
    def __call__(
        self, *, offset: str | int | None, limit: str | int | None,
    ) -> dict[str, object] | None: ...


class ReplayDownloadLimit(Protocol):
    def __call__(
        self, replay_id: int, /, *, item: ReplayItem, admin_context: bool,
    ) -> ResponseReturnValue | None: ...


@dataclass(frozen=True)
class ReplayHttpPorts:
    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    replay_api_allowed: Callable[[], bool]
    replay_admin_context_requested: Callable[[], bool]
    replay_items_visible_to_current_user: Callable[[list[ReplayItem]], list[ReplayItem]]
    normalize_replay_id: Callable[[str], int]
    list_replays: ListReplays
    get_replay: Callable[[str], ReplayItem | None]
    open_replay_timeline: Callable[[int, str], AbstractContextManager[ReplayTimeline | None]]
    replay_download_limit_response: ReplayDownloadLimit
    build_replay_download_off_loop: Callable[[int], ReplayDownload | None]
    admin_event: Callable[[str, str], None]


def install_replay_api(app: Flask, *, ports: ReplayHttpPorts) -> None:
    """Register the four replay reads in order without taking ownership of host policy."""

    @app.route('/api/replays')
    def api_replays() -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        if not ports.replay_api_allowed():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        try:
            admin_context = ports.replay_admin_context_requested()
            if not admin_context and not session.get('user_id'):
                return jsonify({'success': False, 'error': 'unauthorized'}), 401
            scope = str(request.args.get('scope', 'mine') or 'mine').strip().lower()
            replay_ref = str(request.args.get('replay_id', '') or '').strip()
            public_scope = scope in ('public', 'search') or bool(replay_ref)
            player_filter = request.args.get('player', '')
            player_user_id = None
            if not admin_context and not public_scope:
                player_filter = ''
                player_user_id = session.get('user_id')
            data = ports.list_replays(
                limit=request.args.get('limit', 50),
                offset=request.args.get('offset', 0),
                mode=request.args.get('mode', ''),
                player=player_filter,
                mod_source=request.args.get('mod_source', ''),
                player_user_id=player_user_id,
                retention_days=31 if public_scope else None,
                replay_ref=replay_ref,
            )
            if not admin_context and not public_scope:
                data['items'] = ports.replay_items_visible_to_current_user(data.get('items', []))
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'replay list failed: {exc}')
            return jsonify({'success': False, 'error': '请稍后重试'}), 500


    @app.route('/api/replays/<replay_ref>')
    def api_replay_detail(replay_ref: str) -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        if not ports.replay_api_allowed():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        try:
            replay_id = ports.normalize_replay_id(replay_ref)
        except ValueError:
            return jsonify({'success': False, 'error': '回放 ID 格式无效'}), 400
        admin_context = ports.replay_admin_context_requested()
        if not admin_context and not session.get('user_id'):
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        item = ports.get_replay(replay_ref)
        if not item:
            return jsonify({'success': False, 'error': '回放不存在'}), 404
        return jsonify({'success': True, 'replay': item})


    @app.route('/api/replays/<replay_ref>/download')
    def api_replay_download(replay_ref: str) -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        if not ports.replay_api_allowed():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        try:
            replay_id = ports.normalize_replay_id(replay_ref)
        except ValueError:
            return jsonify({'success': False, 'error': '回放 ID 格式无效'}), 400
        admin_context = ports.replay_admin_context_requested()
        if not admin_context and not session.get('user_id'):
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        item = ports.get_replay(replay_ref)
        if not item:
            return jsonify({'success': False, 'error': '回放不存在'}), 404
        limited_response = ports.replay_download_limit_response(replay_id, item=item, admin_context=admin_context)
        if limited_response is not None:
            return limited_response
        try:
            # 回放包要读 4.6GB 级别的 blob 目录并算 SHA256，必须离开事件循环。
            package = ports.build_replay_download_off_loop(replay_id)
        except Exception as exc:
            ports.admin_event('error', f'replay download failed replay_id={replay_id}: {exc}')
            return jsonify({'success': False, 'error': '回放下载失败'}), 500
        if not package:
            return jsonify({'success': False, 'error': '回放不存在'}), 404
        response = send_file(
            io.BytesIO(package['payload']),
            mimetype='application/vnd.gtn.replay',
            as_attachment=True,
            download_name=package['filename'],
            max_age=0,
        )
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-GTN-Replay-SHA256'] = str(package.get('sha256') or '')
        return response


    @app.route('/api/replays/<replay_ref>/timeline')
    def api_replay_timeline(replay_ref: str) -> ResponseReturnValue:
        if not ports.db_available():
            return ports.db_unavailable_response()
        if not ports.replay_api_allowed():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        try:
            replay_id = ports.normalize_replay_id(replay_ref)
        except ValueError:
            return jsonify({'success': False, 'error': '回放 ID 格式无效'}), 400
        admin_context = ports.replay_admin_context_requested()
        if not admin_context and not session.get('user_id'):
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        with ports.open_replay_timeline(replay_id, replay_ref) as read_timeline:
            if read_timeline is None:
                return jsonify({'success': False, 'error': '回放不存在'}), 404
            try:
                has_slice_args = 'offset' in request.args or 'limit' in request.args
                data = read_timeline(
                    offset=request.args.get('offset', 0) if has_slice_args else None,
                    limit=request.args.get('limit', 50) if has_slice_args else None,
                )
            except Exception as exc:
                ports.admin_event('error', f'replay timeline failed: {exc}')
                return jsonify({'success': False, 'error': '请稍后重试'}), 500
        if not data:
            return jsonify({'success': False, 'error': '回放不存在'}), 404
        return jsonify({'success': True, **data})
