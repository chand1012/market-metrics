# syntax=docker/dockerfile:1
FROM python:3.15-alpine AS builder
COPY --from=ghcr.io/astral-sh/uv:0.7.17 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project \
    && find /app/.venv -depth -type d \( -name tests -o -name __pycache__ \) -exec rm -rf {} +

FROM python:3.15-alpine
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY market_metrics/ /app/market_metrics/
COPY main.py pyproject.toml config.toml ./
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    MARKET_METRICS_HOST=0.0.0.0 MARKET_METRICS_PORT=8000
RUN addgroup -S -g 10001 appuser && adduser -S -D -H -G appuser -u 10001 appuser && chown -R appuser:appuser /app
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"
CMD ["python", "-m", "market_metrics"]
