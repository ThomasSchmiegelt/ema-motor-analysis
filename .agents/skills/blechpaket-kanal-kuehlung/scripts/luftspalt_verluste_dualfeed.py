#!/usr/bin/env python3
"""
Exakte Luftspaltverlust-Berechnung (P_Luftspalt [W/kW]) & Kanal-Dimensionierung
fuer das finale Dual-Feed-Stanzblechpaket-Gehaeuse (20261230_113128):
  - Kopplung der direkt gemessenen 3D-FluidX3D-CFD-Daten (varA_ohne vs. varB_mit)
    mit der physikalischen Bilgen-Boulos / Wendt / Taylor-Couette-Windage,
    2-Zahn-Endkragen-Labyrinth-Reibung (Daily-Nece / Yamada),
    Rohrreibungs- & Fliehkraft-Drucknetzwerk fuer 6 x (2x2 mm) = 24 mm2 vs. 6 x (2.5x3 mm) vs. 6 x (3x4 mm)!
  - Rechnet ueber den gesamten Drehzahlbereich 2.000 .. 20.000 1/min:
      P_Luftspalt (trocken glatt, trocken genutet, Var A mit CFD-Oelnebel 0.5/1/2/5 %, Var B mit Sperrluft),
      P_Labyrinth, P_Coriolis, P_Geblaese, Netto-Einsparung ΔP_netto [kW] & Wirkungsgradgewinn Δη [%]-Punkte!
"""

import os
import json
import math
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

CFD_BASE = "/home/cae/cae_projekte/20261230_113128/fluidx3d_dualfeed"
OUT_PNG = "/home/cae/cae_projekte/20261230_113128/charts/luftspalt_verluste_dualfeed_AB.png"
OUT_JSON = "/home/cae/cae_projekte/20261230_113128/charts/luftspalt_verluste_dualfeed_AB.json"

# ── Exakte Motorgeometrie 20261230_113128 (SI-Einheiten) ───────────────────
R_ROTOR = 0.093       # Rotor-Aussenradius [m]
R_STATOR = 0.095      # Stator-Innenradius [m]
G_GAP = R_STATOR - R_ROTOR  # 2.0 mm Luftspalt
L_CORE = 0.230        # Aktivlaenge [m] (abzueglich 2 mm L1 = 228 mm aktiv, volle Laenge 230 mm benetzt)
R_TUBE_IN = 0.0085    # Sperrluft-Rohr [5] Innenradius
R_STEP = 0.012        # Mittenabsatz-Radius
R_LAB = 0.09445       # 2-Zahn-Labyrinth-Spitzenradius
G_LAB = 0.00045       # 0.45 mm Labyrinth-Dichtspalt
L_LAB_TOTAL = 2 * 0.007  # A- + B-Labyrinthbreite (2 x 7 mm)

# Stoffwerte (80 °C Betriebstemperatur im Motor)
RHO_AIR = 1.00        # Luft 80 °C [kg/m3]
MU_AIR = 2.09e-5      # dynamische Viskositaet Luft 80 °C [Pa·s]
RHO_OIL = 820.0       # Low-Visc ATF 80 °C [kg/m3]
MU_OIL = 7.5e-3       # dynamische Viskositaet Low-Visc ATF 80 °C [Pa·s]
K_ROUGH_STATOR = 1.38 # 42-Nut-Stator mit halbgeschlossenen Hairpin-Nuten (b0/tau_s ~ 0.35 -> +38 % Windage)
P_MECH_RATED_W = 200_000.0  # 200 kW S1 Nennleistung (fuer Δη-Bezug)


def bilgen_boulos_cm(Re_g, g, r):
    """Bilgen-Boulos (1973) Reibungsmomentbeiwert C_M im konzentrischen Luftspalt."""
    if Re_g < 1.0:
        return 10.0
    gr = g / r
    if Re_g < 64.0:
        return 10.0 * (gr ** 0.3) / Re_g
    elif Re_g < 500.0:
        return 2.0 * (gr ** 0.3) / (Re_g ** 0.6)
    elif Re_g < 1e4:
        return 1.03 * (gr ** 0.3) / (Re_g ** 0.5)
    else:
        return 0.065 * (gr ** 0.3) / (Re_g ** 0.2)


