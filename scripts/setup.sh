#!/usr/bin/env bash
# One-time environment setup (Linux/macOS). Creates .venv and installs requirements.
# On Windows PowerShell:
#   py -3 -m venv .venv
#   .venv\Scripts\Activate.ps1
#   pip install -r requirements.txt
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
cd "$ROOT"

python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
echo "[medvault] environment ready: $ROOT/.venv"
echo "[medvault] next: PYTHON=$ROOT/.venv/bin/python scripts/run_tests.sh"