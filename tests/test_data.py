"""Cache, downloads, units and daily variables, against a fake `daily` endpoint."""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime, timedelta

import httpx
import numpy as np
import pandas as pd
import pytest

from water_coupling_atlas.data.cache import DailyCache
from water_coupling_atlas.data.download import download, plan_download, select_series
from water_coupling_atlas.data.units import parse_unit, plan_units
from water_coupling_atlas.data.variables import (
    CleaningRules,
    build_daily,
    build_from_rows,
    build_variable,
    presets,
)
from water_coupling_atlas.usgs.catalog import get_catalog
from water_coupling_atlas.usgs.client import RateLimited, WaterDataClient
from water_coupling_atlas.usgs.discovery import Variable

CATALOG = get_catalog()
NITRATE = Variable("nitrate", "Nitrate + nitrite", ("99133", "91061", "83554"))
FLOW = Variable("streamflow", "Streamflow", ("00060",))


def days(first: str, last: str) -> pd.DatetimeIndex:
    return pd.date_range(first, last, freq="D")


class FakeDaily:
    """`daily` by time_series_id list and time range, truncating at `limit` like USGS."""

    def __init__(self, series: dict[str, pd.DataFrame]):
        self.series = series  # series_id -> time, value, approval_status, qualifier
        self.calls: list[httpx.Request] = []
        self.fail_after: int | None = None  # answer 429 once this many calls are done

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            return httpx.Response(429, headers={"retry-after": "60"})
        q = request.url.params
        lo, hi = (pd.Timestamp(x) for x in q["time"].split("/"))
        since = q.get("last_modified")
        frames = []
        for sid in q["time_series_id"].split(","):
            df = self.series.get(sid)
            if df is not None:
                part = df[(df["time"] >= lo) & (df["time"] <= hi)]
                if since is not None:
                    cutoff = pd.Timestamp(since.split("/")[0])
                    part = part[part["modified"] >= cutoff]
                frames.append(part.assign(time_series_id=sid))
        rows = pd.concat(frames) if frames else pd.DataFrame()
        rows = rows.head(int(q["limit"]))
        cols = ["time_series_id", "time", "value", "approval_status", "qualifier"]
        if rows.empty:
            return httpx.Response(200, text=",".join(cols) + "\n")
        rows = rows.assign(time=rows["time"].dt.strftime("%Y-%m-%d"))
        return httpx.Response(200, text=rows[cols].to_csv(index=False))


def series_frame(first, last, value=1.0, approval="Approved", qualifier=None):
    t = days(first, last)
    return pd.DataFrame(
        {
            "time": t,
            "value": value if np.isscalar(value) else value,
            "approval_status": approval,
            "qualifier": qualifier,
            "modified": pd.Timestamp("2025-01-01", tz="UTC"),
        }
    )


def selected_frame(rows):
    """(series_id, site_id, code, first, last) tuples -> a select_series-shaped table."""
    return pd.DataFrame(
        [
            {
                "series_id": s,
                "site_id": site,
                "code": code,
                "statistic_id": "00003",
                "primary": True,
                "first": date.fromisoformat(a),
                "last": date.fromisoformat(b),
            }
            for s, site, code, a, b in rows
        ]
    )


@pytest.fixture
def cache(tmp_path):
    return DailyCache(tmp_path / "daily")


def client_for(fake):
    return WaterDataClient(transport=httpx.MockTransport(fake), sleep=lambda s: None)


