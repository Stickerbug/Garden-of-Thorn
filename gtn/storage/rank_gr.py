"""GR（Garden Rating）赛季分存储：预览、重建、归档恢复、结算与重算、段位卡、管理员调整与每日快照。

SQL 文本、事务边界与隔离级别、返回结构、异常、排序与备份语义与迁移前
db.py 实现逐字一致。宿主连接、时钟、规则常量与辅助函数全部由调用方以
关键字端口注入；历史活动判定由同层存储模块提供。
"""

import hashlib
import json
import marshal
import math
import re
import sqlite3
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from functools import partial
from sqlite3 import Connection, Row
from typing import Any

from .match_account_rebuild import recorded_match_activity_rejection


_Connect = Callable[[], Connection]
_JsonLoader = Callable[[Any, Any], Any]
_HostFn = Callable[..., Any]


# admin_set_user_gr 的默认参数在模块导入时求值，门面总是显式传入宿主当前值。
GR_INITIAL = 1000


RANK_RECALC_DEFAULT_SINCE = '2026-10-03'


def preview_rank_match_result(mode, player_ids, viewer_user_id=None, *, _rank: Any, get_db_connection: _Connect, get_rank_global_special: _HostFn):
    """邀请预览：按段位规则算出胜负增减（确定值，无需模拟）。

    mode: '1v1' | '2v2'（引擎模式）。player_ids 按座位顺序；viewer 的
    对手 = 同局其余玩家（2v2 取段位均值）。特殊修正按全局 + 本人叠加。
    """
    mode = str(mode or '').lower()
    if mode not in ('1v1', '2v2'):
        return {'applied': False, 'reason': 'unsupported_mode'}
    ids = []
    for value in player_ids or []:
        if value is None:
            return {'applied': False, 'reason': 'guest_participant'}
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            return {'applied': False, 'reason': 'guest_participant'}
    if not ids:
        return {'applied': False, 'reason': 'missing_player_ids'}
    try:
        viewer_uid = int(viewer_user_id) if viewer_user_id is not None else ids[0]
    except (TypeError, ValueError):
        viewer_uid = ids[0]
    if viewer_uid not in ids:
        return {'applied': False, 'reason': 'viewer_not_in_match'}
    with get_db_connection() as conn:
        rows = conn.execute(
            f"SELECT id, rank_tier, rank_points, rank_special, rank_shield_armed, rank_double_armed, rank_daily_key, rank_daily_count FROM users WHERE id IN ({','.join(['?'] * len(ids))})",
            ids,
        ).fetchall()
        by_id = {int(row['id']): row for row in rows}
        if len(by_id) != len(set(ids)):
            return {'applied': False, 'reason': 'unknown_user'}
        global_special = get_rank_global_special(conn)
        rank_daily_key = str(_rank.beijing_day_key(datetime.now(timezone.utc)))
    own = by_id[viewer_uid]
    own_tier = int(own['rank_tier'] or 1)
    opponents = [by_id[uid] for uid in ids if uid != viewer_uid]
    # 2v2：其余三人里，对手是敌方的两个；预览不区分敌我时取其余玩家均值，
    # 与实战口径（敌方均值）在邀请场景下足够接近（双方段位已知）。
    opp_avg = _rank.opponent_tier_average([int(o['rank_tier'] or 1) for o in opponents])
    special_total = global_special + float(own['rank_special'] or 0.0)
    # 2026-11-11 通行证：黄金之路激活时天梯特殊修正 +2（预估与实际结算同口径）。
    try:
        from gtn.application import battle_pass as _battle_pass
        special_total += _battle_pass.golden_rank_special_bonus(conn, viewer_uid)
    except Exception:
        pass
    payload = _rank.rank_payload(own_tier, int(own['rank_points'] or 0))
    shield_armed = int(own['rank_shield_armed'] or 0) if 'rank_shield_armed' in (own.keys() if hasattr(own, 'keys') else {}) else 0
    double_armed = int(own['rank_double_armed'] or 0) if 'rank_double_armed' in (own.keys() if hasattr(own, 'keys') else {}) else 0
    win_gain = _rank.match_gain(own_tier, opp_avg, special_total)
    loss_amount = _rank.match_loss(own_tier, opp_avg, special_total)
    # 消耗卡修正：双倍卡胜时×2，保分卡败时归零。
    # 反馈 #351：每日前 5 局胜利双倍同样要算进预估（与双倍卡叠加时合计×3，
    # 与结算口径 apply_match_result 一致）。
    prev_daily_key = str(own['rank_daily_key'] or '') if 'rank_daily_key' in (own.keys() if hasattr(own, 'keys') else {}) else ''
    prev_daily_count = int(own['rank_daily_count'] or 0) if 'rank_daily_count' in (own.keys() if hasattr(own, 'keys') else {}) else 0
    next_daily_count = prev_daily_count + 1 if prev_daily_key == rank_daily_key else 1
    daily_double_active = next_daily_count <= _rank.DAILY_DOUBLE_GAMES
    double_active = bool(double_armed)
    multiplier = 3 if (daily_double_active and double_active) else 2 if (daily_double_active or double_active) else 1
    if multiplier > 1:
        win_gain *= multiplier
    loss_shielded = bool(shield_armed)
    if loss_shielded:
        loss_amount = 0
    own_points = int(own['rank_points'] or 0)
    # 胜后/负后的段位投影（走 apply_match_result 保留升降段语义）
    win_result = _rank.apply_match_result(own_tier, own_points, 0,
                                          outcome='win', opponent_tier_avg=opp_avg,
                                          special_total=special_total,
                                          daily_double=daily_double_active,
                                          double_card=double_active)
    loss_result = _rank.apply_match_result(own_tier, own_points, 0,
                                           outcome='loss', opponent_tier_avg=opp_avg,
                                           special_total=special_total, loss_shield=loss_shielded)
    win_after = _rank.rank_payload(int(win_result['tier_index']), int(win_result['points']))
    loss_after = _rank.rank_payload(int(loss_result['tier_index']), int(loss_result['points']))
    return {
        'applied': True,
        'viewer': {
            'label': payload['label'],
            'tier': payload['tier'],
            'sub_tier': payload['sub_tier'],
            'color': payload['color'],
            'points': payload['points'],
            'cap': payload['cap'],
            'win_delta': win_gain,
            'draw_delta': 0,
            'loss_delta': loss_amount,
            'double_card_active': double_active,
            'daily_double_active': daily_double_active,
            'shield_card_active': loss_shielded,
            'win_after': {
                'label': win_after['label'],
                'tier': win_after['tier'],
                'sub_tier': win_after['sub_tier'],
                'color': win_after['color'],
                'points': win_after['points'],
                'cap': win_after['cap'],
            },
            'loss_after': {
                'label': loss_after['label'],
                'tier': loss_after['tier'],
                'sub_tier': loss_after['sub_tier'],
                'color': loss_after['color'],
                'points': loss_after['points'],
                'cap': loss_after['cap'],
            },
        },
    }


def preview_gr_match_result(mode, player_ids, viewer_user_id=None, *, GR_2V2_FACTOR: float, GR_INITIAL: int, _gr_expected: _HostFn, _gr_k_factor: _HostFn, _gr_participants_key: _HostFn, _gr_repeat_factor: _HostFn, current_gr_season: _HostFn, ensure_current_gr_season_for_conn: _HostFn, get_db_connection: _Connect, utc_iso: _HostFn):
    """Preview season GR deltas for a possible 1v1/2v2 match without writes."""
    mode = str(mode or '').lower()
    if mode not in ('1v1', '2v2'):
        return {'applied': False, 'reason': 'unsupported_mode'}
    ids = []
    for value in player_ids or []:
        try:
            ids.append(int(value) if value is not None else None)
        except (TypeError, ValueError):
            ids.append(None)
    required = 4 if mode == '2v2' else 2
    if len(ids) < required:
        return {'applied': False, 'reason': 'missing_player_ids'}
    ids = ids[:required]
    if any(value is None for value in ids):
        return {'applied': False, 'reason': 'guest_participant'}
    if len(set(ids)) != len(ids):
        return {'applied': False, 'reason': 'duplicate_player'}
    team_a = ids[:2] if mode == '2v2' else [ids[0]]
    team_b = ids[2:4] if mode == '2v2' else [ids[1]]
    season = current_gr_season()
    participant_key = _gr_participants_key(mode, team_a, team_b)
    now_dt = datetime.now(timezone.utc)
    day_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    with get_db_connection() as conn:
        ensure_current_gr_season_for_conn(conn, ids)
        rows = conn.execute(
            f"SELECT * FROM users WHERE id IN ({','.join(['?'] * len(ids))})",
            ids,
        ).fetchall()
        by_id = {int(row['id']): row for row in rows}
        if len(by_id) != len(ids):
            return {'applied': False, 'reason': 'unknown_user'}
        from gtn.application.pvp_economy import protected_loss_conn, profile_conn as newcomer_profile_conn
        protected = {uid:protected_loss_conn(conn,uid) for uid in ids}
        newcomer_status = {uid:newcomer_profile_conn(conn,uid)['is_newcomer'] for uid in ids}
        non_newcomer_protected = [
            uid for uid in ids
            if not newcomer_status[uid] and any(newcomer_status[other] for other in (team_b if uid in team_a else team_a))
        ]
        repeat_rows = conn.execute(
            '''
            SELECT team_a_ids_json, team_b_ids_json
            FROM gr_match_results
            WHERE played_at >= ? AND played_at < ? AND mode = ? AND season_id = ?
            ''',
            (utc_iso(day_start), utc_iso(day_end), mode, season['id']),
        ).fetchall()
    repeat_count = 0
    for row in repeat_rows:
        try:
            a = [int(v) for v in json.loads(row['team_a_ids_json'] or '[]')]
            b = [int(v) for v in json.loads(row['team_b_ids_json'] or '[]')]
        except Exception:
            continue
        if _gr_participants_key(mode, a, b) == participant_key:
            repeat_count += 1
    repeat_factor = _gr_repeat_factor(repeat_count)
    mode_factor = GR_2V2_FACTOR if mode == '2v2' else 1.0
    team_a_season = sum(float(by_id[uid]['season_gr'] or GR_INITIAL) for uid in team_a) / len(team_a)
    team_b_season = sum(float(by_id[uid]['season_gr'] or GR_INITIAL) for uid in team_b) / len(team_b)
    outcomes = {}
    for winner_side in (0, 1, 'draw'):
        deltas = {}
        for uid in ids:
            on_a = uid in team_a
            own_rating = team_a_season if on_a else team_b_season
            other_rating = team_b_season if on_a else team_a_season
            if winner_side == 'draw':
                score = 0.5
            else:
                score = 1.0 if (winner_side == 0 and on_a) or (winner_side == 1 and not on_a) else 0.0
            expected = _gr_expected(own_rating, other_rating)
            k = _gr_k_factor(by_id[uid]['total_ranked_games'])
            delta = k * mode_factor * repeat_factor * (score - expected)
            if score == 0 and protected[uid]:
                delta = max(0,delta)
            deltas[str(uid)] = round(delta, 1)
        outcomes[str(winner_side)] = deltas
    viewer = None
    try:
        viewer_uid = int(viewer_user_id) if viewer_user_id is not None else None
    except (TypeError, ValueError):
        viewer_uid = None
    if viewer_uid in ids:
        viewer_side = 0 if viewer_uid in team_a else 1
        viewer = {
            'user_id': viewer_uid,
            'side': viewer_side,
            'win_delta': outcomes[str(viewer_side)].get(str(viewer_uid), 0),
            'loss_delta': outcomes[str(1 - viewer_side)].get(str(viewer_uid), 0),
            'draw_delta': outcomes['draw'].get(str(viewer_uid), 0),
        }
    return {
        'applied': True,
        'season_id': season['id'],
        'repeat_count': repeat_count,
        'repeat_factor': repeat_factor,
        'outcomes': outcomes,
        'viewer': viewer,
        'non_newcomer_protected_user_ids': non_newcomer_protected,
    }


