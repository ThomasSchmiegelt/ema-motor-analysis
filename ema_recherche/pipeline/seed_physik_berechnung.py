#!/usr/bin/env python3
"""Ergänzt Schwerpunkt S18 (Physik, Berechnung & Auslegungsmethodik) in ema_recherche:
- Bündelt die 13 vorhandenen Physik-/Berechnungs-RAG-Dokumente (Esson, Maxwell, dq, Bertotti, FEM, MTPA, Thermik)
- Ergänzt zentrale Fachbegriffe (Maxwell-Tensor, dq/MTPA, Bertotti/Eisenverlust, LPTN, Carter-/Wicklungsfaktor)
- Legt strukturierte Methoden- & Grenzen-Aussagen (inkl. ehrlicher Modellgrenzen des eigenen EMA-Tools) ab.
"""
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")


def main():
    con = sqlite3.connect(WG_DB)

    # 1. Schwerpunkt S18
    sp = {
        "id": "S18",
        "name": "Physik, Berechnung & Auslegungsmethodik",
        "frage": "Welche analytischen, numerischen und thermischen Rechenmodelle (Esson-Zahl, Carter-/Wicklungsfaktor, MEC, Subdomain, 2D/3D-FEM, dq/MTPA, Bertotti, Lamé/FEM, LPTN, CFD) liefern welche Genauigkeit und Laufzeit — und wo liegen ihre Grenzen?",
        "prioritaet": 1,
        "rationale": "Methodisches Fundament der gesamten EMA-Toolchain (Stufenleiter analytisch -> 2D-FDM -> 3D-Elmer / CalculiX / Z88 / FluidX3D).",
        "felder": ["Physik", "Berechnung", "Auslegung", "FEM", "Thermik"],
        "offene": [
            "Validierte Abweichung analytisch vs. 2D-FEM vs. 3D-Elmer (Endeffekte)",
            "PWM-Oberwellen-Zusatzverluste (SiC 35 kHz) im Bertotti-Modell",
            "Demagnetisierungs-Kniepunkt-Prüfung direkt in ema_schleife.py",
        ],
    }
    con.execute(
        "INSERT OR REPLACE INTO schwerpunkte VALUES (?,?,?,?,?,?,?)",
        (sp["id"], sp["name"], sp["frage"], sp["prioritaet"], sp["rationale"],
         json.dumps(sp["felder"], ensure_ascii=False), json.dumps(sp["offene"], ensure_ascii=False)),
    )
    con.execute(
        "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
        ("SCH:S18", "schwerpunkt", "S18", "S18", sp["name"], None,
         json.dumps({"frage": sp["frage"]}, ensure_ascii=False)),
    )

    # 2. Neue Fachbegriffe
    begriffe = [
        ("BEG:Esson_Maxwell", "Esson-Zahl / Maxwell-Tensor", ["esson", "shear stress", "schubspannung", "maxwell stress tensor", "maxwell-spannungstensor", "maschinendimensionierung"]),
        ("BEG:dq_Park", "d-q-Modell / Park-Trafo", ["d-q", "dq-modell", "park transformation", "flussverkettung", "induktivität", "ld", "lq", "mtpa", "mtpv"]),
        ("BEG:Bertotti", "Bertotti / Steinmetz-Verluste", ["bertotti", "steinmetz", "hysterese", "eddy current", "wirbelstrom", "excess loss", "pwm loss"]),
        ("BEG:LPTN", "Thermisches Netzwerk (LPTN)", ["lptn", "lumped parameter thermal", "knotennetzwerk", "wärmewiderstand", "htc", "nusselt", "conjugate heat"]),
        ("BEG:Carter_KW", "Carter- & Wicklungsfaktor", ["carter factor", "carter-faktor", "winding factor", "wicklungsfaktor", "subdomain", "magnetic equivalent circuit", "mec"]),
    ]
    for bid, lbl, syn in begriffe:
        con.execute(
            "INSERT OR REPLACE INTO knoten VALUES (?,?,?,?,?,?,?)",
            (bid, "begriff", lbl, bid, lbl, None, json.dumps({"syn": syn, "sp": "S18"}, ensure_ascii=False)),
        )
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (bid, "SCH:S18", "gehoert_zu", 1.0))

    # Vorhandene Physik-/Berechnungs-RAG-Docs automatisch an S18 knüpfen
    phys_pats = (
        "%feldnetz%", "%maxwell%", "%maschinendimensionierung%", "%flussverkettung%",
        "%fem_vergleich%", "%regler_mtpa%", "%saettigung%", "%analytical_%",
        "%EM_BERECHNUNG%", "%fem_toolvergleich%", "%open_source_fem%", "%verluste_waerme%",
    )
    linked_docs = 0
    for pat in phys_pats:
        for (nid,) in con.execute("SELECT id FROM knoten WHERE typ='artikel' AND (titel LIKE ? OR id LIKE ?)", (pat, pat)).fetchall():
            con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (nid, "SCH:S18", "gehoert_zu", 0.9))
            linked_docs += 1

    # Quervernetzung zu den relevanten Schwerpunkten
    for target in ("SCH:S01", "SCH:S08", "SCH:S11", "SCH:S13", "SCH:S16", "SCH:S17", "SCH:S32"):
        con.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", ("SCH:S18", target, "berechnet", 0.9))

    # 3. Strukturierte Methoden- & Grenzen-Aussagen (ehrlich aus AGENTS.md & Werkzeug-Stand)
    aussagen = [
        ("S18", "[Rechenleiter] Luftspaltfeld & Moment: Analytisch -> 2D-FDM -> 3D-Elmer", "methodik",
         "ms -> s -> min", "",
         "Vorauswahl analytisch (ms), 2D-FDM für schnelle Feldanschauung (s), 3D-Elmer für belastbare Feld-/Endeffekt-Aussagen (min). Wichtig: Das 2D-FDM-Feldbild ist auf die analytische Luftspaltformel kalibriert (AGENTS.md).",
         "AGENTS.md / EM_BERECHNUNG.md"),
        ("S18", "[Rechenleiter] Rotorfestigkeit: Ringformel × Kt -> Polsektor CCX -> Vollrotor FreeCAD+CCX/Z88", "methodik",
         "ms -> 1 s -> min", "",
         "Schnellcheck via Ringformel×Kt (rotor-check), mittlere Stufe Polsektor CalculiX (~1 s), schärfste Stufe Vollrotor FreeCAD+CCX bzw. Löservergleich CCX vs. Z88 auf gleichem Netz.",
         "AGENTS.md"),
        ("S18", "[Physik] Drehmoment in IPM: Magnetmoment + Reluktanzmoment", "gleichung",
         "T = 1.5·p·[psi_pm·iq + (Ld - Lq)·id·iq]", "Nm",
         "In IPM/PMa-SynRM trägt das Reluktanzmoment häufig 63–73 % des Gesamtmoments (Sheffield-Vergleich in ema_referenz.py). Ein Vergleich nur über Kt = 1.5·p·psi_pm misst nur den kleineren Teil.",
         "ema_referenz.py / 04_flussverkettung_induktivitaeten_moment.md"),
        ("S18", "[Modellgrenze EMA-Tool] Sättigungsabschätzung mit 1 Windung/Nut", "befund_ema",
         "B_arm = mu0·F_pk / (kc·g)", "T",
         "ema_saettigung.py rechnet Ankergegenfeld bei 1 Windung/Nut; bei kleinem p, kurzem L und kleinem Luftspalt g rennt estimate_dq_currents ins 800-A-Limit (>300 % Sättigung). Abhilfe: höheres p (6–7), längeres L oder g=1,2–2,0 mm.",
         "ema_saettigung.py / 20261229"),
        ("S18", "[Modellgrenze EMA-Tool] Schnelle Schleife ohne Kniepunkt-Check", "befund_ema",
         "entmagnetisierung nur in voller entwurf-Pipeline", "",
         "ema_schleife.py prüft 9 Tore (inkl. g_nut_passt), aber noch keinen Entmagnetisierungs-Kniepunkt; diesen deckt erst die volle entwurf/sicherheit-Pipeline auf (z. B. Ferrit 3 mm: -0,161 T in 20261229_212313).",
         "ema_schleife.py / 20261229_212313"),
    ]
    for sp_id, text, typ, wert, einh, zitat, qart in aussagen:
        if not con.execute("SELECT 1 FROM aussagen WHERE text=?", (text,)).fetchone():
            con.execute(
                "INSERT INTO aussagen (schwerpunkt, text, typ, wert, einheit, zitat, quelle_artikel, quelle_patent, verifiziert) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (sp_id, text, typ, wert, einh, zitat, qart, None, 1),
            )

    con.commit()
    con.close()
    print(f"S18 Physik & Berechnung angelegt: {len(begriffe)} Begriffe, {linked_docs} RAG-Dok.-Verknüpfungen, {len(aussagen)} Aussagen.")


if __name__ == "__main__":
    main()
