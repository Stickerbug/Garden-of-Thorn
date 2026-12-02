"""Select weighted shop offers and maintain the active daily set."""

from collections.abc import Callable, Iterable
from enum import Enum
from sqlite3 import Connection, Row
from typing import Protocol, TypeVar


class _CatalogRow(Protocol):
    def __getitem__(self, field: str, /) -> int | float | str | None: ...


class _UniformChooser(Protocol):
    def uniform(self, a: float, b: float, /) -> float: ...


_Row = TypeVar('_Row', bound=_CatalogRow)


class ShopTables(Enum):
    TITLES = 'title_shop'
    CARD_SKINS = 'card_skin_shop'
    EYES = 'eye_shop'
    MOUTHS = 'mouth_shop'


def weighted_unique_shop_rows(
    rows: Iterable[_Row], count: int, *, new_chooser: Callable[[], _UniformChooser],
) -> list[_Row]:
    pool: list[tuple[_Row, int]] = []
    total = 0
    for row in rows:
        weight = max(0, int(row['shop_weight'] or 0))
        if weight > 0:
            pool.append((row, weight))
            total += weight

    chosen: list[_Row] = []
    chooser = new_chooser()
    while pool and len(chosen) < count:
        pick = chooser.uniform(0, total)
        cursor = 0.0
        selected_index = len(pool) - 1
        for index, (_, weight) in enumerate(pool):
            cursor += weight
            if pick <= cursor:
                selected_index = index
                break
        row, weight = pool.pop(selected_index)
        chosen.append(row)
        total -= weight
    return chosen


def ensure_daily_shop_set(
    conn: Connection, shop_date: str, tables: ShopTables, *,
    offer_count: Callable[[], int], create_set: Callable[[Connection, str, str, str], str],
) -> str:
    prefix = tables.value
    row = conn.execute(
        f'''
        SELECT set_id FROM {prefix}_sets
        WHERE shop_date = ? AND scope_key = 'global' AND kind = 'daily'
        ORDER BY created_at ASC LIMIT 1
        ''',
        (shop_date,),
    ).fetchone()
    if row is not None:
        count = conn.execute(
            f'SELECT COUNT(*) AS count FROM {prefix}_offers WHERE set_id = ?',
            (row['set_id'],),
        ).fetchone()['count']
        if int(count or 0) == offer_count():
            return str(row['set_id'])
    return create_set(conn, shop_date, 'global', 'daily')


def ensure_shop_user_state(
    conn: Connection, user_id: int | str, shop_date: str, tables: ShopTables, *,
    ensure_global_set: Callable[[Connection, str], str], utc_now: Callable[[], str],
) -> Row:
    uid = int(user_id)
    prefix = tables.value
    global_set_id = ensure_global_set(conn, shop_date)
    select_state = f'SELECT * FROM {prefix}_user_state WHERE user_id = ?'
    row = conn.execute(select_state, (uid,)).fetchone()
    now = utc_now()
    if row is None:
        conn.execute(
            f'''
            INSERT INTO {prefix}_user_state (
                user_id, active_set_id, locked, refresh_date, refresh_count, updated_at
            ) VALUES (?, ?, 0, ?, 0, ?)
            ''',
            (uid, global_set_id, shop_date, now),
        )
    else:
        active_set_id = str(row['active_set_id'] or '')
        locked = bool(row['locked'])
        refresh_date = str(row['refresh_date'] or '')
        refresh_count = max(0, int(row['refresh_count'] or 0))
        active = conn.execute(
            f'SELECT shop_date FROM {prefix}_sets WHERE set_id = ?', (active_set_id,),
        ).fetchone() if active_set_id else None
        if refresh_date != shop_date:
            refresh_date = shop_date
            refresh_count = 0
        if active is None or (not locked and str(active['shop_date'] or '') != shop_date):
            active_set_id = global_set_id
        conn.execute(
            f'''
            UPDATE {prefix}_user_state
            SET active_set_id = ?, refresh_date = ?, refresh_count = ?, updated_at = ?
            WHERE user_id = ?
            ''',
            (active_set_id, refresh_date, refresh_count, now, uid),
        )
    return conn.execute(select_state, (uid,)).fetchone()
