"""Economy storage operations with host dependencies supplied by keyword."""

LEGACY_RANKED_SPLIT_CUTOFF_ISO = '2026-09-01T13:56:28Z'  # mirrored from db.py; callers inject the live value

import json
import math
import re
import secrets

from contextlib import closing
from datetime import datetime, timezone
from functools import partial

from .match_account_rebuild import recorded_match_activity_rejection


def _thorn_dew_payload(row_or_user):
    if row_or_user is None:
        return {'free': 0, 'paid': 0, 'total': 0}
    getter = row_or_user.get if isinstance(row_or_user, dict) else row_or_user.__getitem__
    try:
        free = int(getter('thorn_dew_free') or 0)
    except Exception:
        free = 0
    try:
        paid = int(getter('thorn_dew_paid') or 0)
    except Exception:
        paid = 0
    return {'free': free, 'paid': paid, 'total': free + paid}



def _earned_dew_amount_conn(conn, user_id, amount,
    *,
    reward_amount_conn,
):
    return reward_amount_conn(conn, int(user_id), amount)



def _reputation_allows_achievement_conn(conn, user_id,
    *,
    profile_conn,
):
    return profile_conn(conn, int(user_id))['can_achievements']



def get_user_thorn_dew(user_id,
    *,
    get_db_connection,
):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return _thorn_dew_payload(None)
    with get_db_connection() as conn:
        row = conn.execute('SELECT thorn_dew_free, thorn_dew_paid FROM users WHERE id = ?', (uid,)).fetchone()
        return _thorn_dew_payload(row)



