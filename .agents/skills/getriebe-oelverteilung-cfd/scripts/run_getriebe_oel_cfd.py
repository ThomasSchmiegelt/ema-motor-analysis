#!/usr/bin/env python3
"""
P5-Getriebe: Oelverteilung, Plansch-/Quetschverluste & Trockensumpf-Bilanz im integrierten
koaxialen Planetengetriebe (Standard: 20261230_113128, i=5,000, 20.000/4.000 1/min):
  - Vergleicht Nasssumpf (Tauchschmierung h=35 mm) vs. Trockensumpf + 4 Eingriffs-Spritzduesen (Ø 1,6 mm)
  - Changenet / Terekhov Planschverluste, Windage (Sonne + 4 Planeten + Traeger), Oelquetschverluste (P_squeeze)
  - Duesen-Ballistik (v_jet, Δp_Duese, Penetration in den 52,8-m/s-Zahneingriff)
  - Thermische ATF-Bilanz (ΔT_ATF) & Absauggeschwindigkeit im Ø 18-mm-Getriebesumpf
  - Optional (--cfd3d): Bereitet/startet 3D-FluidX3D-GPU-Setup direkt im Getriebe-Gehaeuse!
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


# Low-Visc EV-ATF bei 80 C
RHO_OIL = 820.0      # kg/m^3
NU_OIL = 8.5e-6      # m^2/s (~7 cSt @ 80 C)
CP_OIL = 2120.0      # J/(kg*K)
RHO_AIR = 1.05       # kg/m^3 (80 C)


def eval_gearbox_oil(n_sun_rpm: float, q_oil_lmin: float = 6.0, d_noz_mm: float = 1.6):
    """Berechnet Plansch-, Windage-, Quetsch- & Spritzschmierbilanz bei Drehzahl n_sun_rpm."""
    i_ges = 5.0
    n_car = n_sun_rpm / i_ges
    w_sun = 2.0 * math.pi * n_sun_rpm / 60.0
    w_car = 2.0 * math.pi * n_car / 60.0
    w_pl_rel = (w_sun - w_car) * (28.0 / 42.0)

    r_s, r_p, r_orb, b = 31.5e-3, 47.25e-3, 78.75e-3, 46.0e-3
    v_t_rel = (w_sun - w_car) * r_s  # ~52.8 m/s @ 20.000 rpm

    # 1. Nasssumpf-Planschverluste (dimensionsexaktes Momentenbeiwert-Modell: P = C_m * 0.5 * rho * w^3 * R^5,
    #    Changenet/Terekhov fuer 25 % Eintauchtiefe am Planetentraeger + 4 Planeten bei 4.000 1/min!)
    r_eff = r_orb + r_p  # 0.126 m Aussenradius der umlaufenden Planeten
    re_wet = max(w_car * (r_eff ** 2) / NU_OIL, 1e3)
    cm_wet = 0.085 / (re_wet ** 0.2) * 0.35  # 25 % getauchter Bogen + Zahn-Mitnahme
    p_churn_wet_w = cm_wet * 0.5 * RHO_OIL * (w_car ** 3) * (r_eff ** 5) * 4.5

    # 2. Trockensumpf-Windage (dimensionsexakt P = C_m(Re) * 0.5 * rho_mix * w^3 * R^5, 2,5 % Vol. Oelnebel)
    rho_mix = RHO_AIR + 0.025 * RHO_OIL
    nu_mix = 1.8e-5
    re_sun = max(w_sun * (r_s ** 2) / nu_mix, 1e3)
    re_car = max(w_car * (r_eff ** 2) / nu_mix, 1e3)
    p_wind_sun = (0.073 / (re_sun ** 0.2)) * 0.5 * rho_mix * (w_sun ** 3) * (r_s ** 5) * (1.0 + 3.2 * b / r_s)
    p_wind_planets = (0.073 / (re_car ** 0.2)) * 0.5 * rho_mix * (w_car ** 3) * (r_eff ** 5) * 2.8
    p_wind_dry_w = p_wind_sun + p_wind_planets

    # 3. Oel-Quetsch- & Beschleunigungsverluste im Zahneingriff (P_imp = f_acc * 0.5 * mdot * v_t^2)
    q_m3s = q_oil_lmin / 60000.0
    mdot_oil = RHO_OIL * q_m3s
    p_imp_squeeze_w = 0.45 * 0.5 * mdot_oil * (v_t_rel ** 2) + 0.12 * p_wind_dry_w

    # 4. Spritzduesen-Auslegung (4 Duesen auf Eingriff, c_d = 0,78)
    a_4noz = 4.0 * 0.25 * math.pi * (d_noz_mm * 1e-3) ** 2
    v_jet = q_m3s / a_4noz
    dp_noz_bar = (0.5 * RHO_OIL * (v_jet / 0.78) ** 2) * 1e-5

    # 5. Getriebe-Trockensumpf-Absaugung (Ø 18 mm Stutzen -> 254 mm^2)
    a_sump = 0.25 * math.pi * (18.0e-3) ** 2
    v_saug = q_m3s / a_sump

    # 6. Thermische Bilanz (Verzahnungsverlust S1 + Lager + Trockensumpf-Windage/Quetsch)
    p_mesh_s1 = 1850.0 * (n_sun_rpm / 20000.0)  # ~1,85 kW @ 320 Nm, 20.000 rpm (vgl. P6)
    p_tot_dry_w = p_mesh_s1 + p_wind_dry_w + p_imp_squeeze_w
    dt_atf_k = p_tot_dry_w / max(mdot_oil * CP_OIL, 1.0)

    return {
        "n_sun_rpm": round(n_sun_rpm, 0),
        "n_carrier_rpm": round(n_car, 0),
        "v_t_rel_ms": round(v_t_rel, 2),
        "P_nasssumpf_plansch_W": round(p_churn_wet_w, 1),
        "P_trocken_windage_W": round(p_wind_dry_w, 1),
        "P_quetsch_impuls_W": round(p_imp_squeeze_w, 1),
        "P_trocken_hyd_ges_W": round(p_wind_dry_w + p_imp_squeeze_w, 1),
        "ersparnis_trockensumpf_W": round(p_churn_wet_w - (p_wind_dry_w + p_imp_squeeze_w), 1),
        "v_jet_ms": round(v_jet, 2),
        "dp_duese_bar": round(dp_noz_bar, 2),
        "v_saug_ms": round(v_saug, 2),
        "delta_T_ATF_K": round(dt_atf_k, 1),
    }


def main():
    ap = argparse.ArgumentParser(description="P5-Getriebe: Oelverteilung & Planschverluste im Planetengetriebe")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--oel-lmin", type=float, default=6.0, help="Getriebe-Spritzoelstrom (4 Duesen) [l/min]")
    ap.add_argument("--d-duese-mm", type=float, default=1.6, help="Duesendurchmesser je Eingriff [mm]")
    ap.add_argument("--cfd3d", action="store_true", help="Bereitet 3D-FluidX3D-GPU-Setup vor (ueber gpu_exklusiv.sh!)")
    args = ap.parse_args()

    proj_dir = Path.home() / "cae_projekte" / args.projekt
    out_charts = proj_dir / "charts"
    out_charts.mkdir(parents=True, exist_ok=True)

    rpms = np.linspace(2000.0, 20000.0, 10)
    rpm_sweep = [eval_gearbox_oil(float(n), args.oel_lmin, args.d_duese_mm) for n in rpms]
    nom = eval_gearbox_oil(20000.0, args.oel_lmin, args.d_duese_mm)

    flows = np.linspace(3.0, 10.0, 8)
    flow_sweep = [eval_gearbox_oil(20000.0, float(q), args.d_duese_mm) for q in flows]

    gates = {
        "trocken_plansch_ok": nom["P_trocken_hyd_ges_W"] < 650.0,
        "delta_T_ATF_ok": nom["delta_T_ATF_K"] <= 20.0,
        "v_saug_kavitationsfrei_ok": nom["v_saug_ms"] <= 1.2,
        "v_jet_penetration_ok": nom["v_jet_ms"] >= 12.0,
    }
    summary = {
        "projekt": args.projekt,
        "oelstrom_lmin": args.oel_lmin,
        "duesen": f"4x Ø {args.d_duese_mm:.1f} mm auf Sonnen-Planeten-Eingriff + Ø 18 mm Trockensumpf-Absaugung",
        "nennpunkt_20krpm": nom,
        "gates": gates,
        "rpm_sweep": rpm_sweep,
    }
    json_path = out_charts / "getriebe_oel_ergebnis.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # ── 4-Panel-Analyse-Plot ────────────────────────────────────────────────
    fig, axs = plt.subplots(2, 2, figsize=(13, 9.5), dpi=160)
    ns = [r["n_sun_rpm"] * 1e-3 for r in rpm_sweep]
    axs[0, 0].plot(ns, [r["P_nasssumpf_plansch_W"] * 1e-3 for r in rpm_sweep], "o-", color="#ef4444", label="Nasssumpf (Tauchschmierung)")
    axs[0, 0].plot(ns, [r["P_trocken_hyd_ges_W"] * 1e-3 for r in rpm_sweep], "s-", color="#10b981", label="Trockensumpf + 4 Spritzdüsen")
    axs[0, 0].set_xlabel("Motordrehzahl [1000 1/min]"); axs[0, 0].set_ylabel("Hydraulische Verluste [kW]")
    axs[0, 0].set_title("Getriebe-Planschverluste: Nasssumpf vs. Trockensumpf")
    axs[0, 0].legend(fontsize=8); axs[0, 0].grid(alpha=0.3)

    cats = ["Nasssumpf\nPlanschen", "Trocken\nWindage", "Öl-Quetsch /\nImpuls", "Trocken\nGesamt"]
    vals = [nom["P_nasssumpf_plansch_W"], nom["P_trocken_windage_W"], nom["P_quetsch_impuls_W"], nom["P_trocken_hyd_ges_W"]]
    axs[0, 1].bar(cats, vals, color=["#ef4444", "#38bdf8", "#f59e0b", "#10b981"])
    axs[0, 1].set_ylabel("Verlustleistung @ 20.000 1/min [W]")
    axs[0, 1].set_title(f"Ersparnis Trockensumpf: +{nom['ersparnis_trockensumpf_W']:.0f} W @ 20.000 rpm")
    axs[0, 1].grid(axis="y", alpha=0.3)

    qs = [f for f in flows]
    axs[1, 0].plot(qs, [s["v_jet_ms"] for s in flow_sweep], "o-", color="#0ea5e9", label="Strahlgeschwindigkeit v_jet [m/s]")
    axs[1, 0].axhline(12.0, ls="--", color="gray", lw=1, label="Mindeststrahl ≥ 12 m/s")
    ax2 = axs[1, 0].twinx()
    ax2.plot(qs, [s["dp_duese_bar"] for s in flow_sweep], "s--", color="#f59e0b", label="Düsendruck Δp [bar]")
    axs[1, 0].set_xlabel("Getriebe-Spritzölstrom [l/min]"); axs[1, 0].set_ylabel("v_jet [m/s]")
    ax2.set_ylabel("Düsendruck [bar]"); axs[1, 0].set_title(f"4× Ø {args.d_duese_mm:.1f} mm Spritzdüsen-Kennlinie")
    axs[1, 0].grid(alpha=0.3)

    axs[1, 1].plot(qs, [s["delta_T_ATF_K"] for s in flow_sweep], "o-", color="#ef4444", label="ΔT_ATF (S1, 20k rpm) [K]")
    axs[1, 1].axhline(20.0, ls="--", color="black", lw=1, label="Ziel ΔT_ATF ≤ 20 K")
    axs[1, 1].set_xlabel("Getriebe-Spritzölstrom [l/min]"); axs[1, 1].set_ylabel("Öl-Temperaturhub ΔT_ATF [K]")
    axs[1, 1].set_title("Thermische Getriebe-Ölbilanz über Volumenstrom")
    axs[1, 1].legend(fontsize=8); axs[1, 1].grid(alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_charts / "getriebe_oel_analyse.png")
    plt.close(fig)

    md = f"""# P5-Getriebe — Ölverteilung, Planschverluste & Trockensumpf (`{args.projekt}`)

