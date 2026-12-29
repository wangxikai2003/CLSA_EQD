"""Execution prices and transaction costs."""
from __future__ import annotations

from typing import Any, Dict

import numpy as np

from engine.hom_research import pricing

COST_KEYS = (
    "cost_option_fee",
    "cost_option_spread",
    "cost_option_slippage",
    "cost_close",
    "cost_futures_fee",
    "cost_futures_slippage",
    "cost_roll",
)
FEE_KEYS = ("cost_option_fee", "cost_close", "cost_futures_fee", "cost_roll")
SPREAD_KEYS = ("cost_option_spread", "cost_option_slippage", "cost_futures_slippage")


def cost_mode(cfg: Dict[str, Any]) -> str:
    return (cfg.get("costs") or {}).get("mode") or "default"


def _fee_scale(cfg: Dict[str, Any]) -> float:
    return float(cfg["costs"]["cost_multiplier"]) if cost_mode(cfg) == "default" else 0.0


def option_fills(
    cfg: Dict[str, Any],
    qty: np.ndarray,
    mark: np.ndarray,
    F: np.ndarray,
    K: np.ndarray,
    days: np.ndarray,
    iv: np.ndarray,
    r: np.ndarray,
    is_call: np.ndarray,
    delta: np.ndarray,
    mult: np.ndarray,
    bid: np.ndarray,
    ask: np.ndarray,
    *,
    closing: bool = False,
) -> Dict[str, np.ndarray]:
    """Fill price and cost components for signed traded quantities."""
    c = cfg["costs"]
    mode = cfg["execution"]["mode"]
    k = float(c["cost_multiplier"])
    kf = _fee_scale(cfg)
    qty = np.asarray(qty, dtype=float)
    lots = np.abs(qty)
    buy = qty > 0
    n = qty.size
    fee = lots * c["option_fee_per_lot"] * kf
    close = lots * c["close_cost_per_lot"] * kf if closing else np.zeros(n)

    real = np.isfinite(bid) & np.isfinite(ask) & (ask >= bid) & (bid > 0)
    estimated = ~real
    spread_pts = np.zeros(n)
    slip_pts = np.zeros(n)
    fill = np.asarray(mark, dtype=float).copy()

    if mode != "mid" and n and cost_mode(cfg) != "zero":
        bump = pricing.vol_bump(iv, c["vol_bump_min"], c["vol_bump_frac"])
        bump = bump * np.where(np.abs(delta) < c["tail_delta_threshold"], c["tail_spread_mult"], 1.0)
        hs = pricing.bump_half_spread(F, K, days, iv, r, is_call, bump)
        proxy = np.where(buy, hs["up"], hs["down"])
        proxy = np.maximum(proxy, c["min_half_spread_ticks"] * c["tick"]) * k
        quote = np.where(buy, mark + proxy, mark - proxy)
        real_quote = np.where(buy, ask, bid)
        # Real quotes: cost is the distance of the quote from the mark.
        base = np.where(real, real_quote, quote)
        spread_pts = np.where(buy, base - mark, mark - base)
        if mode == "conservative":
            # Proxy spreads already carry the cost multiplier.
            frac = np.where(real, k, 1.0) * c["option_slippage_spread_frac"]
            slip_pts = c["option_slippage_ticks"] * c["tick"] * k + frac * np.abs(spread_pts)
        # Estimated costs on cheap options are capped as a share of the mark.
        cap = c["spread_cap_frac"] * mark
        over = estimated & (spread_pts + slip_pts > cap)
        scale = np.where(over, cap / np.maximum(spread_pts + slip_pts, 1e-12), 1.0)
        spread_pts = spread_pts * scale
        slip_pts = slip_pts * scale
        fill = np.where(buy, mark + spread_pts + slip_pts, mark - spread_pts - slip_pts)
        neg = fill < 0
        if neg.any():
            excess = -fill[neg]
            take = np.minimum(excess, slip_pts[neg])
            slip_pts[neg] -= take
            spread_pts[neg] -= excess - take
            fill = np.where(buy, mark + spread_pts + slip_pts, mark - spread_pts - slip_pts)

    spread = spread_pts * lots * mult
    slip = slip_pts * lots * mult
    return {
        "fill": fill,
        "spread_pts": spread_pts,
        "slip_pts": slip_pts,
        "estimated": estimated,
        "cost_option_fee": fee,
        "cost_option_spread": spread,
        "cost_option_slippage": slip,
        "cost_close": close,
    }


def futures_costs(cfg: Dict[str, Any], qty: float, px: float, m_fut: float, *, rolling: bool = False) -> Dict[str, float]:
    c = cfg["costs"]
    k = float(c["cost_multiplier"])
    kf = _fee_scale(cfg)
    lots = abs(float(qty))
    slip = 0.0
    if cfg["execution"]["mode"] == "conservative" and cost_mode(cfg) != "zero":
        slip = lots * c["futures_slippage_ticks"] * c["futures_tick"] * m_fut * k
    return {
        "cost_futures_fee": lots * px * m_fut * c["futures_fee_rate"] * kf,
        "cost_futures_slippage": slip,
        "cost_roll": lots * c["roll_cost_per_lot"] * kf if rolling else 0.0,
    }


def execution_note(cfg: Dict[str, Any], has_bid_ask: bool) -> Dict[str, Any]:
    from engine.hom_research.config import COST_MODE_LABELS

    mode = cfg["execution"]["mode"]
    cm = cost_mode(cfg)
    if mode == "mid":
        msg = "mid 模式按收盘价成交，仅扣手续费。" if cm == "default" else "mid 模式按收盘价成交。"
    elif has_bid_ask:
        msg = "优先使用输入面板中的真实 bid/ask；缺失行使用估算半价差。"
    else:
        c = cfg["costs"]
        msg = (
            "本地无期权 bid/ask，成交价为估算：代理半价差取 "
            f"max({c['vol_bump_min']:.3f}, {c['vol_bump_frac']:.0%}×IV) 的 vol bump 对应价格变动"
            f"（|δ|<{c['tail_delta_threshold']:.2f} 放大 {c['tail_spread_mult']} 倍）与 "
            f"{c['min_half_spread_ticks']} tick 的较大者"
            + ("，并叠加滑点。" if mode == "conservative" else "。")
        )
    if cm == "zero":
        msg = "零交易成本：按收盘价成交，手续费、价差和滑点全部为 0。"
    elif cm == "no_fees":
        msg += "无手续费：期权、期货手续费及换月、平仓附加费为 0，价差和滑点照常。"
    return {
        "mode": mode,
        "cost_mode": cm,
        "cost_mode_label": COST_MODE_LABELS[cm],
        "price_source": "bid_ask" if has_bid_ask and mode != "mid" else "estimated",
        "estimated": not has_bid_ask or mode == "mid",
        "proxy": msg,
        "lag_days": cfg["execution"]["lag_days"],
    }
