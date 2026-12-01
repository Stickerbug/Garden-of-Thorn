"""Total leaderboard HTTP route, installed at its legacy host slot."""
from __future__ import annotations

import copy
import sqlite3
from collections.abc import Callable, MutableMapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol, TypedDict

from flask import Flask, jsonify, request
from flask.typing import ResponseReturnValue


_Payload = dict[str, object]
_CacheKey = tuple[int, str, int, int]
_SelfRankCacheKey = tuple[int, str, int, int, int]


class _LeaderboardAccount(TypedDict):
    id: int | str


class _RankPayload(TypedDict, total=False):
    rank: int | str | None


class _CacheEntry(TypedDict, total=False):
    items: list[_Payload] | None
    generated_at: float | None


class _ListLeaderboard(Protocol):
    def __call__(self, *, min_games: int, limit: int, scope: str) -> list[_Payload]: ...


class _GetLeaderboardRank(Protocol):
    def __call__(self, user_id: int, /, *, min_games: int, scope: str) -> _RankPayload | None: ...


@dataclass(frozen=True)
class LeaderboardHttpPorts:
    db_available: Callable[[], bool]
    db_init_error: Callable[[], str]
    current_account_user: Callable[[], _LeaderboardAccount | None]
    list_leaderboard: _ListLeaderboard
    get_leaderboard_rank: _GetLeaderboardRank
    cache_seconds: Callable[[], int]
    cache: Callable[[], MutableMapping[_CacheKey, _CacheEntry]]
    self_rank_cache: Callable[[], MutableMapping[_SelfRankCacheKey, _RankPayload | None]]
    cache_lock: Callable[[], AbstractContextManager[object]]
    perf_counter: Callable[[], float]
    wall_clock: Callable[[], float]
    admin_event: Callable[[str, str], None]
    db_slow_log: Callable[[str, float, str], None]


def install_leaderboard_api(app: Flask, *, ports: LeaderboardHttpPorts) -> None:
    """Register the leaderboard on the host app without owning its cache."""

    @app.route('/api/leaderboard')
    def api_leaderboard() -> ResponseReturnValue:
        if not ports.db_available():
            return jsonify({'success': False, 'items': [], 'error': ports.db_init_error()}), 503
        # 赛季榜已删除（2026-11-11）：接口只提供总榜，scope 参数保留但一律按 total 处理。
        scope = 'total'
        default_min_games = 20
        try:
            min_games = int(request.args.get('min_games') or default_min_games)
        except (TypeError, ValueError):
            min_games = default_min_games
        try:
            limit = int(request.args.get('limit') or 50)
        except (TypeError, ValueError):
            limit = 50
        started = ports.perf_counter()
        try:
            min_games = max(1, min(int(min_games), 10000))
            limit = min(limit, 50)
            now_ts = ports.wall_clock()
            window_start = int(now_ts // ports.cache_seconds()) * ports.cache_seconds()
            next_refresh_ts = window_start + ports.cache_seconds()
            cache_key = (window_start, scope, min_games, limit)
            generated_at = window_start
            with ports.cache_lock():
                cached_payload = ports.cache().get(cache_key)
            if cached_payload is not None:
                # The cache owns a detached snapshot that the response only serializes.
                items = cached_payload.get('items') or []
                generated_at = float(cached_payload.get('generated_at') or window_start)
                list_cached = True
            else:
                items = ports.list_leaderboard(min_games=min_games, limit=limit, scope=scope)
                list_cached = False
                with ports.cache_lock():
                    ports.cache().clear()
                    ports.self_rank_cache().clear()
                    ports.cache()[cache_key] = {
                        'items': copy.deepcopy(items),
                        'generated_at': now_ts,
                    }
                generated_at = now_ts
            self_rank = None
            try:
                user = ports.current_account_user()
                if user and user.get('id'):
                    user_id = int(user.get('id'))
                    self_cache_key = (window_start, scope, min_games, limit, user_id)
                    with ports.cache_lock():
                        self_cached_marker = ports.self_rank_cache().get(self_cache_key, '__missing__')
                    if self_cached_marker != '__missing__':
                        rank_payload = self_cached_marker
                    else:
                        rank_payload = ports.get_leaderboard_rank(user_id, min_games=min_games, scope=scope)
                        with ports.cache_lock():
                            ports.self_rank_cache()[self_cache_key] = copy.deepcopy(rank_payload)
                    if rank_payload and int(rank_payload.get('rank') or 0) > limit:
                        self_rank = rank_payload
            except Exception as exc:
                ports.admin_event('error', f'leaderboard self rank failed: {exc}')
            ports.db_slow_log('/api/leaderboard', (ports.perf_counter() - started) * 1000, 'leaderboard')
            return jsonify({
                'success': True,
                'items': items,
                'self_rank': self_rank,
                'min_games': min_games,
                'scope': scope,
                'cached': list_cached,
                'generated_at': datetime.fromtimestamp(generated_at, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
                'next_refresh_at': datetime.fromtimestamp(next_refresh_ts, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
                'next_refresh_ts': int(next_refresh_ts),
                'refresh_interval_seconds': ports.cache_seconds(),
                'gr': {
                    'initial': 1000,
                    'season_min_games': 8,
                    'total_min_games': 20,
                },
            })
        except sqlite3.OperationalError as exc:
            if 'locked' in str(exc).lower():
                return jsonify({'success': False, 'items': [], 'error': '后台暂时不可用，请稍后刷新。'}), 503
            raise
