#!/usr/bin/env python3
"""Render overview landcover with isoline step_1000 / step_100 overlays (z7 / z9)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection, PatchCollection
from matplotlib.patches import Polygon as MplPolygon
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union
from shapely.validation import make_valid

from render_compare import CLASS_COLOR, LAND, SEA, add_geoms, load_feats, load_land_clip, paint_background


def load_lines(path: Path, bbox, classes: set[str]):
    fc = json.loads(path.read_text(encoding="utf-8"))
    view = box(*bbox)
    out = []
    for feat in fc["features"]:
        cls = feat["properties"].get("class")
        if cls not in classes:
            continue
        g = make_valid(shape(feat["geometry"]))
        if g.is_empty or not g.intersects(view):
            continue
        inter = g.intersection(view)
        if inter.is_empty:
            continue
        out.append((cls, inter))
    return out


def add_lines(ax, feats, colors, widths, alphas):
    for cls, g in feats:
        geoms = list(g.geoms) if g.geom_type.startswith("Multi") else [g]
        segs = []
        for line in geoms:
            if line.geom_type != "LineString" or line.is_empty:
                continue
            segs.append(list(line.coords))
        if not segs:
            continue
        ax.add_collection(
            LineCollection(
                segs,
                colors=colors.get(cls, "#444444"),
                linewidths=widths.get(cls, 0.6),
                alpha=alphas.get(cls, 0.85),
            )
        )


def render_one(path_out, title, overview_feats, water_feats, contour_feats, bbox, land_geom, dpi=140):
    west, south, east, north = bbox
    fig, ax = plt.subplots(figsize=(8, 8), dpi=dpi)
    paint_background(ax, bbox, land_geom)
    add_geoms(ax, overview_feats)
    add_geoms(ax, water_feats, alpha=0.95)
    add_lines(
        ax,
        contour_feats,
        colors={"step_1000": "#3a2a1a", "step_100": "#6a5040"},
        widths={"step_1000": 1.1, "step_100": 0.45},
        alphas={"step_1000": 0.9, "step_100": 0.7},
    )
    ax.set_title(title, fontsize=11)
    ax.set_xlabel("lon")
    ax.set_ylabel("lat")
    fig.tight_layout()
    path_out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path_out)
    plt.close(fig)
    print(f"wrote {path_out}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True)
    ap.add_argument("--overview", required=True, type=Path)
    ap.add_argument("--contours", required=True, type=Path)
    ap.add_argument("--water", type=Path)
    ap.add_argument("--land", type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--label", required=True)
    args = ap.parse_args()
    bbox = tuple(float(x) for x in args.bbox.split(","))
    land_geom = load_land_clip(args.land, bbox)
    water = load_feats(args.water, bbox) if args.water and args.water.is_file() else []
    overview = load_feats(args.overview, bbox)
    # z7: step_1000 only; z9: step_1000 + step_100
    c1000 = load_lines(args.contours, bbox, {"step_1000"})
    c100 = load_lines(args.contours, bbox, {"step_1000", "step_100"})
    render_one(
        args.out_dir / f"{args.label}_z7_contours.png",
        f"{args.label} overview + step_1000 (z7)",
        overview,
        water,
        c1000,
        bbox,
        land_geom,
    )
    render_one(
        args.out_dir / f"{args.label}_z9_contours.png",
        f"{args.label} overview + step_1000/step_100 (z9)",
        overview,
        water,
        c100,
        bbox,
        land_geom,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