def _gr_prepare_match_summary(conn, row, user_ids, username_key_to_id, *, _match_player_ids_for_stats: _HostFn, _match_winner_user_ids_for_stats: _HostFn, _safe_json_loads: _JsonLoader, utc_now: _HostFn):
    summary = _safe_json_loads(row['summary_json'], {})
    mode = str(row['mode'] or summary.get('mode') or '').lower()
    summary['mode'] = mode
    summary['result'] = str(row['result'] or summary.get('result') or '').lower()
    summary['winner_index'] = row['winner_index'] if row['winner_index'] is not None else summary.get('winner_index')
    summary['ended_at'] = row['ended_at'] or summary.get('ended_at') or row['started_at'] or summary.get('started_at') or utc_now()
    summary['duration_seconds'] = row['duration_seconds'] or summary.get('duration_seconds') or 0
    normalized_player_ids, recovered = _match_player_ids_for_stats(conn, row, user_ids, username_key_to_id)
    summary['player_ids'] = normalized_player_ids
    winner_ids, is_draw = _match_winner_user_ids_for_stats(row, summary, normalized_player_ids)
    summary['winner_user_ids'] = sorted(winner_ids)
    if is_draw:
        summary['result'] = 'draw'
        summary['winner_index'] = -1
    return summary, recovered


@contextmanager
def _read_gr_match_history(conn: Connection) -> Iterator[Iterator[Row]]:
    """Keep chronological keys and full match rows on one SQLite snapshot."""
    conn.execute('SAVEPOINT gr_rebuild_history')
    try:
        with (
            closing(conn.execute(
                'SELECT id FROM matches ORDER BY COALESCE(ended_at, started_at), id'
            )) as ordered_ids,
            closing(conn.cursor()) as lookup,
        ):
            def read_batches() -> Iterator[Row]:
                while batch := ordered_ids.fetchmany(256):
                    ids = [row['id'] for row in batch]
                    placeholders = ','.join('?' for _ in ids)
                    by_id = {
                        row['id']: row
                        for row in lookup.execute(f'SELECT * FROM matches WHERE id IN ({placeholders})', ids)
                    }
                    for match_id in ids:
                        yield by_id[match_id]

            yield read_batches()
    except BaseException:
        conn.execute('ROLLBACK TO gr_rebuild_history')
        raise
    finally:
        conn.execute('RELEASE gr_rebuild_history')


def _simulate_gr_from_matches(
    conn: Connection,
    *,
    GR_2V2_FACTOR: float,
    GR_INITIAL: int,
    RANKING_MIN_ACTIONS_PER_SIDE: int,
    RANKING_MIN_DURATION_SECONDS: int,
    _gr_expected: _HostFn,
    _gr_k_factor: _HostFn,
    _gr_match_team_ids: _HostFn,
    _gr_participants_key: _HostFn,
    _gr_prepare_match_summary: _HostFn,
    _gr_repeat_factor: _HostFn,
    _gr_winner_side_from_summary: _HostFn,
    _match_has_action_counts_for_stats: _HostFn,
    _match_side_action_counts_for_stats: _HostFn,
    current_gr_season: _HostFn,
    normalize_username_key: _HostFn,
    utc_iso: _HostFn,
    collect_match_results: bool = True,
    store_match_result: Callable[[dict[str, Any]], None] | None = None,
):
    user_columns = {row['name'] for row in conn.execute('PRAGMA table_info(users)').fetchall()}
    user_where = 'WHERE deleted_at IS NULL' if 'deleted_at' in user_columns else ''
    user_rows = conn.execute(f'SELECT id, username FROM users {user_where}').fetchall()
    user_ids = {int(row['id']) for row in user_rows}
    username_key_to_id = {}
    for row in user_rows:
        key = normalize_username_key(row['username'])
        if key and key not in username_key_to_id:
            username_key_to_id[key] = int(row['id'])
    ratings = {
        uid: {
            'season_gr': float(GR_INITIAL),
            'total_gr': float(GR_INITIAL),
            'highest_gr': float(GR_INITIAL),
            'season_ranked_games': 0,
            'total_ranked_games': 0,
        }
        for uid in user_ids
    }
    skip_reasons = {}
    recovered_player_refs = 0
    counted = 0
    match_results = []
    if store_match_result is None and collect_match_results:
        store_match_result = match_results.append
    repeat_counts = {}

    def skip(reason):
        skip_reasons[reason] = skip_reasons.get(reason, 0) + 1

    match_count = 0
    with _read_gr_match_history(conn) as rows:
        season = current_gr_season()
        activity_rejection = partial(
            recorded_match_activity_rejection,
            get_min_duration_seconds=lambda: RANKING_MIN_DURATION_SECONDS,
            get_min_actions_per_side=lambda: RANKING_MIN_ACTIONS_PER_SIDE,
            has_action_counts=_match_has_action_counts_for_stats,
            side_action_counts=_match_side_action_counts_for_stats,
        )
        for row in rows:
            match_count += 1
            summary, recovered = _gr_prepare_match_summary(conn, row, user_ids, username_key_to_id)
            recovered_player_refs += recovered
            if str(summary.get('match_type') or '').lower() != 'ranked':
                skip('casual_or_legacy_match')
                continue
            if str(summary.get('match_mode') or '').lower() != f"ranked_{str(summary.get('mode') or '').lower()}":
                skip('invalid_match_mode')
                continue
            if summary.get('result') not in ('win', 'draw', 'finished'):
                skip('abnormal_result')
                continue
            mode = str(summary.get('mode') or '').lower()
            if mode not in ('1v1', '2v2'):
                skip('unsupported_mode')
                continue
            rejection = activity_rejection(summary, mode=mode)
            if rejection:
                skip(rejection)
                continue
            team_a, team_b = _gr_match_team_ids(summary)
            if not team_a or not team_b:
                skip('missing_player_ids')
                continue
            if any(value is None or value not in user_ids for value in team_a + team_b):
                skip('guest_or_unknown_player')
                continue
            all_ids = team_a + team_b
            if len(set(all_ids)) != len(all_ids):
                skip('duplicate_player')
                continue
            winner_side, is_draw = _gr_winner_side_from_summary(summary, team_a, team_b)
            if winner_side is None and not is_draw:
                skip('unknown_winner')
                continue
            try:
                played_dt = datetime.fromisoformat(str(summary.get('ended_at') or '').replace('Z', '+00:00')).astimezone(timezone.utc)
            except Exception:
                played_dt = datetime.now(timezone.utc)
            played_at = utc_iso(played_dt)
            day_key = played_dt.date().isoformat()
            participant_key = _gr_participants_key(mode, team_a, team_b)
            repeat_key = (day_key, mode, participant_key)
            repeat_count = repeat_counts.get(repeat_key, 0)
            repeat_counts[repeat_key] = repeat_count + 1
            repeat_factor = _gr_repeat_factor(repeat_count)
            mode_factor = GR_2V2_FACTOR if mode == '2v2' else 1.0
            team_a_season = sum(ratings[uid]['season_gr'] for uid in team_a) / len(team_a)
            team_b_season = sum(ratings[uid]['season_gr'] for uid in team_b) / len(team_b)
            team_a_total = sum(ratings[uid]['total_gr'] for uid in team_a) / len(team_a)
            team_b_total = sum(ratings[uid]['total_gr'] for uid in team_b) / len(team_b)
            before = {}
            after = {}
            season_deltas = {}
            total_deltas = {}
            for uid in all_ids:
                on_a = uid in team_a
                season_expected = _gr_expected(team_a_season if on_a else team_b_season, team_b_season if on_a else team_a_season)
                total_expected = _gr_expected(team_a_total if on_a else team_b_total, team_b_total if on_a else team_a_total)
                score = 0.5 if is_draw else (1.0 if (winner_side == 0 and on_a) or (winner_side == 1 and not on_a) else 0.0)
                k = _gr_k_factor(ratings[uid]['total_ranked_games'])
                season_delta = k * mode_factor * repeat_factor * (score - season_expected)
                total_delta = k * mode_factor * repeat_factor * (score - total_expected)
                # Historical rebuilds reuse the original protection decision, not
                # today's account age or account-link state.
                if score == 0 and uid in (summary.get('gr_result') or {}).get('newcomer_protected_user_ids', []):
                    season_delta = max(0,season_delta)
                    total_delta = max(0,total_delta)
                before[str(uid)] = {
                    'season_gr': round(ratings[uid]['season_gr'], 1),
                    'total_gr': round(ratings[uid]['total_gr'], 1),
                }
                ratings[uid]['season_gr'] = max(0.0, ratings[uid]['season_gr'] + season_delta)
                ratings[uid]['total_gr'] = max(0.0, ratings[uid]['total_gr'] + total_delta)
                ratings[uid]['season_ranked_games'] += 1
                ratings[uid]['total_ranked_games'] += 1
                ratings[uid]['highest_gr'] = max(ratings[uid]['highest_gr'], ratings[uid]['season_gr'], ratings[uid]['total_gr'])
                after[str(uid)] = {
                    'season_gr': round(ratings[uid]['season_gr'], 1),
                    'total_gr': round(ratings[uid]['total_gr'], 1),
                }
                season_deltas[str(uid)] = round(season_delta, 1)
                total_deltas[str(uid)] = round(total_delta, 1)
            counted += 1
            result_payload = {
                'applied': True,
                'season_id': season['id'],
                'repeat_count': repeat_count,
                'repeat_factor': repeat_factor,
                'season_deltas': season_deltas,
                'total_deltas': total_deltas,
                'before': before,
                'after': after,
            }
            if 'newcomer_protected_user_ids' in (summary.get('gr_result') or {}):
                result_payload['newcomer_protected_user_ids'] = list(summary['gr_result']['newcomer_protected_user_ids'])
            if store_match_result is not None:
                store_match_result({
                    'match_id': int(row['id']),
                    'summary': summary,
                    'season_id': season['id'],
                    'mode': mode,
                    'played_at': played_at,
                    'participant_ids': all_ids,
                    'team_a': team_a,
                    'team_b': team_b,
                    'winner_side': winner_side,
                    'is_draw': is_draw,
                    'repeat_count': repeat_count,
                    'repeat_factor': repeat_factor,
                    'result_payload': result_payload,
                })
    changed = []
    for uid, values in ratings.items():
        if values['total_ranked_games'] <= 0:
            continue
        changed.append({
            'user_id': uid,
            **values,
            'delta': values['total_gr'] - GR_INITIAL,
        })
    changed.sort(key=lambda item: abs(item['delta']), reverse=True)
    return {
        'users': len(user_ids),
        'matches': match_count,
        'counted_matches': counted,
        'skipped_matches': match_count - counted,
        'skip_reasons': skip_reasons,
        'recovered_player_refs': recovered_player_refs,
        'ratings': ratings,
        'changed': changed,
        'match_results': match_results,
        'season': season,
    }


