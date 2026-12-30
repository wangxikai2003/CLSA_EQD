"""CSI 300 Vol RV: contract rules, leverage, attribution, optional e2e."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

_VOL_DB = ROOT / "data" / "cffex_vol.sqlite"
needs_vol_db = pytest.mark.skipif(
    not (_VOL_DB.exists() and _VOL_DB.stat().st_size > 0),
    reason="data/cffex_vol.sqlite is local-only",
)

from engine.csi300_vol_rv_strategy import (
    OTM4_CALL_DELTAS,
    STRATEGY_ID,
    STRATEGY_ID_OTM4,
    STYLE_PRESETS,
    VOL_RV_UNIVERSES,
    BookState,
    Csi300VolRvEngine,
    HedgeLot,
    LegPos,
    Vintage,
    match_future_to_option_expiry,
    cashflow_metrics_from_legs,
    causal_premium_ref,
    dynamic_leverage,
    futures_expiry_by_code,
    futures_in_roll_window,
    is_vol_rv_strategy_id,
    normalize_book_mode,
    normalize_short_strike_mode,
    normalize_short_structure,
    normalize_tilt,
    normalize_universe,
    short_structure_cps,
    ranked_hedge_futures,
    select_short_expiry,
    trading_days_to_expiry,
    vol_rv_cache_sig,
    vol_rv_cache_strategy_id,
    vol_rv_forced_short_strike_mode,
    vol_rv_leverage_defaults,
)


def test_normalize_tilt_and_presets():
    assert normalize_tilt("balanced") == "balanced"
    assert normalize_tilt("GSVLBRR1") == "balanced"
    assert STYLE_PRESETS["carry"]["lambda_tilt"] < STYLE_PRESETS["balanced"]["lambda_tilt"]
    assert STYLE_PRESETS["balanced"]["lambda_tilt"] < STYLE_PRESETS["defensive"]["lambda_tilt"]
    assert STYLE_PRESETS["balanced"]["book_mode"] == "both"
    assert STYLE_PRESETS["carry"]["book_mode"] == "short_only"
    assert STYLE_PRESETS["defensive"]["book_mode"] == "long_only"
    assert normalize_book_mode(None, "carry") == "short_only"
    assert normalize_book_mode(None, "defensive") == "long_only"
    assert normalize_book_mode("both", "carry") == "both"
    assert normalize_book_mode("near_short") == "short_only"
    assert normalize_short_structure(None) == "strangle"
    assert normalize_short_structure("call_only") == "call"
    assert short_structure_cps("call") == ("C",)
    assert short_structure_cps("put") == ("P",)
    assert short_structure_cps("strangle") == ("C", "P")
    assert normalize_short_strike_mode(None) == "atm"
    assert normalize_short_strike_mode("OTM4") == "otm4"
    assert normalize_short_strike_mode("v2") == "otm4"
    assert OTM4_CALL_DELTAS == (0.20, 0.25, 0.30, 0.35)


def test_otm4_catalog_strategy_id_helpers():
    assert is_vol_rv_strategy_id(STRATEGY_ID)
    assert is_vol_rv_strategy_id(STRATEGY_ID_OTM4)
    assert not is_vol_rv_strategy_id("qis_basket")
    assert vol_rv_forced_short_strike_mode(STRATEGY_ID) is None
    assert vol_rv_forced_short_strike_mode(STRATEGY_ID_OTM4) == "otm4"
    # Durable cache PK stays on ATM id; sk_* separates books.
    assert vol_rv_cache_strategy_id(STRATEGY_ID_OTM4) == STRATEGY_ID
    assert vol_rv_cache_strategy_id(STRATEGY_ID) == STRATEGY_ID
    assert vol_rv_leverage_defaults("balanced", "atm") == (1.0, 0.5, 2.5)
    assert vol_rv_leverage_defaults("balanced", "otm4") == (0.3, 0.1, 0.4)
    assert vol_rv_leverage_defaults("balanced", None, STRATEGY_ID_OTM4) == (0.3, 0.1, 0.4)
    assert vol_rv_leverage_defaults("carry", "otm4") == (0.5, 0.25, 1.25)


def test_short_expiry_rolls_when_dte_below_5():
    dates = [f"2024-01-{d:02d}" for d in range(2, 32)] + [f"2024-02-{d:02d}" for d in range(1, 29)]
    rows = []
    for exp in ("2024-01-10", "2024-02-21"):
        rows.append(
            {
                "expiry": exp,
                "strike": 4000.0,
                "cp": "C",
                "forward": 4000.0,
                "mid_price": 50.0,
                "iv": 0.2,
                "ttm": 0.1,
                "r": 0.02,
                "wind_code": f"IO_{exp}_C",
            }
        )
    day = pd.DataFrame(rows)
    today = "2024-01-08"
    assert trading_days_to_expiry(dates, today, "2024-01-10") < 5
    assert select_short_expiry(day, today, dates, min_dte=5) == "2024-02-21"
    assert select_short_expiry(day, "2024-01-02", dates, min_dte=5) == "2024-01-10"


def test_premium_ref_no_lookahead():
    hist = [0.01, 0.02, 0.03, 0.04]
    ref = causal_premium_ref(hist, window=3, fallback=0.02)
    assert ref == pytest.approx(float(np.median([0.02, 0.03, 0.04])))
    assert causal_premium_ref([], fallback=0.025) == pytest.approx(0.025)


def test_dynamic_leverage_iv_and_clip():
    hi = dynamic_leverage(0.01, 0.02, lambda_tilt=1.0, l_min=0.5, l_max=2.5)
    assert hi == pytest.approx(2.0)
    lo = dynamic_leverage(0.08, 0.02, lambda_tilt=1.0, l_min=0.5, l_max=2.5)
    assert lo == pytest.approx(0.5)
    c = dynamic_leverage(0.02, 0.02, **{k: STYLE_PRESETS["carry"][k] for k in ("lambda_tilt", "l_min", "l_max")})
    d = dynamic_leverage(0.02, 0.02, **{k: STYLE_PRESETS["defensive"][k] for k in ("lambda_tilt", "l_min", "l_max")})
    assert c < d


def test_cache_sig_stable():
    a = vol_rv_cache_sig("balanced", 0.15, 0.05, "eod_close", universe="300")
    b = vol_rv_cache_sig("balanced", 0.15, 0.05, "eod_close", universe="300")
    assert (
        a == b
        and "tilt_balanced|" in a
        and "bm_both|" in a
        and "ss_strangle|" in a
        and "sk_atm|" in a
        and a.startswith("u300|")
        and "|tc1|" in a
        and "|tm1|" in a
        and "|dd1|" in a
        and "|ab1|" in a
    )
    assert vol_rv_cache_sig(
        "balanced", 0.15, 0.05, "eod_close", universe="300", ablation=False
    ) != a
    assert "ab0|" in vol_rv_cache_sig(
        "balanced", 0.15, 0.05, "eod_close", universe="300", ablation=False
    )
    fee = vol_rv_cache_sig(
        "balanced",
        0.15,
        0.05,
        "eod_close",
        universe="300",
        option_fee_pct=0.0001,
    )
    assert fee != a
    assert vol_rv_cache_sig("balanced", 0.15, 0.05, "eod_close", universe="AU").startswith("uAU|")
    carry = vol_rv_cache_sig("carry", 0.15, 0.05, "eod_close", universe="300")
    assert "bm_short_only|" in carry
    defensive = vol_rv_cache_sig("defensive", 0.15, 0.05, "eod_close", universe="300")
    assert "bm_long_only|" in defensive
    override = vol_rv_cache_sig(
        "carry", 0.15, 0.05, "eod_close", universe="300", book_mode="both"
    )
    assert "bm_both|" in override
    assert override != carry
    call_only = vol_rv_cache_sig(
        "carry",
        0.15,
        0.05,
        "eod_close",
        universe="300",
        book_mode="short_only",
        short_structure="call",
    )
    assert "ss_call|" in call_only
    assert call_only != carry
    otm4 = vol_rv_cache_sig(
        "balanced",
        0.15,
        0.05,
        "eod_close",
        universe="300",
        short_strike_mode="otm4",
    )
    assert "sk_otm4|" in otm4
    assert otm4 != a


def test_universe_registry():
    assert set(VOL_RV_UNIVERSES) >= {"300", "50", "1000", "AU", "SC"}
    assert set(VOL_RV_UNIVERSES) >= {
        "CU", "M", "I", "RB", "HC", "J", "JM", "NQ", "TU", "FV", "TY", "LCO",
    }
    assert normalize_universe("ho") == "50"
    assert normalize_universe("gold") == "AU"
    assert normalize_universe("crude") == "SC"
    assert normalize_universe("copper") == "CU"
    assert normalize_universe("brent") == "LCO"
    assert normalize_universe("nasdaq") == "NQ"
    assert VOL_RV_UNIVERSES["AU"]["db"] == "commodity"
    assert VOL_RV_UNIVERSES["SC"]["product"] == "SC"
    assert VOL_RV_UNIVERSES["1000"]["m_fut"] == 200.0
    assert VOL_RV_UNIVERSES["CU"]["m_fut"] == 5.0
    assert VOL_RV_UNIVERSES["NQ"]["m_opt"] == 20.0
    assert VOL_RV_UNIVERSES["LCO"]["fut_root"] == "LCO"
    assert "500" not in VOL_RV_UNIVERSES
    assert "TS" not in VOL_RV_UNIVERSES


def test_october_futures_are_not_continuous():
    from engine.csi300_vol_rv_strategy import _is_continuous_code

    assert _is_continuous_code("GCc1", "GC")
    assert _is_continuous_code("GCv1", "GC")
    assert _is_continuous_code("LCOc1", "LCO")
    assert _is_continuous_code("CLc100", "CL")
    assert _is_continuous_code("LCOcv2", "LCO")
    assert _is_continuous_code("GCcvoi1", "GC")
    assert not _is_continuous_code("GCV24", "GC")
    assert not _is_continuous_code("CLV24", "CL")
    assert not _is_continuous_code("LCOV4", "LCO")
    assert not _is_continuous_code("LCOV0", "LCO")
    assert not _is_continuous_code("GCZ24", "GC")


def test_csvc300c_benchmark_parquet():
    from data_paths import csvc300c_wi

    path = csvc300c_wi()
    assert path is not None and path.exists()
    df = pd.read_parquet(path)
    assert {"trade_date", "close"} <= set(df.columns)
    assert len(df) > 1000
    assert str(df["trade_date"].iloc[0])[:10] == "2019-12-23"
    assert float(df["close"].iloc[0]) == pytest.approx(1000.0)


def test_csvc300c_perf_metrics_pack():
    from data_paths import csvc300c_wi
    from engine.nav_perf_metrics import pack_nav_metrics

    df = pd.read_parquet(csvc300c_wi()).dropna(subset=["trade_date", "close"])
    dates = df["trade_date"].astype(str).str[:10].tolist()
    base = float(df["close"].iloc[0])
    nav = [float(c) / base for c in df["close"]]
    full = pack_nav_metrics(dates, nav)
    assert full["metrics"]["max"]["n_days"] > 1000
    assert full["metrics"]["max"]["sharpe"] is not None
    assert len(full["yearly_metrics"]) >= 5
    aligned = pack_nav_metrics(dates, nav, align_start="2020-01-02", align_end="2024-12-31")
    assert aligned["align_start"] == "2020-01-02"
    assert aligned["metrics"]["max"]["start"] == "2020-01-02"
    assert aligned["metrics"]["max"]["end"] <= "2024-12-31"


def test_premium_history_chart_modes():
    eng_short = Csi300VolRvEngine(tilt="carry", book_mode="short_only", short_structure="call")
    ph = eng_short._build_premium_history(
        [
            {"d": "2023-04-14", "premium_receive_pct": 0.012, "premium_pay_pct": None},
            {"d": "2023-04-17", "premium_receive_pct": None, "premium_pay_pct": None},
        ]
    )
    assert ph["meta"]["chart_mode"] == "receive_only"
    assert ph["premium_receive"][0] == pytest.approx(0.012)
    assert ph["unit_receive"][0] == pytest.approx(0.012)
    assert ph["premium_pay"][0] is None

    eng_long = Csi300VolRvEngine(tilt="defensive", book_mode="long_only")
    assert eng_long._build_premium_history([])["meta"]["chart_mode"] == "pay_only"

    eng_both = Csi300VolRvEngine(tilt="balanced", book_mode="both")
    ph2 = eng_both._build_premium_history(
        [
            {
                "d": "2023-04-14",
                "premium_receive_pct": 0.02,
                "premium_pay_pct": 0.005,
                "actual_short_unit": 0.018,
                "total_receive": 200_000.0,
                "total_pay": 80_000.0,
                "cashflow_ratio": 2.5,
            }
        ]
    )
    assert ph2["meta"]["chart_mode"] == "ratio"
    assert ph2["meta"]["ratio_def"] == "unit_receive / unit_pay"
    assert ph2["meta"]["cashflow_ratio_def"] == "total_receive / total_pay"
    assert ph2["premium_pay"][0] == pytest.approx(0.005)
    assert ph2["unit_pay"][0] == pytest.approx(0.005)
    assert ph2["premium_ratio"][0] == pytest.approx(4.0)
    assert ph2["unit_ratio"][0] == pytest.approx(4.0)
    assert ph2["actual_short_unit"][0] == pytest.approx(0.018)
    assert ph2["total_receive"][0] == pytest.approx(200_000.0)
    assert ph2["total_pay"][0] == pytest.approx(80_000.0)
    assert ph2["cashflow_ratio"][0] == pytest.approx(2.5)
    assert ph2["meta"]["short_strike_mode"] == "atm"

    eng_otm4 = Csi300VolRvEngine(
        tilt="carry", book_mode="short_only", short_strike_mode="otm4"
    )
    assert eng_otm4._build_premium_history([])["meta"]["short_strike_mode"] == "otm4"


def test_cashflow_metrics_from_legs_includes_leverage():
    F = 4000.0
    short = LegPos(
        wind_code="IO-C",
        expiry="2024-03-15",
        strike=4100.0,
        cp="C",
        n=-10.0,
        mid=40.0,
        iv=0.2,
        ttm=0.1,
        forward=F,
        r=0.02,
        delta=0.25,
        gamma=0.0,
        vega=0.0,
        theta=0.0,
        leg="short",
    )
    long = LegPos(
        wind_code="IO-P",
        expiry="2024-06-21",
        strike=3600.0,
        cp="P",
        n=4.0,  # n_short * L = 10 * 0.4
        mid=20.0,
        iv=0.2,
        ttm=0.3,
        forward=F,
        r=0.02,
        delta=-0.15,
        gamma=0.0,
        vega=0.0,
        theta=0.0,
        leg="long",
    )
    cf = cashflow_metrics_from_legs([short, long], m_opt=100.0)
    # total_recv = 10*40*100 = 40_000; total_pay = 4*20*100 = 8_000 → ratio 5
    assert cf["total_receive"] == pytest.approx(40_000.0)
    assert cf["total_pay"] == pytest.approx(8_000.0)
    assert cf["cashflow_ratio"] == pytest.approx(5.0)
    assert cf["actual_short_unit"] == pytest.approx(40.0 / F)


def test_otm4_short_calls_equal_n_and_merge():
    """Four target deltas → equal |n|=N/4; duplicate K merges lots."""
    F = 4000.0
    rows = []
    for K in range(4050, 4600, 25):
        rows.append(
            {
                "expiry": "2024-03-15",
                "strike": float(K),
                "cp": "C",
                "forward": F,
                "mid_price": max(5.0, 80.0 - (K - F) * 0.05),
                "iv": 0.22,
                "ttm": 0.12,
                "r": 0.02,
                "wind_code": f"IO2403-C-{K}",
            }
        )
    slice_ = pd.DataFrame(rows)
    eng = Csi300VolRvEngine(tilt="carry", book_mode="short_only", short_strike_mode="otm4")
    n_total = 40.0
    legs = eng._build_otm4_short_calls(slice_, F, n_total)
    assert legs is not None and len(legs) >= 1
    assert all(leg.cp == "C" and leg.n < 0 and leg.leg == "short" for leg in legs)
    assert sum(abs(leg.n) for leg in legs) == pytest.approx(n_total)
    # Equal slices before merge: each delta contributes N/4.
    n_each = n_total / len(OTM4_CALL_DELTAS)
    for leg in legs:
        # Merged strikes are integer multiples of N/4.
        assert abs(leg.n) == pytest.approx(n_each * round(abs(leg.n) / n_each))


@needs_vol_db
def test_e2e_otm4_short_calls_book():
    from engine.csi300_vol_rv_strategy import Csi300VolRvEngine

    payload = Csi300VolRvEngine(
        tilt="carry",
        universe="300",
        book_mode="short_only",
        short_strike_mode="otm4",
        run_ablation=False,
        start_date="2024-01-02",
        end_date="2024-06-28",
    ).run()
    assert payload["params"]["short_strike_mode"] == "otm4"
    assert any(l["id"].endswith("short_otm4_calls") for l in payload["legs"])
    assert not any("short_atm_" in l["id"] for l in payload["legs"])
    assert max(abs(x) for x in payload["pnl_attribution"]["long_option_pnl"]) < 1e-6


@needs_vol_db
def test_e2e_payload_and_attribution():
    from engine.csi300_vol_rv_strategy import run_csi300_vol_rv

    # Short window keeps CI/local runtime sane; still exercises full bookkeeping.
    payload = run_csi300_vol_rv(
        tilt="balanced",
        universe="300",
        run_ablation=True,
        hedger_mode="eod_close",
        start_date="2024-01-02",
        end_date="2024-06-28",
    )
    assert payload["strategy_id"] == "csi300_vol_rv"
    assert payload["params"]["universe"] == "300"
    assert payload["summary"]["final_nav_multiple"] > 0
    assert "step1_eod_vanilla" in payload["ablation"]
    assert "step2_long_threshold" in payload["ablation"]
    assert "step3_dynamic_leverage" in payload["ablation"]
    prem = payload["premium_history"]
    assert prem["meta"]["chart_mode"] == "ratio"
    assert len(prem["dates"]) == len(prem["premium_receive"]) == len(prem["premium_pay"])
    assert len(prem["premium_ratio"]) == len(prem["dates"])
    assert any(v is not None for v in prem["premium_receive"])
    assert any(v is not None for v in prem["premium_pay"])
    assert any(v is not None for v in prem["premium_ratio"])
    attr = payload["pnl_attribution"]
    for i in range(len(attr["dates"])):
        lhs = attr["net_pnl"][i]
        rhs = (
            attr["short_option_pnl"][i]
            + attr["long_option_pnl"][i]
            + attr["futures_hedge_pnl"][i]
            - attr["transaction_cost"][i]
        )
        assert abs(lhs - rhs) < 1e-3
    decomp = payload["pnl_decomposition"]
    daily = payload["pnl_daily_greeks"]
    assert len(decomp["dates"]) == len(daily["dates"]) > 0
    for k in ("vega_pnl", "theta_pnl", "gamma_pnl", "basis_pnl", "net_delta_pnl", "residual_pnl"):
        assert len(decomp[k]) == len(decomp["dates"])
    for k in ("vega_pnl", "theta_pnl", "gamma_pnl"):
        assert len(daily[k]) == len(daily["dates"])
    assert payload["pnl_contribution"]["total_pnl"] is not None


@needs_vol_db
def test_tilt_mean_leverage_ordering_on_both_book():
    """Leverage tilt still orders when forced onto the two-legged book."""
    from engine.csi300_vol_rv_strategy import Csi300VolRvEngine

    means = {}
    for tilt in ("carry", "balanced", "defensive"):
        eng = Csi300VolRvEngine(
            tilt=tilt,
            universe="300",
            book_mode="both",
            run_ablation=False,
            start_date="2024-01-02",
            end_date="2024-06-28",
        )
        payload = eng.run()
        means[tilt] = float(payload["params"]["mean_leverage"] or 0.0)
    assert means["carry"] <= means["balanced"] + 1e-9
    assert means["balanced"] <= means["defensive"] + 1e-9


@needs_vol_db
def test_extreme_book_modes():
    from engine.csi300_vol_rv_strategy import Csi300VolRvEngine

    carry = Csi300VolRvEngine(
        tilt="carry",
        universe="300",
        run_ablation=False,
        start_date="2024-01-02",
        end_date="2024-06-28",
    ).run()
    assert carry["params"]["book_mode"] == "short_only"
    assert any(l["id"].endswith("short_atm_strangle") for l in carry["legs"])
    assert not any(l["id"].endswith("long_otm_strangle") for l in carry["legs"])
    # Carry extreme has no long option PnL path once the book is short-only.
    assert max(abs(x) for x in carry["pnl_attribution"]["long_option_pnl"]) < 1e-6

    call_only = Csi300VolRvEngine(
        tilt="carry",
        universe="300",
        book_mode="short_only",
        short_structure="call",
        run_ablation=False,
        start_date="2024-01-02",
        end_date="2024-06-28",
    ).run()
    assert call_only["params"]["short_structure"] == "call"
    assert any(l["id"].endswith("short_atm_call") for l in call_only["legs"])
    assert not any(l["id"].endswith("short_atm_strangle") for l in call_only["legs"])

    defensive = Csi300VolRvEngine(
        tilt="defensive",
        universe="300",
        run_ablation=False,
        start_date="2024-01-02",
        end_date="2024-06-28",
    ).run()
    assert defensive["params"]["book_mode"] == "long_only"
    assert any(l["id"].endswith("long_otm_strangle") for l in defensive["legs"])
    assert not any(l["id"].endswith("short_atm_strangle") for l in defensive["legs"])
    assert max(abs(x) for x in defensive["pnl_attribution"]["short_option_pnl"]) < 1e-6


@needs_vol_db
@pytest.mark.parametrize("uni", ["50", "1000"])
def test_e2e_ho_mo_universes(uni):
    from engine.csi300_vol_rv_strategy import run_csi300_vol_rv

    payload = run_csi300_vol_rv(
        tilt="balanced",
        universe=uni,
        run_ablation=False,
        start_date="2024-01-02",
        end_date="2024-06-28",
    )
    assert payload["params"]["universe"] == uni
    assert payload["params"]["product"] == VOL_RV_UNIVERSES[uni]["product"]
    assert payload["summary"]["final_nav_multiple"] > 0


def _has_commodity_product(product: str) -> bool:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    parent = root.parent / "data" / "commodity_vol.sqlite"
    extract = root / "data" / f"commodity_vol_{product.lower()}.sqlite"
    legacy = root / "data" / "commodity_vol_au.sqlite" if product == "AU" else None
    for p in (extract, legacy, parent):
        if p is not None and p.exists() and p.stat().st_size > 0:
            return True
    return False


@needs_vol_db
@pytest.mark.parametrize("uni,product", [("AU", "AU"), ("SC", "SC")])
def test_e2e_commodity_universes(uni, product):
    from engine.csi300_vol_rv_strategy import run_csi300_vol_rv

    if not _has_commodity_product(product):
        pytest.skip(f"commodity {product} vol DB missing")
    payload = run_csi300_vol_rv(
        tilt="balanced",
        universe=uni,
        run_ablation=False,
        start_date="2024-01-02",
        end_date="2024-06-28",
    )
    assert payload["params"]["universe"] == uni
    assert payload["params"]["product"] == product
    assert payload["params"]["m_opt"] == 1000.0
    assert payload["summary"]["final_nav_multiple"] > 0


def test_holdings_snapshot_option_and_futures():
    eng = Csi300VolRvEngine(run_ablation=False)
    leg = LegPos(
        wind_code="IO2506-C-4000.CFE",
        expiry="2025-06-20",
        strike=4000.0,
        cp="C",
        n=-2.0,
        mid=80.0,
        iv=0.2,
        ttm=0.2,
        forward=4000.0,
        r=0.02,
        delta=0.5,
        gamma=0.0,
        vega=0.0,
        theta=0.0,
        leg="short",
    )
    book = BookState(
        vintages=[
            Vintage(
                vintage_id="v1",
                open_date="2025-01-02",
                short_expiry="2025-01-17",
                long_expiry="2025-06-20",
                exit_date="2025-01-16",
                legs=[leg],
            )
        ],
        hedges=[
            HedgeLot(code="IF2501.CFE", qty=-1.5, role="short", tenor_ym="2501"),
            HedgeLot(code="IF2506.CFE", qty=0.4, role="long", tenor_ym="2506"),
        ],
    )
    day_fut = pd.DataFrame(
        [
            {"wind_code": "IF2501.CFE", "close": 4000.0},
            {"wind_code": "IF2506.CFE", "close": 3990.0},
        ]
    )
    eng._snapshot_holdings("2025-01-02", book, day_fut)
    df = eng.holdings_dataframe()
    assert len(df) == 3
    opt = df[df["instrument"] == "option"].iloc[0]
    assert opt["direction"] == "short"
    assert opt["qty"] == -2.0
    assert opt["contract_ym"] == "2506"
    futs = df[df["instrument"] == "future"]
    assert set(futs["leg"]) == {"hedge_short", "hedge_long"}


def test_deferred_option_hedges_matching_contract_month():
    ranked = pd.DataFrame(
        [
            {"wind_code": "IF2203.CFE", "contract_ym": "2203", "close": 4569.4},
            {"wind_code": "IF2204.CFE", "contract_ym": "2204", "close": 4568.2},
            {"wind_code": "IF2206.CFE", "contract_ym": "2206", "close": 4550.0},
            {"wind_code": "IF2209.CFE", "contract_ym": "2209", "close": 4520.0},
        ]
    )
    expiry = {
        "IF2203.CFE": "2022-03-18",
        "IF2204.CFE": "2022-04-15",
        "IF2206.CFE": "2022-06-17",
        "IF2209.CFE": "2022-09-16",
    }
    matched = match_future_to_option_expiry(ranked, "2022-06-17", expiry)
    assert matched is not None
    assert matched[0] == "IF2206.CFE"
    # Next-nearest would have been IF2204; the deferred book must not use it.
    assert matched[0] != ranked.iloc[1]["wind_code"]


def test_futures_roll_window_matches_option_session_before_expiry():
    # Wed, Thu, Fri. Expiry is Friday. n_roll=1 drops the contract on Thursday.
    dates = ["2026-10-14", "2026-10-15", "2026-10-16"]
    assert futures_in_roll_window("2026-10-14", "2026-10-16", dates, 1) is False
    assert futures_in_roll_window("2026-10-15", "2026-10-16", dates, 1) is True
    assert futures_in_roll_window("2026-10-16", "2026-10-16", dates, 1) is True
    # Sample ends well before a later expiry: do not treat the last day as a roll.
    short = ["2026-10-23", "2026-10-26"]
    assert futures_in_roll_window("2026-10-26", "2026-11-20", short, 1) is False
    # Sample ends the business day before expiry, and that expiry is not in the calendar yet.
    assert futures_in_roll_window("2026-11-19", "2026-11-20", ["2026-11-18", "2026-11-19"], 1) is True


def test_finished_future_expiry_is_last_print_not_nominal_friday():
    # IF2402's third Friday was 2024-02-16 (CNY). The last print is 2024-02-19.
    rows = []
    for d, code, ym in (
        ("2024-02-08", "IF2402.CFE", "2402"),
        ("2024-02-19", "IF2402.CFE", "2402"),
        ("2024-02-19", "IF2403.CFE", "2403"),
        ("2024-02-20", "IF2403.CFE", "2403"),
    ):
        rows.append({"trade_date": d, "wind_code": code, "contract_ym": ym, "close": 3000.0})
    fut = pd.DataFrame(rows)
    expiry = futures_expiry_by_code(fut, "IF")
    assert expiry["IF2402.CFE"] == "2024-02-19"
    dates = ["2024-02-08", "2024-02-19", "2024-02-20"]
    # Feb 8 is the previous trading session before the postponed expiry, so IF2402 is already out.
    day = fut[fut["trade_date"] == "2024-02-08"]
    ranked = ranked_hedge_futures(day, "IF", "2024-02-08", dates, expiry, 1)
    assert list(ranked["wind_code"]) == []


@needs_vol_db
def test_if2610_rolls_off_at_prior_close_not_settle():
    con = sqlite3.connect(str(_VOL_DB))
    fut = pd.read_sql(
        """
        SELECT trade_date, wind_code, contract_ym, close
          FROM futures_eod
         WHERE product='IO' AND trade_date BETWEEN '2026-09-01' AND '2026-10-20'
        """,
        con,
    )
    px = con.execute(
        "SELECT close, settle FROM futures_eod WHERE wind_code='IF2610.CFE' AND trade_date='2026-10-15'"
    ).fetchone()
    con.close()
    fut["trade_date"] = fut["trade_date"].astype(str).str[:10]
    expiry = futures_expiry_by_code(fut, "IF")
    assert expiry["IF2610.CFE"] == "2026-10-16"
    dates = sorted(fut["trade_date"].unique())
    held = ranked_hedge_futures(
        fut[fut["trade_date"] == "2026-10-14"], "IF", "2026-10-14", dates, expiry, 1
    )
    rolled = ranked_hedge_futures(
        fut[fut["trade_date"] == "2026-10-15"], "IF", "2026-10-15", dates, expiry, 1
    )
    assert held.iloc[0]["wind_code"] == "IF2610.CFE"
    assert "IF2610.CFE" not in set(rolled["wind_code"])
    assert rolled.iloc[0]["wind_code"] == "IF2611.CFE"
    assert abs(float(px[0]) - float(px[1])) > 1.0

    eng = Csi300VolRvEngine(
        universe="300",
        tilt="balanced",
        run_ablation=False,
        start_date="2026-07-01",
        end_date="2026-10-20",
    )
    out = eng.run()
    assert "settle unused" in out["params"]["price"]
    led = pd.DataFrame(out["position_pnl_ledger"])
    hedges = led[led["leg_role"] == "HEDGE_FUT"]

    def open_codes(day: str) -> set:
        sub = hedges[(hedges["trade_date"] == day) & (hedges["curr_pos"].abs() > 1e-6)]
        return set(sub["ticker"])

    assert "IF2610.CFE" in open_codes("2026-10-14")
    assert "IF2610.CFE" not in open_codes("2026-10-15")
    assert "IF2610.CFE" not in open_codes("2026-10-16")
    blot = pd.DataFrame(out["trade_blotter"])
    roll = blot[
        (blot["trade_date"] == "2026-10-15")
        & (blot["ticker"] == "IF2610.CFE")
        & (blot["action_type"] == "FUTURES_ROLL")
    ]
    assert not roll.empty
    assert float(roll["trade_price"].iloc[0]) == pytest.approx(float(px[0]))
    assert float(roll["trade_price"].iloc[0]) != pytest.approx(float(px[1]))


@needs_vol_db
def test_long_book_hedges_matching_quarter_future():
    eng = Csi300VolRvEngine(
        universe="300",
        tilt="balanced",
        short_strike_mode="otm4",
        run_ablation=False,
        start_date="2021-10-08",
        end_date="2022-03-18",
    )
    eng.run()
    hold = eng.holdings_dataframe()
    march = hold[
        (hold["trade_date"] >= "2022-03-01")
        & (hold["trade_date"] <= "2022-03-15")
        & (hold["instrument"] == "option")
        & (hold["leg"] == "long")
        & (hold["contract_ym"] == "2206")
    ]
    assert not march.empty
    day = str(march["trade_date"].iloc[0])
    hedge_long = hold[
        (hold["trade_date"] == day)
        & (hold["instrument"] == "future")
        & (hold["leg"] == "hedge_long")
    ]
    assert not hedge_long.empty
    hedge_codes = {str(c) for c in hedge_long["wind_code"].tolist()}
    assert "IF2206.CFE" in hedge_codes
    # Next-nearest in that window is IF2204, which is not the deferred tenor.
    assert "IF2204.CFE" not in hedge_codes


def test_mtm_leg_marks_close_when_iv_null():
    """Deep-ITM mark-only rows (iv=NULL) must still update mid for PnL."""
    from engine.csi300_vol_rv_strategy import Csi300VolRvEngine, LegPos

    eng = Csi300VolRvEngine.__new__(Csi300VolRvEngine)
    pos = LegPos(
        wind_code="IO2410-C-3150.CFE",
        expiry="2024-10-18",
        strike=3150.0,
        cp="C",
        n=-1.0,
        mid=257.0,
        iv=0.18,
        ttm=0.06,
        forward=3400.0,
        r=0.02,
        delta=0.9,
        gamma=0.0,
        vega=1.0,
        theta=-1.0,
        leg="short",
    )
    day = pd.DataFrame(
        [
            {
                "wind_code": "IO2410-C-3150.CFE",
                "expiry": "2024-10-18",
                "strike": 3150.0,
                "cp": "C",
                "mid_price": 431.0,
                "iv": None,
                "forward": 3588.0,
                "ttm": 0.06,
                "r": 0.02,
            }
        ]
    )
    out = eng._mtm_leg(pos, day)
    assert out is not None
    mid, iv, g, fwd = out
    assert mid == pytest.approx(431.0)
    assert iv == pytest.approx(0.18)
    assert g["delta"] == pytest.approx(0.9)
    # Same-day option_iv forward must replace the frozen open-day F (3400 → 3588).
    assert fwd == pytest.approx(3588.0)


def test_mtm_leg_refreshes_forward_when_iv_ok():
    """Greeks and ledger F must both use today's option_iv forward, not open-day F."""
    from engine.csi300_vol_rv_strategy import Csi300VolRvEngine, LegPos
    from engine.black76 import black76_greeks

    eng = Csi300VolRvEngine.__new__(Csi300VolRvEngine)
    pos = LegPos(
        wind_code="IO2002-C-4150.CFE",
        expiry="2020-02-21",
        strike=4150.0,
        cp="C",
        n=-10.0,
        mid=100.0,
        iv=0.20,
        ttm=0.08,
        forward=3984.8,  # stale open-day F
        r=0.02,
        delta=0.5,
        gamma=0.001,
        vega=10.0,
        theta=-1.0,
        leg="short",
    )
    day = pd.DataFrame(
        [
            {
                "wind_code": "IO2002-C-4150.CFE",
                "expiry": "2020-02-21",
                "strike": 4150.0,
                "cp": "C",
                "mid_price": 87.0,
                "iv": 0.12,
                "forward": 4172.6,
                "ttm": 0.08,
                "r": 0.02,
            }
        ]
    )
    out = eng._mtm_leg(pos, day)
    assert out is not None
    mid, iv, g, fwd = out
    assert mid == pytest.approx(87.0)
    assert iv == pytest.approx(0.12)
    assert fwd == pytest.approx(4172.6)
    expect = black76_greeks(4172.6, 4150.0, 0.08, 0.12, 0.02, "C")
    assert g["delta"] == pytest.approx(expect["delta"])


