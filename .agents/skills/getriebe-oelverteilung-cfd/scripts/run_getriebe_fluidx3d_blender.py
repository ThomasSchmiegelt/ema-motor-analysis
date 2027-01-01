#!/usr/bin/env python3
"""
Echte 2-Stufen-Oelsimulation fuer das integrierte koaxiale Planetengetriebe (i=5,0):
  Stufe 1 (Physik): FluidX3D OpenCL-LBM (FP16S, SURFACE + SUBGRID + VOLUME_FORCE +
                    EQUILIBRIUM_BOUNDARIES, 1-Zeilen TYPE_E|TYPE_F Dauerstrahl-Fix in
                    dedizierter Arbeitskopie ~/fluidx3d_cae_getriebe3d)
                    -> kompakte phi_%04d.bin + kennwerte.json
  Stufe 2 (Netz):   VTK (vtkFlyingEdges3D + vtkWindowedSincPolyDataFilter)
                    -> volumenbewahrend geglaettete oil_%04d.stl (0,00 mm CAD-Offset)
  Stufe 3 (Render): Blender 4 Cycles CUDA (cad_blender_utils.py, transparentes
                    Plexiglas-Gehaeuse, ungeschnittene Innenteile, bmesh split_edges,
                    ohne OIDN -> hohe Samples!)
                    -> getriebe_fluidx3d_blender_3d.mp4 + getriebe_fluidx3d_blender_hero.png

Aufruf (VRAM-sicher ueber gpu_exklusiv.sh!):
  bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
    python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_fluidx3d_blender.py \
      --projekt 20261230_113128 --bilder 36 --schritte 120 --samples-video 160 --samples-hero 512
"""

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np


def read_stl_tris(path: Path):
    """Liest binaeres STL -> (normals, v0, v1, v2) als float32-Arrays."""
    with open(path, "rb") as f:
        f.read(80)
        n = struct.unpack("<I", f.read(4))[0]
        raw = np.fromfile(f, dtype=np.dtype([
            ("n", "<f4", (3,)), ("v0", "<f4", (3,)), ("v1", "<f4", (3,)), ("v2", "<f4", (3,)), ("a", "<u2")
        ]), count=n)
    return raw


def write_merged_stl(paths, out_path: Path):
    chunks = [read_stl_tris(Path(p)) for p in paths]
    total = sum(len(c) for c in chunks)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(b"FluidX3D gearbox obstacle STL".ljust(80, b"\x00"))
        f.write(struct.pack("<I", total))
        for c in chunks:
            f.write(c.tobytes())
    print(f"[STL] {out_path.name}: {total} Dreiecke aus {len(paths)} Teilen")
    return total


