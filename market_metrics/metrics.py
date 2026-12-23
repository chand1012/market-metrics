"""Prometheus gauges + last-good snapshot store. Pollers write here; /metrics
is served by prometheus_client.make_asgi_app on the default registry."""
import threading
import time
from contextlib import suppress

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

_LABELS_PM = ["slug", "category", "commodity"]


class Metrics:
    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        # yfinance
        self.price = Gauge("market_price", "Latest close from yfinance.", ["symbol", "asset_type"], registry=self.registry)
        self.prev_close = Gauge("market_prev_close", "Previous daily close from yfinance.", ["symbol", "asset_type"], registry=self.registry)
        self.change_pct = Gauge("market_price_change_pct", "Percent change vs previous close.", ["symbol", "asset_type"], registry=self.registry)
        self.last_update = Gauge("market_last_update_timestamp_seconds", "Unix time of last successful yfinance poll.", ["symbol", "asset_type"], registry=self.registry)
        # Polymarket US gateway
        self.pm_price = Gauge("polymarket_us_price", "YES price (0-1) from /bbo currentPx.", _LABELS_PM, registry=self.registry)
        self.pm_no_price = Gauge("polymarket_us_no_price", "Implied NO price: 1 - YES.", _LABELS_PM, registry=self.registry)
        self.pm_last_trade = Gauge("polymarket_us_last_trade_px", "Last trade price from /bbo.", _LABELS_PM, registry=self.registry)
        self.pm_bid = Gauge("polymarket_us_best_bid", "Best bid from /bbo (series absent when no bids).", _LABELS_PM, registry=self.registry)
        self.pm_ask = Gauge("polymarket_us_best_ask", "Best ask from /bbo.", _LABELS_PM, registry=self.registry)
        self.pm_spread = Gauge("polymarket_us_spread", "Best ask minus best bid.", _LABELS_PM, registry=self.registry)
        self.pm_mid = Gauge("polymarket_us_mid_price", "(Best bid + best ask) / 2.", _LABELS_PM, registry=self.registry)
        self.pm_open_interest = Gauge("polymarket_us_open_interest", "Open interest (shares) from /bbo.", _LABELS_PM, registry=self.registry)
        self.pm_shares_traded = Gauge("polymarket_us_shares_traded", "Shares traded from /bbo.", _LABELS_PM, registry=self.registry)
        self.pm_bid_depth = Gauge("polymarket_us_bid_depth", "Bid depth from /bbo.", _LABELS_PM, registry=self.registry)
        self.pm_ask_depth = Gauge("polymarket_us_ask_depth", "Ask depth from /bbo.", _LABELS_PM, registry=self.registry)
        self.pm_last_update = Gauge("polymarket_us_last_update_timestamp_seconds", "Unix time of last successful BBO poll.", _LABELS_PM, registry=self.registry)
        self.pm_poll_total = Counter("polymarket_us_bbo_requests_total", "BBO requests by result.", ["result"], registry=self.registry)
        self.pm_poll_duration = Histogram("polymarket_us_bbo_poll_duration_seconds", "Duration of one full BBO sweep.", registry=self.registry)
        self.pm_markets_discovered = Gauge("polymarket_us_markets_discovered", "Markets currently in the discovered set.", ["category", "commodity"], registry=self.registry)
        # health
        self.source_up = Gauge("exporter_source_up", "1 if the source polled successfully on its last attempt.", ["source"], registry=self.registry)
        self.source_last_success = Gauge("exporter_source_last_success_timestamp_seconds", "Unix time of last successful poll.", ["source"], registry=self.registry)
        self._lock = threading.Lock()
        self._seen: dict[str, set[tuple]] = {}
        self.snapshot: dict = {"yfinance": {}, "polymarket": {}, "errors": {}}

    def _prune(self, gauge, key: str, current: set[tuple]) -> None:
        with self._lock:
            for stale in self._seen.get(key, set()) - current:
                with suppress(KeyError):
                    gauge.remove(*stale)
            self._seen[key] = set(current)

    def set_yfinance(self, symbol: str, asset_type: str, price: float, prev_close: float | None) -> None:
        now = time.time()
        labels = (symbol, asset_type)
        self.price.labels(*labels).set(price)
        self.last_update.labels(*labels).set(now)
        if prev_close:
            self.prev_close.labels(*labels).set(prev_close)
            self.change_pct.labels(*labels).set((price - prev_close) / prev_close * 100)
        with self._lock:
            self.snapshot["yfinance"][symbol] = {"price": price, "prev_close": prev_close, "asset_type": asset_type, "updated_at": now}

    def prune_yfinance(self, live: dict[str, str]) -> None:  # symbol -> asset_type
        self._prune(self.price, "market_price", set(live.items()))
        self._prune(self.prev_close, "market_prev_close", set(live.items()))
        self._prune(self.change_pct, "market_change_pct", set(live.items()))
        self._prune(self.last_update, "market_last_update", set(live.items()))

    def set_polymarket(self, labels: dict, data: dict) -> None:
        key = tuple(labels[k] for k in _LABELS_PM)
        now = time.time()
        if data.get("current_px") is not None:
            self.pm_price.labels(*key).set(data["current_px"])
            self.pm_no_price.labels(*key).set(1.0 - data["current_px"])
        if data.get("last_trade_px") is not None:
            self.pm_last_trade.labels(*key).set(data["last_trade_px"])
        if data.get("best_bid") is not None:
            self.pm_bid.labels(*key).set(data["best_bid"])
        if data.get("best_ask") is not None:
            self.pm_ask.labels(*key).set(data["best_ask"])
        if data.get("best_bid") is not None and data.get("best_ask") is not None:
            self.pm_spread.labels(*key).set(data["best_ask"] - data["best_bid"])
            self.pm_mid.labels(*key).set((data["best_bid"] + data["best_ask"]) / 2)
        for gauge, field in ((self.pm_open_interest, "open_interest"), (self.pm_shares_traded, "shares_traded"),
                             (self.pm_bid_depth, "bid_depth"), (self.pm_ask_depth, "ask_depth")):
            if data.get(field) is not None:
                gauge.labels(*key).set(data[field])
        self.pm_last_update.labels(*key).set(now)
        with self._lock:
            self.snapshot["polymarket"][labels["slug"]] = {**labels, **data, "updated_at": now}

    def prune_polymarket(self, live_keys: set[tuple]) -> None:
        for gauge, key in ((self.pm_price, "pm_price"), (self.pm_no_price, "pm_no_price"),
                           (self.pm_last_trade, "pm_last_trade"), (self.pm_bid, "pm_bid"),
                           (self.pm_ask, "pm_ask"), (self.pm_spread, "pm_spread"),
                           (self.pm_mid, "pm_mid"), (self.pm_open_interest, "pm_open_interest"),
                           (self.pm_shares_traded, "pm_shares_traded"),
                           (self.pm_bid_depth, "pm_bid_depth"), (self.pm_ask_depth, "pm_ask_depth"),
                           (self.pm_last_update, "pm_last_update")):
            self._prune(gauge, key, live_keys)

    def note_success(self, source: str) -> None:
        self.source_up.labels(source=source).set(1)
        self.source_last_success.labels(source=source).set(time.time())

    def note_failure(self, source: str, error: str) -> None:
        self.source_up.labels(source=source).set(0)
        with self._lock:
            self.snapshot["errors"][source] = error
