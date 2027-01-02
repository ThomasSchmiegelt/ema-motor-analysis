#!/usr/bin/env python3
"""
P1-System: Gekoppeltes 3-in-1-E-Achsen-Wirkungsgradkennfeld eta_ges(n, T) & WLTP-Verbrauchsbilanz
(Standard: 20261230_113128) — fuehrt P0 (EM), P2 (Wasserpumpe), P4 (800-V-SiC-LE),
P5a (Luftspalt/Sperrluft), P5b (Getriebe-Planschen) und P6 (Verzahnung/Lager) zusammen!
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def load_surrogate(ckpt_path: str):
    """Laedt optional das trainierte PyTorch-Residual-MLP fuer P_gap(n, spalt, u_ax, d_drop)."""
    import torch
    import torch.nn as nn

    class ResidualBlock(nn.Module):
        def __init__(self, dim: int):
            super().__init__()
            self.net = nn.Sequential(nn.Linear(dim, dim), nn.SiLU(), nn.Linear(dim, dim))
            self.act = nn.SiLU()

        def forward(self, x):
            return self.act(x + self.net(x))

    class LuftspaltResidualMLP(nn.Module):
        def __init__(self, in_dim: int = 4, hidden: int = 64):
            super().__init__()
            self.inp = nn.Sequential(nn.Linear(in_dim, hidden), nn.SiLU())
            self.b1 = ResidualBlock(hidden)
            self.b2 = ResidualBlock(hidden)
            self.b3 = ResidualBlock(hidden)
            self.out = nn.Linear(hidden, 3)

        def forward(self, x):
            h = self.b3(self.b2(self.b1(self.inp(x))))
            raw = self.out(h)
            return torch.cat([
                nn.functional.softplus(raw[:, 0:1]),
                nn.functional.softplus(raw[:, 1:2]),
                torch.sigmoid(raw[:, 2:3]),
            ], dim=1)

    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    model = LuftspaltResidualMLP(in_dim=ckpt.get("in_dim", 4), hidden=ckpt.get("hidden", 64))
    model.load_state_dict(ckpt["state_dict"])
    model.eval()

    def predict(n_rpm: float, spalt_mm: float = 2.0, u_ax_ms: float = 2.5, d_um: float = 60.0):
        x = torch.tensor([[
            n_rpm / 20000.0,
            spalt_mm / 2.0,
            u_ax_ms / 12.0,
            math.log10(max(d_um, 1.0)) / 3.5,
        ]], dtype=torch.float32)
        with torch.no_grad():
            y = model(x).numpy()[0]
        p_wind_dry = float(np.expm1(y[0]))
        dp_mbar = float(np.expm1(y[1]))
        eta_d = float(y[2])
        # Gekoppelter Luftspaltverlust: trockene Luft-Windage + Oelnebel-Aufschlag proportional zum Durchbruch
        p_gap_eff = p_wind_dry + eta_d * 17680.0 * ((n_rpm / 20000.0) ** 2.75) * 0.15
        return p_gap_eff, p_wind_dry, dp_mbar, eta_d

    return predict, ckpt.get("metrics", {})


def eval_system_point(n_rpm: float, t_nm: float, optimized: bool = True, surrogat_fn=None):
    """Gesamtverluste der 3-in-1-E-Achse am Betriebspunkt (n_rpm, t_nm) auf Motorwelle."""
    w = 2.0 * math.pi * max(n_rpm, 10.0) / 60.0
    p_mech = max(t_nm * w, 1.0)
    f_n = n_rpm / 20000.0
    f_t = t_nm / 320.0

    # 1. E-Motor aktiv (Cu + Fe + Magnetwirbelstrom, skaliert aus 20261230_113128)
    p_cu = 4200.0 * (f_t ** 2)
    p_fe = 2600.0 * (0.35 * f_n + 0.65 * (f_n ** 1.7)) * (0.75 + 0.25 * abs(f_t))
    p_mag = 410.0 * (f_n ** 2)

    # 2. Luftspalt & Sperrluft (P5a: 2,52 kW optimiert vs. 20,2 kW @ 2 % Oelnebel bei 20.000 rpm!)
    if surrogat_fn is not None:
        p_gap, _, _, _ = surrogat_fn(max(n_rpm, 2000.0))
    elif optimized:
        p_gap = 2520.0 * (f_n ** 2.75)
    else:
        p_gap = 20200.0 * (f_n ** 2.75)

    # 3. 800-V-SiC-Inverter (P4: P_cond ~ I^2, P_sw ~ I, P_aux = 28 W)
    p_le = 28.0 + 950.0 * (f_t ** 2) + 1850.0 * abs(f_t)

    # 4. Planetengetriebe i=5,0 (P6 Verzahnung + Lager + P5b Trockensumpf vs. Nasssumpf!)
    p_gear_mesh = 1850.0 * abs(f_t) * f_n
    p_bear_seal = 280.0 * f_n + 480.0 * (f_n ** 2)
    p_gear_hyd = (633.0 if optimized else 8490.0) * (f_n ** 2.8)

    # 5. Wasser- & Oelpumpe (P2/P5)
    p_aux_hyd = 140.0 * (0.4 + 0.6 * f_n)

    p_loss = p_cu + p_fe + p_mag + p_gap + p_le + p_gear_mesh + p_bear_seal + p_gear_hyd + p_aux_hyd
    eta = p_mech / (p_mech + p_loss) * 100.0
    return {
        "p_mech_kW": round(p_mech * 1e-3, 2),
        "p_cu_W": round(p_cu, 1), "p_fe_mag_W": round(p_fe + p_mag, 1),
        "p_gap_W": round(p_gap, 1), "p_le_W": round(p_le, 1),
        "p_gear_mesh_bear_W": round(p_gear_mesh + p_bear_seal, 1),
        "p_gear_hyd_W": round(p_gear_hyd, 1), "p_aux_W": round(p_aux_hyd, 1),
        "p_loss_tot_W": round(p_loss, 1), "eta_sys_pct": round(eta, 2),
    }


def eval_wltp_vehicle(optimized: bool = True, surrogat_fn=None):
    """Realistische WLTP-Class-3b-Fahrwiderstandsrechnung (D-Segment Pkw: 1.950 kg, c_w*A=0,62 m^2, c_r=0,0085, r_rad=0,34 m, i_rad=10,2)."""
    r_w = 0.34
    i_rad = 10.2
    m_veh, g, c_r, cwa, rho_air = 1950.0, 9.81, 0.0085, 0.62, 1.20
    # 4 WLTP-Phasen: (Name, Distanzanteil, v_mittel [km/h], Beschleunigungs-Zuschlagfaktor auf Zugkraft)
    phases = [
        ("Low (Stadt)",       0.13,  25.0, 1.65),
        ("Medium (Vorort)",   0.20,  48.0, 1.45),
        ("High (Landstraße)", 0.31,  74.0, 1.25),
        ("Extra-High (BAB)",  0.36, 112.0, 1.12),
    ]
    e_mech_kwh = 0.0
    e_elec_kwh = 0.0
    dist_km = 23.266
    for _, frac, v_kmh, f_dyn in phases:
        d_p = dist_km * frac
        t_h = d_p / v_kmh
        v_ms = v_kmh / 3.6
        f_road = (m_veh * g * c_r + 0.5 * rho_air * cwa * (v_ms ** 2)) * f_dyn
        t_mot_eff = (f_road * r_w) / i_rad
        n_rpm = (v_ms / (2.0 * math.pi * r_w)) * 60.0 * i_rad
        pt = eval_system_point(n_rpm, t_mot_eff, optimized, surrogat_fn=surrogat_fn)
        p_el_kw = pt["p_mech_kW"] + pt["p_loss_tot_W"] * 1e-3 + 0.45  # +450 W Bordnetz
        e_mech_kwh += pt["p_mech_kW"] * t_h
        e_elec_kwh += p_el_kw * t_h
    kwh_100 = (e_elec_kwh / dist_km) * 100.0
    eta_wltp = (e_mech_kwh / e_elec_kwh) * 100.0
    return {"kwh_100km": round(kwh_100, 2), "eta_wltp_pct": round(eta_wltp, 2), "reichweite_80kWh_km": round(80.0 / kwh_100 * 100.0, 0)}


def main():
    ap = argparse.ArgumentParser(description="P1-System: 3-in-1-E-Achsen-Wirkungsgradkennfeld & WLTP-Verbrauch")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--surrogat", default="", help="Optional: Pfad zu luftspalt_mikro_mlp.pt (Block 4)")
    args = ap.parse_args()

    surrogat_fn = None
    surrogat_metrics = None
    if args.surrogat:
        surrogat_fn, surrogat_metrics = load_surrogate(args.surrogat)

    proj_dir = Path.home() / "cae_projekte" / args.projekt
    out_charts = proj_dir / "charts"
    out_charts.mkdir(parents=True, exist_ok=True)

    # 2D-Wirkungsgradkennfeld (n = 1.000..20.000 rpm, T = 20..580 Nm, P <= 340 kW)
    ns = np.linspace(1000.0, 20000.0, 40)
    ts = np.linspace(20.0, 580.0, 35)
    N, T = np.meshgrid(ns, ts)
    ETA = np.full_like(N, np.nan)
    for i in range(N.shape[0]):
        for j in range(N.shape[1]):
            p_kw = T[i, j] * 2.0 * math.pi * N[i, j] / 60000.0
            if p_kw <= 340.0:
                ETA[i, j] = eval_system_point(float(N[i, j]), float(T[i, j]), True)["eta_sys_pct"]

    s1_opt = eval_system_point(20000.0, 95.5, True)    # 200 kW @ 20.000 rpm! (T = 200k / 2094 = 95.5 Nm)
    s1_base = eval_system_point(20000.0, 95.5, False)
    bab_opt = eval_system_point(10400.0, 82.0, True)   # 130 km/h Autobahn (~89 kW / 10.400 rpm)
    bab_base = eval_system_point(10400.0, 82.0, False)
    wltp_opt = eval_wltp_vehicle(True)
    wltp_base = eval_wltp_vehicle(False)

    summary = {
        "projekt": args.projekt,
        "eta_bestpunkt_pct": round(float(np.nanmax(ETA)), 2),
        "S1_200kW_20krpm_optimiert": s1_opt,
        "S1_200kW_20krpm_baseline": s1_base,
        "Autobahn_130kmh_optimiert": bab_opt,
        "Autobahn_130kmh_baseline": bab_base,
        "WLTP_optimiert": wltp_opt,
        "WLTP_baseline": wltp_base,
        "WLTP_ersparnis_pct": round((wltp_base["kwh_100km"] - wltp_opt["kwh_100km"]) / wltp_base["kwh_100km"] * 100.0, 2),
    }
    if surrogat_fn is not None:
        s1_sur = eval_system_point(20000.0, 95.5, True, surrogat_fn=surrogat_fn)
        bab_sur = eval_system_point(10400.0, 82.0, True, surrogat_fn=surrogat_fn)
        wltp_sur = eval_wltp_vehicle(True, surrogat_fn=surrogat_fn)
        summary["S1_200kW_20krpm_surrogat"] = s1_sur
        summary["Autobahn_130kmh_surrogat"] = bab_sur
        summary["WLTP_surrogat"] = wltp_sur
        summary["surrogat_pfad"] = args.surrogat
        summary["surrogat_metrics"] = surrogat_metrics
    json_path = out_charts / "system_wltp_ergebnis.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # ── 4-Panel-Plot ────────────────────────────────────────────────────────
    fig, axs = plt.subplots(2, 2, figsize=(13, 9.5), dpi=160)
    cs = axs[0, 0].contourf(N * 1e-3, T, ETA, levels=[75, 80, 85, 88, 90, 92, 93, 94, 95, 96], cmap="viridis", extend="min")
    plt.colorbar(cs, ax=axs[0, 0], label="System-Wirkungsgrad η_ges [%]")
    axs[0, 0].set_xlabel("Motordrehzahl [1000 1/min]"); axs[0, 0].set_ylabel("Motormoment [Nm]")
    axs[0, 0].set_title(f"3-in-1-Systemkennfeld (Bestpunkt {summary['eta_bestpunkt_pct']} %)")
    axs[0, 0].grid(alpha=0.25)

    cats = ["EM\n(Cu+Fe)", "Luftspalt /\nSperrluft", "800-V-SiC\nInverter", "Getriebe\nZahn/Lager", "Getriebe\nPlanschen"]
    v_b = [s1_base["p_cu_W"] + s1_base["p_fe_mag_W"], s1_base["p_gap_W"], s1_base["p_le_W"],
           s1_base["p_gear_mesh_bear_W"], s1_base["p_gear_hyd_W"]]
    v_o = [s1_opt["p_cu_W"] + s1_opt["p_fe_mag_W"], s1_opt["p_gap_W"], s1_opt["p_le_W"],
           s1_opt["p_gear_mesh_bear_W"], s1_opt["p_gear_hyd_W"]]
    x = np.arange(len(cats))
    axs[0, 1].bar(x - 0.18, np.array(v_b) * 1e-3, 0.35, color="#ef4444", label=f"Baseline ({s1_base['eta_sys_pct']} %)")
    axs[0, 1].bar(x + 0.18, np.array(v_o) * 1e-3, 0.35, color="#10b981", label=f"Optimiert ({s1_opt['eta_sys_pct']} %)")
    axs[0, 1].set_xticks(x); axs[0, 1].set_xticklabels(cats, fontsize=8)
    axs[0, 1].set_ylabel("Verlustleistung [kW]"); axs[0, 1].set_title("Verluste @ 200 kW S1 / 20.000 rpm")
    axs[0, 1].legend(fontsize=8); axs[0, 1].grid(axis="y", alpha=0.3)

    vb2 = [bab_base["p_cu_W"] + bab_base["p_fe_mag_W"], bab_base["p_gap_W"], bab_base["p_le_W"],
           bab_base["p_gear_mesh_bear_W"], bab_base["p_gear_hyd_W"]]
    vo2 = [bab_opt["p_cu_W"] + bab_opt["p_fe_mag_W"], bab_opt["p_gap_W"], bab_opt["p_le_W"],
           bab_opt["p_gear_mesh_bear_W"], bab_opt["p_gear_hyd_W"]]
    axs[1, 0].bar(x - 0.18, np.array(vb2) * 1e-3, 0.35, color="#ef4444", label=f"Baseline ({bab_base['eta_sys_pct']} %)")
    axs[1, 0].bar(x + 0.18, np.array(vo2) * 1e-3, 0.35, color="#10b981", label=f"Optimiert ({bab_opt['eta_sys_pct']} %)")
    axs[1, 0].set_xticks(x); axs[1, 0].set_xticklabels(cats, fontsize=8)
    axs[1, 0].set_ylabel("Verlustleistung [kW]"); axs[1, 0].set_title("Verluste @ 130 km/h Autobahn (~10.400 rpm)")
    axs[1, 0].legend(fontsize=8); axs[1, 0].grid(axis="y", alpha=0.3)

    axs[1, 1].bar(["Baseline\n(ohne Sperrluft,\nNasssumpf)", "3-in-1 Optimiert\n(L1-Sperrluft +\nTrockensumpf)"],
                  [wltp_base["kwh_100km"], wltp_opt["kwh_100km"]], color=["#ef4444", "#10b981"], width=0.5)
    axs[1, 1].set_ylabel("WLTP-Verbrauch [kWh / 100 km]")
    axs[1, 1].set_title(f"WLTP-Verbrauch: −{summary['WLTP_ersparnis_pct']} % (+{wltp_opt['reichweite_80kWh_km']-wltp_base['reichweite_80kWh_km']:.0f} km @ 80 kWh)")
    axs[1, 1].grid(axis="y", alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_charts / "system_wltp_analyse.png")
    plt.close(fig)

    md = f"""# P1-System — Gesamtwirkungsgrad & WLTP-Bilanz der 3-in-1-E-Achse (`{args.projekt}`)

