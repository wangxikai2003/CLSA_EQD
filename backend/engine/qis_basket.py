"""QIS Basket: combine calendar-vol sub-indices / strategies via risk parity.

Methods
-------
- vol_rp: inverse-volatility risk parity, then lever to target vol
- cvar_rp: inverse historical CVaR risk parity, then lever to target vol
  (CVaR used both for weights and for the risk scale when scaling)

Weights are estimated on a trailing lookback window and applied starting the
next rebalance date (no look-ahead). Between rebalances weights are held
constant (buy-and-hold on daily returns with fixed mix).
"""
from __future__ import annotations

import json
import math
from datetime import timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

ANN = 252
DEFAULT_METHOD = "vol_rp"
METHODS = ("vol_rp", "cvar_rp")
DEFAULT_TARGET_VOL = 0.10
DEFAULT_CVAR_ALPHA = 0.05
DEFAULT_LOOKBACK = 63
DEFAULT_REBALANCE = 21
# Default Basket: CSI300/1000 OTM4 (λ=0.3 L∈[0.1,0.4]) + AU/SC ATM Balanced.
DEFAULT_MEMBERS = (
    "vrv4:300:balanced",
    "vrv4:1000:balanced",
    "vrv:AU:balanced",
    "vrv:SC:balanced",
)
DEFAULT_VRV_TILT = "balanced"
CARRY_MEMBER_ID = "carry:cross:na"

# Calendar-vol legs (sub-indices + Regime strategy).
BASKET_SIGNAL_CHOICES = ("quantile", "garch_z", "regime2")
BASKET_SIGNAL_LABELS = {
    "quantile": "Quantile",
    "garch_z": "GARCH-z",
    "regime2": "Regime",
}
# Member kinds: cal = Calendar Vol, vrv = Vol RV ATM, vrv4 = Vol RV OTM4 calls, carry = Cross Carry.
BASKET_MEMBER_KINDS = ("cal", "vrv", "vrv4", "carry")


def normalize_method(method: str) -> str:
    key = str(method or DEFAULT_METHOD).strip().lower().replace("-", "_")
    aliases = {
        "vol": "vol_rp",
        "rp": "vol_rp",
        "risk_parity": "vol_rp",
        "volatility": "vol_rp",
        "cvar": "cvar_rp",
        "cvar_risk_parity": "cvar_rp",
        "cvarparity": "cvar_rp",
    }
    key = aliases.get(key, key)
    if key not in METHODS:
        raise ValueError(f"unknown basket method {method!r}; choose {list(METHODS)}")
    return key


def member_id(universe: str, signal_mode: str) -> str:
    return f"cal:{universe}:{signal_mode}"


def vrv_member_id(universe: str, tilt: str = DEFAULT_VRV_TILT) -> str:
    return f"vrv:{universe}:{tilt or DEFAULT_VRV_TILT}"


def vrv4_member_id(universe: str, tilt: str = DEFAULT_VRV_TILT) -> str:
    """Vol RV OTM4 short calls (equal N/4) — distinct basket sub-index from ATM vrv:."""
    return f"vrv4:{universe}:{tilt or DEFAULT_VRV_TILT}"


def parse_member_id(mid: str) -> Tuple[str, str, str]:
    """Return (kind, universe_or_key, signal_or_tilt).

    Formats
    -------
    - cal:<universe>:<signal>   e.g. cal:300:quantile
    - vrv:<universe>:<tilt>     e.g. vrv:AU:balanced  (ATM short book)
    - vrv4:<universe>:<tilt>    e.g. vrv4:300:balanced (OTM4 short calls)
    - carry:cross:na            Cross Calendar Carry
    """
    parts = str(mid).strip().split(":")
    if len(parts) != 3:
        raise ValueError(
            f"unsupported basket member {mid!r}; "
            "expected cal:<uni>:<signal> | vrv:<uni>:<tilt> | vrv4:<uni>:<tilt> | carry:cross:na"
        )
    kind, a, b = parts[0].lower(), parts[1], parts[2]
    if kind not in BASKET_MEMBER_KINDS:
        raise ValueError(f"unknown member kind {kind!r} in {mid!r}")
    if kind == "carry":
        if a.lower() not in ("cross", "cross_calendar_carry", "xcal"):
            raise ValueError(f"unsupported carry member {mid!r}")
        return "carry", "cross", "na"
    if kind in ("vrv", "vrv4"):
        if not a:
            raise ValueError(f"{kind} member missing universe: {mid!r}")
        return kind, a, (b or DEFAULT_VRV_TILT).lower()
    # cal
    if a not in ("50", "300", "1000") and a not in BASKET_SIGNAL_CHOICES:
        # allow any calendar UNIVERSES key; validated at load
        pass
    if b not in BASKET_SIGNAL_CHOICES:
        raise ValueError(
            f"unknown calendar signal {b!r} in {mid!r}; choose {list(BASKET_SIGNAL_CHOICES)}"
        )
    return "cal", a, b


def parse_members(raw: Optional[str | Sequence[str]]) -> List[str]:
    if raw is None:
        return list(DEFAULT_MEMBERS)
    if isinstance(raw, str):
        items = [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]
    else:
        items = [str(x).strip() for x in raw if str(x).strip()]
    if not items:
        raise ValueError("basket members empty")
    out: List[str] = []
    seen = set()
    for m in items:
        kind, a, b = parse_member_id(m)
        if kind == "carry":
            norm = CARRY_MEMBER_ID
        elif kind == "vrv":
            norm = vrv_member_id(a, b)
        elif kind == "vrv4":
            norm = vrv4_member_id(a, b)
        else:
            norm = member_id(a, b)
        if norm not in seen:
            out.append(norm)
            seen.add(norm)
    if len(out) < 2:
        raise ValueError("basket needs at least 2 members")
    return out


def member_label(mid: str) -> str:
    kind, a, b = parse_member_id(mid)
    if kind == "carry":
        return "Cross Calendar Carry"
    if kind in ("vrv", "vrv4"):
        try:
            from engine.csi300_vol_rv_strategy import VOL_RV_UNIVERSES, normalize_universe

            u = normalize_universe(a)
            lab = VOL_RV_UNIVERSES[u].get("label", u)
        except Exception:
            lab = a
        tilt = b if b != DEFAULT_VRV_TILT else ""
        prefix = "Vol RV OTM4" if kind == "vrv4" else "Vol RV"
        return f"{prefix} {lab}" + (f" ({tilt})" if tilt else "")
    # cal
    try:
        from engine.calendar_vol_strategy import UNIVERSES

        uni_lab = UNIVERSES.get(a, {}).get("index_name", a)
    except Exception:
        uni_lab = a
    return f"{uni_lab} {BASKET_SIGNAL_LABELS.get(b, b)}"


