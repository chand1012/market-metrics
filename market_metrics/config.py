"""Config loaded from a TOML file (default: ./config.toml).

Path override: MARKET_METRICS_CONFIG env var, or `python -m market_metrics --config`.
"""
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PATH = Path(os.environ.get("MARKET_METRICS_CONFIG", "config.toml"))


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000


@dataclass(frozen=True)
class YFinanceSymbol:
    symbol: str
    asset_type: str = "equity"  # equity | etf | index | crypto | commodity | fx


@dataclass(frozen=True)
class YFinanceConfig:
    interval_seconds: float = 300.0
    symbols: tuple[YFinanceSymbol, ...] = ()


@dataclass(frozen=True)
class PolymarketConfig:
    base_url: str = "https://gateway.polymarket.us"
    scan_interval_seconds: float = 120.0  # full /v1/markets listing scan
    interval_seconds: float = 3.0  # min spacing between watchlist /bbo requests
    page_size: int = 500  # gateway caps a page at 500; offset-paginate past it
    # Crypto & Commodities hub only (polymarket.us/hub/crypto-commodities):
    # `*-updown-(5m|15m|1h|1d)-*` markets for these assets, plus BTC ladder
    # events. The gateway has no hub/category filter (params are ignored),
    # so the hub is identified by slug pattern. `commodity` label = asset.
    hub_assets: tuple[str, ...] = ("btc", "eth", "sol", "xrp", "bnb", "hype", "doge", "zec", "gold", "silver")
    include_ladders: bool = True  # BTC: 150k, above-yr, hitprice, pricerange
    symbols: tuple[str, ...] = ()  # /bbo watchlist (paced); listing scan still runs
    max_markets: int = 0  # 0 = no cap


@dataclass(frozen=True)
class Config:
    server: ServerConfig = ServerConfig()
    yfinance: YFinanceConfig = YFinanceConfig()
    polymarket: PolymarketConfig = PolymarketConfig()


def load_config(path: str | Path = DEFAULT_PATH) -> Config:
    try:
        with open(path, "rb") as fh:
            raw = tomllib.load(fh)
    except FileNotFoundError:
        raise FileNotFoundError(f"config not found: {path} (set MARKET_METRICS_CONFIG)") from None

    yf = raw.get("yfinance", {})
    symbols = tuple(
        YFinanceSymbol(symbol=s["symbol"], asset_type=s.get("asset_type", "equity"))
        for s in yf.get("symbols", [])
    )
    pm = raw.get("polymarket", {})
    return Config(
        server=ServerConfig(**raw.get("server", {})),
        yfinance=YFinanceConfig(interval_seconds=yf.get("interval_seconds", 300.0), symbols=symbols),
        polymarket=PolymarketConfig(
            base_url=pm.get("base_url", "https://gateway.polymarket.us"),
            scan_interval_seconds=pm.get("scan_interval_seconds", 120.0),
            interval_seconds=pm.get("interval_seconds", 3.0),
            page_size=pm.get("page_size", 500),
            hub_assets=tuple(pm.get("hub_assets", PolymarketConfig.hub_assets)),
            include_ladders=pm.get("include_ladders", True),
            symbols=tuple(pm.get("symbols", ())),
            max_markets=pm.get("max_markets", 0),
        ),
    )
