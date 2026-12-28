"""Autonomer Hintergrund-Orchestrator für VKN-Fachsubagenten (DIN 69900 / REFA).

Führt die im Projekt-VKN (``ema_vkn.py``) definierten Fachrollen vollautomatisch
im Hintergrund aus — ohne manuelles Weiterklicken:

- **Jeder Ingenieurs-Knoten** (Ziel, Konzept, Elmag & Blechpaket, Mechanik & Rotor,
  Kühlung & Thermik, 3D-Elmer) startet als **eigener, frischer PI-Subagent**
  (``pi --mode json --print --no-session --append-system-prompt <rolle>``) mit
  engem Fachkontext, damit das 100k-Kontextfenster sauber bleibt.
- **Deterministische Stufen** (Leistungselektronik-Bau ``V60-PLATINE``,
  Sicherheits- & Wissensgraph-Gate ``V70-QS`` sowie der Schnellmodus
  ``engine="direkt"``) laufen direkt über die lokalen CAE-/ECAD-Module.
- **Automatische Gate-Prüfung & Konvergenzschleifen:** Nach jedem Knoten prüft
  ``ema_vkn.evaluate_node_gate()`` die realen Projektdateien auf der Platte,
  löst bei Grenzwertverletzung automatisch ``LOOP-01`` / ``LOOP-02`` / ``LOOP-03``
  aus (bis ``max_iter``), aktualisiert ``vkn.json``, ``wissen.json`` und
  ``charts/vkn_status.png`` und geht sofort zum nächsten ``startbereit``-Knoten.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any

import ema_vkn as VKN


HIER = os.path.dirname(os.path.abspath(__file__))
WURZEL = os.path.dirname(HIER)


def _ts() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


def _snapshot_charts(project_dir: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for unter in ("charts", "cad_images"):
        d = os.path.join(project_dir, unter)
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if fn.lower().endswith(".png"):
                fp = os.path.join(d, fn)
                try:
                    out[f"{unter}/{fn}"] = os.path.getmtime(fp)
                except OSError:
                    pass
    return out


class VknAutopilot:
    """Hintergrund-Lauf für genau ein CAE-Projekt."""

    def __init__(
        self,
        project_dir: str,
        *,
        scope: str = "standard",
        engine: str = "auto",
        model: str = "",
        goal: str = "",
        single_node: str | None = None,
        sketch_port: int = 8765,
    ) -> None:
        self.project_dir = os.path.abspath(project_dir)
        self.pid = os.path.basename(self.project_dir)
        self.scope = scope if scope in VKN.SCOPES else "standard"
        self.engine = engine if engine in ("auto", "direkt") else "auto"
        self.model = model
        self.goal = (goal or "").strip()
        self.single_node = single_node or None
        self.sketch_port = int(sketch_port)

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self.running = False
        self.finished = False
        self.active_node = ""
        self.active_role = ""
        self.events: list[dict[str, Any]] = []
        self._seen_charts = _snapshot_charts(self.project_dir)

    def _emit(
        self,
        art: str,
        *,
        symbol: str = "•",
        knoten: str = "VKN",
        rolle: str = "",
        text: str = "",
        bild: str = "",
        url: str = "",
    ) -> None:
        ev = {
            "zeit": _ts(),
            "art": art,
            "symbol": symbol,
            "knoten": knoten,
            "rolle": rolle,
            "text": text,
            "bild": bild,
            "url": url,
        }
        with self._lock:
            self.events.append(ev)
            if len(self.events) > 250:
                self.events = self.events[-250:]
        self._save_live()

    def _save_live(self) -> None:
        path = os.path.join(self.project_dir, "vkn_live.json")
        payload = {
            "pid": self.pid,
            "running": self.running,
            "finished": self.finished,
            "scope": self.scope,
            "engine": self.engine,
            "active_node": self.active_node,
            "active_role": self.active_role,
            "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "events": self.events[-80:],
        }
        tmp = f"{path}.tmp.{os.getpid()}"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        except OSError:
            pass

    def _emit_new_charts(self, node_id: str, rolle: str) -> None:
        now = _snapshot_charts(self.project_dir)
        for rel, mt in sorted(now.items(), key=lambda kv: kv[1]):
            prev = self._seen_charts.get(rel, 0.0)
            if mt > prev + 1e-4:
                self._seen_charts[rel] = mt
                unter, fn = rel.split("/", 1)
                self._emit(
                    "bild",
                    symbol="🖼",
                    knoten=node_id,
                    rolle=rolle,
                    text=f"Neue Grafik: {rel}",
                    bild=f"/agent/bild/{self.pid}/{unter}/{fn}",
                )

    def _render_status_chart(self, vkn: dict[str, Any]) -> None:
        try:
            out = os.path.join(self.project_dir, "charts", "vkn_status.png")
            VKN.render_vkn_status_png(vkn, out)
            # Im eigenen Feed nicht spammen, aber für das Agenten-Lauffenster aktualisiert
            self._seen_charts["charts/vkn_status.png"] = os.path.getmtime(out)
        except Exception:
            pass

    def start(self) -> None:
        self.running = True
        self.finished = False
        self._thread = threading.Thread(target=self._run_loop, name=f"vkn-{self.pid}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._emit("stop", symbol="⛔", knoten=self.active_node or "VKN", text="Abbruch durch Nutzer angefordert.")

    def status_dict(self, ab: int = 0) -> dict[str, Any]:
        vkn = VKN.sync_from_project(
            self.project_dir,
            scope=self.scope,
            active_node=self.active_node if self.running else None,
            save=False,
        )
        with self._lock:
            ab_i = max(0, min(int(ab), len(self.events)))
            slice_ev = list(self.events[ab_i:])
            nxt = len(self.events)
        return {
            "ok": True,
            "pid": self.pid,
            "running": self.running,
            "finished": self.finished,
            "scope": self.scope,
            "engine": self.engine,
            "active_node": self.active_node,
            "active_role": self.active_role,
            "events": slice_ev,
            "next_idx": nxt,
            "vkn": vkn,
        }

    # ── Haupt-Orchestrierungsschleife im Hintergrund ────────────────────────
    def _run_loop(self) -> None:
        try:
            self._emit(
                "start",
                symbol="🚀",
                knoten="VKN",
                text=(
                    f"Hintergrund-Autopilot gestartet · Projekt={self.pid} · "
                    f"Scope={self.scope} · Modus={self.engine}"
                    + (f" · Einzelknoten={self.single_node}" if self.single_node else "")
                ),
            )
            if self.goal:
                self._append_goal_to_auftrag(self.goal)

            vkn = VKN.sync_from_project(self.project_dir, scope=self.scope, save=True)
            self._render_status_chart(vkn)

            max_steps = 1 if self.single_node else 18
            step_no = 0
            attempted_no_progress: dict[str, int] = {}
            last_gate_feedback: dict[str, str] = {}

            while not self._stop.is_set() and step_no < max_steps:
                step_no += 1
                vkn = VKN.sync_from_project(self.project_dir, vkn, scope=self.scope, save=True)
                kmap = {k["id"]: k for k in vkn["knoten"]}

                if self.single_node:
                    if self.single_node not in kmap:
                        self._emit("fehler", symbol="⚠", knoten=self.single_node, text="Knoten im VKN nicht gefunden.")
                        break
                    target = kmap[self.single_node]
                else:
                    ready = VKN.next_ready_nodes(vkn)
                    if not ready:
                        break
                    target = ready[0]

                nid = target["id"]
                rolle = target["rolle"]
                if attempted_no_progress.get(nid, 0) >= 2 and not self.single_node:
                    self._emit(
                        "fehler", symbol="⚠", knoten=nid, rolle=rolle,
                        text=f"Knoten {nid} nach 2 Anläufen weiterhin nicht gate-konform — Autopilot hält ehrlich an.",
                    )
                    break

                self.active_node = nid
                self.active_role = rolle
                vkn = VKN.sync_from_project(self.project_dir, vkn, scope=self.scope, active_node=nid, save=True)
                self._render_status_chart(vkn)
                self._emit(
                    "knoten_start", symbol="⚙", knoten=nid, rolle=rolle,
                    text=f"Starte {rolle} für '{target['name']}'\nWerkzeuge: {target['werkzeug']}",
                )

                use_direct = (self.engine == "direkt") or bool(target.get("auto_direkt"))
                ok_exec, out_note = (
                    self._run_direct_node(nid, rolle, vkn)
                    if use_direct
                    else self._run_pi_subagent(nid, rolle, vkn, gate_feedback=last_gate_feedback.get(nid, ""))
                )
                # Bild-Garantie nach V20-ELMAG: falls meta.json existiert, aber noch kein
                # Magnetfeldlinien-Bild vorliegt, automatisch ein schnelles feldbild rendern!
                if nid == "V20-ELMAG" and os.path.isfile(os.path.join(self.project_dir, "meta.json")):
                    cdir = os.path.join(self.project_dir, "charts")
                    has_feld = os.path.isdir(cdir) and any(f.startswith("feld_") and f.endswith(".png") for f in os.listdir(cdir))
                    if not has_feld and not self._stop.is_set():
                        self._emit("werkzeug", symbol="🎨", knoten=nid, rolle=rolle,
                                   text="Erzeuge automatisch hochauflösende Magnetfeldlinien-Bilder (feldbild)…")
                        self._run_cli(["feldbild", "--from-project", self.pid, "--projekt", self.pid,
                                       "--ansicht", "linien,pol", "--n", "320"], timeout_s=120)
                self._emit_new_charts(nid, rolle)

                if self._stop.is_set():
                    break

                # Deterministische Gate-Prüfung auf Basis realer Projektdateien
                gate = VKN.evaluate_node_gate(self.project_dir, nid)
                if gate["passed"]:
                    # Aktive Feedback-Loops auf diesen Knoten wieder schließen
                    for lp in vkn.get("feedback_loops", []):
                        if lp.get("von") == nid or lp.get("nach") == nid:
                            if lp.get("nach") == nid:
                                lp["aktiv"] = False
                            if lp.get("von") == nid and gate["passed"]:
                                lp["aktiv"] = False
                    kmap[nid]["status"] = "erledigt"
                    kmap[nid]["gate_ergebnis"] = gate["summary"]
                    attempted_no_progress[nid] = 0
                    last_gate_feedback.pop(nid, None)
                    self._emit(
                        "gate_ok", symbol="✅", knoten=nid, rolle=rolle,
                        text=f"Gate bestanden: {gate['summary']}" + (f"\n{out_note}" if out_note else ""),
                    )
                else:
                    attempted_no_progress[nid] = attempted_no_progress.get(nid, 0) + 1
                    last_gate_feedback[nid] = gate["summary"]
                    loop_id = gate.get("loop_id")
                    if loop_id and not self.single_node:
                        self._trigger_feedback_loop(vkn, loop_id, gate["violations"])
                    else:
                        self._emit(
                            "fehler", symbol="⚠", knoten=nid, rolle=rolle,
                            text=f"Gate noch offen (Versuch {attempted_no_progress[nid]}/2): {gate['summary']}" + (f"\n{out_note}" if out_note else ""),
                        )

                self.active_node = ""
                self.active_role = ""
                vkn = VKN.sync_from_project(self.project_dir, vkn, scope=self.scope, save=True)
                self._render_status_chart(vkn)

            final_vkn = VKN.sync_from_project(self.project_dir, scope=self.scope, save=True)
            self._render_status_chart(final_vkn)
            sc = (final_vkn.get("meta") or {}).get("status_counts") or {}
            self._emit(
                "fertig", symbol="🏁", knoten="VKN",
                text=(
                    f"VKN-Autopilot beendet · Erledigt: {sc.get('erledigt', 0)} · "
                    f"Startbereit: {sc.get('startbereit', 0)} · "
                    f"Nachgefordert: {sc.get('nachgefordert', 0)}"
                ),
                bild=f"/agent/bild/{self.pid}/charts/vkn_status.png",
            )
        except Exception as e:
            self._emit("fehler", symbol="❌", knoten=self.active_node or "VKN", text=f"Unerwarteter Fehler: {e}")
        finally:
            self.active_node = ""
            self.active_role = ""
            self.running = False
            self.finished = True
            self._save_live()

    def _append_goal_to_auftrag(self, goal: str) -> None:
        ap = os.path.join(self.project_dir, "AUFTRAG.md")
        try:
            txt = ""
            if os.path.isfile(ap):
                with open(ap, encoding="utf-8", errors="replace") as f:
                    txt = f.read()
            if goal in txt:
                return
            ts = datetime.datetime.now().strftime("%Y-%m-%d")
            entry = f"\n- **{ts}** (VKN-Autopilot) — {goal}\n"
            if not txt:
                txt = f"# Auftrag — {self.pid}\n\n## Ziel\n{entry}"
            elif "## Ziel\n\n_noch nicht festgehalten_" in txt:
                txt = txt.replace("## Ziel\n\n_noch nicht festgehalten_", "## Ziel\n" + entry, 1)
            else:
                txt = txt.rstrip() + "\n" + entry
            with open(ap, "w", encoding="utf-8") as f:
                f.write(txt)
        except OSError:
            pass

    def _trigger_feedback_loop(self, vkn: dict[str, Any], loop_id: str, violations: list[str]) -> None:
        lp = next((x for x in vkn.get("feedback_loops", []) if x["id"] == loop_id), None)
        if not lp:
            return
        reason = "; ".join(violations)[:300] or lp["kriterium"]
        lp["iter"] = int(lp.get("iter", 0)) + 1
        lp["letzter_grund"] = reason
        max_it = int(lp.get("max_iter", 2))
        if lp["iter"] <= max_it:
            lp["aktiv"] = True
            for k in vkn["knoten"]:
                if k["id"] == lp["nach"]:
                    k["status"] = "nachgefordert"
            self._emit(
                "loop", symbol="↺", knoten=loop_id, rolle=f"{lp['von']} → {lp['nach']}",
                text=f"Konvergenzschleife {loop_id} ausgelöst (Runde {lp['iter']}/{max_it}):\n{reason}",
            )
        else:
            lp["aktiv"] = False
            self._emit(
                "fehler", symbol="🛑", knoten=loop_id,
                text=f"Konvergenzschleife {loop_id} nach {max_it} Runden abgebrochen (Ziel nicht erreichbar): {reason}",
            )
            try:
                import ema_wissensgraph as WG
                WG.add_manual_node(
                    self.project_dir, typ="Befund",
                    titel=f"{loop_id} Konvergenzgrenze ({max_it} Runden): {reason[:80]}",
                    auszug=reason, status="offen", link_to="BT-MOTOR", link_typ="betrifft",
                )
            except Exception:
                pass
        VKN.save_vkn(self.project_dir, vkn)

    # ── Deterministische Direktausführung (schnell & offline-testbar) ───────
    def _run_cli(self, cli_args: list[str], timeout_s: int = 180) -> tuple[int, str]:
        cmd = [sys.executable, os.path.join(HIER, "cae_cli.py")] + cli_args
        try:
            proc = subprocess.Popen(
                cmd, cwd=HIER, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self._proc = proc
            out, _ = proc.communicate(timeout=timeout_s)
            return proc.returncode, (out or "").strip()
        except subprocess.TimeoutExpired:
            if self._proc:
                self._proc.kill()
            return 124, f"Zeitüberschreitung nach {timeout_s} s"
        except OSError as e:
            return 1, str(e)
        finally:
            self._proc = None

    def _run_direct_node(self, node_id: str, rolle: str, vkn: dict[str, Any]) -> tuple[bool, str]:
        if node_id == "V00-ZIEL":
            self._append_goal_to_auftrag(self.goal or "VKN-Auslegung gestartet (Ziele & Randbedingungen prüfen)")
            return True, "AUFTRAG.md aktualisiert"

        if node_id == "V10-KONZEPT":
            code, out = self._run_cli(["umrichter", "--from-project", self.pid])
            self._emit("werkzeug", symbol="🔧", knoten=node_id, rolle=rolle, text=out[:1200])
            return code == 0, out[:240]

        if node_id == "V20-ELMAG":
            code, out = self._run_cli(["magnetschluss", "--from-project", self.pid])
            self._emit("werkzeug", symbol="🔧", knoten=node_id, rolle=rolle, text=out[:1200])
            return code == 0, out[:240]

        if node_id == "V30-MECH":
            code1, out1 = self._run_cli(["rotor-check", "--from-project", self.pid])
            self._emit("werkzeug", symbol="🔧", knoten=node_id, rolle=rolle, text=out1[:1000])
            code2, out2 = self._run_cli(["welle", "--from-project", self.pid])
            self._emit("werkzeug", symbol="🔧", knoten=node_id, rolle=rolle, text=out2[:1000])
            return (code1 == 0 or code2 == 0), (out1[:140] + " | " + out2[:140])

        if node_id == "V40-THERM":
            code, out = self._run_cli(["leistung", "--from-project", self.pid])
            self._emit("werkzeug", symbol="🔧", knoten=node_id, rolle=rolle, text=out[:1200])
            return code == 0, out[:240]

        if node_id == "V60-PLATINE":
            import ema_leistungselektronik as LE
            import ema_sketch_bridge as SB

            ok, err = SB.ensure_sketch_server_started(
                projects_root=os.path.dirname(self.project_dir),
                sketch_port=self.sketch_port,
            )
            if not ok:
                self._emit("fehler", symbol="⚠", knoten=node_id, rolle=rolle, text=f"Platinendesigner nicht gestartet: {err}")
                return False, err
            try:
                res = LE.execute_inverter_build(
                    self.project_dir, self.pid,
                    sketch_port=self.sketch_port,
                    layout_mode="tube_radial",
                    beautify=True, optimize_pcb=True, render_charts=True, step_delay_s=0.05,
                )
            except Exception as e:
                self._emit("fehler", symbol="⚠", knoten=node_id, rolle=rolle, text=str(e))
                return False, str(e)
            cl = res.get("inverter_class") or {}
            sp = res.get("specs") or {}
            summary = (
                f"Leistungselektronik {res.get('project_name')} ({cl.get('klasse', '')}, "
                f"{sp.get('v_dc_V', '?')} V / {sp.get('i_max_A', '?')} A, "
                f"{res.get('n_components', 0)} Bauteile, {res.get('n_wires', 0)} Leitungen)"
            )
            self._emit("werkzeug", symbol="🔌", knoten=node_id, rolle=rolle, text=summary, url=res.get("url") or "")
            # Ablage auch in rechnungen/ fuer Agenten-Lauffenster
            try:
                import ema_steckbrief
                ema_steckbrief.ablegen(
                    self.project_dir, "platine",
                    summary + f"\nPlatinendesigner: {res.get('url')}\nWissensgraph: /project/{self.pid}/wissensgraph",
                    daten=res, ok=True, befehl="vkn_autopilot V60-PLATINE",
                )
            except Exception:
                pass
            return True, summary

        if node_id == "V70-QS":
            code_s, out_s = self._run_cli(["sicherheit", "--from-project", self.pid])
            self._emit("werkzeug", symbol="🛡", knoten=node_id, rolle=rolle, text=out_s[:1200])
            import ema_wissensgraph as WG
            out_html = WG.export_html(self.project_dir, sketch_port=self.sketch_port)
            g = WG.collect_graph(self.project_dir, image_mode="server", sketch_port=self.sketch_port)
            diag = g["diagnose"]
            msg = (
                f"Wissensgraph exportiert ({os.path.basename(out_html)}): "
                f"{diag['knoten_gesamt']} Knoten, {diag['kanten_gesamt']} Kanten, "
                f"Befunde={len(diag['offene_befunde'])}"
            )
            self._emit("werkzeug", symbol="🕸", knoten=node_id, rolle=rolle, text=msg)
            return True, msg

        return False, f"Direkt-Ausführung für {node_id} nicht hinterlegt"

    # ── Isolierter Fach-Subagent via Headless PI (--mode json --print) ──────
    def _run_pi_subagent(
        self, node_id: str, rolle: str, vkn: dict[str, Any], *, gate_feedback: str = ""
    ) -> tuple[bool, str]:
        import ema_agent
        import ema_llm

        prog = ema_agent.pi_gefunden()
        if not prog:
            self._emit("werkzeug", symbol="ℹ", knoten=node_id, rolle=rolle,
                       text="PI-Binary nicht gefunden — weiche auf deterministischen Direkt-Lauf aus.")
            return self._run_direct_node(node_id, rolle, vkn)

        modell = self.model or ema_llm.DEFAULT_MODEL
        # Sicherstellen, dass lokale Ollama-Modelle im PI-Katalog registriert sind
        try:
            import ema_modelle
            k_pfad = os.path.expanduser("~/.pi/agent/models.json")
            kat = VKN._read_json(k_pfad) or {}
            oll_ids = {m.get("id") for m in ((kat.get("providers") or {}).get("ollama") or {}).get("models") or []}
            if modell not in oll_ids and ema_agent.anbieter_fuer(modell) == "ollama":
                ema_modelle.sync_ollama()
        except Exception:
            pass

        brief = VKN.build_subagent_brief(
            self.project_dir, vkn, node_id,
            user_goal=self.goal, gate_feedback=gate_feedback,
        )
        anbieter = ema_agent.anbieter_fuer(modell)
        cmd = [
            prog,
            "--provider", anbieter,
            "--model", modell,
            "--mode", "json",
            "--print",
            "--no-session",
            "--append-system-prompt", brief["system_prompt"],
            brief["task_prompt"],
        ]
        timeout_s = 2400 if node_id == "V50-EM3D" else 600
        self._emit(
            "werkzeug", symbol="🤖", knoten=node_id, rolle=rolle,
            text=f"Starte isolierten PI-Subagent ({modell}) · Timeout {timeout_s} s",
        )
        t0 = time.time()
        last_text_chunks: list[str] = []
        try:
            proc = subprocess.Popen(
                cmd, cwd=WURZEL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self._proc = proc
            assert proc.stdout is not None
            for raw in proc.stdout:
                if self._stop.is_set() or (time.time() - t0) > timeout_s:
                    proc.terminate()
                    break
                line = raw.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                typ = d.get("type")
                ev = d.get("assistantMessageEvent") or {}
                if ev.get("type") == "text_delta":
                    delta = str(ev.get("delta") or "")
                    if delta:
                        last_text_chunks.append(delta)
                elif typ == "tool_execution_start":
                    args = d.get("args") or {}
                    cmd_s = str(args.get("command") or json.dumps(args, ensure_ascii=False))[:320]
                    self._emit("werkzeug", symbol="🔧", knoten=node_id, rolle=rolle,
                               text=f"{d.get('toolName', 'tool')}: {cmd_s}")
                elif typ == "tool_execution_end":
                    res = d.get("result") or {}
                    stuecke = [c.get("text", "") for c in (res.get("content") or []) if c.get("type") == "text"]
                    txt = "\n".join(stuecke).strip()
                    if txt:
                        self._emit("werkzeug", symbol="✓" if not d.get("isError") else "⚠",
                                   knoten=node_id, rolle=rolle, text=txt[:900])
                    self._emit_new_charts(node_id, rolle)
            code = proc.wait(timeout=10)
            summary = "".join(last_text_chunks).strip()
            if summary:
                self._emit("text", symbol="💬", knoten=node_id, rolle=rolle, text=summary[:1200])
            return code == 0, summary[:300]
        except Exception as e:
            self._emit("fehler", symbol="⚠", knoten=node_id, rolle=rolle, text=f"Subagent-Fehler: {e}")
            return False, str(e)
        finally:
            self._proc = None


# ═══════════════════════════════════════════════════════════════════════════
# Lauf-Verwaltung & Flask-Blueprint: /project/<pid>/vkn*
# ═══════════════════════════════════════════════════════════════════════════

_RUNNERS: dict[str, VknAutopilot] = {}
_RUNNERS_LOCK = threading.Lock()


def get_runner(pid: str) -> VknAutopilot | None:
    with _RUNNERS_LOCK:
        return _RUNNERS.get(pid)


def start_autopilot(
    project_dir: str,
    *,
    scope: str = "standard",
    engine: str = "auto",
    model: str = "",
    goal: str = "",
    single_node: str | None = None,
    sketch_port: int = 8765,
) -> VknAutopilot:
    pid = os.path.basename(os.path.abspath(project_dir))
    with _RUNNERS_LOCK:
        old = _RUNNERS.get(pid)
        if old is not None and old.running:
            raise RuntimeError(f"Für Projekt '{pid}' läuft bereits ein VKN-Autopilot ({old.active_node}).")
        runner = VknAutopilot(
            project_dir,
            scope=scope,
            engine=engine,
            model=model,
            goal=goal,
            single_node=single_node,
            sketch_port=sketch_port,
        )
        _RUNNERS[pid] = runner
    runner.start()
    return runner


def stop_autopilot(pid: str) -> bool:
    r = get_runner(pid)
    if r is not None and r.running:
        r.stop()
        return True
    return False


def create_vkn_blueprint(
    *,
    projects_root: str,
    safe_name,
    default_model: str = "",
    sketch_port: int = 8765,
):
    from flask import Blueprint, Response, jsonify, request

    bp = Blueprint("vkn", __name__)

    def _pdir(pid: str) -> str | None:
        if not pid or not safe_name(pid):
            return None
        p = os.path.join(projects_root, pid)
        return p if os.path.isdir(p) else None

    @bp.route("/project/<pid>/vkn")
    def vkn_view(pid: str):
        pdir = _pdir(pid)
        if not pdir:
            return Response("Projekt nicht gefunden.", status=404, mimetype="text/plain")
        r = get_runner(pid)
        vkn = VKN.sync_from_project(
            pdir,
            active_node=r.active_node if (r and r.running) else None,
            save=True,
        )
        return Response(VKN.render_html(vkn, interactive=True), mimetype="text/html; charset=utf-8")

    @bp.route("/project/<pid>/vkn/data")
    def vkn_data(pid: str):
        pdir = _pdir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        scope = request.args.get("scope") or None
        r = get_runner(pid)
        vkn = VKN.sync_from_project(
            pdir,
            scope=scope,
            active_node=r.active_node if (r and r.running) else None,
            save=True,
        )
        return jsonify(vkn)

    @bp.route("/project/<pid>/vkn/status")
    def vkn_status(pid: str):
        pdir = _pdir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        ab = request.args.get("ab", 0, type=int)
        r = get_runner(pid)
        if r is not None:
            return jsonify(r.status_dict(ab=ab))
        vkn = VKN.sync_from_project(pdir, save=False)
        live = VKN._read_json(os.path.join(pdir, "vkn_live.json")) or {}
        evs = list(live.get("events") or [])
        ab_i = max(0, min(ab, len(evs)))
        return jsonify({
            "ok": True,
            "pid": pid,
            "running": False,
            "finished": bool(live.get("finished")),
            "active_node": "",
            "active_role": "",
            "events": evs[ab_i:],
            "next_idx": len(evs),
            "vkn": vkn,
        })

    @bp.route("/project/<pid>/vkn/auto_start", methods=["POST"])
    def vkn_auto_start(pid: str):
        pdir = _pdir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        body = request.get_json(silent=True) or {}
        try:
            runner = start_autopilot(
                pdir,
                scope=str(body.get("scope") or "standard"),
                engine=str(body.get("engine") or "auto"),
                model=str(body.get("model") or default_model or ""),
                goal=str(body.get("goal") or ""),
                single_node=str(body.get("node_id") or "").strip() or None,
                sketch_port=sketch_port,
            )
        except RuntimeError as e:
            return jsonify({"ok": False, "error": str(e)}), 409
        return jsonify({"ok": True, "pid": pid, "scope": runner.scope, "engine": runner.engine})

    @bp.route("/project/<pid>/vkn/auto_stop", methods=["POST"])
    def vkn_auto_stop(pid: str):
        if not _pdir(pid):
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        stopped = stop_autopilot(pid)
        return jsonify({"ok": True, "stopped": stopped})

    @bp.route("/project/<pid>/vkn/edge_action", methods=["POST"])
    def vkn_edge_action(pid: str):
        pdir = _pdir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        body = request.get_json(silent=True) or {}
        try:
            vkn = VKN.update_edge_status(
                pdir,
                von=str(body.get("von") or ""),
                nach=str(body.get("nach") or ""),
                aktion=str(body.get("aktion") or ""),
                notiz=str(body.get("notiz") or ""),
            )
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "vkn": vkn})

    @bp.route("/project/<pid>/vkn/export", methods=["POST"])
    def vkn_export(pid: str):
        pdir = _pdir(pid)
        if not pdir:
            return jsonify({"ok": False, "error": "Projekt nicht gefunden"}), 404
        out = VKN.export_html(pdir)
        return jsonify({"ok": True, "path": os.path.relpath(out, projects_root), "bytes": os.path.getsize(out)})

    return bp
