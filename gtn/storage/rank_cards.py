"""SQLite rank-card inventory with the clock and currency services supplied by the host."""

from collections.abc import Callable, Container, Mapping
from datetime import datetime
from sqlite3 import Connection
from typing import Protocol


RANK_CARD_FIRST_PRICE_DEW = 300     # 每天第一张保分/双倍卡：300 荆露
RANK_CARD_REPEAT_PRICE_GOLD = 5     # 当天后续每张：5 金露
RANK_CARD_TYPES = ('shield', 'double')
# 两类卡共用当日购买计数：每天全场第一张是 300 荆露，之后一律 5 金露。

_Connect = Callable[[], Connection]
_Payload = dict[str, object]
_OperationResult = tuple[_Payload | None, str | None]
_CardTypes = Callable[[], Container[str]]
_Price = Callable[[int], tuple[int, str]]
_ReadCards = Callable[[int], _Payload]


class _LedgerChange(Protocol):
    def __call__(
        self, user_id: int, amount: int, /, *, reason: str, source_type: str, source_id: str,
    ) -> _OperationResult: ...


def rank_card_price(
    buys_today: int, *, first_price_dew: Callable[[], int], repeat_price_gold: Callable[[], int],
) -> tuple[int, str]:
    """当日第 N 张的价格与币种：N=0 → (300, 'thorn_dew')，之后 (5, 'golden_dew')。"""
    try:
        n = max(0, int(buys_today or 0))
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return first_price_dew(), 'thorn_dew'
    return repeat_price_gold(), 'golden_dew'


def rank_cards_payload(
    user_id: int | str, *, get_db_connection: _Connect, utc_now_dt: Callable[[], datetime],
    rank_card_price: _Price,
) -> _Payload:
    """段位消耗卡状态（库存/激活/今日价格）。两类卡合并计阶梯。"""
    from gtn.rules import rank_system as _rank
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return {}
    today = _rank.beijing_day_key(utc_now_dt())
    with get_db_connection() as conn:
        row = conn.execute(
            '''SELECT rank_shield_cards, rank_double_cards, rank_shield_armed,
                      rank_double_armed, rank_card_buys, rank_card_day FROM users WHERE id = ?''',
            (uid,),
        ).fetchone()
    if row is None:
        return {}
    buys = int(row['rank_card_buys'] or 0) if str(row['rank_card_day'] or '') == today else 0
    price, currency = rank_card_price(buys)
    next_price, next_currency = rank_card_price(buys + 1)
    return {
        'shield': {
            'owned': int(row['rank_shield_cards'] or 0),
            'armed': bool(int(row['rank_shield_armed'] or 0)),
        },
        'double': {
            'owned': int(row['rank_double_cards'] or 0),
            'armed': bool(int(row['rank_double_armed'] or 0)),
        },
        'price_today': price,
        'price_today_currency': currency,
        'price_next': next_price,
        'price_next_currency': next_currency,
        'buys_today': buys,
        'day_key': today,
    }


def purchase_rank_card(
    user_id: int | str, card_type: str, *, get_db_connection: _Connect,
    utc_now_dt: Callable[[], datetime], rank_card_types: _CardTypes,
    rank_card_price: _Price, get_user_golden_dew: Callable[[int], int],
    get_user_thorn_dew: Callable[[int], Mapping[str, int]],
    adjust_user_golden_dew: _LedgerChange, spend_user_thorn_dew: _LedgerChange,
    rank_cards_payload: _ReadCards,
) -> _OperationResult:
    """购买一张保分/双倍卡（两类共用当日价格阶梯）。返回 (payload, error)。"""
    from gtn.rules import rank_system as _rank
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号无效'
    kind = str(card_type or '').strip().lower()
    if kind not in rank_card_types():
        return None, '卡类型无效'
    today = _rank.beijing_day_key(utc_now_dt())
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute(
            'SELECT rank_card_buys, rank_card_day FROM users WHERE id = ?',
            (uid,),
        ).fetchone()
        if row is None:
            conn.rollback()
            return None, '账号不存在'
        buys = int(row['rank_card_buys'] or 0) if str(row['rank_card_day'] or '') == today else 0
        price, currency = rank_card_price(buys)
        if currency == 'golden_dew':
            if get_user_golden_dew(uid) < price:
                conn.rollback()
                return None, '金露不足'
        else:
            balance = get_user_thorn_dew(uid)
            if balance['total'] < price:
                conn.rollback()
                return None, '荆露不足'
        col = 'rank_shield_cards' if kind == 'shield' else 'rank_double_cards'
        conn.execute(
            f'UPDATE users SET {col} = COALESCE({col}, 0) + 1,'
            ' rank_card_buys = ?, rank_card_day = ? WHERE id = ?',
            (buys + 1, today, uid),
        )
        conn.commit()
    buy_reason = f'购买段位{"保分" if kind == "shield" else "双倍"}卡（今日第{buys + 1}张）'
    buy_source = f'buy:{kind}:{today}:{buys + 1}'
    if currency == 'golden_dew':
        spend_result, spend_err = adjust_user_golden_dew(
            uid, -price, reason=buy_reason, source_type='rank_card', source_id=buy_source,
        )
    else:
        spend_result, spend_err = spend_user_thorn_dew(
            uid, price, reason=buy_reason, source_type='rank_card', source_id=buy_source,
        )
    if spend_err:
        # 授卡与扣费非同一事务：极小概率余额在窗口内变化导致扣费失败。
        # 必须回收卡片和当日购买计数，避免出现免费卡。
        with get_db_connection() as conn:
            conn.execute(
                f'UPDATE users SET {col} = MAX(COALESCE({col}, 0) - 1, 0),'
                ' rank_card_buys = ?, rank_card_day = ? WHERE id = ?',
                (buys, today, uid),
            )
            conn.commit()
        return None, spend_err
    return rank_cards_payload(uid), None


