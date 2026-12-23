"""python -m market_metrics [--config path.toml]"""
import argparse
import os
from dataclasses import replace

import uvicorn

from .app import create_app
from .config import load_config


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=None, help="TOML config path (default: config.toml / $MARKET_METRICS_CONFIG)")
    args = parser.parse_args()
    cfg = load_config(args.config) if args.config else load_config()
    # Env overrides so a container can bind 0.0.0.0 without editing config.toml.
    host = os.environ.get("MARKET_METRICS_HOST")
    port = os.environ.get("MARKET_METRICS_PORT")
    if host or port:
        cfg = replace(cfg, server=replace(cfg.server, host=host or cfg.server.host, port=int(port) if port else cfg.server.port))
    uvicorn.run(create_app(cfg), host=cfg.server.host, port=cfg.server.port)


if __name__ == "__main__":
    main()
