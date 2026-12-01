"""Shared geometry helpers for the NaviOverview trial (not used by the weekly bake)."""

from __future__ import annotations

import math
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.validation import make_valid

M_PER_DEG_LAT = 111320.0
SIMPLIFY_M = 190.0
REF_LAT_DEG = 61.0
HOLE_MIN_M2 = 1_000_000.0
BBOX_MIN_M = 1000.0


def classify_landcover(tags: dict[str, str]) -> str | None:
    landuse = tags.get("landuse")
    natural = tags.get("natural")
    leaf = tags.get("leaf_type") or tags.get("wood") or tags.get("leaf_cycle")
    if landuse == "forest" or natural == "wood":
        if leaf in ("coniferous", "deciduous", "mixed"):
            return f"forest_{leaf}"
        return "forest"
    if natural == "scrub":
        return "scrub"
    if natural == "heath":
        return "heath"
    if natural == "bare_rock":
        return "bare_rock"
    if natural == "wetland":
        return "wetland"
    return None


def classify_water(tags: dict[str, str]) -> bool:
    """True for polygonal water bodies used to punch lakes out of landcover."""
    natural = tags.get("natural")
    waterway = tags.get("waterway")
    landuse = tags.get("landuse")
    if natural == "water":
        return True
    if waterway in ("riverbank", "dock"):
        return True
    if landuse in ("reservoir", "basin"):
        return True
    return False


def classify_clearing(tags: dict[str, str]) -> bool:
    """Non-forest landuse/natural drawn above forest in leaf maps (clear forest coverage)."""
    landuse = tags.get("landuse")
    natural = tags.get("natural")
    if landuse in {
        "farmland",
        "meadow",
        "orchard",
        "vineyard",
        "grass",
        "residential",
        "industrial",
        "commercial",
        "retail",
        "construction",
        "brownfield",
        "cemetery",
        "quarry",
        "landfill",
        "recreation_ground",
        "village_green",
        "allotments",
        "farmyard",
        "logging",
        "clearcut",
    }:
        return True
    if natural in {"grassland", "sand", "beach", "mud", "scree", "shingle"}:
        return True
    return False


def class_to_osm_tags(cls: str) -> dict[str, str]:
    if cls.startswith("forest"):
        tags = {"landuse": "forest"}
        if cls == "forest_coniferous":
            tags["leaf_type"] = "coniferous"
        elif cls == "forest_deciduous":
            tags["leaf_type"] = "deciduous"
        elif cls == "forest_mixed":
            tags["leaf_type"] = "mixed"
        return tags
    return {"natural": cls}


def lonlat_to_m(lon: float, lat: float, lat0: float) -> tuple[float, float]:
    k = math.cos(math.radians(lat0))
    return lon * M_PER_DEG_LAT * k, lat * M_PER_DEG_LAT


def m_to_lonlat(x: float, y: float, lat0: float) -> tuple[float, float]:
    k = math.cos(math.radians(lat0))
    return x / (M_PER_DEG_LAT * k), y / M_PER_DEG_LAT


def project_geom(geom: BaseGeometry, lat0: float) -> BaseGeometry:
    def _proj(coords):
        out = []
        for lon, lat, *rest in coords:
            x, y = lonlat_to_m(lon, lat, lat0)
            if rest:
                out.append((x, y, *rest))
            else:
                out.append((x, y))
        return out

    from shapely.ops import transform

    return transform(lambda x, y, z=None: (*lonlat_to_m(x, y, lat0),)[:2], geom)


def unproject_geom(geom: BaseGeometry, lat0: float) -> BaseGeometry:
    from shapely.ops import transform

    return transform(lambda x, y, z=None: (*m_to_lonlat(x, y, lat0),)[:2], geom)


def simplify_m(geom: BaseGeometry, metres: float = SIMPLIFY_M) -> BaseGeometry:
    if geom.is_empty:
        return geom
    lat0 = geom.centroid.y if geom.centroid and not geom.centroid.is_empty else REF_LAT_DEG
    proj = project_geom(geom, lat0)
    simp = proj.simplify(metres, preserve_topology=True)
    return unproject_geom(simp, lat0)


def area_m2(geom: BaseGeometry) -> float:
    if geom.is_empty:
        return 0.0
    lat0 = geom.centroid.y if geom.centroid and not geom.centroid.is_empty else REF_LAT_DEG
    return float(project_geom(geom, lat0).area)


def bbox_max_side_m(geom: BaseGeometry) -> float:
    minx, miny, maxx, maxy = geom.bounds
    lat0 = 0.5 * (miny + maxy)
    x0, y0 = lonlat_to_m(minx, miny, lat0)
    x1, y1 = lonlat_to_m(maxx, maxy, lat0)
    return max(abs(x1 - x0), abs(y1 - y0))


def drop_small_holes(geom: BaseGeometry) -> BaseGeometry:
    def _one(p: Polygon) -> Polygon:
        holes = []
        for ring in p.interiors:
            h = Polygon(ring)
            if area_m2(h) >= HOLE_MIN_M2:
                holes.append(ring)
        return Polygon(p.exterior, holes)

    geom = make_valid(geom)
    if isinstance(geom, Polygon):
        return _one(geom)
    if isinstance(geom, MultiPolygon):
        return MultiPolygon([_one(p) for p in geom.geoms if not p.is_empty])
    return geom


def filter_small_polygons(geom: BaseGeometry) -> BaseGeometry:
    parts: list[Polygon] = []
    if geom.is_empty:
        return geom
    geoms = list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]
    for g in geoms:
        if not isinstance(g, Polygon) or g.is_empty:
            continue
        g = drop_small_holes(g)
        if g.is_empty:
            continue
        if bbox_max_side_m(g) < BBOX_MIN_M:
            continue
        parts.append(g)
    if not parts:
        return Polygon()
    if len(parts) == 1:
        return parts[0]
    return MultiPolygon(parts)


def load_geojson_union(path: Path) -> BaseGeometry:
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    geoms = []
    if data.get("type") == "FeatureCollection":
        for feat in data["features"]:
            geoms.append(shape(feat["geometry"]))
    else:
        geoms.append(shape(data["geometry"] if "geometry" in data else data))
    return unary_union(geoms)


def clip_to_land(geom: BaseGeometry, land: BaseGeometry) -> BaseGeometry:
    if geom.is_empty:
        return geom
    clipped = make_valid(geom).intersection(land)
    return filter_small_polygons(make_valid(clipped))


def iter_polygons(geom: BaseGeometry):
    geom = make_valid(geom)
    if geom.is_empty:
        return
    if isinstance(geom, Polygon):
        yield geom
        return
    if isinstance(geom, MultiPolygon):
        for p in geom.geoms:
            if not p.is_empty:
                yield p
        return
    if hasattr(geom, "geoms"):
        for g in geom.geoms:
            yield from iter_polygons(g)
