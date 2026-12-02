"""Which daily time series exist, per parameter code, nationwide.

One ``time-series-metadata`` request per code returns every daily series USGS has for it
(streamflow, the largest, has about 28,000). Discovery works from these tables. They are
cached on disk for a day, so after the first look the live site count in the study
builder costs no requests at all. If USGS can't be reached when a copy is stale, the old
copy is used and the result says so.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from .client import PageFull, UsgsError, WaterDataClient

SERIES_FIELDS = (
    "id,monitoring_location_id,parameter_code,statistic_id,computation_identifier,"
    "begin,end,primary,sublocation_identifier,web_description"
)
MAX_AGE = timedelta(hours=24)
COLUMNS = [
    "series_id",
    "site_id",
    "code",
    "statistic_id",
    "computation",
    "begin",
    "end",
    "primary",
    "sublocation",
    "description",
]


def local_dates(values: pd.Series) -> pd.Series:
    """Series ``begin``/``end`` -> local calendar dates (tz-naive, midnight).

    USGS writes them as local midnight expressed in UTC: ``2008-01-01 06:00:00+00:00`` is
    midnight in Central time. Adding 12 hours before dropping the time recovers the local
    date for every US time zone, from UTC-4 to Guam's UTC+10. Blank values stay NaT.
    """
    ts = pd.to_datetime(values, utc=True, errors="coerce", format="ISO8601")
    return (ts + pd.Timedelta(hours=12)).dt.tz_localize(None).dt.normalize()


def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """time-series-metadata rows -> the catalog's columns and types."""
    # An empty table goes through the same path, so its columns keep their real types
    # (an empty object-typed "primary" column would not work as a boolean filter).
    get = lambda col: raw[col] if col in raw.columns else pd.Series(None, index=raw.index)  # noqa: E731
    df = pd.DataFrame(
        {
            "series_id": get("id"),
            "site_id": get("monitoring_location_id"),
            "code": get("parameter_code").astype("string").str.zfill(5).astype("object"),
            "statistic_id": get("statistic_id"),
            "computation": get("computation_identifier"),
            "begin": local_dates(get("begin")),
            "end": local_dates(get("end")),
            "primary": get("primary").astype("string").str.lower().eq("primary").fillna(False),
            "sublocation": get("sublocation_identifier"),
            "description": get("web_description"),
        }
    )
    for col in ("statistic_id", "computation", "sublocation", "description"):
        df[col] = df[col].astype("object").where(df[col].notna(), None)
    df["primary"] = df["primary"].astype(bool)
    return df.reset_index(drop=True)


def fetch_series(client: WaterDataClient, code: str) -> pd.DataFrame:
    """Every daily series for ``code`` in the US: one CSV request, cursor JSON if huge."""
    params = {
        "parameter_code": code,
        "computation_period_identifier": "Daily",
        "properties": SERIES_FIELDS,
    }
    try:
        raw = client.items_csv("time-series-metadata", params)
    except PageFull:
        raw = pd.DataFrame(client.items_json("time-series-metadata", params))
    return normalize(raw)


@dataclass
class CodeSeries:
    table: pd.DataFrame
    fetched_at: datetime
    stale: bool = False  # older than max_age, kept because USGS could not be reached

    def info(self) -> dict:
        return {
            "fetched_at": self.fetched_at.isoformat(timespec="seconds"),
            "series": int(len(self.table)),
            "stale": self.stale,
        }


class SeriesCatalog:
    """Daily series metadata per parameter code: memory, then disk, then USGS."""

    def __init__(
        self,
        client: WaterDataClient | None,
        cache_dir: Path,
        *,
        max_age: timedelta = MAX_AGE,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._client = client
        self._dir = cache_dir
        self._max_age = max_age
        self._now = now
        self._memory: dict[str, CodeSeries] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._locks_lock = threading.Lock()

    def _lock_for(self, code: str) -> threading.Lock:
        with self._locks_lock:
            return self._locks.setdefault(code, threading.Lock())

    def _paths(self, code: str) -> tuple[Path, Path]:
        return self._dir / f"{code}.parquet", self._dir / f"{code}.json"

    def _read_disk(self, code: str) -> CodeSeries | None:
        table_path, meta_path = self._paths(code)
        if not (table_path.exists() and meta_path.exists()):
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return CodeSeries(pd.read_parquet(table_path), datetime.fromisoformat(meta["fetched_at"]))

    def _write_disk(self, code: str, entry: CodeSeries) -> None:
        table_path, meta_path = self._paths(code)
        self._dir.mkdir(parents=True, exist_ok=True)
        entry.table.to_parquet(table_path, index=False)
        meta_path.write_text(
            json.dumps({"fetched_at": entry.fetched_at.isoformat(), "series": len(entry.table)}),
            encoding="utf-8",
        )

    def _fresh(self, entry: CodeSeries | None) -> bool:
        return entry is not None and self._now() - entry.fetched_at < self._max_age

    def get(self, code: str, *, refresh: bool = False) -> CodeSeries:
        with self._lock_for(code):
            entry = self._memory.get(code) or self._read_disk(code)
            if not refresh and self._fresh(entry):
                self._memory[code] = entry
                return entry
            if self._client is None:
                if entry is None:
                    raise UsgsError(f"No series list for {code} and no connection to USGS.")
                entry.stale = True
                return entry
            try:
                table = fetch_series(self._client, code)
            except UsgsError:
                if entry is None:
                    raise
                entry.stale = True  # better a day-old list than none; the result says so
                self._memory[code] = entry
                return entry
            entry = CodeSeries(table, self._now())
            self._write_disk(code, entry)
            self._memory[code] = entry
            return entry

    def for_codes(
        self, codes: Iterable[str], *, refresh: bool = False
    ) -> tuple[pd.DataFrame, dict[str, dict]]:
        """All daily series for ``codes``, plus per-code fetch info for the result."""
        entries = {code: self.get(code, refresh=refresh) for code in dict.fromkeys(codes)}
        frames = [e.table for e in entries.values() if not e.table.empty]
        table = pd.concat(frames, ignore_index=True) if frames else normalize(pd.DataFrame())
        return table, {code: e.info() for code, e in entries.items()}