# -- units ------------------------------------------------------------------------------------
def test_nitrate_codes_become_mg_per_litre_as_n():
    plan = plan_units(["99133", "00631", "00630", "91049", "91061", "83554"], CATALOG)
    assert plan.target == "mg/L as N"
    assert plan.needs_flow
    kinds = {c: v.kind for c, v in plan.conversions.items()}
    assert kinds == {
        "99133": "same",
        "00631": "same",
        "00630": "same",
        "91049": "load_to_concentration",
        "91061": "load_to_concentration",
        "83554": "load_to_concentration",
    }
    # The study's constants: 1 ft3/s at 1 mg/L carries 5.3937 lb/day = 0.002697 tons/day.
    q = np.array([10.0, 10.0, 0.0, -5.0, np.nan])
    lb = plan.convert("91061", np.array([53.937] * 5), q)
    assert lb[0] == pytest.approx(1.0) and np.isnan(lb[2:]).all()
    assert plan.convert("83554", np.array([0.02697]), np.array([10.0]))[0] == pytest.approx(1.0)
    with pytest.raises(ValueError):
        plan.convert("91061", np.array([1.0]))


def test_concentration_wins_over_loads_even_when_loads_have_more_sites():
    plan = plan_units(["91061", "91049", "00630"], CATALOG)  # 00630 has the fewest sites
    assert plan.target == "mg/L as N"


def test_family_conversions_and_exclusions():
    temp = plan_units(["00010", "00011"], CATALOG)
    assert temp.target == "°C"
    assert temp.convert("00011", np.array([32.0, 212.0])) == pytest.approx([0.0, 100.0])
    loads = plan_units(["91049", "83554"], CATALOG)  # no concentration: stay a load
    assert loads.target == "lb/day as N" and not loads.needs_flow
    assert loads.convert("83554", np.array([1.0]))[0] == pytest.approx(5.3937 / 0.002697)
    mixed = plan_units(["99133", "00665"], CATALOG)  # as N and as P never mix
    assert mixed.codes == ["99133"] and mixed.excluded == ["00665"]
    assert "Left out" in mixed.notes[-1]
    assert plan_units(["00060", "30208"], CATALOG).convert("30208", np.array([1.0]))[0] == (
        pytest.approx(35.3147, rel=1e-5)
    )


def test_unit_parsing():
    assert parse_unit("mg/l as N").basis == "N"
    assert parse_unit("mg/l asNO3").basis == "NO3"
    assert parse_unit("deg C").basis == ""  # "C" is not a chemical basis here
    assert parse_unit("FNU").family == "FNU"  # unknown units only match themselves
    assert parse_unit(None).family == "unknown"


def test_presets_are_valid():
    for key, p in presets().items():
        assert key.replace("_", "").isalnum()
        plan = plan_units(p["codes"], CATALOG)
        assert plan.excluded == [], key  # every preset code fits the preset's unit
        for code in p["codes"]:
            assert CATALOG.get(code) is not None, code
    assert presets()["dissolved_oxygen"]["valid_range"] == [0, 25]


# -- planning -----------------------------------------------------------------------------------
def test_select_series_filters_and_clips_to_the_window():
    table = pd.DataFrame(
        {
            "series_id": ["a", "b", "c", "d", "e"],
            "site_id": ["S1", "S1", "S2", "S3", "S1"],
            "code": ["00060", "99133", "00060", "00060", "00060"],
            "statistic_id": ["00003", "00003", "00003", "00003", "00001"],
            "primary": [True, False, True, True, True],
            "begin": pd.to_datetime(["2000-01-01", "2010-06-01", "2020-01-01", None, "2000-01-01"]),
            "end": pd.to_datetime(["2026-01-01", "2012-01-01", "2026-01-01", None, "2026-01-01"]),
        }
    )
    s = select_series(
        table,
        ["S1", "S2", "S3"],
        ["00060", "99133"],
        start=date(2008, 1, 1),
        end=date(2015, 12, 31),
    )
    assert list(s["series_id"]) == ["a"]  # b not primary, c after the window, d undated, e max
    assert s.loc[0, "first"] == date(2008, 1, 1) and s.loc[0, "last"] == date(2015, 12, 31)
    s = select_series(table, ["S1"], ["99133"], primary_only=False)
    assert list(s["series_id"]) == ["b"]


