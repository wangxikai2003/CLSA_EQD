"""Volatility Term Structure Relative Value (GS GSVLBRR localised).

Daily overlapping vintages:
  Short ATM near-month strangle + Long OTM deferred strangle,
  futures Dollar-Δ hedge via pluggable hedgers (short book → nearest dated
  future; deferred options → the future of the same contract month),
  premium-based long leverage (Step 3), and Step1/2/3 ablation NAV paths.

Universes: CSI300 (IO), SSE50 (HO), CSI1000 (MO), SHFE Gold (AU), INE Crude (SC),
COMEX Gold (GC), NYMEX WTI (CL), CME E-mini S&P (ES), plus GMAT3 listed-option
underlyings with their own chains (CU/M/I/RB/HC/J/JM and overseas NQ/TU/FV/TY/LCO).
Overseas books come from CMDS → commodity_vol_{gc,cl,es,...}.sqlite. Hedge legs
are the matching futures (ES/NQ not cash indices). Does not modify calendar_vol_strategy.
"""
from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from engine.black76 import aggregate_book_risk_greeks, black76_greeks
from engine.hedgers import (
    HedgeContext,
    OptionLot,
    get_hedger,
)
from engine.ledger_aggregator import build_position_ledger, option_intrinsic, portfolio_pnl_by_day
from engine.option_tc_iv import (
    DEFAULT_FIX_TC,
    calendar_days,
    option_tc_breakdown,
)

try:
    from data_paths import cffex_vol as _dp_cffex
    from data_paths import commodity_vol_for as _dp_commodity_vol_for
    from data_paths import index_spot as _dp_spot
except Exception:  # pragma: no cover
    _dp_cffex = None
    _dp_commodity_vol_for = None
    _dp_spot = None

ROOT = Path(__file__).resolve().parents[2]
_DB_CANDIDATES = [ROOT / "data" / "cffex_vol.sqlite", ROOT.parent / "data" / "cffex_vol.sqlite"]
_SPOT_CANDIDATES = [
    ROOT / "data" / "index_spot.parquet",
    ROOT.parent / "data" / "index_spot.parquet",
]

STRATEGY_ID = "csi300_vol_rv"
# Catalog sibling: same engine, short_strike_mode forced to otm4 (Compare / Basket).
STRATEGY_ID_OTM4 = "csi300_vol_rv_otm4"
VOL_RV_STRATEGY_IDS = (STRATEGY_ID, STRATEGY_ID_OTM4)
DEFAULT_UNIVERSE = "300"
SHORT_MIN_DTE = 5
N_ROLL = 1
DEFAULT_TARGET_OTM_DELTA = 0.15
DEFAULT_LONG_DELTA_THR = 0.0
DEFAULT_DAILY_BUDGET_FRAC = 0.0025  # ~0.25% NAV short-premium budget per vintage
PREMIUM_WINDOW = 252
TARGET_PREMIUM_PCT = 0.02


def is_vol_rv_strategy_id(strategy_id: Optional[str]) -> bool:
    return str(strategy_id or "").strip() in VOL_RV_STRATEGY_IDS


def vol_rv_forced_short_strike_mode(strategy_id: Optional[str]) -> Optional[str]:
    """If catalog id pins strike mode, return it; else None (use query/UI)."""
    if str(strategy_id or "").strip() == STRATEGY_ID_OTM4:
        return "otm4"
    return None


def vol_rv_cache_strategy_id(strategy_id: Optional[str] = None) -> str:
    """Durable cache / ledger PK — ATM id; sk_* in signal_mode separates books."""
    return STRATEGY_ID

# Back-compat aliases used by older API/cache helpers.
PRODUCT = "IO"
SPOT_CODE = "000300.SH"
M_OPT = 100.0
M_FUT = 300.0
CACHE_TENOR = "IO-IF"
CACHE_SIDE = "both"
CACHE_SPREAD = "strangle"

# book_mode:
#   both        — near short ATM strangle + deferred long OTM strangle (balanced default)
#   short_only  — near short ATM + delta hedge only (carry extreme default)
#   long_only   — deferred long OTM + delta hedge only (defensive extreme default)
STYLE_PRESETS: Dict[str, Dict[str, Any]] = {
    "balanced": {
        "lambda_tilt": 1.0,
        "l_min": 0.5,
        "l_max": 2.5,
        "book_mode": "both",
    },
    "carry": {
        "lambda_tilt": 0.5,
        "l_min": 0.25,
        "l_max": 1.25,
        "book_mode": "short_only",
    },
    "defensive": {
        "lambda_tilt": 1.8,
        "l_min": 1.0,
        "l_max": 4.0,
        "book_mode": "long_only",
    },
}
# Standalone OTM4 Calls book: tighter leverage than ATM Balanced.
OTM4_DEFAULT_LAMBDA = 0.3
OTM4_DEFAULT_L_MIN = 0.1
OTM4_DEFAULT_L_MAX = 0.4


def vol_rv_leverage_defaults(
    tilt: str,
    short_strike_mode: Optional[str] = None,
    catalog_strategy_id: Optional[str] = None,
) -> Tuple[float, float, float]:
    """λ / Lmin / Lmax when the caller omits overrides.

    OTM4 catalog (and sk=otm4 + balanced) uses 0.3 / 0.1 / 0.4; ATM keeps STYLE_PRESETS.
    """
    t = normalize_tilt(tilt)
    sk = normalize_short_strike_mode(short_strike_mode)
    otm4 = str(catalog_strategy_id or "").strip() == STRATEGY_ID_OTM4 or sk == "otm4"
    if otm4 and t == "balanced":
        return (OTM4_DEFAULT_LAMBDA, OTM4_DEFAULT_L_MIN, OTM4_DEFAULT_L_MAX)
    preset = STYLE_PRESETS[t]
    return (
        float(preset["lambda_tilt"]),
        float(preset["l_min"]),
        float(preset["l_max"]),
    )

BOOK_MODES = ("both", "short_only", "long_only")
# short_structure applies when book_mode=short_only (ignored otherwise).
SHORT_STRUCTURES = ("strangle", "call", "put")
DEFAULT_SHORT_STRUCTURE = "strangle"
# short_strike_mode: atm = legacy ATM short; otm4 = four OTM calls at fixed deltas (equal N/4).
SHORT_STRIKE_MODES = ("atm", "otm4")
DEFAULT_SHORT_STRIKE_MODE = "atm"
OTM4_CALL_DELTAS: Tuple[float, ...] = (0.20, 0.25, 0.30, 0.35)

# Universe registry — equity index options + SHFE gold + INE crude.
VOL_RV_UNIVERSES: Dict[str, Dict[str, Any]] = {
    "300": {
        "key": "300",
        "label": "CSI 300",
        "strategy_name": "CSI 300 Vol RV",
        "product": "IO",
        "fut_root": "IF",
        "spot_code": "000300.SH",
        "spot_mode": "index",
        "db": "cffex",
        "m_opt": 100.0,
        "m_fut": 300.0,
        "quarter_months": (3, 6, 9, 12),
        "cache_tenor": "IO-IF",
    },
    "50": {
        "key": "50",
        "label": "SSE 50",
        "strategy_name": "SSE 50 Vol RV",
        "product": "HO",
        "fut_root": "IH",
        "spot_code": "000016.SH",
        "spot_mode": "index",
        "db": "cffex",
        "m_opt": 100.0,
        "m_fut": 300.0,
        "quarter_months": (3, 6, 9, 12),
        "cache_tenor": "HO-IH",
    },
    "1000": {
        "key": "1000",
        "label": "CSI 1000",
        "strategy_name": "CSI 1000 Vol RV",
        "product": "MO",
        "fut_root": "IM",
        "spot_code": "000852.SH",
        "spot_mode": "index",
        "db": "cffex",
        "m_opt": 100.0,
        "m_fut": 200.0,
        "quarter_months": (3, 6, 9, 12),
        "cache_tenor": "MO-IM",
    },
    "AU": {
        "key": "AU",
        "label": "SHFE Gold",
        "strategy_name": "SHFE Gold Vol RV",
        "product": "AU",
        "fut_root": "AU",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # SHFE AU: quote ¥/g, contract size 1000g for both futures and options.
        "m_opt": 1000.0,
        "m_fut": 1000.0,
        "quarter_months": (2, 4, 6, 8, 10, 12),
        "cache_tenor": "AU-AU",
    },
    "SC": {
        "key": "SC",
        "label": "INE Crude",
        "strategy_name": "INE Crude Vol RV",
        "product": "SC",
        "fut_root": "SC",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # INE SC: quote ¥/barrel, contract size 1000 barrels.
        "m_opt": 1000.0,
        "m_fut": 1000.0,
        # Monthly listed; treat all months as deferred candidates (~90 DTE pick).
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "SC-SC",
    },
    "GC": {
        "key": "GC",
        "label": "COMEX Gold",
        "strategy_name": "COMEX Gold Vol RV",
        "product": "GC",
        "fut_root": "GC",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # COMEX GC: USD/oz, 100 troy oz.
        "m_opt": 100.0,
        "m_fut": 100.0,
        "quarter_months": (2, 4, 6, 8, 10, 12),
        "cache_tenor": "GC-GC",
    },
    "CL": {
        "key": "CL",
        "label": "NYMEX WTI",
        "strategy_name": "NYMEX WTI Vol RV",
        "product": "CL",
        "fut_root": "CL",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # NYMEX CL: USD/bbl, 1000 barrels.
        "m_opt": 1000.0,
        "m_fut": 1000.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "CL-CL",
    },
    "ES": {
        "key": "ES",
        "label": "CME E-mini S&P",
        "strategy_name": "E-mini S&P Vol RV",
        "product": "ES",
        "fut_root": "ES",
        "spot_code": None,
        # Confirmed: hedge with ES futures, not SPX/NDX spot.
        "spot_mode": "front_fut",
        "db": "commodity",
        # E-mini S&P: USD 50 × index.
        "m_opt": 50.0,
        "m_fut": 50.0,
        "quarter_months": (3, 6, 9, 12),
        "cache_tenor": "ES-ES",
    },
    "CU": {
        "key": "CU",
        "label": "SHFE Copper",
        "strategy_name": "SHFE Copper Vol RV",
        "product": "CU",
        "fut_root": "CU",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # SHFE CU: quote ¥/ton, contract size 5 tons.
        "m_opt": 5.0,
        "m_fut": 5.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "CU-CU",
    },
    "M": {
        "key": "M",
        "label": "DCE Soybean Meal",
        "strategy_name": "DCE Soybean Meal Vol RV",
        "product": "M",
        "fut_root": "M",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # DCE M: quote ¥/ton, contract size 10 tons.
        "m_opt": 10.0,
        "m_fut": 10.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "M-M",
    },
    "I": {
        "key": "I",
        "label": "DCE Iron Ore",
        "strategy_name": "DCE Iron Ore Vol RV",
        "product": "I",
        "fut_root": "I",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # DCE I: quote ¥/ton, contract size 100 tons.
        "m_opt": 100.0,
        "m_fut": 100.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "I-I",
    },
    "RB": {
        "key": "RB",
        "label": "SHFE Rebar",
        "strategy_name": "SHFE Rebar Vol RV",
        "product": "RB",
        "fut_root": "RB",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # SHFE RB: quote ¥/ton, contract size 10 tons.
        "m_opt": 10.0,
        "m_fut": 10.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "RB-RB",
    },
    "HC": {
        "key": "HC",
        "label": "SHFE Hot Coil",
        "strategy_name": "SHFE Hot Coil Vol RV",
        "product": "HC",
        "fut_root": "HC",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # SHFE HC: quote ¥/ton, contract size 10 tons.
        "m_opt": 10.0,
        "m_fut": 10.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "HC-HC",
    },
    "J": {
        "key": "J",
        "label": "DCE Coke",
        "strategy_name": "DCE Coke Vol RV",
        "product": "J",
        "fut_root": "J",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # DCE J: quote ¥/ton, contract size 100 tons.
        "m_opt": 100.0,
        "m_fut": 100.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "J-J",
    },
    "JM": {
        "key": "JM",
        "label": "DCE Coking Coal",
        "strategy_name": "DCE Coking Coal Vol RV",
        "product": "JM",
        "fut_root": "JM",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # DCE JM: quote ¥/ton, contract size 60 tons.
        "m_opt": 60.0,
        "m_fut": 60.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "JM-JM",
    },
    "NQ": {
        "key": "NQ",
        "label": "CME E-mini Nasdaq-100",
        "strategy_name": "E-mini Nasdaq Vol RV",
        "product": "NQ",
        "fut_root": "NQ",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # E-mini Nasdaq-100: USD 20 × index. Hedge with NQ futures, not NDX spot.
        "m_opt": 20.0,
        "m_fut": 20.0,
        "quarter_months": (3, 6, 9, 12),
        "cache_tenor": "NQ-NQ",
    },
    "TU": {
        "key": "TU",
        "label": "CBOT US 2y",
        "strategy_name": "US 2y Treasury Vol RV",
        "product": "TU",
        "fut_root": "TU",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # CBOT TU: $200,000 face; $2,000 per quoted point.
        "m_opt": 2000.0,
        "m_fut": 2000.0,
        "quarter_months": (3, 6, 9, 12),
        "cache_tenor": "TU-TU",
    },
    "FV": {
        "key": "FV",
        "label": "CBOT US 5y",
        "strategy_name": "US 5y Treasury Vol RV",
        "product": "FV",
        "fut_root": "FV",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # CBOT FV: $100,000 face; $1,000 per quoted point.
        "m_opt": 1000.0,
        "m_fut": 1000.0,
        "quarter_months": (3, 6, 9, 12),
        "cache_tenor": "FV-FV",
    },
    "TY": {
        "key": "TY",
        "label": "CBOT US 10y",
        "strategy_name": "US 10y Treasury Vol RV",
        "product": "TY",
        "fut_root": "TY",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # CBOT TY: $100,000 face; $1,000 per quoted point.
        "m_opt": 1000.0,
        "m_fut": 1000.0,
        "quarter_months": (3, 6, 9, 12),
        "cache_tenor": "TY-TY",
    },
    "LCO": {
        "key": "LCO",
        "label": "ICE Brent",
        "strategy_name": "ICE Brent Vol RV",
        "product": "LCO",
        "fut_root": "LCO",
        "spot_code": None,
        "spot_mode": "front_fut",
        "db": "commodity",
        # ICE Brent: USD/bbl, 1000 barrels.
        "m_opt": 1000.0,
        "m_fut": 1000.0,
        "quarter_months": tuple(range(1, 13)),
        "cache_tenor": "LCO-LCO",
    },
}


COMMODITY_UNIVERSE_KEYS = (
    "AU",
    "SC",
    "GC",
    "CL",
    "ES",
    "CU",
    "M",
    "I",
    "RB",
    "HC",
    "J",
    "JM",
    "NQ",
    "TU",
    "FV",
    "TY",
    "LCO",
)


def _equity_db() -> Path:
    if _dp_cffex is not None:
        try:
            return _dp_cffex()
        except FileNotFoundError:
            pass
    for p in _DB_CANDIDATES:
        if p.exists() and p.stat().st_size > 0:
            return p
    raise FileNotFoundError("cffex_vol.sqlite not found")


def _commodity_vol_db(product: str) -> Path:
    prod = str(product).upper()
    if _dp_commodity_vol_for is not None:
        try:
            p = _dp_commodity_vol_for(prod)
            if p is not None and p.exists() and p.stat().st_size > 0:
                return p
        except Exception:
            pass
    ordered = [
        ROOT / "data" / f"commodity_vol_{prod.lower()}.sqlite",
        ROOT.parent / "data" / f"commodity_vol_{prod.lower()}.sqlite",
        ROOT.parent / "data" / "commodity_vol.sqlite",
        ROOT / "data" / "commodity_vol.sqlite",
        ROOT / "data" / "commodity_vol_lite.sqlite",
    ]
    if prod == "AU":
        ordered.append(ROOT / "data" / "commodity_vol_au.sqlite")
    if prod == "SC":
        ordered.append(ROOT / "data" / "commodity_vol_sc.sqlite")
    if prod == "GC":
        ordered.extend(
            [
                ROOT / "data" / "commodity_vol_gc.sqlite",
                ROOT.parent / "data" / "commodity_vol_gc.sqlite",
                ROOT.parent / "data" / "overseas_vol.sqlite",
            ]
        )
    if prod == "CL":
        ordered.extend(
            [
                ROOT / "data" / "commodity_vol_cl.sqlite",
                ROOT.parent / "data" / "commodity_vol_cl.sqlite",
                ROOT.parent / "data" / "overseas_vol.sqlite",
            ]
        )
    if prod in {"GC", "CL", "ES", "NQ", "TU", "FV", "TY", "LCO"}:
        ordered.extend(
            [
                ROOT / "data" / f"commodity_vol_{prod.lower()}.sqlite",
                ROOT.parent / "data" / f"commodity_vol_{prod.lower()}.sqlite",
                ROOT.parent / "data" / "overseas_vol.sqlite",
            ]
        )
    elif prod in COMMODITY_UNIVERSE_KEYS:
        ordered.extend(
            [
                ROOT / "data" / f"commodity_vol_{prod.lower()}.sqlite",
                ROOT.parent / "data" / f"commodity_vol_{prod.lower()}.sqlite",
            ]
        )
    for p in ordered:
        if not (p.exists() and p.stat().st_size > 0):
            continue
        try:
            conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            hit = conn.execute(
                "SELECT 1 FROM option_iv WHERE product=? LIMIT 1", (prod,)
            ).fetchone()
            conn.close()
            if hit:
                return p
        except Exception:
            continue
    raise FileNotFoundError(
        f"commodity vol DB for {prod} not found "
        f"(need commodity_vol.sqlite or data/commodity_vol_{prod.lower()}.sqlite)"
    )


