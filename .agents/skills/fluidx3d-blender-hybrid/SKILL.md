---
name: fluidx3d-blender-hybrid
description: >-
  GPU-beschleunigte 3D-Strömungs- & Spritzöl-Simulation mit FluidX3D (OpenCL-LBM auf RTX 3090),
  VTK-Isoflächen-Extraktion (FlyingEdges3D + Taubin-Glättung) und fotorealistischem
  Blender-4-Cycles-CUDA-Rendering auf glatten CAD-STLs. Immer verwenden bei Wickelkopf-Spritzölkühlung
  (Mehr-Düsen-Dauerstrahl, freie Oberfläche), Voll-Längen-Luftspaltströmung mit Ölnebel
  (Taylor-Couette + Lagrange-Tröpfchen) oder wenn FluidX3D-Physik mit Blender-3D-Visualisierung
  und MP4/GIF-Ausgabe kombiniert werden soll.
---

# FluidX3D GPU-LBM + VTK + Blender 4 Cycles (3D-Hybrid-Workflow)

Wiederverwendbarer Ingenieur-Skill für schnelle, physikalisch aufgelöste GPU-CFD-Simulationen
mit fotorealistischer 3D-Studio-Visualisierung — **30–100× schneller** als Blender/Mantaflow
(CPU-FLIP) und auf beliebige CAD-STL-Baugruppen (E-Maschinen, Getriebe, Düsen, Kühlkanäle)
übertragbar.

## 1. Grundarchitektur: Physik und Darstellung strikt trennen

1. **Strömungsphysik → FluidX3D GPU-LBM (`FP16S`, OpenCL auf RTX 3090):**
   - Rechnet mit 6.000–9.000 MLUPS (~15–30 s für 15–21 Mio. Zellen) statt 10–30 min CPU-Bake.
   - Löst reale Düsenbohrungen (`≥ 4–6` Zellen/Düse) mit echter Viskosität, Oberflächenspannung $\sigma$
     und Schwerkraft $g$ bzw. rotierenden Wänden (`MOVING_BOUNDARIES`) und `SUBGRID`-LES-Turbulenz auf.
2. **3D-Flüssigkeitsoberfläche → VTK (`vtkFlyingEdges3D` + `vtkWindowedSincPolyDataFilter`):**
   - Extrahiert aus FluidX3Ds kompaktem `phi`-Volumen (`uint8` nur innerhalb der aktiven Öl-Bounding-Box)
     parallel über alle CPU-Kerne volumenbewahrend geglättete 3D-Ölnetze (`oil_%04d.stl`) in ~1–2 s.
3. **Fotorealistisches 3D-Video → Blender 4 Cycles CUDA (RTX 3090):**
   - Lädt die **glatten originalen CAD-STLs** (z. B. Kupfer-Hairpins + M270-Statorblechpaket +
     gefräster Alu-Spritzring mit Messingdüsen) **einmal** in einen persistenten Blender-Prozess und
     tauscht pro Frame nur das FluidX3D-Ölnetz (`oil_%04d.stl`) aus → ~0,8 s/Frame (`1280×720`, 48 Samples)
     + `1920×1080` Hero-Standbild (`160 Samples`).

---

## 2. Zwei fertige Pfade im `cae_orchestrator`

### A) Wickelkopf-Spritzöl 3D-Hybrid (Mehr-Düsen-Dauerstrahl)
```bash
cd /home/cae/cae_projekte/hermes/ai-workspace/cae_orchestrator
# Vorschau (Gitter, VRAM, Re, We — ohne GPU-Lauf):
venv/bin/python cae_cli.py wickelkopf --from-project <pid> --duesen 3 --druck 2.5 --duese-mm 1.8 --kosten
# Vollständiger Hybrid-Lauf (GPU-LBM + VTK + Blender-3D + MP4 + GIF + Hero-PNG):
venv/bin/python cae_cli.py wickelkopf --from-project <pid> --projekt <pid> \
    --duesen 3 --druck 2.5 --duese-mm 1.8 --dauer-ms 10.0 --bilder 60 --fps 24 --samples 48
```
- **Modul:** `cae_orchestrator/ema_fluidx3d_wickelkopf_3d.py`
- **Browser:** Tab `🌀 FluidX3D` → Checkbox *„3D-Hybrid (Option B)“*
- **Ausgaben im Projekt (`<projekt>/charts/`):**
  - `fx3d_wickelkopf_3d.png` (`1920×1080` Hero-Standbild)
  - `fx3d_wickelkopf_3d_video.mp4` + `frames_fx3d/anim.mp4` (`24 fps` H.264 mit HUD)
  - `fx3d_wickelkopf_3d.gif` (kompaktes animiertes GIF ~1 MB)
  - `fx3d_benetzung.png`, `fx3d_masse.png`

