# TODO — E-Maschinen-Auslegung (200 kW / 350 Nm / 20.000 1/min)

Stand: 2026-12-30 22:00 (letzter Commit: `dec595d` auf `main` & `mehrkoerper-eben`)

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
- [x] **Vollständige 3D-E-Achse (`20261230_113128`, `9/9 BESTANDEN`):** `FCGear`-Planetengetriebe (`i=5,0`), `S19` Wälzlager/Dichtungen im Wissensgraphen, echte 3D-800-V-SiC-Platine + 4K/QHD-Cycles-CUDA-Renderings (`eachse_komplett_3d.png`, `eachse_nah_schnitt.png`, `eachse_inverter_nah.png`, `ansicht_eachse_3d.html`) mit korrigierter B-Seiten-Anbindung (`U/V/W`-Busbars an Hairpin-Schweißseite `-z`).
- [x] **Buch-Ereignisprotokoll aktualisiert (`E-105` & `E-106`):** 3D-Rendering-Iteration (`E-105`) und der maschinenbauliche Treffer „LE-Anschlüsse auf U-Kronen-/A-Seite statt Schweiß-/B-Seite“ (`E-106`, markiert mit `!!` für das Buch) festgehalten in `/home/cae/cae_projekte/hermes/buch/ereignissprotokoll_ema/ereignisprotokoll.md`.
- [x] **Nutzer-Konzept `IK-04` / `WR-06` (Hohlwellen-Sperrluftvorhang gegen Luftspalt-Ölverluste):** In Wissensgraph (`S30` × `S11` × `PF03`) eingetragen; Stufe-1-Studie (`sperrluft_studie.png`/`.json`) für `20261230_113128` gerechnet (`Ø 8 mm`-Drossel + `15 mbar` Stützgebläse → `5,37 l/s`, `v_ax = 2,28 m/s`, `219 W` Eigenbedarf, spart `7,8–15,8 kW` ggü. `1–2 %` Ölnebel; Kombi-Erkenntnis: mechanischer Abprall-Kragen für Tropfen `>100 µm` + Sperrluft für Ölnebel `<100 µm`).
- [x] **Stufe-2-Untersuchung `IK-04` (FluidX3D 3D-GPU-CFD + 3D-Blender-Vollschnitt + Ölbedarf + A/B-Druckdifferenz):**
  - **Ölbedarf (`20261230_113128`, Low-Visc ATF, `ΔT = 20 K`):** bei `200 kW S1` `18,5–29,4 l/min` (Vollöl) bzw. **`13,6–18,5 l/min` (Hybrid: Wassermantel Stator + Spritzöl WK/Getriebe)**; `2 × 6` Düsen `Ø 1,2–1,4 mm @ 2 bar` (`13,0–17,6 l/min`); `60–70 %` Ölfracht auf A-Getriebeseite → `Δp_AB ≈ 15–25 mbar`.
  - **Schlüsselerkenntnis A/B-Druckdifferenz (`oelbedarf_ab_druckdifferenz.png`):** Ohne Endkragen-Labyrinth kippt die Sperrluft schon bei `Δp_AB,krit = 0,7 mbar`! Erst **`0,45 mm` 2-Spitzen-Endkragen-Labyrinth + `Ø 14 mm`-Drossel** hebt `Δp_AB,krit` auf **`30,4 mbar`** (`p_Mitte = 25,33 mbar > p_A = 25 mbar`, `465 W` Eigenbedarf) — ergänzt um Gehäuse-Druckausgleich (`Ø 25–30 mm`) für Niedrigdrehzahl (`5.000 1/min`).
  - **3D-FluidX3D Vollmotor im Gehäuse (`60,1 Mio. Zellen`, `~/fluidx3d_cae_sperrluft3d`, `20.000 rpm`, `Δp_AB = +25 mbar`):** Variante A (ohne): `1.547` Ölnebel-Tröpfchen (`8,59 %`) im Spalt, `v_ax = −15,4 m/s` (A→B); Variante B (mit): `p_Mitte = 29,6 mbar > p_A (25,6 mbar)`, `v_ax,A = +5,0 m/s`, `v_ax,B = −34,4 m/s`, **`0` Ölnebel-Tröpfchen (`0,00 %`) im Spalt!**
  - **Renderings & Bericht:** `charts/{sperrluft_3d_vergleich_AB.png, sperrluft_3d_varianteA_ohne.png, sperrluft_3d_varianteB_mit.png, sperrluft_cfd_meridian_vergleich.png, oelbedarf_ab_druckdifferenz.png, sperrluft_gesamtsystem_bericht.md}`.
