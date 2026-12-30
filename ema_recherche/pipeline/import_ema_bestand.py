#!/usr/bin/env python3
"""Importiert den vorhandenen EMA-Bestand (read-only!) in ema_recherche:
1. Alle 29 Dokumente aus ~/cae_projekte/_rag/index.json -> artikel.sqlite (FTS5) + wissensgraph.sqlite
2. Ausgewählte EMA-Läufe & 18 referenzwerte aus ~/cae_projekte/_db/rechnungen.db -> S32 (EMA:*) + aussagen
3. Kuratierte Messpunkte aus cae_orchestrator/ema_referenz.py (AST/Import read-only) -> aussagen
4. Snapshot wissen/ema_status.json für das Detail-Panel von S32 in wissensgraph.html
"""
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ART_DB = os.path.join(ROOT, "artikel.sqlite")
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")
RAG_INDEX = os.path.expanduser("~/cae_projekte/_rag/index.json")
EMA_DB = os.path.expanduser("~/cae_projekte/_db/rechnungen.db")
EMA_DIR = "/home/cae/cae_projekte/hermes/ai-workspace/cae_orchestrator"


def _load_begriffe():
    data = json.load(open(os.path.join(ROOT, "wissen", "begriffe.json"), encoding="utf-8")).get("begriffe", [])
    out = []
    for b in data:
        kws = [b["label"].lower()] + [s.lower() for s in b.get("syn", []) if len(s) >= 3]
        out.append((b["id"], b.get("sp"), kws))
    return out


def _match_terms(text: str, begriffe):
    tl = (text or "").lower()
    hit_beg = []
    hit_sp = set()
    for bid, sp, kws in begriffe:
        if any(k in tl for k in kws):
            hit_beg.append(bid)
            if sp:
                hit_sp.add(sp)
    return hit_beg, hit_sp


def import_rag(con_a, con_w, begriffe) -> int:
    if not os.path.isfile(RAG_INDEX):
        print(f"[WARN] RAG-Index nicht gefunden: {RAG_INDEX}")
        return 0
    d = json.load(open(RAG_INDEX, encoding="utf-8"))
    by_doc = defaultdict(list)
    for ch in d.get("chunks", []):
        by_doc[ch.get("doc_id")].append((ch.get("idx", 0), ch.get("text", "")))

    n = 0
    for doc in d.get("documents", []):
        doc_id = doc.get("id") or hashlib.sha1((doc.get("title") or "").encode()).hexdigest()[:12]
        doi = f"RAG:{doc_id}"
        titel = doc.get("title") or doc.get("source") or doi
        chunks = sorted(by_doc.get(doc_id, []), key=lambda x: x[0])
        full_text = "\n\n".join(t for _, t in chunks if t)
        abstract = full_text[:600].strip()
        src = doc.get("source") or f"rag://{doc.get('category','allgemein')}/{titel}"
        words = len(full_text.split())
        year = None
        ym = re.search(r"(20[12]\d)", str(doc.get("created", "")))
        if ym:
            year = int(ym.group(1))

        con_a.execute(
            "INSERT OR REPLACE INTO articles (doi, titel, autoren, jahr, journal, url, pdf_url, zitiert, anzahl_worte, abstract, text) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (doi, titel, "EMA-RAG Bestand", year, f"RAG ({doc.get('category','allgemein')})", src, "", 0, words, abstract, full_text),
        )
        nid = f"ART:{doi}"
        hit_beg, hit_sp = _match_terms(f"{titel}\n{full_text[:8000]}", begriffe)
        con_w.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (nid, "artikel", titel[:48], doi, titel, year,
             json.dumps({"quelle": "EMA-RAG", "kategorie": doc.get("category", "allgemein"),
                         "worte": words, "url": src, "sp": sorted(hit_sp)}, ensure_ascii=False)),
        )
        for bid in hit_beg:
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, bid, "erwaehnt", 0.7))
        for sid in hit_sp:
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, f"SCH:{sid}", "gehoert_zu", 0.8))
        n += 1
    return n


def _get_run_metrics(con_e, lauf_id: int) -> dict:
    m = {}
    for groesse, wert_num, wert_text in con_e.execute(
        "SELECT groesse, wert_num, wert_text FROM kennwerte WHERE lauf_id=?", (lauf_id,)
    ):
        if groesse not in m:
            m[groesse] = wert_num if wert_num is not None else wert_text
    return m


