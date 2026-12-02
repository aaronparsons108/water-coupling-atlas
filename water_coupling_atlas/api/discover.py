"""Site discovery: what the study builder calls on every change to show the live count."""

from __future__ import annotations

from datetime import date
from typing import Literal

import numpy as np
import pandas as pd
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from ..usgs import discovery as disc
from ..usgs.regions import HUC2_NAMES, POSTAL_TO_NAME

router = APIRouter(prefix="/api/discover", tags=["discovery"])

# Must match usgs.locations.SITE_GROUPS (a test checks).
SiteGroup = Literal["stream", "lake", "estuary", "spring", "well", "other"]


class VariableIn(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$", examples=["nitrate"])
    label: str = Field(min_length=1, max_length=80, examples=["Nitrate + nitrite"])
    codes: list[str] = Field(min_length=1, max_length=20, examples=[["99133", "00631"]])

    @field_validator("codes")
    @classmethod
    def _codes(cls, codes: list[str]) -> list[str]:
        out = []
        for c in codes:
            c = str(c).strip()
            if not c.isdigit() or len(c) > 5:
                raise ValueError(f"{c!r} is not a USGS parameter code (up to 5 digits)")
            if c.zfill(5) not in out:
                out.append(c.zfill(5))
        return out


class AreaIn(BaseModel):
    scope: Literal["conus", "all"] = Field(
        "conus",
        description=(
            "`conus`: lower 48 states + DC. `all`: every site, also Alaska, Hawaii, "
            "territories and border sites in Canada."
        ),
    )
    states: list[str] = Field([], description="Postal codes, e.g. `IA`. Empty: any state.")
    huc2: list[str] = Field([], description="Two-digit HUC regions, e.g. `07`. Empty: any.")

    @field_validator("states")
    @classmethod
    def _states(cls, states: list[str]) -> list[str]:
        states = [s.strip().upper() for s in states]
        unknown = [s for s in states if s not in POSTAL_TO_NAME]
        if unknown:
            raise ValueError(f"unknown state code(s): {', '.join(unknown)}")
        return sorted(set(states))

    @field_validator("huc2")
    @classmethod
    def _huc2(cls, regions: list[str]) -> list[str]:
        regions = [str(r).strip().zfill(2) for r in regions]
        unknown = [r for r in regions if r not in HUC2_NAMES]
        if unknown:
            raise ValueError(f"unknown HUC-2 region(s): {', '.join(unknown)}")
        return sorted(set(regions))


class DiscoverIn(BaseModel):
    variables: list[VariableIn] = Field(min_length=1, max_length=8)
    start: date | None = Field(None, description="First day of the study window.")
    end: date | None = Field(None, description="Last day of the study window.")
    statistic: str = Field("00003", pattern=r"^\d{5}$", description="00003 = daily mean.")
    primary_only: bool = Field(
        True, description="Use only each site's primary series (not extra sensors)."
    )
    area: AreaIn = AreaIn()
    site_groups: list[SiteGroup] = Field([], description="Empty: every site type.")
    min_overlap_days: int = Field(
        0, ge=0, description="Days on which every variable has a series, at least."
    )
    study_site_number_rule: bool = Field(
        False, description="Drop 15+ digit site numbers, as the published study did."
    )
    include_sites: bool = Field(True, description="Return the site list, not just counts.")
    refresh: bool = Field(False, description="Re-read series lists from USGS now.")

    @model_validator(mode="after")
    def _check(self) -> DiscoverIn:
        if self.start and self.end and self.start > self.end:
            raise ValueError("start must be on or before end")
        keys = [v.key for v in self.variables]
        if len(set(keys)) != len(keys):
            raise ValueError("each variable needs its own key")
        seen: dict[str, str] = {}
        for v in self.variables:
            for c in v.codes:
                if c in seen:
                    raise ValueError(f"code {c} is in both {seen[c]!r} and {v.key!r}")
                seen[c] = v.key
        return self

    def to_query(self) -> disc.DiscoveryQuery:
        return disc.DiscoveryQuery(
            variables=tuple(disc.Variable(v.key, v.label, tuple(v.codes)) for v in self.variables),
            start=self.start,
            end=self.end,
            statistic_id=self.statistic,
            primary_only=self.primary_only,
            area=disc.Area(self.area.scope, tuple(self.area.states), tuple(self.area.huc2)),
            site_groups=tuple(self.site_groups),
            min_overlap_days=self.min_overlap_days,
            study_site_number_rule=self.study_site_number_rule,
        )


def _column(values: pd.Series) -> list:
    """A column as JSON-ready values: NaN/NaT -> null, dates -> YYYY-MM-DD, floats rounded."""
    if pd.api.types.is_datetime64_any_dtype(values):
        return [None if pd.isna(v) else v.strftime("%Y-%m-%d") for v in values]
    if pd.api.types.is_float_dtype(values):
        return [None if np.isnan(v) else round(float(v), 5) for v in values]
    if pd.api.types.is_integer_dtype(values):
        return [int(v) for v in values]
    return [None if pd.isna(v) else v for v in values]


def result_json(result: disc.DiscoveryResult, *, include_sites: bool = True) -> dict:
    out: dict = {
        "count": result.count,
        "notes": result.notes,
        "bottleneck": result.bottleneck,
        "variables": [v.to_dict() for v in result.variables],
        "facets": result.facets,
        "undated_only": result.undated_only,
        "series_lists": result.series_info,
    }
    if include_sites:
        sites = result.sites
        columns = {col: _column(sites[col]) for col in sites.columns}
        per_var = {}
        for key, table in result.site_variables.items():
            t = table.reindex(sites["site_id"])
            per_var[key] = {
                "codes": _column(t["codes"]),
                "series": [0 if pd.isna(v) else int(v) for v in t["series"]],
                "first": _column(t["first"]),
                "last": _column(t["last"]),
            }
        out["sites"] = {**columns, "variables": per_var}
    return out


@router.post("")
def discover_sites(body: DiscoverIn, request: Request) -> dict:
    """Sites that measure every variable in the window, with filter counts and notes.

    Sites come back column by column (`sites.lat[i]` belongs with `sites.site_id[i]`),
    which is compact and plots directly. Series lists are cached for a day, so repeated
    calls while the user changes filters cost no USGS requests.
    """
    state = request.app.state
    before = state.usgs.stats.requests
    result = disc.discover(body.to_query(), state.series, state.locations, refresh=body.refresh)
    out = result_json(result, include_sites=body.include_sites)
    out["usgs_requests"] = state.usgs.stats.requests - before
    return out


@router.get("/options")
def discover_options() -> dict:
    """The choices behind the filter buttons: scopes, states, HUC-2 regions, site types."""
    return disc.options()


@router.get("/published-study")
def published_study() -> dict:
    """The published nitrate study's site rule, as a ready-made discovery request."""
    q = disc.published_study_query()
    return {
        "variables": [
            {"key": v.key, "label": v.label, "codes": list(v.codes)} for v in q.variables
        ],
        "start": q.start.isoformat(),
        "end": q.end.isoformat(),
        "statistic": q.statistic_id,
        "primary_only": q.primary_only,
        "area": {"scope": q.area.scope, "states": list(q.area.states), "huc2": []},
        "site_groups": [],
        "min_overlap_days": 0,
        "study_site_number_rule": q.study_site_number_rule,
    }
