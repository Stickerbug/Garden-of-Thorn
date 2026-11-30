"""排行榜只保留总榜（2026-11-11 删除赛季榜）。"""
from pathlib import Path
from threading import Lock

from flask import Flask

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
