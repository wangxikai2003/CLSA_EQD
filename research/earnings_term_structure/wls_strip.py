"""Bounded multi-expiry WLS strip of earnings jump variance vs background vol.

Canonical units
---------------
Input ``atm_var`` / ``ExpiryVariancePoint.variance`` is **annualized** variance.
``T_eff`` is annualized effective variance time (NYSE weights / 344.55).
Therefore the intercept ``alpha_bg_var`` is **annualized background variance**
(NOT daily). No division by 252 is applied inside the regression.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Sequence

import numpy as np
import pandas as pd
from scipy.optimize import lsq_linear

from .atm_term_structure import ATMConfig, build_expiry_atm_panel
from .effective_variance_time import (
    CalendarConfig,
    TradingCalendar,
    classify_expiries,
)
from .interfaces import (
    ALPHA_BG_VAR_FLOOR,
    IE_EPS,
    ExpiryVariancePoint,
    StrippingResult,
)


@dataclass
class TermStructureResult:
    """Backward-compatible strip result; canonical fields use institutional names."""

    ticker: str
    quote_date: date
    ead_date: date
    implied_earning_move: float
    background_vol: float
    alpha_bg_var: float
    beta_jump_var: float
    beta_tstat: float
    r_squared: float
    num_expiries: int
    max_resid_expiry: date | None
    max_std_resid: float
    status: str
    calendar_source: str = ""
    alpha_floor_hit: bool = False
    expiry_panel: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)
    diagnostics: dict[str, Any] = field(default_factory=dict, repr=False)

    # ---- deprecated aliases (read-only) ----
    @property
    def implied_move(self) -> float:
        return self.implied_earning_move

    @property
    def clean_vol(self) -> float:
        return self.background_vol

    @property
    def alpha(self) -> float:
        return self.alpha_bg_var

    @property
    def beta(self) -> float:
        return self.beta_jump_var

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("expiry_panel", None)
        return d

    def to_stripping_result(self) -> StrippingResult:
        return StrippingResult(
            implied_earning_move=self.implied_earning_move,
            background_vol=self.background_vol,
            alpha_bg_var=self.alpha_bg_var,
            beta_jump_var=self.beta_jump_var,
            beta_tstat=self.beta_tstat,
            r_squared=self.r_squared,
            num_expiries=self.num_expiries,
            status=self.status,
            max_resid_expiry=self.max_resid_expiry,
            max_std_resid=self.max_std_resid,
            alpha_floor_hit=self.alpha_floor_hit,
            diagnostics=dict(self.diagnostics or {}),
        )


def _bounded_wls_fit(
    y: np.ndarray,
    x: np.ndarray,
    w: np.ndarray,
    *,
    alpha_floor: float = ALPHA_BG_VAR_FLOOR,
    beta_floor: float = 0.0,
) -> dict[str, float | np.ndarray | bool]:
    """Fit y = α + β x with weighted bounded least squares (α≥α_floor, β≥0)."""
    y = np.asarray(y, dtype=float)
    x = np.asarray(x, dtype=float)
    w = np.asarray(w, dtype=float)
    n = len(y)
    X = np.column_stack([np.ones(n), x])
    sw = np.sqrt(np.clip(w, 1e-18, None))
    Xw = X * sw[:, None]
    yw = y * sw

    lb = np.array([alpha_floor, beta_floor], dtype=float)
    ub = np.array([np.inf, np.inf], dtype=float)
    try:
        sol = lsq_linear(Xw, yw, bounds=(lb, ub), method="trf", lsmr_tol="auto")
        beta_hat = np.asarray(sol.x, dtype=float)
        ok = bool(sol.success) or np.all(np.isfinite(beta_hat))
    except Exception:
        beta_hat = np.array([np.nan, np.nan])
        ok = False

    if not ok or not np.all(np.isfinite(beta_hat)):
        return {
            "alpha": float("nan"),
            "beta": float("nan"),
            "beta_tstat": float("nan"),
            "r_squared": float("nan"),
            "resid": np.full(n, np.nan),
            "std_resid": np.full(n, np.nan),
            "yhat": np.full(n, np.nan),
            "alpha_floor_hit": False,
            "beta_floor_hit": False,
        }

    alpha = float(beta_hat[0])
    beta = float(beta_hat[1])
    alpha_floor_hit = bool(np.isfinite(alpha) and abs(alpha - alpha_floor) <= 1e-10 * max(1.0, alpha_floor))
    beta_floor_hit = bool(np.isfinite(beta) and beta <= beta_floor + 1e-12)

    yhat = X @ beta_hat
    resid = y - yhat
    ybar = np.average(y, weights=w)
    ss_tot = float(np.sum(w * (y - ybar) ** 2))
    ss_res = float(np.sum(w * resid ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")

    # Approximate SE via unconstrained weighted Hessian at the bounded solution.
    xtwx = Xw.T @ Xw
    try:
        cov = np.linalg.inv(xtwx) * (ss_res / max(n - 2, 1))
        se_beta = float(np.sqrt(max(cov[1, 1], 0.0)))
    except np.linalg.LinAlgError:
        se_beta = float("nan")
    tstat = (
        float(beta / se_beta)
        if se_beta and np.isfinite(se_beta) and se_beta > 0
        else float("nan")
    )

    sigma2 = ss_res / max(n - 2, 1)
    std_resid = resid / np.sqrt(np.clip(sigma2 / np.clip(w, 1e-18, None), 1e-18, None))

    return {
        "alpha": alpha,
        "beta": beta,
        "beta_tstat": tstat,
        "r_squared": float(r2),
        "resid": resid,
        "std_resid": std_resid,
        "yhat": yhat,
        "alpha_floor_hit": alpha_floor_hit,
        "beta_floor_hit": beta_floor_hit,
    }


def fit_bounded_wls_from_points(
    expiry_points: Sequence[ExpiryVariancePoint],
    *,
    alpha_floor: float = ALPHA_BG_VAR_FLOOR,
    beta_floor: float = 0.0,
) -> StrippingResult:
    """Fit Dubinsky strip from standardized expiry variance points."""
    pts = [
        p
        for p in expiry_points
        if np.isfinite(p.variance)
        and np.isfinite(p.x)
        and np.isfinite(p.weight)
        and p.weight > 0
    ]
    n = len(pts)
    empty = StrippingResult(
        implied_earning_move=float("nan"),
        background_vol=float("nan"),
        alpha_bg_var=float("nan"),
        beta_jump_var=float("nan"),
        beta_tstat=float("nan"),
        r_squared=float("nan"),
        num_expiries=n,
        status="INSUFFICIENT_EXPIRIES",
    )
    if n < 2:
        return empty

    y = np.array([p.variance for p in pts], dtype=float)
    x = np.array([p.x for p in pts], dtype=float)
    w = np.array([p.weight for p in pts], dtype=float)
    d_flags = np.array([p.D for p in pts], dtype=int)

    fit = _bounded_wls_fit(y, x, w, alpha_floor=alpha_floor, beta_floor=beta_floor)
    alpha = float(fit["alpha"])
    beta = float(fit["beta"])
    alpha_floor_hit = bool(fit["alpha_floor_hit"])
    beta_floor_hit = bool(fit["beta_floor_hit"])

    if not np.isfinite(alpha) or not np.isfinite(beta):
        return StrippingResult(
            implied_earning_move=float("nan"),
            background_vol=float("nan"),
            alpha_bg_var=alpha,
            beta_jump_var=beta,
            beta_tstat=float(fit["beta_tstat"]),
            r_squared=float(fit["r_squared"]),
            num_expiries=n,
            status="FIT_FAILED",
            alpha_floor_hit=alpha_floor_hit,
        )

    two_point = bool(n == 2 and int(d_flags[0]) == 1 and int(d_flags[1]) == 1)
    if beta_floor_hit or beta <= 0.0:
        status = "OK_NON_INVERTED"
        implied = 0.0
    elif two_point:
        status = "OK_TWO_POINT"
        implied = float(np.sqrt(max(beta, 0.0)))
    else:
        status = "OK"
        implied = float(np.sqrt(max(beta, 0.0)))

    statuses = [status]
    if alpha_floor_hit:
        statuses.append("ALPHA_FLOOR_HIT")

    bg_vol = float(np.sqrt(max(alpha, 0.0))) if np.isfinite(alpha) else float("nan")

    std_resid = np.asarray(fit["std_resid"], dtype=float)
    if np.all(~np.isfinite(std_resid)):
        max_exp = None
        max_sr = float("nan")
    else:
        max_i = int(np.nanargmax(np.abs(std_resid)))
        max_sr = float(std_resid[max_i])
        max_exp = pts[max_i].expiration if pts[max_i].expiration != date.min else None

    return StrippingResult(
        implied_earning_move=implied,
        background_vol=bg_vol,
        alpha_bg_var=alpha,
        beta_jump_var=beta,
        beta_tstat=float(fit["beta_tstat"]),
        r_squared=float(fit["r_squared"]),
        num_expiries=n,
        status="+".join(statuses),
        max_resid_expiry=max_exp,
        max_std_resid=max_sr,
        alpha_floor_hit=alpha_floor_hit,
        diagnostics={
            "yhat": np.asarray(fit["yhat"], dtype=float).tolist(),
            "resid": np.asarray(fit["resid"], dtype=float).tolist(),
            "std_resid": std_resid.tolist(),
        },
    )


def fit_wls_term_structure(
    panel: pd.DataFrame,
    *,
    ticker: str = "",
    quote_date: date | None = None,
    ead_date: date | None = None,
    calendar_source: str = "",
    alpha_floor: float = ALPHA_BG_VAR_FLOOR,
    beta_floor: float = 0.0,
) -> TermStructureResult:
    """Fit α + β (D/T_eff) on an ATM expiry panel with physical bounds."""
    qd = quote_date or date.today()
    ed = ead_date or qd
    empty = TermStructureResult(
        ticker=ticker,
        quote_date=qd,
        ead_date=ed,
        implied_earning_move=float("nan"),
        background_vol=float("nan"),
        alpha_bg_var=float("nan"),
        beta_jump_var=float("nan"),
        beta_tstat=float("nan"),
        r_squared=float("nan"),
        num_expiries=0,
        max_resid_expiry=None,
        max_std_resid=float("nan"),
        status="INSUFFICIENT_EXPIRIES",
        calendar_source=calendar_source,
    )

    if panel is None or panel.empty:
        return empty

    work = panel.dropna(subset=["atm_var", "x", "weight"]).copy()
    work = work.loc[(work["weight"] > 0) & np.isfinite(work["atm_var"])]
    n = len(work)
    empty.num_expiries = n
    empty.expiry_panel = work
    if n < 2:
        empty.status = "INSUFFICIENT_EXPIRIES"
        return empty

    points: list[ExpiryVariancePoint] = []
    for _, row in work.iterrows():
        points.append(
            ExpiryVariancePoint(
                expiration=_as_date(row["expiration"]) if "expiration" in work.columns else date.min,
                t_eff=float(row["t_eff"]) if "t_eff" in work.columns and np.isfinite(row["t_eff"]) else (
                    float(row["D"]) / float(row["x"]) if float(row["x"]) != 0 else float("nan")
                ),
                D=int(row["D"]) if "D" in work.columns else 1,
                variance=float(row["atm_var"]),
                weight=float(row["weight"]),
                forward=float(row["forward"]) if "forward" in work.columns else float("nan"),
                atm_iv=float(row["atm_iv"]) if "atm_iv" in work.columns else float("nan"),
            )
        )

    strip = fit_bounded_wls_from_points(
        points, alpha_floor=alpha_floor, beta_floor=beta_floor
    )

    # Attach residuals to panel for diagnostics.
    work = work.copy()
    diag = strip.diagnostics or {}
    if "yhat" in diag and len(diag["yhat"]) == len(work):
        work["yhat"] = diag["yhat"]
        work["resid"] = diag["resid"]
        work["std_resid"] = diag["std_resid"]

    return TermStructureResult(
        ticker=ticker,
        quote_date=qd,
        ead_date=ed,
        implied_earning_move=strip.implied_earning_move,
        background_vol=strip.background_vol,
        alpha_bg_var=strip.alpha_bg_var,
        beta_jump_var=strip.beta_jump_var,
        beta_tstat=strip.beta_tstat,
        r_squared=strip.r_squared,
        num_expiries=strip.num_expiries,
        max_resid_expiry=strip.max_resid_expiry,
        max_std_resid=strip.max_std_resid,
        status=strip.status,
        calendar_source=calendar_source,
        alpha_floor_hit=strip.alpha_floor_hit,
        expiry_panel=work,
    )


def _as_date(x: Any) -> date:
    from datetime import datetime as _dt

    if isinstance(x, _dt):
        return x.date()
    if isinstance(x, pd.Timestamp):
        return x.date()
    if isinstance(x, date):
        return x
    return pd.Timestamp(x).date()


def build_event_expiry_points(
    options_df: pd.DataFrame,
    *,
    ticker: str,
    quote_date: date,
    ead_date: date,
    ead_timing: str,
    spot: float,
    calendar: TradingCalendar,
    next_ead_date: date | None = None,
    next_ead_timing: str | None = None,
    upcoming_eads: Sequence[Any] | None = None,
    rates_df: pd.DataFrame | None = None,
    ex_div_date: date | None = None,
    atm_config: ATMConfig | None = None,
    allow_multi_ead: bool = False,
    max_events: int = 4,
) -> tuple[list[ExpiryVariancePoint], pd.DataFrame, str]:
    """Build ATM expiry points for a stripper. Returns (points, panel, status_if_empty)."""
    # Prefer pre-normalized date columns (backtest path). Fallback: parse once on a copy.
    qd = _as_date(quote_date)
    tkr = str(ticker)
    opt = options_df
    sample = opt["quote_date"].iloc[0] if len(opt) else None
    if sample is not None and not isinstance(sample, date):
        opt = opt.copy()
        opt["quote_date"] = pd.to_datetime(opt["quote_date"]).dt.date
        opt["expiration"] = pd.to_datetime(opt["expiration"]).dt.date
    mask = (opt["quote_date"] == qd) & (opt["ticker"].astype(str).str.upper() == tkr.upper())
    snap = opt.loc[mask].copy()
    if not snap.empty and not isinstance(snap["expiration"].iloc[0], date):
        snap["expiration"] = pd.to_datetime(snap["expiration"]).dt.date
    if snap.empty:
        return [], pd.DataFrame(), "NO_OPTIONS_ON_T0"

    quote_ts = calendar.session_close(_as_date(quote_date))
    expiries = sorted(snap["expiration"].unique().tolist())
    meta = classify_expiries(
        quote_ts=quote_ts,
        expirations=expiries,
        ead_date=_as_date(ead_date),
        ead_timing=ead_timing,
        next_ead_date=_as_date(next_ead_date) if next_ead_date is not None else None,
        next_ead_timing=next_ead_timing,
        calendar=calendar,
        allow_multi_ead=allow_multi_ead,
        upcoming_eads=upcoming_eads,
        max_events=max_events,
    )
    panel = build_expiry_atm_panel(
        options_t0=snap,
        expiry_meta=meta,
        spot=float(spot),
        quote_date=_as_date(quote_date),
        rates_df=rates_df,
        ex_div_date=_as_date(ex_div_date) if ex_div_date is not None else None,
        config=atm_config,
    )
    points: list[ExpiryVariancePoint] = []
    for _, row in panel.iterrows():
        d_vec = row["d_vector"] if "d_vector" in panel.columns else [int(row.get("D", 0))]
        if isinstance(d_vec, str):
            import ast

            try:
                d_vec = list(ast.literal_eval(d_vec))
            except Exception:
                d_vec = [int(row.get("D", 0))]
        elif hasattr(d_vec, "tolist"):
            d_vec = list(d_vec.tolist())
        else:
            d_vec = list(d_vec) if d_vec is not None else [int(row.get("D", 0))]
        t_cal = float(row["t_calendar"]) if "t_calendar" in panel.columns and np.isfinite(row.get("t_calendar", np.nan)) else float("nan")
        points.append(
            ExpiryVariancePoint(
                expiration=_as_date(row["expiration"]),
                t_eff=float(row["t_eff"]),
                D=int(row["D"]),
                variance=float(row["atm_var"]),
                weight=float(row["weight"]),
                forward=float(row["forward"]) if np.isfinite(row.get("forward", np.nan)) else float("nan"),
                atm_iv=float(row["atm_iv"]) if np.isfinite(row.get("atm_iv", np.nan)) else float("nan"),
                metadata={
                    "d_vector": [int(x) for x in d_vec],
                    "t_calendar": t_cal,
                    "calendar_days": int(row["calendar_days"]) if "calendar_days" in panel.columns else None,
                    "iv_spread": float(row["iv_spread"]) if "iv_spread" in panel.columns else float("nan"),
                    "post_event_session_days": float(row["post_event_session_days"])
                    if "post_event_session_days" in panel.columns
                    else float("nan"),
                    "crosses_next_ead": bool(row["crosses_next_ead"])
                    if "crosses_next_ead" in panel.columns
                    else False,
                },
            )
        )
    return points, panel, ""


def strip_earnings_from_chain(
    options_df: pd.DataFrame,
    *,
    ticker: str,
    quote_date: date,
    ead_date: date,
    ead_timing: str,
    spot: float,
    calendar: TradingCalendar,
    next_ead_date: date | None = None,
    next_ead_timing: str | None = None,
    upcoming_eads: Sequence[Any] | None = None,
    rates_df: pd.DataFrame | None = None,
    ex_div_date: date | None = None,
    calendar_config: CalendarConfig | None = None,
    atm_config: ATMConfig | None = None,
    stripper: Any | None = None,
    beta_prior: float | None = None,
) -> TermStructureResult:
    """End-to-end strip at t0 using the injected stripper (default: ORATS multi-event)."""
    _ = calendar_config
    from .interfaces import ORATSPowerLawMultiEventStripper

    active = stripper or ORATSPowerLawMultiEventStripper()
    allow_multi = bool(getattr(active, "allow_multi_ead", False))
    max_events = int(getattr(active, "max_events", 4 if allow_multi else 1))
    if beta_prior is not None and hasattr(active, "beta_prior"):
        active.beta_prior = float(beta_prior)

    points, panel, empty_status = build_event_expiry_points(
        options_df,
        ticker=ticker,
        quote_date=quote_date,
        ead_date=ead_date,
        ead_timing=ead_timing,
        spot=spot,
        calendar=calendar,
        next_ead_date=next_ead_date,
        next_ead_timing=next_ead_timing,
        upcoming_eads=upcoming_eads,
        rates_df=rates_df,
        ex_div_date=ex_div_date,
        atm_config=atm_config,
        allow_multi_ead=allow_multi,
        max_events=max_events,
    )
    if empty_status:
        return TermStructureResult(
            ticker=str(ticker),
            quote_date=_as_date(quote_date),
            ead_date=_as_date(ead_date),
            implied_earning_move=float("nan"),
            background_vol=float("nan"),
            alpha_bg_var=float("nan"),
            beta_jump_var=float("nan"),
            beta_tstat=float("nan"),
            r_squared=float("nan"),
            num_expiries=0,
            max_resid_expiry=None,
            max_std_resid=float("nan"),
            status=empty_status,
            calendar_source=calendar.calendar_source,
        )

    eads_for_strip: list[Any] = list(upcoming_eads or [])
    if not eads_for_strip and next_ead_date is not None:
        eads_for_strip = [(_as_date(ead_date), ead_timing), (_as_date(next_ead_date), next_ead_timing or "AMC")]
    else:
        # Ensure current EAD is first for stripper context.
        eads_for_strip = [(_as_date(ead_date), ead_timing), *eads_for_strip]

    strip = active.strip_earnings_variance(points, eads_for_strip)
    return TermStructureResult(
        ticker=str(ticker),
        quote_date=_as_date(quote_date),
        ead_date=_as_date(ead_date),
        implied_earning_move=strip.implied_earning_move,
        background_vol=strip.background_vol,
        alpha_bg_var=strip.alpha_bg_var,
        beta_jump_var=strip.beta_jump_var,
        beta_tstat=strip.beta_tstat,
        r_squared=strip.r_squared,
        num_expiries=strip.num_expiries,
        max_resid_expiry=strip.max_resid_expiry,
        max_std_resid=strip.max_std_resid,
        status=strip.status,
        calendar_source=calendar.calendar_source,
        alpha_floor_hit=strip.alpha_floor_hit,
        expiry_panel=panel,
        diagnostics=dict(strip.diagnostics or {}),
    )


def _normalize_upcoming_eads(upcoming_eads: Sequence[Any]) -> list[date]:
    out: list[date] = []
    for item in upcoming_eads or []:
        if isinstance(item, dict):
            d = _as_date(item.get("ead_date") or item.get("date"))
        elif isinstance(item, tuple) and len(item) >= 1:
            d = _as_date(item[0])
        else:
            d = _as_date(item)
        if d not in out:
            out.append(d)
    return out


def fit_orats_power_law_multi_event(
    expiry_points: Sequence[ExpiryVariancePoint],
    upcoming_eads: Sequence[Any],
    *,
    alpha_floor: float = ALPHA_BG_VAR_FLOOR,
    kappa: float = 0.5,
    lambda_gamma: float = 1e-4,
    lambda_beta: float = 1e-2,
    beta_prior: float | None = None,
    max_events: int = 4,
) -> StrippingResult:
    """ORATS-style: σ² = α_∞ + γ T^{-κ} + Σ D_m β_m / T, κ=0.5, bounded ridge WLS."""
    eads = _normalize_upcoming_eads(upcoming_eads)[: max(1, int(max_events))]
    pts = [
        p
        for p in expiry_points
        if np.isfinite(p.variance)
        and np.isfinite(p.t_eff)
        and p.t_eff > 0
        and np.isfinite(p.weight)
        and p.weight > 0
    ]
    n = len(pts)
    if n < 3:
        return StrippingResult(
            implied_earning_move=float("nan"),
            background_vol=float("nan"),
            alpha_bg_var=float("nan"),
            beta_jump_var=float("nan"),
            beta_tstat=float("nan"),
            r_squared=float("nan"),
            num_expiries=n,
            status="INSUFFICIENT_EXPIRIES",
        )

    # Infer M from d_vector length (at least 1).
    m_lens = [len(p.metadata.get("d_vector") or [p.D]) for p in pts]
    m_dim = int(max(m_lens)) if m_lens else 1
    m_dim = max(1, min(m_dim, max_events, max(1, len(eads))))

    y = np.array([p.variance for p in pts], dtype=float)
    t = np.array([p.t_eff for p in pts], dtype=float)
    w = np.array([p.weight for p in pts], dtype=float)
    Dmat = np.zeros((n, m_dim), dtype=float)
    for i, p in enumerate(pts):
        dv = p.metadata.get("d_vector") or [p.D]
        for m in range(m_dim):
            Dmat[i, m] = float(dv[m]) if m < len(dv) else 0.0

    # Design: [1, T^{-κ}, D1/T, ..., DM/T]
    x_pow = np.power(t, -float(kappa))
    X = np.column_stack([np.ones(n), x_pow, Dmat / t[:, None]])
    p_params = X.shape[1]  # 2 + M

    sw = np.sqrt(np.clip(w, 1e-18, None))
    Xw = X * sw[:, None]
    yw = y * sw

    # Ridge pseudo-rows: γ → 0; β_m (m>=2) → beta_prior
    prior = float(beta_prior) if beta_prior is not None and np.isfinite(beta_prior) else 0.0
    extra_X: list[np.ndarray] = []
    extra_y: list[float] = []
    if lambda_gamma > 0:
        row = np.zeros(p_params)
        row[1] = np.sqrt(lambda_gamma)
        extra_X.append(row)
        extra_y.append(0.0)
    if lambda_beta > 0 and m_dim >= 2:
        for m in range(1, m_dim):  # indices into beta block: param 2+m
            row = np.zeros(p_params)
            row[2 + m] = np.sqrt(lambda_beta)
            extra_X.append(row)
            extra_y.append(np.sqrt(lambda_beta) * prior)

    if extra_X:
        Xw = np.vstack([Xw, np.asarray(extra_X)])
        yw = np.concatenate([yw, np.asarray(extra_y, dtype=float)])

    lb = np.full(p_params, -np.inf)
    ub = np.full(p_params, np.inf)
    lb[0] = alpha_floor
    for m in range(m_dim):
        lb[2 + m] = 0.0

    def _solve(lb_arr: np.ndarray) -> np.ndarray:
        try:
            sol = lsq_linear(Xw, yw, bounds=(lb_arr, ub), method="trf", lsmr_tol="auto")
            return np.asarray(sol.x, dtype=float)
        except Exception:
            return np.full(p_params, np.nan)

    theta = _solve(lb)
    if not np.all(np.isfinite(theta)):
        return StrippingResult(
            implied_earning_move=float("nan"),
            background_vol=float("nan"),
            alpha_bg_var=float("nan"),
            beta_jump_var=float("nan"),
            beta_tstat=float("nan"),
            r_squared=float("nan"),
            num_expiries=n,
            status="INSUFFICIENT_EXPIRIES",
            diagnostics={"fit_failed": True},
        )

    alpha_inf = float(theta[0])
    gamma = float(theta[1])
    betas = [float(theta[2 + m]) for m in range(m_dim)]

    t_min = float(np.min(t))
    t_front = t_min
    short_bg = alpha_inf + gamma * (t_min ** (-kappa))
    alpha_floor_hit = False
    if short_bg < alpha_floor:
        # Re-solve with α_∞ floored higher so short-end bg ≈ floor when γ negative,
        # or clamp gamma so α_∞ + γ T_min^{-κ} = alpha_floor.
        alpha_floor_hit = True
        if gamma < 0:
            gamma = (alpha_floor - alpha_inf) / (t_min ** (-kappa))
            theta[1] = gamma
        else:
            alpha_inf = max(alpha_inf, alpha_floor - gamma * (t_min ** (-kappa)))
            theta[0] = alpha_inf
        short_bg = max(alpha_inf + gamma * (t_min ** (-kappa)), alpha_floor)

    alpha_bg = float(max(alpha_inf + gamma * (t_front ** (-kappa)), alpha_floor))
    beta1 = float(betas[0]) if betas else 0.0
    ie = float(np.sqrt(max(beta1, 0.0)))
    bg_vol = float(np.sqrt(max(alpha_bg, 0.0)))

    yhat = X @ theta
    resid = y - yhat
    ss_res = float(np.sum(w * resid**2))
    y_bar = float(np.average(y, weights=w))
    ss_tot = float(np.sum(w * (y - y_bar) ** 2))
    r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 0 else float("nan")

    # Rough t-stat for β1 via weighted OLS covariance (ignore ridge rows).
    beta_tstat = float("nan")
    try:
        dof = max(n - p_params, 1)
        sigma2 = ss_res / dof
        XtWX = (X * w[:, None]).T @ X
        cov = sigma2 * np.linalg.pinv(XtWX)
        se = float(np.sqrt(max(cov[2, 2], 0.0)))
        if se > 0:
            beta_tstat = float(beta1 / se)
    except Exception:
        pass

    if beta1 <= IE_EPS:
        status = "OK_NON_INVERTED"
    elif n >= 4:
        status = "OK"
    else:
        status = "OK_LOW_DOF"
    if alpha_floor_hit:
        status = status + "+ALPHA_FLOOR_HIT"

    curve_points = []
    for i, p in enumerate(pts):
        bg_var_i = max(alpha_inf + gamma * (t[i] ** (-kappa)), alpha_floor)
        fit_var_i = float(yhat[i])
        dv = p.metadata.get("d_vector") or [p.D]
        curve_points.append(
            {
                "expiration": p.expiration.isoformat() if hasattr(p.expiration, "isoformat") else str(p.expiration),
                "t_eff": float(t[i]),
                "obs_iv": float(np.sqrt(max(y[i], 0.0))),
                "bg_iv": float(np.sqrt(max(bg_var_i, 0.0))),
                "fitted_iv": float(np.sqrt(max(fit_var_i, 0.0))),
                "weight": float(w[i]),
                "d_vector": [int(x) for x in dv],
            }
        )

    return StrippingResult(
        implied_earning_move=ie,
        background_vol=bg_vol,
        alpha_bg_var=alpha_bg,
        beta_jump_var=beta1,
        beta_tstat=beta_tstat,
        r_squared=r2,
        num_expiries=n,
        status=status,
        alpha_floor_hit=alpha_floor_hit,
        diagnostics={
            "alpha_inf": alpha_inf,
            "gamma_slope": gamma,
            "multi_betas": betas,
            "num_events_covered": m_dim,
            "upcoming_eads": [d.isoformat() for d in eads],
            "curve_points": curve_points,
            "kappa": float(kappa),
            "beta_prior": prior,
            "t_front": t_front,
        },
    )


def fit_rule_based_5x_vol(
    expiry_points: Sequence[ExpiryVariancePoint],
    upcoming_eads: Sequence[Any] | None = None,
) -> StrippingResult:
    """Two-point closed form: event day vol = 5× daily background vol.

    When no live pre-event expiry exists on t0 (common for AMC strips quoted at the
    EAD close), fall back to a synthetic T0≈0 anchor with total_var_T0=0 so the
    bridge is identified from the front post-event expiry alone.
    """
    _ = upcoming_eads
    pts = [
        p
        for p in expiry_points
        if np.isfinite(p.atm_iv)
        and p.atm_iv > 0
        and np.isfinite(p.t_eff)
        and p.t_eff > 0
    ]
    pre = [p for p in pts if int(p.D) == 0]
    post = [
        p
        for p in pts
        if int(p.D) == 1
        and (
            not np.isfinite(p.metadata.get("post_event_session_days", np.nan))
            or float(p.metadata.get("post_event_session_days", 1.0)) >= 1.0
        )
        and not bool(p.metadata.get("crosses_next_ead", False))
    ]
    if not post:
        return StrippingResult(
            implied_earning_move=float("nan"),
            background_vol=float("nan"),
            alpha_bg_var=float("nan"),
            beta_jump_var=float("nan"),
            beta_tstat=float("nan"),
            r_squared=float("nan"),
            num_expiries=len(pts),
            status="MISSING_T0_OR_T1",
        )

    def _T(p: ExpiryVariancePoint) -> float:
        tc = p.metadata.get("t_calendar")
        if tc is not None and np.isfinite(tc) and float(tc) > 0:
            return float(tc)
        cd = p.metadata.get("calendar_days")
        if cd is not None and np.isfinite(cd) and float(cd) > 0:
            return float(cd) / 365.0
        return float(p.t_eff)

    p1 = min(post, key=lambda p: p.expiration)
    s1 = float(p1.atm_iv)
    T1 = _T(p1)
    t0_synthetic = False
    if pre:
        p0 = max(pre, key=lambda p: p.expiration)
        s0 = float(p0.atm_iv)
        T0 = _T(p0)
        exp_T0 = p0.expiration.isoformat() if hasattr(p0.expiration, "isoformat") else str(p0.expiration)
    else:
        # AMC-at-close: no live D=0 expiry; identify from front post-event expiry.
        t0_synthetic = True
        s0 = 0.0
        T0 = 0.0
        exp_T0 = None
        p0 = None
    if not (T1 > T0 and T1 > 0):
        return StrippingResult(
            implied_earning_move=float("nan"),
            background_vol=float("nan"),
            alpha_bg_var=float("nan"),
            beta_jump_var=float("nan"),
            beta_tstat=float("nan"),
            r_squared=float("nan"),
            num_expiries=2 if not t0_synthetic else 1,
            status="MISSING_T0_OR_T1",
            diagnostics={"s0": s0, "s1": s1, "T0": T0, "T1": T1, "t0_synthetic": t0_synthetic},
        )

    total_var_T0 = (s0**2) * T0
    total_var_T1 = (s1**2) * T1
    denom = T1 - T0 + 24.0 / 365.0
    if total_var_T1 <= total_var_T0 or denom <= 0:
        return StrippingResult(
            implied_earning_move=0.0,
            background_vol=0.0,
            alpha_bg_var=0.0,
            beta_jump_var=0.0,
            beta_tstat=float("nan"),
            r_squared=1.0,
            num_expiries=2 if not t0_synthetic else 1,
            status="OK_NON_INVERTED",
            diagnostics={
                "s0": s0,
                "s1": s1,
                "T0": T0,
                "T1": T1,
                "t0_synthetic": t0_synthetic,
                "total_var_T0": total_var_T0,
                "total_var_T1": total_var_T1,
                "s_annual": 0.0,
                "s_daily_1d": 0.0,
                "event_vol_5s": 0.0,
                "bridge": {
                    "T0": T0,
                    "T1": T1,
                    "s0": s0,
                    "s1": s1,
                    "total_var_T0": total_var_T0,
                    "total_var_T1": total_var_T1,
                    "bg_var_segment": 0.0,
                    "event_var_jump": 0.0,
                    "s_daily_1d": 0.0,
                    "event_vol_5s": 0.0,
                },
            },
        )

    s2 = (total_var_T1 - total_var_T0) / denom
    s_annual = float(np.sqrt(max(s2, 0.0)))
    s_daily_1d = float(s_annual / np.sqrt(365.0))
    ie = float(5.0 * s_daily_1d)
    bg_var_segment = float(s2 * max(T1 - T0 - 1.0 / 365.0, 0.0))
    event_var_jump = float(ie**2)
    exp_T1 = p1.expiration.isoformat() if hasattr(p1.expiration, "isoformat") else str(p1.expiration)

    bridge = {
        "T0": T0,
        "T1": T1,
        "s0": s0,
        "s1": s1,
        "total_var_T0": total_var_T0,
        "total_var_T1": total_var_T1,
        "bg_var_segment": bg_var_segment,
        "event_var_jump": event_var_jump,
        "s_daily_1d": s_daily_1d,
        "event_vol_5s": ie,
    }
    return StrippingResult(
        implied_earning_move=ie,
        background_vol=s_annual,
        alpha_bg_var=float(s_annual**2),
        beta_jump_var=float(ie**2),
        beta_tstat=float("nan"),
        r_squared=1.0,
        num_expiries=2 if not t0_synthetic else 1,
        status="OK_RULE_5X",
        diagnostics={
            "s_annual": s_annual,
            "s_daily_1d": s_daily_1d,
            "event_vol_5s": ie,
            "s0": s0,
            "s1": s1,
            "T0": T0,
            "T1": T1,
            "t0_synthetic": t0_synthetic,
            "exp_T0": exp_T0,
            "exp_T1": exp_T1,
            "total_var_T0": total_var_T0,
            "total_var_T1": total_var_T1,
            "bg_var_segment": bg_var_segment,
            "event_var_jump": event_var_jump,
            "bridge": bridge,
        },
    )
