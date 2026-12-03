"""SQLite achievement center, rewards, and match/live progress."""

from collections.abc import Callable, Mapping, Sequence
from sqlite3 import Connection, Row
from typing import Any, Protocol, TypeVar


# Look up db bindings before evaluating hook arguments, as a global lookup would.
_T = TypeVar('_T')
_Live = Callable[[], _T]
_Definition = Mapping[str, Any]
_Payload = dict[str, Any]
_Connect = Callable[[], Connection]
_Now = Callable[[], str]
_Allowed = Callable[[Connection, int], bool]
_Types = Callable[[], Mapping[str, Mapping[str, str]]]
_Definitions = Callable[[], Sequence[_Definition]]
_DefinitionMap = Callable[[], Mapping[str, _Definition]]
_AwardDew = Callable[[Connection, int, _Definition, str], bool]
_AwardTitle = Callable[[Connection, int, _Definition], bool]
_Unlock = Callable[[Connection, int, object, int, str], _Payload | None]
_Update = Callable[[Connection, int, _Definition, int, str], _Payload | None]
_RecordEvent = Callable[[Connection, Any, int, object, str], bool]


class _PublicPayload(Protocol):
    def __call__(
        self, defn: _Definition, row: Row | None, /, *, lang: object, progress_override: Any,
    ) -> _Payload: ...


class _UpsertTitle(Protocol):
    def __call__(
        self, conn: Connection, title_id: str, name: str, color: str, /, *,
        source_type: str, source_ref: str, purchasable: bool, active: bool,
    ) -> object: ...


class _RecordTitleMutation(Protocol):
    def __call__(
        self, conn: Connection, before_snapshot: _Payload, parent_revision_id: int, /, *,
        actor: dict[str, str], kind: str, message: str,
    ) -> object: ...


class _GrantTitle(Protocol):
    def __call__(
        self, conn: Connection, uid: int, title_id: str, /, *,
        acquired_source: str, acquired_ref: str, equip: bool,
    ) -> object: ...


def _achievement_localized_text(defn: _Definition, field: str, lang: object = 'zh') -> str:
    language = str(lang or 'zh').lower()
    if language not in {'zh', 'en', 'fr', 'ja'}:
        language = 'zh'
    values = defn.get(f'{field}_i18n') if isinstance(defn.get(f'{field}_i18n'), dict) else {}
    legacy_key = f'{field}_{"cn" if language == "zh" else language}'
    return str(
        values.get(language)
        or defn.get(legacy_key)
        or values.get('en')
        or defn.get(f'{field}_en')
        or values.get('zh')
        or defn.get(f'{field}_cn')
        or (defn.get('id') if field == 'name' else '')
        or ''
    )


def _achievement_public_payload(
    defn: _Definition, row: Row | Mapping[str, Any] | None = None, lang: object = 'zh',
    progress_override: Any = None, *, achievement_types: _Types,
    _achievement_localized_text: _Live[Callable[[_Definition, str, object], str]],
) -> _Payload:
    target = int(defn.get('target') or 1)
    row_progress = int(row['progress'] or 0) if row else 0
    if progress_override is not None:
        try:
            row_progress = max(row_progress, int(progress_override or 0))
        except (TypeError, ValueError):
            pass
    unlocked = bool(row and int(row['unlocked'] or 0)) or row_progress >= target
    hidden = bool(defn.get('hidden'))
    progress = row_progress
    type_key = str(defn.get('type') or 'milestone')
    if hidden and not unlocked:
        return {
            'id': defn['id'],
            'hidden': True,
            'unlocked': False,
            'type': 'hidden',
            'type_color': achievement_types()['hidden']['color'],
            'series': defn.get('series') or '',
            'name': _achievement_localized_text()(defn, 'name', lang),
            'description': '？',
            'true_description': _achievement_localized_text()(defn, 'description', lang),
            'progress': 0,
            'target': 1,
            'reward_dew': int(defn.get('reward_dew') or 0),
            'unlocked_at': None,
        }
    return {
        'id': defn['id'],
        'hidden': hidden,
        'unlocked': unlocked,
        'type': type_key,
        'type_color': achievement_types().get(type_key, achievement_types()['milestone'])['color'],
        'series': defn.get('series') or '',
        'name': _achievement_localized_text()(defn, 'name', lang),
        'description': (description := _achievement_localized_text()(defn, 'description', lang)),
        'true_description': description,
        'progress': min(progress, target),
        'target': target,
        'reward_dew': int(defn.get('reward_dew') or 0),
        'unlocked_at': row['unlocked_at'] if row else None,
    }


