"""管理台账号/举报处理查询存储：账号列表、账号详情、对局摘要与举报风险筛查。

SQL 文本、排序、分页、容错、返回结构、异常与迁移前 db.py 实现逐字一致。
宿主连接、时钟、排序常量与辅助函数全部由调用方以关键字端口注入；
本模块只依赖标准库，不 import db/app。
"""

import json
import re
import sqlite3
from collections.abc import Callable
from datetime import timedelta
from sqlite3 import Connection
from typing import Any


_Connect = Callable[[], Connection]
_JsonLoader = Callable[[Any, Any], Any]
_HostFn = Callable[..., Any]


def list_admin_users(query='', sort='last_login_at', order='desc', limit=30, offset=0, deleted=None,
                     reputation_min=None, reputation_max=None, *, ADMIN_USER_DEW_SORTS: set[str], ADMIN_USER_GOLDEN_SORTS: set[str], ADMIN_USER_SORTS: dict[str, str], _apply_dew_stats: _HostFn, _dew_stats_for_users: _HostFn, get_db_connection: _Connect, row_to_admin_user: _HostFn, sanitize_username: _HostFn, utc_iso: _HostFn, utc_now_dt: _HostFn):
    """管理台账号列表/搜索。deleted=None 不过滤（含注销号，输出里带标记）；
    True 只列注销号（account restore 补全用）；False 只列正常号。
    reputation_min/max：举报处理页的信誉分范围筛选（0-100）。"""
    sort_key = str(sort or 'last_login_at')
    sort_expr = ADMIN_USER_SORTS.get(sort_key, ADMIN_USER_SORTS['last_login_at'])
    direction = 'ASC' if str(order or '').lower() == 'asc' else 'DESC'
    try:
        safe_limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        safe_limit = 30
    try:
        safe_offset = max(0, int(offset))
    except (TypeError, ValueError):
        safe_offset = 0

    name = sanitize_username(query)
    conditions = []
    params = []
    if name:
        conditions.append('(username_lower LIKE ? OR player_id LIKE ?)')
        params.extend([f'%{name.lower()}%', f'%{str(query or "").strip().upper()}%'])
    for bound, op in ((reputation_min, '>='), (reputation_max, '<=')):
        if bound is None:
            continue
        try:
            value = max(0, min(100, int(bound)))
        except (TypeError, ValueError):
            continue
        conditions.append(f'reputation {op} ?')
        params.append(value)
    if deleted is True:
        conditions.append('deleted_at IS NOT NULL')
    elif deleted is False:
        conditions.append('deleted_at IS NULL')
    where = ('WHERE ' + ' AND '.join(conditions)) if conditions else ''

    null_rank = 'CASE WHEN last_login_at IS NULL THEN 1 ELSE 0 END'
    if sort_key == 'last_login_at' and direction == 'DESC':
        order_clause = f'{null_rank} ASC, {sort_expr} {direction}, id DESC'
    elif sort_key == 'last_login_at':
        order_clause = f'{null_rank} ASC, {sort_expr} {direction}, id ASC'
    else:
        order_clause = f'{sort_expr} {direction}, id DESC'

    select_clause = 'users.*'
    from_clause = 'users'
    query_params = list(params)
    dew_sorted = sort_key in ADMIN_USER_DEW_SORTS
    golden_sorted = sort_key in ADMIN_USER_GOLDEN_SORTS
    currency_sorted = dew_sorted or golden_sorted
    if currency_sorted:
        # 排序和分页都必须作用于汇总结果，不能只排列当前页的账号。
        now_dt = utc_now_dt()
        cutoff_7d = utc_iso(now_dt - timedelta(days=7))
        cutoff_30d = utc_iso(now_dt - timedelta(days=30))
        select_clause += '''
            , COALESCE(dew_sort.dew_earned_total, 0) AS dew_earned_total
            , COALESCE(dew_sort.dew_daily_avg_7d, 0) AS dew_daily_avg_7d
            , COALESCE(dew_sort.dew_daily_avg_30d, 0) AS dew_daily_avg_30d
            , COALESCE(dew_sort.golden_dew_earned_total, 0) AS golden_dew_earned_total
            , COALESCE(dew_sort.golden_dew_daily_avg_7d, 0) AS golden_dew_daily_avg_7d
            , COALESCE(dew_sort.golden_dew_daily_avg_30d, 0) AS golden_dew_daily_avg_30d
        '''
        from_clause += '''
            LEFT JOIN (
                SELECT user_id,
                       SUM(CASE WHEN currency = 'thorn_dew' AND free_delta > 0 THEN free_delta ELSE 0 END)
                         + SUM(CASE WHEN currency = 'thorn_dew' AND paid_delta > 0 THEN paid_delta ELSE 0 END) AS dew_earned_total,
                       ROUND((
                           SUM(CASE WHEN currency = 'thorn_dew' AND created_at >= ? AND free_delta > 0 THEN free_delta ELSE 0 END)
                           + SUM(CASE WHEN currency = 'thorn_dew' AND created_at >= ? AND paid_delta > 0 THEN paid_delta ELSE 0 END)
                       ) / 7.0, 2) AS dew_daily_avg_7d,
                       ROUND((
                           SUM(CASE WHEN currency = 'thorn_dew' AND created_at >= ? AND free_delta > 0 THEN free_delta ELSE 0 END)
                           + SUM(CASE WHEN currency = 'thorn_dew' AND created_at >= ? AND paid_delta > 0 THEN paid_delta ELSE 0 END)
                       ) / 30.0, 2) AS dew_daily_avg_30d,
                       SUM(CASE WHEN currency = 'golden_dew' AND free_delta > 0 THEN free_delta ELSE 0 END)
                         + SUM(CASE WHEN currency = 'golden_dew' AND paid_delta > 0 THEN paid_delta ELSE 0 END) AS golden_dew_earned_total,
                       ROUND((
                           SUM(CASE WHEN currency = 'golden_dew' AND created_at >= ? AND free_delta > 0 THEN free_delta ELSE 0 END)
                           + SUM(CASE WHEN currency = 'golden_dew' AND created_at >= ? AND paid_delta > 0 THEN paid_delta ELSE 0 END)
                       ) / 7.0, 2) AS golden_dew_daily_avg_7d,
                       ROUND((
                           SUM(CASE WHEN currency = 'golden_dew' AND created_at >= ? AND free_delta > 0 THEN free_delta ELSE 0 END)
                           + SUM(CASE WHEN currency = 'golden_dew' AND created_at >= ? AND paid_delta > 0 THEN paid_delta ELSE 0 END)
                       ) / 30.0, 2) AS golden_dew_daily_avg_30d
                FROM user_currency_transactions
                GROUP BY user_id
            ) AS dew_sort ON dew_sort.user_id = users.id
        '''
        query_params = [
            cutoff_7d, cutoff_7d, cutoff_30d, cutoff_30d,
            cutoff_7d, cutoff_7d, cutoff_30d, cutoff_30d,
        ] + query_params

    with get_db_connection() as conn:
        total = conn.execute(f'SELECT COUNT(*) FROM users {where}', params).fetchone()[0]
        rows = conn.execute(
            f'''
            SELECT {select_clause}
            FROM {from_clause}
            {where}
            ORDER BY {order_clause}
            LIMIT ? OFFSET ?
            ''',
            query_params + [safe_limit, safe_offset],
        ).fetchall()
        users = [row_to_admin_user(row) for row in rows]
        if currency_sorted:
            dew_stats = {
                int(row['id']): {
                    'dew_earned_total': row['dew_earned_total'],
                    'dew_daily_avg_7d': row['dew_daily_avg_7d'],
                    'dew_daily_avg_30d': row['dew_daily_avg_30d'],
                    'golden_dew_earned_total': row['golden_dew_earned_total'],
                    'golden_dew_daily_avg_7d': row['golden_dew_daily_avg_7d'],
                    'golden_dew_daily_avg_30d': row['golden_dew_daily_avg_30d'],
                }
                for row in rows
            }
        else:
            dew_stats = _dew_stats_for_users(conn, [user['id'] for user in users])
        _apply_dew_stats(users, dew_stats)
    return {
        'users': users,
        'total': total,
        'limit': safe_limit,
        'offset': safe_offset,
        'sort': sort_key if sort_key in ADMIN_USER_SORTS else 'last_login_at',
        'order': 'asc' if direction == 'ASC' else 'desc',
    }


