#!/usr/bin/env python3
"""List landcover/water areas that fail create_multipolygon (OSM id, tags, rough area)."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import osmium

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo_util import M_PER_DEG_LAT, classify_landcover, classify_water  # noqa: E402

WKB = osmium.geom.WKBFactory()


def rough_area_m2(a: osmium.osm.Area) -> tuple[float | None, list[float] | None]:
    """Envelope area from outer-ring node spans when WKB assembly fails."""
    minx = miny = math.inf
    maxx = maxy = -math.inf
    n = 0
    try:
        for ring in a.outer_rings():
            for node in ring:
                try:
                    lon, lat = float(node.lon), float(node.lat)
                except Exception:
                    continue
                minx, maxx = min(minx, lon), max(maxx, lon)
                miny, maxy = min(miny, lat), max(maxy, lat)
                n += 1
    except Exception:
        return None, None
    if n < 3 or not math.isfinite(minx):
        return None, None
    lat0 = 0.5 * (miny + maxy)
    w_m = (maxx - minx) * M_PER_DEG_LAT * math.cos(math.radians(lat0))
    h_m = (maxy - miny) * M_PER_DEG_LAT
    return abs(w_m * h_m), [minx, miny, maxx, maxy]


class SkipDumper(osmium.SimpleHandler):
    def __init__(self, mode: str):
        super().__init__()
        self.mode = mode
        self.seen: set[str] = set()
        self.rows: list[dict] = []

    def area(self, a: osmium.osm.Area) -> None:
        tags = {t.k: t.v for t in a.tags}
        if self.mode == "landcover":
            if classify_landcover(tags) is None:
                return
        elif self.mode == "water":
            if not classify_water(tags):
                return
        else:
            return
        from_way = a.from_way() if callable(getattr(a, "from_way", None)) else bool(getattr(a, "from_way", True))
        key = f"{'w' if from_way else 'r'}/{a.orig_id()}"
        if key in self.seen:
            return
        self.seen.add(key)
        try:
            WKB.create_multipolygon(a)
            return
        except RuntimeError as exc:
            area_m2, bounds = rough_area_m2(a)
            self.rows.append(
                {
                    "osm": key,
                    "from_way": bool(from_way),
                    "tags": tags,
                    "class": classify_landcover(tags) if self.mode == "landcover" else "water",
                    "rough_area_km2": None if area_m2 is None else round(area_m2 / 1e6, 3),
                    "bounds": bounds,
                    "error": str(exc)[:200],
                }
            )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pbf", action="append", required=True, type=Path)
    ap.add_argument("--mode", choices=("landcover", "water"), required=True)
    ap.add_argument("--out-jsonl", required=True, type=Path)
    ap.add_argument("--out-summary", type=Path)
    args = ap.parse_args()

    h = SkipDumper(args.mode)
    for pbf in args.pbf:
        print(f"scan {args.mode} {pbf}", flush=True)
        before = len(h.rows)
        h.apply_file(str(pbf), locations=True, idx="flex_mem")
        print(f"  +{len(h.rows) - before} skipped total={len(h.rows)}", flush=True)

    args.out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    with args.out_jsonl.open("w", encoding="utf-8") as f:
        for row in sorted(h.rows, key=lambda r: -(r.get("rough_area_km2") or 0)):
            f.write(json.dumps(row) + "\n")

    summary = {
        "mode": args.mode,
        "count": len(h.rows),
        "rows": sorted(h.rows, key=lambda r: -(r.get("rough_area_km2") or 0)),
    }
    if args.out_summary:
        args.out_summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"mode": args.mode, "count": len(h.rows)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
