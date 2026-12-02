"""Mutual information by k nearest neighbours: the research's I(Q;C).

Exactly the call in nitro/bubble_map_mutual_information.py::

    mutual_info_regression(driver.reshape(-1, 1), response, n_neighbors=3, random_state=0)

in nats, so the driver is X and the response is y. The estimator isn't exactly symmetric
(swapping changes values by ~0.003 nats on average), which is why the engine computes
each ordering separately and the app names the response.

A constant series carries no information to share. The research returned 0.0 for it;
v2 returns NaN with the reason "constant_series" (the study preset restores 0.0).
"""

from __future__ import annotations

import numpy as np
from sklearn.feature_selection import mutual_info_regression

MIN_PAIRED_DAYS = 30
NEIGHBORS = 3
RANDOM_STATE = 0
CONSTANT_STD = 1e-12


def is_constant(values: np.ndarray) -> bool:
    return bool(np.nanstd(values) < CONSTANT_STD)


def knn_mi(
    driver: np.ndarray,
    response: np.ndarray,
    *,
    neighbors: int = NEIGHBORS,
    random_state: int = RANDOM_STATE,
    constant_as_zero: bool = False,
) -> tuple[float, str | None]:
    """(MI in nats, reason it's missing). Inputs are paired, finite, same length."""
    x = np.asarray(driver, dtype=float)
    y = np.asarray(response, dtype=float)
    if len(x) < 4:
        return float("nan"), "too_few_paired_days"
    if is_constant(x) or is_constant(y):
        return (0.0, None) if constant_as_zero else (float("nan"), "constant_series")
    mi = mutual_info_regression(
        x.reshape(-1, 1), y, n_neighbors=min(neighbors, len(x) - 1), random_state=random_state
    )[0]
    return float(mi), None