def _match_winner_keys(row, player_names, summary, *, _match_projection: Any, normalize_username_key: _HostFn):
    return _match_projection.match_winner_keys(
        row, player_names, summary, normalize_username_key=normalize_username_key,
    )


def _match_result_for_username(row, username, player_names, summary, *, _match_projection: Any, _match_winner_keys: _HostFn, normalize_username_key: _HostFn):
    return _match_projection.match_result_for_username(
        row, username, player_names, summary,
        normalize_username_key=normalize_username_key, winner_keys_for_match=_match_winner_keys,
    )


def _match_result_for_user(row, perspective_user_id=None, perspective_username=None, player_names=None, player_ids=None, summary=None, *, _match_projection: Any, _match_result_for_username: _HostFn):
    return _match_projection.match_result_for_user(
        row, perspective_user_id, perspective_username, player_names, player_ids, summary,
        result_for_username=_match_result_for_username,
    )


def _row_to_match_summary(row, perspective_username=None, perspective_user_id=None, *, _match_projection: Any, _match_result_for_user: _HostFn, _safe_json_loads: _JsonLoader):
    return _match_projection.row_to_match_summary(
        row, perspective_username, perspective_user_id,
        safe_json_loads=_safe_json_loads, result_for_user=_match_result_for_user,
    )


