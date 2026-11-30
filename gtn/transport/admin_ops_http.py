"""Administrative status, health, and live-operations HTTP views.

Registered at their original host slots; every host dependency is resolved through a
late-bound port at its original use site.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from flask import Flask, jsonify, request, session


@dataclass(frozen=True)
class AdminOpsHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    ADMIN_EVENTS: Callable[[], Any]
    ADMIN_GAME_CHAT_CACHE: Callable[[], Any]
    ADMIN_GAME_CHAT_VISIBLE_LIMIT: Callable[[], Any]
    DB_AVAILABLE: Callable[[], Any]
    GTN_DRAIN_FILE: Callable[[], Any]
    GTN_GIT_SHA: Callable[[], Any]
    GTN_INSTANCE: Callable[[], Any]
    GTN_INSTANCE_ID: Callable[[], Any]
    GTN_PORT: Callable[[], Any]
    GTN_STATIC_VERSION: Callable[[], Any]
    GTN_VERSION: Callable[[], Any]
    LAST_LOBBY_UPDATE_AT: Callable[[], Any]
    MATCH_HISTORY: Callable[[], Any]
    PHELREN_MAX_CONCURRENT_ACTIONS: Callable[[], Any]
    SERVER_STARTED_AT: Callable[[], Any]
    _current_account_user: Callable[..., Any]
    _direct_request_is_loopback: Callable[..., Any]
    _force_player_death_ignoring_saves: Callable[..., Any]
    _lock: Callable[[], Any]
    _room_is_terminal: Callable[..., Any]
    _solo_action_inflight_snapshot: Callable[..., Any]
    admin_event: Callable[..., Any]
    admin_game_chat_recent_locked: Callable[..., Any]
    admin_match_record: Callable[..., Any]
    broadcast_game_state: Callable[..., Any]
    broadcast_lobby: Callable[..., Any]
    current_activity_snapshot: Callable[..., Any]
    feedback_is_staff: Callable[..., Any]
    fill_room_draft_by_admin: Callable[..., Any]
    get_admin_status_payload_cached: Callable[..., Any]
    get_admin_status_payload_light: Callable[..., Any]
    get_db_connection: Callable[..., Any]
    is_admin_authenticated: Callable[..., Any]
    is_admin_console_authenticated: Callable[..., Any]
    is_instance_draining: Callable[..., Any]
    iso_now: Callable[..., Any]
    log_admin_api_timing: Callable[..., Any]
    loop_lag_health_payload: Callable[..., Any]
    players: Callable[[], Any]
    psutil: Callable[[], Any]
    recent_suspicious_events: Callable[..., Any]
    remove_player_by_admin: Callable[..., Any]
    room_player_nickname: Callable[..., Any]
    rooms: Callable[[], Any]
    send_admin_game_chat_message: Callable[..., Any]
    send_system_broadcast: Callable[..., Any]
    set_instance_draining: Callable[..., Any]
    set_room_player_attr: Callable[..., Any]
    socketio: Callable[[], Any]
    validate_int: Callable[..., Any]


def install_admin_status_health_api(app: Flask, *, ports: AdminOpsHttpPorts) -> None:
    """Register the administrative status and health views in their original order."""

    @app.route('/api/admin/status')
    def admin_status():
        started = time.perf_counter()
        full = str(request.args.get('full', '')).lower() in {'1', 'true', 'yes', 'full'}
        try:
            payload = ports.get_admin_status_payload_cached() if full else ports.get_admin_status_payload_light()
            ports.log_admin_api_timing(
                '/api/admin/status/full' if full else '/api/admin/status/light',
                (time.perf_counter() - started) * 1000,
                players=len(payload.get('players') or []),
                rooms=len(payload.get('rooms') or []),
                cached=bool(payload.get('cached')),
                stale=bool(payload.get('stale')),
            )
            return jsonify(payload)
        except Exception as exc:
            ports.admin_event('error', f'admin status failed: {exc}')
            payload = {
                'success': False,
                'error': str(exc),
                'metrics': {
                    'time': ports.iso_now(),
                    'uptime_seconds': max(0, int(time.time() - ports.SERVER_STARTED_AT())),
                    'metrics_error': str(exc),
                },
                'summary': {
                    'online_players': 0,
                    'lobby_players': 0,
                    'story_players': 0,
                    'rooms': 0,
                    'spectators': 0,
                    'history_count': 0,
                },
                'players': [],
                'rooms': [],
                'events': list(ports.ADMIN_EVENTS())[:120],
                'suspicious_events': ports.recent_suspicious_events(120),
                'history': list(ports.MATCH_HISTORY())[:80],
            }
            ports.log_admin_api_timing('/api/admin/status', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
        return jsonify(payload)


    @app.route('/api/admin/drain', methods=['GET', 'POST'])
    def admin_drain():
        if request.method == 'POST':
            data = request.get_json(silent=True) or {}
            value = bool(data.get('draining'))
            ports.set_instance_draining(value)
            ports.admin_event('deploy', f'instance drain set to {value}', instance_id=ports.GTN_INSTANCE_ID())
        return jsonify({
            'success': True,
            'instance': ports.GTN_INSTANCE(),
            'instance_id': ports.GTN_INSTANCE_ID(),
            'version': ports.GTN_VERSION(),
            'port': ports.GTN_PORT(),
            'draining': ports.is_instance_draining(),
            'drain_file': ports.GTN_DRAIN_FILE(),
            'rooms': len(ports.rooms()),
            'players': len(ports.players()),
        })


    @app.route('/api/admin/security/suspicious')
    def admin_security_suspicious():
        if not ports.is_admin_authenticated():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        try:
            limit = ports.validate_int(request.args.get('limit', 100), default=100, minimum=1, maximum=500, name='limit')
            return jsonify({'success': True, 'items': ports.recent_suspicious_events(limit)})
        except Exception as exc:
            ports.admin_event('error', f'admin suspicious events failed: {exc}')
            return jsonify({'success': False, 'error': str(exc)}), 500


    @app.route('/api/healthz')
    def healthz():
        detailed = ports._direct_request_is_loopback() or ports.is_admin_authenticated() or ports.is_admin_console_authenticated()
        if not detailed and session.get('user_id'):
            account_user = ports._current_account_user(allow_remember=False)
            if account_user:
                try:
                    detailed = bool(ports.feedback_is_staff(account_user.get('id')))
                except Exception:
                    detailed = False
        if not detailed:
            response = jsonify({
                'success': True,
                'draining': ports.is_instance_draining(),
            })
            response.headers['Cache-Control'] = 'no-store'
            return response
        response = jsonify({
            'success': True,
            'instance': ports.GTN_INSTANCE(),
            'instance_id': ports.GTN_INSTANCE_ID(),
            'version': ports.GTN_VERSION(),
            'git_sha': ports.GTN_GIT_SHA(),
            'port': ports.GTN_PORT(),
            'draining': ports.is_instance_draining(),
            'drain_file': ports.GTN_DRAIN_FILE(),
            'git_branch': os.environ.get('GTN_GIT_BRANCH', 'main').strip() or 'main',
            'time': ports.iso_now(),
            'uptime_seconds': max(0, int(time.time() - ports.SERVER_STARTED_AT())),
            'players': len(ports.players()),
            'rooms': len(ports.rooms()),
            'psutil_available': ports.psutil() is not None,
        })
        response.headers['Cache-Control'] = 'no-store'
        return response


def install_admin_health_full_api(app: Flask, *, ports: AdminOpsHttpPorts) -> None:
    """Register the full health view in its original slot."""

    @app.route('/api/health/full')
    def health_full():
        forwarded = str(request.headers.get('X-Forwarded-For') or '').strip()
        direct_loopback = not forwarded and str(request.remote_addr or '') in {'127.0.0.1', '::1'}
        staff_account = False
        account_user = ports._current_account_user(allow_remember=False) if session.get('user_id') else None
        if account_user:
            try:
                staff_account = bool(ports.feedback_is_staff(account_user.get('id')))
            except Exception:
                staff_account = False
        if not (
            direct_loopback
            or staff_account
            or ports.is_admin_authenticated()
            or ports.is_admin_console_authenticated()
        ):
            return jsonify({'success': False, 'error': 'forbidden'}), 403
        db_ok = False
        db_error = ''
        try:
            if ports.DB_AVAILABLE():
                with ports.get_db_connection() as conn:
                    conn.execute('SELECT 1').fetchone()
                db_ok = True
            else:
                db_error = 'database unavailable'
        except Exception as exc:
            db_error = str(exc)
        global_lock_busy = False
        global_lock_snapshot = ports._lock().snapshot() if hasattr(ports._lock(), 'snapshot') else {}
        action_inflight = ports._solo_action_inflight_snapshot()
        room_count = active_room_count = game_over_room_count = 0
        ai_room_count = ai_active_room_count = 0
        player_count = lobby_count = 0
        room_action_busy_count = ai_action_busy_count = game_over_action_busy_count = 0
        pending_response_count = pending_choice_count = pending_v2_ui_count = 0
        acquired_global_lock = ports._lock().acquire(blocking=False)
        if acquired_global_lock:
            try:
                room_count = len(ports.rooms())
                player_count = len(ports.players())
                lobby_count = sum(1 for p in ports.players().values() if p.get('status') == 'lobby')
                for room in list(ports.rooms().values()):
                    engine = getattr(room, 'engine', None)
                    game_over = ports._room_is_terminal(room)
                    ai_match = bool(getattr(room, 'ai_match', False))
                    if game_over:
                        game_over_room_count += 1
                    else:
                        active_room_count += 1
                    if ai_match:
                        ai_room_count += 1
                        if not game_over:
                            ai_active_room_count += 1
                    lock = getattr(room, 'action_lock', None)
                    if lock is not None:
                        acquired = lock.acquire(blocking=False)
                        if acquired:
                            lock.release()
                        else:
                            room_action_busy_count += 1
                            if ai_match:
                                ai_action_busy_count += 1
                            if game_over:
                                game_over_action_busy_count += 1
                    if engine is not None:
                        pending_response_count += 1 if getattr(engine, 'pending_response', None) else 0
                        pending_choice_count += 1 if getattr(engine, 'pending_choice', None) else 0
                        pending_v2_ui_count += 1 if getattr(engine, 'pending_v2_ui', None) else 0
            finally:
                ports._lock().release()
        else:
            global_lock_busy = True
            global_lock_snapshot = ports._lock().snapshot() if hasattr(ports._lock(), 'snapshot') else global_lock_snapshot
        last_lobby_age_seconds = None
        if ports.LAST_LOBBY_UPDATE_AT():
            try:
                last_lobby_age_seconds = max(0, int(time.time() - datetime.fromisoformat(str(ports.LAST_LOBBY_UPDATE_AT()).replace('Z', '+00:00')).timestamp()))
            except Exception:
                last_lobby_age_seconds = None
        return jsonify({
            'success': True,
            'time': ports.iso_now(),
            'instance': ports.GTN_INSTANCE(),
            'instance_id': ports.GTN_INSTANCE_ID(),
            'version': ports.GTN_VERSION(),
            'git_sha': ports.GTN_GIT_SHA(),
            'static_version': ports.GTN_STATIC_VERSION(),
            'draining': ports.is_instance_draining(),
            'drain_file': ports.GTN_DRAIN_FILE(),
            'db_ok': db_ok,
            'db_error': db_error,
            'socket_ok': True,
            'global_lock_busy': global_lock_busy,
            'global_lock_held_seconds': global_lock_snapshot.get('held_seconds', 0),
            'global_lock_owner': global_lock_snapshot.get('owner'),
            'global_lock_depth': global_lock_snapshot.get('depth', 0),
            'global_lock_stack': global_lock_snapshot.get('stack', []),
            'room_count': room_count,
            'active_room_count': active_room_count,
            'game_over_room_count': game_over_room_count,
            'ai_room_count': ai_room_count,
            'ai_active_room_count': ai_active_room_count,
            'player_count': player_count,
            'lobby_player_count': lobby_count,
            'last_lobby_update_at': ports.LAST_LOBBY_UPDATE_AT(),
            'last_lobby_update_age_seconds': last_lobby_age_seconds,
            'room_action_busy_count': room_action_busy_count,
            'ai_action_busy_count': ai_action_busy_count,
            'game_over_action_busy_count': game_over_action_busy_count,
            'solo_action_inflight_count': action_inflight['training'],
            'phelren_action_inflight_count': action_inflight['phelren'],
            'phelren_action_capacity': ports.PHELREN_MAX_CONCURRENT_ACTIONS(),
            'phelren_action_generation': action_inflight['phelren_state']['generation'],
            'phelren_action_running_count': action_inflight['phelren_state']['current_running_count'],
            'phelren_action_waiting_count': action_inflight['phelren_state']['current_waiting_count'],
            'phelren_action_retired_count': action_inflight['phelren_state']['retired_count'],
            'phelren_retired_session_count': action_inflight['phelren_state']['retired_identity_count'],
            'phelren_action_stale_count': action_inflight['phelren_state']['stale_count'],
            'phelren_action_oldest_age_seconds': action_inflight['phelren_state']['oldest_running_age_seconds'],
            'phelren_capacity_recovery_count': action_inflight['phelren_state']['recovery_count'],
            'phelren_capacity_recovery_exhausted': action_inflight['phelren_state']['recovery_exhausted'],
            'pending_response_count': pending_response_count,
            'pending_choice_count': pending_choice_count,
            'pending_v2_ui_count': pending_v2_ui_count,
            'uptime_seconds': max(0, int(time.time() - ports.SERVER_STARTED_AT())),
            # 卡顿诊断：最近 5 分钟的事件循环延迟分布 + 当前/最近在跑什么。
            'loop_lag': ports.loop_lag_health_payload(),
            'current_activity': ports.current_activity_snapshot(),
        })


def install_admin_roster_api(app: Flask, *, ports: AdminOpsHttpPorts) -> None:
    """Register the administrative roster views in their original order."""

    @app.route('/api/admin/ls')
    def admin_ls():
        with ports._lock():
            player_list = []
            for sid, p in ports.players().items():
                player_list.append({
                    'sid': sid,
                    'nickname': p['nickname'],
                    'status': p['status'],
                    'room_id': p.get('room_id'),
                })
            room_list = []
            for rid, room in ports.rooms().items():
                e = room.engine
                p_names = []
                for psid in room.player_sids:
                    name = ports.room_player_nickname(room, psid, '?')
                    p_names.append(name if psid in ports.players() else f'{name}(离线)')
                room_list.append({
                    'room_id': rid,
                    'players': p_names,
                    'phase': e.phase,
                    'round': e.round_num,
                    'spectators': len(room.spectators),
                })
        return jsonify({'players': player_list, 'rooms': room_list})


    @app.route('/api/admin/kick', methods=['POST'])
    def admin_kick():
        data = request.get_json(force=True)
        sid = data.get('sid', '')
        with ports._lock():
            if sid not in ports.players():
                return jsonify({'success': False, 'error': 'player not found'}), 404
            room_id = ports.players()[sid].get('room_id')
            if room_id is not None and room_id in ports.rooms():
                ports.admin_match_record(ports.rooms()[room_id], result='admin_kick')
            nickname = ports.remove_player_by_admin(sid)
        ports.socketio().emit('kicked', {'reason': 'kicked by admin'}, room=sid)
        ports.broadcast_lobby()
        ports.admin_event('admin', f'kicked {nickname}')
        return jsonify({'success': True, 'nickname': nickname})


    @app.route('/api/admin/broadcast', methods=['POST'])
    def admin_broadcast():
        data = request.get_json(force=True)
        msg = data.get('message', '')
        if not msg.strip():
            return jsonify({'success': False, 'error': 'empty message'}), 400
        ports.send_system_broadcast(msg)
        ports.admin_event('admin', f'broadcast: {msg}')
        return jsonify({'success': True})


    @app.route('/api/admin/game-chat')
    def admin_game_chat():
        started = time.perf_counter()
        try:
            limit = max(1, min(int(request.args.get('limit', ports.ADMIN_GAME_CHAT_VISIBLE_LIMIT())), ports.ADMIN_GAME_CHAT_VISIBLE_LIMIT()))
        except (TypeError, ValueError):
            limit = ports.ADMIN_GAME_CHAT_VISIBLE_LIMIT()
        with ports._lock():
            items = ports.admin_game_chat_recent_locked(limit)
            total_cached = len(ports.ADMIN_GAME_CHAT_CACHE())
        ports.log_admin_api_timing('/api/admin/game-chat', (time.perf_counter() - started) * 1000, rows=len(items), total=total_cached, limit=limit)
        return jsonify({
            'success': True,
            'items': items,
            'limit': limit,
            'total_cached': total_cached,
        })


    @app.route('/api/admin/game-chat/send', methods=['POST'])
    def admin_game_chat_send():
        data = request.get_json(silent=True) or {}
        result, error = ports.send_admin_game_chat_message(data.get('text', ''))
        if error:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, **result})


def install_admin_room_actions_api(app: Flask, *, ports: AdminOpsHttpPorts) -> None:
    """Register the administrative room action views in their original order."""

    @app.route('/api/admin/room/<int:room_id>/skip', methods=['POST'])
    def admin_skip(room_id):
        with ports._lock():
            if room_id not in ports.rooms():
                return jsonify({'success': False, 'error': 'room not found'}), 404
            room = ports.rooms()[room_id]
            e = room.engine
            if e.game_over:
                return jsonify({'success': False, 'error': 'game already over'}), 400
            if e.phase in ('action', 'draw'):
                e._end_player_turn(e.current_player)
                ports.broadcast_game_state(room)
                ports.admin_event('admin', f'skipped room {room_id}')
                return jsonify({'success': True, 'phase': e.phase, 'current_player': e.current_player})
            return jsonify({'success': False, 'error': f'cannot skip during phase {e.phase}'}), 400


    @app.route('/api/admin/room/<int:room_id>/endgame', methods=['POST'])
    def admin_endgame(room_id):
        data = request.get_json(force=True)
        winner = data.get('winner', 0)
        if winner not in (0, 1):
            return jsonify({'success': False, 'error': 'winner must be 0 or 1'}), 400
        with ports._lock():
            if room_id not in ports.rooms():
                return jsonify({'success': False, 'error': 'room not found'}), 404
            room = ports.rooms()[room_id]
            e = room.engine
            loser = 1 - winner
            ports._force_player_death_ignoring_saves(room, loser, e.pn(loser), '被管理员强制结束', log=False, check_game_over=False)
            e._check_game_over()
            ports.admin_match_record(room, result='admin_endgame')
            ports.broadcast_game_state(room)
            ports.admin_event('admin', f'endgame room {room_id} winner={winner}')
            return jsonify({'success': True, 'winner': e.winner})


    @app.route('/api/admin/room/<int:room_id>/draftfill', methods=['POST'])
    def admin_draftfill(room_id):
        ok, result = ports.fill_room_draft_by_admin(room_id)
        if not ok:
            return jsonify({'success': False, 'error': result}), 400
        return jsonify({'success': True, **result})


def install_admin_room_set_api(app: Flask, *, ports: AdminOpsHttpPorts) -> None:
    """Register the administrative room set-attribute view in its original slot."""

    @app.route('/api/admin/room/<int:room_id>/set', methods=['POST'])
    def admin_set_attr(room_id):
        data = request.get_json(force=True)
        pidx = data.get('player', -1)
        key = data.get('key', '')
        val = data.get('value', 0)
        ok, output = ports.set_room_player_attr(room_id, pidx, key, val)
        if not ok:
            return jsonify({'success': False, 'error': output}), 400
        ports.admin_event('admin', f'set room {room_id} player {pidx} {key}={val}')
        return jsonify({'success': True})
