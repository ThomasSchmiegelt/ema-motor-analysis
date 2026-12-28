# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Project Does

Browser-based design/analysis tool for interior-permanent-magnet (IPM) motors. The
user configures motor geometry in a web UI; a Flask backend then runs a fully
automated, non-interactive analysis chain: **FreeCAD geometry → 2D-FDM
electromagnetic field → CalculiX structural FEM (centrifugal) → lumped-parameter
thermal → drive-cycle loss integration**. An optional step generates a German PDF
report via a local LLM (Ollama). UI language and most domain output is German.

There is **no LLM in the analysis pipeline itself** — it is pure numerical/physics
code (numpy + external solvers). Ollama is only invoked for report prose, with the
model from **`ema_report.DEFAULT_MODEL`** — the single source for the whole toolchain
(`ema_chat`, `ema_text2ema`, `ema_optimize`, `ema_design_ai` and `server.py` import it,
`ema_experts.EXPERT_MODEL` derives from it). Default `muse-glimmer-1.5:ctx100k` (100k Input / 100k Output baked into the Modelfile; `qwen4:ctx100k` and `qwen3.8:27b-mtp-q4_K_M-ctx100k` are directly selectable as preferred 100k models), switchable per environment via
`CAE_LLM_MODEL` / `CAE_EXPERT_MODEL` without touching code. **`ema_report.DEFAULT_NUM_CTX` (100000, env `CAE_LLM_NUM_CTX`) and `DEFAULT_NUM_PREDICT` (100000, env `CAE_LLM_NUM_PREDICT`)** are the matching single sources for context and output length — an explicit
`num_ctx` in the request options overrides the Modelfile, so leaving the old per-caller
values (8192…14336) in place would have silently clamped the model back down; and Ollama
reloads the 17 GB model on every `num_ctx` change (measured 7.1 s vs 0.5 s), so one value
for all callers also removes the reload churn when switching report -> chat -> design. Every request sends `think: false`: thinking-capable models return their
reasoning in a **separate** Ollama field, so a `num_predict` exhausted by the chain
would leave `response` empty and the fallback in `call_ollama` would emit English
reasoning as report text — and it is ~6× faster (measured 1.7 s vs 10 s on a one-liner).
Non-thinking models ignore the flag (verified against `ministral-3:14b`, `gemma4:26b`).

> Note: the old `app.py`/`agents.py` Streamlit text-to-CAD pipeline described in
> earlier docs no longer exists. The entry point is `server.py`.

## Running

```bash
./install.sh        # one-time: checks deps, builds venv, reports what's missing
./start.sh          # checks prerequisites, sets up venv, runs server on :5000
```

`start.sh` auto-opens the browser at **http://localhost:5000**. To run manually:
`source venv/bin/activate && python server.py`. Python deps are minimal:
`flask`, `numpy`, `matplotlib` (Agg backend, no display needed) — see
`requirements.txt`. There is no build step for the frontend: `ema.html` is markup +
CSS, and its JavaScript sits beside it in `oberflaeche/*.js` as plain classic
scripts (see `oberflaeche/LIESMICH.md`; gate `python test_oberflaeche.py`).

No linters or CI. Two core test scripts: `python smoke_test.py` — fast (~15 s, no
FreeCAD) sanity check of the main pure-Python paths (imports, topology, dq/MTPA,
FDM + saturation, connection assessment, deformation, script generation incl. a
rotor-only-FEM assertion, **plus `[⊙ Axialfluss]`**: the browser-shaped payload
`fluxPath="axial"` *without* axial dimensions must come out complete, the two
ring integrals against their closed form, Stufe 1, the multi-slice field and
`ema_axial_cad` drawability + script validity); add `--cad` to also run one real
FreeCAD build + rotor FEM **and the real disc build** (`ema_axial_cad`, measured
afterwards: 123 bodies, 46 pairs interference-free, STEP). The footer's
🧪 Smoke-Test button carries a **„mit CAD"** checkbox that passes `--cad`
through `POST /smoke_test {cad:true}` — it ticks itself for `fluxPath = axial`,
because without FreeCAD the axial run checks everything except the stage that is
new. `python test_topology.py` gates magnet geometry + the JS↔Python
`magnetLegs` mirror. Run `smoke_test.py` after any backend change.

The on-demand sub-systems each have their own standalone test file, runnable via
`python test_X.py` or pytest, all fast and dependency-free unless noted:
`test_aster.py` (Code Aster als dritter Löser: gleiche Knoten-/Elementnummern wie
ccx und Z88, wortgleicher Lastfall, Dichte in t/mm³, und die Verschiebung NICHT aus
`getValues()` — dort stehen die Lagrange-Multiplikatoren mit drin; `--echt` rechnet
zusätzlich wirklich gegen CalculiX),
`test_oberflaeche.py` (die aufgeteilte Oberflaeche: Ladereihenfolge, keine
verwaiste oder fehlende Skriptdatei, kein Inline-JS mehr in `ema.html`,
`node --check` je Datei UND ueber alle zusammen, der MIRROR-Block am Stueck
schneidbar, kein Test liest `ema.html` direkt, und jede Datei geht in den
Werkzeug-Fingerabdruck ein),
`test_em3d.py` (mesh/sif generation for the Elmer 3D field, no Elmer needed),
`test_axial_em3d.py` (der Axialfluss-Ringsektor in Elmer 3-D: Schichtung aus EINER Quelle, Sektorwinkel = 360°/2p, axiale Magnetisierung mit dem Vorzeichen der Bauform, Antiperiodik, konsekutive Body-Nummern — ohne Elmer; `--echt` rechnet den Vergleich gegen den Mehrschnitt wirklich),
`test_nebenthread.py` (Vernetzen aus einem **Nebenthread** — der Browser-Fall: statisch über alle `gmsh.initialize(`-Aufrufstellen im Baum, dazu ein echter Netzbau je betroffenem Modul; `--nur-statisch` läuft ohne gmsh),
`test_em3d_submodel.py` (ROI refine + sector symmetry, needs Elmer for the
physical-result half), `test_step_import.py` (STEP→FreeCAD classification),
`test_oilspray.py` (Blender script generation/markers, no Blender needed),
`test_auftrag.py` (``AUFTRAG.md``: die Vorlage entsteht bei der Projektanlage — an EINER Stelle —, eine vorhandene Datei wird NICHT ueberschrieben, `ergaenzen` haengt an und laesst Bestehendes Zeichen fuer Zeichen stehen, Schluessel und Ueberschrift treffen denselben Abschnitt, ein unbekannter wird angelegt statt der Eintrag verworfen, und der Auftrag erreicht Steckbrief und Agentenkopf — geschrieben und unerreichbar waere dasselbe wie nicht geschrieben), `test_chat_werkzeuge.py` (Chat und Aehnlichkeit, ohne Ollama und ohne Netz — das Sprachmodell wird gestellt: der Verlauf liegt anhaengend im Projekt und eine Kennung aus der URL fuehrt nicht heraus, die Werkzeugschleife fuehrt einen Aufruf aus und reicht das Ergebnis zurueck, laesst aber einen bloss ERWAEHNTEN Aufruf in Ruhe, ein gescheitertes Werkzeug wird gemeldet statt verschwiegen, die Schleife endet nach `max_runden` und SAGT es statt Protokoll zu zeigen, die Deckungspruefung findet die erfundene Zahl und meldet keine Projektkennung, und die Aehnlichkeit ist gegen eine 2,5-fach skalierte Maschine massstabsunabhaengig, benennt die Dublette und behauptet ohne Payload nichts), `test_ablage.py` (Papierkorb: ohne `bestaetigt` passiert NICHTS und der Aufruf ist die Rueckfrage, Entsorgtes liegt im Korb und kommt zurueck, Zurueckholen ueberschreibt nichts sondern landet daneben, ein Pfad ausserhalb wird am AUFGELOESTEN Pfad abgewiesen — direkt, ueber `..`, ueber einen Symlink und die Wurzel selbst —, jede Entsorgung steht in der Zeitleiste, endgueltig braucht ein zweites Ja, und die Modulfunktionen, die frueher `rmtree` riefen, gehen wirklich hindurch), `test_bericht.py` (Berichtserweiterung: festgehaltene Ansichten samt ihren
Einstellungen, der Elmer-Loeserstand aus der `case.sif` GELESEN, und der selbst
geschriebene Bericht — Pfade ausserhalb des Projekts abgewiesen, HTML mit
laufendem Video, PDF mit ehrlichem Standbild),
`test_paramstudy.py` (Parameterstudie: ein Ordner je Studie statt eines
gemeinsamen, EINE CSV-Quelle, wirkungslose Parameter werden BENANNT — ohne
Server, ohne Loeser),
`test_fluidx3d.py` (FluidX3D/LBM: `defines.hpp` setzen, Marker aus FluidX3Ds
`\r`-Fortschrittszeile holen, Speicherschaetzung gegen die gemessenen 572 MB,
Fensterlage im Wickelkopf-UEBERHANG statt in den geraden Staeben, Oelsaeule
ausserhalb der Muendung, Lizenzkennzeichnung des erzeugten Falls — ohne GPU,
ohne Uebersetzer, ohne FreeCAD),
`test_spraytest.py` (Spray-Test bench: sampling/mutation, bench script, round store —
no Blender needed), `test_jobs.py` (persistent server job queue: ordering, restart
recovery, pause/cancel — fake executors, no Flask/solvers), `test_jobs_halt.py` (nach einem Neustart läuft NICHTS von selbst an: Halt mit Begründung, fortsetzen/verwerfen/vorziehen, Wiederholen nur auf Zuruf), `test_cfd.py`
(OpenFOAM-VOF cooling: case-dict generation + jet/HTC correlation + wetted fraction +
thermal HTC-coupling — no OpenFOAM needed), `test_cae_cli.py` (Agent-CLI: `--set`
placement/validation against a stubbed schema — plus one drift check against the live
server, skipped when `:5000` is down), `test_paarvergleich.py` (Paarvergleich:
Magnetwerkstoff wirkt UND wird zurückgesetzt — auch nach einem Fehler mittendrin —,
die dokumentierten Invarianten halten (Leiterzahl/Kühlung/Blech bewegen Kt nicht),
jede baubar gemeldete Option besteht das echte Layouttor, Skalierung geometrisch
ähnlich bei stehendem Luftspalt), `test_zyklen.py` (Fahrzyklus-Wahl und Sicherheitskriterien: der frische Payload waehlt den Zyklus NICHT selbst, eigene Zyklen ueberleben in der DB, `anwenden` setzt Zyklus UND Fahrzeug, die Zyklustemperaturen zaehlen mit, die Magnetgrenze kommt aus der Werkstofftabelle, Bericht und Werkzeug faellen EIN Urteil), `test_maschinenart.py` (Maschinenart als Tor und die ASM analytisch: eine nicht getragene Art wird ABGEWIESEN statt ersetzt — in Pipeline, Vorauswahl und Paarvergleich; die Normierungsbruecke `ema_asm.k_norm` wird ueber die **Momenterhaltung** nachgerechnet, der Magnetisierungsstrom gegen `_analytical_Barm` zurueckgeprueft; Kaefigauswahlregel, Tiefe/Breite-Deckel, Schlupf im Nennbereich, quadratische Stegspannung; und die 14. Achse liefert alle gezaehlten Kennzahlen, laesst `T_rel_pct` weg und `magnet_kg` stehen), `test_feldbild.py` (Feldlinienbilder: Alphakanal im fertigen PNG, Deckkraft steigt streng mit |B|, EIN Löserlauf für alle Querschnitte, der Schnitt nimmt Material WEG statt es zu übermalen, der Längsschnitt ohne 3-D-Ergebnis sagt es im Bild, und die Kachel im Agentenreiter bekommt das Schachbrett), `test_steckbrief.py` (Steckbrief, Ablage und der Rueckweg in fruehere Laeufe: ein Verbergebnis ueberlebt das Fenster und traegt seinen Aufruf mit, zwei Rechnungen in derselben Sekunde ueberschreiben sich nicht, der Steckbrief rechnet NICHTS und fuehrt die Herkunft aus `ema_db.HERKUNFT` mit, die Laufuebersicht liefert dasselbe wie das volle Einlesen ohne es zu tun, `lauf_lesen` deckelt und weist Kennungen aus der URL ab, eine abgelegte Rechnung erscheint in der rechten Spalte OHNE Zutun des Agentenkopfs, und der gemessene ACP-Fehler wird benannt statt ueberspielt), `test_studio.py` (der dritte Kopf und die Beitraege: drei Koepfe in der Registrierung, der Auslegungsauftrag liegt bei PI und NICHT beim Studio-Kopf, die Projektakte des laufenden Kopfes wird nicht ueberschrieben, die Tokenwache schuetzt genau `/studio` und `kopf=studio` und laesst `pi`/`hermes` offen, Schnittvorschlaege und `schnitt.sh` zeigen dieselben Sekunden, gerundete Zahlen sind gedeckt und erfundene werden gemeldet, X bricht um statt abzuschneiden, und beide Agentenseiten benutzen `agent_gemein.js` statt einer Abschrift — samt `node --check` ueber geteilte Datei plus Seite zusammen; die Fussleiste traegt keinen Ablagepfad mehr und zeigt acht Lampen), `test_werkzeugstand.py` (der Werkzeug-Fingerabdruck: stabil ueber zwei Abrufe, ein Byte in einer `PHYSIK`-Datei bewegt ihn und eine Datei ausserhalb nicht, `abweichung` NENNT die Datei, der Kopf meldet eine Aenderung waehrend des Laufs genau einmal in den Strom, und die Regel steht in `AGENTS.md`, `SKILL.md` und im stehenden Auftrag aller drei Koepfe), `test_asm_grenze.py` (das Recht auf „Nein": der Ventilatorfall liefert `erreichbar=False` mit den gemessenen 1686 A gegen 800 A statt 2,8e20 W, die abgeleiteten Groessen sind `None` und nicht 0,0, der Kaefig faellt nicht auf den Fertigungsboden zurueck, die Traktionsklasse bleibt Ziffer fuer Ziffer unberuehrt, und der Geltungsbereich benennt Speisung und Leistungsband), `test_bruecke.py` (die Bruecke Agentenkopf ↔ Geometrie-Reiter und die Abzweige: die Marke sieht `vehicle.getriebe`/`customLegs` und kommt aus `meta.json`, eine Notiz oder eine andere Schluesselreihenfolge bewegt sie NICHT, das Formular des Menschen hat Vorrang, und zurueckgehen loescht die Stufen dazwischen nicht), `test_laeufer_cad.py` (die Laeufer im CAD, OHNE FreeCAD: das erzeugte Skript wird mit einem Stellvertreter-FreeCAD wirklich AUSGEFUEHRT und gezaehlt, was dabei entsteht — eine Bauart ohne Magnete bekommt keine Magnetkoerper und keine Taschenschnitte, der Kaefig traegt `n_stab x Schraegungssegmente` Staebe und zwei Ringe, die Segmentwinkel mitteln sich zu 0, der Schleifringlaeufer traegt Wicklung + drei Ringe + drei Buersten und KEINEN Kaefig daneben, ein nicht auslegbarer Kaefig wird abgewiesen, die Nuttiefe trifft die Stromdichtevorgabe, der Anlasswiderstand verdoppelt den Schlupf ohne die Laeuferwicklung zu heizen, und CAD und Querschnittsbild lesen dieselbe `ema_asm.kaefig` Ziffer fuer Ziffer), `test_kontakt.py` (der Mehrkoerperlauf, ohne Loeser und ohne gmsh: jede Anlage liegt IN der Magnetflaeche die sie traegt, eine Anlage ist ein Bruchteil der Wand und nicht die Wand, die Anlagenbreite wird am Magneten geklemmt, was der Endanschlag magnetisch kostet wird benannt, die geschlossene Hauptspannungsformel trifft die Eigenwertzerlegung, ein GEDRUECKTER Magnet macht keinen Bruchbefund obwohl von Mises gross ist, im Satz steht kein `*CLOAD` neben den Magnetkoerpern — das waere die doppelte Last —, und die Linearitaetsprobe meldet eine Nichtlinearitaet statt sie durchzuwinken; `--echt` rechnet zwei wirkliche Kontaktlaeufe), `test_magnetlast.py` (die Magnetfliehkraft und das Schnittbild, ohne Loeser und ohne FreeCAD: die Summe der Wandreaktionen IST die Fliehkraft, vierfache Drehzahl vierfache Kraft, die Magnetmasse zaehlt je MAGNET und nicht je Wand, Speiche laedt die Kappe und der Balken die Flanke, der Rechenkern steht woertlich im FreeCAD-Skript, eine Wand ohne Knoten wird GEMELDET, alle drei Loeserformate tragen dieselbe Summe, ohne Magnetlast bleibt jeder Altlauf Ziffer fuer Ziffer derselbe, der Schnitt deckt eine bekannte Querschnittsflaeche lueckenlos ab und gibt ein lineares Feld exakt wieder), `test_bilddaten.py` (Bilddatensatz: Zeichner-
Refactor bitgleich, Ziehung in den Schemagrenzen, jeder abgelegte Satz gegen das echte
Layouttor, Regelsuche gegen eine gelegte Schranke UND gegen Münzwürfe — ohne FreeCAD,
in einem temporären Ablageort).

**Prerequisites:**
- **FreeCAD 1.1.x built from source** under `~/freecad_1.1_quellcode` (via pixi).
  The `/opt/freecad-1.1` binary is actually 1.2 with a visualisation bug — **do not
  use it**. Everything routes through `pixi run --manifest-path ~/freecad_1.1_quellcode/pixi.toml -- build/release/bin/FreeCAD[Cmd] …` so the working 1.1.x build + its conda env are picked up.
- **CalculiX** (`ccx`) bundled in that same pixi env at `~/freecad_1.1_quellcode/.pixi/envs/default/bin/ccx`.
- **pixi** on PATH.
- *Optional (PDF reports only):* Ollama at `localhost:11434` with `muse-glimmer-1.5:ctx100k` (or `qwen4:ctx100k` / `qwen3.8:27b-mtp-q4_K_M-ctx100k`), plus `pandoc` and `pdflatex`.
- *Optional (🌊 quantitative Spritzöl-Kühlung):* **OpenFOAM v2406** (ESI) unter `/usr/lib/openfoam/openfoam2406`
  (`interFoam`/`blockMesh`/`snappyHexMesh`/`surfaceFeatureExtract`/`foamToVTK`), via `etc/bashrc`
  gesourct (`$OPENFOAM_BASHRC` überschreibt). Ohne OpenFOAM 503t `/cfd`; Mesh/HTC/Thermik-Kopplung
  sind ohne OpenFOAM test-/baubar (`test_cfd.py`).

### Hardcoded paths live in three places (keep them in sync)
- `start.sh:5-9` — `FREECAD_ROOT`, `FREECAD_CMD`, `CCX_CMD`, `PORT`
- `freecad_runner.py:14-19` — `FREECAD_ROOT`, `FREECAD_BIN`, `FREECADCMD_BIN`, `CCX_CMD`
- `server.py:9,147` — `PROJECTS_ROOT` (`~/cae_projekte`), `FREECAD_ROOT`

## Architecture

### Request / state flow

`server.py` is a Flask app serving `ema.html` and a REST API. It holds **two
module-level state dicts** that the frontend polls (there is no per-session state —
the server tracks a single active job):

- `_state` — analysis pipeline (`status`/`progress`/`log`/`results`/`project_dir`),
  plus `_frames` (list of base64 field-animation PNGs).
- `_report_state` — separate state for LLM report generation.

`POST /analyse` spawns a daemon thread running `ema_pipeline.run_pipeline(...)`,
returns `202`, and the UI polls `GET /status` and finally `GET /results`. Same
pattern for `POST /project/<id>/report` → poll `GET /report/status`. Long-running
work never blocks the request.

**Persistent job queue (`ema_jobs.py`, Tab ⏳ Jobs):** jobs survive a closed browser AND
a server restart. `POST /jobs/add {jobs:[{type,title,payload}]}` enqueues (types
`analyse`/`em3d`/`em3d_sweep`/`oilspray`/**`param_study`**/**`optimize`**/**`cfd`**); ONE worker thread runs them
sequentially by calling the **synchronous executor bodies** factored out of the routes (`_exec_analyse`
→ `_run`; `_em3d_setup`+`_em3d_body`/`_em3d_sweep_body`; `_oil_setup`+`_oil_body`;
`_exec_param_study`→`_param_study_body`; `_exec_optimize`→`_optimize_body` — the direct routes now spawn
these same bodies in a thread, behaviour unchanged). Executors write into the SAME module state dicts
(`_state`/`_em3d_state`/`_oil_state`/`_study_state`/`_opt_state`), so the per-tab UIs show live progress
and the routes' 409-guards apply; the worker `busy()`-waits when the user starts something directly.
`ema_jobs` injects the job **title** into the payload as `_job_title` (so executors can name a saved
artefact — e.g. the em3d auto-save). **em3d/em3d_sweep jobs AUTO-SAVE** their result into the active
project's `em3d_runs/` store on finish (`_em3d_job_outcome`→`_em3d_store_run`, also on a partial abort),
so a job-run 3D calculation is later openable in the 🧲 3D-Feld tab (direct runs still save manually);
the jobs list's result button is per-type (em3d→`openJobEm3d` loads the newest saved run into the
3D-Feld tab; oilspray→`openJobOil`; `param_study`→`openJobStudy`; `optimize`→`openJobOptimize` render
the server-state result in Tab ④; analyse→`loadProjectById`). Store `~/cae_projekte/_jobs/queue.json` (atomic);
on `init` stale `läuft` jobs → `abgebrochen (Server-Neustart)` — and if anything is still open the queue **holds** (`config.halt` + `halt_grund`) instead of resuming. **Why:** it used to start the next waiting job immediately, which from the outside looked like „der Server startet alte Läufe immer wieder neu“ — and it did: an interrupted run has no partial state, so a repeat starts from scratch, and a restart usually has a reason that argues against exactly that order. Three answers, none automatic: `POST /jobs/entscheiden {was:'weiter'|'verwerfen'}`, `POST /jobs/<jid>/vorziehen` (move to the front — „erst das hier“), `POST /jobs/<jid>/wiederholen` (re-queue an aborted job as a new one). UI: amber banner in Tab ⏳ Jobs + per-job „⬆ Zuerst“ / „↻ Nochmal“. An empty or finished queue never holds. Test: `test_jobs_halt.py`.
`GET /jobs` (running job enriched with progress + last log line via `_JOB_STATES`),
`POST /jobs/<jid>/cancel` (waiting → abgebrochen; running → executor abort hook, analyse
not abortable → 409), `POST /jobs/clear_done`, `POST /jobs/config {paused}`. UI: tab
**⏳ Jobs** (`panel-jobs`, `jobsActivate`/`jobsRefresh` poll 3 s, badge `#jobs-badge`
every 10 s) + „➕ Warteschlange" buttons next to every heavy start button (footer analyse,
Varianten `queueAllVariants`, Param-Tabelle `queueParamTable`, Designer
`dsnQueueAllVariants` — 👎-variants still go to `/training/design_rejected` instead of the
queue — em3d `queueEm3d`/`queueEm3dSweep`, oil `queueOilspray`, **Tab ④ Berechnung**
Parameterstudie `queueParamStudy` + Zielwertoptimierung `queueOptimize`; all share `enqueueJobs`).
**Reattach on page load** (`_reattachJobs` on `window.load`): if `/status` (or
`/em3d/status`, `/oilspray/status`) reports running, the matching poll loop/UI is restarted
so a reopened browser shows the running job again. Job statuses (German): `wartet/läuft/
fertig/fehler/abgebrochen`.

Key endpoints: `/analyse`, `/status`, `/results`, `/field/<n>` (animation frame),
`/cad_image/<name>`, `/chart/<name>`, `/open_freecad` (launches GUI FreeCAD on the
saved doc), `/export_step` + `/download_step`, `/projects`, `/project/<id>/load`,
`/project/<id>/activate` — **lightweight active-project select** (sets `_state["project_dir"]`/
`project_id` WITHOUT loading results/frames; returns `has_results`; Tab ①'s `pjSetActive` POSTs it
so report + em3d target the active project),
`/cad_preview` (+ `/cad_preview/status`) — **staged-workflow** geometry-only build
(`ema_pipeline.build_cad_preview`: FreeCAD geometry + STEP + 2D images, NO analysis;
sets `_state["project_dir"]` so `/open_freecad`/`/download_step` work; own `_cad_state`
thread), `/smoke_test` (+ `/smoke_test/status`) — runs `smoke_test.py` in a subprocess
(`sys.executable`, ANSI-stripped streamed log, own `_smoke_state`),
`/project/<id>/recompute` — **selective stage re-run** ("vergessene Berechnung
nachziehen"): POST `{stages:[…], …current form payload}` runs only the chosen stages
(⊆ `{field, structural, thermal, drivecycle}`) via `run_pipeline(…, stages=…)`, merges
into the project's saved `results.json`, and reuses `_state`/`/status`/`/results` like
`/analyse` (preloads existing frames first via `_reload_frames_from_disk`),
`/project/<id>/template` (input payload for "Projekt aus Vorlage erstellen"),
`/project/<id>/report`, `/compare?ids=A,B,C,D`, `/project/<id>/delete`,
`/design_ai` (+ `/design_ai/status`, `_design_state`) — KI entwirft komplette Designs,
and `/design_optimize` (+ `/design_optimize/status`, `_design_opt_state`) — per-magnet
optimisation of a drawn design (see `ema_design_ai.py` / `ema_design_optimize.py`),
plus the value-free RAG-markdown report routes `/project/<id>/report/rag_md` (download)
and `/project/<id>/report/rag_md/add` (POST → knowledge base). All
file-serving routes guard against path traversal via `_safe_name()`.

### The pipeline (`ema_pipeline.run_pipeline`)

This single ~920-line function (`ema_pipeline.py:1659`) is the heart of the system.
It writes progress into `state["log"]` via `_log(state, msg, pct)` and runs these
stages in order, each tolerant of failure (a failed stage logs a warning and the
rest continue where possible).

**Stage 0 — Grenzen (`_gate_grenzen`, `ema_grenzen.py`).** Drei Groessen, die keine Auslegungsentscheidung sind und trotzdem kein Tor hatten: der **Luftspalt** liegt zwischen 0,1 und 2,0 mm (`ema_grenzen.LUFTSPALT_MM`, jetzt die EINE Quelle — er war an vier Stellen verschieden gebunden: `ema_design_ai` 0,5–3,0 · `ema_optimize` 0,1–3,0 · `ema_mobil` 0,3–5,0 · `ema_analysis` mit einer stillen Klemme auf 0,3; und weil `statorID`/`rotorOD` zwei unabhaengige Schemafelder sind, ging ein 10-mm-Spalt unbeanstandet durch); der **Wickelkopf** bleibt unter dem Statoraussendurchmesser (gemessen: 280/190, 6 Leiter, 4° Spreizung liegt 0,5 mm darunter, 6° steht 9,8 mm darueber, mit Isolierhuelse 26 mm — gezeichnet wurde es trotzdem); die **Nut** frisst das Rueckenjoch nicht auf (`ema_em3d.slot_rects` deckelt auf 1 mm Restjoch, `ema_freecad` deckelt NICHT — die beiden rechnen dann verschiedene Maschinen). **Tore, keine Warnungen**; wer eine ausdruecklich will, setzt `geom.luftspaltFreigabe` / `hairpinFreigabe` / `nuttiefeFreigabe`, dann steht die Ueberschreitung als ⚠ im Protokoll statt unbemerkt durchzugehen. Laeuft in `build_cad_preview` UND `run_pipeline`, `fatal=not partial` wie die Rotor-Tore. Erreichbar ohne Lauf ueber `cae_cli.py rotor-check`.

**Rastmoment (`ema_rastmoment.py`).** Die Groesse hinter „sehr praezise auch von der Drehgenauigkeit", und sie fehlte. In ``compute_performance`` stand ``T_cogging_est = Br_NdFeB * R_gap * L_ax * 0.05 / lcm * 1000``: die Remanenz des WERKSTOFFS statt des Luftspaltfelds, ein Beiwert 0,05 ohne Herkunft, und vor allem **ohne die Nutoeffnung** — den staerksten Hebel ueberhaupt. **Gemessen wird es nicht**, und der Grund steht im Modulkopf: den Laeufer im FDM ueber eine Rastperiode zu drehen ergibt bei 24N/10P (Periode 3,0 Grad) T(0)/T(3) = 8,70/0,30 bei N=500, 0,90/4,10 bei N=700, 5,50/3,70 bei N=900 — nach einer vollen Periode muss derselbe Wert stehen, es konvergiert nicht. Ursache ist die Treppung der gedrehten Rastergeometrie; ein Rastmoment braucht ein koerperangepasstes Netz. Also analytisch nach Zhu/Howe, und **getrennt** nach Belastbarkeit: EXAKT sind ``ordnung`` (kgV, Rastfaktor nach Gieras) und ``schraegungsfaktor`` — eine Schraegung um eine Nutteilung loescht die Grundwelle exakt aus, das ist ein Integral; GESCHAETZT (Faktor ~2) ist die Amplitude. ``_abklingen`` war dabei noetig und ist keine Kosmetik: reine Rechteck-Fourierkoeffizienten fallen nur wie 1/m, und dann lag eine 27-Nut-Auslegung (kgV 270) kaum besser als eine 24-Nut (kgV 120) — im stromfreien Spalt klingt eine Stoerung der Wellenlaenge ``Teilung/m`` aber wie ``exp(-2*pi*m*x/Teilung)`` ab (Laplace). **Nebenbefund, der bleibt:** dieses Werkzeug zeichnet OFFENE Nuten — es gibt keinen Nutverschluss, ``nut_breite`` am Bohrungsrand IST die Oeffnung (4,03 mm ueber 0,70 mm Spalt). Das steht in jeder Bewertung.

**Drei neue Paarvergleichsachsen (20 insgesamt): `schraegung`, `spannung`, `strom`.** Die Schraegungsachse faehrt Anteile EINER Nutteilung, nicht runde Gradzahlen — zehn Grad sagen ohne die Nutzahl nichts. ``T_rast_pct`` ist eine ``ZUSATZSPALTEN``: immer angezeigt, aber ``zaehlt=False``. Beides mit Absicht — zaehlen hiesse zu entscheiden, wie wichtig Drehgenauigkeit ist (das entscheidet der Einsatz), weglassen hiesse eine Schraegungsachse zu zeigen, unter der „bewegt NICHT: alles" steht. Dafuer gibt es die Zeile „bewegt aber (ungewichtet)". ``_setz_umrichter`` setzt neben der Grenze auch ``umrichterBezug="wicklung"``: ohne das meinte die Option mit dem Vorgabewert etwas anderes als ihre Nachbarn, und 800 A lieferten weniger Moment als 400 A.

**Umrichterspannung und -strom sind einstellbar — und die Windungszahl ist der Schluessel dazu.** ``INVERTER_V_DC``/``INVERTER_I_MAX`` waren Modulglobale, die niemand aendern konnte; ``aufgabe`` sagte „FEST verdrahtet" an, gerechnet wurde trotzdem mit 800 V. Jetzt ``geom.inverterVdc``/``geom.inverterImax`` (Klemmenwerte, Grundebene des Schemas), gelesen ueber die eine Stelle ``ema_analysis.umrichter(geom)``. Neun Module lasen die Globalen direkt — ``ema_asm``, ``ema_eesm``, ``ema_synrm``, ``ema_paarvergleich``, ``ema_thermal``, ``ema_mobil``, ``ema_referenz`` und zweimal ``ema_analysis`` selbst; alle gehen jetzt durch den Zugriff. **Kein einziger der 20 Aufrufer von ``estimate_dq_currents``/``power_envelope`` musste angefasst werden**, weil alle ohnehin ``geom`` uebergeben und die Funktionen die Grenzen selbst lesen.

**Warum das mehr ist als zwei Zahlen durchreichen:** das ganze elektrische Modell rechnet mit **einer Windung je Nut** (``N_ph = slots/3``); ``conductorsPerSlot`` geht in Kt, psi, Ld/Lq und das Kennfeld **gar nicht** ein, nur in Kupfermasse und Verluste. Die 800 V/800 A gehoerten also zu einer gedachten Einwindungswicklung, und eine wirkliche Klemmenspannung ist darin ohne die Windungszahl nicht darstellbar: bei fester Geometrie und festem Moment liegen die AMPEREWINDUNGEN fest, und N tauscht Strom gegen Spannung (``Kt ~ N``, ``i ~ 1/N``, ``u ~ N``). Ein Umrichter mit 24 V und 200 A treibt dieselbe Maschine wie einer mit 800 V und 6 A — nur die Wicklung ist eine andere. ``umrichter`` rechnet zwischen beidem um (``v_dc_1t = u/N``, ``i_max_1t = i*N``) und nimmt N aus ``ema_wicklung.windungen`` (``turnsPerSlot``, ersatzweise ``conductorsPerSlot``) — **kein zweiter Schluessel**, das ist dieselbe Quelle, aus der schon Strangwiderstand und Kupfermasse lesen.

**Worauf sich die Grenzen beziehen, sagt ``umrichterBezug``** und nicht ihr Wert. Vorgabe ``"einwindung"``: N = 1, jede Altrechnung bleibt Ziffer fuer Ziffer dieselbe (nachgeprueft in ``test_zyklen``). ``"wicklung"``: Klemmenwerte, umgerechnet mit der wirklichen Windungszahl. Der erste Entwurf schloss aus „weicht von der Vorgabe ab" auf „ist eine Klemme" — das brach in der Paarvergleichs-Stromachse sichtbar auf (800 A weniger Moment als 400 A). Wer eine Grenze setzt und den Bezug vergisst, wird von ``sicherheit`` beanstandet. ``umrichter_passt`` sagt, ob sie passt, und ``ema_sicherheit`` macht daraus das Kriterium ``umrichter``: die Gegen-EMK bei ``rpm_to`` soll zwischen 40 % und 85 % der Klemmenspannung belegen. Darueber erreicht die Maschine die Drehzahl nicht, darunter bleibt der Umrichter ungenutzt und es fliesst unnoetig Strom — beides lief vorher klaglos durch. Gewaehlt wird die Windungszahl **nicht** selbst: die Meldung nennt ``--set turnsPerSlot=<n>``, welche Wicklung gebaut wird, entscheidet nicht das Rechenwerkzeug. Wo N > 1 ist, stehen die KLEMMENwerte neben den bezogenen (``Isc_klemme_A``, ``v_dc_1t_V``/``i_max_1t_A`` im Kennfeld) — sonst liest sich ein Kurzschlussstrom von 1452 A wie eine Aussage ueber die gebaute Maschine.

**Der Lastfall ist ZWEIERLEI, und die Frage danach kommt zuerst.** Ein ``Fahrzyklus`` ist v(t) plus Fahrzeug (Masse, Rad, Uebersetzung); ein ``Lastspiel`` ist n(t) und T(t) der Welle, ohne Fahrzeug — fuer Roboter- und Werkzeugachsen, Spindeln, Pumpen, Luefter, Winden, Pruefstaende. Beide laufen durch dieselbe Verlust-, Thermik- und Energierechnung, die haengt ohnehin nur an ``rpm_motor``/``T_motor``; der einzige Unterschied ist, ob die beiden aus einem Fahrzeugmodell gerechnet oder direkt angegeben werden (``compute_drivetrain`` verzweigt in Zeile 1). Die Art steht in den PUNKTEN (zwei Spalten Fahrt, drei Spalten Lastspiel), nicht in einer Datenbankspalte — keine zweite Quelle, keine Wanderung fuer schon abgelegte Zyklen. Weg, Verbrauch je 100 km und v_max sind beim Lastspiel **None** und nicht 0: eine 0 liest sich wie ein Messwert. **Gemessen am 06.09.2026:** ein Roboterarm-Antrieb, der Agent erkannte richtig, dass kein abgelegter Zyklus passt, und baute sich einen — konnte das aber nur in km/h. Um „2200 1/min" zu schreiben, erfand er Rad 0,12 m und Uebersetzung 4; der Lauf meldete fuer ein Gelenk **14,2 km bei 345 kWh/100 km**. ``cae_cli.PFLICHTPUNKTE['lastfall']`` fragt deshalb ZUERST „faehrt sie oder dreht sie nur?" und listet den Bestand **nach Art getrennt** — „abgelegte Lastspiele: keines" ist die Auskunft, die vorher fehlte, weil alle fuenf angebotenen Zyklen Fahrzeuge waren.

**Der Luftspalt im FDM-Raster war IMMER 2,5 mm.** ``AIRGAP_MIN_MM = 2.5`` oeffnete das Luftband unter der Bohrung auf mindestens 2,5 mm, indem es **Rotorrandeisen wegnahm** (das Statoreisen bleibt ausdruecklich stehen). Gemeint war eine Aufloesungshilfe — geeicht an der 280-mm-Ur-Maschine, wo 2,5 mm gut vier Pixel sind; der Kommentar sagte das sogar. Nur ist eine Millimeterangabe an eine Maschinengroesse gebunden und nicht an ein Netz. Gemessen an einem 75-mm-Antrieb mit 0,7 mm Spalt: der Laeufer endete im Feldmodell bei **r = 25,50 statt 27,30 mm**, der Spalt war **2,50 statt 0,70 mm**, und zwar bei JEDER Netzfeinheit gleich — kein Aufloesungsfehler, eine andere Maschine. Weggefressen wurde genau der Bereich, in dem Steg und Taschenkappe liegen; im Feldbild standen die gezeichneten Kreise fuer rotorOD und statorID danach 1,8 mm ausserhalb des Eisens, das sie meinen. An der Ur-Maschine waren dieselben 1,8 mm 1,9 % des Laeuferhalbmessers, an einem 27-mm-Laeufer sind es 6,6 %. Jetzt ``AIRGAP_MIN_PX = 1.0``: **ein** Bildpunkt ist die einzige Forderung, die wirklich aus dem Verfahren kommt (Rotor- und Statoreisen duerfen sich nicht beruehren, sonst ist der magnetische Kreis kurzgeschlossen); alles darueber ist Modellwahl — 4 px waeren bei N=180 ganze 7,8 mm. ``luftspalt_im_netz(geom, N)`` gibt gezeichneten und wirklichen Spalt heraus, ``run_em_analysis`` traegt sie im Ergebnis, die Pipeline warnt, und ``ema_grenzen.cad_gegen_feld`` fragt jetzt den **Rasterer** statt ein zweites Mal dieselben zwei Durchmesser — vorher verglich genau die Probe, die dafuer gebaut war, den Spalt mit sich selbst und meldete „gleich". Wirkung auf die Zahlen: T_maxwell 20,5 -> 6,3 Nm am 75-mm-Antrieb (Auslegungspunkt 6 Nm); **B_gap und Kt aendern sich nicht**, die kommen aus der Formel, nicht aus dem Raster. ``test_fdm_golden.json`` ist neu gesetzt.

**Stage 0 — Grenzen, zweiter Teil.** Der **Hairpin** unterschreitet 3 x 3 mm nicht (`ema_wicklung.HAIRPIN_MIN_M` — er ist ein gebogener Rechteckstab, kein Draht; der Runddraht darf duenner bleiben). `nutgeometrie` klemmte bisher auf 1,5 x 2,0 mm und rechnete klaglos weiter: eine Wicklung, die nicht in ihre Nut geht, kam als Kupfermasse, Widerstand und Verlustleistung heraus. `passt` prueft jetzt **beide** Richtungen (zu tief UND zu breit) und `passt_grund` sagt welche — vorher stand bei einem zu breiten Leiter „0,0 mm zu hoch" da. **Folge:** eine 22-mm-Nut traegt vier Hairpins, keine sechs (25,6 mm noetig); drei Testgeometrien standen auf sechs und waren damit nicht wickelbar.

**Offene Magnettasche (`geom.magTascheOffen`).** Der Steg zwischen Tasche und Rotorrand haelt den Polschuh UND kurzschliesst den Magneten. `ema_topology.taschenoeffnung`/`stegbreite_mm` sind die eine Quelle fuer den WIRKLICHEN Steg; `nein` (Vorgabe) aendert nichts. Offen laesst der Speichenmagnet bis an den Luftspalt laufen — gemessen **B_gap +37 %** an einem 10-poligen Laeufer. Dafuer musste `_analytical_Bgap` zwei Dinge lernen: die konzentrierende Flaeche ist die radiale Laenge DES MAGNETEN aus `magnet_legs` (dort stand `r_rot - r_shaft - 2*1.0`, also der ganze Ringraum abzueglich eines hartkodierten 1-mm-Stegs — 19,3 mm gegen 12,5 mm wirklich gezeichneten Magneten), und die Streuung `k_leak` ist AUFGETEILT in Stirnstreuung `K_LEAK_STIRN`=0,92 und Stegkurzschluss `K_LEAK_STEG`; ihr Produkt ist exakt die alte 0,85, geschlossene Auslegungen aendern sich um keine Stelle. `rotor_layout_check` nimmt eine ausdrueckliche Oeffnung an und sagt dafuer, was mechanisch an die Stelle des Stegs treten muss — **die Fliehkraftpruefung rechnet sie NICHT**, und die Paarvergleichs-Achse `taschenoeffnung` schreibt genau das unter jede offene Option.

**Ein gerissenes Tor schlaegt Auswege vor, statt nur abzusagen**
(`ema_rotorcheck.entlastung`, `ema_pipeline.AuslegungReisst`, seit 12.09.2026).
Gemeldet als: „wenn die Festigkeit nicht reicht, startet er nicht, er sagt nur
'Analyse fehlgeschlagen'." Das stimmte — und bei genau diesem Tor ist eine nackte
Absage besonders aermlich, denn die Ringspannung ist eine **geschlossene Formel**
(`sigma ~ rho*omega^2*((1-lam)a^2 + (3+lam)b^2)`): jeder Hebel darin laesst sich
nach dem zulaessigen Wert aufloesen. `entlastung` rechnet vier durch —
Hoechstdrehzahl (`n ~ 1/sqrt(sigma)`, exakt, der staerkste Hebel),
Rotorblech (noetige Fliessgrenze, und ob eines der hinterlegten sie hat),
Rotoraussendurchmesser und Wellendurchmesser (beide per Halbierung) — und
**jeder Weg wird gegen DASSELBE Tor nachgeprueft, bevor er vorgeschlagen wird**:
einer, der es erneut reissen laesst, ist keiner. Gerundet wird dabei auf die
sichere Seite (gemessen: auf 50 aufgerundet lag die Sicherheit wieder bei 1,297
statt 1,30). Die Bohrung taucht bei der Beispielmaschine bewusst NICHT auf —
ihr Term traegt dort 1,7 % der Spannung, und ein wirkungsloser Vorschlag waere
schlechter als keiner.

**Vorgeschlagen ist nicht gewaehlt.** Jeder Weg nennt seinen Preis (weniger
Drehzahl heisst weniger Eckleistung, kleinerer Aussendurchmesser weniger Moment,
ein festeres Blech mehr Ummagnetisierungsverluste), die Ausnahme traegt sie mit,
`/status` reicht sie durch, und die Oberflaeche macht Knoepfe daraus, die **nur
das Formular setzen** — gestartet wird nichts. Beim `rotorOD` zieht die Uebernahme
die Statorbohrung mit, sonst reisst beim naechsten Anlauf das Luftspalt-Tor und
es saehe aus, als haette der Vorschlag nichts genuetzt. Dieselbe Haltung wie
`ema_asm`s „nicht erreichbar, weil …": ein begruendetes Nein ist ein Ergebnis.
Test: `test_rotorcheck.py`.

**Stage 0 — rotor gates (`_gate_rotor_layout` / `_gate_rotor_stress`, `ema_pipeline.py:17`/`:51`).**
Pure 2-D algebra from `ema_rotorcheck`, milliseconds, and the *only* stages that
`raise` instead of logging: pocket collision / minimum web / containment, and the
centrifugal bore hoop stress at `n_max`. They run in `build_cad_preview` **and**
`run_pipeline`, i.e. on every path that builds geometry, so a broken layout costs
milliseconds instead of a 40 s FreeCAD run. **In partial recompute mode they warn
instead of refusing** (`fatal=not partial`) — the geometry of a saved project is
already on disk and is never rebuilt there, so a hard gate would make an otherwise
loadable old project impossible to recompute. The same check is reachable
standalone as `cae_cli.py rotor-check` — and **since 19.09.2026 that is actually
true for BOTH**: the verb ran only the layout gate plus `ema_grenzen`, so it
answered „Layout OK“ with exit 0 for the fresh payload while the run refused the
very same payload with SF 0.87 and „Rotor fliesst sicher“ (identically for every
machine type, PM included). It now calls `_gate_rotor_stress` **itself** rather
than a second copy — same speed rule (`target.n_max` before `rpm_to`), same
material lookup, same wording, and the same computed relief paths from
`ema_rotorcheck.entlastung`, which had never reached the agent through this verb.
Exit 1 when it tears. See `BEFUNDE.md`. **And since 19.09.2026 it also runs the
machine-TYPE gate** (`_gate_laeufer`): `rotor_layout_check` inspects magnet
pockets, and a cage, salient-pole or armature rotor has none — its narrow spot is
a different one (the web over the cage slot, the pole foot with its centrifugal
force, the armature slot, the commutator). The verb reported „Layout OK" for a
separately-excited machine while the run refused it at the pole attachment; the
remedy is the same as for the centrifugal gate — call the pipeline's own gate, not
a second copy. The verdict is read from „ABGELEHNT" and **not** from the warning
sign: a ⚠ can be a finding that forbids nothing (a commutator longer than the
stack, a damper pitch close to the slot pitch), and conflating the two means
reading a note as a no. **Not covered yet:** balance-bolt holes and flux barriers
— a passing gate does not rule out a breakthrough from those.

**Selective re-run** (`run_pipeline(…, stages=<set>)`): when `stages` is a subset of
`{"geometry","field","structural","thermal","drivecycle"}` the saved `results.json` is
loaded first and only the chosen (slow/optional) stages are recomputed + merged back —
gated by the local `_do(name)` helper (`stages is None` ⇒ full run, original behaviour).
The cheap foundational stages **always** run (EM static field + speed sweep, structural
sweep, shaft connection, advanced EM, materials/summary) because everything downstream
needs the EM operating point `perf` and they cost <1 s; geometry (FreeCAD) is never
rebuilt in partial mode (existing `motor.FCStd` reused). `results["em"]` is built with
`.update` (not replace) so a partial run preserves saved field-animation metadata when
"field" is skipped. Driven by `POST /project/<id>/recompute` + the **"🔁 Stufen
nachrechnen"** panel in the results tab (uses the current form payload, so the forgotten
calc can be (re)configured first; `loadProjectById` now also repopulates the form via
`/template` so the form matches the viewed project).

1. **Geometry** — `build_full_motor_script()` → `run_freecad_script()` saves
   `motor.FCStd` and exports STEP in the same subprocess.
2. **CAD images** — `_save_cad_images()` renders PNGs for the report. The XY section
   itself lives in **`render_cross_section(geom, ax, beschriftung=…)`** (drawing only, no
   file, no figure), with the derived quantities both views share in `_schnittmasse` —
   so the image dataset (`ema_bilddaten`) draws the SAME picture, just unlabelled.
   `test_bilddaten.py` pins the two paths bit-identical.
3. **EM field (static)** — `ema_analysis.run_em_analysis()` at rotor angle 0;
   caches an open-circuit calibration factor `sf_ref` reused for all loaded frames.
4. **Field animation** — for each RPM in the sweep × N frames, re-solve the FDM
   with stator currents (`estimate_dq_currents`); frames go to `_frames` (base64)
   **and** disk (`frames/frame_XXXX.png`).
5. **EM speed sweep** — analytical `compute_performance()` across the RPM range.
6. **Structural FEM** — `build_rotor_fem_script(..., mesh_mm=struct_mesh_mm,
   magnet_walls=…)` → CalculiX **once** at max RPM (worst-case centrifugal).
   **Die Magnete werden nicht vernetzt — ihre Fliehkraft wird seit dem 22.10.2026
   trotzdem gerechnet** (`ema_magnetlast`, s. eigener Abschnitt unten). Bis dahin
   fehlte sie vollstaendig: vernetzt wird nur das Rotoreisen, die Taschen sind
   darin Luft, und `*DLOAD CENTRIF` wirkt ueber die Dichte des BLECHS. Gemessen
   war die vergessene Last am Steg der **groessere** Posten (168 MPa gegen 94 MPa
   Ringspannung bei 12.000 1/min), und der Gate-Wert P99 steigt mit ihr um
   **53 %** (582 → 893 MPa an `smoke_test.GEOM`, 16.000 1/min). **Gespeicherte
   Projekte sind davon betroffen** — ihre `safety_factor_fem`/`max_safe_rpm`
   kennen diese Last nicht. Meshes **only** the `"Rotor"`
   solid (rotor iron) — the stator, magnets and **hairpin winding heads are excluded**
   from the strength calc by construction (separate `Coils_A/B/C` / `Stator` objects);
   the part selection requires `"Rotor"` and never falls back to another body. Mesh
   fineness is settable (`struct_mesh_mm`, Gmsh `CharacteristicLengthMax`). **Do NOT set
   `mesh.ElementOrder` explicitly** — it makes CalculiX emit a results-less `.frd`
   (FreeCAD's default order works). **Robustness ladder** (`build_rotor_fem_script`):
   thin iron bridges in aggressive multi-layer pockets make a single mesh+solve flaky
   (degenerate tets → results-less `.frd`). Mitigations: mesh-quality flags
   `OptimizeStd=True` + `MeshSizeFromCurvature=14` + `CharacteristicLengthMin` (NOT
   `OptimizeNetgen` — yields a 0-node mesh in this Gmsh build), and a **retry over mesh
   sizes** `[mesh_mm, ×0.65, ×1.4]` that re-meshes + re-solves until the `.frd` actually
   contains a ` -4  DISP` block (`_frd_has_disp`) — only then is an attempt a success;
   otherwise the FAILED `fem_result` carries an `attempts` list (surfaced in the pipeline
   log) before the analytical fallback. Result read from the `.frd` via `_parse_frd_full`
   (`run_freecad_script` also has a regex fallback for the markers, since a fine mesh's
   nonpositive-Jacobian dump can scramble the stdout lines).
6b. **Deformation post-processing (rpm² linearity)** — a centrifugal load is a body
   force ∝ ω² and linear-elastic FEM is linear in the load, so **both** displacement
   and von-Mises stress scale exactly with `(rpm/rpm_solve)²`. From the single solve
   `_deform_extract` + `_render_deform_single` produce high-res single images
   (`struct_img_px`, up to 5000 px) at **Nennlast** (`rpm_from`), **Maximaldrehzahl**
   (`rpm_to`) and **Berstdrehzahl** (`_burst_rpm` = `rpm_solve·√(Sy/σ_solve)`, where
   SF→1), all at one fixed exaggeration so the growth is comparable. `_deformation_video`
   renders an rpm 0→max ramp (fixed exaggeration, displacement growing with rpm²) to
   `frames_struct/` → `anim.mp4` (served via `/project/<id>/video/struct`).
   `results["deformation"]` = `{chart_b64, stats, images:[{tag,label,file,stats}],
   video:bool, burst_rpm, source:"fem"|"analytical"}`; the max-speed image is also copied
   to `charts/deformation.png` for the PDF report. **Fallback:** when CalculiX produces no
   valid result (thin/disconnected iron bridges in aggressive multi-layer topologies make
   the solve flaky), `_analytical_deform_arrays` supplies a rotating-disc (Lamé, plane-
   stress) deformation field instead, so the Verformung tab always shows the radial growth
   (`source:"analytical"`, image titled "Verformung (analytisch)"). The analytical case is
   axisymmetric, so it is **rendered smooth** by `_render_deform_analytical` — a filled
   annulus coloured by |u(r)| with undeformed + exaggerated-deformed OD/bore outlines —
   NOT the FEM per-node scatter `_render_deform_single` (which looked like a confusing
   point cloud and got mistaken for a mesh; the analytical model has no mesh and no magnet
   pockets — those exist only in the real FEM, which meshes the pocketed "Rotor" solid).
   `_deformation_video` takes `smooth_mat=mat` to use the same smooth renderer per frame.
   Magnetic settings have
   their structural mirror in the UI (mesh/img-px/video/frames), via
   `struct_mesh_mm/struct_img_px/struct_video/struct_frames`.
7. **Structural sweep** — analytical Lamé sweep; finds max safe RPM (SF ≥ `SF_TARGET`
   = **1.3**, one module constant in `ema_pipeline.py`). The bore hoop stress comes
   from `ema_rotorcheck._bore_hoop_mpa` in the conservative **plane-strain** state —
   the earlier in-line form used `ρω²/8·[(3+ν)R²+(1+ν)r²]` and under-estimated by
   ~2×. Existing `results.json` from before that fix are therefore not comparable.
   **FEM derating (important):** the analytical disc model misses the stress
   concentration at the thin iron bridges over the magnet pockets, so `max_safe_rpm`
   is additionally derated by the CalculiX result — since stress ∝ rpm² and the solve
   is linear, the FEM-safe speed is `rpm_solve·√(SF_fem/SF_TARGET)` and the **more
   conservative** of analytical/FEM is reported. Without this the summary showed
   `max_safe_rpm = rpm_to` even when the FEM safety factor was 0.21 (rotor yields).
   `results["summary"]` now also carries `structural_ok`, `safety_factor_fem`,
   `fem_rpm`, `fem_sigma_vm_MPa`.
7b. **Shaft–core connection** — `connection_assessment` (analytical, no FEM) →
   `results["connection"]` + `charts/connection.png`.
7c. **Drehmoment-/Leistungskennfeld** — `ema_analysis.power_envelope(geom, em_advanced,
   rpm_max=max_safe_rpm, T_rated_Nm=…)` → `results["power"]` + `charts/power.png`
   (`_power_chart`). Beantwortet „was **kann** die Maschine?" (bisher gab es nur die
   *angeforderte* Last `load_nm` und Verlustleistungen). Für jede Drehzahl wird auf
   einem (I_s, β)-Raster der beste zulässige Punkt unter **Strom-** (`INVERTER_I_MAX`)
   und **Spannungsgrenze** (`INVERTER_V_DC`, beide neu als einzige Quelle in
   `ema_analysis`, vorher Literale in `estimate_dq_currents`) gesucht — daraus fallen
   Konstantmoment-, Feldschwäch- und MTPV-Bereich ohne Fallunterscheidung heraus.
   Zweite Kurve = zusätzlich auf `ema_thermal.rated_torque` gedeckelt (Dauer/S1);
   `cont_limited_by` sagt, ob Kühlung oder Strom bindet (bei großzügiger Kühlung
   fallen beide Kurven zusammen — sonst sieht das wie ein Fehler aus). **Grenzen, die
   im UI mitstehen:** Ld/Lq sind ungesättigt (der FDM rechnet linear), Ströme auf
   **1 Wdg/Nut** normiert wie `Kt`, Verluste nicht abgezogen (Wellenleistung).
   `summary` trägt `P_max_kW`/`P_max_rpm`/`P_cont_max_kW`/`T_peak_max_Nm`; UI:
   Karte im Ergebnis-Untertab **🔄 EM-Kennlinie** (`renderPower`) + zwei Kacheln im
   Kennwert-Raster.
8. **Thermal LPTN** — `ema_thermal.run_thermal_analysis()` (steady + transient over 30 min).
9. **Drive cycles** — optional WLTP-3b / full-load / trailer / CSV, each with per-cycle thermal.

Output is assembled into a `results` dict and persisted to
`<project_dir>/results.json` + `meta.json`. Charts are stored both inline (base64
in `results`) and as files under `charts/`.

### Eigener Rechensatz, zweiter und dritter Löser, Topologieoptimierung

`ema_deck.py` · `ema_z88.py` · `ema_aster.py` · `ema_topopt.py` — ein zweiter Weg zur
Rotor-Festigkeit **ohne FreeCAD**. Der bestehende FreeCAD/ccx-Pfad bleibt unverändert und ist weiter
die Vorgabe (`struct_solver="freecad"`).

**Warum überhaupt.** Eine Topologieoptimierung braucht **je Element einen eigenen
E-Modul**; FreeCADs `.inp`-Schreiber kann das nicht, CalculiX kann es über
`*SOLID SECTION` je `ELSET` und Z88 über Materialsätze. Dazu kommt die Rechenzeit:
eine Optimierung sind 30–80 Löserläufe.

Gemessen am Projekt `20260820_083301_test_pi_c2` (Delta-IPM, 3 Polpaare):

| Weg | Elemente | Zeit |
|---|---:|---|
| FreeCAD + ccx, Vollrotor | 797.275 C3D4 / 177.392 Knoten / 40 MB `.inp` | Minuten + ~40 s FreeCAD-Start |
| eigener Satz, Polsektor | 13.669 | 0,4 s vernetzt · ccx 0,35 s |
| eigener Satz, Vollrotor | 37.066 | 1,2 s vernetzt · ccx 1,5 s · z88r 2,1 s |
| Topologieoptimierung (Sektor) | 13.669 | 0,78 s je Iteration, Konvergenz nach 22 |

**Zwei Netzformen, weil die Randbedingungen es erzwingen.** `ema_deck.baue(...,
sektoren=1)` liefert einen Polsektor mit periodisch gepaarten Schnittflächen; die
zyklische Symmetrie wird als `*EQUATION` je Knotenpaar geschrieben (nicht als
`*CYCLICSYMMETRYMODEL`, das zusätzlich Flächendefinitionen bräuchte, deren Zuordnung
zu raten wäre). Das kann **nur CalculiX**. `sektoren=0` liefert den vollen Rotor —
Z88 kennt weder zyklische Symmetrie noch schiefe Symmetrieebenen, und die Schnitt-
ebenen eines Pols liegen nicht auf Koordinatenachsen. Für den Vergleich ist das
ohnehin richtig: dann sehen beide Löser bitgleich dasselbe Netz.

**Lastfall.** Fliehkraft bei `rpm`, beide Stirnflächen axial gehalten (ebener
Verzerrungszustand — der konservative Fall, auf den `ema_rotorcheck` schon torwacht).
Die Bohrung wird **nicht** eingespannt; das wäre ein anderes Problem als der frei
rotierende Ring der analytischen Formel. Stattdessen drei Punktfesseln gegen die
Starrkörpermoden, die gemessen 0,004 % der Fliehkraft tragen.

**Der Löservergleich.** Gleiches Netz, gleiche Last, gleiche Größen auf allen Seiten
(dafür schreibt der `.inp` zusätzlich `*EL PRINT` — das `.frd` trägt knotengemittelte
Werte, Z88 dagegen Gausspunkte):

| Größe | CalculiX | Z88 | Abw. |
|---|---:|---:|---:|
| σ_v Mittel | 57,15 MPa | 57,15 MPa | 0,00 % |
| σ_v P99 | 128,89 MPa | 128,90 MPa | 0,01 % |
| Ringspannung Bohrung | 161,57 MPa | 161,62 MPa | 0,03 % |
| u_max | 40,59 µm | 40,60 µm | — |

Und mit **Code Aster** als drittem, an einem 5.745-Knoten-Vollrotor (21.822 Tet4,
12.000 min⁻¹, `--solver alle`):

| Größe | CalculiX | Z88 | Code Aster | max. Abw. |
|---|---:|---:|---:|---:|
| σ_v Spitze | 153,620 MPa | 153,640 MPa | 153,620 MPa | 0,013 % |
| σ_v P99 | 105,870 MPa | 105,880 MPa | 105,870 MPa | 0,009 % |
| Ringspannung Bohrung | 117,080 MPa | 117,090 MPa | 117,080 MPa | 0,009 % |

**Dass ccx und Aster auf die zweite Nachkommastelle gleich herauskommen, ist die
richtige Erwartung und kein Verdacht** — der Tet4 ist ein Element konstanter Dehnung,
seine Spannung folgt exakt aus den Knotenverschiebungen, und zwei korrekte
Direktlöser auf EINEM Netz müssen deshalb auf Rundungsniveau übereinstimmen.
Nachgemessen Element für Element: größte Abweichung der Vergleichsspannung
**6,0·10⁻⁵ MPa bei 157,6 MPa Spitze = 3,8·10⁻⁵ %**, `u_max` beide 23,084 µm. Der
**Verdachtsfall wäre eine BITgleiche Zahl** gewesen (dann läse ein Löser die Ausgabe
des anderen); `test_aster.py --echt` prüft beides — klein genug UND nicht null.

Das prüft **Löser und Rechensatz**, nicht das Netz und nicht das Modell.

**Fünf Dinge, die gemessen und nicht angenommen wurden** — jedes davon ist ein Fehler,
der plausibel aussah:

1. **Z88 kennt keine Fliehkraft.** Das `ROMEGA`/`OMEGA` in `z88r` ist der
   SOR-Relaxationsfaktor. Die Last kommt als konsistente Knotenkräfte, isoparametrisch
   integriert mit echter Jacobi-Determinante. Bei Tet10 sind die **Eckkräfte negativ**
   (−1/20 / +1/5), weshalb `Σ|f|` als Prüfmaß untauglich ist; geprüft wird
   `Σ f·x = ∫ b·x dV` (Tet10: 0,00 % Abweichung).
2. **Z88s Materialdatei ist leerzeichengetrennt**, trotz der Meldung „Material-CSV".
   Ein Komma ergibt still `nue=0`, und der Löser läuft sauber durch.
3. **`z88r` braucht zwei Läufe und `LD_LIBRARY_PATH`.** `-t` schreibt `Z88R.DYN`
   („build by Z88R Testmode"), das `-c` dann liest; das eigene MKL steht nicht im
   RPATH. `Z88MAN.TXT` ist eine Schlüsselwortdatei, keine Zahlenzeile — nirgends
   dokumentiert, aus dem Binary erschlossen.
4. **`gmsh.initialize()` braucht `interruptible=False`.** Sonst setzt Gmsh einen
   Signalhandler, und das geht nur im Hauptthread: aus einem Flask-Worker scheitert
   die Vernetzung — also genau dann, wenn die Route im Browser benutzt wird, und nie
   im Test. `test_deck.py` vernetzt deshalb aus einem Nebenthread. **Und die Falle
   gilt je AUFRUFSTELLE, nicht je Modul:** am 20.09.2026 fehlte die Flagge in
   `ema_em3d_harm`, `ema_em2d_harm` und `ema_em2d_stat`, und der ASM-3-D-Lauf brach
   im Browser genau damit ab, sobald `run_em3d` ihn dorthin verzweigte — über
   `cae_cli.py` (Hauptthread) war derselbe Weg grün. Wächter ist deshalb
   **`test_nebenthread.py`**, und seine wichtigere Hälfte ist die **statische**:
   sie geht ALLE `gmsh.initialize(`-Aufrufe im Baum durch, findet also auch das
   nächste neue Modul (s. `BEFUNDE.md`).
5. **Gmsh liefert `numpy.float64`.** Die reisten durch Lasten und Kennzahlen bis in
   die Ergebnisse, wo der stdlib-JSON-Kodierer sie nicht schreiben kann — ein Lauf
   wäre erst ganz am Ende gescheitert. `_ernte` wandelt in echte `float`.

**Topologieoptimierung** (`ema_topopt.py`): SKO (spannungsgetrieben, Vorgabe) und
SIMP/OC. Gesteuert wird eine **relative Dichte**, aus der **beide** Materialgrößen
folgen: `E = E0·ρ^p` **und** `Masse = ρ0·ρ`. Nur den E-Modul zu senken wäre bei einer
Volumenlast falsch — volle Masse an weichem Material ergab gemessen 1822 MPa gegen
eine Fließgrenze von 340 MPa. Weil Z88s Materialdatei gar keine Dichte kennt, skaliert
dort zusätzlich die Fliehkraft mit ρ. Die SKO-Regelung ist **multiplikativ**
(Fully-Stressed-Design mit Schrittgrenze); additiv und mit `σ/ρ` zurückgerechnet
sprangen die Dichten zwischen 0,001 und 1, ohne je zu konvergieren. `sigma_ref` kommt
ohne Angabe aus `yield_mpa / 1,3` — **derselben Sicherheit wie `SF_TARGET`**.
Sperrbereiche (Wellensitz, Rotoraußenrand, Saum um jede Tasche) sind Parameter, keine
Konstanten; ohne sie optimiert das Verfahren die Flusspfade weg. Das Ergebnis ist ein
**Dichtefeld, kein Bauteil** — `ableseempfehlung()` rechnet es auf die parametrischen
Rotorgrößen zurück. **Z88Arion**, das naheliegende Werkzeug, gibt es nicht für Linux.

`struct_solver` kennt jetzt `freecad` | `ccx` | `z88` | `aster` | `beide` (ccx+z88)
| `alle` (alle drei). **Den Polsektor kann nur CalculiX**: Z88 kennt weder zyklische
Symmetrie noch schiefe Symmetrieebenen, und Aster bekommt die `*EQUATION`-Paarung in
der `.mail` nicht geschrieben — sobald ein zweiter Löser mitläuft, wird deshalb der
volle Rotor vernetzt, und dann sehen alle bitgleich dasselbe Netz.

Bedienbar an drei Stellen: `cae_cli.py struktur|topopt`, `POST /struktur_eigen`
(synchron) und `POST /topopt` (NDJSON je Iteration, echt streamend über eine Queue),
und im Browser über das Feld „Rechensatz & Löser". In der Pipeline schaltet
`struct_solver`; ohne `.frd` fällt Stufe 5b auf die analytische Näherung zurück (ein
Pfad, den der Code schon hatte), und das Log sagt es, statt die fehlenden
Verformungsbilder zu verschweigen.

### Voreinstellungen „Entwurf / Detail" (Berechnungs-Tab)

Zwei Knöpfe über den Analyse-Einstellungen (`applyCalcPreset`, `CALC_PRESETS`) setzen
Frame-Zahl, Frame-/FDM-Auflösung, Drehzahlschritt und die Struktur-Einstellungen:

| | n_frames | frame_res | fdm_res | rpm_step | struct_solver | Netz | Video |
|---|---:|---:|---:|---:|---|---:|---|
| 📐 Entwurf | 12 | 180 | 300 | 1000 | `ccx` | 4 mm | aus |
| 🔬 Detail | 36 | 300 | 800 | 500 | `freecad` | 2,5 mm | an |

**Die Marke wird aus den Feldern abgeleitet, nicht gemerkt** (`_calcPresetName`) —
damit stimmt sie auch nach „Projekt als Vorlage" oder einer wiederhergestellten
Sitzung, und ein einzeln geänderter Wert fällt sofort auf „eigene Einstellung"
zurück. Die Feld-Darstellungsarten (Ankerrückwirkung, Last-Rampe) fasst keine
Voreinstellung an: das ist eine Anzeigewahl, keine Genauigkeitsfrage.

**Warum keine Voreinstellung unter N=300 liegt** — gemessen (Alpenpass, vasym, p=3,
36 Nuten, `saturate=True`): `B_gap` (0,477 T) und `Kt` (0,031) sind über
N = 120…600 auf die vierte Stelle **identisch**, während die Rechenzeit um Faktor
127 steigt; sie kommen aus `_analytical_Bgap`, nicht aus dem Gitter. An der
Auflösung hängt allein die **Form** der Luftspaltwelle: die Grundwelle liegt bei
N=120 um −92 %, bei N=240 um −52,5 % und ab N=300 um −2,8 % daneben. Der Entwurf
darf deshalb auf 180 px gehen — die Berichtsbilder rendern über `_emf_N` mit der
doppelten Auflösung, also bei 360.

**`fdm_resolution` unter 700 ist wirkungslos** und sagt das jetzt auch im Hilfetext:
`run_pipeline` hebt den Wert für das Luftspaltprofil auf
`max(fdm_res, AIRGAP_PROFILE_N=700)` an. Wirksam ist dort nur die Stufe 800.

**Der Laufzeitschätzer war um mehr als eine Größenordnung zu niedrig** und ist
korrigiert. Er rechnete mit EINER Faktorisierung je Rotorwinkel (0,41 s bei N=300)
plus billiger Rück-Substitution je Drehzahl — richtig, solange die Frames linear
liefen, überholt seit sie mit `saturate=True` rechnen (s. „Kostenrealität der
Animation"). Außerdem zählte er nur die Rotation, nicht die je `n_frames` weiteren
Frames von Ankerrückwirkung und Last-Rampe. Jetzt: gemessene Sekunden je Frame ×
(`n_rpms·n_frames` + Zusatzdarstellungen), mit dem Hinweis, dass Geometrie/CAD,
Struktur-FEM und Thermik obendrauf kommen. Ergebnis: **9 Min. für Entwurf, 2,7 Std.
für Detail** an der Standard-Drehzahlspanne.

**Nebenbefund, mitbehoben:** `applyPayload` stellte `struct_solver` nicht wieder her,
obwohl `buildPayload` ihn schickt — „Projekt als Vorlage" holte also stillschweigend
den Löser des zuletzt angesehenen Formulars statt den des Projekts.

### Aufsicht ueber PI und algorithmische Entscheidung (30.10.2026)

Drei Module, **ohne Sprachmodell im Urteil**, entstanden aus der Beobachtung, dass PI mit dem lokalen
Modell viel redet und nicht verlaesslich bewertet:

* **`ema_pi_waechter.py`** — liest PIs Sitzungsdatei (`~/.pi/agent/sessions/<cwd>/*.jsonl`) und rechnet
  Denkzeichen je Werkzeugaufruf, identische/hintereinander gleiche Aufrufe, Fehler in Folge und
  **ungedeckte Zahlen** (im Text, in keinem Werkzeugergebnis). Urteil `ok|warnen|eingreifen` mit Satz,
  der PI zu sagen waere. Greift selbst nie ein. Schwellen an PIs eigenen Sitzungen geeicht
  (`--eichung`): zwei von acht Laeufen hatten 31 k / 81 k Denkzeichen am Stueck ohne Aufruf; die
  „zehn identischen Wiederholungen" aus einer ersten Zaehlung waren ein Kuerzungsartefakt (exakt: 0).
* **`ema_magnetschluss.py`** (`cae_cli.py magnetschluss`) — Streuanteil aus der Flussbilanz des
  Vektorpotentials (`1 - A_Spalt/A_Magnet`). **Die Zahl entscheidet; ein Sehmodell liest nur das eigens
  gezeichnete Bild (rot = bleibt im Laeufer) gegen.** Gemessen: auf dem normalen Feldbild antworten beide
  getesteten Sehmodelle dreimal dasselbe; auf dem eigenen Bild ordnen sie richtig, nennen aber die Stufe nie
  richtig. **`N_MIN = 300`**: bei N=240 kommt 0,03 statt 0,40 heraus. Schwellen (0,35 / 0,50) sind an drei
  Beispielgeometrien geeicht, und der Wert fuer „Kurzschluss" liegt ausserhalb des Schemas (`magAngle` >= 40).
* **`ema_entscheidung.py`** (`cae_cli.py entscheide`) — Tore (`ema_sicherheit.pruefen` + Magnetschluss),
  EIN Ziel (`leistungsdichte|moment|leicht`), Abstand; unter 5 % „kein klarer Sieger" (Exit 3), besteht keiner,
  nennt es das bindende Tor (Exit 1). Beide Module stehen im Werkzeug-Fingerabdruck.

* **Preisvariante** (`ema_preistabelle.py`, `paarvergleich --preis`, `ema_screen.PREIS_FAKTOR`) — eine große
  Tabelle über alle Material- und Bauartoptionen aller Maschinenarten, nach Kosten sortiert. Der Preis je kg hing bis
  dahin am Bauteil, nicht am Werkstoff: Ferrit kostete je kg wie N50. Jetzt Faktoren auf den Grundpreis (Platzhalter,
  nur die Rangfolge zählt); ohne Werkstoffangabe gilt der alte Preis. `entscheide --ziel guenstig` nutzt dieselben
  Preise. Die Spalte `gilt` übernimmt `ema_entscheidung.SAETTIGUNG_ABWEISEN`; axial führt `ema_axial_vergleich` seine
  Kosten selbst. **Montage** (`ema_montage.py`) ist ein eigener Kostenposten `montage_EUR` und steht in `gesamt_EUR` jeder Bauart: je Handgriff (Magnetstück setzen, Hairpin formen + schweißen, Nut wickeln, Blechpaket, Welle fügen, Wuchten; ASM Käfig, EESM Spulen, GSM Kommutator). Gestaffelte Schrägung und mehr Magnetstücke/Leiter kosten dadurch Geld; vorher war eine 72-Stück-Maschine so billig wie eine mit 12. Platzhalter, ca. ein Drittel der Materialkosten. Axial führt die Montage noch nicht. Test: `test_preistabelle.py`.

* **Bearbeitung** (`ema_bearbeitung.py`, `kosten["bearbeitung_EUR"]`, eigene Spalte in der Preistabelle): Schnittlänge je Blech (Nuten, Magnettaschen, Barrieren, Wuchtbohrungen) mal Blechzahl plus Werkzeugzuschlag je Kontur, Welle drehen/bohren (eine Hohlwelle kostet damit Geld, spart nur Masse), Magnetzuschnitt (dünner als 4 mm teurer). Platzhalter, nur die Ordnung zählt. Axial führt sie noch nicht. Der Modellkatalog (`ema_modelle`) stellt das Vorgabemodell nach oben (`standard`).

* **Bericht: „Wie es zu dieser Auslegung kam“** (`ema_entstehung.py`, `test_entstehung.py`) — Auftrag/Entscheidungen mit Gründen, Verlauf aus `project.json` `evolution` mit dem Befund jeder abgelegten Rechnung, Beanstandungen der Prüfungen, Herkunft, Werkzeugstand-Wechsel. Ohne Sprachmodell, fehlende Ablage steht als fehlend da (ältere Projekte haben keine). Der Prompt verbietet dem Modell, den Weg selbst nachzuerzählen.

* **Berichtsvorlage (LaTeX)** (`berichtvorlage/kopf.tex` + `titelseite.tex`, `ema_report.titelseite_felder/titelseite_tex/_render_mit_vorlage`): Titelseite mit Eckdaten und Kennzahlen, Inhaltsverzeichnis, Kopf-/Fußzeile (Projekt, Werkzeugstand, Seite x von y), Überschriftenfarben. Gilt für Einzel- und agentischen Bericht (`render_pdf(titelseite=…)`); bricht sie ab, rendert `render_pdf` im bisherigen Layout. Test: `test_berichtvorlage.py`.

* **Magnetsuche und Layout-Heilung** (`ema_magnetsuche.py`, `ema_magnetheilung.py`, Verb `magnetsuche`, `test_magnetsuche.py`): Auslöser war ein PI-Lauf mit 46 handgesetzten `magnetschluss`-Aufrufen ohne Ergebnis. Die Suche zieht aus Bereichen, filtert am Layouttor (0,4 ms/Kandidat), misst die `messen` am weitesten auseinanderliegenden parallel (8 Messungen ≈ 2,5 min) und ordnet nach Stufe, dann `B_gap`. Die Heilung sucht per Raster (1–3 Parameter, kleinste Änderung in Schemabruchteilen) die nächste gültige Einstellung und steht in der Meldung von `magnetschluss`/`rotor-check`. Eine Vorhersage der Streuzahl gibt es **absichtlich nicht**: an 40 Messungen erreichte die beste Formel r=0,5 und die Stufe in 40–60 %. Surrogat erst, wenn die Suche genug Messungen gesammelt hat.

* **Erfahrungsdatenbank und Lernprogramm** (`ema_erfahrung.py`, `ema_lernprogramm.py`, Verben `erfahrung`/`lernprogramm`, `test_erfahrung.py`): Erfahrung ist **kein Tor**, sondern Symptom → Hebel, und jeder Hebel wird an der konkreten Geometrie nachgerechnet (Halbierung auf die kleinste Aenderung, die das Symptom unter 95 % des Knies bringt; Nebenwirkungen als neue Symptome = Konflikt; Preis als Momentmass `B_gap·D_r²·L` und Nuttiefe). Grund ist gemessen: bei 9 mm Restjoch senkt Rotor 188,6→175 mm B_joch 2,31→1,31 T, „mehr Pole" nur auf 2,04 T bei Zahn 1,93 T — eine Faustregel haette das Falsche empfohlen. Erfahrungen versioniert im Modul, Belege/Zaehler zur Laufzeit in `~/cae_projekte/_lernen/erfahrung_belege.jsonl`; nichts davon geht in den Agentenkontext. Seit 31.10.2026 mit **Trainingsplan** (Bauform × Polpaare reihum, 30 Zellen; Magnetmaße skalieren mit dem Läufer, sonst blieben 11 Zellen leer), **Kombinationen** (`ema_erfahrung.kombinationen`: A zur Hälfte, dann B; Pareto gegen die Einzelhebel, `bedarf_b` = wie viel B noch nötig ist, 0,5 = linear) und **qwen**: ein Hintergrundfaden kommentiert jede Runde in `protokoll.log` (entscheidet nichts), in der reservierten Auswertungszeit schreibt qwen `deutung_qwen.md`, jede Zahl gegen den Bericht geprüft (`ema_chat.deckung_pruefen`). **Preis** ist das Spitzenmoment an Strom-/Spannungsgrenze (`moment_erreichbar`, mit Reluktanz), daneben Kt (ungerundet, /p²), Nuttiefe, Außendurchmesser — das frühere Momentmaß `B_gap·D_r²·L` hat die Preisprobe widerlegt (BEFUNDE 31.10.2026). Knopf: Reiter 🧠 oben (`POST /lernprogramm {minuten, auswertung, kombinieren, qwen}`, `GET /lernprogramm/status|laeufe|bericht/<marke>`, `POST /lernprogramm/abbrechen`). Gemessen (3 min, seed 21): ~1800 Entwürfe; Stator größer/Nut flacher 100 %, Rotor kleiner ~90 % bei −2,8 % Spitzenmoment, mehr Pole ~9 %; Paare aus Stator/Nut/Rotor verhalten sich linear (bedarf_b 0,50), Paare mit „mehr Pole“ stehen sich im Weg (1,00). **Lernbereiche** (`BEREICHE`): `bauformen` (Bauform × p), `materialien` (die vier Elektrobleche × p — dafür liest `ema_erfahrung` jetzt `payload["stator_lam"]`; vorher rechnete jede Prüfung mit dem M270-Knie) und `bericht` (lernt nichts, fasst alle Läufe zusammen, qwen deutet). **„Was soll ich heute lernen?“** fragt der Reiter 🧠 (`GET /lernprogramm/frage`) und das Terminal (`lernprogramm` ohne `--bereich`, nur an einer TTY; ein Agent bekommt den Vorschlag). Am Ende jedes Laufs steht ein **Lernvorschlag** fürs nächste Training — aus den Zahlen (nie gelernter Bereich, dünne/leere Zellen, Konflikte > 5 % als Stufe-2-Kandidaten), qwens Abschnitt 3 daneben — in `bericht.md`, `<lauf>/vorschlag.json` und `_lernen/naechster_vorschlag.json`, die als Vorauswahl dient. Nur PSM.

Test: `test_pi_aufsicht.py`. Ereignisse dazu: `~/hermes/buch/ereignissprotokoll_ema/ereignisprotokoll.md` (E-27 ff., gehört zum Buch, nicht in Git).

### Handy-Pfad (`ema_mobil.py` / `ema_mobil.html`, Routen `/m…`)

Zweiter, bewusst schmaler Bedienweg: **Maße → Halbpol zeichnen → vier Betriebspunkte
mit dem 2D-FDM-Löser**. Kein CAD, keine Festigkeit, keine Thermik, kein Fahrzyklus,
kein Bericht. Der Löser läuft immer auf dem Rechner — das Handy ist Eingabe- und
Anzeigegerät.

**Warum eine eigene Seite statt `ema.html` responsiv zu machen:** `ema.html` hat auf
643 kB **null** `@media`-Regeln, ein Layout aus Splittern und festen Seitenbereichen,
und sein Designer hört nur auf Maus-Ereignisse (`dsnMouseDown` …). Geteilt wird nicht
Code, sondern das **Datenmodell** (`customLegs`) und der **Löser**.

Routen (alle in `server.py`, umgesetzt in `ema_mobil`): `GET /m` (Seite) ·
`GET /m/<datei>` (Manifest/Service Worker/Symbole, **ohne** Token — sonst keine
App-Installation) · `GET /m/schema` · `POST /m/punkte` (NDJSON-Strom, eine Zeile je
fertigem Punkt) · `GET /m/zugang` (nur von `127.0.0.1`).

**Zugang:** ein gemeinsames Token in `~/cae_projekte/_session/mobil_token` (überdauert
Neustarts, Zurücksetzen = Datei löschen), als `?t=` oder `X-Mobil-Token`, Vergleich mit
`hmac.compare_digest`. `server.py` gibt beim Start Adresse + **QR-Code** aus
(`ema_mobil.zugang_text`, via `segno`; ohne die Bibliothek nur die URL). Die **übrigen
Routen bleiben offen** — sie abzusichern würde `ema.html` und `cae_cli.py` brechen.

**Vier Dinge, die gemessen und nicht geraten wurden:**

1. **`out_px` muss durchgereicht werden.** `render_preview_frame` hat den harten Boden
   `out_px = min(5000, max(1000, N))`. Gemessen bei N=180: 640 px → 2,33 s / **459 kB**,
   800 px → 640 kB, 1000 px → 889 kB. Die Rechenzeit hängt fast nur an `N`, die
   Übertragung fast nur an `out_px`; deshalb ruft `ema_mobil` `_field_frame` direkt.
   Vorgabe 640 px ⇒ vier Punkte in ~9 s und **1,7 MB** statt 3,6 MB.
2. **`N` gedeckelt auf 260** (`N_MAX`). Gemessen: N=140 → 1,23 s · N=200 → 2,84 s ·
   N=300 → 7,60 s je Punkt; ein Vierersatz bei 300 wäre 30 s.
3. **`rpm_base` an `estimate_dq_currents`.** `render_preview_frame` setzte
   `rpm_base=rpm` — dann liegt jeder Punkt per Definition an der Eckdrehzahl und
   es gibt nie Feldschwächung. Seit dem 15.09.2026 gibt es dort `rpm_base=None`,
   und `estimate_dq_currents` rechnet die Eckdrehzahl über
   `ema_analysis.eckdrehzahl` selbst (EINE Quelle, s. `BEFUNDE.md`).
4. **Die Vorgabepunkte fahren eine Momenten-Drehzahl-Linie, nicht vier Drehzahlen bei
   gleichem Moment.** Das 2D-Feld bei festem Rotorwinkel hängt nur von (i_q, i_d) ab,
   und die kommen **unterhalb der Eckdrehzahl allein aus dem Moment**. Für die
   Beispielmaschine liegt die Eckdrehzahl bei ~43 000 min⁻¹ (800 V) — 1000…20000 min⁻¹
   bei konstant 5 Nm ergibt viermal i_q 125,5 / i_d −65,1, also **vier identische
   Bilder**. `PUNKTE_DEFAULT` = 300/200/80/40 Nm über 1000/5000/15000/20000 min⁻¹; die
   Startzeile des Stroms meldet `rpm_base`/`alle_unter_eck`/`gleiche_last`, damit die
   App warnen kann statt den Nutzer rätseln zu lassen.

**Die gefährlichste Stelle** ist die Umrechnung Halbpol → `customLegs`: sie existiert
**zweimal** (JavaScript in `ema_mobil.html`, Python in `ema_mobil.py`), beide
zeichengetreu aus dem Halbpol-Spiegel in `oberflaeche/designer.js`
(`_dsnBuildPayload`). Laufen sie auseinander, rechnen Handy und
Schreibtisch aus derselben Zeichnung verschiedene Maschinen — und beide Ergebnisse
sehen plausibel aus. `test_mobil.py` führt die JS-Fassung mit `node` aus und vergleicht
sie mit der Python-Fassung.

**Serverseitige Vervollständigung der Geometrie:** `pruefe_anfrage` legt die
Client-Geometrie über `basis_geom()` (Vorgaben aus `ema_text2ema.SCHEMA`). Ohne das
scheitert der Lauf mit `KeyError: 'magThick'` — `ema_topology.magnet_legs` liest auch
bei `magShape:"custom"` parametrische Werte, und die App kennt nur ihre zehn Felder.
Der Schreibtischpfad kommt nicht in die Lage, weil er über eine bereits vollständige
`GEOM` legt (`oberflaeche/designer.js:_dsnBuildPayload`). Gefunden beim End-to-End-Lauf,
nicht von den Unit-Tests.

**`airGap` ist kein Schemaparameter** und kann keiner sein: die Statorbohrung folgt aus
Rotor und Spalt (`statorID = rotorOD + 2·airGap`, so auch `ema.html:dsnDims`). Die App
fragt den Spalt und zeigt die Bohrung als abgeleiteten Wert; `FELDER_ABGELEITET` trägt
die Grenzen.

**Offline (PWA):** `mobil/manifest.webmanifest` + `mobil/sw.js`. Hülle *cache first*,
`/m/schema` *network first mit Rückfall*, **`/m/punkte` nie gecacht** — ein
zwischengespeichertes Rechenergebnis wäre eine Lüge über eine geänderte Geometrie. Der
Entwurf liegt in `localStorage`; ohne Verbindung wird die Rechnung vorgemerkt und auf
Tastendruck nachgeholt, nicht selbsttätig.

Test: `test_mobil.py` (Legs-Gleichheit JS↔Python, Token, Routen inkl. 401/403/409,
Nutzlastgrenzen, dünne Geometrie, eine echte Punktrechnung, Vorgabepunkte ergeben
verschiedene Arbeitspunkte) — ohne Server, ohne FreeCAD.

### Canvas Designer (`ema.html` tab `designer`)

Free-form rotor designer: a standalone tab where the user enters the main dimensions
(statorOD, rotorOD, shaftD, air gap → statorID, stack length, poles, slots,
conductors/slot) and **draws ONE half-pole** on a dedicated `#designCanvas` — straight
magnets (drag a line = position+length+tilt, thickness from a field, N/S polarity
toggle, mouse + synced list) and free-form **flux barriers** (click a polyline, width
field). The half-pole is **mirrored across the d-axis** and the pipeline patterns it
over all poles with **alternating polarity**. `dsnBuild()` compiles the master into a
**full pole** of `customLegs` (master + d-axis mirror) + `customBarriers`, spreads them
over the current `GEOM`/form payload as `magShape:"custom"`, and runs the normal
analysis via the shared `_runAnalysisPayload(payload)`. JS lives in the
`// Designer-Tab` block (all `dsn*` functions top-level); `switchTab('designer')` calls
`dsnActivate()`. No JS↔Python topology mirror needed — the canvas emits the legs
directly. **Pole-local frame**: x=radial out, y=tangential, master d-axis = +x.
`dsnBuild()`'s payload builder is factored into **`_dsnBuildPayload()`** (also tags
`design_brief`/`design_rationale`/`design_source` when an AI design is active) and the
mirror loop now **dedups** coincident legs. **It force-disables the parametric
`genFluxBarrierQ/D` flux barriers AND `genBalanceBolts`** from the Geometrie tab — a
custom/Designer geometry draws its own rotor air slots as `customBarriers`, so the
Geometrie-tab toggles must not bleed in and add a second, unrelated set of slots/holes.
Other Geometrie-tab settings (material, cooling, shaft connection, bearings) are still
inherited.

**KI-gestützte Auslegung (paralleler Pfad, im Designer-Tab).** ONE generator
("🤖 KI entwerfen", `dsnAiGenerate` → `POST /design_ai_ranged`) plus per-magnet
optimisation + a per-design parameter study. All build on the same canvas/`dsnBuild`
plumbing — see `ema_design_ai.py` / `ema_design_optimize.py` in the file map:
- **🤖 KI entwerfen** (`dsnAiGenerate` → `POST /design_ai_ranged`): the single design
  generator. The user gives an **optional brief** + **von–bis ranges** for **statorOD /
  Länge / Welle-Ø / air gap** (air gap clamped to **0.5–3 mm** via `AIRGAP_RANGE`) +
  variant count `#dsn_ai_n` (1–99). Per variant those four dims are randomly sampled and
  **hard-forced** (`_apply_ranged_dims`: statorID/rotorOD derived from the chosen gap,
  **bore capped at `STATOR_SPLIT`·OD ≈0.68 so a real stator wall remains for slots + winding
  copper — not a bare sleeve — with `slotDepth` derived from that wall**, magnets re-clamped);
  the LLM fills material/poles/slots + draws a **half-pole**
  magnets/barriers layout, the brief (if any) is prepended to each variant's design task.
  Calculation runs at the **fixed speeds 1000/5000/15000/20000 1/min** —
  `design_variants_ranged` returns `rpm_list`, the UI stashes it in `_dsnRangedRpm`, and
  `_dsnBuildPayload` forwards it as `payload.rpm_list` (run_pipeline honours an explicit
  `rpm_list` over the from/to/step sweep). `applyDesignToCanvas` loads a variant onto the
  designer form + `DESIGN`; `dsnRunAllVariants` runs them sequentially through `/analyse`
  and pre-selects them in the compare picker. (`design_variants(brief,…)` / `POST /design_ai`
  still exist as the brief-only path but the UI now always uses the ranged generator.)
  Each variant carries a fast **`quality`** verdict (gut/schlecht, `_quick_eval`); the list
  shows 👍/👎 badges + **per-variant 👍/👎 correction buttons** (`dsnSetVariantVerdict` →
  `v.userVerdict`, toggle back to auto). `_dsnVerdict` = user override else auto. The active
  variant is tracked in `_dsnActiveVariant`; `_dsnBuildPayload` attaches the corrected verdict
  as **`payload.design_label`** → `run_pipeline` → `ema_training.upsert(label=…)` (manual
  `label_source="user"`, overrides the pre-sort). **👎 variants are NOT computed:** in
  `dsnRunAllVariants` any variant whose effective verdict (`_dsnVerdict`) is `schlecht` is
  **skipped** from the `/analyse` runs and instead posted to **`POST /training/design_rejected`**
  ({payload, quick-eval metrics}) → `ema_training.upsert(label="schlecht")` with a synthetic
  `ki_abgelehnt_*` id (no pipeline run), so a thumbs-down design still lands in the training set
  as schlecht without burning a full solve.
- **🎯 Magnete fein-optimieren** (`dsnOptimize` → `POST /design_optimize`): per-magnet
  optimisation of the drawn coordinates; the best layout is drawn back onto the canvas.
  Metric/goal/constraint dropdowns come from `/optimize/meta` (`dsnLoadOptMeta`).
- **📈 Parameterstudie für diesen Entwurf** (`dsnParamStudy`): runs `ema_paramstudy` on
  the drawn geometry (`_studyDesignPayload` override + `_CUSTOM_STUDY_PARAMS` filter).

Every AI run lands in the training dataset (`design_source:"ki"`, brief in the
instruction). The LLM emits a **half-pole** (y≥0); the d-axis mirror stays in
`dsnBuild`/`_mirror_legs`, never in the model output. **Half-pole is enforced everywhere:**
hand-drawing clamps `_evMM` to y≥0 (can't draw below the d-axis), and `_validate_layout`
forces magnet offsets ≥0 AND clamps every barrier point to y≥0 — so master geometry always
stays in the upper half and the mirror produces the full pole cleanly.

### Magnet topology system (`ema_topology.py`)

The rotor magnet arrangement is a **single source of truth**: `magnet_legs(geom)`
returns `(list[Leg], MotorTopoMeta)`. A `Leg` is a magnet placement in the
pole-local frame (x=radial out, y=tangential): `r_pos, offset, tilt, length,
thickness, mag_mode ("perp"|"tangential"|"radial"), mag_sign, mag_rot,
placement ("interior"|"surface"), layer`. Supported `magShape` codes: `v, vasym
(asymmetric V — per-arm opening via `magAsym`°, 0 ⇒ symmetric `v`), vv, u,
delta, pmasynrm, spm, halbach, spoke, bar, custom` (`custom` = legs supplied
explicitly via `geom["customLegs"]` from the Canvas Designer; free-form barriers via
`geom["customBarriers"]` carved in FreeCAD + the FDM raster + the 2D section).
`MotorTopoMeta` carries analytical
hints (`n_legs_per_pole, eta_hint, flux_focusing, reluctance_dominated,
is_surface, salient_xi_hint`) so `ema_analysis._analytical_Bgap` /
`estimate_saliency` branch on the topology without string checks.

**`estimate_saliency` was topology-blind and no longer is.** Its gap-ratio term
reads only `g` and `magThick`, so V, U, Delta, Doppel-V, Speiche and the flat bar
all came out with the *same* ξ at equal magnet thickness — the one distinction that
matters when those arrangements are compared (`ema_paarvergleich`). It now maps that
term over its own plausible span (`XI_GEO_SPAN = (1.6, 4.5)`) into the **researched
band for the topology** (`ema_referenz.SALIENZ_BAND`): the band says how far an
arrangement can be pushed at all, the geometry says where inside its band this rotor
lands. Two independent checks that this is not a rescaling — the measured 48N/8P pair
gives Speiche 2.61 and Doppel-V 3.30, and a rotor of that shape lands here at ≈2.5 and
≈3.2. `custom` has no band and keeps the old behaviour. **Existing results shift**:
everything downstream of ξ (MTPA d/q currents, field weakening, `compute_advanced_em`)
moves with it, so `results.json` from before this change are not directly comparable
on those keys.

Both consumers build geometry from these legs: `ema_freecad.build_full_motor_script`
(interior → pocket box cut + magnet solids; surface → annular arc-shell sector on
the rotor OD, no cut; **`surface_flat`** → flat rectangular tile, no pocket/caps —
used by the **Halbach** array, which is `segPerPole` (default 6) STRAIGHT flat magnets
per pole tangent to the OD with rotating magnetisation) and `ema_analysis._rasterise`
(interior box mask + air caps / surface annular-wedge / `surface_flat` bare box,
magnetisation by `mag_mode`). **`ema.html` has a hand-mirrored
`magnetLegs(GEOM)`** (+ `_maxMagnetWidth`) — change both together. The **V-form**
pocket can be parametrised two ways (`geom["pocketMode"]`): `"position"` (default —
`magDepthRel` radial seat + `magWidth` length) or `"diameter"` (`pocketOuterD` /
`pocketInnerD` + `magAngle`: inner corner at `pocketInnerD/2` → `r_pos =
√(r_inner²−d_half²)`, length so the outer corner reaches `pocketOuterD/2`). Both
modes are mirrored in `_build_v`/JS `magnetLegs` and gated by `test_js_mirror_diameter_mode`. Magnet
segmentation (`nAx`, `nCirc`) scales magnet-eddy loss ~1/n² with a skin-depth
check in `ema_thermal.compute_losses`; advanced EM metrics (Ld/Lq, MTPA, Isc,
demag) are in `ema_analysis.compute_advanced_em` → `results["em_advanced"]`.

**Magnetisation orientation** (`geom["magOrient"]`, default `"transverse"`): the
**Magnet-Orientierung (Polung)** dropdown, transverse/longitudinal — a 90° swap of the
per-leg magnetisation. `"transverse"` = long magnet side carries the N/S poles (M ⊥
long axis, historical); `"longitudinal"` = short side carries the poles (M ∥ long axis).
(It does NOT control Halbach — that is its own `magShape`.) The 90° swap is applied
AFTER the per-`mag_mode` direction in **both**
`ema_analysis._rasterise` and the hand-mirrored magnetisation block in
`ema.html`'s `stepPhysics` (the `if … === "longitudinal": (mdx,mdy)=(-mdy,mdx)`
swap MUST stay identical in both, so the live preview and the FDM frames match).
It is not part of `magnetLegs`, so the topology mirror test does not cover it —
edit both spots together by hand.

Crucially, the FDM field is **calibrated** to the orientation-blind analytical
`B_gap` (`run_em_analysis`: `sf = B_analytical / pk_fdm`), which would otherwise
renormalise the rotation back out (the displayed amplitude would look unchanged —
only the live raw-SOR preview would react). So `ema_analysis._orient_factor(geom)`
scales `_analytical_Bgap` by the ratio of the radial magnetisation projection
mean|M·r̂|_chosen / mean|M·r̂|_transverse (perp: |sin tilt|→|cos tilt|; a flat
`bar` or surface `spm` rotated 90° → ~0 radial flux → B_gap floor). This makes the
FDM amplitude (and the analytical Kt/EMK that share `B_gap`) react to the toggle.
The **same factor is mirrored as `_magOrientFactor(GEOM)` in `ema.html`** and
multiplied into the live magnet amplitude `Jm_amp`, so the live preview scales in
the SAME direction as the FDM (verified equal py↔js for every topology).

### Echte 3D-Magnetfeldberechnung (Elmer FEM) — `ema_em3d.py` / `elmer_runner.py`

Eigenständiger On-Demand-Pfad **neben** dem 2D-FDM (der 2D-Löser bleibt unangetastet und
dient als Vergleichsanker). Liefert, was 2D nicht kann: **Endeffekte/finite Länge**,
**Schrägung (Skew)**, eine echte 3D-Feldlösung (VTU) und einen **2D-vs-3D-Vergleich**.

Ablauf (`ema_em3d.run_em3d`): `build_mesh` (Gmsh-OCC: konzentrische Zylinder je Radius +
Magnete als `addThruSections`-Loft aus `magnet_rects(geom)` — gespiegelt zur 2D-Rasterung
`ema_analysis._rasterise` — mit Skew = um `skew_deg` gedrehtem oberen Querschnitt; +
Luftspalt-Ring + axiale Luftkappen + Luftbox → `occ.fragment` → **Physical-Volumes per
Schwerpunkt/Radius/z getaggt**, Magnet-Match über exakten `getCenterOfMass` + Massengate
(`_assign_pieces`, Modul-Ebene/unit-testbar), weil konzentrische Ringe ihren Volumenschwerpunkt
AUF der Achse haben. **Magnete matchen mit `single=True`** — pro Magnet-Stück nur das EINE
massen-nächste Volumen: Magnet-Prisma und obround-Tasche teilen denselben COM, und bei KURZEN
Magneten (PMa-SynRM-Außenlage 5×3 mm) passierte die Taschen-Schale (~0,6·Magnetmasse) das lockere
Gate → die LUFT-Schale wurde mit-magnetisiert + die Tasche nie als Luft getaggt („Feldlinien gehen
nicht durch die Magnete", Joch zeigte Nut- statt Polmuster). Verifiziert: 16/16 Magnete cos(B,M)=+1,
sauberes 4-Pol-Schnittbild (Regressionstest `test_assign_pieces_single_keeps_magnet_not_pocket`);
Luftspalt per
MathEval-Hintergrundfeld verfeinert) → `ElmerGrid 14 2` (MSH→Elmer-Mesh, `elmer_runner`)
→ `write_sif` (Magnetostatik: `WhitneyAVSolver` + `MagnetoDynamicsCalcFields` + VTU +
SaveScalars; Eisen μr=500 linear, Magnet μr=1.05 + per-Magnet `Body Force Magnetization`
= Br/μ0·Richtung, BC außen A×n=0) → `ElmerSolver` → `parse_results` (VTU via **vtk**:
Luftspalt-Br(θ) bei mehreren z → Endeffekt-Kurve, |B|-Schnitt z=L/2, Arkkio-Moment; +
`run_em_analysis`-2D-Vergleich).

**2D↔3D-Vergleich — Betriebspunkt + Orientierung (2026-08-12).** Der Vergleich lief bis dahin
IMMER im Leerlauf (`run_em_analysis(geom, N, rotor_angle=0)` ohne `iq`/`id_`) und wurde gegen ein
3D-**Last**feld gestellt: `B_gap_2D=0,629 T` neben `B_gap_3D=2,401 T` im selben Diagramm, ohne dass
irgendwo stand, dass das zwei verschiedene Betriebspunkte sind. Jetzt übernimmt `parse_results` den
Punkt aus `tags["operating_point"]` (im Lastfall mit dem Leerlauf-`sf_ref`, sonst rechnet
`run_em_analysis` die Ankerrückwirkung durch Selbstkalibrierung wieder heraus) und beschriftet die
Kurve entsprechend; `compare_2d["excitation"]` hält fest, welcher Fall es war.
**`_orientation_check`** misst zusätzlich die Phase der p-ten Umfangsharmonischen von `B_r(θ)` in
beiden Lösungen und meldet die geometrische Verdrehung der Polfolge
(`phase_shift_mech_deg`, `orientation_ok`, Toleranz = Staffelungs-Spanne + 3°). Hintergrund: die
Magnetisierung kommt in BEIDEN Pfaden aus `ema_topology.magnet_legs` (2D `_rasterise:245-300`,
3D `magnet_rects:73-121`, Formel identisch `Hc·sign·mag_sign·(mdx,mdy)`), ABER die 2D-Rasterung dreht
die Pole mit `rotor_angle`, der 3D-Pfad kennt keinen Rotorwinkel — wer das 3D-Bild gegen einen
**Animationsframe** hält, sieht deshalb immer eine Verdrehung, die kein Fehler ist. Am Lauf
`20260812_073601` nachgemessen: Versatz **0,06° mechanisch** (Staffelung 3×3°) ⇒ die Orientierungen
stimmen überein, beide sind richtig. Ebenfalls nachgemessen und dokumentiert: die Delta-Topologie
(`_build_delta`, V-Paar + tangentiales Deck) ist **gleichsinnig** magnetisiert — Deck-Vorzeichen
umdrehen senkt die Luftspalt-Grundwelle von 1,216 auf 0,723 (0,59×), das Deck arbeitet also nicht
gegen die Arme. Test: `test_em3d.test_orientation_check_2d_vs_3d` (rein numerisch, ohne Netz/Elmer).

**Die Magnetfarbe im 3-D-Bild folgt der MAGNETISIERUNG, nicht `sign` (12.09.2026).**
Gemeldet als „die Magnete sind falsch orientiert" an einer U-Form: im
3-D-Modellbild trugen die drei Magnete EINES Pols verschiedene Farben.
Nachgerechnet war die Physik in Ordnung — die radiale Komponente der
Magnetisierung ist innerhalb jedes Pols gleichsinnig und wechselt von Pol zu
Pol, bei U genauso wie bei V, Delta und Doppel-V (`u` Pol 0: −0,664 −0,664
−1,000 · Pol 1: +0,664 +0,664 +1,000). Falsch war das **Bild**: eingefärbt wurde
nach `m["sign"]` allein, und das ist nur EIN Faktor der Magnetisierung
`Hc·sign·mag_sign·(mdx,mdy)`. Innerhalb eines Pols wechselt `sign` zwischen den
Schenkeln (U: +1/−1/+1), während `mag_sign` gegengleich mitläuft und das Produkt
gleich bleibt — die Farbe kippte also genau dort, wo die Physik nicht kippt.
**Das ist nicht kosmetisch:** dieses Bild ist die einzige Stelle, an der jemand
die Polfolge nachsieht; eine Farbe, die dort kippt, schickt die Fehlersuche ans
falsche Ende, und im umgekehrten Fall verdeckt sie eine echte Verdrehung.
`_magnet_klasse(m)` entscheidet jetzt an der radialen Komponente (nach außen =
N = rot) und fällt nur dort auf `sign` zurück, wo sie bedeutungslos ist — die
**Speiche** magnetisiert tangential (gemessen M·r̂ = 0,000), dort bildet erst
das Paar benachbarter Magnete den Pol. EINE Regel für beide Einfärbungsstellen
(`_classified_grid` und `_classify_grid_gids`). Test:
`test_em3d.test_magnetfarbe_folgt_der_magnetisierung` — acht Bauformen, je Pol
eine Farbe, Polfolge wechselt, Farbe gegen M·r̂ geprüft, samt Gegenprobe, dass
die ALTE Regel den Pol gemischt eingefärbt hätte.

**Plausibilitätswächter `_b_gap_plausibility` (2026-08-12).** `_gap_field_metrics` liefert jetzt
`b_gap_max_abs`; überschreitet es 3 T (Eisen sättigt bei ~2 T), warnen beide Auswertepfade. Anlass:
im Lastfall überstrahlen die vereinfachten **Stirnring-Leiter** (`COIL_J_SCALE`, an EINER Maschine
kalibriert) das Maschinenfeld nahe den Stirnseiten. Am Lauf `20260812_073601` gemessen: `b_gap_axial`
= 14,8 / 20,2 / … / **2,4** (Mitte) / … / 11,5 T, mit **180°-Phasensprung** zwischen den Hälften (die
beiden Ringe führen gegensinnigen Umfangsstrom). Die als „Endeffekt" beschriftete Kurve zeigt dort
also den Ringstrom, nicht den Endeffekt — belastbar ist nur die Mittelebene (oder der Leerlauf).

**Hexaeder-Netz (opt-in, `opts["hex_mesh"]` / UI `e3_hex_mesh`, `_build_hex_mesh_once`):**
strukturiertes **Hex-/Prismen**-Netz statt der Tetraeder — 2D-Querschnitt-OCC-Fragment
(konzentrische Scheiben + Magnete + Statornuten + Flussbarrieren), zu Vierecken
rekombiniert (`Mesh.RecombineAll`) + axial extrudiert (`occ.extrude(...,recombine=True)`).
**Gerade** = eine Extrusion 0..L; **Staffelung** (`skew_segments` K≥2, kontinuierlicher
`skew_deg` wird in eine feine Staffelung übersetzt) = ALLE K Rotationen der Magnete/
Barrieren in den GEMEINSAMEN 2D-Querschnitt geschnitten + in K konformen Slabs extrudiert
(jede Schicht teilt dasselbe Basis-Netz → voll konform), pro Slab wird das aktive Magnet-
Segment geometrisch klassifiziert (Schwerpunkt, um −φ_k rückgedreht) und mit der um φ_k
gedrehten Magnetisierung getaggt. Der Luftspalt wird über wenige radial ausgerichtete
Schichten mit einem Bruchteil der Tet-Freiheitsgrade aufgelöst (Speicher-/Genauigkeits-
gewinn). **Magnet-Luft-Taschen (Langloch):** wie im Tet-Pfad sitzt jeder vergrabene Magnet
in einer obround-Tasche mit echtem `magGapMm`-Klebespalt (0,1–0,3 mm) — Tasche (magnet+clr)
UND Magnet werden in den 2D-Querschnitt geschnitten, der Ring dazwischen als Luft
klassifiziert (`_in_obround`/`_use_pockets`, `MeshSizeMin≈0,8·clr` löst den Ring auf).
**Elmer braucht auf Hex/Prisma zwingend die Piola-Transformation** der Kantenbasis
(`write_sif` setzt `Use Piola Transform` NUR bei `tags["mesh_kind"]=="hex"`) — und dann
KEIN Tree-Gauge (unverträglich) und KEIN Direkt-/MUMPS-Löser (nur „lowest order edge basis"
auf Simplizes). Das ungeeichte curl-curl-System ist symmetrisch **positiv-semidefinit** mit
konsistenter RHS (Magnetquelle = curl von M) → **CG + ILU0** (BiCGStabL bricht mit NaN ab;
verifiziert: korrektes 4-Pol-IPM-Feld). **v1-Scope-Grenze:** KEIN eingeprägtes Lastfeld
(Stirnring-Leiter) — die Obround-Magnettaschen (Klebespalt) sind seit 2026-07-06b auch im
Hex-Netz drin. `build_mesh` fällt bei Lastfeld-Einprägung (`excitation=loaded`+`coil_currents`) automatisch
auf Tet zurück (`tags["hex_fallback"]`), ebenso bei Hex-Bau-Fehler. Der Selbstheil-/Knoten-
Cap-Monitor (`_build_mesh_capped`) greift auch im Hex-Modus (die Zellgrößen-Skalierung wirkt
gleich). Test: `test_em3d.py` `test_hex_mesh_and_piola_sif`/`test_hex_staffelung_segments`/
**Der Browser-Betrachter gilt auch fuer die ASYNCHRONMASCHINE** (20.09.2026).
Gemeldet als „die Ergebnisse sollen im Browser dargestellt werden, auch die 3D
Ergebnisse wie Feldlinien; orientiere dich an der Darstellung der PSM". Er war
nie an die PSM gebunden: er laedt eine schlanke `.vtp` der
Festkoerperoberflaeche (nach |B| eingefaerbt) und eine zweite mit Feldlinien.
Der ASM-Loeser (`ema_em3d_harm`) schrieb seine VTU laengst -- es fehlte der
Schritt dorthin. `ema_em3d_harm.browser_dateien` macht ihn und ueberbrueckt die
zwei **inhaltlichen** Unterschiede: das Feld ist **komplex** (die Oberflaeche
traegt die **Amplitude** `sqrt(Re²+Im²)` -- phasenunabhaengig und damit ueber
Betriebspunkte vergleichbar --, die Feldlinien den **Augenblick**
`Re·cos φ − Im·sin φ`; dass ein umlaufendes Feld kein einzelnes Linienbild hat,
steht im Ergebnis und im Reiter), und es sitzt auf **ZELLEN**
(`vtkCellDataToPointData` mit `PassCellData`, sonst ginge `GeometryIds`
verloren). Abgelegt wird unter denselben Schluesseln wie beim PSM-Lauf
(`vtp_path`/`lines_path`) -- `/em3d/vtp` und `/em3d/streamlines` bedienen den
ASM-Lauf damit **ohne eine einzige neue Route**.

**Und die Falle dabei ist die EINHEIT.** `ema_em3d` rechnet durchweg in
Millimetern, dieser Loeser in **Metern** (gemessen: seine VTU spannt
x = −0,140 … 0,140). Der erste Anlauf rechnete die Radien fuer `tags["dims"]`
nach mm um -- alle Startpunkte lagen damit um den Faktor 1000 ausserhalb des
Netzes, `vtkStreamTracer` schrieb eine gueltige **leere** Datei (0 Linien,
2209 Byte), und der Lauf meldete „Feldlinien geschrieben". Die eigentliche
Reparatur ist deshalb nicht die Umrechnung, sondern `_zaehle_linien`: es wird
zurueckgelesen, was drin steht, die leere Datei verworfen und der Grund
genannt. Nach der Berichtigung 5718 Linien aus derselben VTU.
`test_em3d.test_harmonische_browserdateien` prueft **beide** Richtungen an
einem synthetischen Gitter, ohne Elmer.

**Und der harmonische Lauf wird seit dem 20.09.2026 auch ABGELEGT.** Er schrieb
142 MB Elmer-Ergebnisse ins Projekt und liess `results["em3d"]` leer — nach dem
Schliessen des Reiters war davon nichts mehr da: kein Abschnitt im Bericht,
nichts im Steckbrief, beim naechsten Oeffnen nichts zu sehen; dieselbe Lage wie
bei den Agentenlaeufen vor `/agent/laeufe`. `_run_em3d_harmonisch` ruft jetzt
`_persist_em3d_summary` und legt ab, was DIESEN Lauf ausmacht: den Ringbefund im
Wortlaut und die Kennwerte, aus denen er entstand. Die Kennwerttabelle des
PSM-Wegs (Luftspaltprofil ueber z, Arkkio-Moment) bekommt er **nicht** — die
liefert er nicht, und sie zu erfinden waere schlimmer als sie wegzulassen;
`ema_report._ensure_em3d_section` hat dafuer einen eigenen Abschnitt
„3D-Magnetfeld, harmonisch" statt eines leeren Bilderblocks.

**Der 3-D-Pfad baut jetzt auch den Laeufer OHNE Magnete**
(`ema_em3d.laeufer_profile`, 20.09.2026). Er zeichnete ihn bis dahin aus
`magnet_legs` und sonst nichts; fuer Kaefig, Schenkelpol und Anker war das keine
Ungenauigkeit, sondern eine andere Maschine, und `_tor_layout` wies sie deshalb
zu Recht ab. Jetzt kommen Luft (Zwischenpolraum, Flussbarriere, Kaefignut) und
Leiter (Erregerspule, Ankerwicklung) als Polygon-Prismen aus
`ema_laeuferbild.teile()` — derselben Quelle wie Leinwand, FDM-Raster,
2-D-Elmer und CAD. Gemessen: ASM 46/46 Kaefigstaebe (47.526 Knoten), EESM 18/18
Teile samt **12 Erregerspulen mit ±459 A** (54.560 Knoten), GSM 54/54 Ankernuten
(48.634 Knoten). Fuer die PSM ist die Liste leer und alles darunter ein No-op.

**Drei Dinge, die der Stempler darf und OCC nicht** — jedes gemessen, und jedes
mit einer eigenen Antwort:

1. *Ueberlappen.* Die Zeichenteile folgen der Reihenfolge-Regel, und danach liegt
   die Erregerspule INNERHALB der Zwischenpolluft. Die Leiter werden aus der
   Luft geschnitten (`LAEUFER_LEITER_SCHNEIDEN`), die Luftstuecke danach
   verschmolzen (`LAEUFER_LUFT_VERSCHMELZEN`) — beides Konstanten, weil beides
   gemessen ist und nicht geraten.
2. *Eine Gerade an einen Kreis legen.* Das Schuhband endet auf dem Laeuferrand,
   sein Bogen ist ein Polygonzug (50 Stuetzpunkte ueber 19,2 Grad), der Laeufer
   ein echter OCC-Zylinder — dazwischen bleibt ein Eisensplitter von **0,0006
   mm**. Die Randpunkte werden deshalb um `RAND_UEBERSTAND_MM` nach aussen
   geschoben und das Prisma danach mit dem Laeuferzylinder GESCHNITTEN; dasselbe
   Verfahren wie beim Sektornetz.
3. *Sich fast genau beruehren.* Die Erregerspule liegt mit drei von vier Ecken
   im Zwischenpol-Polygon, die vierte **8,2 Nanometer** von dessen Rand. Kein
   Zeichenfehler — beide Teile kommen aus derselben `teile()`-Quelle und sollen
   dort aneinandergrenzen; es ist der Rest zweier um 30 Grad gegeneinander
   gedrehter Rechnungen desselben Punktes. Dagegen hilft weder Schneiden noch
   Verschmelzen (alle vier Kombinationen gemessen, alle vier scheitern), sondern
   nur `Geometry.ToleranceBoolean = TOLERANZ_BOOLEAN_MM` (1e-4 mm): drei
   Groessenordnungen unter dem kleinsten ECHTEN Merkmal dieser Kette (dem
   0,1-mm-Klebespalt) und tausend ueber dem Splitter. Gesetzt **nur, wenn es
   Laeuferprofile gibt** — der PSM-Weg bleibt damit Ziffer fuer Ziffer derselbe,
   auch in den Booleschen Operationen.

**Die Erregerwicklung wird eingepraegt, und was daran naeherungsweise ist, steht
im Lauf.** `write_sif` gibt jedem Rotorleiter seine Gleichstromdichte
(`COIL_J_SCALE * A / Querschnitt` — derselbe mm-gegen-m-Faktor wie bei der
Statornut, zwei Faktoren waeren zwei verschieden grosse Ampere in derselben
Datei) und schaltet `Fix Input Current Density` auch ohne Lastfall ein: eine
fremderregte Maschine hat auch im Leerlauf ein Feld, das ist ihre Bauart. Die
Wickelkoepfe sind **nicht** gebaut — der Strom laeuft als axiale Dichte durch
ein Prisma, das bei z=0 und z=L aufhoert. Ueber den Querschnitt hebt er sich auf
(+A und -A je Pol), die Summe ist null und das Neumann-System bleibt konsistent;
die Restdivergenz raeumt der Jfix-Hilfsloeser. Dieselbe Naeherung und dieselbe
Grenze wie bei der Ankerrueckwirkung: in der MITTELEBENE belastbar, an den
Stirnseiten nicht. `_tor_layout` haengt genau diesen Satz als Warnung an den
Lauf, statt ihn nur im Quelltext stehen zu lassen.

`test_hex_loaded_falls_back_to_tet` (ohne Elmer). Server: `/em3d` (503 wenn `elmer_runner.ELMER_OK` falsch),
`/em3d/status`, `/em3d/vtu`, `/em3d/preview` (3D-Modell-Render OHNE Elmer, nur Gmsh+vtk),
`/em3d/paraview` (startet die ParaView-GUI auf der VTU via `paraview --data=`, wie
`/open_freecad`), `/em3d/vtp` (schlanke .vtp = Festkörper-Oberfläche + |B| via
`export_browser_vtp`) + `/vendor/<name>` (lokal eingebettete Libs). UI: Tab **🧲 3D-Feld**
mit **eingebettetem vtk.js-Browser-Viewer** (`openBrowser3d`, lädt `/vendor/vtk.js` lazy,
rendert die .vtp nach |B| eingefärbt — offline, kein ParaView nötig) + ParaView-Knopf.
**Geometriequelle wählbar** (`#e3_geomsrc` + `adoptEm3dGeom`/`_em3dGeom`): Geometrie-Tab
(`buildPayload`, parametrisch) ODER Designer/importierte STEP (`_dsnBuildPayload`,
`magShape:"custom"`+`customLegs` — `build_mesh`/`magnet_rects` über `magnet_legs` honoriert
custom). „📥 Geometrie übernehmen" snapshottet + zeigt eine Zusammenfassung; beim Tab-Öffnen
auto-übernommen. **Parametrische Reinheit (Bugfix):** `buildPayload` erzwingt `magShape`
aus dem Dropdown und **löscht `customLegs`/`customBarriers`** — sonst sickern aus einer
früheren Designer-Sitzung via localStorage in `GEOM` zurückgebliebene custom-Magnete in
die parametrische 3D-Übernahme („nur Durchmesser übernommen, Magnete ignoriert"). **Gestaffelte
Schrägung / Step-Skew** (`skew_segments` K + `skew_step_deg`, opts → `_magnet_pieces`): jeder
Magnet wird in K axiale Prismen geschnitten, Segment k um `k·step` um die Wellenachse gedreht
(Position, Achse UND Magnetisierung); das Rotoreisen bleibt rotationssymmetrischer Vollzylinder.
Kontinuierlicher `skew_deg`-Twist bleibt der Fall K<2. Das Magnet-Tagging matcht jetzt über
(gx,gy,**gz**) + Segmenthöhen-Massengate. **Magnet-Luft-Tasche (Langloch/obround, `mag_pockets`,
Standard an):** jeder vergrabene Magnet sitzt in einem **obround-Luft-Langloch** (Rechteck + zwei
Halbkreis-Enden, `_obround_loop`+`_obround_pocket`), das den Magnet mit `clr` Spalt rundum umschließt
(Querschnitt folgt exakt der Magnet-Geometrie, nur um `clr` größer). Zwei Baufälle: ① **GERADE**
→ EIN obround-Prisma über 0..L, Spalt = echter Geometrie-Tab-Klebespalt `magGapMm` (0,1–0,3 mm); die
Schale ist ein sauberes Prisma und selbst bei 0,1 mm netzbar (verifiziert). ② **STAFFELUNG** (`n_seg≥2`)
→ **K gestufte** obround-Prismen, eins je Segment, über die Länge versetzt (Winkel `ang+k·step`, Zentrum
um die Wellenachse gedreht) — und dann **PER MAGNET zu EINEM zusammenhängenden Luftkanal `occ.fuse`t**
(winzige z-Überlappung der Segmente). Magnetsegment + Tasche teilen exakt den Stufenwinkel → perfekter Sitz.
**Der kontinuierliche Skew (`skew_deg`) wird bei aktiven Taschen in eine feine Staffelung um die Wellenachse
ÜBERSETZT** (`_opts_eff`, K=⌈skew°/3⌉ Segmente) — ein um den EIGENEN Schwerpunkt tordiertes Magnet+Tasche-
Paar ist NICHT robust netzbar (die tordierte dünne Schale bringt `mesh.generate` zum Scheitern/Hänger;
ausgiebig getestet), gerade Segmente um die Wellenachse dagegen schon UND das ist physikalisch korrekter.
Damit ① **echter, sichtbarer Klebespalt `magGapMm` (0,1–0,3 mm) in ALLEN Fällen** (Flanke berührt nie
Eisen — der Magnet ist ein Rechteck, das satt im Langloch sitzt), ② Tasche schrägt/staffelt mit, ③ die
Eisen-Slivers zwischen den Segmenten liegen in Luft → löserstabil. **Warum der Fuse (wichtig — nicht rück-
gängig machen):** K SEPARATE gestufte Taschen lassen zwischen den verdreht gestapelten Prismen dünne
EISEN-Slivers stehen → entartete Tets → `mesh.generate` scheitert/explodiert (>400 k Knoten). Früher wurde
der Spalt deshalb netzbarkeitshalber auf ~0,55·Twist-Versatz ANGEHOBEN (der Magnet füllte dann optisch das
Langloch, **kein sichtbarer Luftspalt** — genau die Nutzer-Beanstandung). Der Fuse zu EINEM Kanal je Magnet
beseitigt die Eisen-Slivers → der ECHTE Spalt ist netzbar (verifiziert: 16 Kanäle, 5 Segmente, minSICN ~7e-3,
~60 k Knoten, kein Anheben). **Netzauflösung des dünnen Spalts (kritisch):** (a) die Magnet-/Taschen-
Oberflächen gehören bei aktiven Taschen NICHT ins grobe `mag_cl`-Feld (ein mm-Ziel im 0,2-mm-Spalt ist
geometriewidersprüchlich → „Could not recover boundary mesh"); (b) ein FESTES feines Saumband auf ALLEN
Magnetflächen sprengt die Knotenzahl/hängt. Stattdessen löst **`Mesh.MeshSizeMin ≈ 0,8·clr`** (Boden) plus
der natürliche Größengradient den Spalt auf — der Knoten-Cap vergröbert nur das Fernfeld, der Boden hält
den Spalt bei ≥1 Zelle. `tags["pocket_clear_mm"]` = `["pocket_clear_geom_mm"]` (immer der Geometrie-Tab-
Spalt), `["pocket_clear_raised"]` jetzt **immer False**. Die dünne Luftschale passiert das Massengate über
eine **explizite Schalenmasse** (`cap_pieces["vol_pred"]` ≈ Tasche−Magnet). **Netz-
Entartungs-Wächter (`_DegenerateMeshError`):** nach `mesh.generate(3)` prüft `_build_mesh_once` die
Tet-Qualität (`getElementQualities` minSICN) und wirft bei entarteten Slivers (minSICN≤`degenerate_sicn`
= 2e-4 über Toleranz, oder invertiert) — der Elmer-Löser scheitert daran sonst STILL. `build_mesh`
reicht diesen Typ direkt an den Selbstheil-Monitor weiter (Taschen NICHT abschalten, die helfen ja),
der Netzqualität/-dichte hochzieht (…→ Skew aus als letztes). `allow_degenerate`/`degenerate_sicn`
justierbar. **Flussbarrieren im 3D-Mesh** (`barrier_rects` —
parametrisch `genFluxBarrierQ/D` radiale Schlitze + Designer `customBarriers` Polylinien,
gespiegelt zur 2D-`_rasterise`-Logik): als **Luft-Prismen** (μr=1) mit derselben Staffelung
gebaut, in den Rotor gefragmentet und als `air` getaggt (COM+Massengate, 2-Pass: Magnete zuerst,
Barrieren aus dem Rest). **Statornuten im 3D-Mesh** (`slot_rects`, default an via
`opts.stator_slots`): `slots` **gerade** (nicht mit-rotierende) Luft-Prismen über die volle
Länge (`_extrude_straight`), zentriert auf `s·2π/slots`, halbe Winkelbreite `(2π/slots)/4`, Band
`[r_si, r_si+slotDepth]` — gespiegelt zur 2D-`_rasterise`-Nutung; in den Statorring gefragmentet →
echte Zähne, als `air` getaggt (3-Pass: Magnete→Barrieren→Nuten). Der Fluss bündelt sich dadurch in
den Zähnen (im 3D-Feld/Schnittbild sichtbar). **Zonale Netz-Verfeinerung (einstellbar):** ① Luftspalt+Umgebung *sehr
fein* (`gap_cl`, MathEval-Gauß-Band), ② Magnete+Barrieren+Umgebung *fein* (`mag_cl`, Distance→
Threshold auf ihren Oberflächen, Saumbreite `mag_grow`), ③ Rest *grob* (`mesh_cl`) — per gmsh
`Min`-Feld kombiniert; `_magnet_pieces` wird für Barrieren wiederverwendet (mdx/mdy/sign via
`.get`). UI: Felder „Magnet-/Barrieren-Mesh", „Übergangszone" + Zonen-Übersicht-Karte. **Ziel-Knoten-Regler
(`target_nodes`, UI `e3_target_on`/`e3_target_nodes` 10k–300k):** **Seit dem 20.09.2026 ist er an der GEOMETRIE gedeckelt** (`_cl_decke`): er multipliziert alle Zellgroessen mit `(n/ziel)**(1/1.85)` und kannte dabei kein Merkmal. Gemessen an einem SynRM-Laeufer (672 Flussbarrieren, duennste 5,15 mm) baute Versuch 1 mit `mag_cl=3,89` sauber durch (312.402 Knoten), der Regler vergroeberte auf Ziel 60.000 (x2,440 → `mag_cl=9,49`, fast doppelt so breit wie die Barriere), und die Versuche 2–4 scheiterten an 302…308 entarteten Tetraedern — **und die Selbstheil-Leiter antwortete mit „Magnet-Mesh x1,5 vergroebern", vergroeberte also ein Netz, das gerade daran gescheitert war, zu grob zu sein**. `mag_cl` ist jetzt auf `0,8 x duennstes Laeufermerkmal` gedeckelt (Barrierendicke bzw. `magThick` — dieselbe 0,8, mit der `_build_mesh_once` den Klebespalt aufloest), angewandt **vor jedem** Netzbau und damit gegen Zielregler UND Leiter. Der **Luftspalt bekommt ausdruecklich KEINE Decke** — dagegen steht die Hausmessung unter „Praxis" (dieselbe Delta-Geometrie baute bei `gap_cl` 0,42 wie bei 1,75). Bindet die Decke, ist das Knotenziel an dieser Geometrie unerreichbar, und **das steht als Warnung da** statt als stilles Ueberschiessen. überschreibt den konservativen Auto-Cap;
`_build_mesh_capped` steuert die Knotenzahl BEIDSEITIG an (zu grob ⇒ Zellgrößen ×f<1 verfeinern, zu fein ⇒
×f>1 vergröbern, f=(n/ziel)^(1/1.85), Toleranzband ±18 %, ≤4 Skalier-Pässe), Zonen-Verhältnisse bleiben.
Geklemmt 10000…`EM3D_NODE_CEILING`=300000 (= gemessener RAM-Deckel dieser 31-GiB-Maschine, `em3d_perf_check.py`:
Peak-RAM ~linear+Fill-in, 55k≈3,5 GiB, 277k≈25 GiB → OOM ~345k; der 55k-Auto-Cap ist bewusst konservativ, NIE
RAM-limitiert). **Selbstheilender Netzbau-Monitor (`_build_mesh_capped` + `_mesh_mitigations`):** schlägt
`build_mesh` fehl (überlappende Facetten / ungültige Tets), spielt der Monitor selbständig eine Mitigationsleiter
durch. **Reihenfolge: ZUERST Netzqualität/-dichte/-verhältnisse (ändert das Modell NICHT), erst als LETZTES
Modell-Features entfernen** — Netzqualität erhöhen (`mesh_robust`: gmsh Frontal-Delaunay + Tetraeder-Optimierung
`Mesh.Optimize`/`OptimizeThreshold`) → Luftspalt-/Magnet-Mesh ×1,5 vergröbern → Zonen-Verhältnisse angleichen
(`mag_cl`→`gap_cl`-nah, Saumzone `mag_grow` ×1,6, sanfterer Größengradient) → Gesamtnetz ×1,8 → Magnettaschen-Kappen
aus → Skew/Staffelung aus → Statornuten aus — und baut mit neuen Parametern neu, bis es klappt oder die Leiter
erschöpft ist (13 Versuche = 7 Stufen + bis zu 4 Skalier-Pässe).
**Gotcha (2026-08-12 gefixt, „waren die Magnettaschen überhaupt da?"):** `build_mesh` fing JEDEN Fehler ab und baute
sofort ohne Taschen neu (`caps_dropped`) — damit war die ganze Reihenfolge oben wirkungslos: das Modellfeature fiel
schon beim ERSTEN Fehlversuch weg, bevor die Leiter an der Netzqualität drehen konnte, und `mesh_build.log` meldete
weiter `pockets=True` (es druckte den SOLL-Stand). Belegt am Projekt `20260812_073601`: 5 Logzeilen `pockets=True`,
behaltenes Netz mit `pocket_clear=0.0`, nur 8 Luftkörpern und KEINER Luft im Rotor zwischen r=48 mm und r=94 mm.
Jetzt: `build_mesh(..., opts["pocket_fallback"])` (Default True für Direktaufrufer/Tests), `_build_mesh_capped`
setzt `pocket_fallback=False` ⇒ die Leiter entscheidet. `_build_mesh_once` zählt die Taschen als IST-Stand
(`tags["n_pockets"]` = zugeordnete Luftvolumen, `n_pockets_want`, `mag_pockets_effective`), die ✓-Logzeile und
`res["mesh"]["n_pockets"]` melden ihn, und „gebaut, aber 0 zugeordnet" gibt eine eigene Warnung. **Praxis:** die
Taschen sind kein Feinheits-, sondern ein GRADIENTEN-Problem — dieselbe Delta-Geometrie baute sie sowohl bei
`gap_cl=0.42` (245 k Knoten) als auch bei `gap_cl=1.75` (30 k Knoten) und scheiterte nur im mittleren Band
(0,65…0,97). Der Monitor merkt sich deshalb die Knotenzahlen der Versuche, die die Taschen getragen haben, und
nennt sie in der Warnung. **Und es ist nicht kosmetisch:** die Kappen sind der Streupfad an den Magnetenden —
im 2D-FDM derselben Maschine steigt die Luftspalt-Grundwelle ohne sie von 1,216 auf 2,130 (**+75 %**), ein 3D-Lauf
ohne Taschen ist also nicht mit der 2D-Lösung vergleichbar. **Logfile `mesh_build.log`** (`_mesh_logger`,
im `em3d/`-Ordner des Projekts) protokolliert JEDEN Versuch (Parameter + Knoten/Fehler + Monitor-Entscheidung) mit
Zeitstempel; Pfad in `res["mesh"]["log"]`. `_seed_cl` macht die cl-Werte vor dem ersten Bau explizit (nie 0/auto)
→ Skalierung immer definiert. Test: schneller Unit-Test via gefälschtem `build_mesh` (Targeting/Heilung/Logfile
in ms). **3D-Feld-Tab UI**: breiteneinheitliche `.e3-card`-
Stapelung (wie FEM-Ergebnisse), **FEM-Einstellungen mit `<details>`-Erklärungen** (fachlich +
laienverständlich + Wirkung auf Genauigkeit/Rechenzeit), Staffelungs-Felder. **Browser-Viewer
Schnittebene** (`_e3SetClip`/`_e3FlipClip`, vtk.js `vtkPlane` + `mapper.addClippingPlane` +
**`mapper.modified()`** — ohne das rendert vtk.js die Clip-Änderung NICHT neu, der Schnitt schien
„kaputt") — Achse X/Y/Z + Positions-Slider + Seitenwechsel, „in den Motor schauen". **Standard-Ansichten
im Browser-Viewer** (`_e3SetView('xy'|'xz'|'yz'|'iso')`, Knopfgruppe „Ansicht" in der Viewer-Bedienleiste):
setzt Blickrichtung + View-Up der Kamera (Z = Motorachse; XY = Stirnseite/Querschnitt, XZ/YZ = Längsschnitt,
Iso = Standardperspektive) und ruft `resetCamera()` für die Abstands-/Zoom-Anpassung — gilt für Feld UND
Flusslinien. **Feldfarbe
im Browser-Viewer** (`_e3ApplyColor`): robuster Bereich übers 2./98.-Perzentil (`_e3Percentiles`)
statt min/max + **log-Toggle** + **|B|max-Slider** — sonst klebt das moderate Statorfeld (~0,3–0,8 T
Leerlauf) ganz unten in der Skala; das matplotlib-Schnittbild `_slice_image`
(Ergebnisbild `em3d_slice_mid`) zeigt den z=L/2-Schnitt jetzt in **Sättigungsfarben**:
Skala ans Sättigungsknie `B_SAT_DISPLAY_3D`≈2 T gekoppelt (`vmax=1,25·b_sat`, turbo-
Colormap blau→grün≈Knie→rot=gesättigt) + **grüne Sättigungskontur** bei `b_sat` +
Knie-Marke in der Farbleiste — identisch zur Logik des Lastprofil-Videos, so zeigt der
statische Schnitt direkt, WO das (linear gerechnete) Eisen sättigen würde (qualitativ).
**Netz sichtbar machen:** statisches **Netz-Querschnittsbild**
(`_mesh_slice_image` — schneidet die gmsh-.vtk MIT Luft bei z=L/2, `tripcolor` nach √Fläche
hell=fein → zonale Auflösung sichtbar, Bildschlüssel `em3d_mesh_slice`) + interaktiver **🕸 Netz**-
Toggle im Browser-Viewer (`_e3ToggleMesh`, `actor.setEdgeVisibility` — Oberflächen-Netz der
Festkörper; das Luftspalt-Volumennetz nur im Querschnittsbild, da die .vtp keine Luft enthält).
**Magnetfeldlinien im Browser-Viewer** (`🧵 Feldlinien`-Toggle, `_e3ToggleLines`): serverseitig
aus dem vollen Volumennetz (B-Vektor) getracet (`export_browser_streamlines` — `vtkStreamTracer`
RK4 + `LENGTH_UNIT`-Schritt skaliert an `dims["r_so"]`, Seed-Raster Welle→Stator-OD verteilt über
**viele axiale Ebenen über die volle Länge** (`n_z=12`, z∈[0,03·L … 0,97·L] im Eisenstapel, NICHT nur
z=L/2 bzw. 3 Ebenen → die Linien füllen den ganzen 3D-Körper über die Bauteillänge statt in wenigen
Ebenen zu kleben, Endeffekt/Skew sichtbar); der adaptive RK45 in
CELL_LENGTH-Einheiten lieferte 0 Linien. **Zahmheit gegen „wilde" Linien (v. a. beim Hex-Netz, dessen
B-Feld im schwachen Luftraum blockiger ist):** `TerminalSpeed` **adaptiv** = 4 % des 80.-|B|-Perzentils
→ Linien ENDEN im schwachen Feld statt Rausch-Komponenten hunderte mm weit zu folgen; `MaximumPropagation`
2,2·r_so (statt 6·); und `_clip_streamlines` schneidet Linien am Verlassen des Motorbereichs ab
(r>1,25·r_so oder z∉[−0,25·L…1,25·L], je Polylinie in In-Bereichs-Abschnitte zerlegt, Punktdaten erhalten)
— ohne das schossen einzelne Linien bis z≈±450 mm in die Luftbox. Ergebnis als schlanke
Polylinien-.vtp (nur `Bmag`, float32/UInt32 wie `export_browser_vtp` — beide nutzen `_write_vtp`)
über `/em3d/streamlines` geladen; im Viewer mit DERSELBEN `ctf`/`scalarRange` wie die Oberfläche
eingefärbt (folgt log/|B|max). **Liniendichte einstellbar** (`Dichte`-Slider `e3_line_density` /
`_e3ApplyLineDensity`): serverseitig wird bewusst DICHT exportiert (`n_rings,n_ang=9,48`, die
Obergrenze „viele"), der Slider dünnt clientseitig jede k-te Polylinie aus (`getLines().getData()`
→ Teilmenge, Punkte+Bmag unverändert) — sofort, ohne Server-Round-Trip, für Einzellauf UND jeden
Sweep-Punkt. Sind die Feldlinien an, wird die |B|-Oberfläche **transparent**
(`_e3SurfaceOpacity` → `setOpacity(0.18)`, Renderer mit Depth-Peeling), damit die Linien im Inneren
sichtbar sind. **Einzelne Lastfälle/Drehzahlen im Browser-Viewer (Sweep):** `run_em3d_sweep`
exportiert pro Betriebspunkt eine eigene schlanke .vtp + Feldlinien (`_solve_point(browser_stub=…)`
→ `_export_browser_point`, eindeutige `browser_<i>.vtp`, da alle Punkte dieselbe `case.vtu`
überschreiben); `out["sweep_vtp"]`/`sweep_lines` (Index→Pfad). `/em3d/vtp` + `/em3d/streamlines`
nehmen `?i=<index>` (`_em3d_point_path`, sonst Detail-/Einzelpfad); ein **Lastfall-`<select>` direkt
in der Viewer-Bedienleiste** (`e3_speed_wrap`/`_e3PopulateSpeedSelect`, gespeist aus `_e3SweepPoints`)
schaltet zwischen allen Betriebspunkten um (`openBrowser3d(idx)` setzt `_e3ViewIdx`, lädt Oberfläche
+ Feldlinien des Punkts neu). **Dynamische Darstellung über Drehzahl/Last (Player im Browser-Viewer):**
die Sweep-Punkte lassen sich flüssig **abspielen** statt nur per Dropdown durchzuklicken —
`_e3PopulateSpeedSelect` baut in `e3_speed_wrap` neben dem Dropdown eine **Player-Leiste** (▶/⏸
`_e3PlayToggle`, Scrub-Slider `_e3Scrub`, Tempo 0.5/1/2× `_e3PlaySetTempo`, Loop, „Skala fixieren",
Live-Readout `#e3_play_lbl`). Der Timer (`_e3PlayTick`) tauscht pro Frame nur die Punkt-Daten
(`_e3ShowPointData` → `mapper.setInputData` **ohne** Kamera-Reset), gespeist aus dem **VTP-Cache**
`_e3PdCache`/`_e3LinesCache` (`_e3GetPointPd`/`_e3GetLinesPd`, beim ersten Viewer-Öffnen per
`_e3PreloadSweep` vorgeladen) — daher ist der Punktwechsel sofort/ruckelfrei statt Render-Fenster-
Neuaufbau. Feldlinien animieren mit (`_e3SetLinesForIdx`), „Skala fixieren" (default an) hält die
Farbskala fest, damit das Feldwachstum über Last/Drehzahl vergleichbar bleibt. `openBrowser3d(idx,
swap=true)` ist der Schnellpfad (`_e3ViewerLive`), ohne `swap` der volle Erstaufbau. Die Punktliste
befüllt man gezielt als **Drehzahl-Rampe** (`_e3RampSpeed`, feste Last) oder **Last-Rampe**
(`_e3RampLoad`, feste Drehzahl, 0→Last-bis) in der Sweep-Karte → getrennt „über Drehzahl" bzw.
„über Last" abspielbar. `_e3PlayStop` (bei neuem Lauf / neuem Render / Tab-Wechsel) stoppt den Timer
+ leert die Caches; Einzelläufe (`_e3SweepPoints=null`) zeigen keinen Player. **Reines Frontend**
(alle Punkt-VTPs + `/em3d/vtp?i=`/`/em3d/streamlines?i=` existieren schon).
Transiente `work/`-Pfade werden NICHT in `results.json` geschrieben. **Geometriequelle NICHT klebrig:** beim Öffnen des 3D-Tabs wird
NICHT automatisch auf „Designer" umgeschaltet (das blendete den Geometrie-Tab dauerhaft aus →
„Geometrie ändert sich nicht"); Standard ist der Geometrie-Tab, `_e3SrcUserSet` merkt die bewusste
Dropdown-Wahl. `/em3d/vtp`-Fetch ist cache-gebustet. **Bericht-Integration:**
`run_em3d` mergt eine schlanke 3D-Zusammenfassung (`_persist_em3d_summary`) in `results.json`
(`results["em3d"]`, Bilder liegen in `charts/em3d_*.png`); `ema_report.build_context` zieht
`em3d`+Bilder, `_single_md_tables` baut die 2D-vs-3D-Tabelle (B_gap, Endeffekt Rand/Mitte,
Staffelung), `_prompt_for` ergänzt §8 (qualitativ) und `_ensure_em3d_section` garantiert den
bebilderten 3D-Abschnitt auch ohne LLM-Mithilfe — Standard- + agentischer Einzelbericht. **Betriebspunkt (Drehzahl + Last):** UI-Karte „⚡ Betriebspunkt" (rpm + Last + Anregung +
Lastprofile Leerlauf/Teillast/Nennlast/Volllast/Feldschwächung). `write_sif` berechnet bei
`excitation=loaded` IMMER den Betriebspunkt (dq-Ströme via `estimate_dq_currents`,
`tags["operating_point"]`) und zeigt i_q/i_d an. **3D-Lastfeld (Ankerrückwirkung)** ist umgesetzt
(`coil_currents`, Standard AN): je Nut eine axiale Stromdichte (CD3) + zwei **Stirnring-Leiter**
(`tags["coil_rings"]`, Luft-Annuli am Nut-Radiusband an z∈[−t,0]/[L,L+t]) mit azimutalem
Rückführstrom (CD1/CD2 via Elmer-MATC), Nut+Ring aus DEMSELBEN `C0` → ∇·J≈0 → der Strom schließt
sich in der endlichen Länge (sonst explodiert das Feld auf B~10⁴ T). `Fix Input Current Density=
True` reinigt die Restdivergenz über den **iterativen Jfix-Hilfslöser** (BiCGStabL+ILU1, kein
Direkt-Löser, KEIN `Jfix=0`-Pin — beides scheitert am singulären Neumann-System bzw. ist ein
unlistetes Keyword). Das konsistente ΣJ=0-System konvergiert iterativ, SOLANGE das Netz gesund ist.
Die vom Nutzer beobachtete **Jfix-Divergenz** („System diverged") kam vom kaputten **Staffel-Netz**
(Eisen-Slivers → ∇·J diskret inkonsistent), NICHT vom Löser — das fängt jetzt der Netz-Entartungs-
Wächter (s. o.) + die Luft-Tasche ab, bevor gelöst wird. **`COIL_J_SCALE≈199`** kalibriert die Höhe aufs
analytische `_analytical_Barm` (mm↔m-Einheitenfaktor, ~geometrieunabhängig). Verifiziert: B_gap
skaliert mit Last (0.18 T Leerlauf → 1.9 T@50 Nm → 3.5 T@150 Nm). Abschaltbar (dann Leerlauffeld +
Betriebspunkt). **v1-Scope:** lineare Materialien, Lastfeld vereinfacht (Grundwelle, lin. Eisen);
BH-Kurve + verteilte echte Wicklung sind Folgeschritte. **Drehzahlband / Betriebspunkt-Sweep
(`run_em3d_sweep`, Stufe 1 — KEINE echte Transiente):** mehrere Betriebspunkte
(`payload["sweep"]` = Liste `{rpm, load_nm, excitation}`) als je eigene statische 3D-Magnetostatik.
Schlüssel-Hebel: `build_mesh`/`_build_mesh_capped` lesen NIE rpm/load → das Mesh wird **einmal**
gebaut (`_prep_mesh`: Gmsh + ElmerGrid), pro Punkt läuft nur `write_sif` (neue dq-Ströme) +
`ElmerSolver` (`_solve_point`). **Mesh-Cache für Einzelläufe (`_MESH_CACHE`/`_mesh_key`):** dasselbe
Prinzip greift auch requestübergreifend — `_prep_mesh` merkt sich je em3d-Arbeitsverzeichnis das
gebaute Netz unter einem Hash aus **Geometrie + Baulänge + netzrelevanten Optionen** (`_mesh_key`,
**ohne** rpm/load_nm, ABER **mit** excitation/coil_currents, weil die die Stirnring-Luftannuli im
Netz schalten). Ändert der Nutzer beim nächsten Einzellauf nur Drehzahl/Last, wird das Netz
**wiederverwendet** (nur der Löser läuft neu, Log „♻ Mesh wiederverwendet"); Geometrieänderung oder
fehlende Mesh-Dateien ⇒ Neubau. Prozess-lokal (Neustart ⇒ erster Lauf baut neu). Gilt für
`run_em3d`/`run_em3d_sweep`/`run_em3d_refine` (die ROI-`Box` ist Teil des Keys → korrekt Neubau);
der Sektor-Pfad baut über `_build_sector_mesh` und ist nicht betroffen. `run_em3d` ist dafür in `_prep_mesh`/`_solve_point`/`_decorate_res`
zerlegt (Einzellauf unverändert); die Luftspalt-Metriken stecken im geteilten `_gap_field_metrics`
(volle Auswertung `parse_results` ↔ schlank `_gap_metrics_only`). Pro Punkt nur schlanke Kennwerte
(B_gap, Moment, i_q/i_d) + Verlaufskurven über die Drehzahl (`_sweep_charts` → `charts/em3d_sweep_*`);
das **volle 3D-Feld** (VTU/VTP/Viewer/Bilder) nur für den **Detailpunkt** (`detail_index`, default
letzter Punkt — wird ZULETZT gelöst, damit die im `work/` verbleibenden Dateien zu ihm gehören).
Persistenz `results["em3d_sweep"]` (`_persist_em3d_sweep`) + der Detailpunkt zusätzlich über
`_persist_em3d_summary` nach `results["em3d"]`. Server: **`POST /em3d_sweep`** (Klon von `/em3d`,
teilt `_em3d_state` + `/em3d/status|vtu|vtp|paraview`; VTU/VTP zeigen auf den Detailpunkt). UI:
Karte **„🌡 Drehzahlband / Lastsweep"** im 3D-Feld-Tab (editierbare Punkt-Tabelle `_e3Sweep` +
Detail-Radio, „aus Profilen füllen" via `_e3ApplyPreset`/`_e3RatedTorque`, „rpm-Band anhängen";
`startEm3dSweep` → `_pollEm3d` verzweigt bei `result.sweep` auf `_renderEm3dSweep`, das die
Sweep-Tabelle+Kurven in `#e3_sweep_results` rendert und den Detailpunkt über das vorhandene
`_renderEm3d` zeigt). Test: `test_sweep_per_point_sif` (Mesh einmal, zwei `write_sif` → verschiedene
dq-Ströme, ohne Elmer). **Dynamisches Lastprofil-Video (`payload["make_video"]`):** eine synthetische
Fahrzyklus-Punktliste (JS `_e3LoadProfile`, 20–50 Punkte: Anfahren→Beschleunigung→Nennbetrieb→
Feldschwächung→Boost→Auslauf; erzwingt Anregung „loaded"+Spulenströme, damit das Netz die
Stirnringe hat) wird als Sweep gerechnet und pro Betriebspunkt zu EINEM Querschnitts-Frame gerendert:
`_video_frame` (|B|-Sättigungs-Schnitt z=L/2 via `vtkCutter`+`tricontourf` PowerNorm, **grüne
Sättigungskontur** bei `B_SAT_DISPLAY_3D`=2 T — lineares Eisen ⇒ qualitativ, „wo es sättigen würde",
Zone wächst mit Last, + **Feldlinien in der Ebene** via `LinearTriInterpolator`→`streamplot` +
Kennwert-Panel rpm/Last/i_q/i_d/|I|/B_gap/Moment/Phase + **normierte Zeitleiste** mit Marker am
aktuellen Punkt). Frame JETZT (vor dem nächsten Solve, der `case.vtu` überschreibt) über den
`_emit_frame`-Helfer aus der aktuellen VTU; Frames heißen `frame_{i:04d}.png` in PROFIL-Reihenfolge
(fehlgeschlagene Punkte → `_video_frame_fail`-Platzhalter, damit ffmpeg lückenlos bleibt) →
`_encode_video` (ffmpeg, `frames_em3d/anim.mp4`). Zeitleiste nutzt die GEPLANTEN Verläufe (rpm/Last
aus den Punkten, i_q/i_d analytisch vorab via `estimate_dq_currents` — deterministisch wie der Löser).
`out["video"]` (bool) → `_renderEm3dSweep` zeigt einen `<video>`-Player + Download; Server serviert die
MP4 über `GET /project/<id>/video/em3d` (Modus `em3d`→`frames_em3d` in `video_subdirs`, neben
`struct`/den Feld-Modi). UI: Karte-Zeile **„🎬 Lastprofil-Video erzeugen"** (+ Punkte-Feld 20–50) in
der Drehzahlband-Karte; `_e3MakeVideo` schaltet nur der Profil-Knopf ein (alle anderen Bauer setzen
ihn zurück). Test: Frame-Renderer + `_encode_video` laufen ohne Elmer auf einem synthetischen Gitter. **3D-Lauf speichern/laden (PROJEKT-gebundener Store):** ein fertiger 3D-Lauf
(Config + Kennwerte + VTU/VTP-Feld) wird unter `<aktives Projekt>/em3d_runs/<id>/` abgelegt
(`config.json`/`result.json` + kopierte Feld-Dateien, Pfade auf den Store gemappt) und ohne
Neurechnen im Viewer wieder geöffnet — `_em3d_runs_root()` liefert die Store-Wurzel des aktiven
Projekts (`None` ⇒ die Routen verweigern/liefern leer, „erst Projekt wählen"; den globalen
`_em3d_runs`-Store gibt es nicht mehr). Generell binden ALLE em3d-Handler den Lauf via
`_em3d_project_dir(data)` (ehrt `project_id` wie `/analyse`s reuse_id, sonst aktives `_state`-Projekt,
sonst frisches `…_em3d`) ans Projekt → VTU/VTP landen in `<projekt>/em3d/`. Server: `POST /em3d/save`
(liest `_em3d_state["result"]`, `_em3d_copy_run_files` kopiert VTU/VTP/Feldlinien + Sweep-Punkte),
`GET /em3d/saved` (Liste), `GET /em3d/saved/<id>` (setzt `_em3d_state["result"]` → die bestehenden
`/em3d/vtp|vtu|streamlines|paraview` bedienen den Lauf), `POST /em3d/saved/<id>/delete`; alle
`_safe_name`-geschützt. UI: die **Speichern-Karte** (Name + `_e3SaveRun`) + Tab-①-Dropdown
(`_e3BuildConfig`/`_e3ApplyConfig`/`_e3SaveRun`/`_e3RefreshSavedList`, von `pjSetActive` mit
aufgefrischt) liegen auf **Tab ① Projekt**; ZUSÄTZLICH gibt es eine **Karten-Liste
„🧲 Gespeicherte 3D-Läufe" IM 3D-Feld-Tab** (`#e3_saved_cards`/`_e3RefreshSavedCards`, Muster wie
die 💧-Öl-Varianten) — je Lauf „📂 Laden"/„🗑", `_e3LoadRunById(id, msgEl, openInTab)` ist der
gemeinsame Lade-Pfad (Dropdown, Karten, `openJobEm3d`); mit `openInTab` wird in den 3D-Feld-Tab
gewechselt und Feld + Browser-Viewer inline gezeigt. Der Kartenrefresh hängt an der Tab-Aktivierung
(`adoptEm3dGeom`) + an Speichern/Löschen.
**ROI-Verfeinerung (Bereich höher auflösen)** — `run_em3d_refine` (`POST /em3d/submodel`, teilt
`_em3d_state`): nach einem Lauf markiert der Nutzer interaktiv im vtk.js-Viewer einen Quader
(`_e3Roi`, gelbe `vtkCubeSource`-Drahtbox + 6 Zahlenfelder als Quelle der Wahrheit); das **volle
Modell** wird mit einem lokal feineren Gmsh-**`Box`-Feld** im Quader (`opts["roi_box"]`/`roi_refine`
in `_build_mesh_once`, `roi_cl=min(gap_cl,mag_cl)/refine_factor`, via `Min` kombiniert) **komplett
neu** gelöst (normaler Außenrand A×n=0) — reuse `_prep_mesh`/`_solve_point`/`_decorate_res`,
`res["source"]="refine"`. **KEIN echtes Submodell mit BC-Übertragung:** ein auf der geschlossenen
ROI-Box vorgegebenes, abgetastetes Motor-B-Feld (`Magnetic Flux Density i` → Elmers `DirichletAfromB`)
erzeugt an den 12 Boxkanten widersprüchliche Kanten-A-Randwerte und explodiert (≈1100 T) — nur auf
glatten Feldern (homogen/Dipol) validierbar, nicht auf einem realen Motorrand mit Nuten/Zähnen/
Magnetkanten (s. memory `project_em3d_submodel_bc`). Der volle Re-Solve ist im ROI sogar genauer
(kein BC-Transferfehler), kostet aber einen weiteren Solve. Test: `test_em3d_submodel.py`
(`test_roi_box_refines_mesh` ohne Elmer: Box-Feld → mehr Knoten + `mesh_zones["roi_cl"]`;
`test_refine_full_resolve` mit Elmer: |B| physikalisch + stimmt im ROI mit dem Grob-Lauf überein).
**Ein-Pol-Sektor (Symmetrie-Submodell, „2. Stufe")** — `run_em3d_sector` (`POST /em3d/sector`,
teilt `_em3d_state`, UI-Knopf **„🔁 Schnelle Pol-Berechnung (Symmetrie)"**): rechnet EINE
Pol-Teilung (`_build_sector_mesh`: Sektor-Zylinder via `addCylinder(angle=α)`, **Magnete + Nuten +
Flussbarrieren** aus `magnet_rects`/`slot_rects`/`barrier_rects` in die Sektor-Mitte gedreht, als VOLLE
Prismen gebaut und per `occ.intersect` an die Keil-Domäne geschnitten — so dürfen q-Achsen-
Barrieren/Nuten die Periodikfläche kreuzen, Klassifikation über die **Fragment-Map**;
Periodikflächen-Selektion über **Senkrechtabstand** zur Halbebene, Master↔Slave nach (r,z) gepaart;
**gestufte Verfeinerung** Luftspalt(`gap_cl`)→Magnet/Barriere/Nut(`mag_cl`, Distanz-Auslauf
`mag_grow`)→grob(`mesh_cl`) via `Min`-Feld; das Tortenstück wird in `run_em3d_sector` per Zielsuche
bis ~`EM3D_MAX_NODES` **ausgereizt**) und spiegelt sie über die
Maschinensymmetrie zum vollen Motor (`_pattern_full_motor`: 2p Kopien, je um k·α gedreht, B-Vektor
mitgedreht + anti-periodisch `(−1)^k`, GeometryIds erhalten). Die beiden Winkel-Schnittflächen sind
**anti-periodisch** gekoppelt (Elmer `Periodic BC` + `Rotate` + `Scale=-1` + `Use Lagrange
Coefficient` — bindet die WhitneyAV-**Kanten-DOF** korrekt, validiert ~10 % Anti-Periodizität im
glatten Joch, KEIN Aufblasen), Außenrand `A×n=0` wie das Vollmodell — **kein Feldtransfer** nötig
(im Gegensatz zum gescheiterten Box-Submodell). Weil die Domäne nur 1/(2p) groß ist, wird sie
**feiner** vernetzt → „höher aufgelöst" bei kürzerer Rechenzeit. `write_sector_sif` schreibt **OHNE
Coordinate Scaling** (mm wie das Vollmodell; Magnetostatik ist skaleninvariant). `_sector_results`
spiegelt → volle-Motor-VTU/VTP/Feldlinien + Luftspalt-Kennwerte (`_gap_field_metrics`) + Endeffekt +
2D-Vergleich + Anti-Periodizitäts-Kennwert (`antiperiodic_err`, **Median im Statorjoch** — im
Luftspalt/Nutband geben die Proben >100 % Rauschen trotz korrekter BC) + die **vollen 3D-Ansichten**
des gespiegelten Motors (`render_geometry_3d`-Logik via `_render_geometry_views` + `render_field_3d`,
Klassifikation über die VTU-**GeometryIds** mit `_classify_grid_gids` statt der gmsh-.vtk — Welle,
Magnete, Nuten/Zähne, Magnettaschen, Luftspalt sichtbar). **Einstellbares Knoten-Kontingent**
(`node_budget_pct` 10–100 %, 100 % = `EM3D_MAX_NODES`) regelt per Zielsuche, wie fein das Tortenstück
wird. **v1-Scope:** Leerlauf (nur Magnete) + Magnete (+ Taschen) + Statornuten + **Flussbarrieren** +
**Hohlwelle**; KEIN Skew/Spulenströme (das bleibt `run_em3d`). Erfordert `slots % poles == 0` (sonst
nur näherungsweise). Test:
`test_sector_mesh_and_sif` (ohne Elmer: Periodik+Außenrand-BC, Nuten/Pol) + `test_sector_full_resolve`
(mit Elmer: physikalisch, Anti-Periodizität < 15 %, voller Motor gespiegelt).
**Stufe 0 fuer den 3-D-Pfad (`_tor_layout`, 12.09.2026).** Der Netzbau fragt jetzt
ZUERST das Rotor-Layouttor — dieselbe 2-D-Algebra aus `ema_rotorcheck`, die die
Pipeline seit jeher vor Feld und CAD fuehrt. **`ema_em3d` hatte sie nie gerufen**
(null Treffer auf `rotor_layout_check`), und das faellt erst auf, wenn eine
Zeichnung ungueltig ist: gemeldet wurde `Invalid boundary mesh (overlapping
facets) on surface 127`, davor sieben Stufen Selbstheil-Monitor, dahinter ein
Traceback. Gemessen an der gemeldeten Geometrie (Stator 305 / Rotor 188,6 /
**Welle 100**, 6 Pole, 36 Nuten, U-Form, L=150) sitzt der **Bodenbalken der
U-Form** bei r = 50,156 mm und ist 6 mm dick, waehrend der Wellenradius 50,0 mm
betraegt — die Tasche ragt **2,72 mm in die Bohrung**, sechsmal, einmal je Pol.
Das Tor sagt das in Millisekunden und nennt Pol und Leg; die Flaechennummer
sagte niemandem etwas, und man sucht danach am Netz, waehrend der Fehler in der
Zeichnung steht. **Keine Stufe der Mitigationsleiter kann so etwas beheben** —
sie dreht an Zellgroessen und nimmt Modellmerkmale heraus (Taschen, Skew,
Nuten), aber der Magnet bleibt, wo er ist: er IST das Modell. Gerufen aus
`_build_mesh_capped` (Vollmodell, Vorschau, Sweep, Verfeinerung) **und**
`_build_sector_mesh` — zwei Aufrufer, EINE Pruefung, weil der Sektor sonst der
einzige bliebe, der weiterrechnet. `fatal`-Befunde werfen `LayoutUngueltig`
samt Mass, Stelle und Abhilfe; wer es ausdruecklich trotzdem will, setzt
`geom.layoutFreigabe` (Muster `luftspaltFreigabe`), dann steht der Befund als ⚠
im Protokoll statt unbemerkt durchzugehen. Test:
`test_em3d.test_layouttor_vor_dem_netzbau` — samt der Gegenprobe, dass `gmsh`
dabei **gar nicht** gerufen wird.

**Prerequisite:**
Elmer (`sudo apt install elmerfem-csc` via PPA `elmer-csc-ubuntu/elmer-csc-ppa`) + die
Python-Pakete `gmsh`/`vtk` (in `requirements.txt`). Mesh/sif sind ohne Elmer test- und
baubar (`test_em3d.py`). **Gotchas (alle gelöst, beim Ändern beachten):** `gmsh.initialize(
interruptible=False)` — sonst „signal only works in main thread" im Flask-Worker; Elmer-
Body-IDs **konsekutiv ab 1** (sonst „Body 1 missing"); Solver 1 = **Direct/MUMPS** (Iterativ
stagniert); Elmer-Ausgabepfade **relativ** zum cwd; gmsh-VTK `CellEntityIds` = **Physical-
IDs** (nicht Entity-Tags) für die 3D-Render-Klassifikation.

**Stator hairpin end-windings** (`ema_freecad.build_full_motor_script`, block "5.
HAIRPIN CONDUCTORS"): `conductorsPerSlot` (clamped even 2..12) radial conductor
lanes per slot, wired as U-pins from slot *s* to slot *s+coilPitch* (`coilPitch`
in slot steps, 0=auto=`round(slots/poles)`, chordable). Collision-freedom rests on
the crown's **radial split**: the "go" arm rises on the inner lane radius, the
"return" arm descends on the outer lane radius with a radial step at the apex, so
crossing arms are never at the same radius+z. The **winding head (crown)** is built
by `_crown_swept` as a smooth SOLID sweep ("Zugkörper") through oriented rect
sections (`_crown_frame`/`_crown_rect` keep the cross-section flat), flaring
**radially outward** by `windingHeadFlare` mm. **Stufenweise Spreizung je LAGE**
(`windingHeadSpread`, ° je Lage, 0 = aus/historisch, UI-Slider „Spreizung je Lage"):
JEDE Lage k bekommt ihren EIGENEN Biegewinkel `(k+1)·spread` — Lage 0 → 1×, Lage 1 → 2×,
Lage 2 → 3× … → die Lagen fächern radial auf (mehr Kronen-Abstand, realer Hairpin). **Früher
paarweise** (Lanes 2j/2j+1 teilten einen Winkel → Lage 1&2 bzw. 3&4 blieben parallel — genau
die Nutzer-Beanstandung); jetzt **per Lane**. Umsetzung `_lane_flare(k)` im erzeugten Skript
(`(k+1)·spread`): auf dem Kronen-Arm ist `dr/dz = f/H_eff`, also `f = wh_flare + H_eff·tan(α)`
(`WH_EBEND`/`WH_WAPEX`/`WH_HEFF` aus `_crown_swept` auf Modul-Ebene gehoben). In `_crown_swept`
bekommt der **Hin-Arm f0=`_lane_flare(k0)`, der Rück-Arm f1=`_lane_flare(k1)`**, per `b`
geblendet (`f = f0 + b·(f1−f0)`). **Kollisionsfrei:** f0<f1 → der radiale Kreuzungsabstand
wächst `(r1−r0)+(f1−f0)·g ≥ r1−r0` (Bänder divergieren nur zusätzlich, nie enger). **Auch auf
der SCHWEISSSEITE** (`_tab`, `f_weld = H_w·tan(a_w)`, wächst glatt mit der Rampe): die Lagen-
PAARE fächern auf, wobei beide Beine EINES Schweißpaares (Lage 2j/2j+1) dieselbe Aufweitung
teilen → der Schweißpunkt trifft weiterhin zusammen (per-Lage würde die zu verschweißenden
Enden auseinanderziehen). Nur `sweep`, nicht die Box-Darstellung; die Isolierhülse nutzt
`wh_flare_max` (äußerste Lage). Gate: `smoke_test.py` `[Wickelkopf-Spreizung]` führt die
emittierte Mathematik ohne FreeCAD aus (per-Lage-Monotonie + Winkel (k+1)·spread + Schweißseite). The path is **C¹-smooth by design**:
a **vertical slot exit at BOTH ends** (θ-easing with s′=0 at the path ends + flare
blended to slope 0 below the bend, start/end sections embedded 1.2 mm into the own
leg → seamless leg↔crown junction), straight chevron arms (constant slope keeps the
2H/pitch z-gap of tangential neighbours), a parabolic apex cap, and the r0→r1 radial
hand-over as a smoothstep inside the apex window `w_apex = min(0.18,0.28/pitch)·(1−e_bend)`
— the (1−e) factor matters: θ-easing compresses the mid region, so an unscaled
t-window maps to a WIDER θ-window and collided with the innermost arm crossing at
θ-fraction `0.5 − 1/(2·pitch)`. On the arms the flare is LINEAR in the height
profile h (pure function of h → identical on both arms at equal z → the r1−r0
crossing gap is preserved; a steeper h² flare measurably worsened the crossing
grazes). **The sweep is 5 SEPARATE smooth lofts** (bend|arm|apex|arm|bend, split at
the C² breaks, shared boundary sections → tangent-continuous invisible seams): ONE
global smooth loft RINGS — the B-spline interpolates all sections globally and the
end-bend curvature made the surface oscillate ±0.2–0.4 mm along the whole arm,
eating the 0.8 mm lane gaps (overlap 14→300 mm³). Per-segment analytic volume gates
(path length × cross-section, 0.6–1.6×) catch ballooning; fallback: one ruled loft →
box chevron `_crown`. The **weld side** (`_tab`) models the real hairpin twist: every
leg end leaves the slot vertically (embedded), bends into a sloped tangential ramp
twisting it by **half a coil pitch** (ALL lanes the same direction; ramp height
`H_w = crown_H` ⇒ ramp slope = crown-arm slope ⇒ same 2H/pitch z-gap between slot
neighbours; parallel ramps in a lane never cross), then runs **straight parallel to
the motor axis** as the weld tip. After the y/2 twist the go leg of pin(s) (lane 2j)
and the return leg of pin(s−pitch) (lane 2j+1) — both slot s — end side by side at
θ = s+y/2; over the last ramp quarter the pair converges radially (even lane out,
odd lane in, smoothstep) to a 0.12 mm light gap, so the welded pair visibly meets
without boolean overlap (verified: overlap totals unchanged vs crowns-only). Same
segmented smooth-loft build (bend|ramp|bend|tip), fallbacks ruled loft → `_tab_box`
(the old angled box). `windingHeadStyle:"box"` forces box crown + box tabs. `build_full_motor_script(..., winding_debug=True)` emits each physical pin
as its own `Pin_NNN` object for the identity-aware pairwise-`common().Volume`
collision check. NOTE the sweep style grazes neighbours by tiny slivers — measured
totals (all pins): s48/c4 11.6 mm³ (old ruled baseline 14.0), s36/c2 0.0, chorded
pitch5 63.3 (baseline 88.1); treat that as the baseline, not zero — the box style is
the strictly collision-free reference. `conductorsPerSlot` also drives
`ema_thermal._conductors_per_slot` (copper volume + `R_phase`).

**Shaft–laminated-core connection** (`geom["shaftConnection"]`: `press` (default,
Querpressverband) | `spline` (Keilwelle) | `polygon` (P3G)): `_bore_cutter(r,z0,h)`
returns one profile solid used for BOTH the rotor bore-cut and the shaft body so they
mate (press → plain cylinder; spline → cylinder + `splineTeeth` radial teeth of
`splineToothDepthMm`; polygon → `polygonLobes`-lobe `r=r+polygonEccMm·cos(lobes·φ)`
extrusion). The connection is **assessed analytically, no FEM** (`ema_pipeline.
connection_assessment` → `results["connection"]` + `_connection_chart`): press →
Lamé shrink-fit joint pressure, transmittable torque and **loosening speed** (where
centrifugal bore growth cancels the interference); spline/polygon → flank/surface
pressure & torque capacity vs the cooling-based `ema_thermal.rated_torque`. Because a
non-cylindrical bore has no single Cylinder face, `build_rotor_fem_script` fixes the
**innermost faces** (smallest max-vertex-radius band) instead of "smallest Cylinder.
Radius" — keeps the centrifugal FEM valid for every profile. The 2D `_save_cad_images`
section also outlines the bore profile.

**Stepwise geometry — per-component build toggles** (`build_full_motor_script`, CAD
only; the EM/thermal/structural solvers compute from parameters and are **unaffected**):
boolean `geom` flags gate each named solid so the model can be built up incrementally
(e.g. first Welle + Rotorblech + Magnete + Hairpins, then add the rest). Core flags
default **on** — `genShaft`, `genRotorIron`, `genMagnets`, `genStatorIron`, `genHairpins`
(straight slot bars + weld tabs), `genWindingHeads` (the U-crowns, gated *inside* the pin
loop so legs can be built without the over-hang). Two **new optional extras** default
**off**: `genBearingA`/`genBearingB` (simplified ring on the shaft, outboard of the stack
at ∓z — `bearingODmm` 0=auto=`R_shaft+14`, `bearingWidthMm`, `bearingGapMm`) and
`genInsulation` (winding-head insulation paper — thin shell hugging the crown OD on +z,
`insulationThkMm`; needs hairpins + winding heads). The STEP export picks up whatever
solids exist; the **SAVE block guards a missing `Rotor`** (prints `CAD_VOLUME:0.00`) so a
rotor-less partial build still completes — but the structural FEM then has no `Rotor` to
mesh and that stage warns. UI: the **Komponenten (Geometrie-Erzeugung)** section in the
Geometrie tab (checkboxes + bearing/insulation params, `_updateComponentVis`); flags
round-trip through `buildPayload`/`applyPayload` like any other geom key. Smoke-tested in
`smoke_test.py` (script-gen + named-object presence per toggle).

**Balance-disc bolts** (`genBalanceBolts`, default off): symmetric through-holes + bolt
solids (`BalanceBolts` object) for the screws fastening the balancing discs through the
WHOLE stack. Count is **coupled to the pole number** (`n_bolts = poles`), placed on a
pitch circle (`balanceBoltCircleD` 0=auto=midway shaft↔rotor, `balanceBoltOffsetDeg`
angular versatz). Thread ≥ M4 via `balanceBoltThread` (`_THREAD_D` map) → clearance hole
= nominal Ø + 0.4 mm (M6 → 6.4 mm). Unlike the other CAD-only extras the **holes are cut
into the `Rotor` solid**, so the centrifugal FEM (which meshes the saved `Rotor`) sees the
holes too — the bore-fix face picker only grabs the innermost faces, so the hole faces
(at the larger pitch radius) are never fixed. The 2D `_save_cad_images` outlines the bolt
circle, and the **live `drawRotor()` canvas** draws the holes too (they rotate with the
rotor) — same hole logic mirrored in three places (FreeCAD / 2D / canvas). UI: checkbox +
thread/Ø/offset in the **Komponenten** section.

**Flux barriers** (`genFluxBarrierQ` / `genFluxBarrierD`, both default off): optional radial
AIR slots in the rotor iron, one per pole each, fully symmetric — **q-axis** (between poles,
angle `(i+0.5)·2π/poles`, cuts inter-pole leakage) and **d-axis** (pole centre, `i·2π/poles`,
between a pole's two V-arms), independently toggleable, shared `fluxBarrierWidth` (tangential
mm) + `fluxBarrierDepth` (radial mm). Outer edge a 2 mm bridge below the OD, depth inward.
Mirrored in **four** places: FreeCAD (`_flux_barrier_slots` → cut into the `Rotor` solid, so
the centrifugal FEM sees them), the FDM rasteriser (`ema_analysis._rasterise` carves air slots
that **rotate with `rotor_angle`** → the magnetic simulation reflects them), the 2D
`_save_cad_images` section, and the live `drawRotor()` canvas. UI: two checkboxes +
width/depth sliders in the **Komponenten** section (`grp_fluxbarrier`), round-trips via
`buildPayload`/`applyPayload`.

**Flux-density display scale** (`field_bmax`, default 0 = auto): UI number field (Live
tab) → payload → `ema_pipeline._field_frame(..., b_ceiling=field_bmax)` overrides BOTH the
physical |B| clip and the colour-scale ceiling (else `IRON_B_SAT_DISPLAY=2.1`). Honoured by
the animation frames, the report field maps and the live `render_preview_frame`; `vmax_ref`
takes the user value when set.

### Variants, comparison report, field modes, video

- **Variant sets**: `server.py` `/variants/{save,list,load,delete}` persist a JSON set
  (`schema_version`, `kind:"ema_variant_set"`, `variants:[{name,payload}]`, ≤10) under
  `~/cae_projekte/_variants/`. The browser (`ema.html`) also exports/imports the same
  schema as `*.emavars.json` and drives a sequential "Alle ausführen" batch via the
  existing `/analyse`+`/status`. `buildPayload()` is the single payload builder reused by
  both single-run and variants.
- **Comparison**: `/compare?ids=` (up to **10**) → `ema_compare.run_compare`. The
  comparison **report** is `ema_report.generate_comparison_report` (reuses ema_compare
  charts + an LLM ranking prompt → pandoc PDF) via `POST /compare/report` (status on
  `/report/status`, PDF on `/compare/report/download`). The report's **tables are
  built deterministically** (`_input_param_rows` → input-parameter table with differing
  rows flagged `●`; `_md_metric_table`; `_md_influence` → changed-inputs-vs-baseline +
  Δ%-per-metric), injected via `[TABELLE:parameter|kennwerte|einfluss]` placeholders
  (`insert_tables`, fallback-appended if the LLM omits them). The LLM writes only prose
  around them — `_strip_md_tables` removes any pipe-tables the local model writes itself
  (they break pandoc), so tables come ONLY from the injector.
- **Parameter-Tabelle (Spalten-Variation)**: a spreadsheet-style editor in the Vergleich
  tab (`ema.html`: `buildParamTable`/`renderParamTable`/`runParamTable`). `GET /param_schema`
  returns the param set from `ema_text2ema.SCHEMA` enriched with enum labels
  (material/topology/cooling). 26 main params + 22 `adv` ("Feinparameter") ones, the
  latter hidden behind the `#ptab_adv` checkbox so the table stays usable; `kind: "bool"`
  renders as a checkbox (reads `.checked`, not `.value` — a checkbox's `value` is always
  `"on"`). Column 1 = baseline from `buildPayload()`; up to 10 editable
  columns. `_ptabApply`/`_ptabRead` map each schema key into the full `/analyse` payload
  (`in_geom`→`payload.geom[k]`, `axialLen`→`payload.axial_len`, else top-level — the SAME
  names: `rotor_lam/stator_lam/hairpin_mat/magnet/cooling/rpm_from/rpm_to/load_nm/T_ambient`).
  "Alle Spalten rechnen" runs each column sequentially via `/analyse`+`/status` (like
  `runAllVariants`) and preselects the results in the compare picker.
- **Agentic comparison report (6 experts over variants)**: `POST /compare/report` with
  `{agentic:true}` (or `mode:"agentic"`) → `ema_report.generate_comparison_report_agentic`.
  **Deterministic skeleton** (the local model is unreliable at structure → it caused
  centered two-word lines, malformed tables, missing images): WE assemble the methodology
  (static LaTeX formulas — FDM `∇·(ν∇A)=−J`, MTPA torque, von-Mises/burst, LPTN, Lamé),
  ALL tables (`_md_param_table`/`_md_metric_table`/`_md_influence` + new
  `_md_magnet_thermal_table`/`_md_energy_table`/`_md_connection_table`), the overlay charts,
  and **per-variant image galleries** (`_copy_variant_images` copies each project's
  em_field/em_field_load/airgap/em_curve/deformation/connection/thermal PNGs into the report
  as `charts/vN_<key>.png`, `_gallery_md` lays them out). The LLM writes ONLY cleaned prose
  per section (`_section_prose` → `_clean_prose`: strips think/tables/headings, normalises
  paragraphs) plus the 6 comparative experts (`run_expert_agents_compare`, Vor-/Nachteile je
  Variante, `assemble_expert_section_compare` h2/h3). UI: "🧠 6-Experten-Recherche (PDF)"
  button (`makeComparisonReport(true)`). **Rendering workflow:** the report is split into
  CHAPTERS, each rendered to its own PDF (`_render_chapters_pdf`, `render_pdf(page_numbers=
  False)`) and merged with `pdfunite` (gs fallback) — a failing chapter falls back to a
  text-only render instead of killing the whole report. **Formatting hardening** (the local
  model caused "one syllable per line" on later pages): `_strip_md_tables` now also drops
  thematic-break lines (`---`/`***`/`___`) — in context pandoc misreads them as a 1-column
  ~5.6%-wide table — and table delimiter rows without a leading pipe; `_escape_pipes` escapes
  stray `|` in prose so a "Vorteil … | Nachteil …" line never becomes a narrow table.
  **Safety hardening of the prose** (the local model misread losses as output power, ignored
  mechanical failure, invented mass comparisons, and recommended a rotor that yields): a
  **deterministic verdict** (`_variant_verdict` → `_md_verdict_table`/`_md_warnings_block`,
  chapter "Bewertung & Eignung") is computed in code (FEM SF ≥ 1.5, magnet ≤ 150 °C, winding
  ≤ 180 °C) and is authoritative over the LLM text; the LLM gets `_PROSE_GUARDRAILS` (losses
  ≠ power, don't invent numbers, never recommend a variant flagged NICHT einsetzbar) plus the
  verdict in its ranking context, and the loss key is relabelled `verlustleistung_abwaerme_W`.
  Model is selectable uniformly on both Tab ① Projekt (`#report_model`) and the Vergleich tab (`#cmp_model`), populated dynamically from `GET /llm/modelle` (`muse-glimmer-1.5:ctx100k` standard, `qwen4:ctx100k`, `qwen3.8:27b-mtp-q4_K_M-ctx100k`, …),
  passed as `model` to `/project/<pid>/report` and `/compare/report`.
- **Bewertung gut/schlecht + Trainingsfile**: every finished analysis appends a JSONL line
  to `ema_training` (see file map). The Ergebnis-Tab shows a rating block (`renderRating`/
  `setRating` → `POST /project/<id>/rating {label,comment}`; `GET` returns the stored label +
  an `auto_label` heuristic suggestion). The Vergleich tab has a `📚 LLM-Trainingsdaten`
  panel (`GET /training/stats`, `GET /training/download`). Rating is rendered from both
  `loadResults` (fresh run) and `loadProjectById` (loaded project).
- **Field-visualisation modes** (`field_modes` in the `/analyse` payload, default
  `["rotate"]`): `rotate` (rotor turns), `current_angle` (rotor fixed, stator current
  vector β sweeps → armature reaction), `load_ramp` (rotor fixed, load 0→full). Each is
  rendered to its own subdir (`FIELD_SUBDIRS` = frames/frames_react/frames_load, kept in
  sync between `ema_pipeline` and `server`). `server._frames` is a **dict of buckets**;
  `/field/<n>` is a legacy alias for `/field/rotate/<n>`. Each frame set is encoded to
  `anim.mp4` via `ema_pipeline._make_video` (ffmpeg) → `/project/<id>/video/<mode>`.
  Im Ergebnis-Untertab ⚡ EM-Feld steht **je gerechnetem Modus ein eigener
  `<video>`-Player** (`renderFieldVideos` → `#field-videos`, Reihenfolge und
  Beschriftung aus `field_modes`, `_MODE_LABEL` als Rückfall für Altprojekte ohne
  Metadaten). Vorher gab es dort nur den Frame-Player (Standard `rotate`) plus winzige
  `⬇ react.mp4`-Links — Last-Rampe und Stromwinkel waren dadurch praktisch unsichtbar,
  obwohl sie gerechnet und als MP4 vorhanden waren.
- **Hollow shaft**: `shaftBoreD` (0=solid) hollows the *display* shaft in
  `build_full_motor_script` and reduces shaft mass in `ema_thermal`; the FEM shaft in
  `build_rotor_fem_script` stays solid so the bore-face fixed constraint is unchanged.
- **Tests**: `test_topology.py` (run `python test_topology.py` or pytest) gates geometry —
  SAT no-overlap, within-bounds, and an automatic JS↔Python `magnetLegs` mirror check
  (extracts the `// <<MIRROR-START/END>>` block from `ema.html`, needs `node`).

### Projects

**Die Eingaben entstehen VOR dem Rechnen** (`ema_pipeline.eingaben_sichern`, seit
17.10.2026). `meta.json` -- und damit `meta["payload"]`, aus dem
`/project/<id>/template` das Formular wiederherstellt -- entstand ausschliesslich
im Speicherblock am **Ende** von `run_pipeline`. Reisst vorher etwas (ein Tor,
FreeCAD, der Loeser, ein Abbruch, ein Serverneustart), oder war es nie mehr als
eine CAD-Vorschau, steht der Projektordner ohne eine einzige Eingabe da:
`/template` liefert `geom: {}`, `applyPayload` schreibt nichts, und die Maske
zeigt ihre Vorgaben. Gezaehlt im Bestand: **224 von 369 Projekten haben keine
`meta.json`** (61 %), und bei keinem einzigen steht der Payload ersatzweise in
`project.json` -- fuer knapp zwei Drittel aller Projekte ist die Geometrie also
nicht wiederherstellbar und war es nie. Genau das ist der gemeldete
„Default-Geometriestand". `eingaben_sichern` legt sie jetzt **vor den Toren** ab
(`run_pipeline`) und auch in `build_cad_preview` (47 der 224 Ordner heissen
`*_cad_vorschau`); eine vorhandene Datei wird **ergaenzt, nicht ersetzt**, und
`results.json` entsteht dabei ausdruecklich nicht -- „Eingaben da, nichts
gerechnet" bleibt an dieser Datei ablesbar. Im Teil-Nachrechnen wird nicht
vorab geschrieben (dort liegt der Payload per Definition schon da), und
`project.json`s `inputs.payload` wird bewusst NICHT vorab gesetzt: `record_run`
diffe dagegen, und `changed_inputs` jeder Evolutionsstufe waere sonst leer.
**Die 224 Altprojekte bleiben verloren** -- ihre Eingaben stehen in keiner Datei;
wo `motor.FCStd` liegt, liesse sich die Geometrie *messen*
(`ema_step_import.derive_geom`), und das steht als offener Punkt in
`BEFUNDE.md`. Test: `test_bruecke.py`.

Every run creates `~/cae_projekte/<timestamp[_name]>/` (`create_project_dir`) holding
`motor.FCStd`, `motor.step`, `results.json`, `meta.json`, and `cad_images/`,
`charts/`, `frames/` subdirs. `meta.json` also stores the **full input payload**
(`meta["payload"]`, minus the one-shot `cycle_csv`) so a project can be used as a
template. `load_project` restores a finished project (incl. re-reading frames from
disk into `_frames`) without recomputing. `ema_compare.py`
overlays up to 4 projects' curves. The **project gallery** (`ema.html`
`openProjectGallery` → `📂 Projekt-Browser`, also `#projects` deep-link) is a modal
grid of cards (cross-section thumbnail via `/project/<id>/thumb`, the high-res EM
field map via `/project/<id>/em_field` — `charts/em_field.png`, click-to-open at full
res — topology, dims, headline metrics, plus a **“📄 Bericht öffnen”** button +
badge when a report PDF exists) fed by `GET /projects?detail=1`. Card flags
`has_em_field` / `has_report` / `report_file` come from the project dir; the report
link hits `GET /project/<id>/report/download?mode=latest` (`_latest_report` = newest
of `bericht.pdf` / `bericht_agentisch.pdf` by mtime). Report generation keeps **only
the latest** report — `make_report`'s thread deletes the other-mode PDF after a
successful render. The `detail` flag also adds topology
+ metrics read from `results.json` (mtime-cached in `_SUMMARY_CACHE`; the bare
`/projects` call stays light for the dropdown/compare picker). A card's “Ergebnisse
ansehen” calls `loadProjectById` (shared with the dropdown's `onProjectSelect`); a
card's **“📋 Als Vorlage verwenden”** calls `useAsTemplate` → `GET
/project/<id>/template` → `applyPayload` (the inverse of `buildPayload`: repopulates
the whole form from the saved payload, then `switchTab('geo')`). Legacy projects
without `meta["payload"]` are served a `_reconstruct_payload` (geom + run settings,
material keys recovered from labels; `reconstructed:true`).

### FreeCAD subprocess protocol

`freecad_runner.run_freecad_script(code, timeout)` writes `code` to a temp `.py`,
runs it via `_pixi_cmd("build/release/bin/FreeCADCmd", path)` (cwd must be
`FREECAD_ROOT`; `ccx` dir prepended to PATH), and parses stdout for marker lines:

- `CAD_SUCCESS`, `CAD_FACES:<json>`, `CAD_VOLUME:<float>`, `SAVED:<path>`
- `STEP_SAVED:<path>` / `STEP_FAIL:<msg>`
- `FRD_FILE:<path>`, `FEM_RESULT:<json>`

Generated FreeCAD scripts must print these markers themselves. The FEM script
(`freecad_runner.build_fem_script` and the rotor FEM in `ema_freecad.py`) builds an
Analysis with material + fixed + force/centrifugal constraints, meshes with Gmsh,
runs `FemToolsCcx`, and emits the `.frd`. **Force/load magnitude uses
`App.Units.Quantity("<n> N")`** — FreeCAD's internal unit is mN, so this conversion
is required.

### FDM field solver (`ema_analysis.py`)

Solves `∇·(ν∇A) = −J` on a 2D grid (UI: 100–800 px). `_solve_fdm` builds a
finite-volume 5-point operator (harmonic-mean face ν, Dirichlet A=0 on the 10 %
air margin) and solves it with a **direct sparse factorisation** (`scipy splu`),
so it is exact at any resolution — no iteration tuning, and the air gap/teeth
resolve cleanly at high N. The operator depends only on `mu` (geometry + rotor
angle), **not** on the stator/magnet currents (those are the RHS `J`), so the
factorisation is **cached by `(N, hash(mu))`** in `_LU_CACHE` and reused across
every RPM / current-angle / load step at the same rotor position; the rotate
sweep re-uses ~`n_frames` angles across all RPMs (N=600 ≈ 3 s to factor, <0.1 s
per subsequent solve). `run_pipeline` calls `clear_lu_cache()` in its `finally`.

**Der Cache ist nach SPEICHER gedeckelt, nicht nach Eintragszahl** (`_LU_CACHE_GB`,
Standard 6 GB, per `EMA_LU_CACHE_GB` überschreibbar; `_lu_bytes` rechnet 24 B je
Nichtnull, `_evict_lu` wirft LRU raus). `_LU_CACHE_MAX`=256 ist nur noch ein
Rückfallnetz. Grund (13.08.2026 gemessen, Nutzerbeobachtung „FDM hat sich bei
Frame 469 aufgehangen"): eine Faktorisierung kostet **0,06 GB bei N=240, aber
1,02 GB RSS bei N=600** (44,2 M Nichtnull; die reinen Faktordaten sind 0,53 GB,
SuperLUs Arbeitsspeicher verdoppelt das). Der frühere feste Deckel von 48
Einträgen war damit bei der Standardauflösung harmlos und reservierte bei N=600
**~49 GB auf einer 31-GiB-Maschine** — der Lauf lagerte aus und blieb mitten in
der Animation stehen, statt zu scheitern. Gegenprobe an denselben Einstellungen:
72 Frames × 14 Drehzahlen bei `frame_resolution=300` liefen komplett durch, bei
600 nicht.

**Die Sättigungs-Iterate dürfen NICHT in den Cache** (`_saturate_field` ruft
`_solve_fdm(..., cache=False)`). Der Fixpunkt rechnet je Iteration ein neues
feldabhängiges `mu`, das per Konstruktion nie wieder vorkommt. Gecacht wuchsen
die Einträge um **5 je Frame** (gemessen: 7 Solves/Frame, davon 5 Fehltreffer),
verdrängten die wiederverwendbaren Basis-`mu`-Einträge und machten die
Trefferquote über Frames hinweg zu **null** — der Cache tat also das Gegenteil
seines Zwecks. Der ERSTE Solve in `_saturate_field` nutzt noch das lineare
`mu_base` und teilt sich den Eintrag mit `run_em_analysis`, der bleibt gecacht.
Seit dem Fix: ein Eintrag je Rotorwinkel, über Drehzahlen hinweg wiederverwendet.
Gate: `test_fdm_golden.py::test_lu_cache_bounded` (Budget, Eintrag-je-Winkel,
Wiederverwendung über Betriebspunkte).

**Kostenrealität der Animation:** 4 der 5 Faktorisierungen je Frame sind die
Sättigungs-Iterate und **prinzipiell nicht cachebar**. Ein VOLLER Frame
(`_field_frame`, Solve + Sättigungsdurchgang + PNG bei `out_px=640`) kostet
gemessen — Projekt `20260827_170019_Alpenpass`, ein Lauf allein auf der Maschine,
je drei Frames:

| N | 120 | 180 | 240 | 300 | 400 | 600 |
|---|---:|---:|---:|---:|---:|---:|
| s/Frame | 0,74 | 2,86 | 4,64 | 8,61 | 18,72 | 59,64 |

Der zweite Frame am **gleichen** Rotorwinkel kostet 8,97 s gegen 8,99 s beim ersten:
der LU-Cache spart hier **0,2 %**, nicht 97 % — genau weil die Sättigungs-Iterate
bewusst ungecacht bleiben. Die hohe Auflösung gehört deshalb nicht in die Animation
— die Berichtsbilder rendern über `_emf_N = min(600, max(300, frame_res·2))` ohnehin
getrennt. Diese Tabelle steht als `_FRAMEKOSTEN_S` auch in `ema.html` und trägt dort
die Laufzeitschätzung (s. „Voreinstellungen Entwurf/Detail").
Above N≈2500 (`_DIRECT_N_MAX`) the direct factorisation needs too much RAM, so
`_solve_fdm` dispatches to `_solve_fdm_amg` — CG-accelerated `pyamg`
smoothed-aggregation AMG (Ruge-Stüben fallback for hard µ-jumps), with the
multigrid hierarchy cached by `(N, hash(mu))` in `_AMG_CACHE` exactly like the LU
cache. pyamg is optional (guarded import); without it the single-frame preview is
capped at 2500 px. This branch only serves the high-res single-frame preview
(`render_preview_frame`, up to 5000 px), not the animation sweep.
The legacy iterative `_solve_fdm_sor` remains as a SciPy-absent fallback.
Permanent magnets are modelled as equivalent surface (boundary) currents; iron
µr = 500, magnet µr = 1.05. The raw result is scaled to physical Tesla via
`_analytical_Bgap()`. **Split calibration under load:** the FV operator depends
only on `mu`, so the field is *linear* in the source `J` and `A = A_magnet +
A_stator`. The magnet equivalent currents (dipolar curl-of-M) and the stator slot
currents (net current per slot) have very different field-transfer gains, so
`run_em_analysis` solves the two parts **separately** (the 2nd `_solve_fdm` re-uses
the SAME cached factorisation — just a back-substitution) and scales each to its
own analytical air-gap target: magnets → `_analytical_Bgap`, armature →
`_analytical_Barm(geom, i_pk)` (peak fundamental MMF across the Carter q-axis gap).
A single shared factor (the old behaviour) made the loaded stator field blow up to
>100 T and bury the magnets — or, self-calibrated from the combined peak, scaled
the magnets down to ~0 (the "magnets ignored under load" bug). `sf_ref` is now the
open-circuit *magnet* calibration only; the armature part self-calibrates per frame
(its scale is geometry-only since both `B_arm` and `pk_stat` are linear in current).
Magnet `Br`/`mu_r` are injected by monkey-patching module
globals `ema_analysis.Br_NdFeB` / `MU_R_MAG` at the top of `run_pipeline` and
**restored in its `finally` block** — be careful editing that pattern.

**Nonlinear B-H saturation (display):** the base solve is linear (`MU_R_IRON=500`,
no saturation), so iron shows unphysical >2 T at tooth corners. `run_em_analysis(...,
saturate=True)` runs a fixed-point µ-pass (`_saturate_field`): lower µ where the
physically-scaled |B| exceeds the steel knee `B_SAT_IRON` (≈2 T), re-solve (~4 iters,
under-relaxed) → flux redistributes and |B| caps near saturation. It replaces ONLY
the displayed field (`Bx/By/B_mag/A`), anchored to the same air-gap peak; the
quantitative `Br_gap/Bt_gap` (torque) keep the rigorous linear split.
Independently, `_field_frame`/`_field_vmax` clip the heatmap + colour-bar to
`IRON_B_SAT_DISPLAY` (2.1 T) so even linear frames never show an unphysical scale.

**Saettigungsdurchgang konvergent gemacht (13.08.2026).** Der Vorgaenger lief 4
ungedaempfte Schritte und war kein langsam konvergierendes, sondern ein
**grenzzyklisches** Verfahren: p98(Eisen) kam bei iters = 1/2/3/4/6 auf
11,97 / 5,52 / 2,80 / 2,19 / 1,94 T heraus und wanderte weiter, das Maximum
unstetig (111 / 34 / 12 / 14 / 16 T). Drei Ursachen, alle in `_saturate_field`
behoben:

1. **Ueberschuss im ersten Schritt.** Die Froehlich-Kurve auf das LINEARE Feld
   angewandt (Eisen bei 3…18 T) kippt praktisch alles Eisen in einem Schritt auf
   µ≈3 — die Maschine wird „ganz Luft". Kur: Homotopie, das wirksame Knie startet
   bei 8·`B_SAT_IRON` und faellt geometrisch ueber `ramp`=12 Schritte auf den
   echten Wert, jeder Schritt ist damit eine kleine Stoerung des vorigen.
2. **Arithmetische Relaxation ist unsymmetrisch.** µ spannt 1…500, also ist
   `0,5·µ + 0,5·µ_t` vom groesseren Wert dominiert: sanft nach unten, brutal nach
   oben; Relaxation auf ν = 1/µ ist genau andersherum. Jetzt in **log µ**
   (geometrisches Mittel), das daempft beide Richtungen gleich.
3. **Die Kalibrierung sass in der Schleife.** `scale = target/peak` pinnte den
   Luftspalt-Spitzenwert jeden Schritt neu. Saettigung verschiebt den aber massiv:
   der ROHE Spitzenwert steigt ~4x (4,6 -> 19), sobald die Stege den Magneten
   nicht mehr kurzschliessen — das ist das korrekte Verhalten eines IPM-Rotors.
   Neu-Pinnen schliesst daraus eine positive Rueckkopplung (mehr Saettigung ->
   kleinerer Peak -> groesserer scale -> mehr Saettigung). Die Kalibrierung bleibt
   (die Anzeige muss wie alles hier an `_analytical_Bgap` haengen), wird aber in
   **log scale** mit demselben Gewicht relaxiert und daempft die Schleife.

Abbruchkriterium ist jetzt die relative Aenderung des ANGEZEIGTEN Feldes im Eisen
zwischen zwei Iterierten (`tol`=1e-2), nicht eine Maximumsnorm auf log µ — einzelne
Zellen kippen am Knie hin und her, waehrend das Bild laengst steht. `info` meldet
`iters`/`residual`/`converged`, damit niemand wieder raten muss.

Gemessen (N=300, Delta-IPM): Abbruch bei Iteration 25, Residuum 9,2e-3, p98 2,583 T,
max 6,07 T, `B_gap` 0,6358 T gegen Ziel 0,629 (1,1 %) — der Anker wird also wieder
getroffen. Ab Iteration 16 stehen die Werte (2,558 -> 2,582 -> 2,583 T).
**Kosten: 9,8 s statt 2,0 s je Frame bei N=300, also ~5x.** Fuer die 1152
Animations-Frames eines Laufs waeren das ~3 h. Der naechste Schritt waere, das
konvergierte µ je Betriebspunkt EINMAL zu rechnen und ueber die Frames
wiederzuverwenden (bei `react`/`load_ramp` steht der Rotor ohnehin still) — nicht
umgesetzt.

**Rotor-|B| war unbrauchbar hoch — zwei getrennte Ursachen (13.08.2026).** Auslöser
war die Nutzerbeobachtung „die Flussdichten im Rotor kommen mir viel zu hoch vor".
Beides nachgemessen an `20260812_073601`, Rotoreisen ohne Welle:

1. **Die Animations-Frames liefen linear.** `saturate=True` stand nur an den beiden
   Berichtsbildern (`_field_frame` @ `em_field.png`/`em_field_load.png`) und an
   `render_preview_frame` — die Frames für Rotation/Stromwinkel/Last-Rampe **und**
   der Referenzlauf, aus dem `vmax_ref` kommt, waren linear. Im linearen Modell
   **divergiert** das Rotorfeld mit der Auflösung: Median 0,09 / 0,48 / 3,56 / 4,23 T
   bei N = 120 / 180 / 300 / 512, Maximum bis 109 T, 83 % der Zellen über 2 T. Grund:
   die dünnen Eisenstege sind unter N≈300 gar nicht aufgelöst, darüber schließen sie
   den Magneten bei µr=500 **ohne Sättigungsbremse** kurz. Mit dem nichtlinearen
   Durchgang konvergiert dieselbe Reihe auf 0,09 / 0,67 / 0,95 / 1,03 T. Gegenprobe
   über die Flusserhaltung (nur Luftspalt + Geometrie, ohne Löser): Polfluss 3,08 mWb
   ⇒ Rotorjoch ~0,66 T; gemessen linear 1,74 T, nichtlinear 0,35 T Median / 1,02 T p90.
   **Alle vier Aufrufstellen laufen jetzt mit `saturate=True`**; Kosten +0…0,3 s/Frame
   bei N=180. Kein ausgewiesener Kennwert hing daran (Moment/Leistung analytisch,
   `P_fe_W` aus `perf["B_gap_T"]`).
2. **Der |B|-Stencil mittelte über die Materialgrenze.** `B = curl A` kam aus
   `np.gradient`, dessen zentrale Differenz in den Grenzzellen zwei physikalisch
   verschiedene Felder mittelt — über eine **echte** Unstetigkeit: nur die
   Normalkomponente von B ist stetig, die Tangentialkomponente springt um bis zu
   µr=500, und die Ersatz-Flächenströme `J = ∇×M` sitzen genau dort. Neu `_curl_a`
   (+ `_material_labels`): einseitige Differenz **aus dem Material heraus**, zentrale
   Differenz nur wenn beide Nachbarn dasselbe Material sind. Unit-Test
   `test_curl_a_material_interface` gegen einen analytisch bekannten Zweisteigungs-
   Sprung (materialbewusst Fehler 0, zentrale Differenz liefert (s1+s2)/2 in der
   Grenzzeile) und Rundungsgleichheit zu `np.gradient` bei uniformem Material.

**Was übrig bleibt: die dünnen Eisenstege, NICHT die Magnetecken.** Nach beiden Fixes
stehen im Rotor Zellen bis ~14 T. Die erste Lesart („Eckensingularität an den
Magnetecken") war **falsch** — sie stammte aus einem Eckendetektor, der Zellen mit
wenigen gleichartigen Nachbarn zählt und bei 1 px dünnen Strukturen deshalb *jede*
Zelle meldet. Im Magnet-Lokalsystem nachgemessen sitzen die Zellen über 5 T:
Längslage `l/W` gleichmäßig über **0,06…0,95** (nur 10 % an den Stirnseiten), Querlage
`|t|/(H/2)` = 1,01…1,30 — also **entlang der ganzen Breitseite, knapp außerhalb des
Magneten**; lokale Eisendicke dort (EDT) Median 1,0 px; 81 % grenzen an einen Magneten,
1 % an Luft. Das sind die **Stege zwischen den Magnetlagen** (hier `magLayers=3`).
Ihre wahre Dicke konvergiert auf **~0,97 mm** (2×EDT p05: 2,73 / 1,37 / 0,97 / 0,97 mm
bei N = 256/512/724/1024) — bei N=512 sind das 1,4 px. Ein 1-px-Steg kann den Fluss
nicht mit der richtigen Querschnittsfläche führen, deshalb ist |B| dort nicht
konvergiert (Maximum 12,9 / 12,8 / 13,5 / 14,1 T über dieselbe N-Reihe), während das
Volumen sauber konvergiert (0,46 → 0,66 → 0,83 → 0,94 T). **Faustregel: für ≥3 px über
dem dünnsten Steg dieser Maschine braucht es N ≳ 1050.** Reale Stege sättigen bei
2,0–2,4 T; alles darüber ist Auflösung, nicht Physik.

**Verworfen (gemessen, nicht vermutet): die Magnet-Eckenfase.** Als 45°-Schnitt an
allen vier Magnetecken implementiert und über `magChamferMm` = 0…3 mm durchgefahren:
max|B| 13,48 → 13,48 → 13,49 → 13,60 → **13,79 T** (steigt sogar leicht), Anteil > 5 T
1,7 % → 1,5 %, `B_gap` und `Kt` unverändert. Erwartbar, sobald die Ursache benannt ist
— die Fase verschiebt nur die Magnet/Luft-Grenze **innerhalb** der obround-Tasche, die
heißen Zellen liegen aber im **Eisen außerhalb** davon. Eine Fase unter ~0,7 mm ist bei
N=512 ohnehin subpixelig. Der Code wurde vollständig zurückgenommen (`ema_topology`
unverändert), damit kein toter Geometrieparameter stehen bleibt, der 2D und 3D
auseinanderlaufen lassen könnte.

Konsequenz für den Golden-Test: `b_max` ist als Anker untauglich (es ist eine
Stichprobe eines nicht aufgelösten Stegs) und steht nur noch dokumentiert daneben; der
belastbare Anker ist das neue **`b_iron_bulk_p98`** (Eisen, 3 Zellen von jeder
Materialgrenze erodiert). Neu sind außerdem zwei `CASES_SAT`-Fälle — der nichtlineare
Anzeigepfad war bis dahin durch **keinen** Test abgedeckt, obwohl jetzt jedes Bild
daraus kommt.
**Die Baulaenge kommt aus der Geometrie** (`stapellaenge_m`, seit 12.09.2026).
`compute_performance`, `compute_advanced_em` und `run_em_analysis` nahmen die
Blechpaketlaenge als **optionales** `axial_mm` mit einem stillen Rueckfall auf
**feste 80 mm** — und vier Produktivstellen gaben sie nicht mit: der schnelle
Bewerter (`ema_optimize._eval_geom`, an dem Zielwertoptimierung,
Parameterstudie, Magnet-Feinoptimierer und die Vorsortierung der KI-Entwuerfe
samt Trainingslabels haengen), die Feldbilder der Parameterstudie, die
statische EM-Stufe der Pipeline samt Drehzahl-Sweep und der Handy-Pfad.
`psi_pm = p·(2/π)·B_gap·R_gap·L_ax` und `Kt = 1,5·p·psi_pm` sind in L **linear**;
gemessen stand `Kt` ueber 40…120 mm auf 0,0410 Nm/A still, wo 0,021 / 0,041 /
0,062 richtig sind — bei 40 mm also um den **Faktor 2 zu hoch**. Unauffaellig
blieb es, weil 80 mm die Laenge des `--frisch`-Payloads und der meisten
Testgeometrien IST: am Auslegungspunkt stimmte die Zahl zufaellig, falsch wurde
sie erst, sobald jemand die Laenge aenderte — also genau in einer Laengenstudie
oder einer Optimierung, die an ihr dreht. Jetzt entscheidet **eine** Funktion:
ausdrueckliche Angabe → `geom["axialLen"]` → 80 mm; und `_apply_params`
schreibt die Laenge auch IN die Geometrie zurueck, damit `geom` und das daneben
gefuehrte `axial` nicht zwei Wahrheiten ueber dieselbe Groesse sind. **Das
bewegt Altbestand:** von 74 gespeicherten Projekten haben 50 eine Laenge ≠ 80 mm,
deren Kt/psi/EMK verschieben sich mit L/80. `test_fdm_golden.py` gibt `axial_mm`
seit jeher ausdruecklich mit und ist unberuehrt; zwei festgenagelte Erwartungen
in `test_zyklen.py` waren es nicht und sind korrigiert (der dortige 75-mm-Antrieb
traegt `axialLen=60`: Spannungsausnutzung 310 % → 231 %, passende Windungszahl
2 → 3). Voller Befund in `BEFUNDE.md`.

**Air domain:** the rasteriser pads `AIR_DOMAIN_FACTOR=1.25`× the stator OD (was
1.1) so the outer Dirichlet `A=0` boundary is clear of the iron (less squared-off
external/leakage field lines); costs ~14 %/N machine resolution — raise N for a
sharp air gap. **Outside-stator masking (`_field_frame`):** the padded air ring
carries a smooth `A` gradient down to the artificial `A=0` boundary, so its
percentile-spaced contour lines looked like flux "escaping" the stator even though
`|B|` there is ~0. The plot now masks both `B` (heatmap) and `A` (field-line
contours, via `nanpercentile`) for `r > 1.02·statorOD/2`, so field lines stay inside
the machine — physically the back-iron yoke (µr≈500 ≫ air) confines the flux.

**Air-gap Br/Bt profile (`_sample_airgap`, `_rasterise` carve).** A real 0.5–1 mm
gap is sub-pixel at usable N (0.7 mm vs ~1.2 mm/px at N=300), so the rotor & stator
iron rings touch and the gap is unresolved — sampling the curl-of-A there reads the
*iron* field, where the radial component is suppressed and the staircased round rim
injects a huge SPURIOUS tangential one (the old chart showed B_t wrongly dominating
B_r — physically impossible). Fix is two-part: (1) `_rasterise` opens a clean air
band of `max(gap, AIRGAP_MIN_MM=2.5 mm)` just BELOW the stator bore by removing
rotor-rim IRON only (magnets/slot air kept; the stator iron at `r_si` stays so its
BC keeps B_r dominant) — physical width ⇒ a no-op at low/animation N, resolved once
N is high. (2) `_sample_airgap` reads the profile just inside the bore: **B_r =
(1/r)·∂A/∂θ** (a derivative ALONG the gap circle ⇒ immune to the radial staircase,
robust at any N), and **B_t = −∂A/∂r** via an angular-harmonic two-circle fit in the
resolved band (spike-free; falls back to ~0 when the band is sub-pixel). The static
air-gap chart (`ema_pipeline` `em0`) is solved at `N≥AIRGAP_PROFILE_N=700` regardless
of `fdm_resolution` (sf_ref captured there is unused; frames self-calibrate). B_r is
robust+correct for all topologies; **B_t is only an approximation** on this Cartesian
grid (some geometries still give B_t≈B_r), so `_airgap_chart` plots B_r primary and
B_t secondary (dashed, "Näherung"), clipped to `|B_t|≤peak|B_r|`. Surface/spoke/delta
topologies legitimately carry more tangential flux.

**MTPA operating point (`estimate_dq_currents`):** below base speed a salient IPM
(ξ=Lq/Ld>1) now follows MTPA — a negative d-axis current adds reluctance torque
T_rel=1.5·p·(Ld−Lq)·i_d·i_q, so the displayed/loss currents reflect the efficient
point (i_d<0), not pure i_q (i_d=0). Non-salient rotors (ξ≈1) keep i_d=0. Above base
speed field-weakening adds a demagnetising d-current on top (continuous at rpm_base).
This feeds all consumers (field frames, thermal, drive cycle).

### Magnet-geometry clamping (`ema_freecad._max_magnet_width`)

V-shaped magnet pockets are auto-shortened to the longest length that still fits the
rotor: solves a quadratic so the outer pocket corner stays ≤ `R_rotor − bridge` (2 mm).

### Die Magnettasche aus ihren WAENDEN (`pocketMode = "wand"`)

**Die Tasche entstand aus drei geratenen Zahlen.** `magDepthRel` (relative radiale
Lage 0…1), `magWidth` (Laenge in mm) und `magDist` (Stegabstand in mm) — keine davon
ist eine Wand, keine folgt aus den anderen, und ob sie zusammen passen, sagt erst das
Layouttor. Gemessen am Agentenlauf `20260907_074942`: **vier Abbrueche an Stufe 0
hintereinander**, die Tasche stand 2,45 / 0,15 / 1,96 mm ausserhalb des Rotors bzw.
kollidierte um 0,77 mm mit dem Nachbarpol — jedes Mal ein neuer Ratewurf. Das Tor
hatte jedes Mal recht; falsch war, dass es nichts gab, woraus sich die Tasche
ableiten liess.

**Drei Waende, benannt** (`ema_topology.WAND_*`, gemeint ist immer die TASCHE
einschliesslich Endkappen und Klebespalt `magGapMm` — dieselbe Groesse, die
`ema_rotorcheck.Pocket` prueft):

| Wand | mm | wogegen | was sie haelt |
|---|---:|---|---|
| `WAND_RAND_MM` (= `BRIDGE_MM`) | 1,3 | Rotoraussenrand | Polschuh gegen Fliehkraft; kurzschliesst den Magneten zugleich |
| `WAND_ACHSE_MM` | 1,5 | Polsymmetrieachse (d-Achse) | traegt die beiden V-Schenkel gegeneinander |
| `WAND_QACHSE_MM` | 2,0 | Tasche des NACHBARPOLS (q-Achse) | fuehrt den Reluktanzpfad, begrenzt die Schenkellaenge |
| `WAND_SPEICHE_A_MM` / `_I_MM` | 1,5 / 2,0 | Rotorrand / Wellenaussenrand | Speiche |

Die Achswand war vorher **nirgends ausgedrueckt** — am frischen Payload fiel sie aus
`magDist = 8` zufaellig mit **0,81 mm** ab.

**Die Formel** (`sitz_aus_waenden`, geschlossen, keine Iteration): `d_half` folgt aus
der Achswand (die INNERE Kappe ist die dichteste Stelle an der d-Achse — der
Rechteckrand liegt bei `ht·cos t ≤ ht` weiter weg), `r_pos` daraus, dass die
AEUSSERE Kappe die Randwand genau beruehrt. **`r_pos` ist das innere ENDE des
Magneten, nicht die Taschenmitte** (so liest es `leg_center`): vom inneren Ende bis
zum aeusseren Kappenmittelpunkt sind es `L + gap`, nicht `L/2 + gap`. Der
Unterschied ist keiner auf dem Papier — mit `hl` gerechnet stand die Tasche einer
84-mm-Auslegung **36,2 mm ausserhalb** des Rotors, und weil der Positionsmodus die
Laenge zusaetzlich klemmt, faellt das in einer Vergleichsmessung nicht auf.

**Gesucht wird nur noch die Laenge** (`ema_screen._einpassen_wand`): grobe Leiter,
dann Halbieren, Pruefstein ist das ECHTE `rotor_layout_check` mit
`min_web_mm = WAND_QACHSE_MM` — nicht ein zweites Abstandsmass daneben. Ein
einzelner Probewert genuegt nicht: beim U haengt der Bodenbalken, beim Delta das
Deck an der Magnetlaenge, und ein sehr kurzer Magnet kann durchfallen, waehrend ein
mittlerer traegt. **Ein Mindeststeg fuer alle Paare** (2,0 mm) statt einer je
Paarart — die strengere und die einzige Aussage, die das Tor kennt.

`magWidth = 0` heisst **„Slot fuellen"**; ein gesetzter Wert wird gebaut und nur so
weit aussen platziert, wie die Randwand zulaesst. `magDist` und `magDepthRel` sind
abgeleitet und werden **zurueckgeschrieben** — sonst vergliche der Paarvergleich eine
Zahl, die im Blech nicht vorkommt.

**Wo es Vorgabe ist: nur `--frisch`.** Bestehende Projekte tragen `pocketMode` in
ihrem gespeicherten Payload und aendern sich um keine Ziffer (2430 Faelle ueber alle
Bauformen nachgerechnet, `position` und `diameter` bitgleich). Am frischen Payload:

| | magWidth | magDist | magDepthRel | Achswand |
|---|---:|---:|---:|---:|
| bisher (geraten) | 24,72 mm | 8,00 mm | 0,681 | 0,81 mm |
| Wandmodus | **42,24 mm** | 9,37 mm | 0,446 | **1,50 mm** |

**Ehrlich scheitern:** ein Magnet, der kuerzer ist als er dick ist, wird nicht
gebaut — gemessen lassen 10 Pole auf einem 51-mm-Laeufer mit 3 mm dicken Magneten
1,38 mm Schenkel uebrig. Diese Zahl als „ok" zurueckzugeben waere schlimmer als ein
klares Nein, weil danach eine ganze Kette darauf rechnet. `--frisch` faellt in dem
Fall sichtbar auf `position` zurueck statt stillschweigend etwas zu bauen.

**Doppel-V:** die aeussere Lage haengt an der Randwand, die innere eine
`magLayerGap` darunter — und die beiden laufen mit wachsender Magnetlaenge
aufeinander zu (gemessen 8,8 → 5,0 mm, waehrend die Laenge von 1 auf 30 mm waechst),
weil sie bei verschiedenen Oeffnungswinkeln verschiedene Sitze haben. `magLayerGap`
wird deshalb IM Laengensuchlauf angehoben, nicht davor, und die Anhebung wird
gemeldet (Ur-Maschine: 8,00 → 13,25 mm).

**`pmasynrm` bleibt aussen vor:** seine Lagen tragen eine eigene Winkelstaffelung
(`hak = half_ang − k·8°`) und einen eigenen Laengenverlauf — ein eigener Fall, keine
V-Tasche.

**Speiche:** die Waende gelten auch dort, und zwei Zahlen waren falsch. Der frueherer
Saum `steg + mag_h/2 + gap` lieferte an beiden Enden gemessen **1,20 mm**, obwohl
`BRIDGE_MM` 1,3 sagt: die Endkappe sitzt um `gap` AUSSERHALB des Magnetendes und
traegt selbst den Radius `mag_h/2 + gap` — der Klebespalt geht **zweimal** ein. Jetzt
1,5 mm aussen und 2,0 mm zur Welle, **unbedingt** (nicht nur im Wandmodus): hier wird
kein Freiheitsgrad genommen, sondern eine Wand berichtigt, die das Werkzeug ohnehin
einhalten wollte. Die ausdruecklich **offene** Tasche (`magTascheOffen`) bleibt
unberuehrt — wo der Steg per Bauart entfaellt, gibt es keine Wand zu halten.

Der JS-Spiegel in `ema.html` fuehrt dieselben Konstanten und dieselben drei Formeln;
`test_topology.py` nagelt sie fest (Wandwerte py↔js, beide `magWidth`-Faelle je
Bauform, Speichenoeffnung) und misst zusaetzlich am gebauten Sitz nach, dass die
Waende wirklich stehen.

**Defensiver Rotor-Bau (`build_full_motor_script`, „Rotor wird nicht erzeugt"-Fix):** ein
ungültiger Solid nach den Taschen-/Barrieren-Schnitten (aggressive Multi-Lagen-Taschen → dünne
entartete Eisenstege) darf NICHT mehr das ganze Skript per `raise` abbrechen (das verlor Rotor
UND Welle/Magnete/Stator/Hairpins — es wurde gar nichts gespeichert). Stattdessen: batch-Schnitt
ungültig → `removeSplitter()` → sonst jede Tasche **einzeln** von der gültigen Basisscheibe
(`rotor_base` = Ring − Bohrung) schneiden; ganz am Ende, falls immer noch ungültig, Fallback auf
die **ungeschnittene Rotorscheibe** + Log-Warnung. So entsteht IMMER ein gültiges „Rotor"-Objekt
→ das Modell speichert, die Struktur-FEM hat einen Körper. Gate: `smoke_test.py --cad` (echter
FreeCAD-Build + Rotor-FEM).

### Experimentelle Spritzöl-Kühlung am Wickelkopf (Blender/Mantaflow) — `ema_oilspray.py` / `blender_runner.py`

Eigenständiger On-Demand-Pfad **neben** dem Analyse-Chain (wie em3d): untersucht **qualitativ**
die Fluidkühlung eines Wickelkopf-**Ausschnitts** mit Spritzöl — **Tröpfchenbildung, Benetzung,
Abtropfen** — mit Blenders **Mantaflow-FLIP**-Löser. **Ehrliche Scope-Grenze (steht im UI):**
visuell-plausibel, NICHT validiert, **kein Temperaturfeld / kein Wärmeübergangskoeffizient**; die
„Kennwerte" sind rein **geometrische Benetzungs-Proxys** (benetzte Fläche %, Abdeckung je Fläche,
Tropfen-/Fragmentzahl über die Zeit). Für echte Kühlrechnung bliebe OpenFOAM VOF ein Folgeschritt.

Ablauf (`ema_oilspray.run_oilspray`): (1) **Motor-Keilausschnitt → STL** via
`ema_freecad.build_winding_head_stl_script(..., include_core=True)` (reuse `build_full_motor_script`
mit Welle/Rotor/Magnete/Stator+Hairpins/Wickelköpfen, `winding_debug=True`, **`hairpin_slot_limit`**
begrenzt die Nuten-Schleife auf den Ausschnitt → Sekunden statt Minuten; Epilog schneidet alles per
**Sektor-Zylinder** (`Part.makeCylinder(angle)` + `common`) zu einem **Tortenstück-Cutaway** über den
Winkelbereich der Wickelköpfe; Export per **`MeshPart.meshFromShape`** grob 0,6 mm — NICHT `exportStl`
default, das produziert Hunderte MB / Mio. Dreiecke; Marker `STL_SAVED:`). `include_core=False` → nur
die Wickelköpfe (alt). (2)
**Blender-Setup-Skript** (`_BLENDER_SCRIPT`, headless) — importiert die STL als **Effector**
(COLLISION), baut **Domain** (LIQUID/FLIP, `resolution_max`), einen **Spritzöl-Kühlring** und
misst Benetzung/Tropfen. **Kühlring-Modell** (statt eines simplen Fallstrahls): ein Rohr-Ring
(Ø `ring_tube_mm`) **am +z-ENDE der Wickelköpfe** (`ring_z = z_tip`, nur der Überhang mit
z>Blechpaket-Stirnfläche `stack_half_mm` wird betrachtet), Radius = Kronen-Außenradius am Ende +
`ring_gap_mm` + Rohr-Radius, als sichtbarer Rohr-Bogen (Kurve+Bevel, Stahl); darauf `nozzle_count`
**Düsen** (INFLOW), die Öl **Richtung Drehachse** spritzen — jeder Strahl **zielt auf die z-Achse auf
Höhe des Wickelkopf-Körpers** (`z_aim`), also radial-nach-innen UND leicht nach unten, damit er die
Leiter trifft statt horizontal über die Kronen zu fliegen. Strahlgeschwindigkeit aus dem **Druck**
`pressure_bar` via Bernoulli `v = Cd·√(2·Δp/ρ)` (ρ=850, Cd=0,8; 3 bar ≈ 21 m/s).
**Voller 360°-Spritzring (`oil.ring_full`, UI `#oil_ring_full` „⭕ Voller Spritzring"):** Ring als
GESCHLOSSENER Kreis (`use_cyclic_u`-Poly-Spline, kein Doppelpunkt bei 0=2π) + Düsen gleichverteilt
über 360° (`k/N` statt `k/(N−1)`); Ziel je Düse wrap-fest über `_crown_target_full` (`_ang_d`
modulo 2π) — liegt beim Keil-Ausschnitt KEIN Kupfer in der Nähe, zielt die Düse synthetisch radial
nach innen auf den Kronenradius (sonst schösse der Strahl quer durch die Maschine auf den fernen
Keil). Die Domain deckt dann den vollen Umfang ab (`_ts` über 2π ⇒ Auflösung verteilt sich auf viel
mehr Raum — UI-Hinweis: Auflösung + Düsenzahl erhöhen); sinnvoll v. a. mit `winding_full`.
**Der Voll-Ring gewinnt auch über die Nahaufnahme** (`_ring_closed = RING_FULL` — sonst zeigte
⭕+Nahaufnahme nur einen Rohrstutzen, „Ring nicht geschlossen"); die Nahaufnahme behält 1 Düse/Kamera.
**Live-Winkel-Skizzen (`_oilDrawAngleFig`, `#oil_angle_fig` in der 🎯 Strahlrichtung-Karte):** DREI
client-seitige SVG-Panels — ① Stirnansicht (Düsen-Versatz/tangentialer Schwenk/Sprühkegel; zeichnet
zusätzlich ALLE Düsen-Öffnungen aus „Anzahl Düsen" verteilt über Bogen bzw. 360° mit je einem kurzen
Radialstrahl-Pfeil), ② Seitenschnitt (axiale Neigung), ③ **Einbaulage/„wo ist unten?"** (Schwerkraft-
Pfeil g, Gehäuse-Umriss, Ablauf, Öl-Weg — folgt `oil_orientation` horizontal/vertikal +
`oil_housing`/`oil_housing_collide`), die per `oninput`/`onchange` der vier Winkelfelder +
`oil_nozzles` + `ring_full`/`winding_full`/`housing*`-Checkboxen + `oil_orientation` live
mitzeichnen (gleiche Vorzeichen-Konvention wie das Blender-Skript: Versatz/Schwenk math. positiv um
die Achse, Neigung + = zur Stirnfläche); aufgerufen auch beim Öffnen des 💧-Tabs (`switchTab`).
**Skizze-↔-Simulation gleiche Basis (Bugfix):** in ② Seitenschnitt liegt der Ring jetzt DIREKT über
der Kronenflanke (gleiches x wie das Ziel) → der Grundstrahl ist bei Neigung 0° **pur radial** (im
Bild senkrecht) — genau die Basis, ab der auch Blender die Neigung rechnet (dort ist der Grundstrahl
nahezu radial). Früher lehnte die Skizzen-Basis ~27° zur Stirnfläche → Skizze und Blender „rechneten
von unterschiedlichen Basen". **x/y/z-Achsen-Triaden** (`axesTriad`, z blau = Motorachse, x rot,
y/r grün; eine Achse ⊙ aus der Ebene) in allen drei Panels: Stirnansicht `front` (z⊙, x→, y↑),
Seitenschnitt `side` (z→, r↑, x⊙), Einbaulage `install_h`/`install_v`. Öl-Stoffwerte
(`use_viscosity`/`viscosity_value`, `surface_tension`) + **Secondary-Particles** (spray/foam/bubble →
Tröpfchen). **Cutaway-Einfärbung:** eine STL-Mesh, Faces nach axialer Position (|z|>Stirnfläche =
Wickelkopf-Überhang → Kupfer, sonst Kern → Stahlgrau). **Domain fokussiert auf das +z-Ende**
(Wickelkopf-Überhang + Ring, NICHT bis zur Achse — sonst zu groß/grob) MIT **Ablaufraum nach unten**
(`dz_lo = z_stack_end − 1·Überhang`), damit das Öl sichtbar über die Wickelköpfe runterläuft statt am
Aufprall sofort zu zerstäuben und die offene Domain zu verlassen; **offene Ränder**
(`use_collision_border_*=False`, Splash verlässt die Domain statt „Öl-Bleche" an den Wänden zu bilden)
+ Boden-**Outflow**-Drain; **Drain/Düsen-Objekte `hide_render=True`** (Sim-Hilfsobjekte).
**Transparentes Motorgehäuse (`oil.housing`/UI `#oil_housing`, Default an, `housing_wall_mm`
Default 4):** ein durchsichtiges, **beidseitig geschlossenes** Voll-Ring-Gehäuse („Dose",
`end_fill_type='NGON'`-Deckel + Solidify) rund um Rotor/Stator, Wand `HOUSING_WALL` (Solidify
nach außen), axial von `min(zmin,−STACK_HALF)` bis `z_tip+gap` (die Wickelköpfe liegen darin) +
ein **sichtbarer Ablauf-Stutzen** an der schwerkraft-tiefsten Seite (−y horizontal / −z vertikal).
**GENAU EINE Hülle** (Bugfix „mehrere kollidierende Gehäuse"): der Innenradius `R_hous_in =
max(0,5·Stator-Ø, r_ring+3·tube_r)` umschließt Stator UND Spritzring — die frühere **zweite,
weitere „Bulge"-Schale** über dem Ringkanal (`R_bulge`, wenn der Ring über den Stator-Ø ragte)
wirkte als ineinander steckender zweiter Zylinder wie mehrere kollidierende Gehäuse und ist
ENTFERNT. `R_hous_in` bleibt der Innenradius, an dem Kollisionswand/Domain enden. Glas-Material
`_glass` mit **Alpha 0,14** (0,045 war im Video unsichtbar → „Gehäuse scheint nicht geschlossen").
**Kollisionswand (`oil.housing_collide`/UI `#oil_housing_collide`, Default AN):** das Gehäuse bekommt einen
Fluid-EFFECTOR (COLLISION) — das Öl wird am Glas **gefangen**, läuft innen herunter und wird an der
**Gehäuse-tiefsten Stelle** entfernt: die Domain wird dazu bis zur Gehäuse-Innenwand in Schwerkraft-Richtung
aufgezogen (`_haus_col`/`R_hous_in`: horizontal `Dymin ≤ −(R+Wand)` + x-Breite; vertikal `dz_lo` bis zum
Boden-Deckel + radial bis zur Wand — größere Domain ⇒ UI-Hinweis Auflösung erhöhen) und der **OilDrain-Outflow
an die Gehäuse-tiefste Stelle verlagert** (horizontal: schmale Lachen-Box innen am Glas-Boden `y=−R_hous_in`
entlang z; vertikal: flache Box auf dem Boden-Deckel). In der Nahaufnahme (`CLOSEUP`) bleibt die fokussierte
Domain (kein `_haus_col`). **OHNE Collide = alte Sichtwand:** keine Kollisions-/Bake-Kosten, fokussierte Domain,
das Öl „verschwindet" sichtbar an der Domain-Grenze mitten im Gehäuse. In `PREVIEW` mitgezeichnet. Benetzung
wird NUR gegen die Wickelkopf-Überhang-Vertices gemessen (sonst verwässern die Kern-Vertices den
%-Wert). Emitter ≥`1,2·voxel` (1-mm-Bohrung ist sub-voxel). Schneller Strahl braucht mehr Substeps
(`timesteps_max`, adaptiv/CFL) sonst tunnelt das Öl.
**Einbaulage + Nahaufnahme** (`orientation` `horizontal`(Standard)/`vertical`, `closeup`): bei
**horizontal** (Motorachse waagerecht = übliche Einbaulage) wird der Wickelkopf-Sektor um die z-Achse
nach **+y (oben)** gedreht (`wh.rotation_euler`), die **Schwerkraft** ist `(0,−9,81,0)` (quer zur
Achse) und Domain-Ablaufraum + Boden-Outflow liegen an der **−y-Fläche** → das Öl läuft seitlich über
die Wickelköpfe ab; bei **vertical** bleibt die alte Geometrie (Schwerkraft −z, Ablauf −z entlang der
Achse). `closeup` erzwingt **1 Düse** und eine **Kamera-Nahaufnahme** (schräg außen-oben) auf den
Auftreffpunkt; ohne `closeup` die 3/4-Übersicht mit allen Düsen.
UI: Karte „🎥 Darstellung & Einbaulage" (`oil_orientation`/`oil_closeup`).
**Schnittdarstellung durch eine Düse (`oil.section_cut` + `oil.section_cut_noz` 1-basiert, UI
`#oil_section_cut`/`#oil_section_noz`):** Schnittebene durch die **Motorachse (z) UND den
Austrittspunkt der gewählten Spritzbohrung** (Azimut θ0 aus `noz_angles`, in der Düsen-Schleife
gesammelt); ein Halbraum-`SectionCutter`-Quader (um ε=0,1 mm aus der exakten Achsen-Ebene versetzt —
koplanare NGON-/Solidify-Flächen erzeugen sonst Boolean-Splitter) wird per Boolean-DIFFERENCE von
**allen** Anzeige-Festkörpern abgezogen: **jedem `_parts_obj`-Bauteil** (die STL kommt als getrennte
Teile winding/rotor/stator/shaft/magnets — nur `wh` zu schneiden ließ den Kern ganz), dem Ring
(Kurve → `convert(target='MESH')` vorher), Gehäuse-Schalen und `Nozzle_*`/`JetLine_*` (der gewählte
Stutzen liegt IN der Ebene → Bohrung längs halbiert sichtbar). Kamera senkrecht auf die Ebene
(Ziel = Motorachse Mitte, explizite Basis X_cam=+z/Y_cam=radial/Z_cam=n — `_cam_up` wäre bei Düse
„oben" degeneriert). **Schnitt + Nahaufnahme (`closeup`)** = „rechtes oberes Viertel": Bild unten
von der z-Achse begrenzt, radial bis über den Spritzring, axial etwas Blechpaket (Rotor/Stator) +
Wickelkopf/Ring-Ende — die normale tangentiale Closeup-Kamera stünde in der weggeschnittenen
Hälfte und passt nicht zum Halbraum-Schnitt; Basisdistanz **1.6** (dichter auf die Wickelköpfe,
Nutzerwunsch) statt 2.2. **Schnitt-Zoom (`oil.section_zoom`, UI `#oil_section_zoom` 0,5–4×):**
`cam_d /= SECTION_ZOOM` in Voll- UND Nahansicht des Schnitts (>1 = dichter). **Zoom-Anker ist der
WICKELKOPF, nicht die Motorachse** (`_sec_tgt`): das Kameraziel liegt bei 1× weiter auf der Achse
(Übersicht unverändert), rutscht aber mit steigendem Zoom auf die Wickelkopf-/Ring-Mitte in der
Schnittebene zu — `room = 0,34·cam_d − 0,55·_wh_sz` ist der erlaubte Abstand des Ziels von der
Wickelkopf-Mitte, `_wh_c`/`_wh_sz` = radiales Band (Kronen-Innenradius … über den Spritzring) ×
axiales Band (Blechpaket-Ende … über Kronen-/Ring-Ende) aus den STL-Überhang-Vertices. Ohne das
zoomte man auf die Welle und der für die Spraybildung interessante Wickelkopf lief aus dem Bild
(Nutzer-Beanstandung). **Boolean-Robustheit (kritisch):** die STL-Teile
(v. a. die Hairpins, Beinahe-Berührungen/Doppel-Dreiecke) sind NICHT mannigfaltig — EXACT braucht
`use_self` + `use_hole_tolerant`, sonst „explodiert" der Schnitt (WindingHead-BBox ~4 m, kupfer-
farbener Nebel füllte das ganze Bild); zusätzlich ein **BBox-Wächter** in `_cut` (Halbraum-
DIFFERENCE kann nur verkleinern ⇒ BBox-Wachstum >1,5× = gescheitert → FAST probieren → sonst
Bauteil ungeschnitten lassen). Kamera-/Objekt-BBoxen werden als `OIL_STAGE:cam/obj`-Zeilen
geloggt (Debughilfe für „Bild zeigt nichts"). Die **Fluid-Domain wird NICHT geschnitten** (Öl/Strahl voll sichtbar) und die
**Benetzungs-Metrik nimmt bei aktivem Schnitt das BASIS-Mesh** (`wh.data` statt der evaluierten,
halbierten Mesh) → Kennwerte bleiben mit ungeschnittenen Läufen vergleichbar. Wirkt auch in der
🔍 Vorschau (verifiziert: echter Längsschnitt mit halbierter Welle + Ringrohr-Querschnitt).
**Düse auf echten Hairpin abgestimmt + sichtbarer Kupfertreffer** (`_crown_target`): jede Düse (die eine
in der Nahaufnahme, sonst je Düse) wird auf einen **realen Kronen-(Kupfer-)Punkt** aus den STL-Überhang-
Vertices (`_ovinfo`) gesetzt — größter Radius, Zielhöhe **knapp UNTER der Kronenspitze** (`z_hit = ring_z
− 1,2·tube_r`, Kronen-**FLANKE**); der Strahl zielt **radial nach innen durch** den Punkt (`0.6·tgt`) und
**landet AUF dem Leiter** (verifiziert: Öl legt sich über die Kronen, `wetted_mean` 0,64→1,53 %). Zwei
frühere Fehlschläge: median-z-Ziel ⇒ Richtung ≈ −z axial vorbei (`wetted 0 %`); Apex GENAU auf Düsenhöhe
⇒ halber Sprühkegel fliegt über die Spitze. Nahaufnahme: Düse UND Kamera teilen `close_th`/`close_tgt`
(kein Winkel-Mismatch), Kamera `cam_d=2.2·span` von außen-oben (nicht enger — sonst OD-Zähne). Der
**Keil-Ausschnitt** wird nach **radialem Band** eingefärbt (Welle/Rotoreisen/Stator, Radien via cfg) +
Kupfer am Überhang. **Zeitlupe** (`oil.slowmo` 1–50, UI `#oil_slowmo` bis 50× Ultra): cfg
`time_scale = 1/slowmo` → Mantaflow `ds.time_scale` — weniger Sim-Zeit pro Frame, das Video (feste fps)
zeigt Strahlflug/Aufprall/Tröpfchen als Slow-Motion; Rechenzeit/Frame gleich, realer Zeitausschnitt
kürzer. **Speicherfunktion:** `_persist` legt `results.json` **an** wenn sie fehlt (Öl-Lauf ohne
vorherige Analyse ging sonst verloren); `load_saved(project_dir)` lädt den Lauf zurück (Chart-Dateien →
base64, `video`-Flag = Existenz von `frames_oil/anim.mp4`) → `GET /project/<id>/oilspray`; UI-Knopf
**„📼 Gespeicherten Lauf laden"** + stilles Auto-Laden beim Öffnen des 💧-Tabs (`switchTab('oil')`,
nur wenn nichts läuft/angezeigt). Alter **Mantaflow-Cache** (`blendcache_oil`) wird je Lauf gelöscht
(sonst stale Bake bei geänderten Einstellungen). **Video-Zoom** (`_oilInitZoom`, reine Frontend-Lupe):
Mausrad zoomt (bis 8×, CSS-Transform), Ziehen verschiebt NUR wenn gezoomt (bei 100 % bleiben die
Video-Controls bedienbar), Doppelklick/⟲ reset; 🔍±-Knöpfe unter dem Video. **Domain-Auflösung bis
1000** (`RES_RANGE=(24,1000)`, UI `#oil_res` max 1000 — Kosten ~kubisch, >512 **RAM-kritisch** (OOM →
leerer Bake → schwarzes Video), Warnhinweis im Hilfetext; nur mit fokussierter Domain + wenigen Frames sinnvoll).
**Bauteil-Häkchenlisten + Ansicht (`oil.show`/`oil.cut`/`oil.view_mode`, `build_winding_head_stl_script(
components=,cut=,view_mode=)`):** zwei Listen — **👁 Anzeigen** (welche Bauteile gebaut werden →
gen*-Flags: Wickelkopf/Rotor/Stator/Welle/Magnete) und **✂ Schneiden** (welche davon aufgeschnitten
werden). Ansicht **Ausschnitt** (Keil, `common(_wedge)` — geschnittene Bauteile auf das Tortenstück
reduziert, Rest voller Ring) vs **Gesamt** (voller 360°-Kern, geschnittene Bauteile mit `cut(_wedge)`
= herausgeschnittener Cutaway). Der **Wickelkopf wird IMMER nur über den Ausschnitt** gebaut
(`hairpin_slot_limit`, Rechenzeit); der Kern ist ohnehin ein voller Ring und wird getrimmt.
`_classify` ordnet FreeCAD-Objekte (Shaft/Rotor/Stator/Magnet*/Pin_*·Coils) den Keys zu.
**Zeitlupe bis 500×** (`slowmo` 1–500 → `time_scale=1/slowmo`, untere Klemme jetzt `0.001`).
**⚡ Schnelle Darstellung** (`oil.fast`): Workbench-Engine + weniger Substeps + KEINE
Sekundärpartikel → grobe, schnelle Vorschau. **Strahlrichtung justierbar** (`jet_tilt_deg` axial,
`jet_yaw_deg` tangential, um den echten `_crown_target`-Grundstrahl gedreht → trifft die
Wickelköpfe weiterhin) + **🔴 Ziellinie** (`show_jet_line` → leuchtende `JetLine_*`-Zylinder je Düse
zeigen im Video, wohin der Strahl trifft). **Neigungs-Vorzeichen (Gotcha, 2026-07-23 gefixt):**
Konvention wie die UI-Skizze — POSITIVE Neigung = zur Blechpaket-Stirnfläche (−z); die positive
Drehung um die lokale Tangente kippt den radial-einwärts-Strahl aber nach +z (k×v=+z), daher dreht
das Blender-Skript mit **`Rotation(-JET_TILT, …)`** (vorher +JET_TILT ⇒ Skizze und Modell zeigten
entgegengesetzt). **Feste Kamera-Ansichten (`oil.cam_view`, UI `#oil_cam_view`
auto/wh_hero/top/front/section):** **„schräg oben auf die Wickelköpfe" (`wh_hero`)** — 3/4-Blick
von außen-oben näher an den Wickelkopf-Überhang (Ziel = Mitte Blechpaket-Ende…Kronen-/Ring-Ende,
horizontal: Kamera hoch +y zum +z-Ende, Bild-Oben=Motorachse `_cam_up_ovr='Z'`); „von oben"
(entgegen der Schwerkraft; horizontal ⇒ Kamera +y, Bild-Oben = Motorachse via `_cam_up_ovr='Z'`)
und „von vorne" (Stirnansicht, Kamera am +z-Ende, Blick −z, `_cam_up_ovr='Y'`; vertikal fällt
„oben" mit „vorne" zusammen) — überschreibt NUR die Kamera (Nahaufnahme/Schnittkörper bleiben
wie eingestellt, die Schnitt-Kameramatrix wird bei aktiver wh_hero/top/front-Ansicht übersprungen),
Drehteller orbitet um die Override-Oben-Achse. **Gotcha (2026-07-28 gefixt, „schwarzes Video"):**
`wh_hero` ist eine SCHRÄGE 3/4-Ansicht (Kamera oben-seitlich versetzt) und MUSS ihr Ziel per
`_track_quat(cam_tgt−cam.location,'-Z',_cam_up)` anpeilen. `wh_hero` setzt zwar `_cam_up_ovr='Z'`,
darf aber NICHT in die achsparallele „von oben"-Explizit-Rotationsmatrix (Blick strikt −y) fallen —
sonst schaut die schräg-hoch stehende Kamera waagerecht ÜBER die Geometrie hinweg → **leeres/
schwarzes Bild** (verifiziert: Frames RGB≈15–23). Die Explizit-Matrix gilt nur für `top`/`front`;
`wh_hero` behält die `_track_quat`-Rotation (der `_cam_up_ovr`-Block überspringt weiterhin die
Schnitt-Kameramatrix). Reproduzierbar über `preview_oilspray` (gleiche Kamera, ohne Bake).
**„section" = Schnitt-Orientierung OHNE Schnitt** (`_SECTION_CAM = SECTION_CUT or CAM_VIEW=="section"`):
dieselbe Section-Kamera (senkrecht auf die Ebene Motorachse↔`SECTION_NOZ`-Düse, `SECTION_ZOOM`- und
`CLOSEUP`-abhängig wie beim echten Schnitt) UND dieselbe explizite `_radc`/`_nrmc`-Bild-Oben-Basis
(`elif _SECTION_CAM:`), aber der Boolean-Cut-Block (`if SECTION_CUT:`) läuft NICHT → Wickelkopf-Ansicht
in Schnitt-Blickrichtung, Motor ungeschnitten (Nutzerwunsch). **🔍 Zwischenansicht/Vorschau (`preview_oilspray`,
`POST /oilspray/preview`, `cfg["preview"]`):** rendert VOR dem teuren Bake EIN Standbild — nur
Geometrie + Düsen + Strahl-Ziellinien (Blender-Skript `if PREVIEW:` überspringt `bake_all` + Metrik/
Frame-Loop, blendet die leere Domain aus, `sys.exit(0)` nach `OIL_PREVIEW:`; `SHOW_JET_LINE` erzwungen,
Workbench+fast). Eigene isolierte `oilspray_preview/`-Arbeitsdateien (berührt weder `frames_oil` noch
Bake-Cache noch `results.json`); teilt `_oil_state` mit dem Voll-Lauf. UI: Knopf „🔍 Vorschau
(Strahllinien, ohne Bake)" (`startOilPreview` → `_pollOil` verzweigt bei `result.preview` auf
`_renderOilPreview`); `_oilBuildPayload` ist der geteilte Payload-Builder für Voll-Lauf + Vorschau.
**Drehteller-Vorschau (`preview_turns`, UI `#oil_pv_turns` 1/12/24/36):** >1 ⇒ das Blender-Skript
orbitet in der PREVIEW-Schleife die Kamera um `cam_tgt` um die Motorachse (Kamera-Oben-Achse `_pv_up`
= Welt-Y horizontal / Welt-Z vertikal, `Matrix.Rotation`) und rendert N Winkel `preview_%03d.png` in
`preview_dir` (Marker `OIL_PREVIEW:` je Bild + `OIL_PREVIEW_N:`); `preview_oilspray` sammelt sie zu
`out["images"]` (base64-Liste, `image`=erstes, `turns`=N). Der Browser lässt das gerenderte Standbild
**drehen** (`_oilInitTurntable`: Ziehen/Touch + Slider blättert clientseitig durch die vorab
gerenderten Winkel — reines Frontend, kein Bake). 1 = einzelnes Standbild (alt).
**Blickrichtung „Unten" + Koordinatensystem + Materialien/Glättung (`view_down`/`show_axes`/`material`/
`smooth`/`oil_transparency`):** die **Unten-Achse** (`view_down` auto/±x/±y/±z, UI `#oil_view_down`) dreht die
**Kamera** — sie setzt die Kamera-Oben-Achse (`_up_axis_str`→`_cam_up`, `_DOWN2UP`) UND die Drehteller-Orbit-
Achse (`_UP2VEC[_cam_up]`); rein Blickrichtung, die Schwerkraft/Physik steuert weiter `orientation`. Ein
**Koordinatensystem** (`SHOW_AXES`, in der Vorschau immer an, sonst `#oil_show_axes`) blendet emissive XYZ-Pfeile
mit Beschriftung an der Modell-Ecke ein (X rot/Y grün/Z blau, Z=Motorachse) → Orientierung im drehbaren Bild.
**Materialien in der Vorschau** (`material`, `#oil_material`): rendert die Vorschau mit EEVEE (Kupfer/Stahl/
transluzentes Öl) statt flachem Workbench; **Shade Smooth** (`smooth`, Default an, `_smooth()` = `shade_smooth`
+ `shade_auto_smooth`-Winkel, Fallback per-Polygon) lässt die Netzfacetten auf Kronen/Rohr verschwinden;
**Öl-Transparenz** (`oil_transparency` 0..1 → `OIL_ALPHA`, EEVEE `use_screen_refraction`+SSR). Im Drehteller
folgt das Fülllicht der Kamera (jede Seite beleuchtet). **Einbaulage sichtbar** (`_cam_up` folgt `view_down`,
auto = 'Y' horizontal / 'Z' vertikal → die Motorachse steht im vertikalen Fall aufrecht, das Öl läuft der Achse entlang ab).
**Darstellungs-Presets + Rechen-Pakete (`ema_oilspray.save_preset`/`list_presets`/`delete_preset`,
Store `~/cae_projekte/_oilspray/presets.json`):** eine benannte 💧-Darstellung = der KOMPLETTE
oilspray-Payload (`_oilBuildPayload`, also Ausschnitt/Öl/Kamera/Auflösung …). Server `GET|POST
/oilspray/presets` + `POST /oilspray/presets/<id>/delete`. UI-Karte **„💾 Darstellungen & Rechen-
Pakete"** (`oilSavePreset`/`oilRefreshPresets`/`oilDeletePreset` + Häkchenliste): mehrere ausgewählte
Presets gehen als **Paket** über `enqueueJobs` (Typ `oilspray`) in die Server-Job-Warteschlange
(`ema_jobs`) und laufen nacheinander durch (auch bei geschlossenem Browser → Tab ⏳ Jobs) — „Berechne
Darstellung 1, 5, 6". Gate: `test_oilspray.py` `test_presets_store_roundtrip`.

**Auto-Varianten-Store (`oilspray_runs/<id>/`):** jeder fertige Lauf wird AUTOMATISCH als eigene
Variante (Video + Charts + `run.json`) abgelegt (`_autosave_variant`), sodass ein neuer Lauf die
vorherigen NICHT überschreibt; `list_saved_runs`/`load_saved_run`/`saved_run_video`/`delete_saved_run`
+ Server `/project/<id>/oilspray/saved(/<rid>(/video|/delete))`, UI-Karte „🎞 Gespeicherte Läufe"
(`refreshOilVariants`/`loadOilVariant`/`deleteOilVariant`, Variante lädt mit eigenem `video_src`).
**Damit das Öl DÜNNFLÜSSIG spritzt + Tröpfchen bildet (statt als Gel-Klumpen zu hängen — Nutzer-
Beanstandung), drei Hebel:** ① **dünnflüssiges Öl per Default** (`viscosity≈0,004`) — der **Mantaflow-
Viskositätslöser läuft NUR bei zähem Öl `VISC>0,02`** (ein aktiver Löser macht selbst kleine Werte
gelartig → Klumpen). ② **Moderate Oberflächenspannung** (`surface_tension≈0,01`): hoch genug für
Tröpfchenbildung beim Auftreffen, niedrig genug dass sich der Strahl nicht sofort zur einen Kugel
zusammenzieht (0,03 ballte ihn zu, 0,003 verschmierte ihn film-/rope-artig ohne Tropfen). ③
**Sichtbarer Düsenstutzen:** je Düse ein kleiner Stahl-Zylinder radial nach innen am Ring, der Emitter
sitzt an der **Stutzen-Mündung** (`r_emit=r_noz−stub_len`) → das Öl tritt sichtbar aus einer Bohrung aus
(Emitter-Würfel selbst `hide_render`). **Scope-Ehrlichkeit (bewusst NICHT weiter getrieben):** bei
1-mm-Düse + 3-mm-Ringspalt ist der freie Strahl sub-pixelig/kurz; ein „gestochener" Laser-Strahl bräuchte
sehr hohe RES (rechenintensiv, Nutzer ist rechenleistungsbegrenzt). Ein Versuch mit *fokussierter*
Nahaufnahme-Domain (eng um den Strahlweg für feine Zellen) wurde **verworfen** — die offenen Ränder ließen
den schnellen Strahl sofort aus der kleinen Domain austreten (Öl erreichte den Leiter nicht mehr); die
weite Domain lässt die Tropfen dagegen fliegen + auf den Leitern landen.
**Bäckt** (`fluid.bake_all`), rendert je Frame und misst **Benetzung** (KDTree Effector-Vertices ↔
Liquid-Vertices im Nahband) + **Tropfenzahl** (Mesh-Inseln via bmesh) → `OIL_METRICS:<json>`, plus
eine **Abdeckungs-Heatmap** (Effector nach kumulierter Benetzung emissiv eingefärbt). **Leer-Bake-
Wächter (Gotcha „großer Quader statt Spray"):** die Domain trägt das (amberne) Öl-Material; produziert
der FLIP-Bake für einen Frame KEIN Fluid (Bake fehlgeschlagen — z. B. Domain durch Kollisions-Gehäuse/
vollen Ring + hohe Auflösung zu groß → OOM/Timeout —, Auflösung zu grob für die Düse, oder Lauf während
des Bakes abgebrochen), rendert Blender die **nackte Domain-Würfel-Mesh** = ein großer amberner Quader
statt Spray. Deshalb wertet der Frame-Loop (BEIDE Skripte, oilspray + `ema_spraytest`) das Fluid-Mesh
**vor** dem Render aus und setzt `dom.hide_render = (len(vs)==0)`; ist der Bake über ALLE Frames leer
(`_liquid_total==0`), meldet er das laut (`OIL_STAGE:⚠ Bake hat KEIN Öl erzeugt …`) statt still den
Würfel zu zeigen. **Unter-Auflösungs-Wächter (Gotcha „Ölstrahl nicht sichtbar"):** der Freistrahl
braucht ≥~2 Zellen über der Bohrung, sonst bildet der FLIP-Löser kein zusammenhängendes Öl-Mesh und der
Strahl „verschwindet" (häufigste Falle: die **Kollisionswand 🧱** zieht die Domain bis zur Gehäuse-
Innenwand auf → grobe Voxel bei gleicher Auflösung; verifiziert: 260-mm-Stator, 🧱 an, RES 260, 1-mm-Bohrung
⇒ Voxel ≈ 0,98 mm ⇒ Strahl ~1 Zelle; 🧱 aus ⇒ fokussierte Domain, Voxel ≈ 0,23 mm ⇒ ~4 Zellen). BEIDE Skripte
(oilspray + `ema_spraytest`) berechnen beim Domain-/Düsen-Setup `_jet_cells = Bohrungs-Ø / voxel` und melden
bei `<2` **früh** (vor dem Bake) laut `OIL_STAGE:⚠ Strahl unter-aufgelöst …` mit konkreter Abhilfe (🧱 aus /
Nahaufnahme / Auflösung erhöhen — im oilspray-Skript kontextabhängig aus `_haus_col`/`CLOSEUP`); die Kennwerte
`jet_cells`/`voxel_mm`/`jet_underres` wandern zusätzlich ins Ergebnis (`OIL_METRICS`), und `_renderOil`
zeigt bei `jet_underres` ein Warn-Banner oben im Ergebnis. Gate: `test_oilspray.py`/`test_spraytest.py`
(`Strahl unter-aufgelöst` + `jet_underres`). **Live-Auflösungs-Empfehlung (`_oilRecommendRes`, Hint
`#oil_res_hint`):** aus Bohrungs-Ø + Stator-Ø + 🧱/Nahaufnahme rechnet der 💧-Tab clientseitig
`Voxel ≈ 2·halbe-Domain-Spanne/RES` (Spanne ≈ ½·Stator-Ø mit 🧱, sonst ~0,13·Stator-Ø fokussiert)
und empfiehlt `RES ≥ 2·Spanne·3/Bohrung` für ~3 Zellen; ist das mit 🧱 selbst bei 512 unmöglich, rät
der Hint zu **🧱 aus / Nahaufnahme** (der wirksamere Hebel). Ausgelöst per `oninput` von
`oil_nozzle_d`/`oil_res` + `onchange` von `oil_housing`/`oil_housing_collide`/`oil_closeup` und aus
`_oilDrawAngleFig`. (3) `blender_runner.run_blender_script` führt es
gestreamt aus (Marker `OIL_STAGE/OIL_FRAMES/OIL_METRICS/OIL_DONE`, Abbruch via `abort_current`).
(4) Frames → `frames_oil/anim.mp4` (ffmpeg, reuse `ema_em3d._encode_video`), Kennwert-Charts
(matplotlib), `results["oilspray"]` schlank in `results.json` gemergt (`_persist`, ohne base64).

**Gotcha — Blender-Build (kritisch):** Das Ubuntu-**`apt`-Blender** linkt gegen System-libpython →
Mantaflow stürzt headless mit `PyImport_AppendInittab() may not be called after Py_Initialize()`
ab (Fluid-Sim unbrauchbar). `blender_runner._find_blender()` bevorzugt daher einen **portablen
blender.org-Build** (`~/blender_portable/blender-*/blender`, bringt eigenes Python mit; bäckt
korrekt) vor `/usr/bin/blender`; `$EMA_BLENDER` überschreibt. `BLENDER_OK` ist **False beim reinen
apt-Build** → Server `/oilspray` 503t mit Install-Hinweis. Getestet: 4.2.9 LTS. **Weitere Gotchas:**
Blender 4.2 hat EEVEE in **`BLENDER_EEVEE_NEXT`** umbenannt → das Skript löst die Engine gegen die
echte Enum auf (`_pick_engine`); `KDTree.find` liefert **`(position, index, distance)`** (nicht
index zuerst); **Bake ist CPU-gebunden** (GPU nur beim Rendern). Server: `/oilspray` (503 wenn kein
taugliches Blender), `/oilspray/status`, `/oilspray/abort`; Video über `project_video`
(`video_subdirs["oil"]="frames_oil"`). UI: Tab **💧 Spritzöl-Kühlung** (`panel-oil`, `startOilspray`/
`_pollOil`/`_renderOil`) mit Ausschnitt-/Öl-/Auflösungs-Feldern + Scope-Grenze-Hinweis. Test:
`test_oilspray.py` (Skript-Generierung/Marker/Charts/Persist ohne Blender/FreeCAD).

### Quantitative Spritzöl-Kühlung (OpenFOAM VOF / interFoam) — `ema_cfd.py` / `openfoam_runner.py`

Eigenständiger On-Demand-Pfad **neben** dem qualitativen Mantaflow-💧 (Details in der File-Map-
Zeile `ema_cfd.py`). Auf DEMSELBEN Wickelkopf-Ausschnitt läuft eine echte VOF-Zweiphasenströmung
(Öl/Luft, `interFoam`) → benetzte Fläche %, Filmverteilung und ein daraus abgeleiteter **effektiver
Wärmeübergangskoeffizient (HTC)**. Bei gewählter Ölkühlung speist der HTC über `ema_pipeline` das
LPTN-Thermikmodell (`ema_thermal`, direkter Wicklung→Kühlmittel-Pfad `G_w_cool`, opt-in) — die
Motortemperaturen folgen dann dem gerechneten Spray statt dem pauschalen Preset-`h_eff`. Spiegelt
exakt die Elmer-3D-Architektur (Subprozess-Wrapper `openfoam_runner` wie `elmer_runner`, threaded
Server-State `_cfd_state`, `/cfd`-Routen, Job-Typ `cfd`, Tab **🌊 OpenFOAM (quant.)**). **Scope-
Ehrlichkeit (steht im UI + Bericht):** `interFoam` ist ISOTHERM — die Strömung/Benetzung ist
gerechnet, der HTC ist ein **korrelationsbasierter Kennwert** (Prallstrahl-Nusselt, Stufe 1), KEIN
aufgelöstes Temperaturfeld; ein voll konjugierter HTC (CHT, `chtMultiRegionFoam`) wäre die Folgestufe
im gleichen Gerüst. Verifiziert: End-to-End auf einem synthetischen STL (blockMesh→snappyHexMesh→
interFoam→foamToVTK→Benetzung/HTC) läuft mit OpenFOAM v2406.

**3D-Öloberfläche im Browser (gerechnetes VOF-Video + vtk.js-Viewer, wie 🧲 3D-Feld):** interFoam
schreibt je Schreibzeitpunkt das Volumen (`VTK/cfd_case_<N>/internal.vtu`, `alpha.oil`+`U` als
Punkt-/Zelldaten). Daraus wird — physikalisch gerechnet, im Gegensatz zum qualitativen Mantaflow-💧
— die **Öl/Luft-Grenzfläche als Isofläche `alpha.oil=0.5`** getract (`_oil_isosurface` via
`vtkContourFilter`, Punkt-Skalar `Umag`=|U|) und: ① je Zeitschritt offscreen mit **fester Kamera**
(aus den Wickelkopf-Bounds) + **fester |U|-Skala 0…jet_v** gerendert (`_cfd_video`) → `frames_cfd/
anim.mp4` (Strahlflug/Aufprall/Filmablauf; reuse `ema_em3d._encode_video`), ② der letzte Zeitschritt
als **schlanke float32-.vtp** exportiert (`export_browser_cfd` → `<projekt>/cfd/cfd_oil.vtp` +
`cfd_solid.vtp` = Wickelkopf-Wand mit Benetzung; `_lean_scalar_poly` behält EIN Skalar, `ema_em3d.
_write_vtp` schreibt vtk.js-lesbar). `run_cfd` legt beide + `video:bool` ins Ergebnis (NICHT
persistiert — transiente Case-Pfade, `_persist_cfd_summary` strippt `oil/solid_vtp_path`; nur das
`video`-Flag bleibt). Server: **`GET /cfd/vtp?part=oil|solid`** (aus `_cfd_state["result"]`, wie
`/em3d/vtp`) + `GET /project/<id>/video/cfd` (`video_subdirs["cfd"]="frames_cfd"`). UI (`_renderCfd`):
inline **`<video>`-Player** (autoplay/loop/muted) + Knopf **„🧊 Im Browser ansehen (3D)"** →
**`_cfdViewer`** (selbst-enthalten, teilt nur `_loadVtkJs`/`_e3Percentiles` mit dem em3d-Viewer):
Öl-Isofläche nach |U| eingefärbt (Blau→Bernstein→Rot) + halbtransparent über der opaken Kupfer-
Wickelkopf-Oberfläche (Depth-Peeling), Öl-Transparenz-Slider `_cfdOilOpacity`. Der Viewer lebt aus
dem In-Memory-`_cfd_state` (wie em3d-Nicht-gespeicherte-Läufe); das Video liegt persistent als Datei.
Payload-Flag `cfd.make_video` (Default an). Test: `test_cfd.py::test_isosurface_and_browser_vtp`
(synthetisches foamToVTK → Isofläche + 2 float32-VTPs, vtk-gated, ohne OpenFOAM).

### Spritzoel als Lattice-Boltzmann (FluidX3D, GPU) — `ema_fluidx3d.py` / `fluidx3d_runner.py`

**Dritter Loeser auf demselben Spritzoel-Fall**, neben dem qualitativen Mantaflow-Pfad
(`ema_oilspray`) und dem quantitativen VOF-Pfad (`ema_cfd`). Er rechnet die freie
Oberflaeche als Lattice-Boltzmann auf der GPU und loest dabei die Duesenbohrung
tatsaechlich auf — die Stelle, an der der Mantaflow-Pfad bei 1-mm-Duesen an seine
Grenze kommt („Strahl unter-aufgeloest"). Die Einstellungen kommen aus **demselben**
`oil`-Satz wie 💧 und 🌊 (`_fx3dBuildPayload` baut auf `_oilBuildPayload` auf); ein
zweiter Satz Spritzoel-Felder waere die Stelle, an der die drei Loeser auseinander-
laufen, ohne dass es jemand merkt.

**Gemessen am Probelauf 12.09.2026** (RTX 3090, Wickelkopf-STL einer 305-mm-Maschine):
9,0 Mio. Zellen (208³) belegen **572 MB** und rechnen **10,4 ms Realzeit in 11,3 s**
bei **9.526 MLUPS** (2,9 TB/s effektiv), Massenerhaltung **−1,1 %** ueber 12.000
Schritte; der Strahl trifft nach 2,6 ms, die benetzten Zellen am Kupfer wachsen
0 → 763 → 880. Zum Vergleich: derselbe Fall ist im Mantaflow-Pfad ein CPU-Bake.

**Drei Grenzen, jede gemessen — sie tragen je eine Entwurfsentscheidung:**

1. **Die ganze Maschine geht nicht.** Ein 287-mm-Wuerfel bei 3 GB ergibt 0,94 mm je
   Zelle, die 1-mm-Bohrung waere **1,06 Zellen**. Drei Zellen darueber bei voller
   Maschine hiessen 1007³ = 1,0 Mrd. Zellen ≈ **65 GB** auf einer 24-GB-Karte.
   Deshalb rechnet das Modul grundsaetzlich ein **Fenster** um EINE Duese — nicht
   als Sparmassnahme, sondern weil die Alternative nicht existiert.
   `vollmaschine_kosten` rechnet die Zahl je Auslegung aus, statt sie zu behaupten,
   und sie steht in jedem Ergebnis und in der Maske.
2. **Es gibt keinen Dauerstrahl.** `mass` — die Erhaltungsgroesse des Freiflaechen-
   loesers — hat **keinen Wirtspuffer** (`lbm.cpp:149`, `allocate_host=false`), und
   ein `TYPE_E`-Rand traegt keine Masse in die Grenzflaeche ein: gemessen **1,94 mm³**
   Oel nach 12.000 Schritten gegen 21,8 eingesetzte, also 0,5 % des Duesenstroms.
   Gerechnet wird deshalb ein **Oelstoss** — die Saeule steht zum Zeitpunkt 0 in
   freier Luft **ausserhalb** des Spritzrings und fliegt los. Der erste Versuch legte
   sie nach INNEN, und dann lagen schon zum Zeitpunkt 0 dreizehn Zellen am Kupfer:
   das ist kein Strahl, sondern ein vorgefuellter Leiterzwischenraum
   (`test_saeule_startet_ausserhalb` nagelt das Praedikat fest). Weil die Saeule
   Platz hinter der Muendung braucht, geht ihre Laenge in die **Fensterlage** ein;
   reicht das Fenster nicht, wird der Stoss gekuerzt und das **gesagt**.
3. **Isotherm.** `SURFACE` und `TEMPERATURE` sind in keinem der 40 mitgelieferten
   Faelle kombiniert. Kein Temperaturfeld, kein Waermeuebergang — dieselbe Grenze wie
   `interFoam`. Dieser Pfad ersetzt den **qualitativen** 💧-Pfad, **nicht** `ema_cfd`,
   aus dem der HTC kommt.

**Die Fensterlage kommt aus der Geometrie, nicht aus einer Zahl** (`fenster_bestimmen`).
Der erste Probelauf setzte sie nach Augenmass auf z = 98 mm und traf die **geraden
Staebe** statt der Krone. Jetzt: Ueberhang = Ecken mit |z| > Paketlaenge/2, daraus
Kronenradius und Kronenhoehe; der Ausschnitt wird um −θ_c um die Motorachse gedreht,
bis er auf der +x-Achse liegt (dann ist „radial nach innen" = −x und „unten" = −y wie
im waagerechten Einbau von `ema_oilspray`), und die STL wird dafuer in Python gedreht
und neu geschrieben — alle Geometrieentscheidungen an EINER, pruefbaren Stelle statt
halb im C++.

**FluidX3D hat keine Eingabedatei: jeder Fall IST Quelltext** (`main_setup()` in
`src/setup.cpp`) und wird **neu uebersetzt** (gemessen 40 s). `fluidx3d_runner`
macht daraus denselben Ablauf wie bei jedem anderen Werkzeug hier, mit vier Dingen,
die nicht offensichtlich sind:

* **Gearbeitet wird in einer KOPIE** unter `$CAE_FLUIDX3D_HEIM` (Vorgabe
  `~/fluidx3d_cae`), ausserhalb des Repos wie `~/aster-build`. Der Quellbaum traegt
  die Faelle des Menschen — dort steht eine Laval-Duese —, und ein Werkzeug, das die
  ueberschreibt, ist keines.
* **`defines.hpp` wird gesetzt, nicht ersetzt** (`defines_setzen`, rein und getestet):
  die Zeilen tragen Zeilenendkommentare (`#define SURFACE // enables …`), ein
  `replace` auf die ganze Zeile greift deshalb nicht — derselbe Fallstrick wie beim
  Zeilenendkommentar in `.gitignore`.
* **Uebersetzt wird zwischengespeichert** (SHA1 ueber den erzeugten Fall): aendert
  sich nur die Drehzahl der Ausgabe, laeuft `g++` nicht noch einmal — dasselbe
  Argument wie der Netz-Cache in `ema_em3d`.
* **Ergebnisdaten gehen in DATEIEN, nicht durch die Leitung.** FluidX3Ds
  Fortschrittszeile wird mit `\r` ueberschrieben (`info.cpp:105`) und aus einem
  NEBENLAEUFIGEN Thread gedruckt (`main.cpp:159`); zeilenweises Lesen sieht die
  eigenen Marker deshalb mittendrin in einem sehr langen „Satz", vorn wie hinten von
  Fortschrittszeichen eingerahmt (gemessen). Im Strom bleiben nur
  `FX3D_STAGE`/`STEP`/`DONE`, und `marker_aus` holt sie an beliebiger Stelle heraus;
  Schnittbilder und Kennwerte schreibt das Setup nach `<work>/aus/`. Der **Schnitt**
  statt des Volumens: ein phi-Feld von 208³ sind 36 MB je Ausgabeschritt, der
  Schnitt daraus 43 kB — fuer Video und Kennwerte wird nichts anderes gebraucht.

**Lizenz — und warum sie in den Code gehoert.** FluidX3D (ProjectPhysX): keine
kommerzielle, keine militaerische Nutzung, **kein KI-Training auf dem Quelltext**,
der Lizenzhinweis bleibt stehen, und wer Ergebnisse einer **geaenderten** Fassung
veroeffentlicht, muss die geaenderte Quelle veroeffentlichen. Das erzeugte
`setup.cpp` IST eine solche Aenderung und traegt deshalb `ALTERED SOURCE VERSION`
samt Verweis im Kopf (`test_setup_code_vollstaendig_und_lizenztreu` prueft das);
`vorbereiten` legt eine `HERKUNFT.txt` neben die Kopie. Der Quellbaum bleibt
ausserhalb der Versionsverwaltung (`.gitignore`).

Server: `/fluidx3d` (503 ohne FluidX3D), `/fluidx3d/status|abort`, **`/fluidx3d/kosten`**
(was der Fall kostet, BEVOR er laeuft — gerechnet auf dem Server, nicht im Browser
nachgebaut, damit die Zahl aus derselben Quelle kommt wie der Lauf),
`/project/<id>/fluidx3d(/saved(/<rid>(/video|/delete)))`, Job-Typ `fluidx3d`,
Video ueber `video_subdirs["fx3d"]`. UI: Reiter **🌀 FluidX3D (LBM)**. Test:
`test_fluidx3d.py` (14 Pruefungen, ohne GPU, ohne Uebersetzer, ohne FreeCAD).

### Die Fliehkraft der MAGNETE (`ema_magnetlast.py`, seit 22.10.2026)

**Die Last, die der Struktur-FEM gefehlt hat.** Sie vernetzt nur das Rotoreisen
(ausdruecklich: „the magnets must NOT be part of the centrifugal FEM"), die
Magnettaschen sind darin Luft, und die Volumenlast wirkt ueber die Dichte des
Blechs. Der Magnet ist aber das schwerste Einzelteil im Laeufer, und sein ganzes
Gewicht haengt an der duennsten Stelle: dem Blechsteg zum Luftspalt. Gemessen am
frischen Payload (V-Form, 2p = 6, Ø 188,6, L = 80, NdFeB): **17,5 kN je Magnet /
35,0 kN je Pol bei 12.000 1/min**, gegen einen Steg von 1,3 mm — das sind
**168 MPa** neben **93,6 MPa** Ringspannung. Der Gate-Wert der FEM (P99) steigt
mit dieser Last um **53 %** (gemessen 582 → 893 MPa). Voller Befund samt der
Begruendung, warum es nicht auffiel, in `BEFUNDE.md`.

**Wie sie ins Modell kommt — drei Entscheidungen mit Grund:**

* **Nicht als Koerper.** Die Magnete mitzuvernetzen hiesse Kontakt zu rechnen
  (sie sind geklebt, und Klebstoff traegt keinen Zug) — ein anderes Problem.
  Gerechnet wird die **Reaktion** auf die Taschenwand, gegen die der Magnet
  gedrueckt wird.
* **BEIDE Waende, und die Aufteilung ist exakt.** Der erste Entwurf nahm die
  Wand mit dem groessten `n·e_r` und trug den ganzen Vektor dort auf — am
  V-Schenkel ist das die **Endkappe** (`u·e_r = 0,747`) und nicht die lange
  Flanke (`v·e_r = −0,664`), einer der beiden erheblichen Anteile waere
  verschwunden. `u`/`v` sind orthonormal, also ist die Zerlegung in beide
  Komponenten **exakt** (Vektorsumme = Fliehkraft) und erledigt zugleich die
  Bauformfrage ohne Fallunterscheidung: beim **Speichenmagneten** faellt fast
  alles auf die Kappe am Rotorrand, beim flachen Balken fast alles auf die
  Flanke (im Test nachgemessen: 1,000 bzw. 0,941).
* **Gleichanteilige KNOTENkraefte, keine Flaechenlast.** Eine Knotenkraft laesst
  sich in **jedem** der vier Loeser dieser Kette in einer Zeile ausdruecken
  (CalculiX `*CLOAD`, Z88 `Art 1`, Code Aster `FORCE_NODALE` auf einer
  `GROUP_NO`); eine Druckrandbedingung braeuchte in jedem Elementflaechen aus
  einem anderen Netzschreiber. **Alle gewaehlten Loeser bekommen sie** — nur
  einer waere schlimmer als keiner, weil der Loeservergleich die Differenz dann
  dem LOESER zuschriebe und seine Aussage („zwei korrekte Direktloeser muessen
  auf einem Netz auf Rundungsniveau uebereinstimmen") zerstoert waere.

**Der Rechenkern steht EINMAL.** `KERN` ist der Quelltext der Knotenauswahl, wird
mit `exec` in das Modul geladen **und** woertlich in das FreeCAD-Skript
geschrieben (das laeuft in einem fremden Prozess und kann nichts importieren —
derselbe Fall wie `ema_purge._STANDALONE` und `ema_wicklung.hairpin_radien`, nur
ohne die zweite Abschrift, die auseinanderlaufen koennte). `test_magnetlast.py`
prueft, dass er woertlich im erzeugten Skript steht.

**Eine Wand ohne Netzknoten ist eine VERLORENE Last** und wird benannt
(`fehlende_waende`, Marke `MAGNETLAST:` im Lauf, Zeile im Protokoll). Ein Lauf
mit halber Magnetlast sieht sonst aus wie einer mit voller.

**Die Magnetdichte steht seit demselben Tag in `MAGNETS`** (`density`). Sie lag
vorher an zwei Stellen als Literal — 7600 in `ema_screen`, 7500 in `ema_thermal` —
und in der Werkstofftabelle gar nicht; damit war **Ferrit genauso schwer wie
NdFeB**, obwohl es rund 35 % leichter ist (gemessen: Magnetmasse 1,849 →
1,192 kg, Kosten 102 → 66 €). Gelesen wird sie ueber `ema_magnetlast.dichte`.

**`stegspannung()` ist ein RICHTWERT und sagt das.** Mittlere Zugspannung
`F_pol / (2 · gemessener Randsteg · L)` plus die Ringspannung derselben Drehzahl
als obere Schaetzung. Keine Spitzenspannung, keine Mittelsteg-Entlastung; bindend
ist die FEM. Erreichbar ueber `cae_cli.py rotor-check` (geht **nicht** in dessen
Exit-Code ein — ein Richtwert mit einer Annahme darf kein Tor schliessen) und als
Kriterium `magnetsteg` in `ema_sicherheit` (Schwere `hinweis` oberhalb der
Fliessgrenze, `versagen` darunter). Beim **Aussenlaeufer** gibt es die Last
nicht (`ema_radien.magnethaltung`): dann kommt `steg_traegt = False` heraus und
keine Zahl.

**Was NICHT drin ist, steht in `grenzen()`** und haengt an jedem Ergebnis:
Kaefigstaebe/Ankerwicklung/Erregerspulen (eigene Pruefungen), Klebung und
Reibung (der Magnet gilt als lose anliegend — die unsicherere Richtung),
Schrumpfsitz und Waermedehnung.

### Mehrkoerper: Blech UND Magnete (`ema_kontakt.py`, seit 22.10.2026)

**Die dritte Stufe derselben Frage.** `rotor_stress_check` kennt weder Taschen
noch Magnete (Ringformel, Millisekunden). `ema_magnetlast` traegt die
Magnetfliehkraft als Knotenkraefte **verschmiert ueber die ganze Taschenwand**
(Sekunden bis Minuten). Hier sind Eisen und Magnete **getrennte Koerper**,
gekoppelt ueber **kleine Anlageflaechen** — Minuten.

Gemessen an derselben Geometrie und demselben Netzmass (frischer Payload,
12.000 1/min, 6 mm):

| | verschmiert | mit Anlageflaechen |
|---|---:|---:|
| Eisen P99 (**das Gate**) | 127,5 MPa | **237,7 MPa** (x1,86) |
| Eisen Median | 46,0 MPa | 39,8 MPa (x0,87) |
| Rechenzeit | 3 s | 212 s |

Die massgebende Spannung steigt, weil dieselbe Kraft durch **14,1 %** der
Taschenwand geht statt durch 100 % — und der Blechkoerper als Ganzes wird
entlastet, weil die Magnete mittragen.

**Die rpm²-Linearitaet ueberlebt, und das ist nicht selbstverstaendlich.**
Kontakt ist eine nichtlineare Randbedingung, und die ganze Nachbearbeitung
dieser Kette (drei Betriebspunkte aus EINER Loesung, Berstdrehzahl, Rampenvideo)
ruht auf `σ ~ ω²`. Gemessen bei exakt verdoppelter Drehzahl: **4,0001 / 3,9998 /
4,0000 / 4,0077** (Eisen Spitze / P99 / Mittel / Magnet-Hauptzug), Abweichung
0,19 %. Der Grund ist benennbar: die Anlagen liegen **spaltfrei** an, die
Fliehkraft kann sie nur zudruecken, der Kontaktzustand aendert sich nie — ein
immer geschlossener Kontakt ist eine lineare Kopplung. `linearitaetsprobe()`
faehrt das nach; wer an den Anlagen etwas aendert, muss sie wiederholen.

**Der Magnet wird am ZUG beurteilt, nicht an der Vergleichsspannung.** Zum
ersten Mal sagt die Kette etwas ueber ihn: gemessen 46,9 MPa groesste
Hauptzugspannung (P99 8,4) gegen ~80 MPa Zugfestigkeit. Dass dabei 64,3 MPa von
Mises herauskommen, ist nachrichtlich — ein gesinterter Magnet ist **sproede**
und traegt auf Druck rund das Dreizehnfache dessen, was er auf Zug traegt; von
Mises ist das Kriterium eines zaehen Werkstoffs. Kriterium `magnetbruch` in
`ema_sicherheit`. `E`/`nu`/`zug_mpa`/`druck_mpa` stehen seit demselben Tag in
`MAGNETS`, ausdruecklich als `mech_beleg: "annahme"`.

**Was die Zeichnung NICHT hergibt — der eigentliche Befund.** Damit ein
Kontaktmodell wohlgestellt ist, muss der Magnet gehalten sein. In seiner
**Laengsrichtung** haelt ihn nichts: die Taschenkappe ist ein Halbzylinder vom
Radius `dicke/2 + spalt`, der Magnet endet flach — dazwischen stehen am Beispiel
**3,1 mm Luft**. Reibung reicht nicht (Laengskomponente 0,747 der Fliehkraft
gegen hoechstens `µ·0,664` = 0,133 bei µ = 0,2): **der Magnet rutscht**. Das
Modell setzt deshalb einen **Endanschlag** — und sagt, was er kostet: er ist
Eisen in der Luftkappe und nimmt davon gemessen **31 %** ein, waehrend das
Feldmodell dieser Kette nichts von ihm weiss (`ema_topology` zeichnet keine
Anlagen). `anlageEndeMm = 0` laesst ihn weg; dann haelt nur Reibung, und das
steht im Ergebnis.

**Drei Dinge, die beim Bauen gemessen und nicht angenommen wurden:**

* **Nicht fragmentieren.** Eisen und Magnete bleiben getrennte OCC-Koerper,
  damit gmsh an der Beruehrflaeche **doppelte Knoten** erzeugt. Ein
  `occ.fragment` gaebe ein konformes Netz — also eine Verklebung, die auch ZUG
  uebertraegt, und ein Klebespalt tut das nicht.
* **Der Endanschlag muss die Kappenkuppe erreichen.** Ein duennes Plaettchen im
  Klebespalt beruehrt den Magneten, aber nicht das Eisen: gemessen zerfiel das
  Modell in **25 Koerper** (1 Eisen + 24 schwebende Anschlaege) statt in einen.
* **Die Kontaktpaare werden beim BAUEN gemerkt, nicht hinterher gesucht.** Ein
  erster Entwurf suchte Flaechen mit gleichem Schwerpunkt auf zwei Koerpern —
  das findet nur die Endanschlaege und keine einzige Flankenanlage, weil das Pad
  kleiner ist als die Magnetflanke: **24 von 72**.

**An den Anlagen wird VERFEINERT** (`mesh_anlage_mm`, Vorgabe `mesh_mm/3`,
Auslauf ueber `saum_faktor * mesh_anlage` auf das Grundmass). Dort sitzt die
Spitze, um derentwillen es den Lauf gibt, und dort ist eine gleichmaessige
Zellgroesse am ungeeignetsten: eine 3-mm-Anlage traegt bei 6 mm Netz nicht
einmal ein Element in ihrer Breite. Gemessen kostet 2 mm an den Anlagen
44.149 statt 26.214 Knoten (x1,68) und 16 s statt 5 s Netzbau. Der Saum ist
nicht verhandelbar: ein Sprung von 0,8 auf 6 mm auf einer Elementkante gibt
entartete Tetraeder, und die bringt CalculiX nicht durch. Dafuer musste die
**Flaechensuche vor das Vernetzen** wandern (`_flaechen_suchen`) -- das
Verfeinerungsfeld braucht die Pad-Flaechen, und zweimal suchen waeren zwei
Gelegenheiten, verschiedene zu finden.

**Die Anlagen sind seit dem 22.10.2026 je Magnet ZEICHENBAR.** Im Designer
setzt das Werkzeug **⊥ Anlage** sie einzeln auf Flanke oder Ende (Klick setzt,
Klick auf eine vorhandene entfernt); sie reisen als `geom.customAnlagen` mit --
eine Liste **parallel zu `customLegs`**. Drei Zustaende, und sie bedeuten
Verschiedenes: kein Eintrag bzw. `null` heisst „nimm die parametrischen",
eine gefuellte Liste schlaegt sie, und eine **leere** Liste heisst „dieser
Magnet hat keine" -- das weist `baue` ab, weil ein Magnet ohne Anlage in seiner
Tasche schwimmt und CalculiX daran mit einem Starrkoerpermodus abbricht.

**Die gefaehrlichste Stelle ist die Spiegelung an der d-Achse.** Der Designer
zeichnet einen Halbpol und spiegelt ihn; dabei bleibt die **Laengs**achse `u`
erhalten und die **Quer**achse kippt -- also tauschen `flanke+` und `flanke-`,
waehrend `u` und die Kappen stehenbleiben. Wer das verwechselt, legt die
Anlagen der gespiegelten Haelfte auf die falsche Flanke, und **im Ergebnis
sieht man das nicht**. `test_kontakt.py` prueft es doppelt: in Python, dass
Beruehrpunkt UND Pad-Mitte des Spiegelmagneten Spiegelbilder sind (mit
Gegenprobe, dass eine falsche Spiegelung 5,2 mm danebenlaegt), und mit `node`,
dass die Regel im Designer genau das tut. **Achtung beim Lesen der Zahlen:**
`anlagen()["magnet"]` zaehlt (Leg x Pol), nicht die Legs -- bei 2 Polen ist der
gespiegelte Leg die Nummer 2, Nummer 1 ist derselbe Leg am naechsten Pol.

Die Dicke einer Anlage IST der Klebespalt (0,1 mm) und damit bei diesen
Laeuferdurchmessern unter einem Bildpunkt -- gezeichnet wird sie deshalb als
**Marke** fester Strichstaerke, waehrend Lage und Breite massstaeblich sind.

**Welche Zahl des Laufs belastbar ist, steht gemessen in `konvergenz()`** und
reist mit jedem Ergebnis. Konvergenzreihe ueber das Anlagennetz (6 / 3 / 2 /
1,25 mm, vier echte Laeufe): **`stress_peak_MPa` konvergiert NICHT** (527 ->
726 -> 851 -> 505 MPa -- Singularitaet an der Anlagenkante, dieselbe Sorte Zahl
wie das Rohmaximum an der Taschenecke), **`stress_p99_MPa` setzt sich** (ab
3 mm 225 +- 5, von 3,0 auf 1,25 noch -2,8 %), und **`stress_mean_MPa` ist
mesh-abhaengig** (-19 %), weil er ueber ELEMENTE mittelt -- der neue
`stress_mean_vol_MPa` steht ueber dieselbe Reihe auf 45,3...45,8 MPa (-1,2 %).
Dasselbe am Magneten: `hauptzug_max_MPa` springt (46,9 / 16,2 / 24,2 / 12,7),
`hauptzug_p99_MPa` setzt sich bei ~7,2 -- deshalb heisst die Sicherheit
`sf_zug_p99`. Das Eisenvolumen steht ueber alle vier Netze auf 1,74e6 mm³, die
unabhaengige Gegenprobe, dass sie denselben Koerper beschreiben.

**Ueberall angeschlossen, nicht nur im Browser.** Agentenweg
`cae_cli.py struktur --solver kontakt` (mit `--mesh-anlage`, `--anlage-breite`,
`--anlage-je-flanke`, `--anlage-ende`, `--reibung`, `--magnet`; Exit 1, wenn
SF < 1,3), Lauf ueber `--set struct_solver=kontakt`, Bericht mit
`charts/mehrkoerper.png` und zwei eigenen Tabellen (die Festigkeitstabelle nennt
seither den **Rechensatz** — ohne das liest sich eine Mehrkoerperzahl wie eine
verschmierte, und die beiden unterscheiden sich am Gate um Faktor 1,9),
Ergebnisreiter mit der Karte 🧲, `SKILL.md` mit beiden Stufen, und
`ema_magnetlast`/`ema_kontakt` im **Werkzeug-Fingerabdruck** (`PHYSIK`): wer an
der Zerlegung oder den Anlagenmassen dreht, bewegt eine ausgewiesene Zahl.
`ema_struktbild` steht dort ausdruecklich NICHT — es zeichnet nur, und eine
geaenderte Farbleiste darf den Fingerabdruck der Physik nicht bewegen.

**Die Lastkarte daneben sagt im Mehrkoerpermodus, dass sie NICHT aufgetragen
wurde.** `results["magnetlast"]` entsteht weiter (das Bild zeigt richtig, wo die
Kraft angreift), aber im Kontaktlauf bringen die Magnete ihre Fliehkraft als
Koerper selbst mit — beides zugleich waere die doppelte Last. Ohne diesen Satz
liest man die Karte als die Last, mit der gerechnet wurde.

**Nur CalculiX.** `*CONTACT PAIR` gibt es in Z88 nicht und in der `.mail`, die
`ema_aster` schreibt, auch nicht — der Loeservergleich (`beide`/`alle`) bleibt
beim verschmierten Modell. Test: `test_kontakt.py` (35 Pruefungen ohne Loeser;
`--echt` rechnet zwei echte Laeufe und faehrt die Linearitaetsprobe).

### Derselbe Fall EBEN (`ema_kontakt.baue_eben`, `struct_solver="kontakt_eben"`, seit 23.10.2026)

**Der Lastfall ist planar, und der raeumliche Lauf sagt das selbst.** Die
Fliehkraft liegt im Querschnitt, und `schreibe_inp` haelt **beide
Stirnflaechen in z** fest (`Nstirn, 3, 3`) — das IST der ebene
Verzerrungszustand. Die dritte Dimension kostet damit ~126.000 Tetraeder und
traegt nichts bei, was eine Scheibe nicht auch sagt. Gemessen an derselben
Geometrie, 12.000 1/min:

| | raeumlich (6/1,25 mm) | eben (1,0/0,3 mm) |
|---|---:|---:|
| Knoten | 50.277 | 34.391 |
| ccx | ~286 s | **29 s** |
| Mittel je Volumen | 45,31 MPa | 49,25 MPa |
| Eisenvolumen | 1,743e6 mm³ | 1,739e6 mm³ |

Das Eisenvolumen auf **0,2 %** ist die unabhaengige Gegenprobe, dass beide
denselben Koerper beschreiben. **Der Gewinn ist nicht die Zeit, sondern die
Aufloesung**: eben ist ein Anlagennetz von 0,3 mm bezahlbar, raeumlich war bei
1,25 mm Schluss — und die Anlagen sind die Stelle, um derentwillen es den Lauf
gibt.

**Verdoppelt wird nur, was die zweite Dimension IST.** Anlagen (`anlagen`),
Magnetflaechen (`magnetflaechen`), Reib- und Steifigkeitsgroessen, die drei
Starrkoerperfesseln an der Bohrung und die **Auswertung** (`kennzahlen`) sind
dieselben Funktionen; eigen sind der OCC-Aufbau aus Rechtecken statt Kaesten,
die Suche der Beruehr-KURVEN statt -flaechen und der Elementtyp. Dafuer wurde
`_tetvol` zu **`_elvol`**: raeumlich das Tetraedervolumen, eben die
Dreiecksflaeche mal der Scheibendicke — beides ein mm³, also wiegt `kennzahlen`
in beiden Dimensionen dasselbe und die Zahlen sind gegeneinander lesbar. Eine
zweite Auswertung haette zwei Zahlen geliefert, ohne dass die Dimension daran
schuld sein muesste — genau die Frage, die der ebene Lauf beantworten soll.
Der Weg aus dem Modul reproduziert den Prototyp, an dem er vermessen wurde,
**Ziffer fuer Ziffer** (368,4 / 235,3 / 13,56 bei 3,0/1,0 und so fuer jeden
Fall).

**Beide ebenen Zustaende klammern die Antwort ein** (`ebener_zustand`), wie
`rotor_stress_check` es analytisch schon tut. Vorgabe ist `dehnung` (CPE3,
eps_z = 0 — der Fall, den der raeumliche Lauf mit seinen gehaltenen
Stirnflaechen rechnet), `spannung` ist CPS3. **Wie viel die Wahl austraegt,
haengt an der Kennzahl**: gemessen bei 2,0/0,6 mm bewegt sie das Blech-P99 um
3,2 % (220,4 gegen 227,4 MPa) und die Magnet-Hauptzugspannung um 1,4 % (15,56
gegen 15,34), das volumengewichtete **Mittel** aber um **22 %** (48,73 gegen
59,48 MPa). Fuer das Tor entscheidet sie also wenig, fuer eine Aussage ueber
den Blechkoerper viel — und sie ist gemacht, nicht eine Eigenschaft der
Maschine.

**Der eigentliche Ertrag ist ein Befund ueber die KENNZAHL** (voll in
`BEFUNDE.md` 23.10.2026 (b)). Die ebene Reihe ueber fuenf Netze zeigt, was die
raeumliche mit vier Punkten verdeckte: **die beiden P99 laufen gegeneinander**
— `stress_p99_MPa` (je Element) faellt 237,6 -> 212,5, `stress_p99_vol_MPa`
(je Volumen, neu) steigt 181,8 -> 197,3. Der elementgewichtete faellt, weil die
Verfeinerung viele kleine Elemente in die heisse Zone legt und sie dadurch
UEBERvertreten ist; der volumengewichtete steigt, weil er die Spitze erst
aufloest. Belastbar ist die **Klammer** (am feinsten Netz 197...213 MPa), nicht
eine der beiden Zahlen; konvergiert ist das Mittel je Volumen (+0,5 % im
letzten Schritt). Dass `konvergenz(3)` den elementgewichteten P99 als „gesetzt"
auswies, war deshalb zum Teil die **Aufhebung zweier Netzeffekte**.

**Und der ELEMENTGRAD bewegt das Gate staerker als das Netz.** `ordnung=2`
schreibt CPE6/CPS6; am selben Netz (3,0/1,0) gibt CPE6 `stress_p99_MPa`
**263,2** gegen 235,3 MPa — der Sicherheitsfaktor kippt von 1,54 auf **1,29**,
also ueber die Gate-Schwelle. Das Blech-P99 ist damit **keine konvergierte
Groesse**: es haengt zum Teil an der Singularitaet an der Anlagenkante, und ein
besseres Element loest die BESSER auf statt sie wegzurechnen. Konvergiert sind
das volumengewichtete Mittel (1,5 % ueber beide Grade) und der **Magnet**: CPE6
am groben Netz liefert Hauptzug P99 16,07 MPa, wofuer CPE3 ein sechsfach
feineres Netz braucht (16,50) — zwei unabhaengige Wege auf dieselbe Zahl, und
damit ist die Magnetzahl belegt und kein Netzartefakt.

**Zwei Fallen bei der zweiten Ordnung, beide gemessen.** Gmsh projiziert die
Mittenknoten auf die Geometrie, und auf den gekruemmten Taschenkappen kippt
dabei ein Element um (`nonpositive jacobian determinant in element 7760` — das
sah wie ein Kontaktproblem aus und war ein Netzproblem;
`Mesh.SecondOrderLinear = 1`). Danach brach die **Kontaktiteration** nach 288 s
mit `too many cutbacks` ab: die Mittenknoten einer quadratischen Kante tragen
eine andere Lastaufteilung als die Ecken. `schreibe_inp` schaltet deshalb bei
`ordnung == 2` auf `TYPE=NODE TO SURFACE` um — die beiden Grade rechnen damit
**nicht denselben Kontaktalgorithmus**, und das steht in `grenzen(2)`. **Wie
weit die zweite Ordnung traegt, haengt am ebenen ZUSTAND**: bei 2,0/0,6 mm
erreichte CPE6 (Dehnung) nur 0,136 von 1,0 Lastschritt — Teillast, s. unten —,
waehrend CPS6 (Spannung) am selben Netz in 242 s durchlief (487,1 / 247,8 /
60,68 MPa, Magnet Zug P99 16,55). Der ebene Spannungszustand ist weicher (kein
eps_z = 0), und die Kontaktiteration konvergiert dort. Wer zweite Ordnung auf
einem feineren Netz braucht, nimmt also `spannung` — und sagt dazu, dass das
ein anderer Zustand ist.

**Die Magnetzahl ist damit DREIFACH belegt**, auf Wegen, die sich in
Elementgrad, Netz UND ebenem Zustand unterscheiden: CPE3 bei 1,0/0,3 = 16,50,
CPE6 bei 3,0/1,0 = 16,07, CPS6 bei 2,0/0,6 = **16,55** MPa — drei Verfahren auf
3 %. Das ist der Beleg, dass ~16,4 MPa die Zahl der Maschine ist und kein
Artefakt eines Weges (`konvergenz(2)["magnet_belegt"]`).

**Was die Scheibe NICHT sagt, steht in `grenzen(2)`:** keinen Verlauf ueber der
Baulaenge, also nichts ueber die Stirnseiten und nichts ueber eine Schraegung.
Die Anlagen dieser Kette laufen ueber die ganze Paketlaenge
(`magnetflaechen`), deshalb trifft die Scheibe sie exakt — wer eine axial
GETEILTE Anlage baut, braucht den raeumlichen Lauf.

Erreichbar als `cae_cli.py struktur --solver kontakt --modell eben`
(`--ebener-zustand`, `--ordnung`), als `run analyse --set
struct_solver=kontakt_eben`, im Browser als eigener Eintrag im Feld
„Rechensatz & Loeser", und im Bericht nennt die Festigkeitstabelle die
**Dimension** samt Zustand und Elementgrad — ohne das liest sich eine ebene
Zahl wie eine raeumliche, und die beiden liegen am Blech-P99 um Faktor 1,7
auseinander.

**`mesh_magnet_mm`: der Magnetkoerper war nie aufgeloest.** Das
Verfeinerungsfeld sitzt auf den **Anlagen**, und die liegen auf der
Eisenseite — der Magnet selbst blieb auf dem Grundmass, also bei 6 mm Netz
etwa zwei Elemente ueber seine 6 mm Dicke, und ein C3D4 ist ein Element
konstanter Dehnung (zu steif heisst zu wenig Spannung). Gemessen, Anlagennetz
konstant 1,25 mm und NUR der Magnet verfeinert (6,0 / 3,0 / 2,0 mm):
Magnet-Zug P99 **7,18 / 11,01 / 13,46 MPa** bei 33.153 / 64.768 / 172.932
Magnetelementen und 309 / 344 / 528 s — waehrend das Eisen um **0,18 %**
(45,31 / 45,34 / 45,39) und das Magnetvolumen um keine Stelle wandert. Das ist
die Kontrolle, dass die Verfeinerung nur das tut, was sie behauptet; und es
**erklaert die 2-D/3-D-Abweichung am Magneten** (7,18 gegen ~16,4) als
Aufloesung und nicht als Modellunterschied. Raeumlich ist die Zahl auf dieser
Maschine aber **nicht bezahlbar zu konvergieren** (bei 2 mm fehlen noch 18 %);
belastbar ist sie nur eben, und `konvergenz(3)["magnet_nicht_belastbar"]` sagt
das an der Kennzahl. `None` (Vorgabe) laesst jeden Altlauf Ziffer fuer Ziffer
stehen — nachgeprueft reproduziert die Reihe bei 6,0 die dokumentierten
219,5 / 45,31 / 12,71 / 7,18 und 158.676 Tetraeder exakt.

**Und der Waechter, der aus dem ebenen Lauf fiel** (`ema_deck.loese_ccx`,
`_ccx_schrittzeit`): ccx halbiert das Inkrement, wenn die Kontaktiteration
nicht konvergiert, laeuft in das Inkrementlimit und **beendet sich mit 0** —
mit gueltiger `.frd` und einer `.dat`, in der die Spannungen des erreichten
Teils der Last stehen. Gemessen 0,136 von 1,0 und Kennzahlen um **Faktor 8** zu
niedrig, der Form nach vollkommen plausibel: es sieht nicht wie ein Fehlschlag
aus, sondern wie eine besonders gute Maschine (SF 12 statt 1,5). `loese_ccx`
meldet jetzt `TEILLAST` samt erreichtem Anteil, und `schrittzeit` reist bei
jedem Lauf mit. Das betrifft **alle** Aufrufer (`ema_deck`, `ema_kontakt`,
`ema_topopt`); bei einem linearen Lauf ohne Kontakt laeuft der Schritt in einem
Inkrement durch, und genau deshalb hat die Luecke bis hierher ueberlebt. Voller
Befund und der offene Punkt dazu (die raeumliche Reihe vom 22.10. wurde ohne
den Waechter gemessen) in `BEFUNDE.md` 23.10.2026 (c).

### Die FE-Darstellung: SCHNITT durch das Netz (`ema_struktbild.py`)

`_render_deform_single` zeichnete **alle** Knoten des Volumennetzes auf die
xy-Ebene projiziert — keinen Schnitt. Die Magnettaschen waren darin von
Stirnflaechenknoten zugedeckt, gezeigt wurde die **Verschiebung** (Mikrometer)
statt der Spannung, obwohl die im `.frd` steht, und es sah aus wie ein Netz und
war keines (dieselbe Verwechslung, die im Kopf von `_render_deform_analytical`
schon benannt ist — dort fuer den analytischen Rueckfall behoben, fuer das echte
FEM-Ergebnis nicht). Der Grund dahinter: **`_parse_frd_full` las die
Elementtabelle nicht.** Ohne Knotenverbindungen gibt es keine Flaeche, keinen
Schnitt und kein Loch an der Stelle der Tasche; der Block steht in jeder `.frd`
(`    3C`), er wurde nur uebersprungen.

Jetzt: je Tetraeder das Schnittpolygon aus den Kantenschnittpunkten (drei oder
vier Punkte, immer konvex), der Feldwert entlang der Kante interpoliert — eine
geschlossene Flaeche aus den wirklichen Elementen, mit den Taschen als Loechern.
**Drei Groessen statt einer**: `spannung`, `sicherheit` (R_e/σ mit roter
SF-1-Marke in der Farbleiste) und `verformung`, jede bei Nennlast /
Maximaldrehzahl / Berstdrehzahl — zwei Knopfreihen im Verformungsreiter, weil es
zwei Achsen sind. Dazu `lastbild()`: der Querschnitt mit genau den Waenden, die
in den Loeser gegangen sind.

Drei Dinge, die gemessen und nicht angenommen sind:

* **Der Schnitt wird EINMAL gerechnet und dann nur skaliert.** Er haengt am
  Netz, und das ist ueber alle Drehzahlen dasselbe (Spannung und Verschiebung
  wachsen mit ω², die Geometrie nicht). Gemessen 7050 Schnittflaechen in 0,3 s
  gegen neun Bilder — ihn je Bild neu zu schneiden waere die teuerste Stelle der
  Darstellung und umsonst. Fuer die VERFORMTE Darstellung gilt das nicht, dort
  wandern die Polygone mit.
* **Die Farbskala haengt am 99,5. Hundertstel, nicht am Maximum.** Das sitzt an
  einer scharfen Taschenecke und ist eine Gitter-Singularitaet (gemessen 4311
  MPa Rohmax gegen 893 MPa P99 am selben Lauf); daran skaliert waere das halbe
  Blech schwarz und der Steg nicht zu unterscheiden — dieselbe Begruendung, aus
  der das TOR auf P99 stellt.
* **Das Rampenvideo laeuft ueber denselben Schnitt.** Es bei der Punktwolke zu
  lassen hiesse, dass Video und Standbild desselben Laufs zwei Darstellungen
  derselben Zahlen zeigen, und man sucht den Unterschied in der Physik.

Ohne Elementtabelle bleibt die Punktwolke und **sagt es im Untertitel**
(`deformation.darstellung` = `schnitt` | `punktwolke` | `analytisch`).
Test: `test_magnetlast.py` (25 Pruefungen ohne Loeser und ohne FreeCAD; die
Flaechenprobe gegen einen Quader mit bekanntem Querschnitt, ein lineares Feld,
das der Schnitt exakt wiedergeben muss, und die Gleichheit der Lastsumme in
allen drei Loeserformaten).

### Materials

All material tables are dicts at the top of `ema_pipeline.py:50-78`: `LAMINATES`
(rotor/stator electrical steel, with E/nu/yield for FEM), `HAIRPIN_MATS` (winding
conductors), `MAGNETS` (Br, µr, T_op_max, T_curie). `MATERIALS` is a backward-compat
alias of `LAMINATES`. `_mat_fc()` converts a laminate dict into the FreeCAD material
dict passed to the FEM script.

## File Map

| File | Role |
|---|---|
| `server.py` | Flask backend: serves `ema.html`, REST API, threaded job state, FreeCAD GUI/STEP launching |
| `cae_cli.py` | **Agent-Kommandozeile** (Kern stdlib only, kein `requests`): **fuenfunddreissig** Verben — `health/status/geom/projects/results/run/wait/routes/raw` über HTTP auf `:5000`, dazu **`auftrag`** — die ABSICHT des Projekts zeigen und **ergaenzen** (s. `ema_auftrag.py`), **`papierkorb`** — was entsorgt wurde auflisten, zurueckholen, endgueltig leeren (s. `ema_ablage.py`), `steckbrief` (s. `ema_steckbrief.py`), `beitrag` (s. `ema_beitrag.py`), **`bericht`** — Berichte nachsehen und erzeugen (`--art liste|studie|reihe|elmer|eigen`): die fuenf Berichtswege hingen alle an Knoepfen der Oberflaeche, und ein Knopf, den nur sie hat, ist fuer den Agenten nicht vorhanden. EIN Verb mit `--art` statt fuenf Verben — ein oertliches Modell haelt keine fuenf Schemata auseinander, die alle „Bericht" heissen. `--art eigen --bausteine steckbrief,getriebe,…` erzeugt den Gesamtbericht aus gerechneten Abschnitten (PDF **und** HTML, weil ein PDF kein Video abspielt), `welle` (s. `ema_welle.py`), **`getriebe`** — Getriebeauslegung samt Einbau in der Welle (s. `ema_getriebe.py`), **`studie`** — EINEN Parameter von x nach y durchfahren und alle Kennwerte mitschreiben (`ema_paramstudy.run_study`), **`zielwert`** — die Zielwertoptimierung (`ema_optimize.optimize`), `paarvergleich`, `rotor-check`, `screen`, `bilddaten`, `struktur`, `topopt`, `db`, `lernen`, `recherche`, `maschinenart`, `aufgabe`, `zyklus`, `sicherheit`, `feld2d` — **ein Verb, drei Loeser**: ASM harmonisch (`ema_em2d_harm`), SynRM und EESM magnetostatisch (`ema_em2d_stat`); welcher gilt, sagt `ema_maschinenart.Art.feldweg` und nicht der Aufrufer, `feld3d` (s. `ema_em3d_harm.py`) und `feldbild` (s. `ema_feldbild.py`), die **lokal** rechnen (und dafür erst beim Aufruf `ema_deck`/`ema_z88` importieren, damit der Rest schlank bleibt). Gedacht als *Skill* für eine Agent-Harness (PI), nicht als MCP-Server: ein lokales Modell kann 175 Routen nicht als 175 Werkzeugschemata halten. Drei Eigenschaften tragen das: Base64-Nutzlasten (`*_b64`, PNG/VTP/PDF) werden **immer** herausgefiltert und die Ausgabe bei 12 000 Zeichen gekappt (sonst ist der Kontext nach einer Antwort voll), der **Exit-Code** trägt den Zustand (0 ok · 1 Gegenstelle · 2 Bedienfehler · 3 Server aus · 4 Zeitüberschreitung) — eingeordnet wird ein oertlicher Fehlschlag an EINER Stelle, `_oertlicher_fehlschlag`, und die trennt zwei Faelle, die vorher zusammenfielen: ein **fehlendes Python-Modul** ist kein Befund ueber die Auslegung (`gmsh` wird erst im Aufruf importiert und liegt nur in der venv — der `ModuleNotFoundError` fiel deshalb mitten in den Fang, der fuer „gmsh kommt mit dieser Geometrie nicht zurecht" gebaut ist, und meldete „Vernetzung fehlgeschlagen" mit Exit 1 = Gegenstelle; jetzt Exit 2 samt `sys.executable` und dem Aufruf, der geht, und dem ausdruecklichen Satz, dass an der Auslegung nichts geprueft wurde), waehrend jeder andere Fehler Exit 1 samt Fehlertyp bleibt. An den beiden Feldstufen stand dafuer die **nackte Zahl 4** statt einer benannten Konstante — in dieser CLI die Zeitueberschreitung, was zum Vergroebern des Netzes einlaedt und nichts hilft; es waren die einzigen zwei Literale im ganzen Verbsatz (s. `BEFUNDE.md`, 2026-09-11), und `run --set KEY=WERT` ändert einen geerbten Payload parameterweise statt ihn neu zu schreiben. **`--frisch`** traegt seit dem Fahrrad-Fall auch `cycle="off"`, `cycle_csv` und das ganze `vehicle`-Dict (s. `ema_zyklen.py`) — vorher kannte der Payload den Fahrzyklus nicht, die Pipeline nahm still `wltp3` samt Autobahn-Volllast am 1600-kg-Pkw, und `--set cycle=off` wurde abgewiesen, weil der Schluessel nirgends stand. `--set KEY=@datei` liest den Wert aus einer Datei (fuer `cycle_csv`, das hunderte Zeilen hat). **`--frisch`** (alle acht Payload-Verben) ist die Gegenrichtung: ein neutraler Grundpayload aus `ema_text2ema.SCHEMA` statt eines Altprojekts. Er musste sein, weil es vorher nur `--payload` (90 Schlüssel von Hand), `--payload-file` und `--from-project` gab — praktisch also nur `--from-project last`, und damit erbte **jede neue Auslegung Polzahl, Nutzahl, Magnetanordnung, Kühlung und Werkstoffe der vorigen**. Der Skill warnte in Prosa davor und zeigte in jedem Beispiel `last`, weil es nichts anderes gab; ein Modell folgt den Beispielen. Der frische Satz läuft durch `ema_screen.einpassen` — die rohen Schemavorgaben fallen sonst durchs Layouttor (gemessen: Taschenkollision 4,37 mm), weil `magDist`=2 mm die beiden V-Schenkel nie aneinander vorbeilässt. Das ist ein Defekt der **Vorgabe**, der genauso in `ema.html` steht (`GEOM.magDist: 2`); `frischer_payload` macht ihn deshalb nur für diesen einen Payload minimal auf (2 → 5 mm) statt den Startzustand der Oberfläche mitzuverschieben. `--set` prüft gegen `/param_schema` (Typ, ganzzahlig, `lo`/`hi`, Auswahllisten), sortiert nach `in_geom` selbst nach `geom` bzw. auf die obere Ebene ein, nimmt Punktpfade (`vehicle.mass_kg=…`) und **weist Grenzverletzungen ab, statt zu klemmen** — ein geklemmter Wert sieht für den Aufrufer wie ein angenommener aus. Unbekannte Namen fallen mit `difflib`-Vorschlag durch. `_ALIAS`/`_MIRROR` fangen die eine echte Namensabweichung: `/param_schema` spricht das Vokabular von `ema_text2ema.SCHEMA` (`axialLen`), die Pipeline liest `data["axial_len"]` (`ema_pipeline.py:1547`) — ohne die Tabelle landete der Wert in einem toten Schlüssel. Bei `run em3d`/`em3d_sweep` traegt der Payload zusaetzlich die **Projektkennung seiner Quelle** (`project_id` aus `--from-project`): ohne die nimmt `/em3d` das im Server zuletzt aktive Projekt, und dann liegen 2D und 3D derselben Maschine in zwei Projekten — `em3d.compare_2d` vergleicht zwei Fremde. `RUN_ROUTES` führt Start- **und** Statusroute je Stufe (`/cad_preview/status`, `/em3d/status` …), und `_wait` behandelt `idle` erst nach einem gesehenen Laufzustand als Abschluss — sonst meldet ein vierstündiger Lauf nach 0 s „fertig" |
| `test_cae_cli.py` | Tests für `cae_cli` **ohne Server** (gestelltes Schema): Einsortierung, Grenzen/Typen, `--force`, Tippfehler-Abweisung, Alias+Spiegel, Wertparsing, Start-/Statusrouten, Feinparameter (`adv`), strikte Bool-Prüfung und die Einebenen-Quelle für `in_geom`. `test_schema_vs_payload` läuft zusätzlich gegen den laufenden Server und schlägt an, wenn `/param_schema` gegen das Payload-Vokabular driftet (übersprungen, wenn `:5000` aus ist) |
| `ema_jobs.py` | **Persistente Server-Job-Warteschlange** (`~/cae_projekte/_jobs/queue.json`): EIN Worker-Thread arbeitet eingereihte Jobs (analyse/em3d/em3d_sweep/oilspray) sequenziell ab — Jobs überleben geschlossenen Browser + Server-Neustart (stale `läuft`→`abgebrochen`, Wartende laufen wieder an). Executors werden von `server.py` via `init({type:{run,busy,abort}})` registriert und schreiben in dieselben State-Dicts wie die Direkt-Routen (Live-Fortschritt in den Tab-UIs). Server-Routen `/jobs` + `/jobs/add|<jid>/cancel|clear_done|config`; UI-Tab **⏳ Jobs** + „➕ Warteschlange"-Knöpfe + `_reattachJobs` (Reattach beim Seiten-Laden). Test: `test_jobs.py` |
| `ema.html` + `oberflaeche/*.js` | Vanilla-JS browser UI, **no build step**. **Since 16.10.2026 the JavaScript lives in `oberflaeche/`** — `ema.html` was 16.096 lines, of which 11.568 were two `<script>` blocks (72 %); it now carries markup + CSS only (4.548 lines) and loads sixteen classic scripts in a fixed order (`oberflaeche/LIESMICH.md` says which and why). It is a pure move: not a line of logic changed, no modules, no bundler — the files share one global scope exactly as the single block did, so `onclick="sendChat()"` in the markup still finds its function. **Two things hang on the order**, both measured: `verdrahtung.js` must load after everything it wires (in ONE script `addEventListener('click', startAnalysis)` could stand a thousand lines above `startAnalysis` — function declarations hoist *within a script*, not across files; the counter-test gives `Uncaught ReferenceError: startAnalysis is not defined @ verdrahtung.js:13`), and `sim.js` must be last because it starts its draw loop on load. **Whoever READS the page reads it through `ema_seite.quelltext()`** (markup + all scripts), never `open("ema.html")` — eleven tests grep the page, and after the split a direct read would not have turned them red but **green and blind**: a string that is no longer in the file reports no error. Gate: `test_oberflaeche.py` (order, orphan/missing files, no inline JS left, `node --check` per file and over all of them together, the MIRROR block still cuttable in one piece, no test reading `ema.html` directly, and every file in the `ema_werkzeugstand` fingerprint). Served via `GET /oberflaeche/<datei>` (pattern of `/axialfluss/<datei>`). Layout: Workflow-tab layout: a top tab bar (`switchTab`, tabs `projekt/geo/betrieb/calc/live/designer/import/getriebe/em3d/oil/cfd/spraytest/ki/jobs/results/compare` (`getriebe` = ⚙ Getriebeauslegung, s. `ema_getriebe.py` — die Maske ruft `POST /getriebe`, gerechnet wird in **derselben** `ema_getriebe.lauf`, die auch das Verb fuehrt; `oil` = 💧 Spritzöl-Kühlung, Blender/Mantaflow; `fx3d` = 🌀 FluidX3D (LBM auf der GPU, s. `ema_fluidx3d.py`); `doku` = 📝 Bericht (selbst geschrieben, s. `ema_bericht.py`); `ki` = 🧠 KI-Training, s. `ema_ki_training.py`; `jobs` = ⏳ Server-Job-Warteschlange, s. `ema_jobs.py`), `#hash` deep-linkable; **there is no `report` tab — the Bericht moved into Tab ①**). The **entry tab is `① Projekt`** (`panel-projekt`, the default landing tab) — **the central project hub** for everything project-scoped. Top row: create a project (`pjCreate` → `POST /project/new`, lays down the dir + `project.json` immediately, `status:"neu"`, `origin:"manual"`) · open existing ones (`pjRefreshList` from `/projects?detail=1`, **Galerie ⤢** = `openProjectGallery`). When a project is active (`#pj-active-wrap` shown), the cards are grouped under `.pj-group-h` headers: **📋 Projektdaten & Notizen** (Organisation/status/tags/notes → `/project/<id>/meta` + evolution/lineage; Projekt-Dokumente = per-project RAG via `/project/<id>/rag/add` + attachments via `/project/<id>/attachments`) · **📄 Auswertung & Bericht** (the **PDF-Bericht card** `#pj-report-card` with `#btn_report`/`#btn_report_agentic` → `generateReport(mode)` + `#report_status`/`#report_rag`; the **gespeicherte 3D-Läufe** card `#e3_save_name`/`#e3_saved_list` → `_e3SaveRun`/`_e3LoadRun`/`_e3DeleteSaved`, project-scoped under `<projekt>/em3d_runs/`) · collapsed `<details>` **🧰 Globale Werkzeuge & Daten** (global Wissensbasis `openRag` + LLM-Trainingsdaten `refreshTrainingStats`/`#training-stats`). **Active-project plumbing:** `window._activeProject` is the client truth; **`pjSetActive` also POSTs `/project/<id>/activate`** (lightweight — sets server `_state["project_dir"]`/`project_id` WITHOUT loading results) so report + em3d (which read `_state`) target the chosen project, then refreshes the report card (`pjUpdateReportCard`), the saved-3D list, and the training stats. `buildPayload()`/`_dsnBuildPayload()` attach `payload.project_id = _activeProject.id`, and `/analyse`'s `_run` (+ all em3d handlers via `_em3d_project_dir`) reuse that dir (generalised `reuse_id`) so every calculation/3D-run writes **into** the active project. `loadProjectById` calls `pjSetActive` too. `generateReport` prefers `_activeProject.id` (falls back to `/status`). The Tab-3 (Betrieb) project-management block was removed; `#project_name`/`#project_load` survive as hidden elements only to keep variant/param-table/applyPayload JS wired. The results-tab `🗂 Projektakte` `<details>` panel (`renderAkte`) still mirrors the same project contextually. The rest of the layout sits over `#workspace` = `#panel-area` (active panel) + draggable `#vsplit` + persistent `#preview-pane` (live `#simCanvas`, hidden on results/compare) + draggable `#hsplit` + `#footer` (staged-workflow buttons `#btn_cad_preview` (🧊 CAD ansehen → `startCadPreview`) · `#btn_smoke` (🧪 Smoke-Test → `startSmokeTest`) · `#btn_analyse` (⚙ Echte Berechnung), all sharing the `_wfModal`/`_pollWf` overlay helpers for the first two, plus `#analysis-progress`; drag `#hsplit` taller to reveal the full `#progress-log`). Inputs grouped into `.tab-panel`s; the `results` tab is gated `disabled` until an analysis finishes. `#vsplit`/`#hsplit` (`initSplitters`) resize preview width / footer height and call the canvas `resize()` live. The preview overlay has a pause button (`#ov_play` → global `toggleSim`/`_syncSimUI`, mirrors the Live-tab `#btn_play_pause`) so rotation can be stopped from any input tab. **Globales Speichern** (`#btn-global-save` in der Topbar + `#save-modal`): EIN Speicherknopf öffnet ein Vorschau-/Auswahl-Fenster (`openSaveModal`/`saveModalCommit`/`_buildSaveItems`), das **kontextabhängig** alles Speicherbare als abwählbare Positionen listet — **Projektdaten & Notizen** (`/project/<id>/meta`, liest `pj_*` bzw. bei passendem `akte-body.pid` die `akte_*`-Felder und schreibt beim Speichern in BEIDE zurück), **Bewertung** (`/project/<id>/rating`, gut/schlecht-Select), **3D-Feld-Lauf** (`/em3d/save`, sichtbar via `window._e3HasResult`, gesetzt in `_renderEm3d`/`_renderEm3dSweep`), **Varianten-Set** (`/variants/save`, wenn `variants.length`). Jede Zeile zeigt eine Vorschau + Häkchen (+ optional Name/Bewertung), Commit speichert alle angehakten nacheinander mit ✓/❌ je Zeile. Die alten Einzel-Speicherknöpfe (Projektdaten/Akte/3D-Lauf/Varianten) zeigen jetzt alle auf `openSaveModal()`; `pjSaveMeta`/`saveAkteMeta`/`_e3SaveRun`/`saveVariantSet` bleiben als Funktionen bestehen, die Buttons rufen aber das Modal |
| `ema_pipeline.py` | Pipeline orchestrator (`run_pipeline`) + material tables + all chart builders |
| `ema_topology.py` | Single source of truth for rotor magnet placement (`magnet_legs`, `Leg`, topology labels) — consumed by `ema_freecad` + `ema_analysis`; mirrored by JS `magnetLegs` in `ema.html` |
| `ema_topology.py` (Zusatzteile) | `flux_barrier_slots(geom)` und `balance_bolt_holes(geom)` — die Geometrie der Flussbarrieren und der Wuchtverschraubung als reine Zahlen. Beide standen vorher an **drei** Stellen einzeln ausgeschrieben (FreeCAD-Erzeuger, 2-D-Schnittbild, Leinwand-Vorschau); `ema_rotorcheck` und `ema_screen.massen_und_kosten` lesen jetzt diese eine Quelle. Der FreeCAD-Erzeuger schreibt seinen Code weiterhin selbst (er läuft in einem fremden Prozess und kann nichts importieren) — die Formeln sind aus ihm übernommen und in `test_paarvergleich` gegen ihn festgenagelt (Lochzahl = Polzahl, Lochradius = Nennmaß + 0,4 mm, Lochkreis auf halber Strecke, 2-mm-Außensteg) |
| `ema_freecad.py` | FreeCAD script generators (rotor, full motor, rotor FEM); interior pockets + surface arc magnets from `magnet_legs`; parametric hairpin end-windings (`conductorsPerSlot`/`coilPitch`, collision-free radial-split crowns). **Die MASCHINENART entscheidet, was im Laeufer liegt** (seit 18.09.2026): `gen_magnets` wird mit `ema_maschinenart.hole(...).hat_magnete` verundet, und die Taschenschleife haengt an einem eigenen `HAT_MAGNETE` — wer die Magnete nur ausblendet (`genMagnets=False`, der stufenweise Aufbau), soll den Laeufer weiterhin mit seinen Taschen sehen; eine Asynchronmaschine hat dagegen gar keine. Vorher fragte der Erzeuger die Art nicht, und ein ASM-Laeufer haette Magnettaschen UND Magnete UND einen Kaefig bekommen. **Beide ASM-Laeuferbauformen** kommen aus `ema_asm`: der Kaefig (Nuten, Staebe, beide Kurzschlussringe) und der Schleifringlaeufer (Wicklungsbuendel, drei Ringe, drei Buersten). `_laeufernuten` ist der gemeinsame Nutbauer — eine Nut ist eine Nut, was darin liegt entscheidet spaeter —, und er zeichnet die **Schraegung in GERADE Segmente** zerlegt statt als tordiertes Prisma (dieselbe Entscheidung wie `ema_em3d`s Staffelung, dort gemessen); die Segmentwinkel mitteln sich zu 0, die Nut sitzt also im Mittel dort, wo sie ohne Schraegung saesse. **Ein nicht auslegbarer Kaefig wird abgewiesen, nicht gezeichnet** (`geom.kaefigFreigabe` ueberstimmt) — sonst faellt `kaefig` still auf den 2-mm-Fertigungsboden zurueck. Nur die ZEICHENmasse der Schleifringe werden eingebettet: das Urteil ueber die Umfangsgeschwindigkeit gehoert ins Protokoll, und als JSON-`true`/`null` waere es im erzeugten **Python**-Skript ohnehin ein NameError |
| `ema_agent.py` / `ema_agent.html` (Routen `/agent…`) | **PI im Browser: links der Agent, rechts was dabei herauskommt.** Startmaske (Projekt · Sitzung · Modell · erster Auftrag) und danach ein geteilter Bildschirm — links der Denk-/Antwortstrom mit Prompt-Feld, rechts Werkzeugausgaben und **Bilder**, die nach oben wegrollen. Gebaut fuer die Bildschirmaufnahme; im Terminal ginge es auf dieser Maschine gar nicht (kein `tmux`/`screen`/`zellij`/`dtach`, kein `chafa`/`timg`/Sixel — und ohne sudo nicht nachruestbar). **Angesprochen wird `pi --mode rpc`**, ein zweiseitiges Protokoll: EIN Prozess haelt die Sitzung, jeder Prompt ist eine Zeile auf stdin, das Modell bleibt geladen. Die Form stand nirgends und wurde gemessen: hinein `{"type":"prompt","message":…}` (mit `prompt`/`content`/`text` als Feldname scheitert es mit „Cannot read properties of undefined (reading 'startsWith')"), heraus NDJSON — links zaehlen `assistantMessageEvent.type` = `thinking_delta`/`text_delta`/`toolcall_start`, rechts `tool_execution_start`/`tool_execution_end` (`result.content[].text`, `isError`). **Zugende ist `agent_settled`**, nicht `turn_end` und nicht `agent_end` (die kommen davor) — erst danach darf die Eingabe wieder frei sein. Der Prozess laeuft aus der **Repo-Wurzel** (PI sortiert Sitzungen nach cwd) mit `~/.npm-global/bin` im PATH (dort liegt `pi`, nicht in `~/.local/bin`). **Neue Bilder ueber die Datei-Aenderungszeit** in `<projekt>/charts|cad_images`, nicht aus dem Werkzeugtext: welche Bilder ein Lauf erzeugt, steht dort gar nicht — die Pipeline schreibt sie nebenbei. Ein **Ringpuffer** (`?ab=`) laesst einen neu geladenen Browser dort wieder einsteigen, wo er war. Ein gebundenes Projekt geht als **Systemzusatz** herein (nicht als Prompt, den das Modell vergessen kann) und sagt ausdruecklich, dass es **keine Vorlage** ist. Der Aufseher fasst den Strom nur zusammen — zwei Woerter Antwort sind 75 `message_update`-Ereignisse — und rechnet nichts: der Agent ruft `cae_cli.py` wie im Terminal. Einstieg: **eigener Reiter 🤖 Agent** in `ema.html` (`panel-agent`, ein `<iframe>` auf `/agent` — eine Quelle, kein zweites Layout; die Quelle wird **erst beim ersten Oeffnen** gesetzt, sonst haengt schon beim Seitenstart ein offener NDJSON-Strom an einem Server-Arbeiter) sowie derselbe Knopf in der Kopfzeile; `↗ in eigenem Fenster` fuehrt auf die eigene Seite. Weil die Seite damit bei jedem Neuladen der Oberflaeche neu startet, fragt sie zuerst `/agent/status`: **laeuft schon einer, knuepft sie an** (`?ab=0` zeichnet den Verlauf aus dem Ringpuffer nach) statt die Startmaske zu zeigen, die `/agent/start` ohnehin nur abweisen wuerde. **Vier Dinge fuer die Aufzeichnung:** (1) **Mitlaufen je Spalte als gemerkter Zustand** (`FOLGT`), nicht als Abstandsfaustregel bei jedem Anhaengen — eine einzelne hohe Kachel oder ein Bild, dessen Hoehe erst mit `load` feststeht, liesse die Anzeige sonst mitten im Lauf stehen; wer hochscrollt, bekommt „⤓ Neues" statt weggerissen zu werden, und Bilder ziehen nach `load` nach. **Und die Spalte GLEITET ans Ende, sie springt nicht** (`gleitStart`/`gleitStopp`, `requestAnimationFrame`): das frühere `scrollTop = scrollHeight` stellte die Spalte mit der neuen Kachel schon wieder unten hin — in der Bildschirmaufnahme sah man dann nur, DASS sich etwas geändert hatte, nicht WAS, und gerade rechts ist eine Kachel ein ganzes Rechenergebnis oder ein Bild. Das Tempo ist `rest/GLEIT_TAU_S` (2,5 s Zeitkonstante), nach unten auf `GLEIT_MIN_PX_S`=260 px/s begrenzt: fest wäre eines von beidem falsch — bei einem Zeichen-Anhang links stünde die Spalte sekundenlang nach, bei fünf Kacheln auf einmal liefe sie eine halbe Minute hinterher. Zwei Fallen dabei: die EIGENE Bewegung darf nicht als Bedienung gelten (während des Gleitens steht die Spalte per Definition nicht unten — ohne den `erwartet`-Vergleich schaltete das Mitlaufen sich bei der ersten neuen Kachel selbst ab und „⤓ Neues" erschiene, ohne dass jemand gescrollt hat), und „⤓ Neues" selbst bleibt ein SPRUNG: das ist eine ausdrückliche Bitte, ans Ende zu kommen. Gilt für beide Köpfe, weil PI und Hermes dieselbe Seite bedienen. (2) **Stoppuhr** in der Kopfzeile: Gesamtlaufzeit **und** Dauer des laufenden Zuges, aus den Ereignis-Zeitstempeln (`start_ts` in `/agent/status`), also auch nach einem Neuladen richtig; jede Kachel traegt ihre Zeit. (3) **`sichern()`** schreibt `protokoll_<marke>.md` nach `<projekt>/agent/`, ohne Bindung nach `~/cae_projekte/_agent_laeufe/<marke>/` (fuehrender `_`, sonst taucht der Ordner als Projekt in jeder Liste auf) — **automatisch nach jedem Zugende** und beim Beenden, dazu der Knopf `💾 Sichern`. Bilder werden **verwiesen, nicht kopiert**. Quelle ist die **anhaengende Mitschrift** `ereignisse_<marke>.jsonl`, nicht der Ring: der Ring haelt nur `RINGGROESSE`=4000 Ereignisse und laeuft in einem langen Lauf ueber — ein aus ihm geschriebenes Protokoll verloere dann seinen Anfang. Aus demselben Grund ist `satz["i"]` eine **durchzaehlende Nummer** und nicht die Stelle im Ring, sonst wird `?ab=` nach dem ersten Ueberlauf mehrdeutig. Der **Ordner steht mit dem Start fest** (`zielordner()` haelt ihn), und eine schon laufende Aufnahme **zieht mit** (`Aufnahme.umziehen`, `os.rename` im selben Dateisystem — der offene Schreibgriff bleibt gueltig): wer die Aufnahme vor dem Agenten startet, hatte sonst Video und Protokoll in zwei Ordnern, die eine Minute auseinanderlagen. Die Kennung `<marke>` im Dateinamen haelt mehrere Laeufe **im selben Projektordner** auseinander. (4) **Bildschirmaufnahme** (`getDisplayMedia` + `MediaRecorder`, 5 B/s, 0,7 Mbit/s ≈ 5 MB/min): der Browser sammelt **nichts**, jedes Stueck geht alle 5 s per POST an `/agent/video/stueck` und wird dort angehaengt (`Aufnahme` in `ema_agent.py`) — flacher Speicherbedarf, die Datei ist waehrend des Laufs schon vollstaendig, und bei `VIDEO_MAX_MB` (800) endet sie von selbst. Im Reiter braucht der `<iframe>` dafuer `allow="display-capture"`. **Zwischenruf** (`merken`/`_hinweise_uebergeben`, Route `/agent/hinweis`, eigenes Feld unter dem Prompt): PI nimmt waehrend eines laufenden Zuges keinen zweiten Prompt an — wer aber zusieht, wie der Agent zwanzig Minuten in die falsche Richtung laeuft, soll das sagen koennen, ohne abzubrechen und ohne den Moment abzupassen. Der Ruf wird gemerkt, sofort quittiert und am naechsten Zugende **gesammelt als EIN Auftrag** uebergeben (drei Rufe waehrend eines Zuges sind ein Gedanke, keine drei Auftraege); wartet der Agent ohnehin, geht er direkt durch. Das Feld bleibt waehrend der Arbeit ausdruecklich bedienbar — sonst haette es keinen Zweck. **Video, Pause und Projektakte (nachgereicht):** die Aufnahme liegt an EINEM festen Ort (`VIDEO_ORDNER`, Vorgabe `~/Videos`, ueber `CAE_VIDEO_ORDNER` umstellbar) und nicht mehr beim Projekt — ein Bildschirmvideo ist kein Rechenergebnis; der Bezug zum Lauf steckt im **Dateinamen** (`agent_<marke>_<projekt>.webm`), und `sichern()` schreibt den Pfad ins Protokoll. `umziehen` entfaellt damit ersatzlos. **Waehrend der Server rechnet, wird die Aufnahme angehalten**: `/agent/status` traegt jetzt `rechnet`/`rechnet_was` (`server._rechnet` sieht die Modulglobalen nach dem Muster `_<name>_state` durch — ein neuer Zustand ist damit automatisch erfasst, eine Handliste waere beim naechsten still unvollstaendig), die Seite fragt alle 5 s und ruft `MediaRecorder.pause()/resume()`; `Aufnahme.pausieren` fuehrt nur Buch, damit die gemeldete Dauer die AUFGEZEICHNETE ist. Ohne das besteht ein vierstuendiger Lauf fast ganz aus einem stehenden Fortschrittsbalken und die 800-MB-Grenze ist erreicht, bevor etwas Sehenswertes im Bild war. **`projektakte_schreiben()`** schreibt `AGENTS.projekt.md` bei JEDEM Start — auch ohne Projektbindung. Vorher schrieb sie **nur** `start_agent.sh` und **nur** bei gebundenem Projekt: jeder Browser-Lauf las die Akte des letzten Terminallaufs als seine eigene (gemessen am 03.09. ein Flugzeugantrieb vom 02.09., ueberschrieben mit „Aktuelles Projekt“) — eine falsche Akte ist schlimmer als keine, weil das Modell keinen Anlass hat, an ihr zu zweifeln. **Der Denkprozess ist einstellbar — aus / niedrig / hoch / Standard** (`DENKSTUFEN`, Auswahlfeld in der Startmaske, `denken` an `/agent/start`). Die vier Namen sind die des Menschen, die Uebersetzung steht an EINER Stelle; zwei Leitern nebeneinander waeren die naechste Abschrift. **Die beiden Koepfe koennen es auf VERSCHIEDENEN Wegen, und der Unterschied ist gemessen:** `pi --help` kennt `--thinking off|minimal|low|medium|high|xhigh|max` — eine Flagge, die nur fuer diesen Lauf gilt und nichts hinterlaesst. **`hermes acp` kennt KEIN `--reasoning`** (das gibt es nur am Hauptbefehl, gemessen an `hermes acp --help`), und `hermes_constants.resolve_reasoning_config` liest ausschliesslich `cfg["agent"]["reasoning_effort"]` aus der `config.yaml`, die `HERMES_HOME` meint — kein Schluessel auf oberster Ebene, keine Umgebungsvariable. Genau die ist im Projekt aber auf die GEMEINSAME **verlinkt**; hineinzuschreiben verstellte den Terminalkopf mit und bliebe nach dem Lauf stehen. Deshalb wird sie bei gewaehlter Stufe zur **echten Datei, die bei JEDEM Start neu aus der gemeinsamen erzeugt wird** — dieselbe Disziplin, mit der `AGENTS.projekt.md` gegen Drift gebaut ist: eine Kopie, die nie altert, weil sie nie alt wird. Bei „Standard" bleibt es bei der Verknuepfung, und zurueck auf Standard wird sie wiederhergestellt. Geschrieben wird **ohne PyYAML** (das liegt nicht im venv, und eine Abhaengigkeit fuer eine Zeile waere der falsche Preis): `yaml_agent_setzen` setzt EINEN Schluessel im `agent:`-Block, behaelt die Einrueckung, zaehlt einen auskommentierten Schluessel NICHT als vorhanden und faellt bei Flow-Mappings aufs Anhaengen zurueck. **Was die Stufe wirklich bewirkt, ist durch PIs rpc-Strom gemessen** — also ueber den Weg, den der Kopf geht, nicht an der rohen Ollama-API: `off` 2173 Denkzeichen / 26,6 s · `low` 3620 / 29,9 s · `high` 13443 / 99,7 s. Die Leiter wirkt also stark (hoch = 6x Denken, 4x Zeit), aber **„aus" ist bei PI+Ollama keine Abschaltung, sondern die kleinste Stufe** — an der rohen API schaltet `think:false` das Denken wirklich auf null (0 Zeichen, 0,7 s statt 1,5 s), ueber PI nicht. Der Hinweistext in der Maske sagt genau das; ein erster Entwurf trug dort die API-Zahlen und waere irrefuehrend gewesen. **Nebenbefund, der dazu gehoert:** mit Denken verbraucht das Modell sein Antwortbudget zuerst im Denken — an der rohen API mit `num_predict=1200` kamen bei `low` und `high` gemessen **0 Zeichen Antwort** heraus, bei `think:false` 3886. Das ist derselbe Grund, aus dem `ema_report.call_ollama` seit jeher `think:false` sendet. Die Terminalwege brauchten nichts: `start_agent.sh` und `start_hermes.sh` sammeln unbekannte Flaggen in `ARGS` und reichen sie durch, also gehen `--thinking high` bzw. `--reasoning high` dort schon. Der Studio-Kopf erbt es von `PiKopf`. Die Stufe steht im Startereignis und damit im `protokoll_*.md` des Laufs — womit gedacht wurde, gehoert zum Ergebnis. Test: `test_agent.py`. **Zweiter Agentenkopf: Hermes (Reiter 🪽 neben 🤖 PI).** `class Lauf` ist in eine Basis `Kopf` (Ringpuffer, Mitschrift, Bilder, Zwischenruf, Protokoll, Aufnahme, Projektakte — alles Gemeinsame) und zwei Adapter `PiKopf`/`HermesKopf` zerlegt; `LAUF`/`HERMES`/`KOEPFE`/`kopf(name)` sind die Auswahl, und **die fuenfzehn `/agent/…`-Routen bleiben EINE Menge**: `server._agent_kopf()` liest `?kopf=` (bei POST auch aus dem Rumpf) und faellt ohne Angabe auf PI zurueck, sodass eine aeltere Seite unveraendert weiterlaeuft. Ebenso ist `ema_agent.html` **eine** Seite fuer beide (`const KOPF` aus der Abfragezeichenkette, jede Adresse durch `K()`) — ein zweites HTML waere die Kopie, die beim ersten Fehlerbericht auseinanderlaeuft, genau der Grund, aus dem PI und Hermes schon jetzt EINE `SKILL.md` lesen. Angesprochen wird **`hermes acp`** (Agent Client Protocol), nicht `hermes serve` — dessen eigene Weboberflaeche auf :9119 waere ein Fremdkoerper ohne Stoppuhr, Protokoll, Projektbilder und Aufnahme. Die Form ist gemessen: zeilengetrenntes **JSON-RPC 2.0 auf stdout, Protokoll auf stderr** (deshalb `_stderr_ziel()` = `PIPE` und **nicht** `STDOUT` wie bei PI — eine eingemischte Logzeile zerlegt den Strom; durchgereicht wird nur `[ERROR]`/`[CRITICAL]`/`Traceback`, sonst stuenden 55 Zeilen Plugin-Registrierung je Start links); `initialize` → `session/new {cwd, mcpServers}` → `result.sessionId`; danach `session/prompt`, und **die JSON-RPC-Antwort auf genau diese Anfrage IST das Zugende** (`stopReason`) — der eine Punkt, an dem ACP besser ist als PIs zu erratendes `agent_settled`. Waehrend des Zuges `session/update` mit `agent_thought_chunk`/`agent_message_chunk`/`tool_call`/`tool_call_update` (nur `completed`/`failed`, nicht der Zwischenstand)/`usage_update`. **Freigabe-Rueckfragen wurden 0 mal gemessen**, werden aber beantwortet UND in den Strom geschrieben: unbeantwortet stuende der Zug still hinter einer weiterlaufenden Uhr, und stillschweigend zuzustimmen waere schlimmer als die Rueckfrage. Zwei Dinge sind bei Hermes anders und stehen deshalb in der Maske: **kein `--append-system-prompt`** (`KANN_SYSTEMZUSATZ=False`) — der stehende Stand geht ueber `AGENTS.projekt.md` hinein, das der Kopf ohnehin bei jedem Start schreibt; und **sein Gedaechtnis haengt am Projekt** — `HERMES_HOME` wird von `hermes acp` befolgt (gemessen: `state.db` landet dort), also zeigt `_umfeld()` es auf `<projekt>/_agent/hermes` (geteiltes `config.yaml`/`.env`/`skills` **verlinkt, nicht kopiert**, sonst arbeiten Terminal- und Browserkopf nach zwei plausibel aussehenden Konfigurationen). Daraus folgt `projektpflicht` in `/agent/auswahl`: die Startmaske laesst Hermes ohne Projektwahl nicht los — im falschen Projekt serviert er das an einer anderen Auslegung Gelernte als Tatsache, derselbe Grund, aus dem `start_hermes.sh` am TTY zuerst die Projektmatrix zeigt. `sitzungen()` bleibt bei Hermes **leer**: seine Sitzungen liegen in der `state.db`, ACP kann sie erst NACH dem Start auflisten, und ein nachgebautes fremdes SQL-Schema waere die naechste stille Kopie. **Durchsichtige Feldbilder in der rechten Spalte:** die Bilder aus `ema_feldbild` tragen einen Alphakanal, und `.kachel img` hat den Vorgabegrund **weiss** — ohne eigene Regel laege die Durchsicht also auf Weiss und waere nicht als solche zu erkennen. `kachelBild` haengt Dateien mit dem Praefix `feld_` die Klasse `durchsicht` an (dunkles Schachbrett). Gilt fuer beide Koepfe, weil beide dieselbe Seite bedienen und die Bilder ueber denselben Bilderpfad (`<projekt>/charts`, Aenderungszeit) hereinkommen. Test: `test_agent.py`  **Frühere Läufe sind jetzt wieder aufrufbar.** `sichern()` schrieb nach jedem Zug ein `protokoll_*.md` und eine `ereignisse_*.jsonl` — gelesen hat das nie jemand, es gab keinen Weg zurück; für den, der davorsitzt, ist „geschrieben, aber unerreichbar" dasselbe wie „nicht gespeichert". `laeufe_liste()`/`lauf_lesen()` + die Routen `/agent/laeufe`, `/agent/lauf` und `/agent/steckbrief` sind der Gegenweg; die Seite spielt einen alten Lauf über **dieselben** Zeichenfunktionen wie den lebenden ab (`SPALTEN` schaltet nur das Ziel um). Die Übersicht liest eine Mitschrift dabei **nie ganz ein** (`_lauf_ueberblick`, ein Durchgang, JSON nur für die Zeilen, die sich als interessant ausweisen) — eine gemessene Mitschrift ist 9,4 MB mit 140.872 Ereignissen; `lauf_lesen` deckelt auf `RINGGROESSE` und schneidet **vorn** ab. **`_rechnungen_melden()`** ist der zweite, belastbarere Weg in die rechte Spalte: was `cae_cli.py` nach `<projekt>/rechnungen/` legt, wird über die Änderungszeit gefunden — genau wie die Bilder in `charts/`. Das musste sein, weil der erste Weg bei Hermes **gemessen unterbrochen** ist: ruft das Modell in EINEM Zug mehrere Werkzeuge auf, schickt `hermes acp` v0.20.5 je ein `tool_call`, aber **kein einziges** `tool_call_update` — nachgestellt mit einem eigenen ACP-Klienten (1 Werkzeug → Aufruf + Update; 3 Werkzeuge → 3 Aufrufe, 0 Updates). Der Lauf vom 04.09. zeigt es: 1.562 Ereignisse, 3 Werkzeugaufrufe, 0 Ergebnisse, rechte Spalte leer. `_offene_werkzeuge_abschliessen()` benennt am Zugende, was ohne Rückmeldung blieb, statt zu schweigen oder etwas zu erfinden. **Und die Ergebnisse werden nachgelesen, statt nur beschriftet zu werden:** verloren sind sie nämlich nicht — Hermes schreibt jedes Werkzeugergebnis in `<HERMES_HOME>/state.db` (`messages`, `role='tool'`, Inhalt als JSON mit `output` bzw. `content`), denn das Modell bekommt sie ja auch. `_ergebnisse_nachlesen()` holt am Zugende genau die dieses Zuges von dort (**nur lesend**, `mode=ro` + Zeitgrenze — die Datei gehört dem laufenden Hermes) und füllt die stummen Kacheln mit dem **echten** Text; `_offene_werkzeuge_abschliessen()` fällt nur noch dort auf den ehrlichen Platzhalter zurück, wo auch die Ablage nichts hergibt. Zugeordnet wird der **Reihe nach**, nicht über die Kennung: ACP vergibt `tc-…`, die Ablage `call_…` — zwei Nummernkreise. `_zerlegen()` liest dabei mit `JSONDecoder.raw_decode` in der Schleife, weil eine Zeile gemessen **mehrere** hintereinander geschriebene Objekte tragen kann (ein einzelnes `json.loads` scheitert mit „Extra data“) und weil hinter dem letzten Objekt Modellkontext stehen kann (`[Subdirectory context discovered: …]` samt ganzer CLAUDE.md, gemessen 8.109 Zeichen) — der gehört nicht in die Ergebniskachel, wird aber als Zeile gemeldet statt verschluckt. **Tempo:** `HermesKopf.tempo()` liest `session_model_usage` (exakte `output_tokens` je Sitzung, ohne den `title_generation`-Eintrag) und bildet aus zwei Abfragen die **gemessene** Rate; `Kopf.tempo()` gibt nichts zurück, weil sich aus einem Textstrom Zeichen zählen lassen, aber keine Token — die Seite zeigt dann ihr Zeichentempo und schreibt „Z/s“ daran. **Ein Zug, der nie endet, ist jetzt sichtbar und lösbar.** Gemessen am 04.09.: Hermes schickte auf `session/prompt` keine Antwort mehr — kein Text, kein Werkzeug, kein Fehler. `beschaeftigt` blieb damit stehen, `fragen()` wies jede weitere Eingabe mit „Der Agent arbeitet noch“ ab, und der einzige Ausweg war, den ganzen Lauf zu beenden und die Sitzung zu verlieren; die Zustandspille behauptete unbeirrt „arbeitet“, während die Arbeitsleiste daneben korrekt „nichts läuft“ zeigte. `Kopf.letztes_ts`/`zug_ab` führen jetzt mit, wann zuletzt IRGENDETWAS kam — ohne diese Marke ist ein hängender Zug von einem langen nicht zu unterscheiden — und `zustand()` liefert `still_sek`, `zug_sek` und `prozess_lebt` an die Leiste. Die zeigt eine eigene **Agent**-Leuchte („arbeitet · 0:42“ bzw. bernsteinfarben „still seit 8:13“), korrigiert die Pille oben und bietet ab 450 s `POST /agent/freigeben` an. Die Schwellen (120 s Warnung, 450 s Freigabe) liegen bewusst **über** der Dauer eines langen Werkzeugaufrufs — während `sleep 180 && status` kommt zu Recht nichts, und Hermes lässt ein Werkzeug bis 420 s laufen. `freigeben()` beendet den Agenten **nicht**: der Prozess läuft weiter, eine später doch noch eintreffende Antwort erscheint im Strom, und genau das steht auch im Verlauf — ein stiller Neustart des Zuges wäre schlimmer, dann liefen zwei nebeneinander, ohne dass es jemand weiß. **Die Bildschirmaufnahme richtet sich jetzt nach der ERGEBNISSPALTE, nicht danach, ob der Server rechnet.** Die alte Regel („Server rechnet → Pause“, begründet damit, am Bild ändere sich dann nichts außer einem Fortschrittsbalken) ist gemessen falsch: im Lauf vom 04.09. kamen **mitten im Rechenlauf fünf Bilder** in die rechte Spalte (Querschnitt, Seitenansicht, Luftspalt, Feldbild, Feld unter Last) — angehalten wurde also genau während der einzigen Momente, die aufzuheben sich lohnt. Jetzt setzt jede Kachel, jedes Bild, jeder Auftrag und jedes Scrollen in der Ergebnisspalte die Uhr zurück (`rekTaetig`), und beim Erscheinen wird SOFORT fortgesetzt statt erst beim nächsten Wächterlauf. **Wichtiger noch: es wird mitgeschrieben, WANN was geschah.** `Aufnahme.marke()` sammelt je Ereignis die **Videosekunde** (verstrichene Zeit *minus* Pausen — die Wanduhr läge mit jeder Pause weiter daneben; der Browser schickt seine eigene Rechnung mit, weil er den `MediaRecorder` genauer kennt), und `beenden()` legt daneben eine `.marken.tsv` **und ein ausführbares `.schnitt.sh`**: benachbarte Marken werden zu einem Stück verschmolzen (`VOR_S`/`NACH_S`/`VERSCHMELZEN_S`), jedes Stück wird geschnitten und alle werden aneinandergehängt. Bewusst **neu kodiert statt `-c copy`** — kopierend schnitte ffmpeg an Schlüsselbildern und träfe den Moment um Sekunden daneben. Damit ist die Pause nur noch Platzersparnis und kein Zwang mehr: die Schaltfläche „Leerlauf auslassen“ schaltet sie ab, dann wird alles aufgenommen und hinterher geschnitten. **Zweiter gemessener ACP-Fehler, gleicher Tag:** `skill_view("cae-orchestrator")` antwortet in `hermes acp` v0.20.5 mit *Skill 'cae-orchestrator' not found* — **obwohl** `hermes skills list` ihn zeigt (Quelle `local`, Trust `local`, `skills.trusted_project_dirs` enthält den Repopfad) und derselbe Aufruf in einem gewöhnlichen Python-Prozess mit demselben `HERMES_HOME` und demselben Arbeitsverzeichnis gelingt; mit einem eigenen ACP-Klienten nachgestellt, also nicht vom Server verursacht. Die Ursache liegt in Hermes' Projekt-Skill-Auflösung (`agent.skill_utils.get_project_skills_dirs` -> `find_project_root` über `TERMINAL_CWD`/`Path.cwd()`, während die ACP-Sitzung ihren cwd in einer eigenen Contextvar hält, `agent/runtime_cwd.py`) und wird hier nicht geflickt. Statt dessen nennt **jede** Startunterlage den Dateipfad `.agents/skills/cae-orchestrator/SKILL.md` ausdrücklich (`AGENTS.md`, die im Browser erzeugte `AGENTS.projekt.md`, beide Startskripte): eine Datei lesen statt suchen — ein Agent, der den Skill für abwesend hält, rechnet ohne Verben, Laufzeiten, Exit-Codes und Fallen los.|
| `ema_studio.html` / `agent_gemein.js` (Routen `/studio…`, Reiter 📱 Studio) | **Dritter Agentenkopf, einspaltig, vom Handy aus bedienbar.** `ema_agent.html` ist fuer den Schreibtisch und die Bildschirmaufnahme gebaut: zwei grosse Spalten und ein Ziehgriff auf Mausereignissen — auf einem Handy unbedienbar, derselbe Befund, aus dem `ema_mobil.py` entstand. Diese Seite zeigt **alles untereinander in der Reihenfolge des Geschehens** (Frage rechts, Antwort links, Denken einklappbar, Werkzeugzeile schmal, Ergebnis und Bild als Karte **an ihrer Stelle im Verlauf** statt in einer zweiten Spalte — zwei Spalten sind zwei Zeitachsen, und man liest unwillkuerlich die eine als Fortsetzung der anderen). **Geteilt wird nicht das Layout, sondern das Verhalten:** `agent_gemein.js` traegt Kopfklammer (`KOPF`/`K`/`$`/`esc`), Ereignisstrom (`lauschen`/`verarbeiten`/`verarbeitenStumm`), Stoppuhr, Mitlaufen und Gleiten, Archiv, Arbeitsabfrage und die **ganze Bildschirmaufnahme** — rund 350 Zeilen, die als zweite Abschrift beim ersten Fehlerbericht auseinandergelaufen waeren (dasselbe Argument, aus dem alle Koepfe EINE `SKILL.md` lesen). Die Grenze ist ein Kriterium und keine Geschmacksfrage: **in der geteilten Datei steht, was VERHALTEN ist; in der Seite, was AUSSEHEN ist.** Sie ruft deshalb in die Seite zurueck (`links`, `kachelText`, `kachelBild`, `zustand`, `denkenUm`, `ordnerZeigen`, `gesichertZeigen`, `arbeitZeigen`), und beide Seiten sind klassische Skripte im selben globalen Gueltigkeitsbereich — eine zweite `let`-Deklaration desselben Namens ist ein Syntaxfehler, den keine Datei fuer sich zeigt, weshalb `test_studio.py` `node --check` ueber **geteilte Datei plus Seite zusammen** laufen laesst. **Der Kopf** (`ema_agent.StudioKopf`, eine Zeile in `KOEPFE`) ist ein eigener `pi`-Prozess mit eigenem Ring, eigener Sitzung und eigener Mitschrift: er steht ausdruecklich NEBEN einem rechnenden PI. Zwei Dinge fallen erst durch dieses Nebeneinander auf und sind hier behoben bzw. benannt: **`AGENTS.projekt.md` wird nicht mehr ueberschrieben, solange ein anderer Kopf laeuft** (der zweite Kopf taeuschte dem ersten sonst beim naechsten Lesen ein fremdes Projekt vor; sein eigener Stand reist ohnehin ueber `--append-system-prompt`, und wo das nicht geht, wird es **gesagt** statt verschwiegen), und **`VIDEO` ist EINE Aufnahme je Server** und nicht je Kopf — die Seite meldet ehrlich, dass ein anderer Kopf schon aufnimmt. **Zugang:** als einzige Agentenseite steht sie absichtlich im Heimnetz und traegt deshalb die Tokenwache des Handy-Pfads (`ema_mobil.token`, dasselbe Geheimnis — ein QR deckt beide Wege): `/studio` und `/agent/…?kopf=studio` sind von `127.0.0.1` offen und von aussen nur mit `?t=`; `pi`/`hermes` bleiben unberuehrt, sie waren nie von aussen gemeint. Die Wache sitzt in **einem** `before_request` und nicht an fuenfzehn Routen — die naechste neue Route waere sonst die, die jemand vergisst. Abgewiesen wird die SEITE mit einer Seite (Eingabefeld fuers Token), nicht mit einem JSON: der Startbildschirm-Eintrag (`mobil/studio.webmanifest`) startet unter `/studio` ohne `?t=`, denn ein Token gehoert nicht in ein Manifest, das jeder lesen kann. `/studio/zugang` ist schaerfer — **nur localhost**, sonst holte sich jeder im WLAN das Token ab —, liefert URL, LAN-Adresse und die **QR-Modulmatrix** (`ema_mobil.qr_matrix`, `segno`/`qrcode` wenn vorhanden, sonst `None` und die Adresse im Klartext: ein halb richtiger QR scannt scheinbar und fuehrt ins Leere). **Hochformat mit fester Aufloesung — nur hier.** Ein Reel und ein Short sind 1080x1920; nimmt man ein Fenster in Fensterform auf, entsteht ein 16:9-Video, aus dem der Hochkantausschnitt erst hinterher geschnitten wird — und dann entscheidet sich **beim Schneiden**, was im Bild ist. Deshalb steht der Verlauf in einer Buehne von genau dieser Pixelgroesse (`FORMATE`: 9:16 als Vorgabe, dazu 4:5, 1:1 und „frei"), die per `transform: scale()` ins Fenster passt: die Anordnung ist damit unabhaengig von der Fenstergroesse, und der Zuschnitt steht **vor** der Aufnahme fest. Skaliert wird die ganze Buehne und nicht ihre Schriftgroessen — sonst saehe jede Aufnahme anders aus; die feste Buehne hat deshalb einen **eigenen Schriftsatz** (`#buehne.fest …`, rund doppelt so gross wie eine Bedienoberflaeche, weil ein Reel auf einem Telefon gelesen wird). Unter `FEST_AB_PX`=760 entfaellt das: dort IST der Schirm schon hochkant, und die Seite sagt das (`📱 fuellt den Schirm`), statt ein wirkungsloses Auswahlfeld stehen zu lassen. **Was wirklich aufgenommen wird, steht daneben:** die Buehne ist 1080x1920 gross, sitzt aber verkleinert auf dem Schirm, und aufgenommen werden dessen Bildpunkte — ein 1000 px hohes Fenster liefert gemessen 527x937, die der Zuschnitt auf 1920 hochrechnet. Die Pille sagt das mit Zahl und Warnfarbe, statt dass hinterher jemand raetselt, warum das Reel weich aussieht. **Und der Zuschnitt wird nicht geraten:** beim Aufnahmestart schreibt die Seite ueber den Rueckruf `nachAufnahmeStart` eine Marke mit Buehnenrechteck, Fenster- und Aufnahmegroesse; `ema_beitrag.zuschnitt` macht daraus `crop=…,scale=1080:1920` — **nur** wenn sich Aufnahme und Fenster in beiden Achsen im selben Verhaeltnis abbilden (Reiter- oder Fensteraufnahme). Wurde der ganze Bildschirm aufgenommen, sitzt das Fenster irgendwo darin, das laesst sich nicht wissen — dann steht keine Zuschnittzeile da, sondern der Satz, warum nicht. **Der gelbe Werkzeugkasten bricht um, statt hinauszulaufen:** `white-space:pre` mit `overflow-x:auto` in einem Flex-Element mit `min-width:auto` durfte nicht schmaler werden als sein Inhalt und lief rechts hinaus statt zu scrollen — der Befehl war abgeschnitten, und in einer Aufnahme ist das endgueltig, weil dort niemand nachscrollt. **Die Ergebniskachel geht den umgekehrten Weg: sie behaelt ihre SPALTEN und passt die SCHRIFT an.** Umbrechen zerstoert eine Kennwertetabelle, scrollen versteckt sie, ein Hoehendeckel schnitt mitten hinein (gemessen: der Steckbrief war nach `safety_factor_fem` zu Ende). `preAnpassen` misst deshalb die Zeichenbreite der Schrift **einmal am DOM** (statt 0,6 em zu raten) und rechnet den Schriftgrad so, dass die **ausgerichteten** Zeilen hineinpassen — erkannt an der Spaltenluecke (zwei oder mehr Leerzeichen mitten in der Zeile, ein Tabulator, oder eine Zeile, die mit einem Rohrzeichen anfaengt und aufhoert). Drei Anlaeufe waren noetig, jeder wegen einer Messung: das 90. Hundertstel ueber ALLE Zeilen fiel auf die 228 Zeichen Prosa der `welle`-Ausgabe herein und drueckte die Kachel auf den Boden; ein blosses `includes('|')` hielt denselben Satz fuer eine Tabelle, weil `(|B| p95 …)` darin steht; und ohne ein Zeichen Luft brach eine 94 Zeichen breite Tabelle um, weil nach dem Abrunden 93 passten. Prosa DARF umbrechen — gemeldet wird nur, wenn die ausgerichteten Zeilen selbst nicht passen (der `paarvergleich` ist gemessen 418 Zeichen breit und passt in kein Hochformat; dann steht das an der Kachel statt einer stillen Umbruchwueste). **Und die Antwort wird als Markdown gesetzt** (`markdown()` zwischen `<<MD-START>>`/`<<MD-END>>`, von `test_studio.py` mit `node` gegen feste Beispiele geprueft — dasselbe Verfahren wie beim JS-Spiegel in `test_topology.py`): Ueberschriften, Fett/Kursiv, Code, Listen, Zitate, Trennlinien und **Tabellen**. Die Tabelle ist der eigentliche Grund: eine Feldanalyse IST eine Tabelle, und `| B_gap | 0,799 T |` als Rohtext ist keine. Vier Dinge sind daran nicht beliebig: zerlegt wird der **rohe** Text und `esc()` laeuft pro Stueck (erst escapen, dann zerlegen, hiesse `>` ist `&gt;` und ein Zitat kein Zitat mehr); ein weicher Zeilenumbruch des Modells wird zum **Leerzeichen** und nicht zu `<br>` (sonst franst die rechte Kante dort aus, wo das Modell bei achtzig Zeichen umbrach) waehrend zwei Leerzeichen am Zeilenende weiter ein harter Umbruch sind; Kursiv nur an Wortgrenzen, sonst zerlegt `em_field_load.png` sich selbst; und gesetzt wird je **Bild** (`requestAnimationFrame`) statt je Delta — PI schickt fuer eine Antwort gut hundert davon. Der ROHE Text bleibt dafuer an der Blase (`dataset.roh`) haengen: aus gerendertem HTML laesst er sich nicht zurueckgewinnen. `agent_gemein.js` ruft dafuer den Rueckruf `blaseFuellen`; wo es ihn nicht gibt (`ema_agent.html`), bleibt es beim Klartext. **Die Fussleiste ist zwei Zeilen hoch und zeigt, wer gerade was macht.** Sie hatte vier: Arbeitsanzeige, Zwischenrufhinweis, Eingabe — und eine vierte nur fuer den Ablagepfad, der als abgeschnittene Zeichenkette dauerhaft Platz belegte fuer eine Angabe, die man einmal am Tag braucht. Der Pfad sitzt jetzt am Sicherungsknopf (`title`, immer abrufbar) und erscheint bei einer Sicherung **von Hand** als `sys`-Zeile im Verlauf, wo er chronologisch hingehoert; `#p_gesichert` gibt es nicht mehr, und `agent_gemein.js` fasst kein seitenspezifisches Element mehr an (`sichernJetzt` meldet Erfolg UND Fehler ueber `gesichertZeigen`, mit `hand: true` fuer die Sicherung von Hand). Das Haekchen „Denken zeigen" zog an das rechte Ende der Arbeitszeile — damit faellt die vierte Zeile weg und die Eingabezeile bekommt die volle Breite fuer 📣, Feld und ➤. Statt einer einzeiligen Zeichenkette mit Auslassungspunkten steht dort jetzt dieselbe **Lampenzeile** wie am Schreibtisch, `lampe(an, symbol, kopf, text, klasse)` mit gleicher Signatur in beiden Seiten: 🤖 Agent (immer, solange der Kopf laeuft — `arbeitet · m:ss` / `wartet auf dich` / bernstein `still seit …` mit `🔓 Sperre loesen` ab `STILL_FREIGABE`), dazu ⚙ Rechnung, 🌐 Recherche, 🧮 Loeser, 🖥 GPU, 🧠 Modell, ⚡ Tempo und 🔧 Werkzeug (s. `ema_werkzeugstand.py`) — hier **nur wenn taetig**, waehrend am Schreibtisch alle stehen: dort hat die Spalte Platz und eine dunkle Lampe ist selbst eine Aussage, hier ist die Buehne 1080 px breit. Es gibt weiterhin **keine Lampe „Modell denkt"** — Ollama meldet ueber `/api/ps` nur, was GELADEN ist. Auf der festen Buehne haben die Lampen ihre eigene Groesse (`#buehne.fest .lampe`); unter `FEST_AB_PX` bleiben sie **eine wischbare Zeile** (`flex-wrap:nowrap` + `overflow-x:auto`) — umbrechend nahmen sie am Handy gemessen sechs Zeilen und schoben das Gespraech aus dem Bild, und dort sass die Leiste vorher richtig. **Bilder haben ihre Groesse zurueck.** Gemeldet als „die Bilder werden nicht dargestellt, da sind nur Linien“ — und genau das war es: `#strom` ist eine SPALTEN-Flexbox, deren Kinder per Vorgabe `flex-shrink:1` tragen. Sobald der Verlauf laenger wird als die Buehne, staucht der Browser die Kacheln in der Hoehe, statt zu scrollen, und ein `<img>` mit `height:auto` hat keine feste Inhaltshoehe, die das aufhielte: es wird zuerst und am staerksten zusammengedrueckt, uebrig bleibt ein weisser Strich. `#strom > *{flex:0 0 auto}` — nichts im Strom schrumpft, gescrollt wird, dafuer ist `overflow-y` da. Die Schreibtischseite war nie betroffen, ihr `.strom` ist ein gewoehnlicher Block; das ist zugleich die Gegenprobe zur Ursache. Dazu die Groesse selbst: **die Kachel gibt die BREITE vor, die Hoehe folgt dem Seitenverhaeltnis** (`width:100%;height:auto`) — beides ist noetig, `width:100%` allein liess ein 700 px breites Diagramm auf der 1080-px-Buehne klein und verloren stehen, `height:auto` allein liesse es verzerren, sobald der Hoehendeckel der Buehne greift; der traegt deshalb `object-fit:contain`. Ein Bild, das NICHT kommt, war von einem gestauchten nicht zu unterscheiden (beides ein weisser Strich) und sagt jetzt, was fehlt. **Und die fertige Aufnahme ist abspielbar:** sie endete bisher mit zwei Zeilen, die den PFAD nannten — dieselbe Lage wie bei den Agentenlaeufen vor `/agent/laeufe`, und am Handy gibt es kein Dateisystem zum Nachsehen. `agent_gemein.js` ruft beim Ende den (optionalen) Rueckruf `nachAufnahmeEnde(a)`, beide Seiten haengen daraus eine Kachel mit `<video controls>` in den Verlauf, und `GET /agent/video/datei/<name>` liefert sie aus `VIDEO_ORDNER` — auf `_safe_name` und die zwei Endungen begrenzt, die der Recorder ueberhaupt schreibt, und mit `conditional=True`, damit man springen kann, ohne 80 MB vorher zu laden. Bild- und Videoadresse gehen durch `K()`: vom Handy aus tragen sie damit Kopf und Token wie jede andere Adresse. **Aufgenommen wird die BUEHNE, nicht der Reiter.** Ein Reiter-Mitschnitt ist ein Bild in Fensterform, in dem die Buehne irgendwo sitzt — der Hochkantausschnitt entstuende erst hinterher beim Schneiden, und bis dahin weiss niemand genau, was im Bild landet. Der Browser kann das selbst: `CropTarget.fromElement($('buehne'))` + `track.cropTo` (Region Capture) schneidet eine SELBSTaufnahme auf ein DOM-Element zu. Zwei Bedingungen haengen daran und stehen deshalb in der Seite: die Aufnahme muss der eigene Reiter sein (`aufnahmeOptionen()` setzt `preferCurrentTab` + `selfBrowserSurface`, und `surfaceSwitching:'exclude'`, weil ein Wechsel den Zuschnitt ungueltig machte), und der Zuschnitt muss VOR dem ersten aufgezeichneten Bild stehen — `agent_gemein.js` **wartet** deshalb auf `nachAufnahmeStart` und tut es zwischen `new MediaRecorder` und `REK.start()`: davor gaebe es keinen Recorder, dessen Marke `rekTaetig` schreiben koennte, danach laegen die ersten Sekunden ungeschnitten in der Datei. Was das NICHT aendert, ist die Aufloesung: zugeschnitten wird in den Bildpunkten, die der Reiter wirklich hat — eine auf 527x937 verkleinerte Buehne liefert 527x937, und die Pille sagt das weiterhin. Die Marke heisst dann `Bereichsaufnahme der Buehne` statt der Rechteckangabe, und `ema_beitrag.zuschnitt_lage` unterscheidet daraufhin **drei** Faelle (`fertig` · `berechnet` · `unbekannt`): schon zugeschnitten ist etwas anderes als „die Lage ist unbekannt“, auch wenn in beiden Faellen keine ffmpeg-Zeile herauskommt — sonst stuende unter einem perfekt zugeschnittenen Reel „ohne Zuschnitt“. Kann der Browser es nicht, sagt die Seite es und faellt auf den gerechneten Zuschnitt zurueck. **Zwei Verfahren, in dieser Reihenfolge:** `restrictTo` (Element Capture) nimmt NUR den Teilbaum auf — was darueber liegt, ist nicht im Bild; `cropTo` (Region Capture) schneidet das Reiterbild auf das Rechteck zu und laesst Verdeckendes drin. Also erst das schaerfere. Gepruefte wird an der SPUR und nicht an `MediaStreamTrack.prototype`: beide Methoden haengen an `BrowserCaptureMediaStreamTrack`, das nur eine Selbstaufnahme liefert — gemessen (Chromium 152) ist `MediaStreamTrack.prototype.cropTo` `undefined`, waehrend die Spur die Methode sehr wohl hat. **Und die Seite merkt, wenn sie veraltet ist:** ein Agentenlauf dauert Stunden, die Seite bleibt so lange offen, und eine Aenderung an ihr wirkt erst nach dem Neuladen. Gemessen am 08.09.2026: die Bereichsaufnahme lag um 10:19 auf der Platte, der Mitschnitt um 10:27 nahm trotzdem den ganzen Reiter auf, weil der Reiter seit 09:44 offen war — die Marke traegt die alte Rechteckform, und keine der beiden neuen Zeilen steht daneben. Nichts sagte es, und die Suche ging in den Code statt auf „Strg+R". `ema_werkzeugstand.stand_oberflaeche()` (eine EIGENE Liste neben `PHYSIK` — ein Knopfumbau darf nicht wie eine Modelaenderung aussehen) reist ueber `/agent/arbeit` mit; `seiteVeraltet()` merkt sich den Stand beim Oeffnen und sagt EINMAL Bescheid, wenn er sich aendert. Neu geladen wird nicht von selbst: mitten in einem Lauf ist das eine Entscheidung des Menschen. Test: `test_studio.py` |
| `ema_beitrag.py` (Verb `beitrag`, Route `/studio/beitrag`) | **Beitragsentwuerfe fuer Instagram und X aus dem, was gerechnet wurde.** Das Material kommt aus `ema_steckbrief.steckbrief` und nicht aus dem Gespraech: der Steckbrief weiss, welche Stufe eine Kennzahl geliefert hat und was fehlt, waehrend ein Beitrag aus dem Chatverlauf jede unterwegs geschaetzte Zahl uebernimmt — und **veroeffentlicht**. Aus demselben Grund wird die Regel „keine Zahl ohne Deckung im Material" nicht nur in den Prompt geschrieben, sondern hinterher **gemessen**: `ungedeckte_zahlen` vergleicht jede Zahl des Entwurfs mit dem Material (Runden ist gedeckt — 0,7994 → 0,80 —, Erfinden nicht; Hashtags und Jahreszahlen bleiben aussen vor) und haengt die Funde als Hinweis an. Eine Bitte an ein Sprachmodell ist keine Zusicherung. Die Formen sind gemessen und nicht dem Modell ueberlassen: X 280 Zeichen je Beitrag, Faden bis 3 — und **zu lang heisst umbrechen, nicht abschneiden** (im ersten echten Lauf endete Teil 1 bei 274 von 280 Zeichen mit „Achtung: Sicherheitskriterien…", also fiel ausgerechnet die Einschraenkung weg, wegen der man den Beitrag lesen sollte); Instagram 2200 Zeichen mit 8–15 Hashtags. Bilder holt `ema_agent.bilder_im_projekt` (**eine** Bildersuche fuer Agentenspalte und Beitrag), Reel-Vorschlaege entstehen aus der `.marken.tsv` der Bildschirmaufnahme ueber `ema_agent.stuecke_aus_marken` — **dieselbe** Gruppierung, aus der auch das `schnitt.sh` entsteht, sonst zeigte der Vorschlag andere Sekunden als geschnitten werden; die fertige `ffmpeg`-Zeile wird gezeigt, nicht ausgefuehrt. Jeder Entwurf traegt eine **Herkunftsfussnote** (welche Kennzahl aus welcher Stufe) und landet unter `<projekt>/beitraege/<zeit>_<kanal>.md` **und** ueber `ema_steckbrief.ablegen` in `rechnungen`/`evolution`, wie die uebrigen entscheidenden Verben. **Veroeffentlicht wird nichts** — kein Netzweg nach draussen, keine Zugangsdaten, kein Knopf dafuer; kopiert wird von Hand. Das Verb gibt es, damit der Agent dasselbe Werkzeug benutzt wie der Mensch: ein Knopf, den nur die Oberflaeche hat, ist fuer ihn nicht vorhanden — und ein Agent, der Beitraege von Hand schreibt, erfindet Zahlen. Test: `test_studio.py` |
| `ema_llm.py` | **Die EINE Stelle, an der dieses Werkzeug ein Sprachmodell anspricht.** Es hatte **sechs** eigene Anlaufstellen -- `ema_report` (`/api/generate`), `ema_chat`, `ema_text2ema`, `ema_optimize`, `ema_design_ai` (alle `/api/chat`) und `ema_experts` (`/api/generate`) --, jede mit eigenem `urllib`-Aufruf und fest auf Ollamas eigenes Protokoll verdrahtet. Ein im Katalog eingetragener API-Anbieter wirkte damit nur fuer die Agentenkoepfe; das Werkzeug selbst sprach weiter ausschliesslich mit Ollama. **Der Entwurf: der Ollama-Rumpf bleibt die INNERE Sprache.** Die sechs Aufrufer bauen ihre Anfrage weiter genauso und lesen die Antwort weiter genauso; `senden(anfrage, art)` schickt sie bei einem **lokalen** Anbieter **Byte fuer Byte unveraendert** weiter und uebersetzt nur fuer eine API, die Antwort zurueck in dieselbe Form. Das ist die risikoaermste Bauform: haette jeder Aufrufer eine neue Schnittstelle bekommen, waere jede der sechs Stellen eine eigene Gelegenheit gewesen, das lokale Verhalten zu verschieben (`test_llm.py` prueft die Byte-Gleichheit ausdruecklich). Uebersetzt wird nach dem `api`-Feld des Katalogs: `openai-completions` → `POST {basis}/chat/completions` mit `Authorization: Bearer`, `format:"json"` → `response_format`, `num_predict` → `max_tokens`; `anthropic` → `POST {basis}/messages` mit `x-api-key` + `anthropic-version: 2023-06-01`, **Systemrolle NEBEN den Nachrichten** und **`max_tokens` zwingend** (ohne beides ein 400). **Was verloren geht, wird GESAGT:** `num_ctx` und `think` gibt es in keiner fremden API -- lokal ist `num_ctx` tragend (65536; ein fehlender Wert klemmt still auf den Modelfile-Wert zurueck), also stehen sie in `letzte_info["verloren"]` statt stillschweigend zu fehlen. **Einbettungen bleiben IMMER lokal**, auch wenn das gewaehlte Modell zu einem API-Anbieter gehoert: keiner der Anbieter hat einen Embeddings-Endpunkt, und eine woanders erzeugte Einbettung waere mit den vorhandenen unvergleichbar -- der `ema_rag`-Index ist ein Vektorraum, kein Textspeicher. (Ein erster Entwurf nahm dort die Basisadresse des API-Anbieters und haette den Text hinausgeschickt; `test_llm.py` hat es gefangen.) Der Schluessel steht in keiner Auskunft, auch nicht in `letzte_info`. Test: `test_llm.py` (28 Pruefungen, ohne Netz und ohne Ollama) |
| `ema_modelle.py` | **Der Modellkatalog — gepflegt statt von Hand gefuehrt.** ``pi`` liest seinen Katalog aus ``~/.pi/agent/models.json`` und **entdeckt nichts von selbst**; gemessen am 11.09.2026 zeigte ``pi --list-models`` **zwei** Modelle, waehrend in Ollama **zwanzig** lagen — und eines der zwei (``qwen3.5:9b``) war gar nicht installiert. Die Startmaske bot damit ein Modell an, an dem der Start scheitert, und verschwieg neunzehn, die es gibt. Eine Handliste neben einer Wirklichkeit, die sich aendert, laeuft auseinander (dieselbe Sorte Fehler wie die zweite Geom-Tabelle in ``server.py`` oder die abgeschriebene ``magnetLegs``), also wird **abgeglichen**: ``sync_ollama`` traegt ein, was in ``/api/tags`` liegt. **Was im Katalog steht und nicht mehr installiert ist, wird BENANNT und nicht geloescht** — der Eintrag kann zu einem Ollama gehoeren, das gerade aus ist, und die Datei gehoert ``pi``, nicht diesem Werkzeug; ``katalog()`` gibt solchen Eintraegen ``da=False``, die Maske zeigt sie gesperrt mit „nicht installiert". Ist Ollama **aus**, aendert der Abgleich **nichts** und im Katalog gilt nichts als fehlend: ohne Auskunft laesst sich das nicht behaupten. ``anbieter_setzen`` traegt einen API-Anbieter ein (``BEKANNT`` fuehrt OpenRouter/OpenAI/Anthropic mit Basisadresse und ``api``-Form, damit niemand eine URL raten muss); ``fremde_modelle`` holt dessen Modellliste zum Auswaehlen — **OpenRouters Liste ist oeffentlich** (gemessen: 443 Modelle ohne Schluessel), man kann also erst sehen, was es gibt, und dann erst einrichten. **Preise stehen dort je TOKEN und im Katalog je MILLION** — ungerechnet uebernommen stuende an einem Modell fuer 5 $/Mio die Angabe „kostet nichts". **Der Schluessel verlaesst das Modul nie:** ``katalog()`` meldet nur ``schluessel: True/False``, geschrieben wird atomar mit **0600** und einer einmaligen ``.bak`` (eine zweite Aenderung ueberschreibt sie nicht — sonst waere sie nach zwei Fehlgriffen wertlos). ``ema_agent.modelle``/``anbieter_fuer`` delegieren hierher; es gibt keine zweite Liste. Test: ``test_modelle.py`` |
| Modellkatalog im Browser (Routen `/agent/anbieter…`, Abschnitt „⚙ Modelle & API-Zugang" in `ema_agent.html`) | **Einrichten, wo es sicher ist.** ``GET /agent/anbieter`` sagt, was im Katalog steht und was sich eintragen liesse (ohne Schluessel, auch aus dem Heimnetz lesbar — die Antwort traegt dann ``lokal: false``); ``POST /agent/anbieter`` (eintragen/entfernen), ``/agent/anbieter/sync`` (Ollama abgleichen) und ``/agent/anbieter/liste`` (Modelle eines Anbieters holen) sind **nur von 127.0.0.1 aus erlaubt** — dieselbe Wache wie ``/m/zugang`` und ``/studio/zugang`` und aus demselben Grund: die Studio-Seite steht absichtlich im Heimnetz, und ein Schluesselfeld, das von dort erreichbar waere, ist keines. Die Sperre sitzt im **Server**; die Maske sperrt ihre Felder zusaetzlich und sagt warum, verlaesst sich aber nicht darauf. Der Abschnitt laedt **erst beim Aufklappen** (er fragt Ollama UND liest den Katalog, das gehoert nicht in jeden Seitenstart), und nach dem Eintragen wird das Schluesselfeld sofort geleert — in der Datei steht er, im DOM hat er nichts verloren. **Ein EIGENER Anbieter laesst sich eintragen** (Eintrag „➕ eigener Anbieter“ in der Auswahl): Name, **Basisadresse**, **API-Form** (``openai-completions`` oder ``anthropic``) und wahlweise Modellkennungen **von Hand**. Die drei hinterlegten Dienste sparen nur das Tippen — gebunden war daran nie etwas, ``anbieter_setzen`` nimmt Adresse und Form ohnehin entgegen und die Route reichte sie schon durch; es fehlte allein der Weg dorthin. Fuer die Modellliste wird ``{basis}/models`` **versucht** (der OpenAI-Standardpfad, den fast jeder kompatible Dienst bedient), und wer ihn nicht hat, traegt seine Kennungen in das Feld daneben — ohne diesen zweiten Weg waere so ein Anbieter gar nicht eintragbar, und die Maske hoerte genau dort auf, wo sie gebraucht wird. ``katAnbieterFelder()`` ist die EINE Stelle, aus der Suchen UND Eintragen ihre Angaben holen; zwei Abschriften waeren beim ersten neuen Feld auseinandergelaufen. **Die Schluesseleingabe gibt es nur auf der Schreibtischseite**, nicht im Studio: die beiden ``modellFuellen``-Fassungen sind ohnehin schon auseinandergelaufen, und eine Abschrift mehr waere die naechste Fehlerquelle. Beide Seiten zeigen dafuer gesperrte Eintraege fuer Modelle mit ``da=false`` |
| `ema_steckbrief.py` | **Was ein Projekt weiss** — Ablage und ihre Zusammenfassung in einem Modul, weil es dieselbe Sache ist. Zwei gemessene Lücken schliesst es. **(1) Die Ergebnisse der agentischen Rechnungen standen nirgends:** von den örtlichen Verben schrieb nur `feldbild` etwas auf die Platte; `paarvergleich`, `screen`, `rotor-check` und `sicherheit` — die Verben, mit denen ein Agent eine Auslegung *entscheidet* — gaben ihr Ergebnis auf `stdout` aus, es stand in der rechten Spalte, wanderte nach oben aus dem Bild und war beim nächsten Start weg. `ablegen()` legt es jetzt nach `<projekt>/rechnungen/<marke>_<verb>.txt` (Aufruf im Kopf, `.json` daneben, wenn es strukturierte Daten gibt) und hängt eine Zeile an `project.json`s `evolution` — **nicht** in `results.json`, die gehört dem Pipelinelauf und würde beim nächsten `run analyse` neu geschrieben. Der Zeitstempel bekommt bei Bedarf ein `-2`: zwei Verben in einem Agentenzug sind beide in Millisekunden fertig. **(2) `steckbrief()`** liest zusammen, was auf der Platte steht: Identität, Herkunft (`lineage`), Maschine (Art, Pole/Nuten, Bauraum, Luftspalt aus `statorID`/`rotorOD`, Werkstoffe, Betriebspunkt), gelaufene Stufen, Kennwerte, Sicherheitsbefund, Bestand (Diagramme, Feldbilder, CAD, **VTU über `os.walk` — Elmer legt sie unter `em3d/results/` ab, ein flaches `listdir` meldete „0 3D-Feldnetze", während das Feld danebenlag**), Agentenläufe und Ablagen. **Es rechnet nichts**: was fehlt, steht als fehlend da, nicht als 0 und nicht als Näherung — dieselbe Regel wie in `.agents/projektstand.py` und aus demselben Grund. Jeder Kennwert trägt seine **Herkunft aus `ema_db.HERKUNFT`** (eine Quelle, keine zweite Liste daneben): `B_gap_T` `[analytisch]` und `T_maxwell_Nm` `[fdm2d]` stehen im selben `summary` und sähen sonst gleichwertig aus. `als_markdown()` liefert dieselben Fakten als Stichpunkte für `AGENTS.projekt.md` — der Anlass war messbar: auf „erstelle kurz einen Steckbrief über das Projekt" beschrieb der Agent am 04.09. das **Monorepo**, weil ihm über die Maschine nichts vorlag |
| `ema_arbeit.py` | **Die Arbeitsleiste unter der Ergebnisspalte des Agentenreiters** (Route `/agent/arbeit`, Anzeige in `ema_agent.html`). Ein Agentenlauf sieht von aussen minutenlang gleich aus: links läuft Text, rechts steht nichts Neues — ob dabei eine Recherche hängt, der Löser rechnet oder schlicht nichts passiert, war nicht zu unterscheiden, und wer das nicht sieht, bricht zu früh ab oder wartet auf etwas, das gar nicht läuft. Fünf Leuchten: **Rechnung** (die vierzehn `*_state`-Dicts des Servers, mit Namen und Fortschritt — der Server reicht sie herein, statt dass dieses Modul ihn importierte: das wäre ein Importzirkel und machte es ohne laufenden Flask unprüfbar), **Recherche** (`puls()`, von `ema_recherche.suche/hole/hole_bild` gesetzt — als **Datei** unter `_session/`, weil die Recherche im CLI-Unterprozess des Agenten läuft und ein Feld im Serverprozess von dort unerreichbar wäre; nicht aus dem Werkzeugtext geraten, denn nur die Stelle, die eine Verbindung aufmacht, weiss dass sie es tut), **Löser** (`ccx`/Elmer/Z88/Gmsh/FreeCAD/OpenFOAM/Blender über `/proc/<pid>/comm` — gegen den Prozess**namen**, nicht die Kommandozeile, sonst schaltete ein `grep ccx` die Leuchte an), **GPU** (`nvidia-smi`, Schwelle **50 %** — gemessen zeigt diese Karte im Leerlauf 18–24 % bei 758 MB, eine Lampe bei 12 % wäre dauernd an) und **Modell** (`ollama /api/ps`). **Was bewusst fehlt: „das Modell denkt".** Ollama meldet nur, welches Modell im Speicher *liegt*, nicht ob es rechnet; eine so beschriftete Leuchte wäre schlechter als keine. `nvidia-smi` und die Ollama-Abfrage sind 2 s zwischengespeichert, der Prozessdurchgang liest nur `comm` — ein Abruf kostet gemessen **5 ms**, denn die Leiste wird im Sekundentakt gezogen. Ihre Höhe wird im Browser an die beiden Eingabeblöcke der linken Spalte **angeglichen** (`offsetHeight`), nicht geraten. Test: `test_steckbrief.py` [11] |
| `ema_werkzeugstand.py` / `BEFUNDE.md` | **Womit ist diese Zahl gerechnet worden — und hat sich das mitten im Lauf geaendert?** Die Agentenkoepfe sind Codieragenten (`pi --mode rpc`, `hermes acp`) mit Schreibrecht im Repo, und im Browserpfad wird keine Freigabe erfragt (`HermesKopf._freigabe` stimmt sogar ausdruecklich zu, weil ein unbeantworteter Zug sonst still stuende). Bei einer **Zielwertsuche** ist eine Aenderung an `ema_asm.py` deshalb der kuerzeste Weg zum Ziel — und der einzige, der die Zahl falsch macht, ohne dass es jemand sieht. **Verhindern laesst sich das nicht:** der Agent laeuft als derselbe Benutzer, ohne Sandkasten; wem eine Datei gehoert, der darf sie schreiben, und ein `chmod` zurueck kostet eine Zeile — ein Schloss, das man von innen aufschliessen kann, ist kein Schloss, sondern eine Behauptung. **Verbergen** laesst es sich sehr wohl verhindern, und das ist die ganze Absicht: `stand()` bildet einen Fingerabdruck ueber die **dreizehn** Module, deren Aenderung eine Kennzahl bewegt (`PHYSIK`, eine ausdrueckliche Liste — ein Glob zoege jede neue Seite mit hinein, und der Stand waere binnen einer Woche Rauschen, das niemand mehr liest), dazu den `git`-Stand und welche davon von HEAD abweichen. Er reist mit: im Kopf jeder abgelegten Rechnung (`ema_steckbrief.ablegen`), an jeder Evolutionsstufe (`ema_projekt.record_run`), als Zeile im Steckbrief — und wenn dort **mehrere** Staende stehen, sagt der Steckbrief ausdruecklich, dass diese Zahlen nicht ohne Weiteres vergleichbar sind. `Kopf.werkzeug()` vergleicht gegen den Stand des Laufstarts (ohne laufenden Kopf gegen `git HEAD`), `/agent/arbeit` traegt ihn ohne neue Route, und beide Agentenseiten haben die Lampe 🔧. `Kopf._werkzeug_pruefen()` haengt an `_rechnungen_melden` — dem Zugende, an dem die Zahlen landen — und meldet **jede Datei genau einmal** als `hinweis` in den Strom, damit es auch im `protokoll_*.md` des Laufs steht. Gelesen wird ueber mtime/Groesse zwischengespeichert, `git` hoechstens alle 30 s und weich (ohne Baum steht dort `None`). Dazu die **Regel im Klartext**, dort wo der Agent sie liest (`SKILL.md` „Was NICHT zu tun ist", `AGENTS.md`, `Kopf.WERKZEUGREGEL` im stehenden Auftrag ALLER drei Koepfe): die Rechenmodule sind der Massstab, nicht der Gegenstand; ist ein Ziel nicht erreichbar, ist „nicht erreichbar, weil …" die richtige und vollstaendige Antwort; haelt man das Werkzeug fuer falsch, schreibt man einen **Befund** nach `cae_orchestrator/BEFUNDE.md` (was beobachtet, wo gemessen, welche Fundstelle) statt still zu reparieren. Die **Zielwertsuche selbst** (`ema_optimize.py`) braucht nichts davon: das Modell schlaegt dort nur Parametervektoren vor, `_clamp` und `_fitness` halten sie im Rahmen (jede unzulaessige Loesung rangiert unter jeder zulaessigen), und der Quelltext ist fuer sie unerreichbar. Gefaehrdet ist der **Agentenpfad**, der von Hand mit `run --set` sucht. Test: `test_werkzeugstand.py` |
| `ema_asm` — das Recht auf „Nein" (`I_Q_MIN_ANTEIL`, `erreichbar`/`grund`) | **Ein begruendetes Nein ist ein Ergebnis, kein Fehlschlag.** Gemessen am 08.09.2026 (`BEFUNDE.md`): ein netzgespeister 230-V-Ventilatorantrieb (24 Nuten, p=1, Rotor Ø 88,6) braucht allein zum Magnetisieren auf 0,80 T einen Strom von **1686 A** gegen eine Umrichtergrenze von **800 A**; es bleibt kein momentbildender Strom. Das Modell rechnete trotzdem weiter und meldete `T_ist = 0,0 Nm` neben **2,8·10²⁰ W** — weil `verluste` das Statorkupfer mit `(I_s/max(i_q, 1e-9))²` skalierte. Eine Division durch fast Null ist kein Ergebnis, sondern die Stelle, an der die Rechnung haette aufhoeren muessen. Jetzt entscheidet `betriebspunkt` zuerst, ob es den Punkt **gibt**: unter `I_Q_MIN_ANTEIL` (ein **Tausendstel** der Stromgrenze, nicht `1e-9` — darunter liegt auch das Moment unter einem Tausendstel dessen, was die Maschine koennte, und jede abgeleitete Groesse waechst um sechs Groessenordnungen) kommt `erreichbar: False` samt Begruendung zurueck und `T_ist_Nm`/`i_q_A`/`schlupf` sind **`None`, nicht 0,0** — eine Null liest sich wie ein gerechnetes Ergebnis, und genau so wurde sie gelesen. `verluste` und `dauermoment` rechnen dann gar nicht erst; `kaefig` faellt nicht mehr still auf den Fertigungsboden von 2 mm zurueck (aus dem der 2-D-Lauf sonst einen breiten, flachen Rotor zeichnet — gemessen Carter 3,2 gegen angenommene 1,15 und 0,29 T Leerlauffeld statt 0,80 T, Moment auf ein Siebtel), sondern meldet `bemessung: "nicht auslegbar"`, und `ema_em2d_harm` weigert sich, daraus ein Netz zu bauen. Den einen Satz schreibt `nicht_erreichbar_text()`; `ema_paarvergleich` weist die Option ab wie eine verletzte Fliehkraftgrenze, `cae_cli feld3d` bricht mit Exit 2 ab. Test: `test_asm_grenze.py` |
| `ema_referenz.GELTUNG` / `geltung_pruefen` / `leistungsband` | **Der Geltungsbereich — die zweite Haelfte der Gewichtung einer Antwort.** Auf die Frage „muessen Antworten gewichtet werden" ist die Antwort hier **nicht** eine Vertrauenszahl (die waere selbst wieder eine erfundene Groesse), sondern die zwei Angaben, die eine Zahl waegbar machen und beide schon halb vorhanden waren: **Herkunft** (welches Verfahren — `ema_db.HERKUNFT`, seit jeher an jedem Kennwert im Steckbrief) und **Geltungsbereich** (liegt der Fall in der Klasse, auf die diese Kette geeicht ist). Es ist — wie `ART_BAND`, dessen Haltung es uebernimmt — **kein Tor**: ausserhalb heisst nicht falsch, sondern „dafuer ist diese Kette nicht geeicht, und keine der gerechneten Auslegungen liegt dort". Drei Pruefungen, jede gemessen statt behauptet: **Umrichter** (steht keiner im Payload, rechnet die Kette mit der Traktionsvorgabe 800 V / 800 A, und JEDE Stromaussage ist dann eine Aussage ueber diesen Deckel), **Speisung** (braucht die Magnetisierung mehr als die Grenze hergibt, ist die Maschine fuer diese Umrichterklasse zu gross — oder gehoert gar nicht an einen Umrichter; **Netzbetrieb 1~230 V ist strukturell nicht modelliert**, und das steht wortwoertlich in `GELTUNG["speisung"]`), und **Leistung** gegen das aus `ema_db` **ausgelesene** Band der tatsaechlich gerechneten Laeufe (gemessen 0,2–419 kW aus 57 Werten; die zwei Nulleintraege bleiben draussen — „nicht gerechnet" ist keine 0-kW-Maschine, und mit ihnen faellt nie ein Fall unten heraus). Ausgewertet an vier Stellen: der Steckbrief druckt einen Abschnitt „Geltungsbereich", `ema_asm`s `grund` benennt ihn, `sicherheit` listet ihn (nur echte Abweichungen — dass kein Umrichter GESETZT ist, ist der Normalfall dieses Bestandes und gehoert nicht in eine Pruefung, die sonst bei fast jedem Projekt mit Exit 1 endete), und `ema_beitrag` traegt ihn in die Aufforderung, damit ein Entwurf ueber eine Maschine ausserhalb der Klasse das dazusagt statt ihre Zahlen als belastbar hinzustellen. Test: `test_asm_grenze.py` |
| `ema_ausreizen.py` (Verb `ausreizen`) | **Der Optimierer ueber `leistung` — die Auslegung ins Gleichgewicht bringen.** Und die tragende Unterscheidung steht im Modulkopf: **Gleichgewicht ist kein Ziel, sondern ein Symptom.** Wer die LEISTUNG maximiert, laesst jede nicht bindende Grenze liegen, wo sie ist — das Joch der gemessenen Maschine steht bei 25 %, und es duenner zu machen bringt kein Watt, die Suche hat also keinen Grund dazu. Maximiert man die **Leistungsdichte** (`--ziel dichte`, Vorgabe), wird aus jeder brachliegenden Grenze *entfernbares Material*, und das Gleichgewicht stellt sich von selbst ein. Ein kuenstlicher Ausgleichsterm („belohne Ausnutzung nahe 100 %") taete das Gegenteil: er koennte eine SCHLECHTERE Maschine vorziehen, die zufaellig gleichmaessig ausgelastet ist. Gesucht wird **deterministisch** (Musterschritt, Schrittweite halbiert sich, wenn eine Runde nichts findet) — kein Sprachmodell in der Schleife, also ergibt derselbe Payload denselben Entwurf, und das Protokoll nennt jeden Griff mit seinem Gewinn. `ema_optimize.FREE_PARAMS`/`_clamp`/`_apply_params` bleiben die eine Quelle; dabei fiel auf, dass **`slotWidthRatio` dort fehlte** — der einzige Hebel, der die Saettigung bewegt, war fuer jede Suche unerreichbar (jetzt drin, 0,25…0,70). **`brachliegend()` ist der eigentliche Ertrag:** fuer jede Grenze unter der Schwelle wird GEMESSEN, welcher freie Parameter sie am staerksten hebt — ein Durchgang fuer alle Grenzen zusammen (2 x Parameterzahl Auswertungen), und die Empfehlung kommt aus derselben Rechenkette wie das Ergebnis statt aus einer Faustregel. Griffe, die die Grenze heben und dabei den Zielwert ruinieren, werden als solche gekennzeichnet. **Der erste echte Lauf war zugleich die schaerfste Pruefung des Modells** und fand prompt ein Loch: er fuhr `shaftD` auf 39,3 mm und `shaftBore` zugleich auf 190,1 mm — jeder Wert fuer sich zulaessig, die Kombination nicht, und `ema_screen` rechnete daraus **−49,05 kg** Wellenmasse, womit der Zielwert um Faktor 74 stieg. Ein Optimierer ist eben kein Verursacher, sondern ein **Messgeraet**: er findet zuverlaessig die schwaechste Stelle. Behoben ueber `ema_optimize._stimmig` (radiale Ordnung im gemeinsamen Bewerter, wie `_baubar` und `_saettigung`) und eine Klemme in `massen_und_kosten`; s. `BEFUNDE.md` 13.09.2026. Der Sieger ist ein **Vorschlag**, kein Ergebnis — gerechnet auf dem schnellen Bewerter, nachzurechnen mit einem Pipelinelauf. Test: `test_ausreizen.py` (35 Pruefungen ohne Loeser; die Suche laeuft gegen eine gestellte Zielfunktion mit BEKANNTEM Optimum, damit ein roter Test sagt, ob die Suche oder die Physik gemeint ist) |
| `ema_umrichter.py` (Verb `umrichter`, Route `POST /umrichter`, Karte ⚡ im Betrieb-Reiter) | **Mehrere Leistungselektroniken — A1..Ak, B1..Bk, C1..Ck statt A, B, C.** Der erste Satz des Modulkopfs ist der wichtigste: **Aufteilen macht die Maschine nicht staerker.** Das Moment haengt an den Amperewindungen, und die liegen durch Nutquerschnitt, Stromdichte und Kuehlung fest — vier Systeme mit je einem Viertel der Leiter liefern dieselbe Durchflutung wie eines mit allen. Gekauft werden vier andere Dinge: kleinere Halbleiter (1/k der Scheinleistung je Modul), **n-1-Betrieb**, verteilte Verlustwaerme und — bei Winkelversatz — Ausloeschung der 5. und 7. Harmonischen. Nur die ersten beiden rechnet das Modul; die Harmonischen braeuchten einen zeitabhaengigen Feldlauf (der FDM ist magnetostatisch), und das steht als Grenze in jeder Ausgabe. **Die Rechnung folgt zwingend aus dem festen Nutquerschnitt:** jedes System bekommt 1/k der Leiter, also `N/k` Windungen → Flussverkettung `psi/k` → **Spannung je Modul E/k**, waehrend `sum(N_j·I_j) = k·(N/k)·I = N·I` bleibt → **Strom je Modul unveraendert**. Von der Maschine aus wirken k Module zu je `V_Modul` also wie EIN Umrichter mit `k·V_Modul` bei demselben Strom: mehr Module kaufen **Spannungsreserve** (und Eckdrehzahl), nicht Strom. Das ist dieselbe Algebra wie die Windungszahlbruecke (`Kt ~ N`, `i ~ 1/N`, `u ~ N`), und deshalb steht die Modulzahl **in `ema_analysis.umrichter`** — der einen Quelle der Grenzen, durch die neun Module hindurchlesen; k=1 laesst jede Altrechnung Ziffer fuer Ziffer gleich (im Test festgenagelt). **`wickelbar()` ist ein Tor wie `rotor_layout_check`**: `slots % 3k`, bei `sektoriert` zusaetzlich eine ganze Polzahl je Sektor, und fuer den Winkelversatz `q ≥ k`. Es sagt **warum nicht und was statt dessen ginge** (36 Nuten: „moeglich waeren k = 2, 3, 4, 6"). Jeder Befund traegt seine **eigene Schwere** — der fehlende Versatz ist ein Hinweis und kein Ausschluss, und ein erster Entwurf faerbte alle Befunde nach dem Gesamturteil, womit ein Hinweis wie ein Nein aussah. **`verschachtelt` und `sektoriert` ergeben dieselben Modulkennwerte** — das wird ausdruecklich gesagt, statt einen Unterschied zu erfinden, den die Rechnung nicht hergibt; sie unterscheiden sich im Fehlerfall (symmetrisch gegen **einseitigen Magnetzug auf die Lager**, hier NICHT gerechnet und als Warnung dabei). `ausfall()` ist der eigentliche Grund fuer solche Antriebe und mit `power_envelope` eine Zeile Arbeit: beides skaliert auf `(k-1)/k`, Spannungsreserve und erreichbare Durchflutung. Zwei **Bilder** nach `charts/` wie beim Feldbild: der Querschnitt mit den Systemen (bei `sektoriert` Farbbloecke, bei `verschachtelt` abwechselnd — man sieht den Unterschied, an dem der Fehlerfall haengt) und die n-1-Kennlinie. Die Karte im Browser **rechnet nicht selbst**, sie ruft `POST /umrichter`: die Wickelregel haengt an der Wicklung, und eine JS-Abschrift waere die naechste `magnetLegs`-Drift. Test: `test_umrichter.py` (54 Pruefungen ohne Loeser — die Wickelregel gegen ausrechenbare Faelle, die Aufteilung gegen die Invariante „die Durchflutung bleibt") |
| `ema_saettigung.py` | **Die vierte Grenze — was das Eisen tragen MUSS, gegen das, was es kann.** Sie war die einzige der vier Auslegungsgrenzen, die gar nicht gerechnet wurde: der FDM ist linear (`MU_R_IRON=500`), `_analytical_Bgap` hat keinen Eisenterm, `B_SAT_IRON` wirkt nur im Anzeigepfad — das Moment waechst im Modell linear mit dem Strom weiter, als gaebe es kein Eisen. **Der naheliegende Weg scheitert, und das ist gemessen:** |B| im Statoreisen aus dem Feldlauf streut ueber N = 300…800 um **56…73 %** und nicht einmal monoton (s. `BEFUNDE.md`) — auch im Zahn und im Joch, nicht nur in den duennen Rotorstegen; eine Erosion in ZELLEN statt in Millimetern haette dabei fast zum falschen Schluss gefuehrt, weil sie bei verschiedenen N verschiedene Gebiete vergleicht. Gerechnet wird deshalb ueber die **Flusserhaltung** aus `B_gap` — der Groesse, die hier ausdruecklich aufloesungsunabhaengig ist: `Phi_pol = B_gap·D_gap·L/p`, `B_zahn = B_gap·tau_nut/(b_zahn·k_fe)`, `B_joch = Phi_pol/(2·h_joch·L·k_fe)`. Gegenprobe: Polfluss aus dem Luftspalt und Fluss durch die Zaehne stimmen auf **0,019 %**. Die Grenze kommt aus `LAMINATES[...]["B_sat_T"]` (1,65…2,0 T je Blechsorte), die Ankerrueckwirkung ueber `_analytical_Barm` und **vektoriell** statt als Betragssumme — bei MTPA ist `i_d` negativ und schwaecht den Magneten, wer addiert ueberschaetzt den Zahn gerade dort, wo die Feldschwaechung arbeitet. **Was das Ergebnis bedeutet, steht dabei:** eine Ueberschreitung ist KEINE Wand, an der die Maschine stehenbleibt — sie laeuft weiter und liefert nur weniger Moment als gerechnet; oberhalb sind Kt, Moment und Leistung zu optimistisch. **Ein Hebel, den die Messung sichtbar gemacht hat:** weil `nutgeometrie` die Nutbreite als festen Anteil der Nutteilung setzt, kuerzt sich die Teilung heraus und es gilt `B_zahn = B_gap/((1-slotWidthRatio)·k_fe)` — die **Nutzahl bewegt die Zahnflussdichte nicht** (24/36/48/60 Nuten geben alle 1,2500 T), `slotWidthRatio` dagegen von 0,962 auf 1,786 T. Angeschlossen im **gemeinsamen** Bewerter `ema_optimize._eval_geom` (Schluessel `B_zahn`/`B_joch`/`B_eisen`/`saettigung`/`engstelle`, rein additiv). **Dass der Bewerter sie fuehrt, heisst aber nicht, dass sie jemand ZEIGT** — auf die Frage „wo wird die Saettigung dargestellt?" war die ehrliche Antwort zuerst „fast nirgends": `ema_paramstudy._STUDY_METRICS` filtert ueber `ema_optimize.METRICS`, `/optimize/meta` liefert genau diese Tabelle an die Oberflaeche, und `ema_sicherheit`, `ema_steckbrief` und `ema_paarvergleich` kannten den Kennwert gar nicht. Angeschlossen sind jetzt alle: `METRICS` (Studienkurve + Browser-Zielgroesse und -Nebenbedingung), `ema_sicherheit` als zehntes Kriterium (**Schwere `hinweis`, nicht `verletzt`** — die Maschine bleibt nicht stehen, sie liefert weniger Moment als gerechnet), `ema_db.HERKUNFT` + `ema_steckbrief.KENNWERTE`, `ema_paarvergleich` als **Zusatzspalte** (mitgefuehrt, nicht gewichtet: ob eine Auslegung ins Eisen laeuft, ist eine Aussage ueber ihre GUELTIGKEIT und nicht ueber ihre Guete) samt neuer Achse `nutbreite`, und `run_pipeline` schreibt sie ins `summary`, womit Bericht und Ergebnisreiter sie ebenfalls haben. **Dazu zwei Bilder, analog zum Feldbild** (`charts/saettigung_eisen.png`: der Querschnitt ueber `render_cross_section` — dieselbe Zeichnung wie CAD-Schnitt und Bilddatensatz — mit Zahn- und Jochring nach ihrer Ausnutzung eingefaerbt; `charts/saettigung_kennlinie.png`: B_Zahn und B_Joch ueber dem Moment mit der Blechgrenze und dem markierten Knie, gemessen „ab 59 Nm laeuft der Zahn ins Eisen"). Sie liegen in `charts/`, weil die rechte Spalte beider Agentenkoepfe dort ueber die Aenderungszeit nachsieht — kein zweiter Meldeweg. Und in **beiden** Bildern steht, dass sie aus der Flusserhaltung kommen und kein geloestes Feld sind: ein Bild, das wie ein Feldbild aussieht und keines ist, waere die schlimmste Variante. Auf Zuruf ueber `leistung --bilder`, sonst bei jedem Pipelinelauf (gemessen 1,1 s). Test: `test_saettigung.py` (25 Pruefungen ohne Loeser — die Flusserhaltung laesst sich gegen sich selbst schliessen, was eine Formel wirklich prueft, waehrend ein festgenagelter Zahlenwert nur prueft, dass sich nichts geaendert hat) |
| `ema_leistung.py` (Verb `leistung`) | **Die umgekehrte Frage: was gibt diese Geometrie her, und WAS begrenzt sie?** Die Pipeline bekommt eine Last und rechnet, was herauskommt; `ema_sicherheit` sagt hinterher, ob das zulaessig war. Beides zusammen beantwortet nicht, was vor dem Auslegen zu wissen ist. Hier wird die Last **gesucht**: je Drehzahl Bisektion auf das groesste Moment, bei dem keine Grenze ueber 100 % geht. **Nichts davon ist neu gerechnet** — `power_envelope` bleibt die eine Quelle der elektrischen Huellkurve, `ema_optimize._eval_geom` der Bewerter (gemessen 0,01–0,09 s je Aufruf, weil der LU-Cache die Faktorisierung ueber alle Lasten haelt: `mu` haengt an der Geometrie, nicht am Strom — eine ganze Kennlinie kostet ~2 s), und die Grenzwerte werden aus `ema_sicherheit` GELESEN statt neu aufgeschrieben. **Der Ertrag ist der Ausnutzungsgrad:** jedes Kriterium dort fuehrt seit jeher `wert` UND `grenze`, geteilt hat sie nie jemand — eine Grenze bei 40 % ist verschenktes Material, und das ist die Angabe, aus der eine Auslegungsentscheidung folgt, nicht das bestandene Ja. Drei Faelle werden unterschieden und nicht vermischt: die Thermik bindet · der Umrichter bindet · **es reisst schon im Leerlauf** (dann binden die drehzahlabhaengigen Verluste und nicht das Moment, und „0 Nm moeglich" waere als Zahl richtig und als Auskunft nutzlos). `UNGEPRUEFT` steht unter JEDER Ausgabe, allen voran die **Saettigung** — der FDM ist linear (`MU_R_IRON=500`), `_analytical_Bgap` hat keinen Eisenterm, `B_SAT_IRON` wirkt nur im Anzeigepfad, das Moment waechst hier also linear mit dem Strom weiter, als gaebe es kein Eisen. Wer darauf einen Optimierer setzt, der „alle Punkte ausreizt", laeuft in genau diese Luecke — derselbe Fehler wie das fehlende Layouttor im Bewerter. **Und die Gegenprobe laeuft bei jedem Lauf mit:** `ema_thermal.rated_torque` (2·σ·V_rotor aus dem Kuehlungs-Preset) traegt im Kennfeld die Kurve „Dauer" und setzt `cont_limited_by="kuehlung"` — gemessen nennt es 122,6 Nm, waehrend dasselbe LPTN-Netz dort **277,6 °C** am Magneten gegen 80 °C Grenze meldet (Faktor 16 in der Leistung, s. `BEFUNDE.md` 13.09.2026). Aufgeloest wird das NICHT — gemeldet wird es, als „⚠ WIDERSPRUCH im Werkzeug" ueber der Kennlinie. Test: `test_leistung.py` (27 Pruefungen, der Kern ohne Loeser, weil `hoechstlast` seinen Bewerter uebergeben bekommt) |
| `ema_welle.py` | **Vollwelle oder Hohlwelle — am Feld entschieden.** `shaftBoreD` (0 = Vollwelle) spart Masse, Trägheit und nimmt Kühlmittel oder eine Steckverzahnung auf; falsch ist die Bohrung erst, wenn **durch die Welle Fluss läuft**. Das ist messbar: EIN FDM-Lauf, dann das radiale Profil von |B| im Rotor (je Ring Mittelwert und p95 über den vollen Umfang), und von innen nach außen der erste Ring über `SCHWELLE_T` (0,05 T — weit unter allem, was im Eisen zählt, weit über dem Rauschen des Lösers). Alles darunter ist der **flussfreie Kern** und darf heraus. **Entschieden wird am Kern, nicht am Mittelwert über die ganze Welle** — der Unterschied ist keiner auf dem Papier: bei einer 120-mm-Welle führt gemessen der äußere Ring Fluss, während der Kern bis r = 54 mm frei bleibt; über den Mittelwert entschieden stünde „Vollwelle nötig“ und „Bohrung bis 104 mm unbedenklich“ im selben Befund. Gedeckelt wird bei `shaftD-2`: genau dort setzt `ema_text2ema` die Bohrung sonst stillschweigend auf 0 zurück. Der Befund ist **magnetisch** und sagt das auch — ob die Welle Moment und Fliehkraft trägt, sagt `struktur`/`sicherheit`. Verb `cae_cli.py welle` (`--last` misst unter Last, wo der Ankerfluss das Bild im Joch verschiebt); Exit 1 = Vollwelle nötig. Test: `test_steckbrief.py` [16] |
| `ema_getriebe.py` (Verb `getriebe`) | **Das Getriebe wird gerechnet statt angenommen.** Es war zwei Konstanten: `DEFAULT_VEHICLE["gear_ratio"] = 9.5` und `["eta_drive"] = 0.95`. `compute_drivetrain` rechnete damit `rpm_motor = rpm_wheel·i` und `T_motor = T_wheel/(i·η)` — keine Stufenteilung, keine Zaehnezahlen, kein Modul, keine Tragfaehigkeit, keine Masse, keine Traegheit, und ein Wirkungsgrad, der bei Volllast dasselbe sagt wie im Schub. Ein Fahrrad-Nabenmotor und ein Traktionsantrieb bekamen dieselben Zahlen. **Gerechnet wird jetzt aus der GEOMETRIE**, nicht aus Tabellen: Zahnformfaktor `Y_Fa` und Kerbfaktor `Y_Sa` nach dem Verfahren der 30-Grad-Tangente (ISO 6336-3/DIN 3990-3, Hilfsgroessen E/G/H, Waelzwinkel `theta` iterativ) — eine Tabelle waere hier das Naheliegende und das Falsche gewesen, denn sie gilt nur fuer x = 0 und genau EINE Werkzeugform: gemessen faellt `Y_Fa` bei z = 14 von 3,20 auf 2,26, sobald x = +0,5 gewaehlt wird, und die Auslegung waehlt es, sobald z unter 17 faellt. Ebenso aus ihren Formeln: Profil- und Sprungueberdeckung (daraus `Y_eps`/`Z_eps`), Zonenfaktor `Z_H` (ergibt fuer die Normverzahnung die bekannte 2,495), Elastizitaetsfaktor `Z_E` aus E und nu (189,8 fuer Stahl/Stahl), Zahnverlustgrad `H_V` nach Ohlendorf. **Der Zahnfuss gibt den ersten Wurf, die Flanke entscheidet meistens:** die Fussformel liefert m aus T^(1/3), die Flanke traegt mit m^1,5 — an einer 191-Nm-Stufe haelt der Fuss bei m = 2,0 mit S_F = 1,41, waehrend S_H dort bei 0,91 steht. Deshalb geht die Auslegung ab dem Fussmodul die Normreihe (DIN 780, **aufgerundet**, nie ab) hoch, bis beide Sicherheiten stehen, und gibt aus, **welche gebunden hat**. Zaehnezahlen: das Ritzel bleibt in einem schmalen Fenster ueber der Unterschnittgrenze (ohne diese Schranke gewinnt immer das groesste Ritzel — mit z1 = 41 laesst sich jede Uebersetzung auf ein Promille treffen, und das Rad wird doppelt so gross), teilerfremd wo es nicht mehr als 0,5 % Uebersetzungsfehler kostet, und `i_ist` steht IMMER neben `i_soll`. **Vier Bauarten, und jede sagt, wie weit sie getragen ist:** Stirnrad (ein- und zweistufig, voll), Planetensatz (voll, mit Montagebedingung `(z_s+z_h) % n_p == 0` und Nachbarbedingung; beide Eingriffe gerechnet, der Innen-Eingriff kommt korrekt guenstiger heraus, weil `(u−1)/u` statt `(u+1)/u` zaehlt), Kegelrad (Tragfaehigkeit ueber das **Ersatz-Stirnrad** nach Tredgold — eine Naeherung, und sie steht als solche in der Ausgabe) und Schnecke (**keine** Zahnfussrechnung; dort zaehlen Wirkungsgrad, Selbsthemmung und Erwaermung, und weil der Wirkungsgrad so stark am Reibwert haengt, steht eine SPANNE da und keine Zahl). **Der Einbauort ist ein Tor, keine Beschriftung:** `EINBAU_ERLAUBT` sagt, welche Bauart wo sitzen kann — `in_welle` (Planetensatz in der Hohlwelle des Laeufers, der integrierte Antrieb) geht nur beim Planetensatz, ein Stirnradsatz wird abgewiesen und nicht genaehert. `in_welle_pruefen` stellt drei Zahlen nebeneinander und sagt, **welche bindet**: was der Satz braucht (Hohlrad-Fusskreis + Wand), was gezeichnet ist (`shaftBoreD`) und was **magnetisch zulaessig** ist — letzteres nicht geschaetzt, sondern aus `ema_welle.pruefen` (ein Feldlauf, `bohrung.hoechstens_mm`). Gemessen an einer 90-mm-Welle: gezeichnet 70 mm, magnetisch zulaessig 66 mm, gebraucht 100,6 mm — der Satz passt nicht, die gezeichnete Bohrung ist ueberdies schon zu gross, und beides steht da. Ohne Wellenbefund wird ausdruecklich gesagt, dass die magnetische Grenze UNGEPRUEFT blieb: „passt in die gezeichnete Bohrung" ist nicht „zulaessig". Axial wird gegen Zahnbreite + Lager geprueft. **Werkstoffe sind FREMDWERTE** und stehen deshalb in `ema_referenz.GETRIEBE_WERKSTOFF` — ausdruecklich als **Annahme** (Groessenordnung der Werkstoffklasse mit Spanne), nicht in `MESSPUNKTE`, wo nur Zitiertes hingehoert; jede damit gerechnete Sicherheit traegt `werkstoff_beleg: "annahme"`, und **ohne Kennwert gibt es kein Modul** statt eines Ersatzwerts.  **Im Steckbrief und im Bericht steht es auch** — und aus DERSELBEN Quelle: `ema_steckbrief.getriebe()` liest die juengste abgelegte `getriebe`-Rechnung (`rechnungen/*_getriebe.json`) und rechnet **nichts** nach; das Getriebe gehoert nicht in `results.json`, die gehoert dem Pipelinelauf und wuerde es beim naechsten `run analyse` ueberschreiben. `ema_report._ensure_getriebe_section` haengt daraus den bebilderten Abschnitt an (Muster `_ensure_kuehlung_section`), `_single_md_tables` die Zahlen — die Prosa bleibt wertfrei wie ueberall hier. **Zwei Verwechslungen, die dabei auffielen und behoben sind** (s. `BEFUNDE.md`): `haelt` wurde beim Einbau in der Welle mit `passt` verrechnet, sodass ein Satz mit S_F 2,49 / S_H 1,06 als „traegt nicht" abgelegt wurde, obwohl ihm nur Platz fehlte — das schickt die Suche zu mehr Modul statt zu mehr Platz; und `rechnungen()` sortierte die Zeitmarken als ZEICHENKETTEN, sodass von zwei Rechnungen derselben Sekunde (`…000000` und `…000000-2`) die AELTERE als die juengere galt — im Dateinamen sortiert der Unterstrich ueber den Bindestrich. Zwei Verben in einem Agentenzug sind beide in Millisekunden fertig; das ist der Normalfall. **Bedienbar auch im Browser** (Reiter ⚙ Getriebe, `POST /getriebe` + `/getriebe/status`, eigener `_getriebe_state` nach dem Muster `design_ai`): die Maske ruft dieselbe Kette. `ema_getriebe.lauf(spec, projekt_dir, mit_feld=, mit_cad=, melde=)` fuehrt Feldlauf, Auslegung, Bild, Zeichnung und ist die EINE Stelle, an der das steht — Verb und Route sind sonst zwei Abschriften, die beim ersten Fehlerbericht auseinanderlaufen (derselbe Grund, aus dem alle drei Agentenkoepfe EINE `SKILL.md` lesen); ebenso `bestanden(erg)` fuer das Urteil „haelt UND passt". `ema_welle` und `ema_getriebe_cad` werden darin **erst beim Aufruf** importiert, damit der Rechenkern weiterhin ohne FreeCAD ladbar bleibt. Moment und Drehzahl kommen aus dem Payload des aktiven Projekts, wenn die Felder leer bleiben; fehlen sie ueberall, ist das ein 400 und keine Annahme. **`--uebernehmen` ist der Schritt, der es wirksam macht** (Haekchen im Reiter, `uebernehmen: true` an der Route, `cae_cli._getriebe_uebernehmen` unter allen dreien): die Auslegung wird nach `meta.json` unter `vehicle.getriebe` geschrieben, `gear_ratio` mitgesetzt — und **erst dann** rechnet der Fahrzyklus mit ihr. Bis dahin konnte `compute_drivetrain` den Schluessel zwar LESEN, geschrieben hat ihn niemand (s. `BEFUNDE.md`): jeder Lauf nahm weiter 9,5 und 0,95, waehrend die gerechnete Auslegung danebenlag — genau der Zustand, gegen den der Umbau gebaut war. Uebernommen wird nur, wenn die VERZAHNUNG traegt; wo der Satz sitzt, geht den Fahrzyklus nichts an. Gemessen am Stadt-Land-Zyklus: n_max 7475,5 -> 7488,7 1/min und ein anderes Spitzenmoment, weil eta an der Last haengt und `J_red` beim Beschleunigen wie Masse wirkt. **Zwei Planetenstufen, koaxial hintereinander — auch IN der Welle.** Der Planetensatz war auf EINE Stufe festgenagelt (`if art == "planeten": stufen_n = 1`), und damit endete er bei i = 10. Zwei Stufen tragen 9…100 und liegen auf derselben Achse hintereinander, mittig in der Bohrung. `in_welle_pruefen` nimmt deshalb die ganze **Kette** statt einer Stufe: radial bindet die **dickste** (sie teilen sich dieselbe Bohrung — wer summierte, verboete jede zweistufige Anordnung ohne Grund), axial dagegen die **Summe** der Zahnbreiten plus `STUFENABSTAND_MM` je Fuge plus die Lager, und der Befund sagt, wie viel Luft mittig an jeder Seite bleibt. **Die Aufteilung wird fuer die Bohrung GESUCHT, nicht nach Regel genommen** (`aufteilung_fuer_bohrung`): die uebliche Regel `i1 = sqrt(1,2*i)` ist aufs Bauvolumen gemuenzt und kennt die Bohrung nicht. Der Zusammenhang ist gegenlaeufig — ein groesseres `i1` laesst die zweite Stufe mehr Moment tragen, ein kleineres schiebt Uebersetzung in ihr Hohlrad — und das Optimum liegt bei jedem Moment woanders. Gemessen an i = 25 / 60 Nm: **174,4 mm noetige Bohrung gegen 199,5 mm nach Regel**, und ueber alle Aufteilungen spannt der noetige Durchmesser **174…347 mm**. Gesucht wird durch Abtasten und nicht ueber einen Gradienten, weil die Zielgroesse eine **Treppe** ist: Zaehnezahlen sind ganz und die Modulreihe springt (im Test nachgewiesen, die Kurve ist nicht monoton). Das Bild wird bei mehreren Stufen zum **Laengsschnitt** — von vorn laegen zwei koaxiale Stufen genau uebereinander und man saehe gerade nicht, worum es geht. Test: `test_getriebe.py` |
| `ema_getriebe_cad.py` — der Planetensatz ist eine BAUGRUPPE | **Gezeichnet wurden Sonne, Planeten und Hohlrad -- und sonst nichts** (bis 19.09.2026). Kein Steg, keine Bolzen, keine Wellen, keine Bohrungen in den Raedern, und vor allem: **nie nachgemessen**. Vier Fehler standen darin, jeder still (s. `BEFUNDE.md`): **(1) Die Zahnphase fehlte.** FCGear setzt auf JEDES Rad einen Zahn auf die +x-Achse, zwei so erzeugte Raeder stehen also Zahn auf Zahn. Gemessen ueber einen Versatzlauf: 0 Grad -> 336,7 mm3 Durchdringung Sonne/Planet, **9,00 Grad = genau eine halbe Zahnteilung -> 0,000 mm3**, und zwar am Planeten bei 0 Grad WIE bei 120 Grad; das Hohlrad ebenso um eine halbe Hohlradteilung. Der naheliegende Term `Stellwinkel * z_Sonne/z_Planet` ist die Verdrehung eines ABROLLENDEN Planeten -- Kinematik, nicht Zeichnung -- und laesst 262,9 mm3 stehen. Unbemerkt blieb es, weil der Phasenfehler in Zaehnen gerechnet genau dann verschwindet, wenn `z_Sonne/n_Planeten` aufgeht: der von der eigenen Auslegung erzeugte Satz (24 Zaehne, 3 Planeten) trifft das zufaellig. **(2) Die Raeder hatten keine Bohrung** -- die Sonnenwelle steckte zu 27,0 %, jeder Bolzen zu 58,8 % im Vollmaterial. **(3) Die FCGear-Quellobjekte blieben im Dokument stehen**, am Ursprung, also mitten in der Baugruppe: jedes Rad zweimal. **(4) Es gab keinen Steg** -- und damit keine Antwort auf „passt der Satz in die Hohlwelle". Jetzt: halber Zahnschritt je Rad, Bohrungen, `doc.removeObject` nach dem Kopieren, Planetenbolzen, zwei Stegwangen mit Bohrungen fuer Sonnenwelle und Bolzen, Sonnen- und Stegwelle, jedes Teil als eigenes benanntes Objekt PLUS dem Verbund. Dazu die **Verzahnungsart** (`gerade`/`schraeg`/`pfeil`, `ema_getriebe.VERZAHNUNG_ARTEN`, Vorgabewinkel 15 Grad): `beta` geht in Zahnform, Ueberdeckung, Zonen- und Breitenfaktor laengst ein, GEZEICHNET wurde es nur bei der Stirnradstufe. Erreichbar ueber `cae_cli getriebe --verzahnung`, die Maske im ⚙-Reiter und `POST /getriebe`. Vorbild fuer die Bauteile ist `Tools/planetengetriebe.py` aus `/home/cae/t2g/TextToGeometry` — **portiert, nicht kopiert**: T2G steht unter PolyForm-Noncommercial-NoMilitary und dieses Repo unter MIT (eine woertliche Uebernahme waere eine stille Umlizenzierung), und T2Gs Module importieren FreeCAD auf Modulebene, waehrend dieser Zeichner Text fuer einen fremden Prozess schreibt |
| Nachmessen am Getriebe — und der Schiedsrichter, der keine Boolesche ist | Der gebaute Satz wird paarweise ueber `common().Volume` geprueft (Muster `bau_eesm.py`), Ergebnis in `durchdringung_pct`/`durchdringung_paare`/`durchdringung_unklar`. Dabei kam ein eigener Befund heraus: **OCCs `common()` liefert bei einem gescheiterten Schnitt bitgleich das Volumen eines Operanden** — gemessen 22.364,90 mm3 fuer „Planet 0 steckt vollstaendig im Hohlrad", waehrend die beiden baugleichen Nachbarn 0,0 % zeigten und der Planet im LOCH des Rings sass. Zwei naheliegende Gegenproben versagen: der Huellquader entscheidet nichts (der eines Planeten liegt sehr wohl in dem des Hohlrads), und ein zweites `cut()` scheitert an derselben Stelle und BESTAETIGT den Fehler. Der Schiedsrichter ist deshalb eine **Punktprobe** (600 Wuerfe in den Huellquader des kleineren Koerpers, `Shape.isInside`) mit einem eigenen winzigen Zufallsgenerator, damit jeder Lauf dieselben Punkte nimmt: gemessen 0,0 % aus 346 Proben. Gemeldet wird das als *nicht nachweisbar* und NICHT als Durchdringung — eine 100-%-Meldung, die in Wirklichkeit ein Fehlschlag ist, schickt die Suche ans falsche Ende |
| `ema_getriebe_cad.in_motor_bauen` — der Satz im Motor | Oeffnet das **gebaute** Motordokument und legt den Planetensatz mittig auf die Achse. Ein dritter Erzeuger waere die dritte Abschrift derselben Geometrie gewesen; statt dessen laufen die beiden vorhandenen (`ema_freecad.build_full_motor_script` und `bauen`) unveraendert weiter und das Ergebnis wird zusammengefuegt. **Mittig heisst mittig im BLECHPAKET**, nicht in allem, was das Dokument enthaelt: die Hairpin-Wickelkoepfe ragen ueber beide Stirnseiten hinaus und verschoben den Satz gemessen um 2,9 mm. Der Bohrungsdurchmesser wird am Laeuferkoerper **abgelesen** (kleinster Zylinder um die Drehachse), nicht aus dem Payload geglaubt — eine Zahl aus der Eingabe sagt, was gewollt war, diese sagt, was gezeichnet wurde. Getriebe gegen Motor wird paarweise nachgemessen. Gemessen an einem 280-mm-Motor mit 118-mm-Bohrung und einem i=5-Satz: Bohrung 118,0 mm abgelesen, Satz 100,6 mm, **Durchdringung 0,0 %**. Passt es nicht, ist das ein Befund mit zwei Zahlen (bei 100-mm-Bohrung: 100,6 gegen 100,0 gebraucht) |
| `ema_feldbild.py` | **Magnetfeldlinien zum ANSEHEN — durchsichtig, aufgeschnitten, ein Pol, Längsschnitt.** Die Pipeline rendert längst ein Feldbild (`charts/em_field.png` aus `ema_pipeline._field_frame`), aber das ist ein **Berichtsbild**: schwarzer Grund, volle Fläche, |B| als deckende Heatmap, die Feldlinien als dünner Faden obendrauf. In der rechten Spalte des Agentenreiters — wo die Kacheln nebeneinander gelesen werden und eine Bildschirmaufnahme mitläuft — ist der Kasten zu und die interessanten Stellen (Luftspalt, Taschenstege, Barrieren) sind genau die dunklen. Hier steht die andere Hälfte: **die Feldlinie ist die Hauptsache, das Blech ist Kulisse.** **Was „durchsichtig“ heißt, ist der Kern:** nicht ein pauschaler Schleier (das wäre nur ein blasseres Berichtsbild), sondern **die Deckkraft IST die Flussdichte** — `durchsicht_cmap()` legt eine Alpharampe auf `magma`, also ist Luft (|B|≈0) unsichtbar und gesättigtes Blech nahezu deckend; man schaut durch die Maschine hindurch auf das, was Fluss führt. Dazu ist der Bildgrund selbst durchsichtig (`savefig(transparent=True)`) — **deshalb braucht `.kachel img.durchsicht` in `ema_agent.html` ein dunkles Schachbrett**, sonst läge der Alphakanal auf dem weißen Vorgabegrund von `.kachel img` und die Durchsicht wäre nicht als solche zu erkennen (Erkennung über den Dateipräfix `feld_`). Vier Ansichten: `linien` (ganzer Querschnitt) · `schnitt` (**Stator über einen Sektor weggenommen** — die Feldlinien im weggenommenen Material bleiben blass stehen, eine harte Kante ohne sie läse sich als Feldgrenze) · `pol` (**ein** Polsektor groß, quadratischer Kasten um den Polschwerpunkt statt der Hüllbox des Sektors, und die Höhenlinien aus dem **sichtbaren Ausschnitt** — über das ganze Bild bestimmt lägen im Zoom drei Linien) · `laengs` (Achsschnitt r–z). **Die Querschnitte teilen EINEN Löserlauf** (`feld_rechnen`): vier Lösungen wären vierfach teuer UND vier leicht verschiedene Felder in einer Bildreihe, die nebeneinander gelesen wird. **Der Längsschnitt ist der eine Fall mit einer Ehrlichkeitsgrenze:** die 2-D-FDM kennt kein z (kein σ, kein ∂/∂z), ein „Längsschnitt“ aus ihr wäre gezeichnet statt gerechnet — liegt eine Elmer-VTU im Projekt (`finde_vtu`), wird die Ebene y=0 abgetastet und zeigt den Endeffekt, sonst steht die Geometrie da **mit genau diesem Satz im Bild**. Zwei gemessene Fallen dabei: `ema_em3d._probe` gibt außerhalb des Netzes stillschweigend **Nullen** zurück, und ein `streamplot` darüber zeichnet kein leeres Feld, sondern einen Igel aus Rauschpfeilen — `_probe_gueltig` liest deshalb die `vtkValidPointMask` mit; und `zmax−zmin` des Netzes ist **nicht** die Paketlänge (gemessen 28 mm Luftkappe je Stirnseite bei L=80), die steht in der `result.json` neben der VTU (`_stapellaenge`). Magnetumrisse kommen aus `ema_pipeline._draw_magnet_outlines`, nicht aus einer zweiten Zeichenroutine. Bedient über **`cae_cli.py feldbild`** (`--ansicht`, `--n`, `--winkel`, `--last` bzw. `--iq/--id`, `--sektor`, `--vtu`); die Bilder landen in `<projekt>/charts/feld_*.png` und werden damit von der rechten Spalte **beider** Agentenköpfe über die normale Bilder-Änderungszeit gefunden — kein eigener Meldeweg je Kopf. Test: `test_feldbild.py` |
| `ema_em2d_stat.py` | **Magnetostatik in Elmer 2-D — die Gegenrechnung zum hauseigenen FDM.** `ema_em2d_harm` ist harmonisch und fuer den Kaefig gebaut; SynRM und EESM sind magnetostatisch, im Laeufer fliesst kein induzierter Strom und die Erregerwicklung fuehrt Gleichstrom. Getrennt wie `ema_em3d`/`ema_em3d_harm`, aus demselben Grund. **Wozu es das ueberhaupt gibt:** seit dem 20.09.2026 baut `_rasterise` den magnetlosen Laeufer aus `ema_laeuferbild.teile()` — derselben Quelle wie die Leinwand. Damit koennen Bild und Feld nicht mehr auseinanderlaufen, aber sie koennen **gemeinsam** daneben liegen; dafuer braucht es einen zweiten Loeser, der dieselbe Geometrie unabhaengig aufbaut (koerperangepasstes Dreiecksnetz statt kartesischem Raster) und mit **demselben** linearen `MU_R_IRON = 500` rechnet, damit die Abweichung zuzuordnen ist. **Was verglichen werden DARF:** die FORM der Luftspaltwelle (jede Seite auf ihren eigenen Effektivwert normiert) und das VERHAELTNIS zweier Betriebspunkte — nicht die Hoehe, denn der FDM eicht seine Amplitude auf `_analytical_Bgap`, und die liefert fuer eine magnetlose Maschine gemessen dieselben 0,63 T wie fuer die PSM daneben (s. `BEFUNDE.md`). **Der Bezugsfall traegt die ganze Stufe** (`teile=[]`, glatter Laeufer): dort MUSS d/q = 1 herauskommen — gemessen 1,0002 bei 0,03 % Klirranteil, Hoehe 0,970 T gegen 1,543 T aus `mu0*F1/g`, also eine gemessene Carterzahl von 1,59 fuer die hier gezeichnete offene Nut. Ohne diesen Gegenbeweis waere jede gemessene Salienz eine Aussage ueber einen Loeser, den niemand geprueft hat. **Zwei Fallen bei den Koerpernummern, beide gemessen:** `ElmerGrid -autoclean` nummeriert um (`zuordnen` erkennt jede Gruppe an Flaeche UND Schwerpunkt wieder — die Flaeche allein genuegt nicht, die 54 Statornuten sind flaechengleich und der Schwerpunkt von Luftspaltring und Laeuferblech liegt beidemal im Ursprung), und **Elmers `Save Geometry Ids` schreibt den Index des `Body`-Blocks, nicht die Nummer aus `Target Bodies`** — nach Werkstoff sortiert lag das Statorblech auf Body 3 und die Auswertung las unter „Luftspalt" die Flussbarrieren: 0,0042 statt 0,951 T, Faktor 225, ohne jede Fehlermeldung. `schreibe_sif` sortiert deshalb nach Koerpernummer und **weist ab**, wenn Body-Index und Zielnummer auseinanderfallen; `ema_em2d_harm` haelt dieselbe Bedingung nur zufaellig ein, weil seine Liste in der Reihenfolge der `GID_*`-Konstanten steht. **Die EESM traegt es seit dem 20.09.2026 wirklich** — der Kopf behauptete „SynRM/EESM" laenger, als es stimmte: `vorbereiten` brach mit `Could not create line` ab, weil die sechs Zwischenpolluft-Keile des Schenkelpollaeufers als `trapez` mit der inneren Breite **null** hereinkommen, also **Dreiecke** sind. Der Rasterer prueft Punkt-in-Polygon und stoert sich nicht an einer doppelten Ecke, `occ.addLine` auf zwei gleiche Punkte sehr wohl — genau die Sorte Fehler, vor der der Modulkopf warnt (dieselbe Geometrie in drei Fassungen, nur eine davon empfindlich). Entartete Ecken fallen jetzt im **gemeinsamen** Polygonbauer heraus, Ringschluss eingeschlossen, und weniger als drei verschiedene Ecken sind ein benannter Fehler statt einer kryptischen gmsh-Meldung. Gemessen danach: 77.433 Dreiecke, 72 Koerper, Anisotropie des Schenkelpollaeufers **1,738**, Erregung 0 → 0,0000 T / Nenn → 0,3423 T / doppelt → 0,6847 T, also **exakt 2,000x** — die Linearitaetsprobe, die ein linearer Loeser bestehen muss. Test: `test_em2d_stat.py` (39 Pruefungen ohne Elmer, `--echt` faehrt den Bezugsfall wirklich) |
| `ema_diagnose.py` | **Aus einem Fehlschlag einen BEFUND machen — was, warum, und was hilft.** Gemeldet als *„Oefter bekomme ich die Meldung 'Analyse fehlgeschlagen' und mehr nicht. Das ist auch teilweise unlogisch, da ich beispielsweise einen Frame rechnen kann.“* Beide Haelften der Beschwerde stimmen. **Warum der Frame kein Widerspruch ist:** `ema_analysis.render_preview_frame` fuehrt **kein einziges Tor** — es rastert und loest; `run_pipeline` fuehrt davor **vier** (Maschinenart, Grenzen, Rotor-Layout, Fliehkraft). Eine Zeichnung, die sich zeichnen UND als Frame rechnen laesst, kann an einem dieser Tore scheitern — das ist der Zweck der Tore, es stand nur nirgends. **Warum es nur EIN Tor mit Vorschlaegen gab:** `AuslegungReisst` traegt seit dem 12.09.2026 gerechnete Auswege, und die Oberflaeche macht daraus Knoepfe — geworfen wird sie aber nur vom Fliehkrafttor; alles andere landete als nackter Traceback im Protokoll. Dieses Modul macht aus JEDEM Fehlschlag dieselbe Form, die die Oberflaeche schon zeichnen kann: Titel, Befund, Wege mit Uebernehmen-Knopf, Hinweise, und eine fertige Chatfrage (**eingesetzt, nicht abgeschickt** — was gefragt wird, bleibt beim Menschen). **Jeder Weg geht durch `_anbieten(…, pruef, …)` und erscheint nur, wenn er sein Tor besteht** — dieselbe Regel wie `ema_rotorcheck.entlastung`, aber an EINER Stelle erzwungen statt an vier eingehalten. Genau daran fielen beim Nachmessen zwei eigene Fehler auf: die Luftspalt-Gegenprobe las `pruefe(…)["befunde"]`, eine immer nicht leere Liste (also immer wahr), und zwei Zweige prueften gar nicht — an einer entarteten Geometrie kam „Nuttiefe auf 1,0 mm — **-54,3 mm** Statorwand lassen hoechstens 1,0 mm zu“ heraus. Verdrahtet ueber `server._run` → `/status` → `_zeigeVorschlaege`; **keine neue Route** |
| `axialfluss/` + Routen `/axialfluss…` + Reiter **⊙ Axialfluss** + Verb `axial` | **Die Axialflussmaschine — eigener Parametersatz, eigener Staender.** Die Zeichenseite ist bewusst EIGENSTAENDIG gebaut worden („bau zuerst eine reine html5 canvas seite … wenn die richtig integrieren wir das") und BLEIBT es: der Reiter laedt sie als `<iframe>` auf `/axialfluss/`, wie der Agentenreiter `/agent`. Eine Quelle, kein zweites Layout; ueber `file://` laeuft dieselbe Datei unveraendert weiter, und `node pruefe.js` misst sie ohne Browser nach (27 Pruefungen). **Der axiale Parametersatz kommt aus der Bauart, nicht aus dem radialen** — das war die Vorgabe („der staender funktioniert doch ganz anders, den kannst du doch nicht gemeinsam verwenden"), und er umfasst 22 Schemaschluessel, von denen 12 mit der Zusammenfuehrung dazugekommen sind (Nutbreite in **mm** statt als Verhaeltnis, weil die Nut parallelflankig ist; Zahnlaenge, beide Joche, Wickelkopf, Stapel, Laeuferbauart, Magnetsegmentierung umfangs und radial, Fuge, Laeuferstaebe). **`ema_fluss.SEITE_FELDER` ist die EINE Zuordnung** Feldname ↔ Schemaschluessel; die Seite HOLT sie (`GET /axialfluss/felder`) statt sie abzuschreiben — eine zweite Zuordnung waere dieselbe Falle wie die handgespiegelte `magnetLegs`. Drei Umrechnungen stehen darin, und jede ist eine, die man genau einmal falsch macht: die Seite fuehrt den **Aussenradius**, das Schema den Durchmesser; die Seite die **Polzahl 2p**, das Schema die Polpaare; und `topo` (eser/dser/esdr, Igelspacher) und `axialBauform` (einseitig/afir/yasa, Industrie) sind **dasselbe Merkmal in zwei Vokabularen** — die Spaltzahl wird daraus ABGELEITET statt danebengestellt, und yasa gegen torus_nn folgt aus `axialJochStaenderMm == 0`. Weg ins Projekt: `GET /axialfluss/vorgabe` liest, `POST /axialfluss/uebernehmen` schreibt `meta.json` (Muster `/agent/vorgabe`) und setzt `fluxPath=axial` — danach fuehren die Tore von selbst. **Gerechnet** wird mit `cae_cli.py axial` oder `POST /axialfluss/rechnen`: Stufe 1 (`ema_axial`) und Stufe 2 (`ema_axial_fdm`) hatten bis dahin **keinen einzigen Aufrufer ausserhalb ihrer eigenen Tests** (s. `BEFUNDE.md`). B_gap rechnet Stufe 1 NICHT, sie bekommt es — aus der Arbeitsgeraden oder gemessen —, und die Abweichung der beiden steht da, statt dass eine Zahl stillschweigend gewinnt. **Drei Loeser auf derselben Scheibe, und sie liegen innerhalb von 3 %** (Stand 07.10.2026): `axialfluss/schnitt.js` 1,0819 T, `ema_axial_fdm.felder` 1,0643 T, der Elmer-Ringsektor `ema_axial_em3d` ~1,10 T. Dahin war es ein Weg ueber einen Fund, der die ganze Stufe betraf: am 06.10.2026 lagen Mehrschnitt und Sektor **+49 % (Spitze 68 %)** auseinander, und das war keine Physik, sondern eine **Definition** — `schnitt()` pinnte die SPITZE des geloesten Feldes auf `eichung_magnet`, einen flussgewichteten MITTELWERT (`Br·perm·alpha`), und meldete davon die GRUNDWELLE. Die drei Groessen liegen um 1,00 : 1,18 : 1,46 auseinander. Dazu war die gepinnte Spitze die des **genuteten** Feldes, und die ist kein Mass fuer den Fluss (ueber einem Zahn ist er gebuendelt: gemessen +23,5 % Spitze bei −9,6 % Grundwelle) — derselbe Befund, der im Kopf von `carter()` schon stand, das aus genau diesem Grund an der Grundwelle rechnet. **Jetzt drei BENANNTE Anker** (`eichung_magnet_spitze` / `_grundwelle` / `eichung_magnet` = weiter der Mittelwert, damit die vorhandenen Aufrufer Ziffer fuer Ziffer gleich bleiben), und geeicht wird an der Spitze eines **nutlosen Begleitlaufs** — der Nutungsverlust wird damit GEMESSEN statt aus `KC` angenommen. Die Zeichenseite hatte denselben Fehler Zeichen fuer Zeichen und ist mitberichtigt; der Spiegel in `test_fluss.py` fuehrt `feld.js` dafuer jetzt **mit `node` aus** statt die Formel abzuschreiben. **Zwei Folgen, die man nicht erwartet haette:** die frueher gemeldete Nicht-Konvergenz der Python-Stufe ueber N war ein Artefakt derselben Eichung (die genutete Spitze sitzt auf einer getreppten Zahnkante, deren Lage mit N wandert) und liegt jetzt bei **0,1 % ueber N = 300…700** — der vorgemerkte Umbau auf ein schichtbuendiges Gitter ist damit **nicht noetig**; und die Schnittkonvergenz von `psi` faellt von >8 % auf **1,2 % schon bei k = 2**. Was uebrig bleibt, ist das Ergebnis und nicht der Fehler: die Abweichung wechselt von innen nach aussen das Vorzeichen, weil der Mehrschnitt ueber r flach ist und das 3-D-Feld um 14,6 % steigt — genau der `d/dr`-Term, fuer den der Sektor gebaut wurde. **Das `(2/pi)` in `betriebspunkt` stand bis zum 16.10.2026 auf einem schon gemittelten Wert und ist jetzt berichtigt.** Der Term ist der Mittelwert einer halben Sinuswelle ueber ihre AMPLITUDE, setzt dort also eine Grundwellenamplitude voraus; eingesetzt war `eichung_magnet`, der Flussmittelwert. Drei Messungen, jede schaerfer als eine Fremdmaschine: am geloesten Verlauf direkt integriert ergab die Formel **51,74 mWb/m** gegen 81,27 Gesamtfluss und 75,00 Grundwellenfluss — also genau 2/pi des Gesamtflusses und **weder noch**; die Hausbruecke `ema_asm.k_norm` (ueber die Momenterhaltung hergeleitet) geht nur mit der Grundwelle auf (**1,0000** gegen 0,6866); und die beiden Stufen desselben Moduls gaben zwei Kt — `psi_gemessen/psi_analytisch` lag ueber 13 Geometrien bei 1,10…**1,50** (37 % Spanne), jetzt bei 0,86…0,95 (10 %), und das Restglied laeuft monoton mit dem GEMESSENEN Carterfaktor, ist also Nutung und Streuung und kein Formelfehler. `formfaktor_grundwelle = (4/pi)*sin(a*pi/2)/a` wird **multipliziert** (wirkt damit auch auf ein gemessenes B) und steht in `betriebspunkt` UND im axialen Zweig von `compute_performance`. **Das bewegt jedes Axialprojekt**: bei alpha = 0,85 Kt 0,0790 → 0,1150 (+45,6 %), EMK 16,5 → 24,0 V, Eckdrehzahl 33.591 → 23.094 1/min, i_q bei 50 Nm 634,6 → 435,7 A; `P_Cu` bewegt sich nicht (es kommt aus Stromdichte x Kupfervolumen). **Radial ist ausdruecklich UNBERUEHRT** und offen: dort liefert `_analytical_Bgap` fuer Oberflaechenmagnete ebenfalls `Br*perm*alpha`, aber `run_em_analysis` pinnt die SPITZE des geloesten Feldes darauf, und die geloeste Grundwelle landet nahe daran (gemessen SPM 0,956x, V-Form 0,570x) — ob das eine Konvention ist oder eine Folge der Eichung, ist nicht entschieden, und es mitzuaendern verschoebe jedes abgelegte Projekt. Ebenfalls offen: eine passende FREMDmaschine; die einzige frei abrufbare mit Prototyp und Messung ist kernlos mit 16 mm Spalt und wuerde das Modell an seiner Topologie messen. Alles fuenf in `BEFUNDE.md`. **Bedienbar ist das Ganze seit dem 07.10.2026 aus derselben Maske wie radial.** Vorher lief aus dem Browser **kein einziger** Axiallauf: `_gate_maschinenart` rief `stufen_pruefen(data, stufen or _ALLE_STUFEN)`, und `stages` ist dort immer `None` — geprüft wurde also der volle Satz, das Tor blieb an `geometry`/`structural` hängen und wies den Lauf ab, obwohl Feld, Thermik und Fahrzyklus tragen (dieselbe Lehre wie bei den Maschinenarten eine Ebene tiefer, dort schon einmal behoben). Jetzt **verengt** `run_pipeline` den Stufensatz (`ema_fluss.stufen_aufteilen`) und nennt jede übersprungene Stufe samt dem, was sie stattdessen rechnet (`STUFE_STATTDESSEN`). **Die Feldstufe rechnet dabei wirklich den Mehrschnitt** — `fdm_resolution` ist das N des abgewickelten Gitters, `axial_schnitte` die Scheibenzahl (Vorgabe aus `ema_text2ema.GUETE`: Entwurf 5, Detail 9), B_gap(r) und ein eigenes Diagramm landen im Projekt. Gerechnet wird der **LEERLAUF**, weil `B_gap_T` in diesem Werkzeug überall das Leerlauffeld heisst; das war beinahe ein falsches Etikett — bei 100 Nm meldete die Stufe für Ferrit 1,0844 gegen 1,1225 T für N35, also 3,4 %, obwohl Br um 65 % fällt, und das ist kein Fehler sondern die **Ankerrückwirkung** (Ferrit braucht 2,9× den Strom, dann ist das Spaltfeld überwiegend Ankerfeld). Im Leerlauf skaliert es exakt mit Br (1,0656 → 0,3690 T). **Vier Tore lagen hinter dem ersten**, jedes erst nach dem vorigen sichtbar und jedes einzeln tödlich: `estimate_saliency` (antwortet jetzt **1,0** — Oberflächenmagnete, Ld = Lq, genau was `betriebspunkt` ohnehin voraussetzt), `_analytical_Bgap` (**delegiert** an `eichung_magnet`, Abzweig VOR `geom["statorID"]`), `ema_thermal.compute_losses` (`int(geom.get("nAx", 1))` an einem ausdrücklichen `None` — die Thermik war dadurch für den Axialfluss unerreichbar, obwohl sie seit dem 06.10. gerechnet wird) und die **analytische Strukturkennlinie**, die als einzige durch kein `_do(...)` geschützt ist und für eine Scheibe eine maximale sichere Drehzahl aus der Lamé-RINGspannung in `summary` und Bericht schrieb; jetzt übersprungen, `max_safe_rpm = None` heisst *nicht gerechnet*, und wo eine Zahl zum Weiterrechnen gebraucht wird, tritt die angeforderte Höchstdrehzahl ein — ausdrücklich als Betriebs- und nicht als Festigkeitsgrenze. **Der Reiter ③ Betrieb & Material gilt mit, und das ist gemessen:** Luft statt Wasser 45,5 → 223,2 °C Wicklung, Ferrit statt N35 B_gap 0,814 → 0,282 T und Kt 0,561 → 0,194, Blech M270 → M800 45,5 → 48,9 °C, Kupfer → Alu 45,5 → 48,0 °C, Umgebung 25 → 80 °C ergibt 45,5 → 100,5 °C, Last 100 → 200 Nm ergibt 45,5 → 56,8 °C; N 300 → 800 bewegt das gemessene Feld um 0,02 %, 5 → 9 Schnitte um 0,4 %. **Die Fussleiste trägt zwei Auswahlfelder** — *Fluss* (axial/radial, schreibt in das EINE Feld `#flux_path` und löst sein `change` aus, statt einen zweiten Zustand zu führen) und *CAD* (Vollmotor | nur Läufer; dabei wurde `ema_freecad.build_em_rotor_script` erreichbar, das **keinen einzigen Aufrufer** hatte). Für die Scheibe ist das CAD-Feld gesperrt und sagt warum. **Die Struktur-FEM trägt den Axialfluss nicht — die Scheibe bekommt seit dem 11.10.2026 statt dessen IHRE beiden Lasten, und zwar aus der Maske.** Die FEM vernetzt den Zylinder-Rotor und lädt ihn mit Fliehkraft, die Lamé-Kennlinie daneben ist die Ringspannung eines rotierenden Rings; beides geht an der Scheibe vorbei. `ema_pipeline._axial_struktur` ruft an derselben Stelle `ema_axial.anzug`/`ruecken`/`bandage` und baut **nichts** nach (Muster `ema_axial_fdm.felder` für die Feldstufe); `_axial_struktur_chart` zeichnet Dicke→Durchbiegung, die durchgebogene Scheibe im Schnitt und die Magnethaltung über der Drehzahl nach `charts/axial_struktur.png`. Gemessen am Vorgabe-Payload: Anzug **212,4 kPa = 7,52 kN je Luftspalt** (negative Steifigkeit 30,1 MN/m — zwei Spalte heben sich nur bei MITTIGEM Ständer auf), Rückenblech magnetisch 9,28 gegen 11,10 mm aus der Durchbiegung (**bindend ist die Durchbiegung**), gezeichnete 13,0 mm → 62,3 µm = **6,2 % des Luftspalts** bei 10 % zulässig, und **56,9 kN** Magnetfliehkraft IN der Scheibenebene, wo kein Blechsteg steht. Die Zahlen stehen im `summary` (`axial_*`) und damit zugleich in Steckbrief, Bericht, `ema_db.HERKUNFT` (eigene Methode **`axial1d`** — die Kreisringplatte wird achssymmetrisch GELÖST und ist weder ein geschlossener Ausdruck noch die Lamé-Formel) und im Ergebnisreiter (Block **⊙ Scheibenfestigkeit**, der den radialen Teil dort ausblendet: seine Tabellen sind bei einer Scheibe leer, und eine leere Tabelle liest sich wie ein Fehlschlag). `ema_sicherheit` bekam das Kriterium `durchbiegung` und sagt beim Axialfluss **nicht** mehr den Satz über „Ringformel“ und „Spannungsspitzen an den Stegen über den Magnettaschen“ — den es dort Wort für Wort nicht gibt. **Es fällt dabei KEINE Höchstdrehzahl an**, und das steht als Grund da: der Anzug hängt an B_gap und nicht an der Drehzahl, und die Magnethaltung braucht eine zulässige Spannung, für die es keine Werkstofftabelle gibt — wer eine hat, trägt sie als `axialKlebeZulMpa`/`axialBandageZulMpa` in ③ Betrieb ein und bekommt ein Ja oder Nein, sonst steht die Kraft da und kein erfundener Querschnitt. Offen bleiben die Fliehkraftspannung des Blechs gegen seine Streckgrenze und die Verbindung Scheibe–Nabe (als starre Einspannung angenommen, und dort sitzt der größte Hebel); beides steht als „Nicht gerechnet“ unter dem Ergebnis. **`cad` trägt ihn seit dem 07.10.2026** über `ema_axial_cad` (eigener Erzeuger, `ema_fluss.cad_weg`) und **`em3d` seit demselben Tag** — über `ema_axial_em3d` (anti-periodischer Ringsektor), und `run_em3d` prüft dafür den **Flussweg VOR der Maschinenart**: eine Axialflussmaschine ist payloadseitig eine PSM, wäre also stillschweigend in den magnetostatischen Vollmotorweg gelaufen. Gemessen über die Route: 25.784 Knoten, Sektor 22,5°, +5,7 % gegen den Mehrschnitt, Randabfall innen 85 % / aussen 90 %. Der 3-D-Reiter sagt in der Geometriezusammenfassung, welcher Löser läuft. Gezeichnet wird die Scheibe im Reiter ⊙ Axialfluss. **Nur `run_em3d` verzweigte damals — die vier anderen Einstiege in denselben Netzbauer nicht, und das fiel erst am 16.10.2026 auf** (gemeldet aus der „🔁 Schnellen Pol-Berechnung“): Sektor, Drehzahlband, ROI-Verfeinerung und Modellvorschau landeten über `_tor_layout` in `rotor_layout_check` und bekamen dessen Axialbefund als **Layoutabsage** — mit Abhilfen („die genannte Tasche kleiner/weiter aussen setzen, die Welle duenner“), die an einer Scheibe nichts bedeuten, und mit einer Freigabe (`layoutFreigabe`), die in genau den falschen Zylinder geführt hätte: ein Axialpayload trägt die radialen Schemavorgaben weiter mit (gemessen Stator Ø 280 / Läufer Ø 188,6 mm gegen eine gezeichnete Scheibe von Ø 260 mm). Jetzt gibt es `ema_em3d.FlusswegFalsch` und `_tor_flussweg`, und das steht als **erste** Zeile in `_tor_layout` — also vor der Maschinenart (der Axialfluss käme an ihr vorbei, `machineType` bleibt „pmsm“) und an dem einen Punkt, durch den `_build_mesh_capped` UND `_build_sector_mesh` beide gehen. `layoutFreigabe` öffnet diese Tür **nicht**: hier ist kein Risiko abzuwägen, sondern nur das falsche Modell. Ein eigener Typ und nicht `LayoutUngueltig`, sonst böte `ema_diagnose` Knöpfe für Taschenlage und Wellendurchmesser an. **Die Pol-Berechnung wird dabei nicht abgewiesen, sondern geführt** — was sie verspricht (EINE Polteilung, anti-periodisch, zum Kranz gespiegelt) IST der axiale 3-D-Weg, also verzweigt `run_em3d_sector` wie `run_em3d` auf `_run_em3d_axial`; das `node_budget_pct` gilt nur für das radiale Sektornetz und wird **gemeldet statt überhört**. Sweep, ROI und Vorschau sagen, was für die Scheibe an ihre Stelle tritt. Derselbe Fehler steckte in `cae_cli.py rotor-check`: „Layout ABGELEHNT“ mit **Exit 1**, während zehn Zeilen darunter das Fliehkrafttor denselben Fall sauber als ℹ führt — jetzt „Layout: NICHT zuständig“, und es zählt weder ins Urteil noch in den Exit-Code. Und eine Etage tiefer in `ema_optimize._baubar`, dem gemeinsamen Kern von `leistung`/`ausreizen`/`studie`/`zielwert`: dort ist `baubar=False` für eine Scheibe **richtig** (der schnelle Bewerter rechnet Zylinderringe mal Blechpaketlänge), die Begründung war es nicht — sie nennt jetzt den Weg (`cae_cli.py axial`, `paarvergleich` über `ema_axial_vergleich`) und trägt `baubar_art="flussweg"`, womit `ema_leistung` „Dieses Werkzeug ist hier nicht zuständig" schreibt statt „nicht baubar": *unbaubar* ist ein Urteil über eine Zeichnung, und hier wird keine beurteilt. **Seit dem 09.10.2026 ist der ⊙-Reiter die Geometriemaske des Axialflusses, nicht nur seine Zeichnung.** Drei Dinge hingen daran und keines tat etwas: (1) `buildPayload` schickte `fluxPath="axial"` **mit dem radialen Vokabular und ohne eine einzige axiale Zahl** — ② Geometrie hat kein `axial*`-Feld, und der Lauf starb an der ersten (`'axialAktivOD' fehlt`, samt Traceback im Protokollfenster; dieselbe Wand an `/em3d` und `/cad_preview`). Jetzt liest die Maske das Formular des ⊙-Reiters (gleicher Ursprung, `werteLesen()`) und lässt es über **`POST /axialfluss/geom`** umrechnen — dieselbe `ema_fluss.aus_seite` wie die Übernahme, nur ohne abzulegen; gemessen reisen 22 axiale Schlüssel mit. Was dennoch fehlt, ergänzt `ema_fluss.axial_ergaenzen` **mit Auskunft** (`server._axial_ergaenzen` an vier Türen, in der Pipeline wiederholt für Warteschlange und CLI, idempotent) und nennt jeden Wert im Protokoll samt dem Satz, dass er ein Ausgangspunkt und keine Auslegung ist — `axial_vorgabe` gab es längst, gerufen hat sie nur `cae_cli.py`. (2) **Ein Flussweg, eine Geometrieseite:** axial blendet ② Geometrie aus und ⊙ Axialfluss ein (und umgekehrt); steht man auf dem Reiter, der verschwindet, wird umgeschaltet. Ausgeblendet wird der KNOPF, nicht die Felder — `buildPayload` liest Welle, Baulänge und Umrichter weiter aus dem DOM, und ein halb abgeräumtes Formular wäre ein zweiter Zustand. (3) Auf ③ Betrieb, ④ Berechnung und ▶ Live-Simulation zeigt das Vorschaufenster jetzt die **Scheibe** statt des radialen Querschnitts — nicht nachgezeichnet, sondern als Bild aus den Leinwänden `c_front`/`c_schnitt` des `<iframe>` herübergenommen (`drawImage`); eine zweite Zeichenfassung wäre die nächste `magnetLegs`-Drift, und zwar dort, wo man sie am wenigsten bemerkt, weil beide Bilder richtig aussehen. Die Echtzeitdaten treten solange beiseite und sagen warum (sie kommen aus dem radialen FDM-Modell der Leinwand). Dazu bekam ④ Berechnung die eine axiale RECHENgröße, die bis dahin in `ema_text2ema.GUETE` und in `cae_cli.py` stand, aber in **keinem Feld der Maske**: `axial_schnitte` (k Scheiben des Mehrschnitts, Entwurf 5 / Detail 9) — `test_steckbrief` beanstandete den Abgleich der beiden Tabellen, und der Browser schickte den Schlüssel gar nicht mit. **Zweiter, verdeckter Teil desselben Fehlers:** `ema_axial_thermik._geo` las `axialNutBreiteMm` roh, wo 0 „aus `slotWidthRatio` ableiten“ heißt — mit 0 starb `ema_axial_em3d.baue_netz` an einem `Degenerate box` aus Gmsh (b_nut 0,000 → 7,563 mm; eine gesetzte Nutbreite bleibt unberührt). Alles in `BEFUNDE.md`, 09.10.2026. **Drei Reparaturen am Mehrschnitt, 16.10.2026, ausgelöst von der Frage „laufen die Feldlinien nicht immer axial?“** (voll in `BEFUNDE.md`). (1) **Die Nut schnitt durch das Ständerjoch**: `rastere_scheibe` gab `_nuten` die Bandhöhe `statorhoehe` als Schnitttiefe, und die trägt seit dem 06.10. das Joch mit — jede Bauform mit Joch hatte im Feldmodell keines (torus_nn 0,0 von 12,0 mm). Jetzt ist `zahnlaenge()` eine eigene Größe und `statorhoehe = _zahnlagen()*Zahn + Joch`; TORUS-NN B1 0,0922 → **1,0675 T** bei Klirr 3,04 → 0,46, sein Ständerband 37 → 62 mm (beidseitig genutet heißt zwei Zahnbänder, und das wandert über `lagen()` in Thermik, CAD und 3-D mit). (2) **Die seitliche Randbedingung war Dirichlet, wo sie periodisch sein muss**: `A = 0` auf einer senkrechten Linie heißt `B_x = 0`, erzwungen an der Polgrenze — dort, wo der Umfangsfluss im Joch sein Maximum hat. `_build_fv_matrix(mu, periodisch_x=True)` ist eine Maskenzeile (das `np.roll` wickelt ohnehin um), geht in den LU-Cache-Schlüssel ein und ist **per Vorgabe aus** — der Radialpfad bleibt Ziffer für Ziffer gleich (`test_fdm_golden.py`). Dazu lief der Ersatz-Flächenstrom nicht um (zentrale Differenz ohne `np.roll`), was **nur bei Läuferwinkel 0** die Grundwelle um 46 % einbrechen ließ — der Stellung jedes Standbilds. (3) **Die Polsterung ist jetzt eine Fluss-Sperre** (`POLSTER_MU_R`) statt Eisen: mit Eisen liefen 59 % des Rückflusses NEBEN dem gezeichneten Rückenblech, das dadurch über 4…40 mm **keine einzige Stelle** bewegte. Zusammen: Läuferdrehung 2,0 → 0,6 %, Fensterbreite 0,34 → 0,37 %, Rückenblech +0,0 → **+4,1 %**. Sättigung zeigt der lineare FDM weiterhin nicht. **Der 3-D-Zwilling ist am selben Tag mitgegangen**: der „Luftrand“ des Elmer-Ringsektors war Eisen (`ema_axial_em3d`, Befund E vom 11.10.) — an den exportierten Feldlinien eines Laufs nachgemessen liefen sie im Ständer zu 0,56–0,63 **radial** statt axial, weil das Eisen von r = 55,8 bis 149,2 mm reichte, wo die Scheibe bei Ri = 75 / Ro = 130 endet. `baue_netz` baut die Schichten jetzt über `[ri, ro]` und den Rand als **eigenen Körper** — damit erklärt die Zuordnung am Schwerpunkt ihn von selbst zu Luft. Und die Reparatur legte den nächsten frei: die Nut schnitt auch dort durch das Joch (`lg["d"]` statt einer Zahnlänge), bisher verdeckt vom Eisenrand, der als Ersatz-Rückweg einsprang — allein repariert fiel TORUS-NN auf B₃D 0,4966 T gegen 1,0660 T aus dem Mehrschnitt. Gemessen mit Elmer: YASA 2,47 → **1,91 %**, TORUS-NN 5,52 → **1,64 %**; YASA ist von der Jochhälfte unberührt (`kenn = "durch"`, jochloser Ständer) und damit die Gegenprobe. Festkörper jetzt 75,1…130,0 mm, Ständer **axial 0,60–0,90**. **Die Zeichenseite rechnet ENTPRELLT, nicht bei jedem Tastendruck** (`feldMarke`/`feldAnstossen`, `FELD_PAUSE_MS = 260`, seit 16.10.2026). Gemeldet als „das Aendern der Werte im Tab Axialfluss geht sehr zaeh": der Kommentar an der Aufrufstelle sagte, das Feld werde „nur auf Zuruf" gerechnet — nur IST der Zuruf das Haekchen `feldAn`, und das steht per Vorgabe an, waehrend `zeichne()` an `input` jedes Feldes haengt. Gemessen am Vorgabe-Entwurf (ny = 110, 15.312 Zellen): **207 ms** je Tastendruck im Leerlauf, 235 unter Last, 387 bei ny = 160, 1000 bei ny = 220 — gegen **1,2 ms** fuer alles Zeichnen zusammen (Draufsicht 1,05 ms bei 867 Canvas-Aufrufen, Halbschnitt 0,07, Abwicklung 0,06, Tabelle 0,04). Verhaeltnis **170 : 1**, also genau eine Stelle zu heilen. `feldMarke` merkt, woran das Bild haengt (`rs` gehoert dazu, `rzN` und `theta` nicht — der Winkel liest nur ab), bis zum Lauf steht „rechnet das Feld …" statt eines veralteten Feldes zu anderen Zahlen, und die Zeichnungen bleiben sofort; `rechnen()` ist der ausdrueckliche Zuruf und setzt den Merker mit, damit der entprellte Lauf nicht gleich noch einmal laeuft. Dasselbe Muster eine Ebene tiefer beim Mehrschnitt (`rzAnstossen`). **Das Drehzahlband der Pol-Berechnung ist dort gesperrt und traegt die Begruendung** (der Ringsektor rechnet den Leerlauf und hat ueber Drehzahl und Last nichts zu variieren) statt den Lauf erst starten zu lassen — nicht zu verwechseln mit dem Drehzahlband der FDM-Animation in ④ Berechnung, wo der Grund ein anderer ist (`betriebspunkt` ohne Drehzahlterm, s. oben). Beides in `BEFUNDE.md`, 16.10.2026. **Alle drei Feld-Darstellungsarten rechnet die Scheibe seit dem 17.10.2026 — und das Drehzahlband sagt, warum es keine gibt.** Gemeldet als „bei der axialflussfaschine kann ich kein drehzahlband im fdm solver rechnen auch wird das Feld-Darstellung Ankerrueckwirkung / Last-Rampe nicht gerechnet", und beides stimmte aus zwei verschiedenen Gruenden. Die beiden Haken in ④ Berechnung waren axial **wirkungslos** — die Schleife steht zweimal als `for mode in (field_modes if not _axial_lauf else [])`, ohne eine Zeile im Protokoll: anhaken, warten, und ein Ergebnis bekommen, das von dem ohne Haken nicht zu unterscheiden ist. Darstellbar waren sie von Anfang an, denn `rastere_scheibe` baut den Strombelag aus `iq` **und** `id_` auf (`id_*cos(el) - iq*sin(el)`); der Stromwinkel steckte dort laengst, es hat ihn nur niemand durchgefahren. Jetzt `ema_axial_fdm.frames(..., art=…)` mit `ARTEN_BILD` und `_bildpunkte`, das je Art nur die drei Zahlen je Bild liefert (iq, id, Winkel) — EINE Loesung, EINE Eichung, EINE festgehaltene Farbskala; die Pipeline fuehrt sie in `frames`/`frames_react`/`frames_load`, also durch dieselben Routen wie radial (`/field/<mode>/<n>`, `/project/<id>/video/<mode>`). Ohne Last gibt es **keine** Bildreihe und dafuer den Grund, statt n gleicher Bilder. **Dabei fiel auf, dass die Scheibenbilder ueberhaupt keine Last zeigten:** `frames` und `schnitt_figur` loesten selbst, auf der ROHEN Summe `j_magnet + j_anker` — die beiden Anteile brauchen aber Eichfaktoren, die um Faktor **1343** auseinanderliegen (gemessen 1,19e-6 gegen 1,60e-3; dieselbe getrennte Eichung, die `schnitt` laengst rechnet und `run_em_analysis` radial). Roh addiert trug der Anker ein Tausendstel seines Gewichts: von Leerlauf auf Volllast bewegte sich das Bild um **0,006 %**, war also ein Leerlaufbild mit „Last" darueber. Geeicht steigt die Spaltspitze 1,384 → **2,486 T** (+80 %), |B| p98 um 13 %. `schnitt(..., bilddaten=True)` ist jetzt die eine Quelle fuer Kennwerte UND Bild (opt-in, weil `felder` den Schnitt k-mal aufsammelt und drei `(N, N)`-Felder je Schnitt sonst in `results.json` landen). Die Einzelbild-Vorschau haengt an `schnitt_figur` und ist mitbehoben. **Das Drehzahlband dagegen bewegt die Scheibe wirklich nicht**, und das ist gemessen: `ema_axial_fdm.betriebspunkt` hat **keinen Drehzahlterm** — `i_q = T/Kt`, `i_d = 0` (Oberflaechenmagnete, keine Salienz) und keine Spannungsgrenze; bei 500 und bei 30.000 1/min stehen Ziffer fuer Ziffer dieselben 489,8 A, obwohl die Eckdrehzahl bei 12.920 liegt. Ein Band waere n gleiche Bilder, und das ist schlimmer als keines: es sieht nach einer Messung aus. Der Grund steht am Haken (`#fm_axial_hinweis`) und im Protokoll des Laufs; die fehlende **Feldschwaechung der Scheibe** steht als offener Befund in `BEFUNDE.md` und wird NICHT nebenbei erfunden — sie verschiebt jeden Strom, jeden Verlust und jede Temperatur jedes Axialprojekts. Tests: `test_fluss.py` (101), `test_axial.py` (88), `test_axial_fdm.py` (109), `test_axial_cad.py` (42), `test_axial_thermik.py` (20), `test_axial_em3d.py` (54, mit `--echt` mehr), `smoke_test.py` `[⊙ Axialfluss]` (5, mit `--cad` 6), `axialfluss/pruefe.js` (27) |
| `ema_axial_em3d.py` | **Der Axialfluss in Elmer 3-D — der Ringsektor, und sein Zweck ist das GEGENRECHNEN.** Der Mehrschnitt (`ema_axial_fdm`) loest die abgewickelte θ–z-Ebene bei mehreren Radien und laesst `∂/∂r` fallen; was dieser Term wirklich kostet, kann er von sich aus nicht sagen. Hier wird EINE Polteilung als echter Ringsektor vernetzt (gmsh-OCC, `addCylinder(angle=α)`), die beiden Winkelflaechen **anti-periodisch** gekoppelt (`Periodic BC` + `Rotate` + `Scale = Real -1` + Lagrange — ohne Lagrange bindet die Kopplung die Kanten-DOF der Whitney-Basis nicht), magnetostatisch mit `WhitneyAVSolver` und **Direct/MUMPS** geloest (iterativ stagnierte >200 s, mit MUMPS 9 s — dieselbe Hausregel wie im radialen Sektor). **Gerechnet wird in Millimetern, ohne `Coordinate Scaling`**: die Magnetostatik ist skaleninvariant, und zwei Einheitensysteme in einer Kette sind die Stelle, an der jemand den Faktor 1000 sucht. **Die Magnetisierung zeigt AXIAL** (`Magnetization 3`), und ihr VORZEICHEN je Lage kommt aus `ema_axial_fdm._BAUFORMEN` — das ist der ganze Unterschied zwischen YASA (NS, `[1, 1]`: der Fluss geht axial durch den Zahn) und TORUS (NN, `[1, -1]`: er laeuft im Staender umfangs), und wer es hier verliert, baut die falsche Bauform. **`_lagen` liest die Schichtung aus derselben Quelle wie der Mehrschnitt**, und der erste Entwurf schrieb sie stattdessen noch einmal auf: er legte beim YASA zwei Zahnbaender uebereinander und kam auf 90 mm Bauhoehe, wo Mehrschnitt und Thermik 65 mm rechnen — ein 3-D-Modell, das eine andere Maschine vernetzt als die Stufe, gegen die es gemessen werden soll, misst nichts. **Drei Fallen beim Bauen, alle gemessen:** die Netzverfeinerung lief zuerst ueber die halbe Maschine und kehrte nie zurueck (jetzt auf Kaestchen je Luftspalt begrenzt); der Magnet wurde nach **Schwerpunkt** klassifiziert und kam vierfach heraus, weil das C-foermige Restvolumen denselben Schwerpunktswinkel hat (11,25° beide) — zugeordnet wird jetzt ueber die **Fragment-Map**; und `B_gap` kam als 4e-15 T heraus, weil ALLE 2-D-Flaechen in „aussen“ gingen und damit `A×n = 0` auf jeder inneren Grenzflaeche stand (jetzt nur Flaechen mit genau EINEM angrenzenden Volumen, `gmsh.model.getAdjacencies`). **`vergleich` ist das eigentliche Werkzeug** und hat am 06.10.2026 prompt einen Fehler in der Stufe gefunden, die es messen sollte, nicht in sich selbst: +49 % Abweichung, und die Ursache war die Eichung des Mehrschnitts (s. `axialfluss/`-Zeile und `BEFUNDE.md`). Danach +2,5 % im Mittel, mit einem Vorzeichenwechsel von innen nach aussen — das ist der `∂/∂r`-Term, und damit die Zahl, fuer die es dieses Modul gibt. **Seit dem 16.10.2026 sind es 1,91 % (YASA) und 1,64 % (TORUS-NN)**: bis dahin war der „Luftrand" Eisen und die Nut schnitt durch das Joch (Befund E, s. `BEFUNDE.md`). `grenzen()` haengt an jedem Ergebnis: lineares Eisen (`MU_R_IRON = 500`, dasselbe wie der Mehrschnitt, damit eine Abweichung zuzuordnen ist), **Leerlauf** (kein Staenderstrom — nur dort unterscheiden sich die beiden in der Geometrie und sonst in nichts; mit Strom kaeme der Wickelkopf dazu, und der ist hier so wenig gebaut wie im radialen Sektor), EIN Pol (keine Schraegung, keine ungleichen Pole, keine Unwucht) und der Luftrand, dessen Breite ausdruecklich nachgemessen wird: zu schmal gewaehlt klemmt die Randbedingung genau den seitlichen Austritt ab, fuer den es den Sektor gibt. Test: `test_axial_em3d.py` (54 Pruefungen ohne Elmer — Schichtung, Sektorwinkel, Magnetzahl, Einheit, Antiperiodik, Magnetrichtung, konsekutive Body-Nummern, und seit dem 16.10.2026: das Eisen endet am Ringraum, die Luft fuellt den Rand, auf Zahnhoehe steht Luft im Ringraum und auf Jochhoehe keine; `--echt` rechnet den Vergleich wirklich). Bewusst ein **eigenes** Testfile und nicht an `test_axial_fdm.py` angehaengt: ein Pruefwerk, das beide Seiten einer Gegenrechnung in einer Datei hat, verleitet dazu, die eine an der anderen festzunageln — dann messen zwei Wege dasselbe |
| `ema_axial_thermik.py` | **Das LPTN der SCHEIBE — ein eigenes Netz, nicht das radiale mit anderen Zahlen.** `ema_thermal.conductances` ist ein Schalennetz von innen nach aussen (Welle → Laeufer → Spalt → Staender → Gehaeuse), und jede Flaeche darin ist ein Zylindermantel `2πRL`. Das ist nicht die falsche Parametrierung einer Scheibe, sondern die falsche TOPOLOGIE — deshalb hat `run_thermal_analysis` den Axialfluss bis zum 06.10.2026 ausdruecklich ABGEWIESEN: am Vorgabe-Payload lief die radiale Rechnung sonst klaglos durch und meldete 68,2 / 81,8 °C fuer eine Maschine, die es nicht gibt. **Drei Dinge sind wirklich anders, und sie sind der ganze Grund:** (1) der Staender hat **keinen** langen Zylindermantel nach aussen — beim YASA nur ein schmales Band `2πRo·(Zahn+Joch)`, bei jochlosem Bau fast nichts, der radiale HAUPTweg ist hier also der schwache (gemessen 30,6 W/K jochlos gegen 45,3 mit 12 mm Joch); (2) dafuer liegt die **Wicklung frei** — die Wickelkoepfe stehen innen UND aussen am Ringraum und sind vergossen, und das ist beim YASA der Hauptweg, den es radial so nicht gibt (`G_w_h`); (3) die **Laeuferscheiben sind hervorragende Konvektoren** — ihre Rueckseite ist eine frei rotierende Scheibe, fuer die es eine der bestbelegten Korrelationen ueberhaupt gibt (Cobb/Saunders, Dorfman: `Nu = 0,015·Re^0,8` turbulent, `0,36·Re^0,5` laminar, Umschlag bei Re = 2,4e5; gemessen 13 W/m²K bei 300 1/min, 128 bei 6000). Radial ist der Laeufer eingeschlossen, `build_GA` hatte deshalb gar keine Kante Laeufer→Gehaeuse. **GETEILT wird der LOESER**: `build_GA`/`solve_steady`/`solve_transient` kennen nur Leitwerte und Kapazitaeten, keine Geometrie — das ist die saubere Nahtstelle, und ein zweiter Loeser waere die Stelle, an der die beiden Wege beim naechsten Fehlerbericht auseinanderlaufen. Die zwei neuen Kanten `G_w_h`/`G_ri_h` tragen **Vorgabe 0,0**, damit der radiale Weg Ziffer fuer Ziffer derselbe bleibt (Muster `G_w_cool` der CFD-Kopplung, im Test gegen `np.array_equal` festgenagelt). Ebenso geteilt wird das **Verlustmodell**: `compute_losses`/`design_point_losses`/`cycle_loss_series` nehmen jetzt `massen_vorgabe` (Staender-/Laeufereisen, Kupfervolumen) — dieselbe Formel, andere Koerper, und `None` heisst radial wie bisher. **`ema_thermal.netz()` ist die EINE Stelle**, an der sich die beiden Topologien unterscheiden; ohne sie stuende derselbe Zweig in `run_thermal_analysis`, in `thermal_for_cycle` UND in `solve_transient_series`, und der dritte waere der, den beim naechsten Mal jemand vergisst. **Was NICHT gerechnet wird, steht an jedem Ergebnis** (`grenzen()` haengt an `warnings`): ein Netz aus Korrelationen statt eines geloesten Feldes; `H_VERGUSS` (Wickelkopf→Gehaeuse) ist eine **Annahme** und der empfindlichste Wert ueberhaupt; EIN Wicklungsknoten, also kein Verlauf ueber dem Radius — der Innenrand WIRD waermer sein als der Aussenrand (schmalerer Zahn bei gleicher Nutbreite), und das sagt dieses Netz nicht. `R_phase_mOhm` wird axial auf **None** gesetzt: `ema_wicklung` legt einen axial liegenden Leiter zugrunde, die Scheibe hat radiale Leiter und zwei Wickelkoepfe — eine falsche Zahl waere schlechter als keine (`P_Cu` haengt nicht daran, es kommt aus Stromdichte × Kupfervolumen). Gemessen am Beispiel (Ro 130, λ 0,577, 2p 16, Q 48, YASA, 100 Nm @ 3000 1/min): Wasser 45,4 °C Wicklung / 188 W, freie Luft 203,9 °C / 285 W; WLTP 23,3 km bei 13,7 kWh/100 km mit Dauer-T_Wick 44 °C und Spitze 57 °C. **Die SCHICHTUNG kommt seit dem 16.10.2026 aus `ema_axial_fdm`** (`_dicken` → `zahnlaenge`/`_jochhoehe`/`_rueckenhoehe`, `stapelhoehe` → `ema_axial_fdm.stapelhoehe`) und nicht mehr aus eigenen Vorgabezahlen. Dieses Modul fragte die Bauform nicht: ein jochloser YASA-Staender bekam 12 mm Eisen, das es nicht gibt; wo die Bauform ein Joch braucht, wird es aus dem Fluss bemessen (10,92 mm) statt gesetzt; und beidseitig genutet heisst **zwei Zahnbaender** (TORUS-NN), also doppeltes Zahneisen UND doppeltes Nutkupfer. Gemessen meldeten Feld und Masse fuer dieselbe Maschine 100,92 gegen 65,00 mm (torus_nn), 98,84 gegen 71,00 (afir), 55,92 gegen 45,00 (einseitig) — **nur YASA stimmte ueberein, die Bauform, an der entwickelt wurde**; zwei Bauhoehen sind zwei Maschinen, und die Bauhoehe traegt Wellen- und Gehaeusemasse. Danach Randband Staender→Gehaeuse 30,6 / 74,6 / 88,0 / 44,0 W/K und Gesamtmasse 25,4 / 36,4 / 30,0 / 21,7 kg (s. `BEFUNDE.md`). Test: `test_axial_thermik.py` (27 Pruefungen gegen Invarianten statt gegen festgenagelte Zahlen — darunter: Thermik und Feldmodell meinen fuer JEDE Bauform dieselbe Bauhoehe) |
| `ema_axial_vergleich.py` | **Paarvergleich fuer den SCHEIBENLAEUFER — die Entscheidungen VOR der Zeichnung.** Ein eigenes Modul, und beide Gruende sind inhaltlich: **die Achsen sind andere** (eine Scheibe hat keine Magnetanordnung, keine Taschenoeffnung, keinen V-Oeffnungswinkel, keine Wellenverbindung — dafuer `bauform`, `lambda = Ri/Ro`, `zahnform`, `rueckenblech`, `stapel`), und **der Bewerter ist ein anderer** (`ema_paarvergleich` rechnet ueber `ema_optimize._eval_geom`, also Zylinderringe mal Blechpaketlaenge). Vierzehn Achsen, Stufe 1 analytisch, 0,8 s fuer alle — und **keine eigene Physik**: jede Zahl kommt aus `ema_axial.auslegung/anzug/ruecken/bandage/zahnform/lambda_grenze`, `ema_thermal.rated_torque` und `ema_axial_thermik.masse`, die Tore sind die vorhandenen. **Das VERB bleibt dasselbe** (`cae_cli.py paarvergleich`) und verzweigt nach `ema_fluss.flussweg` — Muster `feld2d`/`ema_maschinenart.Art.feldweg`; `ema_paarvergleich` wirft weiterhin `AxialNichtVerglichen` und nennt jetzt den Weg hierher. **Fuenf Spalten sind LASTEN und keine Guete** (Anzug, Rueckenblech-Soll, Durchbiegung, Magnetkraft, Kleber): „mehr Anzug“ ist weder besser noch schlechter, sondern eine Anforderung an den Staender — sie gehen in die Spannweiten-Rangliste nicht ein. **Eine Achse, die nichts Gezaehltes bewegt, wird BENANNT** (dieselbe Regel wie `ema_paramstudy.wirkungslos_grund`): eine Tabelle mit sechs gleichen Zeilen sieht nach einem Rechenfehler aus und ist meistens keiner — und wo doch, soll es auffallen. Beim ersten Lauf waren es drei Achsen, und **zwei davon zu Unrecht**: der Magnetwerkstoff wirkt ueber die Modul-Globalen `ema_analysis.Br_NdFeB`/`MU_R_MAG` (Muster `run_pipeline`, viermal dasselbe `B_gap` von N35 bis Ferrit, jetzt 0,9573 gegen 0,3319 T), und die Blechsorte ueber ein `b_sat_t`, das niemand uebergab (`zahnform` fiel auf seine Modulvorgabe 1,70 T zurueck — die Achse wirkt aber AUSSCHLIESSLICH ueber diese Zahl). Die dritte, die Nutzahl, ist nur **bedingt** flach, weshalb ihr Grund eine Funktion des Payloads ist: mit abgeleiteter Nutbreite kuerzt sich die Teilung heraus (`B_zahn = B_gap/((1-swr)*k_fe)`), mit einem Millimetermass bewegt sie den Zahn von 1,211 auf 1,653 T. Dafuer musste `_spannweite` Spannen von 0,0 % **weglassen** — eingetragen war das Dict nie leer und die Erkennung blind. **Zwei Luecken der TABELLEN stehen als Notiz unter ihrer Achse statt erfunden zu werden:** `MAGNETS` fuehrt weder Dichte noch Preis je Sorte und `PREISE_EUR_KG["magnet"]` ist EIN Betrag fuer alle (Ferrit kommt genauso schwer und teuer heraus wie NdFeB — und gerade der Preis ist sein Grund), `LAMINATES` fuehrt keine Dichte. Auf dieser Stufe bekommen alle vier Bauformen **dasselbe B_gap** (Arbeitsgerade); im Feld trennen sie sich (YASA 1,1234 · TORUS-NN 0,9733 · AFIR 1,1105 · einseitig 1,1011 T), und das sagt `axial --stufe feld`. Test: `test_axial_vergleich.py` (27 Pruefungen ohne Loeser, gegen Invarianten: jede Achse bewegt das, wofuer es sie gibt, die Globalen stehen danach wieder, und „keine Option baubar“ heisst NICHT „bewegt nichts“) |
| `ema_mobil.py` / `ema_mobil.html` / `mobil/` | **Handy-Pfad** (Routen `/m…`): Maße → Halbpol zeichnen → vier Betriebspunkte mit dem 2D-FDM-Löser, als installierbare Web-App (PWA). Token-geschützt (einzige Routengruppe), QR-Code beim Serverstart. `rechne_punkte` streamt NDJSON (erste Kachel nach ~3 s statt ~12 s), reicht `out_px` durch (gegen den 1000-px-Boden von `render_preview_frame`) und rechnet EINEN `B_gap`-Vorlauf für alle Punkte. `legs_aus_halbpol` ist die Python-Zwillingsfassung der JS-Umrechnung in der Seite — `test_mobil.py` hält beide über `node` bitgleich. `basis_geom()` füllt die dünne Client-Geometrie aus `ema_text2ema.SCHEMA` auf (sonst `KeyError: 'magThick'`). Details + die vier gemessenen Entwurfsentscheidungen im Abschnitt „Handy-Pfad" |
| `ema_magnetlast.py` | **Die Fliehkraft der MAGNETE — die Last, die der Struktur-FEM gefehlt hat.** `waende()` zerlegt sie je Magnet exakt in die zwei Taschenwaende, an denen er anliegt (Vektorsumme = Fliehkraft), `knotenlasten()` legt sie als Knotenkraefte auf die Wandknoten, `stegspannung()` gibt den analytischen Richtwert dazu, `grenzen()` sagt, was die Rechnung NICHT ist. `KERN` ist der Quelltext der Knotenauswahl — per `exec` geladen UND woertlich im FreeCAD-Skript, also EINE Quelle statt zweier Abschriften. `dichte()` liest die Magnetdichte je Sorte aus `MAGNETS` (sie stand vorher an zwei Stellen als Literal und in der Tabelle gar nicht). Details im Abschnitt „Die Fliehkraft der MAGNETE"; Befund in `BEFUNDE.md` |
| `ema_kontakt.py` | **Mehrkoerper-Rotor: Eisen UND Magnete, gekoppelt ueber kleine Anlageflaechen** (`struct_solver="kontakt"`). `anlagen()` legt sie fest (reine Zahlen, ohne gmsh pruefbar), `baue()` vernetzt beide Koerper **getrennt** (nicht fragmentiert — sonst waere es eine Verklebung), `schreibe_inp()` schreibt `*CONTACT PAIR` samt Reibung, `kennzahlen()` wertet je Koerper aus und beurteilt den Magneten an der groessten **Hauptzugspannung** statt an von Mises (er ist sproede), `linearitaetsprobe()` misst nach, ob die rpm²-Skalierung der Kette hier ueberhaupt gilt, `grenzen()` sagt, was der Lauf NICHT ist. Details im Abschnitt „Mehrkoerper"; Befund in `BEFUNDE.md` |
| `ema_struktbild.py` | **Die FEM-Ergebnisse als SCHNITT durch das Netz statt als Punktwolke.** `schnittpolygone()` schneidet das Tetraedernetz bei halber Paketlaenge (Kantenschnittpunkte je Tetraeder, Feldwert entlang der Kante interpoliert), `feldbild()` zeichnet daraus Spannung / Sicherheit / Verformung, `lastbild()` den Querschnitt mit den belasteten Taschenwaenden und ihren Kraftpfeilen. Es rechnet NICHTS — es bekommt Knoten, Elemente und Werte und sagt, WO sie sitzen. Details im Abschnitt „Die FE-Darstellung" |
| `ema_deck.py` | **Eigener Rechensatz ohne FreeCAD.** Gmsh-Python-API vernetzt Polsektor oder Vollrotor aus `ema_topology.magnet_legs`; schreibt den CalculiX-Satz selbst (zyklische Symmetrie als `*EQUATION`, `*DLOAD CENTRIF`, `*EL PRINT` für den Vergleich, Materialstufen je relativer Dichte), fährt `ccx` ohne Unterprozess und wertet `.dat`/`.frd` aus. `zentrifugal_lasten` integriert die Volumenkraft isoparametrisch mit echter Jacobi-Determinante — für Z88, das keine Rotationslast kennt. Details im Modulkopf und im Abschnitt „Eigener Rechensatz" |
| `ema_z88.py` | **Z88Aurora V5 im Stapelbetrieb** (`/opt/z88aurora`, kein GUI, kein `z88inp`). Schreibt `Z88I1/I2/I5/MAT/ELP/INT/MAN.TXT` + `z88.dyn`, fährt `z88r -t` dann `-c` (der Prüflauf schreibt `Z88R.DYN`), liest `Z88O2/O3/O4`. `spannungen_je_element` bringt die Spalten auf die Reihenfolge der CalculiX-`.dat` — die eine Stelle, an der sich die beiden Löser vertauschen ließen. Drei nirgends dokumentierte Formate sind im Modulkopf festgehalten |
| `ema_aster.py` | **Code Aster 17.4.0 als DRITTER Löser auf demselben Netz** — aus einem ausgepackten Salome-Meca-SIF-Abbild unter `~/aster-build` (`CAE_ASTER_HEIM`), dessen `env_aster.sh` `LD_LIBRARY_PATH`/`PYTHONPATH`/`ASTER_*` setzt. **Aster 17 läuft als BIBLIOTHEK** (`import code_aster`, `code_aster.Commands`), nicht über `as_run` und nicht über eine `.export` — es gibt in diesem Abbild kein `as_run`. `loese` fährt deshalb `bash -lc 'source env_aster.sh; exec "$ASTER_PYTHON" rechnung.py'` in einem Arbeitsverzeichnis; `_aster_python()` liest den Interpreterpfad AUS dem env-Skript statt ihn nachzubauen, sonst laufen die beiden beim nächsten Abbild auseinander. Geschrieben wird Asters **eigenes** `.mail`-Format (`FORMAT='ASTER'`, `UNITE=20`) und nicht MED — `medcoupling` gibt es im System-Python nicht. Knoten heißen `N<i>`, Elemente `M<i>`, **die Nummern bleiben die des `Netz`**, sonst ließe sich ein Befund zwischen den drei Lösern nicht zuordnen. **Drei gemessene Fallen:** (1) **Aster dualisiert Dirichlet-Randbedingungen mit Lagrange-Multiplikatoren**, und die stehen im selben Vektor wie die Verschiebungen — ein `getValues().reshape(-1,3)` lieferte gemessen eine „Verschiebung" von **1397 mm**, während die Spannungen mit 157,6 MPa völlig plausibel waren; das war eine Reaktionskraft. Gelesen wird über `toSimpleFieldOnNodes()` samt Gültigkeitsmaske, und bei einer Fassungsabweichung bleibt das Feld LEER statt halb gefüllt. (2) Die **Dichte geht in t/mm³** hinein (`density/1e12`) — mit kg/m³ rechnet Aster klaglos weiter. (3) Ein **vorgegebener Arbeitsordner muss nicht existieren**; `loese` legt ihn an und räumt ihn ausdrücklich NICHT weg, weil bei einem Fehlschlag die `.mess` die einzige Spur ist. Der **Sektorlauf bleibt CalculiX** (`NUR_VOLLROTOR` statt einer Näherung). `kennzahlen_aus_lauf` delegiert an `ema_deck.kennzahlen` — eine zweite Auswertung wäre die Stelle, an der drei Löser drei Zahlen liefern, ohne dass der Löser schuld wäre. Test: `test_aster.py` (ohne Aster; `--echt` rechnet zusätzlich gegen CalculiX) |
| `ema_topopt.py` | **Topologieoptimierung**: SKO (Vorgabe) + SIMP/OC auf dem Polsektor. Steuert eine relative Dichte, aus der E **und** Masse folgen; Sperrbereiche für Wellensitz/Rand/Taschensaum; Kegelfilter gegen Schachbrettmuster; `ableseempfehlung()` rechnet das Dichtefeld auf die parametrischen Rotorgrößen zurück. Ergebnis ist ein Dichtefeld, **kein Bauteil** |
| `test_deck.py` / `test_topopt.py` | Netz gegen `occ.getMass`, Quadratur gegen die geschlossene Form am taschenfreien Ring, Gmsh-Tet10-Knotenreihenfolge gegen die echten Koordinaten, Vernetzung aus einem **Nebenthread** (der Flask-Fall), beide Löser auf einem Netz, Dichtekopplung, SKO-Konvergenz |
| `ema_paarvergleich.py` | **Paarvergleich der Gestaltungsentscheidungen — die Stufe VOR der Geometrie.** Acht Achsen (Magnetanordnung, Leiter je Nut, Magnet-/Blech-/Leiterwerkstoff, Kühlung, Durchmesser, Länge), je Achse jede Option gegen jede, rein analytisch (0,4 s für alle acht). Zwei Ausgaben: die **Paare** (welche Kennzahl spricht für welche Seite, welche bewegt sich gar nicht) und die **Spannweite je Achse** — letztere sagt, welche Entscheidung zuerst ansteht. **Bewusst ohne Gesamtnote**: eine Gewichtung über Kt, Kosten und Masse ist eine Zielentscheidung, und `screen --ziel` macht sie bereits offen. Drei Stellen, an denen es schiefgehen konnte und die deshalb Tests haben: (1) der Magnetwerkstoff wirkt nur über die **Modul-Globalen** `ema_analysis.Br_NdFeB`/`MU_R_MAG` (wie in `run_pipeline`) — ohne das Umsetzen wäre die ganze Achse still wirkungslos, und eine Tabelle mit überall gleichem Kt sieht nach einem Befund aus; sie werden im `finally` zurückgesetzt. (2) Verluste über **`ema_thermal.design_point_losses`**, NICHT `compute_losses(iq, id_)`: dessen Kupferanker ist Stromdichte × Kupfervolumen und damit windungszahl-unabhängig — mit den rohen dq-Strömen behauptete die Hairpin-Achse das **28-Fache** an Verlusten zwischen 2 und 12 Leitern je Nut, weil `compute_performance` auf EINE Windung je Nut normiert, während `R_phase` quadratisch mit der Leiterzahl wächst. (3) Alle Optionen laufen auf **einem gemeinsamen Betriebspunkt** (`load_nm` @ `rpm`); jede an ihrem eigenen Dauermoment zu rechnen wäre kein Vergleich. Der Durchmesser skaliert geometrisch ähnlich — **außer dem Luftspalt**, der fertigungsbedingt stehen bleibt. Seit dem Nachtrag **elf** Achsen: dazu `wellenverbindung` (über `connection_assessment` — Querpressverband/Keilwelle/Polygon, gemessen 1725 / 19440 / 19990 Nm übertragbar), `verschraubung` (keine/M4…M12) und `flussbarrieren` (aus/q/d/q+d). Bei den letzten beiden bewegt sich analytisch **nur** die Masse (weggenommenes Eisen, über `massen_und_kosten`) — entscheidend ist statt dessen der **Platz im Blech** aus `zusatzteile_check`, und weil das keine Zahl ist, zählt er als eigener Posten in der Paarbilanz. Ohne das läse sich ein Paar, bei dem eine Seite in die Magnettasche schneidet, als „0:1 für rechts, weil 0,3 kg leichter". Am Projekt `20260827_170019_Alpenpass` gemessen schneiden die q-Achsen-Barrieren dort tatsächlich um 0,23 mm in die Tasche. **Flussbarrieren bewegen Kt hier nicht** — ihre magnetische Wirkung kennt erst der Feldlauf, `_analytical_Bgap` weiß von ihnen nichts. **Seit der Recherche zu den V-Anordnungen dreizehn Achsen** — dazu `v_oeffnung` (V-Öffnungswinkel) und `wellendurchmesser` (Welle allein, Rotor und Stator bleiben stehen) — und, wichtiger, eine **gezählte Kennzahl mehr**: `I_s_A`. Grund: `compute_performance` gibt `Kt = 1.5·p·psi_pm` heraus, also **reines Magnetmoment**, während sich V, asym. V, U, Delta, Doppel-V und PMa-SynRM gerade im **Reluktanzmoment** unterscheiden — über Kt verglichen kam die reluktanzgetriebene Form als die schwächste heraus. `I_s_A` ist der Strangstrom für den gemeinsamen Betriebspunkt (MTPA über `estimate_dq_currents`, also **mit** Reluktanzmoment), klein ist besser; daneben `xi_LqLd` und `T_rel_pct` als ungezählte Einordnung. An der Beispielmaschine kehrt das die Reihenfolge um: PMa-SynRM hat das kleinste Kt (0,021) UND den kleinsten Strom (525 A), SPM das größte Kt (0,061) und läuft ins Umrichter-Limit; Doppel-V 644 A und Delta 656 A liegen klar unter dem einfachen V (798 A). **Am Umrichter-Limit ist `I_s` kein Messwert**, sondern ein Anschlag (die Option erreicht das Moment nicht, zwei gedeckelte Optionen sehen gleich aus) — solche Zeilen tragen eine eigene ⚠-Warnung. Jede Option wird zusätzlich gegen die **Bauverhältnisse** von sieben abgerufenen Maschinen gehalten (`ema_referenz.BAUBAND`); das ist **kein Tor**, und was schon für die Grundgeometrie gilt, steht einmal am Kopf statt unter jeder Zeile. **Seit dem 19.09.2026 zwei Achsen mehr**, und beide gehoeren zu Entscheidungen, die vorher gar nicht waehlbar waren: `polbefestigung` (Schwalbenschwanz gegen Bolzen — gemessen 1:0 fuer den Schwalbenschwanz, weil die Vorgabe-Verschraubung bei 12.000 1/min mit SF 0,44 nicht haelt; gezaehlt wird das ueber `zusatz_ok` wie der Platz im Blech, denn „haelt" ist keine Zahl und trotzdem die Entscheidung) und `daempferkaefig`. Die zweite ist der Lehrfall fuer eine ehrliche Bilanz: der Daempfer kostet Masse und Kosten und BRINGT in dieser Tabelle nichts, weil asynchroner Anlauf und Pendeldaempfung einen zeitabhaengigen Lauf brauchen — „2:0 fuer ohne Daempfer" ist also ein Urteil ueber das Gezaehlte und nicht ueber den Daempfer. Genau das steht seither als ⓘ unter der Option (neues Feld `notiz`), statt die Bilanz allein sprechen zu lassen. CLI: `cae_cli.py paarvergleich [--achsen …] [--referenz]` |
| `cae_cli.py aufgabe` (`PFLICHTPUNKTE`) | **Der Schritt VOR der Recherche.** Ins Netz zu gehen ist billig, aber ungezielt: wer nicht weiss, welche Angabe fehlt, sucht nach dem, was er ohnehin hat. Das Verb stellt drei Dinge nebeneinander — die zehn Punkte, die vor einem Lauf feststehen muessen (Einsatz, Betriebspunkt, Lastfall, Bauraum, Kuehlung, Umgebung, Werkstoffe, Anordnung, Stromrichter, Sicherheit); den **eigenen Bestand** (abgelegte Fahrzyklen, gemessene Regeln/Erfahrungen, gerechnete Laeufe, `ema_rag`-Treffer zur Aufgabe); und was **offen** bleibt. Vier Zustaende, die Verschiedenes bedeuten: `ABLEITBAR` (Schema/`paarvergleich` entscheiden — nicht fragen), `PRUEFEN` (es gibt schon etwas Passendes), `OFFEN` (fehlt — **was nur der Auftraggeber weiss, wird GEFRAGT, nicht recherchiert**), `FEST` (Annahme der Toolchain, nur nennbar). Unter `FEST` steht der Befund aus dem Fahrrad-Fall: **Zwischenkreis 800 V und Strangstromgrenze 800 A sind Modulkonstanten** (`ema_analysis.INVERTER_*`), nicht im Payload und nicht einstellbar — fuer ein 48-V-System falsch, und die Peak-Zahlen (563 Nm / 29,5 kW) gehoeren deshalb nicht unkommentiert in einen Bericht. Jede oertliche Quelle wird einzeln abgefragt, damit ein fehlendes Teilstueck (kein Ollama, keine Datenbank) den Rest nicht mitnimmt. Test: `test_zyklen.py` |
| `ema_zyklen.py` | **Fahrzyklen: nachsehen, was es gibt — und Eigenes behalten.** Der Payload kannte den Fahrzyklus gar nicht: weder `--frisch` noch `/param_schema` trugen `cycle`/`vehicle`, also fiel jeder Lauf auf die Pipeline-Vorgabe `cycle="wltp3"` zurueck — und `wltp3` zieht **zusaetzlich** die Autobahn-Volllastfahrt nach sich, gerechnet am **1600-kg-Pkw** (Uebersetzung 9,5, Rad 0,32 m). Ein Fahrrad-Nabenmotor (140 kg, 27 Nm, 210 1/min) wurde so ueber 23 km WLTP und 220 km/h Autobahn gerechnet und meldete 210 °C Magnettemperatur; abwaehlen liess es sich **nicht** — `--set cycle=off` wurde abgewiesen, weil der Schluessel im Grundpayload fehlte. Jetzt: `frischer_payload` traegt `cycle="off"` + das ganze `vehicle`-Dict, `EINGEBAUT` nennt zu jedem mitgelieferten Zyklus **fuer welches Fahrzeug** er gedacht ist (Kennzahlen gerechnet, nicht abgeschrieben), `aus_phasen("ziel_kmh:dauer_s,…")` baut einen eigenen als 1-Hz-CSV, und `speichern`/`liste`/`holen` legen ihn in der **gemeinsamen** Rechnungsdatenbank ab (Tabelle `fahrzyklen`, additiv ueber `CREATE TABLE IF NOT EXISTS`) — nicht im Projekt: ein selbst gebauter Zyklus soll bei der naechsten Auslegung schon dastehen, und zwei Auslegungen fuer denselben Einsatz sollen ueber DENSELBEN Zyklus gerechnet sein. `anwenden(payload, name)` setzt **Zyklus UND Fahrzeug** — ein eigener Zyklus am Pkw-Fahrzeugmodell ergaebe wieder die Momente eines Autos. `_weg_km` rechnet die Trapezregel von Hand: die NumPy-Funktion heisst je nach Fassung `trapz` oder `trapezoid`, und die CLI laeuft mit dem System-Python. CLI: `cae_cli.py zyklus liste\|zeigen\|anlegen\|loeschen` + `run analyse --zyklus <name>`; `run analyse` schreibt den Lastfall **vor** dem Start in einer Zeile hin (`_lastfall_zeile`). Test: `test_zyklen.py` |
| `ema_sicherheit.py` | **Sicherheitskriterien eines gerechneten Laufs, deterministisch und an EINER Stelle.** Die Pipeline meldet ihre Grenzwertverletzungen im Protokoll, haelt aber nichts an und schreibt „✅ Analyse abgeschlossen" darunter; die Werte liegen verstreut (`summary`, `drivecycle*.thermal`, `structural_basis`). `pruefen(results, meta)` prueft Festigkeit (SF ≥ 1,5; < 1,0 = Versagen), Drehzahlreserve, Magnet- und Wicklungstemperatur **ueber alle gerechneten Zyklen** (nicht nur am Auslegungspunkt — dort standen 46 °C, im Zyklus 210 °C), Entmagnetisierung und **ob ueberhaupt ein Fahrprofil im Payload stand**. Zwei Dinge sind bewusst anders als in der frueheren verstreuten Logik: die **Magnetgrenze kommt aus der Werkstofftabelle** (`MAGNETS[...]["T_op_max"]` — N35: **80 °C**, Ferrit: 250 °C), wo `ema_report._variant_verdict` feste 150 °C prueft(e) und einen 118-°C-Lauf als „einsetzbar" durchliess, waehrend das Laufprotokoll daneben „irreversible Entmagnetisierung" schrieb; und **`safety_factor_fem = null` ist ein eigener Befund** („nicht gerechnet"), kein bestandenes Kriterium. `beurteile(row)` ist der geteilte Kern — `_variant_verdict` reicht daran durch, damit Bericht und Werkzeug nicht zwei Urteile faellen. **Und die Drehzahl, die der Zyklus WIRKLICH verlangt** (`zyklusdrehzahl`, seit 15.09.2026): das Kriterium `drehzahl` vergleicht `max_safe_rpm` mit der vom Menschen eingetragenen `rpm_to` — was ein Fahrzyklus fordert, stand dort nie. Gemessen lief ein WLTP mit `rpm_max = 49.958` gegen eine FEM-Grenze von 17.018 (Faktor 2,94), und die Zyklusauswertung sagte nichts, weil sie nur das **Moment** prüfte. Bei einer Fahrt ist die Übersetzung der Hebel (`rpm_motor = v/(2·pi·r_rad)·i`), also nennt die Meldung die noch zulässige Übersetzung. CLI: `cae_cli.py sicherheit --from-project <pid>` (Exit 0 bestanden, 1 verletzt — Muster `rotor-check`). Test: `test_zyklen.py` |
| Erstauslegung: Steg 1,3 mm, Magnete ungeschmaelert (`ema_topology.BRIDGE_MM`, `cae_cli.frischer_payload`) | **Die neuen Entwuerfe hatten 2,6 mm duenne Magnete — und der Grund war nicht die Physik, sondern ein Erst-Treffer-Abbruch.** `frischer_payload` machte den Stegabstand in 0,5-mm-Schritten auf, bis `einpassen` „ok“ meldete, und nahm den **ersten** Treffer. `einpassen` liefert aber zu JEDEM `magDist` das groesstmoegliche `s_koerper`, und dieser Massstab greift auf `magWidth` UND `magThick` zugleich. Gemessen (V, p=3, magAngle 120, Rotor-Ø 188,6): magDist 2,5 → s=0,44 (Dicke **2,6 mm**); 3,0 → 0,60; 3,5 → 0,77; **4,0 → 1,00 (Dicke 6,0 mm)**. Der erste Treffer nahm also 56 % der Magnetdicke weg, obwohl ein halber Millimeter mehr Stegabstand den Magneten ganz gelassen haette — und eine duenne Tasche kostet doppelt: ueber die Arbeitsgerade `h_m/(h_m+µ_r·k_c·g)` faellt B_gap, und die Entmagnetisierungsreserve faellt mit. Der Lauf sucht jetzt das **beste** `magDist`, nicht das erste. Dazu die Wand zur Magnettasche: `BRIDGE_MM` **2,0 → 1,3 mm** (Erstauslegung, ausdruecklich zum Optimieren) — gemessen ruecken die Taschen damit von 2,00 auf 1,30 mm an den Rand, der Magnet wird von 23,56 auf 24,72 mm laenger und B_gap steigt von 0,351 auf 0,369 T. **Der Preis steht daneben:** ein duennerer Steg traegt die Fliehkraft schlechter — geprueft wird das in `rotor_stress_check` und der Struktur-FEM, nicht hier. `magDist` ist in `ema_text2ema.SCHEMA` und in `ema.html` (GEOM **und** Schieberegler) von 2 auf 4 mm gezogen, damit alle drei Quellen dieselbe Erstauslegung zeigen. Der JS-Spiegel `BRIDGE` in `ema.html` traegt die 1,3 mit — `test_topology.py` nagelt beide gegeneinander fest. **Der Kaefiglaeufer bekommt eine EIGENE Groesse** (`ema_asm.KAEFIG_STEG_MM` = 2,0): dort haelt der Steg keinen ruhenden Magneten, sondern einen 250-mm²-Alustab ueber die volle Paketlaenge — bei 1,3 mm faellt sein Sicherheitsfaktor bei 12.000 1/min von 2,9 auf 1,23. Eine Entscheidung ueber die Magnettasche darf nicht stillschweigend auf den Kaefig durchschlagen. Tests: `test_topology.py`, `test_rotorcheck.py`, `test_paarvergleich.py`, `test_maschinenart.py` |
| `ema_maschinenart.py` | **Maschinenart als ausgesprochener Begriff — und als Tor.** **„Traegt die Stufe" und „geht DIESEN Weg" sind zwei Fragen** (seit 18.09.2026 sauber getrennt; **seit dem 20.09.2026 gilt dasselbe fuer SynRM und EESM** — beide tragen `feld`, aber ueber `feldweg="elmer2d_stat"`, also `cae_cli.py feld2d` mit `ema_em2d_stat`, nicht ueber die 2-D-FDM der Pipeline. Der Satz, der bei der EESM lange danebenstand — die FDM koenne eine Gleichstrom-Erregerwicklung so wenig darstellen wie einen Kaefig —, war in seiner ersten Haelfte falsch: eine eingepraegte GLEICHdurchflutung ist magnetostatisch exakt darstellbar, das ist gerade der Fall, den ein magnetostatischer Loeser kann. Nicht darstellbar bleibt, was ZEITabhaengig ist — Kaefig und kommutierter Anker, weshalb die GSM weiter `feldweg="keiner"` traegt. Die FDM scheidet aus einem anderen Grund aus: sie eicht ihre Amplitude auf `_analytical_Bgap`, und die kennt weder Salienz noch Erregerstrom): die ASM traegt `analytisch`, `feld`, `cad` und `em3d` — aber Feld und 3-D laufen ueber `feld2d`/`feld3d` (Elmer, harmonisch) und nicht ueber die magnetostatische Kette der Pipeline, die sie dort weiterhin abweist. `server._art_optionen` hatte die beiden vermischt: der Hinweis auf den Feldweg stand im Zweig „nicht alle Stufen getragen" und waere mit dem CAD genau fuer die eine Art verschwunden, die ihn braucht. Er haengt jetzt am Weg, nicht an der Vollstaendigkeit. Das Werkzeug ist als PSM mit Hairpins gewachsen, und diese Annahme steht nirgends als Schalter, sondern verteilt in sechs Modulen: `_analytical_Bgap` rechnet aus `Br_NdFeB`/`magThick`, `compute_performance` gibt `Kt = 1.5*p*psi_pm` (reines Magnetmoment), `estimate_dq_currents` teilt durch dieses Kt, `estimate_saliency` legt die Magnetdicke in den d-Pfad, `ema_rotorcheck` prueft Magnettaschen, `ema_referenz` fuehrt Baender je **Magnet**anordnung. Wer dort eine Asynchronmaschine hineinreicht, bekaeme **keine Fehlermeldung, sondern PSM-Zahlen unter fremdem Namen** — derselbe stille Fehler wie WLTP an einem Fahrrad. `ARTEN` fuehrt `pmsm` (Vorgabe) · `asm` · `synrm` · `eesm` mit Erregungsart, Magnet-/Laeuferwicklung/Schlupf-Merkmalen und — der eigentliche Punkt — **welche der vier Stufen (`analytisch`/`feld`/`cad`/`em3d`) die Art heute wirklich traegt**. `pruefe_stufe(code, stufe)` wirft `ArtNichtUnterstuetzt` mit einem Text, der sagt, **was statt dessen geht**; `gilt(code, kennzahl)`/`filtern` trennen „null“ von „nicht anwendbar“ (Magnetmasse 0 kg ist eine Aussage; ein Kurzschlussstrom von 0 A liesse sich als „gemessen und unbedenklich“ lesen). Der Schluessel sitzt in **`geom.machineType`**, weil die analytischen Funktionen nur `geom` bekommen. Die Auswahlliste in `ema_text2ema.SCHEMA` kommt aus diesem Modul (keine zweite handgepflegte Menge). **Und sie hat seit dem 18.09.2026 ein Bedienelement** (Abschnitt „Maschinenart“ im Geometrie-Reiter, VOR der Magnet-Topologie, weil sie die Entscheidung davor ist): `machineType` stand bis dahin nur im Schema und war ueber Parameter-Tabelle und `cae_cli --set` erreichbar — `ema.html` kannte den Schluessel **ueberhaupt nicht** (gemessen null Treffer), `buildPayload` schickte ihn nicht mit, und der Browser rechnete damit **immer eine PSM**, auch nachdem ASM, EESM und GSM zeichenbar geworden sind. Die Auswahl wird aus `/param_schema` geladen und nicht im HTML abgeschrieben (dort steht genau der Vorgabe-Eintrag, bis der Server antwortet); ihre Beschriftung nennt gleich, **wie weit eine Art getragen ist**, damit die Liste nicht zu einer Wahl einlaedt, die der Lauf danach abweist. Bei einer Art ohne Magnete wird die Magnet-Topologie ausgeblendet — ein Regler, der nichts bewegt, liest sich wie einer, der nicht wirkt. Tore: `ema_pipeline._gate_maschinenart` (vor Feld **und** vor CAD) und `ema_screen.screene`. CLI: `cae_cli.py maschinenart [code]`. Test: `test_maschinenart.py` |
| `ema_asm.py` | **Asynchronmaschine, analytisch UND gezeichnet — zwei Laeuferbauformen.** `rotorType` entscheidet: `kaefig` (Vorgabe) oder `schleifring`. Die beiden unterscheiden sich nicht im Stator, sondern darin, was in den Laeufernuten liegt und ob man von aussen drankommt — und deshalb auch in der **Nutzahlregel**: der Kaefig braucht ausdruecklich Unsymmetrie zum Stator (`stabzahl`), die Drehstromwicklung zuerst Symmetrie in sich (`laeufernuten`: `n % 3 == 0`, ganzes `q` bevorzugt aber nicht erzwungen — Bruchlochwicklungen werden gebaut, und ein nicht ganzzahlig treffbares `q` waere sonst ein Nein ohne physikalischen Grund). `laeuferwicklung` bemisst die Nut aus dem **Strom**, nicht aus dem Platz — genau der Fehler, den `kaefig` schon einmal gemacht hat (dort fuellte der Stab den Laeuferraum bis zum Deckel und kam auf 1,14 A/mm² statt 4–8; der Widerstand lag um Faktor 5 daneben und mit ihm der Schlupf). Die Nutformel wird dabei **nicht** neu geschrieben: `ema_wicklung.nutgeometrie` bekommt eine **Schattengeometrie** mit den Zahlen des Laeufers. `anlasswiderstand` ist der ganze Zweck der Bauform, und der Punkt daran ist, **wo die Waerme bleibt**: der Zusatzwiderstand steht ausserhalb der Maschine, zaehlt also in den Schlupf (der IST der Anteil der Luftspaltleistung, der im Laeuferkreis verheizt wird — Definition, keine Naeherung), belastet die Laeuferwicklung aber NICHT; `betriebspunkt` fuehrt beide Anteile getrennt (gemessen: doppelter Laeuferwiderstand → doppelter Schlupf, Verlust IN der Maschine unveraendert). `schleifringe` gibt drei Ringe samt Buerstenflaeche aus der Stromdichte am Kontakt und prueft die **Umfangsgeschwindigkeit** (`V_RING_MAX_MPS`=45) — der eigentliche Deckel dieser Bauform. `schraegung_nutteilungen`/`schraegung_grad` in LAEUFERnutteilungen (Grad sagen ohne die Nutzahl nichts), `-1` = automatisch nach Bauform (Kaefig 1,0, Schleifring 0), `0` = ausdruecklich ohne — der Unterschied ist noetig, weil der frische Payload den Schluessel ohnehin immer traegt. Test: `test_laeufer_cad.py`. **Der analytische Kern (Stufe A der Verallgemeinerung):** Kein zweites Momentgesetz: die ASM speist **dieselbe** `compute_performance` mit dem Feld, das ihr Magnetisierungsstrom erzeugt (`B_m` = `geom.bZielT`, Vorgabe 0,80 T, gedeckelt durch die Zahnsaettigung) — nur so haben `Kt`, `I_s`, `P_verlust` und `T_dauer` dieselbe Bedeutung wie bei der PSM, und nur so ist die Achse `maschinenart` ein Vergleich. Der Unterschied steht dort, wo er hingehoert: `I_s = hypot(i_mag, i_q)` (die ASM traegt den Magnetisierungsstrom **dauernd** mit) und `P_kaefig = s·T·ω_syn` im **Laeufer**, der thermisch schlechtesten Stelle. **Die Normierungsbruecke `k_norm = π·k_w·N_ph/p²`** ist der heikle Punkt und deshalb ausfuehrlich belegt: `compute_performance` gibt eine **normierte** Flussverkettung heraus (`psi_pm = p·(2/π)·B·R·L`, „1 turn per slot“), waehrend `_analytical_Barm` und die `Ld`-Formel in `estimate_dq_currents` mit der **physikalischen** Durchflutung rechnen. Wer `i_mag` physikalisch ausrechnet und ungerechnet neben `i_q = T/Kt_haus` stellt, vergleicht zwei verschiedene Amperes und laesst den Magnetisierungsanteil um genau diesen Faktor zu klein aussehen. Die Rechtfertigung der Bruecke ist eine **Erhaltung**, kein Argument: `1.5·p·psi·i` ist unter ihr invariant — `test_maschinenart.py` rechnet das nach. `i_mag` selbst ist die **Umkehrung von `_analytical_Barm`**, also derselben Funktion, an der auch das FDM-Statorfeld geeicht ist, keine zweite eigene Formel. Weiter: `stabzahl` (Auswahlregel — nie gleich der Statornutzahl, nicht um 0/p/2p/3p daneben, kein Vielfaches der Polzahl), `kaefig` (Nutraum zwischen Steg und Joch, Jochhoehe aus dem Fluss je Pol, Nuttiefe gedeckelt auf Tiefe/Breite ≤ 3 — darueber bestimmt die **Stromverdraengung** den Widerstand, und die ist hier nicht gerechnet), `verluste` (Statorkupfer × `(I_s/i_q)²`, kein Magnetwirbelstrom, dafuer der Kaefig), `dauermoment` (Abschlag aus derselben Stromdichtegrenze: thermisch zulaessig ist `I_s,max`, momentbildend nur `√(I_s,max²−i_mag²)`), `massen_und_kosten` (keine Magnete, dafuer Kaefig; `PREISE_EUR_KG["alu"]`) und `steg_check` (Steg ueber der Kaefignut als **beidseitig eingespannter Balken**; der Zahn haengt nicht daran, er sitzt am Joch — die Bohrungs-Ringspannung prueft weiterhin `rotor_stress_check`). **Kein Feldlauf:** die 2-D-FDM ist reell, linear und magnetostatisch (kein σ, kein ∂A/∂t) und kann einen Kaefiglaeufer grundsaetzlich nicht abbilden; die ASM-Feldstufe braucht Elmers `MagnetoDynamics2DHarmonic` (auf dieser Maschine vorhanden, nachgemessen) und ist noch nicht gebaut. Test: `test_maschinenart.py` |
| `ema_eesm_cad.py` | **Der Schenkelpollaeufer der EESM — als reine Zahlen, in Millimetern.** Er entsteht hier und nicht in `ema_freecad`, weil der Zeichner Python-TEXT fuer einen fremden Prozess schreibt: staende die Geometrie nur dort, gaebe es sie genau einmal (im erzeugten Skript) und weder `render_cross_section` noch ein Test kaemen an sie heran — derselbe Fall, der bei den Wickelkopf-Radien schon einmal eintrat (`ema_wicklung.hairpin_radien`). `koerper(geom, axial_mm)` liest `ema_eesm.polgeometrie`/`erregung`, also den **Magnetkreis, der die Maschine rechnet**, und leitet daraus vier Teile ab: Polschuh (Kreisbogensegment am Rand, Breite aus der Polbedeckung), Polkern (Rechteck darunter, SCHMALER — der Ueberstand ist der Platz, auf dem die Spule sitzt), Erregerspule (zwei Querschnitte links und rechts, Dicke aus dem **Kupferquerschnitt** der Stromdichte statt aus dem verfuegbaren Platz — dieselbe Entscheidung wie bei der ASM-Laeuferwicklung und aus demselben Grund: eine Wicklung, die das Fenster fuellt, kam gemessen auf 0,7 A/mm² und 15,7 kg Kupfer) und Joch. Die Kernbreite wird am KERNradius gemessen und die Polbedeckung am Rand — ohne die Umrechnung waere der Kern bei kleinem Laeufer breiter als die Teilung, die ihm dort zusteht. `passt` prueft Kern + Spule gegen die Polteilung samt Luft zum Nachbarpol; `ungeprueft` sagt ausdruecklich, dass die **Polbefestigung** (Schwalbenschwanz/Bolzen) und die Fliehkraft am Polfuss NICHT gerechnet sind — Schweigen liesse sich als „geprueft" lesen. `zeichenmasse` gibt nur Zahlen heraus: ein Urteil als JSON-`true`/`null` waere im erzeugten **Python**-Skript ein NameError (gemessen genau daran gescheitert). Der Zeichner verschmilzt Joch und Pole mit `POL_UEBERLAPP_MM` Ueberlappung statt auf Stoss — OCCs `fuse` macht aus zwei sich nur beruehrenden Koerpern einen Verbund aus MEHREREN Solids, und gemessen kam der Laeufer so als 7 getrennte Koerper heraus, die die Struktur-FEM als zerfallenen Laeufer vernetzt haette |
| Leiterwerkstoffe: Temperatur und Druckguss (`ema_pipeline.HAIRPIN_MATS`, `rho_bei`, `leitertemperatur`) | **Jeder Leiterwiderstand im Werkzeug rechnete bei 20 °C** — Staenderkupfer, Strangwiderstand, Kaefigstab, Laeuferwicklung, Erregerwicklung, Ankerwicklung **und die Leitfaehigkeit, mit der Elmer den Kaefig loest** (2-D und 3-D). Die Tabelle fuehrte gar keinen Temperaturbeiwert. Nach IEC 60228 (Cu 0,00393/K, Al 0,00403/K) hat eine Klasse-F-Wicklung bei 155 °C **53 % mehr Widerstand**; der ausgewiesene Kupferverlust war also um rund ein Drittel zu klein. `rho_bei(mat, T)` ist die EINE Umrechnung, `leitertemperatur(geom)` die eine Quelle der Temperatur. **Zweiter Befund: der Kaefig rechnete mit einer KNETlegierung** — `KAEFIG_VORGABE` war `al_1350` (61 % IACS), der Kommentar daneben sagte „Aludruckguss“; ein echter Druckgusslaeufer erreicht recherchiert **40–45 % IACS**, der Kaefigwiderstand lag um rund 40 % zu niedrig und mit ihm der Schlupf. Neu `al_guss` (43 %) und `cu_guss` (91 %), als `guss` gekennzeichnet — ein gegossener Kaefig ist kein Staender-Hairpin, und die Hairpin-Auswahl laesst ihn deshalb weg. **`_HAIR` im Schema ist jetzt aus der Tabelle ABGELEITET** statt danebengeschrieben: ein neuer Werkstoff erscheint ohne Zutun in CLI, Parametertabelle und Browser. Neu erreichbar sind `geom.barMat` (war lesbar und in keinem Schema, fuer den Agenten also nicht vorhanden) und `geom.tLeiterC`; der Paarvergleich bekommt die Achse **`kaefigwerkstoff`** (gemessen: Kupferdruckguss 1751 W gegen Aluminium 1928 W, Schlupf 1,01 statt 1,52 %, +1 kg und +14 €). **Das bewegt Altbestand:** Verlustleistung am frischen Payload PSM 638,7 → 833,4 W, ASM 1380 → 1928, SynRM 1070 → 1459, EESM 850,8 → 1077, GSM 5448 → 6810 W. **Und die Temperatur ist eine ANNAHME, die der gerechneten widerspricht:** `T_LEITER_AUSLEGUNG_C = 115 °C` ist der Klasse-F-Auslegungspunkt und **kein Normwert** (belegt ist nur der Beiwert), waehrend das LPTN am selben Punkt 61,2 °C ausgibt — richtig waere eine Iteration Verlust→Temperatur→Widerstand, die es hier nicht gibt. Das steht in `BEFUNDE.md` und in der Maske, statt dass zwei Zahlen unkommentiert nebeneinander stehen. Test: `test_werkstoffe.py` (31 Pruefungen) — und seine **Gegenprobe** war das Wertvollste: sie sucht nach rohen 20-°C-Werten statt zu zaehlen, wo `rho_bei` schon steht, und fand damit die eine Stelle, die beim Umstellen uebersehen worden war |
| Der Feldloeser sieht seit dem 20.09.2026 die RICHTIGE Maschine (`ema_analysis._rasterise`) | **`ema_analysis.py` enthielt die Zeichenkette `machineType` null mal.** Der 2-D-FDM-Rasterer baute den Laeufer aus `magnet_legs` — also Magnete, und sonst nichts. Gemessen ueber alle fuenf Bauarten bei demselben Payload: **1224 Magnetzellen und 15.627 Eisenzellen, Bit fuer Bit dieselbe Maschine**. Eine ASM bekam Permanentmagnete und keinen Kaefig, ein Reluktanzlaeufer Magnete statt leerer Barrieren, ein Schenkelpollaeufer Magnete statt Polen und Erregerspulen. Am Schenkelpol in der Zahl, die den Kern trifft: **2,2 % Luft im Laeuferring, wo 45 % hingehoeren** — der Reluktanzunterschied, der die Bauart AUSMACHT, fehlte. Unbemerkt blieb es, weil die Pipeline die Feldstufe fuer diese Arten abweist (`_gate_maschinenart`) und man dort hinschaut; jeder ANDERE Einstieg in denselben Loeser tat es nicht — `feldbild`, `ema_welle.pruefen` (ein echter Feldlauf, auf dem die Getriebe-Bohrungsentscheidung ruht), `ema_optimize._eval_geom` (und damit Zielwertsuche, Parameterstudie, `screen`, `leistung`, `ausreizen`, die KI-Vorsortierung), der Handy-Pfad. Keines dieser Module nennt die Maschinenart auch nur. **Jetzt kommt der Laeufer aus DERSELBEN Quelle wie die Leinwand:** hat die Art keine Magnete, stempelt `_rasterise` die Teile aus `ema_laeuferbild.teile()` ins Gitter — Bild und Feld koennen damit nicht auseinanderlaufen, sie lesen eine Funktion. Die eingepraegte Erregerdurchflutung geht als Stromdichte mit (Gleichstrom ist magnetostatisch exakt darstellbar, anders als der Kaefig). Gemessen danach: Luft im Laeuferring PSM 1,7 · ASM 13,1 · SynRM 18,8 · EESM 54,7 · GSM 18,1 %, Magnetzellen nur noch bei der PSM. **Die PSM bleibt Ziffer fuer Ziffer dieselbe** (`test_fdm_golden.py`). Zweiter Fund dabei: die Flussbarrieren des SynRM kommen als Form `tasche`, die im ersten Wurf fehlte — gemessen **0,0 % Luft**, also ein Vollzylinder, und ein Reluktanzlaeufer ohne Reluktanzunterschied ist keine Maschine |
| Was am BILD steht und was im REITER (`kurz` gegen `hinweis`, `#laeufer_beschreibung`) | `#ov_laeufer` unter der Vorschau ist **224 px** breit und kuerzt bei 85 Zeichen; der Laeufertext der Reluktanzmaschine war 558 lang und brach mitten in der Begruendung ab (gemeldet: „man kann die beschreibung nicht lesen"). Die **volle** Beschreibung steht seither im Geometrie-Reiter unter der Maschinenart, wo sie umbrechen darf; am Bild steht `kurz` — `zaehlung` plus die **ungekuerzten** Warnungen, denn die sind der Grund, warum dort ueberhaupt etwas steht. Dazu: `.input-group` ist ein **dreispaltiges** Raster (`1fr 80px 30px`), und eine Zeile aus nur Beschriftung und Feld verrutscht ab der zweiten um eine Spalte — gemessen landete „Isolationsgrad" in der 30-px-Spalte und war abgeschnitten. Alle drei Millimeter-Gruppen haben jetzt ihre dritte Zelle, und `test_maschinenart.py` zaehlt sie nach |
| Elmer fuer die Reluktanzmaschine — und der ASM-Knopf, der ins Leere fuehrte (`ema_em3d.magnet_rects`/`barrier_rects`/`_tor_layout`/`_run_em3d_harmonisch`, `cae_cli._feld2d_magnetostatisch`) | Gemeldet: „elmer geht bei reluktanz nicht", und dasselbe fuer die ASM. **Drei Befunde, nur einer davon war die Absage selbst.** **(1)** `magnet_rects` fragte die Maschinenart nicht — gemessen **12 Magnete fuer alle fuenf Bauarten**; dieselbe Luecke wie am selben Tag in `_rasterise` und `_draw_magnet_outlines`, hier eine Ebene tiefer. Jetzt `[]` fuer eine Bauart ohne Magnete, an EINER Stelle fuer Voll-, Hex- und Sektornetz. **(2)** Dem SynRM fehlte nicht der Loeser, sondern die Geometrie: der 3-D-Pfad ist **magnetostatisch** (WhitneyAV) und damit genau richtig fuer eine Maschine, deren Moment aus der Laeufergeometrie kommt, und er kann Flussbarrieren seit jeher — er bekam sie nur nicht. Jetzt liefert `ema_synrm_cad.mittellinien` die Barriere als dicke Polylinie aus DEMSELBEN Bogen wie die beiden Raender des Polygons (Sehnenfehler gemessen 0,02…0,31 mm = 0,4…6,1 % der Dicke); gebautes Netz: **672 Barrieren-Prismen, 0 Magnete**, 54 Nuten, 303.757 Knoten. **(3)** Fuer die ASM war die Absage physikalisch richtig (ein Kaefig braucht ein zeitabhaengiges Feld), aber der genannte Weg `feld3d`/`ema_em3d_harm` gibt es **nur in `cae_cli.py`** — im Browser fuehrte der Hinweis ins Leere. `run_em3d` verzweigt jetzt nach `feldweg`: **derselbe Knopf, der richtige Loeser**; die ASM bekommt `ring_wirkung` (zweimal dasselbe Netz, mit und ohne leitenden Kurzschlussring), und die Oberflaeche zeigt dessen Bericht, statt eine Kennwerttabelle zu erfinden, die es dort nicht gibt. Der Hinweistext fuer die uebrigen magnetlosen Arten war ausserdem falsch (er nannte `feld3d` fuer ALLE drei, obwohl das der ASM-Weg ist) und folgt jetzt dem `feldweg`. **Dasselbe in 2-D:** `feld2d` verzweigt ebenso und rechnet fuer den SynRM ueber `ema_em2d_stat`; ausgegeben wird die **Anisotropie** samt dem Bezugsfall mit glattem Laeufer, der 1,000 ergeben muss. Zwei Verbnamen fuer „rechne das Feld in Elmer 2-D" waeren die schlechtere Loesung — dann muesste jeder wissen, welcher Loeser zu welcher Bauart gehoert, und genau dafuer gibt es `ema_maschinenart` |
| Die CAD-Stufe, an allen fuenf Bauarten wirklich gebaut | Gemeldet als „die Stufe ‚CAD-Aufbau' traegt diese Maschinenart noch nicht" (SynRM) plus „pruefe auch alle anderen maschinen". Fuer jede Bauart ein **echter** FreeCAD-Lauf mit demselben frischen Payload und jedes Objekt am fertigen Dokument nachgemessen: PSM 1.728.350 mm³ Rotor (12 Magnete), ASM 1.911.551 (276 Kaefigstaebe = 46 x 6 Schraegungssegmente, 2 Ringe), SynRM 1.401.226 (24 Flussbarrieren), EESM 1.191.713 (6 Erregerspulen, 2 Schleifringe), GSM 1.693.032 (54 Ankernuten, 108 Lamellen) — **alle fuenf ein gueltiger Solid**. **`ARTEN["synrm"].stufen` traegt seither `cad`**, und der Grund ist gemessen und nicht behauptet: die Barrieren werden als **dieselben Polygone** geschnitten, aus denen die Leinwand zeichnet und `_rasterise` stempelt (`ema_laeuferbild.umriss`), und das Rotorvolumen trifft die gezeichnete Flaeche auf **0,00 %** (Vollring 2.008.732 minus 607.506 mm³ Barrieren). `_gate_laeufer` hat dafuer einen eigenen SynRM-Zweig (passen die Barrieren ins Blech) und sagt ausdruecklich, dass er die **Fliehkraft an den Tangentialstegen NICHT** rechnet. `feld` bleibt zu, aus den am selben Tag gemessenen Gruenden. **Befund beim Durchpruefen:** die Buersten der GSM kamen mit **3.695.321 mm³** heraus — groesser als der ganze Staender —, weil `ema_freecad` sie aus der KOMMUTATORLAENGE erfand (`_bb = 0.35*_kl`, Quader `_bb x _bb x 0.7*_kl`) statt aus `ema_gsm.kommutator`, das sie laengst aus der Stromdichte am Kohlekontakt bemisst (8,92 x 149,55 mm). `zeichenmasse` fuehrt jetzt `b_buerste_mm`/`l_buerste_mm`/`n_buerstenarme` mit, dazu `H_BUERSTE_MM` als ausdrueckliche ZEICHENgroesse (sie geht in keine Kennzahl ein). Auch die Zahl der Arme kommt von dort: bei der **Wellenwicklung sind es zwei**, nicht 2p. Volumen danach 200.098 statt 3.695.321 mm³ |
| `ema_synrm_cad.py` (neu) · `geom.synrmBarrieren`/`synrmIsolationsgrad`/`synrmStegMm`/`synrmBetaGrad` | **Der Reluktanzlaeufer ist nicht mehr eine IPM-Tasche ohne Magnet.** Bis zum 20.09.2026 nahm `ema_laeuferbild._synrm` die Schenkel aus `ema_topology.magnet_legs` — dieselben, aus denen die PSM ihre Magnete baut — und zeichnete sie leer; `render_cross_section` ebenso. Gemeldet als „in der reluktanzmaschine sind nur die magnete entfernt. das ist doch nicht richtig." Eine Magnettasche sitzt dort, wo ein MAGNET Platz braucht, eine Flussbarriere dort, wo der q-FLUSS durch muss; gemessen hatte der alte Laeufer eine Anisotropie von **1,15** gegen 1,000 beim glatten Bezugslaeufer, also praktisch keine. Jetzt nach Auslegungsregeln, jede mit Kapitelangabe (Moghaddam, KTH/ABB 2007, `ema_referenz.QUELLEN["moghaddam2007"]`): **(1)** die Barrierenzahl aus der Nutteilungsregel `slots = 2p(2k+1)` — fuer den im Bericht gerechneten Staender (36 Nuten, 4 Pole) faellt daraus k = 4, genau die dort genannte Zahl; ueber 5 bringt es nichts mehr. **(2)** die Endpunkte am Luftspalt bei konstanter Laeufernutteilung `theta_h = (2h-1)*alpha_m/2`. **(3)** die Form folgt der FELDLINIE des Luftspaltfeldes (`r^p sin(p*theta) = const`) — gezeichnet als **Kreisbogen**, weil die Feldlinie nur EINEN freien Wert hat und damit nur einen der beiden vorgeschriebenen Punkte trifft. **(4)** die Dicken aus dem Isolationsgrad Luft/Eisen entlang der q-Achse (Bestbereich 0,2…0,6, Vorgabe 0,5), die Eisensegmente dazwischen ~ dem Fluss, den sie ueber ihren Bogen des Luftspalts aufnehmen. **Ein Zwischenstand, der gemessen falsch war, steht im Modulkopf:** der erste Entwurf setzte die Barrieren auf die Feldlinie durch ihren Endpunkt und leitete die Dicke daraus ab — ueberbestimmt, Barriere 1 kam auf 26,8 mm und zwei fielen aus. Gemessen mit `ema_em2d_stat`: Anisotropie 1,15 -> **1,72** bei der Vorgabe, und der Eisenpfad bleibt dabei fast unberuehrt (0,94 -> 0,91 T), waehrend der Barrierenpfad von 0,61 auf 0,53 T faellt — genau die Aussage von Fig. 5.12 der Quelle. Die Bauart haengt damit **nicht mehr an `magShape`**; die Topologiegruppe wird fuer SynRM ausgeblendet (ein Regler, der nichts mehr bewegt) und durch die eigene Gruppe „Flussbarrieren (Reluktanzlaeufer)" ersetzt. Nicht drin und in jeder Ausgabe benannt: kein Cut-off, keine Radialstege, keine Schraegung, keine Optimierung der Momentwelligkeit — und `ema_synrm.induktivitaeten` kennt weiterhin nur eine Ersatz-Barrierenhoehe |
| Die Zeichenform `polygon` | Ein freier Polygonzug, gebraucht von der Flussbarriere (weder Rechteck noch Kreissegment noch Langloch). Sie kommt in **vier** Fassungen vor, und das ist dieselbe Lage wie bei `magnet_legs`: `ema_laeufer._teil` fuellt sie im Canvas, `ema_laeufer._stempel`/`ema_laeuferbild._stempel` stempeln sie ins Raster (Strahlverfahren, **zeichengetreu dieselbe Schleife** in beiden — bei einem Punkt auf der Kante entscheidet die Reihenfolge der Vergleiche), `ema_laeuferbild.umriss` gibt sie als Umriss heraus und `ema_em2d_stat.teil_flaeche` baut daraus eine OCC-Flaeche. **Gemessen am 20.09.2026:** der Zweig im ZEICHNER ging beim Einbauen verloren (das Patchskript brach nach dem Ersetzen und vor dem Schreiben ab), der im Rasterer kam an — die Leinwand zeigte einen leeren Laeufer, waehrend Route, Raster und Hinweistext die Barrieren fuehrten, und der Zelle-fuer-Zelle-Spiegeltest war gruen, weil er das RASTER vergleicht. `test_laeuferbild.py` zaehlt seither auch, was der Zeichner wirklich **malt** (`ctx.fill()` ueber einen Proxy) |
| Maße in Millimetern, und was ohne sie abgeleitet wird (`laeuferNutTiefeMm`, `laeuferNutBreiteMm`, `laeuferStegMm`; `masse`/`masse_befund` aus `/laeuferbild`) | **Der Kaefiglaeufer ist jetzt auch in Millimetern einstellbar** — dieselbe Regel wie beim Schenkelpol: `0` heisst „wie bisher ableiten" (jede bestehende Auslegung bleibt Ziffer fuer Ziffer dieselbe), **ein gesetzter Wert wird genommen und NACHGERECHNET, nicht geklemmt**, und was nicht geht steht mit BEIDEN Zahlen in `masse_befund`. Der Steg kommt seither aus `kaefig()["steg_mm"]` statt aus `KAEFIG_STEG_MM` — Zeichner (`ema_laeuferbild`) und CAD (`ema_freecad`) lasen die Konstante direkt, und genau dort waere die Vorgabe nicht angekommen. Die Nut des **Schleifring**laeufers bemisst weiterhin der Strom ihrer Wicklung (`ema_wicklung.nutgeometrie`); dass die Kaefigfelder dort nicht wirken, steht in der Maske, statt sie wirkungslos anzubieten. **Und die Maske zeigt, WAS abgeleitet wurde:** `0` sagt dem Menschen davor nichts — gemeldet als „auch waeren vorgaben hilfreich". `ema_laeuferbild._masse` reicht die abgeleiteten Zahlen ueber `/laeuferbild` durch (gerechnet wird dafuer **nichts** Neues, es steht nur da, was `ema_asm`/`ema_eesm_cad` ohnehin geliefert haben), die Zeile „Abgeleitet: …" steht unter der jeweiligen Gruppe, und **↥ in die Felder** schreibt sie hinein — ausdruecklich auf Zuruf, denn von selbst einzutragen hiesse, aus „ableiten" ein „festhalten" zu machen, ohne dass jemand es entschieden hat. Uebernommen wird ueber die **eigenen Ereignisse der Maske** (`input`/`change`) statt durch Setzen von `GEOM`, damit es keinen zweiten Weg gibt, der vom Tippen abweicht |
| `ema_laeuferbild.umriss` · `ema_pipeline._draw_laeufer_umrisse` | **Was auf dem Feldbild ueber dem Raster liegt.** `_draw_magnet_outlines` fragte die Maschinenart nicht und zeichnete auf JEDEM Feldbild zwoelf rote und blaue Magnete — gemessen fuer alle fuenf Bauarten, also auch auf dem einer Asynchronmaschine (gemeldet: „wenn ich die asm rechne, sind die magnete mit dargestellt"). Das Raster darunter war seit dem 20.09.2026 richtig, die Zeichnung darueber nicht; damit widersprach genau das Bild sich selbst, an dem man die Bauart nachsieht. Jetzt: Magnete nur wo `hat_magnete`, sonst die Teile aus `ema_laeuferbild.teile()` als Umriss (asm 46 Kaefigstaebe, synrm 12 Flussbarrieren, eesm 30 Teile, gsm 78). `umriss()` ist dabei kein vierter Zeichner, sondern die vierte **Sicht** auf dieselben Zahlen (Leinwand fuellt in Canvas, `rastere` stempelt ins Gitter, `ema_em2d_stat` baut OCC-Flaechen); die Polygonflaechen sind gegen die geschlossenen Formeln der Formen geprueft |
| **Die Reihenfolge-Regel** (`zeichne` / `rastere` / `ema_em2d_stat`) | **Was spaeter in der Liste steht, gewinnt** — in allen drei Fassungen. `ema_laeufer.zeichne` malt die Teile seit jeher der Reihe nach uebereinander; die Rasterer stempelten dagegen **nur das Unmagnetische**, dort gewann also immer die Luft. Beim Schenkelpol fiel das auseinander: die Zwischenpolluft schneidet unter dem Polschuh in den Schuh, im Bild uebermalte der Pol sie, im Feld nicht — aus EINER Quelle kamen zwei Laeufer (gemessen: 34,1 % Luft bei r = 32 mm im Raster, wo die Nabe steht, gegen 0 % im Bild). Seit dem 20.09.2026 stempeln `ema_laeuferbild.rastere` und `rastere` in `ema_laeufer.js` **alle** Teile, Eisen mit `mu_r = 500` (= `ema_analysis.MU_R_IRON`), und `ema_em2d_stat` vergibt seine Flaechen in umgekehrter Listenreihenfolge. Damit ist eine Ueberlappung **harmlos statt eine Fehlerquelle**, und die Geometrie muss nicht mehr ueberlappungsfrei gerechnet werden, um richtig zu sein. `test_laeuferbild.py` vergleicht JS und Python seither **Zelle UND Wert** — der Wert traegt die Regel |
| `ema_laeuferbild.rastere`/`_stempel` — der Python-Zwilling | Neu, und es ist bewusst eine zweite Fassung: `rastere`/`_stempel` in `ema_laeufer.js` laeuft im BROWSER fuer die Live-Vorschau, diese hier im 2-D-FDM auf dem Rechner. Die GEOMETRIE kommt nur einmal vor (`teile()`), aber das Eintragen ins Gitter muss jede Seite selbst tun — dieselbe Lage wie `magnet_legs` und sein JS-Spiegel, und sie wird genauso abgesichert: `test_laeuferbild.py` fuehrt die JS-Fassung mit `node` aus und vergleicht **Zelle fuer Zelle**. Gemessen 9156 Zellen beim Schenkelpol, 0 fehlend, 0 zuviel; dazu je Bauart einzeln (EESM `segment`/`trapez`, SynRM `tasche`, ASM und GSM `rechteck`), damit ein roter Test sagt, WELCHE Form auseinanderlaeuft |
| `ema_em3d._tor_layout` — erst die Maschinenart, dann das Layout | Der 3-D-Elmer-Pfad hatte **null** Treffer auf `maschinenart` und elf auf `magnet_legs`/`magnet_rects`: er baut den Laeufer aus den Magneten. Fuer eine Bauart ohne Magnete ist das nicht ungenau, sondern eine ANDERE Maschine. Er weist sie jetzt ab und **nennt den Weg, den es gibt** (fuer die ASM `feld3d`/`ema_em3d_harm`, harmonisch) statt nur abzusagen. Die beiden ASM-Loeser waren sauber — sie rufen `pruefe_stufe` —, sind aber auch nur fuer die ASM gebaut |
| Schenkelpol in MILLIMETERN (`polSchuhBreiteMm`, `polKernBreiteMm`, `erregerSpuleDickeMm`, `erregerSpuleHoeheMm`, `polKegelWinkelGrad`) | Jede Abmessung des Schenkelpols war ein **Verhaeltnis** — richtig fuer einen ersten Wurf und falsch, sobald jemand eine Zeichnung vor sich hat: dort stehen Millimeter. Zwei Entscheidungen, beide der Hausregel folgend: **0 heisst „wie bisher ableiten"** (jede bestehende Auslegung bleibt Ziffer fuer Ziffer dieselbe), und **ein gesetzter Wert wird genommen und NACHGERECHNET, nicht geklemmt** — ein geklemmter Wert sieht fuer den Aufrufer wie ein angenommener aus (dieselbe Regel wie `cae_cli --set`), und bei einer Zeichnung ist das besonders schlimm: wer 24 mm eintraegt und 21,7 zurueckbekommt, ohne dass es jemand sagt, zeichnet die falsche Maschine. Was nicht geht, steht mit BEIDEN Zahlen in `masse_befund` und macht `passt` falsch („Spulendicke: 40,00 mm liegt ausserhalb dessen, was hier darstellbar ist (2,00…5,36 mm)"). Der **Kegelwinkel** ersetzt das Verhaeltnis `KEGEL_VERJUENGUNG`: ein Winkel ist das, was auf einer Zeichnung steht, das Verhaeltnis haengt an der Kernhoehe. Die Kette ist geschlossen und nachgemessen — dieselbe Vorgabe bewegt Zeichnung UND Feld, weil beide `teile()` lesen: Polschuh 55 mm -> Luft im Laeuferring 54,7 -> 37,8 %; Spule 4 x 35 mm -> Zellen mit Spulenstrom 1764 -> 2020; Kegel 5 Grad -> 54,7 -> 56,1 %. **Nebenbefund, mitbehoben:** die Begruendung, warum ein Pol nicht passt, stuerzte ab — `schranken[bindend]` fuehrt nur die vier geometrischen Schranken, `bindend` kann aber auch `kernfluss` oder `vorgabe` sein (`KeyError` an genau der Stelle, die erklaeren soll, warum etwas nicht geht) |
| `ema_laeuferbild.py` / `ema_laeufer.js` (Route `POST /laeuferbild`) | **Die Live-Leinwand zeigt endlich die Maschine, die gerechnet wird.** `drawRotor` zeichnete IMMER Magnete aus der handgespiegelten `magnetLegs` — eine ASM bekam damit einen PM-Laeufer ins Bild, eine EESM auch. **Der naheliegende Weg waere der falsche gewesen:** je Bauart ein JS-Skript, das `ema_asm.kaefig` / `ema_eesm_cad.koerper` / `ema_gsm.ankerwicklung` im Browser NACHBAUT — vier weitere Abschriften von Python-Geometrie, jede mit eigenem Spiegeltest, an genau der Stelle, die diese Datei weiter oben „die gefaehrlichste im ganzen Werkzeug“ nennt. Statt dessen liefert Python **Zeichenteile als reine Zahlen** (`{form: ring|rechteck|segment|kreis|tasche, …, rolle: eisen|pol|luft|kupfer|alu}`, Millimeter, Laeuferbezug), und das JavaScript malt nur noch. **`ema_laeuferbild` rechnet NICHTS** — es wandelt um, was die Funktionen liefern, aus denen auch `ema_freecad` und `render_cross_section` zeichnen; der Test vergleicht Nutzahl, Nutbreite, Nuttiefe und Teilung Ziffer fuer Ziffer gegen sie. **Der Reluktanzlaeufer ist der eine Fall ohne eigene Quelle:** `ema_synrm` kennt nur eine Ersatz-Barrierenhoehe (`magThick`), gezeichnet wird deshalb die Taschenlage aus `magnet_legs` — und das ist die Sache selbst, ein SynRM-Laeufer ist derselbe gestanzte Laeufer wie ein IPM, nur bleiben die Taschen leer; dass die Rechnung davon nur die Hoehe kennt, steht als `hinweis` im Ergebnis. **Die PSM bleibt unberuehrt** auf ihrem alten, getesteten Weg: an der einen Darstellung zu drehen, die seit jeher stimmt, waere Risiko ohne Gewinn. **Gezeichnet UND gerastert aus derselben Liste** — `LAEUFER.rastere` traegt alles Unmagnetische ins mu-Gitter der Feldvorschau ein, Kupfer und Alu eingeschlossen (mu_r ~ 1: die Nut IST magnetisch Luft, ob ein Stab darin liegt oder nicht), und bei der EESM auch die Luft ZWISCHEN den Schenkelpolen. Ohne das zeigte die Leinwand Pole, waehrend die Feldlinien sich verhielten, als waere der Laeufer eine Vollscheibe — ein Bild, das sich selbst widerspricht. **Was NICHT darin steckt, sagt die Leinwand** (`feld_darstellbar`, Zeile unter der Anzeige): der kleine JS-Loeser ist magnetostatisch, ein Kaefigstab fuehrt darin keinen Strom und eine Erregerspule ist nicht eingepraegt — dieselbe Grenze, aus der `feld2d` entstanden ist. Die GSM ist die einzige Bauart mit einem eigenen **Staender** (`staender`-Liste, Schenkelpole nach innen statt Nuten). Abgerufen wird entprellt und nur, wenn sich eine laeufer-relevante Groesse geaendert hat (`_laeuferMarke`); waehrend der Abruf laeuft, gelten die alten Teile ausdruecklich NICHT — sie gehoeren zu einer anderen Maschine. Scheitert die Bauart, steht der Grund in `fehler` und die Leinwand zeichnet den nackten Laeufer weiter: ein Zeichner darf nie der Grund sein, warum die Oberflaeche stehenbleibt. **Vier Fehler, die erst ein BROWSER gezeigt hat** (19.09.2026, s. `BEFUNDE.md`). Geprueft war diese Vorschau bis dahin mit `node` und gestelltem Kontext plus einem aus dem JS-Raster gerenderten PNG — nie in einem Browser. Genau dazwischen lagen die vier: **(1)** Die Magnete haengen jetzt an der BAUART (`hat_magnete` aus `ema_maschinenart`, ueber `/laeuferbild`) und nicht mehr daran, ob Teile ankamen. Eine leere Teileliste heisst „nichts zu zeichnen", niemals „zeichne Magnete" — leer war sie aber genau in den interessanten Faellen (nicht auslegbarer Kaefig, Abruf unterwegs, Serverfehler), und dann stand die V-Anordnung einer PSM auf einem Asynchronlaeufer. **(2)** Ein nicht bemessbarer Kaefig wird GEZEICHNET statt verschwiegen: `ema_asm.kaefig` gibt die Geometrie ausdruecklich auch dann heraus („der Zeichner und das Netz brauchen etwas"), sie ist dann der Fertigungsboden, und genau das steht im Hinweis; das harte Nein bleibt beim Vernetzen (`ema_em2d_harm`) und beim CAD. **(3)** Kern, Spule und Nut sind RECHTECKE, Laeufer und Staender sind KREISE — ein Rechteck der halben Breite `y` mit der Oberkante bei `r` hat seine Ecken bei `sqrt(r²+y²)`. Geprueft wurde die Oberkante, gezeichnet wurden die Ecken; die EESM-Erregerspule stand damit gemessen bei r = 88,63 mm, waehrend die Statorbohrung bei 85,8 mm anfaengt — im Bild als „Rotor und Stator kollidieren" gemeldet. `_im_kreis` ist der Riegel dagegen, an der EINEN Stelle, die alle Bauarten durchlaufen. **(4)** Die GSM bekommt kein Drehfeld mehr: `staenderfeld: False` laesst die Drehstromnuten weg, die Staenderteile werden mitgerastert (Luft zwischen den Polen), und die Erregerspulen sind als GLEICHSTROM eingepraegt (`durchflutung_A` je Spulenseite, Wert aus `ema_eesm.erregung`; dieselbe Regel beim Schenkelpollaeufer der EESM). Das ist keine Erweiterung des Modells, sondern sein eigentlicher Fall — eine eingepraegte Gleichdurchflutung kann ein magnetostatischer Loeser exakt; nicht darstellbar bleibt, was ZEITABHAENGIG ist (Kaefig, kommutierter Anker). Beim Reluktanzlaeufer bleibt die Anordnung ausserdem BEDIENBAR und heisst dort „Flussbarrieren (Anordnung)": sie auszublenden liess einen IPM ohne Magnete stehen, ohne jeden Griff daran. Test: `test_laeuferbild.py` (90 Pruefungen; der Zeichner wird mit `node` und einem gestellten Kontext wirklich AUSGEFUEHRT und gezaehlt, was er malt — Muster `test_laeufer_cad.py`; dazu 56 Faelle ueber Bauart x Polzahl x Spulenform, in denen KEIN Teil mit seiner Ecke aus Laeufer oder Staender tritt, samt Gegenprobe, dass die alte Regel genau dort durchgegangen waere) |
| `ema_eesm_cad.py` — der Polkoerper laeuft bis an die Achse, `wickelraum` bemisst die Spule | **Der Schenkelpol sitzt nicht mehr auf einem Jochring — er IST bis zur Wellenbohrung durchgezogen** (19.09.2026, s. `BEFUNDE.md`). Vorher nahm ein Vollring 62 % des Laeuferhalbmessers ein und der Pol bekam den Rest; die Kernhoehe stieg damit von 26,5 auf **66,0 mm**. Das Joch ist seither das, was die Polkoerper nahe der Bohrung MITEINANDER bilden: zwei Koerper der halben Breite `w`, deren Achsen `2*pi/2p` auseinanderliegen, ueberdecken sich bis `r_nabe = w/sin(pi/2p)`. Das wird **gerechnet und benannt** (`r_nabe_mm`, `h_nabe_mm`, `B_nabe_T`, `nabe_reicht`, `nabe_zusammen`) und NICHT geheilt: gemessen traegt die Nabe den Fluss erst ab 2p = 12 (bei 2p = 8 stehen 9,36 gegen 12,57 mm Bedarf, B = 1,81 T gegen 1,70 T Blechgrenze). `_gate_laeufer` schreibt den Befund ins Protokoll, weist aber nichts ab — ein zu duennes Joch saettigt, es bricht nicht. Drei Fallen stecken in der Zeichnung und sind im Modulkopf festgehalten: die Stirnflaeche eines Arms ist eine **ebene Sehne** und erreicht den Bohrungskreis nur innerhalb von `acos(r0/r_welle)` um die eigene Achse (bei r0 = 18,5 und r_welle = 19 sind das ±13,2° gegen 22,5° halbe Polteilung — heraus kam ein VIELZAHN statt eines Kreises, deshalb wird bis 0,5 mm JENSEITS der Achse gezeichnet und die Bohrung zuletzt abgezogen); die **Spulentasche** darf dabei NICHT bis zur Bohrung durchgezogen werden (ihre halbe Breite ist 17,6 mm, die halbe Polteilung dort 7,9 mm — sie schnitte die Nachbarpole weg und zerstoerte genau die Nabe); und `b_pol` ist eine **Bogenlaenge**, die als kartesische Breite gedeckelt werden muss (bei 2p = 2 sind es 251,8 mm an einem 188,6-mm-Laeufer). **`wickelraum(geom, axial)` ist die EINE Quelle des Wickelraums** und ruft `erregung` ausdruecklich NICHT auf, damit `erregung` sie umgekehrt lesen kann. Drei Schranken, die engste gilt: Polteilung (waechst nach aussen, wird nach innen negativ), Polschuh (er haelt die Spule gegen die Fliehkraft) und Laeuferrand. Weil die ersten beiden linear bzw. konstant sind, ist ihr Minimum **konkav** — eine Sehne zwischen zwei Punkten darauf liegt ueberall darunter, und genau deshalb ist die kegelige Spule hier nicht Zierat, sondern die Form, die der Bauraum vorgibt; der Anfangsradius wird durchgefahren statt gesetzt (369 gegen 444 mm² am selben Pol). **Die analytische Fensterformel wusste von alldem nichts:** `ema_eesm._pol_fenster` rechnet ein Rechteck und kennt weder den Schuh noch das Schrumpfen der Teilung — 2024 mm² gegen 443 mm² zeichenbar |
| `geom.erregerSpuleFuellung` — was die Erregerspule bemisst | **`vorgabe`** (Standard): die Stromdichte (`fieldCurrentDensity`), das Fenster ist nur die Schranke — jede bestehende Auslegung rechnet Ziffer fuer Ziffer weiter. **`max`**: der GEZEICHNETE Bauraum. Das ist kein Schoenheitsschalter, sondern eine Auslegungsentscheidung: `P_f = F_pol^2 * rho * l_w / A_cu` faellt mit 1/A_cu, dafuer steigt die Kupfermasse. Gemessen (2p = 8, Rotor 188,6, Welle 38, Polbedeckung 0,55): Kupfer je Pol **106 → 184 mm²**, Stromdichte **5,00 → 2,87 A/mm²**, Erregerverlust **154,1 → 88,6 W**, Laeuferverlust **218,1 → 152,6 W**, Erregerwicklung **2,32 → 4,04 kg**, Laeufermasse **29,99 → 31,71 kg**; die Spule wird von 19,45 auf 38,16 mm hoch. **Das „Dach" darf mitwachsen — aber nur, soweit es sich rechnet:** `wickelraum_max` faehrt die Polbedeckung ueber ihre erlaubte Spanne und misst. Ein breiterer Schuh ueberdeckt eine dickere Spule, zwingt aber zugleich einen breiteren Kern (er nimmt mehr Fluss auf), und der frisst den Platz fast so schnell, wie der Ueberstand ihn gewinnt: 0,55 → 0,58 bringt 443 → 446 mm², also 0,6 %. Nach unten wird nicht gesucht — die Polbedeckung ist eine magnetische Entscheidung des Menschen, hier darf sie nur FOLGEN. Wo `max` nicht geht (sehr wenige, sehr breite Pole), wird nicht abgewiesen, sondern auf die Stromdichte zurueckgefallen und das gesagt (`fuellung_hinweis`). Bedienbar im Geometrie-Reiter unter **Maschinenart** (`spule_fuellung`, `_ART_FELDER`), ueber `cae_cli --set` und in der Parameter-Tabelle. **Was dabei SCHLECHTER wird, steht mit im Ergebnis:** der kegelige Kern ist am Bohrungsrand schmaler, also wird die Nabe kleiner (9,36 → 4,92 mm, B 1,81 → 3,64 T) |
| `bau_eesm.py` — die Werkbank | **Ein zweiter, unabhaengiger Zeichner fuer denselben Laeufer**, ausserhalb der Pipeline: `python bau_eesm.py --p 4 --spule kegel --fuellung max --gui` baut NUR den Schenkelpollaeufer, misst ihn am fertigen Koerper nach (Solids, Volumen, Radien, Flaechen, **paarweise `common().Volume`** gegen Durchdringung samt Gegenprobe, wieviel Eisen der Spulenschnitt entfernt hat) und oeffnet ihn in FreeCAD. Er rechnet **keine** Geometrie, sondern liest `ema_eesm_cad`/`ema_schenkelpol`/`ema_schleifring` — und genau das macht ihn zur Driftprobe: Werkbank und `ema_freecad` bauen aus derselben Quelle und muessen **Ziffer fuer Ziffer** dasselbe Volumen liefern. Genau dort fiel auf, dass `_pol_koerper` den kegeligen Kern mit der Breite am Spulenanfang statt auf der Kerngeraden baute (775 mm³ Unterschied), und dass die Innenschneider von Spule und Tasche ihre Breite interpolierten statt dieselbe Gerade auszuwerten (102,45 mm³ Kupfer im Blech). `--referenzbild` misst zusaetzlich ein fremdes Schnittbild aus (Farbsegmentierung → dimensionslose Verhaeltnisse) und stellt es daneben |
| `ema_eesm_cad.py` — Deckung, Jochplatz, Kegelwicklung | **Der Polschuh haelt die Spule, und das ist jetzt eine Bedingung statt eines Zufalls.** Die Kernbreite kam aus einem festen Verhaeltnis (0,72 x Schuhbreite); ob darunter noch Platz fuer die Spule blieb, ergab sich nebenbei. Der Schuh hat aber genau diese Aufgabe — „salient pole tips overhang the pole body to secure the field coil against centrifugal force“ (US3089049A). Der Kern gehorcht deshalb **drei Schranken**, und es gilt die engste: **Deckung** (Schuh ueber Spule plus `SCHUH_UEBERSTAND_MM`), **Platz am JOCH** und die alte obere Schranke; `bindend` sagt welche. **Der Jochplatz war der eigentliche Fund:** geprueft wurde nur am Kernradius, wo reichlich Platz ist — die Polteilung ist aber am Joch am kleinsten, und gemessen durchdringen sich ab acht Polen die Spulen benachbarter Pole dort um 3,9 mm. **Kegelige Wicklung** (`geom.erregerSpuleForm = kegel`): der Pol ist an der Jochseite breiter und die Wicklung folgt seiner Neigung (WO2006026200A1); `rechteck` bleibt Vorgabe und laesst jede bisherige Zeichnung Ziffer fuer Ziffer stehen, der Kegel bringt gemessen +3,0 % Laeufereisen. Alle drei Zeichner — CAD, Querschnittsbild, Leinwand — lesen dieselben zwei Breiten. **Und seit dem 19.09.2026 auch denselben SPULENRADIUS:** die Spule sitzt NEBEN dem Kern, ist also ein Rechteck im Kreis, und mit der Kernoberkante als Oberkante laege ihre Ecke ausserhalb des Laeufers — gemessen 88,63 mm gegen eine Statorbohrung bei 85,8 mm, im Bild als „Rotor und Stator kollidieren" gemeldet. `_spule_einpassen` loest Dicke und Hoehe deshalb GEKOPPELT (`d·h` traegt den Wickelraum UND die Ecke liegt auf `r_rot - RAND_LUFT_MM`); die Gleichung ist nicht monoton — eine dickere Spule muss tiefer sitzen und wird dadurch kuerzer —, genommen wird die KLEINERE Wurzel, also die duennere, hoehere Spule naeher am Polschuh, der sie ja halten soll. Gibt es keine Wurzel, passt der Wickelraum ueberhaupt nicht unter den Rand, und das steht als `grund` da statt als gezeichnete Spule im Staender. Dazu eine vierte Schranke `rotorrand` fuer den Kern (`b ≤ 2·sqrt(r_max² − r_kern²)`), die als einzige das Mindestmass `KERN_MIN_ANTEIL` ueberstimmen darf: ein zu schmaler Kern ist ein Befund, ein Kern ausserhalb des Laeufers eine falsche Zeichnung. Neu heraus kommen `r_spule_aussen_mm`, `b_kern_spulenende_mm`, `r_ecke_kern_mm`/`r_ecke_spule_mm` und `im_laeufer`. **Nebenbefund, mitbehoben:** `grund` stand als `(…) + "" if True else (…)` da — der Ausdruck bindet als `(a + "") if True else b`, womit zwei der drei Begruendungen unerreichbar waren und jede Ablehnung denselben Text trug |
| `ema_freecad._pol_spule` — die Spule ist GESCHLOSSEN | Vorher zwei getrennte Quader links und rechts des Kerns: das sind zwei Leiterstaebe, keine Wicklung — die Stuecke an den STIRNSEITEN (die Wickelkoepfe) fehlten ganz. Jetzt Aussenkoerper minus Innenkoerper, nachgemessen in FreeCAD **10 Flaechen, eine Schale, Fuellgrad 0,17** (ein Rahmen mit Loch) und **ein** Festkoerper je Pol statt zweier loser Bloecke. Damit erledigt sich auch der gemeldete Eindruck, „der Rotor bestehe aus verschiedenen Bodies“: `Rotor` war immer schon EIN gueltiger Solid, die losen Koerper waren die Spulen. **Kein Docstring in dieser Funktion** — der Block wird als Text in das FreeCAD-Skript geschrieben, und ein dreifaches Anfuehrungszeichen beendet dort die umschliessende f-Zeichenkette (zum zweiten Mal passiert, steht jetzt als Warnung darueber) |
| `ema_gsm.py` | **Die Gleichstrommaschine — als fuenfte Art, und wirklich gerechnet.** Ein Kommutator, der nur gezeichnet ist, liefert Zahlen unter falschem Namen; das Modul fuehrt deshalb die Hauskonvention (`k_norm`, `betriebspunkt`, `verluste`, `dauermoment`, `massen_und_kosten`) wie `ema_asm`/`ema_eesm`/`ema_synrm`. **`k_norm` gibt 1,0 zurueck und sagt warum:** die Normierungsbruecke `pi*k_w*N_ph/p²` gilt fuer Drehfeldmaschinen, bei denen `compute_performance` auf eine Windung je Nut normiert — hier ist `k = p*z/(2*pi*a)` geometrisch exakt, und dieselbe Konstante traegt `E = k*Phi*omega` UND `T = k*Phi*I_a`, womit `E*I_a = T*omega` **exakt** gilt (was eine Formel wirklich prueft, statt eine Zahl festzunageln). Zweigzahl `a = p` bei Schleifen-, `a = 1` bei Wellenwicklung: gleiche Leistung, anderer Strom/Spannungs-Teiler. **`kommutierung` ist das eigentliche Tor** — nicht das Eisen begrenzt eine Gleichstrommaschine, sondern mittlere Lamellenspannung (~18 V), Spitzenwert (~35 V, Rundfeuer) und Umfangsgeschwindigkeit am Kommutator (~40 m/s); es sagt, **welche der drei bindet**, und traegt je Grenze ihre Ausnutzung. **Die Lamellenspannung haengt NICHT an der Leiterzahl, und das ist eine Aussage ueber die Maschine:** mit `U_l = 2a*E/k`, `E ~ z` und `k ~ z` kuerzt sich z heraus, uebrig bleibt `U_l = 2*r*B*alpha*L*omega` — mehr Lamellen entlasten den Kommutator nicht, nur weniger Fluss, Laenge oder Drehzahl. Welche Grenze bindet, haengt damit an der Bauform, und der Uebergang ist scharf (gemessen, 6000 1/min): bei 100 mm Paket bindet die Umfangsgeschwindigkeit bei 96 %, bei 300 mm reisst die Lamellenspannung mit 38,96 V gegen 35. **Die Ankerrueckwirkung wird BENANNT und mit einem Abschlag gerechnet** (`geschaetzt: True`) — Buerstenverschiebung, Wendepole und Kompensationswicklung sind ausdruecklich NICHT modelliert, damit niemand die Zahl fuer mehr haelt, als sie ist. Der Buerstenabfall kommt aus `ema_schleifring.U_BUERSTE_V`, keine zweite Konstante — und er ist am gemessenen Auslegungspunkt (p=2, 24 Nuten, 4 Leiter/Nut, L=100) mit **1488,6 W groesser als das ganze Ankerkupfer (793,9 W)**: bei 744 A Ankerstrom sind zwei Kohlekontakte kein Nebenposten. **Die GSM ist die EESM von innen nach aussen** — die Schenkelpole sitzen am STAENDER, und `staenderpole` ruft dafuer `ema_eesm.polmasse` mit Statorradien statt einer zweiten Polformel. `stufen = ('analytisch', 'cad')`, `feldweg = 'keiner'`: der FDM ist reell, linear und magnetostatisch und kann einen kommutierten Anker so wenig darstellen wie einen Kaefig, und `ohne_bedeutung` traegt die dq-Groessen — eine Gleichstrommaschine hat keine d- und q-Achse, und eine 0 dort laese sich als Messwert. Gezeichnet wird ueber `ema_freecad` (Anker mit Nuten und Wicklung, Kommutator als **k einzelne Lamellen**, 2p Buersten, Staender aus Joch + einwaerts gerichteten Polen zu EINEM Solid verschmolzen, **keine Statornuten und keine Hairpins**). **Masse und Kosten entstehen aus den EIGENEN Teilen** — Ankereisen abzueglich der Ankernuten, Staenderjoch + Schenkelpole OHNE Nutfaktor, Anker- und Erregerkupfer: die Basis aus `ema_screen` rechnet eine Drehfeldmaschine (Magnete, genuteter Ring, Strangkupfer), und sie zu uebernehmen und nur `magnet_kg` auf 0 zu setzen liess die GSM gemessen mit Ziffer fuer Ziffer derselben Masse und denselben Kosten wie die PSM dastehen. Ebenso traegt `ARTEN['gsm'].ohne_bedeutung` die **`_STAENDERNUT_KENNZAHLEN`**: `ema_saettigung` rechnet die Zahnflussdichte ueber die Nutteilung, und ein Staender aus Schenkelpolen hat keine — der Paarvergleich fragt jetzt `gilt()` und laesst die Spalte leer, statt 8,885 T hinzuschreiben (denselben Wert wie ASM und EESM, weil die Formel nur an `B_gap` und `slotWidthRatio` haengt). Test: `test_gsm.py` (72 Pruefungen ohne Loeser) |
| Der Geometrie-Reiter: was JEDE Maschine hat und was nur EINE (`.art-feld`, `_ART_FELDER`) | **Die Polzahl war bei drei von fuenf Bauarten nicht einstellbar.** Sie stand im Abschnitt „Magnet-Topologie", und der wird bei einer Art ohne Magnete ausgeblendet — fuer ASM, EESM und GSM gab es damit kein Bedienelement fuer `p`. Gemeldet als „wie stelle ich bei der EESM die Anzahl der Pole ein". Sie gehoert aber JEDER Maschine und steht jetzt bei der **Maschinenart**, mit der abgeleiteten Polzahl daneben (`disp_poles`, denn in der Maschine zaehlt 2p). Hauptabmessungen und Stator/Wicklung bleiben unveraendert immer sichtbar. **Alles, was nur EINE Bauart hat, sitzt seither unter der Maschinenart** und wird ueber `data-arten` ein- und ausgeblendet: Ziel-Luftspaltfeld (ASM/EESM/GSM — bei der PSM steht das Feld durch den Magneten fest, bei jeder fremderregten Bauart wird es eingestellt), Laeuferbauform/Laeufernutzahl/Schraegung/Leiter je Laeufernut und die beiden Laeuferwerkstoffe (ASM), Polbedeckung/Polbefestigung/Schrauben/Gewinde/Daempferkaefig samt Stabzahl und Werkstoff (EESM), Ankerwicklungsart und Ankerwerkstoff (GSM), Erregerwicklung und Spulenform (EESM+GSM), Leitertemperatur (alle). **`_ART_FELDER` ist die EINE Tabelle Elementkennung → Schemaschluessel**: gefuellt, gebunden UND in `applyPayload` zurueckgeschrieben aus derselben Zuordnung. Grenzen, Auswahllisten und Vorgaben kommen aus `/param_schema` und stehen nicht ein zweites Mal im HTML — sonst ist ein Wert waehlbar, den `--set` und die Pipeline abweisen; und eine zweite Aufzaehlung in `applyPayload` war schon einmal die Stelle, an der ein Feld gesetzt, aber nie wiederhergestellt wurde (`struct_solver`). `test_maschinenart.py` prueft die LAGE im Dokument (`p_pairs` zwischen Maschinenart und Magnet-Topologie), dass es zu jedem Eintrag ein Bedienelement UND einen Schemaschluessel gibt, und dass die Polbedeckung des Schenkelpols NICHT `poleArcFrac` ist |
| `ema_schenkelpol.py` | **Was den Schenkelpol HAELT und was ihn DAEMPFT** — zwei Dinge, die bis zum 19.09.2026 nur als Luecke benannt waren (`ema_eesm_cad`s `ungeprueft` bzw. „keine Daempferwicklung" im Kopf von `ema_eesm`) und sonst nirgends vorkamen. **`befestigung`**: der Schenkelpol ist das einzige Bauteil dieses Werkzeugs, das NICHT aus dem Vollen kommt — er sitzt auf dem Joch und wird dort gehalten. Gewogen wird der ganze Pol (Schuh + Kern + Spule, aus `ema_eesm_cad.koerper`, also aus derselben Funktion, aus der gezeichnet wird: gemessen 1,49 kg bei Schwerpunkt r = 71,8 mm), gerechnet werden BEIDE Bauarten und benannt wird die bindende: `schwalbenschwanz` (der Hals traegt auf ZUG, `sigma = F/(b_hals·L)·KT_HALS` gegen `yield_mpa/SF`, Kerbfaktor 1,8 nach dem Muster von `ema_rotorcheck.KT_POCKET`) und `bolzen` (Spannungsquerschnitt nach ISO 898-1, Klasse 8.8). Der Unterschied ist keine Feinheit: bei 12.000 1/min zieht derselbe Pol mit **169 kN**, der Hals kommt auf SF 2,62, die Vorgabe-Verschraubung 2 x M10 auf **SF 0,44** — und das Nein nennt „17 x M10" statt nur abzusagen. **`n_zulaessig` ist drehzahlUNABHAENGIG**, und das ist zugleich die Probe: sigma ~ n², also hebt `sqrt(SF)` das n davor exakt auf (gemessen 17.052 1/min bei 3000, 6000 und 12.000). **`daempferkaefig`**: Staebe im Polschuh, bemessen nach einer **benannten Auslegungsregel** (Querschnitt je Pol = 0,25 x Staenderkupfer je Pol, Stabteilung = 0,80 x Staendernutteilung; Say, *Alternating Current Machines* / IEEE Std 115) — sie steht als `regel` im Ergebnis und weist sich als Regel aus, nicht als Messung. Die Teilung ist bewusst VERSCHIEDEN von der Nutteilung, sonst bleibt der Laeufer beim asynchronen Anlauf in einer Oberwelle haengen (Goerges-Sattel); laeuft sie doch in die Naehe von 1 — etwa weil die Stabzahl gedeckelt ist —, steht das als Hinweis da. Widerstand ueber `ema_pipeline.rho_bei` bei der Leitertemperatur wie jede andere Wicklung hier. **Was der Daempfer NUETZT, geht in keine Kennzahl ein**: asynchroner Anlauf und Pendeldaempfung brauchen einen zeitabhaengigen Lauf, den es hier nicht gibt — gerechnet wird, was er KOSTET (Masse, Kosten, Platz im Schuh). Genau diese Asymmetrie steht als ⓘ unter der Paarvergleichsoption, damit „2:0 fuer ohne Daempfer" nicht als Urteil ueber den Daempfer gelesen wird. Angeschlossen: `ema_pipeline._gate_laeufer` (Tor, mit Begruendung und Entlastungsweg), `cae_cli rotor-check`, die Paarvergleichsachsen `polbefestigung`/`daempferkaefig`, `ema_eesm.massen_und_kosten` (der Kaefig ist echtes Kupfer), Leinwand, Querschnittsbild und CAD (`Damper_Cage` samt Bohrungen — aber **nur wenn er passt**: Staebe zu zeichnen, die das Tor abgewiesen hat, waere eine Zeichnung, die der Rechnung widerspricht), `ema_werkzeugstand.PHYSIK`. Test: `test_schenkelpol.py` (46 Pruefungen ohne Loeser — gegen INVARIANTEN statt festgenagelter Zahlen: vierfache Kraft bei doppelter Drehzahl, dreifache Sicherheit bei dreifacher Schraubenzahl, der Querschnitt trifft seine eigene Regel, und das Urteil kippt genau an der ausgerechneten Grenzdrehzahl) |
| Schleifring und Kommutator als BAUTEIL (`ema_eesm.schleifringe`, `ema_gsm.kommutator`) | Beide wurden gerechnet und gezeichnet — aber nur als Nebenwirkung: `ema_freecad` rief `ema_schleifring` direkt, `ema_eesm` hatte gar keine eigene Funktion dafuer, und der Kommutator existierte ausschliesslich als **Grenze** (`kommutierung`), nie als Gegenstand. In keiner Stueckliste, keinem Steckbrief, keinem Paarvergleich. **Die Polbedeckung des Schenkelpols ist seit dem 19.09.2026 einstellbar** (`geom.polbedeckung`, `ema_eesm.polbedeckung` als einzige Quelle, Vorgabe bleibt `POLBEDECKUNG` = 0,68): sie war eine Konstante und damit ein Wert ohne Griff, obwohl sie ueber Grundwelle, Erregerdurchflutung, Kupfermasse und den Platz fuer die Spule entscheidet (0,68 → 0,80 senkt `F_pol` von 459 auf 423 A). Ein EIGENER Parameter und ausdruecklich nicht `poleArcFrac` — das ist die Magnetbedeckung der PSM (0,83), ein Schenkelpol liegt bei 0,65…0,75; dieselbe Zahl fuer beide waere eine Gleichsetzung, die es nicht gibt. **`ema_eesm.schleifringe`** liefert die ZWEI Ringe des Erregerkreises (die ASM fuehrt drei fuer ihre Drehstromwicklung) mit dem Strom aus `erregung` — nicht noch einmal geschaetzt, denn `I_f` haengt an der Wickelentscheidung. **`ema_gsm.kommutator`** ist die Beschreibung neben der Grenze: Lamellenteilung und -breite, Buerstenarme (Schleifenwicklung 2p, Wellenwicklung 2), Kontaktflaeche, Buerstenmasse, Verlust — und die **Baulaenge**. Die war bis dahin `L_KOMM_ANTEIL x Paketlaenge`, also eine ZEICHENregel: gemessen braucht ein Ankerstrom von 800 A bei 10 A/cm² ganze 80 cm² Kontaktflaeche und damit 149,6 mm Buerstenlaenge, waehrend der gezeichnete Kommutator 24 mm lang war — **Faktor 6**, und nichts widersprach. Die Buerstenflaeche bemisst den Kommutator, nicht umgekehrt; die alte Regel bleibt als Boden. Wird er dadurch laenger als das Blechpaket, ist das ein **Befund** und keine Ablehnung (bei Gleichstrommaschinen ueblich, verlaengert die Maschine aber um genau diesen Betrag). `zeichenmasse` liest dieselbe Funktion — sonst saesse die gerechnete Buerste auf einem anderen Kommutator als der gezeichnete. Stromdichte und Kontaktabfall kommen aus `ema_schleifring`: ein Kohlekontakt ist ein Kohlekontakt, ob er auf einem Ring oder auf Lamellen laeuft, und zwei Tabellen waeren zwei verschieden grosse Buersten fuer denselben Strom. Test: `test_schenkelpol.py` §5 |
| `ema_schleifring.py` | **Strom auf einen drehenden Laeufer bringen — EINE Quelle fuer alle, die das brauchen.** Ein Schleifring gehoert weder der Asynchron- noch der Synchronmaschine: die ASM fuehrt **drei** (Drehstromwicklung auf den Anlasswiderstand), die EESM **zwei** (Erregerkreis, Gleichstrom). Die Geometrie ist dieselbe — Ring auf der Welle, Breite aus der **Stromdichte am Buerstenkontakt** (`J_BUERSTE_APCM2`, Auslegungswert) —, und zwei Fassungen waeren zwei verschieden breite Ringe fuer denselben Strom. `V_RING_MAX_MPS` (45 m/s) ist dagegen eine **Grenze**: darueber traegt der Kohlekontakt nicht mehr (Buerstenfeuer, Abbrand), und dann ist ein Schleifringlaeufer die falsche Wahl, egal wie gut er sonst passt. Ohne bekannte Hoechstdrehzahl steht `v_ok: None` da und ausdruecklich nicht „ok". `U_BUERSTE_V` ist derselbe Wert wie in `ema_eesm`; der Test haelt die beiden gleich |
| `ema_referenz.py` | **Recherchierte Vergleichswerte — FREMDTEXT, nicht gerechnet.** Entstanden aus einer gezielten Recherche zu den V-Anordnungen. Zwei Sorten, bewusst getrennt: **`MESSPUNKTE`** (32 wörtlich übernommene Zahlen, jede mit Quelle *und* Fundstelle, ausschließlich aus im Volltext abgerufenen Dokumenten — ein Treffer-Anriss ist keine Fundstelle) und **`SALIENZ_BAND`/`BAUBAND`/`V_OEFFNUNG_GRAD`** (abgeleitet: unsere Einordnung, jedes Band nennt die Messpunkte, auf denen es ruht, und ist weit, wo die Belege dünn sind). Der tragende Beleg ist eine Gegenüberstellung bei **gleichem Stator, gleicher Baulänge und gleichem Moment** (Sheffield-Dissertation, Tab. 6-17/6-20, 48N/8P Ferrit): Speiche und Doppel-V liefern beide ~400 Nm, die Speiche braucht **393,9 A**, das Doppel-V **291,8 A** bei 6 % weniger Magnetmasse; Ld/Lq 0,264/0,689 gegen 0,304/1,002 (ξ 2,61 gegen 3,30). Drei Befunde, die das Werkzeugbild geändert haben: (1) das Reluktanzmoment trägt dort **63–73 %** des Moments, ist also kein Zuschlag — ein Vergleich über Kt misst den kleineren Teil; (2) der Nutzen zeigt sich im **Strom**, nicht im Moment; (3) **der Reluktanzanteil folgt NICHT dem ξ** — die Speiche hat das kleinere ξ und trotzdem den größeren Anteil, weil ihr Ferrit weniger ψ_pm stellt. `bauband_pruefen(geom)` meldet, welche Bauverhältnisse außerhalb des Bereichs der Vorbilder liegen (**kein Tor**); `als_text()` gibt alles mit Herkunftsmarke aus (`cae_cli.py paarvergleich --referenz`); `in_datenbank(conn)` legt die Messpunkte freiwillig in `ema_db.referenzwerte` — **nicht** zu den gerechneten Kennwerten |
| `ema_bilddaten.py` | **Bilddatensatz zum optischen Bewerten.** Zieht Zufallsgeometrien aus den Grenzen von `ema_text2ema.SCHEMA` (Verhältnisse statt Absolutmaße ⇒ die radiale Ordnung gilt durch Konstruktion), behält nur was `rotor_layout_check` bestätigt (gemessene Ausbeute **27 %**), zeichnet sie unbeschriftet mit `ema_pipeline.render_cross_section` (384 px, 0,138 s / 33 kB je Bild gegen 0,245 s / 172 kB in Berichtsgröße) und legt sie flach ab (`~/cae_projekte/_bilddaten/datensatz.jsonl` + `bilder/`). `bewertungsseite()` schreibt eine eigenständige HTML-Seite (läuft über `file://`, Zwischenstand im `localStorage`, gibt `urteile.json` heraus) — **ohne Maße, Kennzahlen oder Heuristik-Vorschlag**, sonst bekommt man die eigene Vermutung bestätigt statt eines unabhängigen Urteils. `regel_suchen()` sucht eine Schranke über `merkmale()` (Stegbreite, Polbedeckung, Nabenanteil, Zahn/Nut …), einzeln und als Paar, und misst sie auf einem **zurückgehaltenen Drittel** (feste Zuteilung über `sha1(id)`); `merke_regel()` legt sie nur ab, wenn sie dort das bloße Raten schlägt — die Weigerung ist der eigentliche Wert. **Kein CNN**: die Geometrie liegt exakt vor, sie muss nicht aus Pixeln zurückgeschätzt werden. CLI: `cae_cli.py bilddaten erzeugen\|seite\|einlesen\|regel\|stand` |
| `ema_grenzen.py` | **Die Grenzen, die IMMER gelten — und die Probe, dass CAD und Feld dieselbe Maschine meinen.** `LUFTSPALT_MM = (0.1, 2.0)` ist die einzige Quelle fuer den zulaessigen Luftspalt (vorher vier verschiedene Baender, s. Stufe 0); `pruefe_luftspalt`/`pruefe_hairpin`/`pruefe_nuttiefe` sammeln ALLE Befunde statt beim ersten abzubrechen, `pruefe_hart` wirft `GrenzeVerletzt`. **`cad_gegen_feld(geom, axial)`** stellt die Zahlen BEIDER Geometriewege nebeneinander — was `ema_freecad` zeichnet gegen das, was `ema_analysis._rasterise`/`ema_em3d.slot_rects` rastert — und trennt dabei drei Faelle: gleich · aus EINER Quelle (dort KANN nichts driften, `magnet_legs`, `ema_asm.kaefig` — eine Zeile „stimmt ueberein" waere dort Beruhigung ohne Aussage) · gewollt verschieden. Zwei gewollte stehen benannt da: die Nut ist im CAD ein Rechteck fester Breite und im Feld ein Winkelsektor (am Bohrungsrand 8,290 gegen 8,288 mm, am Nutgrund 8,290 gegen 10,469 — der Zahn ist im Feld schmaler als gezeichnet), und die 3-D-Stufe fuehrt den Statorleiter gerade bis auf den Rand statt als Krone. CLI: `rotor-check --cad-feld`. Test: `test_grenzen.py` |
| `ema_wicklung.hairpin_radien` | **Wie weit die Wicklung radial reicht — importierbar.** Die Staebe koennen die Nut nicht verlassen, die Krone faechert aber auf: Kronenseite `f = wh_flare + H_eff·tan((k+1)·spread)` JE LAGE, Schweissseite `f_weld = H_w·tan((k//2+1)·spread)` PAARWEISE (beide Beine eines Schweisspaares brauchen dieselbe Aufweitung, sonst treffen sich die zu verschweissenden Enden nicht), dazu die Isolierhuelse. Existiert damit **zweimal** — hier als Python, im CAD-Erzeuger als Text fuer einen fremden Prozess; `test_grenzen.py` fuehrt die EMITTIERTE Mathematik wirklich aus und vergleicht sie Lage fuer Lage. Genau das fand einen Fehler: der Erzeuger backte `cond_w`/`layer_h`/`slot_w` mit **vier Nachkommastellen** als Literal ins Skript, die Zeichnung war gegenueber dem Modell also quantisiert (5·10⁻⁶ mm je Lage) und ein exakter Anker unmoeglich. Jetzt `!r`, volle Genauigkeit |
| `ema_rotorcheck.py` | **Pre-CAD rotor gates, pure 2-D algebra (ms).** `rotor_layout_check` (pocket collision, minimum web `BRIDGE_MM`, containment in the `[bore, rim]` annulus — models the real stadium/obround cut incl. the `magGapMm` glue gap) and `rotor_stress_check` (exact rotating-annulus bore hoop stress in BOTH plane states via `_bore_hoop_mpa`, gate on the conservative plane-strain value × `KT_POCKET`=1.5). Consumed by `ema_pipeline` (stage 0) and `cae_cli.py rotor-check`. **`zusatzteile_check` schliesst die frueher hier vermerkte Luecke**: Flussbarrieren und Wuchtverschraubung schneiden in dasselbe Blech wie die Taschen, und das prüfte niemand — ein Schlitz durch eine Magnettasche fiel erst in FreeCAD auf. Geprüft wird mit **denselben** Bausteinen (der Schlitz ist ein Rechteck, das Bohrloch ein Kreis, beides ein `Pocket`), also ohne zweite Abstandsformel; die Taschen kommen dafür aus dem herausgelösten `_magnettaschen`. **Die Befunde sind bewusst Warnungen, keine Ausschlüsse** — Stufe 0 bricht einen Lauf ab, und eine neue Ausschlussregel würde bestehende Auslegungen von einem Tag auf den anderen verweigern; wer sie als Tor will, liest `layout.zusatzteile.ok`. Drehsymmetrische Wiederholungen werden zu einem Befund mit Anzahl zusammengefasst |
| `ema_purge.py` | Removes degenerate C3D4 tets from the CalculiX `.inp` so `ccx` stops refusing meshes over a handful of flat tets in the thin iron bridges. Exists **twice**: as a module and as `_STANDALONE` text spliced into the generated FreeCAD script (no import possible there) — `test_rotorcheck.py` pins the two together. Refuses to touch the file if >5 % of tets are flagged (that pattern means a parser glitch, never a real mesh) |
| `freecad_runner.py` | FreeCAD subprocess wrapper + marker parsing + generic FEM script builder |
| `ema_analysis.py` | 2D-FDM EM field solver + analytical performance (torque, EMF, saliency, d/q currents). **`eckdrehzahl(geom, b_gap_t, v_dc)` ist die EINE Quelle der Eckdrehzahl** (seit 15.09.2026): sie entstand vorher an vier Stellen verschieden — `estimate_dq_currents` rechnete sie inline, `server._rpm_base_von` hatte eine Abschrift, und `ema_pipeline` **erbte** sie aus der ersten Zeile der Bilder-Drehzahlliste (`sweep_rpms[0]`). Die letzte Fassung verstellte auf einem WLTP-Lauf den Eisenverlust um Faktor 0,20 und machte 98,9 % des ausgewiesenen Kupferverlusts zu einem Feldschwächstrom, den es nicht gibt. `ECKDREHZAHL_ERSATZ` ist der benannte Ersatzwert (stand dreimal nackt als `5000.0` da). S. `BEFUNDE.md`, 15.09.2026 |
| `ema_thermal.py` | 6-node lumped-parameter thermal network (steady + transient + per-cycle). **CFD-Kopplung (opt-in):** `conductances`/`run_thermal_analysis`/`solve_transient_series` nehmen `htc_oil`/`wetted_area_m2` (aus `ema_cfd`) → direkter Wicklung→Kühlmittel-Pfad `G_w_cool` in `build_GA` + RHS an Knoten W; Default 0 ⇒ unverändertes Preset-Modell (`COOLING_PRESETS["oil"]["h_eff"]=2500`) |
| `ema_drivecycle.py` | Drive cycles (WLTP-3b, full-load, trailer, CSV) + drivetrain + energy integration. **Der Profilabschluss ist EINE Funktion** (`_profil_abschluss`, seit 15.09.2026): alle drei synthetischen Bauer legten `np.zeros(TOTAL_T + 1)` an und füllten die Phasen über `[t_start, t_end)` — der **letzte Abtastwert wurde nie beschrieben** und blieb 0, also −36 m/s² in einer Sekunde; die zweimalige Glättung mit `mode="same"` (nullgepolstert) verteilte den Sprung und machte ihn dadurch unauffällig, nicht kleiner. Gemessen kam daraus die **Momentenspitze einer ganzen Auslegung** (153,1 Nm bei t = 1800 s statt 45,3 Nm im Profil). Jetzt: letzten Wert füllen → randfortgesetzt glätten (`_glaetten`) → mit zulässiger Verzögerung **ausrollen** (`_ausrollen`, ein Zyklus endet im Stand) → auf `BESCHLEUNIGUNG_BAND` klemmen (`_rate_begrenzen`). Die Reihenfolge ist nicht beliebig: glättet man nach dem Ausrollen und setzt danach `v[-1] = 0`, reißt derselbe Sprung wieder auf. WLTP trifft die Sollstrecke danach besser als vorher (23,33 gegen 23,26 km Soll). **`FAHRZEUG_GRENZEN`/`fahrzeug_pruefen`** sind die eine Quelle für die Grenzen des Fahrzeugblocks — Überschreitungen werden **benannt**, nicht geklemmt (geklemmt sähe der Wert wie ein angenommener aus) und nicht abgewiesen (dann wäre ein bestehendes Projekt unrechenbar); das Feld `r_wheel_m` ist ein **Halbmesser** und hieß in `ema.html` bis dahin „Raddurchmesser". `cycle_energy` nimmt `rpm_max_zul` und liefert `speed_warning` — die Überlastprüfung sah bis dahin nur das Moment, und `overload_warning` wurde nirgends ausgegeben. Trailer is user-parametric: `trailer_mountain_cycle(max_grade_pct)` (steepest uphill = that grade %, slope arrays stored in **degrees**) + `trailer_vehicle(base, trailer_mass_kg, n_axles)`; the `/analyse` payload carries `trailer:{mass_kg,n_axles,grade_pct}` |
| `ema_compare.py` | Multi-project comparison overlays |
| `ema_report.py` | LLM → Markdown → pandoc → pdflatex PDF report (standard + agentic modes). Embeds project images via `[BILD:key]` placeholders → `insert_images` (`build_context` `pairs`); the EM section features the FDM field maps `em_field` (Leerlauf) + `em_field_load` (Last) rendered by the pipeline's field stage to `charts/em_field*.png`, plus `airgap`/`em_curve`. Unknown keys (legacy projects without an image) are stripped cleanly; for an old project, re-run the **field** stage (Stufen nachrechnen) to generate them. **Formatting:** the prompt asks for LaTeX math (`$…$` inline, single-line `$$…$$` display — `_normalize_paragraphs` treats `$$` lines as structural so they aren't merged); `render_pdf` injects `_report_header.tex` (`ragged2e` document-wide → left-aligned, fixes the "1–2 words per line" justified-stretch around long unit/formula tokens; `float`+`[H]` to pin figures); `_strip_md_tables` is applied to standard + agentic output too (local models emit malformed centered pipe-tables). **NO numeric values in the prose** (the local model routinely mis-assigns them → nonsense): the standard + agentic single-project reports inject a comprehensive deterministic `[TABELLE:kennwerte]` (`_single_md_tables`, grouped by domain) right after the summary, the prompt demands QUALITATIVE prose + symbolic-only formulas, and `_strip_value_numbers` removes any straggler number+unit token (keeps the unit, inserts `…`; material codes like `M270-35A`/`N52` are protected). `_strip_value_numbers` also runs inside `_clean_prose` so the comparison/agentic comparative prose is value-free too. **3D-Feld in BEIDEN Einzelberichten:** when `results["em3d"]` exists, both `generate_report` and `generate_report_agentic` call `_ensure_em3d_section` (own bebilderter „3D-Magnetfeldvalidierung (Elmer FEM)"-Abschnitt + `em3d_*` images) and `_single_md_tables` adds the 2D-vs-3D table — so a 3D run on the active project always surfaces in the PDF (the old `…_em3d`-subproject split that hid it is gone now that em3d is project-bound). **Spritzöl-Kühlung im Bericht (analog):** when `results["oilspray"]` exists, `build_context` zieht `ctx["oilspray"]` (Benetzungs-Proxys + `oil_coverage`/`oil_wetting`/`oil_droplets` charts), both generators call `_ensure_kuehlung_section` (own qualitativer, scope-ehrlicher „Spritzöl-Wickelkopfkühlung"-Abschnitt + Bilder) and `_single_md_tables` adds a cooling-proxy table — so a 💧-Lauf auf dem aktiven Projekt landet ebenfalls im PDF |
| `ema_chat.py` (Route `/chat`, `/recherche`, `/project/<id>/gespraeche`) | **Ueber die Ergebnisse reden — und nachschlagen lassen.** Der Chat erdet auf einer `_machine_datasheet(meta)`-Spezifikation plus RAG (`_rag_doku`, Projekt-Store zuerst, dann die globale Basis) und kompaktiert `results.json` (`_compact` streicht base64, Frames und lange Zahlenreihen, 1 MB -> wenige kB). Drei Maengel fielen erst auf, als jemand ihn benutzen wollte, um ein Ergebnis zu BEZWEIFELN, und alle drei sind behoben (12.09.2026): **(1) Der Verlauf lebte nur im Browser** — ein Neuladen loeschte das Gespraech, und im Projekt stand davon nichts; jetzt anhaengend unter `<projekt>/gespraeche/<kennung>.jsonl` (eine Datei je Gespraech, damit zwei Fragestraenge nebeneinander stehen koennen), und `/chat` zieht ihn nach, wenn der Browser keinen schickt. **(2) Er sah sechs handverlesene `results`-Zweige** — em3d, Getriebe, Parameterstudien, Sicherheitsbefund und vor allem die **Herkunft** je Kennzahl kamen darin gar nicht vor, auf „woher kommt diese Zahl?" gab es keine Antwort; jetzt ist der **Steckbrief** die Grundlage (`_projektgrundlage`, dazu `AUFTRAG.md`), und die Aufforderung verlangt die Herkunft ausdruecklich mit — gemessen antwortet er darauf jetzt „0,63 T, Herkunft analytisch (geschlossene Formel, kein Feldlauf)". **(3) Er konnte nichts nachsehen** — jetzt eine kleine, bewusst nur **lesende** Werkzeugschleife (`suche`, `hole`, `steckbrief`, `aehnlich`) ueber das Format `WERKZEUG: <name> <argument>`. **Drei Dinge daran sind nicht beliebig:** der Aufruf zaehlt nur, wenn er (nahezu) die GANZE Antwort ist — sonst loeste ein Modell, das seinen eigenen Aufruf bloss erklaert, ungewollt eine Suche aus; ein gescheitertes Werkzeug ist ein ERGEBNIS und keine Ausnahme (das Modell soll erfahren, dass die Seite nicht erreichbar war, statt in eine leere Antwort zu laufen); und kommt das Modell aus der Schleife nicht heraus, wird das GESAGT statt die rohe Protokollzeile hinzustellen — ein oertliches Modell ist im Werkzeugaufruf unzuverlaessig, und das ist das Schlechteste von beidem. Alles RECHNENDE fehlt hier mit Absicht: ein Pipelinelauf dauert Stunden, und der Knopf **„🔬 nachpruefen lassen"** gibt die Frage samt stehendem Auftrag („pruefe das nach, nenne die Belege, erfinde nichts") an einen Agentenkopf — laeuft schon einer, als Zwischenruf (`merken`) statt als zweiter Start. **Und die Antwort wird nachgeprueft:** `deckung_pruefen` laesst `ema_beitrag.ungedeckte_zahlen` ueber sie laufen (runden ist gedeckt, erfinden nicht) — eine Bitte an ein Sprachmodell ist keine Zusicherung. Zwei Messungen daran: Werkzeugergebnisse gehoeren ins Material (was das Werkzeug GELIEFERT hat, ist gedeckt, sonst waere die Pruefung genau dort blind, wo sie am meisten taugt), und eine **Projektkennung ist keine Behauptung** — `20260908_103936` zerfiel in `20260908` und `103936` und wurde als erfundene Zahl gemeldet; eine Pruefung mit sechs Falschmeldungen je Projektliste wird ignoriert, und dann faengt sie auch die echte nicht mehr. `/chat` nimmt jetzt `project_id` statt am global aktiven `_state` zu haengen: wer in einem zweiten Reiter umschaltete, verschob den Gegenstand des Gespraechs unter der Hand. `/recherche` ist die fehlende Route zu `ema_recherche` (es gab es laengst, aber nur ueber einen Agentenkopf erreichbar); was daraus kommt, ist **Fremdtext und keine Zahl**. Test: `test_chat_werkzeuge.py` |
| `ema_optimize.py` | LLM-steered target-value optimisation. **Der Bewerter kennt seit dem 17.10.2026 die MASCHINENART** (`_perf_der_art` in `_eval_geom`, `_gate_laeufer` in `_baubar`). Gefragt als „greifen die parameterstudien auch bei reluktanz, synchronmaschine, gsm und eesm?" — sie griffen, und gaben fuer jede Bauart die Kennwerte einer PSM aus. `ema_optimize` enthielt **null** Treffer auf `machineType`; gemessen am frischen Payload, nur `geom.machineType` umgestellt, kam fuenfmal Ziffer fuer Ziffer dasselbe heraus (`Kt` 0,0410 / `B_gap` 0,630), waehrend der Betriebspunkt der Art 0,041 / 0,052 / 0,018 / 0,052 / 0,0968 Nm/A sagt (PSM / ASM / SynRM / EESM / GSM): beim Reluktanzlaeufer war die Studie um Faktor **2,3 zu hoch**, bei der Gleichstrommaschine um **2,4 zu niedrig** — und man sah es nicht, denn eine Kurve mit falschem Niveau sieht aus wie eine Kurve. Ursache ist dieselbe wie am 20.09.2026 im Rasterer: `run_em_analysis` eicht auf `_analytical_Bgap`, und die rechnet aus `Br_NdFeB` und `magThick`. Die Pipeline hat dafuer seit jenem Tag `_perf_der_art`; dieser Kern rief sie nicht — jetzt ruft er **sie** und keine zweite Fassung daneben, und `perf_quelle` faehrt in den Kennwerten mit, damit sichtbar ist, woher Kt und B_gap kommen. **Zweiter Teil: das Tor der Art fehlte ebenfalls.** `_baubar` rief `rotor_layout_check`, also die Pruefung der **Magnettaschen** — ein Kaefig-, Schenkelpol- oder Ankerlaeufer hat keine, dort war `baubar = True` eine Aussage ueber etwas, das es nicht gibt (derselbe Fehler wie am 19.09.2026 in `cae_cli.py rotor-check`). `_baubar(geom, axial_mm, rpm_to)` ruft jetzt `_gate_laeufer`, und die **Drehzahl muss mit**: ohne `rpm_to` rechnet das Tor die Polbefestigung gar nicht, und ein 2-x-M6-Schenkelpol ging im ersten Anlauf als „baubar" durch. Gegengeprueft bei 20.000 1/min: Schenkelpol 467,7 kN je Pol (SF 0,16 statt 1,3), GSM 128,4 m/s gegen 40 m/s. Kosten ~1,5 ms je Punkt neben einem FDM-Lauf; die PSM bleibt Ziffer fuer Ziffer unberuehrt (`perf_quelle = "fdm"`). **Was NICHT mitwandert, steht in `perf_quelle`:** Verluste und Temperaturen kommen weiter aus `ema_thermal` auf dem PSM-Weg (Magnetwirbelstrom statt Kaefig-, Erreger- oder Buerstenverlust) und der Strom aus `estimate_dq_currents` (PSM-MTPA) statt aus `ema_asm.betriebspunkt`s `hypot(i_mag, i_q)` — fuer die ASM fehlt damit der Magnetisierungsstrom in `P_total`, fuer die GSM der Buerstenabfall (gemessen 1488,6 W gegen 793,9 W Ankerkupfer, also der groessere Posten). Das ist der naechste Schritt und keine Zusage; beide Haelften in `BEFUNDE.md`. Nebenbefund: der GSM-Zweig von `_gate_laeufer` wirft noch nacktes `RuntimeError` statt `AuslegungReisst`, die Kette `server._run` → `e.wege` → Knoepfe bedient die Gleichstrommaschine also nicht — `_baubar` liest beide Formen als Nein. Test: `test_maschinenart.py` (144). **Das Layouttor sitzt im gemeinsamen Bewertungskern** (`_baubar` in `_eval_geom`, seit 13.09.2026): `_violation` kannte nur die vom Menschen gesetzten Kennzahl-Grenzen und **keine geometrische Zulaessigkeit**. Weil `_analytical_Bgap` die Polbedeckung als `n_legs*magWidth/pole_pitch` rechnet — ein VERHAELTNIS —, waechst sie weiter, wenn die Magnettaschen benachbarter Pole einander schon durchdringen: **die Zielgroesse belohnte das Unbaubare**. Gemessen an einer 305-mm-Maschine stieg Kt von 0,314 am letzten baubaren Punkt auf 0,401 jenseits des Tors (+28 %), und eine Suche auf `max Kt` haette genau den Rotor mit ueberlappenden Taschen zum Sieger erklaert. Der Deckel `alpha_i <= 0,92` rettet das nicht verlaesslich — er faellt je nach Geometrie vor oder nach das Tor. Jetzt rangiert `baubar is False` wie eine unerreichbare Auslegung (1e8: unter jeder gueltigen Loesung, ueber einem echten Fehler), und weil die Pruefung im **geteilten** Kern sitzt, sehen sie Parameterstudie, Zielwertsuche und Magnet-Feinschliff zugleich statt eine von dreien. Kosten: reine 2-D-Algebra neben einem FDM-Lauf. S. `BEFUNDE.md`. `evaluate_fast` scores a candidate WITHOUT FreeCAD/FEM (EM at low N + analytical Kt/torque + steady LPTN thermal + analytical struct sweep + analytical mass, ~0.5 s). Its inner geom→metrics core is factored into **`_eval_geom(geom, axial, mats, op, …)`** (works for ANY `magShape` incl. `"custom"`); `evaluate_fast` = `_apply_params` (parametric `FREE_PARAMS`) then `_eval_geom`. The per-magnet optimiser (`ema_design_optimize`) reuses `_eval_geom`/`_fitness`/`_violation`/`_ollama_chat`/`_extract_array`. `optimize(spec)` seeds + lets the LLM propose batches over `FREE_PARAMS`, deterministic clamp + feasibility/fitness pick the best feasible design. Served by `POST /optimize` (threaded, `_opt_state`, body factored into `_optimize_body`) + `GET /optimize/status` + `GET /optimize/meta`; UI is the `🎯 Zielwertoptimierung` modal (Berechnung tab / `#optimize`). "Übernehmen" applies the best params to the form for a final full pipeline run. **Als Job:** „➕ Warteschlange" (`queueOptimize`, Job-Typ `optimize` → `_exec_optimize`) reiht die Optimierung server-seitig ein (läuft bei geschlossenem Browser); das Ergebnis liegt in `_opt_state`, der Jobs-Knopf „🎯 Ansehen" (`openJobOptimize`) öffnet das Modal + rendert es |
| `ema_paramstudy.py` | **Parameterstudie bei fester Drehzahl**: `run_study(payload, param, lo, hi, steps=100, rpm)` sweeps ONE `ema_optimize.FREE_PARAMS` parameter x→y in N steps at a fixed speed and plots EVERY result metric over the parameter (small-multiples grid). Reuses `ema_optimize.evaluate_fast` (FreeCAD/FEM-free, geometry varied per step), so 100 points cost ~50 s. Served by `POST /param_study` (threaded, `_study_state`, body factored into `_param_study_body`) + `GET /param_study/status`; UI is the **„📈 Parameterstudie"** panel (Berechnung tab) — parameter dropdown filled from `/optimize/meta`. **Als Job:** „➕ Warteschlange" (`queueParamStudy`, Job-Typ `param_study` → `_exec_param_study`) reiht die Studie server-seitig ein; das Ergebnis liegt in `_study_state`, der Jobs-Knopf „📈 Ansehen" (`openJobStudy`) öffnet Tab ④ + rendert es (`_studyRenderDone`). **Custom (Designer/KI) designs:** `run_study` honours `geom.customLegs` (they ride through `evaluate_fast` unchanged), so the Designer-Tab button **„📈 Parameterstudie für diesen Entwurf"** (`dsnParamStudy`) runs the same study on the drawn geometry; the UI then restricts the dropdown to the geometry-effective params (`_CUSTOM_STUDY_PARAMS` = axial/airgap/slotDepth/p/magGap — magnet-shape params are no-ops on freehand magnets) and shows a banner (`_studyDesignPayload`, reset via `dsnClearStudyDesign`) | **Jede Studie liegt in ihrem EIGENEN Ordner** (`studie_anlegen`/`ablegen`/`liste`/`laden`/`loeschen`): bis zum 12.09.2026 schrieben ALLE Studien in denselben Ordner (`server.STUDY_FIELD_DIR`), und `_render_field_series` raeumte ihn zu Beginn jedes Laufs leer — die zweite Studie loeschte Bilder und Video der ersten. Schlimmer: das Ergebnis selbst (Zahlen, Diagramm, CSV) lag ueberhaupt nur im Serverspeicher (`_study_state`), war nach einem Neustart weg und liess sich nie wieder ansehen; aus der Sicht dessen, der davorsitzt, ist „gerechnet, aber nicht auffindbar" dasselbe wie „nicht gerechnet" (derselbe Befund wie bei den Agentenlaeufen vor `/agent/laeufe`). Jetzt `<projekt>/parameterstudien/<zeit>_<parameter>/` — bzw. `~/cae_projekte/_paramstudy/` ohne gebundenes Projekt — mit `studie.json` (schlank, ohne base64), `studie.csv`, `verlauf.png`, den Feldbildern, `anim.mp4` **und dem Payload**, aus dem sie gerechnet wurde (ohne die Geometrie ist eine Kurve eine Behauptung). `csv_text` ist die EINE CSV-Quelle fuer Download und Ablage — sie stand vorher ein zweites Mal in `server.param_study_csv`. **Jeder Punkt sagt, ob er BAUBAR ist** (seit 13.09.2026): die Studie fragt ueber `ema_optimize._baubar` das Layouttor und fuehrt `baubar` je Schritt mit — rotes Band im Diagramm, Spalte in der CSV, Hinweis mit dem ersten Grund und dem Schwellwert. Anlass war eine gemeldete Polpaar-Studie, in der `B_gap` **exakt linear mit p** stieg (0,084 bis 0,675 T, `B_gap/p` auf vier Stellen konstant) und `Kt` **exakt mit p^3** — kein Befund ueber die Maschine, sondern die Polbedeckung `magWidth/pole_pitch`, die mit p waechst, waehrend `magWidth` steht: ab p = 7 ueberlappen die Taschen benachbarter Pole (bei p = 8 um 1,25 mm, Stegbreite −1,253 mm), und ausgerechnet diese beiden Zeilen trugen Temperaturen (440 °C gegen 80 °C Magnetgrenze). **Abgebrochen wird die Kurve NICHT** — eine Studie soll zeigen, WO die Grenze liegt, und ein abgeschnittenes Ende sagt nicht warum. S. `BEFUNDE.md`. **`deutungsfalle` — das Gegenstueck zu `wirkungslos_grund`** (13.09.2026): dort steht eine Kurve still und sieht nach einem Rechenfehler aus, hier steigt sie steil und sieht nach einem Gewinn aus, der keiner ist. Gemessener Fall ist die **Polzahl**: das Modell rechnet mit einer Windung je Nut, also waechst der angezeigte `Kt` mit **p²**, ohne dass sich an der Maschine etwas aendert. Bei konstant gehaltener Polbedeckung steht `B_gap` exakt still (0,6747 T auf vier Stellen ueber p = 1…8) und Kt steigt um Faktor 64; mit `ema_asm.k_norm = pi*k_w*N_ph/p²` zurueckgerechnet ist der physikalische Kt **exakt konstant** (ungerundet 0,118232 Nm/A fuer jedes p) — das klassische Ergebnis. **Saettigung kann darin ohnehin nicht stecken:** `_analytical_Bgap` hat keinen Eisenterm, der FDM ist linear (`MU_R_IRON = 500`), und der Saettigungsdurchgang wirkt nur im Anzeigepfad. Der reale Effekt steht daneben und ist exakt aus der Flusserhaltung: Fluss je Pol ~ 1/p (8,687 → 1,448 mWb ueber p = 2…12), noetige Jochhoehe 19,3 → 3,2 mm bei 1,5 T, also 84 % weniger Rueckeneisen — nur loest das Werkzeug es nicht von selbst ein. Und die Saettigung verschwindet nicht, sie WANDERT: die Stege zwischen benachbarten Taschen werden schmaler (22,19 → 3,46 mm ueber p = 4…10) und tragen die Last; die Richtung ist im FDM sichtbar, die Hoehe **nicht belastbar** (Rotorwerte wandern ueber N = 300/420/700 um Faktor 1,18…2,76, nicht konvergiert — deshalb steht dort keine Tesla-Zahl). S. `BEFUNDE.md`. **Wellendurchmesser und Wellenbohrung als Studienparameter** (`shaftD`, `shaftBore`, seit 12.09.2026) — mit dem Merker `haelt_magnete`. Der ist nicht Kosmetik: `ema_topology._common` rechnet `r_pos = r_shaft + (r_rot - r_shaft) * magDepthRel`, die Magnetlage ist also RELATIV zwischen Welle und Rand. Waechst die Welle, wandert der Sitz zwangslaeufig mit — gemessen in `pocketMode="position"` bei JEDER Bauform, im Wandmodus noch bei Speiche, Bar und PMa-SynRM. Eine Wellenstudie zeigte damit die Summe aus zwei Aenderungen, von denen man nur eine wollte. `ema_optimize.magnete_halten` rechnet deshalb die relative Lage gegen die neue Welle zurueck, sodass der ABSOLUTE Sitzradius stehen bleibt. **Ein erster Entwurf fror die Schenkel statt dessen als `customLegs` ein — das war falsch** und faellt nur auf, wenn man nachmisst: fuer `custom` kennt `estimate_saliency` kein Salienzband und `_analytical_Bgap` summiert anders, am selben Ausgangspunkt kamen bei U 0,711 statt 0,630 T heraus und bei der Speiche 0,469 statt 0,551 T; die Studie haette den Modellwechsel gezeigt statt der Welle. **Wo es nicht geht, wird es gesagt:** bei Speiche und Bar spannt der Magnet den Ringraum zwischen Welle und Rand aus, eine dickere Welle MUSS ihn kuerzen — und wo der Sitz innerhalb der neuen Welle laege (gemessen ab shaftD 120 mm bei 58,7 mm Sitzradius), ebenso. Gemessen an der V-Form ueber 30…110 mm: Kt und B_gap stehen still, nur die Masse bewegt sich. Test: `test_paramstudy.py`. **`wirkungslos_grund` benennt flache Kurven:** in einer Testreihe ueber alle elf Parameter (15 Schritte je Studie) lieferten VIER eine vollkommen flache Kurve, und an der Kurve war nicht zu erkennen, ob die Auslegung unempfindlich ist oder das Werkzeug nichts tut — gemessen war es dreimal das Zweite: `magDist`/`magDepthRel` sind im **Wandmodus** (`pocketMode="wand"`, die Vorgabe von `--frisch`) ABGELEITETE Groessen und als Eingabe wirkungslos, `magAsym` gilt nur fuer `magShape="vasym"`; `magGap` bewegt die Tasche, aber nicht die analytischen Kennzahlen. Eine flache Kurve ohne Begruendung sieht wie ein Rechenfehler aus und ist keiner (dasselbe Argument, aus dem `ema_paarvergleich` „bewegt NICHT: alles" ausdruecklich hinschreibt). **Berichte — einzeln und ueber die Reihe.** Den Studienbericht gab es schon, aber nur ueber die ZULETZT gerechnete Studie: er las `_study_state["result"]`, lag also im Serverspeicher und war nach einem Neustart nicht mehr erzeugbar. Weil die Ablage den **Payload mitfuehrt**, braucht ein Bericht ueber eine abgelegte Studie gar keinen Serverzustand mehr — `laden()` liefert Zahlen, Diagramm, Feldbilder und Entwurf. `generate_paramstudy_report` schreibt jetzt in den **Studienordner** (`parameterstudie.pdf`, neben die Zahlen, aus denen er entstand); `liste()` meldet ihn als `bericht`. **Neu ist der REIHENbericht** (`ema_report.generate_studienreihe_report` ueber `ema_paramstudy.reihe_auswerten`/`reihe_chart`): eine einzelne Studie sagt, WIE ein Parameter wirkt — die Reihe sagt, welcher ueberhaupt zuerst anzufassen ist, und das ist die Frage, die vor der Auslegung steht (dasselbe Argument, aus dem `ema_paarvergleich` neben den Paaren die Spannweite je Achse ausgibt). Drei Dinge daran sind nicht beliebig: **(1)** Die Rangliste zeigt Spannweite UND **Faktor** — die relative Spanne ist immer definiert, saettigt aber gegen 100 %, ein Faktor 3 und ein Faktor 143 saehen darin beide nach „fast alles" aus (gemessen an der Polpaar-Achse: 99 % und x143 gegen die Baulaenge mit 66 % und x3). **(2)** Sie prueft ueber `ema_projekt.payload_marke`, ob alle Studien vom **selben Entwurf** ausgehen — Spannweiten verschiedener Maschinen gegeneinanderzustellen ist keine Rangliste, und man sieht es den Zahlen nicht an; ist es nicht so, steht es als Vorbehalt im Bericht statt in einer Fussnote. **(3)** Eine flache Kurve MIT Begruendung ist geklaert, eine ohne ist **offen** und wird als solche gemeldet — „bewegt nichts" ohne Grund ist kein Ergebnis. Der Kopf nennt die Maschine in EINER deterministischen Zeile (`_maschine_zeile`) und ausdruecklich NICHT ueber `ema_chat._machine_datasheet`: das ist ein Datenblatt fuer die AUFFORDERUNG, es beginnt mit „als verbindliche Spezifikation behandeln" und fuellt Fehlendes mit „?" — im ersten erzeugten Reihenbericht stand genau diese Anweisungszeile im Fliesstext. Prosa wie ueberall hier qualitativ und zahlenfrei, Tabellen deterministisch. Der Reihenbericht liegt eine Ebene ueber den Studien (er gehoert keiner einzelnen). Server: `/param_study/gespeichert(/<kennung>(/csv|/video|/delete|/bericht(/download)))`, `/param_study/reihe/bericht(/download)`, UI-Karte **🗂 Gespeicherte Studien** im Berechnungs-Tab. Test: `test_paramstudy.py`
| `ema_design_ai.py` (KI-Auslegung) | **KI entwirft komplette Maschinen aus einer Beschreibung** (Designer-Pfad). `design_variants(brief, n=3, model)` → list of full designs: parametric scalars (via `ema_text2ema.SCHEMA`+`_validate`) **plus** a freehand HALF-pole `magnets`/`barriers` layout in canvas format (`{r,off,ang,len,thick,pol}` / `{pts,width}`, pol-local mm) **plus** `begruendung`. RAG-grounded on the WHOLE shared knowledge base (`ema_rag.context_for(..., category=None)`) — the base is deliberately not partitioned (`ema_rag.py:31-35`); the former `category="maschinen"` filter matched no document at all, so the grounding was silently empty. **Robustness:** the local LLM call uses Ollama **`format:"json"`** (otherwise the combined schema's JSON is frequently broken — decimal commas, comments) + a lenient `_extract_obj` (strips `//`/`/* */` comments + trailing commas). `_validate_layout` clamps every magnet inside the rotor (true fit-length via the quadratic, NO 5 mm floor — magnets that cannot fit are dropped), **keeps everything in the half pole** (magnet offset ≥0, barrier points clamped to y≥0), **drops magnets that overlap an already-kept magnet** (`_obb_overlap` SAT on the rotated rectangles, `_MAG_MAG_CLEAR` gap — any count is fine, 1 pole-sized or many small, just no intersection; the d-axis mirror is deliberately NOT checked so a V/U arm may sit next to its own reflection) and **drops flux barriers that overlap a magnet** (`_polyline_hits_magnet` samples each slot polyline against every magnet AND its d-axis mirror, clearance `BARRIER_MAGNET_CLEARANCE_MM` + half the slot width — a barrier carved through a PM is nonsense geometry; the LLM prompt also forbids it); if the freehand layout is empty/unusable, `_legs_to_canvas(_params_to_geom(params))` synthesises a valid half-pole from the parametric topology (`magnet_legs`) so a drawable design ALWAYS results (`fallback:true`). **Qualitäts-Vorsortierung + Regenerierung:** jeder Entwurf wird sofort FreeCAD/FEM-frei bewertet (`_quick_eval` → `ema_optimize._eval_geom` auf der gespiegelten Custom-Geometrie + dieselbe Heuristik wie `ema_training.auto_label` → `verdict` gut/schlecht); fällt er **„schlecht"** aus, generiert `design_variants` mit gezieltem Mängel-Feedback einen neuen (bis `max_regen`=2 Nachversuche je Slot, `_gen_one` mit Parametrik-Fallback), nimmt den besten Versuch (`_quality_score`: gut>unbekannt>schlecht, dann B_gap) in `variants` (mit `quality`-Urteil) und sammelt die verworfenen in `rejected`. Return: `{variants, rejected, regenerated, rag_used, model}`. The per-slot generate→presort→regenerate loop is factored into **`_gen_slot(... post_fn=None)`**. **Bereichs-/Zufalls-Entwurf (the UI's only generator now):** `design_variants_ranged(ranges, n, …, brief="")` samples statorOD/axialLen/shaftD **and the air gap** from the user's von–bis ranges per variant (air gap clamped to `AIRGAP_RANGE`=0.5–3 mm), prepends the optional `brief` to each variant's task, **hard-forces** the dims via `_apply_ranged_dims` (statorID/rotorOD derived from the gap, **bore capped at `STATOR_SPLIT`·OD so the stator keeps a real wall for slots+back-iron instead of becoming a sleeve**, `slotDepth` set from that wall, magnets re-clamped) while the LLM fills the rest + draws magnets/barriers, and pins the eval to the fixed speeds `RANGED_RPM_LIST=[1000,5000,15000,20000]` (returned as `rpm_list`). Served by `POST /design_ai` (Body `{brief,n,model?,max_regen?}`) + `POST /design_ai_ranged` (Body `{ranges,n,model?,max_regen?}`), both threaded on `_design_state` + `GET /design_ai/status` |
| `ema_design_optimize.py` (Per-Magnet-Optimierung) | **Fine-optimises the DRAWN magnet coordinates** of a custom design (vs `ema_optimize` which varies global parametric fields). Vector = per master-leg `{r,off,ang,len,thick}` + barrier widths, bounds from rotor geometry. `_apply_vec` rebuilds master magnets → `ema_design_ai._validate_layout` (re-clamps) → `_mirror_legs`/`_mirror_barriers` (d-axis mirror, identical to `dsnBuild`, with **dedup** of coincident legs) → `magShape:"custom"` geom → `ema_optimize._eval_geom`. Pole symmetry preserved (only the master half-pole is perturbed, mirror regenerated per candidate). `optimize_custom(spec)` reuses the `ema_optimize` loop/fitness/LLM-propose. Served by `POST /design_optimize` (threaded, `_design_opt_state`) + `GET /design_optimize/status`; result's `best_magnets` drawn back onto the canvas |
| `ema_rag.py` | **Lokale Wissensbasis (RAG)** unter `~/cae_projekte/_rag/index.json`. EINE Basis, pro Dokument eine **Kategorie** `maschinen` (Referenzmaschinen → `ema_text2ema.derive`) oder `doku` (Doku → `ema_chat`). Embeddings über Ollama `/api/embeddings` (`nomic-embed-text`), Chunking ~900 Zeichen/150 Überlappung, Retrieval = Cosine (numpy). `add_text`/`add_file` (txt/md/csv direkt, **PDF via `pypdf`**), `search(query, category, k)`, `context_for(query, category)` (Prompt-Injektion), `list_documents`/`delete_document`/`stats`. Beide Konsumenten injizieren **best-effort** (ohne Ollama/Embeddings läuft alles weiter ohne Kontext). **Pro-Projekt-Store:** alle Funktionen nehmen ein optionales `store_dir` (None = globale Basis, sonst `<dir>/index.json`) → die Projektakte legt unter `<projekt>/rag/` einen eigenen Store an; `context_for_project(query, project_dir)` fragt Projekt-Store zuerst + globale Basis gemerged ab (genutzt von `ema_chat` mit `project_dir`). Server: `/rag/list`, `/rag/add`, `/rag/upload`, `/rag/delete/<id>`, `/rag/search` (global) + `/project/<id>/rag*` (pro Projekt, s. `ema_projekt`); UI: **„📚 Wissensbasis"**-Modal (Geometrie-Tab / `#rag`) + Projektakte-Panel |
| `ema_text2ema.py` | Text → parameter set **and the single source for the parameter vocabulary** (`SCHEMA`, served by `/param_schema` to the parameter table and `cae_cli --set`). Each spec carries `geom: True/False` (which payload level the key belongs to — previously a second, hand-kept set in `server.py:/param_schema`, so a new key could be known to the schema and unknown to the payload builder) and optionally `adv: True` (Feinparameter: skipped by `_prompt` and `_validate`, so Text→Auslegung keeps emitting exactly the 26 main keys, but fully validated for the table and the CLI). `kind` is `num` / `enum` / `bool`. `derive(description)` asks the LLM to fill the non-`adv` `SCHEMA` fields, then `_validate` clamps every value to its range/enum and enforces radial ordering (statorOD>statorID>rotorOD>shaftD>shaftBoreD, ~0.7 mm air gap, slots≈6·p) so the result always loads. Served by `POST /text2ema`; UI is the `🧠 Text → Auslegung` modal (Geometrie tab / `#text2ema`) → "In Formular übernehmen". **RAG:** retrieves `maschinen`-category reference machines from `ema_rag` and injects them into the prompt (returns `rag_used`); no web yet |
| `ema_experts.py` | Agentic report mode: parallel per-section LLM expert agents. `run_expert_agents` (experts on ONE project) + `run_expert_agents_compare`/`assemble_expert_section_compare` (the SAME experts judge ALL variants **comparatively** with Vor-/Nachteile je Variante — used by the agentic comparison report). **8 experts registered, 2 conditional:** the 6 always-on (em_feld/kennlinien/luftspalt/festigkeit/temperatur/fahrzyklus) plus a dedicated **3D-Magnetfeld expert** (`em3d`, selector `_em3d_data`, `condition` = `results["em3d"]`) and a **Kühlungs expert** (`kuehlung`, selector `_kuehlung_data`, `condition` = `results["oilspray"]` — Spritzöl-Benetzungs-Proxys im LPTN-Kontext, scope-ehrlich: kein Wärmeübergang). Each expert may carry a `condition(results, meta)`; `run_expert_agents` runs only the experts whose condition holds (compare: if ANY variant satisfies it), so the em3d/kuehlung sections appear only when the run exists. The EM-Feld expert is now purely 2D-FDM (its 3D slice moved to the em3d expert). `_EXPERT_IMAGES` maps each expert→charts (em_feld: airgap/em_field/em_field_load; em3d: em3d_airgap_2d3d/em3d_endeffect/em3d_field3d/em3d_slice_mid/em3d_model_iso; kuehlung: oil_coverage/oil_wetting/oil_droplets — only rendered when the chart files exist) |
| `ema_training.py` | Fortlaufendes **LLM-Trainingsfile** (`~/cae_projekte/_training/dataset_sft.jsonl`, instruction/input/output JSONL). `run_pipeline` ruft nach dem Speichern `ema_training.upsert(project_id, meta, results)` auf (label=null) — **upsert per project_id** (kein Duplikat beim Nachrechnen). `instruction` = `ema_chat._machine_datasheet(meta)` (Geometrie+Material); für **KI-Entwürfe** stellt `build_instruction` die natürliche-Sprache-Aufgabe (`meta["design_brief"]`, durchgereicht aus dem `/analyse`-Payload) voran → echte „Beschreibung→Entwurf→Kennwerte"-SFT-Paare; jede Zeile trägt `design_source` ("ki"/"hand"). `output` = Kennwert-Text aus `results["summary"]`. **Einheitliches Schema:** jede Zeile trägt exakt `RECORD_KEYS` (project_id/timestamp/design_source/instruction/input/output/label/label_source/auto_label/auto_reasons/comment/rated_at/metrics/images); `_write_all` zieht beim Schreiben **jede** Zeile über `_normalize` auf dieses Schema (Altzeilen werden so beim nächsten Schreibvorgang migriert). **Vorsortierung:** `auto_label`/`auto_reasons` (Heuristik) werden **immer** mitgeschrieben; **KI-Entwürfe** (`design_source=="ki"`) werden direkt mit dem Heuristik-Label vorsortiert (`label_source="auto"`), Hand-Entwürfe bleiben `label=null`. `set_label(pid, "gut"/"schlecht", comment)` setzt das Label manuell (`label_source="user"`, vom Ergebnis-Tab) und bleibt beim Nachrechnen erhalten (überschreibt die Auto-Vorsortierung). `stats()` zählt zusätzlich `n_user_rated`/`n_auto_rated`/`n_ki`. **Bilder:** jede SFT-Zeile führt `images:[{key,title,path}]` mit (projekt-relative Pfade in `~/cae_projekte`, NICHT base64 — `IMAGE_PAIRS` spiegelt `ema_report.build_context` pairs, nur deterministische Charts, keine Animations-Frames). `export_vlm()` erzeugt zusätzlich `dataset_vlm.jsonl` (EIN Eintrag je Bild im messages/content-Format mit absolutem Bildpfad, fürs Vision-Finetuning) — wird nach jedem `upsert`/`set_label` mitgeführt. Endpoints `POST /training/vlm/export`, `GET /training/vlm/download` |
| `ema_auftrag.py` (Verb `auftrag`, Route `/project/<id>/auftrag`) | **`AUFTRAG.md` — die ABSICHT eines Projekts, fortschreibbar.** Drei Dokumente mit drei Lebensdauern, und keines ersetzt ein anderes: `AGENTS.md` traegt die **Regeln** (eine Quelle, nie kopiert), `AGENTS.projekt.md` die **Fakten** des Laufs (bei jedem Agentenstart neu erzeugt, kann also nicht driften), und `<projekt>/AUFTRAG.md` die **Absicht** — Ziel, Randbedingungen, Entscheidungen samt Begruendung, offene Punkte, Verweise. Die dritte fehlte: `design.brief` ist EIN Feld aus der Maske, und warum eine Entscheidung so und nicht anders fiel, stand allein im Gespraech — also nirgends, sobald das Fenster zu war; der naechste Lauf faengt die Begruendungen von vorn an und geht einen schon verworfenen Weg ein zweites Mal. **Vier Entwurfsentscheidungen, jede gegen einen konkreten Fehlerfall:** (1) `anlegen` ist **idempotent wie `ema_projekt.init`** — eine vorhandene Datei wird nicht angefasst, sie kann von Hand geschrieben sein, und eine Vorlage darueber waere der eine Schreibvorgang, der Text vernichtet statt welchen hinzuzufuegen. (2) Es gibt **kein `ersetzen`**: `ergaenzen` haengt einen datierten Eintrag unter seinen Abschnitt, eine ueberholte Entscheidung wird als ueberholt vermerkt, nicht getilgt (dieselbe Haltung wie `ema_projekt.zurueck`, das die Geschichte ausdruecklich nicht umschreibt). (3) Abschnitte werden **erkannt, nicht gezaehlt** — wer von Hand umsortiert oder einen eigenen einfuegt, darf das; und der Schluessel (`offen`) trifft dieselbe Ueberschrift wie ihr Titel („Offene Punkte"), sonst entstuende ein zweiter, gleichnamiger Abschnitt und die Haelfte der offenen Punkte staende woanders (gemessen beim Bauen). (4) Ein unbekannter Abschnitt wird **angelegt statt der Eintrag verworfen**. Zwei Fallen im Kleinen: das Kopfmuster darf `\s*$` **nicht** benutzen (mit `re.M` frisst es die Leerzeilen nach der Ueberschrift, und dann steht bei jedem Anhaengen eine Leerzeile mehr da), und ein Platzhalter der Vorlage ist **kein Inhalt** — `ema_steckbrief._auftragsdatei` und die Maske filtern `_noch keine_` heraus, sonst liest man die Vorlage als Aussage. Angelegt wird er in **`ema_pipeline.create_project_dir`** (der einen Stelle, damit `/project/new`, `clone`, `import`, CAD-Vorschau und Pipelinelauf ihn bekommen; `/project/new` reicht Beschreibung und Schlagworte schon dorthin durch, statt die Vorlage hinterher zu flicken), ein **Klon erbt ihn** (er entsteht ja, weil dieselbe Aufgabe weiterverfolgt wird). Gelesen von `ema_agent.projektakte_schreiben` (**vor** dem Steckbrief — die Absicht vor den Fakten), `ema_steckbrief` (`auftragsdatei`, in `als_text` UND `als_markdown`) und der Maske. Die Route gibt die Abschnitte als **Liste** und nicht als Dict zurueck: Flask sortiert Dict-Schluessel alphabetisch, und dann stand „Ziel" in der Maske ganz unten, obwohl es in der Datei oben steht. Test: `test_auftrag.py` |
| `ema_ablage.py` (Verb `papierkorb`, Route `/project/<id>/papierkorb`) | **Der Papierkorb — die EINE Loeschstelle.** Geloescht wurde an rund einem Dutzend Stellen, jede fuer sich, jede endgueltig; gefragt hat **nur die Oberflaeche**, die Routen und Modulfunktionen fuehrten aus, was ihnen gesagt wurde (s. `BEFUNDE.md`). Zwei Regeln, und beide sitzen HIER statt in der Maske: **ohne `bestaetigt=True` passiert nichts** — der Aufruf gibt dann zurueck, WAS entsorgt wuerde und wie gross es ist, ist also zugleich die Rueckfrage (eine Zusicherung in einer Maske ist keine, sobald es einen zweiten Weg zur Funktion gibt, und hier gibt es immer einen: CLI, Route, Agentenkopf); und **entsorgt heisst verschoben** — nach `<projekt>/.papierkorb/<marke>/` (ein ganzes Projekt nach `~/cae_projekte/_papierkorb/`, eigene Funktion `projekt_entsorgen`, weil das die folgenreichste Loeschung im Werkzeug ist und nicht dieselbe Signatur tragen soll wie das Wegwerfen eines Diagramms), mit Journal, Zeile in `evolution` und `wiederherstellen`. Die Grenze wird am **aufgeloesten** Pfad geprueft (`realpath`), nicht an der Zeichenkette — `..` und Symlinks lassen sich sonst verstecken, dasselbe Argument wie in `ema_bericht._rel_ok`; die Projekt- bzw. Bestandswurzel selbst ist unantastbar. `wiederherstellen` **ueberschreibt nichts**: steht am Herkunftsort wieder etwas, landet es daneben und sagt es — der Rueckweg darf nicht selbst zur Loeschung werden. `endgueltig` ist die einzige Stelle, nach der etwas wirklich weg ist, und braucht ein zweites ausdrueckliches Ja. Umgehaengt: `/project/<id>/delete`, `delete_saved_run` (Oel/em3d/FluidX3D), `ema_bericht.loeschen` **und das Kappen der Fassungen**, `ema_paramstudy.loeschen`, `ema_ansichten.loeschen` (samt der `.json` mit den Einstellungen — ein Bild ohne seine Skala ist kein Messwert, auch im Korb nicht), das stille Loeschen des jeweils anderen `bericht*.pdf`. **Bewusst NICHT umgehaengt:** Frame-Ordner, `blendcache_oil`, Elmer-Netz, `eigener_satz`-Loeserdateien — Zwischenstaende, die bei jedem Lauf neu entstehen und den Platz davonlaufen liessen; sie bekommen statt dessen ueber `geraeumt()` eine Zeile in die Zeitleiste, still bleibt nichts. Die Marke zaehlt bei Kollision hoch wie `ema_projekt.knoten_setzen` (zwei Entsorgungen in derselben Millisekunde sind der Normalfall — schon das Kappen der Fassungen entsorgt mehrere in EINER Schleife —, und die Marke ist der Griff, mit dem zurueckgeholt wird), sortiert wird ueber `_marke_key` nach (Zeit, Nummer). Test: `test_ablage.py` |
| `ema_projekt.py` (Projektakte) | **Eine KI-lesbare Quelle der Wahrheit pro Projekt** (`<projekt>/project.json`, `schema_version:1`). Wird in `create_project_dir` **zuerst** angelegt (`init`, neue kwargs `origin`/`parent`) und **laufend** fortgeschrieben: `run_pipeline` setzt zu Beginn `status="rechnet"` und ruft am Save-Block (`ema_pipeline.py:~2275`, direkt nach `ema_training.upsert`) `record_run(...)` → hängt eine **Evolutionsstufe** an (`{ts,action,changed_inputs,key_metrics,note,ref}`, Eingabe-Diff via flachem geom.*-Vergleich, Kennzahlen via `ema_training.build_metrics`) und aktualisiert `datasheet`/`metrics`/`assets`/`design`/`inputs.payload`/`status`. Action = `analyse`/`recompute:<stages>`/`design_ai`. Weitere Schreibpunkte: Rating (`status=bewertet`+Stufe), Report (`status=berichtet`+`assets.report`). **Referenzen statt base64** (Charts als rel. Pfade, gespiegelt aus `ema_training.IMAGE_PAIRS`). **Backward-Compat:** `load_or_synthesize(dir)` rekonstruiert die Akte für Altprojekte aus `meta.json`+`results.json` (kein Pflicht-Migrationslauf), optional Lazy-Write-Back. Jeder Schreibvorgang **soft-fail** (atomar `os.replace`), `load` nutzt `setdefault` je Schlüssel. Felder: `status`(neu/rechnet/gerechnet/bewertet/berichtet/verworfen)·`tags`·`notes`(Entscheidungs-Log)·`lineage{parent,origin}`·`design`·`datasheet`·`inputs.payload`·`metrics`·`assets`·`evolution[]`·`links[]`(persistente Vergleichs-Verknüpfungen, einweg+selbstheilend via `resolved_links`)·`rag.docs[]`·`attachments[]`. Konsumenten lesen dieselbe Quelle: `ema_report.build_context` zieht `evolution`/`links`/`notes` (deterministischer Abschnitt **„Projektverlauf & Verknüpfungen"** via `_evolution_links_md`, nach der Prosa angehängt), `ema_chat` erdet auf `notes` + (bei Altprojekten) das synthetisierte Payload. Server: `/project/<id>/manifest`·`/meta`(Status/Tags/Notizen)·`/links`(GET/POST)·`/links/remove`·`/clone`(ganzes Verzeichnis klonen, `lineage.parent`, RAG mitkopieren — KEINE schweren Ergebnisse)·`/bundle`(Export `.emaproj`-Zip)·`/import_bundle`(Zip-slip-sicher → neues Projekt, `origin=import`)·`/rag`+`/rag/add`+`/rag/<doc>/delete`(**Pro-Projekt-RAG** unter `<projekt>/rag/index.json`)·`/attachments`(Anhänge → automatisch in die Projekt-RAG). UI: Galerie-Badges (Status/Abstammung/⚖Links/⟳Stufen) + **📁 Klonen**/**⬇ Bundle**/**📦 Import**, Ergebnis-Tab-Panel **🗂 Projektakte** (Status/Tags/Notizen + Evolutions-Timeline + Verknüpfungen + Projekt-RAG/Anhänge). **Lauf-Archiv (`lauf_archivieren`/`laeufe_liste`, seit 12.09.2026):** `knoten/<marke>.json` hielt den PAYLOAD jedes Laufs — also die Frage; die ANTWORT wurde bei jedem Lauf ueberschrieben, weil `results.json`, `meta.json` und die `charts/*.png` immer nur den letzten Stand tragen. Wer zwei Laeufe vergleichen wollte, hatte die Kennwerte (aus `evolution`) und die Eingaben (aus `knoten/`), aber kein einziges Bild und keine Zwischengroesse des aelteren — und das faellt erst auf, wenn man es braucht. `record_run` legt jetzt zusaetzlich `laeufe/<marke>/` an (results + meta + alle Diagramme + `lauf.json` mit dem Werkzeugstand), **unter derselben Marke wie der Knoten**, damit Frage und Antwort eines Standes zusammenfindbar bleiben. Nicht kopiert werden Animations-Frames (hunderte PNG, das Video ist ohnehin gebaut), VTU (hunderte MB) und CAD (liegt einmal vor). `verlauf_markdown` rendert die EINE Zeitleiste fuer Menschen — es kommt ausdruecklich **kein zweites Journal** dazu, `evolution` bekommt nur die fehlenden Ereignisarten (`auftrag`, `entsorgt`, `geraeumt`, `zurueckgeholt`). Route `/project/<id>/laeufe`. **Aehnliche Projekte (`aehnlich`, Verb + Route `/project/<id>/aehnlich`):** verknuepfen ging schon immer (`add_link`), aber die Kennung musste man WISSEN — bei 75 abgelegten Projekten verknuepft man dann, woran man sich erinnert, und das ist selten das Aehnlichste. Verglichen wird ueber **dimensionslose** Merkmale (`ema_bilddaten.merkmale` best-effort, dazu Laenge/Bohrung und relativer Spalt, mit einem aus dem Payload gerechneten Rueckfall — das Modul braucht das Layouttor und kann an einer Altgeometrie scheitern, und dann waere ein Projekt unsichtbar statt ungenau): eine 75-mm- und eine 300-mm-Maschine koennen dieselbe Auslegung sein, und wer ueber Absolutmasse vergleicht, findet nur, was zufaellig gleich gross ist (im Test gegen eine 2,5-fach skalierte Maschine nachgemessen). Kategorien (Maschinenart, Anordnung, Kuehlung, Werkstoffe) und Zahlen zaehlen je zur Haelfte; jeder Massstab in `_MASSSTAB` sagt, ab wann ein Unterschied als „ganz anders" gilt — ohne den waere ein Polzahlsprung von 2 auf 12 dasselbe wie ein Nabenanteil von 0,30 auf 0,40. **Die Begruendung gehoert zum Treffer** (worin gleich, worin anders): „87 % aehnlich" sagt nichts darueber, ob es dieselbe Maschinenart mit anderer Kuehlung ist oder umgekehrt. Eine **Dublette** (gleiche `payload_marke`) wird als solche benannt und steht oben — das ist die Auskunft „das hast du schon gerechnet", nicht „das ist aehnlich". Ablagen mit fuehrendem `_` und das eigene Projekt bleiben draussen. Gemessen ueber den ganzen Bestand: 75 Projekte in 0,7 s, Aehnlichkeit 0,28 bis 1,00. Test: `smoke_test.py` `[projektakte]`-Block (init/record/diff/links/synthesize/lineage + `ema_rag.store_dir`-Isolation, ohne Ollama/FreeCAD) |
| Bruecke Agentenkopf ↔ Geometrie-Reiter (`ema_projekt.stand`/`payload_marke`, `GET /project/<id>/stand`, Leiste in `panel-geo`) | **Zwei Leute an einem Werkstueck, von denen einer nicht hinsah.** Agent und Formular arbeiten laengst am selben Projekt — der Agent ueber `cae_cli.py --from-project`, das Formular ueber `/project/<id>/template`. Was fehlte: dass die eine Seite MERKT, wenn die andere etwas geaendert hat. Der Agent schreibt `meta.json`, und der Reiter erfuhr davon erst, wenn jemand von Hand „Als Vorlage verwenden" drueckte. Erkannt wird die Aenderung an der **Payload-Marke** und nicht an der Dateizeit: `meta.json` wird auch neu geschrieben, wenn nur eine Notiz dazukam, und dann ueberschriebe die Bruecke ein Formular, in dem sich nichts geaendert hat. Die Marke geht ueber den GANZEN Payload (kanonisches JSON, nur `cycle_csv` heraus) und **nicht** ueber `_flatten_payload` — das ist fuer die ANZEIGE eines Unterschieds gebaut und steigt nur in `geom` ab, womit ausgerechnet `vehicle.getriebe`, `vehicle.gear_ratio` und `customLegs` herausfielen. **Und sie kommt aus `meta.json`, nicht aus der Akte** (gemessen, beinahe uebersehen): `/agent/vorgabe` und `getriebe --uebernehmen` schreiben NUR dorthin, `inputs.payload` fuehrt allein `record_run` fort — aus der Akte gelesen waere die Bruecke fuer genau die Uebergaben blind, fuer die es sie gibt. **„Automatisch" gilt nur, solange das Formular UNBERUEHRT ist** (`_brkBeruehrt`, ein `input`/`change`-Lauscher auf `panel-geo`): wer gerade selbst tippt, bekommt keinen fremden Wert unter der Hand, dann wird gefragt. Das ist der einzige Punkt, an dem „automatisch" gefaehrlich waere. Die Leiste sagt auch, WELCHER Kopf am Projekt haengt (`kopf.zustand()` je `KOEPFE`) — „etwas hat sich geaendert" ohne das Wer ist die halbe Auskunft. Die Gegenrichtung ist der Knopf **⤒ An den Agenten** auf `/agent/vorgabe`, das es bisher nur im Designer gab. Gefragt wird nur, solange der Reiter offen ist. Test: `test_bruecke.py` |
| Abzweige und der Weg zurueck (`ema_projekt.knoten_setzen`/`knoten_liste`/`zurueck`, `GET|POST /project/<id>/knoten`, `POST /project/<id>/zurueck`) | **Die Evolution war eine Einbahnstrasse.** Jede Stufe haelt nur `changed_inputs` — die NEUEN Werte der geaenderten Schluessel, **gedeckelt auf 60** —, und den vollen Payload gibt es genau einmal (`inputs.payload`, immer den letzten). Der Stand von Stufe 7 liess sich daraus nicht wiederherstellen: die alten Werte stehen nirgends, und was ueber den Deckel hinausging, ist ohnehin fort. Eine Kette gedeckelter Diffs rueckwaerts zu rechnen waere das Naheliegende und das Falsche — sie liefe still daneben, sobald ein Lauf mehr als 60 Schluessel bewegt. Also ein **Schnappschuss je Knoten**, als eigene Datei unter `<projekt>/knoten/<marke>.json`: `project.json` wird bei jedem `stand()` gelesen (die Bruecke fragt im Sekundentakt), fuenfzig eingebettete Payloads machten daraus eine Megabyte-Datei. **Jeder gerechnete Lauf legt automatisch einen an** (`record_run`) — sonst waere ausgerechnet der Stand, dessen Kennwerte man vergleicht, nicht wiederherstellbar; `automatisch` unterscheidet die von denen, die ein Mensch ausdruecklich gesetzt hat („hier zweige ich ab"), denn nur die sind eine Aussage. **`zurueck` schreibt die Geschichte NICHT um:** der Rueckweg ist selbst eine Stufe, die Stufen dazwischen bleiben stehen — dass ein Zweig probiert wurde und sich nicht bewaehrt hat, ist selbst eine Auskunft. Der VERLASSENE Stand wird vorher automatisch gesichert, sonst waere der Rueckweg der einzige Schritt, den man nicht rueckgaengig machen kann. Zurueckgesetzt wird **`meta.json` UND die Akte** — die Akte allein braechte Formular, Verb und Steckbrief nicht mit. Bedienung: „⑂ Abzweig" und „↩ Zurueck zu …" in der Brueckenleiste. Test: `test_bruecke.py` | **Die Marke traegt Millisekunden und seit dem 12.09.2026 auch einen Kollisionszusatz** (`-2`, `-3`, …): ein gerechneter Lauf legt automatisch einen Rueckkehrpunkt an, und wer unmittelbar danach von Hand abzweigt, traf dieselbe Millisekunde und **ueberschrieb ihn** — `zurueck` fuehrte danach an den falschen Stand, der eigentliche Punkt war weg. Gemessen war `test_bruecke` dadurch in rund jedem vierten Lauf rot, ohne dass sich am Code etwas geaendert haette. Dazu gehoert zwingend die Markenpruefung in `knoten_holen`: sie liess nur `[0-9_]` zu, der Zusatz waere daran gescheitert und der Knoten waere geschrieben und trotzdem unerreichbar gewesen. Dieselbe Absicherung wie in `ema_steckbrief.ablegen` und `ema_paramstudy.studie_anlegen`.
| `ema_step_import.py` | **STEP-Import eines fertigen Motors**: liest per FreeCAD alle Solids (`extract_solids_script`), klassifiziert FreeCAD-frei (`classify_solids` über radiale Bänder + Volumen-Cluster + Rotationssymmetrie), leitet Maße/Polzahl ab (`derive_geom`, `_gap_cluster_count` für Pole/Nuten) + erkennt Magnete via OBB-Fit (`detect_magnets`, pol-lokale Halbpol-Magnete im Canvas-Format) und schreibt `motor.FCStd` mit benanntem `"Rotor"` (`assemble_fcstd_script`) → die bestehende Struktur-FEM rechnet darauf, EM auf den `customLegs`. `run_import` → applyDesignToCanvas-Form. Server: `/import_step`+`/import_step/status`; UI-Tab **📥 STEP-Import** → lädt in den Designer (Bestätigung), dann `/analyse` mit `imported:true` (run_pipeline überspringt den Geometrie-Build). Makro `step_import.FCMacro`. Tests: `test_step_import.py` |
| `ema_em3d.py` / `elmer_runner.py` | **Echte 3D-Magnetfeldberechnung (Elmer FEM)** — s. Architektur-Abschnitt. `build_mesh` (Gmsh-OCC), `write_sif` (Elmer-Magnetostatik), `parse_results` (vtk-VTU + 2D-Vergleich), `run_em3d` (Orchestrator, zerlegt in `_prep_mesh`/`_solve_point`/`_decorate_res`), `run_em3d_sweep` (Drehzahlband: Mesh einmal, Punkt-Raster), `run_em3d_refine` (ROI lokal feiner + voller Re-Solve, ROI-`Box`-Feld in `_build_mesh_once`), `run_em3d_sector` (Ein-Pol-Sektor, anti-periodisch, zum vollen Motor gespiegelt — `_build_sector_mesh`/`write_sector_sif`/`_pattern_full_motor`/`_sector_results`). `elmer_runner` = Subprozess-Wrapper (`ElmerGrid`/`ElmerSolver`, `ELMER_OK`). Server `/em3d`(+`/status`,`/vtu`,`/vtp`,`/streamlines`,`/paraview`) + `/em3d_sweep` + `/em3d/submodel` (Verfeinerung) + `/em3d/sector` (Ein-Pol-Symmetrie) + **`/em3d/abort`** + `/em3d/save\|saved\|saved/<id>\|saved/<id>/delete` (PROJEKT-gebundener Store `<projekt>/em3d_runs/` via `_em3d_runs_root`; alle Handler binden den Lauf über `_em3d_project_dir`), UI-Tab **🧲 3D-Feld** (gespeicherte Läufe + Bericht liegen auf Tab ① Projekt). **Lauf abbrechen (`/em3d/abort`, UI-Knopf „⛔ Abbrechen"):** setzt ein Abbruch-Flag (`server._em3d_abort`) UND killt den laufenden ElmerSolver (`elmer_runner.abort_current` → Popen `terminate`, `run_elmersolver` meldet `aborted`) → sofortiger Stopp statt bis zum `timeout`. Beim **Sweep** (`run_em3d_sweep(..., cancel_cb=)`) wird zwischen den Punkten geprüft und das **Teilergebnis behalten** (`out["aborted"]/["n_done"]`, Kurven aus den fertigen Punkten, persistiert; Detailfeld nur, wenn der Detailpunkt — zuletzt in der Reihenfolge — schon dran war). Status wird `aborted` (UI gibt den Start wieder frei, rendert das Teilergebnis, speicherbar). **Gespeicherten Lauf laden zeigte „kein Feld":** `_e3LoadRun` leert jetzt die Viewer-Caches (`_e3PlayStop` → `_e3PdCache`/`_e3LinesCache`, per Punkt-Index gecacht) + neutralisiert `_e3ViewIdx`/`_e3SweepPoints` VOR dem Rendern und öffnet den Viewer frisch — sonst zeigte `_e3GetPointPd` die (stale) VTP des vorherigen Laufs bzw. nichts. Tests `test_em3d.py` (Mesh/sif + Sweep + Feldlinien-Export ohne Elmer) + `test_em3d_submodel.py` (ROI-Verfeinerung) |
| `ema_oilspray.py` / `blender_runner.py` | **Experimentelle Spritzöl-Kühlung am Wickelkopf** (Blender/Mantaflow-FLIP) — s. Architektur-Abschnitt. `run_oilspray` (STL-Ausschnitt → Mantaflow-Bake → Benetzungs-/Tropfen-Kennwerte → Video/Charts, `_persist` nach results.json); `blender_runner` = Subprozess-Wrapper (bevorzugt portablen blender.org-Build; `BLENDER_OK`, `abort_current`). Server `/oilspray`(+`/status`,`/abort`), UI-Tab **💧 Spritzöl-Kühlung**. **Qualitativ — kein Wärmeübergang.** Braucht `blender` (portabel, Mantaflow-tauglich) + FreeCAD (STL). Test: `test_oilspray.py` (ohne Blender). Wickelkopf-STL via `ema_freecad.build_winding_head_stl_script` (`hairpin_slot_limit`) |
| `ema_cfd.py` / `openfoam_runner.py` | **Quantitative Spritzöl-Wickelkopfkühlung (OpenFOAM VOF / interFoam)** — On-Demand-Pfad NEBEN dem qualitativen Mantaflow-💧 (teilt den Wickelkopf-STL-Export `ema_oilspray._export_winding_stl`, `include_core=False`). `run_cfd` = `_prep_case` (STL → auf Meter skalieren via vtk → Domäne → `build_case_dicts` schreiben → blockMesh → surfaceFeatureExtract → snappyHexMesh) → `_solve` (interFoam) → `_parse` (foamToVTK → windinghead-Rand-VTP je Zeitschritt → **flächengewichtete Benetzung** `wetted_fraction` + **effektiver HTC** `htc_model`) → `_persist_cfd_summary` (schlank nach results.json["cfd"]). **`build_case_dicts(cfg)`** ist REIN (alle OpenFOAM-Dicts als Text) → ohne OpenFOAM testbar; **`meshQualityControls` inline** (kein `#includeEtc` — das zog den etc-FoamFile-Header in den Sub-Dict und brach snappy). Öl kommt als Curtain vom +Y-Rand (Ring-Seite, −Y-Geschwindigkeit aus `jet_velocity`=Cd·√(2Δp/ρ)), Schwerkraft −Y, Wickelkopf = no-slip-Wand (STL via snappy), Atmosphäre = Ablauf. **HTC-Modell (Stufe 1, dokumentiert):** interFoam ist ISOTHERM → `htc_model` = Prallstrahl-Nusselt `Nu=0.585·Re^0.5·Pr^0.4`, `h=Nu·k/L_char`, flächengemittelt mit der gerechneten Benetzung, geklemmt 100…8000 W/m²·K. **3D-Öloberfläche (Browser):** `_oil_isosurface` tract die VOF-Grenzfläche `alpha.oil=0.5` (aus `internal.vtu`, Skalar `Umag`), `_cfd_video` rendert sie je Zeitschritt offscreen (feste Kamera/|U|-Skala) → `frames_cfd/anim.mp4`, `export_browser_cfd` schreibt Öl-Isofläche + Wickelkopf als schlanke float32-.vtp (`_write_vtp`) → Route `/cfd/vtp?part=oil|solid`; UI `_renderCfd` zeigt `<video>` + vtk.js-Viewer `_cfdViewer`. `openfoam_runner` = Subprozess-Wrapper (sourct `etc/bashrc`; `OPENFOAM_OK`, `run_blockmesh/surface_features/snappy/solver/foamtovtk`, `abort_current` via SIGTERM wie `elmer_runner`). Server `/cfd`(+`/status`,`/abort`,`/vtp`), Job-Typ `cfd`, `/project/<id>/video/cfd`, UI-Tab **🌊 OpenFOAM (quant.)** (`_cfdBuildPayload`/`startCfd`/`_pollCfd`/`_renderCfd`/`_cfdViewer`/`queueCfd`, HTC prominent + Scope-Banner). **`_cfdBuildPayload` baut auf `_oilBuildPayload()` auf** → der 🌊-Tab **erbt die GESAMTEN 💧-Einstellungen** (Geometrie + Öl + Ring/Düsen/Ausschnitt/Druck); `payload.cfd` übernimmt daraus `pressure_bar`/`nozzle_d_mm`/`section_slots` und ergänzt NUR die OpenFOAM-spezifischen Felder (`end_time`/`n_cells`/`refine`/`viscosity`/`make_video`). Der Tab zeigt nur diese OpenFOAM-Parameter + eine Live-Zusammenfassung der übernommenen 💧-Werte (`_cfdSyncInherited`, an `switchTab('cfd')`) + Knopf „💧 Spritzöl-Einstellungen öffnen". Jobs (`queueCfd`→⏳ Jobs, Ergebnis-Knopf `openJobCfd`) und Ergebnisse (`_renderCfd`) laufen im Tab. **HTC-Kopplung:** `ema_pipeline` liest bei `cooling=="oil"` results.json["cfd"]["htc_eff"] + wetted_area und gibt sie an `ema_thermal.run_thermal_analysis(htc_oil=…, wetted_area_m2=…)` → `conductances` ergänzt einen direkten Wicklung→Kühlmittel-Pfad `G_w_cool=htc·A_wh` (opt-in; htc_oil=0 ⇒ bit-identisch zum Preset); `results["summary"]["htc_source"]`="cfd"/"preset". Bericht: `_ensure_kuehlung_section` + `_single_md_tables` + Kühlungs-Experte ziehen `results["cfd"]`. **v1-Scope:** VOF/isotherm; CHT (`chtMultiRegionFoam`, konjugierter HTC) wäre die Folgestufe. Test: `test_cfd.py` (Case-Dicts + jet/HTC + Benetzung + Thermik-Kopplung, ohne OpenFOAM) |
| `ema_fluidx3d.py` / `fluidx3d_runner.py` | **Spritzoel als Lattice-Boltzmann auf der GPU** (FluidX3D, freie Oberflaeche mit PLIC + Oberflaechenspannung) — s. Architektur-Abschnitt. `run_fluidx3d` (STL-Ausschnitt → Fensterlage → C++-Fall erzeugen → uebersetzen → Lauf → Schnittbilder/Video/Diagramme → `results["fluidx3d"]` + Varianten-Store), `aufloesung`/`vollmaschine_kosten` (was geht und was nicht — als Zahl, nicht als Behauptung), `fenster_bestimmen`/`stl_ins_fenster` (Fenster aus der Geometrie, Ausschnitt auf die +x-Achse gedreht), `setup_code` (der Fall als Quelltext, mit `@@NAME@@` gesetzt statt `str.format` — C++ ist voller geschweifter Klammern). `fluidx3d_runner` = Arbeitskopie anlegen, `defines.hpp` setzen, uebersetzen (SHA1-Cache), laufen, abbrechen. **Dritter Loeser auf demselben `oil`-Satz** wie 💧 und 🌊; **isotherm** — der HTC bleibt bei `ema_cfd`. Server `/fluidx3d`(+`/status`,`/abort`,`/kosten`) + `/project/<id>/fluidx3d/saved…`, Job-Typ `fluidx3d`, UI-Tab **🌀 FluidX3D (LBM)**. Test: `test_fluidx3d.py` |
| `ema_ansichten.py` (Routen `/project/<id>/ansicht…`) | **Festgehaltene Ansichten aus dem Browser-Betrachter.** Der 3-D-Betrachter zeichnet mit vtk.js; was man dort einstellt — Blickrichtung, Schnittebene, Farbskala, Feldlinien, Lastfall — ist oft **genau die Ansicht, die in den Bericht gehoert**, und sie existierte nur auf dem Schirm: die Berichtsbilder kommen aus matplotlib und `render_field_3d` mit fester Kamera. Der Knopf **📷 Festhalten** in der Viewer-Leiste greift das WebGL-Bild ueber vtk.js' `captureNextImage()` ab (erst anmelden, dann rendern — ein `canvas.toDataURL()` liefert ohne `preserveDrawingBuffer` ein leeres Bild) und legt es unter `<projekt>/ansichten/` ab. **Die Einstellungen kommen mit** (`einstellungen`: Skala, Lastfall, Schnitt): ein |B|-Bild ohne seine Skala ist kein Messwert, sondern ein Muster, und im Bericht stuende es sonst ohne Massstab neben gerechneten Zahlen. Bewusst getrennt von `charts/` — dort liegt, was ein Lauf erzeugt und beim naechsten ueberschreibt; eine festgehaltene Ansicht ist eine Entscheidung des Menschen. Test: `test_bericht.py` |
| `ema_report.generate_em3d_report` (Route `/em3d/bericht`, Karte im 🧲-Reiter) | **Elmer-Auswertung mit Schwerpunkt auf dem LOESER.** Der Projektbericht hat laengst einen 3-D-Abschnitt (`_ensure_em3d_section`), aber der ordnet den Lauf in eine Maschinenauslegung ein. Hier geht es um den LAUF: womit gerechnet wurde — **aus der `case.sif` GELESEN** (`sif_loeser`), nicht aus `ema_em3d.write_sif` abgeschrieben, denn die Einstellungen dort haengen an Netzart und Anregung (Piola nur bei Hex, kein Tree-Gauge dazu, MUMPS nur auf Simplizes) und das Modul beschriebe die Moeglichkeiten statt den Lauf. Dazu die Netztabelle (Knoten, Taschen zugeordnet/gewollt, Zonen-Zellgroessen, Klebespalt, Staffelung), der 2-D-Vergleich samt Orientierungspruefung und die **Warnungen des Laufs im Wortlaut** — sie tragen die Geltungsgrenzen (etwa dass im Lastfall nur die Mittelebene belastbar ist). Die festgehaltenen Ansichten werden angehaengt. Zwei Fallen, beide gemessen: der Solverblock endet bei `End` (ohne das landete die `Equation = 1` eines Body-Blocks im letzten Solver), und Anzahlen werden ohne Nachkommastellen gesetzt (`164 912.000 Knoten` liest sich wie eine Messgroesse). Test: `test_bericht.py` |
| `ema_bericht.py` (Reiter 📝 Bericht, Routen `/project/<id>/berichte…`) | **Ein Bericht, den der Mensch selbst schreibt.** Alle uebrigen Berichte hier sind erzeugt; es gab nichts, worin man selbst etwas festhaelt — eine Einordnung, eine Entscheidung, ein Vergleich zweier Laeufe, ein Video neben einem Feldbild. Ein Bericht ist eine Liste **Bloecke** (`text` als Markdown, `bild`, `video`, `tabelle`, `umbruch`) in der Reihenfolge, in der sie stehen sollen. **Verwiesen, nicht kopiert:** ein Block nennt den projektrelativen Pfad, die Datei bleibt, wo sie entstand — ein Bericht, der Bilder kopiert, zeigt beim naechsten Lauf den alten Stand, ohne dass es jemand merkt (dasselbe Argument wie bei `ema_agent.sichern`). `_rel_ok` prueft am **aufgeloesten** Pfad, nicht an der Zeichenkette — `..` laesst sich sonst verstecken. **Video im PDF gibt es nicht, und das wird nicht verschwiegen:** ein Videoblock wird zweimal ausgegeben — im PDF als Standbild (ffmpeg, aus der **Mitte** des Films: der erste Frame eines Simulationsvideos ist der Zustand VOR dem Ereignis) samt Dateiname, und in einer **HTML-Fassung** als echtes `<video>`. Beide aus derselben Blockliste; die HTML traegt `<base href="../../">`, weil sie zwei Ebenen unter dem Projekt liegt und die Blockpfade projektrelativ sind. `bestand()` sammelt, was sich einfuegen laesst (charts, cad_images, ansichten, Parameterstudien, alle `frames_*/anim.mp4` und die Varianten-Stores) — Einzelframes einer Animation ausdruecklich NICHT, sonst stuenden hunderte in der Auswahl. **Vorschau, Fassungen, Varianten, Bausteine** (12.09.2026). Die **Vorschau** wird SERVERseitig mit `als_html` gebaut — derselben Funktion, die auch die ausgelieferte HTML-Fassung schreibt; eine zweite Darstellung im Browser waere genau die Stelle, an der Vorschau und Ergebnis auseinanderlaufen (im `iframe` zeigt `base href` auf `/project/<id>/datei/` statt auf `../../`). **Fassungen:** jedes Speichern legt eine ab, unveraendert aber keine neue (`_inhalt_marke`); `zurueck` holt eine zurueck und schreibt die Geschichte NICHT um — der verlassene Stand bleibt auffindbar, die Rueckkehr ist selbst eine Fassung. **Varianten:** `abzweigen` legt einen neuen Bericht an, der seine Herkunft (`eltern`) mitfuehrt; `baum()` macht daraus die Ansicht, und die Herkunft ueberlebt ein Speichern, auch wenn die Oberflaeche sie nicht mitschickt. **Die Marken werden nach (Zeit, Nummer) sortiert, nicht als Zeichenkette** — zwei Fassungen derselben Sekunde heissen `…038` und `…038-2`, und im Dateinamen sortiert der Bindestrich UNTER den Punkt; derselbe Fehler steht schon in `ema_getriebe.rechnungen()`, hier fiel er an der Dubletten-Erkennung auf. **Bausteine** (`BAUSTEINE`, Blockart `baustein`) setzen GERECHNETE Abschnitte ein — Steckbrief, Getriebe, Elmer, Studienreihe, Sicherheit —, und zwar beim Rendern FRISCH aus der Ablage: eine eingefrorene Zahl, die von der Ablage abweicht, sieht richtig aus und ist es nicht. Damit ist dieser Bericht der **Gesamtbericht ueber die ganze Maschine**, Getriebe eingeschlossen. Was es nicht gibt, sagt das auch — das Fehlen ist die Auskunft. **`alle_berichte()`** listet jedes PDF/HTML des Projekts, egal welche Stufe es erzeugt hat: sie liegen alle im Projektordner, nur an fuenf Stellen, weil jede Stufe ihren Bericht neben ihre Zahlen legt (das ist richtig so — ein Bericht neben seinen Zahlen ist zuzuordnen); was fehlte, war die eine Liste. Test: `test_bericht.py` |
| `ema_spraytest.py` | **🧪 Spray-Test-Prüfstand** — iteratives Spray-Tuning (Mensch wählt, Evolution mutiert). Vereinfachter Blender/Mantaflow-Prüfstand OHNE FreeCAD/Motor: EINE Düse sprüht **horizontal** (+x, Schwerkraft −z) als **Freistrahl — Standard zeigt NUR das Spray** (Kamera-Nahaufnahme auf Mündung+Strahl); die 3 Kupferstäbe (Aufprallziele, weitere Übersichts-Kamera) sind per `spec["show_rods"]`/UI-Häkchen `#st_rods` zuschaltbar (in round.json persistiert, `run_beauty` erbt es aus der Runde). Pro Runde n (Default 10) Varianten der 5 Spray-Physik-Parameter (`SPRAY_PARAMS`: pressure_bar/jet_cone_deg/surface_tension(log)/viscosity(log)/nozzle_d_mm) als kurze Loop-Videos. **Anlagen-Grenzen (Nutzer-Vorgabe: Druck 0,1–3 bar; Düsen-Ø 0,5–3,0 mm ab 2026-07-28)** — in `SPRAY_PARAMS`, den UI-min/max (🧪 `st_e_p`/`st_e_noz` + 💧 `oil_pressure`/`oil_nozzle_d`) UND den `ema_oilspray`-Klemmen; `stAdopt` klemmt übernommene Alt-Werte auf die Feldgrenzen. `sample_round`: Runde 1 = Latin-Hypercube-Streuung + Default-Anker; Runde ≥2 = Kreuzung zweier markierter Eltern + Gauß-Mutation im normierten Raum (σ=0.25·0.7^(r−2), Dedup). Eltern werden NICHT neu gebacken (Video-Referenz auf die Altrunde, `video_path` löst rekursiv auf). `run_round` bäckt Kinder **sequenziell** (blender_runner kann nur einen Prozess) in je eigene Verzeichnisse, Abbruch zwischen Varianten behält die Teilrunde. Store global `~/cae_projekte/_spraytest/rounds/<rid>/` (projektunabhängig; `list_rounds` sortiert nach **Zeitstempel**, nicht rid — sonst läge eine neue Runde 1 hinter einer alten Runde 2). Sim-Settings je Runde: **EIN Auflösungsfeld** `spec["resolution"]` 32–512 (`RES_RANGE`, UI `#st_res` + Preset-Knöpfe 48/64/96/160/320/500; das alte `quality`-Preset bleibt als Fallback für Alt-Runden; Bake-Timeout skaliert quadratisch mit), **Frames** (24–120) + **Zeitlupe** (`slowmo` 1–50 ⇒ time_scale=1/slowmo) je Runde einstellbar. **💾 Spray-Favoriten** (`favorites.json` im Store, `save_favorite`/`list_favorites`/`delete_favorite`, Server `GET/POST /spraytest/favorites` + `/spraytest/favorites/<fid>/delete`): guter Strahl wird benannt gespeichert ({name, params, sim, src}) — Karte „💾 Gespeicherte Sprays" im 🧪-Tab + **Dropdown `#oil_fav_sel` im 💧-Tab** (`stApplyFavorite`/`oilApplyFavorite` schreibt Druck/Kegel/σ/ν/Düsen-Ø in die Öl-Felder). **Realismus-Paket im Bench-Skript** (gegen „unrealistische Tropfen"): die Einzeltropfen kommen aus dem **feinen Upres-Flüssigkeitsmesh** — `mesh_particle_radius` 1.4 (Default 2.0 = dicke Blobs), **Upres `mesh_scale=2` NUR bei RES<192** (bei hoher Auflösung ⇒ 1024³-Mesh-Gitter ⇒ ~29 GB RSS ⇒ Kernel-OOM-Kill, real passiert bei 512; ohne Upres braucht 512 nur ~3 GB), Generator IMPROVED, `use_fractions` (glatte Stab-Kollision), Substeps skalieren mit RES. `blender_runner` meldet einen Signal-Kill (OOM ⇒ SIGKILL) jetzt als RAM-Fehler statt fälschlich als „abgebrochen" (nur `_ABORTED` zählt als Nutzer-Abbruch); ein OOM-Ausfall bricht damit auch die Runde nicht mehr ab, sondern nur die eine Variante. **`n=1` + `spec["exact_params"]`** = 🎯 Einzel-Strahl (exakt diese 5 Parameter, eine Kachel; UI-Karte „🎯 Einzelnen Strahl backen" mit „↙ Werte aus 💧-Tab holen", `stStartSingle`/`stSingleFromOil`). **Gotcha (ausgiebig verifiziert, NICHT wieder aktivieren):** die Mantaflow-**Sekundärpartikel** (Spray/Foam/Bubble) sind in diesem Blender-4.2-Build **kaputt** — ohne `cache_resumable` werden NULL Partikel erzeugt (leere particles-Cache-Dateien), MIT resumable laden sie als **domänenfüllender Positions-Müll** (Staub über den ganzen Quader statt an der Flüssigkeit); die `use_*_particles`-Flags stehen deshalb bewusst auf False. `run_beauty(rid,vid,opts)` = **✨ Schönheits-Render** EINER Variante (Default 256er-Domain, 60 Frames, 1280×960) nach `<rid>/<vid>/beauty/`; `video_path(rid,vid,beauty=True)` löst auch Eltern-Referenzen rekursiv auf. Server `_spraytest_state` + `POST /spraytest`, `POST /spraytest/beauty`, `/spraytest/status\|abort\|rounds\|round/<rid>(/marked\|/delete)\|video/<rid>/<vid>(?beauty=1)` (teilt sich die Blender-Sequenzialität mit `/oilspray` → 409 wenn einer läuft). UI-Tab **🧪 Spray-Test** (`panel-spraytest`, `st*`-JS): Kachel-Raster mit ⭐-Markierung (persistiert), Tropfen-**Sparkline** je Kachel (`_stSparkline`, Serie `n_islands` aus round.json), **Klick aufs Video = Großansicht-Modal** (`stOpenBig`: ⭐/✔/✨ + Original↔Beauty-Umschalter), „✨ Schön rendern" je Kachel (`stBeauty`), „➡ Nächste Runde aus Markierten", „✔ Übernehmen" schreibt die Parameter in die 💧-Öl-Felder (`oil_pressure/oil_jet_cone/oil_surft/oil_visc/oil_nozzle_d`). Test: `test_spraytest.py` (ohne Blender) |
| `ema_ki_training.py` | **Einblick ins Surrogat-Training** (`physics_surrogate/`) — reiner LESEzugriff: `list_runs()` parst `checkpoints/<lauf>/history.csv` + `*.meta.json` (Epochen, bestes `val_rmse_Br_rel_peak` gegen das 0,03-Abnahmetor, Stunden, aktiv/pausiert via mtime bzw. `PAUSE`-Flag), `log_tail()` liest `train.log`, `service_status()` fragt `GET :5300/health`, `chart(names, x="epoch"\|"progress")` rendert drei Panels (rel. L2 auf A mit Training/Validierung, Abnahme-Tor mit Grenzlinie, Lernrate log). **Kein Torch-Import, kein Start eines Trainings** — das läuft in eigener venv/Dienst. `x="progress"` normiert auf den Anteil des Kosinus-Zeitplans; das ist der einzig zulässige Vergleich zwischen Läufen VERSCHIEDENER Gesamtlänge (bei gleicher Epoche vergleicht man sonst einen ausgekühlten mit einem Lauf bei 120-facher Lernrate). Server: `/ki_training/runs\|chart\|log/<name>`; UI-Tab **🧠 KI-Training** (`panel-ki`, `kiActivate`/`kiRefreshChart`/`kiLoadLog`) |
| `em3d_perf_check.py` | **Performance-Check der 3D-Elmer-Berechnung** (Standalone-CLI): fährt die Netzfeinheit stufenweise hoch (Zellgrößen-Skalierung) und misst je Stufe **Knotenzahl, Zeit (Mesh/ElmerGrid/Solve) + Peak-RAM** (via `/usr/bin/time -v`), schreibt `em3d_perf.csv`/`.json` inkrementell. `--calibrate` (nur meshen), `--max-nodes`/`--timeout`/`--ram-stop`/`--factors`. Datengrundlage für `EM3D_NODE_CEILING` + die RAM/Zeit-Schätzung des Ziel-Knoten-Reglers |

## Reference docs (read these for domain detail before changing physics)

- `BEFUNDE.md` — **what is wrong with the tool itself**: observed, measured, with the
  line reference. Dated entries, newest first; a fixed point stays and gets its status.
  This is where an agent writes a defect instead of silently repairing it mid-run — a
  silent repair means the figures before and after come from two different tools and
  nothing about them says so (see `ema_werkzeugstand.py`).
- `README.md` — full feature/prerequisite walkthrough (German).
- `EM_BERECHNUNG.md` — electromagnetic calculation methodology.
- `NUTZUNGSANLEITUNG.md` — end-user usage guide.
- `BERECHNUNGSMETHODEN_VERGLEICH.md` — methods used (FDM/FEM/LPTN) and an honest comparison vs Abaqus & Ansys Motor-CAD; scope/limits and recommended tool chain.

## Gotchas

- **The venv must NOT be on the FreeCAD subprocess's PATH** (`freecad_runner.child_env`,
  fixed 12.08.2026). `venv/bin/gmsh` is the pip package's console wrapper with a
  `#!/usr/bin/env python` shebang; the pixi env FreeCAD runs in has only `python3`, so
  it dies with "env: python: not found". FreeCAD's `GmshTools` takes the FIRST `gmsh`
  on PATH, gets that wrapper, and `create_mesh()` returns **no warning** while
  producing a mesh with **0 nodes** — the structural FEM then has nothing to solve,
  CalculiX writes no `.frd`, and `renderDeformation` silently shows the *analytical*
  rotating-disc fallback (a smooth annulus with **no magnets and no magnet pockets** —
  which reads as "the FEM forgot the pockets", not as "the FEM never ran"). Measured on
  the same script: 0 nodes with the venv on PATH, 744 without; the real rotor then
  meshes to 341 821 nodes and solves. `child_env()` drops `sys.prefix/bin` +
  `$VIRTUAL_ENV/bin` and prepends `CCX_DIR`. The 0-node symptom is now also named in
  the Verformung tab (`#deform-source-note`, shown whenever `deformation.source ==
  "analytical"`, incl. the `attempts` list).
  **Und die Umkehrung, gemessen 09.09.2026:** herausgenommen wird nur eine
  **echte** virtuelle Umgebung (`sys.prefix != sys.base_prefix`). Die frühere
  Fassung warf `sys.prefix/bin` bedingungslos heraus — im System-Python ist das
  `/usr/bin`, und dann scheitert schon pixi (`failed to activate environment`),
  also **jeder** FreeCAD-Aufruf aus `cae_cli.py`, das ausdrücklich im
  System-Python läuft. Latent blieb das, solange nur der Server zeichnete; das
  erste CLI-Verb, das FreeCAD selbst ruft, ist `getriebe --cad`. S. `BEFUNDE.md`.
- FreeCAD scripts run in a separate process with **no shared Python state** — pass
  everything via the generated script string and read results back through stdout markers.
- Opening a headlessly-saved `.FCStd` in GUI FreeCAD leaves ViewProviders detached;
  `server.py:/open_freecad` re-applies visibility on a `QTimer` (see comment there).
- Report model comes from `ema_report.DEFAULT_MODEL` (`muse-glimmer-1.5:ctx100k`, env
  `CAE_LLM_MODEL`), context/output length from `DEFAULT_NUM_CTX` / `DEFAULT_NUM_PREDICT` (env `CAE_LLM_NUM_CTX` / `CAE_LLM_NUM_PREDICT`, default `100000`); Ollama is reached directly via `urllib.request` (no SDK). The
  analysis pipeline runs fully without Ollama.
