---
name: wasserkuehlung-reihenschaltung
description: >-
  Berechnet die komplette Wasser/Glykol-Reihenschaltung (P2-Wasser) der 3-in-1-E-Achse:
  LE-Einlass (DN 16) -> 60-Pin-Fin-Kühlkammer (Ø 5,2x12 mm unter 6 SiC-Modulen & DC-Link)
  -> interner vertikaler Ø 16-mm-O-Ring-Übergabekanal (z=-80 mm) -> 6-Kanal-Stator-Wassermantel
  -> Stator-Auslass (DN 20). Stufe 1: hydraulisches Druckverlustnetzwerk & CHT-Temperaturkaskade
  (CPU, <5 s); Stufe 2 (--cfd3d): 3D-FluidX3D-GPU-CFD auf den realen CAD-STLs (über
  gpu_exklusiv.sh VRAM-sicher neben Ollama). Immer verwenden bei Wasserkühlung, Pin-Fin-Druckverlust
  oder SiC-/Stator-Kühlleistung.
---

# Wasserkühlung Reihenschaltung LE → Stator (`P2-Wasser`)

Dieser Skill analysiert den gesamten 50/50-Wasser/Glykol-Kühlkreislauf der 3-in-1-E-Achse
(`20261230_113128`) in zwei Stufen:
- **Stufe 1 (CPU, ~3 s):** Vollständiges hydraulisches Druckverlustnetzwerk (`6..18 l/min`,
  Zukauskas-Pin-Fin-Korrelation + interne `Ø 16 mm`-Übergabe-`ζ`-Verluste + Dean-Zahl-Verstärkung
  in den 6 Stator-Ringkanälen) und thermische Kaskade (`65 °C` Eintritt → `T_j,SiC`, `T_DCLink`,
  `T_Wasser,Mitte`, `T_Stator,Joch`, `T_Wasser,Aus`).
- **Stufe 2 (`--cfd3d`, RTX 3090 via `gpu_exklusiv.sh`):** 3D-FluidX3D-LBM-Strömungsrechnung
  direkt auf den CAD-STLs (`LE_CoolerHousing.stl`, `Housing_InnerSleeve.stl`, `Housing_OuterBody.stl`)
  zur Prüfung von Pin-Fin-Gleichverteilung und Übergabekanal-Strahl.

## Verbindliche Regeln

1. **VRAM-Winterschlaf bei `--cfd3d`:** Sobald `--cfd3d` genutzt wird, ZWINGEND über
   `gpu_exklusiv.sh` starten, damit Ollama (`muse`) sauber aus dem RTX-3090-VRAM entladen wird!
2. **Niemals `cae_orchestrator/ema_*.py` ändern.** Ausgaben ausschließlich in `~/cae_projekte/<pid>/charts/`.

## Ausführung (1 Befehl — Token-sparend für Hydrogen / Muse)

```bash
# Stufe 1: Hydraulik- & CHT-Temperaturstudie (6..18 l/min, CPU, ~3 s):
python3 .agents/skills/wasserkuehlung-reihenschaltung/scripts/run_wasserkuehlung_studie.py \
  --projekt 20261230_113128

# Stufe 2 (optional): 3D-FluidX3D-GPU-CFD der Pin-Fin-Kammer + internem Uebergabekanal:
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/wasserkuehlung-reihenschaltung/scripts/run_wasserkuehlung_studie.py \
  --projekt 20261230_113128 --cfd3d --vdot-lmin 12.0
```

## Erzeugte Ergebnisse in `~/cae_projekte/<pid>/charts/`

| Datei | Inhalt |
|---|---|
| `wasserkuehlung_ergebnis.json` | Druckverluste je Teilstrecke (`Δp_Einlass`, `Δp_PinFin`, `Δp_Intern16`, `Δp_Stator6K`, `Δp_Auslass`), Pumpenleistung, `h_PinFin`, `h_Stator`, `T_j,SiC`, `T_DCLink`, `T_Stator`, optimaler Volumenstrom |
| `wasserkuehlung_analyse.png` | 4-Panel-Plot: Druckverlust-Aufteilung über `6..18 l/min`, Temperaturkaskade entlang der Reihenschaltung, `T_j,SiC` & `T_DCLink` vs. Volumenstrom, Wärmeübergang `h` & Pumpenleistung |
| `wasserkuehlung_bericht.md` | Ingenieurbericht mit Auslegungs-Ampel |

## Abnahmekriterien (Gates)

- **Gesamtdruckverlust bei Nennvolumenstrom (`12 l/min`):** `Δp_ges <= 250 mbar` (Pumpenleistung `< 10 W` hydraulisch).
- **SiC-Sperrschichttemperatur (`S1`, `P_V,LE = 3,0 kW`):** `T_j,SiC <= 150 °C` (Limit `175 °C`).
- **800-V-DC-Link-Folienkondensator:** `T_DCLink <= 95 °C` (Limit `105 °C`).
- **Stator-Joch-Oberfläche (`P_V,Stator = 6,5 kW`):** `T_Stator,Joch <= 115 °C`.
