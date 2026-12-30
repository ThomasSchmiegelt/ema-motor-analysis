#!/usr/bin/env python3
"""Vertieft die 8 Anwendungs-Cluster (S20–S27) in ema_recherche:
Automotive, Robotik/Cobots, Raumfahrt (Space), Luftfahrt/eVTOL, Verteidigung/Rüstung,
Industrie/Spindeln/Energie, Medizintechnik/Labor sowie Marine/Schiene/Unterwasser.
Fügt domänenspezifische Begriffe, Quervernetzungen zu S01–S19 und strukturierte
Anforderungs- & Vergleichsaussagen (Orientierungswerte ehrlich markiert) ein.
"""
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")

BEGRIFFE = [
    ("BEG:AutomotiveEAxle", "Pkw-/Lkw-E-Achse & Radnabenmotor", "S20", ["e-axle", "in-wheel", "radnabenmotor", "wltp", "heavy duty", "commercial vehicle", "automotive traction"]),
    ("BEG:RobotikQDD", "Frameless-Torquemotor & QDD-Aktuator", "S21", ["frameless", "torque motor", "torquemotor", "quasi-direct drive", "qdd", "cobot", "humanoid", "harmonic drive"]),
    ("BEG:SpaceReactionWheel", "Reaction Wheel, CMG & Vakuum-Aktuator", "S22", ["reaction wheel", "cmg", "spacecraft", "outgassing", "ausgasung", "radiation", "mos2", "mars rover", "ecss"]),
    ("BEG:AerospaceEVTOL", "Luftfahrt-Direktantrieb, Halbach & Paschen", "S23", ["evtol", "electric aircraft", "halbach", "paschen", "do-160", "fault-tolerant", "fehlertolerant", "power density"]),
    ("BEG:DefenseMilStd", "MIL-STD-810/461, Schock- & EMP-Härtung", "S24", ["mil-std-810", "mil-std-461", "defense", "military", "shock", "armored", "turret", "emp", "stealth"]),
    ("BEG:IndustrieIE5", "IE4/IE5, Hochfrequenzspindel & ATEX", "S25", ["ie4", "ie5", "high-speed spindle", "werkzeugspindel", "atex", "wind turbine", "industrial drive", "compressor"]),
    ("BEG:MedizinAutoklav", "Autoklavierbar (134 °C), MRT & Blutpumpe (VAD)", "S26", ["autoclave", "sterilization", "134 c", "surgical", "dental", "mri", "ultrasonic motor", "blood pump", "vad", "iso 13485"]),
    ("BEG:MarinePodSchiene", "Schiffs-Pod-Antrieb (Azipod), ROV & Bahn", "S27", ["azipod", "pod drive", "marine propulsion", "underwater", "rov", "railway traction", "locomotive"]),
    ("BEG:EBikePedelec", "E-Bike-Mittelmotor, Nabenmotor & 48 V", "S28", ["e-bike", "pedelec", "hub motor", "mid-drive", "en 15194", "cargo bike", "micromobility", "48v"]),
    ("BEG:GartenPowerTool", "Gartengeräte & Akku-Power-Tools (BLDC)", "S29", ["power tool", "cordless", "garden", "lawnmower", "chainsaw", "outer rotor", "stall current", "ip65"]),
    ("BEG:PumpenKompressoren", "Nassläufer-Pumpe, Turbokompressor & HVAC", "S33", ["compressor", "turbo compressor", "circulator pump", "canned motor", "nassläufer", "hvac", "heat pump", "ec fan", "r290"]),
    ("BEG:EMAAktuator", "Elektromechanischer Aktuator (EMA / X-by-Wire)", "S34", ["electromechanical actuator", "linear actuator", "ball screw", "roller screw", "steer-by-wire", "brake-by-wire", "flight control", "jam-proof", "linear motor"]),
    ("BEG:BahnTraktion", "Schienenfahrzeug-Antrieb (IEC 60349 / Rail)", "S35", ["railway", "locomotive", "high-speed train", "metro", "tram", "iec 60349", "iec 61373", "en 45545", "bahntraktionsmotor", "hohlwellenantrieb"]),
]

