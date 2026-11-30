"""Moderation storage: IP bans, mutes, reputation ledger, reports and warnings.

SQLite moderation persistence using caller-provided database and clock
callables, following the dependency-injection style of the other gtn.storage
modules. Behaviour and SQL match the previous db.py implementation.
"""

import json
from datetime import datetime, timedelta
from typing import Any, Callable


def _row_to_ip_ban(row):
    if row is None:
        return None
    return {
        'ip': row['ip'],
        'reason': row['reason'] or '',
        'created_at': row['created_at'],
        'banned_by': row['banned_by'] or '',
        'expires_at': row['expires_at'],
        'active': bool(row['active']),
    }


def _clear_expired_ip_ban(conn, row, *, utc_now_dt: Callable[..., Any]):
    if row is None or not bool(row['active']):
        return row
    expires_at = row['expires_at'] if 'expires_at' in row.keys() else None
    until_dt = _parse_utc(expires_at)
    if until_dt is not None and until_dt <= utc_now_dt():
        conn.execute('UPDATE ip_bans SET active = 0 WHERE ip = ?', (row['ip'],))
        conn.commit()
        return conn.execute('SELECT * FROM ip_bans WHERE ip = ?', (row['ip'],)).fetchone()
    return row


def set_ip_ban(ip, banned=True, reason='', duration_seconds=None, banned_by='', *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_now: Callable[..., Any], utc_iso: Callable[..., Any]):
    token = str(ip or '').strip()[:80]
    if not token:
        return None, 'IP 不能为空'
    now = utc_now()
    expires_at = None
    if banned and duration_seconds is not None:
        try:
            duration = int(duration_seconds)
        except (TypeError, ValueError):
            duration = 0
        if duration > 0:
            duration = min(duration, 60 * 60 * 24 * 1000)
            expires_at = utc_iso(utc_now_dt() + timedelta(seconds=duration))
    with get_db_connection() as conn:
        if banned:
            conn.execute(
                '''
                INSERT INTO ip_bans (ip, reason, created_at, banned_by, expires_at, active)
                VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(ip) DO UPDATE SET
                    reason=excluded.reason,
                    created_at=excluded.created_at,
                    banned_by=excluded.banned_by,
                    expires_at=excluded.expires_at,
                    active=1
                ''',
                (token, str(reason or '')[:300], now, str(banned_by or '')[:80], expires_at),
            )
        else:
            conn.execute('UPDATE ip_bans SET active = 0 WHERE ip = ?', (token,))
        conn.commit()
        row = conn.execute('SELECT * FROM ip_bans WHERE ip = ?', (token,)).fetchone()
        return _row_to_ip_ban(row), None


def update_active_ip_ban(ip, reason='', duration_seconds=None, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_iso: Callable[..., Any]):
    token = str(ip or '').strip()[:80]
    if not token:
        return None, 'IP 不能为空'
    expires_at = None
    if duration_seconds is not None:
        try:
            duration = int(duration_seconds)
        except (TypeError, ValueError):
            duration = 0
        if duration > 0:
            duration = min(duration, 60 * 60 * 24 * 1000)
            expires_at = utc_iso(utc_now_dt() + timedelta(seconds=duration))
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM ip_bans WHERE ip = ?', (token,)).fetchone()
        row = _clear_expired_ip_ban(conn, row, utc_now_dt=utc_now_dt)
        if row is None or not bool(row['active']):
            return None, '该 IP 当前未被封禁'
        conn.execute(
            'UPDATE ip_bans SET reason = ?, expires_at = ? WHERE ip = ? AND active = 1',
            (str(reason or '').strip()[:300], expires_at, token),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM ip_bans WHERE ip = ?', (token,)).fetchone()
        return _row_to_ip_ban(row), None


def get_ip_ban_status(ip, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any]):
    token = str(ip or '').strip()[:80]
    if not token:
        return {'banned': False}
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM ip_bans WHERE ip = ?', (token,)).fetchone()
        row = _clear_expired_ip_ban(conn, row, utc_now_dt=utc_now_dt)
        if row is None or not bool(row['active']):
            return {'banned': False, 'ip': token}
        remaining = _remaining_seconds_until(row['expires_at'], utc_now_dt=utc_now_dt)
        return {
            'banned': True,
            'ip': token,
            'reason': row['reason'] or '',
            'banned_by': row['banned_by'] or '',
            'created_at': row['created_at'],
            'expires_at': row['expires_at'],
            'remaining_seconds': remaining,
            'permanent': remaining is None,
        }


