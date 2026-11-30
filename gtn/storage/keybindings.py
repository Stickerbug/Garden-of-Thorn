"""Account keybinding storage; the caller provides the SQLite connection factory."""

import json
import re
from sqlite3 import Connection
from typing import Callable


KEYBINDINGS_SCHEMA_VERSION = 1
KEYBINDING_ACTION_IDS = frozenset({
    'confirm',
    'cancel',
    'refresh',
    'navigate_left',
    'navigate_right',
    'navigate_up',
    'navigate_down',
    'toggle_focused',
    'target_self',
    'target_enemy',
    'target_teammate',
    'target_enemy_2',
    'end_turn',
    'view_log',
    'view_spectators',
    'view_draw',
    'view_discard',
    'view_exile',
    'pass_response',
    'focus_chat',
    'shortcut_help',
    'solo_undo',
    'solo_redo',
})
KEYBINDING_FIXED_CODES = frozenset({
    'Backquote',
    *(f'Digit{index}' for index in range(10)),
})
KEYBINDING_CODE_RE = re.compile(
    r'^(?:(?:Ctrl|Alt|Shift|Meta)\+){0,4}[A-Za-z][A-Za-z0-9]{0,31}$'
)


def _normalize_keybinding_code(value):
    token = str(value or '').strip()
    if not token or len(token) > 64 or not KEYBINDING_CODE_RE.fullmatch(token):
        return None
    parts = token.split('+')
    base = parts[-1]
    modifiers = parts[:-1]
    if len(modifiers) != len(set(modifiers)):
        return None
    order = {'Ctrl': 0, 'Alt': 1, 'Shift': 2, 'Meta': 3}
    if any(part not in order for part in modifiers):
        return None
    return '+'.join([*sorted(modifiers, key=order.__getitem__), base])


def normalize_user_keybindings(payload):
    source = payload if isinstance(payload, dict) else {}
    raw_overrides = source.get('overrides')
    overrides = {}
    if isinstance(raw_overrides, dict):
        for raw_action, raw_binding in raw_overrides.items():
            action = str(raw_action or '').strip()
            if action not in KEYBINDING_ACTION_IDS:
                continue
            binding = _normalize_keybinding_code(raw_binding)
            if binding and binding not in KEYBINDING_FIXED_CODES:
                overrides[action] = binding

    raw_unbound = source.get('unbound')
    unbound = []
    if isinstance(raw_unbound, (list, tuple, set)):
        unbound = sorted({
            str(action or '').strip()
            for action in raw_unbound
            if str(action or '').strip() in KEYBINDING_ACTION_IDS
        })
    for action in unbound:
        overrides.pop(action, None)

    return {
        'schema': KEYBINDINGS_SCHEMA_VERSION,
        'overrides': dict(sorted(overrides.items())),
        'unbound': unbound,
        'show_hints': source.get('show_hints') is not False,
    }


def _keybindings_from_row(row):
    raw = row['keybindings_json'] if row is not None and 'keybindings_json' in row.keys() else None
    try:
        payload = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        payload = {}
    config = normalize_user_keybindings(payload)
    config['revision'] = max(
        0,
        int(row['keybindings_revision'] or 0)
        if row is not None and 'keybindings_revision' in row.keys()
        else 0,
    )
    return config


def get_user_keybindings(user_id, *, get_db_connection: Callable[[], Connection]):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    with get_db_connection() as conn:
        row = conn.execute(
            'SELECT keybindings_json, keybindings_revision FROM users WHERE id = ? AND deleted_at IS NULL',
            (uid,),
        ).fetchone()
    return _keybindings_from_row(row) if row is not None else None


def update_user_keybindings(
    user_id, payload, expected_revision=None, *, get_db_connection: Callable[[], Connection]
):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, 'account_required'
    try:
        expected = int(expected_revision)
    except (TypeError, ValueError):
        expected = None
    config = normalize_user_keybindings(payload)
    serialized = json.dumps(config, ensure_ascii=False, separators=(',', ':'), sort_keys=True)
    if len(serialized.encode('utf-8')) > 8192:
        return None, 'payload_too_large'

    with get_db_connection() as conn:
        row = conn.execute(
            'SELECT keybindings_json, keybindings_revision FROM users WHERE id = ? AND deleted_at IS NULL',
            (uid,),
        ).fetchone()
        if row is None:
            return None, 'account_required'
        current_revision = max(0, int(row['keybindings_revision'] or 0))
        if expected is not None and expected != current_revision:
            return _keybindings_from_row(row), 'revision_conflict'
        next_revision = current_revision + 1
        cursor = conn.execute(
            '''
            UPDATE users
            SET keybindings_json = ?, keybindings_revision = ?
            WHERE id = ? AND COALESCE(keybindings_revision, 0) = ?
            ''',
            (serialized, next_revision, uid, current_revision),
        )
        if cursor.rowcount != 1:
            latest = conn.execute(
                'SELECT keybindings_json, keybindings_revision FROM users WHERE id = ?',
                (uid,),
            ).fetchone()
            return _keybindings_from_row(latest), 'revision_conflict'
        conn.commit()
    config['revision'] = next_revision
    return config, None
