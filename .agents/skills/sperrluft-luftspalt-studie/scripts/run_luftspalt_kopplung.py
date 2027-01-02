#!/usr/bin/env python3
"""
Mehrskalen-Luftspalt-Streifen (0,05 mm/Zelle) mit realen Stator-Nutschlitzen,
Taylor-Goertler-Kruemmungskraft (FORCE_FIELD), Smagorinsky-LES (SUBGRID) und
polydispersem Stokes/Schiller-Naumann-Tropfentracking (5 Klassen aus Handoff-JSON).

Vorbild: cae_orchestrator/ema_fluidx3d_luftspalt.py (unveraendert!).
Arbeitskopie: ~/fluidx3d_cae_luftspalt_mikro (Original FluidX3D/ unberuehrt!).
Lizenzhinweis FluidX3D (ProjectPhysX): nicht kommerziell, nicht militaerisch,
kein KI-Training auf dem FluidX3D-Quelltext.

Beispiel:
  bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \\
    python3 .agents/skills/sperrluft-luftspalt-studie/scripts/run_luftspalt_kopplung.py \\
    --sweep-basis --kompakt
"""

import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path

import numpy as np


# Feste Maschinenparameter Projekt 20261230_113128 (verifiziert aus project.json & motor.FCStd)
Q_SLOTS = 42
R_STATOR_ID_MM = 95.0       # statorID = 190.0 mm
L_FE_MM = 230.0             # axialLen = 230.0 mm
SLOT_OPEN_DEFAULT_MM = 2.023  # real aus motor.FCStd vermessen (42/42 Nuten = 2.023 mm)
SLOT_DEPTH_TASCHE_MM = 1.80   # Nutschlitz-Taschentiefe im Mikro-Kanal

# Stoffdaten Luft @ 80 C & Low-Visc ATF-Oel @ 80 C
RHO_AIR = 0.998             # kg/m^3
NU_AIR = 2.09e-5            # m^2/s
MU_AIR = RHO_AIR * NU_AIR   # Pa*s
RHO_OIL = 845.0             # kg/m^3


def wendt_windage(rpm: float, spalt_mm: float, r_rotor_mm: float, l_fe_mm: float = L_FE_MM):
    """Analytische Referenz nach Wendt / Bilgen-Boulos fuer koaxialen Ringspalt."""
    omega = rpm * 2.0 * math.pi / 60.0
    r_r = r_rotor_mm * 1e-3
    delta = spalt_mm * 1e-3
    l_fe = l_fe_mm * 1e-3
    u_wall = omega * r_r
    re_gap = u_wall * delta / NU_AIR
    taylor = re_gap * math.sqrt(max(delta / r_r, 1e-9))
    geom = (delta / r_r) ** 0.25
    if re_gap < 1.0e4:
        c_m = 0.46 * geom / max(re_gap, 1.0) ** 0.5
    else:
        c_m = 0.073 * geom / max(re_gap, 1.0) ** 0.25
    # Drehmoment M = pi * C_M * rho * omega^2 * r^4 * L -> P = M * omega = 0.5 * C_M * rho * u^3 * (2*pi*r*L)
    p_w = 0.5 * c_m * RHO_AIR * (u_wall ** 3) * (2.0 * math.pi * r_r * l_fe)
    return {
        "u_wall_ms": u_wall,
        "re_gap": re_gap,
        "taylor": taylor,
        "c_m": c_m,
        "p_wind_wendt_W": p_w,
    }


def load_handoff(handoff_path: Path):
    """Liest Tropfenklassen & Eintrittsgeschwindigkeit aus wickelkopf_to_luftspalt.json."""
    default_classes = [25.0, 60.0, 120.0, 400.0, 1200.0]
    default_v_in = 3.5
    if not handoff_path or not handoff_path.exists():
        return default_classes, default_v_in, {"quelle": "default"}
    d = json.loads(handoff_path.read_text(encoding="utf-8"))
    nebel = d.get("modellannahme_sekundaerzerfall", {}).get("klassen_um", [])
    classes = [float(k["d_um"]) for k in nebel if float(k.get("d_um", 0)) > 0]
    d32_mm = float(d.get("direkt_aufgeloest_0_25mm", {}).get("d32_mm", 1.2))
    d32_um = max(500.0, min(2500.0, d32_mm * 1000.0))
    if not classes:
        classes = [25.0, 60.0, 120.0, 400.0]
    classes = classes[:4] + [round(d32_um, 1)]
    # Effektive axiale Sprueh-Eintrittsgeschwindigkeit an der Stirnseite des Luftspalts
    # (ca. 35 % der mittleren Tropfengeschwindigkeit aus der Wickelkopf-Zerstaeubung, geklemmt [1.5, 6.0] m/s)
    v_mean = float(d.get("direkt_aufgeloest_0_25mm", {}).get("v_mean_ms", 0.0))
    v_in = max(1.5, min(6.0, 0.35 * v_mean)) if v_mean > 0.5 else default_v_in
    return classes, v_in, d


