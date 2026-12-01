#!/usr/bin/env python3
"""Verify Norway/Sweden border: exact clip has no gap (one file) and no duplicate (both)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from shapely.geometry import box, shape
from shapely.ops import unary_union
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clip_region import assert_no_duplicate_area, clip_fc_exact  # noqa: E402
from regions import load_poly  # noqa: E402


def union_fc(fc: dict):
    geoms = [make_valid(shape(f["geometry"])) for f in fc.get("features") or []]
    geoms = [g for g in geoms if not g.is_empty]
    if not geoms:
        return None
    return make_valid(unary_union(geoms))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--landcover", required=True, type=Path)
    ap.add_argument("--poly-a", required=True, type=Path)
    ap.add_argument("--poly-b", required=True, type=Path)
    ap.add_argument("--corridor-deg", type=float, default=0.15, help="border corridor half-width")
    args = ap.parse_args()

    a = load_poly(args.poly_a)
    b = load_poly(args.poly_b)
    if a is None or b is None:
        raise SystemExit("bad poly")
    fc = json.loads(args.landcover.read_text(encoding="utf-8"))
    ca = clip_fc_exact(fc, a)
    cb = clip_fc_exact(fc, b)
    overlap = assert_no_duplicate_area(ca, cb)

    # Corridor along shared border: buffer of intersection of boundaries.
    shared = a.boundary.intersection(b.boundary)
    if shared.is_empty:
        # Approximate: intersection of a/b then ring
        inter = a.intersection(b)
        corridor = inter.buffer(args.corridor_deg) if not inter.is_empty else a.buffer(0)
    else:
        corridor = shared.buffer(args.corridor_deg)

    src_u = union_fc(clip_fc_exact(fc, corridor))
    a_u = union_fc(ca)
    b_u = union_fc(cb)
    both = None
    if a_u is not None and b_u is not None:
        both = make_valid(unary_union([a_u, b_u]))
    elif a_u is not None:
        both = a_u
    elif b_u is not None:
        both = b_u

    # Only score gaps inside the union of the two regions (corridor buffer otherwise
    # extends outside both polys and looks like a false gap).
    inside = make_valid(unary_union([a, b]))
    gap_both = 0.0
    gap_a = 0.0
    if src_u is not None and both is not None:
        want_both = src_u.intersection(inside)
        gap_both = float(want_both.difference(both).area) if not want_both.is_empty else 0.0
    if src_u is not None and a_u is not None:
        want = src_u.intersection(a)
        gap_a = float(want.difference(a_u).area) if not want.is_empty else 0.0

    report = {
        "poly_a": args.poly_a.name,
        "poly_b": args.poly_b.name,
        "overlap_area_deg2": overlap,
        "gap_with_both_deg2": gap_both,
        "gap_a_only_inside_a_deg2": gap_a,
        "features_a": len(ca["features"]),
        "features_b": len(cb["features"]),
        "ok_no_duplicate": overlap < 1e-8,
        "ok_no_gap_both": gap_both < 1e-6,
        "ok_no_gap_a_only": gap_a < 1e-6,
    }
    report["ok"] = report["ok_no_duplicate"] and report["ok_no_gap_both"] and report["ok_no_gap_a_only"]
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