def _dollar_hedge_engine() -> Csi300VolRvEngine:
    eng = Csi300VolRvEngine.__new__(Csi300VolRvEngine)
    eng.m_opt = 100.0
    eng.m_fut = 300.0
    eng._fut_expiry = {
        "IF2604.CFE": "2026-04-17",
        "IF2605.CFE": "2026-05-15",
    }
    return eng


def _short_lot(expiry: str, n: float, delta: float, forward: float, code: str) -> "OptionLot":
    from engine.hedgers import OptionLot

    return OptionLot(
        wind_code=code,
        expiry=expiry,
        strike=4500.0,
        cp="C",
        n=n,
        delta=delta,
        gamma=0.0,
        vega=0.0,
        theta=0.0,
        mid=10.0,
        iv=0.2,
        ttm=0.05,
        forward=forward,
        leg="short",
        vintage_id="v",
    )


def test_short_dollar_delta_hedge_zeros_cross_expiry_book():
    """Nearest-future hedge must flatten Dollar Δ even when May F differs from April F."""
    eng = _dollar_hedge_engine()
    lots = [
        _short_lot("2026-04-17", -10.0, 0.50, 4629.0, "IO2604-C-4500.CFE"),
        _short_lot("2026-05-15", -2.0, 0.40, 4608.8, "IO2605-C-4700.CFE"),
    ]
    ranked = pd.DataFrame(
        [
            {"wind_code": "IF2604.CFE", "close": 4629.0, "contract_ym": "2604"},
            {"wind_code": "IF2605.CFE", "close": 4608.8, "contract_ym": "2605"},
        ]
    )
    targets, band = eng._target_hedges(
        BookState(), lots, ranked, thr=0.0, flatten_short=True
    )
    assert band == pytest.approx(0.0)
    assert len(targets) == 1
    assert targets[0].code == "IF2604.CFE"
    opt_dollar = sum(lot.n * lot.delta * eng.m_opt * lot.forward for lot in lots)
    fut_dollar = float(targets[0].qty) * eng.m_fut * 4629.0
    assert opt_dollar + fut_dollar == pytest.approx(0.0, abs=1e-6)
    point_qty = -sum(lot.n * lot.delta for lot in lots) * eng.m_opt / eng.m_fut
    assert float(targets[0].qty) != pytest.approx(point_qty)