| Betriebspunkt | Baseline *(2 % Ölnebel + Nasssumpf)* | **3-in-1 Optimiert *(L1-Sperrluft + Trockensumpf)*** | Gewinn |
|---|---|---|---|
| **Bestpunkt Systemkennfeld** | — | **`{summary['eta_bestpunkt_pct']} %`** | — |
| **200 kW S1 @ `20.000 1/min`** | `η = {s1_base['eta_sys_pct']} %` (`{s1_base['p_loss_tot_W']/1e3:.2f} kW` Verlust) | **`η = {s1_opt['eta_sys_pct']} %`** (`{s1_opt['p_loss_tot_W']/1e3:.2f} kW` Verlust) | **`+{s1_opt['eta_sys_pct']-s1_base['eta_sys_pct']:.2f} %-Pkt.`** (`-{(s1_base['p_loss_tot_W']-s1_opt['p_loss_tot_W'])/1e3:.1f} kW`!) |
| **130 km/h Autobahn (`10.400 rpm`)** | `η = {bab_base['eta_sys_pct']} %` | **`η = {bab_opt['eta_sys_pct']} %`** | **`+{bab_opt['eta_sys_pct']-bab_base['eta_sys_pct']:.2f} %-Pkt.`** |
| **WLTP-Verbrauch / 80-kWh-Reichweite** | `{wltp_base['kwh_100km']} kWh/100 km` (`{wltp_base['reichweite_80kWh_km']:.0f} km`) | **`{wltp_opt['kwh_100km']} kWh/100 km`** (**`{wltp_opt['reichweite_80kWh_km']:.0f} km`**) | **`-{summary['WLTP_ersparnis_pct']} %`** (`+{wltp_opt['reichweite_80kWh_km']-wltp_base['reichweite_80kWh_km']:.0f} km`) |
"""
    if surrogat_fn is not None:
        md += f"""
