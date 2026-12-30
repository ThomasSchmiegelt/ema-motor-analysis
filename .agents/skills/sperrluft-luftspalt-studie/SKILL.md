---
name: sperrluft-luftspalt-studie
description: >-
  Untersucht das Konzept „Hohlwellen-Sperrluftvorhang (Centrifugal Air Curtain, IK-04)“ gegen
  Luftspalt-Ölplanschverluste in Hochdrehzahl-E-Maschinen in 3 reproduzierbaren Stufen:
  (1) 1D-Drucknetzwerk, Bilgen-Boulos-Verlustbilanz & Tropfen-Ballistik, (2) 3D-GPU-CFD-A/B-Vergleich
  im Luftspalt mit FluidX3D (ohne vs. mit axialer Sperrluft, VRAM-sicher neben lokalem Ollama),
  (3) ehrlicher Ingenieurbericht mit konstruktiver Empfehlung (2-Stufen-Barriere + Drossel + Zyklon).
  Immer verwenden, wenn Luftspaltverluste, Sperrluft aus der Hohlwelle oder Ölnebel-Abweisung
  systematisch analysiert werden sollen.
---

# Hohlwellen-Sperrluftvorhang (IK-04) — 3-Stufen-Untersuchung

Dieser Skill führt eine vollständige, reproduzierbare Untersuchung des Konzepts
**„entölte Sperrluft aus der Hohlwelle über die Rotor-Mitte in den Luftspalt“** durch, um
Ölnebel- und Planschverluste bei hohen Drehzahlen (`15.000–20.000+ 1/min`) ohne magnetisch
teures Luftspalt-Spaltrohr zu vermeiden.

## Verbindliche Regeln (IMMER einhalten)

1. **Keine erfundenen Zahlen:** Jede Zahl im Abschlussbericht muss exakt aus einer ausgeführten
   Rechnung (`sperrluft_netzwerk.py` oder `cae_cli.py luftspalt`) stammen.
2. **VRAM-Winterschlaf-Regel bei laufendem Ollama (`muse-glimmer-1.5:ctx100k`):**
   - `muse-glimmer-1.5:ctx100k` belegt ~20 GiB von 24,6 GiB auf der RTX 3090.
   - Vor **jedem** FluidX3D-Lauf zwingend `--kosten` prüfen!
   - **Für große GPU-Läufe (z. B. `--ganze-laenge`, >1 GiB VRAM oder Blender Cycles CUDA)**
     IMMER den Wrapper `scripts/gpu_exklusiv.sh` voranstellen:
     ```bash
     bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
       cae_orchestrator/venv/bin/python cae_orchestrator/cae_cli.py luftspalt ...
     ```
     Der Wrapper liest `/api/ps`, legt alle geladenen Ollama-Modelle sauber per `keep_alive: 0`
     in den **VRAM-Winterschlaf** (~1 s → >22 GiB VRAM frei), führt die GPU-Simulation exklusiv
     auf der RTX 3090 aus und kehrt danach regulär zurück — **der nächste Agent-Turn weckt
     `muse` automatisch mit vollständig erhaltenem Gesprächskontext wieder auf!**
   - Nur sehr kleine Sektor-Läufe (`< 200 MB VRAM`, ohne `--ganze-laenge`) dürfen bei Bedarf
     auch direkt neben Ollama im verbleibenden 4-GiB-Rest-VRAM laufen.
3. **Niemals Dateien unter `cae_orchestrator/ema_*.py` ändern.** Alle Ausgaben landen ausschließlich
   in `~/cae_projekte/<pid>/charts/`.
4. **Ehrliche Modellgrenzen nennen:**
   - Stufe 1 (`sperrluft_netzwerk.py`): 1D-Drucknetzwerk + Bilgen-Boulos-Korrelation + 1D-Tropfen-Ballistik
     (homogenisierter Ölnebel-Proxy, kein Wand-Ölfilm).
   - Stufe 2 (`cae_cli.py luftspalt`): FluidX3D GPU-LBM (Taylor-Couette LES + Lagrange-Öltröpfchen),
     zeigt Strömungsfeld, axiale Austragung & Partikel-Verteilung, aber keinen geschlossenen Ölfilm.

---

## Stufe 1 — Analytisches 1D-Drucknetzwerk, Verlustbilanz & Tropfen-Ballistik

Führe die Parameterstudie für die reale Motorgeometrie (`meta.json`) aus und prüfe den Sweet Spot
der Einlass-Drossel (`6 / 8 / 10 / 12 mm`), Eigen-Fliehkraftdruck $\Delta p_{\text{cent}}$,
Coriolis-Eigenbedarf $P_{\text{Coriolis}}$ und Tropfen-Eindringtiefen (`20–400 µm`):

```bash
cd /home/cae/cae_projekte/hermes/ai-workspace
cae_orchestrator/venv/bin/python \
  .agents/skills/sperrluft-luftspalt-studie/scripts/sperrluft_netzwerk.py \
  --from-project <pid> --rpm-max 20000 --drossel-mm 8 --stuetz-mbar 15 --out-prefix sperrluft_muse
```

