"""Market catalog routing and rolling-moment histograms."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from engine.market_catalog import CATALOG, get_spec, list_products
from engine.market_moments import moments_payload, rolling_moments
from engine.rv_iv_predict import PRODUCT_META


def test_catalog_covers_cn_hk_us_shfe_overseas():
    ids = {p["id"] for p in CATALOG}
    for need in ("HO", "IO", "MO", "HSI", "ES", "AAPL", "AU", "CU", "SC", "GC", "CL"):
        assert need in ids
    assert get_spec("700.HK")["group"] == "hk_equity"
    assert get_spec("GC")["group"] == "overseas_cmdty"


def test_rviv_meta_includes_new_markets():
    assert "IO" in PRODUCT_META
    assert "AU" in PRODUCT_META
    assert "ES" in PRODUCT_META
    assert "HSI" in PRODUCT_META


def test_rolling_moments_shapes():
    rng = np.random.default_rng(3)
    px = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 400))), index=pd.bdate_range("2020-01-02", periods=400))
    mom = rolling_moments(px, 21)
    assert list(mom.columns) == ["m1", "m2", "m3", "m4"]
    assert len(mom) > 50
    assert float(mom["m2"].iloc[-1]) > 0


def test_moments_payload_synthetic(monkeypatch):
    rng = np.random.default_rng(4)
    px = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))), index=pd.bdate_range("2021-01-04", periods=300))

    def fake_caps(pid):
        return {"moments": True}

    def fake_px(pid, source="auto"):
        return px, "synthetic"

    monkeypatch.setattr("engine.market_moments.capabilities", fake_caps)
    monkeypatch.setattr("engine.market_moments.load_close_series", fake_px)
    out = moments_payload(["IO", "HSI"], window=21)
    assert out["window"] == 21
    assert {s["id"] for s in out["series"]} == {"IO", "HSI"}
    assert out["series"][0]["hist"]["m2"]
    assert "m4" in out["series"][0]["current"]
    st = out["series"][0]["stats"]["m2"]
    assert st["n"] > 10
    assert st["median"] is not None
    assert st["current_pct"] is not None


def test_long_windows_are_supported():
    from engine.market_moments import WINDOWS, WINDOW_LABELS

    assert 252 in WINDOWS and 504 in WINDOWS and 756 in WINDOWS
    assert WINDOW_LABELS[126] == "半年"
    assert WINDOW_LABELS[756] == "3年"


@pytest.mark.skipif(not (ROOT / "data" / "cffex_vol.sqlite").exists(), reason="local db")
def test_list_products_marks_io_available():
    rows = {p["id"]: p for p in list_products()}
    assert rows["IO"]["available"] is True
    assert rows["IO"]["caps"]["tquote"] is True
