"""Story HTTP routes installed by the Flask host."""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache, wraps
from io import BytesIO
from typing import TYPE_CHECKING, Any, Concatenate, ParamSpec, Protocol, TypeVar, cast

from flask import Flask, jsonify, request, send_file, session
from flask.typing import ResponseReturnValue

from gtn.application.story.engine_package import story_engine_package
from gtn.application.story.solo_runs import SoloRunRejection, SoloRunReply, SoloStoryRuns

if TYPE_CHECKING:
    from gtn.rules.story_engine import StoryActionError


_Payload = dict[str, object]
_RequireAccount = Callable[[], tuple[int | None, str | None, ResponseReturnValue | None]]
_P = ParamSpec('_P')
_T = TypeVar('_T')


class _JsonError(Protocol):
    def __call__(self, message: str, status: int = 400, **extra: object) -> ResponseReturnValue: ...


class _RunOffEventLoop(Protocol):
    def __call__(self, fn: Callable[_P, _T], /, *args: _P.args, **kwargs: _P.kwargs) -> _T: ...


class _StoryLocalService(Protocol):
    def start_run(self, user_id: int, character_id: str, engine_digest: str | None, /) -> tuple[_Payload, int]: ...
    def submit_checkpoint(self, user_id: int, run_id: str, data: _Payload, /) -> tuple[_Payload, int]: ...
    def resume_run(self, user_id: int, run_id: str, /) -> tuple[_Payload, int]: ...
    def finish_run(self, user_id: int, run_id: str, /) -> tuple[_Payload, int]: ...
    def metrics_snapshot(self, hours: int, /) -> _Payload: ...


class _StoryHistoryStore(Protocol):
    def list_history(
        self, conn: sqlite3.Connection, user_id: int, /, *,
        limit: int, result: str | None, character_id: str | None,
    ) -> list[_Payload]: ...
    def get_history_detail(self, conn: sqlite3.Connection, user_id: int, run_id: str, /) -> _Payload | None: ...


@dataclass(frozen=True)
class StoryLiveHttpPorts:
    require_account_json: _RequireAccount
    json_error: _JsonError
    current_story_run: Callable[[int], _Payload | None]
    sync_story_discoveries: Callable[[int, _Payload | None], list[_Payload]]
    list_story_discoveries_without_blocking: Callable[[int], list[_Payload]]
    story_progress_without_blocking: Callable[[int], _Payload]
    mark_story_discoveries_viewed: Callable[[int], int]
    get_run_off_event_loop: Callable[[], _RunOffEventLoop]
    story_local: Callable[[], _StoryLocalService]
    feedback_is_staff: Callable[[int], bool]


@dataclass(frozen=True)
class StoryRunHttpPorts:
    require_account_json: _RequireAccount
    json_error: _JsonError
    runs: SoloStoryRuns
    get_story_action_error: Callable[[], type[StoryActionError]]
    dev_tools_allowed: Callable[[int], bool]
    mark_story_afk_activity: Callable[[int, str], object]
    current_story_run: Callable[[int], _Payload | None]
    abandon_story_run: Callable[[int, object], bool]
    list_story_discoveries: Callable[[int], list[_Payload]]


@dataclass(frozen=True)
class StoryHistoryHttpPorts:
    require_account_json: _RequireAccount
    json_error: _JsonError
    get_db_connection: Callable[[], sqlite3.Connection]
    story_history: Callable[[], _StoryHistoryStore]
    claim_story_clear_settlement_animation: Callable[[sqlite3.Connection, int, str], bool]


def _account_required(
    require_account_json: _RequireAccount,
) -> Callable[[Callable[Concatenate[int, _P], ResponseReturnValue]], Callable[_P, ResponseReturnValue]]:
    def decorate(view: Callable[Concatenate[int, _P], ResponseReturnValue]) -> Callable[_P, ResponseReturnValue]:
        @wraps(view)
        def guarded(*args: _P.args, **kwargs: _P.kwargs) -> ResponseReturnValue:
            user_id, _, error = require_account_json()
            if error:
                return error
            return view(cast(int, user_id), *args, **kwargs)

        return guarded

    return decorate


def _database_is_locked(exc: sqlite3.OperationalError) -> bool:
    return 'locked' in str(exc).lower()