def test_packs_respect_the_row_budget_exactly(cache):
    rows = [(f"s{i}", f"S{i}", "00060", "2008-01-01", "2026-02-26") for i in range(20)]
    plan = plan_download(selected_frame(rows), cache)
    per_series = (date(2026, 2, 26) - date(2008, 1, 1)).days + 1  # 6,632 days
    assert per_series == 6632
    assert all(p.rows <= 49_999 for p in plan.packs)
    assert [len(p.series_ids) for p in plan.packs] == [7, 7, 6]  # 7 x 6,632 = 46,424
    assert plan.requests == 3 and plan.rows == 20 * per_series


def test_short_records_share_requests(cache):
    rows = [(f"n{i}", f"S{i}", "99133", f"20{10 + i % 10}-01-01", "2020-12-31") for i in range(30)]
    plan = plan_download(selected_frame(rows), cache)
    assert plan.requests < 5
    assert sum(len(p.series_ids) for p in plan.packs) == 30


def test_id_list_length_is_respected(cache):
    rows = [(f"{i:032x}", f"S{i}", "99133", "2020-01-01", "2020-01-02") for i in range(400)]
    plan = plan_download(selected_frame(rows), cache, max_id_chars=1000)
    assert plan.requests > 1
    assert all(len(",".join(p.series_ids)) * 1.1 < 1100 for p in plan.packs)


# -- downloading -----------------------------------------------------------------------------
@pytest.fixture
def world():
    """Two sites: S1 has flow and a load series, S2 flow and a sensor."""
    return {
        "q1": series_frame("2010-01-01", "2010-12-31", value=10.0),
        "q2": series_frame("2010-01-01", "2010-12-31", value=20.0),
        "load1": series_frame("2010-03-01", "2010-03-31", value=53.937),
        "sens2": series_frame("2010-01-01", "2010-12-31", value=1.5),
    }


SELECTED = [
    ("q1", "S1", "00060", "2010-01-01", "2010-12-31"),
    ("q2", "S2", "00060", "2010-01-01", "2010-12-31"),
    ("load1", "S1", "91061", "2010-03-01", "2010-03-31"),
    ("sens2", "S2", "99133", "2010-01-01", "2010-12-31"),
]


def test_download_fills_the_cache_then_costs_nothing(cache, world):
    fake = FakeDaily(world)
    selected = selected_frame(SELECTED)
    seen = []
    with client_for(fake) as c:
        plan = plan_download(selected, cache)
        assert plan.requests == 1
        result = download(plan, c, cache, progress=seen.append)
    assert result.requests == 1 and result.rows == 365 * 3 + 31
    assert seen[-1].requests_done == 1 and seen[-1].series_done == 4
    assert cache.held("load1") == [(date(2010, 1, 1).toordinal(), date(2010, 12, 31).toordinal())]
    again = plan_download(selected, cache)
    assert again.requests == 0 and again.held_series == 4
    back = cache.read(["q1", "load1"])
    assert len(back) == 365 + 31 and back["value"].dtype == "float64"


def test_extending_the_window_fetches_only_the_new_days(cache, world):
    world["q1"] = series_frame("2010-01-01", "2011-12-31", value=10.0)
    fake = FakeDaily(world)
    with client_for(fake) as c:
        download(plan_download(selected_frame(SELECTED[:1]), cache), c, cache)
        longer = selected_frame([("q1", "S1", "00060", "2010-01-01", "2011-12-31")])
        plan = plan_download(longer, cache)
        assert [(p.first, p.last) for p in plan.packs] == [(date(2011, 1, 1), date(2011, 12, 31))]
        download(plan, c, cache)
    assert len(cache.read(["q1"])) == 730


def test_refresh_replaces_revised_values(cache, world):
    fake = FakeDaily(world)
    selected = selected_frame(SELECTED[:1])
    with client_for(fake) as c:
        download(plan_download(selected, cache), c, cache)
        world["q1"].loc[world["q1"]["time"] == "2010-06-01", "value"] = 99.0  # USGS revises
        world["q1"] = world["q1"][world["q1"]["time"] != "2010-12-31"]  # and removes a day
        download(plan_download(selected, cache, mode="all"), c, cache)
    q1 = cache.read(["q1"]).set_index("time")["value"]
    assert q1[pd.Timestamp("2010-06-01")] == 99.0
    assert pd.Timestamp("2010-12-31") not in q1.index
    assert len(cache.entry("q1")["fetches"]) == 2


