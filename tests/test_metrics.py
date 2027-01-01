"""Verify request and resource metrics without sharing registries between apps."""

import csv
import math
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import psutil
import pytest
from filelock import Timeout
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY
from prometheus_client.parser import text_string_to_metric_families

from system_resource_monitor import logger, metrics, monitor
from system_resource_monitor.api import create_app


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(
        monitor,
        "get_system_info",
        lambda: {
            "timestamp": "2026-12-31T12:00:00",
            "cpu_percent": 12.5,
            "memory_percent": 40.0,
            "disk_percent": 75.0,
        },
    )
    return create_app({"TESTING": True, "DATA_DIR": tmp_path})


def value(app, name, labels=None):
    return app.extensions["metrics"].registry.get_sample_value(name, labels or {})


@pytest.mark.parametrize(
    "method,path,kwargs,status,endpoint,normalized_method",
    [
        ("GET", "/health", {}, 200, "/health", "GET"),
        ("GET", "/status?file=private.csv", {}, 400, "/status", "GET"),
        ("POST", "/record", {"json": {"private": "data"}}, 400, "/record", "POST"),
        ("POST", "/record", {"data": "x" * 1025}, 413, "/record", "POST"),
        ("GET", "/users/private-id", {}, 404, "unmatched", "GET"),
        ("GET", "/record", {}, 405, "unmatched", "GET"),
        ("PRIVATE_METHOD", "/private-path", {}, 404, "unmatched", "OTHER"),
        ("GET", "/metrics?private=value", {}, 400, "/metrics", "GET"),
    ],
)
def test_requests_include_validation_errors_and_bounded_labels(
    app, method, path, kwargs, status, endpoint, normalized_method
):
    response = app.test_client().open(path, method=method, **kwargs)
    assert response.status_code == status
    labels = {"endpoint": endpoint, "method": normalized_method}
    assert value(app, "http_requests_total", {**labels, "status": str(status)}) == 1
    assert value(app, "http_request_duration_seconds_count", labels) == 1
    assert value(app, "http_request_duration_seconds_sum", labels) >= 0


def test_histogram_observations_and_buckets(app, monkeypatch):
    readings = iter([10.0, 10.2])
    monkeypatch.setattr(metrics, "perf_counter", lambda: next(readings))
    assert app.test_client().get("/health").status_code == 200
    labels = {"endpoint": "/health", "method": "GET"}
    assert value(app, "http_request_duration_seconds_sum", labels) == pytest.approx(0.2)
    for bound, expected in [("0.1", 0), ("0.25", 1), ("+Inf", 1)]:
        assert (
            value(app, "http_request_duration_seconds_bucket", {**labels, "le": bound})
            == expected
        )


def test_scrapes_are_valid_text_without_self_instrumentation_or_sensor_reads(
    app, monkeypatch
):
    sensor = Mock(side_effect=AssertionError("scrapes must not sample"))
    monkeypatch.setattr(monitor, "get_system_info", sensor)
    client = app.test_client()
    first = client.get("/metrics")
    second = client.get("/metrics")
    assert first.status_code == 200
    assert first.content_type == CONTENT_TYPE_LATEST
    assert first.mimetype == "text/plain"
    assert first.data == second.data
    assert client.head("/metrics").status_code == 200
    assert first.data == client.get("/metrics").data
    parsed = list(text_string_to_metric_families(first.text))
    assert parsed
    assert "resource_samples_total 0.0" in first.text
    assert "process_" not in first.text and "python_gc_" not in first.text
    assert list(app.config["DATA_DIR"].iterdir()) == []
    sensor.assert_not_called()
    for resource in ("cpu", "memory", "disk"):
        assert math.isnan(value(app, f"resource_{resource}_usage_percent"))


def test_status_updates_gauges_without_counting_a_persisted_sample(app):
    assert app.test_client().get("/status").status_code == 200
    assert value(app, "resource_samples_total") == 0
    for resource, expected in [("cpu", 12.5), ("memory", 40), ("disk", 75)]:
        assert value(app, f"resource_{resource}_usage_percent") == expected


