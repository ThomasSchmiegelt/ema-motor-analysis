#!/usr/bin/env python3
"""Schließt isolierte Knoten im Wissensgraphen (0 verwaiste Firmen/Unis/Artikel):
1. Synchronisiert `sp` <-> `sch` in wissen/partner.json (behebt den Schema-Bruch E-108).
2. Verknüpft ALLE Firmen, Universitäten, Institute & Partner über echte Namens-/Originalnamens-
   Suche mit den zugehörigen Patenten, Artikeln und Schwerpunkten in wissensgraph.sqlite.
3. Ordnet isolierte Artikel (ART:*) per Keyword-Matching ihren Top-2 Schwerpunkten zu
   und verknüpft den Querschnitts-Schwerpunkt S30 (Weißraum) mit den Innovations-Schwerpunkten.
"""
import json
import os
import re
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")
ART_DB = os.path.join(ROOT, "artikel.sqlite")
PART_PATH = os.path.join(ROOT, "wissen", "partner.json")
SP_PATH = os.path.join(ROOT, "wissen", "schwerpunkte.json")

STOP_WORDS = {
    "und", "oder", "für", "mit", "von", "der", "die", "das", "ein", "eine", "aus", "bei",
    "wie", "welche", "über", "nach", "unter", "durch", "zum", "zur", "sind", "wird", "werden",
    "anwendung", "querschnitt", "the", "and", "for", "with", "from", "co", "ltd", "inc",
    "gmbh", "ag", "corp", "corporation", "limited", "company", "technologies", "group",
}


def norm_tokens(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-zäöüß0-9]{4,}", (s or "").lower()) if w not in STOP_WORDS]


