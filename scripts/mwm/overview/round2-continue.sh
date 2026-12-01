#!/usr/bin/env bash
# Continue round-2: regional MWMs, full raster+contours MWMs, leaf proxy, renders, capped 250.
set -euo pipefail
BASE=/media/navi/haaken-scratch/navi-overview-trial
SCR=/media/navi/haaken-scratch/navi-overview/scripts
GEN=/media/navi/haaken-scratch/navi-overview/omim-build/generator_tool
OVERLAY=$BASE/overlay
PY=/media/navi/haaken-scratch/navi-overview/.venv-raster/bin/python
R2=$BASE/round2
mkdir -p "$R2"/{metrics,out,renders,leaf_proxy}

peak_rss_kib() {
  local f="$1"
  awk '/Maximum resident set size/ {print $6}' "$f" 2>/dev/null || echo 0
}

build_mwm() {
  local osm="$1"
  local label="$2"
  local borders_poly="${3:-}"
  local data="$R2/gen-${label}"
  local int="$BASE/intermediate/r2-${label}"
  local mdir="$R2/metrics/generator_${label}"
  rm -rf "$data" "$int"
  mkdir -p "$data" "$int/tmp" "$mdir"
  python3 -c "import struct,pathlib; pathlib.Path('${int}/WorldCoasts.rawgeom').write_bytes(struct.pack('<Q',0))"
  if [[ -n "$borders_poly" && -f "$borders_poly" ]]; then
    mkdir -p "$data/borders"
    cp -a "$borders_poly" "$data/borders/World.poly"
  fi
  local -a common=(
    --user_resource_path="$OVERLAY"
    --data_path="$data"
    --intermediate_data_path="$int"
    --node_storage=map
    --threads_count=8
    --osm_file_type=xml
    --osm_file_name="$osm"
    --output=World
  )
  echo "== generator $label"
  /usr/bin/time -v -o "$mdir/preprocess_time.txt" "$GEN" "${common[@]}" --preprocess >"$mdir/preprocess.log" 2>&1
  /usr/bin/time -v -o "$mdir/world_time.txt" "$GEN" "${common[@]}" --generate_world >"$mdir/world.log" 2>&1
  /usr/bin/time -v -o "$mdir/geometry_time.txt" "$GEN" "${common[@]}" --generate_geometry >"$mdir/geometry.log" 2>&1
  /usr/bin/time -v -o "$mdir/index_time.txt" "$GEN" "${common[@]}" --generate_index >"$mdir/index.log" 2>&1
  "$GEN" --user_resource_path="$OVERLAY" --data_path="$data" --intermediate_data_path="$int" \
    --output=World --stats_types --stats_general >"$mdir/stats_run.txt" 2>&1 || true
  cp -a "$data/World.mwm" "$R2/out/${label}.mwm"
  [[ -f "$int/World.stats" ]] && cp -a "$int/World.stats" "$R2/out/${label}.stats"
  local borders_ok=0
  if grep -q 'borders does not exist' "$mdir/geometry.log"; then
    borders_ok=0
  else
    borders_ok=1
  fi
  python3 - <<PY
import json
from pathlib import Path
p = Path("$R2/out/${label}.mwm")
info = {
  "path": str(p),
  "bytes": p.stat().st_size,
  "borders_poly_present": Path("$data/borders/World.poly").is_file(),
  "borders_loaded": bool($borders_ok),
  "output_name": "World",
  "map_type_expected": "World (forced by --output=World before rename)",
  "renamed_to": "${label}.mwm",
  "peak_rss_kib": {
    "preprocess": int("$(peak_rss_kib "$mdir/preprocess_time.txt")"),
    "world": int("$(peak_rss_kib "$mdir/world_time.txt")"),
    "geometry": int("$(peak_rss_kib "$mdir/geometry_time.txt")"),
    "index": int("$(peak_rss_kib "$mdir/index_time.txt")"),
  },
}
Path("$R2/out/${label}.header.json").write_text(json.dumps(info, indent=2)+"\n")
print(json.dumps(info))
PY
  grep -E 'Writing features|borders' "$mdir/geometry.log" | head -8 || true
}

