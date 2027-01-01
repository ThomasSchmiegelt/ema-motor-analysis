---
name: blechpaket-kanal-kuehlung
description: >-
  Fertigungsgerechte 2.5D-Stanzpaket-Kanalgestaltung für Hochdrehzahl-E-Maschinen
  (Schichtprinzip wie 3D-Druck aus verschieden geschnittenen Elektroblechen statt
  separater Röhrchen oder Tieflochbohrungen): abgestufte Dual-Feed-Hohlwelle mit
  Mittenabsatz, eingestecktes einstellbares Sperrluft-Rohr, radial versetzte
  Gegenstrom-Ölkanäle direkt im Rotorblechpaket, Endscheiben-Ölschleudern sowie
  getrennte A-/B-Ölabsaugung und A-/B-Entlüftung. Immer verwenden bei
  Rotor-Innenkühlung, kombinierten Luft-/Öl-Hohlwellen oder Blechpaket-Kühlkanälen.
---

# 2.5D-Blechpaket-Kanalgestaltung & Dual-Feed-Hohlwelle (`IK-05`)

## Grundprinzip (Fertigungsgerecht statt Röhrchen!)

Ein Rotor- oder Stator-Blechpaket besteht aus hunderten dünnen Elektroblechen (z. B. `0,20 mm NO20`), die **schichtweise wie beim 3D-Druck** mit unterschiedlichen Stanz- oder Laserschnitt-Konturen (`L1`–`L5`) geschnitten und aufeinandergestapelt werden:

- **Keine separaten Röhrchen im Blechpaket!** Alle axialen und radialen Kühl- und Sperrluftkanäle sind **gestanzte Hohlräume** direkt im gestapelten Blechpaket.
- **Bohrungen gibt es NUR in der Welle** (einfache radiale Querbohrungen in der abgestuften Hohlwelle).
- **Null Kreuzung zwischen Sperrluft und Kühlöl:** Luft-Speichen und Öl-Speichen werden winkelmäßig um mindestens `20°–30°` gegeneinander verdreht und drehsymmetrisch angeordnet (keine Unwucht bei `20.000 1/min`).

## Die 5 gestanzten Blech-Typen im Rotorpaket (`L1`–`L5`)

| Schicht-Typ | Axialbereich (Beispiel `L = 230 mm`) | Stanz-/Laserschnitt-Geometrie | Funktion |
|---|---|---|---|
| **`L1` Mitten-Luftblech** | `z = −1,5 .. +1,5 mm` (`15 × 0,20 mm`, nur `1,3 %` Aktivlänge!) | **`6` radiale `3 × 4 mm`-Speichenschlitze (`72 mm²`)** (`30°, 90°, 150°, 210°, 270°, 330°`; optional `4 × 4 mm` = `96 mm²` bei hoher `Δp_AB`) + `6` axiale Öl-Durchgangslöcher (`Ø 6,0 mm`, `20°` versetzt) | Leitet Sperrluft aus dem Wellenabsatz in den Luftspalt (`Δp_AB,krit = 12,0–20,0 mbar`, `333–439 W` Eigenbedarf), ohne die Ölkanäle zu kreuzen |
| **`L2` Standard-Aktivblech** | `|z| = 1 .. 103 mm` | V-Magnettaschen + Erleichterungsbohrungen + **`6` axiale Öl-Stanzlöcher (`Ø 6,0 mm` auf `r_oil`)** | Führt Gegenstrom-Kühlöl direkt unter den NdFeB-Magneten durch beide Rotorhälften |
| **`L3` B-Öl-Verteilerblech** | `z = −109 .. −103 mm` (`30 × 0,20 mm`) | **`3` radiale Speichenschlitze Typ 3** (`250°, 10°, 130°`, `r = r_shaft → r_oil`) + `3` geschlossene axiale Durchgangslöcher für Typ 4 | Koppelt die B-Hohlwellenbohrungen an die 3 axialen B→A-Ölkanäle |
| **`L4` A-Öl-Verteilerblech** | `z = +103 .. +109 mm` (`30 × 0,20 mm`) | **`3` radiale Speichenschlitze Typ 4** (`110°, 230°, 350°`, `r = r_shaft → r_oil`) + `3` geschlossene axiale Durchgangslöcher für Typ 3 | Koppelt die A-Ringraum-Wellenbohrungen an die 3 axialen A→B-Gegenstromkanäle |
| **`L5` End-Deckbleche** | `|z| = 109 .. 115 mm` (je `30 × 0,20 mm`) | Schließen die radialen Speichenschlitze axial ab; lassen je Seite **nur die 3 ankommenden Gegenstrom-Austritte offen** (`Typ 3` an A, `Typ 4` an B) | Verhindert Kurzschluss am Eintritt und zwingt das Öl durch das gesamte Blechpaket bis zur gegenüberliegenden Endscheibe |

