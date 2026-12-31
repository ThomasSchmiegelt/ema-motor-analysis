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

## Wiederverwendbares Modul

[cad_blender_utils.py](file:///home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/blender-cad-rendering/scripts/cad_blender_utils.py) stellt bereit:
- `configure_cycles_no_oidn(scene, samples, adaptive_threshold, res_x, res_y)`
- `setup_studio_world_and_lights(scene, floor_z=-0.245)`
- `sharpen_cad_mesh(obj, angle_deg=22.0, force_flat=False, flat_z_thresh=0.88)`
- `import_cad_stl(path, name, mat, cut_x=False, angle_deg=22.0, force_flat=False, double_scale_check=True)`
- `make_industrial_mats()`
- `encode_mp4(frame_dir, out_mp4, fps=16, crf=18)`

## Pflicht-Check vor Abgabe

Nach jedem Rendering **immer** per `read_file` mindestens ein Standbild bzw. ein extrahiertes Video-Frame in `high` Resolution prüfen:
1. Sind plane Stirn-, Rippen-, Deckel- und Zahnflanken **eben** (keine gewölbten Schattierungsverläufe)?
2. Ist das Rauschen auf glatten Aluminium- und Bodenflächen sauber auskonvergiert?
3. Hängen bei Schnittbildern keine ungeschnittenen Schrauben/Flansche in der Luft?
