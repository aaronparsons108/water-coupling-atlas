"""Which sites measure every variable of a study: the live count behind the study builder.

A *variable* is one or more parameter codes treated as one quantity: the six nitrate +
nitrite codes make "Nitrate + nitrite". A site qualifies when, for every variable, it has
at least one daily series of the chosen statistic (daily mean by default) whose period of
record overlaps the study window, and it passes the area and site-type filters.

That is the published study's rule (``qualifying_site_nos``: some data for each variable
in the window, not necessarily on the same days). Because it admits sites whose records
never overlap, discovery also reports each site's **record overlap**: the days on which a
series of every variable exists. Paired days after download can only be fewer, so a
minimum overlap is a safe way to skip sites that cannot produce a result.

Series that USGS lists without begin/end dates are skipped: they return no data (checked
2026-12-02 for every such nitrate series at the study's sites).

Filter counts are *facets*: the count on each region, state, site-type and overlap button
is how many sites would qualify with that button chosen and every other filter as it is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from itertools import groupby

import numpy as np
import pandas as pd

from .locations import SITE_GROUPS, LocationStore, site_number
from .regions import CONUS, HUC2_NAMES, STATES, STUDY_STATES
from .series import SeriesCatalog

# Buttons for "records overlap at least ...", in days.
OVERLAP_STEPS = (0, 30, 365, 5 * 365, 10 * 365)
# The published study dropped site numbers this long (its stand-in for wells).
STUDY_LONG_SITE_NUMBER = 15
NITRATE_CODES = ("99133", "00631", "00630", "91049", "91061", "83554")
_AREA_FILTERS = ("scope", "state", "huc2", "group", "rule")


@dataclass(frozen=True)
class Variable:
    key: str
    label: str
    codes: tuple[str, ...]


@dataclass(frozen=True)
class Area:
    scope: str = "conus"  # "conus" (lower 48 + DC) or "all" (every site)
    states: tuple[str, ...] = ()  # postal codes; empty = no state filter
    huc2: tuple[str, ...] = ()  # two-digit regions; empty = no region filter


@dataclass(frozen=True)
class DiscoveryQuery:
    variables: tuple[Variable, ...]
    start: date | None = None
    end: date | None = None
    statistic_id: str = "00003"  # daily mean
    primary_only: bool = True
    area: Area = field(default_factory=Area)
    site_groups: tuple[str, ...] = ()  # empty = every site type
    min_overlap_days: int = 0
    # Drop 15+ digit site numbers, as the published study did. Off by default: v2 filters
    # wells by site type instead, which doesn't also drop streams with long numbers.
    study_site_number_rule: bool = False


@dataclass
class VariableSummary:
    key: str
    label: str
    codes: tuple[str, ...]
    sites: int  # sites in the area with this variable in the window
    sites_by_code: dict[str, int]
    missing_only: int  # sites in the area with every other variable but not this one

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "codes": list(self.codes),
            "sites": self.sites,
            "sites_by_code": self.sites_by_code,
            "missing_only": self.missing_only,
        }


@dataclass
class DiscoveryResult:
    query: DiscoveryQuery
    sites: pd.DataFrame  # one row per qualifying site
    site_variables: dict[str, pd.DataFrame]  # per variable, per site: codes, series, first, last
    variables: list[VariableSummary]
    facets: dict[str, dict[str, int]]
    notes: list[str]
    bottleneck: str | None
    undated_only: int  # sites in the area that qualify only through undated series
    series_info: dict[str, dict]

    @property
    def count(self) -> int:
        return len(self.sites)


def published_study_query() -> DiscoveryQuery:
    """The site rule of the published nitrate study (vault: Methods - Exact Rules §4).

    Every nitrate series column was averaged, primary or not; the 48 states were queried
    one by one (no DC, Alaska or Hawaii); 15+ digit site numbers were dropped.
    """
    return DiscoveryQuery(
        variables=(
            Variable("nitrate", "Nitrate + nitrite", NITRATE_CODES),
            Variable("streamflow", "Streamflow", ("00060",)),
        ),
        start=date(2008, 1, 1),
        end=date(2026, 2, 26),
        primary_only=False,
        area=Area(scope="conus", states=STUDY_STATES),
        study_site_number_rule=True,
    )


# -- record overlap -----------------------------------------------------------------------
def _union(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge inclusive day intervals; touching ones (end + 1 == begin) join."""
    merged: list[tuple[int, int]] = []
    for b, e in sorted(intervals):
        if merged and b <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((b, e))
    return merged