def adjust_user_thorn_dew(user_id, free_delta=0, paid_delta=0, reason='', source_type='admin', source_id='', admin_username='', allow_negative=False,
    *,
    adjust_user_golden_dew,
    get_db_connection,
    row_to_user,
    scale_dew_gain_conn,
    utc_now,
):
    try:
        uid = int(user_id)
        free_delta = int(free_delta or 0)
        paid_delta = int(paid_delta or 0)
    except (TypeError, ValueError):
        return None, '参数无效'
    if free_delta == 0 and paid_delta == 0:
        return None, '调整数量不能为0'
    if paid_delta:
        if free_delta:
            return None, '普通荆露与金露请分开调整'
        golden_delta = int(paid_delta / 100)
        return adjust_user_golden_dew(
            uid, golden_delta, reason=reason, source_type=source_type,
            source_id=source_id, admin_username=admin_username, allow_negative=allow_negative,
        )
    now = utc_now()
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return None, '账号不存在'
        # 荆露获取全局倍率（控制台调控）：仅作用于玩家游戏内正向获取，
        # 管理员直发/补偿/等来源保持原值。
        if (
            free_delta > 0
            and not str(admin_username or '').strip()
            and str(source_type or '') not in {
                'admin_command', 'legacy_compensation', 'afdian', 'afdian_redeem',
            }
        ):
            free_delta = scale_dew_gain_conn(conn, free_delta)
        free_before = int(row['thorn_dew_free'] or 0) if 'thorn_dew_free' in row.keys() else 0
        paid_before = int(row['thorn_dew_paid'] or 0) if 'thorn_dew_paid' in row.keys() else 0
        free_after = free_before + free_delta
        paid_after = paid_before + paid_delta
        if not allow_negative:
            # 正向获取要保留负余额（欠债），只有“扣减”分量才要求结果非负。
            if (free_delta < 0 and free_after < 0) or (paid_delta < 0 and paid_after < 0):
                return None, '余额不足'
        conn.execute(
            'UPDATE users SET thorn_dew_free = ?, thorn_dew_paid = ? WHERE id = ?',
            (free_after, paid_after, uid),
        )
        conn.execute(
            '''
            INSERT INTO user_currency_transactions (
                user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
                balance_free_after, balance_paid_after, admin_username, created_at
            )
            VALUES (?, 'thorn_dew', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                uid,
                free_delta,
                paid_delta,
                str(reason or '')[:300],
                str(source_type or '')[:80],
                str(source_id or '')[:120],
                free_after,
                paid_after,
                str(admin_username or '')[:80],
                now,
            ),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        return row_to_user(row), None



def convert_user_dew(user_id, direction, amount,
    *,
    get_db_connection,
    utc_now,
):
    """双向货币兑换：1 金露 = 100 荆露；1000 荆露 = 1 金露。"""
    try:
        uid = int(user_id)
        value = int(amount or 0)
    except (TypeError, ValueError):
        return None, '数量必须是正整数'
    if direction not in {'golden_to_dew', 'dew_to_golden'}:
        return None, '兑换方向无效'
    if value <= 0:
        return None, '数量必须是正整数'
    if direction == 'dew_to_golden' and value % 1000:
        return None, '荆露数量必须是1000的倍数'
    now = utc_now()
    source_id = f'conversion:{secrets.token_hex(8)}'
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            conn.rollback()
            return None, '账号不存在'
        free_before = int(row['thorn_dew_free'] or 0)
        paid_after = int(row['thorn_dew_paid'] or 0)
        golden_before = int(row['golden_dew'] or 0)
        if direction == 'golden_to_dew':
            if value > golden_before:
                conn.rollback()
                return None, '金露不足'
            spent = value
            received = value * 100
            free_delta = received
            golden_delta = -spent
            reason = f'{spent}金露兑换为{received}荆露'
        else:
            if value > free_before:
                conn.rollback()
                return None, '荆露不足'
            spent = value
            received = value // 1000
            free_delta = -spent
            golden_delta = received
            reason = f'{spent}荆露兑换为{received}金露'
        free_after = free_before + free_delta
        golden_after = golden_before + golden_delta
        # 被花费的一端必须足够；获得的一端允许仍为负余额（先抵欠债）。
        if (free_delta < 0 and free_after < 0) or (golden_delta < 0 and golden_after < 0):
            conn.rollback()
            return None, '余额不足'
        conn.execute(
            'UPDATE users SET thorn_dew_free = ?, thorn_dew_paid = ?, golden_dew = ? WHERE id = ?',
            (free_after, paid_after, golden_after, uid),
        )
        for currency, delta, balance_after in (
            ('thorn_dew', free_delta, free_after),
            ('golden_dew', golden_delta, golden_after),
        ):
            conn.execute(
                '''
                INSERT INTO user_currency_transactions (
                    user_id, currency, free_delta, paid_delta, reason,
                    source_type, source_id, balance_free_after,
                    balance_paid_after, admin_username, created_at
                ) VALUES (?, ?, ?, 0, ?, 'currency_conversion', ?, ?, 0, '', ?)
                ''',
                (uid, currency, delta, reason, source_id, balance_after, now),
            )
        conn.commit()
    return {
        'direction': direction,
        'spent': spent,
        'received': received,
        'source_id': source_id,
    }, None



def spend_user_thorn_dew(user_id, amount, reason='', source_type='spend', source_id='', admin_username='', allow_negative=False,
    *,
    adjust_user_thorn_dew,
    get_user_thorn_dew,
):
    try:
        amount = int(amount or 0)
    except (TypeError, ValueError):
        return None, '数量无效'
    if amount <= 0:
        return None, '数量必须大于0'
    balance = get_user_thorn_dew(user_id)
    if balance['total'] < amount and not allow_negative:
        return None, '荆露不足'
    if allow_negative:
        # 控制台扣款允许欠债，统一从普通荆露扣除，避免拆分债务账户。
        return adjust_user_thorn_dew(
            user_id, free_delta=-amount, reason=reason, source_type=source_type,
            source_id=source_id, admin_username=admin_username, allow_negative=True,
        )
    free_spent = min(balance['free'], amount)
    paid_spent = amount - free_spent
    return adjust_user_thorn_dew(
        user_id,
        free_delta=-free_spent,
        paid_delta=-paid_spent,
        reason=reason,
        source_type=source_type,
        source_id=source_id,
        admin_username=admin_username,
    )



def award_match_thorn_dew(match_id, summary, award_time=None,
    *,
    award_match,
):
    return award_match(match_id, summary, award_time)



def _estimate_match_thorn_dew_awards_for_conn(conn, match_id, summary, award_time=None,
    *,
    settle_conn,
):
    conn.execute('SAVEPOINT pvp_reward_preview')
    try:
        return settle_conn(conn, match_id, summary, award_time)
    finally:
        conn.execute('ROLLBACK TO pvp_reward_preview')
        conn.execute('RELEASE pvp_reward_preview')



def _prepare_match_thorn_dew_summary(conn, row, user_ids, username_key_to_id,
    *,
    _match_player_ids_for_stats,
    _match_winner_user_ids_for_stats,
    _safe_json_loads,
    utc_now,
):
    summary = _safe_json_loads(row['summary_json'], {})
    if not isinstance(summary, dict):
        summary = {}
    summary = dict(summary)
    summary['mode'] = str(row['mode'] or summary.get('mode') or '').strip()
    raw_result = str(row['result'] or summary.get('result') or '').lower()
    summary['result'] = 'draw' if raw_result == 'draw' else ('win' if raw_result in ('win', 'finished') else raw_result)
    summary['winner_index'] = row['winner_index'] if row['winner_index'] is not None else summary.get('winner_index')
    summary['ended_at'] = row['ended_at'] or summary.get('ended_at') or row['started_at'] or summary.get('started_at') or utc_now()
    summary['started_at'] = row['started_at'] or summary.get('started_at') or summary['ended_at']
    summary['duration_seconds'] = row['duration_seconds'] or summary.get('duration_seconds') or 0
    normalized_player_ids, recovered = _match_player_ids_for_stats(conn, row, user_ids, username_key_to_id)
    if normalized_player_ids:
        summary['player_ids'] = normalized_player_ids
    winner_ids, is_draw = _match_winner_user_ids_for_stats(row, summary, normalized_player_ids)
    summary['winner_user_ids'] = sorted(winner_ids)
    if is_draw:
        summary['result'] = 'draw'
        summary['winner_index'] = -1
    return summary, recovered



def backfill_match_thorn_dew_from_matches(dry_run=True, limit=None,
    *,
    _estimate_match_thorn_dew_awards_for_conn,
    _prepare_match_thorn_dew_summary,
    award_match_thorn_dew,
    get_db_connection,
    normalize_username_key,
):
    result = {
        'dry_run': bool(dry_run),
        'matches_seen': 0,
        'matches_awarded': 0,
        'transactions': 0,
        'total_dew': 0,
        'recovered_player_refs': 0,
        'skipped': {},
        'errors': [],
    }
    query = 'SELECT * FROM matches ORDER BY id ASC'
    params = ()
    if limit is not None:
        try:
            limit_int = max(1, int(limit))
            query += ' LIMIT ?'
            params = (limit_int,)
        except (TypeError, ValueError):
            pass
    with get_db_connection() as conn:
        user_columns = {row['name'] for row in conn.execute('PRAGMA table_info(users)').fetchall()}
        user_where = 'WHERE deleted_at IS NULL' if 'deleted_at' in user_columns else ''
        user_rows = conn.execute(f'SELECT id, username FROM users {user_where}').fetchall()
        user_ids = {int(row['id']) for row in user_rows}
        username_key_to_id = {}
        for user_row in user_rows:
            key = normalize_username_key(user_row['username'])
            if key and key not in username_key_to_id:
                username_key_to_id[key] = int(user_row['id'])
        # Finish reading the match snapshot before any reward transaction starts.
        prepared_rows = []
        with closing(conn.execute(query, params)) as rows:
            for row in rows:
                summary, recovered = _prepare_match_thorn_dew_summary(conn, row, user_ids, username_key_to_id)
                result['recovered_player_refs'] += recovered
                award_time = row['ended_at'] or row['started_at'] or summary.get('ended_at') or summary.get('started_at')
                prepared_rows.append((row['id'], award_time, summary))
    estimate_conn = get_db_connection() if dry_run else None
    try:
        for match_id, award_time, summary in prepared_rows:
            result['matches_seen'] += 1
            try:
                if dry_run:
                    award_result = _estimate_match_thorn_dew_awards_for_conn(estimate_conn, match_id, summary, award_time=award_time)
                else:
                    award_result = award_match_thorn_dew(match_id, summary, award_time=award_time)
            except Exception as exc:
                result['errors'].append({'match_id': match_id, 'error': str(exc)})
                continue
            awards = award_result.get('awarded') or []
            if awards:
                result['matches_awarded'] += 1
                result['transactions'] += len(awards)
                result['total_dew'] += sum(int(item.get('amount') or 0) for item in awards)
            else:
                key = str(award_result.get('skipped') or 'already_awarded')
                result['skipped'][key] = result['skipped'].get(key, 0) + 1
    finally:
        if estimate_conn is not None:
            estimate_conn.close()
    return result



def _legacy_match_compensation_skip_reason(summary):
    """Return '' when a pre-split match qualifies for compensation.

    Mirrors pvp_economy.settle_conn() eligibility so the one-time compensation
    only covers matches that the current dew economy itself would reward:
    Phelren AI matches never qualify, and a stored valid_for_stats /
    valid_for_ranking flag of False excludes the match. Matches written before
    the flag existed default to valid.
    """

    if not isinstance(summary, dict):
        return ''
    if bool(summary.get('ai_match')) or str(summary.get('match_kind') or '').strip().lower() == 'phelren':
        return 'phelren_ai_match'
    for key in ('valid_for_stats', 'valid_for_ranking'):
        if key not in summary:
            continue
        value = summary.get(key)
        if isinstance(value, str):
            return 'not_valid' if value.strip().lower() in ('', '0', 'false', 'no') else ''
        return '' if value else 'not_valid'
    return ''



def compensate_legacy_match_thorn_dew(
    dry_run=True,
    *,
    cutoff_iso=LEGACY_RANKED_SPLIT_CUTOFF_ISO,
    per_match=40,
    LEGACY_MATCH_COMPENSATION_REASON,
    LEGACY_MATCH_COMPENSATION_SOURCE_ID,
    LEGACY_RANKED_SPLIT_CUTOFF_ISO,
    _safe_json_loads,
    adjust_user_thorn_dew,
    get_db_connection,
):
    """One-time dew compensation for valid 1v1/2v2 matches before the ranked split."""

    try:
        per_match = max(1, int(per_match))
    except (TypeError, ValueError):
        per_match = 40
    try:
        cutoff = datetime.fromisoformat(
            str(cutoff_iso or LEGACY_RANKED_SPLIT_CUTOFF_ISO)
            .strip()
            .replace('Z', '+00:00')
        )
    except ValueError:
        return {'error': 'cutoff_iso 格式无效'}
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    cutoff_iso_value = cutoff.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    result = {
        'dry_run': bool(dry_run),
        'cutoff_iso': cutoff_iso_value,
        'per_match': per_match,
        'players': 0,
        'matches_counted': 0,
        'total_dew': 0,
        'already_compensated': 0,
        'skipped': {},
        'errors': [],
    }
    with get_db_connection() as conn:
        user_ids = {
            int(row['id'])
            for row in conn.execute(
                'SELECT id FROM users WHERE deleted_at IS NULL'
            ).fetchall()
        }
        match_rows = conn.execute(
            '''SELECT id, mode, ended_at, player_ids_json, summary_json
               FROM matches
               WHERE mode IN ('1v1', '2v2')
                 AND ended_at IS NOT NULL
                 AND ended_at < ?''',
            (cutoff_iso_value,),
        ).fetchall()
    counts = {}
    for row in match_rows:
        try:
            player_ids = json.loads(row['player_ids_json'] or '[]')
        except (TypeError, ValueError, json.JSONDecodeError):
            player_ids = []
        registered = [uid for uid in player_ids if isinstance(uid, int) and uid in user_ids]
        if not registered:
            continue
        skip_reason = _legacy_match_compensation_skip_reason(_safe_json_loads(row['summary_json'], {}))
        if skip_reason:
            result['skipped'][skip_reason] = result['skipped'].get(skip_reason, 0) + 1
            continue
        result['matches_counted'] += 1
        for uid in registered:
            counts[uid] = counts.get(uid, 0) + 1
    if dry_run:
        result['players'] = len(counts)
        result['total_dew'] = sum(count * per_match for count in counts.values())
        return result

    for uid, match_count in sorted(counts.items()):
        amount = match_count * per_match
        try:
            with get_db_connection() as conn:
                already = conn.execute(
                    '''SELECT 1 FROM user_currency_transactions
                       WHERE user_id = ? AND source_type = 'legacy_compensation'
                         AND source_id = ?''',
                    (uid, LEGACY_MATCH_COMPENSATION_SOURCE_ID),
                ).fetchone()
            if already:
                result['already_compensated'] += 1
                continue
            updated, error = adjust_user_thorn_dew(
                uid,
                free_delta=amount,
                reason=LEGACY_MATCH_COMPENSATION_REASON,
                source_type='legacy_compensation',
                source_id=LEGACY_MATCH_COMPENSATION_SOURCE_ID,
                admin_username='adminconsole',
            )
            if error or not updated:
                raise RuntimeError(str(error or 'adjust_user_thorn_dew failed'))
            result['players'] += 1
            result['total_dew'] += amount
        except Exception as exc:
            result['errors'].append({'user_id': uid, 'error': str(exc)})
    return result



def _soft_reset_gr(value,
    *,
    GR_INITIAL,
    GR_SOFT_RESET_MAX,
    GR_SOFT_RESET_MIN,
    GR_SOFT_RESET_RATIO,
):
    try:
        old_value = float(value)
    except (TypeError, ValueError):
        old_value = float(GR_INITIAL)
    reset = GR_INITIAL + (old_value - GR_INITIAL) * GR_SOFT_RESET_RATIO
    return max(GR_SOFT_RESET_MIN, min(GR_SOFT_RESET_MAX, reset))



def _gr_season_period(season_id, fallback_end_at=None,
    *,
    GR_SEASON_TIMEZONE,
    _parse_utc_datetime,
    utc_iso,
):
    season_key = str(season_id or '').strip()
    if season_key == 'S1':
        start = datetime(2026, 7, 1, tzinfo=GR_SEASON_TIMEZONE)
        end = datetime(2026, 8, 1, tzinfo=GR_SEASON_TIMEZONE)
        return utc_iso(start), utc_iso(end)
    matched = re.fullmatch(r'(?:R\d+-)?S(\d{4})(\d{2})', season_key)
    if matched:
        year = int(matched.group(1))
        month = int(matched.group(2))
        if 1 <= month <= 12:
            start = datetime(year, month, 1, tzinfo=GR_SEASON_TIMEZONE)
            if month == 12:
                end = datetime(year + 1, 1, 1, tzinfo=GR_SEASON_TIMEZONE)
            else:
                end = datetime(year, month + 1, 1, tzinfo=GR_SEASON_TIMEZONE)
            return utc_iso(start), utc_iso(end)
    if fallback_end_at:
        end = _parse_utc_datetime(fallback_end_at).astimezone(GR_SEASON_TIMEZONE)
        end = end.replace(day=1, hour=0, minute=0, second=0)
        if end.month == 1:
            start = end.replace(year=end.year - 1, month=12)
        else:
            start = end.replace(month=end.month - 1)
        return utc_iso(start), utc_iso(end)
    return None, None



def _gr_season_valid_match_counts_for_conn(
    conn,
    user_ids,
    season_id,
    fallback_end_at=None,
    *,
    GR_RANKED_ERA,
    RANKING_MIN_ACTIONS_PER_SIDE,
    RANKING_MIN_DURATION_SECONDS,
    _gr_season_period,
    _match_has_action_counts_for_stats,
    _match_player_ids_for_stats,
    _match_side_action_counts_for_stats,
    _safe_json_loads,
    normalize_username_key,
):
    target_ids = set()
    for value in user_ids or []:
        try:
            target_ids.add(int(value))
        except (TypeError, ValueError):
            pass
    counts = {uid: 0 for uid in target_ids}
    if not target_ids:
        return counts
    start_at, end_at = _gr_season_period(season_id, fallback_end_at=fallback_end_at)
    if not start_at or not end_at:
        return counts

    user_rows = conn.execute('SELECT id, username FROM users').fetchall()
    all_user_ids = {int(row['id']) for row in user_rows}
    username_key_to_id = {}
    for row in user_rows:
        key = normalize_username_key(row['username'])
        if key and key not in username_key_to_id:
            username_key_to_id[key] = int(row['id'])
    activity_rejection = partial(
        recorded_match_activity_rejection,
        get_min_duration_seconds=lambda: RANKING_MIN_DURATION_SECONDS,
        get_min_actions_per_side=lambda: RANKING_MIN_ACTIONS_PER_SIDE,
        has_action_counts=_match_has_action_counts_for_stats,
        side_action_counts=_match_side_action_counts_for_stats,
    )
    # Select eligible row IDs before reading the larger match summaries.
    rows = conn.execute(
        '''
        SELECT *
        FROM matches
        WHERE id IN (
            SELECT id
            FROM matches
            WHERE (
                ended_at >= ? AND ended_at < ?
            ) OR (
                (ended_at IS NULL OR ended_at = '')
                AND started_at >= ? AND started_at < ?
            )
        )
        ORDER BY id ASC
        ''',
        (start_at, end_at, start_at, end_at),
    )
    with closing(rows):
        for row in rows:
            summary = _safe_json_loads(row['summary_json'], {})
            if str(season_id or '').startswith(f'{GR_RANKED_ERA}-'):
                if str(summary.get('match_type') or '').lower() != 'ranked':
                    continue
            result = str(row['result'] or summary.get('result') or '').lower()
            if result not in ('win', 'draw', 'finished'):
                continue
            if activity_rejection(summary, row=row):
                continue
            player_ids, _ = _match_player_ids_for_stats(
                conn,
                row,
                all_user_ids,
                username_key_to_id,
            )
            for uid in set(player_ids) & target_ids:
                counts[uid] += 1
    return counts



def _gr_season_activity_random():
    return secrets.randbits(53) / float(1 << 53)



def _calculate_gr_season_activity_reward(season_gr, random_value,
    *,
    GR_INITIAL,
    GR_SEASON_ACTIVITY_REWARD_CAP,
):
    """Calculate the previous season's activity reward in whole hundreds.

    The input random value is sampled once per account and season, persisted in
    ``gr_season_activity_rewards``, and then reused by every retry. Keeping this
    function pure makes the curve, clamping, rounding, and cap independently
    testable without consuming a second random value.
    """
    try:
        x = max(0.0, float(season_gr))
    except (TypeError, ValueError):
        x = float(GR_INITIAL)
    try:
        random_factor = float(random_value)
    except (TypeError, ValueError):
        random_factor = 0.0
    if not math.isfinite(random_factor):
        random_factor = 0.0
    random_factor = max(0.0, min(1.0, random_factor))
    low_rating_curve = math.pow(1.0098, x - 100.0) if x <= 800.0 else 0.0
    try:
        high_rating_curve = 10.0 * x - 7000.0 + math.pow(1.02, x - 890.0)
    except OverflowError:
        return GR_SEASON_ACTIVITY_REWARD_CAP
    raw_reward = 200.0 * random_factor * random_factor + max(
        low_rating_curve,
        high_rating_curve,
    )
    if not math.isfinite(raw_reward) or raw_reward >= GR_SEASON_ACTIVITY_REWARD_CAP:
        return GR_SEASON_ACTIVITY_REWARD_CAP
    reward = 100 * int(math.ceil(raw_reward / 100.0))
    return max(0, min(GR_SEASON_ACTIVITY_REWARD_CAP, reward))



def _award_gr_season_activity_reward_for_conn(
    conn,
    user_id,
    previous_season_id,
    season_id,
    old_gr,
    valid_matches,
    created_at,
    *,
    GR_SEASON_ACTIVITY_MIN_VALID_MATCHES,
    _calculate_gr_season_activity_reward,
    _currency_source_exists,
    _earned_dew_amount_conn,
    _gr_season_activity_random,
    scale_dew_gain_conn,
):
    try:
        uid = int(user_id)
        old_value = float(old_gr)
        match_count = max(0, int(valid_matches))
    except (TypeError, ValueError):
        return 0
    previous_key = str(previous_season_id or '').strip()
    if not previous_key or match_count < GR_SEASON_ACTIVITY_MIN_VALID_MATCHES:
        return 0

    reward_row = conn.execute(
        '''
        SELECT random_value, reward_dew
        FROM gr_season_activity_rewards
        WHERE user_id = ? AND season_id = ?
        ''',
        (uid, previous_key),
    ).fetchone()
    if reward_row is None:
        random_value = _gr_season_activity_random()
        reward = _calculate_gr_season_activity_reward(old_value, random_value)
        reward = _earned_dew_amount_conn(conn, uid, reward)
        conn.execute(
            '''
            INSERT INTO gr_season_activity_rewards (
                user_id, season_id, next_season_id, season_gr, valid_matches,
                random_value, reward_dew, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                uid,
                previous_key,
                str(season_id or ''),
                old_value,
                match_count,
                random_value,
                reward,
                created_at,
            ),
        )
    else:
        reward = max(0, int(reward_row['reward_dew'] or 0))
    if reward <= 0:
        return 0
    if _currency_source_exists(conn, uid, 'season_activity_reward', previous_key):
        return 0
    # 荆露获取全局倍率（控制台调控）
    reward = scale_dew_gain_conn(conn, reward)
    if reward <= 0:
        return 0
    user = conn.execute(
        'SELECT thorn_dew_free, thorn_dew_paid FROM users WHERE id = ?',
        (uid,),
    ).fetchone()
    if user is None:
        return 0
    free_before = int(user['thorn_dew_free'] or 0)
    paid_balance = int(user['thorn_dew_paid'] or 0)
    free_after = free_before + reward
    conn.execute(
        'UPDATE users SET thorn_dew_free = ? WHERE id = ?',
        (free_after, uid),
    )
    conn.execute(
        '''
        INSERT INTO user_currency_transactions (
            user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
            balance_free_after, balance_paid_after, admin_username, created_at
        )
        VALUES (?, 'thorn_dew', ?, 0, ?, 'season_activity_reward', ?, ?, ?, '', ?)
        ''',
        (
            uid,
            reward,
            (
                f'赛季活跃奖励：{previous_key}'
                f'（有效对局{match_count}，结算花阶分{old_value:.1f}）'
            ),
            previous_key,
            free_after,
            paid_balance,
            created_at,
        ),
    )
    return reward



