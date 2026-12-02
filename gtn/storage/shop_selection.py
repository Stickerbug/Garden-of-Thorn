"""Select weighted shop offers and maintain the active daily set."""

from collections.abc import Callable, Iterable, Sequence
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
    PLAYER_SKINS = 'player_skin_shop'
    BACKGROUNDS = 'background_shop'


_OFFER_ID_COLUMNS = {
    ShopTables.TITLES: 'title_id',
    ShopTables.CARD_SKINS: 'skin_id',
    ShopTables.EYES: 'eye_shape',
    ShopTables.MOUTHS: 'mouth_shape',
    ShopTables.PLAYER_SKINS: 'skin_id',
    ShopTables.BACKGROUNDS: 'background_id',
}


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


def create_weighted_shop_set(
    conn: Connection, tables: ShopTables, shop_date: str, scope_key: str | None, kind: str,
    candidates: Sequence[_Row], *, offer_count: Callable[[], int], unavailable: str,
    draw_offers: Callable[[Iterable[_Row], int], list[_Row]],
    token_hex: Callable[[int], str], utc_now: Callable[[], str], id_prefix: str | None = None,
) -> str:
    if len(candidates) < offer_count():
        raise ValueError(unavailable)
    set_id = f'{kind if id_prefix is None else id_prefix}:{shop_date}:{token_hex(8)}'
    created_at = utc_now()
    prefix = tables.value
    conn.execute(
        f'INSERT INTO {prefix}_sets (set_id, shop_date, scope_key, kind, created_at) VALUES (?, ?, ?, ?, ?)',
        (set_id, shop_date, str(scope_key or '')[:80], kind, created_at),
    )
    offer_id_column = _OFFER_ID_COLUMNS[tables]
    item_key, price_key = ('title_id', 'price_free') if tables is ShopTables.TITLES else ('skin_id', 'price')
    for slot, row in enumerate(draw_offers(candidates, offer_count()), start=1):
        item_id, price = row[item_key], row[price_key]
        if tables in (ShopTables.TITLES, ShopTables.CARD_SKINS):
            price = price or 0
        conn.execute(
            f'INSERT INTO {prefix}_offers (set_id, slot, {offer_id_column}, price) VALUES (?, ?, ?, ?)',
            (set_id, slot, item_id, max(0, int(price))),
        )
    return set_id


def ensure_daily_shop_set(
    conn: Connection, shop_date: str, tables: ShopTables, *,
    offer_count: Callable[[], int], create_set: Callable[[Connection, str, str, str], str],
    set_kind: str = 'daily',
) -> str:
    prefix = tables.value
    row = conn.execute(
        f'''
        SELECT set_id FROM {prefix}_sets
        WHERE shop_date = ? AND scope_key = 'global' AND kind = ?
        ORDER BY created_at ASC LIMIT 1
        ''',
        (shop_date, set_kind),
    ).fetchone()
    if row is not None:
        count = conn.execute(
            f'SELECT COUNT(*) AS count FROM {prefix}_offers WHERE set_id = ?',
            (row['set_id'],),
        ).fetchone()['count']
        if int(count or 0) == offer_count():
            return str(row['set_id'])
    return create_set(conn, shop_date, 'global', set_kind)


def ensure_shop_user_state(
    conn: Connection, user_id: int | str, shop_date: str, tables: ShopTables, *,
    ensure_global_set: Callable[[Connection, str], str], utc_now: Callable[[], str],
    state_kind: str | None = None,
    active_set_is_saleable: Callable[[Connection, str], bool] | None = None,
) -> Row:
    uid = int(user_id)
    prefix = tables.value
    global_set_id = ensure_global_set(conn, shop_date)
    if tables is ShopTables.BACKGROUNDS:
        key_columns, key_marks = 'user_id, kind', '?, ?'
        state_filter = 'user_id = ? AND kind = ?'
        state_key = (uid, state_kind)
    else:
        key_columns, key_marks = 'user_id', '?'
        state_filter = 'user_id = ?'
        state_key = (uid,)
    select_state = f'SELECT * FROM {prefix}_user_state WHERE {state_filter}'
    row = conn.execute(select_state, state_key).fetchone()
    now = utc_now()
    if row is None:
        conn.execute(
            f'''
            INSERT INTO {prefix}_user_state (
                {key_columns}, active_set_id, locked, refresh_date, refresh_count, updated_at
            ) VALUES ({key_marks}, ?, 0, ?, 0, ?)
            ''',
            (*state_key, global_set_id, shop_date, now),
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
        if (
            active is None
            or (active_set_is_saleable is not None and not active_set_is_saleable(conn, active_set_id))
            or (not locked and str(active['shop_date'] or '') != shop_date)
        ):
            active_set_id = global_set_id
        conn.execute(
            f'''
            UPDATE {prefix}_user_state
            SET active_set_id = ?, refresh_date = ?, refresh_count = ?, updated_at = ?
            WHERE {state_filter}
            ''',
            (active_set_id, refresh_date, refresh_count, now, *state_key),
        )
    return conn.execute(select_state, state_key).fetchone()
