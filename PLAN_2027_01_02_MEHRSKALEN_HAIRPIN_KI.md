# Ausführungsplan 2027-01-02 — Runde Hairpin-U-Krone, Mehrskalen-Luftspalt (`0,05 mm/Zelle`) & PyTorch-KI-Surrogat

> **Zielgruppe:** Direkt ausführbares Arbeits- und Umsetzungsdrehbuch für den nächsten Agentenlauf (z. B. Gemini Helium). Alle Pfade, Kommandos, Formeln, Schemata und Abnahme-Gates sind am Stand `01.01.2027` gegen den realen Codebestand verifiziert.
> **Projekt:** `20261230_113128` (`/home/cae/cae_projekte/20261230_113128`) — 200 kW / 20.000 1/min 800-V-3-in-1-E-Achse (`Q = 42`, `p = 7`, `statorOD = 260 mm`, `statorID = 190 mm`, `rotorOD = 186,0 mm`, `δ = 2,0 mm`, `axialLen = 230 mm`).

---

## 0. Harte Schutzregeln (vor dem Start lesen!)

1. **Keine Änderungen an den 13 Rechenmodulen** aus `cae_orchestrator/ema_werkzeugstand.py` und keine Änderungen an `cae_orchestrator/ema_fluidx3d_luftspalt.py`.
2. **Original-Repo `FluidX3D/` niemals verändern.** Für den neuen Mikro-Luftspalt wird `~/fluidx3d_cae_luftspalt` nach `~/fluidx3d_cae_luftspalt_mikro` kopiert. Lizenzhinweis in `setup.cpp` immer erhalten: *nicht kommerziell, nicht militärisch, kein KI-Training auf dem FluidX3D-Quelltext*.
3. **FreeCAD ausschließlich über `~/freecad_1.1_quellcode`** (`pixi run ./build/release/bin/FreeCADCmd ...`), **niemals `/opt/freecad-1.1`**, **niemals `pixi self-update`**.
4. **Alle GPU-Läufe (FluidX3D, Blender CUDA, PyTorch CUDA)** über den Ollama-VRAM-Wrapper ausführen:
   ```bash
   bash /home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh <kommando>
   ```
5. **Blender-4.0.2-Regeln (Ubuntu ohne OIDN):** `cad_blender_utils.py` nutzen; `clip_start = 0.002` bei Nahaufnahmen `< 15 cm`; nach `stl_import(global_scale=0.001)` immer `obj.data.transform(Matrix.Scale(s, 4))` und `obj.scale = (1,1,1)`; alle Studio-Lichter `visible_camera = False`; jedes Rendering nach Abschluss mit `read_file` visuell prüfen!
6. **Fehler-/Störungsprotokoll:** Bei echten Fehlern/Rückschlägen ehrlichen Eintrag in `/home/cae/cae_projekte/hermes/buch/ereignissprotokoll_ema/ereignisprotokoll.md` ergänzen (`buch/` aber **nicht** committen/pushen!).

---

## Block 0 — Sauberer Git-Checkpoint vor CAD-Änderung (~5 min)

### Ziel
Den verifizierten Stand vom `01.01.2027` (`run_wickelkopf_zerstaeubung_fein.py`, Galerie-Fix `server.py`, `TODO.md`, dieser Plan) sichern, bevor `baue_hairpin_wickelkoepfe.py` geändert wird.

### Kommandos
```bash
cd /home/cae/cae_projekte/hermes/ai-workspace
git status -s
git add \
  .agents/skills/blechpaket-kanal-kuehlung/scripts/run_wickelkopf_zerstaeubung_fein.py \
  cae_orchestrator/server.py \
  TODO.md \
  PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md
git commit -m "Wickelkopf-Feinzerstaeubung (0,25 mm, clip_start-Fix), Galerie-Gruppe & Plan 2027-01-02"
git push origin main
```
*(Hinweis: Ungetrackte `spooles.out` NICHT mit `git add` aufnehmen!)*

### Abnahme-Gate Block 0
- `git status -s` zeigt keine geänderten getrackten Dateien mehr; `git rev-parse --short HEAD` notieren.

---

## Block 1 — CAD-Fix: A-Seiten-Hairpin-U-Krone rund statt dreieckig (~45–60 min)

### Zieldatei
- `/home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/blechpaket-kanal-kuehlung/scripts/baue_hairpin_wickelkoepfe.py`

### Exakte Problemanalyse (verifiziert in Z. 55–150)
1. **Dreiecksform (`build_crown_A`, Z. 104–150):**
   - Lineare Rampe `z = z1 + u * (z_top - z1)` von `th0` bis `th_mid - dth_apex` (`dth_apex = 0.08 * DTHETA ≈ 0,68°`).
   - Im Scheitel nur `4` Punkte mit `z = z_top + 0.6 * sin(π·u)` → optisch eine scharfe Dach-/Dreiecksspitze statt eines runden U-Bogens.
2. **Versteckte Frame-Falle (`make_frame`, Z. 55–70):**
   - `ez = rad - ex * (ex·rad)` verliert die Richtung oder verdreht den Rechteckquerschnitt (`3,20 × 3,20 mm`), sobald die Tangente `ex` im Scheitel stark radial verläuft (`r0+f0 → r1+f1`).

### Konkrete Implementierungsvorgabe

#### Schritt 1.1 — Rollfreier Parallel-Transport (Bishop-Frame) in `loft_polyline(pts)`
Ersetze die punktweise `make_frame()`-Schleife in `loft_polyline(pts)` (Z. 82–91) durch einen **stetigen Parallel-Transport** ab dem ersten geraden Nutabschnitt:
1. Tangenten `t[i]` über zentrale Differenzen `pts[i+1] - pts[i-1]` (an Endpunkten einseitig) normieren.
2. Start-Frame bei `i = 0` (gerader Nutstab, `t[0] ≈ (0, 0, ±1)`):
   - `ez[0]` = exakt radiale Richtung `(pts[0].x, pts[0].y, 0)` normiert, orthogonalisiert gegen `t[0]`.
   - `ey[0] = ez[0].cross(t[0])`.
