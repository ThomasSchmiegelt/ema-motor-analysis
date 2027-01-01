---
name: getriebe-oelverteilung-cfd
description: >-
  Untersucht Ölverteilung, Plansch-/Quetschverluste, Trockensumpf-Absaugung und
  Drehzahlrampen (0–20.000 1/min) im integrierten koaxialen Planetengetriebe
  (P5-Getriebe, i=5,000, z_S=28, 4x z_P=42, z_H=112, 4 Spritzdüsen + 7-Uhr-Ölabstreifer +
  6-Uhr-Absaugung): Stufe 1 berechnet die Plansch- & Trockensumpf-Bilanz (CPU <5 s);
  Stufe 2b führt die echte 3D-FluidX3D-LBM -> VTK -> Blender-4-Full-HD-Simulation mit
  Kontextschutz (--kompakt), automatischem Ollama-VRAM-Winterschlaf und 6 JSON-Abnahme-Gates
  direkt für lokale Agenten (Muse / Hydrogen / PI / Hermes) aus.
---

# 3D-Ölverteilung, Drehzahlrampe & Trockensumpf im Planetengetriebe (`P5-Getriebe`)

Dieser Skill ist **direkt für lokale Agenten (`muse-glimmer-1.5:ctx100k`, `hydrogen`, PI, Hermes)**
ausgelegt: **ein Preset-Befehl**, **kompakte JSON-Ausgabe (< 30 Zeilen, kein Kontext-Überlauf!)**,
**automatischer VRAM-Winterschlaf auf der RTX 3090** und **harte PASS/FAIL-Gates**.

## 1. Welcher Modus wofür? (Entscheidungsbaum für Muse)

| Aufgabe | Befehl / Preset | Laufzeit | Ausgabedatei |
|---|---|---|---|
| **Verlust- & Druckbilanz** (Nasssumpf vs. Trockensumpf, `ΔT_ATF`, `v_jet`, `v_saug`) | Stufe 1 (`run_getriebe_oel_cfd.py`, CPU) | **~3 s** | `charts/getriebe_oel_ergebnis.json` |
| **Schneller 3D-CFD-Check** (3 Full-HD-Kontrollbilder: `1.250 / 10.000 / 17.500 rpm`) | Stufe 2b `--preset test --kompakt` | **~2 min** | `charts/getriebe_oel_cfd3d_ergebnis.json` + 3 PNGs |
| **15-s-Full-HD-Drehzahlrampe** (`0 → 20.000 rpm`, `180` Frames @ `12 fps`) | Stufe 2b `--preset rampe15s --kompakt` | **~17 min** | `charts/getriebe_oelverteilung_3d_alu_15s_0_20krpm_1080p.mp4` |
| **30-s-Full-HD-Drehzahlrampe** (`0 → 20.000 rpm`, `360` Frames @ `12 fps`, `3` Trägerumläufe) | Stufe 2b `--preset rampe30s --kompakt` | **~35 min** | `charts/getriebe_oelverteilung_3d_alu_30s_0_20krpm_1080p.mp4` |
| **10-s-Full-HD-Volldrehzahl** (`20.000 rpm` konstant, `160` Frames @ `16 fps`) | Stufe 2b `--preset video10s --kompakt` | **~20 min** | `charts/getriebe_oelverteilung_3d_alu_10s_1080p.mp4` |
| **Nur 3D-Physik-Messwerte + 4-Panel-Plot** (`v`, `S/V`, Blasen, `P_CFD [W]`, `Q_saug`, ohne Video) | Stufe 2b `--preset rampe30s --nur-messwerte --kompakt` | **~2 min** | `charts/getriebe_oel_cfd3d_messwerte.png` + JSON |
| **Nur bestehende Rechnung prüfen** (ohne GPU-Lauf, sofortige Gates) | Stufe 2b `--preset rampe30s --nur-auswerten` | **< 1 s** | `charts/getriebe_oel_cfd3d_ergebnis.json` |

---

## 2. Ausführung (Copy-Paste für Muse / PI / Hermes)

Immer aus der Repo-Wurzel `/home/cae/cae_projekte/hermes/ai-workspace` ausführen:

```bash
# A) Stufe 1 — Analytische Plansch-, Spritz- & Trockensumpf-Bilanz (CPU, ~3 s):
cd /home/cae/cae_projekte/hermes/ai-workspace
python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_oel_cfd.py \
  --projekt 20261230_113128

# B) Stufe 2b — Schneller 3D-GPU-CFD-Vorabcheck (FluidX3D + VTK + 3 Full-HD-Kontrollbilder, ~2 min):
cd /home/cae/cae_projekte/hermes/ai-workspace
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_fluidx3d_blender.py \
    --projekt 20261230_113128 --preset test --kompakt

# C) Stufe 2b — Volles 30-s-Full-HD-Rampen-Video (0 -> 20.000 rpm, 7-Uhr-Abstreifer, 6-Uhr-Absaugung, ~35 min):
cd /home/cae/cae_projekte/hermes/ai-workspace
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_fluidx3d_blender.py \
    --projekt 20261230_113128 --preset rampe30s --kompakt
```