def list_ip_bans(active_only=True, limit=100, offset=0, query='', *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any]):
    limit = max(1, min(int(limit or 100), 300))
    offset = max(0, int(offset or 0))
    conds = []
    params = []
    if active_only:
        conds.append('active = 1')
    token = str(query or '').strip()
    if token:
        conds.append('ip LIKE ?')
        params.append(f'%{token}%')
    where = ('WHERE ' + ' AND '.join(conds)) if conds else ''
    with get_db_connection() as conn:
        rows = conn.execute(
            f'SELECT * FROM ip_bans {where} ORDER BY active DESC, created_at DESC LIMIT ? OFFSET ?',
            params + [limit, offset],
        ).fetchall()
        cleaned = []
        for row in rows:
            row = _clear_expired_ip_ban(conn, row, utc_now_dt=utc_now_dt)
            if active_only and (row is None or not bool(row['active'])):
                continue
            cleaned.append(_row_to_ip_ban(row))
        total = conn.execute(f'SELECT COUNT(*) FROM ip_bans {where}', params).fetchone()[0]
        return {'items': cleaned, 'total': total, 'limit': limit, 'offset': offset}


def _parse_utc(value):
    text = str(value or '')
    if not text:
        return None
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _remaining_seconds_until(value, *, utc_now_dt: Callable[..., Any]):
    until_dt = _parse_utc(value)
    if until_dt is None:
        return None
    return max(0, int((until_dt - utc_now_dt()).total_seconds()))


def _clear_expired_user_ban(conn, row, *, utc_now_dt: Callable[..., Any]):
    if row is None:
        return None
    is_banned = bool(row['banned']) if 'banned' in row.keys() else False
    if not is_banned:
        return row
    ban_until = row['ban_until'] if 'ban_until' in row.keys() else None
    until_dt = _parse_utc(ban_until)
    if until_dt is not None and until_dt <= utc_now_dt():
        conn.execute(
            'UPDATE users SET banned = 0, ban_reason = NULL, banned_at = NULL, ban_until = NULL WHERE id = ?',
            (row['id'],),
        )
        conn.commit()
        return conn.execute('SELECT * FROM users WHERE id = ?', (row['id'],)).fetchone()
    return row


def get_user_ban_status(user_id=None, username=None, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], row_to_user: Callable[..., Any], find_user_row_by_username_key: Callable[..., Any]):
    with get_db_connection() as conn:
        row = None
        if user_id is not None:
            try:
                uid = int(user_id)
                row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
            except (TypeError, ValueError):
                row = None
        if row is None and username:
            row = find_user_row_by_username_key(conn, username)
        row = _clear_expired_user_ban(conn, row, utc_now_dt=utc_now_dt)
        if row is None:
            return {'banned': False}
        is_banned = bool(row['banned']) if 'banned' in row.keys() else False
        if not is_banned:
            return {'banned': False, 'user': row_to_user(row)}
        ban_until = row['ban_until'] if 'ban_until' in row.keys() else None
        remaining = _remaining_seconds_until(ban_until, utc_now_dt=utc_now_dt)
        return {
            'banned': True,
            'user': row_to_user(row),
            'reason': (row['ban_reason'] if 'ban_reason' in row.keys() else '') or '',
            'ban_until': ban_until,
            'remaining_seconds': remaining,
            'permanent': remaining is None,
        }


