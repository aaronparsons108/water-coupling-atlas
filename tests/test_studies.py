"""Studies end to end against the fake USGS (conftest.py): define, build, read, export."""

from __future__ import annotations

import io
import time
from datetime import date

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from water_coupling_atlas.app import create_app
from water_coupling_atlas.settings import Settings
from water_coupling_atlas.studies.jobs import Builder, BuildError, Job
from water_coupling_atlas.studies.model import StudyIn
from water_coupling_atlas.studies.store import StudyNotFound, StudyStore
from water_coupling_atlas.usgs.client import WaterDataClient

STUDY = {
    "name": "Nitrate and flow, 2010-2011",
    "variables": [
        {"key": "nitrate", "label": "Nitrate + nitrite", "codes": ["99133", "00631"]},
        {"key": "streamflow", "label": "Streamflow", "codes": ["00060"]},
    ],
    "response": "nitrate",
    "start": "2010-01-01",
    "end": "2011-12-31",
}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def app(tmp_path, fake_usgs, clock):
    client = WaterDataClient(
        transport=httpx.MockTransport(fake_usgs), sleep=lambda s: None, clock=clock
    )
    app = create_app(
        Settings(data_dir=tmp_path, usgs_api_key=None, build_workers=1), usgs_client=client
    )
    app.state.locations._bundled_path = None  # locations from the fake API
    return app


@pytest.fixture
def api(app):
    with TestClient(app) as tc:
        yield tc


def wait_for(api, job_id: str, timeout: float = 120) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        job = api.get(f"/api/jobs/{job_id}").json()
        if job["state"] in ("done", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"build still {job['state']} after {timeout} s: {job}")


# -- the definition --------------------------------------------------------------------------
def test_a_study_needs_its_response_among_its_variables():
    with pytest.raises(ValidationError, match="not one of the variables"):
        StudyIn(**{**STUDY, "response": "oxygen"})
    with pytest.raises(ValidationError, match="within a year"):
        StudyIn(**{**STUDY, "lags": [400]})
    with pytest.raises(ValidationError, match="start must be on or before end"):
        StudyIn(**{**STUDY, "start": "2012-01-01"})
    s = StudyIn(**{**STUDY, "lags": [7, 1, 7]})
    assert s.lags == [0, 1, 7] and s.drivers == ["streamflow"]


def test_the_definition_hash_ignores_the_name_but_not_the_rules():
    a = StudyIn(**STUDY)
    assert a.definition_hash() == StudyIn(**{**STUDY, "name": "Renamed"}).definition_hash()
    other = StudyIn(**{**STUDY, "rules": {"censored": "drop"}})
    assert a.definition_hash() != other.definition_hash()


def test_the_store_keeps_ids_safe_and_deletes_into_the_trash(tmp_path):
    store = StudyStore(tmp_path)
    s = store.create(StudyIn(**STUDY))
    assert s.id.startswith("nitrate-and-flow-2010-2011-")
    with pytest.raises(StudyNotFound):
        store.get("../../etc")
    copy = store.duplicate(s.id)
    assert copy.name.endswith("(copy)") and copy.id != s.id
    moved = store.delete(s.id)
    assert moved.parent.name == ".trash" and (moved / "study.json").exists()
    assert [x.id for x in store.list()] == [copy.id]


