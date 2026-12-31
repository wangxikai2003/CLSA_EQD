"""Call Skew: near-month vega-neutral 1M call spread.

Daily overlapping vintages on the same near expiry as Vol RV:
  Long ATM call + short 30Δ OTM call, sized vega-neutral on the open day,
  then EOD Dollar-Δ futures hedge. No deferred strangle and no daily
  vega rebalance. Does not modify qis_long_skew or Vol RV cache keys.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from engine.black76 import black76_greeks
from engine.csi300_vol_rv_strategy import (
    DEFAULT_DAILY_BUDGET_FRAC,
    DEFAULT_LONG_DELTA_THR,
    HedgeLot,
    LegPos,
    N_ROLL,
    SHORT_MIN_DTE,
    VOL_RV_UNIVERSES,
    Vintage,
    BookState,
    Csi300VolRvEngine,
    cache_tenor_for,
    futures_expiry_by_code,
    normalize_universe,
    pick_atm_strike,
    pick_otm_strike_by_delta,
    select_short_expiry,
)
from engine.hedgers import OptionLot

STRATEGY_ID = "qis_call_skew"
STRATEGY_NAME = "Call Skew"
DEFAULT_TARGET_OTM_DELTA = 0.30
CACHE_SIDE = "call_skew"
CACHE_SPREAD = "vega_neutral"
CALL_SKEW_UNIVERSES = VOL_RV_UNIVERSES


def is_call_skew_strategy_id(strategy_id: Optional[str]) -> bool:
    return str(strategy_id or "").strip() == STRATEGY_ID


def call_skew_cache_tenor(universe: Optional[str] = None) -> str:
    return cache_tenor_for(normalize_universe(universe))


def call_skew_cache_sig(
    *,
    universe: str = "300",
    target_otm_delta: float = DEFAULT_TARGET_OTM_DELTA,
    daily_budget_frac: float = DEFAULT_DAILY_BUDGET_FRAC,
    n_roll: int = N_ROLL,
    short_min_dte: int = SHORT_MIN_DTE,
    long_delta_threshold: float = DEFAULT_LONG_DELTA_THR,
    option_fee_pct: float = 0.0,
    option_slippage_pct: float = 0.0,
    futures_fee_pct: float = 0.0,
    futures_slippage_pct: float = 0.0,
    fix_tc: float = 0.0,
    use_vol_bump_tc: bool = False,
    vega_hedge_open: bool = False,
    iv_spread_filter_enabled: bool = False,
    iv_spread_max: float = 0.0,
) -> str:
    uni = normalize_universe(universe)
    # Filter applies only to the fixed (vega-neutral) open. Hedge-open stays on the old key.
    filter_on = bool(iv_spread_filter_enabled) and not bool(vega_hedge_open)
    return (
        f"call_skew|u{uni}"
        f"|d{float(target_otm_delta):.4f}"
        f"|bud{float(daily_budget_frac):.6f}"
        f"|nr{int(n_roll)}"
        f"|dte{int(short_min_dte)}"
        f"|thr{float(long_delta_threshold):.4f}"
        f"|of{float(option_fee_pct):.6f}"
        f"|os{float(option_slippage_pct):.6f}"
        f"|ff{float(futures_fee_pct):.6f}"
        f"|fs{float(futures_slippage_pct):.6f}"
        f"|ftc{float(fix_tc):.4f}"
        f"|vb{1 if use_vol_bump_tc else 0}"
        + ("|vh1" if vega_hedge_open else "")
        + (f"|isf1|ism{float(iv_spread_max):.6f}" if filter_on else "")
    )


def vega_neutral_short_lots(
    n_atm: float,
    vega_atm: float,
    vega_otm: float,
) -> Optional[float]:
    """Short OTM lots so n_atm·vega_atm + n_otm·vega_otm ≈ 0."""
    if not (math.isfinite(n_atm) and n_atm > 0):
        return None
    if not (math.isfinite(vega_atm) and vega_atm > 0):
        return None
    if not (math.isfinite(vega_otm) and vega_otm > 1e-12):
        return None
    n_otm = -float(n_atm) * float(vega_atm) / float(vega_otm)
    if not math.isfinite(n_otm) or abs(n_otm) <= 1e-12:
        return None
    return float(n_otm)


SKEW_SPREAD_WINDOW = 252
SKEW_SPREAD_MIN_OBS = 20


def cash_vega(n: float, vega: float, multiplier: float) -> float:
    """Ledger cash vega: n · (vega/100) · multiplier, +1 vol point."""
    return float(n) * (float(vega) / 100.0) * float(multiplier)


def past_spread_median(
    history: Sequence[float],
    *,
    window: int = SKEW_SPREAD_WINDOW,
    min_obs: int = SKEW_SPREAD_MIN_OBS,
) -> Optional[float]:
    """Median of up to ``window`` prior finite spreads. None until ``min_obs``."""
    past = [float(x) for x in history if math.isfinite(float(x))]
    past = past[-max(1, int(window)) :]
    if len(past) < int(min_obs):
        return None
    ordered = sorted(past)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return 0.5 * (float(ordered[mid - 1]) + float(ordered[mid]))


def call_skew_spread_median_series(
    spread: Sequence[Optional[float]],
    *,
    window: int = SKEW_SPREAD_WINDOW,
    min_obs: int = SKEW_SPREAD_MIN_OBS,
) -> List[Optional[float]]:
    """Causal past-window median of ATM−OTM, excluding the current day."""
    hist: List[float] = []
    out: List[Optional[float]] = []
    for raw in spread:
        out.append(past_spread_median(hist, window=window, min_obs=min_obs))
        if raw is None:
            continue
        val = float(raw)
        if math.isfinite(val):
            hist.append(val)
    return out


def skew_spread_side(
    today_spread: float,
    history: Sequence[float],
    *,
    window: int = SKEW_SPREAD_WINDOW,
    min_obs: int = SKEW_SPREAD_MIN_OBS,
) -> Optional[str]:
    """Which side is rich versus the past window. Uses prior days only.

    ``atm_rich`` when ATM(IV)−OTM(IV) is above the past median.
    ``otm_rich`` when that spread is below the past median.
    """
    if not math.isfinite(float(today_spread)):
        return None
    median = past_spread_median(history, window=window, min_obs=min_obs)
    if median is None:
        return None
    if float(today_spread) > median + 1e-12:
        return "atm_rich"
    if float(today_spread) < median - 1e-12:
        return "otm_rich"
    return None


def iv_spread_open_allowed(
    atm_iv: float,
    otm_iv: float,
    iv_spread_max: float,
) -> Tuple[bool, str, Optional[float]]:
    """Fixed-mode open gate on the contracts the engine would trade today.

    Missing or non-positive ATM/OTM IV does not open. Otherwise open only when
    ATM IV − OTM IV is strictly below ``iv_spread_max``.
    """
    try:
        atm = float(atm_iv)
        otm = float(otm_iv)
        cap = float(iv_spread_max)
    except (TypeError, ValueError):
        return False, "missing_iv", None
    if not (math.isfinite(atm) and atm > 0 and math.isfinite(otm) and otm > 0):
        return False, "missing_iv", None
    if not math.isfinite(cap):
        return False, "missing_iv", None
    spread = atm - otm
    if spread >= cap:
        return False, "spread_ge_threshold", float(spread)
    return True, "open", float(spread)


def apply_vega_hedge_open(
    *,
    n_atm: float,
    n_otm: float,
    vega_atm: float,
    vega_otm: float,
    multiplier: float,
    book_cash_vega: float,
    rich_side: Optional[str],
) -> Tuple[float, float]:
    """Tilt today's open so the new vintage offsets pre-open book cash vega.

    Baseline lots are already vega-neutral. The hedge vega is applied on the
    rich side: ATM rich adjusts the ATM buy, OTM rich adjusts the OTM sale.
    ATM lots stay non-negative; if that cap leaves residual hedge vega, the
    residual is applied on the OTM leg. OTM may flip from short to long.
    """
    if rich_side not in ("atm_rich", "otm_rich"):
        return float(n_atm), float(n_otm)
    if not math.isfinite(float(book_cash_vega)) or abs(float(book_cash_vega)) <= 1e-8:
        return float(n_atm), float(n_otm)
    unit_atm = cash_vega(1.0, vega_atm, multiplier)
    unit_otm = cash_vega(1.0, vega_otm, multiplier)
    if not (math.isfinite(unit_atm) and unit_atm > 1e-12 and math.isfinite(unit_otm) and unit_otm > 1e-12):
        return float(n_atm), float(n_otm)

    need = -float(book_cash_vega)
    n_atm_h = float(n_atm)
    n_otm_h = float(n_otm)
    if rich_side == "atm_rich":
        n_atm_h = float(n_atm) + need / unit_atm
        if n_atm_h < 0.0:
            residual = n_atm_h * unit_atm
            n_atm_h = 0.0
            n_otm_h = float(n_otm) + residual / unit_otm
    else:
        n_otm_h = float(n_otm) + need / unit_otm
    return float(n_atm_h), float(n_otm_h)


class CallSkewEngine(Csi300VolRvEngine):
    """Near-month long ATM / short 30Δ call spread, vega-neutral at open."""

    def __init__(
        self,
        initial_nav: float = 100_000_000.0,
        universe: str = "300",
        target_otm_delta: float = DEFAULT_TARGET_OTM_DELTA,
        long_delta_threshold: float = DEFAULT_LONG_DELTA_THR,
        hedger_mode: str = "eod_close",
        daily_budget_frac: float = DEFAULT_DAILY_BUDGET_FRAC,
        n_roll: int = N_ROLL,
        short_min_dte: int = SHORT_MIN_DTE,
        option_fee_pct: float = 0.0,
        option_slippage_pct: float = 0.0,
        futures_fee_pct: float = 0.0,
        futures_slippage_pct: float = 0.0,
        fix_tc: float = 0.0,
        use_vol_bump_tc: bool = False,
        run_ablation: bool = False,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        vega_hedge_open: bool = False,
        iv_spread_filter_enabled: bool = False,
        iv_spread_max: float = 0.0,
    ) -> None:
        self.vega_hedge_open = bool(vega_hedge_open)
        self.iv_spread_filter_enabled = bool(iv_spread_filter_enabled) and not self.vega_hedge_open
        self.iv_spread_max = float(iv_spread_max)
        self._skew_spread_hist: List[float] = []
        self._iv_filter_skips: List[Dict[str, Any]] = []
        self._iv_filter_opens = 0
        self._open_day_log: Dict[str, Dict[str, Any]] = {}
        super().__init__(
            initial_nav=initial_nav,
            tilt="carry",
            universe=universe,
            target_otm_delta=target_otm_delta,
            long_delta_threshold=long_delta_threshold,
            hedger_mode=hedger_mode,
            book_mode="short_only",
            short_structure="call",
            short_strike_mode="atm",
            daily_budget_frac=daily_budget_frac,
            n_roll=n_roll,
            short_min_dte=short_min_dte,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            run_ablation=False,
            start_date=start_date,
            end_date=end_date,
        )

    def _call_leg_from_row(
        self,
        r0: pd.Series,
        *,
        n: float,
        leg: str,
        forward: float,
        greeks: Optional[Dict[str, float]] = None,
    ) -> Optional[LegPos]:
        K = float(r0["strike"])
        iv = float(r0["iv"])
        ttm = float(r0["ttm"])
        rr = float(r0["r"]) if pd.notna(r0["r"]) else 0.02
        F = (
            float(r0["forward"])
            if pd.notna(r0["forward"]) and float(r0["forward"]) > 0
            else float(forward)
        )
        mid = float(r0["mid_price"])
        if not (math.isfinite(mid) and mid > 0 and math.isfinite(iv) and iv > 0):
            return None
        g = greeks or black76_greeks(F, K, ttm, iv, rr, "C")
        if g is None:
            return None
        return LegPos(
            wind_code=str(r0["wind_code"]),
            expiry=str(r0["expiry"])[:10],
            strike=K,
            cp="C",
            n=float(n),
            mid=mid,
            iv=iv,
            ttm=ttm,
            forward=F,
            r=rr,
            delta=float(g["delta"]),
            gamma=float(g["gamma"]),
            vega=float(g["vega"]),
            theta=float(g["theta"]),
            leg=leg,
        )

    def _open_vintage(
        self,
        d: str,
        dates: Sequence[str],
        day_opts: pd.DataFrame,
        nav: float,
        leverage: float,
        vintage_id: str,
        book: Optional[BookState] = None,
    ) -> Optional[Vintage]:
        del leverage
        budget = max(self.daily_budget_frac * nav, 0.0)
        if budget <= 0 or day_opts is None or day_opts.empty:
            return None
        try:
            i0 = list(dates).index(d)
        except ValueError:
            i0 = 0

        short_exp = select_short_expiry(day_opts, d, dates, self.short_min_dte)
        if short_exp is None:
            return None
        short_slice = day_opts[day_opts["expiry"].astype(str).str[:10] == short_exp]
        if short_slice.empty:
            return None
        F_s = float(short_slice["forward"].median())
        if not (math.isfinite(F_s) and F_s > 0):
            return None

        K_atm = pick_atm_strike(short_slice, F_s)
        if K_atm is None:
            return None
        atm_row = short_slice[(short_slice["strike"] == K_atm) & (short_slice["cp"] == "C")]
        if atm_row.empty:
            return None
        atm_mid = float(atm_row.iloc[0]["mid_price"])
        if not (math.isfinite(atm_mid) and atm_mid > 1e-12):
            return None
        n_atm = budget / (atm_mid * self.m_opt)
        if n_atm <= 0:
            return None

        picked = pick_otm_strike_by_delta(
            short_slice, "C", F_s, float(self.target_otm_delta)
        )
        if picked is None:
            return None
        K_otm, g_otm, otm_r0 = picked
        if abs(float(K_otm) - float(K_atm)) < 1e-9:
            return None

        atm_iv = float(atm_row.iloc[0]["iv"])
        otm_iv = float(otm_r0["iv"])
        spread = atm_iv - otm_iv if math.isfinite(atm_iv) and math.isfinite(otm_iv) else float("nan")
        if self.iv_spread_filter_enabled:
            allowed, reason, gated = iv_spread_open_allowed(atm_iv, otm_iv, self.iv_spread_max)
            if not allowed:
                skip = {
                    "date": str(d)[:10],
                    "reason": reason,
                    "atm_iv": atm_iv if math.isfinite(atm_iv) else None,
                    "otm_iv": otm_iv if math.isfinite(otm_iv) else None,
                    "spread": gated if gated is not None else (float(spread) if math.isfinite(spread) else None),
                    "atm_strike": float(K_atm),
                    "otm_strike": float(K_otm),
                    "expiry": str(short_exp)[:10],
                }
                self._iv_filter_skips.append(skip)
                self._open_day_log[str(d)[:10]] = {
                    "opened": 0,
                    "filtered": 1,
                    "reason": reason,
                    "spread": skip["spread"],
                    "atm_iv": skip["atm_iv"],
                    "otm_iv": skip["otm_iv"],
                }
                return None

        long_leg = self._call_leg_from_row(
            atm_row.iloc[0], n=n_atm, leg="long", forward=F_s
        )
        if long_leg is None:
            return None
        n_otm = vega_neutral_short_lots(n_atm, long_leg.vega, float(g_otm["vega"]))
        if n_otm is None:
            return None

        if self.vega_hedge_open:
            rich = skew_spread_side(spread, self._skew_spread_hist)
            book_vega = self._book_cash_vega(book)
            n_atm, n_otm = apply_vega_hedge_open(
                n_atm=n_atm,
                n_otm=n_otm,
                vega_atm=float(long_leg.vega),
                vega_otm=float(g_otm["vega"]),
                multiplier=self.m_opt,
                book_cash_vega=book_vega,
                rich_side=rich,
            )
        if math.isfinite(spread):
            self._skew_spread_hist.append(float(spread))

        legs: List[LegPos] = []
        if abs(float(n_atm)) > 1e-12:
            long_leg = self._call_leg_from_row(
                atm_row.iloc[0],
                n=n_atm,
                leg="long" if n_atm > 0 else "short",
                forward=F_s,
            )
            if long_leg is None:
                return None
            legs.append(long_leg)
        if abs(float(n_otm)) > 1e-12:
            otm_leg = self._call_leg_from_row(
                otm_r0,
                n=n_otm,
                leg="long" if n_otm > 0 else "short",
                forward=F_s,
                greeks=g_otm,
            )
            if otm_leg is None:
                return None
            legs.append(otm_leg)
        if not legs:
            return None
        if self.iv_spread_filter_enabled:
            self._iv_filter_opens += 1
            self._open_day_log[str(d)[:10]] = {
                "opened": 1,
                "filtered": 0,
                "reason": "open",
                "spread": float(spread) if math.isfinite(spread) else None,
                "atm_iv": atm_iv if math.isfinite(atm_iv) else None,
                "otm_iv": otm_iv if math.isfinite(otm_iv) else None,
            }

        premium_pct = atm_mid / F_s if F_s > 0 else float("nan")
        prem_f = float(premium_pct) if math.isfinite(premium_pct) else float("nan")
        return Vintage(
            vintage_id=vintage_id,
            open_date=d,
            short_expiry=short_exp,
            long_expiry=short_exp,
            exit_date=self._exit_date_for_expiry(dates, i0, short_exp),
            legs=legs,
            leverage=1.0,
            premium_pct=prem_f,
            premium_receive_pct=float("nan"),
            premium_pay_pct=prem_f,
        )

    def _book_cash_vega(self, book: Optional[BookState]) -> float:
        if book is None:
            return 0.0
        total = 0.0
        for vintage in book.vintages:
            for leg in vintage.legs:
                total += cash_vega(float(leg.n), float(leg.vega), self.m_opt)
        return float(total)

    def _target_hedges(
        self,
        book: BookState,
        lots: Sequence[OptionLot],
        ranked: pd.DataFrame,
        *,
        thr: float,
        flatten_short: bool,
    ) -> Tuple[List[HedgeLot], float]:
        """Flatten combined near-month Dollar Δ onto the nearest ranked future."""
        del book, thr, flatten_short
        live = [lot for lot in lots if abs(float(lot.n)) > 1e-12]
        if not live or ranked is None or ranked.empty:
            return [], 0.0
        short_row = ranked.iloc[0]
        short_px = self._positive_px(short_row["close"])
        dollar = sum(self._lot_dollar_delta(lot, short_px) for lot in live)
        if abs(dollar) <= 1e-8 or not math.isfinite(short_px):
            return [], 0.0
        return (
            [
                HedgeLot(
                    code=str(short_row["wind_code"]),
                    qty=self._dollar_delta_to_fut(dollar, short_px),
                    role="short",
                    tenor_ym=str(short_row.get("contract_ym") or ""),
                )
            ],
            0.0,
        )

    def run(self) -> Dict[str, Any]:
        self._holdings_rows = []
        self._ledger_days = []
        opt, spot, fut = self._load()
        self._fut_expiry = futures_expiry_by_code(fut, self.fut_root)
        opt_by_day = {td: g.copy() for td, g in opt.groupby("trade_date")}
        fut_by_day = self._fut_map(fut)
        dates = sorted(set(opt_by_day) & set(spot.index) & set(fut_by_day))
        if self.start_date:
            dates = [d for d in dates if d >= self.start_date]
        if self.end_date:
            dates = [d for d in dates if d <= self.end_date]
        if self.start_date or self.end_date:
            min_days = 60
        elif str(self.cfg.get("db") or "") == "commodity":
            min_days = 60
        else:
            min_days = 300
        if len(dates) < min_days:
            raise RuntimeError(f"Insufficient Call Skew history: {len(dates)} days")

        self._skew_spread_hist = []
        self._iv_filter_skips = []
        self._iv_filter_opens = 0
        self._open_day_log = {}
        # Disable Vol RV dynamic L: it would rescale only the ATM long leg
        # and break open-day vega neutrality. Daily Dollar Δ hedge still runs.
        step3 = self._simulate_book(
            label="step3",
            dates=dates,
            opt_by_day=opt_by_day,
            fut_by_day=fut_by_day,
            spot=spot,
            use_dynamic_leverage=False,
            flatten_long=True,
            premium_hist_seed=[],
            record_holdings=True,
        )
        iv_history = self._build_iv_history(dates, opt_by_day, spot)
        iv_history.update(self.build_call_skew_iv_series(dates, opt_by_day))
        if self.iv_spread_filter_enabled:
            skip_dates = {str(row.get("date") or "")[:10] for row in self._iv_filter_skips}
            iv_history["call_skew_iv_filter_skip"] = [
                1 if str(d)[:10] in skip_dates else 0 for d in dates
            ]
            meta = dict(iv_history.get("call_skew_iv_meta") or {})
            meta["iv_spread_filter_enabled"] = True
            meta["iv_spread_max"] = float(self.iv_spread_max)
            meta["iv_spread_filter_rule"] = "open only when ATM IV − OTM IV < iv_spread_max; missing IV skips"
            iv_history["call_skew_iv_meta"] = meta
        packed = self._pack({"step3_dynamic_leverage": step3}, iv_history=iv_history)
        if self.iv_spread_filter_enabled:
            packed["call_skew_open_daily"] = self._call_skew_open_daily(dates)
        return packed

    def _call_skew_open_daily(self, dates: Sequence[str]) -> Dict[str, Any]:
        """Per-day open / filter flags from this filtered run. Not a spread recompute."""
        opened: List[int] = []
        filtered: List[int] = []
        spread: List[Optional[float]] = []
        reason: List[Optional[str]] = []
        for d in dates:
            row = self._open_day_log.get(str(d)[:10]) or {}
            opened.append(int(row.get("opened") or 0))
            filtered.append(int(row.get("filtered") or 0))
            raw = row.get("spread")
            spread.append(None if raw is None else float(raw))
            reason.append(None if not row else str(row.get("reason") or "") or None)
        return {
            "dates": [str(d)[:10] for d in dates],
            "opened": opened,
            "filtered": filtered,
            "spread": spread,
            "reason": reason,
            "iv_spread_max": float(self.iv_spread_max),
            "note": "opened/filtered come from the engine open decision on that session's ATM and target-delta OTM calls",
        }

    def build_call_skew_iv_series(
        self,
        dates: Sequence[str],
        opt_by_day: Dict[str, pd.DataFrame],
    ) -> Dict[str, Any]:
        """Near-month ATM call IV, target-delta OTM call IV, and ATM−OTM spread."""
        atm_iv: List[Optional[float]] = []
        otm_iv: List[Optional[float]] = []
        spread: List[Optional[float]] = []
        for d in dates:
            day = opt_by_day.get(d, pd.DataFrame())
            a, o = self._call_skew_iv_pair(day, d, dates)
            atm_iv.append(a)
            otm_iv.append(o)
            if a is None or o is None:
                spread.append(None)
            else:
                spread.append(float(a) - float(o))
        return {
            "call_skew_atm_iv": atm_iv,
            "call_skew_otm_iv": otm_iv,
            "call_skew_iv_spread": spread,
            "call_skew_iv_spread_median": call_skew_spread_median_series(spread),
            "call_skew_iv_meta": {
                "target_otm_delta": self.target_otm_delta,
                "short_min_dte": self.short_min_dte,
                "unit": "absolute_vol",
                "spread": "atm_iv - otm_iv",
                "spread_median_window": SKEW_SPREAD_WINDOW,
                "spread_median_min_obs": SKEW_SPREAD_MIN_OBS,
                "spread_median": "prior finite spreads only",
            },
        }

    def _call_skew_iv_pair(
        self,
        day_opts: pd.DataFrame,
        d: str,
        dates: Sequence[str],
    ) -> Tuple[Optional[float], Optional[float]]:
        if day_opts is None or day_opts.empty:
            return None, None
        short_exp = select_short_expiry(day_opts, d, dates, self.short_min_dte)
        if short_exp is None:
            return None, None
        short_slice = day_opts[day_opts["expiry"].astype(str).str[:10] == short_exp]
        if short_slice.empty:
            return None, None
        F_s = float(short_slice["forward"].median())
        if not (math.isfinite(F_s) and F_s > 0):
            return None, None
        atm_iv: Optional[float] = None
        K_atm = pick_atm_strike(short_slice, F_s)
        if K_atm is not None:
            atm_row = short_slice[(short_slice["strike"] == K_atm) & (short_slice["cp"] == "C")]
            if not atm_row.empty:
                iv = float(atm_row.iloc[0]["iv"])
                if math.isfinite(iv) and iv > 0:
                    atm_iv = iv
        otm_iv: Optional[float] = None
        picked = pick_otm_strike_by_delta(
            short_slice, "C", F_s, float(self.target_otm_delta)
        )
        if picked is not None:
            iv = float(picked[2]["iv"])
            if math.isfinite(iv) and iv > 0:
                otm_iv = iv
        return atm_iv, otm_iv

    def _pack(
        self,
        ablations: Dict[str, Dict[str, Any]],
        iv_history: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        out = super()._pack(ablations, iv_history=iv_history)
        sig = call_skew_cache_sig(
            universe=self.universe,
            target_otm_delta=self.target_otm_delta,
            daily_budget_frac=self.daily_budget_frac,
            n_roll=self.n_roll,
            short_min_dte=self.short_min_dte,
            long_delta_threshold=self.long_delta_threshold,
            option_fee_pct=self.option_fee_pct,
            option_slippage_pct=self.option_slippage_pct,
            futures_fee_pct=self.futures_fee_pct,
            futures_slippage_pct=self.futures_slippage_pct,
            fix_tc=self.fix_tc,
            use_vol_bump_tc=self.use_vol_bump_tc,
            vega_hedge_open=self.vega_hedge_open,
            iv_spread_filter_enabled=self.iv_spread_filter_enabled,
            iv_spread_max=self.iv_spread_max,
        )
        out["strategy_id"] = STRATEGY_ID
        out["strategy_name"] = STRATEGY_NAME
        out["description"] = (
            f"{self.cfg['label']} ({self.product}/{self.fut_root}) overlapping daily "
            f"1M call spreads: long ATM call / short {self.target_otm_delta:.2f}Δ call, "
            + (
                "vega-hedged at open against the live book, "
                if self.vega_hedge_open
                else "vega-neutral at open, "
            )
            + (
                f"skip new open when ATM IV − OTM IV ≥ {self.iv_spread_max:.4f}, "
                if self.iv_spread_filter_enabled
                else ""
            )
            + "EOD Dollar-Δ futures hedge. No deferred tenor."
        )
        out["legs"] = [
            {
                "id": f"{self.product}_long_atm_call",
                "weight": 1.0,
                "product": self.product,
                "tenor": "1M",
            },
            {
                "id": f"{self.product}_short_otm30_call",
                "weight": -1.0,
                "product": self.product,
                "tenor": "1M",
            },
            {
                "id": f"{self.fut_root}_hedge",
                "weight": 0.0,
                "product": self.fut_root,
                "tenor": "front",
            },
        ]
        params = dict(out.get("params") or {})
        params.update(
            {
                "universe": self.universe,
                "product": self.product,
                "fut_root": self.fut_root,
                "target_otm_delta": self.target_otm_delta,
                "long_delta_threshold": self.long_delta_threshold,
                "daily_budget_frac": self.daily_budget_frac,
                "n_roll": self.n_roll,
                "short_min_dte": self.short_min_dte,
                "rebalance": (
                    "daily overlapping 1M vintage + EOD combined Dollar-Δ hedge "
                    "on the nearest future"
                ),
                "signal_lag": "t close; options and dated futures roll the session before expiry (n_roll)",
                "tenor_pair": self.cache_tenor,
                "side_mode": CACHE_SIDE,
                "spread_mode": CACHE_SPREAD,
                "signal_mode": sig,
                "vega_neutral": not self.vega_hedge_open,
                "vega_hedge_open": self.vega_hedge_open,
                "skew_spread_window": SKEW_SPREAD_WINDOW,
                "near_month_only": True,
            }
        )
        if self.iv_spread_filter_enabled:
            reasons: Dict[str, int] = {}
            for row in self._iv_filter_skips:
                key = str(row.get("reason") or "unknown")
                reasons[key] = int(reasons.get(key, 0)) + 1
            params.update(
                {
                    "iv_spread_filter_enabled": True,
                    "iv_spread_max": float(self.iv_spread_max),
                    "iv_spread_filter_rule": (
                        "fixed open only; same-day ATM/OTM call IV on the contracts "
                        "selected for the open; skip when spread >= threshold or IV missing"
                    ),
                }
            )
            summary = dict(out.get("summary") or {})
            summary["n_opens"] = int(self._iv_filter_opens)
            summary["n_iv_spread_filtered"] = int(len(self._iv_filter_skips))
            summary["iv_spread_filter_reasons"] = reasons
            out["summary"] = summary
            out["iv_spread_filter_skips"] = list(self._iv_filter_skips)
        out["params"] = params
        signal = dict(out.get("signal") or {})
        signal["signal_mode"] = STRATEGY_ID
        out["signal"] = signal
        out["ablation"] = {}
        return out


def run_call_skew(**kwargs: Any) -> Dict[str, Any]:
    return CallSkewEngine(**kwargs).run()


# Re-export for tests that inspect roll windows without importing Vol RV internals.
__all__ = [
    "STRATEGY_ID",
    "STRATEGY_NAME",
    "DEFAULT_TARGET_OTM_DELTA",
    "CACHE_SIDE",
    "CACHE_SPREAD",
    "CallSkewEngine",
    "call_skew_cache_sig",
    "is_call_skew_strategy_id",
    "run_call_skew",
    "vega_neutral_short_lots",
    "apply_vega_hedge_open",
    "skew_spread_side",
    "past_spread_median",
    "call_skew_spread_median_series",
    "iv_spread_open_allowed",
]
