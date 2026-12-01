#!/usr/bin/env bash
# Round-4: tiled 16G landcover, 50 vs 25 fine, clearings, skipped list, contour renders.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "${SCRIPT_DIR}/lib.sh"
overview_defaults

: "${OVERVIEW_PY_RASTER:=/media/navi/haaken-scratch/navi-overview/.venv-raster/bin/python}"
: "${OVERVIEW_EXTRACTS:=/media/navi/haaken-scratch/comaps-feasibility/inputs/geofabrik}"
R4="${OVERVIEW_SCRATCH}/round4"
R3="${OVERVIEW_SCRATCH}/round3"
mkdir -p "$R4"/{metrics,tiles_f50,tiles_f25,tiles_f50_clear,clear,skipped,raster,renders,out,water}

CMD="${1:-all}"
shift || true

measure() {
  local name="$1"; shift
  local dir="${R4}/metrics/${name}"
  mkdir -p "$dir"
  overview_log "r4 ${name}: $*"
  set +e
  overview_nice /usr/bin/time -v -o "${dir}/time.txt" "$@" >"${dir}/log.txt" 2>&1
  local rc=$?
  set -e
  echo "$rc" >"${dir}/exit.txt"
  [[ "$rc" -eq 0 ]] || { overview_log "r4 ${name} FAILED"; tail -n 80 "${dir}/log.txt" || true; return "$rc"; }
  overview_log "r4 ${name} OK"
}

capped() {
  local name="$1"; shift
  local dir="${R4}/metrics/${name}"
  mkdir -p "$dir"
  overview_log "r4 capped16G ${name}"
  set +e
  systemd-run --user --scope -p MemoryMax=16G -p CPUQuota=800% \
    /usr/bin/time -v -o "${dir}/time.txt" \
    taskset -c 0-7 nice -n 15 ionice -c 3 "$@" >"${dir}/log.txt" 2>&1
  local rc=$?
  set -e
  echo "$rc" >"${dir}/exit.txt"
  [[ "$rc" -eq 0 ]] || { overview_log "capped FAILED"; tail -n 80 "${dir}/log.txt" || true; return "$rc"; }
  overview_log "r4 capped16G ${name} OK"
}

peak_rss_gib() {
  local f="$1"
  awk -F: '/Maximum resident set size/ {gsub(/ /,"",$2); printf "%.2f", $2/1024/1024}' "$f"
}

PBF_ARGS=()
while read -r p; do PBF_ARGS+=(--pbf "$p"); done <"${OVERVIEW_SCRATCH}/filter/list.txt"
WATER_JSON="${R3}/water/scandinavia-water.geojson"
LAND="${OVERVIEW_SCRATCH}/ne_10m_land.geojson"
UNTILED_PCT=32.47

extract_clear() {
  mkdir -p "${R4}/clear"
  local tags=(
    nwr/landuse=farmland nwr/landuse=meadow nwr/landuse=orchard nwr/landuse=vineyard
    nwr/landuse=grass nwr/landuse=residential nwr/landuse=industrial nwr/landuse=commercial
    nwr/landuse=retail nwr/landuse=construction nwr/landuse=brownfield nwr/landuse=cemetery
    nwr/landuse=quarry nwr/landuse=landfill nwr/landuse=recreation_ground nwr/landuse=village_green
    nwr/landuse=allotments nwr/landuse=farmyard nwr/landuse=logging nwr/landuse=clearcut
    nwr/natural=grassland nwr/natural=sand nwr/natural=beach nwr/natural=mud
    nwr/natural=scree nwr/natural=shingle
  )
  for c in norway sweden finland denmark; do
    local src="${OVERVIEW_EXTRACTS}/${c}-latest.osm.pbf"
    local dst="${R4}/clear/${c}-clear.osm.pbf"
    if [[ ! -s "$dst" ]]; then
      measure "tags_filter_clear_${c}" osmium tags-filter "$src" "${tags[@]}" -o "$dst" --overwrite
    fi
  done
}

dump_skipped() {
  measure dump_skipped_lc "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/dump_skipped.py" \
    --mode landcover \
    "${PBF_ARGS[@]}" \
    --out-jsonl "${R4}/skipped/landcover_skipped.jsonl" \
    --out-summary "${R4}/skipped/landcover_skipped.json"
  local wargs=()
  for c in norway sweden finland denmark; do
    wargs+=(--pbf "${R3}/water/${c}-water.osm.pbf")
  done
  measure dump_skipped_water "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/dump_skipped.py" \
    --mode water \
    "${wargs[@]}" \
    --out-jsonl "${R4}/skipped/water_skipped.jsonl" \
    --out-summary "${R4}/skipped/water_skipped.json"
}

