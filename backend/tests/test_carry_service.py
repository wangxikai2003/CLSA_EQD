"""Unit tests for carry_service — GS-aligned implied / realised / spread."""
from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import pytest

from engine.carry_service import (
    CARRY_INSTRUMENTS,
    _is_listed_row,
    annualized_implied,
    attach_realised_and_spread,
    build_curve,
    realised_for_pair,
    resolve_instrument_db,
    universe_payload,
    _day_curve,
    _implied_on_day,
    _build_price_maps,
)


def _synth_curve_df() -> pd.DataFrame:
    """Three listed contracts over enough dates for 1M realised."""
    rows = []
    # Contracts: A=2603, B=2606, C=2609 with third-Friday-like expiries
    contracts = [
        ("TST2603.CFE", "2603", "2026-03-20"),
        ("TST2606.CFE", "2606", "2026-06-19"),
        ("TST2609.CFE", "2609", "2026-09-18"),
    ]
    # Contango-ish: F1 < F2 < F3 → negative ln(Fref/Ftgt) for consecutive when Fref<Ftgt... 
    # Use backwardation: F1 > F2 > F3 so IC > 0
    base = {
        "TST2603.CFE": 100.0,
        "TST2606.CFE": 98.0,
        "TST2609.CFE": 96.0,
    }
    start = pd.Timestamp("2025-06-02")
    for i in range(80):
        d = (start + pd.Timedelta(days=i)).strftime("%Y-%m-%d")
        # skip weekends
        if pd.Timestamp(d).weekday() >= 5:
            continue
        for code, ym, exp in contracts:
            # mild roll: all drift up slightly; keep relative gaps
            px = base[code] + i * 0.01
            rows.append(
                {
                    "trade_date": d,
                    "wind_code": code,
                    "contract_ym": ym,
                    "close": px,
                    "expiry": exp,
                }
            )
    return pd.DataFrame(rows)


def test_annualized_implied_backwardation():
    dt = 90 / 365.25
    ic = annualized_implied(100.0, 98.0, dt)
    assert ic is not None and ic > 0
    assert abs(ic - math.log(100 / 98) / dt) < 1e-12


def test_annualized_implied_delta_t_guard():
    assert annualized_implied(100.0, 99.0, 0.0) is None
    assert annualized_implied(100.0, 99.0, 1e-6) is None


def test_listed_filter_rejects_continuous():
    assert _is_listed_row("ESc1", "2503") is False
    assert _is_listed_row("GCv1", "2503") is False
    assert _is_listed_row("SCc1.INE", "2503") is False
    assert _is_listed_row("SC2601.INE", "2601") is True
    assert _is_listed_row("IF2503.CFE", "2503") is True
    assert _is_listed_row("IF2503.CFE", "") is False
    assert _is_listed_row("CLF27", "2701") is True
    assert _is_listed_row("ESZ26", "2612") is True
    assert _is_listed_row("CLcvoi2", "2712") is False
    assert _is_listed_row("CLcm1", "2703") is False
    assert _is_listed_row("GCcvoi3", "2703") is False


def test_consecutive_f1_is_anchor_na():
    df = _synth_curve_df()
    as_of = sorted(df["trade_date"].unique())[10]
    day = _day_curve(df, as_of)
    pts = _implied_on_day(day, carry_mode="consecutive", anchor="F1", min_dte=5, unit="ann")
    assert pts, "expected curve points"
    f1 = pts[0]
    assert "anchor" in f1["flags"]
    assert f1["implied_carry"] is None
    # F2+ should have consecutive IC vs previous
    assert any(p["implied_carry"] is not None for p in pts[1:])


def test_consecutive_single_day_implied_realised_spread(monkeypatch, tmp_path):
    df = _synth_curve_df()
    fake_db = tmp_path / "fake.sqlite"

    def _fake_load(instrument_id: str):
        return df.copy(), fake_db

    monkeypatch.setattr("engine.carry_service.load_listed_futures", _fake_load)
    # Pick a date with full 1M forward window
    dates = sorted(df["trade_date"].unique())
    as_of = dates[5]
    out = build_curve(
        "IF",
        as_of,
        carry_mode="consecutive",
        horizon="1M",
        unit="ann",
        spread_sign="realised_minus_implied",
        momentum_lookback=5,
    )
    assert out["status"] == "ok"
    assert out["carry_mode"] == "consecutive"
    pts = out["points"]
    assert pts[0]["implied_carry"] is None
    assert "anchor" in pts[0]["flags"]

    non_anchor = [p for p in pts if p.get("implied_carry") is not None]
    assert non_anchor, "expected consecutive IC on deferred ranks"
    for p in non_anchor:
        assert p["F_ref"] is not None
        assert p["delta_t"] is not None and p["delta_t"] > 0
        assert p["ref_contract"] is not None
        # realised may be incomplete near tail; when present, spread aligns
        if p.get("realised_carry") is not None and not p.get("incomplete_forward"):
            assert p["spread"] is not None
            assert abs(p["spread"] - (p["realised_carry"] - p["implied_carry"])) < 1e-9


