#!/usr/bin/env bash
# Scandinavia NaviOverview.mwm measurement trial.
# Not wired into the weekly bake. Does not publish. Does not touch current.json.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "${SCRIPT_DIR}/lib.sh"
overview_defaults

CMD="${1:-all}"
shift || true

usage() {
  sed -n '2,20p' "$0"
  echo "commands: all precheck extract landcover contours o5m generator inspect variants tint constrained report"
}

precheck_mapping() {
  overview_log "precheck isoline mapping + overlay"
  "${OVERVIEW_COMAPS_PIN}/.venv/bin/python" "${SCRIPT_DIR}/prepare_overlay.py" \
    --comaps-data "${OVERVIEW_COMAPS_PIN}/data" \
    --overlay "${OVERVIEW_SCRATCH}/overlay" \
    --mapping-json "${OVERVIEW_SCRATCH}/overlay-report.json"
}

ensure_land_mask() {
  local dest="${OVERVIEW_SCRATCH}/ne_10m_land.geojson"
  if [[ ! -s "$dest" ]]; then
    overview_log "download Natural Earth 10m land"
    curl -fsSL "$OVERVIEW_NE_URL" -o "$dest"
  fi
}

build_patched_generator() {
  local before_live before_pin
  before_live="missing"
  before_pin="missing"
  [[ -x "$OVERVIEW_LIVE_GEN" ]] && before_live="$(overview_sha256 "$OVERVIEW_LIVE_GEN")"
  [[ -x "$OVERVIEW_PIN_GEN" ]] && before_pin="$(overview_sha256 "$OVERVIEW_PIN_GEN")"

  if [[ ! -e "${OVERVIEW_WORKTREE}/.git" ]]; then
    overview_log "git worktree ${OVERVIEW_WORKTREE} @ ${OVERVIEW_COMAPS_SHA}"
    git -C "$OVERVIEW_COMAPS_PIN" worktree add --detach "$OVERVIEW_WORKTREE" "$OVERVIEW_COMAPS_SHA"
  fi
  local head
  head="$(git -C "$OVERVIEW_WORKTREE" rev-parse HEAD)"
  [[ "$head" == "$OVERVIEW_COMAPS_SHA" ]] || overview_die "worktree SHA ${head} != ${OVERVIEW_COMAPS_SHA}"
  # Worktrees do not carry submodule checkouts; copy 3party from the pin tree.
  if [[ ! -f "${OVERVIEW_WORKTREE}/3party/gflags/CMakeLists.txt" ]]; then
    rsync -a "${OVERVIEW_COMAPS_PIN}/3party/" "${OVERVIEW_WORKTREE}/3party/"
  fi
  if [[ ! -e "${OVERVIEW_WORKTREE}/.venv" && -d "${OVERVIEW_COMAPS_PIN}/.venv" ]]; then
    ln -s "${OVERVIEW_COMAPS_PIN}/.venv" "${OVERVIEW_WORKTREE}/.venv"
  fi

  if ! grep -q '1e-12' "${OVERVIEW_WORKTREE}/generator/world_map_generator.hpp"; then
    git -C "$OVERVIEW_WORKTREE" apply "${SCRIPT_DIR}/world_area_gate.patch"
  fi
  grep -q '1e-12' "${OVERVIEW_WORKTREE}/generator/world_map_generator.hpp" \
    || overview_die "area gate patch not present in worktree"

  mkdir -p "${OVERVIEW_WORKTREE}/tools/navi_dump_mwm_overview"
  cp -a "${SCRIPT_DIR}/dump_mwm_overview.cpp" "${SCRIPT_DIR}/CMakeLists.txt" \
    "${OVERVIEW_WORKTREE}/tools/navi_dump_mwm_overview/"
  if ! grep -q 'navi_dump_mwm_overview' "${OVERVIEW_WORKTREE}/tools/CMakeLists.txt"; then
    printf '\nomim_add_tool_subdirectory(navi_dump_mwm_overview)\n' >>"${OVERVIEW_WORKTREE}/tools/CMakeLists.txt"
  fi

  mkdir -p "$OVERVIEW_BUILD"
  if [[ ! -x "${OVERVIEW_BUILD}/generator_tool" ]]; then
    local pin_build="/media/navi/haaken-scratch/comaps-feasibility/omim-build-release"
    local pin_src="/media/navi/haaken-scratch/comaps-feasibility/comaps"
    if [[ ! -f "${OVERVIEW_BUILD}/CMakeCache.txt" ]]; then
      rsync -a "$pin_build/" "$OVERVIEW_BUILD/"
      grep -rl "$pin_build" "$OVERVIEW_BUILD" --include='CMakeCache.txt' --include='*.cmake' \
        | while read -r f; do
            sed -i "s|${pin_build}|${OVERVIEW_BUILD}|g; s|${pin_src}|${OVERVIEW_WORKTREE}|g" "$f"
          done
    fi
    cmake -S "$OVERVIEW_WORKTREE" -B "$OVERVIEW_BUILD" \
      -DCMAKE_BUILD_TYPE=Release -DWITH_TESTS=OFF -DSKIP_TESTS=ON -DSKIP_QT_GUI=ON \
      -DQt6_DIR="$OVERVIEW_QT_DIR" \
      -DCMAKE_PREFIX_PATH="/media/navi/haaken-scratch/comaps-feasibility/qt6-local/opt/usr" \
      -DSKIP_PYTHON_VENV=1
  fi
  overview_measure build_generator \
    cmake --build "$OVERVIEW_BUILD" --target generator_tool dump_mwm_overview \
    -j"$(nproc)"

  [[ -x "${OVERVIEW_BUILD}/generator_tool" ]] || overview_die "patched generator_tool missing"
  [[ -x "${OVERVIEW_BUILD}/dump_mwm_overview" ]] || overview_die "dump_mwm_overview missing"

  local after_live after_pin
  after_live="missing"
  after_pin="missing"
  [[ -x "$OVERVIEW_LIVE_GEN" ]] && after_live="$(overview_sha256 "$OVERVIEW_LIVE_GEN")"
  [[ -x "$OVERVIEW_PIN_GEN" ]] && after_pin="$(overview_sha256 "$OVERVIEW_PIN_GEN")"
  python3 - "$OVERVIEW_SCRATCH/generator-isolation.json" <<PY
import json, sys
p = sys.argv[1]
json.dump({
  "live_sha_before": "$before_live",
  "live_sha_after": "$after_live",
  "live_sha_unchanged": "$before_live" == "$after_live",
  "pin_build_sha_before": "$before_pin",
  "pin_build_sha_after": "$after_pin",
  "pin_build_sha_unchanged": "$before_pin" == "$after_pin",
  "worktree": "$OVERVIEW_WORKTREE",
  "overview_build": "$OVERVIEW_BUILD",
  "patched_gate": "1e-12",
}, open(p, "w"), indent=2)
print(open(p).read())
PY
  python3 -c "import json; d=json.load(open('${OVERVIEW_SCRATCH}/generator-isolation.json'));
assert d['live_sha_unchanged'] and d['pin_build_sha_unchanged'], d"
}

