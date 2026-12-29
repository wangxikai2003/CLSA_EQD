"""Market panel for HOM Research: loading, cleaning, precomputed Greeks and caching."""
from __future__ import annotations

import bisect
import hashlib
import os
import pickle
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

import data_paths
from engine.csi300_vol_rv_strategy import (
    VOL_RV_UNIVERSES,
    futures_expiry_by_code,
    ranked_hedge_futures,
    select_short_expiry,
    trading_days_to_expiry,
    ym_from_expiry,
)
from engine.hom_research import ENGINE_VERSION, pricing

CACHE_DIR = data_paths.ROOT / "data" / "exports" / "hom_research" / "cache"
REPRICE_TOL_ABS = 0.1
REPRICE_TOL_REL = 0.01
IV_HARD_MAX = 3.0

# Per-row quality bits.
Q_NO_QUOTE = 1
Q_NO_IV = 2
Q_BELOW_INTRINSIC = 4
Q_REPRICE = 8
Q_IV_RANGE = 16
Q_GREEKS = 32
Q_FWD_PROXY = 64
QUALITY_LABELS = {
    Q_NO_QUOTE: "missing_quote",
    Q_NO_IV: "missing_iv",
    Q_BELOW_INTRINSIC: "below_intrinsic",
    Q_REPRICE: "reprice_gap",
    Q_IV_RANGE: "iv_out_of_range",
    Q_GREEKS: "abnormal_greeks",
    Q_FWD_PROXY: "forward_proxy",
}


def quality_labels(bits: int) -> List[str]:
    return [name for bit, name in QUALITY_LABELS.items() if bits & bit]


class Calendar:
    """Trading calendar with memoised DTE from the shared Vol RV helpers."""

    def __init__(self, dates: Sequence[str], data_end: Optional[str] = None):
        self.dates = list(dates)
        self.index = {d: i for i, d in enumerate(self.dates)}
        self.data_end = data_end or self.dates[-1]
        self._dte: Dict[Tuple[str, str], int] = {}
        self._exit: Dict[Tuple[str, int], str] = {}

    def __len__(self) -> int:
        return len(self.dates)

    def estimated(self, expiry: str) -> bool:
        return expiry > self.data_end

    def dte(self, today: str, expiry: str) -> int:
        key = (today, expiry)
        hit = self._dte.get(key)
        if hit is None:
            lo = bisect.bisect_right(self.dates, today)
            hi = bisect.bisect_right(self.dates, expiry)
            # Same count as the shared helper, evaluated on the relevant slice.
            hit = trading_days_to_expiry(self.dates[lo:hi], today, expiry)
            self._dte[key] = hit
        return hit

    def exit_date(self, today: str, expiry: str, n_roll: int) -> str:
        """Mirror Csi300VolRvEngine._exit_date_for_expiry."""
        i0 = self.index[today]
        stop = bisect.bisect_left(self.dates, expiry)
        if stop <= i0:
            return today
        key = (expiry, n_roll)
        first = self._exit.get(key)
        if first is None:
            end = bisect.bisect_right(self.dates, expiry)
            j = max(0, min(stop - 1, end - 1 - n_roll))
            while j > 0 and self.dte(self.dates[j - 1], expiry) <= n_roll:
                j -= 1
            while j < stop and self.dte(self.dates[j], expiry) > n_roll:
                j += 1
            first = self.dates[min(j, stop - 1)]
            self._exit[key] = first
        return max(first, today)

    def select_expiry(self, expiries: Sequence[str], today: str, min_dte: int) -> Optional[str]:
        if not expiries:
            return None
        lo = self.index[today]
        hi = bisect.bisect_right(self.dates, max(expiries))
        frame = pd.DataFrame({"expiry": list(expiries)})
        return select_short_expiry(frame, today, self.dates[lo:max(hi, lo + 1)], min_dte)

    def window(self, today: str, upto: str) -> List[str]:
        lo = self.index[today]
        hi = bisect.bisect_right(self.dates, upto)
        # Keep the calendar's true end so futures_in_roll_window sees it.
        if hi >= len(self.dates):
            return self.dates[lo:]
        return self.dates[lo: max(hi, lo + 1) + 1]


