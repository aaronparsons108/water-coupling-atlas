"""Studies: create from a template or from scratch, build, and read the results."""

from __future__ import annotations

from typing import Annotated, Literal

import pandas as pd
from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse

from .. import factors
from ..analysis.periods import BY_KEY, STANDARD
from ..exports import figures
from ..exports.tables import metadata_lines, period_label, site_table, to_csv
from ..studies.model import Study, StudyIn
from ..studies.store import StudyNotFound, StudyStore
from ..studies.templates import templates
from .common import columns

router = APIRouter(prefix="/api", tags=["studies"])
Mode = Literal["missing", "changes", "all"]
BuildMode = Annotated[
    Mode,
    Query(
        description="`missing`: download only what isn't cached. `changes`: also the values "
        "USGS revised since. `all`: download everything again."
    ),
]


def _store(request: Request) -> StudyStore:
    return request.app.state.store


def _summary(request: Request, study: Study) -> dict:
    info = _store(request).build_info(study.id)
    job = request.app.state.jobs.latest(study.id)
    return {
        "id": study.id,
        "name": study.name,
        "description": study.description,
        "template": study.template,
        "response": study.response,
        "variables": [{"key": v.key, "label": v.label} for v in study.variables],
        "start": study.start,
        "end": study.end,
        "updated": study.updated,
        "built": (
            {k: info[k] for k in ("build_id", "built_at", "sites", "window", "data_synced")}
            if info
            else None
        ),
        "stale": bool(info) and info["study_hash"] != study.definition_hash(),
        "job": job.to_dict() if job else None,
    }


def _built(request: Request, study_id: str) -> tuple[Study, dict]:
    study = _store(request).get(study_id)
    info = _store(request).build_info(study_id)
    if info is None:
        raise HTTPException(409, f"{study.name!r} hasn't been built yet. Build it first.")
    return study, info


def _variable_keys(info: dict) -> list[str]:
    return [v["key"] for v in info["variables"]]


def _check_period(period: str) -> str:
    if period not in BY_KEY:
        raise HTTPException(422, f"Unknown period {period!r}; use one of {', '.join(BY_KEY)}.")
    return period


# -- definitions ----------------------------------------------------------------------------
@router.get("/studies")
def list_studies(request: Request) -> dict:
    """Every study, newest first, with whether it's built and any build in progress."""
    return {"studies": [_summary(request, s) for s in _store(request).list()]}


@router.post("/studies", status_code=201)
def create_study(body: StudyIn, request: Request) -> dict:
    return _summary(request, _store(request).create(body))


@router.get("/studies/templates")
def list_templates() -> dict:
    """Ready-made studies, to start from in one click."""
    return {
        "templates": [
            {
                "id": tid,
                **{k: t[k] for k in ("title", "summary", "size")},
                "study": t["study"].model_dump(mode="json"),
            }
            for tid, t in templates().items()
        ]
    }


@router.post("/studies/templates/{template_id}", status_code=201)
def create_from_template(template_id: str, request: Request) -> dict:
    t = templates().get(template_id)
    if t is None:
        raise HTTPException(404, f"No template {template_id!r}.")
    return _summary(request, _store(request).create(t["study"], template=template_id))


@router.get("/studies/{study_id}")
def get_study(study_id: str, request: Request) -> dict:
    """The definition, the last build's provenance, and the latest job."""
    study = _store(request).get(study_id)
    return {
        "study": study.model_dump(mode="json"),
        **_summary(request, study),
        "build": _store(request).build_info(study_id),
    }


@router.put("/studies/{study_id}")
def update_study(study_id: str, body: StudyIn, request: Request) -> dict:
    """Change the definition. Results stay until the next build, marked stale."""
    return _summary(request, _store(request).update(study_id, body))


@router.post("/studies/{study_id}/duplicate", status_code=201)
def duplicate_study(study_id: str, request: Request) -> dict:
    return _summary(request, _store(request).duplicate(study_id))


@router.delete("/studies/{study_id}")
def delete_study(study_id: str, request: Request) -> dict:
    """Moves the study to data/studies/.trash/ (recoverable by moving it back)."""
    target = _store(request).delete(study_id)
    return {"deleted": study_id, "moved_to": str(target)}


# -- building -------------------------------------------------------------------------------
@router.get("/studies/{study_id}/plan")
def plan_study(study_id: str, request: Request, mode: Mode = "missing") -> dict:
    """What a build would take: sites, USGS requests, minutes. Downloads nothing (it may
    read the day's series lists, a few requests the first time)."""
    study = _store(request).get(study_id)
    return request.app.state.jobs.builder.plan(study, mode)