def _story_records_unavailable(json_error: _JsonError) -> ResponseReturnValue:
    return json_error('故事记录暂时不可用，请稍后重试', 503)


def install_retired_story_coop_routes(
    app: Flask, *, require_account_json: _RequireAccount, json_error: _JsonError,
) -> None:
    """Keep the released co-op URLs retired without bypassing account checks."""
    def story_coop_removed(*, run_id: str | None = None) -> ResponseReturnValue:
        # The retired run URLs still accept a run_id, but must never look it up.
        _, _, error = require_account_json()
        result = error if error else json_error(
            '协作故事实验已移除', 410, code='COOP_STORY_REMOVED',
        )
        response = result[0] if isinstance(result, tuple) else result
        try:
            getattr(response, 'headers')['Cache-Control'] = 'private, no-store'
        except Exception:
            # Preserve the original best-effort header for non-Response returns.
            pass
        return result

    for path, endpoint, method in (
        ('/api/story/coop/bootstrap', 'api_story_coop_bootstrap', 'GET'),
        ('/api/story/coop/party', 'api_story_coop_party_get', 'GET'),
        ('/api/story/coop/party', 'api_story_coop_party_create', 'POST'),
        ('/api/story/coop/party/join', 'api_story_coop_party_join', 'POST'),
        ('/api/story/coop/party/leave', 'api_story_coop_party_leave', 'POST'),
        ('/api/story/coop/party/invite', 'api_story_coop_party_invite_rotate', 'POST'),
        ('/api/story/coop/party/abandon', 'api_story_coop_party_abandon', 'POST'),
        ('/api/story/coop/party/start', 'api_story_coop_party_start', 'POST'),
        ('/api/story/coop/run/<run_id>', 'api_story_coop_run_get', 'GET'),
        ('/api/story/coop/run/<run_id>/action', 'api_story_coop_run_action', 'POST'),
    ):
        app.add_url_rule(path, endpoint, story_coop_removed, methods=[method])