def extend_business_days(dates: Sequence[str], until: str) -> List[str]:
    out = list(dates)
    if until > out[-1]:
        extra = pd.bdate_range(pd.Timestamp(out[-1]) + pd.Timedelta(days=1), until)
        out.extend(d.strftime("%Y-%m-%d") for d in extra)
    return out


@dataclass
class Chain:
    """One expiry on one day. Offsets are global row indices."""
    expiry: str
    lo: int
    hi: int
    forward: float
    days: float
    r: float
    atm_iv: float = np.nan
    slope: float = np.nan
    otm_rows: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    delta_k: np.ndarray = field(default_factory=lambda: np.zeros(0))
    fwd_proxy: bool = False
    cache: Dict[Any, Any] = field(default_factory=dict)


class MarketData:
    """Precomputed daily option, spot and futures panel for one universe."""

    def __init__(
        self,
        universe: str,
        opt: pd.DataFrame,
        spot: pd.Series,
        fut: pd.DataFrame,
        *,
        m_opt: Optional[float] = None,
        m_fut: Optional[float] = None,
        source: str = "frames",
    ):
        cfg = VOL_RV_UNIVERSES[universe]
        self.universe = universe
        self.product = str(cfg["product"])
        self.fut_root = str(cfg["fut_root"])
        self.m_opt = float(m_opt if m_opt is not None else cfg["m_opt"])
        self.m_fut = float(m_fut if m_fut is not None else cfg["m_fut"])
        self.source = source

        opt = opt.copy()
        fut = fut.copy()
        opt["trade_date"] = opt["trade_date"].astype(str).str[:10]
        opt["expiry"] = opt["expiry"].astype(str).str[:10]
        opt["cp"] = opt["cp"].astype(str).str.upper().str[:1]
        fut["trade_date"] = fut["trade_date"].astype(str).str[:10]
        fut["contract_ym"] = fut["contract_ym"].astype(str)
        fut = fut[np.isfinite(fut["close"].astype(float)) & (fut["close"].astype(float) > 0)]
        sp = pd.Series(spot.values.astype(float), index=[str(i)[:10] for i in spot.index])
        sp = sp[~sp.index.duplicated(keep="last")].sort_index()
        sp = sp[np.isfinite(sp.values) & (sp.values > 0)]
        self.spot_history = sp

        self.fut_expiry = futures_expiry_by_code(fut, self.fut_root)

        # Invalid contracts are dropped and counted.
        K = pd.to_numeric(opt["strike"], errors="coerce")
        exp_ok = pd.to_datetime(opt["expiry"], errors="coerce").notna()
        valid = opt["cp"].isin(["C", "P"]) & (K > 0) & exp_ok & (opt["expiry"] >= opt["trade_date"])
        valid &= opt["wind_code"].notna()
        self.invalid_contracts = int((~valid).sum())
        opt = opt[valid]

        self.dates: List[str] = sorted(set(opt["trade_date"]) & set(sp.index) & set(fut["trade_date"]))
        if not self.dates:
            raise RuntimeError("no overlapping option, spot and futures dates")
        self.date_idx = {d: i for i, d in enumerate(self.dates)}
        self.spot = sp.loc[self.dates].values.astype(float)

        opt = opt[opt["trade_date"].isin(self.date_idx)]
        opt = opt.sort_values(["trade_date", "expiry", "strike", "cp"], kind="mergesort").reset_index(drop=True)
        n = len(opt)
        self.n_rows = n

        codes, cid = np.unique(opt["wind_code"].astype(str).values, return_inverse=True)
        self.codes = codes.astype(object)
        self.code_index = {c: i for i, c in enumerate(self.codes)}
        self.cid = cid.astype(np.int64)
        self.didx = opt["trade_date"].map(self.date_idx).values.astype(np.int64)
        self.expiry = opt["expiry"].values.astype(object)
        self.K = opt["strike"].values.astype(float)
        self.is_call = (opt["cp"].values == "C")
        self.cp = opt["cp"].values.astype(object)
        px = pd.to_numeric(opt["mid_price"], errors="coerce").values.astype(float)
        self.px = np.where(np.isfinite(px) & (px > 0), px, np.nan)
        td = pd.to_datetime(opt["trade_date"])
        self.days = (pd.to_datetime(opt["expiry"]) - td).dt.days.values.astype(float)
        self.ttm = (
            pd.to_numeric(opt["ttm"], errors="coerce").values.astype(float)
            if "ttm" in opt else self.days / 365.0
        )
        r = pd.to_numeric(opt["r"], errors="coerce").values.astype(float) if "r" in opt else np.full(n, 0.02)
        self.r = np.where(np.isfinite(r), r, 0.02)
        iv = pd.to_numeric(opt["iv"], errors="coerce").values.astype(float)
        self.iv_raw = np.where(np.isfinite(iv) & (iv > 0), iv, np.nan)

        self.has_liquidity = "oi" in opt or "volume" in opt
        self.oi = pd.to_numeric(opt["oi"], errors="coerce").values.astype(float) if "oi" in opt else np.full(n, np.nan)
        self.volume = (
            pd.to_numeric(opt["volume"], errors="coerce").values.astype(float) if "volume" in opt else np.full(n, np.nan)
        )
        bid_col = next((c for c in ("bid", "bid_price") if c in opt), None)
        ask_col = next((c for c in ("ask", "ask_price") if c in opt), None)
        self.has_bid_ask = bool(bid_col and ask_col)
        if self.has_bid_ask:
            self.bid = pd.to_numeric(opt[bid_col], errors="coerce").values.astype(float)
            self.ask = pd.to_numeric(opt[ask_col], errors="coerce").values.astype(float)
        else:
            self.bid = np.full(n, np.nan)
            self.ask = np.full(n, np.nan)

        self.row_mult = (
            pd.to_numeric(opt["multiplier"], errors="coerce").fillna(self.m_opt).values.astype(float)
            if "multiplier" in opt else np.full(n, self.m_opt)
        )

        # Futures by day.
        fut = fut[fut["trade_date"].isin(self.date_idx)].sort_values(["trade_date", "contract_ym"])
        self.fut_frames: List[pd.DataFrame] = [None] * len(self.dates)  # type: ignore
        self.fut_px: List[Dict[str, float]] = [None] * len(self.dates)  # type: ignore
        fut_ym_sets: List[set] = [set()] * len(self.dates)
        for td_, g in fut.groupby("trade_date", sort=False):
            i = self.date_idx[td_]
            self.fut_frames[i] = g.reset_index(drop=True)
            self.fut_px[i] = dict(zip(g["wind_code"].astype(str), g["close"].astype(float)))
            fut_ym_sets[i] = set(g["contract_ym"])

        F = pd.to_numeric(opt["forward"], errors="coerce").values.astype(float)
        self.F = F.copy()

        # Day boundaries.
        counts = np.bincount(self.didx, minlength=len(self.dates))
        self.day_lo = np.concatenate([[0], np.cumsum(counts)[:-1]]).astype(np.int64)
        self.day_hi = np.cumsum(counts).astype(np.int64)

        # Chains.
        self.chains: List[Dict[str, Chain]] = [dict() for _ in self.dates]
        exp_change = np.ones(n, dtype=bool)
        if n > 1:
            exp_change[1:] = (self.didx[1:] != self.didx[:-1]) | (self.expiry[1:] != self.expiry[:-1])
        starts = np.flatnonzero(exp_change)
        ends = np.append(starts[1:], n)
        for lo, hi in zip(starts.tolist(), ends.tolist()):
            d = int(self.didx[lo])
            e = str(self.expiry[lo])
            fs = self.F[lo:hi]
            good = np.isfinite(fs) & (fs > 0)
            f0 = float(np.median(fs[good])) if good.any() else float(self.spot[d])
            self.F[lo:hi] = np.where(good, fs, f0)
            proxy = (ym_from_expiry(e) not in fut_ym_sets[d]) or not good.any()
            self.chains[d][e] = Chain(e, lo, hi, f0, float(self.days[lo]), float(self.r[lo]), fwd_proxy=proxy)

        self._precompute_greeks()
        self._build_chains()

        # (day, contract) lookup.
        self._stride = len(self.codes) + 1
        keys = self.didx * self._stride + self.cid
        self._order = np.argsort(keys, kind="stable")
        self._keys = keys[self._order]

        last_exp = max(str(self.expiry.max()), max(self.fut_expiry.values(), default=self.dates[-1]))
        until = (pd.Timestamp(last_exp) + pd.Timedelta(days=10)).strftime("%Y-%m-%d")
        self.calendar = Calendar(extend_business_days(self.dates, until), data_end=self.dates[-1])
        self._liquidity: Dict[int, np.ndarray] = {}
        self._ranked: Dict[Any, Any] = {}
        self._order_by_cid = np.lexsort((self.didx, self.cid))

    def _precompute_greeks(self) -> None:
        F, K, days, r, C, px, iv = self.F, self.K, self.days, self.r, self.is_call, self.px, self.iv_raw
        q = np.zeros(self.n_rows, dtype=np.int16)
        q[~np.isfinite(px)] |= Q_NO_QUOTE
        no_iv = ~np.isfinite(iv)
        q[no_iv] |= Q_NO_IV
        intr = pricing.discounted_intrinsic(F, K, days, r, C)
        with np.errstate(invalid="ignore"):
            q[px < intr - 1e-9] |= Q_BELOW_INTRINSIC
            model = pricing.price(F, K, days, np.where(no_iv, 0.2, iv), r, C)
            tol = np.maximum(REPRICE_TOL_ABS, REPRICE_TOL_REL * px)
            q[~no_iv & (np.abs(model - px) > tol)] |= Q_REPRICE
            q[iv > IV_HARD_MAX] |= Q_IV_RANGE
        self.quality = q

        # Usable IV for marking Greeks: quoted IV if consistent, else re-invert.
        needs = no_iv & np.isfinite(px) & ((q & Q_BELOW_INTRINSIC) == 0)
        use = iv.copy()
        if needs.any():
            use[needs] = pricing.implied_vol(px[needs], F[needs], K[needs], days[needs], r[needs], C[needs])
        self.iv = use
        self.reliable = (q & (Q_NO_QUOTE | Q_NO_IV | Q_BELOW_INTRINSIC | Q_REPRICE | Q_IV_RANGE)) == 0

        has = np.isfinite(use) & (use <= IV_HARD_MAX)
        g = pricing.greeks(F, K, np.maximum(days, 0.0), np.where(has, use, 0.2), r, C)
        self.delta, self.gamma, self.vega, self.theta = (g[k].copy() for k in ("delta", "gamma", "vega", "theta"))
        bad = (
            ~np.isfinite(self.delta) | (np.abs(self.delta) > 1.0 + 1e-9)
            | ~np.isfinite(self.gamma) | (self.gamma < 0)
            | ~np.isfinite(self.vega) | (self.vega < 0)
            | ~np.isfinite(self.theta)
        )
        self.quality[bad] |= Q_GREEKS
        self.reliable &= ~bad

    def _build_chains(self) -> None:
        from engine.hom_research.moments import delta_k, fit_smile

        for d, chains in enumerate(self.chains):
            for ch in chains.values():
                lo, hi = ch.lo, ch.hi
                if ch.fwd_proxy:
                    self.quality[lo:hi] |= Q_FWD_PROXY
                K = self.K[lo:hi]
                C = self.is_call[lo:hi]
                otm = np.where(C, K >= ch.forward, K < ch.forward)
                rel = np.flatnonzero(otm & self.reliable[lo:hi])
                rows = rel + lo
                if rows.size:
                    _, first = np.unique(self.K[rows], return_index=True)
                    rows = rows[first]
                ch.otm_rows = rows
                ch.delta_k = delta_k(self.K[rows])
                ch.atm_iv, ch.slope = fit_smile(self.K[rows], self.iv[lo:hi][rows - lo], ch.forward, ch.days)
                fallback = ch.atm_iv if np.isfinite(ch.atm_iv) else 0.2
                seg = slice(lo, hi)
                missing = ~(np.isfinite(self.iv[seg]) & (self.iv[seg] <= IV_HARD_MAX))
                if missing.any():
                    idx = np.flatnonzero(missing) + lo
                    self.iv[idx] = fallback
                    g = pricing.greeks(self.F[idx], self.K[idx], self.days[idx], self.iv[idx], self.r[idx],
                                       self.is_call[idx])
                    self.delta[idx], self.gamma[idx] = g["delta"], g["gamma"]
                    self.vega[idx], self.theta[idx] = g["vega"], g["theta"]

    def lookup(self, d: int, cids: np.ndarray) -> np.ndarray:
        """Row of each contract on day d, or -1 when it has no row."""
        cids = np.asarray(cids, dtype=np.int64)
        if cids.size == 0:
            return np.zeros(0, dtype=np.int64)
        key = d * self._stride + cids
        pos = np.minimum(np.searchsorted(self._keys, key), len(self._keys) - 1)
        found = self._keys[pos] == key
        return np.where(found, self._order[pos], -1)

    def avg_volume(self, window: int) -> np.ndarray:
        """Trailing mean volume over the contract's last ``window`` prints, today included."""
        hit = self._liquidity.get(window)
        if hit is not None:
            return hit
        o = self._order_by_cid
        cid = self.cid[o]
        v = np.nan_to_num(self.volume[o])
        cs = np.concatenate([[0.0], np.cumsum(v)])
        pos = np.arange(len(o))
        start_grp = np.zeros(len(o), dtype=np.int64)
        new = np.ones(len(o), dtype=bool)
        new[1:] = cid[1:] != cid[:-1]
        start_grp = np.maximum.accumulate(np.where(new, pos, 0))
        lo = np.maximum(pos - window + 1, start_grp)
        mean = (cs[pos + 1] - cs[lo]) / (pos + 1 - lo)
        out = np.empty_like(mean)
        out[o] = mean
        self._liquidity[window] = out
        return out

    def ranked_futures(self, d: int, cal: Calendar, n_roll: int) -> Tuple[Optional[str], float, Tuple[str, ...]]:
        key = (id(cal), d, n_roll)
        hit = self._ranked.get(key)
        if hit is not None:
            return hit
        frame = self.fut_frames[d]
        today = self.dates[d]
        exps = [self.fut_expiry.get(str(c), today) for c in frame["wind_code"]]
        upto = max(exps + [today])
        ranked = ranked_hedge_futures(frame, self.fut_root, today, cal.window(today, upto), self.fut_expiry, n_roll)
        if ranked is None or ranked.empty:
            res: Tuple[Optional[str], float, Tuple[str, ...]] = (None, float("nan"), ())
        else:
            codes = tuple(str(c) for c in ranked["wind_code"])
            res = (codes[0], float(ranked["close"].iloc[0]), codes)
        self._ranked[key] = res
        return res

    def quality_summary(self, lo: int, hi: int) -> Dict[str, Any]:
        q = self.quality[lo:hi]
        out = {name: int(((q & bit) != 0).sum()) for bit, name in QUALITY_LABELS.items()}
        out["stale_iv"] = int(((q & (Q_BELOW_INTRINSIC | Q_REPRICE)) != 0).sum())
        out["rows"] = int(hi - lo)
        out["invalid_contracts_dropped"] = self.invalid_contracts
        if self.has_liquidity:
            v = self.volume[lo:hi]
            out["zero_volume"] = int((np.nan_to_num(v) <= 0).sum())
        return out


