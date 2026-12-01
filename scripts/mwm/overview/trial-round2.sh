#!/usr/bin/env bash
# Round-2 NaviOverview trial: raster landcover variants + regional packs.
# Scratch only. Not wired into bake/catalog. Flags stay off.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "${SCRIPT_DIR}/lib.sh"
overview_defaults

: "${OVERVIEW_PY_RASTER:=/media/navi/haaken-scratch/navi-overview/.venv-raster/bin/python}"
: "${OVERVIEW_BORDERS:=/media/navi/haaken-scratch/comaps-feasibility/comaps/data/borders}"
R2="${OVERVIEW_SCRATCH}/round2"
mkdir -p "$R2"/{metrics,raster,regions,renders,out,leaf_proxy}

CMD="${1:-all}"
shift || true

measure() {
  local name="$1"; shift
  local dir="${R2}/metrics/${name}"
  mkdir -p "$dir"
  local stop="${dir}/.stop_poll"
  local peak=0
  rm -f "$stop"
  (
    while [[ ! -f "$stop" ]]; do
      local cur
      cur="$(du -sb "$OVERVIEW_SCRATCH" 2>/dev/null | awk '{print $1}')"
      [[ -n "$cur" ]] || cur=0
      if [[ "$cur" -gt "$peak" ]]; then
        peak=$cur
        echo "$peak" >"${dir}/disk_peak.txt"
      fi
      sleep 2
    done
  ) &
  local poll=$!
  overview_log "r2 ${name}: $*"
  set +e
  overview_nice /usr/bin/time -v -o "${dir}/time.txt" "$@" >"${dir}/log.txt" 2>&1
  local rc=$?
  set -e
  touch "$stop"
  wait "$poll" 2>/dev/null || true
  rm -f "$stop"
  echo "$rc" >"${dir}/exit.txt"
  [[ "$rc" -eq 0 ]] || { overview_log "r2 ${name} FAILED rc=${rc}"; tail -n 40 "${dir}/log.txt" || true; return "$rc"; }
  overview_log "r2 ${name} OK"
}

capped() {
  local name="$1"; shift
  local dir="${R2}/metrics/${name}"
  mkdir -p "$dir"
  overview_log "r2 capped ${name}"
  set +e
  systemd-run --user --scope -p MemoryMax=16G -p CPUQuota=800% \
    /usr/bin/time -v -o "${dir}/time.txt" \
    taskset -c 0-7 nice -n 15 ionice -c 3 "$@" >"${dir}/log.txt" 2>&1
  local rc=$?
  set -e
  echo "$rc" >"${dir}/exit.txt"
  [[ "$rc" -eq 0 ]] || { overview_log "capped ${name} FAILED"; tail -n 40 "${dir}/log.txt" || true; return "$rc"; }
}

run_generator_label() {
  local osm="$1"
  local label="$2"
  local data="${R2}/gen-${label}"
  local int="${OVERVIEW_SCRATCH}/intermediate/r2-${label}"
  local borders_poly="${3:-}"
  rm -rf "$data" "$int"
  mkdir -p "$data" "$int/tmp" "${R2}/metrics/generator_${label}"
  python3 -c 'import struct,pathlib; pathlib.Path("'"$int"'/WorldCoasts.rawgeom").write_bytes(struct.pack("<Q",0))'
  if [[ -n "$borders_poly" && -f "$borders_poly" ]]; then
    mkdir -p "${data}/borders"
    # output name is World -> borders/World.poly for bordersRect
    cp -a "$borders_poly" "${data}/borders/World.poly"
  fi
  local gen="${OVERVIEW_BUILD}/generator_tool"
  local common=(
    --user_resource_path="${OVERVIEW_SCRATCH}/overlay"
    --data_path="$data"
    --intermediate_data_path="$int"
    --node_storage=map
    --threads_count=8
    --osm_file_type=xml
    --osm_file_name="$osm"
    --output=World
  )
  measure "generator_preprocess_${label}" "$gen" "${common[@]}" --preprocess
  measure "generator_world_${label}" "$gen" "${common[@]}" --generate_world
  measure "generator_geometry_${label}" "$gen" "${common[@]}" --generate_geometry
  measure "generator_index_${label}" "$gen" "${common[@]}" --generate_index
  [[ -f "${data}/World.mwm" ]] || overview_die "missing World.mwm for ${label}"
  "$gen" --user_resource_path="${OVERVIEW_SCRATCH}/overlay" --data_path="$data" \
    --intermediate_data_path="$int" --output=World --stats_types --stats_general \
    >"${R2}/metrics/generator_${label}/stats_run.txt" 2>&1 || true
  cp -a "${data}/World.mwm" "${R2}/out/${label}.mwm"
  if [[ -f "${int}/World.stats" ]]; then
    cp -a "${int}/World.stats" "${R2}/out/${label}.stats"
  fi
  # header probe via generate_geometry log / file size
  python3 - <<PY
import json, struct
from pathlib import Path
p = Path("${data}/World.mwm")
# DataHeader starts after version section; record size + optional borders presence
info = {
  "path": str(p),
  "bytes": p.stat().st_size,
  "borders_poly_present": Path("${data}/borders/World.poly").is_file(),
  "output_name": "World",
  "map_type_expected": "World (forced by --output=World before rename)",
  "renamed_to": "${label}.mwm",
}
Path("${R2}/out/${label}.header.json").write_text(json.dumps(info, indent=2)+"\n")
print(json.dumps(info, indent=2))
PY
}