## Mechanik der abgestuften Dual-Feed-Hohlwelle (`1/2`) & des Sperrluftrohrs (`5/6`)

1. **Abgestufte Hohlwelle (`1/2`):**
   - Einteilige Hohlwelle (`Ø 60 mm` außen, `Ø 42 mm` innen links & rechts).
   - **Innerer Mittenabsatz** (`z = −34 .. +34 mm`, `Ø 24 mm` innen) mit `2,2 mm` breiter innerer Luft-Verteilernut bei `z = 0` und `6` radialen `2 × 2 mm`-Wellenbohrungen (`6`) direkt auf `L1`.
   - Einfache radiale Öl-Querbohrungen (`Ø 5,2 mm`) bei `z = −106 mm` (`3×` Typ 3) und `z = +106 mm` (`3×` Typ 4).
2. **Eingestecktes Sperrluft-Rohr (`5`):**
   - Steckt von der A-Seite koaxial durch den A-Öl-Ringraum (`r = 10,8 .. 21 mm`) bis in den Mittenabsatz (`z = −30 mm`) und ist **am inneren Ende fest verschlossen**.
   - **2 × FKM-Dichtringe** im Mittenabsatz (`z = ±21 mm`) trennen die Sperrluft hermetisch von der B-Ölkammer (links) und dem A-Öl-Ringraum (rechts).
   - **Stufenlos einstellbar (`0 .. 100 %`):** Durch axiales Verschieben des Rohrs `5` von außen überdecken die `6` Austrittsöffnungen (`6`) die `2,2 mm`-Verteilernut stufenlos — ganz ohne Innengewinde in der rotierenden Welle.
3. **Gegenstrom-Prinzip (`3` B→A & `4` A→B) + Endscheiben-Ölschleudern:**
   - Alternierende Kanäle (`3×` B→A und `3×` A→B im Wechsel) sorgen für eine **axial nahezu konstante Magnettemperatur** über beide Rotorhälften.
   - An beiden Stirnseiten (axial **außerhalb** der 2-Zahn-Endkragen-Labyrinthe!) schleudern `2 × 12` schräge Bohrungen in den Endscheiben das Öl per Fliehkraft direkt von innen auf die langen A- und B-Hairpin-Wickelköpfe.
4. **Gehäuse-Peripherie (zwingend beidseitig wegen Stator-Trennung!):**
   - **Getrennte Ölabsaugung auf A- UND B-Seite** (zwei trichterförmige Trockensumpf-Taschen unten mit Schwallblech, Feinsieb & Stutzen → Saug-Sammler oder Tandem-Pumpe).
   - **Getrennte Entlüftung auf A- UND B-Seite** (zwei Zyklon-/Prallblech-Dome oben, frei vom Inverter-Montagepad) — senkt die A/B-Kammerdruckdifferenz `Δp_AB` massiv.

## Verbindliche Auslegungs- & Prüfregeln (Checkliste)

1. **Querschnitt der `6` Sperrluft-Speichen (`L1`, belegt durch 1D-Netzwerk & `74,4 Mio.`-Zellen-FluidX3D-CFD an `20261230_113128` @ `20.000 1/min`):**
   - `6 × (2 × 2 mm)` = `24 mm²` ist **zu eng** (`Δp_AB,krit = 1,2 mbar`, CFD: `p_M = 1,2 < p_A = 2,7 mbar`, `67` Ölpartikel im Spalt).
   - **Empfohlenes Optimum:** **`6 × (3 × 4 mm)` = `72 mm²`** (`Δp_AB,krit = 12,0 mbar` > `8 mbar` bei A-/B-Entlüftung, `333 W` Eigenbedarf) bzw. **`6 × (4 × 4 mm)` = `96 mm²`** (`Δp_AB,krit = 20,0 mbar`, `439 W`, CFD: `p_M = 3,5 > p_A = 3,1 mbar`, Ölnebel im Spalt von `327` auf `6` = **`−98,2 %`** reduziert!). Feindrosselung im Betrieb über axiales Verschieben von Sperrluft-Rohr `5`.
   - **Verlustbilanz @ `20.000 1/min`:** Var B (`2,52 kW` gesamt inkl. `1,97 kW` trockenem 42-Nut-Spalt, `0,22 kW` Labyrinth, `0,33 kW` Eigenbedarf) vs. Var A (`12,13 kW` bei `1 %` bzw. `20,20 kW` bei `2 %` Ölnebel) → **`+9,6` bis `+17,7 kW` Netto-Ersparnis (`+4,8` bis `+8,8 %`-Punkte η @ 200 kW S1)**.