def _intersect(a: list[tuple[int, int]], b: list[tuple[int, int]]) -> list[tuple[int, int]]:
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


def record_overlap(series: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Per site: the days on which a series of every variable in ``keys`` exists.

    ``series`` has columns site_id, var, begin, end (already clipped to the window).
    Returns overlap_days, overlap_first, overlap_last, indexed by site_id.
    """
    columns = ["overlap_days", "overlap_first", "overlap_last"]
    if series.empty:
        return pd.DataFrame(columns=columns, index=pd.Index([], name="site_id"))
    epoch = np.datetime64("1970-01-01", "D")
    df = pd.DataFrame(
        {
            "site_id": series["site_id"].to_numpy(),
            "var": series["var"].to_numpy(),
            "b": (series["begin"].to_numpy().astype("datetime64[D]") - epoch).astype(int),
            "e": (series["end"].to_numpy().astype("datetime64[D]") - epoch).astype(int),
        }
    ).sort_values(["site_id", "var"])
    rows = []
    for site, site_rows in groupby(df.itertuples(index=False), key=lambda r: r.site_id):
        per_var: dict[str, list[tuple[int, int]]] = {}
        for r in site_rows:
            per_var.setdefault(r.var, []).append((r.b, r.e))
        common: list[tuple[int, int]] | None = None
        for key in keys:
            spans = _union(per_var.get(key, []))
            common = spans if common is None else _intersect(common, spans)
        common = common or []
        days = sum(e - b + 1 for b, e in common)
        rows.append(
            (site, days, common[0][0] if common else None, common[-1][1] if common else None)
        )
    out = pd.DataFrame(rows, columns=["site_id", "overlap_days", "first", "last"])
    out["overlap_first"] = pd.to_datetime(out.pop("first"), unit="D", errors="coerce")
    out["overlap_last"] = pd.to_datetime(out.pop("last"), unit="D", errors="coerce")
    return out.set_index("site_id")[columns]


# -- discovery ----------------------------------------------------------------------------
def _tagged_series(query: DiscoveryQuery, series: pd.DataFrame) -> pd.DataFrame:
    """Series of the chosen statistic, each tagged with its variable (``var``)."""
    s = series.loc[series["statistic_id"] == query.statistic_id]
    if query.primary_only:
        s = s.loc[s["primary"].astype(bool)]
    frames = [s.loc[s["code"].isin(v.codes)].assign(var=v.key) for v in query.variables]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return s.iloc[0:0].assign(var=pd.Series(dtype="object"))
    return pd.concat(frames, ignore_index=True)


def _in_window(query: DiscoveryQuery, s: pd.DataFrame) -> pd.DataFrame:
    """Dated series that overlap the window, with begin/end clipped to it."""
    s = s[s["begin"].notna() & s["end"].notna()]
    if query.start is not None:
        start = pd.Timestamp(query.start)
        s = s[s["end"] >= start]
        s = s.assign(begin=s["begin"].clip(lower=start))
    if query.end is not None:
        end = pd.Timestamp(query.end)
        s = s[s["begin"] <= end]
        s = s.assign(end=s["end"].clip(upper=end))
    return s


def _has_matrix(s: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Boolean site x variable table: does the site have that variable."""
    if s.empty:
        return pd.DataFrame(columns=keys, index=pd.Index([], name="site_id"), dtype=bool)
    has = s.groupby(["site_id", "var"]).size().unstack(fill_value=0) > 0
    return has.reindex(columns=keys, fill_value=False).astype(bool)


def _with_locations(sites: pd.Index, locations: LocationStore) -> pd.DataFrame:
    loc = locations.lookup(sites)
    frame = pd.DataFrame(index=sites).join(loc.drop(columns="site_id", errors="ignore"))
    frame["group"] = frame["group"].fillna("other")
    frame["conus"] = frame["conus"].fillna(False).astype(bool)
    return frame


def _area_masks(frame: pd.DataFrame, query: DiscoveryQuery) -> dict[str, pd.Series]:
    """One boolean mask per area/site filter over ``frame`` (which has location columns)."""
    true = pd.Series(True, index=frame.index)
    area = query.area
    rule = true
    if query.study_site_number_rule:
        lengths = pd.Series([len(site_number(s)) for s in frame.index], index=frame.index)
        rule = lengths < STUDY_LONG_SITE_NUMBER
    return {
        "scope": frame["conus"] if area.scope == "conus" else true,
        "state": frame["state"].isin(area.states) if area.states else true,
        "huc2": frame["huc2"].isin(area.huc2) if area.huc2 else true,
        "group": frame["group"].isin(query.site_groups) if query.site_groups else true,
        "rule": rule,
    }


def _combine(masks: dict[str, pd.Series], base: pd.Series, skip: tuple[str, ...] = ()):
    out = base.copy()
    for name, mask in masks.items():
        if name not in skip:
            out &= mask
    return out


def discover(
    query: DiscoveryQuery,
    series_catalog: SeriesCatalog,
    locations: LocationStore,
    *,
    refresh: bool = False,
) -> DiscoveryResult:
    keys = [v.key for v in query.variables]
    codes = [c for v in query.variables for c in v.codes]
    series, series_info = series_catalog.for_codes(codes, refresh=refresh)

    tagged = _tagged_series(query, series)
    windowed = _in_window(query, tagged)
    has = _has_matrix(windowed, keys)

    # Location details for every site involved, so per-variable counts respect the area.
    # (Kept apart from `has`, so a variable key can never collide with a location column.)
    has_all = has.all(axis=1)
    overlap = record_overlap(windowed[windowed["site_id"].isin(has.index[has_all])], keys)
    table = _with_locations(has.index, locations).join(overlap)

    masks = _area_masks(table, query)
    masks["overlap"] = table["overlap_days"].fillna(-1).astype(int) >= query.min_overlap_days
    qualifying = _combine(masks, has_all)
    in_area = _combine(masks, pd.Series(True, index=table.index), skip=("overlap",))

    overlap_days = table["overlap_days"].fillna(-1).astype(int)
    facets = {
        "scope": {
            "conus": int((_combine(masks, has_all, ("scope",)) & table["conus"]).sum()),
            "all": int(_combine(masks, has_all, ("scope",)).sum()),
        },
        "state": _counts(table.loc[_combine(masks, has_all, ("state",)), "state"]),
        "huc2": _counts(table.loc[_combine(masks, has_all, ("huc2",)), "huc2"]),
        "group": _counts(table.loc[_combine(masks, has_all, ("group",)), "group"]),
        "overlap": {
            str(step): int((_combine(masks, has_all, ("overlap",)) & (overlap_days >= step)).sum())
            for step in OVERLAP_STEPS
        },
    }

    summaries = []
    area_rows = windowed[windowed["site_id"].isin(table.index[in_area])]
    for v in query.variables:
        others = [k for k in keys if k != v.key]
        missing_only = in_area & ~has[v.key]
        for k in others:
            missing_only &= has[k]
        by_code = area_rows[area_rows["var"] == v.key].groupby("code")["site_id"].nunique()
        summaries.append(
            VariableSummary(
                key=v.key,
                label=v.label,
                codes=tuple(v.codes),
                sites=int((in_area & has[v.key]).sum()),
                sites_by_code={c: int(by_code.get(c, 0)) for c in v.codes},
                missing_only=int(missing_only.sum()) if others else 0,
            )
        )

    sites = _site_rows(table[qualifying])
    site_variables = _site_variables(windowed[windowed["site_id"].isin(sites["site_id"])], keys)
    bottleneck = (
        min(summaries, key=lambda s: (s.sites, -s.missing_only)).key if len(keys) > 1 else None
    )
    undated_only = _undated_only(query, tagged, has, keys, locations)
    result = DiscoveryResult(
        query=query,
        sites=sites,
        site_variables=site_variables,
        variables=summaries,
        facets=facets,
        notes=[],
        bottleneck=bottleneck,
        undated_only=undated_only,
        series_info=series_info,
    )
    result.notes = _notes(result)
    return result


def _undated_only(query, tagged, has, keys, locations) -> int:
    """Sites in the area that would qualify only by counting series listed without dates."""
    undated = tagged[tagged["begin"].isna() | tagged["end"].isna()]
    if undated.empty:
        return 0
    extra = _has_matrix(undated, keys)
    idx = has.index.union(extra.index)
    dated = has.reindex(idx, fill_value=False)
    gained = (dated | extra.reindex(idx, fill_value=False)).all(axis=1) & ~dated.all(axis=1)
    if not gained.any():
        return 0
    frame = _with_locations(idx[gained], locations)
    in_area = _combine(_area_masks(frame, query), pd.Series(True, index=frame.index))
    return int(in_area.sum())


def _counts(values: pd.Series) -> dict[str, int]:
    counts = values.dropna().value_counts()
    return {str(k): int(n) for k, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))}


