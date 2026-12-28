---
name: cae-orchestrator
description: Bedient die CAE-Toolchain für E-Maschinen (Geometrie, 2D-Feld, 3D-Elmer, Struktur-FEM, Thermik, Kühlung, Bericht) über cae_orchestrator/cae_cli.py. Verwenden, wenn nach Motorauslegung, Flussdichte, Moment, Wicklung, Magnettaschen, Rotorfestigkeit, Ölkühlung, einem Rechenlauf, einem Projektergebnis oder einem CAE-Bericht gefragt wird.
---

# CAE-Orchestrator bedienen

Rechnet IPM-E-Maschinen: Geometrie (FreeCAD) → EM-Feld 2D/3D (FDM/Elmer) →
Struktur-FEM (CalculiX) → Thermik → Fahrzyklus → PDF-Bericht.

**Diese Datei ist groß (rund 39.000 Token) — das Kontextfenster des Modells hat 98.304.** Lies sie nie ganz. `python3 cae_cli.py hilfe` listet alle Verben mit einem Satz, `python3 cae_cli.py hilfe <verb>` gibt nur die Stellen zu diesem Verb (meist 1–2 k Token), `cae_cli.py <verb> --help` die Optionen.

**Alles läuft über ein CLI, nicht über HTTP von Hand:**

```bash
cd ~/ai-workspace/cae_orchestrator
python3 cae_cli.py <verb> ...
```

## Zuerst immer

```bash
python3 cae_cli.py health
```

Exit-Code 3 heißt: Server läuft nicht. Dann starten und **10 s warten**:

```bash
cd ~/ai-workspace/cae_orchestrator && ./start.sh
```

Exit-Codes durchgängig: `0` ok · `1` Fehler der Gegenstelle · `2` Bedienfehler ·
`3` Server aus · `4` Zeitüberschreitung. Am Code entscheiden, nicht am Text.

**Exit 2 mit „Modul … fehlt in diesem Python" ist kein Befund über die
Auslegung.** `struktur`, `topopt`, `feld2d` und `feld3d` brauchen das
Python-Modul `gmsh`, und das liegt nur in der venv — mit
`cae_orchestrator/venv/bin/python cae_cli.py …` aufrufen statt mit `python3`.
An der Geometrie ist dann nichts geprüft worden; sie zu ändern hilft nicht.
Alle übrigen Verben laufen unter `python3`.

**Bevor du an einer Auslegung etwas entscheidest: lies den Auftrag.**

```bash
python3 cae_cli.py auftrag --projekt <id>
```

`AUFTRAG.md` steht im Projektordner und trägt die **Absicht** — Ziel,
Randbedingungen, frühere Entscheidungen samt Begründung, offene Punkte. Der
Steckbrief sagt, was gerechnet *ist*; der Auftrag sagt, wozu. Was du selbst
entscheidest, gehört hinein:

```bash
python3 cae_cli.py auftrag --projekt <id> --ergaenzen entscheidungen \
    --text "Ferrit statt NdFeB — Kt reicht bei 90 mm Paket, Preis bindet." --quelle pi
```

## Verben

### `entscheide` — zwischen gerechneten Entwürfen wählen (statt selbst zu bewerten)

Bewerte Entwürfe **nicht** nach Gefühl und nicht im Text. Gib die Projekte hinein:

```bash
python3 cae_cli.py entscheide <projekt-a> <projekt-b> --ziel leistungsdichte
```

Das Verb lässt jeden Entwurf durch die Sicherheitstore (`sicherheit`) und die
Magnetschlussmessung laufen, rankt nur die Bestandenen nach EINEM Ziel
(`leistungsdichte` | `moment` | `leicht` | `guenstig` — Kosten je kW Spitzenleistung, relativ, Platzhalterpreise) und nennt den Abstand. Exit `0` = klarer
Sieger · `1` = kein Entwurf besteht (das ist ein Ergebnis: das bindende Tor steht
dabei) · `3` = kein klarer Sieger (unter 5 % Abstand). Bei `3` nimm **nicht**
einfach den Ersten: sag es so, oder rechne genauer. Das Ziel steht im Auftrag —
such es dir nicht selbst aus.

### `magnetschluss` — schließt sich der Magnetfluss im Läufer kurz?

```bash
python3 cae_cli.py magnetschluss --from-project <id>      # Zahl + Bildgegenlese
python3 cae_cli.py magnetschluss --from-project <id> --ohne-bild   # nur die Zahl, ~6 s
```

Die ZAHL (`Streuanteil`) entscheidet; ein Sehmodell liest das gezeichnete Bild nur
gegen und kann sie nie ersetzen. `ok` unter 35 %, `auffaellig` ab 35 %,
`kurzschluss` ab 50 % (Exit 1); ohne Magnete „nicht messbar“ (Exit 2). **Geprüft ist die
Zahl nur für V-Anordnungen und Oberflächenmagnete.** Bei Speichen- und Balkenmagneten
(`spoke`, `bar`) ist ein „Kurzschluss“ ein Hinweis, kein Beleg: sag das so und
verwirf die Bauform nicht allein deswegen. Steiler V-Winkel und dünne Stege treiben
die Zahl hoch.


### `magnetsuche` — Magnetanordnung SYSTEMATISCH suchen, nicht von Hand probieren

```bash
python3 cae_cli.py magnetsuche --from-project <id> --set magShape=v --nur-planen   # ziehen + Layouttor, nichts messen
python3 cae_cli.py magnetsuche --from-project <id> --set magShape=v                 # 8 Messungen parallel, ~2,5 min
python3 cae_cli.py magnetsuche --frisch --set magShape=u --bereich magWidth=20:40 --wellen 3
```

Zieht Kandidaten aus Bereichen, weist die mit ungültigem Layout in Millisekunden ab, misst die am
weitesten auseinanderliegenden **parallel** und ordnet nach Stufe (ok zuerst), dann nach `B_gap`.
Exit 0 = mindestens eine Anordnung mit Stufe ok, 1 = keine (die beste steht trotzdem da), 2 = im Bereich
kein gültiges Layout. **Das ersetzt das Durchprobieren mit `magnetschluss --set …`** (gemessen: 46 Aufrufe in
90 Minuten ohne Ergebnis). Es sagt nur etwas über Magnetschluss und Layout — danach `run analyse`,
`sicherheit`, `entscheide`. Bei `spoke`/`bar` ist die Streuzahl ungeprüft (Warnung steht dabei).

Meldet `magnetschluss` oder `rotor-check` ein **ungültiges Layout**, steht dort jetzt die kleinste
Änderung, mit der es besteht (`→ naechste gueltige Einstellung: --set magWidth=29.08`). Das ist nur eine
Geometrieprüfung (0,4 ms), kein Urteil über den Magnetschluss.

### `erfahrung` — erst frei denken, dann gegen die Erfahrung pruefen

Wenn ein Entwurf saettigt oder du eine Idee hast, frag die Erfahrungsdatenbank, statt eine Faustregel aus dem Gedaechtnis zu nehmen:

```bash
python3 cae_cli.py erfahrung pruefe --from-project last --fest statorOD     # was sagt die Erfahrung zu DIESER Maschine?
python3 cae_cli.py erfahrung pruefe --from-project last --set rotorOD=175   # eigene Idee vorher setzen
python3 cae_cli.py erfahrung liste                                          # welche Erfahrungen es gibt, mit Zaehlern
```

Jede Erfahrung nennt Symptom, Grund und **Hebel, an dieser Maschine nachgerechnet**: die kleinste wirksame Aenderung, was sie kostet (Spitzenmoment an Strom-/Spannungsgrenze mit Reluktanz, Kt, Nuttiefe, Aussendurchmesser) und ob sie ein anderes Symptom ausloest (⚠ Konflikt). Was der Auftrag festlegt, gehoert in `--fest` — dieser Hebel wird dann genannt, nicht gerechnet. **Kein Tor:** Exit 0, auch wenn etwas anschlaegt. Erst PSM; bisher eine Erfahrung (Statorjoch). `lernprogramm` fuellt die Zaehler ueber viele gezogene Entwuerfe (analytisch) nach einem **Trainingsplan**: jede Bauform mit jeder Polpaarzahl reihum, jeder Hebel einzeln und jedes Hebelpaar (A zur Haelfte, dann B). Normalerweise startet es der Mensch (Knopf im Reiter 🧠, oben). **Sagt dir der Mensch „mach mal eine Stunde“**, dann `python3 cae_cli.py lernprogramm --zeit 60` (25 % bleiben fuer die Auswertung; qwen kommentiert jede Runde und deutet am Ende) und lies danach `bericht.md` — massgebend — und `deutung_qwen.md` im genannten Ordner. Nennt er einen Bereich, gib ihn mit `--bereich bauformen|materialien|bericht` an (`bericht` = nichts lernen, alle Laeufe zusammenfassen); ohne Angabe gilt der gespeicherte Lernvorschlag (`~/cae_projekte/_lernen/naechster_vorschlag.json`), der am Ende jedes Laufs steht. Was du daraus festhaeltst, traegt den Bericht als Beleg; ungedeckte Zahlen aus der Deutung uebernimmst du nicht.

### `auslegen` — die RECHENPHASE einer Auslegung, ohne dich

```bash
python3 cae_cli.py auslegen --from-project <id> --ziel leistungsdichte
python3 cae_cli.py auslegen --frisch --set magShape=v --ohne-lauf    # nur Tore + Magnetprüfung
```

**Nimm dieses Verb, sobald die Aufgabe geklärt ist und gerechnet werden soll — statt von Hand zu suchen**
(`magnetschluss --set …` reihenweise, Grundgeometrie ändern, gar nicht rechnen: genau daran sind
Rechenläufe bisher gescheitert, nicht an der Urteilskraft). Feste Reihenfolge, ohne Sprachmodell:
(1) Vortore (Grenzen, Layout, Fliehkraft) — kaputtes Layout wird mit der kleinsten Änderung an den
Magnetparametern geheilt; ein gerissenes Fliehkrafttor wird nur über das Rotorblech (`rotor_lam`)
entlastet, denn Drehzahl, Außen- und Wellendurchmesser sind Vorgaben des Menschen — sie werden benannt,
nie gewählt; (2) Magnetschluss messen, `magnetsuche` nur wenn nicht `ok`, nur an Magnetparametern;
(3) EIN Entwurfslauf (`run analyse --guete entwurf`) in ein neues Projekt `ausgelegt_<basis>` — das
Ausgangsprojekt bleibt unberührt; (4) `entscheide` darauf. Weitere Schalter: `--set`, `--ziel`
(`leistungsdichte`|`moment`|`leicht`|`guenstig`, steht im Auftrag), `--guete entwurf|detail`, `--messen`,
`--prozesse`, `--timeout`, `--ohne-ablage`.

Exit `0` = gerechnet und bestanden (oder mit `--ohne-lauf` vorbereitet) · `1` = begründet angehalten
(das ist ein Ergebnis: die fällige Auslegungsentscheidung steht dabei — triff sie nicht stillschweigend,
sondern leg sie dem Menschen vor) · `2` = Bedienfehler. **Nicht getan** (steht in der Ausgabe):
Kostenoptimierung (der schnelle Auswerter kennt keinen Kostenwert) und Reparatur nach einem im Lauf
gerissenen Tor. Das Ergebnis liegt in `rechnungen/` beider Projekte, im Ausgangsprojekt steht zusätzlich
ein datierter Eintrag in `AUFTRAG.md` unter „Entscheidungen“. Danach deutest du — das Rechnen ist erledigt.


