"""Call Skew: near-month ATM / 30Δ call spread, vega-neutral lots."""
from __future__ import annotations

import math
import sys
from pathlib import Path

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

from engine.black76 import black76_greeks
from engine.call_skew_strategy import (
    CACHE_SIDE,
    CACHE_SPREAD,
    DEFAULT_TARGET_OTM_DELTA,
    STRATEGY_ID,
    CallSkewEngine,
    apply_vega_hedge_open,
    call_skew_cache_sig,
    cash_vega,
    is_call_skew_strategy_id,
    iv_spread_open_allowed,
    skew_spread_side,
    vega_neutral_short_lots,
)
from engine.csi300_vol_rv_strategy import (
    VOL_RV_STRATEGY_IDS,
    is_vol_rv_strategy_id,
    pick_atm_strike,
    pick_otm_strike_by_delta,
    select_short_expiry,
)


def _weekday_dates(start: str, n: int) -> list[str]:
    days = pd.bdate_range(start, periods=n)
    return [str(d.date()) for d in days]


def _chain(
    *,
    expiry: str,
    forward: float = 4000.0,
    strikes: list[float] | None = None,
    iv: float = 0.22,
    ttm: float = 30.0 / 365.0,
    with_puts: bool = True,
) -> pd.DataFrame:
    ks = strikes if strikes is not None else [float(k) for k in range(3700, 4350, 50)]
    rows = []
    cps = ("C", "P") if with_puts else ("C",)
    for K in ks:
        for cp in cps:
            g = black76_greeks(forward, K, ttm, iv, 0.02, cp)
            mid = max(float(g["price"]), 0.5)
            rows.append(
                {
                    "trade_date": "2024-01-02",
                    "wind_code": f"IO{expiry.replace('-', '')[2:]}-{cp}-{int(K)}.CFE",
                    "expiry": expiry,
                    "ttm": ttm,
                    "strike": float(K),
                    "cp": cp,
                    "forward": forward,
                    "mid_price": mid,
                    "iv": iv,
                    "r": 0.02,
                }
            )
    return pd.DataFrame(rows)


def test_call_skew_is_not_vol_rv_or_long_skew():
    assert STRATEGY_ID == "qis_call_skew"
    assert is_call_skew_strategy_id(STRATEGY_ID)
    assert not is_vol_rv_strategy_id(STRATEGY_ID)
    assert STRATEGY_ID not in VOL_RV_STRATEGY_IDS
    a = call_skew_cache_sig(universe="300")
    b = call_skew_cache_sig(universe="50")
    assert a.startswith("call_skew|u300|")
    assert a != b
    assert "d0.3000" in a
    assert CACHE_SIDE == "call_skew"
    assert CACHE_SPREAD == "vega_neutral"
    assert DEFAULT_TARGET_OTM_DELTA == pytest.approx(0.30)


def test_call_skew_iv_series_uses_near_month_atm_and_target_otm():
    dates = _weekday_dates("2024-01-02", 20)
    expiry = dates[12]
    day = _chain(expiry=expiry, forward=4000.0, iv=0.22)
    # Give the 20Δ/30Δ region a different IV so the spread is not identically zero
    # on a flat surface, while ATM stays at 0.22.
    otm = day["strike"] >= 4100.0
    day.loc[otm, "iv"] = 0.18
    eng = CallSkewEngine(universe="300", target_otm_delta=0.30)
    series = eng.build_call_skew_iv_series([dates[0]], {dates[0]: day})
    assert series["call_skew_atm_iv"][0] == pytest.approx(0.22)
    assert series["call_skew_otm_iv"][0] == pytest.approx(0.18)
    assert series["call_skew_iv_spread"][0] == pytest.approx(0.04)
    assert series["call_skew_iv_spread_median"][0] is None
    assert series["call_skew_iv_meta"]["target_otm_delta"] == pytest.approx(0.30)
    assert series["call_skew_iv_meta"]["spread_median_window"] == 252


