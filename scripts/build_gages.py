"""Build the watershed-factor table the Watershed view reads (resources/gages3.parquet).

The source is the USGS data release GAGES 3 (Carlisle, 2026; public domain, CC0):
``Gages3_Data_2026_01.csv``, one row per USGS stream gage in the lower 48 (23,649 rows),
from https://doi.org/10.5066/P138XCM3. What is kept, per gage:

- the eight "HDI" variables (land use and water management upstream of the gage);
- each one's rank class (its percentile among stream segments of the same ecoregion and
  size class, e.g. ``75-90%``);
- whether GAGES 3 rates the gage reference quality (``Gages3_Status`` = Ref), its Level III
  ecoregion, size class and drainage area, and the year its flow record ends (the
  variables describe the basin in the decade the record ends; see the release's metadata).

Every gage is kept (some have no values: the release screened them but had no basin data
for them). The output is small (about 0.5 MB) and needs nothing but the app's own
dependencies:

    .venv\\Scripts\\python.exe scripts\\build_gages.py <path to Gages3_Data_2026_01.csv>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from water_coupling_atlas.factors import FACTORS, RANK_ORDER, SOURCE  # noqa: E402

RESOURCES = ROOT / "water_coupling_atlas" / "resources"
OUT = RESOURCES / "gages3.parquet"
META = RESOURCES / "gages3.json"


def build(csv: Path) -> tuple[pd.DataFrame, dict]:
    raw = pd.read_csv(csv, dtype=str, keep_default_na=False, na_values=["", "NA"])
    ids = raw["ID"].str.strip()
    ok = ids.str.fullmatch(r"T\d{8,15}")
    if not ok.all():
        bad = ids[~ok].head(5).tolist()
        raise SystemExit(f"Unexpected gage ids (want T + the USGS number): {bad}")
    out = pd.DataFrame({"site_id": "USGS-" + ids.str[1:]})
    for f in FACTORS:
        out[f["key"]] = pd.to_numeric(raw[f["column"]], errors="coerce").astype("float64")
        rank = raw[f["rank_column"]].where(raw[f["rank_column"]].isin(RANK_ORDER))
        out[f"{f['key']}_rank"] = pd.Categorical(rank, categories=RANK_ORDER, ordered=True)
    out["reference"] = raw["Gages3_Status"].fillna("").str.strip().eq("Ref")
    out["gages2_status"] = raw["Gages2_Status"].fillna("").str.strip()
    out["ecoregion"] = raw["NA_Eco3"].fillna("").str.strip()
    out["size_class"] = raw["Size.Class"].fillna("").str.strip()
    area = pd.to_numeric(raw["Adj_NWIS_Area"], errors="coerce")
    for col in ("NWIS_Area", "NHD_Area"):
        area = area.fillna(pd.to_numeric(raw[col], errors="coerce"))
    out["drainage_km2"] = area.astype("float64")
    out["record_end"] = pd.to_numeric(raw["End_Year"], errors="coerce").astype("Int16")

    keys = [f["key"] for f in FACTORS]
    out = out.sort_values("site_id").reset_index(drop=True)
    if out["site_id"].duplicated().any():
        raise SystemExit("A gage appears twice in the source.")

    meta = {
        "built_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        **SOURCE,
        "file": csv.name,
        "sha256": hashlib.sha256(csv.read_bytes()).hexdigest(),
        "gages_in_source": int(len(raw)),
        "gages_kept": int(len(out)),
        "gages_with_a_value": int(out[keys].notna().any(axis=1).sum()),
        "reference_gages": int(out["reference"].sum()),
        "with_value": {k: int(out[k].notna().sum()) for k in keys},
    }
    return out, meta


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("csv", type=Path, help="Gages3_Data_2026_01.csv from the data release")
    args = ap.parse_args()
    table, meta = build(args.csv)
    RESOURCES.mkdir(parents=True, exist_ok=True)
    table.to_parquet(OUT, index=False, compression="zstd")
    with open(META, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(meta, fh, indent=2)
        fh.write("\n")
    size = OUT.stat().st_size / 1024
    print(f"{meta['gages_kept']:,} of {meta['gages_in_source']:,} gages, {size:.0f} KB -> {OUT}")


if __name__ == "__main__":
    main()
