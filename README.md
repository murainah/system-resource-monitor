# System Resource Monitor

System Resource Monitor is a Python command-line tool for checking CPU, memory, and root filesystem usage. It can display a live snapshot, record samples to CSV, and report the average, minimum, and maximum usage for each resource.

## Installation

Install Python 3.11 or newer and [Poetry][poetry-install] 2.2 or newer. From a terminal, clone the project and install it with its dependencies.

```bash
git clone https://github.com/murainah/system-resource-monitor.git
cd system-resource-monitor
poetry install
```

## Usage

Run these commands from the project directory. The [usage tutorial](docs/tutorial.md) walks through a complete recording session.

| Command | What it does |
|---|---|
| `poetry run system-monitor status` | Displays a snapshot of CPU, memory, and disk usage. |
| `poetry run system-monitor record` | Appends one sample to `system_metrics.csv`. |
| `poetry run system-monitor watch --interval 5` | Keeps appending samples to `system_metrics.csv` until you press Ctrl+C. |
| `poetry run system-monitor report` | Reads `system_metrics.csv` and prints the average, minimum, maximum, and sample count. |

CSV paths are relative to the current directory by default. Both `record` and `report` accept `--file` to use a different path.

```bash
poetry run system-monitor record --file metrics.csv
poetry run system-monitor report --file metrics.csv
```

The `watch` interval defaults to five seconds and must be finite and positive. It is the delay after each sample. Collecting CPU usage itself takes about one second. Run `poetry run system-monitor --help` to list the available commands and options.

## HTTP API

Start the Flask development server locally after `poetry install`:

```bash
SYSTEM_MONITOR_DATA_DIR=/tmp/system-monitor-data \
  poetry run flask --app system_resource_monitor.api:create_app run --host 127.0.0.1 --port 5000
```

This command is for local development. The API has no authentication; keep it
bound to localhost. A production server and container deployment are separate
coursework stages.

`SYSTEM_MONITOR_DATA_DIR` selects the storage directory, created at startup.
It defaults to the current directory. The CSV filename is `system_metrics.csv`.
Python callers and tests can instead pass `{"DATA_DIR": path}` to `create_app`.
Invalid directory configuration fails startup.

| Endpoint | Successful response |
|---|---|
| `GET /health` | `200`, `{"status": "ok"}`; process liveness, without testing sensors or storage |
| `GET /status` | `200`, the current measurement, with the same fields as a CSV sample |
| `POST /record` | `201`, the collected measurement after it has been appended to CSV |
| `GET /report` | `200`, `sample_count` and per-resource `average`, `minimum`, and `maximum` percentages under `metrics` |

```bash
curl http://127.0.0.1:5000/health
curl http://127.0.0.1:5000/status
curl -X POST http://127.0.0.1:5000/record
curl http://127.0.0.1:5000/report
```

Requests take no body or query parameters; client-supplied measurements and file
paths are rejected with `400`. Oversized bodies receive `413`. Unsupported
methods and unknown routes receive JSON `405` and `404` errors respectively.
A missing report CSV returns `404`; an empty CSV returns `200` with
`{"sample_count": 0, "metrics": {}}`. Invalid stored data and filesystem failures
return `500` without exposing internal paths or exception details. Sensor
unavailability returns `503`. CPU sampling takes about one second for both
`/status` and `/record`.

CSV readers and writers, including the existing CLI commands, share a
cross-process sidecar lock (`system_metrics.csv.lock`). Lock acquisition waits
up to ten seconds; the API returns `503` when storage remains busy. The data
directory must be writable, including when generating reports. Use local disk
storage with filesystem locking support, and avoid editing the CSV or deleting
its lock file while the application is running. CLI commands keep their existing
paths; point `record --file` and `report --file` at the API's CSV when sharing data.

## Docker

Install Docker Engine or Docker Desktop and build from the repository root:

```bash
docker build -t system-resource-monitor:todo6 .
docker volume create system-monitor-data
docker run -d --name system-monitor \
  -p 127.0.0.1:8000:8000 \
  --mount type=volume,source=system-monitor-data,target=/data \
  system-resource-monitor:todo6
```

The image uses Python 3.14 and installs production dependencies from
`poetry.lock`. Poetry and development tools stay in the build stage. Gunicorn
runs as UID/GID `10001:10001` with two workers on port 8000. Only package inputs
are included in the Docker build context.