CARRY_DEFAULTS = {
    "open_every_n": 1,
    "n_roll": 2,
    "daily_budget_frac": 1.0 / 21.0,
    "short_min_dte": 5,
}
CAL_DEFAULTS = {
    "z_window": 252,
    "tenor_pair": "3M-6M",
    "side_mode": "both",
    "spread_mode": "iv",
    "stop_loss": False,
}
VRV_FEE_DEFAULTS = {
    "option_fee_pct": 0.0,
    "option_slippage_pct": 0.0,
    "futures_fee_pct": 0.0,
    "futures_slippage_pct": 0.0,
    "fix_tc": 0.0,
    "use_vol_bump_tc": False,
}


def _as_float(v: Any, default: float) -> float:
    if v is None or v == "":
        return float(default)
    return float(v)


def _as_int(v: Any, default: int) -> int:
    if v is None or v == "":
        return int(default)
    return int(v)


def _as_bool(v: Any, default: bool = False) -> bool:
    if v is None or v == "":
        return bool(default)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def resolved_vol_rv_params(
    tilt: str,
    short_strike_mode: str,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fill Vol RV member knobs; omitted values stay on the catalog defaults."""
    from engine.csi300_vol_rv_strategy import (
        normalize_book_mode,
        normalize_short_structure,
        normalize_tilt,
        vol_rv_leverage_defaults,
    )

    p = params or {}
    t = normalize_tilt(tilt)
    lam0, lo0, hi0 = vol_rv_leverage_defaults(t, short_strike_mode)
    book = p.get("book_mode")
    return {
        "lambda_tilt": _as_float(p.get("lambda_tilt"), lam0),
        "l_min": _as_float(p.get("l_min"), lo0),
        "l_max": _as_float(p.get("l_max"), hi0),
        "book_mode": normalize_book_mode(book, t) if book not in (None, "") else normalize_book_mode(None, t),
        "short_structure": normalize_short_structure(p.get("short_structure")),
        "target_otm_delta": _as_float(p.get("target_otm_delta"), 0.15),
        "long_delta_threshold": _as_float(p.get("long_delta_threshold"), 0.0),
        "option_fee_pct": _as_float(p.get("option_fee_pct"), 0.0),
        "option_slippage_pct": _as_float(p.get("option_slippage_pct"), 0.0),
        "futures_fee_pct": _as_float(p.get("futures_fee_pct"), 0.0),
        "futures_slippage_pct": _as_float(p.get("futures_slippage_pct"), 0.0),
        "fix_tc": _as_float(p.get("fix_tc"), 0.0),
        "use_vol_bump_tc": _as_bool(p.get("use_vol_bump_tc"), False),
    }


def resolved_calendar_params(
    params: Optional[Dict[str, Any]] = None,
    *,
    z_window: int = 252,
    tenor_pair: str = "3M-6M",
    side_mode: str = "both",
    spread_mode: str = "iv",
) -> Dict[str, Any]:
    from engine.calendar_vol_strategy import (
        normalize_side_mode,
        normalize_spread_mode,
        normalize_tenor_pair,
    )

    p = params or {}
    return {
        "z_window": _as_int(p.get("z_window"), z_window),
        "tenor_pair": normalize_tenor_pair(str(p.get("tenor_pair") or tenor_pair)),
        "side_mode": normalize_side_mode(str(p.get("side_mode") or side_mode)),
        "spread_mode": normalize_spread_mode(str(p.get("spread_mode") or spread_mode)),
        "stop_loss": _as_bool(p.get("stop_loss"), False),
    }


def resolved_carry_params(params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    p = params or {}
    return {
        "open_every_n": _as_int(p.get("open_every_n"), CARRY_DEFAULTS["open_every_n"]),
        "n_roll": _as_int(p.get("n_roll"), CARRY_DEFAULTS["n_roll"]),
        "daily_budget_frac": _as_float(p.get("daily_budget_frac"), CARRY_DEFAULTS["daily_budget_frac"]),
        "short_min_dte": _as_int(p.get("short_min_dte"), CARRY_DEFAULTS["short_min_dte"]),
    }


def vol_rv_member_signal_mode(
    universe: str,
    tilt: str,
    short_strike_mode: str,
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Vol RV fingerprint used by Basket member loads and the Basket cache key."""
    from engine.csi300_vol_rv_strategy import (
        normalize_short_strike_mode,
        normalize_tilt,
        normalize_universe,
        vol_rv_cache_sig,
    )

    uni = normalize_universe(universe)
    t = normalize_tilt(tilt)
    sk = normalize_short_strike_mode(short_strike_mode)
    knobs = resolved_vol_rv_params(t, sk, params)
    return vol_rv_cache_sig(
        t,
        knobs["target_otm_delta"],
        knobs["long_delta_threshold"],
        "eod_close",
        knobs["lambda_tilt"],
        knobs["l_min"],
        knobs["l_max"],
        uni,
        knobs["book_mode"],
        knobs["short_structure"],
        sk,
        ablation=True,
        option_fee_pct=knobs["option_fee_pct"],
        option_slippage_pct=knobs["option_slippage_pct"],
        futures_fee_pct=knobs["futures_fee_pct"],
        futures_slippage_pct=knobs["futures_slippage_pct"],
        fix_tc=knobs["fix_tc"],
        use_vol_bump_tc=knobs["use_vol_bump_tc"],
    )


def member_engine_fingerprint(
    mid: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    z_window: int = 252,
    tenor_pair: str = "3M-6M",
    side_mode: str = "both",
    spread_mode: str = "iv",
) -> str:
    """Engine fingerprint of one Basket member, so a member default change misses Basket cache."""
    kind, a, b = parse_member_id(mid)
    if kind == "vrv":
        return vol_rv_member_signal_mode(a, b, "atm", params)
    if kind == "vrv4":
        return vol_rv_member_signal_mode(a, b, "otm4", params)
    if kind == "carry":
        from api.v1 import qis_results_store as qrs

        knobs = resolved_carry_params(params)
        return qrs.cost_sig(
            2e-4,
            0.0023 / 100.0,
            open_every_n=knobs["open_every_n"],
            n_roll=knobs["n_roll"],
            budget_frac=knobs["daily_budget_frac"],
            short_min_dte=knobs["short_min_dte"],
        )
    knobs = resolved_calendar_params(
        params, z_window=z_window, tenor_pair=tenor_pair, side_mode=side_mode, spread_mode=spread_mode
    )
    base = f"cal:{b}"
    if (
        knobs["z_window"] == int(z_window)
        and knobs["tenor_pair"] == tenor_pair
        and knobs["side_mode"] == side_mode
        and knobs["spread_mode"] == spread_mode
        and not knobs["stop_loss"]
        and not params
    ):
        return base
    return (
        f"{base}|z{knobs['z_window']}|tp{knobs['tenor_pair']}|sm{knobs['side_mode']}"
        f"|sp{knobs['spread_mode']}|stop{int(knobs['stop_loss'])}"
    )


def _unique_member_key(base: str, used: set) -> str:
    key = base
    n = 2
    while key in used:
        key = f"{base}#{n}"
        n += 1
    used.add(key)
    return key


def parse_member_specs(
    raw: Optional[Union[str, Sequence[Any]]] = None,
    *,
    members: Optional[str | Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Normalize basket members into [{key, id, params}].

    Accepts the legacy comma-separated member ids, or a JSON list of
    ``{id, params}`` specs. Duplicate ids stay distinct via ``key``.
    """
    items: List[Any]
    if raw is None or raw == "":
        if members is None:
            items = list(DEFAULT_MEMBERS)
        else:
            items = list(parse_members(members))
    elif isinstance(raw, str):
        text = raw.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as e:
                raise ValueError(f"basket_specs is not valid JSON: {e}") from e
            if not isinstance(parsed, list):
                raise ValueError("basket_specs must be a JSON list")
            items = parsed
        else:
            items = list(parse_members(text))
    else:
        items = list(raw)

    if not items:
        raise ValueError("basket members empty")

    specs: List[Dict[str, Any]] = []
    used: set = set()
    for item in items:
        params: Dict[str, Any] = {}
        if isinstance(item, str):
            mid = item
        elif isinstance(item, dict):
            mid = str(item.get("id") or item.get("member_id") or "").strip()
            raw_params = item.get("params") or {}
            if raw_params and not isinstance(raw_params, dict):
                raise ValueError(f"member params must be an object: {mid}")
            params = dict(raw_params)
        else:
            raise ValueError(f"unsupported basket member spec {item!r}")
        kind, a, b = parse_member_id(mid)
        if kind == "carry":
            norm = CARRY_MEMBER_ID
        elif kind == "vrv":
            norm = vrv_member_id(a, b)
        elif kind == "vrv4":
            norm = vrv4_member_id(a, b)
        else:
            norm = member_id(a, b)
        key = _unique_member_key(norm, used)
        specs.append({"key": key, "id": norm, "params": params})
    if len(specs) < 2:
        raise ValueError("basket needs at least 2 members")
    return specs


def spec_label(spec: Dict[str, Any]) -> str:
    """Human label, with a short param hint when the member is off its defaults."""
    mid = str(spec.get("id") or "")
    base = member_label(mid)
    params = spec.get("params") or {}
    kind, a, b = parse_member_id(mid)
    bits: List[str] = []
    if kind in ("vrv", "vrv4"):
        knobs = resolved_vol_rv_params(b, "otm4" if kind == "vrv4" else "atm", params)
        dlam, dlo, dhi = __import__(
            "engine.csi300_vol_rv_strategy", fromlist=["vol_rv_leverage_defaults"]
        ).vol_rv_leverage_defaults(b, "otm4" if kind == "vrv4" else "atm")
        if (
            abs(knobs["lambda_tilt"] - dlam) > 1e-9
            or abs(knobs["l_min"] - dlo) > 1e-9
            or abs(knobs["l_max"] - dhi) > 1e-9
        ):
            bits.append(f"λ{knobs['lambda_tilt']:g} L{knobs['l_min']:g}-{knobs['l_max']:g}")
        if knobs["book_mode"] and params.get("book_mode"):
            bits.append(str(knobs["book_mode"]))
    elif kind == "carry":
        knobs = resolved_carry_params(params)
        if knobs != resolved_carry_params({}):
            bits.append(
                f"oe{knobs['open_every_n']}/nr{knobs['n_roll']}/dte{knobs['short_min_dte']}"
            )
    elif kind == "cal" and params:
        knobs = resolved_calendar_params(params)
        bits.append(f"{knobs['tenor_pair']} {knobs['side_mode']}")
    key = str(spec.get("key") or mid)
    suffix = f" ({', '.join(bits)})" if bits else ""
    if key != mid:
        suffix = f"{suffix} [{key}]" if suffix else f" [{key}]"
    return f"{base}{suffix}"


def basket_cache_sig(
    method: str,
    target_vol: float,
    cvar_alpha: float,
    lookback: int,
    rebalance: int,
    members: Sequence[str],
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    specs: Optional[Sequence[Dict[str, Any]]] = None,
    z_window: int = 252,
) -> str:
    if specs is None:
        specs = [{"key": m, "id": m, "params": {}} for m in members]
    mem = "+".join(str(s.get("key") or s.get("id")) for s in specs)
    member_fp = "+".join(
        member_engine_fingerprint(
            str(s["id"]),
            s.get("params") or {},
            z_window=z_window,
            tenor_pair=tenor_pair,
            side_mode=side_mode,
            spread_mode=spread_mode,
        )
        for s in specs
    )
    return (
        f"basket|{method}|tv{float(target_vol):.4g}|a{float(cvar_alpha):.4g}"
        f"|lb{int(lookback)}|rb{int(rebalance)}|m={mem}"
        f"|tp{tenor_pair}|sm{side_mode}|sp{spread_mode}|mf={member_fp}"
    )


def nav_series_from_payload(payload: Dict[str, Any]) -> pd.Series:
    """Prefer full daily NAV; chart `nav` may be downsampled (~800 pts) and
    misaligned across members with different start dates / step offsets."""
    rows = payload.get("nav_daily") or payload.get("nav") or []
    if not rows:
        return pd.Series(dtype=float)
    return pd.Series(
        {str(r["d"]): float(r["nav"]) for r in rows if r.get("d") is not None and r.get("nav") is not None}
    ).sort_index()


def align_member_navs(navs: Dict[str, pd.Series]) -> pd.DataFrame:
    """Union calendar + forward-fill for true holiday mismatches.

    After each leg has started, missing days (other market closed) keep the
    prior NAV so pct_change is 0 — standard multi-calendar portfolio treatment.
    """
    if not navs:
        return pd.DataFrame()
    df = pd.DataFrame(navs).sort_index()
    starts = [df[c].first_valid_index() for c in df.columns]
    starts = [s for s in starts if s is not None]
    if not starts:
        return pd.DataFrame()
    start = max(starts)
    aligned = df.loc[start:].ffill().dropna(how="any")
    return aligned


def _asset_vol(rets: pd.Series) -> float:
    r = rets.dropna()
    if len(r) < 5:
        return float("nan")
    return float(r.std(ddof=1) * math.sqrt(ANN))


def _asset_cvar(rets: pd.Series, alpha: float) -> float:
    """Historical left-tail CVaR as a positive loss number (higher = riskier)."""
    r = rets.dropna().astype(float)
    if len(r) < 10:
        return float("nan")
    a = float(alpha)
    if not (0.0 < a < 0.5):
        a = DEFAULT_CVAR_ALPHA
    q = float(np.quantile(r.to_numpy(), a))
    tail = r[r <= q]
    if tail.empty:
        return abs(q)
    # Expected shortfall of losses
    return float(-tail.mean())


def _inverse_risk_weights(risk: np.ndarray) -> np.ndarray:
    r = np.asarray(risk, dtype=float)
    r = np.where(np.isfinite(r) & (r > 1e-12), r, np.nan)
    if not np.isfinite(r).any():
        n = len(r)
        return np.ones(n) / n
    inv = 1.0 / r
    inv = np.where(np.isfinite(inv), inv, 0.0)
    s = inv.sum()
    if s <= 0:
        n = len(r)
        return np.ones(n) / n
    return inv / s


def _port_vol(w: np.ndarray, cov: np.ndarray) -> float:
    v = float(w @ cov @ w)
    return math.sqrt(max(v, 0.0) * ANN)


def _port_cvar(w: np.ndarray, ret_mat: np.ndarray, alpha: float) -> float:
    pr = ret_mat @ w
    if pr.size < 10:
        return float("nan")
    a = float(alpha) if 0.0 < float(alpha) < 0.5 else DEFAULT_CVAR_ALPHA
    q = float(np.quantile(pr, a))
    tail = pr[pr <= q]
    if tail.size == 0:
        return abs(q)
    return float(-tail.mean())


def estimate_weights(
    window: pd.DataFrame,
    method: str,
    cvar_alpha: float,
) -> np.ndarray:
    """Unlevered positive weights summing to 1 on the lookback window."""
    cols = list(window.columns)
    n = len(cols)
    if n == 0:
        return np.array([])
    if window.dropna(how="any").shape[0] < max(10, n + 2):
        return np.ones(n) / n

    if method == "cvar_rp":
        risks = np.array([_asset_cvar(window[c], cvar_alpha) for c in cols], dtype=float)
        return _inverse_risk_weights(risks)

    # vol_rp
    risks = np.array([_asset_vol(window[c]) for c in cols], dtype=float)
    return _inverse_risk_weights(risks)


def scale_to_target(
    w: np.ndarray,
    window: pd.DataFrame,
    method: str,
    target_vol: float,
    cvar_alpha: float,
) -> Tuple[np.ndarray, float, float]:
    """Return (levered weights, gross leverage, realized risk used for scale)."""
    clean = window.dropna(how="any")
    if clean.shape[0] < 10 or w.size == 0:
        return w, 1.0, float("nan")
    mat = clean.to_numpy(dtype=float)
    if method == "cvar_rp":
        risk = _port_cvar(w, mat, cvar_alpha)
        # Map CVaR target ≈ target_vol * k; use Gaussian ES factor for α=5% ≈ 2.06 σ
        # so target_cvar ≈ target_vol / sqrt(252) * φ(z)/α  daily… Simpler: scale by
        # annualized vol proxy: treat CVaR*sqrt(252) like a vol-ish number.
        risk_ann = risk * math.sqrt(ANN) if risk == risk else float("nan")
    else:
        cov = np.cov(mat, rowvar=False, ddof=1)
        if cov.ndim == 0:
            cov = np.array([[float(cov)]])
        risk_ann = _port_vol(w, cov)

    if not (risk_ann == risk_ann) or risk_ann <= 1e-8:
        return w, 1.0, risk_ann
    lev = float(target_vol) / risk_ann
    # Cap extreme leverage
    lev = float(max(0.05, min(lev, 5.0)))
    return w * lev, lev, risk_ann


def build_basket_returns(
    rets: pd.DataFrame,
    method: str = DEFAULT_METHOD,
    target_vol: float = DEFAULT_TARGET_VOL,
    cvar_alpha: float = DEFAULT_CVAR_ALPHA,
    lookback: int = DEFAULT_LOOKBACK,
    rebalance: int = DEFAULT_REBALANCE,
) -> Tuple[pd.Series, pd.DataFrame, pd.DataFrame]:
    """Walk-forward basket.

    Returns
    -------
    basket_ret : daily portfolio return (aligned to rets.index[lookback:])
    weights : DataFrame of levered weights on each date
    meta : DataFrame with leverage / risk columns on rebalance dates
    """
    method = normalize_method(method)
    rets = rets.sort_index().astype(float)
    cols = list(rets.columns)
    n = len(cols)
    lb = max(20, int(lookback))
    rb = max(1, int(rebalance))
    if len(rets) <= lb + 2:
        raise ValueError(f"insufficient overlapping history ({len(rets)}d) for lookback={lb}")

    w_hist = pd.DataFrame(index=rets.index, columns=cols, dtype=float)
    meta_rows: List[Dict[str, Any]] = []
    cur_w = np.ones(n) / n
    cur_lev = 1.0
    next_rebalance_i = lb

    for i in range(lb, len(rets)):
        if i == next_rebalance_i or i == lb:
            window = rets.iloc[i - lb : i]
            raw_w = estimate_weights(window, method, cvar_alpha)
            lev_w, lev, risk_ann = scale_to_target(raw_w, window, method, target_vol, cvar_alpha)
            cur_w = lev_w
            cur_lev = lev
            next_rebalance_i = i + rb
            meta_rows.append(
                {
                    "d": str(rets.index[i]),
                    "leverage": round(float(cur_lev), 4),
                    "risk_ann": None if risk_ann != risk_ann else round(float(risk_ann), 6),
                    **{c: round(float(cur_w[j]), 6) for j, c in enumerate(cols)},
                }
            )
        w_hist.iloc[i] = cur_w

    # Apply previous close weights to today's return (weights set at i use returns[i])
    aligned = w_hist.iloc[lb:].copy()
    r_slice = rets.iloc[lb:]
    port = (aligned.to_numpy(dtype=float) * r_slice.to_numpy(dtype=float)).sum(axis=1)
    basket_ret = pd.Series(port, index=r_slice.index, name="basket")
    return basket_ret, aligned, pd.DataFrame(meta_rows)


def _window_metrics(nav: pd.Series, daily_ret: pd.Series) -> Dict[str, Any]:
    if len(nav) < 2:
        return {
            "n_days": int(len(nav)),
            "ann_return": None,
            "ann_vol": None,
            "sharpe": None,
            "mdd": None,
            "mdd_vol": None,
            "pct_positive_months": None,
            "start": None,
            "end": None,
        }
    r = daily_ret.dropna()
    n = len(r)
    total = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    years = n / float(ANN)
    ann_ret = (1.0 + total) ** (1.0 / years) - 1.0 if years > 0 else float("nan")
    ann_vol = float(r.std(ddof=1) * math.sqrt(ANN)) if n > 1 else float("nan")
    sharpe = float(ann_ret / ann_vol) if ann_vol and ann_vol > 0 else float("nan")
    peak = nav.cummax()
    mdd = float((nav / peak - 1.0).min())
    mdd_vol = float(abs(mdd) / ann_vol) if ann_vol and ann_vol > 0 else float("nan")
    nav_i = nav.copy()
    nav_i.index = pd.to_datetime(nav_i.index)
    try:
        monthly = nav_i.resample("ME").last().dropna()
    except ValueError:
        monthly = nav_i.resample("M").last().dropna()
    mret = monthly.pct_change().dropna()
    pct_pos = float((mret > 0).mean() * 100.0) if len(mret) else float("nan")

    def _pct(x: Optional[float]) -> Optional[float]:
        if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
            return None
        return round(float(x), 6)

    return {
        "n_days": int(n),
        "ann_return": _pct(ann_ret),
        "ann_vol": _pct(ann_vol),
        "sharpe": _pct(sharpe),
        "mdd": _pct(mdd),
        "mdd_vol": _pct(mdd_vol),
        "pct_positive_months": _pct(pct_pos),
        "start": str(nav.index[0]),
        "end": str(nav.index[-1]),
    }


def _slice_from_end(
    nav: pd.Series, ret: pd.Series, years: Optional[float]
) -> Tuple[pd.Series, pd.Series]:
    if years is None:
        base = float(nav.iloc[0])
        return (nav / base if base else nav), ret
    end = pd.Timestamp(nav.index[-1])
    start = end - timedelta(days=int(years * 365.25))
    idx = pd.to_datetime(nav.index)
    ge = [i for i, t in enumerate(idx) if t >= start]
    if not ge:
        return nav.iloc[0:0], ret.iloc[0:0]
    i0 = ge[0]
    base = float(nav.iloc[i0])
    return (nav.iloc[i0:] / base if base else nav.iloc[i0:]), ret.iloc[i0:]


def _yearly_metrics(nav: pd.Series, daily_ret: pd.Series) -> List[Dict[str, Any]]:
    if len(nav) < 2:
        return []
    idx = pd.to_datetime(nav.index)
    years = sorted({int(t.year) for t in idx})
    out: List[Dict[str, Any]] = []
    for y in years:
        mask = pd.Series([int(t.year) == y for t in idx], index=nav.index)
        n = nav.loc[mask]
        r = daily_ret.reindex(n.index).dropna()
        if len(n) < 2:
            continue
        base = float(n.iloc[0])
        n_reb = n / base if base else n
        # daily_ret is already day-over-day on the same index as nav_mult
        r_use = daily_ret.loc[n.index].iloc[1:] if len(daily_ret.loc[n.index]) == len(n) else r
        m = _window_metrics(n_reb, r_use)
        m["year"] = y
        out.append(m)
    return out


def load_calendar_member_payload(
    universe: str,
    signal_mode: str,
    *,
    initial_nav: float,
    z_window: int,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    source_key: str,
    refresh: bool = False,
    stop_loss: bool = False,
) -> Dict[str, Any]:
    """Prefer SQLite/memory cache; otherwise run calendar-vol engine and persist."""
    from api.v1 import qis_results_store as qrs
    from engine.calendar_vol_strategy import (
        UNIVERSES,
        normalize_signal_mode,
        normalize_side_mode,
        normalize_spread_mode,
        normalize_tenor_pair,
        run_by_strategy_id,
    )

    if universe not in UNIVERSES:
        raise ValueError(f"unknown universe {universe!r}")
    strategy_id = UNIVERSES[universe]["strategy_id"]
    tp = normalize_tenor_pair(tenor_pair)
    sm = normalize_side_mode(side_mode)
    spm = normalize_spread_mode(spread_mode)
    sig = normalize_signal_mode(signal_mode)
    if stop_loss:
        sig = f"{sig}|stop"

    if not refresh:
        hit = qrs.get_cached(
            strategy_id,
            z_window,
            initial_nav,
            source_key,
            tenor_pair=tp,
            side_mode=sm,
            spread_mode=spm,
            signal_mode=sig,
        )
        if hit is not None:
            return hit

    payload = run_by_strategy_id(
        strategy_id,
        initial_nav,
        z_window=z_window,
        tenor_pair=tp,
        side_mode=sm,
        spread_mode=spm,
        signal_mode=normalize_signal_mode(signal_mode),
        stop_loss=bool(stop_loss),
    )
    qrs.put_cached(
        strategy_id,
        z_window,
        initial_nav,
        source_key,
        payload,
        tenor_pair=tp,
        side_mode=sm,
        spread_mode=spm,
        signal_mode=sig,
    )
    return payload


def load_vol_rv_member_payload(
    universe: str,
    tilt: str = DEFAULT_VRV_TILT,
    *,
    initial_nav: float,
    source_key: str,
    refresh: bool = False,
    short_strike_mode: str = "atm",
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Load one Vol RV asset NAV (ablation on, same cache as the Vol RV page).

    short_strike_mode: atm (legacy) | otm4 (four OTM calls, equal N/4).
    """
    from api.v1 import qis_results_store as qrs
    from engine.csi300_vol_rv_strategy import (
        CACHE_SIDE,
        CACHE_SPREAD,
        cache_tenor_for,
        normalize_short_strike_mode,
        normalize_tilt,
        normalize_universe,
        run_csi300_vol_rv,
    )

    uni = normalize_universe(universe)
    t = normalize_tilt(tilt)
    sk = normalize_short_strike_mode(short_strike_mode)
    cache_tenor = cache_tenor_for(uni)
    knobs = resolved_vol_rv_params(t, sk, params)
    hedger_mode = "eod_close"
    sig = vol_rv_member_signal_mode(uni, t, sk, params)
    # Prefer rows written by the main Vol RV API (ablation may be present).
    if not refresh:
        hit = qrs.get_cached(
            "csi300_vol_rv",
            252,
            initial_nav,
            source_key,
            tenor_pair=cache_tenor,
            side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD,
            signal_mode=sig,
        )
        if hit is not None:
            return hit

    payload = run_csi300_vol_rv(
        initial_nav=initial_nav,
        tilt=t,
        universe=uni,
        target_otm_delta=knobs["target_otm_delta"],
        long_delta_threshold=knobs["long_delta_threshold"],
        hedger_mode=hedger_mode,
        lambda_tilt=knobs["lambda_tilt"],
        l_min=knobs["l_min"],
        l_max=knobs["l_max"],
        book_mode=knobs["book_mode"],
        short_structure=knobs["short_structure"],
        short_strike_mode=sk,
        option_fee_pct=knobs["option_fee_pct"],
        option_slippage_pct=knobs["option_slippage_pct"],
        futures_fee_pct=knobs["futures_fee_pct"],
        futures_slippage_pct=knobs["futures_slippage_pct"],
        fix_tc=knobs["fix_tc"],
        use_vol_bump_tc=knobs["use_vol_bump_tc"],
        run_ablation=True,
    )
    qrs.put_cached(
        "csi300_vol_rv",
        252,
        initial_nav,
        source_key,
        payload,
        tenor_pair=cache_tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )
    return payload


def load_carry_member_payload(
    *,
    initial_nav: float,
    source_key: str,
    refresh: bool = False,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Load Cross Calendar Carry NAV via the same cache PK as the carry API."""
    from api.v1 import qis_results_store as qrs

    # Mirror qis_backtest cost defaults (avoid circular import at module load).
    slippage = 2e-4
    fee = 0.0023 / 100.0
    knobs = resolved_carry_params(params)
    cs = qrs.cost_sig(
        slippage,
        fee,
        open_every_n=knobs["open_every_n"],
        n_roll=knobs["n_roll"],
        budget_frac=knobs["daily_budget_frac"],
        short_min_dte=knobs["short_min_dte"],
    )
    if not refresh:
        hit = qrs.get_cached(
            "cross_calendar_carry",
            qrs.CROSS_Z_WINDOW,
            initial_nav,
            source_key,
            tenor_pair=qrs.CROSS_TENOR,
            side_mode=qrs.CROSS_SIDE,
            spread_mode=qrs.CROSS_SPREAD,
            signal_mode=cs,
        )
        if hit is not None:
            return hit

    from api.v1 import qis_backtest as qb

    payload = qb.run_cross_calendar_carry(
        initial_nav=initial_nav,
        open_every_n=knobs["open_every_n"],
        n_roll=knobs["n_roll"],
        daily_budget_frac=knobs["daily_budget_frac"],
        short_min_dte=knobs["short_min_dte"],
    )
    qrs.put_cached(
        "cross_calendar_carry",
        qrs.CROSS_Z_WINDOW,
        initial_nav,
        source_key,
        payload,
        tenor_pair=qrs.CROSS_TENOR,
        side_mode=qrs.CROSS_SIDE,
        spread_mode=qrs.CROSS_SPREAD,
        signal_mode=cs,
    )
    return payload


def load_member_payload(
    mid: str,
    *,
    initial_nav: float,
    z_window: int,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    source_key: str,
    refresh: bool = False,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    kind, a, b = parse_member_id(mid)
    if kind == "cal":
        knobs = resolved_calendar_params(
            params,
            z_window=z_window,
            tenor_pair=tenor_pair,
            side_mode=side_mode,
            spread_mode=spread_mode,
        )
        return load_calendar_member_payload(
            a,
            b,
            initial_nav=initial_nav,
            z_window=knobs["z_window"],
            tenor_pair=knobs["tenor_pair"],
            side_mode=knobs["side_mode"],
            spread_mode=knobs["spread_mode"],
            source_key=source_key,
            refresh=refresh,
            stop_loss=knobs["stop_loss"],
        )
    if kind == "vrv":
        return load_vol_rv_member_payload(
            a,
            b,
            initial_nav=initial_nav,
            source_key=source_key,
            refresh=refresh,
            short_strike_mode="atm",
            params=params,
        )
    if kind == "vrv4":
        return load_vol_rv_member_payload(
            a,
            b,
            initial_nav=initial_nav,
            source_key=source_key,
            refresh=refresh,
            short_strike_mode="otm4",
            params=params,
        )
    return load_carry_member_payload(
        initial_nav=initial_nav,
        source_key=source_key,
        refresh=refresh,
        params=params,
    )


def run_qis_basket(
    *,
    initial_nav: float = 100_000_000.0,
    method: str = DEFAULT_METHOD,
    target_vol: float = DEFAULT_TARGET_VOL,
    cvar_alpha: float = DEFAULT_CVAR_ALPHA,
    lookback: int = DEFAULT_LOOKBACK,
    rebalance: int = DEFAULT_REBALANCE,
    members: Optional[str | Sequence[str]] = None,
    member_specs: Optional[str | Sequence[Any]] = None,
    universe: str = "300",
    signals: Optional[Sequence[str]] = None,
    tenor_pair: str = "3M-6M",
    side_mode: str = "both",
    spread_mode: str = "iv",
    z_window: int = 252,
    source_key: str = "",
    refresh: bool = False,
) -> Dict[str, Any]:
    """Build basket payload compatible with QisView charts."""
    method = normalize_method(method)
    tv = float(target_vol)
    if not (0.01 <= tv <= 0.5):
        raise ValueError("target_vol must be in [0.01, 0.5]")
    alpha = float(cvar_alpha)
    if not (0.01 <= alpha <= 0.25):
        raise ValueError("cvar_alpha must be in [0.01, 0.25]")
    lb = int(lookback)
    rb = int(rebalance)
    if lb < 20 or lb > 504:
        raise ValueError("lookback must be in [20, 504]")
    if rb < 1 or rb > 126:
        raise ValueError("rebalance must be in [1, 126]")

    if member_specs is not None:
        specs = parse_member_specs(member_specs)
    elif members is not None:
        specs = parse_member_specs(members=members)
    elif signals:
        sigs = list(signals)
        for s in sigs:
            if s not in BASKET_SIGNAL_CHOICES:
                raise ValueError(f"unknown signal {s!r}; choose {list(BASKET_SIGNAL_CHOICES)}")
        specs = parse_member_specs(members=[member_id(universe, s) for s in sigs])
    else:
        specs = parse_member_specs(members=list(DEFAULT_MEMBERS))

    mem_ids = [str(s["key"]) for s in specs]
    spec_by_key = {str(s["key"]): s for s in specs}

    navs: Dict[str, pd.Series] = {}
    labels: Dict[str, str] = {}

    def _one(spec: Dict[str, Any]) -> Tuple[str, pd.Series, str]:
        mid = str(spec["id"])
        key = str(spec["key"])
        params = spec.get("params") or {}
        payload = load_member_payload(
            mid,
            initial_nav=initial_nav,
            z_window=z_window,
            tenor_pair=tenor_pair,
            side_mode=side_mode,
            spread_mode=spread_mode,
            source_key=source_key or "basket",
            refresh=refresh,
            params=params,
        )
        # Old cache rows only have chart-downsampled `nav` (no nav_daily) — rebuild once.
        if not payload.get("nav_daily"):
            payload = load_member_payload(
                mid,
                initial_nav=initial_nav,
                z_window=z_window,
                tenor_pair=tenor_pair,
                side_mode=side_mode,
                spread_mode=spread_mode,
                source_key=source_key or "basket",
                refresh=True,
                params=params,
            )
        s = nav_series_from_payload(payload)
        if s.empty:
            raise ValueError(f"member {mid} has empty NAV")
        return key, s, spec_label(spec)

    # Parallelize cold member engines — sequential 3× Vol RV often exceeds Cloud Run timeout.
    from concurrent.futures import ThreadPoolExecutor, as_completed

    workers = min(4, max(1, len(specs)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_one, spec): spec["key"] for spec in specs}
        for fut in as_completed(futs):
            key, s, lab = fut.result()
            navs[key] = s
            labels[key] = lab
    # Keep member order stable for charts / weights.
    navs = {mid: navs[mid] for mid in mem_ids}
    labels = {mid: labels[mid] for mid in mem_ids}

    nav_df = align_member_navs(navs)
    if nav_df.shape[0] < lb + 5:
        raise ValueError(
            f"overlapping NAV too short ({nav_df.shape[0]}d) for lookback={lb}; "
            "try fewer members or a shorter lookback"
        )
    rets = nav_df.pct_change().dropna(how="any")
    basket_ret, w_hist, rebalance_meta = build_basket_returns(
        rets,
        method=method,
        target_vol=tv,
        cvar_alpha=alpha,
        lookback=lb,
        rebalance=rb,
    )

    # Basket NAV starting at 1.0 then scale to initial_nav for display multiple
    nav_mult = (1.0 + basket_ret).cumprod()
    nav_mult = nav_mult / float(nav_mult.iloc[0])
    nav_abs = nav_mult * float(initial_nav)

    # Equal-weight unlevered overlay on same dates (for reference)
    ew = rets.loc[basket_ret.index].mean(axis=1)
    ew_nav = (1.0 + ew).cumprod()
    ew_nav = ew_nav / float(ew_nav.iloc[0])

    # Component NAVs rebased on basket start
    comp_start = str(basket_ret.index[0])
    components = []
    for mid in mem_ids:
        s = nav_df[mid].loc[comp_start:]
        if s.empty:
            continue
        reb = s / float(s.iloc[0])
        components.append(
            {
                "id": mid,
                "label": labels[mid],
                "nav": [{"d": str(d), "nav": round(float(v), 6)} for d, v in reb.items()],
            }
        )

    daily_ret = basket_ret
    metrics = {
        "1y": {
            **_window_metrics(*_slice_from_end(nav_mult, daily_ret, 1.0)),
        },
        "3y": {
            **_window_metrics(*_slice_from_end(nav_mult, daily_ret, 3.0)),
        },
        "5y": {
            **_window_metrics(*_slice_from_end(nav_mult, daily_ret, 5.0)),
        },
        "max": {
            **_window_metrics(nav_mult, daily_ret),
        },
    }
    yearly = _yearly_metrics(nav_mult, daily_ret)

    latest_w = {}
    if not w_hist.empty:
        last = w_hist.iloc[-1]
        latest_w = {c: round(float(last[c]), 6) for c in w_hist.columns}

    weight_series = []
    for d, row in w_hist.iloc[:: max(1, rb)].iterrows():
        weight_series.append(
            {
                "d": str(d),
                **{c: round(float(row[c]), 6) for c in w_hist.columns},
            }
        )

    method_label = "Vol Risk Parity" if method == "vol_rp" else "CVaR Risk Parity"
    member_labels = [labels[m] for m in mem_ids]
    ledger = build_basket_position_ledger(
        nav_df=nav_df,
        weights=w_hist,
        basket_ret=basket_ret,
        nav_abs=nav_abs,
        labels=labels,
    )

    return {
        "strategy_id": "qis_basket",
        "strategy_name": f"QIS Basket — {method_label}",
        "description": (
            f"{method_label} over {', '.join(member_labels)}; "
            f"target vol {tv*100:.1f}%"
            + (f", CVaR α={alpha:.0%}" if method == "cvar_rp" else "")
            + f"; lookback {lb}d / rebalance every {rb}d; "
            f"weights from trailing risk only (no look-ahead)."
        ),
        "legs": [
            {
                "id": mid,
                "weight": float(latest_w.get(mid, 0.0)),
                "product": labels[mid],
                "tenor": "basket",
            }
            for mid in mem_ids
        ],
        "params": {
            "initial_nav": initial_nav,
            "slippage_bp": 0.0,
            "fee_pct": 0.0,
            "cost_rate": 0.0,
            "rebalance": f"every {rb} trading days",
            "signal_lag": "weights from prior lookback only",
            "price": "component QIS NAV multiples",
            "method": method,
            "target_vol": tv,
            "cvar_alpha": alpha,
            "lookback": lb,
            "rebalance_days": rb,
            "members": mem_ids,
            "member_specs": [
                {"key": s["key"], "id": s["id"], "params": s.get("params") or {}}
                for s in specs
            ],
            "member_labels": member_labels,
            "universe": universe,
            "tenor_pair": tenor_pair,
            "side_mode": side_mode,
            "spread_mode": spread_mode,
            "z_window": z_window,
            "latest_weights": latest_w,
        },
        "nav": [
            {
                "d": str(d),
                "nav": round(float(nav_mult.loc[d]), 6),
                "sos": round(float(ew_nav.loc[d]), 6) if d in ew_nav.index else None,
            }
            for d in nav_mult.index
        ],
        "metrics": metrics,
        "yearly_metrics": yearly,
        "summary": {
            "start": str(nav_mult.index[0]),
            "end": str(nav_mult.index[-1]),
            "n_days": int(len(nav_mult)),
            "final_nav": round(float(nav_abs.iloc[-1]), 2),
            "final_nav_multiple": round(float(nav_mult.iloc[-1]), 6),
            "total_cost": 0.0,
        },
        "basket": {
            "method": method,
            "target_vol": tv,
            "cvar_alpha": alpha,
            "lookback": lb,
            "rebalance_days": rb,
            "members": [
                {"id": mid, "label": labels[mid], "weight": float(latest_w.get(mid, 0.0))}
                for mid in mem_ids
            ],
            "weights": weight_series,
            "rebalance_log": rebalance_meta.to_dict(orient="records"),
            "components": components,
            "equal_weight_label": "Equal-weight (unlevered)",
        },
        "basket_ledger": ledger,
    }


def build_basket_position_ledger(
    *,
    nav_df: pd.DataFrame,
    weights: pd.DataFrame,
    basket_ret: pd.Series,
    nav_abs: pd.Series,
    labels: Dict[str, str],
) -> Dict[str, Any]:
    """Daily position ledger whose tickers are the basket sub-strategies.

    Position is the levered weight applied to that day's member return.
    Price is the member NAV multiple. Greeks are intentionally omitted.
    Day-0 NAV is rebased to the initial capital, so that day's holding PnL is 0
    and later days sum to the displayed basket NAV change.
    """
    dates = [str(d) for d in basket_ret.index]
    rows: List[Dict[str, Any]] = []
    blotter: List[Dict[str, Any]] = []
    cols = list(weights.columns)
    prev_w = {c: 0.0 for c in cols}
    for i, d in enumerate(dates):
        wrow = weights.loc[d]
        if i == 0:
            for mid in cols:
                w = float(wrow[mid])
                px = float(nav_df.loc[d, mid])
                ticker = labels.get(mid, mid)
                rows.append(
                    {
                        "trade_date": d,
                        "ticker": ticker,
                        "asset_type": "SUB_STRATEGY",
                        "leg_role": "SUB_STRATEGY",
                        "member_id": mid,
                        "multiplier": 1.0,
                        "prev_close": px,
                        "close_price": px,
                        "prev_pos": 0.0,
                        "trade_qty": round(w, 6),
                        "avg_trade_price": px,
                        "curr_pos": round(w, 6),
                        "holding_pnl": 0.0,
                        "trading_pnl": 0.0,
                        "total_pnl": 0.0,
                    }
                )
                if abs(w) > 1e-12:
                    blotter.append(
                        {
                            "trade_date": d,
                            "ticker": ticker,
                            "asset_type": "SUB_STRATEGY",
                            "leg_role": "SUB_STRATEGY",
                            "action_type": "OPEN",
                            "qty": round(w, 6),
                            "trade_price": round(px, 6),
                            "notional": None,
                        }
                    )
                prev_w[mid] = w
            continue
        prev_d = dates[i - 1]
        prev_basket = float(nav_abs.loc[prev_d])
        for mid in cols:
            w = float(wrow[mid])
            pw = float(prev_w[mid])
            p0 = float(nav_df.loc[prev_d, mid])
            p1 = float(nav_df.loc[d, mid])
            ret = (p1 / p0 - 1.0) if p0 else 0.0
            holding = w * prev_basket * ret
            trade_qty = w - pw
            ticker = labels.get(mid, mid)
            rows.append(
                {
                    "trade_date": d,
                    "ticker": ticker,
                    "asset_type": "SUB_STRATEGY",
                    "leg_role": "SUB_STRATEGY",
                    "member_id": mid,
                    "multiplier": 1.0,
                    "prev_close": round(p0, 6),
                    "close_price": round(p1, 6),
                    "prev_pos": round(pw, 6),
                    "trade_qty": round(trade_qty, 6),
                    "avg_trade_price": round(p1, 6) if abs(trade_qty) > 1e-12 else None,
                    "curr_pos": round(w, 6),
                    "holding_pnl": round(holding, 2),
                    "trading_pnl": 0.0,
                    "total_pnl": round(holding, 2),
                }
            )
            if abs(trade_qty) > 1e-12:
                blotter.append(
                    {
                        "trade_date": d,
                        "ticker": ticker,
                        "asset_type": "SUB_STRATEGY",
                        "leg_role": "SUB_STRATEGY",
                        "action_type": "REBALANCE",
                        "qty": round(trade_qty, 6),
                        "trade_price": round(p1, 6),
                        "notional": round(trade_qty * prev_basket, 2),
                    }
                )
            prev_w[mid] = w
    return {"dates": dates, "rows": rows, "blotter": blotter, "greek_decomposition": False}


def slice_basket_ledger(
    ledger: Dict[str, Any],
    *,
    view: str,
    trade_date: Optional[str] = None,
) -> Dict[str, Any]:
    dates = [str(d) for d in (ledger.get("dates") or [])]
    rows = list(ledger.get("rows") or [])
    blotter = list(ledger.get("blotter") or [])
    if view == "aggregate":
        grouped: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            ticker = str(r.get("ticker"))
            g = grouped.get(ticker)
            if g is None:
                g = {
                    "ticker": ticker,
                    "asset_type": r.get("asset_type"),
                    "leg_role": r.get("leg_role"),
                    "member_id": r.get("member_id"),
                    "curr_pos": r.get("curr_pos"),
                    "close_price": r.get("close_price"),
                    "holding_pnl": 0.0,
                    "trading_pnl": 0.0,
                    "total_pnl": 0.0,
                    "trade_days": 0,
                }
                grouped[ticker] = g
            g["holding_pnl"] = float(g["holding_pnl"]) + float(r.get("holding_pnl") or 0.0)
            g["trading_pnl"] = float(g["trading_pnl"]) + float(r.get("trading_pnl") or 0.0)
            g["total_pnl"] = float(g["total_pnl"]) + float(r.get("total_pnl") or 0.0)
            g["curr_pos"] = r.get("curr_pos")
            g["close_price"] = r.get("close_price")
            if abs(float(r.get("trade_qty") or 0.0)) > 1e-12:
                g["trade_days"] = int(g["trade_days"]) + 1
        out_rows = []
        for g in grouped.values():
            g["holding_pnl"] = round(float(g["holding_pnl"]), 2)
            g["trading_pnl"] = round(float(g["trading_pnl"]), 2)
            g["total_pnl"] = round(float(g["total_pnl"]), 2)
            out_rows.append(g)
        return {
            "view": "aggregate",
            "trade_date": dates[-1] if dates else None,
            "dates": dates,
            "rows": out_rows,
            "blotter": [],
        }

    chosen = str(trade_date)[:10] if trade_date else (dates[-1] if dates else None)
    if chosen and dates and chosen not in dates:
        raise KeyError(chosen)
    day_rows = [r for r in rows if str(r.get("trade_date")) == chosen]
    day_blotter = [b for b in blotter if str(b.get("trade_date")) == chosen]
    return {
        "view": "day",
        "trade_date": chosen,
        "dates": dates,
        "rows": day_rows,
        "blotter": day_blotter,
    }


def public_basket_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Chart payload without the full daily ledger (served by the ledger route)."""
    if not isinstance(payload, dict):
        return payload
    if "basket_ledger" not in payload:
        return payload
    return {k: v for k, v in payload.items() if k != "basket_ledger"}
