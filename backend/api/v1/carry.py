"""Carry research API — listed futures implied / realised roll yield."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

router = APIRouter(tags=["carry"])


def _bool_q(v: Optional[str | bool]) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    return str(v).strip().lower() in ("1", "true", "yes", "y")


@router.get("/universe")
def carry_universe():
    from engine.carry_service import universe_payload

    return universe_payload()


@router.get("/curve")
def carry_curve(
    assets: str = Query(..., description="Comma-separated instrument ids, e.g. IF,AU,GC"),
    as_of_date: str = Query(..., description="YYYY-MM-DD"),
    carry_mode: str = Query("vs_anchor", pattern="^(vs_anchor|consecutive)$"),
    anchor: str = Query("F1"),
    axis_mode: str = Query("expiry", pattern="^(expiry|rank|tenor)$"),
    momentum_lookback: int = Query(63, ge=1, le=504),
    horizon: str = Query("1M"),
    unit: str = Query("ann", pattern="^(ann|basis)$"),
    spread_sign: str = Query(
        "realised_minus_implied",
        pattern="^(realised_minus_implied|implied_minus_realised)$",
    ),
    deseasonalize: bool = Query(False),
):
    from engine.carry_service import build_curve, build_multi_curve

    ids = [a.strip().upper() for a in assets.split(",") if a.strip()]
    if not ids:
        raise HTTPException(400, "assets required")
    kwargs = dict(
        carry_mode=carry_mode,
        anchor=anchor,
        axis_mode=axis_mode,
        momentum_lookback=momentum_lookback,
        horizon=horizon,
        unit=unit,
        spread_sign=spread_sign,
        deseasonalize=_bool_q(deseasonalize),
    )
    if len(ids) == 1:
        try:
            return build_curve(ids[0], as_of_date, **kwargs)
        except KeyError:
            raise HTTPException(404, f"Unknown asset {ids[0]}")
        except FileNotFoundError as e:
            return {
                "asset": ids[0],
                "as_of_date": as_of_date,
                "status": "pending",
                "reason": str(e),
                "points": [],
                **kwargs,
            }
    return build_multi_curve(ids, as_of_date, **kwargs)


@router.get("/panel")
def carry_panel(
    asset: str = Query(...),
    start_date: str = Query(...),
    end_date: str = Query(...),
    carry_mode: str = Query("vs_anchor", pattern="^(vs_anchor|consecutive)$"),
    anchor: str = Query("F1"),
    horizon: str = Query("1M"),
    unit: str = Query("ann", pattern="^(ann|basis)$"),
    spread_sign: str = Query(
        "realised_minus_implied",
        pattern="^(realised_minus_implied|implied_minus_realised)$",
    ),
    tenor_focus: str = Query("F2"),
    momentum_lookback: int = Query(63, ge=1, le=504),
    deseasonalize: bool = Query(False),
):
    from engine.carry_service import build_panel

    try:
        return build_panel(
            asset.strip().upper(),
            start_date,
            end_date,
            carry_mode=carry_mode,
            anchor=anchor,
            horizon=horizon,
            unit=unit,
            spread_sign=spread_sign,
            tenor_focus=tenor_focus,
            momentum_lookback=momentum_lookback,
            deseasonalize=_bool_q(deseasonalize),
        )
    except KeyError:
        raise HTTPException(404, f"Unknown asset {asset}")
    except FileNotFoundError as e:
        return {
            "asset": asset.strip().upper(),
            "status": "pending",
            "reason": str(e),
            "implied_panel": [],
            "realised_panel": [],
            "spread_panel": [],
            "spread_series": [],
            "kpis": {},
        }