# Prefer 50 m fine if within 0.5 pp of 25 m on Scandinavia forest %.
run_fine_compare() {
  local common=(
    --bbox "$OVERVIEW_BBOX"
    --cell-m 250
    --threshold 0.5
    --tile-deg 1.0
    --overlap-cells 10
    --align-factor 10
    --land "$LAND"
    --water-geojson "$WATER_JSON"
    --workers 4
    --lru 6
    "${PBF_ARGS[@]}"
  )

  # 50 m first (cheaper), capped
  capped tiled_f50_burn "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/landcover_tiled.py" \
    "${common[@]}" \
    --fine-m 50 \
    --align-factor 5 \
    --tile-dir "${R4}/tiles_f50" \
    --out-json "${R4}/raster/r250_t0p5_f50.geojson" \
    --stats "${R4}/raster/r250_t0p5_f50-stats.json" \
    --skipped-log "${R4}/skipped/tiled_f50_skipped.jsonl"

  # 25 m reference (also capped) — only core tiles if 50 m already proves match; still need both for 0.5 pp check
  capped tiled_f25_burn "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/landcover_tiled.py" \
    "${common[@]}" \
    --fine-m 25 \
    --align-factor 10 \
    --tile-dir "${R4}/tiles_f25" \
    --out-json "${R4}/raster/r250_t0p5_f25.geojson" \
    --stats "${R4}/raster/r250_t0p5_f25-stats.json" \
    --skipped-log "${R4}/skipped/tiled_f25_skipped.jsonl"

  "$OVERVIEW_PY_RASTER" - <<'PY'
import json
from pathlib import Path
r4 = Path("/media/navi/haaken-scratch/navi-overview-trial/round4/raster")
untiled = 32.47
s50 = json.loads((r4/"r250_t0p5_f50-stats.json").read_text())
s25 = json.loads((r4/"r250_t0p5_f25-stats.json").read_text())
p50 = s50["forest_pct_assigned_of_land"]
p25 = s25["forest_pct_assigned_of_land"]
d_vs_untiled_50 = abs(p50 - untiled)
d_vs_untiled_25 = abs(p25 - untiled)
d_50_25 = abs(p50 - p25)
choice = "50" if d_50_25 <= 0.5 else "25"
out = {
  "untiled_r250_t0p5": untiled,
  "tiled_f50": p50,
  "tiled_f25": p25,
  "delta_f50_vs_untiled_pp": round(p50 - untiled, 3),
  "delta_f25_vs_untiled_pp": round(p25 - untiled, 3),
  "delta_f50_vs_f25_pp": round(p50 - p25, 3),
  "match_untiled_within_0p1": bool(d_vs_untiled_50 <= 0.1 or d_vs_untiled_25 <= 0.1),
  "prefer_fine_m": int(choice),
  "reason": "50m within 0.5pp of 25m" if choice == "50" else "50m differs >0.5pp from 25m; keep 25m",
}
Path("/media/navi/haaken-scratch/navi-overview-trial/round4/fine_compare.json").write_text(json.dumps(out, indent=2)+"\n")
print(json.dumps(out, indent=2))
PY
}

run_clearings() {
  extract_clear
  local fine
  fine="$(python3 -c 'import json;print(json.load(open("/media/navi/haaken-scratch/navi-overview-trial/round4/fine_compare.json"))["prefer_fine_m"])')"
  local align=5
  [[ "$fine" == "25" ]] && align=10
  local clear_args=()
  for c in norway sweden finland denmark; do
    clear_args+=(--clear-pbf "${R4}/clear/${c}-clear.osm.pbf")
  done
  capped tiled_clear_f${fine} "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/landcover_tiled.py" \
    --bbox "$OVERVIEW_BBOX" \
    --cell-m 250 \
    --fine-m "$fine" \
    --threshold 0.5 \
    --tile-deg 1.0 \
    --overlap-cells 10 \
    --align-factor "$align" \
    --land "$LAND" \
    --water-geojson "$WATER_JSON" \
    --workers 4 \
    --lru 6 \
    "${PBF_ARGS[@]}" \
    "${clear_args[@]}" \
    --tile-dir "${R4}/tiles_f${fine}_clear" \
    --out-json "${R4}/raster/r250_t0p5_f${fine}_clear.geojson" \
    --stats "${R4}/raster/r250_t0p5_f${fine}_clear-stats.json" \
    --skipped-log "${R4}/skipped/tiled_clear_skipped.jsonl"

  # forest % deltas for 3 windows + scandi
  measure forest_pct_clear "$OVERVIEW_PY_RASTER" - <<PY
import json
from pathlib import Path
import subprocess, sys
py = "${OVERVIEW_PY_RASTER}"
script = "${SCRIPT_DIR}/forest_pct.py"
r4 = Path("${R4}")
base = r4 / "raster" / "r250_t0p5_f${fine}.geojson"
cleared = r4 / "raster" / "r250_t0p5_f${fine}_clear.geojson"
# if base missing (chose other fine), use preferred without clear from fine_compare path
if not base.is_file():
    base = r4 / "raster" / f"r250_t0p5_f${fine}.geojson"
land = Path("${LAND}")
water_dir = Path("${R3}/water")
views = {
  "oslo_west": "10.2,59.7,11.0,60.2",
  "jotunheimen": "8.5,61.4,9.0,61.6",
  "sweden_dalarna": "14.5,60.5,15.5,61.5",
}
rows = {}
for label, bbox in views.items():
    wclip = water_dir / f"{label}-water.geojson"
    for tag, path in (("base", base), ("clear", cleared)):
        if not path.is_file():
            continue
        out = subprocess.check_output([
            py, script,
            "--landcover", str(path),
            "--land", str(land),
            "--water", str(wclip) if wclip.is_file() else str(water_dir/"scandinavia-water.geojson"),
            "--bbox", bbox,
            "--label", f"{label}_{tag}",
        ], text=True)
        rows.setdefault(label, {})[tag] = json.loads(out)
# scandi from stats files
sb = json.loads((r4/"raster"/f"r250_t0p5_f${fine}-stats.json").read_text())
sc = json.loads((r4/"raster"/f"r250_t0p5_f${fine}_clear-stats.json").read_text())
rows["scandinavia"] = {
  "base": {"forest_pct_of_land": sb["forest_pct_assigned_of_land"]},
  "clear": {"forest_pct_of_land": sc["forest_pct_assigned_of_land"]},
}
delta = {}
for k, v in rows.items():
    b = v.get("base", {}).get("forest_pct_of_land") or v.get("base", {}).get("forest_pct")
    c = v.get("clear", {}).get("forest_pct_of_land") or v.get("clear", {}).get("forest_pct")
    # forest_pct.py prints forest_pct_of_land key — inspect
    if b is None:
        b = v.get("base", {}).get("forest_pct_assigned_of_land")
    if c is None:
        c = v.get("clear", {}).get("forest_pct_assigned_of_land")
    delta[k] = {"base": b, "clear": c, "delta_pp": None if b is None or c is None else round(c - b, 3)}
(r4/"clearing_deltas.json").write_text(json.dumps({"fine_m": ${fine}, "rows": rows, "delta": delta}, indent=2)+"\n")
print(json.dumps(delta, indent=2))
PY
}

