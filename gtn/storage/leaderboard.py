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
        gr_col = 'total_gr' if scope == 'total' else 'season_gr'
        season_filter = '' if scope == 'total' else 'AND gr_season_id = ?'
        params = [min_games]
        if scope != 'total':
            params.append(season['id'])
        params.append(limit)
        rows = conn.execute(
            f'''
            SELECT id, username, player_id, games_played, wins, losses, draws,
                   rank_tier, rank_points, rank_streak,
                   season_ranked_games, total_ranked_games, gr_season_id
            FROM users
            WHERE deleted_at IS NULL
              AND COALESCE(banned, 0) = 0
              AND COALESCE({games_col}, 0) >= ?
              AND COALESCE(games_played, 0) >= ?
              {season_filter}
            ORDER BY
                COALESCE(rank_tier, 1) DESC,
                COALESCE(rank_points, 0) DESC,
                COALESCE(rank_streak, 0) DESC,
                COALESCE({games_col}, 0) DESC,
                wins DESC,
                username_lower ASC
            LIMIT ?
            ''',
            (params[0], min_games, *params[1:-1], params[-1]),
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
        gr_col = 'total_gr' if scope == 'total' else 'season_gr'
        season_filter = '' if scope == 'total' else 'AND gr_season_id = ?'
        row_params = [uid, min_games]
        rank_params = [min_games]
        if scope != 'total':
            row_params.append(season['id'])
            rank_params.append(season['id'])
        row = conn.execute(
            f'''
            SELECT id, username, player_id, games_played, wins, losses, draws,
                   rank_tier, rank_points, rank_streak,
                   season_ranked_games, total_ranked_games, gr_season_id
            FROM users
            WHERE id = ?
              AND deleted_at IS NULL
              AND COALESCE(banned, 0) = 0
              AND COALESCE({games_col}, 0) >= ?
              AND COALESCE(games_played, 0) >= ?
              {season_filter}
            ''',
            (row_params[0], row_params[1], min_games, *row_params[2:]),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        ranked_rows = conn.execute(
            f'''
            SELECT id
            FROM users
            WHERE deleted_at IS NULL
              AND COALESCE(banned, 0) = 0
              AND COALESCE({games_col}, 0) >= ?
              AND COALESCE(games_played, 0) >= ?
              {season_filter}
            ORDER BY
                COALESCE(rank_tier, 1) DESC,
                COALESCE(rank_points, 0) DESC,
                COALESCE(rank_streak, 0) DESC,
                COALESCE({games_col}, 0) DESC,
                wins DESC,
                username_lower ASC
            ''',
            (rank_params[0], min_games, *rank_params[1:]),
        ).fetchall()
        rank = 0
        for idx, ranked in enumerate(ranked_rows, start=1):
            if int(ranked['id']) == uid:
                rank = idx
                break
        titles = equipped_titles_by_user_conn(conn, [uid]).get(uid, [])
        name_style = title_name_style_conn(conn, uid)
        conn.commit()
    return leaderboard_payload(
        row, rank=rank, scope=scope, equipped_titles=titles, name_style=name_style
    )
