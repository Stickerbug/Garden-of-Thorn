"""SQLite persistence for account-backed client settings."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from sqlite3 import Connection
from typing import Protocol, SupportsIndex, SupportsInt, TypedDict


_UserId = str | bytes | bytearray | memoryview | SupportsInt | SupportsIndex
_Connect = Callable[[], Connection]
_Closing = Callable[[Connection], AbstractContextManager[Connection]]
_UtcIso = Callable[[datetime], str]


class _JsonCodec(Protocol):
    def loads(self, source: str | bytes | bytearray, /) -> object: ...

    def dumps(
        self, settings: dict[str, str], /, *, ensure_ascii: bool,
        separators: tuple[str, str] | None = None,
    ) -> str: ...


class _StoredSettings(TypedDict):
    settings: dict[str, object]
    updated_at: str


def get_client_settings(
    user_id: _UserId, *, get_db_connection: _Connect,
    resolve_closing: Callable[[], _Closing], resolve_json: Callable[[], _JsonCodec],
) -> _StoredSettings | None:
    uid = int(user_id)
    with resolve_closing()(get_db_connection()) as conn:
        row = conn.execute(
            'SELECT settings_json, updated_at FROM client_settings WHERE user_id = ?',
            (uid,),
        ).fetchone()
    if row is None:
        return None
    try:
        settings = resolve_json().loads(row['settings_json'] or '{}')
    except (TypeError, ValueError):
        settings = {}
    return {
        'settings': settings if isinstance(settings, dict) else {},
        'updated_at': row['updated_at'],
    }


def save_client_settings(
    user_id: _UserId, settings: object, *, get_db_connection: _Connect,
    resolve_closing: Callable[[], _Closing], resolve_json: Callable[[], _JsonCodec],
    utc_now_dt: Callable[[], datetime], resolve_utc_iso: Callable[[], _UtcIso],
) -> bool:
    uid = int(user_id)
    if not isinstance(settings, dict):
        return False
    clean = {
        str(key): str(value)
        for key, value in settings.items()
        if str(key).startswith('gtn_') and 0 < len(str(key)) <= 64 and len(str(value)) <= 512
    }
    if len(resolve_json().dumps(clean, ensure_ascii=False)) > 32768:
        return False
    now = resolve_utc_iso()(utc_now_dt())
    with resolve_closing()(get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(
            '''
            INSERT INTO client_settings (user_id, settings_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                settings_json = excluded.settings_json,
                updated_at = excluded.updated_at
            ''',
            (uid, resolve_json().dumps(clean, ensure_ascii=False, separators=(',', ':')), now),
        )
        conn.commit()
    return True
