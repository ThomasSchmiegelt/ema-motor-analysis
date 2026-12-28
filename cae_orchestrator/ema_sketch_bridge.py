"""Integration von `sketch-to-prompt` (3D-STL-Sketcher) und `platine-designer`
(H/V-Schaltplan, KiCad 9/10, Rohranordnung) in den `cae_orchestrator`.

Zweck:
- Verwaltet den lokalen HTTP-Dienst aus `/home/cae/cae_projekte/hermes/sketch-to-prompt`
  (konfigurierbar via ``CAE_SKETCH_DIR`` / ``CAE_SKETCH_PORT``, Standard ``127.0.0.1:8765``).
- Exportiert das 3D-CAD des aktiven Motor-Projekts (``motor.FCStd``) als getrennte
  Bauteil-STLs (Stator, Rotor, Magnete, Wicklung, Welle) direkt in den `models`-Ordner
  des 3D-Sketchers — so kann direkt auf Blechpaket, Magnettaschen und Nuten gezeichnet werden.
- Stellt MCAD↔ECAD-Motordaten (Spannung, Strom, Stator-Ø, Polzahl) als Vorlage für den
  Platinendesigner (Inverter, Gate-Treiber, Sensor-/Rohrplatinen) bereit.
- Übernimmt gespeicherte Skizzen/Platinen-Übergaben (``latest.txt``) mit 1 Klick ins aktive
  CAE-Projekt (``<projekt>/sketches/<zeit>/`` + Eintrag in ``AUFTRAG.md`` / ``project.json``).
- Liefert das Fachdossier ``doku/magnettaschen_und_nuten_blechpaket.md`` unter ``/doku/blechpaket``.
"""

from __future__ import annotations

import html
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from flask import Blueprint, Response, jsonify, request

DEFAULT_SKETCH_DIR = os.environ.get(
    "CAE_SKETCH_DIR", "/home/cae/cae_projekte/hermes/sketch-to-prompt"
)
DEFAULT_SKETCH_PORT = int(os.environ.get("CAE_SKETCH_PORT", "8765"))
DEFAULT_FREECAD_CMD = os.environ.get(
    "FREECAD_CMD",
    os.path.expanduser("~/freecad_1.1_quellcode/build/release/bin/FreeCADCmd"),
)


def _probe_sketch_server(port: int, timeout: float = 1.5) -> dict | None:
    """Fragt GET http://127.0.0.1:<port>/config ab; liefert JSON-Dict oder None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/config", timeout=timeout) as r:
            if r.status == 200:
                return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None
    return None


def _read_latest_sketch(*candidate_dirs: str) -> dict | None:
    """Liest die neueste Skizzen-/Platinen-Übergabe aus ``latest.txt``."""
    for base in candidate_dirs:
        if not base:
            continue
        lp = os.path.join(base, "latest.txt")
        if not os.path.isfile(lp):
            continue
        try:
            folder = Path(lp).read_text(encoding="utf-8").strip().splitlines()[-1].strip()
        except (OSError, IndexError):
            continue
        if not folder or not os.path.isdir(folder):
            continue
        p = Path(folder)
        prompt_path = p / "prompt.md"
        prompt_txt = prompt_path.read_text(encoding="utf-8", errors="replace") if prompt_path.is_file() else ""
        files = sorted(x.name for x in p.iterdir() if x.is_file())
        return {
            "folder": str(p.resolve()),
            "name": p.name,
            "latest_txt": lp,
            "files": files,
            "has_image": (p / "sketch.png").is_file(),
            "has_boards": (p / "boards_plan.json").is_file() or (p / "arrangement.json").is_file(),
            "prompt_preview": prompt_txt[:400],
        }
    return None


def _build_fcstd_to_stl_script(fcstd_path: str, out_dir: str) -> str:
    """Erzeugt ein kompaktes FreeCADCmd-Skript zum STL-Export nach Baugruppen."""
    return f"""\
import FreeCAD as App
import Part
import MeshPart
import json as _j
import os as _os

_os.makedirs({out_dir!r}, exist_ok=True)
doc = App.openDocument({fcstd_path!r})

def _gruppe(nm):
    s = str(nm or "")
    sl = s.lower()
    if sl == "shaft" or "welle" in sl:
        return "shaft"
    if sl == "rotor" or "laeufer" in sl:
        return "rotor"
    if sl == "stator" or "staender" in sl:
        return "stator"
    if sl.startswith("magnet"):
        return "magnets"
    if sl.startswith("pin_") or sl.startswith("coil") or "winding" in sl or "wickl" in sl:
        return "winding"
    return "other"

