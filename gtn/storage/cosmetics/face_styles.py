"""Shared inventory and daily-shop persistence for eye and mouth styles."""

import json
import secrets
from collections.abc import Callable, Mapping
from sqlite3 import Connection, Row
from typing import Literal

import db

from gtn.storage.shop_selection import ShopTables, ensure_daily_shop_set, ensure_shop_user_state


OFFER_COUNT = 3
REFRESH_BASE_COST = 700
REFRESH_COST_STEP = 300

_Item = Mapping[str, str | int]
_Payload = dict[str, object]
_Result = tuple[_Payload | None, str | None]
_UserId = int | str


def _schema_statements(shop: str, inventory: str, shape: str) -> tuple[str, ...]:
    return (
        f'''
        CREATE TABLE IF NOT EXISTS {inventory} (
            user_id INTEGER NOT NULL,
            {shape} TEXT NOT NULL,
            acquired_source TEXT NOT NULL DEFAULT 'shop',
            acquired_ref TEXT,
            acquired_at TEXT NOT NULL,
            PRIMARY KEY(user_id, {shape}),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        ''',
        f'''
        CREATE TABLE IF NOT EXISTS {shop}_sets (
            set_id TEXT PRIMARY KEY,
            shop_date TEXT NOT NULL,
            scope_key TEXT NOT NULL,
            kind TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        ''',
        f'''
        CREATE TABLE IF NOT EXISTS {shop}_offers (
            set_id TEXT NOT NULL,
            slot INTEGER NOT NULL,
            {shape} TEXT NOT NULL,
            price INTEGER NOT NULL,
            PRIMARY KEY(set_id, slot)
        )
        ''',
        f'''
        CREATE TABLE IF NOT EXISTS {shop}_purchases (
            user_id INTEGER NOT NULL,
            set_id TEXT NOT NULL,
            slot INTEGER NOT NULL,
            acquired_at TEXT NOT NULL,
            PRIMARY KEY(user_id, set_id, slot)
        )
        ''',
        f'''
        CREATE TABLE IF NOT EXISTS {shop}_user_state (
            user_id INTEGER PRIMARY KEY,
            active_set_id TEXT NOT NULL,
            locked INTEGER NOT NULL DEFAULT 0,
            refresh_date TEXT NOT NULL,
            refresh_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        ''',
    )


def _spend_thorn_dew_conn(
    conn: Connection, user_id: int, cost: int, reason: str, source_type: str, source_id: str,
) -> str | None:
    user = conn.execute('SELECT * FROM users WHERE id = ? AND deleted_at IS NULL', (int(user_id),)).fetchone()
    if user is None:
        return '账号不存在'
    cost = max(0, int(cost))
    free_before = max(0, int(user['thorn_dew_free'] or 0))
    paid_before = max(0, int(user['thorn_dew_paid'] or 0))
    if free_before + paid_before < cost:
        return '荆露不足'
    free_spent = min(free_before, cost)
    paid_spent = cost - free_spent
    conn.execute(
        'UPDATE users SET thorn_dew_free = ?, thorn_dew_paid = ? WHERE id = ?',
        (free_before - free_spent, paid_before - paid_spent, int(user_id)),
    )
    conn.execute(
        """INSERT INTO user_currency_transactions (
               user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
               balance_free_after, balance_paid_after, admin_username, created_at
           ) VALUES (?, 'thorn_dew', ?, ?, ?, ?, ?, ?, ?, '', ?)""",
        (int(user_id), -free_spent, -paid_spent, reason, source_type, source_id,
         free_before - free_spent, paid_before - paid_spent, db.utc_now()),
    )
    return None


