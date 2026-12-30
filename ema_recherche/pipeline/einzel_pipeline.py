#!/usr/bin/env python3
"""Einzeldokument-Pipeline (Patente, arXiv, Wikipedia, Gesetze, Standards, OSS):
1. Basis-Import (--import-schnell): übernimmt sofort alle Einzelpatente (patent_ablage/*.json)
   und Einzelartikel (recherche_ablage/*.txt) als echte Einzeldokumente in artikel.sqlite,
   wissensgraph.sqlite und dokumente/original/.
2. Anreicherung (--anreichern [--limit N] [--delay]):
   - Übersetzt Titel, Abstract & Kerninhalt (bis ~10.000 Zeichen) mit lebendem Glossar
     (wissen/glossar_de.json) ins Deutsche; Original bleibt read-only erhalten.
   - Bewertet Relevanz (0-10) und legt auch Beifang (<4) sauber markiert ab.
   - Extrahiert Fachbegriffe, Organisationen (firma/universitaet/institut/patentinhaber),
     Komponenten, Materialien, Verfahren, Normen/IPC, Kennzahlen, Problem->Lösung.
   - Vereinheitlicht Organisationsnamen über wissen/akteure_alias.json.
   - Schreibt typisierte Knoten & Kanten in wissensgraph.sqlite und legt Vorschläge für
     tiefere Recherchen in wissen/recherche_vorschlaege.json (status='offen') ab.
3. Vollübersetzung (--voll-uebersetzen <doc_id>): übersetzt auf Nutzer-Klick das komplette
   Originaldokument abschnittsweise ins Deutsche und speichert es dauerhaft ab.
"""
import argparse
from datetime import datetime
import glob
import hashlib
import json
import os
import random
import re
import sqlite3
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORSCH = os.path.join(ROOT, "forschung")
PAT_ABLAGE = os.path.join(FORSCH, "patent_ablage")
RECH_ABLAGE = os.path.join(FORSCH, "recherche_ablage")
DOK_ORIG = os.path.join(ROOT, "dokumente", "original")
DOK_DE = os.path.join(ROOT, "dokumente", "de")
OBS_DIR = os.path.join(ROOT, "obsidian")

GLOSSAR_PATH = os.path.join(ROOT, "wissen", "glossar_de.json")
ALIAS_PATH = os.path.join(ROOT, "wissen", "akteure_alias.json")
VORSCHLAG_PATH = os.path.join(ROOT, "wissen", "recherche_vorschlaege.json")
VERLAUF_PATH = os.path.join(ROOT, "wissen", "gesucht_verlauf.json")
KT_PATH = os.path.join(ROOT, "wissen", "knotentypen.json")
PART_PATH = os.path.join(ROOT, "wissen", "partner.json")

OLLAMA_URL = "http://localhost:11434/api/chat"
MODELL = os.environ.get("MODELL", "muse-glimmer-1.5:ctx100k")
KERN_LIMIT = 10000

EXTRA_TYPEN = {
    "firma": {"name": "Firma / Industrie", "farbe": "#fb923c", "r": 8},
    "universitaet": {"name": "Universität", "farbe": "#a78bfa", "r": 8},
    "institut": {"name": "Forschungsinstitut", "farbe": "#38bdf8", "r": 8},
    "komponente": {"name": "Komponente", "farbe": "#2dd4bf", "r": 7},
    "material": {"name": "Material", "farbe": "#facc15", "r": 7},
    "verfahren": {"name": "Verfahren", "farbe": "#e879f9", "r": 7},
    "norm": {"name": "Norm / IPC", "farbe": "#94a3b8", "r": 7},
    "problemfeld": {"name": "Problemfeld", "farbe": "#f43f5e", "r": 10},
    "cad_simulation": {"name": "CAD und Simulation", "farbe": "#84cc16", "r": 8},
    "datensatz_modell": {"name": "Datensatz / KI-Modell", "farbe": "#06b6d4", "r": 9},
}


def _slug(s: str, maxlen: int = 44) -> str:
    v = re.sub(r"[^A-Za-z0-9äöüÄÖÜß_-]+", "_", (s or "").strip()).strip("_")[:maxlen]
    if len(v) < 3:
        v = "id_" + hashlib.sha1((s or "x").encode("utf-8")).hexdigest()[:10]
    return v


def _load_json(path: str, default):
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:
            pass
    return default