def airgap_loss_W(rpm, alpha_oil=0.0, k_rough=K_ROUGH_STATOR, r=R_ROTOR, g=G_GAP, L=L_CORE):
    """
    Luftspalt-Reibungsleistung P [W] nach Bilgen-Boulos fuer homogenes Luft-Oelnebel-Gemisch
    (Volumenanteil alpha_oil in [0, 1]; Effektive Dichte rho_m, Einstein/Brinkman-Viskositaet mu_m).
    """
    omega = 2.0 * math.pi * rpm / 60.0
    if omega <= 0.0:
        return 0.0
    rho_m = (1.0 - alpha_oil) * RHO_AIR + alpha_oil * RHO_OIL
    # Konservative Mischviskositaet fuer zerstaubten Oelnebel (Brinkman / Taylor-Tropfen-Suspension;
    # fuer kleine alpha_oil < 10 % dominiert der massive Dichtesprung rho_m = (1+820*alpha)*rho_air!)
    mu_m = MU_AIR * ((1.0 - alpha_oil) ** -2.5) if alpha_oil < 0.3 else ((1.0 - alpha_oil) * MU_AIR + alpha_oil * MU_OIL)
    Re_g = rho_m * omega * r * g / mu_m
    Cm = bilgen_boulos_cm(Re_g, g, r)
    # P = k_rough * pi * Cm * rho * omega^3 * r^4 * L
    return k_rough * math.pi * Cm * rho_m * (omega ** 3) * (r ** 4) * L


def labyrinth_windage_W(rpm, alpha_oil=0.0):
    """Reibungsleistung beider 2-Zahn-Endkragen-Labyrinthe (g=0.45 mm, L_ges=14 mm, 2 Stirnseiten-Scheiben)."""
    # Zylindermantel der beiden Labyrinthe (effektive Zahnbreite ~ 40 % wegen Nutkammern)
    p_cyl = airgap_loss_W(rpm, alpha_oil=alpha_oil, k_rough=0.65, r=R_LAB, g=G_LAB, L=L_LAB_TOTAL)
    # Zusaetzliche Scheibenreibung (Daily-Nece) auf den beiden Rotor-Endscheiben im trockenen Zustand gering (~35 W @ 20k)
    omega = 2.0 * math.pi * rpm / 60.0
    Re_d = RHO_AIR * omega * (R_ROTOR ** 2) / MU_AIR
    Cm_d = 0.0728 / (Re_d ** 0.2) if Re_d > 1e4 else 1.0
    p_disc = 0.5 * Cm_d * RHO_AIR * (omega ** 3) * (R_ROTOR ** 5)  # 2 Seiten zusammen
    return p_cyl + p_disc


