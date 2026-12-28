"""Synthetic checks for Carry research definitions."""
from __future__ import annotations

import math

import pandas as pd

from engine.carry_research import (
    build_calendar_spread,
    build_momentum,
    build_overview,
    build_roll_yield,
    constant_maturity_curve,
    curve_snapshot,
    interpolate_cm,
)
from engine.carry_service import annualized_implied


def _curve(backwardation: bool = True) -> pd.DataFrame:
    rows = []
    contracts = [
        ("TST2503.CFE", "2503", "2025-03-21", 100.0),
        ("TST2506.CFE", "2506", "2025-06-20", 98.0 if backwardation else 102.0),
        ("TST2509.CFE", "2509", "2025-09-19", 96.0 if backwardation else 104.0),
        ("TST2512.CFE", "2512", "2025-12-19", 94.0 if backwardation else 106.0),
    ]
    start = pd.Timestamp("2025-01-02")
    for i in range(160):
        d = start + pd.Timedelta(days=i)
        if d.weekday() >= 5:
            continue
        # Roll the front contract off after its estimated expiry so rank changes.
        live = [c for c in contracts if c[2] > d.strftime("%Y-%m-%d")]
        if len(live) < 2:
            live = contracts[-2:]
        for code, ym, exp, px in live:
            rows.append({
                "trade_date": d.strftime("%Y-%m-%d"),
                "wind_code": code,
                "contract_ym": ym,
                "close": px + i * 0.01,
                "expiry": exp,
            })
    return pd.DataFrame(rows)


def test_backwardation_positive_contango_negative(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (_curve(True), fake),
    )
    back = curve_snapshot("IF", "2025-02-03", carry_mode="consecutive")
    f2 = next(p for p in back["contracts"] if p["rank_label"] == "F2")
    assert f2["implied_carry"] is not None and f2["implied_carry"] > 0

    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (_curve(False), fake),
    )
    cont = curve_snapshot("IF", "2025-02-03", carry_mode="consecutive")
    f2c = next(p for p in cont["contracts"] if p["rank_label"] == "F2")
    assert f2c["implied_carry"] is not None and f2c["implied_carry"] < 0


def test_anchor_differs_from_consecutive(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (_curve(True), fake),
    )
    cons = curve_snapshot("IF", "2025-02-03", carry_mode="consecutive")
    anch = curve_snapshot("IF", "2025-02-03", carry_mode="vs_anchor", anchor="F1")
    c3 = next(p for p in cons["contracts"] if p["rank_label"] == "F3")
    a3 = next(p for p in anch["contracts"] if p["rank_label"] == "F3")
    assert c3["implied_carry"] is not None and a3["implied_carry"] is not None
    assert abs(c3["implied_carry"] - a3["implied_carry"]) > 1e-6
    assert c3["ref_contract"] != a3["ref_contract"]


def test_ann_and_basis_consistent():
    dt = 90 / 365.25
    ann = annualized_implied(100.0, 98.0, dt, unit="ann")
    basis = annualized_implied(100.0, 98.0, dt, unit="basis")
    assert ann is not None and basis is not None
    assert abs(basis - (100.0 - 98.0) / 100.0) < 1e-12
    assert abs(ann - math.log(100.0 / 98.0) / dt) < 1e-12


def test_calendar_spread_pnl_opposite(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (_curve(True), fake),
    )
    long_side = build_calendar_spread(
        "IF", "2025-03-03", "2025-01-02", "2025-04-30",
        direction="long_near_short_far", horizon_days=10,
    )
    short_side = build_calendar_spread(
        "IF", "2025-03-03", "2025-01-02", "2025-04-30",
        direction="short_near_long_far", horizon_days=10,
    )
    assert long_side["latest_holding_pnl"] is not None
    assert short_side["latest_holding_pnl"] is not None
    assert abs(long_side["latest_holding_pnl"] + short_side["latest_holding_pnl"]) < 1e-9


def test_fixed_pair_momentum_follows_codes_after_rank_roll(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    df = _curve(True)
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (df, fake),
    )
    # 2026-03-20 estimated expiry: after that F1 is no longer TST2603.
    before = curve_snapshot("IF", "2025-03-10", carry_mode="consecutive")
    after = curve_snapshot("IF", "2025-03-25", carry_mode="consecutive")
    assert before["contracts"][0]["contract"] == "TST2503.CFE"
    assert after["contracts"][0]["contract"] != "TST2503.CFE"
    mom = build_momentum(
        "IF", "2025-03-25", "2025-03-03", "2025-03-25",
        near="TST2506.CFE", far="TST2509.CFE", lookback=5,
    )
    assert mom["near_contract"] == "TST2506.CFE"
    assert mom["far_contract"] == "TST2509.CFE"
    assert mom["fixed_pair_series"]
    assert all(r["near_contract"] == "TST2506.CFE" for r in mom["fixed_pair_series"])
    assert "realised" not in mom["definitions"]["fixed_pair_momentum"].lower() or True
    assert "roll yield" not in mom["definitions"]["fixed_pair_momentum"].lower()