3. Für `i = 1 .. n-1`:
   - `axis = t[i-1].cross(t[i])`, `sin_a = axis.Length`, `cos_a = max(-1.0, min(1.0, t[i-1].dot(t[i])))`.
   - Falls `sin_a > 1e-8`: `ez[i]` durch Rodrigues-Rotation von `ez[i-1]` um `axis / sin_a` mit Winkel `atan2(sin_a, cos_a)` berechnen, danach gegen `t[i]` re-orthogonalisieren (`ez[i] = (ez[i] - t[i] * ez[i].dot(t[i])).normalize()`).
   - Sonst `ez[i] = ez[i-1]`.
   - `ey[i] = ez[i].cross(t[i])`.
4. **Sonderprüfung:** Am Ende der U-Krone (Einlauf in Nut `s + PITCH`, Lage `k1`) prüfen, dass `|ez[-1] · rad_end| > 0,98`, damit der Rechteckstab fluchtend in die Zielnut einläuft! Falls nötig, kleine lineare Korrektur-Rollung `δφ(s)` gleichmäßig über den U-Bogen verteilen.

#### Schritt 1.2 — Echter runder U-Bogen in `build_crown_A(s, k0, k1)`
Konstanten beibehalten:
- `Q = 42`, `PITCH = 3`, `DTHETA = 2π/42` (`≈ 8,571°`, Bogenmaß bei `r = 105 mm` ≈ `15,7 mm/Nut`),
- `R_LANES = [100.20, 104.25, 108.30, 112.35]`, `FLARE_A = [4.2, 4.9, 5.6, 6.3]`,
- `Z_ACT = 115.0`, `Z_EXIT = 4.0`, `H_A = 34.0` (`z_top = 149,0 mm`, zulässig bis `z_max ≤ 150,5 mm`, `r_max ≤ 120,25 mm < SprayRing 126 mm`).

Geometrie des U-Bogens (symmetrisch um `th_mid = 0.5*(th0 + th1)`):
1. **Gerader Nutaustritt (Nut `s`, Lage `k0`):** `z = z0 - 0.5` → `z1 = 119,0 mm` auf `r = r0`.
2. **Anlauf-Übergang + schräge Helix-Rampe (Lage `k0`, Radius `r0 + f0·s_f(u)`):**
   - Steigt von `(th0, z1)` bis zum Bogenansatz `(th_mid - dth_u, z_bend)`, wobei:
     - `dth_u = 0.42 * DTHETA` (Startwert; bei Nachbarkollision schrittweise in `0,04`-Schritten auf `0,38 / 0,34 / 0,30` reduzieren, aber deutlich breiter als bisher `0,08`!).
     - `z_bend = z_top - h_u` mit `h_u = 7,5 mm` (Bogenhöhe der runden Kuppe; Startwert `7,5 mm`, anpassbar `5,5–8,5 mm`).
   - Nutze `n_arm = 10` Punkte mit sanftem Einlauf am Nutende (C1-Anlauf `z` und `th` am Punkt `z1`, danach konstante Steigung `dz/dth = (z_bend - z1) / ((th_mid - dth_u) - th0)`).
3. **Runde U-Kuppe + glatter radialer Spurwechsel (`n_crown = 16` Punkte, `u ∈ [0, 1]`):**
   - Tangential stetiger U-Bogen (kubischer Hermite-Spline in `(th(u), z(u))` zwischen `(th_mid - dth_u, z_bend)` mit Einlauftangente `(+1, +m)` und `(th_mid + dth_u, z_bend)` mit Auslauftangente `(+1, -m)`, Scheitel bei `u = 0,5` mit `dz/dth = 0` und `z(0,5) = z_top`!):
     - Geschlossene Formel (exakt C1-stetig, kein Überschwinger!):
       - `th(u) = (th_mid - dth_u) + 2 * dth_u * u`
       - `z(u) = z_bend + 4 * h_u * u * (1 - u)` *(Parabelbogen hat exakte Randsteigung `dz/dth = ±2*h_u/dth_u`! Wähle `h_u = 0.5 * m * dth_u`, dann ist der Übergang Rampe → Bogen **mathematisch exakt C1-knickfrei**!)*
       - Kontrolle mit Zahlen: bei `PITCH = 3`, `dth_u = 0,40·DTHETA`: Rest-Armlänge in `θ` ist `1,10·DTHETA`. Wenn `z_top - z1 = 30,0 mm`, dann liefert `z_bend - z1 = 30 - h_u` und `h_u / (0,5*dth_u) = (30 - h_u) / (1,10*DTHETA)` → **`h_u = 30 * (0,20) / (1,10 + 0,20) = 4,62 mm`**. Für noch rundere U-Kuppe `dth_u = 0,55·DTHETA` testen → **`h_u = 30 * 0,275 / (0,95 + 0,275) = 6,73 mm`**! (Bei `r = 108 mm` entspricht `2·dth_u = 1,10·DTHETA ≈ 17,8 mm` Bogenbreite bei `6,7 mm` Scheitelhöhe — ein sauberer, fertigungsgerechter U-Bogen!)
     - Radialer Spurwechsel über den Bogen mit glatter S-Kurve:
       - `s_r = u * u * (3.0 - 2.0 * u)` (oder quintisches Smoothstep `6u^5 - 15u^4 + 10u^3` für C2-Stetigkeit!)
       - `r(u) = (r0 + f0) + s_r * ((r1 + f1) - (r0 + f0))`.
   - **Wichtig für Nachbar-Freigang:** Weil die Nachbarkrone `(s+1)` um `1·DTHETA` versetzt liegt, prüft `baue_hairpin_wickelkoepfe.py` automatisch `A×B`, `B×C`, `A×C`, `Crowns_A self`, `Stator`, `Housing_OuterBody`, `SprayRings_AB`, `SprayNozzles_AB`! Falls `dth_u = 0,55` eine Nachbarkollision ergibt, systematisch auf `0,48 → 0,42 → 0,36` absenken (oder `H_A` um max. `+1,0 mm` anheben, solange `SprayRings_AB` und `Housing_OuterBody` `0,000 mm³` bleiben).
