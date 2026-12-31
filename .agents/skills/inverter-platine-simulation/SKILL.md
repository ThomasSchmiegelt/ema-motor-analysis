---
name: inverter-platine-simulation
description: >-
  Simuliert die 800-V-SiC-Leistungselektronik und Platinen-Baugruppe (P4-Platine) der
  3-in-1-E-Achse (6x SiC-MOSFET-Halbbrücken, 600-uF-DC-Link, 3x CNC-Cu-Busbars, 3x B-HV-Bolzen,
  Gate-Driver- & Control-PCB): berechnet Schalt-/Leitungsverluste (f_sw=20 kHz), DC-Link-Rippel,
  L_stray-Abschaltüberschwinger V_DS,peak (mit ngspice oder zeitdiskretem RLC-Schaltmodell),
  Stromtragfähigkeit der Busbars & PCB-Leiterbahnen nach IPC-2152 sowie Luft-/Kriechstrecken
  nach IEC 60664-1 (800 V DC). CPU-only (<5 s). Immer verwenden bei Inverter-, SiC-, DC-Link-,
  Busbar- oder Platinensimulation.
---

# 800-V-SiC-Inverter- & Platinensimulation (`P4-Platine`)

Dieser Skill simuliert die elektrische, thermische und isolationskoordinatorische Auslegung der
integrierten 800-V-SiC-Leistungselektronik (`20261230_113128`) — **100 % CPU-only (< 5 s)**:
1. **Halbbrücken-Schalttransiente (`L_stray = 18 nH`, `R_g = 2,2 Ω`, `di/dt = 6,5 A/ns`):**
   Berechnet Abschaltüberschwinger `V_DS,peak = V_DC + L_stray · di/dt` gegen die `1.200 V`-SiC-Sperrspannung
   (nutzt automatisch lokales `ngspice` / KiCad-`libngspice.so` falls im PATH, sonst exakte
   RLC-ODE-Integration mit identischer Physik).
2. **3-Phasen-SVPWM-Verlust- & DC-Link-Rippel-Analyse (`200 kW S1 @ 260 A RMS` & `Peak @ 420 A RMS`, `f_sw = 20 kHz`):**
   Leitungsverluste `P_cond`, Schaltverluste `P_sw`, DC-Link-Rippelstrom `I_C,RMS`, Spannungsrippel `ΔV_DC`,
   Kondensator-Eigenerwärmung `P_ESR`, Gesamtwirkungsgrad `η_LE`.
3. **Busbar-, HV-Bolzen- & PCB-Prüfung (`IPC-2152` & `IEC 60664-1`):**
   Prüft Stromdichte und Erwärmung der 3 CNC-AC-Busbars (`12 × 3,5 mm = 42 mm²`), der 3 B-HV-Bolzen
   (`Ø 9 mm = 63,6 mm²`), der Gate-Driver-Leiterbahnen (`70 µm Cu`) sowie die Mindest-Luft- und
   Kriechstrecken bei `800 V DC` (`CTI 600` / Verschmutzungsgrad 2).

## Ausführung (1 Befehl — Token-sparend für Hydrogen / Muse)

```bash
python3 .agents/skills/inverter-platine-simulation/scripts/run_platine_inverter.py \
  --projekt 20261230_113128
```

## Erzeugte Ergebnisse in `~/cae_projekte/<pid>/charts/`

| Datei | Inhalt |
|---|---|
| `platine_inverter_ergebnis.json` | `P_cond`, `P_sw`, `P_ESR`, `P_Busbar`, `η_LE`, `V_DS,peak`, `I_C,RMS`, `ΔV_DC`, IPC-2152-Busbar/PCB-ΔT, IEC-60664-1-Abstände |
| `platine_inverter_analyse.png` | 4-Panel-Plot: Abschalttransiente `V_DS(t)` mit `L_stray`-Überschwinger, 3-Phasen-Ströme & DC-Link-Spannungsrippel, Verlustaufteilung S1 vs. Peak, `η_LE` über Ausgangsleistung `20..350 kW` |
| `platine_inverter_bericht.md` | Kompakter Elektronik- & EMV-/Isolationsbericht |

## Abnahmekriterien (Gates)

- **Sperrspannungs-Reserve (`1.200 V` SiC):** `V_DS,peak <= 1.050 V` (`>= 150 V` Reserve bei Peak-Abschaltung!).
- **Inverter-Wirkungsgrad S1 (`200 kW`):** `η_LE >= 98,2 %`.
- **DC-Link-Spannungsrippel:** `ΔV_DC <= 20 V` (`< 2,5 %` von `800 V`).
- **AC-Busbar-Stromdichte (`42 mm²`):** `J_S1 <= 7,0 A/mm²`, Eigenerwärmung `< 25 K`.
- **IEC 60664-1 (`800 V DC`, PD2, CTI 600):** Luftstrecke `>= 5,5 mm`, Kriechstrecke `>= 8,0 mm`.
