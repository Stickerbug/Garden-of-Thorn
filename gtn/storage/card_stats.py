"""Card draft, opening-event and average-round statistics storage.

SQLite card-draft and opening-event statistics, the match-derived win rebuilds,
average-round aggregates and the dew-per-user aggregates, using caller-provided
database and clock callables following the other gtn.storage modules. Behaviour,
SQL text, merge/mode/scope/sort semantics and payload keys match the previous
db.py implementation exactly.
"""

from datetime import timedelta
from typing import Any, Callable


CARD_DRAFT_STAT_SORTS = {
    'mode': 'mode',
    'card_id': 'card_id',
    'shown_count': 'shown_count',
    'picked_count': 'picked_count',
    'pick_rate': 'CASE WHEN shown_count > 0 THEN CAST(picked_count AS REAL) / shown_count ELSE 0 END',
    'picked_games': 'picked_games',
    'win_games': 'win_games',
    'draw_games': 'draw_games',
    'card_win_rate': 'CASE WHEN picked_count > 0 THEN CAST(win_games AS REAL) / picked_count ELSE 0 END',
    'winner_pick_rate': 'winner_pick_rate',
    'updated_at': 'updated_at',
}


OPENING_EVENT_STAT_SORTS = {
    'mode': 'mode',
    'event_id': 'event_id',
    'shown_count': 'shown_count',
    'picked_count': 'picked_count',
    'pick_rate': 'CASE WHEN shown_count > 0 THEN CAST(picked_count AS REAL) / shown_count ELSE 0 END',
    'picked_games': 'picked_games',
    'win_games': 'win_games',
    'draw_games': 'draw_games',
    'event_win_rate': 'CASE WHEN picked_games > 0 THEN CAST(win_games AS REAL) / picked_games ELSE 0 END',
    'winner_pick_rate': 'winner_pick_rate',
    'updated_at': 'updated_at',
}


CARD_DRAFT_STATS_SPECIAL_MODES = ('reality', 'fancy', 'ordered')


CARD_DRAFT_STATS_QUEUE_MODES = ('ranked', 'original', *CARD_DRAFT_STATS_SPECIAL_MODES)


def card_draft_stats_mode_key(mode):
    """接受旧版 1v1/2v2 及附加对局类型的统计模式键。"""
    text = str(mode or '').strip().lower()
    if text in ('1v1', '2v2'):
        return text
    base, separator, suffix = text.partition(':')
    if not separator or base not in ('1v1', '2v2') or not suffix:
        return ''
    if suffix in ('ranked', 'original'):
        return f'{base}:{suffix}'
    tokens = suffix.split('+')
    if not tokens or len(set(tokens)) != len(tokens) or any(token not in CARD_DRAFT_STATS_SPECIAL_MODES for token in tokens):
        return ''
    ordered = [token for token in CARD_DRAFT_STATS_SPECIAL_MODES if token in tokens]
    return f"{base}:{'+'.join(ordered)}"


def _card_draft_stats_mode_clause(mode):
    """返回模式筛选 SQL；特殊模式组合分别计入每一个启用的模式。"""
    key = str(mode or '').strip().lower()
    if key in ('1v1', '2v2'):
        return '(mode = ? OR mode LIKE ?)', [key, f'{key}:%']
    if key in ('ranked', 'original'):
        return 'mode LIKE ?', [f'%:{key}']
    if key in CARD_DRAFT_STATS_SPECIAL_MODES:
        return 'mode LIKE ?', [f'%{key}%']
    return '', []


def _card_draft_stats_mode_from_summary(summary, fallback_mode=''):
    """从历史对局摘要恢复统计模式；缺少新字段时保留旧版混合口径。"""
    base = str(fallback_mode or summary.get('mode') or '').strip().lower()
    if base not in ('1v1', '2v2'):
        return ''
    canonical = str(summary.get('match_mode') or '').strip().lower()
    match_type = str(summary.get('match_type') or '').strip().lower()
    special_modes = summary.get('special_modes')
    has_special_metadata = special_modes is not None or any(
        f'{special}_mode' in summary or special in summary
        for special in CARD_DRAFT_STATS_SPECIAL_MODES
    )
    if not canonical and not match_type and 'ranked' not in summary and not has_special_metadata:
        return base
    if canonical.startswith('ranked_') or match_type == 'ranked' or summary.get('ranked') is True:
        return f'{base}:ranked'
    special_set = {str(value).strip().lower() for value in special_modes or []} if isinstance(special_modes, (list, tuple, set)) else set()
    active = []
    for special in CARD_DRAFT_STATS_SPECIAL_MODES:
        if special in special_set or summary.get(f'{special}_mode') is True or summary.get(special) is True:
            active.append(special)
    return card_draft_stats_mode_key(f"{base}:{'+'.join(active) if active else 'original'}")


def record_card_draft_pick(mode, option_ids, picked_id, rank_tier=0, *, get_db_connection: Callable[..., Any], current_week_start: Callable[..., Any], utc_now: Callable[..., Any]):
    mode_key = card_draft_stats_mode_key(mode)
    if not mode_key:
        return False
    picked = str(picked_id or '').strip()
    try:
        rank_value = max(0, int(rank_tier or 0))
    except (TypeError, ValueError):
        rank_value = 0
    counts = {}
    for raw_id in option_ids or []:
        card_id = str(raw_id or '').strip()
        if not card_id:
            continue
        counts[card_id] = counts.get(card_id, 0) + 1
    if not counts or not picked:
        return False
    now = utc_now()
    week_start = current_week_start()
    with get_db_connection() as conn:
        for card_id, shown_inc in counts.items():
            picked_inc = 1 if card_id == picked else 0
            conn.execute(
                '''
                INSERT INTO card_draft_stats (mode, rank_tier, card_id, shown_count, picked_count, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(mode, rank_tier, card_id) DO UPDATE SET
                    shown_count = shown_count + excluded.shown_count,
                    picked_count = picked_count + excluded.picked_count,
                    updated_at = excluded.updated_at
                ''',
                (mode_key, rank_value, card_id, int(shown_inc), int(picked_inc), now),
            )
            conn.execute(
                '''
                INSERT INTO card_draft_stats_weekly (week_start, mode, rank_tier, card_id, shown_count, picked_count, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(week_start, mode, rank_tier, card_id) DO UPDATE SET
                    shown_count = shown_count + excluded.shown_count,
                    picked_count = picked_count + excluded.picked_count,
                    updated_at = excluded.updated_at
                ''',
                (week_start, mode_key, rank_value, card_id, int(shown_inc), int(picked_inc), now),
            )
        conn.commit()
    return True


