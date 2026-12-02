"""The research's normalized-MI code, copied verbatim from nitro-research/nitro/normalized_mi.py
(2026-12-02), as the oracle the engine must match bit for bit. Do not edit."""

from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

# Minimum paired daily observations to report a value (matches the raw-MI floor
# in nitro.bubble_map_mutual_information.DEFAULT_MIN_PAIRED_DAYS).
MIN_PAIRED_DAYS = 30

# Guard rails on the Freedman-Diaconis bin count.
_MIN_BINS = 2
_MAX_BINS = 256


def _finite(x) -> np.ndarray:
    a = np.asarray(x, dtype=float)
    return a[np.isfinite(a)]


def fd_bins(x) -> int:
    """Freedman-Diaconis bin count, with a Sturges fallback for degenerate data.

    FD bin width h = 2 * IQR / n**(1/3); n_bins = ceil((max - min) / h). When the
    IQR (or range) is zero -- e.g. a near-constant series -- fall back to Sturges
    ceil(log2 n + 1). Always returns an int in [_MIN_BINS, _MAX_BINS].
    """
    a = _finite(x)
    n = a.size
    if n < 2:
        return _MIN_BINS
    data_range = float(a.max() - a.min())
    if data_range <= 0:
        return _MIN_BINS
    q75, q25 = np.percentile(a, [75, 25])
    iqr = float(q75 - q25)
    if iqr > 0:
        h = 2.0 * iqr / (n ** (1.0 / 3.0))
        n_bins = int(np.ceil(data_range / h)) if h > 0 else 0
    else:
        n_bins = 0
    if n_bins < _MIN_BINS:  # Sturges fallback
        n_bins = int(np.ceil(np.log2(n) + 1))
    return int(np.clip(n_bins, _MIN_BINS, _MAX_BINS))


def hist_entropy(x) -> float:
    """Shannon entropy H(x) in nats from a Freedman-Diaconis histogram."""
    a = _finite(x)
    if a.size < 2:
        return float("nan")
    counts, _ = np.histogram(a, bins=fd_bins(a))
    total = counts.sum()
    if total == 0:
        return float("nan")
    p = counts[counts > 0] / total
    return float(-np.sum(p * np.log(p)))


def hist_mi(x, y) -> float:
    """Mutual information I(x;y) in nats from the joint 2-D histogram.

    Freedman-Diaconis bins per axis. Histogram MI is >= 0 up to rounding; the
    result is clamped at 0.
    """
    a = np.asarray(x, dtype=float)
    b = np.asarray(y, dtype=float)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    if a.size < 2:
        return float("nan")
    joint, _, _ = np.histogram2d(a, b, bins=[fd_bins(a), fd_bins(b)])
    total = joint.sum()
    if total == 0:
        return float("nan")
    p_xy = joint / total
    p_x = p_xy.sum(axis=1, keepdims=True)
    p_y = p_xy.sum(axis=0, keepdims=True)
    denom = p_x * p_y
    mask = (p_xy > 0) & (denom > 0)
    mi = float(np.sum(p_xy[mask] * np.log(p_xy[mask] / denom[mask])))
    return max(mi, 0.0)


def normalized_mi(x, y, *, min_paired_days: int = MIN_PAIRED_DAYS) -> tuple[float, float, float]:
    """Return (I(x;y), H(x), U) with U = I/H clipped to [0, 1].

    ``x`` is the reference variable (nitrate) whose entropy normalizes the MI.
    Returns NaNs when fewer than ``min_paired_days`` finite pairs or H(x) ~ 0.
    """
    a = np.asarray(x, dtype=float)
    b = np.asarray(y, dtype=float)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    if a.size < max(2, min_paired_days):
        return float("nan"), float("nan"), float("nan")
    h = hist_entropy(a)
    i = hist_mi(a, b)
    if not np.isfinite(h) or h <= 1e-12 or not np.isfinite(i):
        return i, h, float("nan")
    return i, h, float(np.clip(i / h, 0.0, 1.0))


