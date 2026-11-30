"""Application boundary for admin-console background jobs."""
from __future__ import annotations

from collections.abc import Callable, Iterator, MutableMapping
from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict


JobResult = dict[str, object]
JobPayload = dict[str, object]
_ACTIVE_STATUSES = ('queued', 'running')
_TERMINAL_STATUSES = ('done', 'failed', 'cancelled')


class AdminJob(TypedDict):
    id: str
    request_id: str
    session_id: str
    line: str
    display_line: str
    actor: str
    status: Literal['queued', 'running', 'done', 'failed', 'cancelled']
    created_at: float
    started_at: float | None
    finished_at: float | None
    elapsed_ms: float | None
    cancel_requested: bool
    result: JobResult | None


class JobCommandExecutor(Protocol):
    def __call__(self, line: str, /, *, actor: str) -> JobResult | None: ...


@dataclass(frozen=True)
class AdminJobPorts:
    wall_time: Callable[[], float]
    perf_counter: Callable[[], float]
    retention_seconds: Callable[[], int]
    token_hex: Callable[[int], str]
    start_background_task: Callable[[Callable[[str], None], str], object]
    command_lock_for_session: Callable[[str], AbstractContextManager[object]]
    app_context: Callable[[], AbstractContextManager[object]]
    execute_admin_command: JobCommandExecutor
    redact_admin_command_line: Callable[[object], str]
    admin_event: Callable[[str, str], None]
    report_exception: Callable[[], None]


class AdminJobs:
    """Manage the host's existing ordered registry under its existing guard."""

    def __init__(
        self,
        *,
        jobs: MutableMapping[str, AdminJob],
        guard: AbstractContextManager[object],
        ports: AdminJobPorts,
    ) -> None:
        self._jobs = jobs
        self._guard = guard
        self._ports = ports

    def _prune_locked(self, now: float | None = None) -> None:
        now = float(now or self._ports.wall_time())
        stale_ids = [
            job_id for job_id, job in self._jobs.items()
            if job.get('status') in _TERMINAL_STATUSES
            and now - float(job.get('finished_at') or job.get('created_at') or now) > self._ports.retention_seconds()
        ]
        for job_id in stale_ids:
            self._jobs.pop(job_id, None)
        while len(self._jobs) > 200:
            removable = next((
                job_id for job_id, job in self._jobs.items()
                if job.get('status') in _TERMINAL_STATUSES
            ), None)
            if removable is None:
                break
            self._jobs.pop(removable, None)

    def _has_active_job_locked(self, session_id: str) -> bool:
        return any(
            job.get('session_id') == session_id
            and job.get('status') in _ACTIVE_STATUSES
            for job in self._jobs.values()
        )

    def has_active_job(self, session_id: str) -> bool:
        with self._guard:
            self._prune_locked()
            return self._has_active_job_locked(session_id)

    def create(self, session_id: str, request_id: str, line: str, actor: str) -> JobPayload | None:
        now = self._ports.wall_time()
        with self._guard:
            self._prune_locked(now)
            if self._has_active_job_locked(session_id):
                return None
            job_id = f'job-{int(now * 1000):x}-{self._ports.token_hex(4)}'
            job: AdminJob = {
                'id': job_id,
                'request_id': request_id,
                'session_id': session_id,
                'line': str(line or ''),
                'display_line': self._ports.redact_admin_command_line(line),
                'actor': actor,
                'status': 'queued',
                'created_at': now,
                'started_at': None,
                'finished_at': None,
                'elapsed_ms': None,
                'cancel_requested': False,
                'result': None,
            }
            self._jobs[job_id] = job
        self._ports.start_background_task(self._run, job_id)
        return _job_payload(job, include_result=False)

    def _run(self, job_id: str) -> None:
        with self._guard:
            job = self._jobs.get(job_id)
            if not job:
                return
            if job.get('cancel_requested'):
                job['status'] = 'cancelled'
                job['finished_at'] = self._ports.wall_time()
                job['elapsed_ms'] = 0.0
                return
            job['status'] = 'running'
            job['started_at'] = self._ports.wall_time()
            session_id = job.get('session_id')
            line = job.get('line')
            actor = job.get('actor') or 'adminconsole'
        command_lock = self._ports.command_lock_for_session(session_id)
        started = self._ports.perf_counter()
        result = None
        cancelled = False
        try:
            with command_lock:
                with self._guard:
                    current = self._jobs.get(job_id)
                    if not current or current.get('cancel_requested'):
                        if current:
                            current['status'] = 'cancelled'
                        cancelled = True
                if not cancelled:
                    with self._ports.app_context():
                        result = self._ports.execute_admin_command(line, actor=actor)
        except Exception as exc:
            self._ports.report_exception()
            self._ports.admin_event(
                'error', f'admin console job failed: {self._ports.redact_admin_command_line(line)}: {exc}',
            )
            result = {'success': False, 'output': f'Command failed: {type(exc).__name__}: {exc}'}
        finally:
            elapsed_ms = round((self._ports.perf_counter() - started) * 1000, 1)
            with self._guard:
                current = self._jobs.get(job_id)
                if current:
                    current['status'] = 'cancelled' if cancelled else ('done' if (result or {}).get('success') else 'failed')
                    current['result'] = result or {
                        'success': False,
                        'output': '任务已取消。' if cancelled else '任务未返回结果。',
                    }
                    current['finished_at'] = self._ports.wall_time()
                    current['elapsed_ms'] = elapsed_ms
                    self._prune_locked()

    def _owned_job_locked(self, session_id: str, job_id: str) -> AdminJob | None:
        job = self._jobs.get(str(job_id or ''))
        return job if job and job.get('session_id') == session_id else None

    @contextmanager
    def status(self, session_id: str, job_id: str) -> Iterator[JobPayload | None]:
        # Preserve the guard through the caller's response serialization.
        with self._guard:
            self._prune_locked()
            job = self._owned_job_locked(session_id, job_id)
            yield _job_payload(job) if job is not None else None

    @contextmanager
    def cancel(self, session_id: str, job_id: str) -> Iterator[tuple[JobPayload | None, bool]]:
        """Yield the projection and whether this request handled a non-terminal job."""
        # Cancel deliberately does not prune. Missing and terminal responses retain the guard.
        with self._guard:
            job = self._owned_job_locked(session_id, job_id)
            if job is None:
                yield None, False
                return
            if job.get('status') in _TERMINAL_STATUSES:
                yield _job_payload(job), False
                return
            job['cancel_requested'] = True
            if job.get('status') == 'queued':
                job['status'] = 'cancelled'
                job['finished_at'] = self._ports.wall_time()
                job['elapsed_ms'] = 0.0
                job['result'] = {'success': False, 'output': '任务已取消。'}
            payload = _job_payload(job)
        yield payload, True


def _job_payload(job: AdminJob, *, include_result: bool = True) -> JobPayload:
    payload: JobPayload = {
        'job_id': job.get('id'),
        'request_id': job.get('request_id'),
        'status': job.get('status'),
        'command': job.get('display_line'),
        'created_at': job.get('created_at'),
        'started_at': job.get('started_at'),
        'finished_at': job.get('finished_at'),
        'elapsed_ms': job.get('elapsed_ms'),
        'cancel_requested': bool(job.get('cancel_requested')),
    }
    if include_result and job.get('status') in _TERMINAL_STATUSES:
        payload['result'] = deepcopy(job.get('result') or {
            'success': False,
            'output': '任务已取消。',
        })
    return payload
