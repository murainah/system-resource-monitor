"""Exercise the HTTP interface with real CSV persistence and mocked sensors."""

import csv
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import psutil
import pytest
from filelock import Timeout

from system_resource_monitor import logger, monitor, report
from system_resource_monitor.api import create_app


@pytest.fixture
def measurement():
    return {
        "timestamp": "2026-12-31T12:00:00",
        "cpu_percent": 12.5,
        "memory_percent": 40.0,
        "memory_used_gb": 4.0,
        "memory_total_gb": 10.0,
        "disk_percent": 75.0,
        "disk_used_gb": 75.0,
        "disk_total_gb": 100.0,
    }


@pytest.fixture
def app(tmp_path, monkeypatch, measurement):
    monkeypatch.setattr(monitor, "get_system_info", lambda: measurement)
    return create_app({"TESTING": True, "DATA_DIR": tmp_path / "data"})


@pytest.fixture
def client(app):
    return app.test_client()


def test_health_does_not_collect_or_write(client, app, monkeypatch):
    sensor = Mock(side_effect=AssertionError("health must not sample"))
    monkeypatch.setattr(monitor, "get_system_info", sensor)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json == {"status": "ok"}
    assert list(app.config["DATA_DIR"].iterdir()) == []
    sensor.assert_not_called()


def test_status_returns_measurement_without_recording(client, app, measurement):
    response = client.get("/status")

    assert response.status_code == 200
    assert response.json == measurement
    assert list(app.config["DATA_DIR"].iterdir()) == []


def test_record_persists_response_and_report_reuses_statistics(
    client, app, measurement, monkeypatch
):
    response = client.post("/record")

    assert response.status_code == 201
    assert response.json == measurement
    path = app.config["DATA_DIR"] / "system_metrics.csv"
    with path.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 1
    assert rows[0]["timestamp"] == measurement["timestamp"]
    assert float(rows[0]["cpu_percent"]) == measurement["cpu_percent"]

    monkeypatch.setattr(
        monitor, "get_system_info", lambda: {**measurement, "cpu_percent": 27.5}
    )
    assert client.post("/record").status_code == 201
    summary = client.get("/report")

    assert summary.status_code == 200
    assert summary.json == report.read_report(path)
    assert summary.json == {
        "sample_count": 2,
        "metrics": {
            "cpu_percent": {"average": 20.0, "minimum": 12.5, "maximum": 27.5},
            "memory_percent": {"average": 40.0, "minimum": 40.0, "maximum": 40.0},
            "disk_percent": {"average": 75.0, "minimum": 75.0, "maximum": 75.0},
        },
    }


def test_report_missing_file(client):
    response = client.get("/report")

    assert response.status_code == 404
    assert response.json == {"error": "No metrics file found."}


@pytest.mark.parametrize("content", ["", "cpu_percent,memory_percent,disk_percent\n"])
def test_empty_report(client, app, content):
    (app.config["DATA_DIR"] / "system_metrics.csv").write_text(content)

    response = client.get("/report")

    assert response.status_code == 200
    assert response.json == {"sample_count": 0, "metrics": {}}


@pytest.mark.parametrize(
    "content",
    [
        'cpu_percent,memory_percent,disk_percent\n"unclosed,40,70\n',
        "unexpected_column\n12\n",
        "cpu_percent,memory_percent,disk_percent\noops,40,70\n",
        "cpu_percent,memory_percent,disk_percent\nnan,40,70\n",
        "cpu_percent,memory_percent,disk_percent\ninf,40,70\n",
    ],
)
def test_invalid_stored_data_is_a_json_error(client, app, content):
    (app.config["DATA_DIR"] / "system_metrics.csv").write_text(content)

    response = client.get("/report")

    assert response.status_code == 500
    assert response.json == {"error": "Stored metrics are invalid."}


@pytest.mark.parametrize("error", [OSError("private details"), psutil.AccessDenied()])
def test_status_sensor_failure(client, monkeypatch, error):
    monkeypatch.setattr(monitor, "get_system_info", Mock(side_effect=error))

    response = client.get("/status")

    assert response.status_code == 503
    assert response.json == {"error": "Resource measurement unavailable."}