@router.post("/plan")
def plan_definition(body: StudyIn, request: Request, mode: BuildMode = "missing") -> dict:
    """The same estimate for a definition that isn't saved yet (the study builder shows it
    while you choose)."""
    return request.app.state.jobs.builder.plan(body, mode)


@router.post("/studies/{study_id}/build", status_code=202)
def build_study(
    study_id: str,
    request: Request,
    mode: BuildMode = "missing",
) -> dict:
    """Start building (or return the build already under way). Poll the job for progress."""
    return request.app.state.jobs.submit(study_id, mode).to_dict()


@router.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> dict:
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "No such build (builds are forgotten when the app restarts).")
    return job.to_dict()


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request) -> dict:
    job = request.app.state.jobs.cancel(job_id)
    if job is None:
        raise HTTPException(404, "No such build.")
    return job.to_dict()


# -- results --------------------------------------------------------------------------------
@router.get("/studies/{study_id}/sites")
def study_sites(study_id: str, request: Request) -> dict:
    """The study's sites, column by column, with each variable's codes and record dates."""
    _built(request, study_id)
    return columns(_store(request).frame(study_id, "sites"))


@router.get("/studies/{study_id}/results")
def study_results(
    study_id: str,
    request: Request,
    period: Annotated[str, Query(description="A period key, or `all` for every period.")] = "full",
    metric: Annotated[str | None, Query(description="Comma-separated, e.g. `median,nmi`.")] = None,
    response: str | None = None,
    driver: str | None = None,
    lag: int | None = None,
) -> dict:
    """Result rows (long form), filtered. ``driver=""`` selects single-variable metrics;
    ``period=all`` returns every period (with a ``period`` column), which is what the map
    needs to keep one colour scale across seasons."""
    _built(request, study_id)
    t = _store(request).frame(study_id, "results")
    every = period == "all"
    m = pd.Series(True, index=t.index) if every else t["period"] == _check_period(period)
    if metric:
        m &= t["metric"].isin([s.strip() for s in metric.split(",")])
    if response is not None:
        m &= t["response"] == response
    if driver is not None:
        m &= t["driver"] == driver
    if lag is not None:
        m &= t["lag"] == lag
    return columns(t[m] if every else t[m].drop(columns="period"))


@router.get("/studies/{study_id}/table")
def study_table(
    study_id: str,
    request: Request,
    period: str = "full",
    response: str | None = None,
    lag: int = 0,
) -> dict:
    """One row per site: location, each variable's median and days, and each driver's MI
    and normalized MI for ``response`` (the study's own by default)."""
    study, info = _built(request, study_id)
    table = _table(request, study, info, _check_period(period), response, lag)
    return {"period": period, "response": response or study.response, **columns(table)}


@router.get("/studies/{study_id}/summary")
def study_summary(
    study_id: str,
    request: Request,
    metric: Annotated[str, Query(description="Comma-separated, e.g. `nmi` or `median`.")] = "nmi",
    lag: int = 0,
    region: Annotated[str | None, Query(description="A HUC-2 code: only its sites.")] = None,
) -> dict:
    """Across the sites, for every period and every pair (or variable): how many sites
    have a value, and the median, quartiles and range of those values. This is what "through
    the year" and the overview of every pair draw; ``region`` keeps one HUC-2 region."""
    _, info = _built(request, study_id)
    if lag not in info["lags"]:
        raise HTTPException(422, f"This study was built with lags {info['lags']}.")
    store = _store(request)
    t = store.frame(study_id, "results")
    metrics = [s.strip() for s in metric.split(",") if s.strip()]
    keep = t["metric"].isin(metrics) & ((t["driver"] == "") | (t["lag"] == lag))
    if region:
        sites = store.frame(study_id, "sites")
        keep &= t["site_id"].isin(sites.loc[sites["huc2"] == region, "site_id"])
    t = t[keep & t["value"].notna()]
    values = t.groupby(["period", "metric", "response", "driver"], observed=True)["value"]
    out = pd.DataFrame(
        {
            "sites": values.size(),
            "median": values.median(),
            "p25": values.quantile(0.25),
            "p75": values.quantile(0.75),
            "min": values.min(),
            "max": values.max(),
        }
    ).reset_index()
    order = {k: i for i, k in enumerate(BY_KEY)}
    out["_order"] = out["period"].astype(str).map(order)
    out = out.sort_values(["_order", "metric", "response", "driver"]).drop(columns="_order")
    return columns(out.astype({c: str for c in ("period", "metric", "response", "driver")}))