### B) Voll-Längen-Luftspaltströmung + Ölnebel (Taylor-Couette + Lagrange-Tröpfchen)
```bash
cd /home/cae/cae_projekte/hermes/ai-workspace/cae_orchestrator
# Vorschau (Gitter & VRAM für gesamte Stator-Axiallänge):
venv/bin/python cae_cli.py luftspalt --from-project <pid> --rpm 16000 --ganze-laenge --kosten
# Volle Statorlänge (z. B. 150 mm) inkl. 4-Panel-Full-HD-Video + Kometenschweife + GIF:
venv/bin/python cae_cli.py luftspalt --from-project <pid> --projekt <pid> \
    --rpm 16000 --ganze-laenge --u-axial 14 --partikel 18000 --bilder 96 --fps 24
```
- **Modul:** `cae_orchestrator/ema_fluidx3d_luftspalt.py`
- **Browser:** Tab `🌀 FluidX3D` → *„Luftspalt-Strömung & Ölnebel“* → Checkbox *„Gesamte Statorlänge (Full-HD-Video)“*
- **Ausgaben:** `charts/fx3d_luftspalt_video.mp4` (`1920×1080`, `24 fps`), `charts/fx3d_luftspalt_oelnebel.gif`, `charts/fx3d_luftspalt_feld.png`, `charts/fx3d_luftspalt_kennwerte.png`.

### C) Planetengetriebe-Ölverteilung 3D-Hybrid (FluidX3D → VTK → Transparentes Aluminium frontal)
```bash
# 1) Schneller Pflicht-Vorabcheck (Early Frame 10 + Hero Frame 115, ~2 min):
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_fluidx3d_blender.py \
    --projekt 20261230_113128 --bilder 160 --schritte 150 --fps 16 --deg-per-frame 2.25 \
    --res-x 1920 --res-y 1080 --samples-video 128 --samples-hero 512 --housing-style alu --hero-only

# 2) Volles 10-Sekunden-Full-HD-Video (161 Frames @ 16 fps = 360° Trägerumlauf, --skip-lbm --skip-vtk):
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_fluidx3d_blender.py \
    --projekt 20261230_113128 --bilder 160 --schritte 150 --fps 16 --deg-per-frame 2.25 \
    --res-x 1920 --res-y 1080 --samples-video 128 --samples-hero 512 --housing-style alu \
    --skip-lbm --skip-vtk --out-mp4 getriebe_oelverteilung_3d_alu_10s_1080p.mp4
```
- **Eigene Arbeitskopie:** `~/fluidx3d_cae_getriebe3d` (`256×256×72`, `1,25 mm/Zelle`, `SURFACE + FORCE_FIELD + VOLUME_FORCE + EQUILIBRIUM_BOUNDARIES + SUBGRID + FP16S`).
- **Kritische FluidX3D-Falle 1 (`SURFACE` vs. `MOVING_BOUNDARIES`):** In FluidX3D trägt `TYPE_MS = 0x03 = TYPE_S | TYPE_E` dasselbe Bit wie `TYPE_S = 0x01`, sodass `surface_3` (`if(flags & TYPE_S) return;`) jede Fluidzelle neben einer bewegten Wand einfriert! **Lösung:** Für Freiflächen-Getriebe **immer `#define FORCE_FIELD`** statt `MOVING_BOUNDARIES` nutzen (null Bitkonflikt!).
- **Kritische FluidX3D-Falle 2 (Statische Zahnrad-Voxelisierung → Sägezahn-Abdruck im Öl!):** Umlaufende Zahnräder (`Gearbox_Planets.stl`) **niemals** statisch als `TYPE_S` voxeln — das Öl füllt sonst die festen Zahnlücken bei `0°/90°/180°/270°` und hinterlässt schwebende Zahnradkonturen, sobald Blender die Räder weiterdreht! **Lösung:** Nur glatte achsensymmetrische Festkörper (`r_bore`, `r_sun_c`, `r_outer = 129,5 mm` = Hohlrad-Fußkreis) + pro Frame synchron aktualisiertes, umlaufendes **`FORCE_FIELD` über `lbm.F.write_to_device()`** exakt auf dem Blender-Winkel `th_mid = (k - 0,5) · DEG_PER_FRAME`!
- **Kritische FluidX3D-Falle 3 (`FORCE_FIELD` drückt `TYPE_E|TYPE_F`-Düsen ab!):** Sobald ein umlaufendes Kraftfeld die Düsenmündung streift oder die Bohrung `< 5,5` Zellen schmal ist, schnürt `SURFACE` den Dauerstrahl nach ~20 Frames ab (`oel_ml` stagniert, Innenraum trocknet aus). **Lösung:** Düsenbohrung **`≥ 6` Zellen** (`Ø 7,4 mm`), Düsen **vor** `r_outer` initialisieren und die Mündungszone (`s_back ∈ [-5, 6,5]`) im `FORCE_FIELD`-Update **immer auf `0` lassen**!
- **Vorzeichen-Check Pflicht:** Drehrichtung im Blender-Frontalblick (`(-90°, +θ, -90°)` von `-X` nach `+X` = **CW im Bild**) entspricht in FreeCAD-Koordinaten `(-dy, +dx)` — bei 6 Uhr (`+Y_fc`) also **`-u_x` nach links**!
- **Pflicht-Kombination mit `blender-cad-rendering`:** Alle Bauteile **ungeschnitten**, Gehäuse als **„transparentes Aluminium“** (`make_transparent_alu_mat()`, `LightPath`-Bypass), direkter Frontalblick auf Sonne & 4 Planeten, `visible_camera = False` für alle Studio-`AREA`-Lichter, `flat_z_thresh=1.01` für VTK-Öl-STLs (`oil_%04d.stl`), `emission_sampling='NONE'`.

