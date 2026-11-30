"""SQLite title-shop inventory and purchases with host-supplied clocks and hooks."""

from collections.abc import Callable, Iterable
from datetime import datetime
from sqlite3 import Connection, Row
from typing import Protocol


_Payload = dict[str, object]
_Result = tuple[_Payload | None, str | None]
_Connect = Callable[[], Connection]
_ShopNow = Callable[[], datetime]
_ShopDate = Callable[[datetime], str]
_Timestamp = Callable[[], str]
_OfferCount = Callable[[], int]
_CreateSet = Callable[[Connection, str, str, str], str]
_EnsureGlobalSet = Callable[[Connection, str], str]
_EnsureUserState = Callable[[Connection, int, str], Row]
_Balance = Callable[[Row | None], dict[str, int]]


class _UniformChooser(Protocol):
    def uniform(self, a: float, b: float, /) -> float: ...


class _ShopPayload(Protocol):
    def __call__(self, conn: Connection, user_id: int, state: Row, /, *, now: datetime) -> _Payload: ...


class _GrantTitle(Protocol):
    def __call__(
        self, conn: Connection, user_id: int, title_id: str, /, *,
        acquired_source: str, acquired_ref: str, quantity: int, allow_duplicate: bool,
    ) -> str: ...


def _weighted_unique_title_ids(
    rows: Iterable[Row], count: int, *, new_chooser: Callable[[], _UniformChooser],
) -> list[Row]:
    pool = [row for row in rows if max(0, int(row['shop_weight'] or 0)) > 0]
    chosen = []
    chooser = new_chooser()
    while pool and len(chosen) < count:
        total = sum(max(0, int(row['shop_weight'] or 0)) for row in pool)
        pick = chooser.uniform(0, total)
        cursor = 0.0
        selected_index = len(pool) - 1
        for index, row in enumerate(pool):
            cursor += max(0, int(row['shop_weight'] or 0))
            if pick <= cursor:
                selected_index = index
                break
        chosen.append(pool.pop(selected_index))
    return chosen


def _create_title_shop_set_conn(
    conn: Connection, shop_date: str, scope_key: str | None, kind: str, *,
    offer_count: _OfferCount, token_hex: Callable[[int], str], utc_now: _Timestamp,
    weighted_unique_title_ids: Callable[[Iterable[Row], int], list[Row]],
) -> str:
    catalog = conn.execute(
        '''
        SELECT title_id, price_free, shop_weight
        FROM title_catalog
        WHERE active = 1 AND purchasable = 1 AND shop_weight > 0
        ORDER BY title_id
        ''',
    ).fetchall()
    if len(catalog) < offer_count():
        raise ValueError('可售称号不足，无法刷新商店')
    suffix = token_hex(8)
    set_id = f'{kind}:{shop_date}:{suffix}'
    now = utc_now()
    conn.execute(
        'INSERT INTO title_shop_sets (set_id, shop_date, scope_key, kind, created_at) VALUES (?, ?, ?, ?, ?)',
        (set_id, shop_date, str(scope_key or '')[:80], kind, now),
    )
    for slot, row in enumerate(weighted_unique_title_ids(catalog, offer_count()), start=1):
        conn.execute(
            'INSERT INTO title_shop_offers (set_id, slot, title_id, price) VALUES (?, ?, ?, ?)',
            (set_id, slot, row['title_id'], max(0, int(row['price_free'] or 0))),
        )
    return set_id


def _ensure_global_title_shop_set_conn(
    conn: Connection, shop_date: str, *, offer_count: _OfferCount, create_set: _CreateSet,
) -> str:
    row = conn.execute(
        '''
        SELECT set_id FROM title_shop_sets
        WHERE shop_date = ? AND scope_key = 'global' AND kind = 'daily'
        ORDER BY created_at ASC LIMIT 1
        ''',
        (shop_date,),
    ).fetchone()
    if row is not None:
        count = conn.execute(
            'SELECT COUNT(*) AS count FROM title_shop_offers WHERE set_id = ?',
            (row['set_id'],),
        ).fetchone()['count']
        if int(count or 0) == offer_count():
            return str(row['set_id'])
    return create_set(conn, shop_date, 'global', 'daily')


