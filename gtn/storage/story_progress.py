"""SQLite persistence for story clears, plays, and discoveries."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from itertools import chain
from typing import Protocol


_OpenConnection = Callable[[], AbstractContextManager[sqlite3.Connection]]
_ProgressPayload = dict[str, object]
_DiscoveryKey = tuple[str, str, str]


class _CompletionRecorder(Protocol):
    def __call__(
        self,
        conn: sqlite3.Connection,
        /,
        *,
        source_kind: str,
        source_id: str,
        user_id: int | str,
        character_id: str,
        difficulty: str,
        journey_mode: str | None,
        completed_at: str,
    ) -> bool: ...


def _record_story_completion_conn(
    conn: sqlite3.Connection,
    *,
    source_kind,
    source_id,
    user_id,
    character_id,
    difficulty,
    journey_mode,
    completed_at,
) -> bool:
    from gtn.rules.story_progress import (
        normalize_story_character_id,
        normalize_story_difficulty,
        normalize_story_journey_mode,
    )

    source_kind = str(source_kind or '').strip().lower()
    source_id = str(source_id or '').strip()
    user_id = int(user_id)
    if source_kind not in {'solo', 'coop'} or not source_id or len(source_id) > 96:
        raise ValueError('INVALID_STORY_COMPLETION_SOURCE')
    character_id = normalize_story_character_id(character_id)
    difficulty = normalize_story_difficulty(difficulty)
    journey_mode = normalize_story_journey_mode(journey_mode)
    cursor = conn.execute(
        '''INSERT OR IGNORE INTO story_progress_completions
           (source_kind, source_id, user_id, character_id, difficulty,
            journey_mode, completed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)''',
        (
            source_kind,
            source_id,
            user_id,
            character_id,
            difficulty,
            journey_mode,
            completed_at,
        ),
    )
    if cursor.rowcount != 1:
        return False
    # 休闲花园门票（设计 2026-09-26）：故事通关渠道——非 EZ 难度通关 1 张/天。
    if str(difficulty or '').lower() != 'easy':
        try:
            from gtn.minigames import leisure_ticket as _lt
            _lt.claim_daily_channel_ticket(conn, user_id, _lt.CHANNEL_STORY)
        except Exception:
            pass
    standard_delta = 1 if journey_mode == 'standard' else 0
    boss_rush_delta = 1 if journey_mode == 'boss_rush' else 0
    conn.execute(
        '''INSERT INTO story_progress
           (user_id, character_id, difficulty, standard_clears,
            boss_rush_clears, first_cleared_at, last_cleared_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id, character_id, difficulty) DO UPDATE SET
               standard_clears = story_progress.standard_clears + excluded.standard_clears,
               boss_rush_clears = story_progress.boss_rush_clears + excluded.boss_rush_clears,
               first_cleared_at = COALESCE(story_progress.first_cleared_at, excluded.first_cleared_at),
               last_cleared_at = excluded.last_cleared_at''',
        (
            user_id,
            character_id,
            difficulty,
            standard_delta,
            boss_rush_delta,
            completed_at,
            completed_at,
        ),
    )
    return True


def record_story_completion(
    source_kind,
    source_id,
    user_id,
    character_id,
    difficulty,
    journey_mode='standard',
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
    record_completion_conn: _CompletionRecorder,
) -> bool:
    """Record one full-journey clear exactly once."""

    now = utc_now_iso()
    with open_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        recorded = record_completion_conn(
            conn,
            source_kind=source_kind,
            source_id=source_id,
            user_id=user_id,
            character_id=character_id,
            difficulty=difficulty,
            journey_mode=journey_mode,
            completed_at=now,
        )
        conn.commit()
    return recorded


def get_story_progress(user_id, *, open_connection: _OpenConnection) -> _ProgressPayload:
    from gtn.rules.story_progress import build_story_progress_payload

    user_id = int(user_id)
    with open_connection() as conn:
        rows = conn.execute(
            '''SELECT character_id, difficulty, standard_clears,
                      boss_rush_clears, first_cleared_at, last_cleared_at
               FROM story_progress
               WHERE user_id = ?
               ORDER BY character_id ASC, difficulty ASC''',
            (user_id,),
        ).fetchall()
        plays = conn.execute(
            '''SELECT character_id, plays FROM story_character_plays
               WHERE user_id = ?''',
            (user_id,),
        ).fetchall()
    return build_story_progress_payload(
        [dict(row) for row in rows],
        [dict(row) for row in plays],
    )


def record_story_play(
    user_id,
    character_id,
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
) -> bool:
    """故事角色「玩过」计数（平衡 2026-10-07）：创建对局即计 1 次，
    开局直接放弃也算——用于下一名角色的解锁条件。"""
    from gtn.rules.story_progress import normalize_story_character_id

    user_id = int(user_id)
    character_id = normalize_story_character_id(character_id)
    now = utc_now_iso()
    with open_connection() as conn:
        conn.execute(
            '''INSERT INTO story_character_plays
               (user_id, character_id, plays, first_played_at, last_played_at)
               VALUES (?, ?, 1, ?, ?)
               ON CONFLICT(user_id, character_id) DO UPDATE SET
                   plays = story_character_plays.plays + 1,
                   last_played_at = excluded.last_played_at''',
            (user_id, character_id, now, now),
        )
        conn.commit()
    return True


def get_story_progress_for_users(
    user_ids,
    *,
    get_progress: Callable[[int], _ProgressPayload],
) -> dict[int, _ProgressPayload]:
    normalized_ids = sorted({int(user_id) for user_id in (user_ids or ())})
    return {
        user_id: get_progress(user_id)
        for user_id in normalized_ids
    }


def list_story_discoveries(
    user_id, *, open_connection: _OpenConnection,
) -> list[dict[str, object]]:
    user_id = int(user_id)
    with open_connection() as conn:
        rows = conn.execute(
            '''SELECT user_id, content_type, content_id, variant, first_run_id,
                      first_seen_at, last_seen_at, seen_count, viewed_at
               FROM story_discoveries
               WHERE user_id = ?
               ORDER BY first_seen_at ASC, content_type ASC, content_id ASC,
                        variant ASC''',
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _pending_discoveries(
    conn: sqlite3.Connection, user_id: int, candidates: list[_DiscoveryKey],
) -> list[_DiscoveryKey]:
    get_limit = getattr(conn, 'getlimit', None)
    parameter_limit = get_limit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) if get_limit else 999
    if len(candidates) * 3 + 1 > parameter_limit:
        # Very large inputs still use one read snapshot at the binding limit.
        existing = {
            (row['content_type'], row['content_id'], row['variant'])
            for row in conn.execute(
                '''SELECT content_type, content_id, variant
                   FROM story_discoveries WHERE user_id = ?''',
                (user_id,),
            )
        }
        return [key for key in candidates if key not in existing]

    placeholders = ','.join(['(?, ?, ?)'] * len(candidates))
    missing = {
        (row['content_type'], row['content_id'], row['variant'])
        for row in conn.execute(
            f'''
            WITH candidates(content_type, content_id, variant) AS (VALUES {placeholders})
            SELECT c.content_type, c.content_id, c.variant
            FROM candidates c
            WHERE NOT EXISTS (
                SELECT 1 FROM story_discoveries d
                WHERE d.user_id = ? AND d.content_type = c.content_type
                  AND d.content_id = c.content_id AND d.variant = c.variant
            )
            ''',
            (*chain.from_iterable(candidates), user_id),
        )
    }
    return [key for key in candidates if key in missing]


def record_story_discoveries(
    user_id,
    discoveries,
    run_id=None,
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
) -> list[dict[str, object]]:
    """Insert newly visible story content in one short write transaction."""
    with open_connection() as conn:
        inserted = record_story_discoveries_conn(conn, user_id, discoveries, run_id, now=utc_now_iso())
        conn.commit()
    return inserted


def record_story_discoveries_conn(conn, user_id, discoveries, run_id, *, now):
    """Record discoveries alongside the action that revealed them."""
    user_id = int(user_id)
    normalized: list[_DiscoveryKey] = []
    seen = set()
    for discovery in discoveries or ():
        if not isinstance(discovery, dict):
            continue
        content_type = str(discovery.get('content_type') or '').strip().lower()
        content_id = str(discovery.get('content_id') or '').strip()
        variant = str(discovery.get('variant') or 'base').strip().lower()
        if not content_type or not content_id:
            continue
        key = (content_type, content_id, variant)
        if key in seen:
            continue
        seen.add(key)
        normalized.append(key)
    if not normalized:
        return []

    run_id = str(run_id or '').strip() or None
    pending = _pending_discoveries(conn, user_id, normalized)
    if not pending:
        return []
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    conn.executemany(
        '''INSERT OR IGNORE INTO story_discoveries
           (user_id, content_type, content_id, variant, first_run_id,
            first_seen_at, last_seen_at, seen_count, viewed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, 1, NULL)''',
        [
            (user_id, content_type, content_id, variant, run_id, now, now)
            for content_type, content_id, variant in pending
        ],
    )
    inserted_rows = conn.execute(
        '''SELECT user_id, content_type, content_id, variant, first_run_id,
                  first_seen_at, last_seen_at, seen_count, viewed_at
           FROM story_discoveries
           WHERE user_id = ? AND first_seen_at = ?
           ORDER BY content_type ASC, content_id ASC, variant ASC''',
        (user_id, now),
    ).fetchall()
    inserted = {
        (row['content_type'], row['content_id'], row['variant']): dict(row)
        for row in inserted_rows
    }
    return [inserted[key] for key in pending if key in inserted]


def mark_story_discoveries_viewed(
    user_id,
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
) -> int:
    user_id = int(user_id)
    now = utc_now_iso()
    with open_connection() as conn:
        cursor = conn.execute(
            '''UPDATE story_discoveries
               SET viewed_at = ?
               WHERE user_id = ? AND viewed_at IS NULL''',
            (now, user_id),
        )
        conn.commit()
    return int(cursor.rowcount or 0)
