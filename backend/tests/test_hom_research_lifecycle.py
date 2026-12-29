"""Vintage lifecycle and hedge parity with Call Skew."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from engine.call_skew_strategy import CallSkewEngine
from engine.csi300_vol_rv_strategy import futures_expiry_by_code, trading_days_to_expiry
from engine.hom_research.backtest import Backtest
from engine.hom_research.data import Calendar, MarketData
from engine.hom_research.hedging import hedge_decision, round_to_unit
from test_hom_research_support import make_cfg, synthetic_frames


@pytest.fixture(scope="module")
def frames():
    return synthetic_frames(n_days=75)


@pytest.fixture(scope="module")
def mkt(frames):
    return MarketData("300", *frames)


@pytest.fixture(scope="module")
def base(mkt):
    return Backtest(make_cfg(), mkt).run()


def test_03_opens_every_day(base, mkt):
    d = base["daily"]
    assert (d["vintages_open"] == 1).all()
    assert base["vintages"]["vintage_id"].is_unique


def test_04_overlapping_positions(base):
    d = base["daily"]
    assert d["vintages_live"].max() > 10
    p = base["positions"]
    legs = base["legs"].set_index("leg")
    day = p[p.date_i == 20]
    assert legs.loc[day.leg.astype(int), "vintage_id"].nunique() > 5


@pytest.mark.parametrize("n_roll", [1, 3])
def test_05_exit_n_roll_before_expiry(mkt, n_roll):
    cfg = make_cfg(lifecycle={"n_roll": n_roll}, execution={"mode": "mid"})
    res = Backtest(cfg, mkt, record_positions=False, do_attribution=False).run()
    v = res["vintages"].dropna(subset=["closed_on"])
    assert len(v) > 20
    assert (v["closed_on"] == v["exit_date"]).all()
    cal = mkt.calendar.dates
    for e, x in zip(v["expiry"], v["exit_date"]):
        assert trading_days_to_expiry(cal, x, e) == n_roll
        prev = cal[cal.index(x) - 1]
        assert trading_days_to_expiry(cal, prev, e) == n_roll + 1


def test_06_new_vintages_leave_old_ones_untouched(base, mkt):
    legs, pos = base["legs"], base["positions"]
    first = base["vintages"].iloc[0]
    ids = legs.loc[legs.vintage_id == first.vintage_id, "leg"]
    held = pos[pos.leg.isin(ids)]
    expected = mkt.date_idx[first.exit_date] - mkt.date_idx[first.open_date] + 1
    assert (held.groupby("leg").size() == expected).all()
    merged = held.merge(legs, on="leg")
    np.testing.assert_allclose(merged.market_value, merged.mark * merged.lots * merged.multiplier)

    # Opening less often leaves the first vintage identical when risk is off.
    loose = {"risk": {"enabled": False}, "execution": {"mode": "mid"}}
    a = Backtest(make_cfg(**loose), mkt, record_positions=False, do_attribution=False).run()
    b = Backtest(make_cfg(lifecycle={"open_every_n_days": 5}, budget={"expected_vintages": 14}, **loose), mkt,
                 record_positions=False, do_attribution=False).run()
    la = a["legs"][a["legs"].vid == 0]
    lb = b["legs"][b["legs"].vid == 0]
    np.testing.assert_allclose(la.lots.values, lb.lots.values)
    np.testing.assert_allclose(la.option_mtm.values, lb.option_mtm.values)


def test_11_greeks_aggregate(base):
    d, p = base["daily"], base["positions"]
    # Positions closed today are recorded but no longer in the end-of-day book.
    legs = base["legs"].set_index("leg")
    closing = legs.loc[p.leg.astype(int), "exit_date_actual"].values
    i = 30
    day = p[(p.date_i == i) & (closing != d.date.iloc[i])]
    for c in ("gamma", "vega", "theta"):
        assert day[c].sum() == pytest.approx(d[c].iloc[i])
    assert d.vega.iloc[i] == pytest.approx(d.put_wing_vega.iloc[i] + d.call_wing_vega.iloc[i] + d.atm_vega.iloc[i])


def test_12_portfolio_dollar_delta(base, mkt):
    d, p, legs = base["daily"], base["positions"], base["legs"]
    i = 25
    closing = legs.set_index("leg").loc[p.leg.astype(int), "exit_date_actual"].values
    day = p[(p.date_i == i) & (closing != d.date.iloc[i])].merge(legs, on="leg")
    dd = (day.lots * day.raw_delta * day.multiplier * day.F).sum()
    row = d.iloc[i]
    assert row.option_dollar_delta == pytest.approx(dd)
    assert row.hedge_target == pytest.approx(-dd / (mkt.m_fut * row.hedge_price))
    assert row.futures_dollar_delta == pytest.approx(row.hedge_qty * mkt.m_fut * row.hedge_price)
    assert row.net_dollar_delta == pytest.approx(row.option_dollar_delta + row.futures_dollar_delta)


def test_13_futures_rounding(base, mkt):
    q = base["daily"]["hedge_qty"].values
    assert np.allclose(q, np.round(q))
    assert np.abs(q - base["daily"]["hedge_target"].values).max() <= 0.5 + 1e-9
    assert round_to_unit(7.4, 5) == 5 and round_to_unit(-7.6, 5) == -10
    h = {"enabled": True, "round_lots": True, "lot_unit": 1.0, "min_trade_unit": 3.0, "hedge_ratio": 1.0}
    # Target is 1.2e7/1.2e6 = -10; held -8 is within the minimum trade size.
    assert hedge_decision(h, 1.2e7, "IF", 4000.0, 300.0, "IF", -8.0, True)[:2] == ("IF", -8.0)
    assert hedge_decision(h, 1.2e7, "IF", 4000.0, 300.0, "IF", -5.0, True)[:2] == ("IF", -10.0)
    off = Backtest(make_cfg(hedge={"enabled": False}), mkt, record_positions=False, do_attribution=False).run()
    assert (off["daily"].hedge_qty == 0).all() and off["daily"].futures_mtm.sum() == 0


def test_14_futures_roll(base, mkt):
    d = base["daily"]
    rolls = d[d.hedge_roll]
    assert len(rolls) >= 2
    for _, r in rolls.iterrows():
        old = r.hedge_prev_contract
        assert old != r.hedge_contract
        assert trading_days_to_expiry(mkt.calendar.dates, r.date, mkt.fut_expiry[old]) <= 1
        assert r.futures_traded == pytest.approx(abs(r.hedge_prev_qty) + abs(r.hedge_qty))
        assert r.cost_roll > 0


def _call_skew(frames, n_roll=1):
    opt, sp, fut = frames
    eng = CallSkewEngine(universe="300", n_roll=n_roll)
    eng._fut_expiry = futures_expiry_by_code(fut, "IF")
    opt_by = {d: g.copy() for d, g in opt.groupby("trade_date")}
    fut_by = eng._fut_map(fut)
    dates = sorted(set(opt_by) & set(sp.index) & set(fut_by))
    opened = {}
    orig = eng._open_vintage

    def spy(*a, **k):
        v = orig(*a, **k)
        if v is not None:
            opened[v.open_date] = {"codes": [p.wind_code for p in v.legs], "lots": [p.n for p in v.legs],
                                   "exit": v.exit_date, "expiry": v.short_expiry}
        return v

    eng._open_vintage = spy
    out = eng._simulate_book(label="t", dates=dates, opt_by_day=opt_by, fut_by_day=fut_by, spot=sp,
                             use_dynamic_leverage=False, flatten_long=True, premium_hist_seed=[],
                             record_holdings=True)
    hold = pd.DataFrame(eng._holdings_rows)
    return opened, hold, out, dates


@pytest.mark.parametrize("n_roll", [1, 2])
def test_lifecycle_parity_with_call_skew(frames, mkt, n_roll):
    opened, hold, out, dates = _call_skew(frames, n_roll)
    cfg = make_cfg(compat={"call_skew_mode": True}, execution={"mode": "mid"}, risk={"enabled": False},
                   lifecycle={"n_roll": n_roll})
    bt = Backtest(cfg, mkt, record_positions=False, do_attribution=False, leg_provider=opened.get)
    res = bt.run()
    v = res["vintages"]
    assert list(v.open_date) == sorted(opened)
    assert [opened[d]["exit"] for d in v.open_date] == list(v.exit_date)

    cal = Calendar(dates)
    for dte_day in dates[::7]:
        exps = list(mkt.chains[mkt.date_idx[dte_day]])
        if dte_day in opened:
            assert cal.select_expiry(exps, dte_day, 5) == opened[dte_day]["expiry"]

    fut = hold[hold.instrument == "future"].set_index("trade_date")
    for r in res["daily"].itertuples():
        if r.date in fut.index:
            assert r.hedge_contract == fut.loc[r.date, "wind_code"]
            assert r.hedge_qty == pytest.approx(fut.loc[r.date, "qty"], rel=1e-9, abs=1e-9)
        else:
            assert r.hedge_qty == 0
    ref = pd.DataFrame(out["rows"])
    np.testing.assert_allclose(res["daily"].option_mtm, ref.short_option_pnl + ref.long_option_pnl, atol=1e-4)
    np.testing.assert_allclose(res["daily"].futures_mtm, ref.futures_hedge_pnl, atol=1e-4)
    assert list(res["daily"].vintages_live) == list(ref.n_vintages)


def test_full_calendar_removes_end_of_sample_exit(frames, mkt):
    end = mkt.dates[40]
    short = Backtest(make_cfg(start_date=mkt.dates[0], end_date=end), mkt, record_positions=False,
                     do_attribution=False).run()["vintages"]
    full = Backtest(make_cfg(), mkt, record_positions=False, do_attribution=False).run()["vintages"]
    m = short.merge(full, on="open_date")
    assert (m.exit_date_x == m.exit_date_y).all() and len(m) == len(short)
    last = full.iloc[-1]
    assert last.exit_estimated_calendar is True or last.exit_date > mkt.dates[-1]
    assert last.exit_date > last.open_date


def test_multiple_dte_bands_exit_independently(mkt):
    bands = [{"min_dte": 5, "max_dte": 25, "share": 0.6}, {"min_dte": 26, "max_dte": 50, "share": 0.4}]
    res = Backtest(make_cfg(lifecycle={"dte_bands": bands}), mkt, record_positions=False,
                   do_attribution=False).run()
    v = res["vintages"]
    assert res["daily"].vintages_open.max() == 2 and v.vintage_id.is_unique
    by = v.groupby("open_date").exit_date.nunique()
    assert by.max() == 2
    for e, x in zip(v.expiry, v.exit_date):
        assert trading_days_to_expiry(mkt.calendar.dates, x, e) == 1