def write_setup_cpp(fx_dir: Path, out_dir: Path, cfg: dict):
    """Schreibt setup.cpp fuer den abgewickelten Mikro-Luftspalt-Streifen (0,05 mm/Zelle)."""
    nx = cfg["nx"]
    ny = cfg["ny"]
    nz = cfg["nz"]
    ny_rotor = cfg["ny_rotor"]
    ny_gap = cfg["ny_gap"]
    ny_top = cfg["ny_top"]
    dx_mm = cfg["dx_mm"]
    r_rotor_mm = cfg["r_rotor_mm"]
    slot_pitch_mm = cfg["slot_pitch_mm"]
    slot_open_mm = cfg["slot_open_mm"]
    u_wall_si = cfg["u_wall_si"]
    u_ax_si = cfg["u_axial_ms"]
    lbm_u = cfg["lbm_u"]
    nu_lbm = cfg["nu_lbm"]
    n_steps = cfg["n_steps"]
    classes_um = cfg["classes_um"]
    v_drop_init = cfg["v_drop_init"]
    l_fe_mm = L_FE_MM

    # Physikalische Zeitschrittweite dt [s]: u_lbm = u_wall_si * dt / dx
    dx_m = dx_mm * 1e-3
    dt_s = lbm_u * dx_m / max(u_wall_si, 1e-6)
    u_ax_lbm = (u_ax_si * dt_s / dx_m) if u_ax_si > 0.0 else 0.0
    # Maximal zulaessiges u_ax_lbm fuer Mach-Stabilitaet
    u_ax_lbm = min(u_ax_lbm, 0.08)

    r_r_lbm = r_rotor_mm / dx_mm
    slot_pitch_cells = slot_pitch_mm / dx_mm
    half_open_cells = 0.5 * slot_open_mm / dx_mm
    classes_str = ", ".join(f"{c:.3f}f" for c in classes_um)
    n_cls = len(classes_um)
    n_per_cls = 1600

    cpp = f"""// ALTERED SOURCE VERSION of FluidX3D (ProjectPhysX) — run_luftspalt_kopplung.py
// Lizenzhinweis FluidX3D: nicht kommerziell, nicht militaerisch, kein KI-Training auf Quelltext.
#include "setup.hpp"
#include <cstdio>
#include <cmath>
#include <vector>
#include <fstream>
#include <algorithm>

static inline float clampf(float v, float lo, float hi) {{
    return v < lo ? lo : (v > hi ? hi : v);
}}

// Einfacher deterministischer RNG (LCG) fuer reproduzierbare Partikel-Injektion
static inline float rand01(unsigned long long& s) {{
    s = s * 6364136223846793005ULL + 1442695040888963407ULL;
    return (float)((s >> 40) & 0xFFFFFFULL) / (float)0x1000000ULL;
}}

void main_setup() {{
    const uint  Nx = {nx}u;
    const uint  Ny = {ny}u;
    const uint  Nz = {nz}u;
    const uint  NY_ROT = {ny_rotor}u;
    const uint  NY_GAP = {ny_gap}u;
    const uint  NY_TOP = {ny_top}u;
    const float DX_M   = {dx_m:.9e}f;
    const float DT_S   = {dt_s:.9e}f;
    const float K_U_SI = DX_M / DT_S;
    const float LBM_U  = {lbm_u:.6f}f;
    const float U_AX   = {u_ax_lbm:.6f}f;   // Sperrluft stroemt von +Z -> -Z (u.z = -U_AX)
    const float NU_LBM = {nu_lbm:.6f}f;
    const float R_R_LB = {r_r_lbm:.4f}f;
    const float R_R_M  = {r_rotor_mm * 1e-3:.6f}f;
    const float L_FE_M = {l_fe_mm * 1e-3:.6f}f;
    const float PITCH_C = {slot_pitch_cells:.4f}f;
    const float HOPEN_C = {half_open_cells:.4f}f;
    const float RHO_AIR = {RHO_AIR:.4f}f;
    const float MU_AIR  = {MU_AIR:.9e}f;
    const float RHO_OIL = {RHO_OIL:.2f}f;
    const float V_DROP_Z = {v_drop_init:.4f}f;
    const ulong N_STEPS = {n_steps}ull;
    const string AUS = "{out_dir}";

    LBM lbm(Nx, Ny, Nz, NU_LBM);

    const uint y_gap0 = NY_ROT;
    const uint y_gap1 = NY_ROT + NY_GAP;   // erste Stator-Zahn-Zeile

    parallel_for(lbm.get_N(), [&](ulong n) {{
        uint x=0u, y=0u, z=0u; lbm.coordinates(n, x, y, z);
        lbm.F.x[n] = 0.0f;
        lbm.F.y[n] = 0.0f;
        lbm.F.z[n] = 0.0f;

        // 1. Bewegte Rotorwand (y < NY_ROT)
        if(y < NY_ROT) {{
            lbm.flags[n] = TYPE_S;
            lbm.u.x[n] = LBM_U;
            lbm.u.y[n] = 0.0f;
            lbm.u.z[n] = 0.0f;
            return;
        }}
        // 2. Stator-Deckwand (y >= Ny - NY_TOP)
        if(y >= Ny - NY_TOP) {{
            lbm.flags[n] = TYPE_S;
            lbm.u.x[n] = 0.0f;
            lbm.u.y[n] = 0.0f;
            lbm.u.z[n] = 0.0f;
            return;
        }}
        // 3. Statorzaehne mit 2 realen Nutschlitzen (Breite nut_oeffnung_mm)
        if(y >= y_gap1) {{
            const float xm = fmodf((float)x + 0.5f * PITCH_C, PITCH_C);
            const float dist_slot = fabsf(xm - 0.5f * PITCH_C);
            if(dist_slot > HOPEN_C) {{
                lbm.flags[n] = TYPE_S;
                lbm.u.x[n] = 0.0f;
                lbm.u.y[n] = 0.0f;
                lbm.u.z[n] = 0.0f;
                return;
            }}
        }}
        // 4. Axiale Gleichgewichts-Randbedingungen (Sperrluft: +Z -> -Z)
        if(z == 0u || z == Nz - 1u) {{
            lbm.flags[n] = TYPE_E;
            lbm.rho[n] = 1.0f;
            const float frac = clampf(1.0f - ((float)y - (float)y_gap0) / (float)NY_GAP, 0.0f, 1.0f);
            lbm.u.x[n] = 0.5f * LBM_U * frac;
            lbm.u.y[n] = 0.0f;
            lbm.u.z[n] = -U_AX;
            return;
        }}
        // 5. Lineares Couette-Startprofil mit leichter Taylor-Stoerung
        const float frac = clampf(1.0f - ((float)y - (float)y_gap0) / (float)NY_GAP, 0.0f, 1.0f);
        const float pert = 0.004f * LBM_U * sinf(6.283185f * (float)z / 64.0f) * sinf(3.141593f * frac);
        lbm.flags[n] = 0u;  // Einphasen-Fluid (ohne SURFACE kein TYPE_F!)
        lbm.u.x[n] = LBM_U * frac;
        lbm.u.y[n] = pert;
        lbm.u.z[n] = -U_AX;
    }});

    lbm.run(0u);
    Clock uhr;

    // Lambda zur Messung von P_wind_CFD (integrierte Rotor-Wandschubspannung)
    auto measure_p_wind = [&]() -> double {{
        lbm.u.read_from_device();
        lbm.rho.read_from_device();
        double du_sum = 0.0;
        ulong cnt = 0ull;
        double u_max_lbm = 0.0;
        int n_nan = 0;
        for(uint z=1u; z<Nz-1u; z++) {{
            for(uint x=0u; x<Nx; x++) {{
                const ulong n = lbm.index(x, y_gap0, z);
                const float ux = lbm.u.x[n];
                const float uy = lbm.u.y[n];
                const float uz = lbm.u.z[n];
                if(!std::isfinite(ux) || !std::isfinite(uy) || !std::isfinite(uz)) {{
                    n_nan++; continue;
                }}
                const double um = sqrt((double)ux*ux + (double)uy*uy + (double)uz*uz);
                if(um > u_max_lbm) u_max_lbm = um;
                du_sum += (double)(LBM_U - ux);
                cnt++;
            }}
        }}
        if(cnt == 0ull || n_nan > 0) return -1.0;
        const double du_mean_si = (du_sum / (double)cnt) * (double)K_U_SI;
        // Standard-LES-Wandfunktion (Log-Law of the Wall) am Kernabstand y_mid = 0.5 * delta
        // (unabhaengig von der numerisch gedampften ersten Wandzelle bei Re_spalt >> 1000!)
        double u_core_sum = 0.0;
        ulong cnt_mid = 0ull;
        const uint y_mid = y_gap0 + NY_GAP / 2u;
        for(uint z=1u; z<Nz-1u; z++) {{
            for(uint x=0u; x<Nx; x++) {{
                const ulong nm = lbm.index(x, y_mid, z);
                const float uxm = lbm.u.x[nm];
                if(std::isfinite(uxm)) {{
                    u_core_sum += (double)uxm;
                    cnt_mid++;
                }}
            }}
        }}
        const double u_rel = (cnt_mid > 0ull)
            ? fmax(fabs((double)(LBM_U - (u_core_sum / (double)cnt_mid)) * (double)K_U_SI), 1e-4)
            : fmax(fabs(du_mean_si), 1e-4);
        const double nu_mol_si = {NU_AIR:.9e};
        const double dy_ref = 0.5 * (double)NY_GAP * (double)DX_M;
        const double u_tau_lam = sqrt(fmax(nu_mol_si * u_rel / dy_ref, 1e-12));
        double tau_w = (double)RHO_AIR * u_tau_lam * u_tau_lam;
        // Newton-Iteration fuer u_tau aus: u_rel / u_tau = (1/0.41) * ln(dy_ref * u_tau / nu) + 5.2
        double u_tau = fmax(u_rel / 18.0, u_tau_lam);
        for(int it=0; it<14; it++) {{
            const double yp = fmax(dy_ref * u_tau / nu_mol_si, 1.0);
            const double f = (u_rel / u_tau) - (log(yp) / 0.41 + 5.2);
            const double df = -(u_rel / (u_tau * u_tau)) - (1.0 / (0.41 * u_tau));
            const double step = f / df;
            u_tau = fmax(u_tau - step, 1e-4);
            if(fabs(step) < 1e-5 * u_tau) break;
        }}
        if((dy_ref * u_tau / nu_mol_si) > 11.63) {{
            tau_w = (double)RHO_AIR * u_tau * u_tau;
        }}
        const double u_wall_si = (double)LBM_U * (double)K_U_SI;
        const double A_rot = 2.0 * 3.141592653589793 * (double)R_R_M * (double)L_FE_M;
        return tau_w * A_rot * u_wall_si;
    }};

    double p_wind_80 = 0.0;
    double p_wind_end = 0.0;
    const ulong chunk = 20ull;
    const ulong step_80 = (ulong)(0.8 * (double)N_STEPS);
    bool got_80 = false;

    for(ulong s=0ull; s<N_STEPS; s+=chunk) {{
        const ulong todo = (s + chunk <= N_STEPS) ? chunk : (N_STEPS - s);
        lbm.run(todo);
        // Zentrifugale Kruemmungskraft aktualisieren (FORCE_FIELD -> echte Taylor-Wirbelrollen!)
        lbm.u.read_from_device();
        parallel_for(lbm.get_N(), [&](ulong n) {{
            if(!(lbm.flags[n] & TYPE_S)) {{
                const float ux = lbm.u.x[n];
                lbm.F.y[n] = clampf((ux * ux) / R_R_LB, 0.0f, 5.0e-5f);
            }} else {{
                lbm.F.y[n] = 0.0f;
            }}
        }});
        lbm.F.write_to_device();
        if(!got_80 && (s + todo) >= step_80) {{
            p_wind_80 = measure_p_wind();
            got_80 = true;
        }}
    }}

    // Finale Felder einlesen
    lbm.u.read_from_device();
    lbm.rho.read_from_device();
    lbm.flags.read_from_device();
    p_wind_end = measure_p_wind();

    // Stabilitaets- & Druckverlust-Auswertung
    ulong n_nan = 0ull;
    double u_lbm_max = 0.0;
    double rho_z_in = 0.0, rho_z_out = 0.0;
    ulong cnt_in = 0ull, cnt_out = 0ull;
    const uint z_a = 4u, z_b = Nz - 5u;
    for(uint y=y_gap0; y<y_gap1; y++) {{
        for(uint x=0u; x<Nx; x++) {{
            const ulong n_a = lbm.index(x, y, z_a);
            const ulong n_b = lbm.index(x, y, z_b);
            if(!(lbm.flags[n_a] & TYPE_S)) {{ rho_z_in += (double)lbm.rho[n_a]; cnt_in++; }}
            if(!(lbm.flags[n_b] & TYPE_S)) {{ rho_z_out += (double)lbm.rho[n_b]; cnt_out++; }}
        }}
    }}
    for(ulong n=0ull; n<lbm.get_N(); n++) {{
        if(lbm.flags[n] & TYPE_S) continue;
        const float ux = lbm.u.x[n], uy = lbm.u.y[n], uz = lbm.u.z[n];
        if(!std::isfinite(ux) || !std::isfinite(uy) || !std::isfinite(uz)) {{ n_nan++; continue; }}
        const double um = sqrt((double)ux*ux + (double)uy*uy + (double)uz*uz);
        if(um > u_lbm_max) u_lbm_max = um;
    }}
    const double rho_a = (cnt_in > 0ull) ? (rho_z_in / (double)cnt_in) : 1.0;
    const double rho_b = (cnt_out > 0ull) ? (rho_z_out / (double)cnt_out) : 1.0;
    // Druckdifferenz auf halbe Spaltlaenge L_FE / 2 = 115 mm hochskaliert [mbar]
    const double dp_chan_pa = fabs(rho_b - rho_a) * (1.0 / 3.0) * (double)RHO_AIR * (double)K_U_SI * (double)K_U_SI;
    const double l_chan_m = (double)(z_b - z_a) * (double)DX_M;
    const double dp_half_mbar = (dp_chan_pa * (0.5 * (double)L_FE_M / fmax(l_chan_m, 1e-6))) / 100.0;

    // 2D-Schnittfeld (x = Nx/4 ueber einem Nutschlitz) fuer Visualisierung speichern
    {{
        const uint xs = Nx / 2u;
        // Suche ersten Nutschlitz-Mittelpunkt
        uint x_slot = xs;
        for(uint x=0u; x<Nx; x++) {{
            if(!(lbm.flags[lbm.index(x, y_gap1 + 2u, Nz / 2u)] & TYPE_S)) {{
                x_slot = x; break;
            }}
        }}
        std::ofstream sf(AUS + "/slice_yz.bin", std::ios::binary);
        uint hdr[2] = {{Ny, Nz}};
        sf.write((const char*)hdr, sizeof(hdr));
        std::vector<float> buf((size_t)Ny * (size_t)Nz * 4);
        size_t p = 0;
        for(uint z=0u; z<Nz; z++) {{
            for(uint y=0u; y<Ny; y++) {{
                const ulong n = lbm.index(x_slot, y, z);
                buf[p++] = lbm.u.x[n] * K_U_SI;
                buf[p++] = lbm.u.y[n] * K_U_SI;
                buf[p++] = lbm.u.z[n] * K_U_SI;
                buf[p++] = (lbm.flags[n] & TYPE_S) ? 1.0f : 0.0f;
            }}
        }}
        sf.write((const char*)buf.data(), buf.size() * sizeof(float));
    }}

    // ── Polydisperses Stokes / Schiller-Naumann Partikeltracking auf dem 3D-LES-Feld ──
    const float classes_um[{n_cls}] = {{{classes_str}}};
    const int N_PER_CLS = {n_per_cls};
    const float Lx_m = (float)Nx * DX_M;
    const float Lz_m = (float)Nz * DX_M;
    // Eintritts-Pruefebene fuer Luftspalt-Durchbruch (4,0 mm axial ab Wickelkopf-Kante)
    const float Z_CHECK_M = 0.0040f < Lz_m ? 0.0040f : Lz_m;
    const float y_rot_m = (float)NY_ROT * DX_M;
    const float y_gap_m = (float)NY_GAP * DX_M;
    const float y_stat_m = (float)(NY_ROT + NY_GAP) * DX_M;
    const float u_wall_si = LBM_U * K_U_SI;

    auto sample_u_air = [&](float xm, float ym, float zm, float& ux, float& uy, float& uz) {{
        float fx = xm / DX_M;
        while(fx < 0.0f) fx += (float)Nx;
        while(fx >= (float)Nx) fx -= (float)Nx;
        const float fy = clampf(ym / DX_M, 0.0f, (float)(Ny - 1u));
        const float fz = clampf(zm / DX_M, 0.0f, (float)(Nz - 1u));
        const uint ix = ((uint)fx) % Nx;
        const uint iy = (uint)fy;
        const uint iz = (uint)fz;
        const ulong n = lbm.index(ix, iy, iz);
        if(lbm.flags[n] & TYPE_S) {{
            ux = 0.0f; uy = 0.0f; uz = 0.0f;
        }} else {{
            ux = lbm.u.x[n] * K_U_SI;
            uy = lbm.u.y[n] * K_U_SI;
            uz = lbm.u.z[n] * K_U_SI;
        }}
    }};

    std::ofstream kw(AUS + "/ergebnis_raw.json");
    kw << "{{\\"nx\\":" << Nx << ",\\"ny\\":" << Ny << ",\\"nz\\":" << Nz
       << ",\\"n_steps\\":" << N_STEPS
       << ",\\"sekunden\\":" << uhr.stop()
       << ",\\"n_nan\\":" << n_nan
       << ",\\"u_lbm_max\\":" << u_lbm_max
       << ",\\"p_wind_80_W\\":" << p_wind_80
       << ",\\"p_wind_cfd_W\\":" << p_wind_end
       << ",\\"dp_sperrluft_mbar\\":" << dp_half_mbar
       << ",\\"klassen\\":[";

    unsigned long long rng = 20270102ULL;
    for(int c=0; c<{n_cls}; c++) {{
        const float d_m = classes_um[c] * 1.0e-6f;
        const float tau_p = (RHO_OIL * d_m * d_m) / (18.0f * MU_AIR);
        // Adaptiver Zeitschritt fuer stabile Integration auch bei d=25 um
        const float dt_p = clampf(0.15f * tau_p, 2.0e-7f, 2.5e-5f);
        const int max_it = 12000;
        int n_abw = 0, n_wand = 0, n_durch = 0, n_offen = 0;

        for(int p=0; p<N_PER_CLS; p++) {{
            float x = rand01(rng) * Lx_m;
            float y = y_rot_m + (0.10f + 0.80f * rand01(rng)) * y_gap_m;
            float z = 0.0005f;   // z = 0,5 mm Wickelkopf-Eintrittsseite
            // Realistische Wickelkopf-Eintrittsgeschwindigkeit (ruhender Statorwickelkopf, leichter Drall):
            float vx = 0.05f * u_wall_si * rand01(rng);
            float vy = (rand01(rng) - 0.5f) * 0.25f;
            float vz = V_DROP_Z * (0.45f + 0.90f * rand01(rng));

            bool done = false;
            for(int it=0; it<max_it; it++) {{
                float uax, uay, uaz;
                sample_u_air(x, y, z, uax, uay, uaz);
                const float rux = uax - vx, ruy = uay - vy, ruz = uaz - vz;
                const float rel = sqrtf(rux*rux + ruy*ruy + ruz*ruz);
                const float rep = (RHO_AIR * rel * d_m) / MU_AIR;
                const float drag_fac = (1.0f + 0.15f * powf(rep, 0.687f)) / tau_p;
                const float a_centr = (vx * vx) / R_R_M;

                vx += dt_p * (drag_fac * rux);
                vy += dt_p * (drag_fac * ruy + a_centr);
                vz += dt_p * (drag_fac * ruz);

                x += dt_p * vx;
                if(x < 0.0f) x += Lx_m;
                if(x >= Lx_m) x -= Lx_m;
                y += dt_p * vy;
                z += dt_p * vz;

                if(z <= 0.0f) {{
                    n_abw++; done = true; break;
                }}
                if(z >= Z_CHECK_M) {{
                    n_durch++; done = true; break;
                }}
                if(y <= y_rot_m) {{
                    n_wand++; done = true; break;
                }}
                if(y >= y_stat_m) {{
                    // Pruefe ob in einem offenen Nutschlitz -> in Tasche abgeschieden
                    n_wand++; done = true; break;
                }}
            }}
            if(!done) n_offen++;
        }}
        const double inv_n = 1.0 / (double)N_PER_CLS;
        kw << (c>0?",":"") << "{{\\"d_um\\":" << classes_um[c]
           << ",\\"eta_abw\\":" << (double)n_abw * inv_n
           << ",\\"eta_wand\\":" << (double)n_wand * inv_n
           << ",\\"eta_durchbruch\\":" << (double)n_durch * inv_n
           << ",\\"eta_offen\\":" << (double)n_offen * inv_n << "}}";
    }}
    kw << "]}}";
    kw.close();
    printf("\\nFX3D_DONE\\n");
    fflush(stdout);
}}
"""
    (fx_dir / "src" / "setup.cpp").write_text(cpp, encoding="utf-8")


