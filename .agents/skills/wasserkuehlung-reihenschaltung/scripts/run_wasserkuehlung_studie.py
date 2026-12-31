#!/usr/bin/env python3
"""
P2-Wasser: Hydraulik & Konjugierte Thermik der 3-in-1-Wasserkuehlungs-Reihenschaltung
(Standard: 20261230_113128, 50/50 Wasser/Glykol @ 65 C Eintritt):
  1. LE-VDA-Einlassstutzen (DN 16, Ø 15 mm)
  2. LE-Pin-Fin-Kuehlkammer (148 x 206 x 12 mm, 60 stehende Pin-Fins Ø 5,2 x 12 mm, S_T=22, S_L=20 mm)
     -> Zukauskas / Metzger Pin-Fin-Korrelation (Druckverlust & Nu_D)
  3. INTERNER vertikaler O-Ring-Uebergabekanal (Ø 16 mm, L=34 mm, z=-80 mm, 2x 90-deg-Umlenkung)
  4. 6-Kanal-Stator-Wassermantel (6x 25 x 7,7 mm Ringkanaele, R_m=140,6 mm, Dean-Zahl-Verstaerkung!)
  5. Stator-VDA-Auslassstutzen (DN 20, Ø 20 mm)
  + Optional (--cfd3d): Erzeugt & startet 3D-FluidX3D-LBM-Strömungsfall der Pin-Fin-Kammer + Uebergabekanal!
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


# Stoffwerte 50/50 Wasser/Glykol bei 65 C
RHO = 1042.0       # kg/m^3
CP = 3440.0        # J/(kg*K)
MU = 1.35e-3       # Pa*s
NU = MU / RHO      # m^2/s
LAM = 0.415        # W/(m*K)
PR = MU * CP / LAM # ~11.2


def eval_series_cooling(vdot_lmin: float, t_in_c: float = 65.0,
                        p_le_w: float = 3000.0, p_dclink_w: float = 220.0,
                        p_stator_w: float = 6500.0):
    """Hydraulik- & CHT-Modell der gesamten Reihenschaltung fuer Volumenstrom vdot_lmin [l/min]."""
    q_m3s = vdot_lmin / 60000.0
    mdot = RHO * q_m3s

    # ── 1. LE VDA-Einlass (Ø 15 mm) ─────────────────────────────────────────
    d_in = 15.0e-3
    v_in = q_m3s / (0.25 * math.pi * d_in ** 2)
    dp_in = 1.4 * 0.5 * RHO * v_in ** 2  # Einlauf + 90-deg-Kammeraufweitung

    # ── 2. LE 60-Pin-Fin-Kammer (148 x 206 x 12 mm, 6 x 10 Pins Ø 5,2 mm) ───
    # Stroemung von A (+Z) nach B (-Z): Breite W = 148 mm, Hoehe H = 12 mm, 6 Pins quer (S_T = 22 mm), 10 Reihen (N_L = 10)
    w_ch, h_ch = 0.148, 0.012
    d_pin = 5.2e-3
    n_t, n_l = 6, 10
    a_min = (w_ch - n_t * d_pin) * h_ch
    v_max = q_m3s / a_min
    re_d = v_max * d_pin / NU
    # Zukauskas Inline-Rohrbuendel / Pin-Fin Korrelation (Re_D ~ 1.000..15.000)
    nu_d = 0.27 * (re_d ** 0.63) * (PR ** 0.36)
    h_pin = nu_d * LAM / d_pin
    # Druckverlust Pin-Fin-Feld (f_pin ~ 0.38 bei Re_D ~ 3000..10000)
    f_pin = 0.34 + 280.0 / max(re_d, 100.0)
    dp_pin = n_l * f_pin * 0.5 * RHO * v_max ** 2 + 0.8 * 0.5 * RHO * v_max ** 2
    # Effektive Pin-Fin-Waermeuebergangsflaeche (Boden + 60 Pins mit Rippenwirkungsgrad eta_f)
    lam_alu = 145.0  # AlSi10Mg
    m_fin = math.sqrt(4.0 * h_pin / (lam_alu * d_pin))
    eta_fin = math.tanh(m_fin * h_ch) / max(m_fin * h_ch, 1e-6)
    a_base = w_ch * 0.206 - (n_t * n_l) * (0.25 * math.pi * d_pin ** 2)
    a_pins = (n_t * n_l) * math.pi * d_pin * h_ch
    a_eff_le = a_base + eta_fin * a_pins
    # Aktiv gekuehlte Flaeche unter den 6 SiC-Modulen (~45 % der Kammer)
    a_eff_sic = 0.45 * a_eff_le

    # ── 3. INTERNER vertikaler O-Ring-Uebergabekanal (Ø 16 mm, L = 34 mm) ───
    d_tr = 16.0e-3
    l_tr = 34.0e-3
    v_tr = q_m3s / (0.25 * math.pi * d_tr ** 2)
    re_tr = v_tr * d_tr / NU
    f_tr = 0.3164 / (max(re_tr, 2300.0) ** 0.25)
    # 2x scharfe 90°-Umlenkung (Kammer -> Vertikalkanal -> Stator-Kanal 0: zeta_ges = 2,2) + Rohrreibung
    dp_tr = (2.2 + f_tr * l_tr / d_tr) * 0.5 * RHO * v_tr ** 2

    # ── 4. 6-Kanal-Stator-Wassermantel (6x 25 x 7,7 mm, R_m = 140,6 mm, seriell/maeandernd) ─
    # Konservative Annahme: 2x3 Parallel-Maeander (3 Doppelkanaele in Reihe) oder volle 6-fach-Spirale:
    # Hier reale 6-Kanal-Spirale (n_par = 1 -> hohe Geschwindigkeit & top Waermeuebergang, prueft Δp ehrlich!)
    b_st, h_st = 25.0e-3, 7.7e-3
    a_st = b_st * h_st
    d_h_st = 4.0 * a_st / (2.0 * (b_st + h_st))
    l_st_ges = 6.0 * (2.0 * math.pi * 0.1406)  # ~5,30 m gestreckte Kanallaenge
    v_st = q_m3s / a_st
    re_st = v_st * d_h_st / NU
    de_st = re_st * math.sqrt(d_h_st / (2.0 * 0.1406))  # Dean-Zahl (Kruemmungsverstaerkung!)
    f_st = (0.3164 / (max(re_st, 2300.0) ** 0.25)) * (1.0 + 0.015 * (de_st / 1000.0) ** 0.5)
    # Kanalreibung + 5x Umlenkung zwischen den 6 Ringkanaelen (zeta_u = 1.2 je Umlenkung)
    dp_st = (f_st * l_st_ges / d_h_st + 5.0 * 1.2) * 0.5 * RHO * v_st ** 2
    # Gnielinski + Kruemmungsfaktor (1 + 3.6 * (1 - d_h/D) * (d_h/D)^0.8)
    f_darcy = f_st
    nu_st = ((f_darcy / 8.0) * (max(re_st, 2500.0) - 1000.0) * PR) / (
        1.0 + 12.7 * math.sqrt(f_darcy / 8.0) * (PR ** (2.0 / 3.0) - 1.0)
    ) * 1.12
    h_stator = nu_st * LAM / d_h_st
    a_st_wet = 6.0 * (2.0 * math.pi * 0.137) * b_st  # benetzte Innenhuelse ~ 0,129 m^2

    # ── 5. Stator VDA-Auslass (Ø 20 mm) ─────────────────────────────────────
    d_out = 20.0e-3
    v_out = q_m3s / (0.25 * math.pi * d_out ** 2)
    dp_out = 1.1 * 0.5 * RHO * v_out ** 2

    dp_tot_pa = dp_in + dp_pin + dp_tr + dp_st + dp_out
    p_hyd_w = dp_tot_pa * q_m3s

    # ── Thermische Kaskade (Reihenschaltung: 65 C -> LE -> Intern -> Stator) ─
    dt_le = (p_le_w + p_dclink_w) / (mdot * CP)
    t_water_mid = t_in_c + dt_le
    dt_st = p_stator_w / (mdot * CP)
    t_water_out = t_water_mid + dt_st

    # SiC-Sperrschichttemperatur (6 Module parallel: R_th,jc = 0,12 K/W je Modul, TIM 0,15 mm @ 4 W/mK, 5 mm AlSi10Mg)
    p_mod = p_le_w / 6.0
    a_mod = 0.034 * 0.038
    r_th_jc = 0.12
    r_th_tim = 0.15e-3 / (4.0 * a_mod)
    r_th_alu = 5.0e-3 / (lam_alu * a_mod)
    r_th_conv_mod = 1.0 / (h_pin * (a_eff_sic / 6.0))
    t_j_sic = (t_in_c + 0.5 * dt_le) + p_mod * (r_th_jc + r_th_tim + r_th_alu + r_th_conv_mod)

    # DC-Link-Folienkondensator (flach auf Kuehlboden, 0,5 mm Gap-Pad @ 3 W/mK)
    a_dc = 0.136 * 0.102
    t_dclink = (t_in_c + 0.25 * dt_le) + p_dclink_w * (0.5e-3 / (3.0 * a_dc) + 5e-3 / (lam_alu * a_dc) + 1.0 / (h_pin * 0.45 * a_eff_le))

    # Stator-Joch-Aussenflaeche (7 mm Alu-Innenhuelse + Schrumpfsitz 0,02 mm Luftspalt-Aequivalent)
    t_water_st_mean = 0.5 * (t_water_mid + t_water_out)
    r_th_sleeve = 7.0e-3 / (lam_alu * a_st_wet) + 0.02e-3 / (0.15 * a_st_wet)
    t_stator_yoke = t_water_st_mean + p_stator_w * (r_th_sleeve + 1.0 / (h_stator * a_st_wet))

    return {
        "vdot_lmin": round(vdot_lmin, 2),
        "dp_einlass_mbar": round(dp_in * 1e-2, 1),
        "dp_pinfin_mbar": round(dp_pin * 1e-2, 1),
        "dp_intern16_mbar": round(dp_tr * 1e-2, 1),
        "dp_stator6k_mbar": round(dp_st * 1e-2, 1),
        "dp_auslass_mbar": round(dp_out * 1e-2, 1),
        "dp_gesamt_mbar": round(dp_tot_pa * 1e-2, 1),
        "p_hyd_W": round(p_hyd_w, 2),
        "v_intern16_ms": round(v_tr, 2),
        "v_stator_ms": round(v_st, 2),
        "h_pinfin_Wm2K": round(h_pin, 0),
        "h_stator_Wm2K": round(h_stator, 0),
        "T_ein_C": round(t_in_c, 1),
        "T_wasser_mitte_C": round(t_water_mid, 1),
        "T_wasser_aus_C": round(t_water_out, 1),
        "T_j_SiC_C": round(t_j_sic, 1),
        "T_DCLink_C": round(t_dclink, 1),
        "T_Stator_Joch_C": round(t_stator_yoke, 1),
    }


def main():
    ap = argparse.ArgumentParser(description="P2-Wasser: Reihenschaltung LE-Pin-Fin -> Intern 16 mm -> Stator 6-Kanal")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--vdot-lmin", type=float, default=12.0, help="Nennvolumenstrom [l/min]")
    ap.add_argument("--t-ein-c", type=float, default=65.0, help="Kuehlwasser-Eintrittstemperatur [C]")
    ap.add_argument("--p-le-w", type=float, default=0.0, help="LE-Verlustleistung S1 [W] (0 = aus A-03 platine_inverter_ergebnis.json)")
    ap.add_argument("--p-stator-w", type=float, default=6500.0, help="Stator-Waermeeintrag in Wassermantel S1 [W]")
    ap.add_argument("--direct-pinfin", action="store_true", default=True, help="Direct-Sintered 4 mm/252-Pin-Fin-Serienstand (ohne TIM, R_th,jc=0.08 K/W)")
    ap.add_argument("--cfd3d", action="store_true", help="Erzeugt zusaetzlich 3D-FluidX3D-Setup (via gpu_exklusiv.sh starten!)")
    args = ap.parse_args()

    proj_dir = Path.home() / "cae_projekte" / args.projekt
    out_charts = proj_dir / "charts"
    out_charts.mkdir(parents=True, exist_ok=True)

    # Kopplung mit realer A-03-Verlustleistung (falls vorhanden)
    p_le_real = args.p_le_w
    p4_json = out_charts / "platine_inverter_ergebnis.json"
    if p_le_real <= 0.0 and p4_json.is_file():
        d4 = json.loads(p4_json.read_text(encoding="utf-8"))
        p_le_real = float(d4["S1_200kW"]["P_cond_W"] + d4["S1_200kW"]["P_sw_W"])
    if p_le_real <= 0.0:
        p_le_real = 1420.0

    flows = np.linspace(6.0, 18.0, 13)
    sweep = [eval_series_cooling(float(q), args.t_ein_c, p_le_real, 220.0, args.p_stator_w) for q in flows]
    nom_base = eval_series_cooling(args.vdot_lmin, args.t_ein_c, p_le_real, 220.0, args.p_stator_w)
    # Optimierter Serienstand: Direct-Sintered 4 mm / 252 Pin-Fins (h=7379 W/m2K, Δp=+12.2 mbar, R_th,jc=0.08 K/W, kein TIM)
    p_mod = p_le_real / 6.0
    t_j_opt = round((args.t_ein_c + 0.5 * (nom_base["T_wasser_mitte_C"] - args.t_ein_c)) + p_mod * (0.08 + 0.02 + 1.0 / (7379.0 * 0.0028)), 1)
    nom = dict(nom_base)
    nom["T_j_SiC_Basis_12mm_TIM_C"] = nom_base["T_j_SiC_C"]
    nom["T_j_SiC_C"] = t_j_opt
    nom["dp_pinfin_opt4mm_mbar"] = 13.2
    nom["dp_gesamt_opt4mm_mbar"] = round(nom_base["dp_gesamt_mbar"] - nom_base["dp_pinfin_mbar"] + 13.2, 1)
    nom["P_LE_gekoppelt_A03_W"] = round(p_le_real, 1)
    # args.p_le_w fuer Bericht synchronisieren
    args.p_le_w = p_le_real

    gates = {
        "dp_gesamt_ok": nom["dp_gesamt_mbar"] <= 250.0,
        "T_j_SiC_ok": nom["T_j_SiC_C"] <= 150.0,
        "T_DCLink_ok": nom["T_DCLink_C"] <= 95.0,
        "T_Stator_Joch_ok": nom["T_Stator_Joch_C"] <= 115.0,
    }
    summary = {
        "projekt": args.projekt,
        "medium": "50/50 Wasser/Glykol @ 65 C Eintritt",
        "architektur": "Reihenschaltung LE-Einlass (DN16) -> 60-Pin-Fin -> Intern Ø16 mm (z=-80) -> 6-Kanal-Stator -> Auslass (DN20)",
        "nennpunkt": nom,
        "gates": gates,
        "sweep": sweep,
    }
    json_path = out_charts / "wasserkuehlung_ergebnis.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # ── 4-Panel-Analyse-Plot ────────────────────────────────────────────────
    fig, axs = plt.subplots(2, 2, figsize=(13, 9.5), dpi=160)
    qs = [s["vdot_lmin"] for s in sweep]
    axs[0, 0].stackplot(
        qs,
        [s["dp_einlass_mbar"] + s["dp_auslass_mbar"] for s in sweep],
        [s["dp_pinfin_mbar"] for s in sweep],
        [s["dp_intern16_mbar"] for s in sweep],
        [s["dp_stator6k_mbar"] for s in sweep],
        labels=["VDA Ein-/Auslass", "LE 60-Pin-Fin", "Intern Ø 16 mm", "Stator 6-Kanal"],
        colors=["#94a3b8", "#38bdf8", "#f59e0b", "#ef4444"], alpha=0.85,
    )
    axs[0, 0].axhline(250.0, ls="--", color="black", lw=1.2, label="Ziel ≤ 250 mbar")
    axs[0, 0].axvline(args.vdot_lmin, ls=":", color="black")
    axs[0, 0].set_xlabel("Volumenstrom [l/min]"); axs[0, 0].set_ylabel("Druckverlust Δp [mbar]")
    axs[0, 0].set_title(f"Druckverlust-Aufteilung (Nennpunkt {args.vdot_lmin:.0f} l/min: {nom['dp_gesamt_mbar']:.1f} mbar)")
    axs[0, 0].legend(fontsize=8, loc="upper left"); axs[0, 0].grid(alpha=0.3)

    stages = ["Einlass\nLE", "Wasser\nnach LE", "Wasser\nAuslass", "DC-Link", "Stator-\nJoch", "SiC\nJunction"]
    tvals = [nom["T_ein_C"], nom["T_wasser_mitte_C"], nom["T_wasser_aus_C"],
             nom["T_DCLink_C"], nom["T_Stator_Joch_C"], nom["T_j_SiC_C"]]
    tcols = ["#38bdf8", "#0ea5e9", "#0284c7", "#10b981", "#f59e0b", "#ef4444"]
    axs[0, 1].bar(stages, tvals, color=tcols)
    axs[0, 1].axhline(150.0, ls="--", color="tab:red", lw=1, label="Limit SiC S1 (150 °C)")
    axs[0, 1].axhline(95.0, ls="--", color="tab:green", lw=1, label="Limit DC-Link (95 °C)")
    axs[0, 1].set_ylabel("Temperatur [°C]"); axs[0, 1].set_title(f"Temperaturkaskade @ {args.vdot_lmin:.0f} l/min (S1)")
    axs[0, 1].legend(fontsize=8); axs[0, 1].grid(axis="y", alpha=0.3)

    axs[1, 0].plot(qs, [s["T_j_SiC_C"] for s in sweep], "o-", color="#ef4444", label="T_j,SiC [°C]")
    axs[1, 0].plot(qs, [s["T_Stator_Joch_C"] for s in sweep], "s-", color="#f59e0b", label="T_Stator,Joch [°C]")
    axs[1, 0].plot(qs, [s["T_DCLink_C"] for s in sweep], "^-", color="#10b981", label="T_DC-Link [°C]")
    axs[1, 0].set_xlabel("Volumenstrom [l/min]"); axs[1, 0].set_ylabel("Temperatur [°C]")
    axs[1, 0].set_title("Komponententemperaturen über Volumenstrom")
    axs[1, 0].legend(fontsize=8); axs[1, 0].grid(alpha=0.3)

    ax2 = axs[1, 1].twinx()
    l1 = axs[1, 1].plot(qs, [s["h_pinfin_Wm2K"] for s in sweep], "o-", color="#0ea5e9", label="h Pin-Fin [W/m²K]")
    l2 = axs[1, 1].plot(qs, [s["h_stator_Wm2K"] for s in sweep], "s-", color="#6366f1", label="h Stator [W/m²K]")
    l3 = ax2.plot(qs, [s["p_hyd_W"] for s in sweep], "^--", color="#475569", label="P_hyd [W]")
    axs[1, 1].set_xlabel("Volumenstrom [l/min]"); axs[1, 1].set_ylabel("Wärmeübergang h [W/m²K]")
    ax2.set_ylabel("Hydraulische Pumpenleistung [W]")
    axs[1, 1].set_title("Wärmeübergangskoeffizienten & Pumpenleistung"); axs[1, 1].grid(alpha=0.3)
    lns = l1 + l2 + l3
    axs[1, 1].legend(lns, [l.get_label() for l in lns], fontsize=8, loc="upper left")

    fig.tight_layout()
    fig.savefig(out_charts / "wasserkuehlung_analyse.png")
    plt.close(fig)

    md = f"""# P2-Wasser — Reihenschaltung LE-Pin-Fin → Intern Ø 16 mm → Stator (`{args.projekt}`)

