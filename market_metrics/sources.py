"""Pollers: yfinance (sync, run in a thread) and Polymarket US gateway (async)."""
import asyncio
import json
import math
import re
from contextlib import suppress

import httpx2
import pandas as pd
import yfinance as yf

from .config import Config
from .metrics import Metrics

# --- yfinance ----------------------------------------------------------------

def _close_series(frame: pd.DataFrame, symbol: str) -> pd.Series:
    """Extract the Close series for one symbol from yf.download output
    (multi-symbol frames have a (field, ticker) MultiIndex; single-symbol
    frames have flat columns)."""
    col = frame[("Close", symbol)] if isinstance(frame.columns, pd.MultiIndex) else frame["Close"]
    return col if isinstance(col, pd.Series) else col.iloc[:, 0]


def fetch_yfinance(symbols: list[str]) -> dict[str, tuple[float, float | None]]:
    """One batched download -> {symbol: (last_close, previous_close)}.
    Drops NaN rows: on weekends/holidays a symbol's last row is empty."""
    if not symbols:
        return {}
    frame = yf.download(symbols, period="5d", interval="1d", auto_adjust=False,
                        progress=False, threads=True)
    if frame is None or frame.empty:
        return {}
    out: dict[str, tuple[float, float | None]] = {}
    for symbol in symbols:
        try:
            closes = _close_series(frame, symbol).dropna()
        except KeyError:
            continue
        if len(closes) == 0:
            continue
        last = float(closes.iloc[-1])
        if not math.isfinite(last):
            continue
        prev = float(closes.iloc[-2]) if len(closes) > 1 else None
        out[symbol] = (last, prev if prev and math.isfinite(prev) else None)
    return out


async def yfinance_loop(cfg: Config, metrics: Metrics) -> None:
    syms = [(s.symbol, s.asset_type) for s in cfg.yfinance.symbols]
    while True:
        try:
            results = await asyncio.to_thread(fetch_yfinance, [s for s, _ in syms])
            for symbol, asset_type in syms:
                if symbol in results:
                    metrics.set_yfinance(symbol, asset_type, *results[symbol])
            metrics.prune_yfinance({s: t for s, t in syms if s in results})
            metrics.note_success("yfinance")
        except Exception as exc:  # noqa: BLE001 - keep last-good gauges, retry next interval
            metrics.note_failure("yfinance", f"{type(exc).__name__}: {exc}")
        await asyncio.sleep(cfg.yfinance.interval_seconds)


# --- Polymarket US gateway ------------------------------------------------------

def _px(value) -> float | None:
    """{'value': '0.13', 'currency': 'USD'} -> 0.13; None stays None."""
    if not isinstance(value, dict):
        return None
    try:
        return float(value["value"])
    except (KeyError, TypeError, ValueError):
        return None


def parse_bbo(payload: dict) -> dict:
    md = payload.get("marketData", {})
    def num(k):
        try:
            return float(md[k])
        except (KeyError, TypeError, ValueError):
            return None
    return {
        "current_px": _px(md.get("currentPx")),
        "last_trade_px": _px(md.get("lastTradePx")),
        "best_bid": _px(md.get("bestBid")),
        "best_ask": _px(md.get("bestAsk")),
        "open_interest": num("openInterest"),
        "shares_traded": num("sharesTraded"),
        "bid_depth": num("bidDepth"),
        "ask_depth": num("askDepth"),
        "state": md.get("state", ""),
    }


# Hub slugs carry an opaque prefix, e.g. cpc-btc-updown-1h-..., cpceth-eth-updown-15m-...,
# cpausp-gold-updown-1d-...; the asset is the token right before "-updown-".
_UPDOWN = re.compile(r"^(?:[a-z]+-)?([a-z]+)-updown-(?:5m|15m|1h|1d)-")
_LADDER = re.compile(r"^(?:[a-z]+-)?btc-(?:150k|above-yr|hitprice|pricerange)-")


def classify(market: dict, cfg: Config) -> dict | None:
    """Crypto & Commodities hub only: return {slug, category, commodity}
    (commodity = asset, e.g. btc/gold) or None."""
    slug = market.get("slug", "")
    category = market.get("category", "")
    if cfg.polymarket.symbols:  # explicit allowlist: metadata is not fetchable per-slug
        if slug not in cfg.polymarket.symbols:
            return None
        return {"slug": slug, "category": category or "manual", "commodity": ""}
    if (match := _UPDOWN.match(slug)) and match.group(1) in cfg.polymarket.hub_assets:
        return {"slug": slug, "category": category, "commodity": match.group(1)}
    if cfg.polymarket.include_ladders and _LADDER.match(slug):
        return {"slug": slug, "category": category, "commodity": "btc"}
    return None


