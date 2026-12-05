"""SQLite persistence for server-owned solo story runs and bank deposits."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from sqlite3 import Connection, Row
from types import ModuleType
from typing import Any, Literal, Protocol


_OpenConnection = Callable[[], AbstractContextManager[Connection]]
_RunPayload = dict[str, object]
_PayloadFromRow = Callable[[Row | None], _RunPayload | None]
_StoryState = dict[str, Any]
_CommitOutcome = Literal['not_found', 'duplicate', 'invalid_state', 'content_version', 'version', 'insufficient_dew', 'committed']
_ManualSavePayload = dict[str, object]
_ListManualSaves = Callable[[int, str], list[_ManualSavePayload]]
_SnapshotState = Callable[[_StoryState], _StoryState]
_ManualSaveSourceError = Literal['not_found', 'version', 'invalid_state', 'content_version', 'phase']
_ManualSaveCreateOutcome = Literal[_ManualSaveSourceError, 'saved']
_ManualSaveDeleteOutcome = Literal['not_found', 'save_not_found', 'deleted']
_ManualSaveLoadOutcome = Literal[_ManualSaveSourceError, 'save_not_found', 'invalid_save', 'loaded']

_STANDARD_JSON_DUMPS = json.dumps
_STANDARD_JSON_ENCODER = json.JSONEncoder
_native_story_storage_json = None
if os.getenv('GTN_RUST_RULES') == '1':
    import _gtn_rules

    _native_story_storage_json = getattr(_gtn_rules, 'encode_story_storage_json', None)


class _CompletionRecorder(Protocol):
    def __call__(
        self,
        conn: Connection,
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


def get_active_story_run(
    user_id: int | str,
    *,
    open_connection: _OpenConnection,
    payload_from_row: _PayloadFromRow,
) -> _RunPayload | None:
    with open_connection() as conn:
        row = conn.execute(
            '''SELECT * FROM story_runs
               WHERE user_id = ? AND status = 'active'
               ORDER BY updated_at DESC LIMIT 1''',
            (int(user_id),),
        ).fetchone()
        payload = payload_from_row(row)
        if row and row['state_version'] == 1 and 'last_verified_seq' in row.keys() and row['last_verified_seq']:
            # Runs from the first Worker implementation only saved progress in checkpoints.
            checkpoint = conn.execute(
                "SELECT state_json FROM story_run_checkpoints WHERE run_id = ? AND seq = ? "
                "AND verify_status = 'verified'",
                (row['id'], row['last_verified_seq']),
            ).fetchone()
            if checkpoint and checkpoint['state_json'] and payload is not None:
                try:
                    state = json.loads(checkpoint['state_json'])
                except (TypeError, ValueError):
                    state = None
                if isinstance(state, dict) and state.get('content_version') == row['content_version']:
                    payload['state'] = state
    return payload


def get_story_run_action(
    user_id: int | str,
    run_id: str | None,
    action_id: str | None,
    *,
    open_connection: _OpenConnection,
) -> dict[str, object] | None:
    user_id = int(user_id)
    run_id = str(run_id or '').strip()
    action_id = str(action_id or '').strip()
    if not run_id or not action_id:
        return None
    with open_connection() as conn:
        row = conn.execute(
            '''SELECT a.* FROM story_run_actions a
               JOIN story_runs r ON r.id = a.run_id
               WHERE a.run_id = ? AND a.action_id = ? AND r.user_id = ?
               LIMIT 1''',
            (run_id, action_id, user_id),
        ).fetchone()
    return dict(row) if row is not None else None


_STORY_MANUAL_SAVE_STABLE_PHASES = frozenset({
    'journey_setup',
    'easy_relic',
    'blessing',
    'map',
    'combat',
    'room',
    'reward',
    'stage_choice',
    'complete',
    'game_over',
})


def _story_manual_save_state_is_stable(
    state: object,
    *,
    stable_phases: Callable[[], frozenset[str]],
) -> bool:
    """Return whether a persisted solo state is a complete UI checkpoint.

    Story actions are committed as one SQLite transaction. Every recognized
    phase in an active run is therefore authoritative between requests; client
    animations and partially built action results never enter ``state_json``.
    """
    return (
        isinstance(state, dict)
        and isinstance(state.get('player'), dict)
        and str(state.get('phase') or '') in stable_phases()
    )


def _story_manual_save_snapshot(
    state: _StoryState,
    *,
    json_module: Callable[[], ModuleType],
) -> _StoryState:
    snapshot = json_module().loads(json_module().dumps(state, ensure_ascii=False))
    snapshot['last_events'] = []
    snapshot.pop('recovery_checkpoint', None)
    phase = str(snapshot.get('phase') or '')
    if phase in {'combat', 'room', 'reward'}:
        checkpoint_state = json_module().loads(json_module().dumps(snapshot, ensure_ascii=False))
        snapshot['recovery_checkpoint'] = {
            'version': 1,
            'kind': f'manual_{phase}',
            'node_id': snapshot.get('current_node_id'),
            'state': checkpoint_state,
        }
    return snapshot


def _story_manual_save_payload(
    row: Row | None,
    *,
    json_module: Callable[[], ModuleType],
) -> _ManualSavePayload | None:
    if row is None:
        return None
    payload = dict(row)
    raw_state = payload.pop('state_json', None)
    try:
        state = json_module().loads(raw_state or '{}')
    except (TypeError, ValueError, json_module().JSONDecodeError):
        state = {}
    payload['phase'] = str(state.get('phase') or '')
    return payload


def list_story_manual_saves(
    user_id: int | str,
    run_id: str | None,
    *,
    open_connection: _OpenConnection,
    payload_from_row: Callable[[Row], _ManualSavePayload],
) -> list[_ManualSavePayload]:
    user_id = int(user_id)
    run_id = str(run_id or '').strip()
    if not run_id:
        return []
    with open_connection() as conn:
        rows = conn.execute(
            '''SELECT id, run_id, user_id, slot_index, source_state_version,
                      state_json, stage, floor, node_id, created_at
               FROM story_manual_saves
               WHERE user_id = ? AND run_id = ?
               ORDER BY slot_index ASC''',
            (user_id, run_id),
        ).fetchall()
    return [payload_from_row(row) for row in rows]


def _read_manual_save_source(
    conn: Connection, user_id: int, run_id: str, expected_version: int,
    *, json_module: Callable[[], ModuleType], state_is_stable: Callable[[object], bool],
) -> tuple[Row | None, _StoryState | None, _ManualSaveSourceError | None]:
    row = conn.execute(
        '''SELECT * FROM story_runs
           WHERE id = ? AND user_id = ? AND status = 'active' LIMIT 1''',
        (run_id, user_id),
    ).fetchone()
    if row is None:
        return None, None, 'not_found'
    if int(row['state_version']) != expected_version:
        return row, None, 'version'
    try:
        state = json_module().loads(row['state_json'] or '{}')
    except (TypeError, ValueError, json_module().JSONDecodeError):
        return row, None, 'invalid_state'
    if str(state.get('content_version') or '') != str(row['content_version'] or ''):
        return row, None, 'content_version'
    if not state_is_stable(state):
        return row, None, 'phase'
    return row, state, None


def create_story_manual_save(
    user_id: int | str,
    run_id: str | None,
    expected_state_version: int | str,
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
    json_module: Callable[[], ModuleType],
    payload_from_row: _PayloadFromRow,
    state_is_stable: Callable[[object], bool],
    snapshot_state: _SnapshotState,
    list_saves: _ListManualSaves,
) -> tuple[list[_ManualSavePayload] | _RunPayload | None, _ManualSaveCreateOutcome]:
    """Store one committed UI state, retaining the newest three snapshots."""
    user_id = int(user_id)
    run_id = str(run_id or '').strip()
    expected_state_version = int(expected_state_version)
    now = utc_now_iso()
    with open_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        run_row, state, error = _read_manual_save_source(
            conn, user_id, run_id, expected_state_version,
            json_module=json_module, state_is_stable=state_is_stable,
        )
        if error is not None:
            conn.rollback()
            return (payload_from_row(run_row) if run_row is not None else None), error

        snapshot = snapshot_state(state)
        snapshot_json = json_module().dumps(
            snapshot, ensure_ascii=False, separators=(',', ':'),
        )
        conn.execute(
            'DELETE FROM story_manual_saves WHERE run_id = ? AND slot_index >= 2',
            (run_id,),
        )
        conn.execute(
            'UPDATE story_manual_saves SET slot_index = 2 '
            'WHERE run_id = ? AND slot_index = 1',
            (run_id,),
        )
        conn.execute(
            'UPDATE story_manual_saves SET slot_index = 1 '
            'WHERE run_id = ? AND slot_index = 0',
            (run_id,),
        )
        conn.execute(
            '''INSERT INTO story_manual_saves
               (run_id, user_id, slot_index, source_state_version, state_json,
                stage, floor, node_id, created_at)
               VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?)''',
            (
                run_id,
                user_id,
                expected_state_version,
                snapshot_json,
                int(state.get('stage') or 1),
                int(state.get('current_floor') or 1),
                str(state.get('current_node_id') or ''),
                now,
            ),
        )
        conn.execute(
            '''UPDATE story_runs
               SET manual_save_count = manual_save_count + 1,
                   updated_at = ?
               WHERE id = ? AND user_id = ? AND status = 'active' ''',
            (now, run_id, user_id),
        )
        conn.commit()
    return list_saves(user_id, run_id), 'saved'


def delete_story_manual_save(
    user_id: int | str,
    run_id: str | None,
    save_id: int | str,
    *,
    open_connection: _OpenConnection,
    list_saves: _ListManualSaves,
) -> tuple[list[_ManualSavePayload] | None, _ManualSaveDeleteOutcome]:
    """Delete one manual story save and compact the remaining save slots."""
    user_id = int(user_id)
    run_id = str(run_id or '').strip()
    save_id = int(save_id)
    with open_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        run_row = conn.execute(
            '''SELECT id FROM story_runs
               WHERE id = ? AND user_id = ? AND status = 'active' LIMIT 1''',
            (run_id, user_id),
        ).fetchone()
        if run_row is None:
            conn.rollback()
            return None, 'not_found'
        save_row = conn.execute(
            '''SELECT id FROM story_manual_saves
               WHERE id = ? AND run_id = ? AND user_id = ? LIMIT 1''',
            (save_id, run_id, user_id),
        ).fetchone()
        if save_row is None:
            conn.rollback()
            return list_saves(user_id, run_id), 'save_not_found'
        conn.execute(
            '''DELETE FROM story_manual_saves
               WHERE id = ? AND run_id = ? AND user_id = ?''',
            (save_id, run_id, user_id),
        )
        rows = conn.execute(
            '''SELECT id FROM story_manual_saves
               WHERE run_id = ? AND user_id = ?
               ORDER BY slot_index ASC, created_at DESC, id DESC''',
            (run_id, user_id),
        ).fetchall()
        for slot_index, row in enumerate(rows):
            conn.execute(
                'UPDATE story_manual_saves SET slot_index = ? WHERE id = ?',
                (slot_index, int(row['id'])),
            )
        conn.commit()
    return list_saves(user_id, run_id), 'deleted'


def load_story_manual_save(
    user_id: int | str,
    run_id: str | None,
    save_id: int | str,
    expected_state_version: int | str,
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
    json_module: Callable[[], ModuleType],
    payload_from_row: _PayloadFromRow,
    state_is_stable: Callable[[object], bool],
    snapshot_state: _SnapshotState,
) -> tuple[_RunPayload | None, _ManualSaveLoadOutcome]:
    """Restore a committed UI snapshot without touching account currencies."""
    user_id = int(user_id)
    run_id = str(run_id or '').strip()
    save_id = int(save_id)
    expected_state_version = int(expected_state_version)
    now = utc_now_iso()
    with open_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        run_row, _, error = _read_manual_save_source(
            conn, user_id, run_id, expected_state_version,
            json_module=json_module, state_is_stable=state_is_stable,
        )
        if error is not None:
            conn.rollback()
            return (payload_from_row(run_row) if run_row is not None else None), error
        row_content_version = str(run_row['content_version'] or '')
        save_row = conn.execute(
            '''SELECT * FROM story_manual_saves
               WHERE id = ? AND run_id = ? AND user_id = ? LIMIT 1''',
            (save_id, run_id, user_id),
        ).fetchone()
        if save_row is None:
            conn.rollback()
            return payload_from_row(run_row), 'save_not_found'
        try:
            restored = json_module().loads(save_row['state_json'] or '{}')
        except (TypeError, ValueError, json_module().JSONDecodeError):
            conn.rollback()
            return payload_from_row(run_row), 'invalid_save'
        if str(restored.get('content_version') or '') != row_content_version:
            conn.rollback()
            return payload_from_row(run_row), 'content_version'
        if not state_is_stable(restored):
            conn.rollback()
            return payload_from_row(run_row), 'invalid_save'
        restored = snapshot_state(restored)
        # 读档属于 SL：结局伤害与通关结算的 SL 系数保持 1.0。
        restored['sl_used'] = True
        # 2026-10-16 修复：银行无限存钱——回档时清空银行余额，防止
        # 「存钱→存档→取钱→回档→再取钱」的无限循环。
        if int(restored.get('event_bank') or 0) > 0:
            restored['event_bank'] = 0
        state_json = json_module().dumps(
            restored, ensure_ascii=False, separators=(',', ':'),
        )
        conn.execute(
            '''UPDATE story_runs
               SET state_json = ?, state_version = state_version + 1,
                   manual_load_count = manual_load_count + 1,
                   updated_at = ?
               WHERE id = ? AND user_id = ? AND status = 'active' ''',
            (state_json, now, run_id, user_id),
        )
        conn.commit()
        updated = conn.execute(
            'SELECT * FROM story_runs WHERE id = ?', (run_id,),
        ).fetchone()
    return payload_from_row(updated), 'loaded'


def _finish_story_action(
    conn: Connection, run: Row, run_id: str, user_id: int, state: _StoryState, *,
    now: str, result: Literal['victory', 'defeat'], award: bool,
) -> None:
    victory = result == 'victory'
    if award:
        # Payout failures also abort the enclosing action and its completion record.
        savepoint = 'story_clear_settlement' if victory else 'story_defeat_settlement'
        conn.execute(f'SAVEPOINT {savepoint}')
        try:
            from gtn.application.story.story_score import settle_story_clear_conn

            options = {} if victory else {'victory': False}
            settle_story_clear_conn(conn, user_id=user_id, run_id=run_id, state=state, **options)
        except Exception as exc:
            label = 'reward' if victory else 'defeat'
            print(f'[story] {label} settle failed: {type(exc).__name__}: {exc}', flush=True)
            conn.execute(f'ROLLBACK TO {savepoint}')
            conn.execute(f'RELEASE {savepoint}')
            conn.rollback()
            raise
        else:
            conn.execute(f'RELEASE {savepoint}')
    try:
        from gtn.storage.story_history import record_run_summary_conn

        record_run_summary_conn(
            conn, run_id, user_id, state,
            started_at=run['created_at'], ended_at=now, result=result,
        )
    except Exception as exc:
        prefix = '' if victory else 'defeat '
        print(f'[story] {prefix}history summary failed: {type(exc).__name__}: {exc}', flush=True)


def commit_story_run_action(
    user_id: int | str,
    run_id: str | None,
    expected_state_version: int | str,
    action_id: str | None,
    action_type: str | None,
    action_payload: object,
    next_state: _StoryState | None,
    *,
    bank_deposit: int | None = None,
    dew_spent: int = 0,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
    payload_from_row: _PayloadFromRow,
    record_completion: _CompletionRecorder,
) -> tuple[_RunPayload | None, _CommitOutcome]:
    """Persist one story action exactly once with optimistic concurrency."""
    user_id = int(user_id)
    run_id = str(run_id or '').strip()
    action_id = str(action_id or '').strip()
    action_type = str(action_type or '').strip()
    expected_state_version = int(expected_state_version)
    now = utc_now_iso()
    payload_json = json.dumps(
        action_payload or {}, ensure_ascii=False, separators=(',', ':'),
    )
    state = next_state or {}
    state_json = (
        _native_story_storage_json(state)
        if (
            _native_story_storage_json is not None
            and json.dumps is _STANDARD_JSON_DUMPS
            and json.JSONEncoder is _STANDARD_JSON_ENCODER
        )
        else None
    )
    if state_json is None:
        state_json = json.dumps(state, ensure_ascii=False, separators=(',', ':'))

    with open_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute(
            '''SELECT * FROM story_runs
               WHERE id = ? AND user_id = ? AND status = 'active' LIMIT 1''',
            (run_id, user_id),
        ).fetchone()
        if row is None:
            conn.rollback()
            return None, 'not_found'

        duplicate = conn.execute(
            '''SELECT id FROM story_run_actions
               WHERE run_id = ? AND action_id = ? LIMIT 1''',
            (run_id, action_id),
        ).fetchone()
        if duplicate is not None:
            conn.rollback()
            return payload_from_row(row), 'duplicate'

        try:
            current_state = json.loads(row['state_json'] or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            conn.rollback()
            return payload_from_row(row), 'invalid_state'
        already_complete = (
            str((current_state or {}).get('phase') or '') == 'complete'
            and (current_state or {}).get('completed') is True
        )
        already_over = str((current_state or {}).get('phase') or '') == 'game_over'
        dev_run = bool(
            (next_state or {}).get('dev_mode')
            or (current_state or {}).get('dev_mode')
        )
        row_content_version = str(row['content_version'] or '')
        if (
            str(current_state.get('content_version') or '') != row_content_version
            or str((next_state or {}).get('content_version') or '') != row_content_version
        ):
            conn.rollback()
            return payload_from_row(row), 'content_version'

        if int(row['state_version']) != expected_state_version:
            conn.rollback()
            return payload_from_row(row), 'version'

        if not dev_run and not settle_story_account_conn(
            conn, user_id, dew_spent=dew_spent, bank_deposit=bank_deposit,
            source_id=run_id + ':' + action_id, now=now,
        ):
            conn.rollback()
            return payload_from_row(row), 'insufficient_dew'

        sequence_row = conn.execute(
            'SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence '
            'FROM story_run_actions WHERE run_id = ?',
            (run_id,),
        ).fetchone()
        sequence = int(sequence_row['next_sequence'])
        conn.execute(
            '''INSERT INTO story_run_actions
               (run_id, sequence, action_id, action_type, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (run_id, sequence, action_id, action_type, payload_json, now),
        )
        conn.execute(
            '''UPDATE story_runs
               SET state_json = ?, state_version = state_version + 1, updated_at = ?
               WHERE id = ? AND user_id = ? AND status = 'active' ''',
            (state_json, now, run_id, user_id),
        )
        if (
            not already_complete
            and not dev_run
            and str((next_state or {}).get('phase') or '') == 'complete'
            and (next_state or {}).get('completed') is True
        ):
            player = (next_state or {}).get('player') or {}
            record_completion(
                conn,
                source_kind='solo',
                source_id=run_id,
                user_id=user_id,
                character_id=(next_state or {}).get('character_id')
                or player.get('character_id')
                or 'common_flower',
                difficulty=(next_state or {}).get('difficulty') or 'normal',
                journey_mode=(next_state or {}).get('journey_mode') or 'standard',
                completed_at=now,
            )
            _finish_story_action(
                conn, row, run_id, user_id, state, now=now, result='victory', award=True,
            )
        # 阵亡结算（2026-11-23）：未通关的一局同样结算——「完成阶段」只计已经
        # 打完 boss 的幕数（story_score.completed_stage_count 的 stage-1 口径），
        # 荆露/金露/通行证经验照发，但不清空银行存款。
        # 主动投降不发奖（否则「打完第一幕 boss 就投降」可以反复刷分），
        # 只落一条战败历史。
        if (
            not already_over
            and not dev_run
            and not already_complete
            and str((next_state or {}).get('phase') or '') == 'game_over'
            and (next_state or {}).get('completed') is not True
        ):
            _finish_story_action(
                conn, row, run_id, user_id, state,
                now=now, result='defeat', award=action_type != 'surrender',
            )
        conn.commit()
        updated = conn.execute(
            'SELECT * FROM story_runs WHERE id = ?', (run_id,),
        ).fetchone()
    return payload_from_row(updated), 'committed'


def get_story_bank(
    user_id: int | str,
    *,
    get_db_connection: Callable[[], Connection],
) -> int:
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return 0
    with get_db_connection() as conn:
        row = conn.execute(
            '''
            SELECT deposit FROM story_bank_accounts
            WHERE user_id = ?
            ''',
            (user_id,),
        ).fetchone()
    if row is None:
        return 0
    try:
        return max(0, int(row['deposit'] or 0))
    except (TypeError, ValueError):
        return 0


def set_story_bank(
    user_id: int | str,
    deposit: int | str | None,
    *,
    get_db_connection: Callable[[], Connection],
    utc_now: Callable[[], str],
) -> int:
    try:
        user_id = int(user_id)
        deposit = max(0, int(deposit or 0))
    except (TypeError, ValueError):
        return 0
    with get_db_connection() as conn:
        _set_story_bank_conn(conn, user_id, deposit, utc_now())
    return deposit


def _spend_story_dew_conn(conn: Connection, user_id: int, amount: int, source_id: str, now: str) -> bool:
    """Debit ordinary dew and write its receipt in the caller's write transaction."""
    updated = conn.execute(
        'UPDATE users SET thorn_dew_free = thorn_dew_free - ? WHERE id = ? AND thorn_dew_free >= ?',
        (amount, user_id, amount),
    )
    if updated.rowcount != 1:
        return False
    conn.execute(
        """INSERT INTO user_currency_transactions (
            user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
            balance_free_after, balance_paid_after, admin_username, created_at
        )
        SELECT id, 'thorn_dew', ?, 0, '操控现实', 'story_reality_control', ?,
            thorn_dew_free, thorn_dew_paid, '', ?
        FROM users WHERE id = ?""",
        (-amount, source_id, now, user_id),
    )
    return True


