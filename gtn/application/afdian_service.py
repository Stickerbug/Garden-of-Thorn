# -*- coding: utf-8 -*-
"""爱发电赞助 → 累计实收金额称号（绑定码 + Webhook + query-order 补单）。

订单按 out_trade_no 幂等登记到 ``afdian_orders``。已确认与人工确认的订单按实收金额
累计：满 1 元发灰色「赞助者」，满 10 元发彩虹「大赞助者」。不再发放金露；
历史订单走同一同步函数补发称号，重复同步不会增加称号数量。

webhook 可能漏推：玩家在赞助页点「查询补单」（或管理员 ``afdian reconcile``），
用爱发电开放平台 ``query-order`` 拉最近订单，走同一条确认与称号同步路径。

爱发电开发者文档：https://guide.afdian.com/creator/developer.md
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

import db
from gtn.content.title_styles import parse_title_style

AFDIAN_API_BASE = 'https://afdian.com/api/open/'
BIND_CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'   # 去掉 I/O/0/1 防误读
BIND_CODE_LEN = 8
# 留言识别要扛住随意书写（反馈：前缀/后缀其他字符或空格、大小写混淆）：
# - 先 NFKC 归一（全角字母/数字 → 半角）再 upper()（小写 → 大写）；
# - 边界用 ASCII 字母数字的 lookaround 而不是 \b——\b 认为 CJK 也是"单词字符"，
#   "绑定码ABCD2345"这种紧贴中文的写法会匹配失败；改用 (?<![A-Z0-9]) / (?![A-Z0-9])
#   后紧贴中文、紧贴标点、带空格都能识别，而 9 位以上连续字母数字串仍不会误切。
BIND_CODE_RE = re.compile(r'(?<![A-Z0-9])([A-Z2-9]{8})(?![A-Z0-9])')
LEDGER_LIMIT = 20
REQUERY_MAX_PAGES = 5          # 补单/对账最多翻 5 页（每页 50 条）
PUBLIC_SPONSOR_PLANS = (
    {'plan_id': 'maimai-two', 'name': '请开发组打两把舞萌', 'price': '3.00', 'kind': 'sku'},
    {'plan_id': 'muse-dash', 'name': '为开发组购买喵斯快跑', 'price': '18.00', 'kind': 'sku'},
    {'plan_id': 'crazy-thursday', 'name': '请开发组吃一顿疯狂星期四', 'price': '50.00', 'kind': 'sku'},
    {'plan_id': 'custom', 'name': '自定义', 'price': '', 'kind': 'custom'},
)
SPONSOR_TITLE_TIERS = (
    {
        'id': 'afdian:sponsor', 'name': '赞助者', 'threshold_fen': 100,
        'color': '#808080', 'style': '',
    },
    {
        'id': 'afdian:major-sponsor', 'name': '大赞助者', 'threshold_fen': 1000,
        'color': '#FF3B30', 'style': '{rainbow}大赞助者{/}',
    },
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS afdian_plans (
    plan_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    dew_amount INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS afdian_skus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL DEFAULT '',
    sku_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    name_norm TEXT NOT NULL DEFAULT '',
    dew_amount INTEGER NOT NULL,
    price TEXT NOT NULL DEFAULT '',      -- 归一化价格（'3.00'）：无 SKU 明细订单按总价兜底
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_afdian_skus_plan ON afdian_skus(plan_id);
CREATE INDEX IF NOT EXISTS idx_afdian_skus_name ON afdian_skus(name_norm);
CREATE TABLE IF NOT EXISTS afdian_orders (
    out_trade_no TEXT PRIMARY KEY,
    afdian_user_id TEXT NOT NULL DEFAULT '',
    user_private_id TEXT NOT NULL DEFAULT '',
    plan_id TEXT NOT NULL DEFAULT '',
    plan_name TEXT NOT NULL DEFAULT '',
    month INTEGER NOT NULL DEFAULT 1,
    total_amount TEXT NOT NULL DEFAULT '0.00',
    show_amount TEXT NOT NULL DEFAULT '0.00',
    remark TEXT NOT NULL DEFAULT '',
    bind_code TEXT NOT NULL DEFAULT '',
    game_user_id INTEGER,
    dew_amount INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'unmatched',   -- credited / unmatched / unmapped / manual
    via TEXT NOT NULL DEFAULT 'webhook',        -- webhook / requery / admin
    order_created_at TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL,
    credited_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_afdian_orders_user ON afdian_orders(game_user_id);
CREATE INDEX IF NOT EXISTS idx_afdian_orders_bind ON afdian_orders(bind_code);
CREATE TABLE IF NOT EXISTS afdian_order_tombstones (
    out_trade_no TEXT PRIMARY KEY,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS afdian_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def ensure_schema(conn) -> None:
    conn.executescript(SCHEMA_SQL)
    # 增量列（生产库已建表后的迁移）：售卖订单的 SKU 明细存 JSON
    for table, column, decl in (
        ('afdian_orders', 'sku_json', "TEXT NOT NULL DEFAULT ''"),
        ('afdian_skus', 'price', "TEXT NOT NULL DEFAULT ''"),
    ):
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info({table})')]
        if column not in cols:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {decl}')
    conn.commit()


def _amount_fen(value: Any) -> int:
    """把订单金额安全转换为分，拒绝非数字、负数与非有限值。"""
    try:
        amount = Decimal(str(value or '0').strip())
        if not amount.is_finite() or amount < 0:
            return 0
        return max(0, int((amount * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)))
    except (InvalidOperation, TypeError, ValueError):
        return 0


def _money(fen: int) -> str:
    return f'{(Decimal(max(0, int(fen or 0))) / 100):.2f}'


def _sponsor_totals_conn(conn, user_id: Optional[int] = None) -> Dict[int, int]:
    sql = (
        "SELECT game_user_id, total_amount, show_amount FROM afdian_orders "
        "WHERE status IN ('credited', 'manual') AND game_user_id IS NOT NULL"
    )
    params: List[Any] = []
    if user_id is not None:
        sql += ' AND game_user_id = ?'
        params.append(int(user_id))
    totals: Dict[int, int] = {}
    for row in conn.execute(sql, params).fetchall():
        uid = int(row['game_user_id'])
        totals[uid] = totals.get(uid, 0) + _amount_fen(row['total_amount'] or row['show_amount'])
    return totals


def _ensure_sponsor_title_catalog_conn(conn) -> None:
    for tier in SPONSOR_TITLE_TIERS:
        if conn.execute(
            'SELECT 1 FROM title_catalog WHERE title_id = ?', (tier['id'],),
        ).fetchone() is not None:
            continue
        parent_revision_id = db._ensure_title_catalog_revision_state_conn(conn)
        before_snapshot = db._title_catalog_snapshot_conn(conn)
        style = parse_title_style(tier['style'] or tier['name'], fallback_color=tier['color'])
        db._upsert_title_catalog_conn(
            conn,
            tier['id'],
            tier['name'],
            tier['color'],
            source_type='afdian',
            source_ref='sponsor',
            purchasable=False,
            active=True,
            style=style,
            style_markup=tier['style'],
        )
        db._record_title_catalog_mutation_conn(
            conn,
            before_snapshot,
            parent_revision_id,
            actor={'username': 'system'},
            kind='afdian-sponsor-title',
            message=f'Create sponsor title {tier["id"]}',
        )


def _sync_sponsor_titles_conn(conn, user_id: int, total_fen: Optional[int] = None) -> List[str]:
    _ensure_sponsor_title_catalog_conn(conn)
    uid = int(user_id)
    if total_fen is None:
        total_fen = _sponsor_totals_conn(conn, uid).get(uid, 0)
    owned = {
        str(row['title_id'])
        for row in conn.execute(
            'SELECT title_id FROM user_titles WHERE user_id = ? AND quantity > 0', (uid,),
        ).fetchall()
    }
    granted = []
    for tier in SPONSOR_TITLE_TIERS:
        if total_fen < tier['threshold_fen'] or tier['id'] in owned:
            continue
        db._grant_user_title_conn(
            conn,
            uid,
            tier['id'],
            acquired_source='afdian',
            acquired_ref=f'cumulative_{tier["threshold_fen"]}',
            equip=False,
            allow_duplicate=False,
        )
        granted.append(str(tier['id']))
    return granted


def _sponsor_progress_conn(conn, user_id: int, total_fen: int) -> Dict[str, Any]:
    uid = int(user_id)
    owned = {
        str(row['title_id'])
        for row in conn.execute(
            'SELECT title_id FROM user_titles WHERE user_id = ? AND quantity > 0', (uid,),
        ).fetchall()
    }
    return {
        'total_fen': int(total_fen),
        'total_amount': _money(total_fen),
        'titles': [
            {
                'id': tier['id'],
                'name': tier['name'],
                'threshold_fen': tier['threshold_fen'],
                'threshold_amount': _money(tier['threshold_fen']),
                'owned': tier['id'] in owned,
            }
            for tier in SPONSOR_TITLE_TIERS
        ],
    }


def sponsor_progress(user_id: int) -> Dict[str, Any]:
    """同步当前玩家的历史称号，再返回页面所需的累计金额与称号进度。"""
    uid = int(user_id)
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        total_fen = _sponsor_totals_conn(conn, uid).get(uid, 0)
        granted = _sync_sponsor_titles_conn(conn, uid, total_fen=total_fen)
        progress = _sponsor_progress_conn(conn, uid, total_fen)
        progress['granted'] = granted
        conn.commit()
        return progress


def sync_all_sponsor_titles() -> Dict[str, int]:
    """启动时按历史订单补发；可重复执行，已有称号不会增加数量。"""
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        totals = _sponsor_totals_conn(conn)
        granted_users = 0
        granted_count = 0
        for uid, total_fen in totals.items():
            granted = _sync_sponsor_titles_conn(conn, uid, total_fen=total_fen)
            if granted:
                granted_users += 1
                granted_count += len(granted)
        conn.commit()
    return {'eligible_users': len(totals), 'granted_users': granted_users, 'granted_titles': granted_count}


def config() -> Dict[str, str]:
    """爱发电对接配置（生产放 /etc/gtn/shared.env；都为空时 webhook/补单禁用，
    兑换页仍可看绑定码与说明）。"""
    return {
        'user_id': str(os.environ.get('GTN_AFDIAN_USER_ID', '') or '').strip(),
        'token': str(os.environ.get('GTN_AFDIAN_TOKEN', '') or '').strip(),
        'webhook_secret': str(os.environ.get('GTN_AFDIAN_WEBHOOK_SECRET', '') or '').strip(),
    }


# ---------------------------------------------------------------- 绑定码

def bind_code_for(user_id: int) -> str:
    uid = int(user_id)
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        for _ in range(8):
            row = conn.execute(
                'SELECT afdian_bind_code FROM users WHERE id = ?', (uid,)).fetchone()
            current = str(row['afdian_bind_code'] or '').strip() if row else ''
            if current:
                return current
            code = ''.join(secrets.choice(BIND_CODE_ALPHABET) for _ in range(BIND_CODE_LEN))
            conn.execute(
                'UPDATE users SET afdian_bind_code = ? WHERE id = ? AND '
                "(afdian_bind_code IS NULL OR afdian_bind_code = '')", (code, uid))
            conn.commit()
            verify = conn.execute(
                'SELECT 1 FROM users WHERE afdian_bind_code = ? AND id = ?', (code, uid)).fetchone()
            if verify:
                return code
        raise RuntimeError('绑定码生成失败，请稍后重试')


def reset_bind_code(user_id: int) -> str:
    uid = int(user_id)
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        for _ in range(8):
            code = ''.join(secrets.choice(BIND_CODE_ALPHABET) for _ in range(BIND_CODE_LEN))
            cursor = conn.execute(
                'UPDATE users SET afdian_bind_code = ? WHERE id = ?', (code, uid))
            conn.commit()
            if cursor.rowcount:
                return code
        raise RuntimeError('绑定码重置失败，请稍后重试')


def extract_bind_code(remark: str) -> str:
    text = unicodedata.normalize('NFKC', str(remark or '')).upper()
    match = BIND_CODE_RE.search(text)
    return match.group(1) if match else ''


# ---------------------------------------------------------------- 入账（幂等核心）

def _plan_dew(conn, plan_id: str) -> Tuple[Optional[int], str]:
    if not plan_id:
        return None, ''
    row = conn.execute(
        'SELECT dew_amount, name FROM afdian_plans WHERE plan_id = ? AND active = 1',
        (str(plan_id),)).fetchone()
    if row is None:
        return None, ''
    return int(row['dew_amount'] or 0), str(row['name'] or '')


def _user_id_for_code(conn, code: str) -> Optional[int]:
    if not code:
        return None
    row = conn.execute('SELECT id FROM users WHERE afdian_bind_code = ?', (code,)).fetchone()
    return int(row['id']) if row else None


def _user_id_for_afdian_history(conn, afdian_user_id: str) -> Optional[int]:
    """老客自动认领：按月赞助的自动续费单**不带留言**（拿不到绑定码），但订单里有
    爱发电 user_id——该账号此前有一笔到账记录时，后续订单自动入同一游戏账号。"""
    if not afdian_user_id:
        return None
    row = conn.execute(
        'SELECT game_user_id FROM afdian_orders '
        'WHERE afdian_user_id = ? AND game_user_id IS NOT NULL '
        'ORDER BY credited_at DESC LIMIT 1',
        (str(afdian_user_id),)).fetchone()
    return int(row['game_user_id']) if row else None


def _sku_norm(name: str) -> str:
    return unicodedata.normalize('NFKC', str(name or '')).upper().strip()


def _parse_skus(order: Dict[str, Any]) -> List[Dict[str, Any]]:
    """售卖订单的价格方案明细（webhook 与 query-order 都在 sku_detail 数组里）。
    每项：{sku_id, name, count}；订阅订单通常没有这个字段。"""
    skus: List[Dict[str, Any]] = []
    for entry in (order.get('sku_detail') or []):
        if not isinstance(entry, dict):
            continue
        sku_id = str(entry.get('sku_id') or '').strip()
        name = str(entry.get('name') or '').strip()
        try:
            count = max(1, int(entry.get('count') or 1))
        except (TypeError, ValueError):
            count = 1
        if sku_id or name:
            skus.append({'sku_id': sku_id, 'name': name, 'count': count})
    return skus


def ingest_order(order: Dict[str, Any], *, via: str = 'webhook') -> Dict[str, Any]:
    """登记一条爱发电订单并尽量入账。返回 {status, out_trade_no, detail}。
    幂等：同一订单号只入账一次；unmapped/unmatched 的旧单在条件满足时补结。"""
    out_trade_no = str(order.get('out_trade_no') or '').strip()
    if not out_trade_no:
        return {'status': 'invalid', 'out_trade_no': '', 'detail': '缺少订单号'}
    status_code = int(order.get('status') or 0)
    if status_code != 2:
        return {'status': 'ignored', 'out_trade_no': out_trade_no,
                'detail': f'订单状态非交易成功（status={status_code}）'}
    plan_id = str(order.get('plan_id') or '').strip()
    month = max(1, int(order.get('month') or 1))
    remark = str(order.get('remark') or '').strip()
    code = extract_bind_code(remark)
    skus = _parse_skus(order)
    now = _now_iso()
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        conn.execute('BEGIN IMMEDIATE')
        tombstone = conn.execute(
            'SELECT reason FROM afdian_order_tombstones WHERE out_trade_no = ?',
            (out_trade_no,)).fetchone()
        if tombstone is not None:
            return {'status': 'ignored', 'out_trade_no': out_trade_no,
                    'detail': '???????????????'}
        game_user_id = _user_id_for_code(conn, code)
        # A previous, unsettled receipt may have come from an unsigned webhook.
        # Refresh its order fields before settlement, preserving an established
        # game account when the provider identity and binding code agree.
        saved = conn.execute(
            '''INSERT INTO afdian_orders (
                out_trade_no, afdian_user_id, user_private_id, plan_id, month,
                total_amount, show_amount, remark, bind_code, game_user_id,
                status, via, order_created_at, received_at, sku_json
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(out_trade_no) DO UPDATE SET
                   afdian_user_id=excluded.afdian_user_id,
                   user_private_id=excluded.user_private_id,
                   plan_id=excluded.plan_id,
                   plan_name='',
                   month=excluded.month,
                   total_amount=excluded.total_amount,
                   show_amount=excluded.show_amount,
                   remark=excluded.remark,
                   bind_code=excluded.bind_code,
                   game_user_id=CASE
                       WHEN afdian_orders.afdian_user_id=excluded.afdian_user_id
                           AND afdian_orders.bind_code=excluded.bind_code
                       THEN COALESCE(afdian_orders.game_user_id, excluded.game_user_id)
                       ELSE excluded.game_user_id
                   END,
                   order_created_at=excluded.order_created_at,
                   sku_json=excluded.sku_json
               WHERE afdian_orders.status NOT IN ('credited', 'manual')''',
            (out_trade_no,
             str(order.get('user_id') or ''), str(order.get('user_private_id') or ''),
             plan_id, month,
             str(order.get('total_amount') or '0.00'),
             str(order.get('show_amount') or '0.00'),
             remark, code, game_user_id,
             'pending', via, str(order.get('created_at') or ''), now,
             json.dumps(skus, separators=(',', ':'), ensure_ascii=False))).rowcount
        conn.commit()
        if not saved:
            return {'status': 'duplicate', 'out_trade_no': out_trade_no, 'detail': '已入账'}
    return _settle(out_trade_no, via=via)


def _sku_dew(conn, plan_id: str, sku_id: str, name: str) -> Tuple[Optional[int], str]:
    """Resolve a sale SKU by exact ID first, then by normalized current name."""
    plan = str(plan_id or '')
    row = None
    if sku_id:
        row = conn.execute(
            'SELECT id, dew_amount, name, name_norm, sku_id FROM afdian_skus '
            'WHERE active = 1 AND sku_id = ? AND (plan_id = ? OR plan_id = "") '
            'ORDER BY (plan_id = ?) DESC LIMIT 1',
            (str(sku_id), plan, plan)).fetchone()
    if row is None and name:
        # The displayed name is authoritative when an older data migration left
        # name_norm behind. Keep the legacy field as a compatible fallback.
        target_norm = _sku_norm(name)
        candidates = conn.execute(
            'SELECT id, dew_amount, name, name_norm, sku_id FROM afdian_skus '
            'WHERE active = 1 AND (plan_id = ? OR plan_id = "") '
            'ORDER BY (plan_id = ?) DESC, id ASC',
            (plan, plan)).fetchall()
        for candidate in candidates:
            if target_norm in {
                _sku_norm(candidate['name']),
                _sku_norm(candidate['name_norm']),
            }:
                row = candidate
                break
    if row is None:
        return None, ''
    learned = str(row['sku_id'] or '')
    updates = []
    params = []
    if sku_id and not learned:
        updates.append('sku_id = ?')
        params.append(str(sku_id))
    current_name_norm = _sku_norm(row['name'])
    if _sku_norm(row['name_norm']) != current_name_norm:
        updates.append('name_norm = ?')
        params.append(current_name_norm)
    if updates:
        params.extend([_now_iso(), int(row['id'])])
        conn.execute(
            f"UPDATE afdian_skus SET {', '.join(updates)}, updated_at = ? WHERE id = ?",
            params)
        conn.commit()
    return int(row['dew_amount'] or 0), str(row['name'] or '')

def _settle(out_trade_no: str, *, via: str) -> Dict[str, Any]:
    """确认订单并在同一事务内同步累计赞助称号，不发放任何货币。"""
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute(
            'SELECT * FROM afdian_orders WHERE out_trade_no = ?', (out_trade_no,)).fetchone()
        if row is None:
            conn.rollback()
            return {'status': 'missing', 'out_trade_no': out_trade_no, 'detail': '订单不存在'}
        if str(row['status']) in {'credited', 'manual'}:
            conn.rollback()
            return {'status': 'duplicate', 'out_trade_no': out_trade_no, 'detail': '已确认'}
        game_user_id = row['game_user_id']
        if game_user_id is None:
            game_user_id = _user_id_for_code(conn, str(row['bind_code'] or ''))
        if game_user_id is None:
            game_user_id = _user_id_for_afdian_history(conn, str(row['afdian_user_id'] or ''))
        try:
            sku_entries = json.loads(row['sku_json'] or '[]')
        except Exception:
            sku_entries = []
        amount_key = _price_key(row['total_amount'])
        label = next(
            (plan['name'] for plan in PUBLIC_SPONSOR_PLANS if plan['price'] and plan['price'] == amount_key),
            '',
        )
        label = label or str(row['plan_name'] or row['plan_id'] or '自定义')
        if label == 'custom':
            label = '自定义'
        if sku_entries:
            sku_labels = []
            for entry in sku_entries:
                name = str(entry.get('name') or entry.get('sku_id') or '').strip()
                if name:
                    sku_labels.append(f'{name}×{max(1, int(entry.get("count") or 1))}')
            label = '+'.join(sku_labels) or label
        if game_user_id is None:
            conn.execute(
                "UPDATE afdian_orders SET status='unmatched', plan_name=? WHERE out_trade_no=?",
                (label, out_trade_no))
            conn.commit()
            return {'status': 'unmatched', 'out_trade_no': out_trade_no,
                    'detail': f"留言里没有可识别的绑定码（remark={row['remark']!r}）"}
        amount_fen = _amount_fen(row['total_amount'] or row['show_amount'])
        if amount_fen <= 0:
            conn.execute(
                "UPDATE afdian_orders SET status='unmapped', plan_name=?, game_user_id=? "
                "WHERE out_trade_no=?",
                (label, int(game_user_id), out_trade_no))
            conn.commit()
            return {'status': 'unmapped', 'out_trade_no': out_trade_no, 'detail': '订单金额无效'}
        conn.execute(
            "UPDATE afdian_orders SET status='credited', game_user_id=?, dew_amount=0, "
            "plan_name=?, credited_at=?, via=? WHERE out_trade_no=?",
            (int(game_user_id), label, _now_iso(), via, out_trade_no))
        try:
            granted = _sync_sponsor_titles_conn(conn, int(game_user_id))
        except Exception as exc:
            conn.rollback()
            return {'status': 'error', 'out_trade_no': out_trade_no, 'detail': str(exc)}
        conn.commit()
    return {
        'status': 'credited',
        'out_trade_no': out_trade_no,
        'user_id': int(game_user_id),
        'amount_fen': amount_fen,
        'total_amount': _money(amount_fen),
        'titles_granted': granted,
    }


# ---------------------------------------------------------------- 开放平台 API（补单/对账）

def api_sign(params_json: str, ts: int, user_id: str, token: str) -> str:
    """官方签名：md5(token + 'params' + params + 'ts' + ts + 'user_id' + user_id)，
    无分隔符。文档示例：token=123、params={"a":333}、ts=1624339905、user_id=abc
    → a4acc28b81598b7e5d84ebdc3e91710c。"""
    raw = f"{token}params{params_json}ts{ts}user_id{user_id}"
    return hashlib.md5(raw.encode('utf-8')).hexdigest()


def _api_post(path: str, params: Dict[str, Any], *, timeout: float = 10.0) -> Dict[str, Any]:
    cfg = config()
    if not (cfg['user_id'] and cfg['token']):
        raise RuntimeError('爱发电 API 未配置（GTN_AFDIAN_USER_ID / GTN_AFDIAN_TOKEN）')
    ts = int(datetime.now(timezone.utc).timestamp())
    params_json = json.dumps(params, separators=(',', ':'), ensure_ascii=False)
    form = urllib.parse.urlencode({
        'user_id': cfg['user_id'],
        'params': params_json,
        'ts': ts,
        'sign': api_sign(params_json, ts, cfg['user_id'], cfg['token']),
    }).encode('utf-8')
    request = urllib.request.Request(
        AFDIAN_API_BASE + path, data=form,
        headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8'))


def webhook_route_matches(route_key: str) -> bool:
    legacy_route = os.environ.get('GTN_AFDIAN_WEBHOOK_LEGACY_ROUTE', '').strip()
    return any(
        value and secrets.compare_digest(route_key.encode(), value.encode())
        for value in (config()['webhook_secret'], legacy_route)
    )


def ingest_webhook_order(out_trade_no: str) -> Dict[str, Any] | None:
    """Use the unsigned notification only to select an order at Afdian."""
    response = _api_post('query-order', {'out_trade_no': out_trade_no}, timeout=5.0)
    if int(response.get('ec') or 0) != 200:
        raise RuntimeError('Afdian order verification failed')
    orders = (response.get('data') or {}).get('list') or []
    matches = [
        order for order in orders
        if isinstance(order, dict) and order.get('out_trade_no') == out_trade_no
    ]
    if len(matches) != 1:
        return None
    return ingest_order(matches[0], via='webhook')


def requery_recent(pages: int = 2) -> Dict[str, Any]:
    """拉最近的订单（默认 2 页 = 100 条）走同一入账路径；返回逐条结果摘要。
    漏推的 webhook、以及配置了方案映射后待补的 unmapped 单都在这里补上。"""
    cfg = config()
    if not (cfg['user_id'] and cfg['token']):
        return {'ok': False, 'error': '爱发电 API 未配置'}
    pages = max(1, min(int(pages or 2), REQUERY_MAX_PAGES))
    summary: List[Dict[str, Any]] = []
    for page in range(1, pages + 1):
        data = _api_post('query-order', {'page': page})
        if int(data.get('ec') or 0) != 200:
            return {'ok': False, 'error': f"query-order 第 {page} 页失败：{data.get('em')}"}
        payload = data.get('data') or {}
        for order in (payload.get('list') or []):
            summary.append(ingest_order(order, via='requery'))
        if page >= int(payload.get('total_page') or 1):
            break
    counted: Dict[str, int] = {}
    for item in summary:
        key = str(item.get('status') or '?')
        counted[key] = counted.get(key, 0) + 1
    return {'ok': True, 'total': len(summary), 'counted': counted, 'items': summary}


# ---------------------------------------------------------------- 查询 / 管理端

def ledger_for_user(user_id: int, limit: int = LEDGER_LIMIT) -> List[Dict[str, Any]]:
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            'SELECT * FROM afdian_orders WHERE game_user_id = ? '
            'ORDER BY received_at DESC LIMIT ?', (int(user_id), int(limit))).fetchall()
        return [dict(row) for row in rows]


def public_plans() -> List[Dict[str, Any]]:
    """固定赞助档位；旧金露映射不再影响页面或订单金额。"""
    return [dict(plan) for plan in PUBLIC_SPONSOR_PLANS]


def get_page_url() -> str:
    """作者的爱发电主页链接（兑换页/商店面板的「前往爱发电赞助」入口）。"""
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT value FROM afdian_settings WHERE key = 'page_url'").fetchone()
        return str(row['value'] or '') if row else ''


def admin_set_page_url(url: str) -> Dict[str, Any]:
    """设置/清除爱发电主页链接；只收 afdian.com 域名，空串=清除。"""
    raw = str(url or '').strip()
    if raw:
        if '://' not in raw:
            raw = 'https://' + raw
        parsed = urllib.parse.urlparse(raw)
        host = str(parsed.hostname or '').lower()
        if not host.endswith('afdian.com'):
            return {'ok': False, 'error': '链接必须是爱发电（afdian.com）的地址'}
        raw = 'https://' + host + parsed.path.rstrip('/') + (('?' + parsed.query) if parsed.query else '')
    now = _now_iso()
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        conn.execute(
            """INSERT INTO afdian_settings (key, value, updated_at) VALUES ('page_url', ?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (raw, now))
        conn.commit()
    return {'ok': True, 'page_url': raw}


