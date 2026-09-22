"""Site-number canonicalization shared by the metric joins.

The two sides of a metrics join spell site numbers differently: metadata comes
from the discovered ``CandidateSite`` rows with the full NWIS id, while some
sources drop leading zeros. Joining on the raw column therefore matched nothing
for any site whose id begins with a zero, which is most of the eastern US.
Everything joins on the canonical form instead, and displays the original.
"""

from __future__ import annotations


def normalize_usgs_site_no(x) -> str:
    """Canonical site id for joins.

    Strips a trailing ``.0`` (pandas int->float reads) and leading zeros from
    digit-only ids so ``041482663`` and ``41482663`` match. Empty becomes "0".
    """
    s = str(x).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    if not s:
        return s
    if not s.isdigit():
        return s
    stripped = s.lstrip("0")
    return stripped if stripped else "0"