def get_admin_user_detail(user_id, match_limit=30, *, _apply_dew_stats: _HostFn, _dew_stats_for_users: _HostFn, _row_to_match_summary: _HostFn, _safe_json_loads: _JsonLoader, get_db_connection: _Connect, normalize_username_key: _HostFn, row_to_admin_user: _HostFn):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    try:
        safe_match_limit = max(1, min(int(match_limit), 100))
    except (TypeError, ValueError):
        safe_match_limit = 30
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return None
        user = row_to_admin_user(row)
        _apply_dew_stats([user], _dew_stats_for_users(conn, [uid]))
        link_group = conn.execute(
            '''
            SELECT g.id, g.status, g.risk_score
            FROM account_link_groups g
            JOIN account_link_members m ON m.group_id = g.id
            WHERE m.user_id = ? AND m.status = 'active'
              AND g.status IN ('confirmed', 'appealed')
            ORDER BY g.id DESC
            LIMIT 1
            ''',
            (uid,),
        ).fetchone()
        linked_group = None
        if link_group is not None:
            members = conn.execute(
                '''
                SELECT u.id, u.username
                FROM account_link_members m
                JOIN users u ON u.id = m.user_id
                WHERE m.group_id = ? AND m.status = 'active'
                  AND m.user_id != ?
                ORDER BY m.user_id
                ''',
                (link_group['id'], uid),
            ).fetchall()
            linked_group = {
                'group_id': link_group['id'],
                'status': link_group['status'],
                'risk_score': int(link_group['risk_score'] or 0),
                'members': [
                    {'id': int(member['id']), 'username': str(member['username'])}
                    for member in members
                ],
            }
        id_pattern = f'%{uid}%'
        name_pattern = f'%"{user["username"]}"%'
        candidate_rows = conn.execute(
            '''
            SELECT * FROM matches
            WHERE player_ids_json LIKE ? OR player_names_json LIKE ?
            ORDER BY id DESC
            LIMIT ?
            ''',
            (id_pattern, name_pattern, safe_match_limit * 5),
        ).fetchall()
        matches = []
        user_key = normalize_username_key(user['username'])
        for match in candidate_rows:
            ids = _safe_json_loads(match['player_ids_json'] if 'player_ids_json' in match.keys() else '[]', [])
            names = _safe_json_loads(match['player_names_json'], [])
            has_id = False
            for value in ids:
                try:
                    if int(value) == uid:
                        has_id = True
                        break
                except (TypeError, ValueError):
                    continue
            has_name = any(normalize_username_key(name) == user_key for name in names)
            if has_id or has_name:
                matches.append(match)
            if len(matches) >= safe_match_limit:
                break
    return {
        'user': user,
        'matches': [_row_to_match_summary(match, perspective_username=user['username'], perspective_user_id=uid) for match in matches],
        'linked_group': linked_group,
    }


def _match_row_json(row, *, _safe_json_loads: _JsonLoader):
    return _safe_json_loads(row['summary_json'] if row and 'summary_json' in row.keys() else '{}', {})


def _match_player_names(row, summary=None, *, _safe_json_loads: _JsonLoader):
    if row is None:
        return []
    names = _safe_json_loads(row['player_names_json'], [])
    if not names and isinstance(summary, dict):
        names = summary.get('players') or summary.get('player_names') or []
    return [str(name or '') for name in names if str(name or '').strip()]


def _match_player_ids(row, summary=None, *, _safe_json_loads: _JsonLoader):
    if row is None:
        return []
    ids = _safe_json_loads(row['player_ids_json'] if 'player_ids_json' in row.keys() else '[]', [])
    if not ids and isinstance(summary, dict):
        ids = summary.get('player_ids') or []
    result = []
    for value in ids:
        try:
            result.append(int(value))
        except (TypeError, ValueError):
            continue
    return result


