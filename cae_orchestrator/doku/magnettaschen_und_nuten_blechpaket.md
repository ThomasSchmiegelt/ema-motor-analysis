# Fachrecherche: Gestaltung von Magnettaschen und Statornuten in Elektroblechpaketen

**Stand:** 28.12.2026 · **Methodik:** 4-Säulen-Bauteilrecherche (Technik, Patente/Stand der Technik, Normen/Grenzwerte, Fertigung/Kosten) · **Gegenstand:** Rotor-Magnettaschen (IPM) und Statornuten in geschichteten Elektroblechpaketen elektrischer Traktions- und Industriemaschinen.

> **Hinweis zur Zahlenherkunft (AGENTS.md):** Zahlenwerte in diesem Dossier sind **Literatur- und Norm-Richtwerte** (Fremdquellen, klar gekennzeichnet) — sie ersetzen niemals eine gerechnete EM-/Struktur-/Thermik-Zahl des Orchestrators, sondern dienen als Auslegungsleitfaden und Prüfraster.

---

## 1. Säule 1 — Technik & konstruktive Gestaltung

### 1.1 Magnettaschen im IPM-Rotorblechpaket

In permanentmagneterregten Synchronmaschinen mit vergrabenen Magneten (**IPM**) bestimmen Magnettaschen, Stege und Flussbarrieren gleichzeitig den magnetischen Hauptfluss, das Reluktanzmoment ($L_q > L_d$), das Rastmoment und die mechanische Berstsicherheit bei Höchstdrehzahl.

#### a) Stegbreiten (Außensteg $a_{\text{außen}}$ & Mittelsteg $a_{\text{mitte}}$)
- **Grundkonflikt:** Ein dünner Eisensteg sättigt magnetisch früh ($\approx 2{,}0\text{–}2{,}2\text{ T}$) und minimiert den magnetischen Kurzschluss (Streufluss um die Magnetenden). Gleichzeitig trägt exakt dieser Steg die radiale Fliehkraft des Magneten und der darüber liegenden Polschuh-Eisenmasse ($F_z \propto m \cdot r \cdot \omega^2$).
- **Richtwerte (Beleg: Fachliteratur / Traktions-IPM):**
  - Außensteg (*outer bridge*): typisch **$0{,}8\text{–}2{,}0\text{ mm}$** (bei Pkw-Traktionsmotoren 12.000–20.000 1/min oft $1{,}0\text{–}1{,}8\text{ mm}$ in hochfestem Elektroblech).
  - Mittelsteg (*center post* bei V-/Doppel-V-/Delta-Anordnung): typisch **$1{,}0\text{–}2{,}5\text{ mm}$** — entlastet den Außensteg erheblich, da er radiale Zugkräfte direkt ins Rotorjoch ableitet, verursacht aber zusätzlichen inneren Streufluss.
  - Unterhalb von **$0{,}5\text{–}0{,}8\text{ mm}$** stoßen Stanzwerkzeuge an Verschleiß-, Grat- und Mikrorissgrenzen; zudem dominiert die Schnittkantenschädigung den gesamten Querschnitt.

#### b) Verrundungsradien ($r$) & Kerbwirkung ($K_t$)
- Scharfe Taschenecken erzeugen extreme lokale von-Mises-Spannungsspitzen unter Fliehkraft.
- Die maximale Stegspannung skaliert direkt über das Verhältnis aus Stegbreite $a$ zu Kerbradius $r$ ($a/r$):
  - **Mindestradius fertigungstechnisch (Stanzen):** $r \ge 0{,}5\cdot t_{\text{Blech}}$, praxisüblich **$r \ge 0{,}5\text{–}1{,}5\text{ mm}$**.
  - **Festigkeitsoptimal:** $r / a \approx 0{,}5\text{–}1{,}0$ bzw. elliptisch/konturiert geformte Flussbarrieren-Enden statt gerader Rechteckecken, um die Spannung gleichmäßig über den Steg zu verteilen.
  - **Geometrischer Zielkonflikt:** Ein großer Eckradius schneidet tiefer ins aktive Eisen bzw. kollidiert mit den rechteckigen Magnetkanten — daher werden **Lufttaschen (*air pockets*)** seitlich über die Magnetenden hinaus verlängert und dort großzügig verrundet, während der Magnet selbst an planen Auflageflächen anliegt.

