"""Persist match summaries and maintain the participant lookup index."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from sqlite3 import Connection
from typing import Any, Protocol


class _JsonCodec(Protocol):
    def dumps(self, value: object, /, *, ensure_ascii: bool) -> str: ...


def _positive_participant_ids(values: Iterable[Any]) -> Iterator[int]:
    for value in values:
        try:
            user_id = int(value)
        except (TypeError, ValueError):
            continue
        if user_id > 0:
            yield user_id


def save_match_summary(
    summary: Mapping[str, Any] | Iterable[tuple[str, Any]] | None,
    *,
    connect: Callable[[], Connection],
    resolve_json: Callable[[], _JsonCodec],
) -> int:
    data = dict(summary or {})
    with connect() as conn:
        cur = conn.execute(
            '''
            INSERT INTO matches (
                mode, started_at, ended_at, duration_seconds, player_names_json, player_ids_json,
                winner_name, winner_index, rounds, mod_source, mod_hash, result, summary_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                data.get('mode'),
                data.get('started_at'),
                data.get('ended_at'),
                data.get('duration_seconds'),
                resolve_json().dumps(data.get('players') or [], ensure_ascii=False),
                resolve_json().dumps(data.get('player_ids') or [], ensure_ascii=False),
                data.get('winner_name'),
                data.get('winner_index'),
                data.get('rounds'),
                data.get('mod_source'),
                data.get('mod_hash'),
                data.get('result'),
                resolve_json().dumps(data, ensure_ascii=False),
            ),
        )
        match_id = int(cur.lastrowid or 0)
        participants = [
            (match_id, user_id)
            for user_id in _positive_participant_ids(data.get('player_ids') or [])
        ]
        if participants:
            conn.executemany(
                'INSERT OR IGNORE INTO match_participants(match_id, user_id) VALUES (?, ?)',
                participants,
            )
        conn.commit()
        return match_id


def backfill_match_participants_conn(
    conn: Connection, *, load_json: Callable[[str | None, list[object]], Any],
) -> int:
    """Fill ``match_participants`` for matches recorded before it existed.

    Idempotent and incremental: only rows newer than the highest ``match_id``
    already indexed are scanned, so the first startup pays one pass over the
    existing matches table and later startups scan nothing.
    """

    row = conn.execute(
        'SELECT MAX(match_id) AS last_match FROM match_participants'
    ).fetchone()
    try:
        last_match = int(row['last_match'] or 0)
    except (TypeError, ValueError):
        last_match = 0
    rows = conn.execute(
        '''
        SELECT id, player_ids_json, player_names_json FROM matches
        WHERE id > ?
        ORDER BY id
        ''',
        (last_match,),
    ).fetchall()
    entries = []
    resolved_names = {}
    # Read the complete statement snapshot, then free each raw row as we index it.
    rows.reverse()
    while rows:
        match_row = rows.pop()
        match_id = int(match_row['id'])
        user_ids = dict.fromkeys(_positive_participant_ids(load_json(match_row['player_ids_json'], [])))
        if not user_ids:
            # 更老的对局只存了名字（player_ids_json 为空），按 username_lower
            # 解析一次；这些行以后不会再被扫到（回填游标是 MAX(match_id)）。
            for raw_name in load_json(match_row['player_names_json'], []):
                key = str(raw_name or '').strip().lower()
                if not key:
                    continue
                if key not in resolved_names:
                    found = conn.execute(
                        'SELECT id FROM users WHERE username_lower = ?',
                        (key,),
                    ).fetchone()
                    resolved_names[key] = int(found['id']) if found is not None else None
                user_id = resolved_names[key]
                if user_id:
                    user_ids[int(user_id)] = None
        for user_id in user_ids:
            entries.append((match_id, user_id))
    if entries:
        conn.executemany(
            'INSERT OR IGNORE INTO match_participants(match_id, user_id) VALUES (?, ?)',
            entries,
        )
        conn.commit()
    return len(entries)
