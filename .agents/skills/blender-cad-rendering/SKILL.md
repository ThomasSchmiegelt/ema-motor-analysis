---
name: blender-cad-rendering
description: Fotorealistisches, flächengetreues und rauscharmes Blender-4-Cycles-CUDA-Rendering von CAD-STLs (FreeCAD/OpenCASCADE) auf Ubuntu ohne OIDN/OptiX. Immer verwenden, wenn 3D-CAD-Baugruppen, Zahnräder, Gehäuse, Schnittbilder oder Turntable-/Animationsvideos gerendert werden — verhindert gewölbte Flächen (Smooth-Shading-Artefakte) und hohes Bildrauschen.
---

# Blender-4-CAD-Rendering (flächengetreu & rauscharm ohne OIDN)

## Zweck & Pflichtregeln

Ubuntu-Blender `4.0.2` bringt **weder OpenImageDenoise (OIDN) noch OptiX** mit (`compute_device_type = 'CUDA'`, `denoiser = []`). Zwei typische Fehler treten deshalb immer wieder auf — und müssen **strikt vermieden** werden:

1. **Gewölbte / aufgeblasene Flächen („Kissen-Effekt“):**
   Rohe CAD-STLs haben kein Kantentagging. Reines Smooth-Shading mittelt Normalen über `90°`-Kanten und lässt plane Deckel, Rippen, Zahnflanken und Schnittflächen gewölbt wirken.
   - **Pflichtlösung:** **Immer** `sharpen_cad_mesh(obj, angle_deg=22.0)` aus `scripts/cad_blender_utils.py` **nach** eventuellem `bisect_plane()` und **vor** der Szenenrotation anwenden! Es trennt alle Kanten mit Flächenwinkel `> angle_deg` physisch per `bmesh.ops.split_edges()`, und setzt plane Stirnflächen (`abs(p.normal.z) >= 0.88` im FreeCAD-Koordinatensystem) hart auf `use_smooth = False`.
   - Bei rein planaren Teilen (Leiterplatten, Busbars, Deckelscheiben, Dichtungen mit flachen Stirnen): `force_flat=True` oder `angle_deg=18.0`.
   - Niemals `use_auto_smooth` allein als ausreichend annehmen (in Blender 4.x teilweise ohne Effekt bzw. bei `bmesh`-Transformationen instabil).

2. **Hohes Bildrauschen / Fireflies:**
   Ohne OIDN ist alles unter `160` Samples körnig — `24` Samples sind nur für schnelle Layout-Tests zulässig!
   - **Standbilder (1920×1080):** `samples = 640..1024`, `adaptive_threshold = 0.005..0.008` (gemessen auf RTX 3090 CUDA: **22–27 s/Bild** bei `640 spp`).
   - **Videos / Animationen (1280×720):** `samples = 192..256`, `adaptive_threshold = 0.009..0.012` (gemessen auf RTX 3090 CUDA: ca. **4–6 s/Frame** bei `256 spp`).
   - **Firefly-Schutz:** `sample_clamp_direct = 15.0`, `sample_clamp_indirect = 6.0` (besonders wichtig bei leuchtenden Öl-/Partikel-Shadern).
   - **Keine übertriebenen Emissions-Partikel** (`emit <= 0.8`, stattdessen weiches `Area`-Licht + leichte `Coat`-Spiegelung).
   - **Harte GPU-Trennung:** Jedes CUDA-Rendering **immer** über `gpu_exklusiv.sh` (Skill `sperrluft-luftspalt-studie`) starten, damit Ollama (`muse`/`hydrogen`) vorher den VRAM freigibt.

3. **Schnittbilder & Schrauben:**
   - Beim `180°`-Vollschnitt (`bisect_plane`) müssen auch die Schrauben-STLs (`*_Bolts*.stl`) mitgeschnitten werden, sonst schweben Schrauben auf der offenen Schnittseite in der Luft.
   - `sharpen_cad_mesh()` **nach** `bisect_plane()` aufrufen, damit frisch geschnittene Kanten exakt scharf bleiben.

4. **Authentische Industriematerialien (kein Spielzeug-Glanz):**
   - Alu-Guss: dunkleres Satin-Aluminium `(0.42, 0.46, 0.51)`, `metallic=0.84`, `roughness=0.38`.
   - Elektroblech / Hohlrad: dunkles Anthrazit `(0.14, 0.16, 0.19)`, `metallic=0.82`, `roughness=0.36`.
   - Gehärteter Stahl (Zahnräder/Welle): `(0.66, 0.69, 0.74)`, `metallic=0.96`, `roughness=0.18`.
   - Kupfer (Haarnadeln/Busbars): warm-matt `(0.78, 0.34, 0.12)`, `metallic=0.90`, `roughness=0.26`, `coat=0.15` (nicht spiegelndes Gold!).
   - Schrauben (10.9 brüniert): `(0.10, 0.11, 0.14)`, `metallic=0.90`, `roughness=0.30`.
   - NdFeB-Magnete N/S: gedämpftes Oxidrot `(0.58, 0.11, 0.09)` / Kobaltblau `(0.10, 0.24, 0.56)`, `metallic=0.35`, `roughness=0.32`.

## 5. Innenteile ungeschnitten & transparentes Gehäuse bei Öl-/Strömungs-Videos

