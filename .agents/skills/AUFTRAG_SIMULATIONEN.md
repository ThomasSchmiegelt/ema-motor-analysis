# Simulations-Auftragspaket für Hydrogen / Muse (`20261230_113128` — 3-in-1-E-Achse)

**Referenzgeometrie:** 45-Teile-B-Rep-Komplettmodell (`47/47` Kollisionspaare = `0,000 mm³`, `130,26 kg`), inkl. gestanzter 2.5D-Rotor-Kühlkanäle (`L1–L5`), nach außen aufgeweiteter Hairpins, 800-V-SiC-LE mit internem `Ø 16 mm`-O-Ring-Übergabekanal und integriertem Planetengetriebe `i = 5,000`.

## Schnellstart (alle 8 Pakete in einem Rutsch — minimaler Tokenverbrauch!)

```bash
cd /home/cae/cae_projekte/hermes/ai-workspace
# Alle 8 CPU-Berechnungen (~2-4 min, kein GPU/VRAM-Konflikt mit Muse!):
bash .agents/skills/run_alle_auftraege.sh 20261230_113128

# Optional inkl. GPU-CFD-Konfigurationen (VRAM-sicher über gpu_exklusiv.sh):
bash .agents/skills/run_alle_auftraege.sh 20261230_113128 --mit-gpu
```

---

## Einzelaufträge (`A-01` bis `A-08`) — direkt an `Hydrogen` oder `muse` übergebbar

| Auftrag | Thema | Skill | Hardware & Zeit | Befehl |
|---|---|---|---|---|
| **`A-01`** | **Verzahnungs- & Lagerkräfte** (`DIN 3990`, `ISO 281`, `CalculiX`) | `getriebe-lager-mechanik` | CPU (~5 s) | `python3 .agents/skills/getriebe-lager-mechanik/scripts/run_getriebe_lager_mechanik.py --projekt 20261230_113128 --mit-ccx` |
| **`A-02`** | **Wasserkühlung Reihenschaltung** (`LE Pin-Fin → Intern Ø 16 mm → 6-Kanal-Stator`) | `wasserkuehlung-reihenschaltung` | CPU (~3 s) / GPU optional | `python3 .agents/skills/wasserkuehlung-reihenschaltung/scripts/run_wasserkuehlung_studie.py --projekt 20261230_113128` |
| **`A-03`** | **800-V-SiC-Inverter & Platine** (`V_DS`-Überschwinger, SVPWM, DC-Link, Busbar, `IPC-2152`, `IEC 60664-1`) | `inverter-platine-simulation` | CPU (~3 s) | `python3 .agents/skills/inverter-platine-simulation/scripts/run_platine_inverter.py --projekt 20261230_113128` |
| **`A-04`** | **Öl im Luftspalt & Sperrluftvorhang** (`L1`-Optimierung, Bilgen-Boulos, `FluidX3D` 3D-CFD) | `sperrluft-luftspalt-studie` & `blechpaket-kanal-kuehlung` | CPU (~3 s) / GPU via `gpu_exklusiv.sh` | `python3 .agents/skills/blechpaket-kanal-kuehlung/scripts/luftspalt_verluste_dualfeed.py` *(für 3D-GPU-CFD: `bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh ...`)* |
| **`A-05`** | **Ölverteilung & Planschverluste im Getrieberaum** (`20.000 / 4.000 1/min`, Trocken- vs. Nasssumpf) | `getriebe-oelverteilung-cfd` | CPU (~3 s) / GPU via `gpu_exklusiv.sh` | `python3 .agents/skills/getriebe-oelverteilung-cfd/scripts/run_getriebe_oel_cfd.py --projekt 20261230_113128` |
| **`A-06`** | **Räumliche 2D-Temperaturverteilung** (`Gmsh + Elmer HeatSolve`, A/B-Vergleich, 30-s-Peak, Pin-Fin-Opt `4 mm`) | `thermik-temperaturverteilung` | CPU (~20 s) | `python3 .agents/skills/thermik-temperaturverteilung/scripts/run_thermik_verteilung.py --projekt 20261230_113128` |
| **`A-07`** | **2D/2.5D-Magnetfeld** (`Gmsh + Elmer MagnetoDynamics2D`, `r=71 mm`-Ölkanäle, `L1`, 4-Stufen-Schrägung, Entmag, NVH) | `elmer-magnetfeld-studie` | CPU (~2 min) | `python3 .agents/skills/elmer-magnetfeld-studie/scripts/run_elmer_magnetfeld.py --projekt 20261230_113128` |
| **`A-08`** | **Gesamtsystem-Wirkungsgradkennfeld & WLTP-Verbrauch** | `system-wltp-gesamtbilanz` | CPU (~3 s) | `python3 .agents/skills/system-wltp-gesamtbilanz/scripts/run_system_wltp.py --projekt 20261230_113128` |

---

## Fertige Übergabe-Prompts (Copy-Paste für `Hydrogen` / `muse`)

### Prompt 1 — Kompletter Rechendurchlauf (`A-01` bis `A-08`)
> Führe im Repo `/home/cae/cae_projekte/hermes/ai-workspace` das Skript `bash .agents/skills/run_alle_auftraege.sh 20261230_113128` aus. Lies danach ausschließlich die erzeugten `*_ergebnis.json`-Dateien unter `~/cae_projekte/20261230_113128/charts/` ein, prüfe alle `gates` und erstelle eine kompakte Gesamttabelle mit allen roten/kritischen Gates und konkreten konstruktiven Empfehlungen. Ändere keine Dateien unter `cae_orchestrator/ema_*.py`.

### Prompt 2 — Nur `P0` Elmer-Magnetfeld + `P2` Elmer-Thermik (Nachweis der 2.5D-Stanzkanäle)
> Nutze die Skills `elmer-magnetfeld-studie` und `thermik-temperaturverteilung` für Projekt `20261230_113128`. Prüfe die magnetische Brückensättigung über den `r=71 mm`-Ölkanälen (`< 1,95 T`), den Momentverlust der `3 mm`-`L1`-Luftscheibe, die Entmagnetisierungsreserve bei `110 °C` sowie `T_Magnet` und die `4 mm`-Pin-Fin-Optimierung für `T_j,SiC`. Berichte nur die gemessenen Zahlen aus den erzeugten JSONs.

### Prompt 3 — GPU-CFD-Vertiefung (Luftspalt-Öl + Getriebe-Ölverteilung, VRAM-sicher neben Ollama)
> Nutze die Skills `sperrluft-luftspalt-studie` und `getriebe-oelverteilung-cfd` für `20261230_113128`. Starte jeden GPU-Lauf zwingend über `bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh ...` (Ollama-Winterschlaf) und berichte danach Partikelzahlen, Planschverluste und Absaugraten.

## Regeln für alle ausführenden Agenten
1. **Keine Zahlen schätzen oder erfinden** — nur Werte aus den erzeugten `*_ergebnis.json` berichten.
2. **Kein Eingriff in `cae_orchestrator/ema_*.py`** — das Werkzeug bleibt unverändert.
3. **VRAM-Schutz:** Jeder FluidX3D- oder Blender-CUDA-Lauf läuft zwingend über `gpu_exklusiv.sh`.