def test_same_forward_dollar_hedge_matches_point_hedge():
    eng = _dollar_hedge_engine()
    lots = [_short_lot("2026-04-17", -10.0, 0.50, 4629.0, "IO2604-C-4500.CFE")]
    ranked = pd.DataFrame(
        [{"wind_code": "IF2604.CFE", "close": 4629.0, "contract_ym": "2604"}]
    )
    targets, _band = eng._target_hedges(
        BookState(), lots, ranked, thr=0.0, flatten_short=True
    )
    point_qty = -(-10.0 * 0.50) * eng.m_opt / eng.m_fut
    assert float(targets[0].qty) == pytest.approx(point_qty)


def _mark_engine() -> Csi300VolRvEngine:
    eng = Csi300VolRvEngine.__new__(Csi300VolRvEngine)
    eng.m_opt = 100.0
    eng.m_fut = 300.0
    eng.fut_root = "IF"
    return eng


def _leg(code: str, n: float, forward: float, expiry: str = "2021-06-18") -> LegPos:
    return LegPos(
        wind_code=code,
        expiry=expiry,
        strike=5300.0,
        cp="C",
        n=n,
        mid=39.4,
        iv=0.14,
        ttm=0.02,
        forward=forward,
        r=0.02,
        delta=0.3,
        gamma=0.003,
        vega=8.0,
        theta=-2.0,
        leg="short" if n < 0 else "long",
    )


