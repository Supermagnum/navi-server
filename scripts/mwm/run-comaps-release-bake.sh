#!/usr/bin/env bash
# Stream CoMaps official MWMs → Navi sidecars only (default MWM mode).
# Per leaf: download → verify → dump roads+wetlands from MWM → annotate →
# elevation → sidecar bake → record fingerprint → DELETE MWM.
# No planet/continental PBF required.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
mwm_load_defaults

FORCE=0
PUBLISH_ROOT="${NAVI_MWM_PUBLISHED_ROOT}"
SKIP_PUBLISH=0
SKIP_VALIDATE=0
SKIP_ANNOTATE="${NAVI_MWM_SKIP_ANNOTATE:-0}"
SKIP_ELEVATION="${NAVI_MWM_SKIP_ELEVATION:-0}"
LEAF_FILTER=""
LIMIT=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --force) FORCE=1; shift ;;
    --publish-root) PUBLISH_ROOT="$2"; shift 2 ;;
    --skip-publish) SKIP_PUBLISH=1; shift ;;
    --skip-validate) SKIP_VALIDATE=1; shift ;;
    --skip-annotate) SKIP_ANNOTATE=1; shift ;;
    --skip-elevation) SKIP_ELEVATION=1; shift ;;
    --leaf) LEAF_FILTER="$2"; shift 2 ;;
    --limit) LIMIT="$2"; shift 2 ;;
    *) mwm_die "unknown arg: $1" ;;
  esac
done

if [[ "${NAVI_MWM_ENABLED}" != "1" && "$FORCE" != "1" ]]; then
  mwm_die "NAVI_MWM_ENABLED=0 (pass --force for scratch)"
fi

ROOT="$(mwm_repo_root)"
# Pin repo target — never inherit a sandbox/cache CARGO_TARGET_DIR (stale bake CLI).
export CARGO_TARGET_DIR="${ROOT}/target"
PYTHON="${NAVI_MWM_PYTHON:-python3}"
if [[ -x /media/navi/haaken-scratch/mwm-comaps-scratch/venv/bin/python ]]; then
  PYTHON="${NAVI_MWM_PYTHON:-/media/navi/haaken-scratch/mwm-comaps-scratch/venv/bin/python}"
fi

mwm_with_lock bash -c "
set -euo pipefail
source '${SCRIPT_DIR}/lib/common.sh'
mwm_load_defaults
ROOT='${ROOT}'
SCRIPT_DIR='${SCRIPT_DIR}'
PYTHON='${PYTHON}'
PUBLISH_ROOT='${PUBLISH_ROOT}'
SKIP_PUBLISH='${SKIP_PUBLISH}'
SKIP_VALIDATE='${SKIP_VALIDATE}'
SKIP_ANNOTATE='${SKIP_ANNOTATE}'
SKIP_ELEVATION='${SKIP_ELEVATION}'
LEAF_FILTER='${LEAF_FILTER}'
LIMIT='${LIMIT}'
FORCE='${FORCE}'
export CARGO_TARGET_DIR='${ROOT}/target'
export NAVI_MWM_PYTHON=\"\$PYTHON\"

# Fail before multi-hour leaf bake if catalog/publish paths are not writable.
mwm_require_bake_writable_paths

