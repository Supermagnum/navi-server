#!/usr/bin/env bash
# Round-3: coverage-fraction raster landcover (125/250 m × thresh 0.4/0.5/0.6).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "${SCRIPT_DIR}/lib.sh"
overview_defaults

: "${OVERVIEW_PY_RASTER:=/media/navi/haaken-scratch/navi-overview/.venv-raster/bin/python}"
: "${OVERVIEW_EXTRACTS:=/media/navi/haaken-scratch/comaps-feasibility/inputs/geofabrik}"
R3="${OVERVIEW_SCRATCH}/round3"
mkdir -p "$R3"/{metrics,raster,renders,leaf_proxy,out,water,memmap}

CMD="${1:-all}"
shift || true

measure() {
  local name="$1"; shift
  local dir="${R3}/metrics/${name}"
  mkdir -p "$dir"
  overview_log "r3 ${name}: $*"
  set +e
  overview_nice /usr/bin/time -v -o "${dir}/time.txt" "$@" >"${dir}/log.txt" 2>&1
  local rc=$?
  set -e
  echo "$rc" >"${dir}/exit.txt"
  [[ "$rc" -eq 0 ]] || { overview_log "r3 ${name} FAILED"; tail -n 50 "${dir}/log.txt" || true; return "$rc"; }
  overview_log "r3 ${name} OK"
}

capped() {
  local name="$1"; shift
  local dir="${R3}/metrics/${name}"
  mkdir -p "$dir"
  overview_log "r3 capped ${name}"
  set +e
  systemd-run --user --scope -p MemoryMax=16G -p CPUQuota=800% \
    /usr/bin/time -v -o "${dir}/time.txt" \
    taskset -c 0-7 nice -n 15 ionice -c 3 "$@" >"${dir}/log.txt" 2>&1
  local rc=$?
  set -e
  echo "$rc" >"${dir}/exit.txt"
  [[ "$rc" -eq 0 ]] || { overview_log "capped FAILED"; tail -n 50 "${dir}/log.txt" || true; return "$rc"; }
}

run_generator_label() {
  local osm="$1"
  local label="$2"
  local data="${R3}/gen-${label}"
  local int="${OVERVIEW_SCRATCH}/intermediate/r3-${label}"
  rm -rf "$data" "$int"
  mkdir -p "$data" "$int/tmp" "${R3}/metrics/generator_${label}"
  python3 -c 'import struct,pathlib; pathlib.Path("'"$int"'/WorldCoasts.rawgeom").write_bytes(struct.pack("<Q",0))'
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
  cp -a "${data}/World.mwm" "${R3}/out/${label}.mwm"
  [[ -f "${int}/World.stats" ]] && cp -a "${int}/World.stats" "${R3}/out/${label}.stats"
  echo "$(stat -c %s "${R3}/out/${label}.mwm")" >"${R3}/metrics/generator_${label}/mwm_bytes.txt"
}

extract_water() {
  mkdir -p "${R3}/water"
  for c in norway sweden finland denmark; do
    local src="${OVERVIEW_EXTRACTS}/${c}-latest.osm.pbf"
    local dst="${R3}/water/${c}-water.osm.pbf"
    if [[ ! -s "$dst" ]]; then
      measure "tags_filter_water_${c}" osmium tags-filter "$src" \
        nwr/natural=water nwr/waterway=riverbank nwr/landuse=reservoir nwr/landuse=basin \
        -o "$dst" --overwrite
    fi
  done
  measure extract_water "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/extract_water.py" \
    --pbf "${R3}/water/norway-water.osm.pbf" \
    --pbf "${R3}/water/sweden-water.osm.pbf" \
    --pbf "${R3}/water/finland-water.osm.pbf" \
    --pbf "${R3}/water/denmark-water.osm.pbf" \
    --min-km2 0.05 \
    --out-json "${R3}/water/scandinavia-water.geojson" \
    --stats "${R3}/water/water-stats.json"
}

