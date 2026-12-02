"""Rebuild the bundled parameter-code catalog from the USGS Water Data API.

    python scripts/build_catalog.py

Writes ``water_coupling_atlas/resources/parameter_codes.parquet``: every USGS parameter
code with its name, unit and group, plus how many monitoring locations have *daily*
series for it. The app analyses daily values, so that count drives search ranking and
tells the user up front whether a code is worth choosing.

About 6 requests (one for the codes, a few cursor pages of series metadata). Run it now
and then; the catalog changes slowly.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from water_coupling_atlas.usgs.client import PageFull, WaterDataClient  # noqa: E402

OUT = ROOT / "water_coupling_atlas" / "resources" / "parameter_codes.parquet"
MANIFEST = OUT.with_name("parameter_codes.json")
CODE_FIELDS = "id,parameter_name,unit_of_measure,parameter_group_code,parameter_description"
# A daily series counts as "active" if it has data within this many days of the build.
ACTIVE_WINDOW_DAYS = 730


def fetch_codes(client: WaterDataClient) -> pd.DataFrame:
    try:
        df = client.items_csv("parameter-codes", {"properties": CODE_FIELDS})
    except PageFull:
        df = pd.DataFrame(client.items_json("parameter-codes", {"properties": CODE_FIELDS}))
    return df.rename(
        columns={
            "id": "code",
            "parameter_name": "name",
            "unit_of_measure": "unit",
            "parameter_group_code": "group",
            "parameter_description": "description",
        }
    )


def fetch_daily_counts(client: WaterDataClient, built: datetime) -> pd.DataFrame:
    items = client.items_json(
        "time-series-metadata",
        {
            "computation_period_identifier": "Daily",
            "properties": "monitoring_location_id,parameter_code,end",
        },
    )
    series = pd.DataFrame(items)
    print(f"  {len(series):,} daily series at {series['monitoring_location_id'].nunique():,} sites")
    series["end"] = pd.to_datetime(series["end"].str[:10], errors="coerce")
    cutoff = pd.Timestamp((built - timedelta(days=ACTIVE_WINDOW_DAYS)).date())
    active = series[series["end"] >= cutoff]
    counts = pd.DataFrame(
        {
            "daily_sites": series.groupby("parameter_code")["monitoring_location_id"].nunique(),
            "daily_sites_active": active.groupby("parameter_code")[
                "monitoring_location_id"
            ].nunique(),
        }
    )
    counts.index.name = "code"
    return counts.fillna(0).astype("int64").reset_index()


def main() -> None:
    built = datetime.now(UTC)
    with WaterDataClient(api_key=os.environ.get("USGS_API_KEY") or None) as client:
        print("Fetching parameter codes ...")
        codes = fetch_codes(client)
        print(f"  {len(codes):,} codes")
        print("Counting daily series per code ...")
        counts = fetch_daily_counts(client, built)
        stats = client.stats

    catalog = codes.merge(counts, on="code", how="left")
    for col in ("daily_sites", "daily_sites_active"):
        catalog[col] = catalog[col].fillna(0).astype("int64")
    for col in ("name", "unit", "group", "description"):
        catalog[col] = catalog[col].fillna("").astype(str).str.strip()
    catalog = catalog.sort_values("code").reset_index(drop=True)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    catalog.to_parquet(OUT, index=False, compression="zstd")
    MANIFEST.write_text(
        json.dumps(
            {
                "built_at": built.isoformat(timespec="seconds"),
                "source": "https://api.waterdata.usgs.gov/ogcapi/v1 "
                "(collections parameter-codes, time-series-metadata)",
                "codes": int(len(catalog)),
                "codes_with_daily_data": int((catalog["daily_sites"] > 0).sum()),
                "active_window_days": ACTIVE_WINDOW_DAYS,
                "requests": stats.requests,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        f"Wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1024:.0f} KB): "
        f"{len(catalog):,} codes, "
        f"{(catalog['daily_sites'] > 0).sum():,} with daily data; {stats.requests} requests, "
        f"{stats.bytes / 1e6:.1f} MB"
    )


if __name__ == "__main__":
    main()
