#!/bin/bash
# lauf.sh [wissen|patente|arxiv|gesetze|standards|oss|alle] [nr]
# Generische 4-Stufen-PI-Tiefenrecherche (W*, P*, A*, G* EU/DE-Gesetze, N* NASA/ESA/DoD, O* GitHub/HuggingFace)
set -u
cd "$(dirname "$0")"

ART="${1:-alle}"
NUR="${2:-}"
MODELL="${MODELL:-muse-glimmer-1.5:ctx100k}"
PI_BIN="${PI_BIN:-$(command -v pi || echo "$HOME/.local/bin/pi")}"
MAX_MINUTEN="${MAX_MINUTEN:-0}"
MAX_PAKETE="${MAX_PAKETE:-0}"
START_TS=$(date +%s)
COUNT_FILE="$(mktemp)"
echo 0 > "$COUNT_FILE"
trap 'rm -f "$COUNT_FILE"' EXIT

S="$HOME/.hermes/skills/cae/patent-recherche"
W="$HOME/.hermes/skills/cae/web-recherche"
mkdir -p pakete ergebnis recherche_ablage patent_ablage

log() { echo "$(date '+%F %T') $*" | tee -a verlauf.log; }

sammeln() {
python3 - <<'PY'
from pathlib import Path
gesamt = ["# Gesamtauswertung – PI-Tiefenrecherche\n\n"]
for art, prefix in [("wissen", "W"), ("patente", "P"), ("arxiv", "A"), ("gesetze", "G"), ("standards", "N"), ("oss", "O")]:
    dateien = sorted(f for f in Path("ergebnis").glob(f"{prefix}[0-9]*.md") if not f.name.endswith(".pruefung.txt"))
    if not dateien:
        continue
    teile = [f"# {art.capitalize()} – Ergebnis PI (automatisch zitatgeprüft)\n\n"]
    for f in dateien:
        p = f.with_suffix(".pruefung.txt")
        pz = p.read_text(errors="replace").strip().splitlines()[-1] if p.exists() and p.read_text(errors="replace").strip() else "fehlt"
        teile.append(f"\n## {f.stem}\n\n{f.read_text(errors='replace')}\n\nPrüfung: {pz}\n")
    inhalt = "".join(teile)
    Path(f"{art.upper()}.md").write_text(inhalt)
    gesamt.append(f"\n---\n\n{inhalt}")
if len(gesamt) > 1:
    Path("GESAMTBERICHT.md").write_text("".join(gesamt))
PY
python3 ../pipeline/obsidian_graph.py >> verlauf.log 2>&1 || true
python3 ../pipeline/graph_builder.py >> verlauf.log 2>&1 || true
}