# --- 1) Regional o5m + MWM (raster500 landcover already clipped + contours) ---
for region in Norway Sweden Denmark Finland Europe-North; do
  mdir="$R2/metrics/o5m_region_${region}"
  mkdir -p "$mdir"
  if [[ ! -s "$R2/regions/${region}.osm" ]]; then
    echo "== o5m $region"
    /usr/bin/time -v -o "$mdir/time.txt" \
      /usr/bin/python3 "$SCR/write_o5m.py" \
        --landcover "$R2/regions/${region}-landcover.geojson" \
        --contours "$R2/regions/${region}-contours.geojson" \
        --out-pbf "$R2/regions/${region}.osm.pbf" \
        --out-o5m "$R2/regions/${region}.o5m" \
      >"$mdir/log.txt" 2>&1
  else
    echo "== o5m $region already present"
  fi
  if [[ ! -s "$R2/out/NaviOverview-${region}.mwm" ]]; then
    build_mwm "$R2/regions/${region}.osm" "NaviOverview-${region}" "$R2/regions/${region}.poly"
  else
    echo "== mwm NaviOverview-${region} already present"
  fi
done

# --- 2) Full Scandinavia raster+contours MWMs (for size table) ---
for tag in raster250 raster250_forest raster500 raster500_forest; do
  label="NaviOverview-${tag}"
  if [[ -s "$R2/out/${label}.mwm" ]]; then
    echo "== full $label already present"
    continue
  fi
  mdir="$R2/metrics/o5m_full_${tag}"
  mkdir -p "$mdir"
  echo "== o5m full $tag"
  /usr/bin/time -v -o "$mdir/time.txt" \
    /usr/bin/python3 "$SCR/write_o5m.py" \
      --landcover "$R2/raster/${tag}.geojson" \
      --contours "$BASE/contours.geojson" \
      --out-pbf "$R2/raster/${tag}-full.osm.pbf" \
      --out-o5m "$R2/raster/${tag}-full.o5m" \
    >"$mdir/log.txt" 2>&1
  build_mwm "$R2/raster/${tag}-full.osm" "$label"
done

# --- 3) Leaf proxy + renders ---
if [[ ! -s "$R2/leaf_proxy/oslo_west.geojson" ]]; then
  echo "== leaf proxy"
  mdir="$R2/metrics/leaf_proxy"
  mkdir -p "$mdir"
  /usr/bin/time -v -o "$mdir/time.txt" "$PY" - <<'PY' >"$mdir/log.txt" 2>&1
import json, osmium, shapely.wkb as wkblib, sys
from pathlib import Path
from shapely.geometry import box, mapping
from shapely.validation import make_valid
sys.path.insert(0, "/media/navi/haaken-scratch/navi-overview/scripts")
from geo_util import classify_landcover
WKB = osmium.geom.WKBFactory()
view = box(10.2, 59.7, 11.0, 60.2)
feats = []
class H(osmium.SimpleHandler):
    def area(self, a):
        tags = {t.k: t.v for t in a.tags}
        cls = classify_landcover(tags)
        if cls is None:
            return
        try:
            g = make_valid(wkblib.loads(WKB.create_multipolygon(a), hex=True))
        except Exception:
            return
        if g.is_empty or not g.intersects(view):
            return
        g = g.intersection(view)
        if g.is_empty:
            return
        feats.append({"type":"Feature","properties":{"class":cls},"geometry":mapping(g)})
H().apply_file("/media/navi/haaken-scratch/navi-overview-trial/filter/norway-landcover.osm.pbf", locations=True, idx="flex_mem")
out = Path("/media/navi/haaken-scratch/navi-overview-trial/round2/leaf_proxy/oslo_west.geojson")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps({"type":"FeatureCollection","features":feats}))
print(json.dumps({"features": len(feats), "bytes": out.stat().st_size}))
PY
fi

