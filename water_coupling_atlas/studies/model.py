"""What a study is: its variables, which one is the response, its window, area and rules.

A study is stored as ``study.json``; everything it produces (sites, daily values, results)
is rebuilt from it. The *response* is the variable being explained (nitrate in the
research); every other variable is a *driver*. Explore can still swap the response in one
click, because the engine computes every ordering.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from ..analysis.engine import EngineSettings
from ..data.variables import CleaningRules
from ..schemas import AreaIn, SiteGroup, VariableIn, check_variables
from ..usgs.discovery import Area, DiscoveryQuery, Variable


class StudyRules(BaseModel):
    """How sites are chosen, values cleaned and metrics computed."""

    statistic: str = Field("00003", pattern=r"^\d{5}$", description="00003 = daily mean.")
    primary_only: bool = Field(True, description="Only each site's primary series.")
    approval: Literal["any", "approved"] = Field(
        "any", description="`approved`: leave out provisional values."
    )
    censored: Literal["keep", "half", "drop"] = Field(
        "keep", description="Values below (or above) the reporting limit."
    )
    estimated: Literal["keep", "drop"] = "keep"
    min_overlap_days: int = Field(
        0, ge=0, description="Skip sites whose variables' records overlap fewer days."
    )
    min_paired_days: int = Field(30, ge=4, le=3650, description="Needed for MI.")
    min_paired_days_seasons_months: int | None = Field(
        None, ge=4, le=3650, description="For seasons and months only; null = the same."
    )
    constant_series: Literal["nan", "zero"] = Field(
        "nan", description="MI of a series that never changes: none (`nan`) or 0."
    )
    study_site_number_rule: bool = Field(
        False, description="Drop 15+ digit site numbers, as the published study did."
    )

    def engine(self) -> EngineSettings:
        return EngineSettings(
            min_paired_days=self.min_paired_days,
            min_paired_days_seasons_months=self.min_paired_days_seasons_months,
            constant_series=self.constant_series,
        )

    def cleaning(self) -> CleaningRules:
        return CleaningRules(
            approval=self.approval, censored=self.censored, estimated=self.estimated
        )


class StudyIn(BaseModel):
    """What a researcher chooses. Sent to create or change a study."""

    name: str = Field(min_length=1, max_length=120, examples=["Nitrate and streamflow"])
    description: str = Field("", max_length=2000)
    variables: list[VariableIn] = Field(
        min_length=2, max_length=6, description="The response and its drivers."
    )
    response: str = Field(description="Key of the variable being explained.")
    start: date | None = Field(None, description="First day; null = each record's start.")
    end: date | None = Field(None, description="Last day; null = the day the study is built.")
    area: AreaIn = AreaIn()
    site_groups: list[SiteGroup] = Field([], description="Empty: every site type.")
    lags: list[int] = Field(
        [0],
        description="Driver leads in days (0 always included): pairs the response on day t "
        "with each driver on day t - lag.",
    )
    rules: StudyRules = StudyRules()

    @field_validator("lags")
    @classmethod
    def _lags(cls, lags: list[int]) -> list[int]:
        out = sorted({0, *(int(x) for x in lags)})
        if any(abs(x) > 365 for x in out):
            raise ValueError("lags must be within a year (-365 to 365 days)")
        if len(out) > 4:
            raise ValueError("at most three lags besides 0")
        return out

    @model_validator(mode="after")
    def _check(self) -> StudyIn:
        check_variables(self.variables)
        if self.response not in {v.key for v in self.variables}:
            raise ValueError(f"the response {self.response!r} is not one of the variables")
        if self.start and self.end and self.start > self.end:
            raise ValueError("start must be on or before end")
        return self

    # -- conversions to the engine's terms ----------------------------------------------
    @property
    def drivers(self) -> list[str]:
        return [v.key for v in self.variables if v.key != self.response]

    def domain_variables(self) -> list[Variable]:
        return [
            Variable(
                v.key, v.label, tuple(v.codes), tuple(v.valid_range) if v.valid_range else None
            )
            for v in self.variables
        ]

    def window(self, today: date | None = None) -> tuple[date | None, date]:
        return self.start, self.end or (today or datetime.now(UTC).date())

    def discovery_query(self, today: date | None = None) -> DiscoveryQuery:
        start, end = self.window(today)
        return DiscoveryQuery(
            variables=tuple(self.domain_variables()),
            start=start,
            end=end,
            statistic_id=self.rules.statistic,
            primary_only=self.rules.primary_only,
            area=Area(self.area.scope, tuple(self.area.states), tuple(self.area.huc2)),
            site_groups=tuple(self.site_groups),
            min_overlap_days=self.rules.min_overlap_days,
            study_site_number_rule=self.rules.study_site_number_rule,
        )

    def definition_hash(self) -> str:
        """Changes whenever anything that affects the results changes: not the name or
        description, and not a saved study's id or timestamps."""
        fields = set(StudyIn.model_fields) - {"name", "description"}
        body = self.model_dump(mode="json", include=fields)
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]


class Study(StudyIn):
    id: str
    template: str | None = None
    created: datetime
    updated: datetime
