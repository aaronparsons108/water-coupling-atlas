"""Proof against the published nitrate study: read its April 2026 downloads the way the
research did, run them through v2, and compare with every published number.

Used by ``scripts/research_parity.py`` (all 169 sites) and by the test suite (a dozen
representative sites in ``tests/fixtures/research``). See that script for the details.

How the legacy files are read is the research's own column rules (nitro/heatmap_common,
nitro/bubble_map_mutual_information, dissolved_oxygen/do_data_common):

- nitrate: every column of a nitrate code's file whose name contains the code and "Mean"
  (labelled sensors included), only from files that also have ``00060_Mean``; loads are
  converted with that day's flow
- streamflow: the ``00060_Mean`` column of those same files
- dissolved oxygen: one column per file chosen by ``select_do_mean_columns``, combined
  with ``combine_first``; 0-25 mg/L
- window 2008-01-01 .. 2026-02-26; site numbers of 15+ digits dropped; -999999 is missing

Two study quirks are reproduced on purpose: seasons and months needed only 15 paired days
for MI (``STUDY_SETTINGS``), and nitrate was paired with dissolved oxygen only on days
that also had streamflow (its nitrate came from the flow-bearing files).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .analysis.engine import STUDY_SETTINGS, compute
from .analysis.periods import BY_KEY, STANDARD
from .data.units import plan_units
from .data.variables import CleaningRules, build_from_rows
from .usgs.catalog import get_catalog
from .usgs.discovery import NITRATE_CODES, Variable

WINDOW = (date(2008, 1, 1), date(2026, 2, 26))
NITRATE = Variable("nitrate", "Nitrate + nitrite", NITRATE_CODES)
FLOW = Variable("streamflow", "Streamflow", ("00060",))
DO = Variable("do", "Dissolved oxygen", ("00300",), valid_range=(0.0, 25.0))
TOLERANCE = 1e-9
# Legacy qualifier codes -> the modern API's words (informational: study rules keep all).
_LEGACY_FLAGS = {"e": "ESTIMATED", "<": "LESSTHAN", ">": "GREATERTHAN", "Ice": "ICE"}


def key(site: str) -> str:
    """The research's join key: digits without leading zeros."""
    s = str(site).split("-", 1)[-1].strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return (s.lstrip("0") or "0") if s.isdigit() else s


# -- reading the legacy files ---------------------------------------------------------------
_DO_STAT = re.compile(r"^00300_\d+_Mean$")
_DO_SKIP = (
    "discontinued",
    "upstream",
    "downstream",
    "multiparameter",
    "sonde",
    "supergage",
    "aoc",
    "exo",
    "ysi",
)


def select_do_mean_columns(cols: list[str]) -> list[str]:
    """dissolved_oxygen/do_data_common.py, unchanged in behaviour."""
    cand = [
        c
        for c in cols
        if "Mean" in c
        and c.startswith("00300")
        and not c.endswith("_cd")
        and not c.startswith("00060")
        and not c.startswith("00010")
    ]
    if not cand:
        return []
    if "00300_Mean" in cand:
        return ["00300_Mean"]
    stat = [c for c in cand if _DO_STAT.match(c)]
    if len(stat) == 1:
        return stat
    simple = [c for c in cand if "," not in c and not any(t in c.lower() for t in _DO_SKIP)]
    if simple:
        return simple
    if stat:
        return stat
    return [cand[0]]


def _approval_and_flags(cd: pd.Series) -> tuple[pd.Series, pd.Series]:
    cd = cd.fillna("").astype(str)
    approval = np.where(cd.str.contains("P"), "Provisional", "Approved")
    flags = cd.map(lambda s: ",".join(_LEGACY_FLAGS[t] for t in s.split() if t in _LEGACY_FLAGS))
    return pd.Series(approval, index=cd.index), flags.replace("", None)


def _rows(df: pd.DataFrame, col: str, site_id: str, code: str, series: str) -> pd.DataFrame:
    values = pd.to_numeric(df[col], errors="coerce").replace(-999999.0, np.nan)
    cd = df[col + "_cd"] if col + "_cd" in df.columns else pd.Series("", index=df.index)
    approval, flags = _approval_and_flags(cd)
    out = pd.DataFrame(
        {
            "site_id": site_id,
            "code": code,
            "series_id": series,
            "time": df["time"],
            "value": values,
            "approval": approval,
            "qualifier": flags,
        }
    )
    return out[out["value"].notna()]


