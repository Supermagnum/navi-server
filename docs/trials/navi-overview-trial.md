# NaviOverview.mwm trial (Scandinavia)

Measurement-only. Live catalog, bake, and flags untouched. Scratch under
`/media/navi/haaken-scratch/navi-overview-trial/`.

Rounds: (1) vector dissolve; (2) naive raster 250/500; (3) coverage-fraction
raster 125/250 m with water punch-out; (4) tiled burn for 16 GiB, clearings,
skipped-geom audit, contour renders.

## Recommendation (Round 4)

**Ship candidate: 250 m cell, coverage threshold 0.5, fine burn 50 m, tiled,
water punch, clearings subtracted.**

| Why | Detail |
|---|---|
| Memory | Tiled 1° burn + aggregate under `systemd-run MemoryMax=16G` / 8 cores. Peak RSS **6.14 GiB** (50 m) / **6.22 GiB** (25 m). Untiled Round-3 needed ~21 GiB. |
| Vs untiled | Tiled **25 m** forest % **32.55** vs untiled **32.47** (Δ **+0.08 pp**, within 0.1). |
| Fine 50 vs 25 | Tiled 50 m **32.62** vs tiled 25 m **32.55** (Δ **+0.07 pp**, within 0.5). Prefer **50 m** (less RAM/disk/time). |
| Clearings | Non-forest landuse/natural punched before threshold. Dalarna **−1.48 pp**; Scandinavia **−0.03 pp**. |
| Size (geojson) | 50 m clear: ~20.4 MiB LC GeoJSON (similar to Round-3 ~19.9 MiB). |

**No-go:** Round-1 vector; Round-2 any-touch; untiled Scandinavia fine memmap on 16 GiB hosts. Prefer **per-region packs**. Tint still deferred. Drop 125 m.

## Round-4 method

1. **Tiled burn** (`scripts/landcover_tiled.py`): 1° tiles, ≥10 output-cell overlap,
   disk-backed LRU (4–6 tiles). Never allocates a Scandinavia-wide fine grid.
2. Aggregate **core-only** into a global coarse mosaic; sieve/fill/polygonise globally.
3. **Fine 50 m vs 25 m** at cell 250 / thresh 0.5; both capped at 16G / 8 cores.
4. **Clearings**: tags-filter farmland/meadow/residential/… from Geofabrik extracts;
   burn as clear mask; zero landcover under clear before aggregate (`--clear-only`).
5. **Skipped geom**: dump OSM id / tags / envelope km²; way-polygonize large forest relations.
6. **Contours**: Jotunheimen + oslo_west at z7 (`step_1000`) and z9 (`step_1000`+`step_100`).

Driver: `scripts/trial-round4.sh`.

## Round-4 results

### Memory (capped)

| Run | Peak RSS | Wall (approx) | Forest % assigned |
|---|---:|---:|---:|
| Untiled Round-3 25 m | ~21.2 GiB | 1:08 burn + agg | **32.47** |
| Tiled 50 m | **6.14 GiB** | ~1:42 | **32.62** |
| Tiled 25 m | **6.22 GiB** | ~2:40 | **32.55** |
| Tiled 50 m + clearings | **2.92 GiB** (clear-only) | ~1:05 | **32.59** |

Proof: `systemd-run --user --scope -p MemoryMax=16G -p CPUQuota=800%` + `taskset -c 0-7`.

### Fine compare

| | Forest % | Δ vs untiled | Δ vs tiled 25 |
|---|---:|---:|---:|
| Untiled 25 m | 32.47 | — | — |
| Tiled 25 m | 32.55 | **+0.08** | — |
| Tiled 50 m | 32.62 | +0.15 | **+0.07** |

→ Prefer **50 m**. Machine-readable: `round4/fine_compare.json`.

### Clearings (forest % of land)

| Viewport | Base (tiled 50) | + clearings | Δ pp |
|---|---:|---:|---:|
| oslo_west | 68.79 | 68.53 | **−0.26** |
| jotunheimen | 5.92 | 5.92 | 0.00 |
| sweden_dalarna | 85.72 | 84.24 | **−1.48** |
| Scandinavia | 32.62 | 32.59 | **−0.03** |

Dalarna (~15.0 E / 61.0 N) was the motivating case: farmland/meadow on large forest
multipolygons now punched before thresholding.

### Skipped geometries (18 landcover + 3 water)

Envelope area from `osmium getid` node spans (not true polygon area). Full dump:
`round4/skipped/landcover_skipped.json`, `water_skipped.json`.

**Landcover (18)** — sorted by envelope km²:

