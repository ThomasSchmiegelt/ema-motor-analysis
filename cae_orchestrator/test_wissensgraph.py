"""Offline- & Flask-Tests für den Projekt-Wissensgraph (ema_wissensgraph.py)."""

import json
import os
import sys
import tempfile

import ema_wissensgraph as WG

FEHLER = []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        print(f"  ✓ {name}")
    else:
        FEHLER.append(name)
        print(f"  ✗ {name}  {detail}")


def _make_sample_project(root: str, pid: str = "demo_motor") -> str:
    pdir = os.path.join(root, pid)
    os.makedirs(os.path.join(pdir, "charts"), exist_ok=True)
    os.makedirs(os.path.join(pdir, "rechnungen"), exist_ok=True)
    os.makedirs(os.path.join(pdir, "knoten"), exist_ok=True)
    os.makedirs(os.path.join(pdir, "sketches", "2026-12-28_10-00"), exist_ok=True)

    with open(os.path.join(pdir, "project.json"), "w", encoding="utf-8") as f:
        json.dump({
            "id": pid, "label": "Demo Traktionsmotor 120 kW", "status": "gerechnet",
            "tags": ["BEV", "800V"], "notes": "Kompakter 800-V-PMSM",
            "lineage": {"parent_id": "base_001"},
            "evolution": [
                {"ts": "2026-12-28T10:10:00", "action": "inverter_ecad",
                 "ref": f"inverter_{pid}", "note": "Leistungselektronik HV-800V angelegt"},
            ],
        }, f)
    with open(os.path.join(pdir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump({
            "label": "Demo Traktionsmotor 120 kW", "axial_len": 140, "cooling": "water",
            "geom": {
                "machineType": "pmsm", "p": 4, "slots": 48, "statorOD": 220,
                "statorID": 145, "rotorOD": 143.4, "shaftD": 45,
                "inverterVdc": 800, "inverterImax": 350, "rpm_to": 14000,
            },
        }, f)
    with open(os.path.join(pdir, "results.json"), "w", encoding="utf-8") as f:
        json.dump({
            "summary": {
                "P_max_kW": 125.0, "T_peak_max_Nm": 280.0, "eta_max_pct": 96.2,
                "safety_factor_fem": 2.1, "max_safe_rpm": 15000.0,
                "T_winding_max_C": 135.0, "T_magnet_max_C": 115.0,
            },
            "em": {"ok": True},
            "thermal": {"ok": True},
        }, f)
    with open(os.path.join(pdir, "AUFTRAG.md"), "w", encoding="utf-8") as f:
        f.write(
            "# Auftrag — demo_motor\n\n"
            "## Ziel\n- 120 kW Spitzenleistung bei 800 V DC\n\n"
            "## Randbedingungen\n- Stator-Außen-Ø maximal 220 mm\n\n"
            "## Entscheidungen\n- 2026-12-28: 48 Nuten mit 8 Polen gewählt\n\n"
            "## Offene Punkte\n- NVH-Bewertung im 3D-Elmer ausstehend\n"
        )
    for fn in ("em_field.png", "thermal.png", "platine_schaltplan.png"):
        with open(os.path.join(pdir, "charts", fn), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n")
    with open(os.path.join(pdir, "rechnungen", "20261228_1000_sicherheit.txt"), "w", encoding="utf-8") as f:
        f.write("# sicherheit\nAlle Kriterien eingehalten.\n")
    with open(os.path.join(pdir, "knoten", "20261228_1000.json"), "w", encoding="utf-8") as f:
        json.dump({"geom": {"p": 4}}, f)
    with open(os.path.join(pdir, "sketches", "2026-12-28_10-00", "prompt.md"), "w", encoding="utf-8") as f:
        f.write("# Skizze\nKühlmantel prüfen\n")
    return pdir


def main() -> int:
    print("1. Automatische Extraktion & V-Modell-Layout")
    with tempfile.TemporaryDirectory() as tmp:
        pdir = _make_sample_project(tmp)
        g = WG.collect_graph(pdir, image_mode="server")
        by_id = {n["id"]: n for n in g["nodes"]}
        diag = g["diagnose"]

        check("Kern-Bauteile BT-MOTOR / BT-STATOR / BT-ROTOR / BT-WELLE vorhanden",
              all(k in by_id for k in ("BT-MOTOR", "BT-STATOR", "BT-ROTOR", "BT-WELLE")))
        check("AUFTRAG.md in Anforderungen, Entscheidungen & Offene Punkte zerlegt",
              "REQ-01" in by_id and "REQ-02" in by_id and "ENT-01" in by_id and "OFFEN-01" in by_id,
              str([k for k in by_id if k.startswith(("REQ", "ENT", "OFFEN"))]))
        check("Verknüpfte Leistungselektronik (PLATINE:inverter_demo_motor) mit Designer-URL erkannt",
              "PLATINE:inverter_demo_motor" in by_id
              and "/designer?project=inverter_demo_motor" in by_id["PLATINE:inverter_demo_motor"].get("url", ""))
        check("Charts mit /agent/bild/-URL und Produzenten-Kante verknüpft",
              "IMG:charts/platine_schaltplan.png" in by_id
              and by_id["IMG:charts/platine_schaltplan.png"]["bild"] == "/agent/bild/demo_motor/charts/platine_schaltplan.png")
        check("V-Modell-Schichten (5 Spalten) und Koordinaten berechnet",
              len(g["vmodel_layers"]) == 5 and all("vx" in n and "cx" in n for n in g["nodes"]))
        check("Diagnose erkennt fehlende Stufen (3D-Feld, PDF-Bericht)",
              any("3D-EM-Feld" in s for s in diag["fehlende_stufen"])
              and any("PDF" in s for s in diag["fehlende_stufen"]),
              str(diag["fehlende_stufen"]))

        print("2. Manuelles Projektwissen (wissen.json CRUD) & Offline-Export")
        n_add = WG.add_manual_node(
            pdir, typ="Annahme", titel="Kühlmitteltemp 65 °C",
            auszug="Dauerlastannahme gemäß Datenblatt",
            link_to="REC-THERM", link_typ="eingabe_fuer",
        )
        check("Manueller Knoten angelegt", n_add["id"].startswith("ANN-M") and n_add["manuell"] is True)
        WG.add_manual_edge(pdir, source="REQ-01", target="REC-EM", typ="verifiziert_durch")
        g2 = WG.collect_graph(pdir)
        by_id2 = {n["id"]: n for n in g2["nodes"]}
        check("Manueller Knoten erscheint im Graph", n_add["id"] in by_id2 and by_id2[n_add["id"]]["manuell"])

        out_html = WG.export_html(pdir)
        html_txt = open(out_html, encoding="utf-8").read()
        check("Offline-HTML wissensgraph.html erzeugt & selbstständig",
              os.path.isfile(out_html) and 'id="graph-data"' in html_txt
              and "charts/platine_schaltplan.png" in html_txt
              and "const INTERACTIVE = false;" in html_txt)

        check("Manueller Knoten wieder löschbar",
              WG.delete_manual_node(pdir, n_add["id"]) is True
              and WG.delete_manual_node(pdir, n_add["id"]) is False)

        print("3. Flask-Blueprint (/project/<pid>/wissensgraph*)")
        try:
            from flask import Flask
            app = Flask(__name__)
            app.register_blueprint(WG.create_wissensgraph_blueprint(
                projects_root=tmp,
                safe_name=lambda s: bool(s and "/" not in s),
            ))
            c = app.test_client()
            r_html = c.get("/project/demo_motor/wissensgraph")
            check("GET /project/<pid>/wissensgraph liefert interaktives HTML",
                  r_html.status_code == 200 and "const INTERACTIVE = true;" in r_html.get_data(as_text=True))
            r_dat = c.get("/project/demo_motor/wissensgraph/data").get_json()
            check("GET /project/<pid>/wissensgraph/data liefert Knoten & Diagnose",
                  len(r_dat["nodes"]) >= 12 and "diagnose" in r_dat)
            r_post = c.post("/project/demo_motor/wissensgraph/node", json={
                "typ": "Norm", "titel": "ISO 26262 ASIL-C", "link_to": "BT-MOTOR", "link_typ": "kriterium_aus",
            }).get_json()
            check("POST /project/<pid>/wissensgraph/node legt Norm an", r_post.get("ok") is True)
            nid = r_post["node"]["id"]
            r_edge = c.post("/project/demo_motor/wissensgraph/edge", json={
                "source": nid, "target": "PLATINE:inverter_demo_motor", "typ": "kriterium_aus",
            }).get_json()
            check("POST /project/<pid>/wissensgraph/edge legt Kante an", r_edge.get("ok") is True)
            r_exp = c.post("/project/demo_motor/wissensgraph/export").get_json()
            check("POST /project/<pid>/wissensgraph/export OK", r_exp.get("ok") is True and r_exp.get("bytes", 0) > 5000)
            r_del = c.delete(f"/project/demo_motor/wissensgraph/node/{nid}").get_json()
            check("DELETE /project/<pid>/wissensgraph/node/<nid> OK", r_del.get("ok") is True)
            check("Unbekanntes Projekt liefert 404", c.get("/project/gibtsnicht/wissensgraph").status_code == 404)
        except ImportError:
            print("  — Flask-Teil übersprungen (kein flask im System-Python)")

    print()
    if FEHLER:
        print(f"{len(FEHLER)} FEHLGESCHLAGEN: {FEHLER}")
        return 1
    print("ALLE WISSENSGRAPH-TESTS OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