def rebuild_gr_from_matches(dry_run=True, *, GR_INITIAL: int, _simulate_gr_from_matches: _HostFn, get_db_connection: _Connect, utc_now: _HostFn):
    with get_db_connection() as conn:
        if dry_run:
            result = _simulate_gr_from_matches(conn, collect_match_results=False)
            preview = dict(result)
            preview.pop('ratings', None)
            preview.pop('match_results', None)
            return preview
        # Compact receipts are produced and consumed by this rebuild in memory.
        pending_results: deque[bytes] = deque()
        result = _simulate_gr_from_matches(
            conn,
            collect_match_results=False,
            store_match_result=lambda item: pending_results.append(marshal.dumps(item)),
        )
        season = result['season']
        conn.execute(f'''
            UPDATE users
            SET total_gr = ?,
                season_gr = ?,
                highest_gr = ?,
                total_ranked_games = 0,
                season_ranked_games = 0,
                gr_season_id = ?
            ''', (GR_INITIAL, GR_INITIAL, GR_INITIAL, season['id']))
        conn.execute('DELETE FROM gr_match_results')
        conn.execute('DELETE FROM gr_match_settlements')
        conn.execute('DELETE FROM gr_daily_snapshots')
        for uid, values in result['ratings'].items():
            conn.execute(
                '''
                UPDATE users
                SET season_gr = ?,
                    total_gr = ?,
                    highest_gr = ?,
                    season_ranked_games = ?,
                    total_ranked_games = ?,
                    gr_season_id = ?
                WHERE id = ?
                ''',
                (
                    values['season_gr'],
                    values['total_gr'],
                    values['highest_gr'],
                    values['season_ranked_games'],
                    values['total_ranked_games'],
                    season['id'],
                    uid,
                ),
            )
        while pending_results:
            item = marshal.loads(pending_results.popleft())
            payload = item['result_payload']
            conn.execute(
                '''
                INSERT INTO gr_match_results (
                    match_id, season_id, mode, played_at, participant_ids_json, team_a_ids_json, team_b_ids_json,
                    winner_side, is_draw, repeat_count, repeat_factor, total_deltas_json, season_deltas_json,
                    before_json, after_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    item['match_id'],
                    item['season_id'],
                    item['mode'],
                    item['played_at'],
                    json.dumps(item['participant_ids']),
                    json.dumps(item['team_a']),
                    json.dumps(item['team_b']),
                    item['winner_side'],
                    1 if item['is_draw'] else 0,
                    item['repeat_count'],
                    item['repeat_factor'],
                    json.dumps(payload['total_deltas'], ensure_ascii=False),
                    json.dumps(payload['season_deltas'], ensure_ascii=False),
                    json.dumps(payload['before'], ensure_ascii=False),
                    json.dumps(payload['after'], ensure_ascii=False),
                ),
            )
            summary = dict(item['summary'] or {})
            summary['gr_result'] = payload
            conn.execute(
                'UPDATE matches SET summary_json = ? WHERE id = ?',
                (json.dumps(summary, ensure_ascii=False), item['match_id']),
            )
        today = datetime.now(timezone.utc).date().isoformat()
        for uid, values in result['ratings'].items():
            conn.execute(
                '''
                INSERT OR REPLACE INTO gr_daily_snapshots
                    (snapshot_date, user_id, season_id, season_gr, total_gr, season_ranked_games, total_ranked_games, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    today,
                    uid,
                    season['id'],
                    values['season_gr'],
                    values['total_gr'],
                    values['season_ranked_games'],
                    values['total_ranked_games'],
                    utc_now(),
                ),
            )
        conn.commit()
        preview = dict(result)
        preview.pop('ratings', None)
        preview.pop('match_results', None)
        return preview


