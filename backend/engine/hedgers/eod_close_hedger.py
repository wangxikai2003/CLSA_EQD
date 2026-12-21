"""EOD Close IF hedge: short book flat Dollar Δ; long book threshold band."""
from __future__ import annotations

from typing import Dict, Optional

from engine.hedgers.base_hedger import (
    BaseDeltaHedger,
    HedgeContext,
    HedgeDecision,
    OptionLot,
)

_EPS = 1e-12


def _sum_delta(lots: list[OptionLot], leg: Optional[str] = None) -> float:
    total = 0.0
    for lot in lots:
        if leg is not None and lot.leg != leg:
            continue
        if abs(float(lot.n)) <= _EPS:
            continue
        total += float(lot.n) * float(lot.delta)
    return total


def _live_lots(lots: list[OptionLot]) -> list[OptionLot]:
    return [lot for lot in lots if abs(float(lot.n)) > _EPS]


class EodCloseDeltaHedger(BaseDeltaHedger):
    """GS Step 1/2 EOD hedge on CFFEX IF.

    Short ATM strangle: flatten net short delta every close.
    Long OTM strangle: rebalance only when |net_long_delta| exceeds
    ``long_delta_threshold`` (absolute option-delta units after n·δ).

    When the option book is empty (all lots flat / expired), both hedge
    futures targets are forced to 0 — no orphan futures at expiry / EOD.
    """

    def __init__(
        self,
        *,
        long_delta_threshold: float = 0.0,
        m_opt: float = 100.0,
        m_fut: float = 300.0,
        short_fut_key: str = "IF_short",
        long_fut_key: str = "IF_long",
        flatten_short: bool = True,
    ) -> None:
        self.long_delta_threshold = float(long_delta_threshold)
        self.m_opt = float(m_opt)
        self.m_fut = float(m_fut)
        self.short_fut_key = short_fut_key
        self.long_fut_key = long_fut_key
        self.flatten_short = bool(flatten_short)

    def _opt_to_fut(self, opt_delta_pts: float) -> float:
        """Map option-point delta sum to IF contracts (signed)."""
        if self.m_fut <= 0:
            return 0.0
        return -opt_delta_pts * (self.m_opt / self.m_fut)

    def _hedge_px(self, ctx: HedgeContext, lots: list[OptionLot]) -> float:
        state = ctx.market_state or {}
        for key in ("fut_px", "forward", "spot"):
            try:
                px = float(state.get(key))
            except (TypeError, ValueError):
                continue
            if px == px and px > 0:
                return px
        fwds = [float(lot.forward) for lot in lots if float(lot.forward) == float(lot.forward) and float(lot.forward) > 0]
        if fwds:
            return float(sorted(fwds)[len(fwds) // 2])
        return 0.0

    def _dollar_delta(self, lots: list[OptionLot], leg: Optional[str], hedge_px: float) -> float:
        total = 0.0
        for lot in lots:
            if leg is not None and lot.leg != leg:
                continue
            if abs(float(lot.n)) <= _EPS:
                continue
            fwd = float(lot.forward)
            if not (fwd == fwd and fwd > 0):
                fwd = float(hedge_px)
            if not (fwd == fwd and fwd > 0):
                continue
            total += float(lot.n) * float(lot.delta) * self.m_opt * fwd
        return total

    def _dollar_to_fut(self, dollar_delta: float, hedge_px: float) -> float:
        if self.m_fut <= 0 or not (hedge_px == hedge_px and hedge_px > 0):
            return 0.0
        return -float(dollar_delta) / (self.m_fut * float(hedge_px))

    def _pt_cash(self, opt_delta_pts: float, fut_contracts: float) -> float:
        """Cash-point hedge residual: Σ n·δ·m_opt + N_fut·m_fut."""
        return float(opt_delta_pts) * self.m_opt + float(fut_contracts) * self.m_fut

    def compute_curve_adjusted_delta(self, ctx: HedgeContext) -> float:
        # EOD path: no curve adjustment.
        return _sum_delta(ctx.active_lots)

    def on_intraday_bar(self, ctx: HedgeContext) -> Optional[HedgeDecision]:
        return None

    def compute_eod_hedge(self, ctx: HedgeContext) -> HedgeDecision:
        thr = float(ctx.params.get("long_delta_threshold", self.long_delta_threshold))
        live = _live_lots(ctx.active_lots)
        short_d = _sum_delta(live, "short")
        long_d = _sum_delta(live, "long")
        before = short_d + long_d
        hedge_px = self._hedge_px(ctx, live)
        short_dollar = self._dollar_delta(live, "short", hedge_px)
        long_dollar = self._dollar_delta(live, "long", hedge_px)

        # Edge: no live options → flatten all hedge futures (expiry / last bar).
        if not live:
            targets = {self.short_fut_key: 0.0, self.long_fut_key: 0.0}
            return HedgeDecision(
                target_futures_positions=targets,
                delta_before_hedge=before,
                delta_after_hedge=0.0,
                curve_adjustment_delta=0.0,
                hedge_reason="options_flat_flatten_fut",
                short_delta=short_d,
                long_delta=long_d,
                net_hedge_pt_delta=0.0,
                unhedged_band_pt_delta=0.0,
            )

        targets: Dict[str, float] = dict(ctx.current_futures_positions)
        reasons: list[str] = []

        if self.flatten_short:
            targets[self.short_fut_key] = self._dollar_to_fut(short_dollar, hedge_px)
            reasons.append("short_flat")
        else:
            targets.setdefault(
                self.short_fut_key,
                float(ctx.current_futures_positions.get(self.short_fut_key, 0.0)),
            )

        prev_long = float(ctx.current_futures_positions.get(self.long_fut_key, 0.0))
        band_residual_opt = 0.0
        # thr<=0: always mark long book to target (incl. long_d≈0 → flatten IF_long).
        # thr>0: rehedge only on band breach; otherwise keep yesterday's IF_long.
        if thr <= _EPS or abs(long_d) > thr + _EPS:
            targets[self.long_fut_key] = self._dollar_to_fut(long_dollar, hedge_px)
            reasons.append("long_flat" if thr <= _EPS else "long_threshold_breach")
        else:
            targets[self.long_fut_key] = prev_long
            reasons.append("long_hold_band")
            # Band residual in option-point units: long opts + held long futures.
            fut_long = prev_long
            band_residual_opt = long_d + fut_long * (self.m_fut / self.m_opt if self.m_opt else 0.0)

        fut_short = float(targets.get(self.short_fut_key, 0.0))
        fut_long = float(targets.get(self.long_fut_key, 0.0))
        fut_opt_equiv = (fut_short + fut_long) * (self.m_fut / self.m_opt) if self.m_opt else 0.0
        after = before + fut_opt_equiv

        return HedgeDecision(
            target_futures_positions=targets,
            delta_before_hedge=before,
            delta_after_hedge=after,
            curve_adjustment_delta=0.0,
            hedge_reason="+".join(reasons),
            short_delta=short_d,
            long_delta=long_d,
            net_hedge_pt_delta=self._pt_cash(before, fut_short + fut_long),
            unhedged_band_pt_delta=band_residual_opt * self.m_opt,
        )
