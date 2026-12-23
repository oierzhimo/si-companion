#!/usr/bin/env bash
set -euo pipefail

MODELS_DIR="${SI_MODELS_DIR:-/models}"
LANG_NAME="${SI_LANG_MODEL:-si-lang-v8}"
VL_NAME="${SI_VL_MODEL:-si-vl-v6}"

# Start local Ollama daemon inside container
ollama serve >/tmp/ollama.log 2>&1 &
OLLAMA_PID=$!

# Wait up to 30s for Ollama API
for _ in $(seq 1 60); do
  if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=1)" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

echo "[entrypoint] $(ollama --version 2>&1 || true)"

print_create_log() {
  local label="$1"
  local logfile="$2"
  local rc="$3"
  echo "[entrypoint] ${label} exited with code ${rc}"
  if [ -f "${logfile}" ]; then
    python3 - "${label}" "${logfile}" "${rc}" <<'PY'
from pathlib import Path
import sys
label, path, rc = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3])
raw = path.read_text(encoding="utf-8", errors="replace").replace("\r", "\n")
lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
selected = lines[-40:] if rc != 0 else lines[-15:]
for ln in selected:
    print(f"[entrypoint:{label}] {ln}", flush=True)
PY
  fi
}

PID_LANG=""
PID_VL=""

# Prepare and launch si-lang-v8 registration from GCS FUSE mount (/models)
if [ -f "${MODELS_DIR}/si-lang-Q4_K_M.gguf" ]; then
  if [ -f "${MODELS_DIR}/Modelfile.lang" ]; then
    tr -d '\r' < "${MODELS_DIR}/Modelfile.lang" | sed "s|FROM .*|FROM ${MODELS_DIR}/si-lang-Q4_K_M.gguf|g" > /tmp/Modelfile.lang
  else
    cat > /tmp/Modelfile.lang <<EOF
FROM ${MODELS_DIR}/si-lang-Q4_K_M.gguf
PARAMETER temperature 0.5
PARAMETER top_p 0.9
PARAMETER repeat_penalty 1.08
PARAMETER num_ctx 8192
PARAMETER num_predict 1024
EOF
  fi
  echo "[entrypoint] Registering ${LANG_NAME} from ${MODELS_DIR}/si-lang-Q4_K_M.gguf ..."
  ollama create "${LANG_NAME}" -f /tmp/Modelfile.lang >/tmp/create_lang.log 2>&1 &
  PID_LANG=$!
fi

# Skip registering si-vl-v6 when SI_SKIP_VL=1 or SI_VISION_ROUTE=gemini (saves ~3 GiB RAM)
SKIP_VL="${SI_SKIP_VL:-0}"
if [ "${SI_VISION_ROUTE:-auto}" = "gemini" ]; then
  SKIP_VL="1"
fi

if [ "${SKIP_VL}" = "1" ]; then
  echo "[entrypoint] Skipping ${VL_NAME} registration (SI_SKIP_VL=${SKIP_VL}, SI_VISION_ROUTE=${SI_VISION_ROUTE:-auto})."
elif [ -f "${MODELS_DIR}/si-vl-Q4_K_M.gguf" ] && [ -f "${MODELS_DIR}/si-vl-mmproj-f16.gguf" ]; then
  if [ -f "${MODELS_DIR}/Modelfile.vision" ]; then
    python3 - "${MODELS_DIR}" <<'PY'
from pathlib import Path
import sys
models_dir = sys.argv[1]
txt = Path(f"{models_dir}/Modelfile.vision").read_text(encoding="utf-8", errors="ignore")
txt = txt.replace("\r\n", "\n").replace("\r", "\n")
lines = []
from_count = 0
for line in txt.splitlines():
    if line.strip().upper().startswith("FROM "):
        from_count += 1
        if from_count == 1:
            lines.append(f"FROM {models_dir}/si-vl-Q4_K_M.gguf")
        else:
            lines.append(f"FROM {models_dir}/si-vl-mmproj-f16.gguf")
    else:
        lines.append(line)
Path("/tmp/Modelfile.vision").write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
  else
    cat > /tmp/Modelfile.vision <<EOF
FROM ${MODELS_DIR}/si-vl-Q4_K_M.gguf
FROM ${MODELS_DIR}/si-vl-mmproj-f16.gguf
PARAMETER temperature 0.4
PARAMETER top_p 0.9
PARAMETER repeat_penalty 1.08
PARAMETER num_ctx 8192
PARAMETER num_predict 1024
EOF
  fi
  echo "[entrypoint] /tmp/Modelfile.vision header:"
  head -n 3 /tmp/Modelfile.vision
  echo "[entrypoint] Registering ${VL_NAME} from ${MODELS_DIR}/si-vl-Q4_K_M.gguf ..."
  ollama create "${VL_NAME}" -f /tmp/Modelfile.vision >/tmp/create_vl.log 2>&1 &
  PID_VL=$!
else
  echo "[entrypoint] Vision model files not found in ${MODELS_DIR}; skipping ${VL_NAME}."
fi

# Wait synchronously for both registrations during unthrottled Cloud Run startup
if [ -n "${PID_LANG}" ]; then
  rc_lang=0
  wait "${PID_LANG}" || rc_lang=$?
  print_create_log "lang" "/tmp/create_lang.log" "${rc_lang}"
fi

if [ -n "${PID_VL}" ]; then
  rc_vl=0
  wait "${PID_VL}" || rc_vl=$?
  print_create_log "vl" "/tmp/create_vl.log" "${rc_vl}"
fi

echo "[entrypoint] Registered models:"
ollama list || true

trap "kill ${OLLAMA_PID} 2>/dev/null || true" EXIT
exec python3 /app/app.py --host 0.0.0.0 --port "${PORT:-8080}"
