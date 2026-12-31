---
name: thermik-temperaturverteilung
description: >-
  Berechnet die räumliche 2D-Temperaturverteilung T(x,y) und 30-s-Peak-Aufheizung (P2-Thermik)
  der kompletten E-Maschine (Stator, Hairpins, Nomex-Liner, Luftspalt, NdFeB-Magnete, Rotor mit
  gestanzten r=71-mm-Gegenstrom-Ölkanälen, Hohlwelle, 6-Kanal-Wassermantel) mit Gmsh +
  ElmerSolver (HeatSolve) sowie die Pin-Fin-Optimierung der 800-V-SiC-LE (12 mm vs. 4 mm Kanal).
  CPU-only (Ollama/VRAM bleibt frei). Immer verwenden bei Temperaturverteilung, Magnettemperatur,
  Hotspot-Prüfung oder thermischer A/B-Bewertung der Kühlkanäle.
---

# Räumliche Temperaturverteilung (`Gmsh + Elmer HeatSolve`) (`P2-Thermik`)

Dieser Skill berechnet die **stationäre 2D-Temperaturverteilung `T(x, y)`** im Querschnitt der
E-Maschine (`20261230_113128`) direkt mit **`Gmsh` + `ElmerSolver` (`HeatSolve`)** (Fallback:
10-Knoten-LPTN falls Mesher fehlt) sowie die **transiente 30-s-Peak-Aufheizung** und den
**A/B-Vergleich** zwischen:
- **Variante A:** ohne Rotor-Ölkanäle & mit `2 %` Luftspalt-Ölnebel (`20,2 kW` Luftspaltverlust),
- **Variante B:** mit `6 × Ø 6 mm` gestanzten Gegenstrom-Ölkanälen (`r = 71 mm`) + `L1`-Sperrluft (`2,52 kW`).

Zudem rechnet das Skript die **Pin-Fin-Höhenoptimierung (`12 mm → 4 mm`, dichtere Pins)** für die
800-V-SiC-LE nach, um den Befund aus `P2-Wasser` (`T_j,SiC = 220 °C`) konstruktiv unter `145 °C`
zu lösen. **100 % CPU-only** (kein GPU-Konflikt mit `muse` / Ollama!).

## Ausführung (1 Befehl — Token-sparend für Hydrogen / Muse)

```bash
# Vollständige 2D-Elmer-Temperaturkarte + 30-s-Peak + Pin-Fin-Optimierung (~45 s CPU):
python3 .agents/skills/thermik-temperaturverteilung/scripts/run_thermik_verteilung.py \
  --projekt 20261230_113128

# Schneller 10-Knoten-LPTN- + Pin-Fin-Lauf ohne Elmer-Vernetzung (~3 s CPU):
python3 .agents/skills/thermik-temperaturverteilung/scripts/run_thermik_verteilung.py \
  --projekt 20261230_113128 --nur-lptn
```

## Erzeugte Ergebnisse in `~/cae_projekte/<pid>/charts/`

| Datei | Inhalt |
|---|---|
| `temperaturverteilung_ergebnis.json` | `T_max` / `T_mittel` für Hairpins, Statorzahn, Statorjoch, Magnete (Var A vs. Var B), Rotor-Ölkanalwand, 30-s-Peak-Endtemperaturen & optimierte SiC-Pin-Fin-Tabelle |
| `temperaturverteilung_analyse.png` | 4-Panel-Plot: 2D-Elmer-Temperaturkarte `T(x,y)` (Var B), A/B-Balkenvergleich (ohne vs. mit Rotor-Öl & Sperrluft), 30-s-Peak-Aufheizkurve, SiC-`T_j` über Pin-Fin-Kanalhöhe `3..12 mm` |
| `temperaturverteilung_bericht.md` | Kompakter Ingenieurbericht mit thermischen Gates |

## Abnahmekriterien (Gates)

- **Magnete (`NdFeB N42EH`):** `T_mag,max <= 120 °C` (S1) / `<= 135 °C` (30 s Peak; Limit `180 °C`, Entmag-Schwelle `140 °C`).
- **Hairpin-Wicklung (Klasse H `180 °C`):** `T_wick,max <= 155 °C` (S1) / `<= 175 °C` (Peak).
- **Optimierte LE-Pin-Fin-Kammer (`4 mm` Kanalhöhe):** `T_j,SiC <= 145 °C` bei `Δp_PinFin <= 55 mbar`.
