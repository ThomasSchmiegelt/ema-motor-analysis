"""E-Maschinen Analyse-Server: serves ema.html + full analysis pipeline."""

import json, os, queue, threading, time, urllib.error


def _fix_fontconfig_env():
    """Setzt FONTCONFIG_FILE/PATH auf die System-Config, falls sie leer/ungültig sind.
    Die pixi/conda-Umgebungen (FreeCAD/CCX) exportieren FONTCONFIG_FIL="" → libfontconfig
    meldet dann bei JEDEM Unterprozess (FreeCAD/Blender/Elmer/matplotlib) »Cannot load default
    config file: No such file: (null)«. Wir setzen die Variablen VOR allen weiteren Imports auf
    die vorhandene System-Config; da alle Runner env=os.environ.copy() nutzen, erben die
    Unterprozesse die Korrektur (verifiziert: pixi überschreibt einen gesetzten Wert nicht)."""
    sys_conf = "/etc/fonts/fonts.conf"
    if os.path.exists(sys_conf):
        if not (os.environ.get("FONTCONFIG_FILE") or "").strip():
            os.environ["FONTCONFIG_FILE"] = sys_conf
        if not (os.environ.get("FONTCONFIG_PATH") or "").strip():
            os.environ["FONTCONFIG_PATH"] = os.path.dirname(sys_conf)


_fix_fontconfig_env()

from flask import Flask, request, jsonify, send_from_directory, send_file, Response

# Standardmodell der Toolchain — EINE Quelle (ema_report), damit ein Modellwechsel
# nicht an fuenf Routen einzeln nachgezogen werden muss. Ueber CAE_LLM_MODEL setzbar.
from ema_report import DEFAULT_MODEL as LLM_MODEL

app = Flask(__name__, static_folder=os.path.dirname(__file__))

WORKSPACE = os.path.join(os.path.dirname(__file__), "workspace")
PROJECTS_ROOT = os.path.expanduser("~/cae_projekte")
os.makedirs(WORKSPACE, exist_ok=True)
os.makedirs(PROJECTS_ROOT, exist_ok=True)

_state  = {"status": "idle", "progress": 0, "log": [],
           "results": None, "project_dir": None, "project_id": None}
# Field animation frames (base64 PNG) keyed by mode bucket: rotate/react/load.
_frames = {"rotate": [], "react": [], "load": []}
# mode bucket → on-disk subdir (must match ema_pipeline.FIELD_SUBDIRS)
FIELD_SUBDIRS = {"rotate": "frames", "react": "frames_react", "load": "frames_load"}

# Report generation state (separate from analysis pipeline)
_report_state = {"status": "idle", "progress": 0, "log": [],
                 "pdf_path": None, "project_id": None}

# Target-value optimisation state (LLM-steered fast search)
_opt_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}

# KI-Auslegung (Designer): LLM entwirft komplette Maschinen (Maße + gezeichnete Geometrie)
_design_state     = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
# Per-Magnet-Fein-Optimierung eines gezeichneten Custom-Designs
_design_opt_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}

# Getriebeauslegung (Verb ``getriebe``, Reiter ⚙ Getriebe). Eigener Zustand wie
# jede andere Stufe -- die Auslegung selbst kostet Millisekunden, der Feldlauf
# fuer die magnetisch zulaessige Wellenbohrung aber Sekunden und die Zeichnung
# einen FreeCAD-Start. ``_rechnet`` findet ihn automatisch (Muster ``_*_state``).
_getriebe_state = {"status": "idle", "progress": 0, "log": [], "result": None,
                   "error": None}

# Parameter-study state (one parameter swept at a fixed speed, fast evaluator)
_study_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
# Field-line frames/video of the most recent parameter study (overwritten each run)
# Wurzel fuer Parameterstudien OHNE gebundenes Projekt. Bis zum 12.09.2026 war
# das der EINE Ordner, in den ALLE Studien schrieben — die zweite ueberschrieb
# die Bilder und das Video der ersten, und das Ergebnis selbst lag ueberhaupt
# nur im Serverspeicher. Jetzt liegt je Studie ein Unterordner darin bzw., wenn
# ein Projekt gebunden ist, unter `<projekt>/parameterstudien/`.
STUDY_FIELD_DIR = os.path.join(PROJECTS_ROOT, "_paramstudy")
os.makedirs(STUDY_FIELD_DIR, exist_ok=True)
# Ordner der zuletzt gelaufenen Studie (fuer /param_study/csv|video ohne Kennung)
_study_ordner = {"wurzel": STUDY_FIELD_DIR, "kennung": None, "pfad": None}

# Geometry-only CAD preview + smoke-test state (staged workflow, separate threads)
_cad_state   = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
_smoke_state = {"status": "idle", "progress": 0, "log": [], "result": None,
                "error": None, "cad": False}

# STEP-Import: erkennt Magnetlage aus einer hochgeladenen Motor-STEP, schreibt
# motor.FCStd (Rotor benannt) und liefert die erkannte Geometrie an den Designer.
_import_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}

# Echte 3D-Magnetfeldberechnung (Elmer FEM): On-Demand-Job neben dem 2D-Pfad.
_em3d_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
# Abbruch-Flag (mutabel, damit der Worker-Thread die Änderung sieht): /em3d/abort setzt es +
# killt den laufenden ElmerSolver; der Sweep-Loop fragt es zwischen den Punkten ab und behält
# das Teilergebnis. Jeder Start setzt es zurück.
_em3d_abort = {"v": False}
# Benannte 3D-Läufe (Config + Kennwerte + Feld) zum Speichern/Aufrufen — jetzt PROJEKT-
# gebunden: pro Lauf ein Ordner <aktives Projekt>/em3d_runs/<id>/ mit config.json/
# result.json + kopierten VTU/VTP (s. _em3d_runs_root). Kein globaler Store mehr.


def _em3d_project_dir(data):
    """Resolve the project dir for an em3d job (so VTU/VTP land in the active project):
    honour an explicit ``project_id`` like /analyse's reuse_id, else the active _state
    project, else a fresh '…_em3d' project. Sets _state so the viewer/save routes follow."""
    from ema_pipeline import create_project_dir
    reuse_id  = (data or {}).get("project_id")
    reuse_dir = (os.path.join(PROJECTS_ROOT, reuse_id)
                 if reuse_id and _safe_name(reuse_id) else None)
    if reuse_dir and os.path.isdir(reuse_dir):
        proj_dir, proj_id = reuse_dir, reuse_id
    else:
        pd = _state.get("project_dir")
        if pd and os.path.isdir(pd):
            proj_dir, proj_id = pd, _state.get("project_id")
        else:
            proj_dir, proj_id = create_project_dir(
                PROJECTS_ROOT, (data or {}).get("project_name") or "em3d")
    _state["project_dir"], _state["project_id"] = proj_dir, proj_id
    return proj_dir, proj_id


def _em3d_runs_root():
    """Per-project store for saved 3D runs: <active project>/em3d_runs/. Returns None
    when no project is active (the save/list/load routes then refuse / return empty)."""
    pd = _state.get("project_dir")
    if pd and os.path.isdir(pd):
        d = os.path.join(pd, "em3d_runs")
        os.makedirs(d, exist_ok=True)
        return d
    return None


# ── Static ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory(os.path.dirname(__file__), "ema.html")


OBERFLAECHE_DIR = os.path.join(os.path.dirname(__file__), "oberflaeche")


@app.route("/oberflaeche/<path:datei>")
def oberflaeche_datei(datei: str):
    """Die Skripte der Maske (frueher EIN <script>-Block in ``ema.html``).

    Muster wie ``/axialfluss/<datei>``: nur was wirklich als Datei im Ordner
    liegt, und nur ein harmloser Name -- der Pfad kommt aus der Seite, aber
    gepraeft wird er hier. ``Cache-Control: no-cache`` wie bei
    ``ema_laeufer.js``: nach einer Aenderung soll ein Neuladen genuegen, und
    ``ema_werkzeugstand`` sagt der offenen Seite ohnehin, wann das noetig ist.

    Die feste Regel ``/oberflaeche`` (der Fingerabdruck) gewinnt gegen diese:
    Flask ordnet Regeln ohne Platzhalter vorne ein.
    """
    import re
    sicher = os.path.basename(datei)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", sicher or ""):
        return jsonify({"error": "ungueltiger Name"}), 403
    if not os.path.isfile(os.path.join(OBERFLAECHE_DIR, sicher)):
        return jsonify({"error": "nicht gefunden"}), 404
    antwort = send_from_directory(OBERFLAECHE_DIR, sicher)
    antwort.headers["Cache-Control"] = "no-cache"
    return antwort


@app.route("/oberflaeche")
def oberflaeche_stand():
    """Der Fingerabdruck der ausgelieferten Oberflaeche.

    Ein offener Reiter laedt sich nicht von selbst neu, und nichts sagte ihm,
    dass auf der Platte inzwischen eine andere Maske liegt. Das kostete am
    03./04.10.2026 mehrere Runden Fehlersuche an einer Seite, die den Fehler
    gar nicht mehr hatte. Die Agentenseiten fuehren diese Pruefung laengst
    (`seiteVeraltet`); hier fehlte sie."""
    try:
        import ema_werkzeugstand as _W
        return jsonify(_W.stand_oberflaeche())
    except Exception as e:                                   # noqa: BLE001
        return jsonify({"hash": "", "fehler": str(e)})


# ── Analysis pipeline ─────────────────────────────────────────────────────────

def _payload_auffuellen(payload: dict) -> dict:
    """Fehlende Schemaschluessel aus den Vorgaben ergaenzen — ohne etwas zu ueberschreiben.

    Die Eingabemaske im Browser ist von Hand geschrieben und fuehrt nicht alle
    Schluessel, die ``ema_text2ema.SCHEMA`` kennt. Wer einen Feinparameter nur
    ueber die Parameter-Tabelle setzen kann, dessen Wert steht dann zwar im
    Payload -- aber die uebrigen fehlen ganz. Das faellt niemandem auf, solange
    jede lesende Stelle ihren eigenen Vorgabewert mitbringt: die Rechnung
    stimmt, aber ``meta.json`` beschreibt die Maschine nicht vollstaendig, und
    der Steckbrief wie der Agent sehen ein halbes Vokabular.

    Genau daran ist ``test_cae_cli.test_schema_vs_payload`` angeschlagen, als
    das Schema um Maschinenart, Wicklungsart und Bauform wuchs.

    Aufgefuellt wird aus ``cae_cli.frischer_payload()`` -- **derselben** Quelle,
    aus der auch ``--frisch`` und die Designer-Uebergabe speisen. Vorhandene
    Werte bleiben unangetastet; die Vorgaben sind genau das bisherige Verhalten
    (``geom.get(k, vorgabe)``), also aendert das Auffuellen keine Zahl. Es macht
    nur sichtbar, womit gerechnet wurde.
    """
    if not isinstance(payload, dict):
        return payload
    try:
        import cae_cli
        grund = cae_cli.frischer_payload()
    except Exception:                                        # noqa: BLE001
        return payload                 # lieber roh weiterreichen als gar nicht
    geom = dict(grund.get("geom") or {})
    geom.update(payload.get("geom") or {})
    voll = {**grund, **{k: v for k, v in payload.items() if k != "geom"}}
    voll["geom"] = geom
    # **Die Scheibe braucht Masse, die die Maske nicht hat.** Die
    # `axial*`-Schluessel werden im Reiter ⊙ Axialfluss gezeichnet, nicht in
    # ② Geometrie -- `buildPayload` schickte deshalb `fluxPath="axial"` ohne
    # eine einzige axiale Zahl, und der Lauf starb am ersten Zugriff
    # (`'axialAktivOD' fehlt`, gemeldet am 09.10.2026). Das Schema fuellt alles
    # ausser `axialAktivOD` schon auf; genau dafuer ist diese Zeile da.
    #
    # Ergaenzt wird MIT Auskunft (`axial_ergaenzen`), und die Liste reist im
    # Payload mit, damit jede Stufe, die sie ausgibt, dieselbe liest. Still zu
    # fuellen waere der Fehler, gegen den `ema_fluss` ueberhaupt gebaut ist.
    return _axial_ergaenzen(voll)


def _axial_ergaenzen(payload: dict) -> dict:
    """Die axialen Masse im Payload vervollstaendigen -- und benennen, was dazukam.

    Eigene Funktion, weil sie an VIER Tueren gebraucht wird: ``/analyse``
    (ueber ``_payload_auffuellen``), ``/cad_preview``, ``/em3d`` und
    ``/em3d/sector``. Genau die drei letzten gingen ohne sie nicht -- „auch
    geht es in Elmer nicht, ich kann die Geometrie nicht uebernehmen" war
    derselbe fehlende Schluessel wie im Lauf, nur an einer anderen Tuer.
    """
    if not isinstance(payload, dict):
        return payload
    geom = payload.get("geom")
    if not isinstance(geom, dict):
        return payload
    try:
        import ema_fluss as _FLA
        if _FLA.flussweg(geom) != "axial":
            return payload
        payload["geom"], _erg = _FLA.axial_ergaenzen(geom)
        if _erg:
            payload["axial_ergaenzt"] = _erg
    except Exception:                                        # noqa: BLE001
        pass
    return payload


@app.route("/analyse", methods=["POST", "OPTIONS"])
def analyse():
    if request.method == "OPTIONS":
        return "", 200
    if _state["status"] == "running":
        return jsonify({"error": "Pipeline läuft bereits"}), 409

    data = _payload_auffuellen(request.get_json(force=True))
    _state.update({"status": "running", "progress": 0, "log": [], "results": None})
    for _b in _frames.values():
        _b.clear()

    t = threading.Thread(target=_run, args=(data,), daemon=True)
    t.start()
    return jsonify({"status": "started"}), 202


# ── Staged workflow: CAD-only preview + smoke test ──────────────────────────────

@app.route("/cad_preview", methods=["POST", "OPTIONS"])
def cad_preview():
    """Build ONLY the geometry (FreeCAD + STEP + 2D images), no analysis — so the
    user can look at the CAD model before running the real calculation."""
    if request.method == "OPTIONS":
        return "", 200
    if _state["status"] == "running":
        return jsonify({"error": "Analyse läuft bereits"}), 409
    if _cad_state["status"] == "running":
        return jsonify({"error": "CAD-Vorschau läuft bereits"}), 409
    data = _axial_ergaenzen(request.get_json(force=True))
    _cad_state.update({"status": "running", "progress": 0, "log": [],
                       "result": None, "error": None})
    threading.Thread(target=_run_cad_preview, args=(data,), daemon=True).start()
    return jsonify({"status": "started"}), 202


def _run_cad_preview(data):
    from ema_pipeline import build_cad_preview, create_project_dir
    try:
        reuse_id = (data or {}).get("project_id")
        reuse_dir = (os.path.join(PROJECTS_ROOT, reuse_id)
                     if reuse_id and _safe_name(reuse_id) else None)
        if reuse_dir and os.path.isdir(reuse_dir):
            proj_dir, proj_id = reuse_dir, reuse_id
        else:
            proj_dir, proj_id = create_project_dir(
                PROJECTS_ROOT, data.get("project_name") or "cad_vorschau")
        _state["project_dir"] = proj_dir   # so /open_freecad + /download_step work
        _state["project_id"]  = proj_id
        _cad_state["result"]   = build_cad_preview(data, _cad_state, proj_dir)
        _cad_state["status"]   = "done"
        _cad_state["progress"] = 100
    except Exception as e:
        import traceback
        _cad_state["error"] = str(e)
        _cad_state["log"].append("⚠ " + str(e))
        _cad_state["log"].append(traceback.format_exc()[:500])
        _cad_state["status"] = "error"


@app.route("/cad_preview/status")
def cad_preview_status():
    return jsonify({k: _cad_state[k]
                    for k in ("status", "progress", "log", "result", "error")})


# ── STEP-Import: Magnet-Erkennung + Festigkeits-/EM-Analyse eines fertigen Motors ─

@app.route("/import_step", methods=["POST", "OPTIONS"])
def import_step():
    """Multipart-Upload einer Motor-STEP. Legt ein Projekt an, speichert die STEP,
    erkennt im Hintergrund die Magnetlage + Maße und schreibt motor.FCStd (mit
    benanntem "Rotor"). Das Ergebnis (applyDesignToCanvas-Form) wird über
    /import_step/status abgeholt; der Nutzer bestätigt es im Designer und rechnet
    dann wie gewohnt über /analyse (Payload mit imported=true)."""
    if request.method == "OPTIONS":
        return "", 200
    if _import_state["status"] == "running":
        return jsonify({"error": "Import läuft bereits"}), 409
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "keine Datei"}), 400
    if not f.filename.lower().endswith((".step", ".stp")):
        return jsonify({"error": "Bitte eine STEP-Datei (.step/.stp) hochladen"}), 400

    from ema_pipeline import create_project_dir
    proj_dir, proj_id = create_project_dir(PROJECTS_ROOT, "import")
    step_path = os.path.join(proj_dir, "import.step")
    f.save(step_path)
    _state["project_dir"] = proj_dir   # so /open_freecad + /download_step work
    _state["project_id"]  = proj_id

    _import_state.update({"status": "running", "progress": 0, "log": [],
                          "result": None, "error": None})

    def _worker():
        import ema_step_import
        def cb(msg, pct=None):
            _import_state["log"].append(msg)
            if pct is not None:
                _import_state["progress"] = int(pct)
        try:
            res = ema_step_import.run_import(step_path, proj_dir, progress_cb=cb)
            res["project_id"] = proj_id
            _import_state["result"]   = res
            _import_state["status"]   = "done"
            _import_state["progress"] = 100
        except Exception as e:
            import traceback
            _import_state["error"] = str(e)
            _import_state["log"].append("⚠ " + str(e))
            _import_state["log"].append(traceback.format_exc()[:500])
            _import_state["status"] = "error"

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


@app.route("/import_step/status")
def import_step_status():
    return jsonify({k: _import_state[k]
                    for k in ("status", "progress", "log", "result", "error")})


# ── Echte 3D-Magnetfeldberechnung (Elmer FEM) ───────────────────────────────────

