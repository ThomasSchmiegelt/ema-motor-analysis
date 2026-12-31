#!/usr/bin/env python3
"""Vertieft Luftspaltverluste (Aerodynamik/Hydrodynamik & Elektromagnetik) in ema_recherche:
- Analytische Korrelationen: Wendt / Bilgen-Boulos / Saari (Reibungsmoment C_M), Taylor-Zahl Ta,
  Nut-Rauheitsfaktor k_rough, axiale Durchströmung, Zweiphasen-Öl-Planschverluste
- Elektromagnetische Luftspalt-Oberwellenverluste: Nutschlitz-Permeanz (Carter k_C), PWM-Wirbelströme
  in Rotoroberfläche, Bandage & NdFeB-Magneten
- Konkrete transparente Nachrechnung am eigenen 200-kW-/20.000-rpm-Motor (20261230_113128:
  r_r = 93 mm, L = 230 mm, delta = 2,0 mm, v_u = 194,8 m/s) für trockene Luft vs. Ölnebel vs. Öl-Überflutung!
"""
import json
import math
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")


def calc_windage_bilgen_boulos(r_r: float, L: float, delta: float, n_rpm: float,
                               rho: float, nu: float, k_rough: float = 1.0) -> tuple[float, float, float, float]:
    """Berechnet Luftspalt-Reibungsverlust P_w [W] nach Bilgen & Boulos (1973) / Saari (1998):
    C_M = 0.515 * (delta/r_r)^0.3 / Re_d^0.5      (500 < Re_d < 10^4)
    C_M = 0.0325 * (delta/r_r)^0.3 / Re_d^0.2     (Re_d >= 10^4)
    P_w = k_rough * pi * C_M * rho * omega^3 * r_r^4 * L
    """
    omega = 2.0 * math.pi * n_rpm / 60.0
    v_u = omega * r_r
    re_d = v_u * delta / nu
    ta = (omega ** 2) * r_r * (delta ** 3) / (nu ** 2)
    ratio = delta / r_r
    if re_d < 500.0:
        cm = 2.0 / max(re_d, 1e-6)
    elif re_d < 1e4:
        cm = 0.515 * (ratio ** 0.3) / (re_d ** 0.5)
    else:
        cm = 0.0325 * (ratio ** 0.3) / (re_d ** 0.2)
    p_w = k_rough * math.pi * cm * rho * (omega ** 3) * (r_r ** 4) * L
    return p_w, re_d, ta, cm