# -- building through the API ---------------------------------------------------------------
def test_build_a_study_and_read_its_results(api, fake_usgs):
    created = api.post("/api/studies", json=STUDY)
    assert created.status_code == 201
    sid = created.json()["id"]
    assert created.json()["built"] is None

    plan = api.get(f"/api/studies/{sid}/plan").json()
    # In 2010-2011: A, D, F and I measure both (B's flow only starts in 2015).
    assert plan["sites"] == 4 and plan["requests"] >= 1
    assert plan["units"]["nitrate"]["target"] == "mg/L as N"

    job = api.post(f"/api/studies/{sid}/build").json()
    assert job["state"] in ("queued", "running")
    job = wait_for(api, job["id"])
    assert job["state"] == "done", job
    assert job["step"] == "save" and job["summary"]["sites"] == 4

    study = api.get(f"/api/studies/{sid}").json()
    assert study["built"]["sites"] == 4 and study["stale"] is False
    build = study["build"]
    assert build["window"] == ["2010-01-01", "2011-12-31"]
    assert build["variables"][0]["unit"] == "mg/L as N"
    assert build["usgs_requests"] >= 1 and build["results_rows"] > 0

    table = api.get(f"/api/studies/{sid}/table", params={"period": "full"}).json()
    assert sorted(table["site_number"]) == ["01000001", "01000006", "01000009", "295308085143700"]
    i = table["site_id"].index("USGS-01000001")
    assert table["days_streamflow"][i] == 730
    assert table["nmi_streamflow"][i] > 0.1  # the fake's nitrate follows its flow
    assert table["reason_streamflow"][i] is None

    summer = api.get(
        f"/api/studies/{sid}/results",
        params={"period": "summer", "metric": "nmi,mi", "driver": "streamflow"},
    )
    body = summer.json()
    assert set(body["metric"]) == {"nmi", "mi"} and len(body["value"]) == 8  # 4 sites x 2
    assert "period" not in body

    every = api.get(  # one metric in every period: what keeps map colours fixed
        f"/api/studies/{sid}/results",
        params={"period": "all", "metric": "nmi", "driver": "streamflow", "lag": 0},
    ).json()
    assert len(set(every["period"])) == 17 and len(every["value"]) == 17 * 4

    swapped = api.get(f"/api/studies/{sid}/table", params={"response": "streamflow"}).json()
    assert "nmi_nitrate" in swapped and "nmi_streamflow" not in swapped

    daily = api.get(f"/api/studies/{sid}/sites/USGS-01000001/daily").json()
    assert len(daily["date"]) == 730 and len(daily["nitrate"]) == 730

    assert table["codes_nitrate"][i] == "99133" and table["codes_streamflow"][i] == "00060"

    site = api.get(f"/api/studies/{sid}/sites/USGS-01000001").json()
    assert site["site"]["site_number"] == "01000001" and site["site"]["huc2"]
    assert set(site["results"]["period"]) >= {"full", "summer", "january"}
    assert set(site["quality"]["variable"]) == {"nitrate", "streamflow"}
    assert len(site["daily"]["date"]) == 730
    assert site["codes"] == {"variable": [], "code": [], "time": [], "value": []}  # one code
    assert api.get(f"/api/studies/{sid}/sites/USGS-09999999").status_code == 404
    bare = api.get(f"/api/studies/{sid}/sites/01000001").json()  # a bare USGS number works
    assert bare["site"]["site_id"] == "USGS-01000001"

    quality = api.get(f"/api/studies/{sid}/quality").json()
    assert set(quality["variable"]) == {"nitrate", "streamflow"}

    sites = api.get(f"/api/studies/{sid}/sites").json()
    assert "nitrate__codes" in sites and len(sites["site_id"]) == 4

    # Building again downloads nothing.
    before = sum(fake_usgs.calls.values())
    again = wait_for(api, api.post(f"/api/studies/{sid}/build").json()["id"])
    assert again["state"] == "done"
    assert fake_usgs.calls["daily"] == sum(1 for r in fake_usgs.requests if "daily" in str(r.url))
    assert sum(fake_usgs.calls.values()) == before  # series lists and daily values all cached


