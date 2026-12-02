"""SQLite season review and one-time animation claims; no payout or rank writes."""

from collections.abc import Callable
from re import Match
from sqlite3 import Connection
from typing import Any, Protocol, TypedDict


_Connect = Callable[[], Connection]
_Payload = dict[str, object]
# Stored JSON is untyped; the existing callers retain their original shape handling.
_JsonLoader = Callable[[str | bytes | None, _Payload | list[object]], Any]


class _ModeStats(TypedDict):
    games: int
    wins: int
    losses: int
    draws: int


class _SeasonStats(TypedDict, total=False):
    games: int
    wins: int
    losses: int
    draws: int
    modes: dict[str, _ModeStats]
    win_rate: float


class _SeasonRules(Protocol):
    @property
    def CURRENT_SEASON_NAME(self) -> str: ...

    @property
    def SEASON_BASE_REWARD_GAMES(self) -> int: ...

    @property
    def SEASON_ADVANCED_REWARD_GAMES(self) -> int: ...

    @property
    def SEASON_ADVANCED_REWARD_DEW(self) -> int: ...

    def season_name_for_month(self, month_key: str, /) -> str: ...
    def tier_to_absolute(self, tier_index: int, points: int, /) -> int: ...
    def settlement_reward_dew(self, tier_index: int, points: int, ranked_games: int, /) -> int: ...


def _rank_season_match_stats_for_conn(
    conn: Connection, user_id: int | str, ranked_season_id: str, *, safe_json_loads: _JsonLoader,
) -> _SeasonStats:
    """按已计分赛季记录汇总玩家数据，避免为结算回顾重扫全部对局。"""
    uid = int(user_id)
    stats: _SeasonStats = {'games': 0, 'wins': 0, 'losses': 0, 'draws': 0, 'modes': {}}
    # Discard unrelated integer-only arrays before bringing rows into Python.
    # Other encodings still go through the legacy participant parser below.
    rows = conn.execute(
        '''
        SELECT mode, participant_ids_json, team_a_ids_json, team_b_ids_json,
               winner_side, is_draw
        FROM gr_match_results
        WHERE season_id = ?
          AND CASE
              WHEN typeof(participant_ids_json) <> 'text' OR NOT json_valid(participant_ids_json) THEN 1
              WHEN json_type(participant_ids_json) <> 'array' THEN 1
              ELSE EXISTS (
                  SELECT 1 FROM json_each(participant_ids_json) AS participant
                  WHERE participant.type <> 'integer'
                     OR typeof(participant.atom) <> 'integer'
                     OR participant.atom = ?
              )
          END
        ORDER BY id ASC
        ''',
        (str(ranked_season_id or ''), uid),
    ).fetchall()
    for row in rows:
        participants = {
            int(value) for value in safe_json_loads(row['participant_ids_json'], [])
            if str(value or '').lstrip('-').isdigit()
        }
        if uid not in participants:
            continue
        mode = str(row['mode'] or '').strip().lower() or 'unknown'
        mode_stats = stats['modes'].setdefault(
            mode, {'games': 0, 'wins': 0, 'losses': 0, 'draws': 0},
        )
        stats['games'] += 1
        mode_stats['games'] += 1
        if int(row['is_draw'] or 0):
            outcome = 'draws'
        else:
            team_a = {
                int(value) for value in safe_json_loads(row['team_a_ids_json'], [])
                if str(value or '').lstrip('-').isdigit()
            }
            team_b = {
                int(value) for value in safe_json_loads(row['team_b_ids_json'], [])
                if str(value or '').lstrip('-').isdigit()
            }
            player_side = 0 if uid in team_a else (1 if uid in team_b else None)
            try:
                winner_side = int(row['winner_side'])
            except (TypeError, ValueError):
                winner_side = None
            if player_side is None or winner_side not in (0, 1):
                continue
            outcome = 'wins' if player_side == winner_side else 'losses'
        stats[outcome] += 1
        mode_stats[outcome] += 1
    stats['win_rate'] = round(stats['wins'] * 100 / stats['games'], 1) if stats['games'] else 0.0
    for mode in ('1v1', '2v2'):
        stats['modes'].setdefault(mode, {'games': 0, 'wins': 0, 'losses': 0, 'draws': 0})
    return stats