buckets = {{}}
for obj in doc.Objects:
    shp = getattr(obj, "Shape", None)
    if shp is None or shp.isNull() or len(getattr(shp, "Solids", [])) == 0:
        continue
    g = _gruppe(obj.Name)
    buckets.setdefault(g, []).append(shp)

exported = {{}}
for key, shapes in buckets.items():
    if not shapes:
        continue
    comp = Part.makeCompound(shapes) if len(shapes) > 1 else shapes[0]
    fpath = _os.path.join({out_dir!r}, key + ".stl")
    try:
        mesh = MeshPart.meshFromShape(
            Shape=comp, LinearDeflection=0.35, AngularDeflection=0.35, Relative=False
        )
        mesh.write(fpath)
        exported[key] = key + ".stl"
    except Exception:
        try:
            comp.exportStl(fpath)
            exported[key] = key + ".stl"
        except Exception as e2:
            print("STL_ERR:" + key + ":" + str(e2))

print("SKETCH_STL_PARTS:" + _j.dumps(exported, ensure_ascii=False))
"""


def export_motor_stls(
    project_dir: str,
    models_root: str,
    project_id: str,
    freecad_cmd: str = DEFAULT_FREECAD_CMD,
    timeout: int = 120,
) -> dict:
    """Exportiert ``motor.FCStd`` eines Projekts als Bauteil-STLs für `sketch-to-prompt`."""
    fcstd = os.path.join(project_dir, "motor.FCStd")
    if not os.path.isfile(fcstd):
        return {
            "ok": False,
            "error": "Kein motor.FCStd in diesem Projekt — zuerst CAD erzeugen (Tab ④ Berechnung / CAD-Vorschau).",
        }
    if not os.path.isfile(freecad_cmd):
        return {
            "ok": False,
            "error": f"FreeCADCmd nicht gefunden ({freecad_cmd}).",
        }

    out_dir = os.path.join(models_root, project_id)
    os.makedirs(out_dir, exist_ok=True)
    script = _build_fcstd_to_stl_script(fcstd, out_dir)
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
        tf.write(script)
        script_path = tf.name

    try:
        proc = subprocess.run(
            [freecad_cmd, script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        parts = {}
        for line in (proc.stdout or "").splitlines():
            if line.startswith("SKETCH_STL_PARTS:"):
                try:
                    parts = json.loads(line.split("SKETCH_STL_PARTS:", 1)[1].strip())
                except ValueError:
                    pass
        if not parts:
            # Fallback: tatsächlich vorhandene STL-Dateien im Zielordner prüfen
            for fn in sorted(os.listdir(out_dir)):
                if fn.lower().endswith(".stl"):
                    parts[os.path.splitext(fn)[0]] = fn
        if not parts:
            tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-400:]
            return {"ok": False, "error": f"STL-Export lieferte keine Teile: {tail}"}
        return {"ok": True, "model": project_id, "parts": parts, "stl_dir": out_dir}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"FreeCAD-STL-Export Timeout nach {timeout} s"}
    except OSError as e:
        return {"ok": False, "error": f"FreeCADCmd-Start fehlgeschlagen: {e}"}
    finally:
        try:
            os.unlink(script_path)
        except OSError:
            pass


def motor_ecad_context(project_dir: str, project_id: str) -> dict:
    """Liest die für den Platinendesigner relevanten MCAD↔ECAD-Eckdaten des Motors."""
    meta, res = {}, {}
    mp = os.path.join(project_dir, "meta.json")
    rp = os.path.join(project_dir, "results.json")
    if os.path.isfile(mp):
        try:
            with open(mp, encoding="utf-8") as f:
                meta = json.load(f) or {}
        except (OSError, ValueError):
            pass
    if os.path.isfile(rp):
        try:
            with open(rp, encoding="utf-8") as f:
                res = json.load(f) or {}
        except (OSError, ValueError):
            pass

    geom = meta.get("geom") or (meta.get("payload") or {}).get("geom") or {}
    payload = meta.get("payload") or {}
    summ = res.get("summary") or {}
    v_dc = payload.get("v_dc") or (payload.get("inverter") or {}).get("v_dc") or 400
    i_max = payload.get("i_max") or (payload.get("inverter") or {}).get("i_max") or 400
    stator_od = geom.get("statorOD")
    shaft_d = geom.get("shaftD")
    axial = meta.get("axial_len") or geom.get("axialLen")
    poles = int(geom.get("p", 0) or 0) * 2
    slots = geom.get("slots")
    cooling = meta.get("cooling") or payload.get("cooling") or ""
    p_max = summ.get("P_max_kW")
    t_peak = summ.get("T_peak_max_Nm")
    rpm_max = summ.get("max_safe_rpm") or geom.get("rpm_to")

    prompt_lines = [
        f"E-Maschinen-Kontext (Projekt {project_id}):",
        f"- Maschine: {poles} Pole / {slots} Nuten, Stator-Außen-Ø {stator_od} mm, Paketlänge {axial} mm, Welle-Ø {shaft_d} mm",
        f"- Elektrisch: DC-Zwischenkreis {v_dc} V, max. Phasenstrom {i_max} A"
        + (f", P_max ≈ {p_max} kW" if p_max is not None else "")
        + (f", T_max ≈ {t_peak} Nm" if t_peak is not None else ""),
        f"- Betrieb & Kühlung: n_max ≈ {rpm_max} 1/min, Kühlung: {cooling or 'k. A.'}",
        f"- Hinweis Rohranordnung (Platine um Motorgehäuse/Welle): Referenz-OD = {stator_od or shaft_d or 40} mm.",
    ]
    return {
        "project_id": project_id,
        "label": meta.get("label", project_id),
        "statorOD_mm": stator_od,
        "shaftD_mm": shaft_d,
        "axialLen_mm": axial,
        "poles": poles,
        "slots": slots,
        "v_dc_V": v_dc,
        "i_max_A": i_max,
        "P_max_kW": p_max,
        "T_peak_max_Nm": t_peak,
        "rpm_max": rpm_max,
        "cooling": cooling,
        "prompt_text": "\n".join(prompt_lines),
    }


def ensure_sketch_server_started(
    sketch_dir: str = DEFAULT_SKETCH_DIR,
    projects_root: str | None = None,
    sketch_port: int = DEFAULT_SKETCH_PORT,
    proc_holder: dict | None = None,
) -> tuple[bool, str]:
    """Startet ``sketch-to-prompt`` / ``platine-designer`` bei Bedarf lokal (ohne Server-Zwang)."""
    if _probe_sketch_server(sketch_port) is not None:
        return True, ""
    if not os.path.isdir(os.path.join(sketch_dir, "sketch_to_prompt")):
        return False, f"sketch-to-prompt nicht gefunden unter {sketch_dir}"
    proot = projects_root or os.path.expanduser("~/cae_projekte")
    models_root = os.path.join(proot, "_sketch_models")
    sketches_root = os.path.join(proot, "_sketches")
    os.makedirs(models_root, exist_ok=True)
    os.makedirs(sketches_root, exist_ok=True)
    env = os.environ.copy()
    pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{sketch_dir}:{pp}" if pp else sketch_dir
    cmd = [
        "python3", "-m", "sketch_to_prompt.server",
        models_root,
        "--out", sketches_root,
        "--host", "127.0.0.1",
        "--port", str(sketch_port),
        "--lang", "de",
        "--allow-empty",
    ]
    log_path = os.path.join(sketches_root, "sketch_server.log")
    try:
        logf = open(log_path, "ab")
        proc = subprocess.Popen(
            cmd,
            cwd=sketch_dir,
            env=env,
            stdout=logf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        if proc_holder is not None:
            proc_holder["proc"] = proc
    except OSError as e:
        return False, f"Start fehlgeschlagen: {e}"

    for _ in range(30):
        if _probe_sketch_server(sketch_port, timeout=0.5) is not None:
            return True, ""
        if proc.poll() is not None:
            return False, f"sketch-to-prompt beendet (Exit {proc.returncode}) — siehe {log_path}"
        time.sleep(0.2)
    return False, f"sketch-to-prompt antwortet nach 6 s nicht auf :{sketch_port}"


def create_sketch_bridge_blueprint(
    *,
    projects_root: str,
    safe_name: Callable[[str], bool],
    sketch_dir: str = DEFAULT_SKETCH_DIR,
    sketch_port: int = DEFAULT_SKETCH_PORT,
    freecad_cmd: str = DEFAULT_FREECAD_CMD,
) -> Blueprint:
    """Erstellt den Flask-Blueprint für `sketch-to-prompt`, `platine-designer` & Doku."""
    bp = Blueprint("ema_sketch_bridge", __name__)
    models_root = os.path.join(projects_root, "_sketch_models")
    sketches_root = os.path.join(projects_root, "_sketches")
    proc_holder: dict = {"proc": None}
    doku_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "doku")

    def _is_available() -> bool:
        return os.path.isfile(os.path.join(sketch_dir, "sketch_to_prompt", "server.py"))

    def _status_dict() -> dict:
        cfg = _probe_sketch_server(sketch_port)
        running = cfg is not None
        models = sorted((cfg.get("models") or {}).keys()) if running else []
        if not models and os.path.isdir(models_root):
            models = sorted(
                d for d in os.listdir(models_root)
                if os.path.isdir(os.path.join(models_root, d))
            )
        latest = _read_latest_sketch(
            sketches_root, os.path.join(sketch_dir, "sketches")
        )
        return {
            "available": _is_available(),
            "running": running,
            "managed": proc_holder["proc"] is not None and proc_holder["proc"].poll() is None,
            "sketch_dir": sketch_dir,
            "port": sketch_port,
            "models_dir": models_root,
            "sketches_dir": sketches_root,
            "url_sketch": f"http://127.0.0.1:{sketch_port}/",
            "url_designer": f"http://127.0.0.1:{sketch_port}/designer",
            "models": models,
            "latest_sketch": latest,
        }

    def _ensure_started() -> tuple[bool, str]:
        return ensure_sketch_server_started(
            sketch_dir=sketch_dir,
            projects_root=projects_root,
            sketch_port=sketch_port,
            proc_holder=proc_holder,
        )

    @bp.route("/sketch_bridge/status")
    def sketch_bridge_status():
        return jsonify(_status_dict())

    @bp.route("/sketch_bridge/start", methods=["POST"])
    def sketch_bridge_start():
        ok, err = _ensure_started()
        st = _status_dict()
        st["ok"] = ok
        if err:
            st["error"] = err
        return jsonify(st), (200 if ok else 500)

    @bp.route("/sketch_bridge/stop", methods=["POST"])
    def sketch_bridge_stop():
        proc = proc_holder.get("proc")
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            proc_holder["proc"] = None
            return jsonify({"ok": True, "stopped": True})
        return jsonify({"ok": True, "stopped": False, "note": "kein verwalteter Prozess aktiv"})

    @bp.route("/sketch_bridge/export_motor", methods=["POST"])
    def sketch_bridge_export_motor():
        body = request.get_json(silent=True) or {}
        pid = str(body.get("project_id") or "").strip()
        if not pid or not safe_name(pid):
            return jsonify({"ok": False, "error": "ungültige Projektkennung"}), 400
        proj = os.path.join(projects_root, pid)
        if not os.path.isdir(proj):
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        res = export_motor_stls(proj, models_root, pid, freecad_cmd=freecad_cmd)
        if not res.get("ok"):
            return jsonify(res), 400
        if body.get("autostart", True):
            _ensure_started()
        res["status"] = _status_dict()
        return jsonify(res)

    @bp.route("/sketch_bridge/motor_context/<pid>")
    def sketch_bridge_motor_context(pid: str):
        if not safe_name(pid):
            return jsonify({"error": "ungültige Projektkennung"}), 403
        proj = os.path.join(projects_root, pid)
        if not os.path.isdir(proj):
            return jsonify({"error": "Projekt nicht gefunden"}), 404
        return jsonify(motor_ecad_context(proj, pid))

    @bp.route("/sketch_bridge/build_inverter", methods=["POST"])
    def sketch_bridge_build_inverter():
        """Baut aus dem aktiven E-Maschinen-Projekt eine komplette 3-Phasen-B6-Leistungselektronik
        im Platinendesigner (Projektkarte + V-Modell + Schaltplan + 3-Platinen-Anordnung)."""
        body = request.get_json(silent=True) or {}
        pid = str(body.get("project_id") or "").strip()
        if not pid or not safe_name(pid):
            return jsonify({"ok": False, "error": "ungültige Projektkennung"}), 400
        proj = os.path.join(projects_root, pid)
        if not os.path.isdir(proj):
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404

        ok, err = _ensure_started()
        if not ok:
            return jsonify({"ok": False, "error": err}), 500

        import ema_leistungselektronik as LE
        layout_mode = str(body.get("layout_mode") or "tube_radial").strip()
        custom_name = str(body.get("project_name") or "").strip() or None
        try:
            res = LE.execute_inverter_build(
                proj, pid,
                sketch_port=sketch_port,
                layout_mode=layout_mode,
                project_name=custom_name,
                beautify=bool(body.get("beautify", True)),
                optimize_pcb=bool(body.get("optimize_pcb", True)),
                render_charts=bool(body.get("render_charts", True)),
            )
        except Exception as e:
            return jsonify({"ok": False, "error": f"Leistungselektronik-Bau fehlgeschlagen: {e}"}), 502

        return jsonify(res)

    @bp.route("/sketch_bridge/adopt", methods=["POST"])
    def sketch_bridge_adopt():
        """Übernimmt die letzte Skizze/Platinen-Übergabe ins aktive CAE-Projekt."""
        body = request.get_json(silent=True) or {}
        pid = str(body.get("project_id") or "").strip()
        if not pid or not safe_name(pid):
            return jsonify({"ok": False, "error": "ungültige Projektkennung"}), 400
        proj = os.path.join(projects_root, pid)
        if not os.path.isdir(proj):
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        latest = _read_latest_sketch(
            sketches_root, os.path.join(sketch_dir, "sketches")
        )
        if not latest:
            return jsonify({"ok": False, "error": "Keine Skizze/Platinen-Übergabe gefunden (erst im Tool senden)."}), 404
        src = latest["folder"]
        dst_dir = os.path.join(proj, "sketches", latest["name"])
        os.makedirs(os.path.dirname(dst_dir), exist_ok=True)
        if os.path.exists(dst_dir):
            dst_dir = dst_dir + "_" + time.strftime("%H%M%S")
        shutil.copytree(src, dst_dir)
        # Kurze Spur in Projektakte & AUFTRAG.md
        art = "Platinen-Übergabe" if latest.get("has_boards") else "3D-Skizze"
        rel_ref = os.path.relpath(dst_dir, proj)
        try:
            auftrag = os.path.join(proj, "AUFTRAG.md")
            eintrag = (
                f"\n- **{time.strftime('%Y-%m-%d %H:%M')}** ({art} übernommen: `{rel_ref}`): "
                + (latest.get("prompt_preview") or "").replace("\n", " ")[:200]
                + "\n"
            )
            with open(auftrag, "a", encoding="utf-8") as f:
                f.write(eintrag)
        except OSError:
            pass
        try:
            import ema_projekt
            ema_projekt.append_evolution(proj, {
                "action": "sketch_adopt",
                "ref": rel_ref,
                "note": f"{art} aus sketch-to-prompt übernommen",
            })
        except Exception:
            pass
        return jsonify({"ok": True, "adopted_to": dst_dir, "rel": rel_ref, "files": latest["files"]})

    # ── Fachdossier Blechpaket-Gestaltung (Magnettaschen & Statornuten) ─────

    @bp.route("/doku/blechpaket")
    def doku_blechpaket():
        pfad = os.path.join(doku_dir, "magnettaschen_und_nuten_blechpaket.md")
        if not os.path.isfile(pfad):
            return jsonify({"error": "Dossier nicht gefunden"}), 404
        md = Path(pfad).read_text(encoding="utf-8")
        if request.args.get("raw") == "1":
            return Response(md, mimetype="text/markdown; charset=utf-8")
        esc = html.escape(md)
        page = f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<title>Fachrecherche: Magnettaschen &amp; Statornuten</title>
<style>body{{background:#12151a;color:#dce8f4;font-family:system-ui,sans-serif;max-width:960px;margin:24px auto;padding:0 18px;line-height:1.55}}
a{{color:#7db9e8}} pre{{white-space:pre-wrap;font-family:ui-monospace,monospace;font-size:.86rem;background:#1a1e26;padding:18px;border-radius:8px;border:1px solid #2e3644}}</style>
</head><body><div style="margin-bottom:12px"><a href="/doku/blechpaket?raw=1">⬇ Roh-Markdown</a></div>
<pre>{esc}</pre></body></html>"""
        return Response(page, mimetype="text/html; charset=utf-8")

    return bp
