"""Ablauforientierter Vorgangsknotenplan (VKN nach DIN 69900 / REFA) für E-Maschinen.

Richtet den E-Maschinen-Agenten an einem phasen- und domänenspezifischen VKN aus
(Vorbild: ``antriebsstrang/pm/plan/vkn_detail.html`` & ``vkn_dispatcher.py``):

- **7 Fach-Subagenten-Knoten + Ziel-Gate (S0..S7)** statt eines überfüllten
  Monolith-Kontexts:
  - ``V00-ZIEL``      — System- & Ziel-Agent (Lastenheft, Maschinenart, Fahrzyklus)
  - ``V10-KONZEPT``   — Konzept-Agent (Paarvergleich, Pol-/Nutzahl, Spannungsebene)
  - ``V20-ELMAG``     — Elmag- & Blechpaket-Agent (Statornut, Magnettaschen, 2D-Feld)
  - ``V30-MECH``      — Mechanik- & Rotor-Agent (Fliehkraft-FEM, Welle, CAD)
  - ``V40-THERM``     — Kühlungs- & Thermik-Agent (LPTN, Fahrzyklus, Öl/CFD)
  - ``V50-EM3D``      — 3D-Verifikations-Agent (ElmerFEM 3D-Magnetfeld)
  - ``V60-PLATINE``   — Leistungselektronik-Agent (3-Phasen-B6-Inverter, 3 Platinen)
  - ``V70-QS``        — QS-, Wissensgraph- & Berichts-Agent (Sicherheit, Diagnose, PDF)
- **3 explizite Konvergenzschleifen (``feedback_loops``):**
  ``LOOP-01`` (Mechanik → Elmag/Blechpaket), ``LOOP-02`` (Thermik → Elmag/Blechpaket),
  ``LOOP-03`` (3D-Elmer → Elmag/Blechpaket).
- **Vollautomatischer Auto-Sync:** Liest den echten Projektzustand von der Platte
  (``AUFTRAG.md``, ``meta.json``, ``results.json``, ``ema_grenzen``, ``motor.FCStd``,
  ``charts/platine_*.png``, ``rechnungen/*.txt``) und ermittelt ohne Handpflege
  erledigte, nachgeforderte und startbereite Knoten.
"""

from __future__ import annotations

import copy
import datetime
import json
import os
from typing import Any


ART_INFO: dict[str, dict[str, str]] = {
    "BERECHNEN": {
        "label": "BERECHNEN (FEM / Feld / Thermik / CFD)",
        "color": "#dc2626", "bg": "#2a1215", "badge_bg": "#7f1d1d",
        "light_bg": "#fef2f2", "light_badge": "#fee2e2",
    },
    "AUSLEGEN": {
        "label": "AUSLEGEN (Konzept / Norm / Leistungselektronik)",
        "color": "#d97706", "bg": "#2b1d0e", "badge_bg": "#78350f",
        "light_bg": "#fffbeb", "light_badge": "#fef3c7",
    },
    "DARSTELLEN": {
        "label": "DARSTELLEN (3D-CAD / Zeichnung)",
        "color": "#2563eb", "bg": "#101e36", "badge_bg": "#1e3a8a",
        "light_bg": "#eff6ff", "light_badge": "#dbeafe",
    },
    "GATE_PROZESS": {
        "label": "GATE / PROZESS (Ziel, Freigabe, QS & Bericht)",
        "color": "#7c3aed", "bg": "#1f1235", "badge_bg": "#4c1d95",
        "light_bg": "#f5f3ff", "light_badge": "#ede9fe",
    },
}

STATUS_STYLE: dict[str, tuple[str, str]] = {
    "erledigt":      ("#16a34a", "✓ erledigt"),
    "in_arbeit":     ("#eab308", "⚙ Subagent aktiv"),
    "startbereit":   ("#8b5cf6", "▶ startbereit"),
    "nachgefordert": ("#ef4444", "↺ nachgefordert"),
    "offen":         ("#64748b", "○ wartet"),
    "uebersprungen": ("#475569", "↷ übersprungen"),
}

# Standard-Auslegungsumfang (ohne stundenlanges 3D-Elmer) vs. Komplett
SCOPES: dict[str, set[str]] = {
    "standard": {"V00-ZIEL", "V10-KONZEPT", "V20-ELMAG", "V30-MECH", "V40-THERM", "V60-PLATINE", "V70-QS"},
    "komplett": {"V00-ZIEL", "V10-KONZEPT", "V20-ELMAG", "V30-MECH", "V40-THERM", "V50-EM3D", "V60-PLATINE", "V70-QS"},
    "schnell":  {"V00-ZIEL", "V10-KONZEPT", "V20-ELMAG", "V30-MECH", "V60-PLATINE", "V70-QS"},
}


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read_json(path: str) -> Any:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _read_text(path: str, limit: int = 16000) -> str:
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def _vkn_path(project_dir: str) -> str:
    return os.path.join(project_dir, "vkn.json")


