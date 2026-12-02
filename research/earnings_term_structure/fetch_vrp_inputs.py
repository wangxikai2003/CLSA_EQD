#!/usr/bin/env python3
"""Fetch / assemble canonical VRP inputs from CMDS (+ local WRDS parquet, Wind optional).

Outputs under ``data/`` next to this script:
  - events_df.parquet
  - stock_prices_df.parquet
  - rates_df.parquet
  - options_df.parquet   (normalized WRDS slice overlapping price/events)
  - fetch_manifest.json

Credentials: CMDS via CMDS_* / CMDS_CREDS_DOCX (same as 课题：correlation).
WRDS live pull needs WRDS_PASSWORD; if missing, reuses local OptionMetrics parquet.
Wind BMO/AMC enrichment needs Wind terminal; if ``w.start`` fails, timing stays UNKNOWN.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data"
CORR = Path("/Users/wangxikai/Desktop/CITICS CLSA/课题：correlation")
VT_RATES = Path("/Users/wangxikai/Desktop/CITICS CLSA/vol_trading/data/rates_eod.parquet")
UNIVERSE_CSV = CORR / "data" / "us_corr_universe_ndx30.csv"
WRDS_NDX = CORR / "data" / "wrds_optionm" / "us_equity_option_eod_ndx30_wrds.parquet"
EQ_PANEL = CORR / "data" / "cmds_us_equity_panel.parquet"

SPY_SEC_ID = "scFeSXlmy0GB"  # BB_TICKER = SPY US


def _setup_cmds_env() -> None:
    os.environ.setdefault("CMDS_HOST", "10.23.129.18")
    os.environ.setdefault("CMDS_PORT", "21010")
    os.environ.setdefault("CMDS_SERVICE", "cmds")
    docx = Path("/Users/wangxikai/Desktop/CITICS CLSA/公司数据库/CMDS数据库.docx")
    if docx.exists():
        os.environ.setdefault("CMDS_CREDS_DOCX", str(docx))
    jar = CORR / "lib" / "ojdbc8.jar"
    if jar.exists():
        os.environ.setdefault("CMDS_OJDBC_JAR", str(jar))
    if str(CORR) not in sys.path:
        sys.path.insert(0, str(CORR))


def _in_list(values: list[str]) -> str:
    return ",".join("'" + v.replace("'", "''") + "'" for v in values)


def load_universe() -> pd.DataFrame:
    u = pd.read_csv(UNIVERSE_CSV)
    u["ticker"] = u["TICKER"].astype(str).str.upper().str.strip()
    u["bb_ticker"] = u["BB_TICKER"].astype(str)
    u["sec_id"] = u["SEC_ID"].astype(str)
    u["wind_code"] = u["CONSTITUENT_WINDCODE"].astype(str)
    return u[["ticker", "bb_ticker", "sec_id", "wind_code"]].drop_duplicates("ticker")


def fetch_events_worldscope(tickers: list[str], start: str = "20240101", end: str = "20261231") -> pd.DataFrame:
    from cmds_connect import read_sql

    sql = f"""
    SELECT TICKER, FREQDESC, FISCALYEAR, PERIODENDDATE, REPORTDATE, POINTDATE
    FROM CMDS.WORLDSCOPEFINANCIALREPORT
    WHERE UPPER(TICKER) IN ({_in_list([t.upper() for t in tickers])})
      AND UPPER(FREQDESC) LIKE 'QUARTER%'
      AND REPORTDATE IS NOT NULL
      AND REPORTDATE BETWEEN '{start}' AND '{end}'
    """
    raw = read_sql(sql)
    if raw.empty:
        return pd.DataFrame(columns=["ticker", "ead_date", "ead_timing", "ex_div_date", "period_end", "source"])
    raw.columns = [str(c).upper() for c in raw.columns]
    out = (
        raw.assign(
            ticker=raw["TICKER"].astype(str).str.upper().str.strip(),
            ead_date=pd.to_datetime(raw["REPORTDATE"].astype(str), format="%Y%m%d", errors="coerce"),
            period_end=pd.to_datetime(raw["PERIODENDDATE"].astype(str), format="%Y%m%d", errors="coerce"),
        )
        .dropna(subset=["ead_date"])
        .drop_duplicates(["ticker", "ead_date"])
        .sort_values(["ticker", "ead_date"])
    )
    out["ead_timing"] = "UNKNOWN"
    out["ex_div_date"] = pd.NaT
    out["source"] = "CMDS.WORLDSCOPEFINANCIALREPORT"
    return out[["ticker", "ead_date", "ead_timing", "ex_div_date", "period_end", "source"]].reset_index(drop=True)


def enrich_timing_with_wind(events: pd.DataFrame, timeout_sec: int = 25) -> pd.DataFrame:
    """Best-effort BMO/AMC from Wind; leaves UNKNOWN on failure."""
    try:
        from WindPy import w  # type: ignore
    except Exception as exc:
        print(f"[wind] import failed: {exc}", flush=True)
        return events

    # Wind start can hang if terminal is down — guard with alarm where available.
    import signal

    def _timeout_handler(signum, frame):  # noqa: ANN001
        raise TimeoutError("Wind w.start timed out")

    try:
        if hasattr(signal, "SIGALRM"):
            signal.signal(signal.SIGALRM, _timeout_handler)
            signal.alarm(timeout_sec)
        r = w.start()
        if hasattr(signal, "SIGALRM"):
            signal.alarm(0)
        if getattr(r, "ErrorCode", 1) != 0:
            print(f"[wind] start ErrorCode={r.ErrorCode}", flush=True)
            return events
    except Exception as exc:
        if hasattr(signal, "SIGALRM"):
            signal.alarm(0)
        print(f"[wind] start failed: {exc}", flush=True)
        return events

    # Try wset companycalendar per ticker (Wind code *.O)
    out = events.copy()
    timing_map: dict[tuple[str, date], str] = {}
    for ticker in sorted(out["ticker"].unique()):
        wind_code = f"{ticker}.O"
        try:
            x = w.wset(
                "companycalendar",
                f"startdate=2024-01-01;enddate=2026-12-31;windcode={wind_code}",
            )
        except Exception as exc:
            print(f"[wind] wset fail {ticker}: {exc}", flush=True)
            continue
        if getattr(x, "ErrorCode", 1) != 0 or not x.Data:
            continue
        fields = [str(f).lower() for f in x.Fields]
        data = {fields[i]: x.Data[i] for i in range(len(fields))}
        # Heuristic field names
        date_key = next((k for k in data if "date" in k and "earn" in k or k in {"date", "event_date", "announcementdate"}), None)
        if date_key is None:
            date_key = next((k for k in data if "date" in k), None)
        time_key = next((k for k in data if "time" in k or "period" in k or "amc" in k or "bmo" in k), None)
        if date_key is None:
            continue
        for i, d in enumerate(data[date_key]):
            try:
                ed = pd.Timestamp(d).date()
            except Exception:
                continue
            timing = "UNKNOWN"
            if time_key is not None:
                raw_t = str(data[time_key][i]).upper()
                if "BMO" in raw_t or "BEFORE" in raw_t or "盘前" in raw_t or raw_t in {"1", "AM"}:
                    timing = "BMO"
                elif "AMC" in raw_t or "AFTER" in raw_t or "盘后" in raw_t or raw_t in {"2", "PM"}:
                    timing = "AMC"
            timing_map[(ticker, ed)] = timing

    if timing_map:
        def _map_row(row: pd.Series) -> str:
            key = (str(row["ticker"]), pd.Timestamp(row["ead_date"]).date())
            return timing_map.get(key, row["ead_timing"])

        out["ead_timing"] = out.apply(_map_row, axis=1)
        print(f"[wind] enriched timing for {sum(1 for v in timing_map.values() if v != 'UNKNOWN')} events", flush=True)
    else:
        print("[wind] no timing rows matched; keeping UNKNOWN", flush=True)
    return out


def fetch_stock_prices(universe: pd.DataFrame, start: str = "20240101", end: str = "20261130") -> pd.DataFrame:
    from cmds_connect import read_sql

    sec_ids = universe["sec_id"].tolist() + [SPY_SEC_ID]
    sql = f"""
    SELECT s.BB_TICKER, s.SEC_ID, e.TRADE_DATE, e.OPEN_PRICE, e.CLOSE_PRICE, e.ADJCLOSE_FORWARD
    FROM CDM.SECURITYCODE s
    JOIN CDM.EQUITYEOD e ON e.SEC_ID = s.SEC_ID
    WHERE e.SEC_ID IN ({_in_list(sec_ids)})
      AND e.TRADE_DATE BETWEEN '{start}' AND '{end}'
    """
    raw = read_sql(sql)
    raw.columns = [str(c).upper() for c in raw.columns]
    bb_to_ticker = {r.bb_ticker: r.ticker for r in universe.itertuples()}
    bb_to_ticker["SPY US"] = "SPY"
    raw["ticker"] = raw["BB_TICKER"].map(bb_to_ticker)
    raw = raw.dropna(subset=["ticker"])
    close = pd.to_numeric(raw["CLOSE_PRICE"], errors="coerce")
    adj = pd.to_numeric(raw["ADJCLOSE_FORWARD"], errors="coerce")
    adj = adj.where(adj.notna(), close)
    out = pd.DataFrame(
        {
            "quote_date": pd.to_datetime(raw["TRADE_DATE"].astype(str), format="%Y%m%d", errors="coerce").dt.date,
            "ticker": raw["ticker"].astype(str).str.upper(),
            "close": close,
            "adj_close": adj,
        }
    ).dropna(subset=["quote_date", "close"])
    return out.sort_values(["ticker", "quote_date"]).reset_index(drop=True)


def build_rates_df(start: str = "2024-01-01", end: str = "2026-12-31") -> pd.DataFrame:
    if not VT_RATES.exists():
        # Fallback constant curve
        days = pd.bdate_range(start, end)
        return pd.DataFrame(
            {
                "quote_date": [d.date() for d in days for _ in (7, 30, 90, 365)],
                "days": [7, 30, 90, 365] * len(days),
                "rate": [0.045, 0.045, 0.046, 0.048] * len(days),
            }
        )
    r = pd.read_parquet(VT_RATES)
    r = r.loc[r["wind_code"] == "SOFR.IR"].copy()
    r["trade_date"] = pd.to_datetime(r["trade_date"])
    r = r.loc[(r["trade_date"] >= start) & (r["trade_date"] <= end)]
    rows = []
    for _, row in r.iterrows():
        base = float(row["rate"])
        qd = row["trade_date"].date()
        for days, bump in [(7, -0.001), (30, 0.0), (90, 0.001), (365, 0.003)]:
            rows.append({"quote_date": qd, "days": days, "rate": base + bump})
    return pd.DataFrame(rows)


def normalize_wrds_options_slice(
    tickers: list[str],
    start: str = "2024-09-01",
    end: str = "2025-08-29",
) -> pd.DataFrame:
    """Reuse local WRDS OptionMetrics parquet (IV available)."""
    if not WRDS_NDX.exists():
        raise FileNotFoundError(f"missing WRDS parquet: {WRDS_NDX}")
    # Read only needed columns
    cols = [
        "date",
        "exdate",
        "cp_flag",
        "strike_price",
        "best_bid",
        "best_offer",
        "impl_volatility",
        "volume",
        "open_interest",
        "ticker",
    ]
    df = pd.read_parquet(WRDS_NDX, columns=cols)
    df["ticker"] = df["ticker"].astype(str).str.upper().str.strip()
    df = df.loc[df["ticker"].isin([t.upper() for t in tickers])]
    df["date"] = pd.to_datetime(df["date"])
    df = df.loc[(df["date"] >= start) & (df["date"] <= end)]
    strike = pd.to_numeric(df["strike_price"], errors="coerce")
    if strike.median(skipna=True) > 500:
        strike = strike / 1000.0
    bid = pd.to_numeric(df["best_bid"], errors="coerce")
    ask = pd.to_numeric(df["best_offer"], errors="coerce")
    out = pd.DataFrame(
        {
            "quote_date": df["date"].dt.date,
            "ticker": df["ticker"],
            "expiration": pd.to_datetime(df["exdate"]).dt.date,
            "strike": strike,
            "option_type": df["cp_flag"].astype(str).str.upper().str[0],
            "bid": bid,
            "ask": ask,
            "mid": (bid + ask) / 2.0,
            "iv": pd.to_numeric(df["impl_volatility"], errors="coerce"),
            "volume": pd.to_numeric(df["volume"], errors="coerce"),
            "open_interest": pd.to_numeric(df["open_interest"], errors="coerce"),
        }
    )
    return out.reset_index(drop=True)


def main() -> int:
    _setup_cmds_env()
    OUT.mkdir(parents=True, exist_ok=True)
    universe = load_universe()
    tickers = universe["ticker"].tolist()
    print(f"universe n={len(tickers)}: {tickers}", flush=True)

    print("fetching Worldscope earnings REPORTDATE via CMDS...", flush=True)
    events = fetch_events_worldscope(tickers)
    print(f"  events raw={len(events)} tickers={events['ticker'].nunique()}", flush=True)
    # Wind start() can hang indefinitely if Wind terminal is down — opt-in only.
    if os.environ.get("VRP_ENABLE_WIND", "").strip() in {"1", "true", "TRUE", "yes"}:
        events = enrich_timing_with_wind(events)
    else:
        print("[wind] skipped (set VRP_ENABLE_WIND=1 to enrich BMO/AMC)", flush=True)

    print("fetching equity+SPY prices via CMDS...", flush=True)
    prices = fetch_stock_prices(universe)
    print(
        f"  prices rows={len(prices)} tickers={prices['ticker'].nunique()} "
        f"SPY={int((prices['ticker']=='SPY').sum())} "
        f"{prices['quote_date'].min()}→{prices['quote_date'].max()}",
        flush=True,
    )

    # Persist CMDS outputs first (CSV is robust under broken anaconda pyarrow).
    OUT.mkdir(parents=True, exist_ok=True)
    events_csv = OUT / "events_df.csv.gz"
    prices_csv = OUT / "stock_prices_df.csv.gz"
    events.to_csv(events_csv, index=False, compression="gzip")
    prices.to_csv(prices_csv, index=False, compression="gzip")
    print(f"  wrote {events_csv.name}, {prices_csv.name}", flush=True)

    # Assemble rates + WRDS options + parquet with system Python (healthy pyarrow).
    helper = ROOT / "_assemble_vrp_parquets.py"
    helper.write_text(
        """\