def test_changes_mode_fetches_only_what_usgs_revised(cache, world):
    fake = FakeDaily(world)
    selected = selected_frame(SELECTED)
    t1 = datetime(2026, 12, 1, 12, tzinfo=UTC)
    with client_for(fake) as c:
        download(plan_download(selected, cache), c, cache, now=lambda: t1)
        assert cache.synced_at("q1") == t1
        # USGS revises one value and adds nothing else.
        when = world["q1"]["time"] == "2010-06-01"
        world["q1"].loc[when, "value"] = 99.0
        world["q1"].loc[when, "modified"] = pd.Timestamp("2026-12-02T03:43", tz="UTC")
        assert plan_download(selected, cache).requests == 0  # "missing" sees nothing to do
        plan = plan_download(selected, cache, mode="changes")
        assert plan.requests == 1 and plan.packs[0].since == t1 - timedelta(days=1)
        t2 = datetime(2026, 12, 2, 12, tzinfo=UTC)
        result = download(plan, c, cache, now=lambda: t2)
    assert result.rows == 1  # only the revised value travelled
    assert "last_modified" in fake.calls[-1].url.params
    q1 = cache.read(["q1"]).set_index("time")["value"]
    assert q1[pd.Timestamp("2010-06-01")] == 99.0 and len(q1) == 365  # the rest untouched
    assert cache.synced_at("q1") == t2 and cache.synced_at("sens2") == t2


def test_changes_mode_on_an_empty_cache_is_a_normal_download(cache, world):
    plan = plan_download(selected_frame(SELECTED), cache, mode="changes")
    assert plan.requests == 1 and plan.packs[0].since is None


def test_sync_time_stays_old_until_everything_held_is_refreshed(cache, world):
    world["q1"] = series_frame("2010-01-01", "2011-12-31", value=10.0)
    t1, t2 = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 6, 1, tzinfo=UTC)
    with client_for(FakeDaily(world)) as c:
        first_year = selected_frame([("q1", "S1", "00060", "2010-01-01", "2010-12-31")])
        download(plan_download(first_year, cache), c, cache, now=lambda: t1)
        both = selected_frame([("q1", "S1", "00060", "2010-01-01", "2011-12-31")])
        download(plan_download(both, cache), c, cache, now=lambda: t2)  # only 2011 fetched
        assert cache.synced_at("q1") == t1  # 2010 is still as of t1
        download(plan_download(both, cache, mode="all"), c, cache, now=lambda: t2)
        assert cache.synced_at("q1") == t2


def test_a_rate_limit_stop_keeps_finished_work_and_resumes(cache):
    world = {f"s{i}": series_frame("2008-01-01", "2026-02-26") for i in range(10)}
    selected = selected_frame(
        [(f"s{i}", f"S{i}", "00060", "2008-01-01", "2026-02-26") for i in range(10)]
    )
    fake = FakeDaily(world)
    fake.fail_after = 1
    with client_for(fake) as c:
        plan = plan_download(selected, cache)
        assert plan.requests == 2
        with pytest.raises(RateLimited):
            download(plan, c, cache)
    assert plan_download(selected, cache).requests == 1  # the first 7 series are saved
    fake.fail_after = None
    with client_for(fake) as c:
        download(plan_download(selected, cache), c, cache)
    assert plan_download(selected, cache).requests == 0


