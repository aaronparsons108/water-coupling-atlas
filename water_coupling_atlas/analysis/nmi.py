"""Normalized mutual information: how much of the response's uncertainty the driver explains.

U(R | D) = I(R; D) / H(R), in [0, 1], the research's uncertainty coefficient (Peishi's
"normalized MI"), with R the response (nitrate in the study) and D the driver.

**Bias-corrected (the default)** — nitro/normalized_mi.py ``normalized_mi_adjusted``:
16 equal-count bins per axis, so H(R) stays near ln 16 whatever the record length; and
the MI that remains when the driver is shuffled 100 times (the permutation null) is
subtracted. The shuffles are seeded from the site number, so results are reproducible
and don't depend on the order sites are computed in.

**Uncorrected (for comparison only)** — ``normalized_mi``: Freedman-Diaconis histograms.
Their bin width shrinks with record length, so U partly measures how long a site has
been monitored (vault: "Normalized MI and Record-Length Bias").

This module gives the research's numbers bit for bit (tests compare against a copy of
the research code), but computes each shuffle as a ``bincount`` of precomputed bin
indices instead of a new 2-D histogram: about 20x faster. A shuffle's permutation
depends only on the array length and the generator, so shuffling bin indices pairs
exactly as shuffling the values did.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

BINS = 16
PERMUTATIONS = 100
_FD_MIN_BINS, _FD_MAX_BINS = 2, 256


def site_seed(site_number: str) -> int:
    """The research's seed: first 8 hex digits of md5 of the site number, leading zeros
    removed ("03159500" and "3159500" both -> md5("3159500"))."""
    s = str(site_number).strip()
    if s.isdigit():
        s = s.lstrip("0") or "0"
    return int(hashlib.md5(s.encode()).hexdigest()[:8], 16)


@dataclass(frozen=True)
class Normalized:
    u: float  # U(R|D) in [0, 1]
    i: float  # MI in nats (bias-corrected: after subtracting the null)
    h: float  # entropy of the response, nats
    null: float = float("nan")  # mean MI of the shuffles (bias-corrected only)
    p: float = float("nan")  # permutation p-value (bias-corrected only)
    reason: str | None = None


def _mi_from_joint(joint: np.ndarray) -> float:
    """Plug-in MI (nats) from joint counts; the research's arithmetic, step for step."""
    total = joint.sum()
    if total == 0:
        return float("nan")
    p_xy = joint / total
    p_x = p_xy.sum(axis=1, keepdims=True)
    p_y = p_xy.sum(axis=0, keepdims=True)
    denom = p_x * p_y
    mask = (p_xy > 0) & (denom > 0)
    return max(float(np.sum(p_xy[mask] * np.log(p_xy[mask] / denom[mask]))), 0.0)


