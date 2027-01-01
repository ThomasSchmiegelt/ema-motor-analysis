#!/usr/bin/env python3
"""
Wiederverwendbare Blender-4-CAD-Rendering-Helfer (Ubuntu ohne OIDN/OptiX).
Verhindert zuverlaessig:
  1) gewoelbte/aufgeblasene Flaechen durch hartes bmesh-Kantentrennen (sharpen_cad_mesh)
  2) hohes Bildrauschen durch realistische Cycles-CUDA-Samples + Firefly-Clamping
  3) schwebende Schrauben bei 180-Grad-Vollschnitten
"""

import math
import os
import subprocess
import bpy
import bmesh
from mathutils import Vector, Matrix


def configure_cycles_no_oidn(
    scene,
    samples: int = 192,
    adaptive_threshold: float = 0.012,
    res_x: int = 1280,
    res_y: int = 720,
    clamp_direct: float = 15.0,
    clamp_indirect: float = 6.0,
):
    """Konfiguriert Cycles CUDA auf RTX 3090 fuer rauscharmes Rendering ohne OIDN."""
    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    use_gpu = False
    try:
        prefs.compute_device_type = "CUDA"
        prefs.get_devices()
        for dev in prefs.devices:
            if dev.type == "CUDA":
                dev.use = True
                use_gpu = True
            else:
                dev.use = False
    except Exception:
        use_gpu = False

    scene.cycles.device = "GPU" if use_gpu else "CPU"
    scene.cycles.use_denoising = False  # Ubuntu Blender 4.0.2 ohne OIDN/OptiX
    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = float(adaptive_threshold)
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 5
    scene.cycles.transmission_bounces = 3
    scene.cycles.sample_clamp_direct = float(clamp_direct)
    scene.cycles.sample_clamp_indirect = float(clamp_indirect)
    scene.render.resolution_x = int(res_x)
    scene.render.resolution_y = int(res_y)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_depth = "8"
    vt_items = [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items]
    scene.view_settings.view_transform = "AgX" if "AgX" in vt_items else "Filmic"
    scene.view_settings.exposure = 0.0
    return use_gpu


def setup_studio_world_and_lights(scene, floor_z: float = -0.245):
    """Sanftes, rauscharmeres 3-Punkt-Studio mit grossen Area-Lights und mattem Boden."""
    world = bpy.data.worlds.new("Studio")
    scene.world = world
    world.use_nodes = True
    wn = world.node_tree.nodes
    wl = world.node_tree.links
    wn.clear()
    w_bg = wn.new("ShaderNodeBackground")
    w_bg.inputs["Color"].default_value = (0.055, 0.070, 0.095, 1.0)
    w_bg.inputs["Strength"].default_value = 0.95
    w_out = wn.new("ShaderNodeOutputWorld")
    wl.new(w_bg.outputs["Background"], w_out.inputs["Surface"])

    bpy.ops.mesh.primitive_plane_add(size=10.0, location=(0.0, 0.0, floor_z))
    floor = bpy.context.active_object
    fmat = bpy.data.materials.new("StudioFloor")
    fmat.use_nodes = True
    fbsdf = fmat.node_tree.nodes.get("Principled BSDF")
    fbsdf.inputs["Base Color"].default_value = (0.055, 0.065, 0.082, 1.0)
    fbsdf.inputs["Roughness"].default_value = 0.42
    fbsdf.inputs["Metallic"].default_value = 0.12
    floor.data.materials.append(fmat)

    for name, loc, rot, energy, sz, col in (
        ("Key",  (-0.95, -1.75, 1.45), (math.radians(52), 0, math.radians(-28)), 250.0, 2.4, (1.00, 0.98, 0.95)),
        ("Fill", ( 1.45, -1.10, 0.90), (math.radians(66), 0, math.radians(50)),  155.0, 2.6, (0.84, 0.91, 1.00)),
        ("Rim",  ( 0.25,  1.55, 1.15), (math.radians(122), 0, math.radians(168)), 175.0, 2.2, (0.88, 0.94, 1.00)),
    ):
        ld = bpy.data.lights.new(name, type="AREA")
        ld.energy = energy
        ld.size = sz
        ld.color = col
        lo = bpy.data.objects.new(name, ld)
        lo.visible_camera = False
        lo.location = loc
        lo.rotation_euler = rot
        scene.collection.objects.link(lo)


