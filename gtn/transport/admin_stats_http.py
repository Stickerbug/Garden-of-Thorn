"""Admin reports, stats and storage HTTP routes installed at their legacy host slot.

Every handler keeps its original in-handler is_admin_authenticated() check.
"""

from __future__ import annotations

import time

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, request, session
from flask.typing import ResponseReturnValue


@dataclass(frozen=True)
class AdminStatsHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    db_available: Callable[[], bool]
    db_unavailable_response: Callable[[], ResponseReturnValue]
    is_admin_authenticated: Callable[[], bool]
    admin_event: Callable[..., None]
    log_admin_api_timing: Callable[..., None]
    validate_int: Callable[..., int]
    validate_str: Callable[..., str]
    json_error: Callable[..., ResponseReturnValue]
    run_off_event_loop: Callable[..., Any]
    state_lock: Callable[[], Any]
    admin_online_user_map: Callable[[], dict[str, Any]]
    base_card_ids: Callable[[], Any]
    admin_player_display_name: Callable[[], str]
    valid_report_actions: Callable[[], Any]
    valid_moderation_actions: Callable[[], Any]
    card_defs: Callable[[], Any]
    default_retention_days: Callable[[], Any]
    replay_cleanup_lock: Callable[[], Any]
    game_engine: Callable[[], Any]
    account_integrity: Callable[[], Any]
    list_reports: Callable[..., Any]
    get_report_detail: Callable[..., Any]
    resolve_report_entry: Callable[..., Any]
    apply_report_moderation_action: Callable[..., Any]
    list_admin_users: Callable[..., Any]
    get_admin_user_detail: Callable[..., Any]
    get_user_by_id: Callable[..., Any]
    list_card_draft_stats: Callable[..., Any]
    list_opening_event_stats: Callable[..., Any]
    list_average_round_stats: Callable[..., Any]
    rebuild_card_draft_win_stats_from_matches: Callable[..., Any]
    storage_summary: Callable[..., Any]
    cleanup_old_replays: Callable[..., Any]
    cleanup_orphan_replay_blobs: Callable[..., Any]
    checkpoint_db: Callable[..., Any]
    vacuum_db: Callable[..., Any]
    list_repository_objects: Callable[..., Any]
    permanently_delete_repository_object: Callable[..., Any]
    cleanup_orphaned_community_uploads: Callable[..., Any]
    record_r2_failure: Callable[..., Any]


