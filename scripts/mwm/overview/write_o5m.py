#!/usr/bin/env python3
"""Write synthetic OSM (PBF, then o5m) from landcover polygons and isoline lines."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import osmium
from shapely.geometry import shape

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo_util import class_to_osm_tags, iter_polygons


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--landcover", type=Path)
    ap.add_argument("--contours", type=Path)
    ap.add_argument("--out-pbf", required=True, type=Path)
    ap.add_argument("--out-o5m", required=True, type=Path)
    ap.add_argument("--only-class", action="append", default=[])
    args = ap.parse_args()

    only = set(args.only_class)
    nid = 0
    wid = 0
    rid = 0
    nodes: list = []
    ways: list = []
    rels: list = []

    def add_ring(coords) -> list[int]:
        nonlocal nid
        coords = list(coords)
        if coords[0] != coords[-1]:
            coords.append(coords[0])
        refs = []
        for lon, lat in coords:
            nid += 1
            nodes.append(osmium.osm.mutable.Node(id=nid, location=(float(lon), float(lat))))
            refs.append(nid)
        return refs

    n_poly = n_line = 0
    if args.landcover and args.landcover.is_file():
        fc = json.loads(args.landcover.read_text(encoding="utf-8"))
        for feat in fc["features"]:
            cls = feat["properties"]["class"]
            if only and "landcover" not in only and cls not in only and not any(
                cls.startswith(x) for x in only
            ):
                continue
            geom = shape(feat["geometry"])
            tags = class_to_osm_tags(cls)
            for poly in iter_polygons(geom):
                # Overview trial: emit outer ring only as a closed way. Holes under
                # 1 km2 are already dropped upstream; remaining holes are ignored
                # to avoid pyosmium RelationMember construction issues.
                outer = add_ring(poly.exterior.coords)
                wid += 1
                ways.append(osmium.osm.mutable.Way(id=wid, nodes=outer, tags=dict(tags)))
                n_poly += 1

    if args.contours and args.contours.is_file():
        fc = json.loads(args.contours.read_text(encoding="utf-8"))
        for feat in fc["features"]:
            cls = feat["properties"]["class"]
            ele = int(feat["properties"]["ele"])
            if only and cls not in only:
                continue
            geom = feat["geometry"]
            gtype = geom.get("type")
            if gtype == "LineString":
                lines = [geom["coordinates"]]
            elif gtype == "MultiLineString":
                lines = geom["coordinates"]
            else:
                continue
            for coords in lines:
                refs = []
                for lon, lat in coords:
                    nid += 1
                    nodes.append(
                        osmium.osm.mutable.Node(id=nid, location=(float(lon), float(lat)))
                    )
                    refs.append(nid)
                if len(refs) < 2:
                    continue
                wid += 1
                ways.append(
                    osmium.osm.mutable.Way(
                        id=wid,
                        nodes=refs,
                        tags={"isoline": cls, "ele": str(ele), "name": str(ele)},
                    )
                )
                n_line += 1

    args.out_pbf.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out_pbf.with_suffix(".tmp.pbf")
    if tmp.exists():
        tmp.unlink()
    writer = osmium.SimpleWriter(str(tmp))
    for n in nodes:
        writer.add_node(n)
    for w in ways:
        writer.add_way(w)
    for r in rels:
        writer.add_relation(r)
    writer.close()
    tmp.replace(args.out_pbf)
    # osmium on this host cannot write o5m; generator_tool accepts xml.
    xml_path = args.out_o5m.with_suffix(".osm")
    subprocess.check_call(
        ["osmium", "cat", str(args.out_pbf), "-o", str(xml_path), "--overwrite"]
    )
    args.out_o5m.write_bytes(xml_path.read_bytes()) if False else None
    # Keep the requested path as XML content with a sidecar .osm
    if args.out_o5m.suffix == ".o5m":
        # Leave a pointer file listing the xml path for the trial driver.
        args.out_o5m.write_text(str(xml_path) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "polygons": n_poly,
                "lines": n_line,
                "nodes": nid,
                "ways": wid,
                "relations": rid,
                "pbf_bytes": args.out_pbf.stat().st_size,
                "xml_bytes": xml_path.stat().st_size,
                "out_xml": str(xml_path),
                "out_o5m": str(args.out_o5m),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