def install_story_live_routes(app: Flask, *, ports: StoryLiveHttpPorts) -> None:
    """Register discoverability, current-run, and local-run endpoints."""
    account_required = _account_required(ports.require_account_json)

    @app.route('/api/story/discoveries', methods=['GET'])
    @account_required
    def api_story_discoveries_get(user_id: int) -> ResponseReturnValue:
        run = ports.current_story_run(user_id)
        new_discoveries = ports.sync_story_discoveries(user_id, run)
        return jsonify({
            'success': True,
            'discoveries': ports.list_story_discoveries_without_blocking(user_id),
            'new_discoveries': new_discoveries,
        })

    @app.route('/api/story/discoveries/read', methods=['POST'])
    @account_required
    def api_story_discoveries_read(user_id: int) -> ResponseReturnValue:
        try:
            marked = ports.mark_story_discoveries_viewed(user_id)
            return jsonify({'success': True, 'marked': marked})
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return ports.json_error('故事图鉴暂时不可用，请稍后重试', 503)
            raise

    @app.route('/api/story/run', methods=['GET'])
    @account_required
    def api_story_run_get(user_id: int) -> ResponseReturnValue:
        try:
            run = ports.current_story_run(user_id)
            new_discoveries = ports.sync_story_discoveries(user_id, run)
            return jsonify({
                'success': True,
                'run': run,
                'progress': ports.story_progress_without_blocking(user_id),
                'discoveries': ports.list_story_discoveries_without_blocking(user_id),
                'new_discoveries': new_discoveries,
            })
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return _story_records_unavailable(ports.json_error)
            raise

    @app.get('/api/story/engine.zip')
    def api_story_engine_package() -> ResponseReturnValue:
        data, digest = ports.get_run_off_event_loop()(story_engine_package)
        return send_file(BytesIO(data), mimetype='application/zip', etag=digest, max_age=0)

    @app.route('/api/story/run/local/start', methods=['POST'])
    @account_required
    def api_story_local_start(user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        character_id = str(data.get('character_id') or 'common_flower')[:32]
        digest = data.get('engine_digest')
        payload, status = ports.get_run_off_event_loop()(ports.story_local().start_run, user_id, character_id, digest)
        return jsonify(payload), status

    @app.route('/api/story/run/local/checkpoint', methods=['POST'])
    @account_required
    def api_story_local_checkpoint(user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        run_id = str(data.get('run_id') or '')
        if not run_id:
            return jsonify({'error': 'run_id_required'}), 400
        payload, status = ports.get_run_off_event_loop()(ports.story_local().submit_checkpoint, user_id, run_id, data)
        return jsonify(payload), status

    @app.route('/api/story/run/local/resume', methods=['POST'])
    @account_required
    def api_story_local_resume(user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        run_id = str(data.get('run_id') or '')
        if not run_id:
            return jsonify({'error': 'run_id_required'}), 400
        payload, status = ports.get_run_off_event_loop()(ports.story_local().resume_run, user_id, run_id)
        return jsonify(payload), status

    @app.route('/api/story/run/local/finish', methods=['POST'])
    @account_required
    def api_story_local_finish(user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        run_id = str(data.get('run_id') or '')
        if not run_id:
            return jsonify({'error': 'run_id_required'}), 400
        payload, status = ports.get_run_off_event_loop()(ports.story_local().finish_run, user_id, run_id)
        return jsonify(payload), status

    @app.route('/api/story/run/local/metrics', methods=['GET'])
    def api_story_local_metrics() -> ResponseReturnValue:
        user_id = session.get('user_id')
        if not user_id or not ports.feedback_is_staff(user_id):
            return jsonify({'error': 'permission_denied'}), 403
        data = request.args or {}
        try:
            hours = int(data.get('hours') or 24)
        except (TypeError, ValueError):
            return jsonify({'error': 'invalid_hours'}), 400
        payload = ports.get_run_off_event_loop()(ports.story_local().metrics_snapshot, hours)
        return jsonify(payload)


_RUN_REJECTION_RESPONSES = {
    'UNKNOWN_STORY_CHARACTER': ('故事角色不存在', 400),
    'STORY_CHARACTER_NOT_READY': ('这名角色还没准备好呢\n请期待开发组更新', 409),
    'STORY_CHARACTER_LOCKED': ('请先使用前一名角色，以任意难度完成1局对局', 409),
    'RUN_NOT_FOUND': ('没有进行中的故事旅程', 404),
    'STORY_CONTENT_VERSION_OLD': ('游戏规则已更新，请重新开始新一轮故事模式旅程', 409),
    'STATE_VERSION_OLD': ('故事状态已更新', 409),
    'STORY_DIFFICULTY_LOCKED': ('该角色尚未解锁此难度或旅程模式', 409),
    'DEV_TOOLS_DISABLED': ('未找到此功能', 404),
    'INVALID_STORY_STATE': ('当前故事存档已损坏，无法继续操作', 400),
    'NOT_ENOUGH_DEW': ('荆露不足', 409),
}


def _solo_run_response(reply: SoloRunReply, json_error: _JsonError) -> ResponseReturnValue:
    if isinstance(reply, SoloRunRejection):
        message, status = _RUN_REJECTION_RESPONSES[reply.code]
        return json_error(message if reply.message is None else reply.message, status, code=reply.code, **reply.details)
    return jsonify(reply)


def install_story_run_create_route(app: Flask, *, ports: StoryRunHttpPorts) -> None:
    @app.route('/api/story/run', methods=['POST'])
    @_account_required(ports.require_account_json)
    def api_story_run_create(user_id: int) -> ResponseReturnValue:
        try:
            existing = ports.runs.existing_run(user_id)
            if existing is not None:
                return jsonify(existing)
            data = request.get_json(silent=True)
            if data is None:
                data = {}
            if not isinstance(data, dict):
                return ports.json_error('故事创建参数无效', 400, code='INVALID_STORY_RUN_REQUEST')
            character_id = str(data.get('character_id') or 'common_flower').strip()
            return _solo_run_response(
                ports.runs.create_run(user_id, character_id, request_dev_mode=lambda: data.get('dev_mode')),
                ports.json_error,
            )
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return _story_records_unavailable(ports.json_error)
            raise


def install_story_run_action_route(app: Flask, *, ports: StoryRunHttpPorts) -> None:
    @app.route('/api/story/run/action', methods=['POST'])
    @_account_required(ports.require_account_json)
    def api_story_run_action(user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        run_id = str(data.get('run_id') or '').strip()
        action_id = str(data.get('action_id') or '').strip()
        action_type = str(data.get('action_type') or '').strip().lower()
        payload = data.get('payload') or {}
        try:
            expected_version = int(data.get('state_version'))
        except (TypeError, ValueError):
            return ports.json_error('故事状态版本无效', 400, code='INVALID_STATE_VERSION')
        if not run_id or len(run_id) > 64:
            return ports.json_error('故事旅程编号无效', 400, code='INVALID_RUN_ID')
        if not action_id or len(action_id) > 96:
            return ports.json_error('故事操作编号无效', 400, code='INVALID_ACTION_ID')
        if not action_type or len(action_type) > 64:
            return ports.json_error('故事操作类型无效', 400, code='INVALID_ACTION_TYPE')
        if not isinstance(payload, dict):
            return ports.json_error('故事操作参数无效', 400, code='INVALID_ACTION_PAYLOAD')
        if action_type.startswith('dev_') and not ports.dev_tools_allowed(user_id):
            return ports.json_error('未找到此功能', 404, code='DEV_TOOLS_DISABLED')
        client_id = str(data.get('client_id') or '').strip()
        if re.fullmatch(r'[A-Za-z0-9._:-]{8,96}', client_id):
            ports.mark_story_afk_activity(user_id, client_id)

        try:
            return _solo_run_response(
                ports.runs.act(user_id, run_id, action_id, action_type, payload, expected_version),
                ports.json_error,
            )
        except ports.get_story_action_error() as exc:
            current = ports.runs.action_error_run(user_id)
            return ports.json_error(exc.message, 400, code=exc.code, run=current)
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return ports.json_error('故事记录暂时不可用，请稍后重试', 503, code='DATABASE_BUSY')
            raise


def install_story_run_abandon_route(app: Flask, *, ports: StoryRunHttpPorts) -> None:
    @app.route('/api/story/run/abandon', methods=['POST'])
    @_account_required(ports.require_account_json)
    def api_story_run_abandon(user_id: int) -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        try:
            abandoned = ports.abandon_story_run(user_id, data.get('run_id'))
            return jsonify({'success': True, 'abandoned': abandoned})
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return _story_records_unavailable(ports.json_error)
            raise


def install_story_run_reset_map_route(app: Flask, *, ports: StoryRunHttpPorts) -> None:
    @app.route('/api/story/run/reset-map', methods=['POST'])
    @_account_required(ports.require_account_json)
    def api_story_run_reset_map(user_id: int) -> ResponseReturnValue:
        if not ports.dev_tools_allowed(user_id):
            return ports.json_error('未找到此功能', 404)
        current = ports.current_story_run(user_id)
        if not current or not (cast(_Payload | None, current.get('state')) or {}).get('dev_mode'):
            return ports.json_error('未找到此功能', 404, code='DEV_TOOLS_DISABLED')
        data = request.get_json(silent=True) or {}
        try:
            abandoned = ports.abandon_story_run(user_id, data.get('run_id'))
            if not abandoned:
                return ports.json_error('没有进行中的故事旅程', 404)
            return jsonify({
                'success': True,
                'run': None,
                'discoveries': ports.list_story_discoveries(user_id),
                'new_discoveries': [],
            })
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return _story_records_unavailable(ports.json_error)
            raise


def install_story_history_routes(app: Flask, *, ports: StoryHistoryHttpPorts) -> None:
    """Register history, settlement acknowledgement, and retired save URLs."""
    account_required = _account_required(ports.require_account_json)

    @app.route('/api/story/runs/history', methods=['GET'])
    @account_required
    def api_story_runs_history(user_id: int) -> ResponseReturnValue:
        """旅程历史列表（玩家自查自己的）。"""
        try:
            limit = min(50, max(1, int(request.args.get('limit') or 20)))
        except (TypeError, ValueError):
            limit = 20
        result_filter = str(request.args.get('result') or '').strip().lower()
        character_filter = str(request.args.get('character') or '').strip()
        try:
            with closing(ports.get_db_connection()) as conn:
                records = ports.story_history().list_history(
                    conn, user_id,
                    limit=limit,
                    result=result_filter if result_filter in ('victory', 'defeat', 'abandoned') else None,
                    character_id=character_filter or None,
                )
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return _story_records_unavailable(ports.json_error)
            raise
        return jsonify({'success': True, 'records': records})

    @app.route('/api/story/runs/history/<run_id>', methods=['GET'])
    @account_required
    def api_story_runs_history_detail(user_id: int, run_id: str) -> ResponseReturnValue:
        """单局旅程详情：摘要 + 最终卡组 + 遗物 + 地图路线（回看）。"""
        try:
            with closing(ports.get_db_connection()) as conn:
                detail = ports.story_history().get_history_detail(conn, user_id, run_id)
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return _story_records_unavailable(ports.json_error)
            raise
        if detail is None:
            return ports.json_error('没有这条旅程记录', 404, code='HISTORY_NOT_FOUND')
        return jsonify({'success': True, **detail})

    @app.route('/api/story/runs/clear-settlement/seen', methods=['POST'])
    @account_required
    def api_story_clear_settlement_seen(user_id: int) -> ResponseReturnValue:
        """在自动播放前原子认领，避免同一通关记录重复播放结算动画。"""
        data = request.get_json(silent=True) or {}
        run_id = str(data.get('run_id') or '').strip()
        if not run_id or len(run_id) > 64:
            return ports.json_error('故事旅程编号无效', 400, code='INVALID_RUN_ID')
        try:
            with closing(ports.get_db_connection()) as conn:
                claimed = ports.claim_story_clear_settlement_animation(conn, user_id, run_id)
        except sqlite3.OperationalError as exc:
            if _database_is_locked(exc):
                return _story_records_unavailable(ports.json_error)
            raise
        return jsonify({'success': True, 'claimed': claimed})

    @account_required
    def manual_saves_removed(_user_id: int) -> ResponseReturnValue:
        return ports.json_error('手动存读档功能已移除', 410, code='STORY_MANUAL_SAVES_REMOVED')

    app.add_url_rule('/api/story/run/saves', 'api_story_run_saves', manual_saves_removed, methods=['GET'])
    app.add_url_rule('/api/story/run/save', 'api_story_run_save', manual_saves_removed, methods=['POST'])
    app.add_url_rule('/api/story/run/save/delete', 'api_story_run_save_delete', manual_saves_removed, methods=['POST'])
    app.add_url_rule('/api/story/run/load', 'api_story_run_load', manual_saves_removed, methods=['POST'])


@dataclass(frozen=True)
class StoryPresenceHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    STORY_PRESENCE_HEARTBEAT_SECONDS: Callable[[], Any]
    answer_story_afk_check: Callable[..., Any]
    build_admin_players: Callable[..., Any]
    client_ip: Callable[..., Any]
    current_account_user: Callable[..., Any]
    json_error: Callable[..., Any]
    lock: Callable[[], Any]
    rate_limiter: Callable[..., Any]
    record_account_ip_event_async: Callable[..., Any]
    story_afk_state: Callable[..., Any]
    touch_story_presence: Callable[..., Any]


def install_story_presence_routes(app: Flask, *, ports: StoryPresenceHttpPorts) -> None:
    """Register the story presence and AFK-check views in their original order."""

    @app.route('/api/story/presence', methods=['POST'])
    def api_story_presence():
        user = ports.current_account_user()
        if not user:
            return ports.json_error('请先登录账号', 401)
        data = request.get_json(silent=True) or {}
        client_id = str(data.get('client_id') or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9._:-]{8,96}', client_id):
            return ports.json_error('故事模式页面标识无效', 400)
        ip = ports.client_ip()
        is_new = ports.touch_story_presence(
            user,
            client_id,
            ip,
            activity=bool(data.get('activity')),
        )
        if is_new:
            ports.record_account_ip_event_async(
                user.get('id'),
                user.get('username') or '',
                ip,
                source='story_enter',
            )
        afk_state = ports.story_afk_state(user.get('id'), client_id)
        with ports.lock():
            online_players = ports.build_admin_players()
        return jsonify({
            'success': True,
            'online_count': len(online_players),
            'story_online_count': sum(1 for player in online_players if player.get('story_online')),
            'heartbeat_interval_seconds': ports.STORY_PRESENCE_HEARTBEAT_SECONDS(),
            'afk_check': afk_state.get('check'),
            'afk_timed_out': bool(afk_state.get('timed_out')),
            'afk_next_check_seconds': afk_state.get('next_check_in_seconds'),
        })

    @app.route('/api/story/afk-check', methods=['POST'])
    def api_story_afk_check():
        user = ports.current_account_user()
        if not user:
            return ports.json_error('请先登录账号', 401)
        data = request.get_json(silent=True) or {}
        client_id = str(data.get('client_id') or '').strip()
        request_id = str(data.get('id') or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9._:-]{8,96}', client_id):
            return ports.json_error('故事模式页面标识无效', 400)
        if not request_id or len(request_id) > 96:
            return ports.json_error('挂机检测已失效', 400)
        try:
            hold_ms = int(data.get('hold_ms') or 0)
        except (TypeError, ValueError):
            return ports.json_error('挂机检测参数无效', 400)
        if hold_ms < 0 or hold_ms > 10000:
            return ports.json_error('挂机检测参数无效', 400)
        user_id = int(user.get('id'))
        if not ports.rate_limiter(f'story-afk-check:{user_id}:{client_id}', limit=15, window=60):
            return ports.json_error('操作过于频繁，请稍后重试', 429)
        result = ports.answer_story_afk_check(user_id, client_id, request_id, hold_ms)
        return jsonify({'success': True, **result})


@dataclass(frozen=True)
class StoryContentHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    app: Callable[[], Any]
    list_story_discoveries_without_blocking: Callable[..., Any]
    require_account_json: Callable[..., Any]
    run_off_event_loop: Callable[..., Any]
    story_content_cached_prefix: Callable[[], tuple[bytes, str]]
    story_progress_without_blocking: Callable[..., Any]


@lru_cache(maxsize=2)
def _story_catalog_variant(prefix: bytes, use_gzip: bool) -> tuple[bytes, str]:
    body = prefix + b'}'
    if use_gzip:
        body = gzip.compress(body, compresslevel=6, mtime=0)
    return body, hashlib.sha256(body).hexdigest()[:32]


def install_story_content_route(app: Flask, *, ports: StoryContentHttpPorts) -> None:
    """Register the story content view in its original slot."""

    @app.route('/api/story/content', methods=['GET'])
    def api_story_content_get():
        user_id, _, error = ports.require_account_json()
        if error:
            return error
        if request.args.get('view') == 'catalog':
            encodings = request.accept_encodings
            use_gzip = encodings['gzip'] > 0 and encodings['gzip'] >= encodings['identity']

            def prepare_catalog() -> tuple[bytes, str]:
                prefix, _ = ports.story_content_cached_prefix()
                return _story_catalog_variant(prefix, use_gzip)

            body, etag = ports.run_off_event_loop(prepare_catalog)
            response = (
                ports.app().response_class(status=304)
                if request.if_none_match.contains(etag)
                else ports.app().response_class(body, mimetype='application/json')
            )
            response.set_etag(etag)
            response.headers['Cache-Control'] = 'private, no-cache'
            response.vary.update(('Accept-Encoding', 'Cookie'))
            if use_gzip:
                response.headers['Content-Encoding'] = 'gzip'
            return response
        content_prefix, etag = ports.run_off_event_loop(ports.story_content_cached_prefix)
        if request.if_none_match.contains(etag):
            response = ports.app().response_class(status=304, mimetype='application/json')
            response.set_etag(etag)
            response.headers['Cache-Control'] = 'private, no-cache'
            return response
        progress = ports.story_progress_without_blocking(user_id)
        discoveries = ports.list_story_discoveries_without_blocking(user_id)
        suffix = (
            ',"progress":' + json.dumps(progress or {}, ensure_ascii=False)
            + ',"discoveries":' + json.dumps(discoveries or [], ensure_ascii=False)
            + '}'
        ).encode('utf-8')
        # Joining bytes once keeps the buffered response in one body chunk.
        response = ports.app().response_class(content_prefix + suffix, mimetype='application/json')
        response.set_etag(etag)
        response.headers['Cache-Control'] = 'private, no-cache'
        return response

