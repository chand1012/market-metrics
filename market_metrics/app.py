"""FastAPI app: /metrics (Prometheus), /healthz, /api/state (JSON snapshot)."""
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from prometheus_client.asgi import make_asgi_app

from .config import Config, load_config
from .metrics import Metrics
from .sources import polymarket_loop, yfinance_loop


def create_app(cfg: Config | None = None, metrics: Metrics | None = None) -> FastAPI:
    cfg = cfg or load_config()
    metrics = metrics or Metrics()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        tasks = [asyncio.create_task(yfinance_loop(cfg, metrics)),
                 asyncio.create_task(polymarket_loop(cfg, metrics))]
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="market-metrics", lifespan=lifespan)
    app.mount("/metrics", make_asgi_app(registry=metrics.registry))

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "sources": {
            name: metrics.snapshot["errors"].get(name, "ok")
            for name in ("yfinance", "polymarket", "polymarket_scan")
            if name in metrics.snapshot["errors"] or name == "yfinance"}}

    @app.get("/api/state")
    async def state():
        return metrics.snapshot

    @app.get("/api/markets")
    async def markets():
        return list(metrics.snapshot["polymarket"].values())

    @app.get("/api/prices")
    async def prices():
        return metrics.snapshot["yfinance"]

    return app