def _user_ip_summary_for_ids(conn, user_ids, limit_per_user=4):
    result = {}
    for uid in user_ids:
        try:
            safe_uid = int(uid)
        except (TypeError, ValueError):
            continue
        rows = conn.execute(
            '''
            SELECT ip, MAX(created_at) AS last_seen_at, COUNT(*) AS count
            FROM user_ip_events
            WHERE user_id = ?
            GROUP BY ip
            ORDER BY last_seen_at DESC
            LIMIT ?
            ''',
            (safe_uid, max(1, min(int(limit_per_user or 4), 8))),
        ).fetchall()
        result[safe_uid] = [
            {'ip': row['ip'], 'last_seen_at': row['last_seen_at'], 'count': int(row['count'] or 0)}
            for row in rows
        ]
    return result


def _assess_match_risk(conn, row, *, RANKING_MIN_DURATION_SECONDS: int, _match_player_ids: _HostFn, _match_player_names: _HostFn, _match_row_json: _HostFn, _user_ip_summary_for_ids: _HostFn):
    summary = _match_row_json(row)
    players = _match_player_names(row, summary)
    player_ids = _match_player_ids(row, summary)
    flags = []
    score = 0
    duration = int(row['duration_seconds'] or summary.get('duration_seconds') or summary.get('duration') or 0)
    rounds = int(row['rounds'] or summary.get('rounds') or summary.get('round') or 0)
    raw_result = str(row['result'] or summary.get('result') or '').lower()
    summary_text = json.dumps(summary, ensure_ascii=False).lower() if isinstance(summary, dict) else ''

    if not bool(summary.get('valid_for_ranking', True)):
        score += 2
        flags.append({
            'code': 'ranking_invalid',
            'label': '不计分对局',
            'detail': str(summary.get('ranking_invalid_reason') or '摘要标记为不计分'),
        })
    if ('surrender' in raw_result or 'surrender' in summary_text or '投降' in raw_result or '投降' in summary_text) and (duration <= 90 or rounds <= 3):
        score += 3
        flags.append({
            'code': 'early_surrender',
            'label': '早期投降',
            'detail': f'时长 {duration}s，回合 {rounds}',
        })
    if duration and duration < RANKING_MIN_DURATION_SECONDS:
        score += 1
        flags.append({
            'code': 'short_match',
            'label': '对局过短',
            'detail': f'{duration}s',
        })

    ip_by_user = _user_ip_summary_for_ids(conn, player_ids, limit_per_user=5)
    ip_owners = {}
    for uid, ips in ip_by_user.items():
        for item in ips:
            ip = item.get('ip')
            if ip:
                ip_owners.setdefault(ip, []).append(uid)
    shared_ips = [
        {'ip': ip, 'user_ids': owners}
        for ip, owners in ip_owners.items()
        if len(set(owners)) >= 2
    ]
    if shared_ips:
        score += 4
        flags.append({
            'code': 'shared_ip',
            'label': '同 IP 参赛',
            'detail': '、'.join(item['ip'] for item in shared_ips[:3]),
        })

    return {
        'score': score,
        'level': 3 if score >= 6 else (2 if score >= 3 else (1 if score > 0 else 0)),
        'flags': flags,
        'ip_by_user': ip_by_user,
        'shared_ips': shared_ips,
        'players': players,
        'player_ids': player_ids,
    }


def _handling_match_to_dict(conn, row, *, _assess_match_risk: _HostFn, _row_to_match_summary: _HostFn):
    base = _row_to_match_summary(row)
    risk = _assess_match_risk(conn, row)
    base.update({
        'replay_id': row['replay_id'] if 'replay_id' in row.keys() else None,
        'replay_size': row['replay_size'] if 'replay_size' in row.keys() else None,
        'risk_score': risk['score'],
        'risk_level': risk['level'],
        'risk_flags': risk['flags'],
        'ip_by_user': risk['ip_by_user'],
        'shared_ips': risk['shared_ips'],
    })
    return base


def _handling_candidate_user_ids(token, like, *, get_db_connection: _Connect):
    """把处理台搜索词解析成用户 id（精确用户名/玩家号 + IP 命中）。

    命中时可以用 ``match_participants`` 索引查这名玩家的对局，避免
    ``summary_json LIKE`` 全表扫描（冷缓存实测 3.2s）。解析不到就返回空，
    调用方回退到原来的模糊匹配。
    """
    token_text = str(token or '').strip()
    if not token_text:
        return []
    ids = []
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                'SELECT id FROM users WHERE username_lower = ? OR player_id = ? LIMIT 20',
                (token_text.lower(), token_text),
            ).fetchall()
            ids.extend(int(row['id']) for row in rows)
            if re.search(r'[\d:.]', token_text):
                ip_rows = conn.execute(
                    '''
                    SELECT DISTINCT user_id FROM user_ip_events
                    WHERE ip LIKE ?
                    LIMIT 80
                    ''',
                    (like,),
                ).fetchall()
                ids.extend(int(row['user_id']) for row in ip_rows)
    except sqlite3.OperationalError:
        return []
    return list(dict.fromkeys(ids))


