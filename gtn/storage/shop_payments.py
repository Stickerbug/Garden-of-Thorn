"""Free-first Thorn Dew charges shared by the cosmetic shops."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from sqlite3 import Connection, Row


@dataclass(frozen=True, slots=True)
class ShopDebit:
    user_id: int
    free_spent: int
    paid_spent: int
    free_after: int
    paid_after: int

    def apply(self, conn: Connection) -> None:
        conn.execute(
            'UPDATE users SET thorn_dew_free = ?, thorn_dew_paid = ? WHERE id = ?',
            (self.free_after, self.paid_after, self.user_id),
        )

    def record(
        self, conn: Connection, reason: str, source_type: str, source_id: str, created_at: str,
    ) -> None:
        conn.execute(
            """INSERT INTO user_currency_transactions (
                   user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
                   balance_free_after, balance_paid_after, admin_username, created_at
               ) VALUES (?, 'thorn_dew', ?, ?, ?, ?, ?, ?, ?, '', ?)""",
            (self.user_id, -self.free_spent, -self.paid_spent, reason, source_type, source_id,
             self.free_after, self.paid_after, created_at),
        )


def prepare_shop_debit(
    conn: Connection, user_id: int, price: Callable[[], int], *,
    balance_for: Callable[[Row], Mapping[str, int]] | None = None,
) -> ShopDebit | str:
    """Calculate a charge from the active account within the caller's transaction."""
    user = conn.execute('SELECT * FROM users WHERE id = ? AND deleted_at IS NULL', (user_id,)).fetchone()
    if user is None:
        return '账号不存在'
    cost = price()
    if balance_for is None:
        free = max(0, int(user['thorn_dew_free'] or 0))
        paid = max(0, int(user['thorn_dew_paid'] or 0))
        total = free + paid
    else:
        balance = balance_for(user)
        free, paid, total = balance['free'], balance['paid'], balance['total']
    if total < cost:
        return '荆露不足'
    free_spent = min(free, cost)
    paid_spent = cost - free_spent
    return ShopDebit(user_id, free_spent, paid_spent, free - free_spent, paid - paid_spent)
