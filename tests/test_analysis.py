"""The analysis engine: estimators against the research's own code, periods, metrics."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest
from oracles import research_normalized_mi as R
from sklearn.feature_selection import mutual_info_regression

from water_coupling_atlas.analysis import nmi
from water_coupling_atlas.analysis.engine import (
    COLUMNS,
    PAIR_METRICS,
    STUDY_SETTINGS,
    EngineSettings,
    compute,
)
from water_coupling_atlas.analysis.mi import knn_mi
from water_coupling_atlas.analysis.periods import BY_KEY, STANDARD, custom


def same(a: float, b: float) -> bool:
    """Bit-for-bit equal, NaN equal to NaN."""
    return (a == b) or (np.isnan(a) and np.isnan(b))


def samples():
    """Response/driver pairs that stress the estimators: skew, ties, censoring, short."""
    rng = np.random.default_rng(42)
    q = rng.lognormal(3, 1.2, 4000)  # streamflow-like skew
    yield q * 0.01 + rng.normal(0, 0.3, 4000), q
    yield rng.normal(size=500), rng.normal(size=500)  # independent
    yield np.round(rng.gamma(2, 1, 900), 1), rng.normal(size=900)  # heavy ties
    c = rng.lognormal(0, 1, 700)
    yield np.where(c < 0.5, 0.04, c), rng.lognormal(2, 1, 700)  # censored at 0.04
    yield rng.normal(size=30), rng.normal(size=30)  # the minimum record
    yield np.full(200, 0.04), rng.normal(size=200)  # constant response


@pytest.mark.parametrize("seed", [0, 7, nmi.site_seed("03159500")])
def test_bias_corrected_nmi_matches_the_research_bit_for_bit(seed):
    for response, driver in samples():
        ri, rh, ru = R.normalized_mi_adjusted(response, driver, seed=seed)
        mine = nmi.adjusted(response, driver, seed=seed)
        assert same(mine.i, ri) and same(mine.h, rh) and same(mine.u, ru)


def test_uncorrected_nmi_matches_the_research_bit_for_bit():
    for response, driver in samples():
        ri, rh, ru = R.normalized_mi(response, driver)
        mine = nmi.uncorrected(response, driver)
        assert same(mine.i, ri) and same(mine.h, rh) and same(mine.u, ru)


def test_the_seed_is_md5_of_the_site_number_without_leading_zeros():
    assert (
        nmi.site_seed("03159500")
        == nmi.site_seed("3159500")
        == int(__import__("hashlib").md5(b"3159500").hexdigest()[:8], 16)
    )


def test_bias_correction_removes_the_shuffle_floor():
    rng = np.random.default_rng(1)
    x, y = rng.normal(size=600), rng.normal(size=600)
    assert nmi.uncorrected(x, y).u > 0.02  # the plug-in bias the research found
    corrected = nmi.adjusted(x, y, seed=1)
    assert corrected.u < 0.01 and corrected.p > 0.05
    dependent = nmi.adjusted(x + y, y, seed=1)
    assert dependent.u > 0.05 and dependent.p == 1 / 101  # beats all 100 shuffles


def test_knn_mi_is_the_research_call():
    rng = np.random.default_rng(3)
    q = rng.lognormal(2, 1, 1000)
    c = np.log(q) + rng.normal(0, 0.5, 1000)
    value, reason = knn_mi(q, c)
    expected = mutual_info_regression(q.reshape(-1, 1), c, n_neighbors=3, random_state=0)[0]
    assert value == expected and reason is None
    assert knn_mi(q, np.full(1000, 0.04)) == (pytest.approx(np.nan, nan_ok=True), "constant_series")
    assert knn_mi(q, np.full(1000, 0.04), constant_as_zero=True) == (0.0, None)


# -- periods ----------------------------------------------------------------------------------
def test_standard_periods():
    assert [p.key for p in STANDARD][:5] == ["full", "spring", "summer", "fall", "winter"]
    assert len(STANDARD) == 17
    window = (date(2010, 1, 1), date(2010, 12, 31))
    assert BY_KEY["full"].days_in(*window) == 365
    assert BY_KEY["winter"].days_in(*window) == 31 + 28 + 31  # Jan, Feb and Dec of 2010
    assert BY_KEY["february"].days_in(date(2012, 1, 1), date(2012, 12, 31)) == 29
    t = pd.to_datetime(["2010-12-15", "2011-01-15", "2011-03-01"])
    assert list(BY_KEY["winter"].mask(t)) == [True, True, False]


def test_custom_periods():
    p = custom(date(2015, 1, 1), date(2016, 12, 31), frozenset({6, 7, 8}))
    assert p.days_in(date(2008, 1, 1), date(2026, 2, 26)) == 2 * 92
    assert p.key == "custom:2015-01-01..2016-12-31:6,7,8"
    with pytest.raises(ValueError):
        custom(date(2016, 1, 1), date(2015, 1, 1))


# -- the engine ---------------------------------------------------------------------------------
WINDOW = (date(2010, 1, 1), date(2012, 12, 31))
DAYS = pd.date_range(*WINDOW, freq="D")


def long(site: str, **series) -> pd.DataFrame:
    frames = [
        pd.DataFrame({"site_id": site, "variable": k, "time": DAYS[: len(v)], "value": v})
        for k, v in series.items()
    ]
    return pd.concat(frames, ignore_index=True)


@pytest.fixture(scope="module")
def results():
    rng = np.random.default_rng(5)
    n = len(DAYS)
    q = rng.lognormal(3, 1, n)
    daily = pd.concat(
        [
            # A: nitrate follows flow
            long("USGS-00000001", nitrate=np.log(q) + rng.normal(0, 0.3, n), streamflow=q),
            # B: nitrate independent of flow
            long("USGS-00000002", nitrate=rng.normal(5, 1, n), streamflow=rng.lognormal(3, 1, n)),
            # C: only 20 days of nitrate
            long("USGS-00000003", nitrate=rng.normal(5, 1, 20), streamflow=rng.lognormal(3, 1, n)),
            # D: nitrate pinned at the reporting limit
            long("USGS-00000004", nitrate=np.full(n, 0.04), streamflow=rng.lognormal(3, 1, n)),
        ],
        ignore_index=True,
    )
    return compute(daily, ["nitrate", "streamflow"], WINDOW, workers=1)


def test_results_table_shape(results):
    t = results.table
    assert list(t.columns) == COLUMNS
    # 4 sites x 17 periods x (2 variables x 4 metrics + 2 orderings x 10 pair metrics)
    assert len(t) == 4 * 17 * (2 * 4 + 2 * len(PAIR_METRICS))
    assert set(t["period"].cat.categories) == {p.key for p in STANDARD}


def test_dependence_shows_up_and_independence_does_not(results):
    a = results.value("full", "USGS-00000001", "nmi", "nitrate", "streamflow")
    b = results.value("full", "USGS-00000002", "nmi", "nitrate", "streamflow")
    assert a > 0.3 and b < 0.02
    assert results.value("full", "USGS-00000001", "nmi_p", "nitrate", "streamflow") < 0.02
    assert results.value("full", "USGS-00000001", "mi", "nitrate", "streamflow") > 0.5
    # the swapped ordering exists, and is close but not identical (k-NN asymmetry)
    swapped = results.value("full", "USGS-00000001", "mi", "streamflow", "nitrate")
    assert swapped == pytest.approx(
        results.value("full", "USGS-00000001", "mi", "nitrate", "streamflow"), abs=0.05
    )


def test_single_variable_metrics(results):
    v = results.value
    assert v("full", "USGS-00000003", "days", "nitrate") == 20
    assert v("january", "USGS-00000003", "days", "nitrate") == 20  # all in Jan 2010
    assert v("february", "USGS-00000003", "days", "nitrate") == 0
    assert v("full", "USGS-00000001", "coverage", "streamflow") == 1.0
    assert v("full", "USGS-00000004", "median", "nitrate") == 0.04


def test_reasons(results):
    t = results.table
    few = t[(t.site_id == "USGS-00000003") & (t.metric == "mi") & (t.period == "full")]
    assert set(few["reason"]) == {"too_few_paired_days"}
    const = t[(t.site_id == "USGS-00000004") & (t.metric == "nmi") & (t.period == "full")]
    assert set(const["reason"]) == {"constant_series"} and const["value"].isna().all()
    empty = t[
        (t.site_id == "USGS-00000003")
        & (t.metric == "median")
        & (t.period == "june")
        & (t.response == "nitrate")
    ]
    assert set(empty["reason"]) == {"no_data"}


def test_study_settings_restore_zero_for_constant_series():
    rng = np.random.default_rng(2)
    n = len(DAYS)
    daily = long("USGS-00000004", nitrate=np.full(n, 0.04), streamflow=rng.lognormal(3, 1, n))
    r = compute(
        daily,
        ["nitrate", "streamflow"],
        WINDOW,
        periods=[BY_KEY["full"]],
        workers=1,
        settings=STUDY_SETTINGS,
    )
    assert r.value("full", "USGS-00000004", "mi", "nitrate", "streamflow") == 0.0


def test_a_lag_finds_a_delayed_response():
    rng = np.random.default_rng(9)
    n = len(DAYS)
    driver = rng.normal(size=n)
    response = np.r_[rng.normal(size=5), driver[:-5]] + rng.normal(0, 0.2, n)  # 5 days late
    daily = long("USGS-00000001", nitrate=response, temperature=driver)
    r = compute(
        daily, ["nitrate", "temperature"], WINDOW, periods=[BY_KEY["full"]], lags=[0, 5], workers=1
    )
    at0 = r.value("full", "USGS-00000001", "nmi", "nitrate", "temperature", lag=0)
    at5 = r.value("full", "USGS-00000001", "nmi", "nitrate", "temperature", lag=5)
    assert at0 < 0.02 < 0.3 < at5
    assert r.value("full", "USGS-00000001", "paired_days", "nitrate", "temperature", 5) == n - 5


def test_process_pool_gives_identical_results(results):
    rng = np.random.default_rng(5)
    n = len(DAYS)
    q = rng.lognormal(3, 1, n)
    daily = pd.concat(
        [
            long("USGS-00000001", nitrate=np.log(q) + rng.normal(0, 0.3, n), streamflow=q),
            long("USGS-00000002", nitrate=rng.normal(5, 1, n), streamflow=rng.lognormal(3, 1, n)),
        ],
        ignore_index=True,
    )
    kw = dict(periods=[BY_KEY["full"], BY_KEY["summer"]])
    one = compute(daily, ["nitrate", "streamflow"], WINDOW, workers=1, **kw).table
    two = compute(daily, ["nitrate", "streamflow"], WINDOW, workers=2, **kw).table
    pd.testing.assert_frame_equal(one, two)


def test_settings_are_recorded():
    d = EngineSettings().to_dict()
    assert d["bins"] == 16 and d["permutations"] == 100 and d["min_paired_days"] == 30
    assert d["constant_series"] == "nan" and STUDY_SETTINGS.constant_series == "zero"
