#!/usr/bin/env python3
"""Render overview vs leaf PNGs with water and land/sea background."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PatchCollection
from matplotlib.patches import Polygon as MplPolygon
from shapely.geometry import box, shape
from shapely.ops import unary_union
from shapely.validation import make_valid


CLASS_COLOR = {
    "forest": "#2f6b3c",
    "forest_coniferous": "#2f6b3c",
    "forest_deciduous": "#3f8a4c",
    "forest_mixed": "#367844",
    "scrub": "#8a9a4a",
    "heath": "#a67c52",
    "bare_rock": "#8a8680",
    "wetland": "#4a7a8a",
    "water": "#4a7a9a",
}

SEA = "#c5d6e0"
LAND = "#e8e4d8"


def load_feats(path: Path, bbox, classes: set[str] | None = None):
    fc = json.loads(path.read_text(encoding="utf-8"))
    view = box(*bbox)
    out = []
    for feat in fc["features"]:
        cls = feat["properties"].get("class")
        if classes and cls not in classes and not any(cls.startswith(c) for c in classes):
            continue
        g = make_valid(shape(feat["geometry"]))
        if g.is_empty or not g.intersects(view):
            continue
        inter = g.intersection(view)
        if not inter.is_empty:
            out.append((cls, inter))
    return out


def load_land_clip(path: Path | None, bbox):
    if not path or not path.is_file():
        return None
    fc = json.loads(path.read_text(encoding="utf-8"))
    geoms = []
    view = box(*bbox)
    # NE land may be FeatureCollection or single Feature
    feats = fc["features"] if "features" in fc else [fc]
    for feat in feats:
        g = make_valid(shape(feat["geometry"]))
        if g.is_empty or not g.intersects(view):
            continue
        inter = g.intersection(view)
        if not inter.is_empty:
            geoms.append(inter)
    if not geoms:
        return None
    return make_valid(unary_union(geoms))


def add_geoms(ax, feats, alpha=0.92):
    patches = []
    colors = []
    for cls, g in feats:
        color = CLASS_COLOR.get(cls, CLASS_COLOR.get((cls or "").split("_")[0], "#666666"))
        geoms = list(g.geoms) if g.geom_type == "MultiPolygon" else [g]
        for poly in geoms:
            if poly.geom_type != "Polygon" or poly.is_empty:
                continue
            patches.append(MplPolygon(list(poly.exterior.coords), closed=True))
            colors.append(color)
    if patches:
        ax.add_collection(
            PatchCollection(patches, facecolors=colors, edgecolors="none", linewidths=0, alpha=alpha)
        )


def paint_background(ax, bbox, land_geom):
    west, south, east, north = bbox
    ax.set_facecolor(SEA)
    if land_geom is not None and not land_geom.is_empty:
        patches = []
        geoms = list(land_geom.geoms) if land_geom.geom_type == "MultiPolygon" else [land_geom]
        for poly in geoms:
            if poly.geom_type != "Polygon" or poly.is_empty:
                continue
            patches.append(MplPolygon(list(poly.exterior.coords), closed=True))
        if patches:
            ax.add_collection(
                PatchCollection(patches, facecolors=LAND, edgecolors="none", linewidths=0, alpha=1.0)
            )
    ax.set_xlim(west, east)
    ax.set_ylim(south, north)
    ax.set_aspect("equal")


def render(path_out: Path, title: str, feats, bbox, land_geom, water_feats, dpi=140):
    fig, ax = plt.subplots(figsize=(8, 8), dpi=dpi)
    paint_background(ax, bbox, land_geom)
    add_geoms(ax, feats)
    add_geoms(ax, water_feats, alpha=0.95)
    ax.set_title(title, fontsize=11)
    ax.set_xlabel("lon")
    ax.set_ylabel("lat")
    fig.tight_layout()
    path_out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path_out)
    plt.close(fig)
    print(f"wrote {path_out} feats={len(feats)} water={len(water_feats)}")


def seam(path_out: Path, title: str, left_path, left_title, right_path, right_title, bbox, land_geom, water_path):
    west, south, east, north = bbox
    mid = 0.5 * (west + east)
    water = load_feats(water_path, bbox) if water_path and water_path.is_file() else []
    fig, axes = plt.subplots(1, 2, figsize=(12, 6), dpi=140)
    for ax, path, ttl in ((axes[0], left_path, left_title), (axes[1], right_path, right_title)):
        paint_background(ax, bbox, land_geom)
        add_geoms(ax, load_feats(path, bbox))
        add_geoms(ax, water)
        ax.set_title(ttl)
        ax.axvline(mid, color="black", linewidth=0.8, alpha=0.5)
    fig.suptitle(title)
    fig.tight_layout()
    path_out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path_out)
    plt.close(fig)
    print(f"wrote {path_out}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True, help="west,south,east,north")
    ap.add_argument("--overview", action="append", default=[], help="label=path for overview layers")
    ap.add_argument("--leaf-proxy", type=Path)
    ap.add_argument("--water", type=Path)
    ap.add_argument("--land", type=Path)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--label", default="viewport")
    args = ap.parse_args()
    bbox = tuple(float(x) for x in args.bbox.split(","))
    land_geom = load_land_clip(args.land, bbox)
    water_feats = load_feats(args.water, bbox) if args.water and args.water.is_file() else []

    for item in args.overview:
        if "=" not in item:
            raise SystemExit(f"overview must be label=path, got {item}")
        name, path_s = item.split("=", 1)
        path = Path(path_s)
        if not path.is_file():
            print(f"skip missing {path}")
            continue
        render(
            args.out_dir / f"{args.label}_{name}_z9.png",
            f"Overview {name} — {args.label}",
            load_feats(path, bbox),
            bbox,
            land_geom,
            water_feats,
        )
        if args.leaf_proxy and args.leaf_proxy.is_file():
            seam(
                args.out_dir / f"{args.label}_seam_{name}_vs_z10.png",
                f"z9 {name} vs z10 leaf seam — {args.label}",
                path,
                f"Overview {name} @ z9",
                args.leaf_proxy,
                "Leaf landcover @ z10",
                bbox,
                land_geom,
                args.water,
            )

    if args.leaf_proxy and args.leaf_proxy.is_file():
        render(
            args.out_dir / f"{args.label}_leaf_proxy_z10.png",
            f"Leaf-proxy landcover (z10 ref) — {args.label}",
            load_feats(args.leaf_proxy, bbox),
            bbox,
            land_geom,
            water_feats,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