def ensure_current_gr_season_for_conn(conn, user_ids=None,
    *,
    GR_INITIAL,
    GR_RANKED_ERA,
    _award_gr_season_activity_reward_for_conn,
    _gr_season_valid_match_counts_for_conn,
    _soft_reset_gr,
    current_gr_season,
    utc_now,
):
    season = current_gr_season()
    params = []
    # 已注销账号不参与赛季迁移/发奖：发奖链路的 account_integrity 对
    # deleted_at 账号抛 USER_NOT_FOUND，会让排行榜等全量触发点整体 500
    # （GS-281/GS-273：93 个注销号卡死 /api/leaderboard）
    conditions = ['deleted_at IS NULL']
    if user_ids:
        safe_ids = []
        for value in user_ids:
            try:
                safe_ids.append(int(value))
            except (TypeError, ValueError):
                pass
        if safe_ids:
            conditions.append(f"id IN ({','.join(['?'] * len(safe_ids))})")
            params = safe_ids
    if not params:
        # 全表扫描分支（user_ids 缺失或全为非法值）：先由 SQL 排除已迁移到
        # 当前赛季的账号，减少读取行数；Python 侧 pending_rows 过滤与后续
        # 迁移/发奖/快照逻辑保持原样，NULL/空串/旧赛季语义不变。
        conditions.append("COALESCE(gr_season_id, '') != ?")
        params = [season['id']]
    where = f"WHERE {' AND '.join(conditions)}"
    rows = conn.execute(
        f'''
        SELECT id, season_gr, total_gr, highest_gr,
               season_ranked_games, total_ranked_games, gr_season_id
        FROM users
        {where}
        ''',
        params,
    ).fetchall()
    pending_rows = [
        row
        for row in rows
        if str(row['gr_season_id'] or '') != season['id']
    ]
    valid_match_counts = {}
    rows_by_previous_season = {}
    for row in pending_rows:
        previous_season_id = str(row['gr_season_id'] or '')
        rows_by_previous_season.setdefault(previous_season_id, []).append(int(row['id']))
    for previous_season_id, season_user_ids in rows_by_previous_season.items():
        valid_match_counts.update(
            _gr_season_valid_match_counts_for_conn(
                conn,
                season_user_ids,
                previous_season_id,
                fallback_end_at=season.get('starts_at'),
            )
        )
    now = utc_now()
    for row in pending_rows:
        previous_season_id = str(row['gr_season_id'] or '')
        old_gr = float(row['season_gr']) if row['season_gr'] is not None else float(GR_INITIAL)
        entering_ranked_era = (
            str(season.get('id') or '').startswith(f'{GR_RANKED_ERA}-')
            and not previous_season_id.startswith(f'{GR_RANKED_ERA}-')
        )
        if entering_ranked_era:
            conn.execute(
                '''
                INSERT OR IGNORE INTO gr_rating_archives (
                    user_id, era_id, season_id, season_gr, total_gr, highest_gr,
                    season_ranked_games, total_ranked_games, archived_at
                )
                VALUES (?, 'legacy', ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    row['id'],
                    previous_season_id or 'legacy',
                    old_gr,
                    float(row['total_gr'] or GR_INITIAL),
                    float(row['highest_gr'] or GR_INITIAL),
                    int(row['season_ranked_games'] or 0),
                    int(row['total_ranked_games'] or 0),
                    now,
                ),
            )
            new_gr = old_gr
            conn.execute(
                '''
                UPDATE users
                SET gr_season_id = ?
                WHERE id = ?
                ''',
                (season['id'], row['id']),
            )
        else:
            new_gr = _soft_reset_gr(old_gr)
            conn.execute(
                '''
                UPDATE users
                SET season_gr = ?,
                    season_ranked_games = 0,
                    gr_season_id = ?
                WHERE id = ?
                ''',
                (new_gr, season['id'], row['id']),
            )
        _award_gr_season_activity_reward_for_conn(
            conn,
            row['id'],
            previous_season_id,
            season['id'],
            old_gr,
            valid_match_counts.get(int(row['id']), 0),
            now,
        )
        conn.execute(
            '''
            INSERT OR REPLACE INTO gr_daily_snapshots
                (snapshot_date, user_id, season_id, season_gr, total_gr, season_ranked_games, total_ranked_games, created_at)
            SELECT ?, id, ?, season_gr, total_gr, season_ranked_games, total_ranked_games, ?
            FROM users
            WHERE id = ?
            ''',
            (datetime.now(timezone.utc).date().isoformat(), season['id'], now, row['id']),
        )
    return season
