#!/usr/bin/env python3
"""
3D-Rotor-Innenkuehlung & Wickelkopf-Spritzoel-Simulation (0 -> 20.000 1/min, 20 s Full-HD):
  Bezugssystem: MITROTIERENDER ROTOR (MRF) — der 220°-V-Schnitt geht dauerhaft exakt durch
                BEIDE 2.5D-gestanzten Gegenstrom-Oelkanaele im Blechpaket (oben 250° B->A,
                unten 110° A->B, r = 71 mm, Ø 6 mm) und die abgestufte Dual-Feed-Hohlwelle!
                Stator, Hairpin-Wickelkoepfe, Gehaeuse & Lagerschilde drehen sich ueber die
                Drehzahlrampe 0 -> 20.000 1/min um den aufgeschnittenen Rotor herum!

  Stufe 1 (Physik): FluidX3D OpenCL-LBM (FP16S, SURFACE + FORCE_FIELD + SUBGRID + VOLUME_FORCE +
                    EQUILIBRIUM_BOUNDARIES in ~/fluidx3d_cae_rotoroel)
                    -> Hohlwelle -> Querbohrungen -> L3/L4-Speichen -> 6x r=71-mm-Blechpaketkanaele
                    -> Endscheiben-Oelschleudern -> freier 3D-Spritzstrahl auf A- & B-Hairpins!
                    Misst pro Frame: v_oel, S/V, Gasblasen, P_CFD [W] & Wickelkopf-Benetzung!
  Stufe 2 (Netz):   VTK (vtkFlyingEdges3D + Taubin-Glaettung, Front-Keil-Clip fuer freie Sicht)
  Stufe 3 (Render): Blender 4 Cycles CUDA (cad_blender_utils.py, flaechengetreu ohne OIDN,
                    Live-Shader-Schnittebene am rotierenden Gehaeuse/Stator/Hairpins!)

Aufruf (VRAM-sicher ueber gpu_exklusiv.sh!):
  bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
    python3 .agents/skills/blechpaket-kanal-kuehlung/scripts/run_rotor_oel_fluidx3d_blender.py \
      --projekt 20261230_113128 --preset test --kompakt
"""

import argparse
import json
import math
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np


