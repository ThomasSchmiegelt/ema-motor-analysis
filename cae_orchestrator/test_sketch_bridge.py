"""Offline- & Integrations-Tests für Blechpaket-Richtwerte und sketch-to-prompt / platine-designer Bridge."""

import json
import os
import sys
import tempfile

import ema_experts as E
import ema_sketch_bridge as SB

FEHLER = []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        print(f"  ✓ {name}")
    else:
        FEHLER.append(name)
        print(f"  ✗ {name}  {detail}")


def main() -> int:
    print("1. Blechpaket-Richtwerte & Fachdossier")
    doku = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "doku", "magnettaschen_und_nuten_blechpaket.md")
    check("Fachdossier vorhanden", os.path.isfile(doku) and os.path.getsize(doku) > 4000)

    geom = {
        "statorOD": 200, "statorID": 130, "rotorOD": 128.6, "shaftD": 40,
        "slots": 54, "slotDepth": 22, "slotWidthRatio": 0.55,
        "p": 4, "magShape": "v", "windingType": "hairpin",
        "conductorsPerSlot": 4, "pocketMode": "wand", "magBridgeMm": 0.8,
    }
    bw = E._blechpaket_richtwerte({}, {"geom": geom})
    check("Statornut-Kennzahlen berechnet",
          bw.get("statornut", {}).get("wicklungsart") == "hairpin"
          and bw["statornut"].get("zahn_breite_mm", 0) > 0, str(bw))
    check("Schmaler Zahn (< 4 mm) löst Schnittkanten-Hinweis aus",
          any("Schnittkantenschädigung" in h for h in bw.get("konstruktionshinweise", [])),
          str(bw.get("statornut")))
    check("Dünner Steg (< 1,5 mm) löst Steg-/Backlack-Hinweis aus",
          any("Backlack" in h for h in bw.get("konstruktionshinweise", [])),
          str(bw.get("magnettasche")))
    check("em_feld / festigkeit / luftspalt / temperatur tragen blechpaket_gestaltung",
          all("blechpaket_gestaltung" in fn({}, {"geom": geom})
              for fn in (E._em_field_data, E._luftspalt_data, E._festigkeit_data, E._temperatur_data)))

    print("2. sketch-to-prompt / platine-designer Bridge")
    check("sketch-to-prompt Verzeichnis & server.py gefunden",
          os.path.isfile(os.path.join(SB.DEFAULT_SKETCH_DIR, "sketch_to_prompt", "server.py")),
          SB.DEFAULT_SKETCH_DIR)

    with tempfile.TemporaryDirectory() as tmp:
        pdir = os.path.join(tmp, "proj1")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"label": "Testmotor", "geom": geom, "axial_len": 120,
                       "cooling": "water", "payload": {"v_dc": 800, "i_max": 450}}, f)
        with open(os.path.join(pdir, "results.json"), "w", encoding="utf-8") as f:
            json.dump({"summary": {"P_max_kW": 150, "T_peak_max_Nm": 320, "max_safe_rpm": 16000}}, f)
        ctx = SB.motor_ecad_context(pdir, "proj1")
        check("MCAD↔ECAD-Kontext extrahiert 800V / 450A / Ø200 mm",
              ctx["v_dc_V"] == 800 and ctx["i_max_A"] == 450 and ctx["statorOD_mm"] == 200
              and "800 V" in ctx["prompt_text"], str(ctx))

        # Simuliere gespeicherte Skizze + latest.txt
        sk_root = os.path.join(tmp, "_sketches")
        sk_item = os.path.join(sk_root, "2026-12-28_10-15-00")
        os.makedirs(sk_item)
        open(os.path.join(sk_item, "prompt.md"), "w", encoding="utf-8").write("# Sketch\nSteg verrunden\n")
        open(os.path.join(sk_item, "sketch.png"), "wb").write(b"\x89PNG\r\n")
        open(os.path.join(sk_root, "latest.txt"), "w", encoding="utf-8").write(sk_item + "\n")
        lat = SB._read_latest_sketch(sk_root)
        check("latest.txt wird gelesen",
              lat is not None and lat["has_image"] and "Steg verrunden" in lat["prompt_preview"],
              str(lat))

        # Flask Blueprint Routen-Test (wenn Flask installiert ist)
        try:
            from flask import Flask
            app = Flask(__name__)
            app.register_blueprint(SB.create_sketch_bridge_blueprint(
                projects_root=tmp,
                safe_name=lambda s: bool(s and "/" not in s),
                sketch_port=18765,  # freier Port für Offline-Test
            ))
            c = app.test_client()
            st = c.get("/sketch_bridge/status").get_json()
            check("GET /sketch_bridge/status liefert verfügbar & URLs",
                  st["available"] is True and ":18765/designer" in st["url_designer"], str(st))
            mc = c.get("/sketch_bridge/motor_context/proj1").get_json()
            check("GET /sketch_bridge/motor_context/<pid> OK", mc["v_dc_V"] == 800)
            ad = c.post("/sketch_bridge/adopt", json={"project_id": "proj1"}).get_json()
            check("POST /sketch_bridge/adopt übernimmt Skizze + AUFTRAG.md",
                  ad.get("ok") is True and os.path.isfile(os.path.join(pdir, "AUFTRAG.md")), str(ad))
            dk = c.get("/doku/blechpaket?raw=1")
            check("GET /doku/blechpaket liefert Fachdossier",
                  dk.status_code == 200 and "IEC 60404-8-4" in dk.get_data(as_text=True))
        except ImportError:
            print("  — Flask-Blueprint-Teil übersprungen (kein flask im System-Python)")

    print("3. Leistungselektronik-Generator (ema_leistungselektronik)")
    import ema_leistungselektronik as LE
    with tempfile.TemporaryDirectory() as tmp2:
        for label, vdc, imax, exp_cls, exp_clr in (
            ("lv48", 48, 120, "LV", 2.0),
            ("hv400", 400, 400, "HV-400V", 4.5),
            ("hv800", 800, 600, "HV-800V", 8.0),
        ):
            pd = os.path.join(tmp2, label)
            os.makedirs(pd)
            g = dict(geom, inverterVdc=vdc, inverterImax=imax, inverterAnzahl=2)
            with open(os.path.join(pd, "meta.json"), "w", encoding="utf-8") as f:
                json.dump({"label": f"Motor_{label}", "geom": g, "axial_len": 140, "cooling": "water"}, f)
            pkg = LE.build_inverter_project(pd, label, layout_mode="tube_radial")
            check(f"{label}: Spannungsklasse {exp_cls} + Clearance {exp_clr} mm",
                  exp_cls in pkg["inverter_class"]["klasse"]
                  and pkg["inverter_class"]["clearance_mm"] == exp_clr,
                  str(pkg["inverter_class"]))
            comps = pkg["design"]["components"]
            fets = [c for c in comps if c["type"] == "MOSFET"]
            drvs = [c for c in comps if c["type"] == "DRV"]
            boards = {c["board"] for c in comps}
            check(f"{label}: echte B6-Brücke (6 MOSFETs, 3 Treiber, 3 Platinen P1/P2/P3)",
                  len(fets) == 6 and len(drvs) == 3 and boards == {"P1", "P2", "P3"},
                  f"fets={len(fets)}, drvs={len(drvs)}, boards={boards}")
            check(f"{label}: Rohranordnung übernimmt Stator-OD ({geom['statorOD']} mm)",
                  pkg["design"]["arrangement"]["tube"]["od_mm"] == geom["statorOD"])
            check(f"{label}: V-Modell-Projektkarte mit 6 Wunschbauteilen",
                  len(pkg["card"]["wish_parts"]) == 6 and "2 parallele Module" in pkg["card"]["requirements"])
            # DRC-geprüftes 4-Lagen-HV/LV-Zonen-PCB über ALLE Spannungsklassen prüfen
            pcb_s = LE.compute_structured_pcb_layout(pkg["design"])
            pm = pcb_s["metrics"]
            check(f"{label}: PCB-DRC 0 Kollisionen & HV/LV >= {exp_clr} mm",
                  pcb_s["ok"] is True and pm["drc_ok"] is True
                  and pm["drc_overlaps"] == 0 and pm["min_hv_lv_gap_mm"] >= exp_clr
                  and len(pcb_s["pours"]) >= 6 and len(pcb_s["tracks"]) >= 20
                  and len(pcb_s["vias"]) >= 40 and len(pcb_s["slots"]) >= 2,
                  str(pm))
            if label in ("hv400", "hv800"):
                # Live-Grafik-Renderer (Schritt 1..3 für rechtes Agenten-Lauffenster) prüfen
                p_arr = LE.render_arrangement_png(pkg["design"], os.path.join(pd, "charts", "platine_anordnung.png"))
                p_sch = LE.render_schematic_png(pkg["design"], os.path.join(pd, "charts", "platine_schaltplan.png"), beautified=True)
                p_pcb = LE.render_pcb_png(pcb_s, pkg["design"], os.path.join(pd, "charts", "platine_pcb.png"))
                for lbl_p, fp in (("Anordnung", p_arr), ("Schaltplan", p_sch), ("PCB", p_pcb)):
                    with open(fp, "rb") as f:
                        hdr = f.read(8)
                    check(f"{label}: PNG-Renderer {lbl_p} erzeugt gültiges PNG",
                          hdr == b"\x89PNG\r\n\x1a\n" and os.path.getsize(fp) > 5000,
                          f"{fp} ({os.path.getsize(fp)} B)")
            if label == "hv400":
                # Rückwärtskompatibilität für minimale/externe PCB-Dicts prüfen
                mock_pcb = {
                    "ok": True, "board_w_mm": 120.0, "board_h_mm": 80.0,
                    "items": [
                        {"ref": "Q_UH", "x_mm": 25, "y_mm": 25, "is_hv": True, "domain": "HV_POWER", "bbox": [20, 20, 30, 30]},
                        {"ref": "U1", "x_mm": 95, "y_mm": 50, "is_hv": False, "domain": "LV_CTRL", "bbox": [88, 42, 102, 58]},
                    ],
                    "holes": [{"x_mm": 5, "y_mm": 5}],
                    "ratsnest": [{"x1": 25, "y1": 25, "x2": 95, "y2": 50}],
                    "metrics": {"min_hv_lv_gap_mm": 6.2, "hv_target_mm": 4.5, "ratsnest_before_mm": 300, "ratsnest_after_mm": 180},
                }
                p_mock = LE.render_pcb_png(mock_pcb, pkg["design"], os.path.join(pd, "charts", "platine_pcb_mock.png"))
                with open(p_mock, "rb") as f:
                    hdr = f.read(8)
                check("PNG-Renderer PCB Legacy-Fallback OK",
                      hdr == b"\x89PNG\r\n\x1a\n" and os.path.getsize(p_mock) > 5000)
            if label == "hv800":
                import shutil as _sh
                if _sh.which("blender"):
                    p_3d = LE.render_pcb_3d_png(
                        pcb_s, pkg["design"], os.path.join(pd, "charts", "platine_pcb_3d.png"),
                        samples=16, res_x=480, res_y=300,
                    )
                    with open(p_3d, "rb") as f:
                        hdr3 = f.read(8)
                    check("hv800: Blender-3D-PCB-Render erzeugt gültiges PNG",
                          hdr3 == b"\x89PNG\r\n\x1a\n" and os.path.getsize(p_3d) > 15000,
                          f"{p_3d} ({os.path.getsize(p_3d)} B)")

    print("4. CLI-Verben platine & wissen registriert")
    import cae_cli
    parser = cae_cli.build_parser()
    a_pl = parser.parse_args(["platine", "--projekt", "last", "--aktion", "status"])
    check("cae_cli.py platine Subparser aktiv", a_pl.fn is cae_cli.cmd_platine and a_pl.layout == "rohr")
    a_wi = parser.parse_args(["wissen", "--projekt", "last", "--aktion", "diagnose"])
    check("cae_cli.py wissen Subparser aktiv", a_wi.fn is cae_cli.cmd_wissen)

    print()
    if FEHLER:
        print(f"{len(FEHLER)} FEHLGESCHLAGEN: {FEHLER}")
        return 1
    print("ALLE SKETCH-BRIDGE & BLECHPAKET-TESTS OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
