"""Cached ledger rows must not keep open-day F for Dollar Δ."""
from __future__ import annotations

from api.v1.qis_results_store import repair_stale_option_forwards


def test_repair_stale_option_forwards_uses_same_day_option_iv():
    rows = [
        {
            "trade_date": "2020-01-17",
            "ticker": "IO2002-C-4000.CFE",
            "asset_type": "OPTION",
            "expiry": "2020-02-21",
            "eod_hedge_pt_delta": -100.0,
            "eod_delta": -100.0 * 3999.7,  # stale open-day F
            "forward": 3999.7,
        },
        {
            "trade_date": "2020-01-17",
            "ticker": "IF2002.CFE",
            "asset_type": "FUTURE",
            "expiry": None,
            "eod_hedge_pt_delta": 100.0,
            "eod_delta": 100.0 * 4172.6,
            "forward": 4172.6,
            "close_price": 4172.6,
        },
    ]
    out = repair_stale_option_forwards(rows)
    opt = next(r for r in out if r["asset_type"] == "OPTION")
    assert float(opt["forward"]) == 4172.6
    assert float(opt["eod_delta"]) == -100.0 * 4172.6
    fut = next(r for r in out if r["asset_type"] == "FUTURE")
    assert float(fut["forward"]) == 4172.6
