#!/usr/bin/env python3
"""
Hochaufgeloeste Nahbereichs-Zerstaeubung am A-Wickelkopf (konstant 20.000 1/min, 0,25 mm/Zelle!):
  - 4,8x feiner linear (110x feineres Volumen!) als die Vollmotor-Simulation (1,20 mm):
    loest echten Strahlaufbruch, Spritzkrone, Ligamente & Tropfen bis ~0,55 mm auf den
    REALEN Kupfer-Hairpins (Coils_{A,B,C}_long.stl, direkt als TYPE_S gevoxelt!) auf.
  - Sektor: 56 mm (radial) x 52 mm (tangential) x 48 mm (axial) = 224x208x192 = 8,95 Mio. Zellen
    (~0,85 GB VRAM auf RTX 3090!).
  - Misst echte Tropfengroessenverteilung (Connected Components -> d_eq Histogramm + Sauter-Durchmesser D32),
    spezifische Oberflaeche S/V [m^2/L], Weber-Zahl We & benetzte Kupferflaeche!
  - Rendert ein rauscharmes 1920x1080-Hero-Standbild (512 spp) + 1280x720-Video (80 Frames @ 20 fps,
    128 spp) direkt mit Blender 4 Cycles CUDA (ohne OIDN, flaechengetreu).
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


def read_stl_tris(path: Path):
    with open(path, "rb") as f:
        f.read(80)
        n = struct.unpack("<I", f.read(4))[0]
        raw = np.fromfile(f, dtype=np.dtype([
            ("n", "<f4", (3,)), ("v0", "<f4", (3,)), ("v1", "<f4", (3,)), ("v2", "<f4", (3,)), ("a", "<u2")
        ]), count=n)
    return raw


def write_local_sector_stl(stl_paths, out_path: Path, ang_deg: float, s_rng, t_rng, z_rng, clip: bool = False):
    """Dreht reale Hairpin-STLs in das lokale Sektor-System (x=s_rad, y=t_tan, z=z_ax).
    clip=False behaelt VOLLSTAENDIGE, wasserdichte Dreiecksmeshes (nur per AABB vorgefiltert),
    damit FluidX3D & Blender keinerlei offene Schnittkanten sehen!"""
    a = math.radians(ang_deg)
    ca, sa = math.cos(a), math.sin(a)

    def xform(v):
        s =  v[:, 0] * ca + v[:, 1] * sa
        t = -v[:, 0] * sa + v[:, 1] * ca
        z =  v[:, 2]
        return np.stack([s, t, z], axis=1).astype(np.float32)

    kept_chunks = []
    pad = 12.0 if not clip else 4.0
    for p in stl_paths:
        raw = read_stl_tris(Path(p))
        v0 = xform(raw["v0"])
        v1 = xform(raw["v1"])
        v2 = xform(raw["v2"])
        n  = xform(raw["n"])
        if clip:
            xs = np.stack([v0[:, 0], v1[:, 0], v2[:, 0]], axis=1)
            ys = np.stack([v0[:, 1], v1[:, 1], v2[:, 1]], axis=1)
            zs = np.stack([v0[:, 2], v1[:, 2], v2[:, 2]], axis=1)
            m = (
                (xs.max(1) >= s_rng[0] - pad) & (xs.min(1) <= s_rng[1] + pad) &
                (ys.max(1) >= t_rng[0] - pad) & (ys.min(1) <= t_rng[1] + pad) &
                (zs.max(1) >= z_rng[0] - pad) & (zs.min(1) <= z_rng[1] + pad)
            )
            if not m.any():
                continue
            out = np.empty(int(m.sum()), dtype=raw.dtype)
            out["n"], out["v0"], out["v1"], out["v2"], out["a"] = n[m], v0[m], v1[m], v2[m], 0
        else:
            out = np.empty(len(raw), dtype=raw.dtype)
            out["n"], out["v0"], out["v1"], out["v2"], out["a"] = n, v0, v1, v2, 0
        kept_chunks.append(out)

    total = sum(len(c) for c in kept_chunks)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(b"Hairpin fine atomization sector".ljust(80, b"\x00"))
        f.write(struct.pack("<I", total))
        for c in kept_chunks:
            f.write(c.tobytes())
    return total


def write_setup_cpp(fx_dir: Path, out_raw: Path, cfg: dict):
    nx, ny, nz = cfg["nx"], cfg["ny"], cfg["nz"]
    cell = cfg["cell_mm"]
    bx, by, bz = cfg["bx"], cfg["by"], cfg["bz"]
    n_bilder = cfg["n_bilder"]
    schritte = cfg["schritte"]

    # Strahl tritt aus der Rotor-Endscheibe bei (s=73, t=0, z=123) aus und trifft
    # schraeg-tangential (20.000 rpm relative Umfangskomponente + radiales Abschleudern!)
    # direkt die reale Kupfer-Hairpin-Krone bei (s=103, t=+6, z=133)!
    ox_mm, oy_mm, oz_mm = 73.0, -1.5, 126.0
    tx_mm, ty_mm, tz_mm = 104.0, +0.5, 134.0
    vx, vy, vz = tx_mm - ox_mm, ty_mm - oy_mm, tz_mm - oz_mm
    vmag = math.sqrt(vx * vx + vy * vy + vz * vz)
    dx, dy, dz = vx / vmag, vy / vmag, vz / vmag
    ox, oy, oz = (ox_mm - bx) / cell, (oy_mm - by) / cell, (oz_mm - bz) / cell

    cpp = f"""// ALTERED SOURCE VERSION of FluidX3D (ProjectPhysX) — run_wickelkopf_zerstaeubung_fein.py