#### c) Flussbarrieren & Lufttaschen (*flux barriers / air pockets*)
- **Funktion:** Sperren den Querfluss ($q$-Achse), erhöhen die Schenkligkeit ($\xi = L_q/L_d$) für Reluktanzmoment und entkoppeln die Magnetkanten magnetisch vom gesättigten Steg.
- **Gestaltung:** Mehrstufige Anordnungen (Doppel-V, Delta, U-Form) erhöhen die Feldschwächfähigkeit und senken Drehmomentwelligkeit, erzeugen aber zusätzliche schmale Zwischenstege, die gekoppelt (EM + Struktur-FEM) ausgelegt werden müssen.

#### d) Fügespalt, Toleranzen, CTE & Magnetfixierung
- **Toleranz- und CTE-Problem:** Gesintertes NdFeB ist spröde ($\alpha_{\text{CTE}} \approx 4\text{–}9\cdot 10^{-6}/\text{K}$), Elektroblech dehnt sich stärker ($\alpha_{\text{CTE}} \approx 11\cdot 10^{-6}/\text{K}$). Über $-40\text{ °C}$ bis $+180\text{ °C}$ entstehen hohe thermische Schubspannungen; zu großes Spiel führt zu Klappern (NVH) und Kantenabplatzungen, zu enges Spiel zu Bruch beim Fügen.
- **Typischer Füge-/Klebespalt:** **$0{,}05\text{–}0{,}20\text{ mm}$ je Seite** (typ. $0{,}1\text{–}0{,}15\text{ mm}$ umlaufend bzw. $0{,}2\text{–}0{,}4\text{ mm}$ Taschenübermaß gesamt).
- **Fixierungskonzepte:**
  1. **Stanz-Federlaschen (*spring tabs*)** in definierten Einzelblechen zentrieren den Magneten elastisch vor der Endfixierung — immer kombiniert mit **Entlastungsaussparungen (*stress-relief cutouts*)** am Laschenfuß gegen Ermüdungsrisse.
  2. **Vakuum-/Harzverguss (*epoxy potting*)** mit keramisch gefülltem Epoxidharz ($\lambda > 0{,}3\text{ W/(m}\cdot\text{K)}$) dämpft Schwingungen, verteilt Punktlasten flächig und leitet Wirbelstromwärme aus dem Magneten ins Rotorblech ab.
  3. **Axiale Magnetsegmentierung & Stufenschrägung (*step skewing*):** Reduziert Wirbelstromverluste in den Magneten (insbesondere bei offenen Statornuten/Hairpin) und dämpft Rastmoment und Geräusche.

---

### 1.2 Statornuten im Statorblechpaket

Die Statornut bestimmt Kupferfüllfaktor, Wickelverfahren, Streuinduktivität, Rastmoment (*cogging torque*), Eisenverluste und elektrische Isolationssicherheit.

#### a) Nutform: Hairpin (Flachdraht) vs. Runddraht

| Merkmal | Runddraht-Wicklung | Hairpin-Wicklung (Rechteckstäbe) |
|---|---|---|
| **Nutform** | Trapezförmige Nut / paralleler Zahn (gleichmäßige Zahnflussdichte) | **Parallelflankige Nut** (erforderlich für starre Rechteckleiter) |
| **Nutöffnung** | **Halbgeschlossen** (ausgeprägte Zahnlippen) | **Offen oder minimal halbgeschlossen** (radiales/axiales Einfügen) |
| **Typ. Kupferfüllfaktor $k_{\text{cu}}$** | **35–45 %** (Kreispackung + Isolation) | **60–75 %+** |
| **DC-Widerstand & Thermik** | Höherer $R_{\text{dc}}$, Lufttaschen behindern Wärmeabfuhr | Niedriger $R_{\text{dc}}$, flächiger Kontakt zur Nutauskleidung |
| **AC-Verluste (Skin/Proximity)** | Gering durch dünne Einzeldrähte | **Kritisch bei hohen Drehzahlen** → 4–8 Lagen + Transposition nötig |
| **Rastmoment / Oberwellen** | Gering durch kleine Nutschlitzöffnung $b_0$ | Erhöht bei offener Nut → Gegenmaßnahmen erforderlich |