def test_call_skew_spread_median_uses_prior_window_only():
    from engine.call_skew_strategy import call_skew_spread_median_series, past_spread_median

    spreads = [0.01] * 19 + [0.03, 0.05]
    med = call_skew_spread_median_series(spreads)
    assert med[19] is None
    assert med[20] == pytest.approx(past_spread_median(spreads[:20]))
    assert med[20] == pytest.approx(0.01)
    # The median on the last day uses spreads before 0.05, not 0.05 itself.
    assert past_spread_median(spreads) != pytest.approx(0.05)


def test_atm_and_30d_strike_selection():
    dates = _weekday_dates("2024-01-02", 20)
    expiry = dates[12]
    day = _chain(expiry=expiry, forward=4000.0)
    assert select_short_expiry(day, dates[0], dates, 5) == expiry
    K_atm = pick_atm_strike(day, 4000.0)
    assert K_atm == pytest.approx(4000.0)
    picked = pick_otm_strike_by_delta(day, "C", 4000.0, 0.30)
    assert picked is not None
    K_otm, g, _ = picked
    assert K_otm > 4000.0
    assert abs(float(g["delta"]) - 0.30) < 0.08


def test_vega_neutral_ratio_and_open_lots():
    n_otm = vega_neutral_short_lots(10.0, 80.0, 40.0)
    assert n_otm == pytest.approx(-20.0)
    assert 10.0 * 80.0 + n_otm * 40.0 == pytest.approx(0.0)

    dates = _weekday_dates("2024-01-02", 20)
    expiry = dates[12]
    day = _chain(expiry=expiry)
    eng = CallSkewEngine(universe="300", start_date=dates[0], end_date=dates[-1])
    vin = eng._open_vintage(dates[0], dates, day, nav=100_000_000.0, leverage=1.0, vintage_id="t0")
    assert vin is not None
    assert len(vin.legs) == 2
    long_leg = next(p for p in vin.legs if p.leg == "long")
    short_leg = next(p for p in vin.legs if p.leg == "short")
    assert long_leg.cp == "C" and short_leg.cp == "C"
    assert long_leg.n > 0 and short_leg.n < 0
    assert long_leg.expiry == short_leg.expiry == expiry
    assert short_leg.strike > long_leg.strike
    net_vega = long_leg.n * long_leg.vega + short_leg.n * short_leg.vega
    assert abs(net_vega) < 1e-8
    budget = 0.0025 * 100_000_000.0
    assert long_leg.n == pytest.approx(budget / (long_leg.mid * eng.m_opt))


def test_skip_open_when_30d_unavailable():
    dates = _weekday_dates("2024-01-02", 20)
    expiry = dates[12]
    # No listed call above forward, so 30Δ OTM cannot be selected.
    day = _chain(expiry=expiry, strikes=[3800.0, 3900.0, 4000.0], with_puts=True)
    eng = CallSkewEngine(universe="300")
    vin = eng._open_vintage(dates[0], dates, day, nav=100_000_000.0, leverage=1.0, vintage_id="t0")
    assert vin is None


def test_combined_dollar_delta_hedge_one_future():
    dates = _weekday_dates("2024-01-02", 20)
    expiry = dates[12]
    day = _chain(expiry=expiry)
    eng = CallSkewEngine(universe="300")
    vin = eng._open_vintage(dates[0], dates, day, nav=100_000_000.0, leverage=1.0, vintage_id="t0")
    assert vin is not None
    from engine.csi300_vol_rv_strategy import BookState, HedgeLot
    from engine.hedgers import OptionLot

    book = BookState(vintages=[vin])
    lots = [
        OptionLot(
            wind_code=p.wind_code,
            expiry=p.expiry,
            strike=p.strike,
            cp=p.cp,
            n=p.n,
            delta=p.delta,
            gamma=p.gamma,
            vega=p.vega,
            theta=p.theta,
            mid=p.mid,
            iv=p.iv,
            ttm=p.ttm,
            forward=p.forward,
            leg=p.leg,
            vintage_id=vin.vintage_id,
        )
        for p in vin.legs
    ]
    ranked = pd.DataFrame(
        [{"wind_code": "IF2401.CFE", "close": 4010.0, "contract_ym": "2401"}]
    )
    hedges, residual = eng._target_hedges(book, lots, ranked, thr=0.0, flatten_short=True)
    assert residual == pytest.approx(0.0)
    assert len(hedges) == 1
    assert isinstance(hedges[0], HedgeLot)
    dollar = sum(eng._lot_dollar_delta(lot, 4010.0) for lot in lots)
    expect = eng._dollar_delta_to_fut(dollar, 4010.0)
    assert hedges[0].qty == pytest.approx(expect)
    assert hedges[0].code == "IF2401.CFE"


