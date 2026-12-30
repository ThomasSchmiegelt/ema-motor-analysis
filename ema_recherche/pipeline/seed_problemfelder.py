#!/usr/bin/env python3
"""Erzeugt 20 domänenspezifische E-Maschinen-Problemfelder (PROB:PF01–PROB:PF20)
in wissensgraph.sqlite, verknüpft sie automatisch mit Schwerpunkten sowie allen passenden
Artikeln und Patenten (für die Analyse-Tabelle 'Forschung vs. Patent-Resultate') und
schreibt konzepte/problemfelder.md für den Reiter 'Innovation & Engpässe'.
"""
import json
import os
import re
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WG_DB = os.path.join(ROOT, "wissensgraph.sqlite")
ART_DB = os.path.join(ROOT, "artikel.sqlite")
KONZ_DIR = os.path.join(ROOT, "konzepte")

PROBLEMFELDER = [
    ("PF01", "Wickelkopf-Hotspots & A-/B-Seiten-Kühlung",
     "Wickelkopf-Hotspots & asymmetrische A-/B-Seiten-Kühlung (U-Kronen vs. Schweißseite)",
     "S11", ["S10"],
     "Die Wickelköpfe tragen den höchsten thermischen Hotspot im Stator. Geschlossene U-Kronen (A-Seite am Getriebe) und verdrillte Schweiß-/Anschlussenden (B-Seite zur LE) erfordern unterschiedliche Öl-Benetzung; Schwerkraft-Tropfen lassen die Unterseite oft ungekühlt.",
     "Getrennt optimierte Mehr-Düsen-Spritzölringe (A-/B-Seite), gezieltes Jet-Impingement, Wärmeleitverguss (Potting) oder eingebettete Heat-Pipes.",
     ["end winding", "end-winding", "wickelkopf", "spray cooling", "spritzöl", "jet impingement", "nozzle", "düsenring", "potting", "drip"]),

    ("PF02", "Magnet-Überhitzung & Rotor-Wärmeabfuhr",
     "Magnet-Überhitzung & schwierige Wärmeabfuhr aus dem rotierenden V-IPM-Rotor",
     "S11", ["S08", "S12"],
     "Im Rotor entstehen Wirbelstromverluste in den NdFeB-Magneten bei gleichzeitig schlechter thermischer Anbindung über den isolierenden Luftspalt. Zu heiße Magnete (>120–150 °C) erzwingen teure Dy/Tb-Güten oder führen zu Entmagnetisierung.",
     "Hohlwelle mit stationärer Öl-Lanze, axiale Sub-Magnet-Kühlkanäle (z. B. 10 mm direkt unter den V-Taschen), Endscheiben-Fliehkraftdüsen und axiale Magnetsegmentierung.",
     ["magnet temperature", "rotor cooling", "hollow shaft", "hohlwelle", "cooling lance", "öl-lanze", "sub-magnet", "magnet cooling", "rotorkühlung"]),

    ("PF03", "Luftspalt-Planschverluste (>16k rpm)",
     "Luftspalt-Planschverluste & Taylor-Couette-Reibung bei 16.000–20.000 1/min",
     "S11", ["S12"],
     "Gelangt Kühlöl in den 1,2–2,0 mm engen Luftspalt, steigen Schlepp- und Planschverluste mit ~n^2,8..3 massiv an (kW-Bereich bei 20.000 1/min) und fressen den Wirkungsgradvorteil der Ölkühlung auf.",
     "Konsequenter Trockensumpf mit großen Ablaufkanälen, nichtleitendes GFK/PEEK-Luftspalt-Spaltrohr (Sleeve) oder fein dosierter Ölnebel (Taylor-Couette-Optimierung).",
     ["taylor-couette", "windage", "churning", "planschverlust", "airgap flow", "luftspaltströmung", "dry sump", "trockensumpf", "oil mist", "ölnebel", "spaltrohr", "sleeve"]),

    ("PF04", "In-Slot- & Statorjoch-Ölkanäle (-30 °C)",
     "Direkte Nut- & Statorjoch-Ölkanäle: Dichtheit, Druckverlust & Kaltstart (-30 °C)",
     "S11", ["S17", "S18"],
     "Enge In-Slot-Kanäle und gestanzte Back-Iron-Ölkanäle im Blechpaket bieten kürzeste Wärmepfade, aber bei -30 °C steigt die Ölviskosität um Faktor 50–200× (laminarer Druckverlust explodiert); zudem müssen Blechfugen & Nutverschlüsse dauerhaft öldicht bleiben.",
     "Bypass-Ventil & druckbegrenzte E-Ölpumpe, Backlack-Paketierung, O-Ring-Endplatten-Manifolds und gezielte Kanal-Querschnittsoptimierung nach Darcy-Weisbach.",
     ["in-slot", "direct slot", "nutkühlung", "back iron", "statorjoch", "pressure drop", "druckverlust", "flow rate", "volumenstrom", "microchannel", "viscosity", "viskosität"]),

    ("PF05", "Ölverträglichkeit, Cu-Korrosion & PDIV",
     "Materialverträglichkeit im Direktöl: Kupfer-Sulfidkorrosion, Lack & 800-V-PDIV",
     "S11", ["S10", "S14", "S19"],
     "In gemeinsamen Motor-Getriebe-Ölkreisen greifen schwefel-/phosphorhaltige Getriebe-EP-Additive Kupferlackdraht (PAI/PEEK) und Schweißstellen an (Cu2S-Kriechströme); Gasblasen/Ölschaum senken die Teilentladungs-Einsetzspannung (PDIV) bei 800-V-SiC.",
     "Spezielle Low-Viscosity-E-Axle-Fluide oder synthetische Ester mit Kupfer-Passivatoren, Entgasungs-/Schaumarm-Design und geprüfte 800-V-Isolationssysteme (IEC 60085).",
     ["dielectric", "atf", "transmission fluid", "corrosion", "korrosion", "partial discharge", "teilentladung", "pdiv", "enamel", "insulation", "isolation", "ester"]),

    ("PF06", "Potting-Risse & Zweiphasen-/PFAS-Grenzen",
     "Thermoschock-Risse bei Wärmeleitverguss (Potting) & Hürden der Zweiphasenkühlung",
     "S11", ["S15"],
     "Fester Wärmeleitverguss (lambda 1,5–3,5 W/(m·K)) erzeugt durch CTE-Differenzen zu Kupfer und Blechpaket Risse bei -40..+150 °C Zyklen; Zweiphasen-Dielektrika (HFE) erfordern hermetische Druckkreise und stehen unter EU-PFAS-Regulierung.",
     "Flexibilisierte Silikon-/Elastomer-Pottings, hybride Spritzöl-/Mantelkonzepte oder PFAS-freie Dielektrika & Heat-Pipes.",
     ["potting", "wärmeleitverguss", "two-phase", "zweiphasen", "evaporative", "verdampfung", "heat pipe", "phase change", "pcm", "impregnation", "tränkharz"]),

    ("PF07", "Irreversible Entmagnetisierung (Hitze/Kälte)",
     "Irreversible Entmagnetisierung von NdFeB (Hitze) und Ferrit (-40 °C Kaltstart)",
     "S08", ["S11", "S18"],
     "Im dreipoligen Kurzschluss (ASC) oder bei Übertemperatur drückt das Ankergegenfeld den Magnetarbeitspunkt unter den Kniepunkt von Hcj(T) — bei NdFeB bei hohen Temperaturen, bei Ferrit umgekehrt bei -40 °C Kaltstart.",
     "Physikalische Hcj(T)- & -40-°C-Kältetest-Prüfung, aktive Rotorkühlung (<100 °C), ausreichend dicke Magnete (V-IPM-Schutz) und geeignete Güten (z. B. N42SH).",
     ["demagnetization", "entmagnetisierung", "coercivity", "hcj", "ndfeb", "ferrite", "ferrit", "short circuit", "kurzschluss", "saint langma"]),

    ("PF08", "Seltene-Erden-Abhängigkeit (Dy/Tb)",
     "Rohstoff-, Kosten- & Lieferkettenrisiko bei Schweren Seltenen Erden (Dy/Tb)",
     "S31", ["S08", "S02", "S05"],
     "Hochtemperatur-NdFeB-Güten (EH/AH) benötigen teures Dysprosium/Terbium aus hochkonzentrierten Lieferketten; geopolitische Exportkontrollen und Preisvolatilität gefährden Serienkosten.",
     "T_mag < 100 °C durch aktive Kühlung (ermöglicht N42SH statt EH/AH), Korngrenzendiffusion (GBD), magnetfreie Alternativen (EESM, ASM, SynRM) und Magnet-Recycling.",
     ["rare earth", "seltene erden", "dysprosium", "terbium", "magnet-free", "supply chain", "lieferkette", "recycling", "eesm", "synrm"]),

    ("PF09", "Zahnsättigung, Stanzkanten & HF-Eisenverluste",
     "Statorzahn-Sättigung, Stanzkanten-Degradation & Hochfrequenz-Eisenverluste",
     "S17", ["S09", "S18"],
     "Bei 20.000 1/min und 14 Polen steigt die Grundfrequenz auf >2,3 kHz plus PWM-Trägerfrequenz: dicke Bleche (0,35–0,65 mm) erzeugen massive Wirbelstromverluste; Stanzen und Schweißen verschlechtern die Permeabilität an den Schnittkanten.",
     "Dünnes Elektroblech (NO20 / 0,20 mm oder NO27), Backlack-Verklebung statt Schweißnähten/Stanzpaketieren und gezielte Zahn-/Joch-Dimensionierung (<1,75 T).",
     ["iron loss", "eisenverlust", "core loss", "bertotti", "steinmetz", "no20", "lamination", "blechpaket", "punching", "stanzkante", "bonding varnish", "backlack", "saturation", "sättigung"]),

    ("PF10", "Hairpin-AC-Verluste & Nutschlitz-Design",
     "Hairpin-AC-Zusatzverluste (Skin-/Proximity-Effekt) & halbgeschlossene Nutgeometrie",
     "S10", ["S17"],
     "Massive Rechteck-Hairpin-Leiter nahe am Nutschlitz erfahren bei hohen Frequenzen starkes Streufeld -> Stromverdrängung (AC/DC-Faktor >2–4 in der obersten Lage) und lokale Überhitzung am Zahnlippen-Übergang.",
     "6–8 dünnere Hairpin-Lagen, optimierte Zahnlippen-/Nutschlitzöffnung (b0), Verdrillung/Transposition über parallele Zweige und Nomex-Liner mit Kühlkanal.",
     ["hairpin", "ac loss", "skin effect", "proximity", "slot opening", "nutschlitz", "tooth tip", "zahnlippe", "winding", "wicklung", "slot liner"]),

    ("PF11", "Rastmoment, Momentwelligkeit & NVH-Pfeifen",
     "Rastmoment, Drehmomentwelligkeit & tonales Hochfrequenz-NVH im Fahrzeug",
     "S13", ["S17"],
     "Scharfe Nutöffnungen, steile Polübergänge und PWM-Stromoberschwingungen regen Radialkraftwellen im Stator an, die im E-Fahrzeug ohne Verbrenner-Maskierung als störendes Pfeifen hörbar sind.",
     "4- bis 6-stufige Rotor-Stufenschrägung (Step Skew), Poloberflächen-Konturierung, optimierte Pol-/Nutzahl-Kombinationen (z. B. 14p/42Q) und aktive Oberschwingungs-Regelung (MTPA/FW).",
     ["nvh", "acoustic", "noise", "cogging", "rastmoment", "torque ripple", "drehmomentwelligkeit", "skew", "schrägung", "mtpa", "vector control"]),

    ("PF12", "Rotor-Fliehkraftstege & Berstdrehzahl (20k+)",
     "Fliehkraft-Spannungskonzentration an Magnettaschen-Stegen bei 20.000+ 1/min",
     "S12", ["S17", "S09"],
     "Magnetisch dünne Außen- und Mittelstege (1,0–1,5 mm) zur Streufluss-Begrenzung stehen im direkten Zielkonflikt zur mechanischen Fliehkraftfestigkeit (v_u ≈ 195 m/s am Rotorumfang, Berstdrehzahl-Nachweis!).",
     "Hochfester Rotorstahl (42CrMo4 / hochfestes Elektroblech), verrundete Taschenradien (Obround/Kontur-Barrieren), struktur-FEM-geprüfte Stege (SF >= 1,5) oder CFK-Rotorbandage.",
     ["centrifugal", "fliehkraft", "bridge", "steg", "von mises", "rotor stress", "burst", "berstdrehzahl", "sleeve", "bandage", "pocket", "magnettasche"]),

    ("PF13", "Pressverband-Lösedrehzahl an Hohlwelle",
     "Querpressverband-Lösedrehzahl zwischen dünnwandiger Kühl-Hohlwelle & Rotorpaket",
     "S12", ["S11"],
     "Bei hoher Drehzahl weitet sich der Rotor-Innendurchmesser stärker auf als die Hohlwelle (in 20261230_113128: Lösedrehzahl ~15.097 1/min < 20.000 1/min!) -> Verlust des Reibschlusses und Unwuchtgefahr.",
     "Formschlüssige Mitnahme (Passfeder/Steckverzahnung/Polygonprofil), höheres Fügeübermaß mit Warmfügen oder abgestufte Wandstärke der Hohlwelle.",
     ["press fit", "interference fit", "pressverband", "lösedrehzahl", "hollow shaft", "hohlwelle", "shaft", "welle", "spline"]),

    ("PF14", "Wälzlager-Drehzahlgrenze (v_u > 60 m/s)",
     "Wälzlager-Drehzahlgrenze, Käfigfestigkeit & Schmierfilm bei 20.000 1/min",
     "S19", ["S12"],
     "Bei d = 60 mm Wellendurchmesser und 20.000 1/min liegen n·d_m = 1,5 Mio. mm/min und v_u = 62,8 m/s weit über Standard-Rillenkugellagern (SKF 6012/6212: n_lim 7.000–9.500 1/min).",
     "Abgesetzter Lagersitz (d = 35–40 mm), Si3N4-Keramik-Hybridlager (geringere Fliehkraft der Kugeln), geführter Messing-/PEEK-Käfig und gezielte Öleinspritzschmierung.",
     ["rolling bearing", "wälzlager", "hybrid bearing", "hybridlager", "si3n4", "ceramic", "skf", "iso 15", "cage", "käfig", "high-speed bearing"]),

    ("PF15", "EDM-Lagerströme & Hochdrehzahl-Dichtungen",
     "Inverter-induzierte EDM-Lagerströme & Wellendichtring-Verschleiß (>15 m/s)",
     "S19", ["S14", "S11"],
     "Steile 800-V-SiC-Schaltflanken koppeln Gleichtaktspannungen kapazitiv auf den Rotor -> Funkenerosion (Riffelbildung) im Lager. Gleichzeitig überhitzen Standard-FKM-Wellendichtringe (DIN 3760) oberhalb ~15–20 m/s Umfangsgeschwindigkeit.",
     "Si3N4-Hybridlager (elektrisch isolierend), Kohlefaser-Wellenerdungsring und reibungsarme PTFE-/PSW-Dichtlippen oder berührungslose Labyrinthdichtungen.",
     ["bearing current", "lagerstrom", "edm", "grounding", "wellenerdung", "shaft seal", "wellendichtring", "din 3760", "ptfe", "rwdr", "seal"]),

    ("PF16", "Planetengetriebe-Integration & NVH (20k rpm)",
     "Eintrittsdrehzahl 20.000 1/min, Lastaufteilung & Akustik im Planetengetriebe",
     "S14", ["S12", "S13"],
     "Koaxiale Planetengetriebe (z. B. i = 5,0, 1.923 Nm Abtrieb) unterliegen bei 20.000 1/min hohen Zahneingriffsfrequenzen, Fliehkräften auf den Planetenlagern und ungleichmäßiger Lastverteilung über die 3 Planeten.",
     "Einsatzgehärteter, fein geschliffener 16MnCr5-Stahl, Schrägverzahnung mit Profilkorrektur, schwimmendes Sonnenrad zur Lastaufteilung und gezielte Spritzölschmierung.",
     ["gearbox", "getriebe", "planetary", "planetengetriebe", "helical gear", "schrägverzahnung", "e-axle", "e-achse", "16mncr5", "transmission"]),

    ("PF17", "800-V-SiC-Isolation, IEC 60664-1 & du/dt",
     "800-V-SiC-Isolationskoordination (HV/LV), Frässchlitze & du/dt-Spannungsspitzen",
     "S14", ["S10", "S15"],
     "Bei 800 V DC-Link verlangen Luft-/Kriechstrecken nach IEC 60664-1 mindestens ~8–9 mm verstärkte Isolation auf der Leiterplatte; schnelle SiC-Flanken (>30 kV/µs) erzeugen Wanderwellen-Überspannungen an den ersten Hairpin-Windungen.",
     "Gefräste HV/LV-Isolationsschlitze (9 mm), isolierte Gate-Treiber (UCC21750 / 5,7 kV), definierter Gate-Widerstand (du/dt-Begrenzung) und geprüfte 800-V-Nutisolation.",
     ["800v", "800 v", "sic", "mosfet", "inverter", "umrichter", "iec 60664", "creepage", "kriechstrecke", "gate driver", "du/dt", "busbar"]),

    ("PF18", "Inverter-EMV, Streuinduktivität & Thermokopplung",
     "Kommutierungs-Streuinduktivität, EMV-Störungen & thermische Kopplung LE ↔ Motor",
     "S14", ["S11", "S15"],
     "Hohe Schaltströme (400–800 A) auf der B6-Brücke verursachen bei zu langer Zwischenkreis-Anbindung Spannungsspitzen und EMV-Emissionen; bei direkt aufgesetztem Inverter droht zudem Wärmeeintrag vom heißen Stator in die SiC-Platine.",
     "Niederinduktive DC-Link-MKP-Anbindung, kurze B-seitige Flachkupfer-Busbars direkt zur Hairpin-Schweißseite und thermisch entkoppelte Inverter-Coldplate im Wasser-Glykol-Vorlauf.",
     ["emc", "emv", "stray inductance", "streuinduktivität", "dc-link", "coldplate", "busbar", "thermal management", "heat exchanger", "wärmetauscher"]),

    ("PF19", "LPTN- & Verlust-Modellfehler (Anisotropie/Proxys)",
     "Modellfehler in LPTN-Netzwerken, Kontaktwiderständen & empirischen Verlust-Proxys",
     "S18", ["S11", "S16"],
     "Grobe empirische Proxy-Formeln (vgl. E-103: f_el^3-Explosion bei P_Mag_eddy -> 2.005 °C!) sowie ungenaue Pressfugen- und Blechpaket-Anisotropie-Parameter (lambda_rad 24 vs. lambda_ax 1,5 W/(m·K)) verfälschen Temperatur- und Wirkungsgradprognosen.",
     "Physikalische Wirbelstrom-/Skin-Tiefe-Modelle, kalibrierte LPTN-Wärmewiderstände, 3D-FEM/FluidX3D-Stichprobenvalidierung und automatische Plausibilitäts-Grenzen (>350 °C Warnung).",
     ["lptn", "thermal network", "contact resistance", "kontaktwiderstand", "anisotropic", "anisotrop", "nusselt", "heat transfer coefficient", "wärmeübergang", "subdomain", "fem", "surrogate"]),

    ("PF20", "System-Zielkonflikt kW/kg vs. Kosten vs. Dauerleistung",
     "Zielkonflikt Leistungsdichte (kW/kg), Dauerleistung (S1), Wirkungsgrad & Herstellkosten",
     "S07", ["S01", "S11", "S14", "S20"],
     "Spitzenleistung ist kurzzeitig leicht zu erreichen, aber hohe Dauerleistung (S1 @ 20.000 1/min), kompakte Baugröße, geringe Masse und niedrige Serienkosten erfordern gekoppelte Auslegung von EM, Mechanik, Kühlung, Getriebe und Inverter.",
     "Geschlossene mehrdisziplinäre Auslegungsschleifen (EMA-Schleife + VKN), gezieltes Serien-Benchmarking (Tesla, Lucid, Porsche, Audi PPE, BMW, YASA) und Varianten-Datenbank für Surrogate.",
     ["benchmark", "power density", "leistungsdichte", "continuous power", "dauerleistung", "tesla", "lucid", "porsche", "audi", "bmw", "yasa", "cost", "kosten", "optimization", "optimierung"]),

    ("PF21", "Luftfahrt: Paschen-Teilentladung & Fehlertoleranz",
     "Luftfahrt/eVTOL: Teilentladung in Flughöhe (Paschen-Kurve) & Fehlertoleranz bei >10 kW/kg",
     "S23", ["S10", "S14", "S15"],
     "In Reiseflughöhe (<0,2–0,3 bar) sinkt die elektrische Durchschlagfestigkeit der Luft nach dem Paschen-Gesetz drastisch -> hohes Teilentladungs- und Überschlagsrisiko bei 800-V+-Antrieben; gleichzeitig erfordert DO-160/CS-E vollen Weiterbetrieb bei Phasen- oder Inverter-Ausfall.",
     "Mehrsträngige magnetisch/thermisch entkoppelte Wicklungen (Dual-3-/6-/9-Phasen), vakuumdicht vergossene Isolation, Halbach-Array/CoFe-Leichtbau und druckgeprüfte PDIV-Qualifikation.",
     ["aircraft", "evtol", "aerospace", "paschen", "altitude", "fault-tolerant", "fehlertolerant", "halbach", "partial discharge", "electric propulsion"]),

    ("PF22", "Raumfahrt: Vakuum, Outgassing & fehlende Konvektion",
     "Raumfahrt (Space): Outgassing, Strahlung, Trockenschmierung & Kühlung ohne Konvektion",
     "S22", ["S11", "S19"],
     "Im Vakuum fällt jede Luftkühlung weg; konventionelle Isolierlacke, Kleber und Schmierfette gasen aus (Kontamination optischer Sensoren!) und verspröden unter Weltraumstrahlung sowie -150..+125 °C Zyklen.",
     "ECSS-/NASA-qualifizierte Low-Outgassing-Materialien (TML <1 %, CVCM <0,1 %), reine Leitungs-/Strahlungskühlung über Flansch, Trockenschmierung (MoS2) oder vakuumfeste PFPE-Lager.",
     ["spacecraft", "satellite", "reaction wheel", "cmg", "mars rover", "vacuum", "vakuum", "outgassing", "radiation", "space", "mos2"]),

    ("PF23", "Robotik: Haltestrom bei n=0 & Drehmomentdichte",
     "Robotik & Humanoide: Hohe Drehmomentdichte (Nm/kg) & thermisches Halten bei n = 0",
     "S21", ["S06", "S11", "S13"],
     "Roboter- und Cobot-Gelenke halten Lasten dauerhaft bei Drehzahl null -> maximale Kupferverluste ohne kühlende Eigenbewegung; zugleich fordern präzise Greifer/Beine spielfreie Kraftregelung ohne Rastmoment-Ruckeln.",
     "Frameless-Außenläufer-Torquemotoren mit großer Motorkonstante Km, Quasi-Direct-Drive (QDD) mit niedriger Planetenübersetzung, Bruchlochwicklung gegen Rastmoment und thermisch angebundenes Alugehäuse.",
     ["robot", "cobot", "humanoid", "quasi-direct drive", "qdd", "torque motor", "frameless", "actuator", "legged", "servomotor"]),

    ("PF24", "Medizin: 134-°C-Sterilisation, MRT & Blutpumpen",
     "Medizintechnik: Autoklavierbarkeit (134 °C Dampf), MRT-Verträglichkeit & Hämolysefreiheit",
     "S26", ["S15", "S19"],
     "Chirurgie- und Dentalantriebe müssen bis zu 1.000 Dampfsterilisations-Zyklen (134 °C, 3 bar) überstehen; im MRT sind ferromagnetische Werkstoffe verboten; implantierbare Blutpumpen (VAD) dürfen keine mechanischen Lager/Dichtungen im Blutstrom haben.",
     "Hermetisch lasergeschweißte Edelstahl-/Titangehäuse, PEEK-Isolation, nicht-magnetische Piezo-/Ultraschallmotoren für MRT-Robotik und berührungslose Magnetlager (ISO 13485 / IEC 60601).",
     ["medical", "surgical", "dental", "mri", "mrt", "blood pump", "vad", "autoclave", "sterilization", "ultrasonic motor", "magnetic bearing", "piezoelectric"]),

    ("PF25", "Defense/Industrie/Marine: Schock, EMP, IE5 & ATEX",
     "Rüstung, Industrie & Marine: Schock-/EMP-Härtung (MIL-STD), IE5-Dauerbetrieb, ATEX & Druck",
     "S24", ["S25", "S27", "S31"],
     "Raue Industrie-, Marine- und Verteidigungsumgebungen fordern Schockfestigkeit (>30–50 g), EMV/EMP-Schutz, Explosionsschutz (ATEX), 40.000–80.000 h Dauerbetrieb (IE5) oder 600-bar-Unterwasser-Druckkompensation.",
     "Formschlüssige/bandagierte Rotoren (keine reine Magnetklebung), redundante Wicklungssysteme, IE5-SynRM/PMaSynRM, Hybrid-Spindellager (>40k rpm) und ölgefüllte druckkompensierte Gehäuse.",
     ["defense", "military", "mil-std", "naval", "submarine", "industrial", "ie5", "spindle", "wind turbine", "atex", "marine", "pod drive", "azipod", "railway", "underwater"]),
]


