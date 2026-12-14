"""Watershed factors: the bundled GAGES 3 table and the join to a study's sites."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from water_coupling_atlas import factors


def test_the_bundled_table_is_the_data_release():
    meta = json.loads(factors.META.read_text(encoding="utf-8"))
    assert meta["doi"] == "10.5066/P138XCM3" and meta["file"] == "Gages3_Data_2026_01.csv"
    assert meta["gages_kept"] == meta["gages_in_source"] == 23649
    t = factors.table()
    assert len(t) == 23649 and t.index.is_unique and t.index.str.startswith("USGS-").all()
    assert t["reference"].sum() == meta["reference_gages"] == 6620
    for f in factors.FACTORS:
        assert t[f["key"]].dtype == "float64"
        assert int(t[f["key"]].notna().sum()) == meta["with_value"][f["key"]]
        ranks = t[f"{f['key']}_rank"].dropna()
        assert set(ranks.unique()) <= set(factors.RANK_ORDER)
    # Values straight from the release's CSV (leading zeros kept in the site number).
    a = t.loc["USGS-05061500"]
    assert a["pct_ag"] == pytest.approx(75.06) and a["pct_ag_rank"] == "90-99%"
    assert not a["reference"] and a["gages2_status"] == "Non-ref" and a["size_class"] == "S4"
    b = t.loc["USGS-01010000"]
    assert b["reference"] and b["art_path"] == pytest.approx(16.81) and b["record_end"] == 2022
    assert pd.isna(t.loc["USGS-01010100", "npdes"])  # record ended before 2000


def test_sites_keep_their_order_and_unknown_sites_have_no_values():
    out = factors.for_sites(["USGS-99999999", "USGS-05061500", "USGS-01010000"])
    assert out["site_id"].tolist() == ["USGS-99999999", "USGS-05061500", "USGS-01010000"]
    assert out["in_gages3"].tolist() == [False, True, True]
    assert out["pct_ag"].isna().tolist() == [True, False, False]
    assert pd.isna(out.loc[0, "reference"]) and out.loc[2, "reference"]


def test_the_catalog_says_what_each_factor_is():
    cat = factors.catalog()
    assert [c["key"] for c in cat] == [*factors.KEYS, "drainage_km2"] and len(cat) == 9
    assert all(c["label"] and c["definition"] for c in cat)
    assert next(c for c in cat if c["key"] == "pct_ag")["unit"] == "% of basin"
    assert "Carlisle" in factors.provenance()["citation"]
    assert factors.table()["drainage_km2"].dtype == "float64"  # the reference row's values
