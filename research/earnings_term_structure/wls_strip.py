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
    rates_df: pd.DataFrame | None = None,
    ex_div_date: date | None = None,
    calendar_config: CalendarConfig | None = None,
    atm_config: ATMConfig | None = None,
) -> TermStructureResult:
    """End-to-end single-event bounded WLS strip at t0 from a raw options snapshot.

    Expiration timestamps are anchored to **16:00 ET** via ``calendar.session_close``
    so BMO (09:30 ET) earnings on an expiration Friday correctly receive D=1.
    """
    _ = calendar_config
    opt = options_df.copy()
    opt["quote_date"] = pd.to_datetime(opt["quote_date"]).dt.date
    opt["expiration"] = pd.to_datetime(opt["expiration"]).dt.date
    snap = opt.loc[
        (opt["quote_date"] == _as_date(quote_date))
        & (opt["ticker"].astype(str) == str(ticker))
    ]
    if snap.empty:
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
            status="NO_OPTIONS_ON_T0",
            calendar_source=calendar.calendar_source,
        )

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
    )
    # Expiration timestamps are anchored to session close (16:00 ET by default),
    # so BMO 09:30 ET earnings on an expiration Friday receive D=1.

    panel = build_expiry_atm_panel(
        options_t0=snap,
        expiry_meta=meta,
        spot=float(spot),
        quote_date=_as_date(quote_date),
        rates_df=rates_df,
        ex_div_date=_as_date(ex_div_date) if ex_div_date is not None else None,
        config=atm_config,
    )
    return fit_wls_term_structure(
        panel,
        ticker=str(ticker),
        quote_date=_as_date(quote_date),
        ead_date=_as_date(ead_date),
        calendar_source=calendar.calendar_source,
    )