def get_user_achievement_center(
    user_id: Any, lang: object = 'zh', *, get_db_connection: _Connect, utc_now: _Now,
    achievement_definitions: _Definitions, achievement_def_map: _DefinitionMap,
    achievement_types: _Types, _award_achievement_reward_conn: _Live[_AwardDew],
    _update_achievement_progress_conn: _Live[_Update], _achievement_public_payload: _Live[_PublicPayload],
) -> _Payload:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return {'achievements': [], 'unlocked_count': 0,
                'total_count': sum(not defn.get('retired') for defn in achievement_definitions())}
    with get_db_connection() as conn:
        user = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        now = utc_now()
        unlocked_rows = conn.execute(
            'SELECT achievement_id FROM user_achievements WHERE user_id = ? AND unlocked = 1',
            (uid,),
        ).fetchall()
        changed = False
        for row in unlocked_rows:
            defn = achievement_def_map().get(str(row['achievement_id'] or ''))
            if defn and _award_achievement_reward_conn()(conn, uid, defn, now):
                changed = True
        if changed:
            conn.commit()
        rows = conn.execute(
            'SELECT * FROM user_achievements WHERE user_id = ?',
            (uid,),
        ).fetchall()
        row_map = {row['achievement_id']: row for row in rows}
        cumulative_metrics = {}
        if user is not None:
            cumulative_metrics = {
                'games_played': int(user['games_played'] or 0),
                'wins': int(user['wins'] or 0),
                'losses': int(user['losses'] or 0),
                'draws': int(user['draws'] or 0),
            }
            for defn in achievement_definitions():
                metric = str(defn.get('metric') or '')
                if metric in cumulative_metrics:
                    result = _update_achievement_progress_conn()(conn, uid, defn, cumulative_metrics.get(metric, 0), now)
                    if result:
                        changed = True
            if changed:
                conn.commit()
                rows = conn.execute(
                    'SELECT * FROM user_achievements WHERE user_id = ?',
                    (uid,),
                ).fetchall()
                row_map = {row['achievement_id']: row for row in rows}
        items = []
        for defn in achievement_definitions():
            row = row_map.get(defn['id'])
            if defn.get('retired') and not (row and int(row['unlocked'] or 0)):
                continue
            payload = _achievement_public_payload()(
                defn,
                row,
                lang=lang,
                progress_override=cumulative_metrics.get(str(defn.get('metric') or '')),
            )
            if (defn.get('invisible_until_unlocked') or defn.get('type') == 'easter_egg') and not payload.get('unlocked'):
                continue
            items.append(payload)
        items.sort(key=lambda item: (item['type'] == 'hidden', not item['unlocked'], item['type'], item.get('series') or item['id'], item['id']))
        return {
            'achievements': items,
            'unlocked_count': sum(1 for item in items if item['unlocked']),
            'total_count': len(items),
            'type_colors': {key: value['color'] for key, value in achievement_types().items()},
        }


def _award_achievement_reward_conn(
    conn: Connection, user_id: Any, defn: _Definition, now: str | None = None, *,
    _reputation_allows_achievement_conn: _Live[_Allowed],
    _achievement_currency_awarded: _Live[Callable[[Connection, int, object], int]],
    scale_dew_gain_conn: _Live[Callable[[Connection, int], int]], utc_now: _Now,
) -> bool:
    uid = int(user_id)
    if not _reputation_allows_achievement_conn()(conn, uid):
        return False
    reward = int(defn.get('reward_dew') or 0)
    already_awarded = _achievement_currency_awarded()(conn, uid, defn['id'])
    reward_delta = max(0, reward - already_awarded)
    if reward_delta <= 0:
        return False
    # 荆露获取全局倍率（控制台调控）
    reward_delta = scale_dew_gain_conn()(conn, reward_delta)
    if reward_delta <= 0:
        return False
    now = now or utc_now()
    user = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
    if user is None:
        return False
    free_before = int(user['thorn_dew_free'] or 0)
    paid_before = int(user['thorn_dew_paid'] or 0)
    free_after = free_before + reward_delta
    conn.execute('UPDATE users SET thorn_dew_free = ? WHERE id = ?', (free_after, uid))
    source_id = defn['id'] if already_awarded <= 0 else f"{defn['id']}:topup:{reward}"
    reason = f"成就：{defn.get('name_cn') or defn['id']}"
    if already_awarded > 0:
        reason += '（奖励补差）'
    conn.execute(
        '''
        INSERT INTO user_currency_transactions (
            user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
            balance_free_after, balance_paid_after, admin_username, created_at
        )
        VALUES (?, 'thorn_dew', ?, 0, ?, 'achievement', ?, ?, ?, '', ?)
        ''',
        (uid, reward_delta, reason, source_id, free_after, paid_before, now),
    )
    conn.execute(
        'UPDATE user_achievements SET reward_claimed = 1, updated_at = ? WHERE user_id = ? AND achievement_id = ?',
        (now, uid, defn['id']),
    )
    return True