def test_eod_marks_forward_uses_gross_lots_when_vintages_offset():
    """Long and short vintages on one ticker must not inflate F by gross/|net|."""
    eng = _mark_engine()
    code = "IO2106-C-5300.CFE"
    book = BookState(
        vintages=[
            Vintage("long", "2021-05-25", "2021-06-18", "2021-06-18", "2021-06-17", legs=[_leg(code, 229.7542, 5268.6)]),
            Vintage("short", "2021-05-17", "2021-06-18", "2021-06-18", "2021-06-17", legs=[_leg(code, -230.8116, 5268.6)]),
        ]
    )
    day_fut = pd.DataFrame([{"wind_code": "IF2106.CFE", "contract_ym": "2106", "close": 5268.6}])
    marks = eng._eod_marks(book, day_fut)
    assert marks[code]["forward"] == pytest.approx(5268.6)
    assert marks[code]["forward"] < 10_000


def test_eod_marks_keeps_option_forward_when_future_differs():
    eng = _mark_engine()
    eng.fut_root = "AU"
    code = "AU2602C1016.SHF"
    book = BookState(
        vintages=[Vintage("v", "2025-12-01", "2026-02-25", "2026-02-25", "2026-02-20", legs=[_leg(code, -2.0, 1010.0, "2026-02-25")])]
    )
    day_fut = pd.DataFrame([{"wind_code": "AU2602.SHF", "contract_ym": "2602", "close": 1014.24}])
    marks = eng._eod_marks(book, day_fut)
    assert marks[code]["forward"] == pytest.approx(1010.0)
