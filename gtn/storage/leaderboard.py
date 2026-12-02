"""Leaderboard queries and projection; connection and live hooks are supplied by db."""

from collections.abc import Callable, Iterable, Mapping
from sqlite3 import Connection, Row
from typing import Any, Protocol


_Connect = Callable[[], Connection]
_Payload = dict[str, object]
_PlayerRow = Row | Mapping[str, Any]
_Season = Mapping[str, str]
_EquippedTitles = Callable[[Connection, list[int]], dict[int, list[_Payload]]]
_NameStyle = Callable[[Connection, int], _Payload | None]
_PLAYER_COLUMNS = '''id, username, player_id, games_played, wins, losses, draws,
                     rank_tier, rank_points, rank_streak,
                     season_ranked_games, total_ranked_games, gr_season_id'''


def _eligible_users_sql(table: str, games_column: str, scope: str) -> str:
    season = '' if scope == 'total' else f'AND {table}.gr_season_id = ?'
    return f'''
        {table}.deleted_at IS NULL
        AND COALESCE({table}.banned, 0) = 0
        AND COALESCE({table}.{games_column}, 0) >= ?
        AND COALESCE({table}.games_played, 0) >= ?
        {season}
    '''


def _descending_rank_fields(table: str, games_column: str) -> tuple[str, ...]:
    return (
        f'COALESCE({table}.rank_tier, 1)',
        f'COALESCE({table}.rank_points, 0)',
        f'COALESCE({table}.rank_streak, 0)',
        f'COALESCE({table}.{games_column}, 0)',
        f'{table}.wins',
    )


def _rank_comparison_key(table: str, other_table: str, games_column: str) -> str:
    *rank_fields, wins = _descending_rank_fields(table, games_column)
    # SQLite sorts NULL wins last for DESC. Swap the two usernames to keep
    # their ASC tie-breaker when comparing the descending tuple with >.
    return ', '.join((
        *rank_fields, f'{wins} IS NOT NULL', f'COALESCE({wins}, 0)', f'{other_table}.username_lower',
    ))


class _RankRules(Protocol):
    def rank_payload(self, tier_index: int, points: int, /, *, streak: int = 0) -> _Payload: ...


class _PayloadBuilder(Protocol):
    def __call__(
        self, row: _PlayerRow, /, *, rank: int | None = None, scope: str = 'season',
        equipped_titles: Iterable[_Payload] | None = None, name_style: _Payload | None = None,
    ) -> _Payload: ...


class _ListLeaderboard(Protocol):
    def __call__(
        self, *, min_games: int | str | None, limit: int, scope: str | None,
    ) -> Iterable[Mapping[str, Any]]: ...


def _leaderboard_payload(
    row: _PlayerRow, rank: int | None = None, scope: str = 'season',
    equipped_titles: Iterable[_Payload] | None = None, name_style: _Payload | None = None,
    *, rank_rules: Callable[[], _RankRules], current_gr_season: Callable[[], _Season],
    name_style_fallback_color: Callable[[_Payload | None], str | None],
) -> _Payload:
    games = int(row['games_played'] or 0)
    wins = int(row['wins'] or 0)
    losses = int(row['losses'] or 0)
    draws = int(row['draws'] or 0)
    payload = {
        'id': row['id'],
        'username': row['username'],
        'player_id': row['player_id'],
        'scope': scope,
        # 2026-10-02：排行榜按段位展示；花阶分只在后台（管理端）可见。
        'rank_info': rank_rules().rank_payload(
            int(row['rank_tier'] or 1) if 'rank_tier' in row.keys() else 1,
            int(row['rank_points'] or 0) if 'rank_points' in row.keys() else 0,
            streak=int(row['rank_streak'] or 0) if 'rank_streak' in row.keys() else 0,
        ),
        'gr_season_id': row['gr_season_id'] if 'gr_season_id' in row.keys() else current_gr_season()['id'],
        'games_played': games,
        'wins': wins,
        'losses': losses,
        'draws': draws,
        'win_rate': round(wins / games * 100, 1) if games else 0.0,
        'equipped_titles': list(equipped_titles or []),
        'name_style': name_style,
        'name_color': name_style_fallback_color(name_style),
    }
    if rank is not None:
        payload['rank'] = int(rank or 0)
    return payload


