"""A native asyncio boundary for bounded synchronous work, not a GTN host."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Generic, TypeVar

T = TypeVar('T')


class LaneFull(RuntimeError):
    """The work was not admitted and has not started."""


class LaneDraining(RuntimeError):
    """Admissions are closed; the work has not started."""


class AcceptedOperation(Generic[T]):
    """An in-memory handle, not a durable or transport receipt."""

    def __init__(self, future: asyncio.Future[T]) -> None:
        self._future = future

    async def result(self) -> T:
        if asyncio.get_running_loop() is not self._future.get_loop():
            raise RuntimeError('blocking lane receipt belongs to another loop')
        # The request may stop waiting. The admitted operation, even if queued,
        # must keep its slot and run once until the synchronous function returns.
        return await asyncio.shield(self._future)


class BoundedBlockingLane:
    """One native event loop owns admission, accounting and graceful shutdown.

    Submit a complete synchronous unit, e.g. one connect/commit/close cycle,
    not a SQLite connection or a live cursor. Return values must be detached.
    Deliberately no route, retry, DB, or request-timeout policy lives here.
    """

    def __init__(self, *, workers: int, queued: int) -> None:
        if type(workers) is not int or type(queued) is not int or workers < 1 or queued < 0:
            raise ValueError('blocking lane requires workers >= 1 and queued >= 0')
        self._loop = asyncio.get_running_loop()
        self._capacity = workers + queued
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='gtn-blocking')
        self._pending: set[asyncio.Future[Any]] = set()
        self._idle = asyncio.Event()
        self._idle.set()
        self._draining = False
        self._closing: asyncio.Task[None] | None = None

    def _check_owner(self) -> None:
        if asyncio.get_running_loop() is not self._loop:
            raise RuntimeError('blocking lane belongs to another loop')

    @property
    def unfinished(self) -> int:
        """Total admitted work not yet observed complete on the owning loop."""
        self._check_owner()
        return len(self._pending)

    def submit(self, work: Callable[[], T]) -> AcceptedOperation[T]:
        self._check_owner()
        if self._draining:
            raise LaneDraining('blocking lane is draining')
        if len(self._pending) >= self._capacity:
            raise LaneFull('blocking lane is full')
        # No awaits: checking capacity, admitting and tracking is one loop turn.
        # If the executor itself refuses submission, no receipt is returned.
        future = self._loop.run_in_executor(self._pool, work)
        self._pending.add(future)
        self._idle.clear()
        future.add_done_callback(self._finish)
        return AcceptedOperation(future)

    def _finish(self, future: asyncio.Future[Any]) -> None:
        self._pending.remove(future)
        # A caller can abandon its receipt. Observe the exception without
        # swallowing it for any caller that still asks for the result.
        if not future.cancelled():
            future.exception()
        if not self._pending:
            self._idle.set()

    def start_draining(self) -> None:
        """Immediately reject new work; do not interrupt admitted work."""
        self._check_owner()
        self._draining = True

    async def _shutdown(self) -> None:
        await self._idle.wait()
        # One control-plane join, never on the native event loop or in the data lane.
        await asyncio.to_thread(self._pool.shutdown, wait=True)

    async def aclose(self) -> None:
        self.start_draining()
        if self._closing is None:
            self._closing = self._loop.create_task(self._shutdown())
        # A canceled shutdown waiter cannot cancel the underlying drain/join.
        await asyncio.shield(self._closing)
