#!/usr/bin/env python3
"""Regional clip helpers and .poly writer for NaviOverview trial regions."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from shapely.geometry import MultiPolygon, mapping, shape
from shapely.ops import unary_union
from shapely.validation import make_valid

# Proposed worldwide macro regions (Geofabrik continent tree, Europe split).
# Scandinavia trial builds Europe-North (+ optional per-country packs).
PROPOSED_REGIONS = {
    "Europe-North": {
        "geofabrik": ["europe/norway", "europe/sweden", "europe/finland", "europe/denmark"],
        "countries": ["Norway", "Sweden", "Finland", "Denmark"],
        "note": "Nordic Geofabrik extracts; matches navi leaf country grouping.",
    },
    "Europe-West": {
        "geofabrik": ["europe/germany", "europe/france", "europe/benelux", "europe/british-isles", "europe/switzerland", "europe/austria"],
        "note": "Proposed; not built in this Scandinavia trial.",
    },
    "Europe-South": {
        "geofabrik": ["europe/italy", "europe/spain", "europe/portugal", "europe/greece", "europe/balkans"],
        "note": "Proposed; not built in this Scandinavia trial.",
    },
    "Europe-East": {
        "geofabrik": ["europe/poland", "europe/ukraine", "europe/romania", "europe/russia-european"],
        "note": "Proposed; not built in this Scandinavia trial.",
    },
    "North-America": {"geofabrik": ["north-america"], "note": "Proposed"},
    "South-America": {"geofabrik": ["south-america"], "note": "Proposed"},
    "Africa": {"geofabrik": ["africa"], "note": "Proposed"},
    "Asia": {"geofabrik": ["asia"], "note": "Proposed"},
    "Australia-Oceania": {"geofabrik": ["australia-oceania"], "note": "Proposed"},
    "Central-America": {"geofabrik": ["central-america"], "note": "Proposed"},
    "Antarctica": {"geofabrik": ["antarctica"], "note": "Proposed"},
}

COUNTRY_PREFIX = {
    "Norway": "Norway_",
    "Sweden": "Sweden_",
    "Finland": "Finland_",
    "Denmark": "Denmark_",
}


def load_poly(path: Path):
    """Parse Osmosis .poly (lon lat per line)."""
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    rings = []
    coords = []
    for line in text:
        s = line.strip()
        if not s:
            continue
        if s == "END" or s == "end":
            if coords:
                if coords[0] != coords[-1]:
                    coords.append(coords[0])
                if len(coords) >= 4:
                    rings.append(coords)
                coords = []
            continue
        if re.match(r"^-?\d", s) or s[0].isdigit() or s.startswith("-"):
            parts = s.split()
            if len(parts) >= 2:
                try:
                    lon, lat = float(parts[0]), float(parts[1])
                    coords.append((lon, lat))
                except ValueError:
                    continue
    if coords:
        if coords[0] != coords[-1]:
            coords.append(coords[0])
        if len(coords) >= 4:
            rings.append(coords)
    polys = []
    for ring in rings:
        try:
            from shapely.geometry import Polygon

            p = make_valid(Polygon(ring))
            if not p.is_empty:
                polys.append(p)
        except Exception:
            continue
    if not polys:
        return None
    if len(polys) == 1:
        return polys[0]
    return make_valid(unary_union(polys))


def union_country_borders(borders_dir: Path, country: str):
    prefix = COUNTRY_PREFIX[country]
    geoms = []
    for p in sorted(borders_dir.glob(f"{prefix}*.poly")):
        # Skip remote territories for mainland Scandinavia packs where noted.
        if country == "Norway" and any(x in p.name for x in ("Svalbard", "Jan Mayen", "Bouvet")):
            continue
        g = load_poly(p)
        if g is not None and not g.is_empty:
            geoms.append(g)
    if not geoms:
        raise SystemExit(f"no borders for {country} in {borders_dir}")
    return make_valid(unary_union(geoms))


def write_poly(path: Path, name: str, geom) -> None:
    """Write a simple single/multi ring Osmosis .poly for generator bordersRect."""
    from shapely.geometry import MultiPolygon, Polygon

    path.parent.mkdir(parents=True, exist_ok=True)
    parts = []
    if isinstance(geom, Polygon):
        parts = [geom]
    elif isinstance(geom, MultiPolygon):
        parts = list(geom.geoms)
    else:
        parts = [geom]
    lines = [name]
    for i, poly in enumerate(parts, start=1):
        lines.append(str(i))
        for lon, lat in poly.exterior.coords:
            lines.append(f"\t{lon:.7E}\t{lat:.7E}")
        lines.append("END")
    lines.append("END")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def clip_fc(fc: dict, region_geom, exclusive: bool, region_id: str, all_regions: dict | None) -> dict:
    """Clip FeatureCollection to region. Exclusive: keep only features whose centroid is in region.

    Overlap policy: exclusive centroid ownership. No buffer duplicates. Small gaps at borders
    are acceptable for overview; coverage can be expanded later with a one-sided buffer if needed.
    """
    out = []
    for feat in fc["features"]:
        g = make_valid(shape(feat["geometry"]))
        if g.is_empty:
            continue
        c = g.centroid
        if exclusive:
            if not region_geom.contains(c) and not region_geom.touches(c):
                # also accept intersection-heavy features whose centroid falls just outside
                if not region_geom.intersects(g):
                    continue
                # if centroid outside, assign by largest intersection area among regions if provided
                if all_regions:
                    best_id = None
                    best_a = 0.0
                    for rid, rg in all_regions.items():
                        inter = g.intersection(rg)
                        a = inter.area if not inter.is_empty else 0.0
                        if a > best_a:
                            best_a = a
                            best_id = rid
                    if best_id != region_id:
                        continue
                elif not region_geom.contains(c):
                    continue
        clipped = make_valid(g.intersection(region_geom))
        if clipped.is_empty:
            continue
        if clipped.geom_type == "GeometryCollection":
            from shapely.geometry import MultiLineString, MultiPolygon

            polys = [x for x in clipped.geoms if x.geom_type in ("Polygon", "MultiPolygon")]
            lines = [x for x in clipped.geoms if x.geom_type in ("LineString", "MultiLineString")]
            if polys:
                clipped = unary_union(polys)
            elif lines:
                clipped = unary_union(lines)
            else:
                continue
        out.append({"type": "Feature", "properties": dict(feat["properties"]), "geometry": mapping(clipped)})
    return {"type": "FeatureCollection", "features": out}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--borders-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--landcover", type=Path)
    ap.add_argument("--contours", type=Path)
    ap.add_argument("--propose-json", type=Path)
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    if args.propose_json:
        args.propose_json.write_text(json.dumps(PROPOSED_REGIONS, indent=2) + "\n", encoding="utf-8")

    countries = {}
    for c in COUNTRY_PREFIX:
        countries[c] = union_country_borders(args.borders_dir, c)
        write_poly(args.out_dir / f"{c}.poly", c, countries[c])
        (args.out_dir / f"{c}.geojson").write_text(
            json.dumps({"type": "Feature", "properties": {"name": c}, "geometry": mapping(countries[c])}),
            encoding="utf-8",
        )

    europe_north = make_valid(unary_union(list(countries.values())))
    write_poly(args.out_dir / "Europe-North.poly", "Europe-North", europe_north)
    (args.out_dir / "Europe-North.geojson").write_text(
        json.dumps(
            {"type": "Feature", "properties": {"name": "Europe-North"}, "geometry": mapping(europe_north)}
        ),
        encoding="utf-8",
    )

    all_regions = {**countries, "Europe-North": europe_north}
    report = {"regions": {}, "overlap_policy": "exclusive_centroid_or_max_intersection"}

    for name, geom in all_regions.items():
        minx, miny, maxx, maxy = geom.bounds
        report["regions"][name] = {
            "bbox": [minx, miny, maxx, maxy],
            "area_deg2": geom.area,
        }
        if args.landcover and args.landcover.is_file():
            fc = json.loads(args.landcover.read_text(encoding="utf-8"))
            clipped = clip_fc(fc, geom, exclusive=(name != "Europe-North"), region_id=name, all_regions=countries if name != "Europe-North" else None)
            outp = args.out_dir / f"{name}-landcover.geojson"
            outp.write_text(json.dumps(clipped), encoding="utf-8")
            report["regions"][name]["landcover_features"] = len(clipped["features"])
            report["regions"][name]["landcover_bytes"] = outp.stat().st_size
        if args.contours and args.contours.is_file():
            fc = json.loads(args.contours.read_text(encoding="utf-8"))
            clipped = clip_fc(fc, geom, exclusive=(name != "Europe-North"), region_id=name, all_regions=countries if name != "Europe-North" else None)
            outp = args.out_dir / f"{name}-contours.geojson"
            outp.write_text(json.dumps(clipped), encoding="utf-8")
            report["regions"][name]["contour_features"] = len(clipped["features"])
            report["regions"][name]["contour_bytes"] = outp.stat().st_size

    (args.out_dir / "regions-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