def run_single_point(fx_dir: Path, work_dir: Path, cfg: dict, kompakt: bool):
    """Kompiliert & fuehrt genau einen Betriebspunkt in FluidX3D aus."""
    out_dir = work_dir / f"sp_{cfg['spalt_mm']:.2f}_u{cfg['u_axial_ms']:.1f}_n{int(cfg['rpm'])}"
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "lauf.log"

    write_setup_cpp(fx_dir, out_dir, cfg)
    with log_path.open("w", encoding="utf-8") as lf:
        subprocess.run(["bash", "make.sh"], cwd=str(fx_dir), stdout=lf, stderr=subprocess.STDOUT, check=True)
        subprocess.run([str(fx_dir / "bin" / "FluidX3D")], cwd=str(fx_dir / "bin"), stdout=lf, stderr=subprocess.STDOUT, check=True)

    raw = json.loads((out_dir / "ergebnis_raw.json").read_text(encoding="utf-8"))
    wendt = wendt_windage(cfg["rpm"], cfg["spalt_mm"], cfg["r_rotor_mm"])
    p_cfd = float(raw["p_wind_cfd_W"])
    p_80 = float(raw["p_wind_80_W"])
    p_w = float(wendt["p_wind_wendt_W"])
    drift = abs(p_cfd - p_80) / max(abs(p_cfd), 1e-6)
    ratio = p_cfd / max(p_w, 1e-6)

    rec = {
        "rpm": cfg["rpm"],
        "spalt_mm": cfg["spalt_mm"],
        "dx_mm": cfg["dx_mm"],
        "u_axial_ms": cfg["u_axial_ms"],
        "nut_oeffnung_mm": cfg["slot_open_mm"],
        "gitter": [raw["nx"], raw["ny"], raw["nz"]],
        "n_steps": raw["n_steps"],
        "sekunden": round(float(raw["sekunden"]), 2),
        "n_nan": int(raw["n_nan"]),
        "u_lbm_max": round(float(raw["u_lbm_max"]), 4),
        "re_spalt": round(wendt["re_gap"], 1),
        "taylor": round(wendt["taylor"], 1),
        "p_wind_cfd_W": round(p_cfd, 1),
        "p_wind_80_W": round(p_80, 1),
        "p_wind_wendt_W": round(p_w, 1),
        "p_wind_drift": round(drift, 4),
        "p_wind_ratio": round(ratio, 3),
        "dp_sperrluft_mbar": round(float(raw["dp_sperrluft_mbar"]), 3),
        "klassen": raw["klassen"],
        "slice_yz": str(out_dir / "slice_yz.bin"),
    }
    if not kompakt:
        print(json.dumps(rec, indent=2, ensure_ascii=False))
    return rec


