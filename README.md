# System Resource Monitor

System Resource Monitor 0.6.0 samples CPU, memory, and root filesystem usage,
records measurements to CSV, and reports average, minimum, and maximum usage.
It provides a Python CLI and HTTP API. The default Docker Compose stack runs
exactly three services: the API, Prometheus, and Grafana. The original automated
collector deployment remains available through `docker-compose.todo6.yml`.

## Run the monitoring stack

Install Docker Engine or Docker Desktop with the Compose plugin. Python and
Poetry are not required on the host for the container deployment.

```bash
git clone https://github.com/murainah/system-resource-monitor.git
cd system-resource-monitor
docker compose config
docker compose up --build
```

Compose builds the API, starts Prometheus after the API is healthy, and starts
Grafana after Prometheus is healthy. On a fresh volume, Grafana may take about
a minute to initialize its database. In another terminal, from the same directory:

```bash
docker compose ps
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/status
curl -X POST http://127.0.0.1:8000/record
curl http://127.0.0.1:8000/report
curl http://127.0.0.1:8000/metrics
```

| Service | Local URL | Purpose |
|---|---|---|
| API | http://localhost:8000 | Resource inspection, recording, reports, metrics |
| Prometheus | http://localhost:9090 | Five-second scrapes and time-series queries |
| Grafana | http://localhost:3000 | Provisioned Prometheus data source |

Images are pinned to Prometheus **3.17.0** and Grafana **13.4.1**. The API reuses
its existing production image, running as UID/GID `10001:10001` with one Gunicorn
worker and four request threads. Only localhost ports are published. Grafana
uses anonymous **Viewer** access with no initial admin account or login form;
no credentials are required or stored in the repository. This is a local
coursework deployment, not a public authenticated service. Data-source editing
is disabled. The System Resource Monitor dashboard is provisioned automatically.

`prometheus/prometheus.yml` scrapes `http://api:8000/metrics` every five seconds
with a three-second timeout. The scrape reads existing observations; it does
not collect or persist new resource samples. Generate traffic with the API
commands above to populate resource gauges and sample counters.

`grafana/provisioning/datasources/prometheus.yml` automatically provisions the
default data source with UID `prometheus` at `http://prometheus:9090`. Confirm
the target at `http://localhost:9090/targets` or query Prometheus directly:

```bash
curl -G http://localhost:9090/api/v1/query \
  --data-urlencode 'query=up{job="system-resource-monitor"}'
```

Check the same target **through Grafana's data source proxy**, without manually
configuring a data source or supplying credentials:

```bash
curl -G http://localhost:3000/api/datasources/proxy/uid/prometheus/api/v1/query \
  --data-urlencode 'query=up{job="system-resource-monitor"}'
```

A successful result with value `1` means the target is UP. Replace the query
with `resource_samples_total` to read actual application metrics through Grafana.
Allow at least one scrape interval after generating traffic.

| Variable | Default | Description |
|---|---:|---|
| `API_PORT` | `8000` | API host port, bound to `127.0.0.1` |
| `PROMETHEUS_PORT` | `9090` | Prometheus host port, bound to `127.0.0.1` |
| `GRAFANA_PORT` | `3000` | Grafana host port, bound to `127.0.0.1` |

Set these in the shell or a local `.env` file when ports conflict. Repeat custom
settings on commands that recreate containers. For detached execution use
`docker compose up --build -d`; stop with `docker compose down`. For attached
execution Ctrl+C stops services; `docker compose down` removes their containers
and network.

### Grafana dashboard

Open **http://localhost:3000/d/system-resource-monitor/system-resource-monitor**.
No login, import, or manual data-source setup is required. The dashboard uses
Prometheus UID `prometheus`, refreshes every five seconds, and initially shows
the last 15 minutes. Its source is `grafana-dashboard.json`, loaded through
`grafana/provisioning/dashboards/dashboards.yml` and read-only Compose mounts.
UI saving is disabled. After editing the source, recreate Grafana with
`docker compose up -d --force-recreate --wait grafana` to refresh its file mounts.

