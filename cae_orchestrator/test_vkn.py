"""Offline- & Integrations-Tests für VKN-Engine (ema_vkn.py) und Hintergrund-Autopilot (ema_vkn_runner.py)."""

import json
import os
import sys
import tempfile
import time

import ema_vkn as VKN
import ema_vkn_runner as VR
import ema_wissensgraph as WG

FEHLER = []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        print(f"  ✓ {name}")
    else:
        FEHLER.append(name)
        print(f"  ✗ {name}  {detail}")


def _write_json(path: str, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def main() -> int:
    print("1. VKN-Aufbau, Auto-Sync & Feedback-Loop-Erkennung")
    with tempfile.TemporaryDirectory() as tmp:
        # 1a) Leeres Projekt -> V00-ZIEL ist startbereit
        p_empty = os.path.join(tmp, "proj_leer")
        os.makedirs(p_empty)
        v0 = VKN.sync_from_project(p_empty, scope="standard", save=True)
        km0 = {k["id"]: k for k in v0["knoten"]}
        check("8 VKN-Knoten und 3 Feedback-Loops angelegt",
              len(v0["knoten"]) == 8 and len(v0["feedback_loops"]) == 3)
        check("Leeres Projekt: V00-ZIEL startbereit, V50-EM3D im Scope 'standard' übersprungen",
              km0["V00-ZIEL"]["status"] == "startbereit" and km0["V50-EM3D"]["status"] == "uebersprungen",
              str({k: v["status"] for k, v in km0.items()}))

        # 1b) Projekt mit Rotor-SF < 1,5 -> V30-MECH löst LOOP-01 (nach V20-ELMAG) aus
        p_loop = os.path.join(tmp, "proj_loop")
        os.makedirs(p_loop)
        _write_json(os.path.join(p_loop, "project.json"), {"id": "proj_loop", "label": "Loop-Motor", "notes": "80 kW"})
        _write_json(os.path.join(p_loop, "meta.json"), {
            "geom": {"machineType": "pmsm", "p": 4, "slots": 48, "statorOD": 220, "rotorOD": 145, "shaftD": 45}
        })
        _write_json(os.path.join(p_loop, "results.json"), {
            "summary": {"P_max_kW": 82.0, "T_peak_max_Nm": 210.0, "safety_factor_fem": 1.15, "T_winding_max_C": 120.0}
        })
        v1 = VKN.sync_from_project(p_loop, scope="standard", save=True)
        km1 = {k["id"]: k for k in v1["knoten"]}
        lp1 = next(x for x in v1["feedback_loops"] if x["id"] == "LOOP-01")
        check("SF=1.15 < 1.50 markiert V30-MECH als nachgefordert und aktiviert LOOP-01",
              km1["V30-MECH"]["status"] == "nachgefordert" and lp1["aktiv"] is True,
              f"status={km1['V30-MECH']['status']}, lp={lp1}")
        ready_lp = VKN.next_ready_nodes(v1)
        check("next_ready_nodes priorisiert Rücksprung-Ziel V20-ELMAG",
              bool(ready_lp) and ready_lp[0]["id"] == "V20-ELMAG", str([r["id"] for r in ready_lp]))

        brief = VKN.build_subagent_brief(p_loop, v1, "V20-ELMAG", user_goal="80 kW Dauerleistung")
        check("Subagenten-Brief enthält Rolle, aktive Rückkopplung & Ziel",
              "Elmag- & Blechpaket-Subagent" in brief["system_prompt"]
              and "LOOP-01" in brief["task_prompt"]
              and "80 kW Dauerleistung" in brief["task_prompt"])

        # 1c) Wissensgraph koppelt vkn.json + aktiven Loop ein
        wg = WG.collect_graph(p_loop)
        wg_ids = {n["id"] for n in wg["nodes"]}
        check("Wissensgraph übernimmt VKN-PLAN & aktiven Loop-Befund BEF-LOOP-01",
              "VKN-PLAN" in wg_ids and "BEF-LOOP-01" in wg_ids, str(sorted(wg_ids)))

        print("2. REFA-PNG-Renderer & Offline-HTML-Export")
        png = VKN.render_vkn_status_png(v1, os.path.join(p_loop, "charts", "vkn_status.png"))
        with open(png, "rb") as f:
            hdr = f.read(8)
        check("render_vkn_status_png liefert gültiges PNG", hdr == b"\x89PNG\r\n\x1a\n" and os.path.getsize(png) > 5000)
        html_out = VKN.export_html(p_loop)
        html_txt = open(html_out, encoding="utf-8").read()
        check("export_html erzeugt Offline-VKN-HTML",
              os.path.isfile(html_out) and 'id="vkn-data"' in html_txt and "const INTERACTIVE = false;" in html_txt)

        print("3. Autonomer Hintergrund-Autopilot (Direkt-Modus) & Flask-Blueprint")
        p_ok = os.path.join(tmp, "proj_ok")
        os.makedirs(os.path.join(p_ok, "charts"))
        _write_json(os.path.join(p_ok, "project.json"), {
            "id": "proj_ok", "label": "OK-Motor", "notes": "100 kW",
            "evolution": [{"action": "inverter_ecad", "ref": "inverter_proj_ok"}],
        })
        _write_json(os.path.join(p_ok, "meta.json"), {
            "geom": {"machineType": "pmsm", "p": 4, "slots": 48, "statorOD": 220, "rotorOD": 145, "shaftD": 45, "axialLen": 120}
        })
        _write_json(os.path.join(p_ok, "results.json"), {
            "summary": {
                "P_max_kW": 102.0, "T_peak_max_Nm": 250.0, "safety_factor_fem": 2.2,
                "max_safe_rpm": 14000.0, "T_winding_max_C": 125.0, "T_magnet_max_C": 110.0,
            },
            "em": {"ok": True}, "thermal": {"ok": True},
        })
        open(os.path.join(p_ok, "motor.FCStd"), "wb").write(b"PK")
        open(os.path.join(p_ok, "charts", "platine_schaltplan.png"), "wb").write(b"\x89PNG\r\n\x1a\n")

        # V70-QS allein ist startbereit -> Hintergrund-Autopilot führt es vollautomatisch aus!
        runner = VR.start_autopilot(p_ok, scope="standard", engine="direkt", single_node="V70-QS")
        t0 = time.time()
        while runner.running and (time.time() - t0) < 15.0:
            time.sleep(0.15)
        st = runner.status_dict(ab=0)
        check("Hintergrund-Autopilot beendet sauber & erzeugt wissensgraph.html + vkn_status.png",
              not runner.running and runner.finished
              and os.path.isfile(os.path.join(p_ok, "wissensgraph.html"))
              and os.path.isfile(os.path.join(p_ok, "charts", "vkn_status.png"))
              and any(e["art"] == "fertig" for e in st["events"]),
              str([(e["art"], e["knoten"]) for e in st["events"]]))

        try:
            from flask import Flask
            app = Flask(__name__)
            app.register_blueprint(VR.create_vkn_blueprint(
                projects_root=tmp, safe_name=lambda s: bool(s and "/" not in s),
            ))
            c = app.test_client()
            r_html = c.get("/project/proj_ok/vkn")
            check("GET /project/<pid>/vkn liefert interaktives HTML",
                  r_html.status_code == 200 and "const INTERACTIVE = true;" in r_html.get_data(as_text=True))
            r_dat = c.get("/project/proj_ok/vkn/data?scope=komplett").get_json()
            check("GET /project/<pid>/vkn/data akzeptiert Scope", r_dat["meta"]["scope"] == "komplett")
            r_st = c.get("/project/proj_ok/vkn/status?ab=0").get_json()
            check("GET /project/<pid>/vkn/status liefert Events & VKN", r_st["ok"] is True and len(r_st["events"]) >= 2)
            r_ea = c.post("/project/proj_ok/vkn/edge_action", json={
                "von": "V20-ELMAG", "nach": "V30-MECH", "aktion": "pruefe", "notiz": "OK",
            }).get_json()
            check("POST /project/<pid>/vkn/edge_action OK", r_ea.get("ok") is True)
            r_ex = c.post("/project/proj_ok/vkn/export").get_json()
            check("POST /project/<pid>/vkn/export OK", r_ex.get("ok") is True and r_ex.get("bytes", 0) > 5000)
        except ImportError:
            print("  — Flask-Teil übersprungen (kein flask im System-Python)")

        print("4. CLI-Verb plan registriert")
        import cae_cli
        p = cae_cli.build_parser()
        a = p.parse_args(["plan", "--projekt", "last", "--aktion", "auto", "--modus", "auto"])
        check("cae_cli.py plan Subparser aktiv", a.fn is cae_cli.cmd_plan and a.scope == "standard")

    print()
    if FEHLER:
        print(f"{len(FEHLER)} FEHLGESCHLAGEN: {FEHLER}")
        return 1
    print("ALLE VKN- & AUTOPILOT-TESTS OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
