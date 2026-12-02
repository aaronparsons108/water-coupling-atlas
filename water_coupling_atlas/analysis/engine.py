"""The analysis engine: one tidy results table per study.

Input: each site's daily value per variable (from ``data.variables.build_daily``).
Output: one row per (period, site, metric, response, driver, lag) with the value, the
number of days behind it, and, when the value is missing, the reason.

Per variable (``response`` = the variable, ``driver`` = ""):
    median, mean      of the daily values in the period
    days              days with a value
    coverage          days / calendar days of the period in the study window

Per ordered pair (response R, driver D), on the days both have a value:
    paired_days
    mi                k-NN mutual information, nats (D as X, R as y: the research's I(Q;C))
    nmi               bias-corrected normalized MI U(R|D) in [0, 1] (the default)
    nmi_i, nmi_h      the bias-corrected MI and the entropy of R behind it, nats
    nmi_null, nmi_p   mean MI of the 100 shuffles that was subtracted; permutation p-value
    nmi_fd            uncorrected Freedman-Diaconis U(R|D) (comparison only), with
    nmi_fd_i, nmi_fd_h

Every ordering is computed (R|D and D|R), so the app can swap the response in one click,
and driver-vs-driver pairs come for free. A lag of L days pairs the response on day t with
the driver on day t - L (the driver leads); periods select days by the response's date.

Reasons: no_data, too_few_paired_days (fewer than 30 paired days), constant_series.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from ..usgs.locations import site_number
from . import mi as mi_mod
from . import nmi as nmi_mod
from .periods import STANDARD, Period

SINGLE_METRICS = ("median", "mean", "days", "coverage")
PAIR_METRICS = (
    "paired_days",
    "mi",
    "nmi",
    "nmi_i",
    "nmi_h",
    "nmi_null",
    "nmi_p",
    "nmi_fd",
    "nmi_fd_i",
    "nmi_fd_h",
)
COLUMNS = ["period", "site_id", "metric", "response", "driver", "lag", "value", "n", "reason"]


class Cancelled(Exception):
    """The user stopped the build."""


@dataclass(frozen=True)
class EngineSettings:
    min_paired_days: int = mi_mod.MIN_PAIRED_DAYS
    # Seasons and months only; None = the same as min_paired_days. The published season
    # and month tables used 15 (nitro/seasonal_site_analysis.py), the full record 30.
    min_paired_days_seasons_months: int | None = None
    neighbors: int = mi_mod.NEIGHBORS
    random_state: int = mi_mod.RANDOM_STATE
    bins: int = nmi_mod.BINS
    permutations: int = nmi_mod.PERMUTATIONS
    # The research returned 0.0 for MI when a series is constant; v2 says why it's empty.
    constant_series: str = "nan"  # or "zero" (the published study's behaviour)
    uncorrected_nmi: bool = True

    def to_dict(self) -> dict:
        return asdict(self) | {
            "mi_estimator": "sklearn mutual_info_regression (k-NN), driver as X",
            "nmi_estimator": "equal-count bins + permutation-null debias, seed md5(site)",
        }

    def minimum(self, period: Period) -> int:
        """Paired days needed for MI and normalized MI in ``period``."""
        if period.kind in ("season", "month") and self.min_paired_days_seasons_months:
            return self.min_paired_days_seasons_months
        return self.min_paired_days


# The published study's choices, for parity: constant series score 0, and seasons
# and months needed 15 paired days.
STUDY_SETTINGS = EngineSettings(constant_series="zero", min_paired_days_seasons_months=15)


@dataclass
class Results:
    table: pd.DataFrame  # COLUMNS
    settings: EngineSettings
    periods: list[Period]
    lags: list[int]
    variables: list[str]
    window: tuple[date, date]
    seconds: float = 0.0
    workers: int = 1
    notes: list[str] = field(default_factory=list)

    def value(
        self, period: str, site_id: str, metric: str, response: str, driver: str = "", lag: int = 0
    ) -> float:
        t = self.table
        row = t[
            (t.period == period)
            & (t.site_id == site_id)
            & (t.metric == metric)
            & (t.response == response)
            & (t.driver == driver)
            & (t.lag == lag)
        ]
        return float(row["value"].iloc[0]) if len(row) else float("nan")


def _row(period, site, metric, response, driver, lag, value, n, reason=None):
    return (period, site, metric, response, driver, lag, value, n, reason)


def site_rows(
    site_id: str,
    frame: pd.DataFrame,
    variables: list[str],
    periods: list[Period],
    lags: list[int],
    window: tuple[date, date],
    settings: EngineSettings,
    period_days: dict[str, int],
) -> list[tuple]:
    """Every metric for one site. ``frame``: daily values indexed by date, one column
    per variable (NaN where a variable has no value that day)."""
    rows: list[tuple] = []
    seed = nmi_mod.site_seed(site_number(site_id))
    zero = settings.constant_series == "zero"
    times = frame.index
    values = {v: frame[v].to_numpy(dtype=float) for v in variables}
    # The driver's value L days before each date, per (driver, lag): built once per site.
    lagged = {
        (d, lag): frame[d].reindex(times - pd.Timedelta(days=lag)).to_numpy(dtype=float)
        for d in variables
        for lag in lags
        if lag
    }
    for period in periods:
        in_period = period.mask(times)
        for v in variables:
            vals = values[v][in_period]
            vals = vals[~np.isnan(vals)]
            n = len(vals)
            if n == 0:
                for m in ("median", "mean"):
                    rows.append(_row(period.key, site_id, m, v, "", 0, np.nan, 0, "no_data"))
            else:
                rows.append(
                    _row(period.key, site_id, "median", v, "", 0, float(np.median(vals)), n)
                )
                rows.append(_row(period.key, site_id, "mean", v, "", 0, float(np.mean(vals)), n))
            rows.append(_row(period.key, site_id, "days", v, "", 0, float(n), n))
            total = period_days[period.key]
            rows.append(
                _row(period.key, site_id, "coverage", v, "", 0, n / total if total else np.nan, n)
            )
        for lag in lags:
            for r in variables:
                for d in variables:
                    if r == d:
                        continue
                    y = values[r][in_period]
                    x = (lagged[(d, lag)] if lag else values[d])[in_period]
                    ok = ~np.isnan(y) & ~np.isnan(x)
                    rows.extend(
                        _pair_rows(y[ok], x[ok], period, site_id, r, d, lag, seed, zero, settings)
                    )
    return rows


def _pair_rows(y, x, period, site_id, r, d, lag, seed, zero, settings):
    """Metrics for response values ``y`` and driver values ``x`` (paired, finite)."""
    n = len(y)
    key = period.key
    out = [_row(key, site_id, "paired_days", r, d, lag, float(n), n)]
    names = [m for m in PAIR_METRICS[1:] if settings.uncorrected_nmi or not m.startswith("nmi_fd")]
    if n < max(2, settings.minimum(period)):
        out += [_row(key, site_id, m, r, d, lag, np.nan, n, "too_few_paired_days") for m in names]
        return out
    constant = mi_mod.is_constant(x) or mi_mod.is_constant(y)
    if constant and not zero:
        out += [_row(key, site_id, m, r, d, lag, np.nan, n, "constant_series") for m in names]
        return out
    value, reason = mi_mod.knn_mi(
        x,
        y,
        neighbors=settings.neighbors,
        random_state=settings.random_state,
        constant_as_zero=zero,
    )
    out.append(_row(key, site_id, "mi", r, d, lag, value, n, reason))
    adj = nmi_mod.adjusted(y, x, seed=seed, bins=settings.bins, permutations=settings.permutations)
    out += [
        _row(key, site_id, "nmi", r, d, lag, adj.u, n, adj.reason),
        _row(key, site_id, "nmi_i", r, d, lag, adj.i, n),
        _row(key, site_id, "nmi_h", r, d, lag, adj.h, n),
        _row(key, site_id, "nmi_null", r, d, lag, adj.null, n),
        _row(key, site_id, "nmi_p", r, d, lag, adj.p, n),
    ]
    if settings.uncorrected_nmi:
        fd = nmi_mod.uncorrected(y, x)
        out += [
            _row(key, site_id, "nmi_fd", r, d, lag, fd.u, n, fd.reason),
            _row(key, site_id, "nmi_fd_i", r, d, lag, fd.i, n),
            _row(key, site_id, "nmi_fd_h", r, d, lag, fd.h, n),
        ]
    return out


def _site_frames(daily: pd.DataFrame, variables: list[str]) -> Iterable[tuple[str, pd.DataFrame]]:
    """``daily`` long (site_id, variable, time, value) -> per-site wide frames."""
    d = daily[daily["variable"].isin(variables)]
    for site, g in d.groupby("site_id", observed=True, sort=True):
        wide = g.pivot_table(index="time", columns="variable", values="value", observed=True)
        wide = wide.reindex(columns=variables).sort_index()
        wide.columns = [str(c) for c in wide.columns]
        yield str(site), wide


def default_workers() -> int:
    return max(1, min(8, (os.cpu_count() or 2) - 1))


def compute(
    daily: pd.DataFrame,
    variables: list[str],
    window: tuple[date, date],
    *,
    periods: Iterable[Period] = STANDARD,
    lags: Iterable[int] = (0,),
    settings: EngineSettings = EngineSettings(),
    workers: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> Results:
    """Every metric for every site, period, ordering and lag.

    ``workers``: processes to use (default: CPUs - 1, at most 8); 1 runs in this process.
    Results don't depend on the number of workers or the order sites finish in.
    ``cancel``: when set, stops between sites and raises :class:`Cancelled`.
    """
    import time

    started = time.perf_counter()
    periods = list(periods)
    lags = sorted({int(lag) for lag in lags})
    period_days = {p.key: p.days_in(*window) for p in periods}
    frames = list(_site_frames(daily, variables))
    workers = default_workers() if workers is None else max(1, workers)
    workers = min(workers, max(1, len(frames)))
    args = (variables, periods, lags, window, settings, period_days)
    rows: list[tuple] = []
    stopped = lambda: cancel is not None and cancel.is_set()  # noqa: E731
    if workers == 1:
        for i, (site, frame) in enumerate(frames):
            if stopped():
                raise Cancelled
            rows += site_rows(site, frame, *args)
            if progress:
                progress(i + 1, len(frames))
    else:
        pool = ProcessPoolExecutor(max_workers=workers)
        try:
            futures = [pool.submit(site_rows, site, frame, *args) for site, frame in frames]
            for i, fut in enumerate(as_completed(futures)):
                if stopped():
                    raise Cancelled
                rows += fut.result()
                if progress:
                    progress(i + 1, len(frames))
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)  # don't wait for queued sites
            raise
        pool.shutdown(wait=True)
    table = pd.DataFrame(rows, columns=COLUMNS)
    table = table.sort_values(
        ["period", "site_id", "metric", "response", "driver", "lag"], kind="stable"
    ).reset_index(drop=True)
    for col in ("period", "site_id", "metric", "response", "driver"):
        table[col] = table[col].astype("category")
    table["n"] = table["n"].astype("int32")
    table["lag"] = table["lag"].astype("int16")
    return Results(
        table=table,
        settings=settings,
        periods=periods,
        lags=lags,
        variables=list(variables),
        window=window,
        seconds=time.perf_counter() - started,
        workers=workers,
    )