| Panel | Measurement |
|---|---|
| HTTP Request Rate | Requests/second by normalized endpoint |
| HTTP Request Latency | p50 and p95 in seconds, using histogram bucket rates |
| Resource Samples Recorded | Estimated successful API writes in the selected time range |
| HTTP Error Rate | Percentage of requests returning 4xx or 5xx |
| Application Target Availability | Latest scrape status: UP (`1`) or DOWN (`0`) |
| Resource Usage | Latest CPU, memory and disk usage percentages |

Counter queries use `rate` or `increase` to account for resets. Rate windows use
Grafana's `$__rate_interval` with the provisioned five-second scrape interval.
The sample panel uses `increase` over `$__range`; scrape extrapolation can yield
fractional estimates, and writes before the first observed counter sample are
not recoverable. This panel is not the historical CSV row count. Latency
percentiles are estimates from histogram buckets and need observed requests.

Generate repeatable traffic from another terminal after services are healthy:

```bash
# Allow initial scrapes before changing counters.
sleep 10
for i in $(seq 1 30); do
  curl --fail --silent --show-error http://localhost:8000/health > /dev/null
  curl --fail --silent --show-error http://localhost:8000/status > /dev/null
  curl --fail --silent --show-error -X POST http://localhost:8000/record > /dev/null
  curl --fail --silent --show-error http://localhost:8000/report > /dev/null
  # A normal unknown-route response populates the HTTP error percentage.
  curl --silent --show-error --output /dev/null http://localhost:8000/not-found
  sleep 1
done
curl --fail http://localhost:8000/report
```

This records 30 additional samples and generates benign 404 responses without
changing application configuration or stopping services. Use your configured
`API_PORT` if different. Allow another scrape interval before inspecting panels;
rate-based charts need at least two observations. Resource gauges update only
on `/status` or `/record`, and will retain their last values after traffic stops.

For evidence, keep the traffic loop running, open the dashboard URL, choose
**Last 15 minutes** and five-second refresh, and wait for both latency curves
and the request series to appear. Capture the dashboard with its title, time
range, all six panels, nonzero recorded samples, and the green **UP** indicator.
Hover over HTTP Request Latency to capture both p50 and p95 values if needed.
Use browser zoom or a second screenshot to keep all panel titles readable.

### Controlled failure demonstration (under two minutes)

The demonstration uses the existing storage lock, not a special failure
endpoint. A separate process in the API container holds the same CSV sidecar
lock. Two sequential recording requests each exceed the normal ten-second
acquisition timeout and return **503**. They are separated by enough time for
Prometheus to observe an increase in the newly created error counter series.
The API and `/metrics` remain available; the target stays **UP** while the HTTP
error percentage rises.

Prepare **before recording**, using the existing three-service stack:

```bash
docker compose build api
docker compose up -d --no-build --wait --wait-timeout 180
docker compose ps
curl --fail -X POST http://localhost:8000/record
curl --fail http://localhost:8000/report
```

Open http://localhost:3000/d/system-resource-monitor/system-resource-monitor
with **Last 15 minutes** and **5s** refresh. Stop any other recording loops,
CLI `watch` commands or clients sharing this CSV so preservation checks can
compare exact sample counts. Keep the TODO 6 collector deployment separate.
Run from the repository root on Linux, macOS or WSL with Python 3.11+; host
Poetry packages are not required for the script:

```bash
python3 scripts/demonstrate_failure.py
```

The script respects `COMPOSE_PROJECT_NAME`, `API_PORT` and `GRAFANA_PORT` from
the shell. Export the same overrides used to start Compose; `.env` values are
not automatically loaded by Python. The default commands above need no overrides.

The script generates a 25-second successful baseline, holds the lock, checks
two 503 responses and their trace IDs, waits for Prometheus/Grafana to observe
the failures, and prints each request's start, storage warning and completion
JSON logs. It leaves eight seconds to inspect the graph, then releases the lock
and generates 25 seconds of successful recovery traffic. It verifies the error
percentage returns to zero, the target remains UP, failed requests did not
change CSV bytes, the original CSV prefix is unchanged, and the final report
contains exactly the expected samples.
It neither edits nor deletes existing measurements or the lock file.

