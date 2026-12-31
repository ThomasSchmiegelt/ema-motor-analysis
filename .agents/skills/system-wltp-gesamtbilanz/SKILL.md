---
name: system-wltp-gesamtbilanz
description: >-
  Berechnet das gekoppelte 3-in-1-E-Achsen-Wirkungsgradkennfeld eta_ges(n, T) und den
  WLTP-Verbrauch (kWh/100 km) (P1-System) aus allen Einzelverlusten der 3-in-1-E-Achse:
  E-Motor (Kupfer/Eisen/Magnet aus P0), 800-V-SiC-Inverter (P4), Luftspalt- & Sperrluftverluste
  (P5a), Planetengetriebe Verzahnung/Lager/Planschen (P6 & P5b) sowie Nebenaggregate (P2).
  Vergleicht direkt Serie ohne Sperrluft/Nasssumpf gegen die optimierte 3-in-1-E-Achse.
  CPU-only (<5 s). Immer verwenden für Gesamtwirkungsgrad, Kennfeld oder WLTP-Reichweite.
---

# 3-in-1-Gesamtsystem-Kennfeld & WLTP-Verbrauch (`P1-System`)

Dieser Skill führt alle Einzelverluste der fertigen 3-in-1-E-Achse (`20261230_113128`) zu einem
ehrlichen **System-Wirkungsgradkennfeld `η_ges(n, T)`** und einer **WLTP-Class-3b-Verbrauchsbilanz**
zusammen — **100 % CPU-only (< 5 s)**.

## Ausführung (1 Befehl — Token-sparend für Hydrogen / Muse)

```bash
python3 .agents/skills/system-wltp-gesamtbilanz/scripts/run_system_wltp.py \
  --projekt 20261230_113128
```

## Erzeugte Ergebnisse in `~/cae_projekte/<pid>/charts/`

| Datei | Inhalt |
|---|---|
| `system_wltp_ergebnis.json` | Systemwirkungsgrad `η_ges` (Bestpunkt, S1 `200 kW`, WLTP-Mittel), WLTP-Verbrauch `kWh/100 km` & Reichweiten-Gewinn (mit vs. ohne Sperrluft + Getriebe-Trockensumpf) |
| `system_wltp_analyse.png` | 4-Panel-Plot: 2D-Wirkungsgradkennfeld `η_ges(n, T)`, Verlustkaskade @ `200 kW S1`, Verlustkaskade @ `130 km/h Autobahn`, WLTP-Verbrauchsvergleich Baseline vs. Optimiert |
| `system_wltp_bericht.md` | Kompakter Gesamtsystem-Abschlussbericht |