def _legacy_gr_archive_restore_plan_for_conn(conn, *, GR_2V2_FACTOR: float, GR_RANKED_ERA: str, _gr_expected: _HostFn, _gr_k_factor: _HostFn, _safe_json_loads: _JsonLoader, current_gr_season: _HostFn):
    """Build an idempotent replay plan from the pre-R1 rating archive."""
    season = current_gr_season()
    season_id = str(season.get('id') or '')
    if not season_id.startswith(f'{GR_RANKED_ERA}-'):
        raise RuntimeError('legacy GR archives can only be restored during the ranked era')

    archive_rows = conn.execute(
        '''
        SELECT user_id, season_gr, total_gr, highest_gr,
               season_ranked_games, total_ranked_games
        FROM gr_rating_archives
        WHERE era_id = 'legacy'
        ORDER BY user_id
        '''
    ).fetchall()
    if not archive_rows:
        raise RuntimeError('no legacy GR archives are available')

    ratings = {
        int(row['user_id']): {
            'season_gr': float(row['season_gr']),
            'total_gr': float(row['total_gr']),
            'highest_gr': float(row['highest_gr']),
            'season_ranked_games': int(row['season_ranked_games'] or 0),
            'total_ranked_games': int(row['total_ranked_games'] or 0),
        }
        for row in archive_rows
    }
    user_rows = conn.execute(
        '''
        SELECT users.id, users.season_gr, users.total_gr, users.highest_gr,
               users.season_ranked_games, users.total_ranked_games
        FROM users
        INNER JOIN gr_rating_archives
            ON gr_rating_archives.user_id = users.id
           AND gr_rating_archives.era_id = 'legacy'
        '''
    ).fetchall()
    current_by_id = {int(row['id']): row for row in user_rows}
    missing_users = sorted(set(ratings) - set(current_by_id))
    if missing_users:
        raise RuntimeError(f'{len(missing_users)} archived users are missing')

    match_rows = conn.execute(
        '''
        SELECT *
        FROM gr_match_results
        WHERE season_id = ?
        ORDER BY played_at, id
        ''',
        (season_id,),
    ).fetchall()
    match_updates = []
    participant_ids = set()
    for row in match_rows:
        try:
            all_ids = [int(value) for value in json.loads(row['participant_ids_json'] or '[]')]
            team_a = [int(value) for value in json.loads(row['team_a_ids_json'] or '[]')]
            team_b = [int(value) for value in json.loads(row['team_b_ids_json'] or '[]')]
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"invalid participant data for GR match {row['match_id']}") from exc
        if not all_ids or sorted(all_ids) != sorted(team_a + team_b) or len(set(all_ids)) != len(all_ids):
            raise RuntimeError(f"invalid teams for GR match {row['match_id']}")
        missing_archives = sorted(set(all_ids) - set(ratings))
        if missing_archives:
            raise RuntimeError(
                f"GR match {row['match_id']} has {len(missing_archives)} participant(s) without legacy archives"
            )
        participant_ids.update(all_ids)

        mode = str(row['mode'] or '').lower()
        if mode not in ('1v1', '2v2'):
            raise RuntimeError(f"unsupported mode for GR match {row['match_id']}")
        is_draw = bool(row['is_draw'])
        winner_side = row['winner_side']
        if not is_draw and winner_side not in (0, 1):
            raise RuntimeError(f"missing winner for GR match {row['match_id']}")

        protected_users = []
        if row['match_id'] is not None:
            settlement = conn.execute(
                'SELECT result_json FROM gr_match_settlements WHERE match_id = ?',
                (row['match_id'],),
            ).fetchone()
            if settlement is not None:
                protected_users = [
                    int(value)
                    for value in _safe_json_loads(settlement['result_json'], {}).get(
                        'newcomer_protected_user_ids',
                        [],
                    )
                ]
            else:
                match_row = conn.execute(
                    'SELECT summary_json FROM matches WHERE id = ?',
                    (row['match_id'],),
                ).fetchone()
                if match_row is not None:
                    protected_users = [
                        int(value)
                        for value in _safe_json_loads(match_row['summary_json'], {}).get(
                            'gr_result',
                            {},
                        ).get('newcomer_protected_user_ids', [])
                    ]
        protected_set = set(protected_users)
        repeat_count = int(row['repeat_count'] or 0)
        repeat_factor = float(row['repeat_factor'] or 1.0)
        mode_factor = GR_2V2_FACTOR if mode == '2v2' else 1.0
        team_a_season = sum(ratings[uid]['season_gr'] for uid in team_a) / len(team_a)
        team_b_season = sum(ratings[uid]['season_gr'] for uid in team_b) / len(team_b)
        team_a_total = sum(ratings[uid]['total_gr'] for uid in team_a) / len(team_a)
        team_b_total = sum(ratings[uid]['total_gr'] for uid in team_b) / len(team_b)
        before = {}
        after = {}
        season_deltas = {}
        total_deltas = {}
        for uid in all_ids:
            values = ratings[uid]
            on_a = uid in team_a
            score = 0.5 if is_draw else (
                1.0 if (winner_side == 0 and on_a) or (winner_side == 1 and not on_a) else 0.0
            )
            season_expected = _gr_expected(
                team_a_season if on_a else team_b_season,
                team_b_season if on_a else team_a_season,
            )
            total_expected = _gr_expected(
                team_a_total if on_a else team_b_total,
                team_b_total if on_a else team_a_total,
            )
            k = _gr_k_factor(values['total_ranked_games'])
            season_delta = k * mode_factor * repeat_factor * (score - season_expected)
            total_delta = k * mode_factor * repeat_factor * (score - total_expected)
            if score == 0 and uid in protected_set:
                season_delta = max(0.0, season_delta)
                total_delta = max(0.0, total_delta)
            before[str(uid)] = {
                'season_gr': round(values['season_gr'], 1),
                'total_gr': round(values['total_gr'], 1),
            }
            values['season_gr'] = max(0.0, values['season_gr'] + season_delta)
            values['total_gr'] = max(0.0, values['total_gr'] + total_delta)
            values['season_ranked_games'] += 1
            values['total_ranked_games'] += 1
            values['highest_gr'] = max(
                values['highest_gr'],
                values['season_gr'],
                values['total_gr'],
            )
            after[str(uid)] = {
                'season_gr': round(values['season_gr'], 1),
                'total_gr': round(values['total_gr'], 1),
            }
            season_deltas[str(uid)] = round(season_delta, 1)
            total_deltas[str(uid)] = round(total_delta, 1)
        payload = {
            'applied': True,
            'season_id': season_id,
            'repeat_count': repeat_count,
            'repeat_factor': repeat_factor,
            'season_deltas': season_deltas,
            'total_deltas': total_deltas,
            'before': before,
            'after': after,
            'newcomer_protected_user_ids': protected_users,
        }
        match_updates.append({
            'row_id': int(row['id']),
            'match_id': int(row['match_id']) if row['match_id'] is not None else None,
            'payload': payload,
        })

    changed_users = 0
    for uid, values in ratings.items():
        current = current_by_id[uid]
        if (
            not math.isclose(float(current['season_gr']), values['season_gr'], abs_tol=1e-9)
            or not math.isclose(float(current['total_gr']), values['total_gr'], abs_tol=1e-9)
            or not math.isclose(float(current['highest_gr']), values['highest_gr'], abs_tol=1e-9)
            or int(current['season_ranked_games'] or 0) != values['season_ranked_games']
            or int(current['total_ranked_games'] or 0) != values['total_ranked_games']
        ):
            changed_users += 1
    summary = {
        'dry_run': True,
        'season_id': season_id,
        'archived_users': len(ratings),
        'changed_users': changed_users,
        'matches_replayed': len(match_updates),
        'match_participants': len(participant_ids),
        'minimum_season_gr': min(values['season_gr'] for values in ratings.values()),
        'maximum_season_gr': max(values['season_gr'] for values in ratings.values()),
        'minimum_total_gr': min(values['total_gr'] for values in ratings.values()),
        'maximum_total_gr': max(values['total_gr'] for values in ratings.values()),
    }
    return summary, ratings, match_updates