import json
from datetime import date, datetime
from pathlib import Path
import pandas as pd

OUT = Path(__file__).resolve().parent / "data"
CORR = Path("/Users/wangxikai/Desktop/CITICS CLSA/课题：correlation")
VT_RATES = Path("/Users/wangxikai/Desktop/CITICS CLSA/vol_trading/data/rates_eod.parquet")
WRDS_NDX = CORR / "data" / "wrds_optionm" / "us_equity_option_eod_ndx30_wrds.parquet"

events = pd.read_csv(OUT / "events_df.csv.gz", parse_dates=["ead_date", "period_end", "ex_div_date"])
prices = pd.read_csv(OUT / "stock_prices_df.csv.gz", parse_dates=["quote_date"])
tickers = sorted(prices["ticker"].astype(str).str.upper().unique().tolist())
tickers = [t for t in tickers if t != "SPY"]

# rates
r = pd.read_parquet(VT_RATES)
r = r.loc[r["wind_code"] == "SOFR.IR"].copy()
r["trade_date"] = pd.to_datetime(r["trade_date"])
r = r.loc[(r["trade_date"] >= "2024-01-01") & (r["trade_date"] <= "2026-12-31")]
rows = []
for _, row in r.iterrows():
    base = float(row["rate"])
    qd = row["trade_date"].date()
    for days, bump in [(7, -0.001), (30, 0.0), (90, 0.001), (365, 0.003)]:
        rows.append({"quote_date": qd, "days": days, "rate": base + bump})