4. **Absteigende Helix-Rampe (Lage `k1`, Radius `r1 + f1·s_f(1-u)`):** Spiegelbildlich bis `(th1, z1)` + gerader Nuteinlauf `z1 → z0 - 0.5`.

#### Schritt 1.3 — Ausführen & Kollisionen prüfen
```bash
cd ~/freecad_1.1_quellcode && pixi run ./build/release/bin/FreeCADCmd \
  /home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/blechpaket-kanal-kuehlung/scripts/baue_hairpin_wickelkoepfe.py
```
**Zusätzliche Prüfung (unbedingt auch gegen A-Endscheiben-Ölschleuder / `Rotor`!):**
Falls `Rotor_OilFlinger_A` oder `Endshield_A` in `motor_gehaeuse.FCStd` vorhanden sind, diese zwei Namen ebenfalls in `env_checks` von `baue_hairpin_wickelkoepfe.py` mitprüfen!

#### Schritt 1.4 — Visuelle Nahprüfung (Blender)
Kurz ein Hero-Kontrollbild der neuen runden U-Kronen rendern (entweder direkt mit `run_wickelkopf_zerstaeubung_fein.py --nur-hero` nach erneutem Schreiben von `coil_{a,b,c}_full.stl`, oder direkt im Block-2-Lauf) und mit `read_file` prüfen:
- Sind die Kronen **eindeutig rund** (kein Dreieck, keine verdrehten Querschnitte)?
- Ist die Aufweitung nach außen (frei für Rotormontage) intakt?

### Abnahme-Gates Block 1
- [ ] Alle B-Rep-Kollisionen (`A×B`, `B×C`, `A×C`, `Crowns_A self`, `Welds_A self`, `Stator`, `Housing_OuterBody`, `SprayRings_AB`, `SprayNozzles_AB`, `Endshield_A`/`Rotor`) = **`0,000 mm³`** (`Alle Pruefungen OK = True`).
- [ ] `R_max ≤ 120,5 mm`, `Z_max ≤ 150,5 mm`.
- [ ] Visuelle Bestätigung per `read_file`: runde U-Form, konstante Stabbreite `3,20 × 3,20 mm`, keine Verdrehung/Einschnürung.

---

## Block 2 — Übergabe-Vertrag (`wickelkopf_to_luftspalt.json`) & Konsistenz-Neulauf (~25–30 min)

### Zieldatei
- `/home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/blechpaket-kanal-kuehlung/scripts/run_wickelkopf_zerstaeubung_fein.py`

### Ziel
Die Fein-Zerstäubung (`0,25 mm/Zelle`) wird **einmalig** auf den neuen runden U-Kronen neu gerechnet und schreibt direkt das maschinenlesbare Übergabe-JSON für den Luftspalt-Mikro-Streifen.

### Schritt 2.1 — Export `cfd_handoff/wickelkopf_to_luftspalt.json` in `run_wickelkopf_zerstaeubung_fein.py` ergänzen
Ausgabepfad: `/home/cae/cae_projekte/20261230_113128/cfd_handoff/wickelkopf_to_luftspalt.json`

Exaktes JSON-Schema:
```json
{
  "schema_version": "1.0",
  "projekt": "20261230_113128",
  "quelle": "run_wickelkopf_zerstaeubung_fein.py",
  "geometrie_stand": "runde_u_krone_v2",
  "betriebspunkt": {
    "rpm": 20000.0,
    "u_strahl_ms": 26.0,
    "d_duese_mm": 2.8,
    "rho_oel_kgm3": 845.0,
    "nu_oel_m2s": 8.0e-6,
    "sigma_oel_Nm": 0.029
  },
  "direkt_aufgeloest_0_25mm": {
    "zelle_mm": 0.25,
    "t_ende_ms": 14.71,
    "weber": 55152.0,
    "reynolds": 9100.0,
    "n_tropfen": 100,
    "n_sub1mm": 57,
    "d32_mm": 1.201,
    "sv_m2_pro_l": 3.62,
    "oel_mm3": 1243.5,
    "am_kupfer_zellen": 8901,
    "v_mean_ms": 0.0,
    "v_max_ms": 0.0,
    "d_eq_mm": [/* echte Liste final_d aus analyze_droplets_and_vtk(), auf 3 Nachkommastellen gerundet */],
    "histogramm_klassen_mm": [
      {"d_rep_mm": 0.45, "anteil": 0.0},
      {"d_rep_mm": 0.85, "anteil": 0.0},
      {"d_rep_mm": 1.25, "anteil": 0.0},
      {"d_rep_mm": 1.80, "anteil": 0.0}
    ]
  },
  "modellannahme_sekundaerzerfall": {
    "hinweis": "NICHT direkt durch 0,25 mm Gitter aufgeloest! Parametrische Nebel-Fraktion fuer Luftspalt-Eintritt.",
    "verteilung": "Rosin-Rammler",
    "klassen_um": [
      {"d_um": 25.0,  "anteil_nebel": 0.30},
      {"d_um": 60.0,  "anteil_nebel": 0.35},
      {"d_um": 120.0, "anteil_nebel": 0.25},
      {"d_um": 400.0, "anteil_nebel": 0.10}
    ],
    "nebel_volumenanteil_luft_default": 0.015
  }
}
```
*(Hinweis: Auch `v_mean_ms` und `v_max_ms` aus `kw["reihe"][-1]` sauber übernehmen — die stehen bereits in `kennwerte.json`!)*