def _award_achievement_title_conn(
    conn: Connection, user_id: Any, defn: _Definition, *,
    _normalize_title_id: _Live[Callable[[object], str]], normalize_title_color: _Live[Callable[[object], str | None]],
    _ensure_title_catalog_revision_state_conn: _Live[Callable[[Connection], int]],
    _title_catalog_snapshot_conn: _Live[Callable[[Connection], _Payload]],
    _upsert_title_catalog_conn: _Live[_UpsertTitle], _record_title_catalog_mutation_conn: _Live[_RecordTitleMutation],
    _grant_user_title_conn: _Live[_GrantTitle],
) -> bool:
    """Grant an optional title reward declared by a future achievement definition."""
    reward_title = defn.get('reward_title')
    if not reward_title:
        return False
    if isinstance(reward_title, str):
        title_id = _normalize_title_id()(reward_title)
        if not title_id:
            return False
    elif isinstance(reward_title, dict):
        name = str(reward_title.get('name') or reward_title.get('name_cn') or '').strip()
        color = normalize_title_color()(reward_title.get('color'))
        if not name or not color:
            return False
        title_id = _normalize_title_id()(reward_title.get('id')) or f"achievement:{_normalize_title_id()(defn.get('id'))}"
        if not title_id:
            return False
        parent_revision_id = _ensure_title_catalog_revision_state_conn()(conn)
        before_snapshot = _title_catalog_snapshot_conn()(conn)
        _upsert_title_catalog_conn()(
            conn,
            title_id,
            name,
            color,
            source_type='achievement',
            source_ref=str(defn.get('id') or ''),
            purchasable=False,
            active=True,
        )
        _record_title_catalog_mutation_conn()(
            conn,
            before_snapshot,
            parent_revision_id,
            actor={'username': 'system'},
            kind='achievement-title',
            message=f'Create achievement title {title_id}',
        )
    else:
        return False
    _grant_user_title_conn()(
        conn,
        int(user_id),
        title_id,
        acquired_source='achievement',
        acquired_ref=str(defn.get('id') or ''),
        equip=False,
    )
    return True


def _write_achievement_progress_if_increased(
    conn: Connection, uid: int, defn: _Definition, row: Row, current: int, now: str,
) -> None:
    if current > int(row['progress'] or 0):
        conn.execute(
            'UPDATE user_achievements SET progress = ?, updated_at = ? WHERE user_id = ? AND achievement_id = ?',
            (current, now, uid, defn['id']),
        )


def _unlock_achievement_conn(
    conn: Connection, user_id: Any, achievement_id: object, progress: Any = None,
    now: str | None = None, *, achievement_def_map: _DefinitionMap, achievement_types: _Types,
    _reputation_allows_achievement_conn: _Live[_Allowed], utc_now: _Now,
    _award_achievement_reward_conn: _Live[_AwardDew], _award_achievement_title_conn: _Live[_AwardTitle],
) -> _Payload | None:
    defn = achievement_def_map().get(str(achievement_id or ''))
    if not defn or defn.get('retired'):
        return None
    uid = int(user_id)
    if not _reputation_allows_achievement_conn()(conn, uid):
        return None
    now = now or utc_now()
    target = int(defn.get('target') or 1)
    progress_value = max(target, int(progress if progress is not None else target))
    row = conn.execute(
        'SELECT * FROM user_achievements WHERE user_id = ? AND achievement_id = ?',
        (uid, defn['id']),
    ).fetchone()
    if row and int(row['unlocked'] or 0):
        _write_achievement_progress_if_increased(conn, uid, defn, row, progress_value, now)
        _award_achievement_reward_conn()(conn, uid, defn, now)
        _award_achievement_title_conn()(conn, uid, defn)
        return None
    if row:
        conn.execute(
            '''
            UPDATE user_achievements
            SET progress = ?, unlocked = 1, unlocked_at = ?, reward_claimed = 1, updated_at = ?
            WHERE user_id = ? AND achievement_id = ?
            ''',
            (progress_value, now, now, uid, defn['id']),
        )
    else:
        conn.execute(
            '''
            INSERT INTO user_achievements (user_id, achievement_id, progress, unlocked, unlocked_at, reward_claimed, updated_at)
            VALUES (?, ?, ?, 1, ?, 1, ?)
            ''',
            (uid, defn['id'], progress_value, now, now),
        )
    reward = int(defn.get('reward_dew') or 0)
    _award_achievement_reward_conn()(conn, uid, defn, now)
    _award_achievement_title_conn()(conn, uid, defn)
    return {
        'id': defn['id'],
        'name_cn': defn.get('name_cn'),
        'name_en': defn.get('name_en'),
        'name_i18n': dict(defn.get('name_i18n') or {}),
        'description_cn': defn.get('description_cn') or '',
        'description_en': defn.get('description_en') or '',
        'description_i18n': dict(defn.get('description_i18n') or {}),
        'type': defn.get('type') or ('hidden' if defn.get('hidden') else 'milestone'),
        'type_color': achievement_types().get(
            defn.get('type') or ('hidden' if defn.get('hidden') else 'milestone'),
            achievement_types()['milestone'],
        )['color'],
        'hidden': bool(defn.get('hidden')),
        'reward_dew': reward,
    }


