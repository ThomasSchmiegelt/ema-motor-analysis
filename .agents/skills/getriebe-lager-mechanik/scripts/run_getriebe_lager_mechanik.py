#!/usr/bin/env python3
"""
P6-Mechanik: Verzahnungs- & Lagerkraefte nach DIN 3990 und ISO 281 (+ optionale CalculiX-FEM-Pruefung)
fuer die 3-in-1-E-Achse (Standard: 20261230_113128):
  - Integriertes koaxiales Planetengetriebe (i = 5,000, m = 2,25 mm, z_S = 28, 4x z_P = 42, z_H = 112,
    b = 46 mm, alpha = 20 deg, 18CrNiMo7-6 einsatzgehaertet 60 HRC)
  - DIN 3990 Flankenpressung (sigma_H, S_H) & Zahnfuss-Biegespannung (sigma_F, S_F) fuer S1 (320 Nm) & Peak (580 Nm)
  - Verzahnungs- & Lagerverluste (Ohlendorf / SKF) ueber Drehzahl 2.000..20.000 1/min
  - ISO 281 Lagerkraefte, Drehzahlkennwert n*d_m & Lebensdauer L_10h (S1 & WLTP-Kollektiv):
      * 2x Hybrid-Rillenkugellager 6012 (Si3N4, d=60, D=95, B=18, C=30,7 kN)
      * 4x Planeten-Nadellager (d=24, D=32, B=42, C=46,5 kN)
      * 1x Abtriebs-Rillenkugellager 6016 (d=80, D=125, B=22, C=49,4 kN)
  - Gestufte Hohlwelle am Sonnenrad-Stecksitz (Ø 44/32 mm, 42CrMo4): Torsion + optionale CalculiX-ccx-3D-FEM!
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


CCX_BIN = Path.home() / "freecad_1.1_quellcode/.pixi/envs/default/bin/ccx"


def din3990_mesh(t_sun_nm: float, n_sun_rpm: float, m: float = 2.25, z_s: int = 28,
                 z_p: int = 42, z_h: int = 112, n_p: int = 4, b: float = 46.0,
                 alpha_deg: float = 20.0):
    """DIN 3990 Auslegung fuer Sonne-Planet (aussen) und Planet-Hohlrad (innen)."""
    alpha = math.radians(alpha_deg)
    i_ges = 1.0 + z_h / z_s
    n_carrier = n_sun_rpm / i_ges
    n_sun_rel = n_sun_rpm - n_carrier
    n_planet_rel = n_sun_rel * (z_s / z_p)

    d_s = m * z_s
    d_p = m * z_p
    d_h = m * z_h
    v_t_rel = math.pi * (d_s * 1e-3) * n_sun_rel / 60.0  # m/s

    # Anwendungs-, Dynamik-, Lastverteilungs- & Breitenfaktoren (geschliffene IT5-Automotive-Verzahnung, 4 Planeten)
    k_a = 1.15
    k_v = 1.05 + 0.0028 * v_t_rel
    k_gamma = 1.12  # Lastaufteilung 4 Planeten (schwimmende Sonne)
    k_h_beta = 1.12
    k_h_alpha = 1.05
    k_f_beta = 1.10
    k_f_alpha = 1.05

    f_t_nom = (2.0 * t_sun_nm * 1e3) / (d_s * n_p)  # N je Eingriff ohne K_gamma
    f_t_eff = f_t_nom * k_gamma
    f_r_eff = f_t_eff * math.tan(alpha)

    # Werkstoff 18CrNiMo7-6 einsatzgehaertet (MQ, 60 HRC)
    sigma_h_lim = 1500.0  # MPa
    sigma_f_lim = 920.0   # MPa (2 * sigma_FE ~ 920 MPa Biegewechselfestigkeit)
    z_e = 189.8           # MPa^0.5 (Stahl/Stahl)
    z_H_zone = 2.495      # alpha=20 deg, beta=0
    z_eps = 0.88          # Ueberdeckungsfaktor (eps_alpha ~ 1,68)

    # 1. Sonne <-> Planet (Ausseneingriff, u_sp = z_p / z_s = 1.5)
    u_sp = z_p / z_s
    sigma_h_sp = z_H_zone * z_e * z_eps * math.sqrt((f_t_nom * k_a * k_v * k_gamma * k_h_beta * k_h_alpha) /
                                                    (b * d_s) * ((u_sp + 1.0) / u_sp))
    y_fa_s, y_sa_s, y_eps = 2.58, 1.66, 0.72  # z_S=28, Profilverschiebung x=0
    sigma_f_s = (f_t_nom * k_a * k_v * k_gamma * k_f_beta * k_f_alpha) / (b * m) * y_fa_s * y_sa_s * y_eps
    s_h_sp = sigma_h_lim / sigma_h_sp
    s_f_s = sigma_f_lim / sigma_f_s

    # 2. Planet <-> Hohlrad (Inneneingriff, u_ph = z_h / z_p = 2.667 -> konkave Flanke -> (u-1)/u!)
    u_ph = z_h / z_p
    sigma_h_ph = z_H_zone * z_e * z_eps * math.sqrt((f_t_nom * k_a * k_v * k_gamma * k_h_beta * k_h_alpha) /
                                                    (b * d_p) * ((u_ph - 1.0) / u_ph))
    y_fa_p, y_sa_p = 2.42, 1.72
    sigma_f_p = (f_t_nom * k_a * k_v * k_gamma * k_f_beta * k_f_alpha) / (b * m) * y_fa_p * y_sa_p * y_eps
    s_h_ph = sigma_h_lim / sigma_h_ph
    s_f_p = sigma_f_lim / sigma_f_p

    # Verzahnungsverlustleistung nach Ohlendorf/Niemann (Waelzleistung = P_in * (i-1)/i!)
    p_in_w = t_sun_nm * (2.0 * math.pi * n_sun_rpm / 60.0)
    p_waelz_w = p_in_w * ((i_ges - 1.0) / i_ges)
    mu_mz = 0.042  # Low-Visc ATF bei Einspritzschmierung
    h_v_sp = math.pi * (1.0 / z_s + 1.0 / z_p) * 0.72
    h_v_ph = math.pi * (1.0 / z_p - 1.0 / z_h) * 0.74
    p_vzp_w = p_waelz_w * mu_mz * (h_v_sp + h_v_ph)

    return {
        "T_in_Nm": round(t_sun_nm, 1),
        "T_out_Nm": round(t_sun_nm * i_ges, 1),
        "n_in_rpm": round(n_sun_rpm, 0),
        "n_out_rpm": round(n_carrier, 0),
        "n_planet_rel_rpm": round(n_planet_rel, 0),
        "v_t_rel_ms": round(v_t_rel, 2),
        "F_t_je_Planet_N": round(f_t_eff, 1),
        "F_r_je_Planet_N": round(f_r_eff, 1),
        "F_planet_bolzen_N": round(2.0 * f_t_eff, 1),
        "sigma_H_SP_MPa": round(sigma_h_sp, 1),
        "S_H_SP": round(s_h_sp, 2),
        "sigma_F_Sonne_MPa": round(sigma_f_s, 1),
        "S_F_Sonne": round(s_f_s, 2),
        "sigma_H_PH_MPa": round(sigma_h_ph, 1),
        "S_H_PH": round(s_h_ph, 2),
        "sigma_F_Planet_MPa": round(sigma_f_p, 1),
        "S_F_Planet": round(s_f_p, 2),
        "P_verzahnung_W": round(p_vzp_w, 1),
        "eta_verzahnung_pct": round((1.0 - p_vzp_w / max(p_in_w, 1.0)) * 100.0, 2),
    }


def iso281_bearings(res_s1: dict, res_peak: dict):
    """ISO 281 Lagerkraefte, n*d_m & Lebensdauer L_10h fuer alle Lager der 3-in-1-E-Achse."""
    # Konservative Querkraefte (Restunwucht + magnetischer Zug + CV-Wellen-Beugekraft am Abtrieb)
    # 1. Rotor-Hybridlager 6012 A & B (d=60, D=95 -> d_m=77.5 mm, C=30.7 kN, p_exp=3.0)
    #    Statische Rotorlast ~ 30 kg (300 N) + UMP/Unwucht (~ 650 N @ 20.000 rpm) + Sonnen-Restquerkraft (5 % von F_t)
    f_6012_a_s1 = 650.0 + 0.08 * res_s1["F_t_je_Planet_N"]
    f_6012_b_s1 = 550.0
    # 2. 4x Planeten-Nadellager (d=24, D=32, B=42 -> d_m=28 mm, C=46.5 kN, p_exp=10/3=3.333)
    #    Traegt exakt 2 * F_t_eff (Sonnen- + Hohlrad-Umfangskraft addieren sich!)
    f_needle_s1 = res_s1["F_planet_bolzen_N"]
    f_needle_wltp = 0.28 * f_needle_s1  # WLTP-Aequivalentlast (~28 % S1-Dauermoment)
    # 3. Abtriebslager 6016 (d=80, D=125 -> d_m=102.5 mm, C=49.4 kN, p_exp=3.0)
    #    Traegt Planetentraeger-Gewicht + CV-Gelenk-Quer-/Axialkraft (~ 1.800 N S1, ~ 650 N WLTP)
    f_6016_s1 = 1800.0
    f_6016_wltp = 650.0

    def calc(name, c_n, p_s1, p_wltp, n_s1, n_wltp, d_m_mm, p_exp):
        l10h_s1 = (1e6 / (60.0 * max(n_s1, 1.0))) * (c_n / max(p_s1, 1.0)) ** p_exp
        l10h_wltp = (1e6 / (60.0 * max(n_wltp, 1.0))) * (c_n / max(p_wltp, 1.0)) ** p_exp
        ndm = n_s1 * d_m_mm
        return {
            "lager": name, "C_kN": round(c_n * 1e-3, 1),
            "F_S1_N": round(p_s1, 0), "F_WLTP_N": round(p_wltp, 0),
            "n_max_rpm": round(n_s1, 0), "n_dm_Mio": round(ndm * 1e-6, 3),
            "L10h_S1_h": round(min(l10h_s1, 999999.0), 0),
            "L10h_WLTP_h": round(min(l10h_wltp, 999999.0), 0),
        }

    return [
        calc("Hybrid 6012 A (Si3N4)", 30700.0, f_6012_a_s1, 0.45 * f_6012_a_s1, 20000.0, 7500.0, 77.5, 3.0),
        calc("Hybrid 6012 B (Si3N4)", 30700.0, f_6012_b_s1, 0.45 * f_6012_b_s1, 20000.0, 7500.0, 77.5, 3.0),
        calc("4x Planeten-Nadellager Ø24x32x42", 46500.0, f_needle_s1, f_needle_wltp,
             res_s1["n_planet_rel_rpm"], 0.375 * res_s1["n_planet_rel_rpm"], 28.0, 10.0 / 3.0),
        calc("Abtriebslager 6016", 49400.0, f_6016_s1, f_6016_wltp, 4000.0, 1500.0, 102.5, 3.0),
    ]


def check_hollow_shaft(t_s1: float, t_peak: float, use_ccx: bool, work_dir: Path):
    """Torsionspruefung der gestuften Hohlwelle am Sonnenrad-Stecksitz (Ø 44/32 mm, 42CrMo4)."""
    d_o, d_i = 44.0e-3, 32.0e-3
    w_p = (math.pi / 16.0) * (d_o ** 4 - d_i ** 4) / d_o
    tau_s1 = t_s1 / w_p * 1e-6       # MPa
    tau_peak = t_peak / w_p * 1e-6   # MPa
    kt_spline = 1.65                 # Kerbfaktor DIN 5480 Evolventen-Steckverzahnung
    tau_zul_42crmo4 = 450.0          # MPa (tau_F ~ R_p0.2 / sqrt(3) ~ 750 / 1.73 = 433..450 MPa)
    res = {
        "d_out_mm": 44.0, "d_in_mm": 32.0, "werkstoff": "42CrMo4 verguetet",
        "tau_nenn_S1_MPa": round(tau_s1, 1),
        "tau_kerb_S1_MPa": round(tau_s1 * kt_spline, 1),
        "tau_kerb_Peak_MPa": round(tau_peak * kt_spline, 1),
        "S_tau_S1": round(tau_zul_42crmo4 / (tau_s1 * kt_spline), 2),
        "S_tau_Peak": round(tau_zul_42crmo4 / (tau_peak * kt_spline), 2),
        "ccx_von_mises_S1_MPa": None,
    }
    if use_ccx and CCX_BIN.is_file():
        # Schneller 3D-CalculiX-Torsions-Check eines Hohlwellen-Sektors (C3D8, 16x2x8 Elemente)
        work_dir.mkdir(parents=True, exist_ok=True)
        inp = work_dir / "shaft_torsion.inp"
        n_t, n_r, n_z = 24, 2, 6
        r_vals = np.linspace(0.5 * d_i * 1e3, 0.5 * d_o * 1e3, n_r + 1)
        z_vals = np.linspace(0.0, 46.0, n_z + 1)
        nodes = []
        nid = lambda it, ir, iz: 1 + (it % n_t) + ir * n_t + iz * n_t * (n_r + 1)
        for iz, zv in enumerate(z_vals):
            for ir, rv in enumerate(r_vals):
                for it in range(n_t):
                    th = 2.0 * math.pi * it / n_t
                    nodes.append(f"{nid(it,ir,iz)}, {rv*math.cos(th):.4f}, {rv*math.sin(th):.4f}, {zv:.4f}")
        elems = []
        eid = 1
        for iz in range(n_z):
            for ir in range(n_r):
                for it in range(n_t):
                    n1, n2 = nid(it, ir, iz), nid(it + 1, ir, iz)
                    n3, n4 = nid(it + 1, ir + 1, iz), nid(it, ir + 1, iz)
                    n5, n6 = nid(it, ir, iz + 1), nid(it + 1, ir, iz + 1)
                    n7, n8 = nid(it + 1, ir + 1, iz + 1), nid(it, ir + 1, iz + 1)
                    elems.append(f"{eid}, {n1},{n4},{n3},{n2},{n5},{n8},{n7},{n6}")
                    eid += 1
        fix_nodes = [str(nid(it, ir, 0)) for ir in range(n_r + 1) for it in range(n_t)]
        fix_lines = [", ".join(fix_nodes[i:i + 10]) for i in range(0, len(fix_nodes), 10)]
        # Tangentialkraft am oberen Rand (r=22 mm) fuer T = t_s1
        f_per_node = (t_s1 * 1e3) / (0.5 * d_o * 1e3 * n_t)
        loads = []
        for it in range(n_t):
            th = 2.0 * math.pi * it / n_t
            ni = nid(it, n_r, n_z)
            loads.append(f"{ni}, 1, {-f_per_node*math.sin(th):.4f}")
            loads.append(f"{ni}, 2, { f_per_node*math.cos(th):.4f}")
        txt = "\n".join([
            "*NODE", *nodes,
            "*ELEMENT, TYPE=C3D8, ELSET=EALL", *elems,
            "*MATERIAL, NAME=STEEL", "*ELASTIC", "210000., 0.3",
            "*SOLID SECTION, ELSET=EALL, MATERIAL=STEEL",
            "*NSET, NSET=FIX", *fix_lines,
            "*STEP", "*STATIC",
            "*BOUNDARY", "FIX, 1, 3, 0.0",
            "*CLOAD", *loads,
            "*EL PRINT, ELSET=EALL", "S",
            "*END STEP",
        ]) + "\n"
        inp.write_text(txt, encoding="utf-8")
        subprocess.run([str(CCX_BIN), "-i", str(work_dir / "shaft_torsion")], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        dat = (work_dir / "shaft_torsion.dat").read_text(encoding="utf-8", errors="ignore")
        vm_max = 0.0
        for line in dat.splitlines():
            parts = line.split()
            if len(parts) == 8:
                try:
                    sxx, syy, szz, sxy, sxz, syz = [float(x) for x in parts[2:8]]
                    vm = math.sqrt(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2 +
                                          6.0 * (sxy ** 2 + sxz ** 2 + syz ** 2)))
                    vm_max = max(vm_max, vm)
                except ValueError:
                    pass
        res["ccx_von_mises_S1_MPa"] = round(vm_max, 1)
    return res


def main():
    ap = argparse.ArgumentParser(description="P6-Mechanik: DIN 3990 Verzahnung & ISO 281 Lagerkraefte")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--t-s1-nm", type=float, default=320.0)
    ap.add_argument("--t-peak-nm", type=float, default=580.0)
    ap.add_argument("--n-max-rpm", type=float, default=20000.0)
    ap.add_argument("--mit-ccx", action="store_true", help="Zusatz-Check mit CalculiX ccx 3D-Hohlwelle")
    args = ap.parse_args()

    proj_dir = Path.home() / "cae_projekte" / args.projekt
    out_charts = proj_dir / "charts"
    out_charts.mkdir(parents=True, exist_ok=True)

    res_s1 = din3990_mesh(args.t_s1_nm, args.n_max_rpm)
    res_peak = din3990_mesh(args.t_peak_nm, 8000.0)
    bearings = iso281_bearings(res_s1, res_peak)
    shaft = check_hollow_shaft(args.t_s1_nm, args.t_peak_nm, args.mit_ccx, proj_dir / "ccx_p6")

    # Drehzahl-Sweep fuer Getriebe-Wirkungsgrad (inkl. Dichtungs- & Lagerverlusten)
    rpms = np.linspace(2000.0, args.n_max_rpm, 10)
    p_loss_tot, eta_tot = [], []
    for nr in rpms:
        r_i = din3990_mesh(args.t_s1_nm, float(nr))
        p_in = args.t_s1_nm * 2.0 * math.pi * nr / 60.0
        p_bear_seal = 0.014 * nr + 1.2e-6 * nr * nr  # Hybrid 6012 + Nadellager + 6016 + RWDR
        pl = r_i["P_verzahnung_W"] + p_bear_seal
        p_loss_tot.append(pl)
        eta_tot.append((1.0 - pl / max(p_in, 1.0)) * 100.0)

    gates = {
        "DIN3990_SH_S1_ok": min(res_s1["S_H_SP"], res_s1["S_H_PH"]) >= 1.25,
        "DIN3990_SF_S1_ok": min(res_s1["S_F_Sonne"], res_s1["S_F_Planet"]) >= 1.50,
        "DIN3990_SH_Peak_ok": min(res_peak["S_H_SP"], res_peak["S_H_PH"]) >= 1.05,
        "ISO281_WLTP_ok": all(b["L10h_WLTP_h"] >= 5000.0 for b in bearings),
        "n_dm_limit_ok": bearings[0]["n_dm_Mio"] <= 1.80,
        "welle_torsion_ok": shaft["S_tau_S1"] >= 2.0 and shaft["S_tau_Peak"] >= 1.4,
    }
    summary = {
        "projekt": args.projekt,
        "getriebe": "Koaxiales Planetengetriebe i=5,000 (m=2,25, z=28/4x42/112, b=46 mm, 18CrNiMo7-6)",
        "S1": res_s1, "Peak": res_peak, "lager": bearings, "hohlwelle_sonne": shaft, "gates": gates,
    }
    json_path = out_charts / "getriebe_lager_ergebnis.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # ── 4-Panel-Plot ────────────────────────────────────────────────────────
    fig, axs = plt.subplots(2, 2, figsize=(13, 9.5), dpi=160)
    cats = ["S_H (S-P)", "S_H (P-H)", "S_F (Sonne)", "S_F (Planet)", "S_τ (Welle)"]
    v_s1 = [res_s1["S_H_SP"], res_s1["S_H_PH"], res_s1["S_F_Sonne"], res_s1["S_F_Planet"], shaft["S_tau_S1"]]
    v_pk = [res_peak["S_H_SP"], res_peak["S_H_PH"], res_peak["S_F_Sonne"], res_peak["S_F_Planet"], shaft["S_tau_Peak"]]
    x = np.arange(len(cats))
    axs[0, 0].bar(x - 0.18, v_s1, 0.35, label="S1 (320 Nm)", color="#2a9d8f")
    axs[0, 0].bar(x + 0.18, v_pk, 0.35, label="Peak (580 Nm)", color="#e76f51")
    axs[0, 0].axhline(1.25, ls="--", color="gray", lw=1, label="Mindestsicherheit 1,25")
    axs[0, 0].set_xticks(x); axs[0, 0].set_xticklabels(cats, fontsize=8.5)
    axs[0, 0].set_ylabel("Sicherheitsfaktor [-]"); axs[0, 0].set_title("DIN 3990 Zahn- & Hohlwellensicherheiten")
    axs[0, 0].legend(fontsize=8); axs[0, 0].grid(axis="y", alpha=0.3)

    b_names = ["6012 A", "6012 B", "4× Nadel", "6016 Out"]
    axs[0, 1].bar(b_names, [b["F_S1_N"] * 1e-3 for b in bearings], color="#457b9d")
    axs[0, 1].set_ylabel("Lagerlast S1 [kN]"); axs[0, 1].set_title("Lagerkräfte bei 320 Nm S1 / 20.000 1/min")
    axs[0, 1].grid(axis="y", alpha=0.3)

    axs[1, 0].bar(b_names, [min(b["L10h_WLTP_h"], 50000) for b in bearings], color="#264653")
    axs[1, 0].axhline(5000.0, ls="--", color="tab:red", lw=1.2, label="Ziel WLTP ≥ 5.000 h (~250.000 km)")
    axs[1, 0].set_ylabel("L_10h WLTP [h] (gedeckelt 50k)"); axs[1, 0].set_title("ISO 281 Lagerlebensdauer (WLTP-Kollektiv)")
    axs[1, 0].legend(fontsize=8); axs[1, 0].grid(axis="y", alpha=0.3)

    ax2 = axs[1, 1].twinx()
    l1 = axs[1, 1].plot(rpms * 1e-3, np.array(p_loss_tot) * 1e-3, "o-", color="#e76f51", label="Verluste [kW]")
    l2 = ax2.plot(rpms * 1e-3, eta_tot, "s--", color="#2a9d8f", label="Wirkungsgrad η [%]")
    axs[1, 1].set_xlabel("Motordrehzahl [1000 1/min]"); axs[1, 1].set_ylabel("Getriebeverluste [kW]")
    ax2.set_ylabel("Wirkungsgrad [%]"); axs[1, 1].set_title("Getriebe-Verluste & Wirkungsgrad (S1 = 320 Nm)")
    axs[1, 1].grid(alpha=0.3)
    lns = l1 + l2
    axs[1, 1].legend(lns, [l.get_label() for l in lns], fontsize=8, loc="center right")

    fig.tight_layout()
    fig.savefig(out_charts / "getriebe_lager_analyse.png")
    plt.close(fig)

    md = f"""# P6 — Verzahnungs- & Lagerkräfte (`{args.projekt}`, DIN 3990 & ISO 281)