@needs_vol_db
def test_call_skew_csi300_smoke():
    payload = CallSkewEngine(
        universe="300",
        start_date="2024-01-02",
        end_date="2024-06-28",
        run_ablation=False,
    ).run()
    assert payload["strategy_id"] == STRATEGY_ID
    assert payload.get("nav") and len(payload["nav"]) >= 2
    assert all(math.isfinite(float(p["nav"])) for p in payload["nav"])
    ids = {str(leg.get("id") or "") for leg in payload.get("legs") or []}
    assert any(i.endswith("long_atm_call") for i in ids)
    assert any(i.endswith("short_otm30_call") for i in ids)
    assert not any("strangle" in i or "3M" in str(leg.get("tenor") or "") for i, leg in zip(ids, payload.get("legs") or []))
    assert len(payload.get("legs") or []) == 3
    ledger = payload.get("position_pnl_ledger") or []
    blotter = payload.get("trade_blotter") or []
    assert ledger, "ledger should include option and futures rows"
    assets = {str(r.get("asset_type") or "") for r in ledger}
    assert "OPTION" in assets or any("IO" in str(r.get("ticker") or "") for r in ledger)
    assert "FUTURE" in assets or any("IF" in str(r.get("ticker") or "") for r in ledger)
    actions = {str(t.get("action_type") or t.get("action") or "") for t in blotter}
    joined = " ".join(sorted(actions))
    assert "OPEN" in joined
    assert "CLOSE" in joined or any("HEDGE" in a or "ROLL" in a for a in actions)
    params = payload.get("params") or {}
    assert float(params.get("target_otm_delta") or 0) == pytest.approx(0.30)
    assert str(params.get("signal_mode") or "").startswith("call_skew|")
    assert params.get("side_mode") == CACHE_SIDE


def test_vega_hedge_cache_sig_keeps_default_key():
    base = call_skew_cache_sig(universe="300")
    hedged = call_skew_cache_sig(universe="300", vega_hedge_open=True)
    assert "|vh1" not in base
    assert hedged.endswith("|vh1")
    assert hedged != base


def test_skew_spread_side_uses_past_median_only():
    hist = [0.01] * 20
    assert skew_spread_side(0.03, hist) == "atm_rich"
    assert skew_spread_side(-0.01, hist) == "otm_rich"
    assert skew_spread_side(0.01, hist) is None
    assert skew_spread_side(0.03, hist[:5]) is None


def test_vega_hedge_open_tilts_the_rich_leg():
    # Baseline 10 ATM / -20 OTM is vega-neutral when ATM vega is twice OTM vega.
    n_atm, n_otm = 10.0, -20.0
    vega_atm, vega_otm, mult = 80.0, 40.0, 100.0
    book = 500.0  # positive cash vega; hedge needs negative vega
    atm_n, atm_otm = apply_vega_hedge_open(
        n_atm=n_atm,
        n_otm=n_otm,
        vega_atm=vega_atm,
        vega_otm=vega_otm,
        multiplier=mult,
        book_cash_vega=book,
        rich_side="atm_rich",
    )
    assert atm_n < n_atm
    assert atm_otm == pytest.approx(n_otm)
    new_vega = cash_vega(atm_n, vega_atm, mult) + cash_vega(atm_otm, vega_otm, mult)
    assert new_vega == pytest.approx(-book)

    otm_n, otm_otm = apply_vega_hedge_open(
        n_atm=n_atm,
        n_otm=n_otm,
        vega_atm=vega_atm,
        vega_otm=vega_otm,
        multiplier=mult,
        book_cash_vega=book,
        rich_side="otm_rich",
    )
    assert otm_n == pytest.approx(n_atm)
    assert otm_otm < n_otm
    new_vega = cash_vega(otm_n, vega_atm, mult) + cash_vega(otm_otm, vega_otm, mult)
    assert new_vega == pytest.approx(-book)


