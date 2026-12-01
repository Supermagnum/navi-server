#!/usr/bin/env python3
"""Measure forest area % of land for leaf vs overview GeoJSON in a bbox or full extent."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo_util import area_m2, load_geojson_union  # noqa: E402


def forest_geoms(fc: dict):
    out = []
    for feat in fc["features"]:
        cls = feat["properties"].get("class", "")
        if cls == "forest" or cls.startswith("forest"):
            g = make_valid(shape(feat["geometry"]))
            if not g.is_empty:
                out.append(g)
    return out


def water_geoms(fc: dict | None):
    if not fc:
        return []
    out = []
    for feat in fc["features"]:
        g = make_valid(shape(feat["geometry"]))
        if not g.is_empty:
            out.append(g)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--landcover", required=True, type=Path)
    ap.add_argument("--land", required=True, type=Path)
    ap.add_argument("--water", type=Path)
    ap.add_argument("--bbox", help="west,south,east,north; default = full landcover bounds")
    ap.add_argument("--label", default="region")
    ap.add_argument("--out-json", type=Path)
    args = ap.parse_args()

    lc = json.loads(args.landcover.read_text(encoding="utf-8"))
    forests = forest_geoms(lc)
    if not forests:
        result = {"label": args.label, "forest_pct_of_land": 0.0, "forest_km2": 0.0, "land_km2": 0.0}
        print(json.dumps(result, indent=2))
        return 0

    if args.bbox:
        west, south, east, north = (float(x) for x in args.bbox.split(","))
        view = box(west, south, east, north)
    else:
        bounds = [g.bounds for g in forests]
        view = box(
            min(b[0] for b in bounds),
            min(b[1] for b in bounds),
            max(b[2] for b in bounds),
            max(b[3] for b in bounds),
        )

    land = load_geojson_union(args.land).intersection(view)
    water = None
    if args.water and args.water.is_file():
        wfc = json.loads(args.water.read_text(encoding="utf-8"))
        # Only load water that intersects the view (full Scandi water FC is huge).
        wg = []
        for feat in wfc["features"]:
            g = make_valid(shape(feat["geometry"]))
            if g.is_empty or not g.intersects(view):
                continue
            inter = g.intersection(view)
            if not inter.is_empty:
                wg.append(inter)
        if wg:
            water = unary_union(wg)
            land = make_valid(land.difference(water))

    forest_u = unary_union(forests).intersection(view)
    if water is not None and not water.is_empty:
        forest_u = make_valid(forest_u.difference(water))
    forest_u = make_valid(forest_u.intersection(land))

    land_m2 = area_m2(land)
    forest_m2 = area_m2(forest_u)
    pct = 100.0 * forest_m2 / land_m2 if land_m2 > 0 else 0.0
    result = {
        "label": args.label,
        "bbox": list(view.bounds),
        "forest_pct_of_land": round(pct, 2),
        "forest_km2": round(forest_m2 / 1e6, 2),
        "land_km2": round(land_m2 / 1e6, 2),
        "source": str(args.landcover),
    }
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
