# market-metrics

FastAPI + Prometheus exporter for two sources:

- **yfinance** — last close (and % change vs previous close) for a configured
  symbol list, via one batched `yf.download` every `interval_seconds`.
- **Polymarket US gateway** (`gateway.polymarket.us`, no auth) — YES price,
  best bid/ask, spread, mid for the **Crypto & Commodities hub** markets,
  plus a paced `/bbo` watchlist for bid/ask depth and open interest.

Scrape `GET /metrics`, inspect `GET /api/state`, `GET /api/markets`,
`GET /api/prices`, `GET /healthz`.

## Quick start

```bash
uv sync
cp config.toml .            # edit symbols / intervals as needed
uv run python main.py      # or: uv run market-metrics --config config.toml
```

Config is TOML only (default `./config.toml`, override with `--config` or
`MARKET_METRICS_CONFIG`). See `config.toml`.

## Design notes (verified live, 2026-12-20)

- **Crypto & Commodities hub only** (`polymarket.us/hub/crypto-commodities`).
  The gateway has no hub/category filter (query params are ignored), and
  `/v1/markets` entries carry no series slug — so the hub is identified by
  slug pattern: `*-updown-(5m|15m|1h|1d)-*` for the assets in
  `polymarket.hub_assets` (btc, eth, sol, xrp, bnb, hype, doge, zec, gold,
  silver), plus BTC ladder events (150k, above-yr, hitprice, pricerange)
  when `include_ladders` is set. The `commodity` label is the asset.
  Strike markets (`*-above-day-*`) and macro markets (gas, beef, eggs)
  are *not* in the hub and are excluded.
- **`/bbo` is rate-limited to ~5 requests per 15 s** (429s, no
  `Retry-After`). Polling ~1,500 markets via `/bbo` is infeasible, so:
  breadth comes from full `/v1/markets` listing scans (`scan_interval_seconds`,
  500/page, offset-paginated; pages embed `outcomePrices` + best bid/ask
  quotes, matching live BBO), and `/bbo` is reserved for the explicit
  `polymarket.symbols` watchlist, paced at `interval_seconds` with
  exponential backoff on 429.
- Listing pages are deduped by slug (page order is unstable between
  calls). Stale series are pruned when markets expire/disappear.
- Pollers keep last-good gauges on failure and set `exporter_source_up`.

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

## Prometheus + Grafana

```bash
prometheus --config.file=prometheus/prometheus.yml   # scrapes :8000, loads prometheus/alerts.yml
```

Import `grafana/dashboards/market-metrics.json` (datasource UID `prometheus`).
Alerts: source down, stale BBO (>90 s), wide spread, yfinance price drop.

## Docker

```bash
docker build -t market-metrics .
docker run -d --name market-metrics -p 8000:8000 market-metrics
```

The image bakes in `config.toml` and binds `0.0.0.0:8000` via
`MARKET_METRICS_HOST`/`MARKET_METRICS_PORT`. To use a different config,
mount it and point at it:

```bash
docker run -d -p 8000:8000 -v ./my-config.toml:/app/config.toml market-metrics
```

GitHub Actions (`.github/workflows/docker.yml`) builds and pushes
`ghcr.io/<owner>/market-metrics` on pushes to `main` and `v*` tags
(branches also get a `<branch>` tag; tags get `latest` on `main`).

```bash
docker run -d --name market-metrics -p 8000:8000 ghcr.io/<owner>/market-metrics
```

## Tests

```bash
uv run pytest
```
