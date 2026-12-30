#!/usr/bin/env python3
"""Generischer Builder: liest forschung/ergebnis/*.md, forschung/recherche_ablage/,
wissen/schwerpunkte.json & wissen/begriffe.json und befüllt artikel.sqlite,
wissensgraph.sqlite, wissen/partner.json sowie den Obsidian-Vault.
"""
import difflib
import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORSCH = os.path.join(ROOT, "forschung")
ERG_DIR = os.path.join(FORSCH, "ergebnis")
OBS_DIR = os.path.join(ROOT, "obsidian")


def slug(s: str) -> str:
    v = re.sub(r"[^A-Za-z0-9äöüÄÖÜß_-]+", "_", s.strip()).strip("_")[:50]
    if len(v) < 3:
        v = "id_" + hashlib.sha1(s.encode("utf-8")).hexdigest()[:10]
    return v


def _norm_term(s: str) -> str:
    s = (s or "").lower().strip()
    s = re.sub(r"[^a-z0-9äöüß]+", " ", s).strip()
    return s


def _begriff_tokens(b: dict) -> tuple:
    phrases = set()
    tokens = set()
    for raw in [b.get("label", "")] + list(b.get("syn", [])):
        nt = _norm_term(raw)
        if len(nt) >= 3:
            phrases.add(nt)
            for tok in nt.split():
                if len(tok) >= 4:
                    tokens.add(tok)
    return phrases, tokens


def kopple_aehnliche_begriffe(beg_data: list, con_w: sqlite3.Connection) -> int:
    """Entfernt direkte Begriff-zu-Begriff-Kanten ('aehnlich'), um Klumpenbildung im Graphen zu vermeiden."""
    con_w.execute("DELETE FROM kanten WHERE typ='aehnlich'")
    return 0


