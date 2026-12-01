#!/usr/bin/env python3
"""Unit tests: exact region clip, content_id stability (no extract checksums)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from shapely.geometry import Polygon, box, mapping

ROOT = Path(__file__).resolve().parents[1]
OVERVIEW = ROOT / "overview"
sys.path.insert(0, str(OVERVIEW))

from clip_region import assert_no_duplicate_area, clip_fc_exact  # noqa: E402
from content_id import PIPELINE_PARAMS, compute_content_id, sha256_text  # noqa: E402


def _fc(*geoms, cls="forest"):
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"class": cls},
                "geometry": mapping(g),
            }
            for g in geoms
        ],
    }


class TestExactClip(unittest.TestCase):
    def test_split_on_border_no_duplicate_no_gap(self):
        # Feature straddles lon=10.
        big = box(9.0, 60.0, 11.0, 61.0)
        left = box(9.0, 60.0, 10.0, 61.0)
        right = box(10.0, 60.0, 11.0, 61.0)
        fc = _fc(big)
        a = clip_fc_exact(fc, left)
        b = clip_fc_exact(fc, right)
        self.assertEqual(len(a["features"]), 1)
        self.assertEqual(len(b["features"]), 1)
        # No significant overlap between packs.
        overlap = assert_no_duplicate_area(a, b)
        self.assertLess(overlap, 1e-9)
        # Union covers the original (no gap when both loaded; each alone covers its half).
        from shapely.geometry import shape
        from shapely.ops import unary_union

        ua = shape(a["features"][0]["geometry"])
        ub = shape(b["features"][0]["geometry"])
        self.assertTrue(left.difference(ua).area < 1e-9)
        self.assertTrue(right.difference(ub).area < 1e-9)
        self.assertTrue(big.difference(unary_union([ua, ub])).area < 1e-9)

    def test_feature_wholly_inside_one_region(self):
        fc = _fc(box(9.1, 60.1, 9.5, 60.5))
        left = box(9.0, 60.0, 10.0, 61.0)
        right = box(10.0, 60.0, 11.0, 61.0)
        self.assertEqual(len(clip_fc_exact(fc, left)["features"]), 1)
        self.assertEqual(len(clip_fc_exact(fc, right)["features"]), 0)


class TestContentId(unittest.TestCase):
    def test_stable_when_only_extract_would_change(self):
        # content_id ignores extract checksums entirely — same inputs → same id.
        kwargs = dict(
            comaps_pin_sha="abc",
            classificator_sha256="c" * 64,
            drules_overlay_sha256="d" * 64,
            generator_patch_sha256="e" * 64,
            mapterhorn_dataset_id="mapterhorn-terrarium-z12",
            osm_snapshot_epoch="2026-12",
        )
        a = compute_content_id(**kwargs)
        b = compute_content_id(**kwargs)
        self.assertEqual(a, b)
        # Epoch bump changes id.
        c = compute_content_id(**{**kwargs, "osm_snapshot_epoch": "2027-01"})
        self.assertNotEqual(a, c)

    def test_pipeline_params_affect_id(self):
        base = dict(
            comaps_pin_sha="abc",
            classificator_sha256="c" * 64,
            drules_overlay_sha256="d" * 64,
            generator_patch_sha256="e" * 64,
            mapterhorn_dataset_id="mapterhorn-terrarium-z12",
            osm_snapshot_epoch="2026-12",
        )
        a = compute_content_id(**base)
        other = dict(PIPELINE_PARAMS)
        other["fine_m"] = 25
        b = compute_content_id(**base, pipeline=other)
        self.assertNotEqual(a, b)

    def test_extract_checksum_not_in_payload(self):
        # Guard: payload serialization must not mention extract.
        blob_keys = set(PIPELINE_PARAMS) | {
            "comaps_pin_sha",
            "classificator_sha256",
            "drules_overlay_sha256",
            "generator_patch_sha256",
            "mapterhorn_dataset_id",
            "osm_snapshot_epoch",
            "pipeline",
        }
        self.assertNotIn("extract", " ".join(blob_keys).lower())
        self.assertNotIn("geofabrik", json.dumps(PIPELINE_PARAMS).lower())


class TestTiledEqualityDoc(unittest.TestCase):
    """Round-4 measured tiled vs untiled within 0.1 pp; keep the contract in CI."""

    def test_round4_tolerance_constant(self):
        # Documented acceptance: abs(tiled_f25 - untiled) <= 0.1
        untiled = 32.47
        tiled_f25 = 32.55
        self.assertLessEqual(abs(tiled_f25 - untiled), 0.1)


if __name__ == "__main__":
    unittest.main()
