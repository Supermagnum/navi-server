#!/usr/bin/env python3
"""Exact polygon clip for NaviOverview regional packs.

Each feature is intersected with the region polygon. No centroid ownership.
A border-straddling geometry is split: each region's file gets only the
intersection with that region. Loading one region shows all coverage inside
its poly; loading two adjacent regions does not duplicate area.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from shapely.geometry import mapping, shape
from shapely.ops import unary_union
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from regions import load_poly  # noqa: E402


def _clean_clip(g, region_geom):
    clipped = make_valid(g.intersection(region_geom))
    if clipped.is_empty:
        return None
    if clipped.geom_type == "GeometryCollection":
        polys = [x for x in clipped.geoms if x.geom_type in ("Polygon", "MultiPolygon")]
        lines = [x for x in clipped.geoms if x.geom_type in ("LineString", "MultiLineString")]
        if polys:
            clipped = make_valid(unary_union(polys))
        elif lines:
            clipped = make_valid(unary_union(lines))
        else:
            return None
    if clipped.is_empty:
        return None
    return clipped


def clip_fc_exact(fc: dict, region_geom) -> dict:
    """Clip every feature to region_geom via intersection (exact polygon)."""
    out = []
    for feat in fc.get("features") or []:
        g = make_valid(shape(feat["geometry"]))
        if g.is_empty or not g.intersects(region_geom):
            continue
        clipped = _clean_clip(g, region_geom)
        if clipped is None:
            continue
        out.append(
            {
                "type": "Feature",
                "properties": dict(feat.get("properties") or {}),
                "geometry": mapping(clipped),
            }
        )
    return {"type": "FeatureCollection", "features": out}


def assert_no_duplicate_area(fc_a: dict, fc_b: dict, tol_deg2: float = 1e-10) -> float:
    """Return intersection area of two clipped FCs (should be ~0 for exclusive packs)."""
    ga = [make_valid(shape(f["geometry"])) for f in fc_a.get("features") or []]
    gb = [make_valid(shape(f["geometry"])) for f in fc_b.get("features") or []]
    if not ga or not gb:
        return 0.0
    ua = make_valid(unary_union(ga))
    ub = make_valid(unary_union(gb))
    inter = ua.intersection(ub)
    return float(0.0 if inter.is_empty else inter.area)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--poly", type=Path, required=True, help="Osmosis .poly for the leaf")
    ap.add_argument("--in-json", type=Path, required=True)
    ap.add_argument("--out-json", type=Path, required=True)
    ap.add_argument("--name", default="")
    args = ap.parse_args()

    geom = load_poly(args.poly)
    if geom is None or geom.is_empty:
        raise SystemExit(f"empty poly {args.poly}")
    fc = json.loads(args.in_json.read_text(encoding="utf-8"))
    clipped = clip_fc_exact(fc, geom)
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(clipped), encoding="utf-8")
    print(
        json.dumps(
            {
                "name": args.name or args.poly.stem,
                "input_features": len(fc.get("features") or []),
                "output_features": len(clipped["features"]),
                "out": str(args.out_json),
                "bytes": args.out_json.stat().st_size,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