Lock ownership is tied to an open process/file descriptor. Normal completion,
exceptions, Ctrl+C and SIGTERM send a release byte to the holder and close
its stdin. An independent **45-second watchdog** in the container bounds the
temporary lock even if the host is killed or disconnects. SIGKILL of the holder also releases
the OS lock. If interrupted after a POST was sent, allow the in-flight request
to finish; after early lock release it may succeed and append a valid sample.
Never delete the sidecar lock to clear contention.

Practical recording sequence (about 90–110 seconds with prebuilt containers):

1. **0–10s:** show three healthy services, an existing report and populated dashboard.
2. **10–40s:** run the script; show its successful baseline and green UP indicator.
3. **40–75s:** show both 503 trace IDs, the rising HTTP Error Rate graph, and the
   JSON start/warning/completion lines sharing one of those IDs.
4. **75–110s:** show successful recovery, error percentage returning to zero,
   green UP, and the final sample count and byte-preservation confirmation.

Timings depend on the host and scrape schedule. The rate window at this default
dashboard range is 20 seconds; wait for its five-second refresh to display the
last observations. Do not pause recording while holding the lock: the watchdog
will safely release it.

### Persistent storage

Named volumes retain API CSV/lock files (`metrics` at `/data`), Prometheus data
(`prometheus-data` at `/prometheus`), and Grafana's SQLite database and state
(`grafana-data` at `/var/lib/grafana`). Fresh volumes inherit writable image
ownership. Prometheus retains time-series data for seven days.

```bash
curl http://localhost:8000/report
docker compose up -d --force-recreate --wait
curl http://localhost:8000/report
```

Previously recorded samples remain. The application's in-memory metric counters
reset when the API restarts, while Prometheus retains its historical samples.
`docker compose down` keeps all named volumes; `docker compose down -v` deletes
their data. Do not edit the CSV or remove its lock while services are running.

### Original TODO 6 collector deployment

`docker-compose.todo6.yml` preserves the API and independent collector
configuration. To run it alongside monitoring, use a separate project and API
port; this also keeps its data volume separate:

```bash
API_PORT=8001 COLLECTOR_INTERVAL_SECONDS=5 \
  docker compose -p system-monitor-todo6 -f docker-compose.todo6.yml up --build -d
docker compose -p system-monitor-todo6 -f docker-compose.todo6.yml ps
curl http://localhost:8001/report
docker compose -p system-monitor-todo6 -f docker-compose.todo6.yml logs --tail=20 collector
docker compose -p system-monitor-todo6 -f docker-compose.todo6.yml down
```

The collector posts to `http://api:8000/record` within that project's network.
`COLLECTOR_INTERVAL_SECONDS` defaults to 30 (positive and finite), and
`COLLECTOR_REQUEST_TIMEOUT_SECONDS` defaults to 5 (greater than zero, at most 5).
These variables apply only to the TODO 6 alternative. The default monitoring
stack has no collector and records samples only on API/CLI commands.

The alternative retains its outage backoff, progress health check, and graceful
shutdown. Failed requests wait at least the collection interval; exponential
backoff is capped at the larger of 60 seconds and the interval. Timed-out POSTs
are not immediately retried because their outcome may already be persisted.
An unhealthy status does not automatically restart a container.

API storage must be writable by UID/GID 10001, including the sidecar lock.
Other mounts need compatible ownership. Readings reflect container-visible
resources: CPU/memory may reflect shared kernel/WSL values, and disk usage is
for the API root filesystem. They are not a complete host monitoring view.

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
docker logs "$(docker compose -p system-monitor-todo6 -f docker-compose.todo6.yml ps -q collector)" 2>&1 | jq .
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

The 140 tests cover sensors, CSV/report behavior, CLI/API commands, concurrency,
metrics, trace isolation, collector shutdown, lock-failure recovery and releases.
Unix signal and local socket tests require Linux, macOS, or WSL with localhost
networking permitted.
`poetry build` produces the 0.6.0 wheel and source archive under ignored `dist/`.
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

