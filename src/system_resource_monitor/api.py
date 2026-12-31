"""Expose resource collection and CSV reports through a Flask application."""

import math
import os
from pathlib import Path

import psutil
from filelock import Timeout
from flask import Flask, abort, jsonify, request
from werkzeug.exceptions import HTTPException

from . import logger, monitor, report


def create_app(config=None):
    """Create an API with an optional Flask configuration mapping.

    DATA_DIR defaults to SYSTEM_MONITOR_DATA_DIR or the current directory.
    The configured directory is created at startup; configuration errors fail
    startup rather than reporting a healthy but unusable application.
    """
    app = Flask(__name__)
    app.config.from_mapping(
        DATA_DIR=os.environ.get("SYSTEM_MONITOR_DATA_DIR", "."),
        MAX_CONTENT_LENGTH=1024,
    )
    if config is not None:
        app.config.update(config)
    data_dir = Path(app.config["DATA_DIR"]).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    metrics_file = data_dir / "system_metrics.csv"

    @app.before_request
    def validate_request():
        if request.args or request.get_data():
            abort(
                400,
                description="Query parameters and request bodies are not supported.",
            )

    @app.errorhandler(HTTPException)
    def http_error(error):
        response = error.get_response()
        response.data = app.json.dumps({"error": error.description})
        response.content_type = "application/json"
        return response

    @app.errorhandler(Timeout)
    def storage_busy(error):
        app.logger.warning("CSV storage is busy")
        return jsonify(error="Storage is busy; retry later."), 503

    @app.errorhandler(OSError)
    def storage_failure(error):
        app.logger.error("CSV storage operation failed", exc_info=True)
        return jsonify(error="Storage operation failed."), 500

    @app.get("/health")
    def health():
        """Report process liveness without sampling sensors or writing data."""
        return jsonify(status="ok")

    @app.get("/status")
    def status():
        return jsonify(collect_measurement())

    @app.post("/record")
    def record():
        measurement = collect_measurement()
        logger.append_measurement(measurement, metrics_file)
        return jsonify(measurement), 201

    @app.get("/report")
    def resource_report():
        try:
            summary = report.read_report(metrics_file)
            if any(
                not math.isfinite(value)
                for stats in summary["metrics"].values()
                for value in stats.values()
            ):
                raise ValueError("Report contains nonfinite statistics")
        except FileNotFoundError:
            return jsonify(error="No metrics file found."), 404
        except (KeyError, TypeError, ValueError):
            app.logger.error("Stored metrics cannot be summarized", exc_info=True)
            return jsonify(error="Stored metrics are invalid."), 500
        return jsonify(summary)

    return app


def collect_measurement():
    """Use the existing sensors and map collection failures to HTTP 503."""
    try:
        return monitor.get_system_info()
    except (OSError, psutil.Error):
        abort(503, description="Resource measurement unavailable.")
