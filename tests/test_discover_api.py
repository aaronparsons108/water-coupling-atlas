"""/api/discover, end to end against the fake USGS in conftest.py."""

from __future__ import annotations

import typing

import httpx
import pytest
from fastapi.testclient import TestClient

from water_coupling_atlas.api.discover import SiteGroup
from water_coupling_atlas.app import create_app
from water_coupling_atlas.settings import Settings
from water_coupling_atlas.usgs.client import WaterDataClient
from water_coupling_atlas.usgs.locations import SITE_GROUPS
from water_coupling_atlas.usgs.regions import CONUS, STUDY_STATES

BODY = {
    "variables": [
        {"key": "nitrate", "label": "Nitrate + nitrite", "codes": ["99133", "631"]},
        {"key": "streamflow", "label": "Streamflow", "codes": ["00060"]},
    ],
    "start": "2008-01-01",
    "end": "2026-02-26",
}


@pytest.fixture
def api(tmp_path, fake_usgs):
    client = WaterDataClient(transport=httpx.MockTransport(fake_usgs), sleep=lambda s: None)
    app = create_app(Settings(data_dir=tmp_path, usgs_api_key=None), usgs_client=client)
    app.state.locations._bundled_path = None  # locations come from the fake API instead
    with TestClient(app) as tc:
        yield tc


def test_discover_returns_sites_column_by_column(api):
    r = api.post("/api/discover", json=BODY)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 5
    sites = body["sites"]
    assert len(sites["site_id"]) == len(sites["lat"]) == 5
    i = sites["site_id"].index("USGS-01000001")
    assert sites["state"][i] == "IA"
    assert sites["overlap_first"][i] == "2010-01-01"
    assert sites["variables"]["nitrate"]["codes"][i] == "99133"
    assert sites["drainage_area"][sites["site_id"].index("USGS-295308085143700")] is None
    assert body["bottleneck"] == "nitrate"
    assert body["facets"]["huc2"]["07"] == 3
    assert body["usgs_requests"] == 4  # 3 series lists + 1 location batch


def test_codes_are_zero_filled_and_repeat_calls_are_free(api):
    first = api.post("/api/discover", json=BODY).json()
    assert first["variables"][0]["codes"] == ["99133", "00631"]
    again = api.post("/api/discover", json={**BODY, "area": {"huc2": ["7"]}}).json()
    assert again["count"] == 3
    assert again["usgs_requests"] == 0


def test_counts_only(api):
    body = api.post("/api/discover", json={**BODY, "include_sites": False}).json()
    assert body["count"] == 5 and "sites" not in body


@pytest.mark.parametrize(
    "change, message",
    [
        ({"start": "2020-01-01", "end": "2010-01-01"}, "start must be on or before end"),
        ({"variables": [{"key": "x", "label": "X", "codes": ["abc"]}]}, "not a USGS parameter"),
        (
            {
                "variables": [
                    {"key": "a", "label": "A", "codes": ["00060"]},
                    {"key": "b", "label": "B", "codes": ["60"]},
                ]
            },
            "code 00060 is in both",
        ),
        ({"area": {"states": ["ZZ"]}}, "unknown state"),
        ({"area": {"huc2": ["99"]}}, "unknown HUC-2"),
        ({"site_groups": ["volcano"]}, "site_groups"),
        ({"variables": []}, "variables"),
    ],
)
def test_bad_requests_are_explained(api, change, message):
    r = api.post("/api/discover", json={**BODY, **change})
    assert r.status_code == 422
    assert message in r.text


def test_rate_limit_becomes_a_429_with_a_plain_message(api, fake_usgs):
    fake_usgs.fail_with = 429
    r = api.post("/api/discover", json=BODY)
    assert r.status_code == 429
    assert "hourly request limit" in r.json()["detail"]
    assert int(r.headers["retry-after"]) > 0


def test_usgs_down_becomes_a_503(api, fake_usgs):
    fake_usgs.fail_with = 503
    r = api.post("/api/discover", json=BODY)
    assert r.status_code == 503
    assert "HTTP 503" in r.json()["detail"]


def test_options_and_published_study(api):
    opts = api.get("/api/discover/options").json()
    assert {g["key"] for g in opts["site_groups"]} == set(SITE_GROUPS)
    assert {s["key"] for s in opts["states"] if s["conus"]} == set(CONUS)
    assert opts["huc2"][6] == {"key": "07", "label": "Upper Mississippi"}

    study = api.get("/api/discover/published-study").json()
    assert study["variables"][0]["codes"] == ["99133", "00631", "00630", "91049", "91061", "83554"]
    assert study["start"] == "2008-01-01" and study["end"] == "2026-02-26"
    assert len(study["area"]["states"]) == 48
    # The ready-made request is accepted as is.
    assert api.post("/api/discover", json=study).status_code == 200


def test_site_group_choices_match_the_grouping():
    assert set(typing.get_args(SiteGroup)) == set(SITE_GROUPS)


def test_regions():
    assert len(CONUS) == 49  # 48 states + DC
    assert len(STUDY_STATES) == 48 and "DC" not in STUDY_STATES and "AK" not in STUDY_STATES