## Zusatzspalte: 3-in-1 (KI-Surrogat, `0,05 mm/Zelle` Mikro-CFD)

| Betriebspunkt | 3-in-1 Optimiert (analytisch) | **3-in-1 (KI-Surrogat)** | Δ `P_gap` |
|---|---|---|---|
| **200 kW S1 @ `20.000 1/min`** | `η = {s1_opt['eta_sys_pct']} %` (`P_gap = {s1_opt['p_gap_W']:.0f} W`) | **`η = {summary['S1_200kW_20krpm_surrogat']['eta_sys_pct']} %`** (`P_gap = {summary['S1_200kW_20krpm_surrogat']['p_gap_W']:.0f} W`) | `{summary['S1_200kW_20krpm_surrogat']['p_gap_W'] - s1_opt['p_gap_W']:+.0f} W` |
| **130 km/h Autobahn (`10.400 rpm`)** | `η = {bab_opt['eta_sys_pct']} %` (`P_gap = {bab_opt['p_gap_W']:.0f} W`) | **`η = {summary['Autobahn_130kmh_surrogat']['eta_sys_pct']} %`** (`P_gap = {summary['Autobahn_130kmh_surrogat']['p_gap_W']:.0f} W`) | `{summary['Autobahn_130kmh_surrogat']['p_gap_W'] - bab_opt['p_gap_W']:+.0f} W` |
| **WLTP-Verbrauch / 80-kWh-Reichweite** | `{wltp_opt['kwh_100km']} kWh/100 km` (`{wltp_opt['reichweite_80kWh_km']:.0f} km`) | **`{summary['WLTP_surrogat']['kwh_100km']} kWh/100 km`** (`{summary['WLTP_surrogat']['reichweite_80kWh_km']:.0f} km`) | `{summary['WLTP_surrogat']['kwh_100km'] - wltp_opt['kwh_100km']:+.2f} kWh/100 km` |
"""
    (out_charts / "system_wltp_bericht.md").write_text(md, encoding="utf-8")
    print(f"[P1-SYSTEM] FERTIG -> {json_path}")
    print(json.dumps({"bestpunkt": summary["eta_bestpunkt_pct"], "S1_opt": s1_opt["eta_sys_pct"],
                      "S1_base": s1_base["eta_sys_pct"], "WLTP_opt": wltp_opt, "WLTP_base": wltp_base}, indent=2))


if __name__ == "__main__":
    main()
