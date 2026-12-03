"""Three public minigame pages, two scoped service worker script routes and the JSON minigame API.

The composition root calls the installers at their original registration sites.
This module does not own authentication, ticketing, game rules or host storage;
the JSON API receives every host dependency through MinigameApiPorts.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
import os
import sqlite3
import time
from typing import Any

from flask import Flask, jsonify, render_template, request, send_from_directory
from flask.typing import ResponseReturnValue

from gtn.minigames import minigame_2048, minigame_2048_service, minigame_registry


Identity = tuple[int, str]
GuestGuard = Callable[[], tuple[Identity | None, ResponseReturnValue | None]]


def install_minigame_pages(
    app: Flask,
    *,
    guest_guard: GuestGuard,
    account_role_type: Callable[[int], str],
    admin_event: Callable[[str, str], None],
    is_beta_instance: Callable[[], bool],
    static_version: Callable[[], str],
) -> None:
    def page_account_context(identity: Identity | None) -> dict[str, Any]:
        user_id, username = identity if identity else (None, '')
        role_type = 'none'
        if user_id is not None:
            try:
                role_type = account_role_type(user_id)
            except Exception as exc:
                admin_event('error', f'minigame page role lookup failed: {exc}')
        return {
            'username': username,
            'user_id': user_id,
            'role_type': role_type,
            'chat_role': role_type if role_type in ('admin', 'staff') else 'player',
            'beta_mode': is_beta_instance(),
        }

    @app.route('/minigame')
    def minigame_hub_page():
        """休闲花园首页：小游戏列表。

        游客也能直接进（2026-09-25）：页面渲染不需要登录，卡片照常显示。
        ``?from=lobby`` 表示是从多人大厅进来的：返回按钮要回到大厅（并让大厅记住原位置），
        卡片链接也把来源带上，这样一路返回都能回到来处。
        """

        identity, denied = guest_guard()
        if denied is not None:
            return denied
        from_key = minigame_registry.normalize_from(request.args.get('from'))
        return render_template(
            'minigame_hub.html',
            **page_account_context(identity),
            static_version=static_version(),
            from_key=from_key,
            hub_back_href=minigame_registry.minigame_hub_back_href(from_key),
            game_card_links={
                key: minigame_registry.with_from(entry['path'], from_key)
                for key, entry in minigame_registry.MINIGAMES.items()
            },
        )


    @app.route('/minigame/2048')
    def minigame_2048_page():
        identity, denied = guest_guard()
        if denied is not None:
            return denied
        from_key = minigame_registry.normalize_from(request.args.get('from'))
        return render_template(
            'minigame_2048.html',
            **page_account_context(identity),
            static_version=static_version(),
            rarity_table=minigame_2048.rarity_table_payload(),
            minigame_window_days=minigame_2048_service.RULES_WINDOW_DAYS,
            champion_prizes=minigame_2048_service.PRIZE_BY_RANK,
            champion_min_accounts=minigame_2048_service.CHAMPION_MIN_ACCOUNTS,
            from_key=from_key,
            back_href=minigame_registry.with_from('/minigame', from_key),
        )


    @app.route('/minigame/suika')
    def minigame_suika_page():
        """休闲花园 ·「合成大花花」页面（登录账号即可，见 _minigame_suika_guard）。

        规则与贴图都在前端：贴图是故事模式敌人图，物理核心是 static/js/suika_core.js，
        服务端只渲染页面外壳；成绩同步 / 排行榜走 minigame 那套表。
        """

        identity, denied = guest_guard()
        if denied is not None:
            return denied
        from_key = minigame_registry.normalize_from(request.args.get('from'))
        return render_template(
            'minigame_suika.html',
            **page_account_context(identity),
            static_version=static_version(),
            from_key=from_key,
            back_href=minigame_registry.with_from('/minigame', from_key),
        )


def install_minigame_service_workers(app: Flask, *, static_root: str) -> None:
    @app.route('/minigame/suika/sw.js')
    def minigame_suika_service_worker():
        """局部 Service Worker（scope=/minigame/suika），只缓存这一页的外壳。"""

        response = send_from_directory(
            os.path.join(static_root, 'minigame-suika'),
            'sw.js',
            mimetype='application/javascript',
        )
        response.headers['Service-Worker-Allowed'] = '/minigame/suika'
        response.headers['Cache-Control'] = 'no-cache'
        return response


    @app.route('/minigame/2048/sw.js')
    def minigame_2048_service_worker():
        """局部 Service Worker（scope=/minigame/2048），只缓存这一页的外壳。"""

        response = send_from_directory(
            os.path.join(static_root, 'minigame-2048'),
            'sw.js',
            mimetype='application/javascript',
        )
        response.headers['Service-Worker-Allowed'] = '/minigame/2048'
        response.headers['Cache-Control'] = 'no-cache'
        return response


# JSON minigame API shared by the hub pages and their clients.
#
# The composition root builds the port bag at the original registration site so
# request-time configuration and monkeypatches of the host module keep working.
class _LateBoundModule:
    """Resolve host module attributes at call time instead of at install time."""

    __slots__ = ('_lookup',)

    def __init__(self, lookup: Callable[[], Any]) -> None:
        object.__setattr__(self, '_lookup', lookup)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, '_lookup')(), name)


@dataclass(frozen=True)
class MinigameApiPorts:
    admin_event: Callable[..., None]
    db_busy_response: Callable[[BaseException], ResponseReturnValue]
    get_db_connection: Callable[[], Any]
    json_error: Callable[[str, int], ResponseReturnValue]
    leisure_ticket: Callable[[], Any]
    minigame_2048_guard: Callable[[], tuple[Identity | None, ResponseReturnValue | None]]
    minigame_2048_service: Callable[[], Any]
    minigame_guest_guard: GuestGuard
    minigame_suika_guard: Callable[[], tuple[Identity | None, ResponseReturnValue | None]]
    minigame_suika_service: Callable[[], Any]
    play_mode_for: Callable[[sqlite3.Connection, int], str]
    public_identity_batch_conn: Callable[..., Any]
    rate_limited: Callable[..., bool]
    run_off_event_loop: Callable[..., Any]


def _minigame_ticket_gates(
    ports: MinigameApiPorts,
) -> tuple[Callable[..., bool], Callable[..., ResponseReturnValue]]:
    """Build the leisure-ticket gate closures shared by both JSON API installers."""

    _json_error = ports.json_error
    admin_event = ports.admin_event
    get_db_connection = ports.get_db_connection
    leisure_ticket = _LateBoundModule(ports.leisure_ticket)

    def _leisure_ticket_gate_ok(user_id):
        """休闲分数同步/开局的门票校验（2026-10-14 修复免费游玩漏洞）。

    此前门票只在页面进门时扣、结算时发奖，分数同步/重开完全不查——无票或
    10 分钟游玩期用完的玩家可以无限继续游玩。本校验只读（高频同步安全）：
    登录玩家必须有剩余游玩期的门票会话；游客（user_id None）与免费时段
    不受限（游客本就不发奖励）。校验异常按无票处理（fail-closed）。"""
        if user_id is None:
            return True
        try:
            if leisure_ticket.is_free_entry_now():
                return True
            def remaining_seconds():
                with closing(get_db_connection()) as conn, conn:
                    return leisure_ticket.session_remaining_seconds(conn, int(user_id))

            remaining = ports.run_off_event_loop(remaining_seconds)
            return remaining is not None and float(remaining) > 0
        except Exception as exc:
            admin_event('error', f'leisure sync ticket check failed: {exc}')
            return False


    def _leisure_ticket_gate_denied():
        return _json_error(
            '游玩时间已用完或门票未生效：请回休闲花园主页重新进入',
            403,
            code='LEISURE_TICKET_REQUIRED',
        )

    return _leisure_ticket_gate_ok, _leisure_ticket_gate_denied


def install_minigame_api(app: Flask, *, ports: MinigameApiPorts) -> None:
    """Install the JSON minigame endpoints at the host's original registration site."""

    from gtn.minigames import leisure_sessions

    _db_busy_response = ports.db_busy_response
    _json_error = ports.json_error
    _leisure_play_mode_for = ports.play_mode_for
    _minigame_2048_guard = ports.minigame_2048_guard
    _minigame_2048_rate_limited = ports.rate_limited
    _minigame_guest_guard = ports.minigame_guest_guard
    _minigame_suika_guard = ports.minigame_suika_guard
    admin_event = ports.admin_event
    get_db_connection = ports.get_db_connection
    leisure_ticket = _LateBoundModule(ports.leisure_ticket)
    minigame_2048_service = _LateBoundModule(ports.minigame_2048_service)
    minigame_suika_service = _LateBoundModule(ports.minigame_suika_service)
    public_identity_batch_conn = ports.public_identity_batch_conn
    _leisure_ticket_gate_ok, _leisure_ticket_gate_denied = _minigame_ticket_gates(ports)


    @app.route('/api/minigame/suika/state')
    def api_minigame_suika_state():
        """合成大花花的云端存档：没有活动局就开一局（每次分数变化都会 sync 到这里）。"""

        identity, denied = _minigame_suika_guard()
        if denied is not None:
            return denied
        if _minigame_2048_rate_limited(f'u{identity[0]}', 'minigame_suika_state', limit=1200):
            return _json_error('操作太频繁，请稍后再试', 429)
        user_id = identity[0]

        def read_state():
            with leisure_sessions.game_operation_lock(user_id), closing(get_db_connection()) as conn, conn:
                game = minigame_suika_service.load_state(
                    conn, user_id, play_mode=_leisure_play_mode_for(conn, user_id),
                )
                return game, minigame_suika_service.self_entry(conn, user_id, window='14d')

        try:
            game, me = ports.run_off_event_loop(read_state)
        except Exception as exc:
            admin_event('error', f'suika state failed: {exc}')
            return _json_error('读存档失败，本地进度已保留', 500)
        return jsonify({
            'success': True,
            'game': game,
            'me': me,
            'rules': {
                'rules_version': minigame_suika_service.RULES_VERSION,
                'window_days': minigame_2048_service.RULES_WINDOW_DAYS,
                'champion_prizes': minigame_2048_service.PRIZE_BY_RANK,
                'champion_min_accounts': minigame_2048_service.CHAMPION_MIN_ACCOUNTS,
            },
        })


    @app.route('/api/minigame/history', methods=['GET'])
    def api_minigame_history():
        """玩家自查休闲花园游玩记录（两游戏合并：种类/最终得分/结算荆露）。"""

        identity, denied = _minigame_suika_guard()  # 登录即可查自己的记录
        if denied is not None:
            return denied
        if _minigame_2048_rate_limited(f'u{identity[0]}', 'minigame_history', limit=60):
            return _json_error('查询太频繁，请稍后再试', 429)
        try:
            limit = min(50, max(1, int(request.args.get('limit') or 20)))
        except (TypeError, ValueError):
            limit = 20
        try:
            with get_db_connection() as conn:
                minigame_2048_service.ensure_schema(conn)
                minigame_suika_service.ensure_schema(conn)
                records = minigame_2048_service.player_history(conn, identity[0], limit)
        except Exception as exc:
            admin_event('error', f'minigame history failed: {exc}')
            return _json_error('查询失败，请稍后再试', 500)
        return jsonify({'success': True, 'records': records})


    @app.route('/api/minigame/heartbeat', methods=['POST'])
    def api_minigame_heartbeat():
        """休闲对局心跳（客户端 10 秒一次）；断联由服务器清扫线程强制结算。"""
        identity, denied = _minigame_guest_guard()
        if denied is not None:
            return denied
        # 游客/限流路径可能 identity=None 且无 denied：视为无会话，直接返回不活跃。
        session = leisure_sessions.heartbeat(identity[0]) if identity and identity[0] is not None else None
        remaining = None
        if session:
            remaining = max(0, int(leisure_sessions.LEISURE_SESSION_LIMIT_SECONDS
                                   - (time.time() - float(session['started_at']))))
        return jsonify({'success': True, 'active': bool(session), 'remaining_seconds': remaining})


    @app.route('/api/minigame/exit', methods=['POST'])
    def api_minigame_exit():
        """主动退出：立刻结算当前休闲对局（服务端已存分数口径）并清除计时。"""
        identity, denied = _minigame_guest_guard()
        if denied is not None:
            return denied
        if not identity or identity[0] is None:
            return jsonify({'success': True, 'settled': False})
        user_id = identity[0]

        def exit_game():
            with leisure_sessions.game_operation_lock(user_id):
                outcome = leisure_sessions.force_settle_now(user_id)
                # 主动退出结算当前局，同时结束门票计时。
                try:
                    ticket_session = leisure_ticket.finish_play_session(user_id)
                except Exception as exc:
                    admin_event('error', f'leisure exit finish session failed: {exc}')
                    ticket_session = None
                return outcome, ticket_session

        outcome, ticket_session = ports.run_off_event_loop(exit_game)
        return jsonify({
            'success': True,
            'settled': bool(outcome.get('settled')),
            'ticket_remaining': float(ticket_session['remaining']) if ticket_session else 0,
        })


    @app.route('/api/minigame/suika/sync', methods=['POST'])
    def api_minigame_suika_sync():
        """增量同步：立刻落库 + 启发式校验（物理游戏没法逐位重放，见服务模块注释）。"""

        identity, denied = _minigame_suika_guard()
        if denied is not None:
            return denied
        if not _leisure_ticket_gate_ok(identity[0] if identity else None):
            return _leisure_ticket_gate_denied()
        if _minigame_2048_rate_limited(f'u{identity[0]}', 'minigame_suika_sync', limit=600):
            return _json_error('操作太频繁，请稍后再试', 429)
        payload = request.get_json(silent=True) or {}
        game_uid = str(payload.get('game_uid') or '')[:64]
        if not game_uid:
            return _json_error('缺少局标识', 400)
        try:
            from_index = int(payload.get('from_index') or 0)
        except (TypeError, ValueError):
            return _json_error('from_index 不是数字', 400)
        claimed_score = payload.get('claimed_score')
        claimed_max_tier = payload.get('claimed_max_tier')
        source = str(payload.get('source') or 'online')
        game_over = bool(payload.get('game_over'))
        user_id = identity[0]

        def sync():
            with leisure_sessions.game_operation_lock(user_id):
                if not leisure_sessions.heartbeat(user_id):
                    leisure_sessions.begin_session(user_id, 'suika', game_uid)
                with closing(get_db_connection()) as conn, conn:
                    result = minigame_suika_service.sync_progress(
                        conn, user_id, game_uid, from_index, payload.get('drops') or [],
                        claimed_score=None if claimed_score is None else int(claimed_score),
                        claimed_max_tier=None if claimed_max_tier is None else int(claimed_max_tier),
                        source=source,
                        play_mode=_leisure_play_mode_for(conn, user_id),
                        game_over=game_over,
                        full_log=bool(payload.get('full_log')),
                    )
                # 等待客户端补传完整日志时保留当前局。
                if game_over and str((result or {}).get('status') or '') != 'retry':
                    leisure_sessions.force_settle_now(user_id)
                    result = {**(result or {}), 'server_settled': True}
                return result

        try:
            result = ports.run_off_event_loop(sync)
        except Exception as exc:
            admin_event('error', f'suika sync failed: {exc}')
            return _json_error('同步失败，本地进度已保留', 500)
        return jsonify({'success': True, **result})


    @app.route('/api/minigame/suika/restart', methods=['POST'])
    def api_minigame_suika_restart():
        """关掉旧局、开一局新的（旧局记录与未同步投放都保留）。"""

        identity, denied = _minigame_suika_guard()
        if denied is not None:
            return denied
        if not _leisure_ticket_gate_ok(identity[0] if identity else None):
            return _leisure_ticket_gate_denied()
        # 每次调用都会关一行 + 插一行，不加按账号限流就是白送的库表膨胀口子
        if _minigame_2048_rate_limited(f'u{identity[0]}', 'minigame_suika_restart', limit=60):
            return _json_error('操作太频繁，请稍后再试', 429)
        user_id = identity[0]
        payload = request.get_json(silent=True) or {}
        try:
            seed = int(payload.get('seed') or 1) & 0xFFFFFFFF
        except (TypeError, ValueError):
            seed = 1

        def restart():
            with leisure_sessions.game_operation_lock(user_id):
                active = leisure_sessions.active_session(user_id)
                if active:
                    leisure_sessions.force_settle_now(user_id, active)
                    return None
                with closing(get_db_connection()) as conn, conn:
                    game = minigame_suika_service.restart_game(
                        conn, user_id, seed=seed, play_mode=_leisure_play_mode_for(conn, user_id),
                    )
                if game and game.get('game_uid'):
                    leisure_sessions.begin_session(user_id, 'suika', game['game_uid'])
                return game

        try:
            game = ports.run_off_event_loop(restart)
            if game is None:
                return _json_error('上一局已由服务器结算（超时或退出），请稍后再开始新的一局', 409)
        except Exception as exc:
            admin_event('error', f'suika restart failed: {exc}')
            return _json_error('重新开始失败，本地进度已保留', 500)
        return jsonify({'success': True, 'game': game})


    @app.route('/api/minigame/suika/leaderboard')
    def api_minigame_suika_leaderboard():
        identity, denied = _minigame_suika_guard()
        if denied is not None:
            return denied
        if _minigame_2048_rate_limited(f'u{identity[0]}', 'minigame_suika_leaderboard', limit=300):
            return _json_error('操作太频繁，请稍后再试', 429)
        window = str(request.args.get('window') or '14d')
        if window not in ('14d', 'timed', 'all'):
            return _json_error('window 只能是 14d、timed 或 all', 400)
        try:
            limit = int(request.args.get('limit') or minigame_2048_service.DEFAULT_LEADERBOARD_LIMIT)
        except (TypeError, ValueError):
            limit = minigame_2048_service.DEFAULT_LEADERBOARD_LIMIT
        limit = max(1, min(100, limit))
        try:
            with get_db_connection() as conn:
                # 与 2048 同一套：榜单走 15 秒短缓存，self_entry 复用同一份全量榜单，
                # 不再为「我的名次」把窗口内记录再扫一遍。
                table = minigame_suika_service.leaderboard_cached(conn, window=window, limit=limit)
                full_table = minigame_suika_service.leaderboard_cached(conn, window=window, limit=0)
                me = minigame_suika_service.self_entry_from_table(full_table, identity[0])
                periods = minigame_suika_service.period_history(conn, limit=4)
                try:
                    rows = list(table.get('entries') or [])
                    if me:
                        rows.append(me)
                    identities = public_identity_batch_conn(conn, [row.get('user_id') for row in rows])
                    for row in rows:
                        info = identities.get(int(row.get('user_id') or 0)) or {}
                        row['equipped_titles'] = list(info.get('equipped_titles') or [])
                        row['name_style'] = info.get('name_style')
                        row['name_color'] = info.get('name_color')
                except Exception as exc:
                    admin_event('error', f'suika leaderboard identity lookup failed: {exc}')
        except Exception as exc:
            admin_event('error', f'suika leaderboard failed: {exc}')
            return _json_error('读取榜单失败', 500)
        return jsonify({
            'success': True,
            'table': table,
            'me': me,
            'periods': periods,
            'window_days': minigame_2048_service.RULES_WINDOW_DAYS,
            'champion_prizes': minigame_2048_service.PRIZE_BY_RANK,
            'champion_min_accounts': minigame_2048_service.CHAMPION_MIN_ACCOUNTS,
        })


