"""Research views derived from stored HOM Research experiments.

Nothing here reruns a backtest or rewrites stored results. Field names follow
the QIS conventions (metrics, yearly_metrics, pnl_decomposition, ledger rows,
greeks_series, hom diagnostics) so these views can be integrated later.
"""
from __future__ import annotations

import json
import math
import threading
from collections import OrderedDict
from datetime import timedelta
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from engine.hom_research import construction, execution, experiments, moments, risk
from engine.hom_research.analytics import REGIMES, clean, records, regime_flags
from engine.hom_research.attribution import ATTR_KEYS
from engine.hom_research.config import BUCKET_SIDE, build_config
from engine.hom_research.data import load_market

MEDIAN_WINDOW = 252
MEDIAN_MIN_OBS = 20
GREEKS = ("delta", "gamma", "vega", "theta")
_GREEK_SRC = {"delta": "dollar_delta", "gamma": "gamma", "vega": "vega", "theta": "theta"}
# Account-level Greeks as recorded by the engine.
_BOOK_GREEK = {"delta": "net_dollar_delta", "gamma": "gamma", "vega": "vega", "theta": "theta"}


def _snap(x):
    """Floating-point residue of an exactly offset book, in CNY."""
    a = np.asarray(x, dtype=float)
    return np.where(np.abs(a) < 1e-5, 0.0, a)

_CACHE: "OrderedDict[tuple, Any]" = OrderedDict()
_LOCK = threading.Lock()
_BUILD = threading.RLock()


def _cached(key: tuple, fn):
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    with _BUILD:
        with _LOCK:
            if key in _CACHE:
                return _CACHE[key]
        val = fn()
        with _LOCK:
            _CACHE[key] = val
            while len(_CACHE) > (4 if experiments.cloud_store.enabled() else 12):
                _CACHE.popitem(last=False)
        return val


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def _r(a, nd: int = 4) -> List[Optional[float]]:
    arr = np.round(np.asarray(a, dtype=float), nd)
    return [float(v) if math.isfinite(v) else None for v in arr.tolist()]


def _summary(exp_id: str) -> Dict[str, Any]:
    s = experiments.get_summary(exp_id)
    if s is None:
        raise KeyError(exp_id)
    return s


