"""The USGS parameter-code catalog and its search.

The catalog is a bundled snapshot (``resources/parameter_codes.parquet``, rebuilt by
``scripts/build_catalog.py``), so searching works offline and instantly. Each code
carries how many monitoring locations have *daily* data for it; only ~260 of ~19,700
codes have any, and those are the ones this app can analyse.

Search ranks, best first:

1. an exact parameter code (``99133``)
2. a plain-language synonym (``streamflow`` → 00060), in the synonym list's order
3. every query word found in the code's short name
4. every query word found in its long description

and, within each tier, codes with more sites of daily data come first. That is what puts
the in-situ nitrate sensor (99133, ~200 sites) ahead of lab-only nitrate codes when
someone types "nitrate".
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

import pandas as pd

RESOURCES = Path(__file__).resolve().parent.parent / "resources"
SNAPSHOT = RESOURCES / "parameter_codes.parquet"
SNAPSHOT_MANIFEST = RESOURCES / "parameter_codes.json"
SYNONYMS = RESOURCES / "synonyms.json"

# USGS parameter group codes, spelled out.
GROUPS = {
    "PHY": "Physical",
    "INN": "Inorganics, major, non-metals",
    "INM": "Inorganics, major, metals",
    "IMN": "Inorganics, minor, non-metals",
    "IMM": "Inorganics, minor, metals",
    "NUT": "Nutrients",
    "SED": "Sediment",
    "BIO": "Biological",
    "MBI": "Microbiological",
    "OOT": "Organics, other",
    "OPE": "Organics, pesticide",
    "OPC": "Organics, PCBs",
    "RAD": "Radiochemical",
    "STI": "Stable isotopes",
    "TOX": "Toxicity",
    "INF": "Information",
    "POP": "Population/community",
    "XXX": "Not specified",
}

TIER_CODE, TIER_SYNONYM, TIER_NAME, TIER_DESCRIPTION = 4, 3, 2, 1
_WORD = re.compile(r"[a-z0-9]+")
# Query words shorter than this must match a whole word ("ph" must not match "nephelometric").
_WHOLE_WORD_BELOW = 3


@dataclass(frozen=True)
class Parameter:
    code: str
    name: str
    description: str
    unit: str
    group: str
    group_label: str
    daily_sites: int
    daily_sites_active: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SearchHit:
    parameter: Parameter
    match: str  # "code", "synonym", "name" or "description"
    matched_term: str | None = None

    def to_dict(self) -> dict:
        return {**self.parameter.to_dict(), "match": self.match, "matched_term": self.matched_term}


def _normalize(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


def _contains_word(words: tuple[str, ...], token: str) -> bool:
    """``token`` starts a word in ``words`` (or equals one, for very short tokens)."""
    if len(token) < _WHOLE_WORD_BELOW:
        return token in words
    return any(w.startswith(token) for w in words)


class ParameterCatalog:
    def __init__(
        self, table: pd.DataFrame, synonyms: dict[str, list[str]], built_at: str | None = None
    ):
        self.built_at = built_at
        self._params: dict[str, Parameter] = {}
        for row in table.itertuples(index=False):
            group = str(row.group or "")
            self._params[str(row.code)] = Parameter(
                code=str(row.code),
                name=str(row.name or ""),
                description=str(row.description or ""),
                unit=str(row.unit or ""),
                group=group,
                group_label=GROUPS.get(group, group),
                daily_sites=int(row.daily_sites),
                daily_sites_active=int(row.daily_sites_active),
            )
        # Lower-cased word lists, computed once.
        self._name_words = {c: tuple(_normalize(p.name).split()) for c, p in self._params.items()}
        self._desc_words = {
            c: tuple(_normalize(p.description).split()) for c, p in self._params.items()
        }
        self._synonyms = {
            _normalize(k): [c for c in v if c in self._params]
            for k, v in synonyms.items()
            if not k.startswith("_")
        }

    # -- construction ------------------------------------------------------------------
    @classmethod
    def from_snapshot(
        cls, path: Path = SNAPSHOT, synonyms_path: Path = SYNONYMS
    ) -> ParameterCatalog:
        table = pd.read_parquet(path)
        synonyms = json.loads(synonyms_path.read_text(encoding="utf-8"))
        built_at = None
        manifest = path.with_suffix(".json")
        if manifest.exists():
            built_at = json.loads(manifest.read_text(encoding="utf-8")).get("built_at")
        return cls(table, synonyms, built_at)

    # -- lookups -----------------------------------------------------------------------
    def __len__(self) -> int:
        return len(self._params)

    def get(self, code: str) -> Parameter | None:
        code = str(code).strip()
        return self._params.get(code.zfill(5) if code.isdigit() else code)

    def synonym_terms(self) -> list[str]:
        return sorted(self._synonyms)

    # -- search ------------------------------------------------------------------------
    def search(self, query: str, *, limit: int = 20, daily_only: bool = True) -> list[SearchHit]:
        """Parameters matching ``query``, best first.

        With ``daily_only`` (the default) codes without any daily data are left out,
        except an exact code match, which is always returned so a user who types a code
        learns whether it has daily data rather than seeing nothing.
        """
        q = _normalize(query or "")
        if not q:
            return self._popular(limit, daily_only)

        best: dict[str, tuple[int, int, SearchHit]] = {}

        def offer(code: str, tier: int, order: int, hit: SearchHit) -> None:
            current = best.get(code)
            if current is None or (tier, -order) > (current[0], -current[1]):
                best[code] = (tier, order, hit)

        compact = q.replace(" ", "")
        if compact.isdigit() and len(compact) <= 5:
            p = self._params.get(compact.zfill(5))
            if p:
                offer(p.code, TIER_CODE, 0, SearchHit(p, "code"))

        for term, codes in self._synonyms.items():
            if self._synonym_matches(q, term):
                for order, code in enumerate(codes):
                    offer(code, TIER_SYNONYM, order, SearchHit(self._params[code], "synonym", term))

        words = q.split()
        for code, p in self._params.items():
            if all(_contains_word(self._name_words[code], w) for w in words):
                offer(code, TIER_NAME, 0, SearchHit(p, "name"))
            elif all(_contains_word(self._desc_words[code], w) for w in words):
                offer(code, TIER_DESCRIPTION, 0, SearchHit(p, "description"))

        ranked = sorted(
            best.values(),
            key=lambda t: (-t[0], t[1], -t[2].parameter.daily_sites, t[2].parameter.code),
        )
        hits = [
            hit
            for tier, _, hit in ranked
            if not daily_only or hit.parameter.daily_sites > 0 or tier == TIER_CODE
        ]
        return hits[:limit]

    @staticmethod
    def _synonym_matches(q: str, term: str) -> bool:
        if q == term:
            return True
        if len(q) >= 3 and term.startswith(q):  # "stream" -> streamflow, "temp" -> temperature
            return True
        return f" {term} " in f" {q} "  # "nitrate concentration" contains "nitrate"

    def _popular(self, limit: int, daily_only: bool) -> list[SearchHit]:
        params = sorted(self._params.values(), key=lambda p: (-p.daily_sites, p.code))
        if daily_only:
            params = [p for p in params if p.daily_sites > 0]
        return [SearchHit(p, "popular") for p in params[:limit]]


@lru_cache(maxsize=1)
def get_catalog() -> ParameterCatalog:
    """The bundled catalog, loaded once per process."""
    return ParameterCatalog.from_snapshot()
