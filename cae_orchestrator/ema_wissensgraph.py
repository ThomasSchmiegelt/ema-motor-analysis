"""Projekt-Wissensgraph für E-Maschinen- & Leistungselektronik-Projekte.

Orientiert am V-Modell-Wissensgraph (Cluster-Graph · V-Modell-Fluss · Fokus/Ego ·
Explorer/Tabelle · Folgen/Herkunft/Pfad · Lücken & Diagnose) und direkt an jedes
``cae_orchestrator``-Projekt (``~/cae_projekte/<pid>/``) gekoppelt:

1. **Automatische Extraktion** aus ``project.json``, ``AUFTRAG.md``, ``meta.json``,
   ``results.json``, ``rechnungen/*.txt``, ``knoten/*.json``, ``recherche/*``,
   ``charts/*.png``, ``cad_images/*.png``, ``sketches/*``, ``motor.{FCStd,step}``,
   ``bericht*.pdf``, ``ema_grenzen``-Befunden und verknüpften Platinen-Projekten.
2. **Editierbares Projektwissen** in ``<projekt>/wissen.json`` (Anforderungen,
   Normen, Annahmen, Entscheidungen, Quellen, Befunde, Kanten) — live pflegbar
   im Browser-Viewer, über ``cae_cli.py wissen`` oder durch PI/Hermes.
3. **Standalone-Viewer & Offline-Export** (HTML5 Canvas ohne Fremdbibliotheken)
   unter ``GET /project/<pid>/wissensgraph`` sowie ``<projekt>/wissensgraph.html``.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
from collections import Counter, defaultdict
from typing import Any


# (Typ, V-Modell-Schicht 1..5, Farbe, Beschreibung)
TYPEN: list[tuple[str, int, str, str]] = [
    ("Anforderung",  1, "#e11d48", "Projektziel, Lastenheft- oder Randbedingung (REQ)"),
    ("Norm",         1, "#db2777", "Maßgebliche Norm, Richtlinie oder Vorschrift"),
    ("Auftrag",      1, "#f43f5e", "Projektauftrag & offene Punkte (AUFTRAG.md)"),
    ("Quelle",       2, "#0891b2", "Recherche, Literatur, Referenzwert oder RAG-Anhang"),
    ("Eingabe",      2, "#0284c7", "Parametrisierung (Geometrie, Betrieb, Werkstoffe)"),
    ("Annahme",      2, "#ca8a04", "Bewusste Entwicklungsannahme oder offener Punkt"),
    ("Werkzeug",     2, "#64748b", "Eingesetzter Löser / CAD- oder ECAD-Dienst"),
    ("Bauteil",      3, "#2563eb", "Baugruppe der E-Maschine (Stator, Rotor, Welle, Kühlung)"),
    ("Entscheidung", 3, "#7c3aed", "Begründete Konstruktions- oder Auslegungsentscheidung"),
    ("Platine",      3, "#10b981", "Leistungselektronik / Inverter im Platinendesigner"),
    ("Skizze",       3, "#14b8a6", "3D-Skizze oder Platinen-Übergabe (sketch-to-prompt)"),
    ("Rechnung",     4, "#16a34a", "Rechenstufe, FEM/CFD-Lauf oder CLI-Prüflauf"),
    ("Knoten",       4, "#0d9488", "Abgelegter Geometrie-/Parameter-Schnappschuss"),
    ("Befund",       4, "#dc2626", "Grenzwertverletzung, QS-Befund oder offenes Risiko"),
    ("Ergebnis",     5, "#ea580c", "Kennwertpaket, CAD-Liefergegenstand oder Modell"),
    ("Bild",         5, "#d97706", "Erzeugtes Diagramm, Feldbild, CAD- oder Platinen-PNG"),
    ("Dokument",     5, "#4f46e5", "Auslegungsbericht (PDF/HTML), Protokoll oder Doku"),
]

TYP_INFO: dict[str, tuple[int, str, str]] = {t: (l, c, d) for t, l, c, d in TYPEN}

LAYER_TITLES: dict[int, tuple[str, str]] = {
    1: ("1. Ziele & Normen", "Auftrag, Anforderungen, Normen"),
    2: ("2. Wissen & Eingaben", "Eingaben, Quellen, Annahmen, Löser"),
    3: ("3. Architektur & Bau", "Bauteile, Entscheidungen, Platine"),
    4: ("4. Rechnungen & Prüfung", "Stufen, Prüfläufe, Befunde"),
    5: ("5. Ergebnisse & Doku", "Kennwerte, Bilder, Berichte"),
}

KANTEN_TYPEN: tuple[str, ...] = (
    "eingabe_fuer",
    "erzeugt",
    "verifiziert_durch",
    "legt_fest",
    "realisiert",
    "teil_von",
    "betrifft",
    "belegt_durch",
    "verwendet",
    "kriterium_aus",
    "abgeleitet_von",
    "enthaelt",
    "erwaehnt",
)


def _read_json(path: str) -> Any:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _read_text(path: str, limit: int = 32000) -> str:
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def _fmt_ts(ts: float) -> str:
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def _clean_excerpt(txt: str, maxlen: int = 420) -> str:
    lines = [l.strip() for l in (txt or "").splitlines() if l.strip()]
    joined = "\n".join(lines)
    if len(joined) > maxlen:
        return joined[: maxlen - 1].rstrip() + "…"
    return joined


def _wissen_path(project_dir: str) -> str:
    return os.path.join(project_dir, "wissen.json")


def load_manual(project_dir: str) -> dict[str, Any]:
    """Lädt das manuell gepflegte Projektwissen aus ``<projekt>/wissen.json``."""
    data = _read_json(_wissen_path(project_dir))
    if not isinstance(data, dict):
        return {"schema_version": 1, "nodes": [], "edges": []}
    return {
        "schema_version": int(data.get("schema_version") or 1),
        "nodes": list(data.get("nodes") or []),
        "edges": list(data.get("edges") or []),
    }


def _save_manual(project_dir: str, data: dict[str, Any]) -> None:
    path = _wissen_path(project_dir)
    os.makedirs(project_dir, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _slug_id(typ: str, titel: str, existing: set[str]) -> str:
    prefix_map = {
        "Anforderung": "REQ", "Norm": "NORM", "Auftrag": "AUF",
        "Quelle": "Q", "Eingabe": "IN", "Annahme": "ANN", "Werkzeug": "WZ",
        "Bauteil": "BT", "Entscheidung": "ENT", "Platine": "PCB", "Skizze": "SKZ",
        "Rechnung": "REC", "Knoten": "KNT", "Befund": "BEF",
        "Ergebnis": "ERG", "Bild": "IMG", "Dokument": "DOC",
    }
    pref = prefix_map.get(typ, "W")
    n = 1
    while f"{pref}-M{n:02d}" in existing:
        n += 1
    return f"{pref}-M{n:02d}"


def add_manual_node(
    project_dir: str,
    *,
    typ: str,
    titel: str,
    label: str = "",
    auszug: str = "",
    status: str = "offen",
    pfad: str = "",
    werte: dict[str, Any] | None = None,
    node_id: str = "",
    link_to: str = "",
    link_typ: str = "betrifft",
) -> dict[str, Any]:
    """Legt einen manuellen Wissensknoten in ``wissen.json`` an (oder aktualisiert ihn)."""
    if typ not in TYP_INFO:
        raise ValueError(f"Unbekannter Knotentyp '{typ}'. Erlaubt: {', '.join(TYP_INFO)}")
    titel = (titel or "").strip()
    if not titel:
        raise ValueError("Titel darf nicht leer sein.")
    data = load_manual(project_dir)
    existing = {str(n.get("id")) for n in data["nodes"] if n.get("id")}
    nid = (node_id or "").strip() or _slug_id(typ, titel, existing)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    node = {
        "id": nid,
        "typ": typ,
        "label": (label or titel[:34]).strip(),
        "titel": titel,
        "status": (status or "offen").strip(),
        "datum": now,
        "pfad": (pfad or "").strip(),
        "auszug": (auszug or "").strip(),
        "werte": dict(werte or {}),
        "manuell": True,
    }
    replaced = False
    for i, old in enumerate(data["nodes"]):
        if old.get("id") == nid:
            data["nodes"][i] = node
            replaced = True
            break
    if not replaced:
        data["nodes"].append(node)

    if link_to and link_to.strip():
        lt = link_typ if link_typ in KANTEN_TYPEN else "betrifft"
        edge = {"source": nid, "target": link_to.strip(), "typ": lt, "stark": True}
        if edge not in data["edges"]:
            data["edges"].append(edge)

    _save_manual(project_dir, data)
    return node


def delete_manual_node(project_dir: str, node_id: str) -> bool:
    """Löscht einen manuellen Knoten (samt seiner manuellen Kanten) aus ``wissen.json``."""
    data = load_manual(project_dir)
    before = len(data["nodes"])
    data["nodes"] = [n for n in data["nodes"] if n.get("id") != node_id]
    data["edges"] = [
        e for e in data["edges"]
        if e.get("source") != node_id and e.get("target") != node_id
    ]
    if len(data["nodes"]) == before:
        return False
    _save_manual(project_dir, data)
    return True


def add_manual_edge(
    project_dir: str,
    *,
    source: str,
    target: str,
    typ: str = "betrifft",
    stark: bool = True,
) -> dict[str, Any]:
    """Fügt eine strukturierte Verknüpfung in ``wissen.json`` hinzu."""
    source = (source or "").strip()
    target = (target or "").strip()
    if not source or not target or source == target:
        raise ValueError("Quelle und Ziel müssen verschieden und nicht leer sein.")
    kt = typ if typ in KANTEN_TYPEN else "betrifft"
    data = load_manual(project_dir)
    edge = {"source": source, "target": target, "typ": kt, "stark": bool(stark)}
    if edge not in data["edges"]:
        data["edges"].append(edge)
        _save_manual(project_dir, data)
    return edge


class _GraphBuilder:
    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: list[tuple[str, str, str, bool]] = []
        self._edge_set: set[tuple[str, str, str]] = set()
        self.unresolved: list[dict[str, str]] = []

    def add_node(
        self,
        nid: str,
        typ: str,
        *,
        label: str = "",
        titel: str = "",
        pfad: str = "",
        status: str = "",
        datum: str = "",
        auszug: str = "",
        werte: dict[str, Any] | None = None,
        bild: str = "",
        url: str = "",
        manuell: bool = False,
    ) -> None:
        if typ not in TYP_INFO:
            typ = "Dokument"
        layer = TYP_INFO[typ][0]
        if nid in self.nodes:
            old = self.nodes[nid]
            if titel and not old["titel"]:
                old["titel"] = titel
            if auszug and not old["auszug"]:
                old["auszug"] = auszug
            if werte:
                old["werte"].update(werte)
            if bild and not old["bild"]:
                old["bild"] = bild
            if url and not old["url"]:
                old["url"] = url
            if status and not old["status"]:
                old["status"] = status
            return
        self.nodes[nid] = {
            "id": nid,
            "typ": typ,
            "layer": layer,
            "label": (label or nid)[:40],
            "titel": titel or label or nid,
            "pfad": pfad,
            "status": status,
            "datum": datum,
            "auszug": auszug,
            "werte": dict(werte or {}),
            "bild": bild,
            "url": url,
            "manuell": bool(manuell),
        }

    def add_edge(self, src: str, dst: str, typ: str = "betrifft", stark: bool = True) -> None:
        if not src or not dst or src == dst:
            return
        key = (src, dst, typ)
        if key in self._edge_set:
            return
        self._edge_set.add(key)
        self.edges.append((src, dst, typ, stark))


def _parse_auftrag_sections(txt: str) -> dict[str, list[str]]:
    """Zerlegt ``AUFTRAG.md`` in Abschnitte (Ziel, Randbedingungen, Entscheidungen, Offene Punkte)."""
    sections: dict[str, list[str]] = defaultdict(list)
    cur = ""
    for raw in (txt or "").splitlines():
        line = raw.strip()
        if line.startswith("## "):
            cur = line[3:].strip().lower()
            continue
        if not cur or not line or line.startswith("_noch") or line.startswith(">"):
            continue
        if line.startswith(("- ", "* ")):
            sections[cur].append(line[2:].strip())
        elif re.match(r"^\d+\.\s+", line):
            sections[cur].append(re.sub(r"^\d+\.\s+", "", line))
        else:
            if sections[cur]:
                sections[cur][-1] += " " + line
            else:
                sections[cur].append(line)
    return sections


def _image_url(pid: str, unter: str, datei: str, image_mode: str) -> str:
    if image_mode == "relative":
        return f"{unter}/{datei}"
    return f"/agent/bild/{pid}/{unter}/{datei}"


def _chart_producer(fname: str, has_platine: list[str]) -> str | None:
    fn = fname.lower()
    if fn.startswith("platine_") and has_platine:
        return has_platine[-1]
    if any(k in fn for k in ("em_", "airgap", "saettigung", "power", "magnetlast", "feld_")):
        return "REC-EM"
    if any(k in fn for k in ("deform", "structural", "rotor", "stress", "connection")):
        return "REC-FEM"
    if fn.startswith("fx3d_luftspalt_"):
        return "REC-FX3D-LS"
    if "thermal" in fn:
        return "REC-THERM"
    if "drivecycle" in fn or "zyklus" in fn:
        return "REC-ZYKLUS"
    if "motor_" in fn:
        return "REC-CAD"
    return None


def collect_graph(
    project_dir: str,
    *,
    image_mode: str = "server",
    sketch_port: int = 8765,
) -> dict[str, Any]:
    """Sammelt alle automatischen & manuellen Wissensknoten eines CAE-Projekts."""
    project_dir = os.path.abspath(project_dir)
    pid = os.path.basename(project_dir)
    gb = _GraphBuilder()

    proj = _read_json(os.path.join(project_dir, "project.json")) or {}
    meta = _read_json(os.path.join(project_dir, "meta.json")) or {}
    res = _read_json(os.path.join(project_dir, "results.json")) or {}
    auftrag_txt = _read_text(os.path.join(project_dir, "AUFTRAG.md"))

    geom = meta.get("geom") or (meta.get("payload") or {}).get("geom") or {}
    payload = meta.get("payload") or {}
    summ = res.get("summary") or {}
    label_proj = str(proj.get("label") or meta.get("label") or pid)

    # ── 1. Kern-Bauteile (E-Maschine & Baugruppen) ──────────────────────────
    p_pairs = geom.get("p")
    slots = geom.get("slots")
    mtype = str(geom.get("machineType") or "pmsm").upper()
    stator_od = geom.get("statorOD")
    rotor_od = geom.get("rotorOD")
    axial_len = meta.get("axial_len") or geom.get("axialLen")
    shaft_d = geom.get("shaftD")
    cooling = meta.get("cooling") or payload.get("cooling") or "–"

    gb.add_node(
        "BT-MOTOR", "Bauteil",
        label=f"Motor {label_proj[:24]}",
        titel=f"E-Maschine {label_proj} ({mtype}, {2*int(p_pairs) if p_pairs else '?'}p/{slots or '?'}N)",
        pfad="project.json",
        status=str(proj.get("status") or "angelegt"),
        datum=str(proj.get("updated") or proj.get("created") or "")[:16].replace("T", " "),
        auszug=str(proj.get("notes") or "")[:400],
        werte={k: v for k, v in (
            ("Projekt-ID", pid),
            ("Maschinenart", mtype),
            ("Polzahl / Nuten", f"{2*int(p_pairs)}p / {slots}N" if p_pairs and slots else "–"),
            ("Stator-Außen-Ø [mm]", stator_od),
            ("Paketläge [mm]", axial_len),
            ("Kühlung", cooling),
            ("Tags", ", ".join(proj.get("tags") or [])),
        ) if v not in (None, "", "–")},
    )

    if geom:
        gb.add_node(
            "BT-STATOR", "Bauteil",
            label="Stator & Wicklung",
            titel="Statorblechpaket, Nuten & Wicklung",
            pfad="meta.json",
            status="parametriert",
            werte={k: v for k, v in (
                ("Stator-AD [mm]", stator_od),
                ("Stator-ID [mm]", geom.get("statorID")),
                ("Nutzahl Q", slots),
                ("Nuttiefe [mm]", geom.get("slotDepth")),
                ("Windungen/Nut", geom.get("turnsPerSlot")),
                ("Füllfaktor", geom.get("fillFactor")),
                ("Elektroblech", geom.get("steelGrade") or meta.get("steel")),
            ) if v not in (None, "")},
        )
        gb.add_node(
            "BT-ROTOR", "Bauteil",
            label="Rotor & Magnete",
            titel="Rotorblechpaket, Magnettaschen & Flussbarrieren",
            pfad="meta.json",
            status="parametriert",
            werte={k: v for k, v in (
                ("Rotor-AD [mm]", rotor_od),
                ("Polpaarzahl p", p_pairs),
                ("Magnet-Typ", geom.get("magnetType") or geom.get("magnetTopology")),
                ("Magnetbreite [mm]", geom.get("magWidth")),
                ("Magnetdicke [mm]", geom.get("magThick")),
                ("Magnetmaterial", geom.get("magnetGrade") or meta.get("magnet")),
                ("Rotor-Stahl", geom.get("rotorMaterial")),
            ) if v not in (None, "")},
        )
        gb.add_node(
            "BT-WELLE", "Bauteil",
            label="Welle & Verbindung",
            titel="Rotorwelle & Welle-Nabe-Verbindung",
            pfad="meta.json",
            status="parametriert",
            werte={k: v for k, v in (
                ("Wellendurchmesser [mm]", shaft_d),
                ("Wellenwerkstoff", geom.get("shaftMaterial")),
                ("Verbindung", geom.get("shaftConnection")),
            ) if v not in (None, "")},
        )
        for sub_bt in ("BT-STATOR", "BT-ROTOR", "BT-WELLE"):
            gb.add_edge(sub_bt, "BT-MOTOR", "teil_von", True)

    # ── 2. Auftrag, Anforderungen, Entscheidungen & Offene Punkte ──────────
    if auftrag_txt:
        gb.add_node(
            "AUFTRAG", "Auftrag",
            label="AUFTRAG.md",
            titel=f"Projektauftrag — {label_proj}",
            pfad="AUFTRAG.md",
            status="aktiv",
            datum=_fmt_ts(os.path.getmtime(os.path.join(project_dir, "AUFTRAG.md"))),
            auszug=_clean_excerpt(auftrag_txt, 500),
        )
        gb.add_edge("AUFTRAG", "BT-MOTOR", "legt_fest", True)
        secs = _parse_auftrag_sections(auftrag_txt)

        req_idx = 0
        for sec_name in ("ziel", "randbedingungen"):
            for item in secs.get(sec_name, []):
                req_idx += 1
                rid = f"REQ-{req_idx:02d}"
                gb.add_node(
                    rid, "Anforderung",
                    label=f"{rid}: {item[:28]}",
                    titel=item[:140],
                    pfad="AUFTRAG.md",
                    status="Ziel" if sec_name == "ziel" else "Randbedingung",
                    auszug=item,
                )
                gb.add_edge("AUFTRAG", rid, "enthaelt", True)
                gb.add_edge(rid, "BT-MOTOR", "betrifft", True)

        for idx, item in enumerate(secs.get("entscheidungen", []), 1):
            eid = f"ENT-{idx:02d}"
            gb.add_node(
                eid, "Entscheidung",
                label=f"{eid}: {item[:28]}",
                titel=item[:140],
                pfad="AUFTRAG.md",
                status="dokumentiert",
                auszug=item,
            )
            gb.add_edge("AUFTRAG", eid, "enthaelt", True)
            gb.add_edge(eid, "BT-MOTOR", "legt_fest", True)

        for idx, item in enumerate(secs.get("offene punkte", []), 1):
            aid = f"OFFEN-{idx:02d}"
            gb.add_node(
                aid, "Annahme",
                label=f"{aid}: {item[:26]}",
                titel=item[:140],
                pfad="AUFTRAG.md",
                status="offen",
                auszug=item,
            )
            gb.add_edge("AUFTRAG", aid, "enthaelt", True)

    # Basis-Normen (fachlich zutreffend)
    gb.add_node(
        "NORM-IEC60034", "Norm",
        label="IEC 60034-1",
        titel="IEC 60034-1: Drehende elektrische Maschinen — Bemessung & Betriebsverhalten",
        status="verbindlich",
        auszug="Wärmeklassen, Nennbetriebsarten (S1/S2/S9), Wirkungsgrad- und Temperaturgrenzen.",
    )
    gb.add_edge("BT-MOTOR", "NORM-IEC60034", "kriterium_aus", True)

    # ── 3. Eingaben (meta.json) & Abstammung (lineage) ──────────────────────
    if meta:
        gb.add_node(
            "IN-GEOM", "Eingabe",
            label="Geometrie (meta.json)",
            titel="Geometrie- & Wicklungsparameter",
            pfad="meta.json",
            status="geladen",
            werte={k: geom.get(k) for k in (
                "machineType", "statorOD", "statorID", "rotorOD", "shaftD",
                "axialLen", "p", "slots", "slotDepth", "magWidth", "magThick",
            ) if geom.get(k) is not None},
        )
        gb.add_node(
            "IN-BETRIEB", "Eingabe",
            label="Betrieb & Umrichter",
            titel="Betriebspunkt, Drehzahlbereich, Umrichter & Kühlung",
            pfad="meta.json",
            status="geladen",
            werte={k: v for k, v in (
                ("V_DC [V]", geom.get("inverterVdc") or payload.get("v_dc")),
                ("I_max [A]", geom.get("inverterImax") or payload.get("i_max")),
                ("n_max [1/min]", geom.get("rpm_to") or payload.get("rpm_to")),
                ("Kühlung", cooling),
                ("Fahrzyklus", payload.get("cycle") or meta.get("cycle")),
            ) if v not in (None, "")},
        )
        gb.add_edge("IN-GEOM", "BT-STATOR", "legt_fest", True)
        gb.add_edge("IN-GEOM", "BT-ROTOR", "legt_fest", True)
        gb.add_edge("IN-GEOM", "BT-WELLE", "legt_fest", True)

    parent_id = (proj.get("lineage") or {}).get("parent_id")
    if parent_id:
        gb.add_node(
            f"VAR:{parent_id}", "Quelle",
            label=f"Vorläufer {parent_id}",
            titel=f"Abgeleitet aus Projekt {parent_id}",
            pfad=f"../{parent_id}/project.json",
            status="Vorgänger",
        )
        gb.add_edge("BT-MOTOR", f"VAR:{parent_id}", "abgeleitet_von", True)

    # ── 4. Leistungselektronik / Platinendesigner (aus evolution) ───────────
    platine_ids: list[str] = []
    seen_inv: set[str] = set()
    for ev in proj.get("evolution") or []:
        if ev.get("action") == "inverter_ecad" and ev.get("ref"):
            ref = str(ev["ref"])
            if ref in seen_inv:
                continue
            seen_inv.add(ref)
            nid = f"PLATINE:{ref}"
            platine_ids.append(nid)
            d_url = f"http://127.0.0.1:{int(sketch_port)}/designer?project={ref}"
            gb.add_node(
                nid, "Platine",
                label=ref,
                titel=f"3-Phasen-B6-Leistungselektronik ({ref})",
                pfad=f"charts/platine_schaltplan.png",
                status="im Platinendesigner",
                datum=str(ev.get("ts") or "")[:16].replace("T", " "),
                auszug=str(ev.get("note") or ""),
                url=d_url,
                bild=_image_url(pid, "charts", "platine_schaltplan.png", image_mode)
                     if os.path.isfile(os.path.join(project_dir, "charts", "platine_schaltplan.png")) else "",
            )
            gb.add_node(
                "WZ-PLATINE", "Werkzeug",
                label="platine-designer",
                titel="Platinendesigner (H/V-Schaltplan, KiCad 10, Rohranordnung, V-Modell)",
                status="integriert",
                url=f"http://127.0.0.1:{int(sketch_port)}/designer",
            )
            gb.add_node(
                "NORM-IEC60664", "Norm",
                label="IEC 60664-1 / UN R100",
                titel="Isolationskoordination (Luft-/Kriechstrecken) & HV-Sicherheit",
                status="verbindlich",
            )
            gb.add_edge(nid, "BT-MOTOR", "realisiert", True)
            gb.add_edge("IN-BETRIEB", nid, "eingabe_fuer", True)
            gb.add_edge(nid, "WZ-PLATINE", "verwendet", True)
            gb.add_edge(nid, "NORM-IEC60664", "kriterium_aus", True)

    # ── 5. 3D-Skizzen & Platinen-Übergaben (<projekt>/sketches/*) ───────────
    sk_root = os.path.join(project_dir, "sketches")
    if os.path.isdir(sk_root):
        for name in sorted(os.listdir(sk_root)):
            full = os.path.join(sk_root, name)
            if not os.path.isdir(full):
                continue
            sid = f"SKZ:{name}"
            pr_txt = _read_text(os.path.join(full, "prompt.md"), 2000)
            gb.add_node(
                sid, "Skizze",
                label=name[:32],
                titel=f"Skizze / Übergabe: {name}",
                pfad=f"sketches/{name}",
                status="übernommen",
                datum=_fmt_ts(os.path.getmtime(full)),
                auszug=_clean_excerpt(pr_txt, 380),
            )
            gb.add_edge(sid, "BT-MOTOR", "betrifft", True)

    # ── 6. Rechenstufen aus results.json & Dateien ──────────────────────────
    present_stages: set[str] = set()

    if res:
        em = res.get("em") or {}
        if em or summ.get("P_max_kW") is not None or summ.get("T_peak_max_Nm") is not None:
            present_stages.add("em")
            gb.add_node(
                "REC-EM", "Rechnung",
                label="EM-Feld & Kennfeld",
                titel="Elektromagnetische Auslegung, Luftspaltfeld & Kennlinie",
                pfad="results.json",
                status="gerechnet",
                werte={k: summ.get(k) for k in (
                    "P_max_kW", "P_cont_max_kW", "T_peak_max_Nm", "eta_max_pct",
                    "vollast_eta", "B_gap_T", "Kt_Nm_per_A", "Kt_Nm_A",
                    "saettigung_pct", "saettigung_engstelle", "rpm_base",
                ) if summ.get(k) is not None},
            )
            gb.add_edge("IN-GEOM", "REC-EM", "eingabe_fuer", True)
            gb.add_edge("IN-BETRIEB", "REC-EM", "eingabe_fuer", True)

        if summ.get("safety_factor_fem") is not None or os.path.isdir(os.path.join(project_dir, "eigener_satz")):
            present_stages.add("fem")
            gb.add_node(
                "REC-FEM", "Rechnung",
                label="Struktur-FEM (Rotor)",
                titel="Fliehkraft-Festigkeit Rotor & Welle (CalculiX / eigener Rechensatz)",
                pfad="eigener_satz" if os.path.isdir(os.path.join(project_dir, "eigener_satz")) else "results.json",
                status="gerechnet",
                werte={k: summ.get(k) for k in (
                    "safety_factor_fem", "fem_sigma_vm_MPa", "max_von_mises_MPa",
                    "magnet_steg_sf", "max_safe_rpm", "burst_rpm", "sf_burst",
                ) if summ.get(k) is not None},
            )
            gb.add_node("WZ-CCX", "Werkzeug", label="CalculiX (ccx)", titel="Struktur-FEM Löser CalculiX", status="genutzt")
            gb.add_edge("IN-GEOM", "REC-FEM", "eingabe_fuer", True)
            gb.add_edge("REC-FEM", "BT-ROTOR", "betrifft", True)
            gb.add_edge("REC-FEM", "WZ-CCX", "verwendet", True)

        if res.get("thermal") or any(summ.get(k) is not None for k in ("T_winding_C", "T_magnet_C", "T_winding_max_C", "T_magnet_max_C")):
            present_stages.add("thermal")
            gb.add_node(
                "REC-THERM", "Rechnung",
                label="Thermik-Netzwerk",
                titel="Thermische Berechnung (Wicklung, Magnet, Gehäuse)",
                pfad="results.json",
                status="gerechnet",
                werte={k: summ.get(k) for k in (
                    "T_winding_C", "T_magnet_C", "T_housing_C",
                    "T_winding_max_C", "T_magnet_max_C", "T_stator_max_C",
                    "P_total_W", "P_loss_total_W",
                ) if summ.get(k) is not None},
            )
            gb.add_edge("REC-EM", "REC-THERM", "eingabe_fuer", True)
            gb.add_edge("IN-BETRIEB", "REC-THERM", "eingabe_fuer", True)

        if res.get("drivecycle") or os.path.isfile(os.path.join(project_dir, "charts", "drivecycle.png")):
            present_stages.add("cycle")
            gb.add_node(
                "REC-ZYKLUS", "Rechnung",
                label="Fahrzyklus",
                titel="Fahrzyklus-Bewertung & Wirkungsgrad-Energiebilanz",
                pfad="results.json",
                status="gerechnet",
            )
            gb.add_edge("REC-EM", "REC-ZYKLUS", "eingabe_fuer", True)

        if res.get("em3d") or os.path.isdir(os.path.join(project_dir, "em3d")):
            present_stages.add("em3d")
            gb.add_node(
                "REC-EM3D", "Rechnung",
                label="3D-EM-Feld (Elmer)",
                titel="3D-Finite-Elemente-Magnetfeld (ElmerFEM)",
                pfad="em3d",
                status="gerechnet",
            )
            gb.add_node("WZ-ELMER", "Werkzeug", label="ElmerFEM", titel="3D-FEM-Feldlöser ElmerFEM", status="genutzt")
            gb.add_edge("IN-GEOM", "REC-EM3D", "eingabe_fuer", True)
            gb.add_edge("REC-EM3D", "WZ-ELMER", "verwendet", True)

        # Gesamtergebnis-Knoten
        kpi = {
            k: round(v, 3) if isinstance(v, float) else v
            for k, v in summ.items()
            if isinstance(v, (int, float, str, bool)) and len(str(v)) < 60
        }
        gb.add_node(
            "ERG-SUMMARY", "Ergebnis",
            label="Ergebnis-Kennwerte",
            titel=f"Berechnete Motor-Kennwerte ({label_proj})",
            pfad="results.json",
            status=str(proj.get("status") or "gerechnet"),
            datum=_fmt_ts(os.path.getmtime(os.path.join(project_dir, "results.json")))
                  if os.path.isfile(os.path.join(project_dir, "results.json")) else "",
            werte=dict(list(kpi.items())[:28]),
        )
        for st_id in ("REC-EM", "REC-FEM", "REC-THERM", "REC-ZYKLUS", "REC-EM3D"):
            if st_id in gb.nodes:
                gb.add_edge(st_id, "ERG-SUMMARY", "erzeugt", True)

    # CAD-Dateien
    has_cad = False
    for fname in ("motor.FCStd", "motor.step"):
        fp = os.path.join(project_dir, fname)
        if os.path.isfile(fp):
            has_cad = True
            present_stages.add("cad")
            gb.add_node(
                f"ERG:{fname}", "Ergebnis",
                label=fname,
                titel=f"3D-CAD-Modell ({fname})",
                pfad=fname,
                status="CAD-Modell",
                datum=_fmt_ts(os.path.getmtime(fp)),
                werte={"Dateigröße_MB": round(os.path.getsize(fp) / (1024 * 1024), 2)},
            )
    if has_cad:
        gb.add_node("REC-CAD", "Rechnung", label="3D-CAD Aufbau", titel="FreeCAD 3D-Geometrie-Erzeugung", status="erzeugt")
        gb.add_node("WZ-FREECAD", "Werkzeug", label="FreeCAD 1.1", titel="Parametrisches 3D-CAD (FreeCAD 1.1)", status="genutzt")
        gb.add_edge("IN-GEOM", "REC-CAD", "eingabe_fuer", True)
        gb.add_edge("REC-CAD", "WZ-FREECAD", "verwendet", True)
        for fname in ("motor.FCStd", "motor.step"):
            if f"ERG:{fname}" in gb.nodes:
                gb.add_edge("REC-CAD", f"ERG:{fname}", "erzeugt", True)

    # ── 7. Abgelegte Rechnungen (<projekt>/rechnungen/*.txt) ────────────────
    rech_dir = os.path.join(project_dir, "rechnungen")
    if os.path.isdir(rech_dir):
        for fn in sorted(os.listdir(rech_dir)):
            if not fn.endswith(".txt"):
                continue
            fp = os.path.join(rech_dir, fn)
            txt = _read_text(fp, 6000)
            verb = fn.split("_", 2)[-1][:-4] if "_" in fn else fn[:-4]
            nid = f"RECH:{fn[:-4]}"
            failed = ("ABGELEHNT" in txt) or ("verletzt" in txt.split("\n\n")[0].lower())
            gb.add_node(
                nid, "Rechnung",
                label=f"{verb} ({fn[:8]})",
                titel=f"CLI-Lauf {verb}: {fn}",
                pfad=f"rechnungen/{fn}",
                status="verletzt" if failed else "ok",
                datum=_fmt_ts(os.path.getmtime(fp)),
                auszug=_clean_excerpt(txt, 460),
            )
            gb.add_edge(nid, "BT-MOTOR", "betrifft", True)
            if verb == "platine" and platine_ids:
                gb.add_edge(nid, platine_ids[-1], "erzeugt", True)
            if verb == "sicherheit" and "ERG-SUMMARY" in gb.nodes:
                gb.add_edge("ERG-SUMMARY", nid, "eingabe_fuer", True)
                # Anforderungen über Sicherheitsprüfung verifizieren (wenn bestanden)
                if not failed:
                    for rn in list(gb.nodes):
                        if gb.nodes[rn]["typ"] == "Anforderung":
                            gb.add_edge(rn, nid, "verifiziert_durch", True)

    # ── 8. Gespeicherte Parameter-Knoten (<projekt>/knoten/*.json) ──────────
    kn_dir = os.path.join(project_dir, "knoten")
    if os.path.isdir(kn_dir):
        for fn in sorted(os.listdir(kn_dir))[-25:]:
            if not fn.endswith(".json"):
                continue
            fp = os.path.join(kn_dir, fn)
            kid = f"KNOTEN:{fn[:-5]}"
            gb.add_node(
                kid, "Knoten",
                label=f"Stand {fn[:-5]}",
                titel=f"Parameter-Schnappschuss {fn[:-5]}",
                pfad=f"knoten/{fn}",
                status="gesichert",
                datum=_fmt_ts(os.path.getmtime(fp)),
            )
            gb.add_edge(kid, "BT-MOTOR", "betrifft", True)

    # ── 9. Bilder (<projekt>/charts/*.png & cad_images/*.png) ───────────────
    for unter in ("charts", "cad_images"):
        udir = os.path.join(project_dir, unter)
        if not os.path.isdir(udir):
            continue
        for fn in sorted(os.listdir(udir)):
            if not fn.lower().endswith(".png"):
                continue
            fp = os.path.join(udir, fn)
            bid = f"IMG:{unter}/{fn}"
            gb.add_node(
                bid, "Bild",
                label=fn,
                titel=f"Diagramm / Grafik: {unter}/{fn}",
                pfad=f"{unter}/{fn}",
                status="PNG",
                datum=_fmt_ts(os.path.getmtime(fp)),
                bild=_image_url(pid, unter, fn, image_mode),
            )
            prod = _chart_producer(fn, platine_ids)
            if prod and prod in gb.nodes:
                gb.add_edge(prod, bid, "erzeugt", True)
            elif "ERG-SUMMARY" in gb.nodes:
                gb.add_edge("ERG-SUMMARY", bid, "enthaelt", True)

    # ── 10. Recherche & Quellen (<projekt>/recherche/* + RAG) ───────────────
    rec_dir = os.path.join(project_dir, "recherche")
    if os.path.isdir(rec_dir):
        for fn in sorted(os.listdir(rec_dir)):
            fp = os.path.join(rec_dir, fn)
            if not os.path.isfile(fp):
                continue
            qid = f"SRC:{fn}"
            gb.add_node(
                qid, "Quelle",
                label=fn[:30],
                titel=f"Recherchiertes Dokument: {fn}",
                pfad=f"recherche/{fn}",
                status="Recherche",
                datum=_fmt_ts(os.path.getmtime(fp)),
                auszug=_clean_excerpt(_read_text(fp, 2000), 360) if fn.endswith((".md", ".txt", ".json")) else "",
            )
            gb.add_edge("BT-MOTOR", qid, "belegt_durch", True)

    for att in (proj.get("attachments") or [])[:20]:
        if isinstance(att, dict):
            aname = str(att.get("name") or att.get("filename") or att.get("id") or "")
        else:
            aname = str(att)
        if not aname:
            continue
        qid = f"ATT:{aname}"
        gb.add_node(qid, "Quelle", label=aname[:30], titel=f"Projektanhang: {aname}", status="Anhang")
        gb.add_edge("BT-MOTOR", qid, "belegt_durch", True)

    # ── 11. Dokumente & Berichte (*.pdf / berichte/*) ───────────────────────
    has_report = False
    for fn in sorted(os.listdir(project_dir)):
        if fn.lower().endswith(".pdf"):
            has_report = True
            fp = os.path.join(project_dir, fn)
            did = f"DOC:{fn}"
            gb.add_node(
                did, "Dokument",
                label=fn[:30],
                titel=f"Bericht (PDF): {fn}",
                pfad=fn,
                status="PDF",
                datum=_fmt_ts(os.path.getmtime(fp)),
                werte={"Dateigröße_MB": round(os.path.getsize(fp) / (1024 * 1024), 2)},
            )
            if "ERG-SUMMARY" in gb.nodes:
                gb.add_edge("ERG-SUMMARY", did, "erzeugt", True)
            gb.add_edge(did, "BT-MOTOR", "betrifft", True)

    ber_dir = os.path.join(project_dir, "berichte")
    if os.path.isdir(ber_dir):
        for fn in sorted(os.listdir(ber_dir))[:30]:
            fp = os.path.join(ber_dir, fn)
            if os.path.isfile(fp) and fn.lower().endswith((".pdf", ".html", ".md")):
                has_report = True
                did = f"DOC:berichte/{fn}"
                gb.add_node(
                    did, "Dokument",
                    label=fn[:30],
                    titel=f"Bericht: berichte/{fn}",
                    pfad=f"berichte/{fn}",
                    status=os.path.splitext(fn)[1].lstrip(".").upper(),
                    datum=_fmt_ts(os.path.getmtime(fp)),
                )
                if "ERG-SUMMARY" in gb.nodes:
                    gb.add_edge("ERG-SUMMARY", did, "erzeugt", True)

        if os.path.isfile(os.path.join(project_dir, "fluidx3d_luftspalt", "result.json")):
            ls_res = _read_json(os.path.join(project_dir, "fluidx3d_luftspalt", "result.json")) or {}
            ls_p = ls_res.get("params") or {}
            ls_m = ls_res.get("metrics") or {}
            gb.add_node(
                "REC-FX3D-LS", "Rechnung",
                label="FluidX3D Luftspalt+Ölnebel",
                titel=f"FluidX3D Taylor-Couette Luftspalt + Ölnebel ({ls_p.get('rpm', '?')} 1/min)",
                pfad="fluidx3d_luftspalt/result.json",
                status="gerechnet",
                werte={k: v for k, v in (
                    ("Drehzahl [1/min]", ls_p.get("rpm")),
                    ("u_θ [m/s]", ls_p.get("u_theta_ms")),
                    ("Re_Spalt", ls_p.get("re_spalt")),
                    ("Taylor-Zahl", ls_p.get("taylor")),
                    ("P_Windage_Luft [W]", ls_p.get("p_wind_luft_W")),
                    ("Tröpfchen Statorwand [%]", ls_m.get("tropfen_statorwand_pct")),
                    ("Tröpfchen Nutschlitz [%]", ls_m.get("tropfen_nutschlitz_pct")),
                ) if v is not None},
            )
            gb.add_node("WZ-FX3D", "Werkzeug", label="FluidX3D (GPU LBM)", titel="OpenCL Lattice-Boltzmann Löser FluidX3D", status="genutzt")
            gb.add_edge("IN-GEOM", "REC-FX3D-LS", "eingabe_fuer", True)
            gb.add_edge("REC-FX3D-LS", "WZ-FX3D", "verwendet", True)
            gb.add_edge("REC-FX3D-LS", "BT-MOTOR", "betrifft", True)

    # ── 12. Automatische Befunde (ema_sicherheit + QS-Urteil) ───────────────
    try:
        import ema_sicherheit
        if res:
            pruef = ema_sicherheit.pruefen(res, meta)
            idx_b = 0
            for k_s in (pruef.get("kriterien") or []):
                if k_s.get("ok") is not False:
                    continue
                idx_b += 1
                bid = f"BEF-S{idx_b:02d}"
                nm = str(k_s.get("name") or f"k{idx_b}")
                tx = str(k_s.get("text") or nm)
                schw = str(k_s.get("schwere") or "verletzt")
                gb.add_node(
                    bid, "Befund",
                    label=f"{bid}: {nm[:22]}",
                    titel=f"Sicherheit ({nm}): {tx[:125]}",
                    pfad="results.json",
                    status="kritisch" if schw == "verletzt" else "hinweis",
                    auszug=tx,
                    werte={k: v for k, v in (("Kriterium", nm), ("Wert", k_s.get("wert")), ("Grenze", k_s.get("grenze")), ("Einheit", k_s.get("einheit"))) if v not in (None, "")},
                )
                gb.add_edge(bid, "ERG-SUMMARY", "betrifft", True)
                gb.add_edge(bid, "BT-MOTOR", "betrifft", True)
    except Exception:
        pass

    qs = proj.get("report_qs") or (proj.get("metrics") or {}).get("report_qs")
    if isinstance(qs, dict) and qs.get("verdict"):
        verd = str(qs.get("verdict"))
        if verd != "bestanden":
            gb.add_node(
                "BEF-QS", "Befund",
                label=f"QS: {verd}",
                titel=f"Berichts-QS-Urteil: {verd}",
                pfad="project.json",
                status="offen",
                auszug=str(qs.get("summary") or qs.get("note") or "")[:400],
            )
            gb.add_edge("BEF-QS", "BT-MOTOR", "betrifft", True)

    # ── 12b. Vorgangsknotenplan (vkn.json) verknüpfen ───────────────────────
    vkn_data = _read_json(os.path.join(project_dir, "vkn.json"))
    if isinstance(vkn_data, dict) and vkn_data.get("knoten"):
        v_meta = vkn_data.get("meta") or {}
        v_sc = v_meta.get("status_counts") or {}
        gb.add_node(
            "VKN-PLAN", "Dokument",
            label="Ablaufplan (VKN)",
            titel=f"Vorgangsknotenplan & Subagenten-Status ({v_meta.get('scope', 'standard')})",
            pfad="vkn.json",
            status=f"erledigt {v_sc.get('erledigt', 0)}/{len(vkn_data['knoten'])}",
            datum=str(v_meta.get("stand") or ""),
            url=f"/project/{pid}/vkn",
            werte={f"VKN_{k}": v for k, v in v_sc.items()},
        )
        gb.add_edge("VKN-PLAN", "BT-MOTOR", "betrifft", True)
        for lp in vkn_data.get("feedback_loops") or []:
            if lp.get("aktiv"):
                lid = f"BEF-{lp['id']}"
                gb.add_node(
                    lid, "Befund",
                    label=f"{lp['id']} ({lp.get('iter', 0)}/{lp.get('max_iter', 2)})",
                    titel=f"Aktive Konvergenzschleife {lp['von']} → {lp['nach']}",
                    pfad="vkn.json",
                    status="offen",
                    auszug=str(lp.get("letzter_grund") or lp.get("kriterium") or ""),
                )
                gb.add_edge(lid, "VKN-PLAN", "betrifft", True)

    # ── 13. Manuelles Projektwissen (<projekt>/wissen.json) einmischen ──────
    manual = load_manual(project_dir)
    for mn in manual["nodes"]:
        nid = str(mn.get("id") or "").strip()
        if not nid:
            continue
        gb.add_node(
            nid,
            str(mn.get("typ") or "Annahme"),
            label=str(mn.get("label") or nid),
            titel=str(mn.get("titel") or nid),
            pfad=str(mn.get("pfad") or "wissen.json"),
            status=str(mn.get("status") or "offen"),
            datum=str(mn.get("datum") or ""),
            auszug=str(mn.get("auszug") or ""),
            werte=mn.get("werte") if isinstance(mn.get("werte"), dict) else {},
            manuell=True,
        )
    for me in manual["edges"]:
        gb.add_edge(
            str(me.get("source") or ""),
            str(me.get("target") or ""),
            str(me.get("typ") or "betrifft"),
            bool(me.get("stark", True)),
        )

    # Kanten bereinigen & unaufgelöste melden
    valid_edges = []
    for s, t, typ, stark in gb.edges:
        if s in gb.nodes and t in gb.nodes:
            valid_edges.append((s, t, typ, stark))
        elif stark:
            gb.unresolved.append({"von": s, "nach": t, "kante": typ})
    gb.edges = valid_edges

    # Layouts & Diagnose
    vmodel_layers = _compute_layouts(gb)
    diag = _compute_diagnostics(gb, present_stages=present_stages, has_report=has_report, has_platine=bool(platine_ids))

    node_list = list(gb.nodes.values())
    idx_map = {n["id"]: i for i, n in enumerate(node_list)}
    edge_types = sorted({typ for _, _, typ, _ in gb.edges})
    et_map = {t: i for i, t in enumerate(edge_types)}
    compact_edges = [
        [idx_map[s], idx_map[t], et_map[typ], 1 if stark else 0]
        for s, t, typ, stark in gb.edges
    ]

    return {
        "project_id": pid,
        "project_label": label_proj,
        "stand": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "types": [list(t) for t in TYPEN],
        "edge_type_choices": list(KANTEN_TYPEN),
        "vmodel_layers": vmodel_layers,
        "edge_types": edge_types,
        "nodes": node_list,
        "edges": compact_edges,
        "diagnose": diag,
    }


def _compute_layouts(gb: _GraphBuilder) -> list[dict[str, Any]]:
    deg: Counter[str] = Counter()
    for s, t, _typ, _stark in gb.edges:
        deg[s] += 1
        deg[t] += 1
    for nid, n in gb.nodes.items():
        n["deg"] = deg[nid]

    by_typ: dict[str, list[str]] = defaultdict(list)
    for nid, n in gb.nodes.items():
        by_typ[n["typ"]].append(nid)

    present_types = [t for t, *_ in TYPEN if by_typ[t]] or [t for t, *_ in TYPEN]
    r_main = max(480.0, min(1400.0, 220.0 + len(gb.nodes) * 6.0))
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for idx, t in enumerate(present_types):
        ang = -math.pi / 2 + 2.0 * math.pi * idx / len(present_types)
        cx0, cy0 = r_main * math.cos(ang), r_main * math.sin(ang)
        ids = sorted(by_typ[t], key=lambda x: (-deg[x], x))
        spacing = 54.0 if len(ids) > 30 else 72.0
        for k, nid in enumerate(ids):
            r = spacing * math.sqrt(k + 0.4) if len(ids) > 1 else 0.0
            th = k * golden
            gb.nodes[nid]["cx"] = round(cx0 + r * math.cos(th), 1)
            gb.nodes[nid]["cy"] = round(cy0 + r * math.sin(th), 1)

    by_layer: dict[int, list[str]] = defaultdict(list)
    for nid, n in gb.nodes.items():
        by_layer[n["layer"]].append(nid)

    typ_rank = {t: i for i, (t, *_) in enumerate(TYPEN)}
    col_w, row_h, gap_x = 135.0, 72.0, 260.0
    band_specs = []
    for lyr in (1, 2, 3, 4, 5):
        ids_sorted = sorted(by_layer[lyr], key=lambda x: (typ_rank.get(gb.nodes[x]["typ"], 99), -deg[x], x))
        cols = max(1, min(6, math.ceil(len(ids_sorted) / 8))) if ids_sorted else 1
        band_w = max(320.0, (cols - 1) * col_w + 180.0)
        band_specs.append((lyr, ids_sorted, cols, band_w))

    total_w = sum(b[3] for b in band_specs) + gap_x * (len(band_specs) - 1)
    cur_x = -total_w / 2.0
    vmodel_layers = []
    for lyr, ids_sorted, cols, band_w in band_specs:
        cx = cur_x + band_w / 2.0
        rows = math.ceil(len(ids_sorted) / cols) if ids_sorted else 1
        y0 = -(rows - 1) * row_h / 2.0
        x0 = cx - (cols - 1) * col_w / 2.0
        for idx, nid in enumerate(ids_sorted):
            r = idx // cols
            c = idx % cols
            gb.nodes[nid]["vx"] = round(x0 + c * col_w, 1)
            gb.nodes[nid]["vy"] = round(y0 + r * row_h, 1)
        t1, t2 = LAYER_TITLES[lyr]
        vmodel_layers.append({"layer": lyr, "cx": round(cx, 1), "w": round(band_w, 1), "titel1": t1, "titel2": t2})
        cur_x += band_w + gap_x
    return vmodel_layers


def _compute_diagnostics(
    gb: _GraphBuilder,
    *,
    present_stages: set[str],
    has_report: bool,
    has_platine: bool,
) -> dict[str, Any]:
    out_edges: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
    in_edges: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
    for s, t, typ, stark in gb.edges:
        out_edges[s].append((t, typ, stark))
        in_edges[t].append((s, typ, stark))

    req_ohne_verif = sorted(
        nid for nid, n in gb.nodes.items()
        if n["typ"] == "Anforderung" and not any(typ == "verifiziert_durch" for _, typ, _ in out_edges[nid])
    )
    offene_befunde = sorted(
        f"{nid}: {n['titel']}" for nid, n in gb.nodes.items()
        if n["typ"] == "Befund" and str(n.get("status") or "").lower() not in ("behoben", "geschlossen", "erledigt")
    )
    isolierte = sorted(nid for nid in gb.nodes if not out_edges[nid] and not in_edges[nid])

    fehlende_stufen: list[str] = []
    if "em" not in present_stages:
        fehlende_stufen.append("EM-Auslegung / Kennfeld")
    if "cad" not in present_stages:
        fehlende_stufen.append("3D-CAD (motor.FCStd / motor.step)")
    if "fem" not in present_stages:
        fehlende_stufen.append("Struktur-FEM (Rotor-Festigkeit)")
    if "thermal" not in present_stages:
        fehlende_stufen.append("Thermik-Berechnung")
    if "em3d" not in present_stages:
        fehlende_stufen.append("3D-EM-Feld (ElmerFEM)")
    if not has_platine:
        fehlende_stufen.append("Leistungselektronik (Platinendesigner)")
    if not has_report:
        fehlende_stufen.append("Auslegungsbericht (PDF)")

    return {
        "knoten_gesamt": len(gb.nodes),
        "kanten_gesamt": len(gb.edges),
        "kanten_stark": sum(1 for *_, st in gb.edges if st),
        "kanten_erwaehnt": sum(1 for *_, st in gb.edges if not st),
        "typ_counts": dict(Counter(n["typ"] for n in gb.nodes.values())),
        "edge_counts": dict(Counter(typ for _, _, typ, _ in gb.edges)),
        "req_ohne_verif": req_ohne_verif,
        "offene_befunde": offene_befunde,
        "fehlende_stufen": fehlende_stufen,
        "isolierte": isolierte,
        "unaufgeloest": gb.unresolved[:80],
    }


def render_html(payload: dict[str, Any], *, interactive: bool = True) -> str:
    """Rendert den vollständigen HTML5-Canvas-Wissensgraph (live editierbar oder offline)."""
    embedded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    title = f"Wissensgraph {payload.get('project_label') or payload.get('project_id')}"
    html = _HTML_TEMPLATE.replace("__TITLE__", title)
    html = html.replace("__INTERACTIVE__", "true" if interactive else "false")
    html = html.replace("__DATA__", embedded)
    return html


def export_html(project_dir: str, *, sketch_port: int = 8765) -> str:
    """Schreibt eine eigenständige Offline-HTML-Datei ``<projekt>/wissensgraph.html``."""
    payload = collect_graph(project_dir, image_mode="relative", sketch_port=sketch_port)
    html = render_html(payload, interactive=False)
    out = os.path.join(project_dir, "wissensgraph.html")
    tmp = f"{out}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(html)
    os.replace(tmp, out)
    return out


# ═══════════════════════════════════════════════════════════════════════════
# Flask-Blueprint: /project/<pid>/wissensgraph*
# ═══════════════════════════════════════════════════════════════════════════

def create_wissensgraph_blueprint(
    *,
    projects_root: str,
    safe_name,
    sketch_port: int = 8765,
):
    from flask import Blueprint, Response, jsonify, request

    bp = Blueprint("wissensgraph", __name__)

    def _proj_dir(pid: str):
        if not pid or not safe_name(pid):
            return None
        p = os.path.join(projects_root, pid)
        return p if os.path.isdir(p) else None

    @bp.route("/project/<pid>/wissensgraph")
    def wissensgraph_view(pid: str):
        pdir = _proj_dir(pid)
        if not pdir:
            return Response("Projekt nicht gefunden.", status=404, mimetype="text/plain")
        payload = collect_graph(pdir, image_mode="server", sketch_port=sketch_port)
        return Response(render_html(payload, interactive=True), mimetype="text/html; charset=utf-8")

    @bp.route("/project/<pid>/wissensgraph/data")
    def wissensgraph_data(pid: str):
        pdir = _proj_dir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        return jsonify(collect_graph(pdir, image_mode="server", sketch_port=sketch_port))

    @bp.route("/project/<pid>/wissensgraph/node", methods=["POST"])
    def wissensgraph_add_node(pid: str):
        pdir = _proj_dir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        body = request.get_json(silent=True) or {}
        try:
            node = add_manual_node(
                pdir,
                typ=str(body.get("typ") or "Annahme"),
                titel=str(body.get("titel") or ""),
                label=str(body.get("label") or ""),
                auszug=str(body.get("auszug") or ""),
                status=str(body.get("status") or "offen"),
                pfad=str(body.get("pfad") or ""),
                werte=body.get("werte") if isinstance(body.get("werte"), dict) else None,
                node_id=str(body.get("id") or ""),
                link_to=str(body.get("link_to") or ""),
                link_typ=str(body.get("link_typ") or "betrifft"),
            )
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "node": node})

    @bp.route("/project/<pid>/wissensgraph/node/<nid>", methods=["DELETE"])
    def wissensgraph_del_node(pid: str, nid: str):
        pdir = _proj_dir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        ok = delete_manual_node(pdir, nid)
        if not ok:
            return jsonify({"ok": False, "error": "Manueller Knoten nicht gefunden"}), 404
        return jsonify({"ok": True, "deleted": nid})

    @bp.route("/project/<pid>/wissensgraph/edge", methods=["POST"])
    def wissensgraph_add_edge(pid: str):
        pdir = _proj_dir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        body = request.get_json(silent=True) or {}
        try:
            edge = add_manual_edge(
                pdir,
                source=str(body.get("source") or ""),
                target=str(body.get("target") or ""),
                typ=str(body.get("typ") or "betrifft"),
                stark=bool(body.get("stark", True)),
            )
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "edge": edge})

    @bp.route("/project/<pid>/wissensgraph/export", methods=["POST"])
    def wissensgraph_export(pid: str):
        pdir = _proj_dir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        out = export_html(pdir, sketch_port=sketch_port)
        return jsonify({"ok": True, "path": os.path.relpath(out, projects_root), "bytes": os.path.getsize(out)})

    return bp


# ═══════════════════════════════════════════════════════════════════════════
# Interaktive HTML5-Canvas-Oberfläche (Cluster · V-Modell · Fokus · Tabelle)
# ═══════════════════════════════════════════════════════════════════════════

_HTML_TEMPLATE = r"""<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{
  --bg:#0b1120;--card:#111827;--panel:#1e293b;--fg:#f1f5f9;--muted:#94a3b8;
  --line:#334155;--accent:#60a5fa;--accent-soft:#1e3a8a;--warn:#f87171;--ok:#4ade80;
}
body.light{
  --bg:#f8fafc;--card:#ffffff;--panel:#f1f5f9;--fg:#0f172a;--muted:#475569;
  --line:#cbd5e1;--accent:#2563eb;--accent-soft:#dbeafe;--warn:#dc2626;--ok:#16a34a;
}
*{box-sizing:border-box}
html,body{height:100%;margin:0;font:13px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--fg);background:var(--bg);overflow:hidden}
.app{display:flex;flex-direction:column;height:100vh}
header{background:var(--card);border-bottom:1px solid var(--line);padding:7px 14px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;z-index:10}
.title-box{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.badge-ki{border:1.5px solid var(--accent);padding:3px 9px;border-radius:6px;font-weight:700;font-size:14px;letter-spacing:.01em}
.meta{color:var(--muted);font-size:12px;display:flex;gap:12px;flex-wrap:wrap}
.toolbar{background:var(--card);border-bottom:1px solid var(--line);padding:6px 14px;display:flex;flex-wrap:wrap;gap:8px;align-items:center;z-index:9}
.grp{display:flex;align-items:center;gap:5px;flex-wrap:wrap}
.sep{width:1px;height:20px;background:var(--line);margin:0 2px}
select,input[type=search],input[type=text],textarea{font:inherit;padding:4px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
input[type=search]{min-width:220px}
button{font:inherit;padding:4px 9px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--fg);cursor:pointer;transition:.12s}
button:hover{border-color:var(--accent)}
button.active{background:var(--accent);color:#04121f;border-color:var(--accent);font-weight:600}
button.prim{background:#1d4ed8;color:#fff;border-color:#2563eb}
button.prim:hover{background:#2563eb}
button.warn{border-color:var(--warn);color:var(--warn)}
.pills{background:var(--card);border-bottom:1px solid var(--line);padding:5px 14px;display:flex;flex-wrap:wrap;gap:5px;align-items:center;max-height:72px;overflow:auto}
.pill{display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border-radius:999px;border:1px solid var(--line);font-size:11.5px;cursor:pointer;background:var(--bg);user-select:none}
.pill.off{opacity:.38;text-decoration:line-through}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block}
.main{flex:1 1 auto;display:flex;min-height:0;position:relative}
.stage{flex:1 1 auto;position:relative;min-width:0;background:var(--bg);overflow:hidden}
canvas{display:block;width:100%;height:100%;cursor:grab}
canvas.dragging{cursor:grabbing}
.hud-top-left{position:absolute;top:10px;left:10px;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px 10px;font-size:12px;opacity:.93;pointer-events:none;max-width:460px}
.hud-bottom-left{position:absolute;bottom:10px;left:10px;display:flex;gap:6px;z-index:5}
#searchDrop{position:absolute;top:calc(100% + 4px);left:0;width:420px;max-height:340px;overflow:auto;background:var(--card);border:1px solid var(--line);border-radius:8px;box-shadow:0 10px 28px rgba(0,0,0,.35);z-index:60;display:none}
.s-head{padding:6px 10px;font-size:12px;font-weight:600;background:var(--panel);border-bottom:1px solid var(--line);color:var(--muted)}
.s-item{padding:6px 10px;border-bottom:1px solid var(--line);cursor:pointer;display:flex;gap:8px;align-items:center}
.s-item:hover{background:var(--accent-soft)}
.s-tag{font-size:11px;padding:1px 6px;border-radius:4px;color:#fff;white-space:nowrap}
aside#detail{flex:0 0 400px;background:var(--card);border-left:1px solid var(--line);overflow:auto;padding:12px 14px;display:flex;flex-direction:column;gap:10px}
aside#detail h2{margin:2px 0 4px;font-size:15.5px;line-height:1.3}
aside#detail h3{margin:8px 0 4px;font-size:11.5px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);border-bottom:1px solid var(--line);padding-bottom:2px}
.kv{width:100%;border-collapse:collapse;font-size:12px}
.kv td{padding:3px 6px 3px 0;border-bottom:1px solid var(--line);vertical-align:top;word-break:break-word}
.kv td:first-child{color:var(--muted);width:38%;font-weight:600}
.excerpt{background:var(--panel);padding:8px 10px;border-radius:6px;font-size:12px;white-space:pre-wrap;word-break:break-word}
.edge-list{list-style:none;margin:0;padding:0;max-height:220px;overflow:auto}
.edge-list li{padding:3px 0;border-bottom:1px dashed var(--line);font-size:12px;display:flex;align-items:center;gap:6px}
.edge-list a{color:var(--accent);text-decoration:none;cursor:pointer}
.edge-list a:hover{text-decoration:underline}
.etype{font-size:10.5px;padding:1px 5px;border-radius:4px;background:var(--panel);color:var(--muted);white-space:nowrap}
.preview-img{max-width:100%;border-radius:6px;border:1px solid var(--line);background:#fff}
#tableView{position:absolute;inset:0;background:var(--bg);overflow:auto;padding:12px;display:none;z-index:6}
#tableView table{width:100%;border-collapse:collapse;background:var(--card);font-size:12px}
#tableView th,#tableView td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
#tableView th{position:sticky;top:0;background:var(--panel);z-index:2;cursor:pointer}
#tableView tr:hover{background:var(--accent-soft);cursor:pointer}
.modal-bg{position:fixed;inset:0;background:rgba(0,0,0,.55);display:none;align-items:center;justify-content:center;z-index:50}
.modal{background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:10px;width:min(760px,94vw);max-height:86vh;overflow:auto;padding:16px 20px;box-shadow:0 18px 50px rgba(0,0,0,.4)}
.form-row{display:flex;flex-direction:column;gap:4px;margin-bottom:10px}
.form-row label{font-size:12px;color:var(--muted);font-weight:600}
footer{background:var(--card);border-top:1px solid var(--line);padding:4px 14px;font-size:11.5px;color:var(--muted);display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
@media(max-width:960px){aside#detail{flex:0 0 300px}}
</style>
</head>
<body>
<div class="app">
  <header>
    <div class="title-box">
      <span class="badge-ki">🕸 __TITLE__</span>
      <span class="meta" id="metaTop"></span>
    </div>
    <div class="grp">
      <button id="btnAddNode" class="prim" style="display:none">＋ Wissen erfassen</button>
      <button id="btnExport" style="display:none">💾 Offline-HTML</button>
      <button id="btnReload" style="display:none">⟳ Aktualisieren</button>
      <button id="btnDiag">Lücken &amp; Diagnose</button>
      <button id="btnHelp">Lesehilfe</button>
      <button id="btnTheme">Hellmodus</button>
    </div>
  </header>

  <div class="toolbar">
    <div class="grp">
      <label>Ansicht:
        <select id="selPreset">
          <option value="all">Alle Knoten &amp; Ebenen</option>
          <option value="sim">Eingaben → Rechnungen → Ergebnisse</option>
          <option value="vmodel">V-Modell: Ziele → Architektur → Prüfung → Befunde</option>
          <option value="ecad">Motor &amp; Leistungselektronik (Platine / Skizzen)</option>
          <option value="docs">Quellen, Auftrag, Bilder &amp; Berichte</option>
        </select>
      </label>
    </div>
    <div class="sep"></div>
    <div class="grp" id="modeBtns">
      <button data-mode="vmodel" class="active">V-Modell-Fluss</button>
      <button data-mode="cluster">Cluster-Graph</button>
      <button data-mode="ego">Fokus / Ego</button>
      <button data-mode="table">Explorer / Tabelle</button>
    </div>
    <div class="sep"></div>
    <div class="grp" style="position:relative">
      <input type="search" id="qSearch" placeholder="Suche: ID, Kennwert, Bauteil, Datei…">
      <div id="searchDrop"></div>
    </div>
    <div class="sep"></div>
    <div class="grp">
      <button id="btnFit">Einpassen</button>
      <button id="btnClearTrace">Zurücksetzen</button>
    </div>
  </div>

  <div class="pills" id="typePills"></div>

  <div class="main">
    <div class="stage" id="stage">
      <canvas id="canvas"></canvas>
      <div class="hud-top-left" id="hudStatus">Lade Graph…</div>
      <div class="hud-bottom-left">
        <button id="btnZoomIn">+</button>
        <button id="btnZoomOut">−</button>
        <button id="btnAllTypes">Alle Typen</button>
        <button id="btnNoTypes">Keine Typen</button>
      </div>
      <div id="tableView"></div>
    </div>

    <aside id="detail">
      <p style="color:var(--muted)">Knoten im Graph anklicken oder über die Suche auswählen, um Kennwerte, Bilder, Entscheidungen, Befunde und alle Verknüpfungen anzuzeigen.</p>
    </aside>
  </div>

  <footer>
    <span>Projekt-Wissensgraph (<code>cae_orchestrator/ema_wissensgraph.py</code>) · Manuelles Wissen liegt in <code>wissen.json</code></span>
    <span id="footerStats"></span>
  </footer>
</div>

<div class="modal-bg" id="modalBg">
  <div class="modal">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <h2 id="modalTitle" style="margin:0;font-size:16px"></h2>
      <button id="modalClose">Schließen</button>
    </div>
    <div id="modalBody"></div>
  </div>
</div>

<script id="graph-data" type="application/json">__DATA__</script>
<script>
(function(){
  const INTERACTIVE = __INTERACTIVE__;
  let RAW = JSON.parse(document.getElementById('graph-data').textContent);
  let NODES = [], TYPES = [], EDGE_TYPES = [], EDGES = [], DIAG = {}, STAND = '', VMODEL_LAYERS = [], PID = '';
  let TYP_COLOR = {}, TYP_DESC = {}, idxById = {}, OUT = [], IN = [];
  const activeTypes = new Set();
  let viewMode = 'vmodel';
  let egoHops = 1;
  let selectedIdx = null, hoverIdx = null;
  let traceSet = null, traceLabel = '';
  let searchHits = null, searchQuery = '', searchTopIdx = null;
  let pathStartIdx = null;
  let cam = {x: 0, y: 0, zoom: 0.45};
  let dragNode = null, panning = false, panStart = {x:0, y:0, cx:0, cy:0}, moved = false;
  let visibleNodes = new Set();

  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

  function loadPayload(raw, preserveSelection=false){
    const prevId = preserveSelection && selectedIdx !== null && NODES[selectedIdx] ? NODES[selectedIdx].id : null;
    RAW = raw;
    PID = RAW.project_id || '';
    NODES = RAW.nodes || [];
    TYPES = RAW.types || [];
    EDGE_TYPES = RAW.edge_types || [];
    EDGES = (RAW.edges || []).map(e => ({s: e[0], t: e[1], typ: EDGE_TYPES[e[2]], stark: !!e[3]}));
    DIAG = RAW.diagnose || {};
    STAND = RAW.stand || '';
    VMODEL_LAYERS = RAW.vmodel_layers || [];
    TYP_COLOR = {}; TYP_DESC = {}; idxById = {};
    TYPES.forEach(t => { TYP_COLOR[t[0]] = t[2]; TYP_DESC[t[0]] = t[3]; if(!preserveSelection) activeTypes.add(t[0]); });
    NODES.forEach((n, i) => {
      n._idx = i; idxById[n.id] = i;
      n._head = (n.id + ' ' + n.label + ' ' + n.titel).toLowerCase();
      n._hay = (n._head + ' ' + n.typ + ' ' + n.pfad + ' ' + n.status + ' ' + n.auszug + ' ' + JSON.stringify(n.werte || {})).toLowerCase();
    });
    OUT = Array.from({length: NODES.length}, () => []);
    IN  = Array.from({length: NODES.length}, () => []);
    EDGES.forEach((e, i) => {
      OUT[e.s].push({to: e.t, typ: e.typ, stark: e.stark, ei: i});
      IN[e.t].push({from: e.s, typ: e.typ, stark: e.stark, ei: i});
    });

    document.getElementById('metaTop').innerHTML =
      `<span>Stand: <b>${esc(STAND)}</b></span>` +
      `<span>Knoten: <b>${NODES.length}</b></span>` +
      `<span>Kanten: <b>${EDGES.length}</b></span>` +
      `<span>Offene Befunde: <b style="color:${(DIAG.offene_befunde||[]).length ? 'var(--warn)' : 'var(--ok)'}">${(DIAG.offene_befunde||[]).length}</b></span>`;
    document.getElementById('footerStats').textContent =
      `REQ ohne Nachweis: ${(DIAG.req_ohne_verif||[]).length} · Fehlende Stufen: ${(DIAG.fehlende_stufen||[]).length}`;

    renderPills();
    updateVisible();
    if(prevId && idxById[prevId] !== undefined){
      selectNode(idxById[prevId], false);
    } else if (!preserveSelection){
      fitView();
      if(idxById['BT-MOTOR'] !== undefined) renderDetail(NODES[idxById['BT-MOTOR']]);
    }
  }

  if (INTERACTIVE){
    ['btnAddNode', 'btnExport', 'btnReload'].forEach(id => { document.getElementById(id).style.display = ''; });
  }

  async function reloadGraph(){
    if (!INTERACTIVE || !PID) return;
    const r = await fetch(`/project/${encodeURIComponent(PID)}/wissensgraph/data`);
    if (r.ok) loadPayload(await r.json(), true);
  }

  const pillsEl = document.getElementById('typePills');
  function renderPills(){
    pillsEl.innerHTML = TYPES.filter(([t]) => (DIAG.typ_counts||{})[t] > 0).map(([t, l, c]) => {
      const cnt = (DIAG.typ_counts||{})[t] || 0;
      const off = !activeTypes.has(t) ? 'off' : '';
      return `<span class="pill ${off}" data-typ="${esc(t)}" title="${esc(TYP_DESC[t])}"><i class="dot" style="background:${c}"></i>${esc(t)} (${cnt})</span>`;
    }).join('');
    pillsEl.querySelectorAll('.pill').forEach(el => {
      el.onclick = () => {
        const t = el.dataset.typ;
        if (activeTypes.has(t)) activeTypes.delete(t); else activeTypes.add(t);
        renderPills(); updateVisible();
      };
    });
  }

  function getPos(n){
    if (viewMode === 'vmodel') return {x: n.vx, y: n.vy};
    if (viewMode === 'ego' && n._ex !== undefined) return {x: n._ex, y: n._ey};
    return {x: n.cx, y: n.cy};
  }

  function updateVisible(){
    visibleNodes.clear();
    if (viewMode === 'ego' && selectedIdx !== null){
      const dist = new Map([[selectedIdx, 0]]);
      const q = [selectedIdx];
      while (q.length){
        const u = q.shift(), d = dist.get(u);
        if (d >= egoHops) continue;
        for (const e of OUT[u]) if (!dist.has(e.to)){ dist.set(e.to, d+1); q.push(e.to); }
        for (const e of IN[u])  if (!dist.has(e.from)){ dist.set(e.from, d+1); q.push(e.from); }
      }
      const ring1 = [], ring2 = [];
      dist.forEach((d, idx) => {
        if (d === 0){ NODES[idx]._ex = 0; NODES[idx]._ey = 0; }
        else if (d === 1) ring1.push(idx);
        else ring2.push(idx);
        visibleNodes.add(idx);
      });
      const placeRing = (arr, rad) => {
        arr.sort((a,b) => NODES[a].typ.localeCompare(NODES[b].typ) || NODES[a].id.localeCompare(NODES[b].id));
        arr.forEach((idx, k) => {
          const ang = -Math.PI/2 + 2*Math.PI*k/Math.max(1, arr.length);
          NODES[idx]._ex = Math.cos(ang)*rad;
          NODES[idx]._ey = Math.sin(ang)*rad;
        });
      };
      placeRing(ring1, Math.max(210, ring1.length * 16));
      placeRing(ring2, Math.max(440, ring2.length * 14));
    } else {
      NODES.forEach((n, i) => { if (activeTypes.has(n.typ)) visibleNodes.add(i); });
    }
    if (viewMode === 'table') renderTable();
    updateHud();
    draw();
  }

  function updateHud(){
    const el = document.getElementById('hudStatus');
    el.style.top = viewMode === 'vmodel' ? '50px' : '10px';
    let txt = `Modus: <b>${esc(viewMode)}</b> · Sichtbar: <b>${visibleNodes.size}</b> / ${NODES.length} Knoten`;
    if (traceSet) txt += ` · Analyse (<b>${esc(traceLabel)}</b>): ${traceSet.size}`;
    if (searchHits) txt += ` · Suche „<b>${esc(searchQuery)}</b>“: <b>${searchHits.size}</b>`;
    if (pathStartIdx !== null) txt += ` · Pfad-Start: <b>${esc(NODES[pathStartIdx].label)}</b>`;
    el.innerHTML = txt;
  }

  const stage = document.getElementById('stage');
  const canvas = document.getElementById('canvas');
  const ctx = canvas.getContext('2d');

  function resize(){
    const r = stage.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.floor(r.width * dpr));
    canvas.height = Math.max(1, Math.floor(r.height * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    draw();
  }
  window.addEventListener('resize', resize);

  function worldToScreen(wx, wy){
    const r = stage.getBoundingClientRect();
    return {x: (wx - cam.x)*cam.zoom + r.width/2, y: (wy - cam.y)*cam.zoom + r.height/2};
  }
  function screenToWorld(sx, sy){
    const r = stage.getBoundingClientRect();
    return {x: (sx - r.width/2)/cam.zoom + cam.x, y: (sy - r.height/2)/cam.zoom + cam.y};
  }

  function fitView(){
    if (!visibleNodes.size) return;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    visibleNodes.forEach(i => {
      const p = getPos(NODES[i]);
      if (p.x < minX) minX = p.x; if (p.x > maxX) maxX = p.x;
      if (p.y < minY) minY = p.y; if (p.y > maxY) maxY = p.y;
    });
    if (viewMode === 'vmodel') minY -= 120;
    const r = stage.getBoundingClientRect();
    const w = Math.max(240, maxX - minX + 280);
    const h = Math.max(220, maxY - minY + 240);
    cam.x = (minX + maxX)/2;
    cam.y = (minY + maxY)/2;
    cam.zoom = Math.min(1.5, Math.max(0.08, Math.min(r.width/w, r.height/h) * 0.9));
    draw();
  }

  function draw(){
    if (viewMode === 'table') return;
    const r = stage.getBoundingClientRect();
    const W = r.width, H = r.height;
    const dark = !document.body.classList.contains('light');
    ctx.clearRect(0, 0, W, H);

    if (viewMode === 'vmodel' && VMODEL_LAYERS.length){
      ctx.save();
      VMODEL_LAYERS.forEach((L, idx) => {
        const s0 = worldToScreen(L.cx - L.w/2, 0);
        const s1 = worldToScreen(L.cx + L.w/2, 0);
        const bw = s1.x - s0.x;
        if (s1.x < 0 || s0.x > W) return;
        ctx.fillStyle = idx % 2 === 0
          ? (dark ? 'rgba(30,41,59,0.28)' : 'rgba(226,232,240,0.34)')
          : (dark ? 'rgba(15,23,42,0.12)' : 'rgba(241,245,249,0.25)');
        ctx.fillRect(s0.x, 42, bw, H - 42);
        ctx.strokeStyle = dark ? 'rgba(148,163,184,0.14)' : 'rgba(100,116,139,0.16)';
        ctx.beginPath(); ctx.moveTo(s0.x, 42); ctx.lineTo(s0.x, H); ctx.stroke();
      });
      ctx.restore();
    }

    const focusIdx = hoverIdx !== null ? hoverIdx : selectedIdx;
    const focusNeighbors = new Set();
    if (focusIdx !== null){
      focusNeighbors.add(focusIdx);
      OUT[focusIdx].forEach(e => focusNeighbors.add(e.to));
      IN[focusIdx].forEach(e => focusNeighbors.add(e.from));
    }
    const activeHighlight = traceSet || searchHits;
    const isSearchHL = !traceSet && !!searchHits;

    EDGES.forEach(e => {
      if (!visibleNodes.has(e.s) || !visibleNodes.has(e.t)) return;
      const inHL = activeHighlight && activeHighlight.has(e.s) && activeHighlight.has(e.t);
      const touchHL = activeHighlight && (activeHighlight.has(e.s) || activeHighlight.has(e.t));
      const isFocus = focusIdx !== null && (e.s === focusIdx || e.t === focusIdx);
      if (activeHighlight && !touchHL && !isFocus) return;
      const ps = worldToScreen(...Object.values(getPos(NODES[e.s])));
      const pt = worldToScreen(...Object.values(getPos(NODES[e.t])));
      ctx.beginPath();
      ctx.moveTo(ps.x, ps.y);
      ctx.lineTo(pt.x, pt.y);
      if (inHL){
        ctx.strokeStyle = isSearchHL ? 'rgba(168,85,247,0.85)' : '#f59e0b';
        ctx.lineWidth = 2.0;
      } else if (isFocus){
        ctx.strokeStyle = dark ? 'rgba(96,165,250,0.85)' : 'rgba(37,99,235,0.8)';
        ctx.lineWidth = 1.8;
      } else {
        ctx.strokeStyle = dark ? 'rgba(148,163,184,0.22)' : 'rgba(100,116,139,0.22)';
        ctx.lineWidth = 1.0;
      }
      ctx.stroke();
    });

    const showLabels = cam.zoom >= 0.35 || viewMode === 'ego' || visibleNodes.size <= 70;
    const labelQueue = [];
    visibleNodes.forEach(i => {
      const n = NODES[i];
      const p = worldToScreen(...Object.values(getPos(n)));
      if (p.x < -30 || p.x > W+30 || p.y < -30 || p.y > H+30) return;
      const isHL = activeHighlight && activeHighlight.has(i);
      const baseR = Math.min(15, 5.2 + Math.sqrt(n.deg || 0) * 1.4);
      const rad = Math.max(4.5, baseR * Math.min(1.5, Math.max(0.75, cam.zoom * 1.6))) * (isHL ? 1.3 : 1.0);
      const dimmed = (activeHighlight && !isHL) || (!activeHighlight && focusIdx !== null && !focusNeighbors.has(i));

      ctx.globalAlpha = dimmed ? 0.14 : 1.0;
      ctx.beginPath();
      ctx.arc(p.x, p.y, rad, 0, Math.PI*2);
      ctx.fillStyle = TYP_COLOR[n.typ] || '#64748b';
      ctx.fill();
      if (n.manuell){
        ctx.lineWidth = 2; ctx.strokeStyle = '#fbbf24'; ctx.stroke();
      }
      if (i === selectedIdx || i === hoverIdx || isHL){
        ctx.lineWidth = i === selectedIdx ? 3 : 2.5;
        ctx.strokeStyle = i === selectedIdx ? (dark ? '#ffffff' : '#0f172a') : (isSearchHL ? '#a855f7' : '#f59e0b');
        ctx.stroke();
      }
      ctx.globalAlpha = 1.0;

      const mustLabel = i === selectedIdx || i === hoverIdx;
      const isNbr = focusIdx !== null && focusNeighbors.has(i);
      if (mustLabel || isHL || isNbr || showLabels){
        labelQueue.push({i, n, x: p.x, y: p.y, rad, prio: mustLabel ? 3 : (isHL ? 2 : (isNbr ? 1 : 0)), isHL});
      }
    });

    labelQueue.sort((a, b) => b.prio - a.prio || (b.n.deg || 0) - (a.n.deg || 0));
    const placedBoxes = [];
    ctx.save();
    ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    for (const item of labelQueue){
      const {i, n, x, y, rad, prio, isHL} = item;
      ctx.font = ((i === selectedIdx || isHL) ? 'bold ' : '') + '11px system-ui, sans-serif';
      const txt = n.label.slice(0, 32);
      const tw = ctx.measureText(txt).width;
      const bx = x + rad + 4, by = y - 8, bw = tw + 8, bh = 16;
      if (bx > W - 10 || (viewMode === 'vmodel' && by < 44)) continue;
      if (prio < 3){
        let hit = false;
        for (const b of placedBoxes){
          if (bx < b.x + b.w + 3 && bx + bw + 3 > b.x && by < b.y + b.h + 2 && by + bh + 2 > b.y){ hit = true; break; }
        }
        if (hit) continue;
      }
      placedBoxes.push({x: bx, y: by, w: bw, h: bh});
      ctx.fillStyle = dark ? 'rgba(11,17,32,0.88)' : 'rgba(255,255,255,0.92)';
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(bx, by, bw, bh, 4); else ctx.rect(bx, by, bw, bh);
      ctx.fill();
      ctx.strokeStyle = isHL ? '#f59e0b' : (dark ? 'rgba(51,65,85,0.7)' : 'rgba(203,213,225,0.8)');
      ctx.lineWidth = 0.8; ctx.stroke();
      ctx.fillStyle = dark ? '#f8fafc' : '#0f172a';
      ctx.fillText(txt, bx + 4, y);
    }
    ctx.restore();

    if (viewMode === 'vmodel' && VMODEL_LAYERS.length){
      ctx.save();
      ctx.fillStyle = dark ? 'rgba(17,24,39,0.94)' : 'rgba(248,250,252,0.95)';
      ctx.fillRect(0, 0, W, 42);
      ctx.strokeStyle = dark ? '#334155' : '#cbd5e1';
      ctx.beginPath(); ctx.moveTo(0, 42); ctx.lineTo(W, 42); ctx.stroke();
      ctx.textAlign = 'center';
      VMODEL_LAYERS.forEach(L => {
        const s0 = worldToScreen(L.cx - L.w/2, 0), s1 = worldToScreen(L.cx + L.w/2, 0);
        const bw = s1.x - s0.x, cx = (s0.x + s1.x)/2;
        if (s1.x < 10 || s0.x > W - 10 || bw < 40) return;
        ctx.font = 'bold 12px system-ui, sans-serif';
        ctx.fillStyle = dark ? '#f1f5f9' : '#0f172a';
        ctx.fillText(L.titel1, cx, 16);
        if (bw >= 110){
          ctx.font = '10px system-ui, sans-serif';
          ctx.fillStyle = dark ? '#94a3b8' : '#475569';
          ctx.fillText(L.titel2, cx, 31);
        }
      });
      ctx.restore();
    }
  }

  function nodeAt(sx, sy){
    let best = null, bestD = Infinity;
    visibleNodes.forEach(i => {
      const n = NODES[i], p = worldToScreen(...Object.values(getPos(n)));
      const d = Math.hypot(p.x - sx, p.y - sy);
      if (d <= 14 && d < bestD){ best = i; bestD = d; }
    });
    return best;
  }

  canvas.addEventListener('mousedown', e => {
    const r = canvas.getBoundingClientRect();
    const hit = nodeAt(e.clientX - r.left, e.clientY - r.top);
    moved = false;
    if (hit !== null) dragNode = hit;
    else { panning = true; panStart = {x: e.clientX, y: e.clientY, cx: cam.x, cy: cam.y}; }
    canvas.classList.add('dragging');
  });
  window.addEventListener('mousemove', e => {
    const r = canvas.getBoundingClientRect();
    const sx = e.clientX - r.left, sy = e.clientY - r.top;
    if (dragNode !== null){
      moved = true;
      const w = screenToWorld(sx, sy), n = NODES[dragNode];
      if (viewMode === 'vmodel'){ n.vx = w.x; n.vy = w.y; }
      else if (viewMode === 'ego'){ n._ex = w.x; n._ey = w.y; }
      else { n.cx = w.x; n.cy = w.y; }
      draw();
    } else if (panning){
      moved = true;
      cam.x = panStart.cx - (e.clientX - panStart.x)/cam.zoom;
      cam.y = panStart.cy - (e.clientY - panStart.y)/cam.zoom;
      draw();
    } else {
      const hit = nodeAt(sx, sy);
      if (hit !== hoverIdx){ hoverIdx = hit; canvas.style.cursor = hit !== null ? 'pointer' : 'grab'; draw(); }
    }
  });
  window.addEventListener('mouseup', e => {
    canvas.classList.remove('dragging');
    if (!moved){
      const r = canvas.getBoundingClientRect();
      const hit = nodeAt(e.clientX - r.left, e.clientY - r.top);
      if (hit !== null) selectNode(hit);
    }
    dragNode = null; panning = false;
  });
  canvas.addEventListener('wheel', e => {
    e.preventDefault();
    const r = canvas.getBoundingClientRect();
    const sx = e.clientX - r.left, sy = e.clientY - r.top;
    const before = screenToWorld(sx, sy);
    cam.zoom = Math.min(4.0, Math.max(0.05, cam.zoom * (e.deltaY < 0 ? 1.15 : 1/1.15)));
    const after = screenToWorld(sx, sy);
    cam.x += before.x - after.x; cam.y += before.y - after.y;
    draw();
  }, {passive: false});

  function selectNode(idx, center=false){
    if (pathStartIdx !== null && pathStartIdx !== idx){
      findShortestPath(pathStartIdx, idx);
      pathStartIdx = null;
    }
    selectedIdx = idx;
    const n = NODES[idx];
    if (center){
      const p = getPos(n);
      cam.x = p.x; cam.y = p.y;
      if (cam.zoom < 0.6) cam.zoom = 0.75;
    }
    if (viewMode === 'ego') updateVisible();
    renderDetail(n); updateHud(); draw();
  }

  function renderDetail(n){
    const c = TYP_COLOR[n.typ] || '#64748b';
    let h = `<div>
      <span class="s-tag" style="background:${c}">${esc(n.typ)}</span>
      ${n.manuell ? '<span class="etype" style="color:#fbbf24">manuell</span>' : ''}
      ${n.datum ? `<span class="etype">${esc(n.datum)}</span>` : ''}
      <h2>${esc(n.titel)}</h2>
      <div style="font-size:11.5px;color:var(--muted)">ID: <code>${esc(n.id)}</code> · Grad: ${n.deg}</div>
    </div>`;

    h += `<div class="grp">
      <button onclick="window.__wg.ego(${n._idx},1)">Fokus 1-Hop</button>
      <button onclick="window.__wg.ego(${n._idx},2)">2-Hop</button>
      <button onclick="window.__wg.folgen(${n._idx})">Folgen ↓</button>
      <button onclick="window.__wg.herkunft(${n._idx})">Herkunft ↑</button>
      <button onclick="window.__wg.pathFrom(${n._idx})">Pfad ab hier</button>
      ${INTERACTIVE ? `<button onclick="window.__wg.linkModal(${n._idx})">🔗 Verknüpfen</button>` : ''}
      ${(INTERACTIVE && n.manuell) ? `<button class="warn" onclick="window.__wg.delNode('${esc(n.id)}')">✕ Löschen</button>` : ''}
    </div>`;

    if (n.url){
      h += `<div><a href="${esc(n.url)}" target="_blank" rel="noopener" style="display:inline-block;padding:5px 10px;border-radius:6px;background:#4c1d95;color:#fff;text-decoration:none;font-size:12px">🔌 Live im Platinendesigner öffnen ↗</a></div>`;
    }

    h += `<table class="kv">
      <tr><td>Status</td><td>${esc(n.status || '–')}</td></tr>
      <tr><td>Pfad</td><td><code>${esc(n.pfad || '–')}</code></td></tr>
    </table>`;

    if (n.bild){
      h += `<div><h3>Bildvorschau</h3><a href="${esc(n.bild)}" target="_blank"><img class="preview-img" loading="lazy" src="${esc(n.bild)}" alt="${esc(n.label)}"></a></div>`;
    }

    const wKeys = Object.keys(n.werte || {});
    if (wKeys.length){
      h += `<h3>Kennwerte &amp; Daten (${wKeys.length})</h3><table class="kv">` +
        wKeys.map(k => `<tr><td>${esc(k)}</td><td>${esc(n.werte[k])}</td></tr>`).join('') + `</table>`;
    }
    if (n.auszug){
      h += `<h3>Beschreibung / Auszug</h3><div class="excerpt">${esc(n.auszug)}</div>`;
    }

    const listHtml = (arr, dir) => {
      if (!arr.length) return '<div style="color:var(--muted);font-size:12px">–</div>';
      return '<ul class="edge-list">' + arr.map(e => {
        const ti = dir === 'out' ? e.to : e.from, tn = NODES[ti];
        return `<li><span class="etype">${esc(e.typ)}</span><i class="dot" style="background:${TYP_COLOR[tn.typ]};flex:0 0 auto"></i><a onclick="window.__wg.jump(${ti})">${esc(tn.label)}</a></li>`;
      }).join('') + '</ul>';
    };
    h += `<h3>Ausgehend (${OUT[n._idx].length})</h3>` + listHtml(OUT[n._idx], 'out');
    h += `<h3>Eingehend (${IN[n._idx].length})</h3>` + listHtml(IN[n._idx], 'in');
    document.getElementById('detail').innerHTML = h;
  }

  function traceFolgen(startIdx){
    const seen = new Set([startIdx]), q = [startIdx];
    while (q.length){
      const x = q.shift();
      OUT[x].forEach(e => { if (!seen.has(e.to)){ seen.add(e.to); q.push(e.to); } });
    }
    traceSet = seen; traceLabel = `Folgen ab ${NODES[startIdx].label}`;
    updateHud(); draw();
  }
  function traceHerkunft(startIdx){
    const seen = new Set([startIdx]), q = [startIdx];
    while (q.length){
      const x = q.shift();
      IN[x].forEach(e => { if (!seen.has(e.from)){ seen.add(e.from); q.push(e.from); } });
    }
    traceSet = seen; traceLabel = `Herkunft von ${NODES[startIdx].label}`;
    updateHud(); draw();
  }
  function findShortestPath(a, b){
    const prev = new Map([[a, null]]), q = [a];
    while (q.length){
      const u = q.shift(); if (u === b) break;
      for (const v of [...OUT[u].map(e=>e.to), ...IN[u].map(e=>e.from)]){
        if (!prev.has(v)){ prev.set(v, u); q.push(v); }
      }
    }
    if (!prev.has(b)){ traceSet = new Set([a, b]); traceLabel = 'Kein Pfad'; }
    else {
      const p = new Set(); let cur = b; while (cur !== null){ p.add(cur); cur = prev.get(cur); }
      traceSet = p; traceLabel = `Pfad (${p.size - 1} Schritte)`;
    }
    updateHud(); draw();
  }

  // Modale (Diagnose, Lesehilfe, Knoten anlegen, Kante anlegen)
  const modalBg = document.getElementById('modalBg');
  const modalTitle = document.getElementById('modalTitle');
  const modalBody = document.getElementById('modalBody');
  document.getElementById('modalClose').onclick = () => { modalBg.style.display = 'none'; };
  modalBg.onclick = e => { if (e.target === modalBg) modalBg.style.display = 'none'; };

  function openAddNodeModal(){
    modalTitle.textContent = '＋ Projektwissen erfassen (wissen.json)';
    const typOpts = TYPES.map(([t]) => `<option value="${esc(t)}">${esc(t)}</option>`).join('');
    const nodeOpts = '<option value="">(keine direkte Verknüpfung)</option>' +
      NODES.map(n => `<option value="${esc(n.id)}">[${esc(n.typ)}] ${esc(n.label)}</option>`).join('');
    const edgeOpts = (RAW.edge_type_choices || ['betrifft']).map(e => `<option value="${esc(e)}">${esc(e)}</option>`).join('');
    modalBody.innerHTML = `
      <div class="form-row"><label>Typ</label><select id="m_typ">${typOpts}</select></div>
      <div class="form-row"><label>Titel / Aussage</label><input type="text" id="m_titel" placeholder="z. B. Maximaler Rotor-AD 240 mm wegen Getriebegehäuse"></div>
      <div class="form-row"><label>Status</label><input type="text" id="m_status" value="offen" placeholder="offen / geprüft / verbindlich / verworfen"></div>
      <div class="form-row"><label>Begründung / Details / Quelle</label><textarea id="m_auszug" rows="3" placeholder="Kontext, Belegstelle, Messwert…"></textarea></div>
      <div class="form-row"><label>Direkt verknüpfen mit (optional)</label>
        <div style="display:flex;gap:6px"><select id="m_ltyp">${edgeOpts}</select><select id="m_lto" style="flex:1">${nodeOpts}</select></div>
      </div>
      <div style="display:flex;gap:8px;align-items:center">
        <button class="prim" id="m_save">Speichern</button>
        <span id="m_msg" style="font-size:12px;color:var(--warn)"></span>
      </div>`;
    document.getElementById('m_typ').value = 'Entscheidung';
    document.getElementById('m_save').onclick = async () => {
      const r = await fetch(`/project/${encodeURIComponent(PID)}/wissensgraph/node`, {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({
          typ: document.getElementById('m_typ').value,
          titel: document.getElementById('m_titel').value,
          status: document.getElementById('m_status').value,
          auszug: document.getElementById('m_auszug').value,
          link_typ: document.getElementById('m_ltyp').value,
          link_to: document.getElementById('m_lto').value,
        }),
      });
      const d = await r.json();
      if (!r.ok || !d.ok){ document.getElementById('m_msg').textContent = d.error || 'Fehler'; return; }
      modalBg.style.display = 'none';
      await reloadGraph();
      if (d.node && idxById[d.node.id] !== undefined) selectNode(idxById[d.node.id], true);
    };
    modalBg.style.display = 'flex';
  }

  function openLinkModal(srcIdx){
    const src = NODES[srcIdx];
    modalTitle.textContent = `🔗 Verknüpfen ab: ${src.label}`;
    const edgeOpts = (RAW.edge_type_choices || ['betrifft']).map(e => `<option value="${esc(e)}">${esc(e)}</option>`).join('');
    const nodeOpts = NODES.filter(n => n.id !== src.id).map(n => `<option value="${esc(n.id)}">[${esc(n.typ)}] ${esc(n.label)}</option>`).join('');
    modalBody.innerHTML = `
      <div class="form-row"><label>Beziehung</label><select id="l_typ">${edgeOpts}</select></div>
      <div class="form-row"><label>Zielknoten</label><select id="l_dst">${nodeOpts}</select></div>
      <div style="display:flex;gap:8px;align-items:center">
        <button class="prim" id="l_save">Verknüpfung speichern</button>
        <span id="l_msg" style="font-size:12px;color:var(--warn)"></span>
      </div>`;
    document.getElementById('l_save').onclick = async () => {
      const r = await fetch(`/project/${encodeURIComponent(PID)}/wissensgraph/edge`, {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({source: src.id, target: document.getElementById('l_dst').value, typ: document.getElementById('l_typ').value}),
      });
      const d = await r.json();
      if (!r.ok || !d.ok){ document.getElementById('l_msg').textContent = d.error || 'Fehler'; return; }
      modalBg.style.display = 'none';
      await reloadGraph();
    };
    modalBg.style.display = 'flex';
  }

  window.__wg = {
    jump: idx => { if (!visibleNodes.has(idx)){ activeTypes.add(NODES[idx].typ); renderPills(); updateVisible(); } selectNode(idx, true); },
    ego: (idx, hops) => {
      egoHops = hops; viewMode = 'ego';
      document.querySelectorAll('#modeBtns button').forEach(b => b.classList.toggle('active', b.dataset.mode === 'ego'));
      document.getElementById('tableView').style.display = 'none';
      selectNode(idx, false); fitView();
    },
    folgen: traceFolgen, herkunft: traceHerkunft,
    pathFrom: idx => { pathStartIdx = idx; updateHud(); },
    linkModal: openLinkModal,
    delNode: async nid => {
      if (!confirm(`Manuellen Knoten '${nid}' löschen?`)) return;
      const r = await fetch(`/project/${encodeURIComponent(PID)}/wissensgraph/node/${encodeURIComponent(nid)}`, {method:'DELETE'});
      if (r.ok) await reloadGraph();
    },
  };

  // Suche
  const qInput = document.getElementById('qSearch'), sDrop = document.getElementById('searchDrop');
  function runSearch(openDrop){
    const rawQ = qInput.value.trim(), terms = rawQ.toLowerCase().split(/\s+/).filter(Boolean);
    if (!terms.length){ searchHits = null; searchQuery = ''; searchTopIdx = null; sDrop.style.display = 'none'; updateHud(); draw(); return; }
    const matched = NODES.filter(n => terms.every(t => n._hay.includes(t)));
    searchHits = new Set(matched.map(n => n._idx)); searchQuery = rawQ; searchTopIdx = matched.length ? matched[0]._idx : null;
    if (openDrop){
      sDrop.innerHTML = `<div class="s-head">${matched.length} Treffer</div>` +
        matched.slice(0, 40).map(n => `<div class="s-item" data-i="${n._idx}"><span class="s-tag" style="background:${TYP_COLOR[n.typ]}">${esc(n.typ)}</span><div><b>${esc(n.label)}</b><br><small style="color:var(--muted)">${esc(n.titel.slice(0,70))}</small></div></div>`).join('');
      sDrop.querySelectorAll('.s-item[data-i]').forEach(el => el.onclick = () => {
        sDrop.style.display = 'none'; window.__wg.jump(Number(el.dataset.i));
      });
      sDrop.style.display = 'block';
    }
    if (viewMode === 'table') renderTable();
    updateHud(); draw();
  }
  qInput.addEventListener('input', () => runSearch(true));
  qInput.addEventListener('keydown', e => {
    if (e.key === 'Enter' && searchTopIdx !== null){ sDrop.style.display = 'none'; window.__wg.jump(searchTopIdx); }
    else if (e.key === 'Escape'){ qInput.value = ''; runSearch(false); }
  });
  document.addEventListener('click', e => { if (!sDrop.contains(e.target) && e.target !== qInput) sDrop.style.display = 'none'; });

  // Tabelle
  function renderTable(){
    const tv = document.getElementById('tableView');
    const rows = [...visibleNodes].map(i => NODES[i]);
    tv.innerHTML = `<table><thead><tr><th>Typ</th><th>Label</th><th>Titel</th><th>Status</th><th>Pfad</th><th>Grad</th></tr></thead><tbody>` +
      rows.map(n => `<tr data-i="${n._idx}"><td><span class="s-tag" style="background:${TYP_COLOR[n.typ]}">${esc(n.typ)}</span></td><td><b>${esc(n.label)}</b></td><td>${esc(n.titel.slice(0,90))}</td><td>${esc(n.status)}</td><td><code>${esc(n.pfad)}</code></td><td>${n.deg}</td></tr>`).join('') +
      `</tbody></table>`;
    tv.querySelectorAll('tbody tr').forEach(tr => tr.onclick = () => selectNode(Number(tr.dataset.i), false));
  }

  // Presets & Buttons
  const PRESETS = {
    all: () => TYPES.map(t => t[0]),
    sim: () => ['Eingabe','Werkzeug','Rechnung','Knoten','Ergebnis','Bild','Befund'],
    vmodel: () => ['Auftrag','Anforderung','Norm','Bauteil','Entscheidung','Rechnung','Befund','Ergebnis'],
    ecad: () => ['Bauteil','Eingabe','Norm','Werkzeug','Platine','Skizze','Bild','Rechnung'],
    docs: () => ['Auftrag','Quelle','Annahme','Entscheidung','Bild','Dokument','Ergebnis'],
  };
  document.getElementById('selPreset').onchange = e => {
    activeTypes.clear(); (PRESETS[e.target.value] || PRESETS.all)().forEach(t => activeTypes.add(t));
    renderPills(); updateVisible(); fitView();
  };
  document.querySelectorAll('#modeBtns button').forEach(b => b.onclick = () => {
    viewMode = b.dataset.mode;
    document.querySelectorAll('#modeBtns button').forEach(x => x.classList.toggle('active', x === b));
    document.getElementById('tableView').style.display = viewMode === 'table' ? 'block' : 'none';
    if (viewMode === 'ego' && selectedIdx === null && idxById['BT-MOTOR'] !== undefined) selectedIdx = idxById['BT-MOTOR'];
    updateVisible(); if (viewMode !== 'table') fitView();
  });
  document.getElementById('btnFit').onclick = fitView;
  document.getElementById('btnZoomIn').onclick = () => { cam.zoom = Math.min(4, cam.zoom * 1.3); draw(); };
  document.getElementById('btnZoomOut').onclick = () => { cam.zoom = Math.max(0.05, cam.zoom / 1.3); draw(); };
  document.getElementById('btnAllTypes').onclick = () => { TYPES.forEach(t => activeTypes.add(t[0])); renderPills(); updateVisible(); };
  document.getElementById('btnNoTypes').onclick = () => { activeTypes.clear(); renderPills(); updateVisible(); };
  document.getElementById('btnClearTrace').onclick = () => {
    traceSet = null; traceLabel = ''; pathStartIdx = null; qInput.value = ''; searchHits = null; updateHud(); draw();
  };
  document.getElementById('btnTheme').onclick = e => {
    document.body.classList.toggle('light');
    e.target.textContent = document.body.classList.contains('light') ? 'Dunkelmodus' : 'Hellmodus';
    draw();
  };
  document.getElementById('btnAddNode').onclick = openAddNodeModal;
  document.getElementById('btnReload').onclick = reloadGraph;
  document.getElementById('btnExport').onclick = async () => {
    const r = await fetch(`/project/${encodeURIComponent(PID)}/wissensgraph/export`, {method:'POST'});
    const d = await r.json();
    alert(d.ok ? `Offline-Wissensgraph gespeichert: ${d.path} (${(d.bytes/1024).toFixed(1)} kB)` : ('Fehler: ' + d.error));
  };
  document.getElementById('btnDiag').onclick = () => {
    modalTitle.textContent = 'Graph-Diagnose & Projektlücken';
    const mk = arr => arr && arr.length ? '<ul>' + arr.map(x => `<li>${esc(x)}</li>`).join('') + '</ul>' : '<p style="color:var(--ok)">Keine (0).</p>';
    modalBody.innerHTML =
      `<p><b>Knoten:</b> ${DIAG.knoten_gesamt} · <b>Kanten:</b> ${DIAG.kanten_gesamt}</p>` +
      `<h3>Offene / kritische Befunde (${(DIAG.offene_befunde||[]).length})</h3>${mk(DIAG.offene_befunde)}` +
      `<h3>Noch fehlende Rechen-/Lieferstufen (${(DIAG.fehlende_stufen||[]).length})</h3>${mk(DIAG.fehlende_stufen)}` +
      `<h3>Anforderungen ohne Nachweis (${(DIAG.req_ohne_verif||[]).length})</h3>${mk(DIAG.req_ohne_verif)}` +
      `<h3>Isolierte Knoten (${(DIAG.isolierte||[]).length})</h3>${mk(DIAG.isolierte)}`;
    modalBg.style.display = 'flex';
  };
  document.getElementById('btnHelp').onclick = () => {
    modalTitle.textContent = 'Lesehilfe — Projekt-Wissensgraph';
    modalBody.innerHTML = `
      <p>Dieser Wissensgraph fasst das gesamte E-Maschinen- &amp; Leistungselektronik-Projekt nach dem <b>V-Modell</b> in 5 Spalten zusammen:</p>
      <ul>
        <li><b>1. Ziele &amp; Normen:</b> Auftrag (<code>AUFTRAG.md</code>), Anforderungen und Normen (IEC 60034-1, IEC 60664-1).</li>
        <li><b>2. Wissen &amp; Eingaben:</b> Geometrie/Betrieb (<code>meta.json</code>), Quellen, offene Punkte und eingesetzte Löser.</li>
        <li><b>3. Architektur &amp; Bau:</b> Motor-Baugruppen, Entscheidungen, 3D-Skizzen und verknüpfte Leistungselektronik (<code>platine-designer</code>).</li>
        <li><b>4. Rechnungen &amp; Prüfung:</b> EM, CAD, FEM, Thermik, 3D-Elmer, CLI-Prüfläufe und automatische Sicherheits-/QS-Befunde.</li>
        <li><b>5. Ergebnisse &amp; Doku:</b> Kennwerte, Diagramme/Platinen-Bilder (mit Vorschau) und PDF-Berichte.</li>
      </ul>
      <p>Über <b>＋ Wissen erfassen</b> und <b>🔗 Verknüpfen</b> lassen sich eigene Anforderungen, Annahmen, Entscheidungen oder Befunde dauerhaft in <code>wissen.json</code> ergänzen (gelb umrandet).</p>`;
    modalBg.style.display = 'flex';
  };

  resize();
  loadPayload(RAW, false);
})();
</script>
</body>
</html>
"""
