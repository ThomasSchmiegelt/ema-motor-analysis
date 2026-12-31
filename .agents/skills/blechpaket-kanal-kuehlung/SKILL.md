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

## Verknüpfung zu anderen Skills & Wissensdatenbank
- **Wissensdatenbank:** `ema_recherche/wissen/innovations_luecken.json` (`IK-05` / `WR-07`) & `wissensgraph.sqlite` (`BEG:BlechpaketKanal25D`, verknüpft mit `IK-04`, `S11`, `S17`, `S30`).
- **Strömungs- & Verlustnachweis:** Skill `sperrluft-luftspalt-studie` (1D-Drucknetzwerk + FluidX3D-3D-GPU-CFD + Luftspaltverluste).
- **Baugruppen-Methodik:** Skill `baugruppen-dekomposition` (`schnittstellen.json`, 0-Kollisionen-B-Rep-Check).