def main():
    con_w = sqlite3.connect(WG_DB)
    con_a = sqlite3.connect(ART_DB)

    # Alle Dokumente (Artikel + Patente) für Keyword-Matching laden
    doc_texts = {}
    for kid, typ, label, titel, meta in con_w.execute(
        "SELECT id, typ, label, titel, meta FROM knoten WHERE typ IN ('artikel', 'patent')"
    ).fetchall():
        doc_texts[kid] = f"{label or ''} {titel or ''} {meta or ''}".lower()

    # Volltexte/Abstracts aus artikel.sqlite anreichern
    for doi, titel, abst, txt in con_a.execute("SELECT doi, titel, abstract, text FROM articles").fetchall():
        for pref in ("ART:", "PAT:"):
            kid = pref + str(doi)
            if kid in doc_texts:
                doc_texts[kid] += " " + f"{titel or ''} {abst or ''} {(txt or '')[:2500]}".lower()

    total_edges = 0
    stats = []
    for code, label, titel, main_sp, extra_sps, abstract, loesung, kws in PROBLEMFELDER:
        pid = "PROB:" + code
        meta = json.dumps({
            "code": code,
            "sp": main_sp,
            "extra_sps": extra_sps,
            "abstract": abstract,
            "loesung": loesung,
            "keywords": kws,
        }, ensure_ascii=False)
        con_w.execute(
            "INSERT OR REPLACE INTO knoten (id, typ, label, ref_id, titel, jahr, meta) VALUES (?,?,?,?,?,?,?)",
            (pid, "problemfeld", label[:40], code, titel, None, meta),
        )
        # Verknüpfung zu Schwerpunkten
        con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (pid, "SCH:" + main_sp, "beeinflusst", 2.0))
        for esp in extra_sps:
            con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (pid, "SCH:" + esp, "beeinflusst", 1.2))

        # Verknüpfung zu passenden Artikeln & Patenten (min. 2 Treffer oder 1 sehr spezifischer Multi-Word-Treffer)
        n_art = n_pat = 0
        for kid, blob in doc_texts.items():
            hits = sum(1 for kw in kws if kw in blob)
            spec = any(len(kw) >= 10 and kw in blob for kw in kws)
            if hits >= 2 or (hits >= 1 and spec):
                w = min(3.0, 1.0 + 0.4 * hits)
                con_w.execute("INSERT OR IGNORE INTO kanten VALUES (?,?,?,?)", (pid, kid, "problemfeld", w))
                total_edges += 1
                if kid.startswith("PAT:"):
                    n_pat += 1
                else:
                    n_art += 1
        stats.append((code, titel, main_sp, n_art, n_pat, abstract, loesung))

    con_w.commit()
    con_w.close()
    con_a.close()

    # konzepte/problemfelder.md für den Reiter "Innovation & Engpässe" schreiben
    os.makedirs(KONZ_DIR, exist_ok=True)
    md_lines = [
        "# Zentrale Problemfelder & Technische Engpässe (E-Maschine & E-Achse)\n",
        "Übersicht der **25 zentralen Konstruktions-, Kühlungs-, Branchen-, Material- und System-Problemfelder (`PF01`–`PF25`)**, "
        "automatisch verknüpft mit den Artikeln, Patenten und Schwerpunkten im Wissensgraphen.\n",
        "| ID | Schwerpunkt | Problemfeld | Artikel | Patente |",
        "|---|---|---|---|---|",
    ]
    for code, titel, main_sp, na, np_, _, _ in stats:
        md_lines.append(f"| **{code}** | `{main_sp}` | {titel} | {na} | {np_} |")
    md_lines.append("\n---\n")
    for code, titel, main_sp, na, np_, abstract, loesung in stats:
        md_lines.append(f"### {code} — {titel} (`{main_sp}` · {na} Artikel, {np_} Patente)\n")
        md_lines.append(f"- **Engpass:** {abstract}")
        md_lines.append(f"- **Lösungsansätze:** {loesung}\n")

    with open(os.path.join(KONZ_DIR, "problemfelder.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md_lines))

    print(f"[seed_problemfelder] {len(PROBLEMFELDER)} Problemfelder (PF01-PF25), {total_edges} Dokument-Kanten + konzepte/problemfelder.md erzeugt.")


if __name__ == "__main__":
    main()
