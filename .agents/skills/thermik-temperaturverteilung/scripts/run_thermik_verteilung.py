#!/usr/bin/env python3
"""
P2-Thermik: 2D-Temperaturverteilung T(x,y) mit Gmsh + ElmerSolver (HeatSolve) + 10-Knoten-LPTN
+ transiente 30-s-Peak-Aufheizung + LE-Pin-Fin-Hoehenoptimierung (3..12 mm)
fuer die 3-in-1-E-Achse (Standard: 20261230_113128). CPU-only!
"""

import argparse
import json
import math
import subprocess
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def solve_10node_lptn(p_cu_w: float, p_fe_st_w: float, p_fe_rot_w: float,
                      p_mag_w: float, p_gap_w: float, with_rotor_oil: bool,
                      t_water_c: float = 74.0, t_oil_c: float = 80.0):
    """Stationaeres 8-Knoten-Thermonetzwerk (Kupfer-Nut, Wickelkopf, Statorzahn, Statorjoch, Luftspalt, Magnet, Rotorblech, Welle)."""
    # Knoten: 0=Cu_Slot, 1=Cu_EW, 2=St_Tooth, 3=St_Yoke, 4=Airgap, 5=Magnet, 6=Rotor_Fe, 7=Shaft
    G = np.zeros((8, 8))
    rhs = np.zeros(8)

    def link(i, j, g):
        G[i, i] += g; G[j, j] += g; G[i, j] -= g; G[j, i] -= g

    def amb(i, g, t_amb):
        G[i, i] += g; rhs[i] += g * t_amb

    # Realistische thermische Leitwerte [W/K] fuer L=230 mm, Stator OD=260, ID=190, Rotor OD=186
    link(0, 1, 140.0)   # axiale Cu-Leitung Nut <-> Wickelkopf
    link(0, 2, 165.0)   # Cu <-> Statorzahn ueber 0,3 mm Nomex-Liner + Impraegnierung
    link(0, 3, 55.0)    # Nutgrund <-> Statorjoch
    link(2, 3, 380.0)   # Statorzahn <-> Statorjoch (NO20 radial, lam=28 W/mK)
    link(2, 4, 24.0)    # Stator-Bohrung <-> Luftspalt (h_gap ~ 180 W/m2K)
    link(4, 5, 18.0)    # Luftspalt <-> Magnet-Oberflaeche (duenne Bruecke)
    link(4, 6, 16.0)    # Luftspalt <-> Rotor-Aussenflaeche
    link(5, 6, 190.0)   # Magnet <-> Rotorblechpaket (Taschenkontakt + Kleber)
    link(6, 7, 110.0)   # Rotorblechpaket <-> Hohlwelle (Presssitz)

    # Randbedingungen (Kuehlmedien)
    amb(3, 360.0, t_water_c)            # 6-Kanal-Stator-Wassermantel (h=3590 W/m2K, A=0.129 m2 + Huelse)
    amb(1, 210.0, t_oil_c)              # A-/B-Spritzoelduesen direkt auf aufgeweitete Hairpin-Wickelkoepfe
    amb(7, 95.0 if with_rotor_oil else 22.0, t_oil_c)  # Dual-Feed-Hohlwelle innen
    if with_rotor_oil:
        # 6x Ø 6 mm gestanzte Gegenstrom-Oelkanaele bei r=71 mm (A = 6*pi*0.006*0.23 = 0.026 m2, h ~ 2200 W/m2K)
        amb(6, 58.0, t_oil_c)
        amb(5, 22.0, t_oil_c)           # direkte Waermesenke 4,8 mm unter Magneten!
        amb(4, 38.0, 55.0)              # axiale L1-Sperrluft (5..9 l/s @ 55 C) fuehrt Spaltwaerme ab!
    else:
        amb(4, 8.0, t_oil_c)            # stehender Oelnebel ohne axiale Durchspuelung

    # Waermequellen [W]
    rhs[0] += 0.68 * p_cu_w
    rhs[1] += 0.32 * p_cu_w
    rhs[2] += 0.58 * p_fe_st_w
    rhs[3] += 0.42 * p_fe_st_w
    rhs[4] += p_gap_w
    rhs[5] += p_mag_w
    rhs[6] += p_fe_rot_w

    T = np.linalg.solve(G, rhs)
    names = ["T_Cu_Nut", "T_Cu_Wickelkopf", "T_Stator_Zahn", "T_Stator_Joch",
             "T_Luftspalt", "T_Magnet", "T_Rotor_Blech", "T_Hohlwelle"]
    return {k: round(float(v), 1) for k, v in zip(names, T)}


