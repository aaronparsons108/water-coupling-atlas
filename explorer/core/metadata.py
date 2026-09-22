"""Per-site metadata for a dataset, built from its discovered sites.

Coordinates, station name, HUC2 and an approximate region all come from the
``CandidateSite`` rows that discovery wrote, so the only thing this module
needs is the dataset itself.
"""

from __future__ import annotations

import pandas as pd

from .regions import site_location_type_label

META_COLUMNS = [
    "site_no",
    "station_nm",
    "dec_lat_va",
    "dec_long_va",
    "location_type",
    "huc2",
    "huc2_region_name",
]


def load_dataset_metadata(dataset) -> pd.DataFrame:
    """One row per selected site: coordinates, name, region and HUC2."""
    from datasets.catalog import HUC2_REGION_NAMES

    rows = []
    for s in dataset.sites.filter(selected=True):
        huc2 = s.huc2
        rows.append(
            {
                # The real NWIS id, leading zeros and all, because this is what
                # the user reads off the table and pastes into a USGS page.
                # The metrics join canonicalizes separately (see
                # explorer.core.service._join_metrics), so keeping the true
                # spelling here costs nothing.
                "site_no": str(s.site_no),
                "station_nm": s.station_nm,
                "dec_lat_va": s.dec_lat_va,
                "dec_long_va": s.dec_long_va,
                "location_type": site_location_type_label(
                    s.site_no, s.dec_lat_va, s.dec_long_va
                ),
                "huc2": huc2 or pd.NA,
                "huc2_region_name": HUC2_REGION_NAMES.get(huc2, pd.NA) if huc2 else pd.NA,
            }
        )
    if not rows:
        return pd.DataFrame(columns=META_COLUMNS)
    return pd.DataFrame(rows).drop_duplicates(subset=["site_no"]).reset_index(drop=True)
