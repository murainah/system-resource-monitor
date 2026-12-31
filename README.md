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

## Build the package

Run `poetry build` to create a wheel (`.whl`) and source distribution (`.tar.gz`) in `dist/`. Run `poetry version` to see the package version.

See the [changelog](CHANGELOG.md) for version history.

## Python reference

After `poetry install`, regenerate the API reference from the package docstrings.

```bash
poetry run pdoc -o docs/reference system_resource_monitor
```

Open the [reference index](docs/reference/index.html) from your local checkout in a browser.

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
