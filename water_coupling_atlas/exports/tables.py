"""Tables for the screens and for CSV export, with how they were made written on top.

Every CSV starts with ``#`` lines: the study and period, the variables and their units,
the data rules, the estimator settings, when the USGS data was retrieved, and the app
version. pandas reads such a file with ``read_csv(path, comment="#")``; a spreadsheet
shows the lines as the first rows.
"""

from __future__ import annotations

import io

import numpy as np
import pandas as pd

from ..analysis.periods import BY_KEY

SITE_COLUMNS = [
    "site_id",
    "site_number",
    "name",
    "state",
    "county",
    "huc2",
    "huc",
    "site_type",
    "lat",
    "lon",
    "drainage_area",
]
VARIABLE_METRICS = ("median", "mean", "days", "coverage")
PAIR_METRICS = ("paired_days", "mi", "nmi", "nmi_p", "nmi_null", "nmi_fd")


def site_table(
    sites: pd.DataFrame,
    results: pd.DataFrame,
    *,
    period: str,
    response: str,
    variables: list[str],
    lag: int = 0,
) -> pd.DataFrame:
    """One row per site for one period: location, the USGS codes each variable uses
    there, each variable's median/days/coverage, and for each driver of ``response`` its
    paired days, MI and normalized MI (with the reason when a value is missing).

    Columns are ``codes_<variable>``, ``median_<variable>``, ``nmi_<driver>`` etc.
    """
    r = results[results["period"] == period]
    out = sites[[c for c in SITE_COLUMNS if c in sites.columns]].set_index("site_id")
    single = r[(r["driver"] == "") & r["metric"].isin(VARIABLE_METRICS)]
    wide = single.pivot_table(
        index="site_id",
        columns=["metric", "response"],
        values="value",
        observed=True,
        aggfunc="first",
    )
    by_site = sites.set_index("site_id")
    for v in variables:  # research figure 21: which codes each site has
        if f"{v}__codes" in by_site.columns:
            out[f"codes_{v}"] = by_site[f"{v}__codes"].reindex(out.index)
    for v in variables:
        for m in VARIABLE_METRICS:
            col = (m, v)
            out[f"{m}_{v}"] = wide[col].reindex(out.index) if col in wide.columns else np.nan
    pairs = r[
        (r["response"] == response)
        & (r["driver"] != "")
        & (r["lag"] == lag)
        & r["metric"].isin(PAIR_METRICS)
    ]
    pw = pairs.pivot_table(
        index="site_id",
        columns=["metric", "driver"],
        values="value",
        observed=True,
        aggfunc="first",
    )
    nmi_rows = pairs[pairs["metric"] == "nmi"]
    reasons = (
        nmi_rows.set_index(["site_id", "driver"])["reason"].astype(object).unstack("driver")
        if not nmi_rows.empty
        else pd.DataFrame()
    )
    for d in (v for v in variables if v != response):
        for m in PAIR_METRICS:
            col = (m, d)
            out[f"{m}_{d}"] = pw[col].reindex(out.index) if col in pw.columns else np.nan
        out[f"reason_{d}"] = reasons[d].reindex(out.index) if d in reasons.columns else None
    for col in out.columns:
        if col.startswith(("days_", "paired_days_")):
            out[col] = out[col].astype("Int64")
    return out.reset_index()


def metadata_lines(study: dict, info: dict, **extra: str) -> list[str]:
    """``# key: value`` lines describing exactly how a table was made."""
    rules = info.get("rules", {})
    engine = info.get("engine", {})
    synced = info.get("data_synced") or {}
    lines = [
        f"Water Coupling Atlas {info.get('app_version', '')} - {study['name']}",
        *(f"{k}: {v}" for k, v in extra.items()),
        f"window: {info['window'][0]} to {info['window'][1]}",
        "response: " + study["response"],
    ]
    for v in info.get("variables", []):
        codes = ", ".join(v["codes"])
        rng = v.get("valid_range")
        lines.append(
            f"variable {v['key']}: {v['label']} in {v['unit']} (USGS codes {codes})"
            + (f"; plausible range {rng[0]} to {rng[1]}" if rng else "")
        )
    lines += [
        f"sites: {info.get('sites')}; area: {study['area']}; site types: "
        f"{', '.join(study.get('site_groups') or []) or 'all'}",
        "rules: "
        + "; ".join(
            f"{k}={rules[k]}"
            for k in (
                "statistic",
                "primary_only",
                "approval",
                "censored",
                "estimated",
                "min_paired_days",
                "min_paired_days_seasons_months",
                "constant_series",
                "study_site_number_rule",
            )
            if k in rules
        ),
        f"mutual information: {engine.get('mi_estimator')}, k={engine.get('neighbors')}, "
        f"random_state={engine.get('random_state')}, nats",
        f"normalized MI: U(response|driver) = I/H(response); {engine.get('nmi_estimator')}; "
        f"{engine.get('bins')} bins, {engine.get('permutations')} shuffles",
        f"USGS data retrieved: {synced.get('oldest', '?')} to {synced.get('newest', '?')}; "
        f"source https://api.waterdata.usgs.gov",
        f"built: {info.get('built_at')} (build {info.get('build_id')})",
    ]
    return lines


def to_csv(table: pd.DataFrame, lines: list[str]) -> str:
    buf = io.StringIO()
    for line in lines:
        buf.write("# " + line.replace("\n", " ") + "\n")
    table.to_csv(buf, index=False, date_format="%Y-%m-%d")
    return buf.getvalue()


def period_label(period: str) -> str:
    return BY_KEY[period].label if period in BY_KEY else period