raster_variant() {
  local cell="$1"
  local forest="$2" # 0|1
  local tag="raster${cell}"
  [[ "$forest" == "1" ]] && tag="${tag}_forest"
  local args=(
    --bbox "$OVERVIEW_BBOX"
    --cell-m "$cell"
    --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson"
    --out-json "${R2}/raster/${tag}.geojson"
    --stats "${R2}/raster/${tag}-stats.json"
  )
  [[ "$forest" == "1" ]] && args+=(--forest-only)
  # Default: burn round-1 deduped landcover GeoJSON (unique OSM ids already
  # dissolved per class). Set OVERVIEW_RASTER_FROM_PBF=1 to re-burn filter PBFs.
  if [[ "${OVERVIEW_RASTER_FROM_PBF:-0}" == "1" ]]; then
    while read -r p; do args+=(--pbf "$p"); done <"${OVERVIEW_SCRATCH}/filter/list.txt"
  else
    args+=(--geojson-in "${OVERVIEW_SCRATCH}/landcover.geojson")
  fi
  measure "landcover_${tag}" "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/landcover_raster.py" "${args[@]}"
  echo "$(stat -c %s "${R2}/raster/${tag}.geojson") bytes" >"${R2}/metrics/landcover_${tag}/output_size.txt"

  # OSM + MWM (landcover only for size-per-layer)
  measure "o5m_${tag}" /usr/bin/python3 "${SCRIPT_DIR}/write_o5m.py" \
    --landcover "${R2}/raster/${tag}.geojson" \
    --out-pbf "${R2}/raster/${tag}.osm.pbf" \
    --out-o5m "${R2}/raster/${tag}.o5m"
  run_generator_label "${R2}/raster/${tag}.osm" "NaviOverview-${tag}-landcover"
}

run_rasters() {
  [[ -x "${OVERVIEW_BUILD}/generator_tool" ]] || overview_die "patched generator missing"
  [[ -d "${OVERVIEW_SCRATCH}/overlay" ]] || overview_die "overlay missing; run precheck"
  raster_variant 250 0
  raster_variant 250 1
  raster_variant 500 0
  raster_variant 500 1
}

run_rasters_capped() {
  # Heaviest: 250 m full under 16G/8c
  local args=(
    --bbox "$OVERVIEW_BBOX"
    --cell-m 250
    --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson"
    --out-json "${R2}/raster/raster250_capped.geojson"
    --stats "${R2}/raster/raster250_capped-stats.json"
  )
  while read -r p; do args+=(--pbf "$p"); done <"${OVERVIEW_SCRATCH}/filter/list.txt"
  capped landcover_raster250_capped "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/landcover_raster.py" "${args[@]}"
}

run_regions() {
  measure regions_clip "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/regions.py" \
    --borders-dir "$OVERVIEW_BORDERS" \
    --out-dir "${R2}/regions" \
    --landcover "${OVERVIEW_SCRATCH}/landcover.geojson" \
    --contours "${OVERVIEW_SCRATCH}/contours.geojson" \
    --propose-json "${R2}/regions/proposed-macro-regions.json"

  for region in Norway Sweden Denmark Finland Europe-North; do
    measure "o5m_region_${region}" /usr/bin/python3 "${SCRIPT_DIR}/write_o5m.py" \
      --landcover "${R2}/regions/${region}-landcover.geojson" \
      --contours "${R2}/regions/${region}-contours.geojson" \
      --out-pbf "${R2}/regions/${region}.osm.pbf" \
      --out-o5m "${R2}/regions/${region}.o5m"
    run_generator_label "${R2}/regions/${region}.osm" "NaviOverview-${region}" \
      "${R2}/regions/${region}.poly"
  done
}

run_leaf_proxy() {
  # Small viewport raw landcover from Norway filter PBF for z10 visual reference.
  local bbox="10.2,59.7,11.0,60.2" # Oslo west forests
  local pbf="${OVERVIEW_SCRATCH}/filter/norway-landcover.osm.pbf"
  measure leaf_proxy "$OVERVIEW_PY_RASTER" - <<PY
import json, osmium, shapely.wkb as wkblib
from pathlib import Path
from shapely.geometry import box, mapping
from shapely.validation import make_valid
import sys
sys.path.insert(0, "${SCRIPT_DIR}")
from geo_util import classify_landcover

WKB = osmium.geom.WKBFactory()
view = box(10.2, 59.7, 11.0, 60.2)
feats = []

class H(osmium.SimpleHandler):
    def area(self, a):
        tags = {t.k: t.v for t in a.tags}
        cls = classify_landcover(tags)
        if cls is None or not cls.startswith("forest"):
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

H().apply_file("${pbf}", locations=True, idx="flex_mem")
out = Path("${R2}/leaf_proxy/oslo_west.geojson")
out.write_text(json.dumps({"type":"FeatureCollection","features":feats}))
print(json.dumps({"features": len(feats), "bytes": out.stat().st_size}))
PY
}

run_renders() {
  local bbox="10.2,59.7,11.0,60.2"
  measure renders "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/render_compare.py" \
    --bbox "$bbox" \
    --vector "${OVERVIEW_SCRATCH}/landcover.geojson" \
    --raster-250 "${R2}/raster/raster250.geojson" \
    --raster-500 "${R2}/raster/raster500.geojson" \
    --leaf-proxy "${R2}/leaf_proxy/oslo_west.geojson" \
    --out-dir "${R2}/renders" \
    --label oslo_west
}

case "$CMD" in
  rasters) run_rasters ;;
  rasters-capped) run_rasters_capped ;;
  regions) run_regions ;;
  leaf-proxy) run_leaf_proxy ;;
  renders) run_renders ;;
  all)
    run_rasters
    run_rasters_capped || true
    run_regions
    run_leaf_proxy
    run_renders
    ;;
  *)
    echo "commands: all rasters rasters-capped regions leaf-proxy renders"
    exit 2
    ;;
esac
