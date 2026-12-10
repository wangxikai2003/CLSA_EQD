"""Public runner for 腾波慧盈 QIS."""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from engine.autocall_snowball.metrics_util import downsample_nav, pack_metrics, yearly_metrics
from engine.tengbo_huiying.market import load_puts, load_sleeve, source_key
from engine.tengbo_huiying.portfolio import combine_product, pack_cohort_summary
from engine.tengbo_huiying.presets import (
    FAMILY,
    STRATEGY_ID,
    STRATEGY_NAME,
    VARIANTS,
    merge_params,
    variant_legs,
    variant_option,
)
from engine.tengbo_huiying.sleeves import simulate_futures_sleeve, simulate_put_overlay


def _json_safe(obj: Any) -> Any:
    try:
        import numpy as np
    except Exception:  # pragma: no cover
        np = None  # type: ignore
    if obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, bool):
        return bool(obj)
    if np is not None:
        if isinstance(obj, np.generic):
            if isinstance(obj, np.bool_):
                return bool(obj)
            if isinstance(obj, np.integer):
                return int(obj)
            if isinstance(obj, np.floating):
                v = float(obj)
                if v != v or v in (float("inf"), float("-inf")):
                    return None
                return v
            return obj.item()
        if isinstance(obj, np.ndarray):
            return [_json_safe(x) for x in obj.tolist()]
    if isinstance(obj, (int, float)):
        if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
            return None
        return obj
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return str(obj)


def cache_sig(params: Dict[str, Any]) -> str:
    raw = json.dumps(params, sort_keys=True, default=str)
    return "tb_" + hashlib.sha1(raw.encode()).hexdigest()[:24]


def _run_one_cohort(
    markets: Dict[str, Any],
    opt_mkt: Optional[Any],
    use_date: str,
    p: Dict[str, Any],
) -> pd.DataFrame:
    sleeves = {}
    for key, sm in markets.items():
        sleeves[key] = simulate_futures_sleeve(
            sm,
            use_date=use_date,
            mmf_rate=float(p["mmf_rate"]),
            early_entry_bar=float(p["early_entry_bar"]),
            ma_days=int(p["ma_days"]),
            tenure_days=int(p["tenure_days"]),
            begin_cash=float(p["begin_cash"]),
        )
    option_path = None
    if p.get("enable_option") and opt_mkt is not None:
        fut_leg = str(opt_mkt.fut_leg)
        if fut_leg not in sleeves:
            fut_leg = next(iter(sleeves))
        option_path = simulate_put_overlay(
            opt_mkt,
            sleeves[fut_leg],
            use_date=use_date,
            ma=int(p["opt_ma"]),
            higher_days=int(p["opt_higher_days"]),
            otm=float(p["opt_otm"]),
            loss_bar=float(p["opt_loss_bar"]),
            exit_dte=int(p["opt_exit_dte"]),
            min_dte=int(p["opt_min_dte"]),
            time_rank=int(p["opt_time_rank"]),
            begin_cash=float(p["begin_cash"]),
        )
    return combine_product(
        sleeves,
        option_path,
        use_date=use_date,
        begin_cash=float(p["begin_cash"]),
        fee_pa=float(p["fee_pa"]),
        mmf_rate=float(p["mmf_rate"]),
        take_profit_pa=float(p["take_profit_pa"]),
        enable_take_profit=bool(p["enable_take_profit"]),
        tenure_days=int(p["tenure_days"]),
    )


def _load_markets(p: Dict[str, Any]):
    legs = variant_legs(str(p["variant"]))
    start = p.get("start")
    end = p.get("end")
    markets = {}
    for leg in legs:
        markets[leg["key"]] = load_sleeve(
            key=leg["key"],
            spot_code=leg["spot_code"],
            opt_product=leg["opt_product"],
            fut_root=leg["fut_root"],
            multiplier=leg["multiplier"],
            margin=leg["margin"],
            jc_ratio=leg["jc_ratio"],
            roll_early_days=int(p["roll_early_days"]),
            start=start,
            end=end,
        )
    opt_mkt = None
    if p.get("enable_option"):
        oc = variant_option(str(p["variant"]))
        try:
            opt_mkt = load_puts(
                opt_product=oc["opt_product"],
                spot_code=oc["spot_code"],
                multiplier=oc["multiplier"],
                fut_leg=oc["fut_leg"],
                start=start,
                end=end,
            )
        except Exception:
            opt_mkt = None
    return markets, opt_mkt


def _common_dates(markets: Dict[str, Any]) -> List[str]:
    sets = []
    for sm in markets.values():
        sets.append(set(sm.ladder["date"].astype(str).tolist()))
    common = sorted(set.intersection(*sets)) if sets else []
    return common


