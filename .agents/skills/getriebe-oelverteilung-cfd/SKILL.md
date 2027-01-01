---
name: getriebe-oelverteilung-cfd
description: >-
  Untersucht die Ölverteilung, Plansch-/Quetschverluste und Trockensumpf-Absaugung im
  integrierten koaxialen Planetengetriebe (P5-Getriebe, i=5,000, 20.000/4.000 1/min,
  4 Spritzdüsen + 3. Getriebe-Ölsumpftasche): Stufe 1 berechnet Plansch-, Windage- &
  Sumpf-Rückförderbilanz (Nasssumpf vs. Trockensumpf, CPU <5 s); Stufe 2 (--cfd3d)
  startet eine GPU-beschleunigte 3D-FluidX3D-Simulation (Free-Surface/Partikel + rotierende
  Sonne/Planeten/Träger) VRAM-sicher über gpu_exklusiv.sh neben Ollama. Immer verwenden bei
  Getriebe-Ölverteilung, Planschverlusten oder Spritzschmierung.
---

# 3D-Ölverteilung & Planschverluste im Planetengetriebe (`P5-Getriebe`)

Dieser Skill analysiert Schmierung, Ölverteilung, Planschverluste und die Trockensumpf-Absaugung
im integrierten koaxialen Planetengetriebe (`20261230_113128`, `z_S = 28`, `4× z_P = 42`,
`z_H = 112`, `n_Sonne = 20.000 1/min`, `n_Träger = 4.000 1/min`):
- **Stufe 1 (CPU, ~3 s):** Vergleicht **Nasssumpf (Tauchschmierung)** vs. **Trockensumpf +
  4 Eingriffs-Spritzdüsen (`4..8 l/min` Low-Visc ATF)** über `2.000..20.000 1/min` (Changenet-
  & Terekhov-Planschverluste, Quetschverluste `P_squeeze`, Düsen-Auftreffgeschwindigkeit vs.
  Zahn-Umfangsgeschwindigkeit `v_jet / v_t`, Absaugbilanz am `Ø 18 mm`-Getriebesumpf).
- **Stufe 2 (`--cfd3d`, RTX 3090 via `gpu_exklusiv.sh`):** 3D-FluidX3D-GPU-CFD direkt auf dem
  realen Getriebe-Innenraum (`Gearbox_Housing_A.stl`, `Gearbox_Sun.stl`, `Gearbox_Planets.stl`,
  `Gearbox_Carrier.stl`) mit aktiver Spritzöl-Einspritzung und Sumpf-Absaugung.

## Verbindliche Regeln

1. **VRAM-Winterschlaf bei `--cfd3d`:** IMMER über `gpu_exklusiv.sh` ausführen, damit
   `muse` (Ollama) vor dem RTX-3090-Lauf sauber entladen und danach automatisch wieder geweckt wird!
2. **Niemals `cae_orchestrator/ema_*.py` ändern.** Alle Ergebnisse landen in `~/cae_projekte/<pid>/charts/`.

## Ausführung (1 Befehl — Token-sparend für Hydrogen / Muse)

```bash
# Stufe 1: Plansch-, Spritz- & Trockensumpf-Bilanz (2.000..20.000 1/min, CPU, ~3 s):
python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_oel_cfd.py \
  --projekt 20261230_113128

# Stufe 2 (optional): 3D-FluidX3D-GPU-CFD-Konfigurationsdatei:
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_oel_cfd.py \
  --projekt 20261230_113128 --cfd3d --oel-lmin 6.0

# Stufe 2b (echte Physik -> VTK -> Blender Frontalblick „transparentes Aluminium“):
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_fluidx3d_blender.py \
    --projekt 20261230_113128 --bilder 64 --schritte 260 --housing-style alu --samples-video 160 --samples-hero 512
```

## Hinweis zu Stufe 2b (FluidX3D + VTK + Blender 4 Cycles CUDA)

- **Arbeitskopie:** `~/fluidx3d_cae_getriebe3d` (Original-`FluidX3D/` bleibt unangetastet!).
- **Physik zuerst (`FluidX3D FP16S`):** `SURFACE + FORCE_FIELD + SUBGRID + VOLUME_FORCE + EQUILIBRIUM_BOUNDARIES` + `TYPE_E|TYPE_F`-Dauerstrahl-Fix auf `256×256×72` (`1,25 mm/Zelle`, `64×260 = 16.640` Schritte ≈ `134 ms`, `~3.900 MLUPS`):
  - 4 tangentiale Eingriffs-Spritzdüsen auf die 4 Sonnen-/Planeten-Zwickel (`r=42 mm`, **kein Öl ins zentrale Lager**, Wellenbohrung `r < 24,5 mm` dicht!).
  - Epizyklisches `FORCE_FIELD` (Sonne CW `(-y,+x)`, 4 Planeten CCW + Zentrifugal-Abschleudern, Sumpf-Mitnahme CW bei 6 Uhr nach links `-u_x`; `MOVING_BOUNDARIES` darf **nicht** zusammen mit `SURFACE` genutzt werden wegen `TYPE_MS = TYPE_S | TYPE_E`).
- **Darstellung (`Blender 4 Cycles CUDA` via `blender-cad-rendering`):** Direkter **Frontalblick** auf alle 4 Planeten, Sonne und Hohlrad, **100 % ungeschnittene** Bauteile, **„transparentes Aluminium“** (`make_transparent_alu_mat()`, `LightPath`-Bypass), `18CrNiMo7-6`-Satin-Stahl, `160 spp` Video / `512 spp` Full-HD-Hero.

## Erzeugte Ergebnisse in `~/cae_projekte/<pid>/charts/`

| Datei | Inhalt |
|---|---|
| `getriebe_oel_ergebnis.json` | Plansch- & Windage-Verluste Nasssumpf vs. Trockensumpf (`2..20 krpm`), Quetschverluste, Düsen-Auslegung (`v_jet`, `Δp_Düse`, `v_jet/v_t`), Sumpf-Absauggeschwindigkeit & thermische Bilanz `ΔT_ATF` |
| `getriebe_oel_analyse.png` | 4-Panel-Plot: Nasssumpf vs. Trockensumpf Verluste über Drehzahl, Verlustaufteilung bei `20.000 1/min`, Düsenstrahl-Penetration vs. Umfangsgeschwindigkeit, Öltemperaturhub `ΔT_ATF` über Volumenstrom |
| `getriebe_oel_bericht.md` | Kompakter Ingenieurbericht mit konstruktiver Empfehlung |

## Abnahmekriterien (Gates)

- **Trockensumpf-Plansch-/Windage-Verluste bei `20.000 1/min`:** `< 650 W` (vs. `> 4 kW` im Nasssumpf!).
- **Öl-Temperaturhub im Getriebe (`S1`):** `ΔT_ATF <= 20 K` (bei `6 l/min` Low-Visc ATF).
- **Absaug-Geschwindigkeit am `Ø 18 mm`-Getriebesumpf:** `v_saug <= 1,2 m/s` (kavitationsfrei).
- **Spritzstrahl-Geschwindigkeit:** `v_jet >= 12 m/s` (`p_Düse ≈ 1,8–2,5 bar`, überwindet Windage-Grenzschicht).