- [x] **Commit/Push (`dec595d` auf `main` & `mehrkoerper-eben`):** `ema_recherche/` (inkl. `regeneriere.sh` & Web-UI-Regenerieren), Skill `sperrluft-luftspalt-studie` (inkl. `gpu_exklusiv.sh` VRAM-Winterschlaf) und die 3 lokalen Code-Fixes (`ema_freecad.py`, `ema_pcb_3d_blender.py`, `ema_schleife.py`) sauber gepusht.

## Vereinbart für 2026-12-31 — Weiterarbeit 3D-Sperrluft, Ölabsaugung & Gehäuse (`20261230_113128`)
- [x] **Gesamter E-Motor in 3D-CAD-Geometrie mit Dual-Feed-Hohlwelle, korrektem Automotive-Druckgussgehäuse, langen Hairpin-Wickelköpfen, A-/B-Ölabsaugung & A-/B-Entlüftung (`cad_gehaeuse/`):**
  - FreeCAD 1.1.1 B-Rep-Baugruppe (`motor_gehaeuse.FCStd` + `motor_gehaeuse.step` + 26 Einzel-STLs, **`44,99 kg`**, **0 B-Rep-Kollisionen** über alle 16 geprüften Paare inkl. `Stator`, `Rotor`, `Coils_A/B/C`) + `schnittstellen.json`.
  - **Dual-Feed-Hohlwelle:** B-Seite (`−Z`) **Sperrluft-Einlass** → axial einstellbarer **Messing-Trenn- & Drosselkolben** (Feingewinde + **Doppel-FKM-O-Ring** + `SW 12`) → **`6 × (2×2 mm)`-Radialkanäle** (`2 mm`-Mitten-Kanalscheibe = `0,87 %` Aktivlänge); A-Seite (`+Z`) **stehende Edelstahl-Öl-Lanze** → Öl-Verteiler (`z = +52 mm`) → **14 reale `Ø 10 mm`-Rotor-Blechpaket-Kühlbohrungen (`r = 52,7 mm`)** zu A- **und** B-Seite (6 axiale `Ø 9 mm`-Durchgänge `30°` versetzt zu den Luftkanälen!) → **A- & B-Endscheiben-Ölschleudern** (axial außerhalb der 2-Zahn-Labyrinthe) spritzen von innen auf die langen Hairpin-Wickelköpfe (`A: 34,4 mm`, `B: 42,3 mm` + 3-Phasen-Verschaltungsring).
  - **Gehäuse & Peripherie:** 2-teiliger 6-Kanal-Stator-Wasserkühlmantel + 4 EPDM O-Ringe, **getrennte A- & B-Trockensumpf-Ölabsaugtaschen unten** (Schwallblech, Sieb, 2-in-1-Sammler), **getrennte A- & B-Entlüftungsdome oben** (mit Prallblechen, frei vom Inverterpad), Hybridlager `6012` + `DIN 3760`-RWDR, A-Getriebeflansch, 4 Subframe-Aufhängeaugen, 24× `M8`-Schrauben.
  - Verifizierte Studio-Renderings: `charts/{gehaeuse_vollschnitt_180.png, gehaeuse_vollschnitt_medienpfade.png, gehaeuse_detail_dualfeed.png, gehaeuse_aussen_34.png, gehaeuse_detail_absaugung.png}`.
