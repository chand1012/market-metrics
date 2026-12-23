# market-metrics

A FastAPI service that exposes market data as Prometheus metrics. It polls two sources:

- **yfinance** — the last close (and percent change vs the previous close) for a
  configured list of symbols, fetched with one batched `yf.download` call every
  `interval_seconds`.
- **Polymarket US** (`gateway.polymarket.us`, no auth required) — for markets in
  the Crypto & Commodities hub: the YES price, best bid/ask, spread, and mid.
  It also polls `/bbo` at a paced rate for an explicit watchlist to get bid/ask
  depth and open interest.

Endpoints:

| Endpoint | Returns |
|---|---|
| `GET /metrics` | Prometheus metrics (for scraping) |
| `GET /api/state` | Exporter state |
| `GET /api/markets` | Discovered Polymarket markets |
| `GET /api/prices` | Current prices |
| `GET /healthz` | Health check |

## Quick start

```bash
uv sync
cp config.toml .            # edit symbols and intervals as needed
uv run python main.py       # or: uv run market-metrics --config config.toml
```

Configuration is TOML only. The default file is `./config.toml`; override it
with `--config` or the `MARKET_METRICS_CONFIG` environment variable. See
`config.toml` for available options.

## Design notes

These behaviors were verified against the live gateway on 2026-12-20.

**Hub filtering.** Only markets in the Crypto & Commodities hub
(`polymarket.us/hub/crypto-commodities`) are exported. The gateway offers no
hub or category filter — query params on the listing endpoint are ignored — and
`/v1/markets` entries carry no series slug. So the exporter identifies hub
markets by slug pattern instead: `*-updown-(5m|15m|1h|1d)-*` for the assets
listed in `polymarket.hub_assets` (btc, eth, sol, xrp, bnb, hype, doge, zec,
gold, silver), plus BTC ladder events (150k, above-yr, hitprice, pricerange)
when `include_ladders` is set. The `commodity` label holds the asset. Strike
markets (`*-above-day-*`) and macro markets (gas, beef, eggs) are not part of
the hub and are excluded.

**Why `/bbo` is only used for the watchlist.** The `/bbo` endpoint is rate
limited to about 5 requests per 15 seconds and returns 429s without a
`Retry-After` header. Polling the ~1,500 hub markets through it is not
feasible, so the exporter splits the work:

- Market breadth comes from full `/v1/markets` listing scans
  (`scan_interval_seconds`, 500 markets per page, offset pagination). Listing
  pages embed `outcomePrices` and best bid/ask quotes that match live BBO data.
- `/bbo` is reserved for the explicit `polymarket.symbols` watchlist. It is
  polled at `interval_seconds` with exponential backoff on 429s.

**Scan behavior.** Listing pages are deduplicated by slug because page order is
unstable between calls. Series for markets that expire or disappear are pruned.
When a poll fails, the poller keeps the last good gauge values and sets
`exporter_source_up` to 0.

## Metrics

| Metric | Labels | Meaning |
|---|---|---|
| `market_price` | `symbol, asset_type` | Last daily close (yfinance) |
| `market_price_change_pct` | `symbol, asset_type` | % vs previous close |
| `market_last_update_timestamp_seconds` | `symbol, asset_type` | Last successful yfinance poll |
| `polymarket_us_price` | `slug, category, commodity` | YES price, 0–1 |
| `polymarket_us_no_price` | same | `1 - YES` |
| `polymarket_us_best_bid` / `_best_ask` / `_spread` / `_mid_price` | same | Book (absent when no bids) |
| `polymarket_us_open_interest`, `_shares_traded`, `_bid_depth`, `_ask_depth` | same | Watchlist `/bbo` only |
| `polymarket_us_last_update_timestamp_seconds` | same | Last successful quote |
| `polymarket_us_markets_discovered` | `category, commodity` | Count in current scan |
| `exporter_source_up` | `source` | 1 if last poll succeeded |

## Prometheus and Grafana

Run Prometheus with the bundled config, which scrapes `:8000` and loads
`prometheus/alerts.yml`:

```bash
prometheus --config.file=prometheus/prometheus.yml
```

Import `grafana/dashboards/market-metrics.json` into Grafana (datasource UID
`prometheus`). The bundled alerts cover: source down, stale BBO (>90 s), wide
spread, and yfinance price drop.

## Docker

```bash
docker build -t market-metrics .
docker run -d --name market-metrics -p 8000:8000 market-metrics
```

The image bakes in `config.toml` and binds `0.0.0.0:8000` (controlled by
`MARKET_METRICS_HOST` and `MARKET_METRICS_PORT`). To use a different config,
mount it and point the exporter at it:

```bash
docker run -d -p 8000:8000 -v ./my-config.toml:/app/config.toml market-metrics
```

GitHub Actions (`.github/workflows/docker.yml`) builds and pushes
`ghcr.io/<owner>/market-metrics` on pushes to `main` and `v*` tags. Branch
pushes also get a `<branch>` tag; pushes to `main` get `latest`.

```bash
docker run -d --name market-metrics -p 8000:8000 ghcr.io/<owner>/market-metrics
```

## Tests

```bash
uv run pytest
```