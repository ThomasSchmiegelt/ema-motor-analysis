"""Fotorealistisches 3D-Studio-Rendering des DRC-geprüften HV/LV-Inverter-PCBs mit Blender 4 (Cycles).

Erzeugt direkt aus der exakten Millimeter-Geometrie von ``compute_structured_pcb_layout(design)``:
- Gefräste FR-4-Leiterplatte (2,0 mm) mit echten Durchbrüchen (6× M4-Bohrungen + IEC-60664-1-Schlitz)
- Hochauflösende Lötstopplack-/Starkkupfer-Relief-/Silkscreen-Textur (105 µm F.Cu-Pours, Leiterbahnen,
  ENIG-Goldpads, 50 Vias, RefDes & IEC-60664-1-Warnmarkierungen)
- Detailgetreue 3D-Bauteile für jedes Footprint:
  - LQFP-64 STM32G474 mit 64 geformten Gull-Wing-Pins & Pin-1-Markierung
  - 6× D2PAK-7 SiC-MOSFETs mit gebürstetem Drain-Tab, 4 Beinen & Thermal-Vias
  - 2× blaue MKP-Folienkondensatoren (150µF/900V), Keramik-HV-Sicherung F1, Manganin-Shunt SH1
  - 3× Hall-Stromsensoren mit Kupfer-Primärschiene, M5-Busbar-Klemmen J_DC & J_MOT mit Messingmuttern
  - Isolations-ICs (ISO1042, PS1, 3× UCC21750 SOIC-16W) physisch über dem offenen Frässchlitz
  - Shrouded-Header (CAN-FD, JST-XH Resolver, NTC), 1206/0805 SMD-Widerstände/MLCCs & Quarz Y1
- Blender-4-Studio-Ausleuchtung (Cycles CUDA auf RTX 3090 mit automatischem CPU-Fallback + OIDN).

Direktaufruf durch Blender:
    blender --background --python ema_pcb_3d_blender.py -- <scene.json> <top_tex.png> <bump_tex.png> <out.png>
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any


# ═══════════════════════════════════════════════════════════════════════════
# TEIL 1: PYTHON-SEITIGE TEXTURERZEUGUNG & BLENDER-AUFRUF (kein bpy nötig)
# ═══════════════════════════════════════════════════════════════════════════

def _render_pcb_textures(pcb_res: dict[str, Any], design: dict[str, Any],
                         color_path: str, bump_path: str, rough_path: str) -> None:
    """Erzeugt pixelgenaue Top-Lötstopplack-, Kupfer-Relief- und Roughness-Maps (18 px/mm)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, FancyBboxPatch, Rectangle

    bw = float(pcb_res.get("board_w_mm") or 180.0)
    bh = float(pcb_res.get("board_h_mm") or 112.0)
    items = pcb_res.get("items") or []
    pours = pcb_res.get("pours") or []
    tracks = pcb_res.get("tracks") or []
    vias = pcb_res.get("vias") or []
    holes = pcb_res.get("holes") or []
    metrics = pcb_res.get("metrics") or {}
    specs = design.get("motor_specs") or {}
    cls = design.get("inverter_class") or {}

    dpi = 150
    fig_w = bw / 10.0  # 18.0 inch * 150 dpi = 2700 px (~15 px/mm!)
    fig_h = bh / 10.0

    def _new_canvas(bg: str):
        fig = plt.figure(figsize=(fig_w, fig_h), dpi=dpi)
        fig.patch.set_facecolor(bg)
        ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
        ax.set_facecolor(bg)
        ax.set_xlim(0.0, bw)
        ax.set_ylim(bh, 0.0)  # Y nach unten (PCB-Koordinaten)
        ax.set_aspect("equal", adjustable="box")
        ax.axis("off")
        return fig, ax

    # ── A. COLOR MAP (Smaragdgrüner Lötstopplack, helleres Grün über Kupfer, Goldpads, weißer Silkscreen) ─
    fig, ax = _new_canvas("#0b3a24")
    # Subtile Glasfaser-Struktur über FR-4 ohne Kupfer
    # B.Cu-Durchschein (leicht dunkleres Tiefgrün)
    for pr in pours:
        if pr.get("layer") != "B.Cu":
            continue
        x0, y0, x1, y1 = [float(v) for v in pr["rect"]]
        ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0,
                                    boxstyle="round,pad=0.0,rounding_size=1.2",
                                    facecolor="#0d442a", edgecolor="#135234", lw=0.6, zorder=1))
    # F.Cu Starkkupfer unter grünem Lötstopplack (typisches helleres, sattes PCB-Smaragdgrün!)
    for pr in pours:
        if pr.get("layer") != "F.Cu":
            continue
        x0, y0, x1, y1 = [float(v) for v in pr["rect"]]
        ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0,
                                    boxstyle="round,pad=0.0,rounding_size=1.2",
                                    facecolor="#15683d", edgecolor="#1f7f4c", lw=1.0, zorder=2))
    # F.Cu Leiterbahnen (helles Kupfer-durchscheinendes Grün)
    for tr in tracks:
        if tr.get("layer") != "F.Cu":
            continue
        pts = tr.get("pts") or []
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        lw_pt = max(1.6, float(tr.get("w") or 0.55) * 4.0)
        ax.plot(xs, ys, color="#1b7e49", lw=lw_pt, solid_capstyle="round", solid_joinstyle="round", zorder=3)

    # Isolations-Sperrzone (gelb-weiß gestrichelte Silkscreen-Warnlinie beidseits des Frässchlitzes)
    x_il = pcb_res.get("x_iso_l")
    x_ir = pcb_res.get("x_iso_r")
    if x_il is not None and x_ir is not None:
        x_il, x_ir = float(x_il), float(x_ir)
        ax.plot([x_il - 0.6, x_il - 0.6], [3.5, bh - 3.5], color="#f8fafc", lw=1.4, ls="--", zorder=4)
        ax.plot([x_ir + 0.6, x_ir + 0.6], [3.5, bh - 3.5], color="#f8fafc", lw=1.4, ls="--", zorder=4)
        gap_mm = float(metrics.get("min_hv_lv_gap_mm") or (x_ir - x_il))
        ax.text((x_il + x_ir) / 2.0, 6.4, f"HV ISO ≥ {gap_mm:.1f}mm",
                ha="center", va="center", fontsize=8.0, fontweight="bold", color="#fef08a", zorder=5)
        ax.text((x_il + x_ir) / 2.0, bh - 5.2, "IEC 60664-1",
                ha="center", va="center", fontsize=7.8, fontweight="bold", color="#fef08a", zorder=5)

    # Platinen-Beschriftung / Silkscreen-Kopf & -Fuß
    v_dc = float(specs.get("v_dc_V") or 800.0)
    i_max = float(specs.get("i_max_A") or 400.0)
    ax.text(23.0, 6.4, "P3 · LV FOC CONTROLLER (+3.3V)", ha="left", va="center",
            fontsize=8.0, fontweight="bold", color="#f8fafc", zorder=5)
    ax.text(bw - 14.0, 6.4, f"P1/P2 · B6 SiC INVERTER {v_dc:.0f}V / {i_max:.0f}A · 4L 105um Cu",
            ha="right", va="center", fontsize=8.2, fontweight="bold", color="#f8fafc", zorder=5)
    ax.text(14.0, bh - 4.2, f"EMA-CAE REV 2.0 · {str(cls.get('klasse') or 'HV-800V')} · DRC PASS",
            ha="left", va="center", fontsize=7.6, fontweight="bold", color="#e2e8f0", zorder=5)
    ax.text(bw - 14.0, bh - 4.2, "CAUTION HIGH VOLTAGE · 5.7 kVrms REINFORCED ISOLATION",
            ha="right", va="center", fontsize=7.6, fontweight="bold", color="#fef08a", zorder=5)

    # ENIG-Goldringe um Befestigungsbohrungen
    for h in holes:
        hx, hy = float(h["x_mm"]), float(h["y_mm"])
        ax.add_patch(Circle((hx, hy), float(h.get("pad_mm", 7.8)) / 2.0,
                            facecolor="#d8a33a", edgecolor="#f5d576", lw=0.8, zorder=4))
        ax.add_patch(Circle((hx, hy), float(h.get("drill_mm", 4.3)) / 2.0,
                            facecolor="#05080d", edgecolor="#a67c2e", lw=0.7, zorder=5))

    # ENIG-Goldpads & Silkscreen-Umrisse/RefDes je Bauteil
    for it in items:
        cx, cy = float(it["x_mm"]), float(it["y_mm"])
        x0, y0, x1, y1 = [float(v) for v in it["bbox"]]
        w, h = x1 - x0, y1 - y0
        pkg = str(it.get("package") or "")
        ref = str(it.get("ref") or "")

        # Weißer Silkscreen-Bestückungsrahmen
        if pkg not in ("SMD_0805", "SMD_1206", "SMD_3225"):
            ax.add_patch(Rectangle((x0 - 0.35, y0 - 0.35), w + 0.7, h + 0.7,
                                   facecolor="none", edgecolor="#f1f5f9", lw=1.1, zorder=4))

        # ENIG-Goldpads
        for p in it.get("pads") or []:
            px, py, pw, ph = float(p["x"]), float(p["y"]), float(p["w"]), float(p["h"])
            if p.get("drill"):
                ax.add_patch(Circle((px, py), max(pw, ph) / 2.0,
                                    facecolor="#dfb046", edgecolor="#f7dc84", lw=0.6, zorder=5))
                ax.add_patch(Circle((px, py), float(p["drill"]) / 2.0,
                                    facecolor="#070a0f", edgecolor="none", zorder=6))
            else:
                ax.add_patch(Rectangle((px - pw / 2.0, py - ph / 2.0), pw, ph,
                                       facecolor="#dfb046", edgecolor="#f7dc84", lw=0.35, zorder=5))

        # Weißer Silkscreen RefDes außen neben dem 3D-Bauteil (damit er im 3D-Foto scharf lesbar ist!)
        if pkg == "D2PAK-7":
            ax.text(cx, y0 - 1.3, ref, ha="center", va="bottom",
                    fontsize=8.2, fontweight="bold", color="#ffffff", zorder=7)
        elif pkg == "SMD_1206":
            is_hi = ref.endswith("H")
            ax.text(cx, (y0 - 1.1) if is_hi else (y1 + 1.1), ref,
                    ha="center", va="bottom" if is_hi else "top",
                    fontsize=7.2, fontweight="bold", color="#ffffff", zorder=7)
        elif pkg in ("SOIC-16W", "SOIC-8W", "ISO_DCDC"):
            ax.text(x0 - 1.0, cy, ref, ha="right", va="center",
                    fontsize=7.0, fontweight="bold", color="#ffffff", zorder=7)
        elif pkg == "LQFP-64":
            ax.text(cx, y1 + 1.4, "U1 STM32G474", ha="center", va="top",
                    fontsize=8.0, fontweight="bold", color="#ffffff", zorder=7)
        elif pkg in ("BUSBAR_M5", "BUSBAR_3P", "FILM_CAP_HV", "HV_FUSE", "SHUNT_4T", "CB_PFF_HALL", "HDR_4P", "JST_XH4", "HDR_2P"):
            ax.text(cx, y0 - 1.3, ref, ha="center", va="bottom",
                    fontsize=8.4, fontweight="bold", color="#ffffff", zorder=7)
            if pkg == "BUSBAR_M5":
                ax.text(x1 + 1.4, 18.5, "+", ha="left", va="center", fontsize=11.0, fontweight="bold", color="#fef08a", zorder=7)
                ax.text(x1 + 1.4, 31.5, "−", ha="left", va="center", fontsize=11.0, fontweight="bold", color="#93c5fd", zorder=7)
            elif pkg == "BUSBAR_3P":
                for ph_l, py_l in (("U", 55.0), ("V", 74.0), ("W", 93.0)):
                    ax.text(x1 + 1.8, py_l, ph_l, ha="left", va="center", fontsize=10.5, fontweight="bold", color="#fef08a", zorder=7)
        else:
            ax.text(cx, y0 - 1.0, ref, ha="center", va="bottom",
                    fontsize=7.2, fontweight="bold", color="#ffffff", zorder=7)

    # Plated Thermal & GND Vias
    for v in vias:
        vx, vy, vr = float(v["x"]), float(v["y"]), float(v.get("r") or 0.55)
        ax.add_patch(Circle((vx, vy), vr * 1.45, facecolor="#dfb046", edgecolor="#f7dc84", lw=0.4, zorder=6))
        ax.add_patch(Circle((vx, vy), vr * 0.62, facecolor="#05080d", edgecolor="none", zorder=7))

    fig.savefig(color_path, dpi=dpi, facecolor="#0b3a24")
    plt.close(fig)

    # ── B. BUMP / HEIGHT MAP (105 µm Starkkupfer-Relief & Pads leicht erhaben!) ─
    fig, ax = _new_canvas("#202020")
    for pr in pours:
        if pr.get("layer") != "F.Cu":
            continue
        x0, y0, x1, y1 = [float(v) for v in pr["rect"]]
        ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0,
                                    boxstyle="round,pad=0.0,rounding_size=1.2",
                                    facecolor="#909090", edgecolor="#b0b0b0", lw=1.0, zorder=2))
    for tr in tracks:
        if tr.get("layer") != "F.Cu":
            continue
        pts = tr.get("pts") or []
        if len(pts) < 2:
            continue
        ax.plot([p[0] for p in pts], [p[1] for p in pts],
                color="#989898", lw=max(1.6, float(tr.get("w") or 0.55) * 4.0),
                solid_capstyle="round", solid_joinstyle="round", zorder=3)
    for it in items:
        for p in it.get("pads") or []:
            px, py, pw, ph = float(p["x"]), float(p["y"]), float(p["w"]), float(p["h"])
            if p.get("drill"):
                ax.add_patch(Circle((px, py), max(pw, ph) / 2.0, facecolor="#e8e8e8", edgecolor="none", zorder=4))
            else:
                ax.add_patch(Rectangle((px - pw / 2.0, py - ph / 2.0), pw, ph, facecolor="#e8e8e8", edgecolor="none", zorder=4))
    for v in vias:
        ax.add_patch(Circle((float(v["x"]), float(v["y"])), float(v.get("r") or 0.55) * 1.45,
                            facecolor="#dcdcdc", edgecolor="none", zorder=5))
    fig.savefig(bump_path, dpi=dpi, facecolor="#202020")
    plt.close(fig)

    # ── C. METALLIC MASK (schwarz = Lötstopplack dielektrisch, weiß = ENIG-Goldpads & Vias!) ─
    fig, ax = _new_canvas("#000000")
    for h in holes:
        ax.add_patch(Circle((float(h["x_mm"]), float(h["y_mm"])), float(h.get("pad_mm", 7.8)) / 2.0,
                            facecolor="#ffffff", edgecolor="none", zorder=3))
    for it in items:
        for p in it.get("pads") or []:
            px, py, pw, ph = float(p["x"]), float(p["y"]), float(p["w"]), float(p["h"])
            if p.get("drill"):
                ax.add_patch(Circle((px, py), max(pw, ph) / 2.0, facecolor="#ffffff", edgecolor="none", zorder=4))
            else:
                ax.add_patch(Rectangle((px - pw / 2.0, py - ph / 2.0), pw, ph, facecolor="#ffffff", edgecolor="none", zorder=4))
    for v in vias:
        ax.add_patch(Circle((float(v["x"]), float(v["y"])), float(v.get("r") or 0.55) * 1.45,
                            facecolor="#ffffff", edgecolor="none", zorder=5))
    fig.savefig(rough_path, dpi=dpi, facecolor="#000000")
    plt.close(fig)