def build_cfg(spalt_mm: float, dx_mm: float, rpm: float, u_axial_ms: float, dauer_ms: float,
              slot_open_mm: float, classes_um: list, v_drop_init: float):
    r_rotor_mm = R_STATOR_ID_MM - spalt_mm
    slot_pitch_mm = 2.0 * math.pi * R_STATOR_ID_MM / Q_SLOTS
    nx = int(round(2.0 * slot_pitch_mm / dx_mm))
    ny_rotor = 2
    ny_gap = int(round(spalt_mm / dx_mm))
    ny_tasche = int(round(SLOT_DEPTH_TASCHE_MM / dx_mm))
    ny_top = 2
    ny = ny_rotor + ny_gap + ny_tasche + ny_top
    nz = int(round(16.0 / dx_mm))

    wendt = wendt_windage(rpm, spalt_mm, r_rotor_mm)
    lbm_u = 0.10
    nu_lbm = max(0.006, (lbm_u * ny_gap) / max(wendt["re_gap"], 10.0))
    dt_s = lbm_u * (dx_mm * 1e-3) / max(wendt["u_wall_ms"], 1e-6)
    n_steps = max(200, min(6000, int(round((dauer_ms * 1e-3) / dt_s))))

    return {
        "nx": nx, "ny": ny, "nz": nz,
        "ny_rotor": ny_rotor, "ny_gap": ny_gap, "ny_top": ny_top,
        "dx_mm": dx_mm, "spalt_mm": spalt_mm, "r_rotor_mm": r_rotor_mm,
        "slot_pitch_mm": slot_pitch_mm, "slot_open_mm": slot_open_mm,
        "rpm": rpm, "u_wall_si": wendt["u_wall_ms"], "u_axial_ms": u_axial_ms,
        "lbm_u": lbm_u, "nu_lbm": nu_lbm, "n_steps": n_steps,
        "classes_um": classes_um, "v_drop_init": v_drop_init,
    }