| OSM | Class | ~km² | Tags (abbrev) | Bounds |
|---|---|---:|---|---|
| r/20446290 | wetland | 48.9 | natural=wetland,tidalflat | 19.23,69.22–19.35,69.31 |
| r/21303864 | bare_rock | 17.8 | natural=bare_rock | 19.84,69.49–19.95,69.52 |
| r/9835457 | forest | 10.3 | natural=wood | 6.00,61.90–6.05,61.94 |
| r/16382999 | forest | 6.1 | natural=wood | 8.05,58.15–8.10,58.17 |
| r/21530867 | forest | 2.3 | landuse=forest | 21.85,65.69–21.89,65.70 |
| r/5573342 | wetland | 2.3 | wetland=bog | 12.08,67.52–12.12,67.53 |
| r/16382865 | forest | 2.2 | natural=wood | 8.06,58.12–8.08,58.13 |
| r/21529787 | forest | 0.84 | landuse=forest | 21.89,65.68–21.91,65.69 |
| r/21083248 | scrub | 0.55 | natural=scrub | 22.74,66.36–22.76,66.37 |
| r/21038761 | wetland | 0.40 | wetland=marsh | 22.72,66.37–22.73,66.38 |
| r/21595158 | forest | 0.26 | natural=wood | 17.28,62.38–17.28,62.39 |
| r/21067557 | wetland | 0.25 | wetland=fen | 22.35,66.46–22.37,66.47 |
| r/21078207 | wetland | 0.21 | wetland=swamp | 22.90,66.29–22.90,66.29 |
| r/21818063 | scrub | 0.20 | natural=scrub | 25.15,60.22–25.16,60.23 |
| r/16160127 | wetland | 0.10 | natural=wetland | 22.90,66.36–22.91,66.36 |
| r/14208055 | wetland | 0.07 | name=Kamlungemyran | 22.65,65.81–22.65,65.81 |
| r/4829378 | forest | 0.05 | natural=wood | 5.24,60.25–5.24,60.25 |
| r/11849205 | wetland | 0.02 | wetland=bog | 7.50,58.80–7.50,58.80 |

**Water (3)** — all in Sweden extract:

| OSM | ~km² | Tags |
|---|---:|---|
| r/21083250 | 0.30 | natural=water |
| r/21139317 | 0.03 | Liehittäjäjärvi lake |
| r/4462419 | 0.01 | Laitamaanjärvi lake |

**Forest fixes:** relations with envelope ≥5 km² (`r/9835457`, `r/16382999`) repaired via
member-way polygonize. True areas **0.14 km²** and **0.89 km²** (below 1 km² sieve) —
fixed GeoJSON under `round4/skipped/fixed/`; not material at overview scale.

### Contour renders

| File | Content |
|---|---|
| `jotunheimen_z7_contours.png` | Overview + `step_1000` |
| `jotunheimen_z9_contours.png` | Overview + `step_1000` / `step_100` |
| `oslo_west_z7_contours.png` | Overview + `step_1000` |
| `oslo_west_z9_contours.png` | Overview + `step_1000` / `step_100` |

Under `round4/renders/` and `docs/trials/navi-overview-renders/`. Overview layer =
tiled 50 m + clearings.

## Round-3 (accepted baseline)

**250 m @ 0.5** chosen; 125 m dropped. Untiled fine 25 m peak ~21 GiB.

| Viewport | Leaf forest % | Round-3 250@0.5 |
|---|---:|---:|
| oslo_west | 67.93 | 68.5 (Δ +0.5) |
| jotunheimen | 8.61 | — |
| sweden_dalarna | 75.59 | — |
| Scandinavia | 30.04 (fine) | 32.47 (Δ +2.4) |

Full Round-3 variant table and draw-priority notes retained in git history / prior
section below.

## Round-3 method (summary)

1. Burn each class at **25 m**, `all_touched=False`, onto a fine memmap.
2. Aggregate by mean coverage; assign if coverage ≥ threshold.
3. OSM water punch; never fill into water.
4. Per-class sieve; hole-fill capped at 2 morphological iterations.

## Round-2 review (why Round 3)

Oslo-west PNG review: vector tile-box cuts at 0.5°; raster any-touch over-forest;
Tyrifjorden filled without water punch. Vector dropped.

## Round-1 / Round-2 highlights

- Vector full Scandinavia: **8.4 MiB**; dissolve peak ~9.3 GiB.
- Round-2 raster500 LC-only: **0.35 MiB**; Europe-North regional: **1.47 MiB**.
- Overlay `drules_proto.bin` z7/z9 clone is generator-only.
- Tint deferred.

## Draw priority (pinned drules)

| Type | Area priority (z≤12) |
|---|---:|
| `landuse-forest` | **-1940** |
| `natural-water` / `natural-water-lake` | **-980** |

Water beats forest if the client sorts area features by priority. Round-3/4 punch
lakes out of landcover regardless.

## Artifacts

| Path | Role |
|---|---|
| `round4/tiles_f50/` | 50 m fine tile arrays |
| `round4/tiles_f25/` | 25 m fine tile arrays |
| `round4/tiles_f50_clear/` | 50 m + clearing masks |
| `round4/raster/r250_t0p5_f{25,50}*.geojson` | Outputs |
| `round4/fine_compare.json` | 50 vs 25 vs untiled |
| `round4/clearing_deltas.json` | Window forest-% deltas |
| `round4/skipped/` | 18+3 skipped list + forest fixes |
| `round4/renders/*_contours.png` | Contour overlays |
| `round4/rss.json` | Peak RSS by step |
| `round3/` | Untiled baseline (accepted) |
| `scripts/landcover_tiled.py` | Tiled pipeline |
| `scripts/trial-round4.sh` | Driver |

Operator install: `/tmp/navi-overview-install-trial.sh` onto `trial/navi-overview`.
