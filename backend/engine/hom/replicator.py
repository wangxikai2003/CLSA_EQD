"""Model-free higher-order moment static replication on a discrete strike grid."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np

from engine.hom.strike_filter import FilteredStrip


@dataclass
class ReplicationResult:
    n_i: np.ndarray
    ivar: float
    iskew: float
    ikurt: float
    raw_sum: float
    scale: float
    premium: float  # sum n_i * Q_i (option points, before multiplier)


class HigherOrderMomentReplicator:
    """Discrete Bakshi–Kapadia–Madan style 3rd/4th moment + corridor variance strips."""

    @staticmethod
    def implied_variance(strip: FilteredStrip) -> float:
        """Annualized model-free implied variance on the filtered grid."""
        T = max(float(strip.ttm), 1e-8)
        F = float(strip.forward)
        K0 = float(strip.k0)
        r = float(strip.r)
        disc = math.exp(r * T)
        acc = 0.0
        for i, k in enumerate(strip.strikes):
            if k <= 0:
                continue
            acc += float(strip.delta_k[i]) / (k * k) * disc * float(strip.quotes[i])
        ivar = (2.0 / T) * acc - (1.0 / T) * ((F / K0) - 1.0) ** 2
        return float(max(ivar, 1e-8))

    @staticmethod
    def _log_u(strikes: np.ndarray, forward: float) -> np.ndarray:
        F = max(float(forward), 1e-12)
        return np.log(np.maximum(strikes.astype(float), 1e-12) / F)

    @classmethod
    def skew_raw_weights(cls, strip: FilteredStrip) -> np.ndarray:
        """n_i = +ΔK * 3u(2-u)/K²  → short OTM puts, long OTM calls (per unit swap)."""
        u = cls._log_u(strip.strikes, strip.forward)
        k = np.maximum(strip.strikes.astype(float), 1e-12)
        raw = strip.delta_k * (3.0 * u * (2.0 - u)) / (k * k)
        raw[np.abs(u) < 1e-12] = 0.0
        return raw.astype(float)

    @classmethod
    def kurt_raw_weights(cls, strip: FilteredStrip) -> np.ndarray:
        """n_i = -ΔK * 4u²(3-u)/K²  → U-shaped short wings (per unit swap)."""
        u = cls._log_u(strip.strikes, strip.forward)
        k = np.maximum(strip.strikes.astype(float), 1e-12)
        raw = -strip.delta_k * (4.0 * u * u * (3.0 - u)) / (k * k)
        raw[np.abs(u) < 1e-12] = 0.0
        return raw.astype(float)

    @classmethod
    def corr_var_raw_weights(
        cls,
        strip: FilteredStrip,
        k_low: float,
        k_high: float,
    ) -> np.ndarray:
        """n_i = +ΔK * 2/K² on corridor [K_low, K_high]."""
        k = np.maximum(strip.strikes.astype(float), 1e-12)
        mask = (k >= float(k_low) - 1e-9) & (k <= float(k_high) + 1e-9)
        raw = np.where(mask, strip.delta_k * 2.0 / (k * k), 0.0)
        return raw.astype(float)

    @staticmethod
    def normalize_to_units(raw: np.ndarray, target_units: float) -> Tuple[np.ndarray, float]:
        """Multiply per-unit BKM holdings by target swap units (active-grid truncation)."""
        tu = float(target_units)
        if not math.isfinite(tu) or abs(tu) < 1e-16:
            return np.zeros_like(raw), 0.0
        return raw * tu, tu

    @staticmethod
    def _horizon(strip: FilteredStrip, ivar: float) -> Tuple[float, float, float]:
        T = max(float(strip.ttm), 1e-8)
        disc = math.exp(float(strip.r) * T)
        vt = max(float(ivar) * T, 1e-16)
        return T, disc, vt

    @classmethod
    def replicate_skew(
        cls,
        strip: FilteredStrip,
        target_units: float,
    ) -> ReplicationResult:
        raw = cls.skew_raw_weights(strip)
        ivar = cls.implied_variance(strip)
        _T, disc, vt = cls._horizon(strip, ivar)
        iskew = (disc * float(np.sum(raw * strip.quotes))) / max(vt ** 1.5, 1e-12)
        tu = float(target_units)
        if not math.isfinite(tu) or abs(tu) < 1e-16:
            scale = 0.0
            n_i = np.zeros_like(raw)
        else:
            scale = tu / max(vt ** 1.5, 1e-12)
            if not math.isfinite(scale):
                scale = 0.0
            n_i = raw * scale
        premium = float(np.sum(n_i * strip.quotes))
        return ReplicationResult(
            n_i=n_i,
            ivar=ivar,
            iskew=float(iskew),
            ikurt=float("nan"),
            raw_sum=float(np.sum(np.abs(raw))),
            scale=float(scale),
            premium=premium,
        )

    @classmethod
    def replicate_kurt(
        cls,
        strip: FilteredStrip,
        target_units: float,
    ) -> ReplicationResult:
        """``target_units > 0`` → short kurtosis strip (raw formula already short-wing)."""
        raw = cls.kurt_raw_weights(strip)
        ivar = cls.implied_variance(strip)
        _T, disc, vt = cls._horizon(strip, ivar)
        ikurt = abs(disc * float(np.sum(raw * strip.quotes))) / max(vt ** 2.0, 1e-12)
        tu = float(target_units)
        if not math.isfinite(tu) or abs(tu) < 1e-16:
            scale = 0.0
            n_i = np.zeros_like(raw)
        else:
            scale = tu / max(vt ** 2.0, 1e-12)
            if not math.isfinite(scale):
                scale = 0.0
            n_i = raw * scale
        premium = float(np.sum(n_i * strip.quotes))
        return ReplicationResult(
            n_i=n_i,
            ivar=ivar,
            iskew=float("nan"),
            ikurt=float(ikurt),
            raw_sum=float(np.sum(np.abs(raw))),
            scale=float(scale),
            premium=premium,
        )

    @classmethod
    def replicate_corr_var(
        cls,
        strip: FilteredStrip,
        k_low: float,
        k_high: float,
        target_premium: Optional[float] = None,
        target_units: float = 1.0,
    ) -> ReplicationResult:
        raw = cls.corr_var_raw_weights(strip, k_low, k_high)
        if target_premium is not None:
            prem_raw = float(np.sum(raw * strip.quotes))
            if abs(prem_raw) < 1e-12:
                n_i = np.zeros_like(raw)
                scale = 0.0
            else:
                scale = float(target_premium) / prem_raw
                n_i = raw * scale
        else:
            n_i, scale = cls.normalize_to_units(raw, float(target_units))
        ivar = cls.implied_variance(strip)
        premium = float(np.sum(n_i * strip.quotes))
        return ReplicationResult(
            n_i=n_i,
            ivar=ivar,
            iskew=float("nan"),
            ikurt=float("nan"),
            raw_sum=float(np.sum(np.abs(raw))),
            scale=scale,
            premium=premium,
        )

    @staticmethod
    def skewness_swap_payoff(
        r_hold: float,
        ivar: float,
        dt: float,
        iskew: float,
        units: float,
    ) -> float:
        """SkewnessSwap = Units * (R^3 / (IVar*Δt)^{3/2} - ISkew)."""
        denom = max((float(ivar) * max(float(dt), 1e-12)) ** 1.5, 1e-16)
        return float(units) * ((float(r_hold) ** 3) / denom - float(iskew))

    @staticmethod
    def kurtosis_swap_payoff(
        r_hold: float,
        ivar: float,
        dt: float,
        ikurt: float,
        units: float,
    ) -> float:
        """KurtosisSwap = Units * (R^4 / (IVar*Δt)^2 - IKurt)."""
        denom = max((float(ivar) * max(float(dt), 1e-12)) ** 2, 1e-16)
        return float(units) * ((float(r_hold) ** 4) / denom - float(ikurt))