def main():
    # Transparente Nachrechnung für unsere eigene Referenz-Maschine 20261230_113128:
    # rotorOD = 186 mm (r_r = 0.093 m), L = 230 mm (0.230 m), delta = 2.0 mm (0.002 m), n = 20.000 1/min
    r_r, L, delta, n_rpm = 0.093, 0.230, 0.002, 20000.0
    v_u = 2.0 * math.pi * n_rpm / 60.0 * r_r

    # 1) Trockene Luft @ 80 °C (rho = 1.00 kg/m³, nu = 2.1e-5 m²/s) — glatt vs. genutet (k_rough = 1.5)
    p_air_glatt, re_air, ta_air, cm_air = calc_windage_bilgen_boulos(r_r, L, delta, n_rpm, 1.00, 2.1e-5, 1.0)
    p_air_nut, _, _, _ = calc_windage_bilgen_boulos(r_r, L, delta, n_rpm, 1.00, 2.1e-5, 1.5)

    # 2) Feiner Ölnebel (5 Vol.-% Öl homogenisiert: rho_eff ≈ 43 kg/m³, nu_eff ≈ 1.8e-5 m²/s, Orientierungsmodell!)
    p_mist, re_mist, _, _ = calc_windage_bilgen_boulos(r_r, L, delta, n_rpm, 43.0, 1.8e-5, 1.3)

    # 3) Vollständig ölgefluteter Luftspalt @ 80 °C (Low-Visc ATF: rho = 820 kg/m³, nu = 7.0e-6 m²/s)
    p_oil, re_oil, ta_oil, cm_oil = calc_windage_bilgen_boulos(r_r, L, delta, n_rpm, 820.0, 7.0e-6, 1.5)

    con = sqlite3.connect(WG_DB)

    begriffe = [
        ("BEG:WindageVerlust", "Aerodynamische Windage- & Reibungsverluste", [
            "windage", "windage loss", "friction loss", "bilgen-boulos", "wendt", "saari", "drag torque", "reibungsverlust",
        ]),
        ("BEG:NutRauheitSpalt", "Stator-Nutschlitz-Rauheit & Magnet-Nutkeil", [
            "slot roughness", "magnetic wedge", "nutkeil", "slot opening", "rough wall", "sandpaper roughness", "corrugated",
        ]),
        ("BEG:LuftspaltOberwellen", "Elektromagnetische Luftspalt-Oberwellenverluste", [
            "space harmonic", "slot harmonic", "rotor eddy current", "surface loss", "sleeve eddy", "carter factor", "oberwellenverlust",
        ]),
    ]
    for bid, lbl, syn in begriffe:
        con.execute(
            "INSERT OR REPLACE INTO knoten (id, typ, label, ref_id, titel, jahr, meta) VALUES (?,?,?,?,?,?,?)",
            (bid, "begriff", lbl[:38], bid, lbl, None, json.dumps({"syn": syn, "sp": "S11"}, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (bid, "SCH:S11", "gehoert_zu", 1.0))
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (bid, "PROB:PF03", "problemfeld", 1.2))

    aussagen = [
        ("S11", "[Luftspaltverluste] Zweiteilung: Aerodynamik/Öl-Planschen vs. EM-Oberwellen", "konzept",
         "P_gap = P_windage + P_churn + P_eddy", "W",
         "Luftspaltverluste bestehen aus zwei gekoppelten Mechanismen: (1) Strömungsreibung (Gas-Windage & Zweiphasen-Öl-Planschen, skaliert ~n^2,8..3) und (2) elektromagnetische Luftspalt-Oberwellenverluste durch Stator-Nutschlitze & PWM-Schaltrippel (Wirbelströme in Rotoroberfläche, Bandage & NdFeB). Halbgeschlossene Nuten / magnetische Nutkeile reduzieren BEIDE Anteile gleichzeitig!",
         "ema_recherche/S11 (Luftspalt-Analyse)"),
        ("S11", "[Luftspalt-Formel] Bilgen-Boulos / Wendt Reibungsleistung & Taylor-Zahl", "formel",
         "P_w = k_r · π · C_M · ρ · ω³ · r_r⁴ · L", "W",
         "Bilgen-Boulos (1973) / Saari (1998): Re_δ = v_u·δ/ν, Ta = ω²·r_r·δ³/ν². Kritische Taylor-Zahl Ta_c ≈ 1.700 (Übergang Couette -> Taylor-Wirbel). Für Re_δ >= 10^4 gilt C_M ≈ 0,0325·(δ/r_r)^0,3 / Re_δ^0,2; offene Statornuten & Bandagen erhöhen C_M über den Rauheitsfaktor k_rough ≈ 1,3–2,0 [Literatur-Orientierung]. Beachte die 4. Potenz des Rotorradius (r_r^4)!",
         "ema_recherche/S11 × S18 (Bilgen-Boulos / Saari)"),
        ("S11", "[Rechnung 20261230_113128] Luftspalt-Reibung bei 20.000 1/min: Luft vs. Ölnebel vs. Öl-Flutung", "rechnung",
         f"Luft {p_air_nut:.0f} W vs. Öl {p_oil/1000:.1f} kW!", "W / kW",
         f"Nachrechnung am eigenen 200-kW-Motor (r_r=93 mm, L=230 mm, δ=2,0 mm, n=20.000 1/min -> v_u={v_u:.1f} m/s) nach Bilgen-Boulos: "
         f"(1) Trockene Luft 80 °C (Re={re_air:.0f}, Ta={ta_air:.1e}): glatt {p_air_glatt:.0f} W, genutet (k_r=1,5) {p_air_nut:.0f} W; "
         f"(2) 5-%-Ölnebel (homog. Orientierung, rho=43 kg/m³): ~{p_mist/1000:.2f} kW; "
         f"(3) Voll ölgefluteter Luftspalt (ATF 80 °C, rho=820 kg/m³, nu=7 cSt, Re={re_oil:.0f}): ~{p_oil/1000:.1f} kW!! "
         f"Fazit: Öl darf bei 20.000 1/min NIEMALS im Luftspalt stehen -> Trockensumpf, Schleuderkragen oder GFK/PEEK-Spaltrohr zwingend!",
         "ema_recherche/S11 × 20261230_113128 (Bilgen-Boulos-Rechnung)"),
        ("S11", "[Luftspalt-Hebel] 4 konstruktive Gegenmaßnahmen gegen Luftspaltverluste", "hebel",
         "Trockensumpf · Spaltrohr · Nutkeil · r_r klein", "",
         "1) Schlanker Rotor (kleineres r_r, größeres L): P_w ~ r_r^4·L -> 10 % kleinerer Rotorradius senkt Windage um ~34 %! "
         "2) Ölsperre am Luftspalt: Schleuderkragen an Rotor-Endscheiben + Trockensumpf unten ODER nichtleitendes GFK/PEEK-Spaltrohr (Sleeve) für 100 % ölfreien Spalt; "
         "3) Glatte Statorbohrung: kleine Nutschlitzöffnung b0 oder magnetische Nutkeile (senkt k_rough UND Rotor-Oberwellen-Wirbelströme gleichzeitig!); "
         "4) Helix-/Schräg-Konturierung & axiale Luftführung gegen lokale Hotspots (vgl. A46/A47).",
         "ema_recherche/S11 × S17 (Konstruktions-Leitfaden)"),
        ("S11", "[Luftspalt-EM] Nutschlitz-, PWM- & Bandagen-Wirbelströme im Luftspaltfeld", "risiko",
         "b0 klein · Magnete segmentiert · GFK statt Metall", "",
         "Stator-Nutschlitze (Carter-Faktor k_C) und 800-V-SiC-PWM-Rippel erzeugen hochfrequente Oberwellen im Luftspalt -> induzieren Wirbelströme in Rotor-Polschuh, NdFeB-Magneten und ggf. leitfähiger Rotorbandage (Inconel/Titan >> CFK > GFK). Gegenmaßnahmen: halbgeschlossene Hairpin-Nuten (slotOpeningRatio 0,35–0,45), axiale/umfangsseitige Magnetsegmentierung, 4-Stufen-Schrägung und ausreichende Luftspaltweite (1,5–2,0 mm).",
         "ema_recherche/S11 × S08 × S17"),
        ("S30", "[Nutzer-Konzept IK-04] Hohlwellen-Sperrluftvorhang (Centrifugal Air Curtain) gegen Luftspalt-Ölverluste", "konzept",
         "Δp=180 mbar · 4–6 l/s · ~150–230 W", "W / mbar",
         "Eigene Nutzer-Idee (2026-12-30): Entölte Luft wird über die Hohlwelle und radiale Kanäle in der Mitten-Trennfuge der 4-Stufen-Schrägung in den Luftspalt gepumpt. Durch Fliehkraft entsteht bei 20.000 1/min gratis 180 mbar Überdruck -> symmetrische Sperrluft (1,7–2,5 m/s) bläst beölte Luft nach A- & B-Seite aus dem Luftspalt heraus. Mit Einlass-Drossel auf 4–6 l/s kostet die Coriolis-Beschleunigung nur ~152–228 W, spart aber kW-große Öl-Planschverluste und vermeidet ein magnetisch teures GFK-Spaltrohr. Geschlossener Kreislauf über Zyklon-Ölabscheider; optional als koaxiale Doppel-Lanze mit Rotor-Ölkühlung.",
         "Nutzer-Idee IK-04 × WR-06 (20261230_113128)"),
        ("S11", "[Nutzer-Konzept IK-05] 2.5D-Stanzpaket-Gegenstrom-Kühlung & abgestufte Dual-Feed-Hohlwelle (ohne Röhrchen)", "konzept",
         "5 Blechtypen L1–L5 · 6×(3×4 mm) Luft [72 mm²] · +9,6..17,7 kW netto", "kW / mm",
         "Eigene Nutzer-Idee (2026-12-31, 3D-Skizze 2026-12-31_11-27-45): Keine Röhrchen oder Tieflochbohrungen im Rotorblechpaket! Stattdessen schichtweises Stanzpaketieren (wie 3D-Druck aus 0,20 mm NO20) mit 5 Blechkonturen L1–L5: L1 (z=±1,5 mm, 1,3 % Aktivlänge) mit 6 radialen 3×4-mm-Luftspeichen (72 mm² -> Δp_AB,krit=12,0 mbar, 333 W Eigenbedarf; 2×2 mm=24 mm² war laut 1D & 74,4M-FluidX3D-CFD zu eng! Mit 6×4×4 mm: −98,2 % Ölnebel im Spalt, spart +9,6..+17,7 kW netto @ 20k rpm); L2 mit 6 axialen Ø 6 mm Gegenstrom-Ölstanzlöchern auf r=71 mm (4,8 mm unter Magneten); L3/L4 mit je 3 radialen Speichenschlitzen (20° versetzt zur Luft, 0 Kreuzung); L5 als End-Deckbleche. Querbohrungen nur in der abgestuften Hohlwelle (Mittenabsatz Ø 24 mm für einseitig verschlossenes, axial verstellbares Sperrluft-Rohr mit Doppel-FKM-O-Ring); ergänzt um getrennte A-/B-Ölabsaugung und A-/B-Entlüftung.",
         "Nutzer-Idee IK-05 × WR-07 (20261230_113128, Skill blechpaket-kanal-kuehlung)"),
    ]
    # Eigenen Weißraum-Konzeptknoten IK-04 & IK-05 im Graph verankern
    con.execute(
        "INSERT OR REPLACE INTO knoten (id, typ, label, ref_id, titel, jahr, meta) VALUES (?,?,?,?,?,?,?)",
        ("BEG:SperrluftAirCurtain", "begriff", "Hohlwellen-Sperrluft (Air Curtain)", "IK-04",
         "Hohlwellen-Sperrluftvorhang (Centrifugal Air Curtain) gegen Luftspalt-Ölverluste", 2026,
         json.dumps({"syn": ["sperrluft", "air curtain", "air purge", "centrifugal purge", "ik-04", "zyklon-entöler"], "sp": "S30"}, ensure_ascii=False)),
    )
    con.execute(
        "INSERT OR REPLACE INTO knoten (id, typ, label, ref_id, titel, jahr, meta) VALUES (?,?,?,?,?,?,?)",
        ("BEG:BlechpaketKanal25D", "begriff", "2.5D-Stanzpaket-Kühlkanäle (Dual-Feed)", "IK-05",
         "Gestanzte Gegenstrom-Öl- & Sperrluftkanäle im Blechpaket mit abgestufter Hohlwelle (L1–L5, ohne Röhrchen)", 2026,
         json.dumps({"syn": ["stanzpaket", "blechpaket kanal", "gegenstrom rotor", "dual-feed hohlwelle", "ik-05", "wr-07", "schichtbleche"], "sp": "S11"}, ensure_ascii=False)),
    )
    for tgt, ktyp in (("SCH:S30", "gehoert_zu"), ("SCH:S11", "beeinflusst"), ("SCH:S12", "beeinflusst"), ("PROB:PF03", "problemfeld")):
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("BEG:SperrluftAirCurtain", tgt, ktyp, 1.5))
    for tgt, ktyp in (("SCH:S11", "gehoert_zu"), ("SCH:S17", "beeinflusst"), ("SCH:S12", "beeinflusst"), ("SCH:S30", "beeinflusst"), ("BEG:SperrluftAirCurtain", "erweitert"), ("PROB:PF03", "problemfeld")):
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("BEG:BlechpaketKanal25D", tgt, ktyp, 1.6))
    for sp_id, text, typ, wert, einh, zitat, qart in aussagen:
        existing = con.execute("SELECT id FROM aussagen WHERE text=?", (text,)).fetchone()
        if existing:
            con.execute(
                "UPDATE aussagen SET typ=?, wert=?, einheit=?, zitat=?, quelle_artikel=? WHERE id=?",
                (typ, wert, einh, zitat, qart, existing[0]),
            )
        else:
            con.execute(
                "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (sp_id, text, typ, wert, einh, zitat, qart, None, 1),
            )

    con.commit()
    con.close()
    print(f"[seed_luftspaltverluste] OK | 20261230_113128 @ 20k rpm: Luft(glatt)={p_air_glatt:.0f}W, Luft(genutet)={p_air_nut:.0f}W, 5%-Ölnebel={p_mist/1000:.2f}kW, Öl-Flutung={p_oil/1000:.1f}kW")


if __name__ == "__main__":
    main()
