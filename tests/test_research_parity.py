"""Tier 1 of the validation plan: v2 reproduces the published nitrate study exactly.

The fixture holds the study's own April 2026 inputs for twelve representative sites
(single codes, loads in lb/day and tons/day, labelled sensors, a constant series, negative
flows, a site with no pairs, dissolved-oxygen sites) and the published numbers for them.
Every number in every period must match to a relative 1e-9; the full 169-site run is
``python scripts/research_parity.py offline --nitro-research <path>``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from water_coupling_atlas.parity import comparisons, published_from, run

FIXTURE = Path(__file__).parent / "fixtures" / "research"


@pytest.fixture(scope="module")
def compared():
    import pandas as pd

    rows = pd.read_parquet(FIXTURE / "sitedata_rows.parquet")
    pub = published_from(FIXTURE)
    main, do_results, _ = run(rows, workers=1, do_sites=set(pub["do_median"]["key"]))
    return comparisons(main, do_results, pub)


def test_the_fixture_covers_every_published_quantity(compared):
    expected = {
        "median streamflow",
        "median nitrate",
        "nitrate days",
        "paired days",
        "MI(Q;C)",
        "median DO",
        "DO days",
        "MI(N;DO)",
        "N-DO paired days",
    }
    assert expected <= set(compared["what"])
    assert compared["period"].nunique() == 17
    assert compared["site"].nunique() == 12


def test_every_published_number_matches(compared):
    bad = compared[~compared["match"]]
    assert bad.empty, bad.head(20).to_string()


def test_the_comparison_is_not_vacuous(compared):
    # Real values were compared, not just NaN against NaN.
    mi = compared[(compared["what"] == "MI(Q;C)") & compared["published"].notna()]
    assert len(mi) > 150
    assert compared.loc[compared["what"].str.startswith("normalized MI"), "ours"].notna().sum() > 50
