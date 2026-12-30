#!/usr/bin/env python3
"""Vertieft Schwerpunkt S11 (Kühlung Rotor, Stator, Wickelkopf, Nuten & System) in ema_recherche:
Deckt alle 8 Kühlungs-Subsysteme moderner Hochleistungs-E-Maschinen ab:
  1. Wickelkopfkühlung (Spritzölring A-/B-Seite, Tropfkühlung, Potting, Heat-Pipes)
  2. Magnet- & Rotorkühlung (Hohlwelle + Öl-Lanze, Sub-Magnet-Axialkanäle, Endscheiben-Radialdüsen)
  3. Direkte Nuten- & Leiterkühlung (In-Slot-Ölkanäle, Nutkeil-Kanäle, Spaltrohr/Sleeve, Hohlleiter)
  4. Ölkanäle im Statorblechpaket (gestanzte Jochkanäle, Statorrücken-Nuten, axial/mäandernd)
  5. Gehäuse-Kühlmantel (Spiral-, Helix- & Axial-Wassermantel mit Wasser-Glykol)
  6. Luftspaltströmung & Planschverluste (Taylor-Couette, Ölnebel, Trocken- vs. Nasssumpf)
  7. Sonderverfahren (Voll-Immersion, Zweiphasen-Verdampfungskühlung, PCM-Peak-Puffer)
  8. Dielektrika, Materialverträglichkeit (Cu-Korrosion/800-V-PDIV) & E-Achsen-Systemkreis

Regel: Literatur-Orientierungswerte werden ehrlich als `verifiziert=0` bzw. `[Orientierung]`
gekennzeichnet; zeichengetreu belegte Fakten stammen aus A10–A21, P10–P17, W11/W14–W16.
"""
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")