Prüfe anschließend eine zweite Drossel-Variante (z. B. `--drossel-mm 6` vs. `--drossel-mm 10`,
oder ohne Stützgebläse `--stuetz-mbar 0`), um die Empfindlichkeit bei Niedrigdrehzahl (`5.000 1/min`)
und Volldrehzahl (`20.000 1/min`) zu quantifizieren!

Erzeugte Dateien:
- `~/cae_projekte/<pid>/charts/sperrluft_muse_studie.png`
- `~/cae_projekte/<pid>/charts/sperrluft_muse_studie.json`

---

## Stufe 2 — 3D-GPU-CFD-A/B-Vergleich im Luftspalt (FluidX3D auf RTX 3090)

Vergleiche **Fall A (ohne Sperrluft, nahezu reine Taylor-Couette-Zirkulation)** gegen
**Fall B (mit Sperrluft aus der Stufe-1-Auslegung, `v_ax ≈ 2,3–4,0 m/s`)**!

1. **Zuerst VRAM-Vorschau (`--kosten`):**
   ```bash
   cd /home/cae/cae_projekte/hermes/ai-workspace/cae_orchestrator
   venv/bin/python cae_cli.py luftspalt --from-project <pid> --rpm 20000 --u-axial 2.3 --kosten
   ```
   (Nur fortfahren, wenn VRAM `< 1000 MB`!)

2. **Fall A — Referenz OHNE Sperrluft (`--u-axial 0.1`):**
   ```bash
   venv/bin/python cae_cli.py luftspalt --from-project <pid> --projekt <pid> \
     --rpm 20000 --u-axial 0.1 --axial-mm 18 --partikel 6000 --dauer-ms 2.0 --bilder 16 --fps 12 --json
   ```
   Danach die erzeugten Plots/Kennwerte sichern, damit Fall B sie nicht überschreibt:
   ```bash
   cp ~/cae_projekte/<pid>/charts/fx3d_luftspalt_feld.png ~/cae_projekte/<pid>/charts/sperrluft_fallA_ohne_feld.png
   cp ~/cae_projekte/<pid>/charts/fx3d_luftspalt_kennwerte.png ~/cae_projekte/<pid>/charts/sperrluft_fallA_ohne_kennwerte.png
   ```

3. **Fall B — MIT Hohlwellen-Sperrluft (`--u-axial 2.5` oder gemessenes `v_ax` aus Stufe 1):**
   ```bash
   venv/bin/python cae_cli.py luftspalt --from-project <pid> --projekt <pid> \
     --rpm 20000 --u-axial 2.5 --axial-mm 18 --partikel 6000 --dauer-ms 2.0 --bilder 16 --fps 12 --json
   ```
   Sichern:
   ```bash
   cp ~/cae_projekte/<pid>/charts/fx3d_luftspalt_feld.png ~/cae_projekte/<pid>/charts/sperrluft_fallB_mit_feld.png
   cp ~/cae_projekte/<pid>/charts/fx3d_luftspalt_kennwerte.png ~/cae_projekte/<pid>/charts/sperrluft_fallB_mit_kennwerte.png
   ```

Vergleiche gezielt aus beiden JSON-Ausgaben:
- axiale mittlere Geschwindigkeit & Austragungsrate / Verweilzeit der Ölnebel-Tröpfchen,
- Partikelanteil in den Statornuten vs. am Rotor / im Luftspalt,
- simulierte Luftspalt-Reibung / Windage-Referenz & Taylor-Zahl $Ta$.

---

## Stufe 3 — Strukturierter Ingenieurbericht

Schreibe `~/cae_projekte/<pid>/charts/sperrluft_muse_bericht.md` auf Deutsch mit genau diesen Abschnitten:
1. **Fragestellung & Randbedingungen** (exakte Motorgeometrie aus `meta.json`, Drehzahlbereich)
2. **Stufe 1 — 1D-Drucknetzwerk & Verlustbilanz** (Tabelle Drossel `6 / 8 / 10 mm`, $\Delta p_{\text{cent}}$, $\dot{V}$, $v_{\text{ax}}$, $P_{\text{Coriolis}}$, Netto-Einsparung gegen `1 % / 2 % / 5 %` Ölnebel)
3. **Tropfen-Ballistik & 2-Stufen-Barriere** (Eindringtiefen `20–400 µm` → warum ein mechanischer Abprall-Kragen für `>100 µm` + Sperrluft für `<100 µm` zwingend zusammengehören)
4. **Stufe 2 — FluidX3D 3D-GPU-CFD-A/B-Vergleich** (exakte gemessene Kennwerte Fall A vs. Fall B + erzeugte Bildpfade)
5. **Konstruktive Empfehlung & offene Prüfpunkte** (Einlass-Drossel, 2,5-mm-Zwischenscheibe in Skew-Mittenfuge, Zyklon-Ölabscheider, koaxiale Doppel-Lanze vs. reine Stator-/Wickelkopf-Ölkühlung)
6. **Ehrliche Modellgrenzen** (kein geschlossener Wandfilm, keine thermische Kopplung in LBM, Prüfstandsbedarf).
