# System Resource Monitor

System Resource Monitor 0.5.0 samples CPU, memory, and root filesystem usage,
records measurements to CSV, and reports average, minimum, and maximum usage.
It provides a Python CLI and HTTP API. Docker Compose runs the API alongside an
independent automated collector.

## Run with Docker Compose

Install Docker Engine or Docker Desktop with the Compose plugin. Python and
Poetry are not required on the host for the container deployment.

```bash
git clone https://github.com/murainah/system-resource-monitor.git
cd system-resource-monitor
docker compose config
docker compose up --build
```

Compose builds the image, waits for the API health check, and starts the
collector. In another terminal, from the same directory:

```bash
docker compose ps
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/status
curl -X POST http://127.0.0.1:8000/record
curl http://127.0.0.1:8000/report
docker compose logs --tail=20 collector
```

The collector sends a POST to `http://api:8000/record` on the Compose network.
The first automatic sample appears after the API becomes healthy. The API has
no authentication and is published on localhost only. Both services run as
UID/GID `10001:10001`; only the API mounts the named `metrics` volume at `/data`.
Poetry and development tools are excluded from the runtime image. Gunicorn
serves the API with one worker and four threads on port 8000.

For a shorter collection interval and detached execution:

```bash
COLLECTOR_INTERVAL_SECONDS=5 docker compose up --build -d
```

| Variable | Default | Description |
|---|---:|---|
| `API_PORT` | `8000` | Host port, bound to `127.0.0.1` |
| `COLLECTOR_INTERVAL_SECONDS` | `30` | Positive, finite delay after each request |
| `COLLECTOR_REQUEST_TIMEOUT_SECONDS` | `5` | Absolute request deadline, greater than zero and at most 5 seconds |

Set variables in the shell or a local `.env` file. Repeat custom settings on
subsequent Compose commands that recreate containers. Stop detached services
with `docker compose down`; for attached execution, Ctrl+C stops them, then
`docker compose down` removes the containers and network.

### Persistent storage and recovery

Samples and their sidecar lock are stored in the named volume, which survives
container restarts and replacement:

```bash
curl http://127.0.0.1:8000/report
docker compose up -d --no-deps --force-recreate api
# Wait for the API to become healthy, then inspect the retained report.
docker compose ps
curl http://127.0.0.1:8000/report
```

The report retains earlier samples and continues growing as the collector runs.
`docker compose down` preserves data; `docker compose down -v` deletes it.
Fresh volumes inherit the image's writable `/data` ownership. Existing volumes
or bind mounts must be writable by UID/GID 10001. Keep the CSV and lock file
together, and do not manually edit them while the application is running.

To demonstrate outage recovery:

```bash
docker compose stop api
docker compose logs --tail=20 collector
docker compose start api
# Allow time for health checks and the next retry.
docker compose logs -f collector
```

Failures use exponential backoff capped at the larger of 60 seconds and the
configured interval. A timed-out POST is not retried immediately because the
API may already have saved the sample. Success resets the collection interval.
The collector's progress deadline accounts for scheduled waits and outages;
missed progress marks it unhealthy. Long intervals can delay stall detection
until the next expected attempt. Docker requires three failed probes; an
unhealthy status does not automatically restart the service.

The Linux collector uses SIGALRM to bound requests, including DNS and response
headers. SIGTERM allows an active request to finish or time out within five
seconds, inside its ten-second shutdown allowance. The API has a 30-second
shutdown allowance for Gunicorn's 20-second graceful timeout.

Readings describe container-visible interfaces. CPU/memory may reflect shared
kernel or WSL values rather than container limits; disk usage is for the API
container's root filesystem. This is not a complete host monitoring view.
Privileged mode and host filesystem mounts are not required.

## Installation

For local development, install Python 3.11+ and [Poetry][poetry-install] 2.2+.
CI uses Poetry 2.5.1. From the cloned project:

```bash
poetry install
poetry run system-monitor --help
```

## Usage

See the [recording tutorial](docs/tutorial.md) for a complete session.