def record_card_draft_counts(mode, card_counts, rank_tier=0, *, get_db_connection: Callable[..., Any], current_week_start: Callable[..., Any], utc_now: Callable[..., Any]):
    mode_key = card_draft_stats_mode_key(mode)
    if not mode_key or not isinstance(card_counts, dict):
        return False
    try:
        rank_value = max(0, int(rank_tier or 0))
    except (TypeError, ValueError):
        rank_value = 0
    rows = []
    for raw_id, counts in card_counts.items():
        card_id = str(raw_id or '').strip()
        if not card_id:
            continue
        if isinstance(counts, dict):
            shown_inc = counts.get('shown', 0)
            picked_inc = counts.get('picked', 0)
        else:
            try:
                shown_inc, picked_inc = counts
            except Exception:
                continue
        try:
            shown_inc = int(shown_inc or 0)
            picked_inc = int(picked_inc or 0)
        except (TypeError, ValueError):
            continue
        if shown_inc <= 0 and picked_inc <= 0:
            continue
        rows.append((card_id, shown_inc, picked_inc))
    if not rows:
        return False
    now = utc_now()
    week_start = current_week_start()
    with get_db_connection() as conn:
        conn.executemany(
            '''
            INSERT INTO card_draft_stats (mode, rank_tier, card_id, shown_count, picked_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(mode, rank_tier, card_id) DO UPDATE SET
                shown_count = shown_count + excluded.shown_count,
                picked_count = picked_count + excluded.picked_count,
                updated_at = excluded.updated_at
            ''',
            [(mode_key, rank_value, card_id, shown_inc, picked_inc, now) for card_id, shown_inc, picked_inc in rows],
        )
        conn.executemany(
            '''
            INSERT INTO card_draft_stats_weekly (week_start, mode, rank_tier, card_id, shown_count, picked_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(week_start, mode, rank_tier, card_id) DO UPDATE SET
                shown_count = shown_count + excluded.shown_count,
                picked_count = picked_count + excluded.picked_count,
                updated_at = excluded.updated_at
            ''',
            [(week_start, mode_key, rank_value, card_id, shown_inc, picked_inc, now) for card_id, shown_inc, picked_inc in rows],
        )
        conn.commit()
    return True


def record_opening_event_pick_counts(mode, event_counts, *, get_db_connection: Callable[..., Any], current_week_start: Callable[..., Any], utc_now: Callable[..., Any]):
    mode_key = card_draft_stats_mode_key(mode)
    if not mode_key or not isinstance(event_counts, dict):
        return False
    rows = []
    for raw_id, counts in event_counts.items():
        event_id = str(raw_id or '').strip()
        if not event_id:
            continue
        if isinstance(counts, dict):
            shown_inc = counts.get('shown', 0)
            picked_inc = counts.get('picked', 0)
        else:
            try:
                shown_inc, picked_inc = counts
            except Exception:
                continue
        try:
            shown_inc = int(shown_inc or 0)
            picked_inc = int(picked_inc or 0)
        except (TypeError, ValueError):
            continue
        if shown_inc <= 0 and picked_inc <= 0:
            continue
        rows.append((event_id, shown_inc, picked_inc))
    if not rows:
        return False
    now = utc_now()
    week_start = current_week_start()
    with get_db_connection() as conn:
        conn.executemany(
            '''
            INSERT INTO opening_event_pick_stats (mode, event_id, shown_count, picked_count, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(mode, event_id) DO UPDATE SET
                shown_count = shown_count + excluded.shown_count,
                picked_count = picked_count + excluded.picked_count,
                updated_at = excluded.updated_at
            ''',
            [(mode_key, event_id, shown_inc, picked_inc, now) for event_id, shown_inc, picked_inc in rows],
        )
        conn.executemany(
            '''
            INSERT INTO opening_event_pick_stats_weekly (week_start, mode, event_id, shown_count, picked_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(week_start, mode, event_id) DO UPDATE SET
                shown_count = shown_count + excluded.shown_count,
                picked_count = picked_count + excluded.picked_count,
                updated_at = excluded.updated_at
            ''',
            [(week_start, mode_key, event_id, shown_inc, picked_inc, now) for event_id, shown_inc, picked_inc in rows],
        )
        conn.commit()
    return True


def record_opening_event_win_result(mode, player_event_ids, winner_indices=None, result='finished', *, get_db_connection: Callable[..., Any], current_week_start: Callable[..., Any], utc_now: Callable[..., Any]):
    mode_key = card_draft_stats_mode_key(mode)
    if not mode_key or not isinstance(player_event_ids, (list, tuple)):
        return False
    winner_set = set()
    for raw_idx in winner_indices or []:
        try:
            winner_set.add(int(raw_idx))
        except (TypeError, ValueError):
            continue
    is_draw = str(result or '').lower() == 'draw'
    rows = {}
    for pidx, raw_event_id in enumerate(player_event_ids):
        event_id = str(raw_event_id or '').strip()
        if not event_id or event_id.lower() == 'none':
            continue
        picked_inc, win_inc, draw_inc = rows.get(event_id, (0, 0, 0))
        picked_inc += 1
        if is_draw:
            draw_inc += 1
        elif pidx in winner_set:
            win_inc += 1
        rows[event_id] = (picked_inc, win_inc, draw_inc)
    if not rows:
        return False
    now = utc_now()
    week_start = current_week_start()
    with get_db_connection() as conn:
        conn.executemany(
            '''
            INSERT INTO opening_event_win_stats (mode, event_id, picked_games, win_games, draw_games, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(mode, event_id) DO UPDATE SET
                picked_games = picked_games + excluded.picked_games,
                win_games = win_games + excluded.win_games,
                draw_games = draw_games + excluded.draw_games,
                updated_at = excluded.updated_at
            ''',
            [
                (mode_key, event_id, picked_inc, win_inc, draw_inc, now)
                for event_id, (picked_inc, win_inc, draw_inc) in rows.items()
            ],
        )
        conn.executemany(
            '''
            INSERT INTO opening_event_win_stats_weekly (week_start, mode, event_id, picked_games, win_games, draw_games, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(week_start, mode, event_id) DO UPDATE SET
                picked_games = picked_games + excluded.picked_games,
                win_games = win_games + excluded.win_games,
                draw_games = draw_games + excluded.draw_games,
                updated_at = excluded.updated_at
            ''',
            [
                (week_start, mode_key, event_id, picked_inc, win_inc, draw_inc, now)
                for event_id, (picked_inc, win_inc, draw_inc) in rows.items()
            ],
        )
        conn.commit()
    return True


