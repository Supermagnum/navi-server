#!/usr/bin/env python3
"""NaviOverview content_id — stable within an OSM snapshot epoch.

Does NOT include weekly Geofabrik extract checksums. Changing extracts within
the same epoch must keep content_id unchanged so the bake hardlinks prior files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

# Production pipeline parameters (Round-4 approved).
PIPELINE_PARAMS = {
    "cell_m": 250,
    "threshold": 0.5,
    "fine_m": 50,
    "tile_deg": 1.0,
    "overlap_cells": 10,
    "sieve_km2": 1.0,
    "fill_km2": 2.0,
    "water_punch": True,
    "clearings": True,
    "contour_step_1000_min_z": 7,
    "contour_step_100_min_z": 9,
    "contour_step_100_metres": 200,
    "clip": "exact_polygon",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_content_id(
    *,
    comaps_pin_sha: str,
    classificator_sha256: str,
    drules_overlay_sha256: str,
    generator_patch_sha256: str,
    mapterhorn_dataset_id: str,
    osm_snapshot_epoch: str,
    pipeline: dict | None = None,
) -> str:
    """Return a short hex content_id covering all rebuild inputs except weekly extracts."""
    payload = {
        "comaps_pin_sha": comaps_pin_sha,
        "classificator_sha256": classificator_sha256,
        "drules_overlay_sha256": drules_overlay_sha256,
        "generator_patch_sha256": generator_patch_sha256,
        "mapterhorn_dataset_id": mapterhorn_dataset_id,
        "osm_snapshot_epoch": osm_snapshot_epoch,
        "pipeline": pipeline or PIPELINE_PARAMS,
    }
    # Canonical JSON so key order is stable.
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return sha256_text(blob)[:32]


def current_osm_epoch(state_path: Path, schedule: str = "monthly") -> str:
    """Read or initialize the OSM snapshot epoch.

    schedule=monthly → YYYY-MM. Manual bumps edit the state file.
    """
    if state_path.is_file():
        data = json.loads(state_path.read_text(encoding="utf-8"))
        epoch = data.get("osm_snapshot_epoch")
        if epoch:
            return str(epoch)
    # Default first-of-month epoch string.
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    if schedule == "monthly":
        epoch = f"{now.year:04d}-{now.month:02d}"
    else:
        epoch = now.strftime("%Y-%m-%d")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"osm_snapshot_epoch": epoch, "schedule": schedule}, indent=2) + "\n",
        encoding="utf-8",
    )
    return epoch


def maybe_bump_epoch(state_path: Path, schedule: str = "monthly", force: bool = False) -> str:
    """Bump epoch on first bake of a new month (or when force=True)."""
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    wanted = f"{now.year:04d}-{now.month:02d}" if schedule == "monthly" else now.strftime("%Y-%m-%d")
    if state_path.is_file() and not force:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        current = data.get("osm_snapshot_epoch")
        if current == wanted:
            return str(current)
        # New month → bump
        if schedule == "monthly" and current and str(current)[:7] != wanted:
            data["osm_snapshot_epoch"] = wanted
            data["bumped_at"] = now.isoformat()
            state_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            return wanted
        return str(current or wanted)
    return current_osm_epoch(state_path, schedule=schedule)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--comaps-pin-sha", required=True)
    ap.add_argument("--classificator", type=Path, required=True)
    ap.add_argument("--drules-overlay", type=Path, required=True)
    ap.add_argument("--generator-patch", type=Path, required=True)
    ap.add_argument("--mapterhorn-dataset-id", default="mapterhorn-terrarium-z12")
    ap.add_argument("--osm-snapshot-epoch", required=True)
    ap.add_argument("--out-json", type=Path)
    args = ap.parse_args()
    cid = compute_content_id(
        comaps_pin_sha=args.comaps_pin_sha,
        classificator_sha256=sha256_file(args.classificator),
        drules_overlay_sha256=sha256_file(args.drules_overlay),
        generator_patch_sha256=sha256_file(args.generator_patch),
        mapterhorn_dataset_id=args.mapterhorn_dataset_id,
        osm_snapshot_epoch=args.osm_snapshot_epoch,
    )
    out = {"content_id": cid, "pipeline": PIPELINE_PARAMS, "osm_snapshot_epoch": args.osm_snapshot_epoch}
    text = json.dumps(out, indent=2) + "\n"
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
