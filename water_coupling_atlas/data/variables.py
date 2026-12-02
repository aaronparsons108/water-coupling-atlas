"""Daily variables: from cached values to one number per site, variable and day.

For each variable, in this order (the published study's steps, plus v2's cleaning):

1. the values of the variable's codes in the selected series (primary only, or all)
2. drop days USGS has no value for; the legacy sentinels -999999 and -99999 count as none
3. cleaning rules: approval (any, or approved only); censored values, which USGS flags
   LESSTHAN (the value is the reporting limit) or GREATERTHAN (keep as reported, halve
   the "<" ones, or drop both); estimated values (keep or drop)
4. convert to the variable's unit (loads -> concentration with that day's streamflow)
5. the variable's plausible range, if it has one (dissolved oxygen 0-25 mg/L in the study)
6. combine every code and series on the same day by their mean (the study's rule)

Every value left out is counted by reason for each site, so the app can always say why a
site has fewer days than USGS lists.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd

from ..usgs.discovery import Variable
from .cache import DailyCache
from .units import STREAMFLOW, UnitPlan

PRESETS = Path(__file__).resolve().parent.parent / "resources" / "variables.json"

# Why a value was left out, in the order the rules are applied (a value counts once).
REASONS = (
    "no_value",
    "provisional",
    "censored",
    "estimated",
    "no_flow",
    "flow_not_positive",
    "out_of_range",
)


@dataclass(frozen=True)
class CleaningRules:
    approval: Literal["any", "approved"] = "any"
    censored: Literal["keep", "half", "drop"] = "keep"
    estimated: Literal["keep", "drop"] = "keep"
    sentinels: tuple[float, ...] = (-999999.0, -99999.0)

    def to_dict(self) -> dict:
        return {
            "approval": self.approval,
            "censored": self.censored,
            "estimated": self.estimated,
            "sentinels": list(self.sentinels),
        }


def _flags(qualifier: pd.Series, *flags: str) -> list[np.ndarray]:
    """For each flag, does the row's comma-separated qualifier list (``"ESTIMATED,ICE"``)
    contain it. Worked out once per distinct list (there are only a few dozen)."""
    codes, uniques = pd.factorize(qualifier)  # no value -> code -1 -> the trailing False
    sets = [{f.strip() for f in str(u).split(",")} for u in uniques]
    return [np.array([flag in s for s in sets] + [False], dtype=bool)[codes] for flag in flags]


_DAY_OFFSET = 100_000  # days before 1970 stay positive (back to the 1690s)
_DAY_BITS = 20


def daily_mean(site: pd.Series, time: pd.Series, value: pd.Series) -> pd.DataFrame:
    """Mean ``value`` per (site, day) -> site_id, time, value.

    Grouping by one integer per site-day is several times faster than grouping by a
    category and a timestamp, and it is still pandas' own (compensated) mean.
    """
    site = site.astype("category")
    codes = site.cat.codes.to_numpy().astype(np.int64)
    days = time.to_numpy().astype("datetime64[D]").astype(np.int64) + _DAY_OFFSET
    key = (codes << _DAY_BITS) | days
    means = pd.Series(value.to_numpy(dtype=float)).groupby(key).mean()
    k = means.index.to_numpy()
    return pd.DataFrame(
        {
            "site_id": pd.Categorical.from_codes(k >> _DAY_BITS, categories=site.cat.categories),
            "time": ((k & ((1 << _DAY_BITS) - 1)) - _DAY_OFFSET)
            .astype("datetime64[D]")
            .astype("datetime64[us]"),
            "value": means.to_numpy(),
        }
    )


def flow_for_conversion(rows: pd.DataFrame) -> pd.Series:
    """Daily streamflow (ft3/s) per site for converting loads: the mean of the site's
    00060 series that day, whatever their qualifiers (as in the study)."""
    q = rows.loc[(rows["code"] == STREAMFLOW) & rows["value"].notna(), ["site_id", "time", "value"]]
    q = q.loc[~q["value"].isin([-999999.0, -99999.0])]
    d = daily_mean(q["site_id"], q["time"], q["value"])
    return d.set_index(["site_id", "time"])["value"]


def build_variable(
    rows: pd.DataFrame,
    variable: Variable,
    plan: UnitPlan,
    rules: CleaningRules,
    flow: pd.Series | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One variable's daily series and per-site report.

    ``rows``: cached values with columns site_id, code, series_id, time, value, approval,
    qualifier. Returns (daily: site_id, time, value) and (report: one row per site).
    """
    r = clean_rows(rows, variable, plan, rules, flow)
    daily = _combine(r)
    return daily, _report(r, daily)