def parse_listing(market: dict) -> dict:
    """Quote data embedded in a /v1/markets listing entry (no OI/depth).
    outcomePrices is a JSON string like '["0.0100"]'; first entry is YES."""
    price = None
    with suppress(ValueError, IndexError, TypeError):
        price = float(json.loads(market.get("outcomePrices", "[]"))[0])
    if price is None:  # fall back to the long (Yes) market side
        for side in market.get("marketSides", []):
            if side.get("long"):
                with suppress(KeyError, TypeError, ValueError):
                    price = float(side["price"])
                break
    return {"current_px": price, "last_trade_px": None,
            "best_bid": _px(market.get("bestBidQuote")), "best_ask": _px(market.get("bestAskQuote")),
            "open_interest": None, "shares_traded": None, "bid_depth": None, "ask_depth": None,
            "state": market.get("status", ""), "source": "listing"}


async def scan_listing(client: httpx2.AsyncClient, cfg: Config, metrics: Metrics) -> list[dict]:
    """One full pass over /v1/markets, setting quote metrics for every
    crypto/commodity market. Listing pages are not rate-limited the way
    /bbo is, so this is the breadth path. Returns the discovered targets."""
    seen: dict[str, dict] = {}
    offset = 0
    while True:
        resp = await client.get("/v1/markets", params={
            "active": True, "closed": False,
            "limit": cfg.polymarket.page_size, "offset": offset})
        resp.raise_for_status()
        markets = resp.json().get("markets", [])
        for market in markets:
            info = classify(market, cfg)
            if info:
                seen[info["slug"]] = info
                metrics.set_polymarket(info, parse_listing(market))
        if len(markets) < cfg.polymarket.page_size:
            break
        offset += cfg.polymarket.page_size
    result = list(seen.values())
    if cfg.polymarket.max_markets:
        result = result[: cfg.polymarket.max_markets]
    return result


async def poll_watchlist_bbo(client: httpx2.AsyncClient, cfg: Config, metrics: Metrics,
                              by_slug: dict[str, dict]) -> None:
    """Paced /bbo for the explicit `symbols` watchlist only. The gateway
    allows ~5 BBO requests per 15s (observed, no Retry-After), so requests
    are sequential with >= interval_seconds spacing and 429 backoff."""
    for slug in cfg.polymarket.symbols:
        labels = by_slug.get(slug) or {"slug": slug, "category": "manual", "commodity": ""}
        for attempt in range(4):
            try:
                resp = await client.get(f"/v1/markets/{slug}/bbo")
                if resp.status_code == 429:
                    await asyncio.sleep(2 ** attempt)
                    continue
                resp.raise_for_status()
                data = parse_bbo(resp.json())
                data["source"] = "bbo"
                metrics.set_polymarket(labels, data)
                metrics.pm_poll_total.labels(result="success").inc()
                break
            except Exception as exc:  # noqa: BLE001 - retry with backoff
                if attempt == 3:
                    metrics.pm_poll_total.labels(result="failure").inc()
                    metrics.note_failure("polymarket", f"{slug}: {type(exc).__name__}: {exc}")
                await asyncio.sleep(2 ** attempt)
        await asyncio.sleep(cfg.polymarket.interval_seconds)


async def polymarket_loop(cfg: Config, metrics: Metrics) -> None:
    pm = cfg.polymarket
    async with httpx2.AsyncClient(base_url=pm.base_url, timeout=30.0) as client:
        while True:
            try:
                targets = await scan_listing(client, cfg, metrics)
                counts: dict[tuple, int] = {}
                for t in targets:
                    counts[(t["category"], t["commodity"])] = counts.get((t["category"], t["commodity"]), 0) + 1
                for (category, commodity), n in counts.items():
                    metrics.pm_markets_discovered.labels(category=category, commodity=commodity).set(n)
                await poll_watchlist_bbo(client, cfg, metrics, {t["slug"]: t for t in targets})
                metrics.prune_polymarket(
                    {(t["slug"], t["category"], t["commodity"]) for t in targets}
                    | {(s, "manual", "") for s in cfg.polymarket.symbols})
                metrics.note_success("polymarket")
            except Exception as exc:  # noqa: BLE001 - keep last-good gauges, retry next scan
                metrics.note_failure("polymarket_scan", f"{type(exc).__name__}: {exc}")
            await asyncio.sleep(pm.scan_interval_seconds)
