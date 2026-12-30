#!/usr/bin/env python3
"""Ergänzt Schwerpunkt S19 (Wälzlager & Dichtungen nach ISO 15 / DIN 3760) in ema_recherche:
- SKF ISO 15 Hauptabmessungen (6012, 6212, 6312 für d=60 mm) inkl. C, C0, Referenz-/Grenzdrehzahl
- Umfangsgeschwindigkeits- & EDM-Lagerstrom-Analyse für 20.000 1/min
- Dichtungen: DIN 3760 FKM vs. PTFE vs. berührungslose Labyrinth-/EV-Hochdrehzahldichtung
- Vernetzung mit S12 (Hochdrehzahl-Mechanik), S11 (Ölkühlung), S14 (800 V SiC), S32 (eigene Läufe).
"""
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")


def main():
    con = sqlite3.connect(WG_DB)

    sp = {
        "id": "S19",
        "name": "Wälzlager & Dichtungen (ISO 15 / DIN 3760)",
        "frage": "Welche ISO-15-Lagerreihen (60xx/62xx/63xx), Hybrid-Keramiklager (Si3N4/INSOCOAT) und Hochdrehzahl-Dichtungen (DIN 3760 FKM vs. PTFE vs. Labyrinth) tragen 20.000 1/min und 800-V-SiC-Lagerströme?",
        "prioritaet": 1,
        "rationale": "Bei d=60 mm × 20.000 1/min beträgt die Umfangsgeschwindigkeit 62,8 m/s — Standard-6012/6212/6312 und Standard-RWDR sind massiv überdreht!",
        "felder": ["Lager", "Dichtung", "ISO 15", "DIN 3760", "EDM"],
        "offene": [
            "Lagersitz auf d=35–40 mm absetzen für 20k-rpm-Hybridlager",
            "PTFE- vs. PSW-Elastomer-Dichtung (Stefa HiSpin) vs. Labyrinth",
            "Lagerlebensdauer L10h (ISO 281) im WLTP-Lastkollektiv",
        ],
    }
    con.execute(
        "INSERT OR REPLACE INTO schwerpunkte VALUES (?,?,?,?,?,?,?)",
        (sp["id"], sp["name"], sp["frage"], sp["prioritaet"], sp["rationale"],
         json.dumps(sp["felder"], ensure_ascii=False), json.dumps(sp["offene"], ensure_ascii=False)),
    )
    con.execute(
        "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
        ("SCH:S19", "schwerpunkt", "S19", "S19", sp["name"], None,
         json.dumps({"frage": sp["frage"]}, ensure_ascii=False)),
    )

    begriffe = [
        ("BEG:ISO15_Lager", "ISO 15 / Rillenkugellager", ["iso 15", "6012", "6212", "6312", "boundary dimensions", "hauptabmessungen", "skf", "schaeffler", "grenzdrehzahl"]),
        ("BEG:Hybridlager", "Hybrid-Keramik / INSOCOAT", ["hybrid bearing", "si3n4", "ceramic ball", "insocoat", "stromisoliert", "edm", "lagerstrom"]),
        ("BEG:DIN3760", "RWDR / DIN 3760 / PTFE", ["din 3760", "rwdr", "radial shaft seal", "fkm", "ptfe", "hispin", "labyrinth", "umfangsgeschwindigkeit"]),
    ]
    for bid, lbl, syn in begriffe:
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (bid, "begriff", lbl, bid, lbl, None, json.dumps({"syn": syn, "sp": "S19"}, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (bid, "SCH:S19", "gehoert_zu", 1.0))

    # Partner SKF
    con.execute(
        "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
        ("PAR:SKF", "partner", "SKF", "PAR:SKF", "SKF (Wälzlager, Hybrid-Keramik, Dichtungen, SE)", 1907,
         json.dumps({"land": "SE", "fokus": "ISO 15 Wälzlager, E-Axle Hybridlager (Si3N4), INSOCOAT, Hochdrehzahldichtungen",
                     "url": "https://www.skf.com/de/products/rolling-bearings/principles-of-rolling-bearing-selection/general-bearing-knowledge/bearing-basics/standardized-boundary-dimensions",
                     "sp": ["S19", "S12"]}, ensure_ascii=False)),
    )
    con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("PAR:SKF", "SCH:S19", "referenz", 1.0))
    for target in ("SCH:S12", "SCH:S11", "SCH:S14", "SCH:S32"):
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("SCH:S19", target, "verbindet", 0.9))

    # Strukturierte Lager-/Dichtungs-Aussagen (belegte SKF-ISO-15- & DIN-3760-Werte)
    aussagen = [
        ("S19", "[SKF ISO 15] Rillenkugellager 6012 (d=60 mm, extra leicht)", "kennwert",
         "60×95×18 mm | C=30,7 kN | n_lim=9.500 1/min", "mm/kN/rpm",
         "SKF 6012: d=60 mm, D=95 mm, B=18 mm, C=30.7 kN, C0=23.2 kN, reference speed 15,000 r/min, limiting speed 9,500 r/min (open version).",
         "https://www.skf.com (Web-Suche 2026-12-30)"),
        ("S19", "[SKF ISO 15] Rillenkugellager 6212 (d=60 mm, leicht)", "kennwert",
         "60×110×22 mm | C=55,3 kN | n_lim=8.000 1/min", "mm/kN/rpm",
         "SKF 6212: d=60 mm, D=110 mm, B=22 mm, C=55.3 kN, C0=36.0 kN, reference speed 13,000 r/min, limiting speed 8,000 r/min (open version).",
         "https://www.skf.com (Web-Suche 2026-12-30)"),
        ("S19", "[SKF ISO 15] Rillenkugellager 6312 (d=60 mm, mittel)", "kennwert",
         "60×130×31 mm | C=85,2 kN | n_lim=7.000 1/min", "mm/kN/rpm",
         "SKF 6312: d=60 mm, D=130 mm, B=31 mm, C=85.2 kN, C0=52.0 kN, reference speed 11,000 r/min, limiting speed 7,000 r/min (open version).",
         "https://www.skf.com (Web-Suche 2026-12-30)"),
        ("S19", "[Auslegungsbefund 20261230_113128] d=60 mm @ 20.000 1/min = 62,8 m/s", "befund_ema",
         "62,8 m/s (Standard-RWDR 12–15 m/s!)", "m/s",
         "v = pi * 0.06 m * 20000 / 60 = 62.8 m/s. Weder offene Standard-6012/6212/6312 (n_lim 7.000–9.500 1/min) noch Standard-DIN-3760-FKM-Dichtungen (12–15 m/s) genügen. Lösung: Lagersitz absetzen auf d=35–40 mm + Hybrid-Keramiklager (Si3N4) + PTFE-/PSW-Dichtung (Stefa HiSpin EV40) oder Labyrinth.",
         "Berechnung + DIN 3760 / Trelleborg / SKF (Web-Suche 2026-12-30)"),
        ("S19", "[DIN 3760] FKM vs. PTFE bei Hochdrehzahl-E-Motoren", "vergleich",
         "FKM 12–15 m/s | PTFE 30–35+ m/s (Ra 0,2–0,8 µm, >55 HRC)", "m/s",
         "Standard DIN 3760 FKM: typ. 12–15 m/s (max ~25 m/s). Filled PTFE: 30–35 m/s (Spezial bis 50+ m/s), benötigt aber gehärtete Gegenlauffläche (>55 HRC, Ra=0.2–0.8 µm drallfrei geschliffen).",
         "DIN 3760 / Web-Suche 2026-12-30"),
    ]
    for sp_id, text, typ, wert, einh, zitat, qart in aussagen:
        if not con.execute("SELECT 1 FROM aussagen WHERE text=?", (text,)).fetchone():
            con.execute(
                "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (sp_id, text, typ, wert, einh, zitat, qart, None, 1),
            )

    # ISO-15-Lager als kompakte Knoten im Graphen
    for code, lbl, meta in [
        ("LAG:6012", "6012 (60×95×18)", {"d_mm": 60, "D_mm": 95, "B_mm": 18, "C_kN": 30.7, "n_lim": 9500}),
        ("LAG:6212", "6212 (60×110×22)", {"d_mm": 60, "D_mm": 110, "B_mm": 22, "C_kN": 55.3, "n_lim": 8000}),
        ("LAG:6312", "6312 (60×130×31)", {"d_mm": 60, "D_mm": 130, "B_mm": 31, "C_kN": 85.2, "n_lim": 7000}),
        ("DIC:PTFE_HS", "PTFE-HD-Dichtung", {"v_max_ms": 35, "norm": "DIN 3760 Hüllmaß"}),
        ("DIC:FKM_STD", "FKM-RWDR (DIN 3760)", {"v_max_ms": 15, "norm": "DIN 3760"}),
    ]:
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (code, "werkstoff", lbl, code, lbl, None, json.dumps(meta, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (code, "SCH:S19", "gehoert_zu", 1.0))
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (code, "PAR:SKF", "referenz", 0.7))

    con.commit()
    con.close()
    print("S19 Wälzlager & Dichtungen angelegt: 3 Begriffe, PAR:SKF, 5 Lager/Dichtungs-Knoten, 5 Aussagen.")


if __name__ == "__main__":
    main()