def record_card_draft_win_result(mode, player_card_ids, winner_indices=None, result='finished', player_rank_tiers=None, *, get_db_connection: Callable[..., Any], current_week_start: Callable[..., Any], utc_now: Callable[..., Any]):
    mode_key = card_draft_stats_mode_key(mode)
    if not mode_key:
        return False
    if not isinstance(player_card_ids, (list, tuple)):
        return False
    winner_set = set()
    for raw_idx in winner_indices or []:
        try:
            winner_set.add(int(raw_idx))
        except (TypeError, ValueError):
            continue
    is_draw = str(result or '').lower() == 'draw'
    rank_tiers = player_rank_tiers if isinstance(player_rank_tiers, (list, tuple)) else []
    rows = {}
    for pidx, raw_cards in enumerate(player_card_ids):
        try:
            rank_value = max(0, int(rank_tiers[pidx] or 0)) if pidx < len(rank_tiers) else 0
        except (TypeError, ValueError):
            rank_value = 0
        card_copies = {}
        for raw_id in raw_cards or []:
            card_id = str(raw_id or '').strip()
            if card_id:
                card_copies[card_id] = card_copies.get(card_id, 0) + 1
        for card_id, copies in card_copies.items():
            picked_inc, win_inc, draw_inc = rows.get((rank_value, card_id), (0, 0, 0))
            # 抽到局数按玩家×卡牌×对局去重；胜利按实际获胜的卡牌副本数累计。
            picked_inc += 1
            if is_draw:
                draw_inc += 1
            elif pidx in winner_set:
                win_inc += copies
            rows[(rank_value, card_id)] = (picked_inc, win_inc, draw_inc)
    if not rows:
        return False
    now = utc_now()
    week_start = current_week_start()
    with get_db_connection() as conn:
        conn.executemany(
            '''
            INSERT INTO card_draft_win_stats (mode, rank_tier, card_id, picked_games, win_games, draw_games, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(mode, rank_tier, card_id) DO UPDATE SET
                picked_games = picked_games + excluded.picked_games,
                win_games = win_games + excluded.win_games,
                draw_games = draw_games + excluded.draw_games,
                updated_at = excluded.updated_at
            ''',
            [
                (mode_key, rank_value, card_id, picked_inc, win_inc, draw_inc, now)
                for (rank_value, card_id), (picked_inc, win_inc, draw_inc) in rows.items()
            ],
        )
        conn.executemany(
            '''
            INSERT INTO card_draft_win_stats_weekly (week_start, mode, rank_tier, card_id, picked_games, win_games, draw_games, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(week_start, mode, rank_tier, card_id) DO UPDATE SET
                picked_games = picked_games + excluded.picked_games,
                win_games = win_games + excluded.win_games,
                draw_games = draw_games + excluded.draw_games,
                updated_at = excluded.updated_at
            ''',
            [
                (week_start, mode_key, rank_value, card_id, picked_inc, win_inc, draw_inc, now)
                for (rank_value, card_id), (picked_inc, win_inc, draw_inc) in rows.items()
            ],
        )
        conn.commit()
    return True


def _match_draft_card_ids_by_player(summary):
    if not isinstance(summary, dict):
        return []
    candidates = (
        summary.get('draft_card_ids_by_player'),
        summary.get('player_draft_cards'),
        summary.get('draft_picks'),
    )
    for value in candidates:
        if isinstance(value, list):
            rows = []
            for raw_cards in value:
                if isinstance(raw_cards, (list, tuple, set)):
                    rows.append([str(card_id).strip() for card_id in raw_cards if str(card_id or '').strip()])
                else:
                    rows.append([])
            if rows:
                return rows
        if isinstance(value, dict):
            rows = []
            for idx in range(4):
                raw_cards = value.get(idx, value.get(str(idx), []))
                if isinstance(raw_cards, (list, tuple, set)):
                    rows.append([str(card_id).strip() for card_id in raw_cards if str(card_id or '').strip()])
                else:
                    rows.append([])
            while rows and not rows[-1]:
                rows.pop()
            if rows:
                return rows
    return []


def _match_winner_player_indices_for_card_stats(row, summary):
    raw_result = str(row['result'] or summary.get('result') or '').lower()
    if raw_result == 'draw':
        return [], True
    explicit = summary.get('winner_player_indices')
    if isinstance(explicit, list):
        indices = []
        for value in explicit:
            try:
                indices.append(int(value))
            except (TypeError, ValueError):
                pass
        if indices:
            return indices, False
    try:
        winner_index = int(row['winner_index']) if row['winner_index'] is not None else int(summary.get('winner_index'))
    except (TypeError, ValueError):
        winner_index = None
    if winner_index is None or winner_index < 0:
        return [], True
    mode = str(row['mode'] or summary.get('mode') or '').lower()
    if mode == '2v2':
        return {0: [0, 1], 1: [2, 3]}.get(winner_index, []), False
    return [winner_index], False


def _match_player_rank_tiers_for_card_stats(summary, player_count):
    """读取对局时的段位快照；没有快照的旧对局保留未知段位 0。"""
    raw_tiers = summary.get('player_rank_tiers')
    tiers = list(raw_tiers) if isinstance(raw_tiers, list) else []
    if not tiers:
        player_ids = summary.get('player_ids') or []
        rank_before = ((summary.get('gr_result') or {}).get('rank') or {}).get('before') or {}
        for uid in player_ids[:player_count]:
            entry = rank_before.get(str(uid), {}) if uid is not None else {}
            tiers.append(entry.get('tier_index', 0) if isinstance(entry, dict) else 0)
    result = []
    for pidx in range(player_count):
        try:
            tier = max(0, int(tiers[pidx] or 0)) if pidx < len(tiers) else 0
        except (TypeError, ValueError):
            tier = 0
        result.append(tier)
    return result


