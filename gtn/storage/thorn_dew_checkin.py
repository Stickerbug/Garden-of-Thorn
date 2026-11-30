"""SQLite daily check-ins and the award center, with host-supplied ports."""

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from sqlite3 import Connection, Row
from typing import Protocol, SupportsIndex, SupportsInt


_UserId = int | str | bytes | bytearray | SupportsInt | SupportsIndex | None
_Connect = Callable[[], Connection]
_Payload = dict[str, object]
_Balance = Callable[[Row | None], dict[str, int]]
_Timestamp = Callable[[], str]
_Clock = Callable[[], datetime]
_Rewards = Callable[[], Sequence[int]]
_EarnedDew = Callable[[Connection, int, int], int]
_ModifyReward = Callable[[Connection, int], int]


class _DayDelta(Protocol):
    def __call__(self, *, days: int) -> timedelta: ...


class _ListTransactions(Protocol):
    def __call__(self, user_id: int, /, *, limit: int, currency: str = ...) -> list[_Payload]: ...


class _Warn(Protocol):
    def __call__(self, message: str, /, *, flush: bool) -> None: ...


# Resolve nested reward helpers before their arguments, just like the db global calls.
def get_user_thorn_dew_center(
    user_id: _UserId, *,
    get_db_connection: _Connect,
    thorn_dew_payload: _Balance,
    thorn_dew_date: _Timestamp,
    thorn_dew_now: _Clock,
    strptime: Callable[[str, str], datetime],
    days_delta: _DayDelta,
    get_signin_rewards: _Rewards,
    resolve_signin_modifiers: Callable[[], _ModifyReward],
    resolve_earned_dew: Callable[[], _EarnedDew],
    scale_dew_gain_conn: _ModifyReward,
    list_user_thorn_dew_transactions: _ListTransactions,
    get_match_rewards: Callable[[], Mapping[str, int]],
    get_win_bonus: Callable[[], int],
    get_draw_bonus: Callable[[], int],
) -> _Payload:
    from gtn.application.pvp_economy import profile_conn as newcomer_profile_conn
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return {'balance': thorn_dew_payload(None), 'checked_in_today': False, 'today': thorn_dew_date(), 'transactions': []}
    today = thorn_dew_date()
    with get_db_connection() as conn:
        user = conn.execute('SELECT * FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            return {'balance': thorn_dew_payload(None), 'checked_in_today': False, 'today': today, 'transactions': []}
        checkin = conn.execute(
            'SELECT * FROM user_daily_checkins WHERE user_id = ? AND checkin_date = ?',
            (uid, today),
        ).fetchone()
        last = conn.execute(
            'SELECT * FROM user_daily_checkins WHERE user_id = ? ORDER BY checkin_date DESC LIMIT 1',
            (uid,),
        ).fetchone()
        next_streak = 1
        if last is not None:
            try:
                last_date = strptime(last['checkin_date'], '%Y-%m-%d').date()
                if last_date == (thorn_dew_now().date() - days_delta(days=1)):
                    next_streak = int(last['streak_day'] or 0) + 1
                elif last_date == thorn_dew_now().date():
                    next_streak = int(last['streak_day'] or 1)
            except Exception:
                next_streak = 1
        reward_index = (max(1, next_streak) - 1) % len(get_signin_rewards())
        # 2026-11-11 通行证：签到奖励改为等额经验（XP），不再发荆露。
        signin_base = resolve_signin_modifiers()(conn, resolve_earned_dew()(conn, uid, get_signin_rewards()[reward_index]))
        signin_base = max(0, scale_dew_gain_conn(conn, signin_base))
        try:
            from gtn.application import battle_pass as _battle_pass
            next_checkin_xp = int(_battle_pass.preview_checkin_xp(conn, uid, signin_base))
        except Exception:
            next_checkin_xp = int(signin_base)
        return {
            'balance': thorn_dew_payload(user),
            'golden_balance': int(user['golden_dew'] or 0) if 'golden_dew' in user.keys() else 0,
            'golden_transactions': list_user_thorn_dew_transactions(uid, limit=20, currency='golden_dew'),
            'today': today,
            'checked_in_today': checkin is not None,
            'streak_day': int(checkin['streak_day'] or 0) if checkin else int(next_streak),
            'next_checkin_xp': int(next_checkin_xp),
            'checkin_rewards': list(get_signin_rewards()),
            'match_rewards': dict(get_match_rewards()),
            'win_bonus': int(get_win_bonus()),
            'draw_bonus': int(get_draw_bonus()),
            'newcomer': newcomer_profile_conn(conn, uid),
            'transactions': list_user_thorn_dew_transactions(uid, limit=20),
        }


def claim_user_daily_checkin(
    user_id: _UserId, *,
    get_db_connection: _Connect,
    thorn_dew_date: _Timestamp,
    thorn_dew_now: _Clock,
    days_delta: _DayDelta,
    utc_now: _Timestamp,
    unix_time: Callable[[], float],
    get_signin_rewards: _Rewards,
    resolve_signin_modifiers: Callable[[], _ModifyReward],
    resolve_earned_dew: Callable[[], _EarnedDew],
    scale_dew_gain_conn: _ModifyReward,
    get_user_thorn_dew_center: Callable[[int], _Payload],
    warn: _Warn,
) -> tuple[_Payload | None, str | None]:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '账号无效'
    today = thorn_dew_date()
    now = utc_now()
    with get_db_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        user = conn.execute('SELECT * FROM users WHERE id = ? AND deleted_at IS NULL', (uid,)).fetchone()
        if user is None:
            return None, '账号不存在'
        existing = conn.execute(
            'SELECT * FROM user_daily_checkins WHERE user_id = ? AND checkin_date = ?',
            (uid, today),
        ).fetchone()
        if existing is not None:
            return get_user_thorn_dew_center(uid), '今天已经签到过了'
        yesterday = (thorn_dew_now().date() - days_delta(days=1)).isoformat()
        prev = conn.execute(
            'SELECT * FROM user_daily_checkins WHERE user_id = ? AND checkin_date = ?',
            (uid, yesterday),
        ).fetchone()
        streak = int(prev['streak_day'] or 0) + 1 if prev is not None else 1
        base = int(get_signin_rewards()[(streak - 1) % len(get_signin_rewards())])
        base = resolve_earned_dew()(conn, uid, base)
        # 2026-10-16 控制台调控：最终收益 = (基础 + 加算) × 乘算 + 最终加算
        reward = resolve_signin_modifiers()(conn, base)
        # 2026-10-18 控制台调控：荆露获取全局倍率
        reward = scale_dew_gain_conn(conn, reward)
        # 2026-11-11 通行证：签到不再发荆露，等额换成通行证经验（XP）。
        from gtn.application import battle_pass
        battle_pass.ensure_pass_schema(conn)
        xp_result = battle_pass.grant_checkin_xp(
            conn, uid, base_xp=reward, checkin_date=today, now=unix_time(),
        )
        xp_granted = int(xp_result.get('xp') or 0)
        conn.execute(
            'INSERT INTO user_daily_checkins (user_id, checkin_date, streak_day, reward, created_at) VALUES (?, ?, ?, ?, ?)',
            (uid, today, streak, reward, now),
        )
        # 黄金之路：每日签到额外 1 保分卡 + 1 双倍卡。
        golden_shield = 0
        golden_double = 0
        if battle_pass.golden_active(conn, uid):
            golden_shield = int(battle_pass.GOLDEN_CHECKIN_SHIELD_CARDS)
            golden_double = int(battle_pass.GOLDEN_CHECKIN_DOUBLE_CARDS)
            conn.execute(
                '''UPDATE users SET rank_shield_cards = COALESCE(rank_shield_cards, 0) + ?,
                                   rank_double_cards = COALESCE(rank_double_cards, 0) + ?
                   WHERE id = ?''',
                (golden_shield, golden_double, uid),
            )
        # 休闲花园门票（设计 2026-09-26）：签到 +1，每 7 天连续签到额外 +1（库存满 5 不发不补）
        ticket_granted = 0
        streak_ticket_bonus = 0
        try:
            from gtn.minigames import leisure_ticket
            leisure_ticket.ensure_ticket_columns(conn)
            ticket_granted, streak_ticket_bonus = leisure_ticket.grant_checkin_tickets(conn, uid, streak)
        except Exception as exc:
            try:
                admin_event_log = f'leisure ticket signin grant failed: {exc}'
                warn(f'[startup] WARNING: {admin_event_log}', flush=True)
            except Exception:
                pass
        conn.commit()
    center = get_user_thorn_dew_center(uid)
    # 只有本次成功签到才带实际发放数量，客户端据此播放奖励动画；
    # 不用 next_checkin_reward（那是下一天的额度）。
    center['checkin_granted'] = {
        'dew': 0,
        'xp': int(xp_granted),
        'xp_level': int(xp_result.get('level_after') or 0),
        'level_up': int(xp_result.get('level_after') or 0) > int(xp_result.get('level_before') or 0),
        'golden_shield_cards': int(golden_shield),
        'golden_double_cards': int(golden_double),
        'leisure_tickets': int(ticket_granted),
        'streak_ticket_bonus': int(streak_ticket_bonus),
    }
    return center, None
