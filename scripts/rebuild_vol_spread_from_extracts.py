"""Rebuild vol_spread_levels.parquet from cffex + per-product commodity extracts."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_vol_spread_levels as b  # noqa: E402

EXTRACTS = [
    ("AU", ROOT / "data" / "commodity_vol_au.sqlite"),
    ("CU", ROOT / "data" / "commodity_vol_cu.sqlite"),
    ("SC", ROOT / "data" / "commodity_vol_sc.sqlite"),
    ("GC", ROOT / "data" / "commodity_vol_gc.sqlite"),
    ("CL", ROOT / "data" / "commodity_vol_cl.sqlite"),
    ("ES", ROOT / "data" / "commodity_vol_es.sqlite"),
]


def main() -> None:
    records = []
    eq = ROOT / "data" / "cffex_vol.sqlite"
    print("=== equity ===")
    con = sqlite3.connect(str(eq))
    records.extend(b.process_universe(con, b.EQUITY))
    con.close()

    print("=== commodity extracts ===")
    for prod, path in EXTRACTS:
        if not path.exists() or path.stat().st_size <= 0:
            print(f"  skip {prod}: missing {path.name}")
            continue
        print(f"  {prod} from {path.name}")
        con = sqlite3.connect(str(path))
        records.extend(
            b.process_universe(
                con,
                [{"public": prod, "db": prod, "asset_class": "equity" if prod == "ES" else "commodity"}],
            )
        )
        con.close()

    import pandas as pd

    df = pd.DataFrame(records)
    b.OUT.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(b.OUT, index=False)
    print(f"wrote {b.OUT} rows={len(df):,} max_d={df['d'].max() if len(df) else None}")


if __name__ == "__main__":
    main()
