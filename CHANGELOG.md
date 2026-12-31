# Changelog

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