def _price_key(value: Any) -> str:
    """价格归一成 '3.00' 形式，写库与匹配都用同一口径。"""
    try:
        return '%.2f' % float(str(value or '').strip().replace(',', '.'))
    except (TypeError, ValueError):
        return ''


def _dew_for_amount(conn, amount: Any) -> Tuple[Optional[int], str]:
    """无 SKU 明细订单的兜底：按订单总价精确匹配 SKU 档价格（¥3→800 这类
    固定价售卖项）。匹配不上返回 (None, '')，单子安全挂起等人工。"""
    key = _price_key(amount)
    if not key:
        return None, ''
    row = conn.execute(
        "SELECT dew_amount, name, price FROM afdian_skus "
        "WHERE active = 1 AND price <> ''").fetchall()
    for candidate in row:
        if _price_key(candidate['price']) == key:
            return int(candidate['dew_amount'] or 0), str(candidate['name'] or '')
    return None, ''


def admin_set_sku(dew_amount: int, name: str, plan_id: str = '', sku_id: str = '',
                  price: str = '') -> Dict[str, Any]:
    """价格方案（SKU）级映射：按名称（归一）或 sku_id 命中；plan_id 空 = 全局。
    price 为该档售价（'3' 或 '3.00'），供无 SKU 明细订单按总价兜底；不传则保留原值。"""
    dew = max(0, int(dew_amount or 0))
    name = str(name or '').strip()
    name_norm = _sku_norm(name)
    sku_id = str(sku_id or '').strip()
    plan_id = str(plan_id or '').strip()
    price_key = _price_key(price)
    if dew <= 0 or not (name_norm or sku_id):
        return {'ok': False, 'error': '需要正数荆露与（名称或 sku_id）至少其一'}
    now = _now_iso()
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        if sku_id:
            existing = conn.execute(
                'SELECT id FROM afdian_skus WHERE sku_id = ? AND (plan_id = ? OR plan_id = "")',
                (sku_id, plan_id)).fetchone()
        else:
            existing = conn.execute(
                'SELECT id FROM afdian_skus WHERE name_norm = ? AND (plan_id = ? OR plan_id = "")',
                (name_norm, plan_id)).fetchone()
        if existing is not None:
            conn.execute(
                'UPDATE afdian_skus SET dew_amount = ?, name = ?, name_norm = ?, '
                'sku_id = CASE WHEN ? <> "" THEN ? ELSE sku_id END, '
                'price = CASE WHEN ? <> "" THEN ? ELSE price END, '
                'updated_at = ? WHERE id = ?',
                (dew, name, name_norm, sku_id, sku_id, price_key, price_key, now, int(existing['id'])))
        else:
            conn.execute(
                '''INSERT INTO afdian_skus (plan_id, sku_id, name, name_norm, dew_amount,
                                            price, active, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,1,?,?)''',
                (plan_id, sku_id, name, name_norm, dew, price_key, now, now))
        conn.commit()
    requery_recent(pages=1)
    return {'ok': True, 'name': name, 'dew_amount': dew, 'price': price_key}


