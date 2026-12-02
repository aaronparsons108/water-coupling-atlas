"""A small fake USGS: series metadata and monitoring locations for discovery tests.

Each site exists to exercise one rule (see the comments). Window used by the tests:
2008-01-01 .. 2026-02-26, nitrate = 99133 + 00631, streamflow = 00060.
"""

from __future__ import annotations

import hashlib
import io
from collections import Counter

import httpx
import numpy as np
import pandas as pd
import pytest

from water_coupling_atlas.usgs.client import WaterDataClient
from water_coupling_atlas.usgs.locations import LocationStore
from water_coupling_atlas.usgs.series import SeriesCatalog

T = " 06:00:00+00:00"  # USGS writes local midnight in UTC; Central time here
FULL = ("2000-01-01" + T, "2026-11-29" + T)

# series_id, site, code, statistic, begin, end, primary
SERIES = [
    # A: Iowa stream, nitrate 2010-2020 inside a long flow record -> qualifies
    ("a-q", "USGS-01000001", "00060", "00003", *FULL, "Primary"),
    ("a-n", "USGS-01000001", "99133", "00003", "2010-01-01" + T, "2020-12-31" + T, "Primary"),
    # B: Illinois stream, nitrate 2008-2012 but flow only from 2015 -> no record overlap
    ("b-q", "USGS-01000002", "00060", "00003", "2015-01-01" + T, FULL[1], "Primary"),
    ("b-n", "USGS-01000002", "00631", "00003", "2008-01-01" + T, "2012-12-31" + T, "Primary"),
    # C: Alaska -> outside the lower 48
    ("c-q", "USGS-15000003", "00060", "00003", *FULL, "Primary"),
    ("c-n", "USGS-15000003", "99133", "00003", *FULL, "Primary"),
    # D: Florida estuary with a 15-digit site number -> dropped only by the study's rule
    ("d-q", "USGS-295308085143700", "00060", "00003", *FULL, "Primary"),
    ("d-n", "USGS-295308085143700", "99133", "00003", *FULL, "Primary"),
    # E: Ohio stream with streamflow only
    ("e-q", "USGS-01000005", "00060", "00003", *FULL, "Primary"),
    # F: Minnesota lake -> a different site group
    ("f-q", "USGS-01000006", "00060", "00003", *FULL, "Primary"),
    ("f-n", "USGS-01000006", "99133", "00003", *FULL, "Primary"),
    # G: nitrate listed without dates (holds no data) -> never qualifies, noted
    ("g-q", "USGS-01000007", "00060", "00003", *FULL, "Primary"),
    ("g-n", "USGS-01000007", "99133", "00003", "", "", "Primary"),
    # H: only a non-primary nitrate series -> qualifies only with primary_only off
    ("h-q", "USGS-01000008", "00060", "00003", *FULL, "Primary"),
    ("h-n", "USGS-01000008", "99133", "00003", "2010-01-01" + T, "2015-12-31" + T, ""),
    # I: District of Columbia -> in the lower 48 + DC, but not one of the study's 48 states
    ("i-q", "USGS-01000009", "00060", "00003", *FULL, "Primary"),
    ("i-n", "USGS-01000009", "00631", "00003", *FULL, "Primary"),
    # J: streamflow only as a daily maximum -> no daily-mean flow
    ("j-q", "USGS-01000010", "00060", "00001", *FULL, "Primary"),
    ("j-n", "USGS-01000010", "99133", "00003", *FULL, "Primary"),
    # K: nitrate that ended before the window
    ("k-q", "USGS-01000011", "00060", "00003", *FULL, "Primary"),
    ("k-n", "USGS-01000011", "99133", "00003", "1990-01-01" + T, "2000-12-31" + T, "Primary"),
]

# site, name, site type code, site type, FIPS state, HUC, drainage area, lon, lat
LOCATIONS = [
    ("USGS-01000001", "A RIVER AT X, IA", "ST", "Stream", "19", "070802090101", "100", -91.2, 41.2),
    ("USGS-01000002", "B RIVER AT Y, IL", "ST", "Stream", "17", "071200040505", "250", -88.1, 41.5),
    ("USGS-15000003", "C RIVER, AK", "ST", "Stream", "02", "190603040302", "900", -147.7, 64.8),
    ("USGS-295308085143700", "D BAY, FL", "ES", "Estuary", "12", "031300110805", "", -85.1, 29.9),
    ("USGS-01000005", "E CREEK, OH", "ST", "Stream", "39", "050600011003", "30", -82.9, 40.0),
    (
        "USGS-01000006",
        "F LAKE, MN",
        "LK",
        "Lake, Reservoir, Impoundment",
        "27",
        "07010206",
        "",
        -93.3,
        44.9,
    ),
    ("USGS-01000007", "G CREEK, IA", "ST", "Stream", "19", "070801050101", "12", -93.6, 41.6),
    ("USGS-01000008", "H RIVER, IA", "ST", "Stream", "19", "070801070201", "80", -92.0, 42.0),
    (
        "USGS-01000009",
        "I CREEK AT WASHINGTON, DC",
        "ST",
        "Stream",
        "11",
        "020700100204",
        "60",
        -77.0,
        38.9,
    ),
    ("USGS-01000010", "J RIVER, IA", "ST", "Stream", "19", "070802050101", "500", -91.5, 41.7),
    ("USGS-01000011", "K RIVER, IA", "ST", "Stream", "19", "070802060101", "70", -91.8, 41.9),
]


