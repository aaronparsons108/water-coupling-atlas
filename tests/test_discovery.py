"""Site discovery rules, against the fake USGS in conftest.py (no network)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from water_coupling_atlas.intervals import intersect, length, subtract, union
from water_coupling_atlas.usgs.discovery import (
    Area,
    DiscoveryQuery,
    Variable,
    discover,
    published_study_query,
)
from water_coupling_atlas.usgs.series import SeriesCatalog, local_dates

NITRATE = Variable("nitrate", "Nitrate + nitrite", ("99133", "00631"))
FLOW = Variable("streamflow", "Streamflow", ("00060",))
QUERY = DiscoveryQuery(variables=(NITRATE, FLOW), start=date(2008, 1, 1), end=date(2026, 2, 26))


def ids(result) -> set[str]:
    """Site letters, from the fake site names ("A RIVER AT X, IA" -> "A")."""
    return {name.split()[0] for name in result.sites["name"]}


def run(series_catalog, location_store, query=QUERY, **kw):
    return discover(query, series_catalog, location_store, **kw)


def test_default_rules(series_catalog, location_store):
    r = run(series_catalog, location_store)
    # Not C (Alaska), E (no nitrate), G (undated nitrate), H (non-primary nitrate),
    # J (flow only as daily max), K (nitrate ended before the window).
    assert ids(r) == {"A", "B", "D", "F", "I"}
    assert r.count == 5
    assert r.notes[0] == (
        "5 sites measure nitrate + nitrite and streamflow between 2008-01-01 and 2026-02-26."
    )


def test_published_study_rules(series_catalog, location_store):
    q = replace(published_study_query(), variables=(NITRATE, FLOW))
    r = run(series_catalog, location_store, q)
    # Non-primary series count (H in); 48 states, so no DC (I out); 15-digit numbers out (D).
    assert ids(r) == {"A", "B", "F", "H"}


def test_record_overlap_is_reported_and_can_be_required(series_catalog, location_store):
    r = run(series_catalog, location_store)
    a = r.sites.set_index("site_number").loc["01000001"]
    assert a["overlap_days"] == 11 * 365 + 3  # 2010-2020 inclusive, three leap days
    assert a["overlap_first"] == pd.Timestamp("2010-01-01")
    assert a["overlap_last"] == pd.Timestamp("2020-12-31")
    b = r.sites.set_index("site_number").loc["01000002"]
    assert b["overlap_days"] == 0  # nitrate ended 2012, flow began 2015

    r30 = run(series_catalog, location_store, replace(QUERY, min_overlap_days=30))
    assert "B" not in ids(r30)
    assert r.facets["overlap"]["0"] == 5
    assert r.facets["overlap"]["30"] == 4


def test_window_clips_the_overlap(series_catalog, location_store):
    q = replace(QUERY, start=date(2015, 1, 1), end=date(2015, 12, 31))
    r = run(series_catalog, location_store, q)
    a = r.sites.set_index("site_number").loc["01000001"]
    assert a["overlap_days"] == 365
    assert "B" not in ids(r)  # B's nitrate ended in 2012


def test_area_filters(series_catalog, location_store):
    r = run(series_catalog, location_store, replace(QUERY, area=Area(scope="all")))
    assert "C" in ids(r)
    r = run(series_catalog, location_store, replace(QUERY, area=Area(huc2=("07",))))
    assert ids(r) == {"A", "B", "F"}
    r = run(series_catalog, location_store, replace(QUERY, area=Area(states=("IA", "IL"))))
    assert ids(r) == {"A", "B"}
    r = run(series_catalog, location_store, replace(QUERY, site_groups=("stream",)))
    assert ids(r) == {"A", "B", "I"}


def test_facet_counts_ignore_their_own_filter(series_catalog, location_store):
    r = run(series_catalog, location_store, replace(QUERY, area=Area(huc2=("07",))))
    # Every region still shows what choosing it would give...
    assert r.facets["huc2"] == {"07": 3, "02": 1, "03": 1}
    # ...while the other facets follow the region filter.
    assert r.facets["group"] == {"stream": 2, "lake": 1}
    assert r.facets["scope"] == {"conus": 3, "all": 3}
    assert r.facets["state"] == {"IA": 1, "IL": 1, "MN": 1}

    r = run(series_catalog, location_store)
    assert r.facets["scope"] == {"conus": 5, "all": 6}


def test_variable_counts_name_the_bottleneck(series_catalog, location_store):
    r = run(series_catalog, location_store)
    by_key = {v.key: v for v in r.variables}
    # Nitrate in the lower 48 + DC: A B D F I J. Streamflow (daily mean): A B D E F G H I K.
    assert by_key["nitrate"].sites == 6
    assert by_key["streamflow"].sites == 9
    assert by_key["nitrate"].sites_by_code == {"99133": 4, "00631": 2}
    assert by_key["nitrate"].missing_only == 4  # E G H K have flow but no nitrate
    assert by_key["streamflow"].missing_only == 1  # J has nitrate but no daily-mean flow
    assert r.bottleneck == "nitrate"
    assert r.notes[1] == (
        "Nitrate + nitrite is the limiting variable: 6 sites have it, 9 have streamflow."
    )


def test_a_code_no_site_has_is_called_out(series_catalog, location_store):
    q = replace(QUERY, area=Area(states=("IA",)))
    r = run(series_catalog, location_store, q)
    assert "None of them has 00631." in r.notes[1]


def test_series_listed_without_dates_are_left_out_and_noted(series_catalog, location_store):
    r = run(series_catalog, location_store)
    assert "G" not in ids(r)
    assert r.undated_only == 1
    assert any("without dates" in n for n in r.notes)


def test_primary_only_can_be_turned_off(series_catalog, location_store):
    r = run(series_catalog, location_store, replace(QUERY, primary_only=False))
    assert "H" in ids(r)


def test_statistic_choice(series_catalog, location_store):
    q = replace(QUERY, statistic_id="00001", variables=(FLOW,))
    r = run(series_catalog, location_store, q)
    assert ids(r) == {"J"}
    assert r.bottleneck is None  # one variable: nothing to compare


def test_no_sites_still_explains(series_catalog, location_store):
    q = replace(QUERY, area=Area(states=("OH",)))
    r = run(series_catalog, location_store, q)
    assert r.count == 0
    assert r.notes[0].startswith("No site measures")
    assert "0 sites have it" in r.notes[1]


def test_a_code_without_any_daily_series(series_catalog, location_store):
    q = replace(QUERY, variables=(Variable("x", "Phosphorus", ("00665",)), FLOW))
    r = run(series_catalog, location_store, q)
    assert r.count == 0
    assert r.bottleneck == "x"
    assert r.notes[1].startswith("Phosphorus is the limiting variable: 0 sites have it")
    assert r.series_info["00665"]["series"] == 0
    alone = run(series_catalog, location_store, replace(q, variables=(q.variables[0],)))
    assert alone.count == 0 and alone.facets["huc2"] == {}


def test_site_table_and_per_variable_detail(series_catalog, location_store):
    r = run(series_catalog, location_store)
    a = r.sites.set_index("site_number").loc["01000001"]
    assert a["site_id"] == "USGS-01000001"
    assert a["state"] == "IA" and a["huc2"] == "07" and a["group"] == "stream"
    assert a["lon"] == pytest.approx(-91.2) and a["drainage_area"] == 100
    nitrate = r.site_variables["nitrate"].loc["USGS-01000001"]
    assert nitrate["codes"] == "99133"
    assert nitrate["first"] == pd.Timestamp("2010-01-01")
    flow = r.site_variables["streamflow"].loc["USGS-01000001"]
    assert flow["first"] == pd.Timestamp("2008-01-01")  # clipped to the window
    assert flow["last"] == pd.Timestamp("2026-02-26")


# -- caching and requests -----------------------------------------------------------------
def test_series_lists_are_fetched_once_per_code_then_cached(
    series_catalog, location_store, fake_usgs
):
    run(series_catalog, location_store)
    assert fake_usgs.calls["time-series-metadata"] == 3  # 99133, 00631, 00060
    assert fake_usgs.calls["monitoring-locations"] == 1  # every site in one request
    run(series_catalog, location_store, replace(QUERY, area=Area(scope="all")))
    assert sum(fake_usgs.calls.values()) == 4  # changing filters costs nothing
    run(series_catalog, location_store, refresh=True)
    assert fake_usgs.calls["time-series-metadata"] == 6


def test_series_cache_survives_a_restart(tmp_path, usgs_client, fake_usgs, location_store):
    SeriesCatalog(usgs_client, tmp_path / "s").for_codes(["00060"])
    fresh = SeriesCatalog(usgs_client, tmp_path / "s")
    table, info = fresh.for_codes(["00060"])
    assert fake_usgs.calls["time-series-metadata"] == 1
    assert len(table) == 11 and info["00060"]["stale"] is False


def test_a_stale_list_is_used_when_usgs_is_down(tmp_path, usgs_client, fake_usgs):
    now = {"t": datetime(2026, 12, 1, tzinfo=UTC)}
    catalog = SeriesCatalog(usgs_client, tmp_path / "s", now=lambda: now["t"])
    catalog.for_codes(["00060"])
    now["t"] += timedelta(days=2)
    fake_usgs.fail_with = 503
    table, info = catalog.for_codes(["00060"])
    assert len(table) == 11
    assert info["00060"]["stale"] is True


def test_stale_lists_are_mentioned(tmp_path, usgs_client, fake_usgs, location_store):
    now = {"t": datetime(2026, 12, 1, tzinfo=UTC)}
    catalog = SeriesCatalog(usgs_client, tmp_path / "s", now=lambda: now["t"])
    run(catalog, location_store)
    now["t"] += timedelta(days=2)
    fake_usgs.fail_with = 503
    r = run(catalog, location_store)
    assert r.count == 5
    assert r.notes[-1].startswith("USGS couldn't be reached")
    assert "2026-12-01" in r.notes[-1]


def test_locations_are_cached_and_unknown_ids_remembered(tmp_path, usgs_client, fake_usgs):
    from water_coupling_atlas.usgs.locations import LocationStore

    store = LocationStore(usgs_client, tmp_path / "loc.parquet", bundled_path=None)
    got = store.lookup(["USGS-01000001", "USGS-99999999"])
    assert list(got.index) == ["USGS-01000001"]
    store.lookup(["USGS-01000001", "USGS-99999999"])
    assert fake_usgs.calls["monitoring-locations"] == 1  # neither is asked for again

    restarted = LocationStore(usgs_client, tmp_path / "loc.parquet", bundled_path=None)
    assert restarted.lookup(["USGS-01000001"], fetch_missing=False).iloc[0]["state"] == "IA"


def test_the_bundled_snapshot_is_used_before_the_api(tmp_path, usgs_client, fake_usgs):
    from water_coupling_atlas.usgs.locations import LocationStore, fetch_locations

    snapshot = tmp_path / "bundled.parquet"
    fetch_locations(usgs_client, ["USGS-01000001"]).to_parquet(snapshot)
    calls = fake_usgs.calls["monitoring-locations"]
    store = LocationStore(usgs_client, tmp_path / "cache.parquet", bundled_path=snapshot)
    assert store.lookup(["USGS-01000001"]).iloc[0]["name"] == "A RIVER AT X, IA"
    assert fake_usgs.calls["monitoring-locations"] == calls


# -- small pieces ---------------------------------------------------------------------------
def test_labels_inside_sentences():
    from water_coupling_atlas.usgs.discovery import in_sentence

    assert in_sentence("Nitrate + nitrite") == "nitrate + nitrite"
    assert in_sentence("pH") == "pH" and in_sentence("DO") == "DO"


def test_intervals():
    assert union([(5, 9), (1, 3), (4, 4), (12, 15)]) == [(1, 9), (12, 15)]
    assert intersect([(1, 9), (12, 15)], [(3, 13)]) == [(3, 9), (12, 13)]
    assert intersect([(1, 2)], [(3, 4)]) == []
    assert subtract((1, 20), [(3, 5), (8, 8), (19, 30)]) == [(1, 2), (6, 7), (9, 18)]
    assert subtract((1, 5), []) == [(1, 5)]
    assert subtract((3, 4), [(1, 10)]) == []
    assert subtract((5, 9), [(1, 2), (12, 13)]) == [(5, 9)]
    assert length([(1, 2), (6, 7), (9, 18)]) == 14


def test_series_dates_are_local_calendar_dates():
    got = local_dates(
        pd.Series(
            [
                "2008-01-01 05:00:00+00:00",  # Eastern
                "2008-01-01 08:00:00+00:00",  # Pacific
                "2008-01-01 10:00:00+00:00",  # Hawaii
                "2007-12-31 14:00:00+00:00",  # Guam (UTC+10): midnight on Jan 1
                None,
            ]
        )
    )
    assert list(got[:4]) == [pd.Timestamp("2008-01-01")] * 4
    assert pd.isna(got[4])