def per_site_normalized_mi(
    daily: pd.DataFrame,
    x_col: str,
    y_col: str,
    *,
    min_paired_days: int = MIN_PAIRED_DAYS,
) -> pd.DataFrame:
    """Per-site binned MI / entropy / normalized MI over paired daily values.

    ``daily`` has columns ``site_no``, ``x_col`` (nitrate), ``y_col``. Returns one
    row per site: ``site_no, i_bin, h_bin, u_bin, n_paired``.
    """
    rows = []
    for site_no, sub in daily.groupby("site_no"):
        pair = sub[[x_col, y_col]].apply(pd.to_numeric, errors="coerce").dropna()
        n = len(pair)
        i, h, u = normalized_mi(
            pair[x_col].to_numpy(), pair[y_col].to_numpy(), min_paired_days=min_paired_days
        )
        rows.append(
            {"site_no": str(site_no), "i_bin": i, "h_bin": h, "u_bin": u, "n_paired": n}
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Adjusted-buckets estimator
# ---------------------------------------------------------------------------
# The Freedman-Diaconis estimator above ties bin *width* to sample size
# (h ~ n**(-1/3)), so the plug-in entropy H(x) drifts upward with record length
# (empirically H ~ 0.37*ln(n), close to the theoretical 1/3) and the plug-in MI
# carries a positive small-sample bias. Both inject a spurious record-length
# gradient into U = I/H (U vs n correlates ~ -0.5). "Adjusted buckets" removes it:
#   * equal-COUNT (equiprobable / quantile) bins  -> H(x) ~ ln(k), stable across
#     sites, so the denominator no longer tracks record length; quantile bins also
#     handle skewed series (streamflow) far better than equal-width bins;
#   * a permutation null subtracts the MI you'd still measure with the x<->y
#     pairing shuffled away (the bin-count/sample-size floor), de-biasing I.
# This cuts the record-length artifact by ~2-3x while preserving the headline
# ("streamflow shares more information with nitrate than DO", ~57/72 sites).

ADJ_BINS = 16      # equal-count bins per axis
ADJ_NPERM = 100    # shuffles for the permutation-null MI floor


def eqprob_edges(x, k: int = ADJ_BINS) -> np.ndarray:
    """Equal-count (quantile) bin edges; collapses to unique edges on ties."""
    a = _finite(x)
    if a.size < 2:
        return np.array([-np.inf, np.inf])
    e = np.quantile(a, np.linspace(0.0, 1.0, k + 1))
    e[0] -= 1e-9
    e[-1] += 1e-9
    return np.unique(e)


def _entropy_edges(a: np.ndarray, edges: np.ndarray) -> float:
    counts, _ = np.histogram(a, bins=edges)
    total = counts.sum()
    if total == 0:
        return float("nan")
    p = counts[counts > 0] / total
    return float(-np.sum(p * np.log(p)))


def _mi_edges(a: np.ndarray, b: np.ndarray, ex: np.ndarray, ey: np.ndarray) -> float:
    joint, _, _ = np.histogram2d(a, b, bins=[ex, ey])
    total = joint.sum()
    if total == 0:
        return float("nan")
    p_xy = joint / total
    p_x = p_xy.sum(axis=1, keepdims=True)
    p_y = p_xy.sum(axis=0, keepdims=True)
    denom = p_x * p_y
    mask = (p_xy > 0) & (denom > 0)
    return max(float(np.sum(p_xy[mask] * np.log(p_xy[mask] / denom[mask]))), 0.0)


def normalized_mi_adjusted(
    x, y, *,
    k: int = ADJ_BINS,
    nperm: int = ADJ_NPERM,
    min_paired_days: int = MIN_PAIRED_DAYS,
    seed: int = 0,
) -> tuple[float, float, float]:
    """Record-length-robust U(x|y): equal-count bins + permutation-debiased MI.

    Returns ``(I_debiased, H(x), U)`` with ``U = max(I - I_null, 0) / H(x)`` in
    [0, 1]. ``x`` is the reference variable (nitrate) whose entropy normalizes the
    MI. Returns NaNs when fewer than ``min_paired_days`` finite pairs or H(x) ~ 0.
    ``seed`` fixes the permutation null for reproducibility.
    """
    a = np.asarray(x, dtype=float)
    b = np.asarray(y, dtype=float)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    if a.size < max(2, min_paired_days):
        return float("nan"), float("nan"), float("nan")
    ex, ey = eqprob_edges(a, k), eqprob_edges(b, k)
    h = _entropy_edges(a, ex)
    i = _mi_edges(a, b, ex, ey)
    if not np.isfinite(h) or not np.isfinite(i):
        return i, h, float("nan")
    rng = np.random.default_rng(seed)
    b_shuf = b.copy()
    null = 0.0
    for _ in range(nperm):
        rng.shuffle(b_shuf)
        null += _mi_edges(a, b_shuf, ex, ey)
    i_db = max(i - null / nperm, 0.0)
    if h <= 1e-12:
        return i_db, h, float("nan")
    return i_db, h, float(np.clip(i_db / h, 0.0, 1.0))


def per_site_normalized_mi_adjusted(
    daily: pd.DataFrame,
    x_col: str,
    y_col: str,
    *,
    k: int = ADJ_BINS,
    nperm: int = ADJ_NPERM,
    min_paired_days: int = MIN_PAIRED_DAYS,
) -> pd.DataFrame:
    """Per-site adjusted-buckets MI / entropy / normalized MI over paired daily values.

    ``daily`` has columns ``site_no``, ``x_col`` (nitrate), ``y_col``. Returns one
    row per site: ``site_no, i_adj, h_adj, u_adj, n_paired``. The permutation null
    is seeded per site (stable hash of ``site_no``) so the result is reproducible
    and independent of iteration order.
    """
    rows = []
    for site_no, sub in daily.groupby("site_no"):
        pair = sub[[x_col, y_col]].apply(pd.to_numeric, errors="coerce").dropna()
        seed = int(hashlib.md5(str(site_no).encode()).hexdigest()[:8], 16)
        i, h, u = normalized_mi_adjusted(
            pair[x_col].to_numpy(), pair[y_col].to_numpy(),
            k=k, nperm=nperm, min_paired_days=min_paired_days, seed=seed,
        )
        rows.append(
            {"site_no": str(site_no), "i_adj": i, "h_adj": h, "u_adj": u, "n_paired": len(pair)}
        )
    return pd.DataFrame(rows)
