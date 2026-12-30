#!/usr/bin/env python3
"""Übersetzt ALLE fremdsprachigen Titel, Abstracts, Knoten, Aussagen und CJK/Hangul-Akteure
in artikel.sqlite, wissensgraph.sqlite und wissen/partner.json konsequent ins Deutsche
(lokal über Ollama muse-glimmer-1.5:ctx100k mit Batching & Cache uebersetzungen/titel_de.json).

Option `--mit-volltext`: übersetzt zusätzlich lange Roh-Volltexte in articles.text
(Beleg-Zeilen 'Beleg: "..."' bleiben für pruefe.py immer zeichengetreu erhalten).
"""
import argparse
import json
import os
import re
import sqlite3
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UEB_PATH = os.path.join(ROOT, "uebersetzungen", "titel_de.json")
PART_PATH = os.path.join(ROOT, "wissen", "partner.json")
OLLAMA_URL = "http://localhost:11434/api/chat"
MODELL = os.environ.get("MODELL", "muse-glimmer-1.5:ctx100k")
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]")
EN_STOP = (
    " the ", " and ", " of ", " for ", " with ", " from ", " this ", " that ", " which ",
    " are ", " is ", " in ", " to ", " by ", " on ", " using ", " based ", " between ",
    " system ", " method ", " device ", " apparatus ", " energy ", " standard ",
    " requirement ", " thermal ", " power ", " motor ", " stator ", " rotor ", " winding ",
    " cooling ", " magnet ", " magnetic ", " inverter ", " bearing ", " shaft ", " torque ",
    " efficiency ", " electric ", " permanent ", " oil ", " patent ", " abstract ", " invention ",
)
DE_STOP = (
    " der ", " die ", " das ", " und ", " für ", " mit ", " von ", " ein ", " eine ",
    " ist ", " sind ", " wird ", " werden ", " auf ", " zum ", " zur ", " nicht ", " bei ",
)


def needs_de(s: str) -> bool:
    if not s or len(s.strip()) < 4:
        return False
    if CJK_RE.search(s):
        return True
    t = " " + re.sub(r"[^a-zA-ZäöüÄÖÜß]+", " ", s.lower()) + " "
    en_hits = sum(t.count(m) for m in EN_STOP)
    de_hits = sum(t.count(m) for m in DE_STOP)
    if en_hits >= 2 and en_hits > de_hits:
        return True
    if not any(c in t for c in "äöüß") and en_hits >= 1 and de_hits == 0:
        return True
    return False


