"""SQLite title-editor workspaces, drafts, and catalogue revision writes."""

import hashlib
import json
import os
from collections.abc import Callable, Iterable, Mapping
from sqlite3 import Connection, Row
from typing import Protocol, TypedDict


_Payload = dict[str, object]
_Actor = Mapping[str, int | str | None]
_Limit = int | str | None
_Connect = Callable[[], Connection]
_Timestamp = Callable[[], str]


class _Snapshot(TypedDict):
    schema_version: int
    titles: list[_Payload]


class _Revision(TypedDict):
    revision_id: int
    parent_revision_id: int | None
    kind: str
    actor_user_id: int | None
    actor_username: str
    actor_ip: str
    message: str
    sha256: str
    created_at: str


class _Diff(TypedDict):
    changed_count: int
    added_count: int
    deactivated_count: int
    affected_user_count: int
    equipped_user_count: int
    name_style_reset_count: int
    changes: list[_Payload]
    changed_ids: list[str]


class _Workspace(TypedDict):
    current_revision: _Revision | None
    integrity_ok: bool
    live_sha256: str
    catalog: _Snapshot
    draft: _Payload | None
    history: list[_Revision | None]


class _PublishedSnapshot(TypedDict):
    revision_id: int
    sha256: str
    snapshot: _Snapshot
    diff: _Diff
    affected_user_ids: list[int]


class _Publication(_PublishedSnapshot, total=False):
    backup_errors: list[str]


_SnapshotReader = Callable[[Connection], _Snapshot]
_RevisionReader = Callable[[Row | None], _Revision | None]
_EnsureRevision = Callable[[Connection], int]
_SnapshotHash = Callable[[_Snapshot], str]
_CatalogDiff = Callable[[Connection, _Snapshot, _Snapshot], _Diff]
_History = Callable[[Connection, _Limit], list[_Revision | None]]
_WriteBackup = Callable[[int, _Snapshot, str | None], list[str]]
_PublishSnapshot = Callable[[Connection, object, _Actor, str, str | None, int], _Publication]


class _ReadWorkspace(Protocol):
    def __call__(
        self, conn: Connection, user_id: int | str, /, *, history_limit: _Limit,
    ) -> _Workspace: ...


class _NormalizeCatalog(Protocol):
    def __call__(self, raw_catalog: object, /, *, current_snapshot: _Snapshot) -> _Snapshot: ...


class _InsertRevision(Protocol):
    def __call__(
        self, conn: Connection, snapshot: _Snapshot, /, *, parent_revision_id: int | None,
        kind: str, actor: _Actor | None, message: str | None,
    ) -> tuple[int, str]: ...


def _title_editor_history_conn(
    conn: Connection, limit: _Limit = 50, *, _title_catalog_revision_payload: _RevisionReader,
) -> list[_Revision | None]:
    safe_limit = max(1, min(int(limit or 50), 200))
    rows = conn.execute(
        '''
        SELECT * FROM title_catalog_revisions
        ORDER BY revision_id DESC
        LIMIT ?
        ''',
        (safe_limit,),
    ).fetchall()
    return [_title_catalog_revision_payload(row) for row in rows]


def _title_editor_audit_conn(
    conn: Connection, actor: _Actor | None, action: str, revision_id: int | None = None,
    detail: _Payload | None = None, *, utc_now: _Timestamp,
) -> None:
    actor = actor or {}
    conn.execute(
        '''
        INSERT INTO title_catalog_audit (
            actor_user_id, actor_username, actor_ip, action,
            revision_id, detail_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ''',
        (
            int(actor.get('user_id')) if actor.get('user_id') else None,
            str(actor.get('username') or '')[:64],
            str(actor.get('ip') or '')[:96],
            str(action or '')[:48],
            int(revision_id) if revision_id else None,
            json.dumps(detail or {}, ensure_ascii=False, separators=(',', ':'), sort_keys=True)[:20000],
            utc_now(),
        ),
    )


def _prune_title_editor_revisions_conn(
    conn: Connection, *, revision_retention: Callable[[], int],
) -> None:
    protected = {
        int(row[0]) for row in conn.execute(
            '''
            SELECT current_revision_id FROM title_catalog_state WHERE current_revision_id IS NOT NULL
            UNION
            SELECT base_revision_id FROM title_catalog_drafts
            ''',
        ).fetchall() if row[0] is not None
    }
    keep = {
        int(row[0]) for row in conn.execute(
            '''SELECT revision_id FROM title_catalog_revisions
               ORDER BY revision_id DESC LIMIT ?''',
            (revision_retention(),),
        ).fetchall()
    }
    protected.update(keep)
    if not protected:
        return
    placeholders = ','.join('?' for _ in protected)
    conn.execute(
        f'DELETE FROM title_catalog_revisions WHERE revision_id NOT IN ({placeholders})',
        sorted(protected),
    )


