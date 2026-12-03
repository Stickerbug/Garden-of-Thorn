"""Capture the event-loop thread's own stack while its next tick is overdue."""

from collections.abc import Callable
import sys
import time


class EventLoopStallSampler:
    def __init__(self, thread_id: int, *, sample_after: float) -> None:
        self._thread_id = thread_id
        self._sample_after = sample_after
        self._deadline: float | None = None
        self._sampled: tuple[float | None, tuple[str, ...]] = None, ()

    def arm(self, deadline: float) -> None:
        self._deadline = deadline

    def disarm(self, deadline: float) -> tuple[str, ...]:
        self._deadline = None
        sampled_deadline, stacks = self._sampled
        return stacks if sampled_deadline == deadline else ()

    def run(self, wait_for_stop: Callable[[float], bool]) -> None:
        while not wait_for_stop(0.25):
            self.sample(time.monotonic())

    def sample(self, now: float) -> None:
        deadline = self._deadline
        if deadline is None or now < deadline + self._sample_after:
            return
        sampled_deadline, stacks = self._sampled
        if sampled_deadline != deadline:
            stacks = ()
        if len(stacks) >= 3:
            return
        frame = sys._current_frames().get(self._thread_id)
        if frame is None:
            return
        frames = []
        while frame is not None and len(frames) < 8:
            module = frame.f_globals.get('__name__', '?')
            frames.append(f'{module}.{frame.f_code.co_name}:{frame.f_lineno}')
            frame = frame.f_back
        stack = ' <- '.join(frames)
        if deadline == self._deadline and stack not in stacks:
            self._sampled = deadline, (*stacks, stack)