def _read_file(path: Path, wanted: list[str]) -> pd.DataFrame:
    cols = list(pd.read_csv(path, nrows=0).columns)
    use = ["datetime"] + [c for w in wanted for c in (w, w + "_cd") if c in cols]
    df = pd.read_csv(path, usecols=use, dtype=str)
    t = pd.to_datetime(df["datetime"], utc=True).dt.tz_convert(None)
    df["time"] = t.astype("datetime64[us]")
    lo, hi = pd.Timestamp(WINDOW[0]), pd.Timestamp(WINDOW[1])
    return df[(df["time"] >= lo) & (df["time"] <= hi)]


def read_sitedata(root: Path, sites: set[str] | None = None) -> pd.DataFrame:
    """The study's inputs as rows shaped like v2's cache, by the research's column rules.
    ``sites``: research keys (zeros stripped) to keep; None for every site."""
    frames = []
    for code in (*NITRATE_CODES, "00300"):
        for path in sorted((root / f"{code}site_data").glob("usgs_*_all_obs.csv")):
            site_no = path.stem.split("_")[1]
            if len(site_no) >= 15 or (sites is not None and key(site_no) not in sites):
                continue
            site_id = f"USGS-{site_no}"
            cols = list(pd.read_csv(path, nrows=0).columns)
            if code == "00300":
                chosen = select_do_mean_columns(cols)
                if not chosen:
                    continue
                df = _read_file(path, chosen)
                combined = pd.to_numeric(df[chosen[0]], errors="coerce")
                for c in chosen[1:]:
                    combined = combined.combine_first(pd.to_numeric(df[c], errors="coerce"))
                df = df.assign(_do=combined, _do_cd=df.get(chosen[0] + "_cd"))
                frames.append(_rows(df, "_do", site_id, "00300", "00300:" + "|".join(chosen)))
                continue
            if "00060_Mean" not in cols:
                continue  # the research only read nitrate from flow-bearing files
            pm = [
                c
                for c in cols
                if "Mean" in c and code in c and not c.endswith("_cd") and not c.startswith("00060")
            ]
            if not pm:
                continue
            df = _read_file(path, ["00060_Mean", *pm])
            frames.append(_rows(df, "00060_Mean", site_id, "00060", f"{code}:00060_Mean"))
            for col in pm:
                frames.append(_rows(df, col, site_id, code, f"{code}:{col}"))
    rows = pd.concat(frames, ignore_index=True)
    rows["qualifier"] = rows["qualifier"].astype("object")
    return rows


# -- running the engine -------------------------------------------------------------------
def run(rows: pd.DataFrame, *, workers: int | None = None, do_sites: set[str] | None = None):
    """Daily variables + both engine passes. Returns (results nitrate|flow, results DO)."""
    catalog = get_catalog()
    variables = [NITRATE, FLOW, DO]
    plans = {v.key: plan_units(list(v.codes), catalog) for v in variables}
    data = build_from_rows(rows, variables, plans, CleaningRules())
    daily = data.daily.astype({"site_id": str, "variable": str})
    main = compute(
        daily[daily.variable.isin(["nitrate", "streamflow"])],
        ["nitrate", "streamflow"],
        WINDOW,
        settings=STUDY_SETTINGS,
        workers=workers,
    )
    # The study's N-DO pairs: nitrate days that also had streamflow.
    wide = daily.pivot_table(index=["site_id", "time"], columns="variable", values="value")
    gated = wide["nitrate"].where(wide["streamflow"].notna()).dropna()
    gated = gated.rename("value").reset_index().assign(variable="nitrate_flow_days")
    do = daily[daily.variable == "do"]
    if do_sites is not None:
        do = do[do.site_id.map(key).isin(do_sites)]
    gated = gated[gated.site_id.isin(set(do.site_id))]
    do_results = compute(
        pd.concat([gated, do], ignore_index=True),
        ["nitrate_flow_days", "do"],
        WINDOW,
        periods=[BY_KEY["full"]],
        settings=STUDY_SETTINGS,
        workers=workers,
    )
    return main, do_results, data


