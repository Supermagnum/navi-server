#!/usr/bin/env python3
"""Extract OSM water polygons for Round-3 landcover cutouts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import osmium
import shapely.wkb as wkblib
from shapely.geometry import mapping
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo_util import area_m2, classify_water  # noqa: E402

WKB = osmium.geom.WKBFactory()


class WaterCollector(osmium.SimpleHandler):
    def __init__(self, min_m2: float):
        super().__init__()
        self.min_m2 = min_m2
        self.seen: set[str] = set()
        self.features: list[dict] = []
        self.kept = 0
        self.skipped_geom = 0
        self.skipped_small = 0

    def area(self, a: osmium.osm.Area) -> None:
        tags = {t.k: t.v for t in a.tags}
        if not classify_water(tags):
            return
        from_way = a.from_way() if callable(getattr(a, "from_way", None)) else bool(getattr(a, "from_way", True))
        key = f"{'w' if from_way else 'r'}/{a.orig_id()}"
        if key in self.seen:
            return
        self.seen.add(key)
        try:
            wkb = WKB.create_multipolygon(a)
        except RuntimeError:
            self.skipped_geom += 1
            return
        geom = make_valid(wkblib.loads(wkb, hex=True))
        if geom.is_empty:
            self.skipped_geom += 1
            return
        a_m2 = area_m2(geom)
        if a_m2 < self.min_m2:
            self.skipped_small += 1
            return
        self.features.append(
            {
                "type": "Feature",
                "properties": {
                    "class": "water",
                    "osm": key,
                    "area_m2": round(a_m2, 1),
                },
                "geometry": mapping(geom),
            }
        )
        self.kept += 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pbf", action="append", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--min-km2", type=float, default=0.05)
    ap.add_argument("--stats", type=Path)
    args = ap.parse_args()

    acc = WaterCollector(args.min_km2 * 1e6)
    for pbf in args.pbf:
        print(f"collect water {pbf}", flush=True)
        before = acc.kept
        acc.apply_file(str(pbf), locations=True, idx="flex_mem")
        print(
            f"  +{acc.kept - before} kept total={acc.kept} "
            f"skipped_geom={acc.skipped_geom} small={acc.skipped_small}",
            flush=True,
        )

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps({"type": "FeatureCollection", "features": acc.features}),
        encoding="utf-8",
    )
    stats = {
        "kept": acc.kept,
        "skipped_geom": acc.skipped_geom,
        "skipped_small": acc.skipped_small,
        "min_km2": args.min_km2,
        "output_bytes": args.out_json.stat().st_size,
    }
    if args.stats:
        args.stats.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
