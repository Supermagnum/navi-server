#!/usr/bin/env python3
"""Extract leaf-detail landcover (+ optional water) GeoJSON for a viewport from filter/full PBFs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import osmium
import shapely.wkb as wkblib
from shapely.geometry import box, mapping
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo_util import classify_landcover, classify_water  # noqa: E402

WKB = osmium.geom.WKBFactory()


class H(osmium.SimpleHandler):
    def __init__(self, view, want_water: bool):
        super().__init__()
        self.view = view
        self.want_water = want_water
        self.feats = []
        self.seen: set[str] = set()
        self.skipped_geom = 0

    def area(self, a):
        tags = {t.k: t.v for t in a.tags}
        cls = classify_landcover(tags)
        is_water = classify_water(tags) if self.want_water else False
        if cls is None and not is_water:
            return
        from_way = a.from_way() if callable(getattr(a, "from_way", None)) else bool(getattr(a, "from_way", True))
        key = f"{'w' if from_way else 'r'}/{a.orig_id()}"
        if key in self.seen:
            return
        self.seen.add(key)
        try:
            g = make_valid(wkblib.loads(WKB.create_multipolygon(a), hex=True))
        except Exception:
            self.skipped_geom += 1
            return
        if g.is_empty or not g.intersects(self.view):
            return
        g = g.intersection(self.view)
        if g.is_empty:
            return
        if is_water and cls is None:
            out_cls = "water"
        else:
            out_cls = cls
        self.feats.append({"type": "Feature", "properties": {"class": out_cls}, "geometry": mapping(g)})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True)
    ap.add_argument("--pbf", action="append", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--include-water", action="store_true")
    args = ap.parse_args()
    bbox = tuple(float(x) for x in args.bbox.split(","))
    view = box(*bbox)
    h = H(view, args.include_water)
    for p in args.pbf:
        print(f"leaf extract {p}", flush=True)
        h.apply_file(str(p), locations=True, idx="flex_mem")
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps({"type": "FeatureCollection", "features": h.feats}))
    print(json.dumps({"features": len(h.feats), "skipped_geom": h.skipped_geom, "bytes": args.out_json.stat().st_size}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