def _save_json(path: str, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(obj, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


def _ollama(prompt: str, num_predict: int = 3000, temperature: float = 0.1) -> str:
    payload = json.dumps({
        "model": MODELL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        "options": {"temperature": temperature, "num_ctx": 16384, "num_predict": num_predict},
    }).encode("utf-8")
    req = urllib.request.Request(OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=240) as resp:
        out = (json.loads(resp.read().decode("utf-8")).get("message", {}).get("content") or "").strip()
    return re.sub(r"<think>.*?</think>", "", out, flags=re.DOTALL).strip()


def _ensure_knotentypen():
    kt = _load_json(KT_PATH, {"typen": {}})
    typen = kt.setdefault("typen", {})
    changed = False
    for k, v in EXTRA_TYPEN.items():
        if k not in typen:
            typen[k] = v
            changed = True
    if changed:
        _save_json(KT_PATH, kt)


def _klassifiziere_org(name: str) -> str:
    nl = (name or "").lower()
    if any(k in nl for k in ("universit", "college", "hochschule", "大学", "大學", "대학교", "大学")):
        return "universitaet"
    if any(k in nl for k in ("institut", "academy", "laborator", "research", "forschung", "center", "centre", "max-planck", "fraunhofer", "cern", "研究院", "研究所", "院", "연구원")):
        return "institut"
    return "firma"


def _kanonisiere_org(name: str, aliases: dict) -> str:
    clean = re.sub(r"\s+", " ", (name or "").strip().strip("*")).strip()
    if not clean:
        return ""
    key = re.sub(r"[^a-z0-9äöüß\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", " ", clean.lower()).strip()
    # Häufige Rechtsformen für Alias-Abgleich abstreifen
    base = re.sub(r"\b(inc|llc|ltd|corp|corporation|gmbh|ag|co|limited|pty|lp|l p|sa|bv)\b\.?", "", key).strip()
    if key in aliases:
        return aliases[key]
    if base and base in aliases:
        return aliases[base]
    aliases[key] = clean
    if base and len(base) >= 4:
        aliases[base] = clean
    return clean


def _sammle_roh_dokumente() -> dict:
    """Liest alle Einzeldokumente aus patent_ablage/*.json und recherche_ablage/*.txt."""
    docs = {}
    url_to_id = {}

    # 1. Strukturierte Patente aus patent_ablage/suche_*.json
    for jf in sorted(glob.glob(os.path.join(PAT_ABLAGE, "suche_*.json"))):
        try:
            data = json.load(open(jf, encoding="utf-8"))
        except Exception:
            continue
        anfrage = data.get("anfrage", "")
        for t in data.get("treffer", []):
            nr = (t.get("nr") or "").strip().upper()
            if not nr:
                continue
            url = (t.get("url") or f"https://patents.google.com/patent/{nr}/en").strip()
            titel = re.sub(r"<[^>]+>", "", t.get("titel") or nr).strip()
            kurz = re.sub(r"<[^>]+>", "", t.get("kurz") or "").strip()
            inh = (t.get("inhaber") or "").strip()
            jahr = 2026
            m_y = re.search(r"(19|20)\d{2}", (t.get("veroeffentlicht") or t.get("prioritaet") or ""))
            if m_y:
                jahr = int(m_y.group(0))
            docs[nr] = {
                "id": nr,
                "typ": "patent",
                "titel": titel,
                "autoren": inh or "Unbekannt",
                "jahr": jahr,
                "journal": "Google Patents",
                "url": url,
                "kurz": kurz,
                "volltext": f"Patent: {nr}\nTitel: {titel}\nInhaber: {inh}\nPriorität: {t.get('prioritaet','')}\nURL: {url}\nSuchanfrage: {anfrage}\n\n{kurz}",
                "inhaber": inh,
            }
            url_to_id[url] = nr

    # 2. Volltexte aus recherche_ablage/*.txt (Patente, arXiv, Wikipedia, Gesetze, Standards)
    for tf in sorted(glob.glob(os.path.join(RECH_ABLAGE, "*.txt"))):
        raw = open(tf, encoding="utf-8", errors="replace").read()
        if len(raw.strip()) < 80:
            continue
        first_line = raw.splitlines()[0].strip() if raw.splitlines() else ""
        url = ""
        if first_line.startswith("URL:"):
            url = first_line[4:].strip()
        m_pat = re.search(r"patents\.google\.com/patent/([A-Z]{2}\d+[A-Z0-9]*)", url)
        if m_pat:
            nr = m_pat.group(1).upper()
            if nr in docs:
                docs[nr]["volltext"] = raw
            else:
                lines = [ln.strip() for ln in raw.splitlines()[1:6] if ln.strip()]
                titel = lines[0][:180] if lines else nr
                docs[nr] = {
                    "id": nr, "typ": "patent", "titel": titel, "autoren": "Google Patents",
                    "jahr": 2025, "journal": "Google Patents", "url": url,
                    "kurz": raw[len(first_line):len(first_line) + 600].strip(),
                    "volltext": raw, "inhaber": "",
                }
            continue
        # Sonstige Artikel (arXiv, Wikipedia, EUR-Lex, NASA/ESA, etc.)
        if not url:
            continue
        m_arx = re.search(r"arxiv\.org/(?:abs|pdf)/([0-9]+\.[0-9]+)", url)
        if m_arx:
            did = "ARXIV_" + m_arx.group(1).replace(".", "_")
            journal = "arXiv"
        elif "wikipedia.org" in url:
            slug_w = url.rstrip("/").split("/")[-1][:48]
            did = "WIKI_" + _slug(slug_w, 32)
            journal = "Wikipedia"
        else:
            did = "WEB_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
            journal = re.sub(r"^https?://(?:www\.)?([^/]+).*$", r"\1", url)

        # Boilerplate-Zeilen (z. B. Wikipedia 'Jump to content / Main menu') überspringen
        body_raw = raw[len(first_line):]
        if journal == "Wikipedia":
            import urllib.parse as _up
            titel = _up.unquote(url.rstrip("/").split("/")[-1]).replace("_", " ").replace("#", " – ").strip()[:160] + " (Wikipedia)"
            m_wp = re.search(r"(?:From Wikipedia, the free encyclopedia|aus Wikipedia, der freien Enzyklopädie)", body_raw, re.I)
            kurz_src = body_raw[m_wp.end():].strip() if m_wp else body_raw.strip()
            kurz = re.sub(r"\s+", " ", kurz_src)[:600]
        else:
            _bp_re = re.compile(r"^(?:jump to |skip to |main menu|navigation|menu|search|log ?in|sign ?in|create account|cookie|accept all|zur navigation|zum inhalt)", re.I)
            lines = [ln.strip() for ln in body_raw.splitlines()[:25] if len(ln.strip()) >= 4 and not _bp_re.match(ln.strip())]
            titel = lines[0][:180] if lines else did
            kurz = re.sub(r"\s+", " ", " ".join(lines[:6]))[:600] if lines else body_raw[:600].strip()

        docs[did] = {
            "id": did, "typ": "artikel", "titel": titel, "autoren": journal,
            "jahr": 2025, "journal": journal, "url": url,
            "kurz": kurz,
            "volltext": raw, "inhaber": "",
        }

    return docs


def import_schnell() -> dict:
    """Importiert alle Einzeldokumente sofort in artikel.sqlite, wissensgraph.sqlite & dokumente/original/."""
    _ensure_knotentypen()
    os.makedirs(DOK_ORIG, exist_ok=True)
    os.makedirs(DOK_DE, exist_ok=True)
    docs = _sammle_roh_dokumente()
    aliases = _load_json(ALIAS_PATH, {})
    part_obj = _load_json(PART_PATH, {"partner": []})
    part_names = {p["name"].lower().strip() for p in part_obj.get("partner", [])}
    part_ids = {p["id"] for p in part_obj.get("partner", [])}
    beg_data = _load_json(os.path.join(ROOT, "wissen", "begriffe.json"), {}).get("begriffe", [])
    sp_data = _load_json(os.path.join(ROOT, "wissen", "schwerpunkte.json"), {}).get("schwerpunkte", [])

    con_a = sqlite3.connect(os.path.join(ROOT, "artikel.sqlite"), timeout=30.0)
    con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)

    n_new, n_upd = 0, 0
    for did, d in docs.items():
        # Original read-only sichern (nur wenn noch nicht vorhanden oder länger)
        orig_path = os.path.join(DOK_ORIG, f"{did}.txt")
        if not os.path.exists(orig_path) or len(d["volltext"]) > os.path.getsize(orig_path):
            open(orig_path, "w", encoding="utf-8").write(d["volltext"])

        kid = ("PAT:" if d["typ"] == "patent" else "ART:") + did
        # Bereits angereicherte Einträge nicht mit rohem Original überschreiben
        existing = con_w.execute("SELECT meta FROM knoten WHERE id=?", (kid,)).fetchone()
        ex_meta = {}
        if existing and existing[0]:
            try:
                ex_meta = json.loads(existing[0])
            except Exception:
                ex_meta = {}
        if ex_meta.get("einzel_angereichert"):
            continue

        inh_kan = _kanonisiere_org(d.get("inhaber", ""), aliases) if d.get("inhaber") else ""
        meta = {
            "journal": d["journal"],
            "url": d["url"],
            "abstract": d["kurz"][:450],
            "inhaber": inh_kan,
            "orig_laenge": len(d["volltext"]),
            "voll_uebersetzt": False,
            "einzel_angereichert": False,
        }
        con_a.execute(
            "INSERT OR REPLACE INTO articles VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (did, d["titel"], inh_kan or d["autoren"], d["jahr"], d["journal"], d["url"], "", 0, len(d["volltext"].split()), d["kurz"][:600], d["volltext"]),
        )
        con_w.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (kid, d["typ"], did if d["typ"] == "patent" else d["titel"][:32], did, d["titel"], d["jahr"], json.dumps(meta, ensure_ascii=False)),
        )
        if existing:
            n_upd += 1
        else:
            n_new += 1

        # Organisation als typisierten Knoten + Kante anlegen
        if inh_kan and len(inh_kan) > 2:
            otyp = _klassifiziere_org(inh_kan)
            oid = "ORG:" + _slug(inh_kan, 36).lower()
            con_w.execute(
                "INSERT OR IGNORE INTO knoten VALUES (?,?,?,?,?,?,?)",
                (oid, otyp, inh_kan[:34], oid, inh_kan, None, json.dumps({"typ": otyp, "quelle": did}, ensure_ascii=False)),
            )
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, oid, "inhaber", 2.0))
            if inh_kan.lower() not in part_names:
                pid = "P_" + _slug(inh_kan, 34).lower()
                if pid not in part_ids:
                    part_obj["partner"].append({
                        "id": pid, "name": inh_kan, "kategorie": EXTRA_TYPEN[otyp]["name"],
                        "rolle": f"Patentinhaber ({did})", "ort": "International",
                        "ansprechpartner": "-", "kontakt": "-", "sch": [sp["id"] for sp in sp_data[:2]],
                    })
                    part_names.add(inh_kan.lower())
                    part_ids.add(pid)

        # Begriffe & Schwerpunkte direkt verknüpfen
        blob = f"{d['titel']} {d['kurz']}".lower()
        for b in beg_data:
            terms = [s.lower() for s in ([b.get("label", "")] + list(b.get("syn", []))) if s and len(s.strip()) >= 3]
            hits = sum(blob.count(t) for t in set(terms))
            if hits > 0:
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "BEG:" + b["id"], "begriff", float(min(hits, 15))))
                for sp_id in b.get("sch", b.get("sp", [])):
                    con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "SCH:" + sp_id, "thematisiert", float(min(hits, 8))))

    con_a.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
    con_a.commit(); con_a.close()
    con_w.commit(); con_w.close()
    _save_json(ALIAS_PATH, aliases)
    _save_json(PART_PATH, part_obj)
    print(f"[einzel_pipeline] Basis-Import fertig: {len(docs)} Einzeldokumente ({n_new} neu, {n_upd} aktualisiert).")
    return {"gesamt": len(docs), "neu": n_new, "aktualisiert": n_upd}


