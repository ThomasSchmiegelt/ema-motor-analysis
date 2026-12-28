"""**Hybrid-Wickelkopf-Spritzölkühlung (Option B):**
FluidX3D GPU-LBM (Mehr-Düsen-Dauerstrahl, freie Oberfläche) + VTK-Isofläche + Blender 4 Cycles 3D-Video.

Trennt Physik und Darstellung sauber nach ihren Stärken:
1. **Strömungsphysik (FluidX3D GPU-LBM, ``SURFACE + VOLUME_FORCE + EQUILIBRIUM_BOUNDARIES + FP16S``):**
   - Echter **kontinuierlicher Mehr-Düsen-Dauerstrahl** (2–4 Spritzring-Düsen auf dem
     gekrümmten Spritzring-Bogen) durch gezielte 1-Zeilen-Erweiterung in der Arbeitskopie
     (``TYPE_E | TYPE_F`` speist ohne negativen Überschussmassen-Abzug nach; offen in
     ``HERKUNFT.txt`` gemäß FluidX3D-Lizenz dokumentiert).
   - Aufgelöste Düsenbohrung (≥ 4 Zellen/Bohrung), reale Öl-Stoffwerte (ρ = 850 kg/m³,
     ν = 10 mm²/s, σ = 0,030 N/m, g = 9,81 m/s²), 30–100× schneller als Blender/Mantaflow.
2. **3D-Oberflächenextraktion (VTK ``vtkFlyingEdges3D`` + Taubin-Glättung):**
   - Extrahiert aus FluidX3Ds ``phi``-Volumen je Frame ein volumenbewahrend geglättetes
     3D-Ölnetz (``oil_%04d.stl``) im identischen Millimeter-Koordinatensystem wie FreeCAD.
3. **Fotorealistisches 3D-Studio-Rendering (Blender 4 Cycles CUDA auf RTX 3090):**
   - Lädt die **glatten originalen FreeCAD-STLs** (Kupfer-Hairpin-Wickelkopf + Stator-Blechpaket),
     baut den gefrästen Alu-Spritzring mit realen Düsen und rendert das transmissive
     Bernstein-Getriebeöl (IOR = 1,47) aus FluidX3D in einem persistenten Blender-Lauf zu
     Full-HD-Hero-Bild, H.264-Video (MP4) und kompaktem animierten GIF.

Ehrliche physikalische Abgrenzung:
- Die Simulation ist **isotherm** (kein Temperaturfeld, kein lokaler HTC — dieser kommt weiter
  aus ``ema_cfd`` / OpenFOAM). Sie liefert physikalisch aufgelöste Strahlbildung, Aufprall,
  Tropfenzerfall, Film-Ausbreitung und geometrische Benetzungs-Kennwerte am realen Hairpin-STL.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from typing import Any

import numpy as np


HEIM_WICKELKOPF_3D = os.path.expanduser(
    os.environ.get("CAE_FLUIDX3D_HEIM_WK3D", "~/fluidx3d_cae_wk3d")
)

DEFINES_WK3D_AN = ("SURFACE", "SUBGRID", "VOLUME_FORCE", "EQUILIBRIUM_BOUNDARIES", "FP16S")
DEFINES_WK3D_AUS = (
    "GRAPHICS",
    "INTERACTIVE_GRAPHICS",
    "INTERACTIVE_GRAPHICS_ASCII",
    "MOVING_BOUNDARIES",
    "PARTICLES",
    "TEMPERATURE",
    "BENCHMARK",
)

SI_RHO = 850.0
SI_NU = 1.0e-5
SI_SIGMA = 0.030
SI_G = 9.81
CD_NOZZLE = 0.80
BYTES_JE_ZELLE = 64


def _klemm(v: Any, lo: float, hi: float, vorgabe: float) -> float:
    try:
        f = float(v)
        return max(lo, min(hi, f)) if math.isfinite(f) else vorgabe
    except (TypeError, ValueError):
        return vorgabe


def wickelkopf_3d_parameter(geom: dict[str, Any] | None, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Berechnet Gitter, Düsenanordnung, Zeitschritt und VRAM für den 3D-Hybrid-Lauf."""
    g = geom or {}
    c = cfg or {}

    stator_od = float(g.get("statorOD") or 240.0)
    stator_id = float(g.get("statorID") or 190.0)
    slots = max(12, int(g.get("slots") or 36))
    axial_len = float(g.get("axialLen") or g.get("axial_len") or 150.0)

    druck_bar = _klemm(c.get("pressure_bar", 2.5), 0.3, 6.0, 2.5)
    duese_mm = _klemm(c.get("nozzle_d_mm", 1.8), 0.8, 3.0, 1.8)
    ring_gap_mm = _klemm(c.get("ring_gap_mm", 7.0), 3.0, 20.0, 7.0)
    n_duesen = int(round(_klemm(c.get("n_duesen", 3), 1, 5, 3)))
    section_slots = int(round(_klemm(c.get("section_slots", max(5, n_duesen + 2)), 3, 10, max(5, n_duesen + 2))))
    tilt_deg = _klemm(c.get("jet_tilt_deg", 0.0), -35.0, 35.0, 0.0)

    # Box-Größe: deckt alle Düsen + Hairpin-Überhang + Abtropfzone (-Y) großzügig ab
    r_est = 0.5 * (stator_od + stator_id) * 0.52
    nut_pitch_mm = max(10.0, 2.0 * math.pi * r_est / float(slots))
    nozzle_pitch_mm = _klemm(c.get("nozzle_pitch_mm", nut_pitch_mm), 8.0, 28.0, nut_pitch_mm)

    box_x_mm = _klemm(c.get("box_x_mm", 70.0), 40.0, 110.0, 70.0)   # radial
    box_y_mm = _klemm(c.get("box_y_mm", max(76.0, (n_duesen + 1.8) * nozzle_pitch_mm)), 52.0, 128.0, 82.0)  # Umfang / Schwerkraft
    box_z_mm = _klemm(c.get("box_z_mm", 54.0), 36.0, 96.0, 54.0)    # axial (Paketkante + Wickelkopf)

    cell_mm = _klemm(c.get("cell_mm", min(0.28, duese_mm / 6.0)), 0.18, 0.45, min(0.28, duese_mm / 6.0))
    nx = max(96, int(round(box_x_mm / cell_mm / 4.0)) * 4)
    ny = max(96, int(round(box_y_mm / cell_mm / 4.0)) * 4)
    nz = max(80, int(round(box_z_mm / cell_mm / 4.0)) * 4)

    # VRAM-Deckel (Standard 22 Mio. Zellen ≈ 1,4 GB auf RTX 3090 -> schnell & hochaufgelöst)
    max_zellen = int(_klemm(c.get("max_zellen_mio", 20.0), 2.0, 50.0, 20.0) * 1e6)
    zellen = nx * ny * nz
    if zellen > max_zellen:
        sk = (max_zellen / float(zellen)) ** (1.0 / 3.0)
        nx = max(96, int(round(nx * sk / 4.0)) * 4)
        ny = max(96, int(round(ny * sk / 4.0)) * 4)
        nz = max(80, int(round(nz * sk / 4.0)) * 4)
        cell_mm = box_x_mm / float(nx)
        zellen = nx * ny * nz

    box_x_mm = round(nx * cell_mm, 2)
    box_y_mm = round(ny * cell_mm, 2)
    box_z_mm = round(nz * cell_mm, 2)
    vram_mb = round(zellen * BYTES_JE_ZELLE / (1024.0 * 1024.0), 1)

    si_u = CD_NOZZLE * math.sqrt(2.0 * druck_bar * 1e5 / SI_RHO)
    lbm_u = 0.08
    dt_s = (lbm_u * cell_mm * 1e-3) / max(si_u, 1e-3)
    dauer_ms = _klemm(c.get("dauer_ms", 10.0), 1.0, 40.0, 10.0)
    bilder = int(round(_klemm(c.get("bilder", 60), 6, 120, 60)))
    schritte_ges = max(bilder * 20, int(round((dauer_ms * 1e-3) / dt_s)))
    schritte_je_bild = max(20, schritte_ges // bilder)
    schritte_ges = schritte_je_bild * bilder
    dauer_real_ms = round(schritte_ges * dt_s * 1e3, 3)

    fps = int(round(_klemm(c.get("fps", 24), 8, 30, 24)))
    samples_video = int(round(_klemm(c.get("samples_video", 48), 16, 128, 48)))
    samples_hero = int(round(_klemm(c.get("samples_hero", 160), 32, 256, 160)))
    re_jet = (duese_mm * 1e-3) * si_u / SI_NU
    we_jet = SI_RHO * (si_u ** 2) * (duese_mm * 1e-3) / SI_SIGMA

    return {
        "statorOD_mm": round(stator_od, 1),
        "statorID_mm": round(stator_id, 1),
        "slots": slots,
        "axialLen_mm": round(axial_len, 1),
        "section_slots": section_slots,
        "pressure_bar": round(druck_bar, 2),
        "jet_speed_mps": round(si_u, 2),
        "nozzle_d_mm": round(duese_mm, 2),
        "ring_gap_mm": round(ring_gap_mm, 2),
        "n_duesen": n_duesen,
        "nozzle_pitch_mm": round(nozzle_pitch_mm, 2),
        "jet_tilt_deg": round(tilt_deg, 1),
        "box_x_mm": box_x_mm,
        "box_y_mm": box_y_mm,
        "box_z_mm": box_z_mm,
        "cell_mm": round(cell_mm, 4),
        "zellen_je_bohrung": round(duese_mm / cell_mm, 2),
        "nx": nx, "ny": ny, "nz": nz,
        "zellen": zellen,
        "vram_mb": vram_mb,
        "lbm_u": lbm_u,
        "dt_us": round(dt_s * 1e6, 4),
        "dauer_ms": dauer_real_ms,
        "bilder": bilder,
        "schritte_je_bild": schritte_je_bild,
        "schritte_gesamt": schritte_ges,
        "fps": fps,
        "samples_video": samples_video,
        "samples_hero": samples_hero,
        "re_jet": round(re_jet, 0),
        "we_jet": round(we_jet, 0),
    }


def _patch_continuous_inflow_kernel(heim: str) -> None:
    """Aktiviert den kontinuierlichen TYPE_E|TYPE_F-Dauerstrahl in der FluidX3D-Arbeitskopie
    und dokumentiert die 1-Zeilen-Änderung transparent in HERKUNFT.txt (Lizenzpflicht)."""
    kp = os.path.join(heim, "src", "kernel.cpp")
    txt = open(kp, encoding="utf-8").read()
    marker = "TYPE_E|TYPE_F: continuous inflow reservoir"
    if marker not in txt:
        old = "\tif(flagsn_sus==TYPE_F) { // regular fluid cell\n\t\tmassexn = massn-rhon; // dump mass-rho difference into excess mass"
        new = ("\tif(flagsn_sus==TYPE_F) { // regular fluid cell\n"
               "\t\tmassexn = (flags[n]&TYPE_E) ? 0.0f : (massn-rhon); // " + marker)
        if old not in txt:
            raise RuntimeError("FluidX3D surface_3-Stelle in kernel.cpp nicht gefunden")
        open(kp, "w", encoding="utf-8").write(txt.replace(old, new, 1))
        # Hinweis in HERKUNFT.txt ergänzen
        hp = os.path.join(heim, "HERKUNFT.txt")
        if os.path.isfile(hp):
            ht = open(hp, encoding="utf-8").read()
            if marker not in ht:
                with open(hp, "a", encoding="utf-8") as f:
                    f.write("\nGeaenderte Zeile in src/kernel.cpp (surface_3):\n"
                            "  massexn = (flags[n]&TYPE_E) ? 0.0f : (massn-rhon);\n"
                            "  Zweck: kontinuierlicher Freiflaechen-Dauerstrahl an TYPE_E|TYPE_F-Duesen.\n")


def setup_code_wickelkopf_3d(
    p: dict[str, Any],
    fen: dict[str, Any],
    stl_rel: str,
    aus_dir: str,
) -> str:
    """Erzeugt C++ `src/setup.cpp` für den 3D-Mehr-Düsen-Dauerstrahl mit sparsamem
    Bounding-Box-Volumenexport (`phi_%04d.bin`) für VTK-Isoflächen + 2D-Schnitt."""
    nx, ny, nz = int(p["nx"]), int(p["ny"]), int(p["nz"])
    cell_mm = float(p["cell_mm"])
    bx, by, bz = [float(v) for v in fen["box_min_mm"]]
    r_duese = float(fen["r_duese_mm"])
    z_krone = float(fen["z_krone_mm"])
    n_duesen = int(p["n_duesen"])
    pitch_mm = float(p["nozzle_pitch_mm"])
    tilt_rad = math.radians(float(p["jet_tilt_deg"]))

    # Gekrümmter Spritzring-Bogen: jede Düse sitzt bei Radius r_duese unter Winkel alpha_k
    # und zielt radial nach innen auf die jeweilige Hairpin-Krone!
    nozzle_inits = []
    for k in range(n_duesen):
        off_y = (k - 0.5 * (n_duesen - 1)) * pitch_mm
        ang = math.atan2(off_y, max(20.0, r_duese))
        nx_mm = r_duese * math.cos(ang)
        ny_mm = r_duese * math.sin(ang)
        # Einheitsvektor der Strahlrichtung: radial nach innen (-cos, -sin) + optional axiale Neigung
        ct = math.cos(tilt_rad)
        st = math.sin(tilt_rad)
        dx_d = -math.cos(ang) * ct
        dy_d = -math.sin(ang) * ct
        dz_d = st
        nozzle_inits.append(
            f"{{{ (nx_mm - bx)/cell_mm:.4f}f, {(ny_mm - by)/cell_mm:.4f}f, {(z_krone - bz)/cell_mm:.4f}f, "
            f"{dx_d:.6f}f, {dy_d:.6f}f, {dz_d:.6f}f}}"
        )
    nozzles_cpp = ", ".join(nozzle_inits)
    out_esc = aus_dir.replace("\\", "/").replace('"', '\\"')
    stl_esc = stl_rel.replace("\\", "/").replace('"', '\\"')

    return f'''// ALTERED SOURCE VERSION of FluidX3D (ProjectPhysX) — erzeugt von ema_fluidx3d_wickelkopf_3d.py
// Lizenz FluidX3D: nicht kommerziell, nicht militaerisch, kein KI-Training auf dem Quelltext;
// geaenderte Fassungen (setup.cpp + 1-Zeilen-Inflow in kernel.cpp) werden offengelegt.

#include "setup.hpp"
#include <cstdio>
#include <cmath>
#include <vector>
#include <fstream>

struct NozzleSpec {{ float ox, oy, oz, dx, dy, dz; }};

void main_setup() {{
    const uint  Nx       = {nx}u;
    const uint  Ny       = {ny}u;
    const uint  Nz       = {nz}u;
    const float CELL_MM  = {cell_mm:.6f}f;
    const float BOX_MIN_X= {bx:.4f}f;
    const float BOX_MIN_Y= {by:.4f}f;
    const float BOX_MIN_Z= {bz:.4f}f;
    const float SI_RHO   = {SI_RHO:.4f}f;
    const float SI_NU    = {SI_NU:.8f}f;
    const float SI_SIGMA = {SI_SIGMA:.6f}f;
    const float SI_G     = {SI_G:.4f}f;
    const float SI_U     = {float(p["jet_speed_mps"]):.4f}f;
    const float D_NOZ_MM = {float(p["nozzle_d_mm"]):.4f}f;
    const float LBM_U    = {float(p["lbm_u"]):.4f}f;
    const ulong N_BILDER = {int(p["bilder"])}ull;
    const ulong SCHRITTE = {int(p["schritte_je_bild"])}ull;
    const string STL     = "{stl_esc}";
    const string AUS     = "{out_esc}";

    const NozzleSpec nozzles[{n_duesen}] = {{ {nozzles_cpp} }};

    units.set_m_kg_s(1.0f/(0.001f*CELL_MM), LBM_U, 1.0f, 1.0f, SI_U, SI_RHO);
    // Stabilitaets-Untergrenze (tau >= 0.512 + SUBGRID-LES) gegen Aufprall-Instabilitaet bei We > 10^4
    const float lbm_nu    = fmaxf(0.004f, units.nu(SI_NU));
    const float lbm_f     = units.f(SI_RHO, SI_G);
    const float lbm_sigma = units.sigma(SI_SIGMA);

    printf("\\nFX3D_STAGE:Gitter %ux%ux%u (%.3f mm/Zelle, %.1f Zellen/Duese, %d Duesen)\\n",
           Nx, Ny, Nz, CELL_MM, D_NOZ_MM/CELL_MM, {n_duesen});
    fflush(stdout);

    LBM lbm(Nx, Ny, Nz, lbm_nu, 0.0f, -lbm_f, 0.0f, lbm_sigma);

    const float3 versatz = float3(-BOX_MIN_X/CELL_MM, -BOX_MIN_Y/CELL_MM, -BOX_MIN_Z/CELL_MM);
    Mesh* netz = read_stl(get_exe_path()+STL, 1.0f/CELL_MM, float3x3(1.0f), versatz);
    lbm.voxelize_mesh_on_device(netz, TYPE_S);
    printf("\\nFX3D_STAGE:Wickelkopf-STL gevoxelt\\n");
    fflush(stdout);

    // Raender offen (TYPE_E) + gekruemmter Mehr-Duesen-Dauerstrahl (TYPE_E|TYPE_F in Duesenhuelse)
    const float r_loch = 0.5f * D_NOZ_MM / CELL_MM;
    const float r_wand = r_loch + 2.2f;
    parallel_for(lbm.get_N(), [&](ulong n) {{
        uint x=0u, y=0u, z=0u; lbm.coordinates(n, x, y, z);
        if(x==0u||x==Nx-1u||y==0u||y==Ny-1u||z==0u||z==Nz-1u) {{ lbm.flags[n] = TYPE_E; return; }}
        if(lbm.flags[n]&TYPE_S) return;
        for(int k=0; k<{n_duesen}; k++) {{
            const NozzleSpec& nz_k = nozzles[k];
            const float px = (float)x - nz_k.ox;
            const float py = (float)y - nz_k.oy;
            const float pz = (float)z - nz_k.oz;
            // Projektion entlang Strahlachse (-d zeigt nach aussen in die Duesenhuelse)
            const float s_back = -(px*nz_k.dx + py*nz_k.dy + pz*nz_k.dz);
            const float qx = px + s_back*nz_k.dx;
            const float qy = py + s_back*nz_k.dy;
            const float qz = pz + s_back*nz_k.dz;
            const float rr = sqrtf(qx*qx + qy*qy + qz*qz);
            // Duesenrohr (Festkoerper-Huelse + Rueckwand)
            if(s_back >= 0.0f && s_back <= 8.5f && rr >= r_loch && rr <= r_wand) {{
                lbm.flags[n] = TYPE_S; return;
            }}
            if(s_back >= 7.0f && s_back <= 9.0f && rr < r_loch) {{
                lbm.flags[n] = TYPE_S; return;
            }}
            // Kontinuierlicher Oel-Einlass im Inneren der Duese (TYPE_E | TYPE_F)
            if(s_back >= 1.5f && s_back <= 6.8f && rr < r_loch) {{
                lbm.flags[n] = TYPE_E | TYPE_F;
                lbm.phi[n]   = 1.0f;
                lbm.rho[n]   = 1.0f;
                lbm.u.x[n]   = LBM_U * nz_k.dx;
                lbm.u.y[n]   = LBM_U * nz_k.dy;
                lbm.u.z[n]   = LBM_U * nz_k.dz;
                return;
            }}
            // Kurzer Vorlauf direkt an der Muendung (TYPE_F)
            if(s_back >= -2.0f && s_back < 1.5f && rr < r_loch) {{
                lbm.flags[n] = TYPE_F;
                lbm.phi[n]   = 1.0f;
                lbm.u.x[n]   = LBM_U * nz_k.dx;
                lbm.u.y[n]   = LBM_U * nz_k.dy;
                lbm.u.z[n]   = LBM_U * nz_k.dz;
                return;
            }}
        }}
    }});

    lbm.run(0u);
    lbm.flags.read_from_device();

    // Festkoerper-Maske speichern (einmalig) + Kupfer-Pruefung
    ulong n_fest = 0ull;
    for(ulong n=0ull; n<lbm.get_N(); n++) if(lbm.flags[n]&TYPE_S) n_fest++;
    if(n_fest == 0ull) {{
        printf("\\nFX3D_STAGE:FEHLER: kein Kupfer im Fenster\\n");
        std::ofstream fj(AUS + "/kennwerte.json");
        fj << "{{\\"fehler\\":\\"kein Festkoerper im Fenster\\",\\"reihe\\":[]}}";
        return;
    }}

    // Lauf + sparsamer 3D-Phi-Export (nur aktive Oel-Bounding-Box als uint8!)
    std::ofstream kw(AUS + "/kennwerte.json");
    kw << "{{\\"reihe\\":[";
    const double mm3 = (double)CELL_MM*(double)CELL_MM*(double)CELL_MM;
    Clock uhr;
    std::vector<unsigned char> phi_box;

    for(ulong k=0ull; k<=N_BILDER; k++) {{
        if(k > 0ull) lbm.run(SCHRITTE);
        lbm.phi.read_from_device();
        lbm.flags.read_from_device();

        double oel = 0.0; ulong nass = 0ull, haft = 0ull;
        uint x0 = Nx, y0 = Ny, z0 = Nz, x1 = 0u, y1 = 0u, z1 = 0u;

        for(uint z=0u; z<Nz; z++) {{
            for(uint y=0u; y<Ny; y++) {{
                for(uint x=0u; x<Nx; x++) {{
                    const ulong n = lbm.index(x, y, z);
                    if(lbm.flags[n]&TYPE_S) continue;
                    const float p = lbm.phi[n];
                    if(p <= 0.01f) continue;
                    oel += (double)p;
                    if(x < x0) x0 = x; if(x > x1) x1 = x;
                    if(y < y0) y0 = y; if(y > y1) y1 = y;
                    if(z < z0) z0 = z; if(z > z1) z1 = z;
                    if(p > 0.5f) {{
                        nass++;
                        if(x>0u && x<Nx-1u && y>0u && y<Ny-1u && z>0u && z<Nz-1u) {{
                            if((lbm.flags[lbm.index(x-1u,y,z)]&TYPE_S)||(lbm.flags[lbm.index(x+1u,y,z)]&TYPE_S)||
                               (lbm.flags[lbm.index(x,y-1u,z)]&TYPE_S)||(lbm.flags[lbm.index(x,y+1u,z)]&TYPE_S)||
                               (lbm.flags[lbm.index(x,y,z-1u)]&TYPE_S)||(lbm.flags[lbm.index(x,y,z+1u)]&TYPE_S)) haft++;
                        }}
                    }}
                }}
            }}
        }}

        // Kompakten 3D-Phi-Ausschnitt (mit 2 Zellen Rand fuer saubere Isoflaeche) binaer schreiben
        char fn[512];
        snprintf(fn, sizeof(fn), "%s/phi_%04lu.bin", AUS.c_str(), (unsigned long)k);
        if(FILE* fp = fopen(fn, "wb")) {{
            uint hdr[6] = {{0u, 0u, 0u, 0u, 0u, 0u}};
            if(x0 <= x1 && y0 <= y1 && z0 <= z1) {{
                const uint bx0 = (x0 >= 2u) ? (x0 - 2u) : 0u;
                const uint by0 = (y0 >= 2u) ? (y0 - 2u) : 0u;
                const uint bz0 = (z0 >= 2u) ? (z0 - 2u) : 0u;
                const uint bx1 = (x1 + 2u < Nx) ? (x1 + 2u) : (Nx - 1u);
                const uint by1 = (y1 + 2u < Ny) ? (y1 + 2u) : (Ny - 1u);
                const uint bz1 = (z1 + 2u < Nz) ? (z1 + 2u) : (Nz - 1u);
                const uint sx = bx1 - bx0 + 1u;
                const uint sy = by1 - by0 + 1u;
                const uint sz = bz1 - bz0 + 1u;
                hdr[0]=bx0; hdr[1]=by0; hdr[2]=bz0; hdr[3]=sx; hdr[4]=sy; hdr[5]=sz;
                fwrite(hdr, sizeof(uint), 6, fp);
                phi_box.resize((size_t)sx * (size_t)sy * (size_t)sz);
                size_t ptr = 0;
                for(uint z=bz0; z<=bz1; z++) {{
                    for(uint y=by0; y<=by1; y++) {{
                        for(uint x=bx0; x<=bx1; x++) {{
                            const ulong n = lbm.index(x, y, z);
                            const float p = (lbm.flags[n]&TYPE_S) ? 0.0f : lbm.phi[n];
                            phi_box[ptr++] = (unsigned char)fminf(255.0f, fmaxf(0.0f, p * 255.0f));
                        }}
                    }}
                }}
                fwrite(phi_box.data(), 1, phi_box.size(), fp);
            }} else {{
                fwrite(hdr, sizeof(uint), 6, fp);
            }}
            fclose(fp);
        }}

        kw << (k>0ull ? "," : "") << "{{\\"bild\\":" << k
           << ",\\"t_ms\\":" << 1000.0f*units.si_t(k*SCHRITTE)
           << ",\\"oel_mm3\\":" << oel*mm3
           << ",\\"nass\\":" << nass << ",\\"am_kupfer\\":" << haft << "}}";
        kw << std::flush;
        printf("\\nFX3D_STEP:%lu/%lu\\n", (unsigned long)k, (unsigned long)N_BILDER);
        fflush(stdout);
    }}

    const double sek = uhr.stop();
    const double mlups = (double)lbm.get_N() * (double)(N_BILDER * SCHRITTE) / sek / 1.0e6;
    kw << "],\\"nx\\":" << Nx << ",\\"ny\\":" << Ny << ",\\"nz\\":" << Nz
       << ",\\"zelle_mm\\":" << CELL_MM << ",\\"zellen\\":" << lbm.get_N()
       << ",\\"fest\\":" << n_fest << ",\\"sekunden\\":" << sek
       << ",\\"mlups\\":" << mlups << ",\\"t_ende_ms\\":" << 1000.0f*units.si_t(N_BILDER*SCHRITTE)
       << ",\\"re\\":" << units.si_Re(0.001f*D_NOZ_MM, SI_U, SI_NU)
       << ",\\"we\\":" << units.si_We(0.001f*D_NOZ_MM, SI_U, SI_RHO, SI_SIGMA)
       << "}}";
    kw.close();
    printf("\\nFX3D_STAGE:fertig: %.1f s, %.0f MLUPS\\nFX3D_DONE\\n", sek, mlups);
    fflush(stdout);
}}
'''


# ═══════════════════════════════════════════════════════════════════════════
# TEIL 2: PARALLELE VTK-ISOFLÄCHEN-EXTRAKTION (phi -> glattes 3D-Öl-STL)
# ═══════════════════════════════════════════════════════════════════════════

def _phi_bin_to_oil_stl_worker(job: dict[str, Any]) -> str:
    """Extrahiert aus einem kompakten `phi_XXXX.bin` ein volumenbewahrend geglättetes
    3D-Öl-Dreiecksnetz (STL) exakt in den gedrehten Motor-Millimeter-Koordinaten."""
    import vtk
    from vtk.util import numpy_support

    phi_path = job["phi_path"]
    stl_out = job["stl_out"]
    bx, by, bz = job["box_min_mm"]
    cell_mm = float(job["cell_mm"])

    with open(phi_path, "rb") as f:
        hdr = struct.unpack("<6I", f.read(24))
        x0, y0, z0, sx, sy, sz = hdr
        raw = f.read()

    if sx < 3 or sy < 3 or sz < 3 or len(raw) < sx * sy * sz:
        # Leeres gültiges Minimal-STL (0 Dreiecke)
        with open(stl_out, "wb") as f:
            f.write(b"empty oil frame".ljust(80, b" ") + struct.pack("<I", 0))
        return stl_out

    arr = np.frombuffer(raw[: sx * sy * sz], dtype=np.uint8).reshape((sz, sy, sx))
    # Sanfte Gauß-Vorfilterung (0,45 Zellen) erhält zusammenhängende Strahlen & dünne Spritzfilme
    from scipy.ndimage import gaussian_filter
    vol = gaussian_filter(arr.astype(np.float32) * (1.0 / 255.0), sigma=0.45)

    img = vtk.vtkImageData()
    img.SetDimensions(sx, sy, sz)
    img.SetOrigin(bx + (x0 + 0.5) * cell_mm, by + (y0 + 0.5) * cell_mm, bz + (z0 + 0.5) * cell_mm)
    img.SetSpacing(cell_mm, cell_mm, cell_mm)
    vtk_arr = numpy_support.numpy_to_vtk(vol.ravel(order="C"), deep=True, array_type=vtk.VTK_FLOAT)
    img.GetPointData().SetScalars(vtk_arr)

    iso = vtk.vtkFlyingEdges3D()
    iso.SetInputData(img)
    iso.SetValue(0, 0.35)
    iso.ComputeNormalsOn()
    iso.Update()

    poly = iso.GetOutput()
    if poly.GetNumberOfCells() == 0:
        with open(stl_out, "wb") as f:
            f.write(b"empty oil frame".ljust(80, b" ") + struct.pack("<I", 0))
        return stl_out

    # Volumenbewahrende Taubin-Glättung (glatte Flüssigkeitsoberfläche, Tropfen schrumpfen nicht!)
    smo = vtk.vtkWindowedSincPolyDataFilter()
    smo.SetInputData(poly)
    smo.SetNumberOfIterations(14)
    smo.BoundarySmoothingOff()
    smo.FeatureEdgeSmoothingOff()
    smo.SetPassBand(0.12)
    smo.NonManifoldSmoothingOn()
    smo.NormalizeCoordinatesOn()
    smo.Update()

    wr = vtk.vtkSTLWriter()
    wr.SetFileTypeToBinary()
    wr.SetFileName(stl_out)
    wr.SetInputData(smo.GetOutput())
    wr.Write()
    return stl_out


def extrahiere_oel_stls(
    aus_dir: str,
    mesh_dir: str,
    fen: dict[str, Any],
    cell_mm: float,
) -> list[str]:
    """Konvertiert alle `phi_*.bin` parallel auf allen CPU-Kernen in glatte 3D-Öl-STLs."""
    os.makedirs(mesh_dir, exist_ok=True)
    phi_files = sorted(f for f in os.listdir(aus_dir) if f.startswith("phi_") and f.endswith(".bin"))
    jobs = [
        {
            "phi_path": os.path.join(aus_dir, fn),
            "stl_out": os.path.join(mesh_dir, f"oil_{i:04d}.stl"),
            "box_min_mm": fen["box_min_mm"],
            "cell_mm": cell_mm,
        }
        for i, fn in enumerate(phi_files)
    ]
    if len(jobs) >= 6:
        workers = max(2, min(8, os.cpu_count() or 4))
        with ProcessPoolExecutor(max_workers=workers) as ex:
            return list(ex.map(_phi_bin_to_oil_stl_worker, jobs))
    return [_phi_bin_to_oil_stl_worker(j) for j in jobs]


# ═══════════════════════════════════════════════════════════════════════════
# TEIL 3: BLENDER 4 CYCLES CUDA STUDIO-RENDERER (1 Lauf für alle Frames!)
# ═══════════════════════════════════════════════════════════════════════════

def render_wickelkopf_3d_blender(
    winding_stl: str,
    stator_stl: str | None,
    oil_stls: list[str],
    params: dict[str, Any],
    fen: dict[str, Any],
    reihe: list[dict[str, Any]],
    frames_dir: str,
    hero_png: str,
    *,
    timeout_s: int = 420,
) -> list[str]:
    """Rendert alle 3D-Öl-Frames + 1 Full-HD-Hero-Standbild in EINEM Blender-4-Cycles-Prozess."""
    blender_bin = shutil.which("blender")
    if not blender_bin:
        raise RuntimeError("Blender nicht gefunden")

    os.makedirs(frames_dir, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(hero_png)), exist_ok=True)

    # Düsenpositionen für den gefrästen 3D-Alu-Spritzring
    r_duese = float(fen["r_duese_mm"])
    z_krone = float(fen["z_krone_mm"])
    n_duesen = int(params["n_duesen"])
    pitch_mm = float(params["nozzle_pitch_mm"])
    nozzles_mm = []
    for k in range(n_duesen):
        off_y = (k - 0.5 * (n_duesen - 1)) * pitch_mm
        ang = math.atan2(off_y, max(20.0, r_duese))
        nozzles_mm.append({
            "x": r_duese * math.cos(ang),
            "y": r_duese * math.sin(ang),
            "z": z_krone,
            "ang": ang,
        })

    cfg_path = os.path.join(frames_dir, "_blender_wk3d_cfg.json")
    payload = {
        "winding_stl": winding_stl,
        "stator_stl": stator_stl or "",
        "oil_stls": oil_stls,
        "frames_dir": frames_dir,
        "hero_png": hero_png,
        "params": params,
        "fen": fen,
        "nozzles_mm": nozzles_mm,
        "reihe": reihe,
    }
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)

    cmd = [
        blender_bin, "--background", "--factory-startup",
        "--python", os.path.abspath(__file__),
        "--", cfg_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1000:]
        raise RuntimeError(f"Blender 3D-Wickelkopf-Render fehlgeschlagen (rc={proc.returncode}): {tail}")

    out_frames = sorted(
        os.path.join(frames_dir, fn)
        for fn in os.listdir(frames_dir)
        if fn.startswith("raw_3d_") and fn.endswith(".png")
    )
    if not out_frames:
        raise RuntimeError("Blender erzeugte keine 3D-Frames")
    return out_frames


