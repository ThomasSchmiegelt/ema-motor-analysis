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
    deg_per_frame = cfg["deg_per_frame"]
    rpm_start = cfg["rpm_start"]
    rpm_end = cfg["rpm_end"]
    helix_deg = cfg["helix_deg"]
    tan_beta = math.tan(math.radians(helix_deg))
    d_noz_mm = cfg["d_noz_mm"]
    lbm_u_jet = cfg["lbm_u_jet"]

    # 4 Eingriffs-Spritzduesen (45/135/225/315 deg, r=124 mm am Messing-Spritzring, z=232 mm axial vor der Verzahnung)
    # schraeg-tangential in die 4 Sonnen-/Planeten-Zwickel (r=46 mm, z=258 mm) gezielt!
    # Planeten werden NICHT statisch als TYPE_S voxelisiert (ZERO Saegezahn-Abdruck im Oel!), sondern ueber ein
    # pro Frame mit Blender exakt synchronisiertes, drehzahlabhaengig hochfahrendes FORCE_FIELD (lbm.F.write_to_device()).
    nozzles_cpp = []
    for k, deg in enumerate((45.0, 135.0, 225.0, 315.0)):
        a = math.radians(deg)
        r_noz = 124.0
        ox_mm = r_noz * math.cos(a)
        oy_mm = r_noz * math.sin(a)
        oz_mm = 232.0
        a_tgt = math.radians(deg + 12.0)
        tx_mm = 46.0 * math.cos(a_tgt)
        ty_mm = 46.0 * math.sin(a_tgt)
        tz_mm = 258.0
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
#include <algorithm>
#include <cstdio>
#include <cmath>
#include <vector>
#include <fstream>

struct NozzleSpec {{ float ox, oy, oz, dx, dy, dz; }};