def _title_editor_workspace_conn(
    conn: Connection, user_id: int | str, history_limit: _Limit = 50, *,
    _ensure_title_catalog_revision_state_conn: _EnsureRevision,
    _title_catalog_snapshot_conn: _SnapshotReader,
    _title_catalog_snapshot_hash: _SnapshotHash,
    _title_catalog_diff_conn: _CatalogDiff,
    _title_catalog_revision_payload: _RevisionReader,
    _title_editor_history_conn: _History,
) -> _Workspace:
    current_revision_id = _ensure_title_catalog_revision_state_conn(conn)
    revision_row = conn.execute(
        'SELECT * FROM title_catalog_revisions WHERE revision_id = ?',
        (current_revision_id,),
    ).fetchone()
    current_snapshot = _title_catalog_snapshot_conn(conn)
    current_hash = _title_catalog_snapshot_hash(current_snapshot)
    draft_row = conn.execute(
        'SELECT * FROM title_catalog_drafts WHERE user_id = ?',
        (int(user_id),),
    ).fetchone()
    draft = None
    draft_diff = None
    if draft_row is not None:
        try:
            draft = json.loads(draft_row['draft_json'])
            draft_diff = _title_catalog_diff_conn(conn, current_snapshot, draft)
        except (TypeError, ValueError, json.JSONDecodeError):
            draft = None
    return {
        'current_revision': _title_catalog_revision_payload(revision_row),
        'integrity_ok': bool(revision_row and current_hash == str(revision_row['snapshot_sha256'] or '')),
        'live_sha256': current_hash,
        'catalog': current_snapshot,
        'draft': {
            'base_revision_id': int(draft_row['base_revision_id']),
            'updated_at': str(draft_row['updated_at'] or ''),
            'catalog': draft,
            'stale': int(draft_row['base_revision_id']) != current_revision_id,
            'diff': draft_diff,
        } if draft_row is not None and draft is not None else None,
        'history': _title_editor_history_conn(conn, history_limit),
    }


def get_title_editor_workspace(
    user_id: int | str, history_limit: _Limit = 50, *, get_db_connection: _Connect,
    _title_editor_workspace_conn: _ReadWorkspace, _title_catalog_backup_root: Callable[[], str],
    local_backup_date: Callable[[], str], _write_title_catalog_backup: _WriteBackup,
) -> _Workspace:
    with get_db_connection() as conn:
        workspace = _title_editor_workspace_conn(conn, user_id, history_limit=history_limit)
        conn.commit()
    revision = workspace.get('current_revision') or {}
    daily_path = os.path.join(
        _title_catalog_backup_root(),
        f'daily-{local_backup_date()}.json.gz',
    )
    if revision.get('revision_id') and not os.path.exists(daily_path):
        try:
            _write_title_catalog_backup(
                revision['revision_id'], workspace['catalog'], revision.get('created_at'),
            )
        except OSError:
            pass
    return workspace


def save_title_editor_draft(
    user_id: int | str, base_revision_id: int | str | None, raw_catalog: object, *,
    get_db_connection: _Connect, _ensure_title_catalog_revision_state_conn: _EnsureRevision,
    _title_catalog_snapshot_conn: _SnapshotReader, _normalize_title_editor_catalog: _NormalizeCatalog,
    _title_catalog_snapshot_json: Callable[[_Snapshot], str],
    _title_catalog_diff_conn: _CatalogDiff, utc_now: _Timestamp,
) -> tuple[_Payload | None, str | None]:
    uid = int(user_id)
    with get_db_connection() as conn:
        current_revision_id = _ensure_title_catalog_revision_state_conn(conn)
        current_snapshot = _title_catalog_snapshot_conn(conn)
        try:
            base_id = int(base_revision_id or current_revision_id)
        except (TypeError, ValueError):
            return None, '基础版本无效'
        if conn.execute(
            'SELECT 1 FROM title_catalog_revisions WHERE revision_id = ?', (base_id,),
        ).fetchone() is None:
            return None, '基础版本已不在保留范围内，请重新载入'
        try:
            normalized = _normalize_title_editor_catalog(raw_catalog, current_snapshot=current_snapshot)
        except ValueError as exc:
            return None, str(exc)
        draft_json = _title_catalog_snapshot_json(normalized)
        if len(draft_json.encode('utf-8')) > 2 * 1024 * 1024:
            return None, '草稿大小超过2MB限制'
        draft_hash = hashlib.sha256(draft_json.encode('utf-8')).hexdigest()
        conn.execute(
            '''
            INSERT INTO title_catalog_drafts (
                user_id, base_revision_id, draft_json, draft_sha256, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                base_revision_id = excluded.base_revision_id,
                draft_json = excluded.draft_json,
                draft_sha256 = excluded.draft_sha256,
                updated_at = excluded.updated_at
            ''',
            (uid, base_id, draft_json, draft_hash, utc_now()),
        )
        diff = _title_catalog_diff_conn(conn, current_snapshot, normalized)
        conn.commit()
        return {
            'base_revision_id': base_id,
            'current_revision_id': current_revision_id,
            'stale': base_id != current_revision_id,
            'sha256': draft_hash,
            'catalog': normalized,
            'diff': diff,
        }, None


