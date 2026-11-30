"""Admin command HTTP endpoints registered at their original host slot."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from flask import Flask, jsonify, request, session
from flask.typing import ResponseReturnValue

from gtn.application.admin_jobs import AdminJobs, JobPayload


class CommandExecutor(Protocol):
    def __call__(self, line: object, /, *, actor: str = ...) -> dict[str, object]: ...


class RateLimiter(Protocol):
    def __call__(self, key: str, /, *, limit: int, window: int) -> bool: ...


class CommandLock(Protocol):
    def acquire(self, *, blocking: bool) -> bool: ...
    def release(self) -> None: ...


@dataclass(frozen=True)
class AdminConsoleHttpPorts:
    execute_admin_command: CommandExecutor
    admin_completions: Callable[[str], list[str]]
    admin_event: Callable[[str, str], None]
    redact_admin_command_line: Callable[[object], str]
    admin_console_csrf_valid: Callable[[], bool]
    token_hex: Callable[[int], str]
    client_ip: Callable[[], str]
    rate_limiter: RateLimiter
    admin_console_command_runs_in_background: Callable[[str], bool]
    admin_console_command_lock: Callable[[], CommandLock]
    jobs: AdminJobs
    perf_counter: Callable[[], float]
    admin_console_completion_items: Callable[[str], list[dict[str, object]]]


def _job_response(payload: JobPayload | None) -> ResponseReturnValue:
    if payload is None:
        return jsonify({'success': False, 'error': '任务不存在'}), 404
    return jsonify({'success': True, **payload})


def install_admin_console_api(app: Flask, *, ports: AdminConsoleHttpPorts) -> None:
    """Register the six legacy routes; the host retains its request gates."""

    @app.route('/api/admin/command', methods=['POST'])
    def admin_command() -> ResponseReturnValue:
        data = request.get_json(silent=True) or {}
        line = data.get('line', '')
        try:
            result = ports.execute_admin_command(line)
        except ValueError as exc:
            result = {'success': False, 'output': str(exc)}
        except Exception as exc:
            ports.admin_event('error', f'command failed: {ports.redact_admin_command_line(line)}: {exc}')
            result = {'success': False, 'output': f'Command failed: {type(exc).__name__}: {exc}'}
        return jsonify(result)


    @app.route('/api/admin/complete')
    def admin_complete() -> ResponseReturnValue:
        return jsonify({'success': True, 'items': ports.admin_completions(request.args.get('line', ''))})


    @app.route('/api/adminconsole/command', methods=['POST'])
    def admin_console_command() -> ResponseReturnValue:
        if not ports.admin_console_csrf_valid():
            return jsonify({'success': False, 'error': 'csrf validation failed'}), 403
        data = request.get_json(silent=True) or {}
        line = str(data.get('line', '') or '')
        request_id = str(data.get('request_id', '') or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9._:-]{1,80}', request_id):
            request_id = f'server-{ports.token_hex(8)}'
        console_session_id = str(session.get('admin_console_session_id') or ports.client_ip())
        if not ports.rate_limiter(f'adminconsole-command:{console_session_id}', limit=30, window=10):
            ports.admin_event('security', f'admin console command rate limited session={console_session_id[:12]}')
            return jsonify({
                'success': False,
                'error': '命令提交过于频繁，请稍后再试。',
                'request_id': request_id,
            }), 429
        actor = f'adminconsole:{console_session_id[:10]}'
        if ports.admin_console_command_runs_in_background(line):
            command_lock = ports.admin_console_command_lock()
            if not command_lock.acquire(blocking=False):
                return jsonify({
                    'success': False,
                    'error': '上一条管理命令仍在执行。',
                    'request_id': request_id,
                }), 409
            command_lock.release()
            job = ports.jobs.create(console_session_id, request_id, line, actor)
            if not job:
                return jsonify({
                    'success': False,
                    'error': '上一项后台管理任务仍在执行。',
                    'request_id': request_id,
                }), 409
            return jsonify({'success': True, 'accepted': True, **job}), 202
        if ports.jobs.has_active_job(console_session_id):
            return jsonify({
                'success': False,
                'error': '上一项后台管理任务仍在执行。',
                'request_id': request_id,
            }), 409
        command_lock = ports.admin_console_command_lock()
        if not command_lock.acquire(blocking=False):
            return jsonify({
                'success': False,
                'error': '上一条管理命令仍在执行。',
                'request_id': request_id,
            }), 409
        started = ports.perf_counter()
        try:
            result = ports.execute_admin_command(line, actor=actor)
        except ValueError as exc:
            result = {'success': False, 'output': str(exc)}
        except Exception as exc:
            safe_line = ports.redact_admin_command_line(line)
            ports.admin_event('error', f'admin console command failed: {safe_line}: {exc}')
            result = {'success': False, 'output': f'Command failed: {type(exc).__name__}: {exc}'}
        finally:
            command_lock.release()
        result['request_id'] = request_id
        result['elapsed_ms'] = round((ports.perf_counter() - started) * 1000, 1)
        return jsonify(result)


    @app.route('/api/adminconsole/jobs/<job_id>')
    def admin_console_job_status(job_id: str) -> ResponseReturnValue:
        console_session_id = str(session.get('admin_console_session_id') or '')
        with ports.jobs.status(console_session_id, job_id) as payload:
            return _job_response(payload)


    @app.route('/api/adminconsole/jobs/<job_id>/cancel', methods=['POST'])
    def admin_console_job_cancel(job_id: str) -> ResponseReturnValue:
        if not ports.admin_console_csrf_valid():
            return jsonify({'success': False, 'error': 'csrf validation failed'}), 403
        console_session_id = str(session.get('admin_console_session_id') or '')
        with ports.jobs.cancel(console_session_id, job_id) as (payload, was_active):
            if payload is None or not was_active:
                return _job_response(payload)
            return jsonify({
                'success': True,
                'message': '已取消排队任务。' if payload.get('status') == 'cancelled' else '任务已开始执行，无法安全强制中断；已停止等待。',
                **payload,
            })


    @app.route('/api/adminconsole/complete')
    def admin_console_complete() -> ResponseReturnValue:
        console_session_id = str(session.get('admin_console_session_id') or ports.client_ip())
        if not ports.rate_limiter(f'adminconsole-complete:{console_session_id}', limit=80, window=10):
            return jsonify({'success': False, 'error': 'completion rate limited', 'items': []}), 429
        return jsonify({'success': True, 'items': ports.admin_console_completion_items(request.args.get('line', ''))})
