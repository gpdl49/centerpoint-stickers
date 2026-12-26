FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.14-slim AS dependencies
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

FROM python:3.14-slim AS runtime
LABEL org.opencontainers.image.source="https://github.com/gpdl49/centerpoint-stickers"
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data
COPY --from=dependencies /app/.venv /app/.venv
COPY backend/sticker_backend ./sticker_backend
RUN groupadd --gid 10001 stickers \
    && useradd --uid 10001 --gid 10001 --no-create-home stickers \
    && install -d -o 10001 -g 10001 -m 0750 /data
USER 10001:10001
EXPOSE 8080
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/healthz', timeout=2).close()"]
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "2", "--preload", "sticker_backend.app:create_app()"]