def admin_list_skus() -> List[Dict[str, Any]]:
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            'SELECT plan_id, sku_id, name, dew_amount, price, active FROM afdian_skus '
            'ORDER BY dew_amount ASC').fetchall()
        return [dict(row) for row in rows]


def admin_set_plan(plan_id: str, dew_amount: int, name: str = '') -> Dict[str, Any]:
    """订阅方案映射；荆露数 0 = 停用该方案（active=0，订单走别的映射或挂起）。"""
    plan_id = str(plan_id or '').strip()
    dew = max(0, int(dew_amount or 0))
    if not plan_id:
        return {'ok': False, 'error': '缺少 plan_id'}
    now = _now_iso()
    active = 1 if dew > 0 else 0
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        conn.execute(
            '''INSERT INTO afdian_plans (plan_id, name, dew_amount, active, created_at, updated_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(plan_id) DO UPDATE SET
                 name=excluded.name, dew_amount=excluded.dew_amount,
                 active=excluded.active, updated_at=excluded.updated_at''',
            (plan_id, str(name or ''), dew, active, now, now))
        conn.commit()
    # 配置/修改映射后顺手把待补的 unmapped 单结掉（未配置 API 时只是拉不到，无副作用）
    if active:
        requery_recent(pages=2)
    return {'ok': True, 'plan_id': plan_id, 'dew_amount': dew, 'active': active}