### Schritt 2.2 — Einmaliger Konsistenz-Neulauf (mit neuen runden U-Kronen)
```bash
cd /home/cae/cae_projekte/hermes/ai-workspace
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/blechpaket-kanal-kuehlung/scripts/run_wickelkopf_zerstaeubung_fein.py \
  --bilder 140 --schritte 95 --samples-video 96 --samples-hero 384
```
*(Laufzeit: ~20 s FluidX3D + ~15 s VTK + ~6 min Blender = ~7 min gesamt.)*

### Abnahme-Gates Block 2
- [ ] `wickelkopf_to_luftspalt.json` existiert, `len(d_eq_mm) == n_tropfen > 20`, keine `NaN`s.
- [ ] `wickelkopf_zerstaeubung_fein_still.png` per `read_file` geprüft: runde U-Krone + sauberer Strahlaufbruch sichtbar, keine schwarzen Schnittflächen.
- [ ] Veränderung ggü. spitzer Krone (`D32`, `S/V`, `n_tropfen`, `am_kupfer_zellen`) kurz dokumentiert.

---

## Block 3 — Mehrskalen-Luftspalt-Streifen (`0,05 mm/Zelle`, größenaufgelöst) (~1,5–2,5 h)

### Architektur-Entscheidung (wichtig!)
- **Vorbild:** `cae_orchestrator/ema_fluidx3d_luftspalt.py` (nicht verändern!) und vorhandene Arbeitskopie `~/fluidx3d_cae_luftspalt`.
- **Neue dedizierte Arbeitskopie:**
  ```bash
  cp -a ~/fluidx3d_cae_luftspalt ~/fluidx3d_cae_luftspalt_mikro
  ```
- **Neues Skill-Skript:** `/home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/sperrluft-luftspalt-studie/scripts/run_luftspalt_kopplung.py`

### Schritt 3.1 — Reale Stator-Nutschlitzbreite aus `motor.FCStd` vermessen (einmalig, 10 s)
Vor dem Schreiben von `run_luftspalt_kopplung.py` die exakte Nutschlitzbreite am Stator-Innendurchmesser (`r ≈ 95,0–97,5 mm`) aus `motor.FCStd` vermessen (FreeCADCmd-Einzeiler auf `Stator.Shape` am Schnittkreis `r = 95,5 mm`), statt `nut_oeffnung_mm` zu raten. Falls `nut_oeffnung_mm` nicht direkt auslesbar, mit dem gemessenen Wert als Standardparameter dokumentieren.

### Schritt 3.2 — FluidX3D-Konfiguration (`~/fluidx3d_cae_luftspalt_mikro/src/defines.hpp`)
Exakt folgende Defines aktivieren:
- **AN:** `FP16S`, `MOVING_BOUNDARIES`, `SUBGRID`, `FORCE_FIELD`, `VOLUME_FORCE`, `EQUILIBRIUM_BOUNDARIES`
- **AUS:** `SURFACE`, `PARTICLES`, `GRAPHICS`, `INTERACTIVE_GRAPHICS`, `FP16C`, `TEMPERATURE`, `BENCHMARK`

**Warum `PARTICLES` AUS und eigenes polydisperses Stokes/Schiller-Naumann-Tracking in `setup.cpp`?**
FluidX3D-`PARTICLES` unterstützt nur **eine einzige** Partikeldichte/-größe (monodispers) ohne größenabhängige Stokes-Relaxation $\tau_p(d_p)$. Wenn wir stattdessen das 3D-Geschwindigkeitsfeld `(lbm.u.x, lbm.u.y, lbm.u.z)` der `SUBGRID`-LES-Luftströmung direkt nutzen und in C++ alle `k_sub = 10` LBM-Schritte (oder in einem schnellen Post-Pass auf dem voll entwickelten 3D-Feld mit `N = 8.000` Partikeln über 5 Größenklassen!) die exakte Bewegungsgleichung integrieren:
$$
\frac{d\mathbf{v}_p}{dt} = \frac{\mathbf{u}_{\text{air}}(\mathbf{x}_p) - \mathbf{v}_p}{\tau_p} \left(1 + 0{,}15\, Re_p^{0{,}687}\right) + \mathbf{a}_{\text{zentr}}, \qquad
\tau_p = \frac{\rho_{\text{oil}}\, d_p^2}{18\,\mu_{\text{air}}}, \qquad
Re_p = \frac{\rho_{\text{air}}\, |\mathbf{u}_{\text{air}} - \mathbf{v}_p|\, d_p}{\mu_{\text{air}}}
$$
mit:
- $\mathbf{a}_{\text{zentr}} = \left(0,\; +\frac{v_{p,x}^2}{R_r},\; 0\right)$ (radiale Fliehkraft Richtung Stator `+Y`!),
- Wand-Abscheidung bei `y ≤ y_rotor` (Rotor) oder `y ≥ y_stator_wall` (Statorzahn / Nutschlitz-Tasche → **als „abgeschieden“ zählen**),
- Axialer Austritt bei `z ≤ 0` (**„abgewiesen durch Sperrluft!“**) vs. `z ≥ L_z` (**„in Luftspalt durchgebrochen!“**),

dann erhalten wir **echte physikalische Stokes-Zahlen über 2 Größenordnungen (`25 µm` bis `1.200 µm`)** direkt aus `wickelkopf_to_luftspalt.json` — **ohne** die Limitierung monodisperser Immersed-Boundary-Partikel!