def save_vkn(project_dir: str, vkn: dict[str, Any]) -> str:
    path = _vkn_path(project_dir)
    os.makedirs(project_dir, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(vkn, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def build_default_vkn(project_id: str, project_label: str = "") -> dict[str, Any]:
    """Erzeugt den ablauforientierten Standard-VKN (DIN 69900 / REFA) für ein E-Maschinen-Projekt."""
    knoten: list[dict[str, Any]] = [
        {
            "id": "V00-ZIEL",
            "name": "Systemziele, Maschinenart & Lastfall",
            "aufgabenart": "GATE_PROZESS",
            "ebene": "E0", "stufe": "S0", "spalte": 0,
            "bt_root": "BT-MOTOR",
            "rolle": "System- & Ziel-Subagent",
            "werkzeug": "aufgabe / maschinenart / zyklus",
            "cli_verben": ["aufgabe", "maschinenart", "zyklus", "auftrag", "wissen"],
            "methode": "Prüft Zielwerte, Spannungsebene, Bauraum, Maschinenart & Fahrzyklus; legt AUFTRAG.md fest.",
            "norm": "IEC 60034-1",
            "gate_kriterium": "AUFTRAG.md oder meta.json mit Zielwerten & Maschinenart vorhanden",
            "auto_direkt": False,
            "status": "offen",
            "gate_ergebnis": "",
            "vorgaenger": [],
            "nachfolger": [{"id": "V10-KONZEPT", "info": "Ziele, Spannungsebene, Lastfall"}],
        },
        {
            "id": "V10-KONZEPT",
            "name": "Topologie-, Pol-/Nut- & Werkstoffkonzept",
            "aufgabenart": "AUSLEGEN",
            "ebene": "E1", "stufe": "S1", "spalte": 1,
            "bt_root": "BT-MOTOR",
            "rolle": "Konzept-Subagent",
            "werkzeug": "paarvergleich / screen / umrichter",
            "cli_verben": ["paarvergleich", "screen", "umrichter", "entscheide", "auftrag"],
            "methode": "Vergleicht Maschinenarten, Pol-/Nutzahlen, Magnettopologie & Umrichter-KVA-Grenze.",
            "norm": "IEC 60034-1 / VDE 0530",
            "gate_kriterium": "Grundgeometrie (meta.json) & Konzept-Entscheidung bzw. Paarvergleich vorliegend",
            "auto_direkt": False,
            "status": "offen",
            "gate_ergebnis": "",
            "vorgaenger": [{"id": "V00-ZIEL", "info": "Ziele, Spannungsebene, Lastfall"}],
            "nachfolger": [{"id": "V20-ELMAG", "info": "Bauart, 2p/Q, Werkstoff, V_DC/I_max"}],
        },
        {
            "id": "V20-ELMAG",
            "name": "Elmag, Blechpaket, Magnettaschen & 2D-Feld",
            "aufgabenart": "BERECHNEN",
            "ebene": "E2", "stufe": "S2", "spalte": 2,
            "bt_root": "BT-BLECHPAKET",
            "rolle": "Elmag- & Blechpaket-Subagent",
            "werkzeug": "magnetsuche / zielwert / feldbild",
            "cli_verben": ["magnetsuche", "zielwert", "feldbild", "magnetschluss", "bilddaten", "run"],
            "methode": "Gemeinsame Optimierung von Statornut, Zahn/Joch-Sättigung, Magnettasche, Steg & 2D-Luftspaltfeld.",
            "norm": "IEC 60404-8-4 (NO20/M270)",
            "gate_kriterium": "EM-Ergebnisse (P_max, T_peak, B_gap, Sättigung) gerechnet & Blechpaket-Richtwerte geprüft",
            "auto_direkt": False,
            "status": "offen",
            "gate_ergebnis": "",
            "vorgaenger": [{"id": "V10-KONZEPT", "info": "Bauart, 2p/Q, Werkstoff, V_DC/I_max"}],
            "nachfolger": [
                {"id": "V30-MECH", "info": "Rotor-OD, Magnettaschen, Stegbreite, Drehmoment"},
                {"id": "V40-THERM", "info": "Kupfer-, Eisen- & Magnetverluste, Nutgeometrie"},
                {"id": "V50-EM3D", "info": "2D-Referenz B_gap, Kt, Blechschnitt"},
                {"id": "V60-PLATINE", "info": "V_DC, I_max, f_el, f_sw, Stator-OD"},
            ],
        },
        {
            "id": "V30-MECH",
            "name": "Mechanik, Rotorfestigkeit (FEM), Welle & 3D-CAD",
            "aufgabenart": "BERECHNEN",
            "ebene": "E3", "stufe": "S3", "spalte": 3,
            "bt_root": "BT-ROTOR",
            "rolle": "Mechanik- & Rotor-Subagent",
            "werkzeug": "rotor-check / struktur / welle / cad",
            "cli_verben": ["rotor-check", "welle", "struktur", "topopt", "run", "getriebe"],
            "methode": "Fliehkraft-FEM (CalculiX/Z88), Berstdrehzahl, Welle-Nabe-Pressverband (DIN 7190) & FreeCAD 3D-CAD.",
            "norm": "DIN 7190 / DIN 743 / FKM",
            "gate_kriterium": "SF_FEM >= 1.5, max_safe_rpm >= Ziel, 3D-CAD (motor.FCStd) baubar",
            "auto_direkt": False,
            "status": "offen",
            "gate_ergebnis": "",
            "vorgaenger": [{"id": "V20-ELMAG", "info": "Rotor-OD, Magnettaschen, Stegbreite, Drehmoment"}],
            "nachfolger": [
                {"id": "V40-THERM", "info": "3D-Geometrie, Wellen-/Gehäusemaße"},
                {"id": "V50-EM3D", "info": "Baubare 3D-Geometrie (motor.FCStd)"},
                {"id": "V60-PLATINE", "info": "Stator-Außen-Ø, Paketlänge (Rohranordnung)"},
                {"id": "V70-QS", "info": "SF_FEM, Berstdrehzahl, Wellenverbindung"},
            ],
        },
        {
            "id": "V40-THERM",
            "name": "Kühlung, Thermik-Netzwerk & Fahrzyklus",
            "aufgabenart": "BERECHNEN",
            "ebene": "E3", "stufe": "S4", "spalte": 4,
            "bt_root": "BT-KUEHLUNG",
            "rolle": "Kühlungs- & Thermik-Subagent",
            "werkzeug": "analyse / thermal / oilspray / cfd",
            "cli_verben": ["run", "leistung", "sicherheit", "results"],
            "methode": "6-Knoten-LPTN (stationär/transient), Fahrzyklus-Energiebilanz, optional Spritzöl/OpenFOAM.",
            "norm": "IEC 60034-1 (Wärmeklasse F/H)",
            "gate_kriterium": "T_winding <= Grenzwert & T_magnet <= Magnetklasse (kein therm. Entmagnetisieren)",
            "auto_direkt": False,
            "status": "offen",
            "gate_ergebnis": "",
            "vorgaenger": [
                {"id": "V20-ELMAG", "info": "Kupfer-, Eisen- & Magnetverluste, Nutgeometrie"},
                {"id": "V30-MECH", "info": "3D-Geometrie, Wellen-/Gehäusemaße"},
            ],
            "nachfolger": [
                {"id": "V60-PLATINE", "info": "Kühlkonzept & Umgebungstemperatur"},
                {"id": "V70-QS", "info": "T_Wicklung, T_Magnet, Zyklus-Wirkungsgrad"},
            ],
        },
        {
            "id": "V50-EM3D",
            "name": "3D-EM-Verifikation (ElmerFEM)",
            "aufgabenart": "BERECHNEN",
            "ebene": "E3", "stufe": "S4", "spalte": 4,
            "bt_root": "BT-BLECHPAKET",
            "rolle": "3D-Verifikations-Subagent",
            "werkzeug": "feld3d / ElmerFEM",
            "cli_verben": ["feld3d", "run", "results"],
            "methode": "3D-Magnetostatik/-Harmonik (ElmerFEM) zur Absicherung von Endeffekten, Sättigung & realem Moment.",
            "norm": "IEC 60034-2-1",
            "gate_kriterium": "3D-Elmer-Lauf abgeschlossen & Abweichung zu 2D bewertet",
            "auto_direkt": False,
            "status": "offen",
            "gate_ergebnis": "",
            "vorgaenger": [
                {"id": "V20-ELMAG", "info": "2D-Referenz B_gap, Kt, Blechschnitt"},
                {"id": "V30-MECH", "info": "Baubare 3D-Geometrie (motor.FCStd)"},
            ],
            "nachfolger": [{"id": "V70-QS", "info": "3D-Moment, Endeffekte, Validierung"}],
        },
        {
            "id": "V60-PLATINE",
            "name": "Leistungselektronik (3-Phasen-B6-Inverter)",
            "aufgabenart": "AUSLEGEN",
            "ebene": "E3", "stufe": "S5", "spalte": 5,
            "bt_root": "BT-INVERTER",
            "rolle": "Leistungselektronik-Subagent",
            "werkzeug": "platine-designer (B6 + PCB)",
            "cli_verben": ["platine"],
            "methode": "Baut 3-Platinen-B6-Inverter (P1 HV-ZK, P2 SiC-Brücke U/V/W, P3 STM32-FOC), H/V-Schaltplan & PCB.",
            "norm": "IEC 60664-1 / UN R100 / IPC-2152",
            "gate_kriterium": "Inverter im Platinendesigner gespeichert + 3 Live-Charts (Anordnung, Schaltplan, PCB)",
            "auto_direkt": True,
            "status": "offen",
            "gate_ergebnis": "",
            "vorgaenger": [
                {"id": "V20-ELMAG", "info": "V_DC, I_max, f_el, f_sw, Stator-OD"},
                {"id": "V30-MECH", "info": "Stator-Außen-Ø, Paketlänge (Rohranordnung)"},
                {"id": "V40-THERM", "info": "Kühlkonzept & Umgebungstemperatur"},
            ],
            "nachfolger": [{"id": "V70-QS", "info": "Schaltplan, 3D-Anordnung, HV/LV-Abstand"}],
        },
        {
            "id": "V70-QS",
            "name": "Sicherheits-Gate, Wissensgraph & Auslegungsbericht",
            "aufgabenart": "GATE_PROZESS",
            "ebene": "Gate", "stufe": "S6", "spalte": 6,
            "bt_root": "BT-MOTOR",
            "rolle": "QS-, Wissens- & Berichts-Subagent",
            "werkzeug": "sicherheit / wissen / bericht",
            "cli_verben": ["sicherheit", "wissen", "bericht", "steckbrief"],
            "methode": "Prüft alle ema_grenzen-Kriterien, aktualisiert Wissensgraph & erzeugt Experten-Bericht + QS-Urteil.",
            "norm": "ASPICE / ISO 26262 / IEC 60034",
            "gate_kriterium": "sicherheit geprüft, Wissensgraph exportiert, QS-Befunde dokumentiert",
            "auto_direkt": True,
            "status": "offen",
            "gate_ergebnis": "",
            "vorgaenger": [
                {"id": "V30-MECH", "info": "SF_FEM, Berstdrehzahl, Wellenverbindung"},
                {"id": "V40-THERM", "info": "T_Wicklung, T_Magnet, Zyklus-Wirkungsgrad"},
                {"id": "V50-EM3D", "info": "3D-Moment, Endeffekte, Validierung"},
                {"id": "V60-PLATINE", "info": "Schaltplan, 3D-Anordnung, HV/LV-Abstand"},
            ],
            "nachfolger": [],
        },
    ]

    kanten: list[dict[str, Any]] = []
    for k in knoten:
        for nf in k["nachfolger"]:
            kanten.append({
                "von": k["id"],
                "nach": nf["id"],
                "typ": "EA",
                "info": nf["info"],
                "status": "offen",
                "log": [],
            })

    feedback_loops = [
        {
            "id": "LOOP-01",
            "von": "V30-MECH",
            "nach": "V20-ELMAG",
            "kriterium": "Falls SF_FEM < 1,5, Berstdrehzahl oder Pressverband verletzt: Stegbreite (magBridgeMm), Rotor-OD oder Welle in Elmag/Blechpaket nachregeln",
            "max_iter": 3,
            "iter": 0,
            "aktiv": False,
            "letzter_grund": "",
        },
        {
            "id": "LOOP-02",
            "von": "V40-THERM",
            "nach": "V20-ELMAG",
            "kriterium": "Falls T_Wicklung oder T_Magnet Grenzwert überschreitet: Stromdichte, Nutfläche, Kühlung oder Magnetgüte nachregeln",
            "max_iter": 2,
            "iter": 0,
            "aktiv": False,
            "letzter_grund": "",
        },
        {
            "id": "LOOP-03",
            "von": "V50-EM3D",
            "nach": "V20-ELMAG",
            "kriterium": "Falls 3D-Elmer-Moment > 15 % unter 2D-Soll liegt: Paketlänge oder Windungszahl nachziehen",
            "max_iter": 2,
            "iter": 0,
            "aktiv": False,
            "letzter_grund": "",
        },
    ]

    return {
        "schema_version": 1,
        "meta": {
            "project_id": project_id,
            "project_label": project_label or project_id,
            "titel": f"Vorgangsknotenplan E-Maschine (DIN 69900 / REFA) · {project_label or project_id}",
            "modus": "ablauf",
            "scope": "standard",
            "stand": _now_str(),
            "art_info": ART_INFO,
        },
        "knoten": knoten,
        "kanten": kanten,
        "feedback_loops": feedback_loops,
    }


def load_or_create_vkn(project_dir: str) -> dict[str, Any]:
    project_dir = os.path.abspath(project_dir)
    pid = os.path.basename(project_dir)
    proj = _read_json(os.path.join(project_dir, "project.json")) or {}
    label = str(proj.get("label") or pid)
    data = _read_json(_vkn_path(project_dir))
    if isinstance(data, dict) and data.get("knoten") and data.get("kanten"):
        data.setdefault("meta", {})["project_id"] = pid
        data["meta"]["project_label"] = label
        data["meta"]["art_info"] = ART_INFO
        return data
    vkn = build_default_vkn(pid, label)
    save_vkn(project_dir, vkn)
    return vkn


def evaluate_node_gate(project_dir: str, node_id: str) -> dict[str, Any]:
    """Deterministische Gate-Prüfung gegen die realen Projektdateien auf der Platte.

    Vertraut nie bloßer LLM-Prosa, sondern prüft ``results.json``, ``meta.json``,
    ``ema_grenzen``, ``motor.FCStd``, ``charts/platine_*.png`` und ``rechnungen/*.txt``.
    """
    project_dir = os.path.abspath(project_dir)
    proj = _read_json(os.path.join(project_dir, "project.json")) or {}
    meta = _read_json(os.path.join(project_dir, "meta.json")) or {}
    res = _read_json(os.path.join(project_dir, "results.json")) or {}
    summ = res.get("summary") or {}
    geom = meta.get("geom") or (meta.get("payload") or {}).get("geom") or {}
    auftrag = _read_text(os.path.join(project_dir, "AUFTRAG.md"))
    rech_dir = os.path.join(project_dir, "rechnungen")
    rech_files = sorted(os.listdir(rech_dir)) if os.path.isdir(rech_dir) else []

    sich_kriterien: list[dict[str, Any]] = []
    if res:
        try:
            import ema_sicherheit
            pr = ema_sicherheit.pruefen(res, meta)
            sich_kriterien = [k for k in (pr.get("kriterien") or []) if k.get("ok") is False]
        except Exception:
            sich_kriterien = []

    def _msg(v: Any) -> str:
        if isinstance(v, dict):
            nm = v.get("name") or ""
            tx = v.get("text") or v.get("grund") or ""
            return f"{nm}: {tx}" if nm and tx else str(tx or nm or v)
        return str(v)

    if node_id == "V00-ZIEL":
        has_auftrag = bool(auftrag) and ("_noch nicht festgehalten_" not in auftrag or bool(proj.get("notes")))
        has_geom = bool(geom.get("statorOD") or geom.get("p"))
        if has_auftrag or has_geom:
            return {"passed": True, "done": True, "summary": f"Ziel/Startbasis vorhanden ({geom.get('machineType', 'pmsm').upper()})", "violations": [], "loop_id": None}
        return {"passed": False, "done": False, "summary": "Noch kein Auftrag/Ziel in AUFTRAG.md oder meta.json", "violations": [], "loop_id": None}

    if node_id == "V10-KONZEPT":
        has_pv = any(("paarvergleich" in f or "screen" in f) and f.endswith(".txt") for f in rech_files)
        has_umr = any("umrichter" in f and f.endswith(".txt") for f in rech_files)
        has_ent = "## Entscheidungen" in auftrag and ("V10" in auftrag or "Pol" in auftrag or "Nuten" in auftrag)
        has_basic = bool(geom.get("p") and geom.get("slots") and geom.get("statorOD"))
        if has_pv or has_basic or (has_umr and has_ent):
            p2 = 2 * int(geom.get("p") or 0)
            src_lbl = "Paarvergleich/Screen" if has_pv else ("Umrichter + Entscheidung" if (has_umr and has_ent) else "meta.json")
            geo_txt = f"{p2}p/{geom.get('slots', '?')}N, Ø{geom.get('statorOD', '?')} mm" if has_basic else "in AUFTRAG.md & rechnungen/"
            return {
                "passed": True, "done": True,
                "summary": f"Konzept steht ({src_lbl}): {geo_txt}",
                "violations": [], "loop_id": None,
            }
        return {
            "passed": False, "done": False,
            "summary": "Konzept unvollständig: keine paarvergleich/screen-Ablage in rechnungen/ (mit --projekt aufrufen!) und keine meta.json",
            "violations": [], "loop_id": None,
        }

    if node_id == "V20-ELMAG":
        has_em = bool(res.get("em") or summ.get("P_max_kW") is not None or summ.get("T_peak_max_Nm") is not None)
        if not has_em:
            return {"passed": False, "done": False, "summary": "Noch keine EM-Berechnung (results.json) vorhanden", "violations": [], "loop_id": None}
        p_kw = summ.get("P_max_kW")
        t_nm = summ.get("T_peak_max_Nm")
        bg = summ.get("B_gap_T")
        return {
            "passed": True, "done": True,
            "summary": f"EM gerechnet: P_max={p_kw} kW, T_peak={t_nm} Nm" + (f", B_gap={bg} T" if bg is not None else ""),
            "violations": [], "loop_id": None,
        }

    if node_id == "V30-MECH":
        has_fem = summ.get("safety_factor_fem") is not None or os.path.isdir(os.path.join(project_dir, "eigener_satz"))
        has_cad = os.path.isfile(os.path.join(project_dir, "motor.FCStd")) or os.path.isfile(os.path.join(project_dir, "motor.step"))
        if not has_fem and not has_cad:
            return {"passed": False, "done": False, "summary": "Weder Rotor-FEM noch 3D-CAD gerechnet", "violations": [], "loop_id": None}
        mech_names = {"festigkeit", "drehzahl", "welle", "magnet_steg", "steg", "pressverband", "berst"}
        mech_viol = [
            _msg(v) for v in sich_kriterien
            if (v.get("name") in mech_names)
            or any(k in _msg(v).lower() for k in ("festigkeit", "berst", "welle", "press", "drehzahl", "steg"))
        ]
        sf = summ.get("safety_factor_fem")
        if sf is not None and float(sf) < 1.5 and not mech_viol:
            mech_viol.append(f"Rotor-SF={float(sf):.2f} < 1,50")
        if mech_viol:
            return {
                "passed": False, "done": True,
                "summary": f"Mechanik-Gate verletzt ({len(mech_viol)} Befund/e): {mech_viol[0][:90]}",
                "violations": mech_viol, "loop_id": "LOOP-01",
            }
        return {
            "passed": True, "done": True,
            "summary": f"Mechanik OK: SF_FEM={sf if sf is not None else 'n/a'}, CAD={'da' if has_cad else 'fehlt'}",
            "violations": [], "loop_id": None,
        }

    if node_id == "V40-THERM":
        tw = summ.get("T_winding_C") if summ.get("T_winding_C") is not None else summ.get("T_winding_max_C")
        tm = summ.get("T_magnet_C") if summ.get("T_magnet_C") is not None else summ.get("T_magnet_max_C")
        has_th = bool(res.get("thermal") or tw is not None or tm is not None)
        if not has_th:
            return {"passed": False, "done": False, "summary": "Noch keine Thermik-Rechnung vorhanden", "violations": [], "loop_id": None}
        th_names = {"magnet_dauer", "wicklung_dauer", "entmagnetisierung", "thermik"}
        th_viol = [
            _msg(v) for v in sich_kriterien
            if (v.get("name") in th_names)
            or any(k in _msg(v).lower() for k in ("magnettemperatur", "wicklungstemperatur", "thermik", "dauergrenze"))
        ]
        if th_viol:
            return {
                "passed": False, "done": True,
                "summary": f"Thermik-Gate verletzt ({len(th_viol)}): {th_viol[0][:90]}",
                "violations": th_viol, "loop_id": "LOOP-02",
            }
        tw_s = f"{float(tw):.1f} °C" if tw is not None else "n/a"
        tm_s = f"{float(tm):.1f} °C" if tm is not None else "n/a"
        return {
            "passed": True, "done": True,
            "summary": f"Thermik OK: T_Wicklung={tw_s}, T_Magnet={tm_s}",
            "violations": [], "loop_id": None,
        }

    if node_id == "V50-EM3D":
        has_3d = bool(res.get("em3d") or os.path.isdir(os.path.join(project_dir, "em3d")))
        if not has_3d:
            return {"passed": False, "done": False, "summary": "3D-Elmer noch nicht gerechnet (optional im Standard-Scope)", "violations": [], "loop_id": None}
        return {"passed": True, "done": True, "summary": "3D-Elmer-Feld gerechnet", "violations": [], "loop_id": None}

    if node_id == "V60-PLATINE":
        has_inv = any(ev.get("action") == "inverter_ecad" for ev in (proj.get("evolution") or []))
        has_sch = os.path.isfile(os.path.join(project_dir, "charts", "platine_schaltplan.png"))
        has_arr = os.path.isfile(os.path.join(project_dir, "charts", "platine_anordnung.png"))
        if has_inv and (has_sch or has_arr):
            inv_ref = next((ev.get("ref") for ev in reversed(proj.get("evolution") or []) if ev.get("action") == "inverter_ecad"), "")
            return {
                "passed": True, "done": True,
                "summary": f"Leistungselektronik '{inv_ref}' gebaut + Live-Grafiken im Projekt",
                "violations": [], "loop_id": None,
            }
        return {"passed": False, "done": False, "summary": "Noch keine Leistungselektronik im Platinendesigner gebaut", "violations": [], "loop_id": None}

    if node_id == "V70-QS":
        has_sich = any("sicherheit" in f and f.endswith(".txt") for f in rech_files)
        has_wg = os.path.isfile(os.path.join(project_dir, "wissensgraph.html"))
        has_pdf = any(f.lower().endswith(".pdf") for f in os.listdir(project_dir))
        if not (has_sich and has_wg):
            return {"passed": False, "done": False, "summary": "Sicherheits-Ablage oder Wissensgraph-Export noch offen", "violations": [], "loop_id": None}
        hart = [v for v in sich_kriterien if v.get("schwere") == "verletzt"]
        hinw = [v for v in sich_kriterien if v.get("schwere") != "verletzt"]
        if hart:
            namen = ", ".join(str(v.get("name") or "?") for v in hart)
            return {
                "passed": False, "done": True,
                "summary": f"QS-Gate offen: {len(hart)} Sicherheitskriterien verletzt ({namen})",
                "violations": [_msg(v) for v in sich_kriterien], "loop_id": None,
            }
        hinw_s = f" ({len(hinw)} Hinweise)" if hinw else ""
        return {
            "passed": True, "done": True,
            "summary": f"Sicherheit bestanden{hinw_s}, Wissensgraph exportiert" + (", PDF-Bericht da" if has_pdf else ""),
            "violations": [_msg(v) for v in hinw], "loop_id": None,
        }

    return {"passed": False, "done": False, "summary": "Unbekannter Knoten", "violations": [], "loop_id": None}


def sync_from_project(
    project_dir: str,
    vkn: dict[str, Any] | None = None,
    *,
    scope: str | None = None,
    active_node: str | None = None,
    save: bool = True,
) -> dict[str, Any]:
    """Synchronisiert den VKN vollautomatisch mit dem echten Projektzustand auf der Platte."""
    project_dir = os.path.abspath(project_dir)
    if vkn is None:
        vkn = load_or_create_vkn(project_dir)
    else:
        vkn = copy.deepcopy(vkn)

    sc_name = scope or vkn.get("meta", {}).get("scope") or "standard"
    if sc_name not in SCOPES:
        sc_name = "standard"
    active_ids = SCOPES[sc_name]
    vkn["meta"]["scope"] = sc_name
    vkn["meta"]["stand"] = _now_str()

    kmap = {k["id"]: k for k in vkn["knoten"]}
    loop_by_id = {lp["id"]: lp for lp in vkn.get("feedback_loops", [])}

    # 1) Deterministische Gate-Bewertung jedes Knotens
    gates: dict[str, dict[str, Any]] = {}
    for k in vkn["knoten"]:
        kid = k["id"]
        if kid not in active_ids:
            k["status"] = "uebersprungen"
            k["gate_ergebnis"] = f"Nicht im Scope '{sc_name}'"
            gates[kid] = {"passed": True, "done": True, "summary": k["gate_ergebnis"], "violations": [], "loop_id": None}
            continue
        g = evaluate_node_gate(project_dir, kid)
        gates[kid] = g
        k["gate_ergebnis"] = g["summary"]
        if kid == active_node:
            k["status"] = "in_arbeit"
        elif g["passed"] and g["done"]:
            # Falls ein Loop diesen Knoten ausdrücklich auf nachgefordert gesetzt hat, beibehalten
            if k.get("status") != "nachgefordert":
                k["status"] = "erledigt"
        elif g["done"] and not g["passed"]:
            k["status"] = "nachgefordert"
            if g.get("loop_id") and g["loop_id"] in loop_by_id:
                lp = loop_by_id[g["loop_id"]]
                lp["aktiv"] = True
                lp["letzter_grund"] = "; ".join(g["violations"])[:300]
        else:
            # Veraltetes 'in_arbeit' eines beendeten Laufs nie einfrieren!
            if k.get("status") != "nachgefordert":
                k["status"] = "offen"

    # 2) Kantenstatus aus Quellknoten ableiten (ohne manuelle Nachforderungen zu löschen)
    for e in vkn["kanten"]:
        src = kmap.get(e["von"])
        if not src:
            continue
        if e.get("status") == "nachgefordert":
            continue
        if src["status"] in ("erledigt", "uebersprungen"):
            if e.get("status") != "geprueft":
                e["status"] = "uebergeben"
        else:
            e["status"] = "offen"

    # 3) Startbereite Knoten ermitteln (alle Vorgänger erledigt/uebersprungen oder Kante uebergeben/geprueft)
    in_edges: dict[str, list[dict[str, Any]]] = {k["id"]: [] for k in vkn["knoten"]}
    for e in vkn["kanten"]:
        if e["nach"] in in_edges:
            in_edges[e["nach"]].append(e)

    for k in vkn["knoten"]:
        kid = k["id"]
        if k["status"] in ("erledigt", "uebersprungen", "in_arbeit", "nachgefordert"):
            continue
        req_edges = [e for e in in_edges[kid] if e["von"] in active_ids]
        if all(kmap[e["von"]]["status"] in ("erledigt", "uebersprungen") for e in req_edges):
            k["status"] = "startbereit"
        else:
            k["status"] = "offen"

    # Zusammenfassung in meta
    counts = {}
    for k in vkn["knoten"]:
        counts[k["status"]] = counts.get(k["status"], 0) + 1
    vkn["meta"]["status_counts"] = counts
    vkn["meta"]["anzahl_knoten"] = len(vkn["knoten"])
    vkn["meta"]["anzahl_kanten"] = len(vkn["kanten"])

    if save:
        save_vkn(project_dir, vkn)
    return vkn


def next_ready_nodes(vkn: dict[str, Any]) -> list[dict[str, Any]]:
    """Liefert den nächsten abzuarbeitenden Knoten: erst offene Feedback-Loops, dann startbereit."""
    kmap = {k["id"]: k for k in vkn["knoten"]}
    # Aktiver Feedback-Loop mit verbleibenden Iterationen hat Vorrang
    for lp in vkn.get("feedback_loops", []):
        if lp.get("aktiv") and int(lp.get("iter", 0)) < int(lp.get("max_iter", 2)):
            tgt = kmap.get(lp["nach"])
            if tgt and tgt["status"] in ("nachgefordert", "startbereit", "erledigt"):
                return [tgt]
    ready = [k for k in vkn["knoten"] if k["status"] in ("nachgefordert", "startbereit")]
    ready.sort(key=lambda k: (0 if k["status"] == "nachgefordert" else 1, k.get("spalte", 99), k["id"]))
    return ready


def update_edge_status(
    project_dir: str,
    *,
    von: str,
    nach: str,
    aktion: str,
    notiz: str = "",
) -> dict[str, Any]:
    """Schaltet eine VKN-Kante explizit um (pruefe | nachfordern | uebergeben)."""
    mapping = {"pruefe": "geprueft", "nachfordern": "nachgefordert", "uebergeben": "uebergeben"}
    if aktion not in mapping:
        raise ValueError(f"Unbekannte Aktion '{aktion}'. Erlaubt: {', '.join(mapping)}")
    vkn = load_or_create_vkn(project_dir)
    hit = None
    for e in vkn["kanten"]:
        if e["von"] == von and e["nach"] == nach:
            hit = e
            break
    if not hit:
        raise ValueError(f"Kante {von} -> {nach} nicht gefunden.")
    hit["status"] = mapping[aktion]
    hit.setdefault("log", []).append({"zeit": _now_str(), "aktion": aktion, "notiz": notiz})
    if aktion == "nachfordern":
        for k in vkn["knoten"]:
            if k["id"] == von:
                k["status"] = "nachgefordert"
    return sync_from_project(project_dir, vkn, save=True)


def build_subagent_brief(
    project_dir: str,
    vkn: dict[str, Any],
    node_id: str,
    *,
    user_goal: str = "",
    gate_feedback: str = "",
) -> dict[str, str]:
    """Erzeugt den engen, kontextsparenden Fach-Auftrag (System-Prompt + Task-Prompt)
    für genau einen VKN-Subagenten — nach dem Muster von ``vkn_dispatcher.py auftrag``."""
    project_dir = os.path.abspath(project_dir)
    pid = os.path.basename(project_dir)
    kmap = {k["id"]: k for k in vkn["knoten"]}
    if node_id not in kmap:
        raise ValueError(f"Knoten '{node_id}' nicht im VKN.")
    k = kmap[node_id]

    meta = _read_json(os.path.join(project_dir, "meta.json")) or {}
    res = _read_json(os.path.join(project_dir, "results.json")) or {}
    summ = res.get("summary") or {}
    geom = meta.get("geom") or (meta.get("payload") or {}).get("geom") or {}
    auftrag_txt = _read_text(os.path.join(project_dir, "AUFTRAG.md"), 2800)

    # Aktive Feedback-Nachforderungen an diesen Knoten
    loop_notes = [
        f"- [{lp['id']}] Nachforderung von {lp['von']} (Runde {lp.get('iter', 0) + 1}/{lp.get('max_iter', 2)}): "
        f"{lp.get('letzter_grund') or lp.get('kriterium')}"
        for lp in vkn.get("feedback_loops", [])
        if lp.get("nach") == node_id and lp.get("aktiv")
    ]

    vorgaenger_lines = [
        f"- {v['id']} ({kmap[v['id']]['status']}): {v['info']} — {kmap[v['id']].get('gate_ergebnis', '')}"
        for v in k.get("vorgaenger", []) if v["id"] in kmap
    ]
    nachfolger_lines = [
        f"- {nf['id']} ({kmap[nf['id']]['rolle']}): {nf['info']}"
        for nf in k.get("nachfolger", []) if nf["id"] in kmap
    ]

    # Konkrete, direkt ausfuehrbare CLI-Rezepte je Rolle (verhindert --set-Tippfehler & /tmp-Ablagen)
    role_recipes: dict[str, str] = {
        "V00-ZIEL": (
            f"1. `python3 cae_cli.py aufgabe \"<Kurzbeschreibung>\"`\n"
            f"2. `python3 cae_cli.py auftrag --projekt {pid} --ergaenzen \"Ziel & Randbedingungen: ...\"`"
        ),
        "V10-KONZEPT": (
            f"WICHTIG: IMMER `--projekt {pid}` uebergeben (NICHT nach /tmp umleiten — das Gate prueft `{pid}/rechnungen/`!).\n"
            f"1. `python3 cae_cli.py paarvergleich --frisch --projekt {pid} --set statorOD=240 --set axialLen=150 --set cooling=water --set inverterVdc=800 --set inverterImax=400 --n_max 12000`\n"
            f"2. `python3 cae_cli.py screen --frisch --projekt {pid} --set statorOD=240 --set axialLen=150 --set inverterVdc=800 --set inverterImax=400 --n_max 12000`\n"
            f"3. `python3 cae_cli.py umrichter --frisch --projekt {pid} --set p=6 --set slots=36 --set statorOD=240 --set axialLen=150 --set inverterVdc=800 --set inverterImax=400`\n"
            f"4. Entscheidung in `AUFTRAG.md` eintragen: `python3 cae_cli.py auftrag --projekt {pid} --ergaenzen \"V10-KONZEPT: ...\"`"
        ),
        "V20-ELMAG": (
            f"WICHTIG: Nutze `--projekt {pid}` bei `run analyse`, damit `meta.json`, `results.json`, `motor.FCStd` und alle Charts/Bilder direkt in `{pid}` landen!\n"
            f"Gueltige `--set`-Schluessel: `p`, `slots`, `magShape` (v|i|spm|delta|doppel_v), `statorOD`, `statorID`, `rotorOD`, `shaftD`, `axialLen`, `slotDepth`, `magWidth`, `magThick`, `magBridgeMm`, `conductorsPerSlot`, `turnsPerSlot`, `cooling` (water|air|oil), `magnet` (ndfeb_n35|ndfeb_n42|ndfeb_n50|ndfeb_n42sh|ndfeb_n42uh|ndfeb_n35eh|ferrite), `inverterVdc`, `inverterImax`, `umrichterBezug=wicklung`, `geom.windingHeadFlare=0`, `rpm_to`.\n"
            f"Hinweis: Bei hoher Drehzahl/Temp `ndfeb_n42sh` (150 C), `ndfeb_n42uh` (180 C) oder `ndfeb_n35eh` (200 C) statt `ndfeb_n42` (80 C) — oder `ferrite` (250 C, guenstig) — und Bruchloch/Schraegung gegen Rastmoment sowie ausreichend Statorjoch gegen Saettigung pruefen.\n"
            f"1. Schnelle Vollanalyse inkl. EM, CAD, FEM, Thermik & allen Diagrammen direkt ins Projekt:\n"
            f"   `python3 cae_cli.py run analyse --frisch --projekt {pid} --guete schnell --wait --set ...`\n"
            f"   (oder `--from-project {pid} --projekt {pid}` falls `meta.json` schon da ist!)\n"
            f"2. Zusaetzlich hochaufloesende Magnetfeldlinien-Bilder erzeugen:\n"
            f"   `python3 cae_cli.py feldbild --from-project {pid} --projekt {pid} --ansicht linien,pol --n 360`\n"
            f"3. Magnetschluss pruefen: `python3 cae_cli.py magnetschluss --from-project {pid}`\n"
            f"4. Ergebnis in `AUFTRAG.md` festhalten."
        ),
        "V30-MECH": (
            f"1. Pruefe Rotor-Festigkeit & Welle: `python3 cae_cli.py rotor-check --from-project {pid}` und `python3 cae_cli.py welle --from-project {pid}`\n"
            f"2. Falls `motor.FCStd` fehlt: `python3 cae_cli.py run cad --from-project {pid} --projekt {pid} --wait`\n"
            f"3. Falls `safety_factor_fem` fehlt: `python3 cae_cli.py struktur --from-project {pid} --solver ccx`\n"
            f"4. Befund & SF_FEM in `AUFTRAG.md` dokumentieren."
        ),
        "V40-THERM": (
            f"1. Lies die Thermik-Kennwerte: `python3 cae_cli.py results summary --project {pid}` und `python3 cae_cli.py leistung --from-project {pid}`\n"
            f"2. Falls Thermik noch fehlt, starte `python3 cae_cli.py run analyse --from-project {pid} --projekt {pid} --guete schnell --wait`\n"
            f"3. Pruefe `T_winding_C` & `T_magnet_C` gegen die Isolations-/Magnetklasse und dokumentiere das Ergebnis."
        ),
        "V50-EM3D": (
            f"1. 3D-Elmer-Feldlauf direkt ins Projekt: `python3 cae_cli.py run em3d --from-project {pid} --projekt {pid} --wait`\n"
            f"2. Vergleich 3D vs. 2D in `AUFTRAG.md` festhalten."
        ),
    }

    sys_prompt = (
        f"Du bist der spezialisierte **{k['rolle']}** im VKN-Knoten `{k['id']}` ({k['name']}) "
        f"fuer das E-Maschinen-Projekt `{pid}`.\n"
        f"Arbeitsregeln:\n"
        f"1. Fuehre alle Befehle unter `cd cae_orchestrator && python3 cae_cli.py ...` aus "
        f"(Kern-Verben: {', '.join(k.get('cli_verben') or [])}).\n"
        f"2. Uebergib IMMER `--projekt {pid}` (bzw. `--from-project {pid}`), damit alle Dateien, "
        f"Rechnungen und Bilder direkt im Projekt `{pid}` landen — NIEMALS nur in `/tmp`.\n"
        f"3. Aendere NIEMALS Physikmodule unter `cae_orchestrator/ema_*.py` und erfinde keine Zahlen.\n"
        f"4. Arbeite zuegig (max. 4-6 Werkzeugaufrufe), pruefe dein Abnahmekriterium ({k['gate_kriterium']}) "
        f"und schliesse mit einer kompakten Uebergabe-Zusammenfassung."
    )

    kpi_compact = {
        key: summ.get(key)
        for key in ("P_max_kW", "P_cont_max_kW", "T_peak_max_Nm", "B_gap_T", "Kt_Nm_per_A",
                    "vollast_eta", "safety_factor_fem", "fem_sigma_vm_MPa", "max_safe_rpm",
                    "T_winding_C", "T_magnet_C", "saettigung_pct")
        if summ.get(key) is not None
    }
    geom_compact = {
        key: geom.get(key)
        for key in ("machineType", "p", "slots", "statorOD", "statorID", "rotorOD",
                    "shaftD", "axialLen", "slotDepth", "magWidth", "magThick",
                    "magBridgeMm", "conductorsPerSlot", "cooling", "magnet",
                    "inverterVdc", "inverterImax", "rpm_to")
        if geom.get(key) is not None
    }

    task_parts = [
        f"# VKN-Auftrag {k['id']} — {k['name']} ({k['rolle']})",
        f"- **Projekt:** `{pid}` (`{project_dir}`)",
        f"- **Methode / Fokus:** {k['methode']}",
        f"- **Norm / Richtlinie:** {k.get('norm') or '–'}",
        f"- **Abnahme-Gate:** {k['gate_kriterium']}",
    ]
    if user_goal:
        task_parts.append(f"- **Nutzer-Zielvorgabe:** {user_goal}")
    if gate_feedback:
        task_parts.append(f"\n## NACHBESSERUNG (vorheriger Gate-Befund — zwingend beheben!)\n{gate_feedback}")
    if loop_notes:
        task_parts.append("\n## AKTIVE RÜCKKOPPLUNG / NACHFORDERUNG (höchste Priorität!)\n" + "\n".join(loop_notes))
    if role_recipes.get(node_id):
        task_parts.append("\n## Empfohlener CLI-Ablauf für deine Rolle\n" + role_recipes[node_id])
    if vorgaenger_lines:
        task_parts.append("\n## Eingänge (Vorgänger-Knoten)\n" + "\n".join(vorgaenger_lines))
    if nachfolger_lines:
        task_parts.append("\n## Was du an Nachfolger übergibst\n" + "\n".join(nachfolger_lines))
    if geom_compact:
        task_parts.append("\n## Aktuelle Geometrie (meta.json)\n```json\n" + json.dumps(geom_compact, ensure_ascii=False) + "\n```")
    if kpi_compact:
        task_parts.append("\n## Aktuelle Kennwerte (results.json)\n```json\n" + json.dumps(kpi_compact, ensure_ascii=False) + "\n```")
    if auftrag_txt:
        task_parts.append("\n## Auszug AUFTRAG.md\n" + auftrag_txt[:1600])

    return {
        "node_id": k["id"],
        "rolle": k["rolle"],
        "system_prompt": sys_prompt,
        "task_prompt": "\n".join(task_parts),
    }


def render_vkn_status_png(vkn: dict[str, Any], out_path: str) -> str:
    """Rendert den aktuellen VKN-Fortschritt (REFA-Kästchen + Feedback-Loops) atomar als PNG
    für das rechte Agenten-Lauffenster (<projekt>/charts/vkn_status.png)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

    knoten = vkn.get("knoten") or []
    kanten = vkn.get("kanten") or []
    loops = vkn.get("feedback_loops") or []

    by_col: dict[int, list[dict]] = {}
    for k in knoten:
        by_col.setdefault(int(k.get("spalte", 0)), []).append(k)
    cols = sorted(by_col.keys())
    bw, bh = 2.95, 1.32
    gx, gy = 0.65, 0.42
    pos: dict[str, tuple[float, float]] = {}
    max_rows = max((len(by_col[c]) for c in cols), default=1)
    total_h = max_rows * bh + (max_rows - 1) * gy

    for ci, c in enumerate(cols):
        arr = by_col[c]
        ch = len(arr) * bh + (len(arr) - 1) * gy
        y0 = (total_h - ch) / 2.0
        for ri, k in enumerate(arr):
            pos[k["id"]] = (ci * (bw + gx), y0 + ri * (bh + gy))

    fig, ax = plt.subplots(figsize=(15.5, 5.8), dpi=135)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#f8fafc")

    # Vorwärtskanten
    for e in kanten:
        if e["von"] not in pos or e["nach"] not in pos:
            continue
        x1, y1 = pos[e["von"]]
        x2, y2 = pos[e["nach"]]
        ec = "#16a34a" if e.get("status") in ("uebergeben", "geprueft") else (
            "#dc2626" if e.get("status") == "nachgefordert" else "#94a3b8"
        )
        lw = 1.7 if e.get("status") in ("uebergeben", "geprueft", "nachgefordert") else 0.9
        ax.add_patch(FancyArrowPatch(
            (x1 + bw, y1 + bh / 2), (x2, y2 + bh / 2),
            connectionstyle="arc3,rad=0.05", arrowstyle="-|>",
            mutation_scale=11, color=ec, lw=lw, alpha=0.82, zorder=2,
        ))

    # Feedback-Loops: saubere orthogonale Rückkanäle unterhalb aller Knoten (keine Überschneidung!)
    min_box_y = min((p[1] for p in pos.values()), default=0.0)
    for idx, lp in enumerate(loops):
        if lp["von"] not in pos or lp["nach"] not in pos:
            continue
        x1, y1 = pos[lp["von"]]
        x2, y2 = pos[lp["nach"]]
        col = "#dc2626" if lp.get("aktiv") else "#d97706"
        lw = 2.0 if lp.get("aktiv") else 1.25
        y_chan = min_box_y - 0.45 - idx * 0.42
        sx, tx = x1 + bw * 0.5, x2 + bw * 0.5 + (idx - 1) * 0.18
        ax.plot([sx, sx, tx], [y1, y_chan, y_chan], color=col, lw=lw, ls="--", alpha=0.88, zorder=2)
        ax.add_patch(FancyArrowPatch(
            (tx, y_chan), (tx, y2),
            arrowstyle="-|>", mutation_scale=12, color=col, lw=lw, ls="--", alpha=0.9, zorder=3,
        ))
        mx = (sx + tx) / 2.0
        lbl = f"{lp['id']}: {lp['von']} → {lp['nach']} ({lp.get('iter', 0)}/{lp.get('max_iter', 2)})"
        ax.text(mx, y_chan, lbl, ha="center", va="center", fontsize=7.6, fontweight="bold",
                color=col, bbox={"boxstyle": "round,pad=0.2", "facecolor": "#fff7ed", "edgecolor": col, "lw": 0.9}, zorder=6)

    short_status = {
        "erledigt": "✓ fertig",
        "in_arbeit": "⚙ aktiv",
        "startbereit": "▶ bereit",
        "nachgefordert": "↺ Loop",
        "offen": "○ offen",
        "uebersprungen": "↷ skip",
    }

    # REFA-Knoten
    for k in knoten:
        x, y = pos[k["id"]]
        st = k.get("status", "offen")
        scol, _ = STATUS_STYLE.get(st, ("#64748b", st))
        slbl = short_status.get(st, st)
        ai = ART_INFO.get(k.get("aufgabenart", "GATE_PROZESS"), ART_INFO["GATE_PROZESS"])
        face = "#fefce8" if st == "in_arbeit" else ("#f0fdf4" if st == "erledigt" else (
            "#fef2f2" if st == "nachgefordert" else ("#f5f3ff" if st == "startbereit" else "#ffffff")
        ))
        ax.add_patch(FancyBboxPatch(
            (x, y), bw, bh, boxstyle="round,pad=0.05",
            facecolor=face, edgecolor=scol, lw=2.3 if st in ("in_arbeit", "nachgefordert") else 1.5, zorder=4,
        ))
        ax.add_patch(FancyBboxPatch(
            (x, y + bh - 0.34), bw, 0.34, boxstyle="round,pad=0.04",
            facecolor=ai["light_badge"], edgecolor=scol, lw=0.7, zorder=5,
        ))
        ax.text(x + 0.08, y + bh - 0.17, f"{k['id']} · {k['stufe']}", ha="left", va="center",
                fontsize=7.6, fontweight="bold", color=ai["color"], zorder=6)
        ax.text(x + bw - 0.08, y + bh - 0.17, slbl, ha="right", va="center",
                fontsize=7.4, fontweight="bold", color=scol, zorder=6)
        nm = k["name"] if len(k["name"]) <= 27 else k["name"][:25] + "…"
        ax.text(x + 0.09, y + bh - 0.62, nm, ha="left", va="center",
                fontsize=7.6, fontweight="bold", color="#0f172a", zorder=6)
        gate_s = str(k.get("gate_ergebnis") or "")
        if len(gate_s) > 31:
            gate_s = gate_s[:29] + "…"
        ax.text(x + 0.09, y + 0.44, gate_s, ha="left", va="center",
                fontsize=6.4, color="#475569", zorder=6)
        ax.text(x + 0.09, y + 0.18, k["rolle"][:31], ha="left", va="center",
                fontsize=6.7, fontweight="bold", color="#1e293b", zorder=6)

    max_x = len(cols) * (bw + gx)
    ax.set_xlim(-0.35, max_x - 0.2)
    ax.set_ylim(min_box_y - 0.55 - len(loops) * 0.42, total_h + 0.35)
    ax.axis("off")
    meta = vkn.get("meta") or {}
    sc = meta.get("status_counts") or {}
    ax.set_title(
        f"Vorgangsknotenplan (VKN) · {meta.get('project_id', '')} · Scope: {meta.get('scope', 'standard')} — "
        f"Erledigt: {sc.get('erledigt', 0)} · Aktiv: {sc.get('in_arbeit', 0)} · "
        f"Startbereit: {sc.get('startbereit', 0)} · Nachgefordert: {sc.get('nachgefordert', 0)}",
        fontsize=10.8, fontweight="bold", color="#0f172a", pad=8,
    )
    fig.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = f"{out_path}.tmp.{os.getpid()}.png"
    try:
        fig.savefig(tmp, dpi=135, bbox_inches="tight", facecolor="#ffffff")
        os.replace(tmp, out_path)
    finally:
        plt.close(fig)
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return out_path


def render_html(vkn: dict[str, Any], *, interactive: bool = True) -> str:
    """Rendert den interaktiven HTML5-SVG-VKN mit Live-Autopilot-Steuerung und rechtem Subagenten-Lauffenster."""
    embedded = json.dumps(vkn, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    title = vkn.get("meta", {}).get("titel") or "Vorgangsknotenplan E-Maschine"
    html = _HTML_TEMPLATE.replace("__TITLE__", title)
    html = html.replace("__INTERACTIVE__", "true" if interactive else "false")
    html = html.replace("__DATA__", embedded)
    return html


def export_html(project_dir: str) -> str:
    vkn = sync_from_project(project_dir, save=True)
    out = os.path.join(project_dir, "vkn_plan.html")
    tmp = f"{out}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(render_html(vkn, interactive=False))
    os.replace(tmp, out)
    return out


# ═══════════════════════════════════════════════════════════════════════════
# Interaktiver HTML5-SVG-VKN + Live-Autopilot-Cockpit
# ═══════════════════════════════════════════════════════════════════════════

_HTML_TEMPLATE = r"""<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{
  --bg:#0b1120;--panel:#111827;--panel2:#1e293b;--border:#334155;--text:#f1f5f9;--muted:#94a3b8;
  --accent:#60a5fa;--ok:#4ade80;--warn:#facc15;--err:#f87171;--vio:#a78bfa;
}
body.light{
  --bg:#f1f5f9;--panel:#ffffff;--panel2:#f8fafc;--border:#cbd5e1;--text:#0f172a;--muted:#475569;
  --accent:#2563eb;--ok:#16a34a;--warn:#ca8a04;--err:#dc2626;--vio:#7c3aed;
}
*{box-sizing:border-box}
body{margin:0;font:13px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--text);display:flex;flex-direction:column;height:100vh;overflow:hidden}
header{background:var(--panel);padding:8px 14px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;border-bottom:1px solid var(--border)}
header h1{font-size:15px;margin:0;font-weight:700}
header .sub{font-size:11.5px;color:var(--muted)}
.toolbar{background:var(--panel);padding:7px 14px;border-bottom:1px solid var(--border);display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.grp{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.sep{width:1px;height:20px;background:var(--border)}
select,input[type="text"],button.btn{padding:4px 9px;border:1px solid var(--border);border-radius:6px;font:inherit;font-size:12px;background:var(--panel2);color:var(--text)}
button.btn{cursor:pointer;font-weight:600;transition:.12s}
button.btn:hover{border-color:var(--accent)}
button.btn.go{background:#15803d;border-color:#16a34a;color:#fff}
button.btn.go:hover{background:#16a34a}
button.btn.stop{background:#991b1b;border-color:#dc2626;color:#fff}
button.btn.prim{background:#1d4ed8;border-color:#2563eb;color:#fff}
.pill{display:inline-flex;align-items:center;gap:5px;padding:3px 9px;border-radius:999px;font-size:11.5px;border:1px solid var(--border);background:var(--bg)}
.pill.aktiv{border-color:var(--warn);color:var(--warn);animation:pulse 1.4s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.55}}
main{flex:1;display:flex;min-height:0;position:relative}
#canvas-wrap{flex:1;position:relative;overflow:hidden;background:var(--bg);cursor:grab;min-width:0}
#canvas-wrap.grabbing{cursor:grabbing}
svg#vkn-svg{width:100%;height:100%;display:block}
aside#right-pane{width:440px;background:var(--panel);border-left:1px solid var(--border);display:flex;flex-direction:column;min-height:0}
.rtabs{display:flex;border-bottom:1px solid var(--border);background:var(--panel2)}
.rtab{flex:1;padding:7px 8px;border:0;background:transparent;color:var(--muted);font-weight:600;font-size:12px;cursor:pointer;border-bottom:2px solid transparent}
.rtab.active{color:var(--text);border-bottom-color:var(--accent);background:var(--panel)}
.rbody{flex:1;overflow-y:auto;padding:12px;display:none}
.rbody.active{display:block}
.kv{width:100%;border-collapse:collapse;font-size:12px;margin:6px 0}
.kv td{padding:4px 0;border-bottom:1px dashed var(--border);vertical-align:top}
.kv td:first-child{color:var(--muted);width:110px;font-weight:600}
.badge{display:inline-block;padding:2px 7px;border-radius:999px;font-size:11px;font-weight:700}
.rel-list{list-style:none;padding:0;margin:4px 0 0;display:flex;flex-direction:column;gap:4px}
.rel-item{padding:6px 8px;border:1px solid var(--border);border-radius:6px;font-size:11.5px;cursor:pointer;background:var(--panel2)}
.rel-item:hover{border-color:var(--accent)}
.ev-card{background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:8px 10px;margin-bottom:8px;font-size:12px}
.ev-card .eh{display:flex;justify-content:space-between;color:var(--muted);font-size:11px;margin-bottom:4px;font-family:monospace}
.ev-card pre{margin:0;white-space:pre-wrap;word-break:break-word;font:11.5px/1.4 monospace;color:var(--text);max-height:180px;overflow:auto}
.ev-card img{display:block;width:100%;border-radius:6px;border:1px solid var(--border);background:#fff;margin-top:6px}
.ev-card.loop{border-color:var(--err)}
.ev-card.ok{border-color:var(--ok)}
.node-card{cursor:pointer}
.legend-bar{position:absolute;left:10px;bottom:10px;background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:5px 10px;font-size:11px;color:var(--muted);opacity:.93;pointer-events:none}
@media(max-width:980px){aside#right-pane{width:340px}}
</style>
</head>
<body>
<header>
  <div>
    <h1>📋 __TITLE__</h1>
    <div class="sub" id="hdr-sub">Lade VKN…</div>
  </div>
  <div class="grp">
    <span class="pill" id="live-pill">○ Autopilot bereit</span>
    <button class="btn" id="btn-fit">Einpassen</button>
    <button class="btn" id="btn-sync">⟳ Sync</button>
    <button class="btn" id="btn-export" style="display:none">💾 Offline-HTML</button>
    <button class="btn" id="btn-theme">Hellmodus</button>
  </div>
</header>

<div class="toolbar" id="auto-bar" style="display:none">
  <div class="grp">
    <label style="font-size:12px;color:var(--muted)">Umfang:
      <select id="sel-scope">
        <option value="standard" selected>Standard (Ziel → Konzept → Elmag → Mech → Thermik → Platine → QS)</option>
        <option value="schnell">Schnell (ohne Thermik/3D — bis Platine &amp; QS)</option>
        <option value="komplett">Komplett (inkl. 3D-ElmerFEM)</option>
      </select>
    </label>
    <label style="font-size:12px;color:var(--muted)">Modus:
      <select id="sel-engine">
        <option value="auto" selected>🤖 Vollautomatik (Fach-Subagenten + Direkt-Tools)</option>
        <option value="direkt">⚡ Direkt-Autopilot (deterministische Stufen + Platine + QS)</option>
      </select>
    </label>
    <input type="text" id="inp-goal" style="min-width:210px" placeholder="Optionales Ziel (z. B. 80 kW, 400 V, max Ø240 mm)…">
    <button class="btn go" id="btn-auto-start">🚀 Hintergrund-Autopilot starten</button>
    <button class="btn stop" id="btn-auto-stop" style="display:none">⛔ Stopp</button>
  </div>
</div>

<main>
  <div id="canvas-wrap">
    <svg id="vkn-svg"><g id="vkn-root"></g></svg>
    <div class="legend-bar">
      🟢 erledigt · 🟡 Subagent aktiv · 🟣 startbereit · 🔴 nachgefordert (Loop) · ⚪ wartet · Klick auf Knoten = Details &amp; Einzelstart
    </div>
  </div>
  <aside id="right-pane">
    <div class="rtabs">
      <button class="rtab active" data-rt="live">🚀 Live-Lauf &amp; Bilder</button>
      <button class="rtab" data-rt="insp">🔍 Knoten-Inspektor</button>
      <button class="rtab" data-rt="loops">↺ Loops &amp; Gates</button>
    </div>
    <div class="rbody active" id="rb-live">
      <div id="live-empty" style="color:var(--muted);font-size:12.5px">
        Starte oben den <b>🚀 Hintergrund-Autopiloten</b> (oder klicke auf einen einzelnen Knoten im Netzplan → <i>Subagent starten</i>). Alle Fach-Subagenten laufen vollautomatisch nacheinander im Hintergrund; ihre Werkzeuge, Gates, Loops und Live-Bilder erscheinen hier.
      </div>
      <div id="live-feed"></div>
    </div>
    <div class="rbody" id="rb-insp">
      <div style="color:var(--muted);font-size:12.5px">Knoten links anklicken, um Fachrolle, Werkzeuge, Eingänge, Gate-Prüfung und Einzelstart anzuzeigen.</div>
    </div>
    <div class="rbody" id="rb-loops"></div>
  </aside>
</main>

<script type="application/json" id="vkn-data">__DATA__</script>
<script>
(function(){
  const INTERACTIVE = __INTERACTIVE__;
  let DATA = JSON.parse(document.getElementById('vkn-data').textContent);
  const PID = (DATA.meta || {}).project_id || '';
  let SELECTED = null;
  let cam = {x: 20, y: 20, k: 0.92};
  let drag = false, drag0 = {x:0, y:0, cx:0, cy:0};
  let pollTimer = null, lastEvIdx = 0;

  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const STATUS_COL = {erledigt:'#16a34a', in_arbeit:'#eab308', startbereit:'#8b5cf6', nachgefordert:'#ef4444', offen:'#64748b', uebersprungen:'#475569'};
  const STATUS_TXT = {erledigt:'✓ erledigt', in_arbeit:'⚙ Subagent aktiv', startbereit:'▶ startbereit', nachgefordert:'↺ nachgefordert', offen:'○ wartet', uebersprungen:'↷ übersprungen'};

  if (INTERACTIVE){
    document.getElementById('auto-bar').style.display = '';
    document.getElementById('btn-export').style.display = '';
  }

  document.querySelectorAll('.rtab').forEach(b => b.onclick = () => {
    document.querySelectorAll('.rtab').forEach(x => x.classList.toggle('active', x === b));
    document.querySelectorAll('.rbody').forEach(x => x.classList.remove('active'));
    document.getElementById('rb-' + b.dataset.rt).classList.add('active');
  });

  function kmap(){ const m = {}; (DATA.knoten || []).forEach(k => m[k.id] = k); return m; }

  function renderGraph(){
    const K = DATA.knoten || [], E = DATA.kanten || [], L = DATA.feedback_loops || [];
    const AI = (DATA.meta || {}).art_info || {};
    const light = document.body.classList.contains('light');
    const byCol = new Map();
    K.forEach(n => { const c = n.spalte || 0; if(!byCol.has(c)) byCol.set(c, []); byCol.get(c).push(n); });
    const cols = [...byCol.keys()].sort((a,b) => a - b);
    const boxW = 248, boxH = 112, colGap = 62, rowGap = 28;
    const colH = cols.map(c => byCol.get(c).length * (boxH + rowGap) - rowGap);
    const maxH = Math.max(460, ...colH);
    const pos = {};
    cols.forEach((c, ci) => {
      const arr = byCol.get(c);
      const y0 = 36 + 0.5 * (maxH - colH[ci]);
      arr.forEach((n, ri) => { pos[n.id] = {x: 30 + ci * (boxW + colGap), y: y0 + ri * (boxH + rowGap)}; });
    });

    let svg = `<defs>
      <marker id="m-def" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto"><polygon points="0 0,8 3,0 6" fill="#64748b"/></marker>
      <marker id="m-ok" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto"><polygon points="0 0,8 3,0 6" fill="#16a34a"/></marker>
      <marker id="m-err" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto"><polygon points="0 0,8 3,0 6" fill="#ef4444"/></marker>
      <marker id="m-lp" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto"><polygon points="0 0,8 3,0 6" fill="#f59e0b"/></marker>
    </defs>`;

    // Kanten
    E.forEach(e => {
      const p1 = pos[e.von], p2 = pos[e.nach]; if(!p1 || !p2) return;
      const sx = p1.x + boxW, sy = p1.y + boxH/2, tx = p2.x, ty = p2.y + boxH/2;
      const c1 = sx + 0.45*(tx - sx), c2 = tx - 0.45*(tx - sx);
      let col = '#64748b', sw = 1.3, mk = 'url(#m-def)', dash = '';
      if (e.status === 'uebergeben' || e.status === 'geprueft'){ col = '#16a34a'; sw = 1.9; mk = 'url(#m-ok)'; }
      else if (e.status === 'nachgefordert'){ col = '#ef4444'; sw = 2.2; mk = 'url(#m-err)'; dash = '6,3'; }
      svg += `<path d="M ${sx} ${sy} C ${c1} ${sy}, ${c2} ${ty}, ${tx} ${ty}" fill="none" stroke="${col}" stroke-width="${sw}" ${dash ? `stroke-dasharray="${dash}"` : ''} marker-end="${mk}" opacity="0.85"/>`;
    });

    // Feedback-Loops (gestrichelt unterhalb)
    L.forEach((lp, idx) => {
      const p1 = pos[lp.von], p2 = pos[lp.nach]; if(!p1 || !p2) return;
      const sx = p1.x + boxW/2, sy = p1.y + boxH, tx = p2.x + boxW/2, ty = p2.y + boxH;
      const my = maxH + 72 + idx * 34;
      const col = lp.aktiv ? '#ef4444' : '#f59e0b';
      svg += `<path d="M ${sx} ${sy} C ${sx} ${my}, ${tx} ${my}, ${tx} ${ty}" fill="none" stroke="${col}" stroke-width="${lp.aktiv ? 2.4 : 1.4}" stroke-dasharray="6,4" marker-end="${lp.aktiv ? 'url(#m-err)' : 'url(#m-lp)'}" opacity="${lp.aktiv ? 0.95 : 0.65}"/>`;
      svg += `<text x="${(sx+tx)/2}" y="${my - 4}" text-anchor="middle" font-size="10.5" font-weight="700" fill="${col}">${esc(lp.id)} (${lp.iter||0}/${lp.max_iter||2})</text>`;
    });

    // Knoten
    K.forEach(n => {
      const p = pos[n.id], st = n.status || 'offen';
      const scol = STATUS_COL[st] || '#64748b', stxt = STATUS_TXT[st] || st;
      const ai = AI[n.aufgabenart] || {color:'#7c3aed', bg:'#1f1235', badge_bg:'#4c1d95', light_bg:'#f5f3ff', light_badge:'#ede9fe'};
      const fill = light ? (st === 'in_arbeit' ? '#fefce8' : '#ffffff') : (st === 'in_arbeit' ? '#2c250e' : '#111827');
      const headBg = light ? ai.light_badge : ai.badge_bg;
      const fg = light ? '#0f172a' : '#f1f5f9';
      const subFg = light ? '#475569' : '#94a3b8';
      const bw = (n.id === SELECTED || st === 'in_arbeit') ? 3.2 : 1.8;
      const nm = n.name.length > 31 ? n.name.slice(0, 30) + '…' : n.name;
      const gate = (n.gate_ergebnis || n.methode || '').slice(0, 38);
      svg += `<g class="node-card" data-id="${esc(n.id)}" transform="translate(${p.x},${p.y})">
        <rect width="${boxW}" height="${boxH}" rx="7" fill="${fill}" stroke="${scol}" stroke-width="${bw}"/>
        <rect width="${boxW}" height="24" rx="6" fill="${headBg}" stroke="${scol}" stroke-width="0.7"/>
        <text x="8" y="16" font-size="10.5" font-weight="700" fill="${light ? ai.color : '#fff'}">${esc(n.id)} · ${esc(n.stufe)}</text>
        <text x="${boxW-8}" y="16" font-size="10" font-weight="700" text-anchor="end" fill="${scol}">${esc(stxt)}</text>
        <text x="8" y="44" font-size="11.5" font-weight="700" fill="${fg}">${esc(nm)}</text>
        <text x="8" y="63" font-size="10" fill="${subFg}">${esc(gate)}</text>
        <rect y="84" width="${boxW}" height="28" rx="4" fill="${light ? '#f8fafc' : '#1e293b'}" stroke="${scol}" stroke-width="0.5"/>
        <text x="8" y="102" font-size="10" font-weight="600" fill="${light ? '#1e293b' : '#cbd5e1'}">🤖 ${esc(n.rolle)}</text>
      </g>`;
    });

    const root = document.getElementById('vkn-root');
    root.innerHTML = svg;
    root.setAttribute('transform', `translate(${cam.x},${cam.y}) scale(${cam.k})`);
    root.querySelectorAll('.node-card').forEach(el => el.onclick = ev => {
      ev.stopPropagation(); SELECTED = el.dataset.id; renderGraph(); renderInspector();
      document.querySelector('.rtab[data-rt="insp"]').click();
    });

    const sc = (DATA.meta || {}).status_counts || {};
    document.getElementById('hdr-sub').textContent =
      `Scope: ${(DATA.meta||{}).scope || 'standard'} · Erledigt: ${sc.erledigt||0}/${K.length} · Aktiv: ${sc.in_arbeit||0} · Startbereit: ${sc.startbereit||0} · Nachgefordert: ${sc.nachgefordert||0} · Stand: ${(DATA.meta||{}).stand || ''}`;
  }

  function fitView(){
    const wrap = document.getElementById('canvas-wrap').getBoundingClientRect();
    const cols = new Set((DATA.knoten || []).map(k => k.spalte || 0)).size || 7;
    const totalW = cols * 310 + 80, totalH = 650;
    cam.k = Math.min(1.15, Math.max(0.32, Math.min(wrap.width / totalW, wrap.height / totalH) * 0.94));
    cam.x = (wrap.width - totalW * cam.k) / 2;
    cam.y = 14;
    document.getElementById('vkn-root').setAttribute('transform', `translate(${cam.x},${cam.y}) scale(${cam.k})`);
  }

  function renderInspector(){
    const box = document.getElementById('rb-insp');
    const km = kmap(), n = km[SELECTED];
    if (!n){ box.innerHTML = '<div style="color:var(--muted)">Knoten im Netzplan anklicken.</div>'; return; }
    const scol = STATUS_COL[n.status] || '#64748b';
    let h = `<div><span class="badge" style="background:${scol};color:#fff">${esc(STATUS_TXT[n.status] || n.status)}</span>
      <span class="badge" style="background:var(--panel2);color:var(--text)">${esc(n.stufe)} · ${esc(n.aufgabenart)}</span></div>
      <h3 style="margin:6px 0">${esc(n.id)}: ${esc(n.name)}</h3>
      <table class="kv">
        <tr><td>Subagent-Rolle</td><td><b>🤖 ${esc(n.rolle)}</b></td></tr>
        <tr><td>Werkzeuge</td><td><code>${esc(n.werkzeug)}</code></td></tr>
        <tr><td>Methode</td><td>${esc(n.methode)}</td></tr>
        <tr><td>Norm</td><td>${esc(n.norm || '–')}</td></tr>
        <tr><td>Abnahme-Gate</td><td>${esc(n.gate_kriterium)}</td></tr>
        <tr><td>Gate-Stand</td><td><b>${esc(n.gate_ergebnis || '–')}</b></td></tr>
      </table>`;
    if (INTERACTIVE){
      h += `<div class="grp" style="margin:8px 0">
        <button class="btn go" onclick="window.__vkn.runSingle('${esc(n.id)}','auto')">▶ Diesen Subagenten starten</button>
        ${n.auto_direkt ? `<button class="btn prim" onclick="window.__vkn.runSingle('${esc(n.id)}','direkt')">⚡ Direkt ausführen</button>` : ''}
      </div>`;
    }
    h += `<h4 style="margin:10px 0 4px;font-size:12px;color:var(--accent)">Eingänge (${(n.vorgaenger||[]).length})</h4><ul class="rel-list">` +
      ((n.vorgaenger||[]).map(v => `<li class="rel-item" onclick="window.__vkn.sel('${esc(v.id)}')"><b>${esc(v.id)}</b> (${esc((km[v.id]||{}).status||'')})<br><small style="color:var(--muted)">→ ${esc(v.info)}</small></li>`).join('') || '<li style="color:var(--muted);font-size:12px">Startpunkt</li>') + `</ul>`;
    h += `<h4 style="margin:10px 0 4px;font-size:12px;color:var(--ok)">Übergibt an (${(n.nachfolger||[]).length})</h4><ul class="rel-list">` +
      ((n.nachfolger||[]).map(v => `<li class="rel-item" onclick="window.__vkn.sel('${esc(v.id)}')"><b>${esc(v.id)}</b> (${esc((km[v.id]||{}).rolle||'')})<br><small style="color:var(--muted)">→ ${esc(v.info)}</small></li>`).join('') || '<li style="color:var(--muted);font-size:12px">End-Gate</li>') + `</ul>`;
    box.innerHTML = h;
  }

  function renderLoops(){
    const box = document.getElementById('rb-loops');
    const loops = DATA.feedback_loops || [];
    box.innerHTML = '<h3 style="margin:0 0 8px;font-size:13.5px">Explizite Konvergenzschleifen (DIN 69900)</h3>' +
      loops.map(lp => `<div class="ev-card ${lp.aktiv ? 'loop' : ''}">
        <div class="eh"><b>${esc(lp.id)}: ${esc(lp.von)} ↺ ${esc(lp.nach)}</b><span>Runde ${lp.iter||0} / ${lp.max_iter||2}</span></div>
        <div>${esc(lp.kriterium)}</div>
        ${lp.letzter_grund ? `<div style="margin-top:5px;color:var(--err)"><b>Grund:</b> ${esc(lp.letzter_grund)}</div>` : ''}
      </div>`).join('');
  }

  function appendEvent(ev){
    const empty = document.getElementById('live-empty'); if (empty) empty.style.display = 'none';
    const feed = document.getElementById('live-feed');
    const d = document.createElement('div');
    d.className = 'ev-card' + (ev.art === 'loop' || ev.art === 'fehler' ? ' loop' : (ev.art === 'fertig' || ev.art === 'gate_ok' ? ' ok' : ''));
    let body = `<div class="eh"><span>${esc(ev.symbol || '•')} <b>${esc(ev.knoten || 'VKN')}</b> ${esc(ev.rolle || '')}</span><span>${esc(ev.zeit || '')}</span></div>`;
    if (ev.text) body += `<pre>${esc(ev.text)}</pre>`;
    if (ev.bild) body += `<a href="${esc(ev.bild)}" target="_blank"><img src="${esc(ev.bild)}?_t=${Date.now()}" loading="lazy"></a>`;
    if (ev.url) body += `<div style="margin-top:6px"><a href="${esc(ev.url)}" target="_blank" rel="noopener" style="color:var(--accent);text-decoration:none;font-weight:600">🔌 Live im Platinendesigner öffnen ↗</a></div>`;
    d.innerHTML = body;
    feed.appendChild(d);
    const rb = document.getElementById('rb-live');
    rb.scrollTop = rb.scrollHeight;
  }

  async function pollStatus(){
    if (!INTERACTIVE || !PID) return;
    try{
      const r = await fetch(`/project/${encodeURIComponent(PID)}/vkn/status?ab=${lastEvIdx}`);
      if (!r.ok) return;
      const st = await r.json();
      if (st.vkn){ DATA = st.vkn; renderGraph(); renderLoops(); if (SELECTED) renderInspector(); }
      const evs = st.events || [];
      evs.forEach(appendEvent);
      lastEvIdx = st.next_idx != null ? st.next_idx : (lastEvIdx + evs.length);
      const pill = document.getElementById('live-pill');
      const bGo = document.getElementById('btn-auto-start'), bStop = document.getElementById('btn-auto-stop');
      if (st.running){
        pill.className = 'pill aktiv';
        pill.textContent = `⚙ ${st.active_node || 'VKN'} · ${st.active_role || 'Subagent läuft'}`;
        bGo.style.display = 'none'; bStop.style.display = '';
      } else {
        pill.className = 'pill';
        pill.textContent = st.finished ? '✓ Autopilot abgeschlossen' : '○ Autopilot bereit';
        bGo.style.display = ''; bStop.style.display = 'none';
        if (pollTimer){ clearInterval(pollTimer); pollTimer = null; }
      }
    }catch(e){}
  }

  async function startAutopilot(singleNode=null, engineOverride=null){
    if (!INTERACTIVE || !PID) return;
    const scope = document.getElementById('sel-scope').value;
    const engine = engineOverride || document.getElementById('sel-engine').value;
    const goal = document.getElementById('inp-goal').value.trim();
    let model = '';
    try { if (window.parent && typeof window.parent.getActiveLlmModel === 'function') model = window.parent.getActiveLlmModel(); } catch(e) {}
    document.querySelector('.rtab[data-rt="live"]').click();
    const r = await fetch(`/project/${encodeURIComponent(PID)}/vkn/auto_start`, {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({scope, engine, model, goal, node_id: singleNode}),
    });
    const d = await r.json();
    if (!r.ok || !d.ok){ alert(d.error || 'Start fehlgeschlagen'); return; }
    lastEvIdx = 0;
    document.getElementById('live-feed').innerHTML = '';
    await pollStatus();
    if (!pollTimer) pollTimer = setInterval(pollStatus, 1400);
  }

  window.__vkn = {
    sel: id => { SELECTED = id; renderGraph(); renderInspector(); },
    runSingle: (id, eng) => startAutopilot(id, eng),
  };

  // Pan & Zoom
  const wrap = document.getElementById('canvas-wrap');
  wrap.addEventListener('mousedown', e => { drag = true; drag0 = {x:e.clientX, y:e.clientY, cx:cam.x, cy:cam.y}; wrap.classList.add('grabbing'); });
  window.addEventListener('mousemove', e => { if(!drag) return; cam.x = drag0.cx + (e.clientX - drag0.x); cam.y = drag0.cy + (e.clientY - drag0.y); document.getElementById('vkn-root').setAttribute('transform', `translate(${cam.x},${cam.y}) scale(${cam.k})`); });
  window.addEventListener('mouseup', () => { drag = false; wrap.classList.remove('grabbing'); });
  wrap.addEventListener('wheel', e => { e.preventDefault(); cam.k = Math.min(2.2, Math.max(0.25, cam.k * (e.deltaY < 0 ? 1.12 : 0.89))); document.getElementById('vkn-root').setAttribute('transform', `translate(${cam.x},${cam.y}) scale(${cam.k})`); }, {passive:false});

  document.getElementById('btn-fit').onclick = fitView;
  document.getElementById('btn-sync').onclick = async () => {
    if (!INTERACTIVE || !PID) return;
    const sc = document.getElementById('sel-scope').value;
    const r = await fetch(`/project/${encodeURIComponent(PID)}/vkn/data?scope=${encodeURIComponent(sc)}`);
    if (r.ok){ DATA = await r.json(); renderGraph(); renderLoops(); if(SELECTED) renderInspector(); }
  };
  document.getElementById('btn-export').onclick = async () => {
    const r = await fetch(`/project/${encodeURIComponent(PID)}/vkn/export`, {method:'POST'});
    const d = await r.json();
    alert(d.ok ? `Offline-VKN gespeichert: ${d.path}` : ('Fehler: ' + d.error));
  };
  document.getElementById('btn-theme').onclick = e => {
    document.body.classList.toggle('light');
    e.target.textContent = document.body.classList.contains('light') ? 'Dunkelmodus' : 'Hellmodus';
    renderGraph();
  };
  document.getElementById('btn-auto-start').onclick = () => startAutopilot(null, null);
  document.getElementById('btn-auto-stop').onclick = async () => {
    await fetch(`/project/${encodeURIComponent(PID)}/vkn/auto_stop`, {method:'POST'});
    await pollStatus();
  };

  renderGraph(); renderLoops(); fitView();
  if (INTERACTIVE){
    pollStatus();
    setInterval(() => { if (!pollTimer && document.visibilityState === 'visible') pollStatus(); }, 4500);
  }
})();
</script>
</body>
</html>
"""