```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/status
curl -X POST http://127.0.0.1:8000/record
curl http://127.0.0.1:8000/report
docker exec system-monitor id
```

`/data` is writable by the application user. A fresh named volume inherits that
ownership. To use a subdirectory, add
`-e SYSTEM_MONITOR_DATA_DIR=/data/measurements` to `docker run` while retaining
the mount at `/data`. Other volume targets or bind mounts must already be
writable by UID/GID 10001; the application does not run as root to change their
permissions. Keep the CSV and its sidecar lock together on the same volume.

Stop gracefully, allowing more time than Gunicorn's 20-second graceful timeout:

```bash
docker stop --timeout 30 system-monitor
docker start system-monitor
curl http://127.0.0.1:8000/report
```

The named volume retains samples across stops and replacement containers. To
replace a container, stop it, run `docker rm system-monitor`, and repeat the
original `docker run` command with the same volume. Removing the volume deletes
the recorded data.

The CLI remains available inside the image. For example, after stopping the API,
record or report against the same volume:

```bash
docker run --rm --mount type=volume,source=system-monitor-data,target=/data \
  system-resource-monitor:todo6 system-monitor record
docker run --rm --mount type=volume,source=system-monitor-data,target=/data \
  system-resource-monitor:todo6 system-monitor report
```

## Docker Compose collector

Docker Compose builds the API image and starts two services: the API and a
separate collector process. The collector calls `http://api:8000/record` over
the Compose network. Only the API port is published, bound to localhost. Docker
Engine and the Compose plugin are required.

```bash
docker compose config
COLLECTOR_INTERVAL_SECONDS=10 docker compose up --build -d
docker compose ps
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/report
docker compose logs -f collector
```

The named `metrics` volume stores `/data/system_metrics.csv` and its lock file.
The API image creates `/data` owned by UID/GID 10001, so a new named volume is
writable by the non-root API user. Keep this volume attached to the API service.
The collector has no storage mount and cannot edit the CSV directly.

| Variable | Default | Description |
|---|---:|---|
| `API_PORT` | `8000` | Host port, published on `127.0.0.1` only |
| `COLLECTOR_INTERVAL_SECONDS` | `30` | Delay after each completed request; must be positive and finite |
| `COLLECTOR_REQUEST_TIMEOUT_SECONDS` | `5` | Absolute HTTP deadline; greater than zero and at most 5 seconds |

The collector makes one POST per cycle. It does not immediately retry a timed
out POST because the API may already have saved that sample. For connection or
server failures, it waits with exponential backoff capped at the larger of 60 seconds and the configured interval, then
tries again. Successful requests reset the delay to the configured interval.
The Linux collector bounds each request with a SIGALRM deadline, including DNS and response headers. It runs in the main thread. The five-second maximum fits inside the ten-second Compose shutdown grace period.
The timeout applies to each request, and the interval starts after the request
finishes. SIGTERM stops the collector; Gunicorn drains in-flight requests and
the Compose services allow up to 30 seconds for API shutdown.

Verify collection by waiting longer than one interval and checking that the
report count increases. To test recovery, stop only the API and observe the
collector log, then restart the API:

```bash
docker compose stop api
docker compose logs --tail=20 collector
docker compose start api
curl http://127.0.0.1:8000/health
docker compose logs -f collector
curl http://127.0.0.1:8000/report
```

Stop and restart both services while preserving the named volume:

```bash
docker compose down
docker compose up -d
curl http://127.0.0.1:8000/report
```

`docker compose down` keeps named volumes. `docker compose down -v` removes the
recorded data. To verify replacement explicitly, run `docker compose down`,
then `docker compose up -d` and confirm the prior report count remains before
the next collector cycle adds another row.

For a complete shutdown, stop the services and remove their containers while
keeping data:

```bash
docker compose down
```

The collector and API see container-visible resource readings. CPU and memory
may reflect shared kernel/WSL values rather than container limits; disk usage is
for the API container's root filesystem.

Measurements describe the resources visible through the container's operating
system interfaces. CPU and memory readings may reflect shared kernel/WSL values
rather than container limits; disk usage is for the container's root filesystem.
These are not a complete host monitoring view. No privileged mode, host PID
namespace, or host filesystem mounts are required. The API has no
authentication, so the example publishes its port only on localhost.