def test_summaries_across_sites_and_monthly_coverage(api):
    sid = api.post("/api/studies", json=STUDY).json()["id"]
    assert wait_for(api, api.post(f"/api/studies/{sid}/build").json()["id"])["state"] == "done"
    table = api.get(f"/api/studies/{sid}/table").json()

    # Across the sites, per period and ordered pair: count, median, quartiles, range.
    s = api.get(f"/api/studies/{sid}/summary", params={"metric": "nmi"}).json()
    assert s["period"][0] == "full" and set(s["metric"]) == {"nmi"}
    assert {(r, d) for r, d in zip(s["response"], s["driver"], strict=True)} == {
        ("nitrate", "streamflow"),
        ("streamflow", "nitrate"),
    }
    i = next(
        k
        for k, (p, r) in enumerate(zip(s["period"], s["response"], strict=True))
        if p == "full" and r == "nitrate"
    )
    vals = pd.Series([v for v in table["nmi_streamflow"] if v is not None])
    assert s["sites"][i] == len(vals) and s["median"][i] == pytest.approx(vals.median())
    assert s["p25"][i] == pytest.approx(vals.quantile(0.25)) and s["max"][i] == max(vals)

    region = table["huc2"][0]
    in_region = [
        v
        for v, h in zip(table["nmi_streamflow"], table["huc2"], strict=True)
        if h == region and v is not None
    ]
    r = api.get(f"/api/studies/{sid}/summary", params={"metric": "nmi", "region": region}).json()
    j = next(
        k
        for k, (p, x) in enumerate(zip(r["period"], r["response"], strict=True))
        if p == "full" and x == "nitrate"
    )
    assert r["sites"][j] == len(in_region)

    levels = api.get(f"/api/studies/{sid}/summary", params={"metric": "median"}).json()
    assert set(levels["driver"]) == {""} and set(levels["response"]) == {"nitrate", "streamflow"}
    assert api.get(f"/api/studies/{sid}/summary", params={"lag": 7}).status_code == 422

    # Days per site and month on which both variables have a value (research figure 2).
    cov = api.get(f"/api/studies/{sid}/coverage").json()
    assert cov["variables"] == ["nitrate", "streamflow"]
    assert cov["months"][0] == "2010-01" and len(cov["months"]) == 24
    assert cov["month_days"][:2] == [31, 28] and sum(cov["month_days"]) == 730
    k = cov["site_id"].index("USGS-01000001")
    t = table["site_id"].index("USGS-01000001")
    assert sum(cov["days"][k]) == table["paired_days_streamflow"][t]
    flow = api.get(f"/api/studies/{sid}/coverage", params={"variables": "streamflow"}).json()
    assert [sum(row) for row in flow["days"]] == [
        table["days_streamflow"][table["site_id"].index(x)] for x in flow["site_id"]
    ]
    assert api.get(f"/api/studies/{sid}/coverage", params={"variables": "ph"}).status_code == 422


def test_watershed_factors_join_the_study_sites(api, monkeypatch):
    from water_coupling_atlas import factors

    real = factors.table()
    fake = real.iloc[:2].copy()
    fake.index = pd.Index(["USGS-01000001", "USGS-01000006"], name="site_id")
    fake["pct_ag"] = [62.5, 3.0]
    fake["reference"] = [False, True]
    monkeypatch.setattr(factors, "table", lambda: fake)

    sid = api.post("/api/studies", json=STUDY).json()["id"]
    assert api.get(f"/api/studies/{sid}/factors").status_code == 409  # not built yet
    assert wait_for(api, api.post(f"/api/studies/{sid}/build").json()["id"])["state"] == "done"
    f = api.get(f"/api/studies/{sid}/factors").json()
    sites = api.get(f"/api/studies/{sid}/sites").json()["site_id"]
    assert f["site_id"] == sites and f["matched"] == 2
    a = sites.index("USGS-01000001")
    b = sites.index("USGS-01000006")
    assert f["pct_ag"][a] == 62.5 and f["reference"][a] is False and f["reference"][b] is True
    others = [i for i in range(len(sites)) if i not in (a, b)]
    assert all(f["pct_ag"][i] is None and f["in_gages3"][i] is False for i in others)
    assert [x["key"] for x in f["factors"]][:2] == ["pct_ag", "pct_urban"]
    assert "10.5066/P138XCM3" in f["source"]["citation"]


FIGURES = {
    "map": {
        "lon": [-91.2, -88.1, -150.0],
        "lat": [41.2, 41.5, 61.0],
        "value": [1.5, None, 3.0],
        "region": ["07", "07", "19"],
        "scale": {"lo": 1, "hi": 3, "log": True, "cmap": "plasma", "label": "Median (mg/L)"},
        "shade": ["07"],
    },
    "scatter": {
        "x": [1, 2, 3, 4],
        "y": [0.2, 0.5, None, 0.9],
        "region": ["07", "07", "05", None],
        "xlabel": "Median nitrate",
        "ylabel": "How much streamflow explains nitrate",
        "split": True,
        "one": True,
    },
    "box": {"groups": [{"key": "07", "values": [0.2, 0.5, 0.7]}], "ylabel": "MI"},
    "profile": {
        "ticks": ["Jan", "Feb"],
        "median": [0.4, 0.5],
        "p25": [0.3, None],
        "p75": [0.5, 0.6],
        "ylabel": "MI",
    },
    "pairs": {
        "rows": ["Streamflow explains nitrate"],
        "cols": ["Full", "Spr"],
        "z": [[0.5, None]],
        "text": [["0.50", ""]],
        "scale": {"lo": 0, "hi": 1, "label": "Median"},
    },
    "coverage": {
        "months": ["2010-01", "2010-02"],
        "z": [[1.0, None], [0.5, 0.25]],
        "counts": [2, 1],
        "bands": [{"label": "07", "start": 0, "stop": 1}],
        "label": "Share of the month's days",
    },
    "ranked": {
        "rows": [
            {"label": "Row crops", "rho": 0.34, "lo": 0.2, "hi": 0.47, "n": 149, "selected": True},
            {"label": "Canals", "rho": None, "n": 4},
        ],
        "xlabel": "Rank correlation",
    },
}