def aktualisiere_verlauf(dateien: list, urls: set, patente: set):
    """Merkt sich alle bereits verarbeiteten Dateien, URLs und Patent-IDs gegen Doppelsuchen."""
    vpath = os.path.join(ROOT, "wissen", "gesucht_verlauf.json")
    data = {"queries": {}, "urls": {}, "patente": {}, "dateien": {}, "einzel_verarbeitet": {}}
    if os.path.exists(vpath):
        try:
            loaded = json.load(open(vpath, encoding="utf-8"))
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if isinstance(v, dict):
                        data.setdefault(k, {}).update(v)
                    else:
                        data[k] = v
        except Exception:
            pass
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    for d in dateien:
        data["dateien"].setdefault(d, now)
    for u in urls:
        data["urls"].setdefault(u, now)
    for p in patente:
        data["patente"].setdefault(p, now)
    json.dump(data, open(vpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


def main():
    sp_data = json.load(open(os.path.join(ROOT, "wissen", "schwerpunkte.json"), encoding="utf-8")).get("schwerpunkte", [])
    beg_data = json.load(open(os.path.join(ROOT, "wissen", "begriffe.json"), encoding="utf-8")).get("begriffe", [])
    part_path = os.path.join(ROOT, "wissen", "partner.json")
    part_obj = json.load(open(part_path, encoding="utf-8"))
    part_names = {p["name"].lower().strip() for p in part_obj.get("partner", [])}
    part_ids = {p["id"] for p in part_obj.get("partner", [])}

    con_a = sqlite3.connect(os.path.join(ROOT, "artikel.sqlite"), timeout=30.0)
    con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
    con_w.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_kanten_unique ON kanten(von, zu, typ)")

    # 1. Schwerpunkte & Begriffe in wissensgraph.sqlite
    for sp in sp_data:
        con_w.execute(
            "INSERT OR REPLACE INTO schwerpunkte VALUES (?,?,?,?,?,?,?)",
            (sp["id"], sp["name"], sp.get("frage", ""), sp.get("prioritaet", 2),
             sp.get("rationale", ""), ",".join(sp.get("felder", [])),
             json.dumps(sp.get("offene_fragen", []), ensure_ascii=False)),
        )
        con_w.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            ("SCH:" + sp["id"], "schwerpunkt", sp["id"], sp["id"], sp["name"], None, json.dumps(sp, ensure_ascii=False)),
        )

    for b in beg_data:
        con_w.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            ("BEG:" + b["id"], "begriff", b["label"], b["id"], b["label"], None,
             json.dumps({"synonyme": b.get("syn", [])}, ensure_ascii=False)),
        )
        for sp_id in b.get("sch", b.get("sp", [])):
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("SCH:" + sp_id, "BEG:" + b["id"], "enthält", 1.5))

    # 2. Ergebnisse (W*, P*, A*, G*, N*, O*) parsen
    n_erg = 0
    seen_dateien, seen_urls, seen_patente = [], set(), set()
    if os.path.exists(ERG_DIR):
        for fn in sorted(os.listdir(ERG_DIR)):
            if not fn.endswith(".md") or fn.endswith(".pruefung.txt"):
                continue
            nr = fn[:-3]
            seen_dateien.append(fn)
            txt = open(os.path.join(ERG_DIR, fn), encoding="utf-8", errors="replace").read()
            seen_urls.update(re.findall(r"https?://[^\s)\]>\"']+", txt))
            seen_patente.update(re.findall(r"\b(?:US|EP|WO|CN|DE|JP|KR)\d{5,}[A-Z]\d?\b", txt))
            typ = "patent" if nr.startswith("P") else "artikel"
            kid = ("PAT:" if typ == "patent" else "ART:") + nr

            # In artikel.sqlite als Synthese-Quelle ablegen
            con_a.execute(
                "INSERT OR REPLACE INTO articles VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (nr, f"PI-Analyse {nr}", "PI (lokal)", 2026, "PI-Tiefenrecherche", "", "", 0, len(txt.split()), txt[:500], txt),
            )
            con_w.execute(
                "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
                (kid, typ, nr, nr, f"PI-Analyse {nr}", 2026, json.dumps({"journal": "PI-Tiefenrecherche", "abstract": txt[:400]}, ensure_ascii=False)),
            )

            # Begriffe matchen (Synonyme + Label)
            tl = txt.lower()
            sp_scores = {}
            for b in beg_data:
                terms = [s.lower() for s in ([b.get("label", "")] + list(b.get("syn", []))) if s and len(s.strip()) >= 3]
                hits = sum(tl.count(s) for s in set(terms))
                if hits > 0:
                    con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "BEG:" + b["id"], "begriff", float(min(hits, 20))))
                    for sp_id in b.get("sch", b.get("sp", [])):
                        con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "SCH:" + sp_id, "thematisiert", float(min(hits, 10))))
                        sp_scores[sp_id] = sp_scores.get(sp_id, 0) + hits

            # Belege als Aussagen extrahieren (vorherige Belege für dieses Paket ersetzen -> keine Duplikate!)
            sp_ref = max(sp_scores, key=sp_scores.get) if sp_scores else (sp_data[0]["id"] if sp_data else "S01")
            con_w.execute("DELETE FROM aussagen WHERE typ='beleg' AND quelle_artikel=?", (nr,))
            for zitat, url in re.findall(r'Beleg:\s*"([^"]{15,350})"\s*\((https?://[^)\s]+)\)', txt):
                con_w.execute(
                    "INSERT INTO aussagen (schwerpunkt, text, typ, zitat, quelle_artikel, verifiziert) VALUES (?,?,?,?,?,1)",
                    (sp_ref, zitat[:240], "beleg", url, nr),
                )

            # Patentinhaber aus P*-Tabellen als Partner/Akteure extrahieren
            if nr.startswith("P"):
                for m in re.finditer(r"^\|\s*[A-Z]{2}\d+[A-Z0-9]*\s*\|\s*[^|]+\|\s*([^|]+)\|", txt, re.M):
                    inh = m.group(1).strip().strip("*")
                    if len(inh) > 2 and inh.lower() not in part_names and "inhaber" not in inh.lower():
                        pid = "P_" + slug(inh).lower()[:36]
                        if pid not in part_ids:
                            part_obj["partner"].append({
                                "id": pid, "name": inh, "kategorie": "Patentinhaber / Wettbewerb",
                                "rolle": f"Extrahiert aus Patentrecherche {nr}", "ort": "International",
                                "ansprechpartner": "-", "kontakt": "-", "sch": [sp["id"] for sp in sp_data[:2]],
                            })
                            part_names.add(inh.lower())
                            part_ids.add(pid)

            # Obsidian-Karte schreiben
            sub = "20_Patente" if nr.startswith("P") else "10_Wissen"
            os.makedirs(os.path.join(OBS_DIR, sub), exist_ok=True)
            with open(os.path.join(OBS_DIR, sub, f"{nr}.md"), "w", encoding="utf-8") as f:
                f.write(f"---\ntyp: {typ}\nid: {nr}\n---\n\n{txt}\n")
            n_erg += 1

    n_aehn = kopple_aehnliche_begriffe(beg_data, con_w)
    aktualisiere_verlauf(seen_dateien, seen_urls, seen_patente)

    con_a.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
    con_a.commit(); con_a.close()
    con_w.commit(); con_w.close()
    json.dump(part_obj, open(part_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"[obsidian_graph] {n_erg} Ergebnisse verarbeitet, {len(part_obj['partner'])} Partner, {n_aehn} Ähnlichkeits-Kanten, {len(seen_urls)} URLs/{len(seen_patente)} Patente gemerkt.")


if __name__ == "__main__":
    main()