@router.get("/studies/{study_id}/coverage")
def study_coverage(
    study_id: str,
    request: Request,
    variables: Annotated[
        str | None,
        Query(
            description="Comma-separated variable keys; default: the response and the first driver."
        ),
    ] = None,
) -> dict:
    """Per site and month, the days on which every listed variable has a value (after the
    study's data rules): when, say, flow and nitrate overlap (research figure 2). ``days``
    has one row per site in ``site_id`` and one column per month in ``months``;
    ``month_days`` is how many of each month's days fall inside the study window."""
    study, info = _built(request, study_id)
    keys = _variable_keys(info)
    if variables:
        want = list(dict.fromkeys(v.strip() for v in variables.split(",") if v.strip()))
    else:
        want = [study.response, *[k for k in keys if k != study.response][:1]]
    unknown = [v for v in want if v not in keys]
    if unknown or not want:
        raise HTTPException(422, f"Choose from this study's variables: {', '.join(keys)}.")
    store = _store(request)
    site_ids = store.frame(study_id, "sites")["site_id"].astype(str).tolist()
    d = store.frame(study_id, "daily")
    d = d.loc[d["variable"].isin(want) & d["value"].notna(), ["site_id", "time"]]
    per_day = d.groupby(["site_id", "time"], observed=True).size()
    both = per_day[per_day == len(want)].reset_index()[["site_id", "time"]]
    start, end = (pd.Timestamp(x) for x in info["window"])
    months = pd.period_range(start, end, freq="M")
    both["month"] = both["time"].dt.to_period("M")
    counts = both.groupby(["site_id", "month"], observed=True).size().unstack("month")
    counts.index = counts.index.astype(str)
    counts = counts.reindex(index=site_ids, columns=months).fillna(0).astype(int)
    month_days = [
        (min(end, p.end_time.normalize()) - max(start, p.start_time)).days + 1 for p in months
    ]
    return {
        "variables": want,
        "months": [str(p) for p in months],
        "month_days": month_days,
        "site_id": site_ids,
        "days": counts.to_numpy().tolist(),
    }


@router.get("/studies/{study_id}/factors")
def study_factors(study_id: str, request: Request) -> dict:
    """Watershed factors for each of the study's sites, from GAGES 3 (Carlisle, 2026): row
    crops and cities upstream, permitted discharges, withdrawals, canals, artificial flow
    paths, major dams and reservoir storage change, each with its rank class in the gage's
    ecoregion and size class, and whether the gage is reference quality. Sites GAGES 3
    doesn't describe (outside the lower 48, or not stream gages) have no values. One row
    per site, in the order of ``/sites``."""
    _built(request, study_id)
    site_ids = _store(request).frame(study_id, "sites")["site_id"].astype(str).tolist()
    t = factors.for_sites(site_ids)
    source = factors.provenance()
    return {
        "factors": factors.catalog(),
        "source": {k: source.get(k) for k in ("citation", "url", "license", "file")},
        "matched": int(t["in_gages3"].sum()),
        **columns(t),
    }


def _table(request, study, info, period, response, lag) -> pd.DataFrame:
    keys = _variable_keys(info)
    response = response or study.response
    if response not in keys:
        raise HTTPException(422, f"{response!r} is not a variable of this study.")
    if lag not in info["lags"]:
        raise HTTPException(422, f"This study was built with lags {info['lags']}.")
    store = _store(request)
    return site_table(
        store.frame(study.id, "sites"),
        store.frame(study.id, "results"),
        period=period,
        response=response,
        variables=keys,
        lag=lag,
    )


@router.get("/studies/{study_id}/quality")
def study_quality(study_id: str, request: Request) -> dict:
    """Per site and variable: values in, kept, flagged (kept), and dropped by each rule."""
    _built(request, study_id)
    return columns(_store(request).frame(study_id, "quality"))


def _site_id(site_id: str) -> str:
    """Accept a bare USGS site number (03159500) as well as the API's id (USGS-03159500)."""
    return site_id if "-" in site_id else f"USGS-{site_id}"


@router.get("/studies/{study_id}/sites/{site_id}")
def site_detail(study_id: str, site_id: str, request: Request) -> dict:
    """Everything the site page shows: where the site is; its metrics for every period,
    ordering and lag; each variable's data quality; its daily values; and, where a
    variable combines several USGS codes, each code's own daily series."""
    _built(request, study_id)
    site_id = _site_id(site_id)
    store = _store(request)
    sites = store.frame(study_id, "sites")
    row = sites[sites["site_id"] == site_id]
    if row.empty:
        raise HTTPException(404, f"{site_id} is not one of this study's sites.")
    site = {k: v[0] for k, v in columns(row).items()}

    results = store.frame(study_id, "results")
    quality = store.frame(study_id, "quality")
    codes = store.frame(study_id, "codes")
    return {
        "site": site,
        "results": columns(results[results["site_id"] == site_id].drop(columns="site_id")),
        "quality": columns(quality[quality["site_id"] == site_id].drop(columns="site_id")),
        "daily": _daily_wide(store.frame(study_id, "daily"), site_id),
        "codes": columns(codes[codes["site_id"] == site_id].drop(columns="site_id")),
    }


