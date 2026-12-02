"""Monitoring-location details: name, coordinates, state, HUC, site type, drainage area.

Discovery needs these for every site that might qualify: to apply the area and site-type
filters, to name the bottleneck within an area, and to put sites on the map. Fetching them
live would cost one request per ~400 sites, so the app bundles a snapshot of every site
that has daily data (``resources/locations.parquet``, built by ``scripts/build_catalog.py``).
Sites that appear after the snapshot are fetched on demand and kept in a local cache.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

import pandas as pd

from .client import WaterDataClient
from .regions import CONUS, HUC2_NAMES, STATES

RESOURCES = Path(__file__).resolve().parent.parent / "resources"
BUNDLED = RESOURCES / "locations.parquet"

LOCATION_FIELDS = (
    "id,monitoring_location_name,site_type_code,site_type,state_code,county_name,"
    "hydrologic_unit_code,drainage_area,contributing_drainage_area,altitude"
)
COLUMNS = [
    "site_id",
    "name",
    "site_type_code",
    "site_type",
    "state_code",
    "county",
    "huc",
    "drainage_area",
    "contributing_drainage_area",
    "altitude",
    "lon",
    "lat",
]
_NUMERIC = ["drainage_area", "contributing_drainage_area", "altitude", "lon", "lat"]

# Site types grouped into a handful of plain-language choices for the filter buttons.
SITE_GROUPS: dict[str, str] = {
    "stream": "Streams and rivers",
    "lake": "Lakes and reservoirs",
    "estuary": "Estuaries and coast",
    "spring": "Springs",
    "well": "Wells and groundwater",
    "other": "Other",
}
_GROUP_BY_PREFIX = {
    "ST": "stream",  # stream, canal, ditch, tidal stream
    "LK": "lake",
    "ES": "estuary",
    "OC": "estuary",  # ocean, coastal
    "SP": "spring",
    "GW": "well",  # every kind of well
    "SB": "well",  # subsurface: unsaturated zone, caves, tunnels
}


def site_group(site_type_code: str | None) -> str:
    """``ST-TS`` (tidal stream) -> ``stream``; unknown or rare types -> ``other``."""
    prefix = str(site_type_code or "").upper().split("-")[0]
    return _GROUP_BY_PREFIX.get(prefix, "other")


def site_number(site_id: str) -> str:
    """``USGS-05465500`` -> ``05465500`` (leading zeros kept: they are part of the id)."""
    return str(site_id).split("-", 1)[-1]


def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """monitoring-locations CSV rows (with geometry) -> the snapshot's columns.

    An empty input gives an empty table with the same columns and types."""
    get = lambda col: raw[col] if col in raw.columns else pd.Series(pd.NA, index=raw.index)  # noqa: E731
    df = pd.DataFrame(
        {
            "site_id": get("id").astype("object"),
            "name": get("monitoring_location_name"),
            "site_type_code": get("site_type_code"),
            "site_type": get("site_type"),
            "state_code": get("state_code").astype("string").str.zfill(2),
            "county": get("county_name"),
            "huc": get("hydrologic_unit_code"),
            "drainage_area": get("drainage_area"),
            "contributing_drainage_area": get("contributing_drainage_area"),
            "altitude": get("altitude"),
            "lon": get("x"),
            "lat": get("y"),
        }
    )
    for col in _NUMERIC:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    for col in ("name", "site_type_code", "site_type", "state_code", "county", "huc"):
        df[col] = df[col].astype("object").where(df[col].notna(), None)
    return df.drop_duplicates("site_id", keep="last").reset_index(drop=True)


def with_derived(df: pd.DataFrame) -> pd.DataFrame:
    """Add the columns the filters use: postal state, HUC-2, site group, in CONUS."""
    out = df.copy()
    out["state"] = out["state_code"].map(lambda c: STATES.get(c, (None, None))[0])
    huc = out["huc"].astype("string")
    out["huc2"] = huc.str[:2].where(huc.str.len() >= 2).astype("object")
    out.loc[~out["huc2"].isin(list(HUC2_NAMES)), "huc2"] = None
    out["group"] = out["site_type_code"].map(site_group)
    out["conus"] = out["state"].isin(CONUS)
    return out


def fetch_locations(client: WaterDataClient, site_ids: Iterable[str]) -> pd.DataFrame:
    """Location details for ``site_ids`` from the live API, ~400 sites per request."""
    raw = client.items_csv_by_ids(
        "monitoring-locations", site_ids, {"properties": LOCATION_FIELDS}, geometry=True
    )
    return normalize(raw)


@lru_cache(maxsize=4)
def _read_bundled(path: Path) -> pd.DataFrame:
    if not path.exists():
        return normalize(pd.DataFrame())
    return pd.read_parquet(path)


def bundled_info(path: Path = BUNDLED) -> dict:
    manifest = path.with_suffix(".json")
    if manifest.exists():
        return json.loads(manifest.read_text(encoding="utf-8"))
    return {}


class LocationStore:
    """Location details by site id: bundled snapshot, then local cache, then live API."""

    def __init__(
        self,
        client: WaterDataClient | None,
        cache_path: Path | None,
        *,
        bundled_path: Path | None = BUNDLED,
    ):
        self._client = client
        self._cache_path = cache_path
        self._bundled_path = bundled_path
        self._lock = threading.Lock()
        self._table: pd.DataFrame | None = None
        self._not_found: set[str] = set()

    def _load(self) -> pd.DataFrame:
        if self._table is None:
            frames = []
            if self._bundled_path is not None:
                frames.append(_read_bundled(self._bundled_path))
            if self._cache_path is not None and self._cache_path.exists():
                frames.append(pd.read_parquet(self._cache_path))
            frames = [f for f in frames if not f.empty]
            base = (
                pd.concat(frames, ignore_index=True).drop_duplicates("site_id", keep="last")
                if frames
                else normalize(pd.DataFrame())
            )
            self._table = with_derived(base).set_index("site_id", drop=False)
        return self._table

    def __len__(self) -> int:
        with self._lock:
            return len(self._load())

    def lookup(self, site_ids: Iterable[str], *, fetch_missing: bool = True) -> pd.DataFrame:
        """Rows for the requested sites that USGS knows, indexed by ``site_id``.

        Sites missing from the snapshot and cache are fetched (if a client is set) and
        cached; ids USGS has no location for are remembered and simply left out.
        """
        wanted = list(dict.fromkeys(site_ids))
        with self._lock:
            table = self._load()
            missing = [s for s in wanted if s not in table.index and s not in self._not_found]
            if missing and fetch_missing and self._client is not None:
                fetched = fetch_locations(self._client, missing)
                self._not_found.update(set(missing) - set(fetched["site_id"]))
                if not fetched.empty:
                    self._save(fetched)
                    new = with_derived(fetched).set_index("site_id", drop=False)
                    table = pd.concat([table.drop(new.index, errors="ignore"), new])
                    self._table = table
            present = [s for s in wanted if s in table.index]
            return table.loc[present]

    def _save(self, fetched: pd.DataFrame) -> None:
        if self._cache_path is None:
            return
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        if self._cache_path.exists():
            old = pd.read_parquet(self._cache_path)
            fetched = pd.concat([old, fetched], ignore_index=True).drop_duplicates(
                "site_id", keep="last"
            )
        fetched.to_parquet(self._cache_path, index=False)