def discard_title_editor_draft(
    user_id: int | str, actor: _Actor | None = None, *, get_db_connection: _Connect,
    _title_editor_audit_conn: Callable[[Connection, _Actor | None, str], None],
) -> bool:
    uid = int(user_id)
    with get_db_connection() as conn:
        existed = conn.execute(
            'SELECT 1 FROM title_catalog_drafts WHERE user_id = ?', (uid,),
        ).fetchone() is not None
        conn.execute('DELETE FROM title_catalog_drafts WHERE user_id = ?', (uid,))
        if existed:
            _title_editor_audit_conn(conn, actor, 'discard_draft')
        conn.commit()
    return existed


def _title_editor_affected_user_ids_conn(
    conn: Connection, title_ids: Iterable[object] | None,
) -> list[int]:
    ids = [str(item) for item in title_ids or [] if str(item)]
    if not ids:
        return []
    placeholders = ','.join('?' for _ in ids)
    return [
        int(row[0]) for row in conn.execute(
            f'SELECT DISTINCT user_id FROM user_titles WHERE title_id IN ({placeholders})',
            ids,
        ).fetchall()
    ]


def _publish_title_catalog_snapshot_conn(
    conn: Connection, target_snapshot: object, actor: _Actor | None, kind: str,
    message: str | None, parent_revision_id: int | None, *,
    _title_catalog_snapshot_conn: _SnapshotReader, _normalize_title_editor_catalog: _NormalizeCatalog,
    _title_catalog_diff_conn: _CatalogDiff, _title_catalog_snapshot_hash: _SnapshotHash,
    _apply_title_catalog_snapshot_conn: Callable[[Connection, _Snapshot], list[int]],
    _insert_title_catalog_revision_conn: _InsertRevision, utc_now: _Timestamp,
    _title_editor_audit_conn: Callable[[Connection, _Actor | None, str, int, _Payload], None],
    _title_editor_affected_user_ids_conn: Callable[[Connection, Iterable[str]], list[int]],
    _prune_title_editor_revisions_conn: Callable[[Connection], None],
) -> _Publication:
    current_snapshot = _title_catalog_snapshot_conn(conn)
    normalized = _normalize_title_editor_catalog(target_snapshot, current_snapshot=current_snapshot)
    diff = _title_catalog_diff_conn(conn, current_snapshot, normalized)
    if not diff['changed_count'] and _title_catalog_snapshot_hash(current_snapshot) == _title_catalog_snapshot_hash(normalized):
        raise ValueError('没有可发布的修改')
    _apply_title_catalog_snapshot_conn(conn, normalized)
    applied_snapshot = _title_catalog_snapshot_conn(conn)
    revision_id, revision_hash = _insert_title_catalog_revision_conn(
        conn,
        applied_snapshot,
        parent_revision_id=parent_revision_id,
        kind=kind,
        actor=actor,
        message=message,
    )
    conn.execute(
        '''UPDATE title_catalog_state
           SET current_revision_id = ?, updated_at = ? WHERE singleton_id = 1''',
        (revision_id, utc_now()),
    )
    _title_editor_audit_conn(
        conn, actor, kind, revision_id,
        {
            'message': str(message or '')[:500],
            'summary': {key: value for key, value in diff.items() if key not in {'changes', 'changed_ids'}},
            'changes': diff['changes'],
            'sha256': revision_hash,
        },
    )
    affected_user_ids = _title_editor_affected_user_ids_conn(conn, diff['changed_ids'])
    _prune_title_editor_revisions_conn(conn)
    return {
        'revision_id': revision_id,
        'sha256': revision_hash,
        'snapshot': applied_snapshot,
        'diff': diff,
        'affected_user_ids': affected_user_ids,
    }