thema() {
  local art=$1 nr=$2 auf=${AUF:-$1}; shift 2
  [ -e STOP ] && { log "STOP-Datei gefunden – breche sauber ab."; exit 0; }
  if [ "$MAX_MINUTEN" -gt 0 ] 2>/dev/null; then
    local vergangen=$(( ($(date +%s) - START_TS) / 60 ))
    if [ "$vergangen" -ge "$MAX_MINUTEN" ]; then
      log "Zeitlimit (${MAX_MINUTEN} min) erreicht – beende sauber."
      exit 0
    fi
  fi
  if [ "$MAX_PAKETE" -gt 0 ] 2>/dev/null; then
    local done_now=$(cat "$COUNT_FILE" 2>/dev/null || echo 0)
    if [ "$done_now" -ge "$MAX_PAKETE" ]; then
      log "Paketlimit (${MAX_PAKETE} Pakete) erreicht – beende sauber."
      exit 0
    fi
  fi
  [ -s "ergebnis/$nr.md" ] && { log "$nr schon fertig (übersprungen)"; return; }

  local auftrag="AUFTRAG_${auf^^}.md"
  if [ ! -s "pakete/$nr.md" ]; then
    log "$nr Stufe A (Paketbau) startet"
    if ! python3 "$S/paket.py" "$art" "$nr" "$@" < /dev/null >> verlauf.log 2>&1; then
      log "$nr FEHLER Paketbau"
      return
    fi
    # Bei Patenten: bis zu 4 Einzel-Patentseiten abrufen, damit Zitatprüfung greift
    if [ "$art" = patente ]; then
      python3 - "$nr" "$W/abruf.py" <<'PYPAT' >> verlauf.log 2>&1 || true
import re, subprocess, sys
nr, abruf = sys.argv[1], sys.argv[2]
txt = open(f"pakete/{nr}.md", encoding="utf-8", errors="replace").read()
urls = list(dict.fromkeys(re.findall(r"https://patents\.google\.com/patent/[A-Za-z0-9]+(?:/en)?", txt)))[:4]
for u in urls:
    subprocess.run([sys.executable, abruf, u, "--ablage", "recherche_ablage"], timeout=25)
PYPAT
    fi
  fi

  log "$nr Stufe B (PI / $MODELL) startet"
  local roh="ergebnis/$nr.roh.jsonl"
  "$PI_BIN" --provider ollama --model "$MODELL" --no-tools --offline --mode json \
    -p "$(cat "$auftrag")

$(cat "pakete/$nr.md")" < /dev/null > "$roh" 2>> verlauf.log || { log "$nr FEHLER PI"; return; }

  python3 "$S/pi_antwort.py" "$roh" "pakete/$nr.md" "ergebnis/$nr.md" < /dev/null | tee -a verlauf.log
  # Entferne umschließende Backticks um URLs, damit pruefe.py URLs sauber erkennt
  python3 - "$nr" <<'PYCLEAN'
import re, sys
p = f"ergebnis/{sys.argv[1]}.md"
t = open(p, encoding="utf-8", errors="replace").read()
t = re.sub(r"`(https?://[^`\s]+)`", r"\1", t)
t = re.sub(r"(https?://[^\s)`]+)[`]", r"\1", t)
open(p, "w", encoding="utf-8").write(t)
PYCLEAN
  local ablage="recherche_ablage"
  python3 "$W/pruefe.py" "ergebnis/$nr.md" --ablage "$ablage" < /dev/null > "ergebnis/$nr.pruefung.txt" 2>&1 || true
  log "$nr Prüfung: $(tail -n 1 "ergebnis/$nr.pruefung.txt")"
  local c_now=$(cat "$COUNT_FILE" 2>/dev/null || echo 0)
  echo $((c_now + 1)) > "$COUNT_FILE"
  if [ "${OHNE_ANREICHERN:-0}" != "1" ]; then
    python3 ../pipeline/einzel_pipeline.py --import-schnell --anreichern --limit 15 --delay < /dev/null >> verlauf.log 2>&1 || true
    sammeln < /dev/null
  fi
}

if [ "$ART" = wissen ] || [ "$ART" = alle ]; then
  while IFS=$'\037' read -r nr such urls wozu <&3; do
    [ -z "$nr" ] && continue
    [ -n "$NUR" ] && [ "$NUR" != "$nr" ] && continue
    [ -z "$urls" ] && continue
    read -ra _uarr <<< "$urls"
    thema wissen "$nr" "${_uarr[@]}" --suche "$such"
  done 3< <(grep -v '^#' themen_wissen.tsv | tr '\t' '\037')
fi

if [ "$ART" = patente ] || [ "$ART" = alle ]; then
  while IFS=$'\037' read -r nr inh q wozu <&3; do
    [ -z "$nr" ] && continue
    [ -n "$NUR" ] && [ "$NUR" != "$nr" ] && continue
    [ -z "$q" ] && continue
    thema patente "$nr" "$q" --n "${PATENTE_PRO_PAKET:-6}" --ab 2016 ${inh:+--inhaber "$inh"}
  done 3< <(grep -v '^#' themen_patente.tsv | tr '\t' '\037')
fi

