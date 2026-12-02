"""Building a study: find sites, download, build daily values, analyse, save.

A build runs as a *job* in a background thread, one at a time (builds share the USGS
budget and the computer's cores). The job reports its step and progress and can be
cancelled. If USGS rate-limits it, the job waits until USGS allows requests again and then
carries on by itself: everything downloaded so far is already in the cache.

Errors reach the user in plain language; the technical details go to the study's
``build-error.log``.
"""

from __future__ import annotations

import logging
import queue
import secrets
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import pandas as pd

from .. import __version__
from ..analysis.engine import Cancelled, compute
from ..analysis.periods import STANDARD
from ..data.cache import DailyCache
from ..data.download import Mode, download, plan_download, select_series
from ..data.units import STREAMFLOW, plan_units
from ..data.variables import build_daily
from ..usgs.catalog import get_catalog
from ..usgs.client import RateLimited, UsgsError, WaterDataClient
from ..usgs.discovery import discover
from ..usgs.locations import LocationStore
from ..usgs.series import SeriesCatalog
from .model import StudyIn
from .store import StudyStore

log = logging.getLogger("water_coupling_atlas.build")

STEPS = {
    "sites": "Finding sites",
    "download": "Downloading daily values from USGS",
    "daily": "Building daily values",
    "analysis": "Computing medians and mutual information",
    "save": "Saving",
}
State = Literal["queued", "running", "paused", "done", "failed", "cancelled"]
MAX_PAUSES = 3  # rate-limit waits per build before giving up


class BuildError(Exception):
    """A build can't go on; the message is for the user, in plain words."""


@dataclass
class Job:
    id: str
    study_id: str
    mode: Mode
    state: State = "queued"
    step: str | None = None
    step_label: str | None = None
    step_number: int = 0
    fraction: float = 0.0  # within the current step
    message: str = "Waiting to start"
    requests: int = 0
    requests_planned: int = 0
    rows: int = 0
    sites_done: int = 0
    sites_total: int = 0
    error: str | None = None
    resume_at: datetime | None = None
    created: datetime = field(default_factory=lambda: datetime.now(UTC))
    started: datetime | None = None
    finished: datetime | None = None
    summary: dict = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "study_id": self.study_id,
            "mode": self.mode,
            "state": self.state,
            "stopping": self.cancel.is_set() and self.state in ("queued", "running", "paused"),
            "step": self.step,
            "step_label": self.step_label,
            "step_number": self.step_number,
            "steps": len(STEPS),
            "fraction": round(self.fraction, 4),
            "message": self.message,
            "requests": self.requests,
            "requests_planned": self.requests_planned,
            "rows": self.rows,
            "sites_done": self.sites_done,
            "sites_total": self.sites_total,
            "error": self.error,
            "resume_at": self.resume_at.isoformat() if self.resume_at else None,
            "created": self.created.isoformat(),
            "started": self.started.isoformat() if self.started else None,
            "finished": self.finished.isoformat() if self.finished else None,
            "summary": self.summary,
        }

    def begin(self, step: str, message: str | None = None) -> None:
        self.step = step
        self.step_label = STEPS[step]
        self.step_number = list(STEPS).index(step) + 1
        self.fraction = 0.0
        self.message = message or STEPS[step]


def _rows_for_sites(found) -> pd.DataFrame:
    """Discovery's site table plus each variable's codes and record dates."""
    sites = found.sites.copy()
    for key, table in found.site_variables.items():
        t = table.reindex(sites["site_id"])
        sites[f"{key}__codes"] = t["codes"].to_numpy()
        sites[f"{key}__first"] = t["first"].to_numpy()
        sites[f"{key}__last"] = t["last"].to_numpy()
    return sites


