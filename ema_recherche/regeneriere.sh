#!/bin/bash
# regeneriere.sh — Baut die komplette EMA-Wissensdatenbank & den interaktiven
# Wissensgraphen (obsidian/_graph/wissensgraph.html) nach einem frischen Git-Clone
# (ohne mitgelieferte SQLite-DBs, Roh-PDFs oder Caches) vollständig neu auf.
#
# Modi:
#   bash regeneriere.sh                 -> Schnell-Regenerieren (~5 s, offline, alle 32 Schwerpunkte,
#                                          25 Problemfelder, 95+ Werkstoffe/Medien, IK-04/WR-06, 0 isoliert)
#   bash regeneriere.sh --mit-recherche -> Voll-Regenerieren inkl. aller PI-Tiefenrecherchen (W/P/A/G/N/O),
#                                          Munro-Live-Transkripten und deutscher Batch-Übersetzung (muse 1.5)
#   bash regeneriere.sh --kuehlung      -> Schnell-Regenerieren + gezielte Kühlungs-/Luftspalt-PI-Pakete
set -euo pipefail
cd "$(dirname "$0")"

MODUS="${1:-schnell}"
mkdir -p dokumente/original forschung/ergebnis forschung/pakete forschung/recherche_ablage forschung/patent_ablage konzepte obsidian/_graph uebersetzungen

echo "=== EMA-Wissensgraph Regenerierung (Modus: $MODUS) ==="

case "$MODUS" in
  --mit-recherche|voll)
    echo "[1/2] Starte vollständige PI-Tiefenrecherche (W/P/A/G/N/O mit ${MODELL:-muse-glimmer-1.5:ctx100k})..."
    OHNE_ANREICHERN=1 OHNE_UEBERSETZ=1 bash forschung/lauf.sh alle
    echo "[2/2] Starte Komplett-Rebuild inkl. deutscher Übersetzung & Vollvernetzung..."
    bash rebuild_all.sh
    ;;
  --kuehlung|kuehlung)
    echo "[1/2] Starte gezielte Kühlungs- & Luftspalt-PI-Pakete..."
    for nr in W11 W14 W15 W16 W30; do
      OHNE_ANREICHERN=1 OHNE_UEBERSETZ=1 bash forschung/lauf.sh wissen "$nr" || true
    done
    for nr in A10 A11 A14 A15 A16 A17 A18 A21 A22 A23 A24 A25 A46 A47 A48; do
      OHNE_ANREICHERN=1 OHNE_UEBERSETZ=1 bash forschung/lauf.sh arxiv "$nr" || true
    done
    echo "[2/2] Starte Komplett-Rebuild..."
    bash rebuild_all.sh
    ;;
  schnell|--schnell|*)
    echo "[1/1] Schnell-Regenerieren aus allen Seeds & lokal vorhandenen Quellen (offline, ohne GPU)..."
    OHNE_UEBERSETZ=1 SKIP_MUNRO_NET=1 bash rebuild_all.sh
    ;;
esac

echo "=== FERTIG ==="
echo "Wissensgraph: $(pwd)/obsidian/_graph/wissensgraph.html"
echo "Web-Server  : bash $(pwd)/start_recherche.sh  (-> http://127.0.0.1:8767/)"
