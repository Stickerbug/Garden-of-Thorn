"""Read activity from permanent match history and rebuild account statistics."""

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, closing
from functools import partial
from sqlite3 import Connection, Cursor, Row
from typing import Any


_Connect = Callable[[], AbstractContextManager[Connection]]
# Historic JSON can hold non-mappings or malformed field values. The loader
# and parsing paths retain their existing fallbacks and exceptions.
_JsonLoader = Callable[[object, object], Any]
_Summary = Mapping[str, Any]
_UsernameNormalizer = Callable[[object], str]
_ResolvePlayerIds = Callable[
    [Connection, Row, set[int], dict[str, int] | None], tuple[list[int | None], int]
]


def _match_side_action_counts_for_stats(summary: _Summary, mode: object = '') -> list[int]:
    side_counts = summary.get('valid_action_counts_by_side')
    if isinstance(side_counts, list) and len(side_counts) >= 2:
        try:
            return [int(side_counts[0] or 0), int(side_counts[1] or 0)]
        except (TypeError, ValueError):
            pass
    counts = summary.get('valid_action_counts')
    if not isinstance(counts, dict):
        return [0, 0]

    def _count_for(index: int) -> int:
        return int(counts.get(index, counts.get(str(index), 0)) or 0)

    if str(mode or '').lower() == '2v2':
        return [_count_for(0) + _count_for(1), _count_for(2) + _count_for(3)]
    return [_count_for(0), _count_for(1)]


def _match_has_action_counts_for_stats(summary: _Summary) -> bool:
    side_counts = summary.get('valid_action_counts_by_side')
    if isinstance(side_counts, list) and len(side_counts) >= 2:
        return True
    counts = summary.get('valid_action_counts')
    return isinstance(counts, dict)


def recorded_match_activity_rejection(
    summary: _Summary,
    *,
    row: Row | None = None,
    mode: object = '',
    get_min_duration_seconds: Callable[[], float],
    get_min_actions_per_side: Callable[[], int],
    has_action_counts: Callable[[_Summary], bool],
    side_action_counts: Callable[[_Summary, object], list[int]],
) -> str:
    """Return a rejection reason for archived activity, or an empty string."""
    try:
        stored_duration = row['duration_seconds'] if row is not None else None
        duration = int(stored_duration or summary.get('duration_seconds') or 0)
    except (TypeError, ValueError):
        duration = 0
    if duration < get_min_duration_seconds():
        return 'too_short'
    if has_action_counts(summary):
        side_counts = side_action_counts(summary, row['mode'] if row is not None else mode)
        if len(side_counts) < 2 or any(int(value or 0) < get_min_actions_per_side() for value in side_counts[:2]):
            return 'not_enough_actions'
    return ''


def _match_winner_user_ids_for_stats(
    row: Row, summary: _Summary, player_ids: Sequence[int | None],
) -> tuple[set[int], bool]:
    raw_result = str(row['result'] or summary.get('result') or '').lower()
    if raw_result == 'draw':
        return set(), True
    winner_values = summary.get('winner_user_ids')
    winner_ids = set()
    if isinstance(winner_values, list):
        for value in winner_values:
            try:
                if value is not None:
                    winner_ids.add(int(value))
            except (TypeError, ValueError):
                pass
    if winner_ids:
        return winner_ids, False
    try:
        winner_index = int(row['winner_index']) if row['winner_index'] is not None else None
    except (TypeError, ValueError):
        winner_index = None
    if winner_index is None or winner_index < 0:
        return set(), True
    mode = str(row['mode'] or summary.get('mode') or '').lower()
    indices = {0: [0, 1], 1: [2, 3]}.get(winner_index, []) if mode == '2v2' else [winner_index]
    for idx in indices:
        if 0 <= idx < len(player_ids):
            try:
                if player_ids[idx] is not None:
                    winner_ids.add(int(player_ids[idx]))
            except (TypeError, ValueError):
                pass
    return winner_ids, False


def _match_player_ids_for_stats(
    conn: Connection,
    row: Row,
    user_ids: set[int],
    username_key_to_id: dict[str, int] | None = None,
    *,
    load_json: _JsonLoader,
    sanitize_username: _UsernameNormalizer,
    normalize_username_key: _UsernameNormalizer,
    find_user_row_by_username_key: Callable[[Connection, str], Row | None],
) -> tuple[list[int | None], int]:
    raw_ids = load_json(row['player_ids_json'] if 'player_ids_json' in row.keys() else '[]', [])
    raw_names = load_json(row['player_names_json'] if 'player_names_json' in row.keys() else '[]', [])
    max_len = max(len(raw_ids) if isinstance(raw_ids, list) else 0, len(raw_names) if isinstance(raw_names, list) else 0)
    normalized = []
    recovered = 0
    for idx in range(max_len):
        uid = None
        if isinstance(raw_ids, list) and idx < len(raw_ids):
            try:
                uid = int(raw_ids[idx]) if raw_ids[idx] is not None else None
            except (TypeError, ValueError):
                uid = None
            if uid not in user_ids:
                uid = None
        if uid is None and isinstance(raw_names, list) and idx < len(raw_names):
            name = sanitize_username(raw_names[idx])
            if name:
                if isinstance(username_key_to_id, dict):
                    uid = username_key_to_id.get(normalize_username_key(name))
                    if uid in user_ids:
                        recovered += 1
                    else:
                        uid = None
                else:
                    row_user = find_user_row_by_username_key(conn, name)
                    if row_user is not None:
                        uid = int(row_user['id'])
                        if uid in user_ids:
                            recovered += 1
                        else:
                            uid = None
        normalized.append(uid)
    return normalized, recovered


