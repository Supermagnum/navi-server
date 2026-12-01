#!/usr/bin/env bash
# systemd OnFailure= helper. Instantiated as navi-bake-failure@%i.service
# where %i is the failed unit name (without .service suffix ok).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNIT_RAW="${1:-${NAVI_BAKE_FAILED_UNIT:-unknown}}"
UNIT="${UNIT_RAW%.service}.service"

# Best-effort last error line from the failed unit journal.
ERR="$(
  journalctl -u "$UNIT" -n 40 --no-pager -o cat 2>/dev/null \
    | grep -Ei -m1 'ERROR:|PermissionError|failed|Traceback' \
    || true
)"
if [[ -z "$ERR" ]]; then
  ERR="unit ${UNIT} failed (see journal)"
fi

exec "${SCRIPT_DIR}/record-bake-status.sh" failure "$UNIT" "$ERR"
