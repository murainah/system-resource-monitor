"""Verify bounded lock contention, correlated failures and intact CSV recovery."""

import io
import json
import logging
import runpy
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from filelock import Timeout

from system_resource_monitor import monitor
from system_resource_monitor.api import create_app
from system_resource_monitor.json_logging import JsonFormatter
from system_resource_monitor.storage import csv_lock

DEMO = runpy.run_path(str(Path(__file__).parents[1] / "scripts/demonstrate_failure.py"))


def command(path, seconds=30):
    return [sys.executable, "-c", DEMO["LOCK_HOLDER"], str(path), str(seconds)]


@pytest.mark.parametrize("ending", ["eof", "sigint", "sigterm", "watchdog", "killed"])
def test_lock_holder_is_bounded_and_never_changes_csv(tmp_path, ending):
    path = tmp_path / "system_metrics.csv"
    original = b"cpu_percent,memory_percent,disk_percent\n10,20,30\n"
    path.write_bytes(original)
    seconds = 1 if ending == "watchdog" else 30
    holder = subprocess.Popen(
        command(path, seconds), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout.readline() == "locked\n"
        with pytest.raises(Timeout), csv_lock(path).acquire(timeout=0):
            pass
        if ending == "eof":
            holder.stdin.close()
        elif ending in ("sigint", "sigterm", "killed"):
            holder.send_signal(
                {
                    "sigint": signal.SIGINT,
                    "sigterm": signal.SIGTERM,
                    "killed": signal.SIGKILL,
                }[ending]
            )
        holder.wait(timeout=5)
        assert holder.returncode == (-signal.SIGKILL if ending == "killed" else 0)
        with csv_lock(path).acquire(timeout=0):
            assert path.read_bytes() == original
    finally:
        holder.stdin.close()
        if holder.poll() is None:
            holder.kill()
        holder.wait(timeout=5)
        holder.stdout.close()


def test_interrupted_host_context_releases_lock(tmp_path):
    path = tmp_path / "system_metrics.csv"
    with pytest.raises(KeyboardInterrupt), DEMO["held_lock"](command(path)):
        with pytest.raises(Timeout), csv_lock(path).acquire(timeout=0):
            pass
        raise KeyboardInterrupt
    with csv_lock(path).acquire(timeout=0):
        assert not path.exists()


def test_real_lock_timeout_has_correlated_logs_metrics_and_intact_recovery(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        monitor,
        "get_system_info",
        lambda: {"cpu_percent": 10, "memory_percent": 20, "disk_percent": 30},
    )
    app = create_app({"TESTING": True, "DATA_DIR": tmp_path})
    client = app.test_client()
    assert client.post("/record").status_code == 201
    path = tmp_path / "system_metrics.csv"
    original = path.read_bytes()
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    try:
        with DEMO["held_lock"](command(path)):
            started = time.monotonic()
            response = client.post("/record")
            assert 9 <= time.monotonic() - started < 20
            assert response.status_code == 503
            assert response.json == {"error": "Storage is busy; retry later."}
            assert path.read_bytes() == original
            assert client.get("/health").status_code == 200
            assert client.get("/metrics").status_code == 200
        entries = [json.loads(line) for line in output.getvalue().splitlines()]
        correlated = [
            entry
            for entry in entries
            if entry["trace_id"] == response.headers["X-Trace-ID"]
        ]
        assert correlated[0]["message"] == "HTTP request started"
        assert correlated[-1]["message"] == "HTTP request completed"
        assert correlated[-1]["level"] == "ERROR"
        assert correlated[-1]["status"] == 503
        warning = next(
            entry for entry in correlated if entry["message"] == "CSV storage is busy"
        )
        assert warning["level"] == "WARNING"
        assert any(
            entry["level"] == "ERROR"
            and entry["message"].startswith("Cannot write measurement")
            for entry in correlated
        )
        registry = app.extensions["metrics"].registry
        assert registry.get_sample_value("resource_samples_total") == 1
        assert (
            registry.get_sample_value(
                "resource_collection_failures_total", {"reason": "lock_timeout"}
            )
            == 1
        )
        assert (
            registry.get_sample_value(
                "http_requests_total",
                {"endpoint": "/record", "method": "POST", "status": "503"},
            )
            == 1
        )
        assert client.post("/record").status_code == 201
        assert client.get("/report").json["sample_count"] == 2
        assert path.read_bytes().startswith(original)
        assert registry.get_sample_value("resource_samples_total") == 2
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
