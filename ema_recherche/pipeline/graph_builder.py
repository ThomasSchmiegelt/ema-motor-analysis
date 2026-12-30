#!/usr/bin/env python3
"""Vollwertiger interaktiver 5-Tab-Wissensgraph-Builder
(Graph · Weißraum & Innovation · Resilienz & Zertifizierung · Analyse · PI-Chat)
für die Kernfusion-/Stellarator-Recherche-Plattform:
- Ziehen (Pan), Mausrad-Zoom, Knoten ziehen (Drag)
- Klick auf Knoten (Canvas oder Liste) -> Detail-Panel mit Nachbar-Links, Kontextkarten & Zentrieren
- Typ- & Schwerpunkt-Filter-Chips (inkl. Querschnitt S30 Weißraum & S31 Resilienz) + klickbare Legende
- Physik-Regler + Ansicht zuschneiden + Zurücksetzen
- --ohne-pi für die Windows-Offline-Variante
"""
import argparse
import datetime
import glob
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DEFAULT = os.path.join(ROOT, "obsidian", "_graph", "wissensgraph.html")


def _load_json(path: str, default=None):
    if not os.path.exists(path):
        return {} if default is None else default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def baue_daten(pi_enabled: bool):
    proj = _load_json(os.path.join(ROOT, "wissen", "projekt.json"), {})
    part = _load_json(os.path.join(ROOT, "wissen", "partner.json"), {}).get("partner", [])
    luecken = _load_json(os.path.join(ROOT, "wissen", "innovations_luecken.json"), {})
    schaden = _load_json(os.path.join(ROOT, "wissen", "schaden_analyse.json"), {})
    bom = _load_json(os.path.join(ROOT, "wissen", "ema_komponenten_bom.json"), {})
    fusion_status = _load_json(os.path.join(ROOT, "wissen", "ema_status.json"), {})
    typen = _load_json(os.path.join(ROOT, "wissen", "knotentypen.json"), {}).get("typen", {})

    # Links (url, pdf_url + im Text vorkommende Quellen-Links) aus artikel.sqlite laden (strikt read-only)
    art_links = {}
    art_db = os.path.join(ROOT, "artikel.sqlite")
    if os.path.exists(art_db):
        try:
            with sqlite3.connect(Path(art_db).as_uri() + "?mode=ro", uri=True, timeout=30.0) as con_a:
                for doi, aurl, apdf, atxt in con_a.execute("SELECT doi, url, pdf_url, text FROM articles"):
                    links = []
                    seen = set()
                    for u in (aurl or "", apdf or ""):
                        u = u.strip()
                        if u.startswith("http") and u not in seen:
                            seen.add(u); links.append(u)
                    is_wiki = "wikipedia.org" in (aurl or "")
                    for raw_u in re.findall(r"https?://[^\s)\]>\"'`]+", atxt or ""):
                        u = raw_u.rstrip(".,;:)")
                        if is_wiki and re.search(r"(?:donate\.wikimedia\.org|wikimediafoundation\.org|//(?!(?:en|de)\.wikipedia\.org)[a-z-]+\.wikipedia\.org/wiki/|action=edit|Special:|Spezial:)", u, re.I):
                            continue
                        if u not in seen and len(u) > 12:
                            seen.add(u); links.append(u)
                        if len(links) >= 12:
                            break
                    art_links[doi] = {"url": (aurl or "").strip(), "pdf_url": (apdf or "").strip(), "links": links}
        except Exception as exc:
            print(f"[graph_builder] WARN artikel.sqlite: {exc}", file=sys.stderr)

    # Eingangs-Zeitstempel aus obsidian/*.md (wann Dokumente in DB/Vault eingeflossen sind)
    obs_times = {}
    for sub in ("10_Wissen", "20_Patente", "60_Artikel"):
        for p in glob.glob(os.path.join(ROOT, "obsidian", sub, "*.md")):
            bn = os.path.splitext(os.path.basename(p))[0]
            try:
                obs_times[bn] = int(os.path.getmtime(p))
            except OSError:
                pass

    con = sqlite3.connect(Path(ROOT, "wissensgraph.sqlite").as_uri() + "?mode=ro", uri=True, timeout=30.0)
    nodes, edges = [], []
    sps = []
    for sid, name, frage, prio, rat, felder, offene in con.execute(
        "SELECT id, name, frage, prioritaet, rationale, felder, offene FROM schwerpunkte ORDER BY id"
    ):
        sps.append({"id": sid, "name": name, "frage": frage})

    for kid, typ, label, ref, titel, jahr, meta_s in con.execute(
        "SELECT id, typ, label, ref_id, titel, jahr, meta FROM knoten"
    ):
        m = json.loads(meta_s or "{}")
        clean_id = re.sub(r"^(?:ART:|PAT:)", "", kid)
        if typ in ("artikel", "patent"):
            info = art_links.get(ref) or art_links.get(clean_id)
            if info:
                if not m.get("url") and info["url"]:
                    m["url"] = info["url"]
                if not m.get("pdf_url") and info["pdf_url"]:
                    m["pdf_url"] = info["pdf_url"]
                if not m.get("url") and info["links"]:
                    m["url"] = info["links"][0]
                if info["links"]:
                    m["links"] = info["links"]
        nd = {
            "id": kid, "typ": typ, "label": label, "titel": titel or label,
            "jahr": jahr, "meta": m,
        }
        ts = obs_times.get(ref) or obs_times.get(clean_id)
        if ts:
            nd["ts"] = ts
            nd["eingang"] = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
        nodes.append(nd)
    for von, zu, typ, gw in con.execute("SELECT von, zu, typ, MAX(gewicht) FROM kanten WHERE von != zu GROUP BY von, zu, typ"):
        edges.append({"s": von, "t": zu, "typ": typ, "w": gw or 1.0})

    # Analyse-Kennzahlen direkt aus wissensgraph.sqlite berechnen
    aus_by_sp = dict(con.execute("SELECT schwerpunkt, COUNT(*) FROM aussagen GROUP BY schwerpunkt").fetchall())
    aus_total = con.execute("SELECT COUNT(*) FROM aussagen").fetchone()[0]
    aus_verif = con.execute("SELECT COUNT(*) FROM aussagen WHERE verifiziert=1").fetchone()[0]
    con.close()

    # Adjazenz & Knoten-Map für Live-Forschungs-/Lücken-Analyse
    node_map = {n["id"]: n for n in nodes}
    adj_map = {}
    for e in edges:
        adj_map.setdefault(e["s"], set()).add(e["t"])
        adj_map.setdefault(e["t"], set()).add(e["s"])

    sp_docs_map = {}
    sp_analyse = []
    for s in sps:
        sid = s["id"]
        nbs = adj_map.get("SCH:" + sid, set())
        arts = {x for x in nbs if node_map.get(x, {}).get("typ") == "artikel"}
        pats = {x for x in nbs if node_map.get(x, {}).get("typ") == "patent"}
        docs = arts | pats
        sp_docs_map[sid] = docs
        orgs, loes, recent = set(), 0, 0
        for d in docs:
            nd = node_map.get(d, {})
            m = nd.get("meta") or {}
            if m.get("loesung"):
                loes += 1
            try:
                if nd.get("jahr") and int(nd["jahr"]) >= 2024:
                    recent += 1
            except Exception:
                pass
            for nb2 in adj_map.get(d, set()):
                if node_map.get(nb2, {}).get("typ") in ("firma", "institut", "universitaet"):
                    orgs.add(nb2)
        sp_analyse.append({
            "id": sid,
            "name": s["name"],
            "art": len(arts),
            "pat": len(pats),
            "docs": len(docs),
            "aussagen": int(aus_by_sp.get(sid, 0)),
            "orgs": len(orgs),
            "loesungen": loes,
            "aktuell": recent,
        })

    pf_analyse = []
    for n in sorted((x for x in nodes if x["typ"] == "problemfeld"), key=lambda x: x["id"]):
        nbs = adj_map.get(n["id"], set())
        na = sum(1 for x in nbs if node_map.get(x, {}).get("typ") == "artikel")
        np_ = sum(1 for x in nbs if node_map.get(x, {}).get("typ") == "patent")
        pf_analyse.append({
            "id": n["id"],
            "code": n["id"].replace("PROB:", ""),
            "titel": n["titel"],
            "art": na,
            "pat": np_,
            "docs": na + np_,
        })
    pf_analyse.sort(key=lambda x: -x["docs"])

    sp_ids = [s["id"] for s in sps]
    sp_pairs_total = len(sp_ids) * (len(sp_ids) - 1) // 2
    sp_pairs_zero = []
    for i in range(len(sp_ids)):
        for j in range(i + 1, len(sp_ids)):
            a, b = sp_ids[i], sp_ids[j]
            if not (sp_docs_map[a] & sp_docs_map[b]):
                sp_pairs_zero.append([a, b])

    quellen_cnt = {}
    for n in nodes:
        if n["typ"] == "artikel":
            ref = n["id"].replace("ART:", "")
            pref = ref.split("_")[0] if "_" in ref else "SONSTIGE"
            quellen_cnt[pref] = quellen_cnt.get(pref, 0) + 1
        elif n["typ"] == "patent":
            quellen_cnt["PATENTE"] = quellen_cnt.get("PATENTE", 0) + 1

    analyse_data = {
        "docs_art": sum(1 for n in nodes if n["typ"] == "artikel"),
        "docs_pat": sum(1 for n in nodes if n["typ"] == "patent"),
        "orgs_total": sum(1 for n in nodes if n["typ"] in ("firma", "institut", "universitaet")),
        "aussagen_total": int(aus_total),
        "aussagen_verif": int(aus_verif),
        "sp_pairs_total": sp_pairs_total,
        "sp_pairs_zero": len(sp_pairs_zero),
        "sp_stats": sp_analyse,
        "pf_stats": pf_analyse,
        "quellen": quellen_cnt,
    }

    existing_ids = {n["id"] for n in nodes}
    for p in part:
        pid = p["id"] if p["id"] in existing_ids else ("PRT:" + p["id"])
        if pid not in existing_ids:
            nodes.append({"id": pid, "typ": "partner", "label": p["name"], "titel": p["name"], "meta": p})
            existing_ids.add(pid)
        for sp in list(dict.fromkeys((p.get("sch") or []) + (p.get("sp") or []))):
            edges.append({"s": pid, "t": "SCH:" + sp, "typ": "partner", "w": 1.0})

    def read_k(name):
        p = os.path.join(ROOT, "konzepte", name)
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as fh:
            return fh.read()

    return {
        "projekt": proj,
        "pi_enabled": pi_enabled,
        "typen": typen,
        "sps": sps,
        "nodes": nodes,
        "edges": edges,
        "partner": part,
        "fusion_status": fusion_status,
        "innovation": {
            "luecken": luecken,
            "schaden": schaden,
            "bom": bom,
            "konzepte_md": read_k("innovations_konzepte.md"),
            "prior_art_md": read_k("prior_art_check.md"),
            "triz_fmea_md": read_k("triz_fmea_oekonomie.md"),
            "schaden_md": read_k("schaden_bei_ausfall.md"),
            "rechner_cluster_md": read_k("weissraum_rechner_cluster.md"),
            "problemfelder_md": read_k("problemfelder.md"),
        },
        "analyse": analyse_data,
    }