def install_minigame_2048_api(app: Flask, *, ports: MinigameApiPorts) -> None:
    """Install the JSON 2048 and preference endpoints after the leisure-ticket registration site."""

    from gtn.minigames import leisure_sessions

    _db_busy_response = ports.db_busy_response
    _json_error = ports.json_error
    _leisure_play_mode_for = ports.play_mode_for
    _minigame_2048_guard = ports.minigame_2048_guard
    _minigame_2048_rate_limited = ports.rate_limited
    _minigame_guest_guard = ports.minigame_guest_guard
    _minigame_suika_guard = ports.minigame_suika_guard
    admin_event = ports.admin_event
    get_db_connection = ports.get_db_connection
    leisure_ticket = _LateBoundModule(ports.leisure_ticket)
    minigame_2048_service = _LateBoundModule(ports.minigame_2048_service)
    minigame_suika_service = _LateBoundModule(ports.minigame_suika_service)
    public_identity_batch_conn = ports.public_identity_batch_conn
    _leisure_ticket_gate_ok, _leisure_ticket_gate_denied = _minigame_ticket_gates(ports)


    def read_2048_state(user_id):
        with leisure_sessions.game_operation_lock(user_id), closing(get_db_connection()) as conn, conn:
            return minigame_2048_service.load_state(
                conn, user_id, play_mode=_leisure_play_mode_for(conn, user_id),
            )

    @app.route('/api/minigame/2048/state')
    def api_minigame_2048_state():
        identity, denied = _minigame_2048_guard()
        if denied is not None:
            return denied
        if _minigame_2048_rate_limited(
                f'u{identity[0]}', 'minigame2048_state', limit=1200):
            return _json_error('请求过于频繁，请稍后再试', 429)
        try:
            state = ports.run_off_event_loop(read_2048_state, identity[0])
            return jsonify({'success': True, **state})
        except Exception as exc:
            admin_event('error', f'2048 state failed: {exc}')
            return _json_error('读取存档失败', 500)


    @app.route('/api/minigame/2048/sync', methods=['POST'])
    def api_minigame_2048_sync():
        identity, denied = _minigame_2048_guard()
        if denied is not None:
            return denied
        if not _leisure_ticket_gate_ok(identity[0] if identity else None):
            return _leisure_ticket_gate_denied()
        if _minigame_2048_rate_limited(
                f'u{identity[0]}', 'minigame2048_sync', limit=3000):
            return _json_error('请求过于频繁，请稍后再试', 429)
        payload = request.get_json(silent=True) or {}
        ops = payload.get('ops')
        if isinstance(ops, str):
            ops_text = ops[:minigame_2048_service.MAX_SYNC_OPS]
        elif isinstance(ops, list):
            ops_text = ops
        else:
            return _json_error('ops 必须是字符串或数组', 400)
        user_id = identity[0]
        game_uid = str(payload.get('game_uid') or '')

        def sync():
            with leisure_sessions.game_operation_lock(user_id), closing(get_db_connection()) as conn, conn:
                if not leisure_sessions.heartbeat(user_id) and game_uid:
                    leisure_sessions.begin_session(user_id, '2048', game_uid)
                return minigame_2048_service.sync_progress(
                    conn, user_id, game_uid, payload.get('from_index') or 0, ops_text,
                    claimed_score=payload.get('claimed_score'),
                    claimed_cells=payload.get('claimed_cells'),
                    source=str(payload.get('source') or 'online'),
                    reached_2048=bool(payload.get('reached_2048')),
                    continued=payload.get('continued'),
                    new_game=bool(payload.get('new_game')),
                    replace_active=bool(payload.get('replace_active')),
                    seed=payload.get('seed'),
                    play_mode=_leisure_play_mode_for(conn, user_id),
                )

        try:
            result = ports.run_off_event_loop(sync)
        except sqlite3.OperationalError as exc:
            # 写锁竞争高峰（故事模式/结算 worker 并发写）会偶发 database is locked，
            # 玩家端表现为排行榜读取失败、最高分归零（GB-209）。等 250ms 重试一次。
            if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
                try:
                    time.sleep(0.25)
                    result = ports.run_off_event_loop(sync)
                except Exception as retry_exc:
                    admin_event('error', f'2048 sync failed (retry): {retry_exc}')
                    return _json_error('同步失败，本地进度已保留', 500)
            else:
                admin_event('error', f'2048 sync failed: {exc}')
                return _json_error('同步失败，本地进度已保留', 500)
        except Exception as exc:
            admin_event('error', f'2048 sync failed: {exc}')
            return _json_error('同步失败，本地进度已保留', 500)
        status = result.get('status')
        if status == 'ok':
            return jsonify({'success': True, **result})
        if status in ('conflict', 'gap', 'stale_game'):
            state = None
            try:
                state = ports.run_off_event_loop(read_2048_state, user_id)
            except Exception:
                state = None
            return jsonify({'success': False, 'conflict': True, **result,
                            'state': state}), 409
        if status == 'no_game':
            return jsonify({'success': False, 'no_game': True, **result}), 409
        return _json_error(result.get('reason') or '同步被拒绝', 422)


    @app.route('/api/minigame/2048/restart', methods=['POST'])
    def api_minigame_2048_restart():
        identity, denied = _minigame_2048_guard()
        if denied is not None:
            return denied
        if not _leisure_ticket_gate_ok(identity[0] if identity else None):
            return _leisure_ticket_gate_denied()
        # 与 suika 同口径：每次调用都写库（关一行 + 插一行），按账号限流防灌表
        if _minigame_2048_rate_limited(f'u{identity[0]}', 'minigame2048_restart', limit=60):
            return _json_error('请求过于频繁，请稍后再试', 429)
        user_id = identity[0]
        payload = request.get_json(silent=True) or {}
        seed = payload.get('seed') if payload.get('client_seed') is None else payload.get('client_seed')
        source = str(payload.get('source') or 'online')

        def restart():
            with leisure_sessions.game_operation_lock(user_id):
                active = leisure_sessions.active_session(user_id)
                if active:
                    leisure_sessions.force_settle_now(user_id, active)
                    return None
                with closing(get_db_connection()) as conn, conn:
                    state = minigame_2048_service.restart_game(
                        conn, user_id, seed=seed, source=source, play_mode=_leisure_play_mode_for(conn, user_id),
                    )
                new_uid = (state.get('game') or {}).get('game_uid')
                if new_uid:
                    leisure_sessions.begin_session(user_id, '2048', new_uid)
                return state

        try:
            state = ports.run_off_event_loop(restart)
            if state is None:
                return _json_error('上一局已由服务器结算（超时或退出），请稍后再开始新的一局', 409)
            return jsonify({'success': True, **state})
        except Exception as exc:
            admin_event('error', f'2048 restart failed: {exc}')
            return _json_error('重新开始失败，本地进度已保留', 500)


    @app.route('/api/minigame/prefs', methods=['GET', 'POST'])
    def api_minigame_prefs():
        """小游戏通用偏好（所有小游戏共用一份，按账号存）。

    目前只有 ``decline_invites``：「拒绝对局邀请」——用户 2026-09-22 决定做成
    账号级开关，在哪个小游戏里打开都对所有小游戏生效。存储仍是已有的
    minigame_2048_prefs 那一行（本来按 user_id 存），不额外加表。
    """

        identity, denied = _minigame_2048_guard()
        if denied is not None:
            return denied
        with get_db_connection() as conn:
            if request.method == 'GET':
                prefs = minigame_2048_service.get_prefs(conn, identity[0])
                return jsonify({'success': True, 'decline_invites': bool(prefs.get('decline_invites'))})
            payload = request.get_json(silent=True) or {}
            prefs = minigame_2048_service.set_prefs(
                conn, identity[0],
                decline_invites=payload.get('decline_invites'),
            )
        return jsonify({'success': True, 'decline_invites': bool(prefs.get('decline_invites'))})


    @app.route('/api/minigame/2048/prefs', methods=['GET', 'POST'])
    def api_minigame_2048_prefs():
        identity, denied = _minigame_2048_guard()
        if denied is not None:
            return denied
        # decline_invites 是**账号级、所有小游戏共用**的（用户 2026-09-22 决定）；
        # show_numbers 是 2048 自己的显示偏好。
        with get_db_connection() as conn:
            if request.method == 'GET':
                return jsonify({'success': True, 'prefs': minigame_2048_service.get_prefs(conn, identity[0])})
            payload = request.get_json(silent=True) or {}
            prefs = minigame_2048_service.set_prefs(
                conn, identity[0],
                decline_invites=payload.get('decline_invites'),
                show_numbers=payload.get('show_numbers'),
            )
        return jsonify({'success': True, 'prefs': prefs})


    @app.route('/api/minigame/2048/leaderboard')
    def api_minigame_2048_leaderboard():
        identity, denied = _minigame_2048_guard()
        if denied is not None:
            return denied
        # 服务端已有 15 秒短缓存，这里是兜底：单账号每 300 秒最多 300 次
        if _minigame_2048_rate_limited(f'u{identity[0]}', 'minigame2048_leaderboard', limit=300):
            return _json_error('请求过于频繁，请稍后再试', 429)
        window = str(request.args.get('window') or '14d')
        try:
            limit = int(request.args.get('limit') or minigame_2048_service.DEFAULT_LEADERBOARD_LIMIT)
        except ValueError:
            limit = minigame_2048_service.DEFAULT_LEADERBOARD_LIMIT
        limit = max(1, min(100, limit))
        if window not in ('14d', 'timed', 'all'):
            return _json_error('window 只能是 14d、timed 或 all', 400)
        # 与 suika 端点同口径：此前这里没有兜底，DB 一忙就是裸 500，
        # 客户端把一切失败都显示成「离线，暂时读不到排行榜」。
        try:
            with get_db_connection() as conn:
                # 短 TTL 缓存 + 复用同一份完整榜单：不再为 self_entry 扫第二遍全表。
                table = minigame_2048_service.leaderboard_cached(conn, window=window, limit=limit)
                full_table = minigame_2048_service.leaderboard_cached(conn, window=window, limit=0)
                me = minigame_2048_service.self_entry_from_table(full_table, identity[0])
                periods = minigame_2048_service.period_history(conn, limit=4)
                # 榜单上要显示「称号 + 染色昵称」：批量取一次身份字段（两次查询，避免逐行查库）
                try:
                    rows = list(table.get('entries') or [])
                    if me:
                        rows.append(me)
                    identities = public_identity_batch_conn(conn, [row.get('user_id') for row in rows])
                    for row in rows:
                        info = identities.get(int(row.get('user_id') or 0)) or {}
                        row['equipped_titles'] = list(info.get('equipped_titles') or [])
                        row['name_style'] = info.get('name_style')
                        row['name_color'] = info.get('name_color')
                except Exception as exc:
                    admin_event('error', f'2048 leaderboard identity lookup failed: {exc}')
        except sqlite3.OperationalError as exc:
            if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
                time.sleep(0.25)
                try:
                    with get_db_connection() as conn:
                        table = minigame_2048_service.leaderboard_cached(conn, window=window, limit=limit)
                        full_table = minigame_2048_service.leaderboard_cached(conn, window=window, limit=0)
                        me = minigame_2048_service.self_entry_from_table(full_table, identity[0])
                        periods = minigame_2048_service.period_history(conn, limit=4)
                except Exception as retry_exc:
                    admin_event('error', f'2048 leaderboard failed (retry): {retry_exc}')
                    return _db_busy_response(retry_exc)
            else:
                admin_event('error', f'2048 leaderboard failed: {exc}')
                return _json_error('读取榜单失败', 500)
        except Exception as exc:
            admin_event('error', f'2048 leaderboard failed: {exc}')
            return _json_error('读取榜单失败', 500)
        return jsonify({'success': True, 'leaderboard': table, 'me': me, 'periods': periods})