rates = pd.DataFrame(rows)

# options
opt_start, opt_end = "2024-09-01", "2025-08-29"
cols = ["date","exdate","cp_flag","strike_price","best_bid","best_offer","impl_volatility","volume","open_interest","ticker"]
df = pd.read_parquet(WRDS_NDX, columns=cols)
df["ticker"] = df["ticker"].astype(str).str.upper().str.strip()
df = df.loc[df["ticker"].isin(tickers)]
df["date"] = pd.to_datetime(df["date"])
df = df.loc[(df["date"] >= opt_start) & (df["date"] <= opt_end)]
strike = pd.to_numeric(df["strike_price"], errors="coerce")
if strike.median(skipna=True) > 500:
    strike = strike / 1000.0
bid = pd.to_numeric(df["best_bid"], errors="coerce")
ask = pd.to_numeric(df["best_offer"], errors="coerce")
options = pd.DataFrame({
    "quote_date": df["date"].dt.date,
    "ticker": df["ticker"],
    "expiration": pd.to_datetime(df["exdate"]).dt.date,
    "strike": strike,
    "option_type": df["cp_flag"].astype(str).str.upper().str[0],
    "bid": bid,
    "ask": ask,
    "mid": (bid + ask) / 2.0,
    "iv": pd.to_numeric(df["impl_volatility"], errors="coerce"),
    "volume": pd.to_numeric(df["volume"], errors="coerce"),
    "open_interest": pd.to_numeric(df["open_interest"], errors="coerce"),
})