def test_realised_never_swaps_contract_codes():
    df = _synth_curve_df()
    dates, by = _build_price_maps(df)
    entry = dates[5]
    ref, tgt = "TST2603.CFE", "TST2606.CFE"
    # Corrupt a mid date by removing tgt only — must not pick another code
    mid = dates[20]
    by[mid].pop(tgt, None)
    rc, incomplete, exit_d = realised_for_pair(
        dates, by, entry, ref, tgt,
        horizon="1M",
        ref_expiry="2026-03-20",
        tgt_expiry="2026-06-19",
    )
    # Should still find some exit before/after mid if other dates have both
    if exit_d:
        assert ref in by[exit_d] and tgt in by[exit_d]


def test_pending_instruments_in_universe():
    uni = universe_payload()
    by_id = {i["id"]: i for i in uni["instruments"]}
    assert by_id["IC"]["status"] == "pending"
    assert by_id["HSI"]["status"] == "pending"
    assert by_id["NQ"]["status"] == "pending"
    assert by_id["HG"]["status"] == "pending"


def test_au_priority_prefers_vol_extract():
    spec = CARRY_INSTRUMENTS["AU"]
    assert spec.db_priority[0] == "commodity_vol_au.sqlite"
    assert "commodity_fut.sqlite" in spec.db_priority
    assert spec.db_priority.index("commodity_vol_au.sqlite") < spec.db_priority.index(
        "commodity_fut.sqlite"
    )


def test_maturity_gap_duplicate_expiry():
    # Two rows same expiry → day curve dedupes; consecutive still well-defined
    rows = []
    for code, ym, exp, px in [
        ("A.CFE", "2603", "2026-03-20", 100),
        ("B.CFE", "2603", "2026-03-20", 101),  # duplicate expiry
        ("C.CFE", "2606", "2026-06-19", 98),
    ]:
        rows.append(
            {
                "trade_date": "2025-07-01",
                "wind_code": code,
                "contract_ym": ym,
                "close": px,
                "expiry": exp,
            }
        )
    df = pd.DataFrame(rows)
    day = _day_curve(df, "2025-07-01")
    assert len(day) == 2  # deduped
    pts = _implied_on_day(day, carry_mode="consecutive", anchor="F1", min_dte=0, unit="ann")
    assert pts[0]["implied_carry"] is None
    assert pts[1]["implied_carry"] is not None


def test_consecutive_mid_sample_has_complete_realised(monkeypatch, tmp_path):
    """Mid-sample as_of should produce realised + spread without incomplete_forward."""
    df = _synth_curve_df()
    fake_db = tmp_path / "fake.sqlite"

    def _fake_load(instrument_id: str):
        return df.copy(), fake_db

    monkeypatch.setattr("engine.carry_service.load_listed_futures", _fake_load)
    dates = sorted(df["trade_date"].unique())
    # leave >= 40 calendar days of forward tape
    as_of = dates[len(dates) // 3]
    out = build_curve(
        "IF",
        as_of,
        carry_mode="consecutive",
        horizon="1M",
        unit="ann",
        spread_sign="realised_minus_implied",
        momentum_lookback=5,
    )
    pts = [p for p in out["points"] if p.get("implied_carry") is not None]
    assert pts
    complete = [p for p in pts if p.get("realised_carry") is not None and not p.get("incomplete_forward")]
    assert complete, f"expected complete realised window at {as_of}"
    for p in complete:
        assert p["spread"] is not None
        assert abs(p["spread"] - (p["realised_carry"] - p["implied_carry"])) < 1e-9


def test_tail_as_of_flags_incomplete_forward(monkeypatch, tmp_path):
    df = _synth_curve_df()
    fake_db = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_service.load_listed_futures",
        lambda instrument_id: (df.copy(), fake_db),
    )
    dates = sorted(df["trade_date"].unique())
    as_of = dates[-3]  # near end — 1M window cannot complete
    out = build_curve("IF", as_of, carry_mode="consecutive", horizon="1M")
    flagged = [
        p for p in out["points"]
        if p.get("implied_carry") is not None and p.get("incomplete_forward")
    ]
    assert flagged, "tail observations must flag incomplete_forward"


def test_build_panel_aligns_modes(monkeypatch, tmp_path):
    df = _synth_curve_df()
    fake_db = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_service.load_listed_futures",
        lambda instrument_id: (df.copy(), fake_db),
    )
    from engine.carry_service import build_panel
    dates = sorted(df["trade_date"].unique())
    panel = build_panel(
        "IF",
        dates[5],
        dates[40],
        carry_mode="vs_anchor",
        horizon="1M",
        tenor_focus="F2",
        max_dates=50,
    )
    assert panel["status"] == "ok"
    assert panel["implied_panel"]
    assert panel["realised_panel"]
    assert panel["spread_series"]
    assert "avg_implied" in panel["kpis"]
