#!/usr/bin/env python3
"""Aggregate dump_mwm_overview JSONL: counts per type per scale, duplicate altitudes."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jsonl", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    per_type = Counter()
    per_type_scale = defaultdict(Counter)
    min_scales = Counter()
    altitudes: dict[int, int] = Counter()
    geom = Counter()
    bad_min = 0
    in_3 = in_5 = 0
    n = 0
    with args.jsonl.open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            n += 1
            geom[row["geom"]] += 1
            types = row.get("types") or ["?"]
            primary = types[0]
            per_type[primary] += 1
            ms = row.get("min_drawable_scale", -1)
            min_scales[ms] += 1
            if ms == -1 or ms > 9:
                bad_min += 1
            if row.get("drawable_3"):
                in_3 += 1
            if row.get("drawable_5"):
                in_5 += 1
            for scale, key in ((3, "drawable_3"), (5, "drawable_5"), (7, "drawable_7"), (9, "drawable_9")):
                if row.get(key):
                    per_type_scale[scale][primary] += 1
            if primary.startswith("isoline-") and row.get("name"):
                try:
                    altitudes[int(row["name"])] += 1
                except ValueError:
                    pass

    dup_alts = {str(a): c for a, c in altitudes.items() if c > 1}
    report = {
        "features": n,
        "geom": dict(geom),
        "per_type": dict(per_type),
        "per_type_scale": {str(s): dict(c) for s, c in per_type_scale.items()},
        "min_drawable_scale_hist": {str(k): v for k, v in sorted(min_scales.items())},
        "features_drawable_at_3": in_3,
        "features_drawable_at_5": in_5,
        "features_min_scale_gt_9_or_missing": bad_min,
        "unique_altitudes": len(altitudes),
        "altitudes_emitted_more_than_once": dup_alts,
        "no_altitude_twice": not dup_alts,
        "expected_buckets_3_5_empty": in_3 == 0 and in_5 == 0,
    }
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