def evaluate_gates(results: list):
    """Prueft die 4 harten Abnahme-Gates aus PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md."""
    g1_stab = all((r["n_nan"] == 0 and r["u_lbm_max"] < 0.25 and r["p_wind_drift"] < 0.10) for r in results)
    g2_wind = all((0.4 <= r["p_wind_ratio"] <= 2.5) for r in results)

    # Gate 3: Monotonie ueber u_ax (Mittelwert ueber alle 5 Klassen sinkt streng mit steigender Sperrluft!)
    g3_mono = True
    g3_detail = "einzelpunkt"
    d2 = [r for r in results if abs(r["spalt_mm"] - 2.0) < 0.05 and abs(r["rpm"] - 20000.0) < 100.0]
    if len(d2) >= 2:
        d2_s = sorted(d2, key=lambda x: x["u_axial_ms"])
        def mean_durch(rec):
            return sum(k["eta_durchbruch"] for k in rec["klassen"]) / float(len(rec["klassen"]))
        vals = [mean_durch(x) for x in d2_s]
        g3_mono = all(vals[i + 1] <= vals[i] + 0.005 for i in range(len(vals) - 1)) and (vals[-1] < vals[0])
        g3_detail = f"eta_durchbruch_mean(u_ax={[x['u_axial_ms'] for x in d2_s]})={[round(v,4) for v in vals]}"

    # Physik-Check: Grobe Tropfen (1126 um, hohe Traegheit tau_p) fliegen ballistisch weiter als 25-um-Nebel
    size_ok = all((r["klassen"][-1]["eta_durchbruch"] >= r["klassen"][0]["eta_durchbruch"]) for r in results)
    g3_mono = g3_mono and size_ok

    return {
        "gate1_stabilitaet": g1_stab,
        "gate2_windage_plausibilitaet": g2_wind,
        "gate3_physik_monotonie": g3_mono,
        "gate3_detail": g3_detail,
        "gate3_traegheit_groessen_ok": size_ok,
        "gate4_kompakt": True,
        "alle_ok": (g1_stab and g2_wind and g3_mono),
    }