def use_rank_card(
    user_id: int | str, card_type: str, *, get_db_connection: _Connect,
    rank_card_types: _CardTypes, rank_cards_payload: _ReadCards,
) -> _OperationResult:
    """激活一张卡供下一局使用（互斥：一场对局只能激活一张）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号无效'
    kind = str(card_type or '').strip().lower()
    if kind not in rank_card_types():
        return None, '卡类型无效'
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if kind == 'shield':
            owned_col, armed_col, other_armed = 'rank_shield_cards', 'rank_shield_armed', 'rank_double_armed'
        else:
            owned_col, armed_col, other_armed = 'rank_double_cards', 'rank_double_armed', 'rank_shield_armed'
        row = conn.execute(f'SELECT {owned_col} AS owned, {armed_col} AS armed FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            conn.rollback()
            return None, '账号不存在'
        if int(row['owned'] or 0) <= 0:
            conn.rollback()
            return None, '该卡已激活，无需重复使用' if int(row['armed'] or 0) else '没有可用的卡'
        if kind == 'double':
            # 激活双倍：保分若已激活则退回库存（SQLite UPDATE 右值均取旧行，
            # armed 为 0/1——未激活时 +0，不会凭空增发）
            conn.execute(
                'UPDATE users SET rank_double_cards = rank_double_cards - 1,'
                ' rank_double_armed = 1,'
                ' rank_shield_cards = rank_shield_cards + rank_shield_armed,'
                ' rank_shield_armed = 0 WHERE id = ?',
                (uid,),
            )
        else:
            conn.execute(
                'UPDATE users SET rank_shield_cards = rank_shield_cards - 1,'
                ' rank_shield_armed = 1,'
                ' rank_double_cards = rank_double_cards + rank_double_armed,'
                ' rank_double_armed = 0 WHERE id = ?',
                (uid,),
            )
        conn.commit()
    return rank_cards_payload(uid), None


def disarm_rank_card(
    user_id: int | str, card_type: str, *, get_db_connection: _Connect,
    rank_card_types: _CardTypes, rank_cards_payload: _ReadCards,
) -> _OperationResult:
    """取消激活：把已激活的卡退回库存（激活后再点一次即取消）。

    互斥机制不受影响——只是把当前激活的卡放回库存。返回 (payload, error)。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号无效'
    kind = str(card_type or '').strip().lower()
    if kind not in rank_card_types():
        return None, '卡类型无效'
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if kind == 'shield':
            owned_col, armed_col = 'rank_shield_cards', 'rank_shield_armed'
        else:
            owned_col, armed_col = 'rank_double_cards', 'rank_double_armed'
        row = conn.execute(f'SELECT {armed_col} AS armed FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            conn.rollback()
            return None, '账号不存在'
        if not int(row['armed'] or 0):
            conn.rollback()
            return None, '该卡未激活'
        conn.execute(
            f'UPDATE users SET {owned_col} = COALESCE({owned_col}, 0) + 1,'
            f' {armed_col} = 0 WHERE id = ?',
            (uid,),
        )
        conn.commit()
    return rank_cards_payload(uid), None
