"""BMO/AMC earnings timestamp alignment and hygiene checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

from .effective_variance_time import (
    ET,
    TradingCalendar,
    calendar_covering,
    event_timestamp,
)


@dataclass(frozen=True)
class AlignmentConfig:
    jump_abs_threshold: float = 0.02
    iv_drop_rel_threshold: float = 0.15
    default_unknown_as: str = "AMC"


@dataclass
class AlignedEvent:
    ticker: str
    ead_date: date
    ead_timing_raw: str
    ead_timing: str
    t0: date
    t1: date
    event_ts: datetime
    next_ead_date: date | None
    next_ead_timing: str | None
    timing_inferred: bool
    timing_notes: str
    ex_div_date: date | None = None


def _as_date(x: Any) -> date:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, pd.Timestamp):
        return x.date()
    if isinstance(x, date):
        return x
    return pd.Timestamp(x).date()


def align_single_event(
    ticker: str,
    ead_date: date | str,
    ead_timing: str,
    calendar: TradingCalendar,
    *,
    next_ead_date: date | str | None = None,
    next_ead_timing: str | None = None,
    ex_div_date: date | str | None = None,
    stock_prices: pd.DataFrame | None = None,
    short_atm_iv: pd.Series | None = None,
    config: AlignmentConfig | None = None,
) -> AlignedEvent:
    """Map one earnings row to (t0, t1) with optional UNKNOWN hygiene flip."""
    cfg = config or AlignmentConfig()
    ead = _as_date(ead_date)
    raw = (ead_timing or "UNKNOWN").upper()
    timing = raw if raw in {"BMO", "AMC"} else cfg.default_unknown_as
    inferred = False
    notes: list[str] = []

    if raw == "UNKNOWN":
        notes.append("UNKNOWN_defaulted")

    t0, t1 = _t0_t1(ead, timing, calendar)

    # Hygiene: detect mislabeled timing via jump + IV collapse on the wrong window.
    if stock_prices is not None and not stock_prices.empty:
        flipped, flip_note = _maybe_flip_timing(
            ticker=ticker,
            ead=ead,
            timing=timing,
            calendar=calendar,
            stock_prices=stock_prices,
            short_atm_iv=short_atm_iv,
            config=cfg,
        )
        if flipped is not None and flipped != timing:
            timing = flipped
            t0, t1 = _t0_t1(ead, timing, calendar)
            inferred = True
            notes.append(flip_note)

    return AlignedEvent(
        ticker=str(ticker),
        ead_date=ead,
        ead_timing_raw=raw,
        ead_timing=timing,
        t0=t0,
        t1=t1,
        event_ts=event_timestamp(ead, timing),
        next_ead_date=_as_date(next_ead_date) if next_ead_date is not None else None,
        next_ead_timing=(next_ead_timing or None),
        timing_inferred=inferred,
        timing_notes=";".join(notes) if notes else "",
        ex_div_date=_as_date(ex_div_date) if ex_div_date is not None and not pd.isna(ex_div_date) else None,
    )


def align_events_df(
    events_df: pd.DataFrame,
    stock_prices_df: pd.DataFrame | None = None,
    *,
    calendar: TradingCalendar | None = None,
    short_atm_iv_by_date: dict[tuple[str, date], float] | None = None,
    config: AlignmentConfig | None = None,
) -> list[AlignedEvent]:
    """Align all events; attach next-earnings dates per ticker (point-in-time)."""
    if events_df.empty:
        return []

    df = events_df.copy()
    df["ead_date"] = pd.to_datetime(df["ead_date"]).dt.date
    if "ex_div_date" in df.columns:
        df["ex_div_date"] = pd.to_datetime(df["ex_div_date"], errors="coerce").dt.date
    else:
        df["ex_div_date"] = pd.NaT

    cal = calendar or calendar_covering(df["ead_date"].tolist())
    cfg = config or AlignmentConfig()
    aligned: list[AlignedEvent] = []

    for ticker, g in df.sort_values(["ticker", "ead_date"]).groupby("ticker", sort=False):
        g = g.reset_index(drop=True)
        px = None
        if stock_prices_df is not None and not stock_prices_df.empty:
            px = stock_prices_df.loc[
                stock_prices_df["ticker"].astype(str) == str(ticker)
            ].copy()

        for i, row in g.iterrows():
            nxt = g.iloc[i + 1] if i + 1 < len(g) else None
            iv_series = _nearby_iv_series(
                str(ticker), _as_date(row["ead_date"]), cal, short_atm_iv_by_date
            )

            aligned.append(
                align_single_event(
                    ticker=str(ticker),
                    ead_date=row["ead_date"],
                    ead_timing=str(row.get("ead_timing", "UNKNOWN")),
                    calendar=cal,
                    next_ead_date=None if nxt is None else nxt["ead_date"],
                    next_ead_timing=None if nxt is None else str(nxt.get("ead_timing", "AMC")),
                    ex_div_date=row.get("ex_div_date"),
                    stock_prices=px,
                    short_atm_iv=iv_series,
                    config=cfg,
                )
            )
    return aligned


def _t0_t1(ead: date, timing: str, calendar: TradingCalendar) -> tuple[date, date]:
    if timing == "BMO":
        return calendar.prev_trading_day(ead), ead
    # AMC
    return ead, calendar.next_trading_day(ead)


def _log_return(px: pd.DataFrame, d0: date, d1: date) -> float:
    """Signed log return using adj_close when present else close."""
    col = "adj_close" if "adj_close" in px.columns else "close"
    sub = px.copy()
    sub["quote_date"] = pd.to_datetime(sub["quote_date"]).dt.date
    m0 = sub.loc[sub["quote_date"] == d0, col]
    m1 = sub.loc[sub["quote_date"] == d1, col]
    if m0.empty or m1.empty:
        return float("nan")
    a, b = float(m0.iloc[-1]), float(m1.iloc[-1])
    if a <= 0 or b <= 0:
        return float("nan")
    return float(np.log(b / a))


def _maybe_flip_timing(
    *,
    ticker: str,
    ead: date,
    timing: str,
    calendar: TradingCalendar,
    stock_prices: pd.DataFrame,
    short_atm_iv: pd.Series | None,
    config: AlignmentConfig,
) -> tuple[str | None, str]:
    """If t0 window already shows the jump+IV crush, flip BMO↔AMC."""
    px = stock_prices.copy()
    if "quote_date" not in px.columns and "trade_date" in px.columns:
        px = px.rename(columns={"trade_date": "quote_date"})
    px["quote_date"] = pd.to_datetime(px["quote_date"]).dt.date

    try:
        t_m1 = calendar.prev_trading_day(ead)
        t_p1 = calendar.next_trading_day(ead)
    except ValueError:
        return None, ""

    r_pre = abs(_log_return(px, t_m1, ead))
    r_post = abs(_log_return(px, ead, t_p1))

    iv_drop_on_ead = float("nan")
    if short_atm_iv is not None and not short_atm_iv.empty:
        # IV on ead vs previous day.
        iv_ead = short_atm_iv.get(ead, np.nan)
        iv_m1 = short_atm_iv.get(t_m1, np.nan)
        if np.isfinite(iv_ead) and np.isfinite(iv_m1) and iv_m1 > 0:
            iv_drop_on_ead = (iv_m1 - iv_ead) / iv_m1

    # If labeled AMC but the jump already happened into ead close + IV crushed,
    # treat as BMO (announcement already in ead close).
    if timing == "AMC":
        if (
            np.isfinite(r_pre)
            and r_pre > config.jump_abs_threshold
            and r_pre > (r_post if np.isfinite(r_post) else 0.0)
            and (
                not np.isfinite(iv_drop_on_ead)
                or iv_drop_on_ead >= config.iv_drop_rel_threshold
            )
        ):
            return "BMO", "hygiene_flip_AMC_to_BMO"

    # If labeled BMO but jump shows up after ead close, treat as AMC.
    if timing == "BMO":
        if (
            np.isfinite(r_post)
            and r_post > config.jump_abs_threshold
            and r_post > (r_pre if np.isfinite(r_pre) else 0.0)
        ):
            # Prefer flip when IV crush is on t+1 rather than ead; if IV map missing, still flip on return dominance.
            return "AMC", "hygiene_flip_BMO_to_AMC"

    return None, ""


def quote_close_ts(d: date) -> datetime:
    return datetime.combine(_as_date(d), datetime.strptime("16:00", "%H:%M").time(), tzinfo=ET)


def _nearby_iv_series(
    ticker: str,
    ead: date,
    calendar: TradingCalendar,
    short_atm_iv_by_date: dict[tuple[str, date], float] | None,
) -> pd.Series | None:
    if not short_atm_iv_by_date:
        return None
    nearby: list[date] = [ead]
    try:
        nearby.insert(0, calendar.prev_trading_day(ead))
    except ValueError:
        pass
    try:
        nearby.append(calendar.next_trading_day(ead))
    except ValueError:
        pass
    iv_map = {
        d: short_atm_iv_by_date[(ticker, d)]
        for d in nearby
        if (ticker, d) in short_atm_iv_by_date
    }
    return pd.Series(iv_map) if iv_map else None