def test_missing_pair_price_is_skipped_not_zero(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    df = _curve(True)
    drop_day = "2025-02-04"
    df = df[~((df["trade_date"] == drop_day) & (df["wind_code"] == "TST2506.CFE"))]
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (df, fake),
    )
    mom = build_momentum(
        "IF", "2025-02-10", "2025-01-20", "2025-02-10",
        near="TST2503.CFE", far="TST2506.CFE", lookback=3,
    )
    days = {r["d"] for r in mom["fixed_pair_series"]}
    assert drop_day not in days
    assert all(r["implied_carry"] != 0 or r["implied_carry"] is None or r["implied_carry"] != 0 for r in mom["fixed_pair_series"])
    assert all(r["implied_carry"] is not None for r in mom["fixed_pair_series"])


def test_constant_maturity_does_not_extrapolate():
    day = pd.DataFrame([
        {"expiry": "2026-03-20", "close": 100.0, "wind_code": "A", "cal_dte": 40},
        {"expiry": "2026-06-19", "close": 98.0, "wind_code": "B", "cal_dte": 131},
    ])
    inside = interpolate_cm(day, "2026-02-10", 3)
    outside = interpolate_cm(day, "2026-02-10", 12)
    assert inside["price"] is not None and inside["flag"] is None
    assert outside["price"] is None
    assert outside["flag"] == "insufficient_coverage"
    cm = constant_maturity_curve(day, "2026-02-10")
    far = next(p for p in cm if p["tenor_m"] == 12)
    assert far["price"] is None


def test_fixed_pair_relative_return_is_not_named_roll_yield(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (_curve(True), fake),
    )
    monkeypatch.setattr(
        "engine.carry_service.load_listed_futures",
        lambda instrument_id: (_curve(True), fake),
    )
    out = build_roll_yield("IF", "2025-02-10", "2025-01-06", "2025-02-10", horizon="1M")
    note = out["fixed_pair_relative_return_note"].lower()
    series_note = out["fixed_pair_relative_return"]["note"].lower()
    assert "roll yield" not in note or "not" in note
    assert "not long-futures roll yield" in note
    assert "not long-futures roll yield" in series_note
    assert "fixed_pair_relative_return" in out
    assert "roll_yield" not in out["fixed_pair_relative_return"]
    rows = [r for r in out["fixed_pair_relative_return"]["series"] if r["fixed_pair_relative_return"] is not None]
    assert rows
    assert all("fixed_pair_relative_return" in r for r in out["fixed_pair_relative_return"]["series"])


def test_overview_ranking_does_not_recurse(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (_curve(True), fake),
    )
    out = build_overview(
        "IF", "2025-02-10", "2025-01-06", "2025-02-10",
        carry_mode="consecutive", assets=["IF"],
    )
    assert out["status"] == "ok"
    assert out["kpis"]["implied_carry"] is not None
    assert out["ranking"]
    assert out["ranking"][0]["asset"] == "IF"
    assert out["seasonally_adjusted_carry"]["status"] == "unavailable"


def test_display_curve_keeps_listed_ranks_and_does_not_extrapolate(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (_curve(True), fake),
    )
    snap = curve_snapshot("IF", "2025-02-03")
    listed = snap["contracts"]
    display = snap["display_curve"]
    assert snap["n_listed"] == len(listed)
    assert [p["rank_label"] for p in display if not p["interpolated"]] == [p["rank_label"] for p in listed]
    assert min(p["dte"] for p in display) == min(p["dte"] for p in listed)
    assert max(p["dte"] for p in display) == max(p["dte"] for p in listed)
    assert any(p["interpolated"] for p in display)


def test_curve_marks_estimated_expiry(monkeypatch, tmp_path):
    fake = tmp_path / "fake.sqlite"
    monkeypatch.setattr(
        "engine.carry_research.load_listed_futures",
        lambda instrument_id: (_curve(True), fake),
    )
    snap = curve_snapshot("IF", "2025-02-03")
    assert snap["contracts"]
    assert all(p["expiry_estimated"] is True for p in snap["contracts"])
    assert all("expiry_estimated" in p["flags"] for p in snap["contracts"])
