"""**Luftspalt-Strömung mit Ölnebel in FluidX3D** (Taylor-Couette · LBM · GPU).

Simuliert einen periodischen Umfangs-/Axial-Ausschnitt des E-Maschinen-Luftspalts:
- **Stehender Stator** (`TYPE_S`, u = 0) mit realen **Statornutschlitzen**
- **Drehender Rotor** (`TYPE_S` mit `MOVING_BOUNDARIES`, Umfangsgeschwindigkeit u_theta)
- **Turbulente Luftströmung** (`SUBGRID` Smagorinsky-Lilly-LES, Taylor-Wirbel)
- **Öltröpfchen in der Luft (Ölnebel)** über `PARTICLES` + `VOLUME_FORCE` + `FORCE_FIELD`
  (2-Wege-Kopplung & radiale Zentrifugal-Abscheidung Richtung Statorwand/Nutschlitz)

Abgrenzung (ehrlich ausgewiesen):
- Gerechnet wird ein **abgewickelter, periodischer Luftspalt-Kanal** (2–3 Nutteilungen
  Umfang × Luftspalt + Nutschlitz × Axialfenster), da die Vollmaschine bei 0,08 mm/Zelle
  > 400 GB VRAM bräuchte.
- ``PARTICLES`` bildet **Ölnebel-Tröpfchentransport** ab (Bahnen, Zentrifugal-Abscheidung,
  Einwirbelung in Nutschlitze), aber **keinen geschlossenen Wand-Ölfilm** und keinen
  Tropfenzerfall; die analytische Luft-Reibleistung (Wendt/Vrancik) steht als Referenz daneben.

Lizenz FluidX3D (ProjectPhysX): nicht kommerziell, nicht militärisch, kein KI-Training
auf dem Quelltext; geänderte Fassungen (`setup.cpp`) offenlegen, Lizenzhinweis bleibt stehen.
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import shutil
import subprocess
import time
from typing import Any

import numpy as np

import fluidx3d_runner as FR


# Separate Arbeitskopie, damit Wickelkopf-Spritzöl (SURFACE) und Luftspalt-Ölnebel
# (MOVING_BOUNDARIES + SUBGRID + PARTICLES) ihre übersetzten Binaries behalten.
HEIM_LUFTSPALT = os.path.expanduser(
    os.environ.get("CAE_FLUIDX3D_HEIM_LUFTSPALT", "~/fluidx3d_cae_luftspalt")
)

DEFINES_LUFTSPALT_AN = (
    "MOVING_BOUNDARIES",
    "SUBGRID",
    "PARTICLES",
    "VOLUME_FORCE",
    "FORCE_FIELD",
    "EQUILIBRIUM_BOUNDARIES",
    "FP16S",
)
DEFINES_LUFTSPALT_AUS = (
    "SURFACE",
    "GRAPHICS",
    "INTERACTIVE_GRAPHICS",
    "FP16C",
    "TEMPERATURE",
    "BENCHMARK",
)

# Luft-Stoffwerte bei ~80 °C (typ. Luftspalt)
NU_LUFT_M2S = 2.10e-5
RHO_LUFT_KGM3 = 0.995
C_SCHALL_MS = 376.0
# Speicherbedarf je Zelle bei FP16S + FORCE_FIELD + SUBGRID + MOVING_BOUNDARIES (~68 B/Zelle)
BYTES_JE_ZELLE = 68


def _klemm(val: Any, lo: float, hi: float, vorgabe: float) -> float:
    try:
        v = float(val)
        if not math.isfinite(v):
            return vorgabe
        return max(lo, min(hi, v))
    except (TypeError, ValueError):
        return vorgabe


def luftspalt_parameter(geom: dict[str, Any] | None, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Berechnet Gitter, Dimensionszahlen (Re, Ta, Ma), LBM-Skalierung und VRAM-Bedarf."""
    g = geom or {}
    c = cfg or {}

    stator_id = float(g.get("statorID") or 150.0)
    rotor_od = float(g.get("rotorOD") or (stator_id - 1.6))
    slots = max(6, int(g.get("slots") or 48))
    axial_len = float(g.get("axialLen") or g.get("axial_len") or 140.0)
    spalt_mm = max(0.35, min(6.0, float(c.get("spalt_mm") or max(0.5, (stator_id - rotor_od) / 2.0))))
    rotor_r_mm = max(20.0, rotor_od / 2.0)

    rpm = _klemm(c.get("rpm", g.get("rpm_to", 16000.0)), 500.0, 40000.0, 16000.0)
    omega = 2.0 * math.pi * rpm / 60.0
    u_theta_ms = omega * (rotor_r_mm * 1e-3)
    mach = u_theta_ms / C_SCHALL_MS

    # Kennzahlen Taylor-Couette (Luft bei ~80 °C)
    delta_m = spalt_mm * 1e-3
    r_m = rotor_r_mm * 1e-3
    re_spalt = u_theta_ms * delta_m / NU_LUFT_M2S
    taylor = (re_spalt ** 2) * (delta_m / r_m)
    if taylor < 1708.0:
        regime = "laminar (Couette)"
    elif taylor < 1.0e4:
        regime = "Taylor-Wirbel (laminar-zellulär)"
    else:
        regime = "hochturbulente Taylor-Wirbel (LES)"

    # Analytische Luft-Windage-Referenz nach Wendt (glatter Spalt, nur Luft)
    if re_spalt < 1e4:
        cf = 0.46 * ((delta_m / r_m) ** 0.25) / (max(re_spalt, 10.0) ** 0.5)
    else:
        cf = 0.073 * ((delta_m / r_m) ** 0.25) / (max(re_spalt, 10.0) ** 0.24)
    p_wind_luft_w = cf * math.pi * RHO_LUFT_KGM3 * (omega ** 3) * (r_m ** 4) * (axial_len * 1e-3)

    # Ausschnitt & Gitter
    ganze_laenge = bool(c.get("ganze_laenge", False))
    zellen_spalt_vorgabe = 8 if ganze_laenge else 12
    zellen_spalt = int(round(_klemm(c.get("zellen_spalt", zellen_spalt_vorgabe), 8, 20, zellen_spalt_vorgabe)))
    dx_mm = spalt_mm / float(zellen_spalt)
    n_nuten = int(round(_klemm(c.get("n_nuten", 2), 1, 4, 2)))
    nutteilung_mm = math.pi * stator_id / float(slots)
    umfang_mm = min(48.0, max(6.0, n_nuten * nutteilung_mm))
    nut_oeffnung_mm = _klemm(c.get("nut_oeffnung_mm", min(3.2, nutteilung_mm * 0.28)), 0.8, nutteilung_mm * 0.65, 2.2)
    nut_tasche_mm = _klemm(c.get("nut_tasche_mm", min(2.0 if ganze_laenge else 2.5, spalt_mm * 2.5)), 0.8, 5.0, 1.8 if ganze_laenge else 2.0)
    if ganze_laenge:
        axial_fenster_mm = max(10.0, min(300.0, axial_len))
    else:
        axial_fenster_mm = _klemm(c.get("axial_fenster_mm", 14.0), 4.0, max(60.0, min(300.0, axial_len)), 14.0)
        if axial_fenster_mm >= axial_len * 0.98:
            ganze_laenge = True
    u_axial_ms = _klemm(c.get("u_axial_ms", 12.0 if ganze_laenge else 2.0), 0.0, 35.0, 12.0 if ganze_laenge else 2.0)

    # Gittergrößen (auf Vielfache von 4 gerundet, VRAM-Schutz auf <= 26 Mio. Zellen bei Volllänge)
    nx = max(48, int(round(umfang_mm / dx_mm / 4.0)) * 4)
    ny_rotor = 2
    ny_tasche = max(8, int(round(nut_tasche_mm / dx_mm)))
    ny_stator_deck = 2
    ny = ny_rotor + zellen_spalt + ny_tasche + ny_stator_deck
    nz = max(32, int(round(axial_fenster_mm / dx_mm / 4.0)) * 4)

    max_z_default = 26.0 if ganze_laenge else 14.0
    max_zellen = int(_klemm(c.get("max_zellen_mio", max_z_default), 1.0, 60.0, max_z_default) * 1e6)
    zellen = nx * ny * nz
    if zellen > max_zellen:
        sk = (max_zellen / float(zellen)) ** (1.0 / 3.0)
        zellen_spalt = max(8, int(round(zellen_spalt * sk)))
        dx_mm = spalt_mm / float(zellen_spalt)
        ny_tasche = max(6, int(round(nut_tasche_mm / dx_mm)))
        ny = ny_rotor + zellen_spalt + ny_tasche + ny_stator_deck
        if ganze_laenge:
            # Volle Statorlänge IMMER 100 % erhalten; notfalls Nutzahl/Umfang anpassen
            nz = max(32, int(round(axial_fenster_mm / dx_mm / 4.0)) * 4)
            nx_max = max(48, int((max_zellen // max(1, ny * nz)) // 4) * 4)
            nx = min(max(48, int(round(umfang_mm / dx_mm / 4.0)) * 4), nx_max)
            umfang_mm = round(nx * dx_mm, 2)
        else:
            nx = max(48, int(round(nx * sk / 4.0)) * 4)
            nz = max(32, int(round(nz * sk / 4.0)) * 4)
        zellen = nx * ny * nz

    vram_mb = (zellen * BYTES_JE_ZELLE) / (1024.0 * 1024.0)
    # Vollmaschinen-Vergleich (ehrlich ausweisen!)
    voll_n_xy = int(math.ceil((stator_id + 10.0) / dx_mm))
    voll_n_z = int(math.ceil(axial_len / dx_mm))
    voll_zellen = voll_n_xy * voll_n_xy * voll_n_z
    voll_gb = (voll_zellen * BYTES_JE_ZELLE) / (1024.0 ** 3)

    # LBM-Skalierung (strikt inkompressibel stabil: u_lbm <= 0.12)
    u_lbm = _klemm(c.get("u_lbm", 0.10), 0.04, 0.14, 0.10)
    u_axial_lbm = min(0.05, u_lbm * (u_axial_ms / max(u_theta_ms, 1.0)))
    dx_m = dx_mm * 1e-3
    dt_s = (u_lbm * dx_m) / max(u_theta_ms, 1e-3)
    # LBM-Viskosität (mit SUBGRID-LES und tau >= 0.524 frei von Wand-Schachbrett-Oszillation)
    nu_lbm = max(0.008, (u_lbm * float(zellen_spalt)) / max(re_spalt, 10.0))

    dauer_default = 0.8 if ganze_laenge else 1.2
    dauer_ms = _klemm(c.get("dauer_ms", dauer_default), 0.2, 10.0, dauer_default)
    schritte_gesamt = max(600, min(36000, int(round((dauer_ms * 1e-3) / dt_s))))
    bilder_default = 96 if ganze_laenge else 18
    bilder = int(round(_klemm(c.get("bilder", bilder_default), 4, 180, bilder_default)))
    schritte_je_bild = max(20, schritte_gesamt // bilder)
    schritte_gesamt = schritte_je_bild * bilder
    dauer_real_ms = schritte_gesamt * dt_s * 1e3

    n_part_default = 18000 if ganze_laenge else 6000
    n_partikel = int(round(_klemm(c.get("n_partikel", n_part_default), 200, 60000, n_part_default)))
    # Effektive Zentrifugal-Volumenkraft in +Y (Richtung Stator) für dichtere Öltröpfchen
    # a_r = u_theta^2 / R_r -> in LBM-Einheiten a_lbm = u_lbm^2 / (R_r / dx)
    a_zentr_lbm = (u_lbm ** 2) / max(10.0, rotor_r_mm / dx_mm)
    fy_lbm = min(2.0e-5, max(1.0e-7, a_zentr_lbm * 0.25))
    partikel_rho = _klemm(c.get("partikel_rho", 1.8), 1.05, 5.0, 1.8)
    fps_default = 24 if ganze_laenge else 10
    fps = int(round(_klemm(c.get("fps", fps_default), 2, 30, fps_default)))

    return {
        "rpm": round(rpm, 1),
        "statorID_mm": round(stator_id, 2),
        "rotorOD_mm": round(rotor_od, 2),
        "rotor_r_mm": round(rotor_r_mm, 2),
        "slots": slots,
        "axialLen_mm": round(axial_len, 1),
        "ganze_laenge": ganze_laenge,
        "spalt_mm": round(spalt_mm, 3),
        "u_theta_ms": round(u_theta_ms, 2),
        "u_axial_ms": round(u_axial_ms, 2),
        "mach": round(mach, 3),
        "re_spalt": round(re_spalt, 1),
        "taylor": round(taylor, 1),
        "regime": regime,
        "p_wind_luft_W": round(p_wind_luft_w, 1),
        "n_nuten": n_nuten,
        "nutteilung_mm": round(nutteilung_mm, 2),
        "nut_oeffnung_mm": round(nut_oeffnung_mm, 2),
        "nut_tasche_mm": round(nut_tasche_mm, 2),
        "umfang_mm": round(umfang_mm, 2),
        "axial_fenster_mm": round(axial_fenster_mm, 2),
        "zellen_spalt": zellen_spalt,
        "dx_mm": round(dx_mm, 4),
        "nx": nx, "ny": ny, "nz": nz,
        "ny_rotor": ny_rotor, "ny_tasche": ny_tasche,
        "zellen": zellen,
        "vram_mb": round(vram_mb, 1),
        "vollmaschine_gb": round(voll_gb, 1),
        "u_lbm": round(u_lbm, 4),
        "u_axial_lbm": round(u_axial_lbm, 5),
        "nu_lbm": round(nu_lbm, 6),
        "dt_us": round(dt_s * 1e6, 4),
        "fy_lbm": fy_lbm,
        "partikel_rho": round(partikel_rho, 2),
        "n_partikel": n_partikel,
        "schritte_gesamt": schritte_gesamt,
        "schritte_je_bild": schritte_je_bild,
        "bilder": bilder,
        "dauer_ms": round(dauer_real_ms, 3),
        "fps": fps,
    }


def setup_code_luftspalt(p: dict[str, Any], ausgabe_dir: str) -> str:
    """Erzeugt den vollständigen C++-Quelltext `src/setup.cpp` für FluidX3D
    (Taylor-Couette-Luftspalt + Statornutschlitze + Lagrange-Öltröpfchen)."""
    out_esc = ausgabe_dir.replace("\\", "/").replace('"', '\\"')
    y_gap0 = int(p["ny_rotor"])
    y_gap1 = y_gap0 + int(p["zellen_spalt"])
    y_slot_top = y_gap1 + int(p["ny_tasche"])
    slot_pitch_cells = max(8.0, float(p["nx"]) / float(p["n_nuten"]))
    slot_open_cells = max(3.0, float(p["nut_oeffnung_mm"]) / float(p["dx_mm"]))

    return f'''// GEAENDERTE FASSUNG von FluidX3D (ProjectPhysX) — erzeugt von cae_orchestrator/ema_fluidx3d_luftspalt.py
// Lizenz FluidX3D: nicht kommerziell, nicht militaerisch, kein KI-Training auf dem Quelltext.
// Fall: Periodischer E-Maschinen-Luftspalt (Taylor-Couette + Statornutschlitze + Oelnebel-Partikel)
// Extensions: MOVING_BOUNDARIES, SUBGRID, PARTICLES, VOLUME_FORCE, FORCE_FIELD, EQUILIBRIUM_BOUNDARIES, FP16S

#include "setup.hpp"
#include <cstdio>
#include <cmath>
#include <vector>
#include <string>

void main_setup() {{
    const uint Nx = {int(p["nx"])}u;
    const uint Ny = {int(p["ny"])}u;
    const uint Nz = {int(p["nz"])}u;
    const float nu = {float(p["nu_lbm"]):.7f}f;
    const float u_rot = {float(p["u_lbm"]):.6f}f;
    const float u_ax = {float(p["u_axial_lbm"]):.6f}f;
    const float fy = {float(p["fy_lbm"]):.8e}f;
    const uint N_part = {int(p["n_partikel"])}u;
    const float p_rho = {float(p["partikel_rho"]):.3f}f;
    const uint y_gap0 = {y_gap0}u;
    const uint y_gap1 = {y_gap1}u;
    const uint y_slot_top = {y_slot_top}u;
    const float pitch_c = {slot_pitch_cells:.4f}f;
    const float open_c  = {slot_open_cells:.4f}f;
    const float u_scale = {float(p["u_theta_ms"]) / max(float(p["u_lbm"]), 1e-6):.5f}f;
    const float dt_ms   = {float(p["dt_us"]) * 1e-3:.7f}f;
    const uint n_bilder = {int(p["bilder"])}u;
    const uint step_per = {int(p["schritte_je_bild"])}u;
    const std::string outdir = "{out_esc}";

    printf("FX3D_STAGE:Initialisiere Luftspalt-LBM (%ux%ux%u, %u Oeltroepfchen)...\\n", Nx, Ny, Nz, N_part);
    fflush(stdout);

    // Effektiver axialer Druckgradient (Couette-Poiseuille-Gleichgewicht), damit die
    // axiale Durchstroemung u_ax auch ueber 150 mm engen Spalt (L/delta > 200) stabil bleibt
    const bool ax_flow = (u_ax > 1e-6f);
    const float fz_poiseuille = ax_flow
        ? fminf(4.0e-5f, 12.0f * nu * u_ax / fmaxf(16.0f, (float)((y_gap1 - y_gap0) * (y_gap1 - y_gap0))))
        : 0.0f;

    LBM lbm(Nx, Ny, Nz, nu, 0.0f, fy, fz_poiseuille, N_part, p_rho);

    // 1) Geometrie: Rotor unten (y < y_gap0, bewegt mit +u_rot in X),
    //    Luftspalt (y_gap0 <= y < y_gap1), Statorzaehne & Nutschlitze oben (y >= y_gap1).
    //    X ist periodisch (Umfang); Z ist periodisch bei u_ax==0, sonst TYPE_E Ein-/Auslass.
    parallel_for(lbm.get_N(), [&](ulong n) {{
        uint x = 0u, y = 0u, z = 0u;
        lbm.coordinates(n, x, y, z);
        if (y < y_gap0) {{
            lbm.flags[n] = TYPE_S;
            lbm.u.x[n] = u_rot;
            lbm.u.y[n] = 0.0f;
            lbm.u.z[n] = 0.0f;
            return;
        }}
        if (y >= y_slot_top) {{
            lbm.flags[n] = TYPE_S;
            return;
        }}
        if (y >= y_gap1) {{
            const float local_x = fmodf((float)x, pitch_c);
            const float mid_x = 0.5f * pitch_c;
            const bool in_slot = (fabsf(local_x - mid_x) <= 0.5f * open_c);
            if (!in_slot) {{
                lbm.flags[n] = TYPE_S;
                return;
            }}
        }}
        // Fluide Zelle: lineares Couette-Startprofil + physikalische Taylor-Wirbel-Anregung (lambda ~ 2*delta)
        if (y < y_gap1) {{
            const float frac = 1.0f - (float)(y - y_gap0) / (float)(y_gap1 - y_gap0);
            const float k_taylor = 3.14159f / fmaxf(4.0f, (float)(y_gap1 - y_gap0));
            const float k_hel = 6.28318f / fmaxf(16.0f, pitch_c);
            lbm.u.x[n] = 0.55f * u_rot * frac;
            lbm.u.y[n] = 0.008f * u_rot * sinf(k_taylor * (float)z + 0.35f * k_hel * (float)x) * sinf(3.14159f * frac)
                       + 0.003f * u_rot * sinf(0.25f * k_taylor * (float)z) * sinf(3.14159f * frac);
            lbm.u.z[n] = u_ax * (0.4f + 0.6f * sinf(3.14159f * frac))
                       + 0.006f * u_rot * cosf(k_taylor * (float)z + 0.35f * k_hel * (float)x) * cosf(3.14159f * frac);
        }} else {{
            lbm.u.x[n] = 0.0f;
            lbm.u.y[n] = 0.0f;
            lbm.u.z[n] = 0.25f * u_ax;
        }}
        if (ax_flow && (z == 0u || z == Nz - 1u)) {{
            lbm.flags[n] = TYPE_E;
        }}
    }});

    // 2) Oeltroepfchen gleichmaessig im Luftspalt aussaeen (Koordinaten zentriert um 0)
    uint seed = 1337u;
    const float hx = 0.5f * (float)Nx;
    const float hy = 0.5f * (float)Ny;
    const float hz = 0.5f * (float)Nz;
    for (ulong i = 0ull; i < lbm.particles->length(); i++) {{
        const float gx = random(seed, (float)Nx - 2.0f) + 1.0f;
        const float gy = (float)y_gap0 + 0.5f + random(seed, (float)(y_gap1 - y_gap0) - 1.0f);
        const float gz = random(seed, (float)Nz - 2.0f) + 1.0f;
        lbm.particles->x[i] = gx - hx;
        lbm.particles->y[i] = gy - hy;
        lbm.particles->z[i] = gz - hz;
    }}

    // Festkoerper-Schnitt (x, y) bei z = Nz/2 einmal sichern
    {{
        std::vector<unsigned char> fest(Nx * Ny, 0);
        const uint zmid = Nz / 2u;
        for (uint y = 0u; y < Ny; y++) {{
            for (uint x = 0u; x < Nx; x++) {{
                const ulong idx = lbm.index(x, y, zmid);
                fest[y * Nx + x] = (lbm.flags[idx] == TYPE_S) ? (y < y_gap0 ? 2 : 1) : 0;
            }}
        }}
        FILE* ff = fopen((outdir + "/fest_xy.bin").c_str(), "wb");
        if (ff) {{ fwrite(fest.data(), 1, fest.size(), ff); fclose(ff); }}
    }}

    lbm.run(0u);
    printf("FX3D_STAGE:Rechne %u Zeitschritte (%u Ausgabebilder)...\\n", n_bilder * step_per, n_bilder);
    fflush(stdout);

    struct FrameStat {{
        float t_ms;
        float u_mean_ms;
        float u_max_ms;
        float v_taylor_ms;
        float frac_rotor;
        float frac_gap;
        float frac_stator;
        float frac_slot;
    }};
    std::vector<FrameStat> stats;
    stats.reserve(n_bilder);

    const uint zmid = Nz / 2u;
    // Axial-Radial-Schnitt mitten durch Statornut 1 (x = 0.5 * pitch_c), damit
    // Nutschlitz-Rezirkulation & Oeltroepfchen-Abscheidung ueber die ganze Laenge sichtbar sind!
    const uint x_slot = (uint)fminf((float)(Nx - 1u), fmaxf(1.0f, 0.5f * pitch_c));
    const uint ymid_gap = y_gap0 + (y_gap1 - y_gap0) / 2u;
    std::vector<float> vel_xy(Nx * Ny, 0.0f);
    std::vector<float> vel_yz(Ny * Nz, 0.0f);
    std::vector<float> vel_xz(Nx * Nz, 0.0f);
    std::vector<float> part_buf(3u * N_part, 0.0f);

    for (uint b = 0u; b < n_bilder; b++) {{
        lbm.run(step_per);
        lbm.u.read_from_device();
        lbm.particles->read_from_device();

        // 1) (x, y) Geschwindigkeits-Schnitt + Luftspalt-Mittelwerte
        double sum_u = 0.0, sum_vr = 0.0;
        float max_u = 0.0f;
        ulong cnt_gap = 0ull;
        for (uint y = 0u; y < Ny; y++) {{
            for (uint x = 0u; x < Nx; x++) {{
                const ulong idx = lbm.index(x, y, zmid);
                const float ux = lbm.u.x[idx];
                const float uy = lbm.u.y[idx];
                const float uz = lbm.u.z[idx];
                const float umag = sqrtf(ux * ux + uy * uy + uz * uz) * u_scale;
                vel_xy[y * Nx + x] = umag;
                if (y >= y_gap0 && y < y_gap1) {{
                    sum_u += (double)(ux * u_scale);
                    sum_vr += (double)(fabsf(uy) * u_scale);
                    if (umag > max_u) max_u = umag;
                    cnt_gap++;
                }}
            }}
        }}
        // 2) (y, z) Axial-Radial-Schnitt durch Statornut 1 ueber die volle Axiallaenge (Taylor-Wirbel sqrt(uy^2+uz^2))
        for (uint z = 0u; z < Nz; z++) {{
            for (uint y = 0u; y < Ny; y++) {{
                const ulong idx = lbm.index(x_slot, y, z);
                const float uy = lbm.u.y[idx];
                const float uz = lbm.u.z[idx];
                vel_yz[z * Ny + y] = sqrtf(uy * uy + uz * uz) * u_scale;
            }}
        }}
        // 3) (x, z) Abgewickelte Luftspalt-Mittelflaeche ueber die gesamte Laenge (helikale Stroemung)
        for (uint z = 0u; z < Nz; z++) {{
            for (uint x = 0u; x < Nx; x++) {{
                const ulong idx = lbm.index(x, ymid_gap, z);
                const float ux = lbm.u.x[idx];
                const float uy = lbm.u.y[idx];
                const float uz = lbm.u.z[idx];
                vel_xz[z * Nx + x] = sqrtf(ux * ux + uy * uy + uz * uz) * u_scale;
            }}
        }}
        // 4) Oeltroepfchen-Verteilung auswerten
        ulong c_rot = 0ull, c_gap = 0ull, c_stat = 0ull, c_slot = 0ull;
        const float y_rot_hi  = (float)y_gap0 + 0.25f * (float)(y_gap1 - y_gap0);
        const float y_stat_lo = (float)y_gap1 - 0.25f * (float)(y_gap1 - y_gap0);
        for (uint i = 0u; i < N_part; i++) {{
            const float gx = lbm.particles->x[i] + hx;
            const float gy = lbm.particles->y[i] + hy;
            const float gz = lbm.particles->z[i] + hz;
            part_buf[3u * i + 0u] = gx;
            part_buf[3u * i + 1u] = gy;
            part_buf[3u * i + 2u] = gz;
            if (gy >= (float)y_gap1) c_slot++;
            else if (gy >= y_stat_lo) c_stat++;
            else if (gy <= y_rot_hi) c_rot++;
            else c_gap++;
        }}

        char fn[512];
        snprintf(fn, sizeof(fn), "%s/vel_xy_%04u.bin", outdir.c_str(), b);
        if (FILE* f = fopen(fn, "wb")) {{ fwrite(vel_xy.data(), sizeof(float), vel_xy.size(), f); fclose(f); }}
        snprintf(fn, sizeof(fn), "%s/vel_yz_%04u.bin", outdir.c_str(), b);
        if (FILE* f = fopen(fn, "wb")) {{ fwrite(vel_yz.data(), sizeof(float), vel_yz.size(), f); fclose(f); }}
        snprintf(fn, sizeof(fn), "%s/vel_xz_%04u.bin", outdir.c_str(), b);
        if (FILE* f = fopen(fn, "wb")) {{ fwrite(vel_xz.data(), sizeof(float), vel_xz.size(), f); fclose(f); }}
        snprintf(fn, sizeof(fn), "%s/part_%04u.bin", outdir.c_str(), b);
        if (FILE* f = fopen(fn, "wb")) {{ fwrite(part_buf.data(), sizeof(float), part_buf.size(), f); fclose(f); }}

        const float inv_p = 100.0f / (float)(N_part > 0u ? N_part : 1u);
        stats.push_back(FrameStat{{
            (float)((b + 1u) * step_per) * dt_ms,
            (float)(sum_u / (double)(cnt_gap > 0ull ? cnt_gap : 1ull)),
            max_u,
            (float)(sum_vr / (double)(cnt_gap > 0ull ? cnt_gap : 1ull)),
            (float)c_rot * inv_p,
            (float)c_gap * inv_p,
            (float)c_stat * inv_p,
            (float)c_slot * inv_p
        }});
        printf("FX3D_STEP:%u/%u\\n", b + 1u, n_bilder);
        fflush(stdout);
    }}

    // Kennwerte-JSON schreiben
    FILE* fj = fopen((outdir + "/kennwerte.json").c_str(), "w");
    if (fj) {{
        const FrameStat& last = stats.back();
        fprintf(fj, "{{\\n");
        fprintf(fj, "  \\"u_mean_end_ms\\": %.3f,\\n", last.u_mean_ms);
        fprintf(fj, "  \\"u_max_end_ms\\": %.3f,\\n", last.u_max_ms);
        fprintf(fj, "  \\"v_taylor_end_ms\\": %.3f,\\n", last.v_taylor_ms);
        fprintf(fj, "  \\"tropfen_rotor_pct\\": %.2f,\\n", last.frac_rotor);
        fprintf(fj, "  \\"tropfen_spalt_pct\\": %.2f,\\n", last.frac_gap);
        fprintf(fj, "  \\"tropfen_statorwand_pct\\": %.2f,\\n", last.frac_stator);
        fprintf(fj, "  \\"tropfen_nutschlitz_pct\\": %.2f,\\n", last.frac_slot);
        fprintf(fj, "  \\"zeitreihe\\": [\\n");
        for (size_t i = 0; i < stats.size(); i++) {{
            const FrameStat& s = stats[i];
            fprintf(fj, "    {{\\"t_ms\\": %.4f, \\"u_mean_ms\\": %.3f, \\"u_max_ms\\": %.3f, "
                        "\\"v_taylor_ms\\": %.3f, \\"rotor_pct\\": %.2f, \\"spalt_pct\\": %.2f, "
                        "\\"stator_pct\\": %.2f, \\"slot_pct\\": %.2f}}%s\\n",
                    s.t_ms, s.u_mean_ms, s.u_max_ms, s.v_taylor_ms,
                    s.frac_rotor, s.frac_gap, s.frac_stator, s.frac_slot,
                    (i + 1 < stats.size()) ? "," : "");
        }}
        fprintf(fj, "  ]\\n}}\\n");
        fclose(fj);
    }}
    printf("FX3D_DONE\\n");
    fflush(stdout);
}}
'''


def _save_png_atomic(fig, out_path: str, dpi: int = 130) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = f"{out_path}.tmp.{os.getpid()}.png"
    try:
        fig.savefig(tmp, dpi=dpi, bbox_inches="tight", facecolor=fig.get_facecolor())
        os.replace(tmp, out_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return out_path


def _fig_to_b64(fig, dpi: int = 120) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", facecolor=fig.get_facecolor())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _render_luftspalt_frame_worker(job: dict[str, Any]) -> str:
    """Rendert ein einzelnes Video-Einzelbild (2-Panel kompakt oder 4-Panel Full-HD Volllänge)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.gridspec import GridSpec

    i = int(job["i"])
    n_tot = int(job["n_tot"])
    ausgabe_dir = job["ausgabe_dir"]
    idx_s = job["idx_s"]
    trail_idxs = job.get("trail_idxs") or []
    params = job["params"]
    zr = job["zr"]
    fest = np.fromfile(job["fest_p"], dtype=np.uint8).reshape((int(params["ny"]), int(params["nx"]))) \
        if os.path.isfile(job["fest_p"]) else np.zeros((int(params["ny"]), int(params["nx"])), dtype=np.uint8)
    vmax_sec = float(job["vmax_sec"])
    vxz_lo = float(job.get("vxz_lo", 0.0))
    vxz_hi = float(job.get("vxz_hi", max(10.0, float(params["u_theta_ms"]))))
    fp_out = job["fp_out"]

    nx, ny, nz = int(params["nx"]), int(params["ny"]), int(params["nz"])
    dx = float(params["dx_mm"])
    u_max_ref = max(10.0, float(params["u_theta_ms"]))
    lx_mm, ly_mm, lz_mm = nx * dx, ny * dx, nz * dx
    y_gap0_mm = int(params["ny_rotor"]) * dx
    y_gap1_mm = (int(params["ny_rotor"]) + int(params["zellen_spalt"])) * dx

    vxy = np.fromfile(os.path.join(ausgabe_dir, f"vel_xy_{idx_s}.bin"), dtype=np.float32).reshape((ny, nx))
    vyz_p = os.path.join(ausgabe_dir, f"vel_yz_{idx_s}.bin")
    vyz = np.fromfile(vyz_p, dtype=np.float32).reshape((nz, ny)) if os.path.isfile(vyz_p) else np.zeros((nz, ny), dtype=np.float32)
    vxz_p = os.path.join(ausgabe_dir, f"vel_xz_{idx_s}.bin")
    has_vxz = os.path.isfile(vxz_p)
    vxz = np.fromfile(vxz_p, dtype=np.float32).reshape((nz, nx)) if has_vxz else None
    part_p = os.path.join(ausgabe_dir, f"part_{idx_s}.bin")
    pts = np.fromfile(part_p, dtype=np.float32).reshape((-1, 3)) if os.path.isfile(part_p) else np.zeros((0, 3), dtype=np.float32)
    trail_pts: list[np.ndarray] = []
    for tidx in trail_idxs:
        pp = os.path.join(ausgabe_dir, f"part_{tidx}.bin")
        if os.path.isfile(pp):
            trail_pts.append(np.fromfile(pp, dtype=np.float32).reshape((-1, 3)))

    t_ms = zr[i]["t_ms"] if i < len(zr) else (i + 1) * float(params["dauer_ms"]) / max(1, n_tot)
    full_cinema = has_vxz and (bool(params.get("ganze_laenge")) or lz_mm >= 40.0)

    if not full_cinema:
        # Kompaktes 2-Panel-Layout (schnell für kleine Axialfenster & Offline-Tests)
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 4.6), dpi=120, gridspec_kw={"width_ratios": [1.35, 1.0]})
        fig.patch.set_facecolor("#0f172a")
        ax1.set_facecolor("#0f172a")
        v_plot = np.ma.masked_where(fest > 0, vxy)
        im1 = ax1.imshow(v_plot, origin="lower", aspect="auto", extent=[0, lx_mm, 0, ly_mm],
                         cmap="inferno", vmin=0.0, vmax=u_max_ref)
        solid_rgba = np.zeros((ny, nx, 4), dtype=np.float32)
        solid_rgba[fest == 1] = [0.28, 0.34, 0.42, 1.0]
        solid_rgba[fest == 2] = [0.15, 0.45, 0.72, 1.0]
        ax1.imshow(solid_rgba, origin="lower", aspect="auto", extent=[0, lx_mm, 0, ly_mm])
        if len(pts) > 0:
            sub = pts[:: max(1, len(pts) // 2500)]
            ax1.scatter(sub[:, 0] * dx, sub[:, 1] * dx, s=2.2, c="#fef08a", alpha=0.65, linewidths=0)
        cb1 = fig.colorbar(im1, ax=ax1, fraction=0.042, pad=0.02)
        cb1.set_label("|u| [m/s]", color="#cbd5e1", fontsize=8.5)
        cb1.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=7.5)
        ax1.set_title(f"Umfang × Radial (Rotor unten u={params['u_theta_ms']:.0f} m/s → Statornut oben)",
                      color="#f8fafc", fontsize=9.5, fontweight="bold")
        ax1.set_xlabel("Umfang x [mm]", color="#cbd5e1", fontsize=8.5)
        ax1.set_ylabel("Radial y [mm]", color="#cbd5e1", fontsize=8.5)
        ax1.tick_params(colors="#cbd5e1", labelsize=8)

        ax2.set_facecolor("#0f172a")
        im2 = ax2.imshow(vyz.T, origin="lower", aspect="auto", extent=[0, lz_mm, 0, ly_mm],
                         cmap="viridis", vmin=0.0, vmax=vmax_sec)
        if len(pts) > 0:
            sub = pts[:: max(1, len(pts) // 2500)]
            ax2.scatter(sub[:, 2] * dx, sub[:, 1] * dx, s=2.2, c="#fbbf24", alpha=0.6, linewidths=0)
        cb2 = fig.colorbar(im2, ax=ax2, fraction=0.048, pad=0.02)
        cb2.set_label("√(u_r²+u_z²) [m/s]", color="#cbd5e1", fontsize=8.5)
        cb2.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=7.5)
        ax2.set_title("Axial × Radial (Taylor-Wirbel & Ölnebel)", color="#f8fafc", fontsize=9.5, fontweight="bold")
        ax2.set_xlabel("Axial z [mm]", color="#cbd5e1", fontsize=8.5)
        ax2.set_ylabel("Radial y [mm]", color="#cbd5e1", fontsize=8.5)
        ax2.tick_params(colors="#cbd5e1", labelsize=8)
        fig.suptitle(
            f"FluidX3D Luftspalt + Ölnebel · {params['rpm']:.0f} 1/min · δ={params['spalt_mm']:.2f} mm · "
            f"Re={params['re_spalt']:.0f} · Ta={params['taylor']:.0f} · t={t_ms:.3f} ms",
            color="#f8fafc", fontsize=10.5, fontweight="bold", y=0.99,
        )
        fig.tight_layout(rect=[0, 0, 1, 0.94])
        _save_png_atomic(fig, fp_out, dpi=120)
        plt.close(fig)
        return fp_out

    # ── 4-PANEL FULL-HD ENGINEERING CINEMA (1920×1080 · GESAMTE STATORLÄNGE!) ─
    fig = plt.figure(figsize=(16.0, 9.0), dpi=120)  # exakt 1920 × 1080 px!
    fig.patch.set_facecolor("#090e1a")
    gs = GridSpec(3, 2, figure=fig, height_ratios=[1.05, 1.22, 1.13], width_ratios=[1.15, 1.0],
                  left=0.052, right=0.965, top=0.875, bottom=0.058, hspace=0.38, wspace=0.16)

    ax_axr = fig.add_subplot(gs[0, :])   # Oben vollbreit: Volle Axiallänge (z=0..150 mm) × Radial (y)
    ax_unw = fig.add_subplot(gs[1, :])   # Mitte vollbreit: Abgewickelter Luftspalt (z=0..150 mm) × Umfang (x)
    ax_xy  = fig.add_subplot(gs[2, 0])   # Unten links: Querschnitt Umfang × Radial (2 Statornuten)
    ax_tel = fig.add_subplot(gs[2, 1])   # Unten rechts: Live-Telemetrie mit wanderndem Zeitcursor

    # Animierte Rotor-Bewegungsphase (zeigt die echte Drehung bei 16.000 1/min!)
    rot_shift_mm = (t_ms * 1e-3 * float(params["u_theta_ms"]) * 1e3) % max(4.0, lx_mm / 6.0)
    step_p = max(1, len(pts) // 2600)
    sub = pts[::step_p] if len(pts) > 0 else pts
    sub_trails = [tp[::step_p] for tp in trail_pts if len(tp) == len(pts)]

    # ── PANEL 1: GESAMTE AXIALLÄNGE (z = 0..150 mm) × RADIAL (Schnitt mitten durch Statornut 1) ─
    ax_axr.set_facecolor("#0f172a")
    im_ax = ax_axr.imshow(vyz.T, origin="lower", aspect="auto",
                          extent=[0.0, lz_mm, 0.0, ly_mm], cmap="plasma", vmin=0.0, vmax=vmax_sec)
    # Rotor unten (drehend) & Statornut-Kopf ganz oben (stehend)
    ax_axr.axhspan(0.0, y_gap0_mm, facecolor="#1d4ed8", alpha=0.92, zorder=3)
    ax_axr.axhspan(ly_mm - 2.0 * dx, ly_mm, facecolor="#334155", alpha=0.92, zorder=3)
    ax_axr.axhline(y_gap0_mm, color="#60a5fa", lw=1.1, zorder=4)
    ax_axr.axhline(y_gap1_mm, color="#94a3b8", lw=0.9, ls="--", zorder=4)
    # Animierte Rotor-Bewegungsmarken am unteren Rand (visualisieren Rotation)
    tick_z = np.arange((i * 1.4) % 8.0, lz_mm, 8.0)
    ax_axr.scatter(tick_z, np.full_like(tick_z, y_gap0_mm * 0.5), s=10, marker=">", c="#93c5fd", alpha=0.88, zorder=5)
    if len(sub) > 0:
        ax_axr.scatter(sub[:, 2] * dx, sub[:, 1] * dx, s=2.6, c="#fde047", alpha=0.78, linewidths=0, zorder=6)
    cb_ax = fig.colorbar(im_ax, ax=ax_axr, fraction=0.018, pad=0.01)
    cb_ax.set_label("√(u_r²+u_z²) [m/s]", color="#cbd5e1", fontsize=8.0)
    cb_ax.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=7.2)
    ax_axr.set_title(
        f"1 · VOLLE STATORLÄNGE (z = 0 … {lz_mm:.0f} mm · DE → NDE · Schnitt durch Statornut 1): Axial-Durchströmung, Taylor-Wirbel & Öltröpfchen",
        color="#f8fafc", fontsize=9.4, fontweight="bold", loc="left", pad=5,
    )
    ax_axr.set_ylabel("Radial y [mm]", color="#cbd5e1", fontsize=8.3)
    ax_axr.set_xlim(0.0, lz_mm)
    ax_axr.set_ylim(0.0, ly_mm)
    ax_axr.tick_params(colors="#cbd5e1", labelsize=7.8)
    ax_axr.text(2.0, y_gap0_mm * 0.48, "ROTOR (drehend)", color="#eff6ff", fontsize=6.7, fontweight="bold", va="center", zorder=7)
    ax_axr.text(2.0, ly_mm - 0.14 * (ly_mm - y_gap1_mm), "STATORNUT-ÖFFNUNG (stehend)", color="#e2e8f0",
                fontsize=6.7, fontweight="bold", va="top",
                bbox={"boxstyle": "round,pad=0.16", "facecolor": "#0f172a", "edgecolor": "none", "alpha": 0.72}, zorder=7)

    # ── PANEL 2: ABGEWICKELTER LUFTSPALT ÜBER VOLLE 150 mm (z × x) + HELIKALE ÖLNEBEL-KOMETEN ─
    ax_unw.set_facecolor("#0f172a")
    im_unw = ax_unw.imshow(vxz.T, origin="lower", aspect="auto",
                           extent=[0.0, lz_mm, 0.0, lx_mm], cmap="inferno", vmin=vxz_lo, vmax=vxz_hi)
    # Statornutschlitz-Längskanten als gestrichelte Führungslinien über die vollen 150 mm
    pitch_mm = lx_mm / max(1, int(params["n_nuten"]))
    open_mm = float(params["nut_oeffnung_mm"])
    for k_sl in range(int(params["n_nuten"])):
        xm = (k_sl + 0.5) * pitch_mm
        ax_unw.axhline(xm - open_mm / 2.0, color="#38bdf8", lw=0.95, ls="--", alpha=0.72, zorder=3)
        ax_unw.axhline(xm + open_mm / 2.0, color="#38bdf8", lw=0.95, ls="--", alpha=0.72, zorder=3)
        ax_unw.text(lz_mm - 1.8, xm, f"Statornut {k_sl+1}", ha="right", va="center",
                    fontsize=6.8, fontweight="bold", color="#7dd3fc",
                    bbox={"boxstyle": "round,pad=0.14", "facecolor": "#0f172a", "edgecolor": "none", "alpha": 0.72}, zorder=7)

    # Leuchtende Öltröpfchen + mehrstufige helikale Kometenschweife (Vorbilder -> Jetzt!)
    step_com = max(1, len(pts) // 1300)
    com_now = pts[::step_com] if len(pts) > 0 else pts
    com_trails = [tp[::step_com] for tp in trail_pts if len(tp) == len(pts)]
    if len(com_now) > 0:
        chain = com_trails + [com_now]
        n_links = len(chain) - 1
        for k_l in range(n_links):
            p0, p1 = chain[k_l], chain[k_l + 1]
            dz_p = np.abs(p1[:, 2] - p0[:, 2])
            dx_p = np.abs(p1[:, 0] - p0[:, 0])
            ok_tr = (dz_p < nz * 0.20) & (dx_p < nx * 0.25)
            idx_tr = np.where(ok_tr)[0]
            if len(idx_tr) > 0:
                segs = np.stack([
                    np.column_stack([p0[idx_tr, 2] * dx, p0[idx_tr, 0] * dx]),
                    np.column_stack([p1[idx_tr, 2] * dx, p1[idx_tr, 0] * dx]),
                ], axis=1)
                frac_a = 0.22 + 0.52 * ((k_l + 1) / max(1, n_links))
                lw_a = 0.55 + 0.65 * ((k_l + 1) / max(1, n_links))
                ax_unw.add_collection(LineCollection(segs, colors="#fbbf24", linewidths=lw_a, alpha=frac_a, zorder=5))
        ax_unw.scatter(com_now[:, 2] * dx, com_now[:, 0] * dx, s=3.4, c="#fef9c3", alpha=0.88, linewidths=0, zorder=6)

    cb_unw = fig.colorbar(im_unw, ax=ax_unw, fraction=0.018, pad=0.01)
    cb_unw.set_label("|u| Spaltmitte [m/s]", color="#cbd5e1", fontsize=8.0)
    cb_unw.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=7.2)
    ax_unw.set_title(
        f"2 · ABGEWICKELTER LUFTSPALT ({lz_mm:.0f} mm × {lx_mm:.1f} mm · {params['n_nuten']} Statornuten): Helikale Öltröpfchen-Bahnen (u_θ={params['u_theta_ms']:.0f} m/s, u_ax={params['u_axial_ms']:.0f} m/s)",
        color="#f8fafc", fontsize=9.4, fontweight="bold", loc="left", pad=5,
    )
    ax_unw.set_xlabel("Axialposition z [mm]   (Antriebsseite DE = 0 mm  →  Nicht-Antriebsseite NDE = " + f"{lz_mm:.0f} mm)",
                      color="#cbd5e1", fontsize=8.3)
    ax_unw.set_ylabel("Umfang x [mm]", color="#cbd5e1", fontsize=8.3)
    ax_unw.set_xlim(0.0, lz_mm)
    ax_unw.set_ylim(0.0, lx_mm)
    ax_unw.tick_params(colors="#cbd5e1", labelsize=7.8)

    # ── PANEL 3: QUERSCHNITT UMFANG × RADIAL (2 Statornutschlitze + drehender Rotor) ─
    ax_xy.set_facecolor("#0f172a")
    v_plot = np.ma.masked_where(fest > 0, vxy)
    im_xy = ax_xy.imshow(v_plot, origin="lower", aspect="auto",
                         extent=[0.0, lx_mm, 0.0, ly_mm], cmap="inferno", vmin=0.0, vmax=u_max_ref)
    solid_rgba = np.zeros((ny, nx, 4), dtype=np.float32)
    solid_rgba[fest == 1] = [0.24, 0.30, 0.38, 1.0]
    solid_rgba[fest == 2] = [0.14, 0.42, 0.72, 1.0]
    ax_xy.imshow(solid_rgba, origin="lower", aspect="auto", extent=[0.0, lx_mm, 0.0, ly_mm])
    # Animierte Rotor-Pfeile (zeigen Umfangsbewegung nach rechts!)
    rx_ticks = np.arange(rot_shift_mm, lx_mm, max(3.5, lx_mm / 6.0))
    ax_xy.scatter(rx_ticks, np.full_like(rx_ticks, y_gap0_mm * 0.5), s=18, marker=">", c="#bae6fd", alpha=0.92, zorder=5)
    if len(pts) > 0:
        z_mm_all = pts[:, 2] * dx
        near = pts[np.abs(z_mm_all - lz_mm * 0.5) <= max(10.0, lz_mm * 0.12)]
        if len(near) > 1800:
            near = near[::max(1, len(near) // 1800)]
        ax_xy.scatter(near[:, 0] * dx, near[:, 1] * dx, s=3.4, c="#fef08a", alpha=0.80, linewidths=0, zorder=6)
    cb_xy = fig.colorbar(im_xy, ax=ax_xy, fraction=0.036, pad=0.02)
    cb_xy.set_label("|u| [m/s]", color="#cbd5e1", fontsize=8.0)
    cb_xy.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=7.2)
    ax_xy.set_title("3 · QUERSCHNITT (z = L/2): Couette-Profil & Einwirbelung in Statornuten",
                    color="#f8fafc", fontsize=9.2, fontweight="bold", loc="left", pad=5)
    ax_xy.set_xlabel("Umfang x [mm]", color="#cbd5e1", fontsize=8.2)
    ax_xy.set_ylabel("Radial y [mm]", color="#cbd5e1", fontsize=8.2)
    ax_xy.tick_params(colors="#cbd5e1", labelsize=7.8)

    # ── PANEL 4: LIVE-TELEMETRIE MIT WANDERNDEM ZEITCURSOR ──────────────────
    ax_tel.set_facecolor("#0f172a")
    if zr:
        ts_all = [r["t_ms"] for r in zr]
        ts_cur = ts_all[: i + 1]
        ax_tel.plot(ts_all, [r["rotor_pct"] for r in zr], color="#38bdf8", lw=0.8, alpha=0.25)
        ax_tel.plot(ts_all, [r["spalt_pct"] for r in zr], color="#4ade80", lw=0.8, alpha=0.25)
        ax_tel.plot(ts_all, [r["stator_pct"] for r in zr], color="#fbbf24", lw=0.8, alpha=0.25)
        ax_tel.plot(ts_all, [r["slot_pct"] for r in zr], color="#f87171", lw=0.8, alpha=0.25)

        ax_tel.plot(ts_cur, [r["rotor_pct"] for r in zr[: i + 1]], color="#38bdf8", lw=2.0, label="Rotornah (0–25 %)")
        ax_tel.plot(ts_cur, [r["spalt_pct"] for r in zr[: i + 1]], color="#4ade80", lw=2.0, label="Spaltmitte (25–75 %)")
        ax_tel.plot(ts_cur, [r["stator_pct"] for r in zr[: i + 1]], color="#fbbf24", lw=2.2, label="Statorwand (75–100 %)")
        ax_tel.plot(ts_cur, [r["slot_pct"] for r in zr[: i + 1]], color="#f87171", lw=2.2, label="In Statornutschlitz")
        ax_tel.axvline(t_ms, color="#f8fafc", lw=1.2, ls="--", alpha=0.85, zorder=5)

        cur = zr[min(i, len(zr) - 1)]
        ax_tel.text(
            0.02, 0.96,
            f"t = {t_ms:.3f} ms  |  u_θ = {cur['u_mean_ms']:.1f} m/s  |  |u_r| = {cur['v_taylor_ms']:.2f} m/s\n"
            f"Tröpfchen: Statorwand {cur['stator_pct']:.1f} % · Nutschlitz {cur['slot_pct']:.1f} %",
            transform=ax_tel.transAxes, ha="left", va="top",
            fontsize=7.5, fontweight="bold", color="#f8fafc",
            bbox={"boxstyle": "round,pad=0.28", "facecolor": "#1e293b", "edgecolor": "#38bdf8", "lw": 0.9}, zorder=8,
        )
        y_hi = max(84.0, max(r["spalt_pct"] for r in zr) * 1.42)
        ax_tel.set_xlim(0.0, max(ts_all[-1], 0.1))
        ax_tel.set_ylim(0.0, y_hi)
        ax_tel.legend(loc="center right", bbox_to_anchor=(0.99, 0.42), ncol=2, frameon=True,
                      facecolor="#1e293b", edgecolor="#334155", labelcolor="#e2e8f0", fontsize=7.1)
    ax_tel.grid(True, ls=":", color="#334155", alpha=0.65)
    ax_tel.set_title("4 · LIVE-KENNWERTE: Zentrifugal-Abscheidung der Öltröpfchen",
                     color="#f8fafc", fontsize=9.2, fontweight="bold", loc="left", pad=5)
    ax_tel.set_xlabel("Simulationszeit t [ms]", color="#cbd5e1", fontsize=8.2)
    ax_tel.set_ylabel("Öltröpfchen-Anteil [%]", color="#cbd5e1", fontsize=8.2)
    ax_tel.tick_params(colors="#cbd5e1", labelsize=7.8)

    # ── TOP-KOPFZEILE (sauber über Panel 1, garantiert 0 Überlappung!) ──────
    fig.text(
        0.5, 0.974,
        f"FluidX3D GPU-LBM · Luftspalt über gesamte Motorlänge ({lz_mm:.0f} mm) + Ölnebel ({params['n_partikel']:,} Tröpfchen)",
        ha="center", va="top", color="#f8fafc", fontsize=13.0, fontweight="bold",
    )
    fig.text(
        0.5, 0.938,
        f"n = {params['rpm']:.0f} 1/min · u_θ = {params['u_theta_ms']:.1f} m/s · δ = {params['spalt_mm']:.2f} mm · "
        f"Re = {params['re_spalt']:.0f} · Ta = {params['taylor']:.0f} · {params['nx']}×{params['ny']}×{params['nz']} "
        f"({params['zellen']/1e6:.1f} Mio. Zellen, {params['vram_mb']:.0f} MB VRAM) · Frame {i+1}/{n_tot} · t = {t_ms:.3f} ms",
        ha="center", va="top", color="#94a3b8", fontsize=8.8,
    )

    _save_png_atomic(fig, fp_out, dpi=120)
    plt.close(fig)
    return fp_out


def bilder_rendern_luftspalt(
    ausgabe_dir: str,
    params: dict[str, Any],
    frames_dir: str,
    charts_dir: str,
    progress_cb=None,
) -> dict[str, Any]:
    """Rendert Schnittbilder / Full-HD-Volllängen-Frames parallel, erzeugt H.264-MP4,
    kompaktes animiertes GIF und Kennwert-Zeitreihen-Chart."""
    from concurrent.futures import ProcessPoolExecutor
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    nx, ny, nz = int(params["nx"]), int(params["ny"]), int(params["nz"])
    os.makedirs(frames_dir, exist_ok=True)
    os.makedirs(charts_dir, exist_ok=True)

    fest_p = os.path.join(ausgabe_dir, "fest_xy.bin")
    vel_xy_files = sorted(f for f in os.listdir(ausgabe_dir) if f.startswith("vel_xy_") and f.endswith(".bin"))
    kw = {}
    kw_p = os.path.join(ausgabe_dir, "kennwerte.json")
    if os.path.isfile(kw_p):
        with open(kw_p, encoding="utf-8") as f:
            kw = json.load(f)
    zr = kw.get("zeitreihe") or []

    # Konstante Farbskalen über alle Frames (verhindert Flackern + maximaler Kontrast im Nut-Nachlauf!)
    vmax_sec = 5.0
    vxz_lo = max(0.0, float(params["u_theta_ms"]) * 0.28)
    vxz_hi = max(10.0, float(params["u_theta_ms"]) * 0.78)
    if vel_xy_files:
        probe_idx = vel_xy_files[max(0, (len(vel_xy_files) * 2) // 3)][len("vel_xy_"):-4]
        probe_p = os.path.join(ausgabe_dir, f"vel_yz_{probe_idx}.bin")
        if os.path.isfile(probe_p):
            probe = np.fromfile(probe_p, dtype=np.float32)
            if probe.size:
                vmax_sec = max(3.0, float(np.percentile(probe, 98.5)))
        pxz_p = os.path.join(ausgabe_dir, f"vel_xz_{probe_idx}.bin")
        if os.path.isfile(pxz_p):
            pxz = np.fromfile(pxz_p, dtype=np.float32)
            if pxz.size:
                p_lo = float(np.percentile(pxz, 2.0))
                p_hi = float(np.percentile(pxz, 98.5))
                if p_hi - p_lo > 2.0:
                    vxz_lo, vxz_hi = max(0.0, p_lo - 2.0), p_hi + 2.0

    jobs = []
    idx_list = [fn[len("vel_xy_"):-4] for fn in vel_xy_files]
    for i, idx_s in enumerate(idx_list):
        t_start = max(0, i - 3)
        jobs.append({
            "i": i,
            "n_tot": len(idx_list),
            "ausgabe_dir": ausgabe_dir,
            "idx_s": idx_s,
            "trail_idxs": idx_list[t_start:i],
            "params": params,
            "zr": zr,
            "fest_p": fest_p,
            "vmax_sec": vmax_sec,
            "vxz_lo": vxz_lo,
            "vxz_hi": vxz_hi,
            "fp_out": os.path.join(frames_dir, f"frame_{i:04d}.png"),
        })

    frame_paths: list[str] = []
    if len(jobs) >= 6:
        workers = max(2, min(8, os.cpu_count() or 4))
        with ProcessPoolExecutor(max_workers=workers) as ex:
            frame_paths = list(ex.map(_render_luftspalt_frame_worker, jobs))
    else:
        frame_paths = [_render_luftspalt_frame_worker(j) for j in jobs]

    last_b64 = ""
    if frame_paths:
        last_fp = frame_paths[-1]
        shutil.copy2(last_fp, os.path.join(charts_dir, "fx3d_luftspalt_feld.png"))
        with open(last_fp, "rb") as f_img:
            last_b64 = base64.b64encode(f_img.read()).decode("ascii")

    # Zeitreihen-Kennwert-Chart
    chart_b64 = ""
    if zr:
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(11.5, 4.2), dpi=130)
        fig.patch.set_facecolor("#ffffff")
        ts = [r["t_ms"] for r in zr]
        a1.plot(ts, [r["u_mean_ms"] for r in zr], color="#2563eb", lw=2.0, label="u_θ Mittel im Spalt")
        a1.plot(ts, [r["v_taylor_ms"] for r in zr], color="#ea580c", lw=1.8, ls="--", label="|u_r| Taylor-Sekundär")
        a1.axhline(0.5 * params["u_theta_ms"], color="#94a3b8", lw=1.0, ls=":", label=f"0,5·u_Rotor ({0.5*params['u_theta_ms']:.0f} m/s)")
        a1.set_title("Luftspalt-Geschwindigkeit & Taylor-Intensität", fontsize=9.8, fontweight="bold")
        a1.set_xlabel("Zeit [ms]"); a1.set_ylabel("Geschwindigkeit [m/s]")
        a1.grid(True, ls=":", alpha=0.6); a1.legend(fontsize=8)

        a2.plot(ts, [r["rotor_pct"] for r in zr], color="#0284c7", lw=1.8, label="Rotornah (0–25 %)")
        a2.plot(ts, [r["spalt_pct"] for r in zr], color="#16a34a", lw=1.8, label="Spaltmitte (25–75 %)")
        a2.plot(ts, [r["stator_pct"] for r in zr], color="#d97706", lw=2.0, label="Statorwand (75–100 %)")
        a2.plot(ts, [r["slot_pct"] for r in zr], color="#dc2626", lw=2.0, label="In Statornutschlitz")
        a2.set_title("Öltröpfchen-Verteilung (Zentrifugal-Abscheidung)", fontsize=9.8, fontweight="bold")
        a2.set_xlabel("Zeit [ms]"); a2.set_ylabel("Tröpfchenanteil [%]")
        a2.grid(True, ls=":", alpha=0.6); a2.legend(fontsize=8)

        fig.suptitle(
            f"FluidX3D Luftspalt-Kennwerte ({params['axial_fenster_mm']:.0f} mm) · "
            f"{params['rpm']:.0f} 1/min · P_Windage(Luft, ref) ≈ {params['p_wind_luft_W']:.0f} W",
            fontsize=10.5, fontweight="bold",
        )
        fig.tight_layout(rect=[0, 0, 1, 0.94])
        _save_png_atomic(fig, os.path.join(charts_dir, "fx3d_luftspalt_kennwerte.png"), dpi=130)
        chart_b64 = _fig_to_b64(fig, dpi=120)
        plt.close(fig)

    # H.264 Full-HD MP4 + optionales kompaktes animiertes GIF via ffmpeg
    video_path = None
    gif_path = None
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg and len(frame_paths) >= 2:
        fps_v = int(params.get("fps") or 24)
        mp4 = os.path.join(os.path.dirname(frames_dir), "anim.mp4")
        try:
            r = subprocess.run(
                [ffmpeg, "-y", "-framerate", str(fps_v),
                 "-i", os.path.join(frames_dir, "frame_%04d.png"),
                 "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                 "-c:v", "libx264", "-crf", "18", "-preset", "medium",
                 "-movflags", "+faststart", "-pix_fmt", "yuv420p", mp4],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120,
            )
            if r.returncode == 0 and os.path.isfile(mp4):
                video_path = mp4
                shutil.copy2(mp4, os.path.join(charts_dir, "fx3d_luftspalt_video.mp4"))
        except Exception:
            video_path = None

        # Kompaktes animiertes GIF (840 px breit, 12 fps, <= 4 MB) für direkte Doku-/README-Vorschau
        if len(frame_paths) >= 8:
            gif_out = os.path.join(charts_dir, "fx3d_luftspalt_oelnebel.gif")
            pal_p = os.path.join(frames_dir, "_palette.png")
            fps_g = min(12, fps_v)
            try:
                r1 = subprocess.run(
                    [ffmpeg, "-y", "-framerate", str(fps_v),
                     "-i", os.path.join(frames_dir, "frame_%04d.png"),
                     "-vf", f"fps={fps_g},scale=840:-1:flags=lanczos,palettegen=max_colors=96:stats_mode=diff",
                     pal_p],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                )
                if r1.returncode == 0 and os.path.isfile(pal_p):
                    r2 = subprocess.run(
                        [ffmpeg, "-y", "-framerate", str(fps_v),
                         "-i", os.path.join(frames_dir, "frame_%04d.png"),
                         "-i", pal_p,
                         "-lavfi", f"fps={fps_g},scale=840:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=3",
                         gif_out],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                    )
                    if r2.returncode == 0 and os.path.isfile(gif_out):
                        gif_path = gif_out
            except Exception:
                gif_path = None
            finally:
                if os.path.exists(pal_p):
                    try:
                        os.remove(pal_p)
                    except OSError:
                        pass

    charts_out = ["charts/fx3d_luftspalt_feld.png", "charts/fx3d_luftspalt_kennwerte.png"]
    if video_path:
        charts_out.append("charts/fx3d_luftspalt_video.mp4")
    if gif_path:
        charts_out.append("charts/fx3d_luftspalt_oelnebel.gif")

    return {
        "n_frames": len(frame_paths),
        "video_path": video_path,
        "gif_path": gif_path,
        "feld_b64": last_b64,
        "chart_b64": chart_b64,
        "charts": charts_out,
        "metrics": kw,
    }


def run_fluidx3d_luftspalt(
    payload: dict[str, Any],
    project_dir: str,
    progress_cb=None,
    cancel_cb=None,
) -> dict[str, Any]:
    """Führt den kompletten FluidX3D-Luftspalt-Ölnebel-Lauf auf der GPU aus."""
    def _log(msg: str, pct: int | None = None):
        if progress_cb:
            progress_cb(msg, pct)

    geom = (payload or {}).get("geom") or {}
    cfg = (payload or {}).get("luftspalt") or (payload or {}).get("fx3d_luftspalt") or {}
    params = luftspalt_parameter(geom, cfg)

    _log(
        f"🌬 Luftspalt-LBM: {params['rpm']:.0f} 1/min · u_θ={params['u_theta_ms']:.1f} m/s "
        f"(Ma={params['mach']:.2f}) · δ={params['spalt_mm']:.2f} mm · Re={params['re_spalt']:.0f} · "
        f"Ta={params['taylor']:.0f} ({params['regime']})",
        3,
    )
    _log(
        f"📐 Gitter: {params['nx']}×{params['ny']}×{params['nz']} = {params['zellen']/1e6:.2f} Mio. Zellen "
        f"(Δx={params['dx_mm']:.3f} mm, {params['vram_mb']:.0f} MB VRAM; Vollmotor wäre {params['vollmaschine_gb']:.0f} GB)",
        6,
    )

    heim, _ = FR.vorbereiten(
        progress_cb=_log,
        defines_an=DEFINES_LUFTSPALT_AN,
        defines_aus=DEFINES_LUFTSPALT_AUS,
        heim=HEIM_LUFTSPALT,
    )
    if cancel_cb and cancel_cb():
        raise RuntimeError("abgebrochen")

    work_dir = os.path.join(project_dir, "fluidx3d_luftspalt")
    ausgabe_dir = os.path.join(work_dir, "raw")
    frames_dir = os.path.join(work_dir, "frames")
    charts_dir = os.path.join(project_dir, "charts")
    os.makedirs(ausgabe_dir, exist_ok=True)

    code = setup_code_luftspalt(params, ausgabe_dir)
    with open(os.path.join(work_dir, "setup.cpp"), "w", encoding="utf-8") as f:
        f.write(code)

    comp = FR.uebersetzen(heim, code, progress_cb=_log)
    if not comp.get("ok"):
        raise RuntimeError(comp.get("error") or "FluidX3D-Übersetzung fehlgeschlagen")
    if cancel_cb and cancel_cb():
        raise RuntimeError("abgebrochen")

    t0 = time.time()
    run_res = FR.laufen(heim, ausgabe_dir, timeout=3600, progress_cb=_log)
    dauer_s = round(time.time() - t0, 1)
    if run_res.get("aborted"):
        raise RuntimeError("abgebrochen")
    if not run_res.get("ok"):
        raise RuntimeError(run_res.get("error") or "FluidX3D-Lauf fehlgeschlagen")

    _log("🎨 Rendere Schnittbilder, Taylor-Wirbel & Kennwert-Charts …", 88)
    vis = bilder_rendern_luftspalt(ausgabe_dir, params, frames_dir, charts_dir, progress_cb=_log)

    result = {
        "ok": True,
        "params": params,
        "metrics": vis["metrics"],
        "n_frames": vis["n_frames"],
        "laufzeit_s": dauer_s,
        "charts": vis["charts"],
        "has_video": bool(vis["video_path"]),
        "feld_b64": vis["feld_b64"],
        "chart_b64": vis["chart_b64"],
        "hinweis": (
            "Periodischer Luftspalt-Ausschnitt (MOVING_BOUNDARIES + SUBGRID + PARTICLES). "
            "Zeigt Taylor-Wirbel und Ölnebel-Tröpfchenbahnen/-Abscheidung; kein geschlossener "
            "Wand-Ölfilm. Analytische Luft-Reibleistung nach Wendt als Referenz."
        ),
    }
    # Kompakt persistieren (ohne riesige base64-Strings in results.json)
    meta_save = {k: v for k, v in result.items() if not k.endswith("_b64")}
    with open(os.path.join(work_dir, "result.json"), "w", encoding="utf-8") as f:
        json.dump(meta_save, f, ensure_ascii=False, indent=2)
    _log(f"✓ Luftspalt-LBM abgeschlossen in {dauer_s:.1f} s ({vis['n_frames']} Bilder).", 100)
    return result
