"""SQLite persistence for cooperative story parties, runs, and receipts."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol


_Payload = dict[str, Any]


class _CompletionRecorder(Protocol):
    def __call__(
        self,
        conn: sqlite3.Connection,
        /,
        *,
        source_kind: str,
        source_id: str,
        user_id: int,
        character_id: str,
        difficulty: str,
        journey_mode: str,
        completed_at: str,
    ) -> bool: ...


@dataclass(frozen=True)
class StoryCoopDependencies:
    """Supply legacy connection, clock, identity and profile hooks per call."""

    get_db_connection: Callable[[], sqlite3.Connection]
    utc_now: Callable[[], str]
    utc_now_dt: Callable[[], datetime]
    user_row_is_deleted: Callable[[sqlite3.Row], bool]
    role_type_for_user_conn: Callable[[sqlite3.Connection, int], str]
    profile_conn: Callable[[sqlite3.Connection, int], object]
    error_type: type[ValueError]


STORY_COOP_INVITE_RE = re.compile(r'^[A-Za-z0-9_-]{20,64}$')
STORY_COOP_ACTION_ID_RE = re.compile(r'^[A-Za-z0-9._:-]{8,128}$')
STORY_COOP_COMBAT_ID_RE = re.compile(r'^[A-Za-z0-9._:-]{1,96}$')


def _story_coop_positive_int(
    error_type: type[ValueError],
    value: object,
    *,
    code: str,
    label: str,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise error_type(code, f'{label}无效')
    return value


def _story_coop_revision(error_type: type[ValueError], value: object) -> int:
    return _story_coop_positive_int(
        error_type,
        value,
        code='INVALID_PARTY_VERSION',
        label='队伍版本',
    )


def _story_coop_json(error_type: type[ValueError], value: object, *, code: str, label: str) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(',', ':'),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise error_type(code, f'{label}无法安全序列化') from exc


def _story_coop_validate_state(error_type: type[ValueError], state: _Payload) -> bool:
    try:
        from gtn.rules.story_coop import validate_story_state_v10

        validate_story_state_v10(state, expected_mode='coop')
        if state.get('coop_progression') is not None:
            from gtn.rules.story_coop_live import validate_coop_live_state

            validate_coop_live_state(state)
        elif state.get('combat') is not None:
            from gtn.rules.story_coop_combat import validate_coop_combat_state

            validate_coop_combat_state(state)
    except error_type:
        raise
    except Exception as exc:
        raise error_type(
            'INVALID_COOP_STORY_STATE',
            '多人故事状态未通过校验',
        ) from exc
    return True


def _story_coop_state_json(error_type: type[ValueError], state: _Payload) -> str:
    _story_coop_validate_state(error_type, state)
    return _story_coop_json(
        error_type,
        state,
        code='INVALID_COOP_STORY_STATE',
        label='多人故事状态',
    )


def _story_coop_run_payload(
    error_type: type[ValueError],
    row: sqlite3.Row | None,
) -> _Payload | None:
    if row is None:
        return None
    payload = dict(row)
    try:
        state = json.loads(payload.pop('state_json'))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise error_type(
            'CORRUPT_COOP_STORY_STATE',
            '多人故事存档不是有效 JSON',
        ) from exc
    row_content_version = str(payload.get('content_version') or '')
    state_content_version = str((state or {}).get('content_version') or '')
    if state_content_version and row_content_version != state_content_version:
        raise error_type(
            'CORRUPT_COOP_CONTENT_VERSION',
            '多人故事存档内容版本与索引不一致',
        )
    try:
        _story_coop_validate_state(error_type, state)
    except error_type as exc:
        raise error_type(
            'CORRUPT_COOP_STORY_STATE',
            '多人故事存档未通过校验',
        ) from exc
    payload['state'] = state
    return payload


def _story_coop_member_payload(
    deps: StoryCoopDependencies,
    row: sqlite3.Row,
    conn: sqlite3.Connection | None = None,
) -> _Payload:
    payload = {
        'seat': int(row['seat']),
        'user_id': int(row['user_id']),
        'username': str(row['username']),
        'display_name': str(row['username']),
        'membership_status': str(row['membership_status']),
        'party_role': str(row['party_role']),
    }
    if conn is not None:
        try:
            reputation = deps.profile_conn(conn, int(row['user_id']))
            if isinstance(reputation, dict):
                payload['reputation_profile'] = {
                    key: reputation.get(key)
                    for key in ('level', 'label', 'linked_gr_band')
                }
                payload['reputation_profile']['newcomer'] = {
                    'is_newcomer': bool((reputation.get('newcomer') or {}).get('is_newcomer')),
                }
        except Exception:
            payload['reputation_profile'] = None
    return payload


def _story_coop_member_rows_conn(
    conn: sqlite3.Connection,
    party_id: str,
    *,
    active_only: bool = True,
) -> list[sqlite3.Row]:
    status_clause = "AND m.membership_status = 'active'" if active_only else ''
    return conn.execute(
        f'''SELECT m.party_id, m.user_id, m.seat, m.party_role,
                   m.membership_status, m.joined_at, m.left_at, u.username
            FROM story_coop_party_members m
            JOIN users u ON u.id = m.user_id
            WHERE m.party_id = ? {status_clause}
            ORDER BY m.seat ASC''',
        (str(party_id),),
    ).fetchall()


def _story_coop_party_payload_conn(
    deps: StoryCoopDependencies,
    conn: sqlite3.Connection,
    party_row: sqlite3.Row | None,
    *,
    member_rows: Sequence[sqlite3.Row] | None = None,
) -> _Payload | None:
    if party_row is None:
        return None
    if member_rows is None:
        member_rows = _story_coop_member_rows_conn(conn, party_row['id'])
    return {
        'id': str(party_row['id']),
        'status': str(party_row['status']),
        'revision': int(party_row['revision']),
        'min_players': 2,
        'max_players': int(party_row['max_players']),
        'members': [
            _story_coop_member_payload(deps, row, conn)
            for row in member_rows
        ],
        'created_at': str(party_row['created_at']),
        'updated_at': str(party_row['updated_at']),
        'closed_at': party_row['closed_at'],
    }


def _story_coop_active_run_row_conn(conn: sqlite3.Connection, party_id: str) -> sqlite3.Row | None:
    return conn.execute(
        '''SELECT * FROM story_coop_runs
           WHERE party_id = ? AND status = 'active'
           ORDER BY updated_at DESC LIMIT 1''',
        (str(party_id),),
    ).fetchone()


def _story_coop_bundle_conn(
    deps: StoryCoopDependencies,
    conn: sqlite3.Connection,
    party_row: sqlite3.Row | None,
    viewer_user_id: int,
) -> _Payload | None:
    if party_row is None:
        return None
    member_rows = _story_coop_member_rows_conn(conn, party_row['id'])
    party = _story_coop_party_payload_conn(
        deps,
        conn,
        party_row,
        member_rows=member_rows,
    )
    viewer = None
    for row in member_rows:
        if int(row['user_id']) != int(viewer_user_id):
            continue
        viewer = {
            'seat': int(row['seat']),
            'party_role': str(row['party_role']),
            'can_start': (
                str(party_row['status']) == 'forming'
                and str(row['party_role']) == 'leader'
                and len(member_rows) == 2
            ),
        }
        break
    return {
        'party': party,
        'viewer': viewer,
        'run': _story_coop_run_payload(
            deps.error_type,
            _story_coop_active_run_row_conn(conn, party_row['id'])
        ),
    }


def _story_coop_active_party_row_for_user_conn(
    conn: sqlite3.Connection,
    user_id: int,
) -> sqlite3.Row | None:
    return conn.execute(
        '''SELECT p.* FROM story_coop_parties p
           JOIN story_coop_party_members m ON m.party_id = p.id
           WHERE m.user_id = ? AND m.membership_status = 'active'
             AND p.status IN ('forming', 'active')
           ORDER BY p.updated_at DESC LIMIT 1''',
        (int(user_id),),
    ).fetchone()


def _story_coop_user_eligible_conn(
    deps: StoryCoopDependencies,
    conn: sqlite3.Connection,
    user_id: int,
) -> bool:
    row = conn.execute(
        'SELECT * FROM users WHERE id = ? LIMIT 1',
        (int(user_id),),
    ).fetchone()
    if row is None or deps.user_row_is_deleted(row):
        return False
    if bool(row['banned']) if 'banned' in row.keys() else False:
        ban_until = row['ban_until'] if 'ban_until' in row.keys() else None
        if not ban_until:
            return False
        text = str(ban_until).strip()
        try:
            expires = datetime.fromisoformat(text.replace('Z', '+00:00'))
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return False
        if expires.astimezone(timezone.utc) > deps.utc_now_dt():
            return False
    return deps.role_type_for_user_conn(conn, user_id) in {'admin', 'staff'}


def _story_coop_state_matches_members(
    deps: StoryCoopDependencies,
    state: _Payload,
    party_row: sqlite3.Row,
    member_rows: Sequence[sqlite3.Row],
    *,
    require_current_names: bool = False,
) -> bool:
    expected = [_story_coop_member_payload(deps, row) for row in member_rows]
    actual = state.get('party', {}).get('members')
    if not isinstance(actual, list) or len(actual) != len(expected):
        return False
    identity_fields = ('seat', 'user_id', 'membership_status', 'party_role')
    identities_match = all(
        tuple(member.get(field) for field in identity_fields)
        == tuple(expected_member[field] for field in identity_fields)
        for member, expected_member in zip(actual, expected)
    )
    names_match = not require_current_names or all(
        member.get('username') == expected_member['username']
        and member.get('display_name') == expected_member['display_name']
        for member, expected_member in zip(actual, expected)
    )
    return (
        identities_match
        and names_match
        and state.get('party', {}).get('max_players') == int(party_row['max_players'])
    )


def get_active_story_coop_party(deps: StoryCoopDependencies, user_id: int) -> _Payload | None:
    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    with closing(deps.get_db_connection()) as conn:
        party_row = _story_coop_active_party_row_for_user_conn(conn, user_id)
        return _story_coop_bundle_conn(deps, conn, party_row, user_id)


def create_story_coop_party(
    deps: StoryCoopDependencies,
    user_id: int,
    *,
    max_players: int = 2,
) -> tuple[_Payload | None, str | None, str]:
    """Create an MVP party and return its invite token exactly once."""

    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    if (
        isinstance(max_players, bool)
        or not isinstance(max_players, int)
        or max_players != 2
    ):
        raise deps.error_type(
            'INVALID_MAX_PLAYERS',
            '当前多人故事实验仅支持双人队伍',
        )
    party_id = secrets.token_hex(16)
    invite_code = secrets.token_urlsafe(18)
    invite_code_hash = hashlib.sha256(invite_code.encode('utf-8')).hexdigest()
    now = deps.utc_now()
    with closing(deps.get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        if not _story_coop_user_eligible_conn(deps, conn, user_id):
            conn.rollback()
            return None, None, 'ineligible'
        existing = _story_coop_active_party_row_for_user_conn(conn, user_id)
        if existing is not None:
            bundle = _story_coop_bundle_conn(deps, conn, existing, user_id)
            conn.rollback()
            return bundle, None, 'existing'
        try:
            conn.execute(
                '''INSERT INTO story_coop_parties
                   (id, status, max_players, invite_code_hash, revision,
                    created_at, updated_at, closed_at)
                   VALUES (?, 'forming', ?, ?, 1, ?, ?, NULL)''',
                (party_id, max_players, invite_code_hash, now, now),
            )
            conn.execute(
                '''INSERT INTO story_coop_party_members
                   (party_id, user_id, seat, party_role, membership_status,
                    joined_at, left_at)
                   VALUES (?, ?, 0, 'leader', 'active', ?, NULL)''',
                (party_id, user_id, now),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            existing = _story_coop_active_party_row_for_user_conn(conn, user_id)
            if existing is None:
                raise
            return _story_coop_bundle_conn(deps, conn, existing, user_id), None, 'existing'
        party_row = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ?',
            (party_id,),
        ).fetchone()
        return _story_coop_bundle_conn(deps, conn, party_row, user_id), invite_code, 'created'


def join_story_coop_party(
    deps: StoryCoopDependencies,
    user_id: int,
    invite_code: str,
) -> tuple[_Payload | None, str]:
    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    token = str(invite_code or '').strip()
    if not STORY_COOP_INVITE_RE.fullmatch(token):
        raise deps.error_type('INVALID_INVITE_CODE', '邀请码格式无效')
    invite_code_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
    now = deps.utc_now()
    with closing(deps.get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        if not _story_coop_user_eligible_conn(deps, conn, user_id):
            conn.rollback()
            return None, 'ineligible'
        party_row = conn.execute(
            '''SELECT * FROM story_coop_parties
               WHERE invite_code_hash = ? AND status = 'forming' LIMIT 1''',
            (invite_code_hash,),
        ).fetchone()
        if party_row is None:
            conn.rollback()
            return None, 'not_found'
        existing = _story_coop_active_party_row_for_user_conn(conn, user_id)
        if existing is not None:
            bundle = _story_coop_bundle_conn(deps, conn, existing, user_id)
            conn.rollback()
            if str(existing['id']) == str(party_row['id']):
                return bundle, 'existing'
            return bundle, 'already_joined'
        member_rows = _story_coop_member_rows_conn(conn, party_row['id'])
        max_players = int(party_row['max_players'])
        if len(member_rows) >= max_players:
            conn.rollback()
            return None, 'full'
        used_seats = {int(row['seat']) for row in member_rows}
        seat = next((value for value in range(max_players) if value not in used_seats), None)
        if seat is None:
            conn.rollback()
            return None, 'full'
        conn.execute(
            '''INSERT INTO story_coop_party_members
               (party_id, user_id, seat, party_role, membership_status,
                joined_at, left_at)
               VALUES (?, ?, ?, 'member', 'active', ?, NULL)''',
            (party_row['id'], user_id, seat, now),
        )
        cursor = conn.execute(
            '''UPDATE story_coop_parties
               SET revision = revision + 1, updated_at = ?
               WHERE id = ? AND status = 'forming' AND revision = ?''',
            (now, party_row['id'], int(party_row['revision'])),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return None, 'version'
        conn.commit()
        updated = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ?',
            (party_row['id'],),
        ).fetchone()
        return _story_coop_bundle_conn(deps, conn, updated, user_id), 'joined'


def leave_story_coop_party(
    deps: StoryCoopDependencies,
    user_id: int,
    party_id: str,
    expected_revision: int,
) -> tuple[_Payload | None, str]:
    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    party_id = str(party_id or '').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', party_id):
        raise deps.error_type('INVALID_PARTY_ID', '队伍编号无效')
    expected_revision = _story_coop_revision(deps.error_type, expected_revision)
    now = deps.utc_now()
    with closing(deps.get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        party_row = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ? LIMIT 1',
            (party_id,),
        ).fetchone()
        member_row = conn.execute(
            '''SELECT * FROM story_coop_party_members
               WHERE party_id = ? AND user_id = ? LIMIT 1''',
            (party_id, user_id),
        ).fetchone()
        if party_row is None or member_row is None:
            conn.rollback()
            return None, 'not_found'
        if (
            str(member_row['membership_status']) != 'active'
            or str(party_row['status']) in {'completed', 'abandoned'}
        ):
            conn.rollback()
            return None, 'already_left'
        if str(party_row['status']) == 'active':
            bundle = _story_coop_bundle_conn(deps, conn, party_row, user_id)
            conn.rollback()
            return bundle, 'already_started'
        if int(party_row['revision']) != expected_revision:
            bundle = _story_coop_bundle_conn(deps, conn, party_row, user_id)
            conn.rollback()
            return bundle, 'version'
        conn.execute(
            '''UPDATE story_coop_party_members
               SET membership_status = 'left', left_at = ?
               WHERE party_id = ? AND membership_status = 'active' ''',
            (now, party_id),
        )
        cursor = conn.execute(
            '''UPDATE story_coop_parties
               SET status = 'abandoned', revision = revision + 1,
                   updated_at = ?, closed_at = ?
               WHERE id = ? AND status = 'forming' AND revision = ?''',
            (now, now, party_id, expected_revision),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return None, 'version'
        conn.commit()
        return None, 'left'


def rotate_story_coop_invite(
    deps: StoryCoopDependencies,
    user_id: int,
    party_id: str,
    expected_revision: int,
) -> tuple[_Payload | None, str | None, str]:
    """Replace a forming party's one-time invite token as its leader."""

    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    party_id = str(party_id or '').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', party_id):
        raise deps.error_type('INVALID_PARTY_ID', '队伍编号无效')
    expected_revision = _story_coop_revision(deps.error_type, expected_revision)
    invite_code = secrets.token_urlsafe(18)
    invite_code_hash = hashlib.sha256(invite_code.encode('utf-8')).hexdigest()
    now = deps.utc_now()
    with closing(deps.get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        party_row = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ? LIMIT 1',
            (party_id,),
        ).fetchone()
        member_row = conn.execute(
            '''SELECT * FROM story_coop_party_members
               WHERE party_id = ? AND user_id = ?
                 AND membership_status = 'active' LIMIT 1''',
            (party_id, user_id),
        ).fetchone()
        if party_row is None or member_row is None:
            conn.rollback()
            return None, None, 'not_found'
        if str(member_row['party_role']) != 'leader' or int(member_row['seat']) != 0:
            bundle = _story_coop_bundle_conn(deps, conn, party_row, user_id)
            conn.rollback()
            return bundle, None, 'leader_required'
        if str(party_row['status']) != 'forming':
            bundle = _story_coop_bundle_conn(deps, conn, party_row, user_id)
            conn.rollback()
            return bundle, None, 'not_joinable'
        if int(party_row['revision']) != expected_revision:
            bundle = _story_coop_bundle_conn(deps, conn, party_row, user_id)
            conn.rollback()
            return bundle, None, 'version'
        cursor = conn.execute(
            '''UPDATE story_coop_parties
               SET invite_code_hash = ?, revision = revision + 1, updated_at = ?
               WHERE id = ? AND status = 'forming' AND revision = ?''',
            (invite_code_hash, now, party_id, expected_revision),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return None, None, 'version'
        conn.commit()
        updated = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ?',
            (party_id,),
        ).fetchone()
        return _story_coop_bundle_conn(deps, conn, updated, user_id), invite_code, 'rotated'