_MEM: Dict[Tuple[str, str], MarketData] = {}
_LOCK = threading.Lock()


def _sources() -> Dict[str, Path]:
    out = {"db": data_paths.cffex_vol()}
    spot = data_paths.index_spot()
    if spot is None:
        raise FileNotFoundError("index_spot.parquet not found")
    out["spot"] = spot
    oi = data_paths.resolve_any(["cffex_option_oi.parquet", "option_oi.parquet"])
    if oi is not None:
        out["oi"] = oi
    elif _on_cloud_run():
        raise FileNotFoundError("cffex_option_oi.parquet not found")
    return out


def source_fingerprint() -> str:
    parts = [ENGINE_VERSION, "mkt2", str(Path(__file__).stat().st_mtime_ns)]
    for k, p in _sources().items():
        st = p.stat()
        parts.append(f"{k}:{p.name}:{st.st_size}:{st.st_mtime_ns}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def load_frames(universe: str) -> Tuple[pd.DataFrame, pd.Series, pd.DataFrame]:
    cfg = VOL_RV_UNIVERSES[universe]
    product = cfg["product"]
    src = _sources()
    conn = sqlite3.connect(f"file:{src['db']}?mode=ro", uri=True)
    try:
        opt = pd.read_sql(
            "SELECT trade_date, wind_code, expiry, ttm, strike, cp, forward, mid_price, iv, r"
            " FROM option_iv WHERE product=?",
            conn, params=(product,),
        )
        fut = pd.read_sql(
            "SELECT trade_date, wind_code, contract_ym, close, settle, oi, volume FROM futures_eod"
            " WHERE product=? AND close IS NOT NULL AND close > 0 ORDER BY trade_date, contract_ym",
            conn, params=(product,),
        )
    finally:
        conn.close()
    if "oi" in src:
        oi = pd.read_parquet(src["oi"], filters=[("product", "==", product)])
        oi = oi[["trade_date", "wind_code", "oi", "volume"]].copy()
        oi["trade_date"] = oi["trade_date"].astype(str).str[:10]
        oi = oi.drop_duplicates(["trade_date", "wind_code"], keep="last")
        opt["trade_date"] = opt["trade_date"].astype(str).str[:10]
        opt = opt.merge(oi, on=["trade_date", "wind_code"], how="left")
    sp = pd.read_parquet(src["spot"])
    sp = sp[sp["wind_code"] == cfg["spot_code"]]
    spot = pd.Series(sp["close"].astype(float).values, index=sp["trade_date"].astype(str).str[:10].values)
    return opt, spot.sort_index(), fut


def _on_cloud_run() -> bool:
    return bool(os.environ.get("K_SERVICE"))


def trim_caches() -> None:
    """Drop per-config memo tables that accumulate on cached panels."""
    with _LOCK:
        for mkt in _MEM.values():
            ref = getattr(mkt, "_ref_cache", None)
            if ref is not None and len(ref) > 2:
                ref.clear()
            if len(mkt._liquidity) > 2:
                mkt._liquidity.clear()
            if len(mkt._ranked) > 4 * len(mkt.dates):
                mkt._ranked.clear()
            for chains in mkt.chains:
                for ch in chains.values():
                    if len(ch.cache) > 4:
                        ch.cache.clear()


def clear_memory() -> None:
    with _LOCK:
        _MEM.clear()


def load_market(universe: str = "300", *, use_disk_cache: bool = True) -> MarketData:
    cloud = _on_cloud_run()
    if cloud:
        # The Cloud Run filesystem is held in memory.
        use_disk_cache = False
    fp = source_fingerprint()
    key = (universe, fp)
    with _LOCK:
        hit = _MEM.get(key)
        if hit is not None:
            _MEM[key] = _MEM.pop(key)
            return hit
        if cloud:
            while len(_MEM) >= 2:
                _MEM.pop(next(iter(_MEM)))
        path = CACHE_DIR / f"market_{universe}_{fp}.pkl"
        mkt: Optional[MarketData] = None
        if use_disk_cache and path.exists():
            try:
                with path.open("rb") as fh:
                    mkt = pickle.load(fh)
            except Exception:
                mkt = None
        if mkt is None:
            opt, spot, fut = load_frames(universe)
            mkt = MarketData(universe, opt, spot, fut, source=f"cffex:{fp}")
            del opt, spot, fut
            if use_disk_cache:
                root = CACHE_DIR.parent
                root.mkdir(parents=True, exist_ok=True)
                ignore = root / ".gitignore"
                if not ignore.exists():
                    ignore.write_text("*\n")
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                for old in CACHE_DIR.glob(f"market_{universe}_*.pkl"):
                    old.unlink(missing_ok=True)
                tmp = path.with_suffix(".tmp")
                with tmp.open("wb") as fh:
                    pickle.dump(mkt, fh, protocol=pickle.HIGHEST_PROTOCOL)
                tmp.replace(path)
        mkt._ranked = {}
        _MEM.clear() if len(_MEM) >= 3 else None
        _MEM[key] = mkt
        return mkt