def test_every_view_exports_as_a_research_style_figure(api):
    sid = api.post("/api/studies", json=STUDY).json()["id"]
    spec = {"kind": "box", "title": "t", "name": "box", **FIGURES["box"]}
    assert api.post(f"/api/studies/{sid}/figure", json=spec).status_code == 409  # not built
    assert wait_for(api, api.post(f"/api/studies/{sid}/build").json()["id"])["state"] == "done"
    for kind, body in FIGURES.items():
        spec = {"kind": kind, "title": f"A {kind}", "subtitle": "Summary.", "name": kind, **body}
        png = api.post(f"/api/studies/{sid}/figure", json=spec)
        assert png.status_code == 200, (kind, png.text)
        assert png.content[:8] == b"\x89PNG\r\n\x1a\n"
        assert png.headers["content-type"] == "image/png"
        assert f'_{kind}.png"' in png.headers["content-disposition"]
        svg = api.post(f"/api/studies/{sid}/figure", params={"format": "svg"}, json=spec)
        text = svg.content.decode("utf-8")
        assert svg.headers["content-type"].startswith("image/svg+xml") and "<svg" in text
        assert f"A {kind}" in text and STUDY["name"] in text  # title and footer stay text
    hi = api.post(f"/api/studies/{sid}/figure", params={"dpi": 300}, json=spec)
    assert len(hi.content) > len(png.content)

    bad = {"kind": "scatter", "title": "t", "name": "s", **FIGURES["scatter"], "y": [1, 2]}
    assert api.post(f"/api/studies/{sid}/figure", json=bad).status_code == 422  # lengths differ
    bad = {"kind": "map", "title": "t", "name": "m", **FIGURES["map"]}
    bad["scale"] = {**bad["scale"], "cmap": "jet"}
    assert api.post(f"/api/studies/{sid}/figure", json=bad).status_code == 422  # not ours
    bad = {"kind": "pie", "title": "t", "name": "p"}
    assert api.post(f"/api/studies/{sid}/figure", json=bad).status_code == 422
    bad = {"kind": "box", "title": "t", "name": "../x", **FIGURES["box"]}
    assert api.post(f"/api/studies/{sid}/figure", json=bad).status_code == 422  # file name
    ok = {"kind": "box", "title": "t", "name": "b", **FIGURES["box"]}
    assert api.post(f"/api/studies/{sid}/figure", params={"dpi": 2000}, json=ok).status_code == 422


def test_an_unsaved_definition_can_be_estimated(api):
    plan = api.post("/api/plan", json=STUDY).json()
    assert plan["sites"] == 4 and plan["requests"] >= 1 and plan["minutes"] >= 1
    assert api.get("/api/studies").json()["studies"] == []  # nothing was saved