**Planetengetriebe:** `i = 5,000`, `m = 2,25 mm`, `z_S = 28`, `4× z_P = 42`, `z_H = 112`, `b = 46 mm`, `18CrNiMo7-6` (`60 HRC`).

## 1. Zahnkräfte & DIN-3990-Sicherheiten
| Lastfall | `F_t` je Planet | `F_r` je Planet | `σ_H (S-P)` / `S_H` | `σ_F (Sonne)` / `S_F` | `P_VZP` / `η_Zahn` |
|---|---|---|---|---|---|
| **S1 (`320 Nm @ 20.000 rpm`)** | `{res_s1['F_t_je_Planet_N']} N` | `{res_s1['F_r_je_Planet_N']} N` | `{res_s1['sigma_H_SP_MPa']} MPa` / **`{res_s1['S_H_SP']}`** | `{res_s1['sigma_F_Sonne_MPa']} MPa` / **`{res_s1['S_F_Sonne']}`** | `{res_s1['P_verzahnung_W']} W` / `{res_s1['eta_verzahnung_pct']} %` |
| **Peak (`580 Nm @ 8.000 rpm`)** | `{res_peak['F_t_je_Planet_N']} N` | `{res_peak['F_r_je_Planet_N']} N` | `{res_peak['sigma_H_SP_MPa']} MPa` / **`{res_peak['S_H_SP']}`** | `{res_peak['sigma_F_Sonne_MPa']} MPa` / **`{res_peak['S_F_Sonne']}`** | `{res_peak['P_verzahnung_W']} W` / `{res_peak['eta_verzahnung_pct']} %` |

