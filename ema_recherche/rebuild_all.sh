#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

python3 pipeline/init_db.py
python3 pipeline/import_ema_bestand.py
if [ -f dokumente/original/saint_langma_company_catalog.txt ]; then
  python3 pipeline/import_saint_langma.py
fi
python3 pipeline/seed_bleche_nuten_taschen.py
python3 pipeline/seed_kuehlung.py
python3 pipeline/seed_luftspaltverluste.py
python3 pipeline/seed_physik_berechnung.py
python3 pipeline/seed_lager_dichtungen.py
python3 pipeline/seed_branchen.py
if [ "${SKIP_MUNRO_NET:-0}" != "1" ] && [ -d dokumente/original/munro_live ]; then
  python3 pipeline/import_munro_live.py || true
fi
if [ -d forschung/ergebnis ] && ls forschung/ergebnis/*.md >/dev/null 2>&1; then
  python3 pipeline/einzel_pipeline.py --import-schnell || true
  python3 pipeline/obsidian_graph.py
fi
python3 pipeline/seed_problemfelder.py
python3 pipeline/verknuepfe_graph.py
if [ "${OHNE_UEBERSETZ:-0}" != "1" ]; then
  python3 pipeline/uebersetze_de.py || true
fi
python3 pipeline/graph_builder.py
echo "FERTIG: $(pwd)/obsidian/_graph/wissensgraph.html"