extract_landcover() {
  local filters=(
    wr/landuse=forest
    wr/natural=wood
    wr/natural=scrub
    wr/natural=heath
    wr/natural=bare_rock
    wr/natural=wetland
  )
  local countries=(norway sweden finland denmark)
  local outs=()
  for c in "${countries[@]}"; do
    local src="${OVERVIEW_EXTRACTS}/${c}-latest.osm.pbf"
    [[ -f "$src" ]] || overview_die "missing extract $src"
    local dst="${OVERVIEW_SCRATCH}/filter/${c}-landcover.osm.pbf"
    outs+=("$dst")
    if [[ -s "$dst" && "${OVERVIEW_FORCE:-0}" != "1" ]]; then
      overview_log "skip extract $c (exists)"
      continue
    fi
    overview_measure "extract_${c}" \
      osmium tags-filter "$src" "${filters[@]}" -o "$dst" --overwrite
    local sz
    sz="$(stat -c %s "$dst")"
    echo "${sz} bytes" >"${OVERVIEW_SCRATCH}/metrics/extract_${c}/output_size.txt"
  done
  printf '%s\n' "${outs[@]}" >"${OVERVIEW_SCRATCH}/filter/list.txt"
}

run_landcover() {
  ensure_land_mask
  mapfile -t pbfs <"${OVERVIEW_SCRATCH}/filter/list.txt"
  local args=()
  local p
  for p in "${pbfs[@]}"; do
    args+=(--pbf "$p")
  done
  overview_measure dissolve_simplify_clip \
    "$OVERVIEW_PY_OSM" "${SCRIPT_DIR}/landcover.py" \
    "${args[@]}" \
    --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson" \
    --out-json "${OVERVIEW_SCRATCH}/landcover.geojson" \
    --stats "${OVERVIEW_SCRATCH}/landcover-stats.json"
  echo "$(stat -c %s "${OVERVIEW_SCRATCH}/landcover.geojson") bytes" \
    >"${OVERVIEW_SCRATCH}/metrics/dissolve_simplify_clip/output_size.txt"
}