CROSS_LINKS = {
    "S20": ["S01", "S07", "S11", "S14", "S15"],
    "S21": ["S04", "S06", "S13", "S17", "S11"],
    "S22": ["S08", "S11", "S12", "S19", "S31"],
    "S23": ["S04", "S08", "S09", "S10", "S11", "S15"],
    "S24": ["S03", "S08", "S12", "S14", "S31"],
    "S25": ["S02", "S03", "S09", "S15", "S19"],
    "S26": ["S06", "S11", "S15", "S19"],
    "S27": ["S01", "S03", "S11", "S12", "S14"],
    "S28": ["S06", "S13", "S14", "S15", "S17"],
    "S29": ["S06", "S08", "S10", "S11"],
    "S33": ["S02", "S11", "S12", "S15", "S19"],
    "S34": ["S01", "S12", "S13", "S21", "S23"],
    "S35": ["S01", "S03", "S11", "S12", "S14", "S15"],
}

AUSSAGEN = [
    ("S20", "[Automotive] Pkw-E-Achse vs. Lkw/Off-Highway: Peak vs. Dauerleistung (S1)", "anforderung",
     "Pkw 3–6 kW/kg · Lkw S1 >80 % [Orient.]", "",
     "Pkw-E-Achsen (400/800 V, 16k–22k rpm) werden auf WLTP-Teillast + 30-s-Peak ausgelegt; Nutzfahrzeuge/Baumaschinen fordern hohe S1-Dauerleistung (>80 % Peak) und >15.000–25.000 Betriebsstunden -> direkte Ölkühlung & robuste Lagerung entscheidend.",
     "ema_recherche/S20 (Branchenmatrix)"),
    ("S21", "[Robotik] Frameless-Torquemotoren & QDD: Haltestrom bei n = 0 als thermischer Engpass", "anforderung",
     "T/m > 5–15 Nm/kg [Orient.]", "",
     "In Gelenken von Cobots und Humanoiden arbeiten Motoren häufig im Stillstand (n = 0) gegen Schwerkraft -> volle I²R-Kupferverluste ohne Luftbewegung! Außenläufer/Frameless-Kits mit großem Luftspaltdurchmesser, hohem Füllfaktor und geringem Rastmoment (Bruchlochwicklung) maximieren die Motorkonstante Km = T/sqrt(P_Cu).",
     "ema_recherche/S21 (Branchenmatrix)"),
    ("S22", "[Space] Raumfahrt-Antriebe: Vakuum, Outgassing & Wärmetransport ohne Konvektion", "anforderung",
     "TML < 1 %, CVCM < 0,1 % (ECSS) [Orient.]", "",
     "Im Vakuum existiert keine Luftkonvektion -> gesamte Verlustwärme muss über Flansch-Wärmeleitung und Strahlung abgeführt werden. Kunststoffe/Kleber/Lacke müssen ausgasungsarm sein (ECSS-Q-ST-70-02C / NASA SP-R-0022A); Lager nutzen Trockenschmierung (MoS2, Bleibeschichtung) oder vakuumtaugliche PFPE-Fette.",
     "ema_recherche/S22 (Branchenmatrix)"),
    ("S23", "[Luftfahrt/eVTOL] Leistungsdichte >10–15 kW/kg, Fehlertoleranz & Paschen-Kurve", "anforderung",
     ">10 kW/kg · 6/9-Phasen [Orient.]", "",
     "eVTOL- und Luftfahrtantriebe kombinieren CoFe-Bleche (2,35 T), Halbach-Magnete oder Axialfluss mit direkter Öl-/Hohlleiterkühlung. Zwingend sind mehrsträngige fehlertolerante Wicklungen (Dual-3-Phasen / 6-Phasen) und Unterdruck-feste Isolation nach Paschen-Gesetz (Teilentladung bei <0,2 bar in Reiseflughöhe!).",
     "ema_recherche/S23 (Branchenmatrix)"),
    ("S24", "[Defense] Schock/Vibration (MIL-STD-810), EMV/EMP (MIL-STD-461) & Signatur", "anforderung",
     "Schock >30–50 g · Redundanz [Orient.]", "",
     "Verteidigungs- und Marineantriebe fordern extreme mechanische Schockfestigkeit (gesicherte Magnete mit Bandage/Formschluss statt reiner Klebung), Notlauffähigkeit bei Teilausfall, EMV-/EMP-Schirmung sowie minimale akustische und magnetische Signatur bei Unterwasser-/Spezialfahrzeugen.",
     "ema_recherche/S24 (Branchenmatrix)"),
    ("S25", "[Industrie] IE4/IE5-Wirkungsgrad, 40.000-h-Lebensdauer & HF-Werkzeugspindeln", "anforderung",
     "IE5 (SynRM/PMSM) · >40.000 h [Orient.]", "",
     "Industrieantriebe optimieren primär Total Cost of Ownership (Stromkosten über 40.000–80.000 h, EU 2019/1781 -> IE4/IE5 mit SynRM oder Ferrit-PMaSynRM). Werkzeugmaschinen-Spindeln erreichen 40.000–120.000 1/min mit Hybrid-Spindellagern, Öl-Luft-Schmierung und Wassermantel; Chemie/Bergbau verlangen ATEX-Temperaturklassen.",
     "ema_recherche/S25 (Branchenmatrix)"),
    ("S26", "[Medizin] 134-°C-Autoklavierbarkeit, Chirurgie-Handstücke & MRT-Kompatibilität", "anforderung",
     "134 °C Dampf · 1.000 Zyklen [Orient.]", "",
     "Chirurgie- und Dentalmotoren laufen bis 40.000–200.000 1/min und müssen hunderten Dampfsterilisationen (134 °C, 2–3 bar) widerstehen -> hermetisch verschweißte Gehäuse, PEEK-/Silikon-Isolation, korrosionsbeständige Lager. MRT-Umgebungen verbieten Ferromagnetika -> piezoelektrische Ultraschallmotoren; Blutpumpen (VAD) nutzen berührungslose Magnetlager gegen Hämolyse.",
     "ema_recherche/S26 (Branchenmatrix)"),
    ("S27", "[Marine & Schiene] Pod-Antriebe (Azipod), Unterwasser-ROVs & 1,5–3-kV-Bahntraktion", "anforderung",
     "MW-Klasse · 30 Jahre [Orient.]", "",
     "Schiffs-Pod-Antriebe nutzen langsam laufende PM-Direktantriebe mit Seewasser-Außenkühlung für geringste Vibrationen; Tiefsee-ROVs arbeiten ölgefüllt und druckkompensiert bis >600 bar; Bahntraktionsmotoren (ASM/PMSM) werden auf 1,5–3 kV Zwischenkreis, extreme Stoßlasten und 30 Jahre Lebensdauer ausgelegt.",
     "ema_recherche/S27 (Branchenmatrix)"),
    ("S28", "[E-Bikes & Mikromobilität] 36/48-V-Mittelmotor vs. Nabenmotor (EN 15194)", "anforderung",
     "250 W S1 · 600–900 W Peak · <2,9 kg [Orient.]", "",
     "Pedelec-Mittelmotoren (Bosch, Shimano, Brose, DJI Avinox) kombinieren schnelllaufende kompakte Innen-/Außenläufer-PMSM mit 1–2-stufigem Planeten-/Riemengetriebe (60–105 Nm am Tretlager, <2,9 kg Gesamtmasse, extrem leise). Nabenmotoren punkten bei Kosten und Wartungsfreiheit (Lastenrad/Stadtrad), bringen aber ungefederte Masse und geringere Bergsteigefähigkeit.",
     "ema_recherche/S28 (Branchenmatrix)"),
    ("S29", "[Gartengeräte & Power-Tools] 18–54-V-BLDC-Außenläufer, Kosten, Staub & Blockierstrom", "anforderung",
     "18–54 V · S2-Kurzzeit · IP54–IP67 [Orient.]", "",
     "Akku-Rasenmäher, Kettensägen, Freischneider und Bohrschrauber nutzen extrem kosteneffiziente BLDC-Außenläufer (Einzelzahnwicklung, Ferrit oder günstiges NdFeB, sensorlos/Hall) für hohe kurzzeitige Überlast (S2-Betrieb). Zentrale Hürden: feiner Staub/Sägespäne/Grasfeuchte bei Luftkühlung, mechanische Schläge und sicherer Blockierstrom-Schutz.",
     "ema_recherche/S29 (Branchenmatrix)"),
    ("S33", "[Pumpen, Kompressoren & HVAC] Spaltrohr-Nassläufer & >100k-rpm-Turbokompressoren", "anforderung",
     "P ~ n³ · 100k–160k rpm (Turbo) [Orient.]", "",
     "Heizungs-/Umwälzpumpen nutzen hermetische Nassläufer mit nichtleitendem/hochohmigem Spaltrohr (keine Wellendichtung, aber Spaltrohr-Wirbelstromverluste beachten). Wärmepumpen-Kältemittelverdichter und Brennstoffzellen-Luftkompressoren laufen bis 100.000–160.000 1/min mit CFK-/Titan-Rotorbandage, ölfreien Gas-/Folienlagern und Direkt-Sauggas-Kühlung (Verträglichkeit mit R290/R1234yf!).",
     "ema_recherche/S33 (Branchenmatrix)"),
    ("S34", "[EMA / Aktuatoren] Hydraulik-Ersatz: Flight-Control, X-by-Wire & Linearaktuatoren", "anforderung",
     "Stellzeit <50 ms · Jam-Proof [Orient.]", "",
     "Elektromechanische Aktuatoren kombinieren hochdynamische, trägheitsarme PMSM/BLDC mit Kugel- oder Planetenrollengewindetrieb (oder Direkt-Linearmotor) für Steer-/Brake-by-Wire, aktive Fahrwerke, Flugsteuerflächen und Industrie-Pressen. Hauptanforderungen: Redundanz (Dual-Winding), Verklemmsicherheit (Jam-Proof), hohe Haltekraft bei n = 0 und integrierte Kraft-/Wegsensorik.",
     "ema_recherche/S34 (Branchenmatrix)"),
    ("S35", "[Schienenfahrzeuge] Bahntraktionsmotoren (ASM vs. PMSM, IEC 60349 / EN 45545)", "anforderung",
     "1–6 MW · >30 Jahre · >10 Mio. km [Orient.]", "",
     "Hochgeschwindigkeitszüge, Regionalzüge, Straßenbahnen und Lokomotiven setzen traditionell auf robuste fremdbelüftete Asynchronmotoren (ASM), wechseln aber zunehmend auf kompakte, verlustärmere PMSM-Direktantriebe (Alstom AGV, Siemens Mireo). Zwingend: Gleisstoßfestigkeit (IEC 61373), Brandschutz (EN 45545), Bahnmotornorm IEC 60349 und Beherrschung des Kurzschluss-Bremsmoments bei PMSM-Fehler.",
     "ema_recherche/S35 (Branchenmatrix)"),
]


def main():
    con = sqlite3.connect(WG_DB)
    for bid, lbl, sp, syn in BEGRIFFE:
        con.execute(
            "INSERT OR REPLACE INTO knoten (id, typ, label, ref_id, titel, jahr, meta) VALUES (?,?,?,?,?,?,?)",
            (bid, "begriff", lbl[:38], bid, lbl, None, json.dumps({"syn": syn, "sp": sp}, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (bid, "SCH:" + sp, "gehoert_zu", 1.0))

    for sp, targets in CROSS_LINKS.items():
        for tgt in targets:
            con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("SCH:" + sp, "SCH:" + tgt, "beeinflusst", 0.9))

    for sp_id, text, typ, wert, einh, zitat, qart in AUSSAGEN:
        if not con.execute("SELECT 1 FROM aussagen WHERE text=?", (text,)).fetchone():
            con.execute(
                "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (sp_id, text, typ, wert, einh, zitat, qart, None, 1),
            )
    con.commit()
    con.close()
    print(f"[seed_branchen] 13 Branchen-Cluster (S20-S29, S33-S35), {len(BEGRIFFE)} Begriffe, {len(AUSSAGEN)} Aussagen eingespielt.")


if __name__ == "__main__":
    main()