def abandon_story_coop_run(
    deps: StoryCoopDependencies,
    user_id: int,
    party_id: str,
    expected_revision: int,
) -> tuple[_Payload | None, str]:
    """Atomically close an active experimental run and release every member."""

    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    party_id = str(party_id or '').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', party_id):
        raise deps.error_type('INVALID_PARTY_ID', '队伍编号无效')
    expected_revision = _story_coop_revision(deps.error_type, expected_revision)
    now = deps.utc_now()
    with closing(deps.get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        party_row = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ? LIMIT 1',
            (party_id,),
        ).fetchone()
        member_row = conn.execute(
            '''SELECT * FROM story_coop_party_members
               WHERE party_id = ? AND user_id = ? LIMIT 1''',
            (party_id, user_id),
        ).fetchone()
        if party_row is None or member_row is None:
            conn.rollback()
            return None, 'not_found'
        if str(party_row['status']) == 'abandoned':
            conn.rollback()
            return None, 'already_abandoned'
        if (
            str(party_row['status']) != 'active'
            or str(member_row['membership_status']) != 'active'
        ):
            conn.rollback()
            return None, 'not_active'
        if int(party_row['revision']) != expected_revision:
            bundle = _story_coop_bundle_conn(deps, conn, party_row, user_id)
            conn.rollback()
            return bundle, 'version'
        run_row = _story_coop_active_run_row_conn(conn, party_id)
        if run_row is None:
            conn.rollback()
            return None, 'not_active'
        run_cursor = conn.execute(
            '''UPDATE story_coop_runs
               SET status = 'abandoned', revision = revision + 1,
                   updated_at = ?, completed_at = ?
               WHERE id = ? AND party_id = ? AND status = 'active' ''',
            (now, now, run_row['id'], party_id),
        )
        if run_cursor.rowcount != 1:
            conn.rollback()
            return None, 'not_active'
        conn.execute(
            '''UPDATE story_coop_party_members
               SET membership_status = 'left', left_at = ?
               WHERE party_id = ? AND membership_status = 'active' ''',
            (now, party_id),
        )
        party_cursor = conn.execute(
            '''UPDATE story_coop_parties
               SET status = 'abandoned', revision = revision + 1,
                   updated_at = ?, closed_at = ?
               WHERE id = ? AND status = 'active' AND revision = ?''',
            (now, now, party_id, expected_revision),
        )
        if party_cursor.rowcount != 1:
            conn.rollback()
            return None, 'version'
        conn.commit()
        return None, 'abandoned'