def admin_list_plans() -> List[Dict[str, Any]]:
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT * FROM afdian_plans ORDER BY dew_amount ASC').fetchall()
        return [dict(row) for row in rows]


def admin_list_orders(limit: int = 20) -> List[Dict[str, Any]]:
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            'SELECT * FROM afdian_orders ORDER BY received_at DESC LIMIT ?',
            (max(1, min(int(limit or 20), 100)),)).fetchall()
        return [dict(row) for row in rows]


def admin_credit(out_trade_no: str, user_id: int, reason: str = '') -> Dict[str, Any]:
    """人工确认赞助订单，只累计实收金额并同步称号，不发放金露。"""
    out_trade_no = str(out_trade_no or '').strip()
    if not out_trade_no:
        return {'ok': False, 'error': '需要订单号'}
    with db.get_db_connection() as conn:
        ensure_schema(conn)
        row = conn.execute(
            'SELECT total_amount FROM afdian_orders WHERE out_trade_no = ?', (out_trade_no,),
        ).fetchone()
        if row is None:
            return {'ok': False, 'error': '订单不存在'}
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(
            "UPDATE afdian_orders SET status='manual', game_user_id=?, dew_amount=0, "
            "credited_at=?, via='admin' WHERE out_trade_no=?",
            (int(user_id), _now_iso(), out_trade_no))
        try:
            granted = _sync_sponsor_titles_conn(conn, int(user_id))
        except Exception as exc:
            conn.rollback()
            return {'ok': False, 'error': str(exc)}
        conn.commit()
    return {
        'ok': True,
        'out_trade_no': out_trade_no,
        'total_amount': _money(_amount_fen(row['total_amount'])),
        'titles_granted': granted,
        'reason': str(reason or ''),
    }
