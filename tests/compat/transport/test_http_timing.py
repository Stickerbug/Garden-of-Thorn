"""Run against synthetic Flask apps; do not import GTN's composition root."""

import pytest
from flask import Flask, Response
from flask.sessions import SecureCookieSessionInterface

from gtn.transport import http_timing as timing


_ROUTE = "/api/maintenance/notice"
_ENDPOINT = "api_maintenance_notice"
_HEADER = "Server-Timing"


def _notice():
    response = Response("synthetic notice", mimetype="text/plain")
    response.headers["Cache-Control"] = "no-store"
    response.set_etag("synthetic-revision")
    response.set_cookie("synthetic_one", "a")
    response.set_cookie("synthetic_two", "b")
    return response


def _make_app(enabled, view=_notice, *, rule=_ROUTE, endpoint=_ENDPOINT):
    app = Flask(__name__)
    app.testing = True
    if enabled is not None:
        timing.install_http_timing(app, enabled=enabled)
    app.add_url_rule(rule, endpoint, view, methods=["GET", "POST"])
    app.add_url_rule("/alias", endpoint, view)

    @app.after_request
    def existing_header(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    return app


def _assert_same(original, instrumented, *, added=False):
    assert instrumented.status == original.status
    assert instrumented.get_data() == original.get_data()
    headers = instrumented.headers.to_wsgi_list()
    if added:
        headers = [(key, value) for key, value in headers if key.lower() != _HEADER.lower()]
    assert headers == original.headers.to_wsgi_list()


def _clock(monkeypatch, *values):
    readings = iter(values)
    monkeypatch.setattr(timing, "perf_counter_ns", lambda: next(readings))
    return readings


def test_default_off_does_not_register_or_call_anything(monkeypatch):
    app = _make_app(None)
    original = app.test_client().get(_ROUTE)
    before = {scope: tuple(funcs) for scope, funcs in app.before_request_funcs.items()}
    after = {scope: tuple(funcs) for scope, funcs in app.after_request_funcs.items()}
    extensions = app.extensions.copy()
    wsgi = app.wsgi_app
    _clock(monkeypatch)

    # The off path remains a no-op even after Flask has served a request.
    timing.install_http_timing(app)
    timing.install_http_timing(app, enabled=False)

    assert app.before_request_funcs == {scope: list(funcs) for scope, funcs in before.items()}
    assert app.after_request_funcs == {scope: list(funcs) for scope, funcs in after.items()}
    assert app.extensions == extensions
    assert app.wsgi_app == wsgi
    _assert_same(original, app.test_client().get(_ROUTE))


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_enabled_adds_only_fixed_metric_to_successful_reads(monkeypatch, method):
    bare, enabled = _make_app(None), _make_app(True)
    timing.install_http_timing(enabled, enabled=True)  # Do not double-register.
    readings = _clock(monkeypatch, 0, 1_234_567)
    request_options = {
        "method": method,
        "query_string": {"note": "synthetic-query"},
        "headers": {"X-Synthetic": "synthetic-header"},
    }
    original = bare.test_client().open(_ROUTE, **request_options)
    instrumented = enabled.test_client().open(_ROUTE, **request_options)

    _assert_same(original, instrumented, added=True)
    assert instrumented.headers.getlist(_HEADER) == ["gtn_app;dur=1.2"]
    assert instrumented.get_data() == (b"" if method == "HEAD" else b"synthetic notice")
    assert list(readings) == []


def test_startup_hook_order_excludes_session_open_and_save(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "synthetic-secret"
    events = []

    class RecordingSession(SecureCookieSessionInterface):
        def open_session(self, app, request):
            events.append("open session")
            return super().open_session(app, request)

        def save_session(self, app, session, response):
            events.append("save session")
            return super().save_session(app, session, response)

    def clock():
        events.append("clock")
        return len(events) * 1_000_000

    def existing_before():
        events.append("before")

    def view():
        events.append("view")
        return "synthetic"

    def existing_after(response):
        events.append("after")
        return response

    app.session_interface = RecordingSession()
    monkeypatch.setattr(timing, "perf_counter_ns", clock)
    timing.install_http_timing(app, enabled=True)
    app.before_request(existing_before)
    app.add_url_rule(_ROUTE, _ENDPOINT, view)
    app.after_request(existing_after)

    response = app.test_client().get(_ROUTE)
    assert events == ["open session", "clock", "before", "view", "after", "clock", "save session"]
    assert response.headers.getlist(_HEADER) == ["gtn_app;dur=4.0"]


@pytest.mark.parametrize(("method", "path"), [
    ("POST", _ROUTE), ("OPTIONS", _ROUTE), ("GET", "/alias"),
    ("GET", "/missing"), ("HEAD", "/missing"), ("PUT", _ROUTE),
])
def test_other_methods_and_paths_leave_responses_untimed(monkeypatch, method, path):
    _clock(monkeypatch)
    original = _make_app(None).test_client().open(path, method=method)
    instrumented = _make_app(True).test_client().open(path, method=method)
    _assert_same(original, instrumented)


@pytest.mark.parametrize(("rule", "endpoint"), [
    ("/api/maintenance/<kind>", _ENDPOINT),
    (_ROUTE, "other_endpoint"),
])
def test_both_matched_rule_template_and_endpoint_must_match(monkeypatch, rule, endpoint):
    _clock(monkeypatch)
    app = _make_app(True, lambda **_values: "synthetic", rule=rule, endpoint=endpoint)
    response = app.test_client().get(_ROUTE)
    assert response.status_code == 200
    assert _HEADER not in response.headers


@pytest.mark.parametrize("status", [204, 302, 304, 403, 429, 500])
def test_non_200_responses_and_their_headers_are_untouched(monkeypatch, status):
    readings = _clock(monkeypatch, 123)

    def view():
        response = _notice()
        response.status_code = status
        if status == 302:
            response.headers["Location"] = "/alias"
        if status == 429:
            response.headers["Retry-After"] = "10"
        return response

    original = _make_app(None, view).test_client().get(_ROUTE)
    instrumented = _make_app(True, view).test_client().get(_ROUTE)
    _assert_same(original, instrumented)
    assert instrumented.status_code == status
    assert list(readings) == []


def test_preserves_all_existing_server_timing_header_values(monkeypatch):
    _clock(monkeypatch, 123)

    def view():
        response = _notice()
        response.headers.add("server-timing", 'other;desc="synthetic"')
        response.headers.add("Server-Timing", "gtn_app;dur=9.0")
        return response

    original = _make_app(None, view).test_client().get(_ROUTE)
    instrumented = _make_app(True, view).test_client().get(_ROUTE)
    _assert_same(original, instrumented)
    assert instrumented.headers.getlist(_HEADER) == ['other;desc="synthetic"', "gtn_app;dur=9.0"]


@pytest.mark.parametrize("passthrough", [False, True])
def test_leaves_nonbuffered_or_direct_passthrough_body_alone(monkeypatch, passthrough):
    _clock(monkeypatch, 123)

    def view():
        chunks = [b"synthetic", b" stream"]
        return Response(chunks if passthrough else iter(chunks), direct_passthrough=passthrough)

    original = _make_app(None, view).test_client().get(_ROUTE)
    instrumented = _make_app(True, view).test_client().get(_ROUTE)
    _assert_same(original, instrumented)
    assert instrumented.get_data() == b"synthetic stream"


def test_guard_short_circuit_does_not_add_a_timing_header(monkeypatch):
    _clock(monkeypatch, 123)
    app = _make_app(True, lambda: pytest.fail("view must not run"))

    @app.before_request
    def existing_guard():
        return "synthetic limit", 429, {"Retry-After": "10"}

    response = app.test_client().get(_ROUTE)
    assert response.status_code == 429
    assert response.get_data() == b"synthetic limit"
    assert response.headers["Retry-After"] == "10"
    assert _HEADER not in response.headers