> **Kontext- & VRAM-Schutz (automatisch eingebaut):**
> - `--kompakt` leitet die sonst ~2,8 MB lange FluidX3D-/Blender-Ausgabe sauber in `~/cae_projekte/<pid>/cfd_getriebe_oel/lauf.log` um und druckt **nur ~25 Zeilen kompaktes JSON + `MUSE_GATES: 6/6 PASS`** → kein `ctx100k`-Überlauf!
> - `gpu_exklusiv.sh` (und zusätzlich ein eingebauter Selbstschutz im Skript) legt Ollama/Muse vor dem RTX-3090-Lauf sauber per `keep_alive: 0` schlafen; beim nächsten Agent-Turn wacht Muse mit vollem Kontext wieder auf.

---

## 3. Pflicht-Regeln & Verbote für lokale Agenten (NICHT verletzen!)

1. **Immer `--kompakt` verwenden:** Niemals ungekürzte FluidX3D-/Blender-Logs in den Chat pumpen! Bei einem Fehler nur `tail -n 30 ~/cae_projekte/<pid>/cfd_getriebe_oel/lauf.log` lesen.
2. **Immer zuerst `--preset test --kompakt` (~2 min), dann erst `rampe15s` / `rampe30s`:** Prüfe zuerst, ob alle Gates `true` sind, bevor ein 20–35-Minuten-Video läuft.
3. **Niemals `FluidX3D/` (Original-Repo) oder `cae_orchestrator/ema_*.py` ändern.** Die Arbeitskopie ist ausschließlich `~/fluidx3d_cae_getriebe3d`.
4. **Physik-Regeln (bereits fest im Skript verdrahtet — nicht kaputt-editieren!):**
   - Niemals `MOVING_BOUNDARIES` zusammen mit `SURFACE` aktivieren (`TYPE_MS = TYPE_S | TYPE_E` friert `SURFACE` nach Schritt 1 ein → wir nutzen `#define FORCE_FIELD` + `lbm.F.write_to_device()`).
   - Umlaufende Planeten **niemals** statisch als `TYPE_S` voxeln (sonst Sägezahn-Abdruck im Öl!).
   - Spritzdüsen (`Ø ≥ 6,6 mm` ≈ `5,3–6` Zellen) immer **vor** `r_outer = 129,5 mm` initialisieren und ihre Mündung im `FORCE_FIELD` kraftfrei halten.
   - Exakte Willis-Kinematik in Blender: `CarrierPivot +θ`, `Sun +5θ`, jeder getrennte Planet `-112/42·θ` (`0,000°` Schlupf).
5. **Ehrliche Modellgrenzen im Bericht nennen (Pflicht!):**
   - `cfd_helix_deg = 18.0°` modelliert die **axiale Ölpumpwirkung** (`F_ax = F_t · tan β`) im FluidX3D-Kraftfeld; die **3D-CAD-STLs (`Gearbox_Sun/Planets/RingGear.stl`) und `A-06` (`DIN 3990`) sind derzeit noch geradverzahnt (`β = 0°`)**! Das muss in jeder Auswertung offen gesagt werden.
   - FluidX3D-`SURFACE` ist **isotherm** (Ölverteilung, Benetzung, Abstreifer, Absaugung) — kein lokales Temperaturfeld.

---

## 4. Ergebnisdateien & Abnahme-Gates (Pflicht-Auswertung)

Nach jedem Lauf liest Muse **ausschließlich** die kompakten JSON-Ergebnisse in `~/cae_projekte/<pid>/charts/`:

| Datei | Inhalt & Abnahme-Gates |
|---|---|
| `getriebe_oel_ergebnis.json` (Stufe 1) | Trockensumpf-Verlust `< 650 W` @ `20k rpm` (vs. `> 4 kW` Nasssumpf), `ΔT_ATF ≤ 20 K`, `v_saug ≤ 1,2 m/s`, `v_jet ≥ 12 m/s` |
| `getriebe_oel_cfd3d_ergebnis.json` (Stufe 2b) | **6 automatische Gates:** `fluidx3d_stabil_ok`, `duesen_aktiv_ok` (`am_zahn_ende ≥ 2.000`), `oel_gleichgewicht_ok` (`15..260 mL`), `trockensumpf_absaugung_ok` (`im_sumpf_ende ≥ 200`), `still_vorhanden_ok` (`≥ 200 kB`), `video_ok` (`≥ 1 MB`) |
| `getriebe_oelverteilung_3d_alu_*_1080p.mp4` | Fertiges Full-HD-Video (mit Live-Drehzahl-HUD bei Rampen-Presets) |
| `getriebe_oelverteilung_3d_alu_still.png` | Full-HD-Hero-Standbild (`512 spp`, transparentes Aluminium, `visible_camera=False`) |

Meldet `MUSE_GATES` einen `FAIL` (Exit-Code 1): **nichts beschönigen** — das verletzte Gate, die gemessenen Werte aus `getriebe_oel_cfd3d_ergebnis.json` und die letzten 20 Zeilen aus `cfd_getriebe_oel/lauf.log` sachlich berichten.