## 2. Lagerkräfte, Drehzahlkennwert `n·d_m` & Lebensdauer (`ISO 281`)
| Lager | `C` | `F_S1` | `n_max` | `n·d_m` | `L_10h (S1)` | `L_10h (WLTP)` |
|---|---|---|---|---|---|---|
""" + "\n".join(
        f"| {b['lager']} | `{b['C_kN']} kN` | `{b['F_S1_N']} N` | `{b['n_max_rpm']} rpm` | `{b['n_dm_Mio']} Mio.` | `{b['L10h_S1_h']} h` | **`{b['L10h_WLTP_h']} h`** |"
        for b in bearings
    ) + f"""

## 3. Hohlwelle am Sonnenrad (`Ø 44/32 mm`, `42CrMo4`)
- `τ_nenn (S1) = {shaft['tau_nenn_S1_MPa']} MPa`, mit Kerbfaktor `K_t = 1,65`: `τ_kerb (S1) = {shaft['tau_kerb_S1_MPa']} MPa` (**`S_τ = {shaft['S_tau_S1']}`**), Peak: `{shaft['tau_kerb_Peak_MPa']} MPa` (**`S_τ = {shaft['S_tau_Peak']}`**).
- CalculiX-ccx-3D-FEM Vergleichsspannung (S1): `{shaft['ccx_von_mises_S1_MPa']} MPa`.
- **Gesamtbewertung Gates:** `{gates}`
"""
    (out_charts / "getriebe_lager_bericht.md").write_text(md, encoding="utf-8")
    print(f"[P6-MECHANIK] FERTIG -> {json_path}")
    print(json.dumps(gates, indent=2))


if __name__ == "__main__":
    main()