def test_success_counter_increments_only_after_persistence_returns(app, monkeypatch):
    original = logger.append_measurement

    def persist(data, path):
        assert value(app, "resource_samples_total") == 0
        original(data, path)
        assert value(app, "resource_samples_total") == 0

    monkeypatch.setattr(logger, "append_measurement", persist)
    assert app.test_client().post("/record").status_code == 201
    assert value(app, "resource_samples_total") == 1
    assert (app.config["DATA_DIR"] / "system_metrics.csv").is_file()


@pytest.mark.parametrize(
    "error,status,reason",
    [
        (PermissionError("private/path"), 500, "storage"),
        (Timeout("private/path"), 503, "lock_timeout"),
    ],
)
def test_failed_writes_do_not_count_samples(app, monkeypatch, error, status, reason):
    monkeypatch.setattr(logger, "append_measurement", Mock(side_effect=error))
    assert app.test_client().post("/record").status_code == status
    assert value(app, "resource_samples_total") == 0
    assert value(app, "resource_collection_failures_total", {"reason": reason}) == 1
    assert (
        value(
            app,
            "http_requests_total",
            {"endpoint": "/record", "method": "POST", "status": str(status)},
        )
        == 1
    )
    assert value(app, "resource_cpu_usage_percent") == 12.5


@pytest.mark.parametrize("path,method", [("/status", "GET"), ("/record", "POST")])
@pytest.mark.parametrize("error", [OSError("private details"), psutil.AccessDenied()])
def test_sensor_failure_metrics(app, monkeypatch, path, method, error):
    monkeypatch.setattr(monitor, "get_system_info", Mock(side_effect=error))
    assert app.test_client().open(path, method=method).status_code == 503
    assert value(app, "resource_collection_failures_total", {"reason": "sensor"}) == 1
    assert value(app, "resource_samples_total") == 0
    assert math.isnan(value(app, "resource_cpu_usage_percent"))
    assert (
        value(
            app,
            "http_requests_total",
            {"endpoint": path, "method": method, "status": "503"},
        )
        == 1
    )


def test_unexpected_error_is_observed_as_http_500(app, monkeypatch):
    app.config["PROPAGATE_EXCEPTIONS"] = False
    monkeypatch.setattr(
        monitor, "get_system_info", Mock(side_effect=RuntimeError("failure"))
    )
    assert app.test_client().get("/status").status_code == 500
    assert (
        value(
            app,
            "http_requests_total",
            {"endpoint": "/status", "method": "GET", "status": "500"},
        )
        == 1
    )
    assert (
        value(
            app,
            "http_request_duration_seconds_count",
            {"endpoint": "/status", "method": "GET"},
        )
        == 1
    )


def test_registry_isolation(app, tmp_path):
    second = create_app({"TESTING": True, "DATA_DIR": tmp_path / "second"})
    app.test_client().post("/record")
    assert value(second, "resource_samples_total") == 0
    assert value(app, "resource_samples_total") == 1
    assert REGISTRY.get_sample_value("resource_samples_total") is None
    assert math.isnan(value(second, "resource_cpu_usage_percent"))


def test_concurrent_recordings_and_unknown_paths_keep_exact_counts(app):
    def execute(index):
        with app.test_client() as client:
            assert client.post("/record").status_code == 201
            assert client.get(f"/unknown/{index}?private={index}").status_code == 400

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(execute, range(32)))
    assert value(app, "resource_samples_total") == 32
    assert (
        value(
            app,
            "http_requests_total",
            {"endpoint": "/record", "method": "POST", "status": "201"},
        )
        == 32
    )
    assert (
        value(
            app,
            "http_requests_total",
            {"endpoint": "unmatched", "method": "GET", "status": "400"},
        )
        == 32
    )
    assert (
        value(
            app,
            "http_request_duration_seconds_count",
            {"endpoint": "/record", "method": "POST"},
        )
        == 32
    )
    with (app.config["DATA_DIR"] / "system_metrics.csv").open() as file:
        assert len(list(csv.DictReader(file))) == 32
    text = app.test_client().get("/metrics").text
    for private in ("/unknown/", "private", str(app.config["DATA_DIR"])):
        assert private not in text