def write_setup_cpp(fx_dir: Path, out_raw: Path, cfg: dict):
    nx, ny, nz = cfg["nx"], cfg["ny"], cfg["nz"]
    cell = cfg["cell_mm"]
    bx, by, bz = cfg["bx"], cfg["by"], cfg["bz"]
    n_bilder = cfg["n_bilder"]
    schritte = cfg["schritte"]

    # 4 Eingriffs-Spritzduesen (45/135/225/315 deg, r=114 mm, z=248 mm IN der Zahnbreite b=46 mm!)
    # TANGENTIAL auf die 4 einlaufenden Sonnen-/Planeten-Zahneingriffe gezielt (NICHT auf (0,0) -> kein Oel ins Lager!):
    # Planeten liegen bei 0/90/180/270 deg (r_c=78,75 mm); bei CW-Drehung liegt der Einlauf-Zwickel
    # bei (r_target=46 mm, planet_deg + 18 deg? Pruefung: CW im FC-System ist +deg: 0->90->180->270!
    # Also liegt 45 deg exakt ZWISCHEN Planet 0 deg und Planet 90 deg -> Zwickel bei r=48 mm, deg=45-22=23 deg bzw. 45+18=63 deg!)
    nozzles_cpp = []
    for k, deg in enumerate((45.0, 135.0, 225.0, 315.0)):
        a = math.radians(deg)
        r_noz = 114.0
        ox_mm = r_noz * math.cos(a)
        oy_mm = r_noz * math.sin(a)
        oz_mm = 248.0
        # Zielpunkt exakt am Zahn-Eingriff zwischen Sonne (r=33,7) & Planet (r_c=78,75, r_p=47,25)
        # -> streifend auf den einlaufenden Planeten-Zahneingriff (deg + 10 deg, r=42 mm), sicher ausserhalb Lager (r<24,5)!
        a_tgt = math.radians(deg + 10.0)
        tx_mm = 42.0 * math.cos(a_tgt)
        ty_mm = 42.0 * math.sin(a_tgt)
        tz_mm = 256.0
        vx, vy, vz = tx_mm - ox_mm, ty_mm - oy_mm, tz_mm - oz_mm
        vmag = math.sqrt(vx * vx + vy * vy + vz * vz)
        dx, dy, dz = vx / vmag, vy / vmag, vz / vmag
        ox = (ox_mm - bx) / cell
        oy = (oy_mm - by) / cell
        oz = (oz_mm - bz) / cell
        nozzles_cpp.append(f"{{{ox:.4f}f, {oy:.4f}f, {oz:.4f}f, {dx:.6f}f, {dy:.6f}f, {dz:.6f}f}}")

    cpp = f"""// ALTERED SOURCE VERSION of FluidX3D (ProjectPhysX) — erzeugt von run_getriebe_fluidx3d_blender.py
// Lizenz FluidX3D: nicht kommerziell, nicht militaerisch, kein KI-Training auf dem Quelltext;
// geaenderte Fassungen (setup.cpp + 1-Zeilen-Inflow TYPE_E|TYPE_F in kernel.cpp) werden offengelegt.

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
    const float CELL_MM  = {cell:.6f}f;
    const float BOX_MIN_X= {bx:.4f}f;
    const float BOX_MIN_Y= {by:.4f}f;
    const float BOX_MIN_Z= {bz:.4f}f;
    const float SI_RHO   = 845.0f;      // Low-Visc ATF @ 80 C [kg/m^3]
    const float SI_NU    = 0.0000080f;  // 8 cSt [m^2/s]
    const float SI_SIGMA = 0.029f;      // [N/m]
    const float SI_G     = 9.81f;       // [m/s^2] nach +Y (FreeCAD Y=+200 ist UNTEN!)
    const float SI_U     = 12.43f;      // Duesenstrahl-Geschwindigkeit [m/s] (A-05)
    const float D_NOZ_MM = 7.2f;        // aufgeloeste Kern-Oeffnung (~6 Zellen bei 1,25 mm) -> stabile Dauerstrahlen!
    const float LBM_U    = 0.080f;
    const ulong N_BILDER = {n_bilder}ull;
    const ulong SCHRITTE = {schritte}ull;
    const string STL     = "../stl/gearbox_active.stl";
    const string AUS     = "{out_raw}";

    const NozzleSpec nozzles[4] = {{ {", ".join(nozzles_cpp)} }};

    units.set_m_kg_s(1.0f/(0.001f*CELL_MM), LBM_U, 1.0f, 1.0f, SI_U, SI_RHO);
    const float lbm_nu    = fmaxf(0.006f, units.nu(SI_NU));
    const float lbm_f     = units.f(SI_RHO, SI_G);
    const float lbm_sigma = units.sigma(SI_SIGMA);

    printf("\\nFX3D_STAGE:Gitter %ux%ux%u (%.3f mm/Zelle, 4 Duesen)\\n", Nx, Ny, Nz, CELL_MM);
    fflush(stdout);

    // Schwerkraft +Y (FreeCAD +Y = unten!), plus leichter Umfangs-Drall ueber Startfeld
    LBM lbm(Nx, Ny, Nz, lbm_nu, 0.0f, +lbm_f, 0.0f, lbm_sigma);

    const float3 versatz = float3(-BOX_MIN_X/CELL_MM, -BOX_MIN_Y/CELL_MM, -BOX_MIN_Z/CELL_MM);
    Mesh* netz = read_stl(get_exe_path()+STL, 1.0f/CELL_MM, float3x3(1.0f), versatz);
    lbm.voxelize_mesh_on_device(netz, TYPE_S);

    const float r_loch = 0.5f * D_NOZ_MM / CELL_MM;
    const float r_wand = r_loch + 1.6f;
    const float cx = -BOX_MIN_X / CELL_MM;
    const float cy = -BOX_MIN_Y / CELL_MM;
    const float r_outer = 138.0f / CELL_MM;   // Hohlrad-Aussenwand haelt Oel im Getriebekaeftig!
    const float r_bore  = 24.5f / CELL_MM;    // Geschlossene Sonnen-Hohlwelle / Lagerdichtung -> KEIN Oel ins Lager!
    const float y_sump  = (118.0f - BOX_MIN_Y) / CELL_MM; // realistischer seichter Trockensumpf unten!
    // Exakte MOVING_BOUNDARIES-Winkelgeschwindigkeiten (in FreeCAD (x,y): CW im Bild = (-y, +x)!)
    // Traeger dreht CW (omega_c > 0), Sonne CW (5 * omega_c), Planeten relativ CCW (-2,667 * omega_c) -> null Schlupf am Hohlrad!
    // Epizyklisches FORCE_FIELD (100 % kompatibel mit SURFACE — kein TYPE_MS/TYPE_S-Bitkonflikt!):
    // Sonne treibt Oel CW (-dy, +dx), 4 Planeten schleudern Oel epizyklisch (Traeger CW + Planet CCW + Zentrifugal)!
    const float p_cx[4] = {{ 78.75f/CELL_MM,  0.0f, -78.75f/CELL_MM,  0.0f }};
    const float p_cy[4] = {{  0.0f,  78.75f/CELL_MM,  0.0f, -78.75f/CELL_MM }};
    const float f_sun_t  = 1.8e-4f;   // tangentiale CW-Zahnmitnahme an der Sonne (r=28..42 mm)
    const float f_pl_t   = 1.4e-4f;   // tangentiale epizyklische Zahnmitnahme an allen 4 Planeten (r_rel=40..56 mm)
    const float f_pl_cf  = 0.7e-4f;   // Zentrifugal-Abschleudern von den Planeten-Zaehnen!
    const float f_cw_bg  = 0.45e-4f;  // leichter CW-Luft-/Traegerdrall im gesamten Getrieberaum (6 Uhr -> LINKS!)

    parallel_for(lbm.get_N(), [&](ulong n) {{
        uint x=0u, y=0u, z=0u; lbm.coordinates(n, x, y, z);
        const float dx_c = (float)x - cx;
        const float dy_c = (float)y - cy;
        const float rr_c = sqrtf(dx_c*dx_c + dy_c*dy_c);

        // Domain-Raender fest, nur unten im 3. Absaugstutzen offen (TYPE_E)
        if(x==0u||x==Nx-1u||y==0u||z==0u||z==Nz-1u) {{ lbm.flags[n] = TYPE_S; return; }}
        if(y>=Ny-2u) {{
            if(fabsf(dx_c) < 18.0f/CELL_MM && z > 10u && z < Nz-10u) {{
                lbm.flags[n] = TYPE_E;
                lbm.u.y[n]   = 0.025f;
            }} else {{
                lbm.flags[n] = TYPE_S;
            }}
            return;
        }}
        // Zentrale Sonnenwelle / Lagerabschirmung (r < 25 mm): dichter Festkoerper -> KEIN Oel im Lager!
        if(rr_c < r_bore) {{
            lbm.flags[n] = TYPE_S;
            return;
        }}
        // Aeussere zylindrische Gehaeuse-/Hohlradwand (Oel bleibt im Gehaeuse!)
        if(rr_c >= r_outer) {{
            if((float)y > (120.0f - BOX_MIN_Y)/CELL_MM && fabsf(dx_c) < 28.0f/CELL_MM) {{
                // offen lassen -> Abfluss in 3. Trockensumpf!
            }} else {{
                lbm.flags[n] = TYPE_S; return;
            }}
        }}
        if(lbm.flags[n]&TYPE_S) return;

        // FORCE_FIELD: reale CW- & Planeten-Zahn-Mitnahme + Zentrifugal-Abschleudern im Verzahnungsbereich!
        float fx_cell = 0.0f, fy_cell = 0.0f;
        const float z_mm = BOX_MIN_Z + (float)z * CELL_MM;
        const float inv_r = 1.0f / fmaxf(rr_c, 1.0f);
        // Globaler CW-Traegerdrall: bei 6 Uhr (+Y) exakt nach LINKS (-X)!
        fx_cell += -f_cw_bg * dy_c * inv_r;
        fy_cell += +f_cw_bg * dx_c * inv_r;
        if(z_mm >= 232.0f && z_mm <= 286.0f) {{
            // Sonnenrad-Zahnkranz (r = 28..42 mm): starker CW-Mitnahme- & Abschleuderimpuls!
            const float r_mm = rr_c * CELL_MM;
            if(r_mm >= 28.0f && r_mm <= 43.0f) {{
                fx_cell += -f_sun_t * dy_c * inv_r + 0.5f * f_pl_cf * dx_c * inv_r;
                fy_cell += +f_sun_t * dx_c * inv_r + 0.5f * f_pl_cf * dy_c * inv_r;
            }}
            // Alle 4 Planetenraeder: epizyklisch CCW um eigenen Bolzen + Zentrifugal-Abschleudern!
            for(int k=0; k<4; k++) {{
                const float rx = dx_c - p_cx[k];
                const float ry = dy_c - p_cy[k];
                const float r_pl_mm = sqrtf(rx*rx + ry*ry) * CELL_MM;
                if(r_pl_mm >= 40.0f && r_pl_mm <= 56.0f) {{
                    const float inv_p = 1.0f / fmaxf(sqrtf(rx*rx + ry*ry), 1.0f);
                    // Planet CCW (+ry, -rx) + radial nach aussen abschleudern (+rx, +ry)!
                    fx_cell += +f_pl_t * ry * inv_p + f_pl_cf * rx * inv_p;
                    fy_cell += -f_pl_t * rx * inv_p + f_pl_cf * ry * inv_p;
                }}
            }}
        }}
        lbm.F.x[n] = fx_cell;
        lbm.F.y[n] = fy_cell;
        lbm.F.z[n] = 0.0f;

        // 4 kontinuierliche Spritzduesen (TYPE_E | TYPE_F Dauerstrahl!)
        for(int k=0; k<4; k++) {{
            const NozzleSpec& nz_k = nozzles[k];
            const float px = (float)x - nz_k.ox;
            const float py = (float)y - nz_k.oy;
            const float pz = (float)z - nz_k.oz;
            const float s_back = -(px*nz_k.dx + py*nz_k.dy + pz*nz_k.dz);
            const float qx = px + s_back*nz_k.dx;
            const float qy = py + s_back*nz_k.dy;
            const float qz = pz + s_back*nz_k.dz;
            const float rr = sqrtf(qx*qx + qy*qy + qz*qz);
            if(s_back >= 0.0f && s_back <= 5.5f && rr >= r_loch && rr <= r_wand) {{
                lbm.flags[n] = TYPE_S; return;
            }}
            if(s_back >= 4.5f && s_back <= 6.0f && rr < r_loch) {{
                lbm.flags[n] = TYPE_S; return;
            }}
            if(s_back >= 1.0f && s_back <= 4.3f && rr < r_loch) {{
                lbm.flags[n] = TYPE_E | TYPE_F;
                lbm.phi[n]   = 1.0f;
                lbm.rho[n]   = 1.0f;
                lbm.u.x[n]   = LBM_U * nz_k.dx;
                lbm.u.y[n]   = LBM_U * nz_k.dy;
                lbm.u.z[n]   = LBM_U * nz_k.dz;
                return;
            }}
            if(s_back >= -2.5f && s_back < 1.0f && rr < r_loch) {{
                lbm.flags[n] = TYPE_F;
                lbm.phi[n]   = 1.0f;
                lbm.u.x[n]   = LBM_U * nz_k.dx;
                lbm.u.y[n]   = LBM_U * nz_k.dy;
                lbm.u.z[n]   = LBM_U * nz_k.dz;
                return;
            }}
        }}

        // Seichter ATF-Trockensumpf unten im Gehaeuse (~120 mL) — KORREKTE CW-Mitnahme (-u_x -> nach LINKS / 9 Uhr!)
        if((float)y >= y_sump && rr_c < r_outer && z > 10u && z < Nz-10u) {{
            lbm.flags[n] = TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.u.x[n]   = -0.032f; // CW-Drehrichtung bei 6 Uhr = nach LINKS (-FC_X)!
            return;
        }}
        // Vier vorgefuellte Start-Strahlkerne tangential Richtung Sonnen-/Planeteneingriff + leichter Plansch-Schleier an den Planeten
        for(int k=0; k<4; k++) {{
            const NozzleSpec& nz_k = nozzles[k];
            const float px = (float)x - nz_k.ox;
            const float py = (float)y - nz_k.oy;
            const float pz = (float)z - nz_k.oz;
            const float s_fwd = px*nz_k.dx + py*nz_k.dy + pz*nz_k.dz;
            const float qx = px - s_fwd*nz_k.dx;
            const float qy = py - s_fwd*nz_k.dy;
            const float qz = pz - s_fwd*nz_k.dz;
            const float rr = sqrtf(qx*qx + qy*qy + qz*qz);
            if(s_fwd > 2.5f && s_fwd < 26.0f && rr < r_loch * 0.92f) {{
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

    ulong n_fest = 0ull;
    for(ulong n=0ull; n<lbm.get_N(); n++) if(lbm.flags[n]&TYPE_S) n_fest++;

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
                    if(p <= 0.02f) continue;
                    oel += (double)p;
                    if(x<x0) x0=x; if(x>x1) x1=x;
                    if(y<y0) y0=y; if(y>y1) y1=y;
                    if(z<z0) z0=z; if(z>z1) z1=z;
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

        char fn[512];
        snprintf(fn, sizeof(fn), "%s/phi_%04lu.bin", AUS.c_str(), (unsigned long)k);
        if(FILE* fp = fopen(fn, "wb")) {{
            uint hdr[6] = {{0u, 0u, 0u, 0u, 0u, 0u}};
            if(x0<=x1 && y0<=y1 && z0<=z1) {{
                const uint bx0 = (x0>=2u)?x0-2u:0u, by0=(y0>=2u)?y0-2u:0u, bz0=(z0>=2u)?z0-2u:0u;
                const uint bx1 = (x1+2u<Nx)?x1+2u:Nx-1u, by1=(y1+2u<Ny)?y1+2u:Ny-1u, bz1=(z1+2u<Nz)?z1+2u:Nz-1u;
                const uint sx=bx1-bx0+1u, sy=by1-by0+1u, sz=bz1-bz0+1u;
                hdr[0]=bx0; hdr[1]=by0; hdr[2]=bz0; hdr[3]=sx; hdr[4]=sy; hdr[5]=sz;
                fwrite(hdr, sizeof(uint), 6, fp);
                phi_box.resize((size_t)sx*(size_t)sy*(size_t)sz);
                size_t ptr=0;
                for(uint z=bz0; z<=bz1; z++)
                    for(uint y=by0; y<=by1; y++)
                        for(uint x=bx0; x<=bx1; x++) {{
                            const ulong n = lbm.index(x, y, z);
                            const float p = (lbm.flags[n]&TYPE_S) ? 0.0f : lbm.phi[n];
                            phi_box[ptr++] = (unsigned char)fminf(255.0f, fmaxf(0.0f, p*255.0f));
                        }}
                fwrite(phi_box.data(), 1, phi_box.size(), fp);
            }} else {{
                fwrite(hdr, sizeof(uint), 6, fp);
            }}
            fclose(fp);
        }}

        kw << (k>0ull?",":"") << "{{\\"bild\\":" << k
           << ",\\"t_ms\\":" << 1000.0f*units.si_t(k*SCHRITTE)
           << ",\\"oel_ml\\":" << (oel*mm3*0.001)
           << ",\\"nass\\":" << nass << ",\\"am_zahn\\":" << haft << "}}";
        kw << std::flush;
        printf("\\nFX3D_STEP:%lu/%lu (oel=%.1f mL)\\n", (unsigned long)k, (unsigned long)N_BILDER, oel*mm3*0.001);
        fflush(stdout);
    }}

    const double sek = uhr.stop();
    const double mlups = (double)lbm.get_N()*(double)(N_BILDER*SCHRITTE)/sek/1.0e6;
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
"""
    (fx_dir / "src" / "setup.cpp").write_text(cpp, encoding="utf-8")


