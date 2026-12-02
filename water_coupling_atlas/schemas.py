"""Request pieces shared by the discovery and study APIs: variables, areas, site types."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .usgs.regions import HUC2_NAMES, POSTAL_TO_NAME

# Must match usgs.locations.SITE_GROUPS (a test checks).
SiteGroup = Literal["stream", "lake", "estuary", "spring", "well", "other"]


class VariableIn(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$", examples=["nitrate"])
    label: str = Field(min_length=1, max_length=80, examples=["Nitrate + nitrite"])
    codes: list[str] = Field(min_length=1, max_length=20, examples=[["99133", "00631"]])
    valid_range: tuple[float | None, float | None] | None = Field(
        None,
        description="Plausible values (low, high; either may be null). Values outside are "
        "left out when daily values are built. Ignored by discovery.",
    )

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

    @model_validator(mode="after")
    def _range(self) -> VariableIn:
        if self.valid_range is not None:
            lo, hi = self.valid_range
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"{self.key}: the plausible range's low is above its high")
        return self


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


def check_variables(variables: list[VariableIn]) -> None:
    """Every variable has its own key, and no code belongs to two variables."""
    keys = [v.key for v in variables]
    if len(set(keys)) != len(keys):
        raise ValueError("each variable needs its own key")
    seen: dict[str, str] = {}
    for v in variables:
        for c in v.codes:
            if c in seen:
                raise ValueError(f"code {c} is in both {seen[c]!r} and {v.key!r}")
            seen[c] = v.key