burn_fine() {
  local args=(
    --bbox "$OVERVIEW_BBOX"
    --cell-m 250
    --fine-m 25
    --threshold 0.5
    --align-factor 10
    --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson"
    --water-geojson "${R3}/water/scandinavia-water.geojson"
    --out-json "${R3}/raster/_burn_placeholder.geojson"
    --fine-memmap "${R3}/memmap/fine_lc.dat"
    --water-memmap "${R3}/memmap/fine_water.dat"
    --land-memmap "${R3}/memmap/fine_land.dat"
    --burn-only
  )
  while read -r p; do args+=(--pbf "$p"); done <"${OVERVIEW_SCRATCH}/filter/list.txt"
  measure burn_fine "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/landcover_raster.py" "${args[@]}"
}

raster_one() {
  local cell="$1"
  local thresh="$2"
  local tag="r${cell}_t${thresh/./p}"
  local args=(
    --bbox "$OVERVIEW_BBOX"
    --cell-m "$cell"
    --fine-m 25
    --threshold "$thresh"
    --align-factor 10
    --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson"
    --water-geojson "${R3}/water/scandinavia-water.geojson"
    --out-json "${R3}/raster/${tag}.geojson"
    --stats "${R3}/raster/${tag}-stats.json"
    --fine-memmap "${R3}/memmap/fine_lc.dat"
    --water-memmap "${R3}/memmap/fine_water.dat"
    --land-memmap "${R3}/memmap/fine_land.dat"
    --reuse-fine
  )
  measure "landcover_${tag}" "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/landcover_raster.py" "${args[@]}"

  measure "o5m_${tag}" /usr/bin/python3 "${SCRIPT_DIR}/write_o5m.py" \
    --landcover "${R3}/raster/${tag}.geojson" \
    --contours "${OVERVIEW_SCRATCH}/contours.geojson" \
    --out-pbf "${R3}/raster/${tag}-full.osm.pbf" \
    --out-o5m "${R3}/raster/${tag}-full.o5m"
  run_generator_label "${R3}/raster/${tag}-full.osm" "NaviOverview-${tag}"

  measure "o5m_lc_${tag}" /usr/bin/python3 "${SCRIPT_DIR}/write_o5m.py" \
    --landcover "${R3}/raster/${tag}.geojson" \
    --out-pbf "${R3}/raster/${tag}-lc.osm.pbf" \
    --out-o5m "${R3}/raster/${tag}-lc.o5m"
  run_generator_label "${R3}/raster/${tag}-lc.osm" "NaviOverview-${tag}-landcover"
}

run_rasters() {
  [[ -f "${R3}/water/scandinavia-water.geojson" ]] || extract_water
  [[ -f "${R3}/memmap/fine_lc.dat" ]] || burn_fine
  for cell in 125 250; do
    for thresh in 0.4 0.5 0.6; do
      raster_one "$cell" "$thresh"
    done
  done
}

run_capped() {
  # Constrained 16G/8c: fine burn is the memory/CPU heavy step.
  local args=(
    --bbox "$OVERVIEW_BBOX"
    --cell-m 250
    --fine-m 25
    --threshold 0.5
    --align-factor 10
    --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson"
    --water-geojson "${R3}/water/scandinavia-water.geojson"
    --out-json "${R3}/raster/_burn_capped_placeholder.geojson"
    --fine-memmap "${R3}/memmap/fine_lc_capped.dat"
    --water-memmap "${R3}/memmap/fine_water_capped.dat"
    --land-memmap "${R3}/memmap/fine_land_capped.dat"
    --burn-only
  )
  while read -r p; do args+=(--pbf "$p"); done <"${OVERVIEW_SCRATCH}/filter/list.txt"
  capped burn_fine_capped "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/landcover_raster.py" "${args[@]}"
}