def run_tengbo_huiying(params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    p = merge_params(params)
    markets, opt_mkt = _load_markets(p)
    dates = _common_dates(markets)
    if not dates:
        raise ValueError("no overlapping futures dates for sleeves")

    start = p.get("start") or dates[0]
    end = p.get("end") or dates[-1]
    dates = [d for d in dates if start <= d <= end]
    if not dates:
        raise ValueError("empty date range")

    begin_cash = float(p["begin_cash"])
    mode = p["mode"]

    if mode == "cohort":
        use_date = start
        path = _run_one_cohort(markets, opt_mkt, use_date, p)
        summaries = [pack_cohort_summary(path, begin_cash)]
        nav = path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["nav"].astype(float)
        nav = nav / float(nav.iloc[0])
        ret = nav.pct_change().fillna(0.0)
        attribution = {
            "fut": downsample_nav(path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["fut_cum"] / begin_cash + 1.0),
            "opt": downsample_nav(path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["opt_cum"] / begin_cash + 1.0),
            "mmf": downsample_nav(path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["mmf_cum"] / begin_cash + 1.0),
            "fee": downsample_nav(1.0 + path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["fee_cum"] / begin_cash),
            "index": downsample_nav(1.0 + path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["idx_cum_ret"]),
        }
        tp_rate = 1.0 if bool(path["take_profit"].iloc[-1]) else 0.0
    else:
        step = max(int(p["book_launch_step"]), 1)
        max_c = max(int(p["book_max_cohorts"]), 1)
        launches = dates[::step][:max_c]
        if not launches:
            launches = [dates[0]]
        cohort_navs: Dict[str, pd.Series] = {}
        cohort_paths: Dict[str, pd.DataFrame] = {}
        summaries = []
        for launch in launches:
            try:
                path = _run_one_cohort(markets, opt_mkt, launch, p)
            except Exception:
                continue
            summaries.append(pack_cohort_summary(path, begin_cash))
            s = path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["nav"].astype(float)
            s = s / float(s.iloc[0])
            cohort_navs[launch] = s
            cohort_paths[launch] = path
        if not cohort_navs:
            raise RuntimeError("all cohorts failed")

        mat = pd.DataFrame(cohort_navs).reindex(dates).ffill()
        for col in mat.columns:
            mat.loc[mat.index < col, col] = np.nan
        live = mat.mean(axis=1, skipna=True).ffill().bfill()
        nav = live / float(live.iloc[0])
        ret = nav.pct_change().fillna(0.0)
        last_launch = sorted(cohort_paths.keys())[-1]
        path = cohort_paths[last_launch]
        attribution = {
            "fut": downsample_nav(path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["fut_cum"] / begin_cash + 1.0),
            "opt": downsample_nav(path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["opt_cum"] / begin_cash + 1.0),
            "mmf": downsample_nav(path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["mmf_cum"] / begin_cash + 1.0),
            "fee": downsample_nav(1.0 + path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["fee_cum"] / begin_cash),
            "index": downsample_nav(1.0 + path.set_index(path["date"].dt.strftime("%Y-%m-%d"))["idx_cum_ret"]),
        }
        tp_rate = float(np.mean([1.0 if s.get("take_profit") else 0.0 for s in summaries])) if summaries else 0.0

    variant = VARIANTS[str(p["variant"])]
    legs_meta = [
        {
            "id": leg["key"],
            "weight": float(sum(leg["jc_ratio"])),
            "product": leg["fut_root"],
            "tenor": "next_month",
        }
        for leg in variant_legs(str(p["variant"]))
    ]
    if p.get("enable_option"):
        legs_meta.append(
            {
                "id": "mo_put",
                "weight": 0.0,
                "product": "MO",
                "tenor": "otm_put",
            }
        )

    payload = {
        "strategy_id": STRATEGY_ID,
        "strategy_name": f"{STRATEGY_NAME} ({variant['label']})",
        "description": (
            "分批建仓 IF+IM 次月合约多头 + MO 虚值认沽动量叠加；"
            "闲置资金货基、管理费与年化止盈（notebook 腾波慧盈复现）"
        ),
        "legs": legs_meta,
        "params": {**p, "label": variant["label"], "family": FAMILY},
        "nav": downsample_nav(nav),
        "nav_daily": [{"d": str(d), "nav": round(float(v), 8)} for d, v in nav.items()],
        "metrics": pack_metrics(nav, ret),
        "yearly_metrics": yearly_metrics(nav, ret),
        "summary": {
            "start": str(nav.index[0]),
            "end": str(nav.index[-1]),
            "n_days": int(len(nav)),
            "final_nav": round(float(nav.iloc[-1]) * begin_cash, 2),
            "final_nav_multiple": round(float(nav.iloc[-1]), 6),
            "total_cost": round(begin_cash * float(p["fee_pa"]), 2),
            "n_cohorts": int(len(summaries)),
            "take_profit_rate": round(tp_rate, 4),
        },
        "tengbo": {
            "mode": mode,
            "variant": p["variant"],
            "cohort_summaries": summaries[:80],
            "attribution": attribution,
            "take_profit_rate": round(tp_rate, 4),
            "data_notes": [
                "本地 cffex 无 IC/000905，当前主推 300+1000（IF+IM+MO）",
                "历史深度受 cffex/spot 覆盖约束（约 2019+/2022+）",
                "期权用 option_iv.mid_price 代理收盘价",
            ],
        },
        "_source_key": source_key(),
    }
    return _json_safe(payload)
