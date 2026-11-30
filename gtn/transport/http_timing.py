"""Opt-in, response-header timing for a reviewed public Flask route."""

from time import perf_counter_ns

from flask import Flask, Response, request


_EXTENSION_KEY = "gtn_http_timing"
_START_KEY = "gtn.http_timing_start_ns"
_HEADER = "Server-Timing"


def install_http_timing(app: Flask, *, enabled: bool = False) -> None:
    """Install once at startup, before the application's other request hooks.

    Without an explicit True this is a no-op: no hooks or per-request work.
    Select the setting at startup and restart without it to turn timing off.
    """
    if enabled is not True or _EXTENSION_KEY in app.extensions:
        return

    app.before_request(_start_http_timing)
    app.after_request(_finish_http_timing)
    app.extensions[_EXTENSION_KEY] = True


def _start_http_timing() -> None:
    if request.method not in ("GET", "HEAD"):
        return
    rule = request.url_rule
    if (
        rule is not None
        and rule.rule == "/api/maintenance/notice"
        and rule.endpoint == "api_maintenance_notice"
    ):
        request.environ[_START_KEY] = perf_counter_ns()


def _finish_http_timing(response: Response) -> Response:
    started_ns = request.environ.pop(_START_KEY, None)
    if (
        started_ns is not None
        and response.status_code == 200
        and not response.direct_passthrough
        and response.is_sequence
        and _HEADER not in response.headers
    ):
        elapsed_ms = (perf_counter_ns() - started_ns) / 1_000_000
        response.headers.add(_HEADER, f"gtn_app;dur={elapsed_ms:.1f}")
    return response