def install_admin_stats_api(app: Flask, *, ports: AdminStatsHttpPorts) -> None:
    """Register the eighteen admin report/stats/storage views in their original order."""
    _card_mod_catalog_cache = {'sig': None, 'card_to_mod': None, 'catalog': None}

    def _card_mod_catalog():
        """卡牌 → 模组 目录（卡牌统计的模组筛选用）。

        官方基础牌归入 key='__base__'；模组卡按 load_all_mods 的注册归属。
        以 (文件名, 卡数) 签名缓存，模组增删/更新后自动失效。
        返回 (card_to_mod 映射, [{key,label,count}] 目录)。
        """
        import mod_loader
        try:
            mods = [m for m in mod_loader.load_all_mods() if not m.errors]
            sig = tuple(sorted((str(m.filename), len(m.cards)) for m in mods))
        except Exception:
            mods, sig = [], ()
        cache = _card_mod_catalog_cache
        if cache['sig'] == sig and cache['card_to_mod'] is not None:
            return cache['card_to_mod'], cache['catalog']
        card_to_mod = {card_id: '__base__' for card_id in ports.base_card_ids()}
        labels = {'__base__': '官方基础'}
        order_hint = {'__base__': 0}
        for mod in mods:
            key = str(mod.filename)
            label = str(mod.info.name) if getattr(mod, 'info', None) and mod.info.name else key
            labels[key] = label
            order_hint.setdefault(key, len(order_hint))
            for mc in mod.cards:
                if mc.id not in card_to_mod:
                    card_to_mod[mc.id] = key
        counts = {}
        for mod_key in card_to_mod.values():
            counts[mod_key] = counts.get(mod_key, 0) + 1
        catalog = [
            {'key': key, 'label': labels.get(key, key), 'count': counts.get(key, 0)}
            for key in sorted(counts, key=lambda k: (order_hint.get(k, 99), -counts.get(k, 0), k))
        ]
        cache['sig'] = sig
        cache['card_to_mod'] = card_to_mod
        cache['catalog'] = catalog
        return card_to_mod, catalog

    @app.route('/api/admin/reports')
    def admin_reports():
        if not ports.is_admin_authenticated():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            data = ports.list_reports(
                status=request.args.get('status', 'pending'),
                limit=ports.validate_int(request.args.get('limit', 50), default=50, minimum=1, maximum=100, name='limit'),
                offset=ports.validate_int(request.args.get('offset', 0), default=0, minimum=0, maximum=1000000, name='offset'),
            )
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'admin reports query failed: {exc}')
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/admin/reputation')
    def admin_reputation_get():
        if not ports.is_admin_authenticated():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            user_id = ports.validate_int(request.args.get('user_id'), default=None, name='user_id')
            if not user_id or not ports.get_user_by_id(user_id):
                return jsonify({'success': False, 'error': '账号不存在'}), 404
            center = ports.account_integrity().get_account_integrity_center(user_id)
            return jsonify({
                'success': True,
                'profile': center.get('profile'),
                'ledger': center.get('ledger') or [],
            })
        except Exception as exc:
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/admin/reputation/adjust', methods=['POST'])
    def admin_reputation_adjust():
        if not ports.is_admin_authenticated():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        try:
            user_id = int(data.get('user_id') or 0)
            delta = int(data.get('delta') or 0)
            reason = str(data.get('reason') or '').strip()[:120]
            if user_id <= 0 or not ports.get_user_by_id(user_id):
                return jsonify({'success': False, 'error': '账号不存在'}), 404
            if not -100 <= delta <= 100 or delta == 0:
                return jsonify({'success': False, 'error': '信誉调整必须是 -100~100 的非零整数'}), 400
            if not reason:
                return jsonify({'success': False, 'error': '请填写调整原因'}), 400
            business_id = f'admin-rep:{user_id}:{time.time_ns()}:{secrets.token_hex(6)}'
            ports.account_integrity().change_reputation(
                user_id,
                delta,
                reason,
                business_id,
                metadata={'admin_username': 'adminconsole'},
            )
            center = ports.account_integrity().get_account_integrity_center(user_id)
            return jsonify({
                'success': True,
                'profile': center.get('profile'),
                'ledger': center.get('ledger') or [],
            })
        except Exception as exc:
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/admin/reports/<int:report_id>')
    def admin_report_detail(report_id):
        if not ports.is_admin_authenticated():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        if not ports.db_available():
            return ports.db_unavailable_response()
        detail = ports.get_report_detail(report_id)
        if not detail:
            return jsonify({'success': False, 'error': '举报不存在'}), 404
        return jsonify({'success': True, 'report': detail})

    @app.route('/api/admin/reports/<int:report_id>/resolve', methods=['POST'])
    def admin_report_resolve(report_id):
        if not ports.is_admin_authenticated():
            return jsonify({'success': False, 'error': 'unauthorized'}), 401
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        try:
            action = ports.validate_str(data.get('action', ''), min_len=1, max_len=20, pattern=r'[A-Za-z0-9_.:\-]+', name='action')
            moderation_action = ports.validate_str(data.get('moderation_action', 'none'), min_len=1, max_len=30, pattern=r'[A-Za-z0-9_.:\-]+', name='moderation_action')
            duration_seconds = ports.validate_int(data.get('duration_seconds', 0), default=0, minimum=0, maximum=60 * 60 * 24 * 30, name='duration_seconds')
            note = ports.validate_str(data.get('note', ''), max_len=500, name='note', truncate=True)
        except ValueError as exc:
            return ports.json_error(str(exc), 400)
        if action not in ports.valid_report_actions():
            return ports.json_error('处理动作无效', 400)
        if moderation_action not in ports.valid_moderation_actions():
            return ports.json_error('处罚动作无效', 400)
        detail, error = ports.resolve_report_entry(
            report_id,
            action,
            moderation_action=moderation_action,
            admin_username=session.get('username') or ports.admin_player_display_name(),
            note=note,
            duration_seconds=duration_seconds,
        )
        if error:
            return ports.json_error(error, 400)
        ports.apply_report_moderation_action(detail, moderation_action, duration_seconds=duration_seconds, note=note)
        ports.admin_event('moderation', f'report #{report_id} resolved action={action} moderation={moderation_action}')
        return jsonify({'success': True, 'report': detail})

    @app.route('/api/admin/users')
    def admin_users():
        started = time.perf_counter()
        try:
            data = ports.list_admin_users(
                query=request.args.get('query', ''),
                sort=request.args.get('sort', 'last_login_at'),
                order=request.args.get('order', 'desc'),
                limit=ports.validate_int(request.args.get('limit', 30), default=30, minimum=1, maximum=50, name='limit'),
                offset=ports.validate_int(request.args.get('offset', 0), default=0, minimum=0, maximum=1000000, name='offset'),
            )
        except Exception as exc:
            ports.admin_event('error', f'admin users query failed: {exc}')
            ports.log_admin_api_timing('/api/admin/users', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '账号数据库不可用'}), 500
        with ports.state_lock():
            online = ports.admin_online_user_map()
        for user in data.get('users', []):
            user['online'] = online.get(str(user.get('username', '')).lower())
        ports.log_admin_api_timing(
            '/api/admin/users',
            (time.perf_counter() - started) * 1000,
            rows=len(data.get('users') or []),
            total=data.get('total'),
            limit=data.get('limit'),
            offset=data.get('offset'),
        )
        return jsonify({'success': True, **data})

    @app.route('/api/admin/users/<int:user_id>')
    def admin_user_detail(user_id):
        started = time.perf_counter()
        try:
            detail = ports.get_admin_user_detail(user_id, request.args.get('match_limit', 30))
        except Exception as exc:
            ports.admin_event('error', f'admin user detail failed: {exc}')
            ports.log_admin_api_timing('/api/admin/users/detail', (time.perf_counter() - started) * 1000, user=user_id, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '账号数据库不可用'}), 500
        if not detail:
            ports.log_admin_api_timing('/api/admin/users/detail', (time.perf_counter() - started) * 1000, user=user_id, rows=0)
            return jsonify({'success': False, 'error': '用户不存在'}), 404
        with ports.state_lock():
            online = ports.admin_online_user_map()
        detail['user']['online'] = online.get(str(detail['user'].get('username', '')).lower())
        ports.log_admin_api_timing('/api/admin/users/detail', (time.perf_counter() - started) * 1000, user=user_id, rows=1)
        return jsonify({'success': True, **detail})

    @app.route('/api/admin/draft-stats')
    def admin_draft_stats():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            card_to_mod, mods_catalog = _card_mod_catalog()
            labels = {entry['key']: entry['label'] for entry in mods_catalog}
            selected_mods = [part.strip() for part in str(request.args.get('mods', '') or '').split(',') if part.strip()]
            card_ids = None
            if selected_mods:
                selected_set = set(selected_mods)
                card_ids = {cid for cid, mod_key in card_to_mod.items() if mod_key in selected_set} & set(ports.card_defs().keys())

            def _parse_rank_bound(value):
                try:
                    return max(0, int(str(value).strip()))
                except (TypeError, ValueError):
                    return None

            rank_min = _parse_rank_bound(request.args.get('rank_min', ''))
            rank_max = _parse_rank_bound(request.args.get('rank_max', ''))
            exact_rank = _parse_rank_bound(request.args.get('rank_tier', ''))
            if exact_rank is not None:
                rank_min = rank_max = exact_rank
            data = ports.list_card_draft_stats(
                mode=request.args.get('mode', ''),
                sort=request.args.get('sort', 'pick_rate'),
                order=request.args.get('order', 'desc'),
                limit=request.args.get('limit', 300),
                offset=request.args.get('offset', 0),
                merge_modes=str(request.args.get('merge_modes', '')).lower() in ('1', 'true', 'yes', 'on'),
                scope=request.args.get('scope', 'total'),
                week_start=request.args.get('week_start'),
                winner_only=str(request.args.get('winner_only', '')).lower() in ('1', 'true', 'yes', 'on'),
                card_ids=card_ids,
                rank_min=rank_min,
                rank_max=rank_max,
            )
        except Exception as exc:
            ports.admin_event('error', f'admin draft stats failed: {exc}')
            ports.log_admin_api_timing('/api/admin/draft-stats', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '抽牌统计数据库不可用'}), 500
        for item in data.get('items', []):
            card_def = ports.card_defs().get(item.get('card_id'))
            item['name_cn'] = card_def.name_cn if card_def else item.get('card_id')
            item['name_en'] = card_def.name_en if card_def else item.get('card_id')
            item['card_type'] = card_def.card_type if card_def else ''
            item['quality'] = card_def.quality if card_def else ''
            item['mod_label'] = labels.get(card_to_mod.get(item.get('card_id'), ''), '')
        data['mods_catalog'] = mods_catalog
        data['selected_mods'] = selected_mods
        data['rank_filter'] = {'min': rank_min, 'max': rank_max}
        # 段位选项（供前端下拉）：未知(0) + 44 段（按大段分组，含“整大段”区间项）。
        try:
            from gtn.rules import rank_system as _rs
            rank_options = [{'value': 0, 'label': '未知段位（旧数据/游客）', 'band': None}]
            for major_i, major in enumerate(_rs.MAJOR_TIERS):
                band_start = major_i * len(_rs.SUB_TIERS) + 1
                band_end = band_start + len(_rs.SUB_TIERS) - 1
                rank_options.append({
                    'value': -band_start, 'label': f'{major}（整段）', 'band': [band_start, band_end],
                })
                for sub_i, sub in enumerate(_rs.SUB_TIERS):
                    tier = band_start + sub_i
                    rank_options.append({'value': tier, 'label': _rs.rank_label(tier), 'band': None})
            data['rank_options'] = rank_options
        except Exception:
            data['rank_options'] = []
        ports.log_admin_api_timing(
            '/api/admin/draft-stats',
            (time.perf_counter() - started) * 1000,
            rows=len(data.get('items') or []),
            total=data.get('total'),
            limit=data.get('limit'),
        )
        return jsonify({'success': True, **data})

    @app.route('/api/admin/opening-event-stats')
    def admin_opening_event_stats():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            data = ports.list_opening_event_stats(
                mode=request.args.get('mode', ''),
                sort=request.args.get('sort', 'pick_rate'),
                order=request.args.get('order', 'desc'),
                limit=request.args.get('limit', 300),
                offset=request.args.get('offset', 0),
                merge_modes=str(request.args.get('merge_modes', '')).lower() in ('1', 'true', 'yes', 'on'),
                scope=request.args.get('scope', 'total'),
                week_start=request.args.get('week_start'),
                winner_only=str(request.args.get('winner_only', '')).lower() in ('1', 'true', 'yes', 'on'),
            )
        except Exception as exc:
            ports.admin_event('error', f'admin opening event stats failed: {exc}')
            ports.log_admin_api_timing('/api/admin/opening-event-stats', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '配装统计数据库不可用'}), 500
        for item in data.get('items', []):
            event = (ports.game_engine().OPENING_EVENTS.get(int(item.get('event_id'))) or ports.game_engine().LEGACY_OPENING_EVENTS.get(int(item.get('event_id')))) if str(item.get('event_id')).isdigit() else None
            if not event:
                event = {'name_cn': item.get('event_id'), 'name_en': item.get('event_id')}
            item['name_cn'] = event.get('name_cn') or event.get('name') or item.get('event_id')
            item['name_en'] = event.get('name_en') or event.get('name') or item.get('event_id')
            item['description'] = event.get('desc') or event.get('description') or ''
        ports.log_admin_api_timing(
            '/api/admin/opening-event-stats',
            (time.perf_counter() - started) * 1000,
            rows=len(data.get('items') or []),
            total=data.get('total'),
            limit=data.get('limit'),
        )
        return jsonify({'success': True, **data})

    @app.route('/api/admin/average-round-stats')
    def admin_average_round_stats():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            scope = request.args.get('scope', 'total')
            # 全量/近 7 天按开局事件分组统计要扫 matches，放线程池避免卡住对局。
            data = ports.run_off_event_loop(
                ports.list_average_round_stats,
                scope=scope,
                mode=request.args.get('mode', ''),
                recent_days=request.args.get('recent_days', 7),
            )
            for item in [data.get('total'), *data.get('items', [])]:
                if item is None:
                    continue
                if item.get('event_id') == '__total__':
                    item['name_cn'] = '总计'
                    item['name_en'] = 'Total'
                    continue
                event = ports.game_engine().OPENING_EVENTS.get(
                    int(item.get('event_id'))
                ) if str(item.get('event_id')).isdigit() else None
                if not event:
                    event = {'name_cn': item.get('event_id'), 'name_en': item.get('event_id')}
                item['name_cn'] = event.get('name_cn') or event.get('name') or item.get('event_id')
                item['name_en'] = event.get('name_en') or event.get('name') or item.get('event_id')
        except Exception as exc:
            ports.admin_event('error', f'admin average round stats failed: {exc}')
            ports.log_admin_api_timing(
                '/api/admin/average-round-stats',
                (time.perf_counter() - started) * 1000,
                error=type(exc).__name__,
            )
            return jsonify({'success': False, 'error': '平均回合统计数据库不可用'}), 500
        ports.log_admin_api_timing(
            '/api/admin/average-round-stats',
            (time.perf_counter() - started) * 1000,
            rows=len(data.get('items') or []),
        )
        return jsonify({'success': True, **data})

    @app.route('/api/admin/draft-stats/rebuild-wins', methods=['POST'])
    def admin_rebuild_draft_win_stats():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            result = ports.rebuild_card_draft_win_stats_from_matches()
            ports.admin_event('admin', f"card draft win stats rebuilt from matches: {result}")
        except Exception as exc:
            ports.admin_event('error', f'admin rebuild draft win stats failed: {exc}')
            ports.log_admin_api_timing('/api/admin/draft-stats/rebuild-wins', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': '卡牌胜率补齐失败'}), 500
        ports.log_admin_api_timing(
            '/api/admin/draft-stats/rebuild-wins',
            (time.perf_counter() - started) * 1000,
            rows=result.get('cards'),
            total=result.get('matches'),
        )
        return jsonify({'success': True, 'result': result})

    @app.route('/api/admin/storage/summary')
    def admin_storage_summary():
        started = time.perf_counter()
        if not ports.db_available():
            return ports.db_unavailable_response()
        try:
            payload = ports.storage_summary()
            ports.log_admin_api_timing('/api/admin/storage/summary', (time.perf_counter() - started) * 1000)
            return jsonify({'success': True, **payload})
        except Exception as exc:
            ports.admin_event('error', f'storage summary failed: {exc}')
            ports.log_admin_api_timing('/api/admin/storage/summary', (time.perf_counter() - started) * 1000, error=type(exc).__name__)
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/admin/storage/cleanup-old', methods=['POST'])
    def admin_storage_cleanup_old():
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        dry_run = bool(data.get('dry_run', False))
        retention_days = data.get('retention_days', ports.default_retention_days())
        if not ports.replay_cleanup_lock().acquire(blocking=False):
            return jsonify({'success': False, 'error': '已有清理任务正在执行'}), 409
        try:
            result = ports.cleanup_old_replays(retention_days=retention_days, dry_run=dry_run)
            ports.admin_event('admin', f'{"试算" if dry_run else "执行"}清理旧回放: {result}')
            return jsonify({'success': True, 'dry_run': dry_run, 'result': result})
        except Exception as exc:
            ports.admin_event('error', f'cleanup old replays failed: {exc}')
            return jsonify({'success': False, 'error': str(exc)}), 500
        finally:
            ports.replay_cleanup_lock().release()

    @app.route('/api/admin/storage/cleanup-orphans', methods=['POST'])
    def admin_storage_cleanup_orphans():
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        dry_run = bool(data.get('dry_run', False))
        if not ports.replay_cleanup_lock().acquire(blocking=False):
            return jsonify({'success': False, 'error': '已有清理任务正在执行'}), 409
        try:
            result = ports.cleanup_orphan_replay_blobs(dry_run=dry_run)
            ports.admin_event('admin', f'{"试算" if dry_run else "执行"}清理孤儿快照: {result}')
            return jsonify({'success': True, 'dry_run': dry_run, 'result': result})
        except Exception as exc:
            ports.admin_event('error', f'cleanup orphan replay blobs failed: {exc}')
            return jsonify({'success': False, 'error': str(exc)}), 500
        finally:
            ports.replay_cleanup_lock().release()

    @app.route('/api/admin/storage/vacuum', methods=['POST'])
    def admin_storage_vacuum():
        if not ports.db_available():
            return ports.db_unavailable_response()
        data = request.get_json(silent=True) or {}
        if data.get('confirm') is not True:
            return jsonify({'success': False, 'error': 'VACUUM 需要 confirm=true'}), 400
        if not ports.replay_cleanup_lock().acquire(blocking=False):
            return jsonify({'success': False, 'error': '已有清理任务正在执行'}), 409
        try:
            checkpoint = ports.checkpoint_db()
            result = ports.vacuum_db()
            ports.admin_event('admin', '手动 VACUUM 数据库')
            return jsonify({'success': True, 'checkpoint': checkpoint, 'result': result})
        except Exception as exc:
            ports.admin_event('error', f'vacuum failed: {exc}')
            return jsonify({'success': False, 'error': str(exc)}), 500
        finally:
            ports.replay_cleanup_lock().release()

    @app.route('/api/admin/community-mods/storage')
    def admin_community_mod_storage():
        try:
            # 实测 R2 卡顿时这个接口会阻塞事件循环 20+ 秒（今天 20:51 两次），
            # 管理端低频调用，丢线程池里等，别冻住所有对局。
            data = ports.run_off_event_loop(
                ports.list_repository_objects,
                prefix=request.args.get('prefix', 'community/'),
                max_keys=request.args.get('limit', 300),
            )
            return jsonify({'success': True, **data})
        except Exception as exc:
            ports.admin_event('error', f'community mod storage list failed: {exc}')
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/admin/community-mods/storage/delete', methods=['POST'])
    def admin_community_mod_storage_delete():
        data = request.get_json(silent=True) or {}
        key = str(data.get('key') or '').strip()
        if not key:
            return jsonify({'success': False, 'error': '缺少 key'}), 400
        try:
            result = ports.run_off_event_loop(ports.permanently_delete_repository_object, key)
            status = 200 if result.get('success') else 400
            if result.get('success'):
                ports.admin_event('admin', f'彻底删除 R2 对象: {key}')
            return jsonify(result), status
        except Exception as exc:
            ports.admin_event('error', f'community mod object delete failed: {exc}')
            return jsonify({'success': False, 'error': str(exc)}), 500

    @app.route('/api/admin/community-mods/storage/cleanup-uploads', methods=['POST'])
    def admin_community_mod_cleanup_uploads():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({'success': False, 'error': '请求格式无效'}), 400
        dry_run = bool(data.get('dry_run', True))
        if not dry_run and data.get('confirm') is not True:
            return jsonify({'success': False, 'error': '执行清理需要 confirm=true'}), 400
        try:
            min_age_seconds = ports.validate_int(
                data.get('min_age_seconds', 3600),
                default=3600,
                minimum=900,
                maximum=30 * 24 * 60 * 60,
                name='min_age_seconds',
            )
            result = ports.run_off_event_loop(
                ports.cleanup_orphaned_community_uploads,
                min_age_seconds=min_age_seconds,
                dry_run=dry_run,
            )
            ports.admin_event(
                'admin',
                f'{"试算" if dry_run else "执行"}清理未登记社区上传: '
                f'candidates={result.get("candidate_count", 0)} deleted={result.get("deleted_count", 0)}',
            )
            return jsonify({'success': True, 'result': result})
        except Exception as exc:
            ports.record_r2_failure('cleanup_orphaned_uploads', exc)
            ports.admin_event('error', f'cleanup orphaned community uploads failed: {exc}')
            return jsonify({'success': False, 'error': str(exc)}), 500