---

## 3. Kritische Praxisfallen & empirisch gemessene Fixes (NICHT vergessen!)

1. **Getrennte Arbeitskopien je Extension-Satz + FluidX3D-Lizenz:**
   - **Niemals** im Original-Quellbaum (`FluidX3D/`) ändern. Je Extension-Kombination eine eigene
     Arbeitskopie pflegen (`~/fluidx3d_cae`, `~/fluidx3d_cae_wk3d`, `~/fluidx3d_cae_luftspalt`),
     damit die Binaries sich nicht gegenseitig überschreiben.
   - **Lizenz (ProjectPhysX):** nicht kommerziell, nicht militärisch, kein KI-Training auf dem
     Quelltext, Lizenzhinweis erhalten, jede Änderung an `setup.cpp` / `kernel.cpp` offen in
     `HERKUNFT.txt` und im Dateikopf dokumentieren.

2. **Echter kontinuierlicher Freiflächen-Dauerstrahl (`SURFACE` + `TYPE_E | TYPE_F`):**
   - Im unveränderten FluidX3D führt `TYPE_E` ohne `TYPE_F` zu 0 Ölmasse; selbst mit `TYPE_E | TYPE_F`
     schiebt `surface_3` die negative Überschussmasse `massexn = massn - rhon` zurück in die Nachbarn
     und saugt den Strahl wieder ein (`oel` bleibt konstant).
   - **Geprüfter 1-Zeilen-Fix in `src/kernel.cpp` (`surface_3`, nur in der Arbeitskopie):**
     ```cpp
     if(flagsn_sus==TYPE_F) { // regular fluid cell
         massexn = (flags[n]&TYPE_E) ? 0.0f : (massn-rhon); // TYPE_E|TYPE_F: continuous inflow reservoir
     ```
   - Düsenkern (`TYPE_E | TYPE_F`, `phi=1`, `rho=1`, `u = LBM_U * d`) zwingend rückseitig und seitlich
     in eine kurze `TYPE_S`-Düsenhülse fassen, damit der Strahl ausschließlich nach vorn austritt.
   - Düsenbohrung auf **≥ 5–6 Zellen** auflösen (`Ø 1,8 mm` bei `0,28 mm/Zelle` = `6,4` Zellen/Düse),
     sonst zerfällt der Strahl noch vor dem Ziel in grobe Tropfen.

3. **Aufprall-Stabilität bei hoher Weber-/Reynolds-Zahl (`We > 10⁴`):**
   - Reines SRT-LBM ohne `SUBGRID` bei sehr kleiner LBM-Viskosität (`tau ≈ 0,5004`) kollabiert beim
     ersten Strahlaufprall auf die Festkörperwand (gemessen: Strahl friert bei `t = 0,67 ms` ein).
   - **Fix (Pflicht):** `DEFINES_AN = ("SURFACE", "SUBGRID", "VOLUME_FORCE", "EQUILIBRIUM_BOUNDARIES", "FP16S")`
     und Stabilitäts-Untergrenze `const float lbm_nu = fmaxf(0.004f, units.nu(SI_NU));` (`tau ≥ 0,512`).
   - Im **Luftspalt** (`MOVING_BOUNDARIES + SUBGRID + PARTICLES`) zusätzlich `nu_lbm ≥ 0.008`
     (`tau ≥ 0,524`) gegen Wand-Schachbrett-Oszillation sowie axialer Couette-Poiseuille-Antrieb
     `fz = min(4e-5, 12 * nu * u_ax / H_gap²)` für volle Kanallängen (`L/δ > 200`).