class Builder:
    """Everything a build needs. :meth:`run` does one build, start to finish."""

    def __init__(
        self,
        store: StudyStore,
        series: SeriesCatalog,
        locations: LocationStore,
        cache: DailyCache,
        client: WaterDataClient,
        *,
        workers: int | None = None,
        wait: Callable[[threading.Event, float], bool] | None = None,
    ):
        self.store = store
        self.series = series
        self.locations = locations
        self.cache = cache
        self.client = client
        self.workers = workers
        # Wait out a rate limit; returns True if the user cancelled meanwhile.
        self.wait = wait or (lambda event, seconds: event.wait(seconds))

    # -- the parts both a plan and a build need --------------------------------------------
    def _prepare(self, study: StudyIn, *, refresh: bool):
        today = datetime.now(UTC).date()
        query = study.discovery_query(today)
        found = discover(query, self.series, self.locations, refresh=refresh)
        variables = study.domain_variables()
        catalog = get_catalog()
        plans = {v.key: plan_units(list(v.codes), catalog) for v in variables}
        codes = [c for v in variables for c in plans[v.key].codes]
        if any(p.needs_flow for p in plans.values()) and STREAMFLOW not in codes:
            codes.append(STREAMFLOW)  # only to convert loads; not a variable of the study
        table, _ = self.series.for_codes(codes)
        selected = select_series(
            table,
            found.sites["site_id"],
            codes,
            statistic_id=study.rules.statistic,
            primary_only=study.rules.primary_only,
            start=query.start,
            end=query.end,
        )
        return query, found, variables, plans, selected

    def plan(self, study: StudyIn, mode: Mode = "missing") -> dict:
        """What building would take, without downloading anything."""
        before = self.client.stats.requests
        query, found, variables, plans, selected = self._prepare(study, refresh=False)
        plan = plan_download(selected, self.cache, mode=mode)
        pairs = len(variables) * (len(variables) - 1) * len(study.lags)
        cores = self.workers or 4
        seconds = plan.requests * 2.5 + 10 + found.count * pairs * len(STANDARD) * 0.06 / cores
        return {
            "sites": found.count,
            "series": int(len(selected)),
            "series_held": plan.held_series,
            "requests": plan.requests,
            "minutes": max(1, round(seconds / 60)),
            "notes": found.notes,
            "units": {k: p.to_dict() for k, p in plans.items()},
            "window": [query.start.isoformat() if query.start else None, query.end.isoformat()],
            "usgs_requests_used": self.client.stats.requests - before,
        }

    # -- a build ------------------------------------------------------------------------------
    def run(self, job: Job) -> None:
        study = self.store.get(job.study_id)
        seconds: dict[str, float] = {}
        requests_before = self.client.stats.requests

        job.begin("sites")
        t = time.perf_counter()
        query, found, variables, plans, selected = self._prepare(study, refresh=job.mode == "all")
        seconds["sites"] = time.perf_counter() - t
        if found.count == 0:
            raise BuildError(" ".join(found.notes[:2]))
        job.sites_total = found.count
        job.message = found.notes[0]

        job.begin("download")
        t = time.perf_counter()
        pauses = 0
        while True:
            plan = plan_download(selected, self.cache, mode=job.mode)
            job.requests_planned = job.requests + plan.requests
            job.message = (
                f"{plan.requests} requests for {len(selected)} series"
                if plan.requests
                else "Everything needed is already downloaded"
            )

            def on_progress(p, done_before=job.requests):
                job.requests = done_before + p.requests_done
                job.fraction = p.requests_done / max(1, p.requests_total)
                job.message = f"{p.requests_done} of {p.requests_total} requests, {p.rows:,} values"

            try:
                result = download(
                    plan, self.client, self.cache, progress=on_progress, cancel=job.cancel
                )
            except RateLimited as e:
                pauses += 1
                if pauses > MAX_PAUSES:
                    raise BuildError(str(e)) from e
                job.state = "paused"
                job.resume_at = e.resume_at
                job.message = str(e)
                if self.wait(job.cancel, e.retry_after_seconds + 5):
                    raise Cancelled from e
                job.state = "running"
                job.resume_at = None
                continue
            if result.cancelled:
                raise Cancelled
            job.rows += result.rows
            break
        seconds["download"] = time.perf_counter() - t

        job.begin("daily")
        t = time.perf_counter()
        data = build_daily(
            self.cache,
            selected,
            variables,
            plans,
            study.rules.cleaning(),
            start=query.start,
            end=query.end,
        )
        seconds["daily"] = time.perf_counter() - t
        if data.daily.empty:
            raise BuildError("USGS returned no daily values for these sites in this window.")
        if job.cancel.is_set():
            raise Cancelled

        job.begin("analysis", f"0 of {found.count} sites")
        t = time.perf_counter()
        start = query.start or data.daily["time"].min().date()
        window = (start, query.end)

        def on_sites(done: int, total: int) -> None:
            job.sites_done, job.sites_total = done, total
            job.fraction = done / max(1, total)
            job.message = f"{done} of {total} sites"

        results = compute(
            data.daily,
            [v.key for v in variables],
            window,
            lags=study.lags,
            settings=study.rules.engine(),
            workers=self.workers,
            progress=on_sites,
            cancel=job.cancel,
        )
        seconds["analysis"] = time.perf_counter() - t

        job.begin("save")
        t = time.perf_counter()
        info = self._build_info(
            study,
            job,
            query,
            window,
            found,
            variables,
            plans,
            selected,
            results,
            seconds,
            self.client.stats.requests - requests_before,
            pauses,
        )
        self.store.save_build(
            study.id,
            {
                "sites": _rows_for_sites(found),
                "daily": data.daily,
                "quality": data.report,
                "results": results.table,
                "codes": data.codes,
            },
            info,
        )
        info["seconds"]["save"] = round(time.perf_counter() - t, 1)
        job.summary = {k: info[k] for k in ("build_id", "sites", "usgs_requests", "seconds")}
        job.fraction = 1.0
        job.message = f"Built: {found.count} sites"

    def _build_info(
        self,
        study,
        job,
        query,
        window,
        found,
        variables,
        plans,
        selected,
        results,
        seconds,
        requests,
        pauses,
    ) -> dict:
        synced = self.cache.fetched_at(selected["series_id"])
        now = datetime.now(UTC)
        return {
            "build_id": f"{now:%Y%m%dT%H%M%S}-{secrets.token_hex(2)}",
            "built_at": now.isoformat(timespec="seconds"),
            "app_version": __version__,
            "study_hash": study.definition_hash(),
            "study": study.model_dump(mode="json"),
            "window": [window[0].isoformat(), window[1].isoformat()],
            "mode": job.mode,
            "sites": found.count,
            "variables": [
                {
                    "key": v.key,
                    "label": v.label,
                    "codes": plans[v.key].codes,
                    "unit": plans[v.key].target,
                    "excluded_codes": plans[v.key].excluded,
                    "unit_notes": plans[v.key].notes,
                    "valid_range": list(v.valid_range) if v.valid_range else None,
                    "response": v.key == study.response,
                }
                for v in variables
            ],
            "discovery_notes": found.notes,
            "series": int(len(selected)),
            "usgs_requests": requests,
            "rate_limit_pauses": pauses,
            "data_synced": {"oldest": synced[0], "newest": synced[1]} if synced else None,
            "rules": study.rules.model_dump(mode="json"),
            "engine": results.settings.to_dict(),
            "periods": [p.key for p in results.periods],
            "lags": results.lags,
            "workers": results.workers,
            "results_rows": int(len(results.table)),
            "seconds": {k: round(v, 1) for k, v in seconds.items()},
        }


