# TODO — E-Maschinen-Auslegung (200 kW / 350 Nm / 20.000 1/min)

Stand: 2026-12-29 (letzter Commit: `b58eb18` auf `main` & `mehrkoerper-eben`)

## Bereits erledigt
- HT-NdFeB-Magnetklassen ergänzt (`ndfeb_n42sh` 150 °C, `ndfeb_n42uh` 180 °C, `ndfeb_n35eh` 200 °C) in `ema_pipeline.py`, `ema_text2ema.py`, `ema_screen.py`, `ema_vkn.py`.
- Closed-Loop-Optimierer `cae_orchestrator/ema_schleife.py` + `cae_cli.py schleife` gebaut (inkl. `airgap` 0,6–2,0 mm, Hohlwelle `shaftBoreD`, `windingType`, `g_nut_passt`, `rotor_lam >= 16.000 1/min` auf `steel_42crmo4`, `axialLen` bis `560 mm`).
- Variantenspeicher befüllt: `~/cae_projekte/_db/varianten.jsonl` (**60 Varianten** inkl. `werkzeug_hash`, auch verworfene — bereit für späteres Surrogat-Training).
- Volle `entwurf`-Läufe abgeschlossen:
  - `20261229_192832` (`L=460 mm`, `ndfeb_n35eh`, `rundraht`, `295,7 kg`, `8/9` Sicherheit grün, `Demag +0,545 T`, `T_mag=173 °C`, offen: `rastmoment`).
  - `20261229_212313` (`L=280 mm`, `ferrite`, `hairpin`, `g=1,8 mm`, Hohlwelle `42 mm`, `140,5 kg`, `T_mag=68 °C`, `T_wick=59 °C`, `Sätt=74 %`, `7/9` grün; offen: `entmagnetisierung -0,161 T`, `rastmoment 135 Nm`) + Getriebe (`i=9,5`, `η=98,88 %`, `26,29 kg`), Umrichter (`800 V / 800 A`), 3-Platinen-Layout (`inverter_20261229_212313`).
- Entmagnetisierungs-Recherche Ferrit vs. NdFeB durchgeführt (Kniepunkt, $\alpha_{B_r}$, $\beta_{H_{cJ}}$, Kaltstart −40 °C bei Ferrit vs. Hitze bei NdFeB).

## Offene nächste Schritte
1. **Entmagnetisierungs-feste ~140-kg-Variante rechnen (`entwurf` + `sicherheit` + `systempaket`):**
   - Basis `20261229_212313` (`OD=290, ID=210, L=280, g=1,8 mm, shaftBoreD=42 mm, hairpin`) testen mit `ndfeb_n42sh` (`150 °C` Grenze) **und/oder** dickeren Ferrit-Magneten (`magThick = 5–6 mm`), Ziel: `T_mag ≈ 70–100 °C` & `Demag-Reserve > 0 T` (dicht an `9/9` Gates grün).
2. **Rastmoment senken:** Schrägung oder Bruchloch-Nutzahl (`p/Q`) prüfen, um `rastmoment` unter die Schwelle zu bringen.
3. **Wellenverbindung für 20.000 1/min:** Querpressverband-Lösedrehzahl lag bei `13.605–14.139 1/min` → Formschluss/Verzahnung oder höhere Überdeckung prüfen.
4. **Kleine Werkzeug-Fixes (bei Bedarf):**
   - `cae_cli.py systempaket` ruft für `platine` `python3` statt `cae_orchestrator/venv/bin/python` auf (`ModuleNotFoundError: flask`).
   - `ema_schleife.py`: `sensitivitaeten()` von univariat auf normiert/multivariat umstellen; `entmagnetisierung`-Prüfung optional mit aufnehmen.
   - `ema_schleife.py`: Ferrit-Kaltstart (`−40 °C`) als Hinweis/Gate berücksichtigen.
5. **2D-Surrogat (`physics_surrogate/`) — bewusst zurückgestellt:** erst wieder aufnehmen, wenn die geschlossene Auslegungsschleife genug berechnete Varianten (`varianten.jsonl`) gesammelt hat (`:5300` läuft bereits live mit `/predict/fdm`).

## Vereinbart für 2026-12-30 (in Reihenfolge)
- [x] `ema_recherche` aufgebaut (FTS5 + `wissensgraph.sqlite` + `S17` Bleche/Nuten/Magnettaschen + `S11` Kühlung + `S18` Physik/Berechnung + 3 Saint-Langma-Kataloge + 16 Munro-Live-Transkripte + `cae_cli.py fachwissen`).
- [x] EMA-Werkzeug erweitert (`werkzeug_hash: 88bd03bb2a77`): echte `Hcj(T)`-Entmagnetisierung + Ferrit-`−40 °C`-Kältetest, `g_demag` in `ema_schleife.py`, `ndfeb_n42eh/n42ah/n38vh`, `smco_32h`, `no20/no27/no30`, `cofe_hiperco50`, `cmd_systempaket` → `venv/bin/python`.
- [x] Volle `ema_recherche`-Warteschlange (`task-2082`, `muse-glimmer-1.5:ctx100k`) abgeschlossen (`575/648 = 88,7 %` Belege, **251 Artikel, 771 DB-Knoten / 865 UI, 1.736 Kanten, 752 Aussagen, 92 Werkstoffe**, `wissensgraph.html` 641 kB, `node --check: rc=0`).
- [x] **Benchmark Runde 5** (`run_model_benchmark_v5.py`, `werkzeug_hash: 88bd03bb2a77`): **Erster `9/9 BESTANDEN`-Lauf!** (`qwen4:ctx100k` → `20261230_Bench5_B_qwen4_strict`, `532,1 kW / 321,7 Nm`, `T_mag=102,6 °C`, `T_wick=74,5 °C`, `Sätt=54,3 %`, `FEM SF=2,31`, `Rast=4,00 %`, `13.754 tok` [−61 % vs. R4], inkl. Getriebe `i=5,0` & 800-V-3-Board-Platine).
- [x] **Nach dem Benchmark: Realistischere Hairpin-Nuten & Magnettaschen in 3D (`ema_freecad.py`) UND in der HTML-Darstellung (`oberflaeche/sim.js`):** `slotOpeningRatio`, `toothTipMm`, `slotFilletMm`, `showLiner` (Nomex-Liner + Hairpin-Kantenradius + `_r_lane`-Zahnlippen-Abstand), `bridgeOuterMm`, `bridgeInnerMm`, `barrierShape` (`obround`/`contour`), `rotorCoolHoleD` (axiale Kühl-/Erleichterungsbohrungen), 3D-`skew_segments` (*step skew*).
- [x] **Werkzeug-Befund `E-103` (`ema_thermal.py:315-345`, `solve_steady`) behoben:** `P_Mag_eddy` physikalisch an Magnetvolumen, `rho_el` & Skin-Tiefe gekoppelt (`Bench5_A`: `66.413 → 404,6 W`; `Ferrit`: `7,2 W`) + `thermal_warning` ab `>350 °C`.
