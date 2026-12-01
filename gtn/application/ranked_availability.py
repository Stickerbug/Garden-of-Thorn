# -*- coding: utf-8 -*-
"""天梯开放窗口（北京时间）：工作日 20-22，周末 8-12、14-20。"""
from datetime import datetime, timedelta, timezone

BEIJING_TZ = timezone(timedelta(hours=8))
UTC = timezone.utc
_WEEKDAY_WINDOWS = ((20, 22),)
_WEEKEND_WINDOWS = ((8, 12), (14, 20))


def _beijing(now: datetime | None = None) -> datetime:
    value = now or datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(BEIJING_TZ)


def _utc_iso(value):
    return value.astimezone(UTC).isoformat().replace('+00:00', 'Z')


def _windows_for_weekday(weekday: int) -> tuple[tuple[int, int], ...]:
    return _WEEKDAY_WINDOWS if weekday < 5 else _WEEKEND_WINDOWS


def _open_window_end(local: datetime) -> int | None:
    hour = local.hour
    for start, end in _windows_for_weekday(local.weekday()):
        if start <= hour < end:
            return end
    return None


def ranked_status(now=None):
    local = _beijing(now).replace(microsecond=0)
    closing_hour = _open_window_end(local)
    if closing_hour is not None:
        end = local.replace(hour=closing_hour, minute=0, second=0)
        return {
            'open': True,
            'seconds_to_open': 0,
            'seconds_to_close': max(0, int((end - local).total_seconds())),
            'next_change_at': _utc_iso(end),
            'server_time': _utc_iso(local),
        }
    today = local.date()
    for offset in range(9):
        day = today + timedelta(days=offset)
        for start_hour, _ in _windows_for_weekday(day.weekday()):
            start = local.replace(
                year=day.year, month=day.month, day=day.day,
                hour=start_hour, minute=0, second=0,
            )
            if start > local:
                return {
                    'open': False,
                    'seconds_to_open': max(0, int((start - local).total_seconds())),
                    'seconds_to_close': 0,
                    'next_change_at': _utc_iso(start),
                    'server_time': _utc_iso(local),
                }
    raise RuntimeError('无法计算下一次天梯开放时间')


def ranked_is_open(now: datetime | None = None) -> bool:
    return _open_window_end(_beijing(now)) is not None
