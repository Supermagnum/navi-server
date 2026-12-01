#!/usr/bin/env bash
# Bounded pool: build NaviOverview-*.mwm for a leafset under 16 GiB / 8 cores.
# After weekly sidecar publish (or standalone). Default NAVI_MWM_OVERVIEW=0.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "${SCRIPT_DIR}/lib.sh"
overview_defaults

: "${NAVI_MWM_OVERVIEW:=0}"
: "${OVERVIEW_APPLY:=0}"
: "${OVERVIEW_PY_RASTER:=/media/navi/haaken-scratch/navi-overview/.venv-raster/bin/python}"
: "${OVERVIEW_LANDCOVER:=/media/navi/haaken-scratch/navi-overview-trial/round4/raster/r250_t0p5_f50_clear.geojson}"
: "${OVERVIEW_CONTOURS:=/media/navi/haaken-scratch/navi-overview-trial/contours-mainland.geojson}"
: "${OVERVIEW_BORDERS:=/media/navi/navi-server/data/mwm/comaps/data/borders}"
: "${OVERVIEW_OUT:=${OVERVIEW_SCRATCH}/production}"
: "${OVERVIEW_LEAFSET:=${SCRIPT_DIR}/leafset_scandinavia.txt}"
: "${OVERVIEW_MAX_BYTES:=$((10 * 1024 * 1024))}"
: "${OVERVIEW_POOL:=2}"
: "${OVERVIEW_GENERATOR:=${OVERVIEW_BUILD}/generator_tool}"
: "${OVERVIEW_OVERLAY:=${OVERVIEW_SCRATCH}/overlay}"

APPLY=0
FORCE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply-overview) APPLY=1; shift ;;
    --force) FORCE=1; shift ;;
    --leafset) OVERVIEW_LEAFSET="$2"; shift 2 ;;
    --out-dir) OVERVIEW_OUT="$2"; shift 2 ;;
    --landcover) OVERVIEW_LANDCOVER="$2"; shift 2 ;;
    --contours) OVERVIEW_CONTOURS="$2"; shift 2 ;;
    --pool) OVERVIEW_POOL="$2"; shift 2 ;;
    *) overview_die "unknown $1" ;;
  esac
done

if [[ "$NAVI_MWM_OVERVIEW" != "1" && "$APPLY" != "1" && "$FORCE" != "1" ]]; then
  overview_die "NAVI_MWM_OVERVIEW=0 (pass --apply-overview or --force)"
fi

mkdir -p "$OVERVIEW_OUT"/{mwm,metrics,state}
[[ -x "$OVERVIEW_GENERATOR" ]] || overview_die "generator missing: $OVERVIEW_GENERATOR"
[[ -f "$OVERVIEW_LANDCOVER" ]] || overview_die "landcover missing: $OVERVIEW_LANDCOVER"
[[ -d "$OVERVIEW_BORDERS" ]] || overview_die "borders missing: $OVERVIEW_BORDERS"

# content_id (no extract checksums)
PIN_SHA="$(python3 -c 'import json;print(json.load(open("/media/navi/navi-server/config/mwm/comaps-pin.json"))["sha"])')"
CLASSIF="${OVERVIEW_OVERLAY}/classificator.txt"
[[ -f "$CLASSIF" ]] || CLASSIF="/media/navi/navi-server/data/mwm/comaps/data/classificator.txt"
DRULES="${OVERVIEW_OVERLAY}/drules_proto.bin"
PATCH="${SCRIPT_DIR}/world_area_gate.patch"
EPOCH="$("$OVERVIEW_PY_RASTER" -c "
from pathlib import Path
import sys
sys.path.insert(0, '${SCRIPT_DIR}')
from content_id import maybe_bump_epoch
print(maybe_bump_epoch(Path('${OVERVIEW_OUT}/state/osm_epoch.json'), schedule='monthly'))
")"
CID_JSON="${OVERVIEW_OUT}/state/content_id.json"
"$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/content_id.py" \
  --comaps-pin-sha "$PIN_SHA" \
  --classificator "$CLASSIF" \
  --drules-overlay "$DRULES" \
  --generator-patch "$PATCH" \
  --mapterhorn-dataset-id "mapterhorn-terrarium-z12" \
  --osm-snapshot-epoch "$EPOCH" \
  --out-json "$CID_JSON"
CONTENT_ID="$(python3 -c "import json;print(json.load(open('$CID_JSON'))['content_id'])")"
overview_log "content_id=${CONTENT_ID} epoch=${EPOCH}"

# Hardlink reuse from previous content_id dir if present
PREV_DIR="$(find "${OVERVIEW_OUT}/by_content" -maxdepth 1 -type d -name "${CONTENT_ID}" 2>/dev/null | head -1 || true)"
CID_DIR="${OVERVIEW_OUT}/by_content/${CONTENT_ID}"
mkdir -p "$CID_DIR/mwm"