def publish_title_editor_draft(
    user_id: int | str, actor: _Actor | None = None, message: str | None = '', *,
    get_db_connection: _Connect, _ensure_title_catalog_revision_state_conn: _EnsureRevision,
    _title_catalog_snapshot_conn: _SnapshotReader, _publish_title_catalog_snapshot_conn: _PublishSnapshot,
    utc_now: _Timestamp, _write_title_catalog_backup: _WriteBackup,
) -> tuple[_Publication | None, str | None]:
    uid = int(user_id)
    actor = actor or {}
    prior_revision = None
    prior_snapshot = None
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        current_revision_id = _ensure_title_catalog_revision_state_conn(conn)
        draft_row = conn.execute(
            'SELECT * FROM title_catalog_drafts WHERE user_id = ?', (uid,),
        ).fetchone()
        if draft_row is None:
            return None, '没有可发布的草稿'
        if int(draft_row['base_revision_id']) != current_revision_id:
            return None, '目录已被其他人发布过，请重新载入并合并修改'
        prior_revision = conn.execute(
            'SELECT * FROM title_catalog_revisions WHERE revision_id = ?',
            (current_revision_id,),
        ).fetchone()
        try:
            prior_snapshot = json.loads(prior_revision['snapshot_json']) if prior_revision else _title_catalog_snapshot_conn(conn)
            target_snapshot = json.loads(draft_row['draft_json'])
            result = _publish_title_catalog_snapshot_conn(
                conn, target_snapshot, actor, 'publish', message, current_revision_id,
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            conn.rollback()
            return None, str(exc)
        conn.execute('DELETE FROM title_catalog_drafts WHERE user_id = ?', (uid,))
        conn.commit()
    backup_errors = []
    for revision_id, snapshot, created_at in (
        (
            int(prior_revision['revision_id']) if prior_revision else current_revision_id,
            prior_snapshot,
            prior_revision['created_at'] if prior_revision else None,
        ),
        (result['revision_id'], result['snapshot'], utc_now()),
    ):
        try:
            _write_title_catalog_backup(revision_id, snapshot, created_at)
        except OSError as exc:
            backup_errors.append(str(exc))
    result['backup_errors'] = backup_errors
    return result, None


def rollback_title_catalog_revision(
    user_id: int | str, target_revision_id: int | str, actor: _Actor | None = None,
    message: str | None = '', *,
    get_db_connection: _Connect, _ensure_title_catalog_revision_state_conn: _EnsureRevision,
    _title_catalog_snapshot_conn: _SnapshotReader, _publish_title_catalog_snapshot_conn: _PublishSnapshot,
    utc_now: _Timestamp, _write_title_catalog_backup: _WriteBackup,
) -> tuple[_Publication | None, str | None]:
    uid = int(user_id)
    actor = actor or {}
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        current_revision_id = _ensure_title_catalog_revision_state_conn(conn)
        current_row = conn.execute(
            'SELECT * FROM title_catalog_revisions WHERE revision_id = ?',
            (current_revision_id,),
        ).fetchone()
        target_row = conn.execute(
            'SELECT * FROM title_catalog_revisions WHERE revision_id = ?',
            (int(target_revision_id),),
        ).fetchone()
        if target_row is None:
            return None, '目标版本不存在或已超出保留范围'
        current_snapshot = _title_catalog_snapshot_conn(conn)
        try:
            target_snapshot = json.loads(target_row['snapshot_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            return None, '目标版本的快照已损坏'
        target_by_id = {item['id']: item for item in target_snapshot.get('titles') or []}
        for item in current_snapshot.get('titles') or []:
            if item['id'] not in target_by_id:
                retired = dict(item)
                retired['active'] = False
                retired['purchasable'] = False
                retired['shop_weight'] = 0
                target_snapshot.setdefault('titles', []).append(retired)
        try:
            result = _publish_title_catalog_snapshot_conn(
                conn,
                target_snapshot,
                actor,
                'rollback',
                message or f'Rollback to revision {int(target_revision_id)}',
                current_revision_id,
            )
        except ValueError as exc:
            conn.rollback()
            return None, str(exc)
        conn.execute('DELETE FROM title_catalog_drafts WHERE user_id = ?', (uid,))
        conn.commit()
    backup_errors = []
    for revision_id, snapshot, created_at in (
        (current_revision_id, current_snapshot, current_row['created_at'] if current_row else None),
        (result['revision_id'], result['snapshot'], utc_now()),
    ):
        try:
            _write_title_catalog_backup(revision_id, snapshot, created_at)
        except OSError as exc:
            backup_errors.append(str(exc))
    result['backup_errors'] = backup_errors
    return result, None