def test_negative_book_vega_can_buy_otm_when_otm_is_rich():
    n_atm, n_otm = 10.0, -20.0
    vega_atm, vega_otm, mult = 80.0, 40.0, 100.0
    # Negative book vega needs a large positive hedge, bigger than today's OTM short.
    book = -2000.0
    n_atm_h, n_otm_h = apply_vega_hedge_open(
        n_atm=n_atm,
        n_otm=n_otm,
        vega_atm=vega_atm,
        vega_otm=vega_otm,
        multiplier=mult,
        book_cash_vega=book,
        rich_side="otm_rich",
    )
    assert n_atm_h == pytest.approx(n_atm)
    assert n_otm_h > 0
    new_vega = cash_vega(n_atm_h, vega_atm, mult) + cash_vega(n_otm_h, vega_otm, mult)
    assert new_vega == pytest.approx(-book)


def test_open_vintage_hedge_uses_marked_book_vega():
    dates = _weekday_dates("2024-01-02", 20)
    expiry = dates[12]
    day = _chain(expiry=expiry)
    eng = CallSkewEngine(
        universe="300",
        vega_hedge_open=True,
        start_date=dates[0],
        end_date=dates[-1],
    )
    eng._skew_spread_hist = [0.0] * 20
    # Flat IV chain → spread 0, equal to history, so no tilt until spread differs.
    base = CallSkewEngine(universe="300")._open_vintage(
        dates[0], dates, day, nav=100_000_000.0, leverage=1.0, vintage_id="base"
    )
    assert base is not None
    from engine.csi300_vol_rv_strategy import BookState

    # Drop the short OTM leg so the live book is long ATM vega.
    base.legs = [p for p in base.legs if float(p.n) > 0]
    book = BookState(vintages=[base])
    book_vega = sum(cash_vega(p.n, p.vega, eng.m_opt) for v in book.vintages for p in v.legs)
    assert book_vega > 0

    rich = day.copy()
    atm = (rich["strike"] == 4000.0) & (rich["cp"] == "C")
    rich.loc[atm, "iv"] = 0.30
    vin = eng._open_vintage(
        dates[0], dates, rich, nav=100_000_000.0, leverage=1.0, vintage_id="hedge", book=book
    )
    assert vin is not None
    plain = CallSkewEngine(universe="300")._open_vintage(
        dates[0], dates, rich, nav=100_000_000.0, leverage=1.0, vintage_id="plain"
    )
    assert plain is not None
    plain_atm = next(p.n for p in plain.legs if abs(p.strike - 4000.0) < 1e-9)
    hedge_atm = next((p.n for p in vin.legs if abs(p.strike - 4000.0) < 1e-9), 0.0)
    assert hedge_atm < plain_atm


def test_iv_spread_filter_cache_sig_keeps_default_key():
    base = call_skew_cache_sig(universe="300")
    assert base == (
        "call_skew|u300|d0.3000|bud0.002500|nr1|dte5|thr0.0000|"
        "of0.000000|os0.000000|ff0.000000|fs0.000000|ftc0.0000|vb0"
    )
    assert call_skew_cache_sig(universe="300", iv_spread_filter_enabled=False, iv_spread_max=0.0) == base
    filtered = call_skew_cache_sig(
        universe="300", iv_spread_filter_enabled=True, iv_spread_max=0.0
    )
    other = call_skew_cache_sig(
        universe="300", iv_spread_filter_enabled=True, iv_spread_max=0.01
    )
    assert filtered.endswith("|isf1|ism0.000000")
    assert other.endswith("|isf1|ism0.010000")
    assert filtered != base and other != filtered
    # Hedge-open ignores the filter flag so it cannot collide with, or miss, the old hedge key.
    hedged = call_skew_cache_sig(universe="300", vega_hedge_open=True)
    assert (
        call_skew_cache_sig(
            universe="300",
            vega_hedge_open=True,
            iv_spread_filter_enabled=True,
            iv_spread_max=0.0,
        )
        == hedged
    )