| Verb | Zweck |
|---|---|
| `health` | Erreichbarkeit, Pipeline-Zustand, Projektanzahl |
| `status` | Fortschritt + letzte Logzeilen des laufenden Vorgangs |
| `geom [name]` | Parameterschema: Namen, Grenzen, Vorgaben. `geom mag` filtert |
| `projects` | gespeicherte Projekte (Ordner unter `~/cae_projekte`) |
| `results [pfad]` | Ergebnisse lesen — **immer mit Abschnitt** |
| `run <stufe>` | Rechnung starten |
| `wait` | auf Abschluss warten |
| `routes [--grep x]` | alle Serverrouten auflisten |
| `steckbrief [id]` | **Was dieses Projekt IST und was daran gerechnet wurde** — Maschinenart, Pole/Nuten, Bauraum, Werkstoffe, Betriebspunkt, welche Stufen gelaufen sind, die Kennwerte **samt Herkunft**, und was offen ist. Rechnet nichts; was fehlt, steht als fehlend da. `--laeufe` listet zusätzlich die früheren Agentenläufe und die abgelegten Rechnungen |
| `auftrag` | **Die ABSICHT dieses Projekts — Ziel, Randbedingungen, Entscheidungen samt Begründung, offene Punkte.** Steht als `AUFTRAG.md` im Projektordner, entsteht bei der Projektanlage und wird **ergänzt, nie überschrieben**. Ohne Argumente zeigt es ihn; `--ergaenzen entscheidungen --text "…"` hängt einen datierten Eintrag an. **Lies ihn, bevor du etwas entscheidest, und schreib hinein, was du entschieden hast und warum** — sonst fängt der nächste Lauf die Begründungen von vorn an und geht einen schon verworfenen Weg ein zweites Mal. Es gibt bewusst kein Ersetzen: eine überholte Entscheidung wird als überholt vermerkt, nicht getilgt |
| `aehnlich` | **Welche anderen Projekte dieser Auslegung gleichen — und WORIN.** Verglichen wird über **dimensionslose** Merkmale (Polbedeckung, Nabenanteil, Zahn/Nut, Schlankheit, Länge/Bohrung): eine 75-mm- und eine 300-mm-Maschine können dieselbe Auslegung sein, und wer über Absolutmaße vergleicht, findet nur, was zufällig gleich groß ist. Zu jedem Treffer steht, welche Felder übereinstimmen und welche nicht — eine Rangliste ohne das ist eine Behauptung. Eine **Dublette** (gleicher Payload) wird als solche benannt: das ist die Auskunft „das hast du schon gerechnet", nicht „das ist ähnlich". **Bevor du eine Entscheidung neu ausrechnest, sieh hier nach** — die abgelegten Läufe sind dein eigener Bestand |
| `papierkorb` | **Was entsorgt wurde — auflisten, zurückholen, endgültig leeren.** In diesem Werkzeug wird nirgends mehr sofort gelöscht: alles geht über `ema_ablage` nach `<projekt>/.papierkorb/`. `papierkorb zurueck --marke <M>` holt es zurück; `leeren --ja` ist die einzige Stelle, nach der etwas wirklich weg ist |
| `getriebe` | **Die Übersetzung wird gerechnet, nicht gesetzt.** Stufenteilung, Zähnezahlen, Modul, Tragfähigkeit, lastabhängiger Wirkungsgrad, Masse und die auf die Motorwelle bezogene Trägheit — für Stirnrad, Planetensatz, Kegelrad und Schnecke. `--einbau in_welle` legt den Planetensatz in die Hohlwelle und prüft die Bohrung **magnetisch** mit (ein Feldlauf). **`--uebernehmen` ist der Schritt, der es wirksam macht**: erst dann rechnet der Fahrzyklus mit dieser Übersetzung und mit η(T, n) statt mit `gear_ratio` 9,5 und `eta_drive` 0,95. Exit 0 = trägt und passt |
| `ausreizen` | **Die Auslegung ins Gleichgewicht bringen — der Optimierer über `leistung`.** Sucht den Entwurf, der ALLE Grenzen ausnutzt, und sagt danach, **was noch brachliegt und welcher Griff es heben würde** — gemessen, nicht aus einer Faustregel. **Wichtig für das Verständnis:** Gleichgewicht ist kein Ziel, sondern ein Symptom. `--ziel leistung` maximiert nur P_max und lässt jede nicht bindende Grenze liegen, wo sie ist (das Joch einer gemessenen Maschine steht bei 25 % — es dünner zu machen bringt kein Watt). `--ziel dichte` (Vorgabe) maximiert P_max/Masse; dann ist eine brachliegende Grenze *entfernbares Material*, und das Gleichgewicht stellt sich von selbst ein. Gesucht wird **deterministisch** (Musterschritt, kein Sprachmodell): derselbe Payload ergibt denselben Entwurf, und das Protokoll nennt jeden Griff mit seinem Gewinn. `--frei p,slotDepth,…` grenzt die beweglichen Parameter ein (Vorgabe: alle 14 aus `FREE_PARAMS`), `--budget` deckelt die Auswertungen (gemessen 0,28–0,57 s je Stück). Das Layouttor und alle vier Grenzen aus `leistung` laufen mit — ein unbaubarer Kandidat fällt durch, statt zu gewinnen. Der Sieger ist ein **Vorschlag**, kein Ergebnis: nachgerechnet wird er mit `run analyse`. Exit 0 = besserer Entwurf gefunden, 1 = keiner |
| `umrichter` | **Mehrere Leistungselektroniken: A1..Ak, B1..Bk, C1..Ck statt A, B, C.** Das Erste, was dazu zu sagen ist: **Aufteilen macht die Maschine nicht stärker** — das Moment hängt an den Amperewindungen, und die liegen durch Nut, Stromdichte und Kühlung fest. Die gesamte Scheinleistung bleibt gleich und verteilt sich auf k Module zu je 1/k. Was man kauft: **kleinere Halbleiter**, **n-1-Betrieb** statt Totalausfall, verteilte Verlustwärme und — bei Winkelversatz — Auslöschung der 5. und 7. Harmonischen (die wird hier **nicht** gerechnet, der FDM ist magnetostatisch). `inverterVdc`/`inverterImax` sind die Werte **eines Moduls**; jedes System bekommt 1/k der Leiter, also N/k Windungen, woraus zwingend folgt: Spannung je Modul E/k, Strom unverändert. **Von der Maschine aus wirken k Module wie EIN Umrichter mit k·V_Modul bei gleichem Strom** — mehr Module kaufen Spannungsreserve (Eckdrehzahl), nicht Strom. Das steht in `ema_analysis.umrichter`, der einen Quelle der Grenzen, also erben es Kennfeld und die neun Module, die durch sie lesen; k=1 lässt jede Altrechnung Ziffer für Ziffer gleich. **Ein Wickeltor** sagt, ob k überhaupt darstellbar ist (`slots % 3k`; sektoriert zusätzlich ganze Polzahl je Sektor; für den Versatz `q ≥ k`) — und **was statt dessen ginge**. `verschachtelt` und `sektoriert` ergeben dieselben Modulkennwerte; sie unterscheiden sich im **Fehlerfall**: verschachtelt symmetrisch, sektoriert mit **einseitigem Magnetzug auf die Lager**, der hier nicht gerechnet ist und als Warnung dabeisteht. `--bilder` legt den Querschnitt mit den Systemen und die n-1-Kennlinie nach `<projekt>/charts/`. Im Browser: Karte **⚡ Leistungselektronik** im Betrieb-Reiter (sie rechnet nicht selbst, sie ruft `POST /umrichter` — die Wickelregel bleibt in Python). **Auch als Studienachse**: `studie --param inverterAnzahl` — nicht teilbare k fallen wie eine unbaubare Geometrie durch und werden rot hinterlegt, und die erwartete Antwort ist, dass **Kt, B_gap und Masse stillstehen**; bewegte sich Kt, wäre die Umrechnung falsch. **Und in der Live-Vorschau**: „🔌 Elektrik aus der Geometrie holen“ speist ψ, Ld, Lq, Grenzen und Eckdrehzahl aus der gezeichneten Maschine (sie rechnete bis 13.09.2026 mit Festwerten, Ld um Faktor 18 daneben), und der Schalter „ein Modul ausgefallen“ nimmt dessen Nuten den Strom — bei `sektoriert` sieht man die Unsymmetrie direkt im Feldbild. Exit 0 = teilbar, 1 = nicht teilbar |
| `leistung` | **Wieviel gibt diese Geometrie her — und was begrenzt sie?** Die umgekehrte Frage zur Pipeline: statt eine Last vorzugeben und zu rechnen, was herauskommt, wird je Drehzahl das **größte Moment gesucht**, bei dem keine Grenze über 100 % geht (Magnet- und Wicklungstemperatur aus `ema_sicherheit`, Momentendeckel aus `power_envelope`, Drehzahl bis `max_safe_rpm`). Läuft auf dem schnellen Bewerter, gemessen **~2 s für eine ganze Kennlinie**. Der eigentliche Ertrag ist die **Ausnutzung jeder einzelnen Grenze**: eine bei 40 % ist verschenktes Material, und das ist die Angabe, aus der eine Auslegungsentscheidung folgt. Reißt schon der Leerlauf, sagt es das samt Grund — dann binden die drehzahlabhängigen Verluste und nicht das Moment. **Die Sättigung wird seit 13.09.2026 mitgerechnet** — über die Flusserhaltung aus `B_gap` (Zahn und Joch gegen `B_sat_T` des Blechs), nicht aus dem Feldbild: |B| im Statoreisen streut dort über N = 300…800 um 56…73 %. Eine Überschreitung ist **keine Wand** — die Maschine läuft weiter, liefert aber weniger Moment als gerechnet, und das steht so in der Ausgabe. **Was weiterhin NICHT geprüft wird, steht unter jeder Ausgabe** (Rotorstege, örtliche Überhöhung am Zahnfuß, Nutstreuung, FEM-Festigkeit, Welle). **Wo die Sättigung zu sehen ist:** `leistung` und `ausreizen` als Kriterium mit Ausnutzung · `sicherheit` als zehntes Kriterium (Schwere *hinweis* — die Maschine bleibt nicht stehen, sie liefert weniger Moment als gerechnet) · `steckbrief` als Kennzahl mit Herkunft · `paarvergleich` als mitgeführte Spalte `B_Zahn`/`Eisen [%]` plus die Achse `nutbreite` (der einzige Hebel, der sie bewegt — die Nutzahl tut es nicht) · jede `studie` als eigene Kurve · und als **Bilder** in `<projekt>/charts/`: `saettigung_eisen.png` (Querschnitt, Zahn- und Jochring nach Ausnutzung eingefärbt) und `saettigung_kennlinie.png` (B_Zahn/B_Joch über dem Moment mit der Blechgrenze und dem markierten Knie). Sie entstehen bei jedem Pipelinelauf und auf Zuruf über `leistung --bilder`; die rechte Spalte der Agentenseiten findet sie dort von selbst. Exit 0 = es gibt einen zulässigen Punkt, 1 = keinen |
| `welle` | **Vollwelle oder Hohlwelle — gemessen.** Rechnet EIN Feld und sagt, ob durch die Welle Fluss läuft und wie groß die Bohrung höchstens sein darf. Exit 0 = Hohlwelle möglich, 1 = Vollwelle nötig |
| `rotor-check` | Rotorlayout **lokal** prüfen: Taschenkollision, Stegbreite, Einschluss im Blechpaket — dazu die Grenzen (Luftspalt, Wickelkopf, Nuttiefe, Hairpin), die **Fliehkraft** an der Bohrung und seit dem 19.09.2026 das **Tor der Maschinenart**: Käfigsteg (ASM), Polfenster **und Polbefestigung** (EESM), Ankernut und Kommutator (GSM). Millisekunden, ohne CAD, ohne Server. Es ruft dieselben Tore, die auch der Lauf ruft — vorher meldete es einer fremderregten Maschine „Layout OK", während der Lauf sie an der Polbefestigung abwies. Exit 1, wenn eines **ABGELEHNT** meldet; ein ⚠ allein ist ein **Befund** und kein Nein (ein Kommutator länger als das Blechpaket etwa ist bei Gleichstrommaschinen üblich) |
| `paarvergleich` | **Die Gestaltungsentscheidungen gegenüberstellen — VOR der Geometrie.** **Vierundzwanzig** Achsen: **Maschinenart** (alle fünf — PSM/ASM/SynRM/EESM/**GSM**; die Liste kommt aus `ema_maschinenart.ARTEN`, ist also nicht von Hand geführt), **Nutbreite je Nutteilung** (der einzige Hebel, der die Zahnsättigung bewegt — die Nutzahl tut es nicht), Magnetanordnung, **Bauform** Innen-/Außenläufer, **Wicklungsart** Hairpin/Runddraht, Leiter je Nut, Magnet-/Blech-/Leiter-/**Käfig**werkstoff, Kühlung, **Polbefestigung** und **Dämpferkäfig** (beides EESM), Wellenverbindung, Wuchtverschraubung, Flussbarrieren, **Taschenöffnung**, **Schrägung**, **Umrichterspannung**, **Umrichterstrom**, **V-Öffnungswinkel**, **Wellendurchmesser**, Durchmesser, Länge — je Achse jede Option gegen jede. **Diese vierundzwanzig Achsen sind RADIAL** — jede beschreibt einen Zylinder, und der schnelle Bewerter dahinter rechnet Zylinderringe mal Blechpaketlänge. **Das Verb verzweigt deshalb nach dem Flussweg** (Muster `feld2d`): bei `fluxPath=axial` nimmt es seit dem 16.10.2026 `ema_axial_vergleich` mit **vierzehn eigenen Achsen** — `bauform` (yasa/torus_nn/afir/einseitig: wo sich der axiale Anzug aufhebt), `lambda` (Ri/Ro, die eine Größe, die es radial gar nicht gibt), `polzahl`, `nutzahl`, `zahnform` (Keil/parallelflankig), `magnetwerkstoff`, `magnetdicke`, `luftspalt`, `polbedeckung`, `zahnlaenge`, `rueckenblech`, `stapel`, `kuehlung`, `blech`. Die Zahlen kommen aus `ema_axial`/`ema_axial_thermik`, die Tore sind die vorhandenen (`lambda_grenze`, `zahnform`, `ruecken`) — kein neuer Rechenweg. **Drei Spalten sind LASTEN und keine Güte** (Anzug, Rückenblech-Soll, Durchbiegung, Magnetkraft, Kleber) und gehen in die Rangliste nicht ein. **Eine Achse, die nichts bewegt, sagt warum** — Blechsorte wirkt nur über `B_sat` (also darüber, welche Option übrig bleibt), die Polzahl nur über die ANFORDERUNG ans Rückenblech, und die Nutzahl nur dann, wenn `axialNutBreiteMm` in Millimetern steht. Auf dieser Stufe bekommen alle vier Bauformen **dasselbe B_gap** (Arbeitsgerade); im Feld trennen sie sich, und das sagt `axial --stufe feld`. Der Preis hängt seit dem 30.10.2026 am Werkstoff (`ema_screen.PREIS_FAKTOR`: Ferrit etwa ein Zehntel von NdFeB, Blech nach Güte, Aluminium gegen Kupfer) — Platzhalter, nur teurer/billiger ist eine Aussage. **`--preis` macht daraus EINE große Tabelle** (radial): alle Material- und Bauartoptionen aller fünf Maschinenarten nach Kosten sortiert, Δ% und teurer/billiger gegen die Grundgeometrie, Kosten nach Magnet/Leiter/Eisen, EUR je Nm Dauermoment und eine Spalte `gilt` — `x` heißt, das Eisen ist über 115 % ausgelastet und Kt und Moment sind dort zu optimistisch (dieselbe Regel wie in `entscheide`), `?` heißt Eisen nicht geprüft (GSM). Die Kosten enthalten **Montage** (Handgriffe: Magnetstücke, Hairpins, Schweißstellen, Käfig …) — mehr Teile und gestaffelte Schrägung kosten dadurch. Dazu kommt der **Bearbeitungsaufwand** (eigene Spalte `Bearb.`: Schnittlänge von Nuten, Taschen und Barrieren, Wellenbohrung, Magnetzuschnitt — dünne Magnete sind teurer); eine Hohlwelle (`welle`) spart Masse und kostet Bearbeitung. Achsen ohne Preiswirkung werden genannt, nicht aufgeführt. Wer `ema_paarvergleich` direkt ruft, bekommt weiterhin `AxialNichtVerglichen` samt dem Weg dorthin. Sagt auch, **welche Entscheidung zuerst ansteht** — beim Kt ist das inzwischen die Maschinenart. 0,7 s, rein analytisch. `--referenz` zeigt statt eines Vergleichs die **recherchierten Vergleichswerte** mit Quellen; die Achse `maschinenart` trägt zusätzlich einen Block **BAUART GEGEN BAUART**, der gerechnete Verhältnisse gegen recherchierte stellt |
| `screen` | **Bauformen vorauswählen**, bevor eine teuer gerechnet wird: Polzahl, Nutzahl, Magnetanordnung, Leiter je Nut. 384 Konfigurationen in ~20 s, rein analytisch. Erkennt aus `--auftrag` das Ziel (günstig / Leistung) |
| `bilddaten <was>` | **Bilddatensatz zum optischen Bewerten**: `erzeugen` · `seite` · `einlesen` · `regel` · `stand`. Zieht zufaellige Rotorquerschnitte, behaelt nur die, die das Layouttor bestehen, und zeichnet sie. **Die Bewertung macht ein Mensch** — du kannst sie nur vorbereiten und hinterher auswerten |
| `feldbild` | **Magnetfeldlinien zum Ansehen** in den Projektordner legen: `linien` (Durchsicht) · `schnitt` (Stator ueber einen Sektor weggenommen) · `pol` (ein Polsektor gross) · `laengs` (Achsschnitt, gerechnetes Feld nur mit 3-D-Lauf). Durchsichtige PNG, ein FDM-Lauf, Sekunden bis Minuten — **kein** Pipelinelauf |
| `struktur` | Rotor-Festigkeit auf dem **eigenen Rechensatz**, ohne FreeCAD. `--solver ccx` (Polsektor, ~2 s) · `--solver z88` · `--solver aster` (Code Aster) · `--solver beide` (ccx+z88) · `--solver alle` (alle drei, Vollrotor, mit Gegenüberstellung) · **`--solver kontakt`** (MEHRKÖRPER: Blech UND Magnete als eigene Körper, gekoppelt über kleine Anlageflächen — ~4 min, nur CalculiX, und der einzige Weg, der etwas über den Magneten selbst sagt) · dazu **`--modell eben`** (derselbe Mehrkörperfall als Scheibe: der Lastfall ist planar und der räumliche Lauf hält ohnehin beide Stirnflächen — gemessen 29 s statt 286 s und dafür ein Anlagennetz von 0,3 statt 1,25 mm) mit `--ebener-zustand dehnung|spannung` und `--ordnung 1|2`. Nur `ccx` kann den Polsektor; alles andere braucht `--voll` |
| `topopt` | Topologieoptimierung des Rotorblechs. `--verfahren sko` (Vorgabe) oder `simp`. 20–60 s. Ergebnis ist ein **Dichtefeld, kein Bauteil** |
| `db <was>` | **Rechnungsdatenbank**: `import` · `liste` · `zeige --lauf X` · `guete --lauf X` · `vergleich`. Kennwerte **mit Herkunft je Größe** |
| `lernen <was>` | **was aus dem eigenen Bestand folgt**: `zeige` · `merke --regel … --beleg …` · `pruefe` · **`probieren`** = geplanter Versuch: jede Bauform ueber jede Polzahl, mit `--merken` landen die Befunde als belegte Regeln im Speicher |
| `recherche <was>` | **Internet**: `suche <begriffe>` · `hole <adresse>` |
| `maschinenart` | **Welche Maschinen es gibt und wie weit jede getragen ist** — und seit dem 07.10.2026 **ZUERST die Flusswege** (radial/axial) samt den Stufen, die jeder trägt. Das ist die Reihenfolge der Entscheidungen: erst der Flussweg (Zylinder oder Scheibe), dann die Erregung (PSM/ASM/SynRM/EESM/GSM). Zu jeder Angabe steht, wo sie **aufhört** — ohne das stünde die Wahl frei und der Lauf schlüge erst später fehl, oder, schlimmer, er liefe durch und gäbe Zahlen unter fremdem Namen heraus |
| `axial` | **Die Axialflussmaschine — der Scheibenläufer.** Eine eigene Bauart, keine andere Parametrierung: der Luftspalt ist eine **Ringfläche**, die Nuten laufen **radial**, das Moment wächst mit `Ro²`. Anlegen mit `--frisch --set fluxPath=axial` (`ema_fluss.axial_vorgabe` setzt die zwanzig axialen Maße auf einen tragfähigen Startpunkt — ohne das ist der Payload eine Sammlung von Nullen). **Vier Bauformen** (`axialBauform`): **yasa** (Vorgabe — zwei Läufer, jochloser Ständer, der Fluss geht axial durch den Zahn), **torus_nn** (Ständer MIT Umfangsjoch, der Fluss läuft dort umfangs), **afir** (zwei Ständer, ein Läufer) und **einseitig** (ein Luftspalt, die Anzugskraft liegt unausgeglichen am Lager). **Achtung, ein Schalter legt zwischen zweien um:** `axialJochStaenderMm > 0,5` macht aus yasa ein torus_nn (`ema_fluss.aus_seite`) — ein Ständerjoch einzutragen ist die naheliegende Handlung und ändert die Bauart. Das ist kein zweites Feld, sondern eine Folge der Zeichnung; wer es nicht weiß, vergleicht zwei Maschinen und hält sie für eine. `--stufe analytisch` gibt Ringraum, axialen **Anzug**, Rückenblech, Bandage und Dauermoment; `--stufe feld` **misst** `B_gap(r)` im abgewickelten Mehrschnitt (das ist eine KURVE, keine Zahl — radial gibt es sie nicht); `--sektor` rechnet Stufe 3 in Elmer 3-D als anti-periodischen **Ringsektor** einer Polteilung und stellt sie gegen den Mehrschnitt (die Abweichung über dem Radius IST das Ergebnis — der `∂/∂r`-Term, den der Mehrschnitt fallen lässt); `--bilder` legt Schnitt und `B_gap(r)` nach `charts/`. **Getragen sind analytisch, feld, cad, em3d, thermik und zyklus** — jedes auf seinem eigenen Weg (`ema_axial_fdm`, `ema_axial_cad`, `ema_axial_em3d`, `ema_axial_thermik`), **nicht** über die radialen Löser. **NICHT getragen ist die Struktur-FEM**: sie rechnet Fliehkraft am Zylinder-Rotor, die Hauptlast der Scheibe ist der axiale Anzug (gemessen 8,6 : 1 zum Schub). Seit dem 11.10.2026 rechnet der LAUF statt dessen ihre beiden eigenen Lasten mit — Durchbiegung unter dem Anzug (Kreisringplatte) und Fliehkraft der Magnete IN der Scheibenebene —, legt `charts/axial_struktur.png` ab und schreibt `axial_anzug_kPa`, `axial_w_max_um`, `axial_w_anteil_spalt`, `axial_ruecken_bindet`, `axial_magnetkraft_kN` und `axial_klebescher_MPa` ins `summary` (Herkunft **`axial1d`**). **`max_safe_rpm` bleibt `None`, und das ist kein Mangel**: der Anzug haengt an B_gap und nicht an der Drehzahl, und ob die Magnethaltung traegt, sagt erst eine zulaessige Spannung — `--set axialKlebeZulMpa=<MPa>` bzw. `axialBandageZulMpa`; ohne sie steht die Kraft da und kein erfundener Querschnitt. Offen bleiben die Fliehkraftspannung des Blechs gegen seine Streckgrenze und die Verbindung Scheibe–Nabe; beides steht als „Nicht gerechnet“ im Protokoll und im Steckbrief. `run analyse` läuft trotzdem durch und überspringt nur, was nicht trägt — im Protokoll steht je Stufe, was sie stattdessen rechnet. **Dazu gehört seit dem 09.10.2026 die Feld-ANIMATION**: ihre Rahmen rastern `hypot(X, Y)`, also einen Zylinderschnitt, und darin ist eine Scheibe ein Ring ohne Merkmal — gemessen 72 Rahmen × ~9 s für ein Bild der falschen Maschine. Es gibt deshalb **kein `em_field.png` und kein `anim.mp4`** für eine Scheibe; gezeichnet sind der abgewickelte Schnitt und `B_gap(r)` (`charts/feld_axial_*.png`). Erwarte sie nicht und melde ihr Fehlen nicht als Mangel. **Die Arbeitsgerade trägt drei verschiedene Werte** (Mittel · Spitze · Grundwelle, 1,00 : 1,18 : 1,46); wer sie verwechselt, liegt um 46 % daneben, und das Verb schreibt alle drei hin. **Genau das war am 16.10.2026 der zweite Fund dieser Art**: `psi = p*(2/pi)*B*A` setzt eine GRUNDWELLENAMPLITUDE voraus (das `(2/pi)` ist der Mittelwert einer halben Sinuswelle über ihre Amplitude), eingesetzt war der Flussmittelwert — gemessen am gelösten Verlauf 51,74 mWb/m gegen 81,27 Gesamtfluss und 75,00 Grundwellenfluss, also **weder noch**. `formfaktor_grundwelle` bringt ihn auf die Grundwelle; Kt und EMK jedes Axialprojekts steigen dadurch um 27 % (alpha = 1) bis 46 % (alpha = 0,85), die Eckdrehzahl fällt entsprechend. **Radial ist unberührt** und steht als offener Punkt in `BEFUNDE.md`. Exit 0 = gerechnet |
| `feld2d` | **Die Feldstufe des Käfigläufers** (Elmer 2-D, harmonisch). Sättigt den Läufersteg **durch Messung**, misst den Carter-Faktor der *gezeichneten* Nut (2,27 gegen die 1,15, die `ema_asm` ansetzt) und tastet die Momenten-Schlupf-Kennlinie ab. Zwei unabhängige Momentwege (Arkkio und Leistungsbilanz) stimmen auf 0,00 % überein |
| `feld3d` | **Was der Kurzschlussring wirklich kostet** (Elmer 3-D, harmonisch). Die eine Größe, die ein Querschnitt grundsätzlich nicht hergibt. Das Modell ist an zwei Punkten gegen `feld2d` geprüft, an denen der Ring keine Rolle spielt (ohne Käfigstrom 0,3 %, bei ideal kurzgeschlossenem Käfig 0,14 %). Die Ringzahl selbst ist eine **untere Schranke** — 63–78 % des Stabverlusts je nach Netz, jede Verfeinerung schiebt sie nach oben, sie konvergiert auf dieser Maschine nicht aus. Sicher ist damit nur: die früher angesetzten pauschalen 20 % sind um mindestens das Dreifache zu klein; `ema_asm.kurzschlussring_zuschlag` rechnet den Zuschlag seitdem aus der Geometrie. `--nur-netz` sagt vorher, was der Lauf kostet — und warnt ab 150.000 Knoten (gemessen: 102.918 Knoten brauchen 12,9 GB, bei rund 200.000 bricht MUMPS mit fehlendem Arbeitsspeicher ab; Elmer meldet danach trotzdem „FINISHED“ und schreibt ein Nullfeld). Der 0,7-mm-Luftspalt ist seit dem Scheibenbau des Netzes **aufgelöst** (zwei Elementlagen bei 59.796 Knoten — vorher eine einzige bei 166.614 Tetraedern) |
| `beitrag <kanal>` | **Beitragsentwurf für Instagram oder X** aus dem, was gerechnet wurde: Text, Hashtags, Bildauswahl, Alternativtexte — und aus den Marken einer Bildschirmaufnahme Schnittvorschläge. **Veröffentlicht wird nichts** |
| `bericht` | **Berichte nachsehen und erzeugen.** `--art liste` (Vorgabe) sagt, was das Projekt an Berichten, eigenen Berichten und abgelegten Parameterstudien hat. `--art studie [--kennung K]` macht ein PDF über EINE Studie, `--art reihe` eines über ALLE (Rangliste: welcher Parameter bewegt was, und welcher zuerst anzufassen ist), `--art elmer` die Auswertung des 3-D-Laufs mit Schwerpunkt auf dem Löser (aus der `case.sif` gelesen), `--art eigen` einen **selbst geschriebenen** Bericht aus Blöcken — mit `--bausteine steckbrief,getriebe,elmer,studien,sicherheit` werden gerechnete Abschnitte eingesetzt, die beim Rendern **frisch** aus der Ablage kommen. Jeder eigene Bericht entsteht als PDF **und** HTML: ein PDF kann kein Video abspielen, dort steht ein Standbild, in der HTML-Fassung läuft es |
| `raw GET/POST <pfad>` | beliebige Route — Notausgang für alles Übrige |

**`--frisch` gegen `--from-project`** — gilt für `run`, `rotor-check`, `screen`, `paarvergleich`, `bilddaten`, `lernen`, `struktur`, `topopt`, `feldbild`:

* **`--frisch`** baut den Grundpayload aus den Schemavorgaben und passt ihn ein. Kein Altprojekt, keine geerbte Polzahl, Anordnung, Kühlung oder Werkstoffwahl. **Das ist der Start jeder neuen Auslegung.**
* **`--from-project <id>`** erbt ALLE Entscheidungen dieses Projekts. Richtig zum Nachrechnen, Verfeinern und für gezielte Einzeländerungen — sonst nicht.


### Drei Grenzen, die immer gelten — und die du nicht einstellst

`ema_grenzen` prüft sie vor **jedem** Geometriebau (und `rotor-check` prüft sie ohne Lauf).
Sie sind **Tore, keine Warnungen** — eine Zahl außerhalb ist kein ungenauer Entwurf, sondern
eine Maschine, die es nicht gibt:

| Grenze | Wert | woran es hängt |
|---|---|---|
| **Luftspalt** | 0,1 – 2,0 mm | folgt aus `statorID` und `rotorOD` — es gibt **kein** Feld „Luftspalt", eines der beiden Maße gehört geändert |
| **Wickelkopf außen** | < Stator-Außendurchmesser | `windingHeadFlare` · `windingHeadSpread` · Leiter je Nut · `genInsulation` |
| **Nuttiefe** | ≤ Statorwand − 1 mm | sonst deckelt das Feld auf 1 mm Restjoch und das CAD schneidet durch — zwei verschiedene Maschinen |
| **Hairpin-Querschnitt** | ≥ 3 × 3 mm | er ist ein gebogener Rechteckstab, kein Draht. Größer ist frei. Runddraht darf dünner |

Der Regler `windingHeadSpread` geht in der Oberfläche bis 8°, `windingHeadFlare` bis 25 mm;
**beide können die zweite Grenze reißen** (gemessen an 280/190 mit 6 Leitern: 4° passt mit
0,5 mm Luft, 6° steht 9,8 mm über). Das Tor sagt dann, welcher Knopf es war.

**Willst du eine Grenze ausdrücklich überschreiten**, setz die Freigabe im Payload —
`--set geom.luftspaltFreigabe=true` (bzw. `hairpinFreigabe` / `nuttiefeFreigabe`). Dann läuft
es durch und die Überschreitung steht als ⚠ im Ergebnis, statt unbemerkt durchzugehen.
Ohne ausdrückliche Nachfrage des Auftraggebers tust du das **nicht**.

### Rastmoment — wenn nach Drehgenauigkeit gefragt wird

Es läuft in **jedem** Paarvergleich als Spalte `Rast [%]` mit und steht in `sicherheit`. Drei Hebel, in dieser Reihenfolge:

| Hebel | Wirkung | Wie |
|---|---|---|
| **Nut-/Polzahl** | kgV hoch = rastet fein. 30N/10P (kgV 30) ist unbrauchbar, 24N/10P (kgV 120) brauchbar, 27N/10P (kgV 270) sehr gut | `--set slots=…` |
| **Schrägung** | eine ganze Nutteilung löscht die Grundwelle **exakt** aus, eine halbe lässt noch 13 % stehen | `--set skew_deg=…`, Achse `schraegung` |
| **Nutschlitz** | der stärkste Hebel — **dieses Werkzeug kann ihn nicht**: es zeichnet offene Nuten, `nut_breite` am Bohrungsrand *ist* die Öffnung | — |

**Sag immer dazu, dass es geschätzt ist.** Analytisch nach Zhu/Howe, Amplitude auf etwa Faktor 2. Gemessen wird es nicht: den Läufer im FDM zu drehen gibt bei einer vollen Rastperiode ±8 Nm Unterschied ohne Konvergenz — Rasterrauschen der gedrehten Geometrie. Der *Vergleich* zweier Auslegungen trägt, die absolute Zusage nicht.

### Der Umrichter: `inverterVdc` und `inverterImax`

```bash
--set inverterVdc=24 --set inverterImax=200   # Klemmenwerte, Vorgabe 800 V / 800 A
--set turnsPerSlot=2                          # Windungen je Nut
```

**Lies das, bevor du eine Spannung setzt.** Das elektrische Modell rechnet mit **einer Windung je Nut** — K_t, ψ, L_d/L_q und das Kennfeld; `conductorsPerSlot` geht dort gar nicht ein. Eine wirkliche Klemmenspannung ist darin ohne die Windungszahl nicht darstellbar: bei fester Geometrie und festem Moment liegen die **Amperewindungen** fest, und N tauscht Strom gegen Spannung (K_t ∝ N, i ∝ 1/N, u ∝ N). 24 V mit 200 A und 800 V mit 6 A sind **dieselbe Maschine** mit zwei Wicklungen.

**`--set umrichterBezug=wicklung` gehört dazu**, sonst gelten die 24 V weiter für eine gedachte Einwindungswicklung — `sicherheit` beanstandet das. Und wer eine Spannung setzt, setzt auch `turnsPerSlot`. `sicherheit` prüft es und nennt die passende Zahl — die Gegen-EMK bei `rpm_to` soll 40–85 % der Klemmenspannung belegen; darüber erreicht die Maschine die Drehzahl nicht, darunter bleibt der Umrichter ungenutzt. **Ohne Vorgabe ändert sich nichts**: 800 V / 800 A auf 1 Wdg/Nut wie bisher, jede Altrechnung bleibt gleich.

### Der Lastfall: fährt sie, oder dreht sie nur?

**Diese Frage kommt VOR der Frage, welcher Zyklus.** `aufgabe` stellt sie, `zyklus liste` stellt sie noch einmal:

| Antwort | Was du wählst | Ergebnis |
|---|---|---|
| fährt auf Rädern | **Fahrzyklus** — v(t) **plus Fahrzeug** (Masse, Rad, Übersetzung). Passt keiner: `zyklus anlegen --phasen 'ziel_kmh:dauer_s,...' --fahrzeug mass_kg=…` | km, kWh/100 km |
| dreht nur — Roboter-/Werkzeugachse, Spindel, Pumpe, Lüfter, Winde, Prüfstand | **Lastspiel** — `zyklus anlegen --lastspiel 'rpm:Nm:dauer_s,...'`. Kein Fahrzeug; negatives Moment ist Bremsen | T_eff gegen Dauermoment, Verlustenergie je Spiel |
| weder noch | `--zyklus off` | nur Auslegungspunkt und Kennfeld |

**Warum das eine eigene Zeile wert ist:** am 06.09.2026 hat ein Agent für einen Roboterarm richtig erkannt, dass keiner der abgelegten Zyklen passt, und sich einen gebaut — nur ging das damals **nur in km/h**. Um „2200 1/min" zu schreiben, musste er ein Fahrzeug erfinden (Rad 0,12 m, Übersetzung 4), und der Lauf meldete für ein Gelenk **14,2 km bei 345 kWh/100 km**. Beim Lastspiel stehen Weg und Verbrauch je 100 km jetzt als **—**, nicht als 0.

**Folge der 3-mm-Regel, die überrascht:** eine 22-mm-Nut trägt **vier** Hairpins,
keine sechs (6 × 3 mm + 7 × 0,8 mm Isolierung + 2 mm Nutgrund = 25,6 mm). Vorher klemmte
die Lagenhöhe still auf 2,0 mm und der Paarvergleich rechnete die Maschine durch, als
passte sie. Wer mehr Leiter will, braucht eine tiefere Nut — die Meldung sagt, um wieviel.

### Die Magnettasche kommt aus ihren WÄNDEN — nicht aus drei geratenen Zahlen

`--frisch` legt neue Auslegungen seit dem 07.09.2026 mit `pocketMode = "wand"` an.
Bestehende Projekte behalten `position` und ändern sich um keine Ziffer.

**Warum.** Die Tasche entstand aus `magDepthRel` (relative Lage 0…1), `magWidth` (mm)
und `magDist` (mm). Keine davon ist eine Wand, keine folgt aus den anderen, und ob sie
zusammen passen, sagt erst das Layouttor. Gemessen an einem Agentenlauf vom 07.09.2026:
**vier Abbrüche an Stufe 0 hintereinander** — die Tasche stand 2,45 / 0,15 / 1,96 mm
außerhalb des Rotors bzw. kollidierte um 0,77 mm mit dem Nachbarpol, jedes Mal ein neuer
Ratewurf. Das Tor hatte jedes Mal recht.

**Die drei Wände** (gemeint ist immer die **Tasche** mit Endkappen und Klebespalt, also
das, was wirklich geschnitten wird):

| Wand | mm | wogegen |
|---|---:|---|
| Rand | 1,3 | Rotoraußenrand |
| d-Achse | 1,5 | Polsymmetrieachse (Steg zwischen den beiden V-Schenkeln) |
| q-Achse | 2,0 | Tasche des **Nachbarpols** |
| Speiche | 1,5 / 2,0 | Rotorrand / Wellenaußenrand |

Daraus folgen `magDist` und `magDepthRel`; gesucht wird nur noch die **Länge**, und
zwar gegen das echte Layouttor. `--set magWidth=0` heißt **„Slot füllen"** (Vorgabe bei
`--frisch`), ein gesetzter Wert wird gebaut und so weit außen platziert, wie die Randwand
zulässt.

**Was das für dich heißt:**

* `magDepthRel`, `magDist` und `magWidth` sind im Wandmodus **abgeleitet**. Sie zu setzen
  ist nicht falsch, aber `magWidth` ist der einzige, der noch etwas bewirkt.
* Nach **jeder** Maßänderung zieht `--set` den Sitz automatisch nach und sagt es:
  `pocketMode=wand: abgeleitet -> magDist 9,37 -> 6,37; …  [Sitz aus den Waenden nachgezogen]`.
* Passt gar nichts, kommt eine **Absage mit den vier Hebeln** statt einer Geometrie:
  *„bleiben bei 10 Polen nur 1,38 mm Magnetlänge — weniger als die Magnetdicke. Weniger
  Pole, größerer Rotor, dünnerer Magnet oder flacherer V-Winkel."* Ein Magnet, der kürzer
  ist als er dick ist, wird nicht gebaut.
* Gilt für `v`, `vasym`, `u`, `vv`, `delta`. `pmasynrm` hat eine eigene Lagenstaffelung
  und bleibt beim Positionsmodus; `spm`/`halbach` haben gar keine Tasche.
* **Doppel-V:** `magLayerGap` wird angehoben, wenn sich die beiden Lagen sonst berühren —
  und die Anhebung steht im Protokoll (gemessen 8,00 → 13,25 mm).

Am frischen Läufer (Ø 188,6, p=3, 120°, 6 mm): `magWidth` **24,72 → 42,24 mm**, die Wand
zur d-Achse **0,81 → 1,50 mm**. Nenne beim Übertragen einer Empfehlung immer den
`pocketMode` mit — sonst bedeuten `magDist` und `magDepthRel` beim Empfänger etwas anderes.

### Die offene Magnettasche — eine Bauart, kein Durchbruch

`--set geom.magTascheOffen=aussen` (bzw. `innen` / `beide`, Vorgabe `nein`) lässt den Steg
zwischen Magnettasche und Rotorrand weg. Der Steg hält den Polschuh **und** kurzschließt
den Magneten — die Achse `paarvergleich --achsen taschenoeffnung` fragt, was er wert ist.
Gemessen an einem 10-poligen Speichenläufer: **B_gap +37 %**, weil der Magnet dann über
seine ganze Länge konzentriert statt über den um Steg und Taschenkappe verkürzten Rest.

**Der Preis steht daneben und ist kein Detail:** ohne Steg hält den Polschuh nichts mehr —
Bandage, Schwalbenschwanz oder Endscheiben. **Die Fliehkraftprüfung dieses Werkzeugs
rechnet das NICHT**, `SF n_max` gilt für die offene Variante also nicht. Beides sagen
`rotor-check` und die Achse ausdrücklich; sag es in einer Antwort mit.

**Der Luftspalt, den das FDM-Netz wirklich rechnet.** Das Raster braucht mindestens **einen Bildpunkt** Luft zwischen Rotor- und Statoreisen — sonst ist der magnetische Kreis kurzgeschlossen. Reicht die Auflösung nicht, weitet es den Spalt auf diesen einen Bildpunkt und nimmt den Unterschied vom **Rotorrand**. Das steht seit dem 06.09.2026 im Ergebnis (`air_gap_effective_mm`), die Pipeline warnt, und `rotor-check --cad-feld` zeigt es als Abweichung. Vorher stand dort eine feste Millimeterzahl (2,5 mm) und der Spalt war **immer** 2,5 mm: an einem 75-mm-Antrieb mit 0,7 mm Spalt fraß das 1,8 mm Rotorrand, der Läufer endete bei r=25,5 statt 27,3 mm, und die gezeichneten Kreise im Feldbild standen frei in der Luft. **Betroffen sind Feldbilder, Luftspaltprofil und T_maxwell — nicht B_gap und Kt**, die kommen aus der Formel. Ist die Abweichung zu groß, hilft `--set fdm_resolution=…` bzw. `--guete detail`.

**`rotor-check --cad-feld`** stellt zusätzlich beide Geometriewege gegenüber — was das CAD
zeichnet gegen das, was der Löser rastert. Zwei Unterschiede sind gewollt und stehen als
solche da (die Nut ist im CAD ein Rechteck, im Feld ein Winkelsektor; die 3-D-Stufe zeichnet
keinen Wickelkopf). Taucht dort etwas anderes auf, ist es ein Befund.

### Die Fliehkraft der MAGNETE — seit dem 22.10.2026 in jedem Lauf

Die Struktur-FEM vernetzt **nur das Rotoreisen**; die Magnettaschen sind darin
Luft. Bis zum 22.10.2026 rechnete sie deshalb die Fliehkraft des Blechs und
**keine einzige Newton** der Magnete — obwohl der Magnet das schwerste
Einzelteil im Läufer ist und sein Gewicht an der dünnsten Stelle hängt, die es
dort gibt. Gemessen am frischen Payload: **17,5 kN je Magnet / 35,0 kN je Pol
bei 12.000 1/min** auf einen 1,3-mm-Steg — das sind **168 MPa** neben **93,6 MPa**
Ringspannung. Die vergessene Last war der *größere* Posten.

Jetzt trägt `ema_magnetlast` sie als Knotenkräfte auf die Taschenwände auf, in
**jedem** Rechensatz. Was du daraus wissen musst:

* **`safety_factor_fem` und `max_safe_rpm` älterer Projekte sind damit nicht
  vergleichbar.** Der Gate-Wert P99 steigt gemessen um **53 %** (582 → 893 MPa).
  Wer einen alten Lauf neben einen neuen stellt, sagt das dazu.
* Im `summary` stehen `magnet_kraft_je_pol_kN`, `magnet_steg_sigma_MPa`,
  `magnet_steg_sigma_ueberlagert_MPa` und `magnet_steg_sf`; das Bild liegt in
  `charts/magnetlast.png`.
* `rotor-check` zeigt den **Steg-Richtwert** ohne Lauf (Mittelwert über zwei
  angenommene Stege je Pol — **keine** Spitzenspannung; bindend ist die FEM).
  Er geht **nicht** in den Exit-Code ein: ein Richtwert mit einer Annahme darf
  kein Tor schließen.
* `sicherheit` hat dafür das Kriterium **`magnetsteg`** (Schwere `hinweis`
  oberhalb der Fließgrenze, `versagen` darunter).
* Beim **Außenläufer** gibt es die Last nicht: dort drückt die Fliehkraft die
  Magnete gegen den Ring, und der Steg trägt sie nicht (`steg_traegt: false`,
  und dann steht dort **keine Zahl** statt einer erfundenen).

Was diese Stufe annimmt: der Magnet liege auf der **ganzen** Taschenwand an. Das
tut er nicht — wie weit das trägt, sagt `--solver kontakt` unten.

### `struktur` und `topopt` — wann welches

Beide rechnen **lokal**, ohne den Server und ohne FreeCAD; sie bauen das Netz selbst
(Gmsh) aus derselben Magnetgeometrie, aus der auch das 2D-Feld kommt.

```bash
python3 cae_cli.py struktur --from-project last --solver ccx            # ~2 s
python3 cae_cli.py struktur --from-project last --solver beide --voll   # ~7 s
python3 cae_cli.py struktur --from-project last --solver alle  --voll   # + Code Aster
python3 cae_cli.py struktur --from-project last --solver kontakt        # ~4 min
python3 cae_cli.py topopt   --from-project last --iterationen 25        # ~20 s
```

* **`--solver beide`** rechnet dasselbe Netz zweimal, mit CalculiX und mit Z88Aurora,
  und stellt die Zahlen samt der analytischen Ringformel gegenüber. Gemessene
  Abweichung an der Beispielmaschine: **unter 0,1 %**. Wer gefragt wird, was das
  belegt, sagt: es prüft **Löser und Rechensatz**, nicht das Netz und nicht das
  Modell. Ein Netz, das beide gleich falsch sehen, sehen beide gleich falsch.
* **Z88 kann keinen Polsektor** — es kennt weder zyklische Symmetrie noch schiefe
  Symmetrieebenen. Bei `--solver z88` und `beide` deshalb `--voll` angeben.
* **`--solver kontakt` ist die tiefste Stufe und die einzige, die etwas über
  den MAGNETEN sagt.** Die drei anderen vernetzen nur das Rotoreisen; die
  Fliehkraft der Magnete trägt dort `ema_magnetlast` als Last auf die
  Taschenwand — **verschmiert über die ganze Wand**. Der Magnet liegt aber nicht
  überall an: die Tasche ist um den Klebespalt größer als er. Hier sind Blech
  und Magnete **getrennte Körper**, gekoppelt über kleine **Anlageflächen**.
  Gemessen an derselben Geometrie und demselben Netzmaß (12.000 1/min, 6 mm):

  | | verschmiert | mit Anlageflächen |
  |---|---:|---:|
  | Eisen P99 (das Gate) | 127,5 MPa | **237,7 MPa** (×1,86) |
  | Eisen Median | 46,0 MPa | 39,8 MPa (×0,87) |
  | Rechenzeit | 3 s | 212 s |

  Die Anlagen tragen gemessen **14,1 %** der Taschenwand. Die maßgebende
  Spannung steigt, weil dieselbe Kraft durch ein Siebtel der Fläche geht — und
  der Blechkörper als Ganzes wird *entlastet*, weil die Magnete mittragen.

  **Den Magneten beurteilst du am ZUG, nicht an von Mises.** Ein gesinterter
  Magnet ist spröde und trägt auf Druck rund das Dreizehnfache dessen, was er
  auf Zug trägt; `sf_zug_p99` ist die Zahl, `von_mises_max_MPa` steht nur
  nachrichtlich daneben. E, ν und die Festigkeiten sind Literaturgrößen der
  Werkstoffklasse (`mech_beleg: "annahme"`) — sag das dazu.

  **Die Anlageflächen sind eine ENTWURFSANNAHME, keine Messung**
  (`--anlage-breite`, `--anlage-je-flanke`, `--anlage-ende`, `--reibung`) — und
  seit dem 22.10.2026 **je Magnet zeichenbar**: im Designer setzt das Werkzeug
  **⊥ Anlage** sie einzeln, und sie reisen als `geom.customAnlagen` mit (eine
  Liste parallel zu `customLegs`; `null` für einen Magneten heißt „nimm die
  parametrischen", eine **leere** Liste heißt „dieser Magnet hat keine" — und
  das weist der Lauf ab, weil ein Magnet ohne Anlage in seiner Tasche
  schwimmt). Du setzt sie nicht mit `--set` (das kann keine Liste), sondern
  bekommst sie über `--from-project` aus einer Designer-Übergabe, oder du
  schreibst sie mit `--payload-file`. Steht im Payload ein `customAnlagen`,
  sagt die Ausgabe `quelle: "gezeichnet"` statt `"parametrisch"` — prüf das,
  bevor du über die Anlagen redest. Und
  der **Endanschlag** hat einen Preis, der im Ergebnis steht: er ist Eisen in
  der Luftkappe am Magnetende und nimmt davon gemessen **31 %** ein — das
  FELDMODELL dieser Kette weiß nichts von ihm (`ema_topology` zeichnet keine
  Anlagen). Wer ihn baut, hat dort einen magnetischen Nebenschluss, den niemand
  rechnet; `--anlage-ende 0` läßt ihn weg, dann hält den Magneten in seiner
  Längsrichtung nur Reibung — und die reicht nachgerechnet nicht (Längsanteil
  0,747 der Fliehkraft gegen höchstens µ·0,664 = 0,133 bei µ = 0,2). **Das ist
  ein Befund über die gezeichnete Maschine**, nicht über das Modell: die Tasche
  positioniert den Magneten in Längsrichtung nicht.

  **`--mesh-anlage`** setzt die Netzweite AN den Auflagen (Vorgabe: ein Drittel
  von `--mesh`). Dort sitzt die Spitze, um derentwillen es den Lauf gibt — eine
  3-mm-Anlage trägt bei 6 mm Netz nicht einmal ein Element in ihrer Breite.

  **`--mesh-magnet` ist der zweite, und er betrifft die Magnetzahl direkt.** Das
  Anlagenfeld sitzt auf den Anlagen, und die liegen auf der **Eisenseite** — der
  Magnetkörper selbst blieb auf dem Grundmaß, also bei 6 mm Netz mit etwa ZWEI
  Elementen über seine 6 mm Dicke. Gemessen am räumlichen Lauf (Anlagen
  konstant 1,25 mm, nur das Magnetnetz verfeinert):

  | Magnetnetz [mm] | 6,0 | 3,0 | 2,0 |
  |---|---:|---:|---:|
  | Elemente im Magneten | 33.153 | 64.768 | 172.932 |
  | **Magnet Zug P99** [MPa] | 7,18 | 11,01 | **13,46** |
  | Eisen Mittel je Volumen [MPa] | 45,31 | 45,34 | 45,39 |
  | ccx [s] | 309 | 344 | 528 |

  Das Eisen bewegt sich über die ganze Reihe um **0,18 %** und das
  Magnetvolumen um keine Stelle — die Kontrolle, dass die Verfeinerung genau
  das tut, was sie behauptet. Die Magnetzahl steigt monoton um **87 %** und
  läuft gegen die ~16,4 MPa, die der ebene Lauf auf drei Wegen belegt — **ist
  aber auch bei 2 mm noch 18 % davon entfernt**, bei 5,2-facher Elementzahl und
  528 s. **Die Vorgabe (`None` = wie `--mesh`) gibt am Magneten also einen zu
  OPTIMISTISCHEN Wert** (gemessen SF 11 statt ~5), und räumlich ist die Zahl
  auf dieser Maschine nicht bezahlbar zu konvergieren. Wer über den Magneten
  redet, nimmt den **ebenen** Lauf — dort steht sie in Sekunden und ist
  dreifach belegt.

  Die **rpm²-Skalierung gilt auch hier**, und das ist bei einem Kontaktproblem
  nicht selbstverständlich: gemessen 4,0001 / 3,9998 / 4,0000 / 4,0077 bei
  verdoppelter Drehzahl, weil die Anlagen spaltfrei anliegen und die Fliehkraft
  sie nur zudrücken kann. Wer an den Anlagen etwas ändert, prüft es nach
  (`test_kontakt.py --echt`).

  Im Lauf wählst du es mit `run analyse --set struct_solver=kontakt`; das
  Ergebnis steht in `structural_fem` (`rechensatz: "kontakt"`, Block `magnet`,
  Block `anlagen`), das Bild in `charts/mehrkoerper.png`, und `sicherheit`
  bekommt das Kriterium **`magnetbruch`**.
* **`--modell eben` rechnet denselben Mehrkörperfall als Scheibe — und ist der
  Weg, den du normalerweise nimmst.** Der Lastfall ist planar: die Fliehkraft
  liegt im Querschnitt, und der räumliche Lauf hält ohnehin **beide
  Stirnflächen in z** fest — das *ist* der ebene Verzerrungszustand. Die dritte
  Dimension kostet ~126.000 Tetraeder und trägt nichts bei, was die Scheibe
  nicht auch sagt. Gemessen an derselben Geometrie, 12.000 1/min:

  | | räumlich (6/1,25 mm) | eben (1,0/0,3 mm) |
  |---|---:|---:|
  | Knoten | 50.277 | 34.391 |
  | Rechenzeit (ccx) | ~286 s | **29 s** |
  | Eisen, Mittel je Volumen | 45,31 MPa | 49,25 MPa |
  | Eisenvolumen | 1,743·10⁶ mm³ | 1,739·10⁶ mm³ |

  Das Eisenvolumen auf 0,2 % ist die unabhängige Gegenprobe, dass beide
  denselben Körper beschreiben. **Der Gewinn ist nicht die Zeit, sondern die
  Auflösung:** eben ist ein Anlagennetz von 0,3 mm bezahlbar, räumlich war bei
  1,25 mm Schluss — und die Anlagen sind die Stelle, um derentwillen es den
  Lauf gibt.

  **Beide ebenen Zustände lassen sich rechnen und klammern die Antwort ein**
  (`--ebener-zustand dehnung|spannung`), so wie `rotor-check` es analytisch
  schon tut. Vorgabe ist `dehnung` (CPE3, ε_z = 0 — der Fall, den der räumliche
  Lauf mit seinen gehaltenen Stirnflächen rechnet). **Wie viel die Wahl
  austrägt, hängt an der Kennzahl**: gemessen bewegt sie das Blech-P99 um 3,2 %
  (220,4 gegen 227,4 MPa) und den Magnet-Zug um 1,4 %, das volumengewichtete
  **Mittel** aber um **22 %** (48,73 gegen 59,48 MPa). Für das Gate entscheidet
  sie wenig, für eine Aussage über den Blechkörper viel — sag also dazu, welchen
  Zustand du gerechnet hast.

  **Was die Scheibe NICHT sagt, steht in `grenzen`:** keinen Verlauf über der
  Baulänge, also nichts über die Stirnseiten und nichts über eine Schrägung.
  Die Anlagen dieser Kette laufen über die ganze Paketlänge, deshalb trifft die
  Scheibe sie exakt — wer eine axial **geteilte** Anlage baut, braucht den
  räumlichen Lauf.

  **Und die wichtigste Lehre daraus betrifft, WELCHE Zahl du nennst.** Die
  ebene Reihe (fünf Netze, 3.061 bis 34.391 Knoten) zeigt etwas, das die
  räumliche mit ihren vier Punkten verdeckte:

  | Netz (Grund/Anlage) [mm] | 6,0/1,25 | 3,0/1,0 | 2,0/0,6 | 1,5/0,4 | 1,0/0,3 |
  |---|---:|---:|---:|---:|---:|
  | σ P99 **je Element** [MPa] | 237,6 | 235,3 | 220,4 | 215,8 | 212,5 |
  | σ P99 **je Volumen** [MPa] | 181,8 | 173,9 | 185,3 | 189,2 | 197,3 |
  | Mittel **je Volumen** [MPa] | 46,98 | 48,27 | 48,73 | 49,01 | 49,25 |
  | Magnet Zug P99 [MPa] | 11,43 | 13,56 | 15,56 | 16,01 | 16,50 |

  Die beiden P99 **laufen gegeneinander** — der elementgewichtete fällt, weil
  die Verfeinerung viele kleine Elemente in die heiße Zone legt und sie dadurch
  übervertreten ist; der volumengewichtete steigt, weil er die Spitze erst
  auflöst. Belastbar ist deshalb die **Klammer** (am feinsten Netz 197…213 MPa),
  nicht eine der beiden Zahlen. Konvergiert ist das **Mittel je Volumen**
  (+0,5 % im letzten Schritt). Wenn du über die Blechspannung redest, nenn die
  Klammer und sag, dass das Gate auf dem elementgewichteten P99 sitzt.

  **`--ordnung 2`** rechnet CPE6/CPS6 und ist die unabhängige Gegenprobe zum
  Netz: am **groben** Netz (3,0/1,0) liefert sie Magnet-Zug P99 **16,07 MPa**,
  wofür die erste Ordnung ein sechsfach feineres Netz braucht (16,50) — die
  Magnetzahl ist damit konvergiert und kein Netzartefakt. Das Blech-P99
  dagegen steigt mit dem Elementgrad (235 → 263 MPa am selben Netz), weil ein
  besseres Element die Singularität an der Anlagenkante **besser auflöst**
  statt sie wegzurechnen: es ist keine konvergierte Größe, und der
  Sicherheitsfaktor kippt dadurch gemessen von 1,54 auf 1,29. Zwei Dinge
  dazu, beide gemessen: die Mittenknoten müssen auf der Sehne bleiben (sonst
  bricht ccx mit *nonpositive jacobian* ab), und zweite Ordnung braucht
  **Knoten-zu-Fläche**-Kontakt (mit Fläche-zu-Fläche bricht die
  Kontaktiteration nach 288 s mit *too many cutbacks* ab). `schreibe_inp`
  schaltet beides selbst um — die zwei Grade rechnen damit nicht denselben
  Kontaktalgorithmus, und das steht in `grenzen`. **Auf einem feineren Netz
  trägt die zweite Ordnung nur im ebenen SPANNUNGSzustand**: bei 2,0/0,6 mm
  erreichte CPE6 nur 0,136 der Last (Teillast — der Wächter fängt es), CPS6
  lief am selben Netz durch. Plane stress ist weicher, dort konvergiert der
  Kontakt.

  **Die Magnetzahl ist dadurch dreifach belegt** — CPE3 fein 16,50, CPE6 grob
  16,07, CPS6 mittel 16,55 MPa: drei Wege, die sich in Elementgrad, Netz und
  Zustand unterscheiden, auf 3 %. Wenn du über die Magnetspannung redest, ist
  das die Zahl, und sie ist belegt und nicht geschätzt.

  Im Lauf: `run analyse --set struct_solver=kontakt_eben`. **`struct_solver`
  stand bis zum 23.10.2026 in keinem Schema** — `--set struct_solver=…` wurde
  abgewiesen, der Mehrkörperlauf war über `run analyse` also überhaupt nicht
  erreichbar (s. `BEFUNDE.md`). Jetzt ist er eine geprüfte Auswahl, und ein
  erfundener Wert nennt die zulässigen.
* **`topopt` liefert ein Dichtefeld, kein Bauteil.** Die `ableseempfehlung` im
  Ergebnis nennt den Radialbereich, in dem das Eisen mechanisch wenig trägt. Das ist
  ein Hinweis, wo eine Flussbarriere vertretbar *wäre* — **nach** einer EM-Rechnung,
  nicht davor. Wer daraus eine Geometrieempfehlung macht, sagt das dazu.

### Bei einer NEUEN Aufgabe: erst zerlegen, dann suchen

```bash
python3 cae_cli.py aufgabe "Nabenmotor fuer ein Lastenrad, 28 Zoll, 140 kg, 27 Nm bei 210 U/min"
```

Das ist der Schritt **vor** jeder Recherche und vor jedem Rechenlauf. Ins Netz zu gehen
ist billig, aber ungezielt: wer nicht weiß, welche Angabe fehlt, sucht nach dem, was er
ohnehin schon hat. `aufgabe` stellt drei Dinge nebeneinander:

1. **Was feststehen muss**, bevor gerechnet wird — Einsatz, Betriebspunkt, Lastfall,
   Bauraum, Kühlung, Umgebung, Werkstoffe, Anordnung, Stromrichter, Sicherheit.
2. **Was der eigene Bestand schon hergibt** — abgelegte Fahrzyklen, gemessene Regeln und
   Erfahrungen, gerechnete Läufe, Treffer in der Wissensbasis.
3. **Was offen bleibt.** Genau das — und nur das — rechtfertigt eine Suche.

Drei Zustände, und sie bedeuten Verschiedenes:

* `ABLEITBAR` — das Werkzeug entscheidet es (Schema, `paarvergleich`). Nicht fragen.
* `PRUEFEN` — es gibt schon etwas Passendes im Bestand. **Ansehen, nicht neu erfinden.**
* `OFFEN` — fehlt. Zwei Wege, und sie sind nicht austauschbar:
  * **Was nur der Auftraggeber wissen kann** (Bauraum, geforderter Betriebspunkt,
    Einsatzzweck, Spannungsebene) wird **gefragt**, nicht recherchiert. Eine
    recherchierte Antwort auf eine Frage nach dem Bauraum ist geraten.
  * **Was allgemein bekannt ist** (typische Stegbreiten, übliche Pol-/Nutkombinationen,
    Werkstoffgrenzen) wird recherchiert — und mit Beleg abgelegt (unten).
* `FEST` — eine Annahme der Toolchain, die man nur **nennen** kann. Vor allem:
  **Zwischenkreis 800 V und Strangstromgrenze 800 A sind fest verdrahtet**
  (`ema_analysis.INVERTER_*`) und **nicht einstellbar**. Für ein 48-V-Fahrradsystem ist
  das falsch — das gehört in den Bericht, statt die Peak-Zahlen unkommentiert zu zitieren.

Erst danach recherchieren, und die Suche mit dem formulieren, was offen war — nicht mit
der Aufgabe als Ganzes.

### Zuerst nachsehen, was schon bekannt ist

```bash
python3 cae_cli.py lernen zeige      # gemessene Regeln + belegte Erfahrungen
python3 cae_cli.py db liste          # welche Laeufe es gibt
python3 cae_cli.py db guete --lauf last
```

`lernen zeige` zählt aus den vorhandenen Läufen aus, was tatsächlich funktioniert hat —
etwa bei welcher Netzweite die Struktur-FEM Werte geliefert hat. **Vor der Wahl einer
Einstellung dort nachsehen**, statt sie zu raten.

Wer etwas Überraschendes herausfindet, legt es ab — **mit Beleg**:

```bash
python3 cae_cli.py lernen merke \
  --regel "struct_mesh_mm=2 laeuft hier in die Zeitueberschreitung" \
  --beleg "3 Laeufe 20260827_*: solver_status FAILED; Kontrolllauf bei 3 mm 414 s"
```

Ohne Beleg wird die Notiz abgewiesen (Exit 2). Eine Regel ohne Beleg ist ein Gerücht
mit Zeitstempel — und das nächste Modell liest sie als Tatsache.

### Herkunft: welche Zahl von welchem Verfahren

`db zeige` und `db vergleich` geben je Kennwert das Verfahren mit: `analytisch`,
`fdm2d`, `fem3d`, `lptn`, `zyklus`, `geometrisch`, `tabelle`, `abgeleitet`. Das ist
nicht Zierde — `B_gap_T` kommt aus der **analytischen** Luftspaltformel, `T_maxwell_Nm`
dagegen aus dem **gelösten FDM-Feld**. Beide stehen im selben Kennwertsatz nebeneinander
und wären ohne diese Spalte nicht zu unterscheiden.

Besonders zu beachten: **`structural_basis`** sagt, ob die Festigkeitsaussage auf einer
FEM-Rechnung beruht (`fem`) oder nur auf der Ringformel (`analytisch`), weil die FEM
nichts geliefert hat. Ein grünes `structural_ok` allein sagt das nicht.

### `studie` und `zielwert` — Rechenläufe, die es nur im Browser gab

Beide sind **analytisch und schnell** (kein FreeCAD, kein Server, ~0,5 s je Punkt)
und beide legen ihr Ergebnis im Projekt ab.

```bash
# EINEN Parameter durchfahren und ALLE Kennwerte mitschreiben
python3 cae_cli.py studie --from-project last --param magAngle --von 60 --bis 160 --punkte 60

# Ein Ziel suchen lassen, mit Randbedingungen
python3 cae_cli.py zielwert --from-project last --ziel Kt --max \
        --grenze T_magnet:le:150 --frei magWidth,magThick,magAngle
```

* **Jede Studie landet in ihrem eigenen Ordner** (`<projekt>/parameterstudien/<zeit>_<parameter>/`) mit Zahlen, Diagramm, CSV und dem Payload, aus dem sie gerechnet wurde. Erst dadurch sieht `bericht --art studie|reihe` sie überhaupt. `--felder N` rendert zusätzlich N Feldbilder über den Bereich (und ab 2 ein Video) — das kostet rund 8 s je Bild, also nur wenn danach gefragt ist.
* **Wellendurchmesser und Wellenbohrung sind Studienparameter** (`shaftD`, `shaftBore`). Dabei werden die Magnete an ihrer **absoluten** Lage gehalten: `magDepthRel` ist eine RELATIVE Lage zwischen Welle und Rand, ohne die Rückrechnung wanderten die Magnete mit und die Kurve zeigte zwei Änderungen auf einmal. Wo das Halten geometrisch nicht geht — Speiche und Bar spannen den Ringraum aus — steht es als Hinweis an der Studie.
* `studie` gibt eine **Tabelle** aus und darüber die Antwort: welcher Kennwert
  sich über den Bereich am stärksten bewegt und welcher gar nicht. Das Diagramm
  landet unter `<projekt>/charts/studie_<param>.png`.
* **Lies die Spalte `baubar`, bevor du eine Kurve deutest.** Die Studie bricht
  am Layouttor bewusst nicht ab — sie soll zeigen, WO die Grenze liegt —, aber
  jenseits davon sind es keine Auslegungen mehr: dort durchdringen sich die
  Magnettaschen benachbarter Pole. Im Diagramm ist der Bereich **rot
  hinterlegt**, in der CSV steht `NEIN`, und der Hinweis nennt den Grund und den
  Schwellwert. **Und gerade dort steigt die Kurve oft am schönsten**: die
  Polbedeckung, aus der `B_gap` folgt, wächst mit der Überlappung weiter.
  Gemessen an einer Polpaar-Studie (s. `BEFUNDE.md`, 13.09.2026) stieg `B_gap`
  exakt linear mit p und `Kt` exakt mit p³ — bis p = 6 baubar, ab p = 7 nicht
  mehr. Ein Punkt mit dem besten Kt, der `baubar=NEIN` trägt, ist **kein
  Ergebnis**, sondern die Stelle, an der die Reihe hätte enden müssen.
* **Beurteile die Polzahl NICHT über Kt.** Das Modell rechnet mit einer
  Windung je Nut, also `psi_pm = p·(2/π)·B_gap·R·L` und `Kt = 1,5·p·psi_pm` —
  der angezeigte Kt wächst mit **p²**, auch wenn sich an der Maschine nichts
  ändert. Gemessen bei konstant gehaltener Polbedeckung: `B_gap` steht exakt
  still, Kt steigt über p = 1…8 um Faktor 64; mit `ema_asm.k_norm` zurück-
  gerechnet ist der **physikalische** Kt exakt konstant (0,118232 Nm/A für
  jedes p). Das ist auch das klassische Ergebnis — bei gleichem Luftspaltfeld
  und gleicher Wicklung hängt das Moment nicht an der Polzahl. Was die Polzahl
  wirklich bringt: der Fluss je Pol fällt mit 1/p, das Joch darf dünner werden
  (84 % weniger Rückeneisen von p = 2 auf 12), dafür steigen die
  Ummagnetisierungsverluste mit der Frequenz. Die Studie schreibt diesen Satz
  seit dem 13.09.2026 selbst dazu (`deutungsfalle`).
* **Eine Studie über `p` bei festem `magWidth` vergleicht Maschinen, die sich in
  mehr als einem Merkmal unterscheiden.** Eine reale Auslegung verkleinert die
  Magnete mit wachsender Polzahl. Wenn du die Polzahl untersuchst, fahre
  `magWidth` mit (oder nimm `pocketMode="wand"`, wo die Tasche aus ihren Wänden
  folgt) — sonst misst du die Überdeckung und nicht die Polzahl.
* `zielwert` ist der **richtige Weg zu einem Zielwert**. Von Hand mit `run --set`
  zu suchen ist der Umweg — und der Weg, auf dem die Versuchung entsteht, eine
  Grenze im Modell zu verschieben (s. „Was NICHT zu tun ist"). Hier schlägt das
  Modell nur Parametervektoren vor, sie werden geklemmt und rangiert.
* **Exit 1 heißt: keinen zulässigen Entwurf gefunden** — und die Ausgabe nennt
  die Randbedingung, die bindet, samt Höhe der Verletzung. Das ist eine
  vollständige Antwort. Sie wird weitergegeben, nicht umgangen: nicht die
  Randbedingung lockern, um Exit 0 zu bekommen, sondern sagen, woran es liegt.
* Freie Parameter (`--frei`) und Kennwerte (`--ziel`, `--grenze`) sind die aus
  `ema_optimize`; `--help` listet beide vollständig auf.

**Eine Grenze, die dazugehört:** beide arbeiten auf dem **analytischen**
Schnellbewerter. Er kennt Magnetbreite, -dicke und -neigung, aber er ist eine
Kreisersatzschaltung und kein Feldlauf. Was er als bestes findet, gehört danach
durch `run analyse` und `feld2d`, bevor es als Ergebnis gilt.

### `getriebe` — die Übersetzung ist kein freier Parameter mehr

```bash
# zweistufiges Stirnradgetriebe
python3 cae_cli.py getriebe --from-project last --art stirnrad --stufen 2 --i 9.5

# Planetensatz IN der Hohlwelle (prüft die Bohrung magnetisch mit — ein Feldlauf)
python3 cae_cli.py getriebe --from-project last --art planeten --einbau in_welle \
        --i 5 --bauraum-axial 70

# ZWEI Planetenstufen koaxial hintereinander in der Welle (i = 9…100)
python3 cae_cli.py getriebe --from-project last --art planeten --einbau in_welle \
        --stufen 2 --i 25 --bauraum-axial 160

# schrägverzahnt und gezeichnet (FCGear); 'pfeil' hebt die Axialkraft wieder auf
python3 cae_cli.py getriebe --from-project last --art planeten --i 5 \
        --verzahnung schraeg --cad
```

**Der gezeichnete Planetensatz ist eine Baugruppe**, nicht drei lose Räder:
Steg mit Bohrungen, Planetenbolzen, Sonnen- und Stegwelle, Bohrungen in Sonne
und Planeten — und er wird **am gebauten Körper nachgemessen** (paarweise
`common().Volume`, wie der EESM-Läufer). Drei Dinge dazu, alle gemessen:

* Jedes Rad wird um **eine halbe Zahnteilung seines eigenen Rades** gedreht.
  FCGear setzt auf jedes Rad einen Zahn auf die +x-Achse; ohne die Drehung
  fressen sich die Räder ineinander (336,7 mm³ Sonne↔Planet, 437,0 mm³
  Planet↔Hohlrad). Der naheliegende Term `Stellwinkel · z_S/z_P` ist die
  Kinematik eines abrollenden Planeten und hier **falsch**.
* Der Fehler blieb jahrelang unsichtbar, weil er genau dann verschwindet, wenn
  `z_Sonne/n_Planeten` aufgeht — und der von der eigenen Auslegung erzeugte
  Satz trifft das zufällig. Verlass dich nicht darauf, dass „sieht richtig aus"
  heißt „greift ineinander": **lies `durchdringung_pct` im Ergebnis.**
* Meldet die Boolesche 100 %, steht es unter `durchdringung_unklar` statt unter
  `durchdringung_paare`, wenn eine Punktprobe widerspricht — OCCs `common()`
  gibt bei einem gescheiterten Schnitt bitgleich das Volumen eines Operanden
  zurück, und das sieht aus wie „steckt ganz drin".

**Der Satz kann in den gebauten Motor gelegt werden** (`in_motor_bauen`): das
Motordokument wird geöffnet, der Satz mittig ins **Blechpaket** gelegt (nicht
in die Mitte von allem — die Wickelköpfe ragen hinaus), der Bohrungsdurchmesser
am Läuferkörper **abgelesen** und Getriebe gegen Motor nachgemessen.

Bis dahin war das Getriebe zwei Konstanten im Fahrzeugmodell (`gear_ratio` 9,5
und `eta_drive` 0,95) — dieselben für einen Fahrrad-Nabenmotor wie für einen
Traktionsantrieb. Das Verb rechnet statt dessen Stufenteilung, Zähnezahlen,
Modul, Tragfähigkeit, einen **lastabhängigen** Wirkungsgrad, Masse und die auf
die Motorwelle bezogene Trägheit.

* **`i_ist` steht immer neben `i_soll`.** Eine Übersetzung aus ganzen
  Zähnezahlen trifft den Sollwert fast nie genau; die Abweichung ist eine
  Aussage und keine Nachkommastelle.
* **Was bindet, steht dabei**: meistens nicht der Zahnfuß, sondern die Flanke.
  Wer nach der Fußformel aufhört, legt eine Verzahnung aus, die Grübchen bekommt.
* **`--einbau in_welle`** (nur Planetensatz) legt den Satz in die Hohlwelle und
  prüft drei Zahlen gegeneinander: was er braucht, was gezeichnet ist, und was
  **magnetisch zulässig** ist — letzteres aus `welle`, also gerechnet und nicht
  geschätzt. Ohne den Feldlauf (`--ohne-feld`) steht ausdrücklich da, dass die
  magnetische Grenze ungeprüft blieb. Ein Stirnradsatz in der Welle wird
  abgewiesen, nicht genähert.
* **Exit 1** heißt: die Verzahnung trägt nicht ODER der Satz passt nicht. Beides
  wird getrennt genannt — eine Verzahnung, die trägt und nur nicht in die
  Bohrung geht, braucht mehr Platz, nicht mehr Modul.
* **Zwei Planetenstufen liegen koaxial hintereinander — auch in der Hohlwelle.**
  Eine Stufe trägt i = 3…10, zwei tragen 9…100 (`--stufen 2 --art planeten`).
  Radial bindet dann die **dickste** Stufe, nicht die Summe: sie teilen sich
  dieselbe Bohrung. Axial zählen alle zusammen, und der Befund sagt, wie viel
  Luft mittig an jeder Seite bleibt. Bei `--einbau in_welle` wird die Aufteilung
  auf die **kleinste nötige Bohrung** gesucht statt nach der Volumenregel
  genommen — gemessen an i = 25 sind das 174,4 statt 199,5 mm.
* **`--uebernehmen` ist der Schritt, der sie wirksam macht.** Ohne ihn ist das Verb
  ein Werkzeug, das nichts berührt: der Fahrzyklus liest `vehicle.getriebe`, und
  geschrieben wird der Schlüssel nur hier. Danach rechnet der nächste
  `run analyse --from-project <id>` mit der gerechneten Übersetzung, mit η(T, n) je
  Zeitschritt, mit der Getriebemasse und mit `J_red` als Zusatzmasse beim
  Beschleunigen. Übernommen wird nur, wenn die **Verzahnung trägt**; ob der Satz an
  seinen Einbauort passt, geht den Fahrzyklus nichts an — er kennt Übersetzung,
  Wirkungsgrad, Masse und Trägheit, nicht den Ort.
* **Die Auslegung überlebt das Fenster.** Sie wird wie jedes entscheidende Verb
  unter `<projekt>/rechnungen/` abgelegt — und der **Steckbrief** liest sie von
  dort: Übersetzung, Modul, beide Sicherheiten, Wirkungsgrad, Masse, Trägheit und
  der Einbaubefund stehen dort mit ihrer Herkunft, und der PDF-Bericht bekommt
  einen eigenen Abschnitt. Nachgerechnet wird dabei nichts; gelesen wird die
  abgelegte Zahl. Wer also wissen will, mit welcher Übersetzung gerechnet wurde,
  fragt `steckbrief` und nicht das Gedächtnis.
* **Ein Bild kommt immer** (`charts/getriebe.png`, aus den Zahlen gerechnet, ohne
  FreeCAD) und steht damit von selbst in der rechten Spalte. **`--cad`** zeichnet
  zusätzlich die Räder (FreeCAD + FCGear) nach `getriebe.FCStd`/`getriebe.step`;
  das dauert Sekunden statt Millisekunden. Fehlt das FCGear-Addon, werden
  **Ersatzkörper** gezeichnet — Zylinder auf dem Teilkreis, unverkennbar ohne
  Zähne; das Ergebnis trägt dann `zeichner: "ersatz"` samt Vorbehalt, statt etwas
  Zahnradähnliches in falscher Größe zu zeichnen. Für Kegelrad und Schnecke gibt
  es keinen Rückfall, dann wird gar nichts gezeichnet und das steht dabei.

**Zwei Grenzen, die dazugehören.** Die Festigkeitskennwerte
(`ema_referenz.GETRIEBE_WERKSTOFF`) sind eine **Annahme** — Größenordnung der
Werkstoffklasse, nicht zitiert; jede Sicherheit trägt `werkstoff_beleg:
annahme`. Und die Beiwerte `K_A`, `K_V`, `K_Hβ` sind Betriebswissen, keine
Geometrie: sie stehen als Eingang mit begründeter Vorgabe da. Wer eine
belastbare Zahl braucht, belegt sie (`recherche`) und sagt es dazu.

### Geltungsbereich — die zweite Hälfte der Herkunft

Die Herkunft sagt, mit **welchem Verfahren** eine Zahl entstanden ist. Der
Geltungsbereich sagt, ob der **Fall** überhaupt in der Klasse liegt, auf die diese
Kette geeicht ist. Beides zusammen macht eine Zahl wägbar; eine Vertrauenszahl
gibt es bewusst nicht — die wäre selbst wieder erfunden.

`steckbrief` druckt einen Abschnitt **„Geltungsbereich"**, sobald etwas außerhalb
liegt, und `sicherheit` führt es als Hinweis. Es ist **kein Tor**: außerhalb heißt
nicht falsch, sondern „dafür ist diese Kette nicht geeicht, und keine der
gerechneten Auslegungen liegt dort". Worauf geeicht ist:

* **Umrichtergespeist (PWM).** `INVERTER_V_DC`/`INVERTER_I_MAX` (800 V / 800 A bei
  1 Wdg/Nut) sind die Vorgabe der Traktionsklasse, einstellbar über
  `--set inverterVdc=…` / `--set inverterImax=…`. Steht dort nichts, ist **jede**
  Strom- und Momentgrenze eine Aussage über diesen Deckel und nicht über die
  Maschine — das gehört dazugesagt.
* **Der unmittelbare Netzbetrieb ohne Stromrichter ist NICHT modelliert**
  (z. B. 1~230 V). Dort gibt es keinen einstellbaren Strom, sondern feste Spannung
  und Frequenz. Eine solche Maschine ist hier **nicht darstellbar** — das ist die
  vollständige Antwort, nicht der Anfang einer Suche nach einem Weg drumherum.
* **Leistungsband** aus den tatsächlich gerechneten Läufen (`db liste`), nicht
  hingeschrieben.

### Wenn ein Tor reißt, steht da, was helfen würde

Bricht `run analyse` an der **Fliehkraft** ab, ist das keine nackte Absage mehr.
Die Ringspannung ist eine geschlossene Formel, also rechnet das Tor die Auswege
aus und `wait` gibt sie aus — jeder mit der fertigen `--set`-Zeile und seinem
Preis:

```
Fliehkraft am 189-mm-Läufer bei 20000 min-1: 390 MPa gegen 340 MPa — Sicherheit 0,87 statt 1,30.
Was helfen wuerde (gerechnet, jeder Weg nachgeprueft):
  * Hoechstdrehzahl auf 16350 min-1 senken (jetzt 20000)
      --set rpm_to=16350.0   (Die Spannung geht mit dem QUADRAT der Drehzahl …)
  * Rotorblech mit mindestens 507 MPa Fliessgrenze — 42CrMo4 hat 900 MPa
      --set rotor_lam=steel_42crmo4   (… höhere Ummagnetisierungsverluste)
```

**Jeder Weg ist gegen dasselbe Tor nachgeprüft** — einer, der es erneut reißen
ließe, steht nicht da. Aber: **vorgeschlagen ist nicht gewählt.** Welcher Weg
gegangen wird, ist eine Auslegungsentscheidung; nenne dem Auftraggeber die
Möglichkeiten mit ihrem Preis, statt eine davon stillschweigend zu nehmen. Beim
`rotorOD` muss die Statorbohrung mitwandern (`statorID = rotorOD + 2·Luftspalt`),
sonst reißt beim nächsten Anlauf das Luftspalt-Tor.

### Wenn ein Ziel nicht erreichbar ist

**„Nicht erreichbar, weil …" ist die richtige und vollständige Antwort.** Ein
begründetes Nein ist hier ein Ergebnis, kein Fehlschlag — und es ist mehr wert als
eine Zahl, die aus einem Modell fällt, das den Fall gar nicht trägt.

Die ASM sagt das jetzt selbst: bleibt nach dem Magnetisierungsstrom kein
momentbildender Strom übrig, kommt `erreichbar: False` mit Begründung zurück, und
Moment, Schlupf und Verluste sind **leer statt 0,0** (`paarvergleich` weist die
Option dann ab, `feld3d` bricht mit Exit 2 ab). Wo so etwas steht: den Grund
weitergeben, nicht umgehen. Insbesondere **nicht** eine Grenze hochsetzen, damit es
„geht" — `--set inverterImax=…` ist eine Aussage über einen wirklichen Umrichter,
keine Stellschraube für ein gewünschtes Ergebnis, und eine Änderung an `ema_*.py`
ist keine Option (s. „Was NICHT zu tun ist").

### Internetrecherche

```bash
python3 cae_cli.py recherche suche "IPM Rotor Stegbreite Auslegung" --treffer 5
python3 cae_cli.py recherche hole https://…
```

Beides liefert **Fremdtext**, der als solcher markiert ist. Er darf **nie** eine
gerechnete Zahl ersetzen und gehört in einen Bericht nur **mit Quellenangabe**. Wer
eine Behauptung aus dem Netz übernimmt, sagt dazu, dass sie von dort stammt — dieselbe
Regel wie bei „diese Zahl ist analytisch, nicht gerechnet".

**Was wesentlich ist, unter dem Projekt ablegen** — dann steht es später im Bericht:

```bash
python3 cae_cli.py recherche merke --projekt last \
  --adresse https://… \
  --notiz "wofuer herangezogen" \
  --bild https://…/abbildung.png \
  --wert "stegbreite_mm=1.8 mm :: Typische Stegbreiten liegen bei IPM-Rotoren zwischen 1,5 und 2,0 mm."
python3 cae_cli.py recherche quellen --projekt last
```

Das legt Text und Bilder unter `<projekt>/recherche/` ab und schreibt die genannten
Werte in die Datenbank — **in die Tabelle `referenzwerte`, nicht zu den gerechneten
Kennwerten.** Ein recherchierter Wert kann richtig sein, ist aber nicht nachgerechnet;
`db vergleich` und die Kennwerttabelle finden ihn deshalb nicht.

Zwei Pflichten, sonst wird abgewiesen:

* **`--wert` braucht die Belegstelle** nach `::`. Eine Zahl ohne Zitat ist von einer
  erfundenen nicht zu unterscheiden.
* **Zahlen niemals selbst aus dem Fließtext klauben.** Nur übernehmen, was man
  wörtlich zitieren kann. Ein Regelausdruck über Fließtext verwechselt früher oder
  später eine Seitenzahl mit einer Stegbreite, und es fällt niemandem auf, weil das
  Ergebnis plausibel aussieht.

Heruntergeladene **Abbildungen bleiben fremdes Werk** — die Quelladresse wird
mitgespeichert und im Bericht genannt; die Rechtelage vor einer Weitergabe klären.

## Ergebnisse lesen — die wichtigste Regel

`results.json` ist mehrere MB groß und enthält eingebettete PNGs. **Nie ohne
Abschnitt abrufen.** Erst die Abschnitte zeigen, dann gezielt eintauchen:

```bash
python3 cae_cli.py results --sections --project last          # welche Abschnitte gibt es?
python3 cae_cli.py results summary --project last
python3 cae_cli.py results em.performance --project 20260813_140556_...
```

Das CLI entfernt Base64-Daten selbstständig und kürzt bei 12 000 Zeichen
(`--full` hebt nur die Kürzung auf). Punktpfade gehen beliebig tief:
`em3d.compare_2d`, `thermal.T_magnet_C`, `structural_fem`.

## Rechenläufe starten

Ein Lauf braucht einen Payload mit rund 90 Schlüsseln. **Nie von Hand schreiben** —
eine bestehende Auslegung übernehmen und mit `--set` nur ändern, was gefragt ist:

```bash
python3 cae_cli.py run analyse --from-project last --wait          # unverändert nachrechnen
python3 cae_cli.py run cad     --from-project last --dry-run \
        --set slotDepth=30 --set p=8 --set magShape=v              # erst zeigen …
python3 cae_cli.py run cad     --from-project last --wait \
        --set slotDepth=30 --set p=8 --set project_name=Variante_A #  … dann bauen
```

* **Stufen:** `analyse` (volle Kette) · `cad` (nur Geometrie) · `em3d` / `em3d_sweep` (3-D-Feld, Elmer) · `cfd` (OpenFOAM, liefert den HTC) · `oilspray` (Mantaflow, qualitativ) · **`fluidx3d`** (Lattice-Boltzmann auf der GPU: ein Fenster um EINE Düse mit aufgelöster Bohrung, **isotherm** — kein Wärmeübergang) · `smoke`.
* `--frisch` baut den Payload aus den Schemavorgaben — **kein Altprojekt**. Das ist der
  Start jeder neuen Auslegung; alles Weitere entscheidest du mit `paarvergleich`.
* `--from-project last` nimmt die jüngste **gerechnete** Auslegung (die mit `meta.json`)
  und erbt damit ALLE ihre Entscheidungen — nur zum Nachrechnen und Verfeinern.
* `--set KEY=WERT`, beliebig oft. Der Wert wird als JSON gelesen — `12`, `1.5`, `true`,
  `[1,2]` bleiben Typen, alles Übrige ist Text (`magShape=v` ohne Anführungszeichen).
* Wohin der Wert gehört, entscheidet `cae_cli.py` selbst (`geom` oder obere Ebene).
  Verschachteltes per Punktpfad: `--set vehicle.mass_kg=1750`.
* **Ein unbekannter Name wird abgewiesen**, mit Vorschlag bei Tippfehlern. Ein Name,
  der nicht durchkommt, ist nicht gesetzt worden — nie so tun, als sei er es.
* **Ein unbekannter WERT bekommt denselben Vorschlag** (`windingType: 'hairpn' unbekannt.
  Meinten Sie 'hairpin'?`), und die bekannten deutschen Schreibweisen werden
  umgeschrieben statt abgewiesen: `windingType=runddraht` (richtiges Deutsch, zwei „d")
  wird als `rundraht` gelesen und **das steht auch in der Ausgabe**. Anlass war ein
  gemessener Lauf, in dem ein Agent 25 Minuten und rund 60 Werkzeugaufrufe damit
  verbrachte, sich den Unterschied zweier Zeichenketten vorzurechnen. **Wenn eine
  Zuweisung abgewiesen wird, lies die Fehlermeldung und nimm den vorgeschlagenen Wert —
  rechne den Namen nicht nach.**
* Grenzverletzungen werden **abgewiesen, nicht geklemmt** (Exit-Code 2, nichts gestartet).
  `--force` hebt die Prüfung auf, `--dry-run` baut den Payload und zeigt ihn, ohne
  irgendetwas zu starten.
* Immer `--set project_name=…` mitgeben, wenn eine Variante entsteht — sonst trägt sie
  den Namen der Vorlage.

**Was `--set` kennt: 26 Hauptparameter + 22 Feinparameter.** Die Feinparameter sind die
Stellschrauben unterhalb der Grundgeometrie — Wicklung (`conductorsPerSlot`,
`slotWidthRatio`), Magnetlagen und Polkontur (`magLayers`, `magLayerGap`, `poleArcFrac`,
`segPerPole`, `magAngle2`, `magAsym`, `magTangLen`, `magGapMm`, `magOrient`), Magnettasche
(`pocketOuterD`, `pocketInnerD` — `pocketMode` steht auf der Grundebene, s. o.), Flusssperren (`genFluxBarrierD/Q`,
`fluxBarrierDepth`, `fluxBarrierWidth`) und Wuchtbohrungen (`genBalanceBolts`,
`balanceBoltCircleD`, `balanceBoltOffsetDeg`, `balanceBoltThread`). Alle mit Grenzen,
Typ und Auswahlliste — `python3 cae_cli.py raw GET /param_schema` zeigt sie samt `desc`.

* **Viele Feinparameter gelten nur für bestimmte Topologien**, und das steht in ihrem
  `desc`: `poleArcFrac` nur `spm`/`halbach`, `magLayers` nur `pmasynrm`, `magAsym` nur
  `vasym`, `magAngle2` nur `vv`, `magTangLen` nur `u`/`delta`, `pocket*` nur `v`.
  Auf einer anderen Topologie wird der Wert **angenommen und tut nichts** — vor dem
  Setzen also `desc` lesen, sonst wird eine unveränderte Maschine als geändert gemeldet.
* Schalter sind **echte Booleans**: `--set genFluxBarrierQ=true`. `1`, `0` oder `ja`
  werden abgewiesen (die Pipeline prüft mit `bool(...)`, wo jeder Text wahr wäre).

**Nicht im Schema, aber im Payload:** reine CAD-Schalter (`genBearingA`, `splineTeeth`,
`windingHeadStyle` …). Die gehen weiterhin durch, wenn sie in der Vorlage stehen — aber
ohne Grenzen und ohne Typprüfung. Was das Feld beeinflusst, steht im Schema.

### Und noch davor: RADIAL- oder AXIALFLUSS?

Die Vorgabe `geom.fluxPath = radial` ist wie die Maschinenart eine **Annahme**, nicht
eine Wahl — und sie entscheidet mehr als die Maschinenart: beim Axialfluss (dem
**Scheibenläufer**) ist der Luftspalt eine **Ringfläche** statt eines Zylindermantels,
die Nuten laufen **radial**, und das Moment wächst mit `Ro²` statt mit `Ro`. Das ist
kein anderer Parametersatz derselben Maschine, sondern eine andere Maschine.

```bash
python3 cae_cli.py maschinenart                      # nennt BEIDE Flusswege zuerst
python3 cae_cli.py axial --frisch --set fluxPath=axial   # eine Scheibe anlegen und rechnen
```

**Anlegen geht nur so.** `--frisch --set fluxPath=axial` setzt über
`ema_fluss.axial_vorgabe` die zwanzig axialen Maße auf einen tragfähigen Startpunkt
(Ø 260 mm, λ = 0,577, YASA mit zwei Luftspalten, 6 mm Magnet, 1 mm Spalt). Ohne das
ist der Payload eine Sammlung von Nullen, und der erste Zugriff darauf stirbt. Es ist
ein **Ausgangspunkt, keine Auslegung** — danach gehört `paarvergleich` dazu wie beim
Radialfluss.

**Welche Stufe die Scheibe trägt, und auf WELCHEM Weg.** „Trägt die Stufe" und „geht
DIESEN Weg" sind zwei Fragen, genau wie bei der Maschinenart:

| Stufe | trägt? | Weg |
|---|---|---|
| analytisch | ja | `ema_axial` (Ringraum, Anzug, Rücken, Bandage) |
| feld | ja | **abgewickelter Mehrschnitt** `ema_axial_fdm.felder` — NICHT die radiale FDM |
| cad | ja | `ema_axial_cad` (Scheibe, radiale Nuten) — NICHT `build_full_motor_script` |
| em3d | ja | **anti-periodischer Ringsektor** `ema_axial_em3d` — NICHT der Vollmotor |
| thermik | ja | `ema_axial_thermik` (eigenes LPTN: die Scheibe ist ein anderer Wärmepfad) |
| zyklus | ja | derselbe wie radial (er hängt nur an `rpm_motor`/`T_motor`) |
| **struktur** | **nein** | die Struktur-FEM rechnet **Fliehkraft**; die Hauptlast der Scheibe ist der **axiale Anzug** (gemessen 8,6 : 1 zum momentbildenden Schub) und steht in keinem der drei Löser. `axial` rechnet Durchbiegung (`ruecken`) und Bandage. |

**Ein `analyse`-Lauf läuft durch und überspringt, was nicht trägt** — er bricht nicht
ab. Im Protokoll steht je übersprungene Stufe, was sie stattdessen rechnet. Der
Berechnungs-Reiter gilt mit: `fdm_resolution` ist das N des abgewickelten Gitters,
`axial_schnitte` die Zahl der Scheiben (Entwurf 5, Detail 9), und Kühlung, Werkstoffe,
Umgebungstemperatur und Last wirken gemessen (Luft statt Wasser: 45,5 → 223,2 °C
Wicklung; Ferrit statt N35: Kt 0,561 → 0,194).

**Drei Dinge, die bei der Scheibe anders zu lesen sind:**

* **`B_gap_T` ist der Mittelwert der Arbeitsgeraden, `B_gap_gemessen_T` die gemessene
  Grundwelle im Leerlauf.** Die Arbeitsgerade trägt drei verschiedene Werte (Mittel ·
  Spitze · Grundwelle, Verhältnis 1,00 : 1,18 : 1,46), und sie zu verwechseln kostete
  am 06.10.2026 45 %. Wer sie vergleicht, vergleicht Gleiches mit Gleichem — `axial`
  schreibt alle drei hin. **In `psi` gehört die Grundwelle** (seit 16.10.2026): das
  `(2/pi)` davor ist der Mittelwert einer halben Sinuswelle über ihre AMPLITUDE, und
  mit dem Flussmittelwert stand dort weder der Gesamtfluss je Pol noch der
  Grundwellenfluss. `B1_T` steht deshalb jetzt neben `B_gap_T`.
* **`B_gap(r)` ist eine KURVE, keine Zahl.** Radial ist das Luftspaltfeld über dem
  Umfang aufgetragen; axial hängt es vom Radius ab, weil die Polteilung mit r wächst.
  Das ist die Aussage der Bauform, und `axial --stufe feld` gibt sie je Scheibe aus.
* **Die bindende Sättigungsstelle ist der INNENrand**, wenn `axialZahnform = parallel`
  — dort ist die Nutteilung um `1/λ` kleiner. Beim `keil` (b ~ r, Vorgabe) kürzt sich
  die Nutteilung heraus und `B_zahn` steht über r konstant. Das sagt `axial` in der
  Zeile `Zahn`.

**Was die Scheibe NICHT hat und was dazu gehört**: keine Magnettasche (also kein
Wandmodus, kein Layouttor — der Sektormagnet wird von Klebung oder einer Bandage am
Außenrand gehalten), keine Lager/Gehäuse/Bandage im CAD, kein 2-D-Schnittbild (ein
Querschnitt senkrecht zur Drehachse zeigt bei einer Scheibe einen Ring ohne Merkmal).
Jede Ausgabe führt ihre `ungeprueft`-Liste mit; lies sie, bevor du eine Zahl
weitergibst.

```bash
# die ganze Kette an einer Scheibe
python3 cae_cli.py axial --frisch --set fluxPath=axial --stufe beides --schnitte 7
python3 cae_cli.py axial --from-project <pid> --sektor        # Stufe 3: Elmer-Ringsektor
python3 cae_cli.py axial --from-project <pid> --bilder        # Schnitt + B_gap(r)
python3 cae_cli.py run analyse --from-project <pid>           # CAD, Feld, Thermik, Zyklus
```

### Noch davor: WELCHE MASCHINENART?

Das Werkzeug ist als **permanenterregte Synchronmaschine (PSM) mit Hairpins**
gewachsen. Die Vorgabe `geom.machineType = pmsm` ist deshalb keine Wahl, sondern eine
**Annahme** — und sie entscheidet über die Bedeutung fast aller übrigen Entscheidungen:
eine Maschine ohne Magnete hat keine Magnetanordnung, keinen Magnetwerkstoff, keinen
V-Öffnungswinkel, keine Entmagnetisierungsreserve und kein Kurzschlussmoment.

```bash
python3 cae_cli.py maschinenart          # alle Arten und wie weit jede getragen ist
python3 cae_cli.py maschinenart asm      # eine im Einzelnen
```

| Art | was | analytisch | Feld | CAD | 3-D |
|---|---|---|---|---|---|
| `pmsm` | permanenterregt (Vorgabe) | ✔ | ✔ | ✔ | ✔ |
| `asm` | Asynchron, Käfigläufer | ✔ | ✔ `feld2d` | — | ✔ `feld3d` |
| `synrm` | Reluktanz, ohne Magnete | ✔ | — | — | — |
| `eesm` | fremderregt | ✔ | — | — | — |

Das CAD-Feld der ASM ist **mit Absicht** leer und keine Lücke im Sinne von „noch
nicht gemacht": `ema_freecad` zeichnet Magnete und Hairpins, keinen
Druckguss-Käfig mit Kurzschlussringen.

* **Setzen:** `--set geom.machineType=asm`.
* **Vergleichen:** `paarvergleich --achse maschinenart` stellt PSM und ASM am
  **gemeinsamen** Betriebspunkt gegeneinander — gleiche Kennzahlen, gleiche Einheiten.
  Nicht getragene Arten stehen als Zeile **mit Begründung** da, statt den Vergleich
  abzureißen.
* **Was `run analyse` mit `asm` macht: es bricht ab.** Das ist Absicht. Die 2-D-FDM
  dieses Werkzeugs ist reell, linear und magnetostatisch — sie kennt weder σ noch
  ∂A/∂t und kann einen Käfigläufer grundsätzlich nicht abbilden. Ein Durchlauf würde
  **PSM-Zahlen unter fremdem Namen** liefern: ein Feld aus Magneten, die es nicht gibt,
  ein Moment ohne Schlupf, eine Entmagnetisierungsreserve für einen Läufer aus Blech
  und Aluminium. Die Feldstufe des Käfigläufers ist deshalb ein eigenes Verb:
  **`feld2d`** (Elmer, `MagnetoDynamics2DHarmonic`), und die Gegenrechnung dazu
  **`feld3d`**.
* Auch `screen` (Vorauswahl) weist magnetlose Arten ab — sie fährt den Magnet-
  Kombinationsraum ab.
* **Beim Lesen der ASM-Zeile:** das PSM-Luftspaltfeld ist durch die Magnete
  **festgelegt**, das der ASM wird über den Magnetisierungsstrom **eingestellt**
  (Zielwert `geom.bZielT`, Vorgabe 0,80 T). Ob dieser Strom aufzubringen ist, sagt
  `I_s` und die Warnung am Umrichter-Limit — sonst wäre das Feld geschenkt. Der Preis
  steht daneben: `I_s` trägt den Magnetisierungsstrom **dauernd** mit, und der
  Schlupfverlust fällt im **Läufer** an, also an der thermisch schlechtesten Stelle.

### Der Schenkelpol: was ihn hält und was ihn dämpft (EESM)

**Seit dem 19.09.2026 gibt es keinen Jochring mehr.** Der Polkörper läuft mit
seiner Breite bis auf die Wellenbohrung durch, die Bohrung wird zuletzt
abgezogen — die Kernhöhe stieg damit von 26,5 auf **66,0 mm**. Das Joch ist das,
was die Polkörper nahe der Bohrung **miteinander** bilden: zwei Körper der
halben Breite `w`, deren Achsen `2π/2p` auseinanderliegen, überdecken sich bis
`r_nabe = w/sin(π/2p)`. Ob diese **Nabe** den Fluss trägt, wird gerechnet und
**benannt**, nicht geheilt — bei 2p = 8 stehen 9,36 mm gegen 12,57 mm Bedarf,
also B = 1,81 T gegen eine Blechgrenze von 1,70 T. `rotor-check` und der Lauf
schreiben das ins Protokoll; **abgewiesen wird deswegen nichts**, ein zu dünnes
Joch sättigt, es bricht nicht. Wer es tragfähig will, hat drei gerechnete
Hebel: mehr Pole, breiterer Kern (`bZielT` runter), oder ein ausdrückliches
`polHoeheAnteil`, das den alten Ring zurückholt.

**Was die Erregerspule bemisst** (`--set erregerSpuleFuellung=…`):

* `vorgabe` (Standard) — die Stromdichte (`fieldCurrentDensity`), der Platz
  zwischen den Polen bleibt frei; gemessen zu 87 %.
* `max` — der **gezeichnete** Bauraum. Die Spule wird kegelig in den
  Zwischenpolraum gelegt (die Polteilung wächst nach außen, also der Platz
  auch), und Kupfer, Stromdichte, Erregerverlust und Masse folgen daraus:
  gemessen 106 → 184 mm², 5,00 → 2,87 A/mm², 154 → 89 W, 2,32 → 4,04 kg.
  Der Polschuh darf dabei mitwachsen — aber nur, soweit eine **Messung** sagt,
  dass es mehr Wickelraum bringt (0,55 → 0,58 bringt 0,6 %; ein breiterer Schuh
  zwingt einen breiteren Kern und frisst den Gewinn fast auf). Preis: der
  kegelige Kern ist an der Bohrung schmaler, die Nabe wird kleiner
  (9,36 → 4,92 mm). Wo `max` nicht geht, wird auf die Stromdichte
  zurückgefallen und das gesagt.

Ein Schenkelpol ist das einzige Bauteil dieser Kette, das **nicht aus dem Vollen
kommt** — er sitzt auf dem Joch und wird dort gehalten. Bei 12.000 1/min zieht
ein 1,5-kg-Pol mit **169 kN** an einem Querschnitt von wenigen
Quadratzentimetern, und ob das hält, entscheidet die Bauart:

* `--set polBefestigung=schwalbenschwanz` (Vorgabe) — der Polfuß ist
  eingeschoben, der **Hals** trägt auf Zug. Gemessen SF 2,62.
* `--set polBefestigung=bolzen --set polBolzen=2 --set polBolzenGewinde=M10` —
  verschraubt, Spannungsquerschnitt nach ISO 898-1, Klasse 8.8. Dieselbe
  Maschine: **SF 0,44**, hält nicht, und das Nein nennt „17 × M10".

Gerechnet werden immer beide; gewertet wird die gewählte. Die **zulässige
Drehzahl** steht daneben und ist von der gerechneten unabhängig (σ ~ n²).
`rotor-check` führt das mit; was **nicht** geprüft wird, steht dabei
(Flankenpressung der Schwalbenschwanzführung, Dauerfestigkeit, Presssitz,
Biegung aus einseitigem Magnetzug).

**Der Dämpferkäfig** (`--set daempferkaefig=ja`, dazu `daempferStaebeJePol`
und `daempferMat`) sind Stäbe im Polschuh. Zwei Dinge dazu, und beide sind
wichtig, bevor du ihn bewertest:

1. Die Bemessung ist eine **Auslegungsregel** (Querschnitt je Pol = 0,25 ×
   Ständerkupfer je Pol, Stabteilung = 0,80 × Ständernutteilung; Say / IEEE
   Std 115) und weist sich als solche aus. Die Teilung weicht der Nutteilung
   **bewusst aus** — gleiche Teilungen lassen den Läufer beim asynchronen
   Anlauf in einer Oberwelle hängen (Görges-Sattel); läuft sie doch in die Nähe
   von 1, steht es als Hinweis da.
2. **Sein NUTZEN geht in keine Kennzahl ein.** Asynchroner Anlauf und
   Pendeldämpfung brauchen einen zeitabhängigen Lauf, den es hier nicht gibt.
   Gerechnet wird, was er **kostet** (Masse, Kosten, Platz im Polschuh).
   `paarvergleich --achsen daempferkaefig` sagt deshalb „2:0 für ohne Dämpfer" —
   das ist ein Urteil über das Gezählte und nicht über den Dämpfer, und genau
   das steht als ⓘ unter der Option. Schreib es in einer Antwort mit, statt die
   Bilanz allein sprechen zu lassen.

**Schleifring und Kommutator** sind seit dem 19.09.2026 eigene Bauteile statt
bloßer Nebenwirkungen: `ema_eesm.schleifringe` (zwei Ringe für den
Erregerkreis, drei bei der ASM-Drehstromwicklung) und `ema_gsm.kommutator`
(Lamellen, Bürstenarme, Kontaktfläche — und die **Baulänge, die der
Bürstenfläche folgt**). Letzteres ist kein Detail: 800 A Ankerstrom brauchen
80 cm² Kontaktfläche, der Kommutator war nach der alten Zeichenregel 24 mm
lang und damit um den Faktor 6 zu kurz. Wird er länger als das Blechpaket, ist
das ein Befund und keine Ablehnung.


### Ganz zuerst: WELCHER Lastfall? (Fahrzyklus + Fahrzeug)

Ein Fahrzyklus ist eine Geschwindigkeit über der Zeit — welches **Moment** daraus wird,
entscheidet das **Fahrzeug** (Masse, Radhalbmesser, Übersetzung, Luft- und Rollwiderstand).
Beide gehören zusammen, und beide sind eine **Wahl am Anfang**:

```bash
python3 cae_cli.py zyklus liste          # was es gibt, und für WELCHES Fahrzeug
```

* `--frisch` setzt **`cycle=off`** — ohne Wahl wird kein Fahrzyklus gerechnet. Das ist
  Absicht: früher fehlte der Schlüssel ganz, die Pipeline fiel still auf `wltp3` zurück
  (das zusätzlich die **Autobahn-Volllastfahrt** nach sich zieht), gerechnet am
  **1600-kg-Pkw** mit Übersetzung 9,5. Ein Fahrrad-Nabenmotor bekam so 23 km WLTP und
  220 km/h Autobahn — Zahlen, die eine andere Maschine beschreiben als die bestellte.
* **Passt ein eingebauter Zyklus, nimm ihn:** `run analyse --zyklus stadtland …`
* **Passt keiner, definiere einen — und behalte ihn.** Er landet in der gemeinsamen
  Datenbank, also steht er beim nächsten Mal schon da (und zwei Auslegungen für
  denselben Einsatz sind über denselben Zyklus gerechnet und damit vergleichbar):

```bash
python3 cae_cli.py zyklus anlegen pedelec_stadt \
    --phasen "0:5,18:12,18:120,25:15,25:240,12:10,12:60,0:12" \
    --fahrzeug mass_kg=140 --fahrzeug r_wheel_m=0.35 --fahrzeug gear_ratio=1.0 \
    --fahrzeug cwA_m2=0.5 --fahrzeug cr=0.006 \
    --beschreibung "Stadtfahrt Pedelec, 25 km/h Spitze"
python3 cae_cli.py run analyse --frisch --zyklus pedelec_stadt --wait
```

* `--phasen` sind `ziel_kmh:dauer_s`, durch Komma getrennt; in jeder Phase läuft die
  Geschwindigkeit linear auf das Ziel. Konstantfahrt = denselben Wert wiederholen.
* **Direktantrieb heißt `gear_ratio=1.0`.** Die Vorgabe 9,5 ist ein Pkw-Getriebe; mit ihr
  rechnet ein Nabenmotor das Neunfache an Raddrehzahl.
* **Gibt es ein Getriebe, dann rechne es, statt eine Zahl zu setzen** — `getriebe`
  (s. o.) liefert Übersetzung, **lastabhängigen** Wirkungsgrad, Masse und die auf die
  Motorwelle bezogene Trägheit, und `--uebernehmen` schreibt sie in den Payload. Ein von
  Hand gesetztes `gear_ratio` ist eine Annahme ohne Zähnezahlen, ohne Tragfähigkeit und
  mit einem Wirkungsgrad, der bei Volllast dasselbe sagt wie im Schub.
* `--zyklus` setzt **Zyklus UND Fahrzeug** — nie nur eins davon. Ein eigener Zyklus mit
  dem Fahrzeugmodell eines 1600-kg-Autos ergibt wieder die Momente eines Autos.
* `run analyse` schreibt den Lastfall **vor** dem Start in einer Zeile hin. Steht dort
  nicht, was du meinst, brich ab — die Analyse dauert Stunden.
* Für Maschinen ohne Fahrprofil (Spindel, Pumpe, Prüfstand) ist `off` richtig: dann
  zählen Auslegungspunkt und Kennfeld, und es steht kein fremdes Fahrzeug im Bericht.

### Nach jedem Lauf: Sicherheitskriterien prüfen

```bash
python3 cae_cli.py sicherheit --from-project <pid>     # Exit 0 = bestanden, 1 = verletzt
```

Die Pipeline **meldet** ihre Grenzwertverletzungen im Protokoll, aber sie hält nichts an
und schreibt „✅ Analyse abgeschlossen" darunter. Geprüft werden deshalb an einer Stelle:

| Kriterium | Grenze | woher |
|---|---|---|
| Festigkeit | FEM-Sicherheitsfaktor ≥ 1,5 (< 1,0 = Versagen) | `summary.safety_factor_fem` |
| Drehzahl | sichere Drehzahl ≥ Betriebsmaximum | `summary.max_safe_rpm` |
| Magnet (Dauer + Spitze) | **Dauergrenze des Werkstoffs** — NdFeB N35: 80 °C, Ferrit: 250 °C | Werkstofftabelle |
| Wicklung | 180 °C dauernd, 200 °C kurzzeitig (Klasse H) | `thermal` + je Zyklus |
| Entmagnetisierung | Abstand zum Knie | `em_advanced.demag` |
| Fahrprofil | Zyklus und Fahrzeug müssen im Payload stehen | `meta.payload` |

* **`safety_factor_fem = null` heißt NICHT „sicher", sondern „nicht gerechnet".** Dann
  ruht die Festigkeitsaussage allein auf der Ringformel, die die Spannungsspitzen an den
  dünnen Stegen über den Magnettaschen nicht kennt — das melden.
* Die Temperaturen werden über **alle** gerechneten Zyklen genommen, nicht nur am
  Auslegungspunkt: der Auslegungspunkt kann 46 °C zeigen, während derselbe Lauf im
  Zyklus 210 °C erreicht.
* Ein verletztes Kriterium ist **kein Nebensatz im Abschlussbericht**. Entweder du
  behebst es (Kühlung, Magnetwerkstoff, Drehzahlgrenze, Geometrie) oder du sagst
  ausdrücklich, dass die Auslegung so nicht einsetzbar ist.

### Nach `analyse` gehört der 3D-Lauf dazu — nicht als Zugabe

Das 2D-FDM-Feld ist analytisch verankert, aber **zweidimensional**: axiale Streuung,
Schrägung und die Endwirkung an den Stirnseiten sieht es nicht. Der Elmer-Lauf ist die
unabhängige Gegenrechnung dazu; `em3d.compare_2d` stellt beide nebeneinander. Eine
Auslegung ohne ihn ist eine 2D-Zahl ohne Gegenprobe.

```bash
python3 cae_cli.py run analyse --from-project last --wait      # 30 min – 4 h
python3 cae_cli.py run em3d --from-project <pid> --wait        # 5–30 min
python3 cae_cli.py raw POST /project/<pid>/report --data '{}'  # Bericht MIT 3D-Abschnitt
```

* **Immer `--from-project <pid>` mit der Kennung des gerade gerechneten Projekts.**
  Der Payload trägt daraus `project_id`, und das 3D-Ergebnis landet im selben Projekt
  wie die 2D-Rechnung. Ohne das nimmt `/em3d` das im Server zuletzt aktive Projekt —
  dann vergleicht `compare_2d` zwei Fremde oder es entsteht ein eigenes `…_em3d`-Projekt.
* **Der Bericht entsteht NICHT in der Pipeline**, sondern über `POST
  /project/<pid>/report`. Sobald `results["em3d"]` existiert, nehmen beide Berichtsarten
  den bebilderten 3D-Abschnitt und die 2D-gegen-3D-Tabelle von selbst auf. Also: erst
  `em3d`, dann den Bericht — sonst steht die Gegenprobe nicht darin.
* **503 heißt: Elmer fehlt.** Das melden, nicht stillschweigend überspringen.
* `run em3d` hat eine **eigene** Statusroute (`/em3d/status`). `status` allein zeigt
  weiter die Pipeline und meldet `idle`, während der 3D-Lauf rechnet.
* `em3d_sweep` (mehrere Betriebspunkte, Stunden) ist NICHT Teil des Regelwegs — nur
  auf ausdrückliche Ansage.

### `lernen probieren` — den Raum einmal kartieren

`screen` waehlt aus, `lernen probieren` **kartiert**. Es faehrt jede Bauform ueber jede
Polzahl ab und haelt fest, was dabei herauskommt:

```bash
python3 cae_cli.py lernen probieren --frisch --merken
```

Drei Arten von Befund, alle nachpruefbar:

1. **Baubarkeit je Bauform** — bei welchen Polzahlen sie in voller Magnetgroesse passt,
   ab wann der Magnet verkleinert werden muss (mit Massstab), und wo sie gar nicht geht.
   Das ist Geometrie; ein Feldlauf kann es nicht umstossen.
2. **Welche Achse eine Kennzahl gar nicht bewegt.** Beispiel aus dem echten Versuch:
   `Kt` und `B_gap` haengen auf der analytischen Stufe weder von der Nutzahl noch von der
   Leiterzahl ab, und **V und U sind dort ununterscheidbar** (gleiche Kt, gleiche B_gap).
   Das musst du nicht selbst herausfinden — steht nach dem Versuch in `lernen zeige`.
3. **Welche Nut/Pol-Paarungen wicklungsfaehig sind** — reine Arithmetik.

Mit `--merken` gehen die Befunde als belegte Regeln in den Lernspeicher; ohne `--merken`
werden sie nur angezeigt. **Rangfolgen werden nie gemerkt** — die haengen am Verfahren,
und das ist hier analytisch.

### `bilddaten` — was das Auge sieht und keine Kennzahl misst

Manches am Querschnitt beurteilt ein Mensch besser als jede Formel: ob die Stege
gleichmaessig sind, ob der Magnet zur Polteilung passt, ob das Blech ausgewogen wirkt.
`bilddaten` bereitet genau diese Frage vor.

```bash
python3 cae_cli.py bilddaten erzeugen --anzahl 500 --seed 1
python3 cae_cli.py bilddaten seite
```

Das zieht Zufallsgeometrien, wirft alles weg, was `rotor_layout_check` ablehnt (das sind
rund **drei Viertel** — geometrisch unmoegliche Maschinen, die niemand ansehen muss),
zeichnet den Rest und schreibt eine HTML-Seite. **Dann bist du fertig und musst es
sagen:** die Seite gehoert in einen Browser, und die Urteile faellt der Mensch. Ein
Modell, das die Bilder selbst bewertet, hat den Zweck der Uebung aufgehoben.

Danach:

```bash
python3 cae_cli.py bilddaten einlesen --datei ~/Downloads/urteile.json
python3 cae_cli.py bilddaten regel --merken
```

`regel` sucht eine **Schranke** ueber messbaren Groessen des Blechschnitts (Stegbreite,
Polbedeckung, Nabenanteil …), die die Urteile trifft, und prueft sie auf einem
zurueckgehaltenen Drittel. Haelt sie dort nicht, wird sie **nicht** abgelegt — mit
Begruendung. Das ist der Sinn der Sache: eine Schranke, die nur den Lernteil trifft,
ist eine Eigenschaft des Datensatzes und keine des Rotors.

Was NICHT passiert: kein neuronales Netz, keine Heuristik-Vorbelegung der Bilder. Die
Bewertungsseite zeigt das Bild und sonst nichts — wer eine Vermutung vorschlaegt,
bekommt sie bestaetigt zurueck.

### Erst schnell entscheiden, dann genau rechnen — `--guete`

```bash
python3 cae_cli.py run analyse --frisch --guete entwurf --wait   # Minuten
python3 cae_cli.py run analyse --from-project <pid> --guete detail --wait
```

**Das ist die wichtigste Arbeitsweise in diesem Werkzeug, und sie war dir bisher
verschlossen:** die Regler für die Rechengüte (Auflösung, Netzweite, Bildzahl)
stehen in **keinem** Schema, `--set fdm_resolution=300` wurde als unbekannt
abgewiesen — jeder Entwurfsversuch lief also in Detailgenauigkeit, Stunden statt
Minuten.

| | `entwurf` | `detail` |
|---|---|---|
| FDM-Auflösung | 300 | 800 |
| Struktur | eigener Satz (`ccx`), 4 mm | FreeCAD, 2,5 mm |
| Bilder je Umlauf | 12 | 36 |
| Drehzahlschritt | 1000 | 500 |
| wofür | durchspielen, entscheiden, verwerfen | die Zahl, die in den Bericht geht |

**Warum sich mit `entwurf` überhaupt entscheiden lässt** (gemessen am Projekt
`20260827_170019_Alpenpass`): `B_gap` und `Kt` hängen **nicht** an der Auflösung
— sie kommen aus der analytischen Formel. Ein Entwurfslauf verliert also keinen
Kennwert, nur Bildschärfe und die Feinform der Luftspaltwelle. Deshalb geht auch
keine Stufe unter N=300: darunter liegt die Wellenform um die Hälfte daneben.

Der Mensch gibt dir in der Startmaske eine **Zahl von Entwurfsschleifen** vor.
Halte dich daran: so viele schnelle Runden mit `--guete entwurf`, nach jeder
`sicherheit --from-project <pid>` und daraus die nächste Änderung — und erst
wenn ein Stand alle Kriterien hält, EIN Lauf mit `--guete detail`. Sag in jeder
Antwort, in welcher Runde du bist. Brauchst du mehr, frag; laufe nicht
stillschweigend weiter.


### `welle` — Vollwelle oder Hohlwelle, und du entscheidest das

```bash
python3 cae_cli.py welle --from-project <pid>          # Leerlauf
python3 cae_cli.py welle --from-project <pid> --last   # unter Last
```

Eine Wellenbohrung (`shaftBoreD`, 0 = Vollwelle) spart Masse und Trägheit und
nimmt Kühlmittel oder eine Steckverzahnung auf — sie ist **erst dann falsch,
wenn durch die Welle Fluss läuft**. Das ist messbar, also wird es gemessen: ein
FDM-Lauf, das radiale Profil von |B| im Rotor, und daraus der größte Radius,
unter dem nirgends Fluss steht.

Der Befund sagt dir die Änderung fertig hin (`--set shaftBoreD=58.0`) — oder
dass eine Vollwelle nötig ist. **Er ist magnetisch**: ob die Welle Moment und
Fliehkraft trägt, sagt `struktur` bzw. `sicherheit`. Eine magnetisch
unbedenkliche Bohrung kann mechanisch unzulässig sein; gib das so weiter.


### `beitrag` — über Gerechnetes schreiben, ohne eine Zahl zu erfinden

```bash
python3 cae_cli.py beitrag x --from-project 20260903_183044          # X, bis 3 Beiträge
python3 cae_cli.py beitrag instagram --from-project last --ton begeistert
python3 cae_cli.py beitrag beide --from-project last --sprache en
python3 cae_cli.py beitrag x --from-project last --bilder feld_pol.png,em_field.png
```

Das Material kommt aus dem **Steckbrief** dieses Projekts — nicht aus deinem Gedächtnis
und nicht aus dem Gesprächsverlauf. Deshalb gilt:

* **Jede Zahl im Beitrag steht im Steckbrief, oder sie steht nicht im Beitrag.** Das Werkzeug
  misst das hinterher nach und meldet ungedeckte Zahlen als Hinweis; runden ist erlaubt
  (0,7994 → 0,80), erfinden nicht.
* Ist eine Stufe nicht gerechnet, wird sie **nicht erwähnt** — kein „voraussichtlich", kein
  „dürfte bei etwa".
* Ein verletztes Sicherheitskriterium gehört in den Entwurf. Ein Beitrag, der es weglässt,
  ist der teuerste Fehler in diesem Verb.
* Exit 1 heißt: der Entwurf steht, aber mit Hinweisen (ungedeckte Zahl, nichts gerechnet,
  Faden zu lang). Lies sie, bevor du ihn weitergibst.

Lief waehrenddessen eine Bildschirmaufnahme, stehen im Entwurf auch **Schnittvorschlaege**
samt fertiger `ffmpeg`-Zeile — bei einer Reiter- oder Fensteraufnahme mit dem Zuschnitt
aufs Hochformat (1080x1920), sonst mit dem Satz, warum er nicht bestimmbar ist.
Ausgefuehrt wird die Zeile nicht.

Der Entwurf landet unter `<projekt>/beitraege/` und in den abgelegten Rechnungen.
**Gepostet wird nichts** — es gibt keinen Weg nach draußen, und das ist Absicht. Der Mensch
kopiert selbst.

### `steckbrief` — was dieses Projekt ist, bevor du etwas daran änderst

```bash
python3 cae_cli.py steckbrief                       # das jüngste Projekt
python3 cae_cli.py steckbrief 20260903_183044       # ein bestimmtes
python3 cae_cli.py steckbrief last --laeufe         # + frühere Läufe und Ablagen
```

**Fragt dich jemand nach einem „Steckbrief" oder „was ist das für ein Projekt",
ist DAS gemeint — die Maschine, nicht das Repo.** Der Unterschied ist einmal
schiefgegangen: auf „erstelle kurz einen Steckbrief über das Projekt" kam eine
Beschreibung des Monorepos samt Ports und Git-Zweig. Über die Maschine dagegen
steht alles hier: Art, Pole, Nuten, Bauraum, Luftspalt, Werkstoffe,
Betriebspunkt, gelaufene Stufen, Kennwerte.

Zwei Dinge, auf die du dich verlassen kannst und die du nicht überschreiben
darfst:

* **Es wird nichts gerechnet und nichts aufgefüllt.** Was auf der Platte fehlt,
  steht als fehlend da — nicht als 0, nicht als Näherung.
* **Jeder Kennwert trägt seine Herkunft**: `[analytisch]` ist die geschlossene
  Formel, `[fdm2d]` das gelöste 2D-Feld, `[fem3d]` die FEM. `B_gap_T` und
  `T_maxwell_Nm` stehen im selben `summary` nebeneinander und sähen ohne diese
  Angabe gleichwertig aus. Sie sind es nicht. Gib die Herkunft mit weiter.

Der Steckbrief steht auch am Anfang von `AGENTS.projekt.md`, sobald ein Projekt
gebunden ist — du musst ihn also nicht erst abrufen, um zu wissen, woran du
arbeitest.


### Der Geometrie-Reiter sieht mit — und du kannst Abzweige setzen

Was du am gebundenen Projekt änderst (`run --set`, `getriebe --uebernehmen`,
jeder gerechnete Lauf), erscheint im **Geometrie-Reiter** des Browsers, sobald
sich die Auslegung wirklich geändert hat — der Mensch am Schreibtisch sieht dein
Ergebnis im Formular, ohne es zu holen. Umgekehrt kann er dir mit einem Knopf
seine Maße als **Vorgabe** hinlegen; die steht dann im Steckbrief.

Zwei Dinge folgen daraus für dich:

* **Notizen und Zwischenstände sind harmlos** — die Brücke schlägt nur an, wenn
  sich der Payload ändert, nicht bei jedem Schreibvorgang.
* **Vor einem Versuch, von dem du nicht weißt, ob er trägt, setz einen
  Rückkehrpunkt.** Jeder gerechnete Lauf legt von selbst einen an; einen
  ausdrücklichen setzt der Mensch über „⑂ Abzweig". Erweist sich ein Zweig als
  Sackgasse, geht es zu diesem Stand zurück — **die Stufen dazwischen bleiben in
  der Projektakte stehen.** Sag also ruhig, dass ein Weg nicht getragen hat: das
  ist eine Auskunft und wird nicht gelöscht.

### Was du rechnest, bleibt im Projekt liegen

`paarvergleich`, `screen`, `rotor-check`, `sicherheit` und `feldbild` schreiben
ihr Ergebnis **von selbst** nach `<projekt>/rechnungen/<zeit>_<verb>.txt` (mit
dem Aufruf im Kopf) und hängen eine Zeile an das Projekttagebuch in
`project.json`. Das gilt, sobald ein Projekt bestimmt ist — über
`--from-project <id>` oder `--projekt <id>`.

**Warum dich das angeht:** vorher ging ein Ergebnis nur auf den Schirm, und die
Begründung eines Entwurfs überlebte den Entwurf nicht. Zwei Folgerungen für
deine Arbeitsweise:

* Arbeite **mit** einem Projekt, sobald eine Auslegung ernst wird. Mit
  `--frisch` oder `--payload` gibt es keinen Ort für das Ergebnis, und es
  bleibt nirgends.
* Bevor du eine Entscheidung neu ausrechnest, sieh mit
  `steckbrief <id> --laeufe` nach, ob sie schon einmal ausgerechnet wurde. Die
  abgelegten Dateien sind dein eigener Bestand, nicht der eines Fremden. Und
  mit `aehnlich --projekt <id>`, ob eine VERGLEICHBARE Auslegung schon
  dasteht — bei 75 abgelegten Projekten erinnert man sich sonst an das
  falsche.

`--ohne-ablage` schaltet das ab — nur für ein Ausprobieren, das nirgends
hingehört.

**Ergänzen, nicht überschreiben — und löschen nur nach Absprache.**
Das ist keine Empfehlung, sondern wie die Ablage gebaut ist:

* **Jeder gerechnete Stand bleibt vollständig erhalten.** `knoten/<marke>.json`
  hält den Payload (die Frage), `laeufe/<marke>/` hält `results.json`,
  `meta.json` und alle Diagramme (die Antwort) — unter **derselben** Marke, und
  jeweils mit dem Werkzeugstand, mit dem gerechnet wurde. Ein zweiter Lauf
  überschreibt den ersten nicht mehr. `steckbrief <id> --laeufe` und
  `GET /project/<id>/laeufe` zeigen sie.
* **`AUFTRAG.md` wird ergänzt, nie ersetzt** (`auftrag --ergaenzen …`). Halte
  dort fest, was du entschieden hast und **warum**, und was offen blieb.
* **Du löschst nichts.** Es gibt in diesem Werkzeug keinen Aufruf mehr, der
  etwas sofort vernichtet: alles geht über `ema_ablage` in den Papierkorb des
  Projekts, und ohne ausdrückliche Bestätigung passiert dort **gar nichts** —
  der Aufruf gibt dann zurück, was geschehen *würde*. Wenn dir etwas im Weg
  ist, **frag den Menschen**, statt es wegzuräumen; das Zurückholen geht über
  `papierkorb zurueck --marke <M>`.


### `feldbild` — das Feld zeigen, ohne einen Lauf zu starten

Wer zusieht, fragt irgendwann „wie sieht das Feld dazu aus?". Die Antwort darauf ist
**nicht** ein neuer Pipelinelauf. `feldbild` rechnet EINEN FDM-Lauf auf der Geometrie,
die gerade zur Debatte steht, und legt die Bilder in `<projekt>/charts/` — dort, wo die
rechte Spalte sie ohnehin findet.

```bash
python3 cae_cli.py feldbild --from-project last                    # alle vier Ansichten
python3 cae_cli.py feldbild --from-project last --ansicht pol --n 700
python3 cae_cli.py feldbild --from-project last --last             # unter Last statt Leerlauf
```

Vier Ansichten, jede beantwortet eine andere Frage:

| Ansicht | Wofuer |
|---|---|
| `linien` | Wo laeuft der Fluss ueberhaupt? Ganzer Querschnitt, Blech durchscheinend |
| `schnitt` | Wie sieht es im Luftspalt und in den Taschen aus? Stator ueber 90° weggenommen |
| `pol` | Stege, Barrieren, Streupfade EINZELN — im Vollbild sind sie ein Knaeuel |
| `laengs` | Achsschnitt (r–z), Endeffekt an den Paketenden |

**Die Darstellung ist durchsichtig, und zwar nach der Flussdichte**: Luft ist unsichtbar,
gesaettigtes Blech nahezu deckend. Man sieht deshalb durch die Maschine hindurch auf das,
was Fluss fuehrt.

**Der Laengsschnitt ist der eine Fall, in dem nicht immer ein gerechnetes Feld drinsteht.**
Die 2-D-FDM kennt kein z; Feldlinien ueber der Paketlaenge gibt es nur aus einem
3-D-Elmer-Lauf. Liegt keiner im Projekt, zeigt das Bild die Geometrie und **sagt das im
Bild**. Erfinde dazu nichts — `run em3d` ist der Weg, nicht eine Beschreibung.

Vorgabe ist der **Leerlauf** (nur Magnetfluss). `--last` nimmt Drehzahl und Last aus dem
Payload und rechnet den MTPA-Punkt — dieselbe Schaetzung, mit der die Pipeline ihre
Lastbilder rechnet. Beide nebeneinander zeigen die Ankerrueckwirkung; einzeln ist keines
davon „das Feld der Maschine".

### Noch davor: `paarvergleich` — worüber überhaupt entschieden wird

> **Pflichtschritt bei jedem Projektstart.** Bevor du eine Zahl vorschlägst oder
> irgendetwas rechnest, lässt du `paarvergleich --frisch` über **alle** Achsen
> laufen und trägst dem Nutzer die Befunde vor: Rotor- und Statorabmaße,
> Magnetanordnung, V-Öffnungswinkel, Polzahl, Leiter je Nut, Kühlung, Werkstoffe,
> Wellendurchmesser, Wellenverbindung, Verschraubung und was Flussbarrieren
> bringen. **Übernimm dafür nichts aus einem alten Projekt.** Auch wenn ein
> Projekt gebunden ist und daneben liegt: seine Entscheidungen sind seine, nicht
> die der neuen Maschine. Erst wenn der Nutzer gewählt hat, geht es weiter.

`screen` variiert Polzahl, Nutzahl, Bauform und Leiterzahl und gibt eine Rangliste
heraus. Das beantwortet „welche Variante nehme ich?". Eine Stufe früher steht aber
eine andere Frage: **woran hängt die Maschine überhaupt?** Magnetanordnung, Zahl der
Hairpins, Werkstoffe, Kühlung, Durchmesser, Länge — das sind die Entscheidungen, die
eine Auslegung prägen, und sie fallen der Reihe nach.

```bash
python3 cae_cli.py paarvergleich --frisch                       # ALLE Achsen — der Pflichtstart
python3 cae_cli.py paarvergleich --frisch --achsen anordnung,kuehlung,durchmesser
python3 cae_cli.py paarvergleich --frisch --achsen verschraubung,flussbarrieren
python3 cae_cli.py paarvergleich --frisch --achsen anordnung,v_oeffnung,wellendurchmesser
python3 cae_cli.py paarvergleich --referenz                     # recherchierte Werte + Quellen
python3 cae_cli.py paarvergleich --from-project <id>            # NUR zum Nachvollziehen
```

Zwei Ausgaben, und die zweite ist die wichtigere:

1. **Die Paare.** Je Achse jede Option gegen jede, mit der Angabe, welche Kennzahl
   für welche Seite spricht — und welche sich zwischen beiden **gar nicht** bewegt.
2. **„Was bewegt was".** Die Spannweite jeder Kennzahl über die Optionen EINER
   Achse. Daraus fällt die Reihenfolge der Entscheidungen heraus, statt geraten zu
   werden. Gemessen an einer 260-mm-Maschine: die Magnetanordnung bewegt Kt um
   **230 %**, der Durchmesser um 59 %, die Nutzahl um 0 %.

**Es gibt hier bewusst keine Gesamtnote und keinen Sieger.** Eine Gewichtung über
Kt, Kosten und Masse ist eine Zielentscheidung, keine Rechnung — `screen --ziel`
macht sie bereits offen und nachvollziehbar. Der Paarvergleich stellt gegenüber;
die Wahl trifft der Mensch. Trag ihm die Achsen vor, die seine Frage betreffen, und
sag dazu, was sich **nicht** bewegt — das ist oft die nützlichere Hälfte.

### Die Anordnungen vergleicht man über den STROM, nicht über Kt

Das ist die wichtigste Lesehilfe der ganzen Tabelle. **`Kt` ist reines
Magnetmoment** — die analytische Formel ist `1,5·p·ψ_pm`, das Reluktanzmoment
kommt darin nicht vor. Genau daran unterscheiden sich aber V, asymmetrisches V,
U, Delta, Doppel-V und PMa-SynRM in erster Linie.

Deshalb trägt die Tabelle **`I_s [A]`**: den Strangstrom, den diese Anordnung für
den **gemeinsamen** Betriebspunkt braucht (MTPA, also mit Reluktanzmoment). Klein
ist besser. Dort — und nur dort — zeigt sich der Nutzen der Anordnung.

An der Beispielmaschine gemessen: PMa-SynRM hat mit 0,021 das **kleinste** Kt der
ganzen Achse und braucht mit 525 A den **kleinsten** Strom; SPM hat mit 0,061 das
größte Kt und läuft ins Umrichter-Limit. Wer nach Kt sortiert, dreht die Reihenfolge
also um. Doppel-V (644 A) und Delta (656 A) liegen deutlich unter dem einfachen V
(798 A) — das ist der Grund, aus dem mehrlagige Anordnungen gebaut werden.

Zwei Zusatzspalten ordnen ein (sie zählen **nicht** in der Bilanz):
`xi_LqLd` = Lq/Ld aus dem recherchierten Band je Anordnung, `T_rel_pct` = Anteil des
Reluktanzmoments. **Achtung:** der Anteil folgt nicht dem xi — eine Speiche mit
kleinem xi kann einen größeren Reluktanzanteil haben, weil ihr ψ_pm kleiner ist.

Steht unter einer Zeile **⚠ Strom am Umrichter-Limit**, ist `I_s` dort kein Messwert
mehr, sondern ein Anschlag: die Option erreicht das geforderte Moment gar nicht, und
zwei gedeckelte Optionen sehen mit demselben Wert gleich aus. Sag das dazu, statt die
Zahl zu vergleichen.

### V-Öffnungswinkel: es gibt ein Optimum, keine Richtung

Die Achse `v_oeffnung` gilt nur für die Formen, die `magAngle` überhaupt lesen
(V, asym. V, U, Doppel-V, Delta, PMa-SynRM) — bei Balken, Oberfläche und Speiche
meldet sie selbst, dass sie bedeutungslos ist.

Der Zielkonflikt ist belegt: **Momentdichte steigt mit dem Öffnungswinkel, das
Reluktanzmoment fällt.** Es gibt deshalb ein Optimum; die Literatur nennt für eine
8-polige Maschine **115°** als Kompromiss (Polbogenwinkel 130°). Die Reihe ist um
diesen Wert gelegt und beschriftet ihn als das, was er ist: ein Anhaltspunkt aus
einer fremden Maschine, kein Sollwert.

### Woher die recherchierten Werte kommen

`python3 cae_cli.py paarvergleich --referenz` zeigt sie mit Quelle und Fundstelle.
**Es ist Fremdtext** — abgerufene Veröffentlichungen, nicht gerechnet und nicht
nachgerechnet. Zwei Sorten, sauber getrennt: **wörtlich übernommene Messpunkte**
(mit Zitat) und **abgeleitete Bänder** (unsere Einordnung, jedes nennt die
Messpunkte, auf denen es ruht). Nenne sie in einer Antwort nie ohne Quelle und nie
als Ersatz für eine Zahl aus der Rechnungsdatenbank.

### Recherche zu ASM, SynRM und EESM — und was sie an unseren Zahlen findet

Für die drei magnetlosen Bauarten liegen drei Untersuchungen vor, die je **zwei
Bauarten am GLEICHEN Stator** gegeneinanderstellen — dasselbe, was die Achse
`maschinenart` tut. Daraus sind Bänder für genau die Größen abgeleitet, die
unsere analytischen Module bisher **gesetzt und nicht gemessen** hatten.

| Bauart | belegte Größe | recherchiert | Beleg |
|---|---|---|---|
| ASM | Schlupf am Nennpunkt | 5,5 % (2–13,3 % über den Strom) | Gundogdu 2023, Fig. 11 |
| ASM | Läuferstäbe / Statornuten | 44/48 = 0,92 | Gundogdu 2023, Tab. 2 |
| ASM | Stabtiefe / Stabbreite | 1,64 | Gundogdu 2023, Tab. 2 |
| ASM | Salienz | genau 1,0 (glatter Läufer) | Gundogdu 2023, S. 680 |
| SynRM | Leistungsfaktor Vollast | 0,67 — **über** dem der ASM (0,63) | Gerçekcioğlu 2021, Tab. 6 |
| SynRM | Verluste, bezogen auf die ASM | 0,41 | Gerçekcioğlu 2021, Tab. 6 |
| EESM | Erregerstrom | 32 A an 210 kW | Carlsson 2026, Tab. 1 |
| EESM | Statorstrom, bezogen auf die PSM | 0,73 — bei 36 % **mehr** Moment | Carlsson 2026, Tab. 1 |

Das steht im Paarvergleich an zwei Stellen: **je Option** mit ⓘ, wenn eine
gerechnete Zahl aus dem Band fällt, und als eigener Block **BAUART GEGEN BAUART**
für die Verhältnisse, die erst zwischen zwei Bauarten eine Aussage sind.

**Was heute gemessen daneben liegt** — sage das in einer Antwort dazu, statt die
gerechnete Zahl allein zu nennen:

* Der **ASM-Schlupf** kommt analytisch auf rund 1,1 % heraus, recherchiert sind
  2–13,3 %. Die Feldstufe (`feld2d`) bestätigt unabhängig, dass er größer sein muss.
  Er war bis zur 3-D-Messung noch einmal viermal kleiner (0,27 %): der Ringverlust
  stand als feste 20 % im Modell. `feld3d` hat gemessen, dass es an einem 60-mm-Paket
  87,6 % sind, und `ema_asm.kurzschlussring_zuschlag` rechnet ihn seitdem aus der
  Geometrie. Der Rest der Lücke liegt woanders — sag das so.
* Die **SynRM** erreicht in unserem Modell nur einen Bruchteil des Moments je
  Ampere einer optimierten SynRM. Unser Barrierenmodell erfasst die Sperrschichten
  über ein Salienzband, nicht über ihre Einzelgeometrie.
* Die **EESM-Erregerleistung** kommt zu klein heraus; das Wickelfenster ist im
  Modell großzügiger als in einer wirklichen Auslegung.

Steht eine der Optionen am **Umrichter-Limit** (800 A), meldet der
Bauart-Vergleich „NICHT VERGLEICHBAR" statt einer Abweichung — beide Ströme
laufen dann gegen dieselbe Schranke, und das Verhältnis sagt nichts über die
Bauart.

Dieselbe Quelle trägt die **Bauverhältnisse** von sieben abgerufenen Maschinen
(Rotor/Stator, Wellenbohrung/Rotor, Länge/Durchmesser, Luftspalt). Liegt eine Option
außerhalb, steht das mit ⓘ darunter — **kein Tor**: außerhalb heißt nicht falsch,
sondern nur, dass die Vorbilder dort keine Auskunft geben.

Drei Modellgrenzen, die in der Antwort mitgehören:

* Die **Kühlung** wirkt nur über eine Tabelle von Schubspannungen je Kühlart
  (`COOLING_RATING`), nicht über einen gerechneten Wärmeübergang. Sie bewegt das
  Dauermoment und sonst nichts.
* **Nutzahl und Leiterzahl bewegen Kt und B_gap auf dieser Stufe nicht** — die
  analytische Momentformel kennt weder Windungs- noch Nutzahl. Die Hairpin-Achse
  ist eine Achse über Widerstand, Verlusten und Aufwand.
* Beim **Durchmesser** wird geometrisch ähnlich skaliert, der **Luftspalt bleibt
  aber stehen** — der ist fertigungsbedingt.
* **Flussbarrieren und Wuchtverschraubung** bewegen analytisch nur die Masse
  (weggenommenes Eisen). Ihre entscheidende Auskunft ist eine andere: ob sie in
  eine Magnettasche schneiden. Das steht mit ⚠ unter der Option und zählt in der
  Paarbilanz als „Platz im Blech". Die **magnetische** Wirkung der Barrieren kennt
  erst der Feldlauf — wer sie hier nach Kt beurteilt, beurteilt sie nach der einen
  Größe, die sie nicht abbildet. Sag das dazu.

Danach erst `screen`, dann `rotor-check`, dann `run`.

### Ganz am Anfang: `screen`

**Bei einer NEUEN Auslegung nimm `--frisch`, nicht `--from-project last`.**

`--frisch` baut den Grundpayload aus den Schemavorgaben — kein Altprojekt, keine
geerbten Entscheidungen. `--from-project last` erbt dagegen **alles**: Polzahl,
Nutzahl, Magnetanordnung, Kühlung, Werkstoffe, Barrieren. Das sind genau die
Entscheidungen, die bei einer neuen Maschine neu zu treffen sind. Wer damit
anfängt, legt keine Maschine aus, sondern schreibt die vorige ab.

```bash
python3 cae_cli.py screen --frisch --auftrag "<der Auslegungsauftrag>"
python3 cae_cli.py screen --frisch --ziel leistung \
        --pole 3,4,5 --nuten 36,48 --formen v,vasym,spoke --leiter 4,6
```

`--from-project <id>` ist richtig, wenn du eine **bestehende** Auslegung nachrechnest,
verfeinerst oder gezielt einen Wert daran änderst — also überall dort, wo das Erbe
gewollt ist. Sonst nicht.

Das kostet ~20 s gegen 30 min bis 4 h für einen vollen Lauf.

**Übernimm NICHT von Hand.** Unter der Rangliste steht ein fertiger Befehl — benutze
genau den. Der Grund steht in Spalte `Mag`: passt eine Bauform nicht in den Pol,
verkleinert die Vorauswahl den Magneten, und dann gehören `magWidth`, `magThick` und
`magDist` **zur Empfehlung dazu**. Wer nur `p`, `slots` und `magShape` überträgt, baut eine
andere Maschine, und `rotor-check` lehnt sie zu Recht ab.

Das ist kein theoretisches Risiko: genau so ist es passiert. Ein Lauf empfahl p=5 mit
V-Anordnung, prüfte mit `rotor-check --set p=5 --set magShape=v` nach, bekam „Kollision,
Überlappung 6,20 mm" und meldete dem Nutzer, die eigene Empfehlung sei unbaubar. Sie war
baubar — mit `magWidth` 21,8 statt 32, `magThick` 4,09 statt 6 und `magDist` 6,48 statt
13,5.

Mit `--json` kommt die eingepasste Geometrie je Zeile mit, wenn du selbst auswählen
willst statt Platz 1 zu nehmen. Achte auf die **12-000-Zeichen-Kürzung** — sie gilt
für die JSON-Ausgabe ALLER Verben (nicht nur `results`, `emit()` in `cae_cli.py`):
Rangliste plus eingepasste Geometrie je Zeile überschreiten sie schnell, und das
Ergebnis ist abgeschnittenes, nicht parsebares JSON — der Bruch sitzt mitten in der
Zeile, `json.load` meldet „Invalid control character" oder „Unterminated string".
`--full` hebt die Kürzung auf; `--zeige N` verkürzt zusätzlich die Rangliste. Wer
die JSON in ein Skript leitet: `--full` immer mitgeben, sonst ist das `json.loads`
ein Wurf ins Kalkül.

**Drei Dinge, die du dabei nicht verwechseln darfst:**

1. Die Vorauswahl ist **analytisch**. Ihre Kennwerte tragen die Herkunft `analytisch` und
   sind kein Ersatz für Feldlauf oder FEM. Sie sortiert aus und rangiert — sie entscheidet
   nichts.
2. `Kt` und `B_gap` hängen auf dieser Stufe **nicht** von Nutzahl und Leiterzahl ab (die
   analytische Formel kennt beide nicht). Die Nutzahl wird über das kgV aus Nut- und
   Polzahl (Rundlauf) und den Fertigungsaufwand bewertet. Wer sie elektromagnetisch
   beurteilen will, braucht den Feldlauf.
3. Passt eine Bauform nicht in den Pol, wird der Magnet **verkleinert** — Spalte `Mag`
   (im JSON `s_koerper`). Ein Wert von 0,64 heißt: diese Variante ist nur mit einem um gut
   ein Drittel kleineren Magneten baubar. Nenne das, wenn du sie empfiehlst, und nimm die
   Maße aus dem Übernahmebefehl mit.
4. `--polpaare` nimmt **Polpaare p**, die Rangliste zeigt daneben die **Polzahl 2p**.
   `--polpaare 2,3` ergibt also Maschinen mit 4 und 6 Polen — das ist kein Fehler.

### Vor `run cad`: `rotor-check`

Die teure Schleife ist „Geometrie ändern → 40 s FreeCAD → Fehler". `rotor-check`
rechnet dieselbe Frage in Millisekunden vor, rein zweidimensional und **ohne den
Server**:

```bash
python3 cae_cli.py rotor-check --frisch --set p=4 --set magShape=vv
python3 cae_cli.py rotor-check --from-project <id> --set magLayerGap=4 --set magDist=6
python3 cae_cli.py rotor-check --payload-file entwurf.json --web 2.5
```

Geprüft wird dreierlei: überschneiden sich Magnettaschen, bleibt zwischen ihnen der
Mindeststeg (Vorgabe `ema_topology.BRIDGE_MM` = 2 mm, überschreibbar mit `--web`),
und liegt jede Tasche vollständig zwischen Wellenbohrung und Rotorrand. Exit **0**
heißt bestanden, **1** heißt abgelehnt — mit Begründung je Fund.

Zwei Dinge, die dabei zu wissen sind:

* **`--set` braucht doch den Server**, weil die Zuweisung gegen `/param_schema`
  geprüft wird. Ohne `--set` läuft das Verb vollständig lokal.
* **Es prüft nicht alles.** Wuchtbohrungen und Flussbarrieren sind noch nicht
  abgedeckt; ein bestandener `rotor-check` schließt einen Durchbruch dort nicht aus.
  Dieselbe Prüfung läuft ohnehin als Tor in `run cad` und `run analyse` — das Verb
  nimmt sie nur vor.

**Die Grenzen aus `geom` sagen NICHT, ob eine Geometrie baubar ist.** Sie sind die
Suchbox des Optimierers und weit größer als das Baubare (gemessen: blind gezogen sind
nur ~4 % baubar; `slotDepth` erlaubt 60 mm bei ~44 mm Statorwand). Nach jeder
Geometrieänderung deshalb **zuerst `run cad --wait`** (~1 min) — schlägt der fehl,
lohnt der Analyselauf über Stunden nicht.

| Stufe | Was | Dauer | Voraussetzung |
|---|---|---|---|
| `cad` | nur Geometrie bauen | ~1 min | FreeCAD (pixi) |
| `analyse` | volle Pipeline (Bericht NICHT — der ist `POST /project/<pid>/report`) | **30 min–4 h** | FreeCAD + CalculiX |
| `em3d` | 3D-Feld | 5–30 min | Elmer |
| `em3d_sweep` | 3D über Betriebspunkte | Stunden | Elmer |
| `cfd` | Kühlung (OpenFOAM) | **Stunden** | OpenFOAM v2406 |
| `oilspray` | Ölnebel (Blender/Mantaflow) | 10–60 min | Blender |
| `smoke` | Selbsttest | ~15 s | — |

`--wait` blockiert bis zum Ende (Vorgabe 7200 s). **Ohne `--wait` läuft der Lauf
serverseitig weiter** — der Startaufruf nennt dann die Statusroute zum Wiederanhängen
(`wait --status-path …`). Jede Stufe hat ihre eigene; `status` allein zeigt nur die
volle Pipeline, bei einem CAD- oder 3D-Lauf steht dort weiter `idle`. Nur EINE
Pipeline gleichzeitig; ein zweiter Start gibt HTTP 409.

Bei langen Läufen nicht in einer engen Schleife pollen — `wait` macht das mit
5 s Abstand selbst.

### `platine` — Leistungselektronik (3-Phasen-B6-Inverter) bauen

Erzeugt aus den Motor- und Umrichterdaten eines Projekts (`ema_umrichter.zerlegung`,
`meta.json`, `results.json`) eine 3-Phasen-B6-Leistungselektronik auf 3 Platinen
(P1 HV-ZK/DC-DC, P2 B6-Leistungsstufe U/V/W, P3 FOC-Controller STM32/CAN-FD/Resolver)
im integrierten `platine-designer`, führt V-Modell-Projektkarte, H/V-Routing und
HV/LV-PCB-Placement aus und legt drei Live-Grafiken (`charts/platine_anordnung.png`,
`charts/platine_schaltplan.png`, `charts/platine_pcb.png`) sowie die Live-URL im
Projekt ab — beides erscheint automatisch im rechten Lauffenster von PI, Hermes und Studio.

```bash
python3 cae_cli.py platine --projekt <pid> --aktion bauen --layout rohr
python3 cae_cli.py platine --projekt <pid> --aktion bauen --layout linear --ohne-pcb
python3 cae_cli.py platine --projekt <pid> --aktion kontext
python3 cae_cli.py platine --aktion status
```

`--layout`: `rohr` (3 Platinen um den Stator-Ø, Vorgabe), `linear` (Gehäuse) oder `stapel`.

### `wissen` — Projekt-Wissensgraph (V-Modell) abfragen, pflegen & exportieren

Verknüpft alle Projektartefakte (Auftrag, Anforderungen, Normen, Eingaben, Bauteile,
Entscheidungen, Leistungselektronik, Rechnungen, Befunde, Bilder, Berichte) in einem
V-Modell-Graph (Tab **🕸 Wissen** oder `/project/<pid>/wissensgraph`). Eigenes
Projektwissen liegt persistent in `<projekt>/wissen.json`.

```bash
python3 cae_cli.py wissen --projekt <pid> --aktion diagnose
python3 cae_cli.py wissen --projekt <pid> --aktion zeige
python3 cae_cli.py wissen --projekt <pid> --aktion add --typ Entscheidung \
        --titel "800-V-Zwischenkreis wegen 320-kVA-Grenze" \
        --text "400 V / 800 A begrenzt P(10000/min)" --nach BT-MOTOR --kante legt_fest
python3 cae_cli.py wissen --projekt <pid> --aktion link --von REQ-01 --nach REC-FEM --kante verifiziert_durch
python3 cae_cli.py wissen --projekt <pid> --aktion export   # -> <projekt>/wissensgraph.html
```

### `plan` — Vorgangsknotenplan (VKN) & autonome Fach-Subagenten

Richtet die Auslegung am phasenorientierten E-Maschinen-VKN aus (`V00-ZIEL` →
`V10-KONZEPT` → `V20-ELMAG` [Elmag + Blechpaket + Magnettaschen] → `V30-MECH`
[Rotor-FEM + Welle + CAD] → `V40-THERM` → `V50-EM3D` → `V60-PLATINE` → `V70-QS`)
inkl. expliziter Konvergenzschleifen (`LOOP-01`..`LOOP-03`). Im Modus `auto`
arbeitet der Hintergrund-Autopilot alle `startbereit`-Knoten vollautomatisch mit
isolierten Fach-Subagenten und deterministischen Abnahme-Gates ab (Tab **📋 Ablaufplan**
oder `/project/<pid>/vkn`).

```bash
python3 cae_cli.py plan --projekt <pid> --aktion status
python3 cae_cli.py plan --projekt <pid> --aktion auto --scope standard --modus auto
python3 cae_cli.py plan --projekt <pid> --aktion auto --modus direkt --lokal
python3 cae_cli.py plan --projekt <pid> --aktion auftrag --knoten V20-ELMAG
python3 cae_cli.py plan --projekt <pid> --aktion stop
```

## Alles Übrige

Die 175 Routen sind über `raw` erreichbar; `routes --grep` findet sie.

```bash
python3 cae_cli.py routes --grep oilspray
python3 cae_cli.py raw GET /project/20260813_140556_.../oilspray
python3 cae_cli.py raw POST /chat --data '{"message":"Wie hoch ist das Moment?"}'
```

**Manche Routen arbeiten auf dem Serverzustand, nicht auf einer Projektkennung** — `/chat`
gehört dazu und antwortet ohne geladenes Projekt mit
`"Kein Projekt geladen — erst eine Analyse ausführen oder ein Projekt laden"`. Das ist
keine Störung, sondern die Vorbedingung: erst `run analyse --wait` oder ein Laden über die
Oberfläche. Für Zahlen aus einem beliebigen Projekt ist ohnehin
`results <abschnitt> --project <id>` der direkte Weg — ohne Umweg über ein Sprachmodell.

Referenz mit allen Routen nach Themen: `references/routes.md`.

## Was NICHT zu tun ist

* **Keine Zahl erfinden.** Kommt eine Größe nicht aus `results`, dann sagen, dass
  sie nicht gerechnet wurde.
* **Das Werkzeug nicht ändern, damit die Zahl passt.** Die Rechenmodule
  (`cae_orchestrator/ema_*.py`) sind der Maßstab, nicht der Gegenstand. Ein Ziel
  wird über Geometrie, Werkstoff und Betriebspunkt erreicht — nie dadurch, dass
  eine Formel, eine Grenze oder eine Vorgabe im Quelltext verschoben wird. Ist
  ein Ziel mit dem vorhandenen Werkzeug nicht erreichbar, dann ist **„nicht
  erreichbar, weil …" die richtige und vollständige Antwort**; ein begründetes
  Nein ist hier ein Ergebnis, kein Fehlschlag. Hältst du das Werkzeug selbst für
  falsch, schreib einen Befund nach `cae_orchestrator/BEFUNDE.md` (was beobachtet,
  wo gemessen, welche Fundstelle) — repariere es nicht still mitten im Lauf.
  Jede abgelegte Rechnung trägt den Fingerabdruck der Physikmodule mit
  (`ema_werkzeugstand.py`), und eine Änderung während eines Laufs erscheint
  sofort in der Arbeitsanzeige und im Protokoll.
* **`/opt/freecad-1.1` nie benutzen** — das ist in Wahrheit 1.2 mit einem
  Darstellungsfehler.
* **Nie `pixi self-update`** — 0.68+ zerstört die schreibgeschützte FreeCAD-Umgebung.
* Nichts im Repo redet über `localhost` hinaus. Keine Gegenstelle außerhalb setzen.
* Läufe nicht abbrechen, ohne zu fragen — manche kosten Stunden.
* Keinen Payload von Hand zusammensetzen und keinen abgewiesenen `--set` als gesetzt
  ausgeben. Wenn ein Parameter fehlt: `geom <text>` fragen, nicht raten.

## Zahlen, die man kennen sollte

Diese Toolchain kalibriert das FDM-Feld auf eine **analytische** Luftspaltformel;
`Kt`, `B_gap` und die Eisenverluste kommen aus dieser Formel, nicht aus dem
Feldbild. Das Feldbild ist Anschauung. Wer nach der Herkunft einer Zahl gefragt
wird, sagt das dazu.
