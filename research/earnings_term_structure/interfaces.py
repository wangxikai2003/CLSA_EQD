"""Extensible interfaces for strike-dimension variance extraction and term stripping.

Active implementations:
  - ATMInterpolatedExtractor
  - DubinskyBoundedWLSStripper

Reserved (stubs only — do not implement yet):
  - ModelFreeSVIWingExtractor
  - ORATSPowerLawMultiEventStripper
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
        # expiration filled by caller when assembling the panel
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
    """Active Method 3: σ²(T)=α+β(D/T_eff) with physically bounded WLS."""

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
        _ = upcoming_eads  # reserved for multi-event strippers
        from .wls_strip import fit_bounded_wls_from_points

        return fit_bounded_wls_from_points(
            expiry_points,
            alpha_floor=self.alpha_floor,
            beta_floor=self.beta_floor,
        )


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


class ORATSPowerLawMultiEventStripper(BaseTermStructureStripper):
    """Reserved: ORATS-style sloping background + multi-EAD strip (not implemented)."""

    def strip_earnings_variance(
        self,
        expiry_points: Sequence[ExpiryVariancePoint],
        upcoming_eads: Sequence[datetime | date],
    ) -> StrippingResult:
        raise NotImplementedError(
            "ORATSPowerLawMultiEventStripper is reserved for a future release "
            "(power-law background vol + joint multi-event IE strip)."
        )
