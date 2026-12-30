#!/usr/bin/env python3
"""Importiert kuratierte E-Maschinen-Teardown-Transkripte von YouTube @MunroLive
(NUR Metadaten + Untertitel, KEIN Video-Download!) in ema_recherche:
- dokumente/original/munro_live/<vid>.txt (+ .json Meta)
- artikel.sqlite (FTS5/BM25) -> sofort durchsuchbar über cae_cli.py fachwissen suche
- wissensgraph.sqlite -> PAR:MunroLive + ART:YT_<vid>-Knoten + Kanten zu Schwerpunkten/Begriffen.
"""
import json
import os
import re
import sqlite3
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "dokumente", "original", "munro_live")
ART_DB = os.path.join(ROOT, "artikel.sqlite")
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")

# Kuratierte Top-18 E-Maschinen-, Magnet-, Kühlungs-, Lager- & Inverter-Teardowns
VIDEOS = [
    ("m507ryWhc6c", "Inside the YASA YM360: Axial Flux Motor Engineering Explained", ["S04", "S07", "S11"]),
    ("dCO633KE7RA", "Axial Flux Motors Explained: The Future of EV Powertrains?", ["S04", "S07"]),
    ("qTilowhsX_w", "Tearing Down the New Volkswagen APP550 Electric Motor", ["S07", "S11", "S17"]),
    ("4LfDuyqmsts", "BYD Electric Motor Teardown | Full Engineering Analysis", ["S01", "S07", "S11", "S17"]),
    ("4tijLIIW1J0", "The Evolution of BYD’s Electric Motor: A Lean Design Case Study", ["S07", "S17"]),
    ("BFmp9ODkCA8", "This EV Motor Has No Magnets – Nissan Ariya EESM Teardown", ["S05", "S07"]),
    ("6u-M54Kaf4k", "Inside EV Cooling Systems: Tesla vs GM Electric Motor Comparison", ["S11", "S07"]),
    ("R-S7WLfT0IM", "Lucid Motors’ World-Leading Electric Powertrain Breakdown", ["S07", "S11", "S14"]),
    ("TUHBki1fiMY", "Inside the Motors: VW vs. Tesla Bearing Comparison", ["S12", "S07"]),
    ("Svxc20VaacQ", "Inside MP Materials: How Rare Earth Magnets Are Made for GM", ["S08", "S31"]),
    ("B7l263sn3Qk", "Why Are Rare Earth Materials So Important for Electric Motor Magnets?", ["S08", "S31"]),
    ("FHufjrP0xDI", "EV Motor Mania: Induction vs Permanent Magnet", ["S01", "S03"]),
    ("-3hxwWPP4L0", "Getting Wound Up: Stranded vs Bar Windings in Electric Motors", ["S10", "S17"]),
    ("zh3owy0nsWk", "KIA EV9 Dual-Stage Motor & Inverter Breakdown", ["S07", "S14"]),
    ("jDrgm3wPTyk", "Cadillac Escalade IQ Motor Teardown: GM 850 Amp EV Powerhouse", ["S07", "S11"]),
    ("E9-uQMkNqvM", "The Secret Behind Electric Motors: Inverter Explained", ["S14"]),
    ("08SO1mwNxfM", "The Cost & Engineering Trade-Offs of EV Oil Pumps", ["S11"]),
    ("BGqxBAGqa6E", "Inside GM's Electric Motor Lab | How EV Motors Are Engineered", ["S07", "S16"]),
]


def _clean_vtt(vtt_text: str) -> str:
    """Entfernt VTT-Header, Zeitstempel, HTML-Tags und doppelt rollende Zeilen."""
    out = []
    prev = ""
    for raw in vtt_text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")) or "-->" in line:
            continue
        if re.match(r"^\d+$", line):
            continue
        line = re.sub(r"<[^>]+>", "", line)
        line = re.sub(r"\s+", " ", line).strip()
        if not line or line == prev:
            continue
        out.append(line)
        prev = line
    return " ".join(out)