def test_cancel_stops_between_requests(cache):
    world = {f"s{i}": series_frame("2008-01-01", "2026-02-26") for i in range(10)}
    selected = selected_frame(
        [(f"s{i}", f"S{i}", "00060", "2008-01-01", "2026-02-26") for i in range(10)]
    )
    stop = threading.Event()
    with client_for(FakeDaily(world)) as c:
        result = download(
            plan_download(selected, cache), c, cache, progress=lambda p: stop.set(), cancel=stop
        )
    assert result.cancelled and result.packs_done == 1 and result.requests == 1


# -- building daily variables ----------------------------------------------------------------
def rows_frame(records):
    """(site, code, series, day, value, approval, qualifier) -> cached-rows shape."""
    df = pd.DataFrame(
        records, columns=["site_id", "code", "series_id", "time", "value", "approval", "qualifier"]
    )
    return df.assign(time=pd.to_datetime(df["time"]).astype("datetime64[us]"))


def test_loads_convert_with_that_days_flow_and_codes_average():
    plan = plan_units(list(NITRATE.codes), CATALOG)
    rows = rows_frame(
        [
            ("S1", "00060", "q", "2010-01-01", 10.0, "Approved", None),
            ("S1", "00060", "q", "2010-01-02", 0.0, "Approved", None),
            ("S1", "00060", "q", "2010-01-03", -3.0, "Approved", None),
            ("S1", "99133", "n", "2010-01-01", 3.0, "Approved", None),
            ("S1", "91061", "l", "2010-01-01", 53.937, "Approved", None),  # 1.0 mg/L
            ("S1", "91061", "l", "2010-01-02", 53.937, "Approved", None),  # flow 0
            ("S1", "91061", "l", "2010-01-03", 53.937, "Approved", None),  # flow < 0
            ("S1", "91061", "l", "2010-01-04", 53.937, "Approved", None),  # no flow
        ]
    )
    flow = rows[rows["code"] == "00060"].set_index(["site_id", "time"])["value"]
    daily, report = build_variable(rows, NITRATE, plan, CleaningRules(), flow)
    assert list(daily["value"]) == [pytest.approx(2.0)]  # mean of 3.0 and 1.0 on Jan 1
    r = report.iloc[0]
    assert (r["rows"], r["kept"], r["days"]) == (5, 2, 1)
    assert (r["dropped_flow_not_positive"], r["dropped_no_flow"]) == (2, 1)


def test_each_code_is_kept_where_a_variable_combines_codes():
    rows = rows_frame(
        [
            ("S1", "00060", "q", "2010-01-01", 10.0, "Approved", None),
            ("S1", "99133", "n", "2010-01-01", 3.0, "Approved", None),
            ("S1", "91061", "l", "2010-01-01", 53.937, "Approved", None),  # 1.0 mg/L
            ("S1", "99133", "n", "2010-01-02", 2.0, "Approved", None),
            ("S2", "00060", "q2", "2010-01-01", 5.0, "Approved", None),
            ("S2", "99133", "n2", "2010-01-01", 4.0, "Approved", None),
        ]
    )
    plans = {v.key: plan_units(list(v.codes), CATALOG) for v in (NITRATE, FLOW)}
    data = build_from_rows(rows, [NITRATE, FLOW], plans, CleaningRules())
    codes = data.codes.set_index(["site_id", "code", "time"])["value"]
    # Only S1 combines two codes; streamflow has one code everywhere.
    assert set(data.codes["site_id"]) == {"S1"} and set(data.codes["variable"]) == {"nitrate"}
    assert codes[("S1", "99133", pd.Timestamp("2010-01-01"))] == 3.0
    assert codes[("S1", "91061", pd.Timestamp("2010-01-01"))] == pytest.approx(1.0)
    assert len(data.codes) == 3
    combined = data.daily.set_index(["variable", "site_id", "time"])["value"]
    assert combined[("nitrate", "S1", pd.Timestamp("2010-01-01"))] == pytest.approx(2.0)