class FaceStyleShop:
    def __init__(
        self,
        kind: Literal['eye', 'mouth'],
        label: str,
        default_shape: str,
        catalog: tuple[_Item, ...],
        by_id: Mapping[str, _Item],
        base_shapes: frozenset[str],
        *,
        reprice_offers: Callable[[Connection], None] | None = None,
    ):
        self.kind = kind
        self.label = label
        self.default_shape = default_shape
        self.catalog = catalog
        self.by_id = by_id
        self.base_shapes = base_shapes
        self.reprice_offers = reprice_offers
        self.tables = {'eye': ShopTables.EYES, 'mouth': ShopTables.MOUTHS}[kind]
        self.shop = self.tables.value
        self.inventory = f'user_{kind}_styles'
        self.shape = f'{kind}_shape'
        self.owned_key = f'owned_{kind}_shapes'
        self.schema = _schema_statements(self.shop, self.inventory, self.shape)

    def ensure_schema(self, conn: Connection) -> None:
        for statement in self.schema:
            conn.execute(statement)
        if self.reprice_offers is not None:
            self.reprice_offers(conn)
        conn.commit()

    def list_owned(self, conn: Connection, user_id: _UserId) -> set[str]:
        self.ensure_schema(conn)
        rows = conn.execute(
            f'SELECT {self.shape} FROM {self.inventory} WHERE user_id = ?', (int(user_id),),
        ).fetchall()
        owned = {str(row[self.shape]) for row in rows if str(row[self.shape]) in self.by_id}
        return owned | set(self.base_shapes)

    def equipped(self, conn: Connection, user_id: _UserId) -> str:
        row = conn.execute(
            'SELECT skin_json FROM users WHERE id = ? AND deleted_at IS NULL', (int(user_id),),
        ).fetchone()
        if row is None:
            return self.default_shape
        shape = db.normalize_skin_config(row['skin_json'])[self.shape]
        return shape if shape in self.by_id else self.default_shape

    def _item_payload(self, item: _Item, owned: set[str], equipped: str) -> _Payload:
        shape = item[self.shape]
        return {
            self.shape: shape,
            'name': item['name'],
            'price': int(item['price']),
            'asset_url': item['asset_url'],
            'owned': shape in owned,
            'equipped': shape == equipped,
        }

    def payload(self, conn: Connection, user_id: _UserId) -> _Payload:
        owned = self.list_owned(conn, user_id)
        equipped = self.equipped(conn, user_id)
        return {
            'items': [self._item_payload(item, owned, equipped) for item in self.catalog],
            'equipped': equipped,
            self.owned_key: sorted(owned),
        }

    def _create_set(self, conn: Connection, shop_date: str, scope_key: str, kind: str) -> str:
        candidates = [
            {'skin_id': item[self.shape], 'price': item['price'], 'shop_weight': item['weight']}
            for item in self.catalog if int(item['weight']) > 0
        ]
        if len(candidates) < OFFER_COUNT:
            raise ValueError(f'可售{self.label}款式不足')
        set_id = f'{self.kind}:{shop_date}:{secrets.token_hex(8)}'
        now = db.utc_now()
        conn.execute(
            f'INSERT INTO {self.shop}_sets (set_id, shop_date, scope_key, kind, created_at) VALUES (?, ?, ?, ?, ?)',
            (set_id, shop_date, str(scope_key or '')[:80], kind, now),
        )
        for slot, row in enumerate(db._weighted_unique_skin_ids(candidates, OFFER_COUNT), start=1):
            conn.execute(
                f'INSERT INTO {self.shop}_offers (set_id, slot, {self.shape}, price) VALUES (?, ?, ?, ?)',
                (set_id, slot, row['skin_id'], max(0, int(row['price']))),
            )
        return set_id

    def _daily_set(self, conn: Connection, shop_date: str) -> str:
        return ensure_daily_shop_set(
            conn, shop_date, self.tables, offer_count=lambda: OFFER_COUNT, create_set=self._create_set,
        )

    def _user_state(self, conn: Connection, user_id: int, shop_date: str) -> Row:
        return ensure_shop_user_state(
            conn, user_id, shop_date, self.tables, ensure_global_set=self._daily_set, utc_now=lambda: db.utc_now(),
        )

    def get_shop(self, user_id: _UserId) -> _Result:
        uid = int(user_id)
        current = db._title_shop_now()
        shop_date = db._title_shop_date(current)
        with db.get_db_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.ensure_schema(conn)
            state = self._user_state(conn, uid, shop_date)
            active_set_id = str(state['active_set_id'] or '')
            refresh_count = max(0, int(state['refresh_count'] or 0))
            offers = conn.execute(
                f'SELECT slot, {self.shape}, price FROM {self.shop}_offers WHERE set_id = ? ORDER BY slot',
                (active_set_id,),
            ).fetchall()
            owned = self.list_owned(conn, uid)
            equipped = self.equipped(conn, uid)
            conn.commit()
        items = []
        for offer in offers:
            item = self.by_id.get(str(offer[self.shape]))
            if item is not None:
                items.append({'slot': int(offer['slot']), **self._item_payload(item, owned, equipped)})
        return {
            'set_id': active_set_id,
            'locked': bool(state['locked']),
            'refresh_cost': REFRESH_BASE_COST + refresh_count * REFRESH_COST_STEP,
            'refresh_count': refresh_count,
            'seconds_to_refresh': db._title_shop_seconds_to_refresh(current),
            'shop_date': shop_date,
            'equipped': equipped,
            self.owned_key: sorted(owned),
            'offers': items,
            'offer_count': OFFER_COUNT,
        }, None

    def refresh_shop(self, user_id: _UserId) -> _Result:
        uid = int(user_id)
        current = db._title_shop_now()
        shop_date = db._title_shop_date(current)
        with db.get_db_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.ensure_schema(conn)
            state = self._user_state(conn, uid, shop_date)
            refresh_count = max(0, int(state['refresh_count'] or 0))
            cost = REFRESH_BASE_COST + refresh_count * REFRESH_COST_STEP
            error = _spend_thorn_dew_conn(
                conn, uid, cost, f'刷新{self.label}商店（第{refresh_count + 1}次）',
                f'{self.shop}_refresh', f'{state["active_set_id"]}:refresh',
            )
            if error:
                conn.rollback()
                return None, error
            set_id = self._create_set(conn, shop_date, f'user:{uid}', 'manual')
            conn.execute(
                f'''INSERT INTO {self.shop}_user_state (
                        user_id, active_set_id, locked, refresh_date, refresh_count, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET active_set_id = excluded.active_set_id,
                        locked = excluded.locked, refresh_date = excluded.refresh_date,
                        refresh_count = excluded.refresh_count,
                        updated_at = excluded.updated_at''',
                (uid, set_id, int(state['locked'] or 0), shop_date, refresh_count + 1, db.utc_now()),
            )
            conn.commit()
        return self.get_shop(uid)

    def purchase_offer(self, user_id: _UserId, set_id: str | None, slot: int | str) -> _Result:
        try:
            uid = int(user_id)
            offer_slot = int(slot)
        except (TypeError, ValueError):
            return None, '商品不存在或已下架'
        current = db._title_shop_now()
        shop_date = db._title_shop_date(current)
        with db.get_db_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.ensure_schema(conn)
            state = self._user_state(conn, uid, shop_date)
            active_set_id = str(state['active_set_id'] or '')
            if str(set_id or '') != active_set_id:
                conn.rollback()
                return None, '商店内容已刷新，请按当前商品操作'
            offer = conn.execute(
                f'SELECT slot, {self.shape}, price FROM {self.shop}_offers WHERE set_id = ? AND slot = ?',
                (active_set_id, offer_slot),
            ).fetchone()
            shape = str(offer[self.shape]) if offer is not None else ''
            item = self.by_id.get(shape)
            if item is None:
                conn.rollback()
                return None, '商品不存在或已下架'
            purchased = conn.execute(
                f'SELECT 1 FROM {self.shop}_purchases WHERE user_id = ? AND set_id = ? AND slot = ?',
                (uid, active_set_id, offer_slot),
            ).fetchone()
            if purchased is not None:
                conn.rollback()
                return None, '本轮已购买该商品'
            already_owned = conn.execute(
                f'SELECT 1 FROM {self.inventory} WHERE user_id = ? AND {self.shape} = ?', (uid, shape),
            ).fetchone()
            if already_owned is not None:
                conn.rollback()
                return None, f'你已经拥有这款{self.label}了！'
            source_id = f'{active_set_id}:{offer_slot}'
            error = _spend_thorn_dew_conn(
                conn, uid, max(0, int(offer['price'] or 0)), f'购买{self.label}：{item["name"]}',
                f'{self.kind}_style_purchase', source_id,
            )
            if error:
                conn.rollback()
                return None, error
            now = db.utc_now()
            conn.execute(
                f"""INSERT INTO {self.inventory}
                    (user_id, {self.shape}, acquired_source, acquired_ref, acquired_at) VALUES (?, ?, 'shop', ?, ?)""",
                (uid, shape, source_id, now),
            )
            conn.execute(
                f'INSERT INTO {self.shop}_purchases (user_id, set_id, slot, acquired_at) VALUES (?, ?, ?, ?)',
                (uid, active_set_id, offer_slot, now),
            )
            conn.commit()
        return self.get_shop(uid)

    def equip(self, conn: Connection, user_id: _UserId, shape: object) -> str | None:
        shape = str(shape or '').strip().lower()
        if shape not in self.by_id:
            return f'未知{self.label}款式'
        if shape not in self.list_owned(conn, user_id):
            return f'尚未拥有这款{self.label}'
        row = conn.execute(
            'SELECT skin_json FROM users WHERE id = ? AND deleted_at IS NULL', (int(user_id),),
        ).fetchone()
        if row is None:
            return '请先登录账号'
        skin = db.normalize_skin_config(row['skin_json'])
        skin[self.shape] = shape
        conn.execute(
            'UPDATE users SET skin_json = ? WHERE id = ?',
            (json.dumps(skin, ensure_ascii=False, separators=(',', ':')), int(user_id)),
        )
        return None
