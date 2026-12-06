"""The statistics the Explore views draw (static/js/stats.js), run in Node and checked
against numpy and scipy. Skipped where Node.js isn't installed (GitHub's runners have it)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from scipy.stats import spearmanr

NODE = shutil.which("node")
STATS = (Path(__file__).parents[1] / "water_coupling_atlas/static/js/stats.js").resolve().as_uri()
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js isn't installed")


def js(expr: str):
    """Evaluate an expression with stats.js imported as `s`; return its JSON value."""
    code = f'import * as s from "{STATS}";\nconsole.log(JSON.stringify({expr}));'
    out = subprocess.run(
        [NODE, "--input-type=module", "-e", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return json.loads(out.stdout)


RNG = np.random.default_rng(7)
LEVELS = np.round(RNG.lognormal(0, 1.5, 61), 3)  # positive, spans decades, some ties
SCORES = np.round(RNG.uniform(0, 1, 61), 2)


def test_quantiles_match_numpy():
    got = js(
        f"[0, 0.05, 0.25, 0.5, 0.75, 0.95, 1].map(p => s.quantile({sorted(LEVELS.tolist())}, p))"
    )
    want = np.quantile(LEVELS, [0, 0.05, 0.25, 0.5, 0.75, 0.95, 1])
    assert got == pytest.approx(want.tolist())
    assert js("s.quantile([], 0.5)") is None


def test_box_numbers_follow_tukey():
    values = [*LEVELS.tolist(), None, 250.0]  # one far outlier; missing values are ignored
    got = js(f"s.boxStats({json.dumps(values)})")
    v = np.array(sorted(x for x in values if x is not None))
    q1, med, q3 = np.quantile(v, [0.25, 0.5, 0.75])
    iqr = q3 - q1
    assert got["n"] == len(v) and got["median"] == pytest.approx(med)
    assert got["q1"] == pytest.approx(q1) and got["q3"] == pytest.approx(q3)
    assert got["lo"] == v[v >= q1 - 1.5 * iqr].min() and got["hi"] == v[v <= q3 + 1.5 * iqr].max()
    assert got["max"] == 250.0 and got["hi"] < 250.0
    assert js("s.boxStats([null])") == {"n": 0}


def test_rank_correlation_matches_scipy_with_ties_and_gaps():
    x = [*LEVELS.tolist(), None, 3.0]
    y = [*SCORES.tolist(), 0.5, None]
    got = js(f"s.spearman({json.dumps(x)}, {json.dumps(y)})")
    assert got == pytest.approx(spearmanr(LEVELS, SCORES).statistic)
    assert js("s.ranks([3, 1, 3, 2])") == [3.5, 1, 3.5, 2]
    assert js("s.spearman([1, 2], [2, 1])") is None  # too few pairs
    assert js("s.spearman([1, 2, 3], [5, 5, 5])") is None  # one side never changes


def test_rank_correlation_interval():
    x = [*LEVELS.tolist(), None]
    y = [*SCORES.tolist(), 0.5]
    got = js(f"s.spearmanInterval({json.dumps(x)}, {json.dumps(y)})")
    rho = spearmanr(LEVELS, SCORES).statistic
    n = len(LEVELS)
    half = 1.96 * np.sqrt(1.06 / (n - 3))
    assert got["n"] == n and got["rho"] == pytest.approx(rho)
    assert got["lo"] == pytest.approx(np.tanh(np.arctanh(rho) - half))
    assert got["hi"] == pytest.approx(np.tanh(np.arctanh(rho) + half))
    assert got["lo"] < got["rho"] < got["hi"]
    few = js("s.spearmanInterval([1, 2, 3, 4], [1, 3, 2, 4])")
    assert few["n"] == 4 and few["rho"] == pytest.approx(0.8) and few["lo"] is None
    same = js("s.spearmanInterval([...Array(12).keys()], [...Array(12).keys()])")
    assert same["rho"] == pytest.approx(1) and same["lo"] == same["hi"] == same["rho"]


def test_log_axes_only_for_positive_values_spanning_decades():
    assert js(f"s.wantsLog({LEVELS.tolist()})") is True
    assert js(f"s.wantsLog({[0.0, *SCORES.tolist()]})") is False  # a zero: never log
    assert js("s.wantsLog([1, 2, 3, 4])") is False
    assert js("[s.allPositive([1, null, 2]), s.allPositive([0, 1]), s.allPositive([])]") == [
        True,
        False,
        False,
    ]


def test_points_above_a_one_to_one_line():
    got = js("s.aboveLine([1, 2, 3, null, 5], [2, 1, 3, 4, 6])")
    assert got == {"above": 2, "below": 1, "same": 1}
