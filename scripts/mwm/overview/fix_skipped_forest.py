#!/usr/bin/env python3
"""Repair skipped forest relations via osmium getid + member-way polygonize."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import osmium
from shapely.geometry import LineString, mapping
from shapely.ops import polygonize, unary_union
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo_util import area_m2  # noqa: E402


class WayPolygonizer(osmium.SimpleHandler):
    def __init__(self, target_id: int):
        super().__init__()
        self.target_id = target_id
        self.lines: list[LineString] = []
        self.tags: dict[str, str] = {}
        self.found = False
        self.n_ways = 0

    def relation(self, r: osmium.osm.Relation) -> None:
        if r.id != self.target_id:
            return
        self.found = True
        self.tags = {t.k: t.v for t in r.tags}

    def way(self, w: osmium.osm.Way) -> None:
        self.n_ways += 1
        try:
            coords = [(n.lon, n.lat) for n in w.nodes if n.location.valid()]
        except Exception:
            return
        if len(coords) >= 2:
            self.lines.append(LineString(coords))


def try_fix(rel_id: int, extracts: Path, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f"r{rel_id}.osm.pbf"
    found_src = None
    for c in ("norway", "sweden", "finland", "denmark"):
        src = extracts / f"{c}-latest.osm.pbf"
        if not src.is_file():
            continue
        cmd = ["osmium", "getid", "-r", "-t", str(src), f"r{rel_id}", "-o", str(tmp), "--overwrite"]
        rc = subprocess.run(cmd, capture_output=True, text=True)
        if rc.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 100:
            found_src = c
            break
    if not found_src:
        return {"osm": f"r/{rel_id}", "status": "not_found_in_extracts"}

    h = WayPolygonizer(rel_id)
    h.apply_file(str(tmp), locations=True, idx="flex_mem")
    if not h.lines:
        return {"osm": f"r/{rel_id}", "status": "no_ways", "source": found_src}
    polys = list(polygonize(h.lines))
    if not polys:
        return {
            "osm": f"r/{rel_id}",
            "status": "polygonize_empty",
            "source": found_src,
            "ways": h.n_ways,
        }
    geom = make_valid(unary_union(polys))
    if geom.is_empty:
        return {"osm": f"r/{rel_id}", "status": "empty_geom", "source": found_src}
    gj = out_dir / f"r{rel_id}.geojson"
    gj.write_text(
        json.dumps(
            {
                "type": "Feature",
                "properties": {
                    "osm": f"r/{rel_id}",
                    "fix": "way_polygonize",
                    "tags": h.tags,
                    "class": "forest",
                },
                "geometry": mapping(geom),
            }
        ),
        encoding="utf-8",
    )
    return {
        "osm": f"r/{rel_id}",
        "status": "fixed_polygonize",
        "source": found_src,
        "area_km2": round(area_m2(geom) / 1e6, 3),
        "ways": h.n_ways,
        "polygons": len(polys),
        "tags": h.tags,
        "geojson": str(gj),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skipped", required=True, type=Path)
    ap.add_argument("--extracts", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--min-km2", type=float, default=5.0)
    args = ap.parse_args()

    data = json.loads(args.skipped.read_text(encoding="utf-8"))
    rows = data.get("rows", data if isinstance(data, list) else [])
    results = []
    for row in rows:
        cls = row.get("class") or ""
        tags = row.get("tags") or {}
        is_forest = cls.startswith("forest") or tags.get("landuse") == "forest" or tags.get("natural") == "wood"
        osm = row.get("osm", "")
        if not is_forest or not osm.startswith("r/"):
            continue
        rough = row.get("rough_area_km2")
        if rough is not None and rough < args.min_km2:
            continue
        rid = int(osm.split("/", 1)[1])
        print(f"fix {osm} rough_km2={rough} tags={tags}", flush=True)
        results.append(try_fix(rid, args.extracts, args.out_dir))
        print(json.dumps(results[-1]), flush=True)

    summary = {"attempted": len(results), "results": results}
    (args.out_dir / "fix_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