Version **0.6.0** is prepared; see the curated [changelog](CHANGELOG.md).
After reviewing and committing the final changes and verifying CI, manually
create the corresponding release tag on that commit:

```bash
git push origin main
git tag -a v0.6.0 -m "System Resource Monitor 0.6.0"
git push origin v0.6.0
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

Published documentation: **https://murainah.github.io/system-resource-monitor/**.
A successful Documentation workflow on `main` updates the site to that commit;
local documentation generation does not publish changes.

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

## Submission evidence

Collect evidence from your own running stack after the final commit is pushed.
Screenshots and videos are manual submission tasks; successful local checks do
not mean that a video has been recorded or a release published.

| Evidence | Recommended filename | What to show |
|---|---|---|
| Required Prometheus metrics | `todo7-01-metrics.png` | TYPE lines and values for request counter, duration histogram and sample counter |
| Instrumentation commit | `todo7-02-instrumentation-commit.txt` | Commit `4fb286ec982a3166a2d7f8e50d193a77b9687a1f` at this repository's GitHub commit URL, available after push |
| JSON correlation | `todo7-03-correlated-logs.png` | `docker logs` processed with `jq`; several entries sharing the response's trace ID |
| Stack and provisioning | `todo7-04-compose-provisioning.png` | Three service names and the datasource/dashboard provider configuration; include their source files |
| Target availability | `todo7-05-target-up.png` | Green UP in Grafana and a successful Prometheus target query |
| Populated dashboard | `todo7-06-dashboard.png` | All six panels, including request rate, p50/p95 and recorded samples |
| Failure/recovery video | `todo7-07-failure-recovery.mp4` | The prebuilt-container sequence above, under two minutes |
| Pending TODO 6 video | `todo6-compose-demo.mp4` | Original API/collector startup, healthy services, growing report, API responses, retained data after replacement and shutdown |

Use the metric, JSON-log and traffic commands in this README. The source files
are `docker-compose.yml`, `prometheus/prometheus.yml`, both Grafana provisioning
YAML files and `grafana-dashboard.json`; the TODO 6 video uses
`docker-compose.todo6.yml`. Keep evidence outside the checkout and preserve
named volumes. Both videos remain manual submission requirements.

## Project structure

| Path | Purpose |
|---|---|
| `src/system_resource_monitor/` | CLI, HTTP API, sensors, CSV storage/reporting, collector |
| `tests/` | Automated regression tests |
| `Dockerfile`, `docker-compose.yml` | API image and three-service monitoring stack |
| `docker-compose.todo6.yml` | Preserved API/collector deployment |
| `prometheus/`, `grafana/provisioning/` | Scraping, data-source and dashboard provisioning |
| `grafana-dashboard.json` | Version-controlled observability dashboard |
| `.github/workflows/` | CI, analysis, releases, and Pages deployment |
| `scripts/` | Documentation, release helpers and bounded lock-failure demonstration |
| `docs/tutorial.md`, `docs/templates/` | Tutorial and pdoc navigation template |
| `docs/reference/` | Earlier generated reference snapshot |
| `pyproject.toml`, `poetry.lock` | Metadata, locked dependencies, Ruff settings |
| `.pre-commit-config.yaml` | Ruff lint/format hooks |

## Troubleshooting

- **Poetry is missing or rejects dependency groups:** check `poetry --version`
  and follow the [installation guide][poetry-install].
- **No report data:** POST `/record` in the default stack, or use CLI `record`.
  Automatic collection is provided only by the TODO 6 alternative deployment.
- **CSV writes fail:** ensure the parent directory exists and is writable. For
  mounted Docker storage, check UID/GID 10001 permissions.
- **Port 8000 is occupied:** set `API_PORT=8001` for Compose and use that port in
  curl commands.
- **Collector reports failures:** use `docker compose -p system-monitor-todo6 -f docker-compose.todo6.yml logs api collector`;
  recovery can wait for the current backoff period.

## License and author

[MIT License](LICENSE). Author: [Abubakri Murainah](https://github.com/murainah).

[poetry-install]: https://python-poetry.org/docs/#installation