- **Keine rotierenden oder tragenden Innenteile schneiden!** Bei Explosions-/Schnittansichten darf nur das **äußere Gehäuse** per `cut_x=True` geöffnet werden (`Housing_*`, `EndShield_*`, `LE_CoolerHousing`, `LE_TopCover`, `Gearbox_Housing_A`, `Gearbox_Cover_A` inkl. deren Schrauben). `Rotor`, `Shaft`, `Air_Tube`, `Carrier`, `Sun`, `Planets`, `Pins` bleiben **vollständig ungeschnitten**.
- **Strömungs- & Ölverteilungs-Videos:** Das gesamte Gehäuse **ungeschnitten** belassen und mit **`make_transparent_housing_mat()`** (`Mix(Transparent, Glossy)` über `LayerWeight(Facing)` **mit `LightPath.Is Camera Ray`-Bypass** — **niemals** `Transmission=1.0`!) darstellen. Verdeckende Statoren/Hohlräder ebenfalls dezent transluzent einfärben.
- **Performance-Pflicht bei Partikel-/Tropfen-Meshes (`emission_sampling = 'NONE'`):** Sobald hunderte Öltropfen mit `Emission Strength > 0` gerendert werden, **muss** `mat.cycles.emission_sampling = 'NONE'` gesetzt sein (in `cad_blender_utils.py` bereits eingebaut), sonst landen zehntausende Mesh-Lights im Cycles Light Tree und bremsen die RTX 3090 um **5–10×** aus! Tropfen/Kernstrahlen/Ölsumpf außerdem **solid** glänzend statt transparent halten.
- **`bmesh`-Falle bei Tropfen-Batches:** Nach `bmesh.ops.create_uvsphere(...)` **immer** `ret["verts"]` verwenden — **niemals** `bm.verts[-N:]`, sonst bleiben unskalierte 2-Meter-Kugeln um die Kamera stehen und verlangsamen Cycles um `>12×`! Bei Flüssigkeits-Isoflächen aus VTK (`oil_%04d.stl`) `flat_z_thresh=1.01` und `angle_deg=60.0` setzen, damit runde Tropfen glatt bleiben.
- **Sichtfenster-Regel (Planetengetriebe):** Wenn der Träger ungeschnitten bleibt, `Gearbox_Carrier` leicht transluzent (`base_alpha=0.11, rim_alpha=0.50`) einfärben und frontal auf Sonne & 4 Planeten blicken.
- **Exakte Planetengetriebe-Kinematik (Willis, Pflicht bei Animationen!):** Ein zusammengefasstes `Gearbox_Planets.stl` **vor** `sharpen_cad_mesh()` per `bpy.ops.mesh.separate(type='LOOSE')` in seine 4 Einzel-Planeten zerlegen, die statische `FC→Blender`-Rotation direkt in die Vertices backen, den Ursprung jedes Planeten auf seinen Bolzenmittelpunkt (`R_C = 78,75 mm`) legen und alle 4 an ein `CarrierPivot` hängen: `CarrierPivot +θ`, `Sun +(1 + z_H/z_S)·θ` (hier `+5·θ`), jeder Planet **`-(z_H/z_P)·θ`** (hier `-112/42 = -8/3·θ`) um seinen eigenen Bolzen — garantiert **0,000° Zahnschlupf** an Sonne und Hohlrad!
- **Studio-Lichter bei Frontalansichten (`visible_camera = False`):** Bei frontalen Kameras (`-X → +X`) liegt das große `Fill`-Area-Light hinter dem Bauteil im Kamerabildfeld und erscheint als grelles weißes Rechteck im Hintergrund! Auf **allen** `LIGHT`-Objekten zwingend `obj.visible_camera = False` setzen (Reflektionen und Ausleuchtung bleiben 100 % erhalten, der Studiohintergrund bleibt sauber).
- **Ölmenge realistisch zeigen (`6 l/min` Trockensumpf):** Nicht nur wenige Kügelchen rendern, sondern Kombination aus (1) konischen Spritzfächern in die Zahneingriffe, (2) dichter Tröpfchenwolke (≥ 600 Tropfen in zwei Größen/Zonen), (3) umlaufendem Ölfilm an der Hohlrad-Innenwand und (4) seichtem ATF-Sumpf mit aktivem Abfluss in die Absaugtasche (`make_oil_film_mat()`).

## Wiederverwendbares Modul

[cad_blender_utils.py](file:///home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/blender-cad-rendering/scripts/cad_blender_utils.py) stellt bereit:
- `configure_cycles_no_oidn(scene, samples, adaptive_threshold, res_x, res_y)`
- `setup_studio_world_and_lights(scene, floor_z=-0.245)`
- `sharpen_cad_mesh(obj, angle_deg=22.0, force_flat=False, flat_z_thresh=0.88)`
- `import_cad_stl(path, name, mat, cut_x=False, angle_deg=22.0, force_flat=False, double_scale_check=True)`
- `make_transparent_housing_mat()` & `make_transparent_alu_mat()` & `make_oil_film_mat()` (rauschfreie Durchsicht als Plexiglas oder satin-metallisches „transparentes Aluminium“ & Ölfilme ohne Kaustiken)
- `make_industrial_mats()`
- `encode_mp4(frame_dir, out_mp4, fps=16, crf=18)`

## Pflicht-Check vor Abgabe

Nach jedem Rendering **immer** per `read_file` mindestens ein Standbild bzw. ein extrahiertes Video-Frame in `high` Resolution prüfen:
1. Sind plane Stirn-, Rippen-, Deckel- und Zahnflanken **eben** (keine gewölbten Schattierungsverläufe)?
2. Ist das Rauschen auf glatten Aluminium- und Bodenflächen sauber auskonvergiert?
3. Hängen bei Schnittbildern keine ungeschnittenen Schrauben/Flansche in der Luft?