### Schritt 3.3 — Exaktes Gitter, Randbedingungen & Physik-Kern (`setup.cpp`)
- **Koordinaten im abgewickelten Kanal:**
  - `X` = Umfangsrichtung (periodisch!), `n_nuten = 2` Nutteilungen (`2 × π·190/42 = 28,42 mm`).
  - `Y` = Radialrichtung:
    - `y ∈ [0, ny_rotor)` (`ny_rotor = 2`): bewegte Rotorwand (`TYPE_S`, `u.x = LBM_U`).
    - `y ∈ [ny_rotor, ny_rotor + ny_gap)`: Luftspalt (`δ = 2,0 mm` → `ny_gap = 40` bei `dx = 0,05 mm`; bei `--spalt-mm 0.8` → `ny_gap = 16`).
    - `y ∈ [ny_rotor + ny_gap, ny - 2)`: Statorzähne (`TYPE_S`, `u = 0`) mit `2` realen Nutschlitzen (Breite `nut_oeffnung_mm`, Tiefe `ny_tasche = 36` = `1,8 mm`).
    - `y ∈ [ny - 2, ny)`: Stator-Deckwand (`TYPE_S`).
  - `Z` = Axialrichtung: `axial_mm = 16,0 mm` (`nz = 320` bei `dx = 0,05 mm`), Einlass/Auslass über `TYPE_E` mit vorgegebenem axialem Sperrluft-Gegenstrom `u_ax` (`z = 0` ist die Wickelkopf-Eintrittsseite, Sperrluft strömt aus `+Z → -Z`, also `u.z = -u_ax_lbm`!).
- **Zellenanzahl & VRAM-Kontrolle (`dx = 0,05 mm`, `δ = 2,0 mm`):**
  - `nx = 568` (`28,4 mm`), `ny = 2 + 40 + 36 + 2 = 80`, `nz = 320` (`16,0 mm`) → **`14,54 Mio.` Zellen** × `~68 B` ≈ **`0,99 GB VRAM`** (auf 24-GB-RTX-3090 extrem schnell, ~`3.000–4.500 MLUPS`!).
  - Bei `δ = 0,8 mm`: `ny = 56` → **`10,18 Mio.` Zellen** (`~0,69 GB VRAM`).
- **Zentrifugal-Krümmungskraft für echte Taylor-Wirbel (`FORCE_FIELD`):**
  - Alle `20` LBM-Schritte (oder nach kurzem Anlauf) lokale Krümmungs-Volumenkraft in `+Y` aktualisieren:
    $$f_{y,\text{lbm}}(n) = \frac{u_x(n)^2}{R_r / \Delta x}$$
    (geklemmt auf `[0, 5e-5]` für numerische Sicherheit). Das erzeugt im ebenen Kanal exakt die **Taylor-Görtler-Wirbelrollen**!
- **Numerik-Stabilität (zwingend einhalten):**
  - `u_lbm = 0.10` (strikt `≤ 0.12`),
  - `nu_lbm = max(0.006, (u_lbm * ny_gap) / max(Re_spalt, 10.0))` + **`#define SUBGRID`** aktiv (Smagorinsky-Konstante im FluidX3D-Standard),
  - **Wand-Schubspannung direkt am Rotor (`y = ny_rotor`) integrieren:**
    $$\tau_w = \mu_{\text{eff}} \frac{u_{\text{wall}} - u_x(x, y_{\text{gap},0}, z)}{0{,}5\,\Delta x}, \qquad P_{\text{wind,CFD}} = \overline{\tau_w} \cdot (2\pi R_r L_{\text{Fe}}) \cdot u_{\text{wall}}$$
    (skaliert auf die volle Maschinenlänge `L_Fe = 230 mm` und direkt verglichen mit der analytischen Wendt-/Bilgen-Boulos-Formel!).
  - **Axialer Druckabfall `Δp_sperrluft`:** direkt aus `(rho_mean(z_in) - rho_mean(z_out)) * c_s^2` in SI `[mbar]` umrechnen und auf halbe Spaltlänge `L_Fe / 2 = 115 mm` hochskalieren.

### Schritt 3.4 — Größenaufgelöster Referenzlauf & CLI-Design von `run_luftspalt_kopplung.py`
CLI-Parameter:
```bash
python3 run_luftspalt_kopplung.py \
  --projekt 20261230_113128 \
  --handoff /home/cae/cae_projekte/20261230_113128/cfd_handoff/wickelkopf_to_luftspalt.json \
  --spalt-mm 2.0 \
  --dx-mm 0.05 \
  --rpm 20000 \
  --u-axial 2.5 \
  --dauer-ms 1.5 \
  --kompakt
```
Zusätzlicher Modus `--sweep-basis`:
- Fährt einen **4-Punkt-Basisvergleich** bei `20.000 1/min`:
  1. `δ = 2,0 mm`, `u_ax = 0,0 m/s` (ohne Sperrluft)
  2. `δ = 2,0 mm`, `u_ax = 2,5 m/s` (Auslegungspunkt)
  3. `δ = 2,0 mm`, `u_ax = 6,0 m/s` (starke Sperrluft)
  4. `δ = 0,8 mm`, `u_ax = 2,5 m/s` (Serien-Spalt-Vergleich)
- Für jeden Punkt: `5` Tropfenklassen aus `wickelkopf_to_luftspalt.json` (`25 µm`, `60 µm`, `120 µm`, `400 µm`, `D32 ≈ 1.200 µm`, je `1.600` Partikel = `8.000` Partikel total) an `z = 0,5 mm` injizieren (mit Eintrittsgeschwindigkeit aus `handoff`) → messen:
  - `eta_abw(d_um)`: Anteil der Partikel, die bei `z ≤ 0` zurückgedrückt werden,
  - `eta_wand(d_um)`: Anteil, der an Statorwand/Nutschlitz abgeschieden wird,
  - `eta_durchbruch(d_um)`: Anteil, der den Spalt bis `z ≥ L_z` durchdringt!