def render_pcb_3d_png(
    pcb_res: dict[str, Any],
    design: dict[str, Any],
    out_path: str,
    *,
    samples: int = 192,
    res_x: int = 1920,
    res_y: int = 1200,
    timeout_s: int = 180,
) -> str:
    """Rendert das strukturierte PCB fotorealistisch in 3D via Blender 4 (Cycles CUDA / CPU)."""
    blender_bin = shutil.which("blender")
    if not blender_bin:
        raise RuntimeError("Blender nicht installiert (blender nicht im PATH)")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp_out = f"{out_path}.tmp.{os.getpid()}.png"

    with tempfile.TemporaryDirectory(prefix="ema_pcb3d_") as tmpdir:
        scene_json = os.path.join(tmpdir, "scene.json")
        color_tex = os.path.join(tmpdir, "pcb_color.png")
        bump_tex = os.path.join(tmpdir, "pcb_bump.png")
        metal_tex = os.path.join(tmpdir, "pcb_metal.png")

        _render_pcb_textures(pcb_res, design, color_tex, bump_tex, metal_tex)
        payload = {
            "pcb": pcb_res,
            "specs": design.get("motor_specs") or {},
            "cls": design.get("inverter_class") or {},
            "project_name": design.get("project_name") or "B6_Inverter",
            "samples": int(samples),
            "res_x": int(res_x),
            "res_y": int(res_y),
        }
        with open(scene_json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)

        script_path = os.path.abspath(__file__)
        cmd = [
            blender_bin, "--background", "--factory-startup",
            "--python", script_path,
            "--", scene_json, color_tex, bump_tex, metal_tex, tmp_out,
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout_s, check=False,
            )
            if proc.returncode != 0 or not os.path.isfile(tmp_out) or os.path.getsize(tmp_out) < 10000:
                tail = (proc.stderr or proc.stdout or "")[-800:]
                raise RuntimeError(f"Blender 3D-PCB-Render fehlgeschlagen (rc={proc.returncode}): {tail}")
            os.replace(tmp_out, out_path)
        finally:
            if os.path.exists(tmp_out):
                try:
                    os.remove(tmp_out)
                except OSError:
                    pass
    return out_path


