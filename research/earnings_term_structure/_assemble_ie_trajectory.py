#!/usr/bin/env python3
"""Merge slim enrich_* trajectory chunks into dashboard_payload.json."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PUBLIC = ROOT.parent.parent / "public" / "event-driven"
CHUNKS = DATA / "_traj_chunks"
LOOKBACK = 21


def _key(ticker: str, ead: str) -> str:
    return f"{str(ticker).upper()}|{str(ead)[:10]}"


def _traj_map(mode_key: str, tickers: list[str]) -> dict[str, list]:
    out: dict[str, list] = {}
    missing = []
    for tkr in tickers:
        p = CHUNKS / f"enrich_{mode_key}_{tkr}.json"
        if not p.exists():
            missing.append(tkr)
            continue
        for row in json.loads(p.read_text()):
            out[_key(row["ticker"], row["ead_date"])] = row["ie_trajectory"]
    if missing:
        raise SystemExit(f"missing {mode_key} chunks: {missing}")
    return out


def main() -> None:
    payload_path = PUBLIC / "dashboard_payload.json"
    payload = json.loads(payload_path.read_text())
    for mode_key, mode_name in (("orats", "orats"), ("rule5x", "rule_5x")):
        panel = payload["modes"][mode_name]["panel"]
        tickers = sorted({str(r["ticker"]).upper() for r in panel})
        trajs = _traj_map(mode_key, tickers)
        hit = 0
        for row in panel:
            k = _key(row["ticker"], row["ead_date"])
            if k in trajs:
                row["ie_trajectory"] = trajs[k]
                hit += 1
        payload["modes"][mode_name]["algorithms"] = {
            **(payload["modes"][mode_name].get("algorithms") or {}),
            "ie_trajectory": (
                f"Pre-event IE evolution: last {LOOKBACK} trading sessions through t0 "
                f"(offset −{LOOKBACK}…0). UI defaults to 1M (21) with selectable window."
            ),
        }
        print(f"{mode_name}: patched {hit}/{len(panel)} rows", flush=True)

    payload["generated_at"] = datetime.now().isoformat()
    payload["panel"] = payload["modes"]["orats"]["panel"]
    payload["algorithms"] = payload["modes"]["orats"]["algorithms"]
    text = json.dumps(payload, indent=2)
    payload_path.write_text(text)
    (DATA / "dashboard_payload.json").write_text(text)
    print(f"Wrote {payload_path} ({payload_path.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()