def _fetch_transcript(vid: str) -> tuple[str, dict]:
    os.makedirs(OUT_DIR, exist_ok=True)
    txt_path = os.path.join(OUT_DIR, f"{vid}.txt")
    meta_path = os.path.join(OUT_DIR, f"{vid}.json")
    if os.path.isfile(txt_path) and os.path.getsize(txt_path) > 200 and os.path.isfile(meta_path):
        return open(txt_path, encoding="utf-8").read(), json.load(open(meta_path, encoding="utf-8"))

    import shutil
    import tempfile

    url = f"https://www.youtube.com/watch?v={vid}"
    # Snap yt-dlp darf nicht direkt nach /mnt/chaostotal schreiben -> zuerst in /tmp laden!
    snap_tmp = os.path.expanduser("~/snap/yt-dlp/common")
    base_tmp = snap_tmp if os.path.isdir(snap_tmp) else tempfile.gettempdir()
    with tempfile.TemporaryDirectory(prefix="munro_", dir=base_tmp) as td:
        tmpl = os.path.join(td, f"{vid}.%(ext)s")
        cmd = [
            "yt-dlp", "--skip-download", "--write-info-json",
            "--write-subs", "--write-auto-subs", "--sub-langs", "en.*,en",
            "--sub-format", "vtt", "-o", tmpl, "--no-warnings", "--quiet", url,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or f"rc={r.returncode}").strip()[:200])

        meta = {}
        info_p = os.path.join(td, f"{vid}.info.json")
        if os.path.isfile(info_p):
            raw = json.load(open(info_p, encoding="utf-8"))
            meta = {
                "id": vid,
                "titel": raw.get("title", ""),
                "upload_date": raw.get("upload_date", ""),
                "duration_s": raw.get("duration"),
                "view_count": raw.get("view_count"),
                "url": url,
                "description": (raw.get("description") or "")[:1200],
            }

        vtts = sorted(f for f in os.listdir(td) if f.startswith(f"{vid}.") and f.endswith(".vtt"))
        text = ""
        if vtts:
            # Bevorzuge en.vtt oder en-orig.vtt
            pref = [v for v in vtts if v.endswith((".en.vtt", ".en-orig.vtt"))]
            vp = os.path.join(td, pref[0] if pref else vtts[0])
            text = _clean_vtt(open(vp, encoding="utf-8", errors="replace").read())
        if not text and meta.get("description"):
            text = meta["description"]

    open(txt_path, "w", encoding="utf-8").write(text)
    json.dump(meta, open(meta_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return text, meta


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    con_a = sqlite3.connect(ART_DB)
    con_w = sqlite3.connect(WG_DB)

    # Partner-Knoten Munro Live
    con_w.execute(
        "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
        ("PAR:MunroLive", "partner", "Munro Live (Teardowns)", "PAR:MunroLive",
         "Munro Live / Munro & Associates (EV-Teardown-Analysen, YouTube)", 2018,
         json.dumps({"land": "US", "fokus": "Serien-E-Motor-Teardowns (Tesla, Lucid, BYD, VW APP550, YASA, Nissan EESM, GM), Kühlung, Lager, Magnete",
                     "url": "https://www.youtube.com/@MunroLive/videos", "sp": ["S07", "S11", "S17"]}, ensure_ascii=False)),
    )
    for sid in ("S07", "S11", "S17"):
        con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("PAR:MunroLive", f"SCH:{sid}", "dokumentiert", 0.9))

    ok, fail = 0, 0
    for vid, fallback_title, sps in VIDEOS:
        try:
            text, meta = _fetch_transcript(vid)
            titel = meta.get("titel") or fallback_title
            url = f"https://www.youtube.com/watch?v={vid}"
            ud = str(meta.get("upload_date") or "")
            jahr = int(ud[:4]) if len(ud) >= 4 and ud[:4].isdigit() else None
            doi = f"YT:{vid}"
            con_a.execute(
                "INSERT OR REPLACE INTO articles (doi, titel, autoren, jahr, journal, url, pdf_url, zitiert, anzahl_worte, abstract, text) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (doi, f"Munro Live: {titel}", "Munro Live / Munro & Associates", jahr,
                 "YouTube-Teardown (Transkript)", url, "", int(meta.get("view_count") or 0),
                 len(text.split()), (meta.get("description") or text)[:550].strip(), text),
            )
            nid = f"ART:{doi}"
            con_w.execute(
                "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
                (nid, "artikel", f"ML: {titel}"[:48], doi, f"Munro Live: {titel}", jahr,
                 json.dumps({"quelle": "Munro Live (YouTube-Transkript)", "url": url,
                             "duration_s": meta.get("duration_s"), "worte": len(text.split()), "sp": sps}, ensure_ascii=False)),
            )
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "PAR:MunroLive", "herausgegeben_von", 0.9))
            for sid in sps:
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, f"SCH:{sid}", "gehoert_zu", 0.85))
            ok += 1
            print(f"  [OK {ok}/{len(VIDEOS)}] {vid} ({len(text.split())} Worte) | {titel[:60]}")
            time.sleep(0.8)
        except Exception as exc:
            fail += 1
            print(f"  [SKIP] {vid} | {exc}")
            # If YouTube asks for bot check / captcha, abort cleanly per guideline
            if "captcha" in str(exc).lower() or "sign in to confirm" in str(exc).lower():
                print("  [STOP] Anti-Bot/Anmelde-Sperre erkannt — breche sauber ab.")
                break

    con_a.commit(); con_w.commit()
    con_a.close(); con_w.close()
    print(f"Munro Live Import fertig: {ok} Transkripte/Einträge OK, {fail} übersprungen.")


if __name__ == "__main__":
    main()