HTML = r"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITEL__</title>
<style>
:root{--bg:#0d1117;--bg2:#161b22;--bg3:#21262d;--fg:#e6edf3;--fg2:#8b949e;--linie:#30363d;--fett:#f0f6fc}
*{box-sizing:border-box;margin:0;padding:0}html,body{height:100%}
body{background:var(--bg);color:var(--fg);font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;overflow:hidden}
#app{display:flex;flex-direction:column;height:100vh}
#topbar{display:flex;align-items:center;gap:14px;padding:8px 16px;background:var(--bg2);border-bottom:1px solid var(--linie);flex:none;z-index:20;flex-wrap:wrap}
#brand{display:flex;flex-direction:column;min-width:190px}
#brand h1{font-size:15px;color:var(--fett);line-height:1.2}
#brand .sub{font-size:11px;color:var(--fg2);margin-top:1px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.tab{padding:6px 12px;border-radius:8px;border:1px solid var(--linie);background:var(--bg3);color:var(--fg2);font-size:12.5px;font-weight:600;cursor:pointer;white-space:nowrap;transition:all .12s}
.tab:hover{color:var(--fett);border-color:#485360}
.tab.akt{background:#1f324a;color:var(--fett);border-color:#4a9eff;box-shadow:0 0 0 1px rgba(74,158,255,.25)}
#top-right{margin-left:auto;display:flex;align-items:center;gap:8px}
#btn-side{padding:5px 10px;border-radius:8px;border:1px solid var(--linie);background:var(--bg3);color:var(--fg);font-size:12px;cursor:pointer;white-space:nowrap}
#btn-side:hover{border-color:#4a9eff}
#llm-pill{font-size:11px;padding:4px 9px;border-radius:99px;background:#122536;color:#93c5fd;border:1px solid #24405c;white-space:nowrap}
#main{flex:1;display:flex;min-height:0;overflow:hidden}
#side{width:320px;min-width:260px;background:var(--bg2);border-right:1px solid var(--linie);padding:12px;display:flex;flex-direction:column;gap:6px;overflow-y:auto;flex:none}
#side.zu{display:none !important}
.sub{font-size:11.5px;color:var(--fg2)}
details.fsec{border-top:1px solid var(--linie);padding:5px 0 2px;margin-top:2px}
details.fsec summary{list-style:none;cursor:pointer;display:flex;align-items:center;justify-content:space-between;font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--fg2);font-weight:600;padding:4px 0;user-select:none}
details.fsec summary::-webkit-details-marker{display:none}
details.fsec summary::before{content:'▸';margin-right:6px;font-size:10px;color:#4a9eff}
details.fsec[open] summary::before{content:'▾'}
.fsec-body{padding:4px 0}
.fsec-acts{display:flex;gap:4px;margin-left:auto}
.mini-btn{font-size:10px;padding:1px 6px;border-radius:5px;border:1px solid var(--linie);background:var(--bg3);color:var(--fg2);cursor:pointer}
.mini-btn:hover{color:var(--fett);border-color:#4a9eff}
.sp-grp-lbl{font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--fg2);margin:4px 0 2px}
.chip.q-s30{border-color:#2dd4bf;background:#112b2a}
.chip.q-s31{border-color:#fb923c;background:#2e1d10}
.chip.q-s32{border-color:#00e5ff;background:#0d2933}
.subnav{position:sticky;top:0;z-index:10;display:flex;flex-wrap:wrap;gap:6px;align-items:center;padding:10px 26px;background:rgba(13,17,23,.94);backdrop-filter:blur(8px);border-bottom:1px solid var(--linie)}
.subnav a{padding:4px 10px;border-radius:99px;border:1px solid var(--linie);background:var(--bg2);color:var(--fg2);font-size:12px;text-decoration:none;font-weight:500}
.subnav a:hover{color:var(--fett);border-color:#4a9eff;background:#1b2634}
.subnav .sn-title{font-size:12px;font-weight:700;color:var(--fett);margin-right:6px}
.view-inner{max-width:1540px;margin:0 auto;padding:18px 26px 42px}
.tbl-wrap{overflow-x:auto;border:1px solid var(--linie);border-radius:8px;margin-bottom:16px;background:var(--bg2)}
.tbl-tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 10px}
.tbl-search{min-width:220px;flex:0 1 340px;padding:6px 10px;border-radius:8px;border:1px solid var(--linie);background:var(--bg2);color:var(--fg);font-size:12.5px;outline:none}
.tbl-search:focus{border-color:#4a9eff}
.tbl-count{font-size:12px;color:var(--fg2);margin-left:auto}
.k-filt{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px;align-items:center}
.k-btn{padding:4px 10px;border-radius:99px;border:1px solid var(--linie);background:var(--bg3);color:var(--fg2);font-size:12px;cursor:pointer}
.k-btn:hover{color:var(--fett);border-color:#485360}
.k-btn.akt{background:#1f324a;color:var(--fett);border-color:#4a9eff}
.bdg-ok{background:#123426;color:#5dd39e;border-color:#1f5c41}
.bdg-mid{background:#332811;color:#f7b731;border-color:#5e471a}
.bdg-warn{background:#382210;color:#fb923c;border-color:#6b3d17}
.bdg-bad{background:#38171c;color:#fb7185;border-color:#6b2632}
.bdg-info{background:#152a3d;color:#38bdf8;border-color:#264d73}
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:10px;margin:10px 0 14px}
.kpi-card{background:var(--bg2);border:1px solid var(--linie);border-radius:8px;padding:10px 13px}
.kpi-card .kv{font-size:20px;font-weight:700;color:var(--fett);line-height:1.2}
.kpi-card .kl{font-size:11.5px;color:var(--fg2);margin-top:3px}
.norm-tag{display:inline-block;padding:1px 5px;margin:2px 3px 0 0;border-radius:4px;font-size:10.5px;background:#1b2634;color:#93c5fd;border:1px solid #2b3f57;white-space:nowrap}
.regel-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px;margin:10px 0 18px}
.regel-card{background:var(--bg2);border:1px solid var(--linie);border-left:3px solid #5dd39e;border-radius:8px;padding:12px 14px;font-size:12.5px;line-height:1.5}
.regel-card b{color:var(--fett);display:block;margin-bottom:4px}
.ctx-box{margin:8px 0;padding:10px 12px;border-radius:8px;background:#162230;border:1px solid #2b4360;font-size:12px;line-height:1.45}
.ctx-box b{color:#38bdf8}
.cta-btn{display:inline-block;margin-top:6px;padding:5px 10px;border-radius:7px;border:1px solid #4a9eff;background:#1f324a;color:var(--fett);font-size:12px;font-weight:600;cursor:pointer}
.cta-btn:hover{background:#284263}
.sp-jump{color:#ff6b4a;cursor:pointer;font-weight:600;text-decoration:underline}
.konz-note{background:#172230;border-left:3px solid #38bdf8;padding:10px 13px;border-radius:6px;margin-bottom:14px;font-size:12.5px;color:var(--fg2);line-height:1.5}
th.sortable{cursor:pointer;user-select:none}
th.sortable:hover{color:var(--fett)}
.s-wrap{display:flex;gap:6px}
#suche{flex:1;min-width:0;padding:7px 9px;border-radius:8px;border:1px solid var(--linie);background:var(--bg3);color:var(--fg);font-size:12.5px;outline:none}
#suche:focus{border-color:#4a9eff}
.chips{display:flex;flex-wrap:wrap;gap:5px}
.chip{display:inline-flex;align-items:center;gap:5px;padding:3px 8px;border-radius:99px;border:1px solid var(--linie);background:var(--bg3);color:var(--fg);font-size:11.5px;cursor:pointer;user-select:none}
.chip.aus{opacity:.35;text-decoration:line-through}
.chip.sp-akt{border-color:#ff6b4a;background:#2f1d1b}
.pzeile{display:flex;flex-direction:column;gap:2px;font-size:11px;color:var(--fg2);margin:3px 0}
.pzeile label{display:flex;justify-content:space-between}
.pzeile input[type=range]{width:100%;height:12px;accent-color:#4a9eff}
.drange{position:relative;height:20px;display:flex;align-items:center}
.dr-track{position:absolute;left:0;right:0;height:4px;border-radius:99px;background:#30363d}
.dr-fill{position:absolute;height:4px;border-radius:99px;background:#4a9eff}
.drange input[type=range]{position:absolute;left:0;top:0;width:100%;height:20px;margin:0;background:none;pointer-events:none;-webkit-appearance:none;appearance:none}
.drange input[type=range]::-webkit-slider-thumb{pointer-events:auto;-webkit-appearance:none;appearance:none;width:13px;height:13px;border-radius:50%;background:#4a9eff;border:2px solid #0d1117;cursor:pointer;box-shadow:0 0 0 1px #4a9eff}
.drange input[type=range]::-moz-range-thumb{pointer-events:auto;width:13px;height:13px;border-radius:50%;background:#4a9eff;border:2px solid #0d1117;cursor:pointer}
.drange input[type=range].hi::-webkit-slider-thumb{background:#38bdf8;box-shadow:0 0 0 1px #38bdf8}
.drange input[type=range].hi::-moz-range-thumb{background:#38bdf8}
#liste{flex:1;min-height:110px;overflow-y:auto;font-size:12px;border-top:1px solid var(--linie);padding-top:6px}
.item{padding:5px 7px;border-radius:6px;cursor:pointer;border-bottom:1px solid #1f242c;display:flex;align-items:center;justify-content:space-between;gap:4px}
.item:hover{background:var(--bg3)}
.item.aus-n{opacity:.42;text-decoration:line-through}
.it-acts{display:inline-flex;gap:2px;flex:none}
.eye-b,.del-x{background:none;border:none;color:#8b949e;cursor:pointer;font-size:12px;padding:1px 4px;border-radius:4px}
.eye-b:hover{color:#38bdf8;background:#1b2c44}
.del-x:hover{color:#fb7185;background:#38171c}
.grp-row{display:flex;gap:4px;margin:4px 0}
.grp-row input[type=text]{flex:1;min-width:0;padding:4px 7px;font-size:11.5px}
.grp-row input[type=color]{width:28px;height:26px;padding:1px;border-radius:6px;cursor:pointer}
.view{flex:1;position:relative;display:none;overflow-y:auto;padding:0}
#v-graph{padding:0;overflow:hidden;display:block}
canvas{width:100%;height:100%;display:block;cursor:grab}
canvas.drag{cursor:grabbing}
#detail{position:absolute;top:14px;right:14px;width:360px;max-height:76vh;overflow-y:auto;background:rgba(22,27,34,.94);backdrop-filter:blur(10px);border:1px solid var(--linie);border-radius:12px;padding:14px 16px;display:none;z-index:6;box-shadow:0 12px 36px #000a;font-size:12.5px;line-height:1.5}
#detail .d-close{position:absolute;top:10px;right:10px;background:none;border:none;color:var(--fg2);font-size:15px;cursor:pointer}
#detail h2{font-size:15px;color:var(--fett);margin:0 22px 6px 0;border:none;padding:0}
#detail .d-meta{color:var(--fg2);font-size:11.5px;margin-bottom:8px}
#detail .d-nb{display:inline-block;margin:2px 4px 2px 0;padding:2px 7px;border-radius:99px;border:1px solid var(--linie);background:var(--bg3);color:#38bdf8;font-size:11px;cursor:pointer}
#detail .d-nb:hover{border-color:#38bdf8}
#hinweis{position:absolute;top:12px;left:12px;background:rgba(22,27,34,.82);border:1px solid var(--linie);border-radius:9px;padding:6px 11px;font-size:11.5px;color:var(--fg2);pointer-events:none;z-index:4}
#legend{position:absolute;bottom:12px;left:12px;right:12px;display:flex;flex-wrap:wrap;gap:6px 14px;background:rgba(22,27,34,.88);backdrop-filter:blur(8px);border:1px solid var(--linie);border-radius:10px;padding:8px 14px;font-size:11.5px;color:var(--fg2);z-index:4}
.lg{display:inline-flex;align-items:center;gap:5px;cursor:pointer;white-space:nowrap;user-select:none}
.lg.aus{opacity:.35;text-decoration:line-through}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;flex:none}
.card{background:var(--bg2);border:1px solid var(--linie);border-radius:10px;padding:15px 18px;margin-bottom:14px;line-height:1.55;font-size:13.5px}
h2{font-size:17px;color:var(--fett);margin:14px 0 8px;border-bottom:1px solid var(--linie);padding-bottom:5px}
table{width:100%;border-collapse:collapse;font-size:12.5px;background:var(--bg2);border:1px solid var(--linie);margin-bottom:14px}
th,td{padding:7px 9px;border-bottom:1px solid var(--linie);text-align:left;vertical-align:top} th{background:var(--bg3);color:var(--fg2);position:sticky;top:0;z-index:2;white-space:nowrap}
input,textarea,select{background:var(--bg3);color:var(--fg);border:1px solid var(--linie);border-radius:7px;padding:8px 10px;font-size:13px}
.btn{padding:6px 11px;border-radius:8px;border:1px solid #4a9eff;background:#1f324a;color:var(--fett);font-size:12px;font-weight:600;cursor:pointer}
.btn:disabled{opacity:.5;cursor:wait}
.btn-sub{padding:5px 9px;border-radius:7px;border:1px solid var(--linie);background:var(--bg3);color:var(--fg2);font-size:11.5px;cursor:pointer}
.btn-sub:hover{color:var(--fett);border-color:#ff6b4a}
.bdg{display:inline-block;padding:2px 8px;border-radius:99px;font-size:11px;font-weight:600;background:#123426;color:#5dd39e;border:1px solid #1f5c41}
#v-pi{flex-direction:column;gap:12px;padding:18px 24px}
#pi-log{flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:8px;min-height:180px}
.msg{max-width:88%;padding:11px 14px;border-radius:10px;border:1px solid var(--linie);font-size:13.5px;line-height:1.5}
.msg-u{align-self:flex-end;background:#1b2c44} .msg-a{align-self:flex-start;background:var(--bg2)}
#run-log{background:#090c10;border:1px solid var(--linie);border-radius:8px;padding:8px 10px;font-family:monospace;font-size:11.5px;max-height:130px;overflow-y:auto;color:#8b949e;white-space:pre-wrap}
#ziel-box{display:none;background:#111722;border:1px solid var(--linie);border-radius:10px;padding:10px 12px;margin-bottom:4px}
#ziel-head{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:12.5px;margin-bottom:6px;flex-wrap:wrap}
#ziel-bar-wrap{width:100%;height:10px;background:#090c10;border:1px solid var(--linie);border-radius:999px;overflow:hidden}
#ziel-bar{height:100%;width:0%;background:linear-gradient(90deg,#38bdf8,#2dd4bf);transition:width .4s ease}
#ziel-msg{font-size:12px;color:var(--fg2);margin-top:6px;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
</style></head><body>
<div id="app">
  <header id="topbar">
    <div id="brand">
      <h1 id="p-name"></h1>
      <div class="sub" id="p-sub"></div>
    </div>
    <nav class="tabs" aria-label="Hauptansichten">
      <button id="t-graph" class="tab akt" onclick="setTab('graph')">Graph</button>
      <button id="t-innov" class="tab" onclick="setTab('innov')">Weißraum &amp; Innovation</button>
      <button id="t-resilienz" class="tab" onclick="setTab('resilienz')">Resilienz &amp; Zertifizierung</button>
      <button id="t-analyse" class="tab" onclick="setTab('analyse')">Analyse</button>
      <button id="t-pi" class="tab" style="display:none" onclick="setTab('pi')">PI-Chat</button>
    </nav>
    <div id="top-right">
      <button id="btn-side" title="Filter-Seitenleiste ein-/ausblenden" onclick="toggleSidebar()">☰ Filter</button>
      <span id="llm-pill" title="Graph, Weißraum, Resilienz &amp; Analyse sind 100 % deterministisch. Ein lokales LLM (Ollama) läuft nur im PI-Tab.">⚙️ Deterministisch (kein Live-LLM)</span>
    </div>
  </header>
  <div id="main">
  <aside id="side">
    <div class="s-wrap">
      <input id="suche" type="search" placeholder="Knoten suchen…">
      <button class="btn-sub" onclick="resetAll()" title="Filter &amp; Ansicht zurücksetzen">Reset</button>
    </div>
    <details class="fsec" open>
      <summary><span>Schwerpunkte (Legende &amp; Fokus)</span></summary>
      <div class="fsec-body">
        <div id="cluster-bar" style="display:none;gap:5px;flex-wrap:wrap;margin-bottom:5px">
          <button class="btn-sub" onclick="recluster('zuordnen')" title="Alle Artikel &amp; Patente schnell (ohne GPU) den Top-3 Schwerpunkten &amp; Top-2 Problemfeldern neu zuordnen">🔄 Cluster schärfen</button>
          <button class="btn-sub" onclick="recluster('ki')" title="Per lokalem LLM neue Schwerpunkte &amp; Problemfelder erkennen und Zuordnungen erneuern">✨ KI-Cluster</button>
          <button class="btn-sub" onclick="regenerateGraph('schnell')" title="Wissensgraph &amp; SQLite-DBs aus allen Seeds und vorhandenen Dokumenten komplett neu aufbauen (~5 s)">♻️ Regenerieren</button>
          <button class="btn-sub" onclick="regenerateGraph('voll')" title="Alle offenen PI-Tiefenrecherchen (W/P/A/G/N/O) + deutsche Übersetzung + Graph-Neuaufbau im Hintergrund starten">🌐 Voll-Regen (PI)</button>
        </div>
        <div id="cluster-st" class="sub" style="display:none"></div>
        <div id="spchips" style="display:flex;flex-direction:column;gap:4px"></div>
      </div>
    </details>
    <details class="fsec" open>
      <summary><span>Knotentypen</span><span class="fsec-acts"><button type="button" class="mini-btn" onclick="setAllTypes(true,event)">Alle</button><button type="button" class="mini-btn" onclick="setAllTypes(false,event)">Keine</button></span></summary>
      <div class="fsec-body"><div class="chips" id="typchips"></div></div>
    </details>
    <details class="fsec" id="zeit-box">
      <summary><span>Zeitverlauf (DB-Eingang)</span></summary>
      <div class="fsec-body" style="display:flex;flex-direction:column;gap:5px">
        <div style="display:flex;justify-content:space-between;align-items:center;font-size:10.5px;color:var(--fg2);gap:4px">
          <span id="zeit-lbl" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">Alle Dokumente</span>
          <span id="zeit-cnt" style="color:var(--fg);font-variant-numeric:tabular-nums;white-space:nowrap"></span>
        </div>
        <div class="drange">
          <div class="dr-track"></div><div id="zeit-fill" class="dr-fill"></div>
          <input id="r-zeit-von" type="range" min="0" max="0" step="60" value="0" title="Ab Zeitpunkt">
          <input id="r-zeit-bis" class="hi" type="range" min="0" max="0" step="60" value="0" title="Bis Zeitpunkt">
        </div>
        <div style="display:flex;gap:6px;align-items:center;justify-content:space-between">
          <label style="font-size:10.5px;color:var(--fg2);display:flex;align-items:center;gap:4px;cursor:pointer">
            <input id="c-zeit-nb" type="checkbox" checked> Verbundene mitfiltern
          </label>
          <div style="display:flex;gap:4px">
            <button id="b-zeit-play" class="btn-sub" style="padding:2px 7px;font-size:11px" onclick="toggleZeitPlay()" title="Zeitverlauf abspielen">▶</button>
            <button class="btn-sub" style="padding:2px 7px;font-size:11px" onclick="setLetzteSuche()" title="Letzter Recherche-Lauf">Letzte</button>
            <button class="btn-sub" style="padding:2px 7px;font-size:11px" onclick="resetZeit()" title="Alle Zeitpunkte">Alle</button>
          </div>
        </div>
      </div>
    </details>
    <details class="fsec" id="deg-box">
      <summary><span>Verbindungen (Grad)</span></summary>
      <div class="fsec-body" style="display:flex;flex-direction:column;gap:5px">
        <div style="display:flex;justify-content:space-between;align-items:center;font-size:11px;color:var(--fg2)">
          <span>Von – Bis Grad</span>
          <span id="deg-cnt" style="color:var(--fg);font-variant-numeric:tabular-nums">Alle</span>
        </div>
        <div class="drange">
          <div class="dr-track"></div><div id="deg-fill" class="dr-fill"></div>
          <input id="r-deg-min" type="range" min="0" max="50" step="1" value="0" title="Minimale Anzahl Verbindungen">
          <input id="r-deg-max" class="hi" type="range" min="0" max="50" step="1" value="50" title="Maximale Anzahl Verbindungen (50 = ∞)">
        </div>
        <div style="display:flex;gap:6px;align-items:center;justify-content:space-between">
          <div style="display:flex;gap:4px;align-items:center;font-size:11px;color:var(--fg2)">
            <span>Von</span>
            <input id="n-deg-min" type="number" min="0" value="0" style="width:48px;padding:2px 4px;border-radius:6px;border:1px solid var(--linie);background:var(--bg2);color:var(--fg);font-size:11px;text-align:right">
            <span>Bis</span>
            <input id="n-deg-max" type="number" min="0" placeholder="∞" style="width:48px;padding:2px 4px;border-radius:6px;border:1px solid var(--linie);background:var(--bg2);color:var(--fg);font-size:11px;text-align:right">
          </div>
          <button class="btn-sub" style="padding:2px 6px;font-size:11px" onclick="resetDeg()">Alle</button>
        </div>
      </div>
    </details>
    <details class="fsec">
      <summary><span>Problemfelder (PF01–PF25)</span></summary>
      <div class="fsec-body"><div id="pfchips" style="display:flex;flex-direction:column;gap:4px"></div></div>
    </details>
    <details class="fsec">
      <summary><span>Eigene Gruppen</span></summary>
      <div class="fsec-body">
        <div class="grp-row">
          <input id="g-name" type="text" placeholder="Neue Gruppe…">
          <input id="g-col" type="color" value="#38bdf8" title="Gruppenfarbe">
          <button class="btn-sub" onclick="createGroup()">+</button>
        </div>
        <div class="chips" id="grpchips"></div>
        <div id="grp-edit" style="display:none;background:var(--bg3);border:1px solid var(--linie);border-radius:8px;padding:8px;margin-top:4px;font-size:11.5px"></div>
      </div>
    </details>
    <details class="fsec">
      <summary><span>Physik &amp; Ansicht</span></summary>
      <div class="fsec-body">
        <div class="pzeile"><label>Abstoßung <output id="o-rep">900</output></label><input id="r-rep" type="range" min="100" max="4000" step="50" value="900"></div>
        <div class="pzeile"><label>Anziehung <output id="o-spr">0.05</output></label><input id="r-spr" type="range" min="0.005" max="0.2" step="0.005" value="0.05"></div>
        <div class="pzeile"><label>Ruhelänge <output id="o-ruhe">1.00</output></label><input id="r-ruhe" type="range" min="0.4" max="2.5" step="0.05" value="1"></div>
        <div class="pzeile"><label>Zentralkraft <output id="o-zent">0.0030</output></label><input id="r-zent" type="range" min="0" max="0.012" step="0.0005" value="0.003"></div>
        <div style="display:flex;gap:6px;margin-top:4px">
          <button class="btn-sub" onclick="resetPhy()">Standard</button>
          <button class="btn-sub" onclick="fitView()">Ansicht zuschneiden</button>
        </div>
      </div>
    </details>
    <div id="hid-bar" class="sub" style="display:none;justify-content:space-between;align-items:center">
      <span id="hid-cnt"></span>
      <button class="btn-sub" style="padding:2px 6px;font-size:10.5px" onclick="showAllHidden()">Alle einblenden</button>
    </div>
    <div id="liste"></div>
  </aside>

  <div id="v-graph" class="view">
    <canvas id="cv"></canvas>
    <div id="hinweis">Ziehen = verschieben · Rad = zoomen · Knoten ziehen · Klick = Details &amp; Nachbarn</div>
    <div id="detail"><button class="d-close" onclick="closeDetail()">✕</button><div id="d-body"></div></div>
    <div id="legend"></div>
  </div>

  <div id="v-innov" class="view"></div>
  <div id="v-resilienz" class="view"></div>
  <div id="v-analyse" class="view"></div>

  <div id="v-pi" class="view">
    <details class="card" open>
      <summary style="cursor:pointer;font-weight:700;color:#38bdf8">🚀 Neues Recherche-Thema aufbauen (PI generiert Schwerpunkte, Begriffe &amp; Themen-TSVs)</summary>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px">
        <input id="s-thema" placeholder="Was möchtest du recherchieren? (Thema / Technologie / Fragestellung)" style="grid-column:1/3">
        <input id="s-ort" placeholder="Standort / Region (optional – z. B. München, Unterföhring)">
        <input id="s-foerder" placeholder="Förderaufruf / Projektanlass (optional – z. B. ZIM, SustainDC)">
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:10px;margin-top:9px;font-size:12px;color:var(--fg2)">
        <b style="color:var(--fg)">Verwendungszweck (Multiple Choice):</b>
        <label><input type="checkbox" class="z-chk" value="Technologischer Überblick" checked> Technologischer Überblick</label>
        <label><input type="checkbox" class="z-chk" value="Innovations- & Weißraumfindung" checked> Innovations-/Weißraumfindung</label>
        <label><input type="checkbox" class="z-chk" value="FTO- & Patent-Vorprüfung"> FTO-/Patent-Check</label>
        <label><input type="checkbox" class="z-chk" value="Bauteilresilienz, FMEA & Schaden-bei-Ausfall"> Resilienz / FMEA / Schaden</label>
        <label><input type="checkbox" class="z-chk" value="Wettbewerbs- & Anbieter-Screening"> Wettbewerb &amp; Anbieter</label>
        <label><input type="checkbox" class="z-chk" value="Förderantrag / Projektskizze"> Förderantrag</label>
        <label><input type="checkbox" class="z-chk" value="Lokaler / Regionaler Fokus"> Lokaler Fokus</label>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:10px;margin-top:7px;font-size:12px;color:var(--fg2)">
        <b style="color:var(--fg)">Quellen:</b>
        <label><input type="checkbox" class="q-chk" value="wissen" checked> Fachartikel / Wissen (W*)</label>
        <label><input type="checkbox" class="q-chk" value="patente" checked> Patente (P*)</label>
        <label><input type="checkbox" class="q-chk" value="arxiv" checked> arXiv-Paper (A*)</label>
        <label><input type="checkbox" class="q-chk" value="gesetze" checked> EU/DE-Gesetze &amp; Normen (G*)</label>
        <label><input type="checkbox" class="q-chk" value="standards" checked> NASA / ESA ECSS / DoD MIL-STD (N*)</label>
        <label><input type="checkbox" class="q-chk" value="oss" checked> GitHub &amp; Hugging Face (O*)</label>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:10px;margin-top:7px;font-size:12px;color:var(--fg2)">
        <b style="color:var(--fg)">Suchsprachen (Ergebnisse immer → Deutsch):</b>
        <label><input type="checkbox" class="s-chk" value="de" checked> DE</label>
        <label><input type="checkbox" class="s-chk" value="en" checked> EN</label>
        <label><input type="checkbox" class="s-chk" value="zh" checked> ZH (Chinesisch)</label>
        <label><input type="checkbox" class="s-chk" value="ja"> JA (Japanisch)</label>
        <label><input type="checkbox" class="s-chk" value="ko"> KO (Koreanisch)</label>
      </div>
      <div style="display:flex;gap:8px;margin-top:10px;align-items:center;flex-wrap:wrap">
        <button class="btn" id="btn-setup" onclick="runSetup()">1. Projekt &amp; Themen aufbauen</button>
        <label style="font-size:12px;color:var(--fg2)">Limit:
          <select id="s-lim-art" style="padding:6px 7px;font-size:12px" onchange="toggleLimArt()">
            <option value="zeit" selected>Zeit (Min.)</option>
            <option value="anzahl">Anzahl Pakete</option>
          </select>
        </label>
        <input id="s-lim-val" type="number" min="0" value="60" style="width:74px;padding:6px 8px;font-size:12px" title="0 = unbegrenzt">
        <button class="btn" id="btn-run" style="border-color:#5dd39e;background:#123426" onclick="runLauf()">2. PI-Recherchelauf starten</button>
        <button class="btn" style="border-color:#fb7185;background:#38171c" onclick="stopLauf()">Stop</button>
        <span id="setup-stat" class="sub"></span>
      </div>
      <div id="run-log" style="margin-top:8px;display:none"></div>
    </details>
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:12.5px">
      <b>PI Datenbank-Chat (lokales Ollama – einziges Live-LLM)</b>
      <span id="pi-stat" class="bdg">Prüfe…</span>
      <select id="pi-mod"><option value="muse-glimmer-1.5:ctx100k" selected>muse-glimmer-1.5 (100k)</option><option value="qwen4:ctx100k">qwen4 (100k)</option><option value="qwen3.8:27b-mtp-q4_K_M-ctx100k">qwen3.8 (27B)</option></select>
      <label style="display:inline-flex;gap:5px;align-items:center"><input type="checkbox" id="pi-web" checked> Web, GitHub &amp; Hugging Face</label>
    </div>
    <div id="ziel-box">
      <div id="ziel-head">
        <b id="ziel-title">Recherche-Fortschritt</b>
        <span id="ziel-cnt" class="bdg">0 / 0 (0 %)</span>
      </div>
      <div id="ziel-bar-wrap"><div id="ziel-bar"></div></div>
      <div id="ziel-msg">
        <span id="ziel-txt"></span>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn" id="btn-reload-ziel" style="display:none;padding:4px 10px;font-size:11.5px;border-color:#5dd39e;background:#123426" onclick="location.reload()">✓ Ergebnisse in Graph laden</button>
          <button class="btn" id="btn-expand" style="display:none;padding:4px 10px;font-size:11.5px;border-color:#facc15;background:#3a2f0b" onclick="expandSearch()">Suche breiter anpassen</button>
        </div>
      </div>
    </div>
    <details id="vor-box" style="background:var(--bg2);border:1px solid var(--linie);border-radius:10px;padding:8px 12px;margin-bottom:4px">
      <summary style="cursor:pointer;font-size:12.5px;font-weight:600;color:#2dd4bf">🔎 Vorschläge für tiefere Recherche (<span id="vor-cnt">0</span> offen · Einzeldokumente angereichert: <span id="vor-einzel">0/0</span>)</summary>
      <div id="vor-stat" class="sub" style="margin-top:6px;display:none"></div>
      <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:6px">
        <button class="btn-sub" onclick="toggleAllVor(true)">☑ Alle offenen wählen</button>
        <button class="btn-sub" onclick="toggleAllVor(false)">☐ Auswahl aufheben</button>
        <button class="btn-sub" id="btn-vor-batch" style="border-color:#5dd39e;color:#5dd39e" onclick="runSelectedVorschlaege()" disabled>▶ Ausgewählte ausführen (0)</button>
      </div>
      <div id="queue-bar" style="display:none;margin-top:6px;padding:6px 8px;background:#192231;border:1px solid #38bdf8;border-radius:6px;font-size:12px;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <span id="queue-txt"></span>
        <button class="btn-sub" style="color:#fb7185;border-color:#fb7185" onclick="clearQueue()">Warteschlange leeren</button>
      </div>
      <div id="vor-list" style="margin-top:8px;display:flex;flex-direction:column;gap:6px;max-height:180px;overflow-y:auto"></div>
    </details>
    <div id="pi-log"><div class="msg msg-a">Beschreibe oben dein Thema (oder stelle unten direkt eine Frage an Datenbank &amp; Web).</div></div>
    <form id="pi-form" style="display:flex;gap:8px">
      <input id="pi-in" style="flex:1" placeholder="Frage an DB &amp; Web – oder direkt starten: /suche &lt;Thema&gt; (z. B. Wann erlischt KTA/ASME? Was kostet die Ersatzspulen-BOM?)…" autocomplete="off">
      <button class="btn" id="pi-send" type="submit">Senden</button>
    </form>
  </div>
  </div>
</div>
<script>
const D = __DATA__;
const TYPEN = Object.assign({
  schwerpunkt: {name:'Schwerpunkt', farbe:'#ff6b4a', r:14},
  begriff:     {name:'Begriff',     farbe:'#5dd39e', r:9},
  artikel:     {name:'Artikel/Wissen', farbe:'#2dd4bf', r:8},
  patent:      {name:'Patent',      farbe:'#4a9eff', r:8},
  partner:     {name:'Partner/Akteur', farbe:'#f7b731', r:9},
  akteur:      {name:'Akteur',      farbe:'#c084fc', r:8},
  problemfeld: {name:'Problemfeld', farbe:'#f43f5e', r:10},
  cad_simulation: {name:'CAD und Simulation', farbe:'#84cc16', r:8},
  datensatz_modell: {name:'Datensatz / KI-Modell', farbe:'#06b6d4', r:9},
  ema_lauf: {name:'EMA-Rechnung (db)', farbe:'#00e5ff', r:9},
  maschinen_referenz: {name:'Maschinen-Referenz', farbe:'#fb7185', r:9},
  werkstoff: {name:'Werkstoff / Magnet', farbe:'#a3e635', r:8},
  konstruktion: {name:'Konstruktion (EMA)', farbe:'#00e5ff', r:9},
}, D.typen || {});
document.getElementById('p-name').textContent = D.projekt.name || 'Recherche-Plattform';
document.getElementById('p-sub').textContent = (D.projekt.thema || '') + (D.projekt.standort ? ' · ' + D.projekt.standort : '');
if(D.pi_enabled){
  document.getElementById('t-pi').style.display = 'inline-block';
  const cb = document.getElementById('cluster-bar'); if(cb) cb.style.display = 'flex';
}
async function regenerateGraph(modus){
  if(modus==='voll' && !confirm('Voll-Regenerieren startet alle offenen PI-Tiefenrecherchen (muse 1.5) + deutsche Übersetzung + Neuaufbau im Hintergrund. Fortfahren?')) return;
  const st = document.getElementById('cluster-st');
  if(st){ st.style.display='block'; st.textContent = modus==='voll' ? 'Starte Voll-Regenerierung (PI) im Hintergrund…' : 'Regeneriere Wissensgraph aus Seeds & Bestand (~5 s)…'; }
  try{
    const base = window.location.origin.startsWith('http') ? window.location.origin : 'http://127.0.0.1:8767';
    const r = await fetch(base + '/api/regenerate', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({modus})
    });
    const d = await r.json();
    if(!r.ok || d.error) throw new Error(d.error || ('HTTP '+r.status));
    if(st) st.textContent = d.meldung || 'Regenerierung gestartet.';
    if(modus==='schnell') setTimeout(()=>window.location.reload(), 900);
  }catch(e){
    if(st) st.textContent = 'Fehler beim Regenerieren (läuft start_recherche.sh auf :8767?): ' + e.message;
  }
}

async function recluster(modus){
  const st = document.getElementById('cluster-st');
  if(st){ st.style.display = 'block'; st.textContent = modus==='ki' ? '⏳ KI-Clustering läuft (Ollama)…' : '⏳ Cluster-Zuordnungen werden geschärft…'; }
  try{
    const r = await fetch((window.location.origin.startsWith('http') ? window.location.origin : 'http://127.0.0.1:8767') + '/api/recluster', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({modus})
    });
    const txt = await r.text();
    let j = null;
    try { j = JSON.parse(txt); } catch(_) {}
    if(!j){
      if(st) st.textContent = `PI-Server-Fehler (HTTP ${r.status}): Bitte ./start_recherche.sh neu starten.`;
      return;
    }
    if(j.ok){
      if(st) st.textContent = (j.meldung || '✅ Cluster erneuert') + ' – lade neu…';
      setTimeout(()=>location.reload(), 900);
    } else {
      if(st) st.textContent = j.error || 'Fehler beim Re-Clustering';
    }
  }catch(e){
    if(st) st.textContent = 'PI-Server nicht erreichbar: ' + e.message;
  }
}

function esc(s){ return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;'); }
function escJs(s){ return esc(String(s||'').replace(/\\/g,'\\\\').replace(/'/g,"\\'")); }
function mdInline(s){
  return s
    .replace(/\*\*(.*?)\*\*/g,'<b>$1</b>')
    .replace(/`([^`]+)`/g,'<code>$1</code>')
    .replace(/\*(?!\s)([^*]+?)\*/g,'<i>$1</i>');
}
function md(t){
  const lines = String(t||'').split(/\r?\n/);
  let out = [], i = 0;
  while(i < lines.length){
    const raw = lines[i];
    if(raw.trim().startsWith('|') && i+1 < lines.length && /^\s*\|[\s:\-|]+\|\s*$/.test(lines[i+1])){
      const hdr = raw.trim().replace(/^\||\|$/g,'').split('|').map(c=>`<th>${mdInline(esc(c.trim()))}</th>`).join('');
      i += 2;
      let rows = [];
      while(i < lines.length && lines[i].trim().startsWith('|')){
        const cols = lines[i].trim().replace(/^\||\|$/g,'').split('|').map(c=>`<td>${mdInline(esc(c.trim()))}</td>`).join('');
        rows.push(`<tr>${cols}</tr>`);
        i++;
      }
      out.push(`<div style="overflow-x:auto;margin:8px 0"><table><thead><tr>${hdr}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`);
      continue;
    }
    const tr = raw.trim();
    if(!tr){ out.push('<div style="height:6px"></div>'); i++; continue; }
    if(/^---+$/.test(tr)){ out.push('<hr style="border:0;border-top:1px solid var(--linie);margin:10px 0">'); i++; continue; }
    if(tr.startsWith('### ')){ out.push(`<h4 style="color:#f7b731;margin:10px 0 4px">${mdInline(esc(tr.slice(4)))}</h4>`); i++; continue; }
    if(tr.startsWith('## ')){ out.push(`<h3 style="color:#38bdf8;margin:12px 0 6px;font-size:15px">${mdInline(esc(tr.slice(3)))}</h3>`); i++; continue; }
    if(tr.startsWith('# ')){ out.push(`<h2>${mdInline(esc(tr.slice(2)))}</h2>`); i++; continue; }
    if(tr.startsWith('> ')){ out.push(`<div style="border-left:3px solid #38bdf8;padding:4px 10px;margin:6px 0;color:var(--fg2);background:var(--bg3);border-radius:0 4px 4px 0">${mdInline(esc(tr.slice(2)))}</div>`); i++; continue; }
    if(/^[-*]\s+/.test(tr)){ out.push(`<div style="margin:3px 0 3px 12px">• ${mdInline(esc(tr.replace(/^[-*]\s+/,'')))}</div>`); i++; continue; }
    if(/^\d+\.\s+/.test(tr)){ out.push(`<div style="margin:3px 0 3px 12px">${mdInline(esc(tr))}</div>`); i++; continue; }
    out.push(`<div style="margin:3px 0">${mdInline(esc(raw))}</div>`);
    i++;
  }
  return out.join('');
}

let _sideUserOpen = true;
let _activeTab = 'graph';
function toggleSidebar(){
  _sideUserOpen = !_sideUserOpen;
  const s = document.getElementById('side');
  if(s && _activeTab === 'graph') s.classList.toggle('zu', !_sideUserOpen);
  if(_activeTab === 'graph') setTimeout(resize, 30);
}
function setTab(m){
  _activeTab = m;
  ['graph','innov','resilienz','analyse','pi'].forEach(k=>{
    const tb = document.getElementById('t-'+k);
    const vw = document.getElementById('v-'+k);
    if(tb) tb.classList.toggle('akt', k===m);
    if(vw) vw.style.display = (k===m) ? (k==='pi'?'flex':'block') : 'none';
  });
  const side = document.getElementById('side');
  const btnSide = document.getElementById('btn-side');
  if(side) side.classList.toggle('zu', m !== 'graph' || !_sideUserOpen);
  if(btnSide) btnSide.style.display = (m === 'graph') ? 'inline-block' : 'none';
  const pill = document.getElementById('llm-pill');
  if(pill){
    if(m === 'pi'){
      pill.textContent = '🤖 Lokales Ollama (PI-Chat)';
      pill.style.background = '#123426';
      pill.style.color = '#5dd39e';
      pill.style.borderColor = '#1f5c41';
    } else {
      pill.textContent = '⚙️ Deterministisch (kein Live-LLM)';
      pill.style.background = '#122536';
      pill.style.color = '#93c5fd';
      pill.style.borderColor = '#24405c';
    }
  }
  if(m==='graph'){ resize(); }
  if(m==='pi'){ checkHealth(); }
}

// ---------- Force-Graph State (wie Ausgangsgraph!)
const cv = document.getElementById('cv'), ctx = cv.getContext('2d');
const spNodesList = D.nodes.filter(n=>n.typ==='schwerpunkt');
const spIdxMap = new Map(spNodesList.map((n,idx)=>[n.id, idx]));
const nodes = D.nodes.map((n,i)=>{
  if(n.typ === 'schwerpunkt'){
    const si = spIdxMap.get(n.id) || 0;
    const ang = (si / Math.max(spNodesList.length, 1)) * Math.PI * 2;
    return {...n, x: Math.cos(ang)*240, y: Math.sin(ang)*240, vx:0, vy:0, vis:true};
  }
  const ang = (i / Math.max(D.nodes.length, 1)) * Math.PI * 2;
  const rad = 160 + (i % 5) * 45;
  return {...n, x: Math.cos(ang)*rad, y: Math.sin(ang)*rad, vx:0, vy:0, vis:true};
});
const byId = new Map(nodes.map(n=>[n.id, n]));
const edges = D.edges.map(e=>({...e, s:byId.get(e.s), t:byId.get(e.t)})).filter(e=>e.s && e.t);
const adj = new Map(nodes.map(n=>[n.id, new Set()]));
edges.forEach(e=>{ adj.get(e.s.id).add(e.t.id); adj.get(e.t.id).add(e.s.id); });

const hiddenTypes = new Set([...Object.keys(TYPEN), ...nodes.map(n=>n.typ)]);
hiddenTypes.delete('schwerpunkt');
hiddenTypes.delete('problemfeld');
const hiddenNodes = new Set(JSON.parse(localStorage.getItem('rch-hidden') || '[]'));
let groups = JSON.parse(localStorage.getItem('rch-groups') || '[]');
let activeSp = null, activePf = null, activeGrp = null, searchQ = '', sel = null, hover = null;
let ox = 0, oy = 0, scale = 1;
const PHY_STD = {rep:900, spr:0.05, ruhe:1.0, zent:0.003};
let PHY = {...PHY_STD};
try{ const g = JSON.parse(localStorage.getItem('rch-physik')||'null'); if(g && isFinite(g.rep)) PHY = {...PHY_STD, ...g}; }catch(e){}
function savePhy(){ try{ localStorage.setItem('rch-physik', JSON.stringify(PHY)); }catch(e){} alpha = Math.max(alpha, 0.45); }
function saveHidden(){ try{ localStorage.setItem('rch-hidden', JSON.stringify(Array.from(hiddenNodes))); }catch(e){} }
function saveGroups(){ try{ localStorage.setItem('rch-groups', JSON.stringify(groups)); }catch(e){} }
let dragging = null, panning = false, moved = false, lx = 0, ly = 0, alpha = 1.0;

// Filter-Chips & Legende aufbauen
function buildFilters(){
  const tc = document.getElementById('typchips'), lg = document.getElementById('legend');
  const counts = {};
  nodes.forEach(n=>{ counts[n.typ] = (counts[n.typ]||0)+1; });
  const keys = Object.keys(TYPEN).filter(k=>counts[k] || (D.typen && D.typen[k]));
  tc.innerHTML = keys.map(k=>`<span class="chip${hiddenTypes.has(k)?' aus':''}" data-t="${k}" onclick="toggleTyp('${k}')"><span class="dot" style="background:${TYPEN[k].farbe}"></span>${TYPEN[k].name} (${counts[k]||0})</span>`).join('');
  lg.innerHTML = keys.map(k=>`<span class="lg${hiddenTypes.has(k)?' aus':''}" data-t="${k}" onclick="toggleTyp('${k}')"><span class="dot" style="background:${TYPEN[k].farbe}"></span>${TYPEN[k].name}</span>`).join('') +
    (byId.has('SCH:S30') ? `<span class="lg" title="Querschnitt S30 Weißraum fokussieren" onclick="toggleSp('S30')"><span class="dot" style="background:#ff6b4a;box-shadow:0 0 0 2px #2dd4bf"></span>S30 Weißraum</span>` : '') +
    (byId.has('SCH:S31') ? `<span class="lg" title="Querschnitt S31 Resilienz fokussieren" onclick="toggleSp('S31')"><span class="dot" style="background:#ff6b4a;box-shadow:0 0 0 2px #fb923c"></span>S31 Resilienz</span>` : '') +
    (byId.has('SCH:S32') ? `<span class="lg" title="Querschnitt S32 Eigene EMA-Rechnungen fokussieren" onclick="toggleSp('S32')"><span class="dot" style="background:#ff6b4a;box-shadow:0 0 0 2px #00e5ff"></span>S32 EMA-Rechnungen</span>` : '');

  const spc = document.getElementById('spchips');
  const sps = (D.sps && D.sps.length ? D.sps : nodes.filter(n=>n.typ==='schwerpunkt').map(n=>({id:n.label, name:n.titel})))
    .slice().sort((a,b)=>String(a.id).localeCompare(String(b.id), undefined, {numeric:true}));
  const qIds = new Set(['S30', 'S31', 'S32']);
  const qSps = sps.filter(s=>qIds.has(s.id));
  const tSps = sps.filter(s=>!qIds.has(s.id));
  const renderSpChip = s=>{
    const cnt = (adj.get('SCH:'+s.id)||new Set()).size;
    const extraCls = s.id==='S30' ? ' q-s30' : (s.id==='S31' ? ' q-s31' : (s.id==='S32' ? ' q-s32' : ''));
    const dotCol = s.id==='S30' ? '#2dd4bf' : (s.id==='S31' ? '#fb923c' : (s.id==='S32' ? '#00e5ff' : '#ff6b4a'));
    return `<span class="chip${extraCls}" style="display:flex;align-items:center;gap:6px;width:100%;justify-content:flex-start;text-align:left;line-height:1.25;padding:4px 8px" data-sp="${esc(s.id)}" onclick="toggleSp('${escJs(s.id)}')" title="${esc(s.name)}"><span class="dot" style="background:${dotCol};flex-shrink:0"></span><span><b>${esc(s.id)}</b> · ${esc(s.name)} <span style="color:var(--fg2)">(${cnt})</span></span></span>`;
  };
  spc.innerHTML =
    (qSps.length ? `<div class="sp-grp-lbl">Querschnitt (Weißraum, Resilienz &amp; Eigenprojekt)</div>` + qSps.map(renderSpChip).join('') : '') +
    `<div class="sp-grp-lbl">Themen (S01–S29)</div>` + tSps.map(renderSpChip).join('');

  const pfc = document.getElementById('pfchips');
  const pfs = nodes.filter(n=>n.typ==='problemfeld').sort((a,b)=>a.id.localeCompare(b.id));
  if(pfc){
    pfc.innerHTML = pfs.map(p=>{
      const cnt = (adj.get(p.id)||new Set()).size;
      const code = p.id.replace('PROB:','');
      return `<span class="chip" style="display:flex;align-items:center;gap:6px;width:100%;justify-content:flex-start;text-align:left;line-height:1.25;padding:4px 8px" data-pf="${esc(p.id)}" onclick="togglePf('${escJs(p.id)}')" title="${esc(p.titel||p.label)}"><span class="dot" style="background:#f43f5e;flex-shrink:0"></span><span><b>${esc(code)}</b> · ${esc(p.titel||p.label)} <span style="color:var(--fg2)">(${cnt})</span></span></span>`;
    }).join('');
  }
}
function setAllTypes(on, ev){
  if(ev){ ev.preventDefault(); ev.stopPropagation(); }
  const allT = [...new Set([...Object.keys(TYPEN), ...nodes.map(n=>n.typ)])];
  if(on){ hiddenTypes.clear(); }
  else { allT.forEach(t=>hiddenTypes.add(t)); }
  document.querySelectorAll('[data-t]').forEach(el=>el.classList.toggle('aus', hiddenTypes.has(el.dataset.t)));
  applyFilters();
}
function toggleTyp(t){
  if(hiddenTypes.has(t)) hiddenTypes.delete(t); else hiddenTypes.add(t);
  document.querySelectorAll(`[data-t="${t}"]`).forEach(el=>el.classList.toggle('aus', hiddenTypes.has(t)));
  applyFilters();
}
function toggleSp(sid){
  activeSp = (activeSp === sid) ? null : sid;
  if(activeSp){
    activePf = null;
    if(hiddenTypes.has('schwerpunkt')){
      hiddenTypes.delete('schwerpunkt');
      document.querySelectorAll('[data-t="schwerpunkt"]').forEach(el=>el.classList.remove('aus'));
    }
  }
  document.querySelectorAll('#spchips .chip').forEach(el=>el.classList.toggle('sp-akt', el.dataset.sp === activeSp));
  document.querySelectorAll('#pfchips .chip').forEach(el=>el.classList.remove('sp-akt'));
  applyFilters();
  if(activeSp){ const n = byId.get('SCH:'+activeSp); if(n){ showDetail(n); centerOn(n); } }
}
function togglePf(pid){
  activePf = (activePf === pid) ? null : pid;
  if(activePf){
    activeSp = null;
    if(hiddenTypes.has('problemfeld')){
      hiddenTypes.delete('problemfeld');
      document.querySelectorAll('[data-t="problemfeld"]').forEach(el=>el.classList.remove('aus'));
    }
  }
  document.querySelectorAll('#pfchips .chip').forEach(el=>el.classList.toggle('sp-akt', el.dataset.pf === activePf));
  document.querySelectorAll('#spchips .chip').forEach(el=>el.classList.remove('sp-akt'));
  applyFilters();
  if(activePf){ const n = byId.get(activePf); if(n){ showDetail(n); centerOn(n); } }
}
function resetAll(){
  const allT = [...new Set([...Object.keys(TYPEN), ...nodes.map(n=>n.typ)])];
  hiddenTypes.clear();
  allT.forEach(t=>{ if(t !== 'schwerpunkt' && t !== 'problemfeld') hiddenTypes.add(t); });
  hiddenNodes.clear(); saveHidden();
  activeSp = null; activePf = null; activeGrp = null; searchQ = ''; sel = null;
  document.getElementById('suche').value = '';
  document.querySelectorAll('.sp-akt').forEach(el=>el.classList.remove('sp-akt'));
  document.querySelectorAll('[data-t]').forEach(el=>el.classList.toggle('aus', hiddenTypes.has(el.dataset.t)));
  resetZeit(true);
  resetDeg(true);
  closeDetail(); renderGroups(); applyFilters(); fitView();
}
function toggleNodeVis(id, ev){
  if(ev) ev.stopPropagation();
  if(hiddenNodes.has(id)) hiddenNodes.delete(id); else hiddenNodes.add(id);
  saveHidden(); applyFilters();
}
function showAllHidden(){ hiddenNodes.clear(); saveHidden(); applyFilters(); }
function createGroup(){
  const inp = document.getElementById('g-name'), col = document.getElementById('g-col').value;
  const name = inp.value.trim(); if(!name) return;
  groups.push({id:'G_'+Date.now(), name, color:col, ids:[], hidden:false});
  inp.value = ''; saveGroups(); renderGroups();
}
let editGrpId = null;
function renderGroups(){
  const box = document.getElementById('grpchips');
  if(!groups.length){ box.innerHTML = '<span class="sub">Noch keine Gruppen angelegt.</span>'; document.getElementById('grp-edit').style.display='none'; return; }
  box.innerHTML = groups.map(g=>{
    const akt = (activeGrp === g.id) ? ' sp-akt' : '';
    const aus = g.hidden ? ' aus' : '';
    return `<span class="chip${akt}${aus}" title="Klick = Fokus auf Gruppe" onclick="focusGroup('${g.id}')"><span class="dot" style="background:${g.color}"></span>${esc(g.name)} (${g.ids.length})<button class="eye-b" title="Sichtbare Knoten hinzufügen" onclick="addVisToGroup('${g.id}',event)">+</button><button class="eye-b" title="Gruppe bearbeiten (Name, Farbe, Mitglieder)" onclick="openGroupEdit('${g.id}',event)">✎</button><button class="eye-b" title="Gruppe ein/ausblenden" onclick="toggleGroupVis('${g.id}',event)">👁</button><button class="del-x" title="Gruppe entfernen" onclick="delGroup('${g.id}',event)">✕</button></span>`;
  }).join('');
  if(editGrpId) renderGroupEditor();
}
function openGroupEdit(gid, ev){
  if(ev) ev.stopPropagation();
  editGrpId = (editGrpId === gid) ? null : gid;
  renderGroupEditor();
}
function renderGroupEditor(){
  const ed = document.getElementById('grp-edit');
  const g = groups.find(x=>x.id===editGrpId);
  if(!g){ ed.style.display='none'; editGrpId=null; return; }
  ed.style.display='block';
  const memHtml = g.ids.map(id=>{
    const n = byId.get(id);
    const lbl = n ? n.label : id;
    return `<span class="chip" style="font-size:10.5px;padding:2px 6px">${esc(lbl)}<button class="del-x" title="Aus Gruppe entfernen" onclick="toggleNodeInGroup('${esc(id)}','${g.id}')">✕</button></span>`;
  }).join('') || '<span class="sub">Keine Mitglieder (über + oder Knoten-Detail hinzufügen)</span>';
  ed.innerHTML = `<div style="display:flex;gap:4px;margin-bottom:6px;align-items:center">` +
    `<input id="ge-name" type="text" value="${esc(g.name)}" style="flex:1;min-width:0;padding:4px 6px;font-size:11.5px">` +
    `<input id="ge-col" type="color" value="${g.color}" style="width:28px;height:24px;padding:1px">` +
    `<button class="btn-sub" onclick="saveGroupEdit('${g.id}')">OK</button>` +
    `<button class="del-x" onclick="openGroupEdit(null)">✕</button></div>` +
    `<div style="margin-bottom:4px;color:var(--fg2)">Mitglieder (${g.ids.length}):</div>` +
    `<div class="chips" style="max-height:95px;overflow-y:auto">${memHtml}</div>`;
}
function saveGroupEdit(gid){
  const g = groups.find(x=>x.id===gid); if(!g) return;
  const nm = document.getElementById('ge-name').value.trim();
  if(nm) g.name = nm;
  g.color = document.getElementById('ge-col').value;
  saveGroups(); renderGroups(); applyFilters();
}
function focusGroup(gid){ activeGrp = (activeGrp === gid) ? null : gid; renderGroups(); applyFilters(); }
function toggleGroupVis(gid, ev){
  if(ev) ev.stopPropagation();
  const g = groups.find(x=>x.id===gid); if(!g) return;
  g.hidden = !g.hidden; saveGroups(); renderGroups(); applyFilters();
}
function addVisToGroup(gid, ev){
  if(ev) ev.stopPropagation();
  const g = groups.find(x=>x.id===gid); if(!g) return;
  const s = new Set(g.ids);
  nodes.filter(n=>n.vis).forEach(n=>s.add(n.id));
  g.ids = Array.from(s); saveGroups(); renderGroups();
}
function toggleNodeInGroup(nid, gid){
  const g = groups.find(x=>x.id===gid); if(!g) return;
  const idx = g.ids.indexOf(nid);
  if(idx >= 0) g.ids.splice(idx, 1); else g.ids.push(nid);
  saveGroups(); renderGroups(); if(sel && sel.id===nid) showDetail(sel);
}
function delGroup(gid, ev){
  if(ev) ev.stopPropagation();
  groups = groups.filter(x=>x.id!==gid);
  if(activeGrp === gid) activeGrp = null;
  saveGroups(); renderGroups(); applyFilters();
}
function nodeGroupColor(nid){
  for(const g of groups){ if(g.ids.includes(nid)) return g.color; }
  return null;
}
const ZEIT_KEEP_TYPES = new Set(['schwerpunkt','problemfeld','partner']);
const docTsNodes = nodes.filter(n=>n.ts).sort((a,b)=>a.ts-b.ts);
const zeitMin = docTsNodes.length ? docTsNodes[0].ts : 0;
const zeitMax = docTsNodes.length ? docTsNodes[docTsNodes.length-1].ts : 0;
let zeitVon = zeitMin, zeitBis = zeitMax, zeitTimer = null;

function setRangeFill(elId, min, max, lo, hi){
  const el = document.getElementById(elId);
  if(!el || max <= min) return;
  const p1 = Math.max(0, Math.min(100, ((lo - min) / (max - min)) * 100));
  const p2 = Math.max(p1, Math.min(100, ((hi - min) / (max - min)) * 100));
  el.style.left = p1 + '%';
  el.style.width = (p2 - p1) + '%';
}
function fmtZeit(ts, kurz){
  if(!ts) return '—';
  const d = new Date(ts * 1000);
  const p = v => String(v).padStart(2,'0');
  if(kurz) return `${p(d.getDate())}.${p(d.getMonth()+1)}. ${p(d.getHours())}:${p(d.getMinutes())}`;
  return `${p(d.getDate())}.${p(d.getMonth()+1)}.${d.getFullYear()} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function ensureDocTypesVisibleForZeit(){
  if(hiddenTypes.has('artikel') && hiddenTypes.has('patent')){
    ['artikel','patent'].forEach(t=>{
      hiddenTypes.delete(t);
      document.querySelectorAll(`[data-t="${t}"]`).forEach(el=>el.classList.remove('aus'));
    });
  }
}
function updateZeitUI(){
  const box = document.getElementById('zeit-box');
  if(!docTsNodes.length || zeitMax <= zeitMin){ if(box) box.style.display='none'; return; }
  const cnt = docTsNodes.filter(n=>n.ts >= zeitVon && n.ts <= zeitBis).length;
  document.getElementById('zeit-cnt').textContent = `${cnt} / ${docTsNodes.length} Dok.`;
  const isAll = (zeitVon <= zeitMin && zeitBis >= zeitMax);
  document.getElementById('zeit-lbl').textContent = isAll ? `Alle (${fmtZeit(zeitMin,true)} – ${fmtZeit(zeitMax,true)})` : `${fmtZeit(zeitVon,true)} – ${fmtZeit(zeitBis,true)}`;
  const sv = document.getElementById('r-zeit-von'), sb = document.getElementById('r-zeit-bis');
  if(Number(sv.value) !== zeitVon) sv.value = zeitVon;
  if(Number(sb.value) !== zeitBis) sb.value = zeitBis;
  setRangeFill('zeit-fill', zeitMin, zeitMax, zeitVon, zeitBis);
}
function resetZeit(silent){
  if(zeitTimer){ clearInterval(zeitTimer); zeitTimer = null; document.getElementById('b-zeit-play').textContent = '▶'; }
  zeitVon = zeitMin; zeitBis = zeitMax;
  updateZeitUI();
  if(!silent) applyFilters();
}
function setLetzteSuche(){
  if(!docTsNodes.length || zeitMax <= zeitMin) return;
  if(zeitTimer){ clearInterval(zeitTimer); zeitTimer = null; document.getElementById('b-zeit-play').textContent = '▶'; }
  let startTs = zeitMin;
  for(const gap of [900, 300, 60]){
    let found = false;
    for(let i = docTsNodes.length - 1; i > 0; i--){
      if(docTsNodes[i].ts - docTsNodes[i-1].ts >= gap){ startTs = docTsNodes[i].ts; found = true; break; }
    }
    if(found) break;
  }
  ensureDocTypesVisibleForZeit();
  zeitVon = startTs; zeitBis = zeitMax;
  updateZeitUI(); applyFilters();
}
function toggleZeitPlay(){
  const btn = document.getElementById('b-zeit-play');
  if(zeitTimer){ clearInterval(zeitTimer); zeitTimer = null; btn.textContent = '▶'; return; }
  if(!docTsNodes.length || zeitMax <= zeitMin) return;
  ensureDocTypesVisibleForZeit();
  if(zeitBis >= zeitMax) zeitBis = zeitVon;
  const step = Math.max(60, Math.ceil((zeitMax - zeitVon) / 45));
  btn.textContent = '⏸';
  updateZeitUI(); applyFilters();
  zeitTimer = setInterval(()=>{
    zeitBis = Math.min(zeitMax, zeitBis + step);
    updateZeitUI(); applyFilters();
    if(zeitBis >= zeitMax){ clearInterval(zeitTimer); zeitTimer = null; btn.textContent = '▶'; }
  }, 240);
}
function initZeit(){
  const sv = document.getElementById('r-zeit-von'), sb = document.getElementById('r-zeit-bis');
  if(!docTsNodes.length || zeitMax <= zeitMin){ updateZeitUI(); return; }
  const step = Math.max(60, Math.floor((zeitMax - zeitMin) / 300));
  [sv, sb].forEach(el=>{ el.min = zeitMin; el.max = zeitMax; el.step = step; });
  sv.value = zeitMin; sb.value = zeitMax;
  sv.oninput = e=>{
    if(zeitTimer){ clearInterval(zeitTimer); zeitTimer = null; document.getElementById('b-zeit-play').textContent = '▶'; }
    zeitVon = Math.min(+e.target.value, zeitBis);
    ensureDocTypesVisibleForZeit();
    updateZeitUI(); applyFilters();
  };
  sb.oninput = e=>{
    if(zeitTimer){ clearInterval(zeitTimer); zeitTimer = null; document.getElementById('b-zeit-play').textContent = '▶'; }
    zeitBis = Math.max(+e.target.value, zeitVon);
    ensureDocTypesVisibleForZeit();
    updateZeitUI(); applyFilters();
  };
  document.getElementById('c-zeit-nb').onchange = ()=>applyFilters();
  updateZeitUI();
}
function zeitErlaubt(n, zeitAktiv, zeitMitNb, allowedDocIds){
  if(!zeitAktiv) return true;
  if(n.ts) return n.ts >= zeitVon && n.ts <= zeitBis;
  if(!zeitMitNb || ZEIT_KEEP_TYPES.has(n.typ)) return true;
  const nbs = adj.get(n.id);
  if(!nbs || !nbs.size) return true;
  let hasDocNb = false;
  for(const id of nbs){
    const nb = byId.get(id);
    if(nb && nb.ts){
      hasDocNb = true;
      if(allowedDocIds.has(id)) return true;
    }
  }
  return !hasDocNb;
}
let degMin = 0, degMax = null;
function updateDegUI(){
  const slMin = document.getElementById('r-deg-min');
  const slMax = document.getElementById('r-deg-max');
  const ni = document.getElementById('n-deg-min');
  const xi = document.getElementById('n-deg-max');
  const hiSl = (degMax === null) ? 50 : Math.min(50, degMax);
  if(slMin) slMin.value = Math.min(50, degMin);
  if(slMax) slMax.value = hiSl;
  setRangeFill('deg-fill', 0, 50, Math.min(50, degMin), hiSl);
  if(ni && Number(ni.value) !== degMin) ni.value = degMin;
  if(xi && ((degMax === null && xi.value !== '') || (degMax !== null && Number(xi.value) !== degMax))) xi.value = (degMax === null ? '' : degMax);
  const cntEl = document.getElementById('deg-cnt');
  if(cntEl){
    if(degMin === 0 && degMax === null){ cntEl.textContent = 'Alle'; }
    else {
      const m = nodes.filter(n=>{ const d = (adj.get(n.id)||new Set()).size; return d >= degMin && (degMax === null || d <= degMax); }).length;
      cntEl.textContent = `${degMin}–${degMax===null?'∞':degMax} (${m} Kn.)`;
    }
  }
}
function resetDeg(silent){
  degMin = 0; degMax = null;
  updateDegUI();
  if(!silent) applyFilters();
}
function initDeg(){
  const slMin = document.getElementById('r-deg-min');
  const slMax = document.getElementById('r-deg-max');
  const ni = document.getElementById('n-deg-min');
  const xi = document.getElementById('n-deg-max');
  slMin.oninput = e=>{
    let v = Math.max(0, parseInt(e.target.value,10)||0);
    if(degMax !== null && v > degMax) v = degMax;
    degMin = v; updateDegUI(); applyFilters();
  };
  slMax.oninput = e=>{
    let v = Math.max(0, parseInt(e.target.value,10)||0);
    if(v < degMin) v = degMin;
    degMax = (v >= 50) ? null : v;
    updateDegUI(); applyFilters();
  };
  ni.oninput = e=>{
    let v = Math.max(0, parseInt(e.target.value,10)||0);
    if(degMax !== null && v > degMax) v = degMax;
    degMin = v; updateDegUI(); applyFilters();
  };
  xi.oninput = e=>{
    const raw = e.target.value.trim();
    if(raw === ''){ degMax = null; }
    else { degMax = Math.max(degMin, parseInt(raw,10)||0); }
    updateDegUI(); applyFilters();
  };
  updateDegUI();
}
function degErlaubt(n){
  if(degMin === 0 && degMax === null) return true;
  const d = (adj.get(n.id) || new Set()).size;
  if(d < degMin) return false;
  if(degMax !== null && d > degMax) return false;
  return true;
}
function applyFilters(){
  const ql = searchQ.toLowerCase();
  const spReach = new Set();
  if(activeSp){
    const rootId = 'SCH:' + activeSp;
    spReach.add(rootId);
    (adj.get(rootId) || []).forEach(nb=>{ spReach.add(nb); (adj.get(nb)||[]).forEach(nb2=>spReach.add(nb2)); });
  } else if(activePf){
    spReach.add(activePf);
    (adj.get(activePf) || []).forEach(nb=>spReach.add(nb));
  }
  const grpHiddenIds = new Set();
  groups.forEach(g=>{ if(g.hidden) g.ids.forEach(id=>grpHiddenIds.add(id)); });
  const grpFocusSet = activeGrp ? new Set((groups.find(g=>g.id===activeGrp)||{ids:[]}).ids) : null;
  const zeitAktiv = docTsNodes.length > 0 && zeitMax > zeitMin && (zeitVon > zeitMin || zeitBis < zeitMax);
  const zeitMitNb = document.getElementById('c-zeit-nb').checked;
  const allowedDocIds = zeitAktiv ? new Set(docTsNodes.filter(n=>n.ts >= zeitVon && n.ts <= zeitBis).map(n=>n.id)) : null;

  nodes.forEach(n=>{
    let v = !hiddenTypes.has(n.typ) && !hiddenNodes.has(n.id) && !grpHiddenIds.has(n.id);
    if(v && !degErlaubt(n)) v = false;
    if(v && zeitAktiv && !zeitErlaubt(n, zeitAktiv, zeitMitNb, allowedDocIds)) v = false;
    if(v && (activeSp || activePf) && !spReach.has(n.id)) v = false;
    if(v && grpFocusSet && !grpFocusSet.has(n.id)) v = false;
    if(v && ql && !(n.label+' '+n.titel).toLowerCase().includes(ql)) v = false;
    n.vis = v;
  });
  const hb = document.getElementById('hid-bar');
  if(hiddenNodes.size){ hb.style.display='flex'; document.getElementById('hid-cnt').textContent = `Ausgeblendet: ${hiddenNodes.size}`; }
  else { hb.style.display='none'; }
  renderListe(zeitAktiv, zeitMitNb, allowedDocIds);
  alpha = Math.max(alpha, 0.35);
}
function renderListe(zeitAktiv, zeitMitNb, allowedDocIds){
  const ql = searchQ.toLowerCase();
  const listNodes = nodes.filter(n=>!hiddenTypes.has(n.typ) && degErlaubt(n) && (!zeitAktiv || zeitErlaubt(n, zeitAktiv, zeitMitNb, allowedDocIds)) && (!ql || (n.label+' '+n.titel).toLowerCase().includes(ql)));
  document.getElementById('liste').innerHTML = listNodes.slice(0,140).map(n=>{
    const col = (TYPEN[n.typ]||{farbe:'#8b949e'}).farbe;
    const isHid = hiddenNodes.has(n.id);
    const gc = nodeGroupColor(n.id);
    const gDot = gc ? `<span class="dot" style="background:${gc};width:6px;height:6px;margin-left:3px" title="In Gruppe"></span>` : '';
    return `<div class="item${isHid?' aus-n':''}" onclick="pickNode('${esc(n.id)}')"><span><span class="dot" style="background:${col}"></span>${esc(n.label)}${gDot}</span><span class="it-acts"><button class="eye-b" title="${isHid?'Wieder einblenden':'Ausblenden'}" onclick="toggleNodeVis('${esc(n.id)}',event)">${isHid?'👁‍🗨':'👁'}</button>${D.pi_enabled?`<button class="del-x" title="Aus DB löschen" onclick="delNode('${esc(n.id)}',event)">✕</button>`:''}</span></div>`;
  }).join('') || '<div class="sub" style="padding:8px">Keine Knoten gefunden.</div>';
}
function pickNode(id){
  const n = byId.get(id); if(!n) return;
  n.vis = true; showDetail(n); centerOn(n);
}
function showDetail(n){
  sel = n;
  const tinfo = TYPEN[n.typ] || {name:n.typ, farbe:'#8b949e'};
  const nbs = Array.from(adj.get(n.id) || []).map(id=>byId.get(id)).filter(Boolean);
  const m = n.meta || {};
  let html = `<h2><span class="dot" style="background:${tinfo.farbe};margin-right:6px"></span>${esc(n.titel || n.label)}</h2>`;
  html += `<div class="d-meta">${esc(tinfo.name)} · ID: <code>${esc(n.id)}</code>${n.jahr?' · '+n.jahr:''}${n.eingang?' · Eingang: '+esc(n.eingang):''}`;
  if(m.relevanz !== undefined) html += ` · <span class="bdg" style="border-color:${m.beifang?'#fb7185':'#5dd39e'};color:${m.beifang?'#fb7185':'#5dd39e'}">${m.beifang?'Beifang':'Relevanz'} ${m.relevanz}/10</span>`;
  if(m.voll_uebersetzt) html += ` · <span class="bdg" style="border-color:#5dd39e;color:#5dd39e">✓ Vollständig DE</span>`;
  html += `</div>`;
  if(m.url || m.pdf_url){
    html += `<p style="margin-bottom:6px;font-size:12px;display:flex;gap:10px;flex-wrap:wrap">`;
    if(m.url) html += `<a href="${esc(m.url)}" target="_blank" rel="noopener">↗ Originalquelle öffnen</a>`;
    if(m.pdf_url && m.pdf_url !== m.url) html += `<a href="${esc(m.pdf_url)}" target="_blank" rel="noopener">📄 PDF öffnen</a>`;
    html += `</p>`;
  }
  const extraLinks = (m.links || []).filter(u => u && u !== m.url && u !== m.pdf_url);
  if(extraLinks.length){
    html += `<details style="margin:4px 0 8px;font-size:11.5px"><summary style="cursor:pointer;color:#38bdf8">🔗 Links aus dem Artikel (${extraLinks.length})</summary><ul style="margin:4px 0 0 16px;padding:0;line-height:1.45">`;
    html += extraLinks.map(u=>{
      const shortU = u.replace(/^https?:\/\/(?:www\.)?/,'').slice(0,68);
      return `<li style="margin:2px 0;word-break:break-all"><a href="${esc(u)}" target="_blank" rel="noopener">${esc(shortU)}${u.length>78?'…':''}</a></li>`;
    }).join('');
    html += `</ul></details>`;
  }
  if(m.frage) html += `<p style="margin-bottom:6px"><b>Leitfrage:</b> ${esc(m.frage)}</p>`;
  if(m.rolle) html += `<p style="margin-bottom:6px"><b>Rolle:</b> ${esc(m.rolle)}</p>`;
  if(m.ort) html += `<p style="margin-bottom:6px"><b>Ort:</b> ${esc(m.ort)} ${m.kontakt?'· '+esc(m.kontakt):''}</p>`;
  if(m.abstract) html += `<p style="margin-bottom:8px;color:var(--fg2)">${esc(m.abstract).slice(0,480)}</p>`;
  if(m.kernproblem) html += `<p style="margin-bottom:4px;font-size:12px"><b>Problem:</b> ${esc(m.kernproblem)}</p>`;
  if(m.loesung) html += `<p style="margin-bottom:6px;font-size:12px"><b>Lösung:</b> ${esc(m.loesung)}</p>`;
  if(m.kennzahlen && m.kennzahlen.length) html += `<p style="margin-bottom:6px;font-size:12px"><b>Kennzahlen:</b> ${esc(m.kennzahlen.join(' · '))}</p>`;
  if(m.synonyme && m.synonyme.length) html += `<p style="margin-bottom:8px"><b>Synonyme:</b> ${esc(m.synonyme.join(', '))}</p>`;
  if(n.id === 'SCH:S30'){
    const L = (D.innovation && D.innovation.luecken) || {};
    const wrN = (L.top_weissraeume || []).length;
    const kpN = (L.komponenten || []).length;
    const rcN = (L.rechner_cluster || []).length;
    html += `<div class="ctx-box" style="border-color:#2dd4bf"><b>Querschnitt Weißraum &amp; Chancenfelder (S30)</b><br>` +
      `${wrN} Top-Weißräume · ${kpN} Komponenten-Chancen · ${rcN} Workstation-Cluster (C1–C5) · ${nbs.length} direkte Verknüpfungen im Graphen.<br>` +
      `<button class="cta-btn" style="border-color:#2dd4bf" onclick="setTab('innov')">→ Weißraum &amp; Innovation öffnen</button></div>`;
  } else if(n.id === 'SCH:S31'){
    const S = (D.innovation && D.innovation.schaden) || {};
    const z = S.zusammenfassung || {};
    const q = z.quadranten || {};
    const bz = (D.innovation && D.innovation.bom && D.innovation.bom.zusammenfassung) || {};
    html += `<div class="ctx-box" style="border-color:#fb923c"><b>Querschnitt Resilienz, Wartung &amp; Zertifizierung (S31)</b><br>` +
      `${z.anzahl_komponenten||14} Kernkomponenten · <b>${q.doppelte_falle||0} Doppelte Fallen</b> · ${z.hohes_zert_risiko||0} mit Z&ge;4 (${z.krit_zert_risiko||0}&times; Z=5) · ${(S.zertifizierungs_fallen||[]).length} Zert.-Fallen · Spares: <b>${bz.vorhalte_lagerwert_mio_eur||'—'} Mio. €</b> (&approx;${bz.gegenwert_ausfallmonate||'—'} Ausfallmonate).<br>` +
      `<button class="cta-btn" style="border-color:#fb923c" onclick="setTab('resilienz')">→ Resilienz &amp; Zertifizierung öffnen</button></div>`;
  } else if(n.id === 'SCH:S32'){
    const F = D.fusion_status || {};
    const fis = F.offene_punkte || [];
    html += `<div class="ctx-box" style="border-color:#00e5ff"><b>Eigene EMA-Rechnungen: rechnungen.db (S32)</b><br>` +
      `Ziel: <b>${esc(F.referenz_ziel||'200 kW / 350 Nm / 20.000 1/min')}</b><br>` +
      `Gesamtbestand: <b>${F.gesamt_laeufe||0} Läufe</b> (${F.importierte_knoten||0} Knoten im Graphen) · Stand: ${esc(F.stand||'—')}<br>` +
      `Offene Punkte: <b>${fis.length}</b><br>` +
      `<div style="display:flex;gap:6px;flex-wrap:wrap">` +
        `<button class="cta-btn" style="border-color:#2dd4bf" onclick="setTab('innov')">→ Weißraum &amp; Konzepte</button>` +
        `<button class="cta-btn" style="border-color:#fb923c" onclick="setTab('resilienz')">→ Resilienz &amp; E-Maschinen-BOM</button>` +
      `</div></div>`;
  } else if(n.typ === 'schwerpunkt'){
    const spCode = n.id.replace('SCH:','');
    const rk = (D.innovation && D.innovation.schaden && D.innovation.schaden.resilienz_ranking) || [];
    const matched = rk.filter(c => (c.sp || []).includes(spCode));
    if(matched.length){
      html += `<div class="ctx-box"><b>Resilienz- &amp; Zertifizierungsbezug (${esc(spCode)}):</b><br>` +
        matched.map(c=>`<div style="margin:3px 0">• <b>${esc(c.name)}</b> <span style="color:var(--fg2)">(R=${c.ausfall_risiko} · H=${Number(c.haerte_score).toFixed(2)} · Z=${c.zertifizierung_risiko})</span></div>`).join('') +
        `<button class="cta-btn" onclick="openResilienzFor('${escJs(spCode)}')">→ In Resilienz-Matrix filtern (${matched.length})</button></div>`;
    }
  }
  if(n.typ === 'problemfeld'){
    const fus_nb = nbs.filter(x=>x.typ==='konstruktion');
    const wer = nbs.filter(x=>['firma','universitaet','institut','partner','akteur'].includes(x.typ));
    const was = nbs.filter(x=>['komponente','material','verfahren','cad_simulation','datensatz_modell','norm','begriff'].includes(x.typ));
    const pats = nbs.filter(x=>x.typ==='patent');
    const arts = nbs.filter(x=>x.typ==='artikel');
    const sps_nb = nbs.filter(x=>x.typ==='schwerpunkt');
    const grpHtml = (title, arr, lim=18)=> arr.length ? `<div style="margin-top:8px"><b>${title} (${arr.length}):</b><br>` + arr.slice(0,lim).map(x=>`<span class="d-nb" onclick="pickNode('${esc(x.id)}')">${esc(x.titel||x.label)}</span>`).join('') + (arr.length>lim?` <span class="sub">+${arr.length-lim} weitere</span>`:'') + `</div>` : '';
    html += grpHtml('🔧 Konstruktion (EMA-Tool)', fus_nb, 20);
    html += grpHtml('🏢 Wer beschäftigt sich damit (Firmen / Unis / Institute)', wer, 20);
    html += grpHtml('⚙️ Was wird eingesetzt (Komponenten / Material / Verfahren)', was, 22);
    html += grpHtml('📄 Patente', pats, 15);
    html += grpHtml('📰 Artikel &amp; arXiv-Paper', arts, 15);
    html += grpHtml('🎯 Betroffene Schwerpunkte', sps_nb, 16);
  } else if(n.typ === 'konstruktion'){
    const fus_nb = nbs.filter(x=>x.typ==='konstruktion');
    const sps_nb = nbs.filter(x=>x.typ==='schwerpunkt');
    const pfs_nb = nbs.filter(x=>x.typ==='problemfeld');
    const pats = nbs.filter(x=>x.typ==='patent');
    const arts = nbs.filter(x=>x.typ==='artikel');
    const grpHtml = (title, arr, lim=18)=> arr.length ? `<div style="margin-top:8px"><b>${title} (${arr.length}):</b><br>` + arr.slice(0,lim).map(x=>`<span class="d-nb" onclick="pickNode('${esc(x.id)}')">${esc(x.titel||x.label)}</span>`).join('') + (arr.length>lim?` <span class="sub">+${arr.length-lim} weitere</span>`:'') + `</div>` : '';
    html += grpHtml('🔧 Verknüpfte Konstruktionsknoten (EMA)', fus_nb, 20);
    html += grpHtml('🎯 Zugeordnete Schwerpunkte', sps_nb, 12);
    html += grpHtml('⚠️ Adressierte Problemfelder', pfs_nb, 12);
    html += grpHtml('📄 Relevante Patente', pats, 12);
    html += grpHtml('📰 Relevante Artikel, arXiv &amp; OSS', arts, 12);
  } else if(nbs.length){
    html += `<div style="margin-top:8px"><b>Verknüpfte Knoten (${nbs.length}):</b><br>`;
    html += nbs.slice(0,25).map(x=>`<span class="d-nb" onclick="pickNode('${esc(x.id)}')">${esc(x.label)}</span>`).join('');
    html += '</div>';
  }
  if(groups.length){
    html += `<div style="margin-top:8px"><b>Gruppen zuordnen:</b><br>` + groups.map(g=>{
      const inG = g.ids.includes(n.id);
      return `<span class="d-nb" style="border-color:${g.color};color:${inG?'#fff':g.color};background:${inG?g.color+'44':'var(--bg3)'}" onclick="toggleNodeInGroup('${esc(n.id)}','${g.id}')">${inG?'✓ ':'+ '}${esc(g.name)}</span>`;
    }).join('') + '</div>';
  }
  html += `<div style="margin-top:10px;padding-top:8px;border-top:1px solid var(--linie);display:flex;gap:6px;flex-wrap:wrap">`;
  html += `<button class="btn-sub" onclick="toggleNodeVis('${esc(n.id)}')">👁 Aus-/Einblenden</button>`;
  if(D.pi_enabled){
    html += `<button class="btn-sub" style="border-color:#2dd4bf;color:#2dd4bf" onclick="artikelRechercheNode(this,'${esc(n.id)}','${esc((n.titel||n.label||'').replace(/'/g,''))}')">📚 Artikelrecherche (arXiv &amp; Web)</button>`;
  }
  if(D.pi_enabled && (n.typ==='patent' || n.typ==='artikel') && !m.voll_uebersetzt){
    html += `<button class="btn-sub" style="border-color:#38bdf8;color:#38bdf8" onclick="translateFullDoc(this,'${esc(n.id)}')">🌐 Komplett übersetzen &amp; speichern</button>`;
  }
  if(D.pi_enabled) html += `<button class="btn-sub" style="color:#fb7185" onclick="delNode('${esc(n.id)}')">✕ Aus DB löschen</button>`;
  html += `</div><div id="d-trans-out" style="margin-top:8px;font-size:12px;color:var(--fg2)"></div>`;
  document.getElementById('d-body').innerHTML = html;
  document.getElementById('detail').style.display = 'block';
}
function closeDetail(){ sel = null; document.getElementById('detail').style.display = 'none'; }
function centerOn(n){ ox = cv.width/2 - n.x*scale; oy = cv.height/2 - n.y*scale; }
function fitView(){
  const vis = nodes.filter(n=>n.vis);
  if(!vis.length){ ox = cv.width/2; oy = cv.height/2; scale = 1; return; }
  let x0=1e9,x1=-1e9,y0=1e9,y1=-1e9;
  vis.forEach(n=>{ x0=Math.min(x0,n.x); x1=Math.max(x1,n.x); y0=Math.min(y0,n.y); y1=Math.max(y1,n.y); });
  const w = Math.max(x1-x0, 120), h = Math.max(y1-y0, 120);
  scale = Math.min(2.2, Math.max(0.25, Math.min((cv.width-120)/w, (cv.height-120)/h)));
  ox = cv.width/2 - ((x0+x1)/2)*scale;
  oy = cv.height/2 - ((y0+y1)/2)*scale;
}

// Exakte Physik-Engine aus wissensgraph_kombiniert.html (VMAX=14, 0.6 Dämpfung, Ruhelänge, Zentralkraft)
function tick(){
  if(alpha < 0.003) return false;
  alpha *= 0.99;
  const vis = nodes.filter(n=>n.vis);
  const N = vis.length, VMAX = 14;
  for(let i=0;i<N;i++){
    const a = vis[i];
    for(let j=i+1;j<N;j++){
      const b = vis[j];
      let dx = a.x - b.x, dy = a.y - b.y;
      let d2 = dx*dx + dy*dy;
      const bothSp = (a.typ === 'schwerpunkt' && b.typ === 'schwerpunkt');
      if(!bothSp && d2 > 110000) continue;
      if(bothSp && d2 > 360000) continue;
      if(d2 < 4){ dx = Math.random()-.5; dy = Math.random()-.5; d2 = 4; }
      const d = Math.sqrt(d2);
      const repF = bothSp ? PHY.rep * 6 : PHY.rep;
      const f = Math.min(bothSp ? 12 : 4, repF / d2) * alpha;
      const fx = dx/d*f, fy = dy/d*f;
      if(a !== dragging){ a.vx += fx; a.vy += fy; }
      if(b !== dragging){ b.vx -= fx; b.vy -= fy; }
    }
  }
  for(const e of edges){
    if(!e.s.vis || !e.t.vis) continue;
    const dx = e.t.x - e.s.x, dy = e.t.y - e.s.y;
    const d = Math.sqrt(dx*dx + dy*dy) || 1;
    let ruhe = 85;
    if(e.typ === 'enthält' || e.typ === 'enthaelt') ruhe = 75;
    else if(e.typ === 'begriff') ruhe = 90;
    else if(e.typ === 'thematisiert') ruhe = 110;
    else if(e.typ === 'partner') ruhe = 120;
    else if(e.typ === 'nachbar') ruhe = 170;
    ruhe *= PHY.ruhe;
    const f = (d - ruhe) / d * PHY.spr * Math.max(alpha, 0.05);
    const fx = dx*f, fy = dy*f;
    if(e.s !== dragging){ e.s.vx += fx; e.s.vy += fy; }
    if(e.t !== dragging){ e.t.vx -= fx; e.t.vy -= fy; }
  }
  for(const n of nodes){
    if(!n.vis || n === dragging){ n.vx = 0; n.vy = 0; continue; }
    n.vx -= n.x * PHY.zent * Math.max(alpha, 0.1);
    n.vy -= n.y * PHY.zent * Math.max(alpha, 0.1);
    n.vx *= 0.6; n.vy *= 0.6;
    const v = Math.hypot(n.vx, n.vy);
    if(v > VMAX){ n.vx *= VMAX/v; n.vy *= VMAX/v; }
    n.x += n.vx; n.y += n.vy;
  }
  return true;
}

function draw(){
  ctx.clearRect(0,0,cv.width,cv.height);
  if(!nodes.length){
    ctx.fillStyle='#8b949e'; ctx.font='15px system-ui'; ctx.textAlign='center';
    ctx.fillText('Neutrale Plattform bereit – beschreibe ein Thema im Tab "PI" oder per agy-CLI.', cv.width/2, cv.height/2);
    return;
  }
  ctx.save(); ctx.translate(ox, oy); ctx.scale(scale, scale);
  const selNbs = sel ? adj.get(sel.id) : null;
  edges.forEach(e=>{
    if(!e.s.vis || !e.t.vis) return;
    const hi = sel && (e.s===sel || e.t===sel);
    const isSim = e.typ === 'aehnlich';
    ctx.setLineDash(isSim ? [4/scale, 3/scale] : []);
    ctx.strokeStyle = hi ? (isSim ? '#2dd4bf' : '#38bdf8') : (isSim ? 'rgba(45,212,191,0.62)' : 'rgba(139,148,158,0.28)');
    ctx.lineWidth = (hi ? 2.0 : (isSim ? 1.4 : 1.0))/scale;
    ctx.beginPath(); ctx.moveTo(e.s.x, e.s.y); ctx.lineTo(e.t.x, e.t.y); ctx.stroke();
  });
  ctx.setLineDash([]);
  nodes.forEach(n=>{
    if(!n.vis) return;
    const t = TYPEN[n.typ] || {farbe:'#8b949e', r:7};
    const isSel = (n === sel), isNb = selNbs && selNbs.has(n.id);
    ctx.globalAlpha = (sel && !isSel && !isNb) ? 0.28 : 1.0;
    ctx.fillStyle = t.farbe;
    ctx.beginPath(); ctx.arc(n.x, n.y, t.r, 0, Math.PI*2); ctx.fill();
    if(n.id === 'SCH:S30' || n.id === 'SCH:S31' || n.id === 'SCH:S32'){
      ctx.strokeStyle = (n.id === 'SCH:S30') ? '#2dd4bf' : (n.id === 'SCH:S31' ? '#fb923c' : '#00e5ff');
      ctx.lineWidth = 3.2/scale;
      ctx.beginPath(); ctx.arc(n.x, n.y, t.r + 5, 0, Math.PI*2); ctx.stroke();
    }
    const gc = nodeGroupColor(n.id);
    if(gc){ ctx.strokeStyle = gc; ctx.lineWidth = 2.6/scale; ctx.beginPath(); ctx.arc(n.x, n.y, t.r+3, 0, Math.PI*2); ctx.stroke(); }
    if(isSel || n === hover){
      ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 2.2/scale; ctx.beginPath(); ctx.arc(n.x, n.y, t.r, 0, Math.PI*2); ctx.stroke();
    }
    if(scale > 0.55 || n.typ==='schwerpunkt' || isSel || isNb || n===hover){
      ctx.fillStyle = '#e6edf3'; ctx.font = (n.typ==='schwerpunkt'?'bold ':'') + '11px system-ui';
      ctx.fillText(n.label.slice(0,32), n.x + t.r + 4, n.y + 4);
    }
  });
  ctx.globalAlpha = 1; ctx.restore();
}

// Maus-Interaktion (Pan, Zoom, Drag, Klick)
function toWorld(cx, cy){ return {x:(cx-ox)/scale, y:(cy-oy)/scale}; }
function hitNode(cx, cy){
  const w = toWorld(cx, cy);
  for(let i=nodes.length-1;i>=0;i--){
    const n = nodes[i]; if(!n.vis) continue;
    const r = ((TYPEN[n.typ]||{r:8}).r + 5) / Math.max(scale, 0.5);
    const dx = n.x - w.x, dy = n.y - w.y;
    if(dx*dx + dy*dy <= r*r) return n;
  }
  return null;
}
cv.onmousedown = e=>{
  const r = cv.getBoundingClientRect(), cx = e.clientX - r.left, cy = e.clientY - r.top;
  lx = cx; ly = cy; moved = false;
  const h = hitNode(cx, cy);
  if(h){ dragging = h; alpha = Math.max(alpha, 0.4); } else { panning = true; }
  cv.classList.add('drag');
};
window.onmousemove = e=>{
  const r = cv.getBoundingClientRect(), cx = e.clientX - r.left, cy = e.clientY - r.top;
  if(dragging){
    const w = toWorld(cx, cy); dragging.x = w.x; dragging.y = w.y; moved = true; alpha = Math.max(alpha, 0.25);
  } else if(panning){
    ox += (cx - lx); oy += (cy - ly); lx = cx; ly = cy; moved = true;
  } else if(e.target === cv){
    hover = hitNode(cx, cy); cv.style.cursor = hover ? 'pointer' : 'grab';
  }
};
window.onmouseup = ()=>{
  if(dragging && !moved) showDetail(dragging);
  else if(panning && !moved) closeDetail();
  dragging = null; panning = false; cv.classList.remove('drag');
};
cv.onwheel = e=>{
  e.preventDefault();
  const r = cv.getBoundingClientRect(), cx = e.clientX - r.left, cy = e.clientY - r.top;
  const f = e.deltaY < 0 ? 1.12 : 0.89;
  const ns = Math.min(4, Math.max(0.18, scale * f));
  ox = cx - (cx - ox) * (ns / scale); oy = cy - (cy - oy) * (ns / scale); scale = ns;
};
function resize(){
  const p = document.getElementById('v-graph');
  cv.width = p.clientWidth || 800; cv.height = p.clientHeight || 600;
}
function syncPhyUI(){
  document.getElementById('r-rep').value = PHY.rep; document.getElementById('o-rep').textContent = Math.round(PHY.rep);
  document.getElementById('r-spr').value = PHY.spr; document.getElementById('o-spr').textContent = PHY.spr.toFixed(3);
  document.getElementById('r-ruhe').value = PHY.ruhe; document.getElementById('o-ruhe').textContent = PHY.ruhe.toFixed(2);
  document.getElementById('r-zent').value = PHY.zent; document.getElementById('o-zent').textContent = PHY.zent.toFixed(4);
}
function resetPhy(){ PHY = {...PHY_STD}; syncPhyUI(); savePhy(); }
document.getElementById('suche').oninput = e=>{ searchQ = e.target.value; applyFilters(); };
document.getElementById('r-rep').oninput = e=>{ PHY.rep = +e.target.value; syncPhyUI(); savePhy(); };
document.getElementById('r-spr').oninput = e=>{ PHY.spr = +e.target.value; syncPhyUI(); savePhy(); };
document.getElementById('r-ruhe').oninput = e=>{ PHY.ruhe = +e.target.value; syncPhyUI(); savePhy(); };
document.getElementById('r-zent').oninput = e=>{ PHY.zent = +e.target.value; syncPhyUI(); savePhy(); };
window.onresize = resize;

syncPhyUI(); initZeit(); initDeg(); buildFilters(); renderGroups(); resize(); applyFilters(); fitView();
(function loop(){ for(let i=0;i<3;i++) if(!tick()) break; draw(); requestAnimationFrame(loop); })();

// Innovation & Weißraum View
(function renderInnov(){
  const L = (D.innovation && D.innovation.luecken) || {};
  const wr = L.top_weissraeume || [];
  const kp = L.komponenten || [];
  let lueckenHtml = '';
  if(wr.length){
    lueckenHtml += '<h2 id="sec-inn-matrix">Weißraum- &amp; Schnittstellen-Matrix (Recherche &times; EMA-Tool)</h2><div class="tbl-wrap"><table><thead><tr><th>ID</th><th>Schnittstelle</th><th>Weißraum</th><th>Befund im Graphen</th><th>Bezug EMA</th><th>Innovationshebel</th></tr></thead><tbody>' +
      wr.map(w=>`<tr><td><b>${esc(w.id)}</b></td><td><code>${esc(w.schnittstelle)}</code></td><td><b>${esc(w.titel)}</b></td><td>${esc(w.befund_graph)}</td><td><code>${esc(w.bezug_ema||w.bezug_fusion||'')}</code></td><td>${esc(w.innovationshebel)}</td></tr>`).join('') +
      '</tbody></table></div>';
  }
  if(kp.length){
    lueckenHtml += '<h2 id="sec-inn-komp">Komponenten-Weißraum &amp; Partner-Match</h2><div class="tbl-wrap"><table><thead><tr><th>Bauteil (EMA)</th><th>Komponente</th><th>Technischer Weißraum</th><th>Partner-Match</th><th>FTO-Hinweis</th></tr></thead><tbody>' +
      kp.map(k=>`<tr><td><code>${esc(k.bauteil_ema||k.bauteil_fusion||'')}</code></td><td><b>${esc(k.komponente)}</b></td><td>${esc(k.weissraum)}</td><td>${esc((k.partner_match||[]).join(', '))}</td><td>${esc(k.fto_hinweis)}</td></tr>`).join('') +
      '</tbody></table></div>';
  }
  const subnav =
    '<div class="subnav">' +
      '<span class="sn-title">Weißraum &amp; Innovation:</span>' +
      (D.innovation.rechner_cluster_md ? '<a href="#sec-inn-cluster">Workstation-Cluster</a>' : '') +
      '<a href="#sec-inn-konzepte">Innovationskonzepte</a>' +
      (wr.length ? '<a href="#sec-inn-matrix">Weißraum-Matrix ('+wr.length+')</a>' : '') +
      (kp.length ? '<a href="#sec-inn-komp">Komponenten ('+kp.length+')</a>' : '') +
      (D.innovation.prior_art_md ? '<a href="#sec-inn-prior">Prior-Art-Check</a>' : '') +
      (D.innovation.triz_fmea_md ? '<a href="#sec-inn-triz">TRIZ / FMEA / Ökonomie</a>' : '') +
      (D.innovation.problemfelder_md ? '<a href="#sec-inn-pf">Problemfelder</a>' : '') +
      '<a href="javascript:void(0)" onclick="jumpToSp(\'S30\')" style="border-color:#2dd4bf;color:#2dd4bf">◎ S30 im Graph</a>' +
      '<a href="javascript:void(0)" onclick="setTab(\'resilienz\')" style="border-color:#fb923c;color:#fb923c">→ Resilienz &amp; Zertifizierung</a>' +
    '</div>';
  document.getElementById('v-innov').innerHTML =
    subnav +
    '<div class="view-inner">' +
    '<div class="konz-note"><b>Methodik &amp; FTO-Hinweis:</b> Weißraum-Matrix, Schnittstellen und Cluster (C1–C5) sind deterministisch aus dem Wissensgraphen und <code>rechnungen.db</code> abgeleitet. Patent-/FTO-Hinweise stellen technische Vorprüfungen dar (<b>Indiz, keine Rechtsberatung</b>). Recherche &amp; Auswertung erfolgen lokal mit <code>muse-glimmer-1.5:ctx100k</code>.</div>' +
    (D.innovation.rechner_cluster_md ? '<h2 id="sec-inn-cluster">Workstation-Weißraum-Cluster (C1–C5)</h2><div class="card">'+md(D.innovation.rechner_cluster_md)+'</div>' : '') +
    '<h2 id="sec-inn-konzepte">Innovationskonzepte (E-Maschinen &amp; E-Achsen)</h2>' +
    (D.innovation.konzepte_md ? '<div class="card">'+md(D.innovation.konzepte_md)+'</div>' : '<div class="card">Noch keine Auswertung – wird nach dem Recherchelauf befüllt.</div>') +
    lueckenHtml +
    (D.innovation.prior_art_md ? '<h2 id="sec-inn-prior">Prior-Art- &amp; FTO-Vorprüfung</h2><div class="card">'+md(D.innovation.prior_art_md)+'</div>' : '') +
    (D.innovation.triz_fmea_md ? '<h2 id="sec-inn-triz">TRIZ, FMEA &amp; Ökonomie</h2><div class="card">'+md(D.innovation.triz_fmea_md)+'</div>' : '') +
    (D.innovation.problemfelder_md ? '<h2 id="sec-inn-pf">Extrahierte Problemfelder &amp; Engpässe</h2><div class="card">'+md(D.innovation.problemfelder_md)+'</div>' : '') +
    '</div>';
})();

// ---------- Resilienz-, Reparatur-, Beschaffungs- & Zertifizierungs-Tab ----------
let _resSort = {col:'resilienz_prio', dir:-1};
let _resFilter = {q:'', quad:'alle', zone:'alle', zert:'alle', sp:'alle'};
let _bomFilter = {q:'', status:'alle', zert:'alle'};

function openResilienzFor(spCode){
  setTab('resilienz');
  _resFilter = {q:'', quad:'alle', zone:'alle', zert:'alle', sp: spCode || 'alle'};
  const inp = document.getElementById('r-search');
  if(inp) inp.value = '';
  renderResilienz();
  const sec = document.getElementById('sec-res-matrix');
  if(sec) sec.scrollIntoView({behavior:'smooth', block:'start'});
}
function sortResilienz(col){
  if(_resSort.col === col) _resSort.dir *= -1;
  else { _resSort.col = col; _resSort.dir = (col==='name'||col==='quadrant_label') ? 1 : -1; }
  applyResilienzFilter();
}
function filterResilienz(kind, val){
  if(kind === 'reset'){
    _resFilter = {q:'', quad:'alle', zone:'alle', zert:'alle', sp:'alle'};
    const inp = document.getElementById('r-search'); if(inp) inp.value = '';
  } else {
    _resFilter[kind] = (_resFilter[kind] === val && val !== 'alle') ? 'alle' : val;
  }
  renderResilienz();
}
function filterBom(kind, val){
  if(kind === 'reset'){
    _bomFilter = {q:'', status:'alle', zert:'alle'};
    const inp = document.getElementById('b-search'); if(inp) inp.value = '';
  } else {
    _bomFilter[kind] = (_bomFilter[kind] === val && val !== 'alle') ? 'alle' : val;
  }
  renderBomRows();
}
function _bdgClsQuad(qid){
  if(qid === 'doppelte_falle') return 'bdg-bad';
  if(qid === 'reparatur_zert_falle') return 'bdg-warn';
  if(qid === 'verschleiss_treiber') return 'bdg-mid';
  return 'bdg-ok';
}
function _bdgClsZ(z){
  if(z >= 5) return 'bdg-bad';
  if(z === 4) return 'bdg-warn';
  if(z === 3) return 'bdg-mid';
  return 'bdg-ok';
}
function applyResilienzFilter(){
  const S = (D.innovation && D.innovation.schaden) || {};
  const all = (S.resilienz_ranking || S.alle_komponenten || []).slice();
  const ql = (_resFilter.q || '').trim().toLowerCase();
  let rows = all.filter(c=>{
    if(_resFilter.quad !== 'alle' && c.quadrant_id !== _resFilter.quad) return false;
    if(_resFilter.zone !== 'alle' && !String(c.zone||'').includes(_resFilter.zone)) return false;
    if(_resFilter.zert === 'z5' && (c.zertifizierung_risiko||0) < 5) return false;
    if(_resFilter.zert === 'z4' && (c.zertifizierung_risiko||0) < 4) return false;
    if(_resFilter.sp !== 'alle' && !(c.sp||[]).includes(_resFilter.sp)) return false;
    if(ql){
      const hay = [c.name, c.domaene, c.zone, c.ausfallmodus, c.reparatur_text, c.beschaffung_text, c.zertifizierung_text, c.gegenmassnahme_zert, (c.zertifizierung_normen||[]).join(' '), (c.sp||[]).join(' ')].join(' ').toLowerCase();
      if(!hay.includes(ql)) return false;
    }
    return true;
  });
  rows.sort((a,b)=>{
    const va = a[_resSort.col], vb = b[_resSort.col];
    if(typeof va === 'string') return _resSort.dir * va.localeCompare(vb, 'de', {numeric:true});
    return _resSort.dir * ((va||0) - (vb||0));
  });
  const tbody = document.getElementById('r-tbody');
  const cntEl = document.getElementById('r-count');
  if(cntEl) cntEl.textContent = `${rows.length} / ${all.length} Komponenten`;
  if(!tbody) return;
  tbody.innerHTML = rows.map(c=>{
    const spLinks = (c.sp||[]).map(s=>`<span class="sp-jump" onclick="jumpToSp('${escJs(s)}')">${esc(s)}</span>`).join(' · ');
    const norms = (c.zertifizierung_normen||[]).map(nm=>`<span class="norm-tag">${esc(nm)}</span>`).join('');
    const rCls = c.ausfall_risiko >= 16 ? 'bdg-bad' : (c.ausfall_risiko >= 12 ? 'bdg-warn' : (c.ausfall_risiko >= 8 ? 'bdg-mid' : 'bdg-ok'));
    const hCls = c.haerte_score >= 4.2 ? 'bdg-bad' : (c.haerte_score >= 3.8 ? 'bdg-warn' : (c.haerte_score >= 2.8 ? 'bdg-mid' : 'bdg-ok'));
    return `<tr>` +
      `<td><b>${esc(c.name)}</b><div class="sub">${esc(c.zone)} · ${esc(c.domaene)}</div><div class="sub">SP: ${spLinks || '—'} · MTTR: <b>${esc(c.mttr)}</b> · Schaden: <b>${esc(c.folgeschaden_mio_eur)} Mio. €</b></div></td>` +
      `<td style="text-align:center" title="${esc(c.wahrscheinlichkeit_label||'')}"><b>${c.wahrscheinlichkeit}</b><div class="sub" style="font-size:10px">${esc((c.wahrscheinlichkeit_label||'').split(' ')[0])}</div></td>` +
      `<td style="text-align:center"><b>${c.schaden_stufe}</b></td>` +
      `<td style="text-align:center"><span class="bdg ${rCls}">${c.ausfall_risiko}</span></td>` +
      `<td style="text-align:center"><b>${c.reparatur_komplexitaet}</b></td>` +
      `<td style="text-align:center"><b>${c.beschaffung_risiko}</b></td>` +
      `<td style="text-align:center"><span class="bdg ${_bdgClsZ(c.zertifizierung_risiko)}">Z=${c.zertifizierung_risiko}</span></td>` +
      `<td style="text-align:center"><span class="bdg ${hCls}">${Number(c.haerte_score).toFixed(2)}</span></td>` +
      `<td style="text-align:center"><b>${Number(c.resilienz_prio).toFixed(1)}</b></td>` +
      `<td><span class="bdg ${_bdgClsQuad(c.quadrant_id)}">${esc(c.quadrant_label)}</span><div class="sub" style="margin-top:3px">${esc(c.phase_empfehlung||'')}</div></td>` +
      `<td style="min-width:290px;font-size:12px;line-height:1.45">` +
        `<div><b>Ausfall:</b> ${esc(c.ausfallmodus)}</div>` +
        `<div><b>Reparatur:</b> ${esc(c.reparatur_text)}</div>` +
        `<div><b>Beschaffung:</b> ${esc(c.beschaffung_text)}</div>` +
        `<div><b>Zertifizierung:</b> ${esc(c.zertifizierung_text)}</div>` +
        `<div style="margin:3px 0">${norms}</div>` +
        `<div style="color:#5dd39e"><b>Gegenmaßnahme:</b> ${esc(c.gegenmassnahme_zert)}</div>` +
      `</td>` +
    `</tr>`;
  }).join('') || '<tr><td colspan="11" class="sub" style="padding:14px">Keine Komponenten für diesen Filter gefunden.</td></tr>';
}
function renderBomRows(){
  const B = (D.innovation && D.innovation.bom) || {};
  const all = (B.positionen || []).slice();
  const ql = (_bomFilter.q || '').trim().toLowerCase();
  const rows = all.filter(p=>{
    if(_bomFilter.status !== 'alle' && p.status !== _bomFilter.status) return false;
    if(_bomFilter.zert === 'z5' && (p.z_stufe||0) < 5) return false;
    if(ql){
      const hay = [p.pos, p.ebene, p.baustein, p.teil, p.schnittstelle, p.zweitquelle, p.zert_bezug, p.wartung_hinweis, (p.sp||[]).join(' ')].join(' ').toLowerCase();
      if(!hay.includes(ql)) return false;
    }
    return true;
  });
  document.querySelectorAll('[data-bom-f]').forEach(el=>{
    const [k,v] = el.dataset.bomF.split(':');
    el.classList.toggle('akt', _bomFilter[k] === v);
  });
  const cnt = document.getElementById('b-count');
  if(cnt) cnt.textContent = `${rows.length} / ${all.length} Positionen`;
  const tbody = document.getElementById('b-tbody');
  if(!tbody) return;
  tbody.innerHTML = rows.map(p=>{
    const stCls = p.status === 'DETAIL' ? 'bdg-info' : 'bdg-mid';
    const spLinks = (p.sp||[]).map(s=>`<span class="sp-jump" onclick="jumpToSp('${escJs(s)}')">${esc(s)}</span>`).join(' · ');
    return `<tr>` +
      `<td><b>${esc(p.pos)}</b><div class="sub">${esc(p.ebene)}</div></td>` +
      `<td><b>${esc(p.teil)}</b><div class="sub">${esc(p.baustein)} · SP: ${spLinks || '—'}</div></td>` +
      `<td><span class="bdg ${stCls}">${esc(p.status)}</span></td>` +
      `<td><code>${esc(p.schnittstelle)}</code></td>` +
      `<td>${esc(p.menge_anlage)}</td>` +
      `<td><b>${esc(p.lager_empfehlung)}</b></td>` +
      `<td>${esc(p.zweitquelle)}</td>` +
      `<td style="text-align:right;white-space:nowrap">${esc(p.lieferzeit_wo)} Wo.</td>` +
      `<td><span class="bdg ${_bdgClsZ(p.z_stufe)}">Z=${p.z_stufe}</span> <span class="sub">${esc(p.zert_bezug)}</span></td>` +
      `<td style="text-align:right;white-space:nowrap"><b>${Number(p.lagerwert_mio_eur||0).toFixed(1)} Mio. €</b></td>` +
      `<td style="font-size:12px">${esc(p.wartung_hinweis)}</td>` +
    `</tr>`;
  }).join('') || '<tr><td colspan="11" class="sub" style="padding:12px">Keine BOM-Positionen für diesen Filter.</td></tr>';
}
function renderResilienz(){
  const S = (D.innovation && D.innovation.schaden) || {};
  const B = (D.innovation && D.innovation.bom) || {};
  const z = S.zusammenfassung || {};
  const q = z.quadranten || {};
  const bz = B.zusammenfassung || {};
  const fallen = S.zertifizierungs_fallen || [];
  const regeln = S.design_regeln || [];
  const pois = S.top_pois || [];
  const ifs = B.schnittstellen || [];
  const grpEntries = Object.entries(bz.gruppen || {});

  const thR = (col, lbl) => `<th class="sortable" onclick="sortResilienz('${col}')">${lbl}${_resSort.col===col?(_resSort.dir>0?' ▲':' ▼'):''}</th>`;
  const pill = (kind, val, lbl) => `<button type="button" class="k-btn${_resFilter[kind]===val?' akt':''}" onclick="filterResilienz('${kind}','${escJs(val)}')">${lbl}</button>`;

  const subnav =
    '<div class="subnav">' +
      '<span class="sn-title">Resilienz &amp; Zertifizierung:</span>' +
      '<a href="#sec-res-matrix">1. Praxis-Resilienz ('+(z.anzahl_komponenten||0)+' Komp.)</a>' +
      '<a href="#sec-res-zert">2. Zertifizierungs-Fallen ('+fallen.length+')</a>' +
      '<a href="#sec-res-regeln">3. Design-Regeln ('+regeln.length+')</a>' +
      '<a href="#sec-res-pois">4. Zwei-Zonen-POIs ('+pois.length+')</a>' +
      '<a href="#sec-res-bom">5. E-Maschinen-BOM ('+(bz.anzahl_positionen||0)+' Pos.)</a>' +
      '<a href="javascript:void(0)" onclick="jumpToSp(\'S31\')" style="border-color:#fb923c;color:#fb923c">◎ S31 im Graph</a>' +
    '</div>';

  const hasFilter = _resFilter.q || _resFilter.quad!=='alle' || _resFilter.zone!=='alle' || _resFilter.zert!=='alle' || _resFilter.sp!=='alle';

  document.getElementById('v-resilienz').innerHTML =
    subnav +
    '<div class="view-inner">' +
    '<div class="konz-note"><b>Bewertungslogik:</b> Gegenüberstellung von <b>Ausfallrisiko R = W &times; S</b> (1–25) und <b>Wiederherstellungs-Härte H = 0,35&middot;K<sub>Rep</sub> + 0,35&middot;K<sub>B</sub> + 0,30&middot;Z</b> (1,0–5,0) inkl. Risiko des Zertifizierungs-/Genehmigungsverlusts (Z=1–5).<br><b>Rechtlicher Hinweis:</b> Alle Angaben zu AtG, StrlSchG, ASME III/VIII, KTA, DGRL, RCC-MRx, IEC 61508 (SIL 3), ATEX und VDE/VdS sind technische Planungsindizien (<b>Indiz, keine Rechtsberatung</b>).</div>' +

    '<div class="kpi-grid">' +
      `<div class="kpi-card"><div class="kv">${z.anzahl_komponenten||0}</div><div class="kl">Kernkomponenten (E-Maschine &amp; E-Achse)</div></div>` +
      `<div class="kpi-card" style="border-left:3px solid #fb7185"><div class="kv" style="color:#fb7185">${q.doppelte_falle||0}</div><div class="kl">Doppelte Fallen (R&ge;12 &amp; H&ge;3,8)</div></div>` +
      `<div class="kpi-card" style="border-left:3px solid #fb923c"><div class="kv" style="color:#fb923c">${q.reparatur_zert_falle||0}</div><div class="kl">Rep.-/Zert.-Fallen (R&lt;12 &amp; H&ge;3,8)</div></div>` +
      `<div class="kpi-card" style="border-left:3px solid #f7b731"><div class="kv" style="color:#f7b731">${z.hohes_zert_risiko||0} <span style="font-size:13px">(${z.krit_zert_risiko||0}&times; Z=5)</span></div><div class="kl">Z&ge;4 (Abnahme-/Genehmigungsverlust)</div></div>` +
      `<div class="kpi-card" style="border-left:3px solid #38bdf8"><div class="kv" style="color:#38bdf8">${z.anzahl_pois||0} / ${fallen.length}</div><div class="kl">Kritische POIs / Zertifizierungs-Fallen</div></div>` +
      `<div class="kpi-card" style="border-left:3px solid #5dd39e"><div class="kv" style="color:#5dd39e">${bz.vorhalte_lagerwert_mio_eur||'—'} Mio. €</div><div class="kl">Vor-Ort-Spares (&approx;${bz.gegenwert_ausfallmonate||'—'} Ausfallmonate)</div></div>` +
    '</div>' +

    '<h2 id="sec-res-matrix">1. Praxis-Resilienz-Matrix: Ausfallrisiko (W&times;S) vs. Reparatur, Beschaffung &amp; Zertifizierung</h2>' +
    '<div class="tbl-tools">' +
      `<input id="r-search" class="tbl-search" type="search" value="${esc(_resFilter.q)}" placeholder="Komponente, Norm (AtG, KTA, ASME, SIL 3…), Zone oder SP suchen…">` +
      (hasFilter ? `<button type="button" class="btn-sub" onclick="filterResilienz('reset','alle')">✕ Filter zurücksetzen</button>` : '') +
      '<span id="r-count" class="tbl-count"></span>' +
    '</div>' +
    '<div class="k-filt">' +
      pill('quad','alle','Alle Quadranten') +
      pill('quad','doppelte_falle','Doppelte Falle') +
      pill('quad','reparatur_zert_falle','Rep.-/Zert.-Falle') +
      pill('quad','verschleiss_treiber','Verschleiß-Treiber') +
      pill('quad','standard_planbar','Standard') +
      '<span style="color:var(--linie)">|</span>' +
      pill('zert','z5','Z=5 (AtG/Genehmigung)') +
      pill('zert','z4','Z&ge;4 (Abnahmeverlust)') +
      '<span style="color:var(--linie)">|</span>' +
      pill('zone','Zone A','Zone A (Kryostat)') +
      pill('zone','Zone B','Zone B (Vakuum/Schild)') +
      pill('zone','Zone C','Zone C (Peripherie)') +
      pill('zone','Zone D','Zone D (Maschinenhaus)') +
      (_resFilter.sp !== 'alle' ? `<button type="button" class="k-btn akt" onclick="filterResilienz('sp','alle')">SP: ${esc(_resFilter.sp)} ✕</button>` : '') +
    '</div>' +
    '<div class="tbl-wrap"><table><thead><tr>' +
      thR('name','Komponente &amp; Zone') + thR('wahrscheinlichkeit','W') + thR('schaden_stufe','S') + thR('ausfall_risiko','R=W&times;S') +
      thR('reparatur_komplexitaet','K<sub>Rep</sub>') + thR('beschaffung_risiko','K<sub>B</sub>') + thR('zertifizierung_risiko','Z') +
      thR('haerte_score','Härte H') + thR('resilienz_prio','Prio') + thR('quadrant_label','Quadrant &amp; Phase') +
      '<th>Ausfall · Reparatur · Beschaffung · Zertifizierung &amp; Gegenmaßnahme</th>' +
    '</tr></thead><tbody id="r-tbody"></tbody></table></div>' +

    '<h2 id="sec-res-zert">2. Zertifizierungs- &amp; Genehmigungs-Fallen (Wann erlischt die Betriebserlaubnis / Abnahme?)</h2>' +
    '<div class="tbl-wrap"><table><thead><tr><th>Regelwerk / Behörde</th><th>Betroffene Komponenten</th><th>Typischer Auslöser bei Reparatur / Tausch</th><th>Folge (Indiz, keine Rechtsberatung)</th></tr></thead><tbody>' +
      fallen.map(f=>`<tr><td><b>${esc(f.regelwerk)}</b></td><td>${esc(f.komponenten)}</td><td>${esc(f.ausloeser)}</td><td style="color:#fbbf24">${esc(f.folge)}</td></tr>`).join('') +
    '</tbody></table></div>' +

    '<h2 id="sec-res-regeln">3. Architektur- &amp; Design-Regeln für Zertifizierungserhalt &amp; Cold-Coil-Resilienz</h2>' +
    '<div class="regel-grid">' +
      regeln.map(r=>`<div class="regel-card"><b>${esc(r.titel)}</b>${esc(r.beschreibung)}</div>`).join('') +
    '</div>' +

    '<h2 id="sec-res-pois">4. Zwei-Zonen-POIs (Kritische Systemgrenzen)</h2>' +
    '<div class="tbl-wrap"><table><thead><tr><th>Rang</th><th>Point of Interest</th><th>Systemisches Risiko</th><th>Design-Regel</th></tr></thead><tbody>' +
      pois.map(p=>`<tr><td style="text-align:center"><b>#${esc(p.rang)}</b></td><td><b>${esc(p.poi)}</b></td><td>${esc(p.risiko)}</td><td style="color:#5dd39e">${esc(p.design_regel)}</td></tr>`).join('') +
    '</tbody></table></div>' +
    (D.innovation.schaden_md ? `<details class="card"><summary style="cursor:pointer;font-weight:700;color:#38bdf8">📋 Vollständige Schaden-bei-Ausfall- &amp; Zwei-Zonen-Dokumentation aufklappen</summary><div style="margin-top:10px">${md(D.innovation.schaden_md)}</div></details>` : '') +

    '<h2 id="sec-res-bom">5. E-Maschinen-Einzelteil- &amp; Komponenten-BOM (E1–E4 + Schnittstellen IF-*)</h2>' +
    '<div class="kpi-grid">' +
      grpEntries.map(([gname, gv])=>`<div class="kpi-card"><div class="kv" style="font-size:17px">${Number(gv.spares_mio_eur||0).toFixed(1)} Mio. €</div><div class="kl"><b>${esc(gname)}</b> (${gv.anzahl} Pos.)</div></div>`).join('') +
    '</div>' +
    '<div class="tbl-tools">' +
      `<input id="b-search" class="tbl-search" type="search" value="${esc(_bomFilter.q)}" placeholder="BOM-Teil, Schnittstelle (IF-*), Norm, Zweitquelle oder SP suchen…">` +
      '<button type="button" class="k-btn" data-bom-f="status:alle" onclick="filterBom(\'status\',\'alle\')">Alle Status</button>' +
      '<button type="button" class="k-btn" data-bom-f="status:DETAIL" onclick="filterBom(\'status\',\'DETAIL\')">DETAIL (Eigenkonstruktion)</button>' +
      '<button type="button" class="k-btn" data-bom-f="status:KAUFTEIL_ENVELOPE" onclick="filterBom(\'status\',\'KAUFTEIL_ENVELOPE\')">KAUFTEIL_ENVELOPE</button>' +
      '<button type="button" class="k-btn" data-bom-f="zert:z5" onclick="filterBom(\'zert\',\'z5\')">Nur Z=5</button>' +
      '<span id="b-count" class="tbl-count"></span>' +
    '</div>' +
    '<div class="tbl-wrap"><table><thead><tr><th>Pos / Ebene</th><th>Einzelteil &amp; Baustein</th><th>Status</th><th>Schnittstelle</th><th>Anlage</th><th>Vor-Ort-Spares</th><th>Zweitquelle</th><th>Lieferzeit</th><th>Zertifizierung</th><th>Spares-Wert</th><th>Wartungshinweis</th></tr></thead><tbody id="b-tbody"></tbody></table></div>' +

    '<h3>Definierte System- &amp; Wartungsschnittstellen (IF-*)</h3>' +
    '<div class="tbl-wrap"><table><thead><tr><th>ID</th><th>Typ</th><th>Von</th><th>Zu</th><th>Technische Spezifikation</th></tr></thead><tbody>' +
      ifs.map(x=>`<tr><td><code><b>${esc(x.id)}</b></code></td><td><span class="bdg bdg-info">${esc(x.typ)}</span></td><td>${esc(x.von)}</td><td>${esc(x.zu)}</td><td>${esc(x.spezifikation)}</td></tr>`).join('') +
    '</tbody></table></div>' +
    '</div>';

  const rInp = document.getElementById('r-search');
  if(rInp) rInp.oninput = e=>{ _resFilter.q = e.target.value; applyResilienzFilter(); };
  const bInp = document.getElementById('b-search');
  if(bInp) bInp.oninput = e=>{ _bomFilter.q = e.target.value; renderBomRows(); };
  applyResilienzFilter();
  renderBomRows();
}
renderResilienz();

// Analyse-Tab (Forschungsdichte, Resultate, Vollständigkeit & Lücken)
let _anaSort = {col:'docs', dir:-1};
function jumpToSp(sid){
  setTab('graph');
  activeSp = null;
  toggleSp(sid);
}
function jumpToPf(pid){
  setTab('graph');
  activePf = null;
  togglePf(pid);
}
function sortAnalyse(col){
  if(_anaSort.col === col) _anaSort.dir *= -1;
  else { _anaSort.col = col; _anaSort.dir = (col==='id'||col==='name') ? 1 : -1; }
  renderAnalyse();
}
function renderAnalyse(){
  const A = D.analyse || {};
  const sps = (A.sp_stats || []).slice();
  const pfs = (A.pf_stats || []).slice();
  const maxDocs = Math.max(1, ...sps.map(s=>s.docs));
  const maxPf = Math.max(1, ...pfs.map(p=>p.docs));

  // Status-Einordnung je Schwerpunkt
  function spBadge(s){
    if(s.docs <= 25) return '<span class="bdg" style="background:#3b1620;color:#fb7185;border-color:#7f1d1d">Dünn / Lücke</span>';
    if(s.aussagen >= 50) return '<span class="bdg">Tief verifiziert</span>';
    if(s.art >= s.pat * 1.6 && s.docs >= 30) return '<span class="bdg" style="background:#172b4d;color:#60a5fa;border-color:#1d4ed8">Forschungslastig</span>';
    if(s.pat >= s.art * 1.3 && s.docs >= 30) return '<span class="bdg" style="background:#3a2710;color:#fbbf24;border-color:#92400e">Patentlastig</span>';
    if(s.aussagen === 0) return '<span class="bdg" style="background:#2b2316;color:#f59e0b;border-color:#78350f">Aussagen fehlen</span>';
    return '<span class="bdg" style="background:#1c2a3a;color:#93c5fd;border-color:#334155">Gut abgedeckt</span>';
  }

  const byDocsDesc = sps.slice().sort((a,b)=>b.docs-a.docs);
  const byDocsAsc = sps.slice().sort((a,b)=>a.docs-b.docs);
  const forschUeberhang = sps.filter(s=>s.docs>=30 && s.art > s.pat*1.35).sort((a,b)=>(b.art/Math.max(1,b.pat))-(a.art/Math.max(1,a.pat)));
  const wenigLoes = sps.filter(s=>s.docs>=25 && (s.loesungen/Math.max(1,s.docs)) < 0.25).sort((a,b)=>(a.loesungen/Math.max(1,a.docs))-(b.loesungen/Math.max(1,b.docs)));
  const ohneAuss = sps.filter(s=>s.aussagen === 0);
  const tiefAuss = sps.filter(s=>s.aussagen >= 50).sort((a,b)=>b.aussagen-a.aussagen);

  // Sortierung für Haupttabelle
  sps.sort((a,b)=>{
    const va = a[_anaSort.col], vb = b[_anaSort.col];
    if(typeof va === 'string') return _anaSort.dir * va.localeCompare(vb, undefined, {numeric:true});
    return _anaSort.dir * ((va||0) - (vb||0));
  });

  const kpi = (val, lbl, col='#38bdf8') =>
    `<div class="card" style="margin:0;padding:12px 14px"><div style="font-size:22px;font-weight:700;color:${col}">${val}</div><div style="font-size:11.5px;color:var(--fg2);margin-top:2px">${lbl}</div></div>`;

  const barHtml = (art, pat, maxV) => {
    const wA = Math.round((art / maxV) * 100);
    const wP = Math.round((pat / maxV) * 100);
    return `<div style="display:flex;align-items:center;gap:2px;height:12px;width:130px;background:#0d1117;border-radius:4px;overflow:hidden;border:1px solid var(--linie)" title="Artikel: ${art} | Patente: ${pat}">` +
      `<div style="height:100%;width:${wA}%;background:#38bdf8"></div>` +
      `<div style="height:100%;width:${wP}%;background:#f59e0b"></div></div>`;
  };

  const thS = (col, lbl) => `<th style="cursor:pointer;user-select:none" onclick="sortAnalyse('${col}')">${lbl}${_anaSort.col===col?(_anaSort.dir>0?' ▲':' ▼'):''}</th>`;

  const qEntries = Object.entries(A.quellen || {}).sort((a,b)=>b[1]-a[1]);
  const qChips = qEntries.map(([k,v])=>`<span class="chip" style="cursor:default"><b>${esc(k)}</b>: ${v}</span>`).join(' ');

  const rcList = ((D.innovation && D.innovation.luecken && D.innovation.luecken.rechner_cluster) || []);
  const rcMd = (D.innovation && D.innovation.rechner_cluster_md) || '';
  let rcHtml = '';
  if(rcList.length || rcMd){
    rcHtml += `<h2>🖥️ Weißraum-Cluster: Auf deinem Rechner lösbare Fragestellungen <span style="font-size:12px;font-weight:400;color:var(--fg2)">(8 Kerne · 31 GiB RAM · RTX 3090 24 GiB VRAM · Web-geschärft)</span></h2>`;
    if(rcList.length){
      rcHtml += `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px;margin-bottom:12px">` +
        rcList.map(c=>`<div class="card" style="margin:0;border-left:3px solid #00e5ff">` +
          `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px">` +
            `<b style="color:#00e5ff;font-size:14px">${esc(c.cluster_id)} · ${esc(c.titel)}</b>` +
            `<span class="bdg">${esc((c.weissraeume||[]).join(', '))}</span>` +
          `</div>` +
          `<div style="font-size:11.5px;color:#5dd39e;margin-bottom:6px"><b>Lokale Solver:</b> <code>${esc(c.solver_lokal)}</code></div>` +
          `<ul style="margin:0 0 8px 16px;padding:0;font-size:12.5px;line-height:1.45">` +
            (c.leitfragen||[]).map(q=>`<li style="margin:3px 0">${esc(q)}</li>`).join('') +
          `</ul>` +
          `<div style="font-size:11.5px;color:#fbbf24;background:var(--bg3);padding:6px 8px;border-radius:6px"><b>🌐 Web-Schärfung:</b> ${esc(c.web_schaerfung)}</div>` +
        `</div>`).join('') +
      `</div>`;
    }
    if(rcMd){
      rcHtml += `<details class="card" style="margin-bottom:14px"><summary style="cursor:pointer;font-weight:700;color:#38bdf8">📋 Vollständigen Berechnungs-Fahrplan, Literatur-Grenzwerte &amp; Labor-Abgrenzung (C0) aufklappen</summary><div style="margin-top:10px">${md(rcMd)}</div></details>`;
    }
  }

  const anaNav =
    '<div class="subnav">' +
      '<span class="sn-title">Analyse:</span>' +
      '<a href="#sec-ana-kpi">Kennzahlen &amp; Highlights</a>' +
      (rcHtml ? '<a href="#sec-ana-cluster">Workstation-Cluster</a>' : '') +
      '<a href="#sec-ana-sp">Schwerpunkte ('+sps.length+')</a>' +
      '<a href="#sec-ana-pf">Problemfelder ('+pfs.length+')</a>' +
    '</div>';

  document.getElementById('v-analyse').innerHTML =
    anaNav +
    '<div class="view-inner">' +
    '<h2 id="sec-ana-kpi">Wissensgraph-Analyse: Forschungsdichte, Resultate &amp; Lücken</h2>' +
    `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:14px">` +
      kpi((A.docs_art||0) + (A.docs_pat||0), `Dokumente (${A.docs_art||0} Artikel · ${A.docs_pat||0} Patente)`, '#38bdf8') +
      kpi(A.aussagen_verif||0, `Verifizierte Aussagen (${tiefAuss.length}/${sps.length} SP tief)`, '#5dd39e') +
      kpi(A.orgs_total||0, 'Organisationen (Firmen, Institute, Unis)', '#c084fc') +
      kpi(`${A.sp_pairs_zero||0} / ${A.sp_pairs_total||0}`, 'SP-Schnittstellen mit 0 gemeinsamen Docs', '#fb7185') +
      kpi(rcList.length || ohneAuss.length, rcList.length ? 'Lokale Workstation-Cluster (C1–C5)' : 'Schwerpunkte mit 0 verifizierten Aussagen', rcList.length ? '#00e5ff' : '#f59e0b') +
    `</div>` +

    `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:12px;margin-bottom:14px">` +
      `<div class="card" style="margin:0"><h4 style="color:#38bdf8;margin-bottom:6px">🔥 Viel geforscht (Top-Schwerpunkte)</h4>` +
        byDocsDesc.slice(0,5).map(s=>`<div style="margin:4px 0;cursor:pointer" onclick="jumpToSp('${escJs(s.id)}')"><b>${esc(s.id)}</b> · ${esc(s.name)} <span style="color:var(--fg2)">(${s.docs} Docs: ${s.art} Art / ${s.pat} Pat)</span></div>`).join('') +
      `</div>` +
      `<div class="card" style="margin:0"><h4 style="color:#fb7185;margin-bottom:6px">🔍 Wenig geforscht (Engpässe &amp; Weißräume)</h4>` +
        byDocsAsc.slice(0,5).map(s=>`<div style="margin:4px 0;cursor:pointer" onclick="jumpToSp('${escJs(s.id)}')"><b>${esc(s.id)}</b> · ${esc(s.name)} <span style="color:var(--fg2)">(${s.docs} Docs: ${s.art} Art / ${s.pat} Pat, ${s.loesungen} Lös.)</span></div>`).join('') +
      `</div>` +
      `<div class="card" style="margin:0"><h4 style="color:#f59e0b;margin-bottom:6px">⚖️ Viel Theorie / wenige Resultate &amp; Lösungen</h4>` +
        `<div style="font-size:12px;color:var(--fg2);margin-bottom:4px">Forschungs-Überhang (Artikel &gt; Patente):</div>` +
        forschUeberhang.slice(0,3).map(s=>`<div style="margin:3px 0;cursor:pointer" onclick="jumpToSp('${escJs(s.id)}')"><b>${esc(s.id)}</b> · ${esc(s.name)} <span style="color:#60a5fa">(${s.art} Art vs. ${s.pat} Pat)</span></div>`).join('') +
        `<div style="font-size:12px;color:var(--fg2);margin:6px 0 4px">Viele Docs, wenig extrahierte Lösungen:</div>` +
        wenigLoes.slice(0,3).map(s=>`<div style="margin:3px 0;cursor:pointer" onclick="jumpToSp('${escJs(s.id)}')"><b>${esc(s.id)}</b> · ${esc(s.name)} <span style="color:#fbbf24">(${s.loesungen} Lös. bei ${s.docs} Docs)</span></div>`).join('') +
      `</div>` +
      `<div class="card" style="margin:0"><h4 style="color:#5dd39e;margin-bottom:6px">🧩 Wissens-Vollständigkeit &amp; Quellen</h4>` +
        `<div style="margin-bottom:6px"><b>Tief verifiziert (&ge;50 Aussagen):</b> ${tiefAuss.map(s=>`<b>${esc(s.id)}</b> (${s.aussagen})`).join(', ') || 'keine'}</div>` +
        `<div style="margin-bottom:6px"><b>Noch ohne Tiefen-Aussagen (0):</b> <span style="color:#f59e0b">${ohneAuss.map(s=>esc(s.id)).join(', ') || 'keine'}</span></div>` +
        `<div style="font-size:12px;color:var(--fg2);margin-bottom:4px">Quellen-Verteilung im Graphen:</div><div class="chips">${qChips}</div>` +
      `</div>` +
    `</div>` +
    (rcHtml ? `<div id="sec-ana-cluster">${rcHtml}</div>` : '') +

    `<h2 id="sec-ana-sp">Schwerpunkte im Detail <span style="font-size:12px;font-weight:400;color:var(--fg2)">(Klick auf Spalte = sortieren · Klick auf Zeile = im Graph fokussieren · <span style="color:#38bdf8">■ Artikel</span> / <span style="color:#f59e0b">■ Patente</span>)</span></h2>` +
    `<div class="tbl-wrap"><table><thead><tr>${thS('id','ID')}${thS('name','Schwerpunkt')}${thS('docs','Docs')}${thS('art','Artikel')}${thS('pat','Patente')}<th>Forschung vs. Patent</th>${thS('loesungen','Lösungen')}${thS('aussagen','Aussagen')}${thS('orgs','Orgs')}${thS('aktuell','≥2024')}<th>Status</th></tr></thead><tbody>` +
    sps.map(s=>`<tr style="cursor:pointer" onclick="jumpToSp('${escJs(s.id)}')"><td><b>${esc(s.id)}</b></td><td>${esc(s.name)}${s.id==='S30'?' <span class="bdg bdg-info">Querschnitt</span>':(s.id==='S31'?' <span class="bdg bdg-warn">Querschnitt</span>':(s.id==='S32'?' <span class="bdg bdg-info" style="border-color:#00e5ff;color:#00e5ff">Eigenprojekt</span>':''))}</td><td><b>${s.docs}</b></td><td style="color:#38bdf8">${s.art}</td><td style="color:#f59e0b">${s.pat}</td><td>${barHtml(s.art,s.pat,maxDocs)}</td><td>${s.loesungen}</td><td>${s.aussagen}</td><td>${s.orgs}</td><td>${s.aktuell}</td><td>${spBadge(s)}</td></tr>`).join('') +
    `</tbody></table></div>` +

    `<h2 id="sec-ana-pf">Problemfelder: Forschung vs. Patent-Resultate <span style="font-size:12px;font-weight:400;color:var(--fg2)">(Klick auf Zeile = im Graph fokussieren)</span></h2>` +
    `<div class="tbl-wrap"><table><thead><tr><th>ID</th><th>Problemfeld</th><th>Docs</th><th>Artikel</th><th>Patente</th><th>Forschung vs. Patent</th><th>Bewertung</th></tr></thead><tbody>` +
    pfs.map(p=>{
      let b = '<span class="bdg" style="background:#1c2a3a;color:#93c5fd;border-color:#334155">Ausgewogen</span>';
      if(p.docs <= 20) b = '<span class="bdg" style="background:#3b1620;color:#fb7185;border-color:#7f1d1d">Wenig beforscht</span>';
      else if(p.art >= p.pat * 1.8) b = '<span class="bdg" style="background:#172b4d;color:#60a5fa;border-color:#1d4ed8">Theorie-Überhang</span>';
      else if(p.pat >= p.art * 1.4) b = '<span class="bdg" style="background:#3a2710;color:#fbbf24;border-color:#92400e">Patent-stark</span>';
      return `<tr style="cursor:pointer" onclick="jumpToPf('${escJs(p.id)}')"><td><b>${esc(p.code)}</b></td><td>${esc(p.titel)}</td><td><b>${p.docs}</b></td><td style="color:#38bdf8">${p.art}</td><td style="color:#f59e0b">${p.pat}</td><td>${barHtml(p.art,p.pat,maxPf)}</td><td>${b}</td></tr>`;
    }).join('') +
    `</tbody></table></div>` +
    '</div>';
}
renderAnalyse();

// PI-Tab Logik
const API = (location.protocol==='http:'||location.protocol==='https:') ? '' : 'http://127.0.0.1:8767';
const hist = [];
async function delNode(id, ev){
  if(ev) ev.stopPropagation();
  if(!confirm('Diesen Punkt wirklich aus Datenbank & Graph entfernen?\n' + id)) return;
  try{
    const j = await (await fetch(API+'/api/delete_node', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id})})).json();
    if(j.ok) location.reload(); else alert('Fehler: ' + (j.error || 'unbekannt'));
  } catch(e){ alert('Server nicht erreichbar.'); }
}
async function checkHealth(){
  const st = document.getElementById('pi-stat');
  const selMod = document.getElementById('pi-mod');
  try{
    const j = await (await fetch(API+'/api/health')).json();
    const mods = j.models || [];
    const defM = j.default || 'muse-glimmer-1.5:ctx100k';
    if(selMod && mods.length){
      const cur = selMod.value;
      selMod.innerHTML = mods.map(m=>`<option value="${esc(m)}">${esc(m)}</option>`).join('');
      if(mods.includes(cur)) selMod.value = cur;
      else if(mods.includes(defM)) selMod.value = defM;
    }
    st.textContent = j.ollama ? `Ollama aktiv (${mods.length} Modelle · Standard: ${defM})` : 'Server aktiv (Ollama offline)';
    pollLog();
  } catch(e){ st.textContent = 'Offline – ./start_recherche.sh starten'; }
}
function toggleLimArt(){
  const a = document.getElementById('s-lim-art').value, v = document.getElementById('s-lim-val');
  v.value = (a === 'zeit') ? 60 : 5;
}
function getUiOpts(){
  const art = document.getElementById('s-lim-art').value;
  const val = parseInt(document.getElementById('s-lim-val').value || '0', 10);
  return {
    quellen: Array.from(document.querySelectorAll('.q-chk:checked')).map(c=>c.value),
    zwecke: Array.from(document.querySelectorAll('.z-chk:checked')).map(c=>c.value),
    sprachen: Array.from(document.querySelectorAll('.s-chk:checked')).map(c=>c.value),
    standort: document.getElementById('s-ort').value,
    foerderaufruf: document.getElementById('s-foerder').value,
    modell: document.getElementById('pi-mod').value,
    max_minuten: art === 'zeit' ? val : 0,
    max_pakete: art === 'anzahl' ? val : 0,
  };
}
async function runSetup(){
  const thema = document.getElementById('s-thema').value.trim();
  if(!thema) return alert('Bitte zuerst ein Thema beschreiben.');
  const btn = document.getElementById('btn-setup'), st = document.getElementById('setup-stat');
  btn.disabled = true; st.textContent = 'PI generiert Projekt, mehrsprachige Begriffe & Themen-TSVs…';
  try{
    const j = await (await fetch(API+'/api/setup', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({thema, ...getUiOpts()})
    })).json();
    if(j.error) st.textContent = 'Fehler: ' + j.error;
    else { st.textContent = `Fertig: ${j.name} (${j.schwerpunkte} SP, ${j.begriffe} Begriffe, ${j.pakete} Pakete). Lade neu…`; setTimeout(()=>location.reload(), 1200); }
  } catch(e){ st.textContent = 'Server nicht erreichbar (./start_recherche.sh starten).'; }
  finally{ btn.disabled = false; }
}
async function runLauf(){
  const st = document.getElementById('setup-stat'), o = getUiOpts();
  const j = await (await fetch(API+'/api/run', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(o)})).json();
  const lbl = o.max_pakete ? `${o.max_pakete} Pakete` : (o.max_minuten ? `${o.max_minuten} min` : 'unbegrenzt');
  st.textContent = (j.status || 'Gestartet') + ` (${lbl})`;
  pollLog();
}
async function stopLauf(){
  const st = document.getElementById('setup-stat');
  const j = await (await fetch(API+'/api/stop', {method:'POST'})).json();
  st.textContent = j.status || 'STOP gesetzt';
}
let _lastNachfrageKey = '';
function renderZiel(z){
  const box = document.getElementById('ziel-box');
  if(!z || !z.ziel){ box.style.display='none'; return; }
  box.style.display='block';
  const pct = Math.max(0, Math.min(100, z.prozent || 0));
  const typ = (z.typ || 'Artikel');
  const typLbl = typ.charAt(0).toUpperCase() + typ.slice(1);
  document.getElementById('ziel-title').textContent = `Ziel: ${z.ziel} ${typLbl} – ${z.thema || ''} (Runde ${z.runde||1}/${z.max_runden||3})`;
  document.getElementById('ziel-cnt').textContent = `${z.aktuell||0} / ${z.ziel} (${pct} %)`;
  const bar = document.getElementById('ziel-bar');
  bar.style.width = pct + '%';
  if(z.status === 'erreicht') bar.style.background = 'linear-gradient(90deg,#22c55e,#5dd39e)';
  else if(z.status === 'anpassung') bar.style.background = 'linear-gradient(90deg,#fb923c,#facc15)';
  else if(z.status === 'nachfrage') bar.style.background = 'linear-gradient(90deg,#facc15,#fb7185)';
  else bar.style.background = 'linear-gradient(90deg,#38bdf8,#2dd4bf)';
  document.getElementById('ziel-txt').textContent = z.meldung || '';
  const expBtn = document.getElementById('btn-expand');
  expBtn.style.display = (z.status === 'nachfrage') ? 'inline-block' : 'none';
  const relBtn = document.getElementById('btn-reload-ziel');
  if(relBtn) relBtn.style.display = (z.status === 'erreicht') ? 'inline-block' : 'none';
  if(z.status === 'nachfrage'){
    const key = `${z.runde}:${z.aktuell}:${z.ziel}`;
    if(key !== _lastNachfrageKey){
      _lastNachfrageKey = key;
      const log = document.getElementById('pi-log');
      log.innerHTML += `<div class="msg msg-a">${esc(z.meldung || '')}</div>`;
      log.scrollTop = log.scrollHeight;
    }
  }
}
async function expandSearch(){
  const btn = document.getElementById('btn-expand');
  btn.disabled = true; btn.textContent = 'Passe Suche breiter an…';
  try{
    const j = await (await fetch(API+'/api/expand_search', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(getUiOpts())})).json();
    if(j.ok){ pollLog(); }
  } catch(e){}
  finally{ btn.disabled = false; btn.textContent = 'Suche breiter anpassen'; }
}
async function artikelRechercheNode(btn, nid, label){
  btn.disabled = true; btn.textContent = '⏳ Suche arXiv & Artikel…';
  const out = document.getElementById('d-trans-out');
  if(out) out.innerHTML = `<span style="color:#38bdf8">⏳ Suche arXiv-Paper &amp; Fachartikel zu „${esc(label)}“…</span>`;
  try{
    const j = await (await fetch(API+'/api/artikel_recherche', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:nid, label})})).json();
    if(j.ok){
      btn.textContent = `✓ +${j.neu} Artikel eingebunden`;
      const items = (j.treffer||[]).map(t=>`<li style="margin:3px 0"><a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.titel)}</a> <span class="bdg">${esc(t.quelle)}</span></li>`).join('');
      if(out) out.innerHTML = `<b style="color:#5dd39e">${esc(j.meldung||'')}</b>${items?'<ul style="margin:6px 0 6px 16px">'+items+'</ul>':''}<button class="btn-sub" style="margin-top:4px;border-color:#5dd39e;color:#5dd39e" onclick="location.reload()">↻ Graph jetzt aktualisieren</button>`;
    } else {
      btn.disabled = false; btn.textContent = '📚 Artikelrecherche (arXiv & Web)';
      if(out) out.textContent = 'Fehler: ' + (j.error || 'unbekannt');
    }
  } catch(e){
    btn.disabled = false; btn.textContent = '📚 Artikelrecherche (arXiv & Web)';
    if(out) out.textContent = 'PI-Server nicht erreichbar.';
  }
}
async function translateFullDoc(btn, nid){
  btn.disabled = true; btn.textContent = 'Übersetze komplettes Dokument…';
  const out = document.getElementById('d-trans-out');
  try{
    const j = await (await fetch(API+'/api/translate_full', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:nid})})).json();
    if(j.ok){
      btn.textContent = '✓ Komplett auf Deutsch gespeichert';
      if(out) out.innerHTML = `<b style="color:#5dd39e">✓ Gespeichert (${j.abschnitte} Abschnitte, ${j.zeichen} Zeichen)</b><br><div style="max-height:180px;overflow-y:auto;margin-top:4px;white-space:pre-wrap">${esc(j.vorschau||'')}</div>`;
    } else { btn.textContent = 'Fehler'; if(out) out.textContent = j.error || 'Unbekannter Fehler'; }
  } catch(e){ btn.textContent = 'Offline'; }
}
async function loadVorschlaege(){
  try{
    const j = await (await fetch(API+'/api/vorschlaege')).json();
    const cnt = document.getElementById('vor-cnt'), ez = document.getElementById('vor-einzel'), box = document.getElementById('vor-list');
    if(!box) return;
    cnt.textContent = (j.offen||[]).length;
    ez.textContent = `${j.einzel_angereichert||0}/${j.einzel_gesamt||0}`;
    const selIds = new Set(Array.from(document.querySelectorAll('.vor-chk:checked')).map(c=>c.value));
    const openHtml = (j.offen||[]).map(v=>`<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;background:var(--bg3);padding:6px 8px;border-radius:6px;font-size:12px">
      <label style="display:flex;align-items:flex-start;gap:7px;cursor:pointer;flex:1">
        <input type="checkbox" class="vor-chk vor-open" value="${esc(v.id)}" ${selIds.has(v.id)?'checked':''} onchange="updateVorBatchBtn()" style="margin-top:3px">
        <div><b>${esc(v.query)}</b> <span class="bdg">${esc(v.typ||'')}</span><div class="sub">${esc(v.grund||'')} (Quelle: ${esc(v.quelle||'')})</div></div>
      </label>
      <div style="display:flex;gap:4px;flex-shrink:0">
        <button class="btn-sub" style="border-color:#5dd39e;color:#5dd39e" onclick="actVorschlag('${esc(v.id)}','approve',this)">✓ Freigeben</button>
        <button class="btn-sub" style="color:#fb7185" onclick="actVorschlag('${esc(v.id)}','ignore',this)">✕</button>
      </div>
    </div>`).join('');
    const doneHtml = (j.erledigt||[]).length ? `<div style="margin-top:6px;padding-top:6px;border-top:1px solid var(--linie);font-size:11.5px;color:var(--fg2)"><b>Abgeschlossene Tiefenrecherchen (Wiederholen sucht neue, ergänzende Aspekte):</b></div>` + (j.erledigt||[]).map(v=>`<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;background:#101926;border:1px solid var(--linie);padding:6px 8px;border-radius:6px;font-size:12px">
      <label style="display:flex;align-items:flex-start;gap:7px;cursor:pointer;flex:1">
        <input type="checkbox" class="vor-chk vor-done" value="${esc(v.id)}" ${selIds.has(v.id)?'checked':''} onchange="updateVorBatchBtn()" style="margin-top:3px">
        <div><b>${esc(v.query)}</b> <span class="bdg" style="border-color:#5dd39e;color:#5dd39e">✓ Abgeschlossen${v.wiederholungen?` (${v.wiederholungen}× wiederholt)`:''}</span><div class="sub">${esc(v.grund||'')}</div></div>
      </label>
      <div style="display:flex;gap:4px;flex-shrink:0">
        <button class="btn-sub" style="border-color:#38bdf8;color:#38bdf8" onclick="actVorschlag('${esc(v.id)}','approve',this,true)">↻ Wiederholen</button>
      </div>
    </div>`).join('') : '';
    if(!(j.offen||[]).length && !(j.erledigt||[]).length){ box.innerHTML = '<div class="sub">Noch keine offenen Vorschläge – entstehen automatisch bei der Einzeldokument-Extraktion.</div>'; updateVorBatchBtn(); return; }
    box.innerHTML = openHtml + doneHtml;
    updateVorBatchBtn();
  } catch(e){}
}
let _vorschlagBusy = false;
function updateVorBatchBtn(){
  const n = document.querySelectorAll('.vor-chk:checked').length;
  const b = document.getElementById('btn-vor-batch');
  if(b){ b.disabled = (n === 0); b.textContent = `▶ Ausgewählte ausführen (${n})`; }
}
function toggleAllVor(on){
  document.querySelectorAll(on ? '.vor-open' : '.vor-chk').forEach(c=>{ c.checked = on; });
  updateVorBatchBtn();
}
async function runSelectedVorschlaege(){
  const ids = Array.from(document.querySelectorAll('.vor-chk:checked')).map(c=>c.value);
  if(!ids.length) return;
  const b = document.getElementById('btn-vor-batch'), vs = document.getElementById('vor-stat'), log = document.getElementById('pi-log');
  if(b){ b.disabled = true; b.textContent = `Starte ${ids.length}…`; }
  if(vs){ vs.style.display='block'; vs.style.color='#38bdf8'; vs.textContent=`⏳ Reihe ${ids.length} ausgewählte Tiefenrecherchen sicher in die Warteschlange ein…`; }
  try{
    const j = await (await fetch(API+'/api/approve_vorschlaege_batch', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({ids, ...getUiOpts()})})).json();
    if(j.error){
      if(vs){ vs.style.display='block'; vs.style.color='#fb7185'; vs.textContent='❌ Fehler: '+j.error; }
    } else {
      if(vs){ vs.style.display='block'; vs.style.color='#5dd39e'; vs.textContent=j.meldung||'Gestartet'; }
      if(log){ log.innerHTML += `<div class="msg msg-a">${esc(j.meldung||'')}</div>`; log.scrollTop=log.scrollHeight; }
      document.querySelectorAll('.vor-chk').forEach(c=>{ c.checked = false; });
    }
    loadVorschlaege();
    if(j.started) pollLog();
  } catch(e){
    if(vs){ vs.style.display='block'; vs.style.color='#fb7185'; vs.textContent='❌ PI-Server nicht erreichbar.'; }
  } finally { updateVorBatchBtn(); }
}
async function clearQueue(){
  try{ await fetch(API+'/api/clear_queue', {method:'POST'}); pollLog(); } catch(e){}
}
async function actVorschlag(vid, action, btn, isRepeat=false){
  if(_vorschlagBusy && action === 'approve'){
    const vs = document.getElementById('vor-stat');
    if(vs){ vs.style.display='block'; vs.style.color='#facc15'; vs.textContent='⏳ Bitte kurz warten – vorherige Freigabe wird gerade verarbeitet…'; }
    return;
  }
  _vorschlagBusy = true;
  const vs = document.getElementById('vor-stat'), log = document.getElementById('pi-log');
  btn.disabled = true;
  if(action === 'approve'){
    btn.textContent = isRepeat ? 'Wiederhole…' : 'Starte…';
    if(vs){ vs.style.display='block'; vs.style.color='#38bdf8'; vs.textContent='⏳ Erzeuge Suchpakete für Tiefenrecherche und starte Lauf…'; }
  }
  try{
    const j = await (await fetch(API+'/api/approve_vorschlag', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:vid, action, repeat:!!isRepeat, ...getUiOpts()})})).json();
    if(j.error){
      if(vs){ vs.style.display='block'; vs.style.color='#fb7185'; vs.textContent='❌ Fehler: '+j.error; }
      if(log){ log.innerHTML += `<div class="msg msg-a"><b>Fehler bei Vorschlag-Freigabe:</b> ${esc(j.error)}</div>`; log.scrollTop=log.scrollHeight; }
      btn.disabled = false; btn.textContent = '✓ Freigeben';
      return;
    }
    if(action === 'approve'){
      const msg = j.meldung || `🚀 Tiefenrecherche gestartet: ${j.query || ''} (${j.pakete || 0} Pakete)`;
      if(vs){ vs.style.display='block'; vs.style.color=j.queued?'#facc15':'#5dd39e'; vs.textContent=msg; }
      if(log){ log.innerHTML += `<div class="msg msg-a">${esc(msg)}</div>`; log.scrollTop=log.scrollHeight; }
    } else if(vs){
      vs.style.display='block'; vs.style.color='var(--fg2)'; vs.textContent='Vorschlag ausgeblendet.';
    }
    loadVorschlaege();
    if(j.started) pollLog();
  } catch(e){
    if(vs){ vs.style.display='block'; vs.style.color='#fb7185'; vs.textContent='❌ PI-Server nicht erreichbar oder Zeitüberschreitung.'; }
    btn.disabled = false; btn.textContent = action === 'approve' ? '✓ Freigeben' : '✕';
  } finally { _vorschlagBusy = false; }
}
async function pollLog(){
  const box = document.getElementById('run-log'), st = document.getElementById('setup-stat');
  const btnRun = document.getElementById('btn-run'), qb = document.getElementById('queue-bar'), qt = document.getElementById('queue-txt');
  box.style.display='block';
  try{
    const j = await (await fetch(API+'/api/log')).json();
    st.textContent = (j.running ? '🟢 Läuft aktiv' : '⚪ Bereit') + ` · Fertig: ${j.done||0} Pakete · DB: ${j.knoten||0} Knoten, ${j.aussagen||0} Belege`;
    if(btnRun){
      btnRun.disabled = !!j.running;
      btnRun.textContent = j.running ? '🟢 Lauf aktiv…' : '2. PI-Recherchelauf starten';
    }
    if(qb && qt){
      if((j.queue_len||0) > 0){
        qb.style.display = 'flex';
        qt.textContent = `⏳ Warteschlange (${j.queue_len}): ` + (j.queue_items||[]).join(' · ');
      } else { qb.style.display = 'none'; }
    }
    box.textContent = (j.lines||[]).join('\n') || '(Noch kein Log – starte eine Recherche)';
    box.scrollTop = box.scrollHeight;
    renderZiel(j.ziel);
    loadVorschlaege();
    if(j.running || (j.queue_len||0) > 0 || (j.ziel && (j.ziel.status === 'laeuft' || j.ziel.status === 'anpassung'))) setTimeout(pollLog, 3000);
  } catch(e){}
}
async function saveChat(btn, titel, text){
  btn.disabled = true;
  try{
    const j = await (await fetch(API+'/api/save_note', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({titel, text})})).json();
    btn.textContent = j.ok ? 'In DB gespeichert ✓' : 'Fehler';
  } catch(e){ btn.textContent = 'Offline'; }
}
document.getElementById('pi-form').onsubmit = async ev=>{
  ev.preventDefault();
  const inp = document.getElementById('pi-in'), btn = document.getElementById('pi-send'), log = document.getElementById('pi-log');
  const frage = inp.value.trim(); if(!frage) return;
  inp.value = ''; btn.disabled = true;
  log.innerHTML += `<div class="msg msg-u">${esc(frage)}</div>`;
  const w = document.createElement('div'); w.className='msg msg-a'; w.innerHTML='<i>PI recherchiert…</i>'; log.appendChild(w); log.scrollTop=log.scrollHeight;
  try{
    const j = await (await fetch(API+'/api/chat', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({frage, ...getUiOpts(), web_suche:document.getElementById('pi-web').checked, history:hist})
    })).json();
    w.innerHTML = j.error ? '<b>Fehler:</b> '+esc(j.error) : md(j.antwort||'');
    if(j.started_run) pollLog();
    if(j.reload) setTimeout(()=>location.reload(), 1200);
    if(!j.error){
      hist.push({role:'user',content:frage},{role:'assistant',content:j.antwort||''});
      const sb = document.createElement('button');
      sb.className = 'btn'; sb.style.cssText = 'margin-top:8px;padding:4px 10px;font-size:11.5px;border-color:#5dd39e;background:#123426';
      sb.textContent = '+ In Datenbank ergänzen';
      sb.onclick = ()=>saveChat(sb, frage.slice(0,80), j.antwort||'');
      w.appendChild(document.createElement('br'));
      w.appendChild(sb);
    }
  } catch(e){ w.innerHTML = '<b>PI-Server offline.</b> Bitte <code>./start_recherche.sh</code> starten.'; }
  finally{ btn.disabled=false; log.scrollTop=log.scrollHeight; }
};
</script></body></html>
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ohne-pi", action="store_true")
    ap.add_argument("--out", default=OUT_DEFAULT)
    args = ap.parse_args()
    d = baue_daten(not args.ohne_pi)
    data_json = (
        json.dumps(d, ensure_ascii=False, separators=(",", ":"))
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    html = HTML.replace("__TITEL__", d["projekt"].get("name", "Recherche-Plattform")).replace("__DATA__", data_json)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"[graph_builder] OK: {args.out} ({len(html)//1024} kB, {len(d['nodes'])} Knoten, pi_enabled={d['pi_enabled']})")


if __name__ == "__main__":
    main()
