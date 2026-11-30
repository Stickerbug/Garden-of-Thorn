"""Feedback handling HTTP routes, installed at their legacy host slot.

The host keeps the global feedback-handling request gate; the handlers moved
here hold no per-route authorization of their own, exactly as before.
"""

from __future__ import annotations

import time

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, request, session
from flask.typing import ResponseReturnValue


@dataclass(frozen=True)
class FeedbackHandlingHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    admin_event: Callable[..., None]
    log_admin_api_timing: Callable[..., None]
    validate_int: Callable[..., int]
    validate_str: Callable[..., str]
    json_error: Callable[..., ResponseReturnValue]
    run_off_event_loop: Callable[..., Any]
    iso_now: Callable[[], str]
    get_db_connection: Callable[[], Any]
    db_module: Callable[[], Any]
    state_lock: Callable[[], Any]
    players: Callable[[], dict[str, Any]]
    socketio: Callable[[], Any]
    admin_online_user_map: Callable[[], dict[str, Any]]
    valid_report_actions: Callable[[], Any]
    valid_moderation_actions: Callable[[], Any]
    list_reports: Callable[..., Any]
    get_report_detail: Callable[..., Any]
    resolve_report_entry: Callable[..., Any]
    apply_report_moderation_action: Callable[..., Any]
    list_admin_users: Callable[..., Any]
    list_user_recent_ips: Callable[..., Any]
    admin_set_user_ban: Callable[..., Any]
    update_active_user_ban: Callable[..., Any]
    get_user_ban_status: Callable[..., Any]
    ban_error_payload: Callable[..., Any]
    broadcast_lobby: Callable[..., Any]
    clear_leaderboard_cache: Callable[..., Any]
    online_sids_for_user: Callable[..., Any]
    get_admin_user_detail: Callable[..., Any]
    list_reputation_ledger_entries: Callable[..., Any]
    update_user_warning: Callable[..., Any]
    notify_user_warning_record: Callable[..., Any]
    list_ip_bans: Callable[..., Any]
    set_ip_ban: Callable[..., Any]
    update_active_ip_ban: Callable[..., Any]
    clear_ip_ban_status_cache: Callable[..., Any]
    remove_player_by_admin: Callable[..., Any]
    set_user_mute: Callable[..., Any]
    clear_user_mute: Callable[..., Any]
    search_handling_matches: Callable[..., Any]
    list_active_moderation_records: Callable[..., Any]


