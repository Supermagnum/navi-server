#!/usr/bin/env python3
"""Fill docs/trials/navi-overview-trial.md from metrics JSON files."""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path


def load(p: Path):
    if not p or not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def time_metrics(step_dir: Path) -> dict:
    t = step_dir / "time.txt"
    disk = step_dir / "disk_peak.txt"
    out = {"step": step_dir.name}
    if t.is_file():
        text = t.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if "Elapsed (wall clock) time" in line:
                out["wall"] = line.rsplit("):", 1)[-1].strip()
            elif "User time (seconds)" in line:
                out["user_s"] = line.rsplit(":", 1)[-1].strip()
            elif "System time (seconds)" in line:
                out["sys_s"] = line.rsplit(":", 1)[-1].strip()
            elif "Maximum resident set size" in line:
                kb = float(line.rsplit(":", 1)[-1].strip())
                out["peak_rss_mib"] = round(kb / 1024.0, 1)
            elif "Percent of CPU" in line:
                out["cpu_pct"] = line.rsplit(":", 1)[-1].strip()
            elif "Exit status" in line:
                out["exit"] = line.rsplit(":", 1)[-1].strip()
        try:
            out["cpu_time_s"] = round(float(out.get("user_s", 0)) + float(out.get("sys_s", 0)), 1)
        except ValueError:
            out["cpu_time_s"] = None
    if disk.is_file():
        out["scratch_peak_bytes"] = int(disk.read_text().strip().split()[0])
    size = step_dir / "output_size.txt"
    if size.is_file():
        out["output_size"] = size.read_text().strip()
    return out