class JobManager:
    """Runs builds one at a time in a background thread."""

    def __init__(self, builder: Builder):
        self.builder = builder
        self._queue: queue.Queue[Job | None] = queue.Queue()
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def submit(self, study_id: str, mode: Mode = "missing") -> Job:
        """Queue a build; if one is already queued or running for the study, that one."""
        self.builder.store.get(study_id)  # raises StudyNotFound
        with self._lock:
            for job in self._jobs.values():
                if job.study_id == study_id and job.state in ("queued", "running", "paused"):
                    return job
            job = Job(id=secrets.token_hex(6), study_id=study_id, mode=mode)
            self._jobs[job.id] = job
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="builds", daemon=True)
                self._thread.start()
        self._queue.put(job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def latest(self, study_id: str) -> Job | None:
        jobs = [j for j in self._jobs.values() if j.study_id == study_id]
        return max(jobs, key=lambda j: j.created) if jobs else None

    def cancel(self, job_id: str) -> Job | None:
        job = self._jobs.get(job_id)
        if job is not None and job.state in ("queued", "running", "paused"):
            job.cancel.set()
            job.message = "Stopping ..."
        return job

    def shutdown(self) -> None:
        for job in self._jobs.values():
            job.cancel.set()
        self._queue.put(None)

    def _loop(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            if job.cancel.is_set():
                job.state, job.message = "cancelled", "Cancelled before it started"
                job.finished = datetime.now(UTC)
                continue
            job.state, job.started = "running", datetime.now(UTC)
            try:
                self.builder.run(job)
                job.state = "done"
            except Cancelled:
                job.state, job.message = "cancelled", "Cancelled. What was downloaded is kept."
            except (BuildError, UsgsError) as e:
                job.state, job.error = "failed", str(e)
                job.message = "The build stopped"
            except Exception as e:  # the user gets words; the log gets the details
                job.state = "failed"
                job.error = (
                    f"Something went wrong ({type(e).__name__}). The details are in the "
                    "study's build-error.log; building again usually picks up where it stopped."
                )
                job.message = "The build stopped"
                self._log(job, e)
            job.finished = datetime.now(UTC)

    def _log(self, job: Job, error: Exception) -> None:
        text = "".join(traceback.format_exception(error))
        log.error("build %s of %s failed:\n%s", job.id, job.study_id, text)
        try:
            path = self.builder.store.folder(job.study_id) / "build-error.log"
            path.write_text(
                f"{datetime.now(UTC).isoformat()} job {job.id}\n{text}", encoding="utf-8"
            )
        except OSError:
            pass