if [ "$ART" = arxiv ] || [ "$ART" = alle ]; then
  while IFS=$'\037' read -r nr q n wozu <&3; do
    [ -z "$nr" ] && continue
    [ -n "$NUR" ] && [ "$NUR" != "$nr" ] && continue
    [ -s "ergebnis/$nr.md" ] && { log "$nr schon fertig (übersprungen)"; continue; }
    if [ ! -s "pakete/$nr.md" ]; then
      log "$nr arXiv-Suche: $q"
      urls=$(python3 arxiv_suche.py "$q" --n "${n:-4}" --urls-only < /dev/null 2>> verlauf.log || true)
      [ -z "$urls" ] && { log "$nr FEHLER: Keine arXiv-Treffer"; continue; }
      read -ra _uarr <<< "$urls"
      AUF=arxiv thema wissen "$nr" "${_uarr[@]}"
    else
      AUF=arxiv thema wissen "$nr"
    fi
  done 3< <(grep -v '^#' themen_arxiv.tsv | tr '\t' '\037')
fi

if [ "$ART" = gesetze ] || [ "$ART" = alle ]; then
  while IFS=$'\037' read -r nr such urls wozu <&3; do
    [ -z "$nr" ] && continue
    [ -n "$NUR" ] && [ "$NUR" != "$nr" ] && continue
    [ -z "$urls" ] && continue
    read -ra _uarr <<< "$urls"
    AUF=gesetze thema wissen "$nr" "${_uarr[@]}" --suche "$such"
  done 3< <(grep -v '^#' themen_gesetze.tsv | tr '\t' '\037')
fi

if [ "$ART" = standards ] || [ "$ART" = alle ]; then
  while IFS=$'\037' read -r nr org such urls wozu <&3; do
    [ -z "$nr" ] && continue
    [ -n "$NUR" ] && [ "$NUR" != "$nr" ] && continue
    [ -z "$urls" ] && continue
    read -ra _uarr <<< "$urls"
    AUF=standards thema wissen "$nr" "${_uarr[@]}" --suche "$such"
  done 3< <(grep -v '^#' themen_standards.tsv | tr '\t' '\037')
fi

if [ "$ART" = oss ] || [ "$ART" = alle ]; then
  while IFS=$'\037' read -r nr q n wozu <&3; do
    [ -z "$nr" ] && continue
    [ -n "$NUR" ] && [ "$NUR" != "$nr" ] && continue
    [ -s "ergebnis/$nr.md" ] && { log "$nr schon fertig (übersprungen)"; continue; }
    if [ ! -s "pakete/$nr.md" ]; then
      log "$nr GitHub/HuggingFace-Suche: $q"
      urls=$(python3 oss_suche.py "$q" --n "${n:-3}" --urls-only < /dev/null 2>> verlauf.log || true)
      [ -z "$urls" ] && { log "$nr FEHLER: Keine GitHub/HF-Treffer"; continue; }
      read -ra _uarr <<< "$urls"
      AUF=oss thema wissen "$nr" "${_uarr[@]}"
    else
      AUF=oss thema wissen "$nr"
    fi
  done 3< <(grep -v '^#' themen_oss.tsv | tr '\t' '\037')
fi

if [ "${OHNE_ANREICHERN:-0}" = "1" ]; then
  log "Sammle & importiere Einzeldokumente (schnell, ohne Einzel-LLM-Schleife)..."
  python3 ../pipeline/einzel_pipeline.py --import-schnell < /dev/null >> verlauf.log 2>&1 || true
fi
sammeln
if [ "${OHNE_UEBERSETZ:-0}" != "1" ]; then
  log "Übersetze ALLE nicht-deutschen Titel, Abstracts, Aussagen & Akteure ins Deutsche..."
  python3 ../pipeline/uebersetze_de.py >> verlauf.log 2>&1 || true
fi
log "Baue Wissensgraph & Windows-Export..."
python3 ../pipeline/graph_builder.py >> verlauf.log 2>&1 || true
if [ -f ../pipeline/export_windows.py ]; then
  python3 ../pipeline/export_windows.py >> verlauf.log 2>&1 || true
fi
log "LAUF FERTIG ($ART)"