def test_iv_spread_open_allowed_rules():
    ok, reason, spread = iv_spread_open_allowed(0.20, 0.22, 0.0)
    assert ok and reason == "open" and spread == pytest.approx(-0.02)
    blocked, reason, spread = iv_spread_open_allowed(0.22, 0.22, 0.0)
    assert not blocked and reason == "spread_ge_threshold" and spread == pytest.approx(0.0)
    blocked, reason, _ = iv_spread_open_allowed(0.23, 0.20, 0.02)
    assert not blocked and reason == "spread_ge_threshold"
    ok, reason, spread = iv_spread_open_allowed(0.21, 0.20, 0.02)
    assert ok and spread == pytest.approx(0.01)
    missing, reason, spread = iv_spread_open_allowed(float("nan"), 0.20, 0.0)
    assert not missing and reason == "missing_iv" and spread is None


def _skew_chain(dates, *, atm_iv: float, otm_iv: float) -> pd.DataFrame:
    day = _chain(expiry=dates[12], forward=4000.0, iv=atm_iv)
    day.loc[day["strike"] >= 4100.0, "iv"] = otm_iv
    return day


def test_filter_skips_when_spread_at_or_above_threshold_and_opens_below():
    dates = _weekday_dates("2024-01-02", 20)
    flat = _skew_chain(dates, atm_iv=0.22, otm_iv=0.22)
    rich_otm = _skew_chain(dates, atm_iv=0.20, otm_iv=0.22)
    plain = CallSkewEngine(universe="300")
    gated = CallSkewEngine(
        universe="300", iv_spread_filter_enabled=True, iv_spread_max=0.0
    )
    assert plain._open_vintage(dates[0], dates, flat, 100_000_000.0, 1.0, "plain") is not None
    assert gated._open_vintage(dates[0], dates, flat, 100_000_000.0, 1.0, "skip") is None
    assert gated._iv_filter_skips[-1]["reason"] == "spread_ge_threshold"
    opened = gated._open_vintage(dates[0], dates, rich_otm, 100_000_000.0, 1.0, "open")
    assert opened is not None
    assert gated._open_day_log[dates[0]]["opened"] == 1

    tighter = CallSkewEngine(
        universe="300", iv_spread_filter_enabled=True, iv_spread_max=-0.01
    )
    # spread = -0.02 < -0.01 → still opens; threshold -0.03 blocks the same chain.
    assert tighter._open_vintage(dates[0], dates, rich_otm, 100_000_000.0, 1.0, "t1") is not None
    blocked = CallSkewEngine(
        universe="300", iv_spread_filter_enabled=True, iv_spread_max=-0.03
    )
    assert blocked._open_vintage(dates[0], dates, rich_otm, 100_000_000.0, 1.0, "t2") is None


def test_filter_treats_missing_iv_as_no_open():
    dates = _weekday_dates("2024-01-02", 20)
    day = _skew_chain(dates, atm_iv=0.22, otm_iv=0.18)
    day.loc[(day["strike"] == 4000.0) & (day["cp"] == "C"), "iv"] = float("nan")
    eng = CallSkewEngine(universe="300", iv_spread_filter_enabled=True, iv_spread_max=0.0)
    assert eng._open_vintage(dates[0], dates, day, 100_000_000.0, 1.0, "miss") is None
    assert eng._iv_filter_skips[-1]["reason"] == "missing_iv"


