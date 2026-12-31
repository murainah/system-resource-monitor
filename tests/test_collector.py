"""Test collector request outcomes, retry delays, and shutdown behavior."""

import threading
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError, URLError

import pytest

from system_resource_monitor import collector


def test_record_once_posts_to_record_with_timeout():
    response = Mock(status=201)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    with patch.object(collector, "urlopen", return_value=response) as urlopen:
        assert collector.record_once("http://api:8000/", 2.5) == 201

    request = urlopen.call_args.args[0]
    assert request.full_url == "http://api:8000/record"
    assert request.method == "POST"
    urlopen.assert_called_once_with(request, timeout=2.5)
    response.read.assert_not_called()


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf")])
@pytest.mark.parametrize("setting", ["interval", "timeout"])
def test_run_rejects_invalid_timing_before_request(value, setting):
    stop = Mock()
    arguments = {
        "api_url": "http://api:8000",
        "interval": 1,
        "timeout": 1,
        "stop": stop,
    }
    arguments[setting] = value

    with pytest.raises(ValueError):
        collector.run(**arguments)

    stop.is_set.assert_not_called()


def test_timeout_is_not_immediately_retried_and_backoff_resets():
    stop = Mock()
    stop.is_set.side_effect = [False, False, False, True]
    statuses = iter(
        [TimeoutError("response outcome unknown"), 201, URLError("offline")]
    )
    waits = []

    def request(url, timeout):
        result = next(statuses)
        if isinstance(result, BaseException):
            raise result
        return result

    stop.wait.side_effect = lambda delay: waits.append(delay) or False
    with patch.object(collector, "record_once", side_effect=request) as record:
        collector.run("http://api:8000", interval=10, timeout=2, stop=stop)

    assert record.call_count == 3
    assert waits == [10, 10, 10]


def test_temporary_unavailability_uses_bounded_backoff():
    stop = Mock()
    stop.is_set.side_effect = [False] * 5 + [True]
    stop.wait.return_value = False
    with patch.object(
        collector, "record_once", side_effect=URLError("offline")
    ) as record:
        collector.run("http://api:8000", interval=40, timeout=1, stop=stop)

    assert record.call_count == 5
    assert stop.wait.call_args_list == [
        call(40),
        call(60),
        call(60),
        call(60),
        call(60),
    ]


def test_stop_event_ends_collection_without_waiting_for_interval():
    stop = threading.Event()
    stop.set()
    with patch.object(collector, "record_once") as record:
        collector.run("http://api:8000", interval=1, timeout=1, stop=stop)

    record.assert_not_called()


@pytest.fixture(autouse=True)
def isolated_health_file(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "HEALTH_FILE", tmp_path / "health.json")


def test_long_interval_is_never_shortened():
    stop = Mock()
    stop.is_set.side_effect = [False, False, True]
    with patch.object(collector, "record_once", side_effect=URLError("offline")):
        collector.run("http://api:8000", 300, 5, stop)
    assert stop.wait.call_args_list == [call(300), call(300)]


@pytest.mark.parametrize("status", [400, 404, 429, 500, 503])
def test_http_errors_are_returned_and_backed_off(status):
    with patch.object(
        collector, "urlopen", side_effect=HTTPError("url", status, "failed", {}, None)
    ):
        assert collector.record_once("http://api:8000", 1) == status
    stop = Mock()
    stop.is_set.side_effect = [False, False, True]
    with patch.object(collector, "record_once", side_effect=[status, 201]):
        collector.run("http://api:8000", 10, 1, stop)
    assert stop.wait.call_args_list == [call(10), call(10)]


def test_health_accepts_long_wait_but_rejects_stalled_progress():
    assert not collector.healthy()
    with patch.object(collector.time, "monotonic", return_value=100):
        collector.progress(305)
        assert collector.healthy()
    with patch.object(collector.time, "monotonic", return_value=411):
        assert not collector.healthy()


def test_outage_still_publishes_progress():
    stop = Mock()
    stop.is_set.side_effect = [False, True]
    with patch.object(collector, "record_once", side_effect=URLError("offline")):
        collector.run("http://api:8000", 300, 1, stop)
    assert collector.healthy()


@pytest.mark.parametrize("timeout", [5.01, 30])
def test_request_timeout_cannot_exceed_shutdown_budget(timeout):
    with pytest.raises(ValueError):
        collector.run("http://api:8000", 1, timeout)


def test_sigterm_during_active_request_exits_cleanly(tmp_path):
    import os
    import signal
    import subprocess
    import sys
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    received = threading.Event()
    release = threading.Event()

    class SlowAPI(BaseHTTPRequestHandler):
        def do_POST(self):
            received.set()
            release.wait(8)
            self.send_response(201)
            self.end_headers()

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowAPI)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    process = subprocess.Popen(
        [sys.executable, "-m", "system_resource_monitor.collector"],
        env={
            **os.environ,
            "COLLECTOR_API_URL": f"http://127.0.0.1:{server.server_port}",
            "COLLECTOR_REQUEST_TIMEOUT_SECONDS": "1",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert received.wait(5)
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        _, logs = process.communicate(timeout=5)
        assert process.returncode == 0
        assert time.monotonic() - started < 4
        assert "Collector stopped" in logs
    finally:
        release.set()
        if process.poll() is None:
            process.kill()
            process.wait()
        server.shutdown()
        server.server_close()