def get_rank_season_settlement(
    user_id: int | str, month_key: str | None = None, *, animation_view: bool = False,
    get_db_connection: _Connect,
    safe_json_loads: _JsonLoader, rank_rules: Callable[[], _SeasonRules],
    fullmatch: Callable[[str, str], Match[str] | None], ranked_era: Callable[[], str],
    rank_season_match_stats_for_conn: Callable[[Connection, int, str], _SeasonStats],
) -> _Payload | None:
    """返回一次赛季结算的三页回顾数据；不写段位、库存或已读状态。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    with get_db_connection() as conn:
        if month_key:
            row = conn.execute(
                '''
                SELECT month_key, before_json, after_json, dew_granted, created_at, animation_seen_at
                FROM rank_monthly_settlements
                WHERE user_id = ? AND month_key = ?
                ''',
                (uid, str(month_key)),
            ).fetchone()
        else:
            row = conn.execute(
                '''
                SELECT month_key, before_json, after_json, dew_granted, created_at, animation_seen_at
                FROM rank_monthly_settlements
                WHERE user_id = ?
                ORDER BY month_key DESC LIMIT 1
                ''',
                (uid,),
            ).fetchone()
        if row is None:
            return None
        before = safe_json_loads(row['before_json'], {})
        after = safe_json_loads(row['after_json'], {})
        if not isinstance(before, dict) or not isinstance(after, dict) or not before or not after:
            return None
        settled_month = str(row['month_key'] or '')
        animation_seen_at = str(row['animation_seen_at'] or '')
        if animation_view and animation_seen_at:
            return {'month_key': settled_month, 'animation_seen_at': animation_seen_at}
        season_label = str(
            before.get('season_name') or rank_rules().season_name_for_month(settled_month)
        ).strip() or rank_rules().CURRENT_SEASON_NAME
        month_match = fullmatch(r'(\d{4})-(\d{2})', settled_month)
        ranked_season_id = (
            f'{ranked_era()}-S{month_match.group(1)}{month_match.group(2)}'
            if month_match else settled_month
        )
        stats = rank_season_match_stats_for_conn(conn, uid, ranked_season_id)

    before_tier = int(before.get('tier_index') or 1)
    before_points = int(before.get('points') or 0)
    after_tier = int(after.get('tier_index') or 1)
    after_points = int(after.get('points') or 0)
    before_absolute = int(before.get('absolute_points') or rank_rules().tier_to_absolute(before_tier, before_points))
    after_absolute = rank_rules().tier_to_absolute(after_tier, after_points)
    snapshot_games = before.get('season_ranked_games')
    # 快照里的 0 是有效值；只有旧记录缺少该字段时才回退到计分统计。
    match_count = max(0, int(stats['games'] if snapshot_games is None else snapshot_games))
    base_dew = rank_rules().settlement_reward_dew(before_tier, before_points, match_count)
    advanced_earned = match_count >= rank_rules().SEASON_ADVANCED_REWARD_GAMES
    advanced_dew = rank_rules().SEASON_ADVANCED_REWARD_DEW if advanced_earned else 0
    before['absolute_points'] = before_absolute
    after['absolute_points'] = after_absolute
    return {
        'month_key': settled_month,
        'season_name': season_label,
        'created_at': str(row['created_at'] or ''),
        'animation_seen_at': animation_seen_at,
        'stats': stats,
        'before': before,
        'after': after,
        'changes': {
            'subtiers': after_tier - before_tier,
            'points': after_points - before_points,
            'absolute_points': after_absolute - before_absolute,
        },
        'rewards': {
            'base': {
                'earned': match_count >= rank_rules().SEASON_BASE_REWARD_GAMES,
                'required_games': rank_rules().SEASON_BASE_REWARD_GAMES,
                'remaining_games': max(0, rank_rules().SEASON_BASE_REWARD_GAMES - match_count),
                'dew': base_dew,
            },
            'advanced': {
                'earned': advanced_earned,
                'required_games': rank_rules().SEASON_ADVANCED_REWARD_GAMES,
                'remaining_games': max(0, rank_rules().SEASON_ADVANCED_REWARD_GAMES - match_count),
                'dew': advanced_dew,
                'title': f'{season_label}赛季参与者',
            },
        },
    }


def claim_rank_season_settlement_animation(
    user_id: int | str, month_key: str | None, *, get_db_connection: _Connect, utc_now: Callable[[], str],
) -> bool:
    """原子认领一次动画展示；同一玩家同一赛季仅首个请求成功。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    with get_db_connection() as conn:
        cursor = conn.execute(
            '''
            UPDATE rank_monthly_settlements
            SET animation_seen_at = ?
            WHERE user_id = ? AND month_key = ?
              AND COALESCE(animation_seen_at, '') = ''
            ''',
            (utc_now(), uid, str(month_key or '')),
        )
        conn.commit()
        return cursor.rowcount == 1