def _update_achievement_progress_conn(
    conn: Connection, user_id: Any, defn: _Definition, value: Any, now: str, *,
    _reputation_allows_achievement_conn: _Live[_Allowed], _unlock_achievement_conn: _Live[_Unlock],
) -> _Payload | None:
    if defn.get('retired'):
        return None
    uid = int(user_id)
    if not _reputation_allows_achievement_conn()(conn, uid):
        return None
    target = int(defn.get('target') or 1)
    current = max(0, int(value or 0))
    row = conn.execute(
        'SELECT * FROM user_achievements WHERE user_id = ? AND achievement_id = ?',
        (uid, defn['id']),
    ).fetchone()
    if row and int(row['unlocked'] or 0):
        _write_achievement_progress_if_increased(conn, uid, defn, row, current, now)
        return None
    if current >= target:
        return _unlock_achievement_conn()(conn, uid, defn['id'], current, now)
    if row:
        _write_achievement_progress_if_increased(conn, uid, defn, row, current, now)
    else:
        conn.execute(
            'INSERT INTO user_achievements (user_id, achievement_id, progress, unlocked, updated_at) VALUES (?, ?, ?, 0, ?)',
            (uid, defn['id'], current, now),
        )
    return None


def _record_achievement_match_event_conn(
    conn: Connection, match_id: Any, user_id: Any, achievement_id: object, now: str | None = None, *,
    utc_now: _Now, integrity_error: Callable[[], type[BaseException]],
) -> bool:
    try:
        mid = int(match_id)
        uid = int(user_id)
    except (TypeError, ValueError):
        return True
    aid = str(achievement_id or '')
    if not aid:
        return True
    try:
        conn.execute(
            '''
            INSERT INTO achievement_match_events (match_id, user_id, achievement_id, created_at)
            VALUES (?, ?, ?, ?)
            ''',
            (mid, uid, aid, now or utc_now()),
        )
        return True
    except integrity_error():
        return False