def _seed_rebuild_users(
    conn: Connection, normalize_username_key: _UsernameNormalizer,
) -> tuple[set[int], dict[str, int]]:
    user_rows = conn.execute('SELECT id, username FROM users').fetchall()
    user_ids = {int(row['id']) for row in user_rows}
    username_key_to_id = {}
    for row in user_rows:
        key = normalize_username_key(row['username'])
        if key and key not in username_key_to_id:
            username_key_to_id[key] = int(row['id'])
    return user_ids, username_key_to_id


def _open_rebuild_matches(conn: Connection) -> Cursor:
    return conn.execute('SELECT * FROM matches ORDER BY id ASC')


def rebuild_user_stats_from_matches(
    *,
    connect: _Connect,
    load_json: _JsonLoader,
    normalize_username_key: _UsernameNormalizer,
    get_min_duration_seconds: Callable[[], int],
    get_min_actions_per_side: Callable[[], int],
    has_action_counts: Callable[[_Summary], bool],
    side_action_counts: Callable[[_Summary, object], list[int]],
    resolve_player_ids: _ResolvePlayerIds,
    winner_user_ids: Callable[[Row, _Summary, Sequence[int | None]], tuple[set[int], bool]],
) -> dict[str, int]:
    """Recompute account W/L/D from persisted match summaries."""
    with connect() as conn:
        user_ids, username_key_to_id = _seed_rebuild_users(conn, normalize_username_key)
        totals = {uid: {'games_played': 0, 'wins': 0, 'losses': 0, 'draws': 0} for uid in user_ids}
        counted_matches = 0
        skipped_matches = 0
        recovered_player_refs = 0
        activity_rejection = partial(
            recorded_match_activity_rejection,
            get_min_duration_seconds=get_min_duration_seconds,
            get_min_actions_per_side=get_min_actions_per_side,
            has_action_counts=has_action_counts,
            side_action_counts=side_action_counts,
        )
        with closing(_open_rebuild_matches(conn)) as rows:
            for row in rows:
                summary = load_json(row['summary_json'], {})
                if str(row['result'] or summary.get('result') or '').lower() not in ('win', 'draw', 'finished'):
                    skipped_matches += 1
                    continue
                if activity_rejection(summary, row=row):
                    skipped_matches += 1
                    continue
                normalized_player_ids, recovered = resolve_player_ids(conn, row, user_ids, username_key_to_id)
                recovered_player_refs += recovered
                participants = [uid for uid in normalized_player_ids if uid in user_ids]
                if not participants:
                    skipped_matches += 1
                    continue
                winner_ids, is_draw = winner_user_ids(row, summary, normalized_player_ids)
                counted_matches += 1
                for uid in participants:
                    totals[uid]['games_played'] += 1
                    if is_draw:
                        totals[uid]['draws'] += 1
                    elif uid in winner_ids:
                        totals[uid]['wins'] += 1
                    else:
                        totals[uid]['losses'] += 1
        for uid, stats in totals.items():
            conn.execute(
                'UPDATE users SET games_played = ?, wins = ?, losses = ?, draws = ? WHERE id = ?',
                (stats['games_played'], stats['wins'], stats['losses'], stats['draws'], uid),
            )
        conn.commit()
        return {
            'users': len(totals),
            'matches': counted_matches + skipped_matches,
            'counted_matches': counted_matches,
            'skipped_matches': skipped_matches,
            'recovered_player_refs': recovered_player_refs,
        }


def rebuild_user_play_seconds_from_matches(
    *,
    connect: _Connect,
    normalize_username_key: _UsernameNormalizer,
    resolve_player_ids: _ResolvePlayerIds,
) -> dict[str, int]:
    with connect() as conn:
        user_ids, username_key_to_id = _seed_rebuild_users(conn, normalize_username_key)
        totals = {uid: 0 for uid in user_ids}
        counted_matches = 0
        recovered_player_refs = 0
        matches = 0
        with closing(_open_rebuild_matches(conn)) as rows:
            for row in rows:
                matches += 1
                try:
                    duration = max(0, int(row['duration_seconds'] or 0))
                except (TypeError, ValueError):
                    duration = 0
                if duration <= 0:
                    continue
                player_ids, recovered = resolve_player_ids(conn, row, user_ids, username_key_to_id)
                recovered_player_refs += recovered
                added = False
                for value in player_ids:
                    uid = value
                    if uid in totals:
                        totals[uid] += duration
                        added = True
                if added:
                    counted_matches += 1
        for uid, seconds in totals.items():
            conn.execute(
                'UPDATE users SET play_seconds = ? WHERE id = ?',
                (int(seconds), uid),
            )
        conn.commit()
        return {
            'users': len(totals),
            'matches': matches,
            'counted_matches': counted_matches,
            'total_seconds': sum(totals.values()),
            'recovered_player_refs': recovered_player_refs,
        }