def metric_table(results, period, metric, response, driver="") -> pd.Series:
    t = results.table
    m = t[
        (t.period == period)
        & (t.metric == metric)
        & (t.response == response)
        & (t.driver == driver)
        & (t.lag == 0)
    ]
    s = m.set_index(m.site_id.astype(str).map(key))["value"]
    return s


# -- comparing with the published tables ----------------------------------------------------
TABLES = [p.key for p in STANDARD] + ["do_median", "do_mi", "nmi"]


def published_from(folder: Path) -> dict[str, pd.DataFrame]:
    """Published tables saved as ``published_<name>.csv`` (the test fixture)."""
    out = {
        name: pd.read_csv(folder / f"published_{name}.csv", dtype={"site_no": str})
        for name in TABLES
    }
    for df in out.values():
        df["key"] = df["site_no"].map(key)
    return out


def published(nitro: Path) -> dict[str, pd.DataFrame]:
    """The published tables in a nitro-research checkout."""
    exp = nitro / "qualifying_sites_map_export"
    out = {"full": pd.read_csv(exp / "merged_site_data.csv", dtype={"site_no": str})}
    for p in STANDARD[1:]:
        folder = "seasons" if p.kind == "season" else "months"
        out[p.key] = pd.read_csv(
            exp / folder / p.key / f"merged_site_data_{p.key}.csv", dtype={"site_no": str}
        )
    out["do_median"] = pd.read_csv(
        nitro / "dissolved_oxygen" / "site_median_do.csv", dtype={"site_no": str}
    )
    out["do_mi"] = pd.read_csv(
        nitro / "dissolved_oxygen" / "sites_mutual_information_no3_do.csv", dtype={"site_no": str}
    )
    out["nmi"] = pd.read_csv(
        exp / "peishi_tasks" / "normalized_mi_sites.csv", dtype={"site_no": str}
    )
    for df in out.values():
        df["key"] = df["site_no"].map(key)
    return out


