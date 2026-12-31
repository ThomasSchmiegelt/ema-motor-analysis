---
name: getriebe-lager-mechanik
description: >-
  Berechnet Verzahnungs- und Lagerkräfte sowie Sicherheiten und Lebensdauern (P6-Mechanik)
  für die 3-in-1-E-Achse mit integriertem koaxialem Planetengetriebe (i=5,000, m=2,25 mm,
  z_S=28, 4x z_P=42, z_H=112, b=46 mm, 18CrNiMo7-6) nach DIN 3990 (F_t, F_r, K_gamma,
  sigma_H, sigma_F, S_H, S_F, Verzahnungsverluste) und ISO 281 (Lagerkräfte, n*d_m, L_10h
  für 2x Hybridlager 6012, 4x Planeten-Nadellager, Abtriebslager 6016) inkl. optionaler
  CalculiX-FEM-Zahnfuß-/Hohlwellen-Prüfung. CPU-only, schnell (<10 s). Immer verwenden bei
  Getriebe-, Zahnkraft-, Lagerkraft- oder Lebensdauerfragen.
---

# Verzahnungs- & Lagerkräfte (`DIN 3990` / `ISO 281` / `CalculiX`) (`P6-Mechanik`)

Dieser Skill berechnet sämtliche **Zahnkräfte, Flankenpressungen, Zahnfußspannungen,
Verzahnungsverluste und Lagerlebensdauern** des integrierten koaxialen Planetengetriebes
(`i = 5,000`) und der gesamten Rotor-/Abtriebswellen-Lagerung — **100 % CPU-only** (< 10 s;
optional mit `CalculiX ccx` Zahnfuß-/Torsions-FEM in ~15 s).

## Verbindliche Regeln

1. **Geometrie-Konsistenz:** Verwendet exakt die realen 3D-CAD-Daten der 3-in-1-E-Achse
   (`m = 2,25 mm`, `z_S = 28`, `z_P = 42`, `z_H = 112`, `N_p = 4`, `b = 46 mm`, `α_n = 20°`,
   `18CrNiMo7-6`, `60 HRC`; Lager `2× 6012 Hybrid`, `4× Planeten-Nadellager Ø 24×32×42`,
   `1× 6016 Abtrieb`; Hohlwelle `Ø 44/32 mm` am Sonnenrad-Stecksitz).
2. **S1- UND Peak-Lastfall prüfen:** Bewertet sowohl Dauerbetrieb (`S1: 320 Nm @ 20.000 1/min` →
   `1.600 Nm @ 4.000 1/min`) als auch Spitzenlast (`Peak: 580 Nm @ 8.000 1/min` →
   `2.900 Nm @ 1.600 1/min`) sowie realistische WLTP-Kollektiv-Lebensdauer.
3. **Niemals `cae_orchestrator/ema_*.py` ändern.** Alle Ergebnisse landen in
   `~/cae_projekte/<pid>/charts/`.

## Ausführung (1 Befehl — Token-sparend für Hydrogen / Muse)

```bash
# DIN 3990 + ISO 281 + Wellen-Torsion (~3 s):
python3 .agents/skills/getriebe-lager-mechanik/scripts/run_getriebe_lager_mechanik.py \
  --projekt 20261230_113128

# Zusätzlich mit CalculiX-ccx-FEM-Kontrolle der gestuften Hohlwelle am Sonnenrad (~15 s):
python3 .agents/skills/getriebe-lager-mechanik/scripts/run_getriebe_lager_mechanik.py \
  --projekt 20261230_113128 --mit-ccx
```

## Erzeugte Ergebnisse in `~/cae_projekte/<pid>/charts/`

| Datei | Inhalt |
|---|---|
| `getriebe_lager_ergebnis.json` | Alle Zahnkräfte (`F_t, F_r`), `σ_H, σ_F, S_H, S_F` (Sonne-Planet & Planet-Hohlrad), Wirkungsgrad `η_G(n)`, alle Lagerkräfte, `n·d_m`, `L_10h` (S1 & WLTP), Hohlwellen-Torsionssicherheit |
| `getriebe_lager_analyse.png` | 4-Panel-Plot: DIN-3990-Sicherheiten S1/Peak, Kraft- & Lagerlast-Verteilung entlang Z, Lager-`L_10h` & `n·d_m`-Auslastung, Getriebe-Verluste & Wirkungsgrad über Drehzahl |
| `getriebe_lager_bericht.md` | Kompakter Ingenieurbericht mit kritischen Engstellen & Empfehlungen |

## Abnahmekriterien (Gates)

- **DIN 3990:** `S_H >= 1,25` (S1) / `>= 1,05` (Peak); `S_F >= 1,50` (S1) / `>= 1,20` (Peak).
- **ISO 281:** `L_10h,WLTP >= 5.000 h` (~`250.000 km` Pkw-Fahrzyklus) an jedem Lager; Drehzahlkennwert `n·d_m <= 1,8 Mio. mm/min` (Hybrid `6012` mit Öleinspritzung).
- **Hohlwelle (`Ø 44/32 mm` am Sonnenrad, `42CrMo4`):** Torsionssicherheit `S_tau >= 2,0` (S1) / `>= 1,4` (Peak).