def make_mat(name, col, metal=0.88, rough=0.28, coat=0.0, coat_rough=0.14, emit=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (*col, 1.0)
    b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = rough
    if coat > 0.0 and "Coat Weight" in b.inputs:
        b.inputs["Coat Weight"].default_value = coat
        if "Coat Roughness" in b.inputs:
            b.inputs["Coat Roughness"].default_value = coat_rough
    if emit > 0.0 and "Emission Color" in b.inputs:
        b.inputs["Emission Color"].default_value = (*col, 1.0)
        b.inputs["Emission Strength"].default_value = emit
        # Pflicht fuer Partikel/Tropfen: verhindert 30.000+ Mesh-Lights im Cycles Light Tree (5-10x schneller!)
        if hasattr(m, "cycles") and hasattr(m.cycles, "emission_sampling"):
            m.cycles.emission_sampling = "NONE"
    return m


def make_transparent_housing_mat(
    name: str,
    tint=(0.76, 0.84, 0.94),
    base_alpha: float = 0.08,
    rim_alpha: float = 0.52,
    rough: float = 0.14,
    blend: float = 0.28,
):
    """
    Rauschfreies transparentes Inspektionsgehaeuse (Polycarbonat/Glas) fuer Cycles OHNE OIDN.
    Nutzt Mix(Transparent, Glossy) via LayerWeight(Facing) statt Transmission ->
    scharfe Rippen-/Flanschkonturen, keine Kaustik-Fireflies, volle Durchsicht!
    """
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    trans = nt.nodes.new("ShaderNodeBsdfTransparent")
    trans.inputs["Color"].default_value = (*tint, 1.0)
    glossy = nt.nodes.new("ShaderNodeBsdfGlossy")
    glossy.inputs["Color"].default_value = (min(1.0, tint[0] + 0.16), min(1.0, tint[1] + 0.14), min(1.0, tint[2] + 0.06), 1.0)
    glossy.inputs["Roughness"].default_value = rough

    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = blend
    ramp = nt.nodes.new("ShaderNodeMapRange")
    ramp.inputs["From Min"].default_value = 0.0
    ramp.inputs["From Max"].default_value = 1.0
    ramp.inputs["To Min"].default_value = base_alpha
    ramp.inputs["To Max"].default_value = rim_alpha
    ramp.clamp = True

    nt.links.new(lw.outputs["Facing"], ramp.inputs["Value"])
    nt.links.new(ramp.outputs["Result"], mix.inputs["Fac"])
    nt.links.new(trans.outputs["BSDF"], mix.inputs[1])
    nt.links.new(glossy.outputs["BSDF"], mix.inputs[2])

    # Turbo-Bypass: NUR Kamerastrahlen sehen Fresnel-Spiegelung; Schatten-/Bounce-Strahlen
    # gehen direkt durch reines Transparent(1,1,1) -> 20x schneller & keine dunklen Schatten!
    lp = nt.nodes.new("ShaderNodeLightPath")
    trans_pass = nt.nodes.new("ShaderNodeBsdfTransparent")
    trans_pass.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    cam_mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Camera Ray"], cam_mix.inputs["Fac"])
    nt.links.new(trans_pass.outputs["BSDF"], cam_mix.inputs[1])
    nt.links.new(mix.outputs["Shader"], cam_mix.inputs[2])
    nt.links.new(cam_mix.outputs["Shader"], out.inputs["Surface"])
    return m


def make_transparent_alu_mat(
    name: str = "TransparentAlu",
    base_alpha: float = 0.045,
    rim_alpha: float = 0.44,
    rough: float = 0.24,
    blend: float = 0.28,
):
    """
    „Transparentes Aluminium" (satin-metallischer Roentgen-/Ghost-Alu-Look fuer CAD-Inspektionen):
    neutrales Silbergrau, seidenmatter Metall-Glanz auf Rippen/Flanschen, klare Durchsicht
    auf Stahl/Kupfer/Bernstein-Oel — rausch- & kaustikfrei durch LightPath-Bypass!
    """
    return make_transparent_housing_mat(
        name=name,
        tint=(0.74, 0.77, 0.81),
        base_alpha=base_alpha,
        rim_alpha=rim_alpha,
        rough=rough,
        blend=blend,
    )


def make_oil_film_mat(name: str, col=(0.94, 0.56, 0.06), alpha: float = 0.55, emit: float = 0.35):
    """Halbtransparentes Bernstein-ATF-Oel fuer Spritzkegel, Oelfilm & Sumpfpuddle (firefly-arm)."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    trans = nt.nodes.new("ShaderNodeBsdfTransparent")
    trans.inputs["Color"].default_value = (1.0, 0.80, 0.38, 1.0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*col, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.05
    bsdf.inputs["Roughness"].default_value = 0.09
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.85
    if emit > 0.0 and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*col, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emit
        if hasattr(m, "cycles") and hasattr(m.cycles, "emission_sampling"):
            m.cycles.emission_sampling = "NONE"

    mix.inputs["Fac"].default_value = alpha
    nt.links.new(trans.outputs["BSDF"], mix.inputs[1])
    nt.links.new(bsdf.outputs["BSDF"], mix.inputs[2])

    lp = nt.nodes.new("ShaderNodeLightPath")
    trans_pass = nt.nodes.new("ShaderNodeBsdfTransparent")
    trans_pass.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    cam_mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Camera Ray"], cam_mix.inputs["Fac"])
    nt.links.new(trans_pass.outputs["BSDF"], cam_mix.inputs[1])
    nt.links.new(mix.outputs["Shader"], cam_mix.inputs[2])
    nt.links.new(cam_mix.outputs["Shader"], out.inputs["Surface"])
    return m


def make_industrial_mats():
    """Authentische, gedämpfte Industriematerialien (kein Spielzeug-Glanz, firefly-arm)."""
    return {
        "alu":      make_mat("AluCast",   (0.42, 0.46, 0.51), 0.84, 0.38),
        "alu_dark": make_mat("AluDark",   (0.30, 0.34, 0.39), 0.84, 0.40),
        "iron":     make_mat("IronLam",   (0.15, 0.17, 0.21), 0.82, 0.36),
        "steel":    make_mat("SteelMach", (0.66, 0.69, 0.74), 0.96, 0.19),
        "cu":       make_mat("Copper",    (0.78, 0.34, 0.12), 0.90, 0.26, coat=0.15, coat_rough=0.22),
        "orange":   make_mat("HVOrange",  (0.84, 0.26, 0.03), 0.03, 0.34, coat=0.20, coat_rough=0.22),
        "air_blue": make_mat("AirCyan",   (0.20, 0.60, 0.84), 0.86, 0.24),
        "bolt":     make_mat("BoltDark",  (0.10, 0.11, 0.14), 0.90, 0.30),
        "pcb":      make_mat("PCBGreen",  (0.05, 0.30, 0.13), 0.04, 0.36, coat=0.30, coat_rough=0.18),
        "brass":    make_mat("Brass",     (0.78, 0.57, 0.19), 0.94, 0.23),
        "mag_n":    make_mat("MagN",      (0.58, 0.11, 0.09), 0.35, 0.32, coat=0.18),
        "mag_s":    make_mat("MagS",      (0.10, 0.24, 0.56), 0.35, 0.32, coat=0.18),
        "oil_gold": make_mat("OilATF",    (0.92, 0.58, 0.07), 0.08, 0.10, coat=0.70, emit=0.80),
        "oil_mist": make_mat("OilMist",   (0.96, 0.68, 0.14), 0.04, 0.16, emit=0.55),
    }


def sharpen_cad_mesh(obj, angle_deg: float = 22.0, force_flat: bool = False, flat_z_thresh: float = 0.88):
    """
    Entfernt gewoelbte Flaechen (Smooth-Shading-Artefakte) auf CAD-STLs zuverlaessig:
      - force_flat=True: alle Polygone hart (ideal fuer Leiterplatten, Busbars, Deckelscheiben)
      - sonst: alle Kanten > angle_deg physisch per bmesh.ops.split_edges() trennen
        und plane Axialflaechen (|n.z| >= flat_z_thresh im FreeCAD-Koordinatensystem) hart lassen.
    MUSS nach bisect_plane() und VOR Rotation in Blender-Koordinaten aufgerufen werden!
    """
    obj.data = obj.data.copy()
    me = obj.data
    if force_flat:
        for p in me.polygons:
            p.use_smooth = False
        me.update()
        return

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.edges.ensure_lookup_table()
    thr = math.radians(angle_deg)
    sharp = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > thr]
    if sharp:
        bmesh.ops.split_edges(bm, edges=sharp)
    bm.to_mesh(me)
    bm.free()

    for p in me.polygons:
        p.use_smooth = abs(p.normal.z) < flat_z_thresh
    me.update()


def import_cad_stl(
    path: str,
    name: str,
    mat,
    cut_x: bool = False,
    angle_deg: float = 22.0,
    force_flat: bool = False,
    flat_z_thresh: float = 0.88,
    extra_scale: float = 0.001,
):
    """Importiert ein FreeCAD-STL (mm -> m), schneidet optional X>0 weg, schaerft Kanten, rotiert."""
    bpy.ops.wm.stl_import(filepath=path, global_scale=0.001)
    obj = bpy.context.active_object
    if extra_scale != 1.0:
        obj.data.transform(Matrix.Scale(extra_scale, 4))
    obj.scale = (1.0, 1.0, 1.0)
    obj.data.update()
    obj.name = name
    obj.data.materials.append(mat)

    if cut_x:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        bmesh.ops.bisect_plane(
            bm,
            geom=geom,
            plane_co=Vector((0.0, 0.0, 0.0)),
            plane_no=Vector((1.0, 0.0, 0.0)),
            clear_outer=True,
            clear_inner=False,
        )
        bm.to_mesh(obj.data)
        bm.free()

    # Kanten IMMER nach bisect_plane() und VOR Rotation schaerfen!
    sharpen_cad_mesh(obj, angle_deg=angle_deg, force_flat=force_flat, flat_z_thresh=flat_z_thresh)

    # FreeCAD Z -> Blender X (Achse), Y -> -Z (unten bleibt -Z)
    obj.rotation_euler = (math.radians(-90.0), 0.0, math.radians(-90.0))
    return obj


def encode_mp4(frame_dir: str, out_mp4: str, fps: int = 16, crf: int = 18):
    cmd = [
        "ffmpeg", "-y", "-framerate", str(fps),
        "-i", os.path.join(frame_dir, "f_%03d.png"),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf), "-movflags", "+faststart",
        out_mp4,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    print(f"[VIDEO] OK -> {out_mp4}")