# ═══════════════════════════════════════════════════════════════════════════
# TEIL 2: BLENDER-4-SZENENGENERATOR (läuft nur unter `blender --python`)
# ═══════════════════════════════════════════════════════════════════════════

def _run_in_blender() -> None:
    import bpy
    import bmesh
    from mathutils import Euler, Vector

    argv = sys.argv
    if "--" not in argv:
        raise SystemExit("Argumente nach '--' fehlen")
    args = argv[argv.index("--") + 1:]
    scene_json, color_tex, bump_tex, metal_tex, out_png = args[:5]

    with open(scene_json, encoding="utf-8") as f:
        data = json.load(f)

    pcb = data["pcb"]
    bw = float(pcb.get("board_w_mm") or 180.0)
    bh = float(pcb.get("board_h_mm") or 112.0)
    bt = 2.0  # 2,0 mm FR-4 Starkkupfer-Platine (Automotive)
    items = pcb.get("items") or []
    holes = pcb.get("holes") or []
    slots = pcb.get("slots") or []
    samples = int(data.get("samples") or 96)
    res_x = int(data.get("res_x") or 1920)
    res_y = int(data.get("res_y") or 1200)

    # Skalierung: 1 Blender-Einheit = 10 mm (saubere Kamera-Clipping- & Tiefenschärfe-Werte)
    S = 0.1

    def to_b(x_mm: float, y_mm: float, z_mm: float) -> tuple[float, float, float]:
        # PCB-Mitte bei (0, 0), +X rechts, +Y nach hinten (y_mm=0 oben -> +bh/2)
        return ((x_mm - bw / 2.0) * S, (bh / 2.0 - y_mm) * S, z_mm * S)

    # ── Szene komplett leeren ───────────────────────────────────────────────
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # ── Render-Engine: Cycles CUDA (RTX 3090) nur bei >=2,5 GiB freiem VRAM, sonst CPU (E-104-Fix) ──
    scene.render.engine = "CYCLES"
    use_gpu = False
    vram_free_mib = None
    try:
        _smi = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        if _smi.returncode == 0 and _smi.stdout.strip():
            vram_free_mib = int(_smi.stdout.strip().splitlines()[0].strip())
    except Exception:
        pass
    if vram_free_mib is None or vram_free_mib >= 2500:
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            prefs.compute_device_type = "CUDA"
            prefs.get_devices()
            for d in prefs.devices:
                if d.type == "CUDA":
                    d.use = True
                    use_gpu = True
                else:
                    d.use = False
        except Exception:
            use_gpu = False
    else:
        print(f"[pcb_3d] Wenig freies VRAM ({vram_free_mib} MiB < 2500 MiB) -> CPU-Fallback (E-104-Schutz)")

    scene.cycles.device = "GPU" if use_gpu else "CPU"
    scene.cycles.samples = samples if use_gpu else min(samples, 64)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.012
    # Ubuntu-Blender ist teils ohne OpenImageDenoiser kompiliert — hohe GPU-Samplezahl
    # liefert schärfere Silkscreen- & Pin-Details ohne Denoiser-Weichzeichnung.
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 4
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = out_png

    # Filmic / AgX Farbmanagement (Blender 4.0)
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Punchy"
    except Exception:
        scene.view_settings.view_transform = "Filmic"
    scene.view_settings.exposure = 0.48

    # ── Material-Bibliothek (PBR) ───────────────────────────────────────────
    def make_pbr(name: str, color: tuple[float, float, float, float],
                 metallic: float = 0.0, roughness: float = 0.35,
                 coat: float = 0.0, coat_rough: float = 0.1) -> Any:
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Metallic"].default_value = metallic
        bsdf.inputs["Roughness"].default_value = roughness
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = coat
            bsdf.inputs["Coat Roughness"].default_value = coat_rough
        return mat

    M_FR4_EDGE  = make_pbr("FR4_Edge",     (0.36, 0.34, 0.22, 1.0), metallic=0.0, roughness=0.62)
    M_EPOXY_BLK = make_pbr("Epoxy_Black",  (0.032, 0.035, 0.042, 1.0), metallic=0.0, roughness=0.34, coat=0.15)
    M_EPOXY_IC  = make_pbr("Epoxy_IC",     (0.045, 0.048, 0.056, 1.0), metallic=0.0, roughness=0.38)
    M_HOUSING   = make_pbr("PA66_Black",   (0.042, 0.046, 0.052, 1.0), metallic=0.0, roughness=0.45)
    M_JST_WHT   = make_pbr("JST_White",    (0.86, 0.85, 0.80, 1.0), metallic=0.0, roughness=0.38)
    M_CAP_BLUE  = make_pbr("MKP_Blue",     (0.045, 0.18, 0.44, 1.0), metallic=0.0, roughness=0.22, coat=0.45, coat_rough=0.12)
    M_CERAMIC   = make_pbr("Fuse_Ceramic", (0.90, 0.89, 0.84, 1.0), metallic=0.0, roughness=0.28, coat=0.25)
    M_HALL_TEAL = make_pbr("Hall_Body",    (0.035, 0.06, 0.07, 1.0), metallic=0.0, roughness=0.36)
    M_MLCC_TAN  = make_pbr("MLCC_Tan",     (0.54, 0.36, 0.16, 1.0), metallic=0.0, roughness=0.26, coat=0.35)
    M_TIN       = make_pbr("Tin_Silver",   (0.78, 0.80, 0.83, 1.0), metallic=0.98, roughness=0.22)
    M_STEEL     = make_pbr("Brushed_Stl",  (0.70, 0.72, 0.75, 1.0), metallic=0.96, roughness=0.28)
    M_COPPER    = make_pbr("Copper_Bus",   (0.85, 0.43, 0.22, 1.0), metallic=0.98, roughness=0.22)
    M_BRASS     = make_pbr("Brass_M5",     (0.86, 0.68, 0.25, 1.0), metallic=0.98, roughness=0.20)
    M_MANGANIN  = make_pbr("Manganin",     (0.46, 0.33, 0.22, 1.0), metallic=0.90, roughness=0.34)
    M_GOLD      = make_pbr("ENIG_Gold",    (0.92, 0.72, 0.22, 1.0), metallic=0.98, roughness=0.18)
    M_LASER     = make_pbr("Laser_White",  (0.92, 0.94, 0.96, 1.0), metallic=0.0, roughness=0.45)
    M_STUDIO    = make_pbr("Studio_Floor", (0.94, 0.95, 0.97, 1.0), metallic=0.0, roughness=0.38)

    # Top-Lötstopplack-Material mit hochauflösender Color + Bump + Metallic-Map
    M_PCB_TOP = bpy.data.materials.new("PCB_Top_SolderMask")
    M_PCB_TOP.use_nodes = True
    nt = M_PCB_TOP.node_tree
    bsdf_top = nt.nodes.get("Principled BSDF")

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    img_col = nt.nodes.new("ShaderNodeTexImage")
    img_col.image = bpy.data.images.load(color_tex)
    img_col.extension = "EXTEND"

    img_bmp = nt.nodes.new("ShaderNodeTexImage")
    img_bmp.image = bpy.data.images.load(bump_tex)
    img_bmp.image.colorspace_settings.name = "Non-Color"
    img_bmp.extension = "EXTEND"

    img_met = nt.nodes.new("ShaderNodeTexImage")
    img_met.image = bpy.data.images.load(metal_tex)
    img_met.image.colorspace_settings.name = "Non-Color"
    img_met.extension = "EXTEND"

    bump_node = nt.nodes.new("ShaderNodeBump")
    bump_node.inputs["Strength"].default_value = 0.28
    bump_node.inputs["Distance"].default_value = 0.015

    # Roughness: 0.24 auf Lötstopplack, 0.16 auf ENIG-Goldpads
    map_r = nt.nodes.new("ShaderNodeMapRange")
    map_r.inputs["From Min"].default_value = 0.0
    map_r.inputs["From Max"].default_value = 1.0
    map_r.inputs["To Min"].default_value = 0.25
    map_r.inputs["To Max"].default_value = 0.16

    nt.links.new(tex_coord.outputs["UV"], img_col.inputs["Vector"])
    nt.links.new(tex_coord.outputs["UV"], img_bmp.inputs["Vector"])
    nt.links.new(tex_coord.outputs["UV"], img_met.inputs["Vector"])
    nt.links.new(img_col.outputs["Color"], bsdf_top.inputs["Base Color"])
    nt.links.new(img_met.outputs["Color"], bsdf_top.inputs["Metallic"])
    nt.links.new(img_met.outputs["Color"], map_r.inputs["Value"])
    nt.links.new(map_r.outputs["Result"], bsdf_top.inputs["Roughness"])
    nt.links.new(img_bmp.outputs["Color"], bump_node.inputs["Height"])
    nt.links.new(bump_node.outputs["Normal"], bsdf_top.inputs["Normal"])
    if "Coat Weight" in bsdf_top.inputs:
        bsdf_top.inputs["Coat Weight"].default_value = 0.55
        bsdf_top.inputs["Coat Roughness"].default_value = 0.14

    M_PCB_BOT = make_pbr("PCB_Bot_Mask", (0.025, 0.14, 0.08, 1.0), metallic=0.0, roughness=0.28, coat=0.45)

    # ── Geometrie-Helfer ────────────────────────────────────────────────────
    def add_box(name: str, cx: float, cy: float, z0: float, sx: float, sy: float, sz: float,
                mat: Any, bevel: float = 0.0) -> Any:
        mesh = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(sx * S, sy * S, sz * S), verts=bm.verts)
        if bevel > 0.0:
            bmesh.ops.bevel(bm, geom=bm.edges[:], offset=bevel * S, segments=2, affect="EDGES", clamp_overlap=True)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        obj.location = to_b(cx, cy, z0 + sz / 2.0)
        obj.data.materials.append(mat)
        scene.collection.objects.link(obj)
        return obj

    def add_cyl(name: str, cx: float, cy: float, z0: float, r: float, h: float,
                mat: Any, segs: int = 28, rot_euler: tuple[float, float, float] = (0, 0, 0)) -> Any:
        mesh = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs,
                              radius1=r * S, radius2=r * S, depth=h * S)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        obj.location = to_b(cx, cy, z0 + h / 2.0)
        obj.rotation_euler = Euler(rot_euler, "XYZ")
        obj.data.materials.append(mat)
        scene.collection.objects.link(obj)
        return obj

    def add_hex_nut(name: str, cx: float, cy: float, z0: float, r: float, h: float, mat: Any) -> Any:
        return add_cyl(name, cx, cy, z0, r, h, mat, segs=6)

    def add_label_text(name: str, txt: str, cx: float, cy: float, z_mm: float,
                       size_mm: float, mat: Any = M_LASER, rot_z: float = 0.0) -> Any:
        curve = bpy.data.curves.new(name=name, type="FONT")
        curve.body = txt
        curve.align_x = "CENTER"
        curve.align_y = "CENTER"
        curve.size = size_mm * S
        curve.extrude = 0.02 * S
        obj = bpy.data.objects.new(name, curve)
        obj.location = to_b(cx, cy, z_mm)
        obj.rotation_euler = Euler((0.0, 0.0, math.radians(rot_z)), "XYZ")
        obj.data.materials.append(mat)
        scene.collection.objects.link(obj)
        return obj

    # ── 1. FR-4 PLATINE MIT ECHTEN BOOLEAN-BOHRUNGEN & ISOLATIONSSCHLITZEN ─
    pcb_mesh = bpy.data.meshes.new("PCB_Board")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(bw * S, bh * S, bt * S), verts=bm.verts)
    # Leichte Eckenverrundung an den 4 vertikalen Kanten
    vert_edges = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > bt * S * 0.5]
    bmesh.ops.bevel(bm, geom=vert_edges, offset=2.4 * S, segments=5, affect="EDGES", clamp_overlap=True)
    bm.to_mesh(pcb_mesh)
    bm.free()

    pcb_obj = bpy.data.objects.new("PCB_Board", pcb_mesh)
    pcb_obj.location = (0.0, 0.0, (bt / 2.0) * S)
    pcb_obj.data.materials.append(M_PCB_TOP)   # 0 = Top
    pcb_obj.data.materials.append(M_PCB_BOT)   # 1 = Bottom
    pcb_obj.data.materials.append(M_FR4_EDGE)  # 2 = FR-4 Fräskante
    scene.collection.objects.link(pcb_obj)

    # Cutter für alle M4-Bohrungen & gefrästen IEC-60664-1-Isolationsschlitze
    cutters = []
    for idx, h in enumerate(holes):
        c = add_cyl(f"_cut_hole_{idx}", float(h["x_mm"]), float(h["y_mm"]), -1.0,
                    float(h.get("drill_mm", 4.3)) / 2.0, bt + 2.0, M_FR4_EDGE, segs=32)
        cutters.append(c)
    for idx, sl in enumerate(slots):
        c = add_box(f"_cut_slot_{idx}", sl["x"] + sl["w"] / 2.0, sl["y"] + sl["h"] / 2.0,
                    -1.0, sl["w"], sl["h"], bt + 2.0, M_FR4_EDGE, bevel=0.7)
        cutters.append(c)

    for idx, cut in enumerate(cutters):
        mod = pcb_obj.modifiers.new(name=f"Bool_{idx}", type="BOOLEAN")
        mod.operation = "DIFFERENCE"
        mod.solver = "EXACT"
        mod.object = cut

    # Boolean-Modifier anwenden & Cutter löschen
    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = pcb_obj.evaluated_get(deps)
    new_mesh = bpy.data.meshes.new_from_object(eval_obj)
    pcb_obj.modifiers.clear()
    pcb_obj.data = new_mesh
    for cut in cutters:
        bpy.data.objects.remove(cut, do_unlink=True)

    # Planare UV-Projektion exakt auf [0..bw] × [0..bh] + Materialien nach Flächennormale zuweisen
    uv_layer = pcb_obj.data.uv_layers.new(name="UVMap")
    for poly in pcb_obj.data.polygons:
        nz = poly.normal.z
        if nz > 0.7:
            poly.material_index = 0  # Top Lötstopplack + Textur
        elif nz < -0.7:
            poly.material_index = 1  # Bottom
        else:
            poly.material_index = 2  # FR-4 Fräskante / Schlitzwand
        for loop_idx in poly.loop_indices:
            v = pcb_obj.data.vertices[pcb_obj.data.loops[loop_idx].vertex_index].co
            u = (v.x / S + bw / 2.0) / bw
            # matplotlib y=0 oben -> Bildzeile 0 = v=1.0 in Blender UV
            vv = 1.0 - (bh / 2.0 - v.y / S) / bh
            uv_layer.data[loop_idx].uv = (max(0.0, min(1.0, u)), max(0.0, min(1.0, vv)))

    # ENIG-Goldhülsen in den 6 M4-Befestigungsbohrungen (echte durchkontaktierte Hülse!)
    for idx_h, h in enumerate(holes):
        hx, hy = float(h["x_mm"]), float(h["y_mm"])
        r_d = float(h.get("drill_mm", 4.3)) / 2.0
        r_p = float(h.get("pad_mm", 7.8)) / 2.0
        # Dünner oberer Goldring + Innenwand-Hülse (als Hohlzylinder via Torus/Ring)
        bm_r = bmesh.new()
        segs = 36
        for s_i in range(segs):
            a0 = 2.0 * math.pi * s_i / segs
            a1 = 2.0 * math.pi * (s_i + 1) / segs
            v0 = bm_r.verts.new((r_d * S * math.cos(a0), r_d * S * math.sin(a0), 0.0))
            v1 = bm_r.verts.new((r_d * S * math.cos(a1), r_d * S * math.sin(a1), 0.0))
            v2 = bm_r.verts.new((r_d * S * math.cos(a1), r_d * S * math.sin(a1), (bt + 0.05) * S))
            v3 = bm_r.verts.new((r_d * S * math.cos(a0), r_d * S * math.sin(a0), (bt + 0.05) * S))
            bm_r.faces.new((v0, v1, v2, v3))
            # Flacher Goldring oben
            vo0 = bm_r.verts.new((r_p * S * math.cos(a0), r_p * S * math.sin(a0), (bt + 0.05) * S))
            vo1 = bm_r.verts.new((r_p * S * math.cos(a1), r_p * S * math.sin(a1), (bt + 0.05) * S))
            bm_r.faces.new((v3, v2, vo1, vo0))
        bmesh.ops.remove_doubles(bm_r, verts=bm_r.verts, dist=1e-5)
        m_ring = bpy.data.meshes.new(f"HoleRing_{idx_h}")
        bm_r.to_mesh(m_ring)
        bm_r.free()
        o_ring = bpy.data.objects.new(f"HoleRing_{idx_h}", m_ring)
        o_ring.location = to_b(hx, hy, 0.0)
        o_ring.data.materials.append(M_GOLD)
        scene.collection.objects.link(o_ring)

    # ── 2. 3D-BAUTEILE FÜR JEDES FOOTPRINT ──────────────────────────────────
    for it in items:
        cx, cy = float(it["x_mm"]), float(it["y_mm"])
        w, h = float(it["w_mm"]), float(it["h_mm"])
        pkg = str(it.get("package") or "")
        ref = str(it.get("ref") or "")
        val = str(it.get("val") or "")
        pads = it.get("pads") or []

        if pkg == "LQFP-64":
            # STM32G474RET6: Epoxid-Körper + 64 silberne Gull-Wing-Pins + Pin-1-Punkt
            add_box(f"{ref}_body", cx, cy, bt + 0.18, 10.6, 10.6, 1.45, M_EPOXY_IC, bevel=0.22)
            add_cyl(f"{ref}_pin1", cx - 3.9, cy - 3.9, bt + 1.60, 0.55, 0.08, M_LASER, segs=18)
            add_label_text(f"{ref}_lbl", "STM32G474", cx, cy - 0.6, bt + 1.66, 1.45)
            add_label_text(f"{ref}_sub", "ARM M4 FOC", cx, cy + 1.6, bt + 1.66, 1.05)
            for p in pads:
                px, py, pw, ph = float(p["x"]), float(p["y"]), float(p["w"]), float(p["h"])
                # Fuß auf Pad + senkrechtes Bein + Schulter zum IC-Gehäuse
                add_box(f"{ref}_l", px, py, bt + 0.02, pw * 0.92, ph * 0.82, 0.25, M_TIN, bevel=0.04)
                dx = (cx - px) * 0.18
                dy = (cy - py) * 0.18
                add_box(f"{ref}_s", px + dx, py + dy, bt + 0.15, max(0.28, pw * 0.45), max(0.28, ph * 0.45), 0.72, M_TIN)

        elif pkg == "D2PAK-7":
            # 1200V SiC MOSFET: Gebürstetes Metall-Drain-Tab rechts + schwarzer Epoxidkörper + 4 Beine + sichtbare Thermal-Vias
            add_box(f"{ref}_tab", cx + 1.8, cy, bt + 0.04, 6.4, 9.8, 1.1, M_STEEL, bevel=0.12)
            add_box(f"{ref}_body", cx - 1.5, cy, bt + 0.15, 6.6, 10.2, 4.1, M_EPOXY_BLK, bevel=0.35)
            add_label_text(f"{ref}_lbl", ref, cx - 1.5, cy - 1.2, bt + 4.28, 1.65)
            add_label_text(f"{ref}_sub", "1200V SiC", cx - 1.5, cy + 1.6, bt + 4.28, 1.05)
            # 3 sichtbare Thermal-Via-Köpfe auf dem überstehenden Gold-Drain-Pad rechts neben dem Tab
            for vy_off in (-3.2, 0.0, 3.2):
                add_cyl(f"{ref}_tv", cx + 5.5, cy + vy_off, bt + 0.02, 0.65, 0.08, M_GOLD, segs=16)
                add_cyl(f"{ref}_tvd", cx + 5.5, cy + vy_off, bt + 0.05, 0.30, 0.09, M_EPOXY_BLK, segs=12)
            # 4 gebogene Metallbeine links auf den 4 Gate/Kelvin-Source-Pads
            for p in pads[1:]:
                px, py = float(p["x"]), float(p["y"])
                add_box(f"{ref}_pin_f", px, py, bt + 0.03, 2.3, 0.92, 0.35, M_TIN, bevel=0.06)
                add_box(f"{ref}_pin_u", px + 1.15, py, bt + 0.25, 0.55, 0.90, 1.65, M_TIN, bevel=0.06)
                add_box(f"{ref}_pin_t", px + 1.7, py, bt + 1.55, 1.2, 0.90, 0.45, M_TIN, bevel=0.06)

        elif pkg == "FILM_CAP_HV":
            # Niedrigprofil-Automotive-MKP-Folienkondensator (12,2 mm hoch -> F1 & SH1 bleiben frei sichtbar!)
            add_box(f"{ref}_body", cx, cy, bt + 0.35, w - 0.8, h - 0.6, 11.8, M_CAP_BLUE, bevel=0.55)
            add_label_text(f"{ref}_lbl", ref, cx, cy - 1.8, bt + 12.18, 2.4)
            add_label_text(f"{ref}_val", val or "150uF 900V", cx, cy + 2.0, bt + 12.18, 1.65)
            for p in pads:
                add_cyl(f"{ref}_pin", float(p["x"]), float(p["y"]), bt - 0.2, 0.65, 0.8, M_TIN, segs=16)

        elif pkg == "HV_FUSE":
            # Keramik-HV-Hauptsicherung mit blanken Kupfer-/Silber-Laschen & M4-Schrauben
            add_box(f"{ref}_lugL", cx - 8.2, cy, bt + 0.05, 6.2, 6.2, 1.2, M_TIN, bevel=0.1)
            add_box(f"{ref}_lugR", cx + 8.2, cy, bt + 0.05, 6.2, 6.2, 1.2, M_TIN, bevel=0.1)
            add_hex_nut(f"{ref}_boltL", cx - 8.5, cy, bt + 1.25, 2.2, 2.0, M_STEEL)
            add_hex_nut(f"{ref}_boltR", cx + 8.5, cy, bt + 1.25, 2.2, 2.0, M_STEEL)
            add_box(f"{ref}_cer", cx, cy, bt + 0.6, 11.8, 8.6, 8.8, M_CERAMIC, bevel=0.45)
            add_box(f"{ref}_capL", cx - 6.1, cy, bt + 0.8, 1.1, 8.7, 8.4, M_TIN, bevel=0.1)
            add_box(f"{ref}_capR", cx + 6.1, cy, bt + 0.8, 1.1, 8.7, 8.4, M_TIN, bevel=0.1)
            add_label_text(f"{ref}_lbl", f"{ref}  {val}", cx, cy, bt + 9.44, 1.45, mat=M_EPOXY_BLK)

        elif pkg == "SHUNT_4T":
            # Isabellenhütte-Stil Hochstrom-Shunt: 2 massive Kupferblöcke + Manganin-Brücke
            add_box(f"{ref}_cuL", cx - 6.8, cy, bt + 0.04, 5.8, 7.6, 3.2, M_COPPER, bevel=0.18)
            add_box(f"{ref}_cuR", cx + 6.8, cy, bt + 0.04, 5.8, 7.6, 3.2, M_COPPER, bevel=0.18)
            add_box(f"{ref}_mang", cx, cy, bt + 0.55, 8.4, 7.2, 2.5, M_MANGANIN, bevel=0.1)
            add_label_text(f"{ref}_lbl", f"{ref} {val}", cx, cy, bt + 3.08, 1.4)
            # 2 kleine Kelvin-Sense-Beinchen
            for px_k in (cx - 2.2, cx + 2.2):
                add_box(f"{ref}_kel", px_k, cy + 3.5, bt + 0.05, 1.1, 1.6, 0.7, M_TIN)

        elif pkg in ("BUSBAR_M5", "BUSBAR_3P"):
            # Hochstrom-Busbar-Klemmenblock mit Isolierkragen & massiven Messing-M5-Bolzen + Sechskantmuttern
            add_box(f"{ref}_base", cx, cy, bt + 0.05, w - 0.6, h - 0.6, 4.2, M_HOUSING, bevel=0.5)
            for idx_p, p in enumerate(pads):
                px, py = float(p["x"]), float(p["y"])
                # Kupfer-Auflageplatte + M5-Gewindebolzen + Gewinderillen + Unterlegscheibe + Sechskantmutter
                add_cyl(f"{ref}_wash_{idx_p}", px, py, bt + 4.2, 4.4, 1.0, M_COPPER, segs=32)
                add_cyl(f"{ref}_stud_{idx_p}", px, py, bt + 4.2, 2.35, 11.2, M_BRASS, segs=28)
                for th_z in (9.6, 10.6, 11.6, 12.6, 13.6, 14.5):
                    add_cyl(f"{ref}_th_{idx_p}", px, py, bt + th_z, 2.52, 0.42, M_BRASS, segs=24)
                add_hex_nut(f"{ref}_nut_{idx_p}", px, py, bt + 5.2, 4.1, 3.8, M_BRASS)
                # Isolier-Trennwände zwischen Polen
                if idx_p < len(pads) - 1:
                    py_mid = (py + float(pads[idx_p + 1]["y"])) / 2.0
                    add_box(f"{ref}_wall_{idx_p}", cx, py_mid, bt + 4.2, w - 1.2, 1.4, 7.5, M_HOUSING, bevel=0.2)

        elif pkg == "CB_PFF_HALL":
            # Hall-Stromsensor (ACS772-Stil): Kupfer-Primärschiene + schwarzer Hall-Körper + 3 Pins
            add_box(f"{ref}_bar", cx, cy, bt + 0.08, w - 0.4, 6.0, 1.6, M_COPPER, bevel=0.1)
            add_box(f"{ref}_body", cx, cy - 0.6, bt + 1.2, 7.8, 8.6, 5.4, M_HALL_TEAL, bevel=0.35)
            add_label_text(f"{ref}_lbl", ref, cx, cy - 0.6, bt + 6.64, 1.6)
            for px_s in (cx - 1.8, cx, cx + 1.8):
                add_box(f"{ref}_sp", px_s, cy - 4.4, bt + 0.04, 0.75, 1.2, 1.8, M_TIN)

        elif pkg in ("SOIC-16W", "SOIC-8W"):
            # Isolierter Wide-Body Gate-Treiber / CAN-Isolator direkt über dem offenen Frässchlitz!
            body_w = max(4.2, w - 4.0)
            add_box(f"{ref}_body", cx, cy, bt + 0.28, body_w, h - 0.6, 2.35, M_EPOXY_IC, bevel=0.25)
            add_cyl(f"{ref}_p1", cx - body_w / 2.0 + 1.2, cy - h / 2.0 + 1.6, bt + 2.62, 0.45, 0.06, M_LASER, segs=16)
            rot_txt = 90.0 if (pkg == "SOIC-16W" and body_w < 7.2) else 0.0
            add_label_text(f"{ref}_lbl", ref, cx, cy, bt + 2.66, 1.25 if body_w >= 7.0 else 1.05, rot_z=rot_txt)
            for p in pads:
                px, py, pw, ph = float(p["x"]), float(p["y"]), float(p["w"]), float(p["h"])
                add_box(f"{ref}_l", px, py, bt + 0.02, pw * 0.92, ph * 0.82, 0.25, M_TIN, bevel=0.04)
                sign = 1.0 if px < cx else -1.0
                add_box(f"{ref}_leg", px + sign * 0.9, py, bt + 0.18, 0.45, ph * 0.78, 1.25, M_TIN)

        elif pkg == "ISO_DCDC":
            # Niedrigprofil-HV-DC/DC-Wandler (6,8 mm -> U_ISO dahinter komplett sichtbar!)
            add_box(f"{ref}_body", cx, cy, bt + 0.35, w - 1.2, h - 0.4, 6.8, M_EPOXY_BLK, bevel=0.45)
            add_label_text(f"{ref}_lbl", f"{ref}  5.7kV", cx, cy - 1.8, bt + 7.18, 1.65)
            add_label_text(f"{ref}_val", val, cx, cy + 1.8, bt + 7.18, 1.4)
            for p in pads:
                add_cyl(f"{ref}_pin", float(p["x"]), float(p["y"]), bt - 0.2, 0.55, 0.9, M_TIN, segs=14)

        elif pkg in ("HDR_4P", "JST_XH4", "HDR_2P"):
            # Shrouded-Steckverbinder (CAN-FD schwarz, JST-XH cremeweiß, NTC schwarz) + Goldstifte
            mat_h = M_JST_WHT if pkg == "JST_XH4" else M_HOUSING
            sh_h = 7.4 if pkg == "JST_XH4" else 8.8
            add_box(f"{ref}_base", cx, cy, bt + 0.05, w - 1.0, h - 0.8, 2.2, mat_h, bevel=0.25)
            # 4 Seitenwände der Stiftwannen-Haube
            t_w = 1.2
            add_box(f"{ref}_wL", cx - (w - 1.0) / 2.0 + t_w / 2.0, cy, bt + 2.2, t_w, h - 0.8, sh_h - 2.2, mat_h, bevel=0.1)
            add_box(f"{ref}_wR", cx + (w - 1.0) / 2.0 - t_w / 2.0, cy, bt + 2.2, t_w, h - 0.8, sh_h - 2.2, mat_h, bevel=0.1)
            add_box(f"{ref}_wT", cx, cy - (h - 0.8) / 2.0 + t_w / 2.0, bt + 2.2, w - 1.0, t_w, sh_h - 2.2, mat_h, bevel=0.1)
            add_box(f"{ref}_wB", cx, cy + (h - 0.8) / 2.0 - t_w / 2.0, bt + 2.2, w - 1.0, t_w, sh_h - 2.2, mat_h, bevel=0.1)
            for p in pads:
                add_box(f"{ref}_pin", float(p["x"]), float(p["y"]), bt + 0.2, 0.72, 0.72, sh_h - 0.8, M_GOLD, bevel=0.06)

        elif pkg in ("SMD_1206", "SMD_0805"):
            is_cap = str(it.get("type") or "") == "C"
            b_mat = M_MLCC_TAN if is_cap else M_EPOXY_BLK
            bh_s = 1.05 if pkg == "SMD_1206" else 0.95
            bw_s = w - 1.4
            add_box(f"{ref}_b", cx, cy, bt + 0.04, bw_s, h - 0.4, bh_s, b_mat, bevel=0.08)
            for sx_off in (-bw_s / 2.0 - 0.15, +bw_s / 2.0 + 0.15):
                add_box(f"{ref}_cap", cx + sx_off, cy, bt + 0.02, 0.85, h - 0.32, bh_s + 0.08, M_TIN, bevel=0.08)

        elif pkg == "SMD_3225":
            # Metallgehäuse-Quarz 8 MHz
            add_box(f"{ref}_b", cx, cy, bt + 0.05, 4.4, 3.0, 0.65, M_EPOXY_BLK, bevel=0.08)
            add_box(f"{ref}_lid", cx, cy, bt + 0.65, 4.2, 2.8, 0.45, M_STEEL, bevel=0.12)

    # ── 3. STUDIO-HINTERGRUND (weiche Hohlkehle) & BELEUCHTUNG ──────────────
    # Bodenplatte + weiche Studio-Umgebung (helles technisches Produktstudio)
    floor = add_box("Studio_Floor", bw / 2.0, bh / 2.0, -2.0, 1400.0, 1400.0, 2.0, M_STUDIO)
    # 4 kleine Messing-Abstandshalter unter den Ecken, damit die Platine echt schwebend steht und Schatten wirft!
    for idx_s, h in enumerate(holes[:4]):
        add_cyl(f"Standoff_{idx_s}", float(h["x_mm"]), float(h["y_mm"]), -5.0, 3.4, 5.0, M_BRASS, segs=6)
    floor.location.z = (-5.0 - 1.0) * S

    # Studio World (helles neutrales Produktstudio-Umgebungslicht)
    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    bg_node = world.node_tree.nodes.get("Background")
    bg_node.inputs["Color"].default_value = (0.90, 0.93, 0.97, 1.0)
    bg_node.inputs["Strength"].default_value = 0.65

    def add_area_light(name: str, loc: tuple[float, float, float], target: tuple[float, float, float],
                       energy: float, size_x: float, size_y: float,
                       color: tuple[float, float, float]) -> None:
        ldata = bpy.data.lights.new(name=name, type="AREA")
        ldata.energy = energy
        ldata.shape = "RECTANGLE"
        ldata.size = size_x
        ldata.size_y = size_y
        ldata.color = color
        lobj = bpy.data.objects.new(name, ldata)
        lobj.location = loc
        direction = Vector(target) - Vector(loc)
        lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(lobj)

    # 3-Punkt-Produktstudio-Ausleuchtung (Key warm-weiß, Fill kühl-blau, Rim-Highlight + Top-Softbox)
    add_area_light("Key_Light",  (-13.0, -15.0, 20.0), (0.0, 0.0, 0.3), 1550.0, 18.0, 14.0, (1.0, 0.98, 0.95))
    add_area_light("Fill_Light", (17.0,  -13.0, 16.0), (0.0, 0.0, 0.3),  680.0, 18.0, 14.0, (0.90, 0.95, 1.0))
    add_area_light("Rim_Light",  (2.0,    20.0, 15.0), (0.0, 0.0, 0.5), 1100.0, 24.0,  7.0, (0.97, 0.99, 1.0))

    # ── 4. PRODUKTFOTO-KAMERA (komplette Platine mit allen 4 Ecken & F1/SH1/U_ISO frei sichtbar!) ─
    cam_data = bpy.data.cameras.new("ProductCam")
    cam_data.lens = 54.0
    cam_data.sensor_width = 36.0
    cam_data.clip_start = 0.1
    cam_data.clip_end = 500.0
    cam_data.dof.use_dof = True
    cam_data.dof.aperture_fstop = 9.0

    cam_obj = bpy.data.objects.new("ProductCam", cam_data)
    # 3/4-Hero-Perspektive mit 42°-Neigung: zeigt alle 4 Ecken + F1-Keramiksicherung + SH1-Shunt + U_ISO + offenen Frässchlitz!
    cam_pos = Vector((-6.8, -24.8, 22.8))
    cam_tgt = Vector((0.2, 0.15, 0.45))
    cam_obj.location = cam_pos
    cam_obj.rotation_euler = (cam_tgt - cam_pos).to_track_quat("-Z", "Y").to_euler()
    cam_data.dof.focus_distance = (cam_tgt - cam_pos).length
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    try:
        bpy.ops.render.render(write_still=True)
    except Exception:
        if scene.cycles.device == "GPU":
            scene.cycles.device = "CPU"
            scene.cycles.samples = min(scene.cycles.samples, 48)
            bpy.ops.render.render(write_still=True)
        else:
            raise


if __name__ == "__main__":
    if "bpy" in sys.modules or "--" in sys.argv:
        _run_in_blender()