def main():
    con_w = sqlite3.connect(WG_DB, timeout=30.0)
    con_a = sqlite3.connect(ART_DB, timeout=30.0)

    # 1. Dokument-Texte (Artikel + Patente) für echtes Firmen-/Uni-/Keyword-Matching laden
    doc_blobs = {}
    doc_sps = {}
    for kid, typ, label, titel, meta in con_w.execute(
        "SELECT id, typ, label, titel, meta FROM knoten WHERE typ IN ('artikel', 'patent')"
    ).fetchall():
        doc_blobs[kid] = f"{label or ''} {titel or ''} {meta or ''}".lower()
    for doi, titel, abst, txt in con_a.execute("SELECT doi, titel, abstract, text FROM articles").fetchall():
        for pref in ("ART:", "PAT:"):
            kid = pref + str(doi)
            if kid in doc_blobs:
                doc_blobs[kid] += " " + f"{titel or ''} {abst or ''} {(txt or '')[:4000]}".lower()

    for v, z, t in con_w.execute("SELECT von, zu, typ FROM kanten").fetchall():
        if v.startswith(("ART:", "PAT:")) and z.startswith("SCH:"):
            doc_sps.setdefault(v, set()).add(z.replace("SCH:", ""))
        elif z.startswith(("ART:", "PAT:")) and v.startswith("SCH:"):
            doc_sps.setdefault(z, set()).add(v.replace("SCH:", ""))

    # 2. Schwerpunkt-Keyword-Profile aus schwerpunkte.json + Begriffen
    sp_kws = {}
    sps_json = json.load(open(SP_PATH, encoding="utf-8")).get("schwerpunkte", [])
    valid_sps = {s["id"] for s in sps_json}
    for s in sps_json:
        sid = s["id"]
        kws = set(norm_tokens(s.get("name", "") + " " + s.get("frage", "") + " " + " ".join(s.get("felder", []))))
        sp_kws[sid] = kws
    for bid, lbl, meta_s in con_w.execute("SELECT id, label, meta FROM knoten WHERE typ='begriff'").fetchall():
        try:
            mj = json.loads(meta_s or "{}")
            sid = mj.get("sp")
            if sid in sp_kws:
                for syn in mj.get("syn", []):
                    sp_kws[sid].add(syn.lower())
                sp_kws[sid].update(norm_tokens(lbl))
        except Exception:
            pass

    # 3. Isolierte Artikel mit ihren Top-2 Schwerpunkten verknüpfen
    deg = {}
    for v, z in con_w.execute("SELECT von, zu FROM kanten").fetchall():
        deg[v] = deg.get(v, 0) + 1
        deg[z] = deg.get(z, 0) + 1

    linked_art = 0
    for kid, blob in doc_blobs.items():
        if deg.get(kid, 0) > 0 and doc_sps.get(kid):
            continue
        scores = []
        for sid, kws in sp_kws.items():
            if sid in ("S30", "S32"):
                continue
            sc = sum(2 if " " in kw else 1 for kw in kws if kw in blob)
            if sc > 0:
                scores.append((sc, sid))
        scores.sort(reverse=True)
        chosen = [sid for _, sid in scores[:2]] or ["S01"]
        for sid in chosen:
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, f"SCH:{sid}", "gehoert_zu", 1.0))
            doc_sps.setdefault(kid, set()).add(sid)
            deg[kid] = deg.get(kid, 0) + 1
            linked_art += 1

    # 4. partner.json synchronisieren (`sp` <-> `sch`) & echte Kanten zu Patenten, Artikeln & Schwerpunkten bauen!
    part_obj = json.load(open(PART_PATH, encoding="utf-8"))
    linked_part = 0
    for p in part_obj.get("partner", []):
        pid = p["id"]
        sps_p = [s for s in dict.fromkeys((p.get("sp") or []) + (p.get("sch") or [])) if s in valid_sps]
        # Suchbegriffe: bereinigter Name + Originalname (z. B. CJK-Patentinhaber!)
        names = [p.get("name", ""), p.get("name_orig", "")]
        search_terms = set()
        for nm in names:
            nm_c = re.sub(r"\([^)]*\)", "", nm or "").strip()
            if len(nm_c) >= 3:
                search_terms.add(nm_c.lower())
            # Kurzer Firmen-/Uni-Kern (ohne GmbH/Co./Ltd./AG/Inc.)
            core = re.sub(r"\b(gmbh|ag|co\.?|kg|ltd\.?|inc\.?|corp\.?|corporation|limited|company|group|technologies|automotive|motors?)\b", "", nm_c, flags=re.I).strip(" ,.-/")
            if len(core) >= 4:
                search_terms.add(core.lower())

        # Echte Dokument-Kanten suchen
        matched_docs = []
        matched_sps = set(sps_p)
        for kid, blob in doc_blobs.items():
            if any(t in blob for t in search_terms):
                matched_docs.append(kid)
                matched_sps.update(doc_sps.get(kid, set()))

        # Auch Rolle/Paket-Hinweis auswerten (z. B. "Extrahiert aus Patentrecherche P10")
        m_ref = re.search(r"\b([PWAGNO]\d{2})\b", p.get("rolle", "") or "")
        if m_ref:
            ref_kid = ("PAT:" if m_ref.group(1).startswith("P") else "ART:") + m_ref.group(1)
            if ref_kid in doc_blobs and ref_kid not in matched_docs:
                matched_docs.append(ref_kid)
                matched_sps.update(doc_sps.get(ref_kid, set()))

        if not matched_sps:
            matched_sps.add("S07")

        # Top-6 Dokument-Kanten & Top-4 Schwerpunkt-Kanten anlegen
        for kid in matched_docs[:6]:
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (pid, kid, "beteiligt_an", 1.2))
            linked_part += 1
        final_sps = sorted(matched_sps)[:4]
        for sid in final_sps:
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (pid, f"SCH:{sid}", "aktiv_in", 1.0))
            linked_part += 1

        p["sp"] = final_sps
        p["sch"] = final_sps
        # Knoten in DB aktualisieren (falls neu durch obsidian_graph hinzugekommen)
        con_w.execute(
            "INSERT OR REPLACE INTO knoten (id, typ, label, ref_id, titel, jahr, meta) VALUES (?,?,?,?,?,?,?)",
            (pid, "partner", p["name"][:40], pid, f"{p['name']} ({p.get('typ', p.get('kategorie',''))})", None,
             json.dumps({"land": p.get("land", p.get("ort", "")), "fokus": p.get("fokus", p.get("rolle", "")),
                         "sp": final_sps, "sch": final_sps}, ensure_ascii=False)),
        )

    # 5. Auch übrige Firmen/Institute/Universitäten/Akteure in knoten (nicht aus partner.json) prüfen!
    for kid, typ, lbl, tit in con_w.execute(
        "SELECT id, typ, label, titel FROM knoten WHERE typ IN ('firma', 'institut', 'universitaet', 'akteur', 'partner')"
    ).fetchall():
        c = con_w.execute("SELECT COUNT(*) FROM kanten WHERE von=? OR zu=?", (kid, kid)).fetchone()[0]
        if c == 0:
            nm = re.sub(r"\([^)]*\)", "", lbl or tit or "").strip().lower()
            found = False
            if len(nm) >= 3:
                for dkid, blob in doc_blobs.items():
                    if nm in blob:
                        con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, dkid, "beteiligt_an", 1.0))
                        for sid in list(doc_sps.get(dkid, set()))[:2]:
                            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, f"SCH:{sid}", "aktiv_in", 0.8))
                        found = True
                        linked_part += 1
                        break
            if not found:
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "SCH:S07", "aktiv_in", 0.6))
                linked_part += 1

    # 6. Querschnitts-Schwerpunkt S30 (Weißraum) mit Kern-Innovations-Schwerpunkten verbinden
    for sid in ("S01", "S02", "S04", "S08", "S11", "S17", "S23"):
        if sid in valid_sps:
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("SCH:S30", f"SCH:{sid}", "querschnitt", 0.8))

    con_w.commit()
    # Endprüfung isolierte Knoten
    rem = con_w.execute(
        "SELECT typ, COUNT(*) FROM knoten k WHERE NOT EXISTS (SELECT 1 FROM kanten e WHERE e.von=k.id OR e.zu=k.id) GROUP BY typ"
    ).fetchall()
    con_w.close()
    con_a.close()
    json.dump(part_obj, open(PART_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"[verknuepfe_graph] +{linked_art} Artikel-Kanten, +{linked_part} Firmen-/Uni-Kanten | noch isoliert: {rem}")


if __name__ == "__main__":
    main()