def clean_rows(
    rows: pd.DataFrame,
    variable: Variable,
    plan: UnitPlan,
    rules: CleaningRules,
    flow: pd.Series | None = None,
) -> pd.DataFrame:
    """The variable's rows with values in its unit, and for each row whether it is kept
    (``kept``), why not (``reason``) and the flags it carries."""
    r = rows.loc[rows["code"].isin(plan.codes)].reset_index(drop=True)
    value = r["value"].astype("float64").to_numpy(copy=True)
    reason = np.full(len(r), None, dtype=object)

    def drop(mask, name: str) -> None:
        m = np.asarray(mask, dtype=bool) & (reason == None)  # noqa: E711
        reason[m] = name

    lessthan, greaterthan, estimated = _flags(
        r["qualifier"], "LESSTHAN", "GREATERTHAN", "ESTIMATED"
    )
    provisional = (r["approval"] == "Provisional").to_numpy(dtype=bool, na_value=False)

    drop(np.isnan(value) | np.isin(value, rules.sentinels), "no_value")
    if rules.approval == "approved":
        drop(provisional, "provisional")
    if rules.censored == "drop":
        drop(lessthan | greaterthan, "censored")
    elif rules.censored == "half":
        value = np.where(lessthan, value / 2.0, value)
    if rules.estimated == "drop":
        drop(estimated, "estimated")

    # Unit conversion, code by code.
    converted = np.full(len(r), np.nan)
    codes = r["code"].to_numpy()
    for code in plan.codes:
        m = codes == code
        if not m.any():
            continue
        conv = plan.conversions[code]
        if conv.kind == "load_to_concentration":
            q = None
            if flow is not None:
                keys = pd.MultiIndex.from_arrays([r.loc[m, "site_id"], r.loc[m, "time"]])
                q = flow.reindex(keys).to_numpy()
            if q is None:
                q = np.full(m.sum(), np.nan)
            drop(_where(m, np.isnan(q)), "no_flow")
            drop(_where(m, ~np.isnan(q) & (q <= 0)), "flow_not_positive")
            converted[m] = plan.convert(code, value[m], q)
        else:
            converted[m] = plan.convert(code, value[m])

    if variable.valid_range is not None:
        lo, hi = variable.valid_range
        with np.errstate(invalid="ignore"):
            outside = np.zeros(len(r), dtype=bool)
            if lo is not None:
                outside |= converted < lo
            if hi is not None:
                outside |= converted > hi
        drop(outside, "out_of_range")

    kept = reason == None  # noqa: E711
    return r.assign(
        value=converted,
        reason=reason,
        kept=kept,
        lessthan=lessthan | greaterthan,
        estimated=estimated,
        provisional=provisional,
    )


def _empty_daily() -> pd.DataFrame:
    return pd.DataFrame({"site_id": [], "time": pd.Series(dtype="datetime64[us]"), "value": []})


def _combine(r: pd.DataFrame) -> pd.DataFrame:
    """The kept values combined into one value per site and day (the mean of the codes
    and series that report that day)."""
    good = r.loc[r["kept"]]
    if good.empty:
        return _empty_daily()
    return daily_mean(good["site_id"], good["time"], good["value"])


CODE_COLUMNS = ["site_id", "code", "time", "value"]


def by_code(r: pd.DataFrame) -> pd.DataFrame:
    """Each code's own daily series (site_id, code, time, value), at the sites where the
    variable combines more than one code: what the site page shows to check a combined
    series (research figure 19). Elsewhere the combined series is the code's own."""
    good = r.loc[r["kept"], CODE_COLUMNS]
    if not good.empty:
        n = good.groupby("site_id", observed=True)["code"].nunique()
        good = good[good["site_id"].isin(n.index[n > 1])]
    if good.empty:
        return pd.DataFrame(columns=CODE_COLUMNS)
    key = good["site_id"].astype(str) + "|" + good["code"].astype(str)
    d = daily_mean(key, good["time"], good["value"])
    site_code = d["site_id"].astype(str).str.split("|", n=1, expand=True)
    return pd.DataFrame(
        {"site_id": site_code[0], "code": site_code[1], "time": d["time"], "value": d["value"]}
    )


def _where(mask: np.ndarray, sub: np.ndarray) -> np.ndarray:
    """Expand ``sub`` (one value per True in ``mask``) to the full length of ``mask``."""
    out = np.zeros(len(mask), dtype=bool)
    out[mask] = sub
    return out


DROPPED = [f"dropped_{r}" for r in REASONS]
FLAGGED = ["flagged_censored", "flagged_estimated", "flagged_provisional"]


