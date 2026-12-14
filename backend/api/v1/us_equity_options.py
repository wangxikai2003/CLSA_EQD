"""US equity / index option chain API (CMDS OPRA via GCS research, no bake)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/api/v1/us-options", tags=["us-options"])


@router.get("/universes")
def universes():
    from engine.us_equity_option_service import list_universes

    return {"universes": list_universes()}


@router.get("/underlyings")
def underlyings(
    universe: str = Query("ndx30", description="ndx30 | us_index | spdr11"),
):
    from engine.us_equity_option_service import list_underlyings

    try:
        rows = list_underlyings(universe)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(503, f"OPRA files unavailable: {e}") from e
    return {"universe": universe, "n": len(rows), "underlyings": rows}


@router.get("/dates")
def dates(
    underlying: str = Query(..., description="AAPL / AAPL.O / SPX / .SPX"),
    universe: Optional[str] = Query(None),
):
    from engine.us_equity_option_service import list_dates

    try:
        ds = list_dates(underlying, universe=universe)
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(503, f"OPRA files unavailable: {e}") from e
    return {
        "underlying": underlying,
        "n": len(ds),
        "dates": ds,
        "start": ds[0] if ds else None,
        "end": ds[-1] if ds else None,
    }


@router.get("/chain")
def chain(
    underlying: str = Query(...),
    date: str = Query(..., description="YYYYMMDD or YYYY-MM-DD"),
    universe: Optional[str] = Query(None),
    limit: int = Query(5000, ge=100, le=20000),
):
    from engine.us_equity_option_service import load_chain

    try:
        return load_chain(underlying, date, universe=universe, limit=limit)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