static inline float carrier_deg_at(float k_f, float n_b, float deg_max, float rpm0, float rpm1) {{
    if(fabsf(rpm1 - rpm0) < 1e-3f) return k_f * deg_max;
    const float r0 = rpm0 / fmaxf(rpm1, 1.0f);
    return deg_max * (r0 * k_f + 0.5f * (1.0f - r0) * (k_f * k_f) / fmaxf(1.0f, n_b));
}}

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
    const float SI_U     = 12.43f;      // Referenz-Duesenstrahl-Geschwindigkeit [m/s] (A-05)
    const float D_NOZ_MM = {d_noz_mm:.3f}f; // reduzierte schlanke Spritzduesen (>=5,2 Zellen -> abrissfrei!)
    const float LBM_U    = {lbm_u_jet:.4f}f; // reduzierte Einspritzgeschwindigkeit -> schlanker Trockensumpf!
    const ulong N_BILDER = {n_bilder}ull;
    const ulong SCHRITTE = {schritte}ull;
    const float DEG_PER_FRAME = {deg_per_frame:.6f}f;
    const float RPM_START     = {rpm_start:.2f}f;
    const float RPM_END       = {rpm_end:.2f}f;
    const float TAN_BETA      = {tan_beta:.6f}f; // Schwaegverzahnung beta={helix_deg:.1f} deg -> axiale Oel-Pumpwirkung!
    const string AUS     = "{out_raw}";

    const NozzleSpec nozzles[4] = {{ {", ".join(nozzles_cpp)} }};

    units.set_m_kg_s(1.0f/(0.001f*CELL_MM), 0.080f, 1.0f, 1.0f, SI_U, SI_RHO);
    const float lbm_nu    = fmaxf(0.006f, units.nu(SI_NU));
    const float lbm_f     = units.f(SI_RHO, SI_G);
    const float lbm_sigma = units.sigma(SI_SIGMA);

    printf("\\nFX3D_STAGE:Gitter %ux%ux%u (%.3f mm/Zelle, Rampe %.0f->%.0f rpm, beta=%.1f deg, D_noz=%.1f mm, U=%.3f)\\n",
           Nx, Ny, Nz, CELL_MM, RPM_START, RPM_END, {helix_deg:.1f}f, D_NOZ_MM, LBM_U);
    fflush(stdout);

    // Schwerkraft +Y (FreeCAD +Y = unten!) — bei 0 rpm tropft Oel rein schwerkraftgetrieben in den 6-Uhr-Sumpf!
    LBM lbm(Nx, Ny, Nz, lbm_nu, 0.0f, +lbm_f, 0.0f, lbm_sigma);

    const float r_loch  = 0.5f * D_NOZ_MM / CELL_MM;
    const float r_wand  = r_loch + 1.5f;
    const float cx      = -BOX_MIN_X / CELL_MM;
    const float cy      = -BOX_MIN_Y / CELL_MM;
    const float r_outer = 129.5f / CELL_MM;   // Hohlrad-Fusskreis (r=129,5 mm) -> Oel bleibt IN der Hohlradverzahnung!
    const float r_bore  = 24.5f / CELL_MM;    // Geschlossene Sonnen-Hohlwelle / Lagerdichtung -> KEIN Oel ins Lager!
    const float r_sun_c = 31.2f / CELL_MM;    // Glatter achsensymmetrischer Sonnenrad-Kern im Zahnbreiten-Bereich
    const float R_CAR   = 78.75f / CELL_MM;   // Exakter Planeten-Teilkreisradius R_C = 78,75 mm!
    const float y_sump  = (126.0f - BOX_MIN_Y) / CELL_MM; // schlanker Trockensumpf-Start (~45 mL)!

    // Drehzahlabhaengiges umlaufendes FORCE_FIELD (skaliert mit s = rpm/20000: Zahnmitnahme ~ s, Zentrifugal ~ s^2,
    // Schwaegverzahnungs-Axialpumpen ~ s*tan(beta), plus aktive 6-Uhr-Trockensumpf-Absaugung!)
    const float f_sun_t_max  = 1.8e-4f;
    const float f_sun_cf_max = 0.75e-4f;
    const float f_pl_t_max   = 1.6e-4f;
    const float f_pl_cf_max  = 0.65e-4f;
    const float f_pl_rep_max = 2.0e-4f;
    const float f_car_t_max  = 0.70e-4f;
    const float f_cw_bg_max  = 0.38e-4f;

    auto update_orbiting_force_field = [&](float th_car_rad, float s_spd) {{
        const float s1 = fmaxf(0.0f, fminf(1.25f, s_spd));
        const float s2 = s1 * s1;
        const float f_sun_t  = f_sun_t_max  * s1;
        const float f_sun_cf = f_sun_cf_max * s2;
        const float f_pl_t   = f_pl_t_max   * s1;
        const float f_pl_cf  = f_pl_cf_max  * s2;
        const float f_pl_rep = f_pl_rep_max * (0.45f + 0.55f * s1);
        const float f_car_t  = f_car_t_max  * s1;
        const float f_cw_bg  = f_cw_bg_max  * s1;

        float p_cx[4], p_cy[4], p_sin[4], p_cos[4];
        for(int m=0; m<4; m++) {{
            const float ang = (float)m * 1.57079633f + th_car_rad;
            p_cos[m] = cosf(ang);
            p_sin[m] = sinf(ang);
            p_cx[m]  = R_CAR * p_cos[m];
            p_cy[m]  = R_CAR * p_sin[m];
        }}
        parallel_for(lbm.get_N(), [&](ulong n) {{
            if(lbm.flags[n]&(TYPE_S|TYPE_E)) {{
                lbm.F.x[n] = 0.0f; lbm.F.y[n] = 0.0f; lbm.F.z[n] = 0.0f;
                return;
            }}
            uint x=0u, y=0u, z=0u; lbm.coordinates(n, x, y, z);
            // Spritzduesen-Muendungen (s_back in [-5, 6,5]) IMMER kraftfrei lassen -> 100 % stabile Dauerstrahlen!
            for(int k=0; k<4; k++) {{
                const NozzleSpec& nz_k = nozzles[k];
                const float px = (float)x - nz_k.ox;
                const float py = (float)y - nz_k.oy;
                const float pz = (float)z - nz_k.oz;
                const float s_back = -(px*nz_k.dx + py*nz_k.dy + pz*nz_k.dz);
                if(s_back >= -5.0f && s_back <= 6.5f) {{
                    const float qx = px + s_back*nz_k.dx;
                    const float qy = py + s_back*nz_k.dy;
                    const float qz = pz + s_back*nz_k.dz;
                    if(qx*qx + qy*qy + qz*qz < (r_wand + 2.5f)*(r_wand + 2.5f)) {{
                        lbm.F.x[n] = 0.0f; lbm.F.y[n] = 0.0f; lbm.F.z[n] = 0.0f;
                        return;
                    }}
                }}
            }}
            const float dx_c  = (float)x - cx;
            const float dy_c  = (float)y - cy;
            const float x_mm  = dx_c * CELL_MM;
            const float y_mm  = dy_c * CELL_MM;
            const float rr_c  = sqrtf(dx_c*dx_c + dy_c*dy_c);
            const float inv_r = 1.0f / fmaxf(rr_c, 1.0f);
            const float z_mm  = BOX_MIN_Z + (float)z * CELL_MM;

            // Globaler CW-Traegerdrall (~s1): bei 6 Uhr (+Y) nach LINKS (-X); bei 0 rpm exakt 0!
            float fx_cell = -f_cw_bg * dy_c * inv_r;
            float fy_cell = +f_cw_bg * dx_c * inv_r;
            float fz_cell = 0.0f;

            // Aktiver 6-Uhr-Trockensumpf-Absaugtrichter (Sump_SuctionManifold): zieht Oel gezielt nach unten ab!
            if(y_mm >= 112.0f && x_mm >= -36.0f && x_mm <= 30.0f) {{
                const float w_suck = fminf(1.0f, (y_mm - 112.0f) / 14.0f);
                fy_cell += w_suck * 3.2e-4f;
                fx_cell += w_suck * (-1.1e-4f * ((x_mm + 3.0f) / 30.0f));
            }}

            if(z_mm >= 234.0f && z_mm <= 284.0f) {{
                const float r_mm = rr_c * CELL_MM;
                // Sonnenrad-Zahnkranz (r = 31..43,5 mm): CW-Mitnahme (~s1) + Abschleudern (~s2) + Schwaegverzahnungs-Axialpumpen!
                if(r_mm >= 30.5f && r_mm <= 43.5f) {{
                    const float w_sun = fminf(1.0f, (43.5f - r_mm) / 6.0f);
                    fx_cell += w_sun * (-f_sun_t * dy_c * inv_r + f_sun_cf * dx_c * inv_r);
                    fy_cell += w_sun * (+f_sun_t * dx_c * inv_r + f_sun_cf * dy_c * inv_r);
                    fz_cell += w_sun * (+f_sun_t * TAN_BETA); // axiale Oel-Pumpwirkung der Schwaegverzahnung (+Z)
                }}
                // Alle 4 umlaufenden Planeten (exakt auf aktuellem Blender-Winkel th_car_rad!):
                for(int m=0; m<4; m++) {{
                    const float rx = dx_c - p_cx[m];
                    const float ry = dy_c - p_cy[m];
                    const float r_pl = sqrtf(rx*rx + ry*ry);
                    const float r_pl_mm = r_pl * CELL_MM;
                    if(r_pl_mm < 53.0f) {{
                        const float inv_p = 1.0f / fmaxf(r_pl, 0.5f);
                        if(r_pl_mm < 41.5f) {{
                            // Glatte Verdraengung aus dem Planeten-Koerper + CW-Traeger + CCW-Spin
                            fx_cell += f_pl_rep * rx * inv_p + 0.55f * f_pl_t * ry * inv_p - f_car_t * p_sin[m];
                            fy_cell += f_pl_rep * ry * inv_p - 0.55f * f_pl_t * rx * inv_p + f_car_t * p_cos[m];
                        }} else {{
                            // Glatter Planeten-Zahnkranz-Spritzbereich (41,5..53,0 mm) + gegenlaeufige Schwaegverzahnungs-Axialpumpen (-Z)!
                            const float w_pl = (53.0f - r_pl_mm) / 11.5f;
                            fx_cell += w_pl * (+f_pl_t * ry * inv_p + f_pl_cf * rx * inv_p - f_car_t * p_sin[m]);
                            fy_cell += w_pl * (-f_pl_t * rx * inv_p + f_pl_cf * ry * inv_p + f_car_t * p_cos[m]);
                            fz_cell += w_pl * (-f_pl_t * TAN_BETA + 0.20e-4f * s1 * ((z_mm - 258.0f) / 28.0f));
                        }}
                    }}
                }}
            }}
            lbm.F.x[n] = fx_cell;
            lbm.F.y[n] = fy_cell;
            lbm.F.z[n] = fz_cell;
        }});
    }};

    parallel_for(lbm.get_N(), [&](ulong n) {{
        uint x=0u, y=0u, z=0u; lbm.coordinates(n, x, y, z);
        const float dx_c = (float)x - cx;
        const float dy_c = (float)y - cy;
        const float x_mm = dx_c * CELL_MM;
        const float y_mm = dy_c * CELL_MM;
        const float rr_c = sqrtf(dx_c*dx_c + dy_c*dy_c);
        const float z_mm = BOX_MIN_Z + (float)z * CELL_MM;

        // Domain-Raender fest, unten im 6-Uhr-Trockensumpf-Absaugstutzen weit & aktiv offen (TYPE_E)
        if(x==0u||x==Nx-1u||y==0u||z==0u||z==Nz-1u) {{ lbm.flags[n] = TYPE_S; return; }}
        if(y>=Ny-2u) {{
            if(x_mm >= -36.0f && x_mm <= 32.0f && z > 6u && z < Nz-6u) {{
                lbm.flags[n] = TYPE_E;
                lbm.u.y[n]   = 0.110f; // aktive Trockensumpf-Rueckfoerderpumpe!
            }} else {{
                lbm.flags[n] = TYPE_S;
            }}
            return;
        }}
        // Zentrale Sonnenwelle / Lagerabschirmung (r < 24,5 mm) + glatter Sonnenkern im Verzahnungsbereich (r <= 31,2 mm)
        if(rr_c < r_bore || (rr_c < r_sun_c && z_mm >= 235.0f && z_mm <= 281.0f)) {{
            lbm.flags[n] = TYPE_S;
            return;
        }}
        // 7-Uhr-Oelabstreifer (tangentialer Scraper-Baffle direkt hinter der 6-Uhr-Absaugtasche):
        // schaelt den CW-umlaufenden Hohlrad-Oelfilm ab und lenkt ihn sauber nach unten in die Absaugung!
        if(x_mm >= -40.0f && x_mm <= -33.0f && y_mm >= 115.0f && y_mm <= 134.0f && z > 6u && z < Nz-6u) {{
            lbm.flags[n] = TYPE_S;
            return;
        }}
        // 4 kontinuierliche Spritzduesen (TYPE_E | TYPE_F Dauerstrahl!) VOR r_outer pruefen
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
        // Aeussere zylindrische Gehaeuse-/Hohlradwand (unten 6-Uhr-Absaugung grosszuegig geoeffnet!)
        if(rr_c >= r_outer) {{
            if(y_mm > 110.0f && x_mm >= -34.0f && x_mm <= 28.0f) {{
                // offen lassen -> direkter Abfluss in 6-Uhr-Sump_SuctionManifold!
            }} else {{
                lbm.flags[n] = TYPE_S; return;
            }}
        }}

        // Schlanker Trockensumpf unten im Gehaeuse (~45 mL) — Start bei 0 rpm in Ruhe!
        if((float)y >= y_sump && rr_c < r_outer && z > 10u && z < Nz-10u) {{
            lbm.flags[n] = TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.u.x[n]   = -0.025f * (RPM_START / 20000.0f);
            return;
        }}
        // Vier schlanke Start-Strahlkerne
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
            if(s_fwd > 2.5f && s_fwd < 20.0f && rr < r_loch * 0.88f) {{
                lbm.flags[n] = TYPE_F;
                lbm.phi[n]   = 1.0f;
                lbm.u.x[n]   = LBM_U * nz_k.dx;
                lbm.u.y[n]   = LBM_U * nz_k.dy;
                lbm.u.z[n]   = LBM_U * nz_k.dz;
                return;
            }}
        }}
    }});

    update_orbiting_force_field(0.0f, RPM_START / 20000.0f);
    lbm.run(0u);
    lbm.flags.read_from_device();

    ulong n_fest = 0ull;
    for(ulong n=0ull; n<lbm.get_N(); n++) if(lbm.flags[n]&TYPE_S) n_fest++;

    std::ofstream kw(AUS + "/kennwerte.json");
    kw << "{{\\"reihe\\":[";
    const double mm3 = (double)CELL_MM*(double)CELL_MM*(double)CELL_MM;
    const double dV_m3 = mm3 * 1.0e-9;
    const double dA_m2 = ((double)CELL_MM * 1.0e-3) * ((double)CELL_MM * 1.0e-3);
    const double k_si_u = (double)units.si_u(1.0f);
    const double k_si_f = (double)units.si_f(1.0f);
    const double k_si_p = k_si_f * k_si_u * dV_m3; // [W] pro (F_lbm * u_lbm * phi)
    Clock uhr;
    std::vector<unsigned char> phi_box;
    std::vector<float> u_samples;
    u_samples.reserve(120000);

    for(ulong k=0ull; k<=N_BILDER; k++) {{
        const float s_now = (float)k / fmaxf(1.0f, (float)N_BILDER);
        const float rpm_now = RPM_START + (RPM_END - RPM_START) * s_now;
        if(k > 0ull) {{
            // Dynamisches Kraftfeld auf exakten Traeger-Mittelwinkel & Drehzahl zwischen Frame (k-1) und k setzen!
            const float k_mid = (float)k - 0.5f;
            const float th_mid = carrier_deg_at(k_mid, (float)N_BILDER, DEG_PER_FRAME, RPM_START, RPM_END) * 0.0174532925f;
            const float rpm_mid = RPM_START + (RPM_END - RPM_START) * (k_mid / fmaxf(1.0f, (float)N_BILDER));
            update_orbiting_force_field(th_mid, rpm_mid / 20000.0f);
            lbm.F.write_to_device();
            lbm.run(SCHRITTE);
        }}
        lbm.phi.read_from_device();
        lbm.flags.read_from_device();
        lbm.u.read_from_device();

        const float th_now = carrier_deg_at((float)k, (float)N_BILDER, DEG_PER_FRAME, RPM_START, RPM_END) * 0.0174532925f;
        float pcx_now[4], pcy_now[4];
        for(int m=0; m<4; m++) {{
            const float ang = (float)m * 1.57079633f + th_now;
            pcx_now[m] = R_CAR * cosf(ang);
            pcy_now[m] = R_CAR * sinf(ang);
        }}

        double oel = 0.0;
        double u_sum = 0.0, u_max = 0.0, e_kin_J = 0.0;
        double p_antrieb_W = 0.0, p_saug_W = 0.0;
        double q_saug_m3s = 0.0, v_saug_sum = 0.0;
        ulong nass = 0ull, haft = 0ull, im_sumpf = 0ull;
        ulong n_iface = 0ull, n_gas_blasen = 0ull, n_saug_wet = 0ull;
        u_samples.clear();
        uint x0 = Nx, y0 = Ny, z0 = Nz, x1 = 0u, y1 = 0u, z1 = 0u;
        for(uint z=0u; z<Nz; z++) {{
            const float z_mm = BOX_MIN_Z + (float)z * CELL_MM;
            const bool in_gear_z = (z_mm >= 234.0f && z_mm <= 284.0f);
            for(uint y=0u; y<Ny; y++) {{
                const float dy_c = (float)y - cy;
                const float y_mm = dy_c * CELL_MM;
                for(uint x=0u; x<Nx; x++) {{
                    const ulong n = lbm.index(x, y, z);
                    const uchar fl = lbm.flags[n];
                    if(fl & TYPE_S) continue;
                    // Eingeschlossene Luftblasen im Oel: TYPE_G-Zelle umgeben von >=4 Oel-/Interface-Nachbarn
                    if((fl & TYPE_G) && y_mm < 112.0f && x>1u && x<Nx-2u && y>1u && y<Ny-2u && z>1u && z<Nz-2u) {{
                        int wet_nb = 0;
                        if(lbm.flags[lbm.index(x-1u,y,z)]&(TYPE_F|TYPE_I)) wet_nb++;
                        if(lbm.flags[lbm.index(x+1u,y,z)]&(TYPE_F|TYPE_I)) wet_nb++;
                        if(lbm.flags[lbm.index(x,y-1u,z)]&(TYPE_F|TYPE_I)) wet_nb++;
                        if(lbm.flags[lbm.index(x,y+1u,z)]&(TYPE_F|TYPE_I)) wet_nb++;
                        if(lbm.flags[lbm.index(x,y,z-1u)]&(TYPE_F|TYPE_I)) wet_nb++;
                        if(lbm.flags[lbm.index(x,y,z+1u)]&(TYPE_F|TYPE_I)) wet_nb++;
                        if(wet_nb >= 4) n_gas_blasen++;
                        continue;
                    }}
                    if(fl & TYPE_I) n_iface++;
                    const float p = lbm.phi[n];
                    if(p <= 0.02f) continue;
                    oel += (double)p;
                    if(x<x0) x0=x; if(x>x1) x1=x;
                    if(y<y0) y0=y; if(y>y1) y1=y;
                    if(z<z0) z0=z; if(z>z1) z1=z;

                    const float ux = lbm.u.x[n], uy = lbm.u.y[n], uz = lbm.u.z[n];
                    const double u2_lbm = (double)ux*ux + (double)uy*uy + (double)uz*uz;
                    const double u_si = sqrt(u2_lbm) * k_si_u;
                    e_kin_J += 0.5 * (double)SI_RHO * (double)p * (u_si * u_si) * dV_m3;

                    // Mechanische Leistung des Kraftfelds auf das Oel: P = sum(phi * (F . u) * dV) [W]
                    const double p_cell_W = (double)p * ((double)lbm.F.x[n]*ux + (double)lbm.F.y[n]*uy + (double)lbm.F.z[n]*uz) * k_si_p;
                    const float x_mm = ((float)x - cx) * CELL_MM;
                    if(y_mm >= 112.0f && x_mm >= -36.0f && x_mm <= 32.0f) {{
                        p_saug_W += p_cell_W;
                    }} else {{
                        p_antrieb_W += p_cell_W;
                    }}

                    // Absaug-Volumenstrom Q_saug direkt ueber dem 6-Uhr-Saugstutzen (y = Ny-3)
                    if(y == Ny - 3u && x_mm >= -36.0f && x_mm <= 32.0f && z > 6u && z < Nz - 6u) {{
                        const double uy_si = (double)uy * k_si_u;
                        if(uy_si > 0.0) {{
                            q_saug_m3s += (double)p * uy_si * dA_m2;
                            if(p > 0.2f) {{ v_saug_sum += uy_si; n_saug_wet++; }}
                        }}
                    }}

                    if(p > 0.5f) {{
                        nass++;
                        u_sum += u_si;
                        if(u_si > u_max) u_max = u_si;
                        if((nass & 3ull) == 0ull) u_samples.push_back((float)u_si);
                        if(y_mm >= 128.0f && fabsf(x_mm) <= 36.0f) im_sumpf++;
                        if(in_gear_z) {{
                            const float dx_c = (float)x - cx;
                            const float r_mm = sqrtf(dx_c*dx_c + dy_c*dy_c) * CELL_MM;
                            bool near_gear = (r_mm <= 40.0f);
                            if(!near_gear) {{
                                for(int m=0; m<4; m++) {{
                                    const float rx = dx_c - pcx_now[m];
                                    const float ry = dy_c - pcy_now[m];
                                    if((rx*rx + ry*ry) * (CELL_MM*CELL_MM) <= 53.0f*53.0f) {{
                                        near_gear = true; break;
                                    }}
                                }}
                            }}
                            if(near_gear) haft++;
                        }}
                    }}
                }}
            }}
        }}
        double u_mean = (nass > 0ull) ? (u_sum / (double)nass) : 0.0;
        double u_p95 = u_mean;
        if(!u_samples.empty()) {{
            const size_t idx95 = (size_t)(0.95 * (double)(u_samples.size() - 1));
            std::nth_element(u_samples.begin(), u_samples.begin() + idx95, u_samples.end());
            u_p95 = (double)u_samples[idx95];
        }}
        const double oel_ml = oel * mm3 * 0.001;
        const double f_iface_pct = (nass + n_iface > 0ull) ? (100.0 * (double)n_iface / (double)(nass + n_iface)) : 0.0;
        const double sv_m2_l = (oel_ml > 0.5) ? (((double)n_iface * dA_m2) / (oel_ml * 1.0e-3)) : 0.0;
        const double q_saug_lmin = q_saug_m3s * 60000.0;
        const double v_saug_ms = (n_saug_wet > 0ull) ? (v_saug_sum / (double)n_saug_wet) : 0.0;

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
           << ",\\"rpm_sun\\":" << rpm_now
           << ",\\"oel_ml\\":" << oel_ml
           << ",\\"nass\\":" << nass << ",\\"am_zahn\\":" << haft << ",\\"im_sumpf\\":" << im_sumpf
           << ",\\"v_oel_mittel_ms\\":" << u_mean << ",\\"v_oel_p95_ms\\":" << u_p95 << ",\\"v_oel_max_ms\\":" << u_max
           << ",\\"v_saug_ms\\":" << v_saug_ms << ",\\"q_saug_lmin\\":" << q_saug_lmin
           << ",\\"n_iface\\":" << n_iface << ",\\"f_interface_pct\\":" << f_iface_pct
           << ",\\"sv_m2_pro_l\\":" << sv_m2_l << ",\\"luft_blasen\\":" << n_gas_blasen
           << ",\\"p_oel_antrieb_W\\":" << p_antrieb_W << ",\\"p_saug_W\\":" << p_saug_W
           << ",\\"e_kin_oel_J\\":" << e_kin_J << "}}";
        kw << std::flush;
        printf("\\nFX3D_STEP:%lu/%lu (rpm=%.0f, oel=%.1f mL, v_m=%.2f m/s, P_oel=%.1f W, Q_saug=%.2f l/min, S/V=%.2f m2/L)\\n",
               (unsigned long)k, (unsigned long)N_BILDER, rpm_now, oel_ml, u_mean, p_antrieb_W, q_saug_lmin, sv_m2_l);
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
    for old_stl in stl_dir.glob("oil_*.stl"):
        old_stl.unlink()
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
res_x = int(argv[7]) if len(argv) > 7 else 1920
res_y = int(argv[8]) if len(argv) > 8 else 1080
fps_vid = int(argv[9]) if len(argv) > 9 else 16
deg_per_frame = float(argv[10]) if len(argv) > 10 else 2.25
out_mp4_name = argv[11] if len(argv) > 11 else f"getriebe_oelverteilung_3d_{housing_style}.mp4"
rpm_start = float(argv[12]) if len(argv) > 12 else 20000.0
rpm_end = float(argv[13]) if len(argv) > 13 else 20000.0
helix_deg = float(argv[14]) if len(argv) > 14 else 0.0

def carrier_deg_at(k_f, n_b, deg_max, rpm0, rpm1):
    if abs(rpm1 - rpm0) < 1e-3:
        return k_f * deg_max
    r0 = rpm0 / max(rpm1, 1.0)
    return deg_max * (r0 * k_f + 0.5 * (1.0 - r0) * (k_f * k_f) / max(1.0, float(n_b)))

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
configure_cycles_no_oidn(scene, samples=samples_vid, adaptive_threshold=0.011, res_x=res_x, res_y=res_y)
scene.cycles.transparent_max_bounces = 8
scene.cycles.max_bounces = 6
scene.cycles.diffuse_bounces = 2
scene.cycles.glossy_bounces = 3
scene.view_settings.exposure = -0.25
setup_studio_world_and_lights(scene, floor_z=-0.245)
# Boden samtig-matt (Schiefergrau) & Studio-Area-Lights fuer Kamera unsichtbar (kein weisses Rechteck hinter dem Getriebe!)
fmat_floor = bpy.data.materials.get("StudioFloor")
if fmat_floor and fmat_floor.use_nodes:
    fbsdf = fmat_floor.node_tree.nodes.get("Principled BSDF")
    if fbsdf:
        fbsdf.inputs["Base Color"].default_value = (0.065, 0.078, 0.098, 1.0)
        fbsdf.inputs["Roughness"].default_value = 0.86
        fbsdf.inputs["Metallic"].default_value = 0.02
        if "Specular IOR Level" in fbsdf.inputs:
            fbsdf.inputs["Specular IOR Level"].default_value = 0.08
for _lo in bpy.data.objects:
    if _lo.type == "LIGHT":
        _lo.visible_camera = False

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
MAT_SUCTION_TR = make_transparent_housing_mat("SuctionManifold", tint=(0.45, 0.72, 0.92), base_alpha=0.10, rim_alpha=0.52, rough=0.16, blend=0.26)
MAT_OIL_LBM    = make_mat("OilATF_FluidX3D", (0.82, 0.28, 0.01), metal=0.05, rough=0.05, coat=1.0, emit=0.12)

# Alle Bauteile 100 % UNGESCHNITTEN; Gehaeuse/Deckel/Ring/Traeger transparentes Aluminium!
# Hinweis: Lange Motor-Hohlwelle bewusst weggelassen -> absolut freier Frontalblick auf Sonne & 4 Planeten!
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Housing_A.stl"),   "HousingGlass", MAT_GLASS_HSG, cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Cover_A.stl"),     "CoverGlass",   MAT_GLASS_COV, cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_RingGear.stl"),    "RingTransl",   MAT_RING_TR,   cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_OilJet.stl"),      "OilJet",       MAT_BRASS_RICH, cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_OutputSeal.stl"),  "OutputSeal",   M["orange"],   cut_x=False, angle_deg=22.0)
import_cad_stl(os.path.join(housing_stl_dir, "Gearbox_Bolts_All.stl"),   "Bolts",        MAT_BOLT_TR,   cut_x=False, angle_deg=20.0)
import_cad_stl(os.path.join(housing_stl_dir, "Sump_SuctionManifold.stl"),"Suction",      MAT_SUCTION_TR, cut_x=False, angle_deg=22.0)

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
lo_rake.visible_camera = False
lo_rake.location = (-0.35, -0.78, 0.58)
lo_rake.rotation_euler = (Vector((0.258, 0.0, -0.015)) - lo_rake.location).to_track_quat("-Z", "Y").to_euler()
scene.collection.objects.link(lo_rake)