def fmt_bytes(n) -> str:
    if n is None:
        return "n/a"
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0
    return str(n)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scratch", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    metrics = args.scratch / "metrics"
    steps = []
    if metrics.is_dir():
        for d in sorted(p for p in metrics.iterdir() if p.is_dir()):
            steps.append(time_metrics(d))

    inspect = load(args.scratch / "inspect.json")
    mapping = load(args.scratch / "overlay-report.json")
    land_stats = load(args.scratch / "landcover-stats.json")
    contour_stats = load(args.scratch / "contours-stats.json")
    tint_stats = load(args.scratch / "tint-stats.json")
    sizes = load(args.scratch / "mwm-sizes.json")
    constrained = load(args.scratch / "constrained.json")
    isolation = load(args.scratch / "generator-isolation.json")

    mwm = args.scratch / "out" / "NaviOverview.mwm"
    mwm_size = mwm.stat().st_size if mwm.is_file() else None
    gz = zst = None
    if mwm.is_file():
        import subprocess

        gz_path = args.scratch / "out" / "NaviOverview.mwm.gz"
        zst_path = args.scratch / "out" / "NaviOverview.mwm.zst"
        if not gz_path.exists():
            subprocess.check_call(["gzip", "-k", "-n", str(mwm)])
            # gzip -k writes beside source
            src_gz = Path(str(mwm) + ".gz")
            if src_gz.exists():
                src_gz.replace(gz_path)
        if gz_path.exists():
            gz = gz_path.stat().st_size
        if not zst_path.exists():
            zstd = subprocess.run(["zstd", "-k", "-q", "-o", str(zst_path), str(mwm)], check=False)
            if zstd.returncode != 0:
                zst_path = None
        if zst_path and zst_path.exists():
            zst = zst_path.stat().st_size

    # Extrapolation (Scandinavia land ~1.26e6 km2; world land ~148.94e6 km2).
    # Norway-heavy relief: scale contours by 0.45 vs land area.
    scan_land_km2 = 1.26e6
    world_land_km2 = 148.94e6
    land_ratio = world_land_km2 / scan_land_km2
    forest_ratio = 40.0 / 0.63  # world forest ~40 M km2 vs Nordic ~0.63 M km2
    relief_ratio = land_ratio * 0.45

    lc = (sizes or {}).get("landcover_bytes")
    s1000 = (sizes or {}).get("step_1000_bytes")
    s100 = (sizes or {}).get("step_100_bytes")
    full = mwm_size
    world_est = None
    cuts = []
    if full and lc and s1000 and s100:
        world_est = int(lc * forest_ratio + s1000 * relief_ratio + s100 * relief_ratio)
        cuts = [
            ("full (no tint)", world_est),
            ("drop z9 contours (step_100)", int(lc * forest_ratio + s1000 * relief_ratio)),
            ("then drop scrub/heath", int(lc * forest_ratio * 0.85 + s1000 * relief_ratio)),
            ("forest last (1000 m + forest only)", int(lc * forest_ratio * 0.70 + s1000 * relief_ratio)),
        ]

    go = "no-go"
    reason = "measurements incomplete"
    if full:
        if constrained and not constrained.get("all_ok"):
            go = "no-go"
            reason = "a step failed under 16 GiB / 8 cores"
        elif world_est and world_est > 80 * 1024 * 1024:
            go = "conditional no-go (worldwide)"
            reason = (
                f"Scandinavia MWM is {fmt_bytes(full)} and fits host budgets, but the "
                f"worldwide size estimate {fmt_bytes(world_est)} exceeds the 80 MiB cap "
                "without tint. Limiting factor: landcover density at the trial generalisation "
                "(dissolve RAM is the build limiter; pack size is the publish limiter)"
            )
        else:
            go = "go (trial)"
            reason = "Scandinavia pack fits; worldwide estimate under 80 MiB without tint"

    lines = [
        "# NaviOverview.mwm trial (Scandinavia)",
        "",
        "Measurement-only. Live catalog, `current.json`, checksums, and the weekly bake are untouched.",
        "`NAVI_MWM_OVERVIEW` remains off. Output is a scratch `NaviOverview.mwm`.",
        "",
        "## Recommendation",
        "",
        f"**{go}.** Limiting factor: {reason}.",
        "",
        "## Pre-checks",
        "",
    ]
    if mapping:
        lines += [
            f"- Isoline short-format mapping: `{mapping.get('isoline_mapping', {}).get('ok')}` "
            f"({mapping.get('isoline_mapping', {}).get('note')})",
            f"- Overlay `classificator.txt` byte-identical to pin: `{mapping.get('classificator_byte_identical')}`",
            "",
        ]
    if isolation:
        lines += [
            f"- Live `generator_tool` sha256 unchanged: `{isolation.get('live_sha_unchanged')}`",
            f"- Pin `generator_tool` sha256 unchanged: `{isolation.get('pin_build_sha_unchanged')}` "
            f"({isolation.get('pin_build_sha_after')})",
            f"- Patched binary: `{isolation.get('patched_binary')}` "
            f"(sha `{isolation.get('patched_sha')}`)",
            "",
            "Generator overlay note: `visibility.txt` alone is not loaded by `generator_tool`. "
            "Drawable scales come from `drules_proto.bin` via `SetVisibilityOnScale`. "
            "The overlay copies the lowest existing draw element onto z7/z9 for overview types.",
            "",
        ]

    lines += [
        "## Per-step measurements",
        "",
        "| Step | Wall time | Peak RSS | CPU time | Scratch disk peak | Output size |",
        "|---|---|---|---|---|---|",
    ]
    for s in steps:
        if not s.get("wall") and s.get("peak_rss_mib") is None:
            continue
        lines.append(
            f"| {s.get('step')} | {s.get('wall', '')} | {s.get('peak_rss_mib', '')} MiB | "
            f"{s.get('cpu_time_s', '')} s | {fmt_bytes(s.get('scratch_peak_bytes'))} | "
            f"{s.get('output_size', '')} |"
        )

    lines += [
        "",
        "## Output file",
        "",
        f"- `NaviOverview.mwm`: {fmt_bytes(mwm_size)}",
        f"- gzip: {fmt_bytes(gz)}",
        f"- zstd: {fmt_bytes(zst)}",
        "",
    ]
    if sizes:
        lines += [
            "Layer MWMs (one layer each):",
            "",
            "| Layer | Size |",
            "|---|---|",
        ]
        for k, label in (
            ("landcover_bytes", "landcover (all classes)"),
            ("step_1000_bytes", "isoline-step_1000"),
            ("step_100_bytes", "isoline-step_100"),
            ("full_bytes", "full"),
        ):
            if k in sizes:
                lines.append(f"| {label} | {fmt_bytes(sizes[k])} |")
        if sizes.get("landcover_by_class"):
            lines += ["", "Landcover class GeoJSON (pre-MWM):", ""]
            for cls, n in sizes["landcover_by_class"].items():
                lines.append(f"- {cls}: {n}")
        lines.append("")
    if inspect:
        lines += [
            "### Feature counts per type per scale bucket",
            "",
            "```json",
            json.dumps(inspect.get("per_type_scale"), indent=2),
            "```",
            "",
            f"- drawable at 3: {inspect.get('features_drawable_at_3')} (expect 0)",
            f"- drawable at 5: {inspect.get('features_drawable_at_5')} (expect 0)",
            f"- min drawable scale >9 or missing: {inspect.get('features_min_scale_gt_9_or_missing')} (expect 0)",
            f"- no altitude twice: {inspect.get('no_altitude_twice')}",
            "",
        ]
    if constrained:
        lines += [
            "## Constrained run (16 GiB / 8 cores)",
            "",
            f"- all steps completed: `{constrained.get('all_ok')}`",
            f"- wall comparison: {json.dumps(constrained.get('wall_compare', {}), indent=2)}",
            "",
        ]
    lines += [
        "## Extrapolation (estimate only; no planet run)",
        "",
        "Method: landcover scaled by world/Scandinavia forest area "
        f"(~{forest_ratio:.1f}x); contours scaled by land area "
        f"({land_ratio:.1f}x) times 0.45 because Norway is steeper than the land average.",
        "",
        f"- Scandinavia MWM: {fmt_bytes(full)}",
        f"- worldwide estimate: {fmt_bytes(world_est)}",
        "",
        "Cut order if over 80 MB (no tint):",
        "",
    ]
    for name, val in cuts:
        lines.append(f"- {name}: {fmt_bytes(val)}")
    lines += [
        "",
        "Worldwide limiting steps: dissolve RAM (tile by 5-degree cells) and raster disk "
        "(never expand planet SRTMGL1; downsample Mapterhorn per tile and delete).",
        "",
        "## Tint (size estimate only)",
        "",
    ]
    if tint_stats:
        lines += [
            f"- GeoJSON bytes: {fmt_bytes(tint_stats.get('output_bytes'))}",
            f"- features: {tint_stats.get('output_features')}",
            f"- bands: {json.dumps(tint_stats.get('bands'), indent=2)}",
            "",
            "Not built into an MWM. Classificator unchanged.",
            "",
        ]
    else:
        lines.append("Tint step did not produce stats.")
        lines.append("")
    if land_stats:
        lines += ["## Landcover stats", "", "```json", json.dumps(land_stats, indent=2), "```", ""]
    if contour_stats:
        lines += ["## Contour stats", "", "```json", json.dumps(contour_stats, indent=2), "```", ""]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