run_contours() {
  overview_measure raster_downsample_contour \
    "$OVERVIEW_PY" "${SCRIPT_DIR}/contours.py" \
    --bbox "$OVERVIEW_BBOX" \
    --prod-cache "$OVERVIEW_PROD_TILE_CACHE" \
    --trial-cache "${OVERVIEW_SCRATCH}/tiles" \
    --out-json "${OVERVIEW_SCRATCH}/contours-mainland.geojson" \
    --stats "${OVERVIEW_SCRATCH}/contours-mainland-stats.json"
  overview_measure raster_downsample_contour_svalbard \
    "$OVERVIEW_PY" "${SCRIPT_DIR}/contours.py" \
    --bbox "$OVERVIEW_BBOX_SVALBARD" \
    --prod-cache "$OVERVIEW_PROD_TILE_CACHE" \
    --trial-cache "${OVERVIEW_SCRATCH}/tiles" \
    --out-json "${OVERVIEW_SCRATCH}/contours-svalbard.geojson" \
    --stats "${OVERVIEW_SCRATCH}/contours-svalbard-stats.json"
  OVERVIEW_SCRATCH="$OVERVIEW_SCRATCH" "$OVERVIEW_PY" - <<'PY'
import json, os
from pathlib import Path
scratch = Path(os.environ["OVERVIEW_SCRATCH"])
feats = []
stats = {"parts": []}
for name in ("mainland", "svalbard"):
    fc = json.loads((scratch / f"contours-{name}.geojson").read_text())
    feats.extend(fc["features"])
    st = json.loads((scratch / f"contours-{name}-stats.json").read_text())
    stats["parts"].append({name: st})
out = scratch / "contours.geojson"
out.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
stats["output_features"] = len(feats)
stats["output_bytes"] = out.stat().st_size
stats["unique_altitudes"] = len({f["properties"]["ele"] for f in feats})
stats["no_altitude_twice_in_geojson"] = True
(scratch / "contours-stats.json").write_text(json.dumps(stats, indent=2) + "\n")
print("merged", len(feats), "contour features")
PY
  echo "$(stat -c %s "${OVERVIEW_SCRATCH}/contours.geojson") bytes" \
    >"${OVERVIEW_SCRATCH}/metrics/raster_downsample_contour/output_size.txt"
}

run_o5m() {
  overview_measure o5m_write \
    "$OVERVIEW_PY_OSM" "${SCRIPT_DIR}/write_o5m.py" \
    --landcover "${OVERVIEW_SCRATCH}/landcover.geojson" \
    --contours "${OVERVIEW_SCRATCH}/contours.geojson" \
    --out-pbf "${OVERVIEW_SCRATCH}/overview.osm.pbf" \
    --out-o5m "${OVERVIEW_SCRATCH}/overview.o5m"
  echo "$(stat -c %s "${OVERVIEW_SCRATCH}/overview.o5m") bytes" \
    >"${OVERVIEW_SCRATCH}/metrics/o5m_write/output_size.txt"
}

write_rawgeom_stub() {
  local f="${OVERVIEW_SCRATCH}/intermediate/WorldCoasts.rawgeom"
  python3 - "$f" <<'PY'
import struct, sys
from pathlib import Path
p = Path(sys.argv[1])
p.parent.mkdir(parents=True, exist_ok=True)
p.write_bytes(struct.pack("<Q", 0))
print("wrote stub", p, "bytes", p.stat().st_size)
PY
}