# Direkter FRONTALBLICK mit sauberem Rand um das gesamte transparente Gehaeuse + Sumpf (6 Uhr)!
cam_data = bpy.data.cameras.new("Cam")
cam_data.lens = 48.0
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
tgt = Vector((0.258, 0.0, -0.028))
cam_obj.location = Vector((-0.69, -0.032, 0.010))
cam_obj.rotation_euler = (tgt - cam_obj.location).to_track_quat("-Z", "Y").to_euler()

oil_files = sorted(Path(oil_stl_dir).glob("oil_*.stl"))
frame_dir = os.path.join(out_charts, "_frames_fx3d_gearbox")
os.makedirs(frame_dir, exist_ok=True)
for old in Path(frame_dir).glob("f_*.png"):
    old.unlink()

n_total_steps = max(1, len(oil_files) - 1)
early_idx = min(n_total_steps, 10)
mid_idx = min(n_total_steps, n_total_steps // 2)
hero_idx = min(n_total_steps, max(0, int(n_total_steps * 0.88)))
oil_obj = None
for i, ofp in enumerate(oil_files):
    if hero_only and i not in (early_idx, mid_idx, hero_idx):
        continue
    if oil_obj is not None:
        old_me = oil_obj.data
        bpy.data.objects.remove(oil_obj, do_unlink=True)
        bpy.data.meshes.remove(old_me)
    oil_obj = import_cad_stl(str(ofp), "FluidX3D_Oil", MAT_OIL_LBM, cut_x=False, angle_deg=60.0, flat_z_thresh=1.01)
    # Exakte Willis-Synchronisation (CW um +X), 100 % identisch mit FluidX3D carrier_deg_at()!
    th_car = math.radians(carrier_deg_at(float(i), n_total_steps, deg_per_frame, rpm_start, rpm_end))
    th_sun = 5.0 * th_car
    th_pl_rel = -(112.0 / 42.0) * th_car
    sun.rotation_euler           = (th_sun, 0.0, 0.0)
    carrier_pivot.rotation_euler = (th_car, 0.0, 0.0)
    for po in planet_objs:
        po.rotation_euler = (th_pl_rel, 0.0, 0.0)

    if hero_only and i in (early_idx, mid_idx):
        import time as _t
        _t0 = _t.time()
        tag = "early" if i == early_idx else "mid"
        chk_png = os.path.join(out_charts, f"getriebe_oelverteilung_3d_{housing_style}_{tag}.png")
        scene.render.filepath = chk_png
        bpy.ops.render.render(write_still=True)
        print(f"[{tag.upper()}] Frame {i} ({res_x}x{res_y} @ {samples_vid} spp) in {_t.time()-_t0:.2f} s -> {chk_png}", flush=True)

    if not hero_only:
        fp = os.path.join(frame_dir, f"f_{i:03d}.png")
        scene.render.filepath = fp
        bpy.ops.render.render(write_still=True)
        if i % 20 == 0 or i == len(oil_files) - 1:
            print(f"[VIDEO] Frame {i+1}/{len(oil_files)} fertig", flush=True)

    if i == hero_idx:
        # Hero-Standbild in Full-HD @ samples_hero aus voll entwickelter FluidX3D-Stroemung!
        scene.render.resolution_x = 1920
        scene.render.resolution_y = 1080
        scene.cycles.samples = samples_hero
        scene.cycles.adaptive_threshold = 0.008
        hero_png = os.path.join(out_charts, f"getriebe_oelverteilung_3d_{housing_style}_still.png")
        scene.render.filepath = hero_png
        bpy.ops.render.render(write_still=True)
        print(f"[HERO] OK (Frame {i}) -> {hero_png}", flush=True)
        scene.render.resolution_x = res_x
        scene.render.resolution_y = res_y
        scene.cycles.samples = samples_vid
        scene.cycles.adaptive_threshold = 0.011

if not hero_only:
    raw_mp4 = os.path.join(out_charts, out_mp4_name)
    encode_mp4(frame_dir, raw_mp4, fps=fps_vid, crf=18)
    # Optionales gestochen scharfes Drehzahl-HUD per ffmpeg (falls Rampe aktiv)
    if abs(rpm_end - rpm_start) > 1.0:
        import subprocess as _sp
        hud_tmp = raw_mp4 + ".hud.mp4"
        dur_s = max(0.1, float(n_total_steps) / float(fps_vid))
        beta_txt = f"  |  CFD-Axialpumpen beta={helix_deg:.0f} deg (CAD beta=0 deg)" if helix_deg > 0.1 else "  |  Geradverzahnung beta=0 deg"
        vf = (
            f"drawbox=x=24:y=22:w=1180:h=76:color=black@0.48:t=fill,"
            f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:"
            f"text='Planetengetriebe (i=5,0)  |  Sonne\\: %{{eif\\:{rpm_start:.0f}+({rpm_end-rpm_start:.0f})*min(1\\,t/{dur_s:.3f})\\:d}} 1/min  |  Traeger\\: %{{eif\\:({rpm_start:.0f}+({rpm_end-rpm_start:.0f})*min(1\\,t/{dur_s:.3f}))/5\\:d}} 1/min':"
            f"fontcolor=white:fontsize=26:x=40:y=34,"
            f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
            f"text='Trockensumpf-Absaugung (6 Uhr, blau) + 7-Uhr-Oelabstreifer{beta_txt}':"
            f"fontcolor=0xFFD166:fontsize=20:x=40:y=68"
        )
        _sp.run([
            "ffmpeg", "-y", "-v", "error", "-i", raw_mp4, "-vf", vf,
            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", hud_tmp
        ], check=True)
        os.replace(hud_tmp, raw_mp4)
        print(f"[HUD] Drehzahl-HUD eingebrannt -> {raw_mp4}", flush=True)
'''
    path.write_text(code, encoding="utf-8")


def _run_step(cmd, cwd=None, log_fh=None, label=""):
    """Fuehrt Unterprozess aus; bei log_fh!=None wandert der lange Output ins Log (Kontextschutz fuer Muse/PI!)."""
    if log_fh is None:
        subprocess.run(cmd, cwd=cwd, check=True)
        return
    log_fh.write(f"\n===== {label}: {' '.join(cmd)} =====\n")
    log_fh.flush()
    res = subprocess.run(cmd, cwd=cwd, stdout=log_fh, stderr=subprocess.STDOUT)
    if res.returncode != 0:
        raise RuntimeError(f"{label} fehlgeschlagen (Exit {res.returncode}). Siehe Log: {log_fh.name}")


def _plot_cfd3d_messwerte(kw: dict, out_charts: Path):
    """Erzeugt 4-Panel-Messwertdiagramm ueber die Drehzahlrampe: Geschwindigkeit, Luft-Vermischung, Leistung & Absaugung."""
    reihe = kw.get("reihe") or []
    if not reihe or "v_oel_mittel_ms" not in reihe[-1]:
        return None
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rpm = np.array([float(r.get("rpm_sun", 0.0)) for r in reihe])
    t_ms = np.array([float(r.get("t_ms", 0.0)) for r in reihe])
    use_rpm = (rpm.max() - rpm.min()) > 100.0
    x = rpm / 1000.0 if use_rpm else t_ms
    xlabel = "Sonnen-Drehzahl [1.000 1/min]  (Träger = 1/5)" if use_rpm else "Simulationszeit [ms]"

    v_m = np.array([float(r.get("v_oel_mittel_ms", 0.0)) for r in reihe])
    v_95 = np.array([float(r.get("v_oel_p95_ms", 0.0)) for r in reihe])
    v_max = np.array([float(r.get("v_oel_max_ms", 0.0)) for r in reihe])
    sv = np.array([float(r.get("sv_m2_pro_l", 0.0)) for r in reihe])
    f_if = np.array([float(r.get("f_interface_pct", 0.0)) for r in reihe])
    blasen = np.array([float(r.get("luft_blasen", 0.0)) for r in reihe])
    p_oel = np.array([float(r.get("p_oel_antrieb_W", 0.0)) for r in reihe])
    p_saug = np.array([float(r.get("p_saug_W", 0.0)) for r in reihe])
    e_kin = np.array([float(r.get("e_kin_oel_J", 0.0)) for r in reihe])
    oel_ml = np.array([float(r.get("oel_ml", 0.0)) for r in reihe])
    q_saug = np.array([float(r.get("q_saug_lmin", 0.0)) for r in reihe])
    # Analytische Trockensumpf-Luft-Windage-Referenz aus A-05 (skaliert ~n^2,85, 633 W @ 20 krpm)
    p_wind_ref = 633.1 * (np.maximum(rpm, 0.0) / 20000.0) ** 2.85

    fig, axs = plt.subplots(2, 2, figsize=(13.5, 8.6), dpi=140)
    fig.suptitle("Planetengetriebe 3D-FluidX3D-Messwerte (0 → 20.000 1/min, 7-Uhr-Abstreifer & 6-Uhr-Absaugung)", fontsize=13, fontweight="bold")

    # 1) Oelgeschwindigkeiten
    ax = axs[0, 0]
    ax.plot(x, v_m, label="v_Öl Mittel [m/s]", color="#1f77b4", lw=2.2)
    ax.plot(x, v_95, label="v_Öl P95 [m/s]", color="#ff7f0e", lw=2.0)
    ax.plot(x, v_max, label="v_Öl Max [m/s]", color="#d62728", lw=1.4, alpha=0.8)
    ax.set_title("1. Ölgeschwindigkeit im Getrieberaum (3D-LBM)")
    ax.set_xlabel(xlabel); ax.set_ylabel("Geschwindigkeit [m/s]")
    ax.grid(True, alpha=0.3); ax.legend(loc="upper left", fontsize=8.5)

    # 2) Luft-Vermischung / Zerstaubung (S/V, Interface-Anteil, Luftblasen)
    ax = axs[0, 1]
    l1 = ax.plot(x, sv, label="Spez. Öl-Luft-Fläche S/V [m²/L]", color="#2ca02c", lw=2.2)
    ax.set_title("2. Öl-Luft-Vermischung & Zerstäubungs-Proxy (SURFACE)")
    ax.set_xlabel(xlabel); ax.set_ylabel("Spez. Oberfläche S/V [m²/L]", color="#2ca02c")
    ax.grid(True, alpha=0.3)
    ax2 = ax.twinx()
    l2 = ax2.plot(x, f_if, label="Interface-Anteil [%]", color="#9467bd", lw=1.8, ls="--")
    l3 = ax2.plot(x, blasen / 10.0, label="Eingeschl. Gaszellen / 10", color="#8c564b", lw=1.5, ls=":")
    ax2.set_ylabel("Interface [%]  /  Gaszellen÷10", color="#9467bd")
    lns = l1 + l2 + l3
    ax.legend(lns, [l.get_label() for l in lns], loc="upper right", fontsize=8)

    # 3) Hydrodynamische Leistung (3D-CFD Oel + analytische Windage-Referenz)
    ax = axs[1, 0]
    ax.plot(x, p_oel, label="P_CFD Öl-Antrieb (∑ φ·F·u·dV) [W]", color="#d62728", lw=2.2)
    ax.plot(x, p_wind_ref, label="P_Windage/Quetsch Ref. (A-05, Trockensumpf) [W]", color="#1f77b4", lw=1.8, ls="--")
    ax.plot(x, p_saug, label="P_Absaugung (6-Uhr-Trichter) [W]", color="#17becf", lw=1.5)
    ax.set_title("3. Hydrodynamische Leistung (3D-Öl + Luft-Windage-Ref.)")
    ax.set_xlabel(xlabel); ax.set_ylabel("Leistung [W]")
    ax.grid(True, alpha=0.3); ax.legend(loc="upper left", fontsize=8.5)
    ax_e = ax.twinx()
    ax_e.plot(x, e_kin, color="#7f7f7f", lw=1.2, alpha=0.65, label="E_kin Öl [J]")
    ax_e.set_ylabel("Kinet. Öl-Energie [J]", color="#7f7f7f")

    # 4) Oelvolumen & aktiver 6-Uhr-Absaug-Volumenstrom
    ax = axs[1, 1]
    l1 = ax.plot(x, oel_ml, label="Ölvolumen im Getriebe [mL]", color="#e377c2", lw=2.2)
    ax.set_title("4. Trockensumpf-Bilanz: Ölmenge & 6-Uhr-Absaugstrom")
    ax.set_xlabel(xlabel); ax.set_ylabel("Ölvolumen [mL]", color="#e377c2")
    ax.grid(True, alpha=0.3)
    ax2 = ax.twinx()
    l2 = ax2.plot(x, q_saug, label="Aktiver Absaugstrom Q_saug [l/min]", color="#0077b6", lw=2.0)
    ax2.set_ylabel("Absaugstrom Q_saug [l/min]", color="#0077b6")
    lns = l1 + l2
    ax.legend(lns, [l.get_label() for l in lns], loc="upper left", fontsize=8.5)

    fig.tight_layout(rect=[0, 0, 1, 0.95])
    out_png = out_charts / "getriebe_oel_cfd3d_messwerte.png"
    fig.savefig(out_png, dpi=140)
    plt.close(fig)
    return out_png


def _write_cfd3d_ergebnis(raw_dir: Path, out_charts: Path, out_mp4: str, args, log_path: Path):
    """Liest kennwerte.json + Dateien, prueft alle 6 Muse-Abnahme-Gates und schreibt getriebe_oel_cfd3d_ergebnis.json."""
    kw_path = raw_dir / "kennwerte.json"
    kw = json.loads(kw_path.read_text(encoding="utf-8")) if kw_path.exists() else {}
    mess_png = _plot_cfd3d_messwerte(kw, out_charts)
    reihe = kw.get("reihe") or []
    oel_vals = [float(r.get("oel_ml", 0.0)) for r in reihe if isinstance(r.get("oel_ml"), (int, float))]
    has_nan = any(math.isnan(v) or math.isinf(v) for v in oel_vals)
    first = reihe[0] if reihe else {}
    last = reihe[-1] if reihe else {}
    still_path = out_charts / f"getriebe_oelverteilung_3d_{args.housing_style}_still.png"
    mp4_path = out_charts / out_mp4

    still_kb = round(still_path.stat().st_size / 1024.0, 1) if still_path.exists() else 0.0
    mp4_mb = round(mp4_path.stat().st_size / (1024.0 * 1024.0), 2) if mp4_path.exists() else 0.0

    oel_ende = round(float(last.get("oel_ml", 0.0)), 2)
    oel_max = round(max(oel_vals), 2) if oel_vals else 0.0
    am_zahn_ende = int(last.get("am_zahn", 0))
    im_sumpf_ende = int(last.get("im_sumpf", 0))
    am_zahn_max = max((int(r.get("am_zahn", 0)) for r in reihe), default=0)

    nur_mess = bool(getattr(args, "nur_messwerte", False))
    gates = {
        "fluidx3d_stabil_ok": (not has_nan) and len(reihe) >= max(2, args.bilder),
        "duesen_aktiv_ok": (am_zahn_ende >= 2000) and (am_zahn_max >= 5000),
        "oel_gleichgewicht_ok": (15.0 <= oel_ende <= 260.0),
        "trockensumpf_absaugung_ok": (im_sumpf_ende >= 200) if args.rpm_end >= 10000.0 else True,
        "still_vorhanden_ok": True if nur_mess else (still_kb >= 200.0),
        "video_ok": True if (args.hero_only or nur_mess) else (mp4_mb >= 1.0),
    }
    erg = {
        "projekt": args.projekt,
        "preset": args.preset or "custom",
        "modus": "nur_messwerte" if nur_mess else ("hero_only" if args.hero_only else "video"),
        "drehzahl_sonne_rpm": [args.rpm_start, args.rpm_end],
        "drehzahl_traeger_rpm": [args.rpm_start / 5.0, args.rpm_end / 5.0],
        "cfd_helix_deg": args.helix_deg,
        "cad_helix_deg_ist": 0.0,
        "hinweis_verzahnung": "CFD modelliert axiale Oel-Pumpwirkung F_ax=F_t*tan(beta); CAD-STLs & A-06 sind derzeit beta=0 deg (Geradverzahnung).",
        "gitter": {"nx": kw.get("nx"), "ny": kw.get("ny"), "nz": kw.get("nz"), "zelle_mm": kw.get("zelle_mm")},
        "mlups": round(float(kw.get("mlups", 0.0)), 1),
        "t_ende_ms": round(float(kw.get("t_ende_ms", 0.0)), 2),
        "frames_simuliert": len(reihe),
        "oel_start_ml": round(float(first.get("oel_ml", 0.0)), 2),
        "oel_ende_ml": oel_ende,
        "oel_max_ml": oel_max,
        "am_zahn_ende": am_zahn_ende,
        "im_sumpf_ende": im_sumpf_ende,
        "messwerte_ende": {
            "v_oel_mittel_ms": round(float(last.get("v_oel_mittel_ms", 0.0)), 2),
            "v_oel_p95_ms": round(float(last.get("v_oel_p95_ms", 0.0)), 2),
            "v_oel_max_ms": round(float(last.get("v_oel_max_ms", 0.0)), 2),
            "v_saug_ms": round(float(last.get("v_saug_ms", 0.0)), 2),
            "q_saug_lmin": round(float(last.get("q_saug_lmin", 0.0)), 2),
            "q_saug_max_lmin": round(max((float(r.get("q_saug_lmin", 0.0)) for r in reihe), default=0.0), 2),
            "f_interface_pct": round(float(last.get("f_interface_pct", 0.0)), 1),
            "sv_m2_pro_l": round(float(last.get("sv_m2_pro_l", 0.0)), 2),
            "sv_max_m2_pro_l": round(max((float(r.get("sv_m2_pro_l", 0.0)) for r in reihe), default=0.0), 2),
            "d_sauter_proxy_mm": round(6.0 / max(float(last.get("sv_m2_pro_l", 0.01)), 0.01), 2),
            "luft_blasen_zellen": int(last.get("luft_blasen", 0)),
            "luft_blasen_max": max((int(r.get("luft_blasen", 0)) for r in reihe), default=0),
            "p_oel_antrieb_W": round(float(last.get("p_oel_antrieb_W", 0.0)), 1),
            "p_oel_antrieb_max_W": round(max((float(r.get("p_oel_antrieb_W", 0.0)) for r in reihe), default=0.0), 1),
            "p_saug_W": round(float(last.get("p_saug_W", 0.0)), 1),
            "e_kin_oel_J": round(float(last.get("e_kin_oel_J", 0.0)), 3),
        } if "v_oel_mittel_ms" in last else {},
        "messwerte_plot": str(mess_png) if mess_png else None,
        "still_pfad": str(still_path),
        "still_kb": still_kb,
        "mp4_pfad": str(mp4_path) if not args.hero_only else None,
        "mp4_mb": mp4_mb if not args.hero_only else 0.0,
        "log_pfad": str(log_path),
        "gates": gates,
        "alle_gates_ok": all(gates.values()),
    }
    erg_path = out_charts / "getriebe_oel_cfd3d_ergebnis.json"
    erg_path.write_text(json.dumps(erg, indent=2, ensure_ascii=False), encoding="utf-8")
    return erg, erg_path


def _ensure_gpu_free_from_ollama():
    """Selbstschutz fuer lokale Agenten (Muse/PI): legt geladene Ollama-Modelle per keep_alive=0 schlafen,
    falls der Agent gpu_exklusiv.sh vergessen hat."""
    import urllib.request
    url = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
    try:
        with urllib.request.urlopen(f"{url}/api/ps", timeout=3) as r:
            models = (json.loads(r.read().decode("utf-8")).get("models") or [])
    except Exception:
        return
    for m in models:
        name = m.get("name") or m.get("model")
        if not name:
            continue
        print(f"[VRAM-SCHUTZ] Ollama-Modell '{name}' im VRAM erkannt -> keep_alive=0 (Winterschlaf)", flush=True)
        req = urllib.request.Request(
            f"{url}/api/generate",
            data=json.dumps({"model": name, "keep_alive": 0}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=5).read()
        except Exception:
            pass
    if models:
        time.sleep(2.0)


PRESETS = {
    "test": {
        "bilder": 160, "schritte": 150, "fps": 16, "deg_per_frame": 4.5,
        "rpm_start": 0.0, "rpm_end": 20000.0, "helix_deg": 18.0,
        "d_noz_mm": 6.6, "lbm_u_jet": 0.056, "res_x": 1920, "res_y": 1080,
        "samples_video": 128, "samples_hero": 512, "hero_only": True,
        "out_mp4": "getriebe_oelverteilung_3d_alu_test.mp4",
    },
    "video10s": {
        "bilder": 160, "schritte": 150, "fps": 16, "deg_per_frame": 2.25,
        "rpm_start": 20000.0, "rpm_end": 20000.0, "helix_deg": 0.0,
        "d_noz_mm": 7.4, "lbm_u_jet": 0.080, "res_x": 1920, "res_y": 1080,
        "samples_video": 128, "samples_hero": 512, "hero_only": False,
        "out_mp4": "getriebe_oelverteilung_3d_alu_10s_1080p.mp4",
    },
    "rampe15s": {
        "bilder": 180, "schritte": 130, "fps": 12, "deg_per_frame": 6.0,
        "rpm_start": 0.0, "rpm_end": 20000.0, "helix_deg": 18.0,
        "d_noz_mm": 6.6, "lbm_u_jet": 0.052, "res_x": 1920, "res_y": 1080,
        "samples_video": 96, "samples_hero": 512, "hero_only": False,
        "out_mp4": "getriebe_oelverteilung_3d_alu_15s_0_20krpm_1080p.mp4",
    },
    "rampe30s": {
        "bilder": 360, "schritte": 110, "fps": 12, "deg_per_frame": 6.0,
        "rpm_start": 0.0, "rpm_end": 20000.0, "helix_deg": 18.0,
        "d_noz_mm": 6.6, "lbm_u_jet": 0.048, "res_x": 1920, "res_y": 1080,
        "samples_video": 96, "samples_hero": 512, "hero_only": False,
        "out_mp4": "getriebe_oelverteilung_3d_alu_30s_0_20krpm_1080p.mp4",
    },
}


def main():
    ap = argparse.ArgumentParser(description="Echte 2-Stufen-Oelsimulation: FluidX3D -> VTK -> Blender 4 Cycles CUDA (Muse/PI-tauglich)")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--fx-dir", default=str(Path.home() / "fluidx3d_cae_getriebe3d"))
    ap.add_argument("--preset", choices=list(PRESETS.keys()), default="", help="Fertige Voreinstellung fuer lokale Agenten (test | video10s | rampe15s | rampe30s)")
    ap.add_argument("--bilder", type=int, default=160)
    ap.add_argument("--schritte", type=int, default=150)
    ap.add_argument("--fps", type=int, default=16)
    ap.add_argument("--deg-per-frame", type=float, default=4.5, help="Max. Traegerwinkel pro Frame bei Enddrehzahl [deg] (bei Rampe 0->20k mit 160 Frames: 4.5 -> exakt 360 deg!)")
    ap.add_argument("--rpm-start", type=float, default=0.0, help="Start-Sonnendrehzahl [1/min]")
    ap.add_argument("--rpm-end", type=float, default=20000.0, help="End-Sonnendrehzahl [1/min]")
    ap.add_argument("--helix-deg", type=float, default=18.0, help="Schraegungswinkel beta [deg] fuer axiale Oel-Pumpwirkung im CFD-Kraftfeld (0 = Geradverzahnung)")
    ap.add_argument("--d-noz-mm", type=float, default=6.6, help="Spritzduesen-Kerndurchmesser [mm] (>=6.4 fuer abrissfreie Dauerstrahlen)")
    ap.add_argument("--lbm-u-jet", type=float, default=0.056, help="LBM-Strahlgeschwindigkeit (kleiner = weniger Oelmenge)")
    ap.add_argument("--res-x", type=int, default=1920)
    ap.add_argument("--res-y", type=int, default=1080)
    ap.add_argument("--samples-video", type=int, default=128)
    ap.add_argument("--samples-hero", type=int, default=512)
    ap.add_argument("--out-mp4", default="", help="Optionaler Dateiname fuer das MP4 in charts/ (Default: getriebe_oelverteilung_3d_<style>.mp4)")
    ap.add_argument("--housing-style", choices=["alu", "glass"], default="alu", help="Gehaeuse-Optik: 'alu' (transparentes Aluminium) oder 'glass' (Plexiglas)")
    ap.add_argument("--hero-only", action="store_true", help="Nur schnelles Early-/Mid-/Hero-Kontrollbild rendern (vor dem Video-Lauf)")
    ap.add_argument("--skip-lbm", action="store_true")
    ap.add_argument("--skip-vtk", action="store_true")
    ap.add_argument("--nur-messwerte", action="store_true", help="Schneller GPU-Messlauf (~65 s): nur FluidX3D-Physik (v, S/V, Blasen, P_CFD, Q_saug) + 4-Panel-Plot, ohne VTK/Blender-Video")
    ap.add_argument("--nur-auswerten", action="store_true", help="Kein GPU-Lauf: nur bestehende kennwerte.json & Dateien pruefen und getriebe_oel_cfd3d_ergebnis.json schreiben")
    ap.add_argument("--kompakt", action="store_true", help="Kontextschutz fuer Muse/PI: leitet lange FluidX3D/Blender-Logs in lauf.log um und druckt nur kompaktes JSON + Gates")
    args = ap.parse_args()

    # Preset-Werte anwenden (explizit gesetzte CLI-Flags bleiben uebersteuerbar nicht noetig -> Preset setzt Default-Satz)
    if args.preset:
        p = PRESETS[args.preset]
        for k, v in p.items():
            setattr(args, k, v)

    proj = Path.home() / "cae_projekte" / args.projekt
    housing_stl_dir = proj / "cad_gehaeuse" / "stls"
    out_charts = proj / "charts"
    cfd_dir = proj / "cfd_getriebe_oel"
    raw_dir = cfd_dir / "raw"
    oil_stl_dir = cfd_dir / "oil_stls"
    fx_dir = Path(args.fx_dir)
    log_path = cfd_dir / "lauf.log"
    raw_dir.mkdir(parents=True, exist_ok=True)
    out_charts.mkdir(parents=True, exist_ok=True)
    out_mp4 = args.out_mp4 or f"getriebe_oelverteilung_3d_{args.housing_style}.mp4"

    if args.nur_auswerten:
        erg, erg_path = _write_cfd3d_ergebnis(raw_dir, out_charts, out_mp4, args, log_path)
        print(json.dumps(erg, indent=2, ensure_ascii=False))
        n_ok = sum(1 for v in erg["gates"].values() if v)
        print(f"MUSE_GATES: {n_ok}/{len(erg['gates'])} {'PASS' if erg['alle_gates_ok'] else 'FAIL'} -> {erg_path}")
        sys.exit(0 if erg["alle_gates_ok"] else 1)

    # Selbstschutz: Ollama im VRAM schlafen legen, falls ohne gpu_exklusiv.sh gestartet
    _ensure_gpu_free_from_ollama()

    cfg = {
        "nx": 256, "ny": 256, "nz": 72,
        "cell_mm": 1.25,
        "bx": -160.0, "by": -160.0, "bz": 214.0,
        "n_bilder": args.bilder, "schritte": args.schritte,
        "deg_per_frame": args.deg_per_frame,
        "rpm_start": args.rpm_start, "rpm_end": args.rpm_end,
        "helix_deg": args.helix_deg,
        "d_noz_mm": args.d_noz_mm, "lbm_u_jet": args.lbm_u_jet,
    }

    log_fh = open(log_path, "w", encoding="utf-8") if args.kompakt else None
    try:
        if not args.skip_lbm:
            for f in raw_dir.glob("phi_*.bin"):
                f.unlink()
            write_setup_cpp(fx_dir, raw_dir, cfg)
            print(f"[FX3D] Kompiliere & starte FluidX3D (Rampe {args.rpm_start:.0f}->{args.rpm_end:.0f} rpm, {args.bilder} Frames) ...", flush=True)
            _run_step(["bash", "make.sh"], cwd=str(fx_dir), log_fh=log_fh, label="FX3D_MAKE")
            _run_step([str(fx_dir / "bin" / "FluidX3D")], cwd=str(fx_dir / "bin"), log_fh=log_fh, label="FX3D_RUN")

        if not args.nur_messwerte:
            if not args.skip_vtk:
                n_oil = phi_to_vtk_stls(raw_dir, oil_stl_dir, cfg)
                if n_oil == 0:
                    raise RuntimeError("Keine VTK-Oel-STLs erzeugt!")

            bscript = cfd_dir / "render_fx3d_gearbox_blender.py"
            write_blender_script(bscript)
            print(f"[BLENDER] Rendere ({args.res_x}x{args.res_y} @ {args.samples_video} spp, {args.fps} fps, hero_only={args.hero_only}) ...", flush=True)
            _run_step([
                "blender", "-b", "-P", str(bscript), "--",
                str(housing_stl_dir), str(oil_stl_dir), str(out_charts),
                str(args.samples_video), str(args.samples_hero), args.housing_style,
                "1" if args.hero_only else "0",
                str(args.res_x), str(args.res_y), str(args.fps), str(args.deg_per_frame), out_mp4,
                str(args.rpm_start), str(args.rpm_end), str(args.helix_deg),
            ], log_fh=log_fh, label="BLENDER_RENDER")
    finally:
        if log_fh is not None:
            log_fh.close()

    erg, erg_path = _write_cfd3d_ergebnis(raw_dir, out_charts, out_mp4, args, log_path)
    n_ok = sum(1 for v in erg["gates"].values() if v)
    if args.kompakt:
        print(json.dumps(erg, indent=2, ensure_ascii=False))
    print(f"MUSE_GATES: {n_ok}/{len(erg['gates'])} {'PASS' if erg['alle_gates_ok'] else 'FAIL'} -> {erg_path}", flush=True)
    if not erg["alle_gates_ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
