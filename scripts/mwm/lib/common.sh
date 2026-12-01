#!/usr/bin/env bash
# Shared helpers for the MWM pipeline (Nordic pilot).
# shellcheck shell=bash

mwm_repo_root() {
  local here
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
  echo "$here"
}

mwm_load_defaults() {
  local root
  root="$(mwm_repo_root)"
  : "${NAVI_MWM_ENABLED:=0}"
  # Overview packs (NaviOverview-<Leaf>.mwm). Off by default; never blocks weekly
  # sidecar publish — run after publish or as a separate unit when set to 1.
  : "${NAVI_MWM_OVERVIEW:=0}"
  : "${NAVI_MWM_OVERVIEW_MAX_BYTES:=10485760}"
  : "${NAVI_MWM_OVERVIEW_POOL:=2}"
  : "${NAVI_MWM_OVERVIEW_EPOCH_SCHEDULE:=monthly}"
  # Default: CoMaps official planet release + Navi sidecars only.
  # Set NAVI_MWM_MODE=generate to keep the Nordic generator path for testing.
  : "${NAVI_MWM_MODE:=comaps-release}"
  # Live layout: under the repo data tree (ZFS on media). Avoid /var/lib/navi —
  # that path was never created on this host and sits on the small root FS.
  : "${NAVI_MWM_COMAPS_ROOT:=${root}/data/mwm/comaps}"
  : "${NAVI_MWM_BUILD_DIR:=${root}/data/mwm/omim-build-release}"
  : "${NAVI_MWM_MAPS_BUILD:=${root}/data/mwm/maps_build}"
  : "${NAVI_MWM_HGT_CACHE:=${root}/data/elevation/hgt-mapterhorn}"
  # Persistent across CoMaps releases (Mapterhorn tiles are release-independent).
  : "${NAVI_MWM_MAPTERHORN_CACHE:=${root}/data/elevation/mapterhorn-cache}"
  # Default 54.72 GiB (261105 world measured 48,962,586,860 B + 20%).
  : "${NAVI_MWM_MAPTERHORN_CACHE_MAX_BYTES:=58755104232}"
  : "${NAVI_MWM_MAPTERHORN_ZOOM:=12}"
  : "${NAVI_MWM_ELEV_THRESHOLD_M:=2}"
  : "${NAVI_MWM_STATE_DIR:=${root}/data/state}"
  : "${NAVI_MWM_LOCK:=${NAVI_MWM_STATE_DIR}/pack-pipeline.lock}"
  : "${NAVI_MWM_PUBLISHED_ROOT:=${root}/data/published/mwm}"
  : "${NAVI_MWM_LEAFSET:=${root}/config/mwm/leafsets/nordic.txt}"
  : "${NAVI_MWM_PIN_JSON:=${root}/config/mwm/comaps-pin.json}"
  : "${NAVI_MWM_MEASURED_PEAKS:=${root}/config/mwm/measured-peaks.json}"
  : "${NAVI_MWM_REGION_MAP:=${root}/config/mwm/catalog/region_leaf_mapping.json}"
  : "${NAVI_MWM_DISPLAY_OVERRIDES:=${root}/config/mwm/catalog/display_name_overrides.json}"
  # Region↔leaf mapping inputs (read-only). Empty → bake skips mapping step.
  # Prefer .rkyv-retired/current.json once packs are retired (root
  # published/current.json is an empty stub). mwm_resolve_regions_json falls
  # back to retired snapshot + prior region-migration.json automatically.
  : "${NAVI_MWM_BORDERS_DIR:=}"
  : "${NAVI_MWM_EXTRACTS_DIR:=${NAVI_EXTRACTS_DIR:-}}"
  : "${NAVI_MWM_REGIONS_JSON:=}"
  : "${NAVI_MWM_METASERVER:=https://cdn-us-1.comaps.app}"
  : "${NAVI_MWM_MAP_SERIES:=2026.10.27}"
  : "${NAVI_MWM_COMAPS_VERSION:=}"
  : "${NAVI_MWM_DOWNLOAD_DIR:=}"
  : "${NAVI_MWM_DOWNLOAD_CONCURRENCY:=2}"
  # Process concurrency: 0 → derive from free RAM + per-stage peaks (see leaf_scheduler.py).
  : "${NAVI_MWM_PROCESS_CONCURRENCY:=0}"
  # Optional single-value override; empty uses stage_peaks_gib from measured-peaks.json.
  : "${NAVI_MWM_PER_LEAF_GIB:=}"
  : "${NAVI_MWM_RAM_HEADROOM_GIB:=16}"
  : "${NAVI_MWM_ANNOTATE_CONCURRENCY:=2}"
  : "${NAVI_MWM_TILE_FETCH_CONCURRENCY:=16}"
  : "${NAVI_MWM_TILE_MEM_CACHE:=4096}"
  : "${NAVI_MWM_PREFETCH_DISK_BUDGET_GIB:=20}"
  : "${NAVI_MWM_SCHEDULE_GUARD:=1}"
  : "${NAVI_MWM_WEEKLY_BAKE_WEEKDAY:=0}"
  : "${NAVI_MWM_WEEKLY_BAKE_UTC:=00:00}"
  : "${NAVI_MWM_PAUSE_BEFORE_HOURS:=6}"
  : "${NAVI_MWM_PAUSE_AFTER_HOURS:=6}"
  # Nordic measured peak ~19–20 GiB MaxRSS; 14G cgroup OOMs Features.
  : "${NAVI_MWM_MEMORY_MAX:=24G}"
  : "${NAVI_MWM_ALLOWED_CPUS:=}"
  # Nordic defaults: NODE_STORAGE=map (raw measured worse on Nordic), cap threads.
  : "${NAVI_MWM_THREADS_FEATURES:=4}"
  : "${NAVI_MWM_THREADS_COUNT:=4}"
  : "${NAVI_MWM_NODE_STORAGE:=map}"
  : "${NAVI_MWM_CACHE_PATH:=}"
  : "${NAVI_MWM_PROFILE:=}"
  : "${NAVI_MWM_GENERATOR_SKIP:=Coastline}"
  : "${NAVI_MWM_GRACE_DAYS:=${NAVI_GRACE_DAYS:-7}}"
  : "${NAVI_MWM_KEEP_RELEASES:=2}"
  : "${NAVI_MWM_AMBIGUOUS_THRESHOLD:=0}"
  : "${NAVI_MWM_MAPTERHORN_PMTILES:=}"
  : "${NAVI_MWM_MAPTERHORN_ATTRIBUTION_URL:=https://download.mapterhorn.com/attribution.json}"
  : "${NAVI_MWM_PLANET_PBF:=}"
  # comaps-release wetland bind reads the MWM itself; PBF only for generate mode.
  : "${NAVI_MWM_ALL_LEAVES:=0}"
  : "${NAVI_MWM_HTTP_USER_AGENT:=navi-server-mwm/1.0 (+https://github.com/Supermagnum/navi-server; contact=mwm-pipeline)}"
  mkdir -p "$NAVI_MWM_STATE_DIR" "$NAVI_MWM_HGT_CACHE" "$NAVI_MWM_MAPTERHORN_CACHE"
}

