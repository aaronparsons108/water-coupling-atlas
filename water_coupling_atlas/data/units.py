"""Putting a variable's codes on one unit.

A variable can mix codes measured in different units: the six nitrate codes are three
concentrations (mg/L as N), two loads in pounds per day and one in short tons per day.
The planner picks one target unit and says how each code gets there:

- **A concentration wins whenever the variable has one.** Loads become concentrations with
  that day's streamflow, C = L / (Q x f), never the other way round (v1 picked lb/day on a
  tie: audit A5).
- Otherwise the unit family with the most sites of daily data wins, and codes in the same
  family convert by a factor (deg F -> deg C, m3/s -> ft3/s, ug/L -> mg/L, m -> ft).
- A chemical basis is part of the unit: "mg/L as N" and "mg/L as P" never mix.
- Codes that can't be put on the target unit are left out, and the plan says so.

The load factors are the published study's: 1 ft3/s x 1 mg/L = 5.3937 lb/day =
0.002697 short tons/day (= 2.4466 kg/day).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field

import numpy as np

from ..usgs.catalog import ParameterCatalog

STREAMFLOW = "00060"

# load unit -> how much of it 1 ft3/s carries at 1 mg/L
LOAD_PER_CFS_MGL = {"lb/day": 5.3937, "ton/day": 0.002697, "kg/day": 2.4466, "g/day": 2446.6}

# raw unit (lower case) -> (family, canonical name, scale to the family's base, offset)
_UNITS: dict[str, tuple[str, str, float, float]] = {
    "mg/l": ("concentration", "mg/l", 1.0, 0.0),
    "g/m3": ("concentration", "mg/l", 1.0, 0.0),
    "ug/l": ("concentration", "ug/l", 0.001, 0.0),
    "lb/day": ("load", "lb/day", 1.0, 0.0),
    "lb/d": ("load", "lb/day", 1.0, 0.0),
    "tons/day": ("load", "ton/day", 1.0, 0.0),
    "ton/d": ("load", "ton/day", 1.0, 0.0),
    "kg/d": ("load", "kg/day", 1.0, 0.0),
    "kg/day": ("load", "kg/day", 1.0, 0.0),
    "g/day": ("load", "g/day", 1.0, 0.0),
    "ft3/s": ("flow", "ft3/s", 1.0, 0.0),
    "m3/sec": ("flow", "m3/sec", 35.3146667, 0.0),
    "ft3/day": ("flow", "ft3/day", 1.0 / 86400.0, 0.0),
    "deg c": ("temperature", "deg C", 1.0, 0.0),
    "deg f": ("temperature", "deg F", 5.0 / 9.0, -32.0 * 5.0 / 9.0),
    "ft": ("length", "ft", 1.0, 0.0),
    "m": ("length", "m", 3.2808399, 0.0),
    "in": ("length", "in", 1.0 / 12.0, 0.0),
    "inches": ("length", "in", 1.0 / 12.0, 0.0),
    "mm": ("length", "mm", 0.0032808399, 0.0),
    "us/cm @25c": ("conductance", "uS/cm @25C", 1.0, 0.0),
    "ds/m": ("conductance", "dS/m", 1000.0, 0.0),
}
# Loads scale to lb/day through the same constants, so tons and pounds stay consistent.
for _raw, (_family, _name, _scale, _offset) in list(_UNITS.items()):
    if _family == "load":
        _UNITS[_raw] = (_family, _name, LOAD_PER_CFS_MGL["lb/day"] / LOAD_PER_CFS_MGL[_name], 0.0)
# How each family's base unit is shown.
_BASE_LABEL = {
    "concentration": "mg/L",
    "load": "lb/day",
    "flow": "ft³/s",
    "temperature": "°C",
    "length": "ft",
    "conductance": "µS/cm at 25 °C",
}
_HAS_BASIS = {"concentration", "load"}


@dataclass(frozen=True)
class ParsedUnit:
    raw: str
    family: str  # concentration, load, flow, temperature, length, conductance, or the raw unit
    name: str  # canonical unit name within the family
    basis: str  # chemical basis ("N", "P", ...) for concentrations and loads, else ""
    scale: float
    offset: float

    @property
    def key(self) -> tuple[str, str]:
        return (self.family, self.basis)


def parse_unit(raw: str | None) -> ParsedUnit:
    """``"lb/d as N"`` -> load in lb/day, basis N. Unknown units only match themselves."""
    text = (raw or "").strip()
    low = text.lower()
    for unit in sorted(_UNITS, key=len, reverse=True):
        if low == unit or (low.startswith(unit + " ") and _UNITS[unit][0] in _HAS_BASIS):
            family, name, scale, offset = _UNITS[unit]
            rest = text[len(unit) :].strip()
            basis = rest[2:].strip() if rest.lower().startswith("as") else rest
            return ParsedUnit(text, family, name, basis, scale, offset)
    return ParsedUnit(text, text or "unknown", text, "", 1.0, 0.0)


def unit_label(family: str, basis: str = "") -> str:
    label = _BASE_LABEL.get(family, family)
    return f"{label} as {basis}" if basis else label


@dataclass(frozen=True)
class CodeConversion:
    code: str
    unit: str  # as USGS writes it
    kind: str  # "same", "scale", "load_to_concentration" or "excluded"
    scale: float = 1.0
    offset: float = 0.0
    per_flow: float | None = None  # load units per (ft3/s x mg/L), for loads

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class UnitPlan:
    target: str  # e.g. "mg/L as N"
    family: str
    basis: str
    conversions: dict[str, CodeConversion]
    notes: list[str] = field(default_factory=list)

    @property
    def needs_flow(self) -> bool:
        return any(c.kind == "load_to_concentration" for c in self.conversions.values())

    @property
    def codes(self) -> list[str]:
        """Codes that make it into the variable."""
        return [c for c, conv in self.conversions.items() if conv.kind != "excluded"]

    @property
    def excluded(self) -> list[str]:
        return [c for c, conv in self.conversions.items() if conv.kind == "excluded"]

    def convert(self, code: str, values: np.ndarray, flow: np.ndarray | None = None):
        """Values of ``code`` in the target unit. Loads need that day's flow (ft3/s);
        where flow is missing or not positive the result is NaN (the study's rule)."""
        conv = self.conversions[code]
        values = np.asarray(values, dtype="float64")
        if conv.kind == "excluded":
            return np.full(values.shape, np.nan)
        if conv.kind == "load_to_concentration":
            if flow is None:
                raise ValueError(f"{code} is a load: converting it needs streamflow")
            q = np.asarray(flow, dtype="float64")
            with np.errstate(invalid="ignore", divide="ignore"):
                return np.where(q > 0, values / (q * conv.per_flow), np.nan)
        return values * conv.scale + conv.offset

    def to_dict(self) -> dict:
        return {
            "target": self.target,
            "family": self.family,
            "basis": self.basis,
            "needs_flow": self.needs_flow,
            "codes": self.codes,
            "excluded": self.excluded,
            "conversions": [c.to_dict() for c in self.conversions.values()],
            "notes": self.notes,
        }


def plan_units(codes: list[str], catalog: ParameterCatalog) -> UnitPlan:
    """Choose the target unit for ``codes`` and how to convert each one."""
    parsed: dict[str, ParsedUnit] = {}
    sites: dict[str, int] = {}
    for code in codes:
        p = catalog.get(code)
        parsed[code] = parse_unit(p.unit if p else None)
        sites[code] = p.daily_sites if p else 0

    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for code, unit in parsed.items():
        groups[unit.key].append(code)

    def weight(key: tuple[str, str]) -> tuple:
        members = groups[key]
        return (sum(sites[c] for c in members), len(members), key)

    concentration = [k for k in groups if k[0] == "concentration"]
    if concentration:
        family, basis = max(concentration, key=weight)
    else:
        family, basis = max(groups, key=weight)
    target = unit_label(family, basis)

    conversions: dict[str, CodeConversion] = {}
    for code in codes:
        u = parsed[code]
        if u.key == (family, basis):
            exact = u.scale == 1.0 and u.offset == 0.0
            conversions[code] = CodeConversion(
                code, u.raw, "same" if exact else "scale", u.scale, u.offset
            )
        elif family == "concentration" and u.family == "load" and u.basis == basis:
            conversions[code] = CodeConversion(
                code, u.raw, "load_to_concentration", per_flow=LOAD_PER_CFS_MGL[u.name]
            )
        else:
            conversions[code] = CodeConversion(code, u.raw, "excluded")

    plan = UnitPlan(target, family, basis, conversions)
    plan.notes = _notes(plan)
    return plan


def _notes(plan: UnitPlan) -> list[str]:
    by_kind: dict[str, list[str]] = defaultdict(list)
    for c in plan.conversions.values():
        by_kind[c.kind].append(c.code)
    notes = [f"Values are in {plan.target}."]
    if by_kind["load_to_concentration"]:
        codes = ", ".join(by_kind["load_to_concentration"])
        notes.append(
            f"Loads ({codes}) are converted to {plan.target} using that day's streamflow; "
            "days without streamflow, or with zero or negative flow, are left out."
        )
    if by_kind["scale"]:
        parts = [f"{c} ({plan.conversions[c].unit})" for c in by_kind["scale"]]
        notes.append(f"Converted to {plan.target}: {', '.join(parts)}.")
    if by_kind["excluded"]:
        parts = [f"{c} ({plan.conversions[c].unit or 'no unit'})" for c in by_kind["excluded"]]
        notes.append(f"Left out, because they can't be put on {plan.target}: {', '.join(parts)}.")
    return notes