def test_exports_carry_their_provenance(api):
    sid = api.post("/api/studies", json=STUDY).json()["id"]
    assert wait_for(api, api.post(f"/api/studies/{sid}/build").json()["id"])["state"] == "done"
    r = api.get(f"/api/studies/{sid}/export/table.csv", params={"period": "winter"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert (
        'filename="nitrate-and-flow-2010-2011_winter_table.csv"' in r.headers["content-disposition"]
    )
    text = r.text
    assert text.startswith("# Water Coupling Atlas")
    for needle in (
        "period: Winter (Dec-Feb)",
        "variable nitrate: Nitrate + nitrite in mg/L as N",
        "rules: statistic=00003",
        "normalized MI: U(response|driver)",
        "USGS data retrieved:",
    ):
        assert needle in text, needle
    table = pd.read_csv(io.StringIO(text), comment="#", dtype={"site_number": str})
    assert len(table) == 4 and "nmi_streamflow" in table.columns
    daily = api.get(f"/api/studies/{sid}/export/daily.csv", params={"site": "USGS-01000001"})
    assert len(pd.read_csv(io.StringIO(daily.text), comment="#")) == 730
    assert api.get(f"/api/studies/{sid}/export/quality.csv").status_code == 200


def test_editing_a_built_study_marks_it_stale(api):
    sid = api.post("/api/studies", json=STUDY).json()["id"]
    wait_for(api, api.post(f"/api/studies/{sid}/build").json()["id"])
    changed = api.put(f"/api/studies/{sid}", json={**STUDY, "rules": {"censored": "drop"}})
    assert changed.json()["stale"] is True
    renamed = api.put(f"/api/studies/{sid}", json={**STUDY, "name": "New name"})
    assert renamed.json()["stale"] is False  # a name doesn't change the numbers


def test_results_before_building_say_so(api):
    sid = api.post("/api/studies", json=STUDY).json()["id"]
    r = api.get(f"/api/studies/{sid}/table")
    assert r.status_code == 409 and "hasn't been built" in r.json()["detail"]
    assert api.get("/api/studies/nope-0000").status_code == 404
    assert api.get(f"/api/studies/{sid}/results", params={"period": "autumn"}).status_code in (
        409,
        422,
    )


def test_a_study_nothing_can_satisfy_fails_in_plain_words(api):
    body = {
        **STUDY,
        "variables": [
            STUDY["variables"][0],
            {"key": "p", "label": "Phosphorus", "codes": ["00665"]},
        ],
    }
    sid = api.post("/api/studies", json=body).json()["id"]
    job = wait_for(api, api.post(f"/api/studies/{sid}/build").json()["id"])
    assert job["state"] == "failed"
    assert (
        "No site measures" in job["error"] and "Phosphorus is the limiting variable" in job["error"]
    )


def test_templates(api):
    listed = api.get("/api/studies/templates").json()["templates"]
    assert [t["id"] for t in listed] == [
        "published-nitrate-streamflow",
        "published-nitrate-streamflow-oxygen",
        "temperature-oxygen",
    ]
    published = listed[0]["study"]
    assert published["start"] == "2008-01-01" and published["end"] == "2026-02-26"
    assert published["rules"]["min_paired_days_seasons_months"] == 15
    assert len(published["area"]["states"]) == 48
    made = api.post("/api/studies/templates/temperature-oxygen").json()
    assert made["template"] == "temperature-oxygen" and made["response"] == "dissolved_oxygen"
    assert api.post("/api/studies/templates/nope").status_code == 404


def test_periods_endpoint(api):
    assert [p["key"] for p in api.get("/api/periods").json()["periods"]][:2] == ["full", "spring"]


# -- the builder directly: cancel and rate limits ------------------------------------------
def builder_for(app, **kw) -> Builder:
    b = app.state.jobs.builder
    return Builder(b.store, b.series, b.locations, b.cache, b.client, workers=1, **kw)


def test_cancelling_keeps_the_study_unbuilt(app):
    study = app.state.store.create(StudyIn(**STUDY))
    job = Job(id="j1", study_id=study.id, mode="missing")
    job.cancel.set()
    from water_coupling_atlas.analysis.engine import Cancelled

    with pytest.raises(Cancelled):
        builder_for(app).run(job)
    assert app.state.store.build_info(study.id) is None


def test_a_job_says_it_is_stopping_until_it_has_stopped():
    job = Job(id="j3", study_id="s", mode="missing", state="running")
    assert job.to_dict()["stopping"] is False
    job.cancel.set()
    assert job.to_dict()["stopping"] is True
    job.state = "cancelled"
    assert job.to_dict()["stopping"] is False


def test_a_rate_limit_pauses_then_resumes(app, fake_usgs, clock):
    study = app.state.store.create(StudyIn(**STUDY))
    fake_usgs.script["daily"] = [httpx.Response(429, headers={"retry-after": "120"})]
    waits = []

    def wait(event, seconds):
        waits.append(seconds)
        clock.t += seconds  # time passes, the lockout ends
        return False

    job = Job(id="j2", study_id=study.id, mode="missing")
    builder_for(app, wait=wait).run(job)
    assert waits and waits[0] >= 120
    assert app.state.store.build_info(study.id)["rate_limit_pauses"] == 1


def test_build_errors_are_plain(app):
    body = StudyIn(**{**STUDY, "start": "1990-01-01", "end": "1990-12-31"})
    study = app.state.store.create(body)
    with pytest.raises(BuildError, match="No site measures"):
        builder_for(app).run(Job(id="j3", study_id=study.id, mode="missing"))


def test_study_window_defaults_to_today():
    s = StudyIn(**{**STUDY, "end": None})
    assert s.window(date(2026, 12, 2))[1] == date(2026, 12, 2)
