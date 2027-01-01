"""Demonstrate real CSV lock contention against the running Compose stack."""

import json
import os
import selectors
import signal
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

LOCK_HOLDER = """
import os, signal, sys
from pathlib import Path
from system_resource_monitor.storage import csv_lock

def stop(*_):
    raise SystemExit(0)

for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM):
    signal.signal(sig, stop)
signal.setitimer(signal.ITIMER_REAL, float(sys.argv[2]))
filename = sys.argv[1] or str(Path(os.environ['SYSTEM_MONITOR_DATA_DIR']) / 'system_metrics.csv')
with csv_lock(filename):
    print('locked', flush=True)
    sys.stdin.read(1)
"""

SNAPSHOT = """
import hashlib, json, os, sys
from pathlib import Path
from system_resource_monitor.storage import csv_lock
path = Path(os.environ['SYSTEM_MONITOR_DATA_DIR']) / 'system_metrics.csv'
with csv_lock(path):
    data = path.read_bytes() if path.exists() else b''
length = int(sys.argv[1]) if sys.argv[1:] else len(data)
print(json.dumps({'length': len(data), 'digest': hashlib.sha256(data[:length]).hexdigest()}))
"""


def compose(*args):
    return subprocess.check_output(["docker", "compose", *args], text=True)


@contextmanager
def held_lock(command):
    """Send a release byte on exit; the timer also survives host death."""
    holder = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(holder.stdout, selectors.EVENT_READ)
            if not selector.select(15) or holder.stdout.readline() != "locked\n":
                raise RuntimeError("Lock holder did not become ready")
        yield
    finally:
        try:
            holder.stdin.write("\n")
            holder.stdin.close()
        except BrokenPipeError:
            pass
        try:
            holder.wait(timeout=50)
        except subprocess.TimeoutExpired:
            holder.terminate()
            holder.wait(timeout=5)
            raise
        finally:
            holder.stdout.close()
        if holder.returncode:
            raise RuntimeError(f"Lock holder exited with status {holder.returncode}")


def request(path, expected=200, method="GET"):
    url = f"http://127.0.0.1:{os.environ.get('API_PORT', '8000')}{path}"
    try:
        response = urlopen(Request(url, method=method), timeout=20)
    except HTTPError as error:
        response = error
    with response:
        data = json.load(response)
        if response.status != expected:
            raise RuntimeError(
                f"{method} {path}: expected {expected}, got {response.status}"
            )
        return data, response.headers["X-Trace-ID"]


def query(expression):
    port = os.environ.get("GRAFANA_PORT", "3000")
    url = f"http://127.0.0.1:{port}/api/datasources/proxy/uid/prometheus/api/v1/query?"
    with urlopen(url + urlencode({"query": expression}), timeout=10) as response:
        result = json.load(response)
    if result["status"] != "success":
        raise RuntimeError("Prometheus query failed")
    return [float(item["value"][1]) for item in result["data"]["result"]]


def snapshot(length=None):
    args = [] if length is None else [str(length)]
    return json.loads(compose("exec", "-T", "api", "python", "-c", SNAPSHOT, *args))


def traffic(seconds):
    end = time.monotonic() + seconds
    count = 0
    while time.monotonic() < end:
        request("/record", 201, "POST")
        request("/health")
        request("/report")
        count += 1
        time.sleep(1)
    return count


def main():
    request("/health")
    original = snapshot()
    initial = request("/report")[0]["sample_count"] if original["length"] else 0
    dashboard = json.loads(
        (Path(__file__).parents[1] / "grafana-dashboard.json").read_text()
    )
    error_query = next(
        p for p in dashboard["panels"] if p["title"] == "HTTP Error Rate"
    )["targets"][0]["expr"]
    error_query = error_query.replace("$__rate_interval", "20s")
    job = 'job="system-resource-monitor"'
    failures_query = (
        f'sum(http_requests_total{{{job},endpoint="/record",status="503"}})'
    )
    print("HEALTHY: generating 25 seconds of successful baseline traffic", flush=True)
    baseline = traffic(25)
    before = snapshot()
    if query(error_query) != [0.0] or query(f"up{{{job}}}") != [1.0]:
        raise RuntimeError(
            "Baseline is not healthy; stop other traffic before the demo"
        )
    print("HEALTHY: error rate=0%; application target UP=1", flush=True)
    previous_failures = sum(query(failures_query))
    lock_query = (
        f'sum(resource_collection_failures_total{{{job},reason="lock_timeout"}})'
    )
    previous_locks = sum(query(lock_query))
    print(
        "BREAK: holding the CSV lock; two requests will each wait about 11 seconds",
        flush=True,
    )
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "api",
        "python",
        "-c",
        LOCK_HOLDER,
        "",
        "45",
    ]
    with held_lock(command):
        traces = []
        for _ in range(2):
            _, trace = request("/record", 503, "POST")
            traces.append(trace)
            print(f"HTTP 503 X-Trace-ID: {trace}", flush=True)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            errors = query(error_query)
            if (
                errors
                and errors[0] > 0
                and sum(query(failures_query)) >= previous_failures + 2
                and sum(query(lock_query)) >= previous_locks + 2
            ):
                break
            time.sleep(1)
        else:
            raise RuntimeError("Prometheus did not observe the recording failures")
        print(
            f"DETECT: Grafana error rate={errors[0]:.1f}%; target UP={query(f'up{{{job}}}')}",
            flush=True,
        )
        lines = compose("logs", "--no-color", "--no-log-prefix", "--since", "2m", "api")
        entries = [json.loads(line) for line in lines.splitlines()]
        for trace in traces:
            correlated = [entry for entry in entries if entry["trace_id"] == trace]
            for message in (
                "HTTP request started",
                "CSV storage is busy",
                "HTTP request completed",
            ):
                entry = next(
                    entry for entry in correlated if entry["message"] == message
                )
                print(json.dumps(entry), flush=True)
        print(
            "DETECT: watch the HTTP Error Rate panel; releasing the lock in eight seconds",
            flush=True,
        )
        time.sleep(8)
    if snapshot() != before:
        raise RuntimeError("CSV changed during the failed recording requests")
    print(
        "RECOVER: lock released; generating 25 seconds of successful traffic",
        flush=True,
    )
    recovered = traffic(25)
    summary, trace = request("/report")
    if summary["sample_count"] != initial + baseline + recovered:
        raise RuntimeError(
            "Unexpected CSV sample count; stop other writers before the demo"
        )
    if snapshot(original["length"])["digest"] != original["digest"]:
        raise RuntimeError("Original CSV prefix changed")
    print(
        f"RECOVERED: {summary['sample_count']} valid samples; original bytes preserved; report trace={trace}",
        flush=True,
    )
    if query(error_query) != [0.0] or query(f"up{{{job}}}") != [1.0]:
        raise RuntimeError("Recovery metrics have not returned to healthy values")
    print("RECOVERED: Grafana error rate=0%; application target UP=1", flush=True)


def interrupt(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        print(
            "Interrupted: releasing the lock (independent watchdog limit: 45 seconds)."
        )
        raise SystemExit(130) from None