# Always rebuild so elevation/wetland CLI flags match sources (stale target/ is common).
# IMPORTANT: this overwrites target/release/navi-mwm-sidecar from THIS tree's sources.
# If VL PBF env is set, crate sources must include vehicle_limits (sync from scratch first).
# Named routes need place-source-points export-named-routes on the annotate path.
if [[ -n \"\${NAVI_MWM_NAMED_ROUTES_PBF:-}\" ]]; then
  cargo build -p navi-mwm-sidecar -p place-source-points --release --manifest-path \"\${ROOT}/Cargo.toml\"
else
  cargo build -p navi-mwm-sidecar --release --manifest-path \"\${ROOT}/Cargo.toml\"
fi
SIDECAR_BIN=\"\${CARGO_TARGET_DIR}/release/navi-mwm-sidecar\"
\"\$SIDECAR_BIN\" bake --help | grep -q elevation-jsonl || mwm_die \"sidecar binary lacks --elevation-jsonl: \$SIDECAR_BIN\"
# Fail fast when VL inputs are configured but sources/binary are pre-VL (common live lag).
if [[ -n \"\${NAVI_MWM_VEHICLE_LIMITS_PBF:-}\${NAVI_MWM_VEHICLE_LIMITS_PBF_DIR:-}\${NAVI_MWM_PLANET_PBF:-}\" ]]; then
  \"\$SIDECAR_BIN\" bake --help | grep -q -- '--vehicle-limits-jsonl' || mwm_die \"sidecar lacks --vehicle-limits-jsonl but VL PBF env is set (\$SIDECAR_BIN). Sync crates/navi-mwm-sidecar VL sources into this tree, then rebuild — a pre-copied binary alone is overwritten by cargo build above.\"
fi
# Named routes (NR01): when env is set, refuse missing/tiny PBF and require bake flag.
# Empty-dedupe (~hundreds of bytes) must not silently bake 0 routes.
if [[ -n \"\${NAVI_MWM_NAMED_ROUTES_PBF:-}\" ]]; then
  NR_PBF=\"\${NAVI_MWM_NAMED_ROUTES_PBF}\"
  NR_MIN=\"\${NAVI_MWM_NAMED_ROUTES_MIN_BYTES:-1000000}\"
  [[ -f \"\$NR_PBF\" ]] || mwm_die \"NAVI_MWM_NAMED_ROUTES_PBF missing: \$NR_PBF\"
  NR_BYTES=\$(stat -c%s \"\$NR_PBF\" 2>/dev/null || echo 0)
  if [[ \"\$NR_BYTES\" -lt \"\$NR_MIN\" ]]; then
    mwm_die \"NAVI_MWM_NAMED_ROUTES_PBF too small (\${NR_BYTES} < \${NR_MIN} bytes): \$NR_PBF — restore a real routes extract (see scripts/mwm/build-named-routes-pbf.sh)\"
  fi
  \"\$SIDECAR_BIN\" bake --help | grep -q -- '--named-routes-jsonl' || mwm_die \"sidecar lacks --named-routes-jsonl but NAVI_MWM_NAMED_ROUTES_PBF is set (\$SIDECAR_BIN)\"
  PLACE_BIN=\"\${NAVI_PLACE_SOURCE_BIN:-\${CARGO_TARGET_DIR}/release/place-source-points}\"
  [[ -x \"\$PLACE_BIN\" ]] || mwm_die \"place-source-points missing at \$PLACE_BIN (needed for named_routes annotate)\"
  mwm_log \"named_routes PBF OK bytes=\${NR_BYTES} path=\${NR_PBF} place_source=\${PLACE_BIN}\"
fi
export NAVI_MWM_FORCE_REBUILD=\"\${NAVI_MWM_FORCE_REBUILD:-0}\"
# Do not swallow stdout: build-dump logs / mwm_die go to stdout and must reach journal.
\"\${SCRIPT_DIR}/build-dump-mwm-roads.sh\"
DUMP_BIN=\"\${NAVI_MWM_BUILD_DIR}/dump_mwm_roads\"
[[ -x \"\$DUMP_BIN\" ]] || mwm_die \"dump_mwm_roads missing at \$DUMP_BIN (set NAVI_MWM_BUILD_DIR or install via build-dump-mwm-roads.sh)\"
\"\$DUMP_BIN\" --help 2>&1 | grep -q out-wetlands || mwm_die \"dump_mwm_roads lacks --out-wetlands (rebuild required)\"

DISCOVERY=\$(\"\$PYTHON\" - \"\$SCRIPT_DIR\" <<'PY'
import json, os, sys
sys.path.insert(0, os.path.join(sys.argv[1], 'lib'))
from comaps_release import discover_release, DEFAULT_METASERVER, DEFAULT_MAP_SERIES
meta = os.environ.get('NAVI_MWM_METASERVER', DEFAULT_METASERVER)
series = os.environ.get('NAVI_MWM_MAP_SERIES', DEFAULT_MAP_SERIES)
ver = os.environ.get('NAVI_MWM_COMAPS_VERSION')
info = discover_release(
    metaserver=meta,
    map_series=series,
    data_version=int(ver) if ver else None,
)
print(json.dumps({
  'map_series': info.map_series,
  'version': info.version,
  'metaserver_url': info.metaserver_url,
  'mirrors': info.mirrors,
  'countries_txt_sha256': info.countries_txt_sha256,
  'countries_txt_bytes': info.countries_txt_bytes,
  'countries_txt_sig_verified': info.countries_txt_sig_verified,
  'countries_txt_sig_sha256': info.countries_txt_sig_sha256,
  'countries_txt_pubkey_hex': info.countries_txt_pubkey_hex,
  'leaf_count': len(info.leaves),
  'leaves': {k: {'id': v.id, 'size': v.size, 'sha1_base64': v.sha1_base64,
                 'affiliations': v.affiliations} for k, v in info.leaves.items()},
}))
PY
)

VER=\$(echo \"\$DISCOVERY\" | \"\$PYTHON\" -c 'import json,sys; print(json.load(sys.stdin)[\"version\"])')
SERIES=\$(echo \"\$DISCOVERY\" | \"\$PYTHON\" -c 'import json,sys; print(json.load(sys.stdin)[\"map_series\"])')
SIG_OK=\$(echo \"\$DISCOVERY\" | \"\$PYTHON\" -c 'import json,sys; print(json.load(sys.stdin).get(\"countries_txt_sig_verified\"))')
[[ \"\$SIG_OK\" == \"True\" ]] || mwm_die \"countries.txt.sig not verified\"
WORK=\"\${NAVI_MWM_DOWNLOAD_DIR:-\${NAVI_MWM_MAPS_BUILD}/comaps-release}/\${VER}\"
mkdir -p \"\$WORK/sidecars\" \"\$WORK/tmp\" \"\$WORK/stats\" \"\$WORK/meta\"
echo \"\$DISCOVERY\" >\"\$WORK/meta/discovery.json\"
STATE=\"\$WORK/meta/processed.json\"
[[ -f \"\$STATE\" ]] || echo '{\"release_version\":'\"\$VER\"',\"leaves\":{}}' >\"\$STATE\"

# Restrict discovery leaves to the configured leafset (Nordic by default),
# unless NAVI_MWM_ALL_LEAVES=1 (world run).
if [[ \"\${NAVI_MWM_ALL_LEAVES:-0}\" == \"1\" ]]; then
  # World run: materialize ordered leafset for publish/validate (Nordic→Europe→World).
  WORLD_LEAFSET=\"\$WORK/meta/world-leafset.txt\"
  \"\$PYTHON\" - \"\$SCRIPT_DIR\" \"\$WORK/meta/discovery.json\" \"\$WORLD_LEAFSET\" <<'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / 'lib'))
from leaf_scheduler import order_leaves
from non_routable import NON_ROUTABLE_LEAVES, is_non_routable_leaf
disc = json.loads(Path(sys.argv[2]).read_text())
all_ids = list(disc['leaves'].keys())
# Sidecar bake skips non-routable overlays (World / WorldCoasts); catalog still lists them.
leaves = order_leaves([leaf for leaf in all_ids if not is_non_routable_leaf(leaf)])
Path(sys.argv[3]).write_text('\\n'.join(leaves) + '\\n')
disc['leaf_count'] = len(leaves)
disc['leafset'] = sys.argv[3]
disc['all_leaves'] = True
disc['non_routable_leaves'] = sorted(NON_ROUTABLE_LEAVES & set(all_ids))
disc['countries_txt_leaf_count'] = len(all_ids)
Path(sys.argv[2]).write_text(json.dumps(disc) + '\\n')
print(f'world leafset {len(leaves)} routable leaves (excluded {disc[\"non_routable_leaves\"]}) -> {sys.argv[3]}')
PY
  export NAVI_MWM_LEAFSET=\"\$WORLD_LEAFSET\"
else
  \"\$PYTHON\" - \"\$WORK/meta/discovery.json\" \"\${NAVI_MWM_LEAFSET}\" <<'PY'
import json, sys
from pathlib import Path
disc_path, leafset_path = sys.argv[1:3]
disc = json.loads(Path(disc_path).read_text())
wanted = set()
for line in Path(leafset_path).read_text().splitlines():
    s = line.strip()
    if s and not s.startswith('#'):
        wanted.add(s)
missing = sorted(wanted - set(disc['leaves']))
if missing:
    raise SystemExit(f'leafset entries missing from countries.txt: {missing[:5]}')
disc['leaves'] = {k: v for k, v in disc['leaves'].items() if k in wanted}
disc['leaf_count'] = len(disc['leaves'])
disc['leafset'] = leafset_path
Path(disc_path).write_text(json.dumps(disc) + '\n')
print(f'leafset filtered to {len(wanted)} leaves')
PY
fi

export NAVI_MWM_HTTP_USER_AGENT=\"\${NAVI_MWM_HTTP_USER_AGENT:-navi-server-mwm/1.0 (+https://github.com/Supermagnum/navi-server)}\"
ATTR_JSON=\"\$WORK/attribution.json\"
\"\$PYTHON\" \"\${SCRIPT_DIR}/build-release-attribution.py\" \
  --discovery \"\$WORK/meta/discovery.json\" \
  --out-json \"\$ATTR_JSON\" \
  --out-md \"\$WORK/ATTRIBUTION.md\"

PARALLEL_ARGS=(
  --work \"\$WORK\"
  --discovery \"\$WORK/meta/discovery.json\"
  --dump-bin \"\$DUMP_BIN\"
  --sidecar-bin \"\$SIDECAR_BIN\"
  --resources-path \"\${NAVI_MWM_COMAPS_ROOT}/data\"
  --attribution \"\$ATTR_JSON\"
)
[[ -n \"\$LEAF_FILTER\" ]] && PARALLEL_ARGS+=(--leaf \"\$LEAF_FILTER\")
[[ \"\$LIMIT\" != \"0\" ]] && PARALLEL_ARGS+=(--limit \"\$LIMIT\")
[[ \"\$SKIP_ANNOTATE\" == \"1\" ]] && PARALLEL_ARGS+=(--skip-annotate)
[[ \"\$SKIP_ELEVATION\" == \"1\" ]] && PARALLEL_ARGS+=(--skip-elevation)
[[ -n \"\${NAVI_MWM_MAPTERHORN_ZOOM:-}\" && \"\${NAVI_MWM_MAPTERHORN_ZOOM}\" != \"0\" ]] && \
  PARALLEL_ARGS+=(--elev-zoom \"\${NAVI_MWM_MAPTERHORN_ZOOM}\")

# Next-release geometry-cache identity gate (cold vs warm data sections).
# Default on; set NAVI_MWM_CACHE_IDENTITY_GATE=0 to skip.
if [[ \"\${NAVI_MWM_CACHE_IDENTITY_GATE:-1}\" != \"0\" ]]; then
  mwm_log \"cache identity gate starting\"
  GATE_ARGS=(
    --work \"\$WORK\"
    --discovery \"\$WORK/meta/discovery.json\"
    --dump-bin \"\$DUMP_BIN\"
    --sidecar-bin \"\$SIDECAR_BIN\"
    --resources-path \"\${NAVI_MWM_COMAPS_ROOT}/data\"
    --attribution \"\$ATTR_JSON\"
  )
  [[ -n \"\${NAVI_MWM_CACHE_IDENTITY_LEAVES:-}\" ]] && \
    GATE_ARGS+=(--leaves-file \"\${NAVI_MWM_CACHE_IDENTITY_LEAVES}\")
  \"\$PYTHON\" \"\${SCRIPT_DIR}/cache-identity-gate.py\" \"\${GATE_ARGS[@]}\" \\
    || mwm_die \"cache identity gate failed\"
  mwm_log \"cache identity gate passed\"
fi

mwm_log \"parallel leaf bake starting (lock held for whole run)\"
\"\$PYTHON\" \"\${SCRIPT_DIR}/run_parallel_leaves.py\" \"\${PARALLEL_ARGS[@]}\"

STOPPED_EARLY=\$(\"\$PYTHON\" - \"\$WORK/meta/run-summary.json\" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
print(\"1\" if p.is_file() and json.loads(p.read_text()).get(\"stopped_early\") else \"0\")
PY
)
if [[ \"\$STOPPED_EARLY\" == \"1\" ]]; then
  mwm_log \"parallel leaf bake stopped early (graceful stop) — skipping staging/validate/publish\"
  exit 0
fi

# Stage version dir for publish from bake sidecars/ by content (not count-only).
# Always wipe + re-copy so in-place rebakes (e.g. NR-only) are not left behind
# in a stale publish-staging that happened to match leaf count.
VERSION_DIR=\"\$WORK/publish-staging/\${VER}\"
rm -rf \"\$VERSION_DIR\"
mkdir -p \"\$VERSION_DIR\"
cp -a \"\$WORK/sidecars/\"*.navi-sidecar.v1.zst \"\$VERSION_DIR/\" 2>/dev/null || true
cp -a \"\$ATTR_JSON\" \"\$VERSION_DIR/attribution.json\"
cp -a \"\$WORK/ATTRIBUTION.md\" \"\$VERSION_DIR/ATTRIBUTION.md\"
cp -a \"\$WORK/meta/discovery.json\" \"\$VERSION_DIR/discovery.json\"
cp -a \"\$STATE\" \"\$VERSION_DIR/processed.json\"

if [[ \"\$SKIP_VALIDATE\" != \"1\" ]]; then
  # Ensure routes_builder_tool is in BUILD_DIR before route check (copy-from-SRC
  # preferred on live; navit-server cannot traverse haaken-scratch — pre-install
  # via /tmp/navi-mwm-install-routes-builder.sh).
  \"\${SCRIPT_DIR}/install-routes-builder-tool.sh\" >/dev/null || true
  \"\${SCRIPT_DIR}/validate-comaps-release.sh\" --version-dir \"\$VERSION_DIR\" --work-dir \"\$WORK\" || mwm_die \"validate failed\"
fi

# Region↔leaf migration + country_groups (catalog UI). Borders/extracts are
# read-only; outputs land in the version staging dir for publish-mwm.
# Under set -u: missing NAVI_MWM_REGION_MAP → WARN skip (same as missing borders).
# Live lag: build-region-mapping.py may be synced without lib/region_mapping.py —
# never ModuleNotFoundError the whole bake; WARN skip instead (or set
# NAVI_MWM_SKIP_REGION_MAP=1 / NAVI_VL_SKIP_REGION_MAP=1 to force skip).
# Region list: root published/current.json is a retired empty stub after .rkyv
# retirement — mwm_resolve_regions_json prefers .rkyv-retired + prior migration.
BORDERS=\"\${NAVI_MWM_BORDERS_DIR:-}\"
EXTRACTS=\"\${NAVI_MWM_EXTRACTS_DIR:-\${NAVI_EXTRACTS_DIR:-}}\"
REGION_MAP=\"\${NAVI_MWM_REGION_MAP:-}\"
SKIP_RMAP=\"\${NAVI_MWM_SKIP_REGION_MAP:-\${NAVI_VL_SKIP_REGION_MAP:-0}}\"
REGION_MAP_MOD=\"\${SCRIPT_DIR}/lib/region_mapping.py\"
REGIONS_JSON=\"\"
if REGIONS_JSON=\$(mwm_resolve_regions_json); then
  :
else
  REGIONS_JSON=\"\"
fi
COUNTRIES_TXT=\"\$WORK/meta/countries.txt\"
if [[ -z \"\$COUNTRIES_TXT\" || ! -f \"\$COUNTRIES_TXT\" ]]; then
  COUNTRIES_TXT=\"\$(find \"\$WORK\" -name countries.txt -type f | head -1)\"
fi
if [[ \"\$SKIP_RMAP\" == \"1\" ]]; then
  mwm_log \"WARN skip region mapping (NAVI_MWM_SKIP_REGION_MAP=1)\"
elif [[ ! -f \"\$REGION_MAP_MOD\" ]]; then
  mwm_log \"WARN skip region mapping (missing \$REGION_MAP_MOD — sync scripts/mwm/lib from scratch)\"
elif [[ -z \"\$REGIONS_JSON\" ]]; then
  mwm_log \"WARN skip region mapping (no usable regions JSON; set NAVI_MWM_REGIONS_JSON to .rkyv-retired/current.json or region-migration.json — not the retired published/current.json stub)\"
elif [[ -n \"\$BORDERS\" && -d \"\$BORDERS\" && -n \"\$EXTRACTS\" && -d \"\$EXTRACTS\" \
  && -n \"\$REGIONS_JSON\" && -f \"\$REGIONS_JSON\" \
  && -n \"\$REGION_MAP\" \
  && -n \"\$COUNTRIES_TXT\" && -f \"\$COUNTRIES_TXT\" ]]; then
  MAP_OUT=\"\$WORK/region-mapping\"
  mkdir -p \"\$MAP_OUT\"
  MAP_ARGS=()
  if [[ -f \"\$PUBLISH_ROOT/current.json\" ]]; then
    PREV_VER=\$(python3 -c \"import json,sys; print(json.load(open(sys.argv[1])).get('version') or '')\" \"\$PUBLISH_ROOT/current.json\" || true)
    if [[ -n \"\$PREV_VER\" && -f \"\$PUBLISH_ROOT/\$PREV_VER/region-migration.json\" ]]; then
      MAP_ARGS+=(--prev-migration \"\$PUBLISH_ROOT/\$PREV_VER/region-migration.json\")
    fi
  fi
  if [[ -f \"\$PUBLISH_ROOT/\$VER/catalog.json\" ]]; then
    MAP_ARGS+=(--catalog \"\$PUBLISH_ROOT/\$VER/catalog.json\")
  elif [[ -f \"\$PUBLISH_ROOT/current.json\" ]]; then
    MAP_ARGS+=(--catalog \"\$PUBLISH_ROOT/current.json\")
  fi
  if [[ -n \"\${NAVI_MWM_REGIONS_JSON:-}\" && \"\$REGIONS_JSON\" != \"\${NAVI_MWM_REGIONS_JSON}\" ]]; then
    mwm_log \"region list: NAVI_MWM_REGIONS_JSON unusable; using \$REGIONS_JSON\"
  else
    mwm_log \"region list: \$REGIONS_JSON\"
  fi
  mwm_log \"building region↔leaf mapping + country_groups\"
  \"\$PYTHON\" \"\${SCRIPT_DIR}/build-region-mapping.py\" \\
    --regions-json \"\$REGIONS_JSON\" \\
    --extracts-dir \"\$EXTRACTS\" \\
    --borders-dir \"\$BORDERS\" \\
    --countries-txt \"\$COUNTRIES_TXT\" \\
    --out-dir \"\$MAP_OUT\" \\
    --region-map-out \"\$REGION_MAP\" \\
    --comaps-release \"\$VER\" \\
    \"\${MAP_ARGS[@]}\" || mwm_die \"region mapping failed\"
  cp -a \"\$MAP_OUT/region-migration.json\" \"\$VERSION_DIR/\"
  cp -a \"\$MAP_OUT/country_groups.json\" \"\$VERSION_DIR/\"
  [[ -f \"\$MAP_OUT/region-migration-diff.json\" ]] && cp -a \"\$MAP_OUT/region-migration-diff.json\" \"\$VERSION_DIR/\"
else
  mwm_log \"WARN skip region mapping (set NAVI_MWM_BORDERS_DIR, NAVI_MWM_EXTRACTS_DIR, NAVI_MWM_REGIONS_JSON, NAVI_MWM_REGION_MAP)\"
fi

if [[ \"\$SKIP_PUBLISH\" != \"1\" ]]; then
  \"\${SCRIPT_DIR}/publish-mwm.sh\" --version-dir \"\$VERSION_DIR\" --publish-root \"\$PUBLISH_ROOT\" --sidecars-only
fi
echo \"DONE comaps-release version=\${VER} work=\${WORK} publish_root=\${PUBLISH_ROOT}\"
"