def _site_rows(q: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "site_id": q.index.to_numpy(),
            "site_number": [site_number(s) for s in q.index],
            **{
                col: q[col].to_numpy()
                for col in (
                    "name",
                    "state",
                    "county",
                    "huc",
                    "huc2",
                    "site_type",
                    "group",
                    "drainage_area",
                    "lon",
                    "lat",
                    "overlap_days",
                    "overlap_first",
                    "overlap_last",
                )
            },
        }
    )
    out["overlap_days"] = out["overlap_days"].fillna(0).astype(int)
    return out.sort_values("site_id").reset_index(drop=True)


def _site_variables(s: pd.DataFrame, keys: list[str]) -> dict[str, pd.DataFrame]:
    out = {}
    for key in keys:
        g = s[s["var"] == key].groupby("site_id")
        out[key] = pd.DataFrame(
            {
                "codes": g["code"].agg(lambda c: ",".join(sorted(set(c)))),
                "series": g["series_id"].nunique(),
                "first": g["begin"].min(),
                "last": g["end"].max(),
            }
        )
    return out


def _sites_have(n: int) -> str:
    return "1 site has" if n == 1 else f"{n:,} sites have"


def _window_words(query: DiscoveryQuery) -> str:
    if query.start and query.end:
        return f"between {query.start:%Y-%m-%d} and {query.end:%Y-%m-%d}"
    if query.start:
        return f"since {query.start:%Y-%m-%d}"
    if query.end:
        return f"up to {query.end:%Y-%m-%d}"
    return "at any time"