- [x] **Luftspaltverluste exakt berechnet & 3D-FluidX3D-CFD (`74,4 Mio.` Zellen) auf dem finalen Dual-Feed-Gehäuse (A-/B-Absaugung + A-/B-Entlüftung + Rohr `5` + `6` Speichen) abgeschlossen:**
  - **Ergebnis 3D-FluidX3D (`Δp_AB = +8 mbar`, Sumpf `−5 mbar`, `20.000 1/min`):** Var A (ohne): `327` Ölpartikel (`1,64 %`) im Spalt, `p_M = 0,3 < p_A = 2,6 mbar`; Var B1 (`6×2×2 mm` = `24 mm²`): `67` (`0,34 %`, −80 %, aber `p_M = 1,2 < p_A = 2,7 mbar` → zu eng!); **Var B2 (`6×4×4 mm` = `96 mm²` optimiert): `p_M = 3,5 > p_A = 3,1 mbar`, nur `6` Rand-Tröpfchen (`0,03 %`, −98,2 %!), A-/B-Sumpf saugt `586 / 223` aktiv ab!**
  - **Exakte Luftspaltverluste @ `20.000 1/min` (`luftspalt_verluste_dualfeed_AB.png`/`.json`):** Trockener 42-Nut-Spalt `1,97 kW` (+ Labyrinth `0,22 kW`); Var B2 inkl. `333–439 W` Eigenbedarf = **`2,52–2,63 kW`** vs. Var A (`1 %` Ölnebel: **`12,13 kW`**, `2 %` Ölnebel: **`20,20 kW`**, `5 %`: `41,36 kW`) → **Netto-Ersparnis `+9,6` bis `+17,7 kW` (`+4,8` bis `+8,8 %`-Punkte Wirkungsgrad @ 200 kW S1!)**.
  - **Konstruktiver Befund zu `6 × (2×2 mm)`:** Sowohl 1D-Netzwerk (`Δp_AB,krit = 1,2 mbar`) als auch 3D-CFD (`p_M = 1,2 < p_A`) zeigen übereinstimmend, dass `24 mm²` zu eng ist — **Empfehlung:** `L1` auf **`6 × (3×4 mm)` (`72 mm²`, `Δp_krit = 12,0 mbar`, `333 W`)** oder **`6 × (4×4 mm)` (`96 mm²`, `Δp_krit = 20,0 mbar`, `439 W`)** auslegen und per axial verschiebbarem Rohr `5` im Betrieb feindrosseln!
  - Grafiken: `charts/{luftspalt_verluste_dualfeed_AB.png, dualfeed_cfd_meridian_AB.png}`.
- [x] **2.5D-Stanzpaket (`L1–L5`, `6× 3×4 mm`, keine Röhrchen) + vollständige 800-V-SiC-Leistungselektronik (LE) mit Pin-Fin-Wasserkühlung, Kühlbrücke & Verschraubungs-Audit (`cad_gehaeuse/`):**
  - **29/29 B-Rep-Kollisionspaare = `0,000 mm³`**, Gesamtmasse Baugruppe **`92,74 kg`** (`motor_gehaeuse.FCStd` + `motor_gehaeuse.step` + 34 Einzel-STLs inkl. 6-Zweig-`sketch-to-prompt`-Baum).
  - **LE + Pin-Fin-Kühlung:** Hermetisch dichte AlSi10Mg-IP6K9K-Wanne (`8 mm` Seitenwände, `7 mm` B-Rückwand, `14 mm` Deckelflansch), **60 stehende Pin-Fins (`Ø 5,2×12 mm`)** direkt unter 6× SiC-MOSFET-Modulen & 800-V-DC-Link, externe **`LE_CoolantBridge`** (Reihenschaltung Kaltwasser LE → Stator-Kühlmantel), 3× B-HV-Kupferbolzen (`z = -148 mm`, `PEEK Ø 16 mm`) → CNC-AC-Busbars + M6-Muttern, getrennte Gate-Driver- & Control-PCB auf 8× M4-Messingbolzen, oranger HV-DC-Stecker seitlich auf `+X` (A-Entlüftungsdom 100 % frei).
  - **Verschraubungs-Audit komplett umgesetzt:** 6× außenliegende `M8×32` LE-Ohren (`x = ±106 mm`, 100 % von oben mit Stecknuss zugänglich) + 2× `ISO 8734 Ø 8 H7` Passstifte im massiven Boden `(±80, -138/+102)`, 12× `M5×20` Deckelschrauben + FKM-Dichtschnur, 12× `M4×10` SiC-Schrauben, 2×12 `M8×32` A-/B-Lagerschildschrauben mit freigestellten Winkeln (`[15,45,65,115,135,165,195,225,245,295,315,345]°` — frei von Ölsümpfen & Entlüftungsdomen!), 4× `M6×20` Ölsumpf-Flanschschrauben.
  - Verifizierte Renderings: `cad_gehaeuse/{gehaeuse_vollschnitt_180.png, gehaeuse_aussen_34.png, gehaeuse_aussen_links_34.png, gehaeuse_detail_le_kuehlung.png, gehaeuse_detail_getriebe_i5.png}` + aktualisierte `schnittstellen.json`.
