"""The USGS client against a fake Water Data API (no network)."""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import quote

import httpx
import pytest

from water_coupling_atlas.usgs.client import (
    PageFull,
    RateLimited,
    UsgsError,
    UsgsUnavailable,
    WaterDataClient,
    chunked,
    chunked_by_length,
    site_id,
)

START, END = date(2020, 1, 1), date(2020, 12, 31)
SITES = ["USGS-01408500", "USGS-01463500", "USGS-03245500"]


def daily_rows(sites, start, end):
    """One row per site per day, like the daily collection."""
    rows, d = [], start
    while d <= end:
        for s in sites:
            rows.append((s, d.isoformat(), "1.5"))
        d += timedelta(days=1)
    return rows


class FakeUsgs:
    """Just enough of the API: CSV daily pages that truncate at `limit` like the real one."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.script: list[httpx.Response] = []  # responses to return before normal service

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.script:
            return self.script.pop(0)
        q = request.url.params
        limit = int(q.get("limit", "50000"))
        lo, hi = (date.fromisoformat(x) for x in q["time"].split("/"))
        sites = q["monitoring_location_id"].split(",")
        rows = daily_rows(sites, lo, hi)[:limit]
        body = "x,y,monitoring_location_id,time,value\n" + "".join(
            f",,{s},{t},{v}\n" for s, t, v in rows
        )
        return httpx.Response(200, text=body, headers={"x-ratelimit-remaining": "990"})


def make(fake, **kw):
    clock = kw.pop("clock", lambda: 0.0)
    return WaterDataClient(
        transport=httpx.MockTransport(fake), sleep=lambda s: None, clock=clock, **kw
    )


def test_csv_rows_are_text_and_geometry_columns_are_dropped():
    fake = FakeUsgs()
    with make(fake) as c:
        df = c.items_csv(
            "daily", {"monitoring_location_id": "USGS-01408500", "time": "2020-01-01/2020-01-03"}
        )
    assert list(df.columns) == ["monitoring_location_id", "time", "value"]
    assert len(df) == 3
    assert df["value"].iloc[0] == "1.5"  # parsing to numbers is the caller's choice


def test_a_full_csv_page_is_an_error_not_a_silent_truncation():
    fake = FakeUsgs()
    with make(fake) as c, pytest.raises(PageFull):
        c.items_csv(
            "daily",
            {"monitoring_location_id": SITES[0], "time": "2020-01-01/2020-12-31"},
            limit=100,
        )


def test_time_splitting_returns_every_row_exactly_once():
    fake = FakeUsgs()
    with make(fake) as c:
        df = c.items_csv_by_time(
            "daily", {"monitoring_location_id": ",".join(SITES)}, START, END, limit=200
        )
    expected = daily_rows(SITES, START, END)
    got = list(df.itertuples(index=False, name=None))
    assert len(got) == len(expected) == 366 * 3  # 2020 is a leap year
    assert set(got) == set(expected)
    assert len(fake.calls) > 1  # it really had to split


def test_a_single_day_that_still_overflows_is_reported():
    fake = FakeUsgs()
    with make(fake) as c, pytest.raises(PageFull):
        c.items_csv_by_time(
            "daily", {"monitoring_location_id": ",".join(SITES)}, START, START, limit=2
        )


def test_sites_are_batched_into_requests():
    fake = FakeUsgs()
    sites = [f"USGS-{i:08d}" for i in range(7)]
    with make(fake) as c:
        df = c.items_csv_for_sites("daily", sites, {}, START, date(2020, 1, 2), sites_per_request=3)
    assert len(fake.calls) == 3  # 3 + 3 + 1
    assert df["monitoring_location_id"].nunique() == 7
    assert fake.calls[0].url.params["monitoring_location_id"].count(",") == 2


def test_after_a_429_nothing_more_is_sent_until_retry_after_passes():
    now = {"t": 1000.0}
    fake = FakeUsgs()
    fake.script.append(
        httpx.Response(
            429, json={"error": {"code": "OVER_RATE_LIMIT"}}, headers={"retry-after": "600"}
        )
    )
    params = {"monitoring_location_id": SITES[0], "time": "2020-01-01/2020-01-02"}
    with make(fake, clock=lambda: now["t"]) as c:
        with pytest.raises(RateLimited) as first:
            c.items_csv("daily", params)
        assert first.value.retry_after_seconds == 600
        assert "free API key" in str(first.value)
        with pytest.raises(RateLimited):
            c.items_csv("daily", params)  # still locked out
        assert len(fake.calls) == 1  # ...and the locked-out call never reached USGS
        now["t"] += 601
        assert len(c.items_csv("daily", params)) == 2
    assert len(fake.calls) == 2


def test_server_errors_are_retried_then_succeed():
    fake = FakeUsgs()
    fake.script += [httpx.Response(503), httpx.Response(502)]
    with make(fake) as c:
        df = c.items_csv(
            "daily", {"monitoring_location_id": SITES[0], "time": "2020-01-01/2020-01-01"}
        )
        assert len(df) == 1
        assert c.stats.retries == 2
        assert c.stats.requests == 3


def test_persistent_server_errors_give_a_plain_message():
    fake = FakeUsgs()
    fake.script += [httpx.Response(503)] * 4
    with make(fake, max_retries=3) as c, pytest.raises(UsgsUnavailable, match="HTTP 503"):
        c.items_csv("daily", {"monitoring_location_id": SITES[0], "time": "2020-01-01/2020-01-01"})


def test_bad_requests_surface_the_api_description_and_are_not_retried():
    fake = FakeUsgs()
    fake.script.append(
        httpx.Response(
            400, json={"code": "InvalidParameterValue", "description": "bad sortby property"}
        )
    )
    with make(fake) as c, pytest.raises(UsgsError, match="bad sortby property"):
        c.items_csv("daily", {"sortby": "id"})
    assert len(fake.calls) == 1


def test_api_key_and_user_agent_are_sent():
    fake = FakeUsgs()
    with make(fake, api_key="secret") as c:
        c.items_csv("daily", {"monitoring_location_id": SITES[0], "time": "2020-01-01/2020-01-01"})
    sent = fake.calls[0].headers
    assert sent["X-Api-Key"] == "secret"
    assert sent["User-Agent"].startswith("water-coupling-atlas/")


def test_no_api_key_header_without_a_key():
    fake = FakeUsgs()
    with make(fake) as c:
        c.items_csv("daily", {"monitoring_location_id": SITES[0], "time": "2020-01-01/2020-01-01"})
    assert "X-Api-Key" not in fake.calls[0].headers


def test_stats_track_requests_bytes_and_remaining_budget():
    fake = FakeUsgs()
    with make(fake) as c:
        c.items_csv("daily", {"monitoring_location_id": SITES[0], "time": "2020-01-01/2020-01-05"})
        assert c.stats.requests == 1
        assert c.stats.bytes > 0
        assert c.stats.remaining == 990
        assert c.stats.by_collection == {"daily": 1}


def test_json_cursor_paging_follows_next_links_to_the_end():
    pages = {
        None: (["a", "b"], "https://api.waterdata.usgs.gov/ogcapi/v1/collections/x/items?cursor=2"),
        "2": (["c", "d"], "https://api.waterdata.usgs.gov/ogcapi/v1/collections/x/items?cursor=3"),
        "3": (["e"], None),
    }
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        ids, nxt = pages[request.url.params.get("cursor")]
        links = [{"rel": "next", "href": nxt}] if nxt else []
        return httpx.Response(
            200,
            json={
                "features": [{"id": i, "properties": {"code": i.upper()}} for i in ids],
                "links": links,
            },
        )

    with WaterDataClient(transport=httpx.MockTransport(handler), sleep=lambda s: None) as c:
        items = c.items_json("x", {"parameter_code": "00060"})
    assert [i["id"] for i in items] == ["a", "b", "c", "d", "e"]
    assert items[0]["code"] == "A"
    assert calls[0].url.params["f"] == "json"
    assert calls[0].url.params["parameter_code"] == "00060"
    assert len(calls) == 3


def test_helpers():
    assert list(chunked(["a", "b", "c"], 2)) == [["a", "b"], ["c"]]
    with pytest.raises(ValueError):
        list(chunked(["a"], 0))
    assert site_id("01408500") == "USGS-01408500"
    assert site_id("USGS-01408500") == "USGS-01408500"


def test_id_batches_fit_the_url_budget():
    ids = [f"USGS-{i:015d}" for i in range(1000)]  # the longest ids USGS has
    batches = list(chunked_by_length(ids, 6000))
    assert [i for b in batches for i in b] == ids
    for b in batches:
        assert len(quote(",".join(b), safe="")) <= 6000
    assert len(batches) == 4  # ~260 long ids per request
    assert list(chunked_by_length([], 100)) == []


def test_long_id_lists_are_split_across_requests_and_keep_geometry():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        wanted = request.url.params["id"].split(",")
        seen.append(len(str(request.url)))
        assert request.url.params["skipGeometry"] == "false"
        body = "x,y,id\n" + "".join(f"-91.5,41.2,{i}\n" for i in wanted)
        return httpx.Response(200, text=body)

    ids = [f"USGS-{i:08d}" for i in range(1000)]
    with WaterDataClient(transport=httpx.MockTransport(handler), sleep=lambda s: None) as c:
        df = c.items_csv_by_ids("monitoring-locations", ids + ids[:5], geometry=True)
    assert len(df) == 1000  # duplicates asked once
    assert list(df.columns) == ["x", "y", "id"] and df["x"].iloc[0] == "-91.5"
    assert len(seen) == 3
    assert max(seen) < 8000  # USGS rejects longer URLs with HTTP 414
