#!/usr/bin/env bash
# Master-Ausfuehrungsskript aller 8 Simulationsauftraege fuer Hydrogen / Muse (Token-sparend!)
# Aufruf:
#   bash .agents/skills/run_alle_auftraege.sh 20261230_113128            # alle CPU-Pakete (~2-4 min)
#   bash .agents/skills/run_alle_auftraege.sh 20261230_113128 --mit-gpu  # inkl. GPU-FluidX3D ueber gpu_exklusiv.sh!
set -euo pipefail

PID="${1:-20261230_113128}"
MIT_GPU="${2:-}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

echo "=== [A-01 / P6] Verzahnungs- & Lagerkraefte (DIN 3990 / ISO 281 / CalculiX ccx) ==="
python3 .agents/skills/getriebe-lager-mechanik/scripts/run_getriebe_lager_mechanik.py --projekt "$PID" --mit-ccx

echo "=== [A-03 / P4-Platine] 800-V-SiC-Inverter-, DC-Link-, Busbar- & PCB-Simulation (liefert reale LE-Verluste!) ==="
python3 .agents/skills/inverter-platine-simulation/scripts/run_platine_inverter.py --projekt "$PID"

echo "=== [A-02 / P2-Wasser] Wasserkuehlung Reihenschaltung LE-Pin-Fin -> Intern 16 mm -> Stator ==="
python3 .agents/skills/wasserkuehlung-reihenschaltung/scripts/run_wasserkuehlung_studie.py --projekt "$PID"

echo "=== [A-04 / P5a-Luftspalt] Oel im Luftspalt & Sperrluft-Verlustbilanz (1D/Dual-Feed) ==="
python3 .agents/skills/blechpaket-kanal-kuehlung/scripts/luftspalt_verluste_dualfeed.py || true

echo "=== [A-05 / P5b-Getriebe] Oelverteilung, Planschverluste & Trockensumpf im Getrieberaum ==="
python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_oel_cfd.py --projekt "$PID"

echo "=== [A-06 / P2-Thermik] 2D-Elmer-Temperaturverteilung + 30-s-Peak + Pin-Fin-Optimierung ==="
python3 .agents/skills/thermik-temperaturverteilung/scripts/run_thermik_verteilung.py --projekt "$PID"

echo "=== [A-07 / P0-Elmer] 2D/2.5D-Magnetfeldsimulation (Oelkanaele r=71, L1, 4-Stufen-Schraegung, Entmag) ==="
python3 .agents/skills/elmer-magnetfeld-studie/scripts/run_elmer_magnetfeld.py --projekt "$PID"

echo "=== [A-08 / P1-System] Gesamtsystem-Wirkungsgradkennfeld & WLTP-Verbrauch ==="
python3 .agents/skills/system-wltp-gesamtbilanz/scripts/run_system_wltp.py --projekt "$PID"

if [[ "$MIT_GPU" == "--mit-gpu" ]]; then
  echo "=== [GPU-CFD] VRAM-sicherer FluidX3D-Lauf ueber gpu_exklusiv.sh (Ollama-Winterschlaf!) ==="
  bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
    python3 .agents/skills/wasserkuehlung-reihenschaltung/scripts/run_wasserkuehlung_studie.py --projekt "$PID" --cfd3d
  bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
    python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_oel_cfd.py --projekt "$PID" --cfd3d
fi

echo ""
echo "=== ALLE AUFTRAEGE ABGESCHLOSSEN -> ~/cae_projekte/$PID/charts/ ==="
ls -lh "$HOME/cae_projekte/$PID/charts/"*bericht.md "$HOME/cae_projekte/$PID/charts/"*ergebnis.json 2>/dev/null || true