### Schritt 3.5 — Ausgabe-Dateien & Visualisierung
Unter `/home/cae/cae_projekte/20261230_113128/charts/`:
1. `sperrluft_mikro_kopplung_ergebnis.json` (alle 4 Punkte, alle 5 Tropfenklassen, Gates).
2. `sperrluft_mikro_kopplung_analyse.png` (4-Panel-Plot: 1. Abweisungskurve `η_abw(d_p)` über `u_ax`, 2. `P_windage` CFD vs. Wendt-Analytik, 3. Querschnitt Taylor-Wirbel + Nutschlitz-Geschwindigkeitsfeld `(u_y, u_z)`, 4. Vergleich `δ = 2,0 mm` vs. `0,8 mm`).
3. Optional: kurzes 3D-Visualisierungs-Standbild/Video der Partikelbahnen im abgewickelten Nut-Streifen (`sperrluft_mikro_streifen_3d.png`, landet automatisch in `/galerie` unter `sperrluft`!).

### Abnahme-Gates Block 3 (automatisch geprüft im Skript!)
- [ ] **Gate 1 (Stabilität):** `NaN`-frei, `u_lbm_max < 0,25`, stationäre Endphase (`|P_wind(t_end) - P_wind(0.8*t_end)| / P_wind < 10 %`).
- [ ] **Gate 2 (Windage-Plausibilität):** Verhältnis `P_wind_CFD / P_wind_Wendt ∈ [0,4; 2,5]` (Abweichungsfaktor wegen Nutschlitzen & LES offen ausweisen!).
- [ ] **Gate 3 (Physik-Monotonie):** `eta_durchbruch(u_ax = 6,0) < eta_durchbruch(u_ax = 2,5) < eta_durchbruch(u_ax = 0,0)` UND größere Tropfen (`400 / 1200 µm`) zeigen deutlich höhere Zentrifugal-Wandabscheidung als `25 µm`-Nebel.
- [ ] **Gate 4 (VRAM/Log):** Kontextschutz `--kompakt` aktiv (C++-Compiler-Output in `lauf.log`, Terminalausgabe `< 30` Zeilen).

---

## Block 4 — Optional: PyTorch-KI-Surrogat (`physics_surrogate/`) & WLTP-A/B-Kopplung (~1,5–2 h)

> **Startbedingung:** Block 4 wird **nur** gestartet, wenn Block 3 alle 4 Abnahme-Gates bestanden hat!

### Schritt 4.1 — DoE-Datensatz (`20` Punkte, Latin Hypercube)
Neues Skript `/home/cae/cae_projekte/hermes/ai-workspace/physics_surrogate/data/erzeuge_luftspalt_doe.py`:
- Ruft `run_luftspalt_kopplung.py --kompakt --ohne-bild` über `gpu_exklusiv.sh` für **20 Latin-Hypercube-Punkte** (inkl. 4 Eck-/Validierungspunkte) auf:
  - `rpm ∈ [2.000, 20.000]`
  - `spalt_mm ∈ [0,8, 2,0]`
  - `u_axial_ms ∈ [0,0, 12,0]`
  - `d_drop_um ∈ [25, 1200]` *(aus einem CFD-Lauf fallen alle 5 Tropfenklassen kostenlos gleichzeitig an → 20 CFD-Läufe × 5 Klassen = **100 echte Trainingsdatensätze**!)*
- Speichert sauber als CSV: `physics_surrogate/data/luftspalt_mikro_doe.csv` mit Spalten:
  `rpm, spalt_mm, u_axial_ms, d_drop_um, re_spalt, taylor, p_wind_cfd_W, p_wind_wendt_W, dp_sperrluft_mbar, eta_abw, eta_wand, eta_durchbruch`
- **Rechenzeit-Abschätzung:** 20 Läufe × ~45–60 s (bei `dauer_ms = 1,0 ms` für DoE) ≈ **15–20 min** auf RTX 3090.

### Schritt 4.2 — PyTorch-Surrogat trainieren (`physics_surrogate/.venv/bin/python`)
Neues Skript `/home/cae/cae_projekte/hermes/ai-workspace/physics_surrogate/train/train_luftspalt_surrogat.py`:
- Umgebung (verifiziert): `physics_surrogate/.venv/bin/python` (`torch 2.13.0+cu130`, `CUDA = True`).
- **Modell:** Kompaktes **Residual-MLP** (`4` Inputs `[rpm/20000, spalt_mm/2.0, u_axial/12.0, log10(d_drop_um)/3.5]` → `3` Hidden-Layer à `64` Neuronen mit `SiLU` → `3` Outputs `[log1p(p_wind_W), log1p(dp_mbar), sigmoid(eta_durchbruch)]`).
  - *Physik-Encoding:* `log1p` für streng positive Verlustleistungen/Drücke, `sigmoid` für Anteile `∈ [0, 1]`.
- **Validierung (ehrlich!):** Gruppen-Split nach CFD-Lauf (16 Läufe = 80 Zeilen Train, **4 komplett ungesehene Läufe = 20 Zeilen Val** — kein Data Leakage zwischen Tropfenklassen desselben Laufs!).
- **Monotonie-Prüfung nach Training:** Testgitter über `rpm ∈ [2k..20k]` und `u_axial ∈ [0..12]` auswerten → Verletzungsrate ausgeben.
- **Artefakte:**
  - Checkpoint: `physics_surrogate/checkpoints/luftspalt_mikro_mlp.pt` (inkl. Scaler-Parametern & Metriken-Dict),
  - Validierungs-Plot: `/home/cae/cae_projekte/20261230_113128/charts/sperrluft_surrogat_validierung.png` (Parity-Plots Predicted vs. CFD für `P_wind`, `Δp`, `η_durchbruch` + `R²` & `MAE`).