events["ead_date"] = pd.to_datetime(events["ead_date"]).dt.date
events_overlap = events.loc[
    (events["ead_date"] >= date(2024, 9, 1)) & (events["ead_date"] <= date(2025, 8, 20))
].copy()
prices["quote_date"] = pd.to_datetime(prices["quote_date"]).dt.date

events.to_parquet(OUT / "events_df.parquet", index=False)
events_overlap.to_parquet(OUT / "events_df_wrds_overlap.parquet", index=False)
prices.to_parquet(OUT / "stock_prices_df.parquet", index=False)
rates.to_parquet(OUT / "rates_df.parquet", index=False)
options.to_parquet(OUT / "options_df.parquet", index=False)

manifest = {
    "created_at": datetime.now().isoformat(timespec="seconds"),
    "events_n": int(len(events)),
    "events_overlap_n": int(len(events_overlap)),
    "prices_n": int(len(prices)),
    "spy_rows": int((prices["ticker"] == "SPY").sum()),
    "options_n": int(len(options)),
    "options_window": [opt_start, opt_end],
    "rates_n": int(len(rates)),
    "prices_tickers": sorted(prices["ticker"].astype(str).unique().tolist()),
    "sources": {
        "events": "CMDS.WORLDSCOPEFINANCIALREPORT.REPORTDATE",
        "prices": "CDM.EQUITYEOD (+ SPY US)",
        "options": str(WRDS_NDX),
        "rates": str(VT_RATES),
    },
    "files": {
        "events": str(OUT / "events_df.parquet"),
        "events_overlap": str(OUT / "events_df_wrds_overlap.parquet"),
        "prices": str(OUT / "stock_prices_df.parquet"),
        "rates": str(OUT / "rates_df.parquet"),
        "options": str(OUT / "options_df.parquet"),
    },
    "blockers": [
        "WRDS_PASSWORD unset — local WRDS parquet only through 2025-08-29",
        "Wind timing not enriched — ead_timing=UNKNOWN (engine hygiene may flip)",
    ],
}
(OUT / "fetch_manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
print(json.dumps(manifest, indent=2, default=str))
print("ASSEMBLE_OK", OUT)
""",
        encoding="utf-8",
    )
    import subprocess

    print("assembling rates/options parquet via /usr/bin/python3 ...", flush=True)
    proc = subprocess.run(
        ["/usr/bin/python3", str(helper)],
        check=False,
        capture_output=True,
        text=True,
    )
    print(proc.stdout, flush=True)
    if proc.returncode != 0:
        print(proc.stderr, flush=True)
        return proc.returncode
    print(f"wrote → {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