def install_feedback_handling_api(app: Flask, *, ports: FeedbackHandlingHttpPorts) -> None:
    """Register the sixteen feedback handling views in their original order."""

    @app.route('/api/feedback/handling/reports')
    def handling_reports():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            data = ports.list_reports(
                status=request.args.get('status', 'pending'),
                limit=ports.validate_int(request.args.get('limit', 30), default=30, minimum=1, maximum=50, name='limit'),
                offset=ports.validate_int(request.args.get('offset', 0), default=0, minimum=0, maximum=1000000, name='offset'),
            )
            ports.log_admin_api_timing('/api/feedback/handling/reports', (time.perf_counter() - started) * 1000, rows=len(data.get('items') or []), total=data.get('total'), limit=data.get('limit'))
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'handling reports query failed: {exc}')
            ports.log_admin_api_timing('/api/feedback/handling/reports', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/feedback/handling/reports/<int:report_id>')
    def handling_report_detail(report_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        detail = ports.get_report_detail(report_id)
        if not detail:
            return jsonify({'success': False, 'error': '举报不存在'}), 404
        return jsonify({'success': True, 'report': detail})

    @app.route('/api/feedback/handling/reports/<int:report_id>/resolve', methods=['POST'])
    def handling_report_resolve(report_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        try:
            action = ports.validate_str(data.get('action', ''), min_len=1, max_len=20, pattern=r'[A-Za-z0-9_.:\-]+', name='action')
            moderation_action = ports.validate_str(data.get('moderation_action', 'none'), min_len=1, max_len=30, pattern=r'[A-Za-z0-9_.:\-]+', name='moderation_action')
            target_moderation_action = ports.validate_str(data.get('target_moderation_action', moderation_action), min_len=1, max_len=30, pattern=r'[A-Za-z0-9_.:\-]+', name='target_moderation_action')
            reporter_moderation_action = ports.validate_str(data.get('reporter_moderation_action', 'none'), min_len=1, max_len=30, pattern=r'[A-Za-z0-9_.:\-]+', name='reporter_moderation_action')
            duration_seconds = ports.validate_int(data.get('duration_seconds', 0), default=0, minimum=0, maximum=60 * 60 * 24 * 1000, name='duration_seconds')
            note = ports.validate_str(data.get('note', ''), max_len=500, name='note', truncate=True)
        except ValueError as exc:
            return ports.json_error(str(exc), 400)
        if action not in ports.valid_report_actions():
            return ports.json_error('处理动作无效', 400)
        if moderation_action not in ports.valid_moderation_actions():
            return ports.json_error('处罚动作无效', 400)
        if target_moderation_action not in ports.valid_moderation_actions() or reporter_moderation_action not in ports.valid_moderation_actions():
            return ports.json_error('处罚动作无效', 400)
        detail, error = ports.resolve_report_entry(
            report_id,
            action,
            moderation_action=moderation_action,
            target_moderation_action=target_moderation_action,
            reporter_moderation_action=reporter_moderation_action,
            admin_username=session.get('username') or 'handling',
            note=note,
            duration_seconds=duration_seconds,
        )
        if error:
            return ports.json_error(error, 400)
        ports.apply_report_moderation_action(detail, target_moderation_action, duration_seconds=duration_seconds, note=note, party='target')
        ports.apply_report_moderation_action(detail, reporter_moderation_action, duration_seconds=duration_seconds, note=note, party='reporter')
        ports.admin_event('moderation', f'handling report #{report_id} resolved action={action} target_moderation={target_moderation_action} reporter_moderation={reporter_moderation_action}')
        return jsonify({'success': True, 'report': detail})

    @app.route('/api/feedback/handling/users')
    def handling_users():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            rep_min = request.args.get('reputation_min')
            rep_max = request.args.get('reputation_max')
            data = ports.list_admin_users(
                query=request.args.get('query', ''),
                sort=request.args.get('sort', 'last_login_at'),
                order=request.args.get('order', 'desc'),
                limit=ports.validate_int(request.args.get('limit', 20), default=20, minimum=1, maximum=30, name='limit'),
                offset=ports.validate_int(request.args.get('offset', 0), default=0, minimum=0, maximum=1000000, name='offset'),
                reputation_min=ports.validate_int(rep_min, default=None, minimum=0, maximum=100, name='reputation_min') if str(rep_min or '').strip() != '' else None,
                reputation_max=ports.validate_int(rep_max, default=None, minimum=0, maximum=100, name='reputation_max') if str(rep_max or '').strip() != '' else None,
            )
        except Exception as exc:
            ports.admin_event('error', f'handling users query failed: {exc}')
            ports.log_admin_api_timing('/api/feedback/handling/users', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '账号数据库不可用'}), 500
        with ports.state_lock():
            online = ports.admin_online_user_map()
        for user in data.get('users', []):
            user['online'] = online.get(str(user.get('username', '')).lower())
            try:
                user['recent_ips'] = ports.list_user_recent_ips(user.get('id'), limit=5)
            except Exception:
                user['recent_ips'] = []
            if user.get('online') and user['online'].get('ip'):
                ip = str(user['online'].get('ip') or '').strip()
                if ip and not any(item.get('ip') == ip for item in user['recent_ips']):
                    user['recent_ips'].insert(0, {'ip': ip, 'last_seen_at': ports.iso_now(), 'count': 0, 'related_users': []})
            user.pop('skin', None)
        ports.log_admin_api_timing(
            '/api/feedback/handling/users',
            (time.perf_counter() - started) * 1000,
            rows=len(data.get('users') or []),
            total=data.get('total'),
            limit=data.get('limit'),
            offset=data.get('offset'),
        )
        return jsonify({'success': True, **data})

    @app.route('/api/feedback/handling/users/<int:user_id>/ban', methods=['POST', 'PATCH'])
    def handling_user_ban(user_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        try:
            banned = bool(data.get('banned', True))
            reason = ports.validate_str(data.get('reason', ''), max_len=300, name='reason', truncate=True)
            duration_seconds = ports.validate_int(data.get('duration_seconds', 0), default=0, minimum=0, maximum=60 * 60 * 24 * 1000, name='duration_seconds')
        except ValueError as exc:
            return ports.json_error(str(exc), 400)
        if request.method == 'PATCH':
            user, error = ports.update_active_user_ban(user_id, reason, duration_seconds=duration_seconds or None)
            if error:
                return ports.json_error(error, 400)
            ports.clear_leaderboard_cache()
            ports.admin_event('moderation', f'handling updated user ban {user.get("username") if user else user_id}: {reason or "-"}')
            return jsonify({'success': True, 'user': user, 'kicked': 0})
        user, error = ports.admin_set_user_ban(user_id, banned, reason, duration_seconds=duration_seconds or None)
        if error:
            return ports.json_error(error, 400)
        ports.clear_leaderboard_cache()
        kicked = []
        if banned:
            status = ports.get_user_ban_status(user_id=user.get('id'), username=user.get('username')) if user else {'banned': True}
            with ports.state_lock():
                kicked = list(ports.online_sids_for_user(user_id=user.get('id'), username=user.get('username') if user else ''))
            for sid in kicked:
                ports.socketio().emit('server_error', {'message': ports.ban_error_payload(status).get('reason', '账号已被封禁')}, room=sid)
                ports.socketio().emit('kicked', {'reason': 'account banned'}, room=sid)
                ports.socketio().server.disconnect(sid)
            if kicked:
                ports.broadcast_lobby()
        ports.admin_event('moderation', f'handling {"banned" if banned else "unbanned"} user {user.get("username") if user else user_id}: {reason or "-"}')
        return jsonify({'success': True, 'user': user, 'kicked': len(kicked)})

    @app.route('/api/feedback/handling/users/<int:user_id>')
    def handling_user_detail(user_id):
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            detail = ports.get_admin_user_detail(
                user_id,
                ports.validate_int(request.args.get('match_limit', 20), default=20, minimum=1, maximum=50, name='match_limit'),
            )
            if not detail:
                return ports.json_error('用户不存在', 404)
            detail['user']['recent_ips'] = ports.list_user_recent_ips(user_id, limit=8)
            with ports.state_lock():
                online = ports.admin_online_user_map()
            detail['user']['online'] = online.get(str(detail['user'].get('username', '')).lower())
            ports.log_admin_api_timing('/api/feedback/handling/users/detail', (time.perf_counter() - started) * 1000, user=user_id, rows=1)
            return jsonify({'success': True, **detail})
        except Exception as exc:
            ports.admin_event('error', f'handling user detail failed: {exc}')
            ports.log_admin_api_timing('/api/feedback/handling/users/detail', (time.perf_counter() - started) * 1000, user=user_id, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '账号数据库不可用'}), 500

    @app.route('/api/feedback/handling/currency-risks')
    def handling_currency_risks():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            from gtn.application.currency_risk import scan as scan_currency_risks
            day = ports.validate_str(request.args.get('day', ''), min_len=0, max_len=10, name='day')
            limit = ports.validate_int(request.args.get('limit', 50), default=50, minimum=1, maximum=200, name='limit')

            def _load():
                with ports.get_db_connection() as conn:
                    return scan_currency_risks(conn, day=day or None, limit=limit)

            data = ports.run_off_event_loop(_load)
            ports.log_admin_api_timing(
                '/api/feedback/handling/currency-risks',
                (time.perf_counter() - started) * 1000,
                rows=len(data.get('items') or []),
                total=data.get('total'),
                day=data.get('day'),
            )
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'handling currency risks query failed: {exc}')
            ports.log_admin_api_timing('/api/feedback/handling/currency-risks', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '流水数据库不可用'}), 500

    @app.route('/api/feedback/handling/story-checkpoints')
    def handling_story_checkpoints():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            day = ports.validate_str(request.args.get('day', ''), min_len=0, max_len=10, name='day')
            limit = ports.validate_int(request.args.get('limit', 50), default=50, minimum=1, maximum=200, name='limit')

            def _load():
                items = ports.db_module().list_story_checkpoint_failures(limit=limit, day=day or None)
                summary = ports.db_module().story_checkpoint_failure_summary(day=day or None)
                return {'items': items, 'counts': summary.get('by_reason') or {}, 'total': summary.get('total') or 0}

            data = ports.run_off_event_loop(_load)
            ports.log_admin_api_timing(
                '/api/feedback/handling/story-checkpoints',
                (time.perf_counter() - started) * 1000,
                rows=len(data.get('items') or []),
                total=data.get('total'),
            )
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'handling story checkpoints query failed: {exc}')
            ports.log_admin_api_timing('/api/feedback/handling/story-checkpoints', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '校验数据库不可用'}), 500

    @app.route('/api/feedback/handling/matches')
    def handling_matches():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            # 冷缓存下这条搜索要 3 秒+（summary_json LIKE 全表扫），丢线程池执行。
            data = ports.run_off_event_loop(
                ports.search_handling_matches,
                query=request.args.get('query', ''),
                mode=request.args.get('mode', 'all'),
                risk=request.args.get('risk', 'all'),
                limit=ports.validate_int(request.args.get('limit', 30), default=30, minimum=1, maximum=50, name='limit'),
                offset=ports.validate_int(request.args.get('offset', 0), default=0, minimum=0, maximum=1000000, name='offset'),
            )
            ports.log_admin_api_timing(
                '/api/feedback/handling/matches',
                (time.perf_counter() - started) * 1000,
                rows=len(data.get('items') or []),
                total=data.get('total'),
                limit=data.get('limit'),
            )
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'handling matches query failed: {exc}')
            ports.log_admin_api_timing('/api/feedback/handling/matches', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/feedback/handling/moderation')
    def handling_moderation_records():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            kind = ports.validate_str(request.args.get('kind', 'all'), min_len=1, max_len=20, pattern=r'[A-Za-z_]+', name='kind')
            data = ports.list_active_moderation_records(
                kind=kind,
                limit=ports.validate_int(request.args.get('limit', 40), default=40, minimum=1, maximum=50, name='limit'),
                offset=ports.validate_int(request.args.get('offset', 0), default=0, minimum=0, maximum=1000000, name='offset'),
            )
            ports.log_admin_api_timing(
                '/api/feedback/handling/moderation',
                (time.perf_counter() - started) * 1000,
                rows=len(data.get('items') or []),
                total=data.get('total'),
                limit=data.get('limit'),
            )
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'handling moderation query failed: {exc}')
            ports.log_admin_api_timing('/api/feedback/handling/moderation', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '处罚记录暂时不可用'}), 500

    @app.route('/api/feedback/handling/warnings/<int:warning_id>', methods=['PATCH', 'DELETE'])
    def handling_update_warning(warning_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        active = request.method != 'DELETE' and bool(data.get('active', True))
        try:
            reason = ports.validate_str(data.get('reason', ''), max_len=500, name='reason', truncate=True)
            duration_seconds = ports.validate_int(
                data.get('duration_seconds', 3600),
                default=3600,
                minimum=0,
                maximum=60 * 60 * 24 * 1000,
                name='duration_seconds',
            )
        except ValueError as exc:
            return ports.json_error(str(exc), 400)
        item, error = ports.update_user_warning(warning_id, reason, duration_seconds, active=active)
        if error:
            return ports.json_error(error, 400)
        ports.notify_user_warning_record(item, active=active)
        ports.admin_event('moderation', f'handling {"updated" if active else "ended"} warning #{warning_id}: {reason or "-"}')
        return jsonify({'success': True, 'warning': item})

    @app.route('/api/feedback/handling/ip-bans')
    def handling_ip_bans():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            active_only = str(request.args.get('active', '1')).strip().lower() not in {'0', 'false', 'no', 'all'}
            data = ports.list_ip_bans(
                active_only=active_only,
                limit=ports.validate_int(request.args.get('limit', 30), default=30, minimum=1, maximum=50, name='limit'),
                offset=ports.validate_int(request.args.get('offset', 0), default=0, minimum=0, maximum=1000000, name='offset'),
                query=request.args.get('query', ''),
            )
            ports.log_admin_api_timing('/api/feedback/handling/ip-bans', (time.perf_counter() - started) * 1000, rows=len(data.get('items') or []), total=data.get('total'), limit=data.get('limit'))
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'handling ip ban list failed: {exc}')
            ports.log_admin_api_timing('/api/feedback/handling/ip-bans', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/feedback/handling/ip-bans', methods=['POST'])
    def handling_set_ip_ban():
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        try:
            ip = ports.validate_str(data.get('ip', ''), min_len=1, max_len=80, pattern=r'[A-Za-z0-9_.:\-]+', name='ip')
            reason = ports.validate_str(data.get('reason', ''), max_len=300, name='reason', truncate=True)
            duration_seconds = ports.validate_int(data.get('duration_seconds', 0), default=0, minimum=0, maximum=60 * 60 * 24 * 1000, name='duration_seconds')
        except ValueError as exc:
            return ports.json_error(str(exc), 400)
        row, error = ports.set_ip_ban(ip, True, reason, duration_seconds=duration_seconds or None, banned_by=session.get('username') or 'handling')
        if error:
            return ports.json_error(error, 400)
        ports.clear_ip_ban_status_cache()
        kicked = []
        with ports.state_lock():
            for sid, player in list(ports.players().items()):
                if str(player.get('ip') or '') == ip:
                    kicked.append(sid)
                    ports.remove_player_by_admin(sid)
        for sid in kicked:
            ports.socketio().emit('server_error', {'message': 'IP 已被封禁'}, room=sid)
            ports.socketio().emit('kicked', {'reason': 'ip banned'}, room=sid)
            ports.socketio().server.disconnect(sid)
        if kicked:
            ports.broadcast_lobby()
        ports.admin_event('moderation', f'handling banned ip {ip}: {reason or "-"}')
        return jsonify({'success': True, 'ip_ban': row, 'kicked': len(kicked)})

    @app.route('/api/feedback/handling/ip-bans/<path:ip>', methods=['PATCH', 'DELETE'])
    def handling_unban_ip(ip):
        if not ports.db_available():
            return ports.db_unavailable_response()
        if request.method == 'PATCH':
            data = request.get_json(silent=True) or {}
            try:
                reason = ports.validate_str(data.get('reason', ''), max_len=300, name='reason', truncate=True)
                duration_seconds = ports.validate_int(data.get('duration_seconds', 0), default=0, minimum=0, maximum=60 * 60 * 24 * 1000, name='duration_seconds')
            except ValueError as exc:
                return ports.json_error(str(exc), 400)
            row, error = ports.update_active_ip_ban(ip, reason, duration_seconds=duration_seconds or None)
            if error:
                return ports.json_error(error, 400)
            ports.clear_ip_ban_status_cache()
            ports.admin_event('moderation', f'handling updated ip ban {ip}: {reason or "-"}')
            return jsonify({'success': True, 'ip_ban': row, 'kicked': 0})
        row, error = ports.set_ip_ban(ip, False)
        if error:
            return ports.json_error(error, 400)
        ports.clear_ip_ban_status_cache()
        ports.admin_event('moderation', f'handling unbanned ip {ip}')
        return jsonify({'success': True, 'ip_ban': row})

    @app.route('/api/feedback/handling/users/<int:user_id>/reputation')
    def handling_user_reputation(user_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        entries = ports.list_reputation_ledger_entries(user_id, limit=20)
        return jsonify({'success': True, 'entries': entries})

    @app.route('/api/feedback/handling/mutes/<int:user_id>', methods=['PATCH', 'DELETE'])
    def handling_update_mute(user_id):
        if not ports.db_available():
            return ports.db_unavailable_response()
        if request.method == 'PATCH':
            data = request.get_json(silent=True) or {}
            try:
                reason = ports.validate_str(data.get('reason', ''), max_len=300, name='reason', truncate=True)
                duration_seconds = ports.validate_int(data.get('duration_seconds', 600), default=600, minimum=1, maximum=60 * 60 * 24 * 30, name='duration_seconds')
            except ValueError as exc:
                return ports.json_error(str(exc), 400)
            row, error = ports.set_user_mute(user_id, '', duration_seconds, reason, session.get('username') or 'handling')
            if error:
                return ports.json_error(error, 400)
            ports.admin_event('moderation', f'handling updated mute #{user_id}: {reason or "-"} ({duration_seconds}s)')
            return jsonify({'success': True, 'mute': row})
        removed = ports.clear_user_mute(user_id)
        if not removed:
            return ports.json_error('该账号当前没有生效中的禁言', 400)
        ports.admin_event('moderation', f'handling cleared mute #{user_id}')
        return jsonify({'success': True})
