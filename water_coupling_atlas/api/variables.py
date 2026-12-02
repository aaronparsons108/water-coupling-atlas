"""Variables: ready-made presets, and how a set of codes will be put on one unit."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..data.units import plan_units
from ..data.variables import presets
from ..usgs.catalog import get_catalog

router = APIRouter(prefix="/api/variables", tags=["variables"])


@router.get("/presets")
def variable_presets() -> dict:
    """Ready-made variables (nitrate + nitrite, streamflow, dissolved oxygen, ...), each with
    its codes, the unit it will be in, and how many sites have daily data for each code."""
    catalog = get_catalog()
    out = []
    for key, p in presets().items():
        plan = plan_units(p["codes"], catalog)
        out.append(
            {
                "key": key,
                "label": p["label"],
                "description": p.get("description", ""),
                "codes": [
                    {
                        "code": c,
                        "name": catalog.get(c).name if catalog.get(c) else "",
                        "daily_sites": catalog.get(c).daily_sites if catalog.get(c) else 0,
                    }
                    for c in p["codes"]
                ],
                "unit": plan.target,
                "valid_range": p.get("valid_range"),
                "valid_range_source": p.get("valid_range_source"),
            }
        )
    return {"presets": out}


@router.get("/units")
def unit_plan(
    codes: str = Query(..., description="Comma-separated parameter codes, e.g. `99133,91061`."),
) -> dict:
    """The unit these codes will share and how each is converted, before anything is
    downloaded ("lb/day codes will be converted to mg/L as N using streamflow")."""
    wanted = [c.strip().zfill(5) for c in codes.split(",") if c.strip()]
    bad = [c for c in wanted if not c.isdigit() or len(c) != 5]
    if not wanted or bad:
        raise HTTPException(422, f"Give parameter codes like 00060,99133 (got {codes!r}).")
    return plan_units(list(dict.fromkeys(wanted)), get_catalog()).to_dict()
