# shellcheck shell=bash
# Shared helpers for the NaviOverview trial. Not sourced by the weekly bake.

overview_root() {
  local here
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  echo "$here"
}

overview_defaults() {
  : "${OVERVIEW_SCRATCH:=/media/navi/haaken-scratch/navi-overview-trial}"
  : "${OVERVIEW_PY:=/media/navi/navi-server/.venv-mwm/bin/python}"
  : "${OVERVIEW_PY_OSM:=/usr/bin/python3}"
  : "${OVERVIEW_EXTRACTS:=/media/navi/haaken-scratch/comaps-feasibility/inputs/geofabrik}"
  : "${OVERVIEW_COMAPS_PIN:=/media/navi/haaken-scratch/comaps-feasibility/comaps}"
  : "${OVERVIEW_COMAPS_SHA:=fd11cc6f2256443d4d69112a3c22299d4e0664ce}"
  : "${OVERVIEW_WORKTREE:=/media/navi/haaken-scratch/navi-overview/comaps}"
  : "${OVERVIEW_BUILD:=/media/navi/haaken-scratch/navi-overview/omim-build}"
  : "${OVERVIEW_QT_DIR:=/media/navi/haaken-scratch/comaps-feasibility/qt6-local/opt/usr/lib/x86_64-linux-gnu/cmake/Qt6}"
  : "${OVERVIEW_PROD_TILE_CACHE:=/media/navi/navi-server/data/elevation/mapterhorn-cache}"
  : "${OVERVIEW_LIVE_GEN:=/media/navi/navi-server/data/mwm/omim-build-release/generator_tool}"
  : "${OVERVIEW_PIN_GEN:=/media/navi/haaken-scratch/comaps-feasibility/omim-build-release/generator_tool}"
  : "${OVERVIEW_BBOX:=4.0,54.45,31.8,71.35}"
  : "${OVERVIEW_BBOX_SVALBARD:=10.0,76.4,33.5,81.0}"
  : "${OVERVIEW_NE_URL:=https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_land.geojson}"
  : "${NAVI_MWM_OVERVIEW:=0}"
  : "${NAVI_MWM_OVERVIEW_TINT:=0}"
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  mkdir -p "$OVERVIEW_SCRATCH"/{metrics,out,filter,overlay,intermediate,tiles}
}

overview_log() { echo "[overview $(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }
overview_die() { overview_log "ERROR: $*"; exit 1; }

overview_nice() {
  nice -n 15 ionice -c 3 "$@"
}

# Run a named step under /usr/bin/time -v, poll scratch du, record output size.
overview_measure() {
  local name="$1"
  shift
  local dir="${OVERVIEW_SCRATCH}/metrics/${name}"
  mkdir -p "$dir"
  local timef="${dir}/time.txt"
  local diskf="${dir}/disk_peak.txt"
  local logf="${dir}/log.txt"
  local peak=0
  local stop="${dir}/.stop_poll"
  rm -f "$stop"
  (
    while [[ ! -f "$stop" ]]; do
      local cur
      cur="$(du -sb "$OVERVIEW_SCRATCH" 2>/dev/null | awk '{print $1}')"
      [[ -n "$cur" ]] || cur=0
      if [[ "$cur" -gt "$peak" ]]; then
        peak=$cur
        echo "$peak" >"$diskf"
      fi
      sleep 2
    done
  ) &
  local poll=$!
  overview_log "step ${name}: $*"
  set +e
  overview_nice /usr/bin/time -v -o "$timef" "$@" >"$logf" 2>&1
  local rc=$?
  set -e
  touch "$stop"
  wait "$poll" 2>/dev/null || true
  rm -f "$stop"
  echo "$rc" >"${dir}/exit.txt"
  if [[ "$rc" -ne 0 ]]; then
    overview_log "step ${name} FAILED rc=${rc} (see ${logf})"
    tail -n 40 "$logf" || true
    return "$rc"
  fi
  overview_log "step ${name} OK"
}

overview_sha256() {
  sha256sum "$1" | awk '{print $1}'
}

overview_capped() {
  # 16 GiB / 8 cores via user scope when available.
  if command -v systemd-run >/dev/null 2>&1; then
    systemd-run --user --scope --quiet \
      -p MemoryMax=16G -p MemorySwapMax=0 -p CPUQuota=800% \
      taskset -c 0-7 "$@"
  else
    taskset -c 0-7 "$@"
  fi
}
