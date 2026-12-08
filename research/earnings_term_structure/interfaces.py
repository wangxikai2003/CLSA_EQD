"""Extensible interfaces for strike-dimension variance extraction and term stripping.

Active implementations:
  - ATMInterpolatedExtractor
  - ORATSPowerLawMultiEventStripper (default)
  - RuleBased5xVolStripper

Legacy:
  - DubinskyBoundedWLSStripper

Reserved (stubs):
  - ModelFreeSVIWingExtractor
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Sequence

import numpy as np
import pandas as pd


# Floor on annualized background variance α (BgVol ≥ 5%).
ALPHA_BG_VAR_FLOOR: float = 0.05**2  # 0.0025
IE_EPS: float = 1e-6


@dataclass
class ExpiryVariancePoint:
    """Standardized per-expiry annualized variance observation for stripping."""

    expiration: date
    t_eff: float
    D: int
    variance: float  # annualized total variance σ²_ATM(T) or MF wing-adjusted
    weight: float
    forward: float = float("nan")
    atm_iv: float = float("nan")
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def x(self) -> float:
        """Regressor x = D / T_eff for Dubinsky flat-background strip."""
        if not np.isfinite(self.t_eff) or self.t_eff <= 0:
            return float("nan")
        return float(self.D) / float(self.t_eff)


@dataclass
class StrippingResult:
    """Output of a term-structure earnings variance stripper."""

    implied_earning_move: float
    background_vol: float
    alpha_bg_var: float
    beta_jump_var: float
    beta_tstat: float
    r_squared: float
    num_expiries: int
    status: str
    max_resid_expiry: date | None = None
    max_std_resid: float = float("nan")
    alpha_floor_hit: bool = False
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def is_inverted(self) -> bool:
        return (
            np.isfinite(self.implied_earning_move)
            and self.implied_earning_move > IE_EPS
            and "NON_INVERTED" not in (self.status or "")
        )


class BaseStrikeVarianceExtractor(ABC):
    """Strike-dimension variance extractor (ATM / SVI-wing / …)."""

    @abstractmethod
    def extract_expiry_variance(
        self,
        chain_slice: pd.DataFrame,
        forward_price: float,
        t_eff: float,
        has_ex_div: bool,
    ) -> ExpiryVariancePoint:
        """Return annualized variance, liquidity weight, and smile/wing metadata."""


class BaseTermStructureStripper(ABC):
    """Term-structure model that strips single-event (or multi-event) jump variance."""

    allow_multi_ead: bool = False
    max_events: int = 1

    @abstractmethod
    def strip_earnings_variance(
        self,
        expiry_points: Sequence[ExpiryVariancePoint],
        upcoming_eads: Sequence[datetime | date],
    ) -> StrippingResult:
        """Fit IE / BgVol (and optional multi-event curve) from expiry variance points."""


class ATMInterpolatedExtractor(BaseStrikeVarianceExtractor):
    """Active Method: synthetic ATM variance via log-moneyness interpolation around F."""

    def __init__(self, atm_config: Any | None = None) -> None:
        from .atm_term_structure import ATMConfig, synthetic_atm_variance

        self._cfg = atm_config or ATMConfig()
        self._synthetic_atm_variance = synthetic_atm_variance

    def extract_expiry_variance(
        self,
        chain_slice: pd.DataFrame,
        forward_price: float,
        t_eff: float,
        has_ex_div: bool,
    ) -> ExpiryVariancePoint:
        atm = self._synthetic_atm_variance(
            chain_slice,
            forward_price,
            put_only=bool(has_ex_div),
            config=self._cfg,
        )
        return ExpiryVariancePoint(
            expiration=date.min,
            t_eff=float(t_eff),
            D=0,
            variance=float(atm["atm_var"]),
            weight=float(atm["weight"]),
            forward=float(forward_price),
            atm_iv=float(atm["atm_iv"]),
            metadata={
                "iv_spread": float(atm["iv_spread"]),
                "status": str(atm["status"]),
                "put_only": bool(has_ex_div),
            },
        )


class DubinskyBoundedWLSStripper(BaseTermStructureStripper):
    """Legacy Method 3: σ²(T)=α+β(D/T_eff) with physically bounded WLS."""

    allow_multi_ead = False
    max_events = 1

    def __init__(
        self,
        *,
        alpha_floor: float = ALPHA_BG_VAR_FLOOR,
        beta_floor: float = 0.0,
    ) -> None:
        self.alpha_floor = float(alpha_floor)
        self.beta_floor = float(beta_floor)

    def strip_earnings_variance(
        self,
        expiry_points: Sequence[ExpiryVariancePoint],
        upcoming_eads: Sequence[datetime | date],
    ) -> StrippingResult:
        _ = upcoming_eads
        from .wls_strip import fit_bounded_wls_from_points

        return fit_bounded_wls_from_points(
            expiry_points,
            alpha_floor=self.alpha_floor,
            beta_floor=self.beta_floor,
        )


class ORATSPowerLawMultiEventStripper(BaseTermStructureStripper):
    """σ²_ATM(T)=α_∞ + γ·T^{-0.5} + (1/T)·Σ D_m·β_m (bounded ridge WLS)."""

    allow_multi_ead = True
    max_events = 4

    def __init__(
        self,
        *,
        alpha_floor: float = ALPHA_BG_VAR_FLOOR,
        kappa: float = 0.5,
        lambda_gamma: float = 1e-4,
        lambda_beta: float = 1e-2,
        beta_prior: float | None = None,
        max_events: int = 4,
    ) -> None:
        self.alpha_floor = float(alpha_floor)
        self.kappa = float(kappa)
        self.lambda_gamma = float(lambda_gamma)
        self.lambda_beta = float(lambda_beta)
        self.beta_prior = beta_prior
        self.max_events = int(max_events)

    def strip_earnings_variance(
        self,
        expiry_points: Sequence[ExpiryVariancePoint],
        upcoming_eads: Sequence[datetime | date],
    ) -> StrippingResult:
        from .wls_strip import fit_orats_power_law_multi_event

        return fit_orats_power_law_multi_event(
            expiry_points,
            upcoming_eads,
            alpha_floor=self.alpha_floor,
            kappa=self.kappa,
            lambda_gamma=self.lambda_gamma,
            lambda_beta=self.lambda_beta,
            beta_prior=self.beta_prior,
            max_events=self.max_events,
        )


class RuleBased5xVolStripper(BaseTermStructureStripper):
    """Two-point rule: event day vol = 5× daily background vol."""

    allow_multi_ead = False
    max_events = 1

    def strip_earnings_variance(
        self,
        expiry_points: Sequence[ExpiryVariancePoint],
        upcoming_eads: Sequence[datetime | date],
    ) -> StrippingResult:
        from .wls_strip import fit_rule_based_5x_vol

        return fit_rule_based_5x_vol(expiry_points, upcoming_eads)


class ModelFreeSVIWingExtractor(BaseStrikeVarianceExtractor):
    """Reserved: Gatheral SVI + BKM/VIX wing-adjusted total variance (not implemented)."""

    def extract_expiry_variance(
        self,
        chain_slice: pd.DataFrame,
        forward_price: float,
        t_eff: float,
        has_ex_div: bool,
    ) -> ExpiryVariancePoint:
        raise NotImplementedError(
            "ModelFreeSVIWingExtractor is reserved for a future release "
            "(SVI smile + Bakshi–Kapadia–Madan / VIX static replication)."
        )
