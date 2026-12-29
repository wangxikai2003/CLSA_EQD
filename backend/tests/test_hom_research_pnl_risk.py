"""Execution, P&L reconciliation, causality and risk tests."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from engine.hom_research import analytics, construction, execution, moments, pricing, risk
from engine.hom_research.attribution import ATTR_KEYS, attribute
from engine.hom_research.backtest import Backtest
from engine.hom_research.data import MarketData
from test_hom_research_support import make_cfg, synthetic_frames


@pytest.fixture(scope="module")
def frames():
    return synthetic_frames(n_days=40)


@pytest.fixture(scope="module")
def mkt(frames):
    return MarketData("300", *frames)


def run(cfg, mkt, **kw):
    kw.setdefault("record_positions", False)
    return Backtest(cfg, mkt, **kw).run()


@pytest.fixture(scope="module")
def base(mkt):
    return run(make_cfg(costs={"close_cost_per_lot": 5.0}), mkt, record_positions=True)


def test_15_costs_recorded_by_component(base, mkt):
    d = base["daily"]
    legs = base["legs"]
    cfg = make_cfg(costs={"close_cost_per_lot": 5.0})
    c = cfg["costs"]
    opened = legs.lots.abs().sum()
    closed = legs[legs.exit_date_actual.notna()].lots.abs().sum()
    assert d.cost_option_fee.sum() == pytest.approx((opened + closed) * c["option_fee_per_lot"])
    assert d.cost_close.sum() == pytest.approx(closed * 5.0)
    for k in execution.COST_KEYS:
        assert d[k].sum() > 0, k
    np.testing.assert_allclose(d[list(execution.COST_KEYS)].sum(axis=1), d.total_cost)
    # The first day's opening cost is inside NAV and the return.
    assert d.total_cost.iloc[0] > 0
    assert d.ret.iloc[0] == pytest.approx(-d.total_cost.iloc[0] / 1e8)
    zero = run(make_cfg(costs={"cost_multiplier": 0.0}), mkt)["daily"]
    assert zero.total_cost.sum() == 0
    double = run(make_cfg(costs={"cost_multiplier": 2.0}), mkt)["daily"]
    single = run(make_cfg(), mkt)["daily"]
    for k in ("cost_option_fee", "cost_futures_fee", "cost_futures_slippage", "cost_roll"):
        assert double[k].sum() == pytest.approx(2 * single[k].sum())
    assert double.cost_option_spread.sum() > 1.5 * single.cost_option_spread.sum()


def test_16_bid_ask_fills(frames):
    opt, sp, fut = frames
    opt = opt.assign(bid=opt.mid_price - 0.5, ask=opt.mid_price + 0.7)
    opt.loc[opt.bid <= 0, ["bid", "ask"]] = np.nan
    m = MarketData("300", opt, sp, fut)
    res = run(make_cfg(execution={"mode": "bid_ask"}), m)
    legs = res["legs"]
    buy, sell = legs[legs.lots > 0], legs[legs.lots < 0]
    np.testing.assert_allclose(buy.entry_price, buy.entry_mark + 0.7)
    np.testing.assert_allclose(sell.entry_price, sell.entry_mark - 0.5)
    assert not legs.entry_estimated.any()
    closed = buy[buy.exit_date_actual.notna() & (buy.exit_mark > 0.5)]
    assert len(closed)
    np.testing.assert_allclose(closed.exit_price, closed.exit_mark - 0.5)
    assert res["daily"].cost_option_slippage.sum() == 0
    cons = run(make_cfg(execution={"mode": "conservative"}), m)["legs"]
    cb = cons[cons.lots > 0]
    assert (cb.entry_price > cb.entry_mark + 0.7).all()

    est = run(make_cfg(execution={"mode": "bid_ask"}), MarketData("300", frames[0], sp, fut))["legs"]
    assert est.entry_estimated.all()
    e = est[est.lots > 0]
    assert (e.entry_price > e.entry_mark).all()


def test_17_pnl_reconciliation(base, mkt):
    d, legs, vins, pos = base["daily"], base["legs"], base["vintages"], base["positions"]
    np.testing.assert_allclose(d.net_pnl, d.option_mtm + d.futures_mtm - d.fees - d.spread_slippage)
    np.testing.assert_allclose(d[list(ATTR_KEYS)].sum(axis=1), d.option_mtm, atol=1e-6)
    assert np.allclose(d.nav.iloc[-1], 1e8 + d.net_pnl.sum())
    assert legs.option_mtm.sum() == pytest.approx(d.option_mtm.sum())
    assert vins.option_mtm.sum() == pytest.approx(d.option_mtm.sum())
    assert legs.total_cost.sum() == pytest.approx(d[list(execution.COST_KEYS[:4])].to_numpy().sum())
    by_leg = pos.groupby("leg").daily_pnl.sum()
    np.testing.assert_allclose(by_leg.values, legs.set_index("leg").loc[by_leg.index.astype(int)].option_mtm)
    np.testing.assert_allclose(legs.realized_pnl + legs.unrealized_pnl, legs.option_mtm)
    summary = analytics.attribution_summary(base)
    assert abs(summary["accounting"]["check_error"]) < 1e-4
    assert summary["residual_share"] < 0.01


def test_attribution_isolates_shocks():
    K = np.array([3900.0]); C = np.array([False])
    F0, F1 = np.array([4000.0]), np.array([3950.0])
    d0, d1 = np.array([30.0]), np.array([29.0])
    iv0, iv1 = np.array([0.20]), np.array([0.22])
    r = np.array([0.02])
    p0 = pricing.price(F0, K, d0, iv0, r, C)
    p1 = pricing.price(F1, K, d1, iv1, r, C)
    a = attribute(qty_mult=np.array([100.0]), K=K, is_call=C, F0=F0, d0=d0, iv0=iv0, r0=r, mark0=p0,
                  F1=F1, d1=d1, iv1=iv1, r1=r, mark1=p1, d_atm=np.array([0.02]), d_slope=np.array([0.0]),
                  settled=np.array([False]), reliable=np.array([True]), stale=np.array([False]))
    assert a["attr_theta"][0] < 0 and a["attr_delta"][0] > 0 and a["attr_vega"][0] > 0
    assert a["attr_surface"][0] == pytest.approx(0, abs=1e-6)
    assert a["attr_residual"][0] == pytest.approx(0, abs=1e-6)


def test_18_no_lookahead(frames):
    opt, sp, fut = frames
    cut = sp.index[25]
    full = MarketData("300", opt, sp, fut)
    past = MarketData("300", opt[opt.trade_date <= cut], sp[sp.index <= cut], fut[fut.trade_date <= cut])
    for method in ("liquidity_adjusted", "theoretical_moment"):
        cfg = make_cfg(construction={"weight_method": method})
        a, b = run(cfg, full), run(cfg, past)
        n = len(b["daily"])
        np.testing.assert_allclose(a["daily"].net_pnl.iloc[:n], b["daily"].net_pnl, atol=1e-6)
        la = a["legs"][a["legs"].open_date <= cut]
        np.testing.assert_allclose(la.lots.values, b["legs"].lots.values)
        assert list(la.contract) == list(b["legs"].contract)
    cfg = make_cfg()
    ma, _ = construction.build_tradable_mask(full, cfg)
    mb, _ = construction.build_tradable_mask(past, cfg)
    np.testing.assert_array_equal(ma[: past.n_rows], mb)
    np.testing.assert_allclose(full.avg_volume(5)[: past.n_rows], past.avg_volume(5))
    ra, rb = moments.reference_series(full), moments.reference_series(past)
    k = len(rb)
    pd.testing.assert_frame_equal(ra.iloc[:k], rb, check_freq=False)
    fa, fb = analytics.regime_flags(full, ra), analytics.regime_flags(past, rb)
    pd.testing.assert_frame_equal(fa.iloc[:k], fb)
    # M3 uses the previous day's implied variance.
    row = ra.iloc[10]
    assert row.m3 == pytest.approx(row.log_ret ** 3 / ra.ivar_daily.iloc[9] ** 1.5)


def test_execution_lag_uses_next_day(mkt):
    res = run(make_cfg(execution={"lag_days": 1}), mkt)
    v = res["vintages"]
    for s, o in zip(v.signal_date, v.open_date):
        assert mkt.date_idx[o] == mkt.date_idx[s] + 1
    leg = res["legs"].iloc[0]
    row = mkt.lookup(mkt.date_idx[leg.open_date], np.array([mkt.code_index[leg.contract]]))[0]
    assert leg.entry_mark == mkt.px[row]


def _book(n):
    F, K, days, iv, r = (np.array([x]) for x in (4000.0, 3800.0, 30.0, 0.2, 0.02))
    C = np.array([False])
    g = pricing.greeks(F, K, days, iv, r, C)
    return {"n": np.array([n]), "m": np.array([100.0]), "F": F, "K": K, "days": days, "iv": iv, "r": r,
            "mark": g["price"], "delta": g["delta"], "gamma": g["gamma"], "vega": g["vega"],
            "theta": g["theta"], "is_call": C, "side": np.array([risk.SIDE_PUT])}


def test_19_stress_revalues_actual_positions(base):
    sc = risk.scenarios(make_cfg()["stress"])
    names = [s["name"] for s in sc]
    for k in ("spot_-20%", "spot_-10%", "spot_-5%", "spot_+5%", "spot_+10%", "spot_+20%", "iv_up",
              "put_skew_steepener", "put_skew_flattener", "call_wing_up", "term_twist_up_front", "gap_down"):
        assert k in names
    long_b, short_b = _book(10.0), _book(-10.0)
    a = risk.stress(long_b, sc)
    b = risk.stress(short_b, sc)
    np.testing.assert_allclose(a, -b)
    i = names.index("spot_-10%")
    exp = 1000 * float(pricing.price(3600.0, 3800.0, 30.0, 0.2, 0.02, False) - pricing.price(4000.0, 3800.0, 30.0, 0.2, 0.02, False))
    assert a[i] == pytest.approx(exp)
    h = risk.stress(short_b, sc, fut_qty=-2.0, fut_px=4000.0, m_fut=300.0)
    assert h[i] - b[i] == pytest.approx(-2.0 * 300 * 4000 * -0.10)
    assert len(base["stress"]) > 1 and (base["daily"].max_utilisation >= 0).all()


def test_limits_scale_new_vintage_proportionally(mkt):
    free = run(make_cfg(risk={"enabled": False}, construction={"round_lots": False},
                        filters={"enabled": False}), mkt)
    per = free["vintages"].entry_gross_notional.iloc[0] / 1e8
    cfg = make_cfg(risk={"max_gross_notional": per / 2}, construction={"round_lots": False},
                   filters={"enabled": False})
    lim = run(cfg, mkt)
    a, b = free["legs"][free["legs"].vid == 0], lim["legs"][lim["legs"].vid == 0]
    np.testing.assert_allclose(b.lots.values, a.lots.values / 2)
    assert lim["risk_log"][0]["limit"] == "max_gross_notional"


def test_loss_guard_pauses_and_liquidates(mkt):
    every = {"daily_loss_limit": 1e-9, "pause_days": 3}
    res = run(make_cfg("kurtosis", risk=every), mkt)
    assert res["daily"].open_paused.any()
    assert (res["daily"][res["daily"].open_paused].vintages_open == 0).all()
    assert "emergency_liquidation" not in set(res["legs"].exit_reason)
    liq = run(make_cfg("kurtosis", risk={"emergency_liquidation": True, "emergency_daily_loss": 1e-9}), mkt)
    assert "emergency_liquidation" in set(liq["legs"].exit_reason)


def test_unreliable_iv_marks_to_close(frames, mkt):
    base = run(make_cfg(), mkt)
    leg = base["legs"].iloc[0]
    opt, sp, fut = frames
    opt = opt.copy()
    hit = (opt.wind_code == leg.contract) & (opt.trade_date == mkt.dates[1])
    opt.loc[hit, "iv"] = np.nan
    m = MarketData("300", opt, sp, fut)
    res = run(make_cfg(), m, record_positions=True)
    p = res["positions"]
    row = p[(p.leg == 0) & (p.date_i == 1)].iloc[0]
    assert row.mark == pytest.approx(opt.loc[hit, "mid_price"].iloc[0])
    assert np.isfinite(row.raw_delta) and row.raw_delta != 0
    assert np.isfinite(res["daily"].nav).all()
