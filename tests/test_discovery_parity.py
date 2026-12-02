"""Discovery reproduces the published nitrate study's site list, offline.

Fixture: USGS's own daily series metadata as of 2026-12-02 for every site with a nitrate
series (six codes), plus the streamflow series at those sites. Locations come from the
bundled snapshot. The live check behind these numbers is in the project vault
("Discovery Parity").
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from water_coupling_atlas.usgs.discovery import Area, discover, published_study_query
from water_coupling_atlas.usgs.locations import BUNDLED, COLUMNS, LocationStore

FIXTURES = Path(__file__).parent / "fixtures" / "discovery"

# Published sites the API can no longer return, each checked by hand on 2026-12-02:
STUDY_ONLY = {
    "6800500",  # no nitrate series at all any more
    "6805500",  # no nitrate series at all any more
    "3612600",  # nitrate series replaced by one starting August 2026
    "4183105",  # nitrate series listed without dates; they return no data
    "5341752",  # same
    "6466500",  # same
}
# Sites with data in the window that the April 2026 legacy pull did not list.
NEW = {"15319015", "2310743", "3216070", "407991001", "4191500", "4212895", "6892350", "12473503"}


class FrozenSeries:
    """Stands in for SeriesCatalog with a fixed table (no USGS)."""

    def __init__(self, table: pd.DataFrame):
        self.table = table

    def for_codes(self, codes, *, refresh=False):
        codes = list(codes)
        table = self.table[self.table["code"].isin(codes)]
        info = {
            c: {
                "fetched_at": "2026-12-02T04:10:00+00:00",
                "series": int((table["code"] == c).sum()),
                "stale": False,
            }
            for c in codes
        }
        return table, info


@pytest.fixture(scope="module")
def series():
    return FrozenSeries(pd.read_parquet(FIXTURES / "study_series.parquet"))


@pytest.fixture(scope="module")
def locations():
    return LocationStore(None, None)  # the bundled snapshot only


@pytest.fixture(scope="module")
def published():
    return pd.read_csv(FIXTURES / "published_sites.csv", comment="#", dtype=str)


def key(site_id: str) -> str:
    """Join key: the research files dropped leading zeros (USGS-01408500 -> 1408500)."""
    return site_id.split("-", 1)[-1].lstrip("0")


def test_the_study_rule_reproduces_the_published_sites(series, locations, published):
    r = discover(published_study_query(), series, locations)
    found = {key(s) for s in r.sites["site_id"]}
    published_sites = set(published["site_no"])
    assert r.count == 171
    assert len(found & published_sites) == 163
    assert published_sites - found == STUDY_ONLY
    assert found - published_sites == NEW


def test_v2_defaults_add_dc_and_surface_sites_the_study_rule_dropped(series, locations):
    study = discover(published_study_query(), series, locations)
    q = replace(
        published_study_query(), primary_only=True, area=Area(), study_site_number_rule=False
    )
    r = discover(q, series, locations)
    assert r.count == 175
    added = r.sites[~r.sites["site_id"].isin(study.sites["site_id"])]
    assert set(added["site_id"]) == {
        "USGS-01648010",  # Rock Creek, Washington DC: the study queried 48 states, not DC
        "USGS-295308085143700",  # Intracoastal Waterway canals near Port St. Joe, FL,
        "USGS-295323085151700",  # dropped by the study's 15-digit "well" rule
        "USGS-411955088280601",  # gravel-pit outlet near Morris, IL: same
    }
    assert "well" not in set(added["group"])
    assert set(study.sites["site_id"]) <= set(r.sites["site_id"])  # primary-only drops none


def test_huc2_from_the_api_matches_the_research_spatial_join(series, locations, published):
    r = discover(published_study_query(), series, locations)
    ours = r.sites.assign(key=r.sites["site_id"].map(key)).set_index("key")["huc2"]
    theirs = published.set_index("site_no")["huc2"]
    shared = ours.index.intersection(theirs.index)
    differ = [k for k in shared if ours[k] != theirs[k]]
    assert len(shared) == 163
    # Grand Calumet River at Hammond, IN sits on the Great Lakes / Mississippi divide:
    # USGS codes it 07120003, the research's polygon join put it in 04.
    assert differ == ["5536356"]


def test_the_bundled_snapshot_is_complete_and_sane():
    table = pd.read_parquet(BUNDLED)
    manifest = json.loads(BUNDLED.with_suffix(".json").read_text(encoding="utf-8"))
    assert list(table.columns) == COLUMNS
    assert len(table) == manifest["sites"] > 40_000
    assert table["site_id"].is_unique
    store = LocationStore(None, None)
    iowa = store.lookup(["USGS-05465500"]).iloc[0]  # Iowa River at Wapello
    assert (iowa["state"], iowa["huc2"], iowa["group"]) == ("IA", "07", "stream")
    assert iowa["lon"] == pytest.approx(-91.18, abs=0.01)
    assert iowa["lat"] == pytest.approx(41.18, abs=0.01)