def comparisons(main, do_results, pub: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Long table: what, period, site, published, ours. ``do_results`` None skips the
    dissolved-oxygen comparisons."""
    parts = []

    def add(what, period, ref: pd.Series, ours: pd.Series):
        j = pd.DataFrame({"published": ref, "ours": ours.reindex(ref.index)})
        parts.append(j.assign(what=what, period=period).rename_axis("site").reset_index())

    for p in STANDARD:
        df = pub[p.key].set_index("key")
        suf = "" if p.key == "full" else f"_{p.key}"
        add(
            "median streamflow",
            p.key,
            df[f"median_00060_Mean{suf}"],
            metric_table(main, p.key, "median", "streamflow"),
        )
        add(
            "median nitrate",
            p.key,
            df[f"median_no3no2{suf}"],
            metric_table(main, p.key, "median", "nitrate"),
        )
        add(
            "nitrate days",
            p.key,
            df[f"n_combined_days{suf}"],
            metric_table(main, p.key, "days", "nitrate"),
        )
        add(
            "paired days",
            p.key,
            df[f"n_paired_days{suf}"],
            metric_table(main, p.key, "paired_days", "nitrate", "streamflow"),
        )
        add(
            "MI(Q;C)",
            p.key,
            df[f"mutual_information{suf}"],
            metric_table(main, p.key, "mi", "nitrate", "streamflow"),
        )

    if do_results is not None:
        dm = pub["do_median"].set_index("key")
        dm = dm[dm["n_do_days"] > 0]
        add(
            "median DO",
            "full",
            dm["median_do_mg_l"],
            metric_table(do_results, "full", "median", "do"),
        )
        add("DO days", "full", dm["n_do_days"], metric_table(do_results, "full", "days", "do"))
        di = pub["do_mi"].set_index("key")
        # The research passed nitrate as X and DO as y here: DO is the response.
        add(
            "MI(N;DO)",
            "full",
            di["mutual_information"],
            metric_table(do_results, "full", "mi", "do", "nitrate_flow_days"),
        )
        add(
            "N-DO paired days",
            "full",
            di["n_paired_days"],
            metric_table(do_results, "full", "paired_days", "do", "nitrate_flow_days"),
        )

    nm = pub["nmi"].set_index("key")
    for col, metric in [
        ("u_nq_adj", "nmi"),
        ("i_nq_adj", "nmi_i"),
        ("h_nq_adj", "nmi_h"),
        ("u_nq", "nmi_fd"),
        ("i_nq_bin", "nmi_fd_i"),
        ("h_nq_bin", "nmi_fd_h"),
    ]:
        add(
            f"normalized MI {col}",
            "full",
            nm[col].dropna(),
            metric_table(main, "full", metric, "nitrate", "streamflow"),
        )
    if do_results is not None:
        for col, metric in [
            ("u_ndo_adj", "nmi"),
            ("i_ndo_adj", "nmi_i"),
            ("h_ndo_adj", "nmi_h"),
            ("u_ndo", "nmi_fd"),
            ("i_ndo_bin", "nmi_fd_i"),
            ("h_ndo_bin", "nmi_fd_h"),
        ]:
            add(
                f"normalized MI {col}",
                "full",
                nm[col].dropna(),
                metric_table(do_results, "full", metric, "nitrate_flow_days", "do"),
            )
    out = pd.concat(parts, ignore_index=True)
    # The research left counts blank for a site with no days in a period; v2 says 0.
    counts = out["what"].str.contains("days")
    out.loc[counts, "published"] = out.loc[counts, "published"].fillna(0)
    a, b = out["ours"].astype(float), out["published"].astype(float)
    both_nan = a.isna() & b.isna()
    out["rel"] = ((a - b).abs() / b.abs().clip(lower=1e-12)).where(~both_nan, 0.0)
    out["match"] = both_nan | (out["rel"] < TOLERANCE)
    return out


def report(cmp: pd.DataFrame, title: str, seconds: float) -> str:
    lines = [
        f"# {title}",
        "",
        f"Compared {len(cmp):,} published numbers in {seconds:.0f} s. "
        f"Tolerance: relative difference < {TOLERANCE:g} (NaN = NaN).",
        "",
    ]
    g = cmp.groupby("what", sort=False).agg(
        numbers=("match", "size"), match=("match", "sum"), worst=("rel", "max")
    )
    lines += ["| Quantity | Numbers | Match | Worst relative difference |", "|---|---|---|---|"]
    for r in g.itertuples():
        lines.append(f"| {r.Index} | {int(r.numbers):,} | {int(r.match):,} | {r.worst:.3g} |")
    bad = cmp[~cmp["match"]]
    lines += ["", f"**{len(cmp) - len(bad):,} of {len(cmp):,} match.**", ""]
    if len(bad):
        lines += [
            "## Differences",
            "",
            "| Quantity | Period | Site | Published | Ours |",
            "|---|---|---|---|---|",
        ]
        for r in bad.sort_values("rel", ascending=False).head(60).itertuples():
            lines.append(f"| {r.what} | {r.period} | {r.site} | {r.published} | {r.ours} |")
    return "\n".join(lines) + "\n"


def live_report(cmp: pd.DataFrame, title: str, seconds: float) -> str:
    """Today's data against April's: how close, and how close where USGS hasn't changed
    the day counts (the remaining differences are revised values)."""
    days = cmp[cmp["what"].isin(["nitrate days", "paired days"])]
    changed = days[~days["match"]][["period", "site"]].drop_duplicates()
    cmp = cmp.merge(changed.assign(changed=True), on=["period", "site"], how="left")
    cmp["changed"] = cmp["changed"].fillna(False).astype(bool)
    within = lambda s, x: (s.isna() | (s <= x)).sum()  # noqa: E731
    lines = [
        f"# {title}",
        "",
        f"Compared {len(cmp):,} published numbers in {seconds:.0f} s.",
        "",
        "| Quantity | Numbers | Exact | Within 1% | Unchanged day counts: exact |",
        "|---|---|---|---|---|",
    ]
    for what, g in cmp.groupby("what", sort=False):
        same = g[~g["changed"]]
        lines.append(
            f"| {what} | {len(g):,} | {int(g['match'].sum()):,} | "
            f"{within(g['rel'], 0.01):,} | {int(same['match'].sum()):,} of {len(same):,} |"
        )
    lines += [
        "",
        "Differences come from USGS changing the data since April 2026: days added or "
        "removed (the day counts show it) or values revised (same day counts). The offline "
        "check proves the method on April's own files.",
        "",
    ]
    return "\n".join(lines) + "\n"
