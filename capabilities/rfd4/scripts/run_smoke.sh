#!/usr/bin/env bash
set -euo pipefail

GPU="${GPU:-0}"
IMAGE="${IMAGE:-rfd4-proteina-engine:cu13}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE_DIR="${RFD4_HF_CACHE_DIR:-/data/rfd4-proteina/hf_cache}"

if [ -n "${RFD4_HF_ENDPOINT:-}" ]; then
  CACHE_ARGS=(-e HF_HOME=/workspace/hf_cache -e "HF_ENDPOINT=$RFD4_HF_ENDPOINT"
    -e HTTP_PROXY="${RFD4_HTTP_PROXY:-}" -e HTTPS_PROXY="${RFD4_HTTP_PROXY:-}"
    -e NO_PROXY=localhost,127.0.0.1)
else
  CACHE_ARGS=(-e HF_HOME=/workspace/hf_cache -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1
    --network none)
fi

fail=0
run_case() {
  local name="$1" spec="$2" host_out="$3"
  rm -rf "/data/rfd4-proteina/$host_out"  # stale artifacts would satisfy the count
  echo "[$(date +%H:%M:%S)] $name start"
  docker run --rm --runtime nvidia --gpus "device=$GPU" \
    "${CACHE_ARGS[@]}" \
    -v "$ROOT/examples:/workspace/examples:ro" \
    -v "$CACHE_DIR:/workspace/hf_cache" \
    -v /data/rfd4-proteina/runs:/workspace/runs \
    -w /workspace \
    --entrypoint python3 \
    "$IMAGE" /app/rfd4_generate.py \
      --spec "$spec" --out-dir "$host_out" \
      --num-designs 1 --seed 101 --timeout-min 60
  local cif_count
  cif_count=$(find "/data/rfd4-proteina/$host_out" -name "*.cif" 2>/dev/null | wc -l)
  if [ "$cif_count" -eq 0 ]; then
    echo "$name produced no structures" >&2
    fail=1
  else
    echo "$name structures: $cif_count"
  fi
  echo "[$(date +%H:%M:%S)] $name done"
}

run_case pdl1_binder  examples/pdl1_binder.yaml          runs/smoke/pdl1
run_case shortpep     examples/shortpep.yaml             runs/smoke/shortpep
run_case ncaa_motif   examples/ncaa_phosphopeptide.yaml  runs/smoke/ncaa
run_case sez_bicyclic examples/sez_bicyclic.yaml         runs/smoke/sez

if [ "$fail" -ne 0 ]; then
  echo "smoke failed" >&2
  exit 1
fi
echo "smoke passed"