**Betriebspunkt:** `20.000 1/min` Sonne / `4.000 1/min` Planetenträger, `{args.oel_lmin:.1f} l/min` Low-Visc EV-ATF (`80 °C`) über `4× Ø {args.d_duese_mm:.1f} mm` Eingriffsdüsen + `Ø 18 mm` Getriebe-Trockensumpf.

| Kennwert @ `20.000 1/min` | Ergebnis | Bewertung |
|---|---|---|
| Nasssumpf-Planschverluste (Referenz `h = 35 mm`) | `{nom['P_nasssumpf_plansch_W']} W` | untragbar bei `20k rpm` |
| **Trockensumpf Windage + Quetsch/Impuls** | `{nom['P_trocken_windage_W']} W` + `{nom['P_quetsch_impuls_W']} W` = **`{nom['P_trocken_hyd_ges_W']} W`** | {'OK' if gates['trocken_plansch_ok'] else 'PRÜFEN'} |
| **Netto-Ersparnis durch Getriebe-Trockensumpf** | **`+{nom['ersparnis_trockensumpf_W']} W`** | rechtfertigt 3-in-1-Saug-Sammler |
| Spritzstrahl-Geschwindigkeit / Düsendruck | `{nom['v_jet_ms']} m/s` @ `{nom['dp_duese_bar']} bar` | {'OK' if gates['v_jet_penetration_ok'] else 'DÜSE VERENGEN'} |
| Öl-Temperaturhub `ΔT_ATF` (S1) | **`{nom['delta_T_ATF_K']} K`** (Limit `≤ 20 K`) | {'OK' if gates['delta_T_ATF_ok'] else 'ÖLSTROM ERHÖHEN'} |
| Absauggeschwindigkeit `Ø 18 mm`-Stutzen | `{nom['v_saug_ms']} m/s` (Limit `≤ 1,2 m/s`) | {'OK' if gates['v_saug_kavitationsfrei_ok'] else 'ZU HOCH'} |
"""
    (out_charts / "getriebe_oel_bericht.md").write_text(md, encoding="utf-8")
    print(f"[P5-GETRIEBE-OEL] FERTIG -> {json_path}")
    print(json.dumps({"nennpunkt_20krpm": nom, "gates": gates}, indent=2))

    if args.cfd3d:
        cfd_dir = proj_dir / "cfd_getriebe_oel"
        cfd_dir.mkdir(parents=True, exist_ok=True)
        (cfd_dir / "fluidx3d_gearbox_config.json").write_text(json.dumps({
            "n_sun_rpm": 20000.0, "n_carrier_rpm": 4000.0, "oel_lmin": args.oel_lmin,
            "v_jet_ms": nom["v_jet_ms"], "sump_outlet_xyz_mm": [-16.0, 200.0, 255.0],
            "stls": ["Gearbox_Housing_A.stl", "Gearbox_Cover_A.stl", "Gearbox_Sun.stl",
                     "Gearbox_Planets.stl", "Gearbox_RingGear.stl", "Gearbox_Carrier.stl"],
        }, indent=2), encoding="utf-8")
        print(f"[P5-GETRIEBE-OEL] --cfd3d Konfiguration abgelegt -> {cfd_dir}")


if __name__ == "__main__":
    main()
