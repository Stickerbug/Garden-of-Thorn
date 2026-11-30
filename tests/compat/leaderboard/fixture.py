"""Synthetic leaderboard inputs; only called on a caller-owned temporary DB."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from types import ModuleType

NOW = datetime(2026, 11, 26, 4, 34, 56, tzinfo=timezone.utc)
STAMP = "2026-11-26T04:34:56Z"
SEASON = "R1-S202611"
PREVIOUS = "R1-S202610"
PERF_USERS = 10_000


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)


USERS_SQL = """
    INSERT INTO users (id, username, username_lower, password_hash, created_at,
                       games_played, wins, losses, draws, player_id, banned, deleted_at,
                       rank_tier, rank_points, rank_streak, total_ranked_games,
                       season_ranked_games, total_gr, season_gr, highest_gr, gr_season_id)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def user(uid: int, name: str, tier: int = 6, points: int = 40, streak: int = 2,
         ranked_total: int | None = 22, ranked_season: int | None = 9,
         wins: int = 10, played: int | None = 40, banned: int | None = 0,
         deleted: str | None = None, season: str = SEASON) -> tuple:
    name = f"Synthetic-{name}"
    return (uid, name, name.lower(), "!no-synthetic-login!", STAMP, played, wins, 7, 3,
            f"T{abs(uid):05}" if uid > 0 else None, banned, deleted, tier, points, streak,
            ranked_total, ranked_season, 800.0 + (abs(uid) % 997), 1220.0, 1250.0, season)


CONTRACT_USERS = (
    user(1, "Tier", tier=7, points=0, streak=0, ranked_total=20, ranked_season=8),
    user(2, "Points", points=41),
    user(3, "Streak", streak=3),
    user(4, "Ranked", ranked_total=25, ranked_season=10),
    user(5, "Wins", wins=11),
    user(7, "Beta"),  # inserted before exact tie Alpha; username_lower, not the id, breaks it
    user(6, "alpha"),
    user(8, "Exact", points=5, ranked_total=20, ranked_season=8, played=20, banned=None),
    user(9, "TotalOnly", tier=8, ranked_total=20, ranked_season=7),
    user(10, "SeasonOnly", tier=8, ranked_total=19, ranked_season=8),
    user(11, "FewGames", tier=10, played=7),
    user(12, "Banned", tier=10, banned=1),
    user(13, "Deleted", tier=10, deleted=STAMP),
    user(14, "NullRanked", tier=10, ranked_total=None, ranked_season=None),
    user(15, "NullPlayed", tier=10, played=None),
    user(16, "SeasonBoundary", tier=5, ranked_total=20, ranked_season=8, played=8),
)
PAST_USERS = (
    user(20, "PreviousR1", tier=9, season=PREVIOUS),
    user(21, "Legacy", tier=9, points=50, season="S1"),
    user(22, "DeletedPrevious", tier=10, deleted=STAMP, season=PREVIOUS),
)
SIGNED_USERS = (user(-1, "NegativeID", tier=9), user(0, "ZeroID", tier=9))


def paint(color: str) -> dict[str, str]:
    return {"kind": "solid", "color": color}


GRADIENT = {"kind": "gradient", "angle": 135, "colors": ["#306090", "#70A0F0"]}
THEME = {"kind": "theme", "light": paint("#CC2200"), "dark": paint("#4488CC")}


def ast(*segments: tuple[str, str, dict]) -> str:
    return json.dumps({"version": 1, "segments": [
        {"id": sid, "text": text, "paint": brush} for sid, text, brush in segments
    ]}, ensure_ascii=False, separators=(",", ":"))


CATALOG = (
    ("ribbon", "Ribbon", "#00AACC", 1, ""),
    ("prism", "Prism", "#000000", 1,
     ast(("prism-first", "初", paint("#010203")), ("prism-dusk", "暮", GRADIENT))),
    ("ink", "Ink", "#000000", 1, ast(("ink-night", "绘", THEME))),
    ("inactive", "Inactive", "#FF0000", 0, ast(("inactive-segment", "X", paint("#FF0000")))),
    ("zero", "Zero", "#445566", 1, ast(("zero-segment", "Z", paint("#445566")))),
    ("unowned", "Unowned", "#123456", 1, ast(("unowned-segment", "?", paint("#123456")))),
    ("legacy", "Fallback", "#ABCDEF", 1, "{not JSON"),
)