def _notes(r: DiscoveryResult) -> list[str]:
    """Plain-language sentences for the study builder, most important first."""
    labels = [v.label for v in r.query.variables]
    names = (
        " and ".join(labels) if len(labels) <= 2 else ", ".join(labels[:-1]) + f" and {labels[-1]}"
    )
    when = _window_words(r.query)
    notes = []
    if r.count == 1:
        notes.append(f"1 site measures {names} {when}.")
    elif r.count:
        notes.append(f"{r.count:,} sites measure {names} {when}.")
    else:
        notes.append(f"No site measures {names} {when} with these filters.")

    if r.bottleneck is not None:
        b = next(s for s in r.variables if s.key == r.bottleneck)
        most = max((s for s in r.variables if s.key != b.key), key=lambda s: s.sites)
        line = (
            f"{b.label} is the limiting variable: {_sites_have(b.sites)} it, "
            f"{most.sites:,} {'has' if most.sites == 1 else 'have'} "
            f"{most.label[0].lower() + most.label[1:]}."
        )
        empty = [c for c, k in b.sites_by_code.items() if k == 0]
        if empty and len(b.codes) > 1:
            line += f" None of them has {', '.join(empty)}."
        notes.append(line)

    if r.undated_only:
        k = r.undated_only
        notes.append(
            f"{k:,} more {'sites list' if k != 1 else 'site lists'} a series without dates. "
            "USGS returns no data for those, so they are left out."
        )

    stale = [c for c, info in r.series_info.items() if info.get("stale")]
    if stale:
        oldest = min(r.series_info[c]["fetched_at"] for c in stale)[:10]
        notes.append(
            f"USGS couldn't be reached, so the series lists for {', '.join(stale)} are from "
            f"{oldest}."
        )
    return notes


def options() -> dict:
    """The choices the filter buttons offer, with labels."""
    return {
        "scopes": [
            {"key": "conus", "label": "Lower 48 + DC"},
            {"key": "all", "label": "All sites (incl. Alaska, Hawaii, territories)"},
        ],
        "states": [
            {"key": postal, "label": name, "conus": postal in CONUS}
            for postal, name in sorted(STATES.values(), key=lambda pn: pn[1])
        ],
        "huc2": [{"key": k, "label": v} for k, v in HUC2_NAMES.items()],
        "site_groups": [{"key": k, "label": v} for k, v in SITE_GROUPS.items()],
        "overlap_steps": list(OVERLAP_STEPS),
        "statistics": [
            {"key": "00003", "label": "Daily mean"},
            {"key": "00001", "label": "Daily maximum"},
            {"key": "00002", "label": "Daily minimum"},
            {"key": "00008", "label": "Daily median"},
        ],
    }