| Command | Purpose |
|---|---|
| `poetry run system-monitor status` | Display current usage |
| `poetry run system-monitor record` | Append one measurement to CSV |
| `poetry run system-monitor watch --interval 5` | Record repeatedly until Ctrl+C |
| `poetry run system-monitor report` | Display statistics and sample count |

The default CSV is `system_metrics.csv` in the current directory. `record` and
`report` accept `--file`; `watch` always uses the default path. The interval is
the delay after sampling; CPU collection itself takes about one second.

```bash
poetry run system-monitor record --file metrics.csv
poetry run system-monitor report --file metrics.csv
poetry run system-monitor --log-level DEBUG status
```

CLI commands also remain available in the image:

```bash
docker compose exec api system-monitor status
docker compose exec api system-monitor report
```

## HTTP API

For local development without Docker:

```bash
SYSTEM_MONITOR_JSON_LOGS=1 SYSTEM_MONITOR_DATA_DIR=/tmp/system-monitor-data \
  poetry run flask --app system_resource_monitor.api:create_app run --host 127.0.0.1 --port 5000
```

This starts Flask's development server. Containers use Gunicorn. The API creates
`SYSTEM_MONITOR_DATA_DIR` at startup; its default is the current directory.
Compose sets it to `/data`. Python callers can pass `{"DATA_DIR": path}` to
`create_app`. Invalid directory configuration fails startup.

| Endpoint | Response |
|---|---|
| `GET /health` | `200`, `{"status": "ok"}`; process liveness, without sensor/storage checks |
| `GET /status` | `200`, current measurement |
| `POST /record` | `201`, measurement after successful CSV append |
| `GET /report` | `200`, `sample_count` and per-resource `average`, `minimum`, `maximum` under `metrics` |

Use the curl examples above with port 5000 for local development. Requests
accept no query parameters or body. Invalid input returns JSON `400`; oversized
bodies return `413`. Unsupported methods return `405`. A missing CSV returns
`404`; an empty CSV returns `200` with zero samples. Invalid stored data or
filesystem errors return `500`; sensor unavailability and lock timeouts return
`503`. Errors do not expose internal paths. CSV readers and writers use a
cross-process lock with a ten-second acquisition timeout. Reporting also needs
a writable directory for the lock. Use a local filesystem supporting locks.

## Prometheus metrics

`GET /metrics` exports Prometheus text-format observations without sampling
sensors or accessing CSV storage. After starting Compose:

```bash
curl http://localhost:8000/metrics
```

| Metric | Labels | Meaning |
|---|---|---|
| `http_requests_total` | `endpoint`, `method`, `status` | Completed requests, including HTTP errors |
| `http_request_duration_seconds` | `endpoint`, `method`, plus histogram `le` | Duration from before validation to response finalization |
| `resource_samples_total` | None | Successful API CSV writes, counted only after persistence returns |
| `resource_cpu_usage_percent` | None | Most recently sampled CPU usage |
| `resource_memory_usage_percent` | None | Most recently sampled memory usage |
| `resource_disk_usage_percent` | None | Most recently sampled root filesystem usage |
| `resource_collection_failures_total` | `reason` | Failed operations: `sensor`, `storage`, or `lock_timeout` |

Endpoint labels use matched route templates or `unmatched`; methods outside the
standard allowlist become `OTHER`. No raw paths, query strings, filenames, or
exception messages enter labels. Successful GET/HEAD scrapes are excluded from
request counters and histograms; rejected scrapes are counted. The isolated
registry exports only application metrics, without default process/GC metrics.

Gauges are NaN until a successful `/status` or `/record` collection, then retain
the latest observed values even if a subsequent CSV write fails. Scraping does
not refresh them. Counters start at zero on app startup and reset on process
restart; `resource_samples_total` is not the historical CSV row count. Samples
recorded through the independent CLI are not included. The automated collector
uses the HTTP recording endpoint, so its successful writes are included.

