"""Check request correlation, JSON service output, and CLI compatibility."""

import io
import json
import logging
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from unittest.mock import Mock
from uuid import UUID

import pytest
from flask import g

from system_resource_monitor import gunicorn_logging, monitor
from system_resource_monitor.api import create_app
from system_resource_monitor.json_logging import JsonFormatter


@pytest.fixture
def logged_app(tmp_path):
    app = create_app({"TESTING": True, "DATA_DIR": tmp_path})
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    previous_level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    try:
        yield app, stream
    finally:
        root.removeHandler(handler)
        root.setLevel(previous_level)


def records(stream):
    lines = stream.getvalue().splitlines()
    assert lines
    result = [json.loads(line) for line in lines]
    for entry in result:
        assert {"timestamp", "level", "message", "trace_id"} <= entry.keys()
        assert datetime.fromisoformat(entry["timestamp"]).utcoffset() == timedelta(0)
    return result


def test_json_formatter_escapes_newlines_and_has_null_nonrequest_trace():
    record = logging.LogRecord(
        "application", logging.INFO, __file__, 1, "Line one\nLine two", (), None
    )
    text = JsonFormatter().format(record)
    assert len(text.splitlines()) == 1
    assert json.loads(text)["message"] == "Line one\nLine two"
    assert json.loads(text)["trace_id"] is None


def test_development_server_diagnostics_do_not_expose_request_targets():
    record = logging.LogRecord(
        "werkzeug",
        logging.INFO,
        __file__,
        1,
        "GET /status?token=sensitive-development-query",
        (),
        None,
    )
    text = JsonFormatter().format(record)
    assert json.loads(text)["message"] == "Werkzeug server diagnostic"
    assert "sensitive-development-query" not in text


@pytest.mark.parametrize(
    "path,method,kwargs,status",
    [
        ("/health", "GET", {}, 200),
        ("/missing/private-value", "GET", {}, 404),
        ("/record", "GET", {}, 405),
        ("/status?token=sensitive-query", "GET", {}, 400),
        ("/record", "POST", {"json": {"password": "sensitive-body"}}, 400),
        ("/record", "POST", {"data": "sensitive-body" * 100}, 413),
    ],
)
def test_request_logs_have_matching_trace_and_no_sensitive_data(
    logged_app, path, method, kwargs, status
):
    app, stream = logged_app
    response = app.test_client().open(
        path,
        method=method,
        headers={
            "X-Trace-ID": "untrusted-client-id",
            "Authorization": "Bearer sensitive-header",
        },
        **kwargs,
    )
    assert response.status_code == status
    trace = response.headers["X-Trace-ID"]
    assert UUID(trace).version == 4
    entries = records(stream)
    assert len(entries) == 2
    assert [r["message"] for r in entries] == [
        "HTTP request started",
        "HTTP request completed",
    ]
    assert {r["trace_id"] for r in entries} == {trace}
    assert entries[-1]["status"] == status
    assert entries[-1]["duration_seconds"] >= 0
    for sensitive in [
        "sensitive-query",
        "sensitive-body",
        "sensitive-header",
        "private-value",
        "untrusted-client-id",
    ]:
        assert sensitive not in stream.getvalue()


def test_module_logs_and_success_counter_share_request_trace(logged_app, monkeypatch):
    app, stream = logged_app
    monkeypatch.setattr(
        monitor,
        "get_system_info",
        lambda: {"cpu_percent": 1, "memory_percent": 2, "disk_percent": 3},
    )
    response = app.test_client().post("/record")
    assert response.status_code == 201
    entries = records(stream)
    assert len(entries) == 3
    assert any(r["message"].startswith("Appended measurement") for r in entries)
    assert {r["trace_id"] for r in entries} == {response.headers["X-Trace-ID"]}
    registry = app.extensions["metrics"].registry
    assert registry.get_sample_value("resource_samples_total") == 1
    assert (
        registry.get_sample_value(
            "http_requests_total",
            {"endpoint": "/record", "method": "POST", "status": "201"},
        )
        == 1
    )


