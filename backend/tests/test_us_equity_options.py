"""US OPRA chain API smoke (local parquet; skip if missing)."""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NDX_META = ROOT / "data" / "us_equity_option_meta_ndx30.parquet"
NDX_EOD = ROOT / "data" / "us_equity_option_eod_ndx30.parquet"

pytestmark = pytest.mark.skipif(
    not (NDX_META.exists() and NDX_EOD.exists()),
    reason="local OPRA ndx30 parquet not present",
)


def test_list_underlyings_and_chain():
    from engine.us_equity_option_service import list_dates, list_underlyings, load_chain

    rows = list_underlyings("ndx30")
    assert len(rows) == 30
    assert rows[0]["product"]
    dates = list_dates("AAPL")
    assert len(dates) > 100
    chain = load_chain("AAPL", dates[-1], limit=50)
    assert chain["underlying"] == "AAPL.O"
    assert chain["n_quotes"] > 0
    assert chain["quotes"][0]["cp"] in ("C", "P")


def test_router_import():
    from api.v1.us_equity_options import router

    paths = {getattr(r, "path", None) for r in router.routes}
    assert "/universes" in paths or any(p and "universes" in p for p in paths)
