"""Gunicorn startup, error, and access logging without raw request data."""

import logging

from gunicorn.glogging import Logger

from .json_logging import configure_json_logging


class JsonGunicornLogger(Logger):
    """Use one root handler for both server and application records."""

    def setup(self, cfg):
        configure_json_logging()
        self.error_log.setLevel(logging.INFO)
        self.access_log.setLevel(logging.INFO)

    def access(self, resp, req, environ, request_time):
        self.access_log.info(
            "HTTP access",
            extra={
                "trace_id": environ.get("system_monitor.trace_id"),
                **environ.get(
                    "system_monitor.fields",
                    {"endpoint": "unmatched", "method": "OTHER"},
                ),
                "status": int(str(resp.status).split()[0]),
                "duration_seconds": request_time.total_seconds(),
            },
        )
