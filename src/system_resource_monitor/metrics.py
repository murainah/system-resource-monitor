"""Per-application Prometheus instrumentation for the HTTP service."""

from time import perf_counter

from flask import g, request
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


class ApplicationMetrics:
    """Keep metrics isolated between Flask apps and shared by worker threads."""

    def __init__(self):
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "http_requests_total",
            "Completed HTTP requests, excluding successful scrapes.",
            ["endpoint", "method", "status"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "http_request_duration_seconds",
            "HTTP request duration in seconds.",
            ["endpoint", "method"],
            registry=self.registry,
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20),
        )
        self.samples = Counter(
            "resource_samples_total",
            "Samples successfully persisted by this HTTP app.",
            registry=self.registry,
        )
        self.failures = Counter(
            "resource_collection_failures_total",
            "Failed sampling or recording operations.",
            ["reason"],
            registry=self.registry,
        )
        self.usage = {}
        for resource in ("cpu", "memory", "disk"):
            gauge = Gauge(
                f"resource_{resource}_usage_percent",
                f"Last successfully sampled {resource} usage; NaN until sampled.",
                registry=self.registry,
            )
            gauge.set(float("nan"))
            self.usage[resource] = gauge

    def start_request(self):
        """Run before validation so rejected requests have a start timestamp."""
        g.request_started = perf_counter()

    def finish_request(self, response):
        """Record bounded route/method labels and the final response status."""
        if (
            request.endpoint == "metrics_endpoint"
            and request.method in {"GET", "HEAD"}
            and response.status_code == 200
        ):
            return response
        endpoint = request.url_rule.rule if request.url_rule else "unmatched"
        method = request.method if request.method in METHODS else "OTHER"
        self.requests.labels(endpoint, method, str(response.status_code)).inc()
        self.duration.labels(endpoint, method).observe(
            perf_counter() - g.request_started
        )
        return response

    def observe_resources(self, measurement):
        """Update gauges after collection, independently of CSV persistence."""
        for resource, gauge in self.usage.items():
            gauge.set(measurement[f"{resource}_percent"])