def _glossar_hinweis(glossar: dict) -> str:
    if not glossar:
        return ""
    items = list(glossar.items())[-45:]
    lines = [f"- {k} -> {v}" for k, v in items]
    return "\nVERBINDLICHES DEUTSCHES GLOSSAR (nutze konsistent genau diese deutschen Fachbegriffe!):\n" + "\n".join(lines) + "\n"


def verarbeite_einzeldokument(did: str, delay_range=None) -> dict:
    """Übersetzt ein einzelnes Dokument (Kerninhalt bis ~10k Zeichen) mit Glossar ins Deutsche
    und extrahiert Relevanz, Fachbegriffe, Organisationen, Komponenten, Materialien, Verfahren,
    Normen/IPC, Kennzahlen, Problem->Lösung sowie Vorschläge für tiefere Recherchen."""
    _ensure_knotentypen()
    orig_path = os.path.join(DOK_ORIG, f"{did}.txt")
    if not os.path.exists(orig_path):
        raise FileNotFoundError(f"Original nicht gefunden: {orig_path}")
    orig_txt = open(orig_path, encoding="utf-8", errors="replace").read()
    proj = _load_json(os.path.join(ROOT, "wissen", "projekt.json"), {})
    thema = proj.get("thema") or proj.get("name") or "Forschungsthema"
    glossar = _load_json(GLOSSAR_PATH, {})
    aliases = _load_json(ALIAS_PATH, {})

    # Wikipedia-/Navigations-Boilerplate vor Übersetzung & Extraktion entfernen
    if "Jump to content" in orig_txt[:400] or "Main menu" in orig_txt[:400] or "Zur Navigation" in orig_txt[:400]:
        m_wp = re.search(r"(?:From Wikipedia, the free encyclopedia|aus Wikipedia, der freien Enzyklopädie)", orig_txt, re.I)
        if m_wp:
            first_ln = orig_txt.splitlines()[0] if orig_txt.splitlines() else ""
            orig_txt = (first_ln + "\n" if first_ln.startswith("URL:") else "") + orig_txt[m_wp.end():].strip()

    kern_txt = orig_txt[:KERN_LIMIT]
    ist_voll = len(orig_txt) <= KERN_LIMIT + 500

    # Schritt 1: Übersetzung ins Deutsche mit Glossar
    t_prompt = (
        f"Übersetze das folgende technische Dokument (Titel, Abstract, Kern-Claims/Abschnitte) präzise und fachlich sauber ins DEUTSCHE.\n"
        f"{_glossar_hinweis(glossar)}"
        "Behalte Patentnummern, URLs, Einheiten und Zahlen exakt bei. Gib NUR die deutsche Übersetzung zurück:\n\n"
        f"{kern_txt}"
    )
    de_txt = _ollama(t_prompt, num_predict=3200, temperature=0.1) or kern_txt

    # Schritt 2: Strukturierte Entitäts- & Relevanz-Extraktion (1 JSON-Call)
    con_tmp = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
    sp_rows = con_tmp.execute("SELECT id, name FROM schwerpunkte ORDER BY id").fetchall()
    pf_rows = con_tmp.execute("SELECT id, titel FROM knoten WHERE typ='problemfeld' ORDER BY id").fetchall()
    con_tmp.close()
    sp_valid = {r[0] for r in sp_rows}
    pf_valid = {r[0].replace("PROB:", "") for r in pf_rows}
    sp_liste = "\n".join(f"  - {r[0]}: {r[1]}" for r in sp_rows)
    pf_liste = "\n".join(f"  - {r[0].replace('PROB:', '')}: {r[1]}" for r in pf_rows)

    e_prompt = f"""Analysiere den folgenden deutschen Fachtext im Kontext des Projektthemas "{thema}".
Gib NUR ein valides JSON-Objekt (ohne Markdown-Codeblock) mit exakt diesen Feldern zurück:
{{
  "titel_de": "Präziser deutscher Titel (max 120 Zeichen)",
  "kurzfassung_de": "2-3 Sätze Zusammenfassung auf Deutsch",
  "relevanz": 8,
  "schwerpunkte": ["1-3 passende Schwerpunkt-IDs aus der Liste unten (Pflicht bei relevanz >= 4, leer bei Beifang)"],
  "problemfelder": ["0-2 passende Problemfeld-IDs aus der Liste unten"],
  "fachbegriffe": [{{"de": "Einheitlicher deutscher Fachbegriff", "orig": "Originalbegriff/EN"}}],
  "organisationen": [{{"name": "Kanonischer Name (auf Deutsch/lateinisch, keine CJK-Zeichen)", "typ": "firma|universitaet|institut"}}],
  "komponenten": ["Bauteil/Baugruppe auf Deutsch"],
  "materialien": ["Material/Werkstoff auf Deutsch"],
  "verfahren": ["Verfahren/Methode auf Deutsch"],
  "cad_simulation": ["CAD-Tool, Simulationssoftware, FEM/CFD/MHD-Code oder Modellierungsmethode (z.B. VMEC, ANSYS, COMSOL, OpenFOAM, FreeCAD, FEM, CFD, STEP)"],
  "datensatz_modell": ["Offener Datensatz, Benchmark oder vortrainiertes KI-/Surrogatmodell (z.B. ConStellaration, CoilStellaration, ONNX-Surrogat)"],
  "normen_ipc": ["z.B. G21B 1/00 oder DIN/ISO"],
  "kennzahlen": ["z.B. 20 T Magnetfeld, 4.2 K"],
  "kernproblem": "Welches technische Problem wird gelöst? (1 Satz)",
  "loesung": "Kern der technischen Lösung (1 Satz)",
  "vorschlaege": [{{"typ": "begriff|organisation|ipc", "query": "Konkrete Suchidee für tiefere Recherche", "grund": "Warum lohnend?"}}]
}}

VERFÜGBARE SCHWERPUNKTE:
{sp_liste}

VERFÜGBARE PROBLEMFELDER:
{pf_liste}

TEXT:
{de_txt[:6500]}
"""
    raw_e = _ollama(e_prompt, num_predict=1800, temperature=0.1)
    m = re.search(r"\{[\s\S]*\}", raw_e)
    try:
        ext = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        ext = {}

    titel_de = (ext.get("titel_de") or did)[:140]
    if re.match(r"^(?:jump to content|skip to |main menu|zur navigation)", titel_de, re.I):
        titel_de = did.replace("WIKI_", "").replace("_", " ").strip()[:140]
    kurz_de = (ext.get("kurzfassung_de") or de_txt[:400])[:600]
    _rel_raw = ext.get("relevanz")
    try:
        relevanz = int(_rel_raw) if _rel_raw is not None and str(_rel_raw).strip() != "" else 5
    except (ValueError, TypeError):
        relevanz = 5
    beifang = relevanz < 4

    # Glossar aktualisieren
    for fb in ext.get("fachbegriffe", [])[:12]:
        if isinstance(fb, dict) and fb.get("de") and fb.get("orig"):
            glossar.setdefault(fb["orig"].strip(), fb["de"].strip())
    _save_json(GLOSSAR_PATH, glossar)

    # Deutsche Datei speichern
    os.makedirs(DOK_DE, exist_ok=True)
    de_path = os.path.join(DOK_DE, f"{did}.md")
    open(de_path, "w", encoding="utf-8").write(f"# {titel_de}\n\n{de_txt}\n")

    # In artikel.sqlite & wissensgraph.sqlite schreiben
    con_a = sqlite3.connect(os.path.join(ROOT, "artikel.sqlite"), timeout=30.0)
    con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
    row_a = con_a.execute("SELECT autoren, jahr, journal, url FROM articles WHERE doi=?", (did,)).fetchone()
    autoren, jahr, journal, url = row_a if row_a else ("PI", 2025, "Dokument", "")
    dtyp = "patent" if (journal == "Google Patents" or re.match(r"^[A-Z]{2}\d{5,}", did)) else "artikel"
    kid = ("PAT:" if dtyp == "patent" else "ART:") + did

    con_a.execute(
        "INSERT OR REPLACE INTO articles VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (did, titel_de, autoren, jahr, journal, url, "", 0, len(de_txt.split()), kurz_de, de_txt),
    )
    meta = {
        "journal": journal,
        "url": url,
        "abstract": kurz_de,
        "relevanz": relevanz,
        "beifang": beifang,
        "orig_laenge": len(orig_txt),
        "voll_uebersetzt": ist_voll,
        "einzel_angereichert": True,
        "kernproblem": ext.get("kernproblem", ""),
        "loesung": ext.get("loesung", ""),
        "kennzahlen": ext.get("kennzahlen", [])[:6],
        "normen_ipc": ext.get("normen_ipc", [])[:6],
    }

    if beifang:
        # Themenfremden Beifang (relevanz < 4) nicht als unzugeordneten Knoten im Graphen halten
        con_w.execute("DELETE FROM kanten WHERE von=? OR zu=?", (kid, kid))
        con_w.execute("DELETE FROM knoten WHERE id=?", (kid,))
    else:
        con_w.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (kid, dtyp, did if dtyp == "patent" else titel_de[:32], did, titel_de, jahr, json.dumps(meta, ensure_ascii=False)),
        )

        # Pflicht-Zuordnung zu mindestens einem Schwerpunkt oder Problemfeld
        zugeordnet = 0
        primary_sp = None
        for raw_sp in ext.get("schwerpunkte", [])[:3]:
            sid = str(raw_sp).strip().upper().replace("SCH:", "")
            if sid in sp_valid:
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "SCH:" + sid, "thematisiert", 2.0))
                if not primary_sp:
                    primary_sp = sid
                zugeordnet += 1
        for raw_pf in ext.get("problemfelder", [])[:2]:
            pid = str(raw_pf).strip().upper().replace("PROB:", "")
            if pid in pf_valid:
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("PROB:" + pid, kid, "problemfeld", 2.0))
                zugeordnet += 1
        if zugeordnet == 0 and sp_rows:
            # Deterministischer Fallback über Wort-Überlappung mit Schwerpunkten
            blob_l = (titel_de + " " + kurz_de + " " + de_txt[:1500]).lower()
            best_sid, best_sc = sp_rows[0][0], -1
            for sid, sname in sp_rows:
                toks = [t for t in re.findall(r"[a-zäöüß]{4,}", (sname or "").lower())]
                sc = sum(1 for t in set(toks) if t in blob_l)
                if sc > best_sc:
                    best_sid, best_sc = sid, sc
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, "SCH:" + best_sid, "thematisiert", 1.0))
            primary_sp = best_sid

        # Entitäts-Knoten & Kanten (Duplikate über normalisiertes Label vermeiden)
        def _norm_lbl(s: str) -> str:
            t = (s or "").strip().lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
            return " ".join(re.sub(r"[^a-z0-9 ]+", "", re.sub(r"[\s\-_/]+", " ", t)).split())

        existing_beg = {
            _norm_lbl(r[2] or r[1]): r[0]
            for r in con_w.execute("SELECT id, label, titel FROM knoten WHERE typ='begriff'")
        }
        for fb in ext.get("fachbegriffe", [])[:10]:
            lbl = (fb.get("de") if isinstance(fb, dict) else str(fb)).strip()
            if len(lbl) >= 3:
                nk = _norm_lbl(lbl)
                bid = existing_beg.get(nk) or ("BEG:B_" + _slug(lbl, 28).lower())
                if nk and nk not in existing_beg:
                    existing_beg[nk] = bid
                con_w.execute("INSERT OR IGNORE INTO knoten VALUES (?,?,?,?,?,?,?)", (bid, "begriff", lbl[:34], bid, lbl, None, json.dumps({"quelle": did}, ensure_ascii=False)))
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, bid, "begriff", 2.0))

        for org in ext.get("organisationen", [])[:6]:
            if not isinstance(org, dict) or not org.get("name"):
                continue
            oname = _kanonisiere_org(org["name"], aliases)
            otyp = org.get("typ", "").lower()
            if otyp not in ("firma", "universitaet", "institut"):
                otyp = _klassifiziere_org(oname)
            oid = "ORG:" + _slug(oname, 36).lower()
            con_w.execute("INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)", (oid, otyp, oname[:34], oid, oname, None, json.dumps({"typ": otyp}, ensure_ascii=False)))
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, oid, "organisation", 2.0))

        for feld, ktyp in (("komponenten", "komponente"), ("materialien", "material"), ("verfahren", "verfahren"), ("cad_simulation", "cad_simulation"), ("datensatz_modell", "datensatz_modell"), ("normen_ipc", "norm")):
            for val in ext.get(feld, [])[:6]:
                s = str(val).strip()
                if len(s) >= 2:
                    eid = f"{ktyp[:3].upper()}:" + _slug(s, 30).lower()
                    con_w.execute("INSERT OR IGNORE INTO knoten VALUES (?,?,?,?,?,?,?)", (eid, ktyp, s[:34], eid, s, None, json.dumps({"typ": ktyp}, ensure_ascii=False)))
                    con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (kid, eid, ktyp, 1.5))

        if ext.get("kernproblem") or ext.get("loesung"):
            aus_txt = f"{titel_de}: Problem: {ext.get('kernproblem','')} | Lösung: {ext.get('loesung','')}"
            con_w.execute("DELETE FROM aussagen WHERE typ='synthese' AND quelle_artikel=?", (did,))
            con_w.execute("INSERT INTO aussagen (schwerpunkt, text, typ, zitat, quelle_artikel, verifiziert) VALUES (?,?,?,?,?,1)", (primary_sp or (sp_rows[0][0] if sp_rows else "S01"), aus_txt[:300], "synthese", url, did))

    con_a.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
    con_a.commit(); con_a.close()
    con_w.commit(); con_w.close()
    _save_json(ALIAS_PATH, aliases)

    # Obsidian-Karte aktualisieren
    sub = "20_Patente" if dtyp == "patent" else "10_Wissen"
    os.makedirs(os.path.join(OBS_DIR, sub), exist_ok=True)
    with open(os.path.join(OBS_DIR, sub, f"{did}.md"), "w", encoding="utf-8") as f:
        f.write(f"---\ntyp: {dtyp}\nid: {did}\nrelevanz: {relevanz}\nbeifang: {str(beifang).lower()}\nvoll_uebersetzt: {str(ist_voll).lower()}\nurl: {url}\n---\n\n# {titel_de}\n\n{de_txt}\n")

    # Vorschläge für tiefere Recherche (nur bei relevanten Dokumenten >= 6, status='offen' zur Nutzer-Freigabe)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    if relevanz >= 6:
        vor = _load_json(VORSCHLAG_PATH, {"vorschlaege": []})
        seen_v = {v.get("query", "").lower().strip() for v in vor.get("vorschlaege", [])}
        for v in ext.get("vorschlaege", [])[:3]:
            if isinstance(v, dict) and v.get("query"):
                qk = v["query"].strip().lower()
                if qk and qk not in seen_v:
                    vor["vorschlaege"].append({
                        "id": "V_" + hashlib.sha1(qk.encode("utf-8")).hexdigest()[:8],
                        "typ": v.get("typ", "begriff"),
                        "query": v["query"].strip(),
                        "grund": v.get("grund", ""),
                        "quelle": did,
                        "status": "offen",
                        "erstellt": now,
                    })
                    seen_v.add(qk)
        _save_json(VORSCHLAG_PATH, vor)

    # In Verlauf als einzeln verarbeitet markieren
    verl = _load_json(VERLAUF_PATH, {"queries": {}, "urls": {}, "patente": {}, "dateien": {}})
    verl.setdefault("einzel_verarbeitet", {})[did] = now
    _save_json(VERLAUF_PATH, verl)

    if delay_range:
        time.sleep(random.uniform(delay_range[0], delay_range[1]))
    return {"id": did, "titel_de": titel_de, "relevanz": relevanz, "beifang": beifang, "voll_uebersetzt": ist_voll}