# Apply config/mwm/profiles/{nordic,planet}.json when NAVI_MWM_PROFILE is set,
# or infer from leafset basename. Overwrites defaults. Set NAVI_MWM_NO_PROFILE=1
# to keep explicit env / defaults only.
mwm_apply_profile_from_leafset() {
  local root profile_name profile_path
  [[ "${NAVI_MWM_NO_PROFILE:-0}" == "1" ]] && return 0
  root="$(mwm_repo_root)"
  if [[ -n "${NAVI_MWM_PROFILE}" ]]; then
    profile_name="${NAVI_MWM_PROFILE}"
  else
    profile_name="$(basename "${NAVI_MWM_LEAFSET:-nordic.txt}" .txt)"
  fi
  profile_path="${root}/config/mwm/profiles/${profile_name}.json"
  [[ -f "$profile_path" ]] || return 0
  eval "$(python3 - "$profile_path" <<'PY'
import json, sys
p = json.load(open(sys.argv[1]))
mapping = {
    "node_storage": "NAVI_MWM_NODE_STORAGE",
    "threads_features": "NAVI_MWM_THREADS_FEATURES",
    "threads_count": "NAVI_MWM_THREADS_COUNT",
    "memory_max_hint": "NAVI_MWM_MEMORY_MAX",
    "cache_path": "NAVI_MWM_CACHE_PATH",
}
for k, env in mapping.items():
    if k not in p:
        continue
    v = p[k]
    if v is None or v == "":
        continue
    print(f"export {env}={json.dumps(str(v))}")
print(f"export NAVI_MWM_PROFILE_LOADED={json.dumps(sys.argv[1])}")
PY
)"
  mwm_log "profile loaded=${NAVI_MWM_PROFILE_LOADED:-none} node_storage=${NAVI_MWM_NODE_STORAGE} threads_features=${NAVI_MWM_THREADS_FEATURES} threads_count=${NAVI_MWM_THREADS_COUNT}"
}

