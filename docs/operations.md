# Operations notes (navi-server host)

## Service user ownership

Bake, publish, DATEX, and scrub units run as `navit-server` (see `NAVI_SERVICE_USER`).

**Rule:** any `/tmp` patch script (or other one-shot helper) that writes under
`/media/navi/navi-server` or `/opt/navi/navi-server` MUST either:

1. Drop privileges for those writes (`sudo -u navit-server …` / `runuser -u navit-server -- …`), or
2. `chown`/`chgrp` every created or overwritten path back to `navit-server:navit-server` (and restore modes, typically `664` files / `775` dirs) before exit.

Root-owned files under `config/mwm/catalog/` (especially `region_leaf_mapping.json`) cause the weekly MWM bake to fail at region mapping with `PermissionError` after a long successful leaf bake.

### Audit

```bash
find /media/navi/navi-server/data/published \
     /media/navi/navi-server/data/scratch \
     /media/navi/navi-server/config \
     ! -user navit-server -printf '%u:%g %m %p\n'
```

### Fix script

```bash
sudo /tmp/navi-fix-ownership.sh --dry-run
sudo /tmp/navi-fix-ownership.sh
```

## Bake status (HTTPS)

After install, operators can poll:

`https://navigate-me.duckdns.org/mwm/status/bake.json`

(also linked from `/status/bake.json` when the ownership fix installs a symlink)

Fields: `updated_at`, `result` (`success`|`failure`), `unit`, `release_id`, `error`, `journal_hint`.

Written by `scripts/mwm/record-bake-status.sh`. systemd `OnFailure=` units call
`scripts/mwm/on-bake-failure.sh`.

## Which unit actually bakes MWM

- `navi-mwm-check.service` — daily check; with `NAVI_MWM_ENABLED=1` starts the CoMaps sidecar bake when a new release is detected.
- `navi-mwm-bake.service` — direct bake entrypoint.
- `navi-pack-bake.service` / `navi-pack-scrub.service` — legacy indexed-pack units; often **masked** on this host. Prefer the `navi-mwm-*` units for MWM.

Manual MWM bake after ownership fix:

```bash
sudo systemctl start navi-mwm-check.service
# or: sudo systemctl start navi-mwm-bake.service
```