## Logging

Diagnostics go to stderr and default to `WARNING`. Place `--log-level` before the command to change the minimum level.

```bash
poetry run system-monitor --log-level DEBUG status
poetry run system-monitor --log-level INFO record
```

- `DEBUG` shows the collected measurement values.
- `INFO` confirms that a sample was appended to a CSV.
- `WARNING` flags each resource whose usage is at least 90%.
- `ERROR` reports problems such as a missing, unreadable, or invalid CSV or a failed write.
- `CRITICAL` reports a sensor failure that prevents collecting a sample.

## Development checks

`poetry install` installs pytest, Ruff, and pre-commit in the project environment. The tests cover resource sampling, CSV recording and reports, CLI arguments, logging, and continuous monitoring using mocked sensors and temporary files.

```bash
poetry run pytest
poetry run ruff check .
poetry run ruff format --check .
```

Install the Git hook once per clone. It runs both Ruff checks on staged Python files before each commit. Use `--all-files` to check all tracked Python files immediately.

```bash
poetry run pre-commit install
poetry run pre-commit run --all-files
```

## Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request using Ubuntu 24.04
with independent Python 3.11, 3.12, and 3.14 jobs. Python 3.11 is the declared
minimum; all three versions satisfy the locked dependency requirements. The
matrix also exercises both lock-file selections for NumPy (2.4.6 before 3.14,
2.5.4 on 3.14) and pdoc (16.0.0 before 3.14, 15.0.4 on 3.14). Ubuntu provides
the Unix signals used by the collector and its shutdown regression test.

Each job installs Poetry 2.5.1 and the locked dependencies, runs the complete
pytest suite, and builds the wheel and source distribution. Poetry downloads
are cached by operating system, architecture, Python version, and dependency
file hashes. One failing Python job does not cancel the others.

JUnit reports and distributions appear as separate artifacts for each Python
version on the GitHub Actions run page, retained for 14 days. Report upload runs
even after test failures; test and build failures still fail the job. A build
is attempted after test failures so its result is also visible. Reproduce the
test report locally with `poetry run pytest --junitxml=reports/pytest.xml`.
Local validation does not establish that the remote workflow has run; confirm
all three jobs and their artifacts after pushing the workflow to GitHub.

The separate `analysis` job runs once on Ubuntu with Python 3.14. It runs the
existing pre-commit hooks, which already execute Ruff lint and formatting
checks, so CI does not repeat those commands separately. Gitleaks 8.30.1 scans
the fetched Git history with full secret redaction, using the free standalone
CLI. pip-audit 2.10.1 checks every package/version in `poetry.lock`, including
development dependencies and alternate Python/platform selections, without
installing or resolving them again. Separate batches cover alternate versions
of the same package; any failed batch fails the audit. Its isolated environment
leaves project dependencies unchanged.

Quality failures, detected secrets, vulnerable dependencies, and scanner errors
fail the analysis job. The scans still run after a lint failure, and available
redacted secret and dependency JSON reports are retained as the
`analysis-reports` artifact for 14 days. Findings require review; none are
automatically ignored or fixed. The `analysis` and `test-and-build` jobs remain
independent, and release publication requires both to succeed. Remote execution
and artifact upload must be confirmed on GitHub after pushing.

## Automated releases

After completing TODO 6, the proposed next version is **0.5.0**: it adds the
HTTP API, container deployment, and delivery automation to 0.4.0. The package
version is still 0.4.0. When ready, update it with `poetry version 0.5.0`, update
`CHANGELOG.md` with the reviewed release highlights, verify the project, and
commit those changes manually. Then create and push the matching tag:

```bash
git tag -a v0.5.0 -m "System Resource Monitor 0.5.0"
git push origin main
git push origin v0.5.0
```

These are future manual release steps. Do not tag an earlier commit: the tag
must include the version update and release workflow. Stable tags must use
`vMAJOR.MINOR.PATCH`, with no leading zeros or prerelease suffixes, and match
`pyproject.toml` exactly. Other tag formats cannot publish a release.