def _mi_batch(joints: np.ndarray) -> list[float]:
    """:func:`_mi_from_joint` for a stack of joint tables, with identical arithmetic per
    table (same element-wise steps, same reduction order, same masked sum)."""
    totals = joints.sum(axis=(1, 2))  # whole numbers: exact in any order
    p_xy = joints / totals[:, None, None]
    p_x = p_xy.sum(axis=2, keepdims=True)
    p_y = p_xy.sum(axis=1, keepdims=True)
    denom = p_x * p_y
    mask = (p_xy > 0) & (denom > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        terms = p_xy * np.log(p_xy / denom)
    return [max(float(np.sum(t[m])), 0.0) for t, m in zip(terms, mask, strict=True)]


def _entropy_from_counts(counts: np.ndarray) -> float:
    total = counts.sum()
    if total == 0:
        return float("nan")
    p = counts[counts > 0] / total
    return float(-np.sum(p * np.log(p)))


def eqprob_edges(a: np.ndarray, k: int = BINS) -> np.ndarray:
    """Equal-count bin edges, widened by 1e-9 at the ends; ties collapse edges."""
    if a.size < 2:
        return np.array([-np.inf, np.inf])
    e = np.quantile(a, np.linspace(0.0, 1.0, k + 1))
    e[0] -= 1e-9
    e[-1] += 1e-9
    return np.unique(e)


def _bin_index(a: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """np.histogram's bin for each value: e[i] <= v < e[i+1], last bin closed."""
    idx = np.searchsorted(edges, a, side="right") - 1
    return np.clip(idx, 0, len(edges) - 2)


def adjusted(
    response: np.ndarray,
    driver: np.ndarray,
    *,
    seed: int,
    bins: int = BINS,
    permutations: int = PERMUTATIONS,
) -> Normalized:
    """Bias-corrected U(response | driver). Inputs are paired and finite."""
    a = np.asarray(response, dtype=float)
    b = np.asarray(driver, dtype=float)
    ex, ey = eqprob_edges(a, bins), eqprob_edges(b, bins)
    nx, ny = len(ex) - 1, len(ey) - 1
    ix, iy = _bin_index(a, ex), _bin_index(b, ey)
    h = _entropy_from_counts(np.bincount(ix, minlength=nx).astype(float))

    joint = np.bincount(ix * ny + iy, minlength=nx * ny).reshape(nx, ny).astype(float)
    i = _mi_from_joint(joint)
    if not np.isfinite(h) or not np.isfinite(i):
        return Normalized(float("nan"), i, h, reason="no_data")
    # The research shuffles one array again and again; same sequence here, then every
    # shuffle's joint histogram is counted in one go.
    rng = np.random.default_rng(seed)
    shuffled = iy.copy()
    perms = np.empty((permutations, len(iy)), dtype=np.intp)
    for k in range(permutations):
        rng.shuffle(shuffled)
        perms[k] = shuffled
    cells = (ix * ny + perms) + (np.arange(permutations)[:, None] * (nx * ny))
    joints = np.bincount(cells.ravel(), minlength=permutations * nx * ny)
    shuffled_mi = _mi_batch(joints.reshape(permutations, nx, ny).astype(float))
    null = 0.0
    above = 0
    for m in shuffled_mi:  # summed in order, as the research did
        null += m
        above += m >= i
    i_db = max(i - null / permutations, 0.0)
    p = (above + 1) / (permutations + 1)
    if h <= 1e-12:
        return Normalized(float("nan"), i_db, h, null / permutations, p, "constant_series")
    return Normalized(float(np.clip(i_db / h, 0.0, 1.0)), i_db, h, null / permutations, p)


def fd_bins(a: np.ndarray) -> int:
    """Freedman-Diaconis bin count with the research's Sturges fallback, in [2, 256]."""
    n = a.size
    if n < 2:
        return _FD_MIN_BINS
    data_range = float(a.max() - a.min())
    if data_range <= 0:
        return _FD_MIN_BINS
    q75, q25 = np.percentile(a, [75, 25])
    iqr = float(q75 - q25)
    n_bins = 0
    if iqr > 0:
        h = 2.0 * iqr / (n ** (1.0 / 3.0))
        n_bins = int(np.ceil(data_range / h)) if h > 0 else 0
    if n_bins < _FD_MIN_BINS:
        n_bins = int(np.ceil(np.log2(n) + 1))
    return int(np.clip(n_bins, _FD_MIN_BINS, _FD_MAX_BINS))


def uncorrected(response: np.ndarray, driver: np.ndarray) -> Normalized:
    """Freedman-Diaconis U(response | driver): biased by record length; comparison only."""
    a = np.asarray(response, dtype=float)
    b = np.asarray(driver, dtype=float)
    counts, _ = np.histogram(a, bins=fd_bins(a))
    h = _entropy_from_counts(counts)
    joint, _, _ = np.histogram2d(a, b, bins=[fd_bins(a), fd_bins(b)])
    i = _mi_from_joint(joint)
    if not np.isfinite(h) or h <= 1e-12 or not np.isfinite(i):
        return Normalized(float("nan"), i, h, reason="constant_series")
    return Normalized(float(np.clip(i / h, 0.0, 1.0)), i, h)
