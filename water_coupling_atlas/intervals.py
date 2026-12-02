"""Inclusive day intervals, as (first, last) pairs of day numbers.

Used for series records (discovery's record overlap) and for what the cache already holds.
Day numbers are ``date.toordinal()`` values; two intervals that touch (one ends the day
before the other starts) count as one.
"""

from __future__ import annotations

from datetime import date

Interval = tuple[int, int]


def day(d: date) -> int:
    return d.toordinal()


def to_date(n: int) -> date:
    return date.fromordinal(n)


def union(intervals: list[Interval]) -> list[Interval]:
    """Sorted, merged intervals; touching ones join."""
    merged: list[Interval] = []
    for b, e in sorted(intervals):
        if merged and b <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((b, e))
    return merged


def intersect(a: list[Interval], b: list[Interval]) -> list[Interval]:
    """Days in both. Both inputs must already be merged (see :func:`union`)."""
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if lo <= hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def subtract(want: Interval, have: list[Interval]) -> list[Interval]:
    """The parts of ``want`` not covered by ``have`` (which must be merged)."""
    out, start = [], want[0]
    for b, e in have:
        if e < start or b > want[1]:
            continue
        if b > start:
            out.append((start, b - 1))
        start = max(start, e + 1)
        if start > want[1]:
            return out
    if start <= want[1]:
        out.append((start, want[1]))
    return out


def length(intervals: list[Interval]) -> int:
    """Number of days covered (intervals must not overlap)."""
    return sum(e - b + 1 for b, e in intervals)
