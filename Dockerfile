FROM python:3.14-slim-bookworm AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_CREATE=false \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

RUN python -m venv /opt/poetry \
    && /opt/poetry/bin/pip install --no-cache-dir poetry==2.5.1 \
    && python -m venv /opt/venv

WORKDIR /build
COPY pyproject.toml poetry.lock ./
RUN /opt/poetry/bin/poetry install --only main --no-root

COPY README.md LICENSE ./
COPY src/ ./src/
RUN /opt/poetry/bin/poetry build --format wheel \
    && pip install --no-cache-dir --no-deps dist/*.whl

FROM python:3.14-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SYSTEM_MONITOR_JSON_LOGS=1 \
    PATH="/opt/venv/bin:$PATH" \
    SYSTEM_MONITOR_DATA_DIR=/data

COPY --from=builder /opt/venv /opt/venv
RUN groupadd --gid 10001 monitor \
    && useradd --uid 10001 --gid monitor --no-create-home --shell /usr/sbin/nologin monitor \
    && mkdir /data \
    && chown monitor:monitor /data

WORKDIR /data
USER 10001:10001
EXPOSE 8000
STOPSIGNAL SIGTERM

CMD ["gunicorn", "--logger-class", "system_resource_monitor.gunicorn_logging.JsonGunicornLogger", "--access-logfile", "-", "--bind", "0.0.0.0:8000", "--workers", "1", "--worker-class", "gthread", "--threads", "4", "--timeout", "30", "--graceful-timeout", "20", "--no-control-socket", "system_resource_monitor.api:create_app()"]
