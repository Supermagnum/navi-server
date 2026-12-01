#!/usr/bin/env bash
# Build one NaviOverview-<Leaf>.mwm from precomputed landcover + contours GeoJSON.
# Clips exactly to the leaf .poly. Optional size guard drops z9 step_100 contours.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "${SCRIPT_DIR}/lib.sh"
overview_defaults

LEAF=""
POLY=""
LANDCOVER=""
CONTOURS=""
OUT_DIR=""
GENERATOR="${OVERVIEW_BUILD}/generator_tool"
OVERLAY=""
MAX_BYTES="$((10 * 1024 * 1024))"
LABEL=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --leaf) LEAF="$2"; shift 2 ;;
    --poly) POLY="$2"; shift 2 ;;
    --landcover) LANDCOVER="$2"; shift 2 ;;
    --contours) CONTOURS="$2"; shift 2 ;;
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    --generator) GENERATOR="$2"; shift 2 ;;
    --overlay) OVERLAY="$2"; shift 2 ;;
    --max-bytes) MAX_BYTES="$2"; shift 2 ;;
    --label) LABEL="$2"; shift 2 ;;
    *) overview_die "unknown arg $1" ;;
  esac
done

[[ -n "$LEAF" && -n "$POLY" && -n "$LANDCOVER" && -n "$OUT_DIR" ]] || \
  overview_die "need --leaf --poly --landcover --out-dir"
[[ -f "$POLY" ]] || overview_die "missing poly $POLY"
[[ -f "$LANDCOVER" ]] || overview_die "missing landcover $LANDCOVER"
[[ -x "$GENERATOR" ]] || overview_die "missing generator $GENERATOR"
: "${OVERLAY:=${OVERVIEW_SCRATCH}/overlay}"
: "${OVERVIEW_PY_RASTER:=/media/navi/haaken-scratch/navi-overview/.venv-raster/bin/python}"
LABEL="${LABEL:-$LEAF}"

WORK="${OUT_DIR}/work/${LEAF// /_}"
mkdir -p "$WORK" "${OUT_DIR}/mwm" "${OUT_DIR}/metrics"
LC_CLIP="${WORK}/landcover.geojson"
CT_CLIP="${WORK}/contours.geojson"
CT_FULL="${WORK}/contours-full.geojson"

measure() {
  local name="$1"; shift
  local dir="${OUT_DIR}/metrics/${LEAF// /_}_${name}"
  mkdir -p "$dir"
  set +e
  /usr/bin/time -v -o "${dir}/time.txt" "$@" >"${dir}/log.txt" 2>&1
  local rc=$?
  set -e
  echo "$rc" >"${dir}/exit.txt"
  [[ "$rc" -eq 0 ]] || { overview_log "FAIL ${LEAF} ${name}"; tail -n 40 "${dir}/log.txt" || true; return "$rc"; }
}

# Clip landcover
measure clip_lc "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/clip_region.py" \
  --poly "$POLY" --in-json "$LANDCOVER" --out-json "$LC_CLIP" --name "$LEAF"

DROPPED_Z9=0
if [[ -n "$CONTOURS" && -f "$CONTOURS" ]]; then
  measure clip_ct "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/clip_region.py" \
    --poly "$POLY" --in-json "$CONTOURS" --out-json "$CT_FULL" --name "$LEAF"
  cp -a "$CT_FULL" "$CT_CLIP"
else
  echo '{"type":"FeatureCollection","features":[]}' >"$CT_CLIP"
fi

build_one() {
  local tag="$1"
  local ct="$2"
  local o5m="${WORK}/overview-${tag}.o5m"
  local pbf="${WORK}/overview-${tag}.osm.pbf"
  local osm="${WORK}/overview-${tag}.osm"
  measure "o5m_${tag}" /usr/bin/python3 "${SCRIPT_DIR}/write_o5m.py" \
    --landcover "$LC_CLIP" \
    --contours "$ct" \
    --out-pbf "$pbf" \
    --out-o5m "$o5m"
  [[ -f "$osm" ]] || overview_die "write_o5m did not produce $osm"
  local data="${WORK}/gen-${tag}"
  local int="${WORK}/int-${tag}"
  rm -rf "$data" "$int"
  mkdir -p "$data" "$int/tmp"
  python3 -c 'import struct,pathlib; pathlib.Path("'"$int"'/WorldCoasts.rawgeom").write_bytes(struct.pack("<Q",0))'
  local common=(
    --user_resource_path="$OVERLAY"
    --data_path="$data"
    --intermediate_data_path="$int"
    --node_storage=map
    --threads_count=2
    --osm_file_type=xml
    --osm_file_name="$osm"
    --output=World
  )
  measure "gen_pre_${tag}" "$GENERATOR" "${common[@]}" --preprocess
  measure "gen_world_${tag}" "$GENERATOR" "${common[@]}" --generate_world
  measure "gen_geom_${tag}" "$GENERATOR" "${common[@]}" --generate_geometry
  measure "gen_index_${tag}" "$GENERATOR" "${common[@]}" --generate_index
  cp -a "${data}/World.mwm" "${WORK}/NaviOverview-${tag}.mwm"
}

build_one full "$CT_CLIP"
BYTES=$(stat -c %s "${WORK}/NaviOverview-full.mwm")
FINAL_TAG=full
if [[ "$BYTES" -gt "$MAX_BYTES" && -f "$CT_FULL" ]]; then
  overview_log "${LEAF}: ${BYTES} > ${MAX_BYTES}; dropping step_100 (z9 200 m levels)"
  # Filter contours to step_1000 only
  "$OVERVIEW_PY_RASTER" - "$CT_FULL" "$CT_CLIP" <<'PY'
import json, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
fc = json.loads(src.read_text())
feats = [f for f in fc["features"] if f.get("properties", {}).get("class") == "step_1000"]
dst.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
print(len(feats))
PY
  DROPPED_Z9=1
  build_one no_z9 "$CT_CLIP"
  BYTES=$(stat -c %s "${WORK}/NaviOverview-no_z9.mwm")
  FINAL_TAG=no_z9
  if [[ "$BYTES" -gt "$MAX_BYTES" ]]; then
    overview_log "${LEAF}: still ${BYTES} > cap after dropping z9; keeping previous if any"
    echo "oversize" >"${OUT_DIR}/mwm/${LEAF}.failed"
    exit 2
  fi
fi

OUT_MWM="${OUT_DIR}/mwm/NaviOverview-${LEAF}.mwm"
cp -a "${WORK}/NaviOverview-${FINAL_TAG}.mwm" "$OUT_MWM"
META="${OUT_DIR}/mwm/NaviOverview-${LEAF}.json"
python3 - "$OUT_MWM" "$LEAF" "$BYTES" "$DROPPED_Z9" "$META" <<'PY'
import hashlib, json, sys
from pathlib import Path
path, leaf, raw_bytes, dropped, meta = sys.argv[1:6]
data = Path(path).read_bytes()
h = hashlib.sha256(data).hexdigest()
Path(meta).write_text(json.dumps({
  "region": leaf,
  "file": Path(path).name,
  "bytes": int(raw_bytes),
  "sha256": h,
  "scales": [7, 9] if dropped == "0" else [7],
  "dropped_step_100": dropped == "1",
}, indent=2) + "\n")
print(json.dumps({"leaf": leaf, "bytes": int(raw_bytes), "sha256": h, "dropped_z9": dropped == "1"}))
PY
overview_log "built ${OUT_MWM} bytes=${BYTES} dropped_z9=${DROPPED_Z9}"