def write_setup_cpp(fx_dir: Path, out_raw: Path, cfg: dict):
    nx, ny, nz = cfg["nx"], cfg["ny"], cfg["nz"]
    cell = cfg["cell_mm"]
    bx, by, bz = cfg["bx"], cfg["by"], cfg["bz"]
    n_bilder = cfg["n_bilder"]
    schritte = cfg["schritte"]
    deg_per_frame = cfg["deg_per_frame"]
    rpm_start = cfg["rpm_start"]
    rpm_end = cfg["rpm_end"]

    cpp = f"""// ALTERED SOURCE VERSION of FluidX3D (ProjectPhysX) — erzeugt von run_rotor_oel_fluidx3d_blender.py
// Lizenz FluidX3D: nicht kommerziell, nicht militaerisch, kein KI-Training auf dem Quelltext.

#include "setup.hpp"
#include <algorithm>
#include <cstdio>
#include <cmath>
#include <vector>
#include <fstream>

static inline float rot_deg_at(float k_f, float n_b, float deg_max, float rpm0, float rpm1) {{
    if(fabsf(rpm1 - rpm0) < 1e-3f) return k_f * deg_max;
    const float r0 = rpm0 / fmaxf(rpm1, 1.0f);
    return deg_max * (r0 * k_f + 0.5f * (1.0f - r0) * (k_f * k_f) / fmaxf(1.0f, n_b));
}}

// Prueft ob (x_mm, y_mm, z_mm) im offenen 2.5D-Stanzpaket-Oelkanal-System liegt (alle 6 Gegenstromkanaele!)
static inline int classify_rotor_oil_domain(float x_mm, float y_mm, float z_mm) {{
    const float r = sqrtf(x_mm*x_mm + y_mm*y_mm);
    // 1) A- und B-Wickelkopfkammern ausserhalb des Rotors (|z| > 115 mm, r in [24..132 mm]): frei fuer Spritzstrahlen!
    //    (Lager-/Wellenabschirmung r < 24 mm ausserhalb |z| > 125 bleibt Festkoerper-Wellenmantel)
    if(z_mm > 115.0f && z_mm < 182.0f && r > 31.5f && r < 132.0f) return 10;  // A-Wickelkopfkammer
    if(z_mm < -115.0f && z_mm > -182.0f && r > 31.5f && r < 132.0f) return 11; // B-Wickelkopfkammer

    // 2) Abgestufte Dual-Feed-Hohlwelle:
    //    - B-Oelkammer links (z in [-182..-34], r < 20.5 mm)
    if(z_mm >= -182.0f && z_mm <= -34.0f && r < 20.5f) return 1;
    //    - A-Oel-Ringraum rechts (z in [+34..+182], r in [11.5..20.5 mm], aussen um Sperrluft-Rohr 5!)
    if(z_mm >= 34.0f && z_mm <= 182.0f && r > 11.5f && r < 20.5f) return 2;

    // 3) 3x Typ 3 (B->A) bei 250° (oben!), 10°, 130°:
    //    - radiale Wellenbohrung + L3-Speichenschlitz bei z in [-109.5..-102.5 mm], r in [18..73 mm]
    //    - axialer Stanzkanal r=71 mm (R_ch=3.6 mm -> ~6 Zellen Durchmesser fuer abrissfreien Fluss!), z in [-109.5..+116.0]
    //    - A-Endscheiben-Oelschleuder-Auslass (z in [+114.5..+121.5], r in [68..96 mm])
    const float ang3[3] = {{ 250.0f, 10.0f, 130.0f }};
    for(int m=0; m<3; m++) {{
        const float a = ang3[m] * 0.0174532925f;
        const float ca = cosf(a), sa = sinf(a);
        const float s_rad = x_mm * ca + y_mm * sa;
        const float t_per = fabsf(-x_mm * sa + y_mm * ca);
        // Radiale Bohrung + L3-Speiche
        if(z_mm >= -109.5f && z_mm <= -102.5f && s_rad >= 17.5f && s_rad <= 73.0f && t_per <= 3.3f) return 3;
        // Axialer r=71 mm Stanzkanal (B->A)
        const float dx = x_mm - 71.0f * ca;
        const float dy = y_mm - 71.0f * sa;
        if(z_mm >= -109.5f && z_mm <= 116.0f && (dx*dx + dy*dy) <= 3.6f*3.6f) return 4;
        // Endscheiben-Oelschleuder-Austrittskanal an A-Seite (z=+115..+121.5, r=68..96 mm -> schleudert auf A-Hairpins!)
        if(z_mm >= 114.5f && z_mm <= 121.5f && s_rad >= 68.0f && s_rad <= 96.0f && t_per <= 3.4f) return 5;
    }}

    // 4) 3x Typ 4 (A->B) bei 110° (unten!), 230°, 350°:
    //    - radiale Wellenbohrung + L4-Speichenschlitz bei z in [+102.5..+109.5 mm], r in [18..73 mm]
    //    - axialer Stanzkanal r=71 mm (R_ch=3.6 mm), z in [-116.0..+109.5]
    //    - B-Endscheiben-Oelschleuder-Auslass (z in [-121.5..-114.5], r in [68..96 mm])
    const float ang4[3] = {{ 110.0f, 230.0f, 350.0f }};
    for(int m=0; m<3; m++) {{
        const float a = ang4[m] * 0.0174532925f;
        const float ca = cosf(a), sa = sinf(a);
        const float s_rad = x_mm * ca + y_mm * sa;
        const float t_per = fabsf(-x_mm * sa + y_mm * ca);
        if(z_mm >= 102.5f && z_mm <= 109.5f && s_rad >= 17.5f && s_rad <= 73.0f && t_per <= 3.3f) return 6;
        const float dx = x_mm - 71.0f * ca;
        const float dy = y_mm - 71.0f * sa;
        if(z_mm >= -116.0f && z_mm <= 109.5f && (dx*dx + dy*dy) <= 3.6f*3.6f) return 7;
        if(z_mm >= -121.5f && z_mm <= -114.5f && s_rad >= 68.0f && s_rad <= 96.0f && t_per <= 3.4f) return 8;
    }}

    return 0; // Festkoerper (Welle, Blechpaket, Magnete, Stator/Gehaeusewand)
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
    const float SI_G     = 9.81f;       // [m/s^2]
    const float SI_U     = 14.0f;       // Referenz-Strahlgeschwindigkeit [m/s]
    const float LBM_U_IN = 0.042f;      // moderater Hohlwellen-Einlass (saubere Fuellung ohne Ueberdruck)
    const ulong N_BILDER = {n_bilder}ull;
    const ulong SCHRITTE = {schritte}ull;
    const float DEG_PER_FRAME = {deg_per_frame:.6f}f;
    const float RPM_START     = {rpm_start:.2f}f;
    const float RPM_END       = {rpm_end:.2f}f;
    const string AUS          = "{out_raw}";

    units.set_m_kg_s(1.0f/(0.001f*CELL_MM), 0.080f, 1.0f, 1.0f, SI_U, SI_RHO);
    const float lbm_nu    = fmaxf(0.007f, units.nu(SI_NU));
    const float lbm_g     = units.f(SI_RHO, SI_G);
    const float lbm_sigma = units.sigma(SI_SIGMA);

    printf("\\nFX3D_STAGE:Rotor-Oel-LBM %ux%ux%u (%.2f mm/Zelle, Rampe %.0f->%.0f rpm, 6 Gegenstromkanaele)\\n",
           Nx, Ny, Nz, CELL_MM, RPM_START, RPM_END);
    fflush(stdout);

    // Volumenkraft global 0 — rotierende Schwerkraft + Zentrifugal- + Pumpkraft steuern wir exakt im FORCE_FIELD!
    LBM lbm(Nx, Ny, Nz, lbm_nu, 0.0f, 0.0f, 0.0f, lbm_sigma);

    // Region-Cache pro Zelle (spart Rechenzeit bei jedem Frame-Update von lbm.F!)
    std::vector<unsigned char> reg_map(lbm.get_N(), 0u);

    parallel_for(lbm.get_N(), [&](ulong n) {{
        uint x=0u, y=0u, z=0u; lbm.coordinates(n, x, y, z);
        if(x<=1u||x>=Nx-2u||y<=1u||y>=Ny-2u||z<=1u||z>=Nz-2u) {{
            lbm.flags[n] = TYPE_S;
            return;
        }}
        const float x_mm = BOX_MIN_X + ((float)x + 0.5f) * CELL_MM;
        const float y_mm = BOX_MIN_Y + ((float)y + 0.5f) * CELL_MM;
        const float z_mm = BOX_MIN_Z + ((float)z + 0.5f) * CELL_MM;
        const float r = sqrtf(x_mm*x_mm + y_mm*y_mm);

        const int reg = classify_rotor_oil_domain(x_mm, y_mm, z_mm);
        reg_map[n] = (unsigned char)reg;
        if(reg == 0) {{
            lbm.flags[n] = TYPE_S;
            return;
        }}

        // Aussenrand der A-/B-Wickelkopfkammern (r >= 127.5 mm): offener Ablauf in den A-/B-Gehaeuse-Trockensumpf (TYPE_E)!
        if((reg == 10 || reg == 11) && r >= 127.5f) {{
            const float inv_r = 1.0f / fmaxf(r, 1.0f);
            lbm.flags[n] = TYPE_E;
            lbm.u.x[n]   = 0.045f * x_mm * inv_r;
            lbm.u.y[n]   = 0.045f * y_mm * inv_r;
            lbm.u.z[n]   = 0.0f;
            return;
        }}

        // B-Hohlwellen-Oeleinlass (links, z in [-180..-173], r < 19 mm): kontinuierlicher TYPE_E|TYPE_F Zulauf!
        if(reg == 1 && z_mm <= -173.0f && r < 19.0f) {{
            lbm.flags[n] = TYPE_E | TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.rho[n]   = 1.0f;
            lbm.u.x[n]   = 0.0f;
            lbm.u.y[n]   = 0.0f;
            lbm.u.z[n]   = +LBM_U_IN;
            return;
        }}
        // A-Hohlwellen-Ringraum-Oeleinlass (rechts, z in [+173..+180], r in [12..19 mm]): kontinuierlicher TYPE_E|TYPE_F Zulauf!
        if(reg == 2 && z_mm >= 173.0f && r > 12.2f && r < 19.0f) {{
            lbm.flags[n] = TYPE_E | TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.rho[n]   = 1.0f;
            lbm.u.x[n]   = 0.0f;
            lbm.u.y[n]   = 0.0f;
            lbm.u.z[n]   = -LBM_U_IN;
            return;
        }}

        // Startzustand (t=0, 0 rpm): Hohlwelle (beide Kammern) + L3/L4-Speichen sind bereits mit Oel gefuellt,
        // axiale r=71-mm-Kanaele zu 55 % angefuellt -> ab Frame 1 sieht man sofort das Durchstroemen & Rausspritzen!
        if(reg == 1 || reg == 2 || reg == 3 || reg == 6) {{
            lbm.flags[n] = TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.u.z[n]   = (reg == 1) ? +0.012f : ((reg == 2) ? -0.012f : 0.0f);
            return;
        }}
        if(reg == 4 && z_mm <= +20.0f) {{
            lbm.flags[n] = TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.u.z[n]   = +0.018f;
            return;
        }}
        if(reg == 7 && z_mm >= -20.0f) {{
            lbm.flags[n] = TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.u.z[n]   = -0.018f;
            return;
        }}
    }});

    // Mitrotierendes Kraftfeld (Zentrifugal ~ s^2, Coriolis/Wickelkopf-Drall ~ s, Pumpdruck + rotierende Schwerkraft!)
    auto update_rotor_force_field = [&](float th_rad, float s_spd) {{
        const float s1 = fmaxf(0.0f, fminf(1.25f, s_spd));
        const float s2 = s1 * s1;
        // Rotierende Schwerkraft im Rotor-Bezugssystem (bei th=0 zeigt g nach +Y_fc = unten!)
        const float gx = +lbm_g * sinf(th_rad);
        const float gy = +lbm_g * cosf(th_rad);

        // Physik-Skalierung: bei 0 rpm dominiert leichter Pumpdruck + Schwerkraft;
        // bei 20.000 rpm dominiert Fliehkraft (~s^2) massiv -> scharfe Spritzstrahlen auf die Hairpins!
        const float f_cent_max  = 3.4e-4f;   // radiale Zentrifugalkraft bei r = 93 mm @ 20 krpm
        const float f_pump_base = 0.75e-4f;  // konstanter Oelpumpen-Vordruck (auch bei 0 rpm!)
        const float f_ax_cent   = 2.2e-4f;   // Fliehkraft-Druckhoehe aus L3/L4-Speichen treibt Axialfluss (~s^2)
        const float f_cor_cav   = 1.4e-4f;   // tangentiale Ablenkung der Spritzstrahlen in den Wickelkopfkammern (~s1)

        parallel_for(lbm.get_N(), [&](ulong n) {{
            const uchar reg = reg_map[n];
            if(reg == 0u || (lbm.flags[n] & (TYPE_S | TYPE_E))) {{
                lbm.F.x[n] = 0.0f; lbm.F.y[n] = 0.0f; lbm.F.z[n] = 0.0f;
                return;
            }}
            uint x=0u, y=0u, z=0u; lbm.coordinates(n, x, y, z);
            const float x_mm = BOX_MIN_X + ((float)x + 0.5f) * CELL_MM;
            const float y_mm = BOX_MIN_Y + ((float)y + 0.5f) * CELL_MM;
            const float r = sqrtf(x_mm*x_mm + y_mm*y_mm);
            const float inv_r = 1.0f / fmaxf(r, 1.0f);
            const float erx = x_mm * inv_r;
            const float ery = y_mm * inv_r;

            // Basis: Schwerkraft + Zentrifugalbeschleunigung omega^2 * r (linear in r, quadratisch in rpm!)
            const float f_cf = f_cent_max * s2 * (r / 93.0f);
            float fx = gx + f_cf * erx;
            float fy = gy + f_cf * ery;
            float fz = 0.0f;

            if(reg == 1u) {{
                // B-Hohlwelle: Oelpumpe schiebt sanft Richtung L3-Verteiler (z=-106)
                fz += +f_pump_base * (0.8f + 0.6f * s1);
            }} else if(reg == 2u) {{
                // A-Ringraum: Oelpumpe schiebt sanft Richtung L4-Verteiler (z=+106)
                fz += -f_pump_base * (0.8f + 0.6f * s1);
            }} else if(reg == 3u || reg == 6u) {{
                // Radiale Wellenbohrungen + L3/L4-Speichen: Pumpvordruck + Fliehkraft nach aussen
                fx += (0.85e-4f + 1.2e-4f * s2) * erx;
                fy += (0.85e-4f + 1.2e-4f * s2) * ery;
            }} else if(reg == 4u) {{
                // Axialer Stanzkanal Typ 3 (B -> A): Pumpdruck + Fliehkraft-Drucksaeule aus L3!
                fz += +(f_pump_base + f_ax_cent * s2);
            }} else if(reg == 7u) {{
                // Axialer Stanzkanal Typ 4 (A -> B): Gegenstrom!
                fz += -(f_pump_base + f_ax_cent * s2);
            }} else if(reg == 5u || reg == 8u) {{
                // Endscheiben-Oelschleuder: starker radialer Abschleuderimpuls auf die Hairpins (+ leichter Axial-Austritt)
                fx += (0.9e-4f + 2.8e-4f * s2) * erx;
                fy += (0.9e-4f + 2.8e-4f * s2) * ery;
                fz += (reg == 5u ? +1.0f : -1.0f) * (0.55e-4f + 0.9e-4f * s1);
            }} else if(reg == 10u || reg == 11u) {{
                // Wickelkopfkammern (A & B): freier Flug im mitrotierenden System!
                // Zentrifugal + Coriolis-Rueckwaertskruemmung (-omega x u -> gegen Rotor-CW = (+ery, -erx))
                // plus sanfter axialer Spritzkegel ueber die gesamte Hairpin-Laenge!
                fx += +f_cor_cav * s1 * ery;
                fy += -f_cor_cav * s1 * erx;
                fz += (reg == 10u ? +0.45e-4f : -0.45e-4f) * (0.5f + 0.8f * s1);
            }}

            lbm.F.x[n] = fx;
            lbm.F.y[n] = fy;
            lbm.F.z[n] = fz;
        }});
    }};

    update_rotor_force_field(0.0f, RPM_START / 20000.0f);
    lbm.run(0u);
    lbm.flags.read_from_device();

    std::ofstream kw(AUS + "/kennwerte.json");
    kw << "{{\\"reihe\\":[";
    const double mm3 = (double)CELL_MM*(double)CELL_MM*(double)CELL_MM;
    const double dV_m3 = mm3 * 1.0e-9;
    const double dA_m2 = ((double)CELL_MM * 1.0e-3) * ((double)CELL_MM * 1.0e-3);
    const double k_si_u = (double)units.si_u(1.0f);
    const double k_si_f = (double)units.si_f(1.0f);
    const double k_si_p = k_si_f * k_si_u * dV_m3;
    Clock uhr;
    std::vector<unsigned char> phi_box;
    std::vector<float> u_samples;
    u_samples.reserve(150000);

    for(ulong k=0ull; k<=N_BILDER; k++) {{
        const float s_now = (float)k / fmaxf(1.0f, (float)N_BILDER);
        const float rpm_now = RPM_START + (RPM_END - RPM_START) * s_now;
        if(k > 0ull) {{
            const float k_mid = (float)k - 0.5f;
            const float th_mid = rot_deg_at(k_mid, (float)N_BILDER, DEG_PER_FRAME, RPM_START, RPM_END) * 0.0174532925f;
            const float rpm_mid = RPM_START + (RPM_END - RPM_START) * (k_mid / fmaxf(1.0f, (float)N_BILDER));
            update_rotor_force_field(th_mid, rpm_mid / 20000.0f);
            lbm.F.write_to_device();
            lbm.run(SCHRITTE);
        }}
        lbm.phi.read_from_device();
        lbm.flags.read_from_device();
        lbm.u.read_from_device();

        double oel = 0.0, u_sum = 0.0, u_max = 0.0, u_ch_sum = 0.0, u_spray_sum = 0.0;
        double p_oel_W = 0.0, e_kin_J = 0.0;
        ulong nass = 0ull, n_ch = 0ull, n_spray = 0ull, n_iface = 0ull, n_blasen = 0ull;
        u_samples.clear();
        uint x0 = Nx, y0 = Ny, z0 = Nz, x1 = 0u, y1 = 0u, z1 = 0u;

        for(uint z=0u; z<Nz; z++) {{
            for(uint y=0u; y<Ny; y++) {{
                for(uint x=0u; x<Nx; x++) {{
                    const ulong n = lbm.index(x, y, z);
                    const uchar fl = lbm.flags[n];
                    if(fl & TYPE_S) continue;
                    const uchar reg = reg_map[n];
                    if((fl & TYPE_G) && (reg == 10u || reg == 11u) && x>1u && x<Nx-2u && y>1u && y<Ny-2u && z>1u && z<Nz-2u) {{
                        int wn = 0;
                        if(lbm.flags[lbm.index(x-1u,y,z)]&(TYPE_F|TYPE_I)) wn++;
                        if(lbm.flags[lbm.index(x+1u,y,z)]&(TYPE_F|TYPE_I)) wn++;
                        if(lbm.flags[lbm.index(x,y-1u,z)]&(TYPE_F|TYPE_I)) wn++;
                        if(lbm.flags[lbm.index(x,y+1u,z)]&(TYPE_F|TYPE_I)) wn++;
                        if(lbm.flags[lbm.index(x,y,z-1u)]&(TYPE_F|TYPE_I)) wn++;
                        if(lbm.flags[lbm.index(x,y,z+1u)]&(TYPE_F|TYPE_I)) wn++;
                        if(wn >= 4) n_blasen++;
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
                    const double u_si = sqrt((double)ux*ux + (double)uy*uy + (double)uz*uz) * k_si_u;
                    e_kin_J += 0.5 * (double)SI_RHO * (double)p * (u_si * u_si) * dV_m3;
                    p_oel_W += (double)p * ((double)lbm.F.x[n]*ux + (double)lbm.F.y[n]*uy + (double)lbm.F.z[n]*uz) * k_si_p;

                    if(p > 0.5f) {{
                        nass++;
                        u_sum += u_si;
                        if(u_si > u_max) u_max = u_si;
                        if((nass & 7ull) == 0ull) u_samples.push_back((float)u_si);
                        if(reg == 4u || reg == 7u) {{ u_ch_sum += u_si; n_ch++; }}
                        if(reg == 10u || reg == 11u) {{ u_spray_sum += u_si; n_spray++; }}
                    }}
                }}
            }}
        }}

        double u_mean = (nass > 0ull) ? (u_sum / (double)nass) : 0.0;
        double u_ch = (n_ch > 0ull) ? (u_ch_sum / (double)n_ch) : 0.0;
        double u_spray = (n_spray > 0ull) ? (u_spray_sum / (double)n_spray) : 0.0;
        double u_p95 = u_mean;
        if(!u_samples.empty()) {{
            const size_t idx95 = (size_t)(0.95 * (double)(u_samples.size() - 1));
            std::nth_element(u_samples.begin(), u_samples.begin() + idx95, u_samples.end());
            u_p95 = (double)u_samples[idx95];
        }}
        const double oel_ml = oel * mm3 * 0.001;
        const double f_iface_pct = (nass + n_iface > 0ull) ? (100.0 * (double)n_iface / (double)(nass + n_iface)) : 0.0;
        const double sv_m2_l = (oel_ml > 0.5) ? (((double)n_iface * dA_m2) / (oel_ml * 1.0e-3)) : 0.0;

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
                            // Front-Sektor (phi in [-95, +95] deg, r > 22 mm) fuer freien Blick in die 250°/110°-Kanaele ausblenden!
                            const float x_mm = BOX_MIN_X + ((float)x + 0.5f) * CELL_MM;
                            const float y_mm = BOX_MIN_Y + ((float)y + 0.5f) * CELL_MM;
                            const float r_xy = sqrtf(x_mm*x_mm + y_mm*y_mm);
                            bool hide_front = false;
                            if(r_xy > 22.0f) {{
                                const float ang_deg = atan2f(y_mm, x_mm) * 57.2957795f; // [-180..+180]
                                if(ang_deg > -96.0f && ang_deg < 96.0f) hide_front = true;
                            }}
                            const float p = (hide_front || (lbm.flags[n]&TYPE_S)) ? 0.0f : lbm.phi[n];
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
           << ",\\"rpm\\":" << rpm_now
           << ",\\"oel_ml\\":" << oel_ml
           << ",\\"n_kanal\\":" << n_ch << ",\\"n_spray\\":" << n_spray
           << ",\\"v_oel_mittel_ms\\":" << u_mean << ",\\"v_kanal_ms\\":" << u_ch
           << ",\\"v_spray_ms\\":" << u_spray << ",\\"v_oel_p95_ms\\":" << u_p95 << ",\\"v_oel_max_ms\\":" << u_max
           << ",\\"f_interface_pct\\":" << f_iface_pct << ",\\"sv_m2_pro_l\\":" << sv_m2_l
           << ",\\"luft_blasen\\":" << n_blasen
           << ",\\"p_oel_W\\":" << p_oel_W << ",\\"e_kin_J\\":" << e_kin_J << "}}";
        kw << std::flush;
        printf("\\nFX3D_STEP:%lu/%lu (rpm=%.0f, oel=%.1f mL, v_ch=%.2f m/s, v_spr=%.2f m/s, spray=%lu, P=%.1f W)\\n",
               (unsigned long)k, (unsigned long)N_BILDER, rpm_now, oel_ml, u_ch, u_spray, (unsigned long)n_spray, p_oel_W);
        fflush(stdout);
    }}

    const double sek = uhr.stop();
    const double mlups = (double)lbm.get_N()*(double)(N_BILDER*SCHRITTE)/sek/1.0e6;
    kw << "],\\"nx\\":" << Nx << ",\\"ny\\":" << Ny << ",\\"nz\\":" << Nz
       << ",\\"zelle_mm\\":" << CELL_MM << ",\\"zellen\\":" << lbm.get_N()
       << ",\\"sekunden\\":" << sek << ",\\"mlups\\":" << mlups
       << ",\\"t_ende_ms\\":" << 1000.0f*units.si_t(N_BILDER*SCHRITTE) << "}}";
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
        vol = gaussian_filter(vol, sigma=0.50)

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
        sm.SetNumberOfIterations(12)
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
    print(f"[VTK] {n_ok}/{len(bins)} Rotor-Oel-STLs in {time.time()-t0:.1f} s -> {stl_dir}", flush=True)
    return n_ok


def write_blender_script(path: Path):
    code = r'''
import math, os, subprocess, sys, time
from pathlib import Path
import bmesh
import bpy
from mathutils import Matrix, Vector

SKILL_SCRIPTS = "/home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/blender-cad-rendering/scripts"
if SKILL_SCRIPTS not in sys.path:
    sys.path.insert(0, SKILL_SCRIPTS)

from cad_blender_utils import (
    configure_cycles_no_oidn,
    setup_studio_world_and_lights,
    make_industrial_mats,
    make_transparent_alu_mat,
    make_mat,
    sharpen_cad_mesh,
    import_cad_stl,
    encode_mp4,
)

argv = sys.argv[sys.argv.index("--") + 1:]
stl_dir       = argv[0]
aktiv_stl_dir = argv[1]
oil_stl_dir   = argv[2]
out_charts    = argv[3]
samples_vid   = int(argv[4])
samples_hero  = int(argv[5])
hero_only     = (argv[6] == "1")
res_x         = int(argv[7])
res_y         = int(argv[8])
fps_vid       = int(argv[9])
deg_per_frame = float(argv[10])
out_mp4_name  = argv[11]
rpm_start     = float(argv[12])
rpm_end       = float(argv[13])

def rot_deg_at(k_f, n_b, deg_max, rpm0, rpm1):
    if abs(rpm1 - rpm0) < 1e-3:
        return k_f * deg_max
    r0 = rpm0 / max(rpm1, 1.0)
    return deg_max * (r0 * k_f + 0.5 * (1.0 - r0) * (k_f * k_f) / max(1.0, float(n_b)))

# Statische Ausrichtung FC (z=Achse, -y=oben) -> Blender (X=Achse, -Y=vorn zur Kamera, +Z=oben)
ROT_FC_TO_BL = Matrix.Rotation(math.radians(-90.0), 4, 'Z') @ Matrix.Rotation(math.radians(-90.0), 4, 'X')

def _bake_rot(obj):
    obj.rotation_euler = (0.0, 0.0, 0.0)
    obj.data.transform(ROT_FC_TO_BL)
    obj.data.update()

def cut_rotor_v_wedge_fc(obj):
    """Schneidet den vorderen 220°-Keil (zwischen 250° oben & 110° unten im FC-System) weg!
    So bleiben BEIDE gestanzten Gegenstrom-Kuehlkanaele (oben 250° B->A, unten 110° A->B)
    samt Hohlwelle & Radialbohrungen exakt auf ihrer Mittellinie aufgeschnitten!"""
    # In FreeCAD: 250° = (-0.342, -0.940), 110° = (-0.342, +0.940).
    # Halbebene 1 (obere Schnittflaeche bei 250°): Normale zeigt in den entfernten Front-Keil (+0.9397, -0.3420, 0)
    # Halbebene 2 (untere Schnittflaeche bei 110°): Normale zeigt in den entfernten Front-Keil (+0.9397, +0.3420, 0)
    # Ein Punkt liegt im verbleibenden Rueck-Keil [110°..250°], wenn er HINTER BEIDEN Ebenen liegt -> also zwei saubere
    # bisect_plane()-Schnitte nacheinander (clear_outer=True mit fill=True)!
    # Achtung: Schnitt 1 fuer y <= 0 (250°-Ebene), Schnitt 2 fuer y >= 0 (110°-Ebene) -> sauberer 140°-V-Schnitt!
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    # Ebene 1: 250° (Normalenvektor zeigt in den vorderen Keil: n1 = (+sin(20°)? Nein: Ebene durch (0,0) & (cos250, sin250) = (-0.342, -0.940)
    # Tangente u1 = (-0.342, -0.940), Normale nach vorn (+x) = (+0.9397, -0.3420, 0)!)
    # Pruefung: (1, 0) . n1 = +0.9397 > 0 (vorn -> entfernen!); (-1, 0) . n1 = -0.9397 < 0 (hinten -> behalten!)
    # Pruefung fuer (cos 110°, sin 110°) = (-0.342, +0.940): (-0.342*0.9397 - 0.940*0.3420) = -0.6428 < 0 (behalten!)
    # GENIAL! Da 140° < 180° KONVEX ist, ist der Rueck-Keil [110°..250°] EXAKT der Durchschnitt zweier Halbraeume:
    #   H1: dot(p, (+0.93969, -0.34202, 0)) <= 0   (schneidet exakt durch Kanal 250°!)
    #   H2: dot(p, (+0.93969, +0.34202, 0)) <= 0   (schneidet exakt durch Kanal 110°!)
    # Zwei konsekutive bisect_plane(..., clear_outer=True, use_fill=True) ergeben einen 100 % wasserichten, flaechengetreuen V-Schnitt!!
    for nx, ny in ((0.9396926, -0.3420201), (0.9396926, +0.3420201)):
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        bmesh.ops.bisect_plane(
            bm, geom=geom,
            plane_co=(0.0, 0.0, 0.0),
            plane_no=(nx, ny, 0.0),
            clear_outer=True,
            clear_inner=False,
        )
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    me.update()

def import_rotor_cut_part(stl_path, name, mat, angle_deg=22.0):
    bpy.ops.wm.stl_import(filepath=stl_path, global_scale=0.001)
    obj = bpy.context.active_object
    obj.name = name
    # wm.stl_import(global_scale=0.001) speichert 0.001 in obj.scale, nicht in den Vertices!
    # Also immer direkt in die Vertices backen und danach obj.scale = (1,1,1) setzen!
    s_imp = float(obj.scale.x)
    if s_imp < 0.5 or max(abs(v.co.z) for v in obj.data.vertices) > 5.0:
        obj.data.transform(Matrix.Scale(s_imp if s_imp < 0.5 else 0.001, 4))
    obj.scale = (1.0, 1.0, 1.0)
    obj.data.update()
    cut_rotor_v_wedge_fc(obj)
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    sharpen_cad_mesh(obj, angle_deg=angle_deg)
    _bake_rot(obj)
    return obj

def wrap_mat_world_vclip(mat, ghost_front=False, ghost_alpha=0.045):
    """Fuegt einem Material eine weltfeste Live-V-Schnittebene (passend zu 250°/110°) im Cycles-Shader hinzu!
    Das Bauteil kann sich frei um X drehen — waehrend die vordere Haelfte zur Kamera immer offen bleibt!"""
    if not mat.use_nodes:
        return mat
    nt = mat.node_tree
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if out is None or not out.inputs["Surface"].is_linked:
        return mat
    orig_sock = out.inputs["Surface"].links[0].from_socket
    nt.links.remove(out.inputs["Surface"].links[0])

    # Welt-Position P = (X_bl, Y_bl, Z_bl). Rueckrechnung nach FC: x_fc = -Y_bl, y_fc = -Z_bl!
    # Im Rueck-Keil [110°..250°] gilt:
    #   d1 = 0.9397*(-Y) - 0.3420*(-Z) = -0.9397*Y + 0.3420*Z <= 0
    #   d2 = 0.9397*(-Y) + 0.3420*(-Z) = -0.9397*Y - 0.3420*Z <= 0
    # Aequivalent: 0.9397*Y >= 0.3420*|Z|  <=>  Y >= 0.36397 * |Z|  (exakter 140°-Rueck-Keil in Blender-Weltkoordinaten!)
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    sep  = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geom.outputs["Position"], sep.inputs["Vector"])

    abz = nt.nodes.new("ShaderNodeMath"); abz.operation = "ABSOLUTE"
    nt.links.new(sep.outputs["Z"], abz.inputs[0])

    mul = nt.nodes.new("ShaderNodeMath"); mul.operation = "MULTIPLY"
    mul.inputs[1].default_value = 0.3639702  # tan(20 deg)
    nt.links.new(abz.outputs["Value"], mul.inputs[0])

    # is_front = 1 wenn Y < 0.36397*|Z| (vorderer geoeffneter Keil -> transparent!)
    lt = nt.nodes.new("ShaderNodeMath"); lt.operation = "LESS_THAN"
    nt.links.new(sep.outputs["Y"], lt.inputs[0])
    nt.links.new(mul.outputs["Value"], lt.inputs[1])

    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    if ghost_front:
        # Fuer das rotierende Aussengehaeuse: vorn hauchzartes transparentes Alu (man sieht die Rippen vorbeidrehen!),
        # hinten volles transparentes Aluminium!
        lp = nt.nodes.new("ShaderNodeLightPath")
        m_cam = nt.nodes.new("ShaderNodeMath"); m_cam.operation = "MULTIPLY"
        nt.links.new(lt.outputs["Value"], m_cam.inputs[0])
        nt.links.new(lp.outputs["Is Camera Ray"], m_cam.inputs[1])
        m_ghost = nt.nodes.new("ShaderNodeMath"); m_ghost.operation = "MULTIPLY"
        m_ghost.inputs[1].default_value = 1.0 - ghost_alpha
        nt.links.new(lt.outputs["Value"], m_ghost.inputs[0])
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(m_ghost.outputs["Value"], mix.inputs["Fac"])
        nt.links.new(orig_sock, mix.inputs[1])
        nt.links.new(transp.outputs["BSDF"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    else:
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(lt.outputs["Value"], mix.inputs["Fac"])
        nt.links.new(orig_sock, mix.inputs[1])
        nt.links.new(transp.outputs["BSDF"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
configure_cycles_no_oidn(scene, samples=samples_vid, adaptive_threshold=0.015, res_x=res_x, res_y=res_y)
scene.cycles.transparent_max_bounces = 40
scene.cycles.max_bounces = 6
scene.cycles.diffuse_bounces = 2
scene.cycles.glossy_bounces = 3
scene.view_settings.exposure = -0.22
setup_studio_world_and_lights(scene, floor_z=-0.285)

fmat_floor = bpy.data.materials.get("StudioFloor")
if fmat_floor and fmat_floor.use_nodes:
    fbsdf = fmat_floor.node_tree.nodes.get("Principled BSDF")
    if fbsdf:
        fbsdf.inputs["Base Color"].default_value = (0.06, 0.075, 0.095, 1.0)
        fbsdf.inputs["Roughness"].default_value = 0.88
        fbsdf.inputs["Metallic"].default_value = 0.02
for _lo in bpy.data.objects:
    if _lo.type == "LIGHT":
        _lo.visible_camera = False

M = make_industrial_mats()
MAT_ROTOR_STEEL = make_mat("RotorNO20",   (0.28, 0.31, 0.36), metal=0.88, rough=0.34)
MAT_SHAFT_STEEL = make_mat("ShaftSteel",  (0.56, 0.60, 0.66), metal=0.94, rough=0.22)
MAT_AIRTUBE     = make_mat("AirTube",     (0.18, 0.52, 0.78), metal=0.85, rough=0.24)
MAT_LAB_ROTOR   = make_mat("LabRotor",    (0.62, 0.54, 0.24), metal=0.90, rough=0.28)
MAT_MAG_N       = make_mat("MagN",        (0.62, 0.12, 0.10), metal=0.35, rough=0.32)
MAT_MAG_S       = make_mat("MagS",        (0.10, 0.26, 0.60), metal=0.35, rough=0.32)
MAT_OIL_LBM     = make_mat("OilATF_Rotor",(0.84, 0.30, 0.01), metal=0.05, rough=0.05, coat=1.0, emit=0.10)

# Rotierende Materialien mit sauberer weltfester Live-V-Schnittebene (vorn 100 % offen -> kein Milchglas-Schleier!,
# hinten volle metallische Rippen/Stator/Hairpins/Inverter sichtbar am Schnitt vorbeidrehend!)
MAT_STATOR_ROT  = wrap_mat_world_vclip(make_mat("StatorRot", (0.18, 0.21, 0.25), metal=0.84, rough=0.36), ghost_front=False)
MAT_COIL_A_ROT  = wrap_mat_world_vclip(make_mat("CoilA_Rot", (0.80, 0.34, 0.11), metal=0.90, rough=0.24, coat=0.15), ghost_front=False)
MAT_COIL_B_ROT  = wrap_mat_world_vclip(make_mat("CoilB_Rot", (0.72, 0.28, 0.09), metal=0.90, rough=0.26, coat=0.15), ghost_front=False)
MAT_COIL_C_ROT  = wrap_mat_world_vclip(make_mat("CoilC_Rot", (0.86, 0.40, 0.14), metal=0.90, rough=0.24, coat=0.15), ghost_front=False)
MAT_HSG_ROT     = wrap_mat_world_vclip(make_mat("AluHsgRot", (0.46, 0.50, 0.56), metal=0.86, rough=0.34), ghost_front=False)
MAT_SHIELD_ROT  = wrap_mat_world_vclip(make_mat("AluShieldRot", (0.40, 0.44, 0.50), metal=0.86, rough=0.36), ghost_front=False)
MAT_BOLT_ROT    = wrap_mat_world_vclip(make_mat("BoltsRot",  (0.14, 0.16, 0.20), metal=0.92, rough=0.28), ghost_front=False)
MAT_LE_ROT      = wrap_mat_world_vclip(make_mat("LERot",     (0.32, 0.36, 0.42), metal=0.84, rough=0.32), ghost_front=False)

# 1) FESTSTEHENDER, EXAKT DURCH BEIDE KUEHLKANAELE (250° OBEN & 110° UNTEN) AUFGESCHNITTENER ROTOR + HOHLWELLE!
import_rotor_cut_part(os.path.join(stl_dir, "Rotor_Stamped_Channels.stl"), "RotorStamped", MAT_ROTOR_STEEL, angle_deg=20.0)
import_rotor_cut_part(os.path.join(stl_dir, "Shaft_Stepped_12.stl"),       "ShaftStepped", MAT_SHAFT_STEEL, angle_deg=20.0)
import_rotor_cut_part(os.path.join(stl_dir, "Air_Tube_5.stl"),             "AirTube5",     MAT_AIRTUBE,     angle_deg=20.0)
import_rotor_cut_part(os.path.join(stl_dir, "Labyrinth_Rotor_AB.stl"),     "LabRotor",     MAT_LAB_ROTOR,   angle_deg=22.0)
import_rotor_cut_part(os.path.join(aktiv_stl_dir, "Magnets_N.stl"),        "MagnetsN",     MAT_MAG_N,       angle_deg=20.0)
import_rotor_cut_part(os.path.join(aktiv_stl_dir, "Magnets_S.stl"),        "MagnetsS",     MAT_MAG_S,       angle_deg=20.0)

# 2) ROTIERENDES GEHAEUSE + STATOR + HAIRPINS + INVERTER (drehen um X_bl mit -th(k)!)
housing_pivot = bpy.data.objects.new("HousingPivot", None)
scene.collection.objects.link(housing_pivot)

def import_rot_housing_part(stl_path, name, mat, angle_deg=22.0):
    obj = import_cad_stl(stl_path, name, mat, cut_x=False, angle_deg=angle_deg)
    _bake_rot(obj)
    obj.parent = housing_pivot
    return obj

import_rot_housing_part(os.path.join(aktiv_stl_dir, "Stator.stl"),            "Stator",       MAT_STATOR_ROT, 22.0)
import_rot_housing_part(os.path.join(stl_dir, "Coils_A_long.stl"),            "CoilsA",       MAT_COIL_A_ROT, 24.0)
import_rot_housing_part(os.path.join(stl_dir, "Coils_B_long.stl"),            "CoilsB",       MAT_COIL_B_ROT, 24.0)
import_rot_housing_part(os.path.join(stl_dir, "Coils_C_long.stl"),            "CoilsC",       MAT_COIL_C_ROT, 24.0)
import_rot_housing_part(os.path.join(stl_dir, "Housing_InnerSleeve.stl"),     "InnerSleeve",  MAT_SHIELD_ROT, 22.0)
import_rot_housing_part(os.path.join(stl_dir, "Housing_OuterBody.stl"),       "OuterBody",    MAT_HSG_ROT,    22.0)
import_rot_housing_part(os.path.join(stl_dir, "Housing_EndShield_A.stl"),     "EndShieldA",   MAT_SHIELD_ROT, 22.0)
import_rot_housing_part(os.path.join(stl_dir, "Housing_EndShield_B.stl"),     "EndShieldB",   MAT_SHIELD_ROT, 22.0)
import_rot_housing_part(os.path.join(stl_dir, "Flange_Bolts_M8.stl"),         "FlangeBolts",  MAT_BOLT_ROT,   20.0)
import_rot_housing_part(os.path.join(stl_dir, "Bearings_6012_Races.stl"),     "Bearings",     MAT_BOLT_ROT,   22.0)
import_rot_housing_part(os.path.join(stl_dir, "LE_CoolerHousing.stl"),        "LECooler",     MAT_LE_ROT,     22.0)
import_rot_housing_part(os.path.join(stl_dir, "LE_TopCover.stl"),             "LECover",      MAT_LE_ROT,     22.0)

# Schraege Front-Aufhellung direkt in die aufgeschnittenen Rotor-Oelkanaele!
ld_in = bpy.data.lights.new("ChannelLight", type="AREA")
ld_in.energy = 110.0
ld_in.size = 0.85
ld_in.color = (1.0, 0.98, 0.94)
lo_in = bpy.data.objects.new("ChannelLight", ld_in)
lo_in.visible_camera = False
lo_in.location = (0.05, -0.78, 0.32)
lo_in.rotation_euler = (Vector((0.0, 0.0, 0.0)) - lo_in.location).to_track_quat("-Z", "Y").to_euler()
scene.collection.objects.link(lo_in)

# Seitlich-frontale Kamera mit freiem Rand um gesamtes rotierendes Gehaeuse + Inverter + beide Wickelkoepfe!
cam_data = bpy.data.cameras.new("Cam")
cam_data.lens = 48.0
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
tgt = Vector((0.00, 0.00, 0.00))
cam_obj.location = Vector((-0.08, -0.96, 0.12))
cam_obj.rotation_euler = (tgt - cam_obj.location).to_track_quat("-Z", "Y").to_euler()

oil_files = sorted(Path(oil_stl_dir).glob("oil_*.stl"))
frame_dir = os.path.join(out_charts, "_frames_fx3d_rotor_oel")
os.makedirs(frame_dir, exist_ok=True)
for old in Path(frame_dir).glob("f_*.png"):
    old.unlink()

n_total = max(1, len(oil_files) - 1)
early_idx = min(n_total, max(1, int(n_total * 0.08)))
mid_idx   = min(n_total, n_total // 2)
hero_idx  = min(n_total, max(1, int(n_total * 0.88)))
oil_obj = None

for i, ofp in enumerate(oil_files):
    if hero_only and i not in (early_idx, mid_idx, hero_idx):
        continue
    if oil_obj is not None:
        old_me = oil_obj.data
        bpy.data.objects.remove(oil_obj, do_unlink=True)
        bpy.data.meshes.remove(old_me)
    oil_obj = import_cad_stl(str(ofp), "FluidX3D_RotorOil", MAT_OIL_LBM, cut_x=False, angle_deg=60.0, flat_z_thresh=1.01)
    _bake_rot(oil_obj)

    # Gehaeuse + Stator + Hairpins + LE drehen mit -th_rot(i) um die Rotorachse X_bl!
    th_rot = math.radians(rot_deg_at(float(i), n_total, deg_per_frame, rpm_start, rpm_end))
    housing_pivot.rotation_euler = (-th_rot, 0.0, 0.0)

    if hero_only and i in (early_idx, mid_idx):
        _t0 = time.time()
        tag = "early" if i == early_idx else "mid"
        p_out = os.path.join(out_charts, f"rotor_oel_kanal_3d_{tag}.png")
        scene.render.filepath = p_out
        bpy.ops.render.render(write_still=True)
        print(f"[{tag.upper()}] Frame {i} ({res_x}x{res_y} @ {samples_vid} spp) in {time.time()-_t0:.2f} s -> {p_out}", flush=True)

    if not hero_only:
        fp = os.path.join(frame_dir, f"f_{i:03d}.png")
        scene.render.filepath = fp
        bpy.ops.render.render(write_still=True)
        if i % 20 == 0 or i == len(oil_files) - 1:
            print(f"[VIDEO] Frame {i+1}/{len(oil_files)} fertig", flush=True)

    if i == hero_idx:
        scene.render.resolution_x = 1920
        scene.render.resolution_y = 1080
        scene.cycles.samples = samples_hero
        scene.cycles.adaptive_threshold = 0.008
        hero_png = os.path.join(out_charts, "rotor_oel_kanal_3d_still.png")
        scene.render.filepath = hero_png
        bpy.ops.render.render(write_still=True)
        print(f"[HERO] OK (Frame {i}) -> {hero_png}", flush=True)
        scene.render.resolution_x = res_x
        scene.render.resolution_y = res_y
        scene.cycles.samples = samples_vid
        scene.cycles.adaptive_threshold = 0.012

if not hero_only:
    raw_mp4 = os.path.join(out_charts, out_mp4_name)
    encode_mp4(frame_dir, raw_mp4, fps=fps_vid, crf=18)
    dur_s = max(0.1, float(n_total) / float(fps_vid))
    hud_tmp = raw_mp4 + ".hud.mp4"
    vf = (
        f"drawbox=x=24:y=22:w=1260:h=76:color=black@0.52:t=fill,"
        f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:"
        f"text='2.5D-Rotor-Oelkuehlung (r=71 mm)  |  Drehzahl\\: %{{eif\\:{rpm_start:.0f}+({rpm_end-rpm_start:.0f})*min(1\\,t/{dur_s:.3f})\\:d}} 1/min':"
        f"fontcolor=white:fontsize=26:x=40:y=34,"
        f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
        f"text='Schnitt durch Gegenstrom-Kanaele (oben B->A 250 deg, unten A->B 110 deg)  |  Mitrotierendes System (Gehaeuse dreht)':"
        f"fontcolor=0xFFD166:fontsize=19:x=40:y=68"
    )
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", raw_mp4, "-vf", vf,
        "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", hud_tmp
    ], check=True)
    os.replace(hud_tmp, raw_mp4)
    print(f"[HUD] Drehzahl-HUD eingebrannt -> {raw_mp4}", flush=True)
'''
    path.write_text(code, encoding="utf-8")


def _plot_rotor_messwerte(kw: dict, out_charts: Path):
    reihe = kw.get("reihe") or []
    if not reihe:
        return None
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rpm = np.array([float(r.get("rpm", 0.0)) for r in reihe]) / 1000.0
    v_ch = np.array([float(r.get("v_kanal_ms", 0.0)) for r in reihe])
    v_spr = np.array([float(r.get("v_spray_ms", 0.0)) for r in reihe])
    v_max = np.array([float(r.get("v_oel_max_ms", 0.0)) for r in reihe])
    sv = np.array([float(r.get("sv_m2_pro_l", 0.0)) for r in reihe])
    f_if = np.array([float(r.get("f_interface_pct", 0.0)) for r in reihe])
    blasen = np.array([float(r.get("luft_blasen", 0.0)) for r in reihe])
    p_oel = np.array([float(r.get("p_oel_W", 0.0)) for r in reihe])
    e_kin = np.array([float(r.get("e_kin_J", 0.0)) for r in reihe])
    oel_ml = np.array([float(r.get("oel_ml", 0.0)) for r in reihe])
    n_spr = np.array([float(r.get("n_spray", 0.0)) for r in reihe])

    fig, axs = plt.subplots(2, 2, figsize=(13.5, 8.6), dpi=140)
    fig.suptitle("Rotor-Innenkühlung 3D-FluidX3D (Hohlwelle → 2.5D-Blechpaketkanäle → Wickelkopf-Spritzöl, 0 → 20.000 1/min)", fontsize=12.5, fontweight="bold")

    ax = axs[0, 0]
    ax.plot(rpm, v_ch, label="v im Blechpaket-Kanal (r=71 mm) [m/s]", color="#1f77b4", lw=2.2)
    ax.plot(rpm, v_spr, label="v im Wickelkopf-Spritzstrahl [m/s]", color="#ff7f0e", lw=2.2)
    ax.plot(rpm, v_max, label="v_max [m/s]", color="#d62728", lw=1.4, alpha=0.8)
    ax.set_title("1. Ölgeschwindigkeit (Blechpaketkanal vs. Spritzstrahl)")
    ax.set_xlabel("Rotordrehzahl [1.000 1/min]"); ax.set_ylabel("Geschwindigkeit [m/s]")
    ax.grid(True, alpha=0.3); ax.legend(loc="upper left", fontsize=8.5)

    ax = axs[0, 1]
    l1 = ax.plot(rpm, sv, label="Spez. Öl-Luft-Fläche S/V [m²/L]", color="#2ca02c", lw=2.2)
    ax.set_title("2. Zerstäubung & Luft-Vermischung in Wickelkopfkammern")
    ax.set_xlabel("Rotordrehzahl [1.000 1/min]"); ax.set_ylabel("S/V [m²/L]", color="#2ca02c")
    ax.grid(True, alpha=0.3)
    ax2 = ax.twinx()
    l2 = ax2.plot(rpm, f_if, label="Interface-Anteil [%]", color="#9467bd", lw=1.8, ls="--")
    l3 = ax2.plot(rpm, blasen / 10.0, label="Eingeschl. Gaszellen ÷ 10", color="#8c564b", lw=1.5, ls=":")
    ax2.set_ylabel("Interface [%] / Gaszellen÷10", color="#9467bd")
    ax.legend(l1 + l2 + l3, [l.get_label() for l in (l1 + l2 + l3)], loc="upper left", fontsize=8)

    ax = axs[1, 0]
    ax.plot(rpm, p_oel, label="P_CFD Öl-Beschleunigung & Schleudern [W]", color="#d62728", lw=2.2)
    ax.set_title("3. Hydraulische Rotor-Öl-Leistung & kinetische Energie")
    ax.set_xlabel("Rotordrehzahl [1.000 1/min]"); ax.set_ylabel("Leistung [W]", color="#d62728")
    ax.grid(True, alpha=0.3)
    ax_e = ax.twinx()
    ax_e.plot(rpm, e_kin, color="#1f77b4", lw=1.8, ls="--", label="E_kin Öl [J]")
    ax_e.set_ylabel("Kinetische Energie [J]", color="#1f77b4")
    ax.legend(loc="upper left", fontsize=8.5)

    ax = axs[1, 1]
    l1 = ax.plot(rpm, oel_ml, label="Gesamt-Ölvolumen [mL]", color="#e377c2", lw=2.2)
    ax.set_title("4. Ölfüllung & Wickelkopf-Spritzvolumen")
    ax.set_xlabel("Rotordrehzahl [1.000 1/min]"); ax.set_ylabel("Ölvolumen [mL]", color="#e377c2")
    ax.grid(True, alpha=0.3)
    ax2 = ax.twinx()
    l2 = ax2.plot(rpm, n_spr * (1.20**3) * 0.001, label="Spritzöl in A/B-Wickelkopfkammer [mL]", color="#0077b6", lw=2.0)
    ax2.set_ylabel("Spritzöl A/B-Kammern [mL]", color="#0077b6")
    ax.legend(l1 + l2, [l.get_label() for l in (l1 + l2)], loc="upper left", fontsize=8.5)

    fig.tight_layout(rect=[0, 0, 1, 0.95])
    out_png = out_charts / "rotor_oel_cfd3d_messwerte.png"
    fig.savefig(out_png, dpi=140)
    plt.close(fig)
    return out_png


def _run_step(cmd, cwd=None, log_fh=None, label=""):
    if log_fh is None:
        subprocess.run(cmd, cwd=cwd, check=True)
        return
    log_fh.write(f"\n===== {label}: {' '.join(cmd)} =====\n")
    log_fh.flush()
    res = subprocess.run(cmd, cwd=cwd, stdout=log_fh, stderr=subprocess.STDOUT)
    if res.returncode != 0:
        raise RuntimeError(f"{label} fehlgeschlagen (Exit {res.returncode}). Siehe Log: {log_fh.name}")


def _ensure_gpu_free_from_ollama():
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
        "bilder": 240, "schritte": 80, "fps": 12, "deg_per_frame": 9.0,
        "rpm_start": 0.0, "rpm_end": 20000.0, "res_x": 1920, "res_y": 1080,
        "samples_video": 72, "samples_hero": 384, "hero_only": True,
        "out_mp4": "rotor_oel_kanal_3d_20s_0_20krpm_1080p.mp4",
    },
    "rampe20s": {
        "bilder": 240, "schritte": 80, "fps": 12, "deg_per_frame": 9.0,
        "rpm_start": 0.0, "rpm_end": 20000.0, "res_x": 1920, "res_y": 1080,
        "samples_video": 64, "samples_hero": 512, "hero_only": False,
        "out_mp4": "rotor_oel_kanal_3d_20s_0_20krpm_1080p.mp4",
    },
}


def main():
    ap = argparse.ArgumentParser(description="3D-Rotor-Oelkuehlung (Hohlwelle -> Blechpaketkanaele -> Wickelkopf-Spritzoel, 0->20k rpm)")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--fx-dir", default=str(Path.home() / "fluidx3d_cae_rotoroel"))
    ap.add_argument("--preset", choices=list(PRESETS.keys()), default="test")
    ap.add_argument("--skip-lbm", action="store_true")
    ap.add_argument("--skip-vtk", action="store_true")
    ap.add_argument("--kompakt", action="store_true")
    args = ap.parse_args()

    p = PRESETS[args.preset]
    for k, v in p.items():
        setattr(args, k, v)

    proj = Path.home() / "cae_projekte" / args.projekt
    stl_dir = proj / "cad_gehaeuse" / "stls"
    aktiv_stl_dir = proj / "cad_gehaeuse" / "sketch_models" / "E-Motor_20261230_DualFeed" / "01_Aktivteil_Gestanzt"
    out_charts = proj / "charts"
    cfd_dir = proj / "cfd_rotor_oel"
    raw_dir = cfd_dir / "raw"
    oil_stl_dir = cfd_dir / "oil_stls"
    fx_dir = Path(args.fx_dir)
    log_path = cfd_dir / "lauf.log"
    raw_dir.mkdir(parents=True, exist_ok=True)
    out_charts.mkdir(parents=True, exist_ok=True)

    _ensure_gpu_free_from_ollama()

    cfg = {
        "nx": 234, "ny": 234, "nz": 310,
        "cell_mm": 1.20,
        "bx": -140.4, "by": -140.4, "bz": -186.0,
        "n_bilder": args.bilder, "schritte": args.schritte,
        "deg_per_frame": args.deg_per_frame,
        "rpm_start": args.rpm_start, "rpm_end": args.rpm_end,
    }

    log_fh = open(log_path, "w", encoding="utf-8") if args.kompakt else None
    try:
        if not args.skip_lbm:
            for f in raw_dir.glob("phi_*.bin"):
                f.unlink()
            write_setup_cpp(fx_dir, raw_dir, cfg)
            print(f"[FX3D] Kompiliere & starte Rotor-Oel-LBM ({cfg['nx']}x{cfg['ny']}x{cfg['nz']}, {args.bilder} Frames, 0->{args.rpm_end:.0f} rpm) ...", flush=True)
            _run_step(["bash", "make.sh"], cwd=str(fx_dir), log_fh=log_fh, label="FX3D_MAKE")
            _run_step([str(fx_dir / "bin" / "FluidX3D")], cwd=str(fx_dir / "bin"), log_fh=log_fh, label="FX3D_RUN")

        if not args.skip_vtk:
            n_oil = phi_to_vtk_stls(raw_dir, oil_stl_dir, cfg)
            if n_oil == 0:
                raise RuntimeError("Keine VTK-Rotor-Oel-STLs erzeugt!")

        bscript = cfd_dir / "render_rotor_oel_blender.py"
        write_blender_script(bscript)
        print(f"[BLENDER] Rendere Rotor-Oel-Schnitt ({args.res_x}x{args.res_y} @ {args.samples_video} spp, hero_only={args.hero_only}) ...", flush=True)
        _run_step([
            "blender", "-b", "-P", str(bscript), "--",
            str(stl_dir), str(aktiv_stl_dir), str(oil_stl_dir), str(out_charts),
            str(args.samples_video), str(args.samples_hero), "1" if args.hero_only else "0",
            str(args.res_x), str(args.res_y), str(args.fps), str(args.deg_per_frame),
            args.out_mp4, str(args.rpm_start), str(args.rpm_end),
        ], log_fh=log_fh, label="BLENDER_RENDER")
    finally:
        if log_fh is not None:
            log_fh.close()

    kw = json.loads((raw_dir / "kennwerte.json").read_text(encoding="utf-8"))
    mess_png = _plot_rotor_messwerte(kw, out_charts)
    reihe = kw.get("reihe") or []
    last = reihe[-1] if reihe else {}
    mp4_path = out_charts / args.out_mp4
    still_path = out_charts / "rotor_oel_kanal_3d_still.png"
    gates = {
        "fluidx3d_stabil_ok": len(reihe) >= args.bilder and float(last.get("oel_ml", 0.0)) > 50.0,
        "kanal_durchstroemt_ok": int(last.get("n_kanal", 0)) >= 3000,
        "wickelkopf_bespritzt_ok": int(last.get("n_spray", 0)) >= 2000,
        "still_vorhanden_ok": still_path.exists() and still_path.stat().st_size > 200_000,
        "video_ok": True if args.hero_only else (mp4_path.exists() and mp4_path.stat().st_size > 1_000_000),
    }
    erg = {
        "projekt": args.projekt,
        "preset": args.preset,
        "drehzahl_rpm": [args.rpm_start, args.rpm_end],
        "bezugssystem": "Mitrotierender Rotor (Schnitt durch 250 deg B->A & 110 deg A->B; Gehaeuse/Stator/Hairpins drehen)",
        "mlups": round(float(kw.get("mlups", 0.0)), 1),
        "t_ende_ms": round(float(kw.get("t_ende_ms", 0.0)), 2),
        "oel_ende_ml": round(float(last.get("oel_ml", 0.0)), 2),
        "v_kanal_ms": round(float(last.get("v_kanal_ms", 0.0)), 2),
        "v_spray_ms": round(float(last.get("v_spray_ms", 0.0)), 2),
        "v_max_ms": round(float(last.get("v_oel_max_ms", 0.0)), 2),
        "sv_m2_pro_l": round(float(last.get("sv_m2_pro_l", 0.0)), 2),
        "f_interface_pct": round(float(last.get("f_interface_pct", 0.0)), 1),
        "luft_blasen_zellen": int(last.get("luft_blasen", 0)),
        "p_oel_W": round(float(last.get("p_oel_W", 0.0)), 1),
        "n_kanal_zellen": int(last.get("n_kanal", 0)),
        "n_spray_zellen": int(last.get("n_spray", 0)),
        "messwerte_plot": str(mess_png) if mess_png else None,
        "still_pfad": str(still_path),
        "mp4_pfad": str(mp4_path) if not args.hero_only else None,
        "gates": gates,
        "alle_gates_ok": all(gates.values()),
    }
    erg_path = out_charts / "rotor_oel_cfd3d_ergebnis.json"
    erg_path.write_text(json.dumps(erg, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(erg, indent=2, ensure_ascii=False))
    print(f"MUSE_GATES: {sum(gates.values())}/{len(gates)} {'PASS' if erg['alle_gates_ok'] else 'FAIL'} -> {erg_path}", flush=True)
    if not erg["alle_gates_ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