def _ollama_chat(prompt: str, num_ctx: int = 8192, timeout: int = 180) -> str:
    payload = json.dumps({
        "model": MODELL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        "options": {"temperature": 0.1, "num_ctx": num_ctx},
    }).encode("utf-8")
    req = urllib.request.Request(OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = (json.loads(r.read().decode("utf-8")).get("message", {}).get("content") or "").strip()
    return re.sub(r"<think>.*?</think>", "", out, flags=re.DOTALL).strip()


def translate_one(text: str, kind: str) -> str:
    prompt = (
        f"Übersetze folgenden {kind} präzise und fachlich korrekt ins Deutsche (E-Maschinenbau). "
        "Behalte Zahlen, Einheiten, URLs, Patentnummern und Zeilen mit 'Beleg: \"...\"' unverändert. "
        f"Gib NUR die deutsche Übersetzung zurück, ohne Einleitung:\n\n{text[:3200]}"
    )
    out = _ollama_chat(prompt)
    return out.strip('"').strip("'") or text


def translate_batch(items: list[str], kind: str) -> dict[str, str]:
    """Übersetzt bis zu 15 kurze Texte in EINEM LLM-Call als JSON-Array -> ~10x schneller!"""
    if not items:
        return {}
    if len(items) == 1:
        return {items[0]: translate_one(items[0], kind)}
    numbered = {str(i): txt[:1200] for i, txt in enumerate(items)}
    prompt = (
        f"Übersetze alle Werte im folgenden JSON-Objekt ({kind}, Fachgebiet E-Maschinenbau/Kühlung) "
        "präzise und fachlich korrekt ins Deutsche. Behalte Zahlen, Einheiten, Normen, Werkstoffnamen "
        "und Patentnummern exakt bei. Gib AUSSCHLIESSLICH ein gültiges JSON-Objekt mit denselben "
        "numerischen Schlüsseln zurück, ohne Markdown-Codeblock oder Kommentar:\n\n"
        + json.dumps(numbered, ensure_ascii=False)
    )
    try:
        raw = _ollama_chat(prompt, num_ctx=16384, timeout=240)
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        parsed = json.loads(m.group(0) if m else raw)
        res = {}
        for i, orig in enumerate(items):
            val = parsed.get(str(i))
            res[orig] = val.strip() if isinstance(val, str) and val.strip() else orig
        return res
    except Exception:
        # Sauberer Fallback auf Einzel-Übersetzung
        res = {}
        for orig in items:
            try:
                res[orig] = translate_one(orig, kind)
            except Exception:
                res[orig] = orig
        return res


def translate_doc_blocks(md_text: str, get_de_fn) -> str:
    if not md_text:
        return md_text
    blocks = re.split(r"(\n\s*\n)", md_text)
    out = []
    in_code = False
    for blk in blocks:
        if blk.strip().startswith("```"):
            in_code = not in_code
            out.append(blk)
            continue
        if in_code or not blk.strip() or re.match(r"^\s*$", blk):
            out.append(blk)
            continue
        if 'Beleg: "' in blk or "Beleg: „" in blk:
            lines = blk.splitlines()
            new_lines = []
            for ln in lines:
                if 'Beleg: "' in ln or "Beleg: „" in ln or not needs_de(ln):
                    new_lines.append(ln)
                else:
                    new_lines.append(get_de_fn(ln, "Dokument-Zeile"))
            out.append("\n".join(new_lines))
        elif needs_de(blk):
            out.append(get_de_fn(blk, "Fachdokument-Abschnitt"))
        else:
            out.append(blk)
    return "".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mit-volltext", action="store_true", help="Auch lange Roh-Volltexte in articles.text übersetzen")
    ap.add_argument("--batch", type=int, default=14, help="Batchgröße pro LLM-Aufruf")
    args = ap.parse_args()

    os.makedirs(os.path.dirname(UEB_PATH), exist_ok=True)
    ueb = json.load(open(UEB_PATH, encoding="utf-8")) if os.path.exists(UEB_PATH) else {}
    n_new = 0

    def save_cache():
        json.dump(ueb, open(UEB_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    def ensure_translated(texts: list[str], kind: str) -> None:
        nonlocal n_new
        todo = list(dict.fromkeys(t for t in texts if t and needs_de(t) and t not in ueb))
        if not todo:
            return
        print(f"[uebersetze_de] {kind}: {len(todo)} neue Texte in Batches à {args.batch}...", flush=True)
        for i in range(0, len(todo), args.batch):
            chunk = todo[i:i + args.batch]
            res = translate_batch(chunk, kind)
            for k, v in res.items():
                ueb[k] = v
                n_new += 1
            save_cache()

    def get_de(txt: str, kind: str) -> str:
        nonlocal n_new
        if not txt or not needs_de(txt):
            return txt
        if txt in ueb:
            return ueb[txt]
        try:
            de = translate_one(txt, kind)
            ueb[txt] = de
            n_new += 1
            if n_new % 10 == 0:
                save_cache()
            return de
        except Exception:
            return txt

    # 1. artikel.sqlite (Titel + Abstracts im Batch; CJK-Volltexte IMMER automatisch im Batch, sonstige Volltexte mit --mit-volltext)
    con_a = sqlite3.connect(os.path.join(ROOT, "artikel.sqlite"), timeout=30.0)
    a_rows = con_a.execute("SELECT doi, titel, abstract, text FROM articles").fetchall()
    ensure_translated([r[1] for r in a_rows if r[1]], "Artikel-/Patent-Titel")
    ensure_translated([r[2] for r in a_rows if r[2]], "Abstract")

    # Alle asiatischen/kyrillischen (CJK/Hangul) Volltext-Blöcke IMMER im Batch mitübersetzen!
    cjk_blocks = []
    for _, _, _, fullt in a_rows:
        if fullt and CJK_RE.search(fullt):
            for blk in re.split(r"\n\s*\n", fullt):
                if not blk.strip() or blk.strip().startswith("```"):
                    continue
                if 'Beleg: "' in blk or "Beleg: „" in blk:
                    for ln in blk.splitlines():
                        if CJK_RE.search(ln) and 'Beleg: "' not in ln and "Beleg: „" not in ln:
                            cjk_blocks.append(ln)
                elif CJK_RE.search(blk):
                    cjk_blocks.append(blk)
    ensure_translated(cjk_blocks, "Asiatischer Patent-/Artikel-Abschnitt")

    def translate_cjk_only(md_text: str) -> str:
        if not md_text or not CJK_RE.search(md_text):
            return md_text
        blocks = re.split(r"(\n\s*\n)", md_text)
        out = []
        in_code = False
        for blk in blocks:
            if blk.strip().startswith("```"):
                in_code = not in_code
                out.append(blk)
                continue
            if in_code or not blk.strip() or not CJK_RE.search(blk):
                out.append(blk)
                continue
            if 'Beleg: "' in blk or "Beleg: „" in blk:
                out.append("\n".join(
                    (ueb.get(ln, ln) if (CJK_RE.search(ln) and 'Beleg: "' not in ln and "Beleg: „" not in ln) else ln)
                    for ln in blk.splitlines()
                ))
            else:
                out.append(ueb.get(blk, blk))
        return "".join(out)

    upd_a = 0
    obs_updates = []
    for doi, titel, abst, fullt in a_rows:
        t2 = ueb.get(titel, titel) if (titel and needs_de(titel)) else titel
        a2 = ueb.get(abst, abst) if (abst and needs_de(abst)) else abst
        if args.mit_volltext:
            f2 = translate_doc_blocks(fullt or "", get_de)
        else:
            f2 = translate_cjk_only(fullt or "")
        if t2 != titel or a2 != abst or f2 != (fullt or ""):
            con_a.execute("UPDATE articles SET titel=?, abstract=?, text=? WHERE doi=?", (t2, a2, f2, doi))
            upd_a += 1
            if f2 != (fullt or ""):
                obs_updates.append((doi, f2))
    if upd_a:
        con_a.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
        con_a.commit()
    con_a.close()

    for doi, f2 in obs_updates:
        is_pat = bool(re.match(r"^(?:P\d+|[A-Z]{2}\d{5,})", str(doi)))
        sub = "20_Patente" if is_pat else "10_Wissen"
        typ = "patent" if is_pat else "artikel"
        opath = os.path.join(ROOT, "obsidian", sub, f"{doi}.md")
        if os.path.exists(opath):
            with open(opath, "w", encoding="utf-8") as f:
                f.write(f"---\ntyp: {typ}\nid: {doi}\n---\n\n{f2}\n")

    # 2. wissensgraph.sqlite (Knoten-Labels inkl. Firmen/Unis/Partner, Titel, Abstracts & Aussagen im Batch!)
    con_w = sqlite3.connect(os.path.join(ROOT, "wissensgraph.sqlite"), timeout=30.0)
    k_rows = con_w.execute("SELECT id, typ, label, titel, meta FROM knoten").fetchall()
    aus_rows = con_w.execute("SELECT id, text FROM aussagen").fetchall()

    LABEL_TYPEN = ("akteur", "begriff", "artikel", "patent", "firma", "institut", "universitaet", "partner")
    k_texts = []
    for kid, typ, label, titel, meta_s in k_rows:
        if typ in LABEL_TYPEN and label:
            k_texts.append(label)
        if titel:
            k_texts.append(titel)
        if meta_s:
            try:
                mj = json.loads(meta_s)
                if isinstance(mj, dict) and mj.get("abstract"):
                    k_texts.append(mj["abstract"])
            except Exception:
                pass
    ensure_translated(k_texts, "Wissensgraph-Knoten/Titel")
    ensure_translated([r[1] for r in aus_rows if r[1]], "Fachaussage")

    upd_k = 0
    for kid, typ, label, titel, meta_s in k_rows:
        l2 = ueb.get(label, label) if (typ in LABEL_TYPEN and label and needs_de(label)) else label
        t2 = ueb.get(titel, titel) if (titel and needs_de(titel)) else titel
        m2 = meta_s
        if meta_s:
            try:
                mj = json.loads(meta_s)
                if isinstance(mj, dict) and mj.get("abstract") and needs_de(mj["abstract"]):
                    mj["abstract"] = ueb.get(mj["abstract"], mj["abstract"])
                    m2 = json.dumps(mj, ensure_ascii=False)
            except Exception:
                pass
        if l2 != label or t2 != titel or m2 != meta_s:
            con_w.execute("UPDATE knoten SET label=?, titel=?, meta=? WHERE id=?", (l2, t2, m2, kid))
            upd_k += 1

    upd_aus = 0
    for aid, txt in aus_rows:
        t2 = ueb.get(txt, txt) if (txt and needs_de(txt)) else txt
        if t2 != txt:
            con_w.execute("UPDATE aussagen SET text=? WHERE id=?", (t2, aid))
            upd_aus += 1
    if upd_k or upd_aus:
        con_w.commit()
    con_w.close()

    # 3. partner.json (CJK/Hangul & Deduplizierung)
    upd_p = 0
    if os.path.exists(PART_PATH):
        pdata = json.load(open(PART_PATH, encoding="utf-8"))
        cjk_names = [p.get("name", "") for p in pdata.get("partner", []) if CJK_RE.search(p.get("name", ""))]
        ensure_translated(cjk_names, "Firmen-/Institutsnamen")
        seen, clean = set(), []
        for p in pdata.get("partner", []):
            name = p.get("name", "")
            if CJK_RE.search(name) and name in ueb:
                p.setdefault("name_orig", name)
                p["name"] = ueb[name]
                upd_p += 1
            k = p["name"].lower().strip()
            if k not in seen:
                seen.add(k)
                clean.append(p)
        pdata["partner"] = clean
        json.dump(pdata, open(PART_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    save_cache()
    print(f"[uebersetze_de] +{n_new} neue Übersetzungen ({upd_a} Artikel, {upd_k} Knoten, {upd_aus} Aussagen, {upd_p} CJK-Partner).", flush=True)


if __name__ == "__main__":
    main()