def _get_run_params(con_e, lauf_id: int) -> dict:
    p = {}
    for schluessel, wert_num, wert_text in con_e.execute(
        "SELECT schluessel, wert_num, wert_text FROM parameter WHERE lauf_id=?", (lauf_id,)
    ):
        if schluessel not in p:
            p[schluessel] = wert_num if wert_num is not None else wert_text
    return p


def import_ema_db(con_w, begriffe) -> tuple[int, int]:
    if not os.path.isfile(EMA_DB):
        print(f"[WARN] rechnungen.db nicht gefunden: {EMA_DB}")
        return 0, 0
    con_e = sqlite3.connect(Path(EMA_DB).as_uri() + "?mode=ro", uri=True)

    # Referenzwerte -> aussagen
    n_ref = 0
    for ref_id, pid, groesse, wnum, wtxt, einheit, zitat, qurl, qtit, abg, notiz in con_e.execute(
        "SELECT ref_id, projekt_id, groesse, wert_num, wert_text, einheit, zitat, quelle_url, quelle_titel, abgerufen, notiz FROM referenzwerte"
    ):
        val = str(wnum) if wnum is not None else (wtxt or "")
        key_txt = f"[rechnungen.db ref#{ref_id}] {groesse} = {val} {einheit or ''}".strip()
        exists = con_w.execute("SELECT 1 FROM aussagen WHERE text=?", (key_txt,)).fetchone()
        if not exists:
            con_w.execute(
                "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                ("S07", key_txt, "referenzwert", val, einheit or "", f"{zitat} ({qurl})", qurl, None, 1),
            )
            n_ref += 1

    # Meilenstein-Läufe (immer die beiden 200-kW-Referenzen + letzte 24 Läufe)
    cols = [r[1] for r in con_e.execute("PRAGMA table_info(laeufe)")]
    sel_pid = "projekt_id" if "projekt_id" in cols else "id"
    sel_ts = "zeitpunkt" if "zeitpunkt" in cols else ("erstellt" if "erstellt" in cols else "lauf_id")
    rows = con_e.execute(f"SELECT lauf_id, {sel_pid}, {sel_ts} FROM laeufe ORDER BY lauf_id DESC LIMIT 200").fetchall()

    must = {"20261229_212313", "20261229_192832"}
    chosen = []
    seen_pid = set()
    for lid, pid, ts in rows:
        if pid in must and pid not in seen_pid:
            chosen.append((lid, pid, ts)); seen_pid.add(pid)
    for lid, pid, ts in rows:
        if len(chosen) >= 25:
            break
        if pid not in seen_pid:
            chosen.append((lid, pid, ts)); seen_pid.add(pid)

    highlights = []
    for lid, pid, ts in chosen:
        met = _get_run_metrics(con_e, lid)
        par = _get_run_params(con_e, lid)
        nid = f"EMA:{pid}"
        mtype = str(par.get("geom.machineType") or par.get("machineType") or "pmsm")
        p_kw = met.get("P_max_kW") or met.get("P_max") or met.get("peak_power_kW")
        t_nm = met.get("T_max_Nm") or met.get("T_max") or met.get("peak_torque_Nm")
        m_kg = met.get("mass_total_kg") or met.get("mass_kg")
        t_mag = met.get("T_mag_C") or met.get("T_magnet_C")
        lbl = pid if len(pid) <= 24 else pid[:22] + "…"
        titel = f"EMA-Lauf {pid} ({mtype.upper()})"
        con_w.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (nid, "ema_lauf", lbl, pid, titel, int(pid[:4]) if pid[:4].isdigit() else None,
             json.dumps({"lauf_id": lid, "typ": mtype, "P_kW": p_kw, "T_Nm": t_nm, "masse_kg": m_kg,
                         "T_mag_C": t_mag, "zeit": str(ts), "sp": ["S32"]}, ensure_ascii=False)),
        )
        con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "SCH:S32", "gehoert_zu", 1.0))
        if mtype in ("pmsm", "ipm"):
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "BEG:PSM", "nutzt", 0.6))
        elif mtype == "asm":
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "BEG:ASM", "nutzt", 0.6))
        elif mtype == "synrm":
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "BEG:SynRM", "nutzt", 0.6))
        elif mtype == "eesm":
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "BEG:EESM", "nutzt", 0.6))
        elif mtype in ("afm", "axial"):
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "BEG:AFM", "nutzt", 0.6))
        if pid in must:
            highlights.append({"projekt_id": pid, "typ": mtype, "P_kW": p_kw, "T_Nm": t_nm, "masse_kg": m_kg, "T_mag_C": t_mag})

    tot_runs = con_e.execute("SELECT COUNT(*) FROM laeufe").fetchone()[0]
    con_e.close()

    # Status-Snapshot für graph_builder S32
    status = {
        "quelle": "~/cae_projekte/_db/rechnungen.db (read-only Snapshot)",
        "stand": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "gesamt_laeufe": tot_runs,
        "importierte_knoten": len(chosen),
        "referenz_ziel": "200 kW / 350 Nm / 20.000 1/min (< 150 kg, T_mag ~90 °C, Hohlwelle)",
        "meilensteine": highlights,
        "offene_punkte": [
            "Demag-sichere ~140-kg-Variante (N42SH oder Ferrit 5-6 mm)",
            "Rastmoment <= 8 % (Schrägung / Bruchloch)",
            "Welle-Nabe für 20.000 1/min (Pressverband löst bei ~13.600-14.100 1/min)",
        ],
    }
    json.dump(status, open(os.path.join(ROOT, "wissen", "ema_status.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return len(chosen), n_ref


def import_ema_referenz(con_w) -> int:
    if EMA_DIR not in sys.path:
        sys.path.insert(0, EMA_DIR)
    try:
        import ema_referenz as REF
    except Exception as exc:
        print(f"[WARN] ema_referenz Import fehlgeschlagen: {exc}")
        return 0
    n = 0
    mp = getattr(REF, "MESSPUNKTE", None)
    if isinstance(mp, dict):
        for topo, items in mp.items():
            for item in (items if isinstance(items, list) else []):
                if not isinstance(item, dict):
                    continue
                txt = f"[ema_referenz.py:{topo}] {item.get('beschreibung') or item.get('name') or json.dumps(item, ensure_ascii=False)[:180]}"
                if not con_w.execute("SELECT 1 FROM aussagen WHERE text=?", (txt,)).fetchone():
                    con_w.execute(
                        "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        ("S01", txt, "messpunkt", str(item.get("xi") or item.get("wert") or ""),
                         str(item.get("einheit") or ""), str(item.get("quelle") or item.get("fundstelle") or "ema_referenz.py"),
                         str(item.get("url") or "ema_referenz.py"), None, 1),
                    )
                    n += 1
    elif isinstance(mp, list):
        quellen = getattr(REF, "QUELLEN", {}) if isinstance(getattr(REF, "QUELLEN", None), dict) else {}
        for item in mp:
            if not isinstance(item, dict):
                continue
            groesse = str(item.get("groesse") or item.get("anordnung") or "")
            wert = item.get("wert") if item.get("wert") is not None else item.get("xi", "")
            einheit = str(item.get("einheit") or "")
            qkey = str(item.get("quelle") or "")
            qinfo = quellen.get(qkey, {}) if isinstance(quellen.get(qkey), dict) else {}
            qurl = str(qinfo.get("url") or qkey or "ema_referenz.py")
            zitat = str(item.get("zitat") or item.get("fundstelle") or qkey)
            txt = f"[ema_referenz.py] {groesse} = {wert} {einheit}".strip()
            if not con_w.execute("SELECT 1 FROM aussagen WHERE text=?", (txt,)).fetchone():
                con_w.execute(
                    "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    ("S01", txt, "messpunkt", str(wert), einheit, f"{zitat} ({qkey})", qurl, None, 1),
                )
                n += 1
    return n


def main():
    begriffe = _load_begriffe()
    con_a = sqlite3.connect(ART_DB)
    con_w = sqlite3.connect(WG_DB)
    n_rag = import_rag(con_a, con_w, begriffe)
    n_runs, n_ref = import_ema_db(con_w, begriffe)
    n_mp = import_ema_referenz(con_w)
    con_a.commit(); con_w.commit()
    con_a.close(); con_w.close()
    print(f"Import abgeschlossen: {n_rag} RAG-Docs (FTS5), {n_runs} EMA-Läufe (S32), {n_ref} referenzwerte, {n_mp} ema_referenz-Messpunkte.")


if __name__ == "__main__":
    main()
