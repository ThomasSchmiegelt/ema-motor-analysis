---
name: elmer-magnetfeld-studie
description: >-
  Führt die 2D- und 2.5D-Schrägungs-Magnetfeldsimulation (P0) für Hochdrehzahl-E-Maschinen
  mit Gmsh + ElmerSolver (MagnetoDynamics2D, nichtlineares B(H) für NO20 & NdFeB N42EH)
  auf Basis von project.json aus: prüft Sättigung über gestanzten Rotor-Ölkanälen (r=71 mm,
  Ø 6 mm), Drehmoment-Einfluss der 3-mm-L1-Luftscheibe, 4-Stufen-Schrägung (Rastmoment/Welligkeit),
  lokale Entmagnetisierung bei 110 °C und radiale Maxwell-NVH-Kräfte. CPU-only (Ollama/VRAM
  bleibt frei). Immer verwenden bei Elmer-EM-Feld, Sättigungs- oder Entmagnetisierungsprüfung.
---

# 2D/2.5D-Magnetfeldsimulation mit Gmsh + ElmerSolver (`P0`)

Dieser Skill berechnet das nichtlineare Magnetfeld einer radialen PMSM-E-Maschine (Standard:
`20261230_113128`) direkt mit **`gmsh`** + **`ElmerGrid`** + **`ElmerSolver`** (`MagnetoDynamics2D`
+ `MagnetoDynamics2DCalcFields` + `AirGapTorque`) — **100 % lokal auf der CPU** (kein GPU-Konflikt
mit laufendem `muse` / Ollama!).

## Verbindliche Regeln

1. **Keine erfundenen Zahlen:** Jede Kennzahl stammt direkt aus `ElmerSolver`-Ausgaben
   (`elmer_magnetfeld_ergebnis.json`).
2. **Niemals `cae_orchestrator/ema_*.py` ändern.** Alle Ausgaben landen ausschließlich in
   `~/cae_projekte/<pid>/charts/` und `~/cae_projekte/<pid>/elmer_p0/`.
3. **Ehrlicher A/B-Vergleich (ohne vs. mit gestanzten Ölkanälen):** Das Skript rechnet
   automatisch **Variante 0 (ohne Rotor-Ölkanäle)** gegen **Variante 1 (mit `6 × Ø 6 mm`
   gestanzten Gegenstrom-Ölkanälen auf `r = 71 mm`)**, plus **4-Stufen-Schrägung (`8°`)**
   durch 2.5D-Multi-Slice-Überlagerung und `L1`-Luftscheiben-Abzug (`3 mm / 230 mm = 1,30 %`).

## Ausführung (1 Befehl — Token-sparend für Hydrogen / Muse)

```bash
# Schneller Standardlauf (~1-2 min, 1 Polpaar-Sektor, A/B-Vergleich + Schrägung + Entmag):
python3 .agents/skills/elmer-magnetfeld-studie/scripts/run_elmer_magnetfeld.py \
  --projekt 20261230_113128

# Vollständiger Drehwinkel-Sweep (Rastmoment + 4-Stufen-Schrägung, ~3-5 min):
python3 .agents/skills/elmer-magnetfeld-studie/scripts/run_elmer_magnetfeld.py \
  --projekt 20261230_113128 --winkel-schritte 13 --strom-peak-a 420
```

## Erzeugte Ergebnisse in `~/cae_projekte/<pid>/charts/`

| Datei | Inhalt |
|---|---|
| `elmer_magnetfeld_ergebnis.json` | Alle Kennwerte (`B_gap_max`, `B_steg_oelkanal_max`, `T_s1_Nm`, `T_mit_oelkanal_Nm`, `T_mit_L1_Nm`, `Ripple_unskew_pct`, `Ripple_4step_pct`, `H_demag_margin_pct`, `p_rad_max_kPa`) |
| `elmer_magnetfeld_analyse.png` | 4-Panel-Grafik: 2D-`|B|`-Karte am `r=71 mm`-Ölkanal, Luftspalt-`B_r(θ)` + FFT, Drehmomentwelligkeit ungeschrägt vs. 4-Stufen-Schrägung, lokale Entmagnetisierung & NVH-Kraftwelle |
| `elmer_magnetfeld_bericht.md` | Kompakter, zahlenbelegter Ingenieurbericht mit Ampelbewertung |

## Abnahmekriterien (Gates)

- **Brückensättigung über Ölkanälen (`r = 71 mm`):** `B_steg_oelkanal_max < 1,95 T` (NO20-Knie) und Drehmomentverlust durch Ölkanäle `< 1,5 %`.
- **Einfluss `3 mm`-`L1`-Luftscheibe:** `ΔT_L1 ≈ 1,3–1,8 %` (dokumentiert, nicht geschönt).
- **4-Stufen-Schrägung (`8°`):** Drehmomentwelligkeit `< 4,0 %` (Ziel `< 2,5 %`).
- **Lokale Entmagnetisierung (`110 °C`, Peak-Strom):** `H_min > -0,85 · H_cj(110 °C)` (`Reserve > 15 %`).
