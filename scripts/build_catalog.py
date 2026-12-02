"""Rebuild the bundled USGS reference data from the Water Data API.

    python scripts/build_catalog.py               # both files below
    python scripts/build_catalog.py --codes       # just the parameter codes
    python scripts/build_catalog.py --locations   # just the locations

``water_coupling_atlas/resources/parameter_codes.parquet``: every USGS parameter code with
its name, unit and group, plus how many monitoring locations have *daily* series for it.
The app analyses daily values, so that count drives search ranking and tells the user up
front whether a code is worth choosing. About 4 requests.

``water_coupling_atlas/resources/locations.parquet``: name, coordinates, state, HUC, site
type and drainage area of every monitoring location with daily data (~43,000). Discovery
uses it to filter by area and site type and to draw the map without asking USGS. About
130 requests (~375 sites each), under a minute with an API key.

Both change slowly; refresh them now and then. Sites added later are fetched on demand.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from water_coupling_atlas.settings import settings  # noqa: E402  (also reads .env)
from water_coupling_atlas.usgs.client import PageFull, WaterDataClient  # noqa: E402
from water_coupling_atlas.usgs.locations import fetch_locations, normalize  # noqa: E402

RESOURCES = ROOT / "water_coupling_atlas" / "resources"
CODES_OUT = RESOURCES / "parameter_codes.parquet"
LOCATIONS_OUT = RESOURCES / "locations.parquet"
CODE_FIELDS = "id,parameter_name,unit_of_measure,parameter_group_code,parameter_description"
SOURCE = "https://api.waterdata.usgs.gov/ogcapi/v1"
# A daily series counts as "active" if it has data within this many days of the build.
ACTIVE_WINDOW_DAYS = 730
# Progress is saved here every RESUME_CHUNK sites, so a rerun after a rate-limit stop
# picks up where it left off instead of spending the requests again.
BUILD_DIR = ROOT / "data" / "build"
PARTIAL = BUILD_DIR / "locations.partial.parquet"
ASKED = BUILD_DIR / "locations.asked.json"
SERIES_CACHE = BUILD_DIR / "daily_series.parquet"
RESUME_CHUNK = 5_000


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


def fetch_daily_series(client: WaterDataClient) -> pd.DataFrame:
    """Every daily series in the US: site, parameter code and end date (cursor paging).

    Kept in data/build/ for a day, so resuming a stopped build doesn't list them again.
    """
    if SERIES_CACHE.exists():
        age = datetime.now(UTC).timestamp() - SERIES_CACHE.stat().st_mtime
        if age < 86_400:
            series = pd.read_parquet(SERIES_CACHE)
            print(f"  {len(series):,} daily series (saved list from this build)")
            return series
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
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    series[["monitoring_location_id", "parameter_code", "end"]].to_parquet(SERIES_CACHE)
    return series


def daily_counts(series: pd.DataFrame, built: datetime) -> pd.DataFrame:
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


def write_manifest(path: Path, built: datetime, **fields) -> None:
    body = {"built_at": built.isoformat(timespec="seconds"), "source": SOURCE, **fields}
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def build_codes(client: WaterDataClient, series: pd.DataFrame, built: datetime) -> None:
    print("Fetching parameter codes ...")
    codes = fetch_codes(client)
    print(f"  {len(codes):,} codes")
    catalog = codes.merge(daily_counts(series, built), on="code", how="left")
    for col in ("daily_sites", "daily_sites_active"):
        catalog[col] = catalog[col].fillna(0).astype("int64")
    for col in ("name", "unit", "group", "description"):
        catalog[col] = catalog[col].fillna("").astype(str).str.strip()
    catalog = catalog.sort_values("code").reset_index(drop=True)
    catalog.to_parquet(CODES_OUT, index=False, compression="zstd", compression_level=19)
    write_manifest(
        CODES_OUT.with_suffix(".json"),
        built,
        collections=["parameter-codes", "time-series-metadata"],
        codes=int(len(catalog)),
        codes_with_daily_data=int((catalog["daily_sites"] > 0).sum()),
        active_window_days=ACTIVE_WINDOW_DAYS,
    )
    print(
        f"Wrote {CODES_OUT.relative_to(ROOT)} ({CODES_OUT.stat().st_size / 1024:.0f} KB): "
        f"{len(catalog):,} codes, {(catalog['daily_sites'] > 0).sum():,} with daily data"
    )


def build_locations(client: WaterDataClient, series: pd.DataFrame, built: datetime) -> None:
    """Fetch in chunks, saving after each, so a rate-limit stop resumes where it left off."""
    site_ids = sorted(series["monitoring_location_id"].dropna().unique())
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    done = pd.read_parquet(PARTIAL) if PARTIAL.exists() else normalize(pd.DataFrame())
    asked = set(json.loads(ASKED.read_text(encoding="utf-8"))) if ASKED.exists() else set()
    todo = [s for s in site_ids if s not in asked]
    print(f"Fetching locations for {len(todo):,} of {len(site_ids):,} sites ...")
    before = client.stats.requests
    for i in range(0, len(todo), RESUME_CHUNK):
        chunk = todo[i : i + RESUME_CHUNK]
        done = pd.concat([done, fetch_locations(client, chunk)], ignore_index=True)
        asked.update(chunk)
        done.to_parquet(PARTIAL, index=False)
        ASKED.write_text(json.dumps(sorted(asked)), encoding="utf-8")
        print(f"  {min(i + RESUME_CHUNK, len(todo)):,} / {len(todo):,}", flush=True)
    locations = (
        done.drop_duplicates("site_id", keep="last").sort_values("site_id").reset_index(drop=True)
    )
    locations.to_parquet(LOCATIONS_OUT, index=False, compression="zstd", compression_level=19)
    for path in (PARTIAL, ASKED, SERIES_CACHE):
        path.unlink(missing_ok=True)
    missing = len(site_ids) - len(locations)
    write_manifest(
        LOCATIONS_OUT.with_suffix(".json"),
        built,
        collections=["time-series-metadata", "monitoring-locations"],
        sites=int(len(locations)),
        sites_without_location=int(missing),
        requests=client.stats.requests - before,
    )
    print(
        f"Wrote {LOCATIONS_OUT.relative_to(ROOT)} "
        f"({LOCATIONS_OUT.stat().st_size / 1024:.0f} KB): {len(locations):,} sites "
        f"({missing} without a location record), {client.stats.requests - before} requests"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--codes", action="store_true", help="only the parameter codes")
    parser.add_argument("--locations", action="store_true", help="only the locations")
    args = parser.parse_args()
    both = not (args.codes or args.locations)

    built = datetime.now(UTC)
    with WaterDataClient(api_key=settings.usgs_api_key) as client:
        print("Listing every daily series ...")
        series = fetch_daily_series(client)
        if both or args.codes:
            build_codes(client, series, built)
        if both or args.locations:
            build_locations(client, series, built)
        s = client.stats
    print(f"Done: {s.requests} requests, {s.bytes / 1e6:.1f} MB, {s.seconds:.0f} s")


if __name__ == "__main__":
    main()
