"""Shared HOM backtest loop: daily overlapping vintages (Vol RV-style), diagnostics + ledger."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from engine.black76 import black76_greeks
from engine.hom.market_data import (
    forward_from_slice,
    load_option_panel,
    opt_by_day,
    select_expiry_in_dte_window,
    slice_expiry,
)
from engine.hom.replicator import HigherOrderMomentReplicator
from engine.hom.risk_scaler import apply_two_tier_scale, scale_legs
from engine.hom.strike_filter import filter_moderate_depth, strip_to_records
from engine.hom.universe import (
    CACHE_SIDE,
    CACHE_SPREAD,
    STRATEGY_NAMES,
    cache_tenor_for,
    normalize_inventory_mode,
    normalize_rebalance,
    normalize_universe,
    rebalance_every_n,
    universe_cfg,
)
from engine.csi300_vol_rv_strategy import trading_days_to_expiry
from engine.ledger_aggregator import build_position_ledger, option_intrinsic, portfolio_pnl_by_day


def _finite(x: Any, default: float = 0.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):
        return default
    return v


def _window_metrics(nav: pd.Series, daily_ret: pd.Series) -> Dict[str, Any]:
    r = daily_ret.dropna()
    n = len(r)
    if n == 0 or float(nav.iloc[0]) <= 0:
        return {
            "n_days": 0,
            "ann_return": None,
            "ann_vol": None,
            "sharpe": None,
            "mdd": None,
            "mdd_vol": None,
            "pct_positive_months": None,
            "calmar": None,
            "win_rate": None,
        }
    total = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    years = n / 252.0
    if years > 0 and (1.0 + total) > 0:
        ann_ret = (1.0 + total) ** (1.0 / years) - 1.0
    else:
        ann_ret = float("nan")
    ann_vol = float(r.std(ddof=1) * math.sqrt(252)) if n > 1 else float("nan")
    sharpe = (
        float(ann_ret / ann_vol)
        if math.isfinite(ann_ret) and ann_vol and ann_vol > 0
        else float("nan")
    )
    peak = nav.cummax()
    mdd = float((nav / peak - 1.0).min())
    mdd_vol = float(abs(mdd) / ann_vol) if ann_vol and ann_vol > 0 else float("nan")
    calmar = float(ann_ret / abs(mdd)) if mdd and abs(mdd) > 1e-12 else float("nan")
    win_rate = float((r > 0).mean()) if n else float("nan")
    nav_i = nav.copy()
    nav_i.index = pd.to_datetime(nav_i.index)
    try:
        monthly = nav_i.resample("ME").last().dropna()
    except ValueError:
        monthly = nav_i.resample("M").last().dropna()
    mret = monthly.pct_change().dropna()
    pct_pos = float((mret > 0).mean() * 100.0) if len(mret) else float("nan")

    def _pct(x: Optional[float]) -> Optional[float]:
        if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
            return None
        return round(float(x), 6)

    return {
        "n_days": int(n),
        "ann_return": _pct(ann_ret),
        "ann_vol": _pct(ann_vol),
        "sharpe": _pct(sharpe),
        "mdd": _pct(mdd),
        "mdd_vol": _pct(mdd_vol),
        "pct_positive_months": _pct(pct_pos),
        "calmar": _pct(calmar),
        "win_rate": _pct(win_rate),
    }


def _slice_from_end(
    nav: pd.Series, ret: pd.Series, years: Optional[float]
) -> Tuple[pd.Series, pd.Series]:
    if years is None:
        base = float(nav.iloc[0])
        return (nav / base if base else nav), ret
    end = pd.Timestamp(nav.index[-1])
    start = end - timedelta(days=int(years * 365.25))
    idx = pd.to_datetime(nav.index)
    ge = [i for i, t in enumerate(idx) if t >= start]
    if not ge:
        return nav.iloc[0:0], ret.iloc[0:0]
    i0 = ge[0]
    base = float(nav.iloc[i0])
    return (nav.iloc[i0:] / base if base else nav.iloc[i0:]), ret.iloc[i0:]


def _frame_records(df: pd.DataFrame) -> List[Dict[str, Any]]:
    if df is None or df.empty:
        return []
    clean = df.astype(object).where(pd.notna(df), None)

    def _cell(v: Any) -> Any:
        if v is None:
            return None
        if hasattr(v, "item"):
            try:
                v = v.item()
            except Exception:
                pass
        if isinstance(v, float) and not math.isfinite(v):
            return None
        return v

    return [{k: _cell(v) for k, v in rec.items()} for rec in clean.to_dict(orient="records")]


def _fill_greeks(row: Dict[str, Any]) -> None:
    F = _finite(row.get("forward"), 0.0)
    k = _finite(row.get("strike"), 0.0)
    ttm = max(_finite(row.get("ttm"), 1e-4), 1e-8)
    iv = _finite(row.get("iv"), 0.0)
    if iv <= 0:
        iv = 0.2
    r = _finite(row.get("r"), 0.02)
    cp = str(row.get("cp") or "C")
    if F <= 0 or k <= 0:
        row.setdefault("delta", 0.0)
        row.setdefault("gamma", 0.0)
        row.setdefault("vega", 0.0)
        row.setdefault("theta", 0.0)
        return
    g = black76_greeks(F, k, ttm, iv, r, cp)
    row["delta"] = float(g["delta"])
    row["gamma"] = float(g["gamma"])
    row["vega"] = float(g["vega"])
    row["theta"] = float(g["theta"])


def mark_legs(
    legs: Sequence[Dict[str, Any]],
    day_opts: pd.DataFrame,
    multiplier: float,
    spot: Optional[float] = None,
) -> Tuple[float, List[Dict[str, Any]]]:
    """MTM portfolio value in currency; also return per-leg mid updates.

    Match wind_code, then same expiry+strike+cp. Never inherit yesterday's mid
    and never match the same strike on a different expiry. Missing quotes fall
    back to cash intrinsic from spot.
    """
    value = 0.0
    marked: List[Dict[str, Any]] = []
    empty = day_opts is None or day_opts.empty
    S = float(spot) if spot is not None else float("nan")
    for leg in legs:
        row = dict(leg)
        code = str(leg.get("wind_code") or "")
        k = float(leg.get("strike") or 0.0)
        cp = str(leg.get("cp") or "").upper()[:1]
        expiry = str(leg.get("expiry") or "")[:10]
        hit = pd.DataFrame()
        if not empty:
            if code and "wind_code" in day_opts.columns:
                hit = day_opts[day_opts["wind_code"].astype(str) == code]
            if hit.empty and expiry and "expiry" in day_opts.columns:
                hit = day_opts[
                    (day_opts["expiry"].astype(str).str[:10] == expiry)
                    & (np.isclose(day_opts["strike"].astype(float), k, rtol=0, atol=1e-6))
                    & (day_opts["cp"].astype(str).str.upper().str[:1] == cp)
                ]
        mid: Optional[float] = None
        if not hit.empty:
            cand = float(hit.iloc[0]["mid_price"])
            if math.isfinite(cand) and cand > 0:
                mid = cand
                iv_raw = hit.iloc[0].get("iv")
                if pd.notna(iv_raw) and float(iv_raw) > 0:
                    row["iv"] = float(iv_raw)
                if pd.notna(hit.iloc[0].get("ttm")):
                    row["ttm"] = float(hit.iloc[0]["ttm"])
                if pd.notna(hit.iloc[0].get("forward")) and float(hit.iloc[0]["forward"]) > 0:
                    row["forward"] = float(hit.iloc[0]["forward"])
                elif math.isfinite(S) and S > 0:
                    row["forward"] = float(S)
                if pd.notna(hit.iloc[0].get("r")):
                    row["r"] = float(hit.iloc[0]["r"])
                row["wind_code"] = str(hit.iloc[0].get("wind_code") or code)
                if pd.notna(hit.iloc[0].get("expiry")):
                    row["expiry"] = str(hit.iloc[0]["expiry"])[:10]
        if mid is None:
            mid = option_intrinsic(S, k, cp)
            if not math.isfinite(mid):
                mid = 0.0
            if math.isfinite(S) and S > 0:
                row["forward"] = float(S)
            row["delta"] = (
                1.0 if cp == "C" and math.isfinite(S) and S > k else (
                    -1.0 if cp == "P" and math.isfinite(S) and S < k else 0.0
                )
            )
            row["gamma"] = 0.0
            row["vega"] = 0.0
            row["theta"] = 0.0
        row["mid"] = float(mid)
        if not hit.empty and math.isfinite(float(mid)) and float(mid) > 0:
            _fill_greeks(row)
        elif "delta" not in row:
            _fill_greeks(row)
        n = float(leg.get("n") or 0.0)
        value += n * float(mid) * float(multiplier)
        marked.append(row)
    return value, marked


def option_trade_cost(notional_abs: float, fee_pct: float, slip_pct: float) -> float:
    return abs(float(notional_abs)) * (float(fee_pct) + float(slip_pct))


@dataclass
class OpenBook:
    legs: List[Dict[str, Any]]
    expiry: str
    forward0: float
    ivar: float
    iskew: float
    ikurt: float
    units: float
    open_date: str
    open_value: float
    role: str = "STRIP"
    theo_kind: str = "kurt"  # skew | kurt
    vintage_id: str = ""
    # Expiry that triggers n_roll exit (front month for paired Kurt TS vintages).
    exit_expiry: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)


class HomBacktestEngine:
    """Generic engine driven by a strategy builder callback."""

    def __init__(
        self,
        *,
        strategy_id: str,
        universe: str = "300",
        rebalance: str = "daily",
        initial_nav: float = 100_000_000.0,
        n_roll: int = 1,
        dte_min: int = 10,
        dte_max: int = 38,
        deferred_dte_min: int = 40,
        deferred_dte_max: int = 95,
        min_moneyness: float = 0.85,
        max_moneyness: float = 1.15,
        depth_mode: str = "moneyness",
        sigma_k: float = 2.5,
        min_mid_tick: float = 0.2,
        put_lev_cap: float = 15.0,
        stress_cap: float = 5.0,
        shock_pct: float = 0.20,
        option_fee_pct: float = 0.0,
        option_slippage_pct: float = 0.0,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        target_skew_units: float = 0.05,
        target_kurt_units: float = 0.005,
        notional_per_100: float = 100.0,
        corridor_lo: float = 0.975,
        corridor_hi: float = 1.025,
        inventory_mode: str = "overlapping",
        vintage_frac: Optional[float] = None,
        deferred_tenor: str = "2M",
        preset: str = "S1",
        builder_name: str = "long_skew",
        cache_sig: str = "",
    ):
        self.strategy_id = strategy_id
        self.universe = normalize_universe(universe)
        self.cfg = universe_cfg(self.universe)
        self.product = self.cfg["product"]
        self.m_opt = float(self.cfg["m_opt"])
        self.rebalance = normalize_rebalance(rebalance)
        self.every_n = rebalance_every_n(self.rebalance)
        self.initial_nav = float(initial_nav)
        self.n_roll = max(1, int(n_roll))
        self.dte_min = int(dte_min)
        self.dte_max = int(dte_max)
        self.deferred_dte_min = int(deferred_dte_min)
        self.deferred_dte_max = int(deferred_dte_max)
        self.min_moneyness = float(min_moneyness)
        self.max_moneyness = float(max_moneyness)
        self.depth_mode = str(depth_mode)
        self.sigma_k = float(sigma_k)
        self.min_mid_tick = float(min_mid_tick)
        self.put_lev_cap = float(put_lev_cap)
        self.stress_cap = float(stress_cap)
        self.shock_pct = abs(float(shock_pct))
        self.option_fee_pct = float(option_fee_pct)
        self.option_slippage_pct = float(option_slippage_pct)
        self.start_date = str(start_date)[:10] if start_date else None
        self.end_date = str(end_date)[:10] if end_date else None
        self.target_skew_units = float(target_skew_units)
        self.target_kurt_units = float(target_kurt_units)
        self.notional_per_100 = float(notional_per_100)
        self.corridor_lo = float(corridor_lo)
        self.corridor_hi = float(corridor_hi)
        self.inventory_mode = normalize_inventory_mode(
            inventory_mode, rebalance=self.rebalance
        )
        if vintage_frac is None:
            self.vintage_frac = None
        else:
            self.vintage_frac = float(vintage_frac)
            if not (0.0 < self.vintage_frac <= 1.0):
                raise ValueError("vintage_frac must be in (0, 1]")
        self.deferred_tenor = str(deferred_tenor or "2M").upper()
        self.preset = str(preset or "S1").upper()
        self.builder_name = builder_name
        self.cache_sig = cache_sig
        self._ledger_days: List[Dict[str, Any]] = []

    def _expected_concurrent(self) -> int:
        """Expected overlapping vintages under current cadence / DTE window."""
        hold = max(1, int(round(0.5 * (self.dte_min + self.dte_max))) - self.n_roll)
        return max(1, int(math.ceil(hold / max(1, self.every_n))))

    def _vintage_nav(self, nav: float) -> float:
        """Per-vintage notional: split full-book risk across overlapping inventory."""
        if self.inventory_mode != "overlapping":
            return float(nav)
        if self.vintage_frac is not None:
            return float(nav) * float(self.vintage_frac)
        return float(nav) / float(self._expected_concurrent())

    def _units_for_nav(self, nav: float, base_units: float) -> float:
        # Spec: target units per 100 notional → scale with NAV/100
        return float(base_units) * (float(nav) / max(self.notional_per_100, 1e-8))

    def _filter_slice(self, slice_: pd.DataFrame, spot: Optional[float]) -> Any:
        return filter_moderate_depth(
            slice_,
            min_moneyness=self.min_moneyness,
            max_moneyness=self.max_moneyness,
            depth_mode=self.depth_mode,
            sigma_k=self.sigma_k,
            min_mid_tick=self.min_mid_tick,
            forward_fallback=forward_from_slice(slice_, spot),
        )

    def _apply_risk(
        self, legs: List[Dict[str, Any]], forward: float, nav: float
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        rs = apply_two_tier_scale(
            legs,
            forward=forward,
            multiplier=self.m_opt,
            strategy_notional=nav,
            put_lev_cap=self.put_lev_cap,
            stress_cap=self.stress_cap,
            shock_pct=self.shock_pct,
        )
        scaled = scale_legs(legs, rs.scale)
        info = {
            "scale": rs.scale,
            "raw_leverage": rs.raw_leverage,
            "raw_stress": rs.raw_stress,
            "put_lev_cap": rs.put_lev_cap,
            "stress_cap": rs.stress_cap,
            "shock_pct": rs.shock_pct,
            "scaled": rs.scaled,
        }
        return scaled, info

    def build_long_skew(
        self, slice_: pd.DataFrame, spot: Optional[float], nav: float, today: str
    ) -> Optional[OpenBook]:
        strip = self._filter_slice(slice_, spot)
        if strip is None:
            return None
        units = self._units_for_nav(nav, self.target_skew_units)
        rep = HigherOrderMomentReplicator.replicate_skew(strip, units)
        legs = strip_to_records(strip, rep.n_i, slice_)
        legs, risk = self._apply_risk(legs, strip.forward, nav)
        # re-scale units after risk
        units_eff = units * float(risk["scale"])
        open_val = sum(float(l["n"]) * float(l["mid"]) * self.m_opt for l in legs)
        exp = str(slice_["expiry"].iloc[0])[:10]
        for leg in legs:
            leg["expiry"] = exp
            _fill_greeks(leg)
        vid = f"{today}_{exp}"
        return OpenBook(
            legs=legs,
            expiry=exp,
            forward0=strip.forward,
            ivar=rep.ivar,
            iskew=rep.iskew,
            ikurt=float("nan"),
            units=units_eff,
            open_date=today,
            open_value=open_val,
            role="LONG_SKEW",
            theo_kind="skew",
            vintage_id=vid,
            exit_expiry=exp,
            meta={"risk": risk, "premium": rep.premium * self.m_opt},
        )

    def build_short_kurt(
        self, slice_: pd.DataFrame, spot: Optional[float], nav: float, today: str
    ) -> Optional[OpenBook]:
        strip = self._filter_slice(slice_, spot)
        if strip is None:
            return None
        units = self._units_for_nav(nav, self.target_kurt_units)
        # replicate_kurt raw is already short-wing; positive units → short kurt strip
        rep = HigherOrderMomentReplicator.replicate_kurt(strip, units)
        legs = strip_to_records(strip, rep.n_i, slice_)
        legs, risk = self._apply_risk(legs, strip.forward, nav)
        units_eff = units * float(risk["scale"])
        open_val = sum(float(l["n"]) * float(l["mid"]) * self.m_opt for l in legs)
        exp = str(slice_["expiry"].iloc[0])[:10]
        for leg in legs:
            leg["expiry"] = exp
            _fill_greeks(leg)
        vid = f"{today}_{exp}"
        return OpenBook(
            legs=legs,
            expiry=exp,
            forward0=strip.forward,
            ivar=rep.ivar,
            iskew=float("nan"),
            ikurt=rep.ikurt,
            units=units_eff,
            open_date=today,
            open_value=open_val,
            role="SHORT_KURT",
            theo_kind="kurt",
            vintage_id=vid,
            exit_expiry=exp,
            meta={"risk": risk, "premium": rep.premium * self.m_opt},
        )

    def build_kurt_corr(
        self, slice_: pd.DataFrame, spot: Optional[float], nav: float, today: str
    ) -> Optional[OpenBook]:
        strip = self._filter_slice(slice_, spot)
        if strip is None:
            return None
        units = self._units_for_nav(nav, self.target_kurt_units)
        kurt = HigherOrderMomentReplicator.replicate_kurt(strip, units)
        kurt_legs = strip_to_records(strip, kurt.n_i, slice_)
        kurt_legs, risk = self._apply_risk(kurt_legs, strip.forward, nav)
        # Premium collected from short kurt (currency)
        kurt_prem = sum(float(l["n"]) * float(l["mid"]) * self.m_opt for l in kurt_legs)
        # Short strip typically has negative n on wings → premium received means -open_value > 0
        # For premium-neutral long corridor, spend the absolute short premium.
        target_spend = abs(kurt_prem)
        k_lo = strip.forward * self.corridor_lo
        k_hi = strip.forward * self.corridor_hi
        # Corridor replication returns option-point premium; convert target to points
        target_pts = target_spend / max(self.m_opt, 1e-8)
        corr = HigherOrderMomentReplicator.replicate_corr_var(
            strip, k_lo, k_hi, target_premium=target_pts
        )
        corr_legs = strip_to_records(strip, corr.n_i, slice_)
        for leg in corr_legs:
            leg["leg_role"] = "CORR_VAR"
        for leg in kurt_legs:
            leg["leg_role"] = "SHORT_KURT"
        legs = kurt_legs + corr_legs
        open_val = sum(float(l["n"]) * float(l["mid"]) * self.m_opt for l in legs)
        exp = str(slice_["expiry"].iloc[0])[:10]
        for leg in legs:
            leg["expiry"] = exp
            _fill_greeks(leg)
        vid = f"{today}_{exp}"
        return OpenBook(
            legs=legs,
            expiry=exp,
            forward0=strip.forward,
            ivar=kurt.ivar,
            iskew=float("nan"),
            ikurt=kurt.ikurt,
            units=units * float(risk["scale"]),
            open_date=today,
            open_value=open_val,
            role="KURT_CORR",
            theo_kind="kurt",
            vintage_id=vid,
            exit_expiry=exp,
            meta={
                "risk": risk,
                "kurt_premium": kurt_prem,
                "corr_premium": corr.premium * self.m_opt,
                "corridor": [self.corridor_lo, self.corridor_hi],
            },
        )

    def build_kurt_ts(
        self,
        day_opts: pd.DataFrame,
        dates: Sequence[str],
        today: str,
        spot: Optional[float],
        nav: float,
    ) -> Optional[List[OpenBook]]:
        front = select_expiry_in_dte_window(
            day_opts, today, dates, self.dte_min, self.dte_max
        )
        back = select_expiry_in_dte_window(
            day_opts, today, dates, self.deferred_dte_min, self.deferred_dte_max
        )
        if front is None or back is None or front == back:
            return None
        s1 = slice_expiry(day_opts, front)
        s2 = slice_expiry(day_opts, back)
        short_book = self.build_short_kurt(s1, spot, nav, today)
        if short_book is None:
            return None
        # Long deferred kurtosis: flip sign of short kurt strip
        strip2 = self._filter_slice(s2, spot)
        if strip2 is None:
            return None
        # Overlapping / periodic: match short front units after risk; pair-exit on front.
        # Ladder: deferred uses unscaled target units and its own vintage / back expiry.
        if self.inventory_mode == "ladder":
            units = self._units_for_nav(nav, self.target_kurt_units)
        else:
            units = short_book.units
        rep = HigherOrderMomentReplicator.replicate_kurt(strip2, units)
        # Long kurt = flip short-wing weights
        long_legs = strip_to_records(strip2, -rep.n_i, s2)
        for leg in long_legs:
            leg["expiry"] = back
            _fill_greeks(leg)
        open_val = sum(float(l["n"]) * float(l["mid"]) * self.m_opt for l in long_legs)
        if self.inventory_mode == "ladder":
            short_vid = f"{today}_{front}_FRONT"
            long_vid = f"{today}_{back}_DEF"
            pair_exit = back
        else:
            short_vid = long_vid = f"{today}_{front}"
            pair_exit = front
        long_book = OpenBook(
            legs=long_legs,
            expiry=back,
            forward0=strip2.forward,
            ivar=rep.ivar,
            iskew=float("nan"),
            ikurt=rep.ikurt,
            units=units,
            open_date=today,
            open_value=open_val,
            role="LONG_KURT_DEF",
            theo_kind="kurt",
            vintage_id=long_vid,
            exit_expiry=pair_exit,
            meta={"deferred_tenor": self.deferred_tenor},
        )
        short_book.role = "SHORT_KURT_FRONT"
        short_book.expiry = front
        short_book.vintage_id = short_vid
        short_book.exit_expiry = front
        return [short_book, long_book]

    def _realize_close(
        self,
        book: OpenBook,
        day_opts: pd.DataFrame,
        d: str,
        dates: Sequence[str],
        spot_px: Optional[float],
        scatter: List[Dict[str, Any]],
    ) -> Tuple[float, float, List[Dict[str, Any]]]:
        """Flatten one book; returns (close_cost, realized_pnl, close_trades)."""
        mtm, marked = mark_legs(book.legs, day_opts, self.m_opt, spot_px)
        trade_notional = sum(
            abs(float(l["n"])) * float(l["mid"]) * self.m_opt for l in marked
        )
        close_cost = option_trade_cost(
            trade_notional, self.option_fee_pct, self.option_slippage_pct
        )
        pnl = mtm - book.open_value
        f1 = forward_from_slice(
            day_opts[day_opts["expiry"].astype(str).str[:10] == book.expiry]
            if "expiry" in day_opts.columns
            else day_opts,
            spot_px,
        )
        if not math.isfinite(f1) or f1 <= 0:
            f1 = book.forward0
        r_hold = math.log(max(f1, 1e-12) / max(book.forward0, 1e-12))
        dt = max(trading_days_to_expiry(dates, book.open_date, d) / 252.0, 1.0 / 252.0)
        if book.theo_kind == "skew":
            theo = HigherOrderMomentReplicator.skewness_swap_payoff(
                r_hold, book.ivar, dt, book.iskew, book.units
            )
        else:
            theo = HigherOrderMomentReplicator.kurtosis_swap_payoff(
                r_hold, book.ivar, dt, book.ikurt, book.units
            )
        theo_ccy = theo * self.m_opt
        if book.theo_kind == "skew":
            realized_moment = (r_hold ** 3) / max((book.ivar * dt) ** 1.5, 1e-16)
        else:
            realized_moment = (r_hold ** 4) / max((book.ivar * dt) ** 2, 1e-16)
        scatter.append(
            {
                "d": d,
                "theo": round(theo_ccy, 4),
                "actual": round(pnl, 4),
                "role": book.role,
                "vintage_id": book.vintage_id or f"{book.open_date}_{book.expiry}",
                "realized_moment": float(realized_moment),
            }
        )
        vid = book.vintage_id or f"{book.open_date}_{book.expiry}"
        trades = [
            {
                "ticker": str(l.get("wind_code")),
                "asset_type": "OPTION",
                "leg_role": str(l.get("leg_role") or book.role),
                "action_type": "CLOSE",
                "vintage_id": vid,
                "qty": -float(l["n"]),
                "trade_price": float(l["mid"]),
                "notional": abs(float(l["n"])) * float(l["mid"]) * self.m_opt,
                "multiplier": self.m_opt,
                "strike": float(l["strike"]),
                "cp": l.get("cp"),
                "expiry": str(l.get("expiry") or book.expiry)[:10],
            }
            for l in marked
            if abs(float(l["n"])) > 1e-12
        ]
        return close_cost, pnl, trades

    def run(self) -> Dict[str, Any]:
        opt, spot, _fut, _cfg, opt_mtm = load_option_panel(self.universe)
        by_day = opt_by_day(opt)
        by_day_mtm = (
            opt_by_day(opt_mtm) if opt_mtm is not None and not opt_mtm.empty else by_day
        )
        dates = sorted(by_day.keys())
        if self.start_date:
            dates = [d for d in dates if d >= self.start_date]
        if self.end_date:
            dates = [d for d in dates if d <= self.end_date]
        spot = spot.reindex(dates).ffill()
        if len(dates) < 30:
            raise RuntimeError(
                f"insufficient HOM history for {self.product}: {len(dates)} days"
            )

        nav = float(self.initial_nav)
        books: List[OpenBook] = []
        rows: List[Dict[str, Any]] = []
        first_open_i: Optional[int] = None
        last_rebalance_i = -10**9
        scaling_events: List[Dict[str, Any]] = []
        iv_series: List[Dict[str, Any]] = []
        scatter: List[Dict[str, Any]] = []
        risk_util: List[Dict[str, Any]] = []
        last_strip_weights: List[Dict[str, Any]] = []
        max_n_books = 0
        self._ledger_days = []

        for i, d in enumerate(dates):
            day_opts = by_day[d]
            day_mtm = by_day_mtm.get(d, day_opts)
            spot_px = float(spot.loc[d]) if d in spot.index and pd.notna(spot.loc[d]) else None
            prev_nav = nav
            prev_seeds = self._prev_seeds(books)
            day_trades: List[Dict[str, Any]] = []

            # Force close books near exit_expiry (ladder front/deferred have distinct ids).
            close_vids = set()
            for book in books:
                exit_exp = book.exit_expiry or book.expiry
                if trading_days_to_expiry(dates, d, exit_exp) <= self.n_roll:
                    close_vids.add(book.vintage_id or f"{book.open_date}_{book.expiry}")

            still: List[OpenBook] = []
            close_cost = 0.0
            realized_pnl = 0.0
            for book in books:
                vid = book.vintage_id or f"{book.open_date}_{book.expiry}"
                must_close = vid in close_vids
                if must_close:
                    close_cost_i, pnl_i, trades_i = self._realize_close(
                        book, day_mtm, d, dates, spot_px, scatter
                    )
                    close_cost += close_cost_i
                    realized_pnl += pnl_i
                    day_trades.extend(trades_i)
                else:
                    still.append(book)
            books = still
            nav += realized_pnl - close_cost

            # Rebalance / open decision
            is_overlapping = self.inventory_mode == "overlapping"
            is_ladder = self.builder_name == "kurt_ts" and self.inventory_mode == "ladder"
            spaced = (i - last_rebalance_i) >= self.every_n
            if is_overlapping:
                # Vol RV style: keep stacking vintages on cadence; do not require empty book.
                need_open = spaced or last_rebalance_i < 0
            elif is_ladder:
                has_front = any(b.role.startswith("SHORT_KURT") for b in books)
                need_open = spaced or not has_front
            else:
                # Periodic single-book replace
                need_open = spaced or not books

            opened_today = False
            open_cost = 0.0
            if need_open:
                if is_overlapping:
                    pass  # leave existing vintages open
                elif is_ladder:
                    for book in list(books):
                        if not book.role.startswith("SHORT_KURT"):
                            continue
                        close_cost_i, pnl_i, trades_i = self._realize_close(
                            book, day_mtm, d, dates, spot_px, scatter
                        )
                        close_cost += close_cost_i
                        realized_pnl += pnl_i
                        nav += pnl_i - close_cost_i
                        day_trades.extend(trades_i)
                        books.remove(book)
                else:
                    # Periodic: close remaining before reopen
                    for book in list(books):
                        close_cost_i, pnl_i, trades_i = self._realize_close(
                            book, day_mtm, d, dates, spot_px, scatter
                        )
                        close_cost += close_cost_i
                        realized_pnl += pnl_i
                        nav += pnl_i - close_cost_i
                        day_trades.extend(trades_i)
                        books.remove(book)

                vnav = self._vintage_nav(nav)
                new_books: List[OpenBook] = []
                if self.builder_name == "kurt_ts":
                    built = self.build_kurt_ts(day_opts, dates, d, spot_px, vnav)
                    if built:
                        new_books = built
                else:
                    exp = select_expiry_in_dte_window(
                        day_opts, d, dates, self.dte_min, self.dte_max
                    )
                    if exp is not None:
                        sl = slice_expiry(day_opts, exp)
                        if self.builder_name == "long_skew":
                            b = self.build_long_skew(sl, spot_px, vnav, d)
                        elif self.builder_name == "short_kurt":
                            b = self.build_short_kurt(sl, spot_px, vnav, d)
                        elif self.builder_name == "kurt_corr":
                            b = self.build_kurt_corr(sl, spot_px, vnav, d)
                        else:
                            b = None
                        if b is not None:
                            b.expiry = exp
                            b.exit_expiry = b.exit_expiry or exp
                            new_books = [b]

                for book in new_books:
                    trade_notional = sum(
                        abs(float(l["n"])) * float(l["mid"]) * self.m_opt for l in book.legs
                    )
                    open_cost += option_trade_cost(
                        trade_notional, self.option_fee_pct, self.option_slippage_pct
                    )
                    risk = book.meta.get("risk") or {}
                    if risk.get("scaled"):
                        scaling_events.append(
                            {
                                "d": d,
                                "scale": risk.get("scale"),
                                "raw_leverage": risk.get("raw_leverage"),
                                "raw_stress": risk.get("raw_stress"),
                                "role": book.role,
                            }
                        )
                    risk_util.append(
                        {
                            "d": d,
                            "put_leverage": risk.get("raw_leverage"),
                            "stress_loss": risk.get("raw_stress"),
                            "put_cap": self.put_lev_cap,
                            "stress_cap": self.stress_cap,
                            "scale": risk.get("scale", 1.0),
                        }
                    )
                    last_strip_weights = [
                        {
                            "strike": float(l["strike"]),
                            "cp": l["cp"],
                            "n": float(l["n"]),
                            "moneyness": float(l["strike"]) / max(book.forward0, 1e-8),
                            "mid": float(l["mid"]),
                        }
                        for l in book.legs
                    ]
                    iv_series.append(
                        {
                            "d": d,
                            "ivar": book.ivar,
                            "iskew": None if not math.isfinite(book.iskew) else book.iskew,
                            "ikurt": None if not math.isfinite(book.ikurt) else book.ikurt,
                            "units": book.units,
                            "role": book.role,
                        }
                    )
                    vid = book.vintage_id or f"{book.open_date}_{book.expiry}"
                    day_trades.extend(
                        [
                            {
                                "ticker": str(l.get("wind_code")),
                                "asset_type": "OPTION",
                                "leg_role": str(l.get("leg_role") or book.role),
                                "action_type": "OPEN",
                                "vintage_id": vid,
                                "qty": float(l["n"]),
                                "trade_price": float(l["mid"]),
                                "notional": abs(float(l["n"])) * float(l["mid"]) * self.m_opt,
                                "multiplier": self.m_opt,
                                "strike": float(l["strike"]),
                                "cp": l.get("cp"),
                                "expiry": str(l.get("expiry") or book.expiry)[:10],
                            }
                            for l in book.legs
                            if abs(float(l["n"])) > 1e-12
                        ]
                    )
                    books.append(book)
                    opened_today = True

                if opened_today:
                    last_rebalance_i = i
                    if first_open_i is None:
                        first_open_i = i
                nav -= open_cost

            # Daily MTM of open books (unrealized into NAV)
            mtm_pnl = 0.0
            live_legs: List[Dict[str, Any]] = []
            for book in books:
                mtm, marked = mark_legs(book.legs, day_mtm, self.m_opt, spot_px)
                mtm_pnl += mtm - book.open_value
                # Reset open_value mark-to-market so next day incremental
                book.open_value = mtm
                book.legs = marked
                live_legs.extend(marked)

            nav_eod = nav + mtm_pnl
            # Fold MTM into nav for continuous path
            nav = nav_eod

            if prev_seeds or day_trades or books:
                self._ledger_days.append(
                    {
                        "trade_date": d,
                        "spot": spot_px,
                        "prev": prev_seeds,
                        "trades": day_trades,
                        "marks": self._eod_marks(books),
                        "mark_futures": False,
                        "gross_pnl": realized_pnl + mtm_pnl,
                    }
                )

            daily_ret = (nav / prev_nav - 1.0) if prev_nav > 0 else 0.0
            peak_so_far = max((r["nav"] for r in rows), default=nav)
            dd = nav / peak_so_far - 1.0 if peak_so_far > 0 else 0.0
            n_books = len(books)
            if n_books > max_n_books:
                max_n_books = n_books
            rows.append(
                {
                    "d": d,
                    "nav": nav,
                    "ret": daily_ret,
                    "dd": dd,
                    "transaction_cost": close_cost + open_cost,
                    "n_books": n_books,
                    "position": 1 if books else 0,
                }
            )

        return self._pack(
            rows,
            first_open_i,
            iv_series,
            scatter,
            last_strip_weights,
            risk_util,
            scaling_events,
            max_n_books=max_n_books,
        )

    def _prev_seeds(self, books: Sequence[OpenBook]) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for book in books:
            for leg in book.legs:
                rows.append(
                    {
                        "ticker": str(leg.get("wind_code")),
                        "asset_type": "OPTION",
                        "leg_role": str(leg.get("leg_role") or book.role),
                        "multiplier": self.m_opt,
                        "qty": float(leg.get("n") or 0.0),
                        "close": float(leg.get("mid") or 0.0),
                        "strike": float(leg.get("strike") or 0.0),
                        "cp": leg.get("cp"),
                        "expiry": str(leg.get("expiry") or book.expiry)[:10],
                    }
                )
        return rows

    def _eod_marks(self, books: Sequence[OpenBook]) -> Dict[str, Dict[str, Any]]:
        acc: Dict[str, Dict[str, float]] = {}
        meta: Dict[str, Dict[str, Any]] = {}
        for book in books:
            for leg in book.legs:
                ticker = str(leg.get("wind_code") or "")
                if not ticker:
                    continue
                slot = acc.setdefault(
                    ticker,
                    {
                        "qty": 0.0,
                        "delta": 0.0,
                        "gamma": 0.0,
                        "vega": 0.0,
                        "theta": 0.0,
                        "fwd_w": 0.0,
                        "fwd_abs": 0.0,
                        "close": float(leg.get("mid") or 0.0),
                    },
                )
                n = float(leg.get("n") or 0.0)
                slot["qty"] += n
                slot["delta"] += n * _finite(leg.get("delta"), 0.0)
                slot["gamma"] += n * _finite(leg.get("gamma"), 0.0)
                slot["vega"] += n * _finite(leg.get("vega"), 0.0)
                slot["theta"] += n * _finite(leg.get("theta"), 0.0)
                F = _finite(leg.get("forward"), float("nan"))
                if math.isfinite(F) and F > 0:
                    # Gross-lot weight: offsetting vintages must not inflate F.
                    slot["fwd_w"] += abs(n) * F
                    slot["fwd_abs"] += abs(n)
                slot["close"] = float(leg.get("mid") or 0.0)
                meta[ticker] = {
                    "strike": leg.get("strike"),
                    "cp": leg.get("cp"),
                    "expiry": str(leg.get("expiry") or book.expiry)[:10],
                }
        marks: Dict[str, Dict[str, Any]] = {}
        for ticker, slot in acc.items():
            q = slot["qty"]
            scale = (1.0 / q) if abs(q) > 1e-12 else 0.0
            fwd_abs = float(slot["fwd_abs"])
            fwd = (slot["fwd_w"] / fwd_abs) if fwd_abs > 1e-12 else float("nan")
            marks[ticker] = {
                "close": slot["close"],
                "delta": slot["delta"] * scale,
                "gamma": slot["gamma"] * scale,
                "vega": slot["vega"] * scale,
                "theta": slot["theta"] * scale,
                "forward": float(fwd) if math.isfinite(fwd) and fwd > 0 else None,
                "asset_type": "OPTION",
                "multiplier": self.m_opt,
                **meta.get(ticker, {}),
            }
        return marks

    def _pack(
        self,
        rows: List[Dict[str, Any]],
        first_open_i: Optional[int],
        iv_series: List[Dict[str, Any]],
        scatter: List[Dict[str, Any]],
        strip_weights: List[Dict[str, Any]],
        risk_util: List[Dict[str, Any]],
        scaling_events: List[Dict[str, Any]],
        max_n_books: int = 0,
    ) -> Dict[str, Any]:
        if first_open_i is None or first_open_i + 1 >= len(rows):
            raise RuntimeError(f"No {self.strategy_id} vintage opened for {self.product}")
        start_i = first_open_i + 1
        base_nav = float(rows[first_open_i]["nav"])
        perf = rows[start_i:]
        nav_s = pd.Series({r["d"]: float(r["nav"]) for r in perf})
        ret_s = pd.Series({r["d"]: float(r["ret"]) for r in perf})
        metrics: Dict[str, Any] = {}
        for name, yrs in (("1y", 1.0), ("3y", 3.0), ("5y", 5.0), ("max", None)):
            nav_w, ret_w = _slice_from_end(nav_s, ret_s, yrs)
            metrics[name] = _window_metrics(nav_w, ret_w)
            metrics[name]["start"] = str(nav_w.index[0]) if len(nav_w) else None
            metrics[name]["end"] = str(nav_w.index[-1]) if len(nav_w) else None

        # Drawdown series
        nav_arr = nav_s.astype(float)
        peak = nav_arr.cummax()
        dd = (nav_arr / peak - 1.0).astype(float)

        step = max(1, len(perf) // 800)
        idx = list(range(0, len(perf), step))
        if not idx or idx[-1] != len(perf) - 1:
            idx.append(len(perf) - 1)
        nav_chart = [
            {
                "d": perf[i]["d"],
                "nav": round(float(perf[i]["nav"]) / base_nav, 6),
                "dd": round(float(dd.loc[perf[i]["d"]]), 6) if perf[i]["d"] in dd.index else None,
                "sos": None,
            }
            for i in idx
        ]
        nav_daily = [
            {"d": r["d"], "nav": round(float(r["nav"]) / base_nav, 6)} for r in perf
        ]

        # Replication OLS
        if len(scatter) >= 2:
            xs = np.array([s["theo"] for s in scatter], dtype=float)
            ys = np.array([s["actual"] for s in scatter], dtype=float)
            mask = np.isfinite(xs) & np.isfinite(ys)
            xs, ys = xs[mask], ys[mask]
            if len(xs) >= 2 and float(np.var(xs)) > 1e-16:
                beta, alpha = np.polyfit(xs, ys, 1)
                yhat = alpha + beta * xs
                ss_res = float(np.sum((ys - yhat) ** 2))
                ss_tot = float(np.sum((ys - ys.mean()) ** 2))
                r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-16 else float("nan")
            else:
                alpha = beta = r2 = float("nan")
        else:
            alpha = beta = r2 = float("nan")

        # Cum risk premia spread from iv_series
        cum_prem = 0.0
        implied_vs_realized = []
        for pt in iv_series:
            # Use iskew/ikurt level as implied; realized filled on scatter close — proxy 0 here
            implied = pt.get("iskew") if pt.get("iskew") is not None else pt.get("ikurt")
            implied_vs_realized.append(
                {
                    "d": pt["d"],
                    "implied": None if implied is None else round(float(implied), 6),
                    "realized": None,
                    "spread_cum": round(cum_prem, 6),
                    "role": pt.get("role"),
                }
            )

        # Cumulative premia from scatter (actual - theo as residual; cum actual as premia proxy)
        cum_a = 0.0
        cum_t = 0.0
        for s in scatter:
            cum_a += float(s["actual"])
            cum_t += float(s["theo"])
            s["cum_actual"] = round(cum_a, 4)
            s["cum_theo"] = round(cum_t, 4)
            s["cum_spread"] = round(cum_a - cum_t, 4)

        # Fill realized proxy on iv series dates from nearby scatter
        scatter_by_d = {s["d"]: s for s in scatter}
        for pt in implied_vs_realized:
            s = scatter_by_d.get(pt["d"])
            if s:
                rm = s.get("realized_moment")
                pt["realized"] = None if rm is None else round(float(rm), 6)
                pt["spread_cum"] = s.get("cum_spread")

        summary = {
            "start": perf[0]["d"],
            "end": perf[-1]["d"],
            "n_days": len(perf),
            "final_nav": round(float(perf[-1]["nav"]), 2),
            "final_nav_multiple": round(float(perf[-1]["nav"]) / base_nav, 6),
            "total_cost": round(sum(float(r["transaction_cost"]) for r in perf), 2),
            "total_pnl": round(float(perf[-1]["nav"]) - base_nav, 2),
            "first_open": rows[first_open_i]["d"],
            "max_n_books": int(max_n_books),
        }

        # Ledger
        ledger_payload = self._ledger_payload()

        name = STRATEGY_NAMES.get(self.strategy_id, self.strategy_id)
        return {
            "strategy_id": self.strategy_id,
            "strategy_name": f"{name} · {self.cfg['label']} · {self.preset}",
            "description": (
                f"{self.cfg['label']} ({self.product}) higher-order moment QIS; "
                f"rebalance={self.rebalance}/{self.inventory_mode}; "
                f"depth=[{self.min_moneyness:.2f},{self.max_moneyness:.2f}]; "
                f"put_lev_cap={self.put_lev_cap}x; stress_cap={self.stress_cap}x @ -{self.shock_pct:.0%}."
            ),
            "legs": [
                {
                    "id": f"{self.product}_{self.builder_name}",
                    "weight": 1.0,
                    "product": self.product,
                    "tenor": "1M",
                }
            ],
            "params": {
                "initial_nav": self.initial_nav,
                "slippage_bp": round(self.option_slippage_pct * 1e4, 4),
                "fee_pct": round(self.option_fee_pct * 100.0, 6),
                "cost_rate": self.option_fee_pct + self.option_slippage_pct,
                "rebalance": self.rebalance,
                "signal_lag": "t close; roll n_roll sessions before expiry",
                "price": "mark to close: option mid_price=S_DQ_CLOSE",
                "universe": self.universe,
                "product": self.product,
                "preset": self.preset,
                "n_roll": self.n_roll,
                "dte_min": self.dte_min,
                "dte_max": self.dte_max,
                "min_moneyness": self.min_moneyness,
                "max_moneyness": self.max_moneyness,
                "depth_mode": self.depth_mode,
                "sigma_k": self.sigma_k,
                "put_lev_cap": self.put_lev_cap,
                "stress_cap": self.stress_cap,
                "shock_pct": self.shock_pct,
                "target_skew_units": self.target_skew_units,
                "target_kurt_units": self.target_kurt_units,
                "corridor_lo": self.corridor_lo,
                "corridor_hi": self.corridor_hi,
                "inventory_mode": self.inventory_mode,
                "vintage_frac": self.vintage_frac,
                "expected_concurrent": self._expected_concurrent()
                if self.inventory_mode == "overlapping"
                else 1,
                "deferred_tenor": self.deferred_tenor,
                "option_fee_pct": self.option_fee_pct,
                "option_slippage_pct": self.option_slippage_pct,
                "tenor_pair": cache_tenor_for(self.universe),
                "side_mode": CACHE_SIDE,
                "spread_mode": CACHE_SPREAD,
                "signal_mode": self.cache_sig,
                "m_opt": self.m_opt,
                "first_open": summary["first_open"],
                "start_date": self.start_date,
                "end_date": self.end_date,
            },
            "nav": nav_chart,
            "nav_daily": nav_daily,
            "metrics": metrics,
            "summary": summary,
            "hom": {
                "implied_vs_realized": implied_vs_realized,
                "replication_scatter": {
                    "points": scatter,
                    "alpha": None if not math.isfinite(alpha) else round(float(alpha), 6),
                    "beta": None if not math.isfinite(beta) else round(float(beta), 6),
                    "r2": None if not math.isfinite(r2) else round(float(r2), 6),
                },
                "strip_weights": strip_weights,
                "risk_utilization": risk_util,
                "scaling_events": scaling_events,
            },
            "signal": {
                "dates": [perf[i]["d"] for i in idx],
                "spread": [None for _ in idx],
                "position": [int(perf[i]["position"]) for i in idx],
                "signal_mode": self.strategy_id,
            },
            **ledger_payload,
        }

    def _ledger_payload(self) -> Dict[str, Any]:
        if not self._ledger_days:
            return {"ledger": {"available": False, "start": None, "end": None, "n_rows": 0}}
        ledger_df, blotter_df = build_position_ledger(self._ledger_days)
        by_day = portfolio_pnl_by_day(ledger_df)
        gap = 0.0
        for day in self._ledger_days:
            gross = day.get("gross_pnl")
            if gross is None:
                continue
            got = by_day.get(str(day["trade_date"])[:10], 0.0)
            gap = max(gap, abs(got - float(gross)))
        dates = [str(d) for d in ledger_df["trade_date"].tolist()] if not ledger_df.empty else []
        return {
            "position_pnl_ledger": _frame_records(ledger_df),
            "trade_blotter": _frame_records(blotter_df),
            "ledger": {
                "available": not ledger_df.empty,
                "start": dates[0] if dates else None,
                "end": dates[-1] if dates else None,
                "n_rows": int(len(ledger_df)),
                "max_abs_gap": gap,
            },
        }