### Schritt 4.3 — Nicht-destruktive Kopplung in `run_system_wltp.py`
Zieldatei: `/home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/system-wltp-gesamtbilanz/scripts/run_system_wltp.py`
- **Bisherige analytische Berechnung bleibt 100 % Standard** (kein stilles Überschreiben bestehender Zahlen!).
- Neuer optionaler Parameter `--surrogat <pfad_zur_pt>`:
  - Berechnet im WLTP-Zyklus und in den Eckpunkten (`200 kW S1`, `130 km/h Autobahn`) die Luftspalt-Verluste **zusätzlich** über das geladene PyTorch-Surrogat (`< 1 ms` je Punkt), gekoppelt mit dem effektiven Ölnebel-Durchbruch `eta_durchbruch(n, u_ax)`!
  - Schreibt eine zusätzliche Vergleichsspalte **`3-in-1 (KI-Surrogat)`** in `system_wltp_bericht.md`, `system_wltp_analyse.png` und `system_wltp_ergebnis.json`.

### Abnahme-Gates Block 4
- [ ] Validierungs-`R² ≥ 0,95` für `P_wind` und `Δp`, `R² ≥ 0,90` für `eta_durchbruch` (auf ungesehenen CFD-Läufen!).
- [ ] Inference-Zeit `< 1 ms` pro Betriebspunkt (gemessen & ausgegeben).
- [ ] Monotonie-Fehler `< 2 %` über Drehzahl und Sperrluft.
- [ ] Wenn ein Gate verfehlt wird: ehrlich als „Studie / zu wenig DoE-Punkte“ markieren und **nicht** als freigegebenen WLTP-Ersatz verkaufen!

---

## Block 5 — Abschluss, Visual-Check, Dokumentation & GitHub (~15 min)

1. **Visuelle Prüfung (`read_file`)** aller neu erzeugten PNGs (`wickelkopf_zerstaeubung_fein_still.png`, `sperrluft_mikro_kopplung_analyse.png`, `sperrluft_surrogat_validierung.png`, `system_wltp_analyse.png`).
2. **Live-Galerie prüfen:**
   ```bash
   curl -sS "http://127.0.0.1:5000/api/galerie/20261230_113128" | python3 -c "import sys,json; d=json.load(sys.stdin); print(len(d['eintraege']), [e['datei'] for e in d['eintraege'] if 'mikro' in e['datei'] or 'surrogat' in e['datei']])"
   ```
3. **Bericht & Protokoll:**
   - Neue Erkenntnisse (runde U-Krone, größenaufgelöste `η_abw(d_p)`-Kurve, `δ = 2,0 vs. 0,8 mm`, KI-Surrogat-A/B-WLTP) knapp in `BERECHNUNGSREPORT_EVOLUTION_3IN1_E_ACHSE.md` ergänzen.
   - Falls während der Umsetzung echte Fehler/Überraschungen auftraten: knappen Eintrag in `/home/cae/cae_projekte/hermes/buch/ereignissprotokoll_ema/ereignisprotokoll.md` anfügen.
4. **Haken setzen & pushen:** Erledigte Punkte in `TODO.md` abhaken, sauberen Commit auf `main` erstellen und nach GitHub pushen (`spooles.out` und `buch/` außen vor lassen).

---

## Anhang A — Muse-1.5-Betriebsmodus (lokal über Ollama, 98k-Kontext & geteilte RTX 3090)

Dieser Anhang macht den Plan direkt mit **Muse 1.5** (`98.304` Token Kontextfenster, geteilte `24 GB VRAM` auf RTX 3090) sicher ausführbar — wahlweise **hybrid mit Helium** (empfohlen) oder **komplett lokal Block für Block**.

### A.1 Vier harte Muse-1.5-Schutzregeln

1. **1 Block = 1 frische Sitzung (Kontextschutz):**
   - Niemals alle 5 Blöcke in einer einzigen Muse-Sitzung laufen lassen (Ollama schneidet oberhalb von `98.304` Token still ab!).
   - Alle Compiler-, FluidX3D-, Blender- und PyTorch-Ausgaben immer in `lauf.log` umleiten und nur die letzten `25` Zeilen (`tail -n 25 lauf.log`) oder das kompakte JSON-Gate lesen.
2. **`gpu_exklusiv.sh` immer um ganze Batches (VRAM-Winterschlaf):**
   - `gpu_exklusiv.sh` entlädt Muse 1.5 sauber aus dem VRAM (`keep_alive=0`), führt den GPU-Befehl exklusiv aus, und Ollama lädt Muse 1.5 beim nächsten Zug automatisch neu (~10–25 s).
   - **Pflicht für Block 4 (20er-DoE):** `gpu_exklusiv.sh` **EINMAL** um das gesamte `erzeuge_luftspalt_doe.py` legen — **niemals** 20× einzeln in einer Schleife aufrufen!
   ```bash
   bash /home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
     python3 /home/cae/cae_projekte/hermes/ai-workspace/physics_surrogate/data/erzeuge_luftspalt_doe.py
   ```
3. **Max. 3 Reparaturversuche (Anti-Schleifen-Gate):**
   - Wenn `baue_hairpin_wickelkoepfe.py` (Block 1) nach **3 Parameter-Versuchen** (`dth_u = 0,55 → 0,48 → 0,42`) noch B-Rep-Kollisionen `> 0,5 mm³` meldet, oder `run_luftspalt_kopplung.py` (Block 3) nach **3 Versuchen** nicht kompiliert / `NaN` liefert: **sofort stoppen**, exakte Fehlermeldung + letzten Stand melden und an Helium/Nutzer übergeben (nicht blind weiterprobieren!).
