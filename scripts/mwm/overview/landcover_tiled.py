#!/usr/bin/env python3
"""Round-4 tiled coverage-fraction landcover.

Never allocates a Scandinavia-wide fine grid. One PBF pass burns into per-tile
fine uint8 arrays (disk-backed LRU). Clearings and water punch landcover at fine
res. Aggregate writes only each tile's CORE into a global coarse mosaic, then
sieve/fill/polygonise (coarse fits comfortably in 16 GiB).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import OrderedDict, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import osmium
import shapely.wkb as wkblib
from rasterio import features as rio_features
from rasterio.transform import from_origin
from shapely.geometry import box, mapping, shape
from shapely.validation import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo_util import (  # noqa: E402
    M_PER_DEG_LAT,
    classify_clearing,
    classify_landcover,
    classify_water,
    filter_small_polygons,
    iter_polygons,
    load_geojson_union,
    simplify_m,
)
from landcover_raster import (  # noqa: E402
    ASSIGN_ORDER,
    CLASS_CODES,
    CODE_TO_CLASS,
    aggregate_any,
    aggregate_coverage,
    assign_from_coverage,
    bbox_to_grid,
    fill_holes_not_water,
    polygonise,
    sieve_per_class,
)

WKB = osmium.geom.WKBFactory()


def tile_keys(west, south, east, north, step_deg: float):
    xs = range(int(math.floor(west / step_deg)), int(math.ceil(east / step_deg)))
    ys = range(int(math.floor(south / step_deg)), int(math.ceil(north / step_deg)))
    return [(x, y) for y in ys for x in xs]


def core_bounds(tx, ty, step_deg, west, south, east, north):
    return (
        max(west, tx * step_deg),
        max(south, ty * step_deg),
        min(east, (tx + 1) * step_deg),
        min(north, (ty + 1) * step_deg),
    )


class GridSpec:
    """Global fine/coarse grid aligned to Round-3 sizing."""

    def __init__(self, west, south, east, north, fine_m, cell_m, align_factor: int):
        if abs(cell_m / fine_m - round(cell_m / fine_m)) > 1e-6:
            raise SystemExit(f"cell-m {cell_m} must be integer multiple of fine-m {fine_m}")
        self.west, self.south, self.east, self.north = west, south, east, north
        self.fine_m = fine_m
        self.cell_m = cell_m
        self.factor = int(round(cell_m / fine_m))
        self.align = max(align_factor, self.factor)
        self.lat0 = 0.5 * (south + north)
        fw, fh, _, fdx, fdy = bbox_to_grid(west, south, east, north, fine_m, self.lat0)
        self.fw = (fw // self.align) * self.align
        self.fh = (fh // self.align) * self.align
        self.fdx = fdx
        self.fdy = fdy
        self.cw = self.fw // self.factor
        self.ch = self.fh // self.factor
        self.fine_transform = from_origin(west, north, fdx, fdy)
        self.coarse_transform = from_origin(west, north, fdx * self.factor, fdy * self.factor)

    def lonlat_to_fine(self, lon, lat) -> tuple[int, int]:
        col = int(math.floor((lon - self.west) / self.fdx))
        row = int(math.floor((self.north - lat) / self.fdy))
        return col, row

    def tile_window(self, tx, ty, step_deg, overlap_fine: int):
        cw, cs, ce, cn = core_bounds(tx, ty, step_deg, self.west, self.south, self.east, self.north)
        if ce <= cw or cn <= cs:
            return None
        c0, r_cn = self.lonlat_to_fine(cw, cn)  # NW of core
        c1, r_cs = self.lonlat_to_fine(ce, cs)  # SE of core (exclusive-ish)
        # core fine range (exclusive end)
        core_col0 = max(0, c0)
        core_row0 = max(0, r_cn)
        core_col1 = min(self.fw, max(c0, c1))
        core_row1 = min(self.fh, max(r_cn, r_cs))
        if core_col1 <= core_col0 or core_row1 <= core_row0:
            return None
        ext_col0 = max(0, core_col0 - overlap_fine)
        ext_row0 = max(0, core_row0 - overlap_fine)
        ext_col1 = min(self.fw, core_col1 + overlap_fine)
        ext_row1 = min(self.fh, core_row1 + overlap_fine)
        # snap extents so height/width divisible by factor for aggregate_coverage
        # pad end up to factor multiple within global bounds
        w = ext_col1 - ext_col0
        h = ext_row1 - ext_row0
        pad_w = (self.factor - (w % self.factor)) % self.factor
        pad_h = (self.factor - (h % self.factor)) % self.factor
        ext_col1 = min(self.fw, ext_col1 + pad_w)
        ext_row1 = min(self.fh, ext_row1 + pad_h)
        # if still not divisible (hit global edge), trim
        ext_col1 = ext_col0 + ((ext_col1 - ext_col0) // self.factor) * self.factor
        ext_row1 = ext_row0 + ((ext_row1 - ext_row0) // self.factor) * self.factor
        if ext_col1 <= ext_col0 or ext_row1 <= ext_row0:
            return None
        # also snap core ends inside ext and to factor for clean core extract
        core_col0_s = max(ext_col0, core_col0 - ((core_col0 - ext_col0) % self.factor))
        core_row0_s = max(ext_row0, core_row0 - ((core_row0 - ext_row0) % self.factor))
        core_col1_s = min(ext_col1, ext_col0 + ((core_col1 - ext_col0) // self.factor) * self.factor)
        core_row1_s = min(ext_row1, ext_row0 + ((core_row1 - ext_row0) // self.factor) * self.factor)
        origin_lon = self.west + ext_col0 * self.fdx
        origin_lat = self.north - ext_row0 * self.fdy
        return {
            "key": (tx, ty),
            "ext": (ext_col0, ext_row0, ext_col1, ext_row1),
            "core": (core_col0_s, core_row0_s, core_col1_s, core_row1_s),
            "shape": (ext_row1 - ext_row0, ext_col1 - ext_col0),
            "origin_lon": origin_lon,
            "origin_lat": origin_lat,
            "transform": from_origin(origin_lon, origin_lat, self.fdx, self.fdy),
            "core_bounds_deg": (cw, cs, ce, cn),
        }


class TileLRU:
    def __init__(self, root: Path, max_open: int = 6):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_open = max_open
        self.cache: OrderedDict[tuple, dict] = OrderedDict()
        self.meta: dict[tuple, dict] = {}

    def _paths(self, key):
        tx, ty = key
        base = self.root / f"t{tx}_{ty}"
        return base.with_name(base.name + "_lc.npy"), base.with_name(base.name + "_water.npy"), base.with_name(
            base.name + "_clear.npy"
        ), base.with_name(base.name + "_meta.json")

    def get(self, win: dict):
        key = win["key"]
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        while len(self.cache) >= self.max_open:
            old_k, old_v = self.cache.popitem(last=False)
            self._flush(old_k, old_v)
        lp, wp, cp, mp = self._paths(key)
        h, w = win["shape"]
        if lp.is_file():
            entry = {
                "lc": np.load(lp),
                "water": np.load(wp),
                "clear": np.load(cp),
                "transform": win["transform"],
                "win": win,
                "dirty": False,
            }
        else:
            entry = {
                "lc": np.zeros((h, w), dtype=np.uint8),
                "water": np.zeros((h, w), dtype=np.uint8),
                "clear": np.zeros((h, w), dtype=np.uint8),
                "transform": win["transform"],
                "win": win,
                "dirty": True,
            }
            self.meta[key] = {
                "ext": list(win["ext"]),
                "core": list(win["core"]),
                "shape": list(win["shape"]),
                "origin_lon": win["origin_lon"],
                "origin_lat": win["origin_lat"],
                "core_bounds_deg": list(win["core_bounds_deg"]),
            }
            mp.write_text(json.dumps(self.meta[key]) + "\n")
        if key not in self.meta and mp.is_file():
            self.meta[key] = json.loads(mp.read_text())
        self.cache[key] = entry
        return entry

    def _flush(self, key, entry):
        if not entry.get("dirty"):
            return
        lp, wp, cp, mp = self._paths(key)
        np.save(lp, entry["lc"])
        np.save(wp, entry["water"])
        np.save(cp, entry["clear"])
        entry["dirty"] = False

    def flush_all(self):
        for k, v in list(self.cache.items()):
            self._flush(k, v)


def burn_chip(grid, transform, geom, code: int, mode: str) -> bool:
    minx, miny, maxx, maxy = geom.bounds
    a11, a22, c, f = transform.a, transform.e, transform.c, transform.f
    h, w = grid.shape
    col0 = max(0, int(math.floor((minx - c) / a11)) - 1)
    col1 = min(w, int(math.ceil((maxx - c) / a11)) + 1)
    row0 = max(0, int(math.floor((f - maxy) / (-a22))) - 1)
    row1 = min(h, int(math.ceil((f - miny) / (-a22))) + 1)
    if col1 <= col0 or row1 <= row0:
        return False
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
    if mode in ("water", "clear"):
        window[chip > 0] = 1
    else:
        empty = window == 0
        write = (chip > 0) & empty
        window[write] = chip[write]
    return True


class TiledBurnHandler(osmium.SimpleHandler):
    def __init__(
        self,
        tiles: TileLRU,
        windows: dict,
        mode: str,
        view,
        skipped_path: Path | None,
        step_deg: float = 1.0,
    ):
        super().__init__()
        self.tiles = tiles
        self.windows = windows  # (tx,ty) -> win
        self.mode = mode
        self.view = view
        self.step_deg = step_deg
        self.kept = 0
        self.skipped_geom = 0
        self.skipped_empty = 0
        self.skipped_outside = 0
        self.by_class: dict[str, int] = defaultdict(int)
        self.seen: set[str] = set()
        self._skip_f = None
        if skipped_path and mode in ("landcover", "water"):
            skipped_path.parent.mkdir(parents=True, exist_ok=True)
            self._skip_f = open(skipped_path, "a", encoding="utf-8")

    def close(self):
        if self._skip_f:
            self._skip_f.close()

    def _intersecting(self, minx, miny, maxx, maxy):
        pad = 0.15
        step = self.step_deg
        x0 = int(math.floor((minx - pad) / step))
        x1 = int(math.floor((maxx + pad) / step))
        y0 = int(math.floor((miny - pad) / step))
        y1 = int(math.floor((maxy + pad) / step))
        out = []
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                win = self.windows.get((tx, ty))
                if win is not None:
                    out.append(win)
        return out

    def area(self, a: osmium.osm.Area) -> None:
        tags = {t.k: t.v for t in a.tags}
        code = 1
        cls_name = self.mode
        if self.mode == "landcover":
            cls = classify_landcover(tags)
            if cls is None:
                return
            code = CLASS_CODES.get(cls)
            if code is None:
                return
            cls_name = CODE_TO_CLASS[code]
        elif self.mode == "water":
            if not classify_water(tags):
                return
        elif self.mode == "clear":
            if not classify_clearing(tags):
                return
        else:
            return

        from_way = a.from_way() if callable(getattr(a, "from_way", None)) else bool(getattr(a, "from_way", True))
        key = f"{'w' if from_way else 'r'}/{a.orig_id()}"
        if key in self.seen:
            return
        self.seen.add(key)
        try:
            wkb = WKB.create_multipolygon(a)
        except RuntimeError as exc:
            self.skipped_geom += 1
            if self._skip_f:
                self._skip_f.write(
                    json.dumps({"osm": key, "tags": tags, "mode": self.mode, "error": str(exc)[:120]}) + "\n"
                )
            return
        geom = make_valid(wkblib.loads(wkb, hex=True))
        if geom.is_empty:
            self.skipped_empty += 1
            return
        if not geom.intersects(self.view):
            self.skipped_outside += 1
            return
        minx, miny, maxx, maxy = geom.bounds
        wrote = False
        for win in self._intersecting(minx, miny, maxx, maxy):
            entry = self.tiles.get(win)
            grid = entry[{"landcover": "lc", "water": "water", "clear": "clear"}[self.mode]]
            if burn_chip(grid, entry["transform"], geom, code, self.mode):
                entry["dirty"] = True
                wrote = True
        if wrote:
            self.kept += 1
            self.by_class[cls_name] += 1
            if self.kept % 50000 == 0:
                print(f"    …{self.mode} kept={self.kept} skipped_geom={self.skipped_geom}", flush=True)


def burn_geojson_water(
    tiles: TileLRU, windows: dict, path: Path, min_m2: float, step_deg: float = 1.0
) -> int:
    from geo_util import area_m2

    fc = json.loads(path.read_text(encoding="utf-8"))
    n = 0
    for feat in fc["features"]:
        geom = make_valid(shape(feat["geometry"]))
        if geom.is_empty:
            continue
        if area_m2(geom) < min_m2:
            continue
        minx, miny, maxx, maxy = geom.bounds
        pad = 0.15
        x0 = int(math.floor((minx - pad) / step_deg))
        x1 = int(math.floor((maxx + pad) / step_deg))
        y0 = int(math.floor((miny - pad) / step_deg))
        y1 = int(math.floor((maxy + pad) / step_deg))
        touched = False
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                win = windows.get((tx, ty))
                if win is None:
                    continue
                entry = tiles.get(win)
                if burn_chip(entry["water"], entry["transform"], geom, 1, "water"):
                    entry["dirty"] = True
                    touched = True
        if touched:
            n += 1
        if n and n % 5000 == 0:
            print(f"    …water features={n}", flush=True)
    return n


def _aggregate_one(payload):
    """Worker: punch + aggregate CORE of one tile into coarse blocks + global offsets."""
    key, meta, tile_dir, factor = payload
    tx, ty = key
    tile_dir = Path(tile_dir)
    lc = np.load(tile_dir / f"t{tx}_{ty}_lc.npy").copy()
    water = np.load(tile_dir / f"t{tx}_{ty}_water.npy")
    clear = np.load(tile_dir / f"t{tx}_{ty}_clear.npy")
    lc[clear > 0] = 0
    lc[water > 0] = 0
    ext_col0, ext_row0, ext_col1, ext_row1 = meta["ext"]
    core_col0, core_row0, core_col1, core_row1 = meta["core"]
    # local indices of core inside tile array
    lr0 = core_row0 - ext_row0
    lc0 = core_col0 - ext_col0
    lr1 = core_row1 - ext_row0
    lc1 = core_col1 - ext_col0
    # trim core to factor multiple
    lr1 = lr0 + ((lr1 - lr0) // factor) * factor
    lc1 = lc0 + ((lc1 - lc0) // factor) * factor
    if lr1 <= lr0 or lc1 <= lc0:
        return None
    core_lc = lc[lr0:lr1, lc0:lc1]
    core_w = water[lr0:lr1, lc0:lc1]
    coverages = {code: aggregate_coverage(core_lc, code, factor) for code in CODE_TO_CLASS}
    water_c = aggregate_any(core_w, factor)
    for code in coverages:
        coverages[code][water_c > 0] = 0
    # global coarse offsets
    g_row0 = core_row0 // factor
    g_col0 = core_col0 // factor
    land_cells = int((core_w == 0).sum())
    forest_cells = int(((core_lc == 1) & (core_w == 0)).sum())
    return {
        "g_row0": g_row0,
        "g_col0": g_col0,
        "coverages": {str(k): v for k, v in coverages.items()},
        "water": water_c,
        "fine_land": land_cells,
        "fine_forest": forest_cells,
    }


def mosaic_and_finish(args, grid: GridSpec, windows: dict):
    cov = {code: np.zeros((grid.ch, grid.cw), dtype=np.float32) for code in CODE_TO_CLASS}
    water_g = np.zeros((grid.ch, grid.cw), dtype=np.uint8)
    fine_forest = fine_land = 0

    metas = {}
    for key, win in windows.items():
        mp = args.tile_dir / f"t{key[0]}_{key[1]}_meta.json"
        if mp.is_file():
            metas[key] = json.loads(mp.read_text())
        else:
            metas[key] = {
                "ext": list(win["ext"]),
                "core": list(win["core"]),
                "shape": list(win["shape"]),
            }

    jobs = [(key, metas[key], str(args.tile_dir), grid.factor) for key in metas]
    print(f"aggregate {len(jobs)} tiles workers={args.workers}", flush=True)
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(_aggregate_one, j) for j in jobs]
        done = 0
        for fut in as_completed(futs):
            r = fut.result()
            done += 1
            if r is None:
                continue
            r0, c0 = r["g_row0"], r["g_col0"]
            ch, cw = r["water"].shape
            r1, c1 = min(grid.ch, r0 + ch), min(grid.cw, c0 + cw)
            tr1, tc1 = r1 - r0, c1 - c0
            if r1 <= r0 or c1 <= c0:
                continue
            for code in CODE_TO_CLASS:
                cov[code][r0:r1, c0:c1] = r["coverages"][str(code)][:tr1, :tc1]
            water_g[r0:r1, c0:c1] = r["water"][:tr1, :tc1]
            fine_forest += r["fine_forest"]
            fine_land += r["fine_land"]
            if done % 50 == 0:
                print(f"  mosaic {done}/{len(jobs)}", flush=True)
    print(f"mosaic done {time.time()-t0:.1f}s", flush=True)

    print("land mask…", flush=True)
    land = load_geojson_union(args.land).intersection(
        box(grid.west - 0.5, grid.south - 0.5, grid.east + 0.5, grid.north + 0.5)
    )
    land_c = rio_features.rasterize(
        [(mapping(land), 1)],
        out_shape=(grid.ch, grid.cw),
        transform=grid.coarse_transform,
        fill=0,
        dtype=np.uint8,
        all_touched=False,
    )
    for code in cov:
        cov[code][water_g > 0] = 0
        cov[code][land_c == 0] = 0

    cell_area = grid.cell_m * grid.cell_m
    sieve_km2 = 1.0 if grid.cell_m > 150 else 0.25
    fill_km2 = 2.0 if grid.cell_m > 150 else 1.0
    sieve_cells = max(1, int(sieve_km2 * 1e6 / cell_area))
    fill_cells = max(1, int(fill_km2 * 1e6 / cell_area))

    grid_a = assign_from_coverage(cov, args.threshold)
    grid_a[water_g > 0] = 0
    grid_a[land_c == 0] = 0
    print(f"sieve>={sieve_cells} fill<={fill_cells}", flush=True)
    grid_a = sieve_per_class(grid_a, sieve_cells)
    grid_a = fill_holes_not_water(grid_a, water_g, fill_cells)

    print("polygonise…", flush=True)
    features, class_stats = polygonise(grid_a, grid.coarse_transform, land, None, grid.cell_m)
    land_cells = (land_c > 0) & (water_g == 0)
    forest_assigned = (
        float(100.0 * ((grid_a == 1) & land_cells).sum() / land_cells.sum()) if land_cells.any() else 0.0
    )
    fine_pct = float(100.0 * fine_forest / fine_land) if fine_land else 0.0
    cov_pct = (
        float(100.0 * (cov[1][land_cells] >= 0.5).mean()) if land_cells.any() else 0.0
    )

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
    stats = {
        "cell_m": grid.cell_m,
        "fine_m": grid.fine_m,
        "threshold": args.threshold,
        "factor": grid.factor,
        "tiled": True,
        "tiles": len(metas),
        "clearings": bool(args.clear_pbf),
        "fine_grid": {"width": grid.fw, "height": grid.fh, "dx_deg": grid.fdx, "dy_deg": grid.fdy},
        "coarse_grid": {"width": grid.cw, "height": grid.ch},
        "sieve_km2": sieve_km2,
        "fill_km2": fill_km2,
        "sieve_cells": sieve_cells,
        "fill_cells": fill_cells,
        "classes": class_stats,
        "forest_pct_assigned_of_land": round(forest_assigned, 2),
        "forest_pct_fine_of_land": round(fine_pct, 2),
        "forest_pct_coverage_ge_0_5_of_land": round(cov_pct, 2),
        "output_features": len(features),
        "output_vertices": sum(c["vertices"] for c in class_stats.values()),
        "output_bytes": args.out_json.stat().st_size,
    }
    args.stats.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))
    return stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True)
    ap.add_argument("--cell-m", type=float, default=250.0)
    ap.add_argument("--fine-m", type=float, default=50.0)
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--tile-deg", type=float, default=1.0)
    ap.add_argument("--overlap-cells", type=int, default=10, help="overlap in OUTPUT cells")
    ap.add_argument("--align-factor", type=int, default=10)
    ap.add_argument("--pbf", action="append", type=Path, default=[])
    ap.add_argument("--clear-pbf", action="append", type=Path, default=[])
    ap.add_argument("--water-pbf", action="append", type=Path, default=[])
    ap.add_argument("--water-geojson", type=Path)
    ap.add_argument("--water-min-km2", type=float, default=0.05)
    ap.add_argument("--land", required=True, type=Path)
    ap.add_argument("--tile-dir", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--skipped-log", type=Path)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--lru", type=int, default=6)
    ap.add_argument("--burn-only", action="store_true")
    ap.add_argument("--aggregate-only", action="store_true")
    ap.add_argument(
        "--clear-only",
        action="store_true",
        help="reuse existing tile lc/water; burn clearings onto clear arrays; re-aggregate",
    )
    args = ap.parse_args()

    west, south, east, north = (float(x) for x in args.bbox.split(","))
    grid = GridSpec(west, south, east, north, args.fine_m, args.cell_m, args.align_factor)
    overlap_fine = args.overlap_cells * grid.factor
    keys = tile_keys(west, south, east, north, args.tile_deg)
    windows = {}
    for tx, ty in keys:
        win = grid.tile_window(tx, ty, args.tile_deg, overlap_fine)
        if win is not None:
            windows[(tx, ty)] = win
    print(
        f"tiles={len(windows)} fine={grid.fw}x{grid.fh}@{args.fine_m}m "
        f"coarse={grid.cw}x{grid.ch}@{args.cell_m}m overlap_fine={overlap_fine} "
        f"lru={args.lru} workers={args.workers}",
        flush=True,
    )

    skipped_log = args.skipped_log or (args.tile_dir / "skipped_geom.jsonl")
    view = box(west, south, east, north)

    if args.clear_only:
        if not args.clear_pbf:
            raise SystemExit("--clear-only needs --clear-pbf")
        # Rebuild window metas from existing tile meta files
        tiles = TileLRU(args.tile_dir, max_open=args.lru)
        for key, win in windows.items():
            mp = args.tile_dir / f"t{key[0]}_{key[1]}_meta.json"
            if not mp.is_file():
                continue
            meta = json.loads(mp.read_text())
            win["ext"] = tuple(meta["ext"])
            win["core"] = tuple(meta["core"])
            win["shape"] = tuple(meta["shape"])
            win["origin_lon"] = meta["origin_lon"]
            win["origin_lat"] = meta["origin_lat"]
            win["transform"] = from_origin(meta["origin_lon"], meta["origin_lat"], grid.fdx, grid.fdy)
            # zero clear arrays
            entry = tiles.get(win)
            entry["clear"][:] = 0
            entry["dirty"] = True
        tiles.flush_all()
        t0 = time.time()
        hc = TiledBurnHandler(tiles, windows, "clear", view, None, args.tile_deg)
        for pbf in args.clear_pbf:
            print(f"burn clear {pbf}", flush=True)
            hc.apply_file(str(pbf), locations=True, idx="flex_mem")
            print(f"  clear kept={hc.kept}", flush=True)
        hc.close()
        tiles.flush_all()
        (args.tile_dir / "clear_stats.json").write_text(json.dumps({"clear_kept": hc.kept}, indent=2) + "\n")
        print(f"clear burn wall {time.time()-t0:.1f}s kept={hc.kept}", flush=True)
        mosaic_and_finish(args, grid, windows)
        return 0

    if not args.aggregate_only:
        if skipped_log.exists():
            skipped_log.unlink()
        args.tile_dir.mkdir(parents=True, exist_ok=True)
        # clear old tile arrays if fine_m changed
        for p in args.tile_dir.glob("t*_*.npy"):
            p.unlink()
        for p in args.tile_dir.glob("t*_meta.json"):
            p.unlink()

        tiles = TileLRU(args.tile_dir, max_open=args.lru)
        for win in windows.values():
            tiles.get(win)
        tiles.flush_all()

        t0 = time.time()
        h = TiledBurnHandler(tiles, windows, "landcover", view, skipped_log, args.tile_deg)
        for pbf in args.pbf:
            print(f"burn landcover {pbf}", flush=True)
            before = h.kept
            h.apply_file(str(pbf), locations=True, idx="flex_mem")
            print(f"  +{h.kept - before} kept={h.kept} skipped_geom={h.skipped_geom}", flush=True)
        h.close()
        burn_stats = {
            "collect_kept_unique": h.kept,
            "collect_skipped_geom": h.skipped_geom,
            "collect_skipped_empty": h.skipped_empty,
            "collect_skipped_outside": h.skipped_outside,
            "by_class_inputs": dict(h.by_class),
        }

        if args.clear_pbf:
            hc = TiledBurnHandler(tiles, windows, "clear", view, None, args.tile_deg)
            for pbf in args.clear_pbf:
                print(f"burn clear {pbf}", flush=True)
                hc.apply_file(str(pbf), locations=True, idx="flex_mem")
                print(f"  clear kept={hc.kept}", flush=True)
            hc.close()
            burn_stats["clear_kept"] = hc.kept

        if args.water_geojson and args.water_geojson.is_file():
            print(f"burn water geojson {args.water_geojson}", flush=True)
            n = burn_geojson_water(
                tiles, windows, args.water_geojson, args.water_min_km2 * 1e6, args.tile_deg
            )
            burn_stats["water_features"] = n
        elif args.water_pbf:
            hw = TiledBurnHandler(tiles, windows, "water", view, skipped_log, args.tile_deg)
            for pbf in args.water_pbf:
                print(f"burn water {pbf}", flush=True)
                hw.apply_file(str(pbf), locations=True, idx="flex_mem")
            hw.close()
            burn_stats["water_kept"] = hw.kept
            burn_stats["water_skipped_geom"] = hw.skipped_geom

        tiles.flush_all()
        (args.tile_dir / "burn_stats.json").write_text(json.dumps(burn_stats, indent=2) + "\n")
        (args.tile_dir / "grid_spec.json").write_text(
            json.dumps(
                {
                    "fw": grid.fw,
                    "fh": grid.fh,
                    "cw": grid.cw,
                    "ch": grid.ch,
                    "fdx": grid.fdx,
                    "fdy": grid.fdy,
                    "fine_m": grid.fine_m,
                    "cell_m": grid.cell_m,
                    "factor": grid.factor,
                },
                indent=2,
            )
            + "\n"
        )
        print(f"burn wall {time.time()-t0:.1f}s stats={burn_stats}", flush=True)
        if args.burn_only:
            return 0

    mosaic_and_finish(args, grid, windows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
