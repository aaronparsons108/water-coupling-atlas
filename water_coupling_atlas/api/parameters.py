"""Parameter-code search: what the variable picker calls as the user types."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..usgs.catalog import get_catalog

router = APIRouter(prefix="/api/parameters", tags=["parameters"])


@router.get("")
def search_parameters(
    q: str = Query(
        "", description="Code (`00060`), name (`dissolved oxygen`) or plain term (`streamflow`)."
    ),
    limit: int = Query(20, ge=1, le=100),
    daily_only: bool = Query(
        True,
        description="Only codes that some site records as daily values (what the app analyses).",
    ),
) -> dict:
    """Search USGS parameter codes. An empty query returns the codes with the most daily data."""
    catalog = get_catalog()
    hits = catalog.search(q, limit=limit, daily_only=daily_only)
    return {
        "query": q,
        "results": [h.to_dict() for h in hits],
        "catalog": {"codes": len(catalog), "built_at": catalog.built_at},
    }


@router.get("/{code}")
def get_parameter(code: str) -> dict:
    """One parameter code with its unit, group and how many sites have daily data for it."""
    p = get_catalog().get(code)
    if p is None:
        raise HTTPException(status_code=404, detail=f"No USGS parameter code {code!r}.")
    return p.to_dict()