def _daily_wide(d: pd.DataFrame, site_id: str) -> dict:
    d = d[d["site_id"] == site_id]
    if d.empty:
        return {"date": []}
    wide = d.pivot_table(index="time", columns="variable", values="value", observed=True)
    return columns(wide.reset_index().rename(columns={"time": "date"}))


@router.get("/studies/{study_id}/sites/{site_id}/daily")
def site_daily(study_id: str, site_id: str, request: Request) -> dict:
    """One site's daily values, one column per variable (for the site's time series)."""
    _built(request, study_id)
    site_id = _site_id(site_id)
    wide = _daily_wide(_store(request).frame(study_id, "daily"), site_id)
    if not wide["date"]:
        raise HTTPException(404, f"No daily values for {site_id} in this study.")
    return {"site_id": site_id, **wide}


# -- exports --------------------------------------------------------------------------------
def _csv(text: str, filename: str) -> Response:
    return PlainTextResponse(
        text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _file_stem(study: Study) -> str:
    return study.id.rsplit("-", 1)[0]


@router.get("/studies/{study_id}/export/table.csv")
def export_table(
    study_id: str,
    request: Request,
    period: str = "full",
    response: str | None = None,
    lag: int = 0,
) -> Response:
    """The per-site table as CSV, with how it was made written on top."""
    study, info = _built(request, study_id)
    table = _table(request, study, info, _check_period(period), response, lag)
    lines = metadata_lines(
        study.model_dump(mode="json"),
        info,
        period=period_label(period),
        **{"table response": response or study.response, "lag (days)": str(lag)},
    )
    return _csv(to_csv(table, lines), f"{_file_stem(study)}_{period}_table.csv")


@router.get("/studies/{study_id}/export/daily.csv")
def export_daily(study_id: str, request: Request, site: str | None = None) -> Response:
    """Daily values as CSV (one site, or every site), one column per variable."""
    study, info = _built(request, study_id)
    d = _store(request).frame(study_id, "daily")
    if site:
        site = _site_id(site)
        d = d[d["site_id"] == site]
    wide = (
        d.pivot_table(index=["site_id", "time"], columns="variable", values="value", observed=True)
        .reset_index()
        .rename(columns={"time": "date"})
    )
    lines = metadata_lines(
        study.model_dump(mode="json"), info, contents="daily values after the study's rules"
    )
    name = f"{_file_stem(study)}_daily{'_' + site if site else ''}.csv"
    return _csv(to_csv(wide, lines), name)


@router.get("/studies/{study_id}/export/quality.csv")
def export_quality(study_id: str, request: Request) -> Response:
    study, info = _built(request, study_id)
    lines = metadata_lines(
        study.model_dump(mode="json"),
        info,
        contents="per site and variable: values kept, flagged and dropped by each rule",
    )
    return _csv(
        to_csv(_store(request).frame(study_id, "quality"), lines),
        f"{_file_stem(study)}_quality.csv",
    )


@router.post("/studies/{study_id}/figure")
def export_figure(
    study_id: str,
    spec: Annotated[figures.FigureSpec, Body()],
    request: Request,
    fmt: Annotated[Literal["png", "svg"], Query(alias="format")] = "png",
    dpi: Annotated[int, Query(ge=72, le=600, description="150 for screens, 300 for print")] = 150,
) -> Response:
    """A view as a figure for a paper or poster, in the research's matplotlib style: the
    page sends what it shows (the numbers, the colour range, the labels; see
    ``exports/figures.py`` for each kind), and gets back a PNG or an SVG with the study,
    the build and the data sources written under it."""
    study, info = _built(request, study_id)
    credit = figures.footer(study.model_dump(mode="json"), info, gages3=spec.gages3)
    data = figures.render(spec, fmt=fmt, dpi=dpi, credit=credit)
    name = f"{_file_stem(study)}_{spec.name}.{fmt}"
    return Response(
        data,
        media_type=figures.MEDIA[fmt],
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/periods")
def periods() -> dict:
    """The 17 standard periods, in display order."""
    return {"periods": [p.to_dict() for p in STANDARD]}


__all__ = ["router", "StudyNotFound"]