4. **0,00-mm-Koordinatenkopplung CAD ↔ FluidX3D ↔ VTK ↔ Blender:**
   - FluidX3D voxelt die STL mit `versatz = (-bx/cell, -by/cell, -bz/cell)`.
   - VTK `vtkImageData` bekommt exakt `SetOrigin(bx + (x0+0.5)*cell, by + (y0+0.5)*cell, bz + (z0+0.5)*cell)`
     und `SetSpacing(cell, cell, cell)` → `oil_%04d.stl` liegt **exakt 1:1** im selben mm-System wie
     die originale CAD-STL!
   - Vor `vtkFlyingEdges3D` sanft mit `scipy.ndimage.gaussian_filter(vol, sigma=0.45)` filtern,
     Iso-Wert `0.35`, danach `vtkWindowedSincPolyDataFilter` (`14` Iterationen, `PassBand=0.12`) —
     erhält kohärente Strahlen und dünne Spritzfilme ohne Volumenschrumpfung.
   - In Blender rechtshändige `+90°`-X-Drehung (`X'=X-cx`, `Y'=-(Z-cz)`, `Z'=Y-cy`) auf **alle** STLs
     anwenden: Schwerkraft `-Y_motor` zeigt exakt nach `-Z_blender` (unten), alle Flächennormalen
     bleiben korrekt nach außen orientiert.

5. **Ubuntu-Blender 4.0.2 Headless auf RTX 3090:**
   - `/usr/bin/blender` unterstützt **Cycles `CUDA`** direkt auf der RTX 3090 (nicht `OPTIX`),
     ist unter Ubuntu aber **ohne OpenImageDenoiser** kompiliert!
   - **Fix:** Immer `scene.cycles.use_denoising = False` setzen, stattdessen `48` Samples (Video)
     bzw. `160` Samples (Hero-Standbild) + `AgX - Punchy` nutzen — schneller, absturzfrei und schärfer.
   - Für Getriebeöl in `Principled BSDF`: `Base Color=(1.0, 0.66, 0.05)`, `IOR=1.47`, `Roughness=0.04`,
     `Transmission Weight=0.62`, `Coat Weight=0.95`, leichte `Emission Strength=0.14` (damit dünne
     Spritzfilme vor dunklem Studio leuchten).

6. **Kamera-Sichtkontrolle ist Pflicht:**
   - Nach jedem neuen Geometrie-Setup zuerst **1 Hero-Frame** (~3 s auf RTX 3090) rendern und
     visuell mit `read_file` prüfen, ob Spritzring oder Gehäuse die Düsen verdecken, bevor alle
     60 Video-Frames gerendert werden. Nach dem Video-Encoding zwingend Video-Frames über die Zeit
     prüfen (deckt sofort auf, ob die Strömung einfriert oder sauber durchläuft).

---

## 4. Ehrliche physikalische Abgrenzung (immer im Bericht nennen)

- **Wickelkopf (`SURFACE`):** **isotherm** — zeigt Strahlbildung, Aufprall, Durchdringung, Tropfenzerfall
  und geometrische Benetzungs-Proxys (`oel_mm3`, `am_kupfer`), liefert aber **kein Temperaturfeld und
  keinen lokalen Wärmeübergangskoeffizienten (HTC)** (dieser kommt aus OpenFOAM / `ema_cfd`).
- **Luftspalt (`PARTICLES`):** Lagrange-Ölnebel-Tröpfchen (Bahnen, Zentrifugal-Abscheidung,
  Nuteinwirbelung) — **kein** geschlossener Wand-Ölfilm und kein Tropfenzerfall; analytische
  Luft-Windage nach Wendt dient als Referenz.
- **Vollmaschine vs. Sektor:** Immer ehrlich den VRAM-Bedarf der Vollmaschine mit ausweisen
  (z. B. `31,8 GB` bzw. `568 GB`), damit die Sektorwahl als physikalische Notwendigkeit belegt ist.
