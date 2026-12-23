#!/usr/bin/env bash
set -euo pipefail

# One-click runner on a cloud NVIDIA L4 (24GB) or A100 (40/80GB) VM
DATA_GCS="${SI_V9_DATA_GCS:-gs://si-models-0351990683/v9_dataset}"
OUT_GCS="${SI_V9_OUT_GCS:-gs://si-models-0351990683/v9_output}"
WORK_DIR="${SI_V9_WORK:-/tmp/si_v9_train}"

mkdir -p "${WORK_DIR}/data" "${WORK_DIR}/out"

echo ">>> [1/3] Installing Unsloth + TRL + Transformers (Qwen3.5 BF16 LoRA) ..."
pip install --upgrade --no-cache-dir unsloth unsloth_zoo trl datasets pillow

echo ">>> [2/3] Pulling V9 dataset from ${DATA_GCS} ..."
gcloud storage cp -r "${DATA_GCS}/*" "${WORK_DIR}/data/"

echo ">>> [3/3] Starting Qwen3.5-9B BF16 LoRA SFT + DPO training ..."
python3 "$(dirname "$0")/train_qwen35_9b_v9.py" \
  --data-dir "${WORK_DIR}/data" \
  --output-dir "${WORK_DIR}/out" \
  --base-model "unsloth/Qwen3.5-9B" \
  --epochs 2 \
  --lr 1.5e-4 \
  --dpo-lr 5e-6 \
  --dpo-beta 0.1 \
  --gcs-dest "${OUT_GCS}"

echo ">>> Training & GCS upload complete! Destroy this VM immediately to stop billing."