def set_user_mute(user_id, username='', seconds=600, reason='', muted_by='', *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_iso: Callable[..., Any]):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号不存在'
    duration = max(1, min(int(seconds or 600), 60 * 60 * 24 * 30))
    now_dt = utc_now_dt()
    until = utc_iso(now_dt + timedelta(seconds=duration))
    now = utc_iso(now_dt)
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return None, '账号不存在'
        conn.execute(
            '''
            INSERT INTO muted_users (user_id, username, muted_until, reason, created_at, muted_by)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                muted_until=excluded.muted_until,
                reason=excluded.reason,
                created_at=excluded.created_at,
                muted_by=excluded.muted_by
            ''',
            (uid, str(username or row['username']), until, str(reason or '')[:300], now, str(muted_by or '')[:80]),
        )
        conn.commit()
        return {'user_id': uid, 'username': str(username or row['username']), 'muted_until': until}, None


def is_user_muted_db(user_id, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_now: Callable[..., Any]):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, None
    now = utc_now()
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM muted_users WHERE user_id = ?', (uid,)).fetchone()
        if row is None:
            return False, None
        until_dt = _parse_utc(row['muted_until'])
        if until_dt is None or until_dt <= utc_now_dt():
            conn.execute('DELETE FROM muted_users WHERE user_id = ?', (uid,))
            conn.commit()
            return False, None
        return True, {
            'user_id': uid,
            'username': row['username'],
            'muted_until': row['muted_until'],
            'reason': row['reason'],
            'muted_by': row['muted_by'],
            'checked_at': now,
        }


def list_active_mutes(limit=50, offset=0, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_now: Callable[..., Any]):
    """举报处理页禁言列表：只列生效中的（过期的就地清理，同读接口口径）。"""
    limit = max(1, min(int(limit or 50), 100))
    offset = max(0, int(offset or 0))
    now = utc_now()
    with get_db_connection() as conn:
        rows = conn.execute(
            '''
            SELECT * FROM muted_users WHERE muted_until > ?
            ORDER BY muted_until ASC LIMIT ? OFFSET ?
            ''',
            (now, limit, offset),
        ).fetchall()
        total = conn.execute(
            'SELECT COUNT(*) FROM muted_users WHERE muted_until > ?', (now,)
        ).fetchone()[0]
        items = []
        for row in rows:
            until_dt = _parse_utc(row['muted_until'])
            remaining = max(0, int((until_dt - utc_now_dt()).total_seconds())) if until_dt else 0
            items.append({
                'kind': 'mute',
                'key': f"mute:{row['user_id']}",
                'user_id': row['user_id'],
                'username': row['username'] or '',
                'reason': row['reason'] or '',
                'muted_by': row['muted_by'] or '',
                'created_at': row['created_at'],
                'muted_until': row['muted_until'],
                'remaining_seconds': remaining,
                'permanent': False,
            })
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset}


def clear_user_mute(user_id, *, get_db_connection: Callable[..., Any]):
    """提前解除禁言（举报处理页）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return 0
    with get_db_connection() as conn:
        cur = conn.execute('DELETE FROM muted_users WHERE user_id = ?', (uid,))
        conn.commit()
        return cur.rowcount


def list_reputation_ledger_entries(user_id, limit=20, *, get_db_connection: Callable[..., Any], safe_json_loads: Callable[..., Any]):
    """玩家最近信誉分变动（详情展示用，含原因码和关联对局）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    limit = max(1, min(int(limit or 20), 50))
    with get_db_connection() as conn:
        rows = conn.execute(
            '''
            SELECT id, delta, value_before, value_after, reason_code, match_id,
                   metadata_json, reputation_date, created_at
            FROM reputation_ledger WHERE user_id = ?
            ORDER BY created_at DESC, id DESC LIMIT ?
            ''',
            (uid, limit),
        ).fetchall()
        return [{
            'id': row['id'],
            'delta': int(row['delta'] or 0),
            'value_before': int(row['value_before'] or 0),
            'value_after': int(row['value_after'] or 0),
            'reason_code': row['reason_code'] or '',
            'match_id': row['match_id'],
            'metadata': safe_json_loads(row['metadata_json'], {}),
            'created_at': row['created_at'],
        } for row in rows]