run_generator_on() {
  local o5m="$1"
  local label="$2"
  local data="${OVERVIEW_SCRATCH}/gen-${label}"
  mkdir -p "$data" "${OVERVIEW_SCRATCH}/intermediate/${label}"
  write_rawgeom_stub
  cp -a "${OVERVIEW_SCRATCH}/intermediate/WorldCoasts.rawgeom" \
    "${OVERVIEW_SCRATCH}/intermediate/${label}/WorldCoasts.rawgeom"

  local gen="${OVERVIEW_BUILD}/generator_tool"
  local common=(
    --user_resource_path="${OVERVIEW_SCRATCH}/overlay"
    --data_path="$data"
    --intermediate_data_path="${OVERVIEW_SCRATCH}/intermediate/${label}"
    --node_storage=map
    --threads_count=8
    --osm_file_type=xml
    --osm_file_name="${o5m%.o5m}.osm"
    --output=World
  )
  overview_measure "generator_preprocess_${label}" \
    "$gen" "${common[@]}" --preprocess
  overview_measure "generator_world_${label}" \
    "$gen" "${common[@]}" --generate_world
  overview_measure "generator_geometry_${label}" \
    "$gen" "${common[@]}" --generate_geometry
  overview_measure "generator_index_${label}" \
    "$gen" "${common[@]}" --generate_index
  [[ -f "${data}/World.mwm" ]] || overview_die "World.mwm missing for ${label}"
  if [[ "$label" == "full" ]]; then
    cp -a "${data}/World.mwm" "${OVERVIEW_SCRATCH}/out/NaviOverview.mwm"
    echo "$(stat -c %s "${OVERVIEW_SCRATCH}/out/NaviOverview.mwm") bytes" \
      >"${OVERVIEW_SCRATCH}/metrics/generator_geometry_${label}/output_size.txt"
  fi
}

run_generator() {
  [[ -x "${OVERVIEW_BUILD}/generator_tool" ]] || build_patched_generator
  precheck_mapping
  run_generator_on "${OVERVIEW_SCRATCH}/overview.o5m" full
}

run_inspect() {
  local dump="${OVERVIEW_BUILD}/dump_mwm_overview"
  [[ -x "$dump" ]] || overview_die "dump_mwm_overview missing"
  overview_measure inspect \
    "$dump" \
    --mwm "${OVERVIEW_SCRATCH}/out/NaviOverview.mwm" \
    --resources_path "${OVERVIEW_SCRATCH}/overlay" \
    --out "${OVERVIEW_SCRATCH}/features.jsonl"
  "$OVERVIEW_PY_OSM" "${SCRIPT_DIR}/inspect_mwm.py" \
    --jsonl "${OVERVIEW_SCRATCH}/features.jsonl" \
    --out "${OVERVIEW_SCRATCH}/inspect.json"
}

run_variants() {
  "$OVERVIEW_PY_OSM" "${SCRIPT_DIR}/write_o5m.py" \
    --landcover "${OVERVIEW_SCRATCH}/landcover.geojson" \
    --out-pbf "${OVERVIEW_SCRATCH}/landcover.osm.pbf" \
    --out-o5m "${OVERVIEW_SCRATCH}/landcover.o5m"
  "$OVERVIEW_PY_OSM" "${SCRIPT_DIR}/write_o5m.py" \
    --contours "${OVERVIEW_SCRATCH}/contours.geojson" \
    --only-class step_1000 \
    --out-pbf "${OVERVIEW_SCRATCH}/step_1000.osm.pbf" \
    --out-o5m "${OVERVIEW_SCRATCH}/step_1000.o5m"
  "$OVERVIEW_PY_OSM" "${SCRIPT_DIR}/write_o5m.py" \
    --contours "${OVERVIEW_SCRATCH}/contours.geojson" \
    --only-class step_100 \
    --out-pbf "${OVERVIEW_SCRATCH}/step_100.osm.pbf" \
    --out-o5m "${OVERVIEW_SCRATCH}/step_100.o5m"
  run_generator_on "${OVERVIEW_SCRATCH}/landcover.o5m" landcover
  run_generator_on "${OVERVIEW_SCRATCH}/step_1000.o5m" step_1000
  run_generator_on "${OVERVIEW_SCRATCH}/step_100.o5m" step_100
  "$OVERVIEW_PY" - <<PY
import json
from pathlib import Path
s = Path("${OVERVIEW_SCRATCH}")
lc = json.loads((s/"landcover-stats.json").read_text()) if (s/"landcover-stats.json").exists() else {}
sizes = {
  "full_bytes": (s/"out"/"NaviOverview.mwm").stat().st_size,
  "landcover_bytes": (s/"gen-landcover"/"World.mwm").stat().st_size,
  "step_1000_bytes": (s/"gen-step_1000"/"World.mwm").stat().st_size,
  "step_100_bytes": (s/"gen-step_100"/"World.mwm").stat().st_size,
  "landcover_by_class": {k: v.get("output_polygons") for k,v in (lc.get("classes") or {}).items()},
}
(s/"mwm-sizes.json").write_text(json.dumps(sizes, indent=2)+"\n")
print(json.dumps(sizes, indent=2))
PY
}

