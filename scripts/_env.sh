#!/usr/bin/env bash
# Shared environment for every MedVault script in this bundle.
# Source it from the repo root:  . scripts/_env.sh
# Every path variable can be overridden from the outside (e.g. to rebuild the
# index into a scratch directory without touching the shipped one).

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export MEDVAULT_DATA="${MEDVAULT_DATA:-$ROOT/data_v2}"
export MEDVAULT_INDEX="${MEDVAULT_INDEX:-$ROOT/index}"
export MEDVAULT_ROLES="${MEDVAULT_ROLES:-$ROOT/roles.json}"
export MEDVAULT_AUDIT_LOG="${MEDVAULT_AUDIT_LOG:-$ROOT/logs/medvault_audit.jsonl}"
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
export TRANSFORMERS_OFFLINE="${TRANSFORMERS_OFFLINE:-1}"
export CUDA_DEVICE_ORDER="${CUDA_DEVICE_ORDER:-PCI_BUS_ID}"
export TOKENIZERS_PARALLELISM=false

# Python interpreter: override with PYTHON=/path/to/venv/bin/python
PY="${PYTHON:-python}"
# Shared boxes: the app picks the GPU with the most free memory automatically.
# Pin one with MEDVAULT_GPU=0 (local HF model) or MEDVAULT_DEVICE=cpu.

mkdir -p "$ROOT/logs"