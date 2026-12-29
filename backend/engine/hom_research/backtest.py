"""HOM Research daily backtest following the Call Skew vintage lifecycle."""
from __future__ import annotations

import bisect
import math
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from engine.hom_research import attribution, construction, execution, hedging, moments, pricing, risk
from engine.hom_research.config import BUCKET_SIDE, config_hash
from engine.hom_research.data import Calendar, MarketData, load_market

SIDE_CODE = {"put": risk.SIDE_PUT, "call": risk.SIDE_CALL, "atm": risk.SIDE_ATM}
FLOAT_COLS = ("n", "m", "K", "F", "days", "iv", "r", "mark", "delta", "gamma", "vega", "theta",
              "entry_mark", "unreal", "cost", "atm_iv", "slope")
INT_COLS = ("cid", "vid", "side", "row", "exp_i")
BOOL_COLS = ("is_call", "reliable", "stale")

POSITION_COLS = ("date_i", "leg", "mark", "iv", "F", "days", "raw_delta", "dollar_delta", "gamma", "vega",
                 "theta", "market_value", "unrealized_pnl", "daily_pnl")


class Book:
    """Every leg ever opened, stored column-wise; ``live`` indexes open legs."""

    def __init__(self, cap: int = 4096):
        self.cap = cap
        self.size = 0
        self.a: Dict[str, np.ndarray] = {}
        for c in FLOAT_COLS:
            self.a[c] = np.zeros(cap)
        for c in INT_COLS:
            self.a[c] = np.zeros(cap, dtype=np.int64)
        for c in BOOL_COLS:
            self.a[c] = np.zeros(cap, dtype=bool)
        self.live = np.zeros(0, dtype=np.int64)

    def add(self, vals: Dict[str, Any], k: int) -> np.ndarray:
        while self.size + k > self.cap:
            new = self.cap * 2
            for c, arr in self.a.items():
                grown = np.zeros(new, dtype=arr.dtype)
                grown[: self.cap] = arr
                self.a[c] = grown
            self.cap = new
        idx = np.arange(self.size, self.size + k)
        for c, v in vals.items():
            self.a[c][idx] = v
        self.size += k
        self.live = np.concatenate([self.live, idx])
        return idx

    def view(self, idx: Optional[np.ndarray] = None) -> Dict[str, np.ndarray]:
        idx = self.live if idx is None else idx
        return {c: arr[idx] for c, arr in self.a.items()}


def _view_from_rows(mkt: MarketData, rows: np.ndarray, n: np.ndarray, side: np.ndarray) -> Dict[str, np.ndarray]:
    return {
        "n": np.asarray(n, dtype=float), "m": mkt.row_mult[rows], "K": mkt.K[rows], "F": mkt.F[rows],
        "days": mkt.days[rows], "iv": mkt.iv[rows], "r": mkt.r[rows], "mark": mkt.px[rows],
        "delta": mkt.delta[rows], "gamma": mkt.gamma[rows], "vega": mkt.vega[rows], "theta": mkt.theta[rows],
        "is_call": mkt.is_call[rows], "side": side,
    }


