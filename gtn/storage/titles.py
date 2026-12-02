"""SQLite title identity, catalogue, and administration core with host-supplied ports."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import secrets
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from datetime import datetime, timedelta, tzinfo
from sqlite3 import Connection, Row
from typing import TypedDict


_Payload = dict[str, object]
_Actor = Mapping[str, object]
_Connect = Callable[[], AbstractContextManager[Connection]]
_Timestamp = Callable[[], str]


class _Snapshot(TypedDict):
    schema_version: int
    titles: list[_Payload]



def normalize_title_color(
    value: object,
    fallback: object | None = None,
    *,
    _normalize_title_color_value: Callable[..., str | None],
) -> str | None:
    return _normalize_title_color_value(value, fallback)


def _normalize_title_id(value: object, *, title_id_re: re.Pattern[str]) -> str:
    text = str(value or '').strip().lower()
    return text if title_id_re.fullmatch(text) else ''


def _generated_title_id(name: object, color: object) -> str:
    digest = hashlib.sha256(f'{str(name).strip()}\0{str(color).strip()}'.encode('utf-8')).hexdigest()[:20]
    return f'custom:{digest}'


def _title_style_from_row(
    row: Row | None,
    *,
    normalize_title_color: Callable[..., str | None],
    normalize_title_style: Callable[..., _Payload],
    solid_title_style: Callable[..., _Payload],
) -> _Payload:
    keys = set(row.keys()) if row is not None and hasattr(row, 'keys') else set()
    name = str(row['name'] or '') if row is not None and 'name' in keys else ''
    color = normalize_title_color(row['color'], 'neutral') if row is not None and 'color' in keys else 'neutral'
    raw = row['style_json'] if row is not None and 'style_json' in keys else ''
    try:
        return normalize_title_style(json.loads(raw) if raw else None, name=name, color=color)
    except (TypeError, ValueError, json.JSONDecodeError):
        return solid_title_style(name or '?', color or 'neutral')


def _visible_equipped_slots(equipped_slots: Iterable[int], max_equipped: int) -> list[int]:
    return sorted({int(slot) for slot in equipped_slots if 1 <= int(slot) <= max_equipped})


def _title_row_payload(
    row: Row | None,
    equipped_slots: Iterable[int] | None = None,
    *,
    max_equipped: int,
    title_style_fallback_color: Callable[..., str],
    normalize_title_color: Callable[..., str | None],
    _title_style_from_row: Callable[[Row | None], _Payload],
) -> _Payload | None:
    if row is None:
        return None
    keys = set(row.keys()) if hasattr(row, 'keys') else set()
    style = _title_style_from_row(row)
    slots = _visible_equipped_slots(equipped_slots or (), max_equipped)
    quantity = max(1, int(row['quantity'] or 1)) if 'quantity' in keys else 1
    return {
        'id': str(row['title_id'] or ''),
        'name': str(row['name'] or ''),
        'color': normalize_title_color(row['color'], title_style_fallback_color(style)) or title_style_fallback_color(style),
        'style': style,
        'style_markup': str(row['style_markup'] or '') if 'style_markup' in keys else '',
        'source_type': str(row['source_type'] or ''),
        'source_ref': str(row['source_ref'] or ''),
        'price_free': max(0, int(row['price_free'] or 0)) if 'price_free' in keys else 0,
        'price_paid': max(0, int(row['price_paid'] or 0)) if 'price_paid' in keys else 0,
        'shop_weight': max(0, int(row['shop_weight'] or 0)) if 'shop_weight' in keys else 0,
        'purchasable': bool(row['purchasable']) if 'purchasable' in keys else False,
        'active': bool(row['active']) if 'active' in keys else True,
        'owned': 'user_id' in keys and row['user_id'] is not None,
        'quantity': quantity,
        'equipped_slots': slots,
        'equipped_count': len(slots),
        'equipped_slot': slots[0] if slots else None,
        'acquired_source': str(row['acquired_source'] or '') if 'acquired_source' in keys else '',
        'acquired_ref': str(row['acquired_ref'] or '') if 'acquired_ref' in keys else '',
        'acquired_at': row['acquired_at'] if 'acquired_at' in keys else None,
    }


def _owned_titles_and_equipment_conn(
    conn: Connection,
    uid: int,
    *,
    include_inactive: bool = False,
    names_only: bool = False,
) -> tuple[list[Row], dict[str, list[int]]]:
    where_active = '' if include_inactive else 'AND c.active = 1'
    columns = 'c.title_id, c.name' if names_only else (
        'c.*, ut.user_id, ut.quantity, ut.acquired_source, ut.acquired_ref, ut.acquired_at'
    )
    equipment = {}
    for row in conn.execute(
        'SELECT title_id, equipped_slot FROM user_title_equipment WHERE user_id = ? ORDER BY equipped_slot',
        (uid,),
    ).fetchall():
        equipment.setdefault(str(row['title_id']), []).append(int(row['equipped_slot']))
    rows = conn.execute(
        f'''
        SELECT {columns}
        FROM user_titles ut
        JOIN title_catalog c ON c.title_id = ut.title_id
        WHERE ut.user_id = ? {where_active} AND ut.quantity > 0
        ORDER BY ut.acquired_at ASC, c.name COLLATE NOCASE ASC, c.title_id ASC
        ''',
        (uid,),
    ).fetchall()
    return rows, equipment


def _owned_title_sort_key(name: object, slots: Iterable[int]) -> tuple[int, int, str]:
    return (0 if slots else 1, min(slots, default=999), str(name or '').lower())


def _list_user_titles_conn(
    conn: Connection,
    user_id: int | str,
    include_inactive: bool = False,
    *,
    _title_row_payload: Callable[..., _Payload | None],
) -> list[_Payload]:
    rows, equipment = _owned_titles_and_equipment_conn(conn, int(user_id), include_inactive=include_inactive)
    items = [_title_row_payload(row, equipment.get(str(row['title_id']), [])) for row in rows]
    return sorted(items, key=lambda item: _owned_title_sort_key(item.get('name'), item.get('equipped_slots') or ()))


def list_reward_title_inventory(
    user_id: int | str | None, *, get_db_connection: _Connect, max_equipped: int,
) -> list[dict[str, str]]:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    with get_db_connection() as conn:
        user = conn.execute('SELECT id FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            return []
        rows, equipment = _owned_titles_and_equipment_conn(conn, uid, names_only=True)
    rows.sort(key=lambda row: _owned_title_sort_key(
        row['name'], _visible_equipped_slots(equipment.get(str(row['title_id']), ()), max_equipped),
    ))
    return [{'id': str(row['title_id']), 'name': str(row['name'] or '')} for row in rows if row['title_id']]


def _equipped_titles_by_user_conn(
    conn: Connection,
    user_ids: Iterable[int | str],
    *,
    max_equipped: int,
    title_style_fallback_color: Callable[..., str],
    normalize_title_color: Callable[..., str | None],
    _title_style_from_row: Callable[[Row | None], _Payload],
) -> dict[int, list[_Payload]]:
    normalized_ids = []
    for value in user_ids or []:
        try:
            uid = int(value)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in normalized_ids:
            normalized_ids.append(uid)
    if not normalized_ids:
        return {}
    placeholders = ','.join('?' for _ in normalized_ids)
    rows = conn.execute(
        f'''
        SELECT e.user_id, e.equipped_slot, c.*
        FROM user_title_equipment e
        JOIN user_titles ut ON ut.user_id = e.user_id AND ut.title_id = e.title_id AND ut.quantity > 0
        JOIN title_catalog c ON c.title_id = e.title_id
        WHERE e.user_id IN ({placeholders}) AND c.active = 1
        ORDER BY e.user_id ASC, e.equipped_slot ASC
        ''',
        normalized_ids,
    ).fetchall()
    result = {uid: [] for uid in normalized_ids}
    for row in rows:
        uid = int(row['user_id'])
        if len(result.setdefault(uid, [])) >= max_equipped:
            continue
        style = _title_style_from_row(row)
        result[uid].append({
            'id': str(row['title_id'] or ''),
            'name': str(row['name'] or ''),
            'color': normalize_title_color(row['color'], title_style_fallback_color(style)) or title_style_fallback_color(style),
            'style': style,
            'equipped_slot': int(row['equipped_slot'] or 0),
        })
    return result


def _title_name_style_conn(
    conn: Connection,
    user_id: int | str,
    *,
    _title_style_from_row: Callable[[Row | None], _Payload],
    title_style_segment: Callable[..., _Payload | None],
) -> _Payload | None:
    row = conn.execute(
        '''
        SELECT p.name_title_id, p.name_segment_id, c.*
        FROM user_title_preferences p
        JOIN user_titles ut ON ut.user_id = p.user_id
            AND ut.title_id = p.name_title_id AND ut.quantity > 0
        JOIN title_catalog c ON c.title_id = p.name_title_id AND c.active = 1
        WHERE p.user_id = ?
        ''',
        (int(user_id),),
    ).fetchone()
    if row is None:
        return None
    style = _title_style_from_row(row)
    segment = title_style_segment(style, row['name_segment_id'])
    if not segment:
        return None
    return {
        'title_id': str(row['name_title_id'] or ''),
        'segment_id': str(segment.get('id') or ''),
        'title_name': str(row['name'] or ''),
        'segment_text': str(segment.get('text') or ''),
        'paint': segment.get('paint') or {},
    }


def _title_identity_fields_conn(
    conn: Connection,
    user_id: int | str,
    *,
    _equipped_titles_by_user_conn: Callable[..., dict[int, list[_Payload]]],
    _title_name_style_conn: Callable[..., _Payload | None],
    title_style_fallback_color: Callable[..., str],
) -> _Payload:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return {'equipped_titles': [], 'name_style': None, 'name_color': None}
    titles = _equipped_titles_by_user_conn(conn, [uid]).get(uid, [])
    name_style = _title_name_style_conn(conn, uid)
    name_color = None
    if name_style:
        name_color = title_style_fallback_color({
            'segments': [{'text': '', 'paint': name_style.get('paint') or {}}],
        }, None)
    return {
        'equipped_titles': titles,
        'name_style': name_style,
        'name_color': name_color,
    }


def public_identity_batch_conn(
    conn: Connection,
    user_ids: Iterable[int | str],
    *,
    _equipped_titles_by_user_conn: Callable[..., dict[int, list[_Payload]]],
    _title_style_from_row: Callable[[Row | None], _Payload],
    title_style_segment: Callable[..., _Payload | None],
    title_style_fallback_color: Callable[..., str],
) -> dict[int, _Payload]:
    """批量取"已装备称号 + 名牌配色"（榜单用）。

    与 _title_identity_fields_conn 同样的字段，但**两次查询搞定一批玩家**，
    避免榜单每行都查一遍（榜单会随同步频繁刷新）。
    """

    ids = []
    for value in user_ids or []:
        try:
            uid = int(value)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in ids:
            ids.append(uid)
    if not ids:
        return {}
    titles = _equipped_titles_by_user_conn(conn, ids)
    placeholders = ','.join('?' for _ in ids)
    rows = conn.execute(
        f'''
        SELECT p.user_id, p.name_title_id, p.name_segment_id, c.*
        FROM user_title_preferences p
        JOIN user_titles ut ON ut.user_id = p.user_id
            AND ut.title_id = p.name_title_id AND ut.quantity > 0
        JOIN title_catalog c ON c.title_id = p.name_title_id AND c.active = 1
        WHERE p.user_id IN ({placeholders})
        ''',
        ids,
    ).fetchall()
    styles = {}
    for row in rows:
        style = _title_style_from_row(row)
        segment = title_style_segment(style, row['name_segment_id'])
        if not segment:
            continue
        styles[int(row['user_id'])] = {
            'title_id': str(row['name_title_id'] or ''),
            'segment_id': str(segment.get('id') or ''),
            'title_name': str(row['name'] or ''),
            'segment_text': str(segment.get('text') or ''),
            'paint': segment.get('paint') or {},
        }
    result = {}
    for uid in ids:
        name_style = styles.get(uid)
        name_color = None
        if name_style:
            name_color = title_style_fallback_color({
                'segments': [{'text': 'x', 'paint': name_style.get('paint') or {}}],
            }, None)
        result[uid] = {
            'equipped_titles': titles.get(uid, []),
            'name_style': name_style,
            'name_color': name_color,
        }
    return result


def _compact_equipped_titles_conn(conn: Connection, user_id: int | str, *, max_equipped: int) -> None:
    uid = int(user_id)
    inventory = {
        str(row['title_id']): max(0, int(row['quantity'] or 0))
        for row in conn.execute(
            'SELECT title_id, quantity FROM user_titles WHERE user_id = ?',
            (uid,),
        ).fetchall()
    }
    rows = conn.execute(
        '''
        SELECT equipped_slot, title_id
        FROM user_title_equipment
        WHERE user_id = ?
        ORDER BY equipped_slot ASC
        ''',
        (uid,),
    ).fetchall()
    kept = []
    used = Counter()
    for row in rows:
        title_id = str(row['title_id'] or '')
        if len(kept) >= max_equipped or used[title_id] >= inventory.get(title_id, 0):
            continue
        used[title_id] += 1
        kept.append(title_id)
    conn.execute('DELETE FROM user_title_equipment WHERE user_id = ?', (uid,))
    for slot, title_id in enumerate(kept, start=1):
        conn.execute(
            'INSERT INTO user_title_equipment (user_id, equipped_slot, title_id) VALUES (?, ?, ?)',
            (uid, slot, title_id),
        )


def _upsert_title_catalog_conn(
    conn: Connection,
    title_id: object,
    name: object,
    color: object,
    source_type: str = 'admin',
    source_ref: str = '',
    price_free: int | None = None,
    price_paid: int | None = None,
    purchasable: bool = False,
    active: bool = True,
    style: _Payload | None = None,
    style_markup: str = '',
    shop_weight: int = 0,
    *,
    _normalize_title_id: Callable[[object], str],
    normalize_title_color: Callable[..., str | None],
    normalize_title_style: Callable[..., _Payload],
    solid_title_style: Callable[..., _Payload],
    title_style_plain_text: Callable[[_Payload], str],
    title_style_fallback_color: Callable[..., str],
    title_style_json: Callable[[_Payload], str],
    utc_now: Callable[[], str],
) -> str:
    normalized_id = _normalize_title_id(title_id)
    title_name = str(name or '').strip()[:64]
    normalized_color = normalize_title_color(color)
    if not normalized_id:
        raise ValueError('称号 ID 仅可包含小写字母、数字及 . _ : -，且最长64个字符')
    if not title_name:
        raise ValueError('称号名称不能为空')
    if style is None:
        if not normalized_color:
            raise ValueError('颜色应为预设名称、#RRGGBB、RGB/HSV 或称号样式语法')
        normalized_style = solid_title_style(title_name, normalized_color)
    else:
        normalized_style = normalize_title_style(style, name=title_name, color=normalized_color or 'neutral')
        if title_style_plain_text(normalized_style) != title_name:
            raise ValueError('称号样式中的文字必须与称号名称完全一致')
        normalized_color = normalized_color or title_style_fallback_color(normalized_style)
    now = utc_now()
    conn.execute(
        '''
        INSERT INTO title_catalog (
            title_id, name, color, source_type, source_ref,
            price_free, price_paid, purchasable, active, style_json, style_markup,
            shop_weight, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(title_id) DO UPDATE SET
            name = excluded.name,
            color = excluded.color,
            source_type = excluded.source_type,
            source_ref = excluded.source_ref,
            price_free = excluded.price_free,
            price_paid = excluded.price_paid,
            purchasable = excluded.purchasable,
            active = excluded.active,
            style_json = excluded.style_json,
            style_markup = excluded.style_markup,
            shop_weight = excluded.shop_weight,
            updated_at = excluded.updated_at
        ''',
        (
            normalized_id,
            title_name,
            normalized_color,
            str(source_type or 'admin').strip().lower()[:24] or 'admin',
            str(source_ref or '').strip()[:96],
            max(0, int(price_free)) if price_free is not None else None,
            max(0, int(price_paid)) if price_paid is not None else None,
            1 if purchasable else 0,
            1 if active else 0,
            title_style_json(normalized_style),
            str(style_markup or '')[:1000],
            max(0, int(shop_weight or 0)),
            now,
            now,
        ),
    )
    return normalized_id


def _seed_title_shop_catalog_conn(
    conn: Connection,
    *,
    title_shop_catalog: Iterable[_Payload],
    _normalize_title_id: Callable[[object], str],
    parse_title_style: Callable[..., _Payload],
    title_style_fallback_color: Callable[..., str],
    _upsert_title_catalog_conn: Callable[..., str],
) -> None:
    for item in title_shop_catalog:
        title_id = _normalize_title_id(item.get('id'))
        if title_id and conn.execute(
            'SELECT 1 FROM title_catalog WHERE title_id = ?', (title_id,),
        ).fetchone() is not None:
            continue
        try:
            style = parse_title_style(item.get('style') or '', fallback_color='neutral')
            _upsert_title_catalog_conn(
                conn,
                title_id,
                item.get('name'),
                title_style_fallback_color(style),
                source_type='shop',
                source_ref='builtin-title-shop-v1',
                price_free=item.get('price'),
                price_paid=0,
                purchasable=True,
                active=True,
                style=style,
                style_markup=item.get('style') or '',
                shop_weight=item.get('weight') or 0,
            )
        except (TypeError, ValueError):
            continue


def _title_style_markup_from_style(style: _Payload | None) -> str:
    parts = []
    for segment in (style or {}).get('segments') or []:
        text = str(segment.get('text') or '')
        segment_id = str(segment.get('id') or '')
        paint = segment.get('paint') or {}
        kind = str(paint.get('kind') or 'solid')
        if kind == 'solid':
            tag = f'color:{paint.get("color") or "neutral"}'
        elif kind == 'gradient':
            colors = '>'.join(str(item) for item in (paint.get('colors') or []))
            tag = f'gradient:{paint.get("angle", 90)}deg,{colors}'
        elif kind == 'rainbow':
            tag = f'rainbow:{paint.get("angle", 90)}'
        elif kind == 'theme':
            light = ((paint.get('light') or {}).get('color') or 'neutral')
            dark = ((paint.get('dark') or {}).get('color') or 'neutral')
            tag = f'theme:light={light};dark={dark}'
        else:
            raise ValueError(f'未知称号绘制类型：{kind}')
        suffix = f'|id={segment_id}' if segment_id else ''
        parts.append(f'{{{tag}{suffix}}}{text}{{/}}')
    return ''.join(parts)


def _title_catalog_snapshot_conn(
    conn: Connection,
    *,
    _title_style_from_row: Callable[[Row | None], _Payload],
    normalize_title_color: Callable[..., str | None],
    title_style_fallback_color: Callable[..., str],
    _title_style_markup_from_style: Callable[[_Payload | None], str],
) -> _Snapshot:
    rows = conn.execute(
        'SELECT * FROM title_catalog ORDER BY title_id COLLATE NOCASE ASC'
    ).fetchall()
    titles = []
    for row in rows:
        style = _title_style_from_row(row)
        titles.append({
            'id': str(row['title_id'] or ''),
            'name': str(row['name'] or ''),
            'color': normalize_title_color(row['color'], title_style_fallback_color(style)) or 'neutral',
            'style': style,
            'style_markup': str(row['style_markup'] or '') or _title_style_markup_from_style(style),
            'source_type': str(row['source_type'] or 'admin'),
            'source_ref': str(row['source_ref'] or ''),
            'price_free': int(row['price_free']) if row['price_free'] is not None else None,
            'price_paid': int(row['price_paid']) if row['price_paid'] is not None else None,
            'purchasable': bool(row['purchasable']),
            'active': bool(row['active']),
            'shop_weight': max(0, int(row['shop_weight'] or 0)),
        })
    return {'schema_version': 1, 'titles': titles}


def _title_catalog_snapshot_json(snapshot: _Snapshot) -> str:
    return json.dumps(snapshot, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def _title_catalog_snapshot_hash(
    snapshot: _Snapshot,
    *,
    _title_catalog_snapshot_json: Callable[[_Snapshot], str],
) -> str:
    return hashlib.sha256(_title_catalog_snapshot_json(snapshot).encode('utf-8')).hexdigest()


def _title_catalog_revision_payload(row: Row | None) -> _Payload | None:
    if row is None:
        return None
    return {
        'revision_id': int(row['revision_id']),
        'parent_revision_id': int(row['parent_revision_id']) if row['parent_revision_id'] is not None else None,
        'kind': str(row['revision_kind'] or ''),
        'actor_user_id': int(row['actor_user_id']) if row['actor_user_id'] is not None else None,
        'actor_username': str(row['actor_username'] or ''),
        'actor_ip': str(row['actor_ip'] or ''),
        'message': str(row['message'] or ''),
        'sha256': str(row['snapshot_sha256'] or ''),
        'created_at': str(row['created_at'] or ''),
    }


def _insert_title_catalog_revision_conn(
    conn: Connection,
    snapshot: _Snapshot,
    parent_revision_id: int | None = None,
    kind: str = 'publish',
    actor: _Actor | None = None,
    message: str = '',
    *,
    _title_catalog_snapshot_json: Callable[[_Snapshot], str],
    utc_now: Callable[[], str],
) -> tuple[int, str]:
    actor = actor or {}
    snapshot_json = _title_catalog_snapshot_json(snapshot)
    snapshot_hash = hashlib.sha256(snapshot_json.encode('utf-8')).hexdigest()
    cursor = conn.execute(
        '''
        INSERT INTO title_catalog_revisions (
            parent_revision_id, revision_kind, actor_user_id, actor_username,
            actor_ip, message, snapshot_json, snapshot_sha256, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''',
        (
            int(parent_revision_id) if parent_revision_id else None,
            str(kind or 'publish')[:24],
            int(actor.get('user_id')) if actor.get('user_id') else None,
            str(actor.get('username') or '')[:64],
            str(actor.get('ip') or '')[:96],
            str(message or '')[:500],
            snapshot_json,
            snapshot_hash,
            utc_now(),
        ),
    )
    return int(cursor.lastrowid), snapshot_hash


def _ensure_title_catalog_revision_state_conn(
    conn: Connection,
    *,
    _title_catalog_snapshot_conn: Callable[[Connection], _Snapshot],
    _insert_title_catalog_revision_conn: Callable[..., tuple[int, str]],
    utc_now: Callable[[], str],
) -> int:
    row = conn.execute(
        '''
        SELECT s.current_revision_id, r.revision_id
        FROM title_catalog_state s
        LEFT JOIN title_catalog_revisions r ON r.revision_id = s.current_revision_id
        WHERE s.singleton_id = 1
        ''',
    ).fetchone()
    if row is not None and row['revision_id'] is not None:
        return int(row['current_revision_id'])
    snapshot = _title_catalog_snapshot_conn(conn)
    revision_id, _ = _insert_title_catalog_revision_conn(
        conn, snapshot, kind='initial', actor={'username': 'system'},
        message='Initial title catalog snapshot',
    )
    conn.execute(
        '''
        INSERT INTO title_catalog_state (singleton_id, current_revision_id, updated_at)
        VALUES (1, ?, ?)
        ON CONFLICT(singleton_id) DO UPDATE SET
            current_revision_id = excluded.current_revision_id,
            updated_at = excluded.updated_at
        ''',
        (revision_id, utc_now()),
    )
    return revision_id


def _title_editor_optional_int(value: object, field_name: str, maximum: int = 1000000000) -> int | None:
    if value is None or str(value).strip() == '':
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ValueError(f'{field_name}必须是整数')
    if not 0 <= result <= maximum:
        raise ValueError(f'{field_name}必须在0到{maximum}之间')
    return result


def _normalize_title_editor_catalog(
    raw_catalog: object,
    current_snapshot: _Snapshot | None = None,
    *,
    _normalize_title_id: Callable[[object], str],
    normalize_title_color: Callable[..., str | None],
    parse_title_style: Callable[..., _Payload],
    normalize_title_style: Callable[..., _Payload],
    title_style_plain_text: Callable[[_Payload], str],
    _title_style_markup_from_style: Callable[[_Payload | None], str],
    title_style_fallback_color: Callable[..., str],
    _title_editor_optional_int: Callable[..., int | None],
) -> _Snapshot:
    raw_titles = raw_catalog.get('titles') if isinstance(raw_catalog, dict) else raw_catalog
    if not isinstance(raw_titles, list):
        raise ValueError('称号目录格式错误')
    if not 1 <= len(raw_titles) <= 1000:
        raise ValueError('称号目录应包含1到1000个称号')
    titles = []
    seen = set()
    for index, raw in enumerate(raw_titles):
        if not isinstance(raw, dict):
            raise ValueError(f'第{index + 1}个称号格式错误')
        title_id = _normalize_title_id(raw.get('id', raw.get('title_id')))
        if not title_id:
            raise ValueError(f'第{index + 1}个称号的ID无效')
        if title_id in seen:
            raise ValueError(f'称号ID重复：{title_id}')
        seen.add(title_id)
        name = str(raw.get('name') or '').strip()
        if not name or len(name) > 64:
            raise ValueError(f'{title_id}的名称应为1到64个字符')
        fallback_color = normalize_title_color(raw.get('color'), 'neutral') or 'neutral'
        markup = str(raw.get('style_markup') or '').strip()
        try:
            if markup:
                style = parse_title_style(markup, fallback_color=fallback_color)
            else:
                style = normalize_title_style(raw.get('style'), name=name, color=fallback_color)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'{title_id}的样式无效：{exc}')
        if title_style_plain_text(style) != name:
            raise ValueError(f'{title_id}的样式文字必须与称号名称完全一致')
        titles.append({
            'id': title_id,
            'name': name,
            'color': title_style_fallback_color(style, fallback_color),
            'style': style,
            'style_markup': markup or _title_style_markup_from_style(style),
            'source_type': str(raw.get('source_type') or 'admin').strip().lower()[:24] or 'admin',
            'source_ref': str(raw.get('source_ref') or '').strip()[:96],
            'price_free': _title_editor_optional_int(raw.get('price_free'), '普通荆露价格'),
            'price_paid': _title_editor_optional_int(raw.get('price_paid'), ''),
            'purchasable': bool(raw.get('purchasable')),
            'active': bool(raw.get('active', True)),
            'shop_weight': _title_editor_optional_int(raw.get('shop_weight', 0), '商店权重') or 0,
        })
    if current_snapshot:
        current_ids = {str(item.get('id') or '') for item in current_snapshot.get('titles') or []}
        missing = sorted(current_ids - seen)
        if missing:
            raise ValueError(f'称号不能永久删除，请改为下架：{", ".join(missing[:8])}')
    return {'schema_version': 1, 'titles': sorted(titles, key=lambda item: item['id'].lower())}


def _title_catalog_diff_conn(
    conn: Connection,
    current_snapshot: _Snapshot,
    target_snapshot: _Snapshot,
    *,
    title_style_segment: Callable[..., _Payload | None],
) -> _Payload:
    current = {item['id']: item for item in current_snapshot.get('titles') or []}
    target = {item['id']: item for item in target_snapshot.get('titles') or []}
    changes = []
    changed_ids = []
    comparable_fields = (
        'name', 'style', 'source_type', 'source_ref', 'price_free', 'price_paid',
        'purchasable', 'active', 'shop_weight',
    )
    for title_id in sorted(target):
        before = current.get(title_id)
        after = target[title_id]
        if before is None:
            fields = ['created']
        else:
            fields = [field for field in comparable_fields if before.get(field) != after.get(field)]
        if not fields:
            continue
        changed_ids.append(title_id)
        changes.append({
            'id': title_id,
            'name': after.get('name') or (before or {}).get('name') or title_id,
            'fields': fields,
            'added': before is None,
            'deactivated': bool(before and before.get('active') and not after.get('active')),
        })
    affected_users = 0
    equipped_users = 0
    name_style_resets = 0
    if changed_ids:
        placeholders = ','.join('?' for _ in changed_ids)
        affected_users = int(conn.execute(
            f'SELECT COUNT(DISTINCT user_id) FROM user_titles WHERE title_id IN ({placeholders})',
            changed_ids,
        ).fetchone()[0] or 0)
        equipped_users = int(conn.execute(
            f'SELECT COUNT(DISTINCT user_id) FROM user_title_equipment WHERE title_id IN ({placeholders})',
            changed_ids,
        ).fetchone()[0] or 0)
        for row in conn.execute(
            f'''SELECT user_id, name_title_id, name_segment_id FROM user_title_preferences
                WHERE name_title_id IN ({placeholders})''',
            changed_ids,
        ).fetchall():
            item = target.get(str(row['name_title_id']))
            if not item or not title_style_segment(item.get('style') or {}, row['name_segment_id']):
                name_style_resets += 1
    return {
        'changed_count': len(changes),
        'added_count': sum(1 for item in changes if item['added']),
        'deactivated_count': sum(1 for item in changes if item['deactivated']),
        'affected_user_count': affected_users,
        'equipped_user_count': equipped_users,
        'name_style_reset_count': name_style_resets,
        'changes': changes,
        'changed_ids': changed_ids,
    }


def _apply_title_catalog_snapshot_conn(
    conn: Connection,
    snapshot: _Snapshot,
    *,
    _upsert_title_catalog_conn: Callable[..., str],
    title_style_segment: Callable[..., _Payload | None],
) -> list[int]:
    for item in snapshot.get('titles') or []:
        _upsert_title_catalog_conn(
            conn,
            item['id'], item['name'], item['color'],
            source_type=item.get('source_type') or 'admin',
            source_ref=item.get('source_ref') or '',
            price_free=item.get('price_free'),
            price_paid=item.get('price_paid'),
            purchasable=item.get('purchasable'),
            active=item.get('active'),
            style=item.get('style'),
            style_markup=item.get('style_markup') or '',
            shop_weight=item.get('shop_weight') or 0,
        )
    invalid_preferences = []
    for row in conn.execute(
        'SELECT user_id, name_title_id, name_segment_id FROM user_title_preferences'
    ).fetchall():
        title = next((item for item in snapshot['titles'] if item['id'] == row['name_title_id']), None)
        if not title or not title.get('active') or not title_style_segment(title.get('style') or {}, row['name_segment_id']):
            invalid_preferences.append(int(row['user_id']))
    if invalid_preferences:
        placeholders = ','.join('?' for _ in invalid_preferences)
        conn.execute(
            f'DELETE FROM user_title_preferences WHERE user_id IN ({placeholders})',
            invalid_preferences,
        )
    return invalid_preferences


def _title_catalog_backup_root(*, configured_backup_dir: str | None, db_path: str) -> str:
    configured = str(configured_backup_dir or '').strip()
    if configured:
        return os.path.abspath(configured)
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), 'title-catalog-backups')


def _write_title_catalog_backup(
    revision_id: int,
    snapshot: _Snapshot,
    created_at: object | None = None,
    *,
    _title_catalog_backup_root: Callable[[], str],
    _title_catalog_snapshot_json: Callable[[_Snapshot], str],
    _parse_utc_datetime: Callable[[object], datetime],
    utc_now: Callable[[], str],
    backend_timezone: tzinfo,
    revision_retention: int,
    daily_backup_days: int,
) -> list[str]:
    root = _title_catalog_backup_root()
    os.makedirs(root, exist_ok=True)
    timestamp = _parse_utc_datetime(created_at or utc_now()).strftime('%Y%m%dT%H%M%SZ')
    payload = (_title_catalog_snapshot_json(snapshot) + '\n').encode('utf-8')
    paths = [
        os.path.join(root, f'revision-{int(revision_id):08d}-{timestamp}.json.gz'),
        os.path.join(root, f'daily-{datetime.now(backend_timezone).date().isoformat()}.json.gz'),
    ]
    for final_path in paths:
        temp_path = f'{final_path}.tmp-{os.getpid()}-{secrets.token_hex(4)}'
        with gzip.open(temp_path, 'wb', compresslevel=6) as handle:
            handle.write(payload)
        os.replace(temp_path, final_path)
    revision_files = sorted(
        (os.path.join(root, name) for name in os.listdir(root) if name.startswith('revision-') and name.endswith('.json.gz')),
        key=os.path.getmtime,
        reverse=True,
    )
    for path in revision_files[revision_retention:]:
        try:
            os.remove(path)
        except OSError:
            pass
    cutoff = datetime.now(backend_timezone).date() - timedelta(days=daily_backup_days)
    for name in os.listdir(root):
        match = re.fullmatch(r'daily-(\d{4}-\d{2}-\d{2})\.json\.gz', name)
        if not match:
            continue
        try:
            backup_date = datetime.strptime(match.group(1), '%Y-%m-%d').date()
        except ValueError:
            continue
        if backup_date < cutoff:
            try:
                os.remove(os.path.join(root, name))
            except OSError:
                pass
    return paths


def _record_title_catalog_mutation_conn(
    conn: Connection,
    before_snapshot: _Snapshot,
    parent_revision_id: int | None,
    actor: _Actor | None = None,
    kind: str = 'admin',
    message: str = '',
    *,
    _title_catalog_snapshot_conn: Callable[[Connection], _Snapshot],
    _title_catalog_snapshot_hash: Callable[[_Snapshot], str],
    _apply_title_catalog_snapshot_conn: Callable[[Connection, _Snapshot], list[int]],
    _title_catalog_diff_conn: Callable[[Connection, _Snapshot, _Snapshot], _Payload],
    _insert_title_catalog_revision_conn: Callable[..., tuple[int, str]],
    _title_editor_audit_conn: Callable[..., None],
    _title_editor_affected_user_ids_conn: Callable[..., list[int]],
    _prune_title_editor_revisions_conn: Callable[..., None],
    utc_now: Callable[[], str],
) -> _Payload | None:
    """Attach an already-applied catalog mutation to the revision chain."""
    after_snapshot = _title_catalog_snapshot_conn(conn)
    if _title_catalog_snapshot_hash(before_snapshot) == _title_catalog_snapshot_hash(after_snapshot):
        return None

    # Direct administrative edits can invalidate a saved nickname-color segment.
    # Reapplying the snapshot performs the same reference cleanup as editor publishes.
    _apply_title_catalog_snapshot_conn(conn, after_snapshot)
    after_snapshot = _title_catalog_snapshot_conn(conn)
    diff = _title_catalog_diff_conn(conn, before_snapshot, after_snapshot)
    revision_id, revision_hash = _insert_title_catalog_revision_conn(
        conn,
        after_snapshot,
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
        conn,
        actor,
        kind,
        revision_id,
        {
            'message': str(message or '')[:500],
            'summary': {
                key: value for key, value in diff.items()
                if key not in {'changes', 'changed_ids'}
            },
            'changes': diff['changes'],
            'sha256': revision_hash,
        },
    )
    result = {
        'revision_id': revision_id,
        'sha256': revision_hash,
        'snapshot': after_snapshot,
        'diff': diff,
        'affected_user_ids': _title_editor_affected_user_ids_conn(conn, diff['changed_ids']),
    }
    _prune_title_editor_revisions_conn(conn)
    return result


def _write_title_catalog_change_backups(
    prior_revision_id: int,
    prior_snapshot: _Snapshot,
    prior_created_at: object | None,
    result: _Payload | None,
    *,
    _write_title_catalog_backup: Callable[..., list[str]],
    utc_now: Callable[[], str],
) -> list[str]:
    if not result:
        return []
    errors = []
    for revision_id, snapshot, created_at in (
        (prior_revision_id, prior_snapshot, prior_created_at),
        (result['revision_id'], result['snapshot'], utc_now()),
    ):
        try:
            _write_title_catalog_backup(revision_id, snapshot, created_at)
        except OSError as exc:
            errors.append(str(exc))
    result['backup_errors'] = errors
    return errors


def _grant_user_title_conn(
    conn: Connection,
    user_id: int | str,
    title_id: object,
    acquired_source: str = 'admin',
    acquired_ref: str = '',
    equip: bool = False,
    quantity: int = 1,
    allow_duplicate: bool = False,
    *,
    _normalize_title_id: Callable[[object], str],
    max_equipped: int,
    _compact_equipped_titles_conn: Callable[..., None],
    utc_now: Callable[[], str],
) -> str:
    uid = int(user_id)
    title_key = _normalize_title_id(title_id)
    row = conn.execute(
        'SELECT title_id FROM title_catalog WHERE title_id = ? AND active = 1',
        (title_key,),
    ).fetchone()
    if row is None:
        raise ValueError('称号不存在或已停用')
    amount = max(1, min(int(quantity or 1), 9999))
    now = utc_now()
    conn.execute(
        '''
        INSERT INTO user_titles (
            user_id, title_id, acquired_source, acquired_ref, acquired_at, equipped_slot, quantity
        )
        VALUES (?, ?, ?, ?, ?, NULL, ?)
        ON CONFLICT(user_id, title_id) DO UPDATE SET
            quantity = CASE
                WHEN ? THEN user_titles.quantity + excluded.quantity
                ELSE user_titles.quantity
            END,
            acquired_source = CASE
                WHEN user_titles.acquired_source = 'role' THEN user_titles.acquired_source
                ELSE excluded.acquired_source
            END,
            acquired_ref = CASE
                WHEN user_titles.acquired_source = 'role' THEN user_titles.acquired_ref
                ELSE excluded.acquired_ref
            END
        ''',
        (
            uid,
            title_key,
            str(acquired_source or 'admin').strip().lower()[:24] or 'admin',
            str(acquired_ref or '').strip()[:96],
            now,
            amount,
            1 if allow_duplicate else 0,
        ),
    )
    if equip:
        existing = conn.execute(
            'SELECT quantity FROM user_titles WHERE user_id = ? AND title_id = ?',
            (uid, title_key),
        ).fetchone()
        equipped_count = int(conn.execute(
            'SELECT COUNT(*) AS count FROM user_title_equipment WHERE user_id = ? AND title_id = ?',
            (uid, title_key),
        ).fetchone()['count'])
        occupied = {
            int(item['equipped_slot'])
            for item in conn.execute(
                'SELECT equipped_slot FROM user_title_equipment WHERE user_id = ?',
                (uid,),
            ).fetchall()
        }
        free_slot = next((slot for slot in range(1, max_equipped + 1) if slot not in occupied), None)
        if existing is not None and free_slot is not None and equipped_count < int(existing['quantity'] or 0):
            conn.execute(
                'INSERT INTO user_title_equipment (user_id, equipped_slot, title_id) VALUES (?, ?, ?)',
                (uid, free_slot, title_key),
            )
            _compact_equipped_titles_conn(conn, uid)
    return title_key


def _remove_legacy_role_titles_conn(
    conn: Connection,
    *,
    _compact_equipped_titles_conn: Callable[..., None],
) -> None:
    """Remove titles generated by the retired identity-to-title bridge."""
    rows = conn.execute(
        '''
        SELECT DISTINCT user_id
        FROM user_titles
        WHERE acquired_source = 'role'
           OR title_id IN (
               SELECT title_id FROM title_catalog WHERE source_type = 'role'
           )
        '''
    ).fetchall()
    user_ids = [int(row['user_id']) for row in rows]
    conn.execute(
        '''
        DELETE FROM user_titles
        WHERE acquired_source = 'role'
           OR title_id IN (
               SELECT title_id FROM title_catalog WHERE source_type = 'role'
           )
        '''
    )
    conn.execute(
        '''
        DELETE FROM title_catalog
        WHERE source_type = 'role'
          AND NOT EXISTS (
              SELECT 1 FROM user_titles WHERE user_titles.title_id = title_catalog.title_id
          )
        '''
    )
    for user_id in user_ids:
        _compact_equipped_titles_conn(conn, user_id)


def list_user_titles(
    user_id: int | str,
    include_inactive: bool = False,
    *,
    get_db_connection: _Connect,
    _list_user_titles_conn: Callable[..., list[_Payload]],
) -> list[_Payload]:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    with get_db_connection() as conn:
        return _list_user_titles_conn(conn, uid, include_inactive=include_inactive)


def get_user_title_center(
    user_id: int | str,
    *,
    get_db_connection: _Connect,
    max_equipped: int,
    _list_user_titles_conn: Callable[..., list[_Payload]],
    _equipped_titles_by_user_conn: Callable[..., dict[int, list[_Payload]]],
    _title_name_style_conn: Callable[..., _Payload | None],
) -> _Payload:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return {'items': [], 'equipped': [], 'name_style': None, 'max_equipped': max_equipped}
    with get_db_connection() as conn:
        user = conn.execute('SELECT id FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            return {'items': [], 'equipped': [], 'name_style': None, 'max_equipped': max_equipped}
        items = _list_user_titles_conn(conn, uid)
        equipped = _equipped_titles_by_user_conn(conn, [uid]).get(uid, [])
        return {
            'items': items,
            'equipped': [item['id'] for item in equipped],
            'equipped_items': equipped,
            'name_style': _title_name_style_conn(conn, uid),
            'max_equipped': max_equipped,
        }


def set_user_equipped_titles(
    user_id: int | str,
    title_ids: Iterable[str] | None,
    *,
    get_db_connection: _Connect,
    max_equipped: int,
    _normalize_title_id: Callable[[object], str],
    get_user_title_center: Callable[[object], _Payload],
) -> tuple[_Payload | None, str | None]:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号不存在'
    ordered = [_normalize_title_id(item) for item in (title_ids or [])]
    if any(not item for item in ordered):
        return None, '称号 ID 无效'
    if len(ordered) > max_equipped:
        return None, f'最多佩戴{max_equipped}个称号'
    with get_db_connection() as conn:
        user = conn.execute('SELECT id FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            return None, '账号不存在'
        if ordered:
            placeholders = ','.join('?' for _ in ordered)
            rows = conn.execute(
                f'''
                SELECT ut.title_id, ut.quantity
                FROM user_titles ut
                JOIN title_catalog c ON c.title_id = ut.title_id
                WHERE ut.user_id = ? AND ut.title_id IN ({placeholders}) AND c.active = 1
                ''',
                [uid, *ordered],
            ).fetchall()
            owned = {str(row['title_id']): max(0, int(row['quantity'] or 0)) for row in rows}
            requested = Counter(ordered)
            if any(owned.get(title_id, 0) < count for title_id, count in requested.items()):
                return None, '只能佩戴自己拥有且仍可用的称号'
        conn.execute('DELETE FROM user_title_equipment WHERE user_id = ?', (uid,))
        for slot, title_id in enumerate(ordered, start=1):
            conn.execute(
                'INSERT INTO user_title_equipment (user_id, equipped_slot, title_id) VALUES (?, ?, ?)',
                (uid, slot, title_id),
            )
        conn.commit()
        return get_user_title_center(uid), None


def set_user_title_name_style(
    user_id: int | str,
    title_id: object = '',
    segment_id: object = '',
    *,
    get_db_connection: _Connect,
    _normalize_title_id: Callable[[object], str],
    _title_style_from_row: Callable[[Row | None], _Payload],
    title_style_segment: Callable[..., _Payload | None],
    utc_now: Callable[[], str],
    get_user_title_center: Callable[[object], _Payload],
) -> tuple[_Payload | None, str | None]:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号不存在'
    title_key = _normalize_title_id(title_id) if title_id else ''
    segment_key = str(segment_id or '').strip()
    with get_db_connection() as conn:
        user = conn.execute('SELECT id FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            return None, '账号不存在'
        if not title_key and not segment_key:
            conn.execute('DELETE FROM user_title_preferences WHERE user_id = ?', (uid,))
            conn.commit()
            return get_user_title_center(uid), None
        row = conn.execute(
            '''
            SELECT c.* FROM user_titles ut
            JOIN title_catalog c ON c.title_id = ut.title_id
            WHERE ut.user_id = ? AND ut.title_id = ? AND ut.quantity > 0 AND c.active = 1
            ''',
            (uid, title_key),
        ).fetchone()
        if row is None:
            return None, '只能选择自己拥有的称号颜色'
        if not title_style_segment(_title_style_from_row(row), segment_key):
            return None, '称号颜色段不存在'
        conn.execute(
            '''
            INSERT INTO user_title_preferences (user_id, name_title_id, name_segment_id, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                name_title_id = excluded.name_title_id,
                name_segment_id = excluded.name_segment_id,
                updated_at = excluded.updated_at
            ''',
            (uid, title_key, segment_key, utc_now()),
        )
        conn.commit()
        return get_user_title_center(uid), None


def admin_grant_user_title(
    identifier: object,
    name: object,
    color: object,
    title_id: object = '',
    equip: bool = False,
    source_type: str = 'admin',
    source_ref: str = '',
    quantity: int = 1,
    *,
    find_user_for_admin: Callable[[object], _Payload | None],
    normalize_title_color: Callable[..., str | None],
    parse_title_style: Callable[..., _Payload],
    title_style_plain_text: Callable[[_Payload], str],
    title_style_fallback_color: Callable[..., str],
    _normalize_title_id: Callable[[object], str],
    _generated_title_id: Callable[[object, object], str],
    title_style_json: Callable[[_Payload], str],
    get_db_connection: _Connect,
    _ensure_title_catalog_revision_state_conn: Callable[[Connection], int],
    _title_catalog_snapshot_conn: Callable[[Connection], _Snapshot],
    _upsert_title_catalog_conn: Callable[..., str],
    _record_title_catalog_mutation_conn: Callable[..., _Payload | None],
    _grant_user_title_conn: Callable[..., str],
    _write_title_catalog_change_backups: Callable[..., list[str]],
    get_user_title_center: Callable[[object], _Payload],
) -> tuple[_Payload | None, _Payload | None, str | None]:
    user = find_user_for_admin(identifier)
    if not user:
        return None, None, '账号不存在'
    style = None
    style_markup = ''
    normalized_color = normalize_title_color(color)
    if not normalized_color and '{' in str(color or ''):
        try:
            style_markup = str(color or '').strip()
            style = parse_title_style(style_markup)
            if title_style_plain_text(style) != str(name or '').strip():
                return None, None, '样式语法中的文字必须与称号名称完全一致'
            normalized_color = title_style_fallback_color(style)
        except ValueError as exc:
            return None, None, str(exc)
    if not normalized_color:
        return None, None, '颜色应为预设名称、RGB/HSV、十六进制或称号样式语法'
    normalized_id = _normalize_title_id(title_id) if title_id else _generated_title_id(
        name, title_style_json(style) if style else normalized_color
    )
    if title_id and not normalized_id:
        return None, None, '称号 ID 仅可包含小写字母、数字及 . _ : -，且最长64个字符'
    catalog_update = None
    prior_revision_id = None
    prior_snapshot = None
    prior_created_at = None
    try:
        with get_db_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            prior_revision_id = _ensure_title_catalog_revision_state_conn(conn)
            prior_revision = conn.execute(
                'SELECT created_at FROM title_catalog_revisions WHERE revision_id = ?',
                (prior_revision_id,),
            ).fetchone()
            prior_created_at = prior_revision['created_at'] if prior_revision else None
            prior_snapshot = _title_catalog_snapshot_conn(conn)
            normalized_id = _upsert_title_catalog_conn(
                conn,
                normalized_id,
                name,
                normalized_color,
                source_type=source_type,
                source_ref=source_ref,
                purchasable=False,
                active=True,
                style=style,
                style_markup=style_markup,
            )
            catalog_update = _record_title_catalog_mutation_conn(
                conn,
                prior_snapshot,
                prior_revision_id,
                actor={'username': str(source_ref or source_type or 'admin')[:64]},
                kind='admin-grant',
                message=f'Create or update title {normalized_id}',
            )
            _grant_user_title_conn(
                conn,
                user['id'],
                normalized_id,
                acquired_source=source_type,
                acquired_ref=source_ref,
                equip=bool(equip),
                quantity=quantity,
                allow_duplicate=True,
            )
            conn.commit()
        _write_title_catalog_change_backups(
            prior_revision_id,
            prior_snapshot,
            prior_created_at,
            catalog_update,
        )
        center = get_user_title_center(user['id'])
        if catalog_update:
            center['_catalog_update'] = {
                'revision_id': catalog_update['revision_id'],
                'affected_user_ids': catalog_update.get('affected_user_ids') or [],
                'backup_errors': catalog_update.get('backup_errors') or [],
            }
        return user, center, None
    except (TypeError, ValueError) as exc:
        return None, None, str(exc)


def admin_remove_user_title(
    identifier: object,
    title_identifier: object,
    quantity: object = 1,
    *,
    find_user_for_admin: Callable[[object], _Payload | None],
    get_db_connection: _Connect,
    _compact_equipped_titles_conn: Callable[..., None],
    get_user_title_center: Callable[[object], _Payload],
) -> tuple[_Payload | None, _Payload | None, str | None]:
    user = find_user_for_admin(identifier)
    if not user:
        return None, None, '账号不存在'
    token = str(title_identifier or '').strip()
    if not token:
        return None, None, '称号 ID 或名称不能为空'
    with get_db_connection() as conn:
        row = conn.execute(
            '''
            SELECT ut.title_id, ut.acquired_source, ut.quantity
            FROM user_titles ut
            JOIN title_catalog c ON c.title_id = ut.title_id
            WHERE ut.user_id = ?
              AND (LOWER(ut.title_id) = LOWER(?) OR LOWER(c.name) = LOWER(?))
            ORDER BY CASE WHEN LOWER(ut.title_id) = LOWER(?) THEN 0 ELSE 1 END
            LIMIT 1
            ''',
            (user['id'], token, token, token),
        ).fetchone()
        if row is None:
            return None, None, '该玩家未拥有此称号'
        remove_all = str(quantity or '').strip().lower() in {'all', '*', '全部'}
        current = max(0, int(row['quantity'] or 0))
        if remove_all:
            amount = current
        else:
            try:
                amount = max(1, int(quantity or 1))
            except (TypeError, ValueError):
                return None, None, '删除数量应为正整数或 all'
        if remove_all or amount >= current:
            conn.execute(
                'DELETE FROM user_titles WHERE user_id = ? AND title_id = ?',
                (user['id'], row['title_id']),
            )
            conn.execute(
                '''
                DELETE FROM user_title_preferences
                WHERE user_id = ? AND name_title_id = ?
                ''',
                (user['id'], row['title_id']),
            )
        else:
            conn.execute(
                'UPDATE user_titles SET quantity = quantity - ? WHERE user_id = ? AND title_id = ?',
                (amount, user['id'], row['title_id']),
            )
        _compact_equipped_titles_conn(conn, user['id'])
        conn.commit()
    return user, get_user_title_center(user['id']), None


def admin_set_title_catalog_style(
    title_identifier: object,
    style_markup: object,
    *,
    parse_title_style: Callable[..., _Payload],
    get_db_connection: _Connect,
    _ensure_title_catalog_revision_state_conn: Callable[[Connection], int],
    _title_catalog_snapshot_conn: Callable[[Connection], _Snapshot],
    title_style_plain_text: Callable[[_Payload], str],
    title_style_fallback_color: Callable[..., str],
    title_style_json: Callable[[_Payload], str],
    utc_now: Callable[[], str],
    _record_title_catalog_mutation_conn: Callable[..., _Payload | None],
    _title_row_payload: Callable[..., _Payload | None],
    _write_title_catalog_change_backups: Callable[..., list[str]],
) -> tuple[_Payload | None, str | None]:
    token = str(title_identifier or '').strip()
    if not token:
        return None, '称号 ID 或名称不能为空'
    try:
        style = parse_title_style(style_markup)
    except ValueError as exc:
        return None, str(exc)
    catalog_update = None
    prior_snapshot = None
    prior_revision_id = None
    prior_created_at = None
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        prior_revision_id = _ensure_title_catalog_revision_state_conn(conn)
        prior_revision = conn.execute(
            'SELECT created_at FROM title_catalog_revisions WHERE revision_id = ?',
            (prior_revision_id,),
        ).fetchone()
        prior_created_at = prior_revision['created_at'] if prior_revision else None
        prior_snapshot = _title_catalog_snapshot_conn(conn)
        row = conn.execute(
            '''
            SELECT * FROM title_catalog
            WHERE LOWER(title_id) = LOWER(?) OR LOWER(name) = LOWER(?)
            ORDER BY CASE WHEN LOWER(title_id) = LOWER(?) THEN 0 ELSE 1 END
            LIMIT 1
            ''',
            (token, token, token),
        ).fetchone()
        if row is None:
            return None, '称号不存在'
        if title_style_plain_text(style) != str(row['name'] or ''):
            return None, '样式语法中的文字必须与称号名称完全一致'
        conn.execute(
            '''
            UPDATE title_catalog
            SET color = ?, style_json = ?, style_markup = ?, updated_at = ?
            WHERE title_id = ?
            ''',
            (
                title_style_fallback_color(style), title_style_json(style),
                str(style_markup or '')[:1000], utc_now(), row['title_id'],
            ),
        )
        catalog_update = _record_title_catalog_mutation_conn(
            conn,
            prior_snapshot,
            prior_revision_id,
            actor={'username': 'adminconsole'},
            kind='admin-style',
            message=f'Update title style {row["title_id"]}',
        )
        conn.commit()
        updated = conn.execute('SELECT * FROM title_catalog WHERE title_id = ?', (row['title_id'],)).fetchone()
        item = _title_row_payload(updated)
    _write_title_catalog_change_backups(
        prior_revision_id,
        prior_snapshot,
        prior_created_at,
        catalog_update,
    )
    if catalog_update:
        item['_catalog_update'] = {
            'revision_id': catalog_update['revision_id'],
            'affected_user_ids': catalog_update.get('affected_user_ids') or [],
            'backup_errors': catalog_update.get('backup_errors') or [],
        }
    return item, None
