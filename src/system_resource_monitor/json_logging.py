"""JSON service logs and request-local HTTP correlation."""

import copy
import json
import logging
import sys
import threading
import traceback
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from flask import g, has_request_context, request

from .metrics import METHODS

logger = logging.getLogger("system_resource_monitor.http")


class JsonFormatter(logging.Formatter):
    """Render one JSON line, without exception values, locals, or source text."""

    def format(self, record):
        safe = copy.copy(record)
        if isinstance(safe.msg, BaseException):
            safe.msg = type(safe.msg).__name__
        if isinstance(safe.args, tuple):
            safe.args = tuple(
                type(a).__name__ if isinstance(a, BaseException) else a
                for a in safe.args
            )
        message = safe.getMessage()
        # Server protocol diagnostics can contain raw headers or request targets.
        if record.name == "gunicorn.error" and record.levelno >= logging.WARNING:
            message = "Gunicorn server diagnostic"
        elif record.name == "werkzeug":
            message = "Werkzeug server diagnostic"
        trace_id = getattr(g, "trace_id", None) if has_request_context() else None
        data = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "message": message,
            "trace_id": getattr(record, "trace_id", trace_id),
        }
        for field in ("endpoint", "method", "status", "duration_seconds"):
            if hasattr(record, field):
                data[field] = getattr(record, field)
        if record.exc_info and record.exc_info[0]:
            data["exception"] = {
                "type": record.exc_info[0].__name__,
                "stack": [
                    {
                        "file": frame.filename,
                        "line": frame.lineno,
                        "function": frame.name,
                    }
                    for frame in traceback.extract_tb(record.exc_info[2])
                ],
            }
        return json.dumps(data, ensure_ascii=True, allow_nan=False)


def configure_json_logging():
    """Configure a service process once; CLI commands do not call this."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.captureWarnings(True)
    for name in ("gunicorn.error", "gunicorn.access", "system_resource_monitor.api"):
        service_logger = logging.getLogger(name)
        service_logger.handlers.clear()
        service_logger.propagate = True

    def unhandled(kind, value, tb):
        logging.getLogger("system_resource_monitor").critical(
            "Unhandled service exception", exc_info=(kind, value, tb)
        )

    sys.excepthook = unhandled
    threading.excepthook = lambda args: unhandled(
        args.exc_type, args.exc_value, args.exc_traceback
    )


def begin_request():
    """Assign a fresh server-generated trace before request validation."""
    g.trace_id = uuid4().hex
    g.log_started = perf_counter()
    fields = {
        "endpoint": request.url_rule.rule if request.url_rule else "unmatched",
        "method": request.method if request.method in METHODS else "OTHER",
    }
    request.environ["system_monitor.trace_id"] = g.trace_id
    request.environ["system_monitor.fields"] = fields
    logger.info(
        "HTTP request started",
        extra={**fields, "status": None, "duration_seconds": None},
    )


def finish_request(response):
    """Correlate the response and completion log while context is still active."""
    response.headers["X-Trace-ID"] = g.trace_id
    level = (
        logging.ERROR
        if response.status_code >= 500
        else logging.WARNING
        if response.status_code >= 400
        else logging.INFO
    )
    logger.log(
        level,
        "HTTP request completed",
        extra={
            **request.environ["system_monitor.fields"],
            "status": response.status_code,
            "duration_seconds": perf_counter() - g.log_started,
        },
    )
    return response
