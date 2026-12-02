"""Parameter-code search, against the bundled catalog and a tiny hand-built one."""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from water_coupling_atlas.app import create_app
from water_coupling_atlas.usgs.catalog import ParameterCatalog, get_catalog


def codes(hits):
    return [h.parameter.code for h in hits]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


# -- the bundled snapshot -------------------------------------------------------------
def test_snapshot_is_complete(catalog):
    assert len(catalog) > 15_000
    assert catalog.built_at
    for code in ("00060", "00010", "00300", "99133", "00631", "91061", "83554"):
        assert catalog.get(code).daily_sites > 0, code


@pytest.mark.parametrize(
    "query, first",
    [
        ("streamflow", "00060"),
        ("discharge", "00060"),
        ("flow", "00060"),
        ("water temperature", "00010"),
        ("dissolved oxygen", "00300"),
        ("DO", "00300"),
        ("conductivity", "00095"),
        ("pH", "00400"),
        ("turbidity", "63680"),
        ("groundwater", "72019"),
        ("precipitation", "00045"),
        ("00631", "00631"),
        ("631", "00631"),
    ],
)
def test_plain_language_finds_the_right_code_first(catalog, query, first):
    assert codes(catalog.search(query))[0] == first


def test_nitrate_puts_the_in_situ_sensor_first_and_finds_every_study_code(catalog):
    # v1 audit D1: searching "nitrate" never showed 99133. The research's six codes:
    hits = codes(catalog.search("nitrate"))
    assert hits[0] == "99133"
    assert {"99133", "00631", "00630", "91049", "91061", "83554"} <= set(hits)


def test_short_words_do_not_match_inside_other_words(catalog):
    assert codes(catalog.search("ph")) == ["00400"]  # not "nePHelometric" or "PHosphorus"
    assert "32295" not in codes(catalog.search("do"))  # fDOM


def test_codes_without_daily_data_are_hidden_by_default(catalog):
    for h in catalog.search("nitrate", limit=50):
        assert h.parameter.daily_sites > 0
    assert "00620" not in codes(catalog.search("nitrate", limit=50))  # lab-only code
    assert "00620" in codes(catalog.search("nitrate wu", limit=50, daily_only=False))


def test_an_exact_code_is_returned_even_without_daily_data(catalog):
    hits = catalog.search("00620")
    assert codes(hits) == ["00620"]
    assert hits[0].parameter.daily_sites == 0  # so the user can see why


def test_unknown_input_returns_nothing(catalog):
    assert catalog.search("99999") == []
    assert catalog.search("zzqx") == []


def test_empty_query_lists_the_most_measured_variables(catalog):
    hits = catalog.search("", limit=5)
    assert codes(hits)[0] == "00060"
    assert [h.parameter.daily_sites for h in hits] == sorted(
        (h.parameter.daily_sites for h in hits), reverse=True
    )


def test_every_synonym_points_at_real_codes_with_daily_data(catalog):
    for term in catalog.synonym_terms():
        hits = catalog.search(term, limit=100)
        assert hits, term
        for h in hits:
            if h.match == "synonym":
                assert h.parameter.daily_sites > 0, (term, h.parameter.code)


# -- ranking rules on a tiny catalog ----------------------------------------------------
def tiny():
    table = pd.DataFrame(
        [
            ("00001", "Alpha flow", "alpha flow description", "cfs", "PHY", 10, 5),
            ("00002", "Beta flow", "beta flow description", "cfs", "PHY", 500, 100),
            ("00003", "Gamma", "something about flow", "m", "PHY", 9000, 10),
            ("00004", "Delta flow", "unused", "cfs", "PHY", 0, 0),
        ],
        columns=[
            "code",
            "name",
            "description",
            "unit",
            "group",
            "daily_sites",
            "daily_sites_active",
        ],
    )
    return ParameterCatalog(table, {"river": ["00001", "00002"]})


def test_tiers_beat_site_counts_and_site_counts_break_ties():
    cat = tiny()
    # "flow" in the name (00002, 00001) outranks "flow" only in the description (00003),
    # even though 00003 has far more daily data; within the name tier, more sites first.
    assert codes(cat.search("flow")) == ["00002", "00001", "00003"]


def test_synonym_order_is_respected():
    assert codes(tiny().search("river")) == ["00001", "00002"]


def test_group_codes_are_spelled_out():
    assert tiny().get("00001").group_label == "Physical"


# -- the API ----------------------------------------------------------------------------
client = TestClient(create_app())


def test_search_endpoint():
    r = client.get("/api/parameters", params={"q": "streamflow", "limit": 3})
    assert r.status_code == 200
    body = r.json()
    assert body["results"][0]["code"] == "00060"
    assert body["results"][0]["match"] == "synonym"
    assert body["catalog"]["codes"] > 15_000
    assert len(body["results"]) == 3


def test_parameter_endpoint():
    r = client.get("/api/parameters/99133")
    assert r.status_code == 200
    assert r.json()["unit"] == "mg/l as N"
    assert client.get("/api/parameters/00000").status_code == 404
