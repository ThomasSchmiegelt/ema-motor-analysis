#!/usr/bin/env python3
"""Parametrisierbares 1D-Drucknetzwerk-, Verlustbilanz- & Tropfen-Ballistik-Werkzeug
für den Agent-Skill `sperrluft-luftspalt-studie` (Hohlwellen-Sperrluftvorhang IK-04).

Liest die echte Motorgeometrie aus ~/cae_projekte/<pid>/meta.json (oder expliziten CLI-Werten),
rechnet selbstkonsistent über den gesamten Drehzahlbereich und gibt maschinenlesbares JSON
sowie einen 4-Panel-Ingenieur-Plot aus.
"""
import argparse
import json
import math
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def load_motor_geom(pid: str) -> dict:
    p = os.path.expanduser(f"~/cae_projekte/{pid}/meta.json")
    if not os.path.isfile(p):
        raise FileNotFoundError(f"Projekt-meta.json nicht gefunden: {p}")
    meta = json.load(open(p, encoding="utf-8"))
    pl = meta.get("payload") or meta
    geom = pl.get("geom") or pl
    r_r = float(geom.get("rotorOD", 186.0)) * 0.5e-3
    stator_id = float(geom.get("statorID", geom.get("rotorOD", 186.0) + 4.0)) * 0.5e-3
    delta = max(0.0005, stator_id - r_r)
    r_0 = float(geom.get("shaftBoreD", 42.0)) * 0.5e-3
    l_ax = float(geom.get("axialLen", 230.0)) * 1e-3
    n_slots = int(geom.get("nSlots", 42))
    return {"pid": pid, "r_r": r_r, "r_0": r_0, "delta": delta, "l_ax": l_ax, "n_slots": n_slots}


def windage_bilgen_boulos(r_r: float, l_ax: float, delta: float, n_rpm: float,
                          rho: float, nu: float, k_rough: float = 1.5) -> float:
    omega = 2.0 * math.pi * n_rpm / 60.0
    v_u = omega * r_r
    re_d = v_u * delta / nu
    ratio = delta / r_r
    if re_d < 500.0:
        cm = 2.0 / max(re_d, 1e-6)
    elif re_d < 1e4:
        cm = 0.515 * (ratio ** 0.3) / (re_d ** 0.5)
    else:
        cm = 0.0325 * (ratio ** 0.3) / (re_d ** 0.2)
    return k_rough * math.pi * cm * rho * (omega ** 3) * (r_r ** 4) * l_ax


def solve_network(g: dict, n_rpm: float, d_orifice_mm: float, dp_blower_pa: float,
                  n_rad_ch: int = 12, w_rad_mm: float = 6.0, h_rad_mm: float = 2.5,
                  rho_air: float = 1.00, cp_air: float = 1009.0) -> dict:
    r_r, r_0, delta, l_ax = g["r_r"], g["r_0"], g["delta"], g["l_ax"]
    a_gap_both = 4.0 * math.pi * (r_r + 0.5 * delta) * delta
    d_h_gap = 2.0 * delta
    omega = 2.0 * math.pi * n_rpm / 60.0
    v_u = omega * r_r

    dp_cent = 0.85 * 0.5 * rho_air * (omega ** 2) * max(0.0, r_r ** 2 - r_0 ** 2)
    dp_avail = dp_cent + dp_blower_pa

    a_orif = math.pi * (0.5 * d_orifice_mm * 1e-3) ** 2
    k_orif = rho_air / (2.0 * (0.65 * a_orif) ** 2)
    a_rad = n_rad_ch * (w_rad_mm * 1e-3) * (h_rad_mm * 1e-3)
    d_h_rad = 2.0 * (w_rad_mm * h_rad_mm) / (w_rad_mm + h_rad_mm) * 1e-3
    k_rad = (1.8 + 0.035 * max(0.01, r_r - r_0) / d_h_rad) * rho_air / (2.0 * a_rad ** 2)
    k_gap = (1.5 + 0.04 * (0.5 * l_ax) / d_h_gap) * rho_air / (2.0 * a_gap_both ** 2)
    a_cyc = math.pi * (0.008) ** 2
    k_cyc = 6.0 * rho_air / (2.0 * a_cyc ** 2)

    v_dot = math.sqrt(max(0.0, dp_avail) / (k_orif + k_rad + k_gap + k_cyc))
    m_dot = v_dot * rho_air
    v_ax = v_dot / a_gap_both
    p_cor = m_dot * (v_u ** 2)
    p_blower = (v_dot * dp_blower_pa / 0.55) if dp_blower_pa > 0 else 0.0
    return {
        "n_rpm": round(n_rpm, 1),
        "v_u_ms": round(v_u, 2),
        "dp_cent_mbar": round(dp_cent / 100.0, 2),
        "dp_avail_mbar": round(dp_avail / 100.0, 2),
        "v_dot_ls": round(v_dot * 1e3, 3),
        "v_ax_ms": round(v_ax, 3),
        "p_cor_w": round(p_cor, 1),
        "p_blower_w": round(p_blower, 1),
        "p_purge_tot_w": round(p_cor + p_blower, 1),
        "q_cool_20k_w": round(m_dot * cp_air * 20.0, 1),
    }


