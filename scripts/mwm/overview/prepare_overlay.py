#!/usr/bin/env python3
"""Build a generator-only resource overlay: visibility bits 7 and 9, pin classificator.

Does not modify the live CoMaps data tree. Overlay is a symlink farm plus a
rewritten visibility.txt. classificator.txt stays a symlink (byte-identical).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

# generator_tool never reads visibility.txt. ClassifObject visibility bits
# are set from drules_proto.bin (SetVisibilityOnScale when a rule exists).
# Isoline and OSM forest styles start at z10, so FilterWorld / TypeCheckWorld
# drop every feature (GetUpperWorldScale == 9). Overlay copies the lowest
# existing draw element onto z7/z9. Client data tree is untouched.

# Scale bits are 21 chars, index == drawing scale. World buckets are 3/5/7/9.
BIT_Z7 = 7
BIT_Z9 = 9

# path tuple -> extra scales to OR in
VIS_OR: dict[tuple[str, ...], tuple[int, ...]] = {
    ("isoline", "step_1000"): (BIT_Z7, BIT_Z9),
    ("isoline", "step_100"): (BIT_Z9,),
    ("landuse", "forest"): (BIT_Z7, BIT_Z9),
    ("landuse", "forest", "coniferous"): (BIT_Z7, BIT_Z9),
    ("landuse", "forest", "deciduous"): (BIT_Z7, BIT_Z9),
    ("landuse", "forest", "mixed"): (BIT_Z7, BIT_Z9),
    ("natural", "scrub"): (BIT_Z7, BIT_Z9),
    ("natural", "heath"): (BIT_Z7, BIT_Z9),
    ("natural", "bare_rock"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland", "bog"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland", "fen"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland", "marsh"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland", "reedbed"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland", "swamp"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland", "mangrove"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland", "saltmarsh"): (BIT_Z7, BIT_Z9),
    ("natural", "wetland", "tidalflat"): (BIT_Z7, BIT_Z9),
}


def or_bits(mask: str, scales: tuple[int, ...]) -> str:
    chars = list(mask)
    if len(chars) != 21:
        raise SystemExit(f"unexpected visibility mask length {len(chars)}: {mask}")
    for s in scales:
        chars[s] = "1"
    return "".join(chars)


def patch_visibility(src: Path) -> str:
    lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
    stack: list[tuple[int, str]] = []
    out: list[str] = []
    for line in lines:
        stripped = line.lstrip(" ")
        if stripped.startswith("{}") or not stripped.strip():
            out.append(line)
            continue
        indent = len(line) - len(stripped)
        parts = stripped.split()
        if len(parts) < 3:
            out.append(line)
            continue
        name, mask, flag = parts[0], parts[1], parts[2]
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, name))
        path = tuple(n for _, n in stack if n != "world")
        extra = VIS_OR.get(path)
        if extra and set(mask) <= {"0", "1"} and len(mask) == 21:
            new_mask = or_bits(mask, extra)
            # preserve original spacing around mask
            line = line.replace(mask, new_mask, 1)
        out.append(line)
        del flag
    return "".join(out)


def classif_name(path: tuple[str, ...]) -> str:
    return "-".join(path)


def patch_drules_bin(src_bin: Path, dst_bin: Path, stylesheet_dir: Path) -> dict:
    sys.path.insert(0, str(stylesheet_dir))
    import drules_struct_pb2  # type: ignore  # noqa: E402

    proto = drules_struct_pb2.ContainerProto()
    proto.ParseFromString(src_bin.read_bytes())
    wanted: dict[str, tuple[int, ...]] = {classif_name(p): scales for p, scales in VIS_OR.items()}
    found: dict[str, list[int]] = {}
    added: dict[str, list[int]] = {}
    missing: list[str] = sorted(set(wanted) - {c.name for c in proto.cont})
    for cont in proto.cont:
        extra = wanted.get(cont.name)
        if not extra:
            continue
        existing = {el.scale for el in cont.element}
        found[cont.name] = sorted(existing)
        if not cont.element:
            continue
        template = min(cont.element, key=lambda e: e.scale)
        for scale in extra:
            if scale in existing:
                continue
            clone = cont.element.add()
            clone.CopyFrom(template)
            clone.scale = scale
            # World overlay does not need path text / symbols at z7-z9.
            clone.ClearField("path_text")
            clone.ClearField("caption")
            clone.ClearField("symbol")
            clone.ClearField("shield")
            added.setdefault(cont.name, []).append(scale)
            existing.add(scale)
    dst_bin.write_bytes(proto.SerializeToString())
    return {"found": found, "added": added, "missing": missing}


def confirm_isoline_mapping(mapcss: Path) -> dict:
    """Short-format rows map isoline=step_X via '|' -> '=' (osm2type ParseMapCSS)."""
    found: dict[str, str] = {}
    for line in mapcss.read_text(encoding="utf-8").splitlines():
        if line.startswith("isoline|"):
            fields = line.split(";")
            found[fields[0]] = line
    ok_1000 = "isoline|step_1000" in found
    ok_100 = "isoline|step_100" in found
    return {
        "ok": ok_1000 and ok_100,
        "step_1000_row": found.get("isoline|step_1000"),
        "step_100_row": found.get("isoline|step_100"),
        "note": (
            "Short format isoline|step_1000;1331; matches OSM tag isoline=step_1000. "
            "No generator-only mapping row required."
        ),
    }


def symlink_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for child in src.iterdir():
        target = dst / child.name
        if child.is_dir() and not child.is_symlink():
            symlink_tree(child, target)
        else:
            if target.exists() or target.is_symlink():
                target.unlink()
            os.symlink(child, target)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--comaps-data", required=True, type=Path)
    ap.add_argument("--overlay", required=True, type=Path)
    ap.add_argument("--mapping-json", type=Path)
    args = ap.parse_args()

    src = args.comaps_data.resolve()
    overlay = args.overlay.resolve()
    if overlay.exists():
        shutil.rmtree(overlay)
    symlink_tree(src, overlay)

    vis_src = src / "visibility.txt"
    vis_dst = overlay / "visibility.txt"
    if vis_dst.is_symlink() or vis_dst.exists():
        vis_dst.unlink()
    vis_dst.write_text(patch_visibility(vis_src), encoding="utf-8")

    # Pin short-format isoline rows already map isoline=step_* (3 CSV fields).
    # Keep mapcss-mapping.csv as a symlink so the pin file is unchanged.

    drules_src = src / "drules_proto.bin"
    drules_dst = overlay / "drules_proto.bin"
    if drules_dst.is_symlink() or drules_dst.exists():
        drules_dst.unlink()
    stylesheet_dir = src.parent / "tools" / "python" / "stylesheet"
    drules_report = patch_drules_bin(drules_src, drules_dst, stylesheet_dir)

    classif_src = src / "classificator.txt"
    classif_dst = overlay / "classificator.txt"
    mapping = confirm_isoline_mapping(src / "mapcss-mapping.csv")
    import hashlib
    import json

    def sha256(p: Path) -> str:
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    required_drules = {
        "isoline-step_1000",
        "isoline-step_100",
        "landuse-forest",
        "natural-scrub",
        "natural-heath",
        "natural-bare_rock",
        "natural-wetland",
    }
    missing_required = sorted(required_drules & set(drules_report["missing"]))
    report = {
        "isoline_mapping": mapping,
        "classificator_sha256_src": sha256(classif_src),
        "classificator_sha256_overlay": sha256(classif_dst),
        "classificator_byte_identical": sha256(classif_src) == sha256(classif_dst),
        "classificator_is_symlink": classif_dst.is_symlink(),
        "visibility_is_regular_file": vis_dst.is_file() and not vis_dst.is_symlink(),
        "drules_is_regular_file": drules_dst.is_file() and not drules_dst.is_symlink(),
        "drules_patch": drules_report,
        "drules_missing_required": missing_required,
        "overlay": str(overlay),
    }
    print(json.dumps(report, indent=2))
    if args.mapping_json:
        args.mapping_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not mapping["ok"]:
        return 2
    if not report["classificator_byte_identical"]:
        return 3
    if missing_required:
        return 4
    if not drules_report["added"]:
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
