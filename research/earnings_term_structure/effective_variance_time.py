"""Effective variance-time calendar for US equity options (NYSE weights)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from typing import Iterable, Literal, Sequence
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET = ZoneInfo("America/New_York")

EadTiming = Literal["BMO", "AMC", "UNKNOWN"]

# US federal / NYSE common full-day closures used when pandas_market_calendars
# is unavailable. Covers 2020–2030; not a substitute for the exchange calendar.
_FALLBACK_HOLIDAYS: frozenset[date] = frozenset(
    {
        # New Year's Day (observed)
        date(2020, 1, 1),
        date(2021, 1, 1),
        date(2022, 1, 1),
        date(2023, 1, 2),
        date(2024, 1, 1),
        date(2025, 1, 1),
        date(2026, 1, 1),
        date(2027, 1, 1),
        date(2028, 1, 1),
        date(2029, 1, 1),
        date(2030, 1, 1),
        # MLK
        date(2020, 1, 20),
        date(2021, 1, 18),
        date(2022, 1, 17),
        date(2023, 1, 16),
        date(2024, 1, 15),
        date(2025, 1, 20),
        date(2026, 1, 19),
        date(2027, 1, 18),
        date(2028, 1, 17),
        date(2029, 1, 15),
        date(2030, 1, 21),
        # Presidents
        date(2020, 2, 17),
        date(2021, 2, 15),
        date(2022, 2, 21),
        date(2023, 2, 20),
        date(2024, 2, 19),
        date(2025, 2, 17),
        date(2026, 2, 16),
        date(2027, 2, 15),
        date(2028, 2, 21),
        date(2029, 2, 19),
        date(2030, 2, 18),
        # Good Friday
        date(2020, 4, 10),
        date(2021, 4, 2),
        date(2022, 4, 15),
        date(2023, 4, 7),
        date(2024, 3, 29),
        date(2025, 4, 18),
        date(2026, 4, 3),
        date(2027, 3, 26),
        date(2028, 4, 14),
        date(2029, 3, 30),
        date(2030, 4, 19),
        # Memorial
        date(2020, 5, 25),
        date(2021, 5, 31),
        date(2022, 5, 30),
        date(2023, 5, 29),
        date(2024, 5, 27),
        date(2025, 5, 26),
        date(2026, 5, 25),
        date(2027, 5, 31),
        date(2028, 5, 29),
        date(2029, 5, 28),
        date(2030, 5, 27),
        # Juneteenth
        date(2021, 6, 19),
        date(2022, 6, 20),
        date(2023, 6, 19),
        date(2024, 6, 19),
        date(2025, 6, 19),
        date(2026, 6, 19),
        date(2027, 6, 18),
        date(2028, 6, 19),
        date(2029, 6, 19),
        date(2030, 6, 19),
        # Independence
        date(2020, 7, 3),
        date(2021, 7, 5),
        date(2022, 7, 4),
        date(2023, 7, 4),
        date(2024, 7, 4),
        date(2025, 7, 4),
        date(2026, 7, 3),
        date(2027, 7, 5),
        date(2028, 7, 4),
        date(2029, 7, 4),
        date(2030, 7, 4),
        # Labor
        date(2020, 9, 7),
        date(2021, 9, 6),
        date(2022, 9, 5),
        date(2023, 9, 4),
        date(2024, 9, 2),
        date(2025, 9, 1),
        date(2026, 9, 7),
        date(2027, 9, 6),
        date(2028, 9, 4),
        date(2029, 9, 3),
        date(2030, 9, 2),
        # Thanksgiving
        date(2020, 11, 26),
        date(2021, 11, 25),
        date(2022, 11, 24),
        date(2023, 11, 23),
        date(2024, 11, 28),
        date(2025, 11, 27),
        date(2026, 11, 26),
        date(2027, 11, 25),
        date(2028, 11, 23),
        date(2029, 11, 22),
        date(2030, 11, 28),
        # Christmas
        date(2020, 12, 25),
        date(2021, 12, 24),
        date(2022, 12, 26),
        date(2023, 12, 25),
        date(2024, 12, 25),
        date(2025, 12, 25),
        date(2026, 12, 25),
        date(2027, 12, 24),
        date(2028, 12, 25),
        date(2029, 12, 25),
        date(2030, 12, 25),
    }
)


@dataclass(frozen=True)
class CalendarConfig:
    """Atomic variance-time weights and year normalization."""

    w_session: float = 1.0
    w_overnight: float = 0.30
    w_weekend: float = 0.15
    n_trading_days_year: int = 252
    n_closed_periods_year: int = 113
    open_time: time = time(9, 30)
    close_time: time = time(16, 0)
    min_post_event_session_days: float = 1.0

    @property
    def year_weight(self) -> float:
        return (
            self.n_trading_days_year * (self.w_session + self.w_overnight)
            + self.n_closed_periods_year * self.w_weekend
        )


@dataclass
class TradingCalendar:
    """NYSE-aware trading calendar with optional fallback holidays."""

    config: CalendarConfig = field(default_factory=CalendarConfig)
    calendar_source: str = "fallback"
    _sessions: pd.DatetimeIndex | None = field(default=None, repr=False)

    @classmethod
    def build(
        cls,
        start: date | datetime,
        end: date | datetime,
        config: CalendarConfig | None = None,
    ) -> "TradingCalendar":
        cfg = config or CalendarConfig()
        start_d = _as_date(start) - timedelta(days=14)
        end_d = _as_date(end) + timedelta(days=14)
        sessions, source = _load_sessions(start_d, end_d)
        return cls(config=cfg, calendar_source=source, _sessions=sessions)

    def is_trading_day(self, d: date) -> bool:
        assert self._sessions is not None
        return pd.Timestamp(d) in self._sessions

    def trading_days(
        self, start: date, end: date, *, inclusive: str = "both"
    ) -> pd.DatetimeIndex:
        assert self._sessions is not None
        s = pd.Timestamp(_as_date(start))
        e = pd.Timestamp(_as_date(end))
        idx = self._sessions
        if inclusive == "both":
            return idx[(idx >= s) & (idx <= e)]
        if inclusive == "left":
            return idx[(idx >= s) & (idx < e)]
        if inclusive == "right":
            return idx[(idx > s) & (idx <= e)]
        return idx[(idx > s) & (idx < e)]

    def next_trading_day(self, d: date) -> date:
        assert self._sessions is not None
        ts = pd.Timestamp(_as_date(d))
        nxt = self._sessions[self._sessions > ts]
        if len(nxt) == 0:
            raise ValueError(f"no trading day after {d}")
        return nxt[0].date()

    def prev_trading_day(self, d: date) -> date:
        assert self._sessions is not None
        ts = pd.Timestamp(_as_date(d))
        prev = self._sessions[self._sessions < ts]
        if len(prev) == 0:
            raise ValueError(f"no trading day before {d}")
        return prev[-1].date()

    def session_open(self, d: date) -> datetime:
        return datetime.combine(_as_date(d), self.config.open_time, tzinfo=ET)

    def session_close(self, d: date) -> datetime:
        return datetime.combine(_as_date(d), self.config.close_time, tzinfo=ET)


def event_timestamp(ead_date: date, ead_timing: str) -> datetime:
    """Map BMO/AMC/UNKNOWN to the announcement instant in ET."""
    d = _as_date(ead_date)
    timing = (ead_timing or "UNKNOWN").upper()
    if timing == "BMO":
        return datetime.combine(d, time(9, 30), tzinfo=ET)
    # AMC and UNKNOWN default to post-close announcement.
    return datetime.combine(d, time(16, 0), tzinfo=ET)


def effective_variance_weight(
    t_start: datetime,
    t_end: datetime,
    calendar: TradingCalendar,
) -> float:
    """Accumulate atomic variance weight from t_start to t_end (ET-aware)."""
    if t_end <= t_start:
        return 0.0

    cfg = calendar.config
    start = _ensure_et(t_start)
    end = _ensure_et(t_end)

    # Walk trading sessions intersecting [start, end].
    d0 = start.date()
    d1 = end.date()
    sessions = calendar.trading_days(d0 - timedelta(days=7), d1 + timedelta(days=7))
    if len(sessions) == 0:
        # Entire window is closed: treat as a single weekend/holiday weight,
        # scaled by calendar span relative to a typical Fri-close→Mon-open (~65.5h).
        hours = (end - start).total_seconds() / 3600.0
        return cfg.w_weekend * min(1.0, hours / 65.5)

    weight = 0.0
    sess_dates = [ts.date() for ts in sessions]

    for i, sd in enumerate(sess_dates):
        open_ts = calendar.session_open(sd)
        close_ts = calendar.session_close(sd)

        # Session contribution (open→close).
        sess_lo = max(start, open_ts)
        sess_hi = min(end, close_ts)
        if sess_hi > sess_lo:
            sess_frac = (sess_hi - sess_lo).total_seconds() / (
                close_ts - open_ts
            ).total_seconds()
            weight += cfg.w_session * float(np.clip(sess_frac, 0.0, 1.0))

        # Closed period after this session until next open (or end).
        if i + 1 < len(sess_dates):
            next_open = calendar.session_open(sess_dates[i + 1])
            closed_lo = max(start, close_ts)
            closed_hi = min(end, next_open)
            if closed_hi > closed_lo:
                # Overnight iff next session is the very next calendar day.
                overnight = (sess_dates[i + 1] - sd).days == 1
                w_closed = cfg.w_overnight if overnight else cfg.w_weekend
                closed_full = (next_open - close_ts).total_seconds()
                if closed_full > 0:
                    closed_frac = (closed_hi - closed_lo).total_seconds() / closed_full
                    weight += w_closed * float(np.clip(closed_frac, 0.0, 1.0))
        else:
            closed_lo = max(start, close_ts)
            if end > closed_lo:
                hours = (end - closed_lo).total_seconds() / 3600.0
                weight += cfg.w_overnight * min(1.0, hours / 17.5)

    # Pre-first-session closed segment (e.g. start Friday close → Monday open).
    first_open = calendar.session_open(sess_dates[0])
    if start < first_open:
        # Find previous trading day relative to first session.
        try:
            prev = calendar.prev_trading_day(sess_dates[0])
            prev_close = calendar.session_close(prev)
        except ValueError:
            prev_close = start
        closed_lo = max(start, prev_close)
        closed_hi = min(end, first_open)
        if closed_hi > closed_lo:
            overnight = (sess_dates[0] - prev).days == 1 if prev_close != start else False
            w_closed = cfg.w_overnight if overnight else cfg.w_weekend
            full = (first_open - prev_close).total_seconds()
            if full > 0:
                weight += w_closed * float(
                    np.clip((closed_hi - closed_lo).total_seconds() / full, 0.0, 1.0)
                )

    return float(weight)


def effective_variance_time_years(
    t_start: datetime,
    t_end: datetime,
    calendar: TradingCalendar,
) -> float:
    """Annualized effective variance time T^eff."""
    w = effective_variance_weight(t_start, t_end, calendar)
    yw = calendar.config.year_weight
    if yw <= 0:
        return float("nan")
    return w / yw


def classify_expiries(
    quote_ts: datetime,
    expirations: Sequence[date],
    ead_date: date,
    ead_timing: str,
    next_ead_date: date | None,
    next_ead_timing: str | None,
    calendar: TradingCalendar,
    *,
    allow_multi_ead: bool = False,
    upcoming_eads: Sequence[date | datetime | tuple[date, str] | dict] | None = None,
    max_events: int = 4,
) -> pd.DataFrame:
    """Build per-expiry T_eff, D / d_vector indicators, and retention flags.

    Filters:
    - by default drop expiries that cross the *next* earnings event (τ_{j+1})
    - when ``allow_multi_ead=True``, keep those expiries (multi-event strip)
    - always drop post-first-event expiries with remaining effective session-days < 1.0
    """
    cfg = calendar.config
    quote_ts = _ensure_et(quote_ts)

    event_specs: list[tuple[date, str]] = [(_as_date(ead_date), str(ead_timing or "AMC"))]
    if upcoming_eads:
        for item in upcoming_eads:
            if isinstance(item, dict):
                d = _as_date(item.get("ead_date") or item.get("date"))
                t = str(item.get("ead_timing") or item.get("timing") or "AMC")
            elif isinstance(item, tuple) and len(item) >= 1:
                d = _as_date(item[0])
                t = str(item[1]) if len(item) > 1 else "AMC"
            else:
                d = _as_date(item)  # type: ignore[arg-type]
                t = "AMC"
            if d <= event_specs[0][0]:
                continue
            if all(d != existing[0] for existing in event_specs):
                event_specs.append((d, t))
    elif next_ead_date is not None:
        nd = _as_date(next_ead_date)
        if nd > event_specs[0][0]:
            event_specs.append((nd, str(next_ead_timing or "AMC")))

    event_specs = event_specs[: max(1, int(max_events))]
    event_ts_list = [event_timestamp(d, t) for d, t in event_specs]
    event_ts = event_ts_list[0]
    next_event_ts = event_ts_list[1] if len(event_ts_list) > 1 else (
        event_timestamp(next_ead_date, next_ead_timing or "AMC")
        if next_ead_date is not None
        else None
    )

    rows: list[dict] = []
    for exp in expirations:
        exp_d = _as_date(exp)
        if not calendar.is_trading_day(exp_d):
            try:
                exp_d = calendar.prev_trading_day(exp_d + timedelta(days=1))
            except ValueError:
                continue
        exp_ts = calendar.session_close(exp_d)
        if exp_ts <= quote_ts:
            continue

        crosses_next = bool(next_event_ts is not None and exp_ts > next_event_ts)
        d_vector = [int(exp_ts > ets) for ets in event_ts_list]
        d_flag = int(d_vector[0]) if d_vector else 0
        t_eff = effective_variance_time_years(quote_ts, exp_ts, calendar)
        cal_days = max((exp_d - quote_ts.date()).days, 0)
        t_calendar = cal_days / 365.0
        post_w = (
            effective_variance_weight(max(quote_ts, event_ts), exp_ts, calendar)
            if d_flag == 1
            else float("nan")
        )
        post_session_days = (
            post_w / cfg.w_session if d_flag == 1 and cfg.w_session > 0 else float("nan")
        )
        too_near = bool(
            d_flag == 1 and post_session_days < cfg.min_post_event_session_days
        )
        keep = (not too_near) and np.isfinite(t_eff) and t_eff > 0
        if not allow_multi_ead:
            keep = keep and (not crosses_next)

        rows.append(
            {
                "expiration": exp_d,
                "expiration_ts": exp_ts,
                "t_eff": t_eff,
                "t_calendar": t_calendar,
                "calendar_days": cal_days,
                "D": d_flag,
                "d_vector": d_vector,
                "post_event_session_days": post_session_days,
                "crosses_next_ead": crosses_next,
                "too_near_post_event": too_near,
                "keep": keep,
            }
        )

    cols = [
        "expiration",
        "expiration_ts",
        "t_eff",
        "t_calendar",
        "calendar_days",
        "D",
        "d_vector",
        "post_event_session_days",
        "crosses_next_ead",
        "too_near_post_event",
        "keep",
    ]
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(rows).sort_values("expiration").reset_index(drop=True)


def _as_date(x: date | datetime | pd.Timestamp | str) -> date:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, pd.Timestamp):
        return x.date()
    if isinstance(x, date):
        return x
    return pd.Timestamp(x).date()


def _ensure_et(ts: datetime | pd.Timestamp) -> datetime:
    if isinstance(ts, pd.Timestamp):
        ts = ts.to_pydatetime()
    if ts.tzinfo is None:
        return ts.replace(tzinfo=ET)
    return ts.astimezone(ET)


def _load_sessions(
    start: date, end: date
) -> tuple[pd.DatetimeIndex, str]:
    try:
        import pandas_market_calendars as mcal  # type: ignore

        cal = mcal.get_calendar("NYSE")
        sched = cal.schedule(start_date=start.isoformat(), end_date=end.isoformat())
        sessions = pd.DatetimeIndex(pd.to_datetime(sched.index).tz_localize(None).normalize())
        return sessions, "pandas_market_calendars"
    except Exception:
        return _fallback_sessions(start, end), "fallback"


def _fallback_sessions(start: date, end: date) -> pd.DatetimeIndex:
    days = pd.bdate_range(start=start, end=end, freq="C")
    keep = [d for d in days if d.date() not in _FALLBACK_HOLIDAYS]
    return pd.DatetimeIndex(keep)


@lru_cache(maxsize=8)
def cached_calendar(
    start_iso: str, end_iso: str, w_overnight: float, w_weekend: float
) -> TradingCalendar:
    cfg = CalendarConfig(w_overnight=w_overnight, w_weekend=w_weekend)
    return TradingCalendar.build(
        date.fromisoformat(start_iso), date.fromisoformat(end_iso), config=cfg
    )


def calendar_covering(
    dates: Iterable[date | datetime | str],
    config: CalendarConfig | None = None,
) -> TradingCalendar:
    ds = [_as_date(d) for d in dates]
    if not ds:
        today = date.today()
        ds = [today]
    return TradingCalendar.build(min(ds), max(ds), config=config)