@pytest.mark.parametrize("error", [OSError("private details"), psutil.AccessDenied()])
def test_record_sensor_failure_does_not_write(client, app, monkeypatch, error):
    monkeypatch.setattr(monitor, "get_system_info", Mock(side_effect=error))

    response = client.post("/record")

    assert response.status_code == 503
    assert response.json == {"error": "Resource measurement unavailable."}
    assert not (app.config["DATA_DIR"] / "system_metrics.csv").exists()


@pytest.mark.parametrize("endpoint,method", [("/record", "post"), ("/report", "get")])
def test_storage_failure_is_sanitized(client, app, monkeypatch, endpoint, method):
    (app.config["DATA_DIR"] / "system_metrics.csv").touch()
    monkeypatch.setattr(
        logger if method == "post" else report,
        "csv_lock",
        Mock(side_effect=PermissionError("private/path")),
    )

    response = getattr(client, method)(endpoint)

    assert response.status_code == 500
    assert response.json == {"error": "Storage operation failed."}


@pytest.mark.parametrize("endpoint,method", [("/record", "post"), ("/report", "get")])
def test_lock_timeout_returns_retryable_error(
    client, app, monkeypatch, endpoint, method
):
    (app.config["DATA_DIR"] / "system_metrics.csv").touch()
    monkeypatch.setattr(
        logger if method == "post" else report,
        "csv_lock",
        Mock(side_effect=Timeout("private/path")),
    )

    response = getattr(client, method)(endpoint)

    assert response.status_code == 503
    assert response.json == {"error": "Storage is busy; retry later."}


@pytest.mark.parametrize("endpoint", ["/health", "/status", "/record", "/report"])
def test_rejects_query_parameters(client, endpoint):
    method = client.post if endpoint == "/record" else client.get

    response = method(endpoint + "?file=../../outside.csv")

    assert response.status_code == 400
    assert "error" in response.json


@pytest.mark.parametrize("body", ['{"cpu_percent": 90}', "{invalid", "text"])
def test_record_rejects_request_body(client, app, body):
    response = client.post("/record", data=body, content_type="application/json")

    assert response.status_code == 400
    assert "error" in response.json
    assert not (app.config["DATA_DIR"] / "system_metrics.csv").exists()


def test_oversized_body_returns_json(client):
    response = client.post("/record", data="x" * 1025)

    assert response.status_code == 413
    assert "error" in response.json


def test_unknown_route_and_wrong_method_return_json(client):
    assert client.get("/missing").status_code == 404
    assert "error" in client.get("/missing").json
    response = client.get("/record")
    assert response.status_code == 405
    assert "POST" in response.headers["Allow"]
    assert "error" in response.json


def test_data_directory_from_environment(tmp_path, monkeypatch):
    directory = tmp_path / "configured"
    monkeypatch.setenv("SYSTEM_MONITOR_DATA_DIR", str(directory))
    app = create_app({"TESTING": True})

    assert directory.is_dir()
    assert app.test_client().get("/health").status_code == 200


def test_invalid_storage_configuration_fails_startup(tmp_path):
    path = tmp_path / "file"
    path.touch()

    with pytest.raises(OSError):
        create_app({"DATA_DIR": path})


def test_concurrent_api_recording_and_reporting(app):
    def record_and_report(_):
        with app.test_client() as client:
            assert client.post("/record").status_code == 201
            response = client.get("/report")
            assert response.status_code == 200
            assert response.json["sample_count"] >= 1

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(record_and_report, range(24)))

    summary = app.test_client().get("/report").json
    assert summary["sample_count"] == 24
    assert summary["metrics"]["cpu_percent"]["average"] == 12.5


def test_app_instances_use_independent_storage(tmp_path, monkeypatch, measurement):
    monkeypatch.setattr(monitor, "get_system_info", lambda: measurement)
    first = create_app({"TESTING": True, "DATA_DIR": tmp_path / "first"})
    second = create_app({"TESTING": True, "DATA_DIR": tmp_path / "second"})

    assert first.test_client().post("/record").status_code == 201
    assert second.test_client().get("/report").status_code == 404