Gunicorn uses **one `gthread` worker with four threads** so all requests and
scrapes share one thread-safe registry. This preserves overlapping sensor
sampling while avoiding separate per-worker counters. Keep this worker count;
multiple processes or replicas would require a separate multiprocess/export
strategy. Flask app instances each receive their own registry, including tests.
CSV access retains its existing cross-process locking.

## JSON service logging and trace IDs

The API, collector, and Gunicorn service logs are single-line JSON in Docker.
Every entry contains UTC `timestamp`, `level`, `message`, and `trace_id`.
Request initiation and completion entries include a normalized `endpoint`,
allowlisted `method`, response `status`, and `duration_seconds` where available.

Each request receives a new server-generated UUID before validation. Its
`X-Trace-ID` response header matches logs from request handling, resource
collection, CSV persistence, and Gunicorn access logging. Client-supplied trace
headers are not trusted. Flask's request-local context isolates the four worker
threads and is discarded after the request. Server startup, collector, and
other non-request logs have a null trace ID.

One root JSON handler handles service output; Gunicorn's default handlers are
replaced to avoid duplicate emissions. Request start, request completion, and
server access are distinct events. Headers, bodies, raw URLs, and query values
are not recorded. Gunicorn protocol-error details are replaced with a generic
message. Exception records include the exception type and stack frame
file/line/function metadata, without exception values, locals, or source text.
This keeps potentially sensitive exception details out of logs.

`SYSTEM_MONITOR_JSON_LOGS=1` is set in the runtime image and enables JSON for
local Flask/collector runs as well. Existing CLI commands keep their normal
output, including when invoked manually inside a container. Do not mix that
interactive output into the service log stream.

With the Docker stack running, record a sample and validate actual service logs
using `jq` on the host:

```bash
curl -i -X POST http://localhost:8000/record
docker logs "$(docker compose ps -q api)" 2>&1 | jq -e -s 'length > 0 and all(.[]; has("timestamp") and has("level") and has("message") and has("trace_id"))'
# Replace the value with X-Trace-ID returned by curl.
docker logs "$(docker compose ps -q api)" 2>&1 | jq --arg trace 'REPLACE_WITH_TRACE_ID' 'select(.trace_id == $trace)'
docker logs "$(docker compose ps -q collector)" 2>&1 | jq .
```

## Logging and development checks

CLI diagnostics go to stderr, defaulting to `WARNING`. Put `--log-level` before
the command. DEBUG includes readings, INFO confirms CSV writes, WARNING flags
usage at or above 90%, ERROR reports file/input failures, and CRITICAL reports
sensor failures. CLI logging and tables retain their existing plain-text format.

```bash
poetry run pytest --junitxml=reports/pytest.xml
poetry run ruff check .
poetry run ruff format --check .
poetry run pre-commit install
poetry run pre-commit run --all-files
poetry check --lock
poetry build
```

Tests cover sensors, CSV/report behavior, CLI and HTTP commands, concurrency,
collector recovery and shutdown, and release validation. Unix signal and local
socket tests require Linux, macOS, or WSL with localhost networking permitted.
`poetry build` produces the 0.5.0 wheel and source archive under ignored `dist/`.
`poetry version` shows the current package version.

## CI and security analysis