#### b) Nutschlitzöffnung ($b_0$), Zahnlippe ($h_0, h_1$) & Nutgrundradius
- **Nutschlitzöffnung $b_0$:**
  - Kleines Verhältnis $b_0/\delta$ (Luftspalt $\delta$) reduziert Carter-Faktor, Rastmoment und Rotor-Oberwellenverluste (Wirbelströme in Magneten).
  - Zu kleines $b_0$ erhöht die Nutquerstreuung (Streuinduktivität) und erschwert das Einziehen.
  - Richtwerte: bei Runddraht typisch $b_0 \approx 1{,}5\text{–}3{,}0\text{ mm}$ ($\approx 2\text{–}4\cdot \delta$); bei Hairpin konstruktiv durch Stabbreite/Fügeverfahren vorgegeben.
- **Zahnlippenhöhe $h_0$ & Schräge $h_1$:** Typisch $h_0 \approx 0{,}5\text{–}1{,}5\text{ mm}$ (ausreichende mechanische Festigkeit gegen magnetische Zugkräfte und Stanzbarkeit ohne zu starke lokale Zahnlippensättigung).
- **Gegenmaßnahmen bei offenen Hairpin-Nuten:**
  - **Magnetische Nutkeile (SMC / Eisenpulver-Verbundwerkstoff):** schließen die Nut magnetisch nach dem Fügen.
  - **Geformte/gekerbte Zahnlippen (*notched tooth tips*)** oder **Stator-/Rotorschrägung** um eine Nutteilung.
- **Nutgrundradius & Zahn-/Jochsättigung:**
  - Nutgrundradien typisch **$r_{\text{Nut}} \ge 0{,}5\text{–}1{,}5\text{ mm}$** (schont Isolationspapier und Stanzstempel).
  - Auslegungsrichtwerte Flussdichte: Zahn $B_{\text{Zahn}} \approx 1{,}5\text{–}1{,}8\text{ T}$, Joch $B_{\text{Joch}} \approx 1{,}2\text{–}1{,}5\text{ T}$ (stark werkstoffabhängig).

#### c) Nutisolation & Hochvolt-Koordination (400 V / 800 V SiC)
- **Nutauskleidung (*slot liner*):** Nomex/Aramid, NMN oder Polyimid/Kapton in Dicken von typ. **$0{,}18\text{–}0{,}35\text{ mm}$** (doppellagig oder verstärkt bei 800 V).
- **Phasentrennung & Nutausgang:** Bei SiC-Umrichtern erzeugen hohe Spannungssteilheiten ($dV/dt$) Teilentladungen; die Nutauskleidung muss am Paketende definiert überstehen (typ. **$2\text{–}5\text{ mm}$** Kriechstrecken-Überstand) und Phasen sind durch Isolierstege zu trennen.

---

## 2. Säule 2 — Patente & Stand der Technik

- **Toyota (IPM-Barrieren):** Pionier mehrlagiger V-/U-/Doppel-V-Magnettaschen mit optimierten Innen- und Außenstegen zur Maximierung des Reluktanzmoments und gleichmäßiger Harzverteilung.
- **Bosch & ZF (Serien-Fixierung & Hairpin):** Umfangreiche Schutzrechtsfamilien zu eingestanzten Federlaschen (*spring tabs*), zugehörigen Entlastungstaschen (*stress-relief cutouts*), Mehrpunkt-Harzvergusskanälen im Blechpaket sowie automatisiertem Hairpin-Fügen/Schweißen.
- **Tesla (High-Speed-Rotor):** Konventionelle IPM-Stegarchitektur (Model 3) vs. **CFK-Umwicklungsbandage** (Model S Plaid), die bei extremen Umfangsgeschwindigkeiten (> 20.000 1/min) die tragenden Eisenstege ersetzt und damit Streufluss minimiert.
- **Statornut-Optimierung:** Magnetische Nutkeile (SMC), asymmetrische Zahnlippen, integrierte Nut-Kühlkanäle (direkte Ölkühlung im Nutgrund oder zwischen Hairpin-Lagen) sowie kontinuierliche Wellenwicklungen (*continuous hairpin / wave winding*) zur Reduktion von Schweißstellen und Wickelkopfhöhe.

---

## 3. Säule 3 — Normen, Gesetze & Grenzwerte

