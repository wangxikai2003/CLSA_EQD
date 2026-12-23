"""Cached ledger rows must not keep open-day F for Dollar Δ."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from api.v1 import qis_results_store as qrs


def test_repair_stale_option_forwards_uses_same_day_option_iv(tmp_path: Path, monkeypatch):
    db = tmp_path / "cffex_vol.sqlite"
    con = sqlite3.connect(str(db))
    con.execute(
        """
        CREATE TABLE option_iv (
          product TEXT, trade_date TEXT, wind_code TEXT, expiry TEXT,
          forward REAL, mid_price REAL, iv REAL, strike REAL, cp TEXT, ttm REAL, r REAL
        )
        """
    )
    con.execute(
        "INSERT INTO option_iv VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            "IO",
            "2020-01-17",
            "IO2002-C-4000.CFE",
            "2020-02-21",
            4172.6,
            191.4,
            0.12,
            4000.0,
            "C",
            0.1,
            0.02,
        ),
    )
    con.commit()
    con.close()

    monkeypatch.setattr(qrs, "_vol_db_for_product", lambda product: db if product == "IO" else None)

    rows = [
        {
            "trade_date": "2020-01-17",
            "ticker": "IO2002-C-4000.CFE",
            "asset_type": "OPTION",
            "expiry": "2020-02-21",
            "eod_hedge_pt_delta": -100.0,
            "eod_delta": -100.0 * 3999.7,  # stale open-day F
            "eod_gamma": -1.0e6,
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
    out = qrs.repair_stale_option_forwards(rows)
    opt = next(r for r in out if r["asset_type"] == "OPTION")
    assert float(opt["forward"]) == 4172.6
    assert float(opt["eod_delta"]) == -100.0 * 4172.6
    assert float(opt["eod_gamma"]) == pytest.approx(-1.0e6 * (4172.6 / 3999.7) ** 2)
    fut = next(r for r in out if r["asset_type"] == "FUTURE")
    assert float(fut["forward"]) == 4172.6


def test_repair_noop_when_vol_db_missing(monkeypatch):
    monkeypatch.setattr(qrs, "_vol_db_for_product", lambda product: None)
    rows = [
        {
            "trade_date": "2020-01-17",
            "ticker": "IO2002-C-4000.CFE",
            "asset_type": "OPTION",
            "expiry": "2020-02-21",
            "eod_hedge_pt_delta": -100.0,
            "eod_delta": -399970.0,
            "forward": 3999.7,
        }
    ]
    out = qrs.repair_stale_option_forwards(rows)
    assert float(out[0]["forward"]) == 3999.7
