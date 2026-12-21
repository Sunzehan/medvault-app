#!/usr/bin/env bash
# Export the artifacts a Yankee AI reviewer can import directly:
#   1) yankee_golden_set.jsonl       - 300-row golden set with Yankee AI
#                                      GoldenSetItem required fields
#   2) medvault_chroma_collection.zip - self-contained raw ChromaDB archive
#                                      (sqlite + HNSW + meta + checksum manifest)
#   3) medvault_yankee_collection.zip - Yankee AI v2 collection export
#                                      (manifest.json + vectors/chunks.jsonl + files)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

OUT_DIR="${OUT_DIR:-$ROOT/experiments}"
mkdir -p "$OUT_DIR"

"$PY" -m medvault export-golden \
  --data "$MEDVAULT_DATA" --roles "$MEDVAULT_ROLES" \
  --out "$OUT_DIR/yankee_golden_set.jsonl" --n 300 --seed 42
"$PY" -m medvault export-collection \
  --index "$MEDVAULT_INDEX" --out "$OUT_DIR/medvault_chroma_collection.zip"
"$PY" -m medvault export-yankee \
  --index "$MEDVAULT_INDEX" --out "$OUT_DIR/medvault_yankee_collection.zip"
ls -lh "$OUT_DIR/yankee_golden_set.jsonl" \
       "$OUT_DIR/medvault_chroma_collection.zip" \
       "$OUT_DIR/medvault_yankee_collection.zip"