def restore_legacy_gr_archives(dry_run=True, *, _legacy_gr_archive_restore_plan_for_conn: _HostFn, _safe_json_loads: _JsonLoader, get_db_connection: _Connect, utc_now: _HostFn):
    """Restore pre-R1 ratings and replay current-era settlements atomically."""
    with get_db_connection() as conn:
        if dry_run:
            summary, _, _ = _legacy_gr_archive_restore_plan_for_conn(conn)
            return summary
        conn.execute('BEGIN IMMEDIATE')
        try:
            summary, ratings, match_updates = _legacy_gr_archive_restore_plan_for_conn(conn)
            season_id = summary['season_id']
            for uid, values in ratings.items():
                conn.execute(
                    '''
                    UPDATE users
                    SET season_gr = ?, total_gr = ?, highest_gr = ?,
                        season_ranked_games = ?, total_ranked_games = ?, gr_season_id = ?
                    WHERE id = ?
                    ''',
                    (
                        values['season_gr'],
                        values['total_gr'],
                        values['highest_gr'],
                        values['season_ranked_games'],
                        values['total_ranked_games'],
                        season_id,
                        uid,
                    ),
                )
            for item in match_updates:
                payload = item['payload']
                conn.execute(
                    '''
                    UPDATE gr_match_results
                    SET total_deltas_json = ?, season_deltas_json = ?,
                        before_json = ?, after_json = ?
                    WHERE id = ?
                    ''',
                    (
                        json.dumps(payload['total_deltas'], ensure_ascii=False),
                        json.dumps(payload['season_deltas'], ensure_ascii=False),
                        json.dumps(payload['before'], ensure_ascii=False),
                        json.dumps(payload['after'], ensure_ascii=False),
                        item['row_id'],
                    ),
                )
                if item['match_id'] is None:
                    continue
                match_row = conn.execute(
                    'SELECT summary_json FROM matches WHERE id = ?',
                    (item['match_id'],),
                ).fetchone()
                if match_row is not None:
                    match_summary = _safe_json_loads(match_row['summary_json'], {})
                    match_summary['gr_result'] = payload
                    conn.execute(
                        'UPDATE matches SET summary_json = ? WHERE id = ?',
                        (json.dumps(match_summary, ensure_ascii=False), item['match_id']),
                    )
                conn.execute(
                    'UPDATE gr_match_settlements SET result_json = ? WHERE match_id = ?',
                    (json.dumps(payload, ensure_ascii=False), item['match_id']),
                )
            snapshot_date = datetime.now(timezone.utc).date().isoformat()
            created_at = utc_now()
            for uid, values in ratings.items():
                conn.execute(
                    '''
                    INSERT OR REPLACE INTO gr_daily_snapshots
                        (snapshot_date, user_id, season_id, season_gr, total_gr,
                         season_ranked_games, total_ranked_games, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        snapshot_date,
                        uid,
                        season_id,
                        values['season_gr'],
                        values['total_gr'],
                        values['season_ranked_games'],
                        values['total_ranked_games'],
                        created_at,
                    ),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    summary['dry_run'] = False
    return summary


def _backfill_ranks_from_season_gr(conn):
    """首次引入段位列时，按当前赛季花阶分换算初始段位（rank_system 口径）。"""
    from gtn.rules import rank_system as _rank
    rows = conn.execute('SELECT id, season_gr FROM users').fetchall()
    updates = []
    for row in rows:
        tier, points = _rank.gr_to_rank(row['season_gr'])
        updates.append((tier, points, int(row['id'])))
    conn.executemany(
        'UPDATE users SET rank_tier = ?, rank_points = ? WHERE id = ?',
        updates,
    )


def _season_gr_deltas_since(conn, since_iso):
    """上线以来每账号的赛季花阶分有符号变化和（用于回推出上线时刻的花阶分）。

    gr_match_results.season_deltas_json 形如 {"<user_id>": <delta>}。
    """
    deltas = {}
    rows = conn.execute(
        "SELECT season_deltas_json FROM gr_match_results WHERE played_at >= ?",
        (str(since_iso),),
    ).fetchall()
    for row in rows:
        try:
            data = json.loads(row['season_deltas_json'] or '{}')
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for key, value in data.items():
            try:
                uid = int(key)
                delta = float(value)
            except (TypeError, ValueError):
                continue
            deltas[uid] = deltas.get(uid, 0.0) + delta
    return deltas


def recalc_ranks_from_gr(since_iso=None, dry_run=True, recent_weight=1.0, limit=None, *, _season_gr_deltas_since: _HostFn, get_db_connection: _Connect):
    """2026-10-04 段位分重算（花阶分新口径 + 保留上线以来的段位净变化）。

    * 基础：recalc_from_gr(当前赛季花阶分) —— P = (花阶分−800)×4，
      每升过一个小段 P 多付 10 分（rank_system 口径）。
    * 近期：Δrecent = 当前绝对段位分 − 上线时刻按旧回填口径折算的绝对分。
      上线时刻花阶分 = 当前花阶分 − 上线以来 gr_match_results 的赛季 delta 和。
      Δrecent 就是玩家在新系统上线后靠对局赚/亏的净段位分。
    * 最终：绝对分 = clamp(基础绝对分 + recent_weight × Δrecent, 0, 满分)。

    返回 (summary, rows)：rows 逐账号列出各项，dry_run=True 只读不写。
    """
    from gtn.rules import rank_system as _rank
    since = str(since_iso or RANK_RECALC_DEFAULT_SINCE)
    weight = max(0.0, min(1.0, float(recent_weight or 0.0)))
    with get_db_connection() as conn:
        users = conn.execute(
            'SELECT id, username, season_gr, rank_tier, rank_points FROM users '
            'ORDER BY id',
        ).fetchall()
        deltas = _season_gr_deltas_since(conn, since)
    rows_out = []
    updates = []
    for user in users:
        uid = int(user['id'])
        gr_now = float(user['season_gr'] or 0.0)
        gr_launch = gr_now - float(deltas.get(uid, 0.0))
        backfill_tier, backfill_points = _rank.gr_to_rank(gr_launch)
        a_backfill = _rank.tier_to_absolute(backfill_tier, backfill_points)
        a_now = _rank.tier_to_absolute(int(user['rank_tier'] or 1), int(user['rank_points'] or 0))
        delta_recent = a_now - a_backfill
        base_tier, base_points = _rank.recalc_from_gr(gr_now)
        a_base = _rank.tier_to_absolute(base_tier, base_points)
        a_final = max(0, min(_rank.ladder_total(), a_base + int(round(weight * delta_recent))))
        final_tier, final_points = _rank.absolute_to_tier(a_final)
        rows_out.append({
            'id': uid,
            'username': user['username'],
            'season_gr': gr_now,
            'old': {'tier': int(user['rank_tier'] or 1), 'points': int(user['rank_points'] or 0)},
            'base': {'tier': base_tier, 'points': base_points, 'label': _rank.rank_label(base_tier)},
            'delta_recent': delta_recent,
            'final': {'tier': final_tier, 'points': final_points, 'label': _rank.rank_label(final_tier)},
            'cap': _rank.rank_cap(final_tier),
        })
        updates.append((final_tier, final_points, uid))
    summary = {
        'since': since,
        'recent_weight': weight,
        'players': len(rows_out),
        'changed': sum(
            1 for row in rows_out
            if (row['final']['tier'], row['final']['points']) != (row['old']['tier'], row['old']['points'])
        ),
        'recent_affected': sum(1 for row in rows_out if row['delta_recent'] != 0),
        'dry_run': bool(dry_run),
    }
    if not dry_run:
        with get_db_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                conn.executemany(
                    'UPDATE users SET rank_tier = ?, rank_points = ?, rank_streak = 0 WHERE id = ?',
                    updates,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    summary['dry_run'] = bool(dry_run)
    return summary, rows_out


def get_user_rank_tiers(user_ids, *, get_db_connection: _Connect):
    """批量取用户当前段位序号（卡牌统计的段位维度用）。无记录/异常 → 0。"""
    ids = []
    for raw in user_ids or []:
        try:
            value = int(raw or 0)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in ids:
            ids.append(value)
    if not ids:
        return {}
    with get_db_connection() as conn:
        rows = conn.execute(
            f'SELECT id, COALESCE(rank_tier, 1) AS rank_tier FROM users WHERE id IN ({",".join(["?"] * len(ids))})',
            ids,
        ).fetchall()
    return {int(row['id']): int(row['rank_tier'] or 1) for row in rows}


def get_user_rank_states(user_ids, *, get_db_connection: _Connect):
    """批量取用户 (段位序号, 段位分)。无记录/异常 → (1, 0)。

    排位对战限制（升段局/0分局段位差规则）用。"""
    ids = []
    for raw in user_ids or []:
        try:
            value = int(raw or 0)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in ids:
            ids.append(value)
    fallback = {uid: (1, 0) for uid in ids}
    if not ids:
        return {}
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                f'SELECT id, COALESCE(rank_tier, 1) AS rank_tier, COALESCE(rank_points, 0) AS rank_points '
                f'FROM users WHERE id IN ({",".join(["?"] * len(ids))})',
                ids,
            ).fetchall()
        return {
            int(row['id']): (int(row['rank_tier'] or 1), int(row['rank_points'] or 0))
            for row in rows
        } or fallback
    except Exception:
        return fallback


def get_rank_global_special(conn=None, *, get_db_connection: _Connect) -> float:
    """全局特殊修正（控制台可调；与玩家自身的特殊修正叠加）。"""
    from gtn.rules import rank_system as _rank  # noqa: F401  保持导入口径一致
    if conn is None:
        with get_db_connection() as own:
            row = own.execute(
                'SELECT special_correction FROM rank_global_settings WHERE singleton_id = 1',
            ).fetchone()
            return float(row['special_correction']) if row is not None else 0.0
    row = conn.execute(
        'SELECT special_correction FROM rank_global_settings WHERE singleton_id = 1',
    ).fetchone()
    return float(row['special_correction']) if row is not None else 0.0


def set_rank_global_special(value: float, *, get_db_connection: _Connect, utc_now: _HostFn):
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None, '特殊修正必须是数字'
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('''
            INSERT INTO rank_global_settings (singleton_id, special_correction, updated_at)
            VALUES (1, ?, ?)
            ON CONFLICT(singleton_id) DO UPDATE SET
                special_correction = excluded.special_correction,
                updated_at = excluded.updated_at
        ''', (amount, utc_now()))
        conn.commit()
    return {'special_correction': amount}, None


def set_user_rank_special(identifier, value, *, find_user_for_admin: _HostFn, get_db_connection: _Connect):
    user = find_user_for_admin(identifier)
    if not user:
        return None, '账号不存在'
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None, '特殊修正必须是数字'
    with get_db_connection() as conn:
        cur = conn.execute(
            'UPDATE users SET rank_special = ? WHERE id = ?',
            (amount, int(user['id'])),
        )
        if cur.rowcount <= 0:
            return None, '账号不存在'
        conn.commit()
    return {'id': user['id'], 'username': user.get('username'), 'rank_special': amount}, None


def rank_card_price(buys_today: int, *, RANK_CARD_FIRST_PRICE_DEW: int, RANK_CARD_REPEAT_PRICE_GOLD: int, _rank_cards: Any) -> tuple:
    """当日第 N 张的价格与币种：N=0 → (300, 'thorn_dew')，之后 (5, 'golden_dew')。"""
    return _rank_cards.rank_card_price(
        buys_today,
        first_price_dew=lambda: RANK_CARD_FIRST_PRICE_DEW,
        repeat_price_gold=lambda: RANK_CARD_REPEAT_PRICE_GOLD,
    )


def rank_cards_payload(user_id, *, _rank_cards: Any, get_db_connection: _Connect, rank_card_price: _HostFn) -> dict:
    """段位消耗卡状态（库存/激活/今日价格）。两类卡合并计阶梯。"""
    return _rank_cards.rank_cards_payload(
        user_id,
        get_db_connection=lambda: get_db_connection(),
        utc_now_dt=lambda: datetime.now(timezone.utc),
        rank_card_price=lambda buys: rank_card_price(buys),
    )


def purchase_rank_card(user_id, card_type: str, *, RANK_CARD_TYPES: tuple[str, ...], _rank_cards: Any, adjust_user_golden_dew: _HostFn, get_db_connection: _Connect, get_user_golden_dew: _HostFn, get_user_thorn_dew: _HostFn, rank_card_price: _HostFn, rank_cards_payload: _HostFn, spend_user_thorn_dew: _HostFn) -> tuple:
    """购买一张保分/双倍卡（两类共用当日价格阶梯）。返回 (payload, error)。"""
    return _rank_cards.purchase_rank_card(
        user_id, card_type,
        get_db_connection=lambda: get_db_connection(),
        utc_now_dt=lambda: datetime.now(timezone.utc),
        rank_card_types=lambda: RANK_CARD_TYPES,
        rank_card_price=lambda buys: rank_card_price(buys),
        get_user_golden_dew=lambda uid: get_user_golden_dew(uid),
        get_user_thorn_dew=lambda uid: get_user_thorn_dew(uid),
        adjust_user_golden_dew=lambda uid, amount, *, reason, source_type, source_id: (
            adjust_user_golden_dew(uid, amount, reason=reason, source_type=source_type, source_id=source_id)
        ),
        spend_user_thorn_dew=lambda uid, amount, *, reason, source_type, source_id: (
            spend_user_thorn_dew(uid, amount, reason=reason, source_type=source_type, source_id=source_id)
        ),
        rank_cards_payload=lambda uid: rank_cards_payload(uid),
    )


def use_rank_card(user_id, card_type: str, *, RANK_CARD_TYPES: tuple[str, ...], _rank_cards: Any, get_db_connection: _Connect, rank_cards_payload: _HostFn) -> tuple:
    """激活一张卡供下一局使用（互斥：一场对局只能激活一张）。"""
    return _rank_cards.use_rank_card(
        user_id, card_type,
        get_db_connection=lambda: get_db_connection(),
        rank_card_types=lambda: RANK_CARD_TYPES,
        rank_cards_payload=lambda uid: rank_cards_payload(uid),
    )


def disarm_rank_card(user_id, card_type: str, *, RANK_CARD_TYPES: tuple[str, ...], _rank_cards: Any, get_db_connection: _Connect, rank_cards_payload: _HostFn) -> tuple:
    """取消激活：把已激活的卡退回库存（激活后再点一次即取消）。

    互斥机制不受影响——只是把当前激活的卡放回库存。返回 (payload, error)。"""
    return _rank_cards.disarm_rank_card(
        user_id, card_type,
        get_db_connection=lambda: get_db_connection(),
        rank_card_types=lambda: RANK_CARD_TYPES,
        rank_cards_payload=lambda uid: rank_cards_payload(uid),
    )


def user_rank_payload(user_or_id, *, include_special=False, get_db_connection: _Connect):
    """玩家段位展示载荷（对玩家可见；花阶分不再出现在其中）。"""
    from gtn.rules import rank_system as _rank
    with get_db_connection() as conn:
        if isinstance(user_or_id, dict):
            row = user_or_id
        else:
            row = conn.execute(
                'SELECT rank_tier, rank_points, rank_streak, rank_special FROM users WHERE id = ?',
                (int(user_or_id),),
            ).fetchone()
            if row is None:
                return _rank.rank_payload(1, 0)
        keys = row.keys() if hasattr(row, 'keys') else (row or {}).keys()

        def _val(name, default):
            try:
                return row[name] if name in keys else default
            except Exception:
                return default

        payload = _rank.rank_payload(
            int(_val('rank_tier', 1) or 1),
            int(_val('rank_points', 0) or 0),
            streak=int(_val('rank_streak', 0) or 0),
        )
        if include_special:
            payload['special'] = float(_val('rank_special', 0.0) or 0.0)
    return payload


def settle_ranks_monthly(month_key=None, *, limit=None, season_name=None, GR_RANKED_ERA: str, _gr_season_valid_match_counts_for_conn: _HostFn, _grant_user_title_conn: _HostFn, _normalize_title_id: _HostFn, _rank: Any, _upsert_title_catalog_conn: _HostFn, adjust_user_thorn_dew: _HostFn, get_db_connection: _Connect, utc_now: _HostFn):
    """赛季结算：按 ultra 分界掉段，段内分置 10，并按 30/100 局发奖。

    基础奖励为 5000 + 结算前绝对段位分×10；满 100 局再发 5000 荆露与
    ``XX赛季参与者`` 称号。以 rank_settled_month + rank_monthly_settlements
    唯一键做幂等，重复调用同月不会重复发奖、授予或掉段。
    """
    if not month_key:
        from datetime import datetime, timezone, timedelta
        month_key = _rank.beijing_month_key(datetime.now(timezone.utc))
    season_label = str(
        season_name or _rank.season_name_for_month(month_key)
    ).strip() or _rank.CURRENT_SEASON_NAME
    month_match = re.fullmatch(r'(\d{4})-(\d{2})', str(month_key or ''))
    ranked_season_id = (
        f'{GR_RANKED_ERA}-S{month_match.group(1)}{month_match.group(2)}'
        if month_match else str(month_key or '')
    )
    settled = []
    total_dew = 0
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        rows = conn.execute(
            '''
            SELECT id, rank_tier, rank_points, rank_streak
            FROM users
            WHERE deleted_at IS NULL AND COALESCE(rank_settled_month, '') != ?
            ''',
            (month_key,),
        ).fetchall()
        if limit:
            rows = rows[:int(limit)]
        # 直接读赛季对局记录；users.season_ranked_games 可能已被新赛季重置。
        match_counts = _gr_season_valid_match_counts_for_conn(
            conn,
            [int(row['id']) for row in rows],
            ranked_season_id,
        )
        for row in rows:
            uid = int(row['id'])
            tier = int(row['rank_tier'] or 1)
            points = int(row['rank_points'] or 0)
            match_count = max(0, int(match_counts.get(uid, 0) or 0))
            absolute_points = _rank.tier_to_absolute(tier, points)
            before = _rank.rank_payload(
                tier,
                points,
                streak=int(row['rank_streak'] or 0),
            )
            before.update({
                'absolute_points': absolute_points,
                'season_ranked_games': match_count,
                'season_name': season_label,
            })
            try:
                conn.execute(
                    '''
                    INSERT INTO rank_monthly_settlements (
                        month_key, user_id, before_json, after_json, dew_granted, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        month_key,
                        uid,
                        json.dumps(before, ensure_ascii=False),
                        '',   # 先占位，结算后回填
                        0,
                        utc_now(),
                    ),
                )
            except sqlite3.IntegrityError:
                continue   # 该玩家本月已结算（并发兜底）
            new_tier = _rank.monthly_settlement_tier(tier)
            after = _rank.rank_payload(new_tier, _rank.SEASON_SETTLEMENT_POINTS)
            base_dew = _rank.settlement_reward_dew(tier, points, match_count)
            advanced = match_count >= _rank.SEASON_ADVANCED_REWARD_GAMES
            advanced_dew = _rank.SEASON_ADVANCED_REWARD_DEW if advanced else 0
            title_key = ''
            if advanced:
                title_key = _normalize_title_id(
                    f'season:{season_label.lower()}-participant'
                )
                if not title_key:
                    raise ValueError('赛季名无法生成有效的称号 ID')
                _upsert_title_catalog_conn(
                    conn,
                    title_key,
                    f'{season_label}赛季参与者',
                    '#D4AF37',
                    source_type='season',
                    source_ref=str(month_key),
                    purchasable=False,
                    active=True,
                )
                _grant_user_title_conn(
                    conn,
                    uid,
                    title_key,
                    acquired_source='season',
                    acquired_ref=str(month_key),
                    equip=False,
                )
            dew = base_dew + advanced_dew
            conn.execute(
                '''
                UPDATE users
                SET rank_tier = ?, rank_points = ?, rank_streak = 0, rank_settled_month = ?
                WHERE id = ?
                ''',
                (new_tier, _rank.SEASON_SETTLEMENT_POINTS, month_key, uid),
            )
            conn.execute(
                'UPDATE rank_monthly_settlements SET after_json = ?, dew_granted = ? '
                'WHERE month_key = ? AND user_id = ?',
                (json.dumps(after, ensure_ascii=False), dew, month_key, uid),
            )
            settled.append({
                'user_id': uid,
                'before': before,
                'after': after,
                'dew': dew,
                'base_dew': base_dew,
                'advanced_dew': advanced_dew,
                'match_count': match_count,
                'title_id': title_key,
            })
            total_dew += dew
        conn.commit()
    # 荆露在结算行落库之后发放；两类奖励使用独立流水类型，重试不会混发。
    granted_user_ids = set()
    for entry in settled:
        for amount, source_type, reason in (
            (
                int(entry['base_dew']),
                'rank_season_base',
                f'{season_label}赛季基础奖励（天梯{entry["match_count"]}局，'
                f'绝对段位分{entry["before"]["absolute_points"]}）',
            ),
            (
                int(entry['advanced_dew']),
                'rank_season_advanced',
                f'{season_label}赛季进阶奖励（天梯{entry["match_count"]}局）',
            ),
        ):
            if amount <= 0:
                continue
            try:
                _, error = adjust_user_thorn_dew(
                    int(entry['user_id']),
                    free_delta=amount,
                    reason=reason,
                    source_type=source_type,
                    source_id=month_key,
                )
                if not error:
                    granted_user_ids.add(int(entry['user_id']))
            except Exception:
                continue
    return {
        'month_key': month_key,
        'season_name': season_label,
        'users': len(settled),
        'base_rewards': sum(1 for entry in settled if entry['base_dew'] > 0),
        'advanced_rewards': sum(1 for entry in settled if entry['advanced_dew'] > 0),
        'dew_total': total_dew,
        'dew_granted': len(granted_user_ids),
        'settlements': settled[:20],
    }


