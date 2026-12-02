"""排行榜只保留总榜（2026-11-11 删除赛季榜）。"""
from pathlib import Path
from threading import Lock

from flask import Flask

import db
from gtn.transport.leaderboard_http import LeaderboardHttpPorts, install_leaderboard_api


ROOT = Path(__file__).resolve().parents[1]


def test_templates_expose_only_the_total_board():
    html = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    assert 'data-leaderboard-scope="total"' in html
    assert 'data-leaderboard-scope="season"' not in html


def test_client_pins_the_leaderboard_to_total():
    js = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')
    assert "let leaderboardScope = 'total';" in js
    start = js.index('function setLeaderboardScope(')
    body = js[start:js.index('\n}', start)]
    assert "leaderboardScope = 'total';" in body
    assert "'season'" not in body


def test_leaderboard_api_serves_only_the_total_board():
    query = {}
    cache, self_rank_cache = {}, {}
    lock = Lock()

    def list_leaderboard(**kwargs):
        query.update(kwargs)
        return []

    app = Flask(__name__)
    app.testing = True
    install_leaderboard_api(
        app,
        ports=LeaderboardHttpPorts(
            db_available=lambda: True,
            db_init_error=lambda: '',
            current_account_user=lambda: None,
            list_leaderboard=list_leaderboard,
            get_leaderboard_rank=lambda user_id, *, min_games, scope: None,
            cache_seconds=lambda: 300,
            cache=lambda: cache,
            self_rank_cache=lambda: self_rank_cache,
            cache_lock=lambda: lock,
            perf_counter=lambda: 0.0,
            wall_clock=lambda: 600.0,
            admin_event=lambda kind, message: None,
            db_slow_log=lambda context, elapsed, detail: None,
        ),
    )
    response = app.test_client().get('/api/leaderboard?scope=season')
    assert response.status_code == 200
    assert response.get_json()['scope'] == 'total'
    assert response.get_json()['min_games'] == 20
    assert query == {'scope': 'total', 'min_games': 20, 'limit': 50}


def test_personal_rank_matches_board_order_and_eligibility(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'leaderboard.sqlite3'))
    db.init_db()
    season = db.current_gr_season()['id']
    try:
        with db.get_db_connection() as conn:
            # Equal scores must order by wins (including NULL and negative values)
            # and then by username. A different game count changes season order.
            conn.executemany(
                '''
                INSERT INTO users (id, username, username_lower, password_hash, created_at,
                                   rank_tier, rank_points, rank_streak, games_played,
                                   total_ranked_games, season_ranked_games, wins,
                                   banned, deleted_at, gr_season_id)
                VALUES (?, ?, lower(?), 'synthetic', '2026-01-01', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    (uid, name, name, tier, points, streak, played, total, season_games,
                     wins, banned, deleted, season)
                    for uid, name, tier, points, streak, played, total, season_games, wins, banned, deleted in (
                        (1, 'Zebra', 2, 5, 5, 60, 50, 12, 4, 0, None),
                        (2, 'Alpha', 2, 5, 5, 60, 50, 12, 4, None, None),
                        (3, 'NoWins', 2, 5, 5, 60, 50, 12, None, 0, None),
                        (4, 'NegativeWins', 2, 5, 5, 60, 50, 12, -1, 0, None),
                        (5, 'MoreTotal', 2, 5, 5, 60, 51, 8, 4, 0, None),
                        (6, 'MoreStreak', 2, 5, 6, 30, 20, 20, 2, 0, None),
                        (7, 'MorePoints', 2, 6, 0, 30, 20, 20, 2, 0, None),
                        (8, 'MoreTier', 3, 0, 0, 30, 20, 20, 2, 0, None),
                        (9, 'LowPlayed', 4, 0, 0, 4, 20, 20, 4, 0, None),
                        (10, 'LowRanked', 4, 0, 0, 40, 4, 4, 4, 0, None),
                        (11, 'Banned', 4, 0, 0, 40, 40, 30, 4, 1, None),
                        (12, 'Deleted', 4, 0, 0, 40, 40, 30, 4, 0, '2026-02-01'),
                    )
                ),
            )
            conn.commit()
        for scope, expected_ids in (
            ('total', [8, 7, 6, 5, 2, 1, 4, 3]),
            ('season', [8, 7, 6, 2, 1, 4, 3, 5]),
        ):
            board = db.list_leaderboard(min_games=8, scope=scope)
            assert [entry['id'] for entry in board] == expected_ids
            for position, entry in enumerate(board, start=1):
                assert db.get_leaderboard_rank(entry['id'], min_games=8, scope=scope) == {
                    **entry, 'rank': position,
                }
            for uid in (9, 10, 11, 12, 13):
                assert db.get_leaderboard_rank(uid, min_games=8, scope=scope) is None
    finally:
        db.release_wal_keeper()