def create_story_coop_run(
    deps: StoryCoopDependencies,
    leader_user_id: int,
    party_id: str,
    expected_revision: int,
    seed: str,
    content_version: str,
    state: _Payload,
) -> tuple[_Payload | None, str]:
    leader_user_id = _story_coop_positive_int(
        deps.error_type,
        leader_user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    party_id = str(party_id or '').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', party_id):
        raise deps.error_type('INVALID_PARTY_ID', '队伍编号无效')
    expected_revision = _story_coop_revision(deps.error_type, expected_revision)
    seed = str(seed or '').strip()
    content_version = str(content_version or '').strip()
    if not seed or len(seed) > 128 or not content_version or len(content_version) > 128:
        raise deps.error_type('INVALID_RUN_METADATA', '旅程种子或内容版本无效')
    if str((state or {}).get('content_version') or '') != content_version:
        raise deps.error_type(
            'INVALID_RUN_METADATA',
            '旅程内容版本与状态快照不一致',
        )
    state_json = _story_coop_state_json(deps.error_type, state)
    run_id = secrets.token_hex(16)
    now = deps.utc_now()
    with closing(deps.get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        party_row = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ? LIMIT 1',
            (party_id,),
        ).fetchone()
        member_row = conn.execute(
            '''SELECT * FROM story_coop_party_members
               WHERE party_id = ? AND user_id = ?
                 AND membership_status = 'active' LIMIT 1''',
            (party_id, leader_user_id),
        ).fetchone()
        if party_row is None or member_row is None:
            conn.rollback()
            return None, 'not_found'
        if str(member_row['party_role']) != 'leader' or int(member_row['seat']) != 0:
            bundle = _story_coop_bundle_conn(deps, conn, party_row, leader_user_id)
            conn.rollback()
            return bundle, 'leader_required'
        if str(party_row['status']) == 'active':
            bundle = _story_coop_bundle_conn(deps, conn, party_row, leader_user_id)
            conn.rollback()
            return bundle, 'existing'
        if str(party_row['status']) != 'forming':
            conn.rollback()
            return None, 'not_joinable'
        if int(party_row['revision']) != expected_revision:
            bundle = _story_coop_bundle_conn(deps, conn, party_row, leader_user_id)
            conn.rollback()
            return bundle, 'version'
        member_rows = _story_coop_member_rows_conn(conn, party_id)
        if len(member_rows) != 2 or int(party_row['max_players']) != 2:
            bundle = _story_coop_bundle_conn(deps, conn, party_row, leader_user_id)
            conn.rollback()
            return bundle, 'not_ready'
        if not all(
            _story_coop_user_eligible_conn(deps, conn, int(row['user_id']))
            for row in member_rows
        ):
            bundle = _story_coop_bundle_conn(deps, conn, party_row, leader_user_id)
            conn.rollback()
            return bundle, 'member_ineligible'
        if not _story_coop_state_matches_members(
            deps,
            state,
            party_row,
            member_rows,
            require_current_names=True,
        ):
            conn.rollback()
            return None, 'state_members_mismatch'
        conn.execute(
            '''INSERT INTO story_coop_runs
               (id, party_id, status, schema_version, seed, content_version,
                revision, state_json, created_at, updated_at, completed_at)
               VALUES (?, ?, 'active', 10, ?, ?, 1, ?, ?, ?, NULL)''',
            (run_id, party_id, seed, content_version, state_json, now, now),
        )
        cursor = conn.execute(
            '''UPDATE story_coop_parties
               SET status = 'active', revision = revision + 1, updated_at = ?
               WHERE id = ? AND status = 'forming' AND revision = ?''',
            (now, party_id, expected_revision),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return None, 'version'
        conn.commit()
        updated = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ?',
            (party_id,),
        ).fetchone()
        return _story_coop_bundle_conn(deps, conn, updated, leader_user_id), 'created'


def get_active_story_coop_run(
    deps: StoryCoopDependencies,
    user_id: int,
    party_id: str | None = None,
) -> _Payload | None:
    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    with closing(deps.get_db_connection()) as conn:
        if party_id is None:
            party_row = _story_coop_active_party_row_for_user_conn(conn, user_id)
        else:
            party_row = conn.execute(
                '''SELECT p.* FROM story_coop_parties p
                   JOIN story_coop_party_members m ON m.party_id = p.id
                   WHERE p.id = ? AND m.user_id = ?
                     AND m.membership_status = 'active'
                     AND p.status = 'active' LIMIT 1''',
                (str(party_id), user_id),
            ).fetchone()
        if party_row is None:
            return None
        return _story_coop_run_payload(
            deps.error_type,
            _story_coop_active_run_row_conn(conn, party_row['id'])
        )


def get_story_coop_run_for_member(
    deps: StoryCoopDependencies,
    user_id: int,
    run_id: str,
    party_id: str | None = None,
) -> _Payload | None:
    """Read an active or terminal run for one current or historical member."""

    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    run_id = str(run_id or '').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', run_id):
        raise deps.error_type('INVALID_RUN_ID', '旅程编号无效')
    normalized_party_id = None
    if party_id is not None:
        normalized_party_id = str(party_id or '').strip()
        if not re.fullmatch(r'[0-9a-f]{32}', normalized_party_id):
            raise deps.error_type('INVALID_PARTY_ID', '队伍编号无效')
    with closing(deps.get_db_connection()) as conn:
        parameters = [user_id, run_id]
        party_clause = ''
        if normalized_party_id is not None:
            party_clause = 'AND r.party_id = ?'
            parameters.append(normalized_party_id)
        row = conn.execute(
            f'''SELECT r.* FROM story_coop_runs r
                JOIN story_coop_party_members m
                  ON m.party_id = r.party_id AND m.user_id = ?
                WHERE r.id = ? {party_clause}
                LIMIT 1''',
            tuple(parameters),
        ).fetchone()
        return _story_coop_run_payload(deps.error_type, row)


def _story_coop_action_fingerprint(
    error_type: type[ValueError],
    actor_seat: int,
    action_type: str,
    action_payload: _Payload,
    request_context: _Payload | None,
) -> tuple[str, str, str, _Payload]:
    action_type = str(action_type or '').strip()
    if not action_type or len(action_type) > 64:
        raise error_type('INVALID_ACTION_TYPE', '动作类型无效')
    if not isinstance(action_payload, dict):
        raise error_type('INVALID_ACTION_PAYLOAD', '动作参数必须是对象')
    if request_context is None:
        request_context = {}
    if not isinstance(request_context, dict):
        raise error_type('INVALID_ACTION_CONTEXT', '动作上下文无效')
    if request_context and set(request_context) != {'combat_id', 'combat_round'}:
        raise error_type('INVALID_ACTION_CONTEXT', '战斗动作上下文无效')
    envelope = {
        'actor_seat': int(actor_seat),
        'action_type': action_type,
        'payload': action_payload,
    }
    if request_context:
        combat_id = str(request_context.get('combat_id') or '').strip()
        combat_round = request_context.get('combat_round')
        if not STORY_COOP_COMBAT_ID_RE.fullmatch(combat_id):
            raise error_type('INVALID_ACTION_CONTEXT', '战斗编号无效')
        if (
            isinstance(combat_round, bool)
            or not isinstance(combat_round, int)
            or combat_round <= 0
        ):
            raise error_type('INVALID_ACTION_CONTEXT', '战斗回合无效')
        envelope['combat_id'] = combat_id
        envelope['combat_round'] = combat_round
        request_context = {
            'combat_id': combat_id,
            'combat_round': combat_round,
        }
    canonical = _story_coop_json(
        error_type,
        envelope,
        code='INVALID_ACTION_PAYLOAD',
        label='动作参数',
    )
    payload_json = _story_coop_json(
        error_type,
        action_payload,
        code='INVALID_ACTION_PAYLOAD',
        label='动作参数',
    )
    return (
        action_type,
        payload_json,
        hashlib.sha256(canonical.encode('utf-8')).hexdigest(),
        dict(request_context),
    )


def story_coop_action_fingerprint(
    error_type: type[ValueError],
    actor_seat: int,
    action_type: str,
    action_payload: _Payload,
    request_context: _Payload | None = None,
) -> str:
    """Return the canonical action identity shared by API and persistence.

    Keeping the preflight duplicate path on this exact serializer prevents
    Python equality quirks (notably ``True == 1``) from accepting a different
    request before the transaction-level fingerprint check can run.
    """

    return _story_coop_action_fingerprint(
        error_type,
        actor_seat,
        action_type,
        action_payload,
        request_context,
    )[2]


def _story_coop_receipt_json(
    error_type: type[ValueError],
    receipt: _Payload,
    *,
    action_id: str,
    action_type: str,
    actor_user_id: int,
    actor_seat: int,
    sequence: int,
    fingerprint: str,
    request_context: _Payload | None,
) -> tuple[_Payload, str]:
    if not isinstance(receipt, dict):
        raise error_type('INVALID_ACTION_RECEIPT', '动作回执无效')
    expected = {
        'action_id': action_id,
        'action_type': action_type,
        'actor_user_id': actor_user_id,
        'actor_seat': actor_seat,
        'action_sequence': sequence,
        'request_fingerprint': fingerprint,
    }
    if request_context:
        expected.update(request_context)
    missing = set(expected) - set(receipt)
    if missing:
        raise error_type('INVALID_ACTION_RECEIPT', '动作回执缺少权威字段')
    for key, value in expected.items():
        if key in receipt and receipt[key] != value:
            raise error_type('INVALID_ACTION_RECEIPT', '动作回执与权威命令不一致')
    receipt_copy = dict(receipt)
    receipt_json = _story_coop_json(
        error_type,
        receipt_copy,
        code='INVALID_ACTION_RECEIPT',
        label='动作回执',
    )
    return receipt_copy, receipt_json


def _story_coop_action_row_payload(
    error_type: type[ValueError],
    row: sqlite3.Row | None,
) -> _Payload | None:
    if row is None:
        return None
    payload = dict(row)
    try:
        receipt = json.loads(payload.pop('receipt_json'))
        action_payload = json.loads(payload.pop('payload_json'))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise error_type(
            'CORRUPT_COOP_ACTION_RECEIPT',
            '多人故事动作回执损坏',
        ) from exc
    if not isinstance(receipt, dict) or not isinstance(action_payload, dict):
        raise error_type(
            'CORRUPT_COOP_ACTION_RECEIPT',
            '多人故事动作回执结构损坏',
        )
    authoritative = {
        'action_id': str(row['action_id']),
        'action_type': str(row['action_type']),
        'actor_user_id': int(row['actor_user_id']),
        'actor_seat': int(row['actor_seat']),
        'action_sequence': int(row['sequence']),
        'request_fingerprint': str(row['request_fingerprint']),
    }
    if set(authoritative) - set(receipt):
        raise error_type(
            'CORRUPT_COOP_ACTION_RECEIPT',
            '多人故事动作回执缺少索引字段',
        )
    for key, value in authoritative.items():
        if key in receipt and receipt[key] != value:
            raise error_type(
                'CORRUPT_COOP_ACTION_RECEIPT',
                '多人故事动作回执与索引字段不一致',
            )
    payload['receipt'] = receipt
    payload['payload'] = action_payload
    return payload


def get_story_coop_action_receipt(
    deps: StoryCoopDependencies,
    user_id: int,
    party_id: str,
    action_id: str,
) -> _Payload | None:
    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    party_id = str(party_id or '').strip()
    action_id = str(action_id or '').strip()
    if not STORY_COOP_ACTION_ID_RE.fullmatch(action_id):
        raise deps.error_type('INVALID_ACTION_ID', '动作编号无效')
    with closing(deps.get_db_connection()) as conn:
        member = conn.execute(
            '''SELECT 1 FROM story_coop_party_members
               WHERE party_id = ? AND user_id = ? LIMIT 1''',
            (party_id, user_id),
        ).fetchone()
        if member is None:
            return None
        row = conn.execute(
            '''SELECT * FROM story_coop_run_actions
               WHERE party_id = ? AND actor_user_id = ? AND action_id = ?
               LIMIT 1''',
            (party_id, user_id, action_id),
        ).fetchone()
        if row is None:
            return None
        return _story_coop_action_row_payload(deps.error_type, row)


def commit_story_coop_run_action(
    deps: StoryCoopDependencies,
    user_id: int,
    party_id: str,
    run_id: str,
    expected_revision: int,
    action_id: str,
    action_type: str,
    action_payload: _Payload,
    receipt: _Payload,
    next_state: _Payload,
    *,
    record_completion_conn: _CompletionRecorder,
    request_context: _Payload | None = None,
) -> tuple[_Payload | None, _Payload | None, str]:
    """Persist one actor-aware action exactly once with revision CAS."""

    user_id = _story_coop_positive_int(
        deps.error_type,
        user_id,
        code='INVALID_MEMBER_USER_ID',
        label='成员账号编号',
    )
    party_id = str(party_id or '').strip()
    run_id = str(run_id or '').strip()
    action_id = str(action_id or '').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', party_id):
        raise deps.error_type('INVALID_PARTY_ID', '队伍编号无效')
    if not re.fullmatch(r'[0-9a-f]{32}', run_id):
        raise deps.error_type('INVALID_RUN_ID', '旅程编号无效')
    if not STORY_COOP_ACTION_ID_RE.fullmatch(action_id):
        raise deps.error_type('INVALID_ACTION_ID', '动作编号无效')
    expected_revision = _story_coop_revision(deps.error_type, expected_revision)
    state_json = _story_coop_state_json(deps.error_type, next_state)
    now = deps.utc_now()
    with closing(deps.get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        member_row = conn.execute(
            '''SELECT * FROM story_coop_party_members
               WHERE party_id = ? AND user_id = ? LIMIT 1''',
            (party_id, user_id),
        ).fetchone()
        if member_row is None:
            conn.rollback()
            return None, None, 'not_found'
        action_type, payload_json, fingerprint, request_context = (
            _story_coop_action_fingerprint(
                deps.error_type,
                int(member_row['seat']),
                action_type,
                action_payload,
                request_context,
            )
        )
        duplicate = conn.execute(
            '''SELECT * FROM story_coop_run_actions
               WHERE party_id = ? AND actor_user_id = ? AND action_id = ?
               LIMIT 1''',
            (party_id, user_id, action_id),
        ).fetchone()
        if duplicate is not None:
            run_row = conn.execute(
                'SELECT * FROM story_coop_runs WHERE id = ? AND party_id = ? LIMIT 1',
                (run_id, party_id),
            ).fetchone()
            current = _story_coop_run_payload(deps.error_type, run_row)
            stored = _story_coop_action_row_payload(deps.error_type, duplicate)
            outcome = (
                'duplicate'
                if str(duplicate['request_fingerprint']) == fingerprint
                else 'action_conflict'
            )
            conn.rollback()
            return current, stored['receipt'], outcome
        if str(member_row['membership_status']) != 'active':
            conn.rollback()
            return None, None, 'not_found'
        run_row = conn.execute(
            '''SELECT r.* FROM story_coop_runs r
               JOIN story_coop_parties p ON p.id = r.party_id
               WHERE r.id = ? AND r.party_id = ? AND r.status = 'active'
                 AND p.status = 'active' LIMIT 1''',
            (run_id, party_id),
        ).fetchone()
        if run_row is None:
            conn.rollback()
            return None, None, 'not_found'
        if not _story_coop_user_eligible_conn(deps, conn, user_id):
            conn.rollback()
            return None, None, 'ineligible'
        current = _story_coop_run_payload(deps.error_type, run_row)
        if int(run_row['revision']) != expected_revision:
            conn.rollback()
            return current, None, 'version'
        row_content_version = str(run_row['content_version'] or '')
        current_content_version = str(current['state'].get('content_version') or '')
        next_content_version = str(next_state.get('content_version') or '')
        if current_content_version != row_content_version:
            conn.rollback()
            raise deps.error_type(
                'CORRUPT_COOP_STORY_STATE',
                '当前多人故事存档内容版本与索引不一致',
            )
        if next_content_version != row_content_version:
            conn.rollback()
            return current, None, 'content_version'
        member_rows = _story_coop_member_rows_conn(conn, party_id)
        party_row = conn.execute(
            'SELECT * FROM story_coop_parties WHERE id = ?',
            (party_id,),
        ).fetchone()
        if not _story_coop_state_matches_members(
            deps,
            current['state'],
            party_row,
            member_rows,
        ):
            conn.rollback()
            raise deps.error_type(
                'CORRUPT_COOP_STORY_STATE',
                '当前多人故事存档成员与队伍不一致',
            )
        if not _story_coop_state_matches_members(deps, next_state, party_row, member_rows):
            conn.rollback()
            return None, None, 'state_members_mismatch'
        sequence_row = conn.execute(
            '''SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence
               FROM story_coop_run_actions WHERE run_id = ?''',
            (run_id,),
        ).fetchone()
        sequence = int(sequence_row['next_sequence'])
        if next_state.get('coordination', {}).get('action_sequence') != sequence:
            conn.rollback()
            return None, None, 'sequence_mismatch'
        stored_receipt, receipt_json = _story_coop_receipt_json(
            deps.error_type,
            receipt,
            action_id=action_id,
            action_type=action_type,
            actor_user_id=user_id,
            actor_seat=int(member_row['seat']),
            sequence=sequence,
            fingerprint=fingerprint,
            request_context=request_context,
        )
        resulting_revision = expected_revision + 1
        phase = str(next_state.get('phase') or '')
        terminal = phase in {'complete', 'game_over'}
        full_clear = phase == 'complete'
        if full_clear:
            progression = next_state.get('coop_progression')
            completed_stages = (
                progression.get('completed_stages')
                if isinstance(progression, dict)
                else None
            )
            if (
                next_state.get('completed') is not True
                or next_state.get('journey_mode') != 'standard'
                or next_state.get('stage') != 3
                or next_state.get('biome') != 'factory'
                or next_state.get('completed_stage') != 3
                or not isinstance(progression, dict)
                or progression.get('contract_version') != 3
                or progression.get('chapter') != 3
                or completed_stages != [1, 2, 3]
            ):
                conn.rollback()
                raise deps.error_type(
                    'INVALID_COOP_COMPLETION',
                    '多人故事完整通关状态无效',
                )
        cursor = conn.execute(
            '''UPDATE story_coop_runs
               SET state_json = ?, revision = ?, updated_at = ?, status = ?,
                   completed_at = ?
               WHERE id = ? AND party_id = ? AND status = 'active'
                 AND revision = ?''',
            (
                state_json,
                resulting_revision,
                now,
                'completed' if terminal else 'active',
                now if terminal else None,
                run_id,
                party_id,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            current_row = conn.execute(
                'SELECT * FROM story_coop_runs WHERE id = ? AND party_id = ?',
                (run_id, party_id),
            ).fetchone()
            return _story_coop_run_payload(deps.error_type, current_row), None, 'version'
        conn.execute(
            '''INSERT INTO story_coop_run_actions
               (party_id, run_id, sequence, action_id, actor_user_id,
                actor_seat, action_type, request_fingerprint, payload_json,
                receipt_json, resulting_revision, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (
                party_id,
                run_id,
                sequence,
                action_id,
                user_id,
                int(member_row['seat']),
                action_type,
                fingerprint,
                payload_json,
                receipt_json,
                resulting_revision,
                now,
            ),
        )
        if full_clear:
            character_id = str(next_state.get('character_id') or 'common_flower')
            difficulty = str(next_state.get('difficulty') or 'normal')
            for completion_member in member_rows:
                record_completion_conn(
                    conn,
                    source_kind='coop',
                    source_id=run_id,
                    user_id=int(completion_member['user_id']),
                    character_id=character_id,
                    difficulty=difficulty,
                    journey_mode='standard',
                    completed_at=now,
                )
        if terminal:
            conn.execute(
                '''UPDATE story_coop_party_members
                   SET membership_status = 'left', left_at = ?
                   WHERE party_id = ? AND membership_status = 'active' ''',
                (now, party_id),
            )
            party_cursor = conn.execute(
                '''UPDATE story_coop_parties
                   SET status = 'completed', revision = revision + 1,
                       updated_at = ?, closed_at = ?
                   WHERE id = ? AND status = 'active' ''',
                (now, now, party_id),
            )
            if party_cursor.rowcount != 1:
                conn.rollback()
                return None, None, 'not_found'
        conn.commit()
        updated = conn.execute(
            'SELECT * FROM story_coop_runs WHERE id = ? AND party_id = ?',
            (run_id, party_id),
        ).fetchone()
        return _story_coop_run_payload(deps.error_type, updated), stored_receipt, 'committed'