class Backtest:
    def __init__(
        self,
        cfg: Dict[str, Any],
        mkt: MarketData,
        *,
        theoretical: bool = False,
        record_positions: bool = True,
        leg_provider: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
        progress: Optional[Callable[[float], None]] = None,
        do_attribution: bool = True,
    ):
        self.cfg = cfg
        self.mkt = mkt
        self.spec = construction.get_spec(cfg["strategy_id"])
        self.theoretical = theoretical
        self.record_positions = record_positions
        self.leg_provider = leg_provider
        self.progress = progress
        self.do_attribution = do_attribution
        self.compat = bool(cfg["compat"]["call_skew_mode"])
        self.n_roll = int(cfg["lifecycle"]["n_roll"])

        lo = bisect.bisect_left(mkt.dates, cfg["start_date"]) if cfg["start_date"] else 0
        hi = bisect.bisect_right(mkt.dates, cfg["end_date"]) if cfg["end_date"] else len(mkt.dates)
        if hi - lo < 2:
            raise ValueError("backtest window has fewer than two trading days")
        self.i0, self.i1 = lo, hi
        self.cal = Calendar(mkt.dates[lo:hi]) if self.compat else mkt.calendar

        self.apply_risk = bool(cfg["risk"]["enabled"]) and (
            not theoretical or bool(cfg["output"]["theoretical_apply_risk"])
        )
        if theoretical:
            self.tradable = mkt.reliable
            self.filter_stats: Dict[str, int] = {}
        else:
            self.tradable, self.filter_stats = construction.build_tradable_mask(mkt, cfg)
        self.nav0 = float(cfg["initial_nav"])
        self.limits = risk.limits_cny(cfg["risk"], self.nav0)
        self.scen = risk.scenarios(cfg["stress"])
        exps = sorted(set(mkt.expiry.tolist())) if mkt.n_rows else []
        self.exp_list = exps
        self.exp_index = {e: i for i, e in enumerate(exps)}

    # ------------------------------------------------------------------ marks
    def _greeks(self, F, K, days, iv, r, C, ttm=None):
        if not self.compat:
            g = pricing.greeks(F, K, days, iv, r, C)
            return g["delta"], g["gamma"], g["vega"], g["theta"]
        from engine.black76 import black76_greeks

        out = np.zeros((4, len(F)))
        for j in range(len(F)):
            g = black76_greeks(F[j], K[j], ttm[j], iv[j], r[j], "C" if C[j] else "P")
            out[:, j] = (g["delta"], g["gamma"], g["vega"], g["theta"] / 365.0)
        return out[0], out[1], out[2], out[3]

    # ------------------------------------------------------------------- run
    def run(self) -> Dict[str, Any]:
        cfg, mkt = self.cfg, self.mkt
        book = Book()
        vintages: List[Dict[str, Any]] = []
        leg_meta: List[Dict[str, Any]] = []
        selection_log: List[Dict[str, Any]] = []
        risk_log: List[Dict[str, Any]] = []
        weight_snaps: List[Dict[str, Any]] = []
        stress_rows: List[Dict[str, Any]] = []
        pos_chunks: List[np.ndarray] = []
        daily: List[Dict[str, Any]] = []

        guard = risk.LossGuard({**cfg["risk"], "enabled": self.apply_risk}, self.nav0)
        bands = construction.expiry_bands(cfg)
        lag = int(cfg["execution"]["lag_days"])
        pending: Dict[int, List[Dict[str, Any]]] = {}
        stress_every = int(cfg["output"]["stress_every_n_days"])
        snap_every = max(1, (self.i1 - self.i0) // 40)

        nav = self.nav0
        cum = {k: 0.0 for k in ("option_mtm", "futures_mtm", "net_pnl", "total_cost")}
        held_code: Optional[str] = None
        held_qty = 0.0
        held_px = float("nan")
        est_attrs = 0
        stale_marks = 0
        last_stress = np.zeros(len(self.scen))
        total = self.i1 - self.i0

        for d in range(self.i0, self.i1):
            date = mkt.dates[d]
            S = float(mkt.spot[d])
            chains = mkt.chains[d]
            costs = {k: 0.0 for k in execution.COST_KEYS}
            attrs = {k: 0.0 for k in attribution.ATTR_KEYS}
            opt_pnl = 0.0
            fut_pnl = 0.0
            day_leg_pnl: Dict[int, float] = {}
            turnover = 0.0
            n_fill = 0.0
            spread_pts_sum = slip_pts_sum = 0.0
            exit_trade_cost = 0.0
            prev_nav = nav

            # 1) Valuation of yesterday's book.
            live = book.live
            if held_code is not None and held_qty != 0:
                px = mkt.fut_px[d].get(held_code, float("nan"))
                if math.isfinite(px):
                    fut_pnl = mkt.m_fut * held_qty * (px - held_px)
                    held_px = px
            if live.size:
                v = book.view(live)
                rows = mkt.lookup(d, v["cid"])
                found = rows >= 0
                rr = np.where(found, rows, 0)
                has_px = found & np.isfinite(mkt.px[rr])
                exp_days = v["days"] - (pd.Timestamp(date) - pd.Timestamp(mkt.dates[d - 1])).days
                settled = exp_days <= 0
                stale = ~has_px & ~settled
                mark1 = np.where(has_px, mkt.px[rr], v["mark"])
                F1 = np.where(has_px, mkt.F[rr], v["F"])
                r1 = np.where(has_px, mkt.r[rr], v["r"])
                rel1 = has_px & mkt.reliable[rr]
                # Keep the previous IV on an unreliable quote so Greeks stay usable.
                iv1 = np.where(rel1, mkt.iv[rr], v["iv"])
                d1 = np.where(has_px, mkt.days[rr], np.maximum(exp_days, 0.0))
                if settled.any():
                    mark1 = np.where(settled, pricing.intrinsic(S, v["K"], v["is_call"]), mark1)
                    F1 = np.where(settled, S, F1)
                pnl = (mark1 - v["mark"]) * v["n"] * v["m"]
                opt_pnl = float(pnl.sum())
                stale_marks += int(stale.sum())

                atm1 = np.full(live.size, np.nan)
                slope1 = np.full(live.size, np.nan)
                for ei in np.unique(v["exp_i"]).tolist():
                    ch = chains.get(self.exp_list[ei])
                    if ch is not None:
                        m = v["exp_i"] == ei
                        atm1[m], slope1[m] = ch.atm_iv, ch.slope
                if self.do_attribution:
                    both = v["reliable"] & rel1
                    a = attribution.attribute(
                        qty_mult=v["n"] * v["m"], K=v["K"], is_call=v["is_call"],
                        F0=v["F"], d0=v["days"], iv0=v["iv"], r0=v["r"], mark0=v["mark"],
                        F1=F1, d1=d1, iv1=iv1, r1=r1, mark1=mark1,
                        d_atm=atm1 - v["atm_iv"], d_slope=slope1 - v["slope"],
                        settled=settled, reliable=both, stale=stale,
                    )
                    for k in attribution.ATTR_KEYS:
                        attrs[k] = float(a[k].sum())
                    est_attrs += int(a["_estimated"].sum())

                delta, gamma, vega, theta = (v[c].copy() for c in ("delta", "gamma", "vega", "theta"))
                if self.compat:
                    upd = has_px & ~settled & np.isfinite(mkt.iv_raw[rr])
                    if upd.any():
                        iv1[upd] = mkt.iv_raw[rr[upd]]
                        g = self._greeks(F1[upd], v["K"][upd], d1[upd], iv1[upd], mkt.r[rr[upd]],
                                         v["is_call"][upd], mkt.ttm[rr[upd]])
                        delta[upd], gamma[upd], vega[upd], theta[upd] = g
                    iv1 = np.where(upd, iv1, v["iv"])
                else:
                    good = rel1 & ~settled
                    g_rows = rr[good]
                    delta[good], gamma[good] = mkt.delta[g_rows], mkt.gamma[g_rows]
                    vega[good], theta[good] = mkt.vega[g_rows], mkt.theta[g_rows]
                    other = has_px & ~good & ~settled
                    if other.any():
                        g = self._greeks(F1[other], v["K"][other], d1[other], iv1[other], r1[other],
                                         v["is_call"][other])
                        delta[other], gamma[other], vega[other], theta[other] = g
                    # A stale mark stays stale; refresh forward-free state only.
                    st_idx = stale
                    if st_idx.any():
                        F1[st_idx] = v["F"][st_idx]
                for arr in (delta, gamma, vega, theta):
                    arr[settled] = 0.0
                A = book.a
                A["mark"][live], A["F"][live], A["r"][live], A["iv"][live] = mark1, F1, r1, iv1
                A["days"][live] = np.where(stale, np.maximum(exp_days, 0.0), d1)
                A["delta"][live], A["gamma"][live], A["vega"][live], A["theta"][live] = delta, gamma, vega, theta
                A["row"][live] = np.where(has_px, rr, -1)
                A["reliable"][live] = rel1
                A["stale"][live] = stale
                A["atm_iv"][live], A["slope"][live] = atm1, slope1
                A["unreal"][live] = (mark1 - v["entry_mark"]) * v["n"] * v["m"]
                day_leg_pnl = dict(zip(live.tolist(), pnl.tolist()))

            marked_nav = prev_nav + opt_pnl + fut_pnl
            liquidate = guard.update(d, date, marked_nav, opt_pnl + fut_pnl, prev_nav)

            # 2) Exits.
            n_exit = 0
            if live.size:
                vids = book.a["vid"][live]
                uniq = np.unique(vids)
                due = [vid for vid in uniq.tolist() if liquidate or date >= vintages[vid]["exit_date"]]
                if due:
                    closing = live[np.isin(vids, due)]
                    v = book.view(closing)
                    rows = np.maximum(v["row"], 0)
                    has_row = v["row"] >= 0
                    settled = v["days"] <= 0
                    tradable_close = ~settled
                    fills = execution.option_fills(
                        cfg, -v["n"], v["mark"], v["F"], v["K"], v["days"], v["iv"], v["r"], v["is_call"],
                        v["delta"], v["m"],
                        np.where(has_row, mkt.bid[rows], np.nan), np.where(has_row, mkt.ask[rows], np.nan),
                        closing=True,
                    )
                    c_tot = np.zeros(closing.size)
                    for k in execution.COST_KEYS[:4]:
                        part = np.where(tradable_close, fills[k], 0.0)
                        costs[k] += float(part.sum())
                        c_tot += part
                    exit_trade_cost = float(c_tot.sum())
                    book.a["cost"][closing] += c_tot
                    lots_c = np.abs(v["n"]) * tradable_close
                    turnover += float((lots_c * v["m"] * v["F"]).sum())
                    n_fill += float(lots_c.sum())
                    spread_pts_sum += float((fills["spread_pts"] * lots_c).sum())
                    slip_pts_sum += float((fills["slip_pts"] * lots_c).sum())
                    for j, li in enumerate(closing.tolist()):
                        meta = leg_meta[li]
                        vin = vintages[meta["vid"]]
                        reason = "expiry_settlement" if settled[j] else (
                            "scheduled_exit" if date >= vin["exit_date"] else "emergency_liquidation")
                        meta.update({
                            "exit_date_actual": date, "exit_mark": float(v["mark"][j]),
                            "exit_price": float(fills["fill"][j]) if tradable_close[j] else float(v["mark"][j]),
                            "exit_reason": reason, "realized_pnl": float(v["unreal"][j]),
                            "exit_stale_mark": bool(v["stale"][j]),
                            "exit_dte": self.cal.dte(date, vin["expiry"]),
                        })
                    for vid in due:
                        vintages[vid]["closed_on"] = date
                    n_exit = len(due)
                    still_live = live[~np.isin(vids, due)]
                    if self.record_positions:
                        pos_chunks.append(self._positions(book, closing, d, day_leg_pnl))
                    book.live = still_live

            # 3) New vintages.
            opened = 0
            step = d - self.i0
            can_signal = step % cfg["lifecycle"]["open_every_n_days"] == 0
            paused = guard.paused(d) or liquidate
            if self.leg_provider is not None:
                given = self.leg_provider(date)
                if given:
                    self._open_given(book, vintages, leg_meta, d, given, costs)
                    opened += 1
            else:
                if can_signal and (not paused or lag > 0):
                    sigs = self._signals(d, bands, marked_nav, selection_log)
                    if sigs:
                        pending.setdefault(d + lag, []).extend(sigs)
                todo = pending.pop(d, [])
                if paused and todo:
                    risk_log.append({"date": date, "event": "open_paused", "scale": 0.0, "limit": "loss_guard"})
                    todo = []
                for sig in todo:
                    res = self._open(book, vintages, leg_meta, d, sig, costs, risk_log, held_code, held_qty, held_px)
                    if res is None:
                        continue
                    opened += 1
                    turnover += res["turnover"]
                    n_fill += res["lots_traded"]
                    spread_pts_sum += res["spread_pts"]
                    slip_pts_sum += res["slip_pts"]
                    if not self.theoretical and step % snap_every == 0:
                        weight_snaps.append(self._weight_snapshot(d, sig, res))

            # 4) Hedge.
            view = book.view()
            expo = risk.exposure(view)
            fcode, fpx, ranked = mkt.ranked_futures(d, self.cal, self.n_roll)
            code, qty, target = hedging.hedge_decision(
                cfg["hedge"], expo["option_dollar_delta"], fcode, fpx, mkt.m_fut, held_code, held_qty, bool(book.live.size),
            )
            fut_trades = 0.0
            rolled = False
            roll_cost_total = 0.0
            if held_code is not None and held_code != code:
                is_roll = held_code not in ranked and code is not None
                rolled = is_roll
                fc = execution.futures_costs(cfg, -held_qty, held_px, mkt.m_fut, rolling=is_roll)
                for k, val in fc.items():
                    costs[k] += val
                if is_roll:
                    roll_cost_total += sum(fc.values())
                fut_trades += abs(held_qty)
                turnover += abs(held_qty) * held_px * mkt.m_fut
                held_qty_same = 0.0
            else:
                held_qty_same = held_qty
            if code is not None:
                dq = qty - held_qty_same
                if dq != 0:
                    fc = execution.futures_costs(cfg, dq, fpx, mkt.m_fut, rolling=rolled)
                    for k, val in fc.items():
                        costs[k] += val
                    if rolled:
                        roll_cost_total += sum(fc.values())
                    fut_trades += abs(dq)
                    turnover += abs(dq) * fpx * mkt.m_fut
                held_px = fpx
            prev_code, prev_qty = held_code, held_qty
            held_code, held_qty = code, qty

            # 5) Costs and 6) record.
            total_cost = sum(costs.values())
            fees = sum(costs[k] for k in execution.FEE_KEYS)
            spreads = sum(costs[k] for k in execution.SPREAD_KEYS)
            net = opt_pnl + fut_pnl - total_cost
            nav = prev_nav + net
            cum["option_mtm"] += opt_pnl
            cum["futures_mtm"] += fut_pnl
            cum["net_pnl"] += net
            cum["total_cost"] += total_cost

            if self.record_positions and book.live.size:
                pos_chunks.append(self._positions(book, book.live, d, day_leg_pnl))

            fut_dd = held_qty * mkt.m_fut * held_px if held_code else 0.0
            if book.live.size:
                cids, inv = np.unique(view["cid"], return_inverse=True)
                net_lots = np.bincount(inv, weights=view["n"])
                net_not = np.bincount(inv, weights=view["n"] * view["m"] * view["F"])
                n_contracts = int((np.abs(net_lots) > 1e-9).sum())
                single = float(np.abs(net_not).max())
            else:
                net_lots = np.zeros(0)
                n_contracts = 0
                single = 0.0
            if step % stress_every == 0 or d == self.i1 - 1:
                last_stress = risk.stress(view, self.scen, held_qty, held_px if held_code else 0.0, mkt.m_fut)
                stress_rows.append({"date": date, **{s["name"]: float(x) for s, x in zip(self.scen, last_stress)}})
            stress_loss = float(-last_stress.min())
            util = risk.utilisation(self.limits, expo, single, stress_loss)

            n_live_v = int(np.unique(view["vid"]).size) if book.live.size else 0
            row = {
                "date": date,
                "spot": S,
                "nav": nav,
                "ret": net / prev_nav if prev_nav > 0 else 0.0,
                "option_mtm": opt_pnl,
                "futures_mtm": fut_pnl,
                "fees": fees,
                "spread_slippage": spreads,
                "total_cost": total_cost,
                "net_pnl": net,
                "cum_pnl": cum["net_pnl"],
                "cum_cost": cum["total_cost"],
                "cum_option_mtm": cum["option_mtm"],
                "cum_futures_mtm": cum["futures_mtm"],
                **costs,
                **attrs,
                "exit_trade_cost": exit_trade_cost,
                "roll_trade_cost": roll_cost_total,
                "vintages_open": opened,
                "vintages_exit": n_exit,
                "vintages_live": n_live_v,
                "legs_live": int(book.live.size),
                "contracts_live": n_contracts,
                "option_lots_net": float(net_lots.sum()) if net_lots.size else 0.0,
                "option_lots_gross_netted": float(np.abs(net_lots).sum()) if net_lots.size else 0.0,
                **expo,
                "futures_dollar_delta": fut_dd,
                "net_dollar_delta": expo["option_dollar_delta"] + fut_dd,
                "hedge_contract": held_code or "",
                "hedge_candidate": fcode or "",
                "hedge_target": target,
                "hedge_qty": held_qty,
                "hedge_price": held_px if held_code else float("nan"),
                "hedge_prev_contract": prev_code or "",
                "hedge_prev_qty": prev_qty,
                "futures_traded": fut_trades,
                "hedge_roll": rolled,
                "gross_exposure": expo["gross_notional"] + abs(fut_dd),
                "net_exposure": expo["option_dollar_delta"] + fut_dd,
                "max_single_position_value": single,
                "stress_loss": stress_loss,
                "max_utilisation": max(util.values()) if util else 0.0,
                "turnover_notional": turnover,
                "option_lots_traded": n_fill,
                "spread_pts": spread_pts_sum,
                "slippage_pts": slip_pts_sum,
                "open_paused": bool(paused),
            }
            for k, val in util.items():
                row[f"util_{k}"] = val
            daily.append(row)
            if self.progress and step % 50 == 0:
                self.progress(step / total)

        df = pd.DataFrame.from_records(daily)
        positions = (
            pd.DataFrame(np.concatenate(pos_chunks), columns=POSITION_COLS)
            if pos_chunks else pd.DataFrame(columns=POSITION_COLS)
        )
        legs = self._legs_frame(book, leg_meta, vintages)
        vins = self._vintage_frame(vintages, legs)
        return {
            "daily": df,
            "vintages": vins,
            "legs": legs,
            "positions": positions,
            "selection_log": selection_log,
            "risk_log": risk_log + guard.events,
            "weights": weight_snaps,
            "stress": pd.DataFrame.from_records(stress_rows),
            "filter_stats": self.filter_stats,
            "diagnostics": {
                "stale_mark_leg_days": stale_marks,
                "estimated_attribution_leg_days": est_attrs,
                "theoretical": self.theoretical,
            },
        }

    # --------------------------------------------------------------- helpers
    def _positions(self, book: Book, idx: np.ndarray, d: int, day_pnl: Dict[int, float]) -> np.ndarray:
        v = book.view(idx)
        nm = v["n"] * v["m"]
        dp = np.fromiter((day_pnl.get(i, 0.0) for i in idx.tolist()), dtype=float, count=idx.size)
        return np.column_stack([
            np.full(idx.size, d, dtype=float), idx.astype(float), v["mark"], v["iv"], v["F"], v["days"],
            v["delta"], nm * v["delta"] * v["F"], nm * v["gamma"] * v["F"] ** 2 * 0.01,
            nm * v["vega"] / 100.0, nm * v["theta"], nm * v["mark"], v["unreal"], dp,
        ])

    def _signals(self, d: int, bands, nav: float, log: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        cfg, mkt = self.cfg, self.mkt
        base = nav if cfg["budget"]["compound_with_nav"] else self.nav0
        if base <= 0:
            return []
        out = []
        used = set()
        for band in bands:
            pick = construction.pick_expiry(mkt, d, self.cal, cfg, band)
            if pick is None:
                continue
            exp, dte = pick
            if exp in used:
                continue
            used.add(exp)
            ch = mkt.chains[d][exp]
            frac = band["share"] / construction.expected_vintages(cfg, band)
            if self.theoretical:
                prop = construction.theoretical_proposal(mkt, ch, cfg, self.spec, frac, base)
            else:
                prop = construction.actual_proposal(mkt, ch, cfg, self.spec, self.tradable, frac, base, log,
                                                    mkt.dates[d])
            if prop is not None:
                out.append({"prop": prop, "signal_d": d, "dte": dte, "frac": frac, "base": base})
        return out

    def _liquidity_scale(self, book, rows, lots) -> float:
        mkt = self.mkt
        f = self.cfg["filters"]
        if self.theoretical or not f["enabled"] or not mkt.has_liquidity:
            return 1.0
        scale = 1.0
        oi = np.nan_to_num(mkt.oi[rows])
        vol = mkt.avg_volume(f["liquidity_window"])[rows]
        if f["max_oi_participation"] > 0:
            held = np.zeros(rows.size)
            if book.live.size:
                lc, ln = book.a["cid"][book.live], book.a["n"][book.live]
                cids = mkt.cid[rows]
                m = np.isin(lc, cids)
                if m.any():
                    pos = pd.Series(ln[m]).groupby(lc[m]).sum()
                    held = np.abs(pos.reindex(cids, fill_value=0.0).values)
            room = np.maximum(f["max_oi_participation"] * oi - held, 0.0)
            scale = min(scale, float((room / np.abs(lots)).min()))
        if f["max_volume_participation"] > 0:
            scale = min(scale, float((f["max_volume_participation"] * vol / np.abs(lots)).min()))
        return max(0.0, min(1.0, scale))

    def _open(self, book, vintages, leg_meta, d, sig, costs, risk_log, held_code, held_qty, held_px):
        cfg, mkt = self.cfg, self.mkt
        prop: construction.Proposal = sig["prop"]
        date = mkt.dates[d]
        rows, lots, buckets, raw = prop.rows, prop.lots.copy(), list(prop.buckets), prop.raw
        if sig["signal_d"] != d:
            now = mkt.lookup(d, mkt.cid[rows])
            ok = now >= 0
            safe = np.where(ok, now, 0)
            ok &= np.isfinite(mkt.px[safe]) & (mkt.days[safe] > 0)
            if (~ok).any():
                risk_log.append({"date": date, "event": "lag_missing_quote", "scale": float(ok.mean()),
                                 "limit": "no_quote_at_execution"})
            if not ok.any():
                return None
            rows, lots, raw = now[ok], lots[ok], raw[ok]
            buckets = [b for b, k in zip(buckets, ok.tolist()) if k]
        ch = mkt.chains[d].get(prop.expiry)
        if ch is None:
            return None
        exit_date = self.cal.exit_date(date, prop.expiry, self.n_roll)
        if not self.compat and exit_date <= date:
            return None
        sides = np.array([SIDE_CODE[BUCKET_SIDE[b]] for b in buckets], dtype=np.int64)

        scale = self._liquidity_scale(book, rows, lots)
        limit = "liquidity_participation" if scale < 1.0 else None
        lots = lots * scale
        new_view = _view_from_rows(mkt, rows, lots, sides)
        risk_scale = 1.0
        if self.apply_risk and abs(lots).sum() > 0:
            cur_view = book.view()
            cur = risk.exposure(cur_view)
            new = risk.exposure(new_view)
            cids = mkt.cid[rows]
            now_n = np.zeros(rows.size)
            if book.live.size:
                m = np.isin(cur_view["cid"], cids)
                if m.any():
                    nn = cur_view["n"][m] * cur_view["m"][m] * cur_view["F"][m]
                    now_n = pd.Series(nn).groupby(cur_view["cid"][m]).sum().reindex(cids, fill_value=0.0).values
            add_n = lots * new_view["m"] * new_view["F"]
            s_now = s_add = None
            if self.limits.get("max_stress_loss"):
                s_now = risk.stress(cur_view, self.scen, held_qty, held_px if held_code else 0.0, mkt.m_fut)
                h_q, h_px = 0.0, 0.0
                if cfg["hedge"]["enabled"]:
                    _, h_px, _ = mkt.ranked_futures(d, self.cal, self.n_roll)
                    h_q = hedging.target_lots(new["option_dollar_delta"], h_px, mkt.m_fut, cfg["hedge"]["hedge_ratio"])
                    h_px = h_px if math.isfinite(h_px) else 0.0
                s_add = risk.stress(new_view, self.scen, h_q, h_px, mkt.m_fut)
            risk_scale, why = risk.scale_new_vintage(self.limits, cur, new, now_n, add_n, s_now, s_add)
            if why:
                limit = why
        total_scale = scale * risk_scale
        if limit:
            risk_log.append({"date": date, "event": "scaled", "scale": total_scale, "limit": limit})
        lots = lots * risk_scale
        if not self.theoretical:
            lots = construction.round_lots(lots, cfg) if total_scale > 0 else lots * 0
        keep = np.abs(lots) > 1e-12
        if not keep.any():
            if total_scale > 0:
                risk_log.append({"date": date, "event": "rounded_to_zero", "scale": total_scale,
                                 "limit": limit or "lot_rounding"})
            return None
        rows, lots, sides, raw = rows[keep], lots[keep], sides[keep], raw[keep]
        buckets = [b for b, k in zip(buckets, keep.tolist()) if k]
        return self._book_vintage(book, vintages, leg_meta, d, ch, rows, lots, sides, buckets, raw, exit_date,
                                  costs, sig, total_scale)

    def _open_given(self, book, vintages, leg_meta, d, given, costs):
        """Open an externally supplied set of legs (lifecycle parity tests)."""
        mkt = self.mkt
        cids = np.array([mkt.code_index[c] for c in given["codes"]], dtype=np.int64)
        rows = mkt.lookup(d, cids)
        if (rows < 0).any():
            raise ValueError("supplied leg is not listed")
        exp = str(mkt.expiry[rows[0]])
        ch = mkt.chains[d][exp]
        lots = np.asarray(given["lots"], dtype=float)
        buckets = construction.classify_bucket(mkt, rows)
        sides = np.array([SIDE_CODE[BUCKET_SIDE[b]] for b in buckets], dtype=np.int64)
        exit_date = self.cal.exit_date(mkt.dates[d], exp, self.n_roll)
        sig = {"prop": construction.Proposal(exp, rows, lots, buckets, lots), "signal_d": d,
               "dte": self.cal.dte(mkt.dates[d], exp)}
        return self._book_vintage(book, vintages, leg_meta, d, ch, rows, lots, sides, buckets, lots, exit_date,
                                  costs, sig, 1.0)

    def _book_vintage(self, book, vintages, leg_meta, d, ch, rows, lots, sides, buckets, raw, exit_date,
                      costs, sig, scale):
        cfg, mkt = self.cfg, self.mkt
        date = mkt.dates[d]
        view = _view_from_rows(mkt, rows, lots, sides)
        if self.compat:
            iv = mkt.iv_raw[rows]
            delta, gamma, vega, theta = self._greeks(view["F"], view["K"], view["days"], iv, view["r"],
                                                     view["is_call"], mkt.ttm[rows])
            view.update(iv=iv, delta=delta, gamma=gamma, vega=vega, theta=theta)
        fills = execution.option_fills(
            cfg, lots, view["mark"], view["F"], view["K"], view["days"], view["iv"], view["r"], view["is_call"],
            view["delta"], view["m"], mkt.bid[rows], mkt.ask[rows], closing=False,
        )
        c_tot = np.zeros(rows.size)
        for k in execution.COST_KEYS[:4]:
            costs[k] += float(fills[k].sum())
            c_tot += fills[k]

        vid_i = len(vintages)
        prefix = "T" if self.theoretical else ""
        band_tag = "" if not cfg["lifecycle"]["dte_bands"] else f"-{ch.expiry.replace('-', '')}"
        vid = f"{prefix}{self.spec.short_name}-{date}{band_tag}"
        prop = sig["prop"]
        delta_px = view["delta"]
        expo = risk.exposure(view)
        theoretical_sides = ["call" if c else "put" for c in mkt.is_call[rows].tolist()] if self.theoretical \
            else construction.leg_sides(buckets)
        mexp, cov = construction.moment_exposure(mkt, ch, cfg, self.spec, rows, theoretical_sides, lots)
        dte = self.cal.dte(date, ch.expiry)
        vintages.append({
            "vintage_id": vid, "strategy_id": self.spec.strategy_id, "direction": cfg["direction"],
            "underlying": mkt.product, "signal_date": mkt.dates[sig["signal_d"]], "open_date": date,
            "expiry": ch.expiry, "exit_date": exit_date, "entry_dte": dte,
            "exit_estimated_calendar": bool(self.cal.estimated(ch.expiry)),
            "open_i": d, "forward": ch.forward, "atm_iv": ch.atm_iv, "risk_scale": scale,
            "moment_exposure": mexp, "strip_coverage": cov, "forward_proxy": ch.fwd_proxy,
            **{f"entry_{k}": expo[k] for k in ("vega", "gross_vega", "gamma", "theta", "option_dollar_delta",
                                               "gross_notional", "put_wing_vega", "call_wing_vega", "atm_vega",
                                               "premium_value")},
        })
        idx = book.add({
            "n": lots, "m": view["m"], "K": view["K"], "F": view["F"], "days": view["days"], "iv": view["iv"],
            "r": view["r"], "mark": view["mark"], "delta": delta_px, "gamma": view["gamma"],
            "vega": view["vega"], "theta": view["theta"], "entry_mark": view["mark"], "cost": c_tot,
            "atm_iv": ch.atm_iv, "slope": ch.slope, "cid": mkt.cid[rows], "vid": vid_i, "side": sides,
            "row": rows, "exp_i": self.exp_index[ch.expiry], "is_call": view["is_call"],
            "reliable": mkt.reliable[rows], "stale": False,
        }, rows.size)
        avg_vol = mkt.avg_volume(cfg["filters"]["liquidity_window"]) if mkt.has_liquidity else None
        for j, li in enumerate(idx.tolist()):
            r_ = int(rows[j])
            leg_meta.append({
                "leg": li, "vid": vid_i, "vintage_id": vid, "strategy_id": self.spec.strategy_id,
                "underlying": mkt.product, "contract": str(mkt.codes[mkt.cid[r_]]), "cp": str(mkt.cp[r_]),
                "strike": float(mkt.K[r_]), "bucket": buckets[j], "open_date": date, "expiry": ch.expiry,
                "exit_date": exit_date, "entry_dte": dte, "lots": float(lots[j]),
                "raw_weight": float(raw[j]), "multiplier": float(view["m"][j]),
                "entry_mark": float(view["mark"][j]), "entry_price": float(fills["fill"][j]),
                "entry_estimated": bool(fills["estimated"][j]), "entry_iv": float(view["iv"][j]),
                "entry_forward": float(view["F"][j]), "entry_delta": float(delta_px[j]),
                "entry_gamma": float(view["gamma"][j]), "entry_vega": float(view["vega"][j]),
                "entry_theta": float(view["theta"][j]),
                "entry_oi": float(mkt.oi[r_]), "entry_volume": float(mkt.volume[r_]),
                "entry_avg_volume": float(avg_vol[r_]) if avg_vol is not None else float("nan"),
            })
        ab = np.abs(lots)
        return {
            "vid": vid_i, "rows": rows, "lots": lots, "buckets": buckets, "ch": ch,
            "turnover": float((ab * view["m"] * view["F"]).sum()),
            "lots_traded": float(ab.sum()),
            "spread_pts": float((fills["spread_pts"] * ab).sum()),
            "slip_pts": float((fills["slip_pts"] * ab).sum()),
        }

    def _weight_snapshot(self, d, sig, res) -> Dict[str, Any]:
        mkt, cfg = self.mkt, self.cfg
        ch = res["ch"]
        theo = construction.theoretical_proposal(mkt, ch, cfg, self.spec, sig["frac"], sig["base"])

        def pack(rows, lots, buckets):
            mult = mkt.row_mult[rows]
            return [
                {"contract": str(mkt.codes[mkt.cid[r]]), "strike": float(mkt.K[r]), "cp": str(mkt.cp[r]),
                 "moneyness": float(mkt.K[r] / ch.forward), "delta": float(mkt.delta[r]),
                 "iv": float(mkt.iv[r]), "lots": float(l), "bucket": b,
                 "vega": float(l * mkt.vega[r] / 100.0 * mm), "notional": float(l * mm * mkt.F[r])}
                for r, l, b, mm in zip(rows.tolist(), lots.tolist(), buckets, mult.tolist())
            ]

        s = moments.strip(mkt, ch, construction.strip_screen(cfg))
        return {
            "date": mkt.dates[d], "expiry": ch.expiry, "forward": ch.forward,
            "actual": pack(res["rows"], res["lots"], res["buckets"]),
            "theoretical": pack(theo.rows, theo.lots, theo.buckets) if theo else [],
            "strip": {"total_var": s["total_var"], "implied_skew": s["skew"], "implied_kurt": s["kurt"],
                      "coverage_lo_sd": s["coverage_lo"], "coverage_hi_sd": s["coverage_hi"],
                      "n_strikes": int(len(s["rows"])), "dropped_strikes": s["dropped"]},
        }

    def _legs_frame(self, book, leg_meta, vintages) -> pd.DataFrame:
        if not leg_meta:
            return pd.DataFrame(columns=["leg", "vintage_id", "contract", "lots", "option_mtm", "total_cost", "net_pnl"])
        df = pd.DataFrame.from_records(leg_meta)
        k = book.size
        A = book.a
        df["total_cost"] = A["cost"][:k]
        df["option_mtm"] = A["unreal"][:k]
        df["net_pnl"] = df["option_mtm"] - df["total_cost"]
        for c in ("exit_date_actual", "exit_reason"):
            if c not in df:
                df[c] = None
        for c in ("exit_mark", "exit_price", "realized_pnl", "exit_dte"):
            if c not in df:
                df[c] = np.nan
        df["unrealized_pnl"] = np.where(df["exit_date_actual"].isna(), df["option_mtm"], 0.0)
        df["realized_pnl"] = df["realized_pnl"].fillna(0.0)
        df["last_mark"] = A["mark"][:k]
        return df

    def _vintage_frame(self, vintages, legs) -> pd.DataFrame:
        if not vintages:
            return pd.DataFrame(columns=["vintage_id", "open_date", "expiry", "exit_date", "option_mtm", "net_pnl"])
        df = pd.DataFrame.from_records(vintages)
        g = legs.groupby("vid").agg(option_mtm=("option_mtm", "sum"), total_cost=("total_cost", "sum"),
                                    realized_pnl=("realized_pnl", "sum"), unrealized_pnl=("unrealized_pnl", "sum"),
                                    n_legs=("leg", "size"))
        df = df.join(g)
        df["net_pnl"] = df["option_mtm"] - df["total_cost"]
        if "closed_on" not in df:
            df["closed_on"] = None
        return df


def run_backtest(cfg: Dict[str, Any], mkt: Optional[MarketData] = None, **kwargs) -> Dict[str, Any]:
    mkt = mkt or load_market(cfg["universe"])
    return Backtest(cfg, mkt, **kwargs).run()


def run_experiment(cfg: Dict[str, Any], market: Optional[MarketData] = None,
                   progress: Optional[Callable[[float, str], None]] = None) -> Dict[str, Any]:
    """Actual portfolio, optional theoretical twin and the full analytics set."""
    from engine.hom_research import analytics

    t0 = time.time()
    say = progress or (lambda p, s: None)
    say(0.02, "loading market data")
    mkt = market or load_market(cfg["universe"])
    do_theo = bool(cfg["output"]["run_theoretical"])
    span = 0.5 if do_theo else 0.85
    actual = Backtest(
        cfg, mkt, record_positions=bool(cfg["output"]["record_positions"]),
        progress=lambda p: say(0.05 + span * p, "actual portfolio"),
    ).run()
    theo = None
    if do_theo:
        theo = Backtest(
            cfg, mkt, theoretical=True, record_positions=False, do_attribution=True,
            progress=lambda p: say(0.55 + 0.35 * p, "theoretical portfolio"),
        ).run()
    say(0.92, "analytics")
    summary = analytics.summarise(cfg, mkt, actual, theo)
    summary["config_hash"] = config_hash(cfg)
    summary["runtime_sec"] = round(time.time() - t0, 2)
    say(1.0, "done")
    return {"summary": summary, "actual": actual, "theoretical": theo, "market": mkt}
