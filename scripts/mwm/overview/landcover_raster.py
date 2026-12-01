#!/usr/bin/env python3
"""Round-3 raster landcover: fine burn, coverage-fraction aggregate, water cut.

Burn each class at ~25 m (all_touched=False), aggregate to the target cell by
mean coverage, keep a cell only if coverage >= threshold. Water and sea are
never filled or assigned landcover.

Generator-only trial helper; not wired into the bake.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import osmium
import shapely.wkb as wkblib
from rasterio import features as rio_features
from rasterio.transform import from_origin
from scipy import ndimage
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo_util import (  # noqa: E402
    M_PER_DEG_LAT,
    classify_landcover,
    classify_water,
    clip_to_land,
    filter_small_polygons,
    iter_polygons,
    load_geojson_union,
    simplify_m,
)

WKB = osmium.geom.WKBFactory()

CLASS_CODES = {
    "forest": 1,
    "forest_coniferous": 1,
    "forest_deciduous": 1,
    "forest_mixed": 1,
    "scrub": 2,
    "heath": 3,
    "bare_rock": 4,
    "wetland": 5,
}
CODE_TO_CLASS = {
    1: "forest",
    2: "scrub",
    3: "heath",
    4: "bare_rock",
    5: "wetland",
}
# Assignment priority when several classes clear the threshold (higher first).
ASSIGN_ORDER = [1, 5, 2, 3, 4]


def bbox_to_grid(west, south, east, north, cell_m, lat0):
    m_per_deg_lon = M_PER_DEG_LAT * math.cos(math.radians(lat0))
    dx = cell_m / m_per_deg_lon
    dy = cell_m / M_PER_DEG_LAT
    width = max(1, int(math.ceil((east - west) / dx)))
    height = max(1, int(math.ceil((north - south) / dy)))
    transform = from_origin(west, north, dx, dy)
    return width, height, transform, dx, dy


class FineBurnHandler(osmium.SimpleHandler):
    """Stream OSM areas onto a fine uint8 grid (memmap-backed)."""

    def __init__(self, transform, shape_hw, mode: str, forest_only: bool = False, view_box=None):
        super().__init__()
        self.transform = transform
        self.height, self.width = shape_hw
        self.mode = mode  # "landcover" | "water"
        self.forest_only = forest_only
        self.view_box = view_box
        self.grid = None  # set by caller to ndarray/memmap
        self.seen: set[str] = set()
        self.kept = 0
        self.skipped_geom = 0
        self.skipped_empty = 0
        self.skipped_outside = 0
        self.by_class: dict[str, int] = defaultdict(int)

    def area(self, a: osmium.osm.Area) -> None:
        tags = {t.k: t.v for t in a.tags}
        if self.mode == "water":
            if not classify_water(tags):
                return
            code = 1
            cls_name = "water"
        else:
            cls = classify_landcover(tags)
            if cls is None:
                return
            code = CLASS_CODES.get(cls)
            if code is None:
                return
            if self.forest_only and code != 1:
                return
            cls_name = CODE_TO_CLASS[code]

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
            self.skipped_empty += 1
            return
        if self.view_box is not None and not geom.intersects(self.view_box):
            self.skipped_outside += 1
            return
        # Burn into a window around the geom to avoid full-grid rasterize cost.
        minx, miny, maxx, maxy = geom.bounds
        a11 = self.transform.a
        a22 = self.transform.e  # negative
        c = self.transform.c
        f = self.transform.f
        col0 = max(0, int(math.floor((minx - c) / a11)) - 1)
        col1 = min(self.width, int(math.ceil((maxx - c) / a11)) + 1)
        row0 = max(0, int(math.floor((f - maxy) / (-a22))) - 1)
        row1 = min(self.height, int(math.ceil((f - miny) / (-a22))) + 1)
        if col1 <= col0 or row1 <= row0:
            self.skipped_outside += 1
            return
        win_transform = from_origin(c + col0 * a11, f + row0 * a22, a11, -a22)
        chip = rio_features.rasterize(
            [(mapping(geom), int(code))],
            out_shape=(row1 - row0, col1 - col0),
            transform=win_transform,
            fill=0,
            dtype=np.uint8,
            all_touched=False,
        )
        window = self.grid[row0:row1, col0:col1]
        if self.mode == "water":
            window[chip > 0] = 1
        else:
            empty = window == 0
            write = (chip > 0) & empty
            window[write] = chip[write]
        self.kept += 1
        self.by_class[cls_name] += 1
        if self.kept % 20000 == 0:
            print(f"    …kept={self.kept} skipped_geom={self.skipped_geom}", flush=True)


def burn_geojson_fine(path: Path, transform, grid: np.ndarray, forest_only: bool) -> dict:
    """Burn pre-collected GeoJSON onto fine grid (inherits any upstream artefacts)."""
    by_class: dict[str, int] = defaultdict(int)
    fc = json.loads(path.read_text(encoding="utf-8"))
    kept = 0
    height, width = grid.shape
    a11 = transform.a
    a22 = transform.e
    c = transform.c
    f = transform.f
    for feat in fc["features"]:
        cls = feat["properties"]["class"]
        code = CLASS_CODES.get(cls)
        if code is None:
            continue
        if forest_only and code != 1:
            continue
        geom = make_valid(shape(feat["geometry"]))
        if geom.is_empty:
            continue
        minx, miny, maxx, maxy = geom.bounds
        col0 = max(0, int(math.floor((minx - c) / a11)) - 1)
        col1 = min(width, int(math.ceil((maxx - c) / a11)) + 1)
        row0 = max(0, int(math.floor((f - maxy) / (-a22))) - 1)
        row1 = min(height, int(math.ceil((f - miny) / (-a22))) + 1)
        if col1 <= col0 or row1 <= row0:
            continue
        win_transform = from_origin(c + col0 * a11, f + row0 * a22, a11, -a22)
        chip = rio_features.rasterize(
            [(mapping(geom), int(code))],
            out_shape=(row1 - row0, col1 - col0),
            transform=win_transform,
            fill=0,
            dtype=np.uint8,
            all_touched=False,
        )
        window = grid[row0:row1, col0:col1]
        empty = window == 0
        write = (chip > 0) & empty
        window[write] = chip[write]
        kept += 1
        by_class[CODE_TO_CLASS[code]] += 1
    return {"input_features": kept, "by_class_inputs": dict(by_class), "source": "geojson"}


def burn_water_geojson(path: Path, transform, grid: np.ndarray, min_area_m2: float) -> dict:
    from geo_util import area_m2

    fc = json.loads(path.read_text(encoding="utf-8"))
    kept = 0
    skipped_small = 0
    height, width = grid.shape
    a11, a22, c, f = transform.a, transform.e, transform.c, transform.f
    for feat in fc["features"]:
        geom = make_valid(shape(feat["geometry"]))
        if geom.is_empty:
            continue
        if area_m2(geom) < min_area_m2:
            skipped_small += 1
            continue
        minx, miny, maxx, maxy = geom.bounds
        col0 = max(0, int(math.floor((minx - c) / a11)) - 1)
        col1 = min(width, int(math.ceil((maxx - c) / a11)) + 1)
        row0 = max(0, int(math.floor((f - maxy) / (-a22))) - 1)
        row1 = min(height, int(math.ceil((f - miny) / (-a22))) + 1)
        if col1 <= col0 or row1 <= row0:
            continue
        win_transform = from_origin(c + col0 * a11, f + row0 * a22, a11, -a22)
        chip = rio_features.rasterize(
            [(mapping(geom), 1)],
            out_shape=(row1 - row0, col1 - col0),
            transform=win_transform,
            fill=0,
            dtype=np.uint8,
            all_touched=False,
        )
        grid[row0:row1, col0:col1][chip > 0] = 1
        kept += 1
    return {"water_features": kept, "skipped_small": skipped_small}


def aggregate_coverage(fine: np.ndarray, code: int, factor: int) -> np.ndarray:
    """Mean coverage of `code` over factor×factor fine blocks → coarse float32."""
    h, w = fine.shape
    hc = (h // factor) * factor
    wc = (w // factor) * factor
    trimmed = fine[:hc, :wc]
    blocks = trimmed.reshape(hc // factor, factor, wc // factor, factor)
    return (blocks == code).mean(axis=(1, 3), dtype=np.float32)


def aggregate_any(fine: np.ndarray, factor: int) -> np.ndarray:
    h, w = fine.shape
    hc = (h // factor) * factor
    wc = (w // factor) * factor
    trimmed = fine[:hc, :wc]
    blocks = trimmed.reshape(hc // factor, factor, wc // factor, factor)
    return blocks.max(axis=(1, 3)).astype(np.uint8)


def assign_from_coverage(coverages: dict[int, np.ndarray], threshold: float) -> np.ndarray:
    h, w = next(iter(coverages.values())).shape
    out = np.zeros((h, w), dtype=np.uint8)
    # Highest ASSIGN_ORDER first so earlier classes win ties.
    for code in ASSIGN_ORDER:
        cov = coverages.get(code)
        if cov is None:
            continue
        take = (cov >= threshold) & (out == 0)
        out[take] = code
    return out


def sieve_per_class(grid: np.ndarray, min_cells: int) -> np.ndarray:
    """Drop connected components smaller than min_cells, independently per class."""
    out = grid.copy()
    for code in sorted(set(np.unique(grid).tolist()) - {0}):
        mask = grid == code
        labeled, n = ndimage.label(mask)
        if n == 0:
            continue
        counts = np.bincount(labeled.ravel())
        keep = counts >= min_cells
        keep[0] = False
        out[mask & ~keep[labeled]] = 0
    return out


def fill_holes_not_water(grid: np.ndarray, water: np.ndarray, max_hole_cells: int) -> np.ndarray:
    """Morphological close per class; never write into water cells.

    Cap iterations hard: binary_closing on ~1e8-cell Scandinavia grids is otherwise
    multi-hour. One-cell neighbour close is enough to seal sieve pinholes without
    swallowing lakes (water mask is applied).
    """
    radius = max(1, int(math.sqrt(max(max_hole_cells, 1) / math.pi)))
    radius = min(radius, 2)
    struct = ndimage.generate_binary_structure(2, 1)
    out = grid.copy()
    wet = water > 0
    for code in sorted(set(np.unique(grid).tolist()) - {0}):
        print(f"  fill code={code} iters={radius}", flush=True)
        mask = grid == code
        closed = ndimage.binary_closing(mask, structure=struct, iterations=radius)
        add = closed & (out == 0) & ~wet
        out[add] = code
    return out


def polygonise(grid, transform, land, water_geom, cell_m: float):
    """Polygonise connected components. Do not unary_union every cell square."""
    features = []
    stats: dict[str, dict] = {cls: {"output_polygons": 0, "vertices": 0} for cls in CODE_TO_CLASS.values()}
    # One pass over the labelled coarse grid; shapes() already merges 4-connected runs.
    print("  shapes()…", flush=True)
    for geom, val in rio_features.shapes(grid.astype(np.uint8), mask=(grid > 0), transform=transform):
        code = int(val)
        cls = CODE_TO_CLASS.get(code)
        if cls is None:
            continue
        g = make_valid(shape(geom))
        if g.is_empty:
            continue
        g = simplify_m(g, metres=cell_m)
        # Land/water already applied on the raster; skip per-polygon clip/difference.
        g = filter_small_polygons(g)
        for poly in iter_polygons(g):
            features.append(
                {"type": "Feature", "properties": {"class": cls}, "geometry": mapping(poly)}
            )
            stats[cls]["output_polygons"] += 1
            stats[cls]["vertices"] += len(poly.exterior.coords)
            for ring in poly.interiors:
                stats[cls]["vertices"] += len(ring.coords)
        if sum(s["output_polygons"] for s in stats.values()) % 5000 == 0:
            print(f"    …polygons={sum(s['output_polygons'] for s in stats.values())}", flush=True)
    return features, stats


def forest_coverage_pct(coverages: dict[int, np.ndarray], land_mask: np.ndarray, water: np.ndarray) -> float:
    """Share of land (non-water) coarse cells with forest coverage >= 0.5, for reporting."""
    land = (land_mask > 0) & (water == 0)
    if not land.any():
        return 0.0
    forest = coverages.get(1)
    if forest is None:
        return 0.0
    return float(100.0 * (forest[land] >= 0.5).mean())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True, help="west,south,east,north")
    ap.add_argument("--cell-m", type=float, required=True)
    ap.add_argument("--fine-m", type=float, default=25.0)
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--pbf", action="append", type=Path, default=[])
    ap.add_argument("--geojson-in", type=Path)
    ap.add_argument("--water-pbf", action="append", type=Path, default=[])
    ap.add_argument("--water-geojson", type=Path)
    ap.add_argument("--water-min-km2", type=float, default=0.05, help="drop water polys below this")
    ap.add_argument("--land", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--stats", type=Path)
    ap.add_argument("--fine-memmap", type=Path, help="path for fine landcover memmap")
    ap.add_argument("--water-memmap", type=Path)
    ap.add_argument("--land-memmap", type=Path, help="optional cached land mask memmap")
    ap.add_argument(
        "--reuse-fine",
        action="store_true",
        help="reuse existing fine/water/land memmaps (skip burn); size must match",
    )
    ap.add_argument("--burn-only", action="store_true", help="burn fine grids then exit")
    ap.add_argument("--forest-only", action="store_true")
    ap.add_argument("--sieve-km2", type=float, default=None)
    ap.add_argument("--fill-km2", type=float, default=None)
    ap.add_argument(
        "--align-factor",
        type=int,
        default=10,
        help="trim fine grid to multiple of this (default 10 = 250/25) so 125 and 250 share one burn",
    )
    args = ap.parse_args()

    if abs(args.cell_m / args.fine_m - round(args.cell_m / args.fine_m)) > 1e-6:
        raise SystemExit(f"cell-m {args.cell_m} must be an integer multiple of fine-m {args.fine_m}")
    factor = int(round(args.cell_m / args.fine_m))
    align = max(args.align_factor, factor)

    west, south, east, north = (float(x) for x in args.bbox.split(","))
    lat0 = 0.5 * (south + north)
    fw, fh, fine_transform, fdx, fdy = bbox_to_grid(west, south, east, north, args.fine_m, lat0)
    fw = (fw // align) * align
    fh = (fh // align) * align
    cw, ch = fw // factor, fh // factor
    coarse_transform = from_origin(west, north, fdx * factor, fdy * factor)

    cell_area_m2 = args.cell_m * args.cell_m
    sieve_km2 = args.sieve_km2 if args.sieve_km2 is not None else (0.25 if args.cell_m <= 150 else 1.0)
    fill_km2 = args.fill_km2 if args.fill_km2 is not None else (1.0 if args.cell_m <= 150 else 2.0)
    sieve_cells = max(1, int(sieve_km2 * 1e6 / cell_area_m2))
    fill_cells = max(1, int(fill_km2 * 1e6 / cell_area_m2))

    t0 = time.time()
    print(
        f"fine {fw}x{fh} @{args.fine_m}m → coarse {cw}x{ch} @{args.cell_m}m "
        f"factor={factor} thresh={args.threshold} sieve>={sieve_cells}c fill<={fill_cells}c "
        f"reuse={args.reuse_fine}",
        flush=True,
    )

    mm_path = args.fine_memmap or (args.out_json.parent / "fine_lc.dat")
    wpath = args.water_memmap or (args.out_json.parent / "fine_water.dat")
    lpath = args.land_memmap or (args.out_json.parent / "fine_land.dat")
    mm_path.parent.mkdir(parents=True, exist_ok=True)

    burn_stats: dict = {"source": "reuse" if args.reuse_fine else None}
    water_stats: dict = {}
    t_burn = t_water = 0.0

    if args.reuse_fine:
        if not mm_path.is_file() or not wpath.is_file() or not lpath.is_file():
            raise SystemExit(f"--reuse-fine needs existing {mm_path}, {wpath}, {lpath}")
        fine = np.memmap(mm_path, dtype=np.uint8, mode="r+", shape=(fh, fw))
        water_fine = np.memmap(wpath, dtype=np.uint8, mode="r", shape=(fh, fw))
        land_fine = np.memmap(lpath, dtype=np.uint8, mode="r", shape=(fh, fw))
        burn_path = mm_path.with_suffix(".burn.json")
        if burn_path.is_file():
            burn_stats = json.loads(burn_path.read_text(encoding="utf-8"))
        water_path_stats = wpath.with_suffix(".stats.json")
        if water_path_stats.is_file():
            water_stats = json.loads(water_path_stats.read_text(encoding="utf-8"))
        print(f"reusing fine memmaps nonzero_lc={int((fine > 0).sum())}", flush=True)
    else:
        if mm_path.exists():
            mm_path.unlink()
        if wpath.exists():
            wpath.unlink()
        if lpath.exists():
            lpath.unlink()
        fine = np.memmap(mm_path, dtype=np.uint8, mode="w+", shape=(fh, fw))
        fine[:] = 0
        if args.geojson_in:
            print(f"burn geojson {args.geojson_in}", flush=True)
            burn_stats = burn_geojson_fine(args.geojson_in, fine_transform, fine, args.forest_only)
        else:
            if not args.pbf:
                raise SystemExit("need --pbf or --geojson-in")
            view = box(west, south, east, north)
            handler = FineBurnHandler(
                fine_transform, (fh, fw), mode="landcover", forest_only=args.forest_only, view_box=view
            )
            handler.grid = fine
            for pbf in args.pbf:
                print(f"burn landcover {pbf}", flush=True)
                before_skip = handler.skipped_geom
                before_kept = handler.kept
                handler.apply_file(str(pbf), locations=True, idx="flex_mem")
                print(
                    f"  kept=+{handler.kept - before_kept} total={handler.kept} "
                    f"skipped_geom={handler.skipped_geom} (+{handler.skipped_geom - before_skip}) "
                    f"empty={handler.skipped_empty} outside={handler.skipped_outside}",
                    flush=True,
                )
            burn_stats = {
                "collect_kept_unique": handler.kept,
                "collect_skipped_geom": handler.skipped_geom,
                "collect_skipped_empty": handler.skipped_empty,
                "collect_skipped_outside": handler.skipped_outside,
                "by_class_inputs": dict(handler.by_class),
                "source": "pbf",
                "fine_shape": [fh, fw],
            }
        fine.flush()
        t_burn = time.time() - t0
        print(f"landcover burn {t_burn:.1f}s nonzero={int((fine > 0).sum())}", flush=True)
        mm_path.with_suffix(".burn.json").write_text(json.dumps(burn_stats, indent=2) + "\n", encoding="utf-8")

        water_fine = np.memmap(wpath, dtype=np.uint8, mode="w+", shape=(fh, fw))
        water_fine[:] = 0
        t_w0 = time.time()
        if args.water_geojson and args.water_geojson.is_file():
            print(f"burn water geojson {args.water_geojson}", flush=True)
            water_stats = burn_water_geojson(
                args.water_geojson, fine_transform, water_fine, args.water_min_km2 * 1e6
            )
        elif args.water_pbf:
            wh = FineBurnHandler(
                fine_transform, (fh, fw), mode="water", view_box=box(west, south, east, north)
            )
            wh.grid = water_fine
            for pbf in args.water_pbf:
                print(f"burn water {pbf}", flush=True)
                wh.apply_file(str(pbf), locations=True, idx="flex_mem")
                print(f"  water kept={wh.kept} skipped_geom={wh.skipped_geom}", flush=True)
            water_stats = {
                "water_features": wh.kept,
                "collect_skipped_geom": wh.skipped_geom,
                "source": "pbf",
            }
        else:
            print("WARNING: no water source; lakes may be filled", flush=True)
        fine[water_fine > 0] = 0
        water_fine.flush()
        fine.flush()
        t_water = time.time() - t_w0
        print(f"water burn+cut {t_water:.1f}s water_cells={int((water_fine > 0).sum())}", flush=True)
        wpath.with_suffix(".stats.json").write_text(json.dumps(water_stats, indent=2) + "\n", encoding="utf-8")

        print(f"load land {args.land}", flush=True)
        land_geom_full = load_geojson_union(args.land)
        land_geom_full = land_geom_full.intersection(box(west - 0.5, south - 0.5, east + 0.5, north + 0.5))
        land_fine = np.memmap(lpath, dtype=np.uint8, mode="w+", shape=(fh, fw))
        land_fine[:] = rio_features.rasterize(
            [(mapping(land_geom_full), 1)],
            out_shape=(fh, fw),
            transform=fine_transform,
            fill=0,
            dtype=np.uint8,
            all_touched=False,
        )
        fine[land_fine == 0] = 0
        fine.flush()
        land_fine.flush()

    land_fine_ok = (np.asarray(land_fine) > 0) & (np.asarray(water_fine) == 0)
    fine_forest_pct = (
        float(100.0 * ((np.asarray(fine) == 1) & land_fine_ok).sum() / land_fine_ok.sum())
        if land_fine_ok.any()
        else 0.0
    )
    print(f"fine-res forest % of land (leaf-like): {fine_forest_pct:.2f}", flush=True)

    if args.burn_only:
        print("burn-only complete", flush=True)
        return 0

    print(f"load land {args.land}", flush=True)
    land = load_geojson_union(args.land)
    land = land.intersection(box(west - 0.5, south - 0.5, east + 0.5, north + 0.5))

    # Aggregate coverages
    t1 = time.time()
    print("aggregate coverage…", flush=True)
    coverages = {}
    for code in CODE_TO_CLASS:
        if args.forest_only and code != 1:
            continue
        coverages[code] = aggregate_coverage(fine, code, factor)
        print(f"  code {code} mean={float(coverages[code].mean()):.4f}", flush=True)
    water_coarse = aggregate_any(water_fine, factor)
    land_coarse = aggregate_any(land_fine, factor)
    # Clear coverage outside land / on water
    for code in list(coverages):
        coverages[code][water_coarse > 0] = 0
        coverages[code][land_coarse == 0] = 0

    grid = assign_from_coverage(coverages, args.threshold)
    grid[water_coarse > 0] = 0
    grid[land_coarse == 0] = 0
    print(f"assigned nonzero={int((grid > 0).sum())}", flush=True)

    print(f"sieve per-class min_cells={sieve_cells}…", flush=True)
    grid = sieve_per_class(grid, sieve_cells)
    print(f"fill holes max_cells={fill_cells} (skip water)…", flush=True)
    grid = fill_holes_not_water(grid, water_coarse, fill_cells)
    t_agg = time.time() - t1

    # Raster path already punched water at fine/coarse resolution. Skipping a
    # full-Scandinavia water unary_union here (100k polys / 700+ MiB) — it OOM/stalls.
    water_geom = None

    t2 = time.time()
    features, class_stats = polygonise(grid, coarse_transform, land, water_geom, args.cell_m)
    t_poly = time.time() - t2

    # Forest % of land cells at this threshold (assigned) and at 0.5 coverage for compare
    land_cells = (land_coarse > 0) & (water_coarse == 0)
    forest_assigned_pct = (
        float(100.0 * ((grid == 1) & land_cells).sum() / land_cells.sum()) if land_cells.any() else 0.0
    )
    forest_cov05_pct = forest_coverage_pct(coverages, land_coarse, water_coarse)

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")

    stats = {
        "cell_m": args.cell_m,
        "fine_m": args.fine_m,
        "threshold": args.threshold,
        "factor": factor,
        "fine_grid": {"width": fw, "height": fh, "dx_deg": fdx, "dy_deg": fdy},
        "coarse_grid": {"width": cw, "height": ch},
        "sieve_km2": sieve_km2,
        "fill_km2": fill_km2,
        "sieve_cells": sieve_cells,
        "fill_cells": fill_cells,
        "forest_only": args.forest_only,
        "burn": burn_stats,
        "water": water_stats,
        "classes": class_stats,
        "forest_pct_fine_of_land": round(fine_forest_pct, 2),
        "forest_pct_assigned_of_land": round(forest_assigned_pct, 2),
        "forest_pct_coverage_ge_0_5_of_land": round(forest_cov05_pct, 2),
        "output_features": len(features),
        "output_vertices": sum(c.get("vertices", 0) for c in class_stats.values()),
        "output_bytes": args.out_json.stat().st_size,
        "wall_s": {
            "burn": round(t_burn, 2),
            "water": round(t_water, 2),
            "aggregate_sieve_fill": round(t_agg, 2),
            "polygonise": round(t_poly, 2),
            "total": round(time.time() - t0, 2),
        },
    }
    if args.stats:
        args.stats.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))

    # Drop memmaps to free disk if desired — keep for debug unless huge
    del fine
    del water_fine
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