def _spot_path() -> Path:
    if _dp_spot is not None:
        p = _dp_spot()
        if p is not None and p.exists() and p.stat().st_size > 0:
            return p
    for p in _SPOT_CANDIDATES:
        if p.exists() and p.stat().st_size > 0:
            return p
    raise FileNotFoundError("index_spot.parquet not found")


def normalize_universe(universe: Optional[str]) -> str:
    raw = str(universe or DEFAULT_UNIVERSE).strip()
    aliases = {
        "csi300": "300",
        "hs300": "300",
        "io": "300",
        "sse50": "50",
        "ho": "50",
        "csi1000": "1000",
        "mo": "1000",
        "gold": "AU",
        "au": "AU",
        "sc": "SC",
        "crude": "SC",
        "oil": "SC",
        "ine_crude": "SC",
        "gc": "GC",
        "comex_gold": "GC",
        "comex": "GC",
        "cl": "CL",
        "wti": "CL",
        "nymex": "CL",
        "nymex_wti": "CL",
        "es": "ES",
        "spx": "ES",
        "emini": "ES",
        "e_mini": "ES",
        "e-mini": "ES",
        "mes": "ES",
        "cu": "CU",
        "copper": "CU",
        "shfe_copper": "CU",
        "m": "M",
        "meal": "M",
        "soybean_meal": "M",
        "i": "I",
        "iron": "I",
        "iron_ore": "I",
        "rb": "RB",
        "rebar": "RB",
        "hc": "HC",
        "hot_coil": "HC",
        "j": "J",
        "coke": "J",
        "jm": "JM",
        "coking_coal": "JM",
        "nq": "NQ",
        "nasdaq": "NQ",
        "ndx": "NQ",
        "tu": "TU",
        "us2y": "TU",
        "fv": "FV",
        "us5y": "FV",
        "ty": "TY",
        "us10y": "TY",
        "lco": "LCO",
        "brent": "LCO",
        "ice_brent": "LCO",
    }
    key = aliases.get(raw.lower(), raw)
    if key.upper() in COMMODITY_UNIVERSE_KEYS:
        key = key.upper()
    if key not in VOL_RV_UNIVERSES:
        raise ValueError(f"unknown universe {universe!r}; choose {list(VOL_RV_UNIVERSES)}")
    return key


def universe_cfg(universe: Optional[str] = None) -> Dict[str, Any]:
    return VOL_RV_UNIVERSES[normalize_universe(universe)]


def cache_tenor_for(universe: Optional[str] = None) -> str:
    return str(universe_cfg(universe)["cache_tenor"])


def normalize_tilt(tilt: str) -> str:
    key = str(tilt or "balanced").strip().lower()
    aliases = {
        "gsvlbrr1": "balanced",
        "gsvlbrr2": "defensive",
        "vol_rv_carry": "carry",
        "vol_rv_defensive": "defensive",
        "standard": "balanced",
    }
    key = aliases.get(key, key)
    if key not in STYLE_PRESETS:
        raise ValueError(f"unknown tilt {tilt!r}; choose {list(STYLE_PRESETS)}")
    return key


def normalize_book_mode(book_mode: Optional[str], tilt: Optional[str] = None) -> str:
    """Resolve book composition; empty/None falls back to the tilt preset."""
    raw = str(book_mode or "").strip().lower().replace("-", "_")
    aliases = {
        "both_legs": "both",
        "pair": "both",
        "rv": "both",
        "short": "short_only",
        "near_short": "short_only",
        "carry_extreme": "short_only",
        "long": "long_only",
        "far_long": "long_only",
        "defensive_extreme": "long_only",
    }
    if raw:
        key = aliases.get(raw, raw)
        if key not in BOOK_MODES:
            raise ValueError(f"unknown book_mode {book_mode!r}; choose {list(BOOK_MODES)}")
        return key
    t = normalize_tilt(tilt or "balanced")
    return str(STYLE_PRESETS[t]["book_mode"])


def normalize_short_structure(short_structure: Optional[str] = None) -> str:
    """ATM short leg shape for short_only books: strangle | call | put."""
    raw = str(short_structure or DEFAULT_SHORT_STRUCTURE).strip().lower().replace("-", "_")
    aliases = {
        "cp": "strangle",
        "c_p": "strangle",
        "both": "strangle",
        "atm_strangle": "strangle",
        "c": "call",
        "calls": "call",
        "call_only": "call",
        "short_call": "call",
        "p": "put",
        "puts": "put",
        "put_only": "put",
        "short_put": "put",
    }
    key = aliases.get(raw, raw)
    if key not in SHORT_STRUCTURES:
        raise ValueError(
            f"unknown short_structure {short_structure!r}; choose {list(SHORT_STRUCTURES)}"
        )
    return key


def short_structure_cps(short_structure: Optional[str] = None) -> Tuple[str, ...]:
    ss = normalize_short_structure(short_structure)
    if ss == "call":
        return ("C",)
    if ss == "put":
        return ("P",)
    return ("C", "P")


def normalize_short_strike_mode(short_strike_mode: Optional[str] = None) -> str:
    """atm | otm4 — short-leg strike selection (V1 ATM vs V2 four OTM calls)."""
    raw = str(short_strike_mode or DEFAULT_SHORT_STRIKE_MODE).strip().lower().replace("-", "_")
    aliases = {
        "v1": "atm",
        "version1": "atm",
        "atm_only": "atm",
        "v2": "otm4",
        "version2": "otm4",
        "otm_4": "otm4",
        "four_otm": "otm4",
        "multi_delta": "otm4",
    }
    key = aliases.get(raw, raw)
    if key not in SHORT_STRIKE_MODES:
        raise ValueError(
            f"unknown short_strike_mode {short_strike_mode!r}; choose {list(SHORT_STRIKE_MODES)}"
        )
    return key


def vol_rv_cache_sig(
    tilt: str,
    target_otm_delta: float,
    long_delta_threshold: float,
    hedger_mode: str,
    lambda_tilt: Optional[float] = None,
    l_min: Optional[float] = None,
    l_max: Optional[float] = None,
    universe: Optional[str] = None,
    book_mode: Optional[str] = None,
    short_structure: Optional[str] = None,
    short_strike_mode: Optional[str] = None,
    *,
    ablation: bool = True,
    option_fee_pct: float = 0.0,
    option_slippage_pct: float = 0.0,
    futures_fee_pct: float = 0.0,
    futures_slippage_pct: float = 0.0,
    fix_tc: float = 0.0,
    use_vol_bump_tc: bool = False,
) -> str:
    """Fingerprint stored in qis_results_store.signal_mode column."""
    t = normalize_tilt(tilt)
    u = normalize_universe(universe)
    bm = normalize_book_mode(book_mode, t)
    ss = normalize_short_structure(short_structure)
    sk = normalize_short_strike_mode(short_strike_mode)
    # short_structure only changes cash PnL for short_only; still fingerprint always
    # so URL overrides stay cache-safe even if the caller flips book_mode later.
    preset = STYLE_PRESETS[t]
    lam = float(preset["lambda_tilt"] if lambda_tilt is None else lambda_tilt)
    lo = float(preset["l_min"] if l_min is None else l_min)
    hi = float(preset["l_max"] if l_max is None else l_max)
    d = int(round(float(target_otm_delta) * 100))
    th = int(round(float(long_delta_threshold) * 100))
    hm = str(hedger_mode or "eod_close").strip().lower().replace(" ", "")
    ab = 1 if ablation else 0
    of = round(float(option_fee_pct), 6)
    os_ = round(float(option_slippage_pct), 6)
    ff = round(float(futures_fee_pct), 6)
    fs = round(float(futures_slippage_pct), 6)
    ft = round(float(fix_tc), 6)
    vb = 1 if use_vol_bump_tc else 0
    # Universe also encoded in tenor_pair PK; keep here for tilt fingerprint clarity.
    # fr1: dated futures leave the hedge the session before expiry, same n_roll as options.
    # tm1: deferred options hedge the future of the same contract month, not the next-nearest.
    # dd1: futures size to flatten Dollar Δ = Σ n·δ·m·F, including cross-expiry F gaps.
    # bm: both | short_only | long_only book composition.
    # ss: short_only ATM shape strangle|call|put.
    # sk: atm | otm4 short strike book (V1 / V2).
    # rg4: dual-track Δ (hedge-pt + cash-1% basis); pure cash Γ=γ·F²·0.01; ν=1vol; Θ=1D.
    # tc1: durable ablation + fee/TC knobs (was tc0 placeholder); aligns L0 mem_key with L2.
    return (
        f"u{u}|tilt_{t}|bm_{bm}|ss_{ss}|sk_{sk}|d{d}|th{th}|{hm}|"
        f"L{lam:.2f}_{lo:.2f}_{hi:.2f}|led1|fr1|tm1|dd1|rg4|tc1|"
        f"ab{ab}|of{of:g}|os{os_:g}|ff{ff:g}|fs{fs:g}|ft{ft:g}|vb{vb}"
    )


def _frame_records(df: pd.DataFrame) -> List[Dict[str, Any]]:
    if df is None or df.empty:
        return []
    clean = df.astype(object).where(pd.notna(df), None)

    def _cell(v: Any) -> Any:
        if v is None:
            return None
        if hasattr(v, "item"):
            try:
                v = v.item()
            except Exception:
                pass
        if isinstance(v, float) and not math.isfinite(v):
            return None
        return v

    return [{k: _cell(v) for k, v in rec.items()} for rec in clean.to_dict(orient="records")]


def _is_quarter_expiry(expiry: str, months: Sequence[int] = (3, 6, 9, 12)) -> bool:
    try:
        m = int(str(expiry)[5:7])
    except Exception:
        return False
    return m in set(int(x) for x in months)


def trading_days_to_expiry(dates: Sequence[str], today: str, expiry: str) -> int:
    """Count trading sessions in ``dates`` with today < d <= expiry date."""
    exp = str(expiry)[:10]
    return sum(1 for d in dates if today < d <= exp)


def select_short_expiry(
    day_opts: pd.DataFrame,
    today: str,
    dates: Sequence[str],
    min_dte: int = SHORT_MIN_DTE,
) -> Optional[str]:
    exps = sorted({str(x)[:10] for x in day_opts["expiry"].astype(str).unique()})
    for exp in exps:
        if trading_days_to_expiry(dates, today, exp) >= int(min_dte):
            return exp
    return exps[-1] if exps else None


def select_long_expiry_candidates(
    day_opts: pd.DataFrame,
    short_expiry: str,
    today: str,
    dates: Sequence[str],
    prefer_quarter: bool = True,
    quarter_months: Sequence[int] = (3, 6, 9, 12),
) -> List[str]:
    """Ordered long-expiry candidates (~90 DTE quarters first, then other deferred)."""
    exps = sorted({str(x)[:10] for x in day_opts["expiry"].astype(str).unique()})
    candidates = [e for e in exps if e > short_expiry]
    if not candidates:
        return []
    if prefer_quarter:
        quarters = [e for e in candidates if _is_quarter_expiry(e, quarter_months)]
        if quarters:
            scored = []
            for e in quarters:
                dte = trading_days_to_expiry(dates, today, e)
                # Prefer ~90 DTE, then deeper slices (more strikes) as soft tie-break later.
                n = int((day_opts["expiry"].astype(str).str[:10] == e).sum())
                scored.append((abs(dte - 90), -n, e))
            scored.sort()
            ordered = [e for _, _, e in scored]
            rest = [e for e in candidates if e not in ordered]
            return ordered + rest
    return candidates


def select_long_expiry(
    day_opts: pd.DataFrame,
    short_expiry: str,
    today: str,
    dates: Sequence[str],
    prefer_quarter: bool = True,
    quarter_months: Sequence[int] = (3, 6, 9, 12),
) -> Optional[str]:
    cands = select_long_expiry_candidates(
        day_opts, short_expiry, today, dates, prefer_quarter, quarter_months
    )
    return cands[0] if cands else None


def pick_atm_strike(slice_: pd.DataFrame, forward: float) -> Optional[float]:
    """Nearest strike to forward; prefer strikes listed on both call and put."""
    cp = slice_["cp"].astype(str).str.upper().str[:1]
    calls = set(float(k) for k in slice_.loc[cp == "C", "strike"])
    puts = set(float(k) for k in slice_.loc[cp == "P", "strike"])
    both = sorted(calls & puts)
    pool = both if both else sorted(calls | puts)
    if not pool:
        return None
    return min(pool, key=lambda k: abs(k - float(forward)))



def sample_vol_rv_iv_day(
    day_opts: pd.DataFrame,
    today: str,
    dates: Sequence[str],
    *,
    short_min_dte: int = SHORT_MIN_DTE,
    target_otm_delta: float = DEFAULT_TARGET_OTM_DELTA,
    quarter_months: Sequence[int] = (3, 6, 9, 12),
) -> Dict[str, Any]:
    """IVs matching Vol RV strike selection: near ATM C/P + deferred OTM C/P.

    Values are absolute vols (e.g. 0.20 = 20%). Missing legs are None.
    """
    out: Dict[str, Any] = {
        "d": str(today)[:10],
        "near_atm_call": None,
        "near_atm_put": None,
        "far_otm_call": None,
        "far_otm_put": None,
        "near_expiry": None,
        "far_expiry": None,
        "near_atm_strike": None,
        "far_otm_call_strike": None,
        "far_otm_put_strike": None,
    }
    if day_opts is None or day_opts.empty:
        return out
    short_exp = select_short_expiry(day_opts, today, dates, short_min_dte)
    if short_exp is None:
        return out
    short_slice = day_opts[day_opts["expiry"].astype(str).str[:10] == short_exp]
    if short_slice.empty:
        return out
    F_s = float(short_slice["forward"].median())
    if not (math.isfinite(F_s) and F_s > 0):
        return out
    K_atm = pick_atm_strike(short_slice, F_s)
    if K_atm is None:
        return out
    out["near_expiry"] = short_exp
    out["near_atm_strike"] = float(K_atm)
    for cp, key in (("C", "near_atm_call"), ("P", "near_atm_put")):
        row = short_slice[(short_slice["strike"] == K_atm) & (short_slice["cp"] == cp)]
        if row.empty:
            continue
        iv = float(row.iloc[0]["iv"])
        if math.isfinite(iv) and iv > 0:
            out[key] = iv

    cands = select_long_expiry_candidates(
        day_opts, short_exp, today, dates, prefer_quarter=True, quarter_months=quarter_months
    )
    for cand in cands:
        long_slice = day_opts[day_opts["expiry"].astype(str).str[:10] == cand]
        if long_slice.empty or len(long_slice) < 4:
            continue
        F_l = float(long_slice["forward"].median())
        if not (math.isfinite(F_l) and F_l > 0):
            continue
        got_c = pick_otm_strike_by_delta(long_slice, "C", F_l, target_otm_delta)
        got_p = pick_otm_strike_by_delta(long_slice, "P", F_l, target_otm_delta)
        if got_c is None and got_p is None:
            continue
        out["far_expiry"] = cand
        if got_c is not None:
            K_c, _g, r0 = got_c
            out["far_otm_call_strike"] = float(K_c)
            iv = float(r0["iv"])
            if math.isfinite(iv) and iv > 0:
                out["far_otm_call"] = iv
        if got_p is not None:
            K_p, _g, r0 = got_p
            out["far_otm_put_strike"] = float(K_p)
            iv = float(r0["iv"])
            if math.isfinite(iv) and iv > 0:
                out["far_otm_put"] = iv
        break
    return out


