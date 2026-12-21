#!/usr/bin/env bash
# Regenerate roles.json (6 care teams x 50 patients, disjoint, covers 300 patients).
# A pre-generated copy is shipped at repo root; this script only rewrites it.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

"$PY" -m medvault make-roles --data "$MEDVAULT_DATA" --roles "$MEDVAULT_ROLES"