"""Flask-Blueprint für Berichte, Vergleichsberichte und den einheitlichen LLM-Katalog.

Ausgelagert aus ``server.py``, damit alle Berichtswege (Einzelbericht, Experten-Gremium,
Vergleichsbericht, Abbruch, Status, Download, RAG-Markdown, ``/llm/modelle``) an einer
Stelle gepflegt werden und dasselbe ``_report_state`` teilen.
"""

from __future__ import annotations

import os
import threading
import time
import traceback
from typing import Callable

from flask import Blueprint, jsonify, request, send_file


def create_report_blueprint(
    *,
    projects_root: str,
    report_state: dict,
    safe_name: Callable[[str], bool],
    latest_report: Callable[[str], str | None],
    default_model: str,
) -> Blueprint:
    """Erstellt den Report-/LLM-Blueprint und teilt ``report_state`` mit ``server.py``."""
    bp = Blueprint("ema_reports", __name__)
    abort_flag = {"v": False}

    def _is_aborted() -> bool:
        return bool(abort_flag["v"])

    # ── Einheitlicher Modell- und Gremiumskatalog ───────────────────────────

    @bp.route("/llm/modelle")
    def llm_modelle():
        """Eine gemeinsame Quelle für alle Modell-Dropdowns (Kopfzeile, Projekt, Vergleich)."""
        import ema_modelle
        from ema_report import DEFAULT_MODEL, DEFAULT_NUM_CTX, DEFAULT_NUM_PREDICT
        from ema_experts import experten_uebersicht
        return jsonify({
            "default_model": DEFAULT_MODEL,
            "num_ctx": DEFAULT_NUM_CTX,
            "num_predict": DEFAULT_NUM_PREDICT,
            "bevorzugt": list(ema_modelle.BEVORZUGT),
            "modelle": ema_modelle.arbeitsmodelle(),
            "experten": experten_uebersicht(),
        })

    # ── Abbruch & Status ────────────────────────────────────────────────────

    @bp.route("/report/abort", methods=["POST"])
    def abort_report():
        """Bricht einen laufenden Einzel- oder Vergleichsbericht zwischen Schritten ab."""
        if report_state.get("status") != "running":
            return jsonify({"status": report_state.get("status", "idle"), "aborted": False})
        abort_flag["v"] = True
        report_state["log"].append("⏹ Abbruch angefordert — beende nach aktuellem Schritt…")
        return jsonify({"status": "aborting", "aborted": True})

    @bp.route("/report/status")
    def report_status():
        return jsonify({
            "status":     report_state["status"],
            "progress":   report_state["progress"],
            "log":        report_state["log"][-30:],
            "project_id": report_state.get("project_id"),
            "mode":       report_state.get("mode"),
            "model":      report_state.get("model"),
            "qs_verdict": report_state.get("qs_verdict"),
            "expert_avg": report_state.get("expert_avg"),
            "aborted":    report_state.get("status") == "aborted",
            "has_pdf":    bool(report_state.get("pdf_path") and
                               os.path.exists(report_state["pdf_path"])),
            "has_rag_md": bool(report_state.get("rag_md_path") and
                               os.path.exists(report_state["rag_md_path"])),
        })

    # ── Einzelprojekt-Bericht (Standard / Experten-Gremium + QS) ────────────

    @bp.route("/project/<pid>/report", methods=["POST"])
    def make_report(pid: str):
        if not safe_name(pid):
            return jsonify({"error": "ungültiger Projektname"}), 403
        proj = os.path.join(projects_root, pid)
        if not os.path.isdir(proj):
            return jsonify({"error": "Projekt nicht gefunden"}), 404
        if report_state["status"] == "running":
            return jsonify({"error": "Berichtgenerierung läuft bereits"}), 409

        body           = request.get_json(silent=True) or {}
        model          = (body.get("model") or "").strip() or default_model
        mode           = body.get("mode", "standard")
        expert_model   = (body.get("expert_model") or "").strip() or None
        panel_keys     = body.get("panel_keys") if "panel_keys" in body else body.get("expert_keys")
        synthese       = body.get("synthese", None)
        synthese_model = (body.get("synthese_model") or "").strip() or None
        qs             = body.get("qs", None)
        qs_model       = (body.get("qs_model") or "").strip() or None
        resume         = bool(body.get("resume", False))

        abort_flag["v"] = False
        report_state.update({
            "status": "running", "progress": 0, "log": [],
            "pdf_path": None, "rag_md_path": None,
            "project_id": pid, "mode": mode,
            "model": model, "qs_verdict": None, "expert_avg": None,
        })

        def _cb(msg, pct):
            report_state["log"].append(msg)
            if pct is not None:
                report_state["progress"] = int(pct)

        def _run_report():
            from ema_experts import ReportAborted
            try:
                if mode == "agentic":
                    from ema_report import generate_report_agentic
                    r = generate_report_agentic(
                        proj, model=model, expert_model=expert_model, progress_cb=_cb,
                        panel_keys=panel_keys, synthese=synthese,
                        synthese_model=synthese_model, qs=qs, qs_model=qs_model,
                        resume=resume, abort_cb=_is_aborted)
                    report_state["expert_avg"] = r.get("expert_avg")
                    report_state["qs_verdict"] = r.get("qs_verdict")
                else:
                    from ema_report import generate_report
                    r = generate_report(proj, model=model, progress_cb=_cb)
                report_state["pdf_path"] = r["pdf"]
                report_state["rag_md_path"] = r.get("rag_md")
                # Nur der letzte Bericht bleibt im Projekt; der andere geht in den Papierkorb.
                _keep = os.path.basename(r["pdf"])
                for _other in ("bericht.pdf", "bericht_agentisch.pdf"):
                    _op = os.path.join(proj, _other)
                    if _other != _keep and os.path.exists(_op):
                        try:
                            import ema_ablage
                            ema_ablage.entsorgen(
                                _op, f"durch {_keep} ersetzt", bestaetigt=True,
                                project_dir=proj)
                        except Exception:
                            pass
                report_state["status"] = "done"
                report_state["progress"] = 100
                # Projektakte aktualisieren (inkl. QS-Verdict & Gremiums-Durchschnitt).
                try:
                    import ema_projekt
                    patch = {
                        "status": "berichtet",
                        "assets": {"report": _keep},
                    }
                    if mode == "agentic":
                        patch["report_qs"] = {
                            "verdict": report_state.get("qs_verdict"),
                            "expert_avg": report_state.get("expert_avg"),
                            "model": model,
                            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        }
                    ema_projekt.update(proj, **patch)
                    note = ""
                    if report_state.get("qs_verdict"):
                        note = f"QS: {report_state['qs_verdict']}"
                    if report_state.get("expert_avg") is not None:
                        note = (note + " · " if note else "") + f"Ø {report_state['expert_avg']}/10"
                    ema_projekt.append_evolution(proj, {
                        "action": "report", "ref": _keep, "note": note,
                    })
                except Exception:
                    pass
            except ReportAborted as ab:
                report_state["log"].append(f"⏹ {ab} (Zwischenstand gesichert)")
                report_state["status"] = "aborted"
            except Exception as e:
                report_state["log"].append(
                    f"FATAL: {e}\n{traceback.format_exc()[:400]}")
                report_state["status"] = "error"

        threading.Thread(target=_run_report, daemon=True).start()
        return jsonify({"status": "started", "project": pid,
                        "model": model, "mode": mode}), 202

    @bp.route("/project/<pid>/report/download")
    def download_report(pid: str):
        if not safe_name(pid):
            return "", 403
        mode = request.args.get("mode", "standard")
        if mode == "latest":
            fname = latest_report(os.path.join(projects_root, pid)) or "bericht.pdf"
        else:
            fname = "bericht_agentisch.pdf" if mode == "agentic" else "bericht.pdf"
        pdf = os.path.join(projects_root, pid, fname)
        if not os.path.exists(pdf):
            for fallback in ("bericht_agentisch.pdf", "bericht.pdf"):
                alt = os.path.join(projects_root, pid, fallback)
                if os.path.exists(alt):
                    pdf = alt
                    fname = fallback
                    break
            else:
                return jsonify({"error": "Bericht noch nicht erzeugt"}), 404
        return send_file(pdf, as_attachment=True, download_name=f"{pid}_{fname}")

    @bp.route("/project/<pid>/report/rag_md")
    def download_report_rag_md(pid: str):
        """Download the value-free RAG markdown (bericht_rag.md) of a project."""
        if not safe_name(pid):
            return "", 403
        path = os.path.join(projects_root, pid, "bericht_rag.md")
        if not os.path.exists(path):
            return jsonify({"error": "RAG-Markdown noch nicht erzeugt"}), 404
        return send_file(path, as_attachment=True, download_name=f"{pid}_bericht_rag.md")

    @bp.route("/project/<pid>/report/rag_md/add", methods=["POST"])
    def add_report_rag_md(pid: str):
        """Add the project's value-free RAG markdown to the knowledge base (category 'doku')."""
        if not safe_name(pid):
            return jsonify({"error": "ungültiger Projektname"}), 403
        path = os.path.join(projects_root, pid, "bericht_rag.md")
        if not os.path.exists(path):
            return jsonify({"error": "RAG-Markdown noch nicht erzeugt"}), 404
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            import ema_rag
            res = ema_rag.add_text(text, title=f"Auslegungsbericht {pid}", category="doku")
            return jsonify({"status": "added", **(res if isinstance(res, dict) else {})})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Vergleichsbericht (mehrere Varianten → ein PDF) ─────────────────────

    @bp.route("/compare/report", methods=["POST"])
    def compare_report():
        if report_state["status"] == "running":
            return jsonify({"error": "Berichtgenerierung läuft bereits"}), 409
        body = request.get_json(force=True) or {}
        ids = [i.strip() for i in body.get("ids", []) if safe_name(str(i).strip())]
        if len(ids) < 2:
            return jsonify({"error": "Mindestens 2 Projekte wählen"}), 400
        ids = ids[:10]
        model          = (body.get("model") or "").strip() or default_model
        expert_model   = (body.get("expert_model") or "").strip() or None
        panel_keys     = body.get("panel_keys") if "panel_keys" in body else body.get("expert_keys")
        synthese       = body.get("synthese", None)
        synthese_model = (body.get("synthese_model") or "").strip() or None
        qs             = body.get("qs", None)
        qs_model       = (body.get("qs_model") or "").strip() or None
        resume         = bool(body.get("resume", False))
        agentic        = bool(body.get("agentic")) or body.get("mode") == "agentic"

        out_dir = os.path.join(projects_root, "_comparisons",
                               time.strftime("%Y%m%d_%H%M%S"))
        os.makedirs(out_dir, exist_ok=True)
        abort_flag["v"] = False
        report_state.update({
            "status": "running", "progress": 0, "log": [],
            "pdf_path": None, "rag_md_path": None,
            "project_id": os.path.basename(out_dir),
            "mode": "comparison", "model": model,
            "qs_verdict": None, "expert_avg": None,
        })

        def _cb(msg, pct):
            report_state["log"].append(msg)
            if pct is not None:
                report_state["progress"] = int(pct)

        def _run_cmp():
            from ema_experts import ReportAborted
            try:
                if agentic:
                    from ema_report import generate_comparison_report_agentic
                    r = generate_comparison_report_agentic(
                        ids, projects_root, out_dir, model=model,
                        expert_model=expert_model, progress_cb=_cb,
                        panel_keys=panel_keys, synthese=synthese,
                        synthese_model=synthese_model, qs=qs, qs_model=qs_model,
                        resume=resume, abort_cb=_is_aborted)
                    report_state["expert_avg"] = r.get("expert_avg")
                    report_state["qs_verdict"] = r.get("qs_verdict")
                else:
                    from ema_report import generate_comparison_report
                    r = generate_comparison_report(ids, projects_root, out_dir,
                                                   model=model, progress_cb=_cb)
                report_state["pdf_path"] = r["pdf"]
                report_state["status"] = "done"
                report_state["progress"] = 100
            except ReportAborted as ab:
                report_state["log"].append(f"⏹ {ab} (Zwischenstand gesichert)")
                report_state["status"] = "aborted"
            except Exception as e:
                report_state["log"].append(f"FATAL: {e}\n{traceback.format_exc()[:400]}")
                report_state["status"] = "error"

        threading.Thread(target=_run_cmp, daemon=True).start()
        return jsonify({"status": "started", "ids": ids, "model": model}), 202

    @bp.route("/compare/report/download")
    def compare_report_download():
        pdf = report_state.get("pdf_path")
        if report_state.get("mode") != "comparison" or not pdf or not os.path.exists(pdf):
            return jsonify({"error": "Kein Vergleichsbericht erzeugt"}), 404
        return send_file(pdf, as_attachment=True, download_name="vergleichsbericht.pdf")

    return bp