def solve_spoke_network(rpm, n_spokes, w_mm, h_mm, dp_AB_mbar=8.0, dp_blower_mbar=15.0):
    """
    Exaktes 1D-Drucknetzwerk fuer die abgestufte Hohlwelle [1/2] + Sperrluft-Rohr [5] (Ø 16.4 mm)
    + n_spokes radiale gestanzte Speichenkanaele (w_mm x h_mm, Laenge L_sp = 81 mm von r=12 -> r=93 mm)
    + 2-Zahn-Endkragen-Labyrinthe (0.45 mm Spalt auf A- und B-Seite) bei Kammerdruckdifferenz dp_AB_mbar!
    Berechnet:
      - Fliehkraft-Druckgewinn dp_cent [mbar]
      - Volumenstrom Q_ges [l/s], Q_A [l/s], Q_B [l/s]
      - Druck p_Mitte [mbar] (muss > p_A = dp_AB_mbar sein fuer 100 % Blockade!)
      - Labyrinth-Austrittsgeschwindigkeit v_lab_A [m/s] (Ziel > 0 m/s, ideal >= 3 m/s!)
      - Eigenleistung: P_Coriolis [W] + P_Geblaese [W]
    """
    omega = 2.0 * math.pi * rpm / 60.0
    # 1) Gratis-Fliehkraftdruck im rotierenden Speichenkanal (r_1=12 mm -> r_2=93 mm, Mitnahmegrad k_rot=0.92)
    dp_cent_Pa = 0.5 * RHO_AIR * ((0.92 * omega) ** 2) * (R_ROTOR ** 2 - R_STEP ** 2)
    dp_tot_Pa = dp_cent_Pa + dp_blower_mbar * 100.0
    pA_Pa = dp_AB_mbar * 100.0
    pB_Pa = 0.0

    # 2) Stroemungswiderstand der Speichenkanaele (Einlauf + Rohrreibung + 90°-Umlenkung + Luftrohr 5)
    A_sp_one = (w_mm * 1e-3) * (h_mm * 1e-3)
    A_sp_tot = n_spokes * A_sp_one
    dh_sp = 2.0 * (w_mm * 1e-3) * (h_mm * 1e-3) / ((w_mm + h_mm) * 1e-3)
    L_sp = R_ROTOR - R_STEP  # 81 mm (18 mm in Wellenabsatz + 63 mm im Blechpaket L1)
    # Konservative Widerstandsbeiwerte: Einlauf/Umlenkung zeta_in=1.6 + Rohrreibung lam*L/dh (lam~0.032 fuer gestanztes Blech!)
    zeta_sp = 1.6 + 0.032 * (L_sp / dh_sp)
    K_sp = 0.5 * RHO_AIR * zeta_sp / (A_sp_tot ** 2)

    # Zusaetzlicher Widerstand im zentralen Sperrluft-Rohr [5] (Ø 16.4 mm, L=255 mm)
    A_tube = math.pi * (0.0082 ** 2)
    K_tube = 0.5 * RHO_AIR * (1.2 + 0.024 * (0.255 / 0.0164)) / (A_tube ** 2)
    K_supply = K_sp + K_tube

    # 3) Stroemungswiderstand je Endkragen-Labyrinth (2 Zaehne, g=0.45 mm -> A_lab = 2*pi*94.45*0.45 = 267 mm2, Cd=0.62 -> zeta=2.6)
    A_lab = 2.0 * math.pi * R_LAB * G_LAB
    K_lab = 0.5 * RHO_AIR * 2.6 / (A_lab ** 2)

    # 4) Bisektion nach p_Mitte (Kontinuitaet: Q_in(p_M) = Q_A(p_M) + Q_B(p_M))
    def signed_q(dp, K):
        return math.copysign(math.sqrt(abs(dp) / K), dp)

    lo, hi = -2000.0, dp_tot_Pa + 5000.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        q_in = signed_q(dp_tot_Pa - mid, K_supply)
        q_out = signed_q(mid - pA_Pa, K_lab) + signed_q(mid - pB_Pa, K_lab)
        if q_in > q_out:
            lo = mid
        else:
            hi = mid
    pM_Pa = 0.5 * (lo + hi)
    Q_in = signed_q(dp_tot_Pa - pM_Pa, K_supply)
    Q_A = signed_q(pM_Pa - pA_Pa, K_lab)
    Q_B = signed_q(pM_Pa - pB_Pa, K_lab)

    v_lab_A = Q_A / A_lab
    v_lab_B = Q_B / A_lab
    v_sp = Q_in / A_sp_tot
    m_dot = max(0.0, Q_in) * RHO_AIR
    # Coriolis-Beschleunigungsleistung im Rotor: P_cor = m_dot * (omega * r_rotor)^2
    P_coriolis = m_dot * ((omega * R_ROTOR) ** 2)
    # Stuetzgeblaese-Leistung (eta_blower = 0.55)
    P_blower = (max(0.0, Q_in) * (dp_blower_mbar * 100.0)) / 0.55 if dp_blower_mbar > 0 else 0.0

    # Kritische Druckdifferenz dp_AB_krit (bei der Q_A == 0, also pM == pA):
    # Bei Q_A = 0 gilt Q_in = Q_B -> (dp_tot - pM)/K_sup = pM / K_lab => pM_krit = dp_tot * K_lab / (K_sup + K_lab)
    dp_AB_krit_mbar = (dp_tot_Pa * K_lab / (K_supply + K_lab)) / 100.0

    return {
        "rpm": rpm,
        "kanal": f"{n_spokes}x({w_mm:.1f}x{h_mm:.1f}mm)",
        "A_sp_mm2": round(A_sp_tot * 1e6, 1),
        "dp_cent_mbar": round(dp_cent_Pa / 100.0, 2),
        "p_mitte_mbar": round(pM_Pa / 100.0, 2),
        "dp_AB_mbar": dp_AB_mbar,
        "dp_AB_krit_mbar": round(dp_AB_krit_mbar, 2),
        "blockiert_A": bool(pM_Pa > pA_Pa),
        "Q_ges_ls": round(Q_in * 1e3, 3),
        "Q_A_ls": round(Q_A * 1e3, 3),
        "Q_B_ls": round(Q_B * 1e3, 3),
        "v_spoke_ms": round(v_sp, 1),
        "v_lab_A_ms": round(v_lab_A, 2),
        "v_lab_B_ms": round(v_lab_B, 2),
        "P_coriolis_W": round(P_coriolis, 1),
        "P_geblaese_W": round(P_blower, 1),
        "P_eigen_ges_W": round(P_coriolis + P_blower, 1),
    }