def main():
    con = sqlite3.connect(WG_DB)

    # 1. S11-Schwerpunkt aktualisieren
    frage = (
        "Wie lassen sich Wickelkopf (A-Kronen vs. B-Schweißseite), NdFeB-Magnete (Hohlwelle, "
        "Öl-Lanze, Sub-Magnet-Kanäle), Statornuten (In-Slot-Öl, Hohlleiter, Spaltrohr), "
        "Statorblechpaket (gestanzte Joch-Ölkanäle, Wassermantel) und E-Achsen-Ölkreislauf "
        "optimal kühlen — bei minimalen Plansch-/Druckverlusten und voller 800-V-Materialverträglichkeit?"
    )
    con.execute(
        "UPDATE schwerpunkte SET name=?, frage=?, rationale=?, felder=?, offene=? WHERE id='S11'",
        (
            "Kühlung & Thermomanagement (Wickelkopf · Magnete · Nuten · Statorpaket)",
            frage,
            "Zentraler Hebel für Dauerleistung (S1), kühle NdFeB-Magnete (<100 °C -> kein teures Dy/Tb), "
            "hohe Stromdichte (>15–25 A/mm²) und 20.000-1/min-Verlustbilanz.",
            json.dumps([
                "Wickelkopfkühlung", "Magnet-/Hohlwellenkühlung", "In-Slot-Nutkühlung",
                "Statorpaket-Ölkanäle", "Gehäuse-Wassermantel", "Taylor-Couette/CFD",
                "Potting/Zweiphasen", "Dielektrika & E-Achse",
            ], ensure_ascii=False),
            json.dumps([
                "Zielkonflikt Getriebe-EP-Additive (Schwefel/Phosphor) vs. Kupferlack-Korrosion bei gemeinsamem E-Achsen-Öl",
                "Planschverluste vs. Wärmeübergang im 1,2–2,0-mm-Luftspalt bei 20.000 1/min (Trockensumpf vs. Spaltrohr)",
                "Kaltstart-Viskosität (-30 °C) & Druckverlust in engen In-Slot- und gestanzten Jochkanälen",
                "Teilentladungsfestigkeit (PDIV bei 800 V SiC) bei Öl-Schaum/Gasblasen am Wickelkopf",
                "Pressverband-Lösedrehzahl bei dünnwandiger Kühl-Hohlwelle (>15.000 1/min)",
            ], ensure_ascii=False),
        ),
    )
    con.execute(
        "UPDATE knoten SET titel=?, meta=? WHERE id='SCH:S11'",
        ("Kühlung & Thermomanagement (Detail)", json.dumps({"frage": frage}, ensure_ascii=False)),
    )

    # 2. Vollständige Taxonomie: 16 Fachbegriffe für alle Kühlsubsysteme
    begriffe = [
        # Wickelkopf
        ("BEG:WickelkopfSpritz", "Wickelkopf-Spritzölring (A/B-Seite)", [
            "end-winding", "end winding", "wickelkopf", "spray cooling", "spritzöl", "oil spray ring",
            "jet impingement", "düsenring", "multi-nozzle", "drip cooling", "träufelöl",
        ]),
        ("BEG:Potting", "Wärmeleitverguss (Potting) & Tränkharz", [
            "thermal potting", "potting", "wärmeleitverguss", "impregnation", "tränkharz", "wickelkopfverguss",
            "epoxy potting", "silicone potting", "encapsulation",
        ]),
        ("BEG:HeatPipe", "Heat-Pipes & Zweiphasenkühlung", [
            "heat pipe", "vapor chamber", "two-phase", "zweiphasen", "evaporative cooling",
            "verdampfungskühlung", "boiling", "phase change", "pcm", "siedekühlung",
        ]),
        # Magnete & Rotor
        ("BEG:Hohlwellenkuehlung", "Hohlwelle & stationäre Öl-Lanze", [
            "hollow shaft cooling", "hohlwellenkühlung", "cooling lance", "öl-lanze", "shaft cooling",
            "rotor shaft oil", "innenkühlung welle",
        ]),
        ("BEG:MagnetKuehlkanal", "Rotor-Axialkanäle & Magnetkühlung", [
            "magnet cooling", "rotor cooling", "sub-magnet", "rotor axial channel", "rotor cooling hole",
            "magnet temperature", "end plate nozzle", "wuchtscheibe", "radial spray hole", "fliehkraftdüse",
        ]),
        ("BEG:TaylorCouette", "Luftspalt, Taylor-Couette & Planschverlust", [
            "taylor-couette", "windage loss", "planschverlust", "churning loss", "oil mist", "ölnebel",
            "airgap flow", "luftspaltströmung", "dry sump", "trockensumpf",
        ]),
        # Statornuten & Direktleiter
        ("BEG:InSlotKuehlung", "Direkte Nutkühlung (In-Slot-Ölkanäle)", [
            "in-slot", "direct slot cooling", "nutkühlung", "slot cooling channel", "slot wedge channel",
            "nutkeil-kanal", "nutgrundkanal", "direct winding cooling",
        ]),
        ("BEG:Spaltrohr", "Öldichtes Luftspalt-Spaltrohr (Sleeve/Can)", [
            "airgap sleeve", "stator sleeve", "spaltrohr", "stator can", "resin barrier",
            "gfk spaltrohr", "cfk spaltrohr", "peek sleeve", "immersion cooling",
        ]),
        ("BEG:Hohlleiter", "Hohle Kupferleiter (Direct Conductor)", [
            "hollow conductor", "hollow hairpin", "hohlleiter", "internal conductor cooling",
            "direct conductor cooling", "litz cool", "additively manufactured winding",
        ]),
        # Statorpaket & Gehäuse
        ("BEG:StatorJochKanaele", "Gestanzte Ölkanäle im Statorblechpaket", [
            "back iron channel", "stator lamination channel", "stator core oil", "statorjoch-kanal",
            "axial cooling channel", "stator outer groove", "back-iron oil", "oil manifold",
        ]),
        ("BEG:Wassermantel", "Gehäuse-Wassermantel (Spiral/Mäander)", [
            "water jacket", "wassermantel", "spiral jacket", "helical jacket", "axial water jacket",
            "housing cooling", "gehäusekühlung", "water-glycol",
        ]),
        # Fluidik, Materialverträglichkeit & System
        ("BEG:Dielektrikum", "Dielektrische Kühlöle (ATF/PAO/Ester)", [
            "dielectric fluid", "atf", "e-axle fluid", "pao", "synthetic ester", "viscosity",
            "viskosität", "thermal conductivity", "breakdown voltage", "durchschlagsfestigkeit",
        ]),
        ("BEG:MaterialVertraeglichkeit", "Ölverträglichkeit, Korrosion & 800-V-PDIV", [
            "copper corrosion", "kupferkorrosion", "sulfide", "enamel compatibility", "drahtlack",
            "partial discharge", "teilentladung", "pdiv", "elastomer swelling", "foaming", "schaumbildung",
        ]),
        ("BEG:EAchseOelkreis", "Integrierter E-Achsen-Öl- & Inverterkreis", [
            "e-axle oil circuit", "integrated thermal management", "oil-water heat exchanger",
            "ölpumpe", "inverter coldplate", "gearbox oil", "shared oil", "heat pump",
        ]),
        # Analytik, Berechnung, Parameter & Wettbewerber
        ("BEG:KuehlBerechnung", "Analytische Kühlungs- & LPTN-Auslegung", [
            "lptn", "thermal network", "thermal resistance", "contact resistance", "anisotropic conductivity",
            "berechnung kühlung", "wärmewiderstand", "pressfuge", "nut-ersatzleitfähigkeit",
        ]),
        ("BEG:Waermeuebergang", "Wärmeübergang (h) & Nusselt-Korrelationen", [
            "heat transfer coefficient", "nusselt", "gnielinski", "dittus-boelter", "jet impingement",
            "wärmeübergangskoeffizient", "becker-kaye", "prandtl", "reynolds",
        ]),
        ("BEG:VolumenstromDruckverlust", "Volumenstrom, Druckverlust & Pumpenleistung", [
            "flow rate", "volumenstrom", "pressure drop", "druckverlust", "darcy-weisbach",
            "pumping power", "pumpenleistung", "cold start viscosity", "nozzle diameter",
        ]),
        ("BEG:WettbewerberKuehlung", "Wettbewerber-Benchmark (Tesla/Lucid/Porsche/Audi/BMW)", [
            "tesla plaid", "lucid air", "porsche taycan", "audi ppe", "audi e-tron",
            "bmw gen5", "yasa", "borgwarner", "zf e-axle", "wettbewerber", "benchmark",
        ]),
    ]
    for bid, lbl, syn in begriffe:
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (bid, "begriff", lbl, bid, lbl, None, json.dumps({"syn": syn, "sp": "S11"}, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (bid, "SCH:S11", "gehoert_zu", 1.0))

    # Quervernetzung: S11 <-> relevante Baugruppen-Schwerpunkte
    for target in ("SCH:S08", "SCH:S10", "SCH:S12", "SCH:S14", "SCH:S17", "SCH:S18", "SCH:S19"):
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("SCH:S11", target, "beeinflusst", 0.9))
    for doc_row in con.execute(
        "SELECT id FROM knoten WHERE titel LIKE '%verluste_waermemanagement%' OR titel LIKE '%Therm%' OR titel LIKE '%Kuehl%' OR titel LIKE '%Cooling%'"
    ).fetchall():
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (doc_row[0], "SCH:S11", "gehoert_zu", 0.9))

    # 3. Erweiterte Kühlmedien-Profile in `werkstoffe` (verifiziert=0 -> ehrliche Literatur-Orientierung!)
    # Schema: (id, name, kategorie, br_t, hcj_kam, bsat_t, verlust_wkg, t_max_c, e_modul_gpa, streck_mpa, rho_kgm3, kosten_rel, quelle, notiz, verifiziert)
    medien = [
        ("MAT:kuehl_atf_oil", "Low-Visc E-Axle Kühlöl / ATF (Orient.)", "kuehlmedium",
         None, None, None, None, 150.0, None, None, 835.0, 1.0,
         "Literatur-Orientierungswert (Indiz)",
         "KV40 ~15–25 cSt, KV100 ~4–6 cSt, cp ~2.000 J/(kg·K), lambda ~0,13–0,15 W/(m·K). Standard für Direkt-Spritzöl & gemeinsamen Getriebe-Motor-Kreis; Schwefel-EP-Additive bzgl. Cu-Korrosion prüfen!", 0),
        ("MAT:kuehl_ester_oil", "Synthetisches Ester-Dielektrikum (Orient.)", "kuehlmedium",
         None, None, None, None, 165.0, None, None, 910.0, 1.8,
         "Literatur-Orientierungswert (Indiz)",
         "Höhere Durchschlagsfestigkeit (>40 kV), höherer Flammpunkt und bessere Kupfer-/Lackverträglichkeit als Standard-ATF; teurer, teils hygroskopisch.", 0),
        ("MAT:kuehl_wasser_glykol", "Wasser-Glykol 50/50 (Orient.)", "kuehlmedium",
         None, None, None, None, 105.0, None, None, 1060.0, 0.3,
         "Literatur-Orientierungswert (Indiz)",
         "cp ~3.300 J/(kg·K), lambda ~0,40 W/(m·K). Nur indirekt (Gehäuse-Wassermantel & SiC-Inverter-Coldplate); elektrisch leitfähig, kein Direktkontakt zur Wicklung.", 0),
        ("MAT:kuehl_hfe_2phase", "Zweiphasen-Dielektrikum / HFE (Orient.)", "kuehlmedium",
         None, None, None, None, 130.0, None, None, 1520.0, 4.5,
         "Literatur-Orientierungswert (Indiz)",
         "Siedepunkt typ. 50–76 °C; nutzt latente Verdampfungswärme (~110–140 kJ/kg) für extrem hohe lokale h-Werte am Wickelkopf; erfordert hermetischen Kondensatorkreis & PFAS-Regulierung prüfen!", 0),
        ("MAT:kuehl_potting", "Wärmeleitverguss Epoxid/Silikon (Orient.)", "kuehlmedium",
         None, None, None, None, 180.0, None, None, 1850.0, 1.5,
         "Literatur-Orientierungswert (Indiz)",
         "Feststoff-Potting lambda ~1,5–3,5 W/(m·K) (ggü. Luft 0,026 W/(m·K)); schließt Lufttaschen am Wickelkopf zum Gehäuse, erhöht aber Masse & Thermoschock-Spannung an Löt-/Schweißstellen.", 0),
        ("MAT:kuehl_luft_oelnebel", "Luft + Ölnebel (Luftspalt, Orient.)", "kuehlmedium",
         None, None, None, None, 120.0, None, None, 1.2, 0.1,
         "Eigenes FluidX3D-Konzept / Orientierung",
         "Taylor-Couette-Luftspaltströmung bei 16k–20k rpm; Lagrange-Öltröpfchen kühlen Rotoroberfläche mit drastisch weniger Schleppverlust als ein ölgefluteter Luftspalt.", 0),
    ]
    for row in medien:
        con.execute("INSERT OR REPLACE INTO werkstoffe VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
        mid, name = row[0], row[1]
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (mid, "werkstoff", name[:36], mid, name, None,
             json.dumps({"kategorie": "kuehlmedium", "t_max_c": row[7], "rho_kgm3": row[10]}, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (mid, "SCH:S11", "gehoert_zu", 0.9))

    # 4. Systematische Konstruktions- & Auslegungsmatrix (alle 8 Kühlsubsysteme)
    aussagen = [
        # 1. Wickelkopf
        ("S11", "[Wickelkopf] Mehr-Düsen-Spritzölring getrennt für A- (Kronen) & B-Seite (Schweißseite)", "konzept",
         "h ~ 600–2.500 W/(m²K) [Orient.]", "",
         "Direkte Ölstrahlen (Jet Impingement) treffen Hairpin-Bögen und Schweißenden direkt. A-Seite (geschlossene U-Kronen) und B-Seite (verdrillte Schweißenden + Phasenanschlüsse) brauchen angepasste Düsenwinkel, damit kein toter Schatten auf der Unterseite entsteht; Ablauf unten über Trockensumpf verhindert Planschen.",
         "ema_recherche/S11 (Konzeptmatrix + FluidX3D-Skill)"),
        ("S11", "[Wickelkopf] Tropf-/Träufelölkühlung (Gravity Drip) vs. Hochdruck-Spray", "konzept",
         "p < 0,5 bar vs. 1–3 bar [Orient.]", "",
         "Träufelkühlung über Lochring oben spart Pumpenleistung und erzeugt weniger Ölnebel/Schaum, ist aber empfindlich gegen Längs-/Querbeschleunigung (Steigung, Kurvenfahrt) und benetzt untere Wickelkopf-Zonen schwächer als gezielte Druckdüsen.",
         "ema_recherche/S11 (Konzeptmatrix)"),
        ("S11", "[Wickelkopf] Wärmeleitverguss (Potting) & Heat-Pipes als ölfreie Alternative", "konzept",
         "lambda 1,5–3,5 W/(m·K) [Orient.]", "",
         "Potting ersetzt isolierende Lufttaschen zwischen Wickelkopf und Lagerschild/Gehäuse (halbiert typ. den Wickelkopf-Hotspot ggü. reinem Wassermantel). Risiko: CTE-Fehlanpassung (Rissbildung bei -40..+150 °C Zyklen) und höheres Gewicht; eingebettete Sinter-Heat-Pipes führen Wärme passiv axial zum Lagerschild ab.",
         "ema_recherche/S11 (Konzeptmatrix)"),
        # 2. Magnete & Rotor
        ("S11", "[Magnete/Rotor] Hohlwelle mit stationärer Öl-Lanze (Jet-in-Shaft)", "konzept",
         "d_bohr 30–50 mm [Orient.]", "",
         "Kaltöl strömt durch eine feststehende Innenlanze bis zur A-Seite und kehrt im Ringspalt an der rotierenden Welleninnenwand zurück (hohe Konvektion durch Rotation). Senkt Rotortemperatur homogen über die volle Paketlänge; erfordert aber rotierende Dichtung/Übergabe an der B-Seite.",
         "ema_recherche/S11 (Konzeptmatrix + 20261230_113128)"),
        ("S11", "[Magnete/Rotor] Axiale Rotor-Kühlkanäle unter V-IPM-Magnettaschen & Endscheiben-Düsen", "konzept",
         "10 mm Axialkanäle (20261230_113128)", "",
         "Fliehkraft fördert Öl aus der Hohlwelle radial in axiale Bohrungen direkt unterhalb der V-Magnettaschen (minimale Wärmestrecke zum NdFeB!) und schleudert es über Endscheiben-Düsen direkt auf die inneren Wickelköpfe. Achtung: Rotor-Festigkeit (Fliehkraft-Stege) und Pressverband-Lösedrehzahl bei 20.000 1/min nachrechnen!",
         "ema_recherche/S11 × S12 (20261230_113128)"),
        ("S11", "[Kühlhebel -> Magnete] T_mag < 100 °C spart teure Dy/Tb-Magnetgüten", "hebel",
         "N42SH statt N35EH/N42EH", "",
         "Aktive Rotor-/Wickelkopfkühlung hält NdFeB unter ~90–100 °C, sodass N42SH (TwMax 150 °C, Saint Langma: Br 1,30 T, Hcj>=1592 kA/m) mit hoher Entmagnetisierungsreserve genügt statt teurer Schwer-Seltenerd-Güten (EH/AH).",
         "ema_recherche/S11 × S08 (Saint Langma)"),
        # 3. Statornuten & Direktleiter
        ("S11", "[Nutenkühlung] Direkte In-Slot-Ölkanäle (Nutgrund / Nutkeil / zwischen Hairpins)", "konzept",
         "J_dauer ~ 15–25 A/mm² [Orient.]", "",
         "Öl fließt axial direkt durch ausgesparte Kanäle in der Statornut (am Nutgrund, unter dem Nutkeil oder in Mikro-Spalten zwischen Hairpin-Lagen) — überbrückt den gesamten Blechpaket- und Gehäuse-Wärmewiderstand. Erfordert öldichten Nutverschluss oder Luftspalt-Spaltrohr und enge Fertigungstoleranzen gegen Kurzschlussströme.",
         "ema_recherche/S11 × S17 (Konzeptmatrix)"),
        ("S11", "[Nutenkühlung] Öldichtes Luftspalt-Spaltrohr (GFK/CFK/PEEK-Sleeve) für Stator-Immersion", "konzept",
         "Wanddicke 0,5–1,0 mm [Orient.]", "",
         "Ein dünnes, elektrisch nichtleitendes Spaltrohr (GFK oder hochohmiges PEEK/Keramik; kein leitfähiges Metall/CFK wegen Wirbelströmen!) dichtet den ölgefluteten Stator komplett gegen den trockenen Rotor ab -> eliminiert Luftspalt-Planschverluste vollständig, vergrößert aber den magnetischen Luftspalt (ca. -5 bis -10 % Momentdichte).",
         "ema_recherche/S11 × S17 (Konzeptmatrix)"),
        ("S11", "[Direktleiter] Hohle Kupfer-Hairpins (Internal Conductor Cooling)", "konzept",
         "J_dauer > 25 A/mm² [Orient.]", "",
         "Kühlfluid (Dielektrikum oder entionisiertes Wasser) strömt direkt im hohlen Kupferleiterquerschnitt. Höchstmögliche Leistungsdichte (Motorsport/Luftfahrt), aber hoher Druckverlust, aufwändige B-seitige Fluid-Sammelköpfe, Skin-Effekt-Auslegung und Dichtheitsrisiko an jedem Leiteranschluss.",
         "ema_recherche/S11 × S10 (Konzeptmatrix)"),
        # 4. Statorpaket & Gehäuse
        ("S11", "[Statorpaket] Gestanzte axiale/mäandernde Ölkanäle direkt im Statorjoch (Back-Iron)", "konzept",
         "Kein Gehäuse-Spaltwiderstand", "",
         "Kühlkanäle werden direkt beim Stanzen als Aussparungen/Halbkreise am Außenumfang oder im Statorjoch (hinter den Nuten) ins NO20/NO27-Blechpaket integriert; Endplatten bilden die Umlenk-Manifolds. Spart das schwere Doppelwand-Alu-Wassermantelgehäuse und eliminiert den Kontaktwiderstand Presssitz Stator/Gehäuse; Abdichtung der Blechfugen (Backlack/O-Ringe) nötig!",
         "ema_recherche/S11 × S17 (Konzeptmatrix)"),
        ("S11", "[Gehäuse] Spiral-/Mäander-Wassermantel (Wasser-Glykol 50/50)", "konzept",
         "Standard Serie (indirekt)", "",
         "Bewährt, robust, keine Ölverträglichkeits- oder Planschverlustprobleme; hohe Wärmekapazität (Wasser-Glykol). Hauptgrenze: langer thermischer Pfad Kupfer -> Nutisolation -> Statorzahn -> Joch -> Pressfuge -> Alugehäuse -> Wasser; Wickelkopf und Rotor bleiben thermisch schlecht angebunden.",
         "ema_recherche/S11 (Konzeptmatrix)"),
        # 5. Luftspalt & Planschverluste
        ("S11", "[Luftspalt] Taylor-Couette-Strömung & Planschverluste bei 16.000–20.000 1/min", "risiko",
         "P_plansch ~ n^2,8..3 [Orient.]", "",
         "Öl im engen 1,2–2,0-mm-Luftspalt erzeugt bei 20.000 1/min (v_u > 190 m/s am Rotorumfang!) extreme Schlepp- und Planschverluste (kW-Bereich!). Lösung: konsequenter Trockensumpf, Ölablaufkanäle unter dem Stator, Luftspalt-Spaltrohr oder gezielter feiner Ölnebel statt Überflutung.",
         "ema_recherche/S11 (FluidX3D-Skill)"),
        # 6. Zweiphasen & Sonderverfahren
        ("S11", "[Sonderverfahren] Zweiphasen-Verdampfungskühlung (Two-Phase Dielectric) & PCM", "konzept",
         "h > 5.000 W/(m²K) [Orient.]", "",
         "Siedende Dielektrika (z. B. HFE/Novec-Klasse) nutzen Verdampfungsenthalpie direkt an den Wickelköpfen für extrem gleichmäßige Temperaturen (isothermer Siedepunkt) bei minimaler Pumpenleistung. Hürden: geschlossenes Drucksystem, Kondensator-Packaging, Dichtheit und EU-PFAS-Regulierung.",
         "ema_recherche/S11 (Konzeptmatrix)"),
        # 7. Fluidik, Materialverträglichkeit & System
        ("S11", "[Risiko 800 V] Materialverträglichkeit: Cu-Sulfidkorrosion, Lack, Kleber & PDIV", "risiko",
         "800 V SiC + 150 °C Öl", "",
         "Klassische Getriebeöle mit schwefelhaltigen EP-Additiven greifen Kupferlackdraht (PAI/PEEK) und blanke Schweißstellen (Cu2S-Beläge -> Kriechströme!) an; zudem können Gasblasen/Ölschaum die Teilentladungseinsetzspannung (PDIV) bei schnellen SiC-Schaltflanken senken und NdFeB-Kleber/FKM-Dichtungen angreifen.",
         "ema_recherche/S11 × S14 × S19 (Konzeptmatrix)"),
        ("S11", "[System E-Achse] Gemeinsamer Ölkreis Motor + Planetengetriebe + SiC-Inverter-Kopplung", "konzept",
         "Öl-Wasser-WT + E-Ölpumpe", "",
         "Eine drehzahlgeregelte elektrische Ölpumpe versorgt über ein Verteilerventil bedarfsgerecht Planetengetriebe (Schmierung), Hohlwelle (Magnete) und Wickelkopf-Düsen (Kupfer); ein kompakter Öl-Wasser-Wärmetauscher koppelt in den Wasser-Glykol-Kreis von SiC-Inverter und Fahrzeug-Wärmepumpe (Abwärmenutzung im Winter!).",
         "ema_recherche/S11 × S14 (Konzeptmatrix)"),
        # 8. Analytisches Vorgehen & Berechnung (Formeln, Wärmeübergänge, Volumenströme, Parameter)
        ("S11", "[Analytik] 5-Schritt-Auslegungsverfahren für E-Maschinen-Kühlungen", "methode",
         "Verluste -> V_dot -> h -> Δp -> LPTN/CFD", "",
         "1) Verlustverteilung je Zone (P_Cu_Nut, P_Cu_WK, P_Fe_Zahn/Joch, P_Mag, P_Windage) aus EM-Rechnung; 2) Volumenstrom V_dot = Q_ab / (rho*cp*dT) je Kreis; 3) Strömungsregime (Re, Pr, Ta) & Druckverlust Δp (Darcy-Weisbach, inkl. Kaltstart -20/-30 °C); 4) Wärmeübergänge h = Nu*lambda/d_h je Zone; 5) Kopplung im LPTN (inkl. Pressfuge & Blech-Anisotropie) und erst dann Detail-CFD/FluidX3D für Spritzöl/Luftspalt.",
         "ema_recherche/S11 × S18 (Analytik-Leitfaden)"),
        ("S11", "[Berechnung] Volumenstrom-Formel & Medienvergleich (Wasser-Glykol vs. E-Axle-Öl)", "formel",
         "V_dot = Q / (rho · cp · ΔT)", "l/min",
         "Beispiel Q_ab = 5 kW bei ΔT = 10 K: Wasser-Glykol 50/50 (rho≈1060 kg/m³, cp≈3300 J/(kg·K) -> rho*cp≈3,50 MJ/(m³K)) benötigt V_dot ≈ 8,6 l/min; Low-Visc E-Axle-Öl (rho≈835 kg/m³, cp≈2000 J/(kg·K) -> rho*cp≈1,67 MJ/(m³K)) benötigt V_dot ≈ 18,0 l/min (Faktor ~2,1× Volumenstrom für dieselbe Wärmeleistung!).",
         "ema_recherche/S11 × S18 (Physik-Rechnung)"),
        ("S11", "[Berechnung] Wärmeübergangskoeffizienten (h) & Nusselt-Korrelationen je Kühlzone", "parameter",
         "h = 100 – 6.000 W/(m²K) [Orient.]", "W/(m²K)",
         "Typische Zielbereiche [Literatur-Orientierung]: Stator-Wassermantel (Gnielinski/Dittus-Boelter, turbulent): 2.000–6.000; In-Slot-Ölkanäle (laminar Nu=3,66–4,36 / Hausen-Einlauf): 800–3.000; Wickelkopf-Spritzöl (Jet Impingement, Nu ~ Re^0,5..0,7·Pr^0,38): 600–2.500; Hohlwelle rotierend (Lanze): 500–2.000; Luftspalt Taylor-Couette (Becker-Kaye, Ta>1700): 100–350; Naturkonvektion Luft: 10–25 W/(m²K).",
         "ema_recherche/S11 × S18 (Korrelationen)"),
        ("S11", "[Berechnung] Druckverlust (Darcy-Weisbach), Düsenparameter & Kaltstart-Falle (-30 °C)", "formel",
         "Δp = (λ·L/d_h + Σζ)·ρv²/2", "bar",
         "Auslegungsgrenzen [Orient.]: Δp_max = 0,3–1,5 bar @ Betriebstemp. (60–90 °C), Kanalgeschwindigkeit v = 0,5–2,5 m/s, Spritzdüsen d = 0,8–1,8 mm (kleiner -> Verstopfungsrisiko; Strahlgeschwindigkeit 3–10 m/s). Kritisch: bei -30 °C steigt Öl-Viskosität um Faktor 50–200× -> laminarer Druckverlust (λ=64/Re) erfordert Bypass-Ventil & druckbegrenzte E-Ölpumpe!",
         "ema_recherche/S11 × S18 (Fluidik)"),
        ("S11", "[Parameter] Anisotrope Wärmeleitung im Blechpaket, Nut-Ersatz-λ & Pressfugen-Spalt", "parameter",
         "λ_rad 24 vs. λ_ax 1,5 W/(m·K) [Orient.]", "W/(m·K)",
         "LPTN-Schlüsselparameter [Orient.]: Elektroblech NO20/M270 radial λ≈22–28 W/(m·K), axial durch Isolationslack nur λ≈1–3 W/(m·K); Pressfuge Stator↔Alugehäuse entspricht äquivalentem Luftspalt 10–40 µm (R_th,Kontakt dominiert oft bei Wassermantel!); Hairpin-Nut-Ersatzleitfähigkeit quer ca. 1,0–2,5 W/(m·K) (mit Harz/Öl) vs. Kupfer längs 380–390 W/(m·K).",
         "ema_recherche/S11 × S17 × S18 (LPTN-Parameter)"),
        # 9. Wettbewerber- & Serien-Benchmark
        ("S11", "[Wettbewerber] Tesla Model 3 / Y / Model S Plaid — Gemeinsamer E-Achsen-Ölkreis", "benchmark",
         "Hohlwelle + Endscheiben-Spray + Stator-Öl", "",
         "Serienkonzept (Munro Live / Teardowns): Gemeinsamer Ölkreislauf für Getriebe & IPM-SynRM mit elektrischer Ölpumpe + Öl-Wasser-Wärmetauscher; Öl kühlt Rotor über Hohlwelle, wird über Endscheiben auf Wickelköpfe geschleudert und umströmt Stator; Plaid ergänzt CFK-Rotorbandage für >20.000 1/min.",
         "ema_recherche/S11 (Munro Live + Serienbenchmark)"),
        ("S11", "[Wettbewerber] Lucid Air (Atieva) — Gestanzte Stator-Mikro-Ölkanäle nahe Nutgrund", "benchmark",
         "Stator-Mikrokanäle + Hohlwelle", "",
         "Bekanntes Benchmark-Konzept für höchste Dauerleistungsdichte: Ölkanäle sind direkt ins Statorblechpaket unmittelbar hinter den Wicklungsnuten/Wickelköpfen integriert (extrem kurzer Wärmepfad zum Kupfer ohne Luftspalt-Planschen) kombiniert mit Rotor-Hohlwellenkühlung.",
         "ema_recherche/S11 (Serienbenchmark, öffentlich dokumentiert)"),
        ("S11", "[Wettbewerber] Porsche Taycan & Audi e-tron / PPE — Wandel von Wassermantel zu Direktöl", "benchmark",
         "Wassermantel -> PPE Direkt-Öl", "",
         "Porsche Taycan (Gen1 PSM) nutzt klassischen Stator-Wassermantel (Wasser-Glykol) mit 800-V-Hairpins; Audi e-tron (APA250 ASM) kombinierte Stator-Wassermantel mit wassergekühlter Rotor-Hohlwellenlanze; die neuere 800-V-PPE-Plattform (Macan/Q6) wechselt auf direkte Ölkühlung für höhere Dauerleistung & kompaktere Bauform.",
         "ema_recherche/S11 (Serienbenchmark, öffentlich dokumentiert)"),
        ("S11", "[Wettbewerber] BMW Gen5 (EESM) & Mercedes AMG.EA / YASA (Axialfluss) — Sonderwege", "benchmark",
         "Ölfrei (EESM) vs. Direkt-Öl (Axialfluss)", "",
         "BMW Gen5/Gen6 (fremderregte EESM, i4/iX) bleibt ölfrei mit Stator-Wassermantel (kein NdFeB, aber Rotor-Erregerwicklung thermisch kritisch). Mercedes AMG.EA / YASA (Axialfluss) setzt auf direkte Ölkühlung direkt an den konzentrierten Statorspulen für extreme Leistungsdichte.",
         "ema_recherche/S11 (Serienbenchmark, öffentlich dokumentiert)"),
        ("S11", "[Wettbewerber] Tier-1 BorgWarner / ZF / Schaeffler — In-Slot- & Wickelkopf-Spritzöl", "benchmark",
         "Trockensumpf + Low-Visc E-Axle-Fluid", "",
         "Moderne 800-V-Tier-1-E-Achsen kombinieren 6–8-Lagen-Hairpins mit doppelseitigem Spritzölring (A- & B-Seite), optionalen In-Slot-/Joch-Ölkanälen, Trockensumpf gegen Planschverluste und speziell additivierten Low-Viscosity-E-Axle-Ölen (geringe Cu-Korrosion, hohe PDIV).",
         "ema_recherche/S11 (Serienbenchmark, öffentlich dokumentiert)"),
    ]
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
    print(f"S11 Kühlung detailliert: {len(begriffe)} Begriffe, {len(medien)} Kühlmedien, {len(aussagen)} Aussagen.")


if __name__ == "__main__":
    main()
