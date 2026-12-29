"""Performance, risk, trading quality and regime analytics."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from engine.hom_research import construction, execution, moments, risk
from engine.hom_research.attribution import ATTR_KEYS
from engine.hom_research.config import WEIGHT_DEFINITIONS

REPLICATION_NOTE = (
    "实际交易组合（Actual Tradable Portfolio）经过流动性筛选、档位合并、预算缩放、风控与整手处理，"
    "不构成完整的 Synthetic Moment 复制。理论组合（Theoretical Weight Portfolio）和理论矩序列仅作研究参考。"
)
REGIMES = ("bull", "bear", "high_vol", "low_vol", "high_skew", "low_skew",
           "large_down_move", "large_up_move", "vol_expansion", "vol_contraction")


def clean(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [clean(v) for v in obj.tolist()]
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        f = float(obj)
        return round(f, 8) if math.isfinite(f) and abs(f) < 1 else (round(f, 4) if math.isfinite(f) else None)
    if obj is None or isinstance(obj, str):
        return obj
    return str(obj)


def records(df: pd.DataFrame) -> List[Dict[str, Any]]:
    return clean(df.to_dict(orient="records"))


def columns(df: pd.DataFrame) -> Dict[str, List[Any]]:
    return {c: clean(df[c].tolist()) for c in df.columns}


def performance(daily: pd.DataFrame, nav0: float) -> Dict[str, Any]:
    r = daily["ret"].to_numpy(float)
    nav = daily["nav"].to_numpy(float)
    n = len(r)
    total = nav[-1] / nav0 - 1.0
    years = n / 252.0
    ann = (nav[-1] / nav0) ** (1.0 / years) - 1.0 if nav[-1] > 0 and years > 0 else -1.0
    vol = r.std(ddof=1) * math.sqrt(252) if n > 1 else 0.0
    down = np.sqrt(np.mean(np.minimum(r, 0.0) ** 2)) * math.sqrt(252)
    peak = np.maximum.accumulate(np.concatenate([[nav0], nav]))[1:]
    dd = nav / peak - 1.0
    mdd = float(dd.min())
    pnl = daily["net_pnl"].to_numpy(float)
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    active = len(wins) + len(losses)
    idx = pd.to_datetime(daily["date"])
    s = pd.Series(r, index=idx)
    monthly = s.groupby(s.index.to_period("M")).apply(lambda x: (1 + x).prod() - 1)
    yearly = s.groupby(s.index.year).apply(lambda x: (1 + x).prod() - 1)
    mean = r.mean() * 252
    return {
        "total_return": total, "annualized_return": ann, "annualized_vol": vol,
        "sharpe": mean / vol if vol > 0 else np.nan, "sortino": mean / down if down > 0 else np.nan,
        "max_drawdown": mdd, "calmar": ann / abs(mdd) if mdd < 0 else np.nan,
        "win_rate": len(wins) / active if active else np.nan,
        "avg_win": wins.mean() if len(wins) else 0.0, "avg_loss": losses.mean() if len(losses) else 0.0,
        "profit_factor": wins.sum() / -losses.sum() if len(losses) else np.nan,
        "final_nav": nav[-1], "n_days": n, "start": daily["date"].iloc[0], "end": daily["date"].iloc[-1],
        "monthly_returns": {str(k): float(v) for k, v in monthly.items()},
        "yearly_returns": {str(k): float(v) for k, v in yearly.items()},
    }


def risk_metrics(daily: pd.DataFrame, stress: pd.DataFrame, nav0: float) -> Dict[str, Any]:
    def mx(c):
        return float(daily[c].abs().max())

    pnl = daily["net_pnl"]
    month = pnl.groupby(daily["date"].str[:7]).sum()
    var95, var99 = np.percentile(pnl, 5), np.percentile(pnl, 1)
    stress_tbl = []
    if len(stress):
        for c in stress.columns[1:]:
            col = stress[c].to_numpy(float)
            i = int(np.argmin(col))
            stress_tbl.append({"scenario": c, "latest": float(col[-1]), "worst": float(col[i]),
                               "worst_date": stress["date"].iloc[i], "average": float(col.mean())})
    util = []
    for c in [c for c in daily.columns if c.startswith("util_")]:
        col = daily[c].to_numpy(float)
        util.append({"limit": c[5:], "latest": float(col[-1]), "max": float(col.max()), "avg": float(col.mean())})
    return {
        "max_gross_exposure": mx("gross_exposure"), "max_net_exposure": mx("net_exposure"),
        "max_gross_notional": mx("gross_notional"), "max_net_notional": mx("net_notional"),
        "max_dollar_delta": mx("net_dollar_delta"), "max_option_dollar_delta": mx("option_dollar_delta"),
        "max_gamma": mx("gamma"), "max_vega": mx("vega"), "max_gross_vega": mx("gross_vega"),
        "max_theta": mx("theta"), "max_short_put_leverage": mx("short_put_notional") / nav0,
        "worst_day_pnl": float(pnl.min()), "worst_day": daily["date"].iloc[int(pnl.to_numpy().argmin())],
        "worst_month_pnl": float(month.min()), "worst_month": str(month.idxmin()),
        "var_95": float(var95), "cvar_95": float(pnl[pnl <= var95].mean()),
        "var_99": float(var99), "cvar_99": float(pnl[pnl <= var99].mean()),
        "tail_loss": float(min(stress.iloc[:, 1:].to_numpy().min(), 0.0)) if len(stress) else 0.0,
        "max_stress_loss": float(daily["stress_loss"].max()),
        "stress": stress_tbl, "utilisation": util,
    }


def exposure_summary(daily: pd.DataFrame, stress_tbl: List[Dict[str, Any]]) -> Dict[str, Any]:
    keys = ("delta", "gamma", "vega", "gross_vega", "theta", "put_wing_vega", "call_wing_vega", "atm_vega",
            "put_tail_notional", "call_tail_notional", "gross_notional", "net_notional", "short_put_notional",
            "premium_value", "futures_dollar_delta", "net_dollar_delta")
    live = daily[daily["vintages_live"] > 0]
    base = live if len(live) else daily
    return {
        "latest": {k: float(daily[k].iloc[-1]) for k in keys},
        "average": {k: float(base[k].mean()) for k in keys},
        "max_abs": {k: float(daily[k].abs().max()) for k in keys},
        "max_loss": float(daily["net_pnl"].min()),
        "stress_loss": {r["scenario"]: r["worst"] for r in stress_tbl},
    }


def trading_quality(res: Dict[str, Any], mkt, cfg) -> Dict[str, Any]:
    daily, legs, vins = res["daily"], res["legs"], res["vintages"]
    lots = daily["option_lots_traded"].sum()
    nav0 = cfg["initial_nav"]
    out: Dict[str, Any] = {
        "avg_spread_pts": daily["spread_pts"].sum() / lots if lots else 0.0,
        "avg_slippage_pts": daily["slippage_pts"].sum() / lots if lots else 0.0,
        "avg_spread_cny_per_lot": daily["cost_option_spread"].sum() / lots if lots else 0.0,
        "avg_slippage_cny_per_lot": daily["cost_option_slippage"].sum() / lots if lots else 0.0,
        "spread_status": "actual" if mkt.has_bid_ask else "estimated",
        "avg_daily_turnover": daily["turnover_notional"].mean() / nav0,
        "annual_turnover": daily["turnover_notional"].mean() * 252 / nav0,
        "avg_daily_cost": daily["total_cost"].mean(),
        "avg_live_vintages": daily["vintages_live"].mean(),
        "avg_option_contracts": daily["contracts_live"].mean(),
        "option_lots_traded": float(lots),
        "futures_lots_traded": float(daily["futures_traded"].sum()),
        "hedge_rolls": int(daily["hedge_roll"].sum()),
    }
    if len(vins):
        idx = mkt.date_idx
        closed = vins[vins["closed_on"].notna()]
        hold = [idx[c] - o for c, o in zip(closed["closed_on"], closed["open_i"])]
        out.update({
            "n_vintages": len(vins),
            "avg_holding_days": float(np.mean(hold)) if hold else np.nan,
            "avg_entry_dte": float(vins["entry_dte"].mean()),
            "avg_exit_dte": float(legs["exit_dte"].mean()) if len(legs) else np.nan,
            "vintage_win_rate": float((closed["net_pnl"] > 0).mean()) if len(closed) else np.nan,
            "avg_risk_scale": float(vins["risk_scale"].mean()),
            "avg_entry_moment_exposure": float(vins["moment_exposure"].mean()),
        })
        if mkt.has_liquidity and len(legs):
            ab = legs["lots"].abs()
            oi_u = ab / legs["entry_oi"].where(legs["entry_oi"] > 0)
            vol_u = ab / legs["entry_avg_volume"].where(legs["entry_avg_volume"] > 0)
            out["avg_oi_usage"] = float(oi_u.mean())
            out["avg_volume_usage"] = float(vol_u.mean())
            out["max_volume_usage"] = float(vol_u.max())
    return out


def regime_flags(mkt, ref: pd.DataFrame) -> pd.DataFrame:
    """Causal regime labels for day t.

    Persistent states (bull/bear, vol and skew levels, vol expansion) use data
    through t-1, so they describe the environment entering day t. Large moves
    describe day t itself against the volatility known at t-1.
    """
    spot = mkt.spot_history
    lr = np.log(spot).diff()
    trend = np.log(spot / spot.shift(60)).shift(1)
    rv = lr.rolling(20, min_periods=10).std() * math.sqrt(252)
    rv_prev = rv.shift(1)
    rv_med = rv.rolling(252, min_periods=60).median().shift(1)
    rv_chg = (rv / rv.shift(10) - 1).shift(1)
    sd = lr.rolling(60, min_periods=20).std().shift(1)
    z = lr / sd

    def al(s):
        return s.reindex(ref.index)

    trend, rv_prev, rv_med, rv_chg, z = (al(s) for s in (trend, rv_prev, rv_med, rv_chg, z))
    # High skew means a more expensive put wing relative to calls: lower risk reversal.
    skew = -ref["risk_reversal"].ffill().shift(1)
    skew_hi = skew.rolling(252, min_periods=40).quantile(2 / 3)
    skew_lo = skew.rolling(252, min_periods=40).quantile(1 / 3)
    return pd.DataFrame({
        "bull": trend > 0.03,
        "bear": trend < -0.03,
        "high_vol": rv_prev > rv_med * 1.1,
        "low_vol": rv_prev < rv_med * 0.9,
        "high_skew": skew > skew_hi,
        "low_skew": skew < skew_lo,
        "large_down_move": z < -2.0,
        "large_up_move": z > 2.0,
        "vol_expansion": rv_chg > 0.2,
        "vol_contraction": rv_chg < -0.2,
    }, index=ref.index)


def regime_table(daily: pd.DataFrame, flags: pd.DataFrame, nav0: float) -> List[Dict[str, Any]]:
    f = flags.reindex(daily["date"].tolist()).fillna(False).to_numpy(bool)
    r = daily["ret"].to_numpy(float)
    p = daily["net_pnl"].to_numpy(float)
    out = []
    for j, name in enumerate(REGIMES):
        m = f[:, j]
        n = int(m.sum())
        rr, pp = r[m], p[m]
        vol = rr.std(ddof=1) * math.sqrt(252) if n > 1 else np.nan
        out.append({
            "regime": name, "days": n, "total_pnl": float(pp.sum()),
            "avg_daily_pnl": float(pp.mean()) if n else np.nan,
            "annualized_return": float(rr.mean() * 252) if n else np.nan, "annualized_vol": vol,
            "sharpe": rr.mean() * 252 / vol if n > 1 and vol > 0 else np.nan,
            "worst_day_pnl": float(pp.min()) if n else np.nan,
            "win_rate": float((pp > 0).mean()) if n else np.nan,
        })
    return out


def attribution_summary(res: Dict[str, Any]) -> Dict[str, Any]:
    daily = res["daily"]
    opt = float(daily["option_mtm"].sum())
    fut = float(daily["futures_mtm"].sum())
    fees = float(daily["fees"].sum())
    spr = float(daily["spread_slippage"].sum())
    net = float(daily["net_pnl"].sum())
    parts = {k[5:]: float(daily[k].sum()) for k in ATTR_KEYS}
    legs = res["legs"]
    diag = res["diagnostics"]
    est = diag["estimated_attribution_leg_days"]
    resid_share = abs(parts["residual"]) / max(sum(abs(v) for k, v in parts.items() if k != "residual"), 1e-9)

    def status(k: str) -> str:
        if k in ("vega", "skew", "surface") and est > 0:
            return "estimated"
        if k == "expiry" and parts[k] != 0:
            return "estimated"
        return "ok"

    items = [{"name": k, "pnl": v, "status": status(k)} for k, v in parts.items()]
    by_bucket = []
    by_contract = []
    if len(legs):
        g = legs.groupby("bucket")[["option_mtm", "total_cost", "net_pnl"]].sum()
        by_bucket = records(g.reset_index())
        c = legs.groupby("contract").agg(option_mtm=("option_mtm", "sum"), total_cost=("total_cost", "sum"),
                                         net_pnl=("net_pnl", "sum"), vintages=("vintage_id", "nunique"))
        c = c.reindex(c["net_pnl"].abs().sort_values(ascending=False).index).head(50)
        by_contract = records(c.reset_index())
    leg_mtm = float(legs["option_mtm"].sum()) if len(legs) else 0.0
    leg_cost = float(legs["total_cost"].sum()) if len(legs) else 0.0
    opt_cost = float(sum(daily[k].sum() for k in execution.COST_KEYS[:4]))
    return {
        "accounting": {
            "option_mtm": opt, "futures_mtm": fut, "fees": fees, "spread_slippage": spr, "total_pnl": net,
            "check_error": net - (opt + fut - fees - spr),
            "leg_mtm_error": opt - leg_mtm, "leg_cost_error": opt_cost - leg_cost,
        },
        "option_components": items,
        "component_check_error": opt - sum(parts.values()),
        "residual_share": resid_share,
        "costs": {k[5:]: float(daily[k].sum()) for k in execution.COST_KEYS},
        "memo_costs": {"exit_trades_total": float(daily["exit_trade_cost"].sum()),
                       "roll_trades_total": float(daily["roll_trade_cost"].sum())},
        "estimated_leg_days": est,
        "stale_mark_leg_days": diag["stale_mark_leg_days"],
        "basis": {"status": "unavailable", "note": "期权与期货的基差分别包含在各自的 MTM 中，未单独拆分。"},
        "by_bucket": by_bucket,
        "top_contracts": by_contract,
    }


def selection_summary(log: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not log:
        return {"counts": {}, "by_bucket": [], "avg_error": None, "issues": []}
    df = pd.DataFrame.from_records(log)
    counts = df["status"].value_counts().to_dict()
    by = df.groupby(["bucket", "status"]).size().rename("count").reset_index()
    if "error" in df:
        err = df.groupby("bucket")["error"].mean()
    else:
        err = pd.Series(dtype=float)
    issues = df[df["status"] != "matched"]
    return {
        "counts": counts,
        "reasons": df["reason"].value_counts().to_dict(),
        "by_bucket": records(by),
        "avg_error": {k: float(v) for k, v in err.items()},
        "merged": int(df["merged"].fillna(False).astype(bool).sum()) if "merged" in df else 0,
        "issues": records(issues.tail(300)),
    }


def risk_summary(log: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not log:
        return {"counts": {}, "events": []}
    df = pd.DataFrame.from_records(log)
    key = df["event"].astype(str)
    if "limit" in df:
        key = key + np.where(df["limit"].notna(), ":" + df["limit"].astype(str), "")
    return {"counts": key.value_counts().to_dict(), "events": records(df.tail(300))}


DAILY_OUT = (
    "date", "spot", "nav", "ret", "option_mtm", "futures_mtm", "fees", "spread_slippage", "total_cost", "net_pnl",
    "cum_pnl", "cum_cost", "cum_option_mtm", "cum_futures_mtm", *execution.COST_KEYS, *ATTR_KEYS,
    "vintages_open", "vintages_exit", "vintages_live", "legs_live", "contracts_live", "option_lots_net",
    "delta", "gamma", "vega", "gross_vega", "theta", "put_wing_vega", "call_wing_vega", "atm_vega",
    "put_tail_notional", "call_tail_notional", "gross_notional", "net_notional", "short_put_notional",
    "premium_value", "option_dollar_delta", "futures_dollar_delta", "net_dollar_delta",
    "hedge_contract", "hedge_target", "hedge_qty", "hedge_price", "futures_traded", "hedge_roll",
    "gross_exposure", "net_exposure", "stress_loss", "max_utilisation", "turnover_notional", "open_paused",
)


def portfolio_block(res, mkt, cfg) -> Dict[str, Any]:
    daily = res["daily"]
    nav0 = cfg["initial_nav"]
    rm = risk_metrics(daily, res["stress"], nav0)
    return {
        "performance": performance(daily, nav0),
        "risk": rm,
        "exposure": exposure_summary(daily, rm["stress"]),
        "trading": trading_quality(res, mkt, cfg),
        "attribution": attribution_summary(res),
    }


def summarise(cfg, mkt, actual, theo: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    spec = construction.get_spec(cfg["strategy_id"])
    daily = actual["daily"]
    d0, d1 = mkt.date_idx[daily["date"].iloc[0]], mkt.date_idx[daily["date"].iloc[-1]]
    ref = moments.reference_series(mkt, cfg["lifecycle"]["min_dte"], construction.strip_screen(cfg))
    flags = regime_flags(mkt, ref)
    ref_w = ref.iloc[d0:d1 + 1].copy()
    ref_w.insert(0, "date", ref_w.index)

    vins = actual["vintages"]
    nav0 = cfg["initial_nav"]
    block = portfolio_block(actual, mkt, cfg)
    method = cfg["construction"]["weight_method"]
    if len(vins):
        # Live moment exposure: sum of the entry exposures of open vintages.
        arr = np.zeros(len(daily) + 1)
        for o, c, e in zip(vins["open_i"], vins["closed_on"], vins["moment_exposure"]):
            ci = mkt.date_idx[c] if isinstance(c, str) else d1 + 1
            arr[o - d0] += e
            arr[ci - d0] -= e
        moment_live = np.cumsum(arr[:-1])
    else:
        moment_live = np.zeros(len(daily))
    out_daily = daily[list(DAILY_OUT)].copy()
    out_daily["moment_exposure"] = moment_live

    theo_block = None
    if theo is not None:
        td = theo["daily"]
        corr = np.corrcoef(td["net_pnl"], daily["net_pnl"])[0, 1] if td["net_pnl"].std() > 0 and daily["net_pnl"].std() > 0 else np.nan
        theo_block = {
            **portfolio_block(theo, mkt, cfg),
            "corr_with_actual": corr,
            "daily": columns(td[["date", "nav", "net_pnl", "cum_pnl", "option_mtm", "futures_mtm", "total_cost",
                                 "vega", "gross_vega", "gross_notional", "put_wing_vega", "call_wing_vega"]]),
            "risk_applied": bool(cfg["output"]["theoretical_apply_risk"]),
        }

    screen = {k: v for k, v in actual["filter_stats"].items()}
    swap_col = "skew_swap" if spec.order == 3 else "kurt_swap"
    direction = 1.0 if cfg["direction"] == "long" else -1.0
    ref_w["theoretical_swap_pnl"] = (direction * ref_w[swap_col]).fillna(0.0).cumsum()

    summary = {
        "strategy_id": spec.strategy_id,
        "strategy_name": spec.name,
        "universe": cfg["universe"],
        "product": mkt.product,
        "direction": cfg["direction"],
        "config": cfg,
        "execution": execution.execution_note(cfg, mkt.has_bid_ask),
        "replication_note": REPLICATION_NOTE,
        "multipliers": {"option": mkt.m_opt, "futures": mkt.m_fut},
        **block,
        "daily": columns(out_daily),
        "regimes": regime_table(daily, flags, nav0),
        "reference": columns(ref_w.reset_index(drop=True)),
        "theoretical": theo_block,
        "weights": {
            "method": method,
            "definition": WEIGHT_DEFINITIONS[method],
            "order": spec.order,
            "kernel": "w3 = 3(2x - x²)/K²" if spec.order == 3 else "w4 = 4(3x² - x³)/K²",
            "snapshots": actual["weights"],
            "selection": selection_summary(actual["selection_log"]),
        },
        "risk_events": risk_summary(actual["risk_log"]),
        "risk_limits_cny": risk.limits_cny(cfg["risk"], nav0),
        "stress_series": columns(actual["stress"]),
        "stress_scenarios": risk.scenarios(cfg["stress"]),
        "data_quality": {
            **mkt.quality_summary(int(mkt.day_lo[d0]), int(mkt.day_hi[d1])),
            "filter_counts_full_sample": screen,
            "liquidity_available": mkt.has_liquidity,
            "bid_ask_available": mkt.has_bid_ask,
            "estimated_calendar_vintages": int(vins["exit_estimated_calendar"].sum()) if len(vins) else 0,
            "forward_proxy_vintages": int(vins["forward_proxy"].sum()) if len(vins) else 0,
            **actual["diagnostics"],
        },
    }
    out = clean(summary)
    out["config"] = cfg
    # Fractional futures lots need full precision to rebuild their exposure.
    for k in ("hedge_qty", "hedge_target", "hedge_price", "futures_traded"):
        out["daily"][k] = [float(v) if math.isfinite(v) else None for v in out_daily[k].astype(float)]
    return out
