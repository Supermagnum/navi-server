#!/usr/bin/env python3
"""Merge NaviOverview index into a published catalog.json (optional overviews[])."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", required=True, type=Path)
    ap.add_argument("--overview-index", required=True, type=Path)
    ap.add_argument("--overview-mwm-dir", required=True, type=Path)
    ap.add_argument("--version-dir", required=True, type=Path, help="published/mwm/{version}")
    ap.add_argument("--out-catalog", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cat = json.loads(args.catalog.read_text(encoding="utf-8"))
    index = json.loads(args.overview_index.read_text(encoding="utf-8"))
    ver = str(cat.get("version") or args.version_dir.name)
    overviews = []
    checksum_lines = []

    for entry in index.get("regions") or []:
        leaf = entry["region"]
        src = args.overview_mwm_dir / entry["file"]
        if not src.is_file():
            src = args.overview_mwm_dir / f"NaviOverview-{leaf}.mwm"
        if not src.is_file():
            raise SystemExit(f"missing overview mwm for {leaf}: {src}")
        dest_name = f"NaviOverview-{leaf}.mwm"
        dest = args.version_dir / dest_name
        if not args.dry_run:
            args.version_dir.mkdir(parents=True, exist_ok=True)
            if dest.exists() or dest.is_symlink():
                dest.unlink()
            # Prefer hardlink across same filesystem.
            try:
                dest.hardlink_to(src)
            except OSError:
                shutil.copy2(src, dest)
        digest = sha256_file(src)
        bytes_ = src.stat().st_size
        overviews.append(
            {
                "region": leaf,
                "file": dest_name,
                "url": f"{ver}/{dest_name}",
                "bytes": bytes_,
                "sha256": digest,
                "scales": entry.get("scales") or [7, 9],
                "content_id": index.get("content_id"),
            }
        )
        checksum_lines.append(f"{digest}  {dest_name}")

    cat["overviews"] = overviews
    out = args.out_catalog or args.catalog
    if not args.dry_run:
        out.write_text(json.dumps(cat, indent=2) + "\n", encoding="utf-8")
        # Append checksums
        csum = args.version_dir / "checksums.sha256"
        existing = csum.read_text(encoding="utf-8") if csum.is_file() else ""
        # Drop prior NaviOverview lines then append
        kept = [ln for ln in existing.splitlines() if "NaviOverview-" not in ln and ln.strip()]
        kept.extend(checksum_lines)
        csum.write_text("\n".join(kept) + "\n", encoding="utf-8")
        # Attribution
        attr = args.version_dir / "ATTRIBUTION.md"
        block = (
            "\n## NaviOverview landcover and contours\n\n"
            "- OpenStreetMap landcover/water (ODbL).\n"
            "- Contours derived from Mapterhorn (~6″ Terrarium); "
            "step_1000 from z7, step_100 (200 m) from z9.\n"
            "- Natural Earth 10 m land mask (public domain).\n"
        )
        text = attr.read_text(encoding="utf-8") if attr.is_file() else ""
        if "NaviOverview landcover" not in text:
            attr.write_text(text.rstrip() + "\n" + block, encoding="utf-8")
    print(json.dumps({"overviews": len(overviews), "catalog": str(out)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
