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

# Register si-lang-v8 from GCS FUSE mount (/models)
if [ -f "${MODELS_DIR}/si-lang-Q4_K_M.gguf" ]; then
  if [ -f "${MODELS_DIR}/Modelfile.lang" ]; then
    sed "s|FROM .*|FROM ${MODELS_DIR}/si-lang-Q4_K_M.gguf|g" "${MODELS_DIR}/Modelfile.lang" > /tmp/Modelfile.lang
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
  ollama create "${LANG_NAME}" -f /tmp/Modelfile.lang || true
fi

# Register si-vl-v6 if both GGUF and mmproj exist
if [ -f "${MODELS_DIR}/si-vl-Q4_K_M.gguf" ] && [ -f "${MODELS_DIR}/si-vl-mmproj-f16.gguf" ]; then
  if [ -f "${MODELS_DIR}/Modelfile.vision" ]; then
    python3 - <<PY
from pathlib import Path
txt = Path("${MODELS_DIR}/Modelfile.vision").read_text(encoding="utf-8", errors="ignore")
lines = []
from_count = 0
for line in txt.splitlines():
    if line.strip().upper().startswith("FROM "):
        from_count += 1
        if from_count == 1:
            lines.append("FROM ${MODELS_DIR}/si-vl-Q4_K_M.gguf")
        else:
            lines.append("FROM ${MODELS_DIR}/si-vl-mmproj-f16.gguf")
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
  echo "[entrypoint] Registering ${VL_NAME} from ${MODELS_DIR}/si-vl-Q4_K_M.gguf ..."
  ollama create "${VL_NAME}" -f /tmp/Modelfile.vision || true
fi

trap "kill ${OLLAMA_PID} 2>/dev/null || true" EXIT
exec python3 /app/app.py --host 0.0.0.0 --port "${PORT:-8080}"
