"""Read-only analytical tools for Gemini function calling."""
from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from typing import Any, Dict, List, Optional

from rag.retriever import hybrid_search

log = logging.getLogger("clsa.agent.tools")

# Per-request UI context injected by the chat endpoint
_UI_CONTEXT: ContextVar[Dict[str, Any]] = ContextVar("agent_ui_context", default={})


def set_ui_context(ctx: Optional[Dict[str, Any]]) -> None:
    _UI_CONTEXT.set(dict(ctx or {}))


def get_ui_context() -> Dict[str, Any]:
    return dict(_UI_CONTEXT.get() or {})


def search_algorithm_knowledge(query: str, module_hint: str | None = None) -> Dict[str, Any]:
    hint = module_hint or (get_ui_context().get("module_tag") if get_ui_context() else None)
    hits = hybrid_search(query, module_hint=hint, top_k=6)
    return {
        "query": query,
        "module_hint": hint,
        "hits": [
            {
                "path": h.get("source_path"),
                "symbol": h.get("symbol_name"),
                "module": h.get("module_tag"),
                "latex": h.get("latex_formulas") or "",
                "summary": h.get("semantic_summary") or "",
                "code": h.get("raw_code") or "",
                "score": h.get("score"),
            }
            for h in hits
        ],
    }


def _max_drawdown(navs: List[float], dates: List[str]) -> Dict[str, Any]:
    if not navs:
        return {"max_drawdown": 0.0, "peak_date": None, "trough_date": None}
    peak = navs[0]
    peak_i = 0
    worst = 0.0
    trough_i = 0
    best_peak_i = 0
    for i, v in enumerate(navs):
        if v > peak:
            peak = v
            peak_i = i
        dd = (v / peak) - 1.0 if peak else 0.0
        if dd < worst:
            worst = dd
            trough_i = i
            best_peak_i = peak_i
    return {
        "max_drawdown": float(worst),
        "peak_date": dates[best_peak_i] if dates else None,
        "trough_date": dates[trough_i] if dates else None,
    }


def _filter_nav(
    rows: List[dict], start_date: Optional[str], end_date: Optional[str]
) -> List[dict]:
    out = []
    for r in rows:
        d = str(r.get("trade_date") or "")[:10]
        if start_date and d < start_date[:10]:
            continue
        if end_date and d > end_date[:10]:
            continue
        out.append(r)
    return out