def search_handling_matches(query='', mode='', risk='all', limit=30, offset=0, *, _handling_candidate_user_ids: _HostFn, _handling_match_to_dict: _HostFn, get_db_connection: _Connect):
    try:
        safe_limit = max(1, min(int(limit or 30), 50))
    except (TypeError, ValueError):
        safe_limit = 30
    try:
        safe_offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        safe_offset = 0
    token = str(query or '').strip()
    mode_token = str(mode or '').strip()
    risk_token = str(risk or 'all').strip().lower()
    params = []
    join_params = []
    join_sql = ''
    where = []
    # Replay-number search has always matched the newest replay of a match.
    # Start at that number and check for a later replay in the same index range.
    latest_replay_match = '''m.id = (
        SELECT numbered.match_id FROM match_replays numbered
        WHERE numbered.id = ? AND NOT EXISTS (
            SELECT 1 FROM match_replays later
            WHERE later.match_id = numbered.match_id AND later.id > numbered.id
        )
    )'''
    if mode_token and mode_token != 'all':
        where.append('m.mode = ?')
        params.append(mode_token)
    if token:
        replay_match = re.fullmatch(r'[Rr]-?(\d+)', token)
        numeric = None
        try:
            numeric = int(replay_match.group(1) if replay_match else token)
        except (TypeError, ValueError):
            numeric = None
        like = f'%{token}%'
        candidate_ids = _handling_candidate_user_ids(token, like)
        if candidate_ids:
            # 命中玩家：JOIN match_participants（按 user_id 索引）只读该玩家的对局。
            placeholders = ','.join('?' for _ in candidate_ids)
            join_sql = (
                'JOIN match_participants hp ON hp.match_id = m.id '
                f'AND hp.user_id IN ({placeholders})'
            )
            join_params.extend(candidate_ids)
            if numeric is not None:
                where.append(f'(m.id = ? OR {latest_replay_match})')
                params.extend([numeric, numeric])
        else:
            clauses = [
                'm.player_names_json LIKE ?',
                'm.player_ids_json LIKE ?',
                'm.summary_json LIKE ?',
                'm.mode LIKE ?',
            ]
            token_params = [like, like, like, like]
            if numeric is not None:
                clauses.extend(['m.id = ?', latest_replay_match])
                token_params.extend([numeric, numeric])
            where.append('(' + ' OR '.join(clauses) + ')')
            params.extend(token_params)
    # Moderation search should only review ranked, human, official-mod matches.
    where.append(
        "COALESCE(json_extract(m.summary_json, '$.match_type'), 'ranked') <> 'casual'"
    )
    where.append(
        "COALESCE(json_extract(m.summary_json, '$.ai_match'), 0) = 0"
        " AND COALESCE(json_extract(m.summary_json, '$.match_kind'), '') <> 'phelren'"
    )
    where.append(
        "(m.mod_source IS NULL"
        " OR LOWER(TRIM(m.mod_source)) IN ('', 'official'))"
    )
    where_sql = ('WHERE ' + ' AND '.join(where)) if where else ''
    query_params = join_params + params
    with get_db_connection() as conn:
        total_row = conn.execute(
            f'''
            SELECT COUNT(*) FROM matches m
            {join_sql}
            {where_sql}
            ''',
            query_params,
        ).fetchone()
        rows = conn.execute(
            f'''
            SELECT m.*, rr.id AS replay_id, rr.replay_size
            FROM matches m
            LEFT JOIN match_replays rr ON rr.id = (
                SELECT newest.id FROM match_replays newest
                WHERE newest.match_id = m.id
                ORDER BY newest.id DESC LIMIT 1
            )
            {join_sql}
            {where_sql}
            ORDER BY m.id DESC
            LIMIT ? OFFSET ?
            ''',
            query_params + [safe_limit * (3 if risk_token in {'risk', 'flagged'} else 1), safe_offset],
        ).fetchall()
        items = [_handling_match_to_dict(conn, row) for row in rows]
    if risk_token in {'risk', 'flagged'}:
        items = [item for item in items if int(item.get('risk_score') or 0) > 0][:safe_limit]
    else:
        items = items[:safe_limit]
    return {
        'items': items,
        'total': int(total_row[0] if total_row else len(items)),
        'limit': safe_limit,
        'offset': safe_offset,
        'risk': risk_token,
    }
