"""Per-dataset daily-table loading and memoized metric recompute.

Every dataset's daily tables are Parquet files of (site_no, datetime, value),
one per parameter group, written by the download step under
``datasets_store/<slug>/``. A dataset with no tables has no metrics, and the
explorer says so rather than showing numbers from somewhere else.

Both memoized layers are keyed on a fingerprint of the underlying files
(path, size, mtime), so rebuilding a Parquet table in another process is picked
up on the next request rather than silently serving stale metrics until the
server restarts.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd
from django.conf import settings


from .metrics import compute_group_metrics

def daily_paths(dataset) -> list[Path]:
    """Every Parquet file this dataset's metrics are derived from."""
    return [dataset.daily_parquet(g.position) for g in dataset.groups_ordered()]


def dataset_daily_available(dataset) -> bool:
    """Do usable daily tables exist for this dataset?

    A group that downloaded nothing still writes an empty Parquet file. Treating
    that as "available" would put the explorer in recompute mode with silently
    blank metrics, so a zero-byte-of-rows table counts as unavailable.
    """
    paths = daily_paths(dataset)
    if not paths or not all(p.is_file() for p in paths):
        return False
    return any(_parquet_rows(str(p), _stamp(p)) > 0 for p in paths)


def _stamp(path: Path) -> tuple[int, int]:
    """(size, mtime_ns) fingerprint; changes whenever the file is rewritten."""
    try:
        st = path.stat()
    except OSError:
        return (-1, -1)
    return (st.st_size, st.st_mtime_ns)


def _fingerprint(dataset) -> tuple:
    return tuple((str(p), _stamp(p)) for p in daily_paths(dataset))


@lru_cache(maxsize=32)
def _parquet_rows(path: str, stamp: tuple) -> int:
    """Row count of a Parquet file, memoized against its fingerprint."""
    del stamp  # part of the cache key only
    try:
        import pyarrow.parquet as pq

        return int(pq.ParquetFile(path).metadata.num_rows)
    except Exception:
        try:
            return int(len(pd.read_parquet(path, columns=["site_no"])))
        except Exception:
            return 0


@lru_cache(maxsize=8)
def _load_daily_cached(slug: str, fingerprint: tuple) -> dict[int, pd.DataFrame]:
    del fingerprint  # part of the cache key only
    from datasets.models import Dataset

    dataset = Dataset.objects.get(slug=slug)
    out: dict[int, pd.DataFrame] = {}
    for g in dataset.groups_ordered():
        df = pd.read_parquet(dataset.daily_parquet(g.position))
        df["site_no"] = df["site_no"].astype(str)
        df["datetime"] = pd.to_datetime(df["datetime"])
        out[g.position] = df
    return out


@lru_cache(maxsize=64)
def _compute_metrics_cached(
    slug: str,
    fingerprint: tuple,
    gates_key: str,
    start: str | None,
    end: str | None,
    months: tuple[int, ...] | None,
    min_paired_days: int,
) -> pd.DataFrame:
    import json

    daily = _load_daily_cached(slug, fingerprint)
    return compute_group_metrics(
        daily,
        pairing_gates=json.loads(gates_key),
        start=start,
        end=end,
        months=set(months) if months else None,
        min_paired_days=min_paired_days,
    )


def compute_metrics(
    dataset,
    *,
    start: str | None = None,
    end: str | None = None,
    months=None,
    min_paired_days: int = 30,
) -> pd.DataFrame:
    """Recompute per-site metrics for a dataset (memoized). Returns a copy."""
    import json

    months_key = tuple(sorted(months)) if months else None
    return _compute_metrics_cached(
        dataset.slug,
        _fingerprint(dataset),
        json.dumps(dataset.pairing_gates or {}, sort_keys=True),
        start,
        end,
        months_key,
        int(min_paired_days),
    ).copy()


def clear_memo() -> None:
    _compute_metrics_cached.cache_clear()
    _load_daily_cached.cache_clear()
    _parquet_rows.cache_clear()