def droplet_penetration_mm(d_um: float, u0_ms: float, v_ax_ms: float,
                           rho_air: float = 1.00, nu_air: float = 2.1e-5, rho_oil: float = 820.0) -> float:
    d = d_um * 1e-6
    m = rho_oil * (math.pi / 6.0) * (d ** 3)
    area = 0.25 * math.pi * (d ** 2)
    x, u, dt = 0.0, u0_ms, 2e-6
    for _ in range(25000):
        u_rel = u + v_ax_ms
        re_p = abs(u_rel) * d / nu_air
        cd = (24.0 / max(re_p, 1e-6)) * (1.0 + 0.15 * (re_p ** 0.687)) if re_p < 1000.0 else 0.44
        u -= (0.5 * rho_air * cd * area * u_rel * abs(u_rel) / m) * dt
        x += u * dt
        if u <= 0.0:
            return round(x * 1e3, 2)
        if x * 1e3 > 115.0:
            return 115.0
    return round(x * 1e3, 2)


def main():
    ap = argparse.ArgumentParser(description="1D-Sperrluft- & Luftspaltverlust-Studie (IK-04)")
    ap.add_argument("--from-project", required=True, help="Projekt-ID unter ~/cae_projekte/<pid>")
    ap.add_argument("--rpm-max", type=float, default=20000.0)
    ap.add_argument("--drossel-mm", type=float, default=8.0, help="Referenz-Einlassdrossel [mm]")
    ap.add_argument("--stuetz-mbar", type=float, default=15.0, help="Stützgebläse-Druck [mbar]")
    ap.add_argument("--u-drop-ms", type=float, default=3.0, help="Axiale Tropfen-Abprallgeschwindigkeit [m/s]")
    ap.add_argument("--out-prefix", default="sperrluft_muse", help="Dateipräfix in <projekt>/charts/")
    args = ap.parse_args()

    g = load_motor_geom(args.from_project)
    out_dir = os.path.expanduser(f"~/cae_projekte/{args.from_project}/charts")
    os.makedirs(out_dir, exist_ok=True)

    rpms = np.linspace(2000.0, args.rpm_max, 37)
    orifices = sorted(set([6.0, 8.0, 10.0, 12.0, args.drossel_mm]))
    dp_bl = args.stuetz_mbar * 100.0

    curves = {d: [solve_network(g, float(n), d, dp_bl) for n in rpms] for d in orifices}
    ref_max = solve_network(g, args.rpm_max, args.drossel_mm, dp_bl)
    ref_low = solve_network(g, 5000.0, args.drossel_mm, dp_bl)

    rho_air, nu_air, rho_oil = 1.00, 2.1e-5, 820.0
    p_air_glatt = np.array([windage_bilgen_boulos(g["r_r"], g["l_ax"], g["delta"], n, rho_air, nu_air, 1.0) for n in rpms])
    p_air_nut = np.array([windage_bilgen_boulos(g["r_r"], g["l_ax"], g["delta"], n, rho_air, nu_air, 1.5) for n in rpms])
    p_purge = np.array([c["p_purge_tot_w"] for c in curves[args.drossel_mm]])
    p_tot_purge = p_air_nut + p_purge
    p_mist_1 = np.array([windage_bilgen_boulos(g["r_r"], g["l_ax"], g["delta"], n, 0.99 * rho_air + 0.01 * rho_oil, 2.0e-5, 1.4) for n in rpms])
    p_mist_2 = np.array([windage_bilgen_boulos(g["r_r"], g["l_ax"], g["delta"], n, 0.98 * rho_air + 0.02 * rho_oil, 1.9e-5, 1.4) for n in rpms])
    p_mist_5 = np.array([windage_bilgen_boulos(g["r_r"], g["l_ax"], g["delta"], n, 0.95 * rho_air + 0.05 * rho_oil, 1.8e-5, 1.3) for n in rpms])

    drop_sizes = [20, 50, 100, 200, 400]
    v_ax_grid = [0.5, 1.0, 1.5, 2.0, 2.5, 3.5]
    drop_mat = {dd: [droplet_penetration_mm(dd, args.u_drop_ms, va) for va in v_ax_grid] for dd in drop_sizes}
    drop_ref = {f"{dd}um": droplet_penetration_mm(dd, args.u_drop_ms, ref_max["v_ax_ms"]) for dd in drop_sizes}

    plt.style.use("dark_background")
    fig, axs = plt.subplots(2, 2, figsize=(14, 9.5), dpi=140)
    fig.patch.set_facecolor("#0f1218")
    for ax in axs.flat:
        ax.set_facecolor("#161b24")
        ax.grid(True, alpha=0.25, linestyle="--")

    cols = ["#38bdf8", "#22c55e", "#f59e0b", "#f43f5e", "#a855f7"]
    for idx, d in enumerate(orifices):
        c = cols[idx % len(cols)]
        axs[0, 0].plot(rpms / 1000.0, [x["v_dot_ls"] for x in curves[d]], lw=2.2, color=c, label=f"Drossel Ø {d:.0f} mm")
        axs[0, 1].plot(rpms / 1000.0, [x["p_purge_tot_w"] for x in curves[d]], lw=2.2, color=c,
                       label=f"Ø {d:.0f} mm (@max: {curves[d][-1]['p_purge_tot_w']:.0f} W)")
    axs[0, 0].axhspan(4.0, 6.5, color="#22c55e", alpha=0.12, label="Sweet Spot (4–6,5 l/s)")
    axs[0, 0].set(title="1. Sperrluft-Volumenstrom (selbstregulierend)", xlabel="Drehzahl [k rpm]", ylabel="V_dot [l/s]")
    axs[0, 0].legend(fontsize=8)
    axs[0, 1].set(title="2. Eigenbedarf (Coriolis + Stützgebläse)", xlabel="Drehzahl [k rpm]", ylabel="Leistung [W]")
    axs[0, 1].legend(fontsize=8)

    axs[1, 0].plot(rpms / 1000.0, p_mist_5 / 1000.0, lw=2.2, color="#f43f5e", label=f"5 % Ölnebel ({p_mist_5[-1]/1000:.1f} kW)")
    axs[1, 0].plot(rpms / 1000.0, p_mist_2 / 1000.0, lw=2.1, color="#f59e0b", label=f"2 % Ölnebel ({p_mist_2[-1]/1000:.1f} kW)")
    axs[1, 0].plot(rpms / 1000.0, p_mist_1 / 1000.0, lw=2.0, color="#fbbf24", ls="--", label=f"1 % Ölnebel ({p_mist_1[-1]/1000:.1f} kW)")
    axs[1, 0].plot(rpms / 1000.0, p_tot_purge / 1000.0, lw=2.6, color="#22c55e", label=f"Luft + Sperrluft Ø{args.drossel_mm:.0f}mm ({p_tot_purge[-1]/1000:.2f} kW)")
    axs[1, 0].set(title="3. Verlustbilanz Luftspalt", xlabel="Drehzahl [k rpm]", ylabel="Verlustleistung [kW]")
    axs[1, 0].legend(fontsize=8)

    for dd, col in zip(drop_sizes, cols):
        axs[1, 1].plot(v_ax_grid, drop_mat[dd], marker="o", lw=2.1, color=col, label=f"Ø {dd} µm")
    axs[1, 1].axhline(20.0, color="#22c55e", ls="--", lw=1.3, label="Grenze < 20 mm")
    axs[1, 1].axvline(ref_max["v_ax_ms"], color="#38bdf8", ls=":", lw=1.5, label=f"v_ax = {ref_max['v_ax_ms']:.2f} m/s")
    axs[1, 1].set(title=f"4. Tropfen-Eindringtiefe (u_0 = {args.u_drop_ms:.1f} m/s)", xlabel="Sperrluft v_ax [m/s]", ylabel="Eindringtiefe [mm]", ylim=(0, 65))
    axs[1, 1].legend(fontsize=8)

    fig.suptitle(f"Sperrluft- & Luftspalt-Studie IK-04 — Projekt {args.from_project} (r_r={g['r_r']*1000:.1f} mm, δ={g['delta']*1000:.1f} mm, L={g['l_ax']*1000:.0f} mm)",
                 fontsize=12.5, fontweight="bold")
    plt.tight_layout(rect=[0, 0, 1, 0.95])
    png_path = os.path.join(out_dir, f"{args.out_prefix}_studie.png")
    fig.savefig(png_path, facecolor=fig.get_facecolor())
    plt.close(fig)

    res = {
        "projekt": args.from_project,
        "geometrie_mm": {"r_r": round(g["r_r"] * 1000, 2), "r_0": round(g["r_0"] * 1000, 2),
                         "delta": round(g["delta"] * 1000, 2), "l_ax": round(g["l_ax"] * 1000, 1)},
        "drossel_mm": args.drossel_mm,
        "stuetz_mbar": args.stuetz_mbar,
        "betriebspunkt_5k": ref_low,
        "betriebspunkt_max": ref_max,
        "windage_luft_glatt_w": round(float(p_air_glatt[-1]), 1),
        "windage_luft_genutet_w": round(float(p_air_nut[-1]), 1),
        "gesamt_mit_sperrluft_w": round(float(p_tot_purge[-1]), 1),
        "oelnebel_1pct_w": round(float(p_mist_1[-1]), 1),
        "oelnebel_2pct_w": round(float(p_mist_2[-1]), 1),
        "oelnebel_5pct_w": round(float(p_mist_5[-1]), 1),
        "netto_ersparnis_vs_1pct_kw": round(float((p_mist_1[-1] - p_tot_purge[-1]) / 1000.0), 2),
        "netto_ersparnis_vs_2pct_kw": round(float((p_mist_2[-1] - p_tot_purge[-1]) / 1000.0), 2),
        "tropfen_eindringtiefe_mm": drop_ref,
        "plot_png": png_path,
    }
    json_path = os.path.join(out_dir, f"{args.out_prefix}_studie.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
