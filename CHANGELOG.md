# Changelog

## 0.6.0

- Added Prometheus request counters, duration histograms, persisted-sample counters, CPU/memory/disk gauges, and bounded collection-failure metrics at `/metrics`.
- Configured one Gunicorn worker with four threads to share a single metrics registry while preserving concurrent requests and CSV locking.
- Added structured JSON application and Gunicorn logs with isolated request trace IDs, response correlation headers, and safe exception metadata.
- Added a three-service monitoring deployment with versioned Prometheus/Grafana images, automatic datasource provisioning, localhost ports, health checks, and persistent volumes; preserved the original API/collector deployment in `docker-compose.todo6.yml`.
- Provisioned a six-panel Grafana dashboard for request rate, p50/p95 latency, recorded samples, HTTP errors, target availability, and resource usage.
- Added a bounded CSV-lock contention demonstration that verifies 503 detection, correlated logs, recovery, and existing-data preservation without adding production failure endpoints.
- Expanded automated coverage to 140 tests, including metrics, concurrent trace isolation, real lock contention, interruption cleanup, and recovery.
- Updated setup, traffic generation, observability verification, evidence collection, and release instructions while preserving existing CLI and CI/CD functionality.

## 0.5.0

- Added a Flask HTTP API for health, current measurements, CSV recording, and resource reports while preserving the existing CLI.
- Shared CSV recording and report calculations between the CLI and API, with cross-process file locking and configurable API storage.
- Added a production Docker image with Gunicorn, a non-root application user, and persistent data support.
- Added Docker Compose deployment with an independent HTTP collector, configurable timing, bounded requests, outage recovery, and progress-based health checks.
- Added an Ubuntu CI matrix for Python 3.11, 3.12, and 3.14, with JUnit reports and wheel/source artifacts.
- Automated existing Ruff/pre-commit checks, redacted Gitleaks scanning, and auditing of every locked dependency version.
- Added verified-tag release automation, Git-history changelogs, and release attachments for packages, tests, and security reports.
- Added generated documentation covering all modules and existing guides, with main-branch GitHub Pages deployment.
- Expanded regression tests for API behavior, concurrent storage, collector recovery/shutdown, and release validation.

## 0.4.0

- Added Ruff linting and formatting checks, with automatic checks for staged Python files through pre-commit.
- Added configurable DEBUG, INFO, WARNING, ERROR, and CRITICAL logging for resource collection, CSV recording, high usage, and failures.
- Expanded the pytest suite to cover mocked resource measurements, CSV input and output, CLI commands, and continuous monitoring.
- Restored the MIT License and included it in the built packages.
- Streamlined the README and added a generated Python API reference and a beginner tutorial.
