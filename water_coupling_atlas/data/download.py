"""Downloading daily values into the shared cache, in as few requests as possible.

A plan lists the date ranges of each needed series that the cache doesn't hold yet and
packs them into requests by series id (``time_series_id=a,b,c``). A daily series has at
most one value a day, so the days a request spans are an exact upper bound on the rows it
can return: packs are filled up to 49,999 rows and a page can never come back cut off.
(If one ever did, the client would split that request by time.)

Every finished request is saved straight away, so a download stopped by the rate limit,
a lost connection or the user resumes where it left off: planning again skips what's held.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from urllib.parse import quote

import pandas as pd

from ..intervals import Interval, day, intersect, length, subtract, to_date
from ..usgs.client import MAX_ID_CHARS, MAX_LIMIT, WaterDataClient
from .cache import DailyCache, Fetched, empty_rows

ROW_BUDGET = MAX_LIMIT - 1
DAILY_FIELDS = "time_series_id,time,value,approval_status,qualifier"
SELECTED_COLUMNS = ["series_id", "site_id", "code", "statistic_id", "primary", "first", "last"]


def select_series(
    series: pd.DataFrame,
    site_ids: Iterable[str],
    codes: Iterable[str],
    *,
    statistic_id: str = "00003",
    primary_only: bool = True,
    start: date | None = None,
    end: date | None = None,
) -> pd.DataFrame:
    """The series a study reads: at its sites, of its codes and statistic, in its window.

    ``series`` is a :class:`~water_coupling_atlas.usgs.series.SeriesCatalog` table.
    ``first``/``last`` are each series' record clipped to the window (dates).
    """
    s = series.loc[
        series["site_id"].isin(list(site_ids))
        & series["code"].isin(list(codes))
        & (series["statistic_id"] == statistic_id)
        & series["begin"].notna()
        & series["end"].notna()
    ]
    if primary_only:
        s = s.loc[s["primary"].astype(bool)]
    first, last = s["begin"], s["end"]
    if start is not None:
        first = first.clip(lower=pd.Timestamp(start))
    if end is not None:
        last = last.clip(upper=pd.Timestamp(end))
    out = s.assign(first=first.dt.date, last=last.dt.date)
    out = out.loc[out["first"] <= out["last"]]
    return out[SELECTED_COLUMNS].drop_duplicates("series_id").reset_index(drop=True)


@dataclass
class Pack:
    """One request: these series over first..last (only values changed since ``since``,
    when it is set)."""

    series_ids: list[str]
    first: date
    last: date
    rows: int  # upper bound: days in the range each series can have a value (0 if unknown)
    since: datetime | None = None

    def to_dict(self) -> dict:
        return {
            "series": len(self.series_ids),
            "first": self.first.isoformat(),
            "last": self.last.isoformat(),
            "rows": self.rows,
            "changes_since": self.since.isoformat(timespec="seconds") if self.since else None,
        }


Mode = Literal["missing", "changes", "all"]
# "changes" asks for values modified since a series' last sync minus this margin, so a
# clock difference between this computer and USGS can't make a revision slip through.
SYNC_MARGIN = timedelta(days=1)


@dataclass
class DownloadPlan:
    selected: pd.DataFrame
    packs: list[Pack]
    held_series: int  # series whose whole range is already in the cache
    mode: Mode = "missing"

    @property
    def requests(self) -> int:
        """USGS requests the download will take (exact unless a page overflows)."""
        return len(self.packs)

    @property
    def rows(self) -> int:
        return sum(p.rows for p in self.packs)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "series": int(len(self.selected)),
            "held_series": self.held_series,
            "requests": self.requests,
            "change_requests": sum(1 for p in self.packs if p.since is not None),
            "rows_at_most": self.rows,
        }


def plan_download(
    selected: pd.DataFrame,
    cache: DailyCache,
    *,
    mode: Mode = "missing",
    row_budget: int = ROW_BUDGET,
    max_id_chars: int = MAX_ID_CHARS,
) -> DownloadPlan:
    """Pack what ``selected`` series need into requests.

    - ``missing``: date ranges the cache doesn't hold (the default; free when all held)
    - ``changes``: those, plus values USGS added or revised since each series' last sync
      (cheap: a few requests for a whole study). Values USGS *deleted* need ``all``.
    - ``all``: every range again
    """
    wants: dict[str, Interval] = {}
    pieces: list[tuple[int, int, str]] = []
    held_series = 0
    changes: list[tuple[str, datetime]] = []
    for row in selected.itertuples(index=False):
        want = (day(row.first), day(row.last))
        wants[row.series_id] = want
        missing = [want] if mode == "all" else subtract(want, cache.held(row.series_id))
        if not missing:
            held_series += 1
        if mode == "changes" and missing != [want]:
            synced = cache.synced_at(row.series_id)
            if synced is not None:
                changes.append((row.series_id, synced))
        pieces.extend((a, b, row.series_id) for a, b in missing)
    pieces.sort()

    packs: list[Pack] = _change_packs(changes, wants, max_id_chars)
    ids: dict[str, None] = {}
    lo = hi = 0
    id_chars = 0

    def rows_for(members: Iterable[str], a: int, b: int) -> int:
        return sum(length(intersect([wants[s]], [(a, b)])) for s in members)

    def close() -> None:
        if ids:
            packs.append(Pack(list(ids), to_date(lo), to_date(hi), rows_for(ids, lo, hi)))

    for a, b, sid in pieces:
        if not ids:
            ids, lo, hi, id_chars = {sid: None}, a, b, len(quote(sid, safe=""))
            continue
        new_lo, new_hi = min(lo, a), max(hi, b)
        cost = 0 if sid in ids else len(quote(sid, safe="")) + 3
        members = ids if sid in ids else [*ids, sid]
        if rows_for(members, new_lo, new_hi) > row_budget or id_chars + cost > max_id_chars:
            close()
            ids, lo, hi, id_chars = {sid: None}, a, b, len(quote(sid, safe=""))
            continue
        ids[sid] = None
        lo, hi, id_chars = new_lo, new_hi, id_chars + cost
    close()
    return DownloadPlan(selected, packs, held_series, mode)


def _change_packs(
    changes: list[tuple[str, datetime]], wants: dict[str, Interval], max_id_chars: int
) -> list[Pack]:
    """ "What changed since" requests: as many series per request as the URL allows,
    oldest sync first so series synced together share a request."""
    packs: list[Pack] = []
    batch: list[tuple[str, datetime]] = []
    used = 0
    for sid, synced in sorted(changes, key=lambda c: (c[1], c[0])) + [("", datetime.max)]:
        cost = len(quote(sid, safe="")) + (3 if batch else 0)
        if batch and (not sid or used + cost > max_id_chars):
            ids = [s for s, _ in batch]
            packs.append(
                Pack(
                    ids,
                    to_date(min(wants[s][0] for s in ids)),
                    to_date(max(wants[s][1] for s in ids)),
                    0,
                    since=min(t for _, t in batch) - SYNC_MARGIN,
                )
            )
            batch, used, cost = [], 0, len(quote(sid, safe=""))
        if sid:
            batch.append((sid, synced))
            used += cost
    return packs


@dataclass
class DownloadProgress:
    requests_done: int
    requests_total: int
    rows: int
    series_done: int
    series_total: int

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class DownloadResult:
    requests: int  # USGS requests actually sent (more than planned only if a page overflowed)
    rows: int
    cancelled: bool = False
    packs_done: int = 0
    notes: list[str] = field(default_factory=list)


def _rows_from_api(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return empty_rows().assign(time_series_id=pd.Series(dtype="object"))
    return pd.DataFrame(
        {
            "time_series_id": df["time_series_id"],
            "time": pd.to_datetime(df["time"]).astype("datetime64[us]"),
            "value": pd.to_numeric(df["value"], errors="coerce"),
            "approval": df.get("approval_status", pd.Series(None, index=df.index)).astype("object"),
            "qualifier": df.get("qualifier", pd.Series(None, index=df.index)).astype("object"),
        }
    )


def download(
    plan: DownloadPlan,
    client: WaterDataClient,
    cache: DailyCache,
    *,
    progress: Callable[[DownloadProgress], None] | None = None,
    cancel: threading.Event | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DownloadResult:
    """Fetch every pack and save it. Rate-limit and connection errors propagate after
    saving what was done, so calling again with a fresh plan continues."""
    meta = plan.selected.set_index("series_id")
    before = client.stats.requests
    rows = 0
    series_done: set[str] = set()
    total_series = len(plan.selected) - plan.held_series
    for i, pack in enumerate(plan.packs):
        if cancel is not None and cancel.is_set():
            return DownloadResult(client.stats.requests - before, rows, True, i)
        started = now()  # values are current as of the moment we ask
        params = {"time_series_id": ",".join(pack.series_ids), "properties": DAILY_FIELDS}
        if pack.since is not None:
            params["last_modified"] = f"{pack.since.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}/.."
        df = client.items_csv_by_time("daily", params, pack.first, pack.last)
        got = _rows_from_api(df)
        by_series = dict(tuple(got.groupby("time_series_id"))) if not got.empty else {}
        fetched = []
        for sid in pack.series_ids:
            m = meta.loc[sid]
            part = by_series.get(sid)
            part = empty_rows() if part is None else part.drop(columns="time_series_id")
            if pack.since is None:
                first, last = pack.first, pack.last
            else:  # changes: the series' own range, which the request covered
                first, last = m["first"], m["last"]
                part = part[
                    (part["time"] >= pd.Timestamp(first)) & (part["time"] <= pd.Timestamp(last))
                ]
            fetched.append(
                Fetched(
                    series_id=sid,
                    site_id=m["site_id"],
                    code=m["code"],
                    statistic_id=m["statistic_id"],
                    rows=part,
                    first=first,
                    last=last,
                    changes_only=pack.since is not None,
                )
            )
        cache.store(fetched, started)
        rows += len(got)
        series_done.update(pack.series_ids)
        if progress is not None:
            progress(DownloadProgress(i + 1, len(plan.packs), rows, len(series_done), total_series))
    return DownloadResult(client.stats.requests - before, rows, False, len(plan.packs))
