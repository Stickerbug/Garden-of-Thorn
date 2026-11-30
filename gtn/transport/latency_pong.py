"""Build the legacy latency pong after the transport has prepared its echo value."""

from collections.abc import Callable
from typing import TypedDict


class LatencyPong(TypedDict):
    t: int | None
    server_time: int


def build_latency_pong(safe_t: int | None, *, now: Callable[[], float]) -> LatencyPong:
    """Echo the host-validated value and sample Unix seconds once, as integer milliseconds."""
    return {"t": safe_t, "server_time": int(now() * 1000)}