The same CI workflow runs its full Python matrix and analysis for the tag.
Only after all jobs succeed does the publication job receive `contents: write`.
It revalidates the tag/commit, downloads artifacts only from that workflow run,
and attaches the verified Python 3.14 wheel/source archive, distinctly named
JUnit reports from all three Python jobs, and security JSON reports. The other
matrix distributions remain available as CI artifacts.

Release notes list commits since the highest lower stable version tag reachable
from the tagged commit, excluding the current tag and aliases on the current
commit. If no older tag exists, notes include the full reachable history.
`CHANGELOG.md` remains the manually curated version history; generated Git
notes become the GitHub release description.

Publication is serialized per tag. Existing releases, including drafts, are
left unchanged on reruns. New releases are created as drafts with their assets
before publication. If upload or publication fails, review any remaining draft
and its assets manually; the workflow deliberately does not overwrite it.
Confirm the three Python jobs, analysis results, release notes, and downloadable
assets on GitHub after pushing the release tag. Local validation cannot confirm
remote publication. Repository Actions policies must permit this workflow and
the release job's scoped write permission; no additional secret is required.

## Build the package

Run `poetry build` to create a wheel (`.whl`) and source distribution (`.tar.gz`) in `dist/`. Run `poetry version` to see the package version.

See the [changelog](CHANGELOG.md) for version history.

## Python reference

Expected documentation URL: **https://murainah.github.io/system-resource-monitor/**.
This is the intended Pages address; publication has not yet been verified.

After `poetry install`, generate the complete site, including every module's API
reference, this usage guide, the existing tutorial, changelog, and license:

```bash
poetry run python scripts/build_docs.py
python -m http.server 8080 --bind 127.0.0.1 --directory build/docs
```

Open `http://127.0.0.1:8080/` to preview. Stop the preview server with Ctrl+C.
Generation imports modules for pdoc inspection; it does not call the application
factory, collect samples, start services, or require containers. Output stays in
ignored `build/docs/`. Existing checked-in reference HTML is preserved as an
earlier coursework snapshot; new generated pages are not committed.

The separate Documentation workflow builds and deploys a Pages artifact on
pushes to `main` only. Its build job has read-only repository access; only the
deployment job has `pages: write` and `id-token: write`. Deployment runs are
serialized through the `github-pages` concurrency group.

In GitHub **Settings → Pages → Build and deployment**, select **GitHub Actions**
as the source. Permit the Pages actions in repository/organization Actions
settings. If the `github-pages` environment has deployment branch restrictions,
allow `main` only and satisfy any required reviewer approvals. Push the workflow
to `main`, inspect its deployment result, and then verify the expected URL and
navigation. Feature branches, pull requests, and version tags do not deploy.

## Project structure

| Path | Purpose |
|---|---|
| `src/system_resource_monitor/` | CLI, resource collection, CSV recording, continuous sampling, and report generation |
| `tests/` | pytest suite |
| `docs/reference/` | Generated Python API reference |
| `pyproject.toml` and `poetry.lock` | Package metadata, dependency versions, and Ruff configuration |
| `.pre-commit-config.yaml` | Ruff checks run by the Git hook |

## Troubleshooting

- **Poetry is missing or rejects `dependency-groups`.** Verify the installed version with `poetry --version` and follow the [Poetry installation guide][poetry-install] to install or update it.
- **The report cannot find the CSV.** Run `record` first, use the same working directory, and pass the same `--file` path to both commands when using a custom filename.
- **The report says no measurements are available.** Record a sample to populate the CSV. For an invalid CSV, use a file produced by `record` or `watch`.
- **Recording fails to write a CSV.** Check that the parent directory exists and that you have permission to write there.

## License

This project is licensed under the [MIT License](LICENSE).

## Author

[Abubakri Murainah](https://github.com/murainah)

[poetry-install]: https://python-poetry.org/docs/#installation


Collector health uses an atomically published progress deadline in `/tmp`.
Every request attempt, including failures, advances that deadline. Scheduled
waits include the configured interval or backoff, request timeout, and five
seconds of scheduling tolerance. Long intervals and API outages stay healthy;
a missed deadline marks the collector unhealthy. Detection of a stall during a
long scheduled wait can take until that next expected attempt. Docker probes
every 15 seconds and requires three failures. An unhealthy status reports the
problem but does not automatically restart the collector.
