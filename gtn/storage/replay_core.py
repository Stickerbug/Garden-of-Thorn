import hashlib
import json
import os
import sqlite3
import struct
import threading
import time
import uuid
import zlib
from collections import OrderedDict
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from functools import partial

import db as db_module
from db import DB_PATH, get_db_connection, utc_now
from gtn.storage.replay_timeline import (
    PrefixCursor,
    build_index as _build_timeline_index,
    build_timeline as _build_timeline_from_replay,
    materialize_slice as _materialize_timeline_slice,
    merge_frame_state as _merge_replay_frame_state,
    safe_int as _safe_int,
)


# 玩家到回放查询候选编号的短期缓存，值直接用作 SQLite 的 JSON 参数。
_USER_MATCH_IDS_TTL_SECONDS = 60.0
_USER_MATCH_IDS_CACHE: OrderedDict[int, tuple[float, str | None]] = OrderedDict()
_USER_MATCH_IDS_LOCK = threading.Lock()
_USER_MATCH_IDS_CACHE_CAP = 2000


def _user_match_ids_json_cached(user_id, *, ttl=None) -> str | None:
    """缓存个人回放的分页候选编号，保留历史记录的匹配规则。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    if uid <= 0:
        return None
    now = time.monotonic()
    with _USER_MATCH_IDS_LOCK:
        hit = _USER_MATCH_IDS_CACHE.get(uid)
        if hit is not None and hit[0] > now:
            _USER_MATCH_IDS_CACHE.move_to_end(uid)
            return hit[1]
    with closing(get_db_connection()) as conn:
        ids_json = conn.execute(
            '''
            SELECT json_group_array(id) FROM (
                SELECT id FROM matches
                WHERE (',' || TRIM(REPLACE(COALESCE(player_ids_json, ''), ' ', ''), '[]') || ',') LIKE ?
                ORDER BY id
            )
            ''',
            (f'%,{uid},%',),
        ).fetchone()[0]
    if ids_json == '[]':
        ids_json = None
    expires = now + (ttl if ttl is not None else _USER_MATCH_IDS_TTL_SECONDS)
    with _USER_MATCH_IDS_LOCK:
        _USER_MATCH_IDS_CACHE[uid] = (expires, ids_json)
        _USER_MATCH_IDS_CACHE.move_to_end(uid)
        while len(_USER_MATCH_IDS_CACHE) > _USER_MATCH_IDS_CACHE_CAP:
            _USER_MATCH_IDS_CACHE.popitem(last=False)
    return ids_json


REPLAY_VERSION = 2
REPLAY_DOWNLOAD_MAGIC = b'GTNRPL1\n'
DEFAULT_RETENTION_DAYS = int(os.environ.get('GTN_REPLAY_RETENTION_DAYS', '90') or 90)
CLEANUP_HOUR = int(os.environ.get('GTN_CLEANUP_HOUR', '4') or 4)
CLEANUP_MINUTE = int(os.environ.get('GTN_CLEANUP_MINUTE', '30') or 30)
MAX_REPLAY_COMPRESSED_BYTES = int(os.environ.get('GTN_REPLAY_MAX_COMPRESSED_BYTES', '4000000') or 4000000)
MAX_REPLAY_STORED_ACTIONS = int(os.environ.get('GTN_REPLAY_MAX_STORED_ACTIONS', '900') or 900)
CARDS_PLAYED_RECOVERY_MAX_COMPRESSED_BYTES = max(
    1,
    int(os.environ.get('GTN_CARDS_PLAYED_RECOVERY_MAX_COMPRESSED_BYTES', str(8 * 1024 * 1024)) or 1),
)
CARDS_PLAYED_RECOVERY_MAX_DECODED_BYTES = max(
    1,
    int(os.environ.get('GTN_CARDS_PLAYED_RECOVERY_MAX_DECODED_BYTES', str(32 * 1024 * 1024)) or 1),
)
REPLAY_EXTERNAL_BLOBS_ENABLED = str(
    os.environ.get('GTN_REPLAY_EXTERNAL_BLOBS', '1')
).strip().lower() not in {'0', 'false', 'no', 'off'}
REPLAY_ITEM_FIELDS = (
    'id', 'match_id', 'created_at', 'mode', 'player_names_json', 'winner_name', 'winner_index',
    'round_num', 'duration_ms', 'replay_version', 'replay_sha256', 'replay_size',
    'mod_source', 'mod_hash', 'community_mod_name', 'replay_prefix',
)
REPLAY_ITEM_COLUMNS = ', '.join(REPLAY_ITEM_FIELDS)
_TIMELINE_CACHE = OrderedDict()
_TIMELINE_CACHE_MAX = 4


def _json_bytes(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def _compact_replay_state(state):
    if not isinstance(state, dict):
        return {}
    return {
        'compact': True,
        'mode': state.get('mode') or '',
        'phase': state.get('phase') or '',
        'round_num': state.get('round_num') or state.get('round') or 0,
        'current_player': state.get('current_player'),
        'game_over': bool(state.get('game_over')),
        'winner': state.get('winner'),
        'winning_team': state.get('winning_team'),
        'player_names': state.get('player_names') or [],
    }


def _copy_replay_frame(frame, *, keep_state=True, compact_state=False):
    if not isinstance(frame, dict):
        return frame
    copied = dict(frame)
    state = copied.get('state')
    if keep_state:
        if compact_state:
            copied['state'] = _compact_replay_state(state)
    else:
        copied.pop('state', None)
    return copied


def _encode_replay_for_storage(replay):
    replay = dict(replay or {})
    replay.setdefault('meta', {})
    keyframes = replay.get('keyframes') if isinstance(replay.get('keyframes'), list) else []
    actions = replay.get('actions') if isinstance(replay.get('actions'), list) else []

    def encoded(candidate):
        raw = _json_bytes(candidate)
        return raw, zlib.compress(raw, level=6)

    raw, compressed = encoded(replay)
    if len(compressed) <= MAX_REPLAY_COMPRESSED_BYTES:
        return raw, compressed, False

    uses_deltas = any(
        isinstance(frame, dict)
        and isinstance(frame.get('state'), dict)
        and frame['state'].get('delta') is True
        for frame in keyframes + actions
    )
    if uses_deltas:
        # Delta frames form one ordered stream. Removing or compacting any frame
        # makes every following state unreconstructable, so preserve an unusual
        # oversized replay instead of silently turning its latter half into a
        # toolbar-only recording.
        replay['meta'] = dict(replay.get('meta') or {})
        replay['meta']['size_limit_exceeded'] = True
        raw, compressed = encoded(replay)
        return raw, compressed, False

    replay['meta'] = dict(replay.get('meta') or {})
    replay['meta']['truncated'] = True
    replay['meta']['truncated_reason'] = 'replay_size_limit'

    # Keep exact keyframes, but compact most action states. This preserves the
    # playable outline of long replays without letting a single long match hold
    # hundreds of full public-state snapshots in SQLite.
    compacted_actions = []
    for index, action in enumerate(actions):
        keep_state = index < 80 or index == len(actions) - 1 or index % 12 == 0
        compact_state = keep_state and index >= 80
        compacted_actions.append(_copy_replay_frame(action, keep_state=keep_state, compact_state=compact_state))
    replay['actions'] = compacted_actions
    raw, compressed = encoded(replay)
    if len(compressed) <= MAX_REPLAY_COMPRESSED_BYTES:
        return raw, compressed, True

    # If the action list itself is huge, retain the beginning and ending around
    # the decisive section. The match summary remains intact in matches.
    if len(compacted_actions) > MAX_REPLAY_STORED_ACTIONS:
        head_count = max(120, MAX_REPLAY_STORED_ACTIONS // 3)
        tail_count = max(120, MAX_REPLAY_STORED_ACTIONS - head_count)
        replay['actions'] = compacted_actions[:head_count] + compacted_actions[-tail_count:]
        replay['meta']['actions_truncated_from'] = len(compacted_actions)
        raw, compressed = encoded(replay)
    if len(compressed) <= MAX_REPLAY_COMPRESSED_BYTES:
        return raw, compressed, True

    replay['keyframes'] = [_copy_replay_frame(frame, keep_state=True, compact_state=True) for frame in keyframes[:20]]
    replay['actions'] = [_copy_replay_frame(action, keep_state=False) for action in replay.get('actions', [])]
    raw, compressed = encoded(replay)
    return raw, compressed, True


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def replay_blob_root():
    configured = str(os.environ.get('GTN_REPLAY_BLOB_DIR') or '').strip()
    if configured:
        return os.path.abspath(configured)
    current_db_path = getattr(db_module, 'DB_PATH', DB_PATH)
    return os.path.join(os.path.dirname(os.path.abspath(current_db_path)), 'replay-blobs')


def _replay_blob_full_path(relative_path):
    relative = str(relative_path or '').strip().replace('\\', '/')
    parts = [part for part in relative.split('/') if part]
    if not parts or any(part in {'.', '..'} for part in parts):
        raise ValueError('invalid_replay_blob_path')
    root = os.path.abspath(replay_blob_root())
    candidate = os.path.abspath(os.path.join(root, *parts))
    try:
        if os.path.commonpath((root, candidate)) != root:
            raise ValueError('invalid_replay_blob_path')
    except ValueError as exc:
        raise ValueError('invalid_replay_blob_path') from exc
    return candidate


def store_replay_blob_external(blob):
    payload = bytes(blob or b'')
    if not payload:
        raise ValueError('empty_replay_blob')
    digest = hashlib.sha256(payload).hexdigest()
    relative_path = f'{digest[:2]}/{digest[2:14]}-{uuid.uuid4().hex}.zlib'
    output_path = _replay_blob_full_path(relative_path)
    os.makedirs(os.path.dirname(output_path), mode=0o700, exist_ok=True)
    temp_path = f'{output_path}.{uuid.uuid4().hex}.tmp'
    try:
        with open(temp_path, 'xb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, output_path)
    except Exception:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise
    return relative_path


def remove_replay_blob_external(relative_path):
    if not relative_path:
        return False
    try:
        os.remove(_replay_blob_full_path(relative_path))
        return True
    except FileNotFoundError:
        return False


def load_replay_blob(row):
    relative_path = _row_get(row, 'replay_blob_path', '')
    if relative_path:
        path = _replay_blob_full_path(relative_path)
        with open(path, 'rb') as handle:
            payload = handle.read()
        expected_size = int(_row_get(row, 'replay_size', 0) or 0)
        if expected_size > 0 and len(payload) != expected_size:
            raise OSError(
                f'replay_blob_size_mismatch expected={expected_size} actual={len(payload)}'
            )
        return payload
    return bytes(_row_get(row, 'replay_blob', b'') or b'')


def _cutoff_iso(retention_days=None):
    days = DEFAULT_RETENTION_DAYS if retention_days is None else int(retention_days)
    return (datetime.now(timezone.utc) - timedelta(days=max(1, days))).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _row_dict(row):
    return dict(row) if row is not None else None


def normalize_replay_prefix(value):
    prefix = str(value or 'R').strip().upper().rstrip('-')
    return 'P' if prefix == 'P' else 'R'


def _requested_replay_prefix(value):
    text = str(value or '').strip().upper()
    if text.startswith(('R-', 'P-')):
        return text[0]
    return None


def normalize_replay_id(value):
    text = str(value or '').strip().upper()
    if text.startswith(('R-', 'P-')):
        text = text[2:]
    if not text.isdigit() or int(text) <= 0:
        raise ValueError('回放 ID 格式无效')
    return int(text)


def format_replay_id(value, prefix='R'):
    return f'{normalize_replay_prefix(prefix)}-{normalize_replay_id(value)}'


def _qualified_replay_columns(alias='r'):
    return ', '.join(f'{alias}.{field}' for field in REPLAY_ITEM_FIELDS)


def _card_defs_snapshot(card_defs):
    from cards import card_trigger_ready_turns

    cards = []
    for card_id in sorted((card_defs or {}).keys()):
        cd = card_defs[card_id]
        cards.append({
            'id': getattr(cd, 'id', card_id),
            'name_en': getattr(cd, 'name_en', ''),
            'name_cn': getattr(cd, 'name_cn', ''),
            'cost_e': getattr(cd, 'cost_e', 0),
            'cost_m': getattr(cd, 'cost_m', 0),
            'card_type': getattr(cd, 'card_type', ''),
            'count': getattr(cd, 'count', 0),
            'quality': getattr(cd, 'quality', ''),
            'description': getattr(cd, 'description', ''),
            'effect_text': getattr(cd, 'effect_text', ''),
            'flags': sorted(list(getattr(cd, 'flags', []) or [])),
            'trigger_cost_e': getattr(cd, 'trigger_cost_e', -1),
            'trigger_ready_turns': card_trigger_ready_turns(cd),
            'trigger_effect_text': getattr(cd, 'trigger_effect_text', ''),
            'response_trigger': getattr(cd, 'response_trigger', ''),
            'effects': getattr(cd, 'effects', []) or [],
            'scripts': getattr(cd, 'scripts', {}) or {},
            'response_title': getattr(cd, 'response_title', ''),
            'response_content': getattr(cd, 'response_content', ''),
            'ui_effect_size': getattr(cd, 'ui_effect_size', ''),
        })
    return {'cards': cards}


def _store_card_snapshot(conn, card_defs, game_version='', git_sha=''):
    if not card_defs:
        return ''
    raw = _json_bytes(_card_defs_snapshot(card_defs))
    digest = _sha256_bytes(raw)
    conn.execute(
        '''
        INSERT OR IGNORE INTO replay_card_def_snapshots (
            sha256, game_version, git_sha, created_at, json_size, json_blob
        )
        VALUES (?, ?, ?, ?, ?, ?)
        ''',
        (digest, game_version or '', git_sha or '', utc_now(), len(raw), raw),
    )
    return digest


def _insert_community_mod_blob(conn, *, digest, public_url='', name='', author='', version='', json_data=None, error=''):
    digest = str(digest or '').strip()
    if not digest:
        return ''
    if json_data is None:
        json_data = {
            'sha256': digest,
            'source': 'community',
            'public_url': public_url or '',
            'name': name or '',
            'captured_as': 'metadata_snapshot',
        }
        if error:
            json_data['snapshot_error'] = str(error)
    raw = _json_bytes(json_data)
    conn.execute(
        '''
        INSERT OR IGNORE INTO replay_mod_blobs (
            sha256, source, public_url, name, author, version, created_at, json_size, json_blob
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''',
        (
            digest,
            'community',
            public_url or '',
            name or '',
            author or '',
            version or '',
            utc_now(),
            len(raw),
            raw,
        ),
    )
    return digest


def _store_community_mod_blobs(conn, summary):
    if (summary or {}).get('mod_source') != 'community':
        return []
    hashes = []
    snapshots = summary.get('community_mod_snapshots')
    if isinstance(snapshots, list) and snapshots:
        for item in snapshots:
            if not isinstance(item, dict):
                continue
            digest = _insert_community_mod_blob(
                conn,
                digest=item.get('sha256'),
                public_url=item.get('public_url') or '',
                name=item.get('name') or '',
                author=item.get('author') or '',
                version=item.get('version') or '',
                json_data=item.get('json') if item.get('json') is not None else None,
                error=item.get('snapshot_error') or '',
            )
            if digest:
                hashes.append(digest)
        if hashes:
            return hashes
    entries = summary.get('community_mods') if isinstance(summary.get('community_mods'), list) else []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        digest = _insert_community_mod_blob(
            conn,
            digest=entry.get('sha256'),
            public_url=entry.get('public_url') or '',
            name=entry.get('name') or '',
            author=entry.get('author') or '',
            version=entry.get('version') or '',
        )
        if digest:
            hashes.append(digest)
    if hashes:
        return hashes
    digest = str(summary.get('mod_hash') or '').strip()
    if not digest:
        return []
    stored = _insert_community_mod_blob(
        conn,
        digest=digest,
        public_url=summary.get('community_mod_url') or '',
        name=summary.get('community_mod_name') or '',
        author=summary.get('community_mod_author') or '',
        version=summary.get('community_mod_version') or '',
    )
    return [stored] if stored else []


def save_replay_snapshot(match_id, summary, *, card_defs=None, game_version='', git_sha=''):
    data = dict(summary or {})
    players = data.get('players') or []
    duration_ms = int((data.get('duration_seconds') or 0) * 1000)
    replay_data = data.get('replay') if isinstance(data.get('replay'), dict) else {}
    keyframes = replay_data.get('keyframes') if isinstance(replay_data.get('keyframes'), list) else []
    actions = replay_data.get('actions') if isinstance(replay_data.get('actions'), list) else []
    if not keyframes:
        keyframes = [
            {
                'i': 0,
                't': 0,
                'phase': 'summary',
                'round': 0,
                'state': {'players': players, 'mode': data.get('mode')},
            }
        ]
    replay = {
        'version': REPLAY_VERSION,
        'meta': {
            'match_id': match_id,
            'replay_prefix': normalize_replay_prefix(data.get('replay_prefix')),
            'mode': data.get('mode'),
            'players': players,
            'player_card_skins': data.get('player_card_skins') or [],
            'winner_name': data.get('winner_name'),
            'winner_index': data.get('winner_index'),
            'round_num': data.get('rounds'),
            'duration_ms': duration_ms,
            'created_at': data.get('ended_at') or utc_now(),
            'result': data.get('result'),
            'mod_source': data.get('mod_source') or 'official',
            'mod_hash': data.get('mod_hash') or '',
            'community_mod_name': data.get('community_mod_name') or '',
            'truncated': bool(replay_data.get('truncated')),
            'max_actions': replay_data.get('max_actions'),
        },
        'rules': {
            'game_version': game_version or '',
            'git_sha': git_sha or '',
        },
        'keyframes': keyframes,
        'actions': actions,
    }
    raw, compressed, storage_truncated = _encode_replay_for_storage(replay)
    digest = _sha256_bytes(raw)
    if storage_truncated:
        replay = json.loads(raw.decode('utf-8'))
    created_at = data.get('ended_at') or utc_now()
    external_path = ''
    database_blob = compressed
    if REPLAY_EXTERNAL_BLOBS_ENABLED:
        try:
            external_path = store_replay_blob_external(compressed)
            database_blob = b''
        except OSError as exc:
            print(f'[replay_storage] external write failed; using SQLite: {exc}', flush=True)
    try:
        with get_db_connection() as conn:
            card_hash = _store_card_snapshot(conn, card_defs, game_version=game_version, git_sha=git_sha)
            mod_hashes = _store_community_mod_blobs(conn, data)
            # Regular and Phelren replays intentionally share this AUTOINCREMENT key.
            cur = conn.execute(
                '''
                INSERT INTO match_replays (
                    match_id, created_at, mode, player_names_json, winner_name, winner_index,
                    round_num, duration_ms, replay_version, replay_sha256, replay_size, replay_blob,
                    replay_blob_path, mod_source, mod_hash, community_mod_name, replay_prefix
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    match_id,
                    created_at,
                    data.get('mode'),
                    json.dumps(players, ensure_ascii=False),
                    data.get('winner_name'),
                    data.get('winner_index'),
                    data.get('rounds'),
                    duration_ms,
                    REPLAY_VERSION,
                    digest,
                    len(compressed),
                    database_blob,
                    external_path or None,
                    data.get('mod_source') or 'official',
                    data.get('mod_hash') or '',
                    data.get('community_mod_name') or '',
                    normalize_replay_prefix(data.get('replay_prefix')),
                ),
            )
            replay_id = cur.lastrowid
            deps = []
            if card_hash:
                deps.append(('card_defs', card_hash))
            for mod_hash in mod_hashes:
                deps.append(('community_mod', mod_hash))
            for dep_type, dep_hash in deps:
                conn.execute(
                    'INSERT INTO replay_dependencies (replay_id, dep_type, dep_hash, created_at) VALUES (?, ?, ?, ?)',
                    (replay_id, dep_type, dep_hash, created_at),
                )
            conn.commit()
            return replay_id
    except Exception:
        if external_path:
            try:
                remove_replay_blob_external(external_path)
            except OSError:
                pass
        raise


def _db_file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def storage_summary(retention_days=None):
    days = DEFAULT_RETENTION_DAYS if retention_days is None else int(retention_days)
    cutoff = _cutoff_iso(days)
    current_db_path = getattr(db_module, 'DB_PATH', DB_PATH)
    db_bytes = _db_file_size(current_db_path)
    wal_bytes = _db_file_size(f'{current_db_path}-wal')
    shm_bytes = _db_file_size(f'{current_db_path}-shm')
    with get_db_connection() as conn:
        replay = conn.execute(
            '''
            SELECT COUNT(*) AS count, COALESCE(SUM(replay_size), 0) AS bytes,
                   MIN(created_at) AS oldest_created_at, MAX(created_at) AS newest_created_at,
                   SUM(CASE WHEN COALESCE(replay_blob_path, '') <> '' THEN 1 ELSE 0 END)
                       AS external_count
            FROM match_replays
            '''
        ).fetchone()
        old = conn.execute(
            'SELECT COUNT(*) AS count, COALESCE(SUM(replay_size), 0) AS bytes FROM match_replays WHERE created_at < ?',
            (cutoff,),
        ).fetchone()
        holds = conn.execute(
            '''
            SELECT COUNT(*) AS count
            FROM replay_holds
            WHERE expires_at IS NULL OR expires_at > ?
            ''',
            (utc_now(),),
        ).fetchone()
        mods = conn.execute(
            '''
            SELECT COUNT(*) AS count, COALESCE(SUM(json_size), 0) AS bytes
            FROM replay_mod_blobs
            '''
        ).fetchone()
        orphan_mods = conn.execute(
            '''
            SELECT COUNT(*) AS count, COALESCE(SUM(json_size), 0) AS bytes
            FROM replay_mod_blobs b
            WHERE NOT EXISTS (
                SELECT 1 FROM replay_dependencies d
                WHERE d.dep_type = 'community_mod' AND d.dep_hash = b.sha256
            )
            '''
        ).fetchone()
        cards = conn.execute(
            'SELECT COUNT(*) AS count, COALESCE(SUM(json_size), 0) AS bytes FROM replay_card_def_snapshots'
        ).fetchone()
        orphan_cards = conn.execute(
            '''
            SELECT COUNT(*) AS count, COALESCE(SUM(json_size), 0) AS bytes
            FROM replay_card_def_snapshots b
            WHERE NOT EXISTS (
                SELECT 1 FROM replay_dependencies d
                WHERE d.dep_type = 'card_defs' AND d.dep_hash = b.sha256
            )
            '''
        ).fetchone()
    return {
        'db': {
            'path': current_db_path,
            'db_file_bytes': db_bytes,
            'wal_file_bytes': wal_bytes,
            'shm_file_bytes': shm_bytes,
            'total_file_bytes': db_bytes + wal_bytes + shm_bytes,
        },
        'replays': {
            'count': replay['count'],
            'bytes': replay['bytes'],
            'old_count': old['count'],
            'old_bytes': old['bytes'],
            'retention_days': days,
            'oldest_created_at': replay['oldest_created_at'],
            'newest_created_at': replay['newest_created_at'],
            'held_count': int(holds['count'] or 0),
            'external_count': int(replay['external_count'] or 0),
            'external_root': replay_blob_root(),
        },
        'mod_blobs': {
            'community_count': mods['count'],
            'community_bytes': mods['bytes'],
            'orphan_count': orphan_mods['count'],
            'orphan_bytes': orphan_mods['bytes'],
        },
        'card_snapshots': {
            'count': cards['count'],
            'bytes': cards['bytes'],
            'orphan_count': orphan_cards['count'],
            'orphan_bytes': orphan_cards['bytes'],
        },
    }


def cleanup_orphan_replay_blobs(dry_run=False):
    with get_db_connection() as conn:
        orphan_mods = conn.execute(
            '''
            SELECT sha256, json_size FROM replay_mod_blobs b
            WHERE NOT EXISTS (
                SELECT 1 FROM replay_dependencies d
                WHERE d.dep_type = 'community_mod' AND d.dep_hash = b.sha256
            )
            '''
        ).fetchall()
        orphan_cards = conn.execute(
            '''
            SELECT sha256, json_size FROM replay_card_def_snapshots b
            WHERE NOT EXISTS (
                SELECT 1 FROM replay_dependencies d
                WHERE d.dep_type = 'card_defs' AND d.dep_hash = b.sha256
            )
            '''
        ).fetchall()
        result = {
            'deleted_mod_blobs': len(orphan_mods),
            'deleted_mod_blob_bytes': sum(int(row['json_size'] or 0) for row in orphan_mods),
            'deleted_card_snapshots': len(orphan_cards),
            'deleted_card_snapshot_bytes': sum(int(row['json_size'] or 0) for row in orphan_cards),
        }
        if not dry_run:
            conn.executemany('DELETE FROM replay_mod_blobs WHERE sha256 = ?', [(row['sha256'],) for row in orphan_mods])
            conn.executemany('DELETE FROM replay_card_def_snapshots WHERE sha256 = ?', [(row['sha256'],) for row in orphan_cards])
            conn.commit()
        return result


def _orphan_blob_preview_after_replay_delete(conn, replay_ids):
    ids = [int(value) for value in replay_ids]
    if ids:
        placeholders = ','.join('?' for _ in ids)
        mod_sql = f'''
            SELECT sha256, json_size FROM replay_mod_blobs b
            WHERE NOT EXISTS (
                SELECT 1 FROM replay_dependencies d
                WHERE d.dep_type = 'community_mod'
                  AND d.dep_hash = b.sha256
                  AND d.replay_id NOT IN ({placeholders})
            )
        '''
        card_sql = f'''
            SELECT sha256, json_size FROM replay_card_def_snapshots b
            WHERE NOT EXISTS (
                SELECT 1 FROM replay_dependencies d
                WHERE d.dep_type = 'card_defs'
                  AND d.dep_hash = b.sha256
                  AND d.replay_id NOT IN ({placeholders})
            )
        '''
        orphan_mods = conn.execute(mod_sql, ids).fetchall()
        orphan_cards = conn.execute(card_sql, ids).fetchall()
    else:
        orphan_mods = conn.execute(
            '''
            SELECT sha256, json_size FROM replay_mod_blobs b
            WHERE NOT EXISTS (
                SELECT 1 FROM replay_dependencies d
                WHERE d.dep_type = 'community_mod' AND d.dep_hash = b.sha256
            )
            '''
        ).fetchall()
        orphan_cards = conn.execute(
            '''
            SELECT sha256, json_size FROM replay_card_def_snapshots b
            WHERE NOT EXISTS (
                SELECT 1 FROM replay_dependencies d
                WHERE d.dep_type = 'card_defs' AND d.dep_hash = b.sha256
            )
            '''
        ).fetchall()
    return {
        'deleted_mod_blobs': len(orphan_mods),
        'deleted_mod_blob_bytes': sum(int(row['json_size'] or 0) for row in orphan_mods),
        'deleted_card_snapshots': len(orphan_cards),
        'deleted_card_snapshot_bytes': sum(int(row['json_size'] or 0) for row in orphan_cards),
    }


def cleanup_old_replays(retention_days=None, dry_run=False):
    cutoff = _cutoff_iso(retention_days)
    now = utc_now()
    with get_db_connection() as conn:
        protected_count = conn.execute(
            '''
            SELECT COUNT(*) AS count
            FROM match_replays r
            WHERE r.created_at < ?
              AND EXISTS (
                  SELECT 1 FROM replay_holds h
                  WHERE h.replay_id = r.id
                    AND (h.expires_at IS NULL OR h.expires_at > ?)
              )
            ''',
            (cutoff, now),
        ).fetchone()['count']
        rows = conn.execute(
            '''
            SELECT r.id, r.replay_size, r.replay_blob_path
            FROM match_replays r
            WHERE r.created_at < ?
              AND NOT EXISTS (
                  SELECT 1 FROM replay_holds h
                  WHERE h.replay_id = r.id
                    AND (h.expires_at IS NULL OR h.expires_at > ?)
              )
            ''',
            (cutoff, now),
        ).fetchall()
        replay_ids = [row['id'] for row in rows]
        result = {
            'deleted_replays': len(rows),
            'deleted_replay_bytes': sum(int(row['replay_size'] or 0) for row in rows),
            'protected_replays': int(protected_count or 0),
            'deleted_mod_blobs': 0,
            'deleted_mod_blob_bytes': 0,
            'deleted_card_snapshots': 0,
            'deleted_card_snapshot_bytes': 0,
            'deleted_external_files': 0,
            'external_file_delete_errors': 0,
            'cutoff': cutoff,
        }
        if dry_run:
            result.update(_orphan_blob_preview_after_replay_delete(conn, replay_ids))
            return result
        else:
            conn.execute('DELETE FROM replay_holds WHERE expires_at IS NOT NULL AND expires_at <= ?', (now,))
            ids = [(replay_id,) for replay_id in replay_ids]
            conn.executemany('DELETE FROM replay_dependencies WHERE replay_id = ?', ids)
            conn.executemany('DELETE FROM match_replays WHERE id = ?', ids)
            conn.commit()
    for row in rows:
        external_path = row['replay_blob_path']
        if not external_path:
            continue
        try:
            if remove_replay_blob_external(external_path):
                result['deleted_external_files'] += 1
        except (OSError, ValueError):
            result['external_file_delete_errors'] += 1
    orphan = cleanup_orphan_replay_blobs(dry_run=dry_run)
    result.update(orphan)
    return result


def checkpoint_db():
    with get_db_connection() as conn:
        rows = conn.execute('PRAGMA wal_checkpoint(TRUNCATE);').fetchall()
        return {'checkpoint': [tuple(row) for row in rows]}


def vacuum_db():
    with get_db_connection() as conn:
        conn.execute('VACUUM;')
    return {'vacuum': True}


def list_replays(
    limit=50,
    offset=0,
    mode='',
    player='',
    mod_source='',
    retention_days=None,
    player_user_id=None,
    replay_ref='',
):
    safe_limit = max(1, min(int(limit or 50), 100))
    safe_offset = max(0, int(offset or 0))
    cutoff = _cutoff_iso(retention_days)
    where = ['created_at >= ?']
    params = [cutoff]
    if mode:
        where.append('mode = ?')
        params.append(str(mode))
    if player:
        where.append('player_names_json LIKE ?')
        params.append(f'%{str(player).strip()}%')
    if player_user_id not in (None, ''):
        try:
            safe_user_id = int(player_user_id)
        except (TypeError, ValueError):
            safe_user_id = 0
        if safe_user_id > 0:
            user_match_ids_json = _user_match_ids_json_cached(safe_user_id)
            if user_match_ids_json is None:
                return {
                    'items': [],
                    'next_offset': safe_offset,
                    'has_more': False,
                    'limit': safe_limit,
                    'offset': safe_offset,
                }
            where.append(
                'match_id IN (SELECT CAST(value AS INTEGER) FROM json_each(?))'
            )
            params.append(user_match_ids_json)
    if mod_source:
        where.append('COALESCE(mod_source, ?) = ?')
        params.extend(['official', str(mod_source)])
    requested_replay_prefix = ''
    replay_id_filter = None
    if str(replay_ref or '').strip():
        requested_replay_prefix = _requested_replay_prefix(replay_ref)
        replay_id_filter = normalize_replay_id(replay_ref)
        where.append('id = ?')
        params.append(replay_id_filter)
    where_sql = ' AND '.join(where)
    with get_db_connection() as conn:
        rows = conn.execute(
            f'''
            SELECT {REPLAY_ITEM_COLUMNS} FROM match_replays
            WHERE {where_sql}
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
            ''',
            params + [safe_limit + 1, safe_offset],
        ).fetchall()
    items = [_replay_row_to_item(row) for row in rows[:safe_limit]]
    if requested_replay_prefix:
        items = [
            item for item in items
            if item.get('replay_prefix') == requested_replay_prefix
        ]
    return {
        'items': items,
        'next_offset': safe_offset + len(items),
        'has_more': len(rows) > safe_limit,
        'limit': safe_limit,
        'offset': safe_offset,
    }


def _decode_replay_blob(blob, max_compressed_bytes=None, max_decoded_bytes=None):
    raw = bytes(blob or b'')
    if not raw:
        return {}
    if max_compressed_bytes is not None and len(raw) > max(1, int(max_compressed_bytes)):
        raise ValueError('compressed_too_large')
    try:
        if max_decoded_bytes is None:
            raw = zlib.decompress(raw)
        else:
            decoded_limit = max(1, int(max_decoded_bytes))
            decoder = zlib.decompressobj()
            decoded = decoder.decompress(raw, decoded_limit + 1)
            if len(decoded) > decoded_limit or decoder.unconsumed_tail:
                raise ValueError('decoded_too_large')
            remaining = decoded_limit + 1 - len(decoded)
            if remaining > 0:
                decoded += decoder.flush(remaining)
            if len(decoded) > decoded_limit:
                raise ValueError('decoded_too_large')
            raw = decoded
    except zlib.error:
        pass
    if max_decoded_bytes is not None and len(raw) > max(1, int(max_decoded_bytes)):
        raise ValueError('decoded_too_large')
    return json.loads(raw.decode('utf-8'))


_CARD_PLAY_COUNTER_FIELDS = {
    'achievement_total_card_plays',
    'cards_played_this_turn',
    'player_id',
    'your_id',
    'round_num',
    'game_over',
    'compact',
}
_CARD_PLAY_COUNTER_MISSING = object()


def _project_card_play_counter_value(value, field_name=''):
    """Keep only the tiny state projection needed by historical card-play recovery."""
    if field_name in _CARD_PLAY_COUNTER_FIELDS:
        return value
    if isinstance(value, dict):
        projected = {}
        for key, child in value.items():
            child_value = _project_card_play_counter_value(child, str(key))
            if child_value is not _CARD_PLAY_COUNTER_MISSING:
                projected[key] = child_value
        return projected if projected else _CARD_PLAY_COUNTER_MISSING
    if isinstance(value, list):
        projected_items = []
        found = False
        for child in value:
            child_value = _project_card_play_counter_value(child)
            if child_value is _CARD_PLAY_COUNTER_MISSING:
                projected_items.append(None)
            else:
                projected_items.append(child_value)
                found = True
        return projected_items if found else _CARD_PLAY_COUNTER_MISSING
    return _CARD_PLAY_COUNTER_MISSING


def _project_card_play_counter_patch(patch, field_name=''):
    if not isinstance(patch, dict):
        return _CARD_PLAY_COUNTER_MISSING
    if field_name in _CARD_PLAY_COUNTER_FIELDS:
        return patch
    if '$set' in patch:
        projected = _project_card_play_counter_value(patch.get('$set'), field_name)
        if projected is _CARD_PLAY_COUNTER_MISSING:
            return _CARD_PLAY_COUNTER_MISSING
        return {'$set': projected}
    if '$list' in patch:
        spec = patch.get('$list') if isinstance(patch.get('$list'), dict) else {}
        items = spec.get('items') if isinstance(spec.get('items'), list) else []
        projected_items = []
        found = False
        for item in items:
            projected = _project_card_play_counter_value(item)
            if projected is _CARD_PLAY_COUNTER_MISSING:
                projected_items.append(None)
            else:
                projected_items.append(projected)
                found = True
        if not found:
            return _CARD_PLAY_COUNTER_MISSING
        return {'$list': {'start': spec.get('start', 0), 'items': projected_items}}
    if '$items' in patch:
        changes = patch.get('$items') if isinstance(patch.get('$items'), dict) else {}
        projected_changes = {}
        for index, child in changes.items():
            projected = _project_card_play_counter_patch(child)
            if projected is not _CARD_PLAY_COUNTER_MISSING:
                projected_changes[index] = projected
        if not projected_changes:
            return _CARD_PLAY_COUNTER_MISSING
        return {'$items': projected_changes}
    if '$dict' in patch:
        changes = patch.get('$dict') if isinstance(patch.get('$dict'), dict) else {}
        projected_changes = {}
        for key, child in changes.items():
            projected = _project_card_play_counter_patch(child, str(key))
            if projected is not _CARD_PLAY_COUNTER_MISSING:
                projected_changes[key] = projected
        projected_remove = [
            key for key in (patch.get('$remove') or [])
            if str(key) in _CARD_PLAY_COUNTER_FIELDS
        ]
        if not projected_changes and not projected_remove:
            return _CARD_PLAY_COUNTER_MISSING
        projected_patch = {'$dict': projected_changes}
        if projected_remove:
            projected_patch['$remove'] = projected_remove
        return projected_patch
    return _CARD_PLAY_COUNTER_MISSING


def _project_card_play_counter_frame(frame_state):
    if not isinstance(frame_state, dict) or not frame_state:
        return {}
    if frame_state.get('delta') is True:
        patch = _project_card_play_counter_patch(frame_state.get('patch') or {})
        if patch is _CARD_PLAY_COUNTER_MISSING:
            patch = {'$dict': {}}
        return {'delta': True, 'patch': patch}
    projected = _project_card_play_counter_value(frame_state)
    if projected is _CARD_PLAY_COUNTER_MISSING or not isinstance(projected, dict):
        return {}
    if frame_state.get('compact'):
        projected['compact'] = True
    return projected


def _replay_private_card_play_counters(state):
    counters = {}
    cumulative = {}

    def collect(player, fallback_index=None):
        if not isinstance(player, dict):
            return
        try:
            player_index = int(player.get('player_id', fallback_index))
        except (TypeError, ValueError):
            return
        if player_index < 0:
            return
        played = player.get('cards_played_this_turn')
        if isinstance(played, dict):
            total = 0
            for value in played.values():
                try:
                    total += max(0, int(value or 0))
                except (TypeError, ValueError):
                    continue
            counters[player_index] = total
        if 'achievement_total_card_plays' in player:
            try:
                cumulative[player_index] = max(0, int(player.get('achievement_total_card_plays') or 0))
            except (TypeError, ValueError):
                pass

    def collect_view(view, fallback_index=None):
        if not isinstance(view, dict):
            return
        players = view.get('spectate_players')
        if isinstance(players, list):
            for index, player in enumerate(players):
                collect(player, index)
        collect(view.get('you'), view.get('your_id', fallback_index))

    collect_view(state)
    perspectives = state.get('perspectives') if isinstance(state, dict) else None
    if isinstance(perspectives, list):
        for index, perspective in enumerate(perspectives):
            collect_view(perspective, index)
    return counters, cumulative


def recover_cards_played_from_replay_blob(
    blob,
    player_count=0,
    max_compressed_bytes=CARDS_PLAYED_RECOVERY_MAX_COMPRESSED_BYTES,
    max_decoded_bytes=CARDS_PLAYED_RECOVERY_MAX_DECODED_BYTES,
):
    """Recover per-player card uses from a stored replay without expanding its full timeline."""
    try:
        replay = _decode_replay_blob(
            blob,
            max_compressed_bytes=max_compressed_bytes,
            max_decoded_bytes=max_decoded_bytes,
        )
    except Exception as exc:
        return {'exact': False, 'counts': [], 'source': 'unrecoverable', 'reason': f'decode:{exc}'}
    if not isinstance(replay, dict):
        return {'exact': False, 'counts': [], 'source': 'unrecoverable', 'reason': 'invalid_replay'}

    meta = replay.get('meta') if isinstance(replay.get('meta'), dict) else {}
    try:
        expected_players = max(0, int(player_count or 0))
    except (TypeError, ValueError):
        expected_players = 0
    if expected_players <= 0:
        players = meta.get('players') if isinstance(meta.get('players'), list) else []
        expected_players = len(players)
    if expected_players <= 0:
        return {'exact': False, 'counts': [], 'source': 'unrecoverable', 'reason': 'no_players'}

    refs = _build_timeline_index(replay)
    keyframes = replay.get('keyframes') if isinstance(replay.get('keyframes'), list) else []
    actions = replay.get('actions') if isinstance(replay.get('actions'), list) else []

    # Most recent replays persist final cumulative counters in the game-over
    # frame. Reading that frame first avoids replaying hundreds of state deltas.
    if not bool(meta.get('truncated')):
        for ref in reversed(refs):
            kind = ref.get('kind')
            source_index = _safe_int(ref.get('source_index'), -1)
            source = None
            if kind == 'frame' and 0 <= source_index < len(keyframes):
                source = keyframes[source_index]
            elif kind == 'action' and 0 <= source_index < len(actions):
                source = actions[source_index]
            if not isinstance(source, dict):
                continue
            frame_state = source.get('state')
            if not isinstance(frame_state, dict) or frame_state.get('delta') is True:
                continue
            action_type = str(source.get('type') or '') if kind == 'action' else ''
            if action_type != 'game_over' and not bool(frame_state.get('game_over')):
                continue
            _counters, cumulative = _replay_private_card_play_counters(frame_state)
            if all(index in cumulative for index in range(expected_players)):
                return {
                    'exact': True,
                    'counts': [cumulative[index] for index in range(expected_players)],
                    'source': 'replay_total',
                    'reason': '',
                }

    materialized_state = {}
    round_counters = {}
    response_counts = [0] * expected_players
    final_cumulative = None
    saw_game_over = False
    saw_private_counters = False
    incomplete_private_state = bool(meta.get('truncated'))

    for ref in refs:
        kind = ref.get('kind')
        if kind == 'setup':
            continue
        source = None
        if kind == 'frame':
            source_index = _safe_int(ref.get('source_index'), -1)
            if 0 <= source_index < len(keyframes):
                source = keyframes[source_index]
        elif kind == 'action':
            source_index = _safe_int(ref.get('source_index'), -1)
            if 0 <= source_index < len(actions):
                source = actions[source_index]
        if not isinstance(source, dict):
            continue

        frame_state = source.get('state')
        if isinstance(frame_state, dict) and frame_state:
            if frame_state.get('truncated'):
                incomplete_private_state = True
            counter_frame = _project_card_play_counter_frame(frame_state)
            source['state'] = counter_frame
            materialized_state = _merge_replay_frame_state(materialized_state, counter_frame)
            counters, cumulative = _replay_private_card_play_counters(materialized_state)
            try:
                round_num = int(materialized_state.get('round_num', source.get('round', 0)) or 0)
            except (TypeError, ValueError):
                round_num = 0
            if round_num > 0 and counters:
                saw_private_counters = True
                round_values = round_counters.setdefault(round_num, {})
                for player_index, counter in counters.items():
                    round_values[player_index] = max(
                        max(0, int(round_values.get(player_index, 0) or 0)),
                        max(0, int(counter or 0)),
                    )

            action_type = str(source.get('type') or '') if kind == 'action' else ''
            is_game_over = action_type == 'game_over' or bool(materialized_state.get('game_over'))
            if is_game_over:
                saw_game_over = True
                if all(index in cumulative for index in range(expected_players)):
                    final_cumulative = [cumulative[index] for index in range(expected_players)]

        if kind != 'action':
            continue
        action_type = str(source.get('type') or '')
        if action_type == 'game_over':
            saw_game_over = True
        if action_type != 'response':
            continue
        payload = source.get('payload') if isinstance(source.get('payload'), dict) else {}
        card_instance_id = payload.get('card_instance_id')
        if card_instance_id in (None, '', 0, '0'):
            continue
        actor = _safe_int(source.get('actor'), -1)
        if 0 <= actor < expected_players:
            response_counts[actor] += 1

    if final_cumulative is not None and not bool(meta.get('truncated')):
        return {
            'exact': True,
            'counts': final_cumulative,
            'source': 'replay_total',
            'reason': '',
        }

    complete_rounds = bool(round_counters) and all(
        all(index in counters for index in range(expected_players))
        for counters in round_counters.values()
    )
    if saw_game_over and saw_private_counters and complete_rounds and not incomplete_private_state:
        counts = [0] * expected_players
        for counters in round_counters.values():
            for index in range(expected_players):
                counts[index] += max(0, int(counters.get(index, 0) or 0))
        for index, count in enumerate(response_counts):
            counts[index] += count
        return {
            'exact': True,
            'counts': counts,
            'source': 'replay_state',
            'reason': '',
        }

    reasons = []
    if not saw_game_over:
        reasons.append('no_game_over')
    if not saw_private_counters:
        reasons.append('no_private_counters')
    if incomplete_private_state:
        reasons.append('truncated')
    if round_counters and not complete_rounds:
        reasons.append('incomplete_players')
    return {
        'exact': False,
        'counts': [],
        'source': 'unrecoverable',
        'reason': ','.join(reasons) or 'incomplete_replay',
    }


def _row_get(row, key, default=None):
    try:
        if key in row.keys():
            return row[key]
    except Exception:
        pass
    return default


def _replay_row_to_item(row):
    players = []
    try:
        players = json.loads(row['player_names_json'] or '[]')
    except Exception:
        players = []
    meta = {}
    if (
        (_row_get(row, 'mod_source') is None or _row_get(row, 'community_mod_name') is None or _row_get(row, 'mod_hash') is None)
        and _row_get(row, 'replay_blob') is not None
    ):
        try:
            meta = _decode_replay_blob(row['replay_blob']).get('meta', {})
        except Exception:
            meta = {}
    replay_prefix = normalize_replay_prefix(_row_get(row, 'replay_prefix') or meta.get('replay_prefix'))
    replay_id = int(row['id'])
    return {
        'id': replay_id,
        'replay_prefix': replay_prefix,
        'replay_ref': format_replay_id(replay_id, replay_prefix),
        'match_id': row['match_id'],
        'created_at': row['created_at'],
        'mode': row['mode'],
        'players': players,
        'winner_name': row['winner_name'],
        'winner_index': row['winner_index'],
        'round_num': row['round_num'],
        'duration_ms': row['duration_ms'],
        'replay_size': row['replay_size'],
        'mod_source': _row_get(row, 'mod_source') or meta.get('mod_source') or 'official',
        'community_mod_name': _row_get(row, 'community_mod_name') or meta.get('community_mod_name') or None,
        'mod_hash': _row_get(row, 'mod_hash') or meta.get('mod_hash') or '',
    }


def get_replay(replay_id):
    requested_prefix = _requested_replay_prefix(replay_id)
    replay_id = normalize_replay_id(replay_id)
    with get_db_connection() as conn:
        row = conn.execute(f'SELECT {REPLAY_ITEM_COLUMNS} FROM match_replays WHERE id = ?', (replay_id,)).fetchone()
    if row is None:
        return None
    item = _replay_row_to_item(row)
    if requested_prefix and item['replay_prefix'] != requested_prefix:
        return None
    return item


def build_replay_download_package(replay_id):
    """Return the stored replay blob in a lightweight, versioned envelope.

    The replay blob stays zlib-compressed exactly as stored in SQLite. This
    keeps download requests cheap and leaves timeline reconstruction to the
    local exporter.
    """
    replay_id = normalize_replay_id(replay_id)
    with get_db_connection() as conn:
        row = conn.execute(
            '''
            SELECT id, match_id, created_at, mode, player_names_json,
                   replay_version, replay_sha256, replay_size, replay_blob,
                   replay_blob_path, replay_prefix
            FROM match_replays WHERE id = ?
            ''',
            (replay_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        players = json.loads(row['player_names_json'] or '[]')
    except Exception:
        players = []
    blob = load_replay_blob(row)
    header = {
        'format': 'gtn-replay',
        'format_version': 1,
        'encoding': 'zlib-json',
        'replay_id': int(row['id']),
        'replay_prefix': normalize_replay_prefix(_row_get(row, 'replay_prefix')),
        'replay_ref': format_replay_id(row['id'], _row_get(row, 'replay_prefix')),
        'match_id': row['match_id'],
        'created_at': row['created_at'],
        'mode': row['mode'],
        'players': players,
        'replay_version': row['replay_version'],
        'replay_sha256': row['replay_sha256'],
        'replay_size': len(blob),
    }
    header_raw = json.dumps(header, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    payload = REPLAY_DOWNLOAD_MAGIC + struct.pack('>I', len(header_raw)) + header_raw + blob
    return {
        'replay_id': replay_id,
        'filename': f'GTN-{format_replay_id(replay_id, _row_get(row, "replay_prefix"))}.gtnreplay',
        'payload': payload,
        'sha256': row['replay_sha256'],
    }


def _replay_row_visible_to_user(row: sqlite3.Row, user_id: int, username: str) -> bool:
    try:
        player_ids = json.loads(row['player_ids_json'] or '[]')
    except Exception:
        player_ids = []
    has_account_ids = False
    for value in player_ids if isinstance(player_ids, list) else []:
        try:
            stored_user_id = int(value)
            if stored_user_id <= 0:
                continue
            has_account_ids = True
            if stored_user_id == user_id:
                return True
        except (TypeError, ValueError):
            continue
    if has_account_ids:
        return False
    expected_name = str(username or '').strip().casefold()
    if not expected_name:
        return False
    return any(str(name or '').strip().casefold() == expected_name for name in _replay_row_to_item(row).get('players', []))


def recent_replay_prefixes(
    conn: sqlite3.Connection, replay_ids: list[int], cutoff: str,
) -> dict[int, str | None]:
    """Read chat reference metadata without opening or decoding replay payloads."""
    placeholders = ','.join('?' for _ in replay_ids)
    return dict(conn.execute(
        f'SELECT id, replay_prefix FROM match_replays WHERE id IN ({placeholders}) AND created_at > ?',
        (*replay_ids, cutoff),
    ))


def replay_ids_visible_to_user(
    replay_ids: list[int], user_id: int | str, username: str = '',
) -> set[int]:
    """Verify a page of replay IDs against the current match rows."""
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return set()
    if not replay_ids:
        return set()
    placeholders = ','.join('?' for _ in replay_ids)
    with get_db_connection() as conn:
        rows = conn.execute(
            f'''
            SELECT {_qualified_replay_columns('r')}, m.player_ids_json
            FROM match_replays r
            LEFT JOIN matches m ON m.id = r.match_id
            WHERE r.id IN ({placeholders})
            ''',
            replay_ids,
        ).fetchall()
    return {row['id'] for row in rows if _replay_row_visible_to_user(row, user_id, username)}


def replay_visible_to_user(replay_id, user_id, username=''):
    return bool(replay_ids_visible_to_user([normalize_replay_id(replay_id)], user_id, username))


def replay_hold_info(replay_id):
    replay_id = normalize_replay_id(replay_id)
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM replay_holds WHERE replay_id = ?', (replay_id,)).fetchone()
    return _row_dict(row)


def hold_replay(replay_id, days=180, reason='', created_by='adminconsole'):
    replay_id = normalize_replay_id(replay_id)
    if days is None:
        expires_at = None
    else:
        safe_days = max(1, min(int(days), 3650))
        expires_at = (
            datetime.now(timezone.utc) + timedelta(days=safe_days)
        ).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    now = utc_now()
    with get_db_connection() as conn:
        exists = conn.execute('SELECT 1 FROM match_replays WHERE id = ?', (replay_id,)).fetchone()
        if exists is None:
            return None
        conn.execute(
            '''
            INSERT INTO replay_holds (replay_id, reason, created_by, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(replay_id) DO UPDATE SET
                reason = excluded.reason,
                created_by = excluded.created_by,
                created_at = excluded.created_at,
                expires_at = excluded.expires_at
            ''',
            (replay_id, str(reason or '')[:300], str(created_by or '')[:80], now, expires_at),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM replay_holds WHERE replay_id = ?', (replay_id,)).fetchone()
    return _row_dict(row)


def release_replay_hold(replay_id):
    replay_id = normalize_replay_id(replay_id)
    with get_db_connection() as conn:
        cur = conn.execute('DELETE FROM replay_holds WHERE replay_id = ?', (replay_id,))
        conn.commit()
        return int(cur.rowcount or 0) > 0


def get_replay_admin_detail(replay_id):
    replay_id = normalize_replay_id(replay_id)
    item = get_replay(replay_id)
    if not item:
        return None
    with get_db_connection() as conn:
        match = conn.execute(
            '''
            SELECT player_ids_json, result, summary_json
            FROM matches WHERE id = ?
            ''',
            (item.get('match_id'),),
        ).fetchone()
        hold = conn.execute('SELECT * FROM replay_holds WHERE replay_id = ?', (replay_id,)).fetchone()
    try:
        item['player_ids'] = json.loads(match['player_ids_json'] or '[]') if match is not None else []
    except Exception:
        item['player_ids'] = []
    item['result'] = match['result'] if match is not None else ''
    item['hold'] = _row_dict(hold)
    return item


def export_replay_json_file(replay_id, output_dir):
    replay_id = normalize_replay_id(replay_id)
    with get_db_connection() as conn:
        row = conn.execute(
            '''
            SELECT replay_blob, replay_blob_path, replay_size, replay_sha256, replay_prefix
            FROM match_replays WHERE id = ?
            ''',
            (replay_id,),
        ).fetchone()
    if row is None:
        return None
    replay = _decode_replay_blob(load_replay_blob(row))
    os.makedirs(output_dir, exist_ok=True)
    replay_ref = format_replay_id(replay_id, _row_get(row, 'replay_prefix'))
    output_path = os.path.abspath(os.path.join(output_dir, f'replay-{replay_ref}.json'))
    temp_path = f'{output_path}.tmp'
    with open(temp_path, 'w', encoding='utf-8', newline='\n') as handle:
        json.dump(replay, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    os.replace(temp_path, output_path)
    return {
        'replay_id': replay_id,
        'replay_ref': replay_ref,
        'path': output_path,
        'bytes': os.path.getsize(output_path),
        'sha256': row['replay_sha256'],
    }


def _timeline_cache_store(replay_id, replay_sha, replay, **extra):
    cached = _TIMELINE_CACHE.get(replay_id)
    if cached and cached.get('sha') == replay_sha:
        cached.update(extra)
    else:
        cached = {'sha': replay_sha, 'replay': replay}
        cached.update(extra)
        _TIMELINE_CACHE[replay_id] = cached
    _TIMELINE_CACHE.move_to_end(replay_id)
    while len(_TIMELINE_CACHE) > _TIMELINE_CACHE_MAX:
        _TIMELINE_CACHE.popitem(last=False)
    return cached


def _timeline_cache_get(row, candidate, *, indexed):
    replay_id = int(row['id'])
    replay_sha = str(row['replay_sha256'] or '')
    cached = _TIMELINE_CACHE.get(replay_id)
    if cached and cached['sha'] == replay_sha:
        try:
            _TIMELINE_CACHE.move_to_end(replay_id)
        except KeyError:
            pass  # Another request evicted the entry after we retained it.
    elif candidate and candidate['sha'] == replay_sha:
        # The SELECT may have omitted the blob using this retained entry.
        cached = candidate
    else:
        replay = _decode_replay_blob(load_replay_blob(row))
        if indexed:
            return _timeline_cache_store(
                replay_id, replay_sha, replay,
                timeline_index=_build_timeline_index(replay), timeline_cursor=PrefixCursor(),
            )
        return _timeline_cache_store(replay_id, replay_sha, replay, timeline=_build_timeline_from_replay(replay))
    if not indexed and 'timeline' not in cached:
        cached['timeline'] = _build_timeline_from_replay(cached['replay'])
    return cached


def replay_timeline(replay_id, offset=None, limit=None, *, connection: sqlite3.Connection | None = None):
    replay_id = normalize_replay_id(replay_id)
    candidate = _TIMELINE_CACHE.get(replay_id)
    cached_sha = candidate['sha'] if candidate is not None else None
    with (get_db_connection() if connection is None else connection) as conn:
        row = conn.execute(
            '''SELECT id, replay_sha256, replay_prefix, duration_ms, replay_blob_path, replay_size,
                      CASE WHEN replay_sha256 = ? AND typeof(replay_sha256) = 'text'
                           THEN NULL ELSE replay_blob END AS replay_blob
               FROM match_replays WHERE id = ?''',
            (cached_sha, replay_id),
        ).fetchone()
    if row is None:
        return None
    sliced = offset is not None or limit is not None
    if sliced:
        safe_offset = max(0, int(offset or 0))
        safe_limit = max(1, min(int(limit or 50), 200))
    cached = _timeline_cache_get(row, candidate, indexed=sliced)
    replay = cached['replay']
    timeline = cached.get('timeline')
    if sliced:
        if timeline is not None:
            total_frames = len(timeline)
            response_timeline = timeline[safe_offset:safe_offset + safe_limit]
        else:
            timeline_index = cached['timeline_index']
            total_frames = len(timeline_index)
            response_timeline = _materialize_timeline_slice(
                replay, timeline_index, safe_offset, safe_limit, cursor=cached['timeline_cursor'],
            )
    else:
        total_frames = len(timeline)
        safe_offset = 0
        safe_limit = total_frames
        response_timeline = timeline
    return {
        'replay': {
            'id': row['id'],
            'replay_prefix': normalize_replay_prefix(_row_get(row, 'replay_prefix')),
            'replay_ref': format_replay_id(row['id'], _row_get(row, 'replay_prefix')),
            'meta': replay.get('meta') or {},
            'rules': replay.get('rules') or {},
            'duration_ms': row['duration_ms'],
        },
        'timeline': response_timeline,
        'total_frames': total_frames,
        'offset': safe_offset,
        'limit': safe_limit,
        'has_more': (safe_offset + len(response_timeline)) < total_frames if sliced else False,
        'mismatches': [],
    }


@contextmanager
def open_replay_timeline(replay_id: int, replay_ref: str, *, project=replay_timeline):
    """Validate the reference cheaply, then project on the same connection."""
    requested_prefix = _requested_replay_prefix(replay_ref)
    with closing(get_db_connection()) as conn:
        row = conn.execute(
            'SELECT replay_prefix FROM match_replays WHERE id = ?', (replay_id,),
        ).fetchone()
        if row is None or requested_prefix and normalize_replay_prefix(row['replay_prefix']) != requested_prefix:
            yield None
        else:
            # These remain independent SELECTs, and a mismatched reference never reads the blob.
            yield partial(project, replay_id, connection=conn)