def phi_to_vtk_stls(raw_dir: Path, stl_dir: Path, cfg: dict):
    import vtk
    from vtk.util import numpy_support
    from scipy.ndimage import gaussian_filter

    stl_dir.mkdir(parents=True, exist_ok=True)
    cell = cfg["cell_mm"]
    bx, by, bz = cfg["bx"], cfg["by"], cfg["bz"]
    bins = sorted(raw_dir.glob("phi_*.bin"))
    t0 = time.time()
    n_ok = 0
    for bf in bins:
        out_stl = stl_dir / bf.name.replace("phi_", "oil_").replace(".bin", ".stl")
        with open(bf, "rb") as f:
            hdr = struct.unpack("<6I", f.read(24))
            x0, y0, z0, sx, sy, sz = hdr
            if sx == 0 or sy == 0 or sz == 0:
                continue
            buf = np.frombuffer(f.read(sx * sy * sz), dtype=np.uint8).astype(np.float32) / 255.0
        vol = buf.reshape((sz, sy, sx))
        vol = gaussian_filter(vol, sigma=0.55)

        img = vtk.vtkImageData()
        img.SetDimensions(sx, sy, sz)
        img.SetSpacing(cell, cell, cell)
        img.SetOrigin(bx + (x0 + 0.5) * cell, by + (y0 + 0.5) * cell, bz + (z0 + 0.5) * cell)
        arr = numpy_support.numpy_to_vtk(vol.ravel(order="C"), deep=True, array_type=vtk.VTK_FLOAT)
        img.GetPointData().SetScalars(arr)

        fe = vtk.vtkFlyingEdges3D()
        fe.SetInputData(img)
        fe.SetValue(0, 0.35)
        fe.ComputeNormalsOff()
        fe.Update()
        if fe.GetOutput().GetNumberOfCells() == 0:
            continue

        sm = vtk.vtkWindowedSincPolyDataFilter()
        sm.SetInputConnection(fe.GetOutputPort())
        sm.SetNumberOfIterations(14)
        sm.SetPassBand(0.12)
        sm.NonManifoldSmoothingOn()
        sm.NormalizeCoordinatesOn()
        sm.Update()

        w = vtk.vtkSTLWriter()
        w.SetFileName(str(out_stl))
        w.SetFileTypeToBinary()
        w.SetInputConnection(sm.GetOutputPort())
        w.Write()
        n_ok += 1
    print(f"[VTK] {n_ok}/{len(bins)} Isoflaechen-STLs in {time.time()-t0:.1f} s -> {stl_dir}")
    return n_ok


