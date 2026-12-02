"""Multi-expiry WLS strip of earnings jump variance vs clean diffusive vol."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from .atm_term_structure import ATMConfig, build_expiry_atm_panel
from .effective_variance_time import (
    CalendarConfig,
    TradingCalendar,
    classify_expiries,
)


@dataclass
class TermStructureResult:
    ticker: str
    quote_date: date
    ead_date: date
    implied_move: float
    clean_vol: float
    alpha: float
    beta: float
    beta_tstat: float
    r_squared: float
    num_expiries: int
    max_resid_expiry: date | None
    max_std_resid: float
    status: str
    calendar_source: str = ""
    expiry_panel: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("expiry_panel", None)
        return d


def _wls_fit(y: np.ndarray, x: np.ndarray, w: np.ndarray) -> dict[str, float | np.ndarray]:
    """Fit y = a + b x with analytic WLS; return params and diagnostics."""
    y = np.asarray(y, dtype=float)
    x = np.asarray(x, dtype=float)
    w = np.asarray(w, dtype=float)
    n = len(y)
    X = np.column_stack([np.ones(n), x])
    sw = np.sqrt(np.clip(w, 1e-18, None))
    Xw = X * sw[:, None]
    yw = y * sw
    # Solve (X'WX) β = X'Wy via least squares on scaled system.
    beta_hat, _, rank, _ = np.linalg.lstsq(Xw, yw, rcond=None)
    if rank < 2:
        return {
            "alpha": float("nan"),
            "beta": float("nan"),
            "beta_tstat": float("nan"),
            "r_squared": float("nan"),
            "resid": np.full(n, np.nan),
            "std_resid": np.full(n, np.nan),
            "yhat": np.full(n, np.nan),
        }

    yhat = X @ beta_hat
    resid = y - yhat
    # Weighted R^2
    ybar = np.average(y, weights=w)
    ss_tot = float(np.sum(w * (y - ybar) ** 2))
    ss_res = float(np.sum(w * resid ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")

    xtwx = Xw.T @ Xw
    try:
        cov = np.linalg.inv(xtwx) * (ss_res / max(n - 2, 1))
        se_beta = float(np.sqrt(max(cov[1, 1], 0.0)))
    except np.linalg.LinAlgError:
        se_beta = float("nan")
    tstat = float(beta_hat[1] / se_beta) if se_beta and np.isfinite(se_beta) and se_beta > 0 else float("nan")

    sigma2 = ss_res / max(n - 2, 1)
    std_resid = resid / np.sqrt(np.clip(sigma2 / np.clip(w, 1e-18, None), 1e-18, None))

    return {
        "alpha": float(beta_hat[0]),
        "beta": float(beta_hat[1]),
        "beta_tstat": tstat,
        "r_squared": float(r2),
        "resid": resid,
        "std_resid": std_resid,
        "yhat": yhat,
    }


def _two_point_closed_form(y: np.ndarray, x: np.ndarray) -> dict[str, float | np.ndarray]:
    """Closed form for N=2 (typically both post-earnings): y = a + b x."""
    y = np.asarray(y, dtype=float)
    x = np.asarray(x, dtype=float)
    if abs(x[0] - x[1]) < 1e-18:
        return {
            "alpha": float("nan"),
            "beta": float("nan"),
            "beta_tstat": float("nan"),
            "r_squared": float("nan"),
            "resid": np.zeros(2),
            "std_resid": np.zeros(2),
            "yhat": y.copy(),
        }
    b = (y[0] - y[1]) / (x[0] - x[1])
    a = y[0] - b * x[0]
    yhat = a + b * x
    resid = y - yhat
    return {
        "alpha": float(a),
        "beta": float(b),
        "beta_tstat": float("nan"),
        "r_squared": 1.0,  # exact fit with 2 points / 2 params
        "resid": resid,
        "std_resid": resid * 0.0,
        "yhat": yhat,
    }


def fit_wls_term_structure(
    panel: pd.DataFrame,
    *,
    ticker: str = "",
    quote_date: date | None = None,
    ead_date: date | None = None,
    calendar_source: str = "",
) -> TermStructureResult:
    """Fit α + β (D/T_eff) on an ATM expiry panel."""
    qd = quote_date or date.today()
    ed = ead_date or qd
    empty = TermStructureResult(
        ticker=ticker,
        quote_date=qd,
        ead_date=ed,
        implied_move=float("nan"),
        clean_vol=float("nan"),
        alpha=float("nan"),
        beta=float("nan"),
        beta_tstat=float("nan"),
        r_squared=float("nan"),
        num_expiries=0,
        max_resid_expiry=None,
        max_std_resid=float("nan"),
        status="INSUFFICIENT_EXPIRIES",
        calendar_source=calendar_source,
        expiry_panel=panel.copy() if panel is not None else pd.DataFrame(),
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

    y = work["atm_var"].to_numpy(dtype=float)
    x = work["x"].to_numpy(dtype=float)
    w = work["weight"].to_numpy(dtype=float)
    d_flags = work["D"].to_numpy(dtype=int) if "D" in work.columns else np.ones(n, dtype=int)

    if n == 2 and int(d_flags[0]) == 1 and int(d_flags[1]) == 1:
        fit = _two_point_closed_form(y, x)
        status = "OK_TWO_POINT"
    else:
        fit = _wls_fit(y, x, w)
        status = "OK"

    alpha = float(fit["alpha"])
    beta = float(fit["beta"])
    statuses = [status]
    if not np.isfinite(alpha) or not np.isfinite(beta):
        statuses = ["FIT_FAILED"]
    if np.isfinite(alpha) and alpha <= 0:
        statuses.append("NEGATIVE_ALPHA")
    if np.isfinite(beta) and beta <= 0:
        statuses.append("NON_INVERTED")

    implied_move = float(np.sqrt(max(beta, 0.0))) if np.isfinite(beta) else float("nan")
    if np.isfinite(beta) and beta <= 0:
        implied_move = 0.0
    clean_vol = float(np.sqrt(max(alpha, 0.0))) if np.isfinite(alpha) else float("nan")

    std_resid = np.asarray(fit["std_resid"], dtype=float)
    work = work.copy()
    work["yhat"] = fit["yhat"]
    work["resid"] = fit["resid"]
    work["std_resid"] = std_resid
    if np.all(~np.isfinite(std_resid)):
        max_i = None
        max_sr = float("nan")
        max_exp = None
    else:
        max_i = int(np.nanargmax(np.abs(std_resid)))
        max_sr = float(std_resid[max_i])
        max_exp = _as_date(work.iloc[max_i]["expiration"])

    return TermStructureResult(
        ticker=ticker,
        quote_date=qd,
        ead_date=ed,
        implied_move=implied_move,
        clean_vol=clean_vol,
        alpha=alpha,
        beta=beta,
        beta_tstat=float(fit["beta_tstat"]),
        r_squared=float(fit["r_squared"]),
        num_expiries=n,
        max_resid_expiry=max_exp,
        max_std_resid=max_sr,
        status="+".join(statuses),
        calendar_source=calendar_source,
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
    """End-to-end single-event WLS strip at t0 from a raw options snapshot."""
    _ = calendar_config  # calendar already carries config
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
            implied_move=float("nan"),
            clean_vol=float("nan"),
            alpha=float("nan"),
            beta=float("nan"),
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