def test_open_daily_attach_uses_engine_blotter_and_leaves_default_payload():
    from api.v1.qis_backtest import _attach_call_skew_open_daily

    payload = {
        "iv_history": {
            "dates": ["2024-01-02", "2024-01-03"],
            "call_skew_iv_spread": [-0.01, 0.02],
        },
        "trade_blotter": [
            {"trade_date": "2024-01-02", "action_type": "OPEN_NEW_VINTAGE"},
            {"trade_date": "2024-01-02", "action_type": "OPEN_NEW_VINTAGE"},
            {"trade_date": "2024-01-03", "action_type": "HEDGE"},
        ],
    }
    out = _attach_call_skew_open_daily(
        payload,
        strategy_id="qis_call_skew",
        src="x",
        cache_tenor="IO-IF",
        side_mode="call_skew",
        spread_mode="vega_neutral",
        signal_mode="k",
    )
    assert "call_skew_open_daily" not in payload
    daily = out["call_skew_open_daily"]
    assert daily["opened"] == [1, 0]
    assert daily["filtered"] == [0, 0]
    assert daily["spread"][0] == pytest.approx(-0.01)
    already = {"call_skew_open_daily": {"dates": ["2024-01-02"], "opened": [1], "filtered": [0]}}
    assert _attach_call_skew_open_daily(
        already,
        strategy_id="qis_call_skew",
        src="x",
        cache_tenor="IO-IF",
        side_mode="call_skew",
        spread_mode="vega_neutral",
        signal_mode="k",
    ) is already


def test_filter_disabled_matches_default_open_lots():
    dates = _weekday_dates("2024-01-02", 20)
    day = _skew_chain(dates, atm_iv=0.22, otm_iv=0.22)
    a = CallSkewEngine(universe="300")._open_vintage(
        dates[0], dates, day, 100_000_000.0, 1.0, "a"
    )
    b = CallSkewEngine(
        universe="300", iv_spread_filter_enabled=False, iv_spread_max=0.05
    )._open_vintage(dates[0], dates, day, 100_000_000.0, 1.0, "b")
    assert a is not None and b is not None
    assert [p.n for p in a.legs] == pytest.approx([p.n for p in b.legs])


@needs_vol_db
def test_filter_default_payload_unchanged_and_filtered_book_still_hedges():
    common = dict(universe="300", start_date="2024-01-02", end_date="2024-06-28")
    base = CallSkewEngine(**common).run()
    again = CallSkewEngine(**common, iv_spread_filter_enabled=False).run()
    assert base["params"]["signal_mode"] == again["params"]["signal_mode"]
    assert "iv_spread_filter_enabled" not in base["params"]
    assert "call_skew_open_daily" not in base
    assert [round(float(p["nav"]), 8) for p in base["nav"]] == [
        round(float(p["nav"]), 8) for p in again["nav"]
    ]

    eng = CallSkewEngine(
        **common, target_otm_delta=0.20, iv_spread_filter_enabled=True, iv_spread_max=0.0
    )
    filtered = eng.run()
    daily = filtered["call_skew_open_daily"]
    assert sum(daily["filtered"]) == filtered["summary"]["n_iv_spread_filtered"]
    assert sum(daily["opened"]) == filtered["summary"]["n_opens"]
    assert sum(daily["filtered"]) > 0
    skip_day = next(d for d, flag in zip(daily["dates"], daily["filtered"]) if flag)
    # A skipped day must not create a new vintage, while live legs and the futures hedge continue.
    blotter = filtered.get("trade_blotter") or []
    opens = [
        r
        for r in blotter
        if str(r.get("trade_date") or "")[:10] == skip_day
        and str(r.get("action_type") or "") == "OPEN_NEW_VINTAGE"
    ]
    assert opens == []
    ledger = filtered.get("position_pnl_ledger") or []
    day_rows = [r for r in ledger if str(r.get("trade_date") or "")[:10] == skip_day]
    assert day_rows, "filtered day should still mark the live book"
    assert any("IF" in str(r.get("ticker") or "") for r in day_rows)
    hedges = [
        r
        for r in blotter
        if str(r.get("trade_date") or "")[:10] == skip_day
        and "HEDGE" in str(r.get("action_type") or "")
    ]
    assert hedges, "EOD delta hedge should still run on a filtered day"
