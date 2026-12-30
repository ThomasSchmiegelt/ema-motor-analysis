#!/bin/bash
# gpu_exklusiv.sh — Legt alle geladenen Ollama-Modelle sauber in den VRAM-"Winterschlaf"
# (keep_alive=0), wartet bis die GPU frei ist, führt danach den übergebenen GPU-Befehl
# (z. B. FluidX3D Voll-Länge oder Blender Cycles CUDA) exklusiv auf der RTX 3090 aus,
# und gibt die GPU danach sauber frei (der nächste PI/Agent-Turn weckt das Modell
# automatisch mit vollem Gesprächskontext wieder auf!).
#
# Nutzung:
#   bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
#       cae_orchestrator/venv/bin/python cae_orchestrator/cae_cli.py luftspalt ...
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Verwendung: $0 <gpu-befehl> [args...]" >&2
  exit 2
fi

OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"

# 1. Alle aktuell im VRAM geladenen Ollama-Modelle abfragen & sauber schlafen legen (keep_alive=0)
LOADED_MODELS=$(python3 - "$OLLAMA_URL" <<'PY'
import json, sys, urllib.request
url = sys.argv[1]
try:
    with urllib.request.urlopen(f"{url}/api/ps", timeout=5) as r:
        data = json.loads(r.read().decode("utf-8"))
    for m in data.get("models") or []:
        name = m.get("name") or m.get("model")
        if name:
            print(name)
except Exception:
    pass
PY
)

if [ -n "$LOADED_MODELS" ]; then
  while IFS= read -r m; do
    [ -z "$m" ] && continue
    echo "[gpu_exklusiv] Lege Ollama-Modell in VRAM-Winterschlaf: $m (keep_alive=0)" >&2
    curl -sS -X POST "$OLLAMA_URL/api/generate" \
      -H "Content-Type: application/json" \
      -d "{\"model\":\"$m\",\"keep_alive\":0}" >/dev/null || true
  done <<< "$LOADED_MODELS"

  # Kurz warten (max. 15 s), bis VRAM tatsächlich frei ist (>= 18 GiB frei auf 24-GiB-GPU)
  for _ in $(seq 1 15); do
    FREE_MIB=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null | head -n 1 | tr -d ' ' || echo 0)
    if [ "${FREE_MIB:-0}" -ge 16000 ] 2>/dev/null; then
      echo "[gpu_exklusiv] GPU frei: ${FREE_MIB} MiB VRAM verfügbar." >&2
      break
    fi
    sleep 1
  done
else
  echo "[gpu_exklusiv] Kein Ollama-Modell im VRAM geladen." >&2
fi

# 2. GPU-Rechnung exklusiv ausführen
set +e
"$@"
RC=$?
set -e

# 3. Optionales sanftes Aufwecken (nur wenn WAKE_OLLAMA=1; sonst weckt PI beim nächsten Turn automatisch!)
if [ "${WAKE_OLLAMA:-0}" = "1" ] && [ -n "$LOADED_MODELS" ]; then
  FIRST_M=$(echo "$LOADED_MODELS" | head -n 1)
  echo "[gpu_exklusiv] Wecke Ollama-Modell wieder auf: $FIRST_M" >&2
  curl -sS -X POST "$OLLAMA_URL/api/generate" \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"$FIRST_M\",\"keep_alive\":\"10m\"}" >/dev/null || true
fi

exit "$RC"