[GitHub Actions](https://github.com/murainah/system-resource-monitor/actions)
runs on every push and pull request. Ubuntu 24.04 jobs independently test and
build with Python 3.11, 3.12, and 3.14. These versions satisfy the lock-file
requirements and cover both NumPy/pdoc dependency selections. JUnit reports and
packages have distinct artifact names per Python version and are retained for
14 days. Reports upload even after test failures; failures still fail CI. A
failing matrix job does not cancel the others.

One separate analysis job runs the existing Ruff pre-commit hooks, Gitleaks
8.30.1 with full secret redaction, and isolated pip-audit 2.10.1. The audit checks
all locked package versions, including development and alternate platform/Python
selections, in non-conflicting batches. Any failed batch, scanner error, or
finding fails the job. Security JSON reports are retained for 14 days; findings
are not automatically suppressed or fixed. Inspect actual remote job results
and artifacts after pushing; local checks do not prove GitHub execution.

## Releases

Version **0.5.0** is prepared; see the curated [changelog](CHANGELOG.md).
After reviewing and committing the final changes and verifying CI, manually
create the corresponding release tag on that commit:

```bash
git push origin main
git tag -a v0.5.0 -m "System Resource Monitor 0.5.0"
git push origin v0.5.0
```

For later releases, use `poetry version <version>`, update the changelog,
verify, and commit before tagging. Tags must be `vMAJOR.MINOR.PATCH` without
leading zeros or prerelease suffixes and match `pyproject.toml` exactly.

Tag pushes run the full test/build matrix and analysis. Publication requires
all jobs and tag validation to succeed. Only the release job receives write
permission. It verifies the tag's commit, downloads artifacts from the same
workflow run, and attaches the Python 3.14 wheel/source archive, all three
JUnit reports, and security JSON reports.

Release notes list commits since the highest lower stable version tag reachable
from the tagged commit, excluding current-commit aliases. Without an older tag,
notes include the full reachable history. Publication is serialized per tag;
existing releases, including drafts, are left unchanged on reruns. New releases
are drafted with assets before publication. Review any draft left by a failed
upload or publication manually. Confirm notes and assets on the
[releases page](https://github.com/murainah/system-resource-monitor/releases).

## Documentation

Expected Pages URL: **https://murainah.github.io/system-resource-monitor/**.
This address has not yet been verified as published.

```bash
poetry run python scripts/build_docs.py
python -m http.server 8080 --bind 127.0.0.1 --directory build/docs
```

Open `http://127.0.0.1:8080/` and stop the preview server with Ctrl+C. Generation
uses pdoc and existing docstrings, with navigation to every module, usage guide,
tutorial, changelog, and license. It does not start application services or
write runtime data. Output remains in ignored `build/docs/`. Earlier checked-in
HTML under `docs/reference/` is preserved as coursework evidence.

The separate Documentation workflow deploys a Pages artifact on `main` pushes
only, with serialized deployment and scoped Pages/OIDC permissions. In GitHub
**Settings → Pages → Build and deployment**, select **GitHub Actions**. Permit
the workflow's actions under repository/organization policies. If the
`github-pages` environment restricts deployments, allow `main` and satisfy its
required approvals. Feature branches, pull requests, and tags do not deploy.
Repository policies must also permit the release job's scoped write permission.
Neither workflow requires an additional personal access token.

## Project structure

| Path | Purpose |
|---|---|
| `src/system_resource_monitor/` | CLI, HTTP API, sensors, CSV storage/reporting, collector |
| `tests/` | Automated regression tests |
| `Dockerfile`, `docker-compose.yml` | Production image and two-service deployment |
| `.github/workflows/` | CI, analysis, releases, and Pages deployment |
| `scripts/` | Documentation generation and release validation/notes |
| `docs/tutorial.md`, `docs/templates/` | Tutorial and pdoc navigation template |
| `docs/reference/` | Earlier generated reference snapshot |
| `pyproject.toml`, `poetry.lock` | Metadata, locked dependencies, Ruff settings |
| `.pre-commit-config.yaml` | Ruff lint/format hooks |

## Troubleshooting

- **Poetry is missing or rejects dependency groups:** check `poetry --version`
  and follow the [installation guide][poetry-install].
- **No report data:** run `record`, or wait for the collector; use the same CSV
  path for recording and reporting.
- **CSV writes fail:** ensure the parent directory exists and is writable. For
  mounted Docker storage, check UID/GID 10001 permissions.
- **Port 8000 is occupied:** set `API_PORT=8001` for Compose and use that port in
  curl commands.
- **Collector reports failures:** inspect `docker compose logs api collector`;
  recovery can wait for the current backoff period.

## License and author

[MIT License](LICENSE). Author: [Abubakri Murainah](https://github.com/murainah).

[poetry-install]: https://python-poetry.org/docs/#installation