def settle_story_account_conn(
    conn: Connection, user_id: int, *, dew_spent: int, bank_deposit: int | None, source_id: str, now: str,
) -> bool:
    if dew_spent > 0 and not _spend_story_dew_conn(conn, user_id, dew_spent, source_id, now):
        return False
    if bank_deposit is not None:
        _set_story_bank_conn(conn, user_id, bank_deposit, now)
    return True


def _set_story_bank_conn(conn: Connection, user_id: int, deposit: int, updated_at: str) -> None:
    conn.execute(
        '''
        INSERT INTO story_bank_accounts (user_id, deposit, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            deposit = excluded.deposit,
            updated_at = excluded.updated_at
        ''',
        (user_id, deposit, updated_at),
    )


def create_story_run(
    user_id: int | str,
    seed: int | str,
    content_version: str,
    state: _StoryState | None,
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
    token_hex: Callable[[int], str],
    payload_from_row: _PayloadFromRow,
) -> tuple[_RunPayload | None, bool]:
    user_id = int(user_id)
    now = utc_now_iso()
    run_id = token_hex(16)
    state_json = json.dumps(state or {}, ensure_ascii=False, separators=(',', ':'))
    with open_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM story_runs WHERE user_id = ? AND status = 'active' LIMIT 1",
            (user_id,),
        ).fetchone()
        if existing is not None:
            return payload_from_row(existing), False
        try:
            conn.execute(
                '''INSERT INTO story_runs
                   (id, user_id, status, seed, content_version, state_version,
                    state_json, created_at, updated_at)
                   VALUES (?, ?, 'active', ?, ?, 1, ?, ?, ?)''',
                (run_id, user_id, str(seed), str(content_version), state_json, now, now),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            # Two tabs may start a run simultaneously; the existing run wins.
            conn.rollback()
            existing = conn.execute(
                "SELECT * FROM story_runs WHERE user_id = ? AND status = 'active' LIMIT 1",
                (user_id,),
            ).fetchone()
            if existing is None:
                raise
            return payload_from_row(existing), False
        row = conn.execute('SELECT * FROM story_runs WHERE id = ?', (run_id,)).fetchone()
    return payload_from_row(row), True


def abandon_story_run(
    user_id: int | str,
    run_id: str | None = None,
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
) -> bool:
    user_id = int(user_id)
    now = utc_now_iso()
    clauses = ["user_id = ?", "status = 'active'"]
    params = [user_id]
    if run_id:
        clauses.append('id = ?')
        params.append(str(run_id))
    with open_connection() as conn:
        # 旅程历史（2026-10-09）：弃局前先落摘要——快照 phase=game_over 记为
        # defeat（战败后重开/弃局都走这里），其余记为 abandoned。
        dev_run_ids = []
        try:
            import json as _json
            from gtn.storage.story_history import record_run_summary_conn
            from gtn.storage.story_history import ensure_schema as _history_ensure_schema
            _history_ensure_schema(conn)
            for row in conn.execute(
                f"SELECT id, created_at, state_json FROM story_runs WHERE {' AND '.join(clauses)}",
                params,
            ).fetchall():
                try:
                    state = _json.loads(row['state_json'] or '{}')
                except (TypeError, ValueError, _json.JSONDecodeError):
                    state = {}
                # 开发人员模式的旅程不写旅程记录，直接删除本次旅程及其动作日志，
                # 不在服务端留下永久数据。
                if state.get('dev_mode'):
                    dev_run_ids.append(str(row['id']))
                    continue
                # 已有摘要（如通关后 UI 走 abandon 关闭旧局）不覆盖：
                # victory 的记录以结算分支为准。
                existing = conn.execute(
                    'SELECT 1 FROM story_run_summaries WHERE run_id = ? LIMIT 1',
                    (str(row['id']),),
                ).fetchone()
                if existing is not None:
                    continue
                record_run_summary_conn(
                    conn, row['id'], user_id, state,
                    started_at=row['created_at'], ended_at=now,
                    result='defeat' if str(state.get('phase') or '') == 'game_over' else 'abandoned',
                )
            for dev_run_id in dev_run_ids:
                conn.execute('DELETE FROM story_run_actions WHERE run_id = ?', (dev_run_id,))
                conn.execute('DELETE FROM story_manual_saves WHERE run_id = ?', (dev_run_id,))
                conn.execute('DELETE FROM story_runs WHERE id = ?', (dev_run_id,))
            conn.commit()
        except Exception as exc:
            print(f'[story] abandon history summary failed: {type(exc).__name__}: {exc}', flush=True)
        cursor = conn.execute(
            f"UPDATE story_runs SET status = 'abandoned', updated_at = ?, completed_at = ? "
            f"WHERE {' AND '.join(clauses)}",
            (now, now, *params),
        )
        conn.commit()
    return bool(cursor.rowcount) or bool(dev_run_ids)


def reset_story_run_map(
    user_id: int | str,
    seed: int | str,
    content_version: str,
    state: _StoryState | None,
    run_id: str | None = None,
    *,
    open_connection: _OpenConnection,
    utc_now_iso: Callable[[], str],
    payload_from_row: _PayloadFromRow,
) -> _RunPayload | None:
    user_id = int(user_id)
    now = utc_now_iso()
    clauses = ["user_id = ?", "status = 'active'"]
    params = [user_id]
    if run_id:
        clauses.append('id = ?')
        params.append(str(run_id))
    state_json = json.dumps(state or {}, ensure_ascii=False, separators=(',', ':'))
    with open_connection() as conn:
        row = conn.execute(
            f"SELECT id FROM story_runs WHERE {' AND '.join(clauses)} "
            'ORDER BY updated_at DESC LIMIT 1',
            params,
        ).fetchone()
        if row is None:
            return None
        active_run_id = row['id']
        conn.execute('DELETE FROM story_run_actions WHERE run_id = ?', (active_run_id,))
        conn.execute(
            '''UPDATE story_runs
               SET seed = ?, content_version = ?, state_version = state_version + 1,
                   state_json = ?, updated_at = ?, completed_at = NULL
               WHERE id = ? AND user_id = ? AND status = 'active' ''',
            (str(seed), str(content_version), state_json, now, active_run_id, user_id),
        )
        conn.commit()
        updated = conn.execute('SELECT * FROM story_runs WHERE id = ?', (active_run_id,)).fetchone()
    return payload_from_row(updated)