- [x] **Integriertes koaxiales Planetengetriebe (`i = 5,000`, `DIN 3990`) + 3-in-1-Gehäuse & `sketch-to-prompt`-Upgrade (`◫ Schattiert` & `⌗ Kanten`):**
  - **39/39 B-Rep-Kollisionspaare = `0,000 mm³`**, Gesamtmasse Komplett-E-Achse (Motor + 800-V-SiC-LE + Getriebe): **`129,20 kg`** (44 Einzel-STLs, 7-Zweig-Baum in `sketch_models/`).
  - Echte Evolventen-Verzahnung (`m = 2,25 mm`, `z_S = 28`, `4× z_P = 42`, `z_H = 112`, `b = 46 mm`, `SF_H = 2,49` @ `320 Nm` → `1.600 Nm`), integriertes verripptes Getriebegehäuse (`R_a = 148,5 mm`, `12× M8×55` / `12× M8×32` auf `PCD 324 mm`), 3. Trockensumpf-Ölabsaugtasche an der unteren **3-in-1-Saug-Sammelgalerie**, Abtriebslager `6016` + RWDR `80×100×10`, hohle Abtriebswelle (`6× M10`-Flansch) mit koaxial durchlaufendem Sperrluft-Rohr `5`.
  - `sketch-to-prompt` um **`◫ Schattiert`** (Taste `F`, per-Part Stencil-Buffer-Schnittflächenfüllung + transparente Schnittebene) und **`⌗ Kanten`** (Taste `E`, `EdgesGeometry`-Bauteilkanten mit Clipping) erweitert und auf GitHub gepusht.
- [ ] **Vereinbarte Simulations-Roadmap auf der fertigen 3-in-1-E-Achse (`20261230_113128`, 45 Teile, 0 Kollisionen):**
  1. **Paket `P0` — 2D- & 3D-Magnetfeldsimulation (`ElmerSolver` + `Gmsh`):** Magnetische Sättigung über den gestanzten Rotor-Ölkanälen (`r = 71 mm`, `Ø 6 mm`), Drehmoment-Einfluss der `3 mm` `L1`-Luftscheibe, 4-Stufen-Schrägung (`8°` Rastmoment/Welligkeit), Magnet-Wirbelströme, lokale Entmagnetisierung & Maxwell-NVH-Kräfte.
  2. **Paket `P2-Wasser` — Wasserkühlung Reihenschaltung (LE 60-Pin-Fin → interner `Ø 16 mm`-Übergabekanal `z = -80 mm` → 6-Kanal-Stator-Wassermantel):** Druckverlust `Δp`, Strömungsverteilung, lokale Wärmeübergangskoeffizienten `h` und konjugierte Temperaturen `T_SiC` / `T_DC-Link` / `T_Stator` (`OpenFOAM`/`FluidX3D` + `Elmer`).
  3. **Paket `P5-Getriebe` — 3D-Ölverteilung im Planetengetrieberaum bei Drehzahl (`20.000 / 4.000 1/min`):** GPU-CFD (`FluidX3D` Free-Surface / VOF mit rotierender Sonne, 4 Planeten, Träger, 4 Spritzdüsen & 3. Trockensumpf-Absaugtasche) für Planschverluste, Zahneingriffs-Benetzung & Absaugleistung.
  4. **Paket `P6-Mechanik` — Verzahnungs- & Lagerkräfte (`DIN 3990` & `ISO 281` + `CalculiX`-FEM):** Zahnkräfte (`F_t`, `F_r`), Flankenpressung `σ_H`, Zahnfußspannung `σ_F`, Sicherheiten `S_H / S_F` (S1 `320 Nm` & Peak), Lagerkräfte & `L_10h`-Lebensdauer für `2× Hybridlager 6012`, `4× Planeten-Nadellager` und `Abtriebslager 6016`.