def test_cleaning_rules_and_reasons():
    rows = rows_frame(
        [
            ("S1", "00300", "d", "2010-01-01", 8.0, "Approved", None),
            ("S1", "00300", "d", "2010-01-02", -999999.0, "Approved", None),  # legacy sentinel
            ("S1", "00300", "d", "2010-01-03", np.nan, "Approved", "ICE"),
            ("S1", "00300", "d", "2010-01-04", 9.0, "Provisional", None),
            ("S1", "00300", "d", "2010-01-05", 0.04, "Approved", "LESSTHAN"),
            ("S1", "00300", "d", "2010-01-06", 7.0, "Approved", "ESTIMATED,ICE"),
            ("S1", "00300", "d", "2010-01-07", 30.0, "Approved", None),  # implausible
        ]
    )
    do = Variable("do", "Dissolved oxygen", ("00300",), valid_range=(0, 25))
    plan = plan_units(["00300"], CATALOG)

    daily, report = build_variable(rows, do, plan, CleaningRules())
    assert len(daily) == 4  # 8.0, 9.0, 0.04, 7.0
    r = report.iloc[0]
    assert (r["dropped_no_value"], r["dropped_out_of_range"]) == (2, 1)
    assert (r["flagged_censored"], r["flagged_estimated"], r["flagged_provisional"]) == (1, 1, 1)

    strict = CleaningRules(approval="approved", censored="drop", estimated="drop")
    daily, report = build_variable(rows, do, plan, strict)
    assert list(daily["value"]) == [8.0]
    r = report.iloc[0]
    assert (r["flagged_provisional"], r["flagged_censored"], r["flagged_estimated"]) == (0, 0, 0)
    dropped = {k: r[f"dropped_{k}"] for k in ("no_value", "provisional", "censored", "estimated")}
    assert dropped == {"no_value": 2, "provisional": 1, "censored": 1, "estimated": 1}

    daily, _ = build_variable(rows, do, plan, CleaningRules(censored="half"))
    assert 0.02 in set(daily["value"].round(4))


def test_build_daily_end_to_end(cache, world):
    with client_for(FakeDaily(world)) as c:
        download(plan_download(selected_frame(SELECTED), cache), c, cache)
    plans = {v.key: plan_units(list(v.codes), CATALOG) for v in (NITRATE, FLOW)}
    data = build_daily(cache, selected_frame(SELECTED), [NITRATE, FLOW], plans, CleaningRules())
    nitrate = data.daily[data.daily["variable"] == "nitrate"].set_index(["site_id", "time"])
    # S1: 31 load days at 53.937 lb/day with 10 ft3/s -> 1.0 mg/L; S2: the sensor's 1.5.
    assert nitrate.loc["S1"]["value"].round(9).unique().tolist() == [1.0]
    assert len(nitrate.loc["S1"]) == 31 and len(nitrate.loc["S2"]) == 365
    assert nitrate.loc["S2"]["value"].unique().tolist() == [1.5]
    rep = data.report.set_index(["variable", "site_id"])
    assert rep.loc[("streamflow", "S1"), "days"] == 365
    assert rep.loc[("nitrate", "S1"), "codes"] == "91061"


def test_flags_match_whole_words_only():
    rows = rows_frame(
        [
            ("S1", "00300", "d", "2010-01-01", 1.0, "Approved", "NOTESTIMATED"),
            ("S1", "00300", "d", "2010-01-02", 1.0, "Approved", "ICE, ESTIMATED"),
        ]
    )
    plan = plan_units(["00300"], CATALOG)
    _, report = build_variable(
        rows, Variable("do", "DO", ("00300",)), plan, CleaningRules(estimated="drop")
    )
    assert report.iloc[0]["dropped_estimated"] == 1  # only the real ESTIMATED day


def test_stamps_are_recorded(cache, world):
    t = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)
    with client_for(FakeDaily(world)) as c:
        download(plan_download(selected_frame(SELECTED), cache), c, cache, now=lambda: t)
    first, last = cache.fetched_at(["q1", "sens2"])
    assert first == last == t.isoformat(timespec="seconds")
    assert cache.fetched_at(["nope"]) is None