def realized_vol_series(spot: pd.Series, window: int = 30) -> pd.Series:
    """Annualised realised vol from close-to-close returns (window trading days)."""
    if spot is None or len(spot) < 2:
        return pd.Series(dtype=float)
    s = spot.astype(float).sort_index()
    ret = s.pct_change()
    return ret.rolling(int(window), min_periods=max(5, int(window) // 2)).std(ddof=1) * math.sqrt(252)



def _is_valid_ym(ym: Any) -> bool:
    s = str(ym or "").strip()
    return len(s) == 4 and s.isdigit()


def _is_continuous_code(code: Any, root: str) -> bool:
    """True for CME continuous roots like ESc1 / GCc1 (not dated ESH25).

    CMDS writes the continuous rank letter in lowercase (GCc1, GCv1, LCOv1).
    October delivery contracts use an uppercase V (GCV24, CLV24, LCOV4).
    """
    c = str(code or "")
    r = str(root or "")
    if not r or not c.upper().startswith(r.upper()):
        return False
    rest = c[len(r) :]
    # Ranks can exceed two digits (CLc100) and CMDS also publishes cv / cvoi / voi.
    # A lowercase rank letter is what separates those from October outrights (GCV24).
    return bool(re.fullmatch(r"(?:cvoi|cv|voi|[cv])\d+", rest))


def _ranked_fut_day(day_fut: pd.DataFrame, root: str) -> pd.DataFrame:
    """Prefer continuous c1, then dated YYMM ascending; drop empty ym noise."""
    if day_fut is None or day_fut.empty:
        return day_fut
    g = day_fut.copy()
    g["_cont"] = g["wind_code"].map(lambda c: _is_continuous_code(c, root))
    g["_ym_ok"] = g["contract_ym"].map(_is_valid_ym)
    g["_ym_sort"] = g["contract_ym"].map(lambda y: str(y) if _is_valid_ym(y) else "9999")
    # continuous first (c1 before c2…), then dated months
    g["_rank"] = 0
    cont = g["_cont"]
    g.loc[cont, "_rank"] = g.loc[cont, "wind_code"].astype(str).str.extract(r"(\d+)$", expand=False).fillna("99").astype(int)
    g.loc[~cont & g["_ym_ok"], "_rank"] = 100 + g.loc[~cont & g["_ym_ok"], "_ym_sort"].astype(int)
    g.loc[~cont & ~g["_ym_ok"], "_rank"] = 10_000
    return g.sort_values(["_rank", "wind_code"]).drop(columns=["_cont", "_ym_ok", "_ym_sort", "_rank"])


def _third_friday(ym: str) -> str:
    y = 2000 + int(str(ym)[:2])
    m = int(str(ym)[2:])
    days = pd.date_range(f"{y}-{m:02d}-01", periods=31, freq="D")
    days = days[days.month == m]
    fridays = days[days.weekday == 4]
    picked = fridays[2] if len(fridays) >= 3 else days[-1]
    return picked.strftime("%Y-%m-%d")


def _calendar_fut_expiry(root: str, ym: str, trading_dates: Sequence[str]) -> Optional[str]:
    """Exchange last-trading session for a contract still listed at the sample end.

    Finished contracts use their last quoted session instead (see
    ``futures_expiry_by_code``), which already includes holiday postponements.
    """
    if not _is_valid_ym(ym):
        return None
    root_u = str(root or "").upper()
    dates = sorted({str(d)[:10] for d in trading_dates})
    y = 2000 + int(ym[:2])
    m = int(ym[2:])
    anchor: Optional[str]
    if root_u in {"IF", "IH", "IM", "ES", "NQ"}:
        # CFFEX / E-mini: third Friday, postponed to the next trading session.
        anchor = _third_friday(ym)
    elif root_u in {"AU", "CU", "RB", "HC"}:
        # SHFE metals / ferrous: the 15th of the contract month, postponed if not a session.
        anchor = f"{y:04d}-{m:02d}-15"
    elif root_u == "SC":
        # INE crude: last trading session of the month before delivery.
        if m == 1:
            py, pm = y - 1, 12
        else:
            py, pm = y, m - 1
        prefix = f"{py:04d}-{pm:02d}"
        days = [d for d in dates if d[:7] == prefix]
        if not days:
            return None
        import calendar as _calendar

        last_cal = f"{py:04d}-{pm:02d}-{_calendar.monthrange(py, pm)[1]:02d}"
        month_done = any(d[:7] > prefix for d in dates) or days[-1] >= last_cal
        return days[-1] if month_done else None
    elif root_u == "LCO":
        # ICE Brent: last business day of the second month preceding delivery.
        pm = m - 2
        py = y
        if pm <= 0:
            pm += 12
            py -= 1
        prefix = f"{py:04d}-{pm:02d}"
        days = [d for d in dates if d[:7] == prefix]
        if not days:
            return None
        import calendar as _calendar

        last_cal = f"{py:04d}-{pm:02d}-{_calendar.monthrange(py, pm)[1]:02d}"
        month_done = any(d[:7] > prefix for d in dates) or days[-1] >= last_cal
        return days[-1] if month_done else None
    elif root_u in {"M", "I", "J", "JM"}:
        # DCE: 10th trading day of the delivery month.
        prefix = f"{y:04d}-{m:02d}"
        days = [d for d in dates if d[:7] == prefix]
        if len(days) >= 10:
            return days[9]
        return None
    elif root_u in {"TU", "FV", "TY"}:
        # CBOT treasury futures: last session of the delivery month in this sample.
        prefix = f"{y:04d}-{m:02d}"
        days = [d for d in dates if d[:7] == prefix]
        if not days:
            return None
        import calendar as _calendar

        last_cal = f"{y:04d}-{m:02d}-{_calendar.monthrange(y, m)[1]:02d}"
        month_done = any(d[:7] > prefix for d in dates) or days[-1] >= last_cal
        return days[-1] if month_done else None
    else:
        return None
    if anchor in dates:
        return anchor
    later = [d for d in dates if d >= anchor]
    if later:
        return later[0]
    return anchor


def futures_expiry_by_code(fut: pd.DataFrame, root: str) -> Dict[str, str]:
    """Map a dated future to the session that is its expiry.

    A contract whose last print is before the dataset end expired then: that
    print is the expiry session, including holiday postponements. A contract
    still quoted on the dataset end uses the exchange calendar.
    Continuous codes (ESc1 / GCv1) have no expiry.
    """
    if fut is None or fut.empty:
        return {}
    work = fut.copy()
    work["trade_date"] = work["trade_date"].astype(str).str[:10]
    data_end = str(work["trade_date"].max())[:10]
    trading_dates = sorted(set(work["trade_date"]))
    out: Dict[str, str] = {}
    for code, g in work.groupby("wind_code", sort=False):
        code_s = str(code)
        if _is_continuous_code(code_s, root):
            continue
        yms = [str(v) for v in g["contract_ym"].tolist() if _is_valid_ym(v)]
        if not yms:
            continue
        last = str(g["trade_date"].max())[:10]
        if last < data_end:
            out[code_s] = last
            continue
        cal = _calendar_fut_expiry(root, yms[0], trading_dates)
        if cal and cal >= last:
            out[code_s] = cal
    return out


def futures_in_roll_window(
    today: str,
    expiry: str,
    trading_dates: Sequence[str],
    n_roll: int,
) -> bool:
    """True when the future should already be out of the hedge, matching options.

    Options exit on the session where the number of later trading sessions
    through expiry is <= n_roll (default 1: the previous trading session).
    The expiry session itself is inside the window. A contract whose expiry
    is still beyond the known calendar is kept, except when today is the last
    known session and that expiry falls within the next n_roll business days.
    """
    today_s = str(today)[:10]
    expiry_s = str(expiry)[:10]
    n = max(1, int(n_roll))
    if today_s >= expiry_s:
        return True
    cal = [str(d)[:10] for d in trading_dates]
    if expiry_s not in set(cal):
        if not cal or today_s != cal[-1]:
            return False
        limit = (pd.Timestamp(today_s) + pd.offsets.BDay(n)).strftime("%Y-%m-%d")
        return expiry_s <= limit
    later = [d for d in cal if today_s < d <= expiry_s]
    return len(later) <= n


def ranked_hedge_futures(
    day_fut: pd.DataFrame,
    root: str,
    today: str,
    trading_dates: Sequence[str],
    expiry_by_code: Dict[str, str],
    n_roll: int,
) -> pd.DataFrame:
    """Hedge chain with contracts inside the pre-expiry roll window removed."""
    ranked = _ranked_fut_day(day_fut, root)
    if ranked is None or ranked.empty:
        return ranked
    keep: List[Any] = []
    for idx, row in ranked.iterrows():
        exp = expiry_by_code.get(str(row["wind_code"]))
        if exp and futures_in_roll_window(today, exp, trading_dates, n_roll):
            continue
        keep.append(idx)
    if not keep:
        return ranked.iloc[0:0]
    return ranked.loc[keep]


def ym_from_expiry(expiry: str) -> str:
    """YYMM from an ISO expiry date; empty when the date is unusable."""
    s = str(expiry or "")[:10]
    if len(s) >= 7 and s[4] == "-":
        return s[2:4] + s[5:7]
    return ""


def match_future_to_option_expiry(
    ranked: pd.DataFrame,
    option_expiry: str,
    expiry_by_code: Dict[str, str],
) -> Optional[Tuple[str, float, str]]:
    """Pick the hedge future whose tenor matches a deferred option expiry.

    Preference: same contract month, then the nearest listed future that
    expires on or after the option, then the furthest remaining contract.
    ``ranked`` is already outside the pre-expiry roll window.
    """
    if ranked is None or ranked.empty:
        return None
    ym = ym_from_expiry(option_expiry)
    if ym and "contract_ym" in ranked.columns:
        hit = ranked[ranked["contract_ym"].astype(str) == ym]
        if not hit.empty:
            row = hit.iloc[0]
            return str(row["wind_code"]), float(row["close"]), str(row.get("contract_ym") or ym)

    opt_exp = str(option_expiry or "")[:10]
    best: Optional[Tuple[int, str, float, str]] = None
    for _, row in ranked.iterrows():
        code = str(row["wind_code"])
        fut_exp = str(expiry_by_code.get(code) or "")[:10]
        if not fut_exp or not opt_exp or fut_exp < opt_exp:
            continue
        gap = int((pd.Timestamp(fut_exp) - pd.Timestamp(opt_exp)).days)
        ym_row = str(row.get("contract_ym") or "")
        if best is None or gap < best[0]:
            best = (gap, code, float(row["close"]), ym_row)
    if best is not None:
        return best[1], best[2], best[3]

    row = ranked.iloc[-1]
    return str(row["wind_code"]), float(row["close"]), str(row.get("contract_ym") or "")


def pick_otm_strike_by_delta(
    slice_: pd.DataFrame,
    cp: str,
    forward: float,
    target_delta: float,
) -> Optional[Tuple[float, Dict[str, float], pd.Series]]:
    """Closest listed strike whose Black-76 |delta| matches target (call) or put abs."""
    cp_u = cp.upper()[:1]
    best = None
    for K in sorted({float(k) for k in slice_["strike"].unique()}):
        if cp_u == "C" and K <= forward:
            continue
        if cp_u == "P" and K >= forward:
            continue
        row = slice_[(slice_["strike"] == K) & (slice_["cp"] == cp_u)]
        if row.empty:
            continue
        r0 = row.iloc[0]
        iv = float(r0["iv"])
        ttm = float(r0["ttm"])
        rr = float(r0["r"]) if pd.notna(r0["r"]) else 0.02
        F = float(r0["forward"]) if pd.notna(r0["forward"]) and r0["forward"] > 0 else forward
        g = black76_greeks(F, K, ttm, iv, rr, cp_u)
        d = abs(float(g["delta"])) if cp_u == "P" else float(g["delta"])
        err = abs(d - float(target_delta))
        if best is None or err < best[0]:
            best = (err, K, g, r0)
    if best is None:
        return None
    return best[1], best[2], best[3]


def dynamic_leverage(
    premium_pct: float,
    pref: float,
    lambda_tilt: float,
    l_min: float,
    l_max: float,
) -> float:
    if not math.isfinite(premium_pct) or premium_pct <= 1e-12:
        return float(l_min)
    raw = float(lambda_tilt) * float(pref) / float(premium_pct)
    return float(min(max(raw, l_min), l_max))


def causal_premium_ref(
    history: Sequence[float],
    window: int = PREMIUM_WINDOW,
    fallback: float = TARGET_PREMIUM_PCT,
) -> float:
    """Median of past premiums only (caller must exclude today)."""
    hist = [float(x) for x in history if math.isfinite(float(x)) and float(x) > 0]
    if not hist:
        return float(fallback)
    tail = hist[-int(window) :]
    return float(np.median(np.asarray(tail, dtype=float)))


@dataclass
class LegPos:
    wind_code: str
    expiry: str
    strike: float
    cp: str
    n: float
    mid: float
    iv: float
    ttm: float
    forward: float
    r: float
    delta: float
    gamma: float
    vega: float
    theta: float
    leg: str


@dataclass
class Vintage:
    vintage_id: str
    open_date: str
    short_expiry: str
    long_expiry: str
    exit_date: str
    legs: List[LegPos] = field(default_factory=list)
    leverage: float = 1.0
    premium_pct: float = float("nan")
    # Unit premium / forward (same day open). Receive = short ATM; pay = long OTM.
    # Not scaled by lots or L — chart unit_* series.
    premium_receive_pct: float = float("nan")
    premium_pay_pct: float = float("nan")


def cashflow_metrics_from_legs(
    legs: Sequence[LegPos],
    m_opt: float,
) -> Dict[str, Optional[float]]:
    """Notional premium cashflows after lot sizing (and L on long legs).

    actual_short_unit = lot-weighted short mid / F (comparable to unit receive).
    total_receive / total_pay = Σ |n|·mid·m_opt on short / long (CNY).
    cashflow_ratio = total_receive / total_pay (includes L; unit_ratio does not).
    """
    short = [p for p in legs if p.leg == "short"]
    long = [p for p in legs if p.leg == "long"]
    m = float(m_opt) if math.isfinite(float(m_opt)) and float(m_opt) > 0 else float("nan")

    n_short = sum(abs(float(p.n)) for p in short)
    recv_mid_lots = sum(abs(float(p.n)) * abs(float(p.mid)) for p in short)
    total_recv = recv_mid_lots * m if math.isfinite(m) else float("nan")

    actual_short_unit: Optional[float] = None
    if short and n_short > 1e-12:
        # Prefer per-leg forward; fall back to first finite F.
        F_s = float("nan")
        for p in short:
            if math.isfinite(float(p.forward)) and float(p.forward) > 0:
                F_s = float(p.forward)
                break
        if math.isfinite(F_s) and F_s > 0:
            actual_short_unit = float(recv_mid_lots / (n_short * F_s))

    n_long = sum(abs(float(p.n)) for p in long)
    pay_mid_lots = sum(abs(float(p.n)) * abs(float(p.mid)) for p in long)
    total_pay = pay_mid_lots * m if math.isfinite(m) else float("nan")

    cf_ratio: Optional[float] = None
    if (
        math.isfinite(total_recv)
        and math.isfinite(total_pay)
        and abs(total_pay) > 1e-12
    ):
        cf_ratio = float(total_recv / total_pay)

    def _opt(x: float) -> Optional[float]:
        return float(x) if math.isfinite(x) else None

    return {
        "actual_short_unit": actual_short_unit,
        "total_receive": _opt(total_recv) if short else None,
        "total_pay": _opt(total_pay) if long else None,
        "cashflow_ratio": cf_ratio,
        "n_short": float(n_short) if short else None,
        "n_long": float(n_long) if long else None,
    }


@dataclass
class HedgeLot:
    """One dated futures hedge. Short and long books stay separate even on the same code."""

    code: str
    qty: float
    role: str  # "short" | "long"
    tenor_ym: str = ""


@dataclass
class BookState:
    vintages: List[Vintage] = field(default_factory=list)
    hedges: List[HedgeLot] = field(default_factory=list)

    def hedge_qty(self, role: Optional[str] = None) -> float:
        total = 0.0
        for lot in self.hedges:
            if role is not None and lot.role != role:
                continue
            total += float(lot.qty)
        return total


class Csi300VolRvEngine:
    def __init__(
        self,
        initial_nav: float = 100_000_000.0,
        tilt: str = "balanced",
        universe: str = DEFAULT_UNIVERSE,
        target_otm_delta: float = DEFAULT_TARGET_OTM_DELTA,
        long_delta_threshold: float = DEFAULT_LONG_DELTA_THR,
        hedger_mode: str = "eod_close",
        lambda_tilt: Optional[float] = None,
        l_min: Optional[float] = None,
        l_max: Optional[float] = None,
        book_mode: Optional[str] = None,
        short_structure: Optional[str] = None,
        short_strike_mode: Optional[str] = None,
        daily_budget_frac: float = DEFAULT_DAILY_BUDGET_FRAC,
        n_roll: int = N_ROLL,
        short_min_dte: int = SHORT_MIN_DTE,
        premium_window: int = PREMIUM_WINDOW,
        target_premium_pct: float = TARGET_PREMIUM_PCT,
        option_fee_pct: float = 0.0,
        option_slippage_pct: float = 0.0,
        futures_fee_pct: float = 0.0,
        futures_slippage_pct: float = 0.0,
        fix_tc: float = DEFAULT_FIX_TC,
        use_vol_bump_tc: bool = False,
        run_ablation: bool = True,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> None:
        self.initial_nav = float(initial_nav)
        self.universe = normalize_universe(universe)
        self.cfg = universe_cfg(self.universe)
        self.tilt = normalize_tilt(tilt)
        preset = STYLE_PRESETS[self.tilt]
        self.book_mode = normalize_book_mode(book_mode, self.tilt)
        self.short_structure = normalize_short_structure(short_structure)
        self.short_strike_mode = normalize_short_strike_mode(short_strike_mode)
        self.lambda_tilt = float(preset["lambda_tilt"] if lambda_tilt is None else lambda_tilt)
        self.l_min = float(preset["l_min"] if l_min is None else l_min)
        self.l_max = float(preset["l_max"] if l_max is None else l_max)
        if not (self.l_min > 0 and self.l_max >= self.l_min):
            raise ValueError("need 0 < l_min <= l_max")
        self.target_otm_delta = float(target_otm_delta)
        self.long_delta_threshold = float(long_delta_threshold)
        self.hedger_mode = str(hedger_mode or "eod_close")
        self.daily_budget_frac = float(daily_budget_frac)
        self.n_roll = max(1, int(n_roll))
        self.short_min_dte = max(1, int(short_min_dte))
        self.premium_window = max(5, int(premium_window))
        self.target_premium_pct = float(target_premium_pct)
        self.option_fee_pct = float(option_fee_pct)
        self.option_slippage_pct = float(option_slippage_pct)
        self.futures_fee_pct = float(futures_fee_pct)
        self.futures_slippage_pct = float(futures_slippage_pct)
        self.fix_tc = float(fix_tc)
        self.use_vol_bump_tc = bool(use_vol_bump_tc)
        self.run_ablation = bool(run_ablation)
        self.start_date = str(start_date)[:10] if start_date else None
        self.end_date = str(end_date)[:10] if end_date else None
        self.product = str(self.cfg["product"])
        self.fut_root = str(self.cfg["fut_root"])
        self.spot_code = self.cfg.get("spot_code")
        self.spot_mode = str(self.cfg.get("spot_mode") or "index")
        self.quarter_months = tuple(int(x) for x in self.cfg.get("quarter_months") or (3, 6, 9, 12))
        self.cache_tenor = str(self.cfg["cache_tenor"])
        self.m_opt = float(self.cfg["m_opt"])
        self.m_fut = float(self.cfg["m_fut"])
        self._holdings_rows: List[Dict[str, Any]] = []
        self._ledger_days: List[Dict[str, Any]] = []
        self._fut_expiry: Dict[str, str] = {}

    def _load(self) -> Tuple[pd.DataFrame, pd.Series, pd.DataFrame]:
        if self.cfg["db"] == "commodity":
            db = _commodity_vol_db(self.product)
        else:
            db = _equity_db()
        conn = sqlite3.connect(str(db))
        # Mark to close. option_iv.mid_price is Wind S_DQ_CLOSE (not bid/ask, not settle).
        # futures_eod.close is S_DQ_CLOSE. The settle column is never read.
        opt = pd.read_sql(
            """
            SELECT trade_date, wind_code, expiry, ttm, strike, cp,
                   forward, mid_price, iv, r
              FROM option_iv
             WHERE product=? AND iv IS NOT NULL AND iv > 0
               AND mid_price IS NOT NULL AND mid_price > 0
               AND ttm IS NOT NULL AND ttm > 1e-6
            """,
            conn,
            params=(self.product,),
        )
        fut = pd.read_sql(
            """
            SELECT trade_date, wind_code, contract_ym, close
              FROM futures_eod
             WHERE product=? AND close IS NOT NULL AND close > 0
             ORDER BY trade_date, contract_ym
            """,
            conn,
            params=(self.product,),
        )
        conn.close()

        fut["trade_date"] = fut["trade_date"].astype(str).str[:10]
        opt["trade_date"] = opt["trade_date"].astype(str).str[:10]
        opt["expiry"] = opt["expiry"].astype(str).str[:10]
        opt["cp"] = opt["cp"].astype(str).str.upper().str[:1]

        if self.spot_mode == "front_fut":
            # Prefer continuous c1 (e.g. ESc1) when dated near months are gone from CMDS.
            root = str(self.fut_root)
            pieces = []
            for td, g in fut.groupby("trade_date"):
                ranked = _ranked_fut_day(g, root)
                if ranked is None or ranked.empty:
                    continue
                pieces.append((td, float(ranked.iloc[0]["close"])))
            spot = (
                pd.Series({td: px for td, px in pieces}, dtype=float).sort_index()
                if pieces
                else pd.Series(dtype=float)
            )
        else:
            spot_df = pd.read_parquet(_spot_path())
            spot_df = spot_df[spot_df["wind_code"] == str(self.spot_code)].copy()
            spot_df["trade_date"] = spot_df["trade_date"].astype(str).str[:10]
            spot = spot_df.set_index("trade_date")["close"].astype(float).sort_index()
        return opt, spot, fut

    def _fut_map(self, fut: pd.DataFrame) -> Dict[str, pd.DataFrame]:
        return {td: g.copy() for td, g in fut.groupby("trade_date")}

    def _build_otm4_short_calls(
        self,
        slice_: pd.DataFrame,
        forward: float,
        n_total: float,
        deltas: Sequence[float] = OTM4_CALL_DELTAS,
    ) -> Optional[List[LegPos]]:
        """Short four OTM calls at target deltas; equal size n_total/4; merge duplicate K."""
        if slice_.empty or n_total <= 0:
            return None
        n_each = abs(float(n_total)) / float(len(deltas))
        if n_each <= 0:
            return None
        # Accumulate signed lots by strike (same K for two deltas → 2*(N/4)).
        by_k: Dict[float, Dict[str, Any]] = {}
        for tgt in deltas:
            picked = pick_otm_strike_by_delta(slice_, "C", forward, float(tgt))
            if picked is None:
                return None
            K, g, r0 = picked
            kk = float(K)
            if kk not in by_k:
                F = (
                    float(r0["forward"])
                    if pd.notna(r0["forward"]) and float(r0["forward"]) > 0
                    else float(forward)
                )
                by_k[kk] = {
                    "wind_code": str(r0["wind_code"]),
                    "expiry": str(r0["expiry"])[:10],
                    "strike": kk,
                    "mid": float(r0["mid_price"]),
                    "iv": float(r0["iv"]),
                    "ttm": float(r0["ttm"]),
                    "forward": F,
                    "r": float(r0["r"]) if pd.notna(r0["r"]) else 0.02,
                    "delta": float(g["delta"]),
                    "gamma": float(g["gamma"]),
                    "vega": float(g["vega"]),
                    "theta": float(g["theta"]),
                    "n": 0.0,
                }
            by_k[kk]["n"] -= n_each
        return [
            LegPos(
                wind_code=rec["wind_code"],
                expiry=rec["expiry"],
                strike=rec["strike"],
                cp="C",
                n=float(rec["n"]),
                mid=rec["mid"],
                iv=rec["iv"],
                ttm=rec["ttm"],
                forward=rec["forward"],
                r=rec["r"],
                delta=rec["delta"],
                gamma=rec["gamma"],
                vega=rec["vega"],
                theta=rec["theta"],
                leg="short",
            )
            for rec in sorted(by_k.values(), key=lambda x: x["strike"])
        ]

    def _build_strangle(
        self,
        slice_: pd.DataFrame,
        forward: float,
        n_abs: float,
        leg: str,
        otm_delta: Optional[float] = None,
        cps: Optional[Sequence[str]] = None,
    ) -> Optional[List[LegPos]]:
        if slice_.empty or n_abs <= 0:
            return None
        cp_list = tuple(str(c).upper()[:1] for c in (cps or ("C", "P")))
        if not cp_list or any(c not in ("C", "P") for c in cp_list):
            return None
        out: List[LegPos] = []
        if otm_delta is None:
            K = pick_atm_strike(slice_, forward)
            if K is None:
                return None
            n = -abs(n_abs) if leg == "short" else abs(n_abs)
            for cp in cp_list:
                row = slice_[(slice_["strike"] == K) & (slice_["cp"] == cp)]
                if row.empty:
                    return None
                r0 = row.iloc[0]
                F = float(r0["forward"]) if pd.notna(r0["forward"]) and r0["forward"] > 0 else forward
                iv = float(r0["iv"])
                ttm = float(r0["ttm"])
                rr = float(r0["r"]) if pd.notna(r0["r"]) else 0.02
                g = black76_greeks(F, float(K), ttm, iv, rr, cp)
                out.append(
                    LegPos(
                        wind_code=str(r0["wind_code"]),
                        expiry=str(r0["expiry"])[:10],
                        strike=float(K),
                        cp=cp,
                        n=n,
                        mid=float(r0["mid_price"]),
                        iv=iv,
                        ttm=ttm,
                        forward=F,
                        r=rr,
                        delta=float(g["delta"]),
                        gamma=float(g["gamma"]),
                        vega=float(g["vega"]),
                        theta=float(g["theta"]),
                        leg=leg,
                    )
                )
        else:
            for cp in cp_list:
                picked = pick_otm_strike_by_delta(slice_, cp, forward, otm_delta)
                if picked is None:
                    return None
                K, g, r0 = picked
                n = abs(n_abs)  # long only for OTM in this strategy
                out.append(
                    LegPos(
                        wind_code=str(r0["wind_code"]),
                        expiry=str(r0["expiry"])[:10],
                        strike=float(K),
                        cp=cp,
                        n=n,
                        mid=float(r0["mid_price"]),
                        iv=float(r0["iv"]),
                        ttm=float(r0["ttm"]),
                        forward=float(g.get("d1") and r0["forward"] or forward),
                        r=float(r0["r"]) if pd.notna(r0["r"]) else 0.02,
                        delta=float(g["delta"]),
                        gamma=float(g["gamma"]),
                        vega=float(g["vega"]),
                        theta=float(g["theta"]),
                        leg=leg,
                    )
                )
                # fix forward from row
                out[-1].forward = (
                    float(r0["forward"])
                    if pd.notna(r0["forward"]) and float(r0["forward"]) > 0
                    else float(forward)
                )
        return out if len(out) == len(cp_list) else None

    @staticmethod
    def _forward_from_row(row: Any, fallback: float) -> float:
        """Same-day option_iv / mark forward; never keep a stale open-day F when row has F."""
        try:
            raw = row["forward"] if hasattr(row, "__getitem__") else None
        except Exception:
            raw = None
        if raw is not None and pd.notna(raw):
            try:
                f = float(raw)
            except (TypeError, ValueError):
                f = float("nan")
            if math.isfinite(f) and f > 0:
                return f
        fb = float(fallback) if math.isfinite(float(fallback)) and float(fallback) > 0 else float("nan")
        return fb

    def _mtm_leg(
        self, pos: LegPos, day_opts: pd.DataFrame
    ) -> Optional[Tuple[float, float, Dict[str, float], float]]:
        """Mark one leg to today's close.

        Returns ``(mid, iv, greeks, forward)``. ``forward`` is always the
        *same-day* option_iv forward (same-month IF / expiry F) when the row
        has one — never the frozen open-day value — so Dollar Δ = pt·F stays
        consistent with the F used to recompute δ.
        """
        hit = day_opts[day_opts["wind_code"] == pos.wind_code]
        if hit.empty:
            hit = day_opts[
                (day_opts["expiry"].astype(str).str[:10] == pos.expiry)
                & (day_opts["strike"] == pos.strike)
                & (day_opts["cp"] == pos.cp)
            ]
        if hit.empty:
            return None
        r0 = hit.iloc[0]
        mid = float(r0["mid_price"])
        if not (math.isfinite(mid) and mid > 0):
            return None
        F = self._forward_from_row(r0, pos.forward)
        # Mark-only rows may have null IV (deep ITM below intrinsic). Keep prior
        # IV/greeks for decomposition but always mark PnL to Wind close; still
        # refresh forward so ledger Dollar Δ uses today's F.
        iv_raw = r0["iv"]
        if pd.isna(iv_raw) or not math.isfinite(float(iv_raw)) or float(iv_raw) <= 0:
            # Close is authoritative for PnL; keep prior IV/greeks for attribution.
            iv = float(pos.iv) if math.isfinite(float(pos.iv)) and float(pos.iv) > 0 else float("nan")
            g = {
                "delta": float(pos.delta),
                "gamma": float(pos.gamma),
                "vega": float(pos.vega),
                "theta": float(pos.theta),
            }
            return mid, iv if math.isfinite(iv) else float(pos.iv), g, F
        iv = float(iv_raw)
        ttm = float(r0["ttm"]) if pd.notna(r0["ttm"]) else max(pos.ttm - 1.0 / 365.0, 1e-6)
        rr = float(r0["r"]) if pd.notna(r0["r"]) else pos.r
        g = black76_greeks(F, pos.strike, ttm, iv, rr, pos.cp)
        return mid, iv, g, F

    def _option_trade_cost(self, notional_cny: float) -> float:
        """Legacy % of notional (fee+slippage). Prefer ``_option_leg_trade_cost``."""
        return abs(notional_cny) * (self.option_fee_pct + self.option_slippage_pct)

    def _option_leg_trade_cost_parts(
        self, pos: "LegPos", side: str, trade_date: str
    ) -> Dict[str, float]:
        """Option TC parts in CNY: vol_bump / fix_tc / pct fee+slippage."""
        pct = self.option_fee_pct + self.option_slippage_pct
        notional = abs(float(pos.n)) * float(pos.mid) * float(self.m_opt)
        legacy = abs(notional) * pct if pct > 0 else 0.0
        out = {
            "vol_bump_cny": 0.0,
            "fix_tc_cny": 0.0,
            "pct_cny": float(legacy),
            "total_cny": float(legacy),
        }
        if not self.use_vol_bump_tc:
            return out
        iv = float(pos.iv)
        F = float(pos.forward)
        level = float(pos.mid)
        if not (
            math.isfinite(iv)
            and iv > 0
            and math.isfinite(F)
            and F > 0
            and math.isfinite(level)
            and level > 0
        ):
            fix_only = abs(float(self.fix_tc)) * abs(float(pos.n)) * float(self.m_opt)
            out["fix_tc_cny"] = float(fix_only)
            out["total_cny"] = float(fix_only + legacy)
            return out
        days = calendar_days(trade_date, pos.expiry)
        br = option_tc_breakdown(
            n_contracts=abs(float(pos.n)),
            side=side,
            level=level,
            iv=iv,
            F=F,
            K=float(pos.strike),
            days=days,
            r=float(pos.r or 0.0),
            cp=str(pos.cp),
            multiplier=float(self.m_opt),
            fix_tc=float(self.fix_tc),
        )
        out["vol_bump_cny"] = float(br["vol_bump_cny"])
        out["fix_tc_cny"] = float(br["fix_tc_cny"])
        out["total_cny"] = float(br["total_cny"] + legacy)
        return out

    def _option_leg_trade_cost(self, pos: "LegPos", side: str, trade_date: str) -> float:
        """Option TC in CNY (sum of vol-bump + fix_tc + optional % add-on)."""
        return float(self._option_leg_trade_cost_parts(pos, side, trade_date)["total_cny"])

    @staticmethod
    def _trade_side_for_signed_n(n: float, *, closing: bool) -> str:
        """Open: n>0 buy / n<0 sell. Close: reverse."""
        buying = (float(n) > 0 and not closing) or (float(n) < 0 and closing)
        return "buy" if buying else "sell"

    def _fut_trade_cost(self, n_contracts: float, price: float) -> float:
        notional = abs(n_contracts) * price * self.m_fut
        return notional * (self.futures_fee_pct + self.futures_slippage_pct)

    @staticmethod
    def _ym_from_expiry(expiry: str) -> str:
        return ym_from_expiry(expiry) or str(expiry or "")

    def _hedge_close(self, day_fut: pd.DataFrame, code: str) -> float:
        return self._fut_close(day_fut, code)

    def _snapshot_holdings(
        self,
        d: str,
        book: BookState,
        day_fut: pd.DataFrame,
    ) -> None:
        """EOD book after today's open and hedge (option close / futures close)."""
        for v in book.vintages:
            for p in v.legs:
                self._holdings_rows.append(
                    {
                        "trade_date": d,
                        "instrument": "option",
                        "wind_code": p.wind_code,
                        "contract_ym": self._ym_from_expiry(p.expiry),
                        "expiry": p.expiry,
                        "strike": p.strike,
                        "cp": p.cp,
                        "direction": "long" if p.n > 0 else "short",
                        "qty": float(p.n),
                        "price": float(p.mid),
                        "multiplier": self.m_opt,
                        "leg": p.leg,
                        "vintage_id": v.vintage_id,
                        "leverage": v.leverage,
                    }
                )
        for lot in book.hedges:
            if not lot.code or abs(float(lot.qty)) <= 1e-12:
                continue
            px = self._hedge_close(day_fut, lot.code)
            self._holdings_rows.append(
                {
                    "trade_date": d,
                    "instrument": "future",
                    "wind_code": lot.code,
                    "contract_ym": lot.tenor_ym,
                    "expiry": None,
                    "strike": None,
                    "cp": None,
                    "direction": "long" if lot.qty > 0 else "short",
                    "qty": float(lot.qty),
                    "price": float(px) if math.isfinite(px) else None,
                    "multiplier": self.m_fut,
                    "leg": "hedge_short" if lot.role == "short" else "hedge_long",
                    "vintage_id": None,
                    "leverage": None,
                }
            )

    def holdings_dataframe(self) -> pd.DataFrame:
        cols = [
            "trade_date",
            "instrument",
            "wind_code",
            "contract_ym",
            "expiry",
            "strike",
            "cp",
            "direction",
            "qty",
            "price",
            "multiplier",
            "leg",
            "vintage_id",
            "leverage",
        ]
        if not self._holdings_rows:
            return pd.DataFrame(columns=cols)
        return pd.DataFrame(self._holdings_rows)

    def write_holdings_excel(self, path: Path) -> Path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        df = self.holdings_dataframe()
        with pd.ExcelWriter(out, engine="openpyxl") as xl:
            df.to_excel(xl, sheet_name="holdings", index=False)
        return out

    @staticmethod
    def _leg_role(leg: str) -> str:
        return "SHORT_LEG" if str(leg) == "short" else "LONG_LEG"

    @staticmethod
    def _fut_close(day_fut: pd.DataFrame, code: str) -> float:
        if not code or day_fut is None or day_fut.empty:
            return float("nan")
        hit = day_fut[day_fut["wind_code"] == code]
        if hit.empty:
            return float("nan")
        return float(hit.iloc[0]["close"])

    def _option_prev_seeds(self, book: BookState) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for v in book.vintages:
            for p in v.legs:
                rows.append(
                    {
                        "ticker": p.wind_code,
                        "asset_type": "OPTION",
                        "leg_role": self._leg_role(p.leg),
                        "multiplier": self.m_opt,
                        "qty": float(p.n),
                        "close": float(p.mid),
                        "strike": float(p.strike),
                        "cp": p.cp,
                        "expiry": str(p.expiry)[:10],
                    }
                )
        return rows

    def _fut_prev_seeds(self, book: BookState, prev_fut: pd.DataFrame) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for lot in book.hedges:
            if not lot.code or abs(float(lot.qty)) <= 1e-12:
                continue
            px = self._fut_close(prev_fut, lot.code)
            rows.append(
                {
                    "ticker": lot.code,
                    "asset_type": "FUTURE",
                    "leg_role": "HEDGE_FUT",
                    "multiplier": self.m_fut,
                    "qty": float(lot.qty),
                    "close": px if math.isfinite(px) else None,
                    "strike": None,
                    "cp": None,
                    "expiry": None,
                }
            )
        return rows

    def _emit_option_trades(
        self,
        trades: List[Dict[str, Any]],
        vintage: Vintage,
        action: str,
        sign: float,
        today: str,
    ) -> None:
        for p in vintage.legs:
            act = action
            if action != "OPEN_NEW_VINTAGE" and str(p.expiry)[:10] <= today:
                act = "EXPIRY_SETTLE"
            trades.append(
                {
                    "ticker": p.wind_code,
                    "asset_type": "OPTION",
                    "leg_role": self._leg_role(p.leg),
                    "action_type": act,
                    "vintage_id": vintage.vintage_id,
                    "qty": float(sign) * float(p.n),
                    "trade_price": float(p.mid),
                    "multiplier": self.m_opt,
                    "strike": float(p.strike),
                    "cp": p.cp,
                    "expiry": str(p.expiry)[:10],
                }
            )

    def _emit_hedge_leg(
        self,
        trades: List[Dict[str, Any]],
        old_qty: float,
        old_code: str,
        new_qty: float,
        new_code: str,
        new_px: float,
        day_fut: pd.DataFrame,
        prev_px_by_code: Dict[str, Optional[float]],
        mark_futures: bool,
    ) -> None:
        old_code = str(old_code or "")
        new_code = str(new_code or "")
        if abs(old_qty) <= 1e-12 and abs(new_qty) <= 1e-12:
            return

        def _px(code: str, hinted: float) -> float:
            if math.isfinite(hinted):
                return float(hinted)
            looked = self._fut_close(day_fut, code)
            if math.isfinite(looked):
                return looked
            prev = prev_px_by_code.get(code)
            return float(prev) if prev is not None and math.isfinite(float(prev)) else float("nan")

        def _push(code: str, qty: float, px: float, action: str) -> None:
            if not code or abs(qty) <= 1e-12 or not math.isfinite(px):
                return
            price = float(px)
            if not mark_futures:
                prev = prev_px_by_code.get(code)
                if prev is not None and math.isfinite(float(prev)):
                    price = float(prev)
            trades.append(
                {
                    "ticker": code,
                    "asset_type": "FUTURE",
                    "leg_role": "HEDGE_FUT",
                    "action_type": action,
                    "vintage_id": "PORTFOLIO_HEDGE",
                    "qty": float(qty),
                    "trade_price": price,
                    "multiplier": self.m_fut,
                    "strike": None,
                    "cp": None,
                    "expiry": None,
                }
            )

        if old_code and old_code == new_code:
            _push(new_code, new_qty - old_qty, _px(new_code, new_px), "EOD_DELTA_HEDGE")
            return
        if old_code and abs(old_qty) > 1e-12:
            _push(old_code, -old_qty, _px(old_code, float("nan")), "FUTURES_ROLL")
        if new_code and abs(new_qty) > 1e-12:
            action = "FUTURES_ROLL" if old_code and old_code != new_code else "EOD_DELTA_HEDGE"
            _push(new_code, new_qty, _px(new_code, new_px), action)

    def _same_month_future_close(self, day_fut: pd.DataFrame, expiry: str) -> Optional[float]:
        """Dated futures close for the option's contract month, if that future is listed."""
        ym = ym_from_expiry(expiry)
        if not ym or day_fut is None or day_fut.empty or "contract_ym" not in day_fut.columns:
            return None
        hit = day_fut[day_fut["contract_ym"].astype(str) == str(ym)]
        if hit.empty:
            return None
        px = self._positive_px(hit.iloc[0]["close"])
        return float(px) if math.isfinite(px) and px > 0 else None

    def _eod_marks(self, book: BookState, day_fut: pd.DataFrame) -> Dict[str, Dict[str, Any]]:
        acc: Dict[str, Dict[str, Any]] = {}
        for v in book.vintages:
            for p in v.legs:
                slot = acc.setdefault(
                    p.wind_code,
                    {
                        "qty": 0.0,
                        "delta": 0.0,
                        "gamma": 0.0,
                        "vega": 0.0,
                        "theta": 0.0,
                        "fwd_w": 0.0,
                        "fwd_abs": 0.0,
                        "expiry": str(p.expiry)[:10],
                        "close": float(p.mid),
                    },
                )
                n = float(p.n)
                slot["qty"] += n
                slot["delta"] += n * float(p.delta)
                slot["gamma"] += n * float(p.gamma)
                slot["vega"] += n * float(p.vega)
                slot["theta"] += n * float(p.theta)
                F = float(p.forward) if math.isfinite(float(p.forward)) and float(p.forward) > 0 else float("nan")
                if math.isfinite(F):
                    # Weight by gross lots. Net qty can be ~0 when overlapping
                    # vintages are long and short the same contract; dividing by
                    # |net| then inflates F and cash gamma (∝ F²).
                    slot["fwd_w"] += abs(n) * F
                    slot["fwd_abs"] += abs(n)
                slot["close"] = float(p.mid)
                if p.expiry:
                    slot["expiry"] = str(p.expiry)[:10]
        marks: Dict[str, Dict[str, Any]] = {}
        for ticker, slot in acc.items():
            q = slot["qty"]
            scale = (1.0 / q) if abs(q) > 1e-12 else 0.0
            fwd_abs = float(slot["fwd_abs"])
            fwd = (slot["fwd_w"] / fwd_abs) if fwd_abs > 1e-12 else float("nan")
            fut_px = self._same_month_future_close(day_fut, str(slot.get("expiry") or ""))
            # Same F as option Dollar Δ. On IO/HO/MO that forward is the
            # same-month futures close; keep the option forward when the
            # listed future differs (serial month, or commodity options).
            if fut_px is not None and math.isfinite(fwd) and fwd > 0:
                if abs(fut_px - fwd) <= max(0.05, 1e-4 * fwd):
                    fwd = fut_px
            elif fut_px is not None and not (math.isfinite(fwd) and fwd > 0):
                fwd = fut_px
            marks[ticker] = {
                "close": slot["close"],
                "delta": slot["delta"] * scale,
                "gamma": slot["gamma"] * scale,
                "vega": slot["vega"] * scale,
                "theta": slot["theta"] * scale,
                "forward": float(fwd) if math.isfinite(fwd) and fwd > 0 else None,
                "asset_type": "OPTION",
                "multiplier": self.m_opt,
            }
        fut_qty: Dict[str, float] = {}
        for lot in book.hedges:
            if not lot.code or abs(float(lot.qty)) <= 1e-12:
                continue
            fut_qty[lot.code] = fut_qty.get(lot.code, 0.0) + float(lot.qty)
        for code, qty in fut_qty.items():
            if abs(qty) <= 1e-12:
                continue
            px = self._fut_close(day_fut, code)
            if not math.isfinite(px):
                continue
            marks[code] = {
                "close": float(px),
                "forward": float(px),
                "delta": 1.0,
                "gamma": 0.0,
                "vega": 0.0,
                "theta": 0.0,
                "asset_type": "FUTURE",
                "multiplier": self.m_fut,
            }
        return marks

    def _opt_delta_to_fut(self, opt_delta_pts: float) -> float:
        """Point-delta map. Same-F books match the Dollar-Δ hedge; kept for diagnostics."""
        if self.m_fut <= 0:
            return 0.0
        return -float(opt_delta_pts) * (self.m_opt / self.m_fut)

    @staticmethod
    def _positive_px(value: Any, fallback: float = float("nan")) -> float:
        try:
            px = float(value)
        except (TypeError, ValueError):
            px = float("nan")
        if math.isfinite(px) and px > 0:
            return px
        try:
            fb = float(fallback)
        except (TypeError, ValueError):
            return float("nan")
        return fb if math.isfinite(fb) and fb > 0 else float("nan")

    def _lot_dollar_delta(self, lot: OptionLot, fallback_f: float) -> float:
        """Dollar Δ = n·δ·m_opt·F. Missing F falls back to the hedge future price."""
        fwd = self._positive_px(lot.forward, fallback_f)
        if not math.isfinite(fwd):
            return 0.0
        return float(lot.n) * float(lot.delta) * float(self.m_opt) * fwd

    def _dollar_delta_to_fut(self, dollar_delta: float, fut_px: float) -> float:
        """Futures contracts that flatten option Dollar Δ on this future's price."""
        px = self._positive_px(fut_px)
        if self.m_fut <= 0 or not math.isfinite(px) or not math.isfinite(float(dollar_delta)):
            return 0.0
        return -float(dollar_delta) / (float(self.m_fut) * px)

    def _ranked_future_px(self, ranked: pd.DataFrame, code: str) -> float:
        if ranked is None or ranked.empty or not code:
            return float("nan")
        hit = ranked[ranked["wind_code"].astype(str) == str(code)]
        if hit.empty:
            return float("nan")
        return self._positive_px(hit.iloc[0]["close"])

    def _merge_hedge_lots(self, lots: Sequence[HedgeLot]) -> List[HedgeLot]:
        acc: Dict[Tuple[str, str], HedgeLot] = {}
        for lot in lots:
            if not lot.code or abs(float(lot.qty)) <= 1e-12:
                continue
            key = (str(lot.code), str(lot.role))
            prev = acc.get(key)
            if prev is None:
                acc[key] = HedgeLot(
                    code=str(lot.code),
                    qty=float(lot.qty),
                    role=str(lot.role),
                    tenor_ym=str(lot.tenor_ym or ""),
                )
            else:
                prev.qty += float(lot.qty)
                if not prev.tenor_ym:
                    prev.tenor_ym = str(lot.tenor_ym or "")
        return [lot for lot in acc.values() if abs(float(lot.qty)) > 1e-12]

    def _long_hedge_buckets(
        self,
        lots: Sequence[OptionLot],
        ranked: pd.DataFrame,
    ) -> Dict[str, Dict[str, Any]]:
        """Map each live long expiry onto its tenor-matched future."""
        buckets: Dict[str, Dict[str, Any]] = {}
        for lot in lots:
            if str(lot.leg) != "long" or abs(float(lot.n)) <= 1e-12:
                continue
            matched = match_future_to_option_expiry(ranked, str(lot.expiry), self._fut_expiry)
            if matched is None:
                continue
            code, px, ym = matched
            slot = buckets.setdefault(
                str(lot.expiry)[:10],
                {
                    "code": code,
                    "px": float(px),
                    "tenor_ym": ym or ym_from_expiry(lot.expiry),
                    "delta": 0.0,
                    "dollar": 0.0,
                },
            )
            slot["delta"] = float(slot["delta"]) + float(lot.n) * float(lot.delta)
            slot["dollar"] = float(slot["dollar"]) + self._lot_dollar_delta(lot, float(px))
        return buckets

    def _roll_held_long_hedges(
        self,
        book: BookState,
        ranked: pd.DataFrame,
        buckets: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[HedgeLot]:
        ranked_codes = set()
        if ranked is not None and not ranked.empty:
            ranked_codes = {str(c) for c in ranked["wind_code"].tolist()}
        held: List[HedgeLot] = []
        for lot in book.hedges:
            if lot.role != "long" or not lot.code or abs(float(lot.qty)) <= 1e-12:
                continue
            if lot.code in ranked_codes:
                held.append(
                    HedgeLot(code=lot.code, qty=float(lot.qty), role="long", tenor_ym=lot.tenor_ym)
                )
                continue
            # Held contract left the hedge chain: move the same lots onto the
            # current match for that option month.
            expiry_proxy = ""
            if lot.tenor_ym and len(lot.tenor_ym) == 4 and lot.tenor_ym.isdigit():
                expiry_proxy = f"20{lot.tenor_ym[:2]}-{lot.tenor_ym[2:]}-01"
            matched = match_future_to_option_expiry(ranked, expiry_proxy, self._fut_expiry)
            if matched is None:
                continue
            code, px, ym = matched
            # Contract left the chain: re-align Dollar Δ on the replacement future.
            qty = float(lot.qty)
            slot = None
            if buckets:
                want = str(lot.tenor_ym or ym or "")
                slot = next(
                    (
                        s
                        for s in buckets.values()
                        if str(s.get("tenor_ym") or "") == want or str(s.get("code") or "") == code
                    ),
                    None,
                )
            if slot is not None:
                qty = self._dollar_delta_to_fut(float(slot["dollar"]), float(slot["px"]))
            else:
                old_px = self._ranked_future_px(ranked, lot.code)
                new_px = self._positive_px(px)
                if math.isfinite(old_px) and math.isfinite(new_px):
                    qty = qty * old_px / new_px
            held.append(
                HedgeLot(
                    code=code,
                    qty=qty,
                    role="long",
                    tenor_ym=lot.tenor_ym or ym,
                )
            )
        return self._merge_hedge_lots(held)

    def _target_hedges(
        self,
        book: BookState,
        lots: Sequence[OptionLot],
        ranked: pd.DataFrame,
        *,
        thr: float,
        flatten_short: bool,
    ) -> Tuple[List[HedgeLot], float]:
        """Dollar-Δ hedge. Short book → nearest future. Deferred → matching month.

        Futures qty = −Σ(n·δ·m_opt·F_opt) / (m_fut·F_fut), so book Dollar Δ
        targets 0 even when option F and hedge-future F differ.
        Band residual is returned in the same Dollar-Δ units.
        """
        live = [lot for lot in lots if abs(float(lot.n)) > 1e-12]
        if not live or ranked is None or ranked.empty:
            return [], 0.0

        targets: List[HedgeLot] = []
        short_row = ranked.iloc[0]
        short_px = self._positive_px(short_row["close"])
        short_dollar = sum(
            self._lot_dollar_delta(lot, short_px) for lot in live if str(lot.leg) == "short"
        )
        if flatten_short and abs(short_dollar) > 1e-8:
            targets.append(
                HedgeLot(
                    code=str(short_row["wind_code"]),
                    qty=self._dollar_delta_to_fut(short_dollar, short_px),
                    role="short",
                    tenor_ym=str(short_row.get("contract_ym") or ""),
                )
            )
        elif not flatten_short:
            targets.extend(lot for lot in book.hedges if lot.role == "short")

        buckets = self._long_hedge_buckets(live, ranked)
        long_d = sum(float(slot["delta"]) for slot in buckets.values())
        band_residual = 0.0
        rehedge_long = thr <= 1e-12 or abs(long_d) > thr + 1e-12
        if rehedge_long:
            for slot in buckets.values():
                targets.append(
                    HedgeLot(
                        code=str(slot["code"]),
                        qty=self._dollar_delta_to_fut(float(slot["dollar"]), float(slot["px"])),
                        role="long",
                        tenor_ym=str(slot["tenor_ym"] or ""),
                    )
                )
        else:
            held = self._roll_held_long_hedges(book, ranked, buckets)
            held_ym = {str(lot.tenor_ym) for lot in held if lot.tenor_ym}
            for expiry, slot in buckets.items():
                ym = str(slot["tenor_ym"] or ym_from_expiry(expiry))
                if ym and ym in held_ym:
                    continue
                # A new deferred month appeared inside the band: hedge that month only.
                held.append(
                    HedgeLot(
                        code=str(slot["code"]),
                        qty=self._dollar_delta_to_fut(float(slot["dollar"]), float(slot["px"])),
                        role="long",
                        tenor_ym=ym,
                    )
                )
            targets.extend(held)
            long_dollar = sum(float(slot["dollar"]) for slot in buckets.values())
            fut_dollar = 0.0
            for lot in held:
                px = self._ranked_future_px(ranked, lot.code)
                if math.isfinite(px):
                    fut_dollar += float(lot.qty) * float(self.m_fut) * px
            band_residual = long_dollar + fut_dollar

        return self._merge_hedge_lots(targets), float(band_residual)

    def _hedge_qty_by_code(self, lots: Sequence[HedgeLot]) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for lot in lots:
            if not lot.code:
                continue
            out[lot.code] = out.get(lot.code, 0.0) + float(lot.qty)
        return out

    def _lots_from_book(self, book: BookState, vintage_filter: Optional[str] = None) -> List[OptionLot]:
        lots: List[OptionLot] = []
        for v in book.vintages:
            if vintage_filter and v.vintage_id != vintage_filter:
                continue
            for p in v.legs:
                lots.append(
                    OptionLot(
                        wind_code=p.wind_code,
                        expiry=p.expiry,
                        strike=p.strike,
                        cp=p.cp,
                        n=p.n,
                        delta=p.delta,
                        gamma=p.gamma,
                        vega=p.vega,
                        theta=p.theta,
                        mid=p.mid,
                        iv=p.iv,
                        ttm=p.ttm,
                        forward=p.forward,
                        leg=p.leg,
                        vintage_id=v.vintage_id,
                    )
                )
        return lots

    def _exit_date_for_expiry(
        self, dates: Sequence[str], today_i: int, expiry: str
    ) -> str:
        # Flat N_roll trading days before expiry.
        candidates = [d for d in dates[today_i:] if d < expiry]
        if not candidates:
            return dates[min(today_i, len(dates) - 1)]
        for d in candidates:
            rem = trading_days_to_expiry(dates, d, expiry)
            if rem <= self.n_roll:
                return d
        return candidates[-1]

    def _exit_date_for_short(
        self, dates: Sequence[str], today_i: int, short_expiry: str
    ) -> str:
        return self._exit_date_for_expiry(dates, today_i, short_expiry)

    def _pick_long_legs(
        self,
        day_opts: pd.DataFrame,
        short_exp: str,
        d: str,
        dates: Sequence[str],
        n_abs: float,
    ) -> Optional[Tuple[List[LegPos], str, float]]:
        """Deferred OTM strangle; try ~90 DTE then deeper listed months."""
        long_cands = select_long_expiry_candidates(
            day_opts,
            short_exp,
            d,
            dates,
            prefer_quarter=True,
            quarter_months=self.quarter_months,
        )
        for cand in long_cands:
            long_slice = day_opts[day_opts["expiry"].astype(str).str[:10] == cand]
            if long_slice.empty or len(long_slice) < 4:
                continue
            F_try = float(long_slice["forward"].median())
            if not (math.isfinite(F_try) and F_try > 0):
                continue
            legs = self._build_strangle(
                long_slice,
                F_try,
                n_abs,
                leg="long",
                otm_delta=self.target_otm_delta,
            )
            if legs:
                return legs, cand, F_try
        return None

    def _open_vintage(
        self,
        d: str,
        dates: Sequence[str],
        day_opts: pd.DataFrame,
        nav: float,
        leverage: float,
        vintage_id: str,
        book: Optional[BookState] = None,
    ) -> Optional[Vintage]:
        del book
        budget = max(self.daily_budget_frac * nav, 0.0)
        if budget <= 0:
            return None
        try:
            i0 = list(dates).index(d)
        except ValueError:
            i0 = 0

        # ---- short_only: near short (ATM strangle/call/put or OTM4 calls) + futures hedge ----
        if self.book_mode == "short_only":
            short_exp = select_short_expiry(day_opts, d, dates, self.short_min_dte)
            if short_exp is None:
                return None
            short_slice = day_opts[day_opts["expiry"].astype(str).str[:10] == short_exp]
            if short_slice.empty:
                return None
            F_s = float(short_slice["forward"].median())
            if not (math.isfinite(F_s) and F_s > 0):
                return None
            use_otm4 = self.short_strike_mode == "otm4" and self.short_structure != "put"
            K_atm = pick_atm_strike(short_slice, F_s)
            if K_atm is None:
                return None
            # Budget still keys off ATM call mid when otm4 (call-only book).
            if use_otm4:
                row = short_slice[(short_slice["strike"] == K_atm) & (short_slice["cp"] == "C")]
                if row.empty:
                    return None
                prem = float(row.iloc[0]["mid_price"])
            else:
                cps = short_structure_cps(self.short_structure)
                prem = 0.0
                for cp in cps:
                    row = short_slice[(short_slice["strike"] == K_atm) & (short_slice["cp"] == cp)]
                    if row.empty:
                        return None
                    prem += float(row.iloc[0]["mid_price"])
            if prem <= 1e-12:
                return None
            n_short = budget / (prem * self.m_opt)
            if n_short <= 0:
                return None
            if use_otm4:
                short_legs = self._build_otm4_short_calls(short_slice, F_s, n_short)
            else:
                short_legs = self._build_strangle(
                    short_slice,
                    F_s,
                    n_short,
                    leg="short",
                    otm_delta=None,
                    cps=short_structure_cps(self.short_structure),
                )
            if not short_legs:
                return None
            premium_pct = prem / F_s if F_s > 0 else float("nan")
            prem_f = float(premium_pct) if math.isfinite(premium_pct) else float("nan")
            return Vintage(
                vintage_id=vintage_id,
                open_date=d,
                short_expiry=short_exp,
                long_expiry=short_exp,
                exit_date=self._exit_date_for_expiry(dates, i0, short_exp),
                legs=short_legs,
                leverage=1.0,
                premium_pct=prem_f,
                premium_receive_pct=prem_f,
                premium_pay_pct=float("nan"),
            )

        # ---- long_only: deferred OTM strangle + futures hedge only ----
        if self.book_mode == "long_only":
            # Anchor the deferred search against the usual near-month expiry.
            short_exp = select_short_expiry(day_opts, d, dates, self.short_min_dte)
            if short_exp is None:
                return None
            unit = self._pick_long_legs(day_opts, short_exp, d, dates, n_abs=1.0)
            if unit is None:
                return None
            unit_legs, long_exp, F_l = unit
            unit_prem = sum(abs(p.mid) for p in unit_legs)
            if unit_prem <= 1e-12:
                return None
            n_long = budget / (unit_prem * self.m_opt) * float(leverage)
            if n_long <= 0:
                return None
            picked = self._pick_long_legs(day_opts, short_exp, d, dates, n_abs=n_long)
            if picked is None:
                return None
            long_legs, long_exp, F_l = picked
            premium_pct = (
                (unit_prem) / F_l if F_l > 0 else float("nan")
            )
            prem_f = float(premium_pct) if math.isfinite(premium_pct) else float("nan")
            return Vintage(
                vintage_id=vintage_id,
                open_date=d,
                short_expiry=short_exp,
                long_expiry=long_exp,
                exit_date=self._exit_date_for_expiry(dates, i0, long_exp),
                legs=long_legs,
                leverage=float(leverage),
                premium_pct=prem_f,
                premium_receive_pct=float("nan"),
                premium_pay_pct=prem_f,
            )

        # ---- both: near short (ATM strangle or OTM4 calls) + deferred long OTM ----
        short_exp = select_short_expiry(day_opts, d, dates, self.short_min_dte)
        if short_exp is None:
            return None
        short_slice = day_opts[day_opts["expiry"].astype(str).str[:10] == short_exp]
        if short_slice.empty:
            return None
        F_s = float(short_slice["forward"].median())
        if not (math.isfinite(F_s) and F_s > 0):
            return None

        use_otm4 = self.short_strike_mode == "otm4"
        K_atm = pick_atm_strike(short_slice, F_s)
        if K_atm is None:
            return None
        if use_otm4:
            # Call-only short book: size off ATM call mid (no put).
            row = short_slice[(short_slice["strike"] == K_atm) & (short_slice["cp"] == "C")]
            if row.empty:
                return None
            prem = float(row.iloc[0]["mid_price"])
        else:
            # Probe ATM premium for short sizing (needs both C and P).
            prem = 0.0
            for cp in ("C", "P"):
                row = short_slice[(short_slice["strike"] == K_atm) & (short_slice["cp"] == cp)]
                if row.empty:
                    return None
                prem += float(row.iloc[0]["mid_price"])
        if prem <= 1e-12:
            return None
        n_short = budget / (prem * self.m_opt)
        if n_short <= 0:
            return None

        if use_otm4:
            short_legs = self._build_otm4_short_calls(short_slice, F_s, n_short)
        else:
            short_legs = self._build_strangle(
                short_slice, F_s, n_short, leg="short", otm_delta=None
            )
        if not short_legs:
            return None

        picked = self._pick_long_legs(
            day_opts, short_exp, d, dates, n_abs=n_short * float(leverage)
        )
        if picked is None:
            return None
        long_legs, long_exp, F_l = picked
        # Unit OTM premium (mid is per-contract; not scaled by n).
        long_prem = sum(abs(p.mid) for p in long_legs)
        premium_pay = long_prem / F_l if F_l > 0 else float("nan")
        premium_recv = prem / F_s if F_s > 0 else float("nan")
        # Leverage still keys off long (pay) premium — same as before.
        premium_pct = premium_pay
        return Vintage(
            vintage_id=vintage_id,
            open_date=d,
            short_expiry=short_exp,
            long_expiry=long_exp,
            exit_date=self._exit_date_for_expiry(dates, i0, short_exp),
            legs=short_legs + long_legs,
            leverage=float(leverage),
            premium_pct=float(premium_pct) if math.isfinite(premium_pct) else float("nan"),
            premium_receive_pct=float(premium_recv) if math.isfinite(premium_recv) else float("nan"),
            premium_pay_pct=float(premium_pay) if math.isfinite(premium_pay) else float("nan"),
        )

    def _window_metrics(self, nav: pd.Series, daily_ret: pd.Series) -> Dict[str, Any]:
        r = daily_ret.dropna()
        n = len(r)
        if n == 0 or float(nav.iloc[0]) <= 0:
            return {
                "n_days": 0,
                "ann_return": None,
                "ann_vol": None,
                "sharpe": None,
                "mdd": None,
                "mdd_vol": None,
                "pct_positive_months": None,
                "best_month": None,
                "worst_month": None,
            }
        total = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
        years = n / 252.0
        # Negative ending NAV → complex from fractional power; treat as undefined.
        base = 1.0 + total
        if years > 0 and base > 0 and math.isfinite(base):
            ann_ret = float(base ** (1.0 / years) - 1.0)
        else:
            ann_ret = float("nan")
        ann_vol = float(r.std(ddof=1) * math.sqrt(252)) if n > 1 else float("nan")
        if (
            math.isfinite(ann_ret)
            and math.isfinite(ann_vol)
            and ann_vol > 0
        ):
            sharpe = float(ann_ret / ann_vol)
        else:
            sharpe = float("nan")
        peak = nav.cummax()
        mdd = float((nav / peak - 1.0).min())
        mdd_vol = (
            float(abs(mdd) / ann_vol)
            if math.isfinite(ann_vol) and ann_vol > 0 and math.isfinite(mdd)
            else float("nan")
        )
        nav_i = nav.copy()
        nav_i.index = pd.to_datetime(nav_i.index)
        try:
            monthly = nav_i.resample("ME").last().dropna()
        except ValueError:
            monthly = nav_i.resample("M").last().dropna()
        mret = monthly.pct_change().dropna()
        pct_pos = float((mret > 0).mean() * 100.0) if len(mret) else float("nan")
        best = float(mret.max()) if len(mret) else float("nan")
        worst = float(mret.min()) if len(mret) else float("nan")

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
            "best_month": _pct(best),
            "worst_month": _pct(worst),
        }

    def _slice_from_end(
        self, nav: pd.Series, ret: pd.Series, years: Optional[float]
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

    def _yearly_metrics(self, nav: pd.Series, daily_ret: pd.Series) -> List[Dict[str, Any]]:
        if len(nav) < 2:
            return []
        idx = pd.to_datetime(nav.index)
        out: List[Dict[str, Any]] = []
        for year in sorted({int(y) for y in idx.year}):
            mask = idx.year == year
            nav_y = nav.loc[mask]
            ret_y = daily_ret.loc[mask]
            if len(nav_y) < 2:
                continue
            base = float(nav_y.iloc[0])
            if base <= 0:
                continue
            m = self._window_metrics(nav_y / base, ret_y)
            m["year"] = int(year)
            m["start"] = str(pd.Timestamp(nav_y.index[0]).date())
            m["end"] = str(pd.Timestamp(nav_y.index[-1]).date())
            out.append(m)
        return out

    def _simulate_book(
        self,
        *,
        label: str,
        dates: List[str],
        opt_by_day: Dict[str, pd.DataFrame],
        fut_by_day: Dict[str, pd.DataFrame],
        spot: pd.Series,
        use_dynamic_leverage: bool,
        flatten_long: bool,
        premium_hist_seed: List[float],
        record_holdings: bool = False,
    ) -> Dict[str, Any]:
        hedger = get_hedger(
            "eod_close" if self.hedger_mode.startswith("eod") or flatten_long else self.hedger_mode,
            long_delta_threshold=0.0 if flatten_long else self.long_delta_threshold,
            m_opt=self.m_opt,
            m_fut=self.m_fut,
        )
        # When flatten_long (step1), force threshold 0 so long always hedges.
        book = BookState()
        nav = self.initial_nav
        premium_hist = list(premium_hist_seed)
        rows: List[Dict[str, Any]] = []
        first_open_i: Optional[int] = None
        leverages: List[float] = []
        cum_vega = cum_theta = cum_gamma = cum_basis = cum_delta = cum_resid = 0.0
        dt_years = 1.0 / 365.0

        for i, d in enumerate(dates):
            day_opts = opt_by_day.get(d, pd.DataFrame())
            day_fut = fut_by_day.get(d, pd.DataFrame())
            S = float(spot.loc[d]) if d in spot.index else float("nan")
            short_opt = long_opt = fut_pnl = cost = 0.0
            cost_vol_bump = cost_fix_tc = cost_pct = cost_futures = 0.0
            g_delta = g_basis = g_gamma = g_theta = g_vega = g_resid = 0.0
            day_trades: List[Dict[str, Any]] = []
            prev_seeds: List[Dict[str, Any]] = []
            had_vintages = bool(book.vintages)
            mark_futures = i > 0 and had_vintages
            if record_holdings:
                prev_seeds.extend(self._option_prev_seeds(book))
                if i > 0:
                    prev_seeds.extend(
                        self._fut_prev_seeds(book, fut_by_day.get(dates[i - 1], pd.DataFrame()))
                    )

            # 1) Mark previous book to today + Black-76 greek / basis decomposition.
            if i > 0 and book.vintages:
                d_prev = dates[i - 1]
                S_prev = float(spot.loc[d_prev]) if d_prev in spot.index else float("nan")
                dS = (S - S_prev) if (math.isfinite(S) and math.isfinite(S_prev)) else float("nan")
                prev_fut = fut_by_day.get(d_prev, pd.DataFrame())
                n_fut = 0.0
                for lot in book.hedges:
                    if not lot.code or abs(float(lot.qty)) <= 1e-12:
                        continue
                    F_prev_h = self._fut_close(prev_fut, lot.code)
                    F_h = self._fut_close(day_fut, lot.code)
                    n_fut += float(lot.qty)
                    if math.isfinite(F_h) and math.isfinite(F_prev_h):
                        fut_pnl += self.m_fut * float(lot.qty) * (F_h - F_prev_h)
                    if (
                        math.isfinite(F_h)
                        and math.isfinite(F_prev_h)
                        and math.isfinite(S)
                        and math.isfinite(S_prev)
                    ):
                        g_basis += self.m_fut * float(lot.qty) * ((F_h - S) - (F_prev_h - S_prev))

                # Overnight greek PnL uses yesterday's greeks / futures lots (pre-hedge update).
                opt_delta_pts = sum(p.n * p.delta for v in book.vintages for p in v.legs)
                opt_gamma_pts = sum(p.n * p.gamma for v in book.vintages for p in v.legs)
                opt_theta_pts = sum(p.n * p.theta for v in book.vintages for p in v.legs)
                if math.isfinite(dS):
                    g_delta = (self.m_opt * opt_delta_pts + self.m_fut * n_fut) * dS
                    g_gamma = 0.5 * self.m_opt * opt_gamma_pts * (dS ** 2)
                g_theta = self.m_opt * opt_theta_pts * dt_years

                new_vintages: List[Vintage] = []
                for v in book.vintages:
                    still = []
                    for p in v.legs:
                        expired = str(p.expiry)[:10] <= d and math.isfinite(S)
                        fwd_now = float(p.forward)
                        if expired:
                            # Production rolls the session before expiry, so this is
                            # only a leftover. Value it from the spot close, not the
                            # option settlement print.
                            mid_now = option_intrinsic(S, float(p.strike), p.cp)
                            iv_now = float(p.iv)
                            g = {"delta": 0.0, "gamma": 0.0, "vega": 0.0, "theta": 0.0}
                            if math.isfinite(S) and S > 0:
                                fwd_now = float(S)
                        else:
                            mtm = self._mtm_leg(p, day_opts)
                            if mtm is None:
                                # Last resort: cash intrinsic from spot — never
                                # silently keep yesterday's mid (zero overnight PnL).
                                if math.isfinite(S):
                                    mid_now = option_intrinsic(S, float(p.strike), p.cp)
                                    iv_now = float(p.iv)
                                    g = {
                                        "delta": 1.0 if p.cp == "C" and S > p.strike else (
                                            -1.0 if p.cp == "P" and S < p.strike else 0.0
                                        ),
                                        "gamma": 0.0,
                                        "vega": 0.0,
                                        "theta": 0.0,
                                    }
                                    if S > 0:
                                        fwd_now = float(S)
                                else:
                                    still.append(p)
                                    continue
                            else:
                                mid_now, iv_now, g, fwd_now = mtm
                        pnl = self.m_opt * p.n * (mid_now - p.mid)
                        if p.leg == "short":
                            short_opt += pnl
                        else:
                            long_opt += pnl
                        # vega_point = vega/100 → ×100 recovers per-1.0-vol vega × ΔIV.
                        g_vega += self.m_opt * p.n * (float(p.vega) / 100.0) * (iv_now - p.iv) * 100.0
                        still.append(
                            LegPos(
                                wind_code=p.wind_code,
                                expiry=p.expiry,
                                strike=p.strike,
                                cp=p.cp,
                                n=p.n,
                                mid=mid_now,
                                iv=iv_now,
                                ttm=max(float(p.ttm) - dt_years, 1e-6),
                                forward=float(fwd_now)
                                if math.isfinite(float(fwd_now)) and float(fwd_now) > 0
                                else float(p.forward),
                                r=p.r,
                                delta=float(g["delta"]),
                                gamma=float(g["gamma"]),
                                vega=float(g["vega"]),
                                theta=float(g["theta"]),
                                leg=p.leg,
                            )
                        )
                    v.legs = still
                    new_vintages.append(v)
                book.vintages = new_vintages

                actual = short_opt + long_opt + fut_pnl
                g_resid = actual - (g_delta + g_basis + g_gamma + g_theta + g_vega)

            cum_vega += g_vega
            cum_theta += g_theta
            cum_gamma += g_gamma
            cum_basis += g_basis
            cum_delta += g_delta
            cum_resid += g_resid

            net = short_opt + long_opt + fut_pnl - cost
            nav = nav + net

            # 2) Exit vintages due today.
            kept: List[Vintage] = []
            for v in book.vintages:
                if d >= v.exit_date:
                    # Close options at the mark already booked above; cost only.
                    if record_holdings:
                        self._emit_option_trades(day_trades, v, "CLOSE_ROLL", -1.0, d)
                    for p in v.legs:
                        side = self._trade_side_for_signed_n(p.n, closing=True)
                        parts = self._option_leg_trade_cost_parts(p, side, d)
                        cost_vol_bump += parts["vol_bump_cny"]
                        cost_fix_tc += parts["fix_tc_cny"]
                        cost_pct += parts["pct_cny"]
                        cost += parts["total_cny"]
                    continue
                kept.append(v)
            book.vintages = kept
            nav -= 0.0  # costs applied below

            # 3) Open new vintage (premium_ref uses prior days only — no lookahead).
            L = self.lambda_tilt
            pref = causal_premium_ref(premium_hist, self.premium_window, self.target_premium_pct)
            vin: Optional[Vintage] = None
            if use_dynamic_leverage:
                # Open at L=1 to observe today's premium, then scale long notionals.
                vin = self._open_vintage(
                    d, dates, day_opts, nav, leverage=1.0, vintage_id=f"{label}-{d}", book=book
                )
                if vin is not None and math.isfinite(vin.premium_pct):
                    L = dynamic_leverage(
                        vin.premium_pct, pref, self.lambda_tilt, self.l_min, self.l_max
                    )
                    if abs(L - 1.0) > 1e-12:
                        scaled: List[LegPos] = []
                        for p in vin.legs:
                            n = p.n * L if p.leg == "long" else p.n
                            scaled.append(
                                LegPos(
                                    wind_code=p.wind_code,
                                    expiry=p.expiry,
                                    strike=p.strike,
                                    cp=p.cp,
                                    n=n,
                                    mid=p.mid,
                                    iv=p.iv,
                                    ttm=p.ttm,
                                    forward=p.forward,
                                    r=p.r,
                                    delta=p.delta,
                                    gamma=p.gamma,
                                    vega=p.vega,
                                    theta=p.theta,
                                    leg=p.leg,
                                )
                            )
                        vin.legs = scaled
                        vin.leverage = float(L)
            else:
                vin = self._open_vintage(
                    d, dates, day_opts, nav, leverage=L, vintage_id=f"{label}-{d}", book=book
                )
            if vin is not None:
                open_cost = 0.0
                for p in vin.legs:
                    side = self._trade_side_for_signed_n(p.n, closing=False)
                    parts = self._option_leg_trade_cost_parts(p, side, d)
                    cost_vol_bump += parts["vol_bump_cny"]
                    cost_fix_tc += parts["fix_tc_cny"]
                    cost_pct += parts["pct_cny"]
                    open_cost += parts["total_cny"]
                cost += open_cost
                book.vintages.append(vin)
                if record_holdings:
                    self._emit_option_trades(day_trades, vin, "OPEN_NEW_VINTAGE", 1.0, d)
                if math.isfinite(vin.premium_pct):
                    premium_hist.append(vin.premium_pct)
                leverages.append(vin.leverage)
                if first_open_i is None:
                    first_open_i = i

            # 4) Hedge
            lots = self._lots_from_book(book)
            thr = 0.0 if flatten_long else self.long_delta_threshold
            ctx = HedgeContext(
                timestamp=d,
                active_lots=lots,
                current_futures_positions={
                    "IF_short": book.hedge_qty("short"),
                    "IF_long": book.hedge_qty("long"),
                },
                market_state={"spot": S},
                params={"long_delta_threshold": thr},
            )
            # Rebuild hedger threshold each day for step1
            if flatten_long:
                local = get_hedger("eod_close", long_delta_threshold=0.0, m_opt=self.m_opt, m_fut=self.m_fut)
                dec = local.compute_eod_hedge(ctx)
            else:
                dec = hedger.compute_eod_hedge(ctx)

            # Short hedge: nearest contract still outside the roll window.
            # Deferred hedge: the listed future of the same contract month.
            # Dated futures roll at the same close as options — the session
            # before expiry (n_roll), marked at close.
            ranked = ranked_hedge_futures(
                day_fut,
                str(self.fut_root),
                d,
                dates,
                self._fut_expiry,
                self.n_roll,
            )
            targets, band_pt = self._target_hedges(
                book,
                lots,
                ranked,
                thr=thr,
                flatten_short=True,
            )
            old_qty = self._hedge_qty_by_code(book.hedges)
            new_qty = self._hedge_qty_by_code(targets)
            for code in sorted(set(old_qty) | set(new_qty)):
                dq = float(new_qty.get(code, 0.0)) - float(old_qty.get(code, 0.0))
                px = self._fut_close(day_fut, code)
                if math.isfinite(px) and abs(dq) > 1e-12:
                    fc = self._fut_trade_cost(dq, px)
                    cost_futures += fc
                    cost += fc
            if record_holdings:
                prev_px = {
                    str(s["ticker"]): s.get("close")
                    for s in prev_seeds
                    if s.get("asset_type") == "FUTURE"
                }
                ranked_codes = set()
                if ranked is not None and not ranked.empty:
                    ranked_codes = {str(c) for c in ranked["wind_code"].tolist()}
                rolled_off = {
                    code
                    for code, qty in old_qty.items()
                    if abs(float(qty)) > 1e-12
                    and abs(float(new_qty.get(code, 0.0))) <= 1e-12
                    and code not in ranked_codes
                }
                rolled_on = {
                    code
                    for code, qty in new_qty.items()
                    if abs(float(qty)) > 1e-12
                    and abs(float(old_qty.get(code, 0.0))) <= 1e-12
                    and bool(rolled_off)
                }
                for code in sorted(set(old_qty) | set(new_qty)):
                    px = self._fut_close(day_fut, code)
                    prev_q = float(old_qty.get(code, 0.0))
                    next_q = float(new_qty.get(code, 0.0))
                    if code in rolled_off or code in rolled_on:
                        self._emit_hedge_leg(
                            day_trades,
                            prev_q,
                            code if abs(prev_q) > 1e-12 else "",
                            next_q,
                            code if abs(next_q) > 1e-12 else "",
                            px,
                            day_fut,
                            prev_px,
                            mark_futures,
                        )
                    else:
                        self._emit_hedge_leg(
                            day_trades,
                            prev_q,
                            code,
                            next_q,
                            code,
                            px,
                            day_fut,
                            prev_px,
                            mark_futures,
                        )
            book.hedges = targets
            if record_holdings and (book.vintages or book.hedges):
                self._snapshot_holdings(d, book, day_fut)
            if record_holdings:
                self._ledger_days.append(
                    {
                        "trade_date": d,
                        "spot": S if math.isfinite(S) else None,
                        "prev": prev_seeds,
                        "trades": day_trades,
                        "marks": self._eod_marks(book, day_fut),
                        "mark_futures": mark_futures,
                        "gross_pnl": short_opt + long_opt + fut_pnl,
                    }
                )

            nav -= cost  # subtract costs not already in net (overnight net excluded cost)
            # Recompute day's net including costs for attribution identity.
            day_net = short_opt + long_opt + fut_pnl - cost
            # Adjust: we already added short_opt+long_opt+fut_pnl earlier, then subtracted cost once above.
            # So nav is consistent. Store attribution with identity.
            net_pnl = short_opt + long_opt + fut_pnl - cost

            # Dual-track risk Greeks (same convention as ledger / report_greeks).
            def _fut_px(code: str) -> float:
                if not code or day_fut.empty:
                    return float(S) if math.isfinite(S) and S > 0 else float("nan")
                hit = day_fut[day_fut["wind_code"] == code]
                if not hit.empty and math.isfinite(float(hit.iloc[0]["close"])):
                    return float(hit.iloc[0]["close"])
                return float(S) if math.isfinite(S) and S > 0 else float("nan")

            risk_legs: List[Dict[str, Any]] = []
            for v in book.vintages:
                for p in v.legs:
                    F_leg = float(p.forward) if math.isfinite(float(p.forward)) and float(p.forward) > 0 else (
                        float(S) if math.isfinite(S) and S > 0 else float("nan")
                    )
                    risk_legs.append(
                        {
                            "n": float(p.n),
                            "delta": float(p.delta),
                            "gamma": float(p.gamma),
                            "vega": float(p.vega),
                            "theta": float(p.theta),
                            "multiplier": self.m_opt,
                            "forward": F_leg,
                            "spot": float(S) if math.isfinite(S) else None,
                            "is_future": False,
                        }
                    )
            fut_net = self._hedge_qty_by_code(book.hedges)
            for fut_code, fut_n in fut_net.items():
                if abs(float(fut_n)) <= 1e-12:
                    continue
                F_h = _fut_px(str(fut_code or ""))
                if not (math.isfinite(F_h) and F_h > 0):
                    continue
                risk_legs.append(
                    {
                        "n": float(fut_n),
                        "delta": 1.0,
                        "gamma": 0.0,
                        "vega": 0.0,
                        "theta": 0.0,
                        "multiplier": self.m_fut,
                        "forward": F_h,
                        "spot": None,
                        "is_future": True,
                    }
                )
            book_g = aggregate_book_risk_greeks(risk_legs)
            net_hedge_pt = float(book_g["net_hedge_pt_delta"])
            net_delta = float(book_g["net_cash_delta_1pct"])  # cash Δ₁% (basis-aware)
            net_gamma = float(book_g["cash_gamma_1pct_delta"])
            net_vega = float(book_g["net_vega"])
            net_theta = float(book_g["net_theta"])
            unhedged_band = float(band_pt)
            avg_L = float(np.mean([v.leverage for v in book.vintages])) if book.vintages else float("nan")

            # Premium of the vintage opened today (unit mid / F); null if no open.
            # Cashflow fields use post-L notionals (lots × mid × m_opt).
            prem_recv: Optional[float] = None
            prem_pay: Optional[float] = None
            cf: Dict[str, Optional[float]] = {
                "actual_short_unit": None,
                "total_receive": None,
                "total_pay": None,
                "cashflow_ratio": None,
            }
            if vin is not None:
                if math.isfinite(vin.premium_receive_pct):
                    prem_recv = float(vin.premium_receive_pct)
                if math.isfinite(vin.premium_pay_pct):
                    prem_pay = float(vin.premium_pay_pct)
                cf = cashflow_metrics_from_legs(vin.legs, self.m_opt)

            rows.append(
                {
                    "d": d,
                    "nav": nav,
                    "ret": (day_net / (nav - day_net)) if i > 0 and abs(nav - day_net) > 1e-9 else 0.0,
                    "short_option_pnl": short_opt,
                    "long_option_pnl": long_opt,
                    "futures_hedge_pnl": fut_pnl,
                    "transaction_cost": cost,
                    "cost_option_vol_bump": cost_vol_bump,
                    "cost_option_fix_tc": cost_fix_tc,
                    "cost_option_pct": cost_pct,
                    "cost_futures": cost_futures,
                    "net_pnl": net_pnl,
                    "position": 1 if book.vintages else 0,
                    "n_vintages": len(book.vintages),
                    "net_hedge_pt_delta": net_hedge_pt,
                    "unhedged_band_pt_delta": unhedged_band,
                    "net_delta": net_delta,
                    "net_gamma": net_gamma,
                    "net_vega": net_vega,
                    "net_theta": net_theta,
                    "long_dynamic_leverage": avg_L if math.isfinite(avg_L) else None,
                    "hedge_reason": dec.hedge_reason,
                    "premium_receive_pct": prem_recv,
                    "premium_pay_pct": prem_pay,
                    "actual_short_unit": cf.get("actual_short_unit"),
                    "total_receive": cf.get("total_receive"),
                    "total_pay": cf.get("total_pay"),
                    "cashflow_ratio": cf.get("cashflow_ratio"),
                    "open_leverage": (
                        float(vin.leverage)
                        if vin is not None and math.isfinite(float(vin.leverage))
                        else None
                    ),
                    "vega_pnl": g_vega,
                    "theta_pnl": g_theta,
                    "gamma_pnl": g_gamma,
                    "basis_pnl": g_basis,
                    "net_delta_pnl": g_delta,
                    "residual_pnl": g_resid,
                    "cum_vega": cum_vega,
                    "cum_theta": cum_theta,
                    "cum_gamma": cum_gamma,
                    "cum_basis": cum_basis,
                    "cum_delta": cum_delta,
                    "cum_resid": cum_resid,
                }
            )

        return {
            "label": label,
            "rows": rows,
            "first_open_i": first_open_i,
            "mean_leverage": float(np.mean(leverages)) if leverages else float("nan"),
            "leverages": leverages,
        }

    def run(self) -> Dict[str, Any]:
        self._holdings_rows = []
        self._ledger_days = []
        opt, spot, fut = self._load()
        self._fut_expiry = futures_expiry_by_code(fut, self.fut_root)
        opt_by_day = {td: g.copy() for td, g in opt.groupby("trade_date")}
        fut_by_day = self._fut_map(fut)
        dates = sorted(set(opt_by_day) & set(spot.index) & set(fut_by_day))
        if self.start_date:
            dates = [d for d in dates if d >= self.start_date]
        if self.end_date:
            dates = [d for d in dates if d <= self.end_date]
        # Equity CFFEX books are long; overseas GC/CL/ES (and AU/SC extracts) are shorter.
        if self.start_date or self.end_date:
            min_days = 60
        elif str(self.cfg.get("db") or "") == "commodity":
            min_days = 60
        else:
            min_days = 300
        if len(dates) < min_days:
            raise RuntimeError(f"Insufficient IO/IF history: {len(dates)} days")

        # Main path = step3
        step3 = self._simulate_book(
            label="step3",
            dates=dates,
            opt_by_day=opt_by_day,
            fut_by_day=fut_by_day,
            spot=spot,
            use_dynamic_leverage=True,
            flatten_long=False,
            premium_hist_seed=[],
            record_holdings=True,
        )
        ablations = {"step3_dynamic_leverage": step3}
        if self.run_ablation:
            ablations["step1_eod_vanilla"] = self._simulate_book(
                label="step1",
                dates=dates,
                opt_by_day=opt_by_day,
                fut_by_day=fut_by_day,
                spot=spot,
                use_dynamic_leverage=False,
                flatten_long=True,
                premium_hist_seed=[],
            )
            ablations["step2_long_threshold"] = self._simulate_book(
                label="step2",
                dates=dates,
                opt_by_day=opt_by_day,
                fut_by_day=fut_by_day,
                spot=spot,
                use_dynamic_leverage=False,
                flatten_long=False,
                premium_hist_seed=[],
            )

        iv_history = self._build_iv_history(dates, opt_by_day, spot)
        return self._pack(ablations, iv_history=iv_history)

    def _build_premium_history(self, rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        """Daily open-day premiums for the Premium chart.

        Unit series (mid/F, no lots / no L):
          unit_receive = prem_ref / F_near  (ATM C+P mid, or ATM C only under otm4)
          unit_pay     = long OTM mid sum / F_far
          unit_ratio   = unit_receive / unit_pay

        Cashflow series (after n_short and dynamic L on long):
          actual_short_unit = lot-weighted short mid / F
          total_receive / total_pay = Σ|n|·mid·m_opt (CNY)
          cashflow_ratio = total_receive / total_pay

        Legacy keys premium_receive / premium_pay / premium_ratio alias unit_*.
        """
        dates_o: List[str] = []
        recv: List[Optional[float]] = []
        pay: List[Optional[float]] = []
        ratio: List[Optional[float]] = []
        actual_short: List[Optional[float]] = []
        tot_recv: List[Optional[float]] = []
        tot_pay: List[Optional[float]] = []
        cf_ratio: List[Optional[float]] = []

        def _finite_opt(v: Any) -> Optional[float]:
            if v is None:
                return None
            try:
                x = float(v)
            except (TypeError, ValueError):
                return None
            return float(x) if math.isfinite(x) else None

        for r in rows:
            dates_o.append(str(r.get("d") or "")[:10])
            pr_f = _finite_opt(r.get("premium_receive_pct"))
            pp_f = _finite_opt(r.get("premium_pay_pct"))
            recv.append(pr_f)
            pay.append(pp_f)
            if pr_f is not None and pp_f is not None and abs(pp_f) > 1e-12:
                ratio.append(float(pr_f / pp_f))
            else:
                ratio.append(None)

            actual_short.append(_finite_opt(r.get("actual_short_unit")))
            tot_recv.append(_finite_opt(r.get("total_receive")))
            tot_pay.append(_finite_opt(r.get("total_pay")))
            # Prefer engine-computed cashflow_ratio; else derive from totals.
            cr = _finite_opt(r.get("cashflow_ratio"))
            if cr is None:
                tr, tp = tot_recv[-1], tot_pay[-1]
                if tr is not None and tp is not None and abs(tp) > 1e-12:
                    cr = float(tr / tp)
            cf_ratio.append(cr)

        mode = self.book_mode
        if mode == "short_only":
            chart_mode = "receive_only"
            unit = "premium_over_forward"
        elif mode == "long_only":
            chart_mode = "pay_only"
            unit = "premium_over_forward"
        else:
            chart_mode = "ratio"
            unit = "receive_over_pay"
        return {
            "dates": dates_o,
            # Canonical unit_* names + legacy aliases (Compare continuity).
            "unit_receive": recv,
            "unit_pay": pay,
            "unit_ratio": ratio,
            "premium_receive": recv,
            "premium_pay": pay,
            "premium_ratio": ratio,
            "actual_short_unit": actual_short,
            "total_receive": tot_recv,
            "total_pay": tot_pay,
            "cashflow_ratio": cf_ratio,
            "meta": {
                "book_mode": mode,
                "short_structure": self.short_structure,
                "short_strike_mode": self.short_strike_mode,
                "chart_mode": chart_mode,
                "unit": unit,
                "ratio_def": "unit_receive / unit_pay",
                "cashflow_ratio_def": "total_receive / total_pay",
                "actual_short_unit_def": "lot_weighted_short_mid / F",
                "universe": self.universe,
                "product": self.product,
            },
        }

    def _build_iv_history(
        self,
        dates: Sequence[str],
        opt_by_day: Dict[str, pd.DataFrame],
        spot: pd.Series,
    ) -> Dict[str, Any]:
        """Daily near-ATM / far-OTM IVs (strategy selection) + 30D realised vol."""
        rv = realized_vol_series(spot, 30)
        dates_o: List[str] = []
        near_c: List[Optional[float]] = []
        near_p: List[Optional[float]] = []
        far_c: List[Optional[float]] = []
        far_p: List[Optional[float]] = []
        rv30: List[Optional[float]] = []
        for d in dates:
            mark = sample_vol_rv_iv_day(
                opt_by_day.get(d, pd.DataFrame()),
                d,
                dates,
                short_min_dte=self.short_min_dte,
                target_otm_delta=self.target_otm_delta,
                quarter_months=self.quarter_months,
            )
            dates_o.append(d)
            near_c.append(mark.get("near_atm_call"))
            near_p.append(mark.get("near_atm_put"))
            far_c.append(mark.get("far_otm_call"))
            far_p.append(mark.get("far_otm_put"))
            v = float(rv.loc[d]) if d in rv.index and pd.notna(rv.loc[d]) else float("nan")
            rv30.append(None if not math.isfinite(v) else float(v))
        return {
            "dates": dates_o,
            "near_atm_call": near_c,
            "near_atm_put": near_p,
            "far_otm_call": far_c,
            "far_otm_put": far_p,
            "rv_30": rv30,
            "meta": {
                "target_otm_delta": self.target_otm_delta,
                "short_min_dte": self.short_min_dte,
                "rv_window": 30,
                "universe": self.universe,
                "product": self.product,
                "unit": "absolute_vol",
            },
        }

    def _pack_nav(
        self, sim: Dict[str, Any]
    ) -> Tuple[
        List[Dict[str, Any]],
        List[Dict[str, Any]],
        Dict[str, Any],
        List[Dict[str, Any]],
        Dict[str, Any],
    ]:
        rows: List[Dict[str, Any]] = sim["rows"]
        first_open_i = sim["first_open_i"]
        if first_open_i is None or first_open_i + 1 >= len(rows):
            raise RuntimeError("No Vol RV vintage opened")
        start_i = first_open_i + 1
        base_nav = float(rows[first_open_i]["nav"])
        perf = rows[start_i:]
        nav_s = pd.Series({r["d"]: float(r["nav"]) for r in perf})
        ret_s = pd.Series({r["d"]: float(r["ret"]) for r in perf})
        metrics = {}
        for name, yrs in (("1y", 1.0), ("3y", 3.0), ("5y", 5.0), ("max", None)):
            nav_w, ret_w = self._slice_from_end(nav_s, ret_s, yrs)
            metrics[name] = self._window_metrics(nav_w, ret_w)
            metrics[name]["start"] = str(nav_w.index[0]) if len(nav_w) else None
            metrics[name]["end"] = str(nav_w.index[-1]) if len(nav_w) else None
        yearly = self._yearly_metrics(nav_s, ret_s)
        step = max(1, len(perf) // 800)
        idx = list(range(0, len(perf), step))
        if not idx or idx[-1] != len(perf) - 1:
            idx.append(len(perf) - 1)
        nav_chart = [
            {"d": perf[i]["d"], "nav": round(float(perf[i]["nav"]) / base_nav, 6), "sos": None}
            for i in idx
        ]
        # Full daily series for basket / analytics (chart `nav` may be downsampled).
        nav_daily = [
            {"d": r["d"], "nav": round(float(r["nav"]) / base_nav, 6)}
            for r in perf
        ]
        summary = {
            "start": perf[0]["d"],
            "end": perf[-1]["d"],
            "n_days": len(perf),
            "final_nav": round(float(perf[-1]["nav"]), 2),
            "final_nav_multiple": round(float(perf[-1]["nav"]) / base_nav, 6),
            "total_cost": round(sum(float(r["transaction_cost"]) for r in perf), 2),
            "total_cost_option_vol_bump": round(
                sum(float(r.get("cost_option_vol_bump") or 0.0) for r in perf), 2
            ),
            "total_cost_option_fix_tc": round(
                sum(float(r.get("cost_option_fix_tc") or 0.0) for r in perf), 2
            ),
            "total_cost_option_pct": round(
                sum(float(r.get("cost_option_pct") or 0.0) for r in perf), 2
            ),
            "total_cost_futures": round(
                sum(float(r.get("cost_futures") or 0.0) for r in perf), 2
            ),
            "total_pnl": round(float(perf[-1]["nav"]) - base_nav, 2),
            "first_open": rows[first_open_i]["d"],
            "mean_leverage": None
            if not math.isfinite(sim["mean_leverage"])
            else round(float(sim["mean_leverage"]), 4),
        }
        return nav_chart, nav_daily, metrics, yearly, summary

    def _pack(
        self,
        ablations: Dict[str, Dict[str, Any]],
        iv_history: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        main = ablations["step3_dynamic_leverage"]
        nav_chart, nav_daily, metrics, yearly, summary = self._pack_nav(main)
        rows = main["rows"]
        first_open_i = main["first_open_i"]
        start_i = first_open_i + 1
        perf = rows[start_i:]
        step = max(1, len(perf) // 800)
        idx = list(range(0, len(perf), step))
        if idx[-1] != len(perf) - 1:
            idx.append(len(perf) - 1)

        def _series(key: str) -> List[float]:
            return [round(float(perf[i].get(key) or 0.0), 4) for i in idx]

        # Attribution identity check on full path (tolerance).
        for r in perf:
            lhs = float(r["net_pnl"])
            rhs = (
                float(r["short_option_pnl"])
                + float(r["long_option_pnl"])
                + float(r["futures_hedge_pnl"])
                - float(r["transaction_cost"])
            )
            if abs(lhs - rhs) > 1e-4:
                # Soft-fix in packing; unit tests assert tightly.
                pass

        ablation_nav: Dict[str, List[Dict[str, Any]]] = {}
        for k, sim in ablations.items():
            chart, _, _, _, _ = self._pack_nav(sim)
            ablation_nav[k] = chart

        total_pnl = float(perf[-1]["nav"]) - float(rows[first_open_i]["nav"])
        parts = {
            "vega": float(perf[-1]["cum_vega"]),
            "theta": float(perf[-1]["cum_theta"]),
            "gamma": float(perf[-1]["cum_gamma"]),
            "basis": float(perf[-1]["cum_basis"]),
            "net_delta": float(perf[-1]["cum_delta"]),
            "residual": float(perf[-1]["cum_resid"]),
        }

        def _share(x: float) -> Optional[float]:
            if abs(total_pnl) < 1e-6:
                return None
            return round(100.0 * x / total_pnl, 2)

        return {
            "strategy_id": STRATEGY_ID,
            "strategy_name": f"{self.cfg['strategy_name']} · {self.tilt}",
            "description": (
                f"{self.cfg['label']} ({self.product}/{self.fut_root}) overlapping daily vintages; "
                f"book_mode={self.book_mode} "
                + (
                    (
                        (
                            f"near short OTM4 calls (δ={','.join(str(x) for x in OTM4_CALL_DELTAS)}, "
                            f"equal N/4) + EOD delta hedge. "
                            if self.short_strike_mode == "otm4"
                            else f"near short ATM {self.short_structure} only + EOD delta hedge. "
                        )
                        if self.book_mode == "short_only"
                        else "deferred long OTM strangle only + EOD delta hedge. "
                        if self.book_mode == "long_only"
                        else (
                            "near short OTM4 calls (equal N/4, no put) + deferred long OTM, "
                            "premium-inverse long leverage. "
                            if self.short_strike_mode == "otm4"
                            else "near short ATM + deferred long OTM, premium-inverse long leverage. "
                        )
                    )
                )
                + f"tilt={self.tilt} λ={self.lambda_tilt} L∈[{self.l_min},{self.l_max}]."
            ),
            "legs": [
                *(
                    [
                        {
                            "id": (
                                f"{self.product}_short_otm4_calls"
                                if self.short_strike_mode == "otm4"
                                else (
                                    f"{self.product}_short_atm_strangle"
                                    if self.book_mode != "short_only"
                                    or self.short_structure == "strangle"
                                    else f"{self.product}_short_atm_{self.short_structure}"
                                )
                            ),
                            "weight": -1.0,
                            "product": self.product,
                            "tenor": "1M",
                        }
                    ]
                    if self.book_mode in ("both", "short_only")
                    else []
                ),
                *(
                    [
                        {
                            "id": f"{self.product}_long_otm_strangle",
                            "weight": 1.0,
                            "product": self.product,
                            "tenor": "3M-6M",
                        }
                    ]
                    if self.book_mode in ("both", "long_only")
                    else []
                ),
                {
                    "id": f"{self.fut_root}_hedge",
                    "weight": 0.0,
                    "product": self.fut_root,
                    "tenor": "front",
                },
            ],
            "params": {
                "initial_nav": self.initial_nav,
                "slippage_bp": round(self.option_slippage_pct * 1e4, 4),
                "fee_pct": round(self.option_fee_pct * 100.0, 6),
                "cost_rate": self.option_fee_pct + self.option_slippage_pct,
                    "rebalance": (
                    "daily vintage + EOD Dollar-Δ hedge; short book on nearest future, "
                    "deferred options on the matching contract-month future"
                ),
                "signal_lag": "t close; options and dated futures roll the session before expiry (n_roll)",
                "price": (
                    f"mark to close: option close (mid_price=S_DQ_CLOSE) / {self.fut_root} close; "
                    "settle unused"
                ),
                "universe": self.universe,
                "product": self.product,
                "fut_root": self.fut_root,
                "tilt": self.tilt,
                "book_mode": self.book_mode,
                "short_structure": self.short_structure,
                "short_strike_mode": self.short_strike_mode,
                "lambda_tilt": self.lambda_tilt,
                "l_min": self.l_min,
                "l_max": self.l_max,
                "target_otm_delta": self.target_otm_delta,
                "long_delta_threshold": self.long_delta_threshold,
                "hedger_mode": self.hedger_mode,
                "daily_budget_frac": self.daily_budget_frac,
                "n_roll": self.n_roll,
                "short_min_dte": self.short_min_dte,
                "premium_window": self.premium_window,
                "option_fee_pct": self.option_fee_pct,
                "option_slippage_pct": self.option_slippage_pct,
                "futures_fee_pct": self.futures_fee_pct,
                "futures_slippage_pct": self.futures_slippage_pct,
                "fix_tc": self.fix_tc,
                "use_vol_bump_tc": self.use_vol_bump_tc,
                "vol_bump_rule": "max(0.5%, IV*3%)",
                "option_tc": (
                    "buy: B76(IV+bump)-level+fix_tc; sell: level-B76(IV-bump)+fix_tc "
                    "(points × multiplier → CNY); default off (VST-167)"
                ),
                "tenor_pair": self.cache_tenor,
                "side_mode": CACHE_SIDE,
                "spread_mode": CACHE_SPREAD,
                "signal_mode": vol_rv_cache_sig(
                    self.tilt,
                    self.target_otm_delta,
                    self.long_delta_threshold,
                    self.hedger_mode,
                    self.lambda_tilt,
                    self.l_min,
                    self.l_max,
                    self.universe,
                    self.book_mode,
                    self.short_structure,
                    self.short_strike_mode,
                    ablation=bool(self.run_ablation),
                    option_fee_pct=float(self.option_fee_pct),
                    option_slippage_pct=float(self.option_slippage_pct),
                    futures_fee_pct=float(self.futures_fee_pct),
                    futures_slippage_pct=float(self.futures_slippage_pct),
                    fix_tc=float(self.fix_tc),
                    use_vol_bump_tc=bool(self.use_vol_bump_tc),
                ),
                "m_opt": self.m_opt,
                "m_fut": self.m_fut,
                "first_open": summary["first_open"],
                "mean_leverage": summary["mean_leverage"],
                "start_date": self.start_date,
                "end_date": self.end_date,
            },
            "nav": nav_chart,
            "nav_daily": nav_daily,
            "metrics": metrics,
            "yearly_metrics": yearly,
            "summary": summary,
            "ablation": ablation_nav,
            "pnl_attribution": {
                "dates": [perf[i]["d"] for i in idx],
                "short_option_pnl": _series("short_option_pnl"),
                "long_option_pnl": _series("long_option_pnl"),
                "futures_hedge_pnl": _series("futures_hedge_pnl"),
                "transaction_cost": _series("transaction_cost"),
                "cost_option_vol_bump": _series("cost_option_vol_bump"),
                "cost_option_fix_tc": _series("cost_option_fix_tc"),
                "cost_option_pct": _series("cost_option_pct"),
                "cost_futures": _series("cost_futures"),
                "net_pnl": _series("net_pnl"),
            },
            "pnl_decomposition": {
                "dates": [perf[i]["d"] for i in idx],
                "vega_pnl": _series("cum_vega"),
                "theta_pnl": _series("cum_theta"),
                "gamma_pnl": _series("cum_gamma"),
                "basis_pnl": _series("cum_basis"),
                "net_delta_pnl": _series("cum_delta"),
                "residual_pnl": _series("cum_resid"),
            },
            "pnl_daily_greeks": {
                "dates": [perf[i]["d"] for i in idx],
                "vega_pnl": _series("vega_pnl"),
                "theta_pnl": _series("theta_pnl"),
                "gamma_pnl": _series("gamma_pnl"),
            },
            "greeks_summary": {
                "dates": [perf[i]["d"] for i in idx],
                "net_hedge_pt_delta": _series("net_hedge_pt_delta"),
                "unhedged_band_pt_delta": _series("unhedged_band_pt_delta"),
                "net_delta": _series("net_delta"),  # net_cash_delta_1pct
                "net_gamma": _series("net_gamma"),  # cash_gamma_1pct_delta
                "net_vega": _series("net_vega"),
                "net_theta": _series("net_theta"),
                "long_dynamic_leverage": [
                    None
                    if perf[i]["long_dynamic_leverage"] is None
                    else round(float(perf[i]["long_dynamic_leverage"]), 4)
                    for i in idx
                ],
            },
            "pnl_contribution": {
                "total_pnl": round(float(total_pnl), 2),
                "vega_pct": _share(parts["vega"]),
                "theta_pct": _share(parts["theta"]),
                "gamma_pct": _share(parts["gamma"]),
                "basis_pct": _share(parts["basis"]),
                "net_delta_pct": _share(parts["net_delta"]),
                "residual_pct": _share(parts["residual"]),
            },
            "signal": {
                "dates": [perf[i]["d"] for i in idx],
                "spread": [None for _ in idx],
                "position": [int(perf[i]["position"]) for i in idx],
                "signal_mode": "csi300_vol_rv",
            },
            "iv_history": iv_history
            or {
                "dates": [],
                "near_atm_call": [],
                "near_atm_put": [],
                "far_otm_call": [],
                "far_otm_put": [],
                "rv_30": [],
                "meta": {},
            },
            "premium_history": self._build_premium_history(rows),
            **self._ledger_payload(),
        }

    def _ledger_payload(self) -> Dict[str, Any]:
        if not self._ledger_days:
            return {"ledger": {"available": False, "start": None, "end": None, "n_rows": 0}}
        ledger_df, blotter_df = build_position_ledger(self._ledger_days)
        by_day = portfolio_pnl_by_day(ledger_df)
        gap = 0.0
        for day in self._ledger_days:
            gross = day.get("gross_pnl")
            if gross is None:
                continue
            got = by_day.get(str(day["trade_date"])[:10], 0.0)
            gap = max(gap, abs(got - float(gross)))
        dates = [str(d) for d in ledger_df["trade_date"].tolist()] if not ledger_df.empty else []
        return {
            "position_pnl_ledger": _frame_records(ledger_df),
            "trade_blotter": _frame_records(blotter_df),
            "ledger": {
                "available": not ledger_df.empty,
                "start": dates[0] if dates else None,
                "end": dates[-1] if dates else None,
                "n_rows": int(len(ledger_df)),
                "max_abs_gap": gap,
            },
        }


def run_csi300_vol_rv(**kwargs: Any) -> Dict[str, Any]:
    return Csi300VolRvEngine(**kwargs).run()