def voll_uebersetzen(did: str) -> dict:
    """Übersetzt das komplette Originaldokument einer ID abschnittsweise ins Deutsche und speichert es ab."""
    orig_path = os.path.join(DOK_ORIG, f"{did}.txt")
    if not os.path.exists(orig_path):
        raise FileNotFoundError(f"Originaldatei für '{did}' nicht gefunden.")
    orig_txt = open(orig_path, encoding="utf-8", errors="replace").read()
    glossar = _load_json(GLOSSAR_PATH, {})
    gh = _glossar_hinweis(glossar)

    chunk_size = 3400
    chunks = [orig_txt[i:i + chunk_size] for i in range(0, len(orig_txt), chunk_size)]
    parts = []
    for idx, ch in enumerate(chunks, 1):
        prompt = (
            f"Übersetze Abschnitt {idx}/{len(chunks)} des folgenden technischen Dokuments vollständig und präzise ins DEUTSCHE.\n"
            f"{gh}Behalte Patentnummern, Formeln, Einheiten und URLs exakt bei. Gib NUR die Übersetzung zurück:\n\n{ch}"
        )
        parts.append(_ollama(prompt, num_predict=2600, temperature=0.1) or ch)

    full_de = "\n\n".join(parts)
    os.makedirs(DOK_DE, exist_ok=True)
    de_path = os.path.join(DOK_DE, f"{did}.md")
    open(de_path, "w", encoding="utf-8").write(full_de)

    con_a = sqlite3.connect(os.path.join(ROOT, "artikel.sqlite"), timeout=30.0)
    con_a.execute("UPDATE articles SET text=?, anzahl_worte=? WHERE doi=?", (full_de, len(full_de.split()), did))
    con_a.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
    con_a.commit(); con_a.close()

    con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
    for pref in ("PAT:", "ART:"):
        row = con_w.execute("SELECT meta FROM knoten WHERE id=?", (pref + did,)).fetchone()
        if row:
            mj = json.loads(row[0]) if row[0] else {}
            mj["voll_uebersetzt"] = True
            mj["de_laenge"] = len(full_de)
            con_w.execute("UPDATE knoten SET meta=? WHERE id=?", (json.dumps(mj, ensure_ascii=False), pref + did))
    con_w.commit(); con_w.close()

    sub = "20_Patente" if re.match(r"^[A-Z]{2}\d{5,}", did) else "10_Wissen"
    opath = os.path.join(OBS_DIR, sub, f"{did}.md")
    if os.path.exists(opath):
        open(opath, "w", encoding="utf-8").write(f"---\nid: {did}\nvoll_uebersetzt: true\n---\n\n{full_de}\n")

    return {"ok": True, "id": did, "abschnitte": len(chunks), "zeichen": len(full_de), "pfad": de_path, "vorschau": full_de[:1200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--import-schnell", action="store_true", help="Alle Einzeldokumente sofort in DB & Graph importieren")
    ap.add_argument("--anreichern", action="store_true", help="Offene Einzeldokumente übersetzen & Entitäten extrahieren")
    ap.add_argument("--limit", type=int, default=0, help="Max. Anzahl Dokumente pro Lauf (0 = alle offenen)")
    ap.add_argument("--delay", action="store_true", help="2-5s Zufallspause zwischen Dokumenten (Sperrschutz)")
    ap.add_argument("--doc", default="", help="Einzelne Dokument-ID gezielt anreichern")
    ap.add_argument("--voll-uebersetzen", default="", help="Komplettes Originaldokument einer ID vollständig übersetzen")
    args = ap.parse_args()

    if args.voll_uebersetzen:
        res = voll_uebersetzen(args.voll_uebersetzen)
        print(json.dumps(res, ensure_ascii=False))
        return

    if args.import_schnell or (not args.anreichern and not args.doc):
        import_schnell()

    if args.doc:
        res = verarbeite_einzeldokument(args.doc)
        print("[einzel_pipeline] Angereichert:", res)
        return

    if args.anreichern:
        verl = _load_json(VERLAUF_PATH, {})
        done = set((verl.get("einzel_verarbeitet") or {}).keys())
        all_ids = sorted([fn[:-4] for fn in os.listdir(DOK_ORIG) if fn.endswith(".txt")]) if os.path.isdir(DOK_ORIG) else []
        todo = [d for d in all_ids if d not in done]
        if args.limit > 0:
            todo = todo[:args.limit]
        print(f"[einzel_pipeline] Starte Anreicherung für {len(todo)} offene Einzeldokumente (gesamt {len(all_ids)}, erledigt {len(done)})…")
        for i, did in enumerate(todo, 1):
            try:
                res = verarbeite_einzeldokument(did, delay_range=(2.0, 4.5) if args.delay else None)
                print(f"  [{i}/{len(todo)}] {did}: Relevanz={res['relevanz']}/10{' (Beifang)' if res['beifang'] else ''} | {res['titel_de'][:60]}")
            except Exception as e:
                print(f"  [{i}/{len(todo)}] {did}: FEHLER {e}")


if __name__ == "__main__":
    main()
