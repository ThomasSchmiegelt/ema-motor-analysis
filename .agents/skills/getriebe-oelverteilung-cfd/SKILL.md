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

# Stufe 2b (echte Physik -> VTK -> Blender Frontalblick „transparentes Aluminium“, 30 s Full-HD Rampe 0->20.000 1/min):
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_fluidx3d_blender.py \
    --projekt 20261230_113128 --bilder 360 --schritte 110 --fps 12 --deg-per-frame 6.0 \
    --rpm-start 0 --rpm-end 20000 --helix-deg 18.0 --d-noz-mm 6.6 --lbm-u-jet 0.048 \
    --res-x 1920 --res-y 1080 --samples-video 96 --samples-hero 512 --housing-style alu \
    --out-mp4 getriebe_oelverteilung_3d_alu_30s_0_20krpm_1080p.mp4
```

## Hinweis zu Stufe 2b (FluidX3D + VTK + Blender 4 Cycles CUDA)

- **Arbeitskopie:** `~/fluidx3d_cae_getriebe3d` (Original-`FluidX3D/` bleibt unangetastet!).
- **Physik zuerst (`FluidX3D FP16S`):** `SURFACE + FORCE_FIELD + SUBGRID + VOLUME_FORCE + EQUILIBRIUM_BOUNDARIES` + `TYPE_E|TYPE_F`-Dauerstrahl-Fix auf `256×256×72` (`1,25 mm/Zelle`, `360×110 = 39.600` Schritte ≈ `319 ms`, `~2.800 MLUPS`, `~67 s` GPU-Laufzeit):
  - **Drehzahlrampe `0 → 20.000 1/min` (`--rpm-start 0 --rpm-end 20000`):** Zahnmitnahme skaliert `~n`, Zentrifugalschleudern `~n²`, axiale Ölpumpwirkung der Schrägverzahnung `~n · tan(β)` (`--helix-deg 18.0` im CFD-Kraftfeld; ehrlicher Hinweis: CAD-STLs `Gearbox_*.stl` & `A-06` sind derzeit noch geradverzahnt `β = 0°`!). Live-Drehzahl-HUD wird per `ffmpeg` eingebrannt.
  - **Schlanker Trockensumpf + 7-Uhr-Ölabstreifer + aktive 6-Uhr-Absaugung:** Reduzierte Einspritzmenge (`Ø 6,6 mm`, `U = 0,048`), tangentialer `TYPE_S`-Ölabstreifer bei 7 Uhr (`x ∈ [-40,-33] mm, y ∈ [115,134] mm`) und aktiver 6-Uhr-Saugtrichter in das blau hervorgehobene `Sump_SuctionManifold` erreichen **exaktes Massengleichgewicht (`~184 mL`, `im_sumpf = 2.175` Zellen)** ohne Überflutung.
  - **Keine statische Voxelisierung umlaufender Zahnräder!** Statisch gevoxelte `Gearbox_Planets.stl` (`0°/90°/180°/270°`) erzeugen in den ersten Frames einen künstlichen **Sägezahn-Abdruck im Öl**, der in der Luft stehen bleibt, sobald sich die Planeten weiterdrehen. Stattdessen nur glatte achsensymmetrische Festkörper (`r < 24,5 mm` dichte Lagerbohrung, `r <= 31,2 mm` Sonnenkern in der Zahnbreite, `r >= 129,5 mm` Hohlrad-Fußkreis mit 6-Uhr-Trockensumpf-Abfluss).
  - **Pro Frame mit Blender synchronisiertes, umlaufendes `FORCE_FIELD` (`lbm.F.write_to_device()`):** Vor jedem Frame-Schritt `k` werden die 4 Planeten-Kraftfelder auf exakt `th_mid = (k - 0,5) · DEG_PER_FRAME` verschoben (identisch zu Blenders Willis-Kinematik `CarrierPivot +θ`, `Sun +5θ`, `Planet_m -112/42·θ` → `0,000°` Zahnschlupf; bei `160 × 2,25°` genau `360°` Trägerumlauf!).
  - **Kraftfreie, abrissfeste Spritzdüsen (`SURFACE`-Regel):** Die 4 Düsen (`r = 124 mm`, `z = 232 mm` am Messing-Spritzring, `Ø 7,4 mm` ≈ `6` Zellen) **vor** `r_outer` initialisieren und ihre Mündungszone (`s_back ∈ [-5, 6,5]`) im `update_orbiting_force_field()` **zwingend kraftfrei** halten — sonst drückt ein vorbeiziehendes Planeten-Kraftfeld den `TYPE_E|TYPE_F`-Strahl ab Frame ~20 komplett ab!
  - **Pflicht-Vorabcheck (`--hero-only`):** Immer zuerst `--hero-only` rendern (prüft sowohl **Frame 10** `*_early.png` auf Null-Zahnabdruck als auch **Frame 115** `*_still.png` auf kontinuierliche 4 Strahlen + Ölmenge + Renderzeit je Frame), bevor 160+ Full-HD-Frames laufen!
- **Darstellung (`Blender 4 Cycles CUDA` via `blender-cad-rendering`):** Direkter **Frontalblick** auf alle 4 Planeten, Sonne und Hohlrad, **100 % ungeschnittene** Bauteile, **„transparentes Aluminium“** (`make_transparent_alu_mat()`, `LightPath`-Bypass), `visible_camera = False` für alle Studio-`AREA`-Lichter (verhindert weißes Hintergrundrechteck durch `Fill`!), `18CrNiMo7-6`-Satin-Stahl, `128 spp` Full-HD Video (`~6,3 s/Frame`) / `512 spp` Full-HD-Hero (`~23 s`).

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
