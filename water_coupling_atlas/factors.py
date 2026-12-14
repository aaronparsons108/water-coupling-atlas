"""Watershed factors: land use and water management upstream of each gage, from GAGES 3.

GAGES 3 (Carlisle, 2026, a USGS data release) describes every stream gage in the lower 48
with eight variables meant for judging how much people alter its flow: row crops and
cities upstream, permitted discharges, withdrawals, canals, artificial flow paths, major
dams and the change in reservoir storage. Each comes with its rank class among the stream
segments of the same ecoregion and size, and the release rates the least-disturbed gages
"reference quality". The app ships a trimmed copy (``resources/gages3.parquet``, built by
``scripts/build_gages.py``), so the Watershed view works offline for any study.

The variables describe the basin in the decade the gage's flow record ends (2001 land
cover for records that run past 2000); records that ended before 2000 have land cover and
storage change only. Read them as context, not as causes: several grow with basin size
(discharges, dams, storage change), gages on one river share most of their basin, and eight
are ranked at once. So the screens list drainage area beside them, as a reference: a factor
that only tracks basin size shows up as such.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import pandas as pd

RESOURCES = Path(__file__).resolve().parent / "resources"
TABLE = RESOURCES / "gages3.parquet"
META = RESOURCES / "gages3.json"

SOURCE = {
    "title": "GAGES 3: Environmental Setting of USGS Stream Gage Locations in the "
    "Conterminous United States",
    "authors": "Carlisle, D.M.",
    "year": 2026,
    "publisher": "U.S. Geological Survey data release",
    "doi": "10.5066/P138XCM3",
    "url": "https://doi.org/10.5066/P138XCM3",
    "license": "CC0-1.0 (public domain)",
    "citation": "Carlisle, D.M., 2026, GAGES 3: Environmental Setting of USGS Stream Gage "
    "Locations in the Conterminous United States: U.S. Geological Survey data release, "
    "https://doi.org/10.5066/P138XCM3.",
}

# Percentile classes among the stream segments of the gage's ecoregion and size class.
RANK_ORDER = ["<1%", "1-10%", "10-25%", "25-50%", "50-75%", "75-90%", "90-99%", ">99%"]

# In the order the app lists them. `definition` follows the release's metadata; where the
# release gives no unit, the label says so rather than guess.
FACTORS: list[dict] = [
    {
        "key": "pct_ag",
        "column": "HDI.Pct.Ag",
        "rank_column": "Ag.Rank",
        "label": "Row crops",
        "unit": "% of basin",
        "definition": "Share of the land upstream of the gage in row-crop agriculture.",
    },
    {
        "key": "pct_urban",
        "column": "HDI.Pct.Urban",
        "rank_column": "Urban.Rank",
        "label": "Urban land",
        "unit": "% of basin",
        "definition": "Share of the land upstream of the gage that is developed (urban).",
    },
    {
        "key": "npdes",
        "column": "HDI.NPDES",
        "rank_column": "NPDES.Rank",
        "label": "Major permitted discharges",
        "unit": "per km²",
        "definition": "Density of major NPDES-permitted point sources (wastewater plants and "
        "industry that discharge to streams), per square kilometre.",
    },
    {
        "key": "fw_with",
        "column": "HDI.FW.With",
        "rank_column": "FW.With.Rank",
        "label": "Freshwater withdrawals",
        "unit": "ML/yr per km²",
        "definition": "Fresh water withdrawn from the basin, in megalitres a year per square "
        "kilometre (1995–2000 county estimates).",
    },
    {
        "key": "canals",
        "column": "HDI.Canals",
        "rank_column": "Canals.Rank",
        "label": "Canals",
        "unit": "% of stream segments",
        "definition": "Share of the basin's mapped stream segments that are canals "
        "(National Hydrography Dataset).",
    },
    {
        "key": "art_path",
        "column": "HDI.Art.Path",
        "rank_column": "Art.Path.Rank",
        "label": "Artificial flow paths",
        "unit": "% of stream segments",
        "definition": "Share of the basin's mapped stream segments classed as artificial flow "
        "paths in the National Hydrography Dataset (lines drawn through lakes and reservoirs; "
        "the release counts canals and ditches too).",
    },
    {
        "key": "mdam",
        "column": "HDI.MDam.Dens",
        "rank_column": "MDam.Den.Rank",
        "label": "Major dams",
        "unit": "",
        "definition": "Major dams in the basin (at least 15 m high or 5,000 acre-feet of "
        "storage), as a density; the release doesn't give its unit.",
    },
    {
        "key": "delta_stg",
        "column": "HDI.Delta.Stg",
        "rank_column": "Delta.Stg.Rank",
        "label": "Change in reservoir storage",
        "unit": "",
        "definition": "Change in reservoir storage upstream over the decade; the release "
        "doesn't give its unit.",
    },
]
KEYS = [f["key"] for f in FACTORS]

# Not a disturbance variable: basin size, listed with the factors for comparison.
DRAINAGE = {
    "key": "drainage_km2",
    "label": "Drainage area",
    "unit": "km²",
    "definition": "Area of the basin upstream of the gage. Not land or water use: it's listed "
    "so you can see whether a factor's link is a big-river effect, since discharges, dams and "
    "storage change all grow with basin size.",
}


class FactorsMissing(RuntimeError):
    """The bundled table isn't there (a broken install)."""


@lru_cache(maxsize=1)
def table() -> pd.DataFrame:
    """Every gage GAGES 3 describes, one row each, indexed by site id (USGS-01408500)."""
    if not TABLE.exists():
        raise FactorsMissing(
            f"The watershed-factor table is missing ({TABLE.name}); rebuild it with "
            "scripts/build_gages.py."
        )
    return pd.read_parquet(TABLE).set_index("site_id")


@lru_cache(maxsize=1)
def provenance() -> dict:
    meta = json.loads(META.read_text(encoding="utf-8")) if META.exists() else {}
    return {**SOURCE, **meta}


def catalog() -> list[dict]:
    """The factors, for the screens: key, label, unit and definition; drainage area last."""
    keep = ("key", "label", "unit", "definition")
    return [{k: f[k] for k in keep} for f in FACTORS] + [dict(DRAINAGE)]


def for_sites(site_ids: list[str]) -> pd.DataFrame:
    """The factors for these sites, in their order; ``in_gages3`` says which GAGES 3 has.
    Sites it doesn't describe (outside the lower 48, or not stream gages) get no values."""
    t = table()
    out = t.reindex(pd.Index(site_ids, name="site_id"))
    out.insert(0, "in_gages3", out.index.isin(t.index))
    out["reference"] = out["reference"].astype("boolean").where(out["in_gages3"])
    return out.reset_index()