## Vereinbart für 2027-01-02 — Überarbeiteter Arbeitsplan: Hairpin-U-Krone, Mehrskalen-Luftspalt & KI-Surrogat (`20261230_113128`)

> **Vollständiges, direkt ausführbares Detail-Drehbuch (für Helium / nächste Sitzung):** [PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md](file:///home/cae/cae_projekte/hermes/ai-workspace/PLAN_2027_01_02_MEHRSKALEN_HAIRPIN_KI.md) — enthält alle exakten Dateipfade, Formeln (Bishop-Frame, C1-U-Krone, Stokes/Schiller-Naumann-Partikel, Taylor-Krümmungskraft, Wandschubspannung), JSON-Handoff-Schema, CLI-Aufrufe, PyTorch-MLP-Spezifikation und automatische Abnahme-Gates.
>
> **Ausgangsstand (01.01.2027 Abend) & technische Rahmenbedingungen:**
> - Fein-Zerstäubung (`0,25 mm/Zelle`, `8,95 Mio.` Zellen, `20.000 1/min`) fertig & visuell verifiziert: `charts/wickelkopf_zerstaeubung_fein_20krpm.mp4` (`141` Frames, `8,81 s`), `wickelkopf_zerstaeubung_fein_still.png` (`384 spp`, `clip_start = 0.002`), `wickelkopf_zerstaeubung_fein_analyse.png`, `wickelkopf_zerstaeubung_fein_ergebnis.json` (`We = 55.152`, `Re = 9.100`, `100` Tropfen, `57` `< 1 mm`, `D32 = 1,201 mm`, `S/V = 3,62 m²/L`).
> - **Vorhandene Basis wiederverwenden (nicht neu erfinden!):** `cae_orchestrator/ema_fluidx3d_luftspalt.py` enthält bereits das lauffähige `FluidX3D`-Setup für abgewickelte Luftspalt-Kanäle (`MOVING_BOUNDARIES + SUBGRID Smagorinsky-LES + PARTICLES + VOLUME_FORCE + FORCE_FIELD` + reale Stator-Nutschlitze).
> - **Schutzregeln:** Die 13 gehashten Module aus `ema_werkzeugstand.py` und das Original-Repo `FluidX3D/` bleiben unberührt; alle GPU-Läufe laufen über `gpu_exklusiv.sh`; KI-Training erfolgt **ausschließlich** auf eigenen simulierten Kennwerten (nie auf FluidX3D-Quelltext, Lizenzhinweis in `setup.cpp` bleibt erhalten).

### Block 0 — Sauberer Checkpoint vor CAD-Umbau (~5 min)
- [x] Heutigen Stand (`run_wickelkopf_zerstaeubung_fein.py`, `cae_orchestrator/server.py`, `TODO.md`) auf `main` committen & pushen (`ce121e3`, ohne `spooles.out`).

### Block 1 — CAD-Fix: A-Seiten-Hairpin-U-Krone rund statt dreieckig (~45–60 min)
- [x] **Ursachenanalyse in `.agents/skills/blechpaket-kanal-kuehlung/scripts/baue_hairpin_wickelkoepfe.py` (`build_crown_A` & `make_frame`).**
- [x] **Geometrie-Umbau:** `loft_polyline()` auf rollfreien Bishop-Parallel-Transport + `check_end_rad=True` umgestellt; `build_crown_A()` auf exakt C1-stetigen Parabel-U-Bogen (`DTH_U_FRAC = 0.55`, `H_A = 33.5 mm`, quintischer radialer Spurwechsel) umgebaut.
- [x] **Abnahme Block 1 (Gates):** Alle 12 B-Rep-Kollisionen = **`0.000 mm³`** (`Alle Pruefungen OK = True`), `R_max = 120.37 mm`, `Z_max = 150.31 mm`, `Coils_{A,B,C}_long.stl` (`20.216` Dreiecke/Phase) & `hairpins_kollisionsfrei.FCStd` aktualisiert, runde U-Krone im Blender-Hero-Still bestätigt.

### Block 2 — Übergabe-Vertrag + Konsistenz-Neulauf Wickelkopf (~20–30 min)
- [x] **`run_wickelkopf_zerstaeubung_fein.py` um `cfd_handoff/wickelkopf_to_luftspalt.json` erweitert** (direkt aufgelöste `0,25 mm`-Größen getrennt von `modellannahme_sekundaerzerfall`).
- [x] **Konsistenz-Neulauf auf den runden U-Kronen** (`5.560,1 MLUPS`, `6m30s`): `n_tropfen = 47` (`27 < 1,0 mm`), `D32 = 1,126 mm` (vs. `1,201 mm`), `S/V = 3,09 m²/L` (vs. `3,62`), `am_kupfer = 5.865` (vs. `8.901`), `v_mean = 10,09 m/s`, `v_max = 29,88 m/s`.

### Block 3 — Mehrskalen-Kopplung: Abgewickelter Luftspalt-Streifen (`0,05 mm/Zelle`) (~1,5–2,5 h)
- [x] **Neues Skript `.agents/skills/sperrluft-luftspalt-studie/scripts/run_luftspalt_kopplung.py`** + dedizierte Arbeitskopie `~/fluidx3d_cae_luftspalt_mikro` (`SUBGRID` LES + `FORCE_FIELD` Krümmungskraft + real vermessene Nutschlitzbreite **`2,023 mm`** aus `motor.FCStd` + polydisperses Stokes/Schiller-Naumann-Tracking + Mid-Gap Log-Law-Wandfunktion).
- [x] **Abnahme-Gates Block 3 (`alle_ok: true`):**
  1. Stabilität (`n_nan = 0`, `u_lbm_max < 0,25`, `drift < 2 %`).
  2. Windage-Plausibilität (`δ = 2,0 mm`: `729,6–753,3 W`, `r = 0,615–0,635`; `δ = 0,8 mm`: `1.011,8 W`, `r = 1,207`).
  3. Monotonie (`eta_durchbruch_mean(u_ax=[0, 2.5, 6.0]) = [0.3514, 0.3244, 0.2984]`, **`38 %`** Abweisung von `25 µm`-Nebel bei `u_ax = 6,0 m/s`).
  4. `--kompakt` aktiv.
- [x] **Ausgaben:** `sperrluft_mikro_kopplung_ergebnis.json` & `sperrluft_mikro_kopplung_analyse.png`.

### Block 4 — Optional: KI-Surrogat (`physics_surrogate/`) & WLTP-A/B-Kopplung (~1,5–2 h)
- [x] **20-Punkt-LHS-DoE** (`physics_surrogate/data/erzeuge_luftspalt_doe.py` → `luftspalt_mikro_doe.csv`, `20/20` Läufe `alle_ok: true`, `100` Zeilen in `14m04s`).
- [x] **PyTorch-Residual-MLP** (`physics_surrogate/train/train_luftspalt_surrogat.py` → `luftspalt_mikro_mlp.pt`): Gruppen-Split `16/4` (`val_runs = [5, 11, 13, 16]`): **`R²(P_wind) = 0.9701`**, **`R²(Δp) = 0.9942`**, **`R²(η_durchbruch) = 0.9953`**, **`Inferenz = 0.357 ms`**, **`Monotonie-Fehler = 0.0 %`**, **`alle_ok: true`**.
- [x] **Nicht-destruktive Kopplung in `run_system_wltp.py` (`--surrogat`):** `200 kW S1`: `η = 96,89 %` (`P_gap = 738 W` vs. `2.520 W`), `130 km/h`: `97,11 %` (`143 W` vs. `417 W`), `WLTP`: `14,12 kWh/100 km` (`566 km` vs. `14,20` / `563 km`).

### Block 5 — Abschluss, Galerie & GitHub (~15 min)
- [x] Alle neuen Grafiken visuell geprüft (`read_file`: `wickelkopf_zerstaeubung_fein_still.png`, `sperrluft_mikro_kopplung_analyse.png`, `sperrluft_surrogat_validierung.png`, `system_wltp_analyse.png`). *(Hinweis: `server.py` ist seit dem Shutdown am `01.01.2027` offline; Start bei Bedarf für Live-`/galerie`-Abruf.)*
- [x] Erkenntnisse in `BERECHNUNGSREPORT_EVOLUTION_3IN1_E_ACHSE.md` ergänzt.
- [x] Sauberer Commit & Push auf GitHub (`spooles.out` und `buch/` außen vor).
