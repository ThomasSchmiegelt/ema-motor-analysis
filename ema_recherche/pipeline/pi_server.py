#!/usr/bin/env python3
"""Lokaler PI-Server für die neutrale Recherche-Plattform (/home/cae/cae_projekte/hermes/Recherche).

Endpoints:
- GET  /           : Liefert obsidian/_graph/wissensgraph.html
- GET  /api/health : Prüft Ollama, laufende Recherche und aktuelles projekt.json
- POST /api/chat   : Chat mit DB (artikel.sqlite, wissensgraph.sqlite, partner.json, konzepte/) + optional DuckDuckGo
- POST /api/setup  : Erzeugt aus einer freien Themen- & Standortbeschreibung automatisch projekt.json,
                     schwerpunkte.json, begriffe.json, themen_*.tsv und baut den Graphen neu
- POST /api/run    : Startet forschung/lauf.sh alle im Hintergrund (mit max_minuten)
- GET  /api/log    : Liefert Live-Status und die letzten Zeilen aus forschung/verlauf.log
"""
from datetime import datetime
import http.server
import json
import os
from pathlib import Path
import re
import socketserver
import sqlite3
import subprocess
import sys
import threading
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML_PATH = os.path.join(ROOT, "obsidian", "_graph", "wissensgraph.html")
OLLAMA_CHAT = "http://localhost:11434/api/chat"
OLLAMA_TAGS = "http://localhost:11434/api/tags"
PORT = int(os.environ.get("RECHERCHE_PORT", os.environ.get("PI_PORT", "8767")))
DEFAULT_MODEL = os.environ.get("PI_MODELL", "muse-glimmer-1.5:ctx100k")
MAX_BODY_BYTES = 2_097_152  # 2 MB Schutzlimit für POST-Payloads
_RUN_PROC = None
_ZIEL_PATH = os.path.join(ROOT, "wissen", "ziel_status.json")


def _lade_ziel() -> dict:
    if os.path.exists(_ZIEL_PATH):
        try:
            return json.load(open(_ZIEL_PATH, encoding="utf-8"))
        except Exception:
            pass
    return {}