fix_large_forest() {
  # If any skipped landcover row is a large forest relation, try osmium getid + re-assemble via outer rings.
  "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/fix_skipped_forest.py" \
    --skipped "${R4}/skipped/landcover_skipped.json" \
    --extracts "$OVERVIEW_EXTRACTS" \
    --out-dir "${R4}/skipped/fixed" \
    --min-km2 5.0 || true
}

contour_renders() {
  local fine
  fine="$(python3 -c 'import json;print(json.load(open("/media/navi/haaken-scratch/navi-overview-trial/round4/fine_compare.json"))["prefer_fine_m"])')"
  local overview="${R4}/raster/r250_t0p5_f${fine}_clear.geojson"
  [[ -f "$overview" ]] || overview="${R4}/raster/r250_t0p5_f${fine}.geojson"
  [[ -f "$overview" ]] || overview="${R3}/raster/r250_t0p5.geojson"
  declare -A VIEWS=(
    [jotunheimen]="8.5,61.4,9.0,61.6"
    [oslo_west]="10.2,59.7,11.0,60.2"
  )
  for label in jotunheimen oslo_west; do
    measure "render_contours_${label}" "$OVERVIEW_PY_RASTER" "${SCRIPT_DIR}/render_contours.py" \
      --bbox "${VIEWS[$label]}" \
      --overview "$overview" \
      --contours "${OVERVIEW_SCRATCH}/contours.geojson" \
      --water "${R3}/water/${label}-water.geojson" \
      --land "$LAND" \
      --out-dir "${R4}/renders" \
      --label "$label"
  done
  mkdir -p "${OVERVIEW_ROOT:-/media/navi/haaken-scratch/navi-overview}/docs/trials/navi-overview-renders"
  cp -a "${R4}/renders/"*.png "${OVERVIEW_ROOT:-/media/navi/haaken-scratch/navi-overview}/docs/trials/navi-overview-renders/" 2>/dev/null || true
}

write_rss_note() {
  "$OVERVIEW_PY_RASTER" - <<'PY'
import json, re
from pathlib import Path
r4 = Path("/media/navi/haaken-scratch/navi-overview-trial/round4/metrics")
out = {}
for d in sorted(r4.iterdir()):
    tf = d / "time.txt"
    if not tf.is_file():
        continue
    text = tf.read_text(errors="replace")
    m = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", text)
    if m:
        out[d.name] = {"peak_rss_gib": round(int(m.group(1))/1024/1024, 2)}
(Path("/media/navi/haaken-scratch/navi-overview-trial/round4")/"rss.json").write_text(json.dumps(out, indent=2)+"\n")
print(json.dumps(out, indent=2))
PY
}

case "$CMD" in
  all)
    dump_skipped
    extract_clear
    run_fine_compare
    run_clearings
    fix_large_forest
    contour_renders
    write_rss_note
    ;;
  skipped) dump_skipped ;;
  clear-extract) extract_clear ;;
  fine) run_fine_compare ;;
  clearings) run_clearings ;;
  fix) fix_large_forest ;;
  contours) contour_renders ;;
  rss) write_rss_note ;;
  *) overview_die "unknown cmd $CMD" ;;
esac
