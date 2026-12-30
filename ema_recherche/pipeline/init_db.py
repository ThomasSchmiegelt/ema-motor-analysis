#!/usr/bin/env python3
"""Initialisiert artikel.sqlite (FTS5) und wissensgraph.sqlite für ema_recherche.

Erweiterung gegenüber hermes/Recherche:
- Strukturierte Tabelle `maschinen_referenzen` (direkt abfragbar vom EMA-Tool)
- Strukturierte Tabelle `werkstoffe` (Magnete, Elektrobleche, Rotorstähle, Bandagen)
- Strikte Trennung: recherchierte/kuratierte Referenzwerte (niemals Rechen-Ergebnisse).
"""
import json
import os
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ART_DB = os.path.join(ROOT, "artikel.sqlite")
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")


def init_artikel():
    con = sqlite3.connect(ART_DB)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS articles (
            doi TEXT PRIMARY KEY,
            titel TEXT,
            autoren TEXT,
            jahr INTEGER,
            journal TEXT,
            url TEXT,
            pdf_url TEXT,
            zitiert INTEGER,
            anzahl_worte INTEGER,
            abstract TEXT,
            text TEXT
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
            titel, abstract, text, content='articles', content_rowid='rowid'
        );
        CREATE TRIGGER IF NOT EXISTS articles_ai AFTER INSERT ON articles BEGIN
            INSERT INTO articles_fts(rowid, titel, abstract, text)
            VALUES (new.rowid, new.titel, new.abstract, new.text);
        END;
        CREATE TRIGGER IF NOT EXISTS articles_ad AFTER DELETE ON articles BEGIN
            INSERT INTO articles_fts(articles_fts, rowid, titel, abstract, text)
            VALUES('delete', old.rowid, old.titel, old.abstract, old.text);
        END;
        CREATE TRIGGER IF NOT EXISTS articles_au AFTER UPDATE ON articles BEGIN
            INSERT INTO articles_fts(articles_fts, rowid, titel, abstract, text)
            VALUES('delete', old.rowid, old.titel, old.abstract, old.text);
            INSERT INTO articles_fts(rowid, titel, abstract, text)
            VALUES (new.rowid, new.titel, new.abstract, new.text);
        END;
    """)
    con.commit()
    con.close()


def init_wissensgraph():
    con = sqlite3.connect(WG_DB)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS schwerpunkte (
            id TEXT PRIMARY KEY,
            name TEXT,
            frage TEXT,
            prioritaet INTEGER,
            rationale TEXT,
            felder TEXT,
            offene TEXT
        );
        CREATE TABLE IF NOT EXISTS knoten (
            id TEXT PRIMARY KEY,
            typ TEXT,
            label TEXT,
            ref_id TEXT,
            titel TEXT,
            jahr INTEGER,
            meta TEXT
        );
        CREATE TABLE IF NOT EXISTS kanten (
            von TEXT,
            zu TEXT,
            typ TEXT,
            gewicht REAL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_kanten_unique ON kanten(von, zu, typ);
        CREATE TABLE IF NOT EXISTS aussagen (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            schwerpunkt TEXT,
            text TEXT,
            typ TEXT,
            wert TEXT,
            einheit TEXT,
            zitat TEXT,
            quelle_artikel TEXT,
            quelle_patent TEXT,
            verifiziert INTEGER DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS meta (
            name TEXT PRIMARY KEY,
            wert TEXT
        );

        -- NEU für das EMA-Tool: strukturierte Domänen-Tabellen
        CREATE TABLE IF NOT EXISTS maschinen_referenzen (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            hersteller TEXT,
            typ TEXT,              -- pmsm, ipm, synrm, pma_synrm, asm, afm, eesm, outer_rotor
            anordnung TEXT,        -- innenlaeufer, aussenlaeufer, axialfluss
            kuehlung TEXT,
            p_kw REAL,
            t_nm REAL,
            n_max REAL,
            u_dc REAL,
            d_a_mm REAL,
            l_mm REAL,
            polpaare INTEGER,
            nutzahl INTEGER,
            eta_pct REAL,
            masse_kg REAL,
            magnet TEXT,
            quelle TEXT,
            zitat TEXT,
            verifiziert INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS werkstoffe (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kategorie TEXT,        -- magnet, elektroblech, rotorstahl, bandage
            br_t REAL,
            hcj_kam REAL,
            alpha_br REAL,         -- %/K
            beta_hcj REAL,         -- %/K
            t_max_c REAL,
            b_sat_t REAL,
            sigma_y_mpa REAL,
            rho_kgm3 REAL,
            preis_faktor REAL,
            quelle TEXT,
            zitat TEXT,
            verifiziert INTEGER DEFAULT 0
        );
    """)

    # Schwerpunkte, Begriffe & Partner aus wissen/*.json laden
    sp_data = json.load(open(os.path.join(ROOT, "wissen", "schwerpunkte.json"), encoding="utf-8")).get("schwerpunkte", [])
    for sp in sp_data:
        con.execute(
            "INSERT OR REPLACE INTO schwerpunkte VALUES (?,?,?,?,?,?,?)",
            (sp["id"], sp["name"], sp["frage"], sp.get("prioritaet", 2),
             sp.get("rationale", ""), json.dumps(sp.get("felder", []), ensure_ascii=False),
             json.dumps(sp.get("offene", []), ensure_ascii=False)),
        )
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (f"SCH:{sp['id']}", "schwerpunkt", sp["id"], sp["id"], sp["name"], None,
             json.dumps({"frage": sp["frage"]}, ensure_ascii=False)),
        )

    beg_data = json.load(open(os.path.join(ROOT, "wissen", "begriffe.json"), encoding="utf-8")).get("begriffe", [])
    for b in beg_data:
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (b["id"], "begriff", b["label"], b["id"], b["label"], None,
             json.dumps({"syn": b.get("syn", []), "sp": b.get("sp")}, ensure_ascii=False)),
        )
        if b.get("sp"):
            con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (b["id"], f"SCH:{b['sp']}", "gehoert_zu", 1.0))

    part_data = json.load(open(os.path.join(ROOT, "wissen", "partner.json"), encoding="utf-8")).get("partner", [])
    for p in part_data:
        sps_p = list(dict.fromkeys((p.get("sp") or []) + (p.get("sch") or [])))
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (p["id"], "partner", p["name"], p["id"], f"{p['name']} ({p.get('typ', p.get('kategorie',''))})", None,
             json.dumps({"land": p.get("land", p.get("ort", "")), "fokus": p.get("fokus", p.get("rolle", "")),
                         "name_orig": p.get("name_orig", ""), "sp": sps_p, "sch": sps_p}, ensure_ascii=False)),
        )
        for sid in sps_p:
            con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (p["id"], f"SCH:{sid}", "aktiv_in", 0.8))

    # Strukturierte Werkstoff-Basis (strikt aus ema_pipeline/ema_screen + Web-Beleg gekennzeichnet)
    werkstoffe_seed = [
        ("MAT:ndfeb_n42sh", "NdFeB N42SH", "magnet", 1.30, 1590.0, -0.11, -0.55, 150.0, None, None, 7500.0, 1.35, "ema_pipeline.MAGNETS / ema_screen.PREIS_FAKTOR", "Interne Werkzeug-Konstante + typ. Datenblattbereich (Indiz)", 0),
        ("MAT:ndfeb_n42uh", "NdFeB N42UH", "magnet", 1.29, 1990.0, -0.11, -0.55, 180.0, None, None, 7500.0, 1.70, "ema_pipeline.MAGNETS / ema_screen.PREIS_FAKTOR", "Interne Werkzeug-Konstante + typ. Datenblattbereich (Indiz)", 0),
        ("MAT:ndfeb_n35eh", "NdFeB N35EH", "magnet", 1.20, 2387.0, -0.11, -0.55, 200.0, None, None, 7500.0, 2.10, "ema_pipeline.MAGNETS / ema_screen.PREIS_FAKTOR", "Interne Werkzeug-Konstante + typ. Datenblattbereich (Indiz)", 0),
        ("MAT:ferrite_y30", "Ferrit Y30 (SrFe12O19)", "magnet", 0.39, 250.0, -0.19, 0.35, 250.0, None, None, 4900.0, 0.25, "ema_pipeline.MAGNETS + Entmagnetisierungs-Recherche", "Positiver beta_Hcj: Kälterisiko bei -40 °C!", 0),
        ("MAT:smco_28", "Sm2Co17 (SmCo)", "magnet", 1.07, 1500.0, -0.035, -0.25, 300.0, None, None, 8400.0, 4.50, "Literatur-Orientierungswert (Indiz, vor Einsatz belegen)", "Geringer Temperaturkoeffizient, hohe T_max, teuer", 0),
        ("MAT:m270_35a", "Elektroblech M270-35A", "elektroblech", None, None, None, None, None, 1.70, 340.0, 7650.0, 1.00, "ema_pipeline.LAMINATES / DIN EN 10106", "Standard-Traktionsblech 0,35 mm (2,7 W/kg)", 1),
        ("MAT:m250_35a", "Elektroblech M250-35A", "elektroblech", None, None, None, None, None, 1.65, 350.0, 7600.0, 1.15, "ema_pipeline.LAMINATES / DIN EN 10106", "Verlustarmes 0,35-mm-Blech (2,5 W/kg)", 1),
        ("MAT:steel_42crmo4", "Vergütungsstahl 42CrMo4", "rotorstahl", None, None, None, None, None, None, 900.0, 7850.0, 1.20, "ema_pipeline / EN ISO 683-2 (Orientierung)", "Pflichtoption bei rpm_burst >= 16.000 1/min im EMA-Tool", 0),
    ]
    for row in werkstoffe_seed:
        con.execute("INSERT OR REPLACE INTO werkstoffe VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
        mid, name, kat = row[0], row[1], row[2]
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (mid, "werkstoff", name, mid, name, None,
             json.dumps({"kategorie": kat, "br_t": row[3], "t_max_c": row[7], "b_sat_t": row[8], "sigma_y_mpa": row[9], "preis_faktor": row[11]}, ensure_ascii=False)),
        )
        sp_target = "S08" if kat == "magnet" else "S09"
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (mid, f"SCH:{sp_target}", "gehoert_zu", 1.0))

    con.execute("INSERT OR REPLACE INTO meta VALUES ('erstellt', ?)", (datetime.now().isoformat(timespec="seconds"),))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', '2.0-ema')",)
    con.commit()
    con.close()
    print(f"DBs initialisiert:\n  {ART_DB}\n  {WG_DB}")


if __name__ == "__main__":
    init_artikel()
    init_wissensgraph()
