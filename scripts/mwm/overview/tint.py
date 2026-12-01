#!/usr/bin/env python3
"""Polygonise hypsometric bands 500/1000/1500/2000/2500 m at z7 tolerance. No MWM."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from shapely.geometry import MultiPolygon, Polygon, mapping
from shapely.ops import unary_union
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contours import NODATA, sample_grid
from geo_util import SIMPLIFY_M, area_m2, filter_small_polygons, iter_polygons, simplify_m


BANDS = (500, 1000, 1500, 2000, 2500)


def mask_to_polygons(lons, lats, mask: np.ndarray) -> list[Polygon]:
    """Marching-squares contour of boolean mask, close rings, polygonise."""
    from contours import marching_squares_level

    z = np.where(mask, 1.0, 0.0).astype(np.float32)
    z[mask == False] = 0.0  # noqa: E712
    lines = marching_squares_level(lons, lats, z, 0.5)
    rings = []
    for line in lines:
        if len(line) < 4:
            continue
        if line[0] != line[-1]:
            line = list(line) + [line[0]]
        try:
            p = Polygon(line)
        except Exception:
            continue
        p = make_valid(p)
        if p.is_empty:
            continue
        rings.append(p)
    if not rings:
        return []
    merged = make_valid(unary_union(rings))
    return list(iter_polygons(merged))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True)
    ap.add_argument("--prod-cache", required=True, type=Path)
    ap.add_argument("--trial-cache", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--stats", type=Path)
    ap.add_argument("--zoom", type=int, default=9)
    args = ap.parse_args()
    west, south, east, north = (float(x) for x in args.bbox.split(","))
    lons, lats, grid = sample_grid(
        west, south, east, north, args.prod_cache, args.trial_cache, zoom=args.zoom
    )
    features = []
    stats = {"bands": {}, "note": "standalone GeoJSON; no MWM; nothing below 500 m"}
    for lo, hi in zip(BANDS, list(BANDS[1:]) + [10_000]):
        print(f"band {lo}-{hi}", flush=True)
        mask = (grid != NODATA) & (grid >= lo) & (grid < hi)
        polys = mask_to_polygons(lons, lats, mask)
        kept = 0
        area = 0.0
        for p in polys:
            p = simplify_m(p, SIMPLIFY_M)
            p = filter_small_polygons(p)
            for q in iter_polygons(p):
                features.append(
                    {
                        "type": "Feature",
                        "properties": {"band_m": lo, "band_max_m": hi},
                        "geometry": mapping(q),
                    }
                )
                kept += 1
                area += area_m2(q)
        stats["bands"][str(lo)] = {"polygons": kept, "area_m2": area}
        print(f"  {kept} polygons", flush=True)

    del grid
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8"
    )
    stats["output_features"] = len(features)
    stats["output_bytes"] = args.out_json.stat().st_size
    if args.stats:
        args.stats.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