def rebuild_card_draft_win_stats_from_matches(*, get_db_connection: Callable[..., Any], week_start_for_iso: Callable[..., Any], utc_now: Callable[..., Any], _safe_json_loads: Callable[..., Any]):
    """Rebuild card win-rate stats from persisted match summaries.

    Only summaries that include draft_card_ids_by_player/player_draft_cards can
    be reconstructed. This intentionally does not touch card_draft_stats, which
    stores shown/picked counts.
    """
    now = utc_now()
    totals = {}
    weekly_totals = {}
    with get_db_connection() as conn:
        rows = conn.execute('SELECT * FROM matches ORDER BY id ASC').fetchall()
        scanned_matches = len(rows)
        counted_matches = 0
        skipped_matches = 0
        for row in rows:
            mode = str(row['mode'] or '').strip()
            if mode not in ('1v1', '2v2'):
                skipped_matches += 1
                continue
            raw_result = str(row['result'] or '').lower()
            if raw_result not in ('win', 'draw', 'finished'):
                skipped_matches += 1
                continue
            week_start = week_start_for_iso(row['ended_at'] or row['started_at'])
            summary = _safe_json_loads(row['summary_json'], {})
            mode = _card_draft_stats_mode_from_summary(summary, mode)
            player_cards = _match_draft_card_ids_by_player(summary)
            if not player_cards:
                skipped_matches += 1
                continue
            winner_indices, is_draw = _match_winner_player_indices_for_card_stats(row, summary)
            winner_set = set(winner_indices)
            rank_tiers = _match_player_rank_tiers_for_card_stats(summary, len(player_cards))
            added = False
            for pidx, raw_cards in enumerate(player_cards):
                card_copies = {}
                for card_id in raw_cards:
                    card_id = str(card_id or '').strip()
                    if card_id:
                        card_copies[card_id] = card_copies.get(card_id, 0) + 1
                if not card_copies:
                    continue
                rank_value = rank_tiers[pidx]
                added = True
                for card_id, copies in card_copies.items():
                    key = (mode, rank_value, card_id)
                    picked, wins, draws = totals.get(key, (0, 0, 0))
                    picked += 1
                    if is_draw:
                        draws += 1
                    elif pidx in winner_set:
                        wins += copies
                    totals[key] = (picked, wins, draws)
                    weekly_key = (week_start, mode, rank_value, card_id)
                    week_picked, week_wins, week_draws = weekly_totals.get(weekly_key, (0, 0, 0))
                    week_picked += 1
                    if is_draw:
                        week_draws += 1
                    elif pidx in winner_set:
                        week_wins += copies
                    weekly_totals[weekly_key] = (week_picked, week_wins, week_draws)
            if added:
                counted_matches += 1
            else:
                skipped_matches += 1
        conn.execute('DELETE FROM card_draft_win_stats')
        conn.execute('DELETE FROM card_draft_win_stats_weekly')
        if totals:
            conn.executemany(
                '''
                INSERT INTO card_draft_win_stats (mode, rank_tier, card_id, picked_games, win_games, draw_games, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ''',
                [
                    (mode, rank_value, card_id, picked, wins, draws, now)
                    for (mode, rank_value, card_id), (picked, wins, draws) in totals.items()
                ],
            )
        if weekly_totals:
            conn.executemany(
                '''
                INSERT INTO card_draft_win_stats_weekly (week_start, mode, rank_tier, card_id, picked_games, win_games, draw_games, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                [
                    (week_start, mode, rank_value, card_id, picked, wins, draws, now)
                    for (week_start, mode, rank_value, card_id), (picked, wins, draws) in weekly_totals.items()
                ],
            )
        conn.commit()
    return {
        'matches': scanned_matches,
        'counted_matches': counted_matches,
        'skipped_matches': skipped_matches,
        'cards': len(totals),
        'picked_games': sum(value[0] for value in totals.values()),
        'win_games': sum(value[1] for value in totals.values()),
        'draw_games': sum(value[2] for value in totals.values()),
        'weekly_cards': len(weekly_totals),
    }


def rebuild_opening_event_win_stats_from_matches(*, get_db_connection: Callable[..., Any], week_start_for_iso: Callable[..., Any], utc_now: Callable[..., Any], _safe_json_loads: Callable[..., Any]):
    """Rebuild opening-event win stats from persisted match summaries.

    与 rebuild_card_draft_win_stats_from_matches 同口径：只重建
    opening_event_win_stats(_weekly)（picked/win/draw 计数），不触碰
    opening_event_pick_stats（shown/picked 次数）。
    """
    now = utc_now()
    totals = {}
    weekly_totals = {}
    with get_db_connection() as conn:
        rows = conn.execute('SELECT * FROM matches ORDER BY id ASC').fetchall()
        scanned_matches = len(rows)
        counted_matches = 0
        skipped_matches = 0
        for row in rows:
            mode = str(row['mode'] or '').strip()
            if mode not in ('1v1', '2v2'):
                skipped_matches += 1
                continue
            raw_result = str(row['result'] or '').lower()
            if raw_result not in ('win', 'draw', 'finished'):
                skipped_matches += 1
                continue
            week_start = week_start_for_iso(row['ended_at'] or row['started_at'])
            summary = _safe_json_loads(row['summary_json'], {})
            mode = _card_draft_stats_mode_from_summary(summary, mode)
            event_ids = summary.get('opening_event_ids_by_player')
            if not isinstance(event_ids, (list, tuple)) or not event_ids:
                skipped_matches += 1
                continue
            winner_indices, is_draw = _match_winner_player_indices_for_card_stats(row, summary)
            winner_set = set(winner_indices)
            added = False
            for pidx, raw_event_id in enumerate(event_ids):
                event_id = str(raw_event_id or '').strip()
                if not event_id or event_id.lower() == 'none':
                    continue
                added = True
                key = (mode, event_id)
                picked, wins, draws = totals.get(key, (0, 0, 0))
                picked += 1
                if is_draw:
                    draws += 1
                elif pidx in winner_set:
                    wins += 1
                totals[key] = (picked, wins, draws)
                weekly_key = (week_start, mode, event_id)
                week_picked, week_wins, week_draws = weekly_totals.get(weekly_key, (0, 0, 0))
                week_picked += 1
                if is_draw:
                    week_draws += 1
                elif pidx in winner_set:
                    week_wins += 1
                weekly_totals[weekly_key] = (week_picked, week_wins, week_draws)
            if added:
                counted_matches += 1
            else:
                skipped_matches += 1
        conn.execute('DELETE FROM opening_event_win_stats')
        conn.execute('DELETE FROM opening_event_win_stats_weekly')
        if totals:
            conn.executemany(
                'INSERT INTO opening_event_win_stats (mode, event_id, picked_games, win_games, draw_games, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?)',
                [
                    (mode, event_id, picked, wins, draws, now)
                    for (mode, event_id), (picked, wins, draws) in totals.items()
                ],
            )
        if weekly_totals:
            conn.executemany(
                'INSERT INTO opening_event_win_stats_weekly (week_start, mode, event_id, picked_games, win_games, draw_games, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?)',
                [
                    (week_start, mode, event_id, picked, wins, draws, now)
                    for (week_start, mode, event_id), (picked, wins, draws) in weekly_totals.items()
                ],
            )
        conn.commit()
    return {
        'matches': scanned_matches,
        'counted_matches': counted_matches,
        'skipped_matches': skipped_matches,
        'events': len(totals),
        'weekly_events': len(weekly_totals),
    }


def list_card_draft_stats(mode='', sort='pick_rate', order='desc', limit=300, offset=0, merge_modes=False, scope='total', week_start=None, winner_only=False, card_ids=None, rank_min=None, rank_max=None, *, get_db_connection: Callable[..., Any], week_start_for_iso: Callable[..., Any]):
    mode_key = str(mode or '').strip()
    # 卡牌 ID 白名单（卡牌统计按模组筛选用）；空集合表示选中模组没有任何卡牌。
    card_id_filter = None
    if card_ids is not None:
        card_id_filter = sorted({str(c or '').strip() for c in card_ids if str(c or '').strip()})
        if not card_id_filter:
            return {
                'items': [], 'total': 0, 'limit': max(1, min(int(limit or 300), 1000)),
                'offset': max(0, int(offset or 0)),
                'sort': sort if sort in CARD_DRAFT_STAT_SORTS else 'pick_rate',
                'order': 'asc' if str(order or '').lower() == 'asc' else 'desc',
                'merge_modes': bool(merge_modes),
                'scope': 'week' if str(scope or '').lower() in ('week', 'weekly') else 'total',
                'card_filter': True,
            }
    sort_key = str(sort or 'pick_rate')
    sort_expr = CARD_DRAFT_STAT_SORTS.get(sort_key, CARD_DRAFT_STAT_SORTS['pick_rate'])
    direction = 'ASC' if str(order or '').lower() == 'asc' else 'DESC'
    try:
        safe_limit = max(1, min(int(limit), 1000))
    except (TypeError, ValueError):
        safe_limit = 300
    try:
        safe_offset = max(0, int(offset))
    except (TypeError, ValueError):
        safe_offset = 0
    merge = bool(merge_modes)
    mode_filter = mode_key.strip().lower()
    mode_condition, mode_condition_params = _card_draft_stats_mode_clause(mode_filter)
    mode_where = f'WHERE {mode_condition}' if mode_condition else ''
    mode_params = list(mode_condition_params)
    scope_key = 'week' if str(scope or '').lower() in ('week', 'weekly') else 'total'
    draft_table = 'card_draft_stats_weekly' if scope_key == 'week' else 'card_draft_stats'
    win_table = 'card_draft_win_stats_weekly' if scope_key == 'week' else 'card_draft_win_stats'
    winner_filter = bool(winner_only)
    selected_week = week_start_for_iso(week_start) if scope_key == 'week' else ''
    if scope_key == 'week':
        week_clause = 'week_start = ?'
        if mode_condition:
            mode_where = f'WHERE {week_clause} AND {mode_condition}'
            mode_params = [selected_week] + mode_condition_params
        else:
            mode_where = f'WHERE {week_clause}'
            mode_params = [selected_week]
    if card_id_filter is not None:
        # 卡牌白名单子句：与模式/周筛选 AND 组合（merge 分支的两个 CTE 复用同一组参数）。
        card_clause = f'card_id IN ({",".join(["?"] * len(card_id_filter))})'
        if mode_where:
            mode_where = f'{mode_where} AND {card_clause}'
            mode_params = mode_params + card_id_filter
        else:
            mode_where = f'WHERE {card_clause}'
            mode_params = list(card_id_filter)
    rank_bounds = None
    if rank_min is not None or rank_max is not None:
        try:
            lo = max(0, int(rank_min if rank_min is not None else rank_max))
        except (TypeError, ValueError):
            lo = 0
        try:
            hi = max(0, int(rank_max if rank_max is not None else rank_min))
        except (TypeError, ValueError):
            hi = 0
        if hi < lo:
            lo, hi = hi, lo
        rank_bounds = (lo, hi)
        rank_clause = f'rank_tier BETWEEN ? AND ?'
        if mode_where:
            mode_where = f'{mode_where} AND {rank_clause}'
            mode_params = mode_params + [lo, hi]
        else:
            mode_where = f'WHERE {rank_clause}'
            mode_params = [lo, hi]
    order_clause = f'{sort_expr} {direction}, shown_count DESC, card_id ASC'
    with get_db_connection() as conn:
        # 胜者选取率分母（2026-10-14 修正）：该模式/范围内的胜者选取总量
        # SUM(win_games)——旧公式 win_games/picked_count 分子分母口径混杂（局数/
        # 选取次数），数值上退化为重复的胜率列。只按 模式+周 过滤（卡牌/段位
        # 筛选不影响分母：占比始终相对全体胜者）。
        winner_pool_where = ''
        winner_pool_params = []
        if scope_key == 'week':
            winner_pool_where = 'WHERE week_start = ?'
            winner_pool_params = [selected_week]
            if mode_condition:
                winner_pool_where += f' AND {mode_condition}'
                winner_pool_params += mode_condition_params
        elif mode_condition:
            winner_pool_where = f'WHERE {mode_condition}'
            winner_pool_params = list(mode_condition_params)
        total_winner_picks = 0
        try:
            total_winner_picks = int(conn.execute(
                f'SELECT COALESCE(SUM(win_games), 0) FROM {win_table} {winner_pool_where}',
                winner_pool_params,
            ).fetchone()[0] or 0)
        except Exception:
            total_winner_picks = 0
        if merge:
            base_query = f'''
                WITH draft AS (
                    SELECT
                        'merged' AS mode,
                        card_id,
                        SUM(shown_count) AS shown_count,
                        SUM(picked_count) AS picked_count,
                        MAX(updated_at) AS updated_at
                    FROM {draft_table}
                    {mode_where}
                    GROUP BY card_id
                ),
                wins AS (
                    SELECT
                        'merged' AS mode,
                        card_id,
                        SUM(picked_games) AS picked_games,
                        SUM(win_games) AS win_games,
                        SUM(draw_games) AS draw_games,
                        MAX(updated_at) AS win_updated_at
                    FROM {win_table}
                    {mode_where}
                    GROUP BY card_id
                )
                SELECT
                    {'wins.mode' if winner_filter else 'draft.mode'} AS mode,
                    {'wins.card_id' if winner_filter else 'draft.card_id'} AS card_id,
                    COALESCE(draft.shown_count, 0) AS shown_count,
                    COALESCE(draft.picked_count, 0) AS picked_count,
                    COALESCE(draft.updated_at, '') AS updated_at,
                    COALESCE(wins.picked_games, 0) AS picked_games,
                    COALESCE(wins.win_games, 0) AS win_games,
                    COALESCE(wins.draw_games, 0) AS draw_games,
                    COALESCE(wins.win_updated_at, '') AS win_updated_at,
                    CASE WHEN COALESCE(draft.shown_count, 0) > 0 THEN CAST(COALESCE(draft.picked_count, 0) AS REAL) / draft.shown_count * 100 ELSE 0 END AS pick_rate,
                    CASE WHEN COALESCE(draft.picked_count, 0) > 0 THEN CAST(wins.win_games AS REAL) / draft.picked_count * 100 ELSE 0 END AS card_win_rate,
                    CASE WHEN COALESCE(wins.win_games, 0) > 0 AND {total_winner_picks} > 0 THEN CAST(wins.win_games AS REAL) / {total_winner_picks} * 100 ELSE 0 END AS winner_pick_rate
                FROM {'wins LEFT JOIN draft ON draft.card_id = wins.card_id WHERE wins.win_games > 0' if winner_filter else 'draft LEFT JOIN wins ON wins.card_id = draft.card_id'}
            '''
            if winner_filter:
                count_query = f'''
                    SELECT COUNT(*) FROM (
                        SELECT card_id FROM {win_table}
                        {mode_where}
                        GROUP BY card_id
                        HAVING SUM(win_games) > 0
                    )
                '''
            else:
                count_query = f'SELECT COUNT(DISTINCT card_id) FROM {draft_table} {mode_where}'
            total = conn.execute(count_query, mode_params).fetchone()[0]
            rows = conn.execute(
                f'''
                SELECT * FROM ({base_query})
                ORDER BY {order_clause}
                LIMIT ? OFFSET ?
                ''',
                mode_params + mode_params + [safe_limit, safe_offset],
            ).fetchall()
        else:
            draft_mode_where = mode_where.replace('week_start', 'draft.week_start').replace('mode', 'draft.mode').replace('card_id', 'draft.card_id')
            if winner_filter:
                wins_mode_where = mode_where.replace('week_start', 'wins.week_start').replace('mode', 'wins.mode').replace('card_id', 'wins.card_id')
                winner_where = f'{wins_mode_where} AND wins.win_games > 0' if wins_mode_where else 'WHERE wins.win_games > 0'
                base_query = f'''
                    SELECT
                        wins.mode,
                        wins.card_id,
                        COALESCE(draft.shown_count, 0) AS shown_count,
                        COALESCE(draft.picked_count, 0) AS picked_count,
                        COALESCE(draft.updated_at, '') AS updated_at,
                        COALESCE(wins.picked_games, 0) AS picked_games,
                        COALESCE(wins.win_games, 0) AS win_games,
                        COALESCE(wins.draw_games, 0) AS draw_games,
                        COALESCE(wins.updated_at, '') AS win_updated_at,
                        CASE WHEN COALESCE(draft.shown_count, 0) > 0 THEN CAST(COALESCE(draft.picked_count, 0) AS REAL) / draft.shown_count * 100 ELSE 0 END AS pick_rate,
                        CASE WHEN COALESCE(draft.picked_count, 0) > 0 THEN CAST(wins.win_games AS REAL) / draft.picked_count * 100 ELSE 0 END AS card_win_rate,
                        CASE WHEN COALESCE(wins.win_games, 0) > 0 AND {total_winner_picks} > 0 THEN CAST(wins.win_games AS REAL) / {total_winner_picks} * 100 ELSE 0 END AS winner_pick_rate
                    FROM {win_table} AS wins
                    LEFT JOIN {draft_table} AS draft
                        ON draft.mode = wins.mode AND draft.card_id = wins.card_id
                        {'AND draft.week_start = wins.week_start' if scope_key == 'week' else ''}
                    {winner_where}
                '''
            else:
                base_query = f'''
                    SELECT
                        draft.mode,
                        draft.card_id,
                        draft.shown_count,
                        draft.picked_count,
                        draft.updated_at,
                        COALESCE(wins.picked_games, 0) AS picked_games,
                        COALESCE(wins.win_games, 0) AS win_games,
                        COALESCE(wins.draw_games, 0) AS draw_games,
                        COALESCE(wins.updated_at, '') AS win_updated_at,
                        CASE WHEN draft.shown_count > 0 THEN CAST(draft.picked_count AS REAL) / draft.shown_count * 100 ELSE 0 END AS pick_rate,
                        CASE WHEN COALESCE(draft.picked_count, 0) > 0 THEN CAST(wins.win_games AS REAL) / draft.picked_count * 100 ELSE 0 END AS card_win_rate,
                        CASE WHEN COALESCE(wins.win_games, 0) > 0 AND {total_winner_picks} > 0 THEN CAST(wins.win_games AS REAL) / {total_winner_picks} * 100 ELSE 0 END AS winner_pick_rate
                    FROM {draft_table} AS draft
                    LEFT JOIN {win_table} AS wins
                        ON wins.mode = draft.mode AND wins.card_id = draft.card_id
                        {'AND wins.week_start = draft.week_start' if scope_key == 'week' else ''}
                    {draft_mode_where}
                '''
            total = conn.execute(f'SELECT COUNT(*) FROM ({base_query})', mode_params).fetchone()[0]
            rows = conn.execute(
                f'''
                SELECT * FROM ({base_query})
                ORDER BY {order_clause}
                LIMIT ? OFFSET ?
                ''',
                mode_params + [safe_limit, safe_offset],
            ).fetchall()
    return {
        'items': [
            {
                'mode': row['mode'],
                'card_id': row['card_id'],
                'shown_count': row['shown_count'],
                'picked_count': row['picked_count'],
                'pick_rate': round(float(row['pick_rate'] or 0), 2),
                'picked_games': row['picked_games'],
                'win_games': row['win_games'],
                'draw_games': row['draw_games'],
                'card_win_rate': round(float(row['card_win_rate'] or 0), 2),
                'winner_pick_rate': round(float(row['winner_pick_rate'] or 0), 2),
                'updated_at': row['updated_at'],
                'win_updated_at': row['win_updated_at'],
            }
            for row in rows
        ],
        'total': total,
        'limit': safe_limit,
        'offset': safe_offset,
        'sort': sort_key if sort_key in CARD_DRAFT_STAT_SORTS else 'pick_rate',
        'order': 'asc' if direction == 'ASC' else 'desc',
        'merge_modes': merge,
        'scope': scope_key,
        'week_start': selected_week,
        'winner_only': winner_filter,
    }


def list_opening_event_stats(mode='', sort='pick_rate', order='desc', limit=300, offset=0, merge_modes=False, scope='total', week_start=None, winner_only=False, *, get_db_connection: Callable[..., Any], week_start_for_iso: Callable[..., Any]):
    mode_key = str(mode or '').strip()
    sort_key = str(sort or 'pick_rate')
    sort_expr = OPENING_EVENT_STAT_SORTS.get(sort_key, OPENING_EVENT_STAT_SORTS['pick_rate'])
    direction = 'ASC' if str(order or '').lower() == 'asc' else 'DESC'
    try:
        safe_limit = max(1, min(int(limit), 1000))
    except (TypeError, ValueError):
        safe_limit = 300
    try:
        safe_offset = max(0, int(offset))
    except (TypeError, ValueError):
        safe_offset = 0
    merge = bool(merge_modes)
    mode_filter = mode_key.strip().lower()
    mode_condition, mode_condition_params = _card_draft_stats_mode_clause(mode_filter)
    mode_where = f'WHERE {mode_condition}' if mode_condition else ''
    mode_params = list(mode_condition_params)
    scope_key = 'week' if str(scope or '').lower() in ('week', 'weekly') else 'total'
    pick_table = 'opening_event_pick_stats_weekly' if scope_key == 'week' else 'opening_event_pick_stats'
    win_table = 'opening_event_win_stats_weekly' if scope_key == 'week' else 'opening_event_win_stats'

    winner_filter = bool(winner_only)
    selected_week = week_start_for_iso(week_start) if scope_key == 'week' else ''
    if scope_key == 'week':
        if mode_condition:
            mode_where = f'WHERE week_start = ? AND {mode_condition}'
            mode_params = [selected_week] + mode_condition_params
        else:
            mode_where = 'WHERE week_start = ?'
            mode_params = [selected_week]
    order_clause = f'{sort_expr} {direction}, shown_count DESC, event_id ASC'
    with get_db_connection() as conn:
        # 胜者选取率分母（2026-10-14 修正，与卡牌统计同口径）：胜者选取总量
        # SUM(win_games)。配装口径下各事件占比之和=100%。
        winner_pool_where = ''
        winner_pool_params = []
        if scope_key == 'week':
            winner_pool_where = 'WHERE week_start = ?'
            winner_pool_params = [selected_week]
            if mode_condition:
                winner_pool_where += f' AND {mode_condition}'
                winner_pool_params += mode_condition_params
        elif mode_condition:
            winner_pool_where = f'WHERE {mode_condition}'
            winner_pool_params = list(mode_condition_params)
        total_winner_picks = 0
        try:
            total_winner_picks = int(conn.execute(
                f'SELECT COALESCE(SUM(win_games), 0) FROM {win_table} {winner_pool_where}',
                winner_pool_params,
            ).fetchone()[0] or 0)
        except Exception:
            total_winner_picks = 0
        if merge:
            base_query = f'''
                WITH picks AS (
                    SELECT
                        'merged' AS mode,
                        event_id,
                        SUM(shown_count) AS shown_count,
                        SUM(picked_count) AS picked_count,
                        MAX(updated_at) AS updated_at
                    FROM {pick_table}
                    {mode_where}
                    GROUP BY event_id
                ),
                wins AS (
                    SELECT
                        'merged' AS mode,
                        event_id,
                        SUM(picked_games) AS picked_games,
                        SUM(win_games) AS win_games,
                        SUM(draw_games) AS draw_games,
                        MAX(updated_at) AS win_updated_at
                    FROM {win_table}
                    {mode_where}
                    GROUP BY event_id
                )
                SELECT
                    {'wins.mode' if winner_filter else 'picks.mode'} AS mode,
                    {'wins.event_id' if winner_filter else 'picks.event_id'} AS event_id,
                    COALESCE(picks.shown_count, 0) AS shown_count,
                    COALESCE(picks.picked_count, 0) AS picked_count,
                    COALESCE(picks.updated_at, '') AS updated_at,
                    COALESCE(wins.picked_games, 0) AS picked_games,
                    COALESCE(wins.win_games, 0) AS win_games,
                    COALESCE(wins.draw_games, 0) AS draw_games,
                    COALESCE(wins.win_updated_at, '') AS win_updated_at,
                    CASE WHEN COALESCE(picks.shown_count, 0) > 0 THEN CAST(COALESCE(picks.picked_count, 0) AS REAL) / picks.shown_count * 100 ELSE 0 END AS pick_rate,
                    CASE WHEN COALESCE(wins.picked_games, 0) > 0 THEN CAST(wins.win_games AS REAL) / wins.picked_games * 100 ELSE 0 END AS event_win_rate,
                    CASE WHEN COALESCE(wins.win_games, 0) > 0 AND {total_winner_picks} > 0 THEN CAST(wins.win_games AS REAL) / {total_winner_picks} * 100 ELSE 0 END AS winner_pick_rate
                FROM {'wins LEFT JOIN picks ON picks.event_id = wins.event_id WHERE wins.win_games > 0' if winner_filter else 'picks LEFT JOIN wins ON wins.event_id = picks.event_id'}
            '''
            params = mode_params + mode_params
        else:
            pick_mode_where = mode_where.replace('week_start', 'picks.week_start').replace('mode', 'picks.mode')
            if winner_filter:
                wins_mode_where = mode_where.replace('week_start', 'wins.week_start').replace('mode', 'wins.mode')
                winner_where = f'{wins_mode_where} AND wins.win_games > 0' if wins_mode_where else 'WHERE wins.win_games > 0'
                base_query = f'''
                    SELECT
                        wins.mode,
                        wins.event_id,
                        COALESCE(picks.shown_count, 0) AS shown_count,
                        COALESCE(picks.picked_count, 0) AS picked_count,
                        COALESCE(picks.updated_at, '') AS updated_at,
                        COALESCE(wins.picked_games, 0) AS picked_games,
                        COALESCE(wins.win_games, 0) AS win_games,
                        COALESCE(wins.draw_games, 0) AS draw_games,
                        COALESCE(wins.updated_at, '') AS win_updated_at,
                        CASE WHEN COALESCE(picks.shown_count, 0) > 0 THEN CAST(COALESCE(picks.picked_count, 0) AS REAL) / picks.shown_count * 100 ELSE 0 END AS pick_rate,
                        CASE WHEN COALESCE(wins.picked_games, 0) > 0 THEN CAST(wins.win_games AS REAL) / wins.picked_games * 100 ELSE 0 END AS event_win_rate,
                        CASE WHEN COALESCE(wins.win_games, 0) > 0 AND {total_winner_picks} > 0 THEN CAST(wins.win_games AS REAL) / {total_winner_picks} * 100 ELSE 0 END AS winner_pick_rate
                    FROM {win_table} AS wins
                    LEFT JOIN {pick_table} AS picks
                        ON picks.mode = wins.mode AND picks.event_id = wins.event_id
                        {'AND picks.week_start = wins.week_start' if scope_key == 'week' else ''}
                    {winner_where}
                '''
            else:
                base_query = f'''
                    SELECT
                        picks.mode,
                        picks.event_id,
                        picks.shown_count,
                        picks.picked_count,
                        picks.updated_at,
                        COALESCE(wins.picked_games, 0) AS picked_games,
                        COALESCE(wins.win_games, 0) AS win_games,
                        COALESCE(wins.draw_games, 0) AS draw_games,
                        COALESCE(wins.updated_at, '') AS win_updated_at,
                        CASE WHEN picks.shown_count > 0 THEN CAST(picks.picked_count AS REAL) / picks.shown_count * 100 ELSE 0 END AS pick_rate,
                        CASE WHEN COALESCE(wins.picked_games, 0) > 0 THEN CAST(wins.win_games AS REAL) / wins.picked_games * 100 ELSE 0 END AS event_win_rate,
                        CASE WHEN COALESCE(wins.win_games, 0) > 0 AND {total_winner_picks} > 0 THEN CAST(wins.win_games AS REAL) / {total_winner_picks} * 100 ELSE 0 END AS winner_pick_rate
                    FROM {pick_table} AS picks
                    LEFT JOIN {win_table} AS wins
                        ON wins.mode = picks.mode AND wins.event_id = picks.event_id
                        {'AND wins.week_start = picks.week_start' if scope_key == 'week' else ''}
                    {pick_mode_where}
                '''
            params = mode_params
        total = conn.execute(f'SELECT COUNT(*) FROM ({base_query})', params).fetchone()[0]
        rows = conn.execute(
            f'''
            SELECT * FROM ({base_query})
            ORDER BY {order_clause}
            LIMIT ? OFFSET ?
            ''',
            params + [safe_limit, safe_offset],
        ).fetchall()
    return {
        'items': [
            {
                'mode': row['mode'],
                'event_id': row['event_id'],
                'shown_count': row['shown_count'],
                'picked_count': row['picked_count'],
                'pick_rate': round(float(row['pick_rate'] or 0), 2),
                'picked_games': row['picked_games'],
                'win_games': row['win_games'],
                'draw_games': row['draw_games'],
                'event_win_rate': round(float(row['event_win_rate'] or 0), 2),
                'winner_pick_rate': round(float(row['winner_pick_rate'] or 0), 2),
                'updated_at': row['updated_at'],
                'win_updated_at': row['win_updated_at'],
            }
            for row in rows
        ],
        'total': total,
        'limit': safe_limit,
        'offset': safe_offset,
        'sort': sort_key if sort_key in OPENING_EVENT_STAT_SORTS else 'pick_rate',
        'order': 'asc' if direction == 'ASC' else 'desc',
        'merge_modes': merge,
        'scope': scope_key,
        'week_start': selected_week,
        'winner_only': winner_filter,
    }


def list_average_round_stats(scope='total', mode='', recent_days=7, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], _safe_json_loads: Callable[..., Any]):
    """Average rounds per opening-event loadout and overall.

    Round counts follow the opening-event statistics unit: one match is one
    observation for each player's loadout in that match.  Only persisted
    matches that are valid for statistics and have a positive round count are
    included.  ``scope='recent'`` limits to matches ended within the rolling
    ``recent_days`` window.
    """
    mode_key = str(mode or '').strip()
    scope_key = 'recent' if str(scope or '').lower() in ('recent', '7d', 'seven_days') else 'total'
    mode_where = ''
    params = []
    if mode_key in ('1v1', '2v2'):
        mode_where = 'AND mode = ?'
        params.append(mode_key)
    try:
        safe_recent_days = max(1, int(recent_days or 7))
    except (TypeError, ValueError):
        safe_recent_days = 7
    if scope_key == 'recent':
        now = utc_now_dt()
        cutoff = now - timedelta(days=safe_recent_days)
        cutoff_text = cutoff.strftime('%Y-%m-%dT%H:%M:%SZ')
        mode_where += ' AND ended_at >= ?'
        params.append(cutoff_text)
    sql = (
        """
        SELECT mode, rounds, summary_json
        FROM matches
        WHERE json_extract(summary_json, '$.valid_for_stats') = 1
          AND rounds > 0
          AND ended_at IS NOT NULL
        """
        + mode_where
    )
    totals = {'observations': 0, 'rounds_sum': 0}
    events = {}
    with get_db_connection() as conn:
        for row in conn.execute(sql, params).fetchall():
            try:
                rounds = int(row['rounds'])
            except (TypeError, ValueError):
                continue
            if rounds <= 0:
                continue
            try:
                summary = _safe_json_loads(row['summary_json'], {})
            except Exception:
                summary = {}
            event_ids = summary.get('opening_event_ids_by_player')
            if not isinstance(event_ids, (list, tuple)):
                continue
            for raw_event_id in event_ids:
                event_id = str(raw_event_id or '').strip()
                if not event_id or event_id.lower() == 'none':
                    continue
                bucket = events.setdefault(event_id, {'observations': 0, 'rounds_sum': 0})
                bucket['observations'] += 1
                bucket['rounds_sum'] += rounds
                totals['observations'] += 1
                totals['rounds_sum'] += rounds
    items = []
    for event_id, bucket in events.items():
        items.append({
            'event_id': event_id,
            'observations': bucket['observations'],
            'rounds_sum': bucket['rounds_sum'],
            'avg_rounds': round(bucket['rounds_sum'] / bucket['observations'], 2),
        })
    items.sort(key=lambda item: (-item['observations'], -item['avg_rounds'], item['event_id']))
    total_item = {
        'event_id': '__total__',
        'observations': totals['observations'],
        'rounds_sum': totals['rounds_sum'],
        'avg_rounds': round(totals['rounds_sum'] / totals['observations'], 2)
        if totals['observations']
        else 0.0,
    }
    return {
        'scope': scope_key,
        'recent_days': safe_recent_days if scope_key == 'recent' else 0,
        'mode': mode_key if mode_key in ('1v1', '2v2') else '',
        'total': total_item,
        'items': items,
    }


def _dew_stats_for_users(conn, user_ids, now=None, *, utc_now_dt: Callable[..., Any], utc_iso: Callable[..., Any], _parse_utc_datetime: Callable[..., Any]):
    """批量返回荆露与金露统计：历史正向获取及近 7/30 天日均，不扣消费。"""
    ids = sorted({int(value) for value in (user_ids or [])})
    if not ids:
        return {}
    now_dt = _parse_utc_datetime(now) if now is not None else utc_now_dt()
    cutoff_7d = utc_iso(now_dt - timedelta(days=7))
    cutoff_30d = utc_iso(now_dt - timedelta(days=30))
    placeholders = ','.join('?' for _ in ids)
    rows = conn.execute(
        f'''
        SELECT user_id,
               SUM(CASE WHEN currency = 'thorn_dew' AND free_delta > 0 THEN free_delta ELSE 0 END)
                 + SUM(CASE WHEN currency = 'thorn_dew' AND paid_delta > 0 THEN paid_delta ELSE 0 END) AS dew_earned_total,
               SUM(CASE WHEN currency = 'thorn_dew' AND created_at >= ? AND free_delta > 0 THEN free_delta ELSE 0 END)
                 + SUM(CASE WHEN currency = 'thorn_dew' AND created_at >= ? AND paid_delta > 0 THEN paid_delta ELSE 0 END) AS dew_earned_7d,
               SUM(CASE WHEN currency = 'thorn_dew' AND created_at >= ? AND free_delta > 0 THEN free_delta ELSE 0 END)
                 + SUM(CASE WHEN currency = 'thorn_dew' AND created_at >= ? AND paid_delta > 0 THEN paid_delta ELSE 0 END) AS dew_earned_30d,
               SUM(CASE WHEN currency = 'golden_dew' AND free_delta > 0 THEN free_delta ELSE 0 END)
                 + SUM(CASE WHEN currency = 'golden_dew' AND paid_delta > 0 THEN paid_delta ELSE 0 END) AS golden_dew_earned_total,
               SUM(CASE WHEN currency = 'golden_dew' AND created_at >= ? AND free_delta > 0 THEN free_delta ELSE 0 END)
                 + SUM(CASE WHEN currency = 'golden_dew' AND created_at >= ? AND paid_delta > 0 THEN paid_delta ELSE 0 END) AS golden_dew_earned_7d,
               SUM(CASE WHEN currency = 'golden_dew' AND created_at >= ? AND free_delta > 0 THEN free_delta ELSE 0 END)
                 + SUM(CASE WHEN currency = 'golden_dew' AND created_at >= ? AND paid_delta > 0 THEN paid_delta ELSE 0 END) AS golden_dew_earned_30d
        FROM user_currency_transactions
        WHERE user_id IN ({placeholders})
        GROUP BY user_id
        ''',
        (
            cutoff_7d, cutoff_7d, cutoff_30d, cutoff_30d,
            cutoff_7d, cutoff_7d, cutoff_30d, cutoff_30d,
            *ids,
        ),
    ).fetchall()
    stats = {}
    for row in rows:
        uid = int(row['user_id'])
        stats[uid] = {
            'dew_earned_total': int(row['dew_earned_total'] or 0),
            'dew_daily_avg_7d': round(int(row['dew_earned_7d'] or 0) / 7.0, 2),
            'dew_daily_avg_30d': round(int(row['dew_earned_30d'] or 0) / 30.0, 2),
            'golden_dew_earned_total': int(row['golden_dew_earned_total'] or 0),
            'golden_dew_daily_avg_7d': round(int(row['golden_dew_earned_7d'] or 0) / 7.0, 2),
            'golden_dew_daily_avg_30d': round(int(row['golden_dew_earned_30d'] or 0) / 30.0, 2),
        }
    return stats


def _apply_dew_stats(users, stats):
    for user in users:
        user['dew_current_total'] = int(user.get('thorn_dew_total') or 0)
        user['golden_dew_current_total'] = int(user.get('golden_dew') or 0)
        values = stats.get(int(user['id']), {})
        user['dew_earned_total'] = int(values.get('dew_earned_total', 0) or 0)
        user['dew_daily_avg_7d'] = float(values.get('dew_daily_avg_7d', 0.0) or 0.0)
        user['dew_daily_avg_30d'] = float(values.get('dew_daily_avg_30d', 0.0) or 0.0)
        user['golden_dew_earned_total'] = int(values.get('golden_dew_earned_total', 0) or 0)
        user['golden_dew_daily_avg_7d'] = float(values.get('golden_dew_daily_avg_7d', 0.0) or 0.0)
        user['golden_dew_daily_avg_30d'] = float(values.get('golden_dew_daily_avg_30d', 0.0) or 0.0)
    return users