def write_blender_script(path: Path):
    code = r'''
import json, math, os, sys
from pathlib import Path
import bpy
from mathutils import Vector

SKILL_SCRIPTS = "/home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/blender-cad-rendering/scripts"
if SKILL_SCRIPTS not in sys.path:
    sys.path.insert(0, SKILL_SCRIPTS)

from cad_blender_utils import (
    configure_cycles_no_oidn,
    setup_studio_world_and_lights,
    make_industrial_mats,
    make_transparent_housing_mat,
    make_transparent_alu_mat,
    make_mat,
    sharpen_cad_mesh,
    import_cad_stl,
    encode_mp4,
)
from mathutils import Matrix

argv = sys.argv[sys.argv.index("--") + 1:]
housing_stl_dir = argv[0]
oil_stl_dir = argv[1]
out_charts = argv[2]
samples_vid = int(argv[3])
samples_hero = int(argv[4])
housing_style = argv[5] if len(argv) > 5 else "alu"
hero_only = (len(argv) > 6 and argv[6] == "1")

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
configure_cycles_no_oidn(scene, samples=samples_vid, adaptive_threshold=0.012, res_x=1280, res_y=720)
scene.cycles.transparent_max_bounces = 8
scene.cycles.max_bounces = 6
scene.cycles.diffuse_bounces = 2
scene.cycles.glossy_bounces = 3
scene.view_settings.exposure = -0.25
setup_studio_world_and_lights(scene, floor_z=-0.245)
# Boden samtig-matt ohne ablenkenden weissen Glanzfleck bei Frontalblick
if "Plane" in bpy.data.objects and bpy.data.objects["Plane"].data.materials:
    fbsdf = bpy.data.objects["Plane"].data.materials[0].node_tree.nodes.get("Principled BSDF")
    if fbsdf:
        fbsdf.inputs["Roughness"].default_value = 0.72
        fbsdf.inputs["Metallic"].default_value = 0.04

M = make_industrial_mats()
# Dunklerer satin-geschliffener Verguetungsstahl (18CrNiMo7-6) -> null Ueberstrahlung bei Frontalblick!
MAT_GEAR_STEEL = make_mat("GearSteel18CrNiMo", (0.34, 0.37, 0.42), metal=0.92, rough=0.30)
MAT_SUN_STEEL  = make_mat("SunSteel",          (0.42, 0.45, 0.50), metal=0.94, rough=0.25)
MAT_BRASS_RICH = make_mat("BrassRich",         (0.68, 0.47, 0.14), metal=0.92, rough=0.26)
if housing_style == "alu":
    MAT_GLASS_HSG = make_transparent_alu_mat("TransAluHousing", base_alpha=0.028, rim_alpha=0.36, rough=0.22, blend=0.24)
    MAT_GLASS_COV = make_transparent_alu_mat("TransAluCover",   base_alpha=0.018, rim_alpha=0.26, rough=0.22, blend=0.22)
else:
    MAT_GLASS_HSG = make_transparent_housing_mat("GlassHousing", tint=(0.78, 0.88, 0.98), base_alpha=0.020, rim_alpha=0.20, rough=0.06, blend=0.18)
    MAT_GLASS_COV = make_transparent_housing_mat("GlassCover",   tint=(0.74, 0.85, 0.96), base_alpha=0.015, rim_alpha=0.18, rough=0.06, blend=0.16)
MAT_RING_TR    = make_transparent_alu_mat("RingTransl",    base_alpha=0.095, rim_alpha=0.48, rough=0.20, blend=0.26)
MAT_CARRIER_TR = make_transparent_alu_mat("CarrierTransl", base_alpha=0.030, rim_alpha=0.24, rough=0.24, blend=0.22)
MAT_BOLT_TR    = make_transparent_alu_mat("BoltTransl",    base_alpha=0.080, rim_alpha=0.38, rough=0.26, blend=0.25)
MAT_OIL_LBM    = make_mat("OilATF_FluidX3D", (0.82, 0.28, 0.01), metal=0.05, rough=0.05, coat=1.0, emit=0.12)

# Alle Bauteile 100 % UNGESCHNITTEN; Gehaeuse/Deckel/Ring/Traeger transparentes Aluminium!
# Hinweis: Lange Motor-Hohlwelle bewusst weggelassen -> absolut freier Frontalblick auf Sonne & 4 Planeten!
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Housing_A.stl"),   "HousingGlass", MAT_GLASS_HSG, cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Cover_A.stl"),     "CoverGlass",   MAT_GLASS_COV, cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_RingGear.stl"),    "RingTransl",   MAT_RING_TR,   cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_OilJet.stl"),      "OilJet",       MAT_BRASS_RICH, cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_OutputSeal.stl"),  "OutputSeal",   M["orange"],   cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Bolts_All.stl"),   "Bolts",        MAT_BOLT_TR,   cut_x=False, angle_deg=20.0)
import_cad_stl(os.path.join(housing_stl_dir, "Sump_SuctionManifold.stl"),"Suction",      MAT_GLASS_HSG, cut_x=False, angle_deg=22.0)

# Exakte Willis-Planetengetriebe-Kinematik (z_S=28, z_P=42, z_H=112, i=5,000, Hohlrad fest):
# Statische Ausrichtung (-90 deg X, -90 deg Z) direkt in die Vertices backen -> reine X-Achsen-Drehung!
ROT_FC_TO_BL = Matrix.Rotation(math.radians(-90.0), 4, 'Z') @ Matrix.Rotation(math.radians(-90.0), 4, 'X')

def _bake_rot(obj):
    obj.rotation_euler = (0.0, 0.0, 0.0)
    obj.data.transform(ROT_FC_TO_BL)
    obj.data.update()

sun     = import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Sun.stl"),           "Sun",     MAT_SUN_STEEL,  cut_x=False, angle_deg=22.0)
carrier = import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Carrier.stl"),       "Carrier", MAT_CARRIER_TR, cut_x=False, angle_deg=20.0)
pins    = import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Pins_Bearings.stl"), "Pins",    MAT_BRASS_RICH, cut_x=False, angle_deg=22.0)
_bake_rot(sun)
_bake_rot(carrier)
_bake_rot(pins)

carrier_pivot = bpy.data.objects.new("CarrierPivot", None)
scene.collection.objects.link(carrier_pivot)
carrier.parent = carrier_pivot
pins.parent = carrier_pivot

# Gearbox_Planets.stl VOR split_edges() in seine 4 losen Planeten-Inseln trennen,
# jeden Planeten auf seinen exakten Bolzen-Ursprung (R_C=78,75 mm) setzen und an CarrierPivot haengen!
bpy.ops.wm.stl_import(filepath=os.path.join(housing_stl_dir, "Gearbox_Planets.stl"), global_scale=0.001)
p_raw = bpy.context.active_object
p_raw.data.transform(Matrix.Scale(0.001, 4))
p_raw.scale = (1.0, 1.0, 1.0)
p_raw.data.update()
bpy.ops.object.select_all(action='DESELECT')
p_raw.select_set(True)
bpy.context.view_layer.objects.active = p_raw
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.separate(type='LOOSE')
bpy.ops.object.mode_set(mode='OBJECT')

planet_objs = [o for o in bpy.context.selected_objects if o.type == 'MESH']
for idx_p, po in enumerate(planet_objs):
    po.name = f"Planet_{idx_p}"
    po.data.materials.clear()
    po.data.materials.append(MAT_GEAR_STEEL)
    sharpen_cad_mesh(po, angle_deg=22.0)
    _bake_rot(po)
    verts = po.data.vertices
    c = sum((v.co for v in verts), Vector((0.0, 0.0, 0.0))) / max(1, len(verts))
    po.data.transform(Matrix.Translation(-c))
    po.data.update()
    po.location = c
    po.parent = carrier_pivot
print(f"[KINEMATIK] {len(planet_objs)} separate Planeten auf Bolzen-Ursprung kalibriert (Willis -112/42)")

# Schraege Streiflicht-Aufhellung (45 deg seitlich-oben -> plastische Zahnflanken, KEINE Spiegel-Ueberstrahlung!)
ld_rake = bpy.data.lights.new("RakeLight", type="AREA")
ld_rake.energy = 85.0
ld_rake.size = 1.4
ld_rake.color = (1.0, 0.98, 0.95)
lo_rake = bpy.data.objects.new("RakeLight", ld_rake)
lo_rake.location = (-0.35, -0.78, 0.58)
lo_rake.rotation_euler = (Vector((0.258, 0.0, -0.015)) - lo_rake.location).to_track_quat("-Z", "Y").to_euler()
scene.collection.objects.link(lo_rake)

# Direkter FRONTALBLICK mit sauberem Rand um das gesamte transparente Gehaeuse + Sumpf (6 Uhr)!
cam_data = bpy.data.cameras.new("Cam")
cam_data.lens = 48.0
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
tgt = Vector((0.258, 0.0, -0.022))
cam_obj.location = Vector((-0.65, -0.032, 0.016))
cam_obj.rotation_euler = (tgt - cam_obj.location).to_track_quat("-Z", "Y").to_euler()

oil_files = sorted(Path(oil_stl_dir).glob("oil_*.stl"))
frame_dir = os.path.join(out_charts, "_frames_fx3d_gearbox")
os.makedirs(frame_dir, exist_ok=True)
for old in Path(frame_dir).glob("f_*.png"):
    old.unlink()

hero_idx = min(len(oil_files) - 1, max(0, int(len(oil_files) * 0.72)))
oil_obj = None
for i, ofp in enumerate(oil_files):
    if hero_only and i != hero_idx:
        continue
    if oil_obj is not None:
        old_me = oil_obj.data
        bpy.data.objects.remove(oil_obj, do_unlink=True)
        bpy.data.meshes.remove(old_me)
    oil_obj = import_cad_stl(str(ofp), "FluidX3D_Oil", MAT_OIL_LBM, cut_x=False, angle_deg=60.0, flat_z_thresh=1.01)
    # Exakte Willis-Synchronisation (CW um +X): Traeger +1,5 deg/Frame, Sonne +7,5 deg/Frame (5:1),
    # jeder einzelne Planet -4,0 deg/Frame (-112/42 = -8/3) um seinen eigenen Bolzen -> 0,000 deg Schlupf!
    th_car = math.radians(i * 1.5)
    th_sun = 5.0 * th_car
    th_pl_rel = -(112.0 / 42.0) * th_car
    sun.rotation_euler           = (th_sun, 0.0, 0.0)
    carrier_pivot.rotation_euler = (th_car, 0.0, 0.0)
    for po in planet_objs:
        po.rotation_euler = (th_pl_rel, 0.0, 0.0)

    if not hero_only:
        fp = os.path.join(frame_dir, f"f_{i:03d}.png")
        scene.render.filepath = fp
        bpy.ops.render.render(write_still=True)

    if i == hero_idx:
        # Hero-Standbild in Full-HD @ 512 spp aus voll entwickelter FluidX3D-Stroemung!
        scene.render.resolution_x = 1920
        scene.render.resolution_y = 1080
        scene.cycles.samples = samples_hero
        scene.cycles.adaptive_threshold = 0.008
        hero_png = os.path.join(out_charts, f"getriebe_oelverteilung_3d_{housing_style}_still.png")
        scene.render.filepath = hero_png
        bpy.ops.render.render(write_still=True)
        print(f"[HERO] OK -> {hero_png}")
        scene.render.resolution_x = 1280
        scene.render.resolution_y = 720
        scene.cycles.samples = samples_vid
        scene.cycles.adaptive_threshold = 0.012

if not hero_only:
    encode_mp4(frame_dir, os.path.join(out_charts, f"getriebe_oelverteilung_3d_{housing_style}.mp4"), fps=14, crf=18)
'''
    path.write_text(code, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Echte 2-Stufen-Oelsimulation: FluidX3D -> VTK -> Blender 4 Cycles CUDA")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--fx-dir", default=str(Path.home() / "fluidx3d_cae_getriebe3d"))
    ap.add_argument("--bilder", type=int, default=36)
    ap.add_argument("--schritte", type=int, default=120)
    ap.add_argument("--samples-video", type=int, default=160)
    ap.add_argument("--samples-hero", type=int, default=512)
    ap.add_argument("--housing-style", choices=["alu", "glass"], default="alu", help="Gehaeuse-Optik: 'alu' (transparentes Aluminium) oder 'glass' (Plexiglas)")
    ap.add_argument("--hero-only", action="store_true", help="Nur schnelles Full-HD-Kontrollbild rendern (vor dem Video-Lauf)")
    ap.add_argument("--skip-lbm", action="store_true")
    args = ap.parse_args()

    proj = Path.home() / "cae_projekte" / args.projekt
    housing_stl_dir = proj / "cad_gehaeuse" / "stls"
    out_charts = proj / "charts"
    cfd_dir = proj / "cfd_getriebe_oel"
    raw_dir = cfd_dir / "raw"
    oil_stl_dir = cfd_dir / "oil_stls"
    fx_dir = Path(args.fx_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    out_charts.mkdir(parents=True, exist_ok=True)

    cfg = {
        "nx": 256, "ny": 256, "nz": 72,
        "cell_mm": 1.25,
        "bx": -160.0, "by": -160.0, "bz": 214.0,
        "n_bilder": args.bilder, "schritte": args.schritte,
    }

    if not args.skip_lbm:
        # 1) Reales CAD-Hindernis-STL zusammenbauen
        merged = fx_dir / "stl" / "gearbox_active.stl"
        write_merged_stl([
            housing_stl_dir / "Gearbox_Sun.stl",
            housing_stl_dir / "Gearbox_Planets.stl",
        ], merged)

        # 2) Alte Raw-Dateien leeren, setup.cpp schreiben, kompilieren & GPU-LBM starten
        for f in raw_dir.glob("phi_*.bin"):
            f.unlink()
        write_setup_cpp(fx_dir, raw_dir, cfg)
        print("[FX3D] Kompiliere ~/fluidx3d_cae_getriebe3d ...")
        subprocess.run(["bash", "make.sh"], cwd=str(fx_dir), check=True)
        print("[FX3D] Starte FluidX3D OpenCL-LBM (RTX 3090) ...")
        subprocess.run([str(fx_dir / "bin" / "FluidX3D")], cwd=str(fx_dir / "bin"), check=True)

    # 3) VTK Isoflaechen-Extraktion (0,00 mm Offset!)
    n_oil = phi_to_vtk_stls(raw_dir, oil_stl_dir, cfg)
    if n_oil == 0:
        raise RuntimeError("Keine VTK-Oel-STLs erzeugt!")

    # 4) Photorealistisches Blender 4 Cycles CUDA Rendering im transparenten Plexiglas-Gehaeuse!
    bscript = cfd_dir / "render_fx3d_gearbox_blender.py"
    write_blender_script(bscript)
    print("[BLENDER] Rendere FluidX3D-Oel + transparentes Plexiglas-Getriebe ...")
    subprocess.run([
        "blender", "-b", "-P", str(bscript), "--",
        str(housing_stl_dir), str(oil_stl_dir), str(out_charts),
        str(args.samples_video), str(args.samples_hero), args.housing_style,
        "1" if args.hero_only else "0",
    ], check=True)

    print("[FERTIG] FluidX3D + VTK + Blender 4 Cycles CUDA erfolgreich abgeschlossen!")


if __name__ == "__main__":
    main()
