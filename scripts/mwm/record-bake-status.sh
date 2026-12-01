#!/usr/bin/env bash
# Write published/status/bake.json for operators (and HTTPS GET).
# Usage:
#   record-bake-status.sh success|failure [unit-name] [error-message...]
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
mwm_load_defaults

RESULT="${1:-}"
UNIT="${2:-unknown}"
shift 2 || true
ERROR_MSG="${*:-}"

case "$RESULT" in
  success|failure) ;;
  *)
    echo "usage: $0 success|failure [unit] [error...]" >&2
    exit 2
    ;;
esac

STATUS_DIR="${NAVI_MWM_PUBLISHED_ROOT}/status"
STATUS_FILE="${STATUS_DIR}/bake.json"
OWNER_USER="${NAVI_SERVICE_USER:-navit-server}"
OWNER_GROUP="${NAVI_SERVICE_GROUP:-navit-server}"
mkdir -p "$STATUS_DIR"

python3 - "$STATUS_FILE" "$RESULT" "$UNIT" "$ERROR_MSG" "$NAVI_MWM_PUBLISHED_ROOT" <<'PY'
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path

out = Path(sys.argv[1])
result, unit, error, published_s = sys.argv[2:6]
published = Path(published_s)
release_id = None
cur = published / "current.json"
if cur.is_file():
    try:
        body = json.loads(cur.read_text(encoding="utf-8"))
        release_id = (body.get("comaps") or {}).get("release_version") or body.get("version")
    except Exception:
        release_id = None

payload = {
    "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "result": result,
    "unit": unit,
    "release_id": release_id,
    "error": error or None,
    "journal_hint": f"journalctl -u {unit} -b --no-pager",
}
tmp = out.with_name(out.name + f".tmp.{os.getpid()}")
tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
tmp.replace(out)
print(json.dumps(payload, indent=2))
PY

# OnFailure helpers may run as root (journal access); normalize ownership.
if [[ "$(id -u)" -eq 0 ]]; then
  chown "${OWNER_USER}:${OWNER_GROUP}" "$STATUS_DIR" "$STATUS_FILE" 2>/dev/null || true
  chmod 775 "$STATUS_DIR" 2>/dev/null || true
  chmod 664 "$STATUS_FILE" 2>/dev/null || true
fi

if [[ "$RESULT" == "failure" ]]; then
  mwm_log "ERROR: bake status failure unit=${UNIT} error=${ERROR_MSG}"
  if command -v logger >/dev/null 2>&1; then
    logger -p daemon.err -t navi-bake-status "FAILURE unit=${UNIT} error=${ERROR_MSG}"
  fi
else
  mwm_log "bake status success unit=${UNIT}"
fi
