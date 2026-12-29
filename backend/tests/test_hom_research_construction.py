"""Construction, weighting and data-handling tests."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from engine.hom_research import KURTOSIS_ID, SKEWNESS_ID
from engine.hom_research import construction as C
from engine.hom_research import moments, pricing
from engine.hom_research.backtest import Backtest, run_experiment
from engine.hom_research.config import KURT_WEIGHTS, SKEW_WEIGHTS, SIZING_MODES, build_config, config_hash
from engine.hom_research.data import MarketData
from test_hom_research_support import make_cfg, synthetic_frames


@pytest.fixture(scope="module")
def frames():
    return synthetic_frames(n_days=30)


@pytest.fixture(scope="module")
def mkt(frames):
    return MarketData("300", *frames)


def run(cfg, mkt, **kw):
    kw.setdefault("record_positions", False)
    return Backtest(cfg, mkt, **kw).run()


def test_01_strategies_run_independently(mkt):
    s = run(make_cfg("skewness"), mkt)
    k = run(make_cfg("kurtosis"), mkt)
    assert set(s["vintages"].strategy_id) == {SKEWNESS_ID}
    assert set(k["vintages"].strategy_id) == {KURTOSIS_ID}
    assert s["vintages"].vintage_id.str.startswith("skew-").all()
    assert k["vintages"].vintage_id.str.startswith("kurt-").all()
    assert config_hash(make_cfg("skewness")) != config_hash(make_cfg("kurtosis"))
    # Re-running skewness after kurtosis is unchanged.
    s2 = run(make_cfg("skewness"), mkt)
    np.testing.assert_array_equal(s["daily"].nav.values, s2["daily"].nav.values)
    with pytest.raises(ValueError):
        build_config("skewness", {"construction": {"weight_method": "tail_delta"}})


@pytest.mark.parametrize("strategy,expected", [
    ("skewness", {"P": -1, "C": 1}),
    ("kurtosis", {"P": 1, "C": 1}),
])
def test_02_long_short_direction(mkt, strategy, expected):
    kw = dict(risk={"enabled": False}, execution={"mode": "mid"}, hedge={"enabled": False})
    lo = run(make_cfg(strategy, direction="long", **kw), mkt)
    sh = run(make_cfg(strategy, direction="short", **kw), mkt)
    for cp, sign in expected.items():
        legs = lo["legs"][lo["legs"].cp == cp]
        assert (np.sign(legs.lots) == sign).all() and len(legs)
    np.testing.assert_allclose(sh["legs"].lots.values, -lo["legs"].lots.values)
    np.testing.assert_allclose(sh["legs"].option_mtm.values, -lo["legs"].option_mtm.values)
    assert (lo["vintages"].moment_exposure > 0).all() and (sh["vintages"].moment_exposure < 0).all()


def test_atm_leg_options(mkt):
    on = {"construction": {"buckets": {"atm": {"enabled": True}}}, "risk": {"enabled": False}}
    k = run(make_cfg("kurtosis", **on), mkt)["legs"]
    assert (k[k.bucket == "atm"].lots > 0).all() and (k.bucket == "atm").any()
    s = run(make_cfg("skewness", **on), mkt)["legs"]
    assert (s[s.bucket == "atm"].lots > 0).all()


def test_07_runs_without_one_day_options(mkt):
    mins = [min(mkt.calendar.dte(mkt.dates[i], e) for e in mkt.chains[i]) for i in range(len(mkt.dates))]
    res = run(make_cfg("kurtosis", lifecycle={"min_dte": 8}), mkt)
    assert res["vintages"].entry_dte.min() >= 8
    default = run(make_cfg("skewness"), mkt)
    assert default["vintages"].entry_dte.min() >= 5 and max(mins) > 5
    assert len(default["vintages"]) == len(mkt.dates)


def _drop_first_pick(frames, mkt, mutate):
    base = run(make_cfg(), mkt)
    leg = base["legs"][(base["legs"].vid == 0) & (base["legs"].bucket == "otm_put")].iloc[0]
    opt, sp, fut = frames
    opt = opt.copy()
    hit = (opt.wind_code == leg.contract) & (opt.trade_date == leg.open_date)
    opt = mutate(opt, hit)
    return leg, MarketData("300", opt, sp, fut)


def test_08_missing_strike_follows_config(frames, mkt):
    def illiquid(opt, hit):
        opt.loc[hit, "volume"] = 0.0
        return opt

    leg, m2 = _drop_first_pick(frames, mkt, illiquid)
    skip = run(make_cfg(construction={"missing_strike_mode": "skip"}), m2)
    first = skip["legs"][skip["legs"].vid == 0]
    assert "otm_put" not in set(first.bucket)
    log = pd.DataFrame(skip["selection_log"])
    row = log[(log.date == leg.open_date) & (log.bucket == "otm_put")].iloc[0]
    assert row.status == "skipped" and row.reason == "not_tradable"

    near = run(make_cfg(construction={"missing_strike_mode": "nearest"}), m2)
    first = near["legs"][near["legs"].vid == 0]
    sub = first[first.bucket == "otm_put"].iloc[0]
    assert sub.contract != leg.contract and sub.contract in m2.code_index
    log = pd.DataFrame(near["selection_log"])
    row = log[(log.date == leg.open_date) & (log.bucket == "otm_put")].iloc[0]
    assert row.status == "substituted" and np.isfinite(row.error) and row.error <= 0.08

    tight = run(make_cfg(construction={"missing_strike_mode": "nearest", "delta_tolerance": 1e-6}), m2)
    log = pd.DataFrame(tight["selection_log"])
    assert (log.reason == "none_within_tolerance").any()


def test_09_no_fill_without_quote(frames, mkt):
    def blank(opt, hit):
        opt.loc[hit, "mid_price"] = np.nan
        return opt

    leg, m2 = _drop_first_pick(frames, mkt, blank)
    res = run(make_cfg(construction={"missing_strike_mode": "skip"}, filters={"enabled": False}), m2)
    legs = res["legs"]
    assert not ((legs.contract == leg.contract) & (legs.open_date == leg.open_date)).any()
    log = pd.DataFrame(res["selection_log"])
    assert "missing_quote" in set(log.reason)

    # A lagged order whose contract has no quote on the execution day is dropped.
    opt, sp, fut = frames
    opt = opt.copy()
    nxt = mkt.dates[1]
    opt.loc[(opt.wind_code == leg.contract) & (opt.trade_date == nxt), "mid_price"] = np.nan
    m3 = MarketData("300", opt, sp, fut)
    lagged = run(make_cfg(execution={"lag_days": 1}), m3)["legs"]
    assert not ((lagged.contract == leg.contract) & (lagged.open_date == nxt)).any()


def test_missing_quote_while_held_is_flagged(frames, mkt):
    base = run(make_cfg(), mkt)
    leg = base["legs"].iloc[0]
    opt, sp, fut = frames
    gap = mkt.dates[2]
    opt = opt[~((opt.wind_code == leg.contract) & (opt.trade_date == gap))]
    res = run(make_cfg(), MarketData("300", opt, sp, fut), record_positions=True)
    assert res["diagnostics"]["stale_mark_leg_days"] >= 1
    p = res["positions"]
    assert (p[(p.date_i == 2) & (p.leg == 0)].daily_pnl == 0).all()


def test_10_multiplier(frames, mkt):
    m2 = MarketData("300", *frames, m_opt=200.0)
    kw = dict(construction={"round_lots": False}, risk={"enabled": False}, filters={"enabled": False},
              execution={"mode": "mid"}, hedge={"enabled": False}, costs={"cost_multiplier": 0.0})
    a, b = run(make_cfg(**kw), mkt), run(make_cfg(**kw), m2)
    assert (b["legs"].multiplier == 200).all()
    np.testing.assert_allclose(b["legs"].lots.values * 2, a["legs"].lots.values)
    np.testing.assert_allclose(b["daily"].option_mtm.values, a["daily"].option_mtm.values, atol=1e-6)
    given = {mkt.dates[0]: {"codes": [a["legs"].contract.iloc[0]], "lots": [3.0]}}
    g1 = run(make_cfg(**kw), mkt, leg_provider=given.get)["daily"].option_mtm.sum()
    g2 = run(make_cfg(**kw), m2, leg_provider=given.get)["daily"].option_mtm.sum()
    assert g2 == pytest.approx(2 * g1)


def _weights(mkt, cfg):
    ch_e, _ = C.pick_expiry(mkt, 0, mkt.calendar, cfg, C.expiry_bands(cfg)[0])
    ch = mkt.chains[0][ch_e]
    mask, _ = C.build_tradable_mask(mkt, cfg)
    spec = C.get_spec(cfg["strategy_id"])
    return ch, C.actual_proposal(mkt, ch, cfg, spec, mask, 1 / 14, 1e8, [], mkt.dates[0])


@pytest.mark.parametrize("strategy,methods", [("skewness", SKEW_WEIGHTS), ("kurtosis", KURT_WEIGHTS)])
def test_weight_methods_are_distinct(mkt, strategy, methods):
    seen = []
    for m in methods:
        cfg = make_cfg(strategy, construction={"weight_method": m})
        ch, p = _weights(mkt, cfg)
        vega = np.abs(p.lots) * mkt.vega[p.rows] / 100 * 100
        assert vega.sum() == pytest.approx(cfg["budget"]["vega_budget_frac"] * 1e8 / 14)
        seen.append(tuple(np.round(p.lots, 4)))
    assert len(set(seen)) == len(methods)


def test_weight_definitions(mkt):
    cfg = make_cfg(construction={"weight_method": "vega_normalized"})
    _, p = _weights(mkt, cfg)
    v = np.abs(p.lots * mkt.vega[p.rows] / 100 * 100)
    np.testing.assert_allclose(v, v[0])
    cfg = make_cfg(construction={"weight_method": "dollar_notional"})
    _, p = _weights(mkt, cfg)
    n = np.abs(p.lots * 100 * mkt.F[p.rows])
    np.testing.assert_allclose(n, n[0])
    cfg = make_cfg(construction={"weight_method": "delta_moneyness"})
    _, p = _weights(mkt, cfg)
    dd = np.abs(p.lots * mkt.delta[p.rows] * 100 * mkt.F[p.rows])
    np.testing.assert_allclose(dd, dd[0])


def test_moment_kernels():
    x = np.array([-0.1, 0.1])
    K = 100 * np.exp(x)
    w3 = moments.moment_weight(3, K, 100.0, 1.0)
    np.testing.assert_allclose(w3, 3 / K ** 2 * (2 * x - x ** 2))
    w4 = moments.moment_weight(4, K, 100.0, 1.0)
    np.testing.assert_allclose(w4, 4 / K ** 2 * (3 * x ** 2 - x ** 3))
    np.testing.assert_allclose(moments.delta_k(np.array([90.0, 100.0, 120.0])), [10, 15, 20])
    # On a fine grid the kernels replicate x^3 and x^4.
    S = np.linspace(20, 500, 48001)
    dK = moments.delta_k(S)
    ST = 85.0
    payoff = np.where(S < 100, np.maximum(S - ST, 0), np.maximum(ST - S, 0))
    x_t = np.log(ST / 100)
    for order in (3, 4):
        w = moments.moment_weight(order, S, 100.0, dK)
        assert np.sum(w * payoff) == pytest.approx(x_t ** order, rel=1e-2)


@pytest.mark.parametrize("mode", SIZING_MODES)
def test_sizing_modes(mkt, mode):
    cfg = make_cfg("kurtosis", construction={"sizing_mode": mode})
    ch, p = _weights(mkt, cfg)
    b = cfg["budget"]
    if mode == "moment":
        assert abs(p.moment_exposure) == pytest.approx(b["moment_budget_frac"] * 1e8 / 14)
    elif mode == "dollar_notional":
        assert (np.abs(p.lots) * 100 * mkt.F[p.rows]).sum() == pytest.approx(b["notional_budget_frac"] * 1e8 / 14)
    elif mode == "bucket_risk":
        rb = C._stress_per_lot(mkt, p.rows, C.leg_sides(p.buckets))
        assert (np.abs(p.lots) * rb).sum() == pytest.approx(b["bucket_risk_budget_frac"] * 1e8 / 14)
    else:
        assert (np.abs(p.lots) * mkt.vega[p.rows]).sum() == pytest.approx(b["vega_budget_frac"] * 1e8 / 14)


def test_theoretical_portfolio_uses_full_grid(mkt):
    cfg = make_cfg("skewness")
    t = run(cfg, mkt, theoretical=True)
    legs = t["legs"][t["legs"].vid == 0]
    assert len(legs) > 6
    assert (legs[legs.cp == "P"].lots < 0).all() and (legs[legs.cp == "C"].lots > 0).all()
    assert not np.allclose(legs.lots, np.round(legs.lots))


def test_moneyness_selection_and_leg_cap(mkt):
    cfg = make_cfg(construction={"selection_mode": "moneyness", "max_legs": 4,
                                 "buckets": {"otm_put": {"n_contracts": 2}, "otm_call": {"n_contracts": 2}}})
    res = run(cfg, mkt)
    assert res["vintages"].n_legs.max() <= 4
    assert any(r["status"] == "capped" for r in res["selection_log"])


def test_quality_flags_and_filter(frames):
    opt, sp, fut = frames
    opt = opt.copy()
    opt.loc[0, "iv"] = 2.5
    opt.loc[1, "strike"] = -1
    m = MarketData("300", opt, sp, fut)
    assert m.invalid_contracts == 1
    mask, stats = C.build_tradable_mask(m, make_cfg())
    assert stats["abnormal_iv"] >= 1 and stats["stale_iv"] >= 1
    i = m.code_index[frames[0].loc[0, "wind_code"]]
    assert not mask[m.lookup(0, np.array([i]))[0]]


def test_dual_pricing_matches_scalar():
    from engine.option_tc_iv import black76_price_dual, black76_vega_dual

    for cp, c in (("C", True), ("P", False)):
        g = pricing.greeks(4000.0, 3900.0, 25, 0.2, 0.02, c)
        assert float(g["price"]) == pytest.approx(black76_price_dual(4000.0, 3900.0, 25, 0.2, 0.02, cp))
        assert float(g["vega"]) == pytest.approx(black76_vega_dual(4000.0, 3900.0, 25, 0.2, 0.02, cp))
    iv = pricing.implied_vol(pricing.price(4000.0, 3900.0, 25, 0.23, 0.02, False), 4000.0, 3900.0, 25, 0.02, False)
    assert float(iv) == pytest.approx(0.23, abs=1e-6)


def test_full_summary_is_serialisable(mkt):
    import json

    cfg = make_cfg("kurtosis", output={"run_theoretical": True})
    s = run_experiment(cfg, market=mkt)["summary"]
    json.dumps(s, allow_nan=False)
    assert s["execution"]["estimated"] is True and s["theoretical"] is not None
    assert len(s["regimes"]) == 10
    for k in ("m3", "m4", "ivar_daily", "implied_skew", "implied_kurt", "risk_reversal", "stat_skew_60d"):
        assert k in s["reference"]
