"""Earnings Implied Earning Move (IE) vs Close-to-Close Realised Move (RE) engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .adapters import normalize_events, normalize_stock_panel, normalize_wrds_options
from .atm_term_structure import (
    ATMConfig,
    implied_forward,
    lookup_rate,
    synthetic_atm_variance,
)
from .earnings_alignment import (
    AlignedEvent,
    AlignmentConfig,
    align_events_df,
)
from .effective_variance_time import (
    CalendarConfig,
    TradingCalendar,
    calendar_covering,
    effective_variance_time_years,
)
from .interfaces import (
    IE_EPS,
    ATMInterpolatedExtractor,
    BaseStrikeVarianceExtractor,
    BaseTermStructureStripper,
    ORATSPowerLawMultiEventStripper,
)
from .wls_strip import TermStructureResult, strip_earnings_from_chain


def is_inverted_ok_status(status: str | None) -> bool:
    """True for successful inverted strips (exclude NON_INVERTED / failures)."""
    if not status:
        return False
    if "NON_INVERTED" in status:
        return False
    if "MISSING_" in status or "INSUFFICIENT" in status or status.startswith("NO_"):
        return False
    return status.startswith("OK")


@dataclass(frozen=True)
class BacktestConfig:
    beta_lookback: int = 60
    hist_window: int = 8
    # Research panels often have ≤4 EADs/ticker; keep hist RE actionable from the 2nd event.
    hist_min_periods: int = 1
    benchmark_ticker: str = "SPY"
    # Store ~1 month of sessions (UI default); longer windows need a heavier rebuild.
    lookback_obs_days: int = 21
    calendar: CalendarConfig = CalendarConfig()
    alignment: AlignmentConfig = AlignmentConfig()
    atm: ATMConfig = ATMConfig()


def _as_date(x: Any) -> date:
    from datetime import datetime as _dt

    if isinstance(x, _dt):
        return x.date()
    if isinstance(x, pd.Timestamp):
        return x.date()
    if isinstance(x, date):
        return x
    return pd.Timestamp(x).date()


def _price_on(px: pd.DataFrame, ticker: str, d: date, col: str) -> float:
    sub = px.loc[(px["ticker"].astype(str) == str(ticker)) & (px["quote_date"] == d), col]
    if sub.empty:
        return float("nan")
    v = float(sub.iloc[-1])
    return v if np.isfinite(v) and v > 0 else float("nan")


def _log_ret(px: pd.DataFrame, ticker: str, d0: date, d1: date) -> float:
    a = _price_on(px, ticker, d0, "adj_close")
    b = _price_on(px, ticker, d1, "adj_close")
    if not (np.isfinite(a) and np.isfinite(b) and a > 0 and b > 0):
        return float("nan")
    return float(np.log(b / a))


def rolling_beta_vs_benchmark(
    px: pd.DataFrame,
    ticker: str,
    asof: date,
    calendar: TradingCalendar,
    *,
    benchmark: str = "SPY",
    lookback: int = 60,
) -> float:
    """OLS beta of ticker vs benchmark using lookback trading days ending at asof."""
    try:
        days = calendar.trading_days(
            calendar.prev_trading_day(asof) - timedelta(days=lookback * 3),
            asof,
            inclusive="both",
        )
    except ValueError:
        return float("nan")
    days = [d.date() for d in days]
    if asof not in days:
        days = [d for d in days if d <= asof]
    if len(days) < lookback + 1:
        return float("nan")
    window = days[-(lookback + 1) :]
    r_i: list[float] = []
    r_m: list[float] = []
    for a, b in zip(window[:-1], window[1:]):
        ri = _log_ret(px, ticker, a, b)
        rm = _log_ret(px, benchmark, a, b)
        if np.isfinite(ri) and np.isfinite(rm):
            r_i.append(ri)
            r_m.append(rm)
    if len(r_i) < max(20, lookback // 3):
        return float("nan")
    y = np.asarray(r_i, dtype=float)
    x = np.asarray(r_m, dtype=float)
    var_x = float(np.var(x, ddof=1))
    if var_x <= 0:
        return float("nan")
    cov = float(np.cov(y, x, ddof=1)[0, 1])
    return cov / var_x


def realized_moves(
    px: pd.DataFrame,
    event: AlignedEvent,
    calendar: TradingCalendar,
    *,
    benchmark: str = "SPY",
    beta_lookback: int = 60,
) -> dict[str, float]:
    r = _log_ret(px, event.ticker, event.t0, event.t1)
    realised = abs(r) if np.isfinite(r) else float("nan")
    beta = rolling_beta_vs_benchmark(
        px,
        event.ticker,
        event.t0,
        calendar,
        benchmark=benchmark,
        lookback=beta_lookback,
    )
    r_m = _log_ret(px, benchmark, event.t0, event.t1)
    if np.isfinite(r) and np.isfinite(beta) and np.isfinite(r_m):
        realised_idio = abs(r - beta * r_m)
    else:
        realised_idio = float("nan")
    return {
        "signed_return": float(r) if np.isfinite(r) else float("nan"),
        "realised_earning_move": float(realised),
        "realised_idio_move": float(realised_idio),
        "beta_spy": float(beta) if np.isfinite(beta) else float("nan"),
        "benchmark_return": float(r_m) if np.isfinite(r_m) else float("nan"),
    }


def c2c_delta_t_eff(
    calendar: TradingCalendar,
    t0: date,
    t1: date,
) -> float:
    """Annualized effective variance time across the C2C window [t0 close, t1 close]."""
    t0_ts = calendar.session_close(t0)
    t1_ts = calendar.session_close(t1)
    return float(effective_variance_time_years(t0_ts, t1_ts, calendar))


def add_historical_benchmarks(
    panel: pd.DataFrame,
    *,
    window: int = 8,
    min_periods: int = 1,
) -> pd.DataFrame:
    """Point-in-time rolling hist stats on prior realised_earning_move (excludes current)."""
    if panel.empty:
        return panel
    df = panel.sort_values(["ticker", "ead_date"]).copy()
    hist_mean: list[float] = []
    hist_med: list[float] = []
    ie_ratio: list[float] = []
    pct_rank: list[float] = []

    for _, g in df.groupby("ticker", sort=False):
        realised = g["realised_earning_move"].to_numpy(dtype=float)
        implied = g["implied_earning_move"].to_numpy(dtype=float)
        for i in range(len(g)):
            hist = realised[:i]
            hist = hist[np.isfinite(hist)]
            if len(hist) >= min_periods:
                use = hist[-window:]
                mu = float(np.mean(use))
                med = float(np.median(use))
                imp = implied[i]
                ratio = float(imp / mu) if np.isfinite(imp) and mu > 0 else float("nan")
                if np.isfinite(imp):
                    rank = float(np.mean(use <= imp))
                else:
                    rank = float("nan")
            else:
                mu = med = ratio = rank = float("nan")
            hist_mean.append(mu)
            hist_med.append(med)
            ie_ratio.append(ratio)
            pct_rank.append(rank)

    df["hist_re_mean"] = hist_mean
    df["hist_re_median"] = hist_med
    df["ie_to_hist_re_ratio"] = ie_ratio
    df["ie_pct_rank_vs_hist_re"] = pct_rank
    return df


def _upcoming_eads_for_ticker(
    events: pd.DataFrame,
    ticker: str,
    ead_date: date,
    *,
    max_events: int = 4,
) -> list[tuple[date, str]]:
    """Point-in-time upcoming EADs for ticker including the current event as first."""
    sub = events.loc[events["ticker"].astype(str).str.upper() == str(ticker).upper()].copy()
    if sub.empty:
        return []
    sub["ead_date"] = pd.to_datetime(sub["ead_date"]).dt.date
    sub = sub.sort_values("ead_date")
    rows = []
    for _, r in sub.iterrows():
        d = r["ead_date"]
        if d < ead_date:
            continue
        timing = str(r.get("ead_timing", "AMC") or "AMC")
        rows.append((d, timing))
        if len(rows) >= max_events:
            break
    return rows


def observation_offsets_to_t0(
    calendar: TradingCalendar,
    t0: date,
    *,
    lookback_obs_days: int = 21,
) -> list[tuple[int, date]]:
    """Return [(offset, obs_date), ...] with offset in [-lookback, 0] ending at t0."""
    t0 = _as_date(t0)
    lookback = max(0, int(lookback_obs_days))
    try:
        start = calendar.prev_trading_day(t0) - timedelta(days=max(lookback * 3, 20))
    except ValueError:
        start = t0 - timedelta(days=max(lookback * 3, 20))
    try:
        days = [_as_date(d) for d in calendar.trading_days(start, t0, inclusive="both")]
    except ValueError:
        days = []
    days = [d for d in days if d <= t0]
    if t0 not in days:
        days.append(t0)
        days = sorted(set(days))
    if not days:
        return [(0, t0)]
    window = days[-(lookback + 1) :]
    # Align offsets so the last day is always 0 (= t0 when t0 is a session).
    return [(i - (len(window) - 1), d) for i, d in enumerate(window)]


def build_ie_trajectory(
    *,
    options_df: pd.DataFrame,
    prices: pd.DataFrame,
    calendar: TradingCalendar,
    ticker: str,
    t0: date,
    ead_date: date,
    ead_timing: str,
    next_ead_date: date | None,
    next_ead_timing: str | None,
    ex_div_date: date | None,
    upcoming_eads: list[tuple[date, str]],
    rates_df: pd.DataFrame | None,
    atm_config: ATMConfig,
    stripper: BaseTermStructureStripper,
    beta_prior: float | None,
    lookback_obs_days: int = 21,
    quote_dates_with_options: set[date] | None = None,
    anchor_strip: TermStructureResult | None = None,
) -> list[dict[str, Any]]:
    """Strip IE on each of the last ``lookback_obs_days`` trading sessions through t0.

    Only uses market data observable on ``obs_d`` (quote_date=obs_d, spot=close(obs_d)).
    When ``anchor_strip`` is provided it is reused for offset=0 (the final t0 strip).
    """
    offsets = observation_offsets_to_t0(
        calendar, t0, lookback_obs_days=lookback_obs_days
    )
    traj: list[dict[str, Any]] = []
    opt_dates = quote_dates_with_options
    if opt_dates is None:
        qd = pd.to_datetime(options_df["quote_date"]).dt.date
        opt_dates = set(qd.unique().tolist())

    for offset, obs_d in offsets:
        obs_d = _as_date(obs_d)
        if offset == 0 and anchor_strip is not None:
            ie = float(anchor_strip.implied_earning_move)
            bg = float(anchor_strip.background_vol)
            traj.append(
                {
                    "offset": int(offset),
                    "obs_date": obs_d.isoformat(),
                    "ie": ie if np.isfinite(ie) else None,
                    "bg_vol": bg if np.isfinite(bg) else None,
                    "status": str(anchor_strip.status or ""),
                }
            )
            continue

        if obs_d not in opt_dates:
            traj.append(
                {
                    "offset": int(offset),
                    "obs_date": obs_d.isoformat(),
                    "ie": None,
                    "bg_vol": None,
                    "status": "NO_OPTIONS_ON_OBS",
                }
            )
            continue

        spot = _price_on(prices, ticker, obs_d, "close")
        if not (np.isfinite(spot) and spot > 0):
            traj.append(
                {
                    "offset": int(offset),
                    "obs_date": obs_d.isoformat(),
                    "ie": None,
                    "bg_vol": None,
                    "status": "NO_SPOT_ON_OBS",
                }
            )
            continue

        strip = strip_earnings_from_chain(
            options_df,
            ticker=ticker,
            quote_date=obs_d,
            ead_date=ead_date,
            ead_timing=ead_timing,
            spot=float(spot),
            calendar=calendar,
            next_ead_date=next_ead_date,
            next_ead_timing=next_ead_timing,
            upcoming_eads=upcoming_eads,
            rates_df=rates_df,
            ex_div_date=ex_div_date,
            atm_config=atm_config,
            stripper=stripper,
            beta_prior=beta_prior,
        )
        ie = float(strip.implied_earning_move)
        bg = float(strip.background_vol)
        traj.append(
            {
                "offset": int(offset),
                "obs_date": obs_d.isoformat(),
                "ie": ie if np.isfinite(ie) else None,
                "bg_vol": bg if np.isfinite(bg) else None,
                "status": str(strip.status or ""),
            }
        )
    return traj


def resolve_crush_anchor_expiry(
    *,
    diagnostics: dict[str, Any] | None = None,
    curve_points: list[dict[str, Any]] | None = None,
    exp_T1: Any | None = None,
    t0: date | None = None,
    min_calendar_days: int = 5,
) -> date | None:
    """Pick a post-event expiry for the crush path.

    Prefer the front post-event contract that still has ``min_calendar_days`` of
    life after ``t0`` so the post-event window is observable (avoid next-day
    weeklies that expire before crush can show). Fall back to exp_T1 / front post.
    """
    diag = diagnostics or {}
    pts = list(curve_points or diag.get("curve_points") or [])
    post: list[tuple[float, date]] = []
    for p in pts:
        dv = p.get("d_vector")
        if dv is None:
            d_flag = int(p.get("D") or 0)
        else:
            try:
                d_flag = int(dv[0]) if len(dv) else 0
            except Exception:
                d_flag = 0
        if d_flag < 1:
            continue
        try:
            exp = _as_date(p["expiration"])
            t_eff = float(p.get("t_eff") or 0.0)
        except Exception:
            continue
        post.append((t_eff, exp))

    t0_d = _as_date(t0) if t0 is not None else None
    if post:
        post.sort(key=lambda x: (x[0], x[1]))
        if t0_d is not None and min_calendar_days > 0:
            durable = [
                (t, e)
                for t, e in post
                if (e - t0_d).days >= int(min_calendar_days)
            ]
            if durable:
                return durable[0][1]
        return post[0][1]

    # Fallback: explicit T1 / bridge when curve_points absent.
    candidates = [exp_T1, diag.get("exp_T1")]
    bridge = diag.get("bridge")
    if isinstance(bridge, dict):
        candidates.append(bridge.get("exp_T1"))
    for raw in candidates:
        if raw is None or str(raw) in {"", "None", "nan", "NaT"}:
            continue
        try:
            return _as_date(raw)
        except Exception:
            continue
    return None


def _atm_iv_on_expiry(
    *,
    options_df: pd.DataFrame,
    ticker: str,
    quote_date: date,
    expiration: date,
    spot: float,
    calendar: TradingCalendar,
    rates_df: pd.DataFrame | None,
    atm_config: ATMConfig | None,
    ex_div_date: date | None,
) -> tuple[float, str]:
    """ATM IV for one fixed expiration on ``quote_date``."""
    qd = _as_date(quote_date)
    exp = _as_date(expiration)
    if qd > exp:
        return float("nan"), "EXPIRED"
    opt = options_df
    if len(opt) and not isinstance(opt["quote_date"].iloc[0], date):
        opt = opt.copy()
        opt["quote_date"] = pd.to_datetime(opt["quote_date"]).dt.date
        opt["expiration"] = pd.to_datetime(opt["expiration"]).dt.date
    snap = opt.loc[
        (opt["quote_date"] == qd)
        & (opt["ticker"].astype(str).str.upper() == str(ticker).upper())
        & (opt["expiration"] == exp)
    ]
    if snap.empty:
        return float("nan"), "NO_OPTIONS_ON_OBS"
    if not (np.isfinite(spot) and spot > 0):
        return float("nan"), "NO_SPOT_ON_OBS"
    cfg = atm_config or ATMConfig()
    quote_ts = calendar.session_close(qd)
    try:
        exp_ts = calendar.session_close(exp) if calendar.is_trading_day(exp) else pd.Timestamp(exp)
        t_eff = float(effective_variance_time_years(quote_ts, exp_ts, calendar))
    except Exception:
        t_eff = max((exp - qd).days, 1) / 365.0
    if not (np.isfinite(t_eff) and t_eff > 0):
        return float("nan"), "BAD_T_EFF"
    rate = lookup_rate(rates_df, qd, t_eff, cfg.default_rate)
    fwd, fwd_status = implied_forward(snap, float(spot), t_eff, rate, config=cfg)
    if not (np.isfinite(fwd) and fwd > 0):
        return float("nan"), str(fwd_status or "INVALID_FORWARD")
    put_only = bool(
        ex_div_date is not None and _as_date(qd) < _as_date(ex_div_date) <= exp
    )
    atm = synthetic_atm_variance(snap, float(fwd), put_only=put_only, config=cfg)
    iv = float(atm.get("atm_iv", float("nan")))
    status = str(atm.get("status") or "OK")
    return (iv if np.isfinite(iv) else float("nan")), status


def build_post_event_crush(
    *,
    options_df: pd.DataFrame,
    prices: pd.DataFrame,
    calendar: TradingCalendar,
    ticker: str,
    t0: date,
    ead_date: date,
    anchor_expiration: date | None,
    rates_df: pd.DataFrame | None,
    atm_config: ATMConfig | None,
    ex_div_date: date | None = None,
    lookforward_obs_days: int = 10,
    lookback_pre_days: int = 2,
) -> list[dict[str, Any]]:
    """ATM IV path of the fixed post-event (earnings-straddle) expiry around t0.

    Offset 0 = t0. Positive offsets are post-event sessions where the earnings jump
    should crush out of the still-living straddle expiry.
    """
    t0 = _as_date(t0)
    pre = max(0, int(lookback_pre_days))
    post = max(0, int(lookforward_obs_days))
    try:
        start = t0 - timedelta(days=max(pre * 3, 14))
        end = t0 + timedelta(days=max(post * 3, 30))
        days = [_as_date(d) for d in calendar.trading_days(start, end, inclusive="both")]
    except ValueError:
        days = []
    if t0 not in days:
        days = sorted(set(days + [t0]))
    try:
        i0 = days.index(t0)
    except ValueError:
        return []
    window = days[max(0, i0 - pre) : min(len(days), i0 + post + 1)]
    if anchor_expiration is None:
        return [
            {
                "offset": int(days.index(d) - i0),
                "obs_date": d.isoformat(),
                "expiration": None,
                "atm_iv": None,
                "atm_iv_rel": None,
                "status": "NO_ANCHOR_EXPIRY",
            }
            for d in window
        ]

    anchor = _as_date(anchor_expiration)
    raw: list[dict[str, Any]] = []
    atm0: float | None = None
    for d in window:
        offset = int(days.index(d) - i0)
        spot = _price_on(prices, ticker, d, "close")
        iv, status = _atm_iv_on_expiry(
            options_df=options_df,
            ticker=ticker,
            quote_date=d,
            expiration=anchor,
            spot=float(spot) if np.isfinite(spot) else float("nan"),
            calendar=calendar,
            rates_df=rates_df,
            atm_config=atm_config,
            ex_div_date=ex_div_date,
        )
        if offset == 0 and np.isfinite(iv):
            atm0 = float(iv)
        raw.append(
            {
                "offset": offset,
                "obs_date": d.isoformat(),
                "expiration": anchor.isoformat(),
                "atm_iv": float(iv) if np.isfinite(iv) else None,
                "status": status,
                "ead_date": _as_date(ead_date).isoformat(),
            }
        )
    out: list[dict[str, Any]] = []
    for row in raw:
        iv = row["atm_iv"]
        rel = None
        if iv is not None and atm0 is not None and atm0 > 0:
            rel = float(iv) / float(atm0)
        out.append({**row, "atm_iv_rel": rel, "atm_iv_t0": atm0})
    return out


def _flatten_strip_diagnostics(diag: dict[str, Any] | None) -> dict[str, Any]:
    """Lift key diagnostics onto the panel row for payload / UI."""
    if not diag:
        return {}
    out: dict[str, Any] = {}
    for key in (
        "alpha_inf",
        "gamma_slope",
        "multi_betas",
        "num_events_covered",
        "upcoming_eads",
        "curve_points",
        "s0",
        "s1",
        "T0",
        "T1",
        "s_daily_1d",
        "event_vol_5s",
        "s_annual",
        "bridge",
        "exp_T0",
        "exp_T1",
        "total_var_T0",
        "total_var_T1",
        "bg_var_segment",
        "event_var_jump",
    ):
        if key in diag:
            out[key] = diag[key]
    return out


@dataclass
class EarningsBacktestEngine:
    """DI entry-point: extractor + stripper are swappable via interfaces."""

    extractor: BaseStrikeVarianceExtractor = field(default_factory=ATMInterpolatedExtractor)
    stripper: BaseTermStructureStripper = field(default_factory=ORATSPowerLawMultiEventStripper)
    config: BacktestConfig = field(default_factory=BacktestConfig)

    def run(
        self,
        options_df: pd.DataFrame,
        events_df: pd.DataFrame,
        stock_prices_df: pd.DataFrame,
        rates_df: pd.DataFrame | None = None,
    ) -> pd.DataFrame:
        return run_earnings_vrp_backtest(
            options_df,
            events_df,
            stock_prices_df,
            rates_df,
            config=self.config,
            stripper=self.stripper,
            extractor=self.extractor,
        )


def run_earnings_vrp_backtest(
    options_df: pd.DataFrame,
    events_df: pd.DataFrame,
    stock_prices_df: pd.DataFrame,
    rates_df: pd.DataFrame | None = None,
    *,
    config: BacktestConfig | None = None,
    stripper: BaseTermStructureStripper | None = None,
    extractor: BaseStrikeVarianceExtractor | None = None,
) -> pd.DataFrame:
    """Full event-panel construction (ex-ante strip + ex-post C2C)."""
    cfg = config or BacktestConfig()
    active_stripper = stripper or ORATSPowerLawMultiEventStripper()
    _ = extractor  # ATM path still uses build_expiry_atm_panel; extractor reserved
    events = normalize_events(events_df)
    prices = normalize_stock_panel(stock_prices_df)
    options = options_df.copy()
    if "impl_volatility" in options.columns and "iv" not in options.columns:
        options = normalize_wrds_options(options)
    else:
        options["quote_date"] = pd.to_datetime(options["quote_date"]).dt.date
        options["expiration"] = pd.to_datetime(options["expiration"]).dt.date
        options["ticker"] = options["ticker"].astype(str).str.upper()
        if "mid" not in options.columns:
            options["mid"] = (
                pd.to_numeric(options.get("bid"), errors="coerce")
                + pd.to_numeric(options.get("ask"), errors="coerce")
            ) / 2.0

    all_dates = (
        list(events["ead_date"])
        + list(prices["quote_date"])
        + list(options["quote_date"])
    )
    calendar = calendar_covering(all_dates, config=cfg.calendar)
    aligned = align_events_df(
        events, prices, calendar=calendar, config=cfg.alignment
    )
    # Chronological per ticker so ORATS can use rolling realized-event-variance prior.
    aligned = sorted(aligned, key=lambda e: (str(e.ticker), e.ead_date))

    # Per-ticker option slices with date columns normalized once (trajectory is ~11× denser).
    options_by_ticker: dict[str, pd.DataFrame] = {}
    quote_dates_by_ticker: dict[str, set[date]] = {}
    for t, g in options.groupby(options["ticker"].astype(str).str.upper()):
        gg = g.copy()
        gg["quote_date"] = pd.to_datetime(gg["quote_date"]).dt.date
        gg["expiration"] = pd.to_datetime(gg["expiration"]).dt.date
        gg["ticker"] = str(t).upper()
        options_by_ticker[str(t).upper()] = gg
        quote_dates_by_ticker[str(t).upper()] = set(gg["quote_date"].unique().tolist())

    hist_re2: dict[str, list[float]] = {}
    cross_re2: list[float] = []
    rows: list[dict[str, Any]] = []
    max_events = int(getattr(active_stripper, "max_events", 4))

    for i_ev, ev in enumerate(aligned):
        tkr = str(ev.ticker).upper()
        opt_t = options_by_ticker.get(tkr, options.iloc[0:0])
        if i_ev > 0 and i_ev % 10 == 0:
            print(f"  …stripped {i_ev}/{len(aligned)} events", flush=True)
        spot = _price_on(prices, ev.ticker, ev.t0, "close")
        upcoming = _upcoming_eads_for_ticker(
            events, ev.ticker, ev.ead_date, max_events=max_events
        )
        ticker_hist = hist_re2.get(str(ev.ticker), [])
        if ticker_hist:
            beta_prior = float(np.mean(ticker_hist))
        elif cross_re2:
            beta_prior = float(np.mean(cross_re2))
        else:
            beta_prior = None

        strip: TermStructureResult = strip_earnings_from_chain(
            opt_t,
            ticker=ev.ticker,
            quote_date=ev.t0,
            ead_date=ev.ead_date,
            ead_timing=ev.ead_timing,
            spot=spot,
            calendar=calendar,
            next_ead_date=ev.next_ead_date,
            next_ead_timing=ev.next_ead_timing,
            upcoming_eads=upcoming,
            rates_df=rates_df,
            ex_div_date=ev.ex_div_date,
            atm_config=cfg.atm,
            stripper=active_stripper,
            beta_prior=beta_prior,
        )
        ie_trajectory = build_ie_trajectory(
            options_df=opt_t,
            prices=prices,
            calendar=calendar,
            ticker=ev.ticker,
            t0=ev.t0,
            ead_date=ev.ead_date,
            ead_timing=ev.ead_timing,
            next_ead_date=ev.next_ead_date,
            next_ead_timing=ev.next_ead_timing,
            ex_div_date=ev.ex_div_date,
            upcoming_eads=upcoming,
            rates_df=rates_df,
            atm_config=cfg.atm,
            stripper=active_stripper,
            beta_prior=beta_prior,
            lookback_obs_days=cfg.lookback_obs_days,
            quote_dates_with_options=quote_dates_by_ticker.get(tkr, set()),
            anchor_strip=strip,
        )
        realised = realized_moves(
            prices,
            ev,
            calendar,
            benchmark=cfg.benchmark_ticker,
            beta_lookback=cfg.beta_lookback,
        )
        ie = float(strip.implied_earning_move)
        alpha = float(strip.alpha_bg_var)
        re = realised["realised_earning_move"]
        signed = realised["signed_return"]

        if np.isfinite(re):
            hist_re2.setdefault(str(ev.ticker), []).append(float(re) ** 2)
            cross_re2.append(float(re) ** 2)

        if not np.isfinite(ie) or ie <= IE_EPS:
            surprise = float("nan")
            erp = (
                float(ie - re)
                if np.isfinite(ie) and np.isfinite(re)
                else float("nan")
            )
        else:
            surprise = float(re / ie) if np.isfinite(re) else float("nan")
            erp = float(ie - re) if np.isfinite(re) else float("nan")

        dt_eff = c2c_delta_t_eff(calendar, ev.t0, ev.t1)
        denom = float("nan")
        if np.isfinite(ie) and np.isfinite(alpha) and np.isfinite(dt_eff):
            denom = float(np.sqrt(max(ie**2 + max(alpha, 0.0) * max(dt_eff, 0.0), 0.0)))
        std_move = (
            float(signed / denom)
            if np.isfinite(signed) and np.isfinite(denom) and denom > 0
            else float("nan")
        )
        row = {
            "ticker": ev.ticker,
            "ead_date": ev.ead_date,
            "ead_timing": ev.ead_timing,
            "ead_timing_raw": ev.ead_timing_raw,
            "timing_inferred": ev.timing_inferred,
            "timing_notes": ev.timing_notes,
            "t0": ev.t0,
            "t1": ev.t1,
            "delta_t_eff": dt_eff,
            "spot_t0": spot,
            "implied_earning_move": ie,
            "background_vol": strip.background_vol,
            "alpha_bg_var": alpha,
            "beta_jump_var": strip.beta_jump_var,
            "beta_tstat": strip.beta_tstat,
            "r_squared": strip.r_squared,
            "num_expiries": strip.num_expiries,
            "max_std_resid": strip.max_std_resid,
            "max_resid_expiry": strip.max_resid_expiry,
            "wls_status": strip.status,
            "alpha_floor_hit": strip.alpha_floor_hit,
            "calendar_source": strip.calendar_source,
            "ie_trajectory": ie_trajectory,
            "post_event_crush": build_post_event_crush(
                options_df=opt_t,
                prices=prices,
                calendar=calendar,
                ticker=ev.ticker,
                t0=ev.t0,
                ead_date=ev.ead_date,
                anchor_expiration=resolve_crush_anchor_expiry(
                    diagnostics=dict(strip.diagnostics or {}),
                    t0=ev.t0,
                ),
                rates_df=rates_df,
                atm_config=cfg.atm,
                ex_div_date=ev.ex_div_date,
                lookforward_obs_days=10,
                lookback_pre_days=2,
            ),
            **realised,
            "earning_risk_premium": erp,
            "surprise_ratio": surprise,
            "std_move": std_move,
            **_flatten_strip_diagnostics(strip.diagnostics),
        }
        rows.append(row)

    panel = pd.DataFrame(rows)
    if panel.empty:
        return panel
    panel = add_historical_benchmarks(
        panel, window=cfg.hist_window, min_periods=cfg.hist_min_periods
    )
    return panel.reset_index(drop=True)


def generate_vrp_report(
    event_panel_df: pd.DataFrame,
    *,
    inverted_only: bool = True,
) -> dict[str, Any]:
    """Aggregate ERP diagnostics. Default excludes OK_NON_INVERTED / failed strips."""
    df = event_panel_df.copy()
    m = (
        np.isfinite(df.get("implied_earning_move", np.nan))
        & np.isfinite(df.get("realised_earning_move", np.nan))
    )
    usable = df.loc[m].copy()
    if inverted_only and "wls_status" in usable.columns:
        usable = usable.loc[usable["wls_status"].map(is_inverted_ok_status)].copy()

    def _block(sub: pd.DataFrame) -> dict[str, float | int]:
        if sub.empty:
            return {
                "n": 0,
                "mean_implied_earning_move": float("nan"),
                "mean_realised_earning_move": float("nan"),
                "mean_earning_risk_premium": float("nan"),
                "win_rate": float("nan"),
                "std_std_move": float("nan"),
            }
        win = (sub["earning_risk_premium"] > 0).mean()
        std_sm = (
            float(np.nanstd(sub["std_move"].to_numpy(dtype=float), ddof=1))
            if sub["std_move"].notna().sum() > 1
            else float("nan")
        )
        return {
            "n": int(len(sub)),
            "mean_implied_earning_move": float(sub["implied_earning_move"].mean()),
            "mean_realised_earning_move": float(sub["realised_earning_move"].mean()),
            "mean_earning_risk_premium": float(sub["earning_risk_premium"].mean()),
            "win_rate": float(win),
            "std_std_move": std_sm,
        }

    report: dict[str, Any] = {
        "full_sample": _block(usable),
        "inverted_only": inverted_only,
    }
    ratio_col = "ie_to_hist_re_ratio"
    if ratio_col in usable.columns and usable[ratio_col].notna().sum() >= 5:
        q = pd.qcut(
            usable[ratio_col],
            5,
            labels=["Q1", "Q2", "Q3", "Q4", "Q5"],
            duplicates="drop",
        )
        tmp = usable.assign(quintile=q)
        report["by_ie_to_hist_re_quintile"] = {
            str(k): _block(g) for k, g in tmp.groupby("quintile", observed=False)
        }
    else:
        report["by_ie_to_hist_re_quintile"] = {}
        report["quintile_note"] = "insufficient hist ie_to_hist_re_ratio for 5 buckets"
    return report


def plot_vrp_diagnostics(
    event_panel_df: pd.DataFrame,
    *,
    save_path: str | Path | None = None,
    show: bool = False,
) -> Any:
    """2x2 diagnostic dashboard."""
    import matplotlib.pyplot as plt

    df = event_panel_df.copy()
    fig, axes = plt.subplots(2, 2, figsize=(11, 9))

    # 1) IE vs RE scatter
    ax = axes[0, 0]
    m = df["implied_earning_move"].notna() & df["realised_earning_move"].notna()
    if "wls_status" in df.columns:
        m = m & df["wls_status"].map(is_inverted_ok_status)
    x = df.loc[m, "implied_earning_move"].to_numpy(dtype=float)
    y = df.loc[m, "realised_earning_move"].to_numpy(dtype=float)
    ax.scatter(x * 100, y * 100, alpha=0.75, edgecolors="none")
    if len(x) >= 2:
        lim = max(float(np.nanmax(np.concatenate([x, y]))) * 100, 1.0)
        ax.plot([0, lim], [0, lim], ls="--", color="gray", label="45°")
        coef = np.polyfit(x, y, 1)
        xs = np.linspace(0, lim / 100, 50)
        ax.plot(xs * 100, (coef[0] * xs + coef[1]) * 100, color="C1", label="OLS")
        ax.legend(frameon=False, fontsize=8)
    ax.set_xlabel("Implied Earning Move (%)")
    ax.set_ylabel("Realised Earning Move C2C (%)")
    ax.set_title("IE vs RE")

    # 2) ERP time series
    ax = axes[0, 1]
    ts = df.dropna(subset=["ead_date", "earning_risk_premium"]).sort_values("ead_date")
    if not ts.empty:
        ax.plot(pd.to_datetime(ts["ead_date"]), ts["earning_risk_premium"] * 100, marker="o", ls="-", ms=4)
        roll = ts["earning_risk_premium"].rolling(4, min_periods=2).mean() * 100
        ax.plot(pd.to_datetime(ts["ead_date"]), roll, color="C1", label="roll-4 mean")
        ax.axhline(0.0, color="gray", ls="--", lw=0.8)
        ax.legend(frameon=False, fontsize=8)
    ax.set_title("Earning Risk Premium (IE − RE)")
    ax.set_ylabel("ERP (%)")

    # 3) Surprise histogram
    ax = axes[1, 0]
    sr = df["surprise_ratio"].dropna().to_numpy(dtype=float)
    if len(sr):
        ax.hist(sr, bins=min(20, max(5, len(sr) // 2)), color="C0", alpha=0.8, edgecolor="white")
        for v, lab in [(1.0, "1.0x"), (2.0, "2.0x"), (3.0, "3.0x")]:
            ax.axvline(v, ls="--", color="C3", alpha=0.8)
            ax.text(v, ax.get_ylim()[1] * 0.9 if ax.get_ylim()[1] else 1.0, lab, fontsize=8, rotation=90, va="top")
    ax.set_xlabel("Surprise Ratio (RE / IE)")
    ax.set_title("Surprise Ratio Distribution")

    # 4) Quintile bars
    ax = axes[1, 1]
    report = generate_vrp_report(df)
    qmap = report.get("by_ie_to_hist_re_quintile") or {}
    if qmap:
        labels = list(qmap.keys())
        spreads = [
            qmap[k]["mean_earning_risk_premium"] * 100
            if np.isfinite(qmap[k]["mean_earning_risk_premium"])
            else 0
            for k in labels
        ]
        wins = [qmap[k]["win_rate"] * 100 if np.isfinite(qmap[k]["win_rate"]) else 0 for k in labels]
        xpos = np.arange(len(labels))
        ax.bar(xpos - 0.2, spreads, width=0.4, label="Mean ERP (%)")
        ax.bar(xpos + 0.2, wins, width=0.4, label="Win Rate (%)")
        ax.set_xticks(xpos)
        ax.set_xticklabels(labels)
        ax.legend(frameon=False, fontsize=8)
    else:
        ax.text(0.5, 0.5, "Need more history\nfor quintiles", ha="center", va="center", transform=ax.transAxes)
    ax.set_title("IE/Hist RE Quintile · ERP / Win")

    fig.suptitle("Earnings ERP Diagnostics (Close-to-Close)", fontsize=12)
    fig.tight_layout()
    if save_path is not None:
        Path(save_path).parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(save_path, dpi=140, bbox_inches="tight")
    if show:
        plt.show()
    else:
        plt.close(fig)
    return fig


# ---------------------------------------------------------------------------
# Synthetic demo data
# ---------------------------------------------------------------------------

def _friday_on_or_after(d: date) -> date:
    return d + timedelta(days=(4 - d.weekday()) % 7)


def build_synthetic_universe(seed: int = 7) -> dict[str, pd.DataFrame]:
    """Self-contained multi-quarter synthetic options + prices + events."""
    rng = np.random.default_rng(seed)
    ticker = "DEMO"
    true_clean = 0.28
    true_move = 0.055  # 5.5% event move

    # Quarterly AMC earnings; one UNKNOWN mislabeled BMO that should flip.
    eads = [
        date(2024, 1, 25),
        date(2024, 4, 25),
        date(2024, 7, 25),
        date(2024, 10, 24),
        date(2025, 1, 23),
        date(2025, 4, 24),
        date(2025, 7, 24),
        date(2025, 10, 23),
    ]
    timings = ["AMC", "AMC", "AMC", "UNKNOWN", "AMC", "BMO", "AMC", "AMC"]
    events = pd.DataFrame(
        {
            "ticker": ticker,
            "ead_date": eads,
            "ead_timing": timings,
            "ex_div_date": [pd.NaT] * len(eads),
        }
    )

    cal = calendar_covering(
        [date(2023, 12, 1), date(2026, 1, 15)],
        config=CalendarConfig(),
    )
    sessions = [d.date() for d in cal.trading_days(date(2023, 12, 1), date(2026, 1, 15))]

    # Price path: mild drift + noise; inject earnings jumps on correct C2C windows.
    spot0 = 100.0
    px_rows: list[dict] = []
    spy_rows: list[dict] = []
    s = spot0
    spy = 500.0
    ead_set = {e: t for e, t in zip(eads, timings)}
    for i, d in enumerate(sessions):
        # Daily diffusion
        eps = rng.normal(0, true_clean / np.sqrt(252))
        mkt = rng.normal(0, 0.12 / np.sqrt(252))
        s *= np.exp(0.8 * mkt + eps)
        spy *= np.exp(mkt)
        # Inject jump into next open relative to alignment:
        # For simplicity, apply jump on t1 morning via close-to-close of (t0→t1).
        # We mark jump day as the first close that fully reflects earnings.
        for ead, timing in ead_set.items():
            timing_eff = "AMC" if timing == "UNKNOWN" else timing
            if timing_eff == "AMC":
                jump_day = cal.next_trading_day(ead)
            else:
                jump_day = ead
            if d == jump_day:
                jump = true_move * rng.choice([-1.0, 1.0]) * (0.7 + 0.6 * rng.random())
                s *= np.exp(jump)
        px_rows.append(
            {"quote_date": d, "ticker": ticker, "close": s, "adj_close": s}
        )
        spy_rows.append(
            {"quote_date": d, "ticker": "SPY", "close": spy, "adj_close": spy}
        )
    prices = pd.DataFrame(px_rows + spy_rows)

    # Options on each t0: 1 pre-earnings weekly + 4 post weeklies.
    opt_rows: list[dict] = []
    rate = 0.045
    for ead, timing in zip(eads, timings):
        timing_eff = "AMC" if timing in {"UNKNOWN", "AMC"} else "BMO"
        t0 = ead if timing_eff == "AMC" else cal.prev_trading_day(ead)
        spot = _price_on(prices, ticker, t0, "close")
        # Expiries: previous Friday (pre) + next 4 Fridays (post)
        pre = _friday_on_or_after(t0 - timedelta(days=7))
        if pre >= t0:
            pre = cal.prev_trading_day(t0)
            # find a Friday before t0
            pre = t0 - timedelta(days=((t0.weekday() - 4) % 7 or 7))
        posts = []
        cur = _friday_on_or_after(t0 + timedelta(days=1))
        while len(posts) < 4:
            if cur > t0:
                posts.append(cur)
            cur = cur + timedelta(days=7)
        expiries = [pre] + posts

        # Local mispricing on the 2nd post expiry of the 3rd event.
        distort_exp = posts[1] if ead == eads[2] else None

        quote_ts = cal.session_close(t0)
        from .effective_variance_time import (
            effective_variance_time_years,
            event_timestamp,
        )

        event_ts = event_timestamp(ead, timing_eff)
        for exp in expiries:
            if not cal.is_trading_day(exp):
                # snap back
                try:
                    exp_use = cal.prev_trading_day(exp + timedelta(days=1))
                except ValueError:
                    continue
            else:
                exp_use = exp
            exp_ts = cal.session_close(exp_use)
            if exp_ts <= quote_ts:
                continue
            t_eff = effective_variance_time_years(quote_ts, exp_ts, cal)
            d_flag = int(exp_ts > event_ts)
            # Model: σ² = α + β * D / T_eff
            atm_var = true_clean**2 + (true_move**2) * (d_flag / max(t_eff, 1e-6))
            if distort_exp is not None and exp_use == distort_exp:
                atm_var *= 1.18  # local term-structure dislocation
            atm_iv = float(np.sqrt(max(atm_var, 1e-8)))
            # Strikes around spot
            strikes = [round(spot + k, 1) for k in (-2.0, -1.0, 0.0, 1.0, 2.0)]
            fwd = spot * np.exp(rate * t_eff)
            for k in strikes:
                # Rough BS mid prices via intrinsic + vol premium proxy
                for cp in ("C", "P"):
                    moneyness = np.log(k / fwd)
                    # Tiny smile
                    iv = atm_iv * (1.0 + 0.05 * moneyness**2)
                    # Synthetic mid ≈ discounted intrinsic + 0.4 * iv * spot * sqrt(T)
                    if cp == "C":
                        mid = max(fwd - k, 0.0) * np.exp(-rate * t_eff) + 0.35 * iv * spot * np.sqrt(max(t_eff, 1e-6))
                    else:
                        mid = max(k - fwd, 0.0) * np.exp(-rate * t_eff) + 0.35 * iv * spot * np.sqrt(max(t_eff, 1e-6))
                    mid = max(mid, 0.05)
                    spread = max(0.02, 0.03 * mid)
                    bid = max(mid - spread / 2, 0.01)
                    ask = mid + spread / 2
                    opt_rows.append(
                        {
                            "quote_date": t0,
                            "ticker": ticker,
                            "expiration": exp_use,
                            "strike": float(k),
                            "option_type": cp,
                            "bid": bid,
                            "ask": ask,
                            "mid": mid,
                            "iv": iv,
                            "volume": int(rng.integers(10, 500)),
                            "open_interest": int(rng.integers(100, 5000)),
                        }
                    )

    options = pd.DataFrame(opt_rows)
    rates = pd.DataFrame(
        {
            "quote_date": sorted(options["quote_date"].unique()),
            "days": 30,
            "rate": rate,
        }
    )
    # Expand a small curve per quote_date
    rate_rows = []
    for qd in sorted(options["quote_date"].unique()):
        for days, r in [(7, rate - 0.002), (30, rate), (90, rate + 0.002), (365, rate + 0.005)]:
            rate_rows.append({"quote_date": qd, "days": days, "rate": r})
    rates = pd.DataFrame(rate_rows)

    return {
        "options_df": options,
        "events_df": events,
        "stock_prices_df": prices,
        "rates_df": rates,
    }


def _print_report(report: dict[str, Any]) -> None:
    fs = report["full_sample"]
    print("=== Full Sample (inverted only={}) ===".format(report.get("inverted_only")))
    for k, v in fs.items():
        if isinstance(v, float):
            print(f"  {k}: {v:.4f}" if np.isfinite(v) else f"  {k}: nan")
        else:
            print(f"  {k}: {v}")
    q = report.get("by_ie_to_hist_re_quintile") or {}
    if q:
        print("=== By ie_to_hist_re_ratio Quintile ===")
        for name, block in q.items():
            print(
                f"  {name}: n={block['n']} erp={block['mean_earning_risk_premium']:.4f} "
                f"win={block['win_rate']:.2%}"
            )


if __name__ == "__main__":
    data = build_synthetic_universe()
    engine = EarningsBacktestEngine()
    panel = engine.run(
        data["options_df"],
        data["events_df"],
        data["stock_prices_df"],
        data["rates_df"],
    )
    print("Event panel head:")
    cols = [
        "ead_date",
        "ead_timing",
        "t0",
        "t1",
        "implied_earning_move",
        "background_vol",
        "realised_earning_move",
        "earning_risk_premium",
        "surprise_ratio",
        "std_move",
        "delta_t_eff",
        "wls_status",
        "num_expiries",
        "r_squared",
    ]
    with pd.option_context("display.width", 160, "display.max_columns", 20):
        print(panel[cols].to_string(index=False, float_format=lambda x: f"{x:0.4f}"))

    report = generate_vrp_report(panel)
    _print_report(report)

    viz_dir = Path(__file__).resolve().parent / "viz"
    out = viz_dir / "earnings_vrp_diagnostics.png"
    plot_vrp_diagnostics(panel, save_path=out, show=False)
    print(f"Saved diagnostics → {out}")