def _row_to_report(row):
    if row is None:
        return None
    return {
        'id': row['id'],
        'reporter_user_id': row['reporter_user_id'],
        'reporter_username': row['reporter_username'],
        'target_user_id': row['target_user_id'],
        'target_username': row['target_username'],
        'object_type': row['object_type'],
        'object_id': row['object_id'],
        'category': row['category'],
        'reason_text': row['reason_text'],
        'status': row['status'],
        'risk_level': row['risk_level'],
        'created_at': row['created_at'],
        'resolved_at': row['resolved_at'],
        'resolved_by': row['resolved_by'],
        'resolution_note': row['resolution_note'],
    }


def _report_evidence_summary_from_items(evidence_items):
    summary = {}
    for ev in evidence_items or []:
        data = ev.get('data') if isinstance(ev, dict) else None
        if not isinstance(data, dict):
            continue
        ev_type = str(ev.get('evidence_type') or '')
        if ev_type == 'chat_context':
            message = data.get('message') or {}
            context = data.get('context') or []
            if isinstance(message, dict):
                summary['message'] = {
                    'id': message.get('id'),
                    'sender_name': message.get('sender_name') or message.get('sender_username') or '',
                    'message': message.get('message') or '',
                    'channel': message.get('channel') or '',
                    'room_id': message.get('room_id') or '',
                    'risk_level': message.get('risk_level') or 0,
                    'created_at': message.get('created_at') or '',
                }
            if isinstance(context, list):
                summary['context'] = [
                    {
                        'id': item.get('id'),
                        'sender_name': item.get('sender_name') or '',
                        'message': item.get('message') or '',
                        'channel': item.get('channel') or '',
                        'created_at': item.get('created_at') or '',
                    }
                    for item in context[:16]
                    if isinstance(item, dict)
                ]
        elif ev_type == 'match_summary' and 'match' not in summary:
            summary['match'] = data
        elif ev_type == 'active_room' and 'room' not in summary:
            summary['room'] = data
        elif ev_type == 'player_snapshot' and 'player' not in summary:
            summary['player'] = data
        elif ev_type == 'request' and 'request' not in summary:
            summary['request'] = data
    return summary


def _report_evidence_summary_for_conn(conn, report_id):
    rows = conn.execute(
        'SELECT evidence_type, data_json, created_at FROM report_evidence WHERE report_id = ? ORDER BY id ASC',
        (report_id,),
    ).fetchall()
    items = []
    for row in rows:
        try:
            data = json.loads(row['data_json'] or '{}')
        except Exception:
            data = {}
        items.append({'evidence_type': row['evidence_type'], 'data': data, 'created_at': row['created_at']})
    return _report_evidence_summary_from_items(items)