run_leaf_and_pct() {
  local -A VIEWS=(
    [oslo_west]="10.2,59.7,11.0,60.2"
    [jotunheimen]="8.5,61.4,9.0,61.6"
    [sweden_dalarna]="14.5,60.8,15.2,61.2"
  )
  for label in oslo_west jotunheimen sweden_dalarna; do
    local bbox="${VIEWS[$label]}"
    local pbf="${OVERVIEW_SCRATCH}/filter/norway-landcover.osm.pbf"
    [[ "$label" == sweden_dalarna ]] && pbf="${OVERVIEW_SCRATCH}/filter/sweden-landcover.osm.pbf"
    measure "leaf_${label}" "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/leaf_proxy_extract.py" \
      --bbox "$bbox" \
      --pbf "$pbf" \
      --out-json "${R3}/leaf_proxy/${label}.geojson"
    # water for viewport from scandi water geojson is used at render time
    measure "forest_pct_leaf_${label}" "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/forest_pct.py" \
      --landcover "${R3}/leaf_proxy/${label}.geojson" \
      --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson" \
      --water "${R3}/water/scandinavia-water.geojson" \
      --bbox "$bbox" \
      --label "leaf_${label}" \
      --out-json "${R3}/metrics/forest_pct_leaf_${label}.json"
  done

  # Per-variant forest % for oslo_west + full scandi (from stats + geojson)
  for cell in 125 250; do
    for thresh in 0.4 0.5 0.6; do
      local tag="r${cell}_t${thresh/./p}"
      [[ -f "${R3}/raster/${tag}.geojson" ]] || continue
      measure "forest_pct_${tag}_oslo" "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/forest_pct.py" \
        --landcover "${R3}/raster/${tag}.geojson" \
        --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson" \
        --water "${R3}/water/scandinavia-water.geojson" \
        --bbox "10.2,59.7,11.0,60.2" \
        --label "${tag}_oslo_west" \
        --out-json "${R3}/metrics/forest_pct_${tag}_oslo.json"
      # Scandinavia forest %% comes from raster stats (assigned_of_land), not a
      # full-country unary_union of the overview GeoJSON.
      if [[ -f "${R3}/raster/${tag}-stats.json" ]]; then
        "$OVERVIEW_PY_RASTER" - <<PY
import json
from pathlib import Path
s=json.loads(Path("${R3}/raster/${tag}-stats.json").read_text())
out={
  "label":"${tag}_scandinavia",
  "forest_pct_of_land": s.get("forest_pct_assigned_of_land"),
  "forest_pct_fine_of_land": s.get("forest_pct_fine_of_land"),
  "source":"raster_stats_assigned",
}
Path("${R3}/metrics/forest_pct_${tag}_scandi.json").write_text(json.dumps(out, indent=2)+"\\n")
print(json.dumps(out, indent=2))
PY
      fi
    done
  done
}

run_renders() {
  local -A VIEWS=(
    [oslo_west]="10.2,59.7,11.0,60.2"
    [jotunheimen]="8.5,61.4,9.0,61.6"
    [sweden_dalarna]="14.5,60.8,15.2,61.2"
  )
  local overviews=()
  for cell in 125 250; do
    for thresh in 0.4 0.5 0.6; do
      local tag="r${cell}_t${thresh/./p}"
      [[ -f "${R3}/raster/${tag}.geojson" ]] && overviews+=(--overview "${tag}=${R3}/raster/${tag}.geojson")
    done
  done
  for label in oslo_west jotunheimen sweden_dalarna; do
    measure "renders_${label}" "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/render_compare.py" \
      --bbox "${VIEWS[$label]}" \
      --label "$label" \
      --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson" \
      --water "${R3}/water/scandinavia-water.geojson" \
      --leaf-proxy "${R3}/leaf_proxy/${label}.geojson" \
      --out-dir "${R3}/renders" \
      "${overviews[@]}"
  done
}

case "$CMD" in
  water) extract_water ;;
  burn) burn_fine ;;
  rasters) run_rasters ;;
  capped) run_capped ;;
  leaf) run_leaf_and_pct ;;
  renders) run_renders ;;
  all)
    extract_water
    burn_fine
    run_rasters
    run_capped || true
    run_leaf_and_pct
    run_renders
    ;;
  *)
    echo "commands: all water burn rasters capped leaf renders"
    exit 2
    ;;
esac
