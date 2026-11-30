"""Project a maintenance notice snapshot without acquiring time or shared state."""

from typing import Any, Protocol, TypedDict


class _NoticeLike(Protocol):
    # The legacy snapshot accepts dict-like values and lets the built-in coercions validate them.
    def get(self, key: str, /) -> Any: ...


class MaintenanceNoticePayload(TypedDict):
    active: bool
    message: str
    started_at: float
    expires_at: float
    seconds_remaining: int
    sequence: int


def build_maintenance_notice_payload(notice: _NoticeLike | None, *, current: float) -> MaintenanceNoticePayload:
    """Project the snapshot against the host's already-resolved Unix seconds.

    Keep the original truthiness, reads, then coercions in order; do not copy the
    notice, introduce type checks, or turn conversion errors into defaults.
    """
    message = str((notice or {}).get('message') or '')
    expires_at = float((notice or {}).get('expires_at') or 0.0)
    started_at = float((notice or {}).get('started_at') or 0.0)
    active = bool(message) and expires_at > current
    remaining = 0
    if active:
        remaining = int(max(0.0, expires_at - current) + 0.999)
    return {
        'active': active,
        'message': message if active else '',
        'started_at': started_at,
        'expires_at': expires_at,
        'seconds_remaining': remaining,
        'sequence': int((notice or {}).get('sequence') or 0),
    }