def _report(r: pd.DataFrame, daily: pd.DataFrame) -> pd.DataFrame:
    """Per site: values in, values kept, days out, why values were dropped (``dropped_*``)
    and how many kept values carry a flag (``flagged_*``)."""
    if r.empty:
        return pd.DataFrame(columns=["site_id", "rows", "kept", "days", *FLAGGED, *DROPPED])
    g = r.groupby("site_id", observed=True)
    dropped = (
        r.loc[~r["kept"]].groupby(["site_id", "reason"], observed=True).size().unstack(fill_value=0)
        if (~r["kept"]).any()
        else pd.DataFrame(index=pd.Index([], name="site_id"))
    )
    dropped = dropped.reindex(columns=list(REASONS), fill_value=0)
    dropped.columns = DROPPED
    kept_rows = r.loc[r["kept"]]
    kept = kept_rows.groupby("site_id", observed=True)
    days = daily.groupby("site_id", observed=True)["time"]
    pairs = kept_rows[["site_id", "code"]].drop_duplicates().sort_values(["site_id", "code"])
    codes = (
        pairs.groupby("site_id", observed=True)["code"].agg(lambda c: ",".join(map(str, c)))
        if not pairs.empty
        else pd.Series()
    )
    report = pd.DataFrame(
        {
            "rows": g.size(),
            "kept": kept.size(),
            "days": days.size(),
            "first": days.min(),
            "last": days.max(),
            "codes": codes,
            "series": kept["series_id"].nunique(),
            "flagged_censored": kept["lessthan"].sum(),
            "flagged_estimated": kept["estimated"].sum(),
            "flagged_provisional": kept["provisional"].sum(),
        }
    ).join(dropped)
    counts = ["kept", "days", "series", *FLAGGED, *DROPPED]
    report[counts] = report[counts].fillna(0).astype(int)
    return report.rename_axis("site_id").reset_index()


@dataclass
class DailyData:
    """Every variable's daily series for a set of sites, and the per-site report."""

    daily: pd.DataFrame  # site_id, variable, time, value
    report: pd.DataFrame  # site_id, variable, rows, kept, days, reasons ...
    plans: dict[str, UnitPlan]
    codes: pd.DataFrame | None = None  # site_id, variable, code, time, value (see by_code)


def build_daily(
    cache: DailyCache,
    selected: pd.DataFrame,
    variables: list[Variable],
    plans: dict[str, UnitPlan],
    rules: CleaningRules,
    *,
    start: date | None = None,
    end: date | None = None,
) -> DailyData:
    """Daily series for ``variables`` from the cached values of the ``selected`` series
    (which must include streamflow at the sites when a variable converts loads)."""
    rows = cache.read(selected["series_id"], start, end)
    # Each row's site and code, looked up through its series (a category: ~400 values).
    meta = selected.drop_duplicates("series_id").set_index("series_id")
    series = rows["series_id"].astype("category")
    for col in ("site_id", "code"):
        per_category = meta[col].reindex(series.cat.categories.astype(str))
        labels = pd.Index(per_category.dropna().unique())
        codes = labels.get_indexer(per_category)[series.cat.codes.to_numpy()]
        rows[col] = pd.Categorical.from_codes(codes, categories=labels)
    return build_from_rows(rows[rows["site_id"].notna()], variables, plans, rules)


def build_from_rows(
    rows: pd.DataFrame,
    variables: list[Variable],
    plans: dict[str, UnitPlan],
    rules: CleaningRules,
) -> DailyData:
    """Daily series from rows shaped like the cache's (site_id, code, series_id, time,
    value, approval, qualifier), wherever they came from."""
    rows = rows.copy()
    for col in ("series_id", "site_id", "code"):  # categories: grouping 1M+ rows stays fast
        rows[col] = rows[col].astype("category")
    flow = None
    if any(plans[v.key].needs_flow for v in variables):
        flow = flow_for_conversion(rows)
    dailies, reports, codes = [], [], []
    for v in variables:
        r = clean_rows(rows, v, plans[v.key], rules, flow)
        d = _combine(r)
        dailies.append(d.assign(variable=v.key))
        reports.append(_report(r, d).assign(variable=v.key))
        codes.append(by_code(r).assign(variable=v.key))
    daily = pd.concat(dailies, ignore_index=True)[["site_id", "variable", "time", "value"]]
    report = pd.concat(reports, ignore_index=True)
    per_code = pd.concat(codes, ignore_index=True)[["site_id", "variable", *CODE_COLUMNS[1:]]]
    per_code = per_code.astype(
        {"site_id": str, "variable": str, "code": str, "time": "datetime64[us]", "value": float}
    )
    return DailyData(daily, report, plans, per_code)


# -- presets ------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def presets() -> dict[str, dict]:
    """Ready-made variables (resources/variables.json), keyed by variable key."""
    raw = json.loads(PRESETS.read_text(encoding="utf-8"))
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def preset_variable(key: str) -> Variable:
    p = presets()[key]
    rng = p.get("valid_range")
    return Variable(key, p["label"], tuple(p["codes"]), tuple(rng) if rng else None)
