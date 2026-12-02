"""The shared cache of daily values: one Parquet file per USGS time series.

Every study reads from the same cache, so building "nitrate vs streamflow" and then
"nitrate vs streamflow and dissolved oxygen" downloads only the oxygen. A manifest records,
for each series, which date ranges the cache holds, when each was fetched, and the time
the held values were last brought up to date with USGS (``synced_at``)::

    data/cache/daily/<series_id>.parquet   series_id, time, value, approval, qualifier
    data/cache/daily/manifest.json         per series: site, code, statistic, held, ...

A range that has been fetched is complete: a day without a row in it had no value at USGS.
Fetching a range again replaces the rows in it; fetching "changes since synced_at" updates
just the rows USGS revised or added. Either way USGS revisions come through.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from ..intervals import Interval, day, subtract, to_date, union

COLUMNS = ["time", "value", "approval", "qualifier"]
_SCHEMA = pa.schema(
    [
        ("series_id", pa.string()),
        ("time", pa.timestamp("us")),
        ("value", pa.float64()),
        ("approval", pa.string()),
        ("qualifier", pa.string()),
    ]
)


def empty_rows() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": pd.Series(dtype="datetime64[us]"),
            "value": pd.Series(dtype="float64"),
            "approval": pd.Series(dtype="object"),
            "qualifier": pd.Series(dtype="object"),
        }
    )


@dataclass(frozen=True)
class Fetched:
    """One series' rows from one request.

    ``first``..``last`` is the date range the request covered. With ``changes_only`` the
    rows are just those USGS changed (the request filtered on last_modified), so they are
    merged into the held rows instead of replacing the range.
    """

    series_id: str
    site_id: str
    code: str
    statistic_id: str
    rows: pd.DataFrame  # COLUMNS
    first: date
    last: date
    changes_only: bool = False


def _intervals(pairs: list[list[str]]) -> list[Interval]:
    return [(day(date.fromisoformat(a)), day(date.fromisoformat(b))) for a, b in pairs]


class DailyCache:
    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.RLock()
        self._manifest: dict[str, dict] | None = None

    # -- manifest ------------------------------------------------------------------------
    @property
    def _manifest_path(self) -> Path:
        return self.root / "manifest.json"

    def _entries(self) -> dict[str, dict]:
        if self._manifest is None:
            path = self._manifest_path
            self._manifest = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return self._manifest

    def _save_manifest(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self._manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._entries(), indent=0, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self._manifest_path)  # atomic: a crash never leaves half a manifest

    def entry(self, series_id: str) -> dict | None:
        with self._lock:
            return self._entries().get(series_id)

    def held(self, series_id: str) -> list[Interval]:
        """Date ranges held for ``series_id``, as merged day-number intervals."""
        e = self.entry(series_id)
        return _intervals(e["held"]) if e else []

    def synced_at(self, series_id: str) -> datetime | None:
        """Every held value of the series was up to date with USGS at this time."""
        e = self.entry(series_id)
        return datetime.fromisoformat(e["synced_at"]) if e and e.get("synced_at") else None

    # -- writing ---------------------------------------------------------------------------
    def _path(self, series_id: str) -> Path:
        return self.root / f"{series_id}.parquet"

    def _read_one(self, series_id: str) -> pd.DataFrame:
        path = self._path(series_id)
        if not path.exists():
            return empty_rows()
        return pd.read_parquet(path)[COLUMNS]

    def _write_one(self, series_id: str, rows: pd.DataFrame) -> None:
        rows = rows.sort_values("time").reset_index(drop=True)
        table = pa.Table.from_pandas(
            rows[COLUMNS].assign(series_id=series_id)[_SCHEMA.names],
            schema=_SCHEMA,
            preserve_index=False,
        )
        tmp = self._path(series_id).with_suffix(".parquet.tmp")
        pq.write_table(table, tmp)
        os.replace(tmp, self._path(series_id))

    def store(self, fetched: Iterable[Fetched], fetched_at: datetime) -> None:
        """Save the rows from one request (see :class:`Fetched`)."""
        with self._lock:
            entries = self._entries()
            self.root.mkdir(parents=True, exist_ok=True)
            stamp = fetched_at.isoformat(timespec="seconds")
            for f in fetched:
                old = self._read_one(f.series_id)
                new = f.rows[COLUMNS]
                if f.changes_only:
                    old = old[~old["time"].isin(new["time"])]
                else:
                    lo, hi = pd.Timestamp(f.first), pd.Timestamp(f.last)
                    old = old[(old["time"] < lo) | (old["time"] > hi)]
                frames = [x for x in (old, new) if not x.empty]
                self._write_one(
                    f.series_id, pd.concat(frames, ignore_index=True) if frames else empty_rows()
                )
                e = entries.setdefault(
                    f.series_id,
                    {
                        "site_id": f.site_id,
                        "code": f.code,
                        "statistic_id": f.statistic_id,
                        "held": [],
                        "fetches": [],
                    },
                )
                before = _intervals(e["held"])
                span = (day(f.first), day(f.last))
                # synced_at moves forward only when this fetch covered everything held;
                # otherwise the older held days keep the older time.
                if not any(subtract(h, [span]) for h in before):
                    e["synced_at"] = stamp
                if not f.changes_only:
                    held = union([*before, span])
                    e["held"] = [[to_date(a).isoformat(), to_date(b).isoformat()] for a, b in held]
                e["fetches"].append(
                    [
                        f.first.isoformat(),
                        f.last.isoformat(),
                        stamp,
                        "changes" if f.changes_only else "range",
                    ]
                )
            self._save_manifest()

    # -- reading ---------------------------------------------------------------------------
    def read(
        self, series_ids: Iterable[str], start: date | None = None, end: date | None = None
    ) -> pd.DataFrame:
        """Cached rows of ``series_ids`` within start..end, in one multi-threaded scan."""
        paths = [str(p) for sid in dict.fromkeys(series_ids) if (p := self._path(sid)).exists()]
        if not paths:
            return empty_rows().assign(series_id=pd.Series(dtype="object"))
        dataset = ds.dataset(paths, format="parquet", schema=_SCHEMA)
        flt = None
        if start is not None:
            flt = ds.field("time") >= pa.scalar(pd.Timestamp(start), type=pa.timestamp("us"))
        if end is not None:
            upper = ds.field("time") <= pa.scalar(pd.Timestamp(end), type=pa.timestamp("us"))
            flt = upper if flt is None else (flt & upper)
        # Text columns arrive as categories: a few hundred distinct values over a million
        # rows, so grouping and comparing them stays fast.
        return dataset.to_table(filter=flt).to_pandas(strings_to_categorical=True)

    def fetched_at(self, series_ids: Iterable[str]) -> tuple[str, str] | None:
        """Oldest sync time and newest fetch time among ``series_ids`` (for provenance)."""
        entries = [e for sid in series_ids if (e := self.entry(sid))]
        if not entries:
            return None
        oldest = min(e.get("synced_at") or e["fetches"][0][2] for e in entries)
        newest = max(f[2] for e in entries for f in e["fetches"])
        return oldest, newest