run_leaf() {
  local leaf="$1"
  local poly="${OVERVIEW_BORDERS}/${leaf}.poly"
  local dest="${CID_DIR}/mwm/NaviOverview-${leaf}.mwm"
  local meta="${CID_DIR}/mwm/NaviOverview-${leaf}.json"
  if [[ -f "$dest" && -f "$meta" ]]; then
    overview_log "reuse ${leaf}"
    return 0
  fi
  # Prior epoch hardlink?
  if [[ -n "${OVERVIEW_PREV_CONTENT_ID:-}" ]]; then
    local old="${OVERVIEW_OUT}/by_content/${OVERVIEW_PREV_CONTENT_ID}/mwm/NaviOverview-${leaf}.mwm"
    if [[ -f "$old" ]]; then
      ln -f "$old" "$dest" 2>/dev/null || cp -a "$old" "$dest"
      overview_log "hardlink ${leaf} from prev content_id"
      return 0
    fi
  fi
  overview_capped "${SCRIPT_DIR}/build-region-overview.sh" \
    --leaf "$leaf" \
    --poly "$poly" \
    --landcover "$OVERVIEW_LANDCOVER" \
    --contours "$OVERVIEW_CONTOURS" \
    --out-dir "$CID_DIR" \
    --generator "$OVERVIEW_GENERATOR" \
    --overlay "$OVERVIEW_OVERLAY" \
    --max-bytes "$OVERVIEW_MAX_BYTES"
}

export -f run_leaf overview_log overview_die overview_capped overview_defaults
export OVERVIEW_BORDERS OVERVIEW_LANDCOVER OVERVIEW_CONTOURS OVERVIEW_GENERATOR
export OVERVIEW_OVERLAY OVERVIEW_MAX_BYTES OVERVIEW_OUT OVERVIEW_PREV_CONTENT_ID
export SCRIPT_DIR CONTENT_ID CID_DIR
export OVERVIEW_PY_RASTER OVERVIEW_SCRATCH OVERVIEW_BUILD

mapfile -t LEAVES < <(grep -v '^#' "$OVERVIEW_LEAFSET" | grep -v '^$' || true)
overview_log "building ${#LEAVES[@]} leaves pool=${OVERVIEW_POOL}"

# GNU parallel if available, else xargs
if command -v parallel >/dev/null 2>&1; then
  printf '%s\n' "${LEAVES[@]}" | parallel -j "$OVERVIEW_POOL" run_leaf {}
else
  printf '%s\n' "${LEAVES[@]}" | xargs -P "$OVERVIEW_POOL" -I{} bash -c 'run_leaf "$@"' _ {}
fi

# Index
"$OVERVIEW_PY_RASTER" - "$CID_DIR" "$CONTENT_ID" "$EPOCH" <<'PY'
import json, hashlib
from pathlib import Path
import sys
root = Path(sys.argv[1])
cid, epoch = sys.argv[2], sys.argv[3]
entries = []
for meta in sorted((root / "mwm").glob("NaviOverview-*.json")):
    entries.append(json.loads(meta.read_text()))
index = {
  "content_id": cid,
  "osm_snapshot_epoch": epoch,
  "regions": entries,
  "total_bytes": sum(e["bytes"] for e in entries),
}
(root / "index.json").write_text(json.dumps(index, indent=2) + "\n")
# symlink current
cur = root.parent.parent / "current"
cur.mkdir(parents=True, exist_ok=True)
link = cur / "by_content"
if link.is_symlink() or link.exists():
    link.unlink()
link.symlink_to(root)
print(json.dumps({"regions": len(entries), "total_bytes": index["total_bytes"], "content_id": cid}, indent=2))
PY

overview_log "batch done -> ${CID_DIR}"

# Optional: merge into published catalog + hardlink MWMs into the live version dir.
if [[ "$APPLY" == "1" ]]; then
  PUBLISH_ROOT="${NAVI_MWM_PUBLISHED_ROOT:-/media/navi/navi-server/data/published/mwm}"
  CURRENT="${PUBLISH_ROOT}/current.json"
  [[ -f "$CURRENT" ]] || overview_die "apply: missing ${CURRENT}"
  VER="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$CURRENT")"
  VERSION_DIR="${PUBLISH_ROOT}/${VER}"
  [[ -d "$VERSION_DIR" ]] || overview_die "apply: missing version dir ${VERSION_DIR}"
  overview_log "apply overviews into ${VERSION_DIR}"
  "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/apply_overviews_to_catalog.py" \
    --catalog "${VERSION_DIR}/catalog.json" \
    --overview-index "${CID_DIR}/index.json" \
    --overview-mwm-dir "${CID_DIR}/mwm" \
    --version-dir "$VERSION_DIR" \
    --out-catalog "${VERSION_DIR}/catalog.json"
  # Atomically refresh current.json from the updated version catalog.
  TMP_CURRENT="${PUBLISH_ROOT}/current.json.tmp.$$"
  cp -a "${VERSION_DIR}/catalog.json" "$TMP_CURRENT"
  mv -f "$TMP_CURRENT" "$CURRENT"
  overview_log "apply done; current.json overviews refreshed"
fi