def create_report_entry(
    reporter_user_id,
    object_type,
    object_id,
    category,
    reason_text='',
    target_user_id=None,
    target_username='',
    risk_level=0,
    evidence=None, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_iso: Callable[..., Any]
):
    try:
        reporter_id = int(reporter_user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    now_dt = utc_now_dt()
    now = utc_iso(now_dt)
    ten_min_ago = utc_iso(now_dt - timedelta(minutes=10))
    day_ago = utc_iso(now_dt - timedelta(hours=24))
    object_type = str(object_type or '').strip()[:40]
    object_id = str(object_id or '').strip()[:120]
    category = str(category or '').strip()[:60]
    reason = str(reason_text or '').strip()[:300]
    if not object_type or not object_id or not category:
        return None, '举报对象不完整'
    try:
        target_id = int(target_user_id) if target_user_id not in (None, '') else None
    except (TypeError, ValueError):
        target_id = None
    with get_db_connection() as conn:
        reporter = conn.execute('SELECT * FROM users WHERE id = ?', (reporter_id,)).fetchone()
        if reporter is None:
            return None, '请先登录账号'
        if int(reporter['false_report_count'] or 0) >= 10:
            return None, '举报功能已被限制，请联系管理员'
        recent_10m = conn.execute(
            'SELECT COUNT(*) FROM reports WHERE reporter_user_id = ? AND created_at >= ?',
            (reporter_id, ten_min_ago),
        ).fetchone()[0]
        if recent_10m >= 5:
            return None, '举报过于频繁，请稍后再试'
        recent_day = conn.execute(
            'SELECT COUNT(*) FROM reports WHERE reporter_user_id = ? AND created_at >= ?',
            (reporter_id, day_ago),
        ).fetchone()[0]
        if recent_day >= 30:
            return None, '今日举报次数已达上限'
        duplicate = conn.execute(
            '''
            SELECT id FROM reports
            WHERE reporter_user_id = ? AND object_type = ? AND object_id = ? AND category = ? AND created_at >= ?
            LIMIT 1
            ''',
            (reporter_id, object_type, object_id, category, day_ago),
        ).fetchone()
        if duplicate is not None:
            return None, '24小时内不能重复举报同一对象'
        cur = conn.execute(
            '''
            INSERT INTO reports (
                reporter_user_id, reporter_username, target_user_id, target_username,
                object_type, object_id, category, reason_text, status, risk_level, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            ''',
            (
                reporter_id,
                reporter['username'],
                target_id,
                str(target_username or '')[:80],
                object_type,
                object_id,
                category,
                reason,
                int(risk_level or 0),
                now,
            ),
        )
        report_id = cur.lastrowid
        for item in evidence or []:
            if not isinstance(item, dict):
                continue
            conn.execute(
                'INSERT INTO report_evidence (report_id, evidence_type, data_json, created_at) VALUES (?, ?, ?, ?)',
                (
                    report_id,
                    str(item.get('evidence_type') or item.get('type') or 'context')[:60],
                    json.dumps(item.get('data') if 'data' in item else item, ensure_ascii=False),
                    now,
                ),
            )
        conn.commit()
        row = conn.execute('SELECT * FROM reports WHERE id = ?', (report_id,)).fetchone()
        return _row_to_report(row), None


def list_reports(status='pending', limit=50, offset=0, *, get_db_connection: Callable[..., Any]):
    limit = max(1, min(int(limit or 50), 100))
    offset = max(0, int(offset or 0))
    status_text = str(status or 'pending').strip().lower()
    where = ''
    params = []
    if status_text and status_text != 'all':
        where = 'WHERE status = ?'
        params.append(status_text)
    with get_db_connection() as conn:
        total = conn.execute(f'SELECT COUNT(*) FROM reports {where}', params).fetchone()[0]
        rows = conn.execute(
            f'SELECT * FROM reports {where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?',
            params + [limit, offset],
        ).fetchall()
        items = []
        for row in rows:
            item = _row_to_report(row)
            item['evidence_summary'] = _report_evidence_summary_for_conn(conn, row['id'])
            items.append(item)
        return {
            'items': items,
            'total': total,
            'limit': limit,
            'offset': offset,
            'has_more': offset + len(rows) < total,
        }


def get_report_detail(report_id, *, get_db_connection: Callable[..., Any], safe_json_loads: Callable[..., Any]):
    try:
        rid = int(report_id)
    except (TypeError, ValueError):
        return None
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM reports WHERE id = ?', (rid,)).fetchone()
        if row is None:
            return None
        evidence_rows = conn.execute('SELECT * FROM report_evidence WHERE report_id = ? ORDER BY id ASC', (rid,)).fetchall()
        actions = conn.execute('SELECT * FROM moderation_actions WHERE related_report_id = ? ORDER BY id ASC', (rid,)).fetchall()
        reporter_stats = conn.execute(
            '''
            SELECT
                SUM(CASE WHEN status = 'accepted' THEN 1 ELSE 0 END) AS accepted_count,
                SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END) AS rejected_count,
                SUM(CASE WHEN status = 'abusive' THEN 1 ELSE 0 END) AS abusive_count
            FROM reports WHERE reporter_user_id = ?
            ''',
            (row['reporter_user_id'],),
        ).fetchone()
        data = _row_to_report(row)
        data['evidence'] = [
            {
                'id': ev['id'],
                'evidence_type': ev['evidence_type'],
                'data': safe_json_loads(ev['data_json'], {}),
                'created_at': ev['created_at'],
            }
            for ev in evidence_rows
        ]
        data['evidence_summary'] = _report_evidence_summary_from_items(data['evidence'])
        data['actions'] = [
            {
                'id': action['id'],
                'admin_username': action['admin_username'],
                'target_user_id': action['target_user_id'],
                'target_username': action['target_username'],
                'action_type': action['action_type'],
                'reason': action['reason'],
                'duration_seconds': action['duration_seconds'],
                'created_at': action['created_at'],
                'expires_at': action['expires_at'],
            }
            for action in actions
        ]
        data['reporter_history'] = {
            'accepted': int(reporter_stats['accepted_count'] or 0),
            'rejected': int(reporter_stats['rejected_count'] or 0),
            'abusive': int(reporter_stats['abusive_count'] or 0),
        }
        return data


def resolve_report_entry(
    report_id,
    action,
    moderation_action='none',
    admin_username='',
    note='',
    duration_seconds=None,
    target_moderation_action=None,
    reporter_moderation_action=None, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_iso: Callable[..., Any], get_report_detail: Callable[..., Any]
):
    try:
        rid = int(report_id)
    except (TypeError, ValueError):
        return None, '举报不存在'
    action = str(action or '').strip().lower()
    moderation_action = str(moderation_action or 'none').strip().lower()
    target_moderation_action = str(target_moderation_action if target_moderation_action is not None else moderation_action or 'none').strip().lower()
    reporter_moderation_action = str(reporter_moderation_action if reporter_moderation_action is not None else 'none').strip().lower()
    status_map = {'accept': 'accepted', 'reject': 'rejected', 'abusive': 'abusive'}
    if action not in status_map:
        return None, '处理动作无效'
    valid_moderation_actions = {'none', 'warn', 'mute', 'ban', 'invalidate_match'}
    if moderation_action not in valid_moderation_actions or target_moderation_action not in valid_moderation_actions or reporter_moderation_action not in valid_moderation_actions:
        return None, '处罚动作无效'
    now_dt = utc_now_dt()
    now = utc_iso(now_dt)
    duration = int(duration_seconds or 0) if duration_seconds is not None else None
    if (moderation_action == 'warn' or target_moderation_action == 'warn' or reporter_moderation_action == 'warn') and not duration:
        duration = 60 * 60
    expires_at = utc_iso(now_dt + timedelta(seconds=max(1, duration))) if duration else None
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM reports WHERE id = ?', (rid,)).fetchone()
        if row is None:
            return None, '举报不存在'
        conn.execute(
            '''
            UPDATE reports
            SET status = ?, resolved_at = ?, resolved_by = ?, resolution_note = ?
            WHERE id = ?
            ''',
            (status_map[action], now, str(admin_username or '')[:80], str(note or '')[:500], rid),
        )
        if action == 'abusive':
            conn.execute(
                'UPDATE users SET false_report_count = COALESCE(false_report_count, 0) + 1 WHERE id = ?',
                (row['reporter_user_id'],),
            )

        def insert_moderation_action(target_user_id, target_username, action_type):
            action_type = str(action_type or 'none').strip().lower()
            if action_type == 'none':
                return
            action_expires_at = expires_at if action_type in {'mute', 'warn'} and duration else None
            conn.execute(
                '''
                INSERT INTO moderation_actions (
                    admin_username, target_user_id, target_username, action_type,
                    reason, duration_seconds, created_at, expires_at, related_report_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    str(admin_username or '')[:80],
                    target_user_id,
                    target_username,
                    action_type,
                    str(note or '')[:500],
                    duration,
                    now,
                    action_expires_at,
                    rid,
                ),
            )

        insert_moderation_action(row['target_user_id'], row['target_username'], target_moderation_action)
        insert_moderation_action(row['reporter_user_id'], row['reporter_username'], reporter_moderation_action)
        conn.commit()
    return get_report_detail(rid), None


def get_active_user_warnings(user_id, limit=3, *, get_db_connection: Callable[..., Any], utc_now: Callable[..., Any]):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    now = utc_now()
    with get_db_connection() as conn:
        rows = conn.execute(
            '''
            SELECT id, reason, created_at, expires_at, related_report_id
            FROM moderation_actions
            WHERE target_user_id = ?
              AND action_type = 'warn'
              AND expires_at IS NOT NULL
              AND expires_at > ?
            ORDER BY created_at DESC
            LIMIT ?
            ''',
            (uid, now, max(1, min(int(limit or 3), 10))),
        ).fetchall()
        return [
            {
                'id': row['id'],
                'message': row['reason'] or '请注意游戏内行为',
                'created_at': row['created_at'],
                'expires_at': row['expires_at'],
                'related_report_id': row['related_report_id'],
            }
            for row in rows
        ]


def list_active_moderation_records(kind='all', limit=50, offset=0, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_now: Callable[..., Any]):
    kind = str(kind or 'all').strip().lower()
    if kind not in {'all', 'account_ban', 'warning', 'mute'}:
        kind = 'all'
    limit = max(1, min(int(limit or 50), 100))
    offset = max(0, int(offset or 0))
    now = utc_now()
    items = []
    with get_db_connection() as conn:
        total_bans = 0
        total_warnings = 0
        total_mutes = 0
        if kind in {'all', 'account_ban'}:
            total_bans = int(conn.execute(
                '''
                SELECT COUNT(*) FROM users
                WHERE banned = 1 AND (ban_until IS NULL OR ban_until > ?)
                ''',
                (now,),
            ).fetchone()[0])
            rows = conn.execute(
                '''
                SELECT id, username, player_id, ban_reason, banned_at, ban_until
                FROM users
                WHERE banned = 1 AND (ban_until IS NULL OR ban_until > ?)
                ORDER BY COALESCE(banned_at, created_at) DESC, id DESC
                LIMIT ?
                ''',
                (now, limit + offset),
            ).fetchall()
            for row in rows:
                items.append({
                    'key': f'account_ban:{row["id"]}',
                    'kind': 'account_ban',
                    'id': int(row['id']),
                    'user_id': int(row['id']),
                    'username': row['username'] or '',
                    'player_id': row['player_id'] or '',
                    'reason': row['ban_reason'] or '',
                    'created_at': row['banned_at'],
                    'expires_at': row['ban_until'],
                    'remaining_seconds': _remaining_seconds_until(row['ban_until'], utc_now_dt=utc_now_dt),
                    'permanent': row['ban_until'] is None,
                    'related_report_id': None,
                })
        if kind in {'all', 'warning'}:
            total_warnings = int(conn.execute(
                '''
                SELECT COUNT(*) FROM moderation_actions
                WHERE action_type = 'warn' AND expires_at IS NOT NULL AND expires_at > ?
                ''',
                (now,),
            ).fetchone()[0])
            rows = conn.execute(
                '''
                SELECT ma.*, u.username AS current_username, u.player_id
                FROM moderation_actions AS ma
                LEFT JOIN users AS u ON u.id = ma.target_user_id
                WHERE ma.action_type = 'warn' AND ma.expires_at IS NOT NULL AND ma.expires_at > ?
                ORDER BY ma.created_at DESC, ma.id DESC
                LIMIT ?
                ''',
                (now, limit + offset),
            ).fetchall()
            for row in rows:
                items.append({
                    'key': f'warning:{row["id"]}',
                    'kind': 'warning',
                    'id': int(row['id']),
                    'user_id': row['target_user_id'],
                    'username': row['current_username'] or row['target_username'] or '',
                    'player_id': row['player_id'] or '',
                    'reason': row['reason'] or '',
                    'created_at': row['created_at'],
                    'expires_at': row['expires_at'],
                    'remaining_seconds': _remaining_seconds_until(row['expires_at'], utc_now_dt=utc_now_dt),
                    'permanent': False,
                    'admin_username': row['admin_username'] or '',
                    'related_report_id': row['related_report_id'],
                })
        if kind in {'all', 'mute'}:
            total_mutes = int(conn.execute(
                'SELECT COUNT(*) FROM muted_users WHERE muted_until > ?', (now,)
            ).fetchone()[0])
            rows = conn.execute(
                '''
                SELECT * FROM muted_users WHERE muted_until > ?
                ORDER BY created_at DESC, user_id DESC
                LIMIT ?
                ''',
                (now, limit + offset),
            ).fetchall()
            for row in rows:
                items.append({
                    'key': f'mute:{row["user_id"]}',
                    'kind': 'mute',
                    'id': int(row['user_id']),
                    'user_id': int(row['user_id']),
                    'username': row['username'] or '',
                    'player_id': '',
                    'reason': row['reason'] or '',
                    'created_at': row['created_at'],
                    'expires_at': row['muted_until'],
                    'remaining_seconds': _remaining_seconds_until(row['muted_until'], utc_now_dt=utc_now_dt),
                    'permanent': False,
                    'muted_by': row['muted_by'] or '',
                    'related_report_id': None,
                })
    items.sort(key=lambda item: (str(item.get('created_at') or ''), str(item.get('key') or '')), reverse=True)
    total = total_bans + total_warnings + total_mutes
    return {
        'items': items[offset:offset + limit],
        'total': total,
        'counts': {'account_ban': total_bans, 'warning': total_warnings, 'mute': total_mutes},
        'limit': limit,
        'offset': offset,
        'has_more': offset + limit < total,
    }


def update_user_warning(action_id, reason='', duration_seconds=3600, active=True, *, get_db_connection: Callable[..., Any], utc_now_dt: Callable[..., Any], utc_iso: Callable[..., Any]):
    try:
        action_id = int(action_id)
    except (TypeError, ValueError):
        return None, '警告不存在'
    reason_text = str(reason or '').strip()[:500]
    now_dt = utc_now_dt()
    try:
        duration = int(duration_seconds or 0)
    except (TypeError, ValueError):
        duration = 0
    duration = max(0, min(duration, 60 * 60 * 24 * 1000))
    if active and duration <= 0:
        return None, '警告必须设置有效时长'
    expires_at = utc_iso(now_dt + timedelta(seconds=duration)) if active else utc_iso(now_dt)
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM moderation_actions WHERE id = ? AND action_type = 'warn'",
            (action_id,),
        ).fetchone()
        if row is None:
            return None, '警告不存在'
        if not active and not reason_text:
            reason_text = str(row['reason'] or '').strip()[:500]
        conn.execute(
            '''
            UPDATE moderation_actions
            SET reason = ?, duration_seconds = ?, expires_at = ?
            WHERE id = ? AND action_type = 'warn'
            ''',
            (reason_text, duration, expires_at, action_id),
        )
        conn.commit()
        row = conn.execute(
            '''
            SELECT ma.*, u.username AS current_username, u.player_id
            FROM moderation_actions AS ma
            LEFT JOIN users AS u ON u.id = ma.target_user_id
            WHERE ma.id = ?
            ''',
            (action_id,),
        ).fetchone()
        return {
            'key': f'warning:{row["id"]}',
            'kind': 'warning',
            'id': int(row['id']),
            'user_id': row['target_user_id'],
            'username': row['current_username'] or row['target_username'] or '',
            'player_id': row['player_id'] or '',
            'reason': row['reason'] or '',
            'created_at': row['created_at'],
            'expires_at': row['expires_at'],
            'remaining_seconds': _remaining_seconds_until(row['expires_at'], utc_now_dt=utc_now_dt),
            'permanent': False,
            'admin_username': row['admin_username'] or '',
            'related_report_id': row['related_report_id'],
            'active': bool(active),
        }, None