def test_sensor_exception_is_single_line_json_without_exception_values(
    logged_app, monkeypatch
):
    app, stream = logged_app

    def fail():
        try:
            raise OSError("sensitive-exception-value")
        except OSError:
            logging.getLogger(monitor.__name__).critical(
                "Sensor unavailable", exc_info=True
            )
            raise

    monkeypatch.setattr(monitor, "get_system_info", fail)
    response = app.test_client().get("/status")
    assert response.status_code == 503
    entries = records(stream)
    assert {r["trace_id"] for r in entries} == {response.headers["X-Trace-ID"]}
    failure = next(r for r in entries if "exception" in r)
    assert failure["exception"]["type"] == "OSError"
    assert failure["exception"]["stack"][-1]["function"] == "fail"
    assert "sensitive-exception-value" not in stream.getvalue()


def test_unexpected_exception_returns_correlated_json_500(logged_app, monkeypatch):
    app, stream = logged_app
    monkeypatch.setattr(
        monitor,
        "get_system_info",
        Mock(side_effect=RuntimeError("private exception data")),
    )
    response = app.test_client().get("/status")
    assert response.status_code == 500
    assert response.json == {"error": "Internal server error."}
    entries = records(stream)
    assert all(r["trace_id"] == response.headers["X-Trace-ID"] for r in entries)
    assert any(r.get("exception", {}).get("type") == "RuntimeError" for r in entries)
    assert "private exception data" not in stream.getvalue()


def test_trace_ids_do_not_leak_between_concurrent_requests(logged_app, monkeypatch):
    app, stream = logged_app
    barrier = threading.Barrier(4)

    def collect():
        logging.getLogger(monitor.__name__).info("Sensor operation started")
        trace = g.trace_id
        barrier.wait(timeout=5)
        assert g.trace_id == trace
        logging.getLogger(monitor.__name__).info("Sensor operation completed")
        return {"cpu_percent": 1, "memory_percent": 2, "disk_percent": 3}

    monkeypatch.setattr(monitor, "get_system_info", collect)

    def request(_):
        return app.test_client().get("/status").headers["X-Trace-ID"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        traces = list(pool.map(request, range(8)))
    assert len(set(traces)) == 8
    entries = records(stream)
    for trace in traces:
        assert [r["message"] for r in entries if r["trace_id"] == trace] == [
            "HTTP request started",
            "Sensor operation started",
            "Sensor operation completed",
            "HTTP request completed",
        ]
    logging.getLogger(monitor.__name__).info("Outside request")
    assert records(stream)[-1]["trace_id"] is None


def test_service_configuration_is_idempotent_and_logs_uncaught_exceptions():
    code = """
import logging,sys,threading
from system_resource_monitor.json_logging import configure_json_logging
configure_json_logging()
configure_json_logging()
logging.getLogger('system_resource_monitor').info('One startup entry')
def fail():
    raise ValueError('private thread error')
t=threading.Thread(target=fail);t.start();t.join()
try:
    raise RuntimeError('private main error')
except RuntimeError:
    sys.excepthook(*sys.exc_info())
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert not result.stdout
    entries = [json.loads(line) for line in result.stderr.splitlines()]
    assert len(entries) == 3
    assert all(r["trace_id"] is None for r in entries)
    assert "private thread error" not in result.stderr
    assert "private main error" not in result.stderr


def test_gunicorn_access_uses_saved_trace_after_request_context_ends(
    logged_app, monkeypatch
):
    app, stream = logged_app
    monkeypatch.setattr(gunicorn_logging, "configure_json_logging", lambda: None)
    server = gunicorn_logging.JsonGunicornLogger(Mock())
    server.error_log.propagate = True
    server.access_log.propagate = True
    response = app.test_client().get("/health")
    trace = response.headers["X-Trace-ID"]
    server.access(
        Mock(status="200 OK"),
        Mock(uri="/health?token=private-access"),
        {
            "system_monitor.trace_id": trace,
            "system_monitor.fields": {"endpoint": "/health", "method": "GET"},
        },
        timedelta(seconds=0.1),
    )
    server.warning("Invalid request: Authorization private-server-error")
    entries = records(stream)
    assert entries[-2]["trace_id"] == trace
    assert entries[-2]["status"] == 200
    assert "private-access" not in stream.getvalue()
    assert "private-server-error" not in stream.getvalue()
