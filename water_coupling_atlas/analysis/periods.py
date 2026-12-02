"""Periods: which days of the study window a metric uses.

The 17 standard periods are the research's (nitro/season_defs.py): the full record, the
four meteorological seasons (spring = March-May, summer = June-August, fall =
September-November, winter = December-February) and the twelve calendar months. A season
or month means *every* day of those months across the window: "winter" is every
December, January and February day, not single winters. Custom periods add a date range.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


@dataclass(frozen=True)
class Period:
    key: str
    label: str
    kind: str  # "full", "season", "month" or "custom"
    months: frozenset[int] | None = None  # None: every month
    start: date | None = None  # custom periods only
    end: date | None = None

    def mask(self, times: pd.DatetimeIndex | pd.Series) -> np.ndarray:
        """Which of ``times`` fall in the period."""
        t = pd.DatetimeIndex(times)
        keep = np.ones(len(t), dtype=bool)
        if self.months is not None:
            keep &= np.isin(t.month, list(self.months))
        if self.start is not None:
            keep &= t >= pd.Timestamp(self.start)
        if self.end is not None:
            keep &= t <= pd.Timestamp(self.end)
        return keep

    def days_in(self, start: date, end: date) -> int:
        """Calendar days of the period inside start..end (for coverage)."""
        return int(self.mask(pd.date_range(start, end, freq="D")).sum())

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "months": sorted(self.months) if self.months else None,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
        }


FULL = Period("full", "Full record", "full")
SEASONS = (
    Period("spring", "Spring (Mar-May)", "season", frozenset({3, 4, 5})),
    Period("summer", "Summer (Jun-Aug)", "season", frozenset({6, 7, 8})),
    Period("fall", "Fall (Sep-Nov)", "season", frozenset({9, 10, 11})),
    Period("winter", "Winter (Dec-Feb)", "season", frozenset({12, 1, 2})),
)
MONTHS = tuple(
    Period(name.lower(), name, "month", frozenset({i + 1})) for i, name in enumerate(MONTH_NAMES)
)
STANDARD = (FULL, *SEASONS, *MONTHS)
BY_KEY = {p.key: p for p in STANDARD}


def custom(start: date, end: date, months: frozenset[int] | None = None) -> Period:
    """A date range, optionally limited to some months (e.g. summers 2015-2020)."""
    if start > end:
        raise ValueError("start must be on or before end")
    key = f"custom:{start.isoformat()}..{end.isoformat()}"
    label = f"{start:%Y-%m-%d} to {end:%Y-%m-%d}"
    if months:
        key += ":" + ",".join(str(m) for m in sorted(months))
        label += " (" + ", ".join(MONTH_NAMES[m - 1][:3] for m in sorted(months)) + ")"
    return Period(key, label, "custom", frozenset(months) if months else None, start, end)
