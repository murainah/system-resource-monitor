"""Periodically request a resource sample from the monitoring API."""

import json
import logging
import math
import os
import signal
import sys
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .json_logging import configure_json_logging

logger = logging.getLogger(__name__)
STOP = threading.Event()
HEALTH_FILE = Path("/tmp/collector-health.json")
MAX_REQUEST_TIMEOUT = 5


def progress(seconds):
    """Publish the next progress deadline atomically for the health probe."""
    pending = HEALTH_FILE.with_suffix(".tmp")
    pending.write_text(json.dumps({"deadline": time.monotonic() + seconds + 5}))
    pending.replace(HEALTH_FILE)


def healthy():
    """Allow scheduled waits and outages, but reject missed progress deadlines."""
    try:
        deadline = json.loads(HEALTH_FILE.read_text())["deadline"]
        return math.isfinite(deadline) and time.monotonic() <= deadline
    except (OSError, ValueError, KeyError, TypeError):
        return False


def request_expired(*_):
    raise TimeoutError("Recording request deadline exceeded")


def record_once(api_url, timeout):
    """Send one recording request and return its HTTP status.

    A timeout has an unknown outcome: the API may already have written the
    sample. Callers must wait for the next scheduled cycle, never retry now.
    """
    request = Request(f"{api_url.rstrip('/')}/record", method="POST")
    # The Linux collector uses an absolute deadline, including DNS and reads.
    previous_handler = signal.signal(signal.SIGALRM, request_expired)
    signal.setitimer(signal.ITIMER_REAL, timeout)
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status
    except HTTPError as error:
        error.close()
        return error.code
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


def run(api_url, interval, timeout, stop=STOP):
    """Collect at a configurable interval and back off while the API is down."""
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("Collection interval must be finite and greater than zero")
    if not math.isfinite(timeout) or not 0 < timeout <= MAX_REQUEST_TIMEOUT:
        raise ValueError(
            "Request timeout must be greater than zero and at most five seconds"
        )

    backoff = interval
    recovering = False
    logger.info("Collector started; interval=%s seconds", interval)
    while not stop.is_set():
        progress(timeout)
        try:
            status = record_once(api_url, timeout)
            if 200 <= status < 300:
                logger.info("Recorded resource sample; status=%s", status)
                backoff = interval
                recovering = False
            else:
                logger.warning("Recording request failed; status=%s", status)
                backoff = max(
                    interval, min(backoff * 2 if recovering else interval, 60)
                )
                recovering = True
        except (TimeoutError, URLError, OSError) as error:
            logger.warning("Recording request outcome unavailable: %s", error)
            backoff = max(interval, min(backoff * 2 if recovering else interval, 60))
            recovering = True
        progress(backoff + timeout)
        stop.wait(backoff)
    logger.info("Collector stopped")


def main():
    """Read collector settings and handle container termination gracefully."""
    if os.environ.get("SYSTEM_MONITOR_JSON_LOGS") == "1":
        configure_json_logging()
    else:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    run(
        os.environ.get("COLLECTOR_API_URL", "http://api:8000"),
        float(os.environ.get("COLLECTOR_INTERVAL_SECONDS", "30")),
        float(os.environ.get("COLLECTOR_REQUEST_TIMEOUT_SECONDS", "5")),
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--healthcheck"]:
        raise SystemExit(0 if healthy() else 1)
    main()
