#!/usr/bin/env python3
"""Ergänzt gezielt den Fokus-Schwerpunkt S17 (Blechpakete, Statornuten & Magnettaschen):
- Schwerpunkt S17 + Fachbegriffe (Backlack, Stanzkantenschädigung, Nutschlitz, Taschenradius/Steg)
- Zusätzliche Elektroblech- & CoFe-Orientierungswerte in `werkstoffe` (verifiziert=0, ehrlich markiert!)
- Kuratierte Aussagen direkt aus dem eigenen RAG-Dossier `RAG:1a2bbee18c4` (Gestaltung von Magnettaschen & Statornuten)
"""
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")


def main():
    con = sqlite3.connect(WG_DB)

    # 1. Schwerpunkt S17
    sp = {
        "id": "S17",
        "name": "Blechpakete, Statornuten & Magnettaschen",
        "frage": "Wie beeinflussen Blechdicke, Stanz-/Laserkante, Paketierung (Backlack vs. Stanzpaketieren), Nutform (Hairpin vs. Runddraht, b0, Zahnlippe) sowie Magnettaschen (Steg, Kerbradius, Fügespalt, Flussbarrieren) Verluste, Festigkeit und Rastmoment?",
        "prioritaet": 1,
        "rationale": "Zentraler Gestaltungshebel für Sättigung, Berstfestigkeit, Kupferfüllfaktor, AC-Verluste und NVH im EMA-Tool.",
        "felder": ["Blech", "Statornut", "Magnettasche", "Fertigung"],
        "offene": [
            "Schnittkanten-Abminderungsfaktor für schmale Zähne im 2D-Solver",
            "Verrundungsradien in Magnettaschen (CAD aktuell scharfkantig)",
            "Backlack vs. Stanzpaketieren bei 20.000 1/min",
        ],
    }
    con.execute(
        "INSERT OR REPLACE INTO schwerpunkte VALUES (?,?,?,?,?,?,?)",
        (sp["id"], sp["name"], sp["frage"], sp["prioritaet"], sp["rationale"],
         json.dumps(sp["felder"], ensure_ascii=False), json.dumps(sp["offene"], ensure_ascii=False)),
    )
    con.execute(
        "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
        ("SCH:S17", "schwerpunkt", "S17", "S17", sp["name"], None,
         json.dumps({"frage": sp["frage"]}, ensure_ascii=False)),
    )

    # 2. Neue Fachbegriffe
    begriffe = [
        ("BEG:Magnettasche", "Magnettasche / Steg / Radius", ["magnet pocket", "magnettasche", "fillet radius", "kerbradius", "außensteg", "mittelsteg", "fügespalt"]),
        ("BEG:Statornut", "Statornut / Nutschlitz b0", ["stator slot", "statornut", "slot opening", "nutschlitz", "zahnlippe", "nutverschlusskeil", "parallelzahn"]),
        ("BEG:Backlack", "Backlack / Paketierung", ["backlack", "bonding varnish", "interlocking", "stanzpaketieren", "laserschweißen", "cutting edge", "schnittkante"]),
    ]
    for bid, lbl, syn in begriffe:
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (bid, "begriff", lbl, bid, lbl, None, json.dumps({"syn": syn, "sp": "S17"}, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (bid, "SCH:S17", "gehoert_zu", 1.0))

    # Bestehende Knoten mit S17 vernetzen
    for existing in ("BEG:V_IPM", "BEG:Elektroblech", "BEG:Hairpin", "ART:RAG:1a2bbee18c4", "MAT:m270_35a", "MAT:m250_35a"):
        if con.execute("SELECT 1 FROM knoten WHERE id=?", (existing,)).fetchone():
            con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (existing, "SCH:S17", "relevant_fuer", 0.9))

    # 3. Zusätzliche Elektroblech- & Bandagen-Orientierungswerte (verifiziert=0 -> ehrlich als Orientierung!)
    # Werte als typ. Norm-/Literatur-Orientierung; vor Serienauslegung gegen IEC 60404-8-4 / Herstellerzeugnis prüfen!
    mats = [
        ("MAT:m235_35a", "Elektroblech M235-35A (0,35 mm)", "elektroblech", None, None, None, None, None, 1.70, 450.0, 7600.0, 1.25,
         "IEC 60404-8-4 (Orientierung)", "Typ. Kernverlust ~2,35 W/kg @ 1,5 T/50 Hz (Orientierungswert, gegen Herstellerdatenblatt prüfen).", 0),
        ("MAT:no20", "Elektroblech NO20 (0,20 mm)", "elektroblech", None, None, None, None, None, 1.65, 480.0, 7650.0, 1.60,
         "IEC 60404-8-4 (Orientierung)", "Dünnblech für Hochdrehzahl-E-Maschinen (>1 kHz), deutlich geringere Wirbelstromverluste als 0,35 mm.", 0),
        ("MAT:no27", "Elektroblech NO27 (0,27 mm)", "elektroblech", None, None, None, None, None, 1.68, 460.0, 7650.0, 1.35,
         "IEC 60404-8-4 (Orientierung)", "Kompromiss aus Verlusten, Kosten und Stanzbarkeit für Traktionsmotoren.", 0),
        ("MAT:no30", "Elektroblech NO30 (0,30 mm)", "elektroblech", None, None, None, None, None, 1.68, 450.0, 7650.0, 1.20,
         "IEC 60404-8-4 (Orientierung)", "Weit verbreitetes Traktions-Elektroblech 0,30 mm.", 0),
        ("MAT:cofe_hiperco50", "CoFe / Hiperco 50 (Orientierung)", "elektroblech", None, None, None, None, None, 2.35, 400.0, 8120.0, 8.00,
         "Literatur-Orientierungswert (Indiz)", "Extrem hohe Sättigung (~2,35 T) für Luftfahrt/Motorsport; sehr teuer & Co-Lieferkette.", 0),
        ("MAT:cfk_sleeve", "CFK-Rotorbandage (Orientierung)", "bandage", None, None, None, None, 180.0, None, 1800.0, 1550.0, 4.00,
         "Literatur-Orientierungswert (Indiz)", "Hohe Umfangsfestigkeit für >20.000 1/min; erhöht effektiven magnetischen Luftspalt!", 0),
    ]
    for row in mats:
        con.execute("INSERT OR REPLACE INTO werkstoffe VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
        mid, name, kat = row[0], row[1], row[2]
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (mid, "werkstoff", name[:34], mid, name, None,
             json.dumps({"kategorie": kat, "b_sat_t": row[8], "sigma_y_mpa": row[9], "preis_faktor": row[11]}, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (mid, "SCH:S17", "gehoert_zu", 0.9))
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (mid, "SCH:S09", "gehoert_zu", 0.9))

    # 4. Zentrale Praxis-Aussagen aus RAG:1a2bbee18c4 (mit Soll-Ist-Abgleich zum EMA-Tool!)
    aussagen = [
        ("S17", "[RAG:1a2bbee18c4] Kupferfüllfaktor Runddraht vs. Hairpin", "vergleich",
         "35-45% vs. 60-75%+", "",
         "Runddraht: Trapezförmige Nut / paralleler Zahn, halbgeschlossene Nutöffnung, k_cu 35-45 %. Hairpin: parallelflankige Nut, offen/minimal halbgeschlossen, k_cu 60-75 %+.",
         "RAG:1a2bbee18c4"),
        ("S17", "[RAG:1a2bbee18c4] Paketierverfahren: Backlack vs. Stanzpaketieren vs. Laserschweißen", "fertigung",
         "Backlack = beste Dämpfung & min. magn. Schädigung", "",
         "Stanzpaketieren: günstig/Großserie. Backlack: minimale magnetische Schädigung, beste Dämpfung. Laserschweißen: hohe Festigkeit, aber Schweißnaht erzeugt Wirbelstrombrücken.",
         "RAG:1a2bbee18c4"),
        ("S17", "[RAG:1a2bbee18c4] Soll-Ist-Lücke EMA-Tool: Kerbradius in Magnettaschen", "befund_ema",
         "Rechtecktasche ohne Radius in ema_freecad.py", "",
         "ema_freecad.py schneidet aktuell scharfkantige Rechtecktaschen (tol = 0.4 mm); Verrundungsradien für reale Kerbwirkung (K_t) noch offen.",
         "RAG:1a2bbee18c4"),
        ("S17", "[RAG:1a2bbee18c4] Soll-Ist-Lücke EMA-Tool: Schnittkantenschädigung", "befund_ema",
         "kein Randzonen-Abminderungsfaktor", "",
         "Standard-Blechdaten (ema_materials) ohne Randzonen-Abminderungsfaktor für Stanzen/Laserschneiden bei schmalen Zähnen.",
         "RAG:1a2bbee18c4"),
        ("S17", "[RAG:1a2bbee18c4] Außensteg-Basiswert im EMA-Tool", "parameter",
         "1.3", "mm",
         "ema_topology.py nutzt BRIDGE_MM = 1.3 mm und pocketMode='wand' (Layouttor in ema_rotorcheck.py).",
         "RAG:1a2bbee18c4"),
    ]
    for sp_id, text, typ, wert, einh, zitat, qart in aussagen:
        if not con.execute("SELECT 1 FROM aussagen WHERE text=?", (text,)).fetchone():
            con.execute(
                "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (sp_id, text, typ, wert, einh, zitat, qart, None, 1),
            )

    con.commit()
    con.close()
    print(f"S17 ergänzt: {len(begriffe)} Begriffe, {len(mats)} Werkstoffe, {len(aussagen)} Aussagen.")


if __name__ == "__main__":
    main()