def _ensure_title_shop_user_state_conn(
    conn: Connection, user_id: int | str, shop_date: str, *,
    ensure_global_set: _EnsureGlobalSet, utc_now: _Timestamp,
) -> Row:
    uid = int(user_id)
    global_set_id = ensure_global_set(conn, shop_date)
    row = conn.execute(
        'SELECT * FROM title_shop_user_state WHERE user_id = ?',
        (uid,),
    ).fetchone()
    now = utc_now()
    if row is None:
        conn.execute(
            '''
            INSERT INTO title_shop_user_state (
                user_id, active_set_id, locked, refresh_date, refresh_count, updated_at
            ) VALUES (?, ?, 0, ?, 0, ?)
            ''',
            (uid, global_set_id, shop_date, now),
        )
        return conn.execute('SELECT * FROM title_shop_user_state WHERE user_id = ?', (uid,)).fetchone()

    active_set_id = str(row['active_set_id'] or '')
    locked = bool(row['locked'])
    refresh_date = str(row['refresh_date'] or '')
    refresh_count = max(0, int(row['refresh_count'] or 0))
    active = conn.execute(
        'SELECT shop_date FROM title_shop_sets WHERE set_id = ?',
        (active_set_id,),
    ).fetchone() if active_set_id else None
    if refresh_date != shop_date:
        refresh_date = shop_date
        refresh_count = 0
    if not locked and (active is None or str(active['shop_date'] or '') != shop_date):
        active_set_id = global_set_id
    elif active is None:
        active_set_id = global_set_id
    conn.execute(
        '''
        UPDATE title_shop_user_state
        SET active_set_id = ?, refresh_date = ?, refresh_count = ?, updated_at = ?
        WHERE user_id = ?
        ''',
        (active_set_id, refresh_date, refresh_count, now, uid),
    )
    return conn.execute('SELECT * FROM title_shop_user_state WHERE user_id = ?', (uid,)).fetchone()


def _title_shop_payload_conn(
    conn: Connection, user_id: int | str, state: Row, now: datetime | None = None, *,
    shop_now: _ShopNow, shop_date_for: _ShopDate, seconds_to_refresh: Callable[[datetime], int],
    title_row_payload: Callable[[Row], _Payload], thorn_dew_payload: _Balance,
    offer_count: _OfferCount, refresh_base_cost: Callable[[], int], refresh_cost_step: Callable[[], int],
) -> _Payload:
    uid = int(user_id)
    current = now or shop_now()
    shop_date = shop_date_for(current)
    set_id = str(state['active_set_id'] or '')
    rows = conn.execute(
        '''
        SELECT o.slot, o.price, o.title_id, c.*, s.kind, s.shop_date,
               ut.quantity AS owned_quantity,
               CASE WHEN p.slot IS NULL THEN 0 ELSE 1 END AS purchased
        FROM title_shop_offers o
        JOIN title_catalog c ON c.title_id = o.title_id
        JOIN title_shop_sets s ON s.set_id = o.set_id
        LEFT JOIN user_titles ut ON ut.user_id = ? AND ut.title_id = o.title_id
        LEFT JOIN title_shop_purchases p
          ON p.user_id = ? AND p.set_id = o.set_id AND p.slot = o.slot
        WHERE o.set_id = ?
        ORDER BY o.slot ASC
        ''',
        (uid, uid, set_id),
    ).fetchall()
    offers = []
    for row in rows:
        item = title_row_payload(row)
        item.update({
            'slot': int(row['slot']),
            'price': max(0, int(row['price'] or 0)),
            'owned_quantity': max(0, int(row['owned_quantity'] or 0)),
            'purchased': bool(row['purchased']),
        })
        offers.append(item)
    balance_row = conn.execute(
        'SELECT thorn_dew_free, thorn_dew_paid FROM users WHERE id = ?',
        (uid,),
    ).fetchone()
    refresh_count = max(0, int(state['refresh_count'] or 0))
    return {
        'shop_date': shop_date,
        'set_id': set_id,
        'set_kind': str(rows[0]['kind'] or '') if rows else '',
        'set_date': str(rows[0]['shop_date'] or '') if rows else shop_date,
        'offers': offers,
        'offer_count': offer_count(),
        'locked': bool(state['locked']),
        'refresh_count': refresh_count,
        'refresh_cost': refresh_base_cost() + refresh_count * refresh_cost_step(),
        'seconds_to_daily_refresh': seconds_to_refresh(current),
        'balance': thorn_dew_payload(balance_row),
    }