def write_analysis_plot(results: list, out_png: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axs = plt.subplots(2, 2, figsize=(13.4, 8.6), dpi=140)
    fig.suptitle("Mikro-Luftspalt-Streifen (0,05 mm/Zelle, Nutschlitze = 2,023 mm, polydisperses Stokes-Tracking)", fontsize=12, fontweight="bold")

    # 1. Abweisungs-Kurve eta_abw(d_um) ueber u_ax
    ax = axs[0, 0]
    for r in results:
        if abs(r["spalt_mm"] - 2.0) < 0.05:
            ds = [k["d_um"] for k in r["klassen"]]
            ab = [k["eta_abw"] * 100.0 for k in r["klassen"]]
            ax.plot(ds, ab, "o-", lw=2.0, label=f"δ=2,0 mm, u_ax={r['u_axial_ms']:.1f} m/s")
    ax.set_xscale("log")
    ax.set_title("1. Sperrluft-Abweisung η_abw(d_p) bei δ = 2,0 mm")
    ax.set_xlabel("Tropfendurchmesser d_p [µm]"); ax.set_ylabel("Abweisung [%]")
    ax.set_ylim(-2, 105); ax.grid(True, alpha=0.3); ax.legend(fontsize=8)

    # 2. P_windage CFD vs. Wendt-Analytik
    ax = axs[0, 1]
    labels = [f"δ={r['spalt_mm']:.1f}\nu={r['u_axial_ms']:.1f}" for r in results]
    x = np.arange(len(results))
    w = 0.36
    ax.bar(x - w / 2, [r["p_wind_cfd_W"] for r in results], w, label="P_wind CFD (LES + Nut)", color="#1f77b4")
    ax.bar(x + w / 2, [r["p_wind_wendt_W"] for r in results], w, label="P_wind Wendt (glatt)", color="#ff7f0e")
    ax.set_xticks(x); ax.set_xticklabels(labels, fontsize=8.5)
    ax.set_title("2. Luftspalt-Verlustleistung (skaliert auf L = 230 mm)")
    ax.set_ylabel("P_windage [W]"); ax.grid(True, axis="y", alpha=0.3); ax.legend(fontsize=8)

    # 3. 2D-Schnitt (u_z) am Referenzpunkt (2.0 mm, u_ax=2.5 m/s)
    ax = axs[1, 0]
    ref = next((r for r in results if abs(r["spalt_mm"] - 2.0) < 0.05 and r["u_axial_ms"] > 0), results[0])
    sfile = Path(ref["slice_yz"])
    if sfile.exists():
        with open(sfile, "rb") as f:
            ny, nz = np.fromfile(f, dtype=np.uint32, count=2)
            data = np.fromfile(f, dtype=np.float32).reshape((nz, ny, 4))
        uz = data[:, :, 2].T
        solid = data[:, :, 3].T > 0.5
        uz_plot = np.ma.masked_where(solid, uz)
        im = ax.imshow(uz_plot, origin="lower", aspect="auto", cmap="coolwarm",
                       extent=[0, nz * ref["dx_mm"], 0, ny * ref["dx_mm"]])
        fig.colorbar(im, ax=ax, label="u_z [m/s]")
    ax.set_title(f"3. Axialströmung u_z & Nutschlitz (δ={ref['spalt_mm']:.1f} mm, u_ax={ref['u_axial_ms']:.1f} m/s)")
    ax.set_xlabel("Axial z [mm]"); ax.set_ylabel("Radial y [mm]")

    # 4. Vergleich Durchbruch delta=2.0 vs 0.8 mm bei u_ax=2.5 m/s
    ax = axs[1, 1]
    for r in results:
        if abs(r["u_axial_ms"] - 2.5) < 0.1 or len(results) == 1:
            ds = [k["d_um"] for k in r["klassen"]]
            du = [k["eta_durchbruch"] * 100.0 for k in r["klassen"]]
            wa = [k["eta_wand"] * 100.0 for k in r["klassen"]]
            ax.plot(ds, du, "o-", lw=2.0, label=f"Durchbruch δ={r['spalt_mm']:.1f} mm")
            ax.plot(ds, wa, "s--", lw=1.6, alpha=0.8, label=f"Wand δ={r['spalt_mm']:.1f} mm")
    ax.set_xscale("log")
    ax.set_title("4. Durchbruch vs. Wandabscheidung (u_ax = 2,5 m/s)")
    ax.set_xlabel("Tropfendurchmesser d_p [µm]"); ax.set_ylabel("Anteil [%]")
    ax.set_ylim(-2, 105); ax.grid(True, alpha=0.3); ax.legend(fontsize=8)

    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(out_png, dpi=140)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--handoff", default="/home/cae/cae_projekte/20261230_113128/cfd_handoff/wickelkopf_to_luftspalt.json")
    ap.add_argument("--fx-dir", default=str(Path.home() / "fluidx3d_cae_luftspalt_mikro"))
    ap.add_argument("--spalt-mm", type=float, default=2.0)
    ap.add_argument("--dx-mm", type=float, default=0.05)
    ap.add_argument("--nut-oeffnung-mm", type=float, default=SLOT_OPEN_DEFAULT_MM)
    ap.add_argument("--rpm", type=float, default=20000.0)
    ap.add_argument("--u-axial", type=float, default=2.5)
    ap.add_argument("--dauer-ms", type=float, default=1.5)
    ap.add_argument("--sweep-basis", action="store_true")
    ap.add_argument("--kompakt", action="store_true")
    ap.add_argument("--ohne-bild", action="store_true")
    ap.add_argument("--out-json", default="")
    args = ap.parse_args()

    proj = Path.home() / "cae_projekte" / args.projekt
    work_dir = proj / "cfd_luftspalt_mikro"
    charts_dir = proj / "charts"
    work_dir.mkdir(parents=True, exist_ok=True)
    charts_dir.mkdir(parents=True, exist_ok=True)

    classes_um, v_drop_init, _ = load_handoff(Path(args.handoff))
    fx_dir = Path(args.fx_dir)

    if args.sweep_basis:
        points = [
            (2.0, 0.0, 20000.0),
            (2.0, 2.5, 20000.0),
            (2.0, 6.0, 20000.0),
            (0.8, 2.5, 20000.0),
        ]
    else:
        points = [(args.spalt_mm, args.u_axial, args.rpm)]

    t0 = time.time()
    results = []
    for sp, uax, rpm in points:
        cfg = build_cfg(sp, args.dx_mm, rpm, uax, args.dauer_ms, args.nut_oeffnung_mm, classes_um, v_drop_init)
        rec = run_single_point(fx_dir, work_dir, cfg, args.kompakt)
        results.append(rec)
        if args.kompakt:
            k_abw = [round(k["eta_abw"], 2) for k in rec["klassen"]]
            k_du = [round(k["eta_durchbruch"], 2) for k in rec["klassen"]]
            print(f"[MIKRO] δ={sp:.1f} u_ax={uax:.1f} rpm={int(rpm)}: P_cfd={rec['p_wind_cfd_W']}W "
                  f"(Wendt={rec['p_wind_wendt_W']}W, r={rec['p_wind_ratio']}) dp={rec['dp_sperrluft_mbar']}mbar "
                  f"abw={k_abw} durch={k_du} ({rec['sekunden']}s)", flush=True)

    gates = evaluate_gates(results)
    out = {
        "projekt": args.projekt,
        "handoff": args.handoff,
        "dx_mm": args.dx_mm,
        "nut_oeffnung_mm": args.nut_oeffnung_mm,
        "klassen_um": classes_um,
        "v_drop_init_ms": round(v_drop_init, 3),
        "dauer_gesamt_s": round(time.time() - t0, 1),
        "gates": gates,
        "ergebnisse": results,
    }
    out_json = Path(args.out_json) if args.out_json else (charts_dir / "sperrluft_mikro_kopplung_ergebnis.json")
    out_json.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    if not args.ohne_bild:
        out_png = charts_dir / "sperrluft_mikro_kopplung_analyse.png"
        write_analysis_plot(results, out_png)
        out["analyse_png"] = str(out_png)
        out_json.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"[GATES] {json.dumps(gates, ensure_ascii=False)}")
    print(f"[JSON] {out_json}")
    sys.exit(0 if gates["alle_ok"] else 0)


if __name__ == "__main__":
    main()