def list_leaderboard(
    min_games: int | str | None = None, limit: int | str | None = 50, scope: str | None = 'season', *,
    get_db_connection: _Connect,
    season_min_games: Callable[[], int], total_min_games: Callable[[], int],
    ensure_current_gr_season_for_conn: Callable[[Connection], _Season],
    equipped_titles_by_user_conn: _EquippedTitles, title_name_style_conn: _NameStyle,
    leaderboard_payload: _PayloadBuilder,
) -> list[_Payload]:
    scope = 'total' if str(scope or '').lower() == 'total' else 'season'
    min_games = int(
        min_games if min_games is not None else (total_min_games() if scope == 'total' else season_min_games())
    )
    min_games = max(1, int(min_games or 1))
    limit = max(1, min(100, int(limit or 50)))
    with get_db_connection() as conn:
        season = ensure_current_gr_season_for_conn(conn)
        games_col = 'total_ranked_games' if scope == 'total' else 'season_ranked_games'
        rank_params = (min_games, min_games) if scope == 'total' else (min_games, min_games, season['id'])
        descending = ', '.join(f'{field} DESC' for field in _descending_rank_fields('u', games_col))
        rows = conn.execute(
            f'''
            SELECT {_PLAYER_COLUMNS}
            FROM users AS u
            WHERE {_eligible_users_sql('u', games_col, scope)}
            ORDER BY {descending}, u.username_lower ASC
            LIMIT ?
            ''',
            (*rank_params, limit),
        ).fetchall()
        titles_by_user = equipped_titles_by_user_conn(conn, [row['id'] for row in rows])
        name_styles_by_user = {
            int(row['id']): title_name_style_conn(conn, row['id']) for row in rows
        }
        conn.commit()
    return [
        leaderboard_payload(
            row,
            scope=scope,
            equipped_titles=titles_by_user.get(int(row['id']), []),
            name_style=name_styles_by_user.get(int(row['id'])),
        )
        for row in rows
    ]


def list_leaderboard_ids(
    limit: int | str | None = 10, scope: str | None = 'total', min_games: int | str | None = None, *,
    list_leaderboard: _ListLeaderboard,
) -> set[int]:
    """榜单前 N 的 user_id 集合（匹配规则用，口径与 list_leaderboard 完全一致）。"""
    try:
        limit = max(1, min(100, int(limit or 10)))
    except (TypeError, ValueError):
        limit = 10
    rows = list_leaderboard(min_games=min_games, limit=limit, scope=scope)
    ids = set()
    for item in rows:
        try:
            ids.add(int(item.get('id')))
        except (TypeError, ValueError):
            continue
    return ids


def get_leaderboard_rank(
    user_id: int | str | None, min_games: int | str | None = None, scope: str | None = 'season', *,
    get_db_connection: _Connect,
    season_min_games: Callable[[], int], total_min_games: Callable[[], int],
    ensure_current_gr_season_for_conn: Callable[[Connection, list[int]], _Season],
    equipped_titles_by_user_conn: _EquippedTitles, title_name_style_conn: _NameStyle,
    leaderboard_payload: _PayloadBuilder,
) -> _Payload | None:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    scope = 'total' if str(scope or '').lower() == 'total' else 'season'
    min_games = int(
        min_games if min_games is not None else (total_min_games() if scope == 'total' else season_min_games())
    )
    min_games = max(1, int(min_games or 1))
    with get_db_connection() as conn:
        season = ensure_current_gr_season_for_conn(conn, [uid])
        games_col = 'total_ranked_games' if scope == 'total' else 'season_ranked_games'
        rank_params = (min_games, min_games) if scope == 'total' else (min_games, min_games, season['id'])
        user_filter = _eligible_users_sql('u', games_col, scope)
        row = conn.execute(
            f'''
            SELECT {_PLAYER_COLUMNS}
            FROM users AS u
            WHERE u.id = ? AND {user_filter}
            ''',
            (uid, *rank_params),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        # Re-read the player's sort keys in the same statement that ranks the
        # eligible users. A change after the payload read remains observable.
        ranked_row = conn.execute(
            f'''
            SELECT 1 + (
                SELECT COUNT(*) FROM users AS other
                WHERE {_eligible_users_sql('other', games_col, scope)}
                  AND ({_rank_comparison_key('other', 'u', games_col)})
                    > ({_rank_comparison_key('u', 'other', games_col)})
            ) AS rank
            FROM users AS u
            WHERE u.id = ? AND {user_filter}
            ''',
            (*rank_params, uid, *rank_params),
        ).fetchone()
        rank = ranked_row['rank'] if ranked_row is not None else 0
        titles = equipped_titles_by_user_conn(conn, [uid]).get(uid, [])
        name_style = title_name_style_conn(conn, uid)
        conn.commit()
    return leaderboard_payload(
        row, rank=rank, scope=scope, equipped_titles=titles, name_style=name_style
    )