def analyze_qis_backtest_attribution(
    run_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> Dict[str, Any]:
    rows: List[dict] = []
    meta: Dict[str, Any] = {"run_id": run_id}
    try:
        from storage.qis_hot_cache import pg_get_run_by_id

        packed = pg_get_run_by_id(run_id)
        if packed:
            rows = list(packed.get("nav_rows") or [])
            meta.update(
                {
                    "strategy_type": packed.get("strategy_type"),
                    "universe_code": packed.get("universe_code"),
                    "status": packed.get("status"),
                    "summary": packed.get("summary") or {},
                }
            )
    except Exception as e:
        log.warning("pg_get_run_by_id failed: %s", e)

    if not rows:
        # Offline: try to reconstruct from sqlite payload nav series if present in ui context dims — not available by run_id.
        return {
            "error": "run_id not found in Cloud SQL (offline sqlite has no UUID run_id index)",
            "run_id": run_id,
        }

    window = _filter_nav(rows, start_date, end_date)
    if not window:
        return {"error": "no nav rows in window", "run_id": run_id, "meta": meta}

    navs = [float(r.get("nav") or 0.0) for r in window]
    dates = [str(r.get("trade_date"))[:10] for r in window]
    total_return = (navs[-1] / navs[0] - 1.0) if navs[0] else 0.0
    dd = _max_drawdown(navs, dates)

    def _sum(key: str) -> float:
        s = 0.0
        for r in window:
            v = r.get(key)
            if v is None:
                continue
            try:
                s += float(v)
            except (TypeError, ValueError):
                pass
        return s

    regime_counts: Dict[str, int] = {}
    for r in window:
        k = str(r.get("regime_state"))
        regime_counts[k] = regime_counts.get(k, 0) + 1

    return {
        "run_id": run_id,
        "window": {"start": dates[0], "end": dates[-1], "n_days": len(dates)},
        "total_return": total_return,
        "start_nav": navs[0],
        "end_nav": navs[-1],
        "drawdown": dd,
        "greeks_pnl": {
            "delta_pnl": _sum("delta_pnl"),
            "gamma_pnl": _sum("gamma_pnl"),
            "vega_pnl": _sum("vega_pnl"),
            "theta_pnl": _sum("theta_pnl"),
            "daily_pnl": _sum("daily_pnl"),
        },
        "regime_state_counts": regime_counts,
        "meta": meta,
    }


def query_market_and_vol_context(
    ticker: str,
    start_date: str,
    end_date: str,
) -> Dict[str, Any]:
    ticker_u = (ticker or "").strip().upper()
    start = (start_date or "")[:10]
    end = (end_date or "")[:10]
    pg_hit = _query_ts_market(ticker_u, start, end)
    if pg_hit and pg_hit.get("n_rows", 0) > 0:
        return pg_hit
    return _query_file_market(ticker_u, start, end)


def _query_ts_market(ticker: str, start: str, end: str) -> Optional[Dict[str, Any]]:
    try:
        from config.storage_config import get_storage_settings

        if not get_storage_settings().use_postgres:
            return None
        from db.session import get_sync_engine
        from sqlalchemy import text

        engine = get_sync_engine()
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT t.trade_date, t.spot_close, t.iv_30d, t.rv_20d, t.fut_front,
                           a.ticker
                      FROM ts_market_eod t
                      JOIN dim_assets a ON a.asset_id = t.asset_id
                     WHERE UPPER(a.ticker) = :ticker
                       AND t.trade_date BETWEEN CAST(:s AS date) AND CAST(:e AS date)
                     ORDER BY t.trade_date
                    """
                ),
                {"ticker": ticker, "s": start, "e": end},
            ).mappings().all()
            skew_rows = conn.execute(
                text(
                    """
                    SELECT v.trade_date, v.tenor_days, v.atm_vol, v.skew_25d
                      FROM ts_vol_surface_params v
                      JOIN dim_assets a ON a.asset_id = v.asset_id
                     WHERE UPPER(a.ticker) = :ticker
                       AND v.trade_date BETWEEN CAST(:s AS date) AND CAST(:e AS date)
                     ORDER BY v.trade_date
                     LIMIT 500
                    """
                ),
                {"ticker": ticker, "s": start, "e": end},
            ).mappings().all()
        if not rows:
            return {"source": "postgresql", "n_rows": 0, "ticker": ticker}
        spots = [float(r["spot_close"]) for r in rows if r["spot_close"] is not None]
        ivs = [float(r["iv_30d"]) for r in rows if r["iv_30d"] is not None]
        rvs = [float(r["rv_20d"]) for r in rows if r["rv_20d"] is not None]
        spreads = []
        for r in rows:
            if r["iv_30d"] is not None and r["rv_20d"] is not None:
                spreads.append(float(r["iv_30d"]) - float(r["rv_20d"]))
        skew = [float(r["skew_25d"]) for r in skew_rows if r["skew_25d"] is not None]
        return {
            "source": "postgresql",
            "ticker": ticker,
            "n_rows": len(rows),
            "spot_return": (spots[-1] / spots[0] - 1.0) if len(spots) >= 2 and spots[0] else None,
            "iv_30d": {"start": ivs[0] if ivs else None, "end": ivs[-1] if ivs else None},
            "rv_20d": {"start": rvs[0] if rvs else None, "end": rvs[-1] if rvs else None},
            "iv_rv_spread": {
                "mean": sum(spreads) / len(spreads) if spreads else None,
                "start": spreads[0] if spreads else None,
                "end": spreads[-1] if spreads else None,
            },
            "skew_25d": {
                "start": skew[0] if skew else None,
                "end": skew[-1] if skew else None,
            },
        }
    except Exception as e:
        log.warning("ts_market query failed: %s", e)
        return None


def _query_file_market(ticker: str, start: str, end: str) -> Dict[str, Any]:
    """Fallback: index_spot parquet / cffex-like sqlite via data_paths."""
    try:
        import pandas as pd
        from data_paths import index_spot, cffex_vol
    except Exception as e:
        return {"error": f"file market unavailable: {e}", "ticker": ticker}

    out: Dict[str, Any] = {"source": "files", "ticker": ticker}
    try:
        spot_path = index_spot()
        df = pd.read_parquet(spot_path)
        # Heuristic column pick
        cols = {c.lower(): c for c in df.columns}
        date_col = cols.get("trade_date") or cols.get("date") or list(df.columns)[0]
        # Prefer ticker-named column or close
        value_col = None
        for cand in (ticker.lower(), ticker.upper(), "close", "spot", "px"):
            if cand in cols:
                value_col = cols[cand]
                break
            for c in df.columns:
                if cand in str(c).lower():
                    value_col = c
                    break
            if value_col:
                break
        if value_col is None:
            numeric = [c for c in df.columns if c != date_col]
            value_col = numeric[0] if numeric else None
        if value_col is not None:
            tmp = df[[date_col, value_col]].copy()
            tmp[date_col] = pd.to_datetime(tmp[date_col], errors="coerce")
            tmp = tmp.dropna()
            mask = (tmp[date_col] >= start) & (tmp[date_col] <= end)
            w = tmp.loc[mask]
            if len(w) >= 2:
                s0 = float(w.iloc[0][value_col])
                s1 = float(w.iloc[-1][value_col])
                out["spot_return"] = (s1 / s0 - 1.0) if s0 else None
                out["n_rows"] = int(len(w))
                out["spot_col"] = str(value_col)
    except Exception as e:
        out["spot_error"] = str(e)

    try:
        # Optional: peek cffex vol for IV-ish series if ticker looks like IF/IH/IC/IM
        if ticker in {"IF", "IH", "IC", "IM", "IO", "HO", "MO"}:
            import sqlite3

            db = cffex_vol()
            conn = sqlite3.connect(str(db))
            try:
                tables = [
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                ]
                out["cffex_tables_sample"] = tables[:8]
            finally:
                conn.close()
    except Exception as e:
        out["vol_error"] = str(e)

    if "n_rows" not in out:
        out["n_rows"] = 0
        out["note"] = (
            "ts_market_eod empty; file fallback returned limited spot stats. "
            "Market ETL into Cloud SQL is a later stage."
        )
    return out


def inspect_ui_context_snapshot() -> Dict[str, Any]:
    ctx = get_ui_context()
    # Enforce size discipline
    blob = json.dumps(ctx, ensure_ascii=False, default=str)
    if len(blob) > 3000:
        ctx = {
            "view_name": ctx.get("view_name") or ctx.get("viewName"),
            "module_tag": ctx.get("module_tag") or ctx.get("moduleTag"),
            "active_run_id": ctx.get("active_run_id") or ctx.get("activeRunId"),
            "focus_target": ctx.get("focus_target") or ctx.get("focusTarget"),
            "kpi_summary": ctx.get("kpi_summary") or ctx.get("kpiSummary"),
            "note": "truncated_ui_context",
        }
    return {"ui_context": ctx}


TOOL_DECLARATIONS = [
    {
        "name": "search_algorithm_knowledge",
        "description": (
            "Hybrid RAG search over backend algorithms, formulas, and variable definitions. "
            "Use for JWSVI, Dupire, Greeks, QIS signals, HOM, correlation, earnings strip, etc."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "module_hint": {
                    "type": "string",
                    "nullable": True,
                    "description": "qis|exotic_pricer|vol_surface|greeks|correlation|event_driven|vol_spread",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "analyze_qis_backtest_attribution",
        "description": (
            "Read-only attribution over a cached QIS run: total return, max drawdown window, "
            "regime_state breakdown, cumulative delta/gamma/vega/theta PnL."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "start_date": {"type": "string", "nullable": True},
                "end_date": {"type": "string", "nullable": True},
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "query_market_and_vol_context",
        "description": (
            "Summarize spot performance, IV-RV spread, and skew over a date range "
            "from Cloud SQL ts_* tables or local parquet/sqlite fallback."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string"},
                "start_date": {"type": "string"},
                "end_date": {"type": "string"},
            },
            "required": ["ticker", "start_date", "end_date"],
        },
    },
    {
        "name": "inspect_ui_context_snapshot",
        "description": "Summarize the structured UI context the frontend sent with this chat turn.",
        "parameters": {"type": "object", "properties": {}},
    },
]


def dispatch_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    fn = {
        "search_algorithm_knowledge": search_algorithm_knowledge,
        "analyze_qis_backtest_attribution": analyze_qis_backtest_attribution,
        "query_market_and_vol_context": query_market_and_vol_context,
        "inspect_ui_context_snapshot": inspect_ui_context_snapshot,
    }.get(name)
    if not fn:
        return {"error": f"unknown tool {name}"}
    try:
        return fn(**(args or {}))
    except TypeError as e:
        return {"error": f"bad args for {name}: {e}"}
    except Exception as e:
        log.exception("tool %s failed", name)
        return {"error": str(e)}