4. **Sichtprüfung von Bildern:**
   - Da Muse 1.5 Bilder nicht wie ein Vision-Modell beurteilen kann, gibt Muse nach jedem Rendering immer die exakten Bildpfade aus; die Sichtprüfung (`wickelkopf_zerstaeubung_fein_still.png`, `sperrluft_mikro_kopplung_analyse.png`, `sperrluft_surrogat_validierung.png`) übernimmt kurz der Nutzer (oder Helium).

### A.2 Empfohlene Hybrid-Aufteilung (minimal Cloud-Tokens, höchste Zuverlässigkeit)

| Block | Empfohlener Agent | Warum |
|---|---|---|
| **Block 0** (Git-Checkpoint) | **Muse 1.5** | Standard-Git-Befehle, `0` Risiko. |
| **Block 1** (Runde Hairpin-U-Krone + Sichtcheck) | **Helium** *(oder Muse mit 3-Versuche-Gate)* | 3D-Bishop-Frame + visuelle Beurteilung der Rundung. |
| **Block 2** (Übergabe-JSON + Wickelkopf-Neulauf) | **Muse 1.5** | Schema steht 1:1 im Plan; GPU-Lauf läuft unbeaufsichtigt. |
| **Block 3 (Ersterstellung + 1 Testlauf)** | **Helium** *(oder Muse mit 3-Versuche-Gate)* | Neues Python+C++-Setup mit LES, `FORCE_FIELD` & Stokes-Tracking. |
| **Block 3 (4-Punkt-Basis-Sweep)** | **Muse 1.5** | Reiner Batch-Lauf mit automatischen 4 JSON-Gates. |
| **Block 4** (20er-DoE + PyTorch-MLP + WLTP-Vergleich) | **Muse 1.5** | Größte Token-Ersparnis; rein numerisch + automatische `R²`/Monotonie-Gates. |
| **Block 5** (Doku, Galerie-API, Git-Push) | **Muse 1.5** *(Bildblick durch Nutzer)* | Routine-Abnahme & Commit. |

### A.3 Fertige Einzelblock-Prompts für Muse 1.5 (Copy & Paste, je eine frische Sitzung)

- **Muse — Block 0 (Git-Checkpoint):**
  > *„Lies nur Abschnitt `0.` und `Block 0` in `PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md`. Führe genau Block 0 aus (ohne `spooles.out`), prüfe `git status -s` und melde den Commit-Hash.“*

- **Muse — Block 1 (nur falls lokal statt Helium):**
  > *„Lies `0.`, `Block 1` und `Anhang A.1` in `PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md`. Baue den Bishop-Frame und den C1-U-Bogen in `baue_hairpin_wickelkoepfe.py` ein, prüfe mit FreeCADCmd (`~/freecad_1.1_quellcode`) alle Kollisionen auf `0,000 mm³`. Nach max. 3 Versuchen bei verbleibender Kollision sofort stoppen und Befund melden. Danach kurzes Hero-Kontrollbild rendern und Bildpfad zur Sichtprüfung nennen.“*

- **Muse — Block 2 (Übergabe-JSON + Neulauf):**
  > *„Lies `0.`, `Block 2` und `Anhang A.1` in `PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md`. Ergänze den Export von `cfd_handoff/wickelkopf_to_luftspalt.json` exakt nach Schema in `run_wickelkopf_zerstaeubung_fein.py`, starte den einmaligen Konsistenz-Lauf über `gpu_exklusiv.sh` (Log in Datei, nur kompakte Zusammenfassung ausgeben) und melde die Kennwerte-Änderung sowie die Bildpfade.“*

- **Muse — Block 3 (Luftspalt-Streifen `0,05 mm/Zelle`):**
  > *„Lies `0.`, `Block 3` und `Anhang A.1` in `PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md`. Vermiss zuerst die reale Nutschlitzbreite aus `motor.FCStd`, klone `~/fluidx3d_cae_luftspalt` nach `~/fluidx3d_cae_luftspalt_mikro`, erstelle `run_luftspalt_kopplung.py` (mit `--kompakt` und allen 4 automatischen JSON-Gates) und starte zuerst EINEN Testlauf (`δ=2,0 mm, u_ax=2,5 m/s`) über `gpu_exklusiv.sh`. Erst wenn alle 4 Gates grün sind, starte `--sweep-basis` als einen gemeinsamen `gpu_exklusiv.sh`-Aufruf. Max. 3 Fix-Versuche bei Compiler-/NaN-Fehlern.“*

- **Muse — Block 4 (20er-DoE + PyTorch-Surrogat + WLTP-Vergleich):**
  > *„Lies `0.`, `Block 4` und `Anhang A.1` in `PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md`. Prüfe zuerst, dass alle 4 Gates in `sperrluft_mikro_kopplung_ergebnis.json` bestanden sind. Erstelle `erzeuge_luftspalt_doe.py` (20 LHS-Punkte) und führe es mit EINEM `gpu_exklusiv.sh`-Aufruf aus. Trainiere danach `train_luftspalt_surrogat.py` mit `physics_surrogate/.venv/bin/python` (Gruppen-Split 16/4, `R²`/Monotonie-Gates), ergänze `--surrogat` nicht-destruktiv in `run_system_wltp.py` und gib alle Validierungsmetriken + Plot-Pfade aus.“*

- **Muse — Block 5 (Abschluss & Push):**
  > *„Lies `Block 5` in `PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md`. Prüfe `/api/galerie/20261230_113128`, ergänze die Ergebnisse knapp in `BERECHNUNGSREPORT_EVOLUTION_3IN1_E_ACHSE.md`, hake erledigte Punkte in `TODO.md` ab und committe/pushe sauber auf `main` (ohne `spooles.out` und ohne `buch/`). Liste alle neuen Bild-/Videopfade zur Sichtprüfung auf.“*
