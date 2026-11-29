# Operator guide — CoMaps-release MWM sidecar pipeline

Scratch-first. Default **`NAVI_MWM_ENABLED=0`**. Live bake stays off until
`/tmp/navi-mwm-apply.sh` (or equivalent) is reviewed.

Does **not** touch live `.rkyv` `published/current.json` or `published/packs/`.
Shares `pack-pipeline.lock` with the `.rkyv` pipeline — never run MWM bake while
that lock is held.

**`.rkyv` status (retired on media):** weekly bake and daily scrub timers are
disabled; `published/packs/` is empty; root `published/current.json` is a
retired stub (`navi-rkyv-catalog-retired/1`) pointing at `/mwm/current.json`.
`published/.navi-rkyv-frozen` records permanent disablement. The former pack
tree lives on **`/media/navi-server-backup/published/packs`** (~**654 GiB**).
MWM schedule guard pauses around Monday **00:00 UTC** **only while**
`navi-pack-bake.timer` is enabled (or `NAVI_MWM_RKYV_BAKE_TIMER_ENABLED=1`).
When the timer is disabled or `published/.navi-rkyv-frozen` exists, the Monday
pause is skipped.

Retirement procedure (already applied on media):
[client-migration-from-rkyv.md](client-migration-from-rkyv.md#step-8--retire-rkyv-packs-server-later--deliberate).

**Region mapping (each CoMaps release):** when `NAVI_MWM_BORDERS_DIR`,
`NAVI_MWM_EXTRACTS_DIR`, and `NAVI_MWM_REGIONS_JSON` are set, the bake runs
`build-region-mapping.py` (read-only polys) and publish attaches
`region-migration.json`, `country_groups.json`, and catalog fields
`country_groups` / `region_migration_url` / `display_name_overrides`. Diff vs
the previous release’s migration is written as `region-migration-diff.json`.
Operator detail (generator, thresholds, live `/tmp` publish, ZFS dataset):
[region-mapping.md](region-mapping.md).

Deliberate `.rkyv` bake while frozen needs `NAVI_RKYV_ALLOW_FROZEN=1` /
`--allow-frozen` (not the default production path).

---

## Modes

| `NAVI_MWM_MODE` | Purpose |
|-----------------|---------|
| **`comaps-release`** (default) | Discover CoMaps planet release; download leaves; bake sectioned NVSC sidecars; publish sidecars + catalog v2. **Production path.** |
| `generate` | Nordic CoMaps **generator** leaf bake. **Test-only.** Not used for client catalog v2. |

Stale spike designs (generator-first as default, flat spike2 sidecar as the
client format, midpoint PBF bind, HGT conversion for comaps-release) are
**retired**. Elevation for comaps-release samples **Mapterhorn Terrarium tiles**
directly (`build-elevation-overrides.py`); `NAVI_MWM_HGT_CACHE` remains only for
generate-mode / legacy tools.

---

## Config keys (env)

Defaults from `scripts/mwm/lib/common.sh` / `config/mwm/measured-peaks.json`.

| Variable | Default | Meaning |
|----------|---------|---------|
| `NAVI_MWM_ENABLED` | `0` | Must be `1` for timer bake (or pass `--force` scratch) |
| `NAVI_MWM_MODE` | `comaps-release` | See above |
| `NAVI_MWM_COMAPS_ROOT` | `{repo}/data/mwm/comaps` | CoMaps checkout or resources tree (`data/` for dump) |
| `NAVI_MWM_BUILD_DIR` | `{repo}/data/mwm/omim-build-release` | Holds `dump_mwm_roads` + `routes_builder_tool` (route-check required on production) |
| `NAVI_MWM_ROUTES_BUILDER_SRC` | (unset; operator default under scratch) | Prebuilt `routes_builder_tool` copied into `BUILD_DIR` |
| `NAVI_MWM_MAPS_BUILD` | `{repo}/data/mwm/maps_build` | Download / work tree for comaps-release |
| `NAVI_MWM_PUBLISHED_ROOT` | `{repo}/data/published/mwm` | Sidecar publish root |
| `NAVI_MWM_LOCK` | `{repo}/data/state/pack-pipeline.lock` | Shared flock |
| `NAVI_MWM_LEAFSET` | `config/mwm/leafsets/nordic.txt` | Leaf list (ignored if `ALL_LEAVES=1`) |
| `NAVI_MWM_ALL_LEAVES` | `0` | `1` = world (ordered Nordic→Europe→world) |
| `NAVI_MWM_MAPTERHORN_CACHE` | `{repo}/data/elevation/mapterhorn-cache` | **Persistent** tile cache (survives releases) |
| `NAVI_MWM_MAPTERHORN_CACHE_MAX_BYTES` | `58755104232` (54.72 GiB) | mtime-LRU eviction cap (261105 world measured 45.60 GiB + 20%) |
| `NAVI_MWM_MAPTERHORN_ZOOM` | `12` | Terrarium zoom |
| `NAVI_MWM_ELEV_THRESHOLD_M` | `2` | Override when \|Δ\| exceeds this |
| `NAVI_MWM_PROCESS_CONCURRENCY` | `0` (auto) | `0` → from RAM + per-stage peaks; override with explicit int |
| `NAVI_MWM_PER_LEAF_GIB` | empty | Optional single-value override; empty uses `stage_peaks_gib` |
| `NAVI_MWM_RAM_HEADROOM_GIB` | `16` | Reserved when deriving concurrency |
| `NAVI_MWM_ANNOTATE_CONCURRENCY` | `2` | Semaphore cap on concurrent wetland annotate stages |
| `NAVI_MWM_VEHICLE_LIMITS_PBF` | (unset) | Geofabrik / region `.osm.pbf` for `vehicle_limits` annotate |
| `NAVI_MWM_VEHICLE_LIMITS_PBF_DIR` | (unset) | Dir of `{Country}*.osm.pbf`; leaf prefix picks the file |
| `NAVI_MWM_PLANET_PBF` | (unset) | Fallback PBF when the vehicle-limits paths above are unset |
| `NAVI_MWM_NAMED_ROUTES_PBF` | (unset) | Filtered OSM routes `.osm.pbf` for `named_routes` (NR01); omit → section absent. When set, must be ≥`NAVI_MWM_NAMED_ROUTES_MIN_BYTES` (default 1000000) or bake aborts |
| `NAVI_MWM_NAMED_ROUTES_MIN_BYTES` | `1000000` | Refuse tiny/empty NR PBFs (broken dedupe) |
| `NAVI_PLACE_SOURCE_BIN` | `{repo}/target/release/place-source-points` | Binary for `export-named-routes` (also used by `.rkyv` place-source bake) |
| `NAVI_MWM_TILE_FETCH_CONCURRENCY` | `16` | Per-leaf concurrent Mapterhorn HTTP tile fetches |
| `NAVI_MWM_TILE_MEM_CACHE` | `4096` | Decoded RGB tile LRU capacity per worker |
| `NAVI_MWM_PREFETCH_DISK_BUDGET_GIB` | `20` | Disk budget for prefetched MWMs in `tmp/_downloads` |
| `NAVI_MWM_DOWNLOAD_CONCURRENCY` | `2` | Parallel MWM HTTP downloads |
| `NAVI_MWM_SCHEDULE_GUARD` | `1` | Pause around weekly `.rkyv` bake when that timer is active |
| `NAVI_MWM_RKYV_BAKE_TIMER_ENABLED` | (auto) | `0`/`1` override; else frozen marker / `systemctl is-enabled navi-pack-bake.timer` |
| `NAVI_MWM_WEEKLY_BAKE_WEEKDAY` | `0` | UTC weekday of weekly bake (`0`=Mon) |
| `NAVI_MWM_WEEKLY_BAKE_UTC` | `00:00` | UTC `HH:MM` of weekly bake |
| `NAVI_MWM_PAUSE_BEFORE_HOURS` | `6` | Hours before weekly bake to pause starting new leaves |
| `NAVI_MWM_PAUSE_AFTER_HOURS` | `6` | Hours after weekly bake start until pause window ends |
| `NAVI_MWM_MEASURED_PEAKS` | `config/mwm/measured-peaks.json` | Peak RSS source |
| `NAVI_MWM_METASERVER` | `https://cdn-us-1.comaps.app` | CoMaps metaserver |
| `NAVI_MWM_MAP_SERIES` | `2026.10.27` | maps.json series key |
| `NAVI_MWM_COMAPS_VERSION` | empty | Pin data-version; empty = latest |
| `NAVI_MWM_GRACE_DAYS` | `7` | Retain superseded releases |
| `NAVI_MWM_KEEP_RELEASES` | `2` | Retain count floor |
| `NAVI_MWM_HTTP_USER_AGENT` | `navi-server-mwm/1.0 (+…)` | Polite client |
| `NAVI_MWM_SKIP_ROUTE_CHECK` | `0` | `1` skips route validation (offline CI only). Normal path stages leaf MWMs from the CoMaps CDN, runs six gated car routes + foot wetland detour + informational routes, then deletes staged MWMs. |
| `NAVI_MWM_GEOMETRY_CACHE` | (unset) | Directory for lock-free per-leaf geometry-hash cache (`leaves/*.ghash`) |
| `NAVI_MWM_GEOMETRY_CACHE_ENABLE` | `1` when cache path set | Read geometry-hash cache during elevation/wetland bake |
| `NAVI_MWM_GEOMETRY_CACHE_WRITE` | `1` when cache path set | Write/update per-leaf `.ghash` after bake |
| `NAVI_MWM_CACHE_IDENTITY_GATE` | `1` | Before a full comaps-release bake, cold-vs-cache-hit identity on ~20 leaves (data sections). `0`/`false`/`off` skips |
| `NAVI_MWM_CACHE_IDENTITY_LEAVES` | (built-in ~20) | Optional leaf list file for the identity gate |
| `NAVI_MWM_ELEV_POLICY_VERSION` | `1` | `1` = uniform 2 m; `2` = Copernicus-only &lt;60°N uses 5 m (next release default) |
| `NAVI_MWM_REGION_MAP` | `config/mwm/catalog/region_leaf_mapping.json` | Region→leaf (migration) |
| `NAVI_MWM_DISPLAY_OVERRIDES` | `config/mwm/catalog/display_name_overrides.json` | Leaf display-name overrides |
| `NAVI_MWM_BORDERS_DIR` | empty | CoMaps `data/borders` (read-only; enables mapping step) |
| `NAVI_MWM_EXTRACTS_DIR` | `$NAVI_EXTRACTS_DIR` | Geofabrik `.poly` extracts (read-only) |
| `NAVI_MWM_REGIONS_JSON` | empty | Region list for mapping (prefer `.rkyv-retired/current.json`; auto-fallback; not the retired stub) |

Auto concurrency:

```
max(1, floor( (MemAvailable_GiB − RAM_HEADROOM_GIB) / PER_LEAF_GIB ))
```

On media (~41 GiB MemAvailable idle): **3**. Explicit
`NAVI_MWM_PROCESS_CONCURRENCY=N` wins.

### Named routes (optional NR01)

When `NAVI_MWM_NAMED_ROUTES_PBF` points at a routes extract, each leaf runs
`scripts/mwm/annotate-named-routes.py` (poly clip or bbox fallback) →
`place-source-points export-named-routes` → JSONL → sidecar bake. Without the
env var the `named_routes` section is **omitted** (same Option rule as
`vehicle_limits`). Catalog publishes `named_routes_coverage` from the leaf
report. Wire format and OSM kind list:
[sidecar-format.md](sidecar-format.md) §6.

Live wire-up: set `NAVI_MWM_NAMED_ROUTES_PBF` (and usually `NAVI_PLACE_SOURCE_BIN`)
in `/etc/navi/mwm.env`. Prefer a durable file under
`/media/navi/navi-server/data/mwm/inputs/planet-named-routes.osm.pbf` (readable by
`navit-server`). Refresh extracts with `scripts/mwm/build-named-routes-pbf.sh`
(osmium tags-filter → merge → sort; **no** OPL dedupe — rely on bbox_fallback
annotate when merged extracts still have duplicate object versions). Bake and
finish always stage publish from `work/<ver>/sidecars/` by content (wipe +
re-copy), never a count-only check against stale `publish-staging`.

### Disk: `.rkyv` (old) vs MWM sidecars (new)

CoMaps leaf `.mwm` files are **not** published by Navi (clients fetch those
from the CoMaps CDN); Navi only publishes NVSC sidecars + catalog.

**Live media (2026-11-24, Europe/Oslo)** — `.rkyv` packs **retired** from the
live pool; MWM is the sole map path.

| Tree | What | On disk (`du -sh`) | Notes |
|------|------|--------------------|-------|
| **MWM publish** | `data/published/mwm/` | **~4.2 GiB** | Releases `261105` + `261115` ≈ **2.1 GiB** each |
| **navi-server tree** | `/media/navi/navi-server` | **~187 GiB** | Includes elevation (~**127 GiB**), scratch, MWM work trees |
| **Elevation cache** | `data/elevation/` | **~127 GiB** | Copernicus + Mapterhorn cache + geometry-hash |
| **`.rkyv` packs (live)** | `data/published/packs/` | **empty** | `current.json` = retired stub |
| **`.rkyv` packs (backup)** | `/media/navi-server-backup/published/packs` | **~654 GiB** | Offline copy after retirement |

**Historical (freeze-era, 2026-11-15 — do not treat as live):** `.rkyv` packs
under `data/published/packs/` were ~**1.65–1.7 TiB** logical /
~**656 GiB** on disk (ZFS); one MWM world release ≈ **2.1 GiB**. Early VPS
envelope math also cited ~**331 GiB** published packs (pre-growth
measurement). Ratio then: MWM ≈ **1/800** of `.rkyv` logical / ≈ **1/300** on
disk.

**Host mounts (same day):** `/` **68 GiB** / **98 GiB** (26 GiB free);
`/media/navi` **362 GiB** / **955 GiB** (594 GiB free); backup pool
**654 GiB** / **1.6 TiB** (955 GiB free). `haaken-scratch` ≈ **149 GiB**
(dev only; `navi-server-mwm` ≈ **58 GiB**).

**Planning a new host**

| Path | Need roughly |
|------|----------------|
| **MWM-only production (current)** | **navi-server** tree ~**187 GiB** (elevation ~**127 GiB**) + planning ~**250 MB** voice/sound (well under **1 GiB** audio; **0 bytes** measured today) → still ~**187 GiB** on a **512 GB** VPS (~495 GiB usable) with ~**308 GiB** free (~**62%**) — comfortable |
| **Serving-only** (sidecars + catalog + repeater/DATEX + audio; bake + elevation on media) | on the order of **~15–20 GiB including OS** |
| Publish / migrate-mwm only | **~3–5 GiB** for sidecars + headroom (one release ≈ 2.1 GiB; keep 2 releases + grace); live tree with two releases ≈ **4.2 GiB** |
| Optional geometry-hash cache | up to **~13 GiB** (included in elevation tree above) |
| Mapterhorn tile cache | cap **54.72 GiB** (`NAVI_MWM_MAPTERHORN_CACHE_MAX_BYTES`; ~56 GiB on disk today) |
| migrate-mwm (no caches) | transfer **~2.1 GiB** per world release (+ `config/mwm`) |
| Historical: serve `.rkyv` + MWM | ≥ **~700 GiB** for published trees; prefer **≥ 2 TiB** — **not** required after retirement |
| Historical: migrate-server packs | ~**1.7 TiB** logical / ~**656 GiB** ZFS `.rkyv` (now on backup only) |

### Disk budget (bake host)

| Item | Budget / note |
|------|----------------|
| Pool | Size for MWM-era path above; leave headroom for scratch / downloads / ~**250 MB** voice planning |
| Mapterhorn cache default | **54.72 GiB** (`58755104232` B) — Nordic end ~8.5 GiB; 261105 world end 45.60 GiB (post-LRU) + 20% |
| World work tree | CoMaps MWMs deleted after each leaf; sidecars + stats remain |
| Publish | Sidecars only (~2.1 GiB per world release; Nordic much smaller) |

---

## Timers (systemd/)

| Unit | Role | User/Group |
|------|------|------------|
| `navi-mwm-check.timer` | Daily 04:15 — discover new CoMaps release; bake if enabled | (timer) |
| `navi-mwm-check.service` | Check + conditional bake | `navit-server` |
| `navi-mwm-bake.timer` | Legacy biweekly — **generate test-only** | (timer) |
| `navi-mwm-bake.service` | `NAVI_MWM_ENABLED=0` in unit; `EnvironmentFile=-/etc/navi/mwm.env` | `navit-server` |

Install only after apply review. Check timer may run with bake still gated by
`ENABLED=0`.

### Security model (service user)

MWM bake/check units run as the same dedicated system account as pack bake,
DATEX, and DDNS: **`navit-server`** (`NAVI_SERVICE_USER`, created by
`setup-server.sh --apply-service` / `--apply-mwm`).

| Topic | Guidance |
|-------|----------|
| UNIX account | Lowercase `navit-server` (not `Navi-server`). Linux usernames should stay `[a-z0-9_-]`; treat "Navi-server" as the display name only. |
| Owned dirs | `data/published/mwm`, `data/elevation/{mapterhorn-cache,geometry-hash-cache,hgt-mapterhorn}`, `data/state` (incl. `pack-pipeline.lock`), `data/scratch`, `data/logs`, `data/staging`, optional `.venv-mwm` |
| Publish parent | `data/published/` may stay shared with Apache/`www-data` for reads; the **mwm/** subtree must be writable by `navit-server` |
| Operator scratch | Paths under `/media/navi/haaken-scratch/…` stay operator-owned; do not recursively chown the whole scratch tree for systemd |
| Secrets | Unchanged: DATEX/Repeater secrets remain `root:navit-server` mode `0600` / dir `0750` where already documented |
| Override | `NAVI_SERVICE_USER=…` before `--apply-*` if the account name must differ (keep unit `User=` in sync) |
| `LimitNOFILE=65536` | Fd **ceiling** only — does not allocate RAM/CPU. Avoids EMFILE on parallel leaf/cache I/O (default soft limit is often ~1024). RAM remains gated by `MemoryMax=` on bake. |

`navi-mwm-check.service` does **not** use `Restart=on-failure` (a failing
enabled bake would otherwise restart every two minutes). Use
`navi-mwm-bake.service` when you want crash-resume retries.

---

## Cache

- Location: `NAVI_MWM_MAPTERHORN_CACHE` (persistent across CoMaps releases).
- Eviction: mtime **LRU** when over `NAVI_MWM_MAPTERHORN_CACHE_MAX_BYTES`.
- Each leaf elevation stats JSON includes `tile_cache_hits`, `tile_cache_misses`,
  `tile_cache_hit_rate`. Run summary aggregates hit rate.

---

## Lock and retention

- `mwm_with_lock` / flock on `NAVI_MWM_LOCK` for the whole bake.
- `retain-mwm.sh` after publish: keep current + grace + `KEEP_RELEASES`.
- Never delete the version named by `current.json`.

---

## Install (new host)

```bash
# Non-root: dirs, venv, cargo build (convert + navi-mwm-sidecar)
./scripts/setup-server.sh --dry-run    # preview
./scripts/setup-server.sh

# Root: Apache DocumentRoot = data/published (serves /mwm/ + /packs/ if present)
sudo ./scripts/setup-server.sh --apply-apache
# Root: service user, MWM check timer (ENABLED=0), .rkyv bake/scrub installed but disabled
sudo ./scripts/setup-server.sh --apply-service
# Opt-in weekly .rkyv bake (not default):
# sudo ./scripts/setup-server.sh --apply-service --enable-rkyv-bake

./scripts/setup-server.sh --check
```

`routes_builder_tool` is **required** for the production check/bake path
(validate → route-check before publish). Install a copy into `NAVI_MWM_BUILD_DIR`
(same ownership model as `dump_mwm_roads`):

```bash
NAVI_MWM_ROUTES_BUILDER_SRC=/path/to/routes_builder_tool \
  ./scripts/mwm/install-routes-builder-tool.sh
# or build: ./scripts/mwm/build-generator.sh
# live host: sudo bash /tmp/navi-mwm-install-routes-builder.sh
```

`NAVI_MWM_SKIP_ROUTE_CHECK=1` is offline CI only — do not use on live.

If leaf bake finished (sidecars + `publish-staging` present) but validate died
on a missing `routes_builder_tool`, install the binary then resume with
`scripts/mwm/finish-comaps-release-postbake.sh --work-dir …` (no leaf re-bake).
Use `--skip-publish` to stop after staging/validate; omit it for the normal
check path (updates `published/mwm/current.json`).

## Migrate MWM data only (`scripts/migrate-mwm.sh`)

Copies **only** allow-listed MWM paths. Dry-run by default.

| Copied | Not copied |
|--------|------------|
| `data/published/mwm/**` (sidecars, checksums, catalog, attribution, provenance, `current.json`, `.navi-mwm-owned`) — **~2.1 GiB** per world release (~**4.2 GiB** with two retained on media 2026-11-24) | `.rkyv` `packs/` (empty on live; historical **~1.7 TiB** logical / ~**656 GiB** ZFS), generations, root `published/current.json` (retired stub) |
| `config/mwm/**` (pipeline config) | scratch, staging, logs, locks, CoMaps leaf `.mwm` downloads |
| Optional: `--with-mapterhorn-cache`, `--with-geometry-cache`, `--with-secrets` | full elevation tree (~**127 GiB** on media) — use `migrate-server.sh --with-elevation` if needed |

```bash
# Preview exact file list + size (holds pack-pipeline.lock on source)
./scripts/migrate-mwm.sh --source /media/navi/navi-server --dest /path/to/new-root

# Apply + SHA-256 verify (current.json copied last)
./scripts/migrate-mwm.sh --source /media/navi/navi-server --dest /path/to/new-root --apply

# Optional caches (can be large — dry-run first)
./scripts/migrate-mwm.sh --source … --dest … --with-mapterhorn-cache --dry-run
```

Full-server migrate (packs/datex/secrets, **excludes** `mwm/`): `scripts/migrate-server.sh`.

### New host bring-up

1. Install OS deps + clone repo → `setup-server.sh` → `--apply-apache` → `--apply-service`
2. `migrate-mwm.sh --apply` from the live source (or rsync over ssh)
3. `setup-server.sh --check` + curl `/mwm/current.json`
4. Switch DNS / DuckDNS to the new host

---

## Enable on live (after review)

1. Review and run `/tmp/navi-mwm-fix-dump-paths.sh` (installs
   `dump_mwm_roads` + CoMaps `data/` under `{repo}/data/mwm/`, merges
   `BUILD_DIR`/`COMAPS_ROOT`/`ALL_LEAVES` into `/etc/navi/mwm.env`), then
   `/tmp/navi-mwm-install-routes-builder.sh` (copies `routes_builder_tool` into
   `BUILD_DIR` for route-check). Older `/tmp/navi-mwm-apply.sh` still assumes
   `/var/lib/navi/mwm` — do not use it on media.
   Do **not** re-run `/tmp/navi-mwm-limitnofile-apply.sh` while a bake/check is
   active (it stops the unit). Prefer unit edits with
   `systemctl stop --no-block` / start with `--no-block` only when the unit is
   idle, or use a drop-in + `daemon-reload` without stopping a running bake.
2. Keep `NAVI_MWM_ENABLED=0` until a scratch world/Nordic publish looks good.
3. Set `NAVI_MWM_ENABLED=1` in `/etc/navi/mwm.env`.
4. Enable `navi-mwm-check.timer` only.
5. Confirm `published/mwm/current.json` updates; leave the retired `.rkyv`
   `published/current.json` stub alone (or keep serving the MWM catalog only).

### Rollback

1. Set `NAVI_MWM_ENABLED=0`.
2. Stop/disable MWM timers.
3. Optionally remove or ignore `published/mwm/current.json` (clients treat
   missing catalog as “MWM not offered”).
4. `.rkyv` packs remain retired on media (restore from
   `navi-server-backup` only if deliberately rolling back the cutover).

---

## Scratch commands

```bash
export NAVI_MWM_ENABLED=0
export NAVI_MWM_MODE=comaps-release
export NAVI_MWM_PUBLISHED_ROOT=/path/to/scratch-published
export NAVI_MWM_DOWNLOAD_DIR=/path/to/scratch-download
export NAVI_MWM_MAPTERHORN_CACHE=/path/to/mapterhorn-cache
export NAVI_MWM_PROCESS_CONCURRENCY=3   # or 0 for auto
# Nordic leafset (default):
./scripts/mwm/run-mwm-bake.sh --force --publish-root "$NAVI_MWM_PUBLISHED_ROOT"
# World:
NAVI_MWM_ALL_LEAVES=1 \
  ./scripts/mwm/run-comaps-release-bake.sh --force --publish-root "$NAVI_MWM_PUBLISHED_ROOT"
```

Summarize a world work dir:

```bash
python3 scripts/mwm/summarize-world-run.py --work "$NAVI_MWM_DOWNLOAD_DIR/<ver>"
```

---

## Client docs index

| Doc | Audience |
|-----|----------|
| [client-fetch-mwm.md](client-fetch-mwm.md) | Download + catalog contract |
| [sidecar-format.md](sidecar-format.md) | NVSC bytes |
| [client-routing-hooks.md](client-routing-hooks.md) | Router behaviour |
| [client-migration-from-rkyv.md](client-migration-from-rkyv.md) | Migration plan |
| [mwm-planet.md](mwm-planet.md) | generate-mode planet notes (test-only) |
