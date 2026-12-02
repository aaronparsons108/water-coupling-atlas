"""Build the HUC-2 region outlines the maps draw (static/data/huc2.json).

The source is the USGS Watershed Boundary Dataset's HUC-2 layer (public domain), as the
zipped shapefile the research used (``Watershed_Boundary_Dataset_HUC_2s.zip``, Web
Mercator). The output is small enough to ship with the app: the regions are simplified
*together* (shapely's coverage_simplify), so a border two regions share stays one line,
coordinates are rounded to 0.001 degrees (about 100 m), and specks of coast smaller than
about 100 km2 are left out. Alaska and Hawaii are kept (the maps show them as insets);
the Caribbean and South Pacific regions are not (the US map projection can't show them).

Run it only when the boundaries change, from a Python that has the two tools it needs
(they are not app dependencies):

    py -m venv C:\\dsh\\geo-venv
    C:\\dsh\\geo-venv\\Scripts\\python.exe -m pip install "shapely>=2.1" pyshp
    C:\\dsh\\geo-venv\\Scripts\\python.exe scripts\\build_regions.py <path to the zip>
"""

from __future__ import annotations

import argparse
import io
import json
import math
import sys
import zipfile
from pathlib import Path

import numpy as np
import shapefile  # pyshp
import shapely
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import polylabel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from water_coupling_atlas.usgs.regions import HUC2_NAMES  # noqa: E402

OUT = ROOT / "water_coupling_atlas" / "static" / "data" / "huc2.json"
KEEP = [f"{i:02d}" for i in range(1, 21)]  # 01-18, Alaska (19), Hawaii (20)
TOLERANCE = 0.02  # degrees, ~2 km: under a pixel on a map of the whole country
MIN_AREA = 0.01  # square degrees, ~100 km2
R = 6378137.0  # the Web Mercator sphere


def to_lonlat(xy: np.ndarray) -> np.ndarray:
    """Web Mercator metres -> longitude, latitude in degrees."""
    lon = np.degrees(xy[:, 0] / R)
    lat = np.degrees(2 * np.arctan(np.exp(xy[:, 1] / R)) - math.pi / 2)
    return np.column_stack([lon, lat])


def read(zip_path: Path) -> dict[str, MultiPolygon]:
    z = zipfile.ZipFile(zip_path)
    names = {Path(n).suffix.lower(): n for n in z.namelist()}
    r = shapefile.Reader(
        shp=io.BytesIO(z.read(names[".shp"])),
        dbf=io.BytesIO(z.read(names[".dbf"])),
        shx=io.BytesIO(z.read(names[".shx"])),
    )
    out = {}
    for sr in r.iterShapeRecords():
        code = sr.record.as_dict()["huc2"]
        if code in KEEP:
            out[code] = shapely.transform(shape(sr.shape.__geo_interface__), to_lonlat)
    return out


def parts(geom) -> list[Polygon]:
    return list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]


def rings(polygons: list[Polygon]) -> list[list[list[float]]]:
    out = []
    for p in polygons:
        for ring in (p.exterior, *p.interiors):
            pts = [[round(x, 3), round(y, 3)] for x, y in ring.coords]
            pts = [pt for i, pt in enumerate(pts) if i == 0 or pt != pts[i - 1]]
            if len(pts) >= 4:  # rounding can collapse a speck into a line; leave it out
                out.append(pts)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("zip", type=Path, help="Watershed_Boundary_Dataset_HUC_2s.zip")
    args = ap.parse_args()

    regions = read(args.zip)
    codes = sorted(regions)
    simplified = shapely.coverage_simplify([regions[c] for c in codes], TOLERANCE)
    features = []
    points = 0
    for code, geom in zip(codes, simplified, strict=True):
        keep = [p for p in parts(geom) if p.area >= MIN_AREA] or [
            max(parts(geom), key=lambda p: p.area)
        ]
        largest = max(keep, key=lambda p: p.area)
        label = polylabel(largest, tolerance=0.05)
        rr = rings(keep)
        points += sum(len(r) for r in rr)
        features.append(
            {
                "huc2": code,
                "name": HUC2_NAMES[code],
                "label": [round(label.x, 2), round(label.y, 2)],
                "rings": rr,
            }
        )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "source": "USGS Watershed Boundary Dataset, HUC-2 (public domain)",
        "simplified_degrees": TOLERANCE,
        "regions": features,
    }
    OUT.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    size = OUT.stat().st_size / 1024
    print(f"{len(features)} regions, {points:,} points, {size:.0f} KB -> {OUT}")


if __name__ == "__main__":
    main()