echo "== renders"
mdir="$R2/metrics/renders"
mkdir -p "$mdir"
/usr/bin/time -v -o "$mdir/time.txt" "$PY" "$SCR/render_compare.py" \
  --bbox "10.2,59.7,11.0,60.2" \
  --vector "$BASE/landcover.geojson" \
  --raster-250 "$R2/raster/raster250.geojson" \
  --raster-500 "$R2/raster/raster500.geojson" \
  --leaf-proxy "$R2/leaf_proxy/oslo_west.geojson" \
  --out-dir "$R2/renders" \
  --label oslo_west \
  >"$mdir/log.txt" 2>&1

# Also seam: raster500 vs leaf
"$PY" - <<'PY'
import sys
sys.path.insert(0, "/media/navi/haaken-scratch/navi-overview/scripts")
from render_compare import load_feats, add_geoms
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pathlib import Path
bbox = (10.2, 59.7, 11.0, 60.2)
west, south, east, north = bbox
mid = 0.5 * (west + east)
pairs = [
  ("vector", "/media/navi/haaken-scratch/navi-overview-trial/landcover.geojson"),
  ("raster250", "/media/navi/haaken-scratch/navi-overview-trial/round2/raster/raster250.geojson"),
  ("raster500", "/media/navi/haaken-scratch/navi-overview-trial/round2/raster/raster500.geojson"),
]
leaf = "/media/navi/haaken-scratch/navi-overview-trial/round2/leaf_proxy/oslo_west.geojson"
outdir = Path("/media/navi/haaken-scratch/navi-overview-trial/round2/renders")
for name, path in pairs:
    fig, axes = plt.subplots(1, 2, figsize=(12, 6), dpi=140)
    for ax, p, title in (
        (axes[0], path, f"Overview {name} @ z9"),
        (axes[1], leaf, "Leaf landcover @ z10"),
    ):
        ax.set_facecolor("#e8e4d8")
        add_geoms(ax, load_feats(Path(p), bbox))
        ax.set_xlim(west, east)
        ax.set_ylim(south, north)
        ax.set_aspect("equal")
        ax.set_title(title)
        ax.axvline(mid, color="black", linewidth=0.8, alpha=0.5)
    fig.suptitle(f"z9 {name} vs z10 leaf seam — oslo_west")
    fig.tight_layout()
    out = outdir / f"oslo_west_seam_{name}_vs_z10.png"
    fig.savefig(out)
    plt.close(fig)
    print("wrote", out)
PY

# --- 4) Capped 16G/8c raster250 (geojson-in, same as main variants) ---
if [[ ! -s "$R2/raster/raster250_capped-stats.json" ]]; then
  echo "== capped raster250"
  mdir="$R2/metrics/landcover_raster250_capped"
  mkdir -p "$mdir"
  set +e
  systemd-run --user --scope -p MemoryMax=16G -p CPUQuota=800% \
    /usr/bin/time -v -o "$mdir/time.txt" \
    taskset -c 0-7 nice -n 15 ionice -c 3 \
    "$PY" "$SCR/landcover_raster.py" \
      --bbox "4.0,54.45,31.8,71.35" \
      --cell-m 250 \
      --land "$BASE/ne_10m_land.geojson" \
      --geojson-in "$BASE/landcover.geojson" \
      --out-json "$R2/raster/raster250_capped.geojson" \
      --stats "$R2/raster/raster250_capped-stats.json" \
    >"$mdir/log.txt" 2>&1
  echo $? >"$mdir/exit.txt"
  set -e
fi

echo ROUND2_CONTINUE_DONE
ls -lh "$R2/out"/*.mwm
ls -lh "$R2/renders"/*.png 2>/dev/null || true
