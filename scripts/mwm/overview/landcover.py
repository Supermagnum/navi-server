#!/usr/bin/env python3
"""Dedupe, dissolve, simplify and land-clip overview landcover polygons."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osmium
import shapely.wkb as wkblib
from shapely.ops import unary_union
from shapely.validation import make_valid

from geo_util import (
    classify_landcover,
    clip_to_land,
    filter_small_polygons,
    iter_polygons,
    load_geojson_union,
    simplify_m,
)

WKB = osmium.geom.WKBFactory()


class AreaCollector(osmium.SimpleHandler):
    def __init__(self) -> None:
        super().__init__()
        self.by_class: dict[str, dict[str, object]] = defaultdict(dict)
        self.seen = 0
        self.kept = 0
        self.skipped_geom = 0

    def area(self, a: osmium.osm.Area) -> None:
        self.seen += 1
        tags = {t.k: t.v for t in a.tags}
        cls = classify_landcover(tags)
        if cls is None:
            return
        from_way = a.from_way() if callable(getattr(a, "from_way", None)) else bool(getattr(a, "from_way", True))
        key = f"{'w' if from_way else 'r'}/{a.orig_id()}"
        bucket = self.by_class[cls]
        if key in bucket:
            return
        try:
            wkb = WKB.create_multipolygon(a)
        except RuntimeError:
            self.skipped_geom += 1
            return
        geom = make_valid(wkblib.loads(wkb, hex=True))
        if geom.is_empty:
            self.skipped_geom += 1
            return
        bucket[key] = geom
        self.kept += 1


def collect_file(path: Path, acc: AreaCollector) -> None:
    print(f"collect {path}", flush=True)
    acc.apply_file(str(path), locations=True, idx="flex_mem")
    print(f"  done {path.name} kept={acc.kept} seen={acc.seen} skipped_geom={acc.skipped_geom}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pbf", action="append", required=True, type=Path)
    ap.add_argument("--land", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--stats", type=Path)
    args = ap.parse_args()

    acc = AreaCollector()
    for pbf in args.pbf:
        collect_file(pbf, acc)

    print(f"load land mask {args.land}", flush=True)
    land = load_geojson_union(args.land)
    # Clip land to Scandinavia-ish envelope of collected features.
    all_bounds = []
    for bucket in acc.by_class.values():
        for g in bucket.values():
            all_bounds.append(g.bounds)
    if all_bounds:
        minx = min(b[0] for b in all_bounds) - 0.5
        miny = min(b[1] for b in all_bounds) - 0.5
        maxx = max(b[2] for b in all_bounds) + 0.5
        maxy = max(b[3] for b in all_bounds) + 0.5
        from shapely.geometry import box

        land = land.intersection(box(minx, miny, maxx, maxy))

    features = []
    stats: dict[str, dict] = {
        "collect_seen_areas": acc.seen,
        "collect_kept_unique": acc.kept,
        "collect_skipped_geom": acc.skipped_geom,
        "classes": {},
    }
    cell = 0.5
    for cls, bucket in sorted(acc.by_class.items()):
        print(f"dissolve {cls} n={len(bucket)} ({cell} deg tiles)", flush=True)
        tiles: dict[tuple[int, int], list] = defaultdict(list)
        for g in bucket.values():
            if g.is_empty:
                continue
            minx, miny, maxx, maxy = g.bounds
            cx = 0.5 * (minx + maxx)
            cy = 0.5 * (miny + maxy)
            tiles[(int(math.floor(cx / cell)), int(math.floor(cy / cell)))].append(g)
        n_poly = 0
        for (tx, ty), parts in sorted(tiles.items()):
            print(f"  tile {cls} {tx},{ty} n={len(parts)}", flush=True)
            # Dissolve per tile for RAM only. Do NOT clip to the tile box —
            # that cut features at 0.5° boundaries (visible at 60.0°N / 10.5°E)
            # and dropped multipolygon parts whose centroid fell in another tile.
            dissolved = make_valid(unary_union(parts))
            dissolved = simplify_m(dissolved)
            clipped = clip_to_land(dissolved, land)
            clipped = filter_small_polygons(clipped)
            for poly in iter_polygons(clipped):
                features.append(
                    {
                        "type": "Feature",
                        "properties": {"class": cls},
                        "geometry": poly.__geo_interface__,
                    }
                )
                n_poly += 1
        stats["classes"][cls] = {
            "input_unique_ids": len(bucket),
            "output_polygons": n_poly,
            "tiles": len(tiles),
        }
        print(f"  {cls}: {n_poly} polygons", flush=True)

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    fc = {"type": "FeatureCollection", "features": features}
    args.out_json.write_text(json.dumps(fc), encoding="utf-8")
    stats["output_features"] = len(features)
    stats["output_bytes"] = args.out_json.stat().st_size
    if args.stats:
        args.stats.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
