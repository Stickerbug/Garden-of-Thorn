"""Three public minigame pages, two scoped service worker script routes and the JSON minigame API.

The composition root calls the installers at their original registration sites.
This module does not own authentication, ticketing, game rules or host storage;
the JSON API receives every host dependency through MinigameApiPorts.
"""
from __future__ import annotations

from collections.abc import Callable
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
    chat_role_for_account: Callable[[int], str],
    admin_event: Callable[[str, str], None],
    static_version: Callable[[], str],
) -> None:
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
        username = identity[1] if identity else ''
        user_id = identity[0] if identity else None
        from_key = minigame_registry.normalize_from(request.args.get('from'))
        return render_template(
            'minigame_hub.html',
            username=username,
            user_id=user_id,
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
        username = identity[1] if identity else ''
        user_id = identity[0] if identity else None
        from_key = minigame_registry.normalize_from(request.args.get('from'))
        # 聊天身份（admin / staff / player）：客户端据此决定要不要显示"撤回"按钮；
        # 真正的权限判定仍由服务端在做撤回时再判一次。
        viewer_chat_role = 'player'
        if identity:
            try:
                viewer_chat_role = chat_role_for_account(identity[0])
            except Exception as exc:
                admin_event('error', f'2048 page chat role lookup failed: {exc}')
        return render_template(
            'minigame_2048.html',
            username=username,
            user_id=user_id,
            chat_role=viewer_chat_role,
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
        username = identity[1] if identity else ''
        user_id = identity[0] if identity else None
        from_key = minigame_registry.normalize_from(request.args.get('from'))
        # 聊天身份（admin / staff / player）：客户端据此显示"撤回"按钮，服务端撤回时还会再判一次
        viewer_chat_role = 'player'
        if identity:
            try:
                viewer_chat_role = chat_role_for_account(identity[0])
            except Exception as exc:
                admin_event('error', f'suika page chat role lookup failed: {exc}')
        return render_template(
            'minigame_suika.html',
            username=username,
            user_id=user_id,
            chat_role=viewer_chat_role,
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
    play_mode_for: Callable[[int], str]
    public_identity_batch_conn: Callable[..., Any]
    rate_limited: Callable[..., bool]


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
            with get_db_connection() as conn:
                remaining = leisure_ticket.session_remaining_seconds(conn, int(user_id))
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
        try:
            with get_db_connection() as conn:
                game = minigame_suika_service.load_state(
                    conn, identity[0], play_mode=_leisure_play_mode_for(identity[0]))
                me = minigame_suika_service.self_entry(conn, identity[0], window='14d')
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
        from gtn.minigames import leisure_sessions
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
        from gtn.minigames import leisure_sessions
        if not identity or identity[0] is None:
            return jsonify({'success': True, 'settled': False})
        outcome = leisure_sessions.force_settle_now(identity[0])
        # 同时清零玩家的游玩计时（门票 10 分钟会话）：主动退出视为时间用尽，
        # 防止暂停/恢复分支把剩余时间留着跨局白嫖。
        ticket_session = None
        try:
            ticket_session = leisure_ticket.finish_play_session(identity[0])
        except Exception as exc:
            admin_event('error', f'leisure exit finish session failed: {exc}')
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
        from gtn.minigames import leisure_sessions
        leisure_sessions.heartbeat(identity[0])
        if not leisure_sessions.active_session(identity[0]):
            leisure_sessions.begin_session(identity[0], 'suika', game_uid)
        try:
            with get_db_connection() as conn:
                result = minigame_suika_service.sync_progress(
                    conn, identity[0], game_uid, from_index, payload.get('drops') or [],
                    claimed_score=None if claimed_score is None else int(claimed_score),
                    claimed_max_tier=None if claimed_max_tier is None else int(claimed_max_tier),
                    source=source,
                    play_mode=_leisure_play_mode_for(identity[0]),
                    game_over=bool(payload.get('game_over')),
                    full_log=bool(payload.get('full_log')),
                )
        except Exception as exc:
            admin_event('error', f'suika sync failed: {exc}')
            return _json_error('同步失败，本地进度已保留', 500)
        if bool(payload.get('game_over')) and str((result or {}).get('status') or '') != 'retry':
            # 游戏失败/结束：直接结算（服务端口径）并结束会话计时。
            # status == 'retry' 表示还在等完整投放日志补传，先别把会话结算掉。
            from gtn.minigames import leisure_sessions as _ls
            _ls.force_settle_now(identity[0])
            result = dict(result or {})
            result['server_settled'] = True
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
        from gtn.minigames import leisure_sessions
        active = leisure_sessions.active_session(identity[0])
        if active:
            leisure_sessions.force_settle_now(identity[0], active)
            return _json_error('上一局已由服务器结算（超时或退出），请稍后再开始新的一局', 409)
        payload = request.get_json(silent=True) or {}
        try:
            seed = int(payload.get('seed') or 1) & 0xFFFFFFFF
        except (TypeError, ValueError):
            seed = 1
        try:
            with get_db_connection() as conn:
                game = minigame_suika_service.restart_game(
                    conn, identity[0], seed=seed, play_mode=_leisure_play_mode_for(identity[0]))
        except Exception as exc:
            admin_event('error', f'suika restart failed: {exc}')
            return _json_error('重新开始失败，本地进度已保留', 500)
        if game and game.get('game_uid'):
            from gtn.minigames import leisure_sessions as _ls
            _ls.begin_session(identity[0], 'suika', game['game_uid'])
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


    @app.route('/api/minigame/2048/state')
    def api_minigame_2048_state():
        identity, denied = _minigame_2048_guard()
        if denied is not None:
            return denied
        if _minigame_2048_rate_limited(
                f'u{identity[0]}', 'minigame2048_state', limit=1200):
            return _json_error('请求过于频繁，请稍后再试', 429)
        try:
            with get_db_connection() as conn:
                state = minigame_2048_service.load_state(
                    conn, identity[0], play_mode=_leisure_play_mode_for(identity[0]))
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
        source = str(payload.get('source') or 'online')
        from gtn.minigames import leisure_sessions
        leisure_sessions.heartbeat(identity[0])
        _sync_uid = str(payload.get('game_uid') or '')
        if _sync_uid and not leisure_sessions.active_session(identity[0]):
            leisure_sessions.begin_session(identity[0], '2048', _sync_uid)
        try:
            with get_db_connection() as conn:
                result = minigame_2048_service.sync_progress(
                    conn, identity[0], str(payload.get('game_uid') or ''),
                    payload.get('from_index') or 0, ops_text,
                    claimed_score=payload.get('claimed_score'),
                    claimed_cells=payload.get('claimed_cells'),
                    source=source,
                    reached_2048=bool(payload.get('reached_2048')),
                    continued=payload.get('continued'),
                    new_game=bool(payload.get('new_game')),
                    replace_active=bool(payload.get('replace_active')),
                    seed=payload.get('seed'),
                    play_mode=_leisure_play_mode_for(identity[0]),
                )
        except sqlite3.OperationalError as exc:
            # 写锁竞争高峰（故事模式/结算 worker 并发写）会偶发 database is locked，
            # 玩家端表现为排行榜读取失败、最高分归零（GB-209）。等 250ms 重试一次。
            if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
                try:
                    time.sleep(0.25)
                    with get_db_connection() as conn:
                        result = minigame_2048_service.sync_progress(
                            conn, identity[0], str(payload.get('game_uid') or ''),
                            payload.get('from_index') or 0, ops_text,
                            claimed_score=payload.get('claimed_score'),
                            claimed_cells=payload.get('claimed_cells'),
                            source=source,
                            reached_2048=bool(payload.get('reached_2048')),
                            continued=payload.get('continued'),
                            new_game=bool(payload.get('new_game')),
                            replace_active=bool(payload.get('replace_active')),
                            seed=payload.get('seed'),
                            play_mode=_leisure_play_mode_for(identity[0]),
                        )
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
                with get_db_connection() as conn:
                    state = minigame_2048_service.load_state(
                    conn, identity[0], play_mode=_leisure_play_mode_for(identity[0]))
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
        from gtn.minigames import leisure_sessions
        active = leisure_sessions.active_session(identity[0])
        if active:
            leisure_sessions.force_settle_now(identity[0], active)
            return _json_error('上一局已由服务器结算（超时或退出），请稍后再开始新的一局', 409)
        payload = request.get_json(silent=True) or {}
        seed = payload.get('seed') if payload.get('client_seed') is None else payload.get('client_seed')
        source = str(payload.get('source') or 'online')
        try:
            with get_db_connection() as conn:
                state = minigame_2048_service.restart_game(
                    conn, identity[0], seed=seed, source=source,
                    play_mode=_leisure_play_mode_for(identity[0]))
            _new_uid = (state.get('game') or {}).get('game_uid') if isinstance(state, dict) else None
            if _new_uid:
                leisure_sessions.begin_session(identity[0], '2048', _new_uid)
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