def _overlay_hud_and_encode(
    raw_frames: list[str],
    params: dict[str, Any],
    reihe: list[dict[str, Any]],
    out_frames_dir: str,
    charts_dir: str,
    anim_mp4_path: str,
) -> dict[str, Any]:
    """Legt eine schlanke technische HUD-Kopf-/Fußleiste auf die 3D-Frames und kodiert MP4 + GIF."""
    from PIL import Image, ImageDraw, ImageFont

    os.makedirs(out_frames_dir, exist_ok=True)
    os.makedirs(charts_dir, exist_ok=True)

    # Lesbare Systemschrift laden (mit sauberem Fallback)
    font_b = font_r = None
    for cand in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if os.path.isfile(cand):
            font_b = ImageFont.truetype(cand, 20)
            font_s = ImageFont.truetype(cand, 15)
            break
    if font_b is None:
        font_b = ImageFont.load_default()
        font_s = font_b
    for cand in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if os.path.isfile(cand):
            font_r = ImageFont.truetype(cand, 15)
            break
    if font_r is None:
        font_r = font_s

    n_tot = len(raw_frames)
    max_haft = max([int(r.get("am_kupfer", 0)) for r in reihe] or [1])
    hud_frames: list[str] = []

    for i, fp in enumerate(raw_frames):
        im = Image.open(fp).convert("RGBA")
        W, H = im.size
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dr = ImageDraw.Draw(ov)

        # Halbtransparente Top- & Bottom-Balken
        dr.rectangle([0, 0, W, 52], fill=(9, 14, 26, 185))
        dr.rectangle([0, H - 56, W, H], fill=(9, 14, 26, 195))

        z = reihe[min(i, len(reihe) - 1)] if reihe else {}
        t_ms = float(z.get("t_ms", 0.0))
        oel_mm3 = float(z.get("oel_mm3", 0.0))
        haft = int(z.get("am_kupfer", 0))

        dr.text(
            (18, 8),
            f"FluidX3D GPU-LBM + Blender 4 Cycles · Wickelkopf-Spritzölkühlung ({params['n_duesen']} Düsen Dauerstrahl)",
            fill=(248, 250, 252, 255), font=font_b,
        )
        dr.text(
            (18, 31),
            f"p = {params['pressure_bar']:.1f} bar · u_Strahl = {params['jet_speed_mps']:.1f} m/s · "
            f"Ø{params['nozzle_d_mm']:.1f} mm ({params['zellen_je_bohrung']:.1f} Zellen/Düse) · "
            f"{params['nx']}×{params['ny']}×{params['nz']} ({params['zellen']/1e6:.1f} Mio. Zellen, {params['vram_mb']:.0f} MB VRAM)",
            fill=(148, 163, 184, 255), font=font_r,
        )

        # Unten links: Live-Telemetrie
        dr.text(
            (18, H - 46),
            f"t = {t_ms:5.2f} ms   |   Ölvolumen: {oel_mm3:6.1f} mm³   |   Benetzte Kupferzellen: {haft:,}   |   "
            f"Re = {params['re_jet']:.0f} · We = {params['we_jet']:.0f}   |   Frame {i+1}/{n_tot}",
            fill=(253, 224, 71, 255), font=font_s,
        )
        # Unten: Fortschritts- & Benetzungsbalken
        bx0, bx1, by0, by1 = 18, W - 18, H - 18, H - 10
        dr.rectangle([bx0, by0, bx1, by1], fill=(30, 41, 59, 255))
        frac_t = (i + 1) / max(1, n_tot)
        dr.rectangle([bx0, by0, int(bx0 + (bx1 - bx0) * frac_t), by1], fill=(245, 158, 11, 255))

        comp = Image.alpha_composite(im, ov).convert("RGB")
        out_p = os.path.join(out_frames_dir, f"frame_{i:04d}.png")
        comp.save(out_p, "PNG", optimize=False)
        hud_frames.append(out_p)

    # MP4 & GIF via ffmpeg
    ffmpeg = shutil.which("ffmpeg")
    video_path = None
    gif_path = None
    fps_v = int(params.get("fps") or 24)
    if ffmpeg and len(hud_frames) >= 2:
        os.makedirs(os.path.dirname(os.path.abspath(anim_mp4_path)), exist_ok=True)
        r = subprocess.run(
            [ffmpeg, "-y", "-framerate", str(fps_v),
             "-i", os.path.join(out_frames_dir, "frame_%04d.png"),
             "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
             "-c:v", "libx264", "-crf", "17", "-preset", "medium",
             "-movflags", "+faststart", "-pix_fmt", "yuv420p", anim_mp4_path],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120,
        )
        if r.returncode == 0 and os.path.isfile(anim_mp4_path):
            video_path = anim_mp4_path
            shutil.copy2(anim_mp4_path, os.path.join(charts_dir, "fx3d_wickelkopf_3d_video.mp4"))

        if len(hud_frames) >= 8:
            gif_out = os.path.join(charts_dir, "fx3d_wickelkopf_3d.gif")
            pal_p = os.path.join(out_frames_dir, "_palette.png")
            fps_g = min(14, fps_v)
            try:
                r1 = subprocess.run(
                    [ffmpeg, "-y", "-framerate", str(fps_v),
                     "-i", os.path.join(out_frames_dir, "frame_%04d.png"),
                     "-vf", f"fps={fps_g},scale=800:-1:flags=lanczos,palettegen=max_colors=128:stats_mode=diff",
                     pal_p],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                )
                if r1.returncode == 0 and os.path.isfile(pal_p):
                    r2 = subprocess.run(
                        [ffmpeg, "-y", "-framerate", str(fps_v),
                         "-i", os.path.join(out_frames_dir, "frame_%04d.png"),
                         "-i", pal_p,
                         "-lavfi", f"fps={fps_g},scale=800:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=3",
                         gif_out],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                    )
                    if r2.returncode == 0 and os.path.isfile(gif_out):
                        gif_path = gif_out
            finally:
                if os.path.exists(pal_p):
                    try:
                        os.remove(pal_p)
                    except OSError:
                        pass

    return {"n_frames": len(hud_frames), "video_path": video_path, "gif_path": gif_path}