2. **Mindeststeg zu Magneten:** `r_oil + d_oil / 2 <= R_mag_min − 4,0 mm` (Referenz `20261230_113128`: `71 + 3 = 74,0 mm` vs. `R_mag_min = 78,77 mm` → `4,77 mm` Stahlsteg, `0,000 mm³` Kollision).
2. **Umfangsabstand Luft vs. Öl:** `Δφ >= 20°` zwischen jeder Luftspeiche (`30°, 90°, 150°, 210°, 270°, 330°`) und jedem Ölkanal (`250°/10°/130°` bzw. `110°/230°/350°`).
3. **Drehsymmetrie / Wucht:** Luftspeichen `6`-fach (`60°`), Ölkanäle je Richtung `3`-fach (`120°`) symmetrisch → statische & dynamische Unwucht = `0`.
4. **B-Rep-Verifikation in FreeCAD:** Kanal-Hohlräume immer als **Booleschen `cut()` direkt am Rotor-Solid** abbilden (nie als separate Rohrkörper!), danach `common().Volume < 1,0 mm³` gegen `Magnets_N/S`, `Shaft_Stepped`, `Air_Tube` und `Housing` prüfen.
5. **Visualisierung & Interaktion:** Im 3D-Viewer (`sketch-to-prompt`) Schnitt-Slider auf `x = r_oil · cos(φ_oil)` (z. B. `−24,3 mm`) schieben, um die gestanzten Hohlräume direkt im Blechpaket zu inspizieren.

## 3-in-1-Gesamtintegration (LE-Wasserkühlung, Planetengetriebe & Hairpins)

Referenz-Stand `20261230_113128` (`scripts/baue_motor_gehaeuse.py` & `scripts/baue_hairpin_wickelkoepfe.py`, **45 Einzelteile, 47/47 B-Rep-Kollisionspaare = `0,000 mm³`, `130,26 kg`**):

1. **800-V-SiC-LE mit interner Wasserkühlungs-Reihenschaltung (ohne Außenbrücke):**
   - **Keine externe Kühlwasserbrücke** zwischen LE und Stator: stattdessen ein **interner vertikaler Übergabekanal (`Ø 16 mm`)** durch einen massiven Gussdom im Montagepad (`y = -168 mm`, `x = 0, z = -80 mm`) mit **O-Ring in gefräster Nut** direkt vom Boden der 60-Pin-Fin-Kammer in **Kanal 0** des 6-Kanal-Stator-Wassermantels.
   - Nach außen genau **2 verschraubte 2-Loch-VDA-Ovalflansche (`2× M6`)**: Kaltwasser-Einlass an der LE (`-X`, mittig frei zwischen den außenliegenden M8-Schraubohren) und Auslass am Stator (`-X`, `z = +80 mm`).
   - **HV-Phasenanschlüsse (`U/V/W`)** zwingend auf der **B-Schweißseite** (`-Z`, nicht A-U-Kronenseite!), mit `≥ 5 mm` geschlossener IP6K9K-Rückwand und getrennten Gate-Driver-/Control-PCBs (keine Kollision mit dem DC-Link).
2. **Integriertes koaxiales Planetengetriebe (`i = 5,000`, `DIN 3990`) & 3-in-1-Ölsumpf:**
   - Verzahnung **`m = 2,25 mm`, `z_S = 28`, `4× z_P = 42` (`0°/90°/180°/270°`), `z_H = 112`, `b = 46 mm`** (`SF_H ≈ 2,49` @ `320 Nm` → `1.600 Nm`) ergibt `R_Hohlrad,a = 139 mm` → Getriebegehäuse `R_a = 148,5 mm < r_PCD = 162 mm` → **voller Stecknuss-Freigang** an allen `12× M8`-Flanschschrauben (`SHIELD_BOLT_DEGS`).
   - A-Lagerschild als Zwischenwand (`6012` + A-RWDR), Frontdeckel mit axialem Hohlrad-Haltebund (`6016` + Abtriebs-RWDR `80×100×10`), hohle Abtriebswelle (`R_in = 17 mm` → freier Durchgang für Sperrluft-Rohr `5`), geschlossener **B-Drucköl-Einspeisedeckel (`4× M6`)** und fluchtende 3. Trockensumpf-Tasche an einer angehobenen **3-in-1-Saug-Sammelgalerie**.