#include "setup.hpp"
#include <cstdio>
#include <cmath>
#include <vector>
#include <fstream>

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
    const float SI_U     = 26.0f;       // 20.000 rpm Endscheiben-Strahl + Umfangsschlupf [m/s]!
    const float D_NOZ_MM = 2.8f;        // 11,2 Zellen/Duese -> scharfe Spritzkrone & Sekundaertropfen!
    const float LBM_U    = 0.115f;
    const ulong N_BILDER = {n_bilder}ull;
    const ulong SCHRITTE = {schritte}ull;
    const float OX = {ox:.4f}f, OY = {oy:.4f}f, OZ = {oz:.4f}f;
    const float DX = {dx:.6f}f, DY = {dy:.6f}f, DZ = {dz:.6f}f;
    const string STL = "../stl/hairpin_sector.stl";
    const string AUS = "{out_raw}";

    units.set_m_kg_s(1.0f/(0.001f*CELL_MM), LBM_U, 1.0f, 1.0f, SI_U, SI_RHO);
    const float lbm_nu    = fmaxf(0.0045f, units.nu(SI_NU));
    const float lbm_sigma = units.sigma(SI_SIGMA);
    // Effektive Fliehkraft + tangentiale Windage-Scherung bei 20.000 rpm (s_rad = +X!)
    const float lbm_f_rad = units.f(SI_RHO, 420.0f);  // sanfte radiale Abschleuderkomponente

    printf("\\nFX3D_STAGE:Fein-Sektor %ux%ux%u (%.3f mm/Zelle, D=%.1f mm, U=%.1f m/s, We=%.0f, Re=%.0f)\\n",
           Nx, Ny, Nz, CELL_MM, D_NOZ_MM, SI_U,
           units.si_We(0.001f*D_NOZ_MM, SI_U, SI_RHO, SI_SIGMA),
           units.si_Re(0.001f*D_NOZ_MM, SI_U, SI_NU));
    fflush(stdout);

    LBM lbm(Nx, Ny, Nz, lbm_nu, +lbm_f_rad, 0.0f, 0.0f, lbm_sigma);

    const float3 versatz = float3(-BOX_MIN_X/CELL_MM, -BOX_MIN_Y/CELL_MM, -BOX_MIN_Z/CELL_MM);
    Mesh* netz = read_stl(get_exe_path()+STL, 1.0f/CELL_MM, float3x3(1.0f), versatz);
    lbm.voxelize_mesh_on_device(netz, TYPE_S);

    const float r_loch = 0.5f * D_NOZ_MM / CELL_MM;
    const float r_wand = r_loch + 2.2f;

    parallel_for(lbm.get_N(), [&](ulong n) {{
        uint x=0u, y=0u, z=0u; lbm.coordinates(n, x, y, z);
        if(x==0u||x==Nx-1u||y==0u||y==Ny-1u||z==0u||z==Nz-1u) {{
            lbm.flags[n] = TYPE_S; return;
        }}
        // Duesenhuelse + TYPE_E|TYPE_F Dauerstrahl (10,4 Zellen Durchmesser!)
        const float px = (float)x - OX, py = (float)y - OY, pz = (float)z - OZ;
        const float s_back = -(px*DX + py*DY + pz*DZ);
        const float qx = px + s_back*DX, qy = py + s_back*DY, qz = pz + s_back*DZ;
        const float rr = sqrtf(qx*qx + qy*qy + qz*qz);
        if(s_back >= 0.0f && s_back <= 8.0f && rr >= r_loch && rr <= r_wand) {{
            lbm.flags[n] = TYPE_S; return;
        }}
        if(s_back >= 6.0f && s_back <= 8.5f && rr < r_loch) {{
            lbm.flags[n] = TYPE_S; return;
        }}
        if(s_back >= 1.0f && s_back < 6.0f && rr < r_loch) {{
            lbm.flags[n] = TYPE_E | TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.rho[n]   = 1.0f;
            lbm.u.x[n]   = LBM_U * DX;
            lbm.u.y[n]   = LBM_U * DY;
            lbm.u.z[n]   = LBM_U * DZ;
            return;
        }}
        if(s_back >= -4.0f && s_back < 1.0f && rr < r_loch) {{
            lbm.flags[n] = TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.u.x[n]   = LBM_U * DX;
            lbm.u.y[n]   = LBM_U * DY;
            lbm.u.z[n]   = LBM_U * DZ;
            return;
        }}
        // Vorgefuellter Strahlkern mit leichter Wellenstoerung (realistische primaere Strahl-Instabilitaet!)
        const float s_fwd = -s_back;
        if(s_fwd > 4.0f && s_fwd < 48.0f && rr < r_loch * (0.94f + 0.06f * sinf(0.45f * s_fwd)) && !(lbm.flags[n]&TYPE_S)) {{
            lbm.flags[n] = TYPE_F;
            lbm.phi[n]   = 1.0f;
            lbm.u.x[n]   = LBM_U * DX;
            lbm.u.y[n]   = LBM_U * DY;
            lbm.u.z[n]   = LBM_U * DZ;
            return;
        }}
        // Aeusserer Druckablauf bei x=Nx-2 (Richtung Gehaeusewand)
        if(x >= Nx - 3u && !(lbm.flags[n]&TYPE_S)) {{
            lbm.flags[n] = TYPE_E;
            lbm.u.x[n]   = 0.030f;
        }}
    }});

    lbm.run(0u);
    lbm.flags.read_from_device();

    std::ofstream kw(AUS + "/kennwerte.json");
    kw << "{{\\"reihe\\":[";
    const double mm3 = (double)CELL_MM*(double)CELL_MM*(double)CELL_MM;
    const double dA_m2 = ((double)CELL_MM*1.0e-3)*((double)CELL_MM*1.0e-3);
    const double k_si_u = (double)units.si_u(1.0f);
    Clock uhr;
    std::vector<unsigned char> phi_box;

    for(ulong k=0ull; k<=N_BILDER; k++) {{
        if(k > 0ull) lbm.run(SCHRITTE);
        lbm.phi.read_from_device();
        lbm.flags.read_from_device();
        lbm.u.read_from_device();

        double oel = 0.0, u_sum = 0.0, u_max = 0.0;
        ulong nass = 0ull, haft = 0ull, n_iface = 0ull;
        uint x0 = Nx, y0 = Ny, z0 = Nz, x1 = 0u, y1 = 0u, z1 = 0u;
        for(uint z=0u; z<Nz; z++) {{
            for(uint y=0u; y<Ny; y++) {{
                for(uint x=0u; x<Nx; x++) {{
                    const ulong n = lbm.index(x, y, z);
                    const uchar fl = lbm.flags[n];
                    if(fl & TYPE_S) continue;
                    if(fl & TYPE_I) n_iface++;
                    const float p = lbm.phi[n];
                    if(p <= 0.02f) continue;
                    oel += (double)p;
                    if(x<x0) x0=x; if(x>x1) x1=x;
                    if(y<y0) y0=y; if(y>y1) y1=y;
                    if(z<z0) z0=z; if(z>z1) z1=z;
                    if(p > 0.5f) {{
                        nass++;
                        const double u_si = sqrt((double)lbm.u.x[n]*lbm.u.x[n] + (double)lbm.u.y[n]*lbm.u.y[n] + (double)lbm.u.z[n]*lbm.u.z[n]) * k_si_u;
                        u_sum += u_si;
                        if(u_si > u_max) u_max = u_si;
                        if(x>0u&&x<Nx-1u&&y>0u&&y<Ny-1u&&z>0u&&z<Nz-1u) {{
                            if((lbm.flags[lbm.index(x-1u,y,z)]&TYPE_S)||(lbm.flags[lbm.index(x+1u,y,z)]&TYPE_S)||
                               (lbm.flags[lbm.index(x,y-1u,z)]&TYPE_S)||(lbm.flags[lbm.index(x,y+1u,z)]&TYPE_S)||
                               (lbm.flags[lbm.index(x,y,z-1u)]&TYPE_S)||(lbm.flags[lbm.index(x,y,z+1u)]&TYPE_S)) haft++;
                        }}
                    }}
                }}
            }}
        }}
        const double oel_mm3 = oel * mm3;
        const double sv_m2_l = (oel_mm3 > 1.0) ? (((double)n_iface * dA_m2) / (oel_mm3 * 1.0e-6)) : 0.0;
        const double u_mean = (nass > 0ull) ? (u_sum / (double)nass) : 0.0;

        char fn[512];
        snprintf(fn, sizeof(fn), "%s/phi_%04lu.bin", AUS.c_str(), (unsigned long)k);
        if(FILE* fp = fopen(fn, "wb")) {{
            uint hdr[6] = {{0u, 0u, 0u, 0u, 0u, 0u}};
            if(x0<=x1 && y0<=y1 && z0<=z1) {{
                const uint bx0=(x0>=2u)?x0-2u:0u, by0=(y0>=2u)?y0-2u:0u, bz0=(z0>=2u)?z0-2u:0u;
                const uint bx1=(x1+2u<Nx)?x1+2u:Nx-1u, by1=(y1+2u<Ny)?y1+2u:Ny-1u, bz1=(z1+2u<Nz)?z1+2u:Nz-1u;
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
           << ",\\"oel_mm3\\":" << oel_mm3
           << ",\\"am_kupfer\\":" << haft
           << ",\\"n_iface\\":" << n_iface
           << ",\\"sv_m2_pro_l\\":" << sv_m2_l
           << ",\\"v_mean_ms\\":" << u_mean
           << ",\\"v_max_ms\\":" << u_max << "}}";
        kw << std::flush;
        printf("\\nFX3D_STEP:%lu/%lu (t=%.2f ms, oel=%.0f mm3, cu=%lu, S/V=%.2f m2/L)\\n",
               (unsigned long)k, (unsigned long)N_BILDER, 1000.0f*units.si_t(k*SCHRITTE), oel_mm3, (unsigned long)haft, sv_m2_l);
        fflush(stdout);
    }}

    const double sek = uhr.stop();
    const double mlups = (double)lbm.get_N()*(double)(N_BILDER*SCHRITTE)/sek/1.0e6;
    kw << "],\\"nx\\":" << Nx << ",\\"ny\\":" << Ny << ",\\"nz\\":" << Nz
       << ",\\"zelle_mm\\":" << CELL_MM << ",\\"zellen\\":" << lbm.get_N()
       << ",\\"mlups\\":" << mlups << ",\\"sekunden\\":" << sek
       << ",\\"we\\":" << units.si_We(0.001f*D_NOZ_MM, SI_U, SI_RHO, SI_SIGMA)
       << ",\\"re\\":" << units.si_Re(0.001f*D_NOZ_MM, SI_U, SI_NU)
       << ",\\"t_ende_ms\\":" << 1000.0f*units.si_t(N_BILDER*SCHRITTE) << "}}";
    kw.close();
    printf("\\nFX3D_STAGE:fertig: %.1f s, %.0f MLUPS\\nFX3D_DONE\\n", sek, mlups);
    fflush(stdout);
}}
"""
    (fx_dir / "src" / "setup.cpp").write_text(cpp, encoding="utf-8")


def analyze_droplets_and_vtk(raw_dir: Path, stl_dir: Path, cfg: dict):
    """Extrahiert VTK-STLs + misst echte Tropfengroessenverteilung (Connected Components -> d_eq, D32!)."""
    import vtk
    from vtk.util import numpy_support
    from scipy.ndimage import gaussian_filter, label

    stl_dir.mkdir(parents=True, exist_ok=True)
    for old in stl_dir.glob("oil_*.stl"):
        old.unlink()
    cell = cfg["cell_mm"]
    bx, by, bz = cfg["bx"], cfg["by"], cfg["bz"]
    cell_vol = cell ** 3
    bins = sorted(raw_dir.glob("phi_*.bin"))
    drop_series = []
    final_diameters = []

    t0 = time.time()
    n_ok = 0
    for idx, bf in enumerate(bins):
        out_stl = stl_dir / bf.name.replace("phi_", "oil_").replace(".bin", ".stl")
        with open(bf, "rb") as f:
            hdr = struct.unpack("<6I", f.read(24))
            x0, y0, z0, sx, sy, sz = hdr
            if sx == 0 or sy == 0 or sz == 0:
                continue
            buf = np.frombuffer(f.read(sx * sy * sz), dtype=np.uint8).astype(np.float32) / 255.0
        vol = buf.reshape((sz, sy, sx))

        # Echte 3D-Tropfen-Segmentierung auf phi > 0.35 (jede isolierte Insel < 500 mm^3 ist ein Tropfen/Ligament!)
        if idx % 2 == 0 or idx == len(bins) - 1:
            lbl, n_cc = label(vol > 0.35)
            counts = np.bincount(lbl.ravel())[1:]
            # Mindestgroesse 2 Voxel (d_eq >= 0,39 mm) -> Rauschfilter
            vols_mm3 = counts[counts >= 2] * cell_vol
            # Hauptstrahl ausschliessen (groesstes Objekt) fuer reine Tropfenstatistik
            if len(vols_mm3) > 1:
                vols_drops = np.sort(vols_mm3)[:-1]
                d_eq = (6.0 * vols_drops / math.pi) ** (1.0 / 3.0)
                d32 = float(np.sum(d_eq ** 3) / np.sum(d_eq ** 2))
                n_drops = int(len(d_eq))
                n_sub1 = int(np.sum(d_eq < 1.0))
                if idx == len(bins) - 1:
                    final_diameters = d_eq.tolist()
            else:
                d32, n_drops, n_sub1 = 0.0, 0, 0
            drop_series.append({"bild": idx, "n_tropfen": n_drops, "n_sub1mm": n_sub1, "d32_mm": round(d32, 3)})

        vol_s = gaussian_filter(vol, sigma=0.40)
        img = vtk.vtkImageData()
        img.SetDimensions(sx, sy, sz)
        img.SetSpacing(cell, cell, cell)
        img.SetOrigin(bx + (x0 + 0.5) * cell, by + (y0 + 0.5) * cell, bz + (z0 + 0.5) * cell)
        arr = numpy_support.numpy_to_vtk(vol_s.ravel(order="C"), deep=True, array_type=vtk.VTK_FLOAT)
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
        sm.SetNumberOfIterations(10)
        sm.SetPassBand(0.14)
        sm.NonManifoldSmoothingOn()
        sm.NormalizeCoordinatesOn()
        sm.Update()

        w = vtk.vtkSTLWriter()
        w.SetFileName(str(out_stl))
        w.SetFileTypeToBinary()
        w.SetInputConnection(sm.GetOutputPort())
        w.Write()
        n_ok += 1

    print(f"[VTK+DROPS] {n_ok}/{len(bins)} Isoflaechen in {time.time()-t0:.1f} s | Ende: {drop_series[-1] if drop_series else {}}", flush=True)
    return n_ok, drop_series, final_diameters


def write_plot(kw: dict, drop_series: list, final_d: list, out_png: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    reihe = kw.get("reihe") or []
    t_ms = np.array([r["t_ms"] for r in reihe])
    sv = np.array([r["sv_m2_pro_l"] for r in reihe])
    cu = np.array([r["am_kupfer"] for r in reihe])
    t_d = np.array([t_ms[min(len(t_ms) - 1, d["bild"])] for d in drop_series])
    n_dr = np.array([d["n_tropfen"] for d in drop_series])
    n_s1 = np.array([d["n_sub1mm"] for d in drop_series])
    d32 = np.array([d["d32_mm"] for d in drop_series])

    fig, axs = plt.subplots(2, 2, figsize=(13.2, 8.4), dpi=140)
    fig.suptitle(f"Hochaufgelöste Wickelkopf-Zerstäubung @ 20.000 1/min (0,25 mm/Zelle | We = {kw.get('we', 0):.0f} | Re = {kw.get('re', 0):.0f})", fontsize=12.5, fontweight="bold")

    ax = axs[0, 0]
    ax.plot(t_d, n_dr, lw=2.2, color="#1f77b4", label="Alle isolierten Tropfen (d ≥ 0,4 mm)")
    ax.plot(t_d, n_s1, lw=2.0, color="#ff7f0e", ls="--", label="Feintropfen (d < 1,0 mm)")
    ax.set_title("1. Anzahl abgelöster Tropfen über Zeit")
    ax.set_xlabel("Zeit [ms]"); ax.set_ylabel("Anzahl [-]")
    ax.grid(True, alpha=0.3); ax.legend(fontsize=8.5)

    ax = axs[0, 1]
    ax.plot(t_d, d32, lw=2.2, color="#d62728", label="Sauter-Durchmesser D32 [mm]")
    ax.set_title("2. Sauter-Durchmesser D32 der Tropfenwolke")
    ax.set_xlabel("Zeit [ms]"); ax.set_ylabel("D32 [mm]")
    ax.grid(True, alpha=0.3); ax.legend(fontsize=8.5)

    ax = axs[1, 0]
    if final_d:
        ax.hist(final_d, bins=np.linspace(0.35, min(5.0, max(final_d) + 0.3), 24), color="#2ca02c", edgecolor="#145a32", alpha=0.85)
    ax.set_title(f"3. Tropfengrößen-Histogramm am Ende (n = {len(final_d)})")
    ax.set_xlabel("Äquivalentdurchmesser d_eq [mm]"); ax.set_ylabel("Häufigkeit [-]")
    ax.grid(True, alpha=0.3)

    ax = axs[1, 1]
    l1 = ax.plot(t_ms, sv, lw=2.2, color="#9467bd", label="Spez. Oberfläche S/V [m²/L]")
    ax.set_title("4. Zerstäubung (S/V) & Kupfer-Benetzung")
    ax.set_xlabel("Zeit [ms]"); ax.set_ylabel("S/V [m²/L]", color="#9467bd")
    ax.grid(True, alpha=0.3)
    ax2 = ax.twinx()
    l2 = ax2.plot(t_ms, cu, lw=2.0, color="#e67e22", label="Benetzte Kupferzellen [-]")
    ax2.set_ylabel("Kupferzellen [-]", color="#e67e22")
    ax.legend(l1 + l2, [l.get_label() for l in (l1 + l2)], fontsize=8.5, loc="upper left")

    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(out_png, dpi=140)
    plt.close(fig)


def write_blender_script(path: Path):
    code = r'''
import os, sys, time, math
from pathlib import Path
import bpy
from mathutils import Vector, Matrix

SKILL_SCRIPTS = "/home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/blender-cad-rendering/scripts"
if SKILL_SCRIPTS not in sys.path:
    sys.path.insert(0, SKILL_SCRIPTS)

from cad_blender_utils import (
    configure_cycles_no_oidn,
    setup_studio_world_and_lights,
    make_mat,
    sharpen_cad_mesh,
    encode_mp4,
)

argv = sys.argv[sys.argv.index("--") + 1:]
coil_stl_a, coil_stl_b, coil_stl_c = argv[0], argv[1], argv[2]
oil_stl_dir, out_charts = argv[3], argv[4]
samples_vid, samples_hero = int(argv[5]), int(argv[6])
out_mp4_name = argv[7]

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
configure_cycles_no_oidn(scene, samples=samples_vid, adaptive_threshold=0.012, res_x=1280, res_y=720)
scene.cycles.transparent_max_bounces = 8
scene.cycles.max_bounces = 6
scene.cycles.diffuse_bounces = 2
scene.cycles.glossy_bounces = 3
scene.view_settings.exposure = -0.85
setup_studio_world_and_lights(scene, floor_z=0.100)
# Studio-Lampen fuer Nahbereichs-Makro drosseln -> sattes Kupfer statt ausgebleichtem Creme!
for lname, factor in (("Key", 0.30), ("Fill", 0.28), ("Rim", 0.45)):
    lo = bpy.data.objects.get(lname)
    if lo and lo.data:
        lo.data.energy *= factor
fmat = bpy.data.materials.get("StudioFloor")
if fmat and fmat.use_nodes:
    bs = fmat.node_tree.nodes.get("Principled BSDF")
    if bs:
        bs.inputs["Base Color"].default_value = (0.040, 0.048, 0.064, 1.0)
        bs.inputs["Roughness"].default_value = 0.88

MAT_CU_A = make_mat("CuA", (0.76, 0.30, 0.09), metal=0.90, rough=0.26, coat=0.14)
MAT_CU_B = make_mat("CuB", (0.64, 0.22, 0.06), metal=0.90, rough=0.28, coat=0.14)
MAT_CU_C = make_mat("CuC", (0.84, 0.36, 0.12), metal=0.90, rough=0.25, coat=0.14)
MAT_OIL  = make_mat("OilFine", (0.94, 0.36, 0.012), metal=0.04, rough=0.06, coat=1.0, emit=0.08)

def imp_coil(p, name, mat):
    bpy.ops.wm.stl_import(filepath=p, global_scale=0.001)
    o = bpy.context.active_object
    o.name = name
    s = float(o.scale.x)
    if s < 0.5:
        o.data.transform(Matrix.Scale(s, 4))
    o.scale = (1.0, 1.0, 1.0)
    o.data.update()
    o.data.materials.clear()
    o.data.materials.append(mat)
    sharpen_cad_mesh(o, angle_deg=24.0)
    return o

# Reale Kupfer-Hairpins bereits im lokalen Sektor-System (x=s_rad, y=t_tan, z=z_ax) [m]!
imp_coil(coil_stl_a, "HairpinsA", MAT_CU_A)
imp_coil(coil_stl_b, "HairpinsB", MAT_CU_B)
imp_coil(coil_stl_c, "HairpinsC", MAT_CU_C)

# Nah-Aufhellung direkt auf Strahl-Aufprall & Spritzkrone (seitlich-oben fuer 3D-Relief!)
ld = bpy.data.lights.new("MacroLight", type="AREA")
ld.energy = 1.6; ld.size = 0.09; ld.color = (1.0, 0.96, 0.90)
lo = bpy.data.objects.new("MacroLight", ld)
lo.visible_camera = False
lo.location = (0.052, -0.052, 0.178)
lo.rotation_euler = (Vector((0.099, 0.002, 0.133)) - lo.location).to_track_quat("-Z", "Y").to_euler()
scene.collection.objects.link(lo)

# Makro-Kamera aus der freien Rotorbohrung (r=81 mm < r_coil_min=98,6 mm -> 0 verdeckte Hairpins!)
# clip_start=0.002 verhindert Aufschneiden von Strahlspitze und Hairpins (Blender-Default ist 0.1 m!).
cam_data = bpy.data.cameras.new("Cam")
cam_data.lens = 36.0
cam_data.clip_start = 0.002
cam_data.clip_end = 5.0
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
tgt = Vector((0.098, 0.004, 0.139))
cam_obj.location = Vector((0.044, -0.054, 0.148))
cam_obj.rotation_euler = (tgt - cam_obj.location).to_track_quat("-Z", "Y").to_euler()

oil_files = sorted(Path(oil_stl_dir).glob("oil_*.stl"))
frame_dir = os.path.join(out_charts, "_frames_wk_zerstaeubung")
os.makedirs(frame_dir, exist_ok=True)
for old in Path(frame_dir).glob("f_*.png"):
    old.unlink()

hero_idx = min(len(oil_files) - 1, max(0, int(len(oil_files) * 0.85)))
only_hero = (len(argv) > 8 and argv[8] == "hero")
oil_obj = None
for i, ofp in enumerate(oil_files):
    if only_hero and i != hero_idx:
        continue
    if oil_obj is not None:
        old_me = oil_obj.data
        bpy.data.objects.remove(oil_obj, do_unlink=True)
        bpy.data.meshes.remove(old_me)
    bpy.ops.wm.stl_import(filepath=str(ofp), global_scale=0.001)
    oil_obj = bpy.context.active_object
    oil_obj.name = "OilAtomization"
    s = float(oil_obj.scale.x)
    if s < 0.5:
        oil_obj.data.transform(Matrix.Scale(s, 4))
    oil_obj.scale = (1.0, 1.0, 1.0)
    oil_obj.data.update()
    oil_obj.data.materials.clear()
    oil_obj.data.materials.append(MAT_OIL)
    for p in oil_obj.data.polygons:
        p.use_smooth = True

    if only_hero:
        scene.render.resolution_x = 1920
        scene.render.resolution_y = 1080
        scene.cycles.samples = samples_hero
        scene.cycles.adaptive_threshold = 0.008
        hero_png = os.path.join(out_charts, "wickelkopf_zerstaeubung_fein_still.png")
        scene.render.filepath = hero_png
        bpy.ops.render.render(write_still=True)
        print(f"[HERO] OK -> {hero_png}", flush=True)
        break

    fp = os.path.join(frame_dir, f"f_{i:03d}.png")
    scene.render.filepath = fp
    bpy.ops.render.render(write_still=True)

    if i == hero_idx:
        scene.render.resolution_x = 1920
        scene.render.resolution_y = 1080
        scene.cycles.samples = samples_hero
        scene.cycles.adaptive_threshold = 0.008
        hero_png = os.path.join(out_charts, "wickelkopf_zerstaeubung_fein_still.png")
        scene.render.filepath = hero_png
        bpy.ops.render.render(write_still=True)
        print(f"[HERO] OK -> {hero_png}", flush=True)
        scene.render.resolution_x = 1280
        scene.render.resolution_y = 720
        scene.cycles.samples = samples_vid
        scene.cycles.adaptive_threshold = 0.012

if not only_hero:
    encode_mp4(frame_dir, os.path.join(out_charts, out_mp4_name), fps=16, crf=18)
'''
    path.write_text(code, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--fx-dir", default=str(Path.home() / "fluidx3d_cae_rotoroel"))
    ap.add_argument("--bilder", type=int, default=80)
    ap.add_argument("--schritte", type=int, default=75)
    ap.add_argument("--samples-video", type=int, default=96)
    ap.add_argument("--samples-hero", type=int, default=384)
    ap.add_argument("--nur-render", action="store_true", help="Nur Blender neu rendern (vorhandene oil_stls nutzen)")
    ap.add_argument("--nur-hero", action="store_true", help="Nur Hero-Standbild neu rendern (Testlauf)")
    args = ap.parse_args()

    proj = Path.home() / "cae_projekte" / args.projekt
    stl_dir = proj / "cad_gehaeuse" / "stls"
    out_charts = proj / "charts"
    cfd_dir = proj / "cfd_wk_zerstaeubung"
    raw_dir = cfd_dir / "raw"
    oil_stl_dir = cfd_dir / "oil_stls"
    fx_dir = Path(args.fx_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    out_charts.mkdir(parents=True, exist_ok=True)

    loc_a = cfd_dir / "coil_a_full.stl"
    loc_b = cfd_dir / "coil_b_full.stl"
    loc_c = cfd_dir / "coil_c_full.stl"
    log_path = cfd_dir / "lauf.log"
    out_mp4 = "wickelkopf_zerstaeubung_fein_20krpm.mp4"
    bscript = cfd_dir / "render_wk_fein.py"

    if args.nur_render or args.nur_hero:
        write_blender_script(bscript)
        mode = "hero" if args.nur_hero else "all"
        with log_path.open("a", encoding="utf-8") as lf:
            print(f"[BLENDER] Re-Render ({mode}) aus vorhandenen oil_stls ...", flush=True)
            subprocess.run([
                "blender", "-b", "-P", str(bscript), "--",
                str(loc_a), str(loc_b), str(loc_c), str(oil_stl_dir), str(out_charts),
                str(args.samples_video), str(args.samples_hero), out_mp4, mode,
            ], stdout=lf, stderr=subprocess.STDOUT, check=True)
        print("[BLENDER] Fertig!", flush=True)
        return

    s_rng, t_rng, z_rng = (70.0, 126.0), (-26.0, 26.0), (112.0, 160.0)
    # VOLLSTAENDIGE, wasserdichte Hairpins fuer FluidX3D & Blender (0 offene Schnittkanten!)
    write_local_sector_stl([stl_dir / "Coils_A_long.stl"], loc_a, 250.0, s_rng, t_rng, z_rng, clip=False)
    write_local_sector_stl([stl_dir / "Coils_B_long.stl"], loc_b, 250.0, s_rng, t_rng, z_rng, clip=False)
    write_local_sector_stl([stl_dir / "Coils_C_long.stl"], loc_c, 250.0, s_rng, t_rng, z_rng, clip=False)
    n_tri = write_local_sector_stl([loc_a, loc_b, loc_c], fx_dir / "stl" / "hairpin_sector.stl", 0.0, (0, 200), (-100, 100), (0, 200), clip=False)
    print(f"[STL] Wasserdichte Hairpins (gedreht auf 250 deg): {n_tri} Dreiecke", flush=True)

    cfg = {
        "nx": 224, "ny": 208, "nz": 192,
        "cell_mm": 0.25,
        "bx": s_rng[0], "by": t_rng[0], "bz": z_rng[0],
        "n_bilder": args.bilder, "schritte": args.schritte,
    }
    for f in raw_dir.glob("phi_*.bin"):
        f.unlink()
    write_setup_cpp(fx_dir, raw_dir, cfg)
    with log_path.open("w", encoding="utf-8") as lf:
        print(f"[FX3D] Kompiliere & starte Fein-Zerstaeubung ({cfg['nx']}x{cfg['ny']}x{cfg['nz']}, 0,25 mm/Zelle, 20.000 rpm) ...", flush=True)
        subprocess.run(["bash", "make.sh"], cwd=str(fx_dir), stdout=lf, stderr=subprocess.STDOUT, check=True)
        subprocess.run([str(fx_dir / "bin" / "FluidX3D")], cwd=str(fx_dir / "bin"), stdout=lf, stderr=subprocess.STDOUT, check=True)

    n_oil, drop_series, final_d = analyze_droplets_and_vtk(raw_dir, oil_stl_dir, cfg)
    if n_oil == 0:
        raise RuntimeError("Keine VTK-Oel-STLs erzeugt!")

    kw = json.loads((raw_dir / "kennwerte.json").read_text(encoding="utf-8"))
    plot_png = out_charts / "wickelkopf_zerstaeubung_fein_analyse.png"
    write_plot(kw, drop_series, final_d, plot_png)

    bscript = cfd_dir / "render_wk_fein.py"
    write_blender_script(bscript)
    out_mp4 = "wickelkopf_zerstaeubung_fein_20krpm.mp4"
    with log_path.open("a", encoding="utf-8") as lf:
        print("[BLENDER] Rendere Makro-Zerstaeubung (80 Frames @ 96 spp + 1920x1080 Hero @ 384 spp) ...", flush=True)
        subprocess.run([
            "blender", "-b", "-P", str(bscript), "--",
            str(loc_a), str(loc_b), str(loc_c), str(oil_stl_dir), str(out_charts),
            str(args.samples_video), str(args.samples_hero), out_mp4,
        ], stdout=lf, stderr=subprocess.STDOUT, check=True)

    last = kw["reihe"][-1]
    d_last = drop_series[-1] if drop_series else {}
    erg = {
        "projekt": args.projekt,
        "zelle_mm": 0.25,
        "gitter": [cfg["nx"], cfg["ny"], cfg["nz"]],
        "zellen_mio": round(cfg["nx"] * cfg["ny"] * cfg["nz"] / 1e6, 2),
        "mlups": round(float(kw.get("mlups", 0.0)), 1),
        "t_ende_ms": round(float(kw.get("t_ende_ms", 0.0)), 2),
        "weber": round(float(kw.get("we", 0.0)), 0),
        "reynolds": round(float(kw.get("re", 0.0)), 0),
        "oel_ende_mm3": round(float(last.get("oel_mm3", 0.0)), 1),
        "am_kupfer_zellen": int(last.get("am_kupfer", 0)),
        "sv_ende_m2_pro_l": round(float(last.get("sv_m2_pro_l", 0.0)), 2),
        "n_tropfen_ende": d_last.get("n_tropfen", 0),
        "n_sub1mm_ende": d_last.get("n_sub1mm", 0),
        "d32_mm": d_last.get("d32_mm", 0.0),
        "plot": str(plot_png),
        "still": str(out_charts / "wickelkopf_zerstaeubung_fein_still.png"),
        "mp4": str(out_charts / out_mp4),
    }
    erg_path = out_charts / "wickelkopf_zerstaeubung_fein_ergebnis.json"
    erg_path.write_text(json.dumps(erg, indent=2, ensure_ascii=False), encoding="utf-8")

    # Block 2: Maschinenlesbares Uebergabe-JSON fuer den Mikro-Luftspalt-Streifen (0,05 mm/Zelle)
    handoff_dir = proj / "cfd_handoff"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    d_arr = np.asarray(final_d, dtype=np.float64) if final_d else np.asarray([], dtype=np.float64)
    d_arr = d_arr[np.isfinite(d_arr) & (d_arr > 0.0)]
    hist_bins = [
        (0.0, 0.65, 0.45),
        (0.65, 1.05, 0.85),
        (1.05, 1.50, 1.25),
        (1.50, 99.0, 1.80),
    ]
    n_tot_d = float(len(d_arr))
    hist_klassen = []
    for lo, hi, rep in hist_bins:
        cnt = int(np.sum((d_arr >= lo) & (d_arr < hi))) if n_tot_d > 0.0 else 0
        hist_klassen.append({"d_rep_mm": rep, "anteil": round((cnt / n_tot_d) if n_tot_d > 0.0 else 0.0, 4)})
    handoff = {
        "schema_version": "1.0",
        "projekt": args.projekt,
        "quelle": "run_wickelkopf_zerstaeubung_fein.py",
        "geometrie_stand": "runde_u_krone_v2",
        "betriebspunkt": {
            "rpm": 20000.0,
            "u_strahl_ms": 26.0,
            "d_duese_mm": 2.8,
            "rho_oel_kgm3": 845.0,
            "nu_oel_m2s": 8.0e-6,
            "sigma_oel_Nm": 0.029,
        },
        "direkt_aufgeloest_0_25mm": {
            "zelle_mm": 0.25,
            "t_ende_ms": round(float(kw.get("t_ende_ms", 0.0)), 2),
            "weber": round(float(kw.get("we", 0.0)), 1),
            "reynolds": round(float(kw.get("re", 0.0)), 1),
            "n_tropfen": int(len(d_arr)),
            "n_sub1mm": int(np.sum(d_arr < 1.0)) if n_tot_d > 0.0 else 0,
            "d32_mm": round(float(d_last.get("d32_mm", 0.0)), 3),
            "sv_m2_pro_l": round(float(last.get("sv_m2_pro_l", 0.0)), 2),
            "oel_mm3": round(float(last.get("oel_mm3", 0.0)), 1),
            "am_kupfer_zellen": int(last.get("am_kupfer", 0)),
            "v_mean_ms": round(float(last.get("v_mean_ms", 0.0)), 3),
            "v_max_ms": round(float(last.get("v_max_ms", 0.0)), 3),
            "d_eq_mm": [round(float(x), 3) for x in d_arr.tolist()],
            "histogramm_klassen_mm": hist_klassen,
        },
        "modellannahme_sekundaerzerfall": {
            "hinweis": "NICHT direkt durch 0,25 mm Gitter aufgeloest! Parametrische Nebel-Fraktion fuer Luftspalt-Eintritt.",
            "verteilung": "Rosin-Rammler",
            "klassen_um": [
                {"d_um": 25.0, "anteil_nebel": 0.30},
                {"d_um": 60.0, "anteil_nebel": 0.35},
                {"d_um": 120.0, "anteil_nebel": 0.25},
                {"d_um": 400.0, "anteil_nebel": 0.10},
            ],
            "nebel_volumenanteil_luft_default": 0.015,
        },
    }
    handoff_path = handoff_dir / "wickelkopf_to_luftspalt.json"
    handoff_path.write_text(json.dumps(handoff, indent=2, ensure_ascii=False), encoding="utf-8")
    erg["handoff_json"] = str(handoff_path)
    erg_path.write_text(json.dumps(erg, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(erg, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
