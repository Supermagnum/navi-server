#!/usr/bin/env python3
"""Downsample Mapterhorn to ~6 arc-seconds, trace 200 m / 1000 m isolines, drop raster."""

from __future__ import annotations

import argparse
import json
import math
import sys
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

TILE_Z = 9
TILE_TMPL = "https://tiles.mapterhorn.com/{z}/{x}/{y}.webp"
UA = "navi-server-mwm-overview-trial/1.0 (+https://github.com/Supermagnum/navi-server)"
ARCSEC = 6.0
NODATA = -32768.0


def latlon_to_pixel(lat: float, lon: float, z: int) -> tuple[float, float]:
    n = 2**z
    x = (lon + 180.0) / 360.0 * n
    lat_r = math.radians(max(min(lat, 85.05112878), -85.05112878))
    y = (1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n
    return x, y


def terrarium_elev(r: int, g: int, b: int) -> float:
    return (r * 256.0 + g + b / 256.0) - 32768.0


def tile_path(cache: Path, z: int, x: int, y: int) -> Path:
    return cache / str(z) / str(x) / f"{y}.webp"


def load_tile(prod_cache: Path, trial_cache: Path, z: int, x: int, y: int) -> np.ndarray | None:
    """Return float32 elevation array (H, W) or None if missing/ocean."""
    for cache in (trial_cache, prod_cache):
        p = tile_path(cache, z, x, y)
        if p.is_file():
            try:
                im = Image.open(p).convert("RGB")
            except OSError:
                continue
            arr = np.asarray(im, dtype=np.uint8)
            r = arr[:, :, 0].astype(np.float32)
            g = arr[:, :, 1].astype(np.float32)
            b = arr[:, :, 2].astype(np.float32)
            return (r * 256.0 + g + b / 256.0) - 32768.0
    url = TILE_TMPL.format(z=z, x=x, y=y)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
    except Exception as exc:  # noqa: BLE001
        print(f"tile miss {z}/{x}/{y}: {exc}", flush=True)
        return None
    dest = tile_path(trial_cache, z, x, y)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    im = Image.open(dest).convert("RGB")
    arr = np.asarray(im, dtype=np.uint8)
    r = arr[:, :, 0].astype(np.float32)
    g = arr[:, :, 1].astype(np.float32)
    b = arr[:, :, 2].astype(np.float32)
    return (r * 256.0 + g + b / 256.0) - 32768.0


def sample_grid(
    west: float,
    south: float,
    east: float,
    north: float,
    prod_cache: Path,
    trial_cache: Path,
    zoom: int = TILE_Z,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    step = ARCSEC / 3600.0
    lons = np.arange(west, east + step * 0.5, step, dtype=np.float64)
    lats = np.arange(south, north + step * 0.5, step, dtype=np.float64)
    ny, nx = len(lats), len(lons)
    print(f"grid {nx} x {ny} ({nx * ny / 1e6:.2f} M cells) step={ARCSEC}\" zoom={zoom}", flush=True)
    grid = np.full((ny, nx), NODATA, dtype=np.float32)

    px0, py_north = latlon_to_pixel(north, west, zoom)
    px1, py_south = latlon_to_pixel(south, east, zoom)
    tx0, tx1 = int(math.floor(min(px0, px1))), int(math.floor(max(px0, px1)))
    ty0, ty1 = int(math.floor(min(py_north, py_south))), int(math.floor(max(py_north, py_south)))
    n_tiles = (tx1 - tx0 + 1) * (ty1 - ty0 + 1)
    print(f"tiles z{zoom} x={tx0}..{tx1} y={ty0}..{ty1} n={n_tiles}", flush=True)

    lon_rad = np.radians(lats.clip(-85.05112878, 85.05112878))
    n = 2**zoom
    py_all = (1.0 - np.arcsinh(np.tan(lon_rad)) / math.pi) / 2.0 * n
    px_all = (lons + 180.0) / 360.0 * n

    done = 0
    for ty in range(ty0, ty1 + 1):
        lat_idx = np.where((py_all >= ty) & (py_all < ty + 1))[0]
        if lat_idx.size == 0:
            continue
        for tx in range(tx0, tx1 + 1):
            lon_idx = np.where((px_all >= tx) & (px_all < tx + 1))[0]
            if lon_idx.size == 0:
                continue
            tile = load_tile(prod_cache, trial_cache, zoom, tx, ty)
            done += 1
            if done % 50 == 0:
                print(f"  sampled {done}/{n_tiles} tiles", flush=True)
            if tile is None:
                continue
            h, w = tile.shape
            # Sub-grid of this tile.
            sub_py = py_all[lat_idx]
            sub_px = px_all[lon_idx]
            iy = np.clip(((sub_py - ty) * h).astype(np.int32), 0, h - 1)
            ix = np.clip(((sub_px - tx) * w).astype(np.int32), 0, w - 1)
            # Broadcast: rows = lat_idx, cols = lon_idx
            grid[np.ix_(lat_idx, lon_idx)] = tile[iy[:, None], ix[None, :]]
    return lons, lats, grid


def marching_squares_level(
    lons: np.ndarray, lats: np.ndarray, z: np.ndarray, level: float
) -> list[list[tuple[float, float]]]:
    """Trace isoline segments and join into polylines."""
    ny, nx = z.shape
    segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    z0 = z[:-1, :-1]
    z1 = z[:-1, 1:]
    z2 = z[1:, 1:]
    z3 = z[1:, :-1]
    ok = (z0 != NODATA) & (z1 != NODATA) & (z2 != NODATA) & (z3 != NODATA)
    straddles = ok & (np.minimum(np.minimum(z0, z1), np.minimum(z2, z3)) < level) & (
        np.maximum(np.maximum(z0, z1), np.maximum(z2, z3)) >= level
    )
    cells = np.argwhere(straddles)
    if cells.size == 0:
        return []

    def interp(p1, v1, p2, v2):
        if v2 == v1:
            t = 0.5
        else:
            t = (level - v1) / (v2 - v1)
        t = min(max(t, 0.0), 1.0)
        return (p1[0] + t * (p2[0] - p1[0]), p1[1] + t * (p2[1] - p1[1]))

    edges = {0: (0, 1), 1: (1, 2), 2: (2, 3), 3: (3, 0)}
    cases = {
        1: (3, 0),
        2: (0, 1),
        3: (3, 1),
        4: (1, 2),
        5: ((3, 0), (1, 2)),
        6: (0, 2),
        7: (3, 2),
        8: (2, 3),
        9: (0, 2),
        10: ((0, 1), (2, 3)),
        11: (1, 2),
        12: (1, 3),
        13: (0, 1),
        14: (3, 0),
    }
    for iy, ix in cells:
        iy = int(iy)
        ix = int(ix)
        lat0, lat1 = float(lats[iy]), float(lats[iy + 1])
        lon0, lon1 = float(lons[ix]), float(lons[ix + 1])
        v = (
            float(z[iy, ix]),
            float(z[iy, ix + 1]),
            float(z[iy + 1, ix + 1]),
            float(z[iy + 1, ix]),
        )
        pts = ((lon0, lat0), (lon1, lat0), (lon1, lat1), (lon0, lat1))
        mask = 0
        for i, val in enumerate(v):
            if val >= level:
                mask |= 1 << i
        spec = cases.get(mask)
        if spec is None:
            continue

        def edge_pt(e: int, v=v, pts=pts):
            a, b = edges[e]
            return interp(pts[a], v[a], pts[b], v[b])

        if isinstance(spec[0], tuple):
            for a, b in spec:
                segs.append((edge_pt(a), edge_pt(b)))
        else:
            a, b = spec
            segs.append((edge_pt(a), edge_pt(b)))

    return join_segments(segs)


def join_segments(
    segs: list[tuple[tuple[float, float], tuple[float, float]]],
    ndigits: int = 6,
) -> list[list[tuple[float, float]]]:
    from collections import defaultdict

    def key(p):
        return (round(p[0], ndigits), round(p[1], ndigits))

    adj: dict[tuple[float, float], list[tuple[float, float]]] = defaultdict(list)
    for a, b in segs:
        if key(a) == key(b):
            continue
        adj[key(a)].append(b)
        adj[key(b)].append(a)

    used: set[tuple[tuple[float, float], tuple[float, float]]] = set()
    lines: list[list[tuple[float, float]]] = []

    def edge_id(p, q):
        kp, kq = key(p), key(q)
        return (kp, kq) if kp <= kq else (kq, kp)

    for start in list(adj.keys()):
        for nb in adj[start]:
            eid = edge_id(start, nb)
            if eid in used:
                continue
            line = [start]
            prev = start
            cur = nb
            used.add(eid)
            line.append(cur)
            while True:
                nxts = [p for p in adj[key(cur)] if edge_id(cur, p) not in used]
                if not nxts:
                    break
                nxt = nxts[0]
                used.add(edge_id(cur, nxt))
                line.append(nxt)
                prev, cur = cur, nxt
            # extend backwards
            while True:
                nxts = [p for p in adj[key(line[0])] if edge_id(line[0], p) not in used]
                if not nxts:
                    break
                nxt = nxts[0]
                used.add(edge_id(line[0], nxt))
                line.insert(0, nxt)
            if len(line) >= 2:
                lines.append([(float(p[0]), float(p[1])) for p in line])
    return lines


def isoline_class(alt: int) -> str | None:
    if alt == 0:
        return None
    if alt % 1000 == 0:
        return "step_1000"
    if alt % 200 == 0:
        return "step_100"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True, help="west,south,east,north")
    ap.add_argument("--prod-cache", required=True, type=Path)
    ap.add_argument("--trial-cache", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--stats", type=Path)
    ap.add_argument("--min-alt", type=int, default=200)
    ap.add_argument("--max-alt", type=int, default=2500)
    ap.add_argument("--zoom", type=int, default=TILE_Z)
    args = ap.parse_args()
    west, south, east, north = (float(x) for x in args.bbox.split(","))
    args.trial_cache.mkdir(parents=True, exist_ok=True)

    lons, lats, grid = sample_grid(
        west, south, east, north, args.prod_cache, args.trial_cache, zoom=args.zoom
    )
    finite = grid[grid != NODATA]
    stats = {
        "bbox": [west, south, east, north],
        "nx": int(grid.shape[1]),
        "ny": int(grid.shape[0]),
        "raster_bytes": int(grid.nbytes),
        "valid_cells": int(finite.size),
        "elev_min": float(finite.min()) if finite.size else None,
        "elev_max": float(finite.max()) if finite.size else None,
        "levels": {},
    }
    features = []
    alts = []
    for alt in range(args.min_alt, args.max_alt + 1, 200):
        cls = isoline_class(alt)
        if cls is None:
            continue
        alts.append(alt)
        print(f"trace {alt} m -> {cls}", flush=True)
        lines = marching_squares_level(lons, lats, grid, float(alt))
        n = 0
        for line in lines:
            if len(line) < 2:
                continue
            features.append(
                {
                    "type": "Feature",
                    "properties": {"class": cls, "ele": alt},
                    "geometry": {"type": "LineString", "coordinates": line},
                }
            )
            n += 1
        stats["levels"][str(alt)] = {"class": cls, "lines": n}
        print(f"  {n} lines", flush=True)

    # Delete raster (keep only vectors + tile cache).
    del grid
    stats["altitudes"] = alts
    stats["duplicate_altitudes"] = len(alts) != len(set(alts))
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
    stats["output_features"] = len(features)
    stats["output_bytes"] = args.out_json.stat().st_size
    if args.stats:
        args.stats.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: stats[k] for k in stats if k != "levels"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