def process_match_achievements(
    match_id: Any, summary: Mapping[str, Any] | None, allow_incremental_flags: bool = True, *,
    get_db_connection: _Connect, utc_now: _Now, achievement_definitions: _Definitions,
    _update_achievement_progress_conn: _Live[_Update], _record_achievement_match_event_conn: _Live[_RecordEvent],
    _unlock_achievement_conn: _Live[_Unlock],
) -> _Payload:
    if not summary:
        return {'unlocked': [], 'skipped': 'no_summary'}
    player_ids = []
    for uid in summary.get('player_ids') or []:
        if uid is None:
            continue
        try:
            player_ids.append(int(uid))
        except (TypeError, ValueError):
            continue
    if not player_ids:
        return {'unlocked': [], 'skipped': 'no_registered'}
    winner_ids = {int(uid) for uid in (summary.get('winner_user_ids') or []) if uid is not None}
    mode = str(summary.get('mode') or '')
    flags_by_user = summary.get('achievement_flags_by_user') or {}
    metric_deltas_by_user = summary.get('achievement_metric_deltas_by_user') or {}
    unlocked = []
    now = utc_now()
    with get_db_connection() as conn:
        # Live awards can be in flight on another thread for the same account.
        conn.execute('BEGIN IMMEDIATE')
        user_rows = {
            int(row['id']): row
            for row in conn.execute(
                f"SELECT * FROM users WHERE id IN ({','.join(['?'] * len(set(player_ids)))})",
                tuple(sorted(set(player_ids))),
            ).fetchall()
        }
        for uid in sorted(set(player_ids)):
            user = user_rows.get(uid)
            if user is None:
                continue
            metrics = {
                'games_played': int(user['games_played'] or 0),
                'wins': int(user['wins'] or 0),
                'losses': int(user['losses'] or 0),
                'draws': int(user['draws'] or 0),
                'mode_1v1_played': 1 if mode == '1v1' else 0,
                'mode_1v1_win': 1 if mode == '1v1' and uid in winner_ids else 0,
                'mode_2v2_played': 1 if mode == '2v2' else 0,
                'mode_2v2_win': 1 if mode == '2v2' and uid in winner_ids else 0,
            }
            for defn in achievement_definitions():
                metric = defn.get('metric')
                if not metric or str(defn.get('type')) == 'hidden':
                    continue
                result = _update_achievement_progress_conn()(conn, uid, defn, metrics.get(metric, 0), now)
                if result:
                    unlocked.append({'user_id': uid, **result})
            user_metric_deltas = metric_deltas_by_user.get(str(uid)) or metric_deltas_by_user.get(uid) or {}
            if isinstance(user_metric_deltas, dict):
                for metric, raw_delta in user_metric_deltas.items():
                    try:
                        delta = max(0, int(raw_delta or 0))
                    except (TypeError, ValueError):
                        continue
                    if delta <= 0:
                        continue
                    metric = str(metric)
                    if not _record_achievement_match_event_conn()(conn, match_id, uid, f'metric:{metric}', now):
                        continue
                    for defn in achievement_definitions():
                        if defn.get('metric') != metric:
                            continue
                        existing = conn.execute(
                            'SELECT progress, unlocked FROM user_achievements WHERE user_id = ? AND achievement_id = ?',
                            (uid, defn['id']),
                        ).fetchone()
                        if existing is not None and int(existing['unlocked'] or 0):
                            continue
                        current = int(existing['progress'] or 0) if existing else 0
                        result = _update_achievement_progress_conn()(conn, uid, defn, current + delta, now)
                        if result:
                            unlocked.append({'user_id': uid, **result})
            user_flags = flags_by_user.get(str(uid)) or flags_by_user.get(uid) or []
            if isinstance(user_flags, dict):
                user_flags = [key for key, value in user_flags.items() if value]
            for flag in user_flags:
                for defn in achievement_definitions():
                    if defn.get('metric') == str(flag):
                        target = int(defn.get('target') or 1)
                        if target > 1:
                            if not allow_incremental_flags:
                                continue
                            if not _record_achievement_match_event_conn()(conn, match_id, uid, defn['id'], now):
                                continue
                            row = conn.execute(
                                'SELECT progress FROM user_achievements WHERE user_id = ? AND achievement_id = ?',
                                (uid, defn['id']),
                            ).fetchone()
                            current = int(row['progress'] or 0) if row else 0
                            result = _update_achievement_progress_conn()(conn, uid, defn, current + 1, now)
                        else:
                            result = _unlock_achievement_conn()(conn, uid, defn['id'], 1, now)
                        if result:
                            unlocked.append({'user_id': uid, **result})
        conn.commit()
    return {'unlocked': unlocked, 'skipped': None}


def process_live_achievement_flags(
    flags_by_user: Mapping[Any, Any] | None, *, get_db_connection: _Connect, utc_now: _Now,
    achievement_definitions: _Definitions, _unlock_achievement_conn: _Live[_Unlock],
) -> _Payload:
    """Unlock single-step in-match achievements as soon as their flag is reached."""
    if not flags_by_user:
        return {'unlocked': [], 'skipped': 'no_flags'}
    unlocked = []
    now = utc_now()
    with get_db_connection() as conn:
        # Serialize the eligibility checks with the award and its ledger writes.
        conn.execute('BEGIN IMMEDIATE')
        for raw_uid, raw_flags in (flags_by_user or {}).items():
            try:
                uid = int(raw_uid)
            except (TypeError, ValueError):
                continue
            if not uid:
                continue
            if isinstance(raw_flags, dict):
                flags = [key for key, value in raw_flags.items() if value]
            elif isinstance(raw_flags, (list, tuple, set)):
                flags = list(raw_flags)
            else:
                flags = [raw_flags]
            for flag in flags:
                flag = str(flag or '')
                if not flag:
                    continue
                for defn in achievement_definitions():
                    if defn.get('metric') != flag:
                        continue
                    if int(defn.get('target') or 1) != 1:
                        continue
                    result = _unlock_achievement_conn()(conn, uid, defn['id'], 1, now)
                    if result:
                        unlocked.append({'user_id': uid, **result})
        conn.commit()
    return {'unlocked': unlocked, 'skipped': None}