| Norm / Standard | Geltungsbereich | Konkrete Relevanz für Magnettaschen & Nuten |
|---|---|---|
| **IEC 60404-8-4** | Kaltgewalztes nichtkornorientiertes Elektroblech (NO20, NO27, NO30, M270-35A) | Blechdicken (0,20–0,35 mm), spezifische Kernverluste, Polarisation, Dicken-/Ebenheitstoleranzen |
| **IEC 60085** | Thermische Bewertung von Isoliersystemen | Wärmeklassen: **F = 155 °C**, **H = 180 °C** (maßgeblich für Nutpapier, Lackdraht, Vergussharz) |
| **IEC 60664-1** | Isolationskoordination für Niederspannungssysteme | Verbindliche **Luft- und Kriechstrecken**, Feststoffisolation, Teilentladungsschutz bei 400 V / 800 V SiC |
| **ISO 2768 / Stanznormen** | Allgemeintoleranzen & Blechstanzteile | Maßhaltigkeit von Magnettaschen, Nutbreite und Zahngeometrie im gestapelten Paket |
| **Mechanische Auslegung** | Berst- / Überdrehzahlsicherheit (Praxisstandard) | Statischer Sicherheitsfaktor **$SF \ge 1{,}2\text{–}1{,}5$** gegen $R_{p0,2}$ bei Überdrehzahl ($\ge 1{,}2\cdot n_{\max}$) |

---

## 4. Säule 4 — Fertigung, Paketieren & Kosten

### 4.1 Trennverfahren: Stanzen vs. Laserschneiden (Schnittkantenschädigung)
- **Stanzen (Folgeverbundwerkzeug):** Wirtschaftlich ab mittlerer/großer Stückzahl (hohe Werkzeugkosten, minimale Stückzeit). Mechanische Scherung erzeugt plastische Verformung und Eigenspannungen in einer Randzone von **$0{,}5\text{–}2\text{ mm}$** → Permeabilität sinkt, Hystereseverluste steigen.
- **Laserschneiden:** Keine Werkzeugkosten, ideal für Prototypen und Geometrie-Iterationen. Die thermische Wärmeeinflusszone (WEZ) schädigt Kornstruktur und Isolationsbeschichtung an der Kante und kann Zwischenblech-Kurzschlüsse (höhere Wirbelstromverluste) erzeugen.
- **Konstruktive Konsequenz:** Bei schmalen Zähnen (< 4 mm) und dünnen Magnetstegen (< 1,5 mm) macht die degradierte Randzone einen großen Teil des Querschnitts aus — in der Detailauslegung über einen Schnittkanten-Verlustfaktor berücksichtigen; Spannungsarmglühen (SRA) verbessert die Magnetik, birgt aber Verzugs- und Kostenrisiken.

### 4.2 Paketierverfahren: Stanzpaketieren vs. Backlack vs. Schweißen

| Verfahren | Mechanismus | Vorteile | Nachteile / Konstruktionsregel |
|---|---|---|---|
| **Stanzpaketieren (*Interlocking*)** | Durchsetzfügen / Prägungen in jedem Blech | Günstig, schnell, klebstofffrei, gut für Großserie | Lokale Verformung & Kurzschlusspunkte → **niemals in schmale Magnetstege oder hochgesättigte Zähne legen** |
| **Backlack (vollflächig verklebt)** | Thermisch/unter Druck ausgehärteter Backlack | Minimale magnetische Schädigung, beste Dämpfung & Wärmeleitung, ideal für High-Speed-IPM | Höhere Material-/Ofenkosten, kaum nacharbeitbar |
| **Laserschweißen** | Axiale Schweißnähte am Umfang/Innenrand | Hohe Paketfestigkeit | Schweißnaht erzeugt Wirbelstrombrücken → **nur in magnetisch neutralen Zonen** (Stator-Außenrücken / nahe Rotorbohrung) |

### 4.3 Stückzahl-Einordnung *(Annahme / Richtwerte)*
- **Prototypen (1–50 Stk.):** Laserschneiden + Backlack oder geklebtes Paket; manuelle Harzfixierung der Magnete; offene Nuten ggf. mit Hand-Nutkeilen.
- **Kleinserie (500–5.000 Stk./a):** Laser oder modulares Stanzwerkzeug; Backlack für Hochdrehzahl-Rotoren; halbautomatischer Harzverguss.
- **Großserie (> 50.000 Stk./a):** Folgeverbund-Schnellläuferstanzen (NO20/NO27); Stanzpaketieren (in unkritischen Zonen) oder Inline-Backlack; integrierte Stanz-Federlaschen + automatisierter Vakuum-Epoxidverguss; vollautomatisierte Hairpin-Linie.

