"""Multi-expiry bounded WLS earnings strip + Close-to-Close ERP backtest."""

from .earnings_alignment import AlignedEvent, AlignmentConfig, align_events_df
from .earnings_vrp_backtest import (
    BacktestConfig,
    EarningsBacktestEngine,
    generate_vrp_report,
    is_inverted_ok_status,
    plot_vrp_diagnostics,
    run_earnings_vrp_backtest,
)
from .effective_variance_time import CalendarConfig, TradingCalendar
from .interfaces import (
    ALPHA_BG_VAR_FLOOR,
    ATMInterpolatedExtractor,
    BaseStrikeVarianceExtractor,
    BaseTermStructureStripper,
    DubinskyBoundedWLSStripper,
    ExpiryVariancePoint,
    ModelFreeSVIWingExtractor,
    ORATSPowerLawMultiEventStripper,
    RuleBased5xVolStripper,
    StrippingResult,
)
from .wls_strip import TermStructureResult, fit_wls_term_structure, strip_earnings_from_chain

__all__ = [
    "ALPHA_BG_VAR_FLOOR",
    "AlignedEvent",
    "AlignmentConfig",
    "ATMInterpolatedExtractor",
    "BacktestConfig",
    "BaseStrikeVarianceExtractor",
    "BaseTermStructureStripper",
    "CalendarConfig",
    "DubinskyBoundedWLSStripper",
    "EarningsBacktestEngine",
    "ExpiryVariancePoint",
    "ModelFreeSVIWingExtractor",
    "ORATSPowerLawMultiEventStripper",
    "RuleBased5xVolStripper",
    "StrippingResult",
    "TermStructureResult",
    "TradingCalendar",
    "align_events_df",
    "fit_wls_term_structure",
    "generate_vrp_report",
    "is_inverted_ok_status",
    "plot_vrp_diagnostics",
    "run_earnings_vrp_backtest",
    "strip_earnings_from_chain",
]
