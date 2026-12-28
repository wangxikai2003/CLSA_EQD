"""Commodity front-month closes feed Market Data realized correlation."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import pytest


def _write_fut(path: Path, rows: list[tuple]) -> None:
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE futures_eod (product TEXT, trade_date TEXT, wind_code TEXT, contract_ym TEXT, close REAL)"
    )
    con.executemany("INSERT INTO futures_eod VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_front_roll_does_not_print_a_price_jump():
    from engine.commodity_corr_prices import front_continuous

    # Front 2601 until January; on 2026-02-02 the book rolls to 2602.
    # A raw front series would jump from 100 to 110. The spliced return stays flat.
    rows = []
    for d, c1, c2 in (
        ("2026-01-28", 100.0, 110.0),
        ("2026-01-29", 100.0, 110.0),
        ("2026-01-30", 100.0, 110.0),
        ("2026-02-02", 101.0, 110.0),
        ("2026-02-03", 102.0, 111.1),
    ):
        rows.append({"trade_date": d, "wind_code": "AU2601.SHF", "contract_ym": "2601", "close": c1})
        rows.append({"trade_date": d, "wind_code": "AU2602.SHF", "contract_ym": "2602", "close": c2})
    series = front_continuous(pd.DataFrame(rows), expiry="delivery")
    assert list(series.index.strftime("%Y-%m-%d")) == [
        "2026-01-28",
        "2026-01-29",
        "2026-01-30",
        "2026-02-02",
        "2026-02-03",
    ]
    # January stays on 2601. February uses 2602's own return: 110 → 110 → 111.1
    assert series.iloc[0] == pytest.approx(100.0)
    assert series.loc["2026-02-02"] == pytest.approx(100.0)
    assert series.loc["2026-02-03"] == pytest.approx(100.0 * 111.1 / 110.0)


def test_prior_month_expiry_rolls_before_delivery_month():
    from engine.commodity_corr_prices import front_continuous

    rows = pd.DataFrame(
        [
            {"trade_date": "2026-01-20", "wind_code": "CLG26", "contract_ym": "2602", "close": 70.0},
            {"trade_date": "2026-01-20", "wind_code": "CLH26", "contract_ym": "2603", "close": 69.0},
            {"trade_date": "2026-02-03", "wind_code": "CLG26", "contract_ym": "2602", "close": 80.0},
            {"trade_date": "2026-02-03", "wind_code": "CLH26", "contract_ym": "2603", "close": 69.5},
        ]
    )
    series = front_continuous(rows, expiry="prior")
    # In February the February contract is already expired, so front is March.
    assert series.loc["2026-01-20"] == pytest.approx(70.0)
    assert series.loc["2026-02-03"] == pytest.approx(70.0 * 69.5 / 69.0)


def test_continuous_codes_are_ignored():
    from engine.commodity_corr_prices import front_continuous

    rows = pd.DataFrame(
        [
            {"trade_date": "2026-03-02", "wind_code": "GCc1", "contract_ym": "2603", "close": 1.0},
            {"trade_date": "2026-03-02", "wind_code": "GCJ26", "contract_ym": "2604", "close": 2000.0},
            {"trade_date": "2026-03-03", "wind_code": "GCJ26", "contract_ym": "2604", "close": 2020.0},
        ]
    )
    series = front_continuous(rows, expiry="delivery")
    assert series.iloc[0] == pytest.approx(2000.0)
    assert series.iloc[-1] == pytest.approx(2020.0)


def test_live_commodity_pairwise_when_futures_db_present():
    from data_paths import commodity_db
    from engine import realized_corr_service as svc
    from engine.commodity_corr_prices import clear_commodity_cache

    db = commodity_db()
    if db is None or not db.exists():
        pytest.skip("commodity futures db missing")
    clear_commodity_cache()
    panel = svc.load_panel(force=True)
    assert "AU" in set(panel["symbol"].astype(str))
    assert "CU" in set(panel["symbol"].astype(str))
    pair = svc.pairwise("AU", "CU", rolling_win=63, lookback_months=12, use_rules=True)
    assert pair["n_obs"] > 40
    assert pair["realized_last"] is not None
    cross = svc.pairwise("AU", "SPX", rolling_win=63, lookback_months=12, use_rules=True)
    assert cross["n_obs"] > 40
    assert cross["realized_last"] is not None