def get_user_title_shop(
    user_id: int | str, *, shop_now: _ShopNow, shop_date_for: _ShopDate, connect: _Connect,
    ensure_user_state: _EnsureUserState, shop_payload: _ShopPayload,
) -> _Result:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号不存在'
    current = shop_now()
    shop_date = shop_date_for(current)
    with connect() as conn:
        user = conn.execute('SELECT id FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            return None, '账号不存在'
        state = ensure_user_state(conn, uid, shop_date)
        conn.commit()
        return shop_payload(conn, uid, state, now=current), None


def refresh_user_title_shop(
    user_id: int | str, *, shop_now: _ShopNow, shop_date_for: _ShopDate, connect: _Connect,
    ensure_user_state: _EnsureUserState, shop_payload: _ShopPayload, create_set: _CreateSet,
    thorn_dew_payload: _Balance, utc_now: _Timestamp,
    refresh_base_cost: Callable[[], int], refresh_cost_step: Callable[[], int],
) -> _Result:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号不存在'
    current = shop_now()
    shop_date = shop_date_for(current)
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        state = ensure_user_state(conn, uid, shop_date)
        refresh_count = max(0, int(state['refresh_count'] or 0))
        cost = refresh_base_cost() + refresh_count * refresh_cost_step()
        user = conn.execute('SELECT * FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            conn.rollback()
            return None, '账号不存在'
        balance = thorn_dew_payload(user)
        if balance['total'] < cost:
            conn.rollback()
            return None, '荆露不足'
        free_spent = min(balance['free'], cost)
        paid_spent = cost - free_spent
        free_after = balance['free'] - free_spent
        paid_after = balance['paid'] - paid_spent
        conn.execute(
            'UPDATE users SET thorn_dew_free = ?, thorn_dew_paid = ? WHERE id = ?',
            (free_after, paid_after, uid),
        )
        set_id = create_set(conn, shop_date, f'user:{uid}', 'manual')
        conn.execute(
            '''
            UPDATE title_shop_user_state
            SET active_set_id = ?, refresh_date = ?, refresh_count = ?, updated_at = ?
            WHERE user_id = ?
            ''',
            (set_id, shop_date, refresh_count + 1, utc_now(), uid),
        )
        conn.execute(
            '''
            INSERT INTO user_currency_transactions (
                user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
                balance_free_after, balance_paid_after, admin_username, created_at
            ) VALUES (?, 'thorn_dew', ?, ?, ?, 'title_shop_refresh', ?, ?, ?, '', ?)
            ''',
            (uid, -free_spent, -paid_spent, '刷新称号商店', set_id, free_after, paid_after, utc_now()),
        )
        conn.commit()
        state = conn.execute('SELECT * FROM title_shop_user_state WHERE user_id = ?', (uid,)).fetchone()
        return shop_payload(conn, uid, state, now=current), None


def set_user_title_shop_locked(
    user_id: int | str, locked: bool, *, shop_now: _ShopNow, shop_date_for: _ShopDate, connect: _Connect,
    ensure_user_state: _EnsureUserState, shop_payload: _ShopPayload, ensure_global_set: _EnsureGlobalSet,
    utc_now: _Timestamp,
) -> _Result:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号不存在'
    current = shop_now()
    shop_date = shop_date_for(current)
    with connect() as conn:
        state = ensure_user_state(conn, uid, shop_date)
        active_set_id = str(state['active_set_id'] or '')
        if not bool(locked):
            active_set_id = ensure_global_set(conn, shop_date)
        conn.execute(
            '''
            UPDATE title_shop_user_state
            SET active_set_id = ?, locked = ?, updated_at = ? WHERE user_id = ?
            ''',
            (active_set_id, 1 if locked else 0, utc_now(), uid),
        )
        conn.commit()
        state = conn.execute('SELECT * FROM title_shop_user_state WHERE user_id = ?', (uid,)).fetchone()
        return shop_payload(conn, uid, state, now=current), None


def purchase_user_title_shop_offer(
    user_id: int | str, set_id: str | None, slot: int | str, *,
    shop_now: _ShopNow, shop_date_for: _ShopDate, connect: _Connect,
    ensure_user_state: _EnsureUserState, shop_payload: _ShopPayload, thorn_dew_payload: _Balance,
    grant_title: _GrantTitle, read_title_center: Callable[[int], _Payload], utc_now: _Timestamp,
) -> _Result:
    try:
        uid = int(user_id)
        offer_slot = int(slot)
    except (TypeError, ValueError):
        return None, '商品参数无效'
    current = shop_now()
    shop_date = shop_date_for(current)
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        state = ensure_user_state(conn, uid, shop_date)
        active_set_id = str(state['active_set_id'] or '')
        if str(set_id or '') != active_set_id:
            conn.rollback()
            return None, '商店内容已刷新，请按当前商品操作'
        offer = conn.execute(
            '''
            SELECT o.*, c.name FROM title_shop_offers o
            JOIN title_catalog c ON c.title_id = o.title_id
            WHERE o.set_id = ? AND o.slot = ? AND c.active = 1 AND c.purchasable = 1
            ''',
            (active_set_id, offer_slot),
        ).fetchone()
        if offer is None:
            conn.rollback()
            return None, '商品不存在或已下架'
        purchased = conn.execute(
            'SELECT 1 FROM title_shop_purchases WHERE user_id = ? AND set_id = ? AND slot = ?',
            (uid, active_set_id, offer_slot),
        ).fetchone()
        if purchased is not None:
            conn.rollback()
            return None, '本轮已购买该商品'
        user = conn.execute('SELECT * FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            conn.rollback()
            return None, '账号不存在'
        price = max(0, int(offer['price'] or 0))
        balance = thorn_dew_payload(user)
        if balance['total'] < price:
            conn.rollback()
            return None, '荆露不足'
        free_spent = min(balance['free'], price)
        paid_spent = price - free_spent
        free_after = balance['free'] - free_spent
        paid_after = balance['paid'] - paid_spent
        conn.execute(
            'UPDATE users SET thorn_dew_free = ?, thorn_dew_paid = ? WHERE id = ?',
            (free_after, paid_after, uid),
        )
        source_id = f'{active_set_id}:{offer_slot}'
        conn.execute(
            '''
            INSERT INTO user_currency_transactions (
                user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
                balance_free_after, balance_paid_after, admin_username, created_at
            ) VALUES (?, 'thorn_dew', ?, ?, ?, 'title_shop_purchase', ?, ?, ?, '', ?)
            ''',
            (
                uid, -free_spent, -paid_spent, f'购买称号：{offer["name"]}', source_id,
                free_after, paid_after, utc_now(),
            ),
        )
        grant_title(
            conn,
            uid,
            offer['title_id'],
            acquired_source='shop',
            acquired_ref=source_id,
            quantity=1,
            allow_duplicate=True,
        )
        conn.execute(
            '''
            INSERT INTO title_shop_purchases (user_id, set_id, slot, title_id, purchased_at)
            VALUES (?, ?, ?, ?, ?)
            ''',
            (uid, active_set_id, offer_slot, offer['title_id'], utc_now()),
        )
        conn.commit()
        state = conn.execute('SELECT * FROM title_shop_user_state WHERE user_id = ?', (uid,)).fetchone()
        return {
            'shop': shop_payload(conn, uid, state, now=current),
            'titles': read_title_center(uid),
        }, None
