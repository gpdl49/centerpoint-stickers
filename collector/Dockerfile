FROM ghcr.io/astral-sh/uv:0.14.0 AS uv
FROM python:3.12-slim AS dependencies
COPY --from=uv /uv /bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.12-slim
LABEL org.opencontainers.image.source="https://github.com/gpdl49/centerpoint-stickers"
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 COLLECTOR_STATE_DIR=/state
WORKDIR /app
COPY --from=dependencies /app/.venv /app/.venv
COPY collector.py ./
RUN mkdir /state && chown 10001:10001 /state && chmod 0700 /state
USER 10001:10001
ENTRYPOINT ["/app/.venv/bin/python", "/app/collector.py"]