def apply_gr_match_result(match_id, summary, *, GR_2V2_FACTOR: float, GR_INITIAL: int, _gr_expected: _HostFn, _gr_k_factor: _HostFn, _gr_match_team_ids: _HostFn, _gr_participants_key: _HostFn, _gr_repeat_factor: _HostFn, _rank: Any, _safe_json_loads: _JsonLoader, current_gr_season: _HostFn, ensure_current_gr_season_for_conn: _HostFn, get_db_connection: _Connect, get_rank_global_special: _HostFn, utc_iso: _HostFn, utc_now: _HostFn):
    """Apply Garden Rating (GR) for one completed match.

    Returns a payload suitable for match summaries. Guest-participant matches
    intentionally return a non-scoring reason instead of raising.
    """
    data = dict(summary or {})
    if str(data.get('match_type') or '').lower() != 'ranked':
        return {'applied': False, 'reason': 'casual_match'}
    expected_match_mode = f"ranked_{str(data.get('mode') or '').lower()}"
    if str(data.get('match_mode') or '').lower() != expected_match_mode:
        return {'applied': False, 'reason': 'invalid_match_mode'}
    if not data.get('valid_for_ranking', True):
        return {'applied': False, 'reason': data.get('ranking_invalid_reason') or 'not_valid_for_ranking'}
    if str(data.get('result') or '').lower() not in ('win', 'draw', 'finished'):
        return {'applied': False, 'reason': 'abnormal_result'}
    mode = str(data.get('mode') or '').lower()
    if mode not in ('1v1', '2v2'):
        return {'applied': False, 'reason': 'unsupported_mode'}
    team_a, team_b = _gr_match_team_ids(data)
    if not team_a or not team_b:
        return {'applied': False, 'reason': 'missing_player_ids'}
    if any(value is None for value in team_a + team_b):
        return {'applied': False, 'reason': 'guest_participant'}
    all_ids = team_a + team_b
    if len(set(all_ids)) != len(all_ids):
        return {'applied': False, 'reason': 'duplicate_player'}
    settlement_fingerprint = hashlib.sha256(json.dumps({
        'mode': mode,
        'match_type': data.get('match_type'),
        'match_mode': data.get('match_mode'),
        'player_ids': data.get('player_ids') or [],
        'winner_user_ids': data.get('winner_user_ids') or [],
        'winner_index': data.get('winner_index'),
        'result': data.get('result'),
        'ended_at': data.get('ended_at'),
    }, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    season = current_gr_season()
    played_at = data.get('ended_at') or utc_now()
    try:
        played_dt = datetime.fromisoformat(str(played_at).replace('Z', '+00:00')).astimezone(timezone.utc)
    except Exception:
        played_dt = datetime.now(timezone.utc)
        played_at = utc_iso(played_dt)
    day_start = played_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    participant_key = _gr_participants_key(mode, team_a, team_b)
    is_draw = str(data.get('result') or '').lower() == 'draw' or int(data.get('winner_index') if data.get('winner_index') is not None else 0) == -1
    winner_side = None
    if not is_draw:
        winner_ids = set()
        for value in data.get('winner_user_ids') or []:
            try:
                winner_ids.add(int(value))
            except (TypeError, ValueError):
                pass
        if winner_ids and winner_ids.issubset(set(team_a)):
            winner_side = 0
        elif winner_ids and winner_ids.issubset(set(team_b)):
            winner_side = 1
        else:
            try:
                idx = int(data.get('winner_index'))
            except (TypeError, ValueError):
                idx = -1
            winner_side = idx if mode == '2v2' and idx in (0, 1) else (0 if idx == 0 else 1 if idx == 1 else None)
        if winner_side is None:
            return {'applied': False, 'reason': 'unknown_winner'}
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if match_id:
            settled = conn.execute(
                'SELECT request_fingerprint, result_json FROM gr_match_settlements WHERE match_id = ?',
                (match_id,),
            ).fetchone()
            if settled is not None:
                if str(settled['request_fingerprint'] or '') != settlement_fingerprint:
                    conn.rollback()
                    return {'applied': False, 'reason': 'settlement_conflict'}
                duplicate = _safe_json_loads(settled['result_json'], {})
                duplicate['duplicate'] = True
                conn.commit()
                return duplicate
            legacy_result = conn.execute(
                '''
                SELECT season_id, repeat_count, repeat_factor, total_deltas_json,
                       season_deltas_json, before_json, after_json
                FROM gr_match_results
                WHERE match_id = ?
                ORDER BY id ASC
                LIMIT 1
                ''',
                (match_id,),
            ).fetchone()
            if legacy_result is not None:
                duplicate = {
                    'applied': True,
                    'season_id': legacy_result['season_id'],
                    'repeat_count': int(legacy_result['repeat_count'] or 0),
                    'repeat_factor': float(legacy_result['repeat_factor'] or 1),
                    'total_deltas': _safe_json_loads(legacy_result['total_deltas_json'], {}),
                    'season_deltas': _safe_json_loads(legacy_result['season_deltas_json'], {}),
                    'before': _safe_json_loads(legacy_result['before_json'], {}),
                    'after': _safe_json_loads(legacy_result['after_json'], {}),
                }
                conn.execute(
                    '''
                    INSERT INTO gr_match_settlements (
                        match_id, request_fingerprint, result_json, created_at
                    ) VALUES (?, ?, ?, ?)
                    ''',
                    (match_id, settlement_fingerprint, json.dumps(duplicate, ensure_ascii=False), utc_now()),
                )
                duplicate['duplicate'] = True
                conn.commit()
                return duplicate
        ensure_current_gr_season_for_conn(conn, all_ids)
        rows = conn.execute(
            f"SELECT * FROM users WHERE id IN ({','.join(['?'] * len(all_ids))})",
            all_ids,
        ).fetchall()
        by_id = {int(row['id']): row for row in rows}
        if len(by_id) != len(all_ids):
            return {'applied': False, 'reason': 'unknown_user'}
        repeat_rows = conn.execute(
            '''
            SELECT participant_ids_json, team_a_ids_json, team_b_ids_json
            FROM gr_match_results
            WHERE played_at >= ? AND played_at < ? AND mode = ? AND season_id = ?
            ''',
            (utc_iso(day_start), utc_iso(day_end), mode, season['id']),
        ).fetchall()
        repeat_count = 0
        for row in repeat_rows:
            try:
                a = [int(v) for v in json.loads(row['team_a_ids_json'] or '[]')]
                b = [int(v) for v in json.loads(row['team_b_ids_json'] or '[]')]
            except Exception:
                continue
            if _gr_participants_key(mode, a, b) == participant_key:
                repeat_count += 1
        repeat_factor = _gr_repeat_factor(repeat_count)
        mode_factor = GR_2V2_FACTOR if mode == '2v2' else 1.0
        team_a_season = sum(float(by_id[uid]['season_gr'] or GR_INITIAL) for uid in team_a) / len(team_a)
        team_b_season = sum(float(by_id[uid]['season_gr'] or GR_INITIAL) for uid in team_b) / len(team_b)
        team_a_total = sum(float(by_id[uid]['total_gr'] or GR_INITIAL) for uid in team_a) / len(team_a)
        team_b_total = sum(float(by_id[uid]['total_gr'] or GR_INITIAL) for uid in team_b) / len(team_b)
        before = {}
        after = {}
        season_deltas = {}
        total_deltas = {}
        from gtn.application.pvp_economy import protected_loss_conn, profile_conn as newcomer_profile_conn
        protected = {uid:protected_loss_conn(conn,uid) for uid in all_ids}
        newcomer_status = {uid:newcomer_profile_conn(conn,uid)['is_newcomer'] for uid in all_ids}
        non_newcomer_protected = [
            uid for uid in all_ids
            if not newcomer_status[uid]
            and any(newcomer_status[other] for other in (team_b if uid in team_a else team_a))
        ]
        protected_users = []
        # 段位（设计 2026-10-02）：与 GR 同事务同对局；全局特殊修正读取一次。
        rank_global_special = get_rank_global_special(conn)
        rank_before = {}
        rank_after = {}
        rank_deltas = {}
        rank_daily_key = _rank.beijing_day_key(played_dt)
        for uid in all_ids:
            row = by_id[uid]
            on_a = uid in team_a
            season_expected = _gr_expected(team_a_season if on_a else team_b_season, team_b_season if on_a else team_a_season)
            total_expected = _gr_expected(team_a_total if on_a else team_b_total, team_b_total if on_a else team_a_total)
            if is_draw:
                score = 0.5
            else:
                score = 1.0 if (winner_side == 0 and on_a) or (winner_side == 1 and not on_a) else 0.0
            k = _gr_k_factor(row['total_ranked_games'])
            season_delta = k * mode_factor * repeat_factor * (score - season_expected)
            total_delta = k * mode_factor * repeat_factor * (score - total_expected)
            if score == 0 and protected[uid]:
                season_delta = max(0,season_delta)
                total_delta = max(0,total_delta)
                protected_users.append(uid)
            old_season = float(row['season_gr'] or GR_INITIAL)
            old_total = float(row['total_gr'] or GR_INITIAL)
            new_season = max(0.0, old_season + season_delta)
            new_total = max(0.0, old_total + total_delta)
            before[str(uid)] = {
                'season_gr': round(old_season, 1),
                'total_gr': round(old_total, 1),
            }
            after[str(uid)] = {
                'season_gr': round(new_season, 1),
                'total_gr': round(new_total, 1),
            }
            season_deltas[str(uid)] = round(season_delta, 1)
            total_deltas[str(uid)] = round(total_delta, 1)
            conn.execute(
                '''
                UPDATE users
                SET season_gr = ?,
                    total_gr = ?,
                    highest_gr = MAX(COALESCE(highest_gr, ?), ?, ?),
                    season_ranked_games = COALESCE(season_ranked_games, 0) + 1,
                    total_ranked_games = COALESCE(total_ranked_games, 0) + 1,
                    gr_season_id = ?
                WHERE id = ?
                ''',
                (new_season, new_total, GR_INITIAL, new_season, new_total, season['id'], uid),
            )
            conn.execute(
                '''
                INSERT OR REPLACE INTO gr_daily_snapshots
                    (snapshot_date, user_id, season_id, season_gr, total_gr, season_ranked_games, total_ranked_games, created_at)
                VALUES (?, ?, ?, ?, ?, COALESCE((SELECT season_ranked_games FROM users WHERE id = ?), 0),
                        COALESCE((SELECT total_ranked_games FROM users WHERE id = ?), 0), ?)
                ''',
                (played_dt.date().isoformat(), uid, season['id'], new_season, new_total, uid, uid, utc_now()),
            )
            # —— 段位结算：胜负/平局按段位规则计点（2v2 取对方段位均值，
            # 每日前 5 计分局胜利翻倍，北京时间自然日）。GR 的新手保护不适用。
            own_tier = int(row['rank_tier'] or 1)
            own_points = int(row['rank_points'] or 0)
            own_streak = int(row['rank_streak'] or 0)
            if is_draw:
                rank_outcome = 'draw'
            elif score == 1.0:
                rank_outcome = 'win'
            else:
                rank_outcome = 'loss'
            opponent_ids = team_b if on_a else team_a
            opp_tier_avg = _rank.opponent_tier_average(
                [int(by_id[o]['rank_tier'] or 1) for o in opponent_ids],
            )
            special_total = rank_global_special + float(row['rank_special'] or 0.0)
            # 2026-11-11 通行证：黄金之路激活时天梯特殊修正 +2。
            try:
                from gtn.application import battle_pass as _battle_pass
                special_total += _battle_pass.golden_rank_special_bonus(conn, uid)
            except Exception:
                pass
            prev_daily_key = str(row['rank_daily_key'] or '')
            prev_daily_count = int(row['rank_daily_count'] or 0)
            daily_count = prev_daily_count + 1 if prev_daily_key == rank_daily_key else 1
            shield_armed = int(row['rank_shield_armed'] or 0)
            double_armed = int(row['rank_double_armed'] or 0)
            if uid in non_newcomer_protected:
                # 非新人对新人：当前 rank 段位、段内分和连胜展示均保持不变。
                rank_change = {
                    'tier_index': own_tier,
                    'points': own_points,
                    'streak': own_streak,
                    'changed': False,
                    'promoted': False,
                    'demoted': False,
                    'delta': 0,
                    'daily_double': False,
                }
            else:
                rank_change = _rank.apply_match_result(
                    own_tier,
                    own_points,
                    own_streak,
                    outcome=rank_outcome,
                    opponent_tier_avg=opp_tier_avg,
                    special_total=special_total,
                    daily_double=(
                        daily_count <= _rank.DAILY_DOUBLE_GAMES and rank_outcome == 'win'
                    ),
                    double_card=bool(double_armed),
                    loss_shield=bool(shield_armed),
                )
            prev_highest = max(int(row['rank_highest_tier'] or 1), own_tier)
            new_highest = max(prev_highest, int(rank_change['tier_index']))
            newbie_games = int(row['rank_newbie_games'] or 0) + 1
            conn.execute(
                '''
                UPDATE users
                SET rank_tier = ?, rank_points = ?, rank_streak = ?,
                    rank_daily_key = ?, rank_daily_count = ?,
                    rank_highest_tier = ?, rank_newbie_games = ?,
                    rank_shield_armed = 0, rank_double_armed = 0
                WHERE id = ?
                ''',
                (
                    int(rank_change['tier_index']),
                    int(rank_change['points']),
                    int(rank_change['streak']),
                    rank_daily_key,
                    daily_count,
                    new_highest,
                    newbie_games,
                    uid,
                ),
            )
            rank_before[str(uid)] = _rank.rank_payload(own_tier, own_points, streak=own_streak)
            rank_after[str(uid)] = _rank.rank_payload(
                int(rank_change['tier_index']),
                int(rank_change['points']),
                streak=int(rank_change['streak']),
            )
            rank_after[str(uid)].update({
                'delta': int(rank_change['delta']),
                'promoted': bool(rank_change['promoted']),
                'demoted': bool(rank_change['demoted']),
                'daily_double': bool(rank_change['daily_double']),
            })
            rank_deltas[str(uid)] = int(rank_change['delta'])
        result_payload = {
            'applied': True,
            'season_id': season['id'],
            'repeat_count': repeat_count,
            'repeat_factor': repeat_factor,
            'season_deltas': season_deltas,
            'total_deltas': total_deltas,
            'before': before,
            'after': after,
            # 段位结果：客户端对局结束界面展示段位变化（花阶分不再展示）。
            'rank': {
                'deltas': rank_deltas,
                'before': rank_before,
                'after': rank_after,
            },
        }
        result_payload['newcomer_protected_user_ids'] = protected_users
        result_payload['non_newcomer_protected_user_ids'] = non_newcomer_protected
        conn.execute(
            '''
            INSERT INTO gr_match_results (
                match_id, season_id, mode, played_at, participant_ids_json, team_a_ids_json, team_b_ids_json,
                winner_side, is_draw, repeat_count, repeat_factor, total_deltas_json, season_deltas_json,
                before_json, after_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                match_id,
                season['id'],
                mode,
                played_at,
                json.dumps(all_ids),
                json.dumps(team_a),
                json.dumps(team_b),
                winner_side,
                1 if is_draw else 0,
                repeat_count,
                repeat_factor,
                json.dumps(total_deltas, ensure_ascii=False),
                json.dumps(season_deltas, ensure_ascii=False),
                json.dumps(before, ensure_ascii=False),
                json.dumps(after, ensure_ascii=False),
            ),
        )
        if match_id:
            data['gr_result'] = result_payload
            conn.execute(
                'UPDATE matches SET summary_json = ? WHERE id = ?',
                (json.dumps(data, ensure_ascii=False), match_id),
            )
            conn.execute(
                '''
                INSERT INTO gr_match_settlements (
                    match_id, request_fingerprint, result_json, created_at
                ) VALUES (?, ?, ?, ?)
                ''',
                (
                    match_id,
                    settlement_fingerprint,
                    json.dumps(result_payload, ensure_ascii=False),
                    utc_now(),
                ),
            )
        conn.commit()
    return result_payload


def add_user_play_seconds(users, seconds, *, _resolve_user_ids_for_stats: _HostFn, get_db_connection: _Connect):
    try:
        delta = max(0, int(seconds or 0))
    except (TypeError, ValueError):
        delta = 0
    if not users or delta <= 0:
        return
    with get_db_connection() as conn:
        user_ids = _resolve_user_ids_for_stats(conn, users)
        for uid in user_ids:
            conn.execute(
                'UPDATE users SET play_seconds = COALESCE(play_seconds, 0) + ? WHERE id = ?',
                (delta, uid),
            )
        conn.commit()


def list_user_gr_snapshots(user_id, limit=60, *, GR_INITIAL: int, current_gr_season: _HostFn, ensure_current_gr_season_for_conn: _HostFn, get_db_connection: _Connect, utc_now: _HostFn):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    safe_limit = max(1, min(int(limit or 60), 180))
    with get_db_connection() as conn:
        ensure_current_gr_season_for_conn(conn, [uid])
        rows = conn.execute(
            '''
            SELECT snapshot_date, season_id, season_gr, total_gr, season_ranked_games, total_ranked_games, created_at
            FROM gr_daily_snapshots
            WHERE user_id = ?
            ORDER BY snapshot_date DESC
            LIMIT ?
            ''',
            (uid, safe_limit),
        ).fetchall()
        if not rows:
            user = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
            if user is not None:
                today = datetime.now(timezone.utc).date().isoformat()
                conn.execute(
                    '''
                    INSERT OR REPLACE INTO gr_daily_snapshots
                        (snapshot_date, user_id, season_id, season_gr, total_gr, season_ranked_games, total_ranked_games, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        today,
                        uid,
                        user['gr_season_id'] if 'gr_season_id' in user.keys() else current_gr_season()['id'],
                        float(user['season_gr'] or GR_INITIAL) if 'season_gr' in user.keys() else GR_INITIAL,
                        float(user['total_gr'] or GR_INITIAL) if 'total_gr' in user.keys() else GR_INITIAL,
                        int(user['season_ranked_games'] or 0) if 'season_ranked_games' in user.keys() else 0,
                        int(user['total_ranked_games'] or 0) if 'total_ranked_games' in user.keys() else 0,
                        utc_now(),
                    ),
                )
                rows = conn.execute(
                    '''
                    SELECT snapshot_date, season_id, season_gr, total_gr, season_ranked_games, total_ranked_games, created_at
                    FROM gr_daily_snapshots
                    WHERE user_id = ?
                    ORDER BY snapshot_date DESC
                    LIMIT ?
                    ''',
                    (uid, safe_limit),
                ).fetchall()
        conn.commit()
    return [
        {
            'date': row['snapshot_date'],
            'season_id': row['season_id'],
            'season_gr': round(float(row['season_gr'] or GR_INITIAL), 1),
            'total_gr': round(float(row['total_gr'] or GR_INITIAL), 1),
            'season_ranked_games': int(row['season_ranked_games'] or 0),
            'total_ranked_games': int(row['total_ranked_games'] or 0),
            'created_at': row['created_at'],
        }
        for row in reversed(rows)
    ]


def _insert_today_gr_snapshot(conn, row, *, GR_INITIAL: int, current_gr_season: _HostFn, utc_now: _HostFn):
    if row is None:
        return
    season = current_gr_season()
    conn.execute(
        '''
        INSERT OR REPLACE INTO gr_daily_snapshots
            (snapshot_date, user_id, season_id, season_gr, total_gr, season_ranked_games, total_ranked_games, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''',
        (
            datetime.now(timezone.utc).date().isoformat(),
            int(row['id']),
            row['gr_season_id'] if 'gr_season_id' in row.keys() else season['id'],
            float(row['season_gr'] or GR_INITIAL) if 'season_gr' in row.keys() else GR_INITIAL,
            float(row['total_gr'] or GR_INITIAL) if 'total_gr' in row.keys() else GR_INITIAL,
            int(row['season_ranked_games'] or 0) if 'season_ranked_games' in row.keys() else 0,
            int(row['total_ranked_games'] or 0) if 'total_ranked_games' in row.keys() else 0,
            utc_now(),
        ),
    )


def admin_set_user_gr(identifier, scope='season', value=GR_INITIAL, reason='', *, GR_INITIAL: int, _insert_today_gr_snapshot: _HostFn, ensure_current_gr_season_for_conn: _HostFn, find_user_for_admin: _HostFn, get_db_connection: _Connect, row_to_user: _HostFn):
    user = find_user_for_admin(identifier)
    if not user:
        return None, '账号不存在'
    scope_text = str(scope or 'season').strip().lower()
    if scope_text in ('s', 'season', '赛季', 'season_gr'):
        cols = ('season_gr',)
    elif scope_text in ('t', 'total', 'alltime', '总榜', 'total_gr'):
        cols = ('total_gr',)
    elif scope_text in ('both', 'all', '全部', 'both_gr'):
        cols = ('season_gr', 'total_gr')
    else:
        return None, '范围必须是 season、total 或 both'
    try:
        new_value = max(0.0, float(value))
    except (TypeError, ValueError):
        return None, '花阶分必须是数字'
    with get_db_connection() as conn:
        ensure_current_gr_season_for_conn(conn, [user['id']])
        assignments = ', '.join(f'{col} = ?' for col in cols)
        params = [new_value for _ in cols]
        params.extend([GR_INITIAL, new_value, user['id']])
        conn.execute(
            f'''
            UPDATE users
            SET {assignments},
                highest_gr = MAX(COALESCE(highest_gr, ?), ?)
            WHERE id = ?
            ''',
            params,
        )
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        _insert_today_gr_snapshot(conn, row)
        conn.commit()
        return row_to_user(row), None


def admin_adjust_user_gr(identifier, scope='season', delta=0, reason='', *, GR_INITIAL: int, _insert_today_gr_snapshot: _HostFn, admin_set_user_gr: _HostFn, ensure_current_gr_season_for_conn: _HostFn, find_user_for_admin: _HostFn, get_db_connection: _Connect, row_to_user: _HostFn):
    user = find_user_for_admin(identifier)
    if not user:
        return None, '账号不存在'
    try:
        amount = float(delta)
    except (TypeError, ValueError):
        return None, '调整值必须是数字'
    scope_text = str(scope or 'season').strip().lower()
    if scope_text in ('s', 'season', '赛季', 'season_gr'):
        return admin_set_user_gr(identifier, 'season', float(user.get('season_gr') or GR_INITIAL) + amount, reason=reason)
    if scope_text in ('t', 'total', 'alltime', '总榜', 'total_gr'):
        return admin_set_user_gr(identifier, 'total', float(user.get('total_gr') or GR_INITIAL) + amount, reason=reason)
    if scope_text in ('both', 'all', '全部', 'both_gr'):
        with get_db_connection() as conn:
            ensure_current_gr_season_for_conn(conn, [user['id']])
            conn.execute(
                '''
                UPDATE users
                SET season_gr = MAX(0, COALESCE(season_gr, ?) + ?),
                    total_gr = MAX(0, COALESCE(total_gr, ?) + ?),
                    highest_gr = MAX(
                        COALESCE(highest_gr, ?),
                        MAX(0, COALESCE(season_gr, ?) + ?),
                        MAX(0, COALESCE(total_gr, ?) + ?)
                    )
                WHERE id = ?
                ''',
                (GR_INITIAL, amount, GR_INITIAL, amount, GR_INITIAL, GR_INITIAL, amount, GR_INITIAL, amount, user['id']),
            )
            row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
            _insert_today_gr_snapshot(conn, row)
            conn.commit()
            return row_to_user(row), None
    return None, '范围必须是 season、total 或 both'