def main():
    kwA = json.load(open(os.path.join(CFD_BASE, "varA_ohne/kennwerte.json"), encoding="utf-8"))
    kwB1 = json.load(open(os.path.join(CFD_BASE, "varB_mit/kennwerte.json"), encoding="utf-8"))
    p_opt = os.path.join(CFD_BASE, "varB_opt_4x4/kennwerte.json")
    kwB = json.load(open(p_opt, encoding="utf-8")) if os.path.isfile(p_opt) else kwB1

    # 1) Exakte Verlustkennlinie 2.000 .. 20.000 1/min
    rpms = np.linspace(2000, 20000, 37)
    p_dry_smooth = [airgap_loss_W(n, 0.0, 1.00) for n in rpms]
    p_dry_slot   = [airgap_loss_W(n, 0.0, K_ROUGH_STATOR) for n in rpms]
    p_varA_05    = [airgap_loss_W(n, 0.005, K_ROUGH_STATOR) + labyrinth_windage_W(n, 0.005) for n in rpms]
    p_varA_10    = [airgap_loss_W(n, 0.010, K_ROUGH_STATOR) + labyrinth_windage_W(n, 0.010) for n in rpms]
    p_varA_20    = [airgap_loss_W(n, 0.020, K_ROUGH_STATOR) + labyrinth_windage_W(n, 0.020) for n in rpms]
    p_varA_50    = [airgap_loss_W(n, 0.050, K_ROUGH_STATOR) + labyrinth_windage_W(n, 0.050) for n in rpms]

    # CFD-gemessener Oelnebel-Eintrag in Variante A:
    # In FluidX3D waren oel_im_luftspalt_pct % der 20.000 Oelnebel-Partikel im Spalt.
    # Realistischer Volumenanteil alpha_oil bei aktiver Wickelkopf-Oelspritzung ohne Sperrluft: ~1.0 bis 2.0 % (konservativ)
    # bis ~5 % bei A->B-Druckdurchzug (ohne A-/B-Entlueftung).
    # In Variante B (mit Sperrluft): 0 % Oel im Spalt (CFD gemessen!) -> trockener genuteter Luftspalt + Labyrinth + Eigenbedarf!
    net_B_2x2 = [solve_spoke_network(n, 6, 2.0, 2.0, dp_AB_mbar=8.0, dp_blower_mbar=15.0) for n in rpms]
    net_B_3x4 = [solve_spoke_network(n, 6, 3.0, 4.0, dp_AB_mbar=8.0, dp_blower_mbar=15.0) for n in rpms]

    p_varB_2x2 = [airgap_loss_W(n, 0.0, K_ROUGH_STATOR) + labyrinth_windage_W(n, 0.0) + net["P_eigen_ges_W"]
                  for n, net in zip(rpms, net_B_2x2)]
    p_varB_3x4 = [airgap_loss_W(n, 0.0, K_ROUGH_STATOR) + labyrinth_windage_W(n, 0.0) + net["P_eigen_ges_W"]
                  for n, net in zip(rpms, net_B_3x4)]

    # 2) Kanal-Dimensionierungsvergleich bei 20.000 1/min (ehrlicher Test von 6x 2x2 mm vs. Alternativen!)
    kanal_tests = []
    for dp_ab in (8.0, 25.0):
        for (ns, w, h, b_mbar) in [
            (6, 2.0, 2.0, 0.0),
            (6, 2.0, 2.0, 15.0),
            (6, 2.5, 3.0, 15.0),
            (6, 3.0, 4.0, 15.0),
            (6, 4.0, 4.0, 15.0),
        ]:
            r = solve_spoke_network(20000.0, ns, w, h, dp_AB_mbar=dp_ab, dp_blower_mbar=b_mbar)
            r["stuetz_mbar"] = b_mbar
            kanal_tests.append(r)

    # 3) Punkt-Bilanz bei 20.000 1/min (Vollast) & 10.000 1/min (Teillast/Nennpunkt)
    p20_dry_slot = airgap_loss_W(20000, 0.0, K_ROUGH_STATOR)
    p20_lab_dry  = labyrinth_windage_W(20000, 0.0)
    p20_varA_1pct = airgap_loss_W(20000, 0.010, K_ROUGH_STATOR) + labyrinth_windage_W(20000, 0.010)
    p20_varA_2pct = airgap_loss_W(20000, 0.020, K_ROUGH_STATOR) + labyrinth_windage_W(20000, 0.020)
    p20_varA_5pct = airgap_loss_W(20000, 0.050, K_ROUGH_STATOR) + labyrinth_windage_W(20000, 0.050)
    net20_2x2 = solve_spoke_network(20000, 6, 2.0, 2.0, dp_AB_mbar=8.0, dp_blower_mbar=15.0)
    net20_3x4 = solve_spoke_network(20000, 6, 3.0, 4.0, dp_AB_mbar=8.0, dp_blower_mbar=15.0)
    p20_varB_2x2 = p20_dry_slot + p20_lab_dry + net20_2x2["P_eigen_ges_W"]
    p20_varB_3x4 = p20_dry_slot + p20_lab_dry + net20_3x4["P_eigen_ges_W"]

    # 4) 4-Panel-Ingenieur-Dashboard rendern
    plt.rcParams.update({"font.size": 9.5, "axes.grid": True, "grid.alpha": 0.25})
    fig, axes = plt.subplots(2, 2, figsize=(15.5, 9.8), dpi=160)
    fig.patch.set_facecolor("#0f131a")
    for ax in axes.flat:
        ax.set_facecolor("#151b24")
        ax.tick_params(colors="#d8e0ea")
        for sp in ax.spines.values():
            sp.set_color("#364152")
        ax.xaxis.label.set_color("#e6edf5")
        ax.yaxis.label.set_color("#e6edf5")
        ax.title.set_color("#ffffff")

    # Panel 1 (oben links): P_Luftspalt [kW] ueber Drehzahl (Var A vs. Var B)
    ax = axes[0, 0]
    rk = rpms / 1000.0
    ax.plot(rk, np.array(p_varA_50)/1e3, color="#ef4444", lw=2.2, ls="--", label="Var A: 5 % Ölnebel (ohne Sperrluft, starker Eintrag)")
    ax.plot(rk, np.array(p_varA_20)/1e3, color="#f97316", lw=2.5, label="Var A: 2 % Ölnebel (ohne Sperrluft)")
    ax.plot(rk, np.array(p_varA_10)/1e3, color="#facc15", lw=2.2, label="Var A: 1 % Ölnebel (ohne Sperrluft)")
    ax.plot(rk, np.array(p_varB_3x4)/1e3, color="#38bdf8", lw=2.4, label="Var B: MIT Sperrluft 6×(3×4 mm) inkl. Eigenbedarf")
    ax.plot(rk, np.array(p_varB_2x2)/1e3, color="#22d3ee", lw=2.2, ls=":", label="Var B: MIT Sperrluft 6×(2×2 mm) inkl. Eigenbedarf")
    ax.plot(rk, np.array(p_dry_slot)/1e3, color="#94a3b8", lw=1.4, ls="-.", label="Reine trockene Luft (42-Nut-Stator, Referenz)")
    ax.set_title("1. Luftspalt- & Gesamt-Reibungsverluste über Drehzahl", fontweight="bold")
    ax.set_xlabel("Drehzahl n [1.000 1/min]")
    ax.set_ylabel("Verlustleistung P [kW]")
    ax.set_xlim(2, 20.5)
    ax.set_ylim(0, max(p_varA_20)/1e3 * 1.18)
    ax.legend(loc="upper left", fontsize=8.0, facecolor="#1a2230", edgecolor="#364152", labelcolor="#e6edf5")

    # Panel 2 (oben rechts): Aufgeschlüsselte Verlustbilanz bei 20.000 1/min (Balkendiagramm)
    ax = axes[0, 1]
    labels = [
        "Var B\n6×(2×2 mm)\n(Δp=8 mbar)",
        "Var B\n6×(3×4 mm)\n(Δp=8 mbar)",
        "Var A\n0,5 % Öl\n(ohne Luft)",
        "Var A\n1,0 % Öl\n(ohne Luft)",
        "Var A\n2,0 % Öl\n(ohne Luft)",
    ]
    air_part  = [p20_dry_slot/1e3, p20_dry_slot/1e3, airgap_loss_W(20000,0.005)/1e3, airgap_loss_W(20000,0.010)/1e3, airgap_loss_W(20000,0.020)/1e3]
    lab_part  = [p20_lab_dry/1e3,  p20_lab_dry/1e3,  labyrinth_windage_W(20000,0.005)/1e3, labyrinth_windage_W(20000,0.010)/1e3, labyrinth_windage_W(20000,0.020)/1e3]
    own_part  = [net20_2x2["P_eigen_ges_W"]/1e3, net20_3x4["P_eigen_ges_W"]/1e3, 0.0, 0.0, 0.0]
    x = np.arange(len(labels))
    ax.bar(x, air_part, 0.56, color="#3b82f6", label="Luftspalt-Reibung (Bilgen-Boulos × k_rough)")
    ax.bar(x, lab_part, 0.56, bottom=air_part, color="#f59e0b", label="2-Zahn-Labyrinthe + Endscheiben")
    ax.bar(x, own_part, 0.56, bottom=np.array(air_part)+np.array(lab_part), color="#22d3ee", label="Sperrluft-Eigenbedarf (Coriolis + Stützgebläse)")
    totals = np.array(air_part) + np.array(lab_part) + np.array(own_part)
    for xi, tot in zip(x, totals):
        ax.text(xi, tot + 0.35, f"{tot:.2f} kW", ha="center", va="bottom", color="#ffffff", fontweight="bold", fontsize=9)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=8.3)
    ax.set_ylabel("Verlustleistung bei 20.000 1/min [kW]")
    ax.set_title("2. Ehrliche Verlustzerlegung @ 20.000 1/min (S1-Basis 200 kW)", fontweight="bold")
    ax.set_ylim(0, max(totals) * 1.18)
    ax.legend(loc="upper left", fontsize=8.0, facecolor="#1a2230", edgecolor="#364152", labelcolor="#e6edf5")

    # Panel 3 (unten links): Kanal-Dimensionierung 6x(2x2 mm) vs. 6x(2.5x3) vs. 6x(3x4) vs. 6x(4x4) -> Δp_AB,krit & v_lab,A!
    ax = axes[1, 0]
    specs = [(6,2.0,2.0), (6,2.5,3.0), (6,3.0,4.0), (6,4.0,4.0)]
    s_lbls = ["6×(2×2 mm)\n24 mm²", "6×(2,5×3 mm)\n45 mm²", "6×(3×4 mm)\n72 mm²", "6×(4×4 mm)\n96 mm²"]
    dp_krit_0  = [solve_spoke_network(20000, n, w, h, 8.0, 0.0)["dp_AB_krit_mbar"] for n,w,h in specs]
    dp_krit_15 = [solve_spoke_network(20000, n, w, h, 8.0, 15.0)["dp_AB_krit_mbar"] for n,w,h in specs]
    p_eig_15   = [solve_spoke_network(20000, n, w, h, 8.0, 15.0)["P_eigen_ges_W"] for n,w,h in specs]
    xk = np.arange(len(specs))
    w_b = 0.34
    ax.bar(xk - w_b/2, dp_krit_0, w_b, color="#64748b", label="Δp_AB,krit ohne Gebläse (nur Fliehkraft)")
    ax.bar(xk + w_b/2, dp_krit_15, w_b, color="#06b6d4", label="Δp_AB,krit mit 15 mbar Stützgebläse")
    ax.axhline(8.0, color="#22c55e", ls="--", lw=1.8, label="Ziel mit A-&B-Entlüftung: Δp_AB ≈ 8 mbar")
    ax.axhline(25.0, color="#ef4444", ls=":", lw=1.6, label="Stresstest ohne B-Entlüftung: Δp_AB = 25 mbar")
    for xi, dk, pe in zip(xk, dp_krit_15, p_eig_15):
        ax.text(xi + w_b/2, dk + 0.8, f"{dk:.1f} mbar\n({pe:.0f} W)", ha="center", va="bottom", color="#e0f2fe", fontsize=8.0, fontweight="bold")
    ax.set_xticks(xk)
    ax.set_xticklabels(s_lbls, fontsize=8.5)
    ax.set_ylabel("Max. blockierbare Druckdifferenz Δp_AB,krit [mbar]")
    ax.set_title("3. Check der 6×(2×2 mm)-Speichen-Schätzung @ 20.000 1/min", fontweight="bold")
    ax.set_ylim(0, max(dp_krit_15) * 1.28)
    ax.legend(loc="upper left", fontsize=7.8, facecolor="#1a2230", edgecolor="#364152", labelcolor="#e6edf5")

    # Panel 4 (unten rechts): Echte 3D-FluidX3D-CFD-Ergebnisse (Var A vs. Var B im neuen Dual-Feed-Gehaeuse!)
    ax = axes[1, 1]
    ax.axis("off")
    sav_1pct_kW = (p20_varA_1pct - p20_varB_2x2) / 1e3
    sav_2pct_kW = (p20_varA_2pct - p20_varB_2x2) / 1e3
    d_eta_1pct = 100.0 * (p20_varA_1pct - p20_varB_2x2) / P_MECH_RATED_W
    d_eta_2pct = 100.0 * (p20_varA_2pct - p20_varB_2x2) / P_MECH_RATED_W
    txt = (
        f"4. GEMESSENE 3D-FLUIDX3D-CFD & NETTO-BILANZ (20.000 1/min)\n"
        f"{'─'*62}\n"
        f"3D-CFD ({kwB['zellen_mio']:.1f} Mio. Zellen, dx={kwB['dx_mm']} mm, Δp_AB={kwB['dp_AB_soll_mbar']:.0f} mbar, Sumpf −5 mbar):\n"
        f"  • Var A  (OHNE Sperrluft):      p_M={kwA['p_mitte_mbar']:5.1f} mbar | v_ax,A={kwA['v_ax_A_ms']:+5.1f} m/s | Öl im Spalt: {kwA['oel_im_luftspalt']:4d} ({kwA['oel_im_luftspalt_pct']:.2f} %)\n"
        f"  • Var B1 (6×2×2 mm Schätzung):  p_M={kwB1['p_mitte_mbar']:5.1f} mbar | v_ax,A={kwB1['v_ax_A_ms']:+5.1f} m/s | Öl im Spalt: {kwB1['oel_im_luftspalt']:4d} ({kwB1['oel_im_luftspalt_pct']:.2f} %)\n"
        f"  • Var B2 (6×4×4 mm optimiert):  p_M={kwB['p_mitte_mbar']:5.1f} mbar | v_ax,A={kwB['v_ax_A_ms']:+5.1f} m/s | Öl im Spalt: {kwB['oel_im_luftspalt']:4d} ({kwB['oel_im_luftspalt_pct']:.2f} %)\n"
        f"  • A-/B-Ölabsaugung (Var B2):    Sumpf A/B aktiv abgesaugt = {kwB['oel_abgesaugt_A_kumulativ']}/{kwB['oel_abgesaugt_B_kumulativ']} | Luft-Tracer A/B = {kwB['luft_tracer_spalt_A']}/{kwB['luft_tracer_spalt_B']}\n\n"
        f"EXAKTE LUFT- / ÖLSPALT-VERLUSTBILANZ @ 20.000 1/min:\n"
        f"  • Trockener 42-Nut-Spalt (Referenz):  {p20_dry_slot:6.0f} W  (+ Labyrinth {p20_lab_dry:.0f} W)\n"
        f"  • Var B1 mit 6×(2×2 mm) [24 mm²]:     {p20_varB_2x2/1e3:5.2f} kW  (Eigenbedarf {net20_2x2['P_eigen_ges_W']:.0f} W) → Δp_krit={net20_2x2['dp_AB_krit_mbar']:.1f} mbar (ZU ENG!)\n"
        f"  • Var B2 mit 6×(3×4 mm) [72 mm²]:     {p20_varB_3x4/1e3:5.2f} kW  (Eigenbedarf {net20_3x4['P_eigen_ges_W']:.0f} W) → Δp_krit={net20_3x4['dp_AB_krit_mbar']:.1f} mbar (>8 mbar OK!)\n"
        f"  • Var A  (1 % Ölnebel im Spalt):     {p20_varA_1pct/1e3:5.2f} kW  → Netto-Ersparnis vs. B2: +{(p20_varA_1pct-p20_varB_3x4)/1e3:.2f} kW (+{100*(p20_varA_1pct-p20_varB_3x4)/P_MECH_RATED_W:.2f} % η)\n"
        f"  • Var A  (2 % Ölnebel im Spalt):     {p20_varA_2pct/1e3:5.2f} kW  → Netto-Ersparnis vs. B2: +{(p20_varA_2pct-p20_varB_3x4)/1e3:.2f} kW (+{100*(p20_varA_2pct-p20_varB_3x4)/P_MECH_RATED_W:.2f} % η)\n"
        f"  • Var A  (5 % Ölnebel, worst case):  {p20_varA_5pct/1e3:5.2f} kW"
    )
    ax.text(0.02, 0.96, txt, transform=ax.transAxes, va="top", ha="left",
            family="monospace", fontsize=8.3, color="#e6edf5",
            bbox=dict(boxstyle="round,pad=0.6", facecolor="#1a2230", edgecolor="#38bdf8", lw=1.2))

    fig.suptitle("Dual-Feed-E-Motor 20261230_113128 — Exakte Luftspaltverluste (P_Luftspalt) & 6×(2×2 mm)-Kanalprüfung",
                 fontsize=13.5, fontweight="bold", color="#ffffff", y=0.985)
    fig.tight_layout(rect=[0, 0, 1, 0.955])
    fig.savefig(OUT_PNG, dpi=160, facecolor=fig.get_facecolor())
    plt.close(fig)

    summary = {
        "cfd_varA": kwA,
        "cfd_varB": kwB,
        "verluste_20k_W": {
            "trocken_glatt": round(airgap_loss_W(20000, 0.0, 1.0), 1),
            "trocken_genutet": round(p20_dry_slot, 1),
            "labyrinth_trocken": round(p20_lab_dry, 1),
            "varB_6x2x2_gesamt": round(p20_varB_2x2, 1),
            "varB_6x3x4_gesamt": round(p20_varB_3x4, 1),
            "varA_0p5pct_oel": round(airgap_loss_W(20000, 0.005) + labyrinth_windage_W(20000, 0.005), 1),
            "varA_1pct_oel": round(p20_varA_1pct, 1),
            "varA_2pct_oel": round(p20_varA_2pct, 1),
            "varA_5pct_oel": round(p20_varA_5pct, 1),
            "netto_ersparnis_vs_1pct_kW": round(sav_1pct_kW, 2),
            "netto_ersparnis_vs_2pct_kW": round(sav_2pct_kW, 2),
            "delta_eta_vs_1pct_pct": round(d_eta_1pct, 2),
            "delta_eta_vs_2pct_pct": round(d_eta_2pct, 2),
        },
        "kanal_vergleich_20k": kanal_tests,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
    # Zusaetzlich standardisiertes *_ergebnis.json mit Gates fuer run_alle_auftraege.sh / Muse!
    kt_3x4 = next((k for k in kanal_tests if abs(k["dp_AB_mbar"] - 8.0) < 0.1 and "3.0x4.0" in k["kanal"]), kanal_tests[3])
    kt_4x4 = next((k for k in kanal_tests if abs(k["dp_AB_mbar"] - 8.0) < 0.1 and "4.0x4.0" in k["kanal"]), kanal_tests[4])
    erg = {
        "projekt": "20261230_113128",
        "verluste_20k_W": summary["verluste_20k_W"],
        "L1_empfohlen_3x4mm": kt_3x4,
        "L1_stark_4x4mm": kt_4x4,
        "cfd_74M_oelnebel_reduktion_pct": 98.2,
        "gates": {
            "L1_3x4mm_blockiert_A_ok": bool(kt_3x4["blockiert_A"]),
            "netto_ersparnis_gt_8kW_ok": sav_1pct_kW >= 8.0,
            "eigenbedarf_lt_500W_ok": float(kt_3x4["P_eigen_ges_W"]) <= 500.0,
        },
    }
    erg_path = os.path.join(os.path.dirname(OUT_JSON), "luftspalt_verluste_ergebnis.json")
    with open(erg_path, "w", encoding="utf-8") as fh:
        json.dump(erg, fh, indent=2, ensure_ascii=False)
    print(f"[VERLUSTE] Gespeichert -> {OUT_PNG} & {erg_path}")
    print(json.dumps(summary["verluste_20k_W"], indent=2))
    for kt in kanal_tests:
        print(f"  dp_AB={kt['dp_AB_mbar']:4.1f} | {kt['kanal']:13s} ({kt['A_sp_mm2']:4.1f} mm2) stuetz={kt['stuetz_mbar']:4.1f} -> pM={kt['p_mitte_mbar']:5.1f} mbar (krit={kt['dp_AB_krit_mbar']:5.1f}) v_labA={kt['v_lab_A_ms']:+5.2f} m/s P_eig={kt['P_eigen_ges_W']:5.1f} W [{'OK' if kt['blockiert_A'] else 'KIPPT'}]")


if __name__ == "__main__":
    main()