---

## 5. Soll-Ist-Abgleich mit `cae_orchestrator`

| Thema | Ist-Stand im `cae_orchestrator` | Befund / Empfehlung für Detailstufe |
|---|---|---|
| **Außen-/Innensteg** | `ema_topology.py` (`BRIDGE_MM = 1.3 mm`, `pocketMode="wand"`), Layouttor in `ema_rotorcheck.py`, Struktur-FEM (`ccx`/`z88`) | Gute Erstauslegungsbasis; bei Drehzahlen > 12.000 1/min Stege zwingend per Struktur-FEM (nicht nur Ringformel) prüfen und unter 1,0 mm Fertigungs-/Schnittkantengrenze beachten. |
| **Taschenecken / Kerbradius** | `ema_freecad.py` schneidet aktuell scharfkantige Rechtecktaschen (`tol = 0.4 mm`); `ema_rotorcheck.py` nutzt pauschalen Kerbfaktor `KT_POCKET` | Für Detail-CAD/FEM Eckverrundungen $r \ge 0{,}5\text{–}1{,}5\text{ mm}$ ($r/a \approx 0{,}5\text{–}1{,}0$) und seitliche Lufttaschen ansetzen, um Kerbspannungen realistisch abzubilden. |
| **Statornut & Wicklung** | `ema_wicklung.py` rechnet parallelflankige Nuten (`slotWidthRatio`, `ISOLIERUNG_M = 0.8 mm`, `NUTGRUND_M = 2.0 mm`, Hairpin vs. Runddraht inkl. `passt`-Prüfung) | `Nutschlitz b0 / Zahnlippe h0`, Nutgrundradien, Hairpin-AC-Verluste (Skin/Proximity) und Spannungsebenen-abhängige IEC-60664-1-Kriechstrecken sind explizit noch nicht modelliert — in Expertenbewertung und Detailkonstruktion gesondert prüfen! |
| **Magnetfixierung & Paketierung** | Nicht im 2D/3D-Basismodell abgebildet (`magGapMm` als Spalt) | Bei 400 V / 800 V Traktionsmotoren Federlaschen + Entlastungsnuten + wärmeleitfähiges Epoxidharz ($\lambda > 0{,}3\text{ W/(m}\cdot\text{K)}$) sowie Backlack (statt Stanzpaketieren im Steg) vorsehen. |
| **Schnittkantenschädigung** | Standard-Blechdaten (`ema_materials`), kein Randzonen-Abminderungsfaktor | Bei schmalen Zähnen (< 4 mm) oder gelaserten Prototypen ~10–25 % höhere reale Eisenverluste einplanen. |

---

## 6. Quellenverzeichnis

1. **IPM-Magnettaschen, Stege, Kerbradien & Flussbarrieren:** MDPI / Hanyang Univ. / ResearchGate / Patsnap — gekoppelte EM-Struktur-Optimierung von Bridge-Thickness-Ratio (BTR), Corner-Radius-Ratio (CRR), $a/r$-Kerbspannung und Flussbarrieren in Elektroblech-Rotoren.
2. **Statornutgeometrie, Hairpin vs. Runddraht & Rastmoment:** RWTH Aachen / Mondragon Univ. / Frontiers / ResearchGate — Vergleich halbgeschlossene vs. offene Nut, Nutschlitzöffnung $b_0$, Zahnlippenhöhe $h_0$, magnetische Nutkeile (SMC), Füllfaktoren (35–45 % vs. 60–75 %) und Hairpin-AC-Verluste.
3. **Normen:** IEC 60404-8-4 (NO20/NO27 Elektroblech), IEC 60085 (Wärmeklassen), IEC 60664-1 (Isolationskoordination, Luft-/Kriechstrecken bei 400 V / 800 V SiC-Umrichtern).
4. **Fertigung, Paketierung & Magnetfixierung:** DiVA / ResearchGate / Politecnico di Torino / Google Patents (Bosch, ZF, Toyota, Tesla) — Stanzen vs. Laserschneiden (Schnittkantenschädigung), Backlack vs. Stanzpaketieren (*interlocking*), Stanz-Federlaschen (*spring tabs*), Entlastungsaussparungen (*stress-relief cutouts*) und wärmeleitfähiger Epoxidverguss.
