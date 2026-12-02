"""Multi-expiry WLS earnings strip + Close-to-Close VRP backtest."""

from .earnings_alignment import AlignedEvent, AlignmentConfig, align_events_df
from .earnings_vrp_backtest import (
    BacktestConfig,
    generate_vrp_report,
    plot_vrp_diagnostics,
    run_earnings_vrp_backtest,
)
from .effective_variance_time import CalendarConfig, TradingCalendar
from .wls_strip import TermStructureResult, fit_wls_term_structure, strip_earnings_from_chain

__all__ = [
    "AlignedEvent",
    "AlignmentConfig",
    "BacktestConfig",
    "CalendarConfig",
    "TermStructureResult",
    "TradingCalendar",
    "align_events_df",
    "fit_wls_term_structure",
    "generate_vrp_report",
    "plot_vrp_diagnostics",
    "run_earnings_vrp_backtest",
    "strip_earnings_from_chain",
]