3. **Kollisionsfreie, nach außen aufgeweitete 3D-B-Rep-Hairpins (`scripts/baue_hairpin_wickelkoepfe.py`):**
   - **Niemals Hairpin-STLs in Z skalieren** (bläht schräge Querschnitte auf und presst Nachbarleiter ineinander!).
   - Echter konstanter Querschnitt (`3,20 × 3,20 mm`) exakt in der `Slot_Liner`-Kavität, 4 getrennte Radien (`dr = 4,05 mm`), **konische Aufweitung nach außen (`+4,2..+6,3 mm`)** für freie Rotormontage/Fügehülse (`R > 95 mm`), paarweise identische Aufweitung auf der B-Schweißseite und Pflichtprüfung `A×B`, `B×C`, `A×C`, Selbstkollision, `Stator`, `Gehäuse`, `Spritzringe`, `Düsen` = **`0,000 mm³`**.

## 3D-GPU-CFD-Simulation der Rotor-Innenkühlung (`0 → 20.000 1/min`, Muse-/PI-tauglich)

Das Skript `scripts/run_rotor_oel_fluidx3d_blender.py` simuliert den kompletten Ölpfad im **mitrotierenden Rotor-Bezugssystem** (`234×234×310 = 17,0 Mio.` Zellen in `~/fluidx3d_cae_rotoroel`, `FP16S + SURFACE + FORCE_FIELD + SUBGRID`): Dual-Feed-Hohlwelle → Querbohrungen → `L3/L4`-Speichen → `6× r=71-mm`-Gegenstromkanäle → Endscheiben-Ölschleudern → A-/B-Hairpin-Wickelköpfe. Der `140°`-V-Schnitt bleibt dauerhaft exakt auf beiden Gegenstromkanälen (`250°` oben `B→A`, `110°` unten `A→B`), während Gehäuse, Stator, Hairpins & Inverter per weltfester Live-Shader-Schnittebene um den Rotor rotieren (`0 → 20.000 1/min`):

```bash
# A) Schneller 3-Frame-Kontrolltest + 4-Panel-Messwerte (v, S/V, Blasen, P_CFD, ~4 min):
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/blechpaket-kanal-kuehlung/scripts/run_rotor_oel_fluidx3d_blender.py \
    --projekt 20261230_113128 --preset test --kompakt

# B) Volles 20-s-Full-HD-Rampen-Video (0 -> 20.000 1/min, 241 Frames @ 12 fps, Live-HUD):
bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \
  python3 .agents/skills/blechpaket-kanal-kuehlung/scripts/run_rotor_oel_fluidx3d_blender.py \
    --projekt 20261230_113128 --preset rampe20s --kompakt
```

- **Kontext- & VRAM-Schutz (`--kompakt`):** Leitet Logs in `cfd_rotor_oel/lauf.log` um, prüft `5/5` automatische Gates in `charts/rotor_oel_cfd3d_ergebnis.json` und erzeugt `charts/rotor_oel_cfd3d_messwerte.png`.
- **Blender-Falle (nie vergessen!):** `bpy.ops.wm.stl_import(global_scale=0.001)` speichert `0.001` in `obj.scale`, nicht in den Vertices — vor `bisect_plane()` immer `obj.data.transform(Matrix.Scale(0.001, 4))` backen; bei weltfester Shader-Schnittebene `transparent_max_bounces = 40` und `ghost_front = False` setzen (sonst Milchglas-Schleier und schwarze Statorzähne).

## Verknüpfung zu anderen Skills & Wissensdatenbank
- **Wissensdatenbank:** `ema_recherche/wissen/innovations_luecken.json` (`IK-05` / `WR-07`) & `wissensgraph.sqlite` (`BEG:BlechpaketKanal25D`, verknüpft mit `IK-04`, `S11`, `S17`, `S30`).
- **Strömungs- & Verlustnachweis:** Skill `sperrluft-luftspalt-studie` (1D-Drucknetzwerk + FluidX3D-3D-GPU-CFD + Luftspaltverluste).
- **Baugruppen-Methodik:** Skill `baugruppen-dekomposition` (`schnittstellen.json`, 0-Kollisionen-B-Rep-Check & FreeCAD-Qualitätsregeln).