mwm_log() { echo "[mwm $(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }
mwm_die() { mwm_log "ERROR: $*"; exit 1; }

# Fail early if the bake user cannot write paths it must update (avoids a long
# bake dying at the last step on root-owned artifacts from sudo patch scripts).
mwm_require_writable() {
  local path="$1"
  local label="${2:-$1}"
  local dir probe
  if [[ -z "$path" ]]; then
    mwm_die "writable check: empty path ($label)"
  fi
  if [[ -e "$path" ]]; then
    if [[ -d "$path" ]]; then
      dir="$path"
    else
      dir="$(dirname "$path")"
      if [[ ! -w "$path" ]]; then
        local owner mode
        owner="$(stat -c '%U:%G' "$path" 2>/dev/null || echo '?')"
        mode="$(stat -c '%a' "$path" 2>/dev/null || echo '?')"
        mwm_die "not writable: ${label} (${path}) owner=${owner} mode=${mode} — chown to the service user (navit-server) before bake; see docs/operations.md"
      fi
    fi
  else
    dir="$(dirname "$path")"
  fi
  if [[ ! -d "$dir" ]]; then
    mwm_die "writable check: missing directory ${dir} (for ${label})"
  fi
  if [[ ! -w "$dir" ]]; then
    local owner mode
    owner="$(stat -c '%U:%G' "$dir" 2>/dev/null || echo '?')"
    mode="$(stat -c '%a' "$dir" 2>/dev/null || echo '?')"
    mwm_die "directory not writable: ${dir} (for ${label}) owner=${owner} mode=${mode} — chown to the service user (navit-server); see docs/operations.md"
  fi
  probe="${dir}/.navi-write-probe.$$"
  if ! ( : >"$probe" ) 2>/dev/null; then
    mwm_die "cannot create probe file in ${dir} (for ${label}) — fix ownership/ACLs for the service user"
  fi
  rm -f "$probe"
}

# Paths the weekly/comaps bake must be able to update before spending hours baking.
mwm_require_bake_writable_paths() {
  local root
  root="$(mwm_repo_root)"
  mwm_require_writable "${NAVI_MWM_PUBLISHED_ROOT}" "NAVI_MWM_PUBLISHED_ROOT"
  mwm_require_writable "${NAVI_MWM_PUBLISHED_ROOT}/current.json" "published current.json"
  mwm_require_writable "${NAVI_MWM_PUBLISHED_ROOT}/status" "published/mwm/status (bake status JSON)"
  if [[ -n "${NAVI_MWM_REGION_MAP:-}" ]]; then
    mwm_require_writable "${NAVI_MWM_REGION_MAP}" "NAVI_MWM_REGION_MAP"
  else
    mwm_require_writable "${root}/config/mwm/catalog/region_leaf_mapping.json" "region_leaf_mapping.json"
  fi
  local catalog_dir
  catalog_dir="$(dirname "${NAVI_MWM_REGION_MAP:-${root}/config/mwm/catalog/region_leaf_mapping.json}")"
  mwm_require_writable "${catalog_dir}/country_groups.json" "catalog/country_groups.json"
  mwm_require_writable "${catalog_dir}/region-migration.json" "catalog/region-migration.json"
}

# True when path has a usable Navi region list (.rkyv list or migration dict).
# False for missing files, retired stubs, empty regions, or MWM catalogs.
mwm_regions_json_usable() {
  local path="${1:-}"
  [[ -n "$path" && -f "$path" ]] || return 1
  python3 - "$path" <<'PY'
import json, sys
from pathlib import Path

path = Path(sys.argv[1])
try:
    data = json.loads(path.read_text(encoding="utf-8"))
except Exception:
    sys.exit(1)
schema = str(data.get("schema") or "")
if data.get("status") == "retired" or "retired" in schema:
    sys.exit(1)
regions = data.get("regions")
if isinstance(regions, list):
    sys.exit(0 if any(isinstance(r, dict) and r.get("region_id") for r in regions) else 1)
if isinstance(regions, dict) and regions:
    for meta in regions.values():
        if isinstance(meta, dict) and meta.get("region_id"):
            sys.exit(0)
sys.exit(1)
PY
}

# Resolve a usable --regions-json for build-region-mapping.py.
# Order: NAVI_MWM_REGIONS_JSON → published/.rkyv-retired/current.json →
# active published/mwm/<ver>/region-migration.json.
# Prints the path on success; returns 1 (no stdout) when nothing usable.
# Unusable candidates (retired stub, empty, MWM catalog) are skipped.
mwm_resolve_regions_json() {
  local root data_root pub ver cand
  root="$(mwm_repo_root)"
  # Scratch checkouts often lack data/published; live data is under NAVI_SERVER_ROOT.
  data_root="${NAVI_SERVER_ROOT:-$root}"
  pub="${NAVI_MWM_PUBLISHED_ROOT:-${data_root}/data/published/mwm}"
  local -a cands=()
  [[ -n "${NAVI_MWM_REGIONS_JSON:-}" ]] && cands+=("${NAVI_MWM_REGIONS_JSON}")
  cands+=("${data_root}/data/published/.rkyv-retired/current.json")
  if [[ "$root" != "$data_root" ]]; then
    cands+=("${root}/data/published/.rkyv-retired/current.json")
  fi
  if [[ -f "${pub}/current.json" ]]; then
    ver="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('version') or '')" "${pub}/current.json" 2>/dev/null || true)"
    if [[ -n "$ver" && -f "${pub}/${ver}/region-migration.json" ]]; then
      cands+=("${pub}/${ver}/region-migration.json")
    fi
  fi
  for cand in "${cands[@]}"; do
    if mwm_regions_json_usable "$cand"; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  return 1
}

mwm_pin_field() {
  local key="$1"
  python3 -c "import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])" \
    "$NAVI_MWM_PIN_JSON" "$key"
}

# Acquire exclusive flock on pack-pipeline.lock (shared with weekly .rkyv bake when wired).
# Usage: mwm_with_lock <command...>
mwm_with_lock() {
  mkdir -p "$(dirname "$NAVI_MWM_LOCK")"
  # shellcheck disable=SC2094
  (
    flock -n 9 || {
      echo "[mwm] ERROR: pack-pipeline.lock busy (${NAVI_MWM_LOCK})" >&2
      exit 75
    }
    echo "[mwm $(date -u +%Y-%m-%dT%H:%M:%SZ)] acquired lock ${NAVI_MWM_LOCK}"
    "$@"
  ) 9>"$NAVI_MWM_LOCK"
}

mwm_read_leafset() {
  local f="${1:-$NAVI_MWM_LEAFSET}"
  python3 - "$f" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
for line in p.read_text().splitlines():
    s = line.strip()
    if not s or s.startswith("#"):
        continue
    print(s)
PY
}

mwm_countries_csv() {
  mwm_read_leafset | paste -sd, -
}