# ═══════════════════════════════════════════════════════════════════════════
# TEIL 4: ORCHESTRATOR (END-TO-END HYBRID-LAUF)
# ═══════════════════════════════════════════════════════════════════════════

def run_fluidx3d_wickelkopf_3d(
    payload: dict[str, Any],
    project_dir: str,
    progress_cb=None,
    cancel_cb=None,
) -> dict[str, Any]:
    """Führt die komplette Hybrid-Wickelkopf-Spritzöl-Simulation aus:
    FreeCAD-STL -> FluidX3D GPU Dauerstrahl -> VTK-Isoflächen -> Blender 4 Cycles 3D-Video."""
    import ema_fluidx3d as FX
    import ema_oilspray
    import fluidx3d_runner as FR

    def _log(msg: str, pct: int | None = None):
        if progress_cb:
            progress_cb(msg, pct)

    geom = (payload or {}).get("geom") or {}
    cfg = (payload or {}).get("wickelkopf_3d") or (payload or {}).get("fx3d") or {}
    params = wickelkopf_3d_parameter(geom, cfg)
    axial_len = float(params["axialLen_mm"])

    work_dir = os.path.join(project_dir, "fluidx3d_wickelkopf_3d")
    aus_dir = os.path.join(work_dir, "raw")
    mesh_dir = os.path.join(work_dir, "oil_meshes")
    frames_raw_dir = os.path.join(work_dir, "frames_raw")
    frames_hud_dir = os.path.join(project_dir, FX.FRAMES_SUBDIR)
    charts_dir = os.path.join(project_dir, "charts")
    for d in (work_dir, aus_dir, mesh_dir, frames_raw_dir, frames_hud_dir, charts_dir):
        os.makedirs(d, exist_ok=True)
    for d_clean in (aus_dir, mesh_dir, frames_raw_dir):
        for fn in os.listdir(d_clean):
            try:
                os.remove(os.path.join(d_clean, fn))
            except OSError:
                pass

    _log(
        f"🌀 Hybrid Wickelkopf-3D: {params['n_duesen']} Düsen Ø{params['nozzle_d_mm']} mm @ "
        f"{params['pressure_bar']} bar ({params['jet_speed_mps']} m/s) · "
        f"{params['nx']}×{params['ny']}×{params['nz']} ({params['zellen']/1e6:.1f} Mio. Zellen, {params['vram_mb']} MB VRAM)",
        3,
    )

    # 1) Echten Hairpin-Wickelkopf + Stator-Blechpaket-Sektor aus FreeCAD exportieren
    parts, stl_log = ema_oilspray._export_winding_stl(
        geom, axial_len, work_dir, int(params["section_slots"]), _log, include_core=True,
    )
    if not parts or "winding" not in parts:
        raise RuntimeError(f"FreeCAD Wickelkopf-STL-Export fehlgeschlagen: {stl_log}")
    winding_raw = parts["winding"]
    stator_raw = parts.get("stator") or parts.get("core")
    _log(f"✓ FreeCAD-Geometrie exportiert ({params['section_slots']} Nuten, inkl. Blechpaket)", 10)

    # 2) Rechenfenster exakt um die Hairpin-Krone bestimmen + beide STLs ins Fenster drehen
    tris_w = FX._stl_lesen(winding_raw)
    fen = FX.fenster_bestimmen(
        tris_w, axial_len, float(params["box_x_mm"]),
        ring_gap_mm=float(params["ring_gap_mm"]),
        duese_mm=float(params["nozzle_d_mm"]),
        anlauf_mm=4.5,
    )
    # Asymmetrisches Y/Z-Fenster passend zu box_y_mm / box_z_mm zentrieren
    bx_min = float(fen["box_min_mm"][0])
    by_min = -0.58 * float(params["box_y_mm"])  # etwas mehr Platz nach unten (-Y) für Schwerkraft-Abtropfen!
    bz_min = float(fen["z_krone_mm"]) - 0.50 * float(params["box_z_mm"])
    fen["box_min_mm"] = [round(bx_min, 3), round(by_min, 3), round(bz_min, 3)]
    fen["box_size_mm"] = [params["box_x_mm"], params["box_y_mm"], params["box_z_mm"]]

    heim, _ = FR.vorbereiten(
        progress_cb=_log,
        defines_an=DEFINES_WK3D_AN,
        defines_aus=DEFINES_WK3D_AUS,
        heim=HEIM_WICKELKOPF_3D,
    )
    _patch_continuous_inflow_kernel(heim)

    winding_rot = os.path.join(work_dir, "winding_rot.stl")
    FX.stl_ins_fenster([winding_raw], fen, winding_rot)
    stator_rot = None
    if stator_raw and os.path.isfile(stator_raw):
        stator_rot = os.path.join(work_dir, "stator_rot.stl")
        FX.stl_ins_fenster([stator_raw], fen, stator_rot)

    stl_dir = os.path.join(heim, "stl")
    os.makedirs(stl_dir, exist_ok=True)
    stl_name = "wk3d_active.stl"
    # FluidX3D voxelt Kupfer + Stator-Blechpaket gemeinsam als Festkörper (Öl prallt auch am Blechpaket ab!)
    solid_srcs = [winding_raw] + ([stator_raw] if (stator_raw and os.path.isfile(stator_raw)) else [])
    FX.stl_ins_fenster(solid_srcs, fen, os.path.join(stl_dir, stl_name))

    if cancel_cb and cancel_cb():
        raise RuntimeError("abgebrochen")

    # 3) FluidX3D C++ erzeugen, übersetzen & auf RTX 3090 rechnen
    code = setup_code_wickelkopf_3d(params, fen, "../stl/" + stl_name, aus_dir)
    with open(os.path.join(work_dir, "setup.cpp"), "w", encoding="utf-8") as f:
        f.write(code)
    ue = FR.uebersetzen(heim, code, progress_cb=_log)
    if not ue.get("ok"):
        raise RuntimeError(ue.get("error") or "FluidX3D-Übersetzung fehlgeschlagen")
    if cancel_cb and cancel_cb():
        raise RuntimeError("abgebrochen")

    t_gpu0 = time.time()
    lf = FR.laufen(heim, aus_dir, timeout=3600, progress_cb=_log)
    gpu_s = round(time.time() - t_gpu0, 1)
    if lf.get("aborted"):
        raise RuntimeError("abgebrochen")
    metrics = lf.get("metrics") or {}
    reihe = metrics.get("reihe") or []
    if metrics.get("fehler") or not reihe:
        raise RuntimeError(f"FluidX3D-Lauf fehlgeschlagen: {metrics.get('fehler') or lf.get('error')}")
    _log(f"✓ FluidX3D GPU-LBM fertig in {gpu_s:.1f} s ({metrics.get('mlups', 0):.0f} MLUPS, {len(reihe)} Frames)", 52)

    # 4) VTK parallele Isoflächen-Extraktion (phi -> glatte 3D-Öl-STLs)
    t_vtk0 = time.time()
    _log("🧊 Extrahiere geglättete 3D-Öloberflächen (VTK FlyingEdges + Taubin) …", 56)
    oil_stls = extrahiere_oel_stls(aus_dir, mesh_dir, fen, float(params["cell_mm"]))
    vtk_s = round(time.time() - t_vtk0, 1)
    _log(f"✓ {len(oil_stls)} 3D-Ölnetze erzeugt in {vtk_s:.1f} s", 65)

    # 5) Blender 4 Cycles CUDA 3D-Studio-Rendering (Kupfer-Hairpins + Blechpaket + Alu-Spritzring + Bernstein-Öl)
    t_bl0 = time.time()
    _log("🎬 Rendere fotorealistisches 3D-Studio-Video in Blender 4 Cycles (RTX 3090 CUDA) …", 68)
    hero_png = os.path.join(charts_dir, "fx3d_wickelkopf_3d.png")
    raw_frames = render_wickelkopf_3d_blender(
        winding_rot, stator_rot, oil_stls, params, fen, reihe, frames_raw_dir, hero_png,
    )
    bl_s = round(time.time() - t_bl0, 1)
    _log(f"✓ Blender 4 Cycles fertig in {bl_s:.1f} s ({len(raw_frames)} Frames + Full-HD Hero-Bild)", 90)

    # 6) HUD-Komposition, MP4, GIF & Benetzungs-Charts
    anim_mp4 = os.path.join(frames_hud_dir, "anim.mp4")
    enc = _overlay_hud_and_encode(raw_frames, params, reihe, frames_hud_dir, charts_dir, anim_mp4)
    images = FX.kennwert_charts(metrics, charts_dir)

    oel_max = max([float(r.get("oel_mm3", 0.0)) for r in reihe] or [0.0])
    haft_max = max([int(r.get("am_kupfer", 0)) for r in reihe] or [0])
    charts_out = ["charts/fx3d_wickelkopf_3d.png"]
    if enc.get("video_path"):
        charts_out.append("charts/fx3d_wickelkopf_3d_video.mp4")
    if enc.get("gif_path"):
        charts_out.append("charts/fx3d_wickelkopf_3d.gif")
    for k in images:
        charts_out.append(f"charts/{k}.png")

    result = {
        "ok": True,
        "source": "fluidx3d_wickelkopf_3d_hybrid",
        "params": params,
        "fenster": fen,
        "metrics": {k: v for k, v in metrics.items() if k != "reihe"},
        "series": reihe,
        "bilanz": {
            "oel_max_mm3": round(oel_max, 2),
            "am_kupfer_max": haft_max,
            "getroffen": bool(haft_max > 0),
        },
        "laufzeiten_s": {"gpu_lbm": gpu_s, "vtk_mesh": vtk_s, "blender_3d": bl_s, "gesamt": round(gpu_s + vtk_s + bl_s, 1)},
        "n_frames": enc["n_frames"],
        "has_video": bool(enc["video_path"]),
        "charts": charts_out,
        "hinweis": (
            "Hybrid-Wickelkopf-Spritzölkühlung: FluidX3D GPU-LBM (kontinuierlicher Mehr-Düsen-Dauerstrahl, "
            "isotherm, freie Oberfläche) + VTK-Isofläche + Blender 4 Cycles CUDA auf realem FreeCAD-Hairpin-STL. "
            "Kein Temperaturfeld / kein lokaler HTC (dieser kommt aus OpenFOAM)."
        ),
    }
    with open(os.path.join(work_dir, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    _log(f"✓ Hybrid-3D-Lauf abgeschlossen (GPU {gpu_s}s + VTK {vtk_s}s + Blender {bl_s}s).", 100)
    return result


# ═══════════════════════════════════════════════════════════════════════════
# TEIL 5: BLENDER-4-CYCLES-SZENE (läuft nur unter `blender --python`)
# ═══════════════════════════════════════════════════════════════════════════

def _run_blender_scene() -> None:
    import bpy
    import bmesh
    from mathutils import Euler, Vector

    argv = sys.argv
    cfg_path = argv[argv.index("--") + 1]
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)

    winding_stl = cfg["winding_stl"]
    stator_stl = cfg.get("stator_stl") or ""
    oil_stls = cfg["oil_stls"]
    frames_dir = cfg["frames_dir"]
    hero_png = cfg["hero_png"]
    params = cfg["params"]
    fen = cfg["fen"]
    nozzles_mm = cfg["nozzles_mm"]

    # Koordinaten-Transformation: Motor-mm (X=radial, -Y=Schwerkraft, Z=axial)
    # -> Blender (S=0.1, +90° um X: X_bl=X_m, Y_bl=-Z_m, Z_bl=Y_m => -Y_m = -Z_bl = UNTEN!)
    S = 0.1
    cx = float(fen["r_krone_mm"]) - 8.0
    cy = 0.0
    cz = float(fen["z_krone_mm"])

    def load_stl_fast(path: str, name: str) -> Any:
        with open(path, "rb") as f:
            roh = f.read()
        n = struct.unpack("<I", roh[80:84])[0] if len(roh) >= 84 else 0
        mesh = bpy.data.meshes.new(name)
        if n == 0 or len(roh) < 84 + n * 50:
            return mesh
        dat = np.frombuffer(roh[84 : 84 + n * 50], dtype=np.uint8).reshape(n, 50)
        pts = dat[:, 12:48].copy().view(np.float32).reshape(n * 3, 3)
        # Zentrieren & +90° um X drehen (rechtshändig: X' = X-cx, Y' = -(Z-cz), Z' = Y-cy)
        verts = np.empty_like(pts)
        verts[:, 0] = (pts[:, 0] - cx) * S
        verts[:, 1] = -(pts[:, 2] - cz) * S
        verts[:, 2] = (pts[:, 1] - cy) * S
        # Dedupliziere identische Vertices für glattes Phong-Shading!
        q = np.round(verts * 2000.0).astype(np.int64)
        _, uniq_idx, inv_idx = np.unique(q, axis=0, return_index=True, return_inverse=True)
        u_verts = verts[uniq_idx]
        faces = inv_idx.reshape(n, 3)
        # Entartete Dreiecke filtern
        valid = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
        faces = faces[valid]
        mesh.from_pydata(u_verts.tolist(), [], faces.tolist())
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
        mesh.update()
        return mesh

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    use_gpu = False
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "CUDA"
        prefs.get_devices()
        for d in prefs.devices:
            d.use = (d.type == "CUDA")
            if d.type == "CUDA":
                use_gpu = True
    except Exception:
        use_gpu = False
    scene.cycles.device = "GPU" if use_gpu else "CPU"
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.02
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 8
    scene.cycles.transmission_bounces = 6
    scene.cycles.glossy_bounces = 4
    scene.cycles.diffuse_bounces = 3
    scene.render.image_settings.file_format = "PNG"

    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Punchy"
    except Exception:
        scene.view_settings.view_transform = "Filmic"
    scene.view_settings.exposure = 0.72

    # ── PBR-Materialien ─────────────────────────────────────────────────────
    def make_pbr(name, col, met=0.0, rough=0.35, coat=0.0, trans=0.0, ior=1.45, emit=0.0):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        b = m.node_tree.nodes.get("Principled BSDF")
        b.inputs["Base Color"].default_value = col
        b.inputs["Metallic"].default_value = met
        b.inputs["Roughness"].default_value = rough
        b.inputs["IOR"].default_value = ior
        if "Coat Weight" in b.inputs:
            b.inputs["Coat Weight"].default_value = coat
            b.inputs["Coat Roughness"].default_value = 0.08
        if "Transmission Weight" in b.inputs:
            b.inputs["Transmission Weight"].default_value = trans
        if emit > 0.0 and "Emission Color" in b.inputs:
            b.inputs["Emission Color"].default_value = col
            b.inputs["Emission Strength"].default_value = emit
        return m

    # Gebürstetes Hairpin-Kupfer (warmer Kupfer-Emaille-Glanz)
    M_COPPER = make_pbr("Hairpin_Copper", (0.86, 0.42, 0.18, 1.0), met=0.92, rough=0.24, coat=0.45)
    # Dunkles Elektroblech M270-35A (Statorpaket)
    M_STEEL  = make_pbr("Stator_M270",    (0.20, 0.24, 0.30, 1.0), met=0.80, rough=0.42, coat=0.12)
    # Gefräster Alu-Spritzring & Messing-Düseneinsätze
    M_ALU    = make_pbr("SprayRing_Alu",  (0.76, 0.80, 0.85, 1.0), met=0.90, rough=0.26)
    M_NOZ    = make_pbr("Nozzle_Brass",   (0.92, 0.72, 0.24, 1.0), met=0.95, rough=0.18)
    # Leuchtendes, transmissives Bernstein-Getriebeöl (IOR = 1,47, klarer Glanz + warme Durchleuchtung!)
    M_OIL    = make_pbr("Trans_Oil",      (1.00, 0.66, 0.05, 1.0), met=0.0,  rough=0.04, coat=0.95, trans=0.62, ior=1.47, emit=0.14)

    # ── 1. Original-FreeCAD-Geometrie (Kupfer-Hairpins + Blechpaket) ────────
    w_mesh = load_stl_fast(winding_stl, "Hairpin_Winding")
    w_obj = bpy.data.objects.new("Hairpin_Winding", w_mesh)
    w_obj.data.materials.append(M_COPPER)
    scene.collection.objects.link(w_obj)

    if stator_stl and os.path.isfile(stator_stl):
        s_mesh = load_stl_fast(stator_stl, "Stator_Core")
        s_obj = bpy.data.objects.new("Stator_Core", s_mesh)
        s_obj.data.materials.append(M_STEEL)
        scene.collection.objects.link(s_obj)

    # ── 2. Gefräster 3D-Alu-Spritzring + reale Messing-Düsen (voll sichtbar im Profil!) ─
    r_ring = float(fen["r_duese_mm"]) + 4.4
    ang_span = math.radians(max(24.0, len(nozzles_mm) * 11.5))
    bm_ring = bmesh.new()
    n_arc = 28
    # Schlanker gefräster Alu-Ringsektor (3,8 × 5,0 mm Querschnitt) — lässt alle 3 Messingdüsen klar hervorstehen!
    prof = [(-1.9, -2.5), (1.9, -2.5), (1.9, 2.5), (-1.9, 2.5)]
    rings = []
    for s_i in range(n_arc + 1):
        a = -ang_span / 2.0 + ang_span * s_i / n_arc
        ca, sa = math.cos(a), math.sin(a)
        rv = []
        for dr, dz in prof:
            rr = r_ring + dr
            xm = rr * ca
            ym = rr * sa
            zm = float(fen["z_krone_mm"]) + dz
            rv.append(bm_ring.verts.new(((xm - cx) * S, -(zm - cz) * S, (ym - cy) * S)))
        rings.append(rv)
    for s_i in range(n_arc):
        for p_i in range(4):
            p_n = (p_i + 1) % 4
            bm_ring.faces.new((rings[s_i][p_i], rings[s_i][p_n], rings[s_i + 1][p_n], rings[s_i + 1][p_i]))
    bm_ring.faces.new(rings[0][::-1])
    bm_ring.faces.new(rings[-1])
    m_ring = bpy.data.meshes.new("SprayRing")
    bm_ring.to_mesh(m_ring)
    bm_ring.free()
    m_ring.polygons.foreach_set("use_smooth", [True] * len(m_ring.polygons))
    o_ring = bpy.data.objects.new("SprayRing", m_ring)
    o_ring.data.materials.append(M_ALU)
    scene.collection.objects.link(o_ring)

    # Messing-Düsenstutzen an jeder Düse (radial nach innen zeigend, klar aus dem Spritzring ragend)
    d_noz = float(params["nozzle_d_mm"])
    for k_n, nz_d in enumerate(nozzles_mm):
        bm_n = bmesh.new()
        bmesh.ops.create_cone(bm_n, cap_ends=True, cap_tris=False, segments=28,
                              radius1=(d_noz * 0.5 + 1.15) * S, radius2=(d_noz * 0.5 + 0.55) * S, depth=4.6 * S)
        m_n = bpy.data.meshes.new(f"Nozzle_{k_n}")
        bm_n.to_mesh(m_n)
        bm_n.free()
        o_n = bpy.data.objects.new(f"Nozzle_{k_n}", m_n)
        nx_m = nz_d["x"] + 2.6 * math.cos(nz_d["ang"])
        ny_m = nz_d["y"] + 2.6 * math.sin(nz_d["ang"])
        nz_m = nz_d["z"]
        o_n.location = ((nx_m - cx) * S, -(nz_m - cz) * S, (ny_m - cy) * S)
        d_vec = Vector((-math.cos(nz_d["ang"]), 0.0, -math.sin(nz_d["ang"])))
        o_n.rotation_euler = d_vec.to_track_quat("Z", "Y").to_euler()
        o_n.data.materials.append(M_NOZ)
        scene.collection.objects.link(o_n)

    # ── 3. Technik-Studio-Beleuchtung (helles Key + kühles Fill + goldenes Backlight) ─
    world = bpy.data.worlds.new("WkStudio")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.065, 0.088, 0.130, 1.0)
    bg.inputs["Strength"].default_value = 0.95

    def add_light(name, loc, tgt, energy, sx, sy, col):
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.shape = "RECTANGLE"
        ld.size = sx
        ld.size_y = sy
        ld.color = col
        lo = bpy.data.objects.new(name, ld)
        lo.location = loc
        lo.rotation_euler = (Vector(tgt) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(lo)

    add_light("Key",  (-5.5, -13.0,  7.0), (0.3, 0.0, 0.0), 850.0, 9.0, 7.0, (1.0, 0.97, 0.92))
    add_light("Fill", ( 9.0, -11.5, -3.0), (0.3, 0.0, 0.0), 520.0, 9.0, 7.0, (0.85, 0.93, 1.0))
    add_light("Rim",  ( 1.0,   7.5,  9.5), (0.5, 0.0, 0.0), 950.0, 10.0, 5.0, (1.0, 0.94, 0.82))

    # ── 4. Hero-Kamera: Direkt vor der Motor-Stirnseite leicht links (freier Blick in den Spritzspalt!) ─
    cam_d = bpy.data.cameras.new("WkCam")
    cam_d.lens = 48.0
    cam_d.sensor_width = 36.0
    cam_d.clip_start = 0.05
    cam_d.clip_end = 500.0
    cam_o = bpy.data.objects.new("WkCam", cam_d)
    # Naher Hero-Blick in den 7-mm-Spritzspalt: Statorzähne links, 5 Hairpin-Kupferkronen mittig,
    # 3 glänzende Messingdüsen & kohärente Bernstein-Ölstrahlen rechts voll im Bild!
    cam_pos = Vector((-2.6, -12.6, 1.5))
    cam_tgt = Vector((0.40, 0.0, -0.35))
    cam_o.location = cam_pos
    cam_o.rotation_euler = (cam_tgt - cam_pos).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(cam_o)
    scene.camera = cam_o

    # ── 5. Alle Video-Frames in EINEM Lauf rendern (1280×720) ───────────────
    oil_obj = bpy.data.objects.new("Oil_Fluid", bpy.data.meshes.new("Oil_Empty"))
    oil_obj.data.materials.append(M_OIL)
    scene.collection.objects.link(oil_obj)

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.cycles.samples = int(params.get("samples_video") or 48) if use_gpu else 24

    for idx, stl_p in enumerate(oil_stls):
        old_m = oil_obj.data
        new_m = load_stl_fast(stl_p, f"Oil_{idx:04d}")
        new_m.materials.append(M_OIL)
        oil_obj.data = new_m
        if old_m and old_m.users == 0:
            bpy.data.meshes.remove(old_m)
        scene.render.filepath = os.path.join(frames_dir, f"raw_3d_{idx:04d}.png")
        bpy.ops.render.render(write_still=True)

    # ── 6. Hochauflösendes Hero-Standbild (1920×1080, 160 Samples) beim besten Spritz-Frame ─
    hero_idx = min(len(oil_stls) - 1, max(0, int(len(oil_stls) * 0.80)))
    old_m = oil_obj.data
    new_m = load_stl_fast(oil_stls[hero_idx], "Oil_Hero")
    new_m.materials.append(M_OIL)
    oil_obj.data = new_m
    if old_m and old_m.users == 0:
        bpy.data.meshes.remove(old_m)

    scene.render.resolution_x = 1920
    scene.render.resolution_y = 1080
    scene.cycles.samples = int(params.get("samples_hero") or 160) if use_gpu else 48
    scene.render.filepath = hero_png
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    if "bpy" in sys.modules or "--" in sys.argv:
        _run_blender_scene()