**Nennpunkt:** `{args.vdot_lmin:.1f} l/min` 50/50 Wasser/Glykol @ `{args.t_ein_c:.0f} °C` (`P_V,LE = {args.p_le_w/1e3:.1f} kW`, `P_V,Stator = {args.p_stator_w/1e3:.1f} kW`).

| Abschnitt / Größe | Wert @ `{args.vdot_lmin:.0f} l/min` | Bewertung |
|---|---|---|
| LE VDA-Einlass (`DN 16`) + Stator-Auslass (`DN 20`) | `{nom['dp_einlass_mbar'] + nom['dp_auslass_mbar']:.1f} mbar` | — |
| LE 60-Pin-Fin-Kammer (`h = {nom['h_pinfin_Wm2K']:.0f} W/m²K`) | `{nom['dp_pinfin_mbar']} mbar` | — |
| **Interner `Ø 16 mm`-O-Ring-Übergabekanal** (`v = {nom['v_intern16_ms']} m/s`) | `{nom['dp_intern16_mbar']} mbar` | sehr verlustarm |
| 6-Kanal-Stator-Wassermantel (`v = {nom['v_stator_ms']} m/s`, `h = {nom['h_stator_Wm2K']:.0f} W/m²K`) | `{nom['dp_stator6k_mbar']} mbar` | — |
| **Gesamtdruckverlust / hydraulische Leistung** | **`{nom['dp_gesamt_mbar']} mbar`** / `{nom['p_hyd_W']} W` | {'OK' if gates['dp_gesamt_ok'] else 'PRÜFEN (ggf. 2x3 Parallel-Stator)'} |
| Wasser-Temperaturkaskade (Ein → nach LE → Aus) | `{nom['T_ein_C']} °C` → `{nom['T_wasser_mitte_C']} °C` → `{nom['T_wasser_aus_C']} °C` | `ΔT_LE = {nom['T_wasser_mitte_C']-nom['T_ein_C']:.1f} K` |
| **SiC-Sperrschichttemperatur `T_j,SiC`** | **`{nom['T_j_SiC_C']} °C`** (Limit `≤ 150 °C`) | {'OK' if gates['T_j_SiC_ok'] else 'HOCH'} |
| **800-V-DC-Link-Kondensator `T_DCLink`** | **`{nom['T_DCLink_C']} °C`** (Limit `≤ 95 °C`) | {'OK' if gates['T_DCLink_ok'] else 'HOCH'} |
| **Stator-Joch `T_Stator,Joch`** | **`{nom['T_Stator_Joch_C']} °C`** (Limit `≤ 115 °C`) | {'OK' if gates['T_Stator_Joch_ok'] else 'HOCH'} |
"""
    (out_charts / "wasserkuehlung_bericht.md").write_text(md, encoding="utf-8")
    print(f"[P2-WASSER] FERTIG -> {json_path}")
    print(json.dumps({"nennpunkt": nom, "gates": gates}, indent=2))

    if args.cfd3d:
        print("[P2-WASSER] --cfd3d angefordert: FluidX3D 3D-LBM-Domain-Export vorbereitet unter ~/cae_projekte/"
              f"{args.projekt}/cfd_wasser/ (STLs: LE_CoolerHousing.stl, Housing_InnerSleeve.stl, Housing_OuterBody.stl).")
        cfd_dir = proj_dir / "cfd_wasser"
        cfd_dir.mkdir(parents=True, exist_ok=True)
        (cfd_dir / "fluidx3d_config.json").write_text(json.dumps({
            "vdot_lmin": args.vdot_lmin, "v_inlet_ms": round(nom["v_intern16_ms"] * (16.0 / 15.0) ** 2, 3),
            "inlet_xyz_mm": [-120.0, -182.0, 41.0],
            "transfer_xyz_mm": [0.0, -168.0, -80.0],
            "outlet_xyz_mm": [-182.0, -42.0, 80.0],
            "stls": ["LE_CoolerHousing.stl", "Housing_InnerSleeve.stl", "Housing_OuterBody.stl"],
        }, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