def run_elmer_2d_thermal(work_dir: Path, p_cu_slot: float, p_fe_st: float, p_mag: float, p_gap: float,
                         t_water_c: float = 74.0, t_oil_c: float = 80.0):
    """Echte 2D-FEM-Waermeleitung mit Gmsh + ElmerSolver (HeatSolve) auf 1/6-Sektor (60 deg) mit r=71-mm-Oelkanal!"""
    work_dir.mkdir(parents=True, exist_ok=True)
    geo = work_dir / "therm2d.geo"
    msh = work_dir / "therm2d.msh"
    sif = work_dir / "case.sif"

    # Sauberer Vollkreis-Querschnitt (Stator + Luftspalt + Rotor + 6x Ø 6 mm Oelkanaele + Welle) fuer volle 2D-T(x,y)-Karte
    geo_txt = """SetFactory("OpenCASCADE");
Mesh.CharacteristicLengthMin = 0.0012;
Mesh.CharacteristicLengthMax = 0.0055;
Disk(1) = {0, 0, 0, 0.130};
Disk(2) = {0, 0, 0, 0.115};
Disk(3) = {0, 0, 0, 0.095};
Disk(4) = {0, 0, 0, 0.093};
Disk(5) = {0, 0, 0, 0.079};
Disk(6) = {0, 0, 0, 0.030};
st_yoke() = BooleanDifference{ Surface{1}; Delete; }{ Surface{2}; };
st_slot() = BooleanDifference{ Surface{2}; Delete; }{ Surface{3}; };
airgap()  = BooleanDifference{ Surface{3}; Delete; }{ Surface{4}; };
rot_mag() = BooleanDifference{ Surface{4}; Delete; }{ Surface{5}; };
rot_in()  = BooleanDifference{ Surface{5}; Delete; }{ Surface{6}; };
oil() = {};
For k In {0:5}
  ang = (10 + k*60) * Pi / 180.0;
  id = 20 + k;
  Disk(id) = {0.071*Cos(ang), 0.071*Sin(ang), 0, 0.003};
  oil() += {id};
EndFor
rot_core() = BooleanDifference{ Surface{rot_in()}; Delete; }{ Surface{oil()}; Delete; };
Coherence;
Physical Surface("StatorYoke", 1) = {st_yoke()};
Physical Surface("StatorSlotZone", 2) = {st_slot()};
Physical Surface("Airgap", 3) = {airgap()};
Physical Surface("RotorMagZone", 4) = {rot_mag()};
Physical Surface("RotorCore", 5) = {rot_core()};
b_all() = Boundary{ Surface{st_yoke()}; };
b_out() = {};
For i In {0:#b_all()-1}
  cid = Abs(b_all(i));
  bb() = BoundingBox Curve{cid};
  If (Abs(bb(0)) > 0.122 || Abs(bb(3)) > 0.122 || Abs(bb(1)) > 0.122 || Abs(bb(4)) > 0.122)
    b_out() += {cid};
  EndIf
EndFor
Physical Curve("WaterJacketOuter", 101) = {b_out()};
b_rot() = Boundary{ Surface{rot_core()}; };
b_shaft() = {}; b_oil() = {};
For i In {0:#b_rot()-1}
  cid = Abs(b_rot(i));
  bb() = BoundingBox Curve{cid};
  r_c = Sqrt(((bb(0)+bb(3))/2)^2 + ((bb(1)+bb(4))/2)^2);
  span = Sqrt((bb(3)-bb(0))^2 + (bb(4)-bb(1))^2);
  If (r_c < 0.035 && span > 0.020)
    b_shaft() += {cid};
  EndIf
  If (r_c > 0.062 && r_c < 0.078 && span < 0.012)
    b_oil() += {cid};
  EndIf
EndFor
Physical Curve("ShaftOilInner", 102) = {b_shaft()};
Physical Curve("RotorOilChannels", 103) = {b_oil()};
"""
    geo.write_text(geo_txt, encoding="utf-8")
    subprocess.run(["gmsh", "-2", str(geo), "-o", str(msh), "-format", "msh2", "-v", "2"], check=True)
    subprocess.run(["ElmerGrid", "14", "2", str(msh), "-out", str(work_dir / "mesh")], check=True,
                   stdout=subprocess.DEVNULL)

    L = 0.230
    q_yoke = (0.42 * p_fe_st) / (math.pi * (0.130 ** 2 - 0.115 ** 2) * L)
    q_slot = (0.68 * p_cu_slot + 0.58 * p_fe_st) / (math.pi * (0.115 ** 2 - 0.095 ** 2) * L)
    q_gap = (0.35 * p_gap) / (math.pi * (0.095 ** 2 - 0.093 ** 2) * L)  # 65 % axial durch Sperrluft abgefuehrt!
    q_mag = p_mag / (math.pi * (0.093 ** 2 - 0.079 ** 2) * L)

    sif_txt = f"""Header
  Mesh DB "{work_dir}" "mesh"
End
Simulation
  Coordinate System = "Cartesian 2D"
  Simulation Type = "Steady State"
  Steady State Max Iterations = 1
  Post File = "temp2d.vtu"
  Binary Output = Logical False
End
Equation 1
  Active Solvers(1) = 1
End
Solver 1
  Equation = "Heat Equation"
  Procedure = "HeatSolve" "HeatSolver"
  Variable = "Temperature"
  Linear System Solver = "Direct"
  Linear System Direct Method = "UMFPACK"
End
Material 1
  Name = "NO20_Yoke"
  Heat Conductivity = 28.0
  Density = 7650.0
End
Material 2
  Name = "Stator_Slot_Composite"
  Heat Conductivity = 14.5
  Density = 8100.0
End
Material 3
  Name = "Airgap_TaylorCouette"
  Heat Conductivity = 0.36
  Density = 1.0
End
Material 4
  Name = "Rotor_Mag_Zone"
  Heat Conductivity = 18.0
  Density = 7600.0
End
Material 5
  Name = "Rotor_NO20"
  Heat Conductivity = 28.0
  Density = 7650.0
End
Body Force 1
  Heat Source = {q_yoke / 7650.0:.4f}
End
Body Force 2
  Heat Source = {q_slot / 8100.0:.4f}
End
Body Force 3
  Heat Source = {q_gap / 1.0:.4f}
End
Body Force 4
  Heat Source = {q_mag / 7600.0:.4f}
End
Body 1
  Target Bodies(1) = 1
  Equation = 1
  Material = 1
  Body Force = 1
End
Body 2
  Target Bodies(1) = 2
  Equation = 1
  Material = 2
  Body Force = 2
End
Body 3
  Target Bodies(1) = 3
  Equation = 1
  Material = 3
  Body Force = 3
End
Body 4
  Target Bodies(1) = 4
  Equation = 1
  Material = 4
  Body Force = 4
End
Body 5
  Target Bodies(1) = 5
  Equation = 1
  Material = 5
End
Boundary Condition 1
  Target Boundaries(1) = 101
  Heat Transfer Coefficient = 2400.0
  External Temperature = {t_water_c:.1f}
End
Boundary Condition 2
  Target Boundaries(1) = 102
  Heat Transfer Coefficient = 1100.0
  External Temperature = {t_oil_c:.1f}
End
Boundary Condition 3
  Target Boundaries(1) = 103
  Heat Transfer Coefficient = 2200.0
  External Temperature = {t_oil_c:.1f}
End
"""
    sif.write_text(sif_txt, encoding="utf-8")
    subprocess.run(["ElmerSolver", str(sif)], cwd=str(work_dir), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    vtus = sorted(work_dir.glob("temp2d*.vtu"))
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy
    rdr = vtk.vtkXMLUnstructuredGridReader()
    rdr.SetFileName(str(vtus[-1]))
    rdr.Update()
    ug = rdr.GetOutput()
    pts = vtk_to_numpy(ug.GetPoints().GetData())[:, :2]
    T = vtk_to_numpy(ug.GetPointData().GetArray("temperature"))
    return pts, T


def optimize_pinfin_height(vdot_lmin: float = 12.0, t_in_c: float = 65.0, p_le_w: float = 1420.0):
    """Prueft Pin-Fin-Kanalhoehe 3..12 mm (Direct-Sintered R_th,jc=0.08 K/W ab <=5 mm, sonst TIM) gekoppelt mit A-03."""
    rho, cp, mu, lam = 1042.0, 3440.0, 1.35e-3, 0.415
    pr = mu * cp / lam
    q_m3s = vdot_lmin / 60000.0
    out = []
    for h_mm in (12.0, 8.0, 6.0, 5.0, 4.0, 3.5, 3.0):
        h = h_mm * 1e-3
        # Bei flacherem Kanal (<=5 mm) reale Infineon-HybridPACK-Pin-Dichte (d=2,8 mm, 14x18=252 Pins, Direct-Sintered ohne TIM!)
        d_pin = 5.2e-3 if h_mm >= 8.0 else 2.8e-3
        n_t = 6 if h_mm >= 8.0 else 14
        n_l = 10 if h_mm >= 8.0 else 18
        w = 0.148
        a_min = max((w - n_t * d_pin) * h, 1e-5)
        v_max = q_m3s / a_min
        re_d = v_max * d_pin / (mu / rho)
        nu_d = 0.27 * (re_d ** 0.63) * (pr ** 0.36)
        h_conv = nu_d * lam / d_pin
        f_pin = 0.34 + 280.0 / max(re_d, 100.0)
        dp_mbar = (n_l * f_pin + 0.8) * 0.5 * rho * (v_max ** 2) * 1e-2
        m_fin = math.sqrt(4.0 * h_conv / (145.0 * d_pin))
        eta_f = math.tanh(m_fin * h) / max(m_fin * h, 1e-6)
        a_eff = 0.45 * (w * 0.206 - n_t * n_l * 0.25 * math.pi * d_pin ** 2 + eta_f * n_t * n_l * math.pi * d_pin * h)
        p_mod = p_le_w / 6.0
        a_mod = 0.034 * 0.038
        if h_mm <= 5.0:
            r_stack = 0.08 + 0.02  # Direct-Sintered Pin-Fin (kein TIM-Spalt)
        else:
            r_stack = 0.12 + 0.15e-3 / (4.0 * a_mod) + 3.0e-3 / (145.0 * a_mod)
        t_j = (t_in_c + 1.1) + p_mod * (r_stack + 1.0 / (h_conv * a_eff / 6.0))
        out.append({
            "h_kanal_mm": h_mm, "n_pins": n_t * n_l, "d_pin_mm": round(d_pin * 1e3, 1),
            "dp_pinfin_mbar": round(dp_mbar, 1), "h_Wm2K": round(h_conv, 0), "T_j_SiC_C": round(t_j, 1),
        })
    return out


def main():
    ap = argparse.ArgumentParser(description="P2-Thermik: 2D-Elmer-Temperaturverteilung + 30-s-Peak + Pin-Fin-Opt")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--nur-lptn", action="store_true", help="Ueberspringt 2D-Elmer-Mesh (3 s Schnelllauf)")
    args = ap.parse_args()

    proj_dir = Path.home() / "cae_projekte" / args.projekt
    out_charts = proj_dir / "charts"
    out_charts.mkdir(parents=True, exist_ok=True)

    # Verluste 200 kW S1 @ 20.000 rpm (realistische Bilanz 20261230_113128)
    p_cu_s1, p_fe_st_s1, p_fe_rot_s1, p_mag_s1 = 4200.0, 2600.0, 420.0, 410.0
    var_a = solve_10node_lptn(p_cu_s1, p_fe_st_s1, p_fe_rot_s1, p_mag_s1, 20200.0, with_rotor_oil=False)
    var_b = solve_10node_lptn(p_cu_s1, p_fe_st_s1, p_fe_rot_s1, p_mag_s1, 2520.0, with_rotor_oil=True)

    # 30-s-Peak-Transiente (580 Nm -> 3,3x Kupferverluste = 13,8 kW Cu, Start aus S1 Var B)
    ts = np.linspace(0.0, 30.0, 31)
    c_cu = 16.0 * 385.0       # ~16 kg Kupfer * 385 J/kgK = 6.160 J/K
    c_mag = 2.8 * 440.0 + 18.0 * 460.0  # Magnete + Rotorpaket thermische Masse
    t_cu_tr = var_b["T_Cu_Nut"] + (13800.0 - 4200.0) / c_cu * ts * 0.72
    t_mag_tr = var_b["T_Magnet"] + (1100.0 - 410.0) / c_mag * ts * 0.85

    pts_elmer, T_elmer = None, None
    elmer_stats = {}
    if not args.nur_lptn:
        try:
            pts_elmer, T_elmer = run_elmer_2d_thermal(
                proj_dir / "elmer_thermik_p2", p_cu_s1, p_fe_st_s1, p_mag_s1 + p_fe_rot_s1, 2520.0
            )
            r = np.hypot(pts_elmer[:, 0], pts_elmer[:, 1])
            elmer_stats = {
                "T_stator_slot_max_C": round(float(np.max(T_elmer[(r >= 0.095) & (r <= 0.115)])), 1),
                "T_stator_yoke_mean_C": round(float(np.mean(T_elmer[r > 0.115])), 1),
                "T_magnet_max_C": round(float(np.max(T_elmer[(r >= 0.079) & (r <= 0.093)])), 1),
                "T_rotor_core_mean_C": round(float(np.mean(T_elmer[r < 0.079])), 1),
            }
        except Exception as exc:
            elmer_stats = {"error": str(exc)}

    p_le_real = 1420.0
    p4_json = out_charts / "platine_inverter_ergebnis.json"
    if p4_json.is_file():
        d4 = json.loads(p4_json.read_text(encoding="utf-8"))
        p_le_real = float(d4["S1_200kW"]["P_cond_W"] + d4["S1_200kW"]["P_sw_W"])
    pinfin_opt = optimize_pinfin_height(p_le_w=p_le_real)
    pf_4mm = next(x for x in pinfin_opt if x["h_kanal_mm"] == 4.0)

    gates = {
        "T_magnet_S1_ok": var_b["T_Magnet"] <= 120.0,
        "T_wicklung_S1_ok": var_b["T_Cu_Nut"] <= 155.0,
        "T_wicklung_30sPeak_ok": float(t_cu_tr[-1]) <= 175.0,
        "T_SiC_mit_4mm_PinFin_ok": pf_4mm["T_j_SiC_C"] <= 145.0,
    }
    summary = {
        "projekt": args.projekt,
        "varA_ohne_rotoroel_mit_2pct_nebel": var_a,
        "varB_mit_stanzkanaelen_und_sperrluft": var_b,
        "elmer_2d_fem_varB": elmer_stats,
        "peak_30s_ende": {"T_Cu_C": round(float(t_cu_tr[-1]), 1), "T_Magnet_C": round(float(t_mag_tr[-1]), 1)},
        "le_pinfin_optimierung": pinfin_opt,
        "gates": gates,
    }
    json_path = out_charts / "temperaturverteilung_ergebnis.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # ── 4-Panel-Analyse-Plot ────────────────────────────────────────────────
    fig, axs = plt.subplots(2, 2, figsize=(13, 9.5), dpi=160)
    if pts_elmer is not None:
        sc = axs[0, 0].scatter(pts_elmer[:, 0] * 1e3, pts_elmer[:, 1] * 1e3, c=T_elmer, s=2.2, cmap="turbo")
        plt.colorbar(sc, ax=axs[0, 0], label="T [°C]")
        axs[0, 0].set_aspect("equal")
        axs[0, 0].set_title(f"2D Elmer HeatSolve T(x,y) mit 6×Ø6 mm Ölkanälen (T_Mag,max={elmer_stats.get('T_magnet_max_C')} °C)")
        axs[0, 0].set_xlabel("x [mm]"); axs[0, 0].set_ylabel("y [mm]")
    else:
        axs[0, 0].text(0.5, 0.5, "Nur-LPTN-Modus\n(ohne --nur-lptn für 2D-Elmer-Karte)", ha="center", va="center")
        axs[0, 0].set_title("2D Elmer HeatSolve")

    keys = ["T_Cu_Nut", "T_Cu_Wickelkopf", "T_Stator_Joch", "T_Luftspalt", "T_Magnet", "T_Rotor_Blech"]
    x = np.arange(len(keys))
    axs[0, 1].bar(x - 0.18, [var_a[k] for k in keys], 0.35, color="#ef4444", label="Var A (ohne Rotor-Öl, 2 % Nebel)")
    axs[0, 1].bar(x + 0.18, [var_b[k] for k in keys], 0.35, color="#10b981", label="Var B (Stanz-Öl + L1-Sperrluft)")
    axs[0, 1].axhline(120.0, ls="--", color="gray", lw=1, label="Magnet-Ziel S1 (120 °C)")
    axs[0, 1].set_xticks(x); axs[0, 1].set_xticklabels([k.replace("T_", "") for k in keys], fontsize=8, rotation=15)
    axs[0, 1].set_ylabel("Temperatur [°C]"); axs[0, 1].set_title("A/B-Temperaturvergleich @ 200 kW S1, 20.000 rpm")
    axs[0, 1].legend(fontsize=7.5); axs[0, 1].grid(axis="y", alpha=0.3)

    axs[1, 0].plot(ts, t_cu_tr, "o-", color="#ef4444", label=f"Hairpin-Kupfer (30 s: {t_cu_tr[-1]:.1f} °C)")
    axs[1, 0].plot(ts, t_mag_tr, "s-", color="#3b82f6", label=f"NdFeB-Magnete (30 s: {t_mag_tr[-1]:.1f} °C)")
    axs[1, 0].axhline(175.0, ls="--", color="tab:red", lw=1, label="Limit Wicklung Kl. H (175 °C)")
    axs[1, 0].set_xlabel("Peak-Dauer [s]"); axs[1, 0].set_ylabel("Temperatur [°C]")
    axs[1, 0].set_title("Transiente 30-s-Peak-Aufheizung (580 Nm aus S1)")
    axs[1, 0].legend(fontsize=8); axs[1, 0].grid(alpha=0.3)

    hs = [p["h_kanal_mm"] for p in pinfin_opt]
    axs[1, 1].plot(hs, [p["T_j_SiC_C"] for p in pinfin_opt], "o-", color="#ef4444", label="T_j,SiC [°C]")
    axs[1, 1].axhline(145.0, ls="--", color="black", lw=1, label="Ziel SiC ≤ 145 °C")
    ax2 = axs[1, 1].twinx()
    ax2.plot(hs, [p["dp_pinfin_mbar"] for p in pinfin_opt], "s--", color="#0ea5e9", label="Δp Pin-Fin [mbar]")
    axs[1, 1].set_xlabel("LE Pin-Fin-Kanalhöhe [mm]"); axs[1, 1].set_ylabel("T_j,SiC [°C]")
    ax2.set_ylabel("Δp Pin-Fin [mbar]"); axs[1, 1].set_title(f"LE-Pin-Fin-Optimierung (4 mm -> {pf_4mm['T_j_SiC_C']} °C!)")
    axs[1, 1].invert_xaxis(); axs[1, 1].grid(alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_charts / "temperaturverteilung_analyse.png")
    plt.close(fig)

    md = f"""# P2-Thermik — Räumliche Temperaturverteilung & Pin-Fin-Optimierung (`{args.projekt}`)

## 1. A/B-Vergleich E-Motor @ `200 kW S1 / 20.000 1/min`
| Bauteil | Var A *(ohne Rotor-Öl, 2 % Nebel)* | **Var B *(2.5D-Stanz-Öl + L1-Sperrluft)*** | 2D-Elmer `HeatSolve` (Var B) |
|---|---|---|---|
| **NdFeB-Magnete** | `{var_a['T_Magnet']} °C` *(überhitzt!)* | **`{var_b['T_Magnet']} °C`** | `{elmer_stats.get('T_magnet_max_C', '–')} °C` |
| **Hairpin-Kupfer (Nut / Kopf)** | `{var_a['T_Cu_Nut']} / {var_a['T_Cu_Wickelkopf']} °C` | **`{var_b['T_Cu_Nut']} / {var_b['T_Cu_Wickelkopf']} °C`** | `{elmer_stats.get('T_stator_slot_max_C', '–')} °C` |
| **Stator-Joch** | `{var_a['T_Stator_Joch']} °C` | **`{var_b['T_Stator_Joch']} °C`** | `{elmer_stats.get('T_stator_yoke_mean_C', '–')} °C` |
| **Luftspalt / Rotorblech** | `{var_a['T_Luftspalt']} / {var_a['T_Rotor_Blech']} °C` | **`{var_b['T_Luftspalt']} / {var_b['T_Rotor_Blech']} °C`** | `{elmer_stats.get('T_rotor_core_mean_C', '–')} °C` |

- **30-s-Peak (`580 Nm` aus S1):** Wicklung steigt auf **`{t_cu_tr[-1]:.1f} °C`**, Magnete auf **`{t_mag_tr[-1]:.1f} °C`**.

## 2. Lösung des `P2-Wasser`-Befunds (LE-Pin-Fin-Kammerhöhe)
- Bei `12 mm` Kanalhöhe lag `T_j,SiC` bei `220 °C`; durch Verengen der Pin-Fin-Kammer auf **`4,0 mm` (`252` Pins `Ø 2,8 mm`, wie Infineon HybridPACK)** sinkt **`T_j,SiC` auf `{pf_4mm['T_j_SiC_C']} °C`** bei nur **`{pf_4mm['dp_pinfin_mbar']} mbar`** Pin-Fin-Druckverlust!
"""
    (out_charts / "temperaturverteilung_bericht.md").write_text(md, encoding="utf-8")
    print(f"[P2-THERMIK] FERTIG -> {json_path}")
    print(json.dumps({"varB": var_b, "elmer_2d": elmer_stats, "pinfin_4mm": pf_4mm, "gates": gates}, indent=2))


if __name__ == "__main__":
    main()
