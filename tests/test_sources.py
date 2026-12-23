import pandas as pd
import pytest

from market_metrics.config import Config, PolymarketConfig, load_config
from market_metrics.sources import _close_series, classify, parse_bbo, parse_listing


def test_parse_bbo_handles_null_bid():
    out = parse_bbo({"marketData": {
        "currentPx": {"value": "0.13"}, "lastTradePx": {"value": "0.13"},
        "bestBid": None, "bestAsk": {"value": "0.14"},
        "openInterest": "100.5", "sharesTraded": "10", "bidDepth": 0, "askDepth": 5}})
    assert out["current_px"] == 0.13 and out["best_bid"] is None and out["best_ask"] == 0.14


def test_classify_hub_only():
    cfg = Config()  # default hub_assets + include_ladders
    cases = {
        "cpc-btc-updown-1h-2026-12-23-1300z": "btc",
        "cpceth-eth-updown-15m-2026-12-23-1315z": "eth",
        "cpausp-gold-updown-1d-2026-12-22-2315z": "gold",
        "cpagsp-silver-updown-15m-2026-12-23-1315z": "silver",
        "cpc-btc-150k-12-31-2026": "btc",                       # ladder
        "cpc-btc-hitprice-high-yr-12-31-2026-200k": "btc",       # ladder
        "cpc-btc-above-yr-12-31-2026": "btc",                   # ladder
    }
    for slug, asset in cases.items():
        got = classify({"slug": slug, "category": "crypto"}, cfg)
        assert got is not None and got["commodity"] == asset, slug
    # not in the hub: strike ladders, gas/beef/eggs, other categories
    for slug in ("cpceth-eth-above-day-2026-12-23-1260", "aaagaspc-usgas-week-2026-12-21-gt3pt22",
                 "gbapc-usbeef-hi-yr-2026-12-31-gte7pt00", "cpc-btc-100k-12-31-2026",
                 "aachc-ufc-lightw-2026-12-31-champ-jusgae", "cpc-xyz-updown-5m-2026-12-23-1320z"):
        assert classify({"slug": slug, "category": "crypto"}, cfg) is None, slug
    # ladders can be disabled
    no_ladder = Config(polymarket=PolymarketConfig(include_ladders=False))
    assert classify({"slug": "cpc-btc-150k-12-31-2026", "category": "crypto"}, no_ladder) is None


def test_parse_listing_quotes():
    out = parse_listing({"outcomePrices": '["0.0100", "0.9900"]',
                        "bestBidQuote": {"value": "0.0100"}, "bestAskQuote": {"value": "0.0200"}})
    assert out["current_px"] == 0.01 and out["best_bid"] == 0.01 and out["best_ask"] == 0.02
    assert out["source"] == "listing" and out["open_interest"] is None


def test_close_series_multi_and_single():
    idx = pd.to_datetime(["2026-12-18", "2026-12-19"])
    multi = pd.DataFrame({("Close", "AAPL"): [1.0, 2.0], ("Close", "MSFT"): [3.0, 4.0]}, index=idx)
    assert _close_series(multi, "MSFT").tolist() == [3.0, 4.0]
    assert _close_series(pd.DataFrame({"Close": [5.0, 6.0]}, index=idx), "AAPL").tolist() == [5.0, 6.0]


def test_load_config(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[yfinance]\nsymbols = [{symbol="AAPL", asset_type="equity"}]\n')
    cfg = load_config(p)
    assert cfg.yfinance.symbols[0].symbol == "AAPL"
    assert cfg.polymarket.page_size == 500
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "missing.toml")