@app.route("/em3d", methods=["POST", "OPTIONS"])
def em3d_start():
    """Startet die 3D-Magnetostatik (Gmsh-Mesh → Elmer). Body = normaler Analyse-
    Payload (geom + axial_len) + 3D-Optionen (skew_deg, mesh_cl, gap_cl, airbox_factor).
    503 wenn Elmer fehlt."""
    if request.method == "OPTIONS":
        return "", 200
    import elmer_runner
    if not elmer_runner.ELMER_OK:
        return jsonify({"error": elmer_runner.INSTALL_HINT, "need_install": True}), 503
    if _em3d_state["status"] == "running":
        return jsonify({"error": "3D-Berechnung läuft bereits"}), 409
    data = _axial_ergaenzen(request.get_json(force=True) or {})

    proj_dir, proj_id = _em3d_setup(data)
    threading.Thread(target=_em3d_body, args=(data, proj_dir, proj_id),
                     daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


def _em3d_setup(data):
    """Gemeinsames Setup eines em3d-Laufs (Route + Job-Warteschlange): Projekt binden,
    Abort-Flags zurücksetzen, State auf running."""
    import elmer_runner
    proj_dir, proj_id = _em3d_project_dir(data)
    _em3d_abort["v"] = False
    elmer_runner.clear_abort()
    _em3d_state.update({"status": "running", "progress": 0, "log": [],
                        "result": None, "error": None})
    return proj_dir, proj_id


def _em3d_body(data, proj_dir, proj_id):
    """Synchroner Lauf-Körper von /em3d (ex-_worker) — auch von der Job-Warteschlange
    direkt (ohne eigenen Thread) aufgerufen."""
    import ema_em3d
    def cb(msg, pct=None):
        _em3d_state["log"].append(msg)
        if pct is not None:
            _em3d_state["progress"] = int(pct)
    try:
        res = ema_em3d.run_em3d(data, proj_dir, progress_cb=cb)
        res["project_id"] = proj_id
        _em3d_state["result"]   = res
        _em3d_state["status"]   = "done"
        _em3d_state["progress"] = 100
    except Exception as e:
        _em3d_finish_error(e)


def _em3d_finish_error(e):
    """Fehler-/Abbruch-Abschluss eines em3d-Workers: ein vom Nutzer ausgelöster Abbruch
    (``_em3d_abort``) ist KEIN Fehler → Status ``aborted`` (die UI gibt den Start wieder frei),
    sonst normaler Fehlerstatus."""
    import traceback
    if _em3d_abort["v"]:
        _em3d_state["log"].append("⛔ Abgebrochen.")
        _em3d_state["status"] = "aborted"
        _em3d_state["error"] = None
    else:
        # **Ein begruendetes Nein ist kein Absturz.** Weist das Tor der
        # Maschinenart (oder das Layouttor) die Stufe ab, ist das ein
        # ERGEBNIS: die Art traegt sie nicht, und der Text sagt warum und was
        # statt dessen geht. Ein Traceback darunter schickt den, der davorsitzt,
        # in den Quelltext statt auf die Antwort -- gemessen am GSM-Testlauf,
        # wo unter der vollstaendigen Begruendung sechs Zeilen Python standen.
        _sauber = False
        try:
            import ema_maschinenart as _MA
            import ema_em3d as _E3
            _sauber = isinstance(e, (_MA.ArtNichtUnterstuetzt,
                                     getattr(_E3, "LayoutUngueltig", ()),
                                     getattr(_E3, "FlusswegFalsch", ())))
        except Exception:                                    # noqa: BLE001
            pass
        _em3d_state["error"] = str(e)
        _em3d_state["log"].append(("ℹ " if _sauber else "⚠ ") + str(e))
        if not _sauber:
            _em3d_state["log"].append(traceback.format_exc()[:600])
        _em3d_state["status"] = "error"


@app.route("/em3d_sweep", methods=["POST", "OPTIONS"])
def em3d_sweep_start():
    """Startet den 3D-Betriebspunkt-Sweep (Drehzahlband mit wechselnden Lasten). Body wie
    /em3d + ``sweep`` (Liste {rpm, load_nm, excitation}) + optional ``detail_index``. Baut das
    Mesh nur einmal und löst je Punkt. Teilt ``_em3d_state`` (Status/VTU/VTP/ParaView) mit
    /em3d — der Detailpunkt liefert das volle 3D-Feld. 503 wenn Elmer fehlt."""
    if request.method == "OPTIONS":
        return "", 200
    import elmer_runner
    if not elmer_runner.ELMER_OK:
        return jsonify({"error": elmer_runner.INSTALL_HINT, "need_install": True}), 503
    if _em3d_state["status"] == "running":
        return jsonify({"error": "3D-Berechnung läuft bereits"}), 409
    data = _axial_ergaenzen(request.get_json(force=True) or {})
    if not (data.get("sweep") or []):
        return jsonify({"error": "Kein Betriebspunkt im Drehzahlband (sweep ist leer)"}), 400

    proj_dir, proj_id = _em3d_setup(data)
    threading.Thread(target=_em3d_sweep_body, args=(data, proj_dir, proj_id),
                     daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


def _em3d_sweep_body(data, proj_dir, proj_id):
    """Synchroner Lauf-Körper von /em3d_sweep (ex-_worker) — auch von der Job-Warteschlange
    direkt aufgerufen."""
    import ema_em3d
    def cb(msg, pct=None):
        _em3d_state["log"].append(msg)
        if pct is not None:
            _em3d_state["progress"] = int(pct)
    try:
        res = ema_em3d.run_em3d_sweep(data, proj_dir, progress_cb=cb,
                                      cancel_cb=lambda: _em3d_abort["v"])
        res["project_id"] = proj_id
        # /em3d/vtu|vtp|paraview servieren die Dateipfade des Detailpunkts; die
        # per-Punkt-VTP/Linien (sweep_vtp/sweep_lines) bedient /em3d/vtp?i= / streamlines?i=.
        det = res.get("detail") or {}
        if det.get("vtu_path"):
            res["vtu_path"] = det["vtu_path"]
        if det.get("vtp_path"):
            res["vtp_path"] = det["vtp_path"]
        if det.get("lines_path"):
            res["lines_path"] = det["lines_path"]
        _em3d_state["result"]   = res
        # Abbruch mit Teilergebnis: als „aborted" melden (Start wieder frei), Ergebnis bleibt
        # gesetzt → die UI kann die gerechneten Punkte anzeigen/speichern.
        _em3d_state["status"]   = "aborted" if res.get("aborted") else "done"
        _em3d_state["progress"] = 100
    except Exception as e:
        _em3d_finish_error(e)


@app.route("/em3d/sector", methods=["POST", "OPTIONS"])
def em3d_sector_start():
    """Startet die Ein-Pol-Sektor-Berechnung (Symmetrie-Submodell): rechnet EINE Pol-Teilung
    fein, anti-periodisch gekoppelt, und spiegelt sie zum vollen Motor. Body wie /em3d.
    Robustes, schnelles, feines Leerlauf-Feld. Teilt ``_em3d_state`` + alle Viewer-Routen
    (/em3d/status|vtu|vtp|streamlines|paraview) mit /em3d. 503 wenn Elmer fehlt."""
    if request.method == "OPTIONS":
        return "", 200
    import elmer_runner
    if not elmer_runner.ELMER_OK:
        return jsonify({"error": elmer_runner.INSTALL_HINT, "need_install": True}), 503
    if _em3d_state["status"] == "running":
        return jsonify({"error": "3D-Berechnung läuft bereits"}), 409
    data = _axial_ergaenzen(request.get_json(force=True) or {})

    proj_dir, proj_id = _em3d_project_dir(data)

    _em3d_abort["v"] = False
    elmer_runner.clear_abort()
    _em3d_state.update({"status": "running", "progress": 0, "log": [],
                        "result": None, "error": None})

    def _worker():
        import ema_em3d
        def cb(msg, pct=None):
            _em3d_state["log"].append(msg)
            if pct is not None:
                _em3d_state["progress"] = int(pct)
        try:
            res = ema_em3d.run_em3d_sector(data, proj_dir, progress_cb=cb)
            res["project_id"] = proj_id
            _em3d_state["result"] = res
            _em3d_state["status"] = "done"
            _em3d_state["progress"] = 100
        except Exception as e:
            _em3d_finish_error(e)

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


@app.route("/em3d/abort", methods=["POST", "OPTIONS"])
def em3d_abort():
    """Bricht den laufenden 3D-Lauf ab: setzt das Abbruch-Flag (der Sweep-Loop hält nach dem
    aktuellen Punkt an und behält das Teilergebnis) UND killt den gerade laufenden ElmerSolver-
    Prozess, damit der Abbruch SOFORT greift (statt erst nach dem laufenden Solve)."""
    if request.method == "OPTIONS":
        return "", 200
    import elmer_runner
    if _em3d_state.get("status") != "running":
        return jsonify({"status": "idle", "note": "kein laufender 3D-Lauf"})
    _em3d_abort["v"] = True
    killed = elmer_runner.abort_current()
    _em3d_state["log"].append("⛔ Abbruch angefordert…" + (" (Löser gestoppt)" if killed else ""))
    return jsonify({"status": "aborting", "killed": killed})


@app.route("/em3d/status")
def em3d_status():
    return jsonify({k: _em3d_state[k]
                    for k in ("status", "progress", "log", "result", "error")})


# ── Experimentelle Spritzöl-Kühlung (Blender/Mantaflow) ──────────────────────
_oil_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
_oil_abort = {"v": False}


@app.route("/oilspray", methods=["POST", "OPTIONS"])
def oilspray_start():
    """Startet die experimentelle Spritzöl-Simulation am Wickelkopf (Blender/Mantaflow-FLIP).
    Body = normaler Analyse-Payload (geom + axial_len) + ``oil``-Optionen (resolution, frames,
    section_slots, viscosity, surface_tension, jet_speed, engine). 503 wenn kein Mantaflow-
    taugliches Blender vorhanden. QUALITATIV — kein Temperaturfeld/Wärmeübergang."""
    if request.method == "OPTIONS":
        return "", 200
    import blender_runner
    if not blender_runner.BLENDER_OK:
        return jsonify({"error": blender_runner.INSTALL_HINT, "need_install": True}), 503
    if _oil_state["status"] == "running":
        return jsonify({"error": "Spritzöl-Simulation läuft bereits"}), 409
    data = request.get_json(force=True) or {}
    proj_dir, proj_id = _oil_setup(data)
    threading.Thread(target=_oil_body, args=(data, proj_dir, proj_id),
                     daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


def _oil_setup(data):
    """Gemeinsames Setup eines Spritzöl-Laufs (Route + Job-Warteschlange)."""
    import blender_runner
    proj_dir, proj_id = _em3d_project_dir(data)
    _oil_abort["v"] = False
    blender_runner.clear_abort()
    _oil_state.update({"status": "running", "progress": 0, "log": [],
                       "result": None, "error": None})
    return proj_dir, proj_id


def _oil_body(data, proj_dir, proj_id):
    """Synchroner Lauf-Körper von /oilspray (ex-_worker) — auch von der Job-Warteschlange
    direkt aufgerufen."""
    import ema_oilspray, traceback
    def cb(msg, pct=None):
        _oil_state["log"].append(msg)
        if pct is not None:
            _oil_state["progress"] = int(pct)
    try:
        res = ema_oilspray.run_oilspray(data, proj_dir, progress_cb=cb,
                                        cancel_cb=lambda: _oil_abort["v"])
        res["project_id"] = proj_id
        _oil_state["result"]   = res
        _oil_state["status"]   = "done"
        _oil_state["progress"] = 100
    except Exception as e:
        if _oil_abort["v"] or "abgebrochen" in str(e).lower():
            _oil_state["log"].append("⛔ Abgebrochen.")
            _oil_state["status"] = "aborted"
            _oil_state["error"] = None
        else:
            _oil_state["error"] = str(e)
            _oil_state["log"].append("⚠ " + str(e))
            _oil_state["log"].append(traceback.format_exc()[:600])
            _oil_state["status"] = "error"


@app.route("/oilspray/preview", methods=["POST", "OPTIONS"])
def oilspray_preview():
    """Schnelle Zwischenansicht VOR dem Bake: rendert nur Geometrie + Düsen + Strahl-Ziellinien
    als EIN Standbild (kein Mantaflow-Bake). Teilt sich Status/Job mit /oilspray (``_oil_state``)."""
    if request.method == "OPTIONS":
        return "", 200
    import blender_runner
    if not blender_runner.BLENDER_OK:
        return jsonify({"error": blender_runner.INSTALL_HINT, "need_install": True}), 503
    if _oil_state["status"] == "running":
        return jsonify({"error": "Spritzöl-Job läuft bereits"}), 409
    data = request.get_json(force=True) or {}
    proj_dir, proj_id = _em3d_project_dir(data)
    _oil_abort["v"] = False
    blender_runner.clear_abort()
    _oil_state.update({"status": "running", "progress": 0, "log": [],
                       "result": None, "error": None})

    def _worker():
        import ema_oilspray, traceback
        def cb(msg, pct=None):
            _oil_state["log"].append(msg)
            if pct is not None:
                _oil_state["progress"] = int(pct)
        try:
            res = ema_oilspray.preview_oilspray(data, proj_dir, progress_cb=cb,
                                                cancel_cb=lambda: _oil_abort["v"])
            res["preview"] = True
            res["project_id"] = proj_id
            _oil_state["result"] = res
            _oil_state["status"] = "done"
            _oil_state["progress"] = 100
        except Exception as e:
            if _oil_abort["v"] or "abgebrochen" in str(e).lower():
                _oil_state["log"].append("⛔ Abgebrochen.")
                _oil_state["status"] = "aborted"
                _oil_state["error"] = None
            else:
                _oil_state["error"] = str(e)
                _oil_state["log"].append("⚠ " + str(e))
                _oil_state["log"].append(traceback.format_exc()[:600])
                _oil_state["status"] = "error"

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id, "preview": True}), 202


@app.route("/oilspray/abort", methods=["POST", "OPTIONS"])
def oilspray_abort():
    """Bricht die laufende Spritzöl-Simulation ab (Flag + Blender-Prozess terminieren)."""
    if request.method == "OPTIONS":
        return "", 200
    import blender_runner
    if _oil_state.get("status") != "running":
        return jsonify({"status": "idle", "note": "keine laufende Spritzöl-Simulation"})
    _oil_abort["v"] = True
    killed = blender_runner.abort_current()
    _oil_state["log"].append("⛔ Abbruch angefordert…" + (" (Blender gestoppt)" if killed else ""))
    return jsonify({"status": "aborting", "killed": killed})


@app.route("/oilspray/status")
def oilspray_status():
    return jsonify({k: _oil_state[k]
                    for k in ("status", "progress", "log", "result", "error")})


# ── Benannte 💧-Darstellungs-Presets (gute Einstellungen + Rechen-Pakete) ────────────
@app.route("/oilspray/presets", methods=["GET", "POST", "OPTIONS"])
def oilspray_presets():
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_oilspray
    if request.method == "GET":
        return jsonify(ema_oilspray.list_presets())
    data = request.get_json(force=True) or {}
    payload = data.get("payload")
    if not isinstance(payload, dict) or not payload:
        return jsonify({"error": "payload fehlt"}), 400
    return jsonify(ema_oilspray.save_preset(data.get("name"), payload))


# ── 🌀 FluidX3D: Spritzoel als Lattice-Boltzmann auf der GPU ─────────────────
#
# Dritter Loeser auf DEMSELBEN Spritzoel-Fall: `ema_oilspray` (Mantaflow, CPU,
# qualitativ), `ema_cfd` (interFoam, VOF, liefert den HTC) und dieser hier
# (FluidX3D, freie Oberflaeche, GPU, aufgeloeste Duese). Die Einstellungen
# kommen aus DEMSELBEN `oil`-Satz — wie beim 🌊-Tab, damit ein Druck in allen
# drei Pfaden denselben Strahl bedeutet.
_fx3d_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
_fx3d_abort = {"v": False}


@app.route("/fluidx3d", methods=["POST", "OPTIONS"])
def fluidx3d_start():
    """Startet den FluidX3D-Spritzoellauf (LBM, freie Oberflaeche, GPU). Body =
    normaler Analyse-Payload + ``oil``-Satz (geerbt) + ``fx3d``-Optionen
    (fenster_mm, n, bilder, dauer_ms, stoss_ms, fps). 503 ohne FluidX3D.
    ISOTHERM — kein Temperaturfeld, kein Waermeuebergang."""
    if request.method == "OPTIONS":
        return "", 200
    import fluidx3d_runner
    if not fluidx3d_runner.FLUIDX3D_OK:
        return jsonify({"error": fluidx3d_runner.INSTALL_HINT, "need_install": True}), 503
    if _fx3d_state["status"] == "running":
        return jsonify({"error": "FluidX3D-Lauf laeuft bereits"}), 409
    data = request.get_json(force=True) or {}
    proj_dir, proj_id = _fx3d_setup(data)
    threading.Thread(target=_fx3d_body, args=(data, proj_dir, proj_id),
                     daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


def _fx3d_setup(data):
    """Gemeinsames Setup (Route + Job-Warteschlange)."""
    import fluidx3d_runner
    proj_dir, proj_id = _em3d_project_dir(data)
    _fx3d_abort["v"] = False
    fluidx3d_runner.clear_abort()
    _fx3d_state.update({"status": "running", "progress": 0, "log": [],
                        "result": None, "error": None})
    return proj_dir, proj_id


def _fx3d_body(data, proj_dir, proj_id):
    """Synchroner Lauf-Koerper von /fluidx3d — auch von der Job-Warteschlange
    direkt aufgerufen (unterstuetzt 2D-Fenster sowie 3D-Hybrid Dauerstrahl + Blender Cycles)."""
    import ema_fluidx3d, traceback
    def cb(msg, pct=None):
        _fx3d_state["log"].append(msg)
        if pct is not None:
            _fx3d_state["progress"] = int(pct)
    try:
        fx_cfg = data.get("fx3d") or {}
        if fx_cfg.get("modus") == "3d_hybrid":
            import ema_fluidx3d_wickelkopf_3d as WK3D
            res = WK3D.run_fluidx3d_wickelkopf_3d(data, proj_dir, progress_cb=cb,
                                                  cancel_cb=lambda: _fx3d_abort["v"])
            # Kompatible Schluessel fuer das bestehende FluidX3D-Tab-Ergebnispanel ergaenzen
            p = res.get("params") or {}
            res.setdefault("video", bool(res.get("has_video")))
            res.setdefault("config", p)
            res.setdefault("aufloesung", {
                "n": p.get("nx"), "zellen": p.get("zellen"),
                "zellen_je_bohrung": p.get("zellen_je_bohrung"),
            })
            res.setdefault("vollmaschine", ema_fluidx3d.vollmaschine_kosten(
                (data.get("geom") or {}).get("statorOD", 240.0), p.get("nozzle_d_mm", 1.4)))
            res.setdefault("note", res.get("hinweis", ""))
        else:
            res = ema_fluidx3d.run_fluidx3d(data, proj_dir, progress_cb=cb,
                                            cancel_cb=lambda: _fx3d_abort["v"])
        res["project_id"] = proj_id
        _fx3d_state["result"] = res
        _fx3d_state["status"] = "done"
        _fx3d_state["progress"] = 100
    except Exception as e:
        if _fx3d_abort["v"] or "abgebrochen" in str(e).lower():
            _fx3d_state["log"].append("⛔ Abgebrochen.")
            _fx3d_state["status"] = "aborted"
            _fx3d_state["error"] = None
        else:
            _fx3d_state["error"] = str(e)
            _fx3d_state["log"].append("⚠ " + str(e))
            _fx3d_state["log"].append(traceback.format_exc()[:600])
            _fx3d_state["status"] = "error"


@app.route("/fluidx3d/abort", methods=["POST", "OPTIONS"])
def fluidx3d_abort():
    if request.method == "OPTIONS":
        return "", 200
    import fluidx3d_runner
    if _fx3d_state.get("status") != "running":
        return jsonify({"status": "idle"})
    _fx3d_abort["v"] = True
    killed = fluidx3d_runner.abort_current()
    _fx3d_state["log"].append("⛔ Abbruch angefordert…"
                              + (" (FluidX3D gestoppt)" if killed else ""))
    return jsonify({"status": "aborting", "killed": bool(killed)})


@app.route("/fluidx3d/status")
def fluidx3d_status():
    return jsonify({k: _fx3d_state[k]
                    for k in ("status", "progress", "log", "result", "error")})


@app.route("/fluidx3d/kosten", methods=["POST", "OPTIONS"])
def fluidx3d_kosten():
    """Was kostet dieser Fall, BEVOR er laeuft: Zellgroesse, Zellen je Bohrung,
    Speicher — und was die ganze Maschine kosten wuerde. Die Maske fragt das
    beim Tippen ab, wie `_oilRecommendRes` im 💧-Tab; hier gerechnet statt im
    Browser nachgebaut, weil die Zahl aus derselben Quelle kommen muss wie der
    Lauf."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_fluidx3d
    d = request.get_json(force=True) or {}
    oil, fx = d.get("oil") or {}, d.get("fx3d") or {}
    geom = d.get("geom") or {}
    duese = float(oil.get("nozzle_d_mm", 1.0) or 1.0)
    fenster = float(fx.get("fenster_mm", ema_fluidx3d.DEFAULT_FENSTER) or 48.0)
    aufl = ema_fluidx3d.aufloesung(fenster, duese, n_fest=fx.get("n"))
    voll = ema_fluidx3d.vollmaschine_kosten(geom.get("statorOD", 260.0), duese)
    return jsonify({"aufloesung": aufl, "vollmaschine": voll,
                    "strahl_mps": round(ema_fluidx3d.strahlgeschwindigkeit(
                        float(oil.get("pressure_bar", 3.0) or 3.0)), 2)})


_fx3d_ls_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
_fx3d_ls_abort = {"v": False}


@app.route("/fluidx3d/luftspalt/kosten", methods=["POST", "OPTIONS"])
def fluidx3d_luftspalt_kosten():
    """Kennzahlen (Re, Ta, Ma, Windage-Referenz, VRAM) fuer das FluidX3D-Luftspaltfenster."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_fluidx3d_luftspalt as LS
    d = request.get_json(force=True) or {}
    return jsonify(LS.luftspalt_parameter(d.get("geom") or {}, d.get("luftspalt") or {}))


@app.route("/fluidx3d/luftspalt", methods=["POST", "OPTIONS"])
def fluidx3d_luftspalt_start():
    """Startet den FluidX3D-Luftspalt-Oelnebel-Lauf (MOVING_BOUNDARIES + SUBGRID + PARTICLES)."""
    if request.method == "OPTIONS":
        return "", 200
    import fluidx3d_runner
    if not fluidx3d_runner.FLUIDX3D_OK:
        return jsonify({"error": fluidx3d_runner.INSTALL_HINT, "need_install": True}), 503
    if _fx3d_ls_state["status"] == "running" or _fx3d_state["status"] == "running":
        return jsonify({"error": "Es laeuft bereits ein FluidX3D-Lauf"}), 409
    data = request.get_json(force=True) or {}
    proj_dir, proj_id = _em3d_project_dir(data)
    _fx3d_ls_abort["v"] = False
    fluidx3d_runner.clear_abort()
    _fx3d_ls_state.update({"status": "running", "progress": 0, "log": [],
                           "result": None, "error": None})

    def _run_ls():
        import ema_fluidx3d_luftspalt as LS, traceback
        def cb(msg, pct=None):
            _fx3d_ls_state["log"].append(msg)
            if pct is not None:
                _fx3d_ls_state["progress"] = int(pct)
        try:
            res = LS.run_fluidx3d_luftspalt(data, proj_dir, progress_cb=cb,
                                            cancel_cb=lambda: _fx3d_ls_abort["v"])
            res["project_id"] = proj_id
            _fx3d_ls_state["result"] = res
            _fx3d_ls_state["status"] = "done"
            _fx3d_ls_state["progress"] = 100
        except Exception as e:
            if _fx3d_ls_abort["v"] or "abgebrochen" in str(e).lower():
                _fx3d_ls_state["log"].append("⛔ Abgebrochen.")
                _fx3d_ls_state["status"] = "aborted"
            else:
                _fx3d_ls_state["error"] = str(e)
                _fx3d_ls_state["log"].append("⚠ " + str(e))
                _fx3d_ls_state["log"].append(traceback.format_exc()[:600])
                _fx3d_ls_state["status"] = "error"

    threading.Thread(target=_run_ls, daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


@app.route("/fluidx3d/luftspalt/status")
def fluidx3d_luftspalt_status():
    return jsonify({k: _fx3d_ls_state[k]
                    for k in ("status", "progress", "log", "result", "error")})


@app.route("/fluidx3d/luftspalt/abort", methods=["POST", "OPTIONS"])
def fluidx3d_luftspalt_abort():
    if request.method == "OPTIONS":
        return "", 200
    import fluidx3d_runner
    if _fx3d_ls_state.get("status") != "running":
        return jsonify({"status": "idle"})
    _fx3d_ls_abort["v"] = True
    killed = fluidx3d_runner.abort_current()
    _fx3d_ls_state["log"].append("⛔ Abbruch angefordert…")
    return jsonify({"status": "aborting", "killed": bool(killed)})


@app.route("/project/<pid>/fluidx3d/luftspalt/video")
def project_fluidx3d_luftspalt_video(pid: str):
    base = _fx3d_project_base(pid)
    if not base:
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    mp4 = os.path.join(base, "fluidx3d_luftspalt", "anim.mp4")
    if not os.path.isfile(mp4):
        return jsonify({"error": "Kein Luftspalt-Video vorhanden"}), 404
    return send_file(mp4, mimetype="video/mp4")


def _fx3d_project_base(pid):
    """Projektverzeichnis fuer die FluidX3D-Varianten-Routen."""
    if pid == "current":
        return _state.get("project_dir")
    if not _safe_name(pid):
        return None
    base = os.path.join(PROJECTS_ROOT, pid)
    return base if os.path.isdir(base) else None


@app.route("/project/<pid>/fluidx3d")
def project_fluidx3d(pid: str):
    """Gespeicherten FluidX3D-Lauf eines Projekts laden (ohne Neurechnen)."""
    base = _fx3d_project_base(pid)
    if not base:
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_fluidx3d
    saved = ema_fluidx3d.load_saved(base)
    if not saved:
        return jsonify({"error": "Kein gespeicherter FluidX3D-Lauf in diesem Projekt"}), 404
    saved["project_id"] = pid if pid != "current" else _state.get("project_id")
    return jsonify(saved)


@app.route("/project/<pid>/fluidx3d/saved")
def project_fluidx3d_saved_list(pid: str):
    base = _fx3d_project_base(pid)
    if not base:
        return jsonify([])
    import ema_fluidx3d
    return jsonify(ema_fluidx3d.list_saved_runs(base))


@app.route("/project/<pid>/fluidx3d/saved/<rid>")
def project_fluidx3d_saved_load(pid: str, rid: str):
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(rid):
        return jsonify({"error": "ungueltig"}), 403
    import ema_fluidx3d
    run = ema_fluidx3d.load_saved_run(base, rid)
    if not run:
        return jsonify({"error": "Variante nicht gefunden"}), 404
    run["project_id"] = pid if pid != "current" else _state.get("project_id")
    run["video_src"] = f"/project/{pid}/fluidx3d/saved/{rid}/video"
    return jsonify(run)


@app.route("/project/<pid>/fluidx3d/saved/<rid>/video")
def project_fluidx3d_saved_video(pid: str, rid: str):
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(rid):
        return jsonify({"error": "ungueltig"}), 403
    import ema_fluidx3d
    mp4 = ema_fluidx3d.saved_run_video(base, rid)
    if not mp4:
        return jsonify({"error": "Kein Video fuer diese Variante"}), 404
    return send_file(mp4, mimetype="video/mp4", as_attachment=True,
                     download_name=f"{pid}_fx3d_{rid}.mp4")


@app.route("/project/<pid>/fluidx3d/saved/<rid>/delete", methods=["POST", "OPTIONS"])
def project_fluidx3d_saved_delete(pid: str, rid: str):
    if request.method == "OPTIONS":
        return "", 200
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(rid):
        return jsonify({"error": "ungueltig"}), 403
    import ema_fluidx3d
    ok = ema_fluidx3d.delete_saved_run(base, rid)
    return jsonify({"status": "deleted" if ok else "missing"})


@app.route("/oilspray/presets/<pid>/delete", methods=["POST", "OPTIONS"])
def oilspray_preset_delete(pid: str):
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_oilspray
    return jsonify({"ok": bool(ema_oilspray.delete_preset(pid))})


# ── Quantitative Spritzöl-Kühlung (OpenFOAM VOF / interFoam) ──────────────────
# On-Demand-Pfad NEBEN Mantaflow (💧): löst die Strömung/Benetzung quantitativ und leitet
# einen effektiven HTC ab, der (bei Ölkühlung) die Thermik speist. Spiegelt /oilspray + /em3d.
_cfd_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
_cfd_abort = {"v": False}


@app.route("/cfd", methods=["POST", "OPTIONS"])
def cfd_start():
    """Startet die OpenFOAM-VOF-Kühlrechnung (STL → snappyHexMesh → interFoam → HTC).
    Body = Analyse-Payload (geom + axial_len) + ``cfd``-Optionen (pressure_bar, section_slots,
    end_time, n_cells, refine, viscosity). 503 wenn OpenFOAM fehlt."""
    if request.method == "OPTIONS":
        return "", 200
    import openfoam_runner
    if not openfoam_runner.OPENFOAM_OK:
        return jsonify({"error": openfoam_runner.INSTALL_HINT, "need_install": True}), 503
    if _cfd_state["status"] == "running":
        return jsonify({"error": "CFD-Berechnung läuft bereits"}), 409
    data = request.get_json(force=True) or {}
    proj_dir, proj_id = _cfd_setup(data)
    threading.Thread(target=_cfd_body, args=(data, proj_dir, proj_id), daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


def _cfd_setup(data):
    """Gemeinsames Setup eines CFD-Laufs (Route + Job-Warteschlange): Projekt binden,
    Abort-Flags zurücksetzen, State auf running."""
    import openfoam_runner
    proj_dir, proj_id = _em3d_project_dir(data)     # projektgebunden wie em3d/oil
    _cfd_abort["v"] = False
    openfoam_runner.clear_abort()
    _cfd_state.update({"status": "running", "progress": 0, "log": [],
                       "result": None, "error": None})
    return proj_dir, proj_id


def _cfd_body(data, proj_dir, proj_id):
    """Synchroner Lauf-Körper von /cfd — auch von der Job-Warteschlange direkt aufgerufen."""
    import ema_cfd, traceback
    def cb(msg, pct=None):
        _cfd_state["log"].append(msg)
        if pct is not None:
            _cfd_state["progress"] = int(pct)
    try:
        res = ema_cfd.run_cfd(data, proj_dir, progress_cb=cb,
                              cancel_cb=lambda: _cfd_abort["v"])
        res["project_id"] = proj_id
        if res.get("aborted"):
            _cfd_state["log"].append("⛔ Abgebrochen.")
            _cfd_state["status"] = "aborted"
        else:
            _cfd_state["result"] = res
            _cfd_state["status"] = "done"
            _cfd_state["progress"] = 100
    except Exception as e:
        if _cfd_abort["v"] or "abgebrochen" in str(e).lower():
            _cfd_state["log"].append("⛔ Abgebrochen.")
            _cfd_state["status"] = "aborted"
            _cfd_state["error"] = None
        else:
            _cfd_state["error"] = str(e)
            _cfd_state["log"].append("⚠ " + str(e))
            _cfd_state["log"].append(traceback.format_exc()[:600])
            _cfd_state["status"] = "error"


@app.route("/cfd/status")
def cfd_status():
    return jsonify({k: _cfd_state[k]
                    for k in ("status", "progress", "log", "result", "error")})


@app.route("/cfd/abort", methods=["POST", "OPTIONS"])
def cfd_abort():
    """Bricht die laufende CFD-Simulation ab (Flag + OpenFOAM-Prozess terminieren)."""
    if request.method == "OPTIONS":
        return "", 200
    import openfoam_runner
    if _cfd_state.get("status") != "running":
        return jsonify({"status": "idle", "note": "keine laufende CFD-Simulation"})
    _cfd_abort["v"] = True
    killed = openfoam_runner.abort_current()
    _cfd_state["log"].append("⛔ Abbruch angefordert…" + (" (Solver gestoppt)" if killed else ""))
    return jsonify({"status": "aborting", "killed": killed})


@app.route("/cfd/vtp")
def cfd_vtp():
    """Serviert die schlanke .vtp des letzten CFD-Laufs für den eingebetteten vtk.js-Browser-
    Viewer: ``?part=oil`` = Öl-Isofläche (alpha.oil=0.5, |U|), ``?part=solid`` = Wickelkopf-
    Oberfläche (Benetzung). Aus ``_cfd_state["result"]`` (transiente Case-Pfade, nicht persistiert)."""
    res = _cfd_state.get("result") or {}
    part = request.args.get("part", "oil")
    key = "solid_vtp_path" if part == "solid" else "oil_vtp_path"
    vtp = res.get(key)
    if not vtp or not os.path.exists(vtp):
        return jsonify({"error": "keine VTP vorhanden"}), 404
    return send_file(vtp, mimetype="application/octet-stream")


@app.route("/project/<pid>/oilspray")
def project_oilspray(pid: str):
    """Gespeicherten Spritzöl-Lauf eines Projekts laden (results.json["oilspray"] + Chart-
    Dateien als base64) — die „Speicherfunktion" des 💧-Tabs: Ergebnis ohne Neurechnen ansehen."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültig"}), 403
    base = os.path.join(PROJECTS_ROOT, pid) if pid != "current" else _state.get("project_dir")
    if not base or not os.path.isdir(base):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_oilspray
    saved = ema_oilspray.load_saved(base)
    if not saved:
        return jsonify({"error": "Kein gespeicherter Spritzöl-Lauf in diesem Projekt"}), 404
    saved["project_id"] = pid if pid != "current" else _state.get("project_id")
    return jsonify(saved)


def _oil_project_base(pid):
    """Projektverzeichnis für die Spritzöl-Varianten-Routen (pid oder aktives Projekt)."""
    if pid == "current":
        return _state.get("project_dir")
    if not _safe_name(pid):
        return None
    base = os.path.join(PROJECTS_ROOT, pid)
    return base if os.path.isdir(base) else None


@app.route("/project/<pid>/oilspray/saved")
def project_oilspray_saved_list(pid: str):
    """Liste aller automatisch gespeicherten Spritzöl-Varianten eines Projekts."""
    base = _oil_project_base(pid)
    if not base:
        return jsonify([])
    import ema_oilspray
    return jsonify(ema_oilspray.list_saved_runs(base))


@app.route("/project/<pid>/oilspray/saved/<rid>")
def project_oilspray_saved_load(pid: str, rid: str):
    """Eine gespeicherte Spritzöl-Variante laden (ohne Neurechnen) → run_oilspray-Format."""
    base = _oil_project_base(pid)
    if not base or not _safe_name(rid):
        return jsonify({"error": "ungültig"}), 403
    import ema_oilspray
    run = ema_oilspray.load_saved_run(base, rid)
    if not run:
        return jsonify({"error": "Variante nicht gefunden"}), 404
    run["project_id"] = pid if pid != "current" else _state.get("project_id")
    run["video_src"] = f"/project/{pid}/oilspray/saved/{rid}/video"
    return jsonify(run)


@app.route("/project/<pid>/oilspray/saved/<rid>/video")
def project_oilspray_saved_video(pid: str, rid: str):
    base = _oil_project_base(pid)
    if not base or not _safe_name(rid):
        return jsonify({"error": "ungültig"}), 403
    import ema_oilspray
    mp4 = ema_oilspray.saved_run_video(base, rid)
    if not mp4:
        return jsonify({"error": "Kein Video für diese Variante"}), 404
    return send_file(mp4, mimetype="video/mp4", as_attachment=True,
                     download_name=f"{pid}_oil_{rid}.mp4")


@app.route("/project/<pid>/oilspray/saved/<rid>/delete", methods=["POST", "OPTIONS"])
def project_oilspray_saved_delete(pid: str, rid: str):
    if request.method == "OPTIONS":
        return "", 200
    base = _oil_project_base(pid)
    if not base or not _safe_name(rid):
        return jsonify({"error": "ungültig"}), 403
    import ema_oilspray
    ok = ema_oilspray.delete_saved_run(base, rid)
    return jsonify({"status": "deleted" if ok else "missing"})


# ── 🧪 Spray-Test-Prüfstand (iteratives Spray-Tuning, Blender/Mantaflow) ──────
# Projektunabhängig (Store unter ~/cae_projekte/_spraytest); gleiche Job-Mechanik
# wie /oilspray (ein Lauf, Daemon-Thread, Abbruch via Flag + Blender-Kill).
_spraytest_state = {"status": "idle", "progress": 0, "log": [], "result": None, "error": None}
_spraytest_abort = {"v": False}


@app.route("/spraytest", methods=["POST", "OPTIONS"])
def spraytest_start():
    """Startet EINE Spray-Test-Runde: sampelt n Varianten (Runde ≥2 um die markierten
    Eltern), bäckt sie sequenziell auf dem Prüfstand (horizontale Düse + Kupferstäbe)
    und speichert die Runde unter ~/cae_projekte/_spraytest/rounds/<rid>/."""
    if request.method == "OPTIONS":
        return "", 200
    import blender_runner
    if not blender_runner.BLENDER_OK:
        return jsonify({"error": blender_runner.INSTALL_HINT, "need_install": True}), 503
    if _spraytest_state["status"] == "running" or _oil_state["status"] == "running":
        return jsonify({"error": "Es läuft bereits ein Blender-Job (Spritzöl/Spray-Test)"}), 409
    data = request.get_json(force=True) or {}

    _spraytest_abort["v"] = False
    blender_runner.clear_abort()
    _spraytest_state.update({"status": "running", "progress": 0, "log": [],
                             "result": None, "error": None})

    def _worker():
        import ema_spraytest, traceback
        def cb(msg, pct=None):
            _spraytest_state["log"].append(msg)
            if pct is not None:
                _spraytest_state["progress"] = int(pct)
        try:
            res = ema_spraytest.run_round(data, progress_cb=cb,
                                          cancel_cb=lambda: _spraytest_abort["v"])
            _spraytest_state["result"] = res
            _spraytest_state["status"] = "aborted" if res.get("aborted") else "done"
            _spraytest_state["progress"] = 100
        except Exception as e:
            if _spraytest_abort["v"] or "abgebrochen" in str(e).lower():
                _spraytest_state["log"].append("⛔ Abgebrochen.")
                _spraytest_state["status"] = "aborted"
                _spraytest_state["error"] = None
            else:
                _spraytest_state["error"] = str(e)
                _spraytest_state["log"].append("⚠ " + str(e))
                _spraytest_state["log"].append(traceback.format_exc()[:600])
                _spraytest_state["status"] = "error"

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/spraytest/status")
def spraytest_status():
    return jsonify({k: _spraytest_state[k]
                    for k in ("status", "progress", "log", "result", "error")})


@app.route("/spraytest/abort", methods=["POST", "OPTIONS"])
def spraytest_abort():
    if request.method == "OPTIONS":
        return "", 200
    import blender_runner
    if _spraytest_state.get("status") != "running":
        return jsonify({"status": "idle", "note": "keine laufende Spray-Test-Runde"})
    _spraytest_abort["v"] = True
    killed = blender_runner.abort_current()
    _spraytest_state["log"].append("⛔ Abbruch angefordert…" + (" (Blender gestoppt)" if killed else ""))
    return jsonify({"status": "aborting", "killed": killed})


@app.route("/spraytest/rounds")
def spraytest_rounds():
    import ema_spraytest
    return jsonify(ema_spraytest.list_rounds())


@app.route("/spraytest/round/<rid>")
def spraytest_round(rid: str):
    if not _safe_name(rid):
        return jsonify({"error": "ungültig"}), 403
    import ema_spraytest
    data = ema_spraytest.load_round(rid)
    if not data:
        return jsonify({"error": "Runde nicht gefunden"}), 404
    return jsonify(data)


@app.route("/spraytest/round/<rid>/marked", methods=["POST", "OPTIONS"])
def spraytest_round_marked(rid: str):
    if request.method == "OPTIONS":
        return "", 200
    if not _safe_name(rid):
        return jsonify({"error": "ungültig"}), 403
    import ema_spraytest
    ids = (request.get_json(force=True) or {}).get("marked") or []
    data = ema_spraytest.set_marked(rid, ids)
    if data is None:
        return jsonify({"error": "Runde nicht gefunden"}), 404
    return jsonify({"status": "ok", "marked": data.get("marked")})


@app.route("/spraytest/round/<rid>/delete", methods=["POST", "OPTIONS"])
def spraytest_round_delete(rid: str):
    if request.method == "OPTIONS":
        return "", 200
    if not _safe_name(rid):
        return jsonify({"error": "ungültig"}), 403
    import ema_spraytest
    ok = ema_spraytest.delete_round(rid)
    return jsonify({"status": "deleted" if ok else "missing"})


@app.route("/spraytest/video/<rid>/<vid>")
def spraytest_video(rid: str, vid: str):
    if not (_safe_name(rid) and _safe_name(vid)):
        return jsonify({"error": "ungültig"}), 403
    import ema_spraytest
    beauty = str(request.args.get("beauty") or "") not in ("", "0", "false")
    mp4 = ema_spraytest.video_path(rid, vid, beauty=beauty)
    if not mp4:
        return jsonify({"error": "Kein Video für diese Variante"}), 404
    return send_file(mp4, mimetype="video/mp4")


@app.route("/spraytest/favorites", methods=["GET", "POST", "OPTIONS"])
def spraytest_favorites():
    """💾 Spray-Favoriten: GET = Liste, POST = {name, params, sim, src} speichern."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_spraytest
    if request.method == "GET":
        return jsonify(ema_spraytest.list_favorites())
    fav = ema_spraytest.save_favorite(request.get_json(force=True) or {})
    return jsonify({"status": "ok", "favorite": fav})


@app.route("/spraytest/favorites/<fid>/delete", methods=["POST", "OPTIONS"])
def spraytest_favorite_delete(fid: str):
    if request.method == "OPTIONS":
        return "", 200
    if not _safe_name(fid):
        return jsonify({"error": "ungültig"}), 403
    import ema_spraytest
    ok = ema_spraytest.delete_favorite(fid)
    return jsonify({"status": "deleted" if ok else "missing"})


@app.route("/spraytest/beauty", methods=["POST", "OPTIONS"])
def spraytest_beauty():
    """✨ Schönheits-Render: EINE Variante einer Runde hochauflösend neu backen
    (Body {rid, vid, resolution?, frames?, slowmo?}); teilt _spraytest_state."""
    if request.method == "OPTIONS":
        return "", 200
    import blender_runner
    if not blender_runner.BLENDER_OK:
        return jsonify({"error": blender_runner.INSTALL_HINT, "need_install": True}), 503
    if _spraytest_state["status"] == "running" or _oil_state["status"] == "running":
        return jsonify({"error": "Es läuft bereits ein Blender-Job (Spritzöl/Spray-Test)"}), 409
    data = request.get_json(force=True) or {}
    rid, vid = str(data.get("rid") or ""), str(data.get("vid") or "")
    if not (_safe_name(rid) and _safe_name(vid)):
        return jsonify({"error": "ungültig"}), 403

    _spraytest_abort["v"] = False
    blender_runner.clear_abort()
    _spraytest_state.update({"status": "running", "progress": 0, "log": [],
                             "result": None, "error": None})

    def _worker():
        import ema_spraytest, traceback
        def cb(msg, pct=None):
            _spraytest_state["log"].append(msg)
            if pct is not None:
                _spraytest_state["progress"] = int(pct)
        try:
            res = ema_spraytest.run_beauty(rid, vid, opts=data, progress_cb=cb,
                                           cancel_cb=lambda: _spraytest_abort["v"])
            _spraytest_state["result"] = res
            if res.get("aborted"):
                _spraytest_state["status"] = "aborted"
            elif res.get("ok"):
                _spraytest_state["status"] = "done"
            else:
                _spraytest_state["error"] = res.get("error")
                _spraytest_state["status"] = "error"
            _spraytest_state["progress"] = 100
        except Exception as e:
            if _spraytest_abort["v"] or "abgebrochen" in str(e).lower():
                _spraytest_state["log"].append("⛔ Abgebrochen.")
                _spraytest_state["status"] = "aborted"
                _spraytest_state["error"] = None
            else:
                _spraytest_state["error"] = str(e)
                _spraytest_state["log"].append("⚠ " + str(e))
                _spraytest_state["log"].append(traceback.format_exc()[:600])
                _spraytest_state["status"] = "error"

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/em3d/preview", methods=["POST", "OPTIONS"])
def em3d_preview():
    """Schnelle 3D-MODELL-Vorschau (Gmsh-Mesh → vtk-Render), OHNE Elmer. Teilt sich
    Status/Anzeige mit /em3d (``_em3d_state``)."""
    if request.method == "OPTIONS":
        return "", 200
    if _em3d_state["status"] == "running":
        return jsonify({"error": "3D-Job läuft bereits"}), 409
    data = _axial_ergaenzen(request.get_json(force=True) or {})
    proj_dir, proj_id = _em3d_project_dir(data)
    _em3d_abort["v"] = False
    _em3d_state.update({"status": "running", "progress": 0, "log": [],
                        "result": None, "error": None})

    def _worker():
        import ema_em3d
        def cb(msg, pct=None):
            _em3d_state["log"].append(msg)
            if pct is not None:
                _em3d_state["progress"] = int(pct)
        try:
            res = ema_em3d.render_model_preview(data, proj_dir, progress_cb=cb)
            res["project_id"] = proj_id
            _em3d_state.update({"result": res, "status": "done", "progress": 100})
        except Exception as e:
            # **Dieselbe Abschlussbehandlung wie die uebrigen em3d-Wege.**
            # Diese Route fuehrte ihre eigene -- also ohne die Unterscheidung
            # „begruendetes Nein gegen Absturz", und ein sauberer Befund (die
            # Maschinenart traegt die Stufe nicht, der Flussweg gehoert
            # woandershin) stand hier mit sechs Zeilen Python darunter.
            _em3d_finish_error(e)

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


@app.route("/em3d/vtu")
def em3d_vtu():
    """Lädt die VTU-Ergebnisdatei (ParaView) des letzten 3D-Laufs herunter."""
    res = _em3d_state.get("result") or {}
    vtu = res.get("vtu_path")
    if not vtu or not os.path.exists(vtu):
        return jsonify({"error": "keine VTU vorhanden"}), 404
    return send_file(vtu, as_attachment=True, download_name="motor_3d_feld.vtu")


def _em3d_point_path(list_key, single_key):
    """Löst den Browser-VTP-/Linien-Pfad auf: optional ``?i=<index>`` wählt beim Sweep
    den i-ten Betriebspunkt (``sweep_vtp``/``sweep_lines``); sonst der Detail-/Einzelpfad."""
    res = _em3d_state.get("result") or {}
    i = request.args.get("i")
    if i is not None:
        try:
            idx = int(i)
            paths = res.get(list_key) or []
            if 0 <= idx < len(paths) and paths[idx]:
                return paths[idx]
        except (ValueError, TypeError):
            pass
    return res.get(single_key)


@app.route("/em3d/vtp")
def em3d_vtp():
    """Serviert die schlanke .vtp (Festkörper-Oberfläche, |B|) für den eingebetteten
    vtk.js-Browser-Viewer. ``?i=`` wählt beim Sweep den jeweiligen Drehzahl-Punkt."""
    vtp = _em3d_point_path("sweep_vtp", "vtp_path")
    if not vtp or not os.path.exists(vtp):
        return jsonify({"error": "keine VTP vorhanden"}), 404
    return send_file(vtp, mimetype="application/octet-stream")


@app.route("/em3d/streamlines")
def em3d_streamlines():
    """Serviert die Feldlinien-.vtp (Polylinien, |B|) für den Browser-Viewer.
    ``?i=`` wählt beim Sweep den jeweiligen Drehzahl-Punkt."""
    lines = _em3d_point_path("sweep_lines", "lines_path")
    if not lines or not os.path.exists(lines):
        return jsonify({"error": "keine Feldlinien vorhanden"}), 404
    return send_file(lines, mimetype="application/octet-stream")


@app.route("/vendor/<path:name>")
def vendor_file(name):
    """Lokal eingebettete JS-Bibliotheken (z. B. vtk.js für den 3D-Browser-Viewer)."""
    if not _safe_name(name):
        return jsonify({"error": "ungültiger Name"}), 403
    vdir = os.path.join(os.path.dirname(__file__), "vendor")
    if not os.path.exists(os.path.join(vdir, name)):
        return jsonify({"error": "nicht gefunden"}), 404
    return send_from_directory(vdir, name)


@app.route("/em3d/paraview")
def em3d_paraview():
    """Öffnet die VTU des letzten 3D-Laufs direkt in der ParaView-GUI (wie „🔧 FreeCAD"
    das FCStd öffnet). Lädt die Datei, färbt nach |B| und passt die Kamera an."""
    import subprocess, shutil
    res = _em3d_state.get("result") or {}
    vtu = res.get("vtu_path")
    if not vtu or not os.path.exists(vtu):
        return jsonify({"error": "Keine 3D-Ergebnisdatei — erst 3D-Feld berechnen"}), 404
    pv = shutil.which("paraview")
    if not pv:
        return jsonify({"error": "ParaView nicht gefunden. Installation: sudo apt install paraview",
                        "need_install": True}), 503
    # --data lädt die VTU direkt als Quelle (robust über alle ParaView-Builds; das
    # Einfärben nach |B| ist dann ein Klick auf „magnetic flux density"/„Apply").
    try:
        subprocess.Popen([pv, "--data=" + vtu],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        return jsonify({"error": f"ParaView starten fehlgeschlagen: {e}"}), 500
    return jsonify({"status": "launched", "file": vtu})


@app.route("/em3d/submodel", methods=["POST", "OPTIONS"])
def em3d_submodel():
    """ROI-Verfeinerung: rechnet das VOLLE Modell mit dem im Body übergebenen Quader
    (``roi_box`` xmin..zmax mm, ``refine_factor``) lokal feiner neu und löst komplett neu
    (normaler Außenrand, KEINE BC-Übertragung — ein echtes Submodell mit B-Rand explodiert in
    diesem Elmer-Build, s. memory project_em3d_submodel_bc). Teilt ``_em3d_state`` + alle
    Viewer-Routen mit /em3d (eigene VTU/VTP). 503 wenn Elmer fehlt."""
    if request.method == "OPTIONS":
        return "", 200
    import elmer_runner
    if not elmer_runner.ELMER_OK:
        return jsonify({"error": elmer_runner.INSTALL_HINT, "need_install": True}), 503
    if _em3d_state["status"] == "running":
        return jsonify({"error": "3D-Berechnung läuft bereits"}), 409
    data = _axial_ergaenzen(request.get_json(force=True) or {})
    if not data.get("roi_box"):
        return jsonify({"error": "Kein Verfeinerungsgebiet (roi_box) angegeben"}), 400

    proj_dir, proj_id = _em3d_project_dir(data)

    _em3d_abort["v"] = False
    _em3d_state.update({"status": "running", "progress": 0, "log": [],
                        "result": None, "error": None})

    def _worker():
        import ema_em3d
        def cb(msg, pct=None):
            _em3d_state["log"].append(msg)
            if pct is not None:
                _em3d_state["progress"] = int(pct)
        try:
            res = ema_em3d.run_em3d_refine(data, proj_dir, progress_cb=cb)
            res["project_id"] = proj_id
            _em3d_state["result"] = res
            _em3d_state["status"] = "done"
            _em3d_state["progress"] = 100
        except Exception as e:
            # Gemeinsamer Abschluss (s. /em3d/preview): sonst steht unter einem
            # begruendeten Nein ein Traceback, und die vierte Abschrift derselben
            # sechs Zeilen waere die vierte Gelegenheit, sie auseinanderlaufen
            # zu lassen.
            _em3d_finish_error(e)

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


# ── 3D-Lauf speichern / aufrufen (benannter Store, unabhängig vom Analyse-Projekt) ──

_EM3D_RUN_FILEKEYS = ("vtu_path", "vtp_path", "lines_path")


def _em3d_copy_run_files(res, dest):
    """Kopiert die Feld-Dateien eines 3D-Ergebnisses (VTU/VTP/Feldlinien + alle Sweep-
    Punkte) nach ``dest`` und gibt ein neues Result-Dict mit auf ``dest`` umgeschriebenen
    Pfaden zurück (base64-Bilder bleiben inline → Viewer ohne Neurechnen)."""
    import shutil, copy
    out = copy.deepcopy(res)
    os.makedirs(dest, exist_ok=True)

    def _cp(src):
        if src and os.path.exists(src):
            dst = os.path.join(dest, os.path.basename(src))
            try:
                shutil.copy(src, dst); return dst
            except Exception:
                return src
        return src
    for k in _EM3D_RUN_FILEKEYS:
        if out.get(k):
            out[k] = _cp(out[k])
    for lk in ("sweep_vtp", "sweep_lines"):
        if isinstance(out.get(lk), list):
            out[lk] = [_cp(p) for p in out[lk]]
    det = out.get("detail")
    if isinstance(det, dict):
        for k in _EM3D_RUN_FILEKEYS:
            if det.get(k):
                det[k] = _cp(det[k])
    return out


def _em3d_store_run(res, name, config):
    """Legt einen 3D-Lauf benannt im Store des aktiven Projekts ab (``em3d_runs/<id>/``):
    kopiert die Feld-Dateien (VTU/VTP/Feldlinien) hinein und schreibt ``result.json`` +
    ``config.json``. Gibt ``(rid, None)`` bei Erfolg zurück, sonst ``(None, fehlermeldung)``.
    Von der /em3d/save-Route UND vom Job-Auto-Speichern (``_exec_em3d*``) genutzt."""
    name = (name or "").strip() or time.strftime("%Y%m%d_%H%M%S")
    rid = time.strftime("%Y%m%d_%H%M%S") + "_" + "".join(
        c for c in name if c.isalnum() or c in "-_")[:40]
    if not _safe_name(rid):
        return None, "ungültiger Name"
    runs_root = _em3d_runs_root()
    if not runs_root:
        return None, "Kein aktives Projekt – bitte erst ein Projekt wählen"
    dest = os.path.join(runs_root, rid)
    try:
        stored = _em3d_copy_run_files(res, dest)
        stored["saved_id"] = rid
        with open(os.path.join(dest, "result.json"), "w") as f:
            json.dump(stored, f, ensure_ascii=False)
        with open(os.path.join(dest, "config.json"), "w") as f:
            json.dump({"name": name, "timestamp": time.strftime("%Y-%m-%d %H:%M"),
                       "config": config or {}}, f, ensure_ascii=False)
    except Exception as e:
        return None, f"Speichern fehlgeschlagen: {e}"
    return rid, None


@app.route("/em3d/save", methods=["POST", "OPTIONS"])
def em3d_save():
    """Speichert den zuletzt fertig berechneten 3D-Lauf benannt ab (Config aus dem Body +
    Kennwerte/Feld aus ``_em3d_state``). Body = {name, config}."""
    if request.method == "OPTIONS":
        return "", 200
    data = request.get_json(force=True) or {}
    res = _em3d_state.get("result")
    if not res or _em3d_state.get("status") != "done":
        return jsonify({"error": "Kein fertiger 3D-Lauf zum Speichern"}), 400
    name = (data.get("name") or "").strip() or time.strftime("%Y%m%d_%H%M%S")
    rid, err = _em3d_store_run(res, name, data.get("config") or {})
    if err:
        code = 400 if "Projekt" in err else (403 if "ungültig" in err else 500)
        return jsonify({"error": err}), code
    return jsonify({"status": "saved", "id": rid, "name": name})


@app.route("/em3d/saved")
def em3d_saved_list():
    """Liste gespeicherter 3D-Läufe des aktiven Projekts (id, Name, Zeit, B_gap, …)."""
    out = []
    runs_root = _em3d_runs_root()
    if not runs_root:
        return jsonify(out)
    for rid in sorted(os.listdir(runs_root), reverse=True):
        d = os.path.join(runs_root, rid)
        cfgp = os.path.join(d, "config.json")
        if not os.path.isdir(d) or not os.path.exists(cfgp):
            continue
        try:
            with open(cfgp) as f:
                cfg = json.load(f)
            res = {}
            rp = os.path.join(d, "result.json")
            if os.path.exists(rp):
                with open(rp) as f:
                    res = json.load(f)
            op = res.get("operating_point") or {}
            out.append({"id": rid, "name": cfg.get("name", rid),
                        "timestamp": cfg.get("timestamp", ""),
                        "b_gap": res.get("b_gap_mid_peak"),
                        "excitation": op.get("excitation"),
                        "is_sweep": bool(res.get("sweep")),
                        "is_submodel": res.get("source") in ("submodel", "refine")})
        except Exception:
            continue
    return jsonify(out)


@app.route("/em3d/saved/<rid>")
def em3d_saved_load(rid):
    """Lädt einen gespeicherten 3D-Lauf: setzt ``_em3d_state['result']`` (Pfade zeigen in
    den Store) → die Viewer-Routen /em3d/vtp|vtu|streamlines|paraview bedienen ihn ohne
    Neurechnen. Liefert {config, result}."""
    if not _safe_name(rid):
        return jsonify({"error": "ungültiger Name"}), 403
    runs_root = _em3d_runs_root()
    if not runs_root:
        return jsonify({"error": "Kein aktives Projekt"}), 400
    d = os.path.join(runs_root, rid)
    rp = os.path.join(d, "result.json")
    if not os.path.exists(rp):
        return jsonify({"error": "Lauf nicht gefunden"}), 404
    if _em3d_state.get("status") == "running":
        return jsonify({"error": "3D-Berechnung läuft gerade"}), 409
    try:
        with open(rp) as f:
            res = json.load(f)
        cfg = {}
        cfgp = os.path.join(d, "config.json")
        if os.path.exists(cfgp):
            with open(cfgp) as f:
                cfg = json.load(f)
    except Exception as e:
        return jsonify({"error": f"Laden fehlgeschlagen: {e}"}), 500
    _em3d_state.update({"status": "done", "progress": 100, "log": [], "error": None,
                        "result": res})
    return jsonify({"config": cfg.get("config") or {}, "result": res,
                    "name": cfg.get("name", rid)})


@app.route("/em3d/saved/<rid>/delete", methods=["POST", "OPTIONS"])
def em3d_saved_delete(rid):
    if request.method == "OPTIONS":
        return "", 200
    if not _safe_name(rid):
        return jsonify({"error": "ungültiger Name"}), 403
    runs_root = _em3d_runs_root()
    if not runs_root:
        return jsonify({"error": "Kein aktives Projekt"}), 400
    d = os.path.join(runs_root, rid)
    if not os.path.isdir(d):
        return jsonify({"error": "Lauf nicht gefunden"}), 404
    # Ueber den Papierkorb wie jede Loeschung -- ein gespeicherter 3-D-Lauf ist
    # Netz, Loesung, Bilder und Video, also Stunden Rechenzeit.
    import ema_ablage
    # Das Projekt kommt aus dem Store-Pfad (``<projekt>/em3d_runs``) und NICHT
    # aus ``_em3d_project_dir``: das legt ohne aktives Projekt eines an, und
    # eine Loeschung darf kein Projekt erzeugen.
    r = ema_ablage.entsorgen(d, "gespeicherter 3-D-Lauf verworfen",
                             bestaetigt=True,
                             project_dir=os.path.dirname(runs_root))
    if not r.get("ok"):
        return jsonify({"error": r.get("grund", "nicht entsorgt")}), 400
    return jsonify({"status": "deleted", "id": rid, "papierkorb": r["korb"]})


@app.route("/smoke_test", methods=["POST", "OPTIONS"])
def smoke_test_run():
    """Run smoke_test.py in a subprocess — fast (~15 s) or, with ``cad``, real.

    ``{"cad": true}`` reicht ``--cad`` durch: FreeCAD baut dann wirklich (Voll-
    motor + Laeufer-FEM und die SCHEIBE ueber ``ema_axial_cad``) und der Lauf
    dauert Minuten. Ohne die Flagge bleibt es genau beim bisherigen Verhalten.
    Gebraucht wurde sie, weil der Knopf beim Axialfluss ausgerechnet die neue
    Stufe uebersprang — „Smoketest bei Axialfluss ist ohne CAD" (09.10.2026).
    """
    if request.method == "OPTIONS":
        return "", 200
    if _smoke_state["status"] == "running":
        return jsonify({"error": "Smoke-Test läuft bereits"}), 409
    mit_cad = bool((request.get_json(silent=True) or {}).get("cad"))
    _smoke_state.update({"status": "running", "progress": 0, "log": [],
                         "result": None, "error": None, "cad": mit_cad})
    threading.Thread(target=_run_smoke, args=(mit_cad,), daemon=True).start()
    return jsonify({"status": "started", "cad": mit_cad}), 202


def _run_smoke(mit_cad: bool = False):
    import subprocess, sys, re
    _ansi = re.compile(r"\x1b\[[0-9;]*m")
    try:
        script = os.path.join(os.path.dirname(__file__), "smoke_test.py")
        proc = subprocess.Popen(
            [sys.executable, script] + (["--cad"] if mit_cad else []),
            cwd=os.path.dirname(__file__),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in proc.stdout:
            _smoke_state["log"].append(_ansi.sub("", line.rstrip("\n")))
            _smoke_state["log"] = _smoke_state["log"][-300:]
        proc.wait()
        ok = (proc.returncode == 0)
        summary = next((l for l in reversed(_smoke_state["log"]) if "RESULT:" in l), "")
        _smoke_state["result"] = {"ok": ok, "returncode": proc.returncode,
                                  "summary": summary}
        _smoke_state["progress"] = 100
        _smoke_state["status"]   = "done" if ok else "error"
    except Exception as e:
        _smoke_state["error"]  = str(e)
        _smoke_state["log"].append("⚠ " + str(e))
        _smoke_state["status"] = "error"


@app.route("/smoke_test/status")
def smoke_test_status():
    # `cad` reist mit: sonst steht am Ende „28 bestanden" da, ohne dass
    # erkennbar waere, ob FreeCAD dabei war -- und genau das war die Frage.
    return jsonify({k: _smoke_state.get(k)
                    for k in ("status", "progress", "log", "result", "error",
                              "cad")})


@app.route("/preview_field", methods=["POST", "OPTIONS"])
def preview_field():
    """Render a single field frame (no FreeCAD/FEM/animation) for a quick preview."""
    if request.method == "OPTIONS":
        return "", 200
    if _state["status"] == "running":
        return jsonify({"error": "Pipeline läuft bereits"}), 409
    data = request.get_json(force=True)
    try:
        from ema_pipeline import render_preview_frame
        out = render_preview_frame(data)
        return jsonify(out)
    except Exception as e:
        import traceback
        return jsonify({"error": str(e), "trace": traceback.format_exc()[:400]}), 500


@app.route("/optimize", methods=["POST", "OPTIONS"])
def optimize_start():
    """Start an LLM-steered target-value optimisation (fast analytical evaluator).
    Body = {base_payload, objective, constraints, free, iterations, batch}."""
    if request.method == "OPTIONS":
        return "", 200
    if _opt_state["status"] == "running":
        return jsonify({"error": "Optimierung läuft bereits"}), 409
    spec = request.get_json(force=True)
    _opt_state.update({"status": "running", "progress": 0, "log": [],
                       "result": None, "error": None})
    threading.Thread(target=_optimize_body, args=(spec,), daemon=True).start()
    return jsonify({"status": "started"}), 202


def _optimize_body(spec):
    """Synchroner Lauf-Körper der Zielwertoptimierung — von der Route (im Thread) UND der
    Job-Warteschlange (direkt) genutzt. Erwartet, dass ``_opt_state`` bereits auf running
    gesetzt wurde."""
    import ema_optimize
    def cb(msg, pct=None):
        _opt_state["log"].append(msg)
        if pct is not None:
            _opt_state["progress"] = int(pct)
    try:
        _opt_state["result"] = ema_optimize.optimize(spec, progress_cb=cb)
        _opt_state["status"] = "done"
        _opt_state["progress"] = 100
    except Exception as e:
        import traceback
        _opt_state["error"] = str(e)
        _opt_state["log"].append("⚠ " + str(e))
        _opt_state["status"] = "error"
        print(traceback.format_exc())


@app.route("/optimize/status")
def optimize_status():
    return jsonify({
        "status":   _opt_state["status"],
        "progress": _opt_state["progress"],
        "log":      _opt_state["log"][-40:],
        "result":   _opt_state["result"],
        "error":    _opt_state["error"],
    })


@app.route("/text2ema", methods=["POST", "OPTIONS"])
def text2ema():
    """Derive an IPM parameter set from a free-text application description (LLM).
    Body: {description}. Returns {params, begruendung, model}."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_text2ema
    data = request.get_json(force=True)
    model = (data.get("model") or "").strip() or None
    try:
        return jsonify(ema_text2ema.derive(data.get("description", ""), model=model))
    except urllib.error.URLError:
        return jsonify({"error": "Ollama nicht erreichbar (localhost:11434)."}), 503
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _rpm_base_von(ema_analysis, geom, perf, v_dc_1t):
    """Eckdrehzahl -- die Rechnung steht in ``ema_analysis.eckdrehzahl``.

    Hier stand bis zum 15.09.2026 eine Abschrift der Formel. Sie war richtig,
    aber eine zweite Fassung derselben Zahl ist genau das, woran die Pipeline
    gescheitert ist (``BEFUNDE.md``, 15.09.2026).
    """
    return ema_analysis.eckdrehzahl(geom, float(perf["B_gap_T"]), v_dc_1t)


@app.route("/umrichter", methods=["POST"])
def umrichter_pruefen():
    """Die Leistungselektronik pruefen — dieselbe Rechnung wie das Verb.

    Die Karte im Betrieb-Reiter rechnet ausdruecklich NICHT selbst: die
    Teilbarkeitsregel (``slots % 3k``, ganze Polzahl je Sektor, ``q >= k`` fuer
    den Versatz) haengt an der Wicklung, und eine zweite Fassung davon in
    JavaScript waere die Abschrift, die beim ersten geaenderten Nenner
    auseinanderlaeuft — derselbe Grund, aus dem ``magnetLegs`` per Test gegen
    die Python-Fassung genagelt wird.
    """
    import ema_umrichter
    data = request.get_json(force=True, silent=True) or {}
    payload = data.get("payload") or {}
    geom = payload.get("geom") or {}
    if not geom:
        return jsonify({"error": "Keine Geometrie im Payload"}), 400
    rpm = float(payload.get("rpm_to") or payload.get("rpm_from") or 0.0)
    try:
        z = ema_umrichter.zerlegung(geom, rpm)
    except Exception as exc:                                     # noqa: BLE001
        return jsonify({"error": f"{type(exc).__name__}: {exc}"}), 500

    # ── Die dq-Groessen der WIRKLICHEN Maschine, fuer die Live-Vorschau ──────
    #
    # Sie rechnet ihr Moment aus `PHYS.Psi/Ld/Lq` -- und die standen bis zum
    # 13.09.2026 als Literale im JavaScript (Psi 0,09, Ld 0,3 mH, Lq 0,8 mH,
    # 800 V, Eckdrehzahl 5000). Das FELDBILD der Vorschau nutzte die gezeichnete
    # Geometrie, das dq-Modell darueber eine erfundene Maschine; wer in der
    # Umrichterkarte 200 A einstellte, sah weiter 800 A.
    #
    # Hier, nicht als zweite Formel im Browser: `compute_advanced_em` und
    # `umrichter()` sind die Quellen, und sie bleiben es.
    maschine = {}
    if data.get("maschine"):
        try:
            import ema_analysis
            axial = float(payload.get("axial_len") or geom.get("axialLen") or 80.0)
            em = ema_analysis.run_em_analysis(geom, N=140, rotor_angle=0.0,
                                              axial_mm=axial)
            perf = em["performance"]
            adv = ema_analysis.compute_advanced_em(
                geom, perf, axial,
                float(payload.get("rpm_from") or 0.0) or rpm,
                rpm or 10000.0, float(payload.get("load_nm") or 0.0))
            u = ema_analysis.umrichter(geom, rpm)
            maschine = {
                # In SI, damit die Vorschau nichts umrechnen muss -- eine
                # Einheitenwandlung im Browser waere die naechste stille Falle.
                "psi_pm_Wb": float(adv.get("psi_pm_Wb") or 0.0),
                "Ld_H": float(adv.get("Ld_mH") or 0.0) / 1e3,
                "Lq_H": float(adv.get("Lq_mH") or 0.0) / 1e3,
                # Der Schluessel heisst schlicht `xi` -- der erste Entwurf
                # riet `xi_LqLd`/`saliency` und bekam die 1,0 aus dem Rueckfall,
                # also eine nicht-saliente Maschine, wo 2,14 stehen.
                "xi": float(adv.get("xi") or 1.0),
                # Die Eckdrehzahl steht in KEINEM Ergebnis -- `estimate_dq_currents`
                # bildet sie intern (ema_analysis.py:1338): 40 % der
                # Klemmenspannung gegen die Gegen-EMK bei 1000 1/min. Hier
                # genauso gerechnet und nicht geraten; die Live-Vorschau hatte
                # dafuer bisher die Zahl 5000 im Quelltext stehen.
                "rpm_base": _rpm_base_von(ema_analysis, geom, perf, u["v_dc_1t"]),
                "Kt_Nm_per_A": float(perf.get("Kt_Nm_per_A") or 0.0),
                "B_gap_T": float(perf.get("B_gap_T") or 0.0),
                # Auf EINE Windung bezogen -- dieselbe Bezugsgroesse, mit der
                # Kt und die Stroeme der Vorschau rechnen.
                "i_max_A": float(u["i_max_1t"]),
                "v_dc_V": float(u["v_dc_1t"]),
                "n_module": int(u.get("n_module") or 1),
                "quelle": "compute_advanced_em + umrichter",
                "art": "pmsm", "schlupf": 0.0, "modell": "",
            }
            # Bis hierher ist das der PM-Pfad: `_analytical_Bgap` aus Br und
            # Magnetdicke. Fuer eine Bauart OHNE Magnete waeren das die Zahlen
            # einer anderen Maschine -- gemeldet als „bei der Simulation der ASM
            # sieht es so aus, als waeren die Magnete der PSM noch enthalten",
            # und genau so war es: psi, Ld, Lq und die Eckdrehzahl kamen aus dem
            # Magnetmodell. Jede Art rechnet ihren Betriebspunkt selbst; das
            # Modul dazu kommt aus `ema_maschinenart.rechenmodul`, nicht aus
            # einer zweiten Liste hier.
            import ema_maschinenart as _MAu
            _code = _MAu.art_code(geom)
            _mod = _MAu.rechenmodul(_code)
            if _mod is not None:
                _bp = _mod.betriebspunkt(
                    geom, axial, rpm or 5000.0,
                    float(payload.get("load_nm") or 0.0) or 1.0)
                _kt = float(_bp.get("Kt_Nm_per_A") or 0.0)
                _p = max(int(geom.get("p") or 1), 1)
                # psi aus dem eigenen Kt, wo die Art es nicht selbst nennt:
                # Kt = 1,5*p*psi ist die Umkehrung derselben Gleichung, mit der
                # `compute_performance` Kt bildet -- keine zweite Formel.
                _psi = _bp.get("psi_Wb")
                if _psi is None:
                    _psi = _kt / max(1.5 * _p, 1e-9)
                maschine.update({
                    "art": _code,
                    "psi_pm_Wb": float(_psi),
                    "Kt_Nm_per_A": _kt,
                    "B_gap_T": float(_bp.get("B_gap_T") or maschine["B_gap_T"]),
                    "schlupf": float(_bp.get("schlupf") or 0.0),
                    # Ld/Lq nur, wo die Art sie WIRKLICH rechnet (SynRM). Sonst
                    # 0: eine aus dem Magnetmodell uebernommene Salienz waere
                    # genau die stille Fremdzahl, gegen die das hier steht.
                    "Ld_H": float(_bp["Ld_mH"]) / 1e3 if "Ld_mH" in _bp else 0.0,
                    "Lq_H": float(_bp["Lq_mH"]) / 1e3 if "Lq_mH" in _bp else 0.0,
                    "xi": float(_bp.get("xi") or 1.0),
                    "quelle": f"{_mod.__name__}.betriebspunkt + umrichter",
                    "modell": _MAu.hole(_code).label.split("—")[0].strip(),
                    "ohne_salienz": "Ld_mH" not in _bp,
                })
        except Exception as exc:                                 # noqa: BLE001
            maschine = {"fehler": f"{type(exc).__name__}: {exc}"}

    # Welche Nut zu welchem System gehoert -- damit die Vorschau die Nuten
    # einfaerben kann, OHNE die Regel ein zweites Mal in JavaScript zu fuehren.
    zuordnung = []
    try:
        zuordnung = ema_umrichter.system_je_nut(
            int(geom.get("slots") or 0), z["k"], z["topologie"])
    except Exception:                                            # noqa: BLE001
        zuordnung = []

    aus, bilder = {}, []
    if data.get("ausfall") and z["k"] > 1:
        try:
            import ema_analysis
            import ema_thermal
            axial = float(payload.get("axial_len") or geom.get("axialLen") or 80.0)
            em = ema_analysis.run_em_analysis(geom, N=140, rotor_angle=0.0,
                                              axial_mm=axial)
            adv = ema_analysis.compute_advanced_em(
                geom, em["performance"], axial,
                float(payload.get("rpm_from") or rpm), rpm,
                float(payload.get("load_nm") or 0.0))
            aus = ema_umrichter.ausfall(
                geom, adv, rpm,
                ema_thermal.rated_torque(geom, axial,
                                         payload.get("cooling", "water")))
        except Exception as exc:                                 # noqa: BLE001
            aus = {"moeglich": False,
                   "grund": f"nicht gerechnet: {type(exc).__name__}: {exc}"}

    # Bilder nur, wenn ein Projekt gebunden ist -- sie gehoeren neben die
    # Rechnung, nicht in einen Sammelordner.
    pdir = _state.get("project_dir")
    if data.get("bilder") and pdir and os.path.isdir(pdir):
        try:
            bilder = [os.path.basename(b) for b in ema_umrichter.bilder(
                geom, os.path.join(pdir, "charts"), aus or None)]
        except Exception:                                        # noqa: BLE001
            bilder = []

    # Die Huellkurven selbst sind zwei Listen zu je 80 Punkten und werden hier
    # nicht gebraucht -- die Karte zeigt Zahlen, das Bild zeigt die Kurve.
    schlank = {k: v for k, v in (aus or {}).items() if k not in ("voll", "rest")}
    return jsonify({**z, "ausfall": schlank, "bilder": bilder,
                    "maschine": maschine, "system_je_nut": zuordnung})


@app.route("/optimize/meta")
def optimize_meta():
    """Available free parameters + metrics for the optimiser UI."""
    import ema_optimize
    fp = {k: {"label": v["label"], "lo": v["lo"], "hi": v["hi"],
              "int": v["type"] is int}
          for k, v in ema_optimize.FREE_PARAMS.items()}
    return jsonify({"free_params": fp, "metrics": ema_optimize.METRICS})


@app.route("/getriebe", methods=["POST", "OPTIONS"])
def getriebe_start():
    """Getriebe auslegen — dieselbe Kette, die auch ``cae_cli.py getriebe`` fuehrt.

    Gerechnet wird in ``ema_getriebe.lauf``; hier steht nur der Faden, der
    Projektbezug und die Ablage. Zwei Abschriften derselben Kette waeren zwei
    Wege, die beim ersten Fehlerbericht auseinanderlaufen.

    Body: ``{art, einbau, stufen, i | n_ab, moment, drehzahl, werkstoff,
    planeten, schraegung, bauraum_axial, ohne_feld, cad, geom?, project_id?}``.
    Fehlen Moment/Drehzahl, werden sie aus dem Payload des Projekts genommen —
    genau wie beim Verb.
    """
    if request.method == "OPTIONS":
        return "", 200
    if _getriebe_state["status"] == "running":
        return jsonify({"error": "Eine Getriebeauslegung läuft bereits"}), 409
    data = request.get_json(force=True) or {}
    proj_dir, proj_id = _em3d_project_dir(data)

    # Geometrie und Betriebspunkt kommen aus dem Projekt, wenn sie nicht im
    # Rumpf stehen. Ohne beides ist keine Auslegung moeglich — das ist ein
    # Bedienfehler und wird als solcher gemeldet, nicht mit einer Annahme
    # ueberspielt.
    payload = {}
    try:
        with open(os.path.join(proj_dir, "meta.json"), encoding="utf-8") as f:
            payload = (json.load(f) or {}).get("payload") or {}
    except (OSError, ValueError):
        pass
    geom = data.get("geom") or payload.get("geom") or {}
    try:
        T_mot = float(data.get("moment") or payload.get("load_nm") or 0)
        n_mot = float(data.get("drehzahl") or payload.get("rpm_to")
                      or payload.get("rpm_from") or 0)
    except (TypeError, ValueError):
        T_mot = n_mot = 0.0
    if T_mot <= 0 or n_mot <= 0:
        return jsonify({"error": "Moment und Drehzahl fehlen — weder im Aufruf "
                                 "noch im Payload des Projekts."}), 400

    spec = {"art": data.get("art") or "stirnrad",
            "einbau": data.get("einbau") or "achsparallel",
            "stufen": int(data.get("stufen") or 1),
            "T_motor_Nm": T_mot, "n_motor_1pmin": n_mot,
            "werkstoff": data.get("werkstoff") or "einsatzgehaertet",
            "geom": geom,
            "n_planeten": int(data.get("planeten") or 3),
            "beta_grad": float(data.get("schraegung") or 0.0),
            "verzahnung": str(data.get("verzahnung") or "gerade"),
            "laenge_verfuegbar_mm": float(data.get("bauraum_axial") or 0.0)}
    if data.get("i"):
        spec["i"] = float(data["i"])
    elif data.get("n_ab"):
        spec["n_ab_1pmin"] = float(data["n_ab"])
    else:
        return jsonify({"error": "Weder 'i' noch 'n_ab' gegeben — die "
                                 "Uebersetzung muss irgendwoher kommen."}), 400

    mit_feld = not data.get("ohne_feld")
    mit_cad  = bool(data.get("cad"))
    uebernehmen = bool(data.get("uebernehmen"))
    _getriebe_state.update({"status": "running", "progress": 0, "log": [],
                            "result": None, "error": None,
                            "project_id": proj_id})

    def _worker():
        import ema_getriebe as GT
        def _sag(text, pct=None):
            _getriebe_state["log"].append(str(text))
            if pct is not None:
                _getriebe_state["progress"] = int(pct)
        try:
            _sag("Auslegung …", 10)
            erg = GT.lauf(spec, proj_dir, mit_feld=mit_feld, mit_cad=mit_cad,
                          melde=_sag)
            _getriebe_state["progress"] = 90
            text = GT.als_text(erg)
            # Wie beim Verb: das Ergebnis ueberlebt das Fenster. Steckbrief und
            # Bericht lesen genau diese Ablage.
            try:
                import ema_steckbrief
                ema_steckbrief.ablegen(proj_dir, "getriebe", text, daten=erg,
                                       befehl="POST /getriebe",
                                       ok=GT.bestanden(erg))
            except Exception as e:                           # noqa: BLE001
                _sag(f"(nicht abgelegt: {type(e).__name__}: {e})")
            # Uebernehmen ist der Schritt, der die Auslegung wirksam macht:
            # ``ema_drivecycle.compute_drivetrain`` liest ``vehicle["getriebe"]``,
            # und ohne diesen Schritt schreibt den Schluessel niemand. Die
            # VERZAHNUNG muss dafuer tragen; wo der Satz sitzt, geht den
            # Fahrzyklus nichts an.
            if uebernehmen:
                if erg.get("haelt") is False:
                    erg["uebernommen"] = ("nein: die Verzahnung traegt nicht — "
                                          "ein Getriebe, das nicht haelt, hat "
                                          "auch keinen Wirkungsgrad, mit dem "
                                          "sich rechnen liesse")
                else:
                    import cae_cli
                    fehler = cae_cli._getriebe_uebernehmen(proj_dir, erg)
                    erg["uebernommen"] = fehler and f"nein: {fehler}" or "ja"
                _sag("Uebernahme: " + erg["uebernommen"])
            erg["text"] = text
            erg["bestanden"] = GT.bestanden(erg)
            _getriebe_state["result"] = erg
            _getriebe_state["status"] = "done"
            _getriebe_state["progress"] = 100
        except Exception as e:                               # noqa: BLE001
            import traceback
            _getriebe_state["error"] = str(e)
            _getriebe_state["log"].append("⚠ " + str(e))
            _getriebe_state["status"] = "error"
            print(traceback.format_exc())

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started", "project_id": proj_id}), 202


@app.route("/getriebe/status")
def getriebe_status():
    return jsonify({
        "status":   _getriebe_state["status"],
        "progress": _getriebe_state["progress"],
        "log":      _getriebe_state["log"][-40:],
        "result":   _getriebe_state["result"],
        "error":    _getriebe_state["error"],
        "project_id": _getriebe_state.get("project_id"),
    })


@app.route("/design_ai", methods=["POST", "OPTIONS"])
def design_ai_start():
    """KI entwirft komplette Maschinen aus einer Beschreibung (Designer-Pfad).
    Body = {brief, n, model?, max_regen?}. Jeder Entwurf wird FreeCAD/FEM-frei
    vorsortiert; „schlechte" werden bis ``max_regen`` mal neu generiert. Returns
    variants (mit ``quality``-Urteil) + rejected/regenerated."""
    if request.method == "OPTIONS":
        return "", 200
    if _design_state["status"] == "running":
        return jsonify({"error": "KI-Entwurf läuft bereits"}), 409
    body  = request.get_json(force=True) or {}
    brief = body.get("brief", "") or body.get("description", "")
    n     = int(body.get("n", 3))
    max_regen = int(body.get("max_regen", 2))
    model = body.get("model") or LLM_MODEL
    _design_state.update({"status": "running", "progress": 0, "log": [],
                          "result": None, "error": None})

    def _worker():
        import ema_design_ai
        def cb(msg, pct=None):
            _design_state["log"].append(msg)
            if pct is not None:
                _design_state["progress"] = int(pct)
        try:
            _design_state["result"] = ema_design_ai.design_variants(
                brief, n=n, model=model, max_regen=max_regen, progress_cb=cb)
            _design_state["status"] = "done"
            _design_state["progress"] = 100
        except Exception as e:
            import traceback
            _design_state["error"] = str(e)
            _design_state["log"].append("⚠ " + str(e))
            _design_state["status"] = "error"
            print(traceback.format_exc())

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/design_ai_ranged", methods=["POST", "OPTIONS"])
def design_ai_ranged_start():
    """Bereichs-/Zufalls-Entwurf (Designer-Pfad). Body = {ranges, n, model?, max_regen?}
    mit ranges = {statorOD:[lo,hi], axialLen:[lo,hi], shaftD:[lo,hi]} (Luftspalt fest
    0,5–2 mm). Pro Variante werden die Maße zufällig gezogen + erzwungen, das LLM
    zeichnet Magnete/Barrieren. Gerechnet wird an festen Drehzahlen (result.rpm_list).
    Teilt sich Status/Polling mit ``/design_ai`` (``_design_state``)."""
    if request.method == "OPTIONS":
        return "", 200
    if _design_state["status"] == "running":
        return jsonify({"error": "KI-Entwurf läuft bereits"}), 409
    body   = request.get_json(force=True) or {}
    ranges = body.get("ranges") or {}
    brief  = body.get("brief", "") or ""
    n      = int(body.get("n", 3))
    max_regen = int(body.get("max_regen", 2))
    model  = body.get("model") or LLM_MODEL
    _design_state.update({"status": "running", "progress": 0, "log": [],
                          "result": None, "error": None})

    def _worker():
        import ema_design_ai
        def cb(msg, pct=None):
            _design_state["log"].append(msg)
            if pct is not None:
                _design_state["progress"] = int(pct)
        try:
            _design_state["result"] = ema_design_ai.design_variants_ranged(
                ranges, n=n, model=model, max_regen=max_regen, progress_cb=cb, brief=brief)
            _design_state["status"] = "done"
            _design_state["progress"] = 100
        except Exception as e:
            import traceback
            _design_state["error"] = str(e)
            _design_state["log"].append("⚠ " + str(e))
            _design_state["status"] = "error"
            print(traceback.format_exc())

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/design_ai/status")
def design_ai_status():
    return jsonify({
        "status":   _design_state["status"],
        "progress": _design_state["progress"],
        "log":      _design_state["log"][-40:],
        "result":   _design_state["result"],
        "error":    _design_state["error"],
    })


@app.route("/design_optimize", methods=["POST", "OPTIONS"])
def design_optimize_start():
    """Per-Magnet-Fein-Optimierung eines gezeichneten Custom-Designs.
    Body = {base_payload, magnets, barriers, objective, constraints, iterations, batch}."""
    if request.method == "OPTIONS":
        return "", 200
    if _design_opt_state["status"] == "running":
        return jsonify({"error": "Magnet-Optimierung läuft bereits"}), 409
    spec = request.get_json(force=True)
    _design_opt_state.update({"status": "running", "progress": 0, "log": [],
                              "result": None, "error": None})

    def _worker():
        import ema_design_optimize
        def cb(msg, pct=None):
            _design_opt_state["log"].append(msg)
            if pct is not None:
                _design_opt_state["progress"] = int(pct)
        try:
            _design_opt_state["result"] = ema_design_optimize.optimize_custom(spec, progress_cb=cb)
            _design_opt_state["status"] = "done"
            _design_opt_state["progress"] = 100
        except Exception as e:
            import traceback
            _design_opt_state["error"] = str(e)
            _design_opt_state["log"].append("⚠ " + str(e))
            _design_opt_state["status"] = "error"
            print(traceback.format_exc())

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/design_optimize/status")
def design_optimize_status():
    return jsonify({
        "status":   _design_opt_state["status"],
        "progress": _design_opt_state["progress"],
        "log":      _design_opt_state["log"][-40:],
        "result":   _design_opt_state["result"],
        "error":    _design_opt_state["error"],
    })


@app.route("/param_study", methods=["POST", "OPTIONS"])
def param_study_start():
    """Sweep ONE parameter from x to y in N steps at a FIXED speed (fast evaluator).
    Body = {payload, param, lo, hi, steps, rpm}."""
    if request.method == "OPTIONS":
        return "", 200
    if _study_state["status"] == "running":
        return jsonify({"error": "Parameterstudie läuft bereits"}), 409
    data = request.get_json(force=True)
    _study_state.update({"status": "running", "progress": 0, "log": [],
                         "result": None, "error": None,
                         "payload": data.get("payload")})   # kept for the study report
    threading.Thread(target=_param_study_body, args=(data,), daemon=True).start()
    return jsonify({"status": "started"}), 202


def _param_study_body(data):
    """Synchroner Lauf-Körper der Parameterstudie — von der Route (im Thread) UND der
    Job-Warteschlange (direkt) genutzt. Erwartet ``_study_state`` bereits auf running +
    ``payload`` gesetzt."""
    import ema_paramstudy
    def cb(msg, pct=None):
        _study_state["log"].append(msg)
        if pct is not None:
            _study_state["progress"] = int(pct)
    try:
        # EIGENER Ordner je Studie, VOR dem Lauf angelegt — die Feldbilder
        # entstehen waehrend des Laufs und muessen gleich dort landen.
        wurzel = ema_paramstudy.studien_wurzel(_study_projekt(data))
        kennung, pfad = ema_paramstudy.studie_anlegen(wurzel, data["param"])
        _study_ordner.update({"wurzel": wurzel, "kennung": kennung, "pfad": pfad})
        cb("🗂 Studienordner: %s" % pfad)
        res = ema_paramstudy.run_study(
            data["payload"], data["param"], data["lo"], data["hi"],
            steps=int(data.get("steps", 100)), rpm=data.get("rpm"),
            field_frames=int(data.get("field_frames", 0)),
            field_N=int(data.get("field_N", 300)),
            out_dir=pfad, progress_cb=cb)
        abl = ema_paramstudy.ablegen(res, pfad, payload=data.get("payload"),
                                     notiz=str(data.get("notiz", "")))
        res["kennung"] = kennung
        res["ordner"] = pfad
        res["gespeichert"] = bool(abl.get("ok"))
        if abl.get("ok"):
            cb("💾 Studie abgelegt: %s" % os.path.join(pfad, "studie.json"))
        else:
            cb("⚠ Ablage fehlgeschlagen: %s" % abl.get("error"))
        _study_state["result"] = res
        _study_state["status"] = "done"
        _study_state["progress"] = 100
    except Exception as e:
        import traceback
        _study_state["error"] = str(e)
        _study_state["log"].append("⚠ " + str(e))
        _study_state["status"] = "error"
        print(traceback.format_exc())


def _study_projekt(data):
    """Projektverzeichnis einer Studie: ausdrueckliche `project_id` im Payload,
    sonst das aktive Projekt — dieselbe Regel wie `_em3d_project_dir`, nur ohne
    ein frisches Projekt anzulegen (eine Studie ist kein Entwurf)."""
    pid = (data.get("project_id") or (data.get("payload") or {}).get("project_id"))
    if pid and _safe_name(pid):
        d = os.path.join(PROJECTS_ROOT, pid)
        if os.path.isdir(d):
            return d
    return _state.get("project_dir")


def _study_wurzel_von(pid):
    """Studienwurzel fuer die Store-Routen (`pid` oder aktives Projekt)."""
    import ema_paramstudy
    if pid in (None, "", "global"):
        return ema_paramstudy.GLOBALE_WURZEL
    if pid == "current":
        return ema_paramstudy.studien_wurzel(_state.get("project_dir"))
    if not _safe_name(pid):
        return None
    d = os.path.join(PROJECTS_ROOT, pid)
    return ema_paramstudy.studien_wurzel(d) if os.path.isdir(d) else None


@app.route("/param_study/gespeichert")
def param_study_saved_list():
    """Alle abgelegten Parameterstudien — je Studie EIN Ordner. ``?projekt=``
    waehlt das Projekt (``current`` = aktives, ``global`` = die projektlose
    Wurzel); ohne Angabe werden beide zusammengefuehrt, damit eine Studie nicht
    deshalb unauffindbar ist, weil beim Rechnen kein Projekt gebunden war."""
    import ema_paramstudy
    pid = request.args.get("projekt")
    if pid:
        w = _study_wurzel_von(pid)
        return jsonify([] if not w else
                       [{**e, "wurzel": pid} for e in ema_paramstudy.liste(w)])
    out = []
    akt = ema_paramstudy.studien_wurzel(_state.get("project_dir"))
    if _state.get("project_dir"):
        out += [{**e, "wurzel": "current"} for e in ema_paramstudy.liste(akt)]
    if akt != ema_paramstudy.GLOBALE_WURZEL:
        out += [{**e, "wurzel": "global"}
                for e in ema_paramstudy.liste(ema_paramstudy.GLOBALE_WURZEL)]
    out.sort(key=lambda e: e.get("kennung", ""), reverse=True)
    return jsonify(out)


@app.route("/param_study/gespeichert/<kennung>")
def param_study_saved_load(kennung: str):
    """Eine abgelegte Studie laden (ohne Neurechnen) — im Format von
    ``run_study``, damit das Frontend dieselbe Zeichenfunktion benutzt."""
    import ema_paramstudy
    if not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    w = _study_wurzel_von(request.args.get("projekt", "current"))
    st = ema_paramstudy.laden(w, kennung) if w else None
    if st is None and w != ema_paramstudy.GLOBALE_WURZEL:
        st = ema_paramstudy.laden(ema_paramstudy.GLOBALE_WURZEL, kennung)
    if st is None:
        return jsonify({"error": "Studie nicht gefunden"}), 404
    return jsonify(st)


@app.route("/param_study/gespeichert/<kennung>/csv")
def param_study_saved_csv(kennung: str):
    import ema_paramstudy
    if not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    for w in (_study_wurzel_von(request.args.get("projekt", "current")),
              ema_paramstudy.GLOBALE_WURZEL):
        p = ema_paramstudy.csv_pfad(w, kennung) if w else None
        if p:
            return send_file(p, mimetype="text/csv", as_attachment=True,
                             download_name="%s.csv" % kennung)
    return jsonify({"error": "keine CSV"}), 404


@app.route("/param_study/gespeichert/<kennung>/video")
def param_study_saved_video(kennung: str):
    import ema_paramstudy
    if not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    for w in (_study_wurzel_von(request.args.get("projekt", "current")),
              ema_paramstudy.GLOBALE_WURZEL):
        p = ema_paramstudy.video_pfad(w, kennung) if w else None
        if p:
            return send_file(p, mimetype="video/mp4")
    return jsonify({"error": "kein Video"}), 404


@app.route("/param_study/gespeichert/<kennung>/delete", methods=["POST", "OPTIONS"])
def param_study_saved_delete(kennung: str):
    if request.method == "OPTIONS":
        return "", 200
    import ema_paramstudy
    if not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    for w in (_study_wurzel_von(request.args.get("projekt", "current")),
              ema_paramstudy.GLOBALE_WURZEL):
        if w and ema_paramstudy.loeschen(w, kennung):
            return jsonify({"status": "deleted"})
    return jsonify({"status": "missing"})


def _study_bericht_start(worker):
    """Gemeinsamer Start fuer Einzel- und Reihenbericht — beide teilen sich
    ``_study_report_state`` (und damit Status und Download), wie Vorschau und
    Voll-Lauf sich ``_oil_state`` teilen."""
    if _study_report_state["status"] == "running":
        return jsonify({"error": "Studienbericht laeuft bereits"}), 409
    _study_report_state.update({"status": "running", "progress": 0, "log": [],
                                "pdf_path": None, "error": None})
    threading.Thread(target=worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


def _study_bericht_lauf(bauen):
    """Der Koerper: ``bauen(cb)`` liefert ``{"pdf": pfad}``."""
    def cb(msg, pct=None):
        _study_report_state["log"].append(msg)
        if pct is not None:
            _study_report_state["progress"] = int(pct)
    try:
        r = bauen(cb)
        _study_report_state["pdf_path"] = r["pdf"]
        _study_report_state["status"] = "done"
        _study_report_state["progress"] = 100
    except Exception as e:
        import traceback
        _study_report_state["error"] = str(e)
        _study_report_state["log"].append("⚠ " + str(e))
        _study_report_state["status"] = "error"
        print(traceback.format_exc())


@app.route("/param_study/gespeichert/<kennung>/bericht", methods=["POST", "OPTIONS"])
def param_study_saved_report(kennung: str):
    """Bericht ueber eine ABGELEGTE Studie — ohne sie neu zu rechnen. Er wird in
    ihren eigenen Ordner geschrieben (`parameterstudie.pdf`) und ueberdauert
    damit den Serverneustart, anders als der Bericht ueber die zuletzt
    gerechnete Studie."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_paramstudy, ema_report
    if not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    d = request.get_json(silent=True) or {}
    model = d.get("model") or LLM_MODEL
    w = _study_wurzel_von(d.get("projekt", "current"))
    st = ema_paramstudy.laden(w, kennung) if w else None
    if st is None and w != ema_paramstudy.GLOBALE_WURZEL:
        w = ema_paramstudy.GLOBALE_WURZEL
        st = ema_paramstudy.laden(w, kennung)
    if st is None:
        return jsonify({"error": "Studie nicht gefunden"}), 404
    ordner = os.path.join(w, kennung)
    return _study_bericht_start(lambda: _study_bericht_lauf(
        lambda cb: ema_report.generate_paramstudy_report(
            st, st.get("payload") or {}, ordner, model=model, progress_cb=cb)))


@app.route("/param_study/reihe/bericht", methods=["POST", "OPTIONS"])
def param_study_reihe_report():
    """Bericht ueber MEHRERE abgelegte Studien derselben Maschine. Eine einzelne
    Studie sagt, WIE ein Parameter wirkt; die Reihe sagt, welcher zuerst
    anzufassen ist. Body: ``{kennungen: [...], projekt, titel, model}``; ohne
    ``kennungen`` werden alle Studien des Projekts genommen."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_paramstudy, ema_report
    d = request.get_json(silent=True) or {}
    w = _study_wurzel_von(d.get("projekt", "current"))
    if not w:
        return jsonify({"error": "kein Projekt"}), 404
    gewuenscht = d.get("kennungen") or [e["kennung"] for e in ema_paramstudy.liste(w)]
    studien = []
    for k in gewuenscht:
        if not _safe_name(k):
            continue
        st = ema_paramstudy.laden(w, k)
        if st:
            studien.append(st)
    if not studien:
        return jsonify({"error": "keine abgelegte Studie gefunden"}), 404
    ziel = os.path.dirname(w.rstrip("/"))
    model = d.get("model") or LLM_MODEL
    titel = str(d.get("titel") or "")
    return _study_bericht_start(lambda: _study_bericht_lauf(
        lambda cb: ema_report.generate_studienreihe_report(
            studien, ziel, model=model, progress_cb=cb, titel=titel)))


@app.route("/param_study/gespeichert/<kennung>/bericht/download")
def param_study_saved_report_download(kennung: str):
    import ema_paramstudy
    if not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    for w in (_study_wurzel_von(request.args.get("projekt", "current")),
              ema_paramstudy.GLOBALE_WURZEL):
        p = ema_paramstudy.bericht_pfad(w, kennung) if w else None
        if p:
            return send_file(p, mimetype="application/pdf", as_attachment=True,
                             download_name="%s.pdf" % kennung)
    return jsonify({"error": "kein Bericht"}), 404


@app.route("/param_study/reihe/bericht/download")
def param_study_reihe_report_download():
    import ema_paramstudy
    w = _study_wurzel_von(request.args.get("projekt", "current"))
    p = ema_paramstudy.reihe_bericht_pfad(w) if w else None
    if not p:
        return jsonify({"error": "kein Reihenbericht"}), 404
    return send_file(p, mimetype="application/pdf", as_attachment=True,
                     download_name="studienreihe.pdf")


# ── 📷 Festgehaltene Ansichten aus den Browser-Betrachtern ───────────────────
@app.route("/project/<pid>/ansicht", methods=["POST", "OPTIONS"])
def project_ansicht_speichern(pid: str):
    """Ein Bild aus dem 3-D-Betrachter ablegen. Body: ``{png, name,
    beschriftung, einstellungen}`` — ``png`` ist die data-URL aus vtk.js'
    ``captureNextImage()``. Was man im Betrachter einstellt (Blick, Schnitt,
    Farbskala, Lastfall) ist oft genau die Ansicht, die in den Bericht gehoert,
    und sie existierte bisher nur auf dem Schirm."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_ansichten
    base = _fx3d_project_base(pid)
    if not base:
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    d = request.get_json(force=True) or {}
    r = ema_ansichten.sichern(base, d.get("png"), name=d.get("name", ""),
                              beschriftung=d.get("beschriftung", ""),
                              einstellungen=d.get("einstellungen"))
    if not r.get("ok"):
        return jsonify({"error": r.get("grund")}), 400
    return jsonify(r)


@app.route("/project/<pid>/ansichten")
def project_ansichten(pid: str):
    import ema_ansichten
    base = _fx3d_project_base(pid)
    return jsonify(ema_ansichten.liste(base) if base else [])


@app.route("/project/<pid>/ansicht/<datei>")
def project_ansicht_datei(pid: str, datei: str):
    import ema_ansichten
    base = _fx3d_project_base(pid)
    p = ema_ansichten.pfad(base, datei) if base else None
    if not p:
        return jsonify({"error": "nicht gefunden"}), 404
    return send_file(p, mimetype="image/png")


@app.route("/project/<pid>/ansicht/<datei>/delete", methods=["POST", "OPTIONS"])
def project_ansicht_loeschen(pid: str, datei: str):
    if request.method == "OPTIONS":
        return "", 200
    import ema_ansichten
    base = _fx3d_project_base(pid)
    ok = ema_ansichten.loeschen(base, datei) if base else False
    return jsonify({"status": "deleted" if ok else "missing"})


# ── 🧲 Elmer-Auswertung (3-D-Lauf) ───────────────────────────────────────────
_em3d_report_state = {"status": "idle", "progress": 0, "log": [],
                      "pdf_path": None, "error": None}


@app.route("/em3d/bericht", methods=["POST", "OPTIONS"])
def em3d_bericht():
    """Auswertung EINES 3-D-Elmer-Laufs als PDF, Schwerpunkt Loeser und Netz.
    Nimmt das Ergebnis aus ``_em3d_state`` (frisch oder geladen) und die im
    Betrachter festgehaltenen Ansichten mit."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_report, ema_ansichten
    if _em3d_report_state["status"] == "running":
        return jsonify({"error": "Elmer-Bericht laeuft bereits"}), 409
    d = request.get_json(silent=True) or {}
    base = _fx3d_project_base(d.get("projekt") or "current") or _state.get("project_dir")
    res = _em3d_state.get("result")
    if not res:
        # **„Erst einen Lauf rechnen" ist die falsche Auskunft, wenn die
        # Maschinenart gar keinen 3-D-Lauf kennt.** Gemeldet am 20.09.2026 aus
        # dem Elmer-Bericht einer Gleichstrommaschine: der Satz schickt den
        # Benutzer auf einen Knopf, der ihn danach abweist -- und die zweite
        # Absage erklaert dann, was die erste haette sagen muessen. Dieselbe
        # Regel wie ueberall hier: ein begruendetes Nein ist ein Ergebnis.
        hinweis = ("Kein 3-D-Ergebnis — erst einen Lauf rechnen oder einen "
                   "gespeicherten laden")
        try:
            import ema_maschinenart as _MA
            _pl = {}
            _mp = os.path.join(base or "", "meta.json")
            if base and os.path.exists(_mp):
                with open(_mp, encoding="utf-8") as _f:
                    _pl = (json.load(_f) or {}).get("payload") or {}
            _code = _MA.art_code(_pl.get("geom") or {})
            _art = _MA.hole(_code)
            if not _MA.traegt(_code, "em3d"):
                hinweis = (f"{_art.label}: diese Maschinenart traegt die "
                           f"3-D-Feldstufe nicht — es gibt hier also nichts "
                           f"nachzurechnen, und ein Lauf wuerde abgewiesen. "
                           f"Getragen wird: {', '.join(_art.stufen)}.")
                if _art.feldweg != "keiner":
                    hinweis += (" Das Feld rechnet "
                                + _MA.FELDWEG_WERKZEUG.get(_art.feldweg,
                                                           _art.feldweg) + ".")
        except Exception:                                    # noqa: BLE001
            pass
        return jsonify({"error": hinweis}), 400
    if not base:
        return jsonify({"error": "kein Projekt gebunden"}), 400
    payload = {}
    mp = os.path.join(base, "meta.json")
    if os.path.exists(mp):
        try:
            with open(mp, encoding="utf-8") as f:
                payload = (json.load(f) or {}).get("payload") or {}
        except (OSError, ValueError):
            payload = {}
    auswahl = d.get("ansichten")
    ans = ema_ansichten.als_bildpaare(base, auswahl if auswahl else None)
    model = d.get("model") or LLM_MODEL
    _em3d_report_state.update({"status": "running", "progress": 0, "log": [],
                               "pdf_path": None, "error": None})

    def _worker():
        def cb(msg, pct=None):
            _em3d_report_state["log"].append(msg)
            if pct is not None:
                _em3d_report_state["progress"] = int(pct)
        try:
            r = ema_report.generate_em3d_report(res, payload, base, projekt_dir=base,
                                                ansichten=ans, model=model, progress_cb=cb)
            _em3d_report_state["pdf_path"] = r["pdf"]
            _em3d_report_state["status"] = "done"
            _em3d_report_state["progress"] = 100
        except Exception as e:
            import traceback
            _em3d_report_state["error"] = str(e)
            _em3d_report_state["log"].append("⚠ " + str(e))
            _em3d_report_state["status"] = "error"
            print(traceback.format_exc())

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/em3d/bericht/status")
def em3d_bericht_status():
    return jsonify({k: _em3d_report_state[k]
                    for k in ("status", "progress", "log", "error")}
                   | {"has_pdf": bool(_em3d_report_state.get("pdf_path")
                                      and os.path.exists(_em3d_report_state["pdf_path"]))})


@app.route("/em3d/bericht/download")
def em3d_bericht_download():
    p = _em3d_report_state.get("pdf_path")
    if not p or not os.path.exists(p):
        return jsonify({"error": "kein Bericht"}), 404
    return send_file(p, mimetype="application/pdf", as_attachment=True,
                     download_name="bericht_elmer.pdf")


# ── 📝 Berichtsreiter: selbst geschrieben, mit Bildern und Videos ────────────
_bericht_state = {"status": "idle", "progress": 0, "log": [], "error": None,
                  "kennung": None}


@app.route("/project/<pid>/berichte")
def project_berichte(pid: str):
    import ema_bericht
    base = _fx3d_project_base(pid)
    return jsonify(ema_bericht.liste(base) if base else [])


@app.route("/project/<pid>/berichte/bestand")
def project_berichte_bestand(pid: str):
    """Was sich einfuegen laesst: alle Bilder und Videos DIESES Projekts."""
    import ema_bericht
    base = _fx3d_project_base(pid)
    return jsonify(ema_bericht.bestand(base) if base
                   else {"bilder": [], "videos": []})


@app.route("/project/<pid>/berichte/neu", methods=["POST", "OPTIONS"])
def project_bericht_neu(pid: str):
    if request.method == "OPTIONS":
        return "", 200
    import ema_bericht
    base = _fx3d_project_base(pid)
    if not base:
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    d = request.get_json(silent=True) or {}
    k = ema_bericht.anlegen(base, d.get("titel", ""))
    return jsonify({"kennung": k})


@app.route("/project/<pid>/berichte/<kennung>", methods=["GET", "POST", "OPTIONS"])
def project_bericht(pid: str, kennung: str):
    if request.method == "OPTIONS":
        return "", 200
    import ema_bericht
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    if request.method == "GET":
        doc = ema_bericht.laden(base, kennung)
        return jsonify(doc) if doc else (jsonify({"error": "nicht gefunden"}), 404)
    return jsonify(ema_bericht.speichern(base, kennung,
                                         request.get_json(force=True) or {}))


@app.route("/project/<pid>/berichte/<kennung>/delete", methods=["POST", "OPTIONS"])
def project_bericht_loeschen(pid: str, kennung: str):
    if request.method == "OPTIONS":
        return "", 200
    import ema_bericht
    base = _fx3d_project_base(pid)
    ok = ema_bericht.loeschen(base, kennung) if base and _safe_name(kennung) else False
    return jsonify({"status": "deleted" if ok else "missing"})


@app.route("/project/<pid>/berichte/<kennung>/vorschau", methods=["POST", "OPTIONS"])
def project_bericht_vorschau(pid: str, kennung: str):
    """HTML-Vorschau des Berichts, wie er JETZT im Editor steht — ohne zu
    speichern und ohne zu rendern. Gebaut wird sie mit `als_html`, derselben
    Funktion, die auch die ausgelieferte HTML-Fassung schreibt; eine zweite
    Vorschau-Darstellung waere genau die Stelle, an der Vorschau und Ergebnis
    auseinanderlaufen."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_bericht
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    d = request.get_json(force=True) or {}
    bloecke, meldungen = ema_bericht._pruefe(base, d)
    doc = {"kennung": kennung, "titel": d.get("titel") or "Bericht",
           "untertitel": d.get("untertitel") or "", "bloecke": bloecke}
    try:
        html = ema_bericht.als_html(base, doc)
    except Exception as e:                                   # noqa: BLE001
        return jsonify({"error": str(e)}), 500
    # Die Vorschau haengt im iframe unter /project/<pid>/ — `base href` muss
    # deshalb dorthin zeigen, nicht zwei Ebenen hoch wie bei der Datei.
    html = html.replace('<base href="../../">',
                        '<base href="/project/%s/datei/">' % pid, 1)
    return Response(html, mimetype="text/html")


@app.route("/project/<pid>/berichte/<kennung>/fassungen")
def project_bericht_fassungen(pid: str, kennung: str):
    import ema_bericht
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(kennung):
        return jsonify([])
    return jsonify(ema_bericht.fassungen(base, kennung))


@app.route("/project/<pid>/berichte/<kennung>/zurueck", methods=["POST", "OPTIONS"])
def project_bericht_zurueck(pid: str, kennung: str):
    """Zu einer frueheren Fassung zurueck. Der verlassene Stand wird vorher
    gesichert — sonst waere der Rueckweg der einzige Schritt, den man nicht
    rueckgaengig machen kann."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_bericht
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    marke = (request.get_json(silent=True) or {}).get("marke", "")
    if not _safe_name(marke):
        return jsonify({"error": "ungueltige Marke"}), 403
    r = ema_bericht.zurueck(base, kennung, marke)
    return jsonify(r) if r.get("ok") else (jsonify({"error": r.get("grund")}), 404)


@app.route("/project/<pid>/berichte/<kennung>/abzweigen", methods=["POST", "OPTIONS"])
def project_bericht_abzweigen(pid: str, kennung: str):
    """Eine VARIANTE: ein neuer Bericht, der von diesem (oder einer seiner
    Fassungen) ausgeht und seine Herkunft mitfuehrt."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_bericht
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    d = request.get_json(silent=True) or {}
    marke = d.get("marke") or None
    if marke and not _safe_name(marke):
        return jsonify({"error": "ungueltige Marke"}), 403
    r = ema_bericht.abzweigen(base, kennung, marke, d.get("titel", ""))
    return jsonify(r) if r.get("ok") else (jsonify({"error": r.get("grund")}), 404)


@app.route("/project/<pid>/berichte/baum")
def project_berichte_baum(pid: str):
    """Die Berichte als Baum — Varianten haengen unter ihrer Vorlage."""
    import ema_bericht
    base = _fx3d_project_base(pid)
    return jsonify(ema_bericht.baum(base) if base else [])


@app.route("/project/<pid>/berichte/alle")
def project_berichte_alle(pid: str):
    """JEDES Berichts-PDF/HTML dieses Projekts, egal welche Stufe es erzeugt
    hat. Sie liegen alle im Projektordner — nur an fuenf Stellen, weil jede
    Stufe ihren Bericht neben ihre Zahlen legt. Das ist die eine Liste."""
    import ema_bericht
    base = _fx3d_project_base(pid)
    return jsonify(ema_bericht.alle_berichte(base) if base else [])


@app.route("/project/<pid>/berichte/bausteine")
def project_berichte_bausteine(pid: str):
    import ema_bericht
    return jsonify([{"quelle": k, "label": v} for k, v in ema_bericht.BAUSTEINE.items()])


@app.route("/project/<pid>/berichte/<kennung>/rendern", methods=["POST", "OPTIONS"])
def project_bericht_rendern(pid: str, kennung: str):
    """PDF UND HTML erzeugen. Zwei Fassungen, weil ein PDF kein Video
    abspielen kann: dort steht ein Standbild samt Dateiname, in der
    HTML-Fassung laeuft es."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_bericht
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(kennung):
        return jsonify({"error": "ungueltig"}), 403
    if _bericht_state["status"] == "running":
        return jsonify({"error": "es wird schon ein Bericht gerendert"}), 409
    _bericht_state.update({"status": "running", "progress": 0, "log": [],
                           "error": None, "kennung": kennung})

    def _worker():
        def cb(msg, pct=None):
            _bericht_state["log"].append(msg)
            if pct is not None:
                _bericht_state["progress"] = int(pct)
        try:
            ema_bericht.rendern(base, kennung, progress_cb=cb)
            _bericht_state["status"] = "done"
            _bericht_state["progress"] = 100
        except Exception as e:
            import traceback
            _bericht_state["error"] = str(e)
            _bericht_state["log"].append("⚠ " + str(e))
            _bericht_state["status"] = "error"
            print(traceback.format_exc())

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/berichte/status")
def bericht_status():
    return jsonify(dict(_bericht_state))


@app.route("/project/<pid>/berichte/<kennung>/<was>")
def project_bericht_datei(pid: str, kennung: str, was: str):
    """``pdf`` | ``html`` | ``md`` der gerenderten Fassung."""
    import ema_bericht
    base = _fx3d_project_base(pid)
    if not base or not _safe_name(kennung) or was not in ("pdf", "html", "md"):
        return jsonify({"error": "ungueltig"}), 403
    p = os.path.join(ema_bericht.wurzel(base), kennung, "bericht." + was)
    if not os.path.exists(p):
        return jsonify({"error": "noch nicht gerendert"}), 404
    typ = {"pdf": "application/pdf", "html": "text/html",
           "md": "text/markdown"}[was]
    # HTML wird ANGEZEIGT statt heruntergeladen — es ist die Fassung, in der das
    # Video laeuft, und `base href` zeigt von hier aus richtig ins Projekt.
    return send_file(p, mimetype=typ, as_attachment=(was != "html"),
                     download_name="bericht." + was)


@app.route("/project/<pid>/datei/<path:rel>")
def project_datei(pid: str, rel: str):
    """EINE Datei aus dem Projekt ausliefern (Bild oder Video eines Berichts).
    Der Pfad wird aufgeloest geprueft — `..` laesst sich in der Zeichenkette
    verstecken, im aufgeloesten Pfad nicht."""
    base = _fx3d_project_base(pid)
    if not base:
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    p = os.path.realpath(os.path.join(base, rel))
    if not p.startswith(os.path.realpath(base) + os.sep) or not os.path.isfile(p):
        return jsonify({"error": "ungueltig"}), 403
    typ = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
           ".mp4": "video/mp4", ".pdf": "application/pdf"}.get(
               os.path.splitext(p)[1].lower())
    if not typ:
        return jsonify({"error": "Dateityp nicht ausgeliefert"}), 403
    return send_file(p, mimetype=typ, conditional=True)


@app.route("/param_study/status")
def param_study_status():
    return jsonify({
        "status":   _study_state["status"],
        "progress": _study_state["progress"],
        "log":      _study_state["log"][-40:],
        "result":   _study_state["result"],
        "error":    _study_state["error"],
    })


@app.route("/param_study/csv")
def param_study_csv():
    """Die zuletzt gelaufene Studie als CSV. Gebaut wird sie in
    ``ema_paramstudy.csv_text`` — dieselbe Quelle wie die abgelegte
    ``studie.csv``; hier stand bis zum 12.09.2026 eine zweite Fassung."""
    import ema_paramstudy
    res = _study_state.get("result")
    if not res:
        return jsonify({"error": "keine Parameterstudie"}), 404
    return Response(ema_paramstudy.csv_text(res), mimetype="text/csv",
                    headers={"Content-Disposition":
                             "attachment; filename=%s.csv"
                             % (res.get("kennung") or "parameterstudie")})


@app.route("/param_study/video")
def param_study_video():
    """Serve the field-line animation of the most recent parameter study (if rendered)."""
    path = os.path.join(_study_ordner.get("pfad") or STUDY_FIELD_DIR, "anim.mp4")
    if not os.path.exists(path):
        return jsonify({"error": "kein Video"}), 404
    return send_file(path, mimetype="video/mp4")


# Parameter-study LLM report (study data is the basis of the prompt)
_study_report_state = {"status": "idle", "progress": 0, "log": [],
                       "pdf_path": None, "error": None}


@app.route("/param_study/report", methods=["POST", "OPTIONS"])
def param_study_report():
    if request.method == "OPTIONS":
        return "", 200
    if _study_report_state["status"] == "running":
        return jsonify({"error": "Studienbericht läuft bereits"}), 409
    if not (_study_state.get("result")):
        return jsonify({"error": "Keine Parameterstudie vorhanden — erst eine Studie rechnen"}), 400
    model = (request.get_json(silent=True) or {}).get("model") or LLM_MODEL
    study   = _study_state["result"]
    payload = _study_state.get("payload") or {}
    _study_report_state.update({"status": "running", "progress": 0, "log": [],
                                "pdf_path": None, "error": None})

    def _worker():
        import ema_report
        def cb(msg, pct=None):
            _study_report_state["log"].append(msg)
            if pct is not None:
                _study_report_state["progress"] = int(pct)
        try:
            r = ema_report.generate_paramstudy_report(
                study, payload, _study_ordner.get("pfad") or STUDY_FIELD_DIR,
                model=model, progress_cb=cb)
            _study_report_state["pdf_path"] = r["pdf"]
            _study_report_state["status"]   = "done"
            _study_report_state["progress"] = 100
        except Exception as e:
            import traceback
            _study_report_state["error"] = str(e)
            _study_report_state["log"].append("⚠ " + str(e))
            _study_report_state["status"] = "error"
            print(traceback.format_exc())

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/param_study/report/status")
def param_study_report_status():
    return jsonify({
        "status":   _study_report_state["status"],
        "progress": _study_report_state["progress"],
        "log":      _study_report_state["log"][-40:],
        "error":    _study_report_state["error"],
        "has_pdf":  bool(_study_report_state.get("pdf_path") and
                         os.path.exists(_study_report_state["pdf_path"])),
    })


@app.route("/param_study/report/download")
def param_study_report_download():
    path = _study_report_state.get("pdf_path")
    if not path or not os.path.exists(path):
        return jsonify({"error": "kein Bericht"}), 404
    return send_file(path, as_attachment=True, download_name="parameterstudie.pdf")


def _run(data):
    from ema_pipeline import run_pipeline, create_project_dir
    try:
        # In ein BESTEHENDES Projekt rechnen, wenn der Client ein aktives Projekt
        # mitschickt (Projekt-Tab: zuerst anlegen, dann hineinrechnen). Akzeptiert,
        # sobald der Ordner existiert — auch leere Projekte (status "neu") ohne
        # motor.FCStd werden wiederverwendet, statt jedes Mal ein neues anzulegen.
        # STEP-Import nutzt denselben Weg: die erkannte motor.FCStd (benanntes "Rotor")
        # bleibt erhalten, sonst würde run_pipeline die Geometrie parametrisch neu bauen.
        reuse_id  = data.get("project_id")
        reuse_dir = (os.path.join(PROJECTS_ROOT, reuse_id)
                     if reuse_id and _safe_name(reuse_id) else None)
        if reuse_dir and os.path.isdir(reuse_dir):
            proj_dir, proj_id = reuse_dir, reuse_id
        else:
            proj_dir, proj_id = create_project_dir(PROJECTS_ROOT, data.get("project_name", ""))
        _state["project_dir"] = proj_dir
        _state["project_id"]  = proj_id
        _state["vorschlaege"] = []
        _state["befunde"] = []
        _state["diagnose"] = {}
        _state["befund"] = ""
        _state["tor"] = ""
        run_pipeline(data, _state, _frames, WORKSPACE, proj_dir)
    except Exception as e:
        import traceback
        # Ein Tor, das gerechnete Auswege kennt, gibt sie mit (AuslegungReisst).
        # Die Oberflaeche macht daraus Knoepfe, statt "Analyse fehlgeschlagen"
        # anzuzeigen und den Benutzer selbst rechnen zu lassen.
        # **Jeder Fehlschlag bekommt einen BEFUND, nicht nur das Fliehkrafttor.**
        # `AuslegungReisst` traegt seine Wege selbst; alles andere ging bisher
        # als nackter Traceback ins Protokoll und in der Oberflaeche stand
        # „Analyse fehlgeschlagen". `ema_diagnose` macht aus jedem Fehlschlag
        # dieselbe Form -- Titel, Befund, gerechnete Wege, Hinweise -- und die
        # Oberflaeche kann sie schon zeichnen.
        try:
            import ema_diagnose
            _d = ema_diagnose.diagnose(e, data, _state.get("log"))
        except Exception:                                    # noqa: BLE001
            _d = {}
        wege = list(getattr(e, "wege", []) or []) or list(_d.get("wege") or [])
        _state["vorschlaege"] = wege
        _state["befund"] = (getattr(e, "befund", "") or _d.get("befund")
                            or str(e))
        _state["tor"] = getattr(e, "tor", "") or _d.get("tor") or ""
        _state["diagnose"] = _d
        _state["befunde"] = (list(getattr(e, "befunde", []) or [])
                             or list(_d.get("befunde") or []))
        # Der Traceback entfaellt, sobald der Fehlschlag ERKLAERT ist -- nicht
        # erst, wenn es auch einen Knopf dazu gibt. Ein begruendetes Nein ohne
        # Einzelweg ("keine dieser Vorgaben heilt es allein, erst alle
        # zusammen") ist ein Ergebnis und kein Absturz; mit Traceback darunter
        # liest es sich wie einer. Bleibt die Diagnose stumm, bleibt er stehen.
        # NICHT an den Hinweisen festmachen: der ``else``-Zweig von
        # ``ema_diagnose`` haengt immer „Zuletzt lief: …" an, damit waere
        # der Traceback bei JEDEM Fehlschlag weg -- auch bei einem echten
        # Absturz, wo er die einzige Spur ist. ``tor`` setzt nur, wer ein
        # benanntes Tor erkannt hat.
        _erklaert = bool(wege or _d.get("tor"))
        _state["log"].append(
            f"FATAL: {e}" if _erklaert else
            f"FATAL: {e}\n{traceback.format_exc()[:600]}")
        _state["status"] = "error"


@app.route("/status")
def status():
    return jsonify({
        "status":     _state["status"],
        "progress":   _state["progress"],
        "log":        _state["log"][-30:],
        "project_id": _state.get("project_id"),
        # Gerechnete Auswege eines gerissenen Tors (leer im Normalfall).
        "vorschlaege": _state.get("vorschlaege") or [],
        "befund":      _state.get("befund") or "",
        # ALLE offenen Befunde, nicht nur der des haltenden Tors.
        "befunde":     _state.get("befunde") or [],
        "tor":         _state.get("tor") or "",
        # Titel, Hinweise und die fertige Chatfrage -- s. `ema_diagnose`.
        "diagnose":    _state.get("diagnose") or {},
    })


@app.route("/results")
def results():
    if _state["results"] is None:
        return jsonify({"error": "no results"}), 404
    return jsonify(_state["results"])


@app.route("/chat", methods=["POST", "OPTIONS"])
def chat():
    """LLM-Gespraech ueber EIN Projekt oder ueber einen Variantenvergleich.

    Body: ``{message, history?, scope:"project"|"compare", ids?, project_id?,
    kennung?, werkzeuge?}``.

    **Projektgebunden statt am global aktiven `_state`.** Der Chat haengte an
    dem Projekt, das der Server zuletzt aktiviert hatte — wer in einem zweiten
    Reiter umschaltete, verschob den Gegenstand des Gespraechs unter der Hand,
    und die Antworten bezogen sich stillschweigend auf eine andere Maschine.
    ``project_id`` ist jetzt massgeblich; ``_state`` ist nur noch der Rueckfall.

    **Der Verlauf liegt im Projekt** (``<projekt>/gespraeche/<kennung>.jsonl``,
    anhaengend) und ueberlebt das Neuladen. Schickt der Browser keinen, wird der
    abgelegte genommen — vorher war das Gespraech mit dem Fenster weg.
    """
    if request.method == "OPTIONS":
        return "", 200
    import ema_chat
    data = request.get_json(force=True)
    msg = (data.get("message") or "").strip()
    if not msg:
        return jsonify({"error": "leere Nachricht"}), 400
    history = data.get("history") or []
    scope = data.get("scope", "project")
    chat_model = (data.get("model") or "").strip() or LLM_MODEL
    try:
        if scope == "compare":
            import ema_compare
            ids = [i for i in (data.get("ids") or []) if _safe_name(i)]
            variants = ema_compare.load_projects(PROJECTS_ROOT, ids)
            if len(variants) < 2:
                return jsonify({"error": "Mindestens 2 Projekte für den Vergleichs-Chat wählen"}), 400
            return jsonify({"reply": ema_chat.chat_compare(msg, history, variants, model=chat_model)})

        # ── Projektbezug: ausdrueckliche Kennung vor dem aktiven Zustand ──
        pid = str(data.get("project_id") or "").strip()
        if pid and _safe_name(pid) and os.path.isdir(os.path.join(PROJECTS_ROOT, pid)):
            pd = os.path.join(PROJECTS_ROOT, pid)
            results = _load_results_of(pd)
        else:
            pd = _state.get("project_dir")
            results = _state.get("results")
        if not results:
            return jsonify({"error": "Kein Projekt geladen — erst eine Analyse "
                                     "ausführen oder ein Projekt wählen"}), 400

        kennung = str(data.get("kennung") or "chat")
        # Kein Verlauf vom Browser? Dann den abgelegten nehmen. Genau dafuer
        # liegt er im Projekt.
        if pd and not history:
            history = [{"role": h.get("role"), "content": h.get("content")}
                       for h in ema_chat.verlauf_lesen(pd, kennung, n=16)]

        meta = {}
        if pd and os.path.exists(os.path.join(pd, "meta.json")):
            try:
                with open(os.path.join(pd, "meta.json")) as f:
                    meta = json.load(f)
            except Exception:
                meta = {}
        # Projektakte als gemeinsame Quelle: Notizen erden den Assistenten; bei
        # Altprojekten ohne meta.json liefert die synthetisierte Akte das Payload.
        if pd:
            try:
                import ema_projekt
                man = ema_projekt.load_or_synthesize(pd, write_back=False)
                if not meta:
                    meta = {"label": man.get("label", ""),
                            "payload": (man.get("inputs") or {}).get("payload", {})}
                if man.get("notes"):
                    meta["notes"] = man["notes"]
            except Exception:
                pass

        erg = ema_chat.chat_results(msg, history, results, meta=meta,
                                    project_dir=pd, kennung=kennung,
                                    model=chat_model,
                                    werkzeuge=data.get("werkzeuge", True) is not False)
        if pd:
            ema_chat.verlauf_anhaengen(pd, kennung, "user", msg)
            ema_chat.verlauf_anhaengen(pd, kennung, "assistant", erg["reply"],
                                       werkzeuge=erg["werkzeuge"],
                                       ungedeckt=erg["ungedeckt"])
        return jsonify(erg)
    except urllib.error.URLError:
        return jsonify({"error": "Ollama nicht erreichbar (localhost:11434). Läuft der Dienst?"}), 503
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _load_results_of(project_dir: str) -> dict | None:
    """``results.json`` eines Projekts lesen, ohne es zu AKTIVIEREN.

    Der Chat soll ein Projekt lesen koennen, ohne den Serverzustand zu
    verschieben — sonst zoege eine Frage im Chat den Bericht und den 3-D-Reiter
    mit sich.
    """
    p = os.path.join(project_dir, "results.json")
    if not os.path.isfile(p):
        return None
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:                                        # noqa: BLE001
        return None


@app.route("/project/<pid>/aehnlich")
def project_aehnlich(pid: str):
    """Welche anderen Projekte dieser Auslegung gleichen — **mit Begruendung**.

    Verknuepfen liess sich schon immer (``/links``), aber die Kennung musste man
    wissen; bei 75 abgelegten Projekten verknuepft man dann, woran man sich
    erinnert, und das ist selten das Aehnlichste.
    """
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_projekt
    n = max(1, min(25, int(request.args.get("n", 5))))
    return jsonify({"projekt": pid,
                    "treffer": ema_projekt.aehnlich(proj, n=n,
                                                    wurzel=PROJECTS_ROOT)})


@app.route("/project/<pid>/gespraeche")
def project_gespraeche(pid: str):
    """Welche Gespraeche dieses Projekt hat — und eines davon lesen (``?kennung=``)."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_chat
    k = request.args.get("kennung", "")
    if k:
        return jsonify({"projekt": pid, "kennung": k,
                        "zuege": ema_chat.verlauf_lesen(proj, k, n=200)})
    return jsonify({"projekt": pid, "gespraeche": ema_chat.gespraeche(proj)})


@app.route("/recherche", methods=["POST"])
def recherche():
    """Im Web nachschlagen — ``{was:"suche"|"hole", frage|adresse, projekt?}``.

    `ema_recherche` gab es laengst, aber **ohne Route**: erreichbar war es nur
    ueber einen Agentenkopf. Der Chat konnte damit nichts nachschlagen, und die
    Oberflaeche auch nicht.

    Was hier herauskommt, ist **Fremdtext und keine Zahl** (AGENTS.md) — es
    ersetzt niemals einen gerechneten Wert. `merke` legt die Quelle
    anhaengend unter `<projekt>/recherche/quellen.jsonl` ab.
    """
    import ema_recherche
    body = request.get_json(silent=True) or {}
    was = str(body.get("was", "suche"))
    try:
        if was == "suche":
            frage = str(body.get("frage", "")).strip()
            if not frage:
                return jsonify({"error": "keine Frage"}), 400
            return jsonify({"treffer": ema_recherche.suche(
                frage, treffer=int(body.get("treffer", 5)))})
        if was == "hole":
            adresse = str(body.get("adresse", "")).strip()
            if not adresse.startswith(("http://", "https://")):
                return jsonify({"error": "Adresse muss mit http(s):// beginnen"}), 400
            return jsonify(ema_recherche.hole(adresse))
        if was == "merke":
            pid = str(body.get("projekt", ""))
            if not _safe_name(pid) or not os.path.isdir(
                    os.path.join(PROJECTS_ROOT, pid)):
                return jsonify({"error": "Projekt nicht gefunden"}), 404
            return jsonify(ema_recherche.speichere(
                os.path.join(PROJECTS_ROOT, pid),
                str(body.get("adresse", "")), str(body.get("notiz", ""))))
    except ImportError as e:
        return jsonify({"error": f"Recherche nicht verfuegbar: {e} "
                                 f"(ddgs/trafilatura fehlen)"}), 503
    except Exception as e:                                   # noqa: BLE001
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 502
    return jsonify({"error": f"unbekannt: {was} (suche | hole | merke)"}), 400


@app.route("/field/<int:n>")
def field_frame(n: int):
    return field_frame_mode("rotate", n)   # legacy alias → rotate bucket


@app.route("/field/<mode>/<int:n>")
def field_frame_mode(mode: str, n: int):
    import base64
    bucket = _frames.get(mode, [])
    if n >= len(bucket):
        return "", 404
    img = base64.b64decode(bucket[n])
    return Response(img, mimetype="image/png",
                    headers={"Cache-Control": "no-store"})


# ── Image / file lookup helpers ──────────────────────────────────────────────

def _safe_name(name: str) -> bool:
    """Block path-traversal."""
    import re
    return not re.search(r'[^\w\-.]', name) and ".." not in name


def _resolve_image(rel: str) -> str | None:
    """Find image either in current project dir or workspace fallback."""
    pd = _state.get("project_dir")
    for base in [pd, WORKSPACE] if pd else [WORKSPACE]:
        p = os.path.join(base, rel)
        if os.path.exists(p):
            return p
    return None


@app.route("/cad_image/<path:name>")
def cad_image(name: str):
    if not _safe_name(name):
        return "", 403
    path = _resolve_image(os.path.join("cad_images", name))
    if not path:
        return "", 404
    resp = send_file(path, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/chart/<path:name>")
def chart_image(name: str):
    if not _safe_name(name):
        return "", 403
    path = _resolve_image(os.path.join("charts", name))
    if not path:
        return "", 404
    resp = send_file(path, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/file/<path:name>")
def project_file(name: str):
    """Generic project-file download (motor.FCStd, motor.step, results.json)."""
    if not _safe_name(name):
        return "", 403
    pd = _state.get("project_dir") or WORKSPACE
    path = os.path.join(pd, name)
    if not os.path.exists(path):
        return "", 404
    return send_file(path, as_attachment=True)


# ── FreeCAD launching ────────────────────────────────────────────────────────
# FreeCAD 1.1.1 is built in ~/freecad_1.1_quellcode. The /opt/freecad-1.1
# binaries are actually 1.2 with a known visualisation bug, so we route
# everything through `pixi run` to pick up the working 1.1.1 build and its
# conda env. `pixi run --manifest-path <path> -- <cmd…>` runs inside the env.

FREECAD_ROOT = os.path.expanduser("~/freecad_1.1_quellcode")


def _pixi_freecad_cmd(*args: str) -> list[str]:
    return ["pixi", "run", "--manifest-path",
            os.path.join(FREECAD_ROOT, "pixi.toml"), "--",
            "build/release/bin/FreeCAD", *args]


def _pixi_freecadcmd_cmd(*args: str) -> list[str]:
    return ["pixi", "run", "--manifest-path",
            os.path.join(FREECAD_ROOT, "pixi.toml"), "--",
            "build/release/bin/FreeCADCmd", *args]


def _freecad_available() -> bool:
    return os.path.exists(os.path.join(FREECAD_ROOT, "build/release/bin/FreeCAD"))


def _current_fcstd() -> str | None:
    pd = _state.get("project_dir")
    candidates = []
    if pd:
        candidates += [os.path.join(pd, "motor.FCStd"),
                       os.path.join(pd, "rotor.FCStd")]
    candidates += [os.path.join(WORKSPACE, "motor.FCStd"),
                   os.path.join(WORKSPACE, "rotor.FCStd")]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


@app.route("/open_freecad")
def open_freecad():
    import subprocess
    fcstd = _current_fcstd()
    if not fcstd:
        return jsonify({"error": "Keine FCStd-Datei gefunden — erst Analyse starten"}), 404
    if not _freecad_available():
        return jsonify({"error": f"FreeCAD 1.1.1 nicht gefunden in {FREECAD_ROOT}"}), 500

    # Deferred visibility via QTimer — when FreeCAD opens a doc that was saved
    # headlessly, ViewProviders attach AFTER openDocument returns, so setting
    # Visibility immediately is racy. Queue it onto the Qt event loop.
    macro_dir = os.path.dirname(fcstd)
    macro_path = os.path.join(macro_dir, "_open_motor.FCMacro")
    macro_code = f'''# Auto-generated launcher
import FreeCAD as App
import FreeCADGui as Gui

_PATH = r"{fcstd}"
doc = App.openDocument(_PATH)
Gui.ActiveDocument = Gui.getDocument(doc.Name)

def _show_all():
    try:
        gdoc = Gui.getDocument(doc.Name)
        for obj in doc.Objects:
            vp = gdoc.getObject(obj.Name) if gdoc else None
            if vp is not None:
                try: vp.Visibility = True
                except Exception: pass
            try:
                if obj.ViewObject is not None:
                    obj.ViewObject.Visibility = True
            except Exception:
                pass
        v = Gui.activeDocument().activeView()
        v.viewIsometric()
        Gui.SendMsgToActiveView("ViewFit")
    except Exception as e:
        App.Console.PrintWarning(f"show_all failed: {{e}}\\n")

# First attempt immediately
_show_all()

# Re-attempt after event loop drained (covers async ViewProvider init)
try:
    from PySide6.QtCore import QTimer
except ImportError:
    try:
        from PySide2.QtCore import QTimer
    except ImportError:
        QTimer = None

if QTimer is not None:
    QTimer.singleShot(400,  _show_all)
    QTimer.singleShot(1200, _show_all)
'''
    with open(macro_path, "w") as f:
        f.write(macro_code)

    try:
        subprocess.Popen(_pixi_freecad_cmd(macro_path),
                         cwd=FREECAD_ROOT,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        return jsonify({"error": f"FreeCAD starten fehlgeschlagen: {e}"}), 500
    return jsonify({"status": "launched", "file": fcstd, "version": "1.1.1"})


@app.route("/export_step")
def export_step():
    """Export the current motor.FCStd as STEP (.step) and return file path."""
    import subprocess
    fcstd = _current_fcstd()
    if not fcstd:
        return jsonify({"error": "Keine FCStd-Datei gefunden — erst Analyse starten"}), 404
    if not _freecad_available():
        return jsonify({"error": "FreeCAD 1.1.1 nicht gefunden"}), 500

    step_path = os.path.splitext(fcstd)[0] + ".step"
    macro = f'''
import FreeCAD as App
import Part
doc = App.openDocument(r"{fcstd}")
shapes = [o.Shape for o in doc.Objects if hasattr(o, "Shape") and o.Shape and not o.Shape.isNull()]
if not shapes:
    raise RuntimeError("Keine Geometrie im Dokument")
compound = Part.makeCompound(shapes)
compound.exportStep(r"{step_path}")
print("STEP_OK")
'''
    macro_path = os.path.join(os.path.dirname(fcstd), "_export_step.py")
    with open(macro_path, "w") as f:
        f.write(macro)
    try:
        res = subprocess.run(_pixi_freecadcmd_cmd(macro_path),
                             cwd=FREECAD_ROOT,
                             capture_output=True, text=True, timeout=180)
    except Exception as e:
        return jsonify({"error": f"STEP-Export fehlgeschlagen: {e}"}), 500

    if "STEP_OK" not in res.stdout or not os.path.exists(step_path):
        return jsonify({"error": "STEP-Export fehlgeschlagen",
                        "stderr": (res.stderr or "")[-400:],
                        "stdout": (res.stdout or "")[-400:]}), 500
    return jsonify({"status": "ok", "step_path": step_path,
                    "filename": os.path.basename(step_path),
                    "size_kb": round(os.path.getsize(step_path) / 1024, 1)})


@app.route("/download_step")
def download_step():
    """Download the STEP file (auto-exports if missing)."""
    fcstd = _current_fcstd()
    if not fcstd:
        return jsonify({"error": "Keine FCStd-Datei gefunden"}), 404
    step_path = os.path.splitext(fcstd)[0] + ".step"
    if not os.path.exists(step_path):
        # Auto-export
        r = export_step()
        if isinstance(r, tuple) and r[1] != 200:
            return r
    return send_file(step_path, as_attachment=True,
                     download_name=os.path.basename(step_path))


# ── Project management ──────────────────────────────────────────────────────

_SUMMARY_CACHE: dict = {}   # pid -> (mtime, summary_dict)


def _project_summary(path: str, pid: str) -> dict:
    """results.json['summary'] for a project, cached by mtime. results.json is
    ~1 MB (inline base64), so it is parsed at most once per change — only used
    for the detailed project gallery, not the lightweight dropdown/compare list."""
    rp = os.path.join(path, "results.json")
    try:
        mt = os.path.getmtime(rp)
    except OSError:
        return {}
    cached = _SUMMARY_CACHE.get(pid)
    if cached and cached[0] == mt:
        return cached[1]
    try:
        with open(rp) as f:
            summary = (json.load(f) or {}).get("summary", {}) or {}
    except Exception:
        summary = {}
    _SUMMARY_CACHE[pid] = (mt, summary)
    return summary


@app.route("/projects")
def list_projects():
    """List all saved projects. ?detail=1 adds topology + headline metrics for the
    project gallery (mtime-cached); the bare call stays light (meta.json only)."""
    from ema_topology import TOPOLOGY_LABELS
    detail = request.args.get("detail") == "1"
    if not os.path.isdir(PROJECTS_ROOT):
        return jsonify({"projects": []})
    projs = []
    for name in sorted(os.listdir(PROJECTS_ROOT), reverse=True):
        path = os.path.join(PROJECTS_ROOT, name)
        if not os.path.isdir(path) or name.startswith("_"):
            continue
        meta_path = os.path.join(path, "meta.json")
        meta = {}
        if os.path.exists(meta_path):
            try:
                with open(meta_path) as f: meta = json.load(f)
            except Exception:
                pass
        has_results = os.path.exists(os.path.join(path, "results.json"))
        has_fcstd   = os.path.exists(os.path.join(path, "motor.FCStd"))
        has_step    = os.path.exists(os.path.join(path, "motor.step"))
        report_file = _latest_report(path)
        geom = meta.get("geom", {}) or {}
        card = {
            "id":          name,
            "label":       meta.get("label", name),
            "created":     meta.get("created", ""),
            "rpm_range":   meta.get("rpm_range", ""),
            "has_results": has_results,
            "has_fcstd":   has_fcstd,
            "has_step":    has_step,
            "has_thumb":   os.path.exists(os.path.join(path, "cad_images", "motor_cross_section.png")),
            "has_em_field": os.path.exists(os.path.join(path, "charts", "em_field.png")),
            "has_report":  bool(report_file),
            "report_file": report_file or "",
        }
        if detail:
            card["topology"] = TOPOLOGY_LABELS.get(geom.get("magShape", "v"), geom.get("magShape"))
            card["p"]         = geom.get("p")
            card["stator_od"] = geom.get("statorOD")
            card["axial"]     = meta.get("axial_len") or geom.get("axialLen")
            card["cooling"]   = meta.get("cooling")
            # Projektakte-Kennzeichen (Status/Abstammung/Verknüpfungen/Stufen) — nur
            # aus dem leichten Manifest gelesen, falls vorhanden (kein Synthese-Aufwand).
            try:
                import ema_projekt
                man = ema_projekt.load(path)
                if man:
                    card["status"]          = man.get("status")
                    card["tags"]            = man.get("tags", [])
                    card["parent"]          = (man.get("lineage") or {}).get("parent")
                    card["links_count"]     = len(man.get("links", []))
                    card["evolution_count"] = len(man.get("evolution", []))
                    rqs = man.get("report_qs") or {}
                    if isinstance(rqs, dict):
                        card["qs_verdict"]  = rqs.get("verdict")
                        card["expert_avg"]  = rqs.get("expert_avg")
            except Exception:
                pass
            if has_results:
                s = _project_summary(path, name)
                card["metrics"] = {
                    "Kt":           s.get("Kt_Nm_per_A"),
                    "T_maxwell":    s.get("T_maxwell_Nm"),
                    "max_safe_rpm": s.get("max_safe_rpm"),
                    "T_magnet":     s.get("T_magnet_C"),
                    "mass_g":       s.get("mass_g"),
                    "P_total":      s.get("P_total_W"),
                    "verbrauch":    s.get("cycle_kWh100km"),
                }
        projs.append(card)
    return jsonify({"projects": projs, "current": _state.get("project_id")})


@app.route("/project/<pid>/thumb")
def project_thumb(pid: str):
    """Serve a project's cross-section thumbnail for the gallery."""
    if not _safe_name(pid):
        return "", 403
    base = os.path.join(PROJECTS_ROOT, pid, "cad_images")
    for fn in ("motor_cross_section.png", "motor_side_view.png"):
        p = os.path.join(base, fn)
        if os.path.exists(p):
            resp = send_file(p, mimetype="image/png")
            resp.headers["Cache-Control"] = "max-age=3600"
            return resp
    return "", 404


@app.route("/project/<pid>/em_field")
def project_em_field(pid: str):
    """Serve a project's high-res EM-simulation field map for the gallery (open
    circuit). Falls back to the loaded-field image if only that one exists."""
    if not _safe_name(pid):
        return "", 403
    base = os.path.join(PROJECTS_ROOT, pid, "charts")
    for fn in ("em_field.png", "em_field_load.png"):
        p = os.path.join(base, fn)
        if os.path.exists(p):
            resp = send_file(p, mimetype="image/png")
            resp.headers["Cache-Control"] = "max-age=3600"
            return resp
    return "", 404


def _latest_report(path: str) -> str | None:
    """Basename of the most recently generated report PDF in a project (by mtime),
    or None. Honours "immer nur der letzte Bericht" when the UI links to it."""
    cands = []
    for fn in ("bericht.pdf", "bericht_agentisch.pdf"):
        p = os.path.join(path, fn)
        if os.path.exists(p):
            cands.append((os.path.getmtime(p), fn))
    return max(cands)[1] if cands else None


def _reload_frames_from_disk(path: str) -> dict:
    """Re-populate every field-mode bucket in `_frames` from its subdir on disk.
    Returns {bucket: count}. Shared by /project/<id>/load and the partial recompute
    (so the viewer keeps its frames when the field stage isn't re-run)."""
    import base64 as _b64
    counts = {}
    for bucket, subdir in FIELD_SUBDIRS.items():
        _frames[bucket].clear()
        fdir = os.path.join(path, subdir)
        if not os.path.isdir(fdir):
            counts[bucket] = 0
            continue
        n = len([f for f in os.listdir(fdir) if f.endswith(".png")])
        for i in range(n):
            fp = os.path.join(fdir, f"frame_{i:04d}.png")
            if os.path.exists(fp):
                with open(fp, "rb") as f:
                    _frames[bucket].append(_b64.b64encode(f.read()).decode())
        counts[bucket] = len(_frames[bucket])
    return counts


@app.route("/project/<pid>/recompute", methods=["POST", "OPTIONS"])
def project_recompute(pid: str):
    """Re-run only the SELECTED (forgotten) pipeline stages on an existing project,
    merging into its saved results. Stages ⊆ {field, structural, thermal, drivecycle};
    geometry/EM are reused from disk. Uses the CURRENT form payload so the forgotten
    calc can be (re)configured. Reuses _state + /status + /results like /analyse."""
    if request.method == "OPTIONS":
        return "", 200
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    path = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(path) or not os.path.exists(os.path.join(path, "results.json")):
        return jsonify({"error": "Projekt nicht gefunden (results.json fehlt)"}), 404
    if _state["status"] == "running":
        return jsonify({"error": "Pipeline läuft bereits"}), 409

    data    = request.get_json(force=True)
    allowed = {"field", "structural", "thermal", "drivecycle"}
    stages  = {s for s in (data.get("stages") or []) if s in allowed}
    if not stages:
        return jsonify({"error": "Keine gültige Stufe gewählt"}), 400

    # Preload existing frames so the viewer keeps them when "field" is not re-run.
    _reload_frames_from_disk(path)
    _state.update({"status": "running", "progress": 0, "log": [], "results": None})
    threading.Thread(target=_run_partial, args=(data, path, pid, stages),
                     daemon=True).start()
    return jsonify({"status": "started", "stages": sorted(stages)}), 202


def _run_partial(data, proj_dir, pid, stages):
    from ema_pipeline import run_pipeline
    try:
        _state["project_dir"] = proj_dir
        _state["project_id"]  = pid
        run_pipeline(data, _state, _frames, WORKSPACE, proj_dir, stages=stages)
    except Exception as e:
        import traceback
        _state["log"].append(f"FATAL: {e}\n{traceback.format_exc()[:600]}")
        _state["status"] = "error"


@app.route("/project/<pid>/load")
def load_project(pid: str):
    """Set a previously saved project as the active one and return its results."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    path = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(path):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    res_path = os.path.join(path, "results.json")
    if not os.path.exists(res_path):
        return jsonify({"error": "results.json fehlt in diesem Projekt"}), 404
    try:
        with open(res_path) as f:
            results = json.load(f)
    except Exception as e:
        return jsonify({"error": f"results.json lesen fehlgeschlagen: {e}"}), 500

    # Re-populate every field-mode bucket from its subdir on disk
    counts = _reload_frames_from_disk(path)

    _state["results"]     = results
    _state["project_dir"] = path
    _state["project_id"]  = pid
    _state["status"]      = "done"
    return jsonify({"status": "loaded", "id": pid,
                    "n_frames": len(_frames["rotate"]),
                    "frame_counts": counts,
                    "summary": results.get("summary", {})})


@app.route("/project/<pid>/activate", methods=["POST", "OPTIONS"])
def activate_project(pid: str):
    """Lightweight: mark a project as the server-side active one (``_state``) WITHOUT
    loading its results/frames. Lets the Tab-1 'Aktiv'-click steer report + em3d (which
    read ``_state['project_dir']``) at the chosen project. Returns whether it has results."""
    if request.method == "OPTIONS":
        return "", 200
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    path = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(path):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    _state["project_dir"] = path
    _state["project_id"]  = pid
    return jsonify({"status": "active", "id": pid,
                    "has_results": os.path.exists(os.path.join(path, "results.json"))})


def _label_to_key(table: dict, label: str, default: str) -> str:
    """Reverse-lookup a material key by its 'label' (for legacy projects whose
    meta.json stored only the material label, not the key)."""
    for k, v in table.items():
        if v.get("label") == label:
            return k
    return default


def _reconstruct_payload(meta: dict) -> dict:
    """Build a form-loadable payload from a legacy meta.json (no stored payload).

    Carries over what meta has (geom + the handful of run settings); material keys
    are recovered from their labels. Anything absent (resolutions, field modes,
    vehicle…) is simply omitted so the form keeps its current/default values.
    """
    from ema_pipeline import LAMINATES, HAIRPIN_MATS, MAGNETS
    mats = meta.get("materials", {}) or {}
    rng  = (meta.get("rpm_range") or "").replace("U/min", "").strip()
    rpm_from = rpm_to = None
    for sep in ("–", "-", "—"):
        if sep in rng:
            a, b = rng.split(sep, 1)
            try: rpm_from, rpm_to = float(a), float(b)
            except ValueError: pass
            break
    p = {
        "geom":       meta.get("geom", {}),
        "axial_len":  meta.get("axial_len"),
        "load_nm":    meta.get("load_nm"),
        "cooling":    meta.get("cooling"),
        "T_ambient":  meta.get("T_ambient"),
        "rpm_step":   meta.get("rpm_step"),
        "n_frames":   meta.get("frames_per_rpm"),
        "rotor_lam":  _label_to_key(LAMINATES,    mats.get("rotor", ""),   "m270_35a"),
        "stator_lam": _label_to_key(LAMINATES,    mats.get("stator", ""),  "m270_35a"),
        "hairpin_mat":_label_to_key(HAIRPIN_MATS, mats.get("hairpin", ""), "cu_etp"),
        "magnet":     _label_to_key(MAGNETS,      mats.get("magnet", ""),  "ndfeb_n35"),
    }
    if rpm_from is not None: p["rpm_from"] = rpm_from
    if rpm_to   is not None: p["rpm_to"]   = rpm_to
    return {k: v for k, v in p.items() if v is not None}


@app.route("/project/<pid>/template")
def project_template(pid: str):
    """Return a project's input payload so the UI can use it as a template for a
    new run (repopulate the form, then the user tweaks + re-analyses). Prefers the
    Projektakte's stored payload (covers cloned/seeded projects without a meta.json)."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    meta = {}
    meta_path = os.path.join(proj, "meta.json")
    if os.path.exists(meta_path):
        try:
            with open(meta_path) as f:
                meta = json.load(f)
        except Exception:
            meta = {}
    payload = meta.get("payload")
    label = meta.get("label", "")
    reconstructed = "payload" not in meta
    if not payload:
        # Manifest als Quelle (geklonte/gesäte Projekte, Altprojekte)
        try:
            import ema_projekt
            man = ema_projekt.load_or_synthesize(proj, write_back=False)
            payload = (man.get("inputs") or {}).get("payload") or {}
            label = label or man.get("label", "")
        except Exception:
            payload = {}
        if not payload:
            payload = _reconstruct_payload(meta)
    payload = dict(payload)
    payload.pop("cycle_csv", None)
    return jsonify({"payload": payload, "label": label,
                    "reconstructed": reconstructed})


@app.route("/project/<pid>/clone", methods=["POST"])
def project_clone(pid: str):
    """Seed a NEW project directory from the whole Projektakte (Eingaben + Notizen +
    Tags + Projekt-RAG), recording lineage.parent. No heavy results/charts/FCStd are
    copied — the clone is an input seed; the user runs /analyse to populate it.
    Body: {name?, copy_links?}. Returns {id, payload} so the UI can switch + fill."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    src = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(src):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_projekt
    from ema_pipeline import create_project_dir
    body = request.get_json(silent=True) or {}
    sman = ema_projekt.load_or_synthesize(src, write_back=False)
    name = str(body.get("name", "")) or (sman.get("label") or pid) + "_Kopie"

    new_dir, new_id = create_project_dir(PROJECTS_ROOT, name,
                                         origin="clone", parent=pid)
    payload = dict((sman.get("inputs") or {}).get("payload") or {})
    payload.pop("cycle_csv", None)
    # Akte des Klons mit Eingaben/Notizen/Tags/Design seeden
    patch = {"inputs": {"payload": payload},
             "notes": sman.get("notes", ""),
             "tags": list(sman.get("tags", [])),
             "design": dict(sman.get("design", {})),
             "datasheet": sman.get("datasheet", "")}
    if body.get("copy_links"):
        patch["links"] = list(sman.get("links", []))
    ema_projekt.update(new_dir, **patch)
    ema_projekt.append_evolution(new_dir, {"action": "clone", "ref": pid,
                                           "note": f"geklont aus {pid}"})
    # Die ABSICHT erbt der Klon -- er entsteht ja, weil dieselbe Aufgabe
    # weiterverfolgt wird. Die frische Vorlage aus `create_project_dir` wird
    # dabei ersetzt (sie ist leer), und der Klon vermerkt, woher sie kommt.
    try:
        import shutil, ema_auftrag
        q = ema_auftrag.pfad(src)
        if os.path.isfile(q):
            shutil.copy2(q, ema_auftrag.pfad(new_dir))
            ema_auftrag.ergaenzen(new_dir, "verweise",
                                  f"Aus {pid} geklont; der Auftrag ist uebernommen.",
                                  "clone")
    except Exception:
        pass
    # Projekt-RAG mitnehmen (best effort)
    try:
        import shutil
        src_rag = os.path.join(src, "rag")
        if os.path.isdir(src_rag):
            shutil.copytree(src_rag, os.path.join(new_dir, "rag"))
            _sync_rag_inventory(new_id)
    except Exception:
        pass
    # Vermerk im Eltern-Manifest (best effort)
    try:
        ema_projekt.append_evolution(src, {"action": "clone",
                                           "ref": new_id, "note": f"geklont nach {new_id}"})
    except Exception:
        pass
    return jsonify({"status": "cloned", "id": new_id, "label": name,
                    "payload": payload})


@app.route("/project/<pid>/bundle")
def project_bundle(pid: str):
    """Export the WHOLE project directory as a single .emaproj zip (Weitergabe/Backup)."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    src = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(src):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(src):
            for fn in files:
                fp = os.path.join(root, fn)
                zf.write(fp, os.path.relpath(fp, src))
    buf.seek(0)
    return Response(buf.read(), mimetype="application/zip",
                    headers={"Content-Disposition":
                             f'attachment; filename="{pid}.emaproj"'})


@app.route("/import_bundle", methods=["POST"])
def import_bundle():
    """Import a .emaproj (zip) into a NEW project directory. Zip-slip-safe; the new
    manifest gets a fresh id and lineage.origin='import'."""
    import io, zipfile
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        return jsonify({"error": "keine Datei"}), 400
    f = files[0]
    name = os.path.splitext(os.path.basename(f.filename))[0][:48]
    from ema_pipeline import create_project_dir
    new_dir, new_id = create_project_dir(PROJECTS_ROOT, name, origin="import")
    try:
        with zipfile.ZipFile(io.BytesIO(f.read())) as zf:
            for member in zf.namelist():
                # Zip-Slip-Schutz: Zielpfad muss im new_dir bleiben
                dest = os.path.realpath(os.path.join(new_dir, member))
                if not dest.startswith(os.path.realpath(new_dir) + os.sep):
                    continue
                if member.endswith("/"):
                    os.makedirs(dest, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(member) as srcf, open(dest, "wb") as out:
                    out.write(srcf.read())
    except zipfile.BadZipFile:
        import shutil
        shutil.rmtree(new_dir, ignore_errors=True)
        return jsonify({"error": "keine gültige .emaproj/Zip-Datei"}), 400
    # Manifest-id auf das neue Verzeichnis ziehen + Import-Abstammung vermerken
    try:
        import ema_projekt
        ema_projekt.update(new_dir, id=new_id,
                           lineage={"parent": None, "origin": "import"})
        ema_projekt.append_evolution(new_dir, {"action": "import",
                                               "note": f"importiert aus {f.filename}"})
    except Exception:
        pass
    return jsonify({"status": "imported", "id": new_id, "label": name})


# ── Berichts-, Vergleichsberichts- und LLM-Katalog-Routen (Flask-Blueprint) ──
# Ausgelagert nach ``ema_report_routes.py`` (teilt sich ``_report_state`` mit
# diesem Modul, inkl. /llm/modelle, /project/<pid>/report, /report/abort,
# /report/status, /project/<pid>/report/download|rag_md und /compare/report).
from ema_report_routes import create_report_blueprint as _create_report_bp
app.register_blueprint(_create_report_bp(
    projects_root=PROJECTS_ROOT,
    report_state=_report_state,
    safe_name=_safe_name,
    latest_report=_latest_report,
    default_model=LLM_MODEL,
))

# ── Integration: sketch-to-prompt (3D-Sketch) & platine-designer + Blechpaket-Doku ──
from ema_sketch_bridge import create_sketch_bridge_blueprint as _create_sketch_bp
app.register_blueprint(_create_sketch_bp(
    projects_root=PROJECTS_ROOT,
    safe_name=_safe_name,
))

# ── Projekt-Wissensgraph (V-Modell / Cluster / Fokus / Live-Bearbeitung / Offline-HTML) ──
from ema_wissensgraph import create_wissensgraph_blueprint as _create_wissen_bp
app.register_blueprint(_create_wissen_bp(
    projects_root=PROJECTS_ROOT,
    safe_name=_safe_name,
))

# ── Vorgangsknotenplan (DIN 69900 / REFA) & Autonomer Hintergrund-Subagenten-Runner ──
from ema_vkn_runner import create_vkn_blueprint as _create_vkn_bp
app.register_blueprint(_create_vkn_bp(
    projects_root=PROJECTS_ROOT,
    safe_name=_safe_name,
    default_model=LLM_MODEL,
))


@app.route("/compare")
def compare():
    """Compare up to 4 projects. ?ids=A,B,C,D"""
    ids_raw = request.args.get("ids", "")
    ids = [i.strip() for i in ids_raw.split(",") if i.strip() and _safe_name(i.strip())]
    if not ids:
        return jsonify({"error": "Keine Projekt-IDs angegeben"}), 400
    if len(ids) > 10:
        ids = ids[:10]
    from ema_compare import run_compare
    try:
        result = run_compare(PROJECTS_ROOT, ids)
    except Exception as e:
        import traceback
        return jsonify({"error": str(e), "trace": traceback.format_exc()[:600]}), 500
    return jsonify(result)


@app.route("/project/<pid>/links", methods=["GET", "POST"])
def project_links(pid: str):
    """Persistente Vergleichs-Verknüpfungen eines Projekts.
    GET → aufgelöste Liste (tote Ziele übersprungen).
    POST {other, note?, label?, bidirectional?} → Link hinzufügen."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_projekt
    if request.method == "GET":
        return jsonify({"links": ema_projekt.resolved_links(proj, PROJECTS_ROOT)})

    body = request.get_json(silent=True) or {}
    other = str(body.get("other", "")).strip()
    if not _safe_name(other):
        return jsonify({"error": "ungültiges Zielprojekt"}), 400
    other_dir = os.path.join(PROJECTS_ROOT, other)
    if not os.path.isdir(other_dir):
        return jsonify({"error": "Zielprojekt nicht gefunden"}), 404
    # Label aus dem Ziel-Manifest (Fallback id)
    olabel = body.get("label") or ""
    if not olabel:
        try:
            om = ema_projekt.load_or_synthesize(other_dir, write_back=False)
            olabel = om.get("label") or other
        except Exception:
            olabel = other
    note = str(body.get("note", ""))
    ema_projekt.add_link(proj, other, label=olabel, note=note)
    if body.get("bidirectional"):
        try:
            sm = ema_projekt.load_or_synthesize(proj, write_back=False)
            ema_projekt.add_link(other_dir, pid, label=sm.get("label") or pid, note=note)
        except Exception:
            pass
    return jsonify({"status": "linked",
                    "links": ema_projekt.resolved_links(proj, PROJECTS_ROOT)})


@app.route("/project/<pid>/links/remove", methods=["POST"])
def project_links_remove(pid: str):
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    body = request.get_json(silent=True) or {}
    other = str(body.get("other", "")).strip()
    import ema_projekt
    ema_projekt.remove_link(proj, other)
    return jsonify({"status": "removed",
                    "links": ema_projekt.resolved_links(proj, PROJECTS_ROOT)})


@app.route("/project/<pid>/auftrag", methods=["GET", "POST"])
def project_auftrag(pid: str):
    """``AUFTRAG.md`` lesen (GET) oder ERGAENZEN (POST).

    Es gibt hier bewusst kein Ersetzen: eine ueberholte Entscheidung wird als
    ueberholt vermerkt, nicht getilgt (s. ``ema_auftrag``). Der Weg muss es
    ueber eine Route geben, damit ihn Oberflaeche UND Agentenkopf haben — ein
    Knopf, den nur die Maske hat, ist fuer den Agenten nicht vorhanden.
    """
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_auftrag
    if request.method == "GET":
        # Als LISTE und nicht als Dict: Flask sortiert die Schluessel eines
        # Dicts alphabetisch, und dann stand „Ziel" in der Maske ganz unten,
        # obwohl es in der Datei oben steht. Die Reihenfolge ist hier die
        # Lesereihenfolge — erst wohin, dann was im Weg steht, dann was
        # entschieden wurde.
        ab = ema_auftrag.abschnitte(proj)
        abschnitte = [{"titel": t, "text": r,
                       "leer": (not r.strip()) or r.strip().startswith("_noch ")}
                      for t, r in ab.items()]
        return jsonify({"projekt": pid, "text": ema_auftrag.lesen(proj),
                        "abschnitte": abschnitte,
                        "moeglich": [{"schluessel": k, "titel": t}
                                     for k, t in ema_auftrag.ABSCHNITTE]})
    body = request.get_json(silent=True) or {}
    r = ema_auftrag.ergaenzen(proj, str(body.get("abschnitt", "")),
                              str(body.get("text", "")),
                              quelle=str(body.get("quelle", "")) or "Oberflaeche")
    if not r.get("ok"):
        return jsonify({"error": r.get("grund", "nicht ergaenzt")}), 400
    return jsonify({"status": "ok", "abschnitt": r["abschnitt"],
                    "text": ema_auftrag.lesen(proj)})


@app.route("/project/<pid>/papierkorb", methods=["GET", "POST"])
def project_papierkorb(pid: str):
    """Was entsorgt wurde: auflisten (GET), zurueckholen oder leeren (POST).

    Geloescht wird nirgends mehr sofort — das hier ist der Gegenweg. Ohne ihn
    waere der Korb aufgehoben und unerreichbar, und das ist von weg nicht zu
    unterscheiden. ``leeren`` braucht ein ausdrueckliches ``bestaetigt``.
    """
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_ablage
    if request.method == "GET":
        return jsonify({"projekt": pid, "eintraege": ema_ablage.inhalt(proj)})
    body = request.get_json(silent=True) or {}
    was = str(body.get("was", "zurueck"))
    marke = str(body.get("marke", ""))
    if was == "zurueck":
        r = ema_ablage.wiederherstellen(proj, marke)
        if not r.get("ok"):
            return jsonify({"error": r.get("grund", "nicht zurueckgeholt")}), 400
        return jsonify({"status": "ok", "pfad": r["pfad"],
                        "hinweis": r.get("hinweis", "")})
    if was == "leeren":
        r = ema_ablage.endgueltig(proj, marke,
                                  bestaetigt=bool(body.get("bestaetigt")))
        if r.get("bestaetigung_noetig"):
            return jsonify({"error": r["text"], "bestaetigung_noetig": True,
                            "eintraege": r["eintraege"]}), 409
        return jsonify({"status": "ok", "geloescht": r["geloescht"]})
    return jsonify({"error": f"unbekannt: {was} (zurueck | leeren)"}), 400


@app.route("/project/<pid>/laeufe")
def project_laeufe(pid: str):
    """Die archivierten Staende dieses Projekts (s. ``ema_projekt.lauf_archivieren``).

    Bis dahin trug ``knoten/`` allein den PAYLOAD eines Laufs — also die Frage;
    Ergebnisse, Kennwerte und Diagramme wurden bei jedem Lauf ueberschrieben.
    """
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_projekt
    return jsonify({"projekt": pid, "laeufe": ema_projekt.laeufe_liste(proj),
                    "verlauf": ema_projekt.verlauf_markdown(proj)})


@app.route("/project/<pid>/meta", methods=["POST"])
def project_meta_update(pid: str):
    """Status / Tags / Notizen der Projektakte setzen (Ergebnis-Tab-Panel)."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_projekt
    body = request.get_json(silent=True) or {}
    patch = {}
    if "status" in body and body["status"] in ema_projekt.VALID_STATUS:
        patch["status"] = body["status"]
    if "notes" in body:
        patch["notes"] = str(body["notes"])
    if "tags" in body and isinstance(body["tags"], list):
        patch["tags"] = [str(t)[:40] for t in body["tags"]][:20]
    if not patch:
        return jsonify({"error": "nichts zu ändern"}), 400
    ema_projekt.update(proj, **patch)
    man = ema_projekt.load(proj) or {}
    return jsonify({"status": "saved", "manifest_status": man.get("status"),
                    "tags": man.get("tags", []), "notes": man.get("notes", "")})


@app.route("/project/new", methods=["POST", "OPTIONS"])
def project_new():
    """Leeres Projekt SOFORT anlegen (Projekt-Tab: erst anlegen, dann hineinrechnen).
    Legt Verzeichnis + project.json (status 'neu', origin 'manual') auf Platte an und
    übernimmt optional Name/Tags/Notizen, damit wiss. Dokumente/Organisatorisches
    schon vor dem ersten Lauf hinterlegt werden können. Gibt {id, name} zurück."""
    if request.method == "OPTIONS":
        return ("", 204)
    from ema_pipeline import create_project_dir
    import ema_projekt
    body = request.get_json(silent=True) or {}
    name = str(body.get("name", "")).strip()
    tags = ([str(t)[:40] for t in body["tags"]][:20]
            if isinstance(body.get("tags"), list) else [])
    # Die Beschreibung geht in ``design.brief`` und damit in den Steckbrief --
    # also in das, was der Agent beim Start liest. Sie war vorher nur ``notes``
    # und stand dem Agenten nirgends zur Verfuegung; wer ihn anschliessend
    # beauftragte, musste dieselbe Aufgabe ein zweites Mal tippen.
    brief = str(body.get("brief") or body.get("beschreibung") or "").strip()
    # ... und zugleich in ``AUFTRAG.md`` unter „Ziel" -- deshalb reist sie
    # schon in die Verzeichnisanlage, statt die Vorlage hinterher zu flicken.
    proj_dir, proj_id = create_project_dir(PROJECTS_ROOT, name, origin="manual",
                                           brief=brief, tags=tags)
    patch = {}
    if tags:
        patch["tags"] = tags
    if "notes" in body:
        patch["notes"] = str(body["notes"])
    if brief:
        patch["design"] = {"brief": brief[:4000], "rationale": "",
                           "source": "mensch"}
    if patch:
        ema_projekt.update(proj_dir, **patch)
    return jsonify({"id": proj_id, "name": name or proj_id, "brief": brief})


@app.route("/agent/vorgabe", methods=["POST", "OPTIONS"])
def agent_vorgabe():
    """Grob vorgezeichnete Geometrie als STARTPUNKT an einen Agenten uebergeben.

    Warum eine eigene Route und nicht ``/analyse``
    -----------------------------------------------

    Wer im Designer die Hauptmasse und die Magnetlage hinlegt, will damit noch
    nichts rechnen -- er will dem Agenten sagen „hier faengst du an". Ein
    Pipelinelauf waere Minuten bis Stunden fuer eine Uebergabe, die Sekunden
    dauern darf.

    Der Payload wird als ``meta.json`` abgelegt, also genau dort, wo ihn
    ``cae_cli.py --from-project`` und der Steckbrief ohnehin suchen. Der Agent
    braucht dafuer kein neues Werkzeug: er sieht die Maschine im Steckbrief
    seiner Projektakte stehen.

    **Der Unterschied, auf den es ankommt:** ein gebundenes Projekt ist sonst
    ausdruecklich KEINE Vorlage (dagegen wurde ``--frisch`` gebaut). Eine
    Vorgabe ist das Gegenteil -- sie ist gewollt. Deshalb wird sie als solche
    markiert (``design.vorgabe``), und der Systemzusatz des Laufs sagt dann das
    Umgekehrte: fang hier an, aendere was noetig ist, und sag, WAS du geaendert
    hast und warum.
    """
    if request.method == "OPTIONS":
        return ("", 204)
    import datetime
    from ema_pipeline import create_project_dir
    import ema_projekt
    body = request.get_json(silent=True) or {}
    payload = body.get("payload")
    if not isinstance(payload, dict) or not payload.get("geom"):
        return jsonify({"ok": False, "grund": "Kein Payload mit geom."}), 400

    # Den uebergebenen Payload auf den vollstaendigen Satz auffuellen. Der
    # Designer liefert die Hauptmasse und die Magnetlage -- nicht die neunzig
    # Schluessel, die ein Verb erwartet. Fehlten sie, liefe der Agent mit
    # `--from-project` in halbe Payloads und bekaeme stillschweigend
    # Vorgabewerte an Stellen, an denen er eine Entscheidung vermutet. Der
    # Grundsatz ist derselbe wie bei `--frisch`: neutraler Grundsatz aus dem
    # Schema, und darueber das, was wirklich gezeichnet wurde.
    payload = _payload_auffuellen(payload)

    pid = str(body.get("projekt") or "").strip()
    if pid:
        if not _safe_name(pid):
            return jsonify({"ok": False, "grund": "ungueltiger Projektname"}), 403
        proj_dir = os.path.join(PROJECTS_ROOT, pid)
        if not os.path.isdir(proj_dir):
            return jsonify({"ok": False, "grund": f"Projekt {pid} gibt es nicht"}), 404
    else:
        proj_dir, pid = create_project_dir(
            PROJECTS_ROOT, str(body.get("name") or "").strip(), origin="designer")

    meta = {"label": str(body.get("name") or "").strip() or pid,
            "created": datetime.datetime.now().isoformat(timespec="seconds"),
            "payload": payload,
            "axial_len": payload.get("axial_len"),
            "geom": payload.get("geom"),
            "load_nm": payload.get("load_nm"),
            "cooling": payload.get("cooling")}
    try:
        with open(os.path.join(proj_dir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False, default=str)
    except OSError as e:
        return jsonify({"ok": False, "grund": f"meta.json nicht schreibbar: {e}"}), 500

    # Die Beschreibung des Projekts NICHT ueberschreiben: sie beantwortet
    # „wozu ueberhaupt" (80 kW, 1200 kg, guenstig), der Zusatz aus dem Designer
    # beantwortet „was liegt hier gezeichnet". Beides ist der Auftrag, und das
    # zweite darf das erste nicht loeschen -- sonst waere die Uebergabe genau
    # das Doppeltippen, das sie ersparen soll.
    alt = ema_projekt.load(proj_dir) or {}
    alt_brief = str((alt.get("design") or {}).get("brief") or "").strip()
    zusatz_brief = str(body.get("brief") or "").strip()
    brief = "\n\n".join(x for x in (alt_brief, zusatz_brief) if x)[:4000]
    ema_projekt.update(proj_dir, status="vorgabe",
                       design={"brief": brief,
                               "rationale": str(body.get("begruendung") or "")[:4000],
                               "source": "designer", "vorgabe": True})
    ema_projekt.append_evolution(proj_dir, {
        "action": "vorgabe:designer",
        "note": ("Geometrie im Designer vorgezeichnet und als Startpunkt "
                 "uebergeben" + (f": {brief[:160]}" if brief else "")),
        "ref": "meta.json"})
    return jsonify({"ok": True, "id": pid, "projekt": pid,
                    "ordner": proj_dir, "brief": brief})


# ---------------------------------------------------------------------------
# Axialfluss: die Zeichenseite, ihr Reiter und der Weg ins Projekt
# ---------------------------------------------------------------------------
#
# Die Seite ist eigenstaendig gebaut worden, damit sie geprueft werden konnte,
# bevor etwas davon in `ema.html` wandert -- und sie BLEIBT eigenstaendig: der
# Reiter laedt sie als `<iframe>`, wie der Agentenreiter `/agent`. Eine Quelle,
# kein zweites Layout. Ueber `file://` laeuft sie unveraendert weiter.

AXIAL_DIR = os.path.join(os.path.dirname(__file__), "axialfluss")


@app.route("/axialfluss")
def axialfluss_weiter():
    # Mit Schraegstrich, damit die RELATIVEN Skriptpfade der Seite
    # (`src="geometrie.js"`) auf `/axialfluss/geometrie.js` zeigen und nicht
    # auf die Wurzel. Genau diese Relativitaet ist es, die dieselbe Datei
    # ueber `file://` unveraendert laufen laesst.
    return Response(status=308, headers={"Location": "/axialfluss/"})


@app.route("/axialfluss/")
def axialfluss_seite():
    return send_from_directory(AXIAL_DIR, "ansicht.html")


@app.route("/axialfluss/<path:datei>")
def axialfluss_datei(datei: str):
    """Die Skripte und das LIESMICH der Seite.

    Die festen Routen darunter (`felder`, `vorgabe`, `uebernehmen`, `rechnen`)
    gewinnen gegen diese Regel: Flask ordnet statische Regeln vor solchen mit
    Platzhalter. Zusaetzlich wird hier nur ausgeliefert, was wirklich als Datei
    im Ordner liegt -- ein Name, der beides waere, kaeme also gar nicht erst
    hierher.
    """
    import re
    sicher = os.path.basename(datei)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", sicher or ""):
        return jsonify({"error": "ungueltiger Name"}), 403
    if not os.path.isfile(os.path.join(AXIAL_DIR, sicher)):
        return jsonify({"error": "nicht gefunden"}), 404
    return send_from_directory(AXIAL_DIR, sicher)


@app.route("/axialfluss/felder")
def axialfluss_felder():
    """Die Zuordnung Feldname <-> Schemaschluessel, aus EINER Quelle.

    Die Seite holt sie, statt sie abzuschreiben. Eine zweite Zuordnung waere
    dieselbe Falle wie die handgespiegelte `magnetLegs`: beide Seiten saehen
    richtig aus und meinten verschiedene Maschinen.
    """
    import ema_fluss
    from ema_text2ema import SCHEMA
    felder = []
    for seite, (schl, fak) in ema_fluss.SEITE_FELDER.items():
        spec = SCHEMA.get(schl, {})
        felder.append({"seite": seite, "schluessel": schl, "faktor": fak,
                       "kind": spec.get("kind"), "lo": spec.get("lo"),
                       "hi": spec.get("hi"), "opts": spec.get("opts"),
                       "desc": spec.get("desc")})
    return jsonify({"ok": True, "felder": felder,
                    "topo_bauform": ema_fluss.TOPO_BAUFORM,
                    "bauform_spalte": ema_fluss.BAUFORM_SPALTE})


@app.route("/axialfluss/vorgabe")
def axialfluss_vorgabe():
    """Was im Projekt an axialer Geometrie steht -- in den Feldern der Seite.

    Fehlt ein Schluessel, fehlt er auch in der Antwort; die Seite behaelt dann
    ihren eigenen Wert. Ihn hier mit einer Vorgabe zu fuellen hiesse, einen
    Wert zu erfinden, der im Projekt nicht steht.
    """
    import ema_fluss
    pid = str(request.args.get("projekt") or "").strip()
    if not pid:
        return jsonify({"ok": False, "grund": "kein Projekt genannt"}), 400
    if not _safe_name(pid):
        return jsonify({"ok": False, "grund": "ungueltiger Projektname"}), 403
    pfad = os.path.join(PROJECTS_ROOT, pid, "meta.json")
    if not os.path.isfile(pfad):
        return jsonify({"ok": False, "grund": f"{pid} hat keine meta.json"}), 404
    try:
        with open(pfad, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError) as e:
        return jsonify({"ok": False, "grund": f"meta.json unlesbar: {e}"}), 500
    geom = (meta.get("payload") or {}).get("geom") or meta.get("geom") or {}
    werte = ema_fluss.zur_seite(geom)
    return jsonify({"ok": True, "projekt": pid, "werte": werte,
                    "flussweg": geom.get("fluxPath", "radial"),
                    "label": meta.get("label") or pid,
                    "anzahl": len(werte)})


@app.route("/axialfluss/geom", methods=["POST", "OPTIONS"])
def axialfluss_geom():
    """Felder der Zeichenseite -> Geometrie-Teilmenge, OHNE etwas abzulegen.

    Der kurze Weg fuer die Hauptmaske: ``buildPayload`` holt sich damit die
    gezeichnete Scheibe aus dem Reiter ⊙ Axialfluss, bevor es den Lauf startet.
    Gerechnet und gespeichert wird nichts -- ``/axialfluss/uebernehmen`` ist die
    Tuer, die schreibt, und das soll ein Knopfdruck bleiben und keine
    Nebenwirkung des Rechnenknopfes.

    Umgerechnet wird ueber ``ema_fluss.aus_seite``, also ueber DIESELBE
    Zuordnung wie die Uebernahme. Eine zweite in JavaScript waere dieselbe
    Falle wie die handgespiegelte ``magnetLegs``: beide Seiten saehen richtig
    aus und meinten verschiedene Maschinen.
    """
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_fluss
    body = request.get_json(silent=True) or {}
    werte = body.get("werte")
    if not isinstance(werte, dict) or not werte:
        return jsonify({"ok": False, "grund": "keine Felder uebergeben"}), 400
    geom, ergaenzt = ema_fluss.axial_ergaenzen(ema_fluss.aus_seite(werte))
    return jsonify({"ok": True, "geom": geom, "ergaenzt": ergaenzt,
                    "ergaenzt_satz": ema_fluss.ERGAENZT_SATZ,
                    "anzahl": len(geom)})


@app.route("/axialfluss/uebernehmen", methods=["POST", "OPTIONS"])
def axialfluss_uebernehmen():
    """Die gezeichnete Scheibe ins Projekt schreiben.

    Derselbe Weg wie die Designer-Uebergabe (`/agent/vorgabe`): der Payload
    wird auf den vollstaendigen Satz aufgefuellt und als `meta.json` abgelegt,
    also dort, wo `cae_cli.py --from-project`, der Steckbrief und die Bruecke
    zum Geometrie-Reiter ohnehin nachsehen. Kein neues Werkzeug.

    Gerechnet wird dabei NICHTS. Wer die Scheibe hinlegt, will sie zuerst
    ablegen; ein Pipelinelauf waere Minuten fuer eine Uebergabe, die Sekunden
    dauern darf -- und die Stufen `cad`/`em3d` weisen den Axialfluss ohnehin
    ab, das steht im Tor und nicht hier.
    """
    if request.method == "OPTIONS":
        return ("", 204)
    import datetime
    import ema_fluss, ema_projekt
    from ema_pipeline import create_project_dir
    body = request.get_json(silent=True) or {}
    werte = body.get("werte")
    if not isinstance(werte, dict) or not werte:
        return jsonify({"ok": False, "grund": "keine Felder uebergeben"}), 400

    pid = str(body.get("projekt") or "").strip()
    if pid:
        if not _safe_name(pid):
            return jsonify({"ok": False, "grund": "ungueltiger Projektname"}), 403
        proj_dir = os.path.join(PROJECTS_ROOT, pid)
        if not os.path.isdir(proj_dir):
            return jsonify({"ok": False, "grund": f"Projekt {pid} gibt es nicht"}), 404
    else:
        proj_dir, pid = create_project_dir(
            PROJECTS_ROOT, str(body.get("name") or "").strip(), origin="axialfluss")

    # Vorhandenen Payload weiterfuehren, sonst faellt alles aus dem Projekt
    # heraus, was nicht axiale Geometrie ist (Betriebspunkt, Kuehlung, Zyklus).
    pfad = os.path.join(proj_dir, "meta.json")
    alt_meta = {}
    if os.path.isfile(pfad):
        try:
            with open(pfad, encoding="utf-8") as f:
                alt_meta = json.load(f)
        except (OSError, ValueError):
            alt_meta = {}
    payload = dict(alt_meta.get("payload") or {})
    geom = dict(payload.get("geom") or {})
    geom.update(ema_fluss.aus_seite(werte))
    payload["geom"] = geom
    payload = _payload_auffuellen(payload)
    # `_payload_auffuellen` legt Schemavorgaben UNTER den Payload; die axialen
    # Felder muessen danach noch einmal obenauf, sonst gewaenne eine Vorgabe
    # gegen das Gezeichnete.
    payload["geom"].update(ema_fluss.aus_seite(werte))

    meta = dict(alt_meta)
    meta.update({"label": alt_meta.get("label") or pid,
                 "created": alt_meta.get("created")
                 or datetime.datetime.now().isoformat(timespec="seconds"),
                 "payload": payload, "geom": payload["geom"],
                 "axial_len": payload.get("axial_len")})
    try:
        with open(pfad, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False, default=str)
    except OSError as e:
        return jsonify({"ok": False, "grund": f"meta.json nicht schreibbar: {e}"}), 500

    ema_projekt.update(proj_dir, status="vorgabe",
                       design={"source": "axialfluss", "vorgabe": True})
    ema_projekt.append_evolution(proj_dir, {
        "action": "vorgabe:axialfluss",
        "note": (f"Scheibenlaeufer gezeichnet und uebernommen: "
                 f"{payload['geom'].get('axialBauform')}, "
                 f"2p = {int(payload['geom'].get('p', 0)) * 2}, "
                 f"Q = {payload['geom'].get('slots')}, "
                 f"Ro = {payload['geom'].get('axialAktivOD', 0) / 2:.0f} mm"),
        "ref": "meta.json"})
    return jsonify({"ok": True, "id": pid, "projekt": pid, "ordner": proj_dir,
                    "geom": payload["geom"]})


@app.route("/axialfluss/rechnen", methods=["POST", "OPTIONS"])
def axialfluss_rechnen():
    """Stufe 1 auf der gezeichneten Scheibe -- und der Grund, warum es sie gibt.

    `ema_axial` und `ema_axial_fdm` standen seit ihrer Entstehung ohne einen
    einzigen Aufrufer ausserhalb ihrer eigenen Tests da (s. `BEFUNDE.md`,
    06.10.2026). Gerechnet und unerreichbar ist dasselbe wie nicht gerechnet.
    """
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_fluss, ema_axial
    body = request.get_json(silent=True) or {}
    werte = body.get("werte") or {}
    try:
        b_gap = float(body.get("b_gap", 0.0) or 0.0)
    except (TypeError, ValueError):
        b_gap = 0.0
    if not (b_gap > 0):
        return jsonify({"ok": False,
                        "grund": ("B_gap fehlt. Die Seite rechnet ihr Feld selbst "
                                  "und kennt die Spaltspitze; diese Stufe RECHNET "
                                  "sie nicht und erfindet sie auch nicht.")}), 400
    geom = ema_fluss.aus_seite(werte)
    axial = geom.get("axialZahnLaengeMm", 25.0)
    try:
        return jsonify({"ok": True, "b_gap_t": b_gap,
                        "flaechen": ema_fluss.flaechen(geom, axial),
                        "text": ema_axial.uebersicht(geom, b_gap)})
    except Exception as e:                      # noqa: BLE001 - Befund melden
        return jsonify({"ok": False, "grund": f"{type(e).__name__}: {e}"}), 500


@app.route("/project/<pid>/stand")
def project_stand(pid: str):
    """Was sich an diesem Projekt zuletzt getan hat — die Bruecke fragt das oft.

    Traegt zusaetzlich, ob gerade ein AGENTENKOPF an diesem Projekt arbeitet.
    Ohne das koennte der Geometrie-Reiter eine Aenderung zwar bemerken, aber
    nicht sagen, wer sie gemacht hat — und „der Agent hat gerade gerechnet" ist
    fuer den, der davorsitzt, die halbe Auskunft.
    """
    if not _safe_name(pid):
        return jsonify({"ok": False, "grund": "ungueltiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"ok": False, "grund": "Projekt nicht gefunden"}), 404
    import ema_projekt
    aus = ema_projekt.stand(proj)
    koepfe = []
    try:
        import ema_agent
        for name, kopf in (ema_agent.KOEPFE or {}).items():
            z = kopf.zustand() if hasattr(kopf, "zustand") else {}
            if z.get("laeuft") and str(z.get("projekt") or "") == pid:
                koepfe.append({"kopf": name, "beschaeftigt": bool(z.get("beschaeftigt")),
                               "zug_sek": z.get("zug_sek")})
    except Exception:                                        # noqa: BLE001
        pass
    aus["koepfe"] = koepfe
    aus["rechnet"] = _rechnet()
    return jsonify(aus)


@app.route("/project/<pid>/knoten", methods=["GET", "POST"])
def project_knoten(pid: str):
    """Rueckkehrpunkte: auflisten (GET) oder einen setzen (POST {label, note}).

    Ein Abzweig, den man verfolgt, braucht eine Stelle, zu der man zurueckkann —
    und die Evolution allein war eine Einbahnstrasse (s. ``ema_projekt``).
    """
    if not _safe_name(pid):
        return jsonify({"ok": False, "grund": "ungueltiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"ok": False, "grund": "Projekt nicht gefunden"}), 404
    import ema_projekt
    if request.method == "GET":
        return jsonify({"ok": True, "knoten": ema_projekt.knoten_liste(proj)})
    body = request.get_json(silent=True) or {}
    aus = ema_projekt.knoten_setzen(proj, label=str(body.get("label") or "")[:120],
                                    note=str(body.get("note") or "")[:400],
                                    action="knoten", automatisch=False)
    return jsonify(aus), (200 if aus.get("ok") else 400)


@app.route("/project/<pid>/zurueck", methods=["POST"])
def project_zurueck(pid: str):
    """Zum Knotenpunkt zurueck. Body ``{marke}``.

    Die Stufen dazwischen bleiben stehen — dass ein Zweig probiert wurde und
    sich nicht bewaehrt hat, ist selbst eine Auskunft.
    """
    if not _safe_name(pid):
        return jsonify({"ok": False, "grund": "ungueltiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"ok": False, "grund": "Projekt nicht gefunden"}), 404
    import ema_projekt
    body = request.get_json(silent=True) or {}
    aus = ema_projekt.zurueck(proj, str(body.get("marke") or ""),
                              note=str(body.get("note") or "")[:400])
    return jsonify(aus), (200 if aus.get("ok") else 404)


@app.route("/project/<pid>/manifest")
def project_manifest(pid: str):
    """Volle Projektakte (für das Ergebnis-Tab-Panel: Evolution/Links/Status/Tags)."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_projekt
    man = ema_projekt.load_or_synthesize(proj, write_back=False)
    man["links"] = ema_projekt.resolved_links(proj, PROJECTS_ROOT)
    return jsonify(man)


@app.route("/project/<pid>/delete", methods=["POST"])
def delete_project(pid: str):
    """Ein Projekt entsorgen — in den Papierkorb, und NUR nach Bestaetigung.

    Vorher ein nacktes ``shutil.rmtree(path)``: gefragt hat allein der Browser,
    die Route fuehrte aus, was ihr gesagt wurde. Wer sie mit ``curl`` traf,
    einen Agentenkopf danebenlaufen liess oder eine Kennung vertippte, war
    Wochen an Rechenzeit los — ohne Rueckfrage und ohne Rueckweg. Jetzt liegt
    beides in ``ema_ablage``, also an der Stelle, an der jeder Weg vorbeikommt.

    Ohne ``{"bestaetigt": true}`` wird NICHTS angefasst; die Antwort (409) sagt,
    was entsorgt wuerde und wie gross es ist.
    """
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    import ema_ablage
    path = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(path):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    body = request.get_json(silent=True) or {}
    r = ema_ablage.projekt_entsorgen(
        path, PROJECTS_ROOT, str(body.get("grund", "")),
        bestaetigt=bool(body.get("bestaetigt")))
    if not r.get("ok"):
        if r.get("bestaetigung_noetig"):
            return jsonify({"error": r["text"], "bestaetigung_noetig": True,
                            "was": r["was"]}), 409
        return jsonify({"error": r.get("grund", "nicht entsorgt")}), 400
    if _state.get("project_id") == pid:
        _state["project_id"] = None
        _state["project_dir"] = None
    return jsonify({"status": "deleted", "papierkorb": r["korb"],
                    "marke": r["marke"], "was": r["was"]})


# ── Field-animation video download ───────────────────────────────────────────

@app.route("/project/<pid>/video/<mode>")
def project_video(pid: str, mode: str):
    # field-animation modes + structural deformation ramp + 3D-Lastprofil (frames_em3d)
    video_subdirs = {**FIELD_SUBDIRS, "struct": "frames_struct", "em3d": "frames_em3d",
                     "oil": "frames_oil", "cfd": "frames_cfd",
                     "fx3d": "frames_fx3d"}
    if not _safe_name(pid) or mode not in video_subdirs:
        return jsonify({"error": "ungültig"}), 403
    base = os.path.join(PROJECTS_ROOT, pid) if pid and pid != "current" else _state.get("project_dir")
    if not base or not os.path.isdir(base):
        base = _state.get("project_dir")
    mp4 = os.path.join(base, video_subdirs[mode], "anim.mp4") if base else None
    if not mp4 or not os.path.exists(mp4):
        return jsonify({"error": "Kein Video für diesen Modus"}), 404
    return send_file(mp4, mimetype="video/mp4", as_attachment=True,
                     download_name=f"{pid}_{mode}.mp4")


# (Comparison report routes /compare/report und /compare/report/download liegen
# im Blueprint ``ema_report_routes.py``.)


# ── Variant sets (parameter studies) ─────────────────────────────────────────
# A variant set is a JSON file holding up to 10 analysis payloads, so the user
# can store a parameter study and batch-run / compare it.

VARIANTS_ROOT = os.path.join(PROJECTS_ROOT, "_variants")
os.makedirs(VARIANTS_ROOT, exist_ok=True)


@app.route("/variants/list")
def variants_list():
    sets = []
    for fn in sorted(os.listdir(VARIANTS_ROOT)):
        if not fn.endswith(".json"):
            continue
        path = os.path.join(VARIANTS_ROOT, fn)
        try:
            with open(path) as f:
                data = json.load(f)
            sets.append({"name": fn[:-5],
                         "label": data.get("name", fn[:-5]),
                         "created": data.get("created", ""),
                         "n_variants": len(data.get("variants", []))})
        except Exception:
            continue
    return jsonify({"sets": sets})


@app.route("/variants/save", methods=["POST"])
def variants_save():
    body = request.get_json(force=True) or {}
    name = str(body.get("name", "")).strip()
    if not name or not _safe_name(name):
        return jsonify({"error": "ungültiger Set-Name"}), 400
    vset = {
        "schema_version": 1,
        "kind": "ema_variant_set",
        "name": name,
        "created": body.get("created", ""),
        "variants": body.get("variants", [])[:10],
    }
    tmp = os.path.join(VARIANTS_ROOT, f".{name}.tmp")
    final = os.path.join(VARIANTS_ROOT, f"{name}.json")
    with open(tmp, "w") as f:
        json.dump(vset, f, indent=2, ensure_ascii=False)
    os.replace(tmp, final)
    return jsonify({"status": "saved", "name": name,
                    "n_variants": len(vset["variants"])})


@app.route("/variants/load/<name>")
def variants_load(name: str):
    if not _safe_name(name):
        return jsonify({"error": "ungültiger Set-Name"}), 403
    path = os.path.join(VARIANTS_ROOT, f"{name}.json")
    if not os.path.exists(path):
        return jsonify({"error": "Set nicht gefunden"}), 404
    with open(path) as f:
        return jsonify(json.load(f))


@app.route("/variants/delete/<name>", methods=["POST"])
def variants_delete(name: str):
    if not _safe_name(name):
        return jsonify({"error": "ungültiger Set-Name"}), 403
    path = os.path.join(VARIANTS_ROOT, f"{name}.json")
    if os.path.exists(path):
        os.remove(path)
    return jsonify({"status": "deleted"})


# ── Last-Sitzung (serverseitige Sicherung der Eingabe-Maske) ─────────────────
# Spiegelt das clientseitige localStorage-Autosave server-/geräteübergreifend: die
# zuletzt benutzte Formular-Konfiguration (ohne Einmal-CSV) liegt als EINE Datei,
# damit sie auch in einem anderen Browser/auf einem anderen Rechner wieder da ist.
SESSION_PATH = os.path.join(PROJECTS_ROOT, "_session", "last_session.json")
os.makedirs(os.path.dirname(SESSION_PATH), exist_ok=True)


@app.route("/session/save", methods=["POST", "OPTIONS"])
def session_save():
    if request.method == "OPTIONS":
        return "", 200
    body = request.get_json(force=True) or {}
    payload = body.get("payload")
    if not isinstance(payload, dict):
        return jsonify({"error": "kein payload"}), 400
    payload.pop("cycle_csv", None)            # Einmal-Upload nie persistieren
    rec = {"t": int(body.get("t") or (time.time() * 1000)), "payload": payload}
    tmp = SESSION_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(rec, f, ensure_ascii=False)
    os.replace(tmp, SESSION_PATH)
    return jsonify({"status": "saved", "t": rec["t"]})


@app.route("/session/load")
def session_load():
    if not os.path.exists(SESSION_PATH):
        return jsonify({})                    # noch keine Sitzung gesichert
    try:
        with open(SESSION_PATH) as f:
            return jsonify(json.load(f))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/session/clear", methods=["POST"])
def session_clear():
    if os.path.exists(SESSION_PATH):
        os.remove(SESSION_PATH)
    return jsonify({"status": "cleared"})


# ── Wissensbasis (RAG) — gemeinsame Basis, Kategorien "maschinen" / "doku" ───
@app.route("/rag/list")
def rag_list():
    import ema_rag
    return jsonify({"documents": ema_rag.list_documents(), "stats": ema_rag.stats()})


@app.route("/rag/add", methods=["POST", "OPTIONS"])
def rag_add():
    """Plain-text document. Body: {text, title, category}."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_rag
    d = request.get_json(force=True) or {}
    try:
        res = ema_rag.add_text(d.get("text", ""), d.get("title", ""),
                               d.get("category", "") or "allgemein")
        return jsonify({"status": "added", **res})
    except urllib.error.URLError:
        return jsonify({"error": "Ollama-Embeddings nicht erreichbar (localhost:11434)."}), 503
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.route("/rag/upload", methods=["POST"])
def rag_upload():
    """Multipart upload of ONE or MANY files (txt/md/csv/pdf) + form fields category,
    title. With several files the per-file `title` is ignored (filename is used)."""
    import ema_rag
    files = request.files.getlist("file")
    files = [f for f in files if f and f.filename]
    if not files:
        return jsonify({"error": "keine Datei"}), 400
    category = request.form.get("category", "") or "allgemein"
    title    = request.form.get("title", "")
    added, errors = [], []
    for f in files:
        t = title if len(files) == 1 else ""
        try:
            added.append(ema_rag.add_file(f.filename, f.read(), category, title=t or f.filename))
        except urllib.error.URLError:
            return jsonify({"error": "Ollama-Embeddings nicht erreichbar (localhost:11434)."}), 503
        except Exception as e:
            errors.append(f"{f.filename}: {e}")
    if not added:
        return jsonify({"error": "; ".join(errors) or "Upload fehlgeschlagen"}), 400
    # backward-compatible: single upload keeps the flat shape
    if len(files) == 1 and not errors:
        return jsonify({"status": "added", **added[0]})
    return jsonify({"status": "added", "n_added": len(added), "added": added,
                    "errors": errors})


@app.route("/rag/delete/<doc_id>", methods=["POST"])
def rag_delete(doc_id: str):
    import ema_rag
    return jsonify({"status": "deleted" if ema_rag.delete_document(doc_id) else "missing"})


@app.route("/rag/delete", methods=["POST", "OPTIONS"])
def rag_delete_many():
    """Bulk delete. Body: {ids:[…]}."""
    if request.method == "OPTIONS":
        return "", 200
    import ema_rag
    ids = (request.get_json(force=True) or {}).get("ids", [])
    return jsonify({"status": "deleted", "n_deleted": ema_rag.delete_documents(ids)})


def _project_rag_dir(pid: str) -> str:
    return os.path.join(PROJECTS_ROOT, pid, "rag")


def _sync_rag_inventory(pid: str) -> None:
    """Mirror the per-project RAG document list into the Projektakte. Soft."""
    try:
        import ema_rag, ema_projekt
        docs = ema_rag.list_documents(store_dir=_project_rag_dir(pid))
        ema_projekt.update(os.path.join(PROJECTS_ROOT, pid),
                           rag={"docs": docs})
    except Exception:
        pass


@app.route("/project/<pid>/rag", methods=["GET"])
def project_rag_list(pid: str):
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    import ema_rag
    store = _project_rag_dir(pid)
    return jsonify({"documents": ema_rag.list_documents(store_dir=store),
                    "stats": ema_rag.stats(store_dir=store)})


@app.route("/project/<pid>/rag/add", methods=["POST", "OPTIONS"])
def project_rag_add(pid: str):
    """Per-Projekt-Wissensbasis: Text ODER Datei-Upload in <projekt>/rag.
    JSON {text,title,category} oder multipart (file)."""
    if request.method == "OPTIONS":
        return "", 200
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_rag
    store = _project_rag_dir(pid)
    try:
        files = [f for f in request.files.getlist("file") if f and f.filename]
        if files:
            added = []
            for f in files:
                added.append(ema_rag.add_file(f.filename, f.read(),
                             request.form.get("category", "") or "projekt",
                             title=f.filename, store_dir=store))
            _sync_rag_inventory(pid)
            return jsonify({"status": "added", "n_added": len(added), "added": added})
        d = request.get_json(silent=True) or {}
        res = ema_rag.add_text(d.get("text", ""), d.get("title", ""),
                               d.get("category", "") or "projekt", store_dir=store)
        _sync_rag_inventory(pid)
        return jsonify({"status": "added", **res})
    except urllib.error.URLError:
        return jsonify({"error": "Ollama-Embeddings nicht erreichbar (localhost:11434)."}), 503
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.route("/project/<pid>/rag/<doc_id>/delete", methods=["POST"])
def project_rag_delete(pid: str, doc_id: str):
    if not _safe_name(pid) or not _safe_name(doc_id):
        return jsonify({"error": "ungültiger Name"}), 403
    import ema_rag
    ok = ema_rag.delete_document(doc_id, store_dir=_project_rag_dir(pid))
    _sync_rag_inventory(pid)
    return jsonify({"status": "deleted" if ok else "missing"})


@app.route("/project/<pid>/attachments", methods=["GET", "POST"])
def project_attachments(pid: str):
    """Anhänge-Ordner <projekt>/attachments. GET → Liste. POST (multipart file) legt
    Dateien ab UND speist sie automatisch in die Projekt-RAG (txt/md/csv/pdf)."""
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    proj = os.path.join(PROJECTS_ROOT, pid)
    if not os.path.isdir(proj):
        return jsonify({"error": "Projekt nicht gefunden"}), 404
    import ema_projekt
    adir = os.path.join(proj, "attachments")
    if request.method == "GET":
        return jsonify({"attachments": ema_projekt.scan_attachments(proj)})

    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        return jsonify({"error": "keine Datei"}), 400
    os.makedirs(adir, exist_ok=True)
    import ema_rag
    saved, rag_added = [], 0
    for f in files:
        name = os.path.basename(f.filename)
        if not _safe_name(name):
            continue
        raw = f.read()
        with open(os.path.join(adir, name), "wb") as out:
            out.write(raw)
        saved.append(name)
        # automatisch in die Projekt-RAG (best effort, Textformate)
        if os.path.splitext(name)[1].lower() in (".txt", ".md", ".csv", ".pdf"):
            try:
                ema_rag.add_file(name, raw, "anhang", title=name,
                                 store_dir=_project_rag_dir(pid))
                rag_added += 1
            except Exception:
                pass
    ema_projekt.update(proj, attachments=ema_projekt.scan_attachments(proj))
    if rag_added:
        _sync_rag_inventory(pid)
    return jsonify({"status": "saved", "saved": saved, "rag_added": rag_added,
                    "attachments": ema_projekt.scan_attachments(proj)})


@app.route("/rag/search")
def rag_search():
    """Debug/preview retrieval: ?q=…&category=…&k=…"""
    import ema_rag
    q = request.args.get("q", "")
    cat = request.args.get("category") or None
    k = int(request.args.get("k", 5))
    if not q:
        return jsonify({"error": "q fehlt"}), 400
    try:
        return jsonify({"hits": ema_rag.search(q, category=cat, k=k)})
    except urllib.error.URLError:
        return jsonify({"error": "Ollama-Embeddings nicht erreichbar."}), 503
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── Parameter table schema (für den Spalten-Editor „Parameter-Tabelle") ──────
# Liefert den kuratierten Parametersatz (Labels/Ranges/Enums) aus ema_text2ema.SCHEMA,
# angereichert um lesbare Enum-Labels aus den Material-/Topologie-Tabellen, damit
# das Frontend die Tabelle aufbauen und Dropdown-Zellen befüllen kann.

def _art_optionen():
    """Auswahlliste der Maschinenarten mit ihrem WIRKLICHEN Ausbaustand.

    Der Zusatz hinter dem Namen wird aus ``Art.stufen`` gebildet: was getragen
    ist, steht da, und was nicht, fehlt. Eine Art, die gar nichts traegt, sagt
    das ausdruecklich -- die Liste soll nicht zu einer Wahl einladen, die der
    Lauf danach abweist.
    """
    import ema_maschinenart as MA
    aus = []
    for c, a in MA.ARTEN.items():
        if not a.stufen:
            aus.append({"value": c, "label": a.label + " — noch nicht getragen"})
            continue
        zusatz = ("" if len(a.stufen) == len(MA.STUFEN)
                  else " — getragen: " + ", ".join(a.stufen))
        # Der Hinweis auf den Feldweg haengt am WEG, nicht an der Vollstaendigkeit.
        # Bis zum 18.09.2026 stand er im `else`-Zweig: sobald die ASM mit dem CAD
        # alle vier Stufen trug, fiel er weg -- ausgerechnet fuer die eine Art,
        # bei der er noetig ist. Sie traegt „feld" und „em3d", geht dort aber
        # ueber Elmers harmonischen Loeser (``feld2d``/``feld3d``) und wird von
        # `_gate_maschinenart` auf dem Pipelineweg weiterhin abgewiesen. „Traegt
        # die Stufe" und „geht DIESEN Weg" sind zwei Fragen, und die Auswahlliste
        # muss die zweite beantworten -- sie soll nicht zu einer Wahl einladen,
        # die der Lauf danach abweist.
        wege = []
        if a.feldweg != "fdm" and "feld" in a.stufen:
            wege.append("Feld nur ueber "
                        + MA.FELDWEG_WERKZEUG.get(a.feldweg, a.feldweg))
        _e3 = MA.EM3D_WEG.get(c, "elmer3d_stat")
        if _e3 != "elmer3d_stat" and "em3d" in a.stufen:
            wege.append("3-D nur ueber "
                        + MA.EM3D_WERKZEUG.get(_e3, _e3))
        if wege:
            zusatz += " (" + ", ".join(wege) + ")"
        aus.append({"value": c, "label": a.label + zusatz})
    return aus


@app.route("/param_schema")
def param_schema():
    import ema_text2ema as T2E
    from ema_pipeline import LAMINATES, HAIRPIN_MATS, MAGNETS
    try:
        import ema_report as R
        topo_labels = R.TOPOLOGY_LABELS
    except Exception:
        topo_labels = {}
    cool_labels = {"natural": "Selbstkühlung", "forced": "Zwangsluft",
                   "water": "Wasserkühlung", "oil": "Ölkühlung"}

    def _opts(keys, table=None, labelmap=None):
        out = []
        for k in keys:
            if table is not None and k in table:
                out.append({"value": k, "label": table[k].get("label", k)})
            elif labelmap is not None:
                out.append({"value": k, "label": labelmap.get(k, k)})
            else:
                out.append({"value": k, "label": k})
        return out

    orient_labels = {"transverse": "Lange Seite N/S (quer magnetisiert)",
                     "longitudinal": "Kurze Seite N/S (längs, 90° gedreht)"}
    pocket_labels = {"position": "Position (Radius) + Länge",
                     "diameter": "Durchmesser (Außen-Ø / Innen-Ø) + Winkel — nur V",
                     "wand": "Wände (Rand 1,3 / d-Achse 1,5 mm) — Lage abgeleitet"}
    enum_opts = {
        "magShape":    _opts(getattr(T2E, "_SHAPE", []), labelmap=topo_labels),
        "rotor_lam":   _opts(getattr(T2E, "_LAM", []),  table=LAMINATES),
        "stator_lam":  _opts(getattr(T2E, "_LAM", []),  table=LAMINATES),
        "hairpin_mat": _opts(getattr(T2E, "_HAIR", []), table=HAIRPIN_MATS),
        # Die uebrigen Wicklungswerkstoffe aus DERSELBEN Tabelle -- sonst
        # stuenden dort die nackten Schluessel, waehrend jede andere
        # Aufzaehlung eine lesbare Beschriftung hat.
        "barMat":       _opts(getattr(T2E, "_KAEFIG", []), table=HAIRPIN_MATS),
        "rotorWireMat": _opts(getattr(T2E, "_HAIR", []), table=HAIRPIN_MATS),
        "fieldMat":     _opts(getattr(T2E, "_HAIR", []), table=HAIRPIN_MATS),
        "erregerSpuleForm": _opts(["rechteck", "kegel"], labelmap={
            "rechteck": "Rechteckspule (Kern durchgehend gleich breit)",
            "kegel": "Kegelig gewickelt (Pol zur Jochseite breiter)"}),
        "armatureMat":  _opts(getattr(T2E, "_HAIR", []), table=HAIRPIN_MATS),
        "daempferMat":  _opts(getattr(T2E, "_KAEFIG", []), table=HAIRPIN_MATS),
        # Die uebrigen art-spezifischen Auswahlen. Nackte Codes in einer
        # Auswahlliste sind fuer den, der davorsitzt, keine Auskunft -- und
        # `kaefig`/`schleifring` oder `schleife`/`welle` sagen ohne ihren
        # Unterschied gar nichts.
        "rotorType":    _opts(["kaefig", "schleifring"], labelmap={
            "kaefig": "Kaefiglaeufer (Kurzschlusslaeufer)",
            "schleifring": "Schleifringlaeufer (gewickelt, Anlasswiderstand)"}),
        "armatureWinding": _opts(["schleife", "welle"], labelmap={
            "schleife": "Schleifenwicklung (a = p, viel Strom)",
            "welle": "Wellenwicklung (a = 1, hohe Spannung)"}),
        "polBefestigung": _opts(
            list(__import__("ema_schenkelpol").BEFESTIGUNGEN), labelmap={
                "schwalbenschwanz": "Schwalbenschwanz (Polfuss eingeschoben)",
                "bolzen": "verschraubt (Bolzen durch den Polfuss)"}),
        "daempferkaefig": _opts(["nein", "ja"], labelmap={
            "nein": "ohne Daempferkaefig",
            "ja": "mit Daempferkaefig (Staebe im Polschuh)"}),
        "magnet":      _opts(getattr(T2E, "_MAG", []),  table=MAGNETS),
        "cooling":     _opts(getattr(T2E, "_COOL", []), labelmap=cool_labels),
        "magOrient":   _opts(getattr(T2E, "_ORIENT", []), labelmap=orient_labels),
        "pocketMode":  _opts(getattr(T2E, "_POCKET", []), labelmap=pocket_labels),
        # Wicklungsart und Bauform standen als nackte Codes in der Auswahl,
        # waehrend jede andere Aufzaehlung eine lesbare Beschriftung hat. Beide
        # fuehren ihre Beschriftung selbst -- ema_wicklung.ART_LABEL und
        # ema_radien.LABEL -- also wird sie von dort genommen und nicht hier
        # ein zweites Mal geschrieben.
        "windingType": _opts(list(__import__("ema_wicklung").ARTEN),
                             labelmap=__import__("ema_wicklung").ART_LABEL),
        "rotorPosition": _opts(list(__import__("ema_radien").BAUFORMEN),
                               labelmap=__import__("ema_radien").LABEL),
        # Die Beschriftung kommt aus ``ema_maschinenart`` selbst und nennt gleich,
        # wie weit eine Art getragen ist -- die Auswahlliste soll nicht zu einer
        # Wahl einladen, die der Lauf danach abweist.
        #
        # Sie wird aus der Stufenliste GEBILDET und nicht aus deren Laenge
        # geraten. Die frueheren drei Faelle („genau analytisch" / „alle vier" /
        # sonst „noch nicht getragen") liessen die ASM durchfallen, sobald sie
        # eine zweite Stufe bekam: sie traegt analytisch UND Feld und stand
        # trotzdem als „noch nicht getragen" da. Genau die Art Etikett, das
        # nicht widerspricht und falsch ist.
        "machineType": _art_optionen(),
        # Der Rechensatz der Festigkeit waehlt die PHYSIK, nicht die Guete:
        # verschmiert gegen Mehrkoerper unterscheidet sich am Tor um Faktor
        # 1,9. Nackte Codes sagen das nicht, und diese Beschriftung liest der
        # Agent ueber ``/param_schema`` genauso wie der Mensch im Formular.
        "struct_solver": _opts(list(T2E.STRUKTUR_LOESER), labelmap={
            "freecad": "FreeCAD + CalculiX, nur Rotoreisen (Magnetlast verschmiert)",
            "ccx": "eigener Satz, Polsektor, CalculiX",
            "z88": "eigener Satz, Vollrotor, Z88Aurora",
            "aster": "eigener Satz, Vollrotor, Code Aster",
            "beide": "eigener Satz, Vollrotor, CalculiX und Z88",
            "alle": "eigener Satz, Vollrotor, alle drei Loeser",
            "kontakt": "MEHRKOERPER raeumlich: Blech UND Magnete, Kontakt an "
                       "Anlageflaechen (Minuten)",
            "kontakt_eben": "MEHRKOERPER eben: ein Querschnitt, Dicke = "
                            "Paketlaenge (Sekunden, loest die Anlagen auf)"}),
    }
    # geom vs. obere Ebene kommt aus dem Schema selbst (``spec["geom"]``). Frueher stand
    # die Menge hier ein zweites Mal von Hand — ein neuer Schluessel war dann im Schema
    # bekannt und beim Payload-Bau unbekannt und landete still auf der falschen Ebene.
    params = []
    for key, spec in T2E.SCHEMA.items():
        p = {"key": key, "desc": spec.get("desc", key),
             "kind": spec.get("kind", "num"),
             "in_geom": bool(spec.get("geom")),
             "adv": bool(spec.get("adv"))}
        if spec.get("kind") == "num":
            p.update({"lo": spec.get("lo"), "hi": spec.get("hi"),
                      "def": spec.get("def"), "int": bool(spec.get("int"))})
        elif spec.get("kind") == "bool":
            p["def"] = bool(spec.get("def"))
        else:
            p["options"] = enum_opts.get(key, _opts(spec.get("opts", [])))
            p["def"] = spec.get("def")
        params.append(p)
    return jsonify({"params": params})


# ── Bewertung „gut/schlecht" + fortlaufendes Trainingsfile ───────────────────

@app.route("/project/<pid>/rating", methods=["GET", "POST"])
def project_rating(pid: str):
    if not _safe_name(pid):
        return jsonify({"error": "ungültiger Projektname"}), 403
    import ema_training
    if request.method == "GET":
        rec = ema_training.get_record(pid)
        if rec is None:
            return jsonify({"label": None, "comment": "", "exists": False})
        # Heuristik-Vorschlag mitliefern (Frontend zeigt ihn, wenn unbewertet)
        proj = os.path.join(PROJECTS_ROOT, pid)
        results, meta = {}, {}
        try:
            with open(os.path.join(proj, "results.json")) as f: results = json.load(f)
            with open(os.path.join(proj, "meta.json")) as f: meta = json.load(f)
        except Exception:
            pass
        return jsonify({"label": rec.get("label"), "comment": rec.get("comment", ""),
                        "exists": True, "label_source": rec.get("label_source"),
                        "auto_label": rec.get("auto_label"),
                        "design_source": rec.get("design_source"),
                        "auto": ema_training.auto_label(results, meta)})

    body = request.get_json(silent=True) or {}
    label = body.get("label")            # "gut" | "schlecht" | null
    comment = str(body.get("comment", ""))
    if label not in ("gut", "schlecht", None):
        return jsonify({"error": "label muss 'gut', 'schlecht' oder null sein"}), 400
    rec = ema_training.set_label(pid, label, comment)
    if rec is None:
        # Zeile fehlt (z.B. Altprojekt) → aus den gespeicherten Dateien neu anlegen
        proj = os.path.join(PROJECTS_ROOT, pid)
        try:
            with open(os.path.join(proj, "results.json")) as f: results = json.load(f)
            with open(os.path.join(proj, "meta.json")) as f: meta = json.load(f)
            rec = ema_training.upsert(pid, meta, results, label=label,
                                      comment=comment, project_dir=proj)
        except Exception as e:
            return jsonify({"error": f"Projektdaten nicht ladbar: {e}"}), 404
    # Projektakte: Bewertung als Evolutionsstufe + Status 'bewertet'. Soft.
    try:
        import ema_projekt
        proj = os.path.join(PROJECTS_ROOT, pid)
        ema_projekt.append_evolution(proj, {
            "action": "rating", "note": comment,
            "ref": label, "key_metrics": {}})
        if label is not None:
            ema_projekt.update(proj, status="bewertet")
    except Exception:
        pass
    return jsonify({"status": "saved", "label": rec.get("label"),
                    "comment": rec.get("comment", "")})


@app.route("/training/design_rejected", methods=["POST"])
def training_design_rejected():
    """Schreibt eine vom Nutzer mit 👎 bewertete (NICHT gerechnete) KI-Variante als
    „schlecht" ins Trainingsfile. Body = {payload, metrics, project_name?}: payload ist
    der volle `_dsnBuildPayload()`-Body (Geometrie/Material/Brief), metrics die schnellen
    FreeCAD/FEM-freien Kennwerte aus der Vorab-Bewertung. Es wird nichts gerechnet."""
    import ema_training, datetime, random
    body = request.get_json(force=True) or {}
    payload = body.get("payload") or {}
    m = body.get("metrics") or {}
    meta = {
        "design_source": "ki",
        "design_brief":  payload.get("design_brief", ""),
        "payload":       payload,
        "materials": {"rotor": payload.get("rotor_lam"), "stator": payload.get("stator_lam"),
                      "hairpin": payload.get("hairpin_mat"), "magnet": payload.get("magnet")},
        "rpm_range":     f"{payload.get('rpm_from')}–{payload.get('rpm_to')} U/min",
        "cooling":       payload.get("cooling"),
        "T_ambient":     payload.get("T_ambient"),
        "label":         body.get("project_name") or "KI-Variante (abgelehnt)",
    }
    # Schnell-Kennwerte (_eval_geom) → summary-Schema fürs Trainingsfile
    summary = {
        "B_gap_T":      m.get("B_gap"),       "Kt_Nm_per_A":  m.get("Kt"),
        "T_maxwell_Nm": m.get("T_maxwell"),   "max_safe_rpm": m.get("max_safe_rpm"),
        "mass_g":       m.get("mass_g"),      "P_total_W":    m.get("P_total"),
        "T_winding_C":  m.get("T_winding"),   "T_magnet_C":   m.get("T_magnet"),
        "cooling":      payload.get("cooling"),
    }
    results = {"summary": {k: v for k, v in summary.items() if v is not None}}
    pid = "ki_abgelehnt_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f") \
          + f"_{random.randint(100, 999)}"
    rec = ema_training.upsert(pid, meta, results, label="schlecht",
                              comment="Vom Nutzer mit 👎 verworfen (nicht gerechnet).")
    return jsonify({"status": "ok", "project_id": pid, "label": rec.get("label")})


@app.route("/training/stats")
def training_stats():
    import ema_training
    return jsonify(ema_training.stats())


@app.route("/training/download")
def training_download():
    import ema_training
    if not os.path.exists(ema_training.SFT_FILE):
        return jsonify({"error": "Noch keine Trainingsdaten vorhanden"}), 404
    return send_file(ema_training.SFT_FILE, as_attachment=True,
                     download_name="ema_dataset_sft.jsonl",
                     mimetype="application/x-ndjson")


@app.route("/training/vlm/export", methods=["POST"])
def training_vlm_export():
    """Regeneriert das VLM-Manifest aus den SFT-Records und liefert die Statistik."""
    import ema_training
    n = ema_training.export_vlm()
    return jsonify({"status": "ok", "n_vlm": n, **ema_training.stats()})


@app.route("/training/vlm/download")
def training_vlm_download():
    import ema_training
    if not os.path.exists(ema_training.VLM_FILE):
        return jsonify({"error": "Noch kein VLM-Manifest vorhanden"}), 404
    return send_file(ema_training.VLM_FILE, as_attachment=True,
                     download_name="ema_dataset_vlm.jsonl",
                     mimetype="application/x-ndjson")


# ── KI-Training (Physik-Surrogat, physics_surrogate/) — nur Lesezugriff ───────
# Der Orchestrator startet hier NICHTS: das Training läuft in einer eigenen venv
# (Torch/CUDA) und einem eigenen Dienst auf :5300. Diese Routen zeigen nur, was auf
# Platte liegt, plus den Zustand des Dienstes. Fehlt das Subprojekt, ist das kein
# Fehler — der Tab bleibt dann sauber leer (wie /em3d ohne Elmer).


@app.route("/ki_training/runs")
def ki_training_runs():
    import ema_ki_training as kt
    if not kt.available():
        return jsonify({"available": False, "runs": [], "service": kt.service_status(),
                        "dir": kt.SURROGATE_DIR})
    return jsonify({"available": True, "runs": kt.list_runs(),
                    "service": kt.service_status(), "gates": kt.GATES,
                    "dir": kt.SURROGATE_DIR})


@app.route("/ki_training/chart")
def ki_training_chart():
    """Vergleichs-Kurven der gewählten Läufe. ``?runs=a,b&x=epoch|progress`` —
    `progress` normiert auf den Anteil des Kosinus-Zeitplans (der einzig zulässige
    Vergleich zwischen Läufen verschiedener Gesamtlänge, s. ema_ki_training)."""
    import ema_ki_training as kt
    if not kt.available():
        return jsonify({"error": "physics_surrogate/checkpoints nicht gefunden"}), 404
    names = [n for n in (request.args.get("runs", "").split(",")) if n and _safe_name(n)]
    x     = "progress" if request.args.get("x") == "progress" else "epoch"
    try:
        return jsonify({"chart_b64": kt.chart(names, x=x)})
    except Exception as e:
        return jsonify({"error": str(e)[:300]}), 500


@app.route("/ki_training/log/<name>")
def ki_training_log(name: str):
    import ema_ki_training as kt
    if not _safe_name(name):
        return jsonify({"error": "ungültiger Laufname"}), 403
    return jsonify({"log": kt.log_tail(name)})


# ── Lernprogramm (Erfahrungsdatenbank, ema_lernprogramm) ─────────────────────
# Ein Knopf im KI-Training-Reiter: „mach mal eine Stunde" mit einem Viertel fuer die
# Auswertung. Analytisch, kein Loeser -- belegt also weder FreeCAD noch die FDM und
# blockiert keinen anderen Lauf. EIN Lernlauf zur Zeit (die Belege sind eine Datei).
_lern_state = {"status": "idle", "log": [], "fortschritt": None, "ergebnis": None,
               "fehler": None, "abbrechen": False}


@app.route("/lernprogramm", methods=["POST"])
def lernprogramm_start():
    import ema_lernprogramm as LP
    if _lern_state["status"] == "running":
        return jsonify({"error": "Ein Lernlauf laeuft schon."}), 409
    d = request.get_json(silent=True) or {}
    try:
        minuten = float(d.get("minuten", 60))
        anteil = float(d.get("auswertung", 25)) / 100.0
    except (TypeError, ValueError):
        return jsonify({"error": "minuten/auswertung muessen Zahlen sein"}), 400
    if not (0.5 <= minuten <= 24 * 60) or not (0.0 <= anteil < 0.9):
        return jsonify({"error": "minuten 0,5 … 1440, auswertung 0 … 89 %"}), 400
    kombinieren = bool(d.get("kombinieren", True))
    bereich = str(d.get("bereich") or "bauformen")
    if bereich not in LP.BEREICHE:
        return jsonify({"error": f"Bereich {bereich!r} unbekannt"}), 400
    _lern_state.update(status="running", log=[], fortschritt=None, ergebnis=None,
                       fehler=None, abbrechen=False, start=time.time(),
                       minuten=minuten, auswertung=anteil)

    def log(t):
        _lern_state["log"] = (_lern_state["log"] + [t])[-200:]

    def lauf():
        try:
            r = LP.lauf(minuten=minuten, auswertung_anteil=anteil, log=log,
                        kombinieren=kombinieren, deuten_mit_qwen=bool(d.get("qwen", True)),
                        bereich=bereich,
                        abbrechen=lambda: _lern_state["abbrechen"],
                        fortschritt=lambda f: _lern_state.update(fortschritt=f))
            _lern_state["ergebnis"] = {"marke": r["marke"], "ordner": r["ordner"], "ende": r["ende"],
                                       "gueltig": r["gueltig"], "mit_symptom": r["mit_symptom"],
                                       "deutungszeit_min": r.get("deutungszeit_min"),
                                       "vorschlag": r.get("vorschlag"), "bereich": r.get("bereich"),
                                       "erkenntnisse": r["erkenntnisse"],
                                       "deutung": r.get("deutung")}
            _lern_state["status"] = "done"
        except Exception as e:                                       # noqa: BLE001
            _lern_state.update(status="error", fehler=f"{type(e).__name__}: {e}"[:400])
    threading.Thread(target=lauf, daemon=True).start()
    return jsonify({"ok": True}), 202


@app.route("/lernprogramm/status")
def lernprogramm_status():
    st = {k: v for k, v in _lern_state.items() if k != "abbrechen"}
    if st.get("start"):
        st["sekunden"] = round(time.time() - st["start"], 1)
    return jsonify(st)


@app.route("/lernprogramm/abbrechen", methods=["POST"])
def lernprogramm_abbrechen():
    _lern_state["abbrechen"] = True
    return jsonify({"ok": True})


@app.route("/lernprogramm/frage")
def lernprogramm_frage():
    """„Was soll ich heute lernen?" -- die Bereiche und der gespeicherte Vorschlag."""
    import ema_lernprogramm as LP
    return jsonify({"bereiche": LP.BEREICHE, "vorschlag": LP.naechster_vorschlag()})


@app.route("/lernprogramm/laeufe")
def lernprogramm_laeufe():
    import ema_lernprogramm as LP
    return jsonify({"laeufe": LP.laeufe()[:30]})


@app.route("/lernprogramm/bericht/<marke>")
def lernprogramm_bericht(marke: str):
    import ema_lernprogramm as LP
    if not _safe_name(marke):
        return jsonify({"error": "ungueltige Marke"}), 403
    pfad = os.path.join(LP.ABLAGE, marke, "bericht.md")
    if not os.path.isfile(pfad):
        return jsonify({"error": "kein Bericht"}), 404
    with open(pfad, encoding="utf-8") as fh:
        text = fh.read()
    deutung = os.path.join(LP.ABLAGE, marke, "deutung_qwen.md")
    if os.path.isfile(deutung):
        with open(deutung, encoding="utf-8") as fh:
            text += "\n\n" + fh.read()
    return jsonify({"marke": marke, "pfad": pfad, "text": text})


# ── Job-Warteschlange (persistente Server-Jobs, s. ema_jobs) ──────────────────
# Jobs laufen server-seitig weiter, wenn der Browser geschlossen wird; Job-Reihen
# (Varianten/Param-Tabelle/KI-Entwürfe) werden hier statt in Client-JS-Schleifen
# abgearbeitet. Die Executors laufen SYNCHRON im ema_jobs-Worker und schreiben in
# dieselben Modul-State-Dicts wie die Direkt-Routen → die Tab-UIs zeigen weiter
# Live-Fortschritt und die 409-Guards der Routen greifen automatisch.
import ema_jobs


def _exec_analyse(payload):
    _state.update({"status": "running", "progress": 0, "log": [], "results": None})
    for _b in _frames.values():
        _b.clear()
    _run(payload)
    ok = _state["status"] == "done"
    return {"status": "fertig" if ok else "fehler",
            "project_id": _state.get("project_id"),
            "error": None if ok else (_state["log"][-1] if _state["log"] else "Fehler")}


def _em3d_job_outcome(proj_id, payload=None):
    st = _em3d_state["status"]
    status = {"done": "fertig", "aborted": "abgebrochen"}.get(st, "fehler")
    res = _em3d_state.get("result") or {}
    # Job-Lauf AUTOMATISCH im Projekt-Store ablegen, sobald ein Ergebnis vorliegt (auch bei
    # „aborted" mit Teilergebnis) — sonst lässt sich eine als Job gerechnete 3D-Berechnung
    # später NICHT im 3D-Feld-Tab aufrufen (Direktläufe müssen weiter manuell gespeichert
    # werden, ein Job aber schließt den Browser → das Ergebnis wäre sonst nur flüchtig).
    saved_id = None
    if res and status in ("fertig", "abgebrochen"):
        title = (payload or {}).get("_job_title") or "3D-Feld-Job"
        try:
            saved_id, serr = _em3d_store_run(res, title, _em3d_job_config(payload, res))
            if saved_id:
                _em3d_state["log"].append("💾 Job-Lauf gespeichert (%s) → Tab ① »Gespeicherte 3D-Läufe«" % saved_id)
        except Exception as e:
            _em3d_state["log"].append("⚠ Auto-Speichern des 3D-Job-Laufs fehlgeschlagen: %s" % e)
    return {"status": status, "project_id": res.get("project_id") or proj_id,
            "error": _em3d_state.get("error"), "saved_id": saved_id}


def _em3d_job_config(payload, res):
    """Schlanke Config zum Wiederherstellen der 3D-Feld-Formularfelder aus einem Job-Lauf
    (spiegelt die Client-``_e3BuildConfig``-Schlüssel, die ``_e3ApplyConfig`` liest)."""
    p = payload or {}
    return {"skew_deg": p.get("skew_deg"), "coil_currents": p.get("coil_currents"),
            "hex_mesh": p.get("hex_mesh"), "sweep": p.get("sweep"),
            "detail_index": p.get("detail_index"),
            "geom_payload": {k: p.get(k) for k in ("geom", "axial_len", "rpm", "load_nm",
                                                   "excitation") if p.get(k) is not None}}


def _exec_em3d(payload):
    import elmer_runner
    if not elmer_runner.ELMER_OK:
        return {"status": "fehler", "error": elmer_runner.INSTALL_HINT}
    proj_dir, proj_id = _em3d_setup(payload)
    _em3d_body(payload, proj_dir, proj_id)
    return _em3d_job_outcome(proj_id, payload)


def _exec_em3d_sweep(payload):
    import elmer_runner
    if not elmer_runner.ELMER_OK:
        return {"status": "fehler", "error": elmer_runner.INSTALL_HINT}
    if not (payload.get("sweep") or []):
        return {"status": "fehler", "error": "Kein Betriebspunkt im Drehzahlband (sweep ist leer)"}
    proj_dir, proj_id = _em3d_setup(payload)
    _em3d_sweep_body(payload, proj_dir, proj_id)
    return _em3d_job_outcome(proj_id, payload)


def _exec_oilspray(payload):
    import blender_runner
    if not blender_runner.BLENDER_OK:
        return {"status": "fehler", "error": blender_runner.INSTALL_HINT}
    proj_dir, proj_id = _oil_setup(payload)
    _oil_body(payload, proj_dir, proj_id)
    st = _oil_state["status"]
    status = {"done": "fertig", "aborted": "abgebrochen"}.get(st, "fehler")
    return {"status": status, "project_id": proj_id, "error": _oil_state.get("error")}


def _exec_param_study(payload):
    """Job-Executor der Parameterstudie (Tab ④ Berechnung). Payload = derselbe Body wie
    ``POST /param_study`` ({payload, param, lo, hi, steps, rpm, field_frames, field_N})."""
    if not (payload.get("payload") and payload.get("param")):
        return {"status": "fehler", "error": "Parameterstudie-Job unvollständig (payload/param fehlt)"}
    _study_state.update({"status": "running", "progress": 0, "log": [],
                         "result": None, "error": None,
                         "payload": payload.get("payload")})
    _param_study_body(payload)
    ok = _study_state["status"] == "done"
    return {"status": "fertig" if ok else "fehler", "project_id": None,
            "error": None if ok else _study_state.get("error")}


def _exec_optimize(payload):
    """Job-Executor der Zielwertoptimierung (Tab ④ Berechnung). Payload = derselbe Spec wie
    ``POST /optimize`` ({base_payload, objective, constraints, free, iterations, batch})."""
    if not (payload.get("free") and payload.get("objective")):
        return {"status": "fehler", "error": "Optimierungs-Job unvollständig (free/objective fehlt)"}
    _opt_state.update({"status": "running", "progress": 0, "log": [],
                       "result": None, "error": None})
    _optimize_body(payload)
    ok = _opt_state["status"] == "done"
    return {"status": "fertig" if ok else "fehler", "project_id": None,
            "error": None if ok else _opt_state.get("error")}


def _jobs_abort_em3d():
    import elmer_runner
    _em3d_abort["v"] = True
    elmer_runner.abort_current()


def _exec_cfd(payload):
    import openfoam_runner
    if not openfoam_runner.OPENFOAM_OK:
        return {"status": "fehler", "error": openfoam_runner.INSTALL_HINT}
    proj_dir, proj_id = _cfd_setup(payload)
    _cfd_body(payload, proj_dir, proj_id)
    st = _cfd_state["status"]
    status = {"done": "fertig", "aborted": "abgebrochen"}.get(st, "fehler")
    return {"status": status, "project_id": proj_id, "error": _cfd_state.get("error")}


def _jobs_abort_cfd():
    import openfoam_runner
    _cfd_abort["v"] = True
    openfoam_runner.abort_current()


def _exec_fluidx3d(payload):
    import fluidx3d_runner
    if not fluidx3d_runner.FLUIDX3D_OK:
        return {"status": "fehler", "error": fluidx3d_runner.INSTALL_HINT}
    proj_dir, proj_id = _fx3d_setup(payload)
    _fx3d_body(payload, proj_dir, proj_id)
    st = _fx3d_state["status"]
    status = {"done": "fertig", "aborted": "abgebrochen"}.get(st, "fehler")
    return {"status": status, "project_id": proj_id, "error": _fx3d_state.get("error")}


def _jobs_abort_fx3d():
    import fluidx3d_runner
    _fx3d_abort["v"] = True
    fluidx3d_runner.abort_current()


def _jobs_abort_oil():
    import blender_runner
    _oil_abort["v"] = True
    blender_runner.abort_current()


# type → State-Dict des laufenden Jobs (für die Live-Anreicherung in GET /jobs)
_JOB_STATES = {"analyse": _state, "em3d": _em3d_state,
               "em3d_sweep": _em3d_state, "oilspray": _oil_state,
               "fluidx3d": _fx3d_state,
               "param_study": _study_state, "optimize": _opt_state,
               "cfd": _cfd_state}


@app.route("/jobs")
def jobs_list():
    out = ema_jobs.list_jobs()
    for j in out["jobs"]:
        if j.get("status") == "läuft":
            st = _JOB_STATES.get(j.get("type"))
            if st:
                j["progress"] = st.get("progress", 0)
                lg = st.get("log") or []
                j["log_line"] = lg[-1] if lg else ""
    return jsonify(out)


@app.route("/jobs/add", methods=["POST", "OPTIONS"])
def jobs_add():
    """Reiht Jobs ein: Body {jobs:[{type,title,payload}]} — type ∈ registrierte
    Executors (analyse/em3d/em3d_sweep/oilspray)."""
    if request.method == "OPTIONS":
        return "", 200
    data = request.get_json(force=True) or {}
    try:
        ids = ema_jobs.add_jobs(data.get("jobs") or [])
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"status": "queued", "ids": ids, "n": len(ids)}), 202


@app.route("/jobs/<jid>/cancel", methods=["POST", "OPTIONS"])
def jobs_cancel(jid):
    if request.method == "OPTIONS":
        return "", 200
    try:
        r = ema_jobs.cancel(jid)
    except KeyError:
        return jsonify({"error": "Job nicht gefunden"}), 404
    except ValueError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify({"status": r})


@app.route("/jobs/clear_done", methods=["POST", "OPTIONS"])
def jobs_clear_done():
    if request.method == "OPTIONS":
        return "", 200
    return jsonify({"status": "ok", "removed": ema_jobs.clear_finished()})


@app.route("/jobs/entscheiden", methods=["POST", "OPTIONS"])
def jobs_entscheiden():
    """Den Halt nach einem Serverstart aufloesen: {was: 'weiter'|'verwerfen'}."""
    if request.method == "OPTIONS":
        return "", 200
    data = request.get_json(force=True) or {}
    try:
        return jsonify(ema_jobs.entscheiden(str(data.get("was", ""))))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/jobs/<jid>/vorziehen", methods=["POST", "OPTIONS"])
def jobs_vorziehen(jid):
    """Einen wartenden Auftrag an den Anfang stellen — die dritte Antwort neben
    'weiter' und 'verwerfen': erst das hier."""
    if request.method == "OPTIONS":
        return "", 200
    r = ema_jobs.vorziehen(jid)
    return jsonify(r), (200 if r.get("ok") else 400)


@app.route("/jobs/<jid>/wiederholen", methods=["POST", "OPTIONS"])
def jobs_wiederholen(jid):
    """Einen abgebrochenen Auftrag erneut einreihen (faengt von vorn an)."""
    if request.method == "OPTIONS":
        return "", 200
    r = ema_jobs.wiederholen(jid)
    return jsonify(r), (200 if r.get("ok") else 400)


@app.route("/jobs/config", methods=["POST", "OPTIONS"])
def jobs_config():
    if request.method == "OPTIONS":
        return "", 200
    data = request.get_json(force=True) or {}
    paused = ema_jobs.set_paused(bool(data.get("paused")))
    return jsonify({"status": "ok", "paused": paused})


ema_jobs.init({
    "analyse":    {"run": _exec_analyse,
                   "busy": lambda: _state["status"] == "running",
                   "abort": None},
    "em3d":       {"run": _exec_em3d,
                   "busy": lambda: _em3d_state["status"] == "running",
                   "abort": _jobs_abort_em3d},
    "em3d_sweep": {"run": _exec_em3d_sweep,
                   "busy": lambda: _em3d_state["status"] == "running",
                   "abort": _jobs_abort_em3d},
    "oilspray":   {"run": _exec_oilspray,
                   "busy": lambda: (_oil_state["status"] == "running"
                                    or _spraytest_state["status"] == "running"),
                   "abort": _jobs_abort_oil},
    "param_study":{"run": _exec_param_study,
                   "busy": lambda: _study_state["status"] == "running",
                   "abort": None},
    "optimize":   {"run": _exec_optimize,
                   "busy": lambda: _opt_state["status"] == "running",
                   "abort": None},
    "fluidx3d":   {"run": _exec_fluidx3d,
                   "busy": lambda: _fx3d_state["status"] == "running",
                   "abort": _jobs_abort_fx3d},
    "cfd":        {"run": _exec_cfd,
                   "busy": lambda: _cfd_state["status"] == "running",
                   "abort": _jobs_abort_cfd},
})



# ── Handy-Pfad (ema_mobil.py) ─────────────────────────────────────────────────
#
# Eigene, schmale Oberflaeche fuer Handys: Masse eingeben, Halbpol zeichnen, vier
# Betriebspunkte mit dem 2D-FDM-Loeser rechnen. Warum eine zweite Seite statt ema.html
# responsiv zu machen, steht im Modulkopf von ema_mobil.py.
#
# ALS EINZIGE Routen dieses Servers verlangen sie ein Token. Die uebrigen bleiben offen
# wie bisher — sie jetzt abzusichern waere eine eigene Entscheidung und wuerde ema.html
# und cae_cli.py brechen.

def _mobil_token_pruefen():
    """None wenn in Ordnung, sonst die fertige 401-Antwort."""
    import ema_mobil
    t = request.args.get("t") or request.headers.get("X-Mobil-Token")
    if ema_mobil.token_ok(t):
        return None
    return jsonify({"error": "Zugang verweigert — Token fehlt oder ist falsch. "
                             "Die Einstiegsadresse steht beim Serverstart im Terminal "
                             "(QR-Code)."}), 401


@app.route("/m")
def mobil_index():
    fehler = _mobil_token_pruefen()
    if fehler:
        return fehler
    return send_from_directory(os.path.dirname(__file__), "ema_mobil.html")


@app.route("/m/<path:datei>")
def mobil_datei(datei):
    """Manifest, Service Worker und Symbole.

    Ohne Token, und das ist Absicht: der Service Worker wird vom Browser OHNE die
    Abfrageparameter der Seite geladen, ein Token-Zwang wuerde die Installation als
    App verhindern. Die Dateien tragen keine Daten — nur Huelle.
    """
    import ema_mobil
    sicher = os.path.basename(datei)          # kein Verzeichniswechsel
    pfad = os.path.join(ema_mobil.MOBIL_DIR, sicher)
    if not os.path.isfile(pfad):
        return jsonify({"error": "nicht gefunden"}), 404
    antwort = send_from_directory(ema_mobil.MOBIL_DIR, sicher)
    if sicher == "sw.js":
        # Der Service Worker darf NIE aus dem Cache kommen, sonst laesst sich eine
        # kaputte Fassung nicht mehr ersetzen.
        antwort.headers["Cache-Control"] = "no-cache"
        antwort.headers["Service-Worker-Allowed"] = "/"
    return antwort


@app.route("/m/schema")
def mobil_schema():
    fehler = _mobil_token_pruefen()
    if fehler:
        return fehler
    import ema_mobil
    return jsonify(ema_mobil.schema_ausschnitt(param_schema().get_json()))


# ── Eigener Rechensatz: Festigkeit und Topologieoptimierung ohne FreeCAD ─────
# Beide Routen rechnen SYNCHRON im Anfrage-Thread (Sekunden, nicht Minuten) und
# ruehren _state nicht an — sie sind reines Anfrage/Antwort wie /preview_field.
# Sie weisen aber wie dieses einen laufenden Pipeline-Lauf ab, damit ein Klick im
# Browser einem echten Lauf nicht Kerne und Speicher wegnimmt.

def _eigener_satz_payload():
    """(geom, mat, rpm, daten) aus dem Anfragekoerper — oder (None, Fehlerantwort)."""
    from ema_pipeline import LAMINATES
    d = request.get_json(force=True, silent=True) or {}
    geom = d.get("geom") or {}
    if not geom:
        return None, (jsonify({"error": "geom fehlt"}), 400)
    mat = LAMINATES.get(d.get("rotor_lam", "m270_35a"), LAMINATES["m270_35a"])
    rpm = float(d.get("rpm") or (d.get("target") or {}).get("n_max") or 15000.0)
    return (geom, mat, rpm, d), None


@app.route("/struktur_eigen", methods=["POST", "OPTIONS"])
def struktur_eigen():
    """Rotor-Festigkeit auf dem eigenen Rechensatz — ccx, z88, aster, beide, alle.

    ``solver="beide"`` (ccx+z88) und ``"alle"`` (mit Code Aster) rechnen dasselbe
    Netz mehrfach und geben die Gegenueberstellung zurueck. Das prueft Loeser und
    Rechensatz, nicht das Netz und nicht das Modell.
    """
    if request.method == "OPTIONS":
        return "", 200
    if _state["status"] == "running":
        return jsonify({"error": "Es laeuft bereits eine Berechnung."}), 409
    geladen, fehler = _eigener_satz_payload()
    if fehler:
        return fehler
    geom, mat, rpm, d = geladen

    solver = str(d.get("solver", "ccx")).lower()
    if solver not in ("ccx", "z88", "aster", "beide", "alle"):
        return jsonify({"error": "solver muss ccx, z88, aster, beide oder alle sein"}), 400
    mesh = max(1.0, min(20.0, float(d.get("mesh_mm", 6.0))))

    import ema_pipeline as P
    proj = d.get("project_dir") or os.path.join(PROJECTS_ROOT, "_eigener_satz")
    os.makedirs(proj, exist_ok=True)
    try:
        aus = P._struktur_eigener_satz(geom, mat, rpm, proj, solver, mesh,
                                       {"log": [], "progress": 0},
                                       magnet_code=d.get("magnet"))
    except Exception as e:                                  # noqa: BLE001
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500

    import math

    from ema_rotorcheck import _bore_hoop_mpa
    w = 2.0 * math.pi * rpm / 60.0
    nu = float(mat["nu"])
    aus["analytisch"] = {
        "bore_hoop_eb_spannung_MPa": round(_bore_hoop_mpa(
            float(geom["shaftD"]) / 2e3, float(geom["rotorOD"]) / 2e3,
            mat["density"], w, nu), 2),
        "bore_hoop_eb_verzerrung_MPa": round(_bore_hoop_mpa(
            float(geom["shaftD"]) / 2e3, float(geom["rotorOD"]) / 2e3,
            mat["density"], w, nu / (1 - nu)), 2),
        "hinweis": "frei rotierender Ring OHNE Magnettaschen"}
    return jsonify(aus)


@app.route("/topopt", methods=["POST", "OPTIONS"])
def topopt_lauf():
    """Topologieoptimierung — eine NDJSON-Zeile je Iteration.

    Zeilenweise, weil ein Lauf 20–60 s dauert und der Verlauf das Interessante ist:
    man sieht dem Volumenanteil und der Spitzenspannung beim Konvergieren zu.
    """
    if request.method == "OPTIONS":
        return "", 200
    if _state["status"] == "running":
        return jsonify({"error": "Es laeuft bereits eine Berechnung."}), 409
    geladen, fehler = _eigener_satz_payload()
    if fehler:
        return fehler
    geom, mat, rpm, d = geladen

    verfahren = str(d.get("verfahren", "sko")).lower()
    if verfahren not in ("sko", "simp"):
        return jsonify({"error": "verfahren muss sko oder simp sein"}), 400
    solver = str(d.get("solver", "ccx")).lower()
    if solver not in ("ccx", "z88"):
        return jsonify({"error": "solver muss ccx oder z88 sein"}), 400
    mesh  = max(1.0, min(20.0, float(d.get("mesh_mm", 6.0))))
    iters = max(1, min(80, int(d.get("iterationen", 30))))

    def strom():
        import ema_deck as D
        import ema_topopt as T
        try:
            netz = D.baue(geom, mesh_mm=mesh, ordnung=1,
                          sektoren=0 if solver == "z88" else 1)
            fest = T.sperrbereiche(
                netz, geom, bohrung_mm=float(d.get("fest_bohrung", 3.0)),
                rand_mm=float(d.get("fest_rand", 2.0)),
                tasche_mm=float(d.get("fest_tasche", 1.5)))
            yield json.dumps({"art": "start", "elemente": netz.n_elemente,
                              "knoten": netz.n_knoten, "gesperrt": len(fest),
                              "sektor": solver != "z88"}, ensure_ascii=False) + "\n"
            if len(fest) >= netz.n_elemente:
                yield json.dumps({"art": "fehler", "fehler":
                                  "Die Sperrbereiche decken alles ab."},
                                 ensure_ascii=False) + "\n"
                return

            ordner = os.path.join(PROJECTS_ROOT, "_topopt")
            fn = T.sko if verfahren == "sko" else T.simp
            zusatz = ({"vol_ziel": d.get("vol_ziel")} if verfahren == "sko"
                      else {"vol_ziel": float(d.get("vol_ziel") or 0.6)})

            # sko/simp melden je Iteration ueber einen Rueckruf, und ein Generator kann
            # aus einem Rueckruf heraus nicht yielden. Also laeuft die Optimierung in
            # einem eigenen Thread und schiebt die Meldungen durch eine Queue — sonst
            # kaemen alle Zeilen erst NACH dem Lauf an, und der Stream waere reine
            # Zierde. Der Fortschritt ist genau das Interessante: man sieht dem
            # Volumenanteil beim Konvergieren zu.
            post = queue.Queue()

            def rechnen():
                try:
                    post.put(("fertig", fn(netz, geom, mat, rpm, ordner,
                                           iterationen=iters, loeser=solver,
                                           sperr=fest, melde=lambda z: post.put(("iter", z)),
                                           **zusatz)))
                except Exception as e:                      # noqa: BLE001
                    post.put(("fehler", f"{type(e).__name__}: {e}"))

            faden = threading.Thread(target=rechnen, daemon=True)
            faden.start()
            r = None
            while True:
                art, nutz = post.get()
                if art == "iter":
                    yield json.dumps({"art": "iteration", **nutz},
                                     ensure_ascii=False) + "\n"
                elif art == "fehler":
                    yield json.dumps({"art": "fehler", "fehler": nutz},
                                     ensure_ascii=False) + "\n"
                    return
                else:
                    r = nutz
                    break
            lese = T.ableseempfehlung(netz, geom, r)
            yield json.dumps({"art": "fertig", "verfahren": r["verfahren"],
                              "loeser": r["loeser"], "iterationen": len(r["verlauf"]),
                              "sigma_ref_MPa": r.get("sigma_ref_MPa"),
                              "ableseempfehlung": lese},
                             ensure_ascii=False) + "\n"
        except Exception as e:                              # noqa: BLE001
            yield json.dumps({"art": "fehler", "fehler": f"{type(e).__name__}: {e}"},
                             ensure_ascii=False) + "\n"

    return Response(strom(), mimetype="application/x-ndjson",
                    headers={"Cache-Control": "no-store"})


@app.route("/m/punkte", methods=["POST", "OPTIONS"])
def mobil_punkte():
    """Vier Betriebspunkte rechnen — eine NDJSON-Zeile je fertigem Punkt.

    Zeilenweise statt gesammelt, damit die erste Kachel nach ~3 s auf dem Handy steht
    und nicht erst nach ~12 s.
    """
    if request.method == "OPTIONS":
        return "", 200
    fehler = _mobil_token_pruefen()
    if fehler:
        return fehler
    # Ein Handylauf darf einem laufenden Schreibtischlauf nicht Speicher und Kerne
    # wegnehmen — dieselbe Regel wie /preview_field.
    if _state["status"] == "running":
        return jsonify({"error": "Am Rechner laeuft gerade eine Berechnung. "
                                 "Bitte abwarten."}), 409

    import ema_mobil
    anfrage, meldung = ema_mobil.pruefe_anfrage(request.get_json(force=True, silent=True) or {})
    if meldung:
        return jsonify({"error": meldung}), 400

    def strom():
        try:
            for satz in ema_mobil.rechne_punkte(anfrage):
                yield json.dumps(satz, ensure_ascii=False) + "\n"
        except Exception as e:                      # noqa: BLE001
            yield json.dumps({"art": "fehler", "fehler": str(e)[:300]},
                             ensure_ascii=False) + "\n"

    return Response(strom(), mimetype="application/x-ndjson",
                    headers={"Cache-Control": "no-store",
                             "X-Accel-Buffering": "no"})


@app.route("/m/zugang")
def mobil_zugang():
    """Einstiegsadresse samt Token — NUR von diesem Rechner aus abrufbar.

    Sonst koennte sich jeder im WLAN das Token abholen und die Sperre waere eine
    Attrappe.
    """
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return jsonify({"error": "nur lokal abrufbar"}), 403
    import ema_mobil
    return jsonify({"url": ema_mobil.einstieg_url(), "token": ema_mobil.token(),
                    "lan": ema_mobil.lan_adresse()})


# ── Agent im Browser (PI): Startmaske + geteilter Bildschirm ──────────────────
#
# Warum eine eigene Seite und nicht ein Reiter in ema.html: die Seite ist zum
# ZEIGEN gebaut (Bildschirmaufnahme), also zwei grosse Spalten ohne die
# Werkzeugleisten drumherum. ema.html hat keine einzige @media-Regel und ein
# Layout aus festen Bereichen -- dasselbe Argument wie beim Handy-Pfad.
# Geteilt wird nicht das Layout, sondern der Server und die Bilder.

@app.route("/agent")
def agent_seite():
    return send_from_directory(os.path.dirname(__file__), "ema_agent.html")


@app.route("/galerie")
def galerie_seite():
    return send_from_directory(os.path.dirname(__file__), "ema_galerie.html")


@app.route("/api/galerie_projekte")
def api_galerie_projekte():
    out = []
    if os.path.isdir(PROJECTS_ROOT):
        for name in sorted(os.listdir(PROJECTS_ROOT), reverse=True):
            cdir = os.path.join(PROJECTS_ROOT, name, "charts")
            if not os.path.isdir(cdir):
                continue
            n = sum(1 for f in os.listdir(cdir)
                    if os.path.splitext(f)[1].lower() in (".png", ".jpg", ".jpeg", ".gif", ".mp4"))
            if n > 0:
                out.append({"id": name, "anzahl": n})
    return jsonify({"projekte": out})


def _galerie_gruppe_und_titel(fname: str) -> tuple[str, str, int]:
    fl = fname.lower()
    if fl.startswith(("eachse_", "gehaeuse_vollschnitt", "gehaeuse_aussen", "gehaeuse_detail_le", "platine_pcb_3d")):
        return "gesamt", fname.rsplit(".", 1)[0].replace("_", " "), 1
    if fl.startswith(("getriebe_oelverteilung", "getriebe_oel_")):
        return "getriebe_oel", fname.rsplit(".", 1)[0].replace("_", " "), 2
    if fl.startswith(("rotor_oel_", "wickelkopf_", "dualfeed_", "gehaeuse_detail_blechpaket", "gehaeuse_detail_dualfeed", "gehaeuse_detail_mittenkanal", "gehaeuse_detail_absaugung")):
        return "rotor_oel", fname.rsplit(".", 1)[0].replace("_", " "), 3
    if fl.startswith(("sperrluft_", "oelbedarf_", "luftspalt_", "fx3d_")):
        return "sperrluft", fname.rsplit(".", 1)[0].replace("_", " "), 4
    if fl.startswith(("elmer_", "temperaturverteilung_", "wasserkuehlung_", "getriebe_lager_", "platine_inverter", "system_wltp_")):
        return "multiphysik", fname.rsplit(".", 1)[0].replace("_", " "), 5
    return "sonstiges", fname.rsplit(".", 1)[0].replace("_", " "), 6


@app.route("/api/galerie/<pid>")
def api_galerie(pid: str):
    import re as _re
    if not _re.match(r"^[A-Za-z0-9_.-]+$", pid):
        return jsonify({"fehler": "Ungueltige Projekt-ID"}), 400
    cdir = os.path.join(PROJECTS_ROOT, pid, "charts")
    if not os.path.isdir(cdir):
        return jsonify({"projekt": pid, "eintraege": []})
    items = []
    for f in os.listdir(cdir):
        ext = os.path.splitext(f)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".gif", ".mp4"):
            continue
        fp = os.path.join(cdir, f)
        if not os.path.isfile(fp):
            continue
        sz = os.path.getsize(fp)
        sz_txt = f"{sz / (1024 * 1024):.1f} MB" if sz >= 1024 * 1024 else f"{max(1, sz // 1024)} kB"
        grp, title, prio = _galerie_gruppe_und_titel(f)
        items.append({
            "datei": f,
            "titel": title,
            "gruppe": grp,
            "prio": prio,
            "typ": "video" if ext == ".mp4" else "bild",
            "ext": ext.lstrip("."),
            "groesse": sz_txt,
            "url": f"/project/{pid}/charts/{f}",
            "mtime": os.path.getmtime(fp),
        })
    # Videos zuerst, dann neueste oben
    items.sort(key=lambda x: (x["prio"], 0 if x["typ"] == "video" else 1, -x["mtime"], x["datei"]))
    return jsonify({"projekt": pid, "eintraege": items})


@app.route("/project/<pid>/charts/<path:fname>")
def project_chart_media(pid: str, fname: str):
    import re as _re
    if not _re.match(r"^[A-Za-z0-9_.-]+$", pid):
        return ("Ungueltige Projekt-ID", 400)
    sicher = os.path.basename(fname)
    if sicher != fname or os.path.splitext(sicher)[1].lower() not in (".png", ".jpg", ".jpeg", ".gif", ".mp4"):
        return ("Dateityp nicht erlaubt", 400)
    fp = os.path.join(PROJECTS_ROOT, pid, "charts", sicher)
    if not os.path.isfile(fp):
        return ("Nicht gefunden", 404)
    return send_file(fp, conditional=True)


def _agent_kopf():
    """Welchen Agentenkopf meint diese Anfrage -- ``?kopf=`` oder ``{"kopf":…}``.

    Bewusst ein PARAMETER und kein zweiter Satz Routen: die fuenfzehn
    ``/agent/…``-Routen ein zweites Mal fuer Hermes hinzuschreiben hiesse, sie
    beim naechsten Fehlerbericht an zwei Stellen zu aendern -- derselbe Fehler,
    den dieses Repo beim Skill vermeidet (PI und Hermes lesen EINE SKILL.md).
    Ohne Angabe gilt PI, damit eine aeltere Seite unveraendert weiterlaeuft.
    """
    import ema_agent
    name = request.args.get("kopf") or ""
    if not name and request.method in ("POST", "PUT"):
        name = (request.get_json(silent=True) or {}).get("kopf") or ""
    return ema_agent.kopf(name)


# ── Der Modellkatalog: Ollama abgleichen, einen API-Anbieter eintragen ───────
#
# Geschrieben wird ``~/.pi/agent/models.json`` -- PIs eigene Datei und damit die
# EINE Quelle fuer Maske, Startskript und ``pi`` selbst. Gemessen am 11.09.2026
# stand darin zweierlei Unfug: neunzehn installierte Ollama-Modelle fehlten, und
# eines der beiden eingetragenen (``qwen3.5:9b``) war gar nicht installiert --
# die Maske bot also ein Modell an, das beim Start nicht existiert.
#
# **Jeder Schreibzugriff und jede Schluesseleingabe nur von diesem Rechner.**
# Die Studio-Seite steht absichtlich im Heimnetz (``ema_mobil.token``); ein
# Schluesselfeld, das von dort erreichbar waere, ist keines. Dasselbe Muster wie
# ``/m/zugang`` und ``/studio/zugang``, und aus demselben Grund.

def _nur_von_hier():
    """``None`` wenn der Aufruf von dieser Maschine kommt, sonst die Absage."""
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return jsonify({"error": "Der Modellkatalog wird nur von diesem Rechner "
                                 "aus geaendert — ein Schluesselfeld im Heimnetz "
                                 "waere keine Sperre."}), 403
    return None


@app.route("/agent/anbieter", methods=["GET"])
def agent_anbieter():
    """Was im Katalog steht und was sich eintragen liesse. OHNE Schluessel."""
    import ema_modelle
    k = ema_modelle.katalog()
    da, ollama_grund = ema_modelle.installiert()
    return jsonify({
        "anbieter": k.get("anbieter") or [],
        "bekannt": [{"name": n, **{x: v for x, v in p.items()
                                   if x != "modelle_url"}}
                    for n, p in ema_modelle.BEKANNT.items()],
        "ollama": {"n": len(da), "grund": ollama_grund,
                   "verwaist": [m["modell"] for m in (k.get("modelle") or [])
                                if not m["da"]]},
        "lokal": request.remote_addr in ("127.0.0.1", "::1"),
        "datei": ema_modelle.PI_MODELLE,
    })


@app.route("/agent/anbieter/sync", methods=["POST"])
def agent_anbieter_sync():
    """Die installierten Ollama-Modelle in den Katalog uebernehmen."""
    if (nein := _nur_von_hier()):
        return nein
    import ema_modelle
    r = ema_modelle.sync_ollama()
    return jsonify(r), (200 if r["ok"] else 400)


@app.route("/agent/anbieter/liste", methods=["POST"])
def agent_anbieter_liste():
    """Die Modelle eines API-Anbieters holen — zum Auswaehlen, nicht zum Eintragen.

    OpenRouter fuehrt ueber vierhundert; alle einzutragen machte Katalog und
    Maske unbrauchbar. Der Schluessel darf hier fehlen: OpenRouters Liste ist
    oeffentlich (gemessen), und wer ohne Schluessel schon sehen kann, was es
    gibt, muss ihn nicht zum Stoebern eintippen.
    """
    if (nein := _nur_von_hier()):
        return nein
    import ema_modelle
    d = request.get_json(silent=True) or {}
    r = ema_modelle.fremde_modelle(str(d.get("anbieter", "")),
                                   str(d.get("schluessel", "")),
                                   str(d.get("suche", "")),
                                   grenze=int(d.get("grenze") or 60),
                                   basis=str(d.get("basis", "")),
                                   api=str(d.get("api", "")))
    return jsonify(r), (200 if r["ok"] else 400)


@app.route("/agent/anbieter", methods=["POST"])
def agent_anbieter_setzen():
    """Einen API-Anbieter eintragen oder entfernen. Der Schluessel kommt NUR hier herein.

    Er wird in ``models.json`` (0600) abgelegt und **nie zurueckgegeben** — die
    Antwort sagt nur, dass einer da ist.
    """
    if (nein := _nur_von_hier()):
        return nein
    import ema_modelle
    d = request.get_json(silent=True) or {}
    name = str(d.get("anbieter", ""))
    if d.get("entfernen"):
        r = ema_modelle.anbieter_entfernen(name)
        return jsonify(r), (200 if r["ok"] else 400)
    r = ema_modelle.anbieter_setzen(
        name, str(d.get("schluessel", "")), d.get("modelle") or [],
        base_url=str(d.get("basis", "")), api=str(d.get("api", "")))
    return jsonify(r), (200 if r["ok"] else 400)


@app.route("/agent/auswahl")
def agent_auswahl():
    """Was die Startmaske anzubieten hat: Projekte, Sitzungen, Vorgabemodell."""
    import ema_agent
    from ema_report import DEFAULT_MODEL
    k = _agent_kopf()
    # Die Modelle kommen aus PIs eigener ``models.json`` -- eine zweite, hier
    # gepflegte Liste liefe auseinander, und dann boete die Maske ein Modell an,
    # das ``pi`` nicht kennt. Faellt die Datei aus, bleibt es beim Vorgabemodell
    # und die Maske sagt warum, statt eine leere Auswahl zu zeigen.
    mm = ema_agent.modelle()
    return jsonify({"projekte": ema_agent.projekte(),
                    "sitzungen": k.sitzungen(),
                    "modell": DEFAULT_MODEL,
                    # Die Denkstufen kommen aus EINER Tabelle in ``ema_agent``
                    # -- eine zweite Liste in der Maske waere die naechste
                    # Abschrift, die auseinanderlaeuft.
                    "denkstufen": [{"wert": k2, "text": v["text"]}
                                   for k2, v in ema_agent.DENKSTUFEN.items()],
                    "denken": ema_agent.DENK_VORGABE,
                    "modelle": mm.get("modelle") or [],
                    "modelle_grund": mm.get("grund", ""),
                    "kopf": k.NAME, "kopf_label": k.LABEL,
                    # ``projektpflicht``: bei Hermes haengt das GEDAECHTNIS am
                    # Projekt (HERMES_HOME). Im falschen Projekt zu landen heisst
                    # dort, das an einer anderen Auslegung Gelernte als Tatsache
                    # serviert zu bekommen -- deshalb fragt schon das Terminal
                    # danach, und deshalb sagt es die Maske hier auch.
                    "projektpflicht": k.NAME == "hermes",
                    "koepfe": [{"name": x.NAME, "label": x.LABEL,
                                "da": bool(x.programm())}
                               for x in ema_agent.KOEPFE.values()],
                    "programm": bool(k.programm()),
                    "pi": bool(ema_agent.pi_gefunden())})


@app.route("/agent/start", methods=["POST", "OPTIONS"])
def agent_start():
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_agent
    from ema_report import DEFAULT_MODEL
    d = request.get_json(silent=True) or {}
    projekt = str(d.get("projekt", ""))
    if projekt and not _safe_name(projekt):
        return jsonify({"ok": False, "grund": "ungueltiger Projektname"}), 403
    # Ein Projekt, das es nicht gibt, wurde bisher stillschweigend angenommen:
    # der Lauf startete, ``zielordner()`` legte ``<tippfehler>/agent`` an, und in
    # der Projektliste stand hinterher ein Ordner, den niemand gewollt hatte --
    # ohne project.json, also auch ohne Steckbrief und ohne Projektakte.
    if projekt and not os.path.isdir(os.path.join(PROJECTS_ROOT, projekt)):
        return jsonify({"ok": False,
                        "grund": f"Projekt '{projekt}' gibt es nicht."}), 404

    # Das gebundene Projekt kommt als Systemzusatz herein, nicht als Prompt: ein
    # Prompt kann vom Modell ueberschrieben oder vergessen werden, der
    # Systemzusatz nicht. WAS darin steht, entscheidet aber der KOPF
    # (``ema_agent.Kopf.systemzusatz``): der Auslegungsauftrag stand hier inline
    # und galt damit stillschweigend fuer jeden Kopf -- auch fuer einen, der
    # ueber Gerechnetes schreibt, statt zu rechnen.
    akte = {}
    if projekt:
        try:
            with open(os.path.join(PROJECTS_ROOT, projekt, "project.json"),
                      encoding="utf-8") as f:
                akte = json.load(f) or {}
        except (OSError, ValueError):
            akte = {}
    # Der Mensch gibt die ZAHL der Entwurfsrunden vor, nicht der Agent.
    try:
        schleifen = max(0, min(20, int(d.get("schleifen", 3))))
    except (TypeError, ValueError):
        schleifen = 3

    k = _agent_kopf()
    zusatz = k.systemzusatz(projekt, akte, schleifen)
    erg = k.starten(str(d.get("modell") or DEFAULT_MODEL),
                                 projekt=projekt,
                                 sitzung=str(d.get("sitzung", "")),
                                 system_zusatz=zusatz,
                                 # Denkstufe des Laufs. Unbekanntes faellt in
                                 # ``ema_agent.denkstufe`` auf „Standard"
                                 # zurueck -- eine aeltere Seite schickt gar
                                 # nichts, und das soll kein Fehler sein.
                                 denken=str(d.get("denken", "")))
    if erg.get("ok") and str(d.get("prompt", "")).strip():
        k.fragen(str(d["prompt"]).strip())
    return jsonify(erg)


@app.route("/agent/frage", methods=["POST", "OPTIONS"])
def agent_frage():
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_agent
    text = str((request.get_json(silent=True) or {}).get("text", "")).strip()
    if not text:
        return jsonify({"ok": False, "grund": "leerer Auftrag"}), 400
    return jsonify(_agent_kopf().fragen(text))


@app.route("/agent/hinweis", methods=["POST", "OPTIONS"])
def agent_hinweis():
    """Zwischenruf waehrend eines laufenden Zuges.

    Nicht dasselbe wie ``/agent/frage``: die wird abgewiesen, solange der Agent
    arbeitet. Der Hinweis wird gemerkt und am naechsten Zugende von selbst
    uebergeben — wartet der Agent ohnehin, geht er sofort durch.
    """
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_agent
    text = str((request.get_json(silent=True) or {}).get("text", "")).strip()
    if not text:
        return jsonify({"ok": False, "grund": "leerer Hinweis"}), 400
    return jsonify(_agent_kopf().merken(text))


@app.route("/agent/freigeben", methods=["POST", "OPTIONS"])
def agent_freigeben():
    """Die Zugsperre loesen, ohne den Agenten zu beenden.

    Der Notausgang aus einem Zug, der nie endet -- gemessen am 04.09.: Hermes
    schickte auf ``session/prompt`` keine Antwort mehr, ``beschaeftigt`` blieb
    stehen, und jede weitere Eingabe wurde mit "Der Agent arbeitet noch"
    abgewiesen. Der einzige Ausweg war bisher, den ganzen Lauf zu beenden und
    die Sitzung zu verlieren.
    """
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_agent
    a = _agent_kopf().freigeben()
    return jsonify(a), (200 if a.get("ok") else 400)


@app.route("/agent/stopp", methods=["POST", "OPTIONS"])
def agent_stopp():
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_agent
    return jsonify(_agent_kopf().stoppen())


@app.route("/agent/sichern", methods=["POST"])
def agent_sichern():
    """Was rechts steht auf die Platte -- ins gebundene Projekt, sonst daneben.

    Der Server schreibt es ohnehin nach jedem Zug selbst; diese Route ist der
    Knopf fuer zwischendurch und gibt den Pfad zurueck, damit die Seite ihn zeigen
    kann.
    """
    import ema_agent
    a = _agent_kopf().sichern()
    return jsonify(a), (200 if a.get("ok") else 400)


@app.route("/agent/arbeit")
def agent_arbeit():
    """Was gerade arbeitet -- fuer die schmale Leiste unter der Ergebnisspalte.

    Ein Agentenlauf sieht von aussen minutenlang gleich aus: links laeuft Text,
    rechts steht nichts Neues. Ob dabei eine Recherche haengt, der Loeser
    rechnet oder schlicht nichts passiert, war nicht zu unterscheiden -- und wer
    das nicht sieht, bricht zu frueh ab oder wartet auf etwas, das gar nicht
    laeuft.

    Die Zustandsdicts werden hier eingesammelt und ``ema_arbeit`` hereingereicht,
    statt dass jenes den Server importierte: das waere ein Importzirkel und
    machte das Messmodul ohne laufenden Flask unpruefbar.
    """
    import ema_agent, ema_arbeit
    k = _agent_kopf()
    stand = ema_arbeit.stand({
        "Analyse": _state, "Bericht": _report_state, "3D-Feld": _em3d_state,
        "CAD": _cad_state, "Rauchtest": _smoke_state, "STEP-Import": _import_state,
        "Zielwertsuche": _opt_state, "KI-Entwurf": _design_state,
        "Magnetfeinschliff": _design_opt_state, "Parameterstudie": _study_state,
        "Studienbericht": _study_report_state, "Stroemung": _cfd_state,
        "Oelkuehlung": _oil_state, "Spruehtest": _spraytest_state,
    })
    # Das Erzeugungstempo kann nur der Kopf sagen -- Hermes fuehrt es exakt mit
    # (``session_model_usage``), PI nicht. Wo es fehlt, misst die Seite ihr
    # eigenes Zeichentempo und sagt auch, dass es Zeichen sind.
    try:
        stand["tempo"] = k.tempo()
    except Exception:                                        # noqa: BLE001
        stand["tempo"] = {"da": False}
    # Womit gerechnet wird -- und ob das noch dasselbe Werkzeug ist wie beim
    # Start dieses Laufs. Der Kopf weiss das, ``ema_arbeit`` nicht: es kennt
    # keinen Lauf, nur den Rechner. Siehe ema_werkzeugstand.py.
    try:
        stand["werkzeug"] = k.werkzeug()
    except Exception:                                        # noqa: BLE001
        # Nicht "alles in Ordnung" melden, wenn es nicht messbar war.
        stand["werkzeug"] = {"abweichend": False, "hash": "nicht messbar"}
    # Und der Stand der SEITEN. Eine Agentenseite steht stundenlang offen; eine
    # Aenderung an ihr wirkt erst nach dem Neuladen, und bis dahin bedient man
    # eine alte Oberflaeche, ohne dass etwas darauf hinweist. Sie vergleicht
    # diesen Wert mit dem, den sie beim Oeffnen gesehen hat.
    try:
        import ema_werkzeugstand
        stand["seite"] = ema_werkzeugstand.stand_oberflaeche()["hash"]
    except Exception:                                        # noqa: BLE001
        stand["seite"] = ""

    # Der Kopf selbst gehoert in die Leiste: "arbeitet noch" war bisher eine
    # Behauptung ohne Beleg, und wenn ein Zug haengt, stimmt sie nicht mehr.
    z = k.zustand()
    stand["kopf"] = {"laeuft": z["laeuft"], "beschaeftigt": z["beschaeftigt"],
                     "still_sek": z.get("still_sek"), "zug_sek": z.get("zug_sek"),
                     "prozess_lebt": z.get("prozess_lebt"),
                     "label": z.get("kopf_label")}
    stand["laeuft"] = bool(k.laeuft)
    return jsonify(stand)


@app.route("/agent/laeufe")
def agent_laeufe():
    """Die frueheren Agentenlaeufe -- projektgebundene und freie, neueste zuerst.

    Der Gegenweg zu ``/agent/sichern``. Geschrieben wurde nach jedem Zug, gelesen
    bisher nie: es gab keine Route zurueck. Ein Lauf, den man nicht wieder
    aufrufen kann, ist fuer den Betrachter nicht gespeichert.

    Ohne Kopffilter: PI und Hermes legen ihre Laeufe in denselben Projektordner,
    und wer nachsieht, was an einer Maschine schon gerechnet wurde, will beide
    sehen. Welcher Kopf es war, steht an jedem Eintrag.
    """
    import ema_agent
    try:
        n = max(1, min(400, int(request.args.get("max", 60))))
    except (TypeError, ValueError):
        n = 60
    laeufe = ema_agent.laeufe_liste(max_n=n)
    projekt = (request.args.get("projekt") or "").strip()
    if projekt:
        laeufe = [l for l in laeufe if l.get("projekt") == projekt]
    return jsonify({"ok": True, "laeufe": laeufe, "anzahl": len(laeufe)})


@app.route("/agent/lauf")
def agent_lauf():
    """Einen alten Lauf zurueckholen -- als derselbe Ereignisstrom wie beim Mal davor.

    Die Seite baut daraus ihre beiden Spalten mit **denselben** Funktionen wieder
    auf, mit denen sie den laufenden Strom verarbeitet. Ein zweites
    Anzeigeverfahren fuer das Archiv waere eines, das mit dem ersten
    auseinanderlaeuft -- das durchsichtige Feldbild bekaeme dort dann kein
    Schachbrett, weil jemand die eine Zeile im anderen Zweig vergessen hat.
    """
    import ema_agent
    a = ema_agent.lauf_lesen((request.args.get("projekt") or "").strip(),
                             (request.args.get("marke") or "").strip())
    return jsonify(a), (200 if a.get("ok") else 404)


@app.route("/agent/steckbrief")
def agent_steckbrief():
    """Der Steckbrief eines Projekts -- dieselbe Quelle, die der Agent liest."""
    import ema_steckbrief
    pid = (request.args.get("projekt") or "").strip()
    pdir = ema_steckbrief.projekt_pfad(pid or "last")
    if not pdir:
        return jsonify({"ok": False, "grund": f"Projekt '{pid}' nicht gefunden"}), 404
    sb = ema_steckbrief.steckbrief(pdir)
    if not sb.get("ok"):
        return jsonify(sb), 404
    return jsonify({**sb, "text": ema_steckbrief.als_text(sb)})


@app.route("/agent/video/start", methods=["POST"])
def agent_video_start():
    """Aufnahme beginnen -- die Datei liegt in ``ema_agent.VIDEO_ORDNER``.

    Nicht im Projektordner: ein Bildschirmvideo ist kein Rechenergebnis. Der
    Bezug zum Lauf steckt im Dateinamen, und ``sichern()`` schreibt den Pfad ins
    Protokoll.
    """
    import ema_agent
    a = ema_agent.VIDEO.starten(projekt=_agent_kopf().projekt)
    return jsonify(a), (200 if a.get("ok") else 400)


@app.route("/agent/video/pause", methods=["POST"])
def agent_video_pause():
    """Aufnahme anhalten/fortsetzen -- die Buchfuehrung dazu.

    Angehalten wird im Browser (nur er haelt den ``MediaRecorder``); hier wird
    gezaehlt, damit die Dauer im Protokoll die aufgezeichnete Zeit ist.
    """
    import ema_agent
    an = bool((request.get_json(silent=True) or {}).get("an", True))
    return jsonify(ema_agent.VIDEO.pausieren(an))


@app.route("/agent/video/stueck", methods=["POST"])
def agent_video_stueck():
    """Ein Stueck des Stroms anhaengen (Rohdaten im Rumpf).

    Der Browser schickt alle paar Sekunden, statt bis zum Schluss zu sammeln:
    so bleibt sein Speicherbedarf flach und die Datei ueberlebt ein
    geschlossenes Fenster.
    """
    import ema_agent
    return jsonify(ema_agent.VIDEO.anhaengen(request.get_data()))


@app.route("/agent/video/marke", methods=["POST"])
def agent_video_marke():
    """Festhalten, WANN im Video etwas geschah -- fuer den spaeteren Schnitt.

    Der verlustfreie Gegenentwurf zur Pause: aufnehmen laesst sich alles,
    geschnitten wird hinterher. Beim Beenden entstehen daraus eine
    ``.marken.tsv`` und ein fertiges ``.schnitt.sh``.

    Die Videosekunde schickt der Browser mit -- er kennt seinen
    ``MediaRecorder`` genauer als der Server; fehlt sie, rechnet der Server sie
    aus verstrichener Zeit minus Pausen.
    """
    import ema_agent
    d = request.get_json(silent=True) or {}
    v = d.get("video_s")
    return jsonify(ema_agent.VIDEO.marke(
        str(d.get("art", "")), str(d.get("text", "")),
        float(v) if isinstance(v, (int, float)) else None))


@app.route("/agent/video/ende", methods=["POST"])
def agent_video_ende():
    import ema_agent
    return jsonify(ema_agent.VIDEO.beenden())


@app.route("/agent/video/datei/<name>")
def agent_video_datei(name: str):
    """Die fertige Aufnahme abspielen — lesend, aus ``VIDEO_ORDNER``.

    Bisher endete eine Aufnahme mit zwei Zeilen im Verlauf, die den PFAD
    nannten. Das ist dieselbe Lage wie bei den Agentenlaeufen vor
    ``/agent/laeufe``: geschrieben, aber unerreichbar ist fuer den, der
    davorsitzt, dasselbe wie nicht vorhanden — erst recht am Handy, wo es kein
    Dateisystem zum Nachsehen gibt.

    Streng auf den Ordner und die beiden Endungen begrenzt, die der Recorder
    ueberhaupt schreibt; ``send_from_directory`` beantwortet Bereichsanfragen
    selbst, sodass ein Video nicht erst ganz geladen werden muss.
    """
    import ema_agent
    if not _safe_name(name) or not name.lower().endswith((".webm", ".mp4")):
        return jsonify({"error": "ungueltiger Name"}), 403
    d = ema_agent.VIDEO_ORDNER
    if not os.path.isfile(os.path.join(d, name)):
        return jsonify({"error": "nicht gefunden"}), 404
    return send_from_directory(d, name, conditional=True)


@app.route("/agent/video/status")
def agent_video_status():
    import ema_agent
    return jsonify(ema_agent.VIDEO.zustand())


def _rechnet() -> list:
    """Welche Serverstufen gerade rechnen -- als Namensliste.

    Die Stufen fuehren je einen eigenen Zustand (``_state``, ``_cad_state``,
    ``_em3d_state``, ...). Statt sie hier ein zweites Mal aufzuzaehlen -- eine
    Liste, die beim naechsten neuen Zustand still unvollstaendig waere -- werden
    die Modulglobalen nach dem Muster ``_<name>_state`` durchgesehen. Ein neuer
    Zustand ist damit automatisch erfasst.
    """
    aus = []
    for name, wert in list(globals().items()):
        if not (name.startswith("_") and name.endswith("state")):
            continue
        if isinstance(wert, dict) and wert.get("status") == "running":
            # "_state" ist die Hauptpipeline und heisst so, weil sie die erste war.
            kurz = name[1:-len("_state")] if name.endswith("_state") else name[1:]
            aus.append(kurz or "analyse")
    try:
        import ema_jobs
        if any(j.get("status") == "läuft" for j in ema_jobs.list_jobs().get("jobs", [])):
            aus.append("jobs")
    except Exception:                                  # noqa: BLE001
        pass
    return sorted(set(aus))


@app.route("/agent/status")
def agent_status():
    """Zustand des Agenten -- plus ob der SERVER gerade rechnet.

    ``rechnet`` haengt an der Bildschirmaufnahme: waehrend einer Rechenstufe
    aendert sich am Bild nichts ausser einem Fortschrittsbalken. Die Seite haelt
    die Aufnahme dann an und setzt sie fort, wenn wieder etwas passiert -- sonst
    besteht ein vierstuendiger Lauf fast ganz aus Stillstand und die
    800-MB-Grenze ist erreicht, bevor etwas Sehenswertes im Bild war.
    """
    import ema_agent
    was = _rechnet()
    return jsonify({**_agent_kopf().zustand(),
                    "rechnet": bool(was), "rechnet_was": was})


@app.route("/agent/strom")
def agent_strom():
    """Ereignisse als NDJSON, ab Position ``?ab=`` aus dem Ringpuffer.

    ``ab`` ist der Grund, aus dem es einen Ringpuffer gibt: laedt der Browser neu
    oder reisst die Leitung, steigt er wieder dort ein, wo er war -- statt mitten
    im Satz oder mit einem leeren Fenster.
    """
    import ema_agent
    try:
        ab = int(request.args.get("ab", 0))
    except ValueError:
        ab = 0
    k = _agent_kopf()
    q = k.anmelden(ab)

    def strom():
        try:
            while True:
                try:
                    satz = q.get(timeout=20)
                except queue.Empty:
                    if not k.laeuft:
                        return
                    yield "\n"                     # Lebenszeichen gegen Zwischenpuffer
                    continue
                yield json.dumps(satz, ensure_ascii=False) + "\n"
        finally:
            k.abmelden(q)

    return Response(strom(), mimetype="application/x-ndjson",
                    headers={"Cache-Control": "no-store",
                             "X-Accel-Buffering": "no"})


@app.route("/agent/bild/<pid>/<unter>/<name>")
def agent_bild(pid: str, unter: str, name: str):
    if not (_safe_name(pid) and _safe_name(name)) or unter not in ("charts", "cad_images"):
        return jsonify({"error": "ungueltiger Pfad"}), 403
    d = os.path.join(PROJECTS_ROOT, pid, unter)
    if not os.path.isfile(os.path.join(d, name)):
        return jsonify({"error": "nicht gefunden"}), 404
    return send_from_directory(d, name)


# ── Studio: einspaltiger Chat, vom Handy aus bedienbar ───────────────────────
#
# Dritter Agentenkopf (``ema_agent.StudioKopf``) auf einer dritten Seite. Warum
# nicht ein drittes Layout in ``ema_agent.html``: das ist ein Nebeneinander aus
# zwei Spalten mit einem Ziehgriff auf Mausereignisse -- auf einem Handy
# unbedienbar. Dasselbe Argument, aus dem ``ema_mobil.py`` entstanden ist.
# Geteilt wird deshalb nicht das Layout, sondern der Ereignisstrom, die Routen
# und ``agent_gemein.js``.
#
# ALS EINZIGE Agentenseite steht diese ABSICHTLICH im Heimnetz. Deshalb traegt
# sie -- und nur sie -- die Tokenwache des Handy-Pfads. PI und Hermes bleiben
# offen wie bisher; sie waren nie von aussen gemeint.

_STUDIO_TOKENSEITE = """<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Studio — Zugang</title>
<style>body{background:#0e1116;color:#dfe6ee;font:15px/1.6 system-ui,sans-serif;
margin:0;display:grid;place-items:center;height:100vh;padding:20px}
.k{max-width:420px;background:#151a21;border:1px solid #2a333f;border-radius:14px;padding:20px}
input{width:100%;padding:12px;margin:10px 0;border-radius:9px;border:1px solid #2a333f;
background:#0e1116;color:#dfe6ee;font:inherit}
button{width:100%;padding:12px;border-radius:9px;border:0;background:#4ea1ff;color:#04121f;
font:inherit;font-weight:600}
p{color:#93a1b1;font-size:13px}</style></head><body><div class="k">
<h2 style="margin:0 0 8px">Studio — Zugang</h2>
<p>Diese Seite steht absichtlich im Heimnetz und verlangt deshalb dasselbe Token
wie der Handy-Pfad. Es steht beim Serverstart im Terminal (QR-Code) und im
Studio-Reiter unter &bdquo;\U0001F4F1 Handy&ldquo;.</p>
<form onsubmit="location.href='/studio?t='+encodeURIComponent(document.getElementById('t').value.trim());return false">
<input id="t" placeholder="Token" autocomplete="off" autocapitalize="off" spellcheck="false">
<button type="submit">Weiter</button></form>
<p>Einmal eingetragen merkt der Browser es sich.</p></div></body></html>"""


def _studio_wache():
    """None wenn erlaubt, sonst die fertige 401-Antwort.

    Vom Rechner selbst offen: dort steht der Reiter in ``ema.html``, und ein
    Token im Rahmen waere eine Huerde ohne Nutzen. Von aussen dasselbe Token wie
    ``/m`` -- ein gemeinsames Geheimnis, damit ein QR am Kuehlschrank beide Wege
    deckt und beim zweiten niemand mehr weiss, wofuer er war.
    """
    if request.remote_addr in ("127.0.0.1", "::1"):
        return None
    return _mobil_token_pruefen()


@app.before_request
def _studio_zugang():
    """Die Wache an EINER Stelle statt an fuenfzehn Routen.

    Der Studio-Kopf benutzt dieselben ``/agent/...``-Routen wie PI und Hermes;
    ihn dort zu schuetzen hiesse sonst, jede einzelne anzufassen -- und die
    naechste neue Route waere die, die jemand vergisst.
    """
    p = request.path
    if p == "/studio" or p.startswith("/studio/"):
        if p == "/studio/zugang":
            return None                 # prueft selbst schaerfer: nur localhost
        abgewiesen = _studio_wache()
        # Die SEITE wird mit einer Seite abgewiesen, nicht mit einem JSON.
        # Der Startbildschirm-Eintrag auf dem Handy startet unter ``/studio``
        # ohne ``?t=`` -- ein Token gehoert nicht in ein Manifest, das jeder
        # lesen kann. Wer hier landet, soll es einmal eintragen koennen statt
        # eine Fehlermeldung anzusehen, deren Ursache er nicht kennt.
        if abgewiesen is not None and p == "/studio":
            return Response(_STUDIO_TOKENSEITE, status=401,
                            mimetype="text/html; charset=utf-8")
        return abgewiesen
    if p == "/agent" or p.startswith("/agent/"):
        if (request.args.get("kopf") or "").strip().lower() == "studio":
            return _studio_wache()
    return None


@app.route("/studio")
def studio_seite():
    return send_from_directory(os.path.dirname(__file__), "ema_studio.html")


@app.route("/agent_gemein.js")
def studio_gemein():
    """Was ``ema_agent.html`` und ``ema_studio.html`` gemeinsam haben.

    Aufnahme, Mitlaufen, Stoppuhr, Archivwiedergabe und die Kopfklammer -- rund
    350 Zeilen, die als zweite Abschrift beim ersten Fehlerbericht auseinander
    liefen. Eine Datei, zwei Seiten.
    """
    antwort = send_from_directory(os.path.dirname(__file__), "agent_gemein.js")
    antwort.headers["Cache-Control"] = "no-cache"
    return antwort


@app.route("/ema_laeufer.js")
def laeufer_js():
    """Der Zeichner fuer die Laeufer OHNE Magnete (ASM/EESM/GSM/SynRM).

    Eine eigene Datei und nicht in ``ema.html``: die Seite ist 816 kB, und was
    dazukommt, soll sie nicht weiter aufblaehen. Vor allem aber steht darin
    KEINE Geometrie -- die kommt aus ``/laeuferbild``.
    """
    antwort = send_from_directory(os.path.dirname(__file__), "ema_laeufer.js")
    antwort.headers["Cache-Control"] = "no-cache"
    return antwort


@app.route("/laeuferbild", methods=["POST"])
def laeuferbild():
    """Zeichenteile des Laeufers fuer die Live-Leinwand.

    POST und nicht GET, weil die Geometrie ein ganzes Dict ist und nicht in
    eine Abfragezeichenkette gehoert. Gerechnet wird hier **nichts**:
    ``ema_laeuferbild`` wandelt nur um, was ``ema_asm``/``ema_eesm_cad``/
    ``ema_gsm``/``ema_topology`` ohnehin liefern.

    Die PSM bekommt eine leere Liste — ihre Magnete zeichnet die Seite weiter
    aus ihrer eigenen, mit ``test_topology.py`` festgenagelten Fassung.
    """
    try:
        import ema_laeuferbild
        data = request.get_json(force=True, silent=True) or {}
        geom = data.get("geom") or {}
        if not geom:
            return jsonify({"error": "kein geom"}), 400
        axial = data.get("axial_len") or geom.get("axialLen") or 80.0
        erg = ema_laeuferbild.teile(geom, float(axial))
        # **Laeuft dieser Prozess noch mit dem Code, der auf der Platte liegt?**
        # Python laedt ein Modul EINMAL; das `import` oben sieht danach aus, als
        # hole es die Datei frisch, und tut es nicht. Wer waehrend eines
        # laufenden Servers eine Zeichendatei aendert, bekommt im Browser weiter
        # die alte Fassung -- ohne dass irgendetwas widerspricht. Gemessen und
        # zweimal am selben Tag gemeldet (s. `ema_werkzeugstand.geladen_veraltet`).
        try:
            import ema_werkzeugstand
            erg["server_veraltet"] = ema_werkzeugstand.veraltet_text(
                ema_werkzeugstand.geladen_veraltet())
        except Exception:                                    # noqa: BLE001
            pass
        return jsonify(erg)
    except Exception as e:                                   # noqa: BLE001
        # Ein Zeichner darf die Oberflaeche nicht anhalten: die Leinwand
        # zeichnet ohne Teile den nackten Laeufer weiter.
        return jsonify({"error": f"{type(e).__name__}: {e}", "teile": [],
                        "staender": [], "n_teile": 0}), 200


@app.route("/studio/zugang")
def studio_zugang():
    """Einstiegsadresse, Token und QR -- NUR von diesem Rechner aus.

    Sonst holte sich jeder im WLAN das Token ab und die Sperre waere eine
    Attrappe (derselbe Grund wie bei ``/m/zugang``).
    """
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return jsonify({"error": "nur lokal abrufbar"}), 403
    import ema_mobil
    port = request.host.split(":")[-1]
    try:
        port = int(port)
    except ValueError:
        port = 5000
    url = ema_mobil.studio_url(port)
    return jsonify({"url": url, "token": ema_mobil.token(),
                    "lan": ema_mobil.lan_adresse(),
                    # ``None``, wenn weder segno noch qrcode da ist. Die Seite
                    # zeigt dann die Adresse im Klartext -- ein halb richtiger
                    # QR waere schlimmer als keiner.
                    "qr": ema_mobil.qr_matrix(url)})


@app.route("/studio/material")
def studio_material():
    """Woraus ein Beitrag gebaut werden kann: Bilder und Aufnahmen."""
    import ema_beitrag
    pid = str(request.args.get("projekt") or "last")
    mat = ema_beitrag.material(pid)
    if not mat.get("ok"):
        return jsonify(mat), 404
    return jsonify({"ok": True, "projekt": mat["projekt"],
                    "bilder": [{"datei": b["datei"], "unter": b["unter"],
                                "url": f"/agent/bild/{mat['projekt']}/"
                                       f"{b['unter']}/{b['datei']}"}
                               for b in mat["bilder_alle"]],
                    "vorwahl": [b["datei"] for b in mat["bilder"]],
                    "kennwerte": mat["kennwerte"],
                    "aufnahmen": [{"datei": a["datei"], "mb": a["mb"],
                                   "clips": a["clips"]}
                                  for a in mat["aufnahmen"]]})


@app.route("/studio/beitrag", methods=["POST", "OPTIONS"])
def studio_beitrag():
    """Den Entwurf bauen -- dasselbe Modul wie ``cae_cli.py beitrag``."""
    if request.method == "OPTIONS":
        return ("", 204)
    import ema_beitrag
    d = request.get_json(silent=True) or {}
    pid = str(d.get("projekt") or "last")
    kanal = str(d.get("kanal") or "instagram")
    erg = ema_beitrag.erzeugen(
        pid, kanal,
        bilder=[str(b) for b in (d.get("bilder") or [])] or None,
        ton=str(d.get("ton") or "sachlich"),
        sprache=str(d.get("sprache") or "de"),
        ablage=bool(d.get("ablage", True)))
    if not erg.get("ok"):
        return jsonify(erg), 400
    erg["text"] = ema_beitrag.als_text(erg)
    erg.pop("roh", None)
    return jsonify(erg)



@app.after_request
def cors(r):
    r.headers["Access-Control-Allow-Origin"] = "*"
    r.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Mobil-Token"
    return r


try:
    import ema_sprache
    ema_sprache.registriere(app)
except Exception as _e_spr:
    print(f"  (Sprachmodul nicht registriert: {_e_spr})")


if __name__ == "__main__":
    print("=" * 50)
    print("E-Maschinen Analyse-Server")
    print("→  http://localhost:5000")
    print("=" * 50)
    try:
        import ema_mobil
        print(ema_mobil.zugang_text(5000))
        try:
            import ema_sprache
            hp = ema_sprache.starte_https_nebenserver(app, 5443)
            if hp:
                print(f"  🎙️ Smartphone-Sprach-HTTPS: https://{ema_mobil.lan_adresse()}:{hp}/m?t={ema_mobil.token()}")
        except Exception as _e_tls:
            print(f"  (HTTPS-Sprachserver nicht gestartet: {_e_tls})")
    except Exception as _e:
        print(f"  (Handy-Zugang nicht verfuegbar: {_e})")
    # Den Dateistand JETZT merken -- spaeter ist es zu spaet, dann steht die
    # Datei schon anders auf der Platte und der Vergleich saehe frisch aus.
    try:
        import ema_werkzeugstand
        ema_werkzeugstand.geladen_veraltet()
    except Exception:                                        # noqa: BLE001
        pass
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