def _speichere_ziel(z: dict):
    json.dump(z, open(_ZIEL_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


def _zaehle_bestand(typ: str) -> int:
    """Zählt aktuell in DB / Paketen / Verlauf vorhandene eindeutige Patente, Artikel/URLs oder fertige Pakete."""
    v = _lade_verlauf()
    if typ == "patente":
        pats = set(v.get("patente", {}).keys())
        for sub in ("ergebnis", "pakete"):
            d = os.path.join(ROOT, "forschung", sub)
            if os.path.isdir(d):
                for fn in os.listdir(d):
                    if fn.startswith("P") and fn.endswith(".md"):
                        txt = open(os.path.join(d, fn), encoding="utf-8", errors="replace").read()
                        pats.update(re.findall(r"\b[A-Z]{2}\d{5,}[A-Z]\d?\b", txt))
        return len(pats)
    if typ in ("artikel", "paper", "studien", "quellen"):
        urls = set(v.get("urls", {}).keys())
        for sub in ("ergebnis", "pakete"):
            d = os.path.join(ROOT, "forschung", sub)
            if os.path.isdir(d):
                for fn in os.listdir(d):
                    if fn.endswith(".md"):
                        txt = open(os.path.join(d, fn), encoding="utf-8", errors="replace").read()
                        urls.update(re.findall(r"https?://[^\s)\]>\"']+", txt))
        return len(urls)
    erg_dir = os.path.join(ROOT, "forschung", "ergebnis")
    return len([f for f in os.listdir(erg_dir) if f.endswith(".md")]) if os.path.isdir(erg_dir) else 0


def _aktueller_ziel_status(running: bool) -> dict:
    z = _lade_ziel()
    if not z or not z.get("ziel"):
        return {}
    typ = z.get("typ", "artikel")
    gesamt = _zaehle_bestand(typ)
    aktuell = max(0, gesamt - int(z.get("start_stand", 0)))
    ziel = max(1, int(z.get("ziel", 1)))
    z["aktuell"] = aktuell
    z["gesamt"] = gesamt
    z["prozent"] = min(100, int(round(100.0 * aktuell / ziel)))
    if aktuell >= ziel and z.get("status") != "erreicht":
        z["status"] = "erreicht"
        z["meldung"] = f"✅ Ziel erreicht: {aktuell}/{ziel} {typ.capitalize()} gefunden!"
        _speichere_ziel(z)
    elif not running and z.get("status") == "laeuft":
        if aktuell >= ziel:
            z["status"] = "erreicht"
            z["meldung"] = f"✅ Ziel erreicht: {aktuell}/{ziel} {typ.capitalize()} gefunden!"
        else:
            z["status"] = "nachfrage"
            z["meldung"] = (
                f"⚠️ Ziel noch nicht erreicht ({aktuell}/{ziel} {typ.capitalize()}). "
                "Soll ich die Suche mit breiteren Oberbegriffen und weiteren Sprachen anpassen?"
            )
        _speichere_ziel(z)
    return z


def _ollama_chat(messages, modell=None, num_predict=4096, temperature=0.2, format_json=False):
    body = {
        "model": modell or DEFAULT_MODEL,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": temperature, "num_ctx": 32768, "num_predict": max(int(num_predict), 4096)},
    }
    if format_json:
        body["format"] = "json"
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(OLLAMA_CHAT, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    out = (data.get("message", {}).get("content") or "").strip()
    return re.sub(r"<think>.*?</think>", "", out, flags=re.DOTALL).strip()


def _fts_query(frage: str) -> str:
    stop = {
        "was", "wie", "wer", "welche", "welcher", "welches", "gibt", "haben", "sind",
        "der", "die", "das", "den", "dem", "des", "und", "oder", "für", "mit", "von",
        "aus", "über", "eine", "einen", "einer", "einem", "ein", "kann", "kannst",
        "man", "bitte", "noch", "auch", "zum", "zur", "bei", "ist", "ich", "du",
        "mir", "uns", "dir", "dich", "mich", "führe", "fuehre", "durch", "mache",
        "mach", "suche", "such", "suchen", "finde", "finden", "thema", "internetrecherche",
        "recherche", "recherchiere", "internet", "web", "datenbank", "aktuell", "neue",
    }
    ws = [w for w in re.findall(r"[A-Za-z0-9äöüÄÖÜß_-]{3,}", frage) if w.lower() not in stop and not w.isdigit()]
    return " OR ".join(f'"{w}"' for w in ws[:8])


def _web_keywords(frage: str) -> list:
    stop = {
        "was", "wie", "wer", "welche", "welcher", "welches", "gibt", "haben", "sind",
        "der", "die", "das", "den", "dem", "des", "und", "oder", "für", "mit", "von",
        "aus", "über", "eine", "einen", "einer", "einem", "ein", "kann", "kannst",
        "man", "bitte", "noch", "auch", "zum", "zur", "bei", "ist", "ich", "du",
        "mir", "uns", "dir", "dich", "mich", "führe", "fuehre", "durch", "mache",
        "mach", "suche", "such", "suchen", "finde", "finden", "thema", "internetrecherche",
        "recherche", "recherchiere", "internet", "web", "datenbank", "mal", "gerne",
        "möchte", "moechte", "brauche", "zeig", "zeige", "liste", "starte",
    }
    return [w for w in re.findall(r"[A-Za-z0-9äöüÄÖÜß_-]{3,}", frage) if w.lower() not in stop and not w.isdigit()]


def suche_db(frage: str):
    qf = _fts_query(frage)
    wl = _web_keywords(frage)
    wl_low = [w.lower() for w in wl]
    eintraege, res_eintraege = [], []
    stats = []

    art_db = os.path.join(ROOT, "artikel.sqlite")
    if os.path.exists(art_db):
        try:
            with sqlite3.connect(Path(art_db).as_uri() + "?mode=ro", uri=True) as con:
                art_ids = [r[0] for r in con.execute("SELECT doi FROM articles ORDER BY doi")]
                stats.append(f"{len(art_ids)} Artikel ({', '.join(art_ids[:12])}{'...' if len(art_ids) > 12 else ''})")
                if qf:
                    for doi, titel, abst in con.execute(
                        "SELECT a.doi, a.titel, substr(a.abstract,1,260) "
                        "FROM articles_fts f JOIN articles a ON a.rowid=f.rowid "
                        "WHERE articles_fts MATCH ? ORDER BY bm25(articles_fts) LIMIT 6",
                        (qf,),
                    ):
                        eintraege.append((
                            f"[Quelle {doi}] {titel}: {abst}",
                            {"typ": "Quelle", "id": doi, "titel": titel},
                        ))
        except Exception as exc:
            print(f"[pi_server] WARN artikel.sqlite: {exc}", file=sys.stderr)

    wg_db = os.path.join(ROOT, "wissensgraph.sqlite")
    if os.path.exists(wg_db):
        try:
            with sqlite3.connect(Path(wg_db).as_uri() + "?mode=ro", uri=True) as con:
                n_kn = con.execute("SELECT COUNT(*) FROM knoten").fetchone()[0]
                n_au = con.execute("SELECT COUNT(*) FROM aussagen").fetchone()[0]
                stats.append(f"{n_kn} Knoten, {n_au} Aussagen")
                if wl_low:
                    hits = []
                    for sp, txt in con.execute("SELECT schwerpunkt, text FROM aussagen"):
                        hay = f"{sp or ''} {txt or ''}".lower()
                        sc = sum(1 for w in wl_low if w in hay)
                        if sc:
                            hits.append((sc, sp, txt))
                    for _, sp, txt in sorted(hits, key=lambda x: -x[0])[:6]:
                        eintraege.append((
                            f"[Aussage {sp}] {txt[:240]}",
                            {"typ": "Aussage", "id": sp, "titel": txt[:80]},
                        ))
        except Exception as exc:
            print(f"[pi_server] WARN wissensgraph.sqlite: {exc}", file=sys.stderr)

    pf = os.path.join(ROOT, "wissen", "partner.json")
    if os.path.exists(pf):
        try:
            with open(pf, encoding="utf-8") as fh:
                pdata = json.load(fh).get("partner", [])
            stats.append(f"{len(pdata)} Partner")
            if wl_low:
                ph = []
                for p in pdata:
                    blob = f"{p.get('name','')} {p.get('kategorie','')} {p.get('rolle','')} {p.get('ort','')}".lower()
                    sc = sum(1 for w in wl_low if w in blob)
                    if sc:
                        ph.append((sc, p))
                for _, p in sorted(ph, key=lambda x: -x[0])[:5]:
                    eintraege.append((
                        f"[Partner] {p['name']} ({p.get('ort','')}): {p.get('rolle','')}",
                        {"typ": "Partner", "id": p["id"], "titel": p["name"]},
                    ))
        except Exception as exc:
            print(f"[pi_server] WARN partner.json: {exc}", file=sys.stderr)

    # Resilienz, Reparatur, Beschaffung & Zertifizierungsverlust (wissen/schaden_analyse.json)
    ist_res_frage = False
    sf = os.path.join(ROOT, "wissen", "schaden_analyse.json")
    if wl_low and os.path.exists(sf):
        try:
            with open(sf, encoding="utf-8") as fh:
                sdata = json.load(fh)
            res_kw = {
                "resilienz", "ausfall", "wahrscheinlichkeit", "reparatur", "beschaffung", "lieferzeit",
                "zertifizierung", "zertifikat", "genehmigung", "atex", "dgrl", "ped", "asme", "kta",
                "strlschg", "atg", "vds", "sil", "rcc", "mttr", "zone", "falle", "risiko", "haerte",
                "härte", "poi", "schaden", "cold-coil", "bypass",
            }
            ist_res_frage = any(w in res_kw for w in wl_low)
            kh = []
            for k in sdata.get("resilienz_ranking", sdata.get("alle_komponenten", [])):
                blob = " ".join([
                    k.get("id", ""), k.get("name", ""), k.get("domaene", ""), k.get("zone", ""),
                    k.get("sp", ""), k.get("ausfallmodus", ""), k.get("reparatur_text", ""),
                    k.get("beschaffung_text", ""), k.get("zertifizierung_text", ""),
                    " ".join(k.get("zertifizierung_normen", [])), k.get("gegenmassnahme_zert", ""),
                ]).lower()
                sc = sum(1 for w in wl_low if w in blob)
                if sc:
                    kh.append((sc, k.get("resilienz_prio", 0), k))
            kh.sort(key=lambda x: (-x[0], -x[1]))
            if not kh and ist_res_frage:
                kh = [(1, k.get("resilienz_prio", 0), k) for k in sdata.get("top_resilienz_risiken", [])[:4]]
            for _, _, k in kh[:5]:
                normen = ", ".join(k.get("zertifizierung_normen", []))
                res_eintraege.append((
                    f"[Resilienz {k['id']}] {k['name']} ({k.get('zone','')}, {k.get('quadrant_label','')}, "
                    f"Prio {k.get('resilienz_prio')}, W={k.get('wahrscheinlichkeit')}/5, S={k.get('schaden_stufe')}/5, "
                    f"R={k.get('ausfall_risiko')}/25, K_Rep={k.get('reparatur_komplexitaet')}/5, "
                    f"K_B={k.get('beschaffung_risiko')}/5, Z={k.get('zertifizierung_risiko')}/5 [{normen}], "
                    f"H={k.get('haerte_score')}): Ausfall={k.get('ausfallmodus')} | Reparatur={k.get('reparatur_text')} | "
                    f"Beschaffung={k.get('beschaffung_text')} | Zert={k.get('zertifizierung_text')} | Maßnahme={k.get('gegenmassnahme_zert')}",
                    {"typ": "Resilienz", "id": k["id"], "titel": f"{k['id']} {k['name'][:48]}"},
                ))
            for zf in sdata.get("zertifizierungs_fallen", []):
                zblob = f"{zf.get('regelwerk','')} {zf.get('komponenten','')} {zf.get('ausloeser','')} {zf.get('folge','')}".lower()
                if any(w in zblob for w in wl_low):
                    res_eintraege.append((
                        f"[Zertifizierungs-Falle] {zf['regelwerk']} ({zf['komponenten']}): "
                        f"Auslöser={zf['ausloeser']} → Folge={zf['folge']}",
                        {"typ": "Zert.-Falle", "id": zf["regelwerk"], "titel": zf["regelwerk"]},
                    ))
        except Exception as exc:
            print(f"[pi_server] WARN schaden_analyse.json: {exc}", file=sys.stderr)

    # Einzelteil- & Ersatzteil-BOM (wissen/stellarator_bom.json)
    bf = os.path.join(ROOT, "wissen", "ema_komponenten_bom.json")
    if wl_low and os.path.exists(bf):
        try:
            with open(bf, encoding="utf-8") as fh:
                bdata = json.load(fh)
            bom_kw = {"bom", "stückliste", "stueckliste", "ersatzteil", "ersatzteile", "spares", "lager", "zweitquelle", "ersatzspule", "kassette", "dichtung", "schnittstelle"}
            if any(w in bom_kw for w in wl_low):
                ist_res_frage = True
            bh = []
            for p in bdata.get("positionen", []):
                bblob = f"{p['pos']} {p['baustein']} {p['teil']} {p['zweitquelle']} {p['lager_empfehlung']} {' '.join(p.get('zert_bezug', []))} {p['wartung_hinweis']}".lower()
                sc = sum(1 for w in wl_low if w in bblob)
                if sc:
                    bh.append((sc, p["lagerwert_mio_eur"], p))
            bh.sort(key=lambda x: (-x[0], -x[1]))
            for _, _, p in bh[:4]:
                res_eintraege.append((
                    f"[BOM {p['pos']} | {p['ebene']} | {p['schnittstelle']}] {p['teil']} (Menge {p['menge_anlage']}, "
                    f"Spares={p['lager_empfehlung']}, Lagerwert={p['lagerwert_mio_eur']} Mio. EUR, Lieferzeit={p['lieferzeit_wo']} Wo., "
                    f"Z={p['z_stufe']} [{', '.join(p.get('zert_bezug', []))}], Zweitquelle={p['zweitquelle']}): {p['wartung_hinweis']}",
                    {"typ": "BOM", "id": p["pos"], "titel": f"{p['pos']} {p['teil'][:48]}"},
                ))
        except Exception as exc:
            print(f"[pi_server] WARN stellarator_bom.json: {exc}", file=sys.stderr)

    # Eigenprojekt-Status hermes/fusion (S32, wissen/fusion_status.json)
    ff = os.path.join(ROOT, "wissen", "ema_status.json")
    if wl_low and os.path.exists(ff):
        try:
            with open(ff, encoding="utf-8") as fh:
                fdata = json.load(fh)
            fus_kw = {"s32", "eigenprojekt", "dgozx5fj", "c4a", "3380", "nfp", "bauform", "bauformen", "req-f20", "req-f21", "unterkühlung", "unterkuehlung", "fehlende", "fi-01", "fi-08", "hermes"}
            if any(w in fus_kw or w.startswith("fi-") for w in wl_low):
                ist_res_frage = True
                res_eintraege.insert(0, (
                    f"[Eigenprojekt S32 | {fdata.get('kandidat_id','DGozX5fj')}] Variante={fdata.get('variante','')}, "
                    f"nfp={fdata.get('nfp',2)}, {fdata.get('n_spulen',48)} Spulen ({fdata.get('n_bauformen',12)} Bauformen), "
                    f"R0={fdata.get('R0_m',27.6)} m, B0={fdata.get('B0_T',5.9)} T | "
                    f"C4a PWR-Bilanz: P_fus={fdata.get('P_fus_c4a_MW',3380)} MW, P_th={fdata.get('P_th_c4a_MW',3786)} MW, "
                    f"Unterkühlung={fdata.get('unterkuehlung_K',16.8)} K | "
                    f"Offene Wissenslücken: {fdata.get('fehlende_infos_anzahl',0)} (FI-01..FI-{fdata.get('fehlende_infos_anzahl',0):02d}) | "
                    f"Grenzen: {'; '.join(fdata.get('offene_grenzen', [])[:4])}",
                    {"typ": "Eigenprojekt", "id": "SCH:S32", "titel": f"S32 hermes/fusion ({fdata.get('kandidat_id','DGozX5fj')}, nfp={fdata.get('nfp',2)})"},
                ))
        except Exception as exc:
            print(f"[pi_server] WARN fusion_status.json: {exc}", file=sys.stderr)

    gesamt = (res_eintraege + eintraege) if ist_res_frage else (eintraege + res_eintraege)
    gesamt = gesamt[:24]
    header = f"[DB-Status] Lokale SQLite-Datenbank aktiv: {' | '.join(stats)}." if stats else "[DB-Status] Lokale Datenbank noch leer."
    return "\n".join([header] + [c for c, _ in gesamt]), [src for _, src in gesamt]


def _lade_verlauf() -> dict:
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
    return data


def _merke_verlauf(queries=None, urls=None, patente=None):
    vpath = os.path.join(ROOT, "wissen", "gesucht_verlauf.json")
    data = _lade_verlauf()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    for q in (queries or []):
        k = re.sub(r"\s+", " ", (q or "").strip().lower())
        if k:
            data["queries"].setdefault(k, now)
    for u in (urls or []):
        if u:
            data["urls"].setdefault(u.strip(), now)
    for p in (patente or []):
        if p:
            data["patente"].setdefault(p.strip().upper(), now)
    json.dump(data, open(vpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


def _uebersetze_suchbegriff(query: str, ziel_lang: str) -> str:
    """Übersetzt kurze Suchbegriffe per lokalem Ollama mit Cache (uebersetzungen/suchbegriffe_cache.json)."""
    if not query or ziel_lang == "de":
        return query
    cpath = os.path.join(ROOT, "uebersetzungen", "suchbegriffe_cache.json")
    os.makedirs(os.path.dirname(cpath), exist_ok=True)
    cache = {}
    if os.path.exists(cpath):
        try:
            cache = json.load(open(cpath, encoding="utf-8"))
        except Exception:
            cache = {}
    ckey = f"{ziel_lang}::{query.lower().strip()}"
    if ckey in cache:
        return cache[ckey]
    lang_names = {"en": "English", "zh": "Simplified Chinese", "ja": "Japanese", "ko": "Korean", "fr": "French"}
    lname = lang_names.get(ziel_lang, ziel_lang)
    try:
        out = _ollama_chat(
            [{"role": "user", "content": f"Translate these technical search keywords into concise {lname} search keywords (2-5 words, NO explanation, NO quotes): {query}"}],
            num_predict=60,
            temperature=0.0,
        )
        out = out.splitlines()[0].strip().strip('"').strip("'")
        if out and len(out) < 120:
            cache[ckey] = out
            json.dump(cache, open(cpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            return out
    except Exception:
        pass
    return ""


def suche_web(frage: str, sprachen=None):
    ctx, q = [], []
    seen_urls = set()
    proj = json.load(open(os.path.join(ROOT, "wissen", "projekt.json"), encoding="utf-8"))
    thema = proj.get("thema", "")
    sprachen = sprachen or proj.get("sprachen") or ["de", "en", "zh"]
    kws = _web_keywords(frage)
    query = " ".join(kws[:6]) if kws else frage[:80]
    if len(kws) <= 2 and thema and "Noch nicht" not in thema:
        query = f"{query} {thema[:50]}".strip()

    def _ddg_add(q_str: str, label: str, max_r: int = 4):
        added = 0
        try:
            from ddgs import DDGS
            with DDGS() as ddgs:
                for r in ddgs.text(q_str, region="wt-wt", max_results=max_r):
                    url = r.get("href", "")
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    ctx.append(f"[{label}] {r.get('title','')} ({url}): {r.get('body','')[:240]}")
                    q.append({"typ": label, "id": url, "titel": r.get("title", ""), "url": url})
                    added += 1
        except Exception:
            pass
        return added

    hits = _ddg_add(query, "Web-DE", 4)
    if hits == 0 and kws:
        hits = _ddg_add(" ".join(kws[:4]), "Web-DE", 4)
    if hits == 0 and len(kws) > 1:
        _ddg_add(kws[-1], "Web-DE", 3)

    # Mehrsprachige Live-Suche (EN + konfigurierte Fremdsprachen wie ZH/JA/KO)
    base_kw = " ".join(kws[:4]) or query
    is_pat = bool(re.search(r"patent", frage, re.I))
    p_base = " ".join([w for w in kws if not re.match(r"patent", w, re.I)][:4]) or base_kw
    extra_langs = [l for l in sprachen if l in ("en", "zh", "ja", "ko", "fr")][:2]
    if "en" not in extra_langs:
        extra_langs.insert(0, "en")
    for lang in extra_langs[:2]:
        tq = _uebersetze_suchbegriff(p_base if is_pat else base_kw, lang)
        if tq and tq.lower() != base_kw.lower():
            _ddg_add(tq, f"Web-{lang.upper()}", 3)
            if is_pat:
                _ddg_add(f"site:patents.google.com {tq}", f"Patent-{lang.upper()}", 3)

    if is_pat:
        _ddg_add(f"site:patents.google.com {p_base}", "Patent-DE", 3)

    # Zusätzlich GitHub & Hugging Face kurz abfragen
    try:
        import sys
        fdir = os.path.join(ROOT, "forschung")
        if fdir not in sys.path:
            sys.path.insert(0, fdir)
        import oss_suche
        for t in (oss_suche.suche_github(query, 2) + oss_suche.suche_huggingface(query, 1)):
            if t["url"] not in seen_urls:
                seen_urls.add(t["url"])
                ctx.append(f"[{t['quelle']}] {t['name']} (★{t['stars']}, {t['url']}): {t['desc']}")
                q.append({"typ": t["quelle"], "id": t["url"], "titel": t["name"], "url": t["url"]})
    except Exception:
        pass

    if seen_urls:
        pats = set(re.findall(r"\b(?:US|EP|WO|CN|DE|JP|KR)\d{5,}[A-Z]\d?\b", "\n".join(ctx)))
        _merke_verlauf(queries=[base_kw], urls=seen_urls, patente=pats)
    return "\n".join(ctx), q


def _erkenne_recherche_auftrag(frage: str):
    """Erkennt sowohl explizite Kommandos (/suche, recherchiere ...) als auch natürliche Sprache
    wie 'führe eine internetrecherche durch. ich such 200 Patente zum Thema Kernfusion'."""
    f = frage.strip()
    m_cmd = re.match(
        r"^(?:/suche|/recherche|recherchiere|starte\s+(?:die\s+)?(?:suche|recherche)(?:\s+(?:zu|nach|über))?|suche\s+nach)\s+(.+)$",
        f, re.I,
    )
    is_nat = bool(re.search(
        r"(?:führe|fuehre|mache|mach|starte)\s+(?:eine\s+)?(?:internet|web|patent|tiefen)?recherche|"
        r"(?:kannst\s+du|bitte|ich)\s+(?:bitte\s+)?(?:mir\s+)?(?:mal\s+)?(?:eine\s+)?(?:(?:\d+\s+)?(?:patente|paper|artikel|quellen|normen|gesetze).*?(?:suchen|recherchieren|finden)|(?:suchen|recherchieren|finden).*?(?:patente|paper|artikel|quellen))|"
        r"\bich\s+such(?:e)?\s+(?:\d+\s+)?(?:patente|paper|artikel|quellen|infos|informationen)",
        f, re.I,
    ))
    if not m_cmd and not is_nat:
        return None

    thema = m_cmd.group(1).strip() if m_cmd else f
    # Zielanzahl Patente/Artikel/Quellen erkennen (z.B. "200 Patente", "100 Artikel")
    m_cnt = re.search(r"\b(\d+)\s*(patente?n?|artikel|paper|studien|quellen|pakete?)\b", f, re.I)
    ziel_n = int(m_cnt.group(1)) if m_cnt else 0
    raw_typ = (m_cnt.group(2).lower() if m_cnt else "")
    if raw_typ.startswith("patent"):
        ziel_typ = "patente"
    elif raw_typ.startswith(("artikel", "paper", "studien", "quellen")):
        ziel_typ = "artikel"
    elif raw_typ.startswith("paket"):
        ziel_typ = "pakete"
    else:
        ziel_typ = "patente" if re.search(r"\bpatente?n?\b", f, re.I) else "artikel"
    nur_patente = bool(re.search(r"\bpatente?n?\b", f, re.I) and not re.search(r"\b(arxiv|paper|artikel|gesetze|normen|standards|wissen|github)\b", f, re.I))

    # Floskeln für sauberes Thema entfernen
    m_thema = re.search(r"(?:zum\s+thema|über|ueber|zu\s+dem\s+thema|zu)\s+(.+)$", thema, re.I)
    if m_thema:
        thema = re.sub(r"\s+(?:suchen|finden|recherchieren)\.?$", "", m_thema.group(1), flags=re.I).strip(" .?!")
    return {
        "thema": thema or f,
        "ziel_n": ziel_n,
        "ziel_typ": ziel_typ,
        "nur_patente": nur_patente,
    }


def _naechste_paket_nr(prefix: str) -> int:
    erg_dir = os.path.join(ROOT, "forschung", "ergebnis")
    mx = 0
    if os.path.isdir(erg_dir):
        for fn in os.listdir(erg_dir):
            m = re.match(rf"^{re.escape(prefix)}(\d+)\.md$", fn)
            if m:
                mx = max(mx, int(m.group(1)))
    return mx + 1


def auto_setup(thema: str, standort: str, foerder: str, modell: str, quellen=None, zwecke=None, sprachen=None, min_pakete_pro_quelle: int = 3, extra_hinweis: str = "", append_only: bool = False):
    quellen = quellen or ["wissen", "patente", "arxiv", "gesetze", "standards", "oss"]
    zwecke = zwecke or ["Technologischer Überblick", "Innovations- & Weißraumfindung"]
    sprachen = sprachen or ["de", "en", "zh"]
    q_txt = ", ".join(quellen)
    z_txt = ", ".join(zwecke)
    s_txt = ", ".join(sprachen)
    verlauf = _lade_verlauf()
    bekannte_q = list(verlauf.get("queries", {}).keys())[-25:]
    bekannte_hinweis = (
        f"\nBEREITS GESUCHTE QUERIES (NICHT WIEDERHOLEN – erzeuge neue, ergänzende Suchbegriffe!):\n- "
        + "\n- ".join(bekannte_q)
        if bekannte_q else ""
    )
    zusatz = f"\nZUSATZ-ANWEISUNG ZUR SUCHANPASSUNG:\n{extra_hinweis}\n" if extra_hinweis else ""
    prompt = f"""Du bist leitender Forschungs- & Innovationsarchitekt.
Erzeuge für das folgende neue Recherche-Thema eine vollständige, valide JSON-Struktur auf DEUTSCH (NUR reines JSON ohne Markdown-Codeblock!).

THEMA: {thema}
VERWENDUNGSZWECK / ZIELGRUPPE: {z_txt}
SUCHSPRACHEN (Übersetze Suchbegriffe & Synonyme in ALLE gewählten Sprachen, z. B. Chinesisch für CN-Patente!): {s_txt}
STANDORT / LOKALER FOKUS (optional): {standort or 'kein lokaler Fokus'}
FÖRDERZIEL / ANLASS (optional): {foerder or 'kein spezifischer Förderaufruf'}
GEWÄHLTE QUELLEN: {q_txt}{bekannte_hinweis}{zusatz}

WICHTIG ZU MEHRSPRACHIGKEIT:
- Wenn "zh" (Chinesisch), "ja" (Japanisch) oder "ko" (Koreanisch) in SUCHSPRACHEN enthalten ist:
  - Ergänze bei `begriffe[].syn` auch chinesische/fremdsprachige Fachbegriffe.
  - Erzeuge bei `themen_patente` mindestens 1-2 zusätzliche Patent-Pakete direkt mit chinesischen/fremdsprachigen Suchbegriffen (für Google Patents CN/JP/KR)!
  - Alle `name`, `wozu`, `frage`, `label` bleiben auf DEUTSCH.

Liefere exakt dieses JSON-Schema:
{{
  "name": "Kurzer deutscher Projektname (max 5 Wörter)",
  "schwerpunkte": [
    {{"id": "S01", "name": "...", "frage": "...", "prioritaet": 1, "felder": ["A"], "rationale": "...", "offene_fragen": ["..."]}}
  ],
  "begriffe": [
    {{"id": "B_kurz", "label": "Deutscher Begriff", "syn": ["en term 1", "de begriff 1"], "sch": ["S01"]}}
  ],
  "themen_wissen": [
    {{"nr": "W01", "suchbegriffe": "term1,term2", "urls": "https://en.wikipedia.org/wiki/...", "wozu": "Beschreibung auf Deutsch"}}
  ],
  "themen_patente": [
    {{"nr": "P01", "query": "english patent search keywords", "wozu": "Beschreibung auf Deutsch"}}
  ],
  "themen_arxiv": [
    {{"nr": "A01", "query": "\\"keyword1\\" AND \\"keyword2\\"", "n": 4, "wozu": "Beschreibung auf Deutsch"}}
  ],
  "themen_gesetze": [
    {{"nr": "G01", "suchbegriffe": "EU directive,regulation,DIN,EnEfG", "urls": "https://eur-lex.europa.eu/... oder https://de.wikipedia.org/wiki/...", "wozu": "Gesetze/Normen auf Deutsch"}}
  ],
  "themen_standards": [
    {{"nr": "N01", "org": "NASA/ESA/DoD", "suchbegriffe": "NASA-STD,ECSS,MIL-STD,reliability,FMEA", "urls": "https://en.wikipedia.org/wiki/MIL-STD-810 https://en.wikipedia.org/wiki/European_Cooperation_for_Space_Standardization", "wozu": "Übertragbare NASA/ESA/DoD-Standards"}}
  ],
  "themen_oss": [
    {{"nr": "O01", "query": "english github huggingface keywords", "n": 3, "wozu": "Open-Source-Code, Simulation & Modelle auf GitHub/Hugging Face"}}
  ]
}}

Erstelle 5 Schwerpunkte (S01-S05), 10 Begriffe und für jede der gewählten Quellen ({q_txt}) {min_pakete_pro_quelle}-{min_pakete_pro_quelle + 2} konkrete, thematisch breit gefächerte Pakete mit realen, existierenden URLs/Queries (nicht gewählte Quellen als leere Liste []).
"""
    raw = _ollama_chat([{"role": "user", "content": prompt}], modell=modell, num_predict=4096, temperature=0.15, format_json=True)
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        raise ValueError("Modell lieferte kein gültiges JSON.")
    try:
        cfg = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise ValueError(f"Modell lieferte ungültiges JSON: {e}")

    proj = {
        "name": cfg.get("name") or thema[:45],
        "thema": thema,
        "zwecke": zwecke,
        "sprachen": sprachen,
        "standort": standort,
        "foerderaufruf": foerder,
        "quellen": quellen,
        "modell_recherche": DEFAULT_MODEL,
        "modell_synthese": "qwen4:ctx100k",
    }
    if not append_only:
        json.dump(proj, open(os.path.join(ROOT, "wissen", "projekt.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        json.dump({"ziel": thema, "stand": "2026-12-15", "schwerpunkte": cfg.get("schwerpunkte", [])},
                  open(os.path.join(ROOT, "wissen", "schwerpunkte.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        json.dump({"hinweis": "Automatisch erzeugte Taxonomie", "stand": "2026-12-15", "begriffe": cfg.get("begriffe", [])},
                  open(os.path.join(ROOT, "wissen", "begriffe.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    else:
        # Bestehende Schwerpunkte & Begriffe behalten, nur neue Begriffe ergänzen
        beg_path = os.path.join(ROOT, "wissen", "begriffe.json")
        if os.path.exists(beg_path):
            bdoc = json.load(open(beg_path, encoding="utf-8"))
            blist = bdoc.setdefault("begriffe", [])
            ex_ids = {b.get("id") for b in blist}
            for nb in cfg.get("begriffe", []):
                if nb.get("id") not in ex_ids:
                    blist.append(nb)
                    ex_ids.add(nb.get("id"))
            json.dump(bdoc, open(beg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    fdir = os.path.join(ROOT, "forschung")
    w0, p0, a0, g0, n0, o0 = (_naechste_paket_nr(x) for x in ("W", "P", "A", "G", "N", "O"))
    seen_q = set(verlauf.get("queries", {}).keys())
    neue_q = []

    def _is_dup_q(q_str: str) -> bool:
        k = re.sub(r"\s+", " ", (q_str or "").strip().lower())
        if not k or k in seen_q:
            return True
        seen_q.add(k)
        neue_q.append(k)
        return False

    n_written = 0
    with open(os.path.join(fdir, "themen_wissen.tsv"), "w", encoding="utf-8") as f:
        f.write("# nr\tsuchbegriffe\turls\twozu\n")
        if "wissen" in quellen:
            idx = 0
            for w in cfg.get("themen_wissen", []):
                if _is_dup_q(w.get("suchbegriffe", "") + " " + w.get("urls", "")):
                    continue
                f.write(f"W{w0 + idx:02d}\t{w.get('suchbegriffe','')}\t{w.get('urls','')}\t{w.get('wozu','')}\n")
                idx += 1; n_written += 1
    with open(os.path.join(fdir, "themen_patente.tsv"), "w", encoding="utf-8") as f:
        f.write("# nr\tinhaber\tquery\twozu\n")
        if "patente" in quellen:
            idx = 0
            for p in cfg.get("themen_patente", []):
                if _is_dup_q(p.get("query", "")):
                    continue
                f.write(f"P{p0 + idx:02d}\t\t{p.get('query','')}\t{p.get('wozu','')}\n")
                idx += 1; n_written += 1
    with open(os.path.join(fdir, "themen_arxiv.tsv"), "w", encoding="utf-8") as f:
        f.write("# nr\tsuchquery\tn\twozu\n")
        if "arxiv" in quellen:
            idx = 0
            for a in cfg.get("themen_arxiv", []):
                if _is_dup_q(a.get("query", "")):
                    continue
                f.write(f"A{a0 + idx:02d}\t{a.get('query','')}\t{a.get('n',4)}\t{a.get('wozu','')}\n")
                idx += 1; n_written += 1
    with open(os.path.join(fdir, "themen_gesetze.tsv"), "w", encoding="utf-8") as f:
        f.write("# nr\tsuchbegriffe\turls\twozu\n")
        if "gesetze" in quellen:
            idx = 0
            for g in cfg.get("themen_gesetze", []):
                if _is_dup_q(g.get("suchbegriffe", "") + " " + g.get("urls", "")):
                    continue
                f.write(f"G{g0 + idx:02d}\t{g.get('suchbegriffe','')}\t{g.get('urls','')}\t{g.get('wozu','')}\n")
                idx += 1; n_written += 1
    with open(os.path.join(fdir, "themen_standards.tsv"), "w", encoding="utf-8") as f:
        f.write("# nr\tquelle_org\tsuchbegriffe\turls\twozu\n")
        if "standards" in quellen:
            idx = 0
            for n in cfg.get("themen_standards", []):
                if _is_dup_q(n.get("suchbegriffe", "") + " " + n.get("urls", "")):
                    continue
                f.write(f"N{n0 + idx:02d}\t{n.get('org','NASA/ESA/DoD')}\t{n.get('suchbegriffe','')}\t{n.get('urls','')}\t{n.get('wozu','')}\n")
                idx += 1; n_written += 1
    with open(os.path.join(fdir, "themen_oss.tsv"), "w", encoding="utf-8") as f:
        f.write("# nr\tquery\tn\twozu\n")
        if "oss" in quellen:
            idx = 0
            for o in cfg.get("themen_oss", []):
                if _is_dup_q(o.get("query", "")):
                    continue
                f.write(f"O{o0 + idx:02d}\t{o.get('query','')}\t{o.get('n',3)}\t{o.get('wozu','')}\n")
                idx += 1; n_written += 1
    _merke_verlauf(queries=neue_q)

    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "obsidian_graph.py")], check=False)
    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
    return {
        "name": proj["name"],
        "schwerpunkte": len(cfg.get("schwerpunkte", [])),
        "begriffe": len(cfg.get("begriffe", [])),
        "pakete": n_written,
    }


_QUEUE_PATH = os.path.join(ROOT, "wissen", "warteschlange.json")
_QUEUE_ACTIVE = False
_RUN_LOCK = threading.Lock()


def _ist_lauf_aktiv() -> bool:
    if _RUN_PROC and _RUN_PROC.poll() is None:
        return True
    chk = subprocess.run(["pgrep", "-f", os.path.join(ROOT, "forschung", "lauf.sh")], capture_output=True)
    return chk.returncode == 0


def _starte_lauf_sicher(lauf_art: str, env: dict):
    """Thread-sicherer Einzelstart von lauf.sh (verhindert parallele Doppelstarts)."""
    global _RUN_PROC
    with _RUN_LOCK:
        if _ist_lauf_aktiv():
            return None
        stop_f = os.path.join(ROOT, "forschung", "STOP")
        if os.path.exists(stop_f):
            os.remove(stop_f)
        _RUN_PROC = subprocess.Popen(
            ["/bin/bash", os.path.join(ROOT, "forschung", "lauf.sh"), lauf_art],
            cwd=os.path.join(ROOT, "forschung"),
            env=env,
        )
        return _RUN_PROC


def _starte_warteschlange():
    global _QUEUE_ACTIVE
    if _QUEUE_ACTIVE:
        return
    _QUEUE_ACTIVE = True

    def _worker():
        global _RUN_PROC, _QUEUE_ACTIVE
        import time
        try:
            while True:
                while _ist_lauf_aktiv():
                    time.sleep(5)
                q = json.load(open(_QUEUE_PATH, encoding="utf-8")) if os.path.exists(_QUEUE_PATH) else []
                if not q:
                    return
                item = q.pop(0)
                json.dump(q, open(_QUEUE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                try:
                    proj = json.load(open(os.path.join(ROOT, "wissen", "projekt.json"), encoding="utf-8"))
                    res = auto_setup(
                        item["query"], proj.get("standort", ""), proj.get("foerderaufruf", ""),
                        item.get("modell") or DEFAULT_MODEL, proj.get("quellen"), proj.get("zwecke"), proj.get("sprachen"),
                        min_pakete_pro_quelle=2, append_only=True,
                    )
                    if res.get("pakete", 0) > 0:
                        stop_f = os.path.join(ROOT, "forschung", "STOP")
                        if os.path.exists(stop_f):
                            os.remove(stop_f)
                        env = os.environ.copy()
                        env["MAX_MINUTEN"] = "30"
                        env["MAX_PAKETE"] = "4"
                        env["MODELL"] = item.get("modell") or DEFAULT_MODEL
                        _RUN_PROC = subprocess.Popen(["/bin/bash", os.path.join(ROOT, "forschung", "lauf.sh"), "alle"], cwd=os.path.join(ROOT, "forschung"), env=env)
                except Exception:
                    pass
        finally:
            _QUEUE_ACTIVE = False

    threading.Thread(target=_worker, daemon=True).start()


def _artikel_recherche_fuer_knoten(nid: str, label: str, max_arxiv: int = 6, max_web: int = 4) -> dict:
    """Sucht gezielt arXiv-Paper (Atom API) und Web-/Fachartikel zu einem angeklickten Knoten,
    übersetzt Titel/Abstract ins Deutsche, speichert sie als echte ART:*-Knoten in DB & Graph
    und verknüpft sie direkt mit dem Ausgangsknoten."""
    import hashlib
    import urllib.parse
    import xml.etree.ElementTree as ET

    proj = json.load(open(os.path.join(ROOT, "wissen", "projekt.json"), encoding="utf-8"))
    thema = proj.get("thema", "") or "nuclear fusion"
    en_kw = _uebersetze_suchbegriff(label, "en") or label
    if len(en_kw.split()) <= 2 and "fusion" not in en_kw.lower() and "stellarator" not in en_kw.lower() and "tokamak" not in en_kw.lower():
        q_arxiv = f"{en_kw} fusion"
    else:
        q_arxiv = en_kw

    verlauf = _lade_verlauf()
    seen_urls = set((verlauf.get("urls") or {}).keys())
    orig_dir = os.path.join(ROOT, "dokumente", "original")
    os.makedirs(orig_dir, exist_ok=True)
    os.makedirs(os.path.join(ROOT, "forschung", "recherche_ablage"), exist_ok=True)

    con_a = sqlite3.connect(os.path.join(ROOT, "artikel.sqlite"), timeout=30.0)
    con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
    sp_data = json.load(open(os.path.join(ROOT, "wissen", "schwerpunkte.json"), encoding="utf-8")).get("schwerpunkte", [])
    beg_data = json.load(open(os.path.join(ROOT, "wissen", "begriffe.json"), encoding="utf-8")).get("begriffe", [])

    neue_treffer, skip_cnt = [], 0
    neue_urls = []

    def _add_article(did: str, titel_raw: str, autoren: str, jahr: int, journal: str, url: str, abstract_raw: str, full_raw: str):
        nonlocal skip_cnt
        kid = "ART:" + did
        exists = con_a.execute("SELECT 1 FROM articles WHERE doi=?", (did,)).fetchone()
        if exists:
            # Auch bei vorhandenem Artikel Kante zum angeklickten Knoten sicherstellen
            if nid and nid != kid:
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, kid, "artikelrecherche", 2.0))
            skip_cnt += 1
            return False

        # Original read-only sichern
        open(os.path.join(orig_dir, f"{did}.txt"), "w", encoding="utf-8").write(full_raw)
        # Schnelle DE-Übersetzung von Titel & Kurzfassung für den Graphen
        titel_de = titel_raw
        abst_de = abstract_raw
        try:
            tr = _ollama_chat([{"role": "user", "content": (
                f"Übersetze Titel und Kurzfassung dieses Fachartikels ins DEUTSCHE.\n"
                f"Format exakt:\nTITEL: <deutscher Titel>\nKURZ: <deutsche Kurzfassung (2-3 Sätze)>\n\n"
                f"Titel: {titel_raw}\nAbstract: {abstract_raw[:1600]}"
            )}], num_predict=500, temperature=0.1)
            mt = re.search(r"TITEL:\s*(.+)", tr)
            mk = re.search(r"KURZ:\s*([\s\S]+)", tr)
            if mt:
                titel_de = mt.group(1).strip()[:160]
            if mk:
                abst_de = mk.group(1).strip()[:600]
        except Exception:
            pass

        con_a.execute(
            "INSERT OR REPLACE INTO articles VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (did, titel_de, autoren[:160], jahr, journal, url, "", 0, len(full_raw.split()), abst_de, full_raw),
        )
        meta = {
            "journal": journal,
            "url": url,
            "abstract": abst_de,
            "relevanz": 8,
            "beifang": False,
            "orig_laenge": len(full_raw),
            "voll_uebersetzt": False,
            "quelle_knoten": nid,
        }
        con_w.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (kid, "artikel", titel_de[:32], did, titel_de, jahr, json.dumps(meta, ensure_ascii=False)),
        )
        if nid and nid != kid:
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, kid, "artikelrecherche", 2.0))

        # Passende Begriffe & Schwerpunkte verknüpfen
        blob = f"{titel_de} {abst_de} {titel_raw} {abstract_raw}".lower()
        sp_linked = False
        for b in beg_data:
            terms = [s.lower() for s in ([b.get("label", "")] + list(b.get("syn", []))) if s and len(s.strip()) >= 3]
            if any(t in blob for t in terms):
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "BEG:" + b["id"], "begriff", 1.5))
                for sp_id in b.get("sch", b.get("sp", [])):
                    con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "SCH:" + sp_id, "thematisiert", 1.5))
                    sp_linked = True
        if nid.startswith("SCH:"):
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, nid, "thematisiert", 2.0))
            sp_linked = True
        elif nid.startswith("PROB:"):
            sp_linked = True
        if not sp_linked and sp_data:
            best_sid, best_sc = sp_data[0]["id"], -1
            for sp in sp_data:
                toks = [t for t in re.findall(r"[a-zäöüß]{4,}", (sp.get("name", "") + " " + sp.get("frage", "")).lower())]
                sc = sum(1 for t in set(toks) if t in blob)
                if sc > best_sc:
                    best_sid, best_sc = sp["id"], sc
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "SCH:" + best_sid, "thematisiert", 1.0))

        neue_urls.append(url)
        neue_treffer.append({"id": did, "kid": kid, "titel": titel_de, "quelle": journal, "url": url, "jahr": jahr})
        return True

    # 1. arXiv Atom API abfragen
    try:
        ATOM = "{http://www.w3.org/2005/Atom}"
        params = urllib.parse.urlencode({
            "search_query": f"all:{q_arxiv}",
            "start": 0, "max_results": max_arxiv,
            "sortBy": "relevance", "sortOrder": "descending",
        })
        req = urllib.request.Request(f"https://export.arxiv.org/api/query?{params}", headers={"User-Agent": "pi-tiefenrecherche/1.0"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            root = ET.fromstring(resp.read())
        for entry in root.findall(f"{ATOM}entry"):
            raw_id = entry.findtext(f"{ATOM}id", "").strip()
            aid_v = raw_id.rsplit("/abs/", 1)[-1]
            aid_base = re.sub(r"v\d+$", "", aid_v)
            if not aid_base:
                continue
            did = "ARXIV_" + aid_base.replace(".", "_").replace("/", "_")
            abs_url = f"https://arxiv.org/abs/{aid_base}"
            titel_raw = " ".join(entry.findtext(f"{ATOM}title", "").split())
            summary = " ".join(entry.findtext(f"{ATOM}summary", "").split())
            pub = entry.findtext(f"{ATOM}published", "")[:4]
            jahr = int(pub) if pub.isdigit() else 2025
            authors = ", ".join(a.findtext(f"{ATOM}name", "").strip() for a in entry.findall(f"{ATOM}author")[:4]) or "arXiv"
            full_raw = f"URL: {abs_url}\nPDF: https://arxiv.org/pdf/{aid_v}\nTitel: {titel_raw}\nAutoren: {authors}\nDatum: {entry.findtext(f'{ATOM}published','')[:10]}\n\nAbstract:\n{summary}"
            _add_article(did, titel_raw, authors, jahr, "arXiv", abs_url, summary, full_raw)
    except Exception:
        pass

    # 2. Fachartikel & Wikipedia per DuckDuckGo abfragen
    try:
        from ddgs import DDGS
        with DDGS() as ddgs:
            for r in ddgs.text(f"{q_arxiv} article OR paper OR research", region="wt-wt", max_results=max_web + 3):
                url = (r.get("href") or "").strip()
                if not url or url in seen_urls or "patents.google.com" in url or "arxiv.org" in url:
                    continue
                if len([t for t in neue_treffer if t["quelle"] != "arXiv"]) >= max_web:
                    break
                seen_urls.add(url)
                titel_raw = (r.get("title") or url).strip()
                body = (r.get("body") or "").strip()
                journal = "Wikipedia" if "wikipedia.org" in url else re.sub(r"^https?://(?:www\.)?([^/]+).*$", r"\1", url)
                did = ("WIKI_" + re.sub(r"[^A-Za-z0-9_-]+", "_", url.rstrip("/").split("/")[-1])[:28]) if journal == "Wikipedia" else ("ART_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10])
                full_raw = f"URL: {url}\nQuelle: {journal}\nTitel: {titel_raw}\n\n{body}"
                _add_article(did, titel_raw, journal, 2025, journal, url, body, full_raw)
    except Exception:
        pass

    con_a.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
    con_a.commit(); con_a.close()
    con_w.commit(); con_w.close()
    if neue_urls:
        _merke_verlauf(queries=[q_arxiv], urls=neue_urls)

    return {
        "ok": True,
        "query": q_arxiv,
        "neu": len(neue_treffer),
        "uebersprungen": skip_cnt,
        "treffer": neue_treffer,
        "meldung": f"✅ {len(neue_treffer)} neue Artikel/arXiv-Paper zu „{label}“ gefunden & in den Graphen eingebunden ({skip_cnt} bereits vorhanden).",
    }


def _starte_ziel_ueberwachung(proc, req_opts: dict, lauf_art: str):
    """Überwacht lauf.sh im Hintergrund: prüft nach Abschluss ob das Ziel (z.B. 100 Artikel / 200 Patente)
    erreicht wurde; passt sonst bis zu 2x automatisch die Suche breiter an oder fragt den Nutzer."""
    def _watch():
        global _RUN_PROC
        cur_proc = proc
        prev_cnt = -1
        while True:
            cur_proc.wait()
            if os.path.exists(os.path.join(ROOT, "forschung", "STOP")):
                z = _lade_ziel()
                if z:
                    z["status"] = "gestoppt"
                    z["meldung"] = f"⏹ Recherche manuell gestoppt ({_zaehle_bestand(z.get('typ','artikel')) - int(z.get('start_stand',0))}/{z.get('ziel',0)})."
                    _speichere_ziel(z)
                return
            z = _lade_ziel()
            if not z or not z.get("ziel"):
                return
            typ = z.get("typ", "artikel")
            ziel = int(z.get("ziel", 0))
            aktuell = max(0, _zaehle_bestand(typ) - int(z.get("start_stand", 0)))
            z["aktuell"] = aktuell
            z["prozent"] = min(100, int(round(100.0 * aktuell / max(1, ziel))))
            if aktuell >= ziel:
                z["status"] = "erreicht"
                z["meldung"] = f"✅ Ziel erreicht: {aktuell}/{ziel} {typ.capitalize()} gefunden!"
                _speichere_ziel(z)
                return
            runde = int(z.get("runde", 1))
            max_r = int(z.get("max_runden", 3))
            if runde >= max_r or (prev_cnt >= 0 and aktuell <= prev_cnt):
                z["status"] = "nachfrage"
                z["meldung"] = (
                    f"⚠️ Ziel noch nicht erreicht ({aktuell}/{ziel} {typ.capitalize()} nach Runde {runde}/{max_r}). "
                    "Soll ich die Suche mit breiteren Oberbegriffen, mehr Sprachen (EN/ZH/JA/KO/FR) oder anderen Quellen fortsetzen?"
                )
                _speichere_ziel(z)
                return
            prev_cnt = aktuell
            z["runde"] = runde + 1
            z["status"] = "anpassung"
            z["meldung"] = f"🔄 Erst {aktuell}/{ziel} {typ.capitalize()} – passe Suche für Runde {runde + 1}/{max_r} automatisch breiter an…"
            _speichere_ziel(z)
            try:
                fehlend = ziel - aktuell
                extra = (
                    f"Es wurden erst {aktuell} von {ziel} gewünschten {typ} gefunden ({fehlend} fehlen noch). "
                    "Erweitere die Suche deutlich breiter: nutze verwandte Oberbegriffe, Teilkomponenten, "
                    "internationale Synonyme (EN, ZH, JA, KO, FR) und angrenzende Forschungsfelder."
                )
                spr = list(dict.fromkeys((req_opts.get("sprachen") or ["de", "en", "zh"]) + ["en", "zh", "ja", "ko", "fr"]))
                res = auto_setup(
                    z["thema"], req_opts.get("standort", ""), req_opts.get("foerderaufruf", ""),
                    req_opts.get("modell") or DEFAULT_MODEL, req_opts.get("quellen"), req_opts.get("zwecke"), spr,
                    min_pakete_pro_quelle=min(8, max(3, fehlend // 12)),
                    extra_hinweis=extra,
                )
                if res.get("pakete", 0) == 0:
                    z["status"] = "nachfrage"
                    z["meldung"] = (
                        f"⚠️ Keine neuen eindeutigen Suchpakete mehr generierbar ({aktuell}/{ziel} {typ.capitalize()}). "
                        "Bitte nenne mir im Chat weitere Aspekte oder breitere Suchbegriffe."
                    )
                    _speichere_ziel(z)
                    return
                env = os.environ.copy()
                env["MAX_MINUTEN"] = str(req_opts.get("max_minuten") or 60)
                env["MAX_PAKETE"] = str(req_opts.get("max_pakete") or 0)
                env["PATENTE_PRO_PAKET"] = str(req_opts.get("pat_pro_pak") or 12)
                env["MODELL"] = req_opts.get("modell") or DEFAULT_MODEL
                z["status"] = "laeuft"
                z["meldung"] = f"🚀 Runde {runde + 1}/{max_r} gestartet (+{res['pakete']} neue breitere Pakete)…"
                _speichere_ziel(z)
                cur_proc = subprocess.Popen(["/bin/bash", os.path.join(ROOT, "forschung", "lauf.sh"), lauf_art], cwd=os.path.join(ROOT, "forschung"), env=env)
                _RUN_PROC = cur_proc
            except Exception as e:
                z["status"] = "nachfrage"
                z["meldung"] = f"⚠️ Automatische Suchanpassung abgebrochen ({e}). Soll ich mit anderen Begriffen weiter suchen?"
                _speichere_ziel(z)
                return

    threading.Thread(target=_watch, daemon=True).start()


class Handler(http.server.BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        global _RUN_PROC
        if self.path in ("/", "/index.html"):
            if not os.path.exists(HTML_PATH):
                subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
            with open(HTML_PATH, "rb") as fh:
                b = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif self.path == "/api/health":
            models = []
            try:
                with urllib.request.urlopen(OLLAMA_TAGS, timeout=3) as resp:
                    d = json.loads(resp.read().decode("utf-8"))
                models = [m["name"] for m in d.get("models", []) if m.get("name")]
                models.sort(key=lambda m: (0 if m == DEFAULT_MODEL else 1, m))
            except Exception as exc:
                print(f"[pi_server] WARN healthcheck: {exc}", file=sys.stderr)
            with open(os.path.join(ROOT, "wissen", "projekt.json"), encoding="utf-8") as fh:
                proj = json.load(fh)
            running = bool(_RUN_PROC and _RUN_PROC.poll() is None)
            self._json({"ok": True, "ollama": bool(models), "models": models, "default": DEFAULT_MODEL, "projekt": proj, "running": running})
        elif self.path == "/api/log":
            lp = os.path.join(ROOT, "forschung", "verlauf.log")
            lines = open(lp, encoding="utf-8", errors="replace").read().splitlines()[-35:] if os.path.exists(lp) else []
            running = bool(_RUN_PROC and _RUN_PROC.poll() is None)
            if not running:
                # Auch extern gestartetes lauf.sh erkennen
                chk = subprocess.run(["pgrep", "-f", os.path.join(ROOT, "forschung", "lauf.sh")], capture_output=True)
                running = (chk.returncode == 0)
            erg_dir = os.path.join(ROOT, "forschung", "ergebnis")
            done_cnt = len([f for f in os.listdir(erg_dir) if f.endswith(".md")]) if os.path.exists(erg_dir) else 0
            con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
            n_k = con_w.execute("SELECT COUNT(*) FROM knoten").fetchone()[0]
            n_a = con_w.execute("SELECT COUNT(*) FROM aussagen").fetchone()[0]
            con_w.close()
            ziel_st = _aktueller_ziel_status(running)
            qlist = json.load(open(_QUEUE_PATH, encoding="utf-8")) if os.path.exists(_QUEUE_PATH) else []
            self._json({
                "running": running, "lines": lines, "done": done_cnt, "knoten": n_k, "aussagen": n_a,
                "ziel": ziel_st, "queue_len": len(qlist), "queue_items": [x.get("query", "") for x in qlist[:8]],
            })
        elif self.path == "/api/vorschlaege":
            vpath = os.path.join(ROOT, "wissen", "recherche_vorschlaege.json")
            vor = json.load(open(vpath, encoding="utf-8")).get("vorschlaege", []) if os.path.exists(vpath) else []
            offen = [v for v in vor if v.get("status", "offen") == "offen"]
            erledigt = [v for v in vor if v.get("status") == "freigegeben"]
            verl = _lade_verlauf()
            dok_dir = os.path.join(ROOT, "dokumente", "original")
            tot_dok = len([f for f in os.listdir(dok_dir) if f.endswith(".txt")]) if os.path.isdir(dok_dir) else 0
            de_dir = os.path.join(ROOT, "dokumente", "de")
            ang_de = len([f for f in os.listdir(de_dir) if f.endswith(".md")]) if os.path.isdir(de_dir) else 0
            ang_dok = max(len(verl.get("einzel_verarbeitet") or {}), ang_de)
            self._json({
                "offen": offen[:30], "erledigt": erledigt[-20:][::-1],
                "gesamt": len(vor), "einzel_gesamt": tot_dok, "einzel_angereichert": ang_dok,
            })
        else:
            self.send_error(404)

    def do_POST(self):
        global _RUN_PROC
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._json({"error": "Ungültiger Content-Length-Header"}, 400)
        if n < 0 or n > MAX_BODY_BYTES:
            return self._json({"error": f"Ungültige Anfragegröße ({n} Bytes)"}, 413 if n > MAX_BODY_BYTES else 400)
        try:
            req = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._json({"error": "Ungültiges JSON"}, 400)
        try:
            if self.path == "/api/chat":
                frage = (req.get("frage") or "").strip()
                if not frage:
                    return self._json({"error": "Leere Frage"}, 400)
                # 1. Neuen Knotentyp anlegen / ergänzen & Graph neu aufbauen
                m_kt = re.search(r"(?:/knotentyp|(?:ergänze|ergaenze|lege|erstelle|füge|fuege)\s+(?:einen\s+|den\s+)?(?:weiteren\s+|neuen\s+)?knotentyp(?:\s+namens)?)\s+[\"']?([A-Za-z0-9äöüÄÖÜß _-]{2,32})[\"']?", frage, re.I)
                if m_kt:
                    raw_name = re.sub(r"\s+(?:an|hinzu|mit\s+farbe.*|und\s+bau.*)$", "", m_kt.group(1), flags=re.I).strip()
                    key = re.sub(r"[^a-z0-9_]+", "_", raw_name.lower()).strip("_") or "typ_neu"
                    m_col = re.search(r"(#[0-9a-fA-F]{6})", frage)
                    palette = ["#e879f9", "#38bdf8", "#fb7185", "#a3e635", "#fb923c", "#facc15", "#22d3ee"]
                    kt_path = os.path.join(ROOT, "wissen", "knotentypen.json")
                    kt_data = json.load(open(kt_path, encoding="utf-8")) if os.path.exists(kt_path) else {"typen": {}}
                    farbe = m_col.group(1) if m_col else palette[len(kt_data.get("typen", {})) % len(palette)]
                    kt_data.setdefault("typen", {})[key] = {"name": raw_name, "farbe": farbe, "r": 9}
                    json.dump(kt_data, open(kt_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "obsidian_graph.py")], check=False)
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "export_windows.py")], check=False)
                    return self._json({
                        "antwort": f"✅ **Neuer Knotentyp ergänzt:** `{key}` (**{raw_name}**, Farbe `{farbe}`) in `wissen/knotentypen.json`.\n- **Wissensgraph & Windows-Export** wurden sofort neu berechnet.\n- Seite lädt automatisch neu…",
                        "quellen_db": [], "quellen_web": [], "reload": True,
                    })
                # 1b. Neuen Schwerpunkt ergänzen (z.B. "ergänze den schwerpunkt Plasma") & Graph neu berechnen
                m_sp = re.search(r"(?:/schwerpunkt|(?:ergänze|ergaenze|lege|erstelle|füge|fuege)\s+(?:einen\s+|den\s+)?(?:weiteren\s+|neuen\s+)?schwerpunkt(?:\s+namens)?)\s+[\"']?([A-Za-z0-9äöüÄÖÜß _-]{2,60})[\"']?", frage, re.I)
                if m_sp:
                    sp_name = re.sub(r"\s+(?:an|hinzu|und\s+bau.*|und\s+berechne.*)$", "", m_sp.group(1), flags=re.I).strip(" .?!")
                    sp_path = os.path.join(ROOT, "wissen", "schwerpunkte.json")
                    sp_doc = json.load(open(sp_path, encoding="utf-8")) if os.path.exists(sp_path) else {"schwerpunkte": []}
                    sp_list = sp_doc.setdefault("schwerpunkte", [])
                    existing = [s for s in sp_list if s.get("name", "").lower() == sp_name.lower()]
                    if existing:
                        sp_id = existing[0]["id"]
                    else:
                        nums = [int(m.group(1)) for s in sp_list for m in [re.match(r"^S(\d+)$", s.get("id", ""))] if m]
                        sp_id = f"S{(max(nums) if nums else 0) + 1:02d}"
                        sp_list.append({
                            "id": sp_id,
                            "name": sp_name,
                            "frage": f"Welche technischen Konzepte, Patente und Erkenntnisse gibt es zu {sp_name}?",
                            "prioritaet": 2,
                            "felder": ["A"],
                            "rationale": f"Per PI-Chat ergänzter Schwerpunkt ({sp_name}).",
                            "offene_fragen": [f"Stand der Technik und Kernherausforderungen bei {sp_name}?"],
                        })
                        json.dump(sp_doc, open(sp_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                    # Passenden Start-Begriff inkl. EN-Synonym in wissen/begriffe.json ergänzen, damit der Graph sofort verknüpft
                    beg_path = os.path.join(ROOT, "wissen", "begriffe.json")
                    beg_doc = json.load(open(beg_path, encoding="utf-8")) if os.path.exists(beg_path) else {"begriffe": []}
                    beg_list = beg_doc.setdefault("begriffe", [])
                    bid = "B_" + re.sub(r"[^a-z0-9_]+", "_", sp_name.lower()).strip("_")[:24]
                    if not any(b.get("id") == bid or b.get("label", "").lower() == sp_name.lower() for b in beg_list):
                        en_syn = _uebersetze_suchbegriff(sp_name, "en")
                        syns = [s for s in dict.fromkeys([sp_name, sp_name.lower(), en_syn]) if s]
                        beg_list.append({"id": bid, "label": sp_name, "syn": syns, "sch": [sp_id]})
                        json.dump(beg_doc, open(beg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "obsidian_graph.py")], check=False)
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "export_windows.py")], check=False)
                    return self._json({
                        "antwort": f"✅ **Schwerpunkt ergänzt:** `{sp_id}` – **{sp_name}** (in `wissen/schwerpunkte.json` & Start-Begriff in `wissen/begriffe.json`).\n- **Wissensgraph** (inkl. Ähnlichkeits-Koppelung) & **Windows-Export** wurden sofort neu berechnet.\n- Seite lädt automatisch neu…",
                        "quellen_db": [], "quellen_web": [], "reload": True,
                    })
                # 2. Graph direkt neu aufbauen (/rebuild, bau den graph neu auf)
                if re.search(r"^(?:/rebuild|bau(?:e)?\s+(?:den\s+)?graph\s+neu|graph\s+neu\s+(?:auf)?bauen|aktualisiere\s+(?:den\s+)?graph)", frage, re.I):
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "obsidian_graph.py")], check=False)
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
                    subprocess.run(["python3", os.path.join(ROOT, "pipeline", "export_windows.py")], check=False)
                    return self._json({
                        "antwort": "✅ **Wissensgraph & Windows-Export neu aufgebaut** (`obsidian_graph.py` → `graph_builder.py` → `export_windows.py`). Seite lädt neu…",
                        "quellen_db": [], "quellen_web": [], "reload": True,
                    })
                auftrag = _erkenne_recherche_auftrag(frage)
                if auftrag:
                    thema_txt = auftrag["thema"]
                    max_min = int(req.get("max_minuten") or 60)
                    max_pak = int(req.get("max_pakete") or 0)
                    m_p = re.search(r"\b(\d+)\s*paket", frage, re.I)
                    m_m = re.search(r"\b(\d+)\s*(?:min|stunde|h)\b", frage, re.I)
                    if m_p:
                        max_pak, max_min = int(m_p.group(1)), 0
                    elif m_m:
                        val = int(m_m.group(1))
                        max_min = val * 60 if any(u in m_m.group(0).lower() for u in ("stunde", "h")) else val
                        max_pak = 0
                    quellen_req = ["patente"] if auftrag["nur_patente"] else req.get("quellen")
                    pat_pro_pak = 6
                    min_pak = 3
                    if auftrag["nur_patente"] and auftrag["ziel_n"] >= 20:
                        pat_pro_pak = min(15, max(8, auftrag["ziel_n"] // 10))
                        min_pak = min(14, max(4, (auftrag["ziel_n"] + pat_pro_pak - 1) // pat_pro_pak))
                    res = auto_setup(
                        thema_txt, req.get("standort", ""), req.get("foerderaufruf", ""),
                        req.get("modell") or DEFAULT_MODEL, quellen_req, req.get("zwecke"), req.get("sprachen"),
                        min_pakete_pro_quelle=min_pak,
                    )
                    env = os.environ.copy()
                    env["MAX_MINUTEN"] = str(max_min)
                    env["MAX_PAKETE"] = str(max_pak)
                    env["PATENTE_PRO_PAKET"] = str(pat_pro_pak)
                    env["MODELL"] = req.get("modell") or DEFAULT_MODEL
                    stop_f = os.path.join(ROOT, "forschung", "STOP")
                    if os.path.exists(stop_f):
                        os.remove(stop_f)
                    lauf_art = "patente" if auftrag["nur_patente"] else "alle"
                    if _ist_lauf_aktiv():
                        qlist = json.load(open(_QUEUE_PATH, encoding="utf-8")) if os.path.exists(_QUEUE_PATH) else []
                        if not any(x.get("query", "").lower() == thema_txt.lower() for x in qlist):
                            qlist.append({"id": "CHAT_" + str(len(qlist) + 1), "query": thema_txt, "modell": req.get("modell") or DEFAULT_MODEL})
                            json.dump(qlist, open(_QUEUE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                        _starte_warteschlange()
                        return self._json({
                            "antwort": f"⏳ **Es läuft bereits eine Recherche.**\nDein Auftrag **„{thema_txt}“** wurde sicher in die Warteschlange (Platz {len(qlist)}) eingereiht und startet automatisch danach.",
                            "quellen_db": [], "quellen_web": [], "started_run": True,
                        })
                    ziel_n = int(auftrag.get("ziel_n") or 0)
                    ziel_typ = auftrag.get("ziel_typ") or ("patente" if auftrag["nur_patente"] else "artikel")
                    if ziel_n > 0:
                        _speichere_ziel({
                            "aktiv": True,
                            "thema": thema_txt,
                            "typ": ziel_typ,
                            "ziel": ziel_n,
                            "start_stand": _zaehle_bestand(ziel_typ),
                            "aktuell": 0,
                            "prozent": 0,
                            "runde": 1,
                            "max_runden": 3,
                            "status": "laeuft",
                            "meldung": f"🚀 Runde 1/3 gestartet – Ziel: {ziel_n} {ziel_typ.capitalize()} zu „{thema_txt}“",
                            "lauf_art": lauf_art,
                        })
                    _RUN_PROC = _starte_lauf_sicher(lauf_art, env)
                    if not _RUN_PROC:
                        return self._json({"antwort": "⏳ Es läuft bereits eine Recherche – bitte kurz warten.", "quellen_db": [], "quellen_web": [], "started_run": True})
                    if ziel_n > 0:
                        _starte_ziel_ueberwachung(_RUN_PROC, {
                            "standort": req.get("standort", ""),
                            "foerderaufruf": req.get("foerderaufruf", ""),
                            "modell": req.get("modell") or DEFAULT_MODEL,
                            "quellen": quellen_req,
                            "zwecke": req.get("zwecke"),
                            "sprachen": req.get("sprachen"),
                            "max_minuten": max_min,
                            "max_pakete": max_pak,
                            "pat_pro_pak": pat_pro_pak,
                        }, lauf_art)
                    lim_lbl = f"{max_pak} Pakete" if max_pak else (f"{max_min} min" if max_min else "unbegrenzt")
                    pat_info = f" (à bis zu {pat_pro_pak} Patente pro Paket)" if auftrag["nur_patente"] else ""
                    ziel_info = f"\n- **Zielverfolgung aktiv:** `0 / {ziel_n} {ziel_typ.capitalize()}` (automatische Prüfung & Suchanpassung bei Unterschreitung)" if ziel_n > 0 else ""
                    return self._json({
                        "antwort": f"🚀 **Internet- & Tiefenrecherche gestartet:** *{res['name']}*\n- **Erzeugt:** {res['schwerpunkte']} Schwerpunkte, {res['begriffe']} Begriffe (inkl. mehrsprachiger Synonyme), {res['pakete']} Suchpakete{pat_info}{ziel_info}\n- **Limit:** {lim_lbl} (PID {_RUN_PROC.pid})\n- Alle gefundenen fremdsprachigen Artikel & Patente werden automatisch ins **Deutsche** zurückübersetzt und laufend in die Datenbank ergänzt.",
                        "quellen_db": [], "quellen_web": [], "started_run": True,
                    })
                db_ctx, q_db = suche_db(frage)
                web_ctx, q_web = suche_web(frage, sprachen=req.get("sprachen")) if req.get("web_suche") else ("", [])
                proj = json.load(open(os.path.join(ROOT, "wissen", "projekt.json"), encoding="utf-8"))
                sys_p = (
                    f"Du bist PI, der lokale Forschungs- & Datenbank-Assistent für das Projekt '{proj.get('name')}'. "
                    "Du HAST aktiven Lesezugriff auf die lokale SQLite-Datenbank (Ergebnisse stehen unter === DATENBANK ===) "
                    "und – sofern im Abschnitt === WEB === Treffer stehen – auch auf mehrsprachige Live-Websuche (DE/EN/ZH/...). "
                    "Behaupte niemals pauschal, keinen Datenbank- oder Webzugriff zu haben. "
                    "Übersetze ALLE fremdsprachigen Web-, Patent- und Artikelinhalte vollständig und präzise ins DEUTSCHE. "
                    "Wenn der Nutzer einen neuen Schwerpunkt oder Knotentyp ergänzen will, weise auf 'ergänze den schwerpunkt <Name>' / 'ergänze den knotentyp <Name>' hin. "
                    "Bei FTO-/Patentfragen: nur Claims heranziehen und als 'Indiz, keine Rechtsberatung' kennzeichnen."
                )
                msgs = [{"role": "system", "content": sys_p}]
                for m in (req.get("history") or [])[-6:]:
                    if m.get("role") in ("user", "assistant"):
                        msgs.append({"role": m["role"], "content": str(m.get("content", ""))[:1500]})
                msgs.append({"role": "user", "content": f"=== DATENBANK ===\n{db_ctx or '(keine Treffer)'}\n\n=== WEB ===\n{web_ctx or ('(keine Web-Treffer)' if req.get('web_suche') else '(Websuche im UI deaktiviert)')}\n\n=== FRAGE ===\n{frage}"})
                ant = _ollama_chat(msgs, modell=req.get("modell"))
                self._json({"antwort": ant, "quellen_db": q_db, "quellen_web": q_web})
            elif self.path == "/api/setup":
                res = auto_setup(
                    req.get("thema", ""), req.get("standort", ""), req.get("foerderaufruf", ""),
                    req.get("modell") or DEFAULT_MODEL, req.get("quellen"), req.get("zwecke"), req.get("sprachen"),
                )
                self._json({"ok": True, **res})
            elif self.path == "/api/stop":
                open(os.path.join(ROOT, "forschung", "STOP"), "w").close()
                self._json({"ok": True, "status": "STOP gesetzt (beendet nach aktuellem Paket)"})
            elif self.path == "/api/translate_full":
                did = (req.get("id") or "").strip()
                did = re.sub(r"^(?:PAT:|ART:)", "", did)
                if not did:
                    return self._json({"error": "Keine Dokument-ID angegeben"}, 400)
                import sys
                pdir = os.path.join(ROOT, "pipeline")
                if pdir not in sys.path:
                    sys.path.insert(0, pdir)
                import einzel_pipeline
                res = einzel_pipeline.voll_uebersetzen(did)
                subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
                self._json(res)
            elif self.path == "/api/artikel_recherche":
                nid = (req.get("id") or "").strip()
                label = (req.get("titel") or req.get("label") or nid).strip()
                if not label:
                    return self._json({"error": "Kein Knoten/Suchbegriff angegeben"}, 400)
                res = _artikel_recherche_fuer_knoten(nid, label, max_arxiv=int(req.get("max_arxiv") or 6), max_web=int(req.get("max_web") or 4))
                subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
                self._json(res)
            elif self.path == "/api/approve_vorschlag":
                vid = (req.get("id") or "").strip()
                action = (req.get("action") or "approve").strip()
                vpath = os.path.join(ROOT, "wissen", "recherche_vorschlaege.json")
                vdoc = json.load(open(vpath, encoding="utf-8")) if os.path.exists(vpath) else {"vorschlaege": []}
                hit = None
                for v in vdoc.get("vorschlaege", []):
                    if v.get("id") == vid:
                        hit = v
                        v["status"] = "ignoriert" if action == "ignore" else "freigegeben"
                        if action != "ignore":
                            v["wiederholungen"] = int(v.get("wiederholungen") or 0) + (1 if req.get("repeat") else 0)
                        break
                if not hit:
                    return self._json({"error": "Vorschlag nicht gefunden"}, 404)
                json.dump(vdoc, open(vpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                if action == "ignore":
                    return self._json({"ok": True, "status": "ignoriert"})
                q_thema = hit.get("query", "")
                if _ist_lauf_aktiv():
                    qlist = json.load(open(_QUEUE_PATH, encoding="utf-8")) if os.path.exists(_QUEUE_PATH) else []
                    if any(x.get("id") == vid or x.get("query", "").lower() == q_thema.lower() for x in qlist):
                        return self._json({"ok": True, "started": True, "queued": True, "query": q_thema, "meldung": f"⏳ „{q_thema}“ befindet sich bereits in der Warteschlange."})
                    qlist.append({"id": vid, "query": q_thema, "modell": req.get("modell") or DEFAULT_MODEL})
                    json.dump(qlist, open(_QUEUE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                    _starte_warteschlange()
                    return self._json({
                        "ok": True, "started": True, "queued": True, "query": q_thema, "pakete": 0,
                        "meldung": f"⏳ Lauf aktiv – „{q_thema}“ wurde in die Warteschlange (Platz {len(qlist)}) eingereiht und startet automatisch nacheinander.",
                    })
                proj = json.load(open(os.path.join(ROOT, "wissen", "projekt.json"), encoding="utf-8"))
                res = auto_setup(
                    q_thema, proj.get("standort", ""), proj.get("foerderaufruf", ""),
                    req.get("modell") or DEFAULT_MODEL, proj.get("quellen"), proj.get("zwecke"), proj.get("sprachen"),
                    min_pakete_pro_quelle=2, append_only=True,
                )
                stop_f = os.path.join(ROOT, "forschung", "STOP")
                if os.path.exists(stop_f):
                    os.remove(stop_f)
                env = os.environ.copy()
                env["MAX_MINUTEN"] = "30"
                env["MAX_PAKETE"] = "4"
                env["MODELL"] = req.get("modell") or DEFAULT_MODEL
                _RUN_PROC = subprocess.Popen(["/bin/bash", os.path.join(ROOT, "forschung", "lauf.sh"), "alle"], cwd=os.path.join(ROOT, "forschung"), env=env)
                self._json({
                    "ok": True, "started": True, "query": q_thema, "pakete": res.get("pakete", 0),
                    "meldung": f"🚀 Tiefenrecherche gestartet für „{q_thema}“ ({res.get('pakete', 0)} Pakete, PID {_RUN_PROC.pid}).",
                })
            elif self.path == "/api/expand_search":
                z = _lade_ziel()
                if not z or not z.get("thema"):
                    return self._json({"error": "Kein aktives Recherche-Ziel vorhanden"}, 400)
                typ = z.get("typ", "artikel")
                ziel = int(z.get("ziel", 50))
                aktuell = max(0, _zaehle_bestand(typ) - int(z.get("start_stand", 0)))
                fehlend = max(10, ziel - aktuell)
                proj = json.load(open(os.path.join(ROOT, "wissen", "projekt.json"), encoding="utf-8"))
                quellen_all = ["patente"] if z.get("lauf_art") == "patente" else ["wissen", "patente", "arxiv", "gesetze", "standards", "oss"]
                spr = ["de", "en", "zh", "ja", "ko", "fr"]
                extra = (
                    f"Nutzer wünscht explizit eine noch breitere Suche, da erst {aktuell}/{ziel} {typ} vorliegen ({fehlend} fehlen). "
                    "Nutze deutlich breitere Oberbegriffe, internationale Synonyme, angrenzende Technologien und vermeide alle bisherigen Queries."
                )
                res = auto_setup(
                    z["thema"], proj.get("standort", ""), proj.get("foerderaufruf", ""),
                    req.get("modell") or DEFAULT_MODEL, quellen_all, proj.get("zwecke"), spr,
                    min_pakete_pro_quelle=min(10, max(4, fehlend // 10)), extra_hinweis=extra,
                )
                stop_f = os.path.join(ROOT, "forschung", "STOP")
                if os.path.exists(stop_f):
                    os.remove(stop_f)
                env = os.environ.copy()
                env["MAX_MINUTEN"] = str(req.get("max_minuten") or 60)
                env["MAX_PAKETE"] = str(req.get("max_pakete") or 0)
                env["PATENTE_PRO_PAKET"] = "15"
                env["MODELL"] = req.get("modell") or DEFAULT_MODEL
                z["runde"] = int(z.get("runde", 1)) + 1
                z["max_runden"] = max(int(z.get("max_runden", 3)), z["runde"] + 1)
                z["status"] = "laeuft"
                z["meldung"] = f"🚀 Erweiterte Runde {z['runde']} gestartet (+{res['pakete']} breitere Pakete)…"
                _speichere_ziel(z)
                lauf_art = z.get("lauf_art", "alle")
                _RUN_PROC = subprocess.Popen(["/bin/bash", os.path.join(ROOT, "forschung", "lauf.sh"), lauf_art], cwd=os.path.join(ROOT, "forschung"), env=env)
                _starte_ziel_ueberwachung(_RUN_PROC, {
                    "standort": proj.get("standort", ""), "foerderaufruf": proj.get("foerderaufruf", ""),
                    "modell": env["MODELL"], "quellen": quellen_all, "zwecke": proj.get("zwecke"), "sprachen": spr,
                    "max_minuten": 60, "max_pakete": 0, "pat_pro_pak": 15,
                }, lauf_art)
                self._json({"ok": True, "pakete": res["pakete"], "runde": z["runde"], "status": z["meldung"]})
            elif self.path == "/api/save_note":
                titel = (req.get("titel") or "PI-Chat-Notiz").strip()[:120]
                text = (req.get("text") or "").strip()
                if not text:
                    return self._json({"error": "Leerer Text"}, 400)
                import time
                nid = "CHAT_" + str(int(time.time()))
                con_a = sqlite3.connect(os.path.join(ROOT, "artikel.sqlite"), timeout=30.0)
                con_a.execute(
                    "INSERT OR REPLACE INTO articles VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (nid, titel, "PI-Chat", 2026, "PI-Dialog", "", "", 0, len(text.split()), text[:400], text),
                )
                con_a.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
                con_a.commit(); con_a.close()
                con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
                con_w.execute(
                    "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
                    ("ART:" + nid, "artikel", titel[:40], nid, titel, 2026, json.dumps({"journal": "PI-Chat", "abstract": text[:300]}, ensure_ascii=False)),
                )
                sp_rows = con_w.execute("SELECT id, name FROM schwerpunkte ORDER BY id").fetchall()
                best_sp = sp_rows[0][0] if sp_rows else "S01"
                if sp_rows:
                    bl = (titel + " " + text[:1500]).lower()
                    best_sc = -1
                    for sid, sname in sp_rows:
                        toks = [t for t in re.findall(r"[a-zäöüß]{4,}", (sname or "").lower())]
                        sc = sum(1 for t in set(toks) if t in bl)
                        if sc > best_sc:
                            best_sp, best_sc = sid, sc
                    con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("ART:" + nid, "SCH:" + best_sp, "thematisiert", 1.5))
                con_w.execute("INSERT INTO aussagen (schwerpunkt, text, typ, quelle_artikel, verifiziert) VALUES (?,?,?,?,1)", (best_sp, text[:300], "chat", nid))
                con_w.commit(); con_w.close()
                obs_f = os.path.join(ROOT, "obsidian", "10_Wissen", f"{nid}.md")
                os.makedirs(os.path.dirname(obs_f), exist_ok=True)
                open(obs_f, "w", encoding="utf-8").write(f"---\ntyp: chat\nid: {nid}\ntitel: \"{titel}\"\n---\n\n# {titel}\n\n{text}\n")
                subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
                self._json({"ok": True, "id": nid})
            elif self.path == "/api/delete_node":
                nid = (req.get("id") or "").strip()
                if not nid:
                    return self._json({"error": "Keine ID"}, 400)
                con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
                con_w.execute("DELETE FROM knoten WHERE id=?", (nid,))
                con_w.execute("DELETE FROM kanten WHERE von=? OR zu=?", (nid, nid))
                if nid.startswith("SCH:"):
                    sid = nid[4:]
                    con_w.execute("DELETE FROM schwerpunkte WHERE id=?", (sid,))
                    sp_p = os.path.join(ROOT, "wissen", "schwerpunkte.json")
                    sd = json.load(open(sp_p, encoding="utf-8"))
                    sd["schwerpunkte"] = [x for x in sd.get("schwerpunkte", []) if x.get("id") != sid]
                    json.dump(sd, open(sp_p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                elif nid.startswith("BEG:"):
                    bid = nid[4:]
                    bp = os.path.join(ROOT, "wissen", "begriffe.json")
                    bd = json.load(open(bp, encoding="utf-8"))
                    bd["begriffe"] = [x for x in bd.get("begriffe", []) if x.get("id") != bid]
                    json.dump(bd, open(bp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                elif nid.startswith("PRT:"):
                    pid = nid[4:]
                    pp = os.path.join(ROOT, "wissen", "partner.json")
                    pd = json.load(open(pp, encoding="utf-8"))
                    pd["partner"] = [x for x in pd.get("partner", []) if x.get("id") != pid]
                    json.dump(pd, open(pp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                elif nid.startswith("ART:") or nid.startswith("PAT:"):
                    ref = nid[4:]
                    con_a = sqlite3.connect(os.path.join(ROOT, "artikel.sqlite"), timeout=30.0)
                    con_a.execute("DELETE FROM articles WHERE doi=?", (ref,))
                    con_a.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
                    con_a.commit(); con_a.close()
                con_w.commit(); con_w.close()
                subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
                self._json({"ok": True, "deleted": nid})
            elif self.path == "/api/approve_vorschlaege_batch":
                ids = [str(x).strip() for x in (req.get("ids") or []) if str(x).strip()]
                if not ids:
                    return self._json({"error": "Keine Vorschläge ausgewählt"}, 400)
                vpath = os.path.join(ROOT, "wissen", "recherche_vorschlaege.json")
                vdoc = json.load(open(vpath, encoding="utf-8")) if os.path.exists(vpath) else {"vorschlaege": []}
                qlist = json.load(open(_QUEUE_PATH, encoding="utf-8")) if os.path.exists(_QUEUE_PATH) else []
                seen_q = {x.get("query", "").lower() for x in qlist}
                seen_id = {x.get("id") for x in qlist}
                added = 0
                id_set = set(ids)
                for v in vdoc.get("vorschlaege", []):
                    if v.get("id") in id_set:
                        was_done = (v.get("status") == "freigegeben")
                        v["status"] = "freigegeben"
                        if was_done or req.get("repeat"):
                            v["wiederholungen"] = int(v.get("wiederholungen") or 0) + 1
                        qt = v.get("query", "").strip()
                        if qt and v["id"] not in seen_id and qt.lower() not in seen_q:
                            qlist.append({"id": v["id"], "query": qt, "modell": req.get("modell") or DEFAULT_MODEL})
                            seen_id.add(v["id"])
                            seen_q.add(qt.lower())
                            added += 1
                json.dump(vdoc, open(vpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                json.dump(qlist, open(_QUEUE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                if added > 0:
                    _starte_warteschlange()
                self._json({
                    "ok": True, "started": added > 0, "added": added, "queue_len": len(qlist),
                    "meldung": f"🚀 {added} Tiefenrecherche(n) in Warteschlange eingereiht (gesamt {len(qlist)}) – laufen automatisch nacheinander.",
                })
            elif self.path == "/api/clear_queue":
                json.dump([], open(_QUEUE_PATH, "w", encoding="utf-8"), ensure_ascii=False)
                self._json({"ok": True, "status": "Warteschlange geleert"})
            elif self.path == "/api/regenerate":
                modus = (req.get("modus") or "schnell").strip().lower()
                reg_sh = os.path.join(ROOT, "regeneriere.sh")
                if not os.path.exists(reg_sh):
                    return self._json({"error": "regeneriere.sh nicht gefunden"}, 404)
                if modus == "voll":
                    if _ist_lauf_aktiv():
                        return self._json({"ok": False, "running": True, "meldung": "Es läuft bereits eine Recherche."})
                    log_p = os.path.join(ROOT, "forschung", "verlauf.log")
                    os.makedirs(os.path.dirname(log_p), exist_ok=True)
                    with open(log_p, "a", encoding="utf-8") as lf:
                        subprocess.Popen(["bash", reg_sh, "--mit-recherche"], cwd=ROOT, stdout=lf, stderr=lf)
                    self._json({"ok": True, "modus": "voll", "meldung": "Voll-Regenerierung (PI + Übersetzung + Graph) läuft im Hintergrund (siehe forschung/verlauf.log)."})
                else:
                    p = subprocess.run(["bash", reg_sh, "schnell"], cwd=ROOT, capture_output=True, text=True, timeout=180)
                    if p.returncode != 0:
                        return self._json({"error": (p.stderr or p.stdout or "Rebuild fehlgeschlagen")[-400:]}, 500)
                    self._json({"ok": True, "modus": "schnell", "meldung": "Wissensgraph erfolgreich regeneriert — lade neu…"})
            elif self.path == "/api/run":
                if _ist_lauf_aktiv():
                    return self._json({"ok": False, "running": True, "status": "⚠️ Es läuft bereits eine Recherche (Doppelstart blockiert)"})
                env = os.environ.copy()
                env["MAX_MINUTEN"] = str(int(req.get("max_minuten", 0)))
                env["MAX_PAKETE"] = str(int(req.get("max_pakete", 0)))
                env["MODELL"] = req.get("modell") or DEFAULT_MODEL
                proc = _starte_lauf_sicher("alle", env)
                if not proc:
                    return self._json({"ok": False, "running": True, "status": "⚠️ Es läuft bereits eine Recherche"})
                self._json({"ok": True, "pid": proc.pid, "status": "Gestartet"})
            elif self.path == "/api/recluster":
                modus = (req.get("modus") or "zuordnen").strip().lower()
                if modus == "ki":
                    if _ist_lauf_aktiv():
                        return self._json({
                            "ok": False,
                            "error": "⚠️ GPU ist durch laufende Recherche (lauf.sh) belegt. Nutze „Cluster schärfen“ (ohne GPU) oder starte KI-Cluster nach Abschluss.",
                        }, 409)
                    cmd = ["python3", os.path.join(ROOT, "pipeline", "cluster_schwerpunkte.py")]
                else:
                    cmd = ["python3", os.path.join(ROOT, "pipeline", "cluster_schwerpunkte.py"), "--zuordnen"]
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
                if r.returncode != 0:
                    return self._json({"ok": False, "error": (r.stderr or r.stdout or "Fehler beim Re-Clustering")[-400:]}, 500)
                subprocess.run(["python3", os.path.join(ROOT, "pipeline", "graph_builder.py")], check=False)
                subprocess.run(["python3", os.path.join(ROOT, "pipeline", "export_windows.py")], check=False)
                summary = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else "Cluster erneuert"
                self._json({"ok": True, "modus": modus, "meldung": f"✅ {summary}"})
            else:
                if self.path.startswith("/api/"):
                    return self._json({"ok": False, "error": f"Unbekannter API-Endpunkt: {self.path}"}, 404)
                self.send_error(404)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    def log_message(self, fmt, *args):
        pass


class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    print(f"Neutrale Recherche-Plattform (PI-Server) läuft auf http://127.0.0.1:{PORT}/")
    ThreadedServer(("127.0.0.1", PORT), Handler).serve_forever()
