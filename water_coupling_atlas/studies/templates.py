"""Ready-made studies: one click to a working study, then edit as you like."""

from __future__ import annotations

from datetime import date

from ..data.variables import presets
from ..schemas import AreaIn, VariableIn
from ..usgs.regions import STUDY_STATES
from .model import StudyIn, StudyRules

# The published study's choices (vault: Methods - Exact Rules, Study Quirks).
PUBLISHED_RULES = StudyRules(
    primary_only=False,  # every series and labelled sensor was averaged
    min_paired_days_seasons_months=15,  # seasonal_site_analysis.py's default
    constant_series="zero",
    study_site_number_rule=True,
)
PUBLISHED_AREA = AreaIn(scope="conus", states=list(STUDY_STATES))
PUBLISHED_WINDOW = (date(2008, 1, 1), date(2026, 2, 26))


def _variable(key: str) -> VariableIn:
    p = presets()[key]
    return VariableIn(
        key=key,
        label=p["label"],
        codes=p["codes"],
        valid_range=tuple(p["valid_range"]) if p.get("valid_range") else None,
    )


def templates() -> dict[str, dict]:
    """Template id -> {title, summary, size, study (StudyIn)}."""
    nitrate, flow, do = (
        _variable(k) for k in ("nitrate_nitrite", "streamflow", "dissolved_oxygen")
    )
    return {
        "published-nitrate-streamflow": {
            "title": "Nitrate and streamflow (the published study)",
            "summary": "Daily nitrate + nitrite and streamflow at every USGS site in the lower "
            "48 states, 2008-2026, with the published study's rules. Reproduces its maps "
            "and tables.",
            "size": "about 170 sites · about 35 USGS requests",
            "study": StudyIn(
                name="Nitrate and streamflow",
                description="The published nitrate study: how much daily streamflow explains "
                "daily nitrate + nitrite, site by site, 2008-01-01 to 2026-02-26.",
                variables=[nitrate, flow],
                response="nitrate_nitrite",
                start=PUBLISHED_WINDOW[0],
                end=PUBLISHED_WINDOW[1],
                area=PUBLISHED_AREA,
                rules=PUBLISHED_RULES,
            ),
        },
        "published-nitrate-streamflow-oxygen": {
            "title": "Nitrate, streamflow and dissolved oxygen",
            "summary": "The published study plus dissolved oxygen (Peishi's tasks): which "
            "explains nitrate better, streamflow or oxygen? Only sites measuring all three.",
            "size": "about 75 sites · about 20 USGS requests",
            "study": StudyIn(
                name="Nitrate, streamflow and dissolved oxygen",
                description="Nitrate + nitrite against streamflow and dissolved oxygen, "
                "2008-01-01 to 2026-02-26, with the published study's rules. (The research "
                "paired nitrate with oxygen only on days that also had streamflow; here "
                "every day with both counts.)",
                variables=[nitrate, flow, do],
                response="nitrate_nitrite",
                start=PUBLISHED_WINDOW[0],
                end=PUBLISHED_WINDOW[1],
                area=PUBLISHED_AREA,
                rules=PUBLISHED_RULES,
            ),
        },
        "temperature-oxygen": {
            "title": "Water temperature and dissolved oxygen",
            "summary": "A study beyond nitrate: how much water temperature explains dissolved "
            "oxygen, with the response a day behind as well. A large study.",
            "size": "about 1,000 sites · about 200 USGS requests",
            "study": StudyIn(
                name="Water temperature and dissolved oxygen",
                description="Dissolved oxygen against water temperature since 2015 in the "
                "lower 48 states, with v2's default rules; also with temperature leading "
                "oxygen by one day.",
                variables=[do, _variable("water_temperature")],
                response="dissolved_oxygen",
                start=date(2015, 1, 1),
                lags=[0, 1],
            ),
        },
    }
