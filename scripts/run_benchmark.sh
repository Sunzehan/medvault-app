#!/usr/bin/env bash
# Reproducible ChromaDB benchmark v3 on the shipped data_v2 + index/.
# Measures: TF-IDF lexical baseline, patient-scoped dense / dense+rerank / hybrid /
# hybrid+rerank, BGE query prefix ablation, bge-small vs bge-base embedder,
# authorised-scope latency (1 / 50 / 300 patients; p50/p95), Wilson 95% CIs,
# and an HNSW sweep against exact brute-force cosine top-10 (ANN recall@10).
# Writes logs/benchmark.json and prints tables. Add --no-hnsw for a faster run.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

"$PY" -m medvault benchmark \
  --data "$MEDVAULT_DATA" --index "$MEDVAULT_INDEX" \
  --n "${BENCH_N:-300}" --seed "${BENCH_SEED:-42}" \
  --out "$ROOT/logs/benchmark.json" \
  ${BENCH_NO_HNSW:+--no-hnsw}