def seed_titles(conn: sqlite3.Connection, db: ModuleType, shape: str) -> None:
    conn.executemany("""
        INSERT INTO title_catalog (title_id, name, color, active, style_json, style_markup,
                                   created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 'ignored markup', ?, ?)
    """, ((tid, name, color, active, style, STAMP, STAMP)
          for tid, name, color, active, style in CATALOG))
    if shape == "dense":
        inventory = ((uid, tid, quantity) for uid in range(1, PERF_USERS + 1)
                     for tid, quantity in (("ribbon", 2), ("prism", 1), ("ink", 1)))
        equipment = ((uid, slot, tid) for uid in range(1, PERF_USERS + 1)
                     for slot, tid in ((3, "ribbon"), (1, "ribbon"), (2, "prism")))
        preferences = ((uid, "ink", "ink-night") for uid in range(1, PERF_USERS + 1))
    else:
        legacy_seg = db.solid_title_style("Fallback", "#ABCDEF")["segments"][0]["id"]
        inventory = [(1, "ribbon", 2), (1, "prism", 1), (1, "ink", 1), (2, "inactive", 1),
                     (2, "zero", 0), (2, "prism", 1), (3, "prism", 1), (4, "ribbon", 1),
                     (5, "zero", 0), (6, "legacy", 1), (8, "prism", 1), (10, "prism", 1)]
        equipment = [(1, 3, "ribbon"), (1, 1, "ribbon"), (1, 2, "prism"), (2, 3, "prism"),
                     (2, 1, "inactive"), (2, 2, "zero"), (3, 2, "prism"), (4, 1, "ribbon"),
                     (6, 1, "legacy"), (8, 1, "prism"), (10, 1, "prism")]
        preferences = [(1, "ink", "ink-night"), (2, "inactive", "inactive-segment"),
                       (3, "prism", "  prism-dusk  "), (4, "unowned", "unowned-segment"),
                       (5, "zero", "zero-segment"), (6, "legacy", legacy_seg),
                       (8, "prism", "no-such-segment"), (9, None, None), (10, "prism", None)]
        if shape == "signed":
            inventory += [(-1, "prism", 1), (0, "ink", 1)]
            equipment += [(-1, 1, "prism"), (0, 1, "ink")]
            preferences += [(-1, "prism", "prism-dusk"), (0, "ink", "ink-night")]
    conn.executemany("""
        INSERT INTO user_titles (user_id, title_id, quantity, acquired_at) VALUES (?, ?, ?, ?)
    """, ((*row, STAMP) for row in inventory))
    conn.executemany("""
        INSERT INTO user_title_equipment (user_id, equipped_slot, title_id) VALUES (?, ?, ?)
    """, equipment)
    conn.executemany("""
        INSERT INTO user_title_preferences (user_id, name_title_id, name_segment_id, updated_at)
        VALUES (?, ?, ?, ?)
    """, ((*row, STAMP) for row in preferences))


def seed(conn: sqlite3.Connection, db: ModuleType, shape: str) -> None:
    if shape == "empty":
        return
    if shape in {"sparse", "dense"}:
        conn.executemany(USERS_SQL, (
            user(uid, f"Bench-{uid:05}", tier=uid % 10 + 1, points=uid % 747, streak=uid % 7,
                 ranked_total=uid % 123, ranked_season=uid % 83, wins=uid % 73, played=uid % 197)
            for uid in range(1, PERF_USERS + 1)
        ))
    else:
        conn.executemany(USERS_SQL, CONTRACT_USERS)
        if shape == "past":
            conn.executemany(USERS_SQL, PAST_USERS)
        elif shape == "signed":
            conn.executemany(USERS_SQL, SIGNED_USERS)
    if shape != "sparse":
        seed_titles(conn, db, shape)
