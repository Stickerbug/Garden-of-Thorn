"""Historical match summaries and perspective-specific results, without SQL.

The legacy database adapter supplies its username normalization, JSON loader,
and neighboring projection bindings at call time.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any, Protocol


class _MatchRow(Protocol):
    def __getitem__(self, key: str, /) -> Any: ...

    def keys(self) -> Collection[str]: ...


_Summary = Mapping[str, Any]
_WINNER_SEPARATOR = re.compile(r'\s*/\s*|\s*,\s*')


def match_winner_keys(
    row: _MatchRow, player_names: Sequence[Any], summary: _Summary, *,
    normalize_username_key: Callable[[object], str],
) -> set[str]:
    winner_keys = set()
    winner_name = str(row['winner_name'] or '').strip()
    winner_key = normalize_username_key(winner_name) if winner_name else ''
    if winner_name and winner_key not in {'draw', '平局'}:
        parts = _WINNER_SEPARATOR.split(winner_name)
        if len(parts) == 1:
            winner_keys.add(winner_key)
        else:
            for part in parts:
                part_key = normalize_username_key(part)
                if part_key and part_key not in {'draw', '平局'}:
                    winner_keys.add(part_key)
    try:
        winner_index = int(row['winner_index']) if row['winner_index'] is not None else None
    except (TypeError, ValueError):
        winner_index = None
    mode = str(row['mode'] or summary.get('mode') or '').lower()
    if winner_index is not None and winner_index >= 0:
        if mode == '2v2':
            for idx in ({0: [0, 1], 1: [2, 3]}.get(winner_index, [])):
                if 0 <= idx < len(player_names):
                    key = normalize_username_key(player_names[idx])
                    if key:
                        winner_keys.add(key)
        elif 0 <= winner_index < len(player_names):
            key = normalize_username_key(player_names[winner_index])
            if key:
                winner_keys.add(key)
    return winner_keys


def match_result_for_username(
    row: _MatchRow, username: Any, player_names: Sequence[Any], summary: _Summary, *,
    normalize_username_key: Callable[[object], str],
    winner_keys_for_match: Callable[[_MatchRow, Sequence[Any], _Summary], set[str]],
) -> str:
    raw_result = str(row['result'] or '').strip()
    lower_result = raw_result.lower()
    winner_name_key = normalize_username_key(row['winner_name'] or '')
    try:
        winner_index = int(row['winner_index']) if row['winner_index'] is not None else None
    except (TypeError, ValueError):
        winner_index = None
    if lower_result == 'draw' or winner_name_key in {'draw', '平局'} or winner_index == -1:
        return 'draw'
    user_key = normalize_username_key(username)
    if not user_key:
        return raw_result
    participant_keys = {key for name in (player_names or []) if (key := normalize_username_key(name))}
    winner_keys = winner_keys_for_match(row, player_names, summary)
    if winner_keys:
        return 'win' if user_key in winner_keys else 'loss'
    if user_key not in participant_keys:
        return raw_result
    return raw_result or 'finished'


def match_result_for_user(
    row: _MatchRow, perspective_user_id: Any = None, perspective_username: Any = None,
    player_names: Sequence[Any] | None = None, player_ids: Sequence[Any] | None = None,
    summary: _Summary | None = None, *,
    result_for_username: Callable[[_MatchRow, Any, Sequence[Any], _Summary], str],
) -> Any:
    if perspective_user_id is not None:
        try:
            uid = int(perspective_user_id)
        except (TypeError, ValueError):
            uid = None
        if uid is not None:
            ids = []
            for value in (player_ids or []):
                try:
                    ids.append(int(value))
                except (TypeError, ValueError):
                    ids.append(None)
            if uid in ids:
                raw_result = str(row['result'] or '').strip()
                try:
                    winner_index = int(row['winner_index']) if row['winner_index'] is not None else None
                except (TypeError, ValueError):
                    winner_index = None
                if raw_result.lower() == 'draw' or winner_index == -1:
                    return 'draw'
                winner_ids = set()
                for value in (summary or {}).get('winner_user_ids') or []:
                    try:
                        winner_ids.add(int(value))
                    except (TypeError, ValueError):
                        pass
                if winner_ids:
                    return 'win' if uid in winner_ids else 'loss'
                if winner_index is not None and winner_index >= 0:
                    mode = str(row['mode'] or (summary or {}).get('mode') or '').lower()
                    if mode == '2v2':
                        team_indices = {0: [0, 1], 1: [2, 3]}.get(winner_index, [])
                        return 'win' if any(0 <= idx < len(ids) and ids[idx] == uid for idx in team_indices) else 'loss'
                    if 0 <= winner_index < len(ids):
                        return 'win' if ids[winner_index] == uid else 'loss'
                return raw_result or 'finished'
    if perspective_username:
        return result_for_username(row, perspective_username, player_names or [], summary or {})
    return row['result']


def row_to_match_summary(
    row: _MatchRow | None, perspective_username: Any = None, perspective_user_id: Any = None, *,
    safe_json_loads: Callable[[Any, Any], Any],
    result_for_user: Callable[[_MatchRow, Any, Any, Sequence[Any], Sequence[Any], _Summary], Any],
) -> dict[str, Any] | None:
    if row is None:
        return None
    player_names = safe_json_loads(row['player_names_json'], [])
    player_ids = safe_json_loads(row['player_ids_json'] if 'player_ids_json' in row.keys() else '[]', [])
    summary = safe_json_loads(row['summary_json'], {})
    raw_result = row['result']
    result = result_for_user(row, perspective_user_id, perspective_username, player_names, player_ids, summary)
    return {
        'id': row['id'],
        'mode': row['mode'],
        'started_at': row['started_at'],
        'ended_at': row['ended_at'],
        'duration_seconds': row['duration_seconds'],
        'players': player_names,
        'player_ids': player_ids,
        'winner_name': row['winner_name'],
        'winner_index': row['winner_index'],
        'rounds': row['rounds'],
        'mod_source': row['mod_source'],
        'mod_hash': row['mod_hash'],
        'result': result,
        'result_raw': raw_result,
        'valid_for_ranking': bool(summary.get('valid_for_ranking', True)),
        'ranking_invalid_reason': summary.get('ranking_invalid_reason', ''),
        'gr_result': summary.get('gr_result'),
        'room_id': summary.get('room_id'),
    }
