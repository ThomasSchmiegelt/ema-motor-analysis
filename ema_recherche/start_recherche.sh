#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export RECHERCHE_PORT="${RECHERCHE_PORT:-8767}"
export RECHERCHE_OLLAMA_MODEL="${RECHERCHE_OLLAMA_MODEL:-muse-glimmer-1.5:ctx100k}"
echo "Starte EMA-Wissensplattform auf http://127.0.0.1:${RECHERCHE_PORT}/ (Modell: ${RECHERCHE_OLLAMA_MODEL})"
exec python3 pipeline/pi_server.py
