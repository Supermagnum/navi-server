# NaviOverview production (Scandinavia rollout)

Branch: `feat/navi-overview` (from trial). Flag **off by default**
(`NAVI_MWM_OVERVIEW=0`). Publish via `/tmp/navi-overview-publish-scandi.sh`.

## Settings (Round 4 approved)

Raster landcover, 250 m cells, threshold 0.5, 50 m fine, 1° tiled burn, water
punched, clearings subtracted. Contours: `step_1000` from z7, `step_100`
(200 m) from z9, Mapterhorn ~6″.

## Grouping

**One `NaviOverview-<Leaf>.mwm` per CoMaps downloadable leaf** (35 Scandinavian
leaves). No further grouping — CoMaps already macro-groups Swedish counties;
packs must match what the client downloads. See `scripts/mwm/overview/grouping.json`.

Clip: **exact polygon intersection** (no centroid). Border verify Norway_Hedmark /
Sweden_Bergslagen: no duplicate area, no gap with one or both files loaded.

## MWM sizes (final settings)

| Pack | Bytes | MiB |
|---|---:|---:|
| Scandinavia mainland (single file) | 2 413 074 | **2.30** |
| Sum of 35 leaf packs | 2 515 656 | **2.40** |
| Largest leaf (Sweden_Norra Sverige) | 390 304 | 0.37 |
| Cap | 10 485 760 | 10 |

No leaf hit the size guard; none dropped z9 contours.

## Bake time / RSS

| Step | Wall | Peak RSS |
|---|---:|---:|
| Round-4 tiled 50 m Scandi burn (capped 16G) | ~1.7 h | 6.14 GiB |
| 35 leaf MWM builds (pool 3) | **~5.5 min** | ~1.2 GiB clip / 2.3 GiB o5m |
| Per leaf (avg) | ~9.5 s | — |

**Worldwide first-build estimate:** ~**29 h** (15× Scandi landcover burn + per-leaf
MWM gen for ~1161 leaves). Monthly run within an OSM snapshot epoch: hardlink
reuse (~instant). On epoch bump with cached LC/contours: ~9.5 s/leaf.

## content_id

Inputs: CoMaps pin SHA, `classificator.txt`, generator-only drules overlay,
`world_area_gate.patch`, pipeline params, Mapterhorn dataset id, OSM snapshot
epoch (default monthly). **Not** weekly Geofabrik extract checksums.

## Live publish

```bash
# as navit-server
bash /tmp/navi-overview-publish-scandi.sh
```

Proves sidecars stay byte-identical; writes `overviews[]` into
`published/mwm/{ver}/catalog.json` + `current.json`, checksums, ATTRIBUTION.

Artifacts under `/media/navi/haaken-scratch/navi-overview-trial/production/`.