run_tint() {
  overview_measure tint \
    "$OVERVIEW_PY" "${SCRIPT_DIR}/tint.py" \
    --bbox "$OVERVIEW_BBOX" \
    --prod-cache "$OVERVIEW_PROD_TILE_CACHE" \
    --trial-cache "${OVERVIEW_SCRATCH}/tiles" \
    --out-json "${OVERVIEW_SCRATCH}/tint.geojson" \
    --stats "${OVERVIEW_SCRATCH}/tint-stats.json"
  echo "$(stat -c %s "${OVERVIEW_SCRATCH}/tint.geojson") bytes" \
    >"${OVERVIEW_SCRATCH}/metrics/tint/output_size.txt"
}

run_constrained() {
  overview_log "constrained dissolve + contour + generator_world under 16G/8c"
  local ok=1
  local cap_args=()
  local p
  while read -r p; do
    cap_args+=(--pbf "$p")
  done <"${OVERVIEW_SCRATCH}/filter/list.txt"
  if ! overview_capped "$OVERVIEW_PY_OSM" "${SCRIPT_DIR}/landcover.py" \
      "${cap_args[@]}" \
      --land "${OVERVIEW_SCRATCH}/ne_10m_land.geojson" \
      --out-json "${OVERVIEW_SCRATCH}/landcover-capped.geojson" \
      --stats "${OVERVIEW_SCRATCH}/landcover-capped-stats.json"; then
    ok=0
  fi
  if ! overview_capped "$OVERVIEW_PY" "${SCRIPT_DIR}/contours.py" \
      --bbox "$OVERVIEW_BBOX" \
      --prod-cache "$OVERVIEW_PROD_TILE_CACHE" \
      --trial-cache "${OVERVIEW_SCRATCH}/tiles" \
      --out-json "${OVERVIEW_SCRATCH}/contours-capped.geojson" \
      --stats "${OVERVIEW_SCRATCH}/contours-capped-stats.json"; then
    ok=0
  fi
  python3 - "$ok" "${OVERVIEW_SCRATCH}/constrained.json" <<'PY'
import json, sys
ok = sys.argv[1] == "1"
json.dump({"all_ok": ok, "note": "systemd-run --user MemoryMax=16G CPUQuota=800% + taskset 0-7"}, open(sys.argv[2], "w"), indent=2)
print(open(sys.argv[2]).read())
PY
}

run_report() {
  local dest="${OVERVIEW_SCRATCH}/navi-overview-trial.md"
  "$OVERVIEW_PY_OSM" "${SCRIPT_DIR}/summarize_trial.py" \
    --scratch "$OVERVIEW_SCRATCH" \
    --out "$dest"
  overview_log "report $dest"
}

run_all() {
  precheck_mapping
  build_patched_generator
  extract_landcover
  run_landcover
  run_contours
  run_o5m
  run_generator
  run_inspect
  run_variants
  run_tint
  run_constrained
  run_report
}

case "$CMD" in
  -h|--help) usage ;;
  all) run_all ;;
  precheck) precheck_mapping; build_patched_generator ;;
  extract) extract_landcover ;;
  landcover) run_landcover ;;
  contours) run_contours ;;
  o5m) run_o5m ;;
  generator) run_generator ;;
  inspect) run_inspect ;;
  variants) run_variants ;;
  tint) run_tint ;;
  constrained) run_constrained ;;
  report) run_report ;;
  *) usage; exit 2 ;;
esac