def _csv(rows: list[dict], columns: list[str]) -> str:
    return pd.DataFrame(rows, columns=columns).to_csv(index=False)


class FakeWaterData:
    """Serves time-series-metadata (by parameter_code) and monitoring-locations (by id)."""

    def __init__(self, series=SERIES, locations=LOCATIONS):
        self.series = series
        self.locations = locations
        self.calls: Counter[str] = Counter()
        self.requests: list[httpx.Request] = []
        self.fail_with: int | None = None  # make every call return this status
        # per collection: responses to give before normal service (e.g. one 429)
        self.script: dict[str, list[httpx.Response]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        collection = request.url.path.split("/collections/")[1].split("/")[0]
        self.calls[collection] += 1
        if self.fail_with:
            return httpx.Response(self.fail_with)
        if self.script.get(collection):
            return self.script[collection].pop(0)
        q = request.url.params
        if collection == "time-series-metadata":
            code = q["parameter_code"]
            rows = [
                {
                    "x": "",
                    "y": "",
                    "id": s[0],
                    "monitoring_location_id": s[1],
                    "parameter_code": s[2],
                    "statistic_id": s[3],
                    "computation_identifier": "Mean" if s[3] == "00003" else "Max",
                    "begin": s[4],
                    "end": s[5],
                    "primary": s[6],
                    "sublocation_identifier": "",
                    "web_description": "",
                }
                for s in self.series
                if s[2] == code
            ]
            cols = [
                "x",
                "y",
                "id",
                "monitoring_location_id",
                "parameter_code",
                "statistic_id",
                "computation_identifier",
                "begin",
                "end",
                "primary",
                "sublocation_identifier",
                "web_description",
            ]
            return httpx.Response(200, text=_csv(rows, cols))
        if collection == "monitoring-locations":
            wanted = set(q["id"].split(","))
            rows = [
                {
                    "x": loc[7],
                    "y": loc[8],
                    "id": loc[0],
                    "monitoring_location_name": loc[1],
                    "site_type_code": loc[2],
                    "site_type": loc[3],
                    "state_code": loc[4],
                    "county_name": "",
                    "hydrologic_unit_code": loc[5],
                    "drainage_area": loc[6],
                    "contributing_drainage_area": "",
                    "altitude": "",
                }
                for loc in self.locations
                if loc[0] in wanted
            ]
            cols = [
                "x",
                "y",
                "id",
                "monitoring_location_name",
                "site_type_code",
                "site_type",
                "state_code",
                "county_name",
                "hydrologic_unit_code",
                "drainage_area",
                "contributing_drainage_area",
                "altitude",
            ]
            return httpx.Response(200, text=_csv(rows, cols))
        if collection == "daily":
            return self._daily(q)
        return httpx.Response(404, json={"description": f"no fake for {collection}"})

    # -- daily values: deterministic, nitrate follows each site's flow ------------------
    @staticmethod
    def _site_flow(site: str) -> pd.Series:
        seed = int(hashlib.md5(site.encode()).hexdigest()[:8], 16)
        days = pd.date_range("2000-01-01", "2026-12-31", freq="D")
        rng = np.random.default_rng(seed)
        season = 1 + 0.5 * np.sin(2 * np.pi * days.day_of_year / 365.25)
        return pd.Series(20 * season * rng.lognormal(0, 0.5, len(days)), index=days)

    def _daily(self, q) -> httpx.Response:
        lo, hi = (pd.Timestamp(x) for x in q["time"].split("/"))
        wanted = set(q["time_series_id"].split(","))
        frames = []
        for s in self.series:
            if s[0] not in wanted or not s[4]:
                continue
            first = max(lo, pd.Timestamp(s[4][:10]))
            last = min(hi, pd.Timestamp(s[5][:10]))
            if first > last:
                continue
            flow = self._site_flow(s[1])[first:last]
            if s[2] == "00060":
                values = flow.to_numpy()
            else:
                rng = np.random.default_rng(len(flow) + int(s[2]))
                values = 0.05 * flow.to_numpy() + rng.normal(0, 0.2, len(flow))
            frames.append(
                pd.DataFrame(
                    {
                        "time_series_id": s[0],
                        "time": flow.index.strftime("%Y-%m-%d"),
                        "value": np.round(values, 4),
                        "approval_status": "Approved",
                        "qualifier": "",
                    }
                )
            )
        cols = ["time_series_id", "time", "value", "approval_status", "qualifier"]
        rows = pd.concat(frames) if frames else pd.DataFrame(columns=cols)
        rows = rows.head(int(q.get("limit", "50000")))
        return httpx.Response(200, text=rows[cols].to_csv(index=False))


@pytest.fixture
def fake_usgs() -> FakeWaterData:
    return FakeWaterData()


@pytest.fixture
def usgs_client(fake_usgs):
    with WaterDataClient(transport=httpx.MockTransport(fake_usgs), sleep=lambda s: None) as client:
        yield client


@pytest.fixture
def series_catalog(tmp_path, usgs_client) -> SeriesCatalog:
    return SeriesCatalog(usgs_client, tmp_path / "series-metadata")


@pytest.fixture
def location_store(tmp_path, usgs_client) -> LocationStore:
    # No bundled snapshot: every location comes from the fake API (and then the cache).
    return LocationStore(usgs_client, tmp_path / "locations.parquet", bundled_path=None)


def read_csv_text(text: str) -> pd.DataFrame:
    return pd.read_csv(io.StringIO(text), dtype=str)