def _cfg(s: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return build_config(s["strategy_id"], s["config"])
    except (ValueError, KeyError, TypeError):
        return s["config"]


def _col(cols: Dict[str, list], key: str, n: Optional[int] = None) -> np.ndarray:
    v = cols.get(key)
    if v is None:
        return np.zeros(n if n is not None else len(cols.get("date") or []))
    return np.array([np.nan if x is None else x for x in v], dtype=float)


# ---------------------------------------------------------------- metrics
def window_metrics(dates: List[str], ret: np.ndarray, pnl: np.ndarray) -> Dict[str, Any]:
    """QIS-shaped metrics using the HOM Research performance formulas."""
    n = len(ret)
    out: Dict[str, Any] = {"n_days": n, "start": dates[0] if n else None, "end": dates[-1] if n else None}
    if n == 0:
        return {**out, **{k: None for k in ("total_return", "ann_return", "ann_vol", "sharpe", "sortino", "mdd",
                                              "mdd_vol", "calmar", "win_rate", "pct_positive_months",
                                              "best_month", "worst_month", "pnl")}}
    nav = np.cumprod(1.0 + ret)
    total = float(nav[-1] - 1.0)
    ann = float(nav[-1] ** (252.0 / n) - 1.0) if nav[-1] > 0 else -1.0
    vol = float(ret.std(ddof=1) * math.sqrt(252)) if n > 1 else np.nan
    down = float(np.sqrt(np.mean(np.minimum(ret, 0.0) ** 2)) * math.sqrt(252))
    mean = float(ret.mean() * 252)
    peak = np.maximum.accumulate(np.concatenate([[1.0], nav]))[1:]
    mdd = float((nav / peak - 1.0).min())
    idx = pd.to_datetime(dates)
    s = pd.Series(ret, index=idx)
    monthly = (1 + s).groupby(s.index.to_period("M")).prod() - 1
    active = (pnl != 0).sum()
    out.update({
        "total_return": total, "ann_return": ann, "ann_vol": vol,
        "sharpe": mean / vol if vol > 0 else np.nan,
        "sortino": mean / down if down > 0 else np.nan,
        "mdd": mdd, "mdd_vol": abs(mdd) / vol if vol > 0 else np.nan,
        "calmar": ann / abs(mdd) if mdd < 0 else np.nan,
        "win_rate": float((pnl > 0).sum() / active) if active else np.nan,
        "pct_positive_months": float((monthly > 0).mean() * 100.0),
        "best_month": float(monthly.max()), "worst_month": float(monthly.min()),
        "pnl": float(pnl.sum()),
    })
    return out


def pack_metrics(dates: List[str], ret: np.ndarray, pnl: np.ndarray) -> Dict[str, Any]:
    end = pd.Timestamp(dates[-1])
    metrics = {}
    for name, yrs in (("1y", 1), ("3y", 3), ("5y", 5), ("max", None)):
        i0 = 0
        if yrs:
            start = str((end - timedelta(days=int(yrs * 365.25))).date())
            i0 = int(np.searchsorted(np.asarray(dates), start))
        m = window_metrics(dates[i0:], ret[i0:], pnl[i0:])
        m["full_window"] = True if not yrs else dates[0] <= str((end - timedelta(days=int(yrs * 365.25) - 10)).date())
        metrics[name] = m
    years = np.array([d[:4] for d in dates])
    yearly = []
    for y in sorted(set(years.tolist())):
        k = years == y
        m = window_metrics([d for d in dates if d[:4] == y], ret[k], pnl[k])
        m["year"] = int(y)
        yearly.append(m)
    return {"metrics": metrics, "yearly_metrics": yearly}


def _returns_from_nav(nav: np.ndarray, nav0: float) -> np.ndarray:
    prev = np.concatenate([[nav0], nav[:-1]])
    return nav / prev - 1.0


def _ols(x: np.ndarray, y: np.ndarray) -> Dict[str, Any]:
    m = np.isfinite(x) & np.isfinite(y)
    x, y = x[m], y[m]
    if len(x) < 2 or x.var() <= 1e-16 or y.var() <= 1e-16:
        return {"alpha": None, "beta": None, "r2": None, "n": int(len(x))}
    beta, alpha = np.polyfit(x, y, 1)
    res = y - (alpha + beta * x)
    return {"alpha": float(alpha), "beta": float(beta),
            "r2": float(1.0 - (res ** 2).sum() / ((y - y.mean()) ** 2).sum()), "n": int(len(x))}


def past_median(values: np.ndarray, window: int = MEDIAN_WINDOW, min_obs: int = MEDIAN_MIN_OBS) -> np.ndarray:
    """Median of up to ``window`` prior finite observations, excluding the current day."""
    s = pd.Series(np.asarray(values, dtype=float))
    fin = s.dropna()
    med = fin.rolling(window, min_periods=min_obs).median()
    # Value known after each finite observation; shift so day t only sees earlier days.
    after = med.reindex(s.index).ffill()
    return after.shift(1).to_numpy()


def past_percentile(values: np.ndarray, window: int = MEDIAN_WINDOW, min_obs: int = MEDIAN_MIN_OBS) -> np.ndarray:
    v = np.asarray(values, dtype=float)
    out = np.full(len(v), np.nan)
    hist: List[float] = []
    for i, x in enumerate(v.tolist()):
        if math.isfinite(x):
            h = np.asarray(hist[-window:])
            if len(h) >= min_obs:
                out[i] = float((h < x).mean())
            hist.append(x)
    return out


# ---------------------------------------------------------------- book
class _Book:
    """Per-leg daily ledger assembled from the stored legs and positions."""

    def __init__(self, exp_id: str, s: Dict[str, Any]):
        self.id, self.s = exp_id, s
        self.cfg = _cfg(s)
        d = s["daily"]
        self.dates: List[str] = list(d["date"])
        self.pos_i = {x: i for i, x in enumerate(self.dates)}
        with experiments.connect(exp_id) as c:
            legs = pd.read_sql_query("SELECT * FROM legs WHERE exp_id=? ORDER BY leg", c, params=(exp_id,))
            pos = pd.read_sql_query(
                "SELECT date, leg, mark, iv, F, days, raw_delta, dollar_delta, gamma, vega, theta,"
                " market_value, unrealized_pnl, daily_pnl FROM positions WHERE exp_id=?", c, params=(exp_id,))
            vins = c.execute("SELECT payload FROM vintages WHERE exp_id=? ORDER BY open_date", (exp_id,)).fetchall()
        self.legs = legs
        self.vintages = pd.DataFrame.from_records([json.loads(r[0]) for r in vins])
        self.has_positions = len(pos) > 0
        self.notices: List[str] = []
        if len(legs) and not self.has_positions:
            self.notices.append("该实验未记录逐日持仓（output.record_positions=false），单日台账、分边 MTM、分组 Greeks 和保证金不可用。重新运行并开启逐日持仓记录后可查看。")
        self._trades()
        if self.has_positions:
            meta = legs.set_index("leg")
            L = meta.loc[pos["leg"].to_numpy()]
            for k in ("contract", "cp", "strike", "expiry", "bucket", "vintage_id", "lots", "multiplier",
                      "open_date", "exit_date_actual", "entry_price", "exit_price", "exit_reason",
                      "entry_cost", "exit_cost", "entry_spread", "exit_spread"):
                pos[k] = L[k].to_numpy()
            pos["i"] = pos["date"].map(self.pos_i)
            pos = pos[pos["i"].notna()].copy()
            pos["i"] = pos["i"].astype(int)
            opened = pos["date"] == pos["open_date"]
            closed = pos["date"] == pos["exit_date_actual"]
            pos["prev_pos"] = np.where(opened, 0.0, pos["lots"])
            pos["curr_pos"] = np.where(closed, 0.0, pos["lots"])
            pos["trade_qty"] = pos["curr_pos"] - pos["prev_pos"]
            nm = pos["lots"] * pos["multiplier"]
            pos["prev_close"] = np.where(opened, pos["mark"], pos["mark"] - pos["daily_pnl"].fillna(0.0) / nm)
            cost = np.where(opened, pos["entry_cost"], 0.0) + np.where(closed, pos["exit_cost"], 0.0)
            spr = np.where(opened, pos["entry_spread"], 0.0) + np.where(closed, pos["exit_spread"], 0.0)
            pos["holding_pnl"] = pos["daily_pnl"].fillna(0.0)
            pos["trading_pnl"] = -spr
            pos["fee"] = cost - spr
            pos["total_pnl"] = pos["holding_pnl"] - cost
            pos["traded"] = opened | closed
            pos["fill"] = np.where(opened, pos["entry_price"], np.where(closed, pos["exit_price"], np.nan))
            eod = pos["curr_pos"] != 0
            for g, src in _GREEK_SRC.items():
                pos[f"eod_{g}"] = np.where(eod, pos[src].fillna(0.0), 0.0)
        self.pos = pos

    def _trades(self) -> None:
        L = self.legs
        if not len(L):
            for k in ("entry_cost", "exit_cost", "entry_spread", "exit_spread"):
                L[k] = []
            return
        c = self.cfg["costs"]
        lots = L["lots"].astype(float)
        m = L["multiplier"].astype(float)
        entry_spread = ((L["entry_price"] - L["entry_mark"]) * lots * m).fillna(0.0)
        entry_fee = lots.abs() * float(c["option_fee_per_lot"]) * execution._fee_scale(self.cfg)
        total = L["total_cost"].fillna(0.0).astype(float)
        closed = L["exit_date_actual"].notna()
        entry_cost = np.where(closed, entry_spread + entry_fee, total)
        exit_spread = ((L["exit_price"] - L["exit_mark"]) * -lots * m).fillna(0.0).where(closed, 0.0)
        L["entry_spread"] = entry_spread
        L["entry_cost"] = entry_cost
        L["exit_spread"] = exit_spread
        L["exit_cost"] = (total - L["entry_cost"]).where(closed, 0.0)

    def futures(self) -> pd.DataFrame:
        d = self.s["daily"]
        mf = float(self.s["multipliers"]["futures"])
        codes = [x or None for x in d.get("hedge_contract") or [None] * len(self.dates)]
        qty = np.nan_to_num(_col(d, "hedge_qty"))
        px = _col(d, "hedge_price")
        fdd = _col(d, "futures_dollar_delta")
        has_fdd = "futures_dollar_delta" in d
        if has_fdd:
            # Older experiments stored fractional futures lots to four decimals.
            with np.errstate(invalid="ignore", divide="ignore"):
                full = fdd / (mf * px)
            gap = np.abs(full - qty)
            # futures_dollar_delta and hedge_price also carry 1e-4 precision.
            noise = 1e-4 / np.where(px > 0, mf * px, np.nan) + np.abs(qty) * 1e-4 / np.where(px > 0, px, np.nan)
            fix = (qty != 0) & np.isfinite(full) & (gap <= 5.1e-5) & (gap > noise)
            qty = np.where(fix, full, qty)
        mtm = np.nan_to_num(_col(d, "futures_mtm"))
        slip = np.nan_to_num(_col(d, "cost_futures_slippage"))
        fee = np.nan_to_num(_col(d, "cost_futures_fee")) + np.nan_to_num(_col(d, "cost_roll"))
        roll = [bool(x) for x in d.get("hedge_roll") or [False] * len(self.dates)]
        rows = []
        prev_code, prev_q, prev_px = None, 0.0, np.nan
        for i, date in enumerate(self.dates):
            code = codes[i]
            today: List[Dict[str, Any]] = []
            if prev_code and prev_q and prev_code != code:
                close = prev_px + mtm[i] / (mf * prev_q)
                today.append(dict(ticker=prev_code, prev_pos=prev_q, curr_pos=0.0, prev_close=prev_px,
                                  close_price=close, holding_pnl=mtm[i]))
            same = prev_code is not None and prev_code == code
            if code and (qty[i] or (same and prev_q)):
                pq = prev_q if same else 0.0
                today.append(dict(ticker=code, prev_pos=pq, curr_pos=qty[i],
                                  prev_close=prev_px if same else px[i], close_price=px[i],
                                  holding_pnl=mtm[i] if pq else 0.0))
            tq = sum(abs(r["curr_pos"] - r["prev_pos"]) for r in today)
            for r in today:
                q = r["curr_pos"] - r["prev_pos"]
                share = abs(q) / tq if tq else 0.0
                r.update(trade_date=date, i=i, asset_type="FUTURE", leg_role="HEDGE_FUT", bucket="futures",
                         multiplier=mf, trade_qty=q, avg_trade_price=r["close_price"] if q else np.nan,
                         trading_pnl=-slip[i] * share, fee=fee[i] * share,
                         eod_delta=(float(fdd[i]) if has_fdd and r["curr_pos"] and math.isfinite(fdd[i])
                                    else r["curr_pos"] * mf * r["close_price"] if r["curr_pos"] else 0.0),
                         eod_gamma=0.0, eod_vega=0.0, eod_theta=0.0,
                         forward=r["close_price"], n_trades=int(q != 0),
                         action=("FUTURES_ROLL" if roll[i] else "EOD_DELTA_HEDGE") if q else None)
                r["total_pnl"] = r["holding_pnl"] + r["trading_pnl"] - r["fee"]
                rows.append(r)
            prev_code, prev_q, prev_px = code, qty[i], px[i]
        return pd.DataFrame.from_records(rows)


def _book(exp_id: str) -> _Book:
    return _cached(("book", str(experiments.db_path()), exp_id), lambda: _Book(exp_id, _summary(exp_id)))


def _role(lots: float) -> str:
    return "SHORT_LEG" if lots < 0 else "LONG_LEG"


_EXIT_ACTION = {"scheduled_exit": "CLOSE_ROLL", "expiry_settlement": "EXPIRY_SETTLE",
                "emergency_liquidation": "LIQUIDATION"}


def _margin(rows: pd.DataFrame, date: str, spot: float, nav: float) -> Dict[str, Any]:
    from engine.margin_estimator import estimate_margin

    if not len(rows):
        return {"option_short_margin": 0.0, "futures_margin": 0.0, "total_margin_required": 0.0,
                "margin_to_nav_ratio": 0.0, "margin_note": None}
    f = rows[["ticker", "asset_type", "curr_pos", "close_price", "multiplier", "strike", "cp", "spot"]].copy()
    f["trade_date"] = date
    m = estimate_margin(f, spot=pd.Series({date: spot}), nav=pd.Series({date: nav}))
    out = m.iloc[0].to_dict()
    out.pop("trade_date", None)
    return out


def _day_rows(b: _Book, i: int, fut: pd.DataFrame) -> pd.DataFrame:
    date = b.dates[i]
    spot = float(_col(b.s["daily"], "spot")[i])
    rows = []
    if b.has_positions:
        P = b.pos[b.pos["i"] == i]
        for tk, g in P.groupby("contract", sort=False):
            tr = g[g["traded"]]
            w = tr["trade_qty"].abs()
            prev, curr = float(g["prev_pos"].sum()), float(g["curr_pos"].sum())
            ref_pos = curr if curr else prev
            side = g[np.sign(g["lots"]) == np.sign(ref_pos)] if ref_pos else g
            bucket = side["bucket"].mode().iloc[0] if len(side) else g["bucket"].iloc[0]
            held = g[g["prev_pos"] != 0]
            r0 = g.iloc[0]
            rows.append(dict(
                trade_date=date, ticker=tk, asset_type="OPTION", leg_role=_role(ref_pos or float(g["lots"].iloc[0])),
                bucket=bucket, multiplier=float(r0["multiplier"]),
                prev_close=float((held if len(held) else g)["prev_close"].iloc[0]),
                close_price=float(r0["mark"]), prev_pos=prev, trade_qty=float(g["trade_qty"].sum()),
                gross_trade_qty=float(w.sum()),
                avg_trade_price=float((tr["fill"] * w).sum() / w.sum()) if w.sum() else np.nan,
                curr_pos=curr, holding_pnl=float(g["holding_pnl"].sum()), trading_pnl=float(g["trading_pnl"].sum()),
                fee=float(g["fee"].sum()), total_pnl=float(g["total_pnl"].sum()),
                eod_delta=float(g["eod_delta"].sum()), eod_gamma=float(g["eod_gamma"].sum()),
                eod_vega=float(g["eod_vega"].sum()), eod_theta=float(g["eod_theta"].sum()),
                eod_notional=curr * float(r0["mark"]) * float(r0["multiplier"]),
                eod_hedge_pt_delta=curr * float(r0["raw_delta"]) * float(r0["multiplier"]),
                forward=float(r0["F"]), strike=float(r0["strike"]), cp=r0["cp"], expiry=r0["expiry"],
                iv=r0["iv"], raw_delta=r0["raw_delta"], days=r0["days"],
                vintages=int(g["vintage_id"].nunique()), n_trades=int(len(tr)),
            ))
    if len(fut):
        rows.extend(fut[fut["i"] == i].drop(columns=["i", "action"]).to_dict(orient="records"))
    df = pd.DataFrame.from_records(rows)
    if len(df):
        df["spot"] = spot
        for k in ("strike", "cp", "expiry"):
            if k not in df:
                df[k] = None
        df = df.sort_values(["asset_type", "expiry", "strike", "ticker"], ascending=[False, True, True, True])
    return df


def _blotter(b: _Book, fut: pd.DataFrame, date: Optional[str] = None, ticker: Optional[str] = None) -> List[Dict[str, Any]]:
    L = b.legs
    out: List[Dict[str, Any]] = []
    if len(L):
        if ticker:
            L = L[L["contract"] == ticker]
        op = L if date is None else L[L["open_date"] == date]
        cl = L[L["exit_date_actual"].notna()] if date is None else L[L["exit_date_actual"] == date]
        for r in op.itertuples(index=False):
            out.append(dict(trade_date=r.open_date, ticker=r.contract, asset_type="OPTION", leg_role=_role(r.lots),
                            bucket=r.bucket, action_type="OPEN_NEW_VINTAGE", vintage_id=r.vintage_id,
                            qty=r.lots, mark=r.entry_mark, trade_price=r.entry_price,
                            notional=r.lots * r.entry_price * r.multiplier, cost=r.entry_cost,
                            iv=r.entry_iv, dte=r.entry_dte, estimated=bool(r.entry_estimated)))
        for r in cl.itertuples(index=False):
            out.append(dict(trade_date=r.exit_date_actual, ticker=r.contract, asset_type="OPTION",
                            leg_role=_role(r.lots), bucket=r.bucket,
                            action_type=_EXIT_ACTION.get(r.exit_reason, str(r.exit_reason)),
                            vintage_id=r.vintage_id, qty=-r.lots, mark=r.exit_mark, trade_price=r.exit_price,
                            notional=-r.lots * r.exit_price * r.multiplier, cost=r.exit_cost, dte=r.exit_dte,
                            estimated=False if r.exit_reason == "expiry_settlement" else bool(r.entry_estimated)))
    if len(fut):
        F = fut[fut["n_trades"] > 0]
        if date:
            F = F[F["trade_date"] == date]
        if ticker:
            F = F[F["ticker"] == ticker]
        for r in F.itertuples(index=False):
            out.append(dict(trade_date=r.trade_date, ticker=r.ticker, asset_type="FUTURE", leg_role="HEDGE_FUT",
                            bucket="futures", action_type=r.action, vintage_id=None, qty=r.trade_qty,
                            mark=r.close_price, trade_price=r.close_price,
                            notional=r.trade_qty * r.close_price * r.multiplier, cost=r.fee - r.trading_pnl))
    out.sort(key=lambda x: (x["trade_date"], x["asset_type"] != "OPTION", x["ticker"]))
    return out


_LEDGER_COLS = ("trade_date", "ticker", "asset_type", "leg_role", "bucket", "multiplier", "prev_close",
                "close_price", "prev_pos", "trade_qty", "gross_trade_qty", "avg_trade_price", "curr_pos",
                "holding_pnl", "trading_pnl", "fee", "total_pnl", "eod_notional", "eod_hedge_pt_delta",
                "eod_delta", "eod_gamma", "eod_vega", "eod_theta", "forward", "strike", "cp", "expiry", "spot",
                "iv", "raw_delta", "days", "vintages", "n_trades", "trade_days")


def _fut(b: _Book) -> pd.DataFrame:
    if not hasattr(b, "_fut"):
        b._fut = b.futures()
    return b._fut


def ledger(exp_id: str, trade_date: Optional[str] = None, view: str = "day",
           ticker: Optional[str] = None) -> Dict[str, Any]:
    b = _book(exp_id)
    fut = _fut(b)
    if view not in ("day", "aggregate"):
        raise ValueError("view must be day or aggregate")
    d = b.s["daily"]
    spot, nav = _col(d, "spot"), _col(d, "nav")
    last = len(b.dates) - 1
    if view == "day":
        i = int(np.searchsorted(np.asarray(b.dates), trade_date[:10])) if trade_date else last
        i = min(max(i, 0), last)
        date = b.dates[i]
        df = _day_rows(b, i, fut)
        blot = _blotter(b, fut, date, ticker)
        if ticker and len(df):
            df = df[df["ticker"] == ticker]
        g = {f"eod_{k}": float(df[f"eod_{k}"].sum()) if len(df) else 0.0 for k in GREEKS}
        if not ticker:
            for k, src in _BOOK_GREEK.items():
                v = (d.get(src) or [None] * (last + 1))[i]
                if v is not None:
                    g[f"eod_{k}"] = float(_snap(v))
        summ = {k: float(df[k].sum()) if len(df) else 0.0 for k in ("holding_pnl", "trading_pnl", "fee", "total_pnl")}
        summ.update(g, n_trades=len(blot), **_margin(df, date, float(spot[i]), float(nav[i])))
        summ["nav"] = float(nav[i])
        summ["spot"] = float(spot[i])
        summ["book_net_pnl"] = float(_col(d, "net_pnl")[i])
        return {"id": exp_id, "strategy_id": b.s["strategy_id"], "view": view, "trade_date": date,
                "rows": records(df.reindex(columns=list(_LEDGER_COLS))) if len(df) else [],
                "blotter": clean(blot), "summary": clean(summ), "available": b.has_positions or not len(b.legs),
                "notices": b.notices}

    agg = _aggregate(b, fut)
    if ticker:
        agg = agg[agg["ticker"] == ticker]
    day_end = _day_rows(b, last, fut)
    summ = {k: float(agg[k].sum()) if len(agg) else 0.0 for k in ("holding_pnl", "trading_pnl", "fee", "total_pnl")}
    summ.update({f"eod_{k}": None for k in GREEKS})
    summ.update(n_trades=int(agg["trade_days"].sum()) if len(agg) else 0,
                **_margin(day_end, b.dates[last], float(spot[last]), float(nav[last])))
    summ["book_net_pnl"] = float(_col(d, "net_pnl").sum())
    blot = _blotter(b, fut, None, ticker) if ticker else []
    return {"id": exp_id, "strategy_id": b.s["strategy_id"], "view": view, "trade_date": b.dates[last],
            "rows": records(agg.reindex(columns=list(_LEDGER_COLS))) if len(agg) else [],
            "blotter": clean(blot), "summary": clean(summ), "available": True, "notices": b.notices}


def _aggregate(b: _Book, fut: pd.DataFrame) -> pd.DataFrame:
    parts = []
    L = b.legs
    if len(L):
        spr = L["entry_spread"] + L["exit_spread"]
        holding = L["option_mtm"].fillna(0.0)
        cost = L["total_cost"].fillna(0.0)
        t = pd.DataFrame({
            "ticker": L["contract"], "holding_pnl": holding, "trading_pnl": -spr, "fee": cost - spr,
            "total_pnl": holding - cost, "curr_pos": L["lots"].where(L["exit_date_actual"].isna(), 0.0),
            "lots": L["lots"], "bucket": L["bucket"], "strike": L["strike"], "cp": L["cp"], "expiry": L["expiry"],
            "multiplier": L["multiplier"], "close_price": L["last_mark"], "vintage_id": L["vintage_id"],
        })
        a = t.groupby("ticker").agg(
            holding_pnl=("holding_pnl", "sum"), trading_pnl=("trading_pnl", "sum"), fee=("fee", "sum"),
            total_pnl=("total_pnl", "sum"), curr_pos=("curr_pos", "sum"), lots=("lots", "sum"),
            bucket=("bucket", "first"), strike=("strike", "first"), cp=("cp", "first"), expiry=("expiry", "first"),
            multiplier=("multiplier", "first"), close_price=("close_price", "last"),
            vintages=("vintage_id", "nunique")).reset_index()
        ev = pd.concat([L[["contract", "open_date"]].rename(columns={"open_date": "d"}),
                        L.loc[L["exit_date_actual"].notna(), ["contract", "exit_date_actual"]].rename(
                            columns={"exit_date_actual": "d"})])
        a["trade_days"] = a["ticker"].map(ev.groupby("contract")["d"].nunique()).fillna(0)
        a["asset_type"] = "OPTION"
        a["leg_role"] = [_role(x) for x in a.pop("lots")]
        parts.append(a)
    if len(fut):
        end = fut["trade_date"] == b.dates[-1]
        f = fut.assign(cp_end=fut["curr_pos"].where(end, 0.0))
        a = f.groupby("ticker").agg(
            holding_pnl=("holding_pnl", "sum"), trading_pnl=("trading_pnl", "sum"), fee=("fee", "sum"),
            total_pnl=("total_pnl", "sum"), curr_pos=("cp_end", "sum"), close_price=("close_price", "last"),
            multiplier=("multiplier", "first"), trade_days=("n_trades", "sum")).reset_index()
        a["asset_type"], a["leg_role"], a["bucket"] = "FUTURE", "HEDGE_FUT", "futures"
        parts.append(a)
    if not parts:
        return pd.DataFrame(columns=list(_LEDGER_COLS))
    return pd.concat(parts, ignore_index=True)


def blotter(exp_id: str, offset: int = 0, limit: int = 200, ticker: Optional[str] = None,
            action: Optional[str] = None) -> Dict[str, Any]:
    b = _book(exp_id)
    items = _blotter(b, _fut(b), None, ticker)
    actions: Dict[str, int] = {}
    for x in items:
        actions[x["action_type"]] = actions.get(x["action_type"], 0) + 1
    if action:
        items = [x for x in items if x["action_type"] == action]
    items.reverse()
    return {"total": len(items), "actions": actions, "items": clean(items[offset:offset + limit])}


# ---------------------------------------------------------------- research bundle
def _book_series(b: _Book) -> Dict[str, Any]:
    d = b.s["daily"]
    n = len(b.dates)
    out: Dict[str, Any] = {}
    fut_d = np.nan_to_num(_col(d, "futures_dollar_delta"))
    greeks: Dict[str, Any] = {"d": b.dates}
    P = b.pos if b.has_positions else None

    def agg(mask, col):
        sub = P[mask]
        return np.bincount(sub["i"].to_numpy(), weights=sub[col].to_numpy(float), minlength=n)

    if P is not None:
        is_c = (P["cp"] == "C").to_numpy()
        for g in GREEKS:
            c_, p_ = agg(is_c, f"eod_{g}"), agg(~is_c, f"eod_{g}")
            f_ = fut_d if g == "delta" else np.zeros(n)
            greeks[f"call_eod_{g}"] = _r(c_, 1)
            greeks[f"put_eod_{g}"] = _r(p_, 1)
            greeks[f"future_eod_{g}"] = _r(f_, 1)
            src = _BOOK_GREEK[g]
            total = _snap(_col(d, src)) if src in d else c_ + p_ + f_
            greeks[f"total_eod_{g}"] = _r(total, 4)
        lots = P["lots"].to_numpy()
        out["pnl_split"] = {
            "dates": b.dates,
            "long": _r(agg(lots > 0, "holding_pnl"), 2), "short": _r(agg(lots < 0, "holding_pnl"), 2),
            "call": _r(agg(is_c, "holding_pnl"), 2), "put": _r(agg(~is_c, "holding_pnl"), 2),
            **{f"bucket_{bk}": _r(agg((P["bucket"] == bk).to_numpy(), "holding_pnl"), 2)
               for bk in BUCKET_SIDE if (P["bucket"] == bk).any()},
        }
        # EOD margin, CFFEX short-option formula on netted contracts (same as margin_estimator).
        E = P[P["curr_pos"] != 0]
        net = E.groupby(["i", "contract"], sort=False).agg(
            q=("curr_pos", "sum"), px=("mark", "first"), m=("multiplier", "first"), k=("strike", "first"),
            cp=("cp", "first"), F=("F", "first")).reset_index()
        spot = _col(d, "spot")
        ii = net["i"].to_numpy()
        sp = spot[ii]
        k = net["k"].to_numpy(float)
        otm = np.where(net["cp"].to_numpy() == "P", np.maximum(sp - k, 0), np.maximum(k - sp, 0))
        extra = np.maximum(0.12 * sp - otm, 0.07 * sp)
        q = net["q"].to_numpy(float)
        mm = net["m"].to_numpy(float)
        om = np.where(q < 0, -q * mm * (net["px"].to_numpy(float) + extra), 0.0)
        opt_margin = np.bincount(ii, weights=om, minlength=n)
        fut_margin = np.abs(fut_d) * 0.12
        nav = _col(d, "nav")
        out["margin"] = {"dates": b.dates, "option_short_margin": _r(opt_margin, 0),
                         "futures_margin": _r(fut_margin, 0),
                         "margin_to_nav_ratio": _r((opt_margin + fut_margin) / nav, 5)}
        notion = pd.Series(np.abs(q * mm * net["F"].to_numpy(float)))
        single = np.zeros(n)
        mx = notion.groupby(ii).max()
        single[mx.index.to_numpy()] = mx.to_numpy()
        b._single = single
    out["greeks_series"] = greeks if P is not None else None

    L = b.legs
    if len(L):
        oi = L["open_date"].map(b.pos_i).dropna().astype(int)
        O = L.loc[oi.index]
        prem = (O["lots"] * O["entry_mark"] * O["multiplier"]).to_numpy(float)
        idx = oi.to_numpy()
        recv = np.bincount(idx, weights=np.where(prem < 0, -prem, 0.0), minlength=n)
        pay = np.bincount(idx, weights=np.where(prem > 0, prem, 0.0), minlength=n)
        unit = (O["entry_mark"] / O["entry_forward"]).to_numpy(float)
        w = np.abs(O["lots"].to_numpy(float))
        res = {"dates": b.dates, "premium_received": _r(recv, 1), "premium_paid": _r(pay, 1)}
        with np.errstate(invalid="ignore", divide="ignore"):
            res["cashflow_ratio"] = _r(np.where(pay > 0, recv / pay, np.nan), 4)
            for bk in BUCKET_SIDE:
                mk = (O["bucket"] == bk).to_numpy()
                if not mk.any():
                    continue
                sw = np.bincount(idx[mk], weights=w[mk], minlength=n)
                su = np.bincount(idx[mk], weights=(w * unit)[mk], minlength=n)
                si = np.bincount(idx[mk], weights=(w * np.nan_to_num(O["entry_iv"].to_numpy(float)))[mk], minlength=n)
                res[f"unit_{bk}"] = _r(np.where(sw > 0, su / sw, np.nan), 6)
                res[f"iv_{bk}"] = _r(np.where(sw > 0, si / sw, np.nan), 5)
        out["premium_history"] = res
    return out


def _decompose(s: Dict[str, Any]) -> Dict[str, Any]:
    d = s["daily"]
    dates = list(d["date"])
    n = len(dates)
    parts = {k[5:]: np.nan_to_num(_col(d, k, n)) for k in ATTR_KEYS}
    fut = np.nan_to_num(_col(d, "futures_mtm", n))
    cost = -np.nan_to_num(_col(d, "total_cost", n))
    net = np.nan_to_num(_col(d, "net_pnl", n))
    comp = {
        "vega": parts["vega"], "skew": parts["skew"], "surface": parts["surface"], "theta": parts["theta"],
        "gamma": parts["gamma"], "net_delta": parts["delta"] + fut, "expiry": parts["expiry"],
        "residual": parts["residual"], "cost": cost,
    }
    total = float(net.sum())
    var = float(net.var(ddof=1)) if n > 1 else 0.0

    def var_share(x):
        return float(np.cov(x, net, ddof=1)[0, 1] / var) if var > 0 else None

    contrib = [{"name": k, "pnl": float(v.sum()),
                "pct_of_total": 100.0 * float(v.sum()) / total if abs(total) > 1e-6 else None,
                "variance_share": var_share(v),
                "ann_vol": float(v.std(ddof=1) * math.sqrt(252)) if n > 1 else None} for k, v in comp.items()]
    cum = {"dates": dates, **{f"{k}_pnl": _r(np.cumsum(v), 1) for k, v in comp.items()}}
    return {
        "pnl_decomposition": cum,
        "daily_greeks": {"dates": dates, **{f"{k}_pnl": _r(comp[k], 1) for k in ("vega", "skew", "theta", "gamma")}},
        "pnl_contribution": {"total_pnl": total, "items": contrib,
                             **{f"{c['name']}_pct": c["pct_of_total"] for c in contrib},
                             "basis_pct": None},
    }


def _decompose_clean(s: Dict[str, Any]) -> Dict[str, Any]:
    out = _decompose(s)
    out["pnl_contribution"] = clean(out["pnl_contribution"])
    return out


def _market(b: _Book) -> Dict[str, Any]:
    s, cfg = b.s, b.cfg
    stored = pd.DataFrame(s.get("reference") or {})
    order = int(s["weights"]["order"])
    notes: List[str] = []
    mkt = None
    try:
        mkt = load_market(s["universe"])
        spot = _col(s["daily"], "spot")
        mismatch = any(x not in mkt.date_idx for x in b.dates) or not np.allclose(
            [mkt.spot[mkt.date_idx[x]] for x in b.dates], spot, rtol=1e-6, atol=1e-3)
        if mismatch:
            mkt = None
            notes.append("本地行情与该实验日期不一致，滚动中位数只用实验内数据，逐日市场状态不可用。")
    except Exception as exc:  # market files may be absent
        notes.append(f"无法加载本地行情（{exc}），滚动中位数只用实验内数据，逐日市场状态不可用。")

    bucket_iv: List[Dict[str, Any]] = []
    flags = None
    if mkt is not None:
        ref = moments.reference_series(mkt, cfg["lifecycle"]["min_dte"], construction.strip_screen(cfg)).copy()
        flags_all = regime_flags(mkt, ref)
        band = construction.expiry_bands(cfg)[0]["min"]
        cons = cfg["construction"]
        for bk, bc in cons["buckets"].items():
            if not bc.get("enabled") or BUCKET_SIDE.get(bk) == "atm" or cons.get("selection_mode") != "delta":
                continue
            dl = float(bc["delta"])
            call = BUCKET_SIDE[bk] == "call"
            vals = np.full(len(mkt.dates), np.nan)
            for j, dt in enumerate(mkt.dates):
                ch = mkt.chains[j]
                exp = mkt.calendar.select_expiry(list(ch), dt, band)
                if exp is not None:
                    vals[j] = moments.iv_at_delta(mkt, ch[exp], dl, call)
            key = f"iv_{bk}"
            ref[key] = vals
            bucket_iv.append({"key": key, "bucket": bk, "delta": dl})
        lr = np.log(mkt.spot_history).diff()
        ref["rv30"] = (lr.rolling(30, min_periods=15).std() * math.sqrt(252)).reindex(ref.index).values
        flags = flags_all.reindex(b.dates).fillna(False).astype(bool)
    else:
        ref = stored.set_index("date").astype(float)

    def g(k):
        return ref[k].to_numpy(float) if k in ref else np.full(len(ref), np.nan)

    atm, rr, p25, c25 = g("atm_iv"), g("risk_reversal"), g("put25_minus_atm"), g("call25_minus_atm")
    ref["put25_iv"], ref["call25_iv"] = atm + p25, atm + c25
    ivar_vol = np.sqrt(np.maximum(g("ivar_daily"), 0) * 252.0)
    ref["ivar_vol"] = ivar_vol
    mk = "implied_skew" if order == 3 else "implied_kurt"
    series = {
        "atm_iv": atm, "put25_iv": atm + p25, "call25_iv": atm + c25, "risk_reversal": rr,
        "put25_minus_atm": p25, "call25_minus_atm": c25, "smile_slope": g("smile_slope"),
        "implied_moment": g(mk), "ivar_vol": ivar_vol, "rv20": g("rv20"), "rv30": g("rv30"), "ref_dte": g("ref_dte"),
        **{x["key"]: g(x["key"]) for x in bucket_iv},
    }
    keep = ref.index.get_indexer(b.dates)
    iv: Dict[str, Any] = {"dates": b.dates}
    for k, v in series.items():
        iv[k] = _r(v[keep], 6)
    for k in ("atm_iv", "risk_reversal", "put25_minus_atm", "call25_minus_atm", "implied_moment", "smile_slope",
              "ivar_vol"):
        iv[f"{k}_median"] = _r(past_median(series[k])[keep], 6)
        iv[f"{k}_pctile"] = _r(past_percentile(series[k])[keep], 4)
    return {
        "iv_history": iv,
        "iv_meta": {"bucket_series": bucket_iv, "median_window": MEDIAN_WINDOW, "median_min_obs": MEDIAN_MIN_OBS,
                    "moment": mk, "prior_history": mkt is not None},
        "regime_series": None if flags is None else {
            "dates": b.dates, **{r: flags[r].astype(int).tolist() for r in REGIMES}},
        "notes": notes,
    }


def _hom(b: _Book) -> Dict[str, Any]:
    s = b.s
    d = s["daily"]
    ref = pd.DataFrame(s.get("reference") or {}).set_index("date").reindex(b.dates)
    order = int(s["weights"]["order"])
    imp, real = ("implied_skew", "m3_20d") if order == 3 else ("implied_kurt", "m4_20d")
    nav0 = float(s["config"]["initial_nav"])
    lim = s.get("risk_limits_cny") or {}

    util: Dict[str, Any] = {"dates": b.dates}
    for key, e in risk.LIMIT_EXPOSURE.items():
        if lim.get(key) and e in d:
            util[key] = _r(np.abs(np.nan_to_num(_col(d, e))) / lim[key], 4)
    if lim.get("max_stress_loss"):
        util["max_stress_loss"] = _r(np.maximum(np.nan_to_num(_col(d, "stress_loss")), 0) / lim["max_stress_loss"], 4)
    if lim.get("max_single_position") and hasattr(b, "_single"):
        util["max_single_position"] = _r(b._single / lim["max_single_position"], 4)

    scale = np.full(len(b.dates), np.nan)
    V = b.vintages
    if len(V) and "risk_scale" in V:
        sc = V.groupby("open_date")["risk_scale"].mean()
        for dt, v in sc.items():
            if dt in b.pos_i:
                scale[b.pos_i[dt]] = v
    theo = s.get("theoretical")
    repl = None
    if theo:
        td = theo["daily"]
        x, y = _col(td, "net_pnl"), _col(d, "net_pnl")
        mon = pd.DataFrame({"x": x, "y": y, "m": [z[:7] for z in b.dates]}).groupby("m").sum()
        repl = {"daily": _ols(x, y), "monthly": _ols(mon["x"].to_numpy(), mon["y"].to_numpy()),
                "monthly_points": [{"d": k, "theo": float(r.x), "actual": float(r.y)} for k, r in mon.iterrows()]}
    swap = _col(s["reference"], "skew_swap" if order == 3 else "kurt_swap")
    sign = 1.0 if s["direction"] == "long" else -1.0
    snaps = s["weights"].get("snapshots") or []
    latest = snaps[-1] if snaps else None
    return {
        "implied_vs_realized": {
            "dates": b.dates, "implied_key": imp, "realized_key": real,
            "implied": _r(ref[imp].astype(float), 4) if imp in ref else [],
            "realized": _r(ref[real].astype(float), 4) if real in ref else [],
            "spread_cum": _r(ref["theoretical_swap_pnl"].astype(float), 3) if "theoretical_swap_pnl" in ref else [],
        },
        "replication_scatter": repl,
        "swap_fit": _ols(sign * swap, _col(d, "net_pnl")) if len(swap) == len(b.dates) else None,
        "strip_weights": [] if not latest else [
            {"strike": w["strike"], "cp": w["cp"], "n": w["lots"], "moneyness": w.get("moneyness"),
             "bucket": w.get("bucket")} for w in latest.get("actual") or []],
        "strip_date": latest["date"] if latest else None,
        "risk_utilization": {
            "dates": b.dates,
            "put_leverage": _r(np.abs(np.nan_to_num(_col(d, "short_put_notional"))) / nav0, 4),
            "stress_loss": _r(np.maximum(np.nan_to_num(_col(d, "stress_loss")), 0) / nav0, 5),
            "put_cap": lim["max_short_put_leverage"] / nav0 if lim.get("max_short_put_leverage") else None,
            "stress_cap": lim["max_stress_loss"] / nav0 if lim.get("max_stress_loss") else None,
            "scale": _r(scale, 4),
        },
        "limit_utilization": util,
    }


def _structure(b: _Book) -> List[Dict[str, Any]]:
    cfg = b.cfg
    try:
        spec = construction.get_spec(b.s["strategy_id"])
        band = construction.expiry_bands(cfg)
    except Exception:
        return []
    L = b.legs
    last_v = L[L["vintage_id"] == L["vintage_id"].iloc[-1]] if len(L) else L
    cons = cfg["construction"]
    out = []
    for bk, bc in cons["buckets"].items():
        if not bc.get("enabled"):
            continue
        sign = construction.side_sign(spec, cfg, BUCKET_SIDE[bk])
        legs = last_v[last_v["bucket"] == bk] if len(last_v) else last_v
        out.append({"bucket": bk, "product": b.s["product"], "sign": sign,
                    "target": f"{round(bc['delta'] * 100)}Δ" if cons.get("selection_mode") == "delta"
                    else f"K/F {bc['moneyness']:.2f}",
                    "tenor": f"≥{band[0]['min']}D", "lots": float(legs["lots"].sum()) if len(legs) else None})
    return out


def research(exp_id: str) -> Dict[str, Any]:
    def build():
        b = _book(exp_id)
        s = b.s
        d = s["daily"]
        nav0 = float(s["config"]["initial_nav"])
        ret, pnl = np.nan_to_num(_col(d, "ret")), np.nan_to_num(_col(d, "net_pnl"))
        perf = pack_metrics(b.dates, ret, pnl)
        theo = s.get("theoretical")
        theo_m = None
        if theo:
            tn = _col(theo["daily"], "nav")
            theo_m = pack_metrics(list(theo["daily"]["date"]), _returns_from_nav(tn, nav0),
                                  np.nan_to_num(_col(theo["daily"], "net_pnl")))
        series = _book_series(b)
        mkt = _market(b)
        notes = list(b.notices) + mkt.pop("notes")
        opened = np.nan_to_num(_col(d, "vintages_open"))
        first = b.dates[int(np.argmax(opened > 0))] if (opened > 0).any() else None
        cfg = b.cfg
        loss = np.nan_to_num(_col(d, "nav"))
        peak = np.maximum.accumulate(np.concatenate([[nav0], loss]))[1:]
        return {
            "id": exp_id, "strategy_id": s["strategy_id"], "view_version": 2,
            "summary": {"start": b.dates[0], "end": b.dates[-1], "final_nav": float(loss[-1]),
                        "final_nav_multiple": float(loss[-1] / nav0), "first_open": first,
                        "cost_mode": execution.cost_mode(cfg)},
            "nav_series": {"dates": b.dates, "nav": _r(loss / nav0, 6), "dd": _r(loss / peak - 1, 6)},
            "legs": clean(_structure(b)),
            **clean(perf),
            "theoretical_metrics": clean(theo_m) if theo_m else None,
            **_decompose_clean(s),
            **series,
            **mkt,
            "hom": clean(_hom(b)),
            "notices": notes,
        }

    out = _cached(("research", str(experiments.db_path()), exp_id), build)
    return out


def nav(exp_id: str) -> Dict[str, Any]:
    s = _summary(exp_id)
    d = s["daily"]
    nav0 = float(s["config"]["initial_nav"])
    return {"id": exp_id, "name": s.get("name"), "strategy_id": s["strategy_id"], "universe": s["universe"],
            "direction": s["direction"], "cost_mode": execution.cost_mode(s["config"]),
            "dates": d["date"], "nav": _r(_col(d, "nav") / nav0, 6), "ret": d["ret"], "pnl": d["net_pnl"]}


def compare(ids: List[str]) -> Dict[str, Any]:
    items = [nav(i) for i in ids]
    if not items:
        raise ValueError("no experiments given")
    base = items[0]
    start, end = base["dates"][0], base["dates"][-1]
    out = []
    for it in items:
        idx = [j for j, x in enumerate(it["dates"]) if start <= x <= end]
        ds = [it["dates"][j] for j in idx]
        r = np.nan_to_num(np.array([it["ret"][j] if it["ret"][j] is not None else np.nan for j in idx], float))
        p = np.nan_to_num(np.array([it["pnl"][j] if it["pnl"][j] is not None else np.nan for j in idx], float))
        common = pd.Series(dict(zip(base["dates"], base["ret"])), dtype=float)
        other = pd.Series(dict(zip(ds, r.tolist())), dtype=float)
        j2 = pd.concat([common, other], axis=1, join="inner").dropna()
        corr = float(j2.iloc[:, 0].corr(j2.iloc[:, 1])) if len(j2) > 2 else None
        out.append({k: it[k] for k in ("id", "name", "strategy_id", "universe", "direction", "cost_mode")} | {
            "dates": ds, "nav": _r(np.cumprod(1.0 + r), 6), "metrics": clean(window_metrics(ds, r, p)),
            "corr": corr if corr is None or math.isfinite(corr) else None,
            "coverage": len(ds) / max(len(base["dates"]), 1)})
    return {"align_start": start, "align_end": end, "items": out}
