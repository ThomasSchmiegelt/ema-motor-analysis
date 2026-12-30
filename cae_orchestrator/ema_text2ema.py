"""Text → EMA: derive an IPM-motor parameter set from a free-text application
description via the local LLM (see ema_report.DEFAULT_MODEL), then validate/clamp it to a safe,
self-consistent geometry. First stage only — no RAG / no web research yet; this is
deliberately a deterministic schema fill so the result always loads into the UI.

The LLM proposes values for the fields in SCHEMA; everything is then clamped to the
allowed range / enum and the radial ordering (statorOD > statorID > rotorOD > shaftD
> shaftBoreD) is enforced, so a sloppy LLM answer can never produce broken geometry.
"""

import json
import re
import urllib.request

import ema_llm as _llm

import ema_maschinenart
import ema_radien
import ema_wicklung
from ema_report import OLLAMA_URL, DEFAULT_MODEL, DEFAULT_NUM_CTX

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)

# Allowed enum codes (must match the pipeline tables + UI dropdowns)
_LAM   = ["no20", "no27", "no30", "m250_35a", "m270_35a", "m400_50a", "m800_65a", "cofe_hiperco50", "steel_s235", "steel_42crmo4"]
# Aus der Werkstofftabelle ABGELEITET statt danebengeschrieben: eine zweite
# Liste waere genau die Stelle, an der ein neuer Werkstoff im Schema fehlt
# und damit fuer CLI, Parametertabelle und Browser nicht vorhanden ist.
# Die GUSS-Werkstoffe bleiben draussen -- ein Druckgusskaefig ist kein
# Staender-Hairpin; sie stehen in `_KAEFIG`.
from ema_pipeline import HAIRPIN_MATS as _HM
_HAIR   = [k for k, v in _HM.items() if not v.get("guss")]
_KAEFIG = [k for k, v in _HM.items()
           if v.get("guss") or k in ("al_1350", "cu_etp")]

# Wie ein Schenkelpol am Joch haengt, und mit welchem Gewinde. Beide Listen
# kommen aus `ema_schenkelpol`, damit Schema und Rechnung nicht driften --
# eine abgeschriebene Gewindeliste waere die naechste Stelle, an der ein Wert
# waehlbar ist, den die Rechnung nicht kennt.
import ema_schenkelpol as _SP
_POLBEF = list(_SP.BEFESTIGUNGEN)
_POLGEW = list(_SP.BOLZEN_AS_MM2)
_MAG   = ["ndfeb_n35", "ndfeb_n42", "ndfeb_n50", "ndfeb_n42sh", "ndfeb_n42uh", "ndfeb_n35eh", "ndfeb_n42eh", "ndfeb_n42ah", "ndfeb_n38vh", "smco_32h", "ferrite"]
_COOL  = ["natural", "forced", "water", "oil"]
_SHAPE = ["v", "vasym", "vv", "u", "delta", "pmasynrm", "spm", "halbach", "spoke", "bar"]
# Maschinenart. Die Liste kommt aus ``ema_maschinenart``, damit sie nicht als
# zweite, handgepflegte Menge daneben lebt -- welche Art welche Rechenstufe
# heute wirklich traegt, sagt allein dieses Modul.
_ART   = list(ema_maschinenart.ARTEN)
_WICKLUNG = list(ema_wicklung.ARTEN)
_BAUFORM  = list(ema_radien.BAUFORMEN)
_ORIENT = ["transverse", "longitudinal"]
_POCKET = ["position", "diameter", "wand"]
_THREAD = ["M4", "M5", "M6", "M8", "M10", "M12", "M16", "M20"]

# field → spec.
#   kind: "num" (lo/hi/def, optional int) | "enum" (opts/def) | "bool" (def)
#   geom: True  → gehoert in ``payload["geom"]``, sonst auf die obere Ebene.
#         Frueher stand diese Zuordnung als zweite, handgepflegte Menge in
#         ``server.py:/param_schema``; sie lebt jetzt hier, damit ein neuer Schluessel
#         nicht an einer Stelle bekannt und an der anderen unbekannt sein kann.
#   adv:  True  → Feinparameter. Wird NICHT vom LLM erfragt (``_prompt``) und NICHT
#         von ``_validate`` gefuellt — Text→Auslegung bleibt damit unveraendert.
#         Fuer ``/param_schema`` (Parametertabelle, ``cae_cli --set``) zaehlt er voll:
#         genau das ist der Zweck, denn ungepruefte Schluessel sind schlimmer als
#         abgewiesene — bisher nahm ``--set`` alles an, was zufaellig schon im
#         Grundpayload stand, ohne Grenzen und ohne Typ.
# ── Die Strukturloeser: EINE Liste ───────────────────────────────────────────
#
# Sie stand als Tupel in ``ema_pipeline.run_pipeline`` und als
# ``<option>``-Reihe in ``ema.html`` -- und in KEINEM Schema. Damit war
# ``--set struct_solver=kontakt`` abgewiesen ("steht weder im Schema noch im
# Grundpayload"), obwohl die Pipeline den Wert kennt: der Mehrkoerperlauf war
# fuer einen Agenten durch ``run analyse`` **ueberhaupt nicht erreichbar**.
# Dieselbe Luecke wie beim Fahrzyklus, der im Grundpayload fehlte, und sie
# wiegt hier mehr als eine Guetestufe: der Loeser waehlt die PHYSIK, und
# verschmiert gegen Mehrkoerper unterscheidet sich am Tor um Faktor 1,9.
STRUKTUR_LOESER = ("freecad", "ccx", "z88", "aster", "beide", "alle",
                   "kontakt", "kontakt_eben")

SCHEMA = {
    "statorOD":   {"kind": "num", "lo": 80,  "hi": 600, "def": 280, "geom": True, "desc": "Stator-Außendurchmesser [mm]"},
    "statorID":   {"kind": "num", "lo": 50,  "hi": 500, "def": 190, "geom": True, "desc": "Stator-Innendurchmesser [mm]"},
    "rotorOD":    {"kind": "num", "lo": 40,  "hi": 498, "def": 188.6, "geom": True, "desc": "Rotor-Außendurchmesser [mm] (< statorID, Luftspalt ~0.7 mm)"},
    "shaftD":     {"kind": "num", "lo": 15,  "hi": 300, "def": 60, "geom": True,  "desc": "Wellendurchmesser [mm]"},
    "shaftBoreD": {"kind": "num", "lo": 0,   "hi": 250, "def": 0, "geom": True,   "desc": "Hohlwellen-Bohrung [mm] (0 = Vollwelle)"},
    "axialLen":   {"kind": "num", "lo": 30,  "hi": 560, "def": 80,  "desc": "Blechpaketlänge [mm]"},
    "slots":      {"kind": "num", "lo": 6,   "hi": 96,  "def": 54, "geom": True,  "desc": "Statornutzahl (Vielfaches von 3, typ. 6·p)", "int": True},
    "slotDepth":  {"kind": "num", "lo": 8,   "hi": 60,  "def": 25, "geom": True,  "desc": "Nuttiefe [mm]"},
    "p":          {"kind": "num", "lo": 1,   "hi": 12,  "def": 3, "geom": True,   "desc": "Polpaarzahl", "int": True},
    "machineType":{"kind": "enum", "opts": _ART, "def": "pmsm", "geom": True, "adv": True,
                   "desc": "Maschinenart: pmsm=permanenterregt, asm=Asynchron (Käfig oder Schleifring), synrm=Reluktanz, eesm=fremderregt mit Schenkelpolen, gsm=Gleichstrom mit Kommutator. Analytisch alle fünf; CAD pmsm/asm/eesm/gsm; Feldstufe der Pipeline nur pmsm (ASM über cae_cli feld2d/feld3d)"},
    # Der FLUSSWEG. Wie `machineType` in `geom`, weil die analytischen
    # Funktionen nur `geom` bekommen (s. ema_fluss.flussweg). `adv`, weil
    # Text->Auslegung ihn nicht erfragen soll, solange keine Stufe ihn traegt --
    # ein Schluessel, der eine Bauform auswaehlbar macht, die das Werkzeug nicht
    # rechnet, waere schlimmer als keiner. Das Tor sitzt in ema_fluss.
    "fluxPath":   {"kind": "enum", "opts": ["radial", "axial"], "def": "radial",
                   "geom": True, "adv": True,
                   "desc": "Flussweg: radial=zylindrischer Luftspalt (alle Stufen), "
                           "axial=Ringflaeche/Scheibenlaeufer. Getragen sind `analytisch` "
                           "(ema_axial) und `feld` (ema_axial_fdm, abgewickelter "
                           "Mehrschnitt); `cad` und `em3d` weist Stufe 0 ab. Gezeichnet "
                           "und uebernommen wird im Reiter ⊙ Axialfluss, gerechnet mit "
                           "`cae_cli.py axial`"},
    # Die drei Masse, ohne die `ema_fluss.flaechen` den Ringraum nicht bilden
    # kann. `axialAktivOD` hat ausdruecklich KEINE Vorgabe aus `statorOD`:
    # dazwischen liegen Bandage, Gehaeuse und Fuegespalt, und eine erfundene
    # Ableitung waere eine Auslegungsregel mit dem Anschein einer Messung.
    "axialAktivOD": {"kind": "num", "lo": 0, "hi": 600, "def": 0, "geom": True, "adv": True,
                     "desc": "Axialfluss: AKTIVER Aussendurchmesser des Ringraums [mm] "
                             "(0 = nicht gesetzt; nicht aus statorOD abgeleitet)"},
    "axialLambda":  {"kind": "num", "lo": 0.05, "hi": 0.98, "def": 0.5774, "geom": True, "adv": True,
                     "desc": "Axialfluss: Teilungsverhaeltnis lambda = Ri/Ro "
                             "(0,5774 = 1/sqrt(3), der klassische Wert bei endlichem Strombelag)"},
    "axialSpalte":  {"kind": "num", "lo": 0, "hi": 8, "def": 0, "geom": True, "adv": True, "int": True,
                     "desc": "Axialfluss: Zahl der Luftspalte -- ABGELEITET, kein "
                             "Eingabewert. Sie folgt der Bauform (einseitig 1, "
                             "AFIR/TORUS/YASA 2, mal axialStapel); 0 ist die Vorgabe "
                             "und heisst genau das. Ein widersprechender Wert wird "
                             "UEBERSTIMMT und gemeldet (Rueckgabeschluessel "
                             "'spalte_korrigiert'): bis 16.10.2026 gewann der "
                             "gespeicherte Schluessel, und 'axialBauform=einseitig' "
                             "ergab zwei Luftspalte (s. BEFUNDE.md)"},
    "axialSpaltMm":  {"kind": "num", "lo": 0.2, "hi": 5.0, "def": 1.0, "geom": True, "adv": True,
                      "desc": "Axialfluss: Luftspalt [mm] -- eine AXIALE Strecke, nicht die "
                              "Differenz zweier Radien"},
    "axialMagnetDicke": {"kind": "num", "lo": 1.0, "hi": 30.0, "def": 6.0, "geom": True, "adv": True,
                      "desc": "Axialfluss: Magnetdicke in AXIALER Richtung [mm]"},
    "axialPolbedeckung": {"kind": "num", "lo": 0.3, "hi": 1.0, "def": 1.0, "geom": True, "adv": True,
                      "desc": "Axialfluss: Magnetbogen / Polteilung (1,0 = vollpolig). Geht in "
                              "Polfluss, Anzug und Magnetmasse"},
    "axialZahnform": {"kind": "enum", "opts": ["keil", "parallel"], "def": "keil",
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Zahnform. keil (b ~ r) haelt B_zahn ueber dem Radius "
                              "konstant; parallel laesst sie mit 1/r steigen -- am Innenrand um "
                              "1/lambda hoeher"},
    "axialNabeD":    {"kind": "num", "lo": 0, "hi": 600, "def": 0, "geom": True, "adv": True,
                      "desc": "Axialfluss: Einspanndurchmesser der Laeuferscheibe an der Nabe [mm] "
                              "(0 = shaftD). DER Haupthebel gegen die Durchbiegung"},
    "axialBminMm":   {"kind": "num", "lo": 0.5, "hi": 10.0, "def": 2.0, "geom": True, "adv": True,
                      "desc": "Axialfluss: Fertigungsboden fuer Nut- und Zahnbreite am Innenrand "
                              "[mm]. Bindet lambda nach unten"},
    # **Zwei zulaessige Spannungen, die das Werkzeug NICHT wissen kann.** In der
    # Scheibenebene haelt den Sektormagneten kein Blechsteg -- nur Klebung oder
    # eine Bandage am Aussenrand (s. `ema_axial.bandage`). Fuer beides fuehrt
    # dieses Werkzeug KEINE Werkstofftabelle: `LAMINATES`, `MAGNETS` und
    # `HAIRPIN_MATS` kennen weder Klebstoff noch Faserverbund. Ohne Zahl wird
    # deshalb nur die KRAFT genannt und kein Querschnitt und kein Urteil
    # erfunden; wer eine Zahl hat, traegt sie hier ein und bekommt dafuer ein
    # Ja oder Nein. 0 heisst ausdruecklich "nicht bekannt", nicht "null fest".
    "axialKlebeZulMpa": {"kind": "num", "lo": 0, "hi": 80.0, "def": 0, "geom": True, "adv": True,
                         "desc": "Axialfluss: zulaessige SCHERspannung der Magnetklebung [MPa]. "
                                 "0 = unbekannt, dann wird nur die Kraft genannt"},
    "axialBandageZulMpa": {"kind": "num", "lo": 0, "hi": 3000.0, "def": 0, "geom": True, "adv": True,
                           "desc": "Axialfluss: zulaessige ZUGspannung der Bandage am Aussenrand "
                                   "[MPa]. 0 = unbekannt, dann wird keine Dicke genannt"},
    "axialBauform": {"kind": "enum", "opts": ["yasa", "afir", "torus_nn", "einseitig"],
                     "def": "yasa", "geom": True, "adv": True,
                     "desc": "Axialfluss-Bauform. Entscheidet, WO sich die Anzugskraft aufhebt: "
                             "afir am Laeufer, torus_nn/yasa am Staender, einseitig gar nicht"},
    # Der VOLLSTAENDIGE axiale Parametersatz. Er ist auf der Zeichenseite
    # (`axialfluss/ansicht.html`) aus der Bauart heraus entstanden und NICHT
    # aus dem radialen abgeleitet -- das war die Vorgabe ("der Staender
    # funktioniert doch ganz anders, den kannst du doch nicht gemeinsam
    # verwenden"). Die Zuordnung Feldname <-> Schluessel steht an EINER Stelle:
    # `ema_fluss.SEITE_FELDER`.
    "axialNutBreiteMm": {"kind": "num", "lo": 0.5, "hi": 40.0, "def": 6.0,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Nutbreite [mm], ueber dem Radius KONSTANT "
                              "(parallelflankig). Dadurch werden die Zaehne nach aussen "
                              "breiter und B_Zahn faellt -- kritisch ist der Innenrand"},
    "axialZahnLaengeMm": {"kind": "num", "lo": 3.0, "hi": 120.0, "def": 25.0,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Zahnlaenge in AXIALER Richtung [mm]. Beim "
                              "Radialfluss waere das die Nuttiefe"},
    "axialJochStaenderMm": {"kind": "num", "lo": 0, "hi": 80.0, "def": 12.0,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Staenderjoch [mm], axial. 0 = jochlos (YASA); "
                              "daraus folgt die Unterscheidung yasa/torus_nn, sie ist "
                              "deshalb kein eigenes Feld"},
    "axialJochLaeuferMm": {"kind": "num", "lo": 0, "hi": 80.0, "def": 13.0,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Laeuferjoch [mm], axial. Bei DSER/AFIR entfaellt "
                              "es grundsaetzlich -- der Fluss geht axial durch die "
                              "Laeuferzaehne von einem Staender zum anderen"},
    "axialWickelkopfMm": {"kind": "num", "lo": 0, "hi": 80.0, "def": 14.0,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Wickelkopf radial [mm], innen UND aussen. Der "
                              "INNERE bestimmt den Innenradius massgeblich, weil ihn die "
                              "Welle begrenzt -- nicht der Platz fuer den Magneten"},
    "axialStapel":   {"kind": "num", "lo": 1, "hi": 8, "def": 1, "int": True,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Zahl der gestapelten Teilmaschinen "
                              "(Stapelbauweise). Vervielfacht die Luftspalte"},
    "axialLaeuferart": {"kind": "enum",
                      "opts": ["sektor", "halbach", "kaefig", "eisenlos"],
                      "def": "sektor", "geom": True, "adv": True,
                      "desc": "Axialfluss-Laeufer: sektor = Sektormagnete flach auf der "
                              "Scheibe; halbach = Array ohne Laeufereisen; kaefig = "
                              "Laeuferzaehne mit Kurzschlussring (ASM); eisenlos = "
                              "Scheibenanker, der Laeufer traegt die WICKLUNG"},
    "axialMagSegUmfang": {"kind": "num", "lo": 1, "hi": 16, "def": 1, "int": True,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Magnetsegmente je Pol in Umfangsrichtung "
                              "(gegen Wirbelstromverluste; beim Halbach ist es der "
                              "Entwurfsparameter -- die Magnetisierung dreht 180/n Grad "
                              "je Segment)"},
    "axialMagSegRadial": {"kind": "num", "lo": 1, "hi": 8, "def": 1, "int": True,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Magnetsegmente ueber dem Radius. Der Polbogen "
                              "waechst nach aussen, eine Platte ueber Ri..Ro haette sonst "
                              "ein unguenstiges Seitenverhaeltnis"},
    "axialMagFugeMm": {"kind": "num", "lo": 0, "hi": 10.0, "def": 1.0,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Fuge zwischen zwei Magnetsegmenten [mm]. Eine "
                              "RADIALE Linie, also ein fester Winkel -- die mm-Angabe "
                              "gilt am mittleren Radius"},
    "axialLaeuferStaebe": {"kind": "num", "lo": 0, "hi": 192, "def": 0, "int": True,
                      "geom": True, "adv": True,
                      "desc": "Axialfluss: Laeuferstaebe/-zaehne des Kaefiglaeufers "
                              "(0 = ableiten nach der Auswahlregel aus ema_asm.stabzahl)"},
    "rotorBars":  {"kind": "num", "lo": 0, "hi": 120, "def": 0, "geom": True, "adv": True, "int": True,
                   "desc": "Läufernutzahl (ASM); 0 = automatisch — beim Käfig nach der Unsymmetrieregel, beim Schleifringläufer dreiteilbar"},
    "rotorType":  {"kind": "enum", "opts": ["kaefig", "schleifring"], "def": "kaefig",
                   "geom": True, "adv": True,
                   "desc": "ASM-Läuferbauform: kaefig=Kurzschlussläufer, schleifring=gewickelter Läufer mit Anlasswiderstand"},
    "rotorSkewSlots": {"kind": "num", "lo": -1, "hi": 2, "def": -1, "geom": True, "adv": True,
                   "desc": "Schrägung der Läufernuten in LÄUFERnutteilungen; -1 = automatisch nach Bauform (Käfig 1,0, Schleifring 0), 0 = ausdrücklich ohne Schrägung"},
    # Der Reluktanzlaeufer. Regeln und Quellen in `ema_synrm_cad`.
    "synrmBarrieren": {"kind": "num", "lo": 0, "hi": 5, "def": 0, "int": True,
                       "geom": True, "adv": True,
                       "label": "Flussbarrieren je Pol (0 = ableiten)"},
    "synrmIsolationsgrad": {"kind": "num", "lo": 0.0, "hi": 1.2, "def": 0.0,
                            "geom": True, "adv": True,
                            "label": "Isolationsgrad Luft/Eisen (0 = 0,5)"},
    "synrmStegMm": {"kind": "num", "lo": 0.0, "hi": 10.0, "def": 0.0,
                    "geom": True, "adv": True,
                    "label": "Tangentialsteg am Rand [mm] (0 = ableiten)"},
    "synrmBetaGrad": {"kind": "num", "lo": 0.0, "hi": 15.0, "def": 0.0,
                      "geom": True, "adv": True,
                      "label": "Freiwinkel an der q-Achse [\u00b0]"},
    # Der Kaefiglaeufer in MILLIMETERN -- dieselbe Regel wie beim Schenkelpol:
    # 0 heisst „wie bisher ableiten", ein gesetzter Wert wird genommen und
    # nachgerechnet, nicht geklemmt.
    "laeuferNutTiefeMm": {"kind": "num", "lo": 0.0, "hi": 60.0, "def": 0.0,
                          "geom": True, "adv": True,
                          "label": "Laeufernuttiefe [mm] (0 = ableiten)"},
    "laeuferNutBreiteMm": {"kind": "num", "lo": 0.0, "hi": 40.0, "def": 0.0,
                           "geom": True, "adv": True,
                           "label": "Laeufernutbreite [mm] (0 = ableiten)"},
    "laeuferStegMm": {"kind": "num", "lo": 0.0, "hi": 20.0, "def": 0.0,
                      "geom": True, "adv": True,
                      "label": "Laeufersteg [mm] (0 = ableiten)"},
    "rotorTurnsPerSlot": {"kind": "num", "lo": 2, "hi": 24, "def": 2, "geom": True, "adv": True, "int": True,
                   "desc": "Leiter je Läufernut beim Schleifringläufer"},
    "polHoeheAnteil": {"kind": "num", "lo": 0.15, "hi": 0.65, "def": 0.38,
                   "geom": True, "adv": True,
                   "desc": "Höhe des Schenkelpols (Schuh + Körper) als Anteil des Läuferradius (EESM, GSM). Vorher gab es das nicht: das Joch kam aus dem Fluss und der Pol war der Rest — gemessen 0,50 statt der 0,38 eines gebauten Läufers. Das Joch bleibt Bedingung: reicht es für den Fluss nicht, gewinnt der Fluss (joch_bindet)"},
    "polSchuhAnteil": {"kind": "num", "lo": 0.08, "hi": 0.50, "def": 0.26,
                   "geom": True, "adv": True,
                   "desc": "Höhe des Polschuhs als Anteil der Polhöhe (EESM, GSM) — in der Literatur h_s2/(h_s2+h_bd). Höher = mehr Überstand über die Spule, weniger Platz für den Kern"},
    "polKernAnteil": {"kind": "num", "lo": 0.25, "hi": 0.85, "def": 0.38,
                   "geom": True, "adv": True,
                   "desc": "Breite des Polkerns als Anteil der Polschuhbreite (EESM, GSM) — OBERE Schranke. 0,38 nach einer gerechneten und gebauten Maschine (Energies 2025, 18, 3673, Tab. 5: w_bd/w_se = 11,5/31,5). Schmaler = mehr Platz für die Erregerwicklung; ob er erreichbar ist, entscheidet die Kernflussdichte (B_kern_T), die als eigene, UNTERE Schranke dagegenhält"},
    "polbedeckung": {"kind": "num", "lo": 0.55, "hi": 0.85, "def": 0.68,
                   "geom": True, "adv": True,
                   "desc": "Polschuhbreite / Polteilung des SCHENKELPOLS (EESM, GSM). Nicht poleArcFrac — das ist die Magnetbedeckung der PSM (0,83); ein Schenkelpol liegt bei 0,65…0,75. Ein breiterer Schuh braucht für dieselbe Grundwelle weniger Erregerdurchflutung, lässt aber weniger Platz zwischen den Polen"},
    # ── Schenkelpol: was ihn HAELT und was ihn DAEMPFT (ema_schenkelpol) ──
    # Beides war bis zum 19.09.2026 nur als Luecke benannt ("ungeprueft" bzw.
    # "kennt dieses Modell nicht") und damit fuer CLI, Parametertabelle und
    # Agent ueberhaupt nicht vorhanden.
    "polBefestigung": {"kind": "enum", "opts": _POLBEF, "def": "schwalbenschwanz",
                   "geom": True, "adv": True,
                   "desc": "Wie der Schenkelpol am Joch haengt (EESM): schwalbenschwanz=eingeschobener Polfuß (Hals auf Zug), bolzen=verschraubt. Gerechnet wird beides, gewählt wird hier"},
    "polBolzen":  {"kind": "num", "lo": 1, "hi": 8, "def": 2, "geom": True, "adv": True, "int": True,
                   "desc": "Schrauben je Pol bei polBefestigung=bolzen"},
    "polBolzenGewinde": {"kind": "enum", "opts": _POLGEW, "def": "M10",
                   "geom": True, "adv": True,
                   "desc": "Gewinde der Polschrauben; Spannungsquerschnitt nach ISO 898-1, Festigkeitsklasse 8.8"},
    "daempferkaefig": {"kind": "enum", "opts": ["nein", "ja"], "def": "nein",
                   "geom": True, "adv": True,
                   "desc": "Dämpferkäfig im Polschuh (EESM): ermöglicht den asynchronen Anlauf und dämpft Lastpendelungen. Kostet Masse und Platz im Schuh; die NUTZUNG geht in keine Kennzahl ein (dafür fehlt der zeitabhängige Lauf)"},
    "daempferStaebeJePol": {"kind": "num", "lo": 0, "hi": 9, "def": 0, "geom": True, "adv": True, "int": True,
                   "desc": "Dämpferstäbe je Pol; 0 = automatisch aus der Stabteilung (0,8 x Ständernutteilung — bewusst verschieden, sonst Görges-Sattel)"},
    "daempferMat": {"kind": "enum", "opts": _KAEFIG, "def": "cu_etp", "geom": True, "adv": True,
                   "desc": "Werkstoff der Dämpferstäbe"},
    "armatureWinding": {"kind": "enum", "opts": ["schleife", "welle"], "def": "schleife",
                   "geom": True, "adv": True,
                   "desc": "Ankerwicklung der GSM: schleife (2p Zweige, viel Strom) oder welle (2 Zweige, viel Spannung) — beide liefern dieselbe Leistung, nur anders aufgeteilt"},
    "armatureCurrentDensity": {"kind": "num", "lo": 1, "hi": 20, "def": 5, "geom": True, "adv": True,
                   "desc": "Stromdichte der Ankerwicklung [A/mm²] (GSM) — bestimmt Leiterquerschnitt und Nuttiefe"},
    "fieldCurrentDensity": {"kind": "num", "lo": 0.5, "hi": 20, "def": 5, "geom": True, "adv": True,
                   "desc": "Stromdichte der Erregerwicklung [A/mm²] (EESM) — bestimmt den Kupferquerschnitt je Pol und damit die Spulendicke; 4–6 flüssigkeits-, 2–3 luftgekühlt"},
    "rotorCurrentDensity": {"kind": "num", "lo": 1, "hi": 20, "def": 5, "geom": True, "adv": True,
                   "desc": "Stromdichte der Läuferwicklung [A/mm²] — bestimmt den Leiterquerschnitt und damit die Nuttiefe"},
    "bZielT":     {"kind": "num", "lo": 0.55, "hi": 0.95, "def": 0.80, "geom": True, "adv": True,
                   "desc": "Ziel-Luftspaltfeld [T] der ASM (wird über den Magnetisierungsstrom eingestellt)"},
    "magShape":   {"kind": "enum", "opts": _SHAPE, "def": "v", "geom": True, "desc": "Magnet-Topologie"},
    "magAngle":   {"kind": "num", "lo": 40,  "hi": 170, "def": 120, "geom": True, "desc": "V-Öffnungswinkel [°] (kleiner → mehr Flusskonzentration)"},
    "magDepthRel":{"kind": "num", "lo": 0.4, "hi": 0.92,"def": 0.7, "geom": True, "desc": "radiale Magnetposition (0=Welle … 1=Rotorrand)"},
    "magWidth":   {"kind": "num", "lo": 0,   "hi": 90,  "def": 45, "geom": True,  "desc": "Magnetlänge [mm] (0 = Slot füllen, nur pocketMode=wand)"},
    "magThick":   {"kind": "num", "lo": 2,   "hi": 15,  "def": 6, "geom": True,   "desc": "Magnetdicke [mm]"},
    # 2 mm war die Vorgabe und ist an der Vorgabegeometrie (V, p=3, magAngle 120)
    # nicht baubar: die beiden V-Schenkel kommen nie aneinander vorbei --
    # ``einpassen`` schrumpfte den Magneten dafuer auf 43 % (Dicke 6 -> 2,6 mm).
    # Bei 4 mm bleibt er ungeschmaelert. Gemessen, s. cae_cli.frischer_payload.
    "magDist":    {"kind": "num", "lo": 0,   "hi": 30,  "def": 4, "geom": True,   "desc": "Stegabstand zwischen den Magneten [mm]"},
    "nAx":        {"kind": "num", "lo": 1,   "hi": 12,  "def": 1, "geom": True,   "desc": "Magnet-Segmente axial (Wirbelstromreduktion)", "int": True},
    "nCirc":      {"kind": "num", "lo": 1,   "hi": 6,   "def": 1, "geom": True,   "desc": "Magnet-Segmente in Umfangsrichtung", "int": True},
    "rotor_lam":  {"kind": "enum", "opts": _LAM,  "def": "m270_35a", "desc": "Rotorblech"},
    "stator_lam": {"kind": "enum", "opts": _LAM,  "def": "m270_35a", "desc": "Statorblech"},
    "hairpin_mat":{"kind": "enum", "opts": _HAIR, "def": "cu_etp",   "desc": "Hairpin-Leitermaterial"},
    # Der Kaefigwerkstoff war im Payload LESBAR (`ema_asm` fragt `barMat`),
    # stand aber in keinem Schema -- also fuer CLI, Parametertabelle und
    # Browser nicht vorhanden. Aluminium- gegen Kupferdruckguss ist die
    # Entscheidung, die den Laeuferwiderstand halbiert.
    "barMat":     {"kind": "enum", "opts": _KAEFIG, "def": "al_guss", "geom": True, "adv": True,
                   "desc": "Kaefigwerkstoff der ASM (Druckguss); Al 43 % IACS, Cu 91 % IACS"},
    # Bei welcher Temperatur Leiterwiderstaende gerechnet werden. ANNAHME des
    # Werkzeugs (Klasse-F-Auslegungspunkt), kein Normwert; belegt ist nur der
    # Temperaturbeiwert (IEC 60228). 0 = Vorgabe aus ema_pipeline.
    "tLeiterC":   {"kind": "num", "lo": 0.0, "hi": 250.0, "def": 0.0, "geom": True, "adv": True,
                   "desc": "Leitertemperatur für alle Wicklungswiderstände [°C]; 0 = Vorgabe 115 °C"},
    # Die uebrigen drei Wicklungswerkstoffe. Alle drei wurden im Code GELESEN
    # (`ema_asm`, `ema_eesm`, `ema_gsm`) und standen in keinem Schema -- also
    # weder ueber `cae_cli --set` noch in der Parametertabelle noch im Browser
    # erreichbar. Gewickelt wird aus DRAHT, deshalb `_HAIR` und nicht `_KAEFIG`:
    # ein Druckgusswerkstoff ist hier keine Wahl.
    "rotorWireMat": {"kind": "enum", "opts": _HAIR, "def": "cu_etp", "geom": True, "adv": True,
                     "desc": "Läuferwicklung der ASM (Schleifringläufer)"},
    "fieldMat":     {"kind": "enum", "opts": _HAIR, "def": "cu_etp", "geom": True, "adv": True,
                     "desc": "Erregerwicklung (EESM-Schenkelpole, GSM-Ständerpole)"},
    # Rechteck- oder kegelige Erregerspule. Beim Kegel ist der Pol an der
    # JOCHseite breiter und die Wicklung folgt seiner Neigung — so beschrieben
    # in WO2006026200A1. `rechteck` laesst jede bisherige Zeichnung stehen.
    "erregerSpuleForm": {"kind": "enum", "opts": ["rechteck", "kegel"],
                         "def": "rechteck", "geom": True, "adv": True,
                         "desc": "Form der Erregerspule: rechteckig oder kegelig gewickelt"},
    # ── Schenkelpol in MILLIMETERN ──────────────────────────────────────
    #
    # Bis zum 20.09.2026 war jede Abmessung des Schenkelpols ein Verhaeltnis
    # (Polbedeckung, Schuh-, Kern-, Polhoehenanteil). Das ist richtig fuer
    # einen ersten Wurf und falsch, sobald jemand eine Zeichnung vor sich hat:
    # dort stehen Millimeter. 0 heisst weiter "wie bisher ableiten", jede
    # bestehende Auslegung bleibt damit Ziffer fuer Ziffer dieselbe; ein
    # gesetzter Wert wird GENOMMEN und nachgerechnet, nicht geklemmt.
    "polSchuhBreiteMm": {"kind": "num", "lo": 0.0, "hi": 400.0, "def": 0.0,
                         "geom": True, "adv": True,
                         "desc": "Breite des POLSCHUHS in mm (0 = aus der Polbedeckung ableiten). Sie sitzt am Anfang der Kette: aus ihr folgen Kernbreite, Deckung und der Platz zwischen den Polen"},
    "polKernBreiteMm": {"kind": "num", "lo": 0.0, "hi": 400.0, "def": 0.0,
                        "geom": True, "adv": True,
                        "desc": "Breite des POLKERNS in mm (0 = aus dem Fluss ableiten). Ein schmalerer Kern saettigt — das rechnet B_kern_T aus und verbietet es nicht"},
    "erregerSpuleDickeMm": {"kind": "num", "lo": 0.0, "hi": 200.0, "def": 0.0,
                            "geom": True, "adv": True,
                            "desc": "Dicke der Erregerspule je Seite in mm (0 = aus der Stromdichte ableiten). Dicke mal Hoehe ist der Kupferquerschnitt — wer sie vorgibt, gibt die Stromdichte vor"},
    "erregerSpuleHoeheMm": {"kind": "num", "lo": 0.0, "hi": 400.0, "def": 0.0,
                            "geom": True, "adv": True,
                            "desc": "Hoehe der Erregerspule in mm (0 = ableiten). Gemessen wird ab der Spulenoberkante unter dem Polschuh nach innen"},
    "polKegelWinkelGrad": {"kind": "num", "lo": 0.0, "hi": 45.0, "def": 0.0,
                           "geom": True, "adv": True,
                           "desc": "Kegelwinkel des Polkerns in Grad (0 = das Verhaeltnis aus erregerSpuleForm). Positiv heisst nach innen schmaler. Ein WINKEL ist das, was auf einer Zeichnung steht; das Verhaeltnis haengt an der Kernhoehe"},
    "erregerSpuleFuellung": {"kind": "enum", "opts": ["vorgabe", "max"],
                         "def": "vorgabe", "geom": True, "adv": True,
                         "desc": "Was die Erregerspule bemisst: 'vorgabe' die Stromdichte (fieldCurrentDensity), 'max' der gezeichnete Bauraum zwischen den Polen. Bei 'max' wird die Spule kegelig in den Zwischenpolraum gelegt, die Stromdichte faellt entsprechend und der Polschuh darf mitwachsen, wenn das mehr Wickelraum bringt"},
    "armatureMat":  {"kind": "enum", "opts": _HAIR, "def": "cu_etp", "geom": True, "adv": True,
                     "desc": "Ankerwicklung der Gleichstrommaschine"},
    "magnet":     {"kind": "enum", "opts": _MAG,  "def": "ndfeb_n35","desc": "Magnetwerkstoff"},
    "cooling":    {"kind": "enum", "opts": _COOL, "def": "water",    "desc": "Kühlung"},
    "rpm_from":   {"kind": "num", "lo": 100, "hi": 25000, "def": 5000,  "desc": "Basisdrehzahl / Auslegungsdrehzahl [U/min]"},
    "rpm_to":     {"kind": "num", "lo": 500, "hi": 50000, "def": 20000, "desc": "Maximaldrehzahl [U/min]"},
    "rpm_burst":  {"kind": "num", "lo": 0,   "hi": 60000, "def": 0, "geom": False, "adv": True, "desc": "Geforderte Berstdrehzahl [U/min] (0 = nicht gesondert geprueft)"},
    "load_nm":    {"kind": "num", "lo": 0,   "hi": 1000,  "def": 120,   "desc": "Auslegungs-Lastmoment [Nm]"},
    "T_ambient":  {"kind": "num", "lo": -40, "hi": 80,    "def": 25,    "desc": "Umgebungstemperatur [°C]"},

    # ── Umrichter. Bis zum 06.09.2026 waren das Modulglobale in ema_analysis, die
    #    niemand einstellen konnte -- fuer einen 24-V-Antrieb war damit jede Aussage
    #    ueber Spannungsgrenze, Feldschwaechung und I_s die einer anderen Maschine.
    #    Die Vorgaben sind die alten Zahlen, also aendert sich ohne Zutun nichts.
    "inverterVdc":  {"kind": "num", "lo": 12,  "hi": 1500, "def": 800, "geom": True,
                     "desc": "Zwischenkreisspannung an den Klemmen [V]"},
    "inverterImax": {"kind": "num", "lo": 1,   "hi": 2000, "def": 800, "geom": True,
                     "desc": "Strangstromamplitude an den Klemmen [A_pk]"},
    # Worauf sich die beiden Grenzen beziehen. Vorgabe ist der alte Bezug (eine
    # Windung je Nut), damit sich ohne Zutun nichts aendert; "wicklung" macht sie zu
    # Klemmenwerten und rechnet mit turnsPerSlot um.
    "umrichterBezug": {"kind": "enum", "opts": ("einwindung", "wicklung"),
                       "def": "einwindung", "geom": True, "adv": True,
                       "desc": "Bezug der Umrichtergrenzen (1 Wdg/Nut oder Klemme)"},
    # Die Windungszahl steht schon in ``turnsPerSlot`` (weiter unten, ersatzweise
    # ``conductorsPerSlot``) -- sie ist der Umrechnungsschluessel zwischen Klemme und
    # Rechnung und bekommt hier ausdruecklich KEINEN zweiten Schluessel.

    # ── Schraegung. Sie stand bisher NUR im 3-D-Zweig (``ema_em3d`` liest
    #    ``skew_deg``/``skew_segments`` aus dem Payload) und war ueber das Schema
    #    nicht erreichbar -- also weder mit ``--set`` einstellbar noch im
    #    Paarvergleich als Achse. Dabei ist sie der wirksamste Hebel gegen das
    #    Rastmoment, den dieses Werkzeug wirklich rechnen kann: eine Schraegung um
    #    genau eine Nutteilung loescht dessen Grundwelle exakt aus. Derselbe
    #    Schluessel, kein zweiter -- 2-D-Rastmoment und 3-D-Netz lesen denselben Wert.
    # Mehrere Leistungselektroniken: A1..Ak, B1..Bk, C1..Ck statt A, B, C.
    # `inverterVdc`/`inverterImax` sind dann die Werte EINES Moduls -- so kauft
    # man ein ("vier 400-V-Stufen"), und k = 1 laesst jede Altrechnung gleich.
    "inverterAnzahl": {"kind": "num", "lo": 1, "hi": 8, "def": 1, "geom": True,
                       "int": True, "adv": True,
                       "desc": "Zahl der Leistungselektroniken (1 = ueblich; "
                               "mehr teilt die Wicklung in k Dreiphasensysteme)"},
    "inverterTopologie": {"kind": "enum",
                          "opts": ("verschachtelt", "sektoriert"),
                          "def": "verschachtelt", "geom": True, "adv": True,
                          "desc": "wie die k Systeme liegen: verschachtelt (jedes "
                                  "in jeder Nut, Ausfall symmetrisch) oder "
                                  "sektoriert (eigene Nuten, einseitiger "
                                  "Magnetzug im Fehlerfall)"},
    "skew_deg":      {"kind": "num", "lo": 0, "hi": 30, "def": 0, "adv": True, "geom": True,
                      "desc": "Schraegung ueber die Paketlaenge [Grad mech]"},
    "skew_segments": {"kind": "num", "lo": 1, "hi": 12, "def": 1, "int": True,
                      "adv": True, "geom": True,
                      "desc": "Stufen der Schraegung (1 = kontinuierlich)"},

    # ── Feinparameter (adv) — vom LLM nicht erfragt, ueber die Parametertabelle und
    #    ``cae_cli --set`` aber voll gepflegt. Aufgenommen ist, was die Rechnung
    #    nachweislich liest (ema_analysis / ema_topology / ema_thermal / ema_em3d);
    #    reine CAD-Schalter (Lager, Splines, Wickelkopfform) bleiben bewusst draussen.
    # Wicklung
    "conductorsPerSlot":   {"kind": "num", "lo": 2,    "hi": 12,   "def": 4,   "int": True, "geom": True, "adv": True, "desc": "Leiter je Nut (Hairpin, geradzahlig)"},
    # Wicklungsart. Vorgabe bleibt der Hairpin -- alles Bestehende gilt damit
    # unveraendert; der Runddraht ist die zweite Bauart und keine Umstellung.
    "windingType":         {"kind": "enum", "opts": _WICKLUNG, "def": ema_wicklung.VORGABE, "geom": True, "adv": True, "desc": "Wicklungsart: hairpin=rechteckige Staebe (Vorgabe), rundraht=gewickelt"},
    "turnsPerSlot":        {"kind": "num", "lo": 0,    "hi": 400,  "def": 0,   "int": True, "geom": True, "adv": True, "desc": "Windungen je Nut (Runddraht; 0 = wie conductorsPerSlot)"},
    # Bauform. Vorgabe bleibt der Innenlaeufer; der Aussenlaeufer ist heute nur
    # analytisch getragen (ema_radien.STUFEN_AUSSEN sagt es, und das Tor weist ab).
    "rotorPosition":       {"kind": "enum", "opts": _BAUFORM, "def": ema_radien.VORGABE, "geom": True, "adv": True, "desc": "Bauform: innen=Laeufer innen (Vorgabe), aussen=Aussenlaeufer"},
    "rotorID":             {"kind": "num", "lo": 0,    "hi": 600,  "def": 0,   "geom": True, "adv": True, "desc": "Laeufer-Innendurchmesser [mm] (nur Aussenlaeufer; 0 = aus statorOD + Luftspalt)"},
    "slotWidthRatio":      {"kind": "num", "lo": 0.2,  "hi": 0.8,  "def": 0.5,  "geom": True, "adv": True, "desc": "Nutbreite / Nutteilung (Rest ist Zahn)"},
    "slotOpeningRatio":    {"kind": "num", "lo": 0.15, "hi": 1.0,  "def": 1.0,  "geom": True, "adv": True, "desc": "Nutschlitz b0 / Nutbreite (1.0 = offen, 0.35–0.5 = halbgeschlossene Hairpin-Nut)"},
    "toothTipMm":          {"kind": "num", "lo": 0.0,  "hi": 6.0,  "def": 0.0,  "geom": True, "adv": True, "desc": "Zahnlippen-Höhe h0+h1 [mm] (nur bei halbgeschlossener Nut)"},
    "slotFilletMm":        {"kind": "num", "lo": 0.0,  "hi": 4.0,  "def": 0.0,  "geom": True, "adv": True, "desc": "Nutgrund-Verrundungsradius [mm]"},
    "showLiner":           {"kind": "bool", "def": False, "geom": True, "adv": True, "desc": "Nomex-Nutisolation (Liner) in 3D-CAD & HTML darstellen"},
    # Magnetlagen und Polkontur
    "magLayers":           {"kind": "num", "lo": 2,    "hi": 4,    "def": 3,   "int": True, "geom": True, "adv": True, "desc": "Magnetlagen je Pol (nur pmasynrm)"},
    "magLayerGap":         {"kind": "num", "lo": 1,    "hi": 50,   "def": 8,    "geom": True, "adv": True, "desc": "Abstand zwischen den Magnetlagen [mm] (nur vv, pmasynrm)"},
    "poleArcFrac":         {"kind": "num", "lo": 0.5,  "hi": 0.98, "def": 0.83, "geom": True, "adv": True, "desc": "Polbedeckung, Anteil der Polteilung (nur spm, halbach)"},
    "segPerPole":          {"kind": "num", "lo": 2,    "hi": 24,   "def": 6,   "int": True, "geom": True, "adv": True, "desc": "Magnete je Pol (nur halbach)"},
    "magAngle2":           {"kind": "num", "lo": 40,   "hi": 170,  "def": 90,   "geom": True, "adv": True, "desc": "zweiter V-Winkel [°] (nur vv)"},
    "magAsym":             {"kind": "num", "lo": -60,  "hi": 60,   "def": 0,    "geom": True, "adv": True, "desc": "Asymmetrie der V-Schenkel [°], 0 = symmetrisch (nur vasym)"},
    "magTangLen":          {"kind": "num", "lo": 0,    "hi": 200,  "def": 0,    "geom": True, "adv": True, "desc": "Tangentialmagnet-Länge [mm], 0 = automatisch (nur u, delta)"},
    "magGapMm":            {"kind": "num", "lo": 0.05, "hi": 0.3,  "def": 0.1,  "geom": True, "adv": True, "desc": "Klebespalt Magnet↔Tasche je Seite [mm]"},
    "bridgeOuterMm":       {"kind": "num", "lo": 0.0,  "hi": 5.0,  "def": 0.0,  "geom": True, "adv": True, "desc": "Außensteg Tasche→Rotorrand [mm] (0 = Standard BRIDGE_MM 1.3)"},
    "bridgeInnerMm":       {"kind": "num", "lo": 0.0,  "hi": 6.0,  "def": 0.0,  "geom": True, "adv": True, "desc": "Mittelsteg Tasche→d-Achse [mm] (0 = Standard WAND_ACHSE_MM 1.5)"},
    "barrierShape":        {"kind": "enum", "opts": ["obround", "contour"], "def": "obround", "geom": True, "adv": True, "desc": "Flussbarrieren-Endform: obround=Halbkreis-Langloch, contour=randparallel gestreckt"},
    "rotorCoolHoleD":      {"kind": "num", "lo": 0.0,  "hi": 30.0, "def": 0.0,  "geom": True, "adv": True, "desc": "Axiale Rotorjoch-Kühl-/Erleichterungsbohrungen Ø [mm] (0 = aus)"},
    "struct_solver": {"kind": "enum", "opts": list(STRUKTUR_LOESER),
                      "def": "freecad", "geom": False, "adv": True,
                      "desc": "Rechensatz der Festigkeit: freecad/ccx/z88/aster"
                              " = nur Rotoreisen (Magnetlast verschmiert), "
                              "kontakt = MEHRKÖRPER räumlich, kontakt_eben = "
                              "Mehrkörper als ebene Scheibe"},
    # Die Anlageflaechen des MEHRKOERPER-Laufs (``struct_solver="kontakt"``).
    # Sie sind eine Entwurfsannahme und gehoeren deshalb in den Payload und
    # nicht als Konstante in den Code: wer eine Maschine mit anderen Anlagen
    # baut, setzt sie. Ohne Mehrkoerperlauf wirken sie nirgends.
    "anlageBreiteMm":      {"kind": "num", "lo": 0.5,  "hi": 20.0, "def": 3.0,  "geom": True, "adv": True, "desc": "Breite einer Flanken-Anlagefläche [mm] (Mehrkörper)"},
    "anlageProFlanke":     {"kind": "num", "lo": 1,    "hi": 6,    "def": 2,    "geom": True, "adv": True, "int": True, "desc": "Anlageflächen je Taschenflanke (Mehrkörper)"},
    "anlageEndeMm":        {"kind": "num", "lo": 0.0,  "hi": 20.0, "def": 1.5,  "geom": True, "adv": True, "desc": "Höhe des Endanschlags [mm]; 0 = keiner (Mehrkörper)"},
    "anlageReibung":       {"kind": "num", "lo": 0.0,  "hi": 0.6,  "def": 0.2,  "geom": True, "adv": True, "desc": "Reibbeiwert Blech↔Magnet — ANNAHME (Mehrkörper)"},
    "magTascheOffen": {"kind": "enum", "opts": ["nein", "aussen", "innen", "beide"],
                       "def": "nein", "geom": True, "adv": True,
                       "desc": "Magnettasche offen (nein/aussen=zum Luftspalt/innen=zur Welle/beide)"},
    "magOrient":           {"kind": "enum", "opts": _ORIENT, "def": "transverse", "geom": True, "adv": True, "desc": "Magnetisierungsrichtung (quer / längs)"},
    # Magnettasche
    "pocketMode":          {"kind": "enum", "opts": _POCKET, "def": "position", "geom": True, "desc": "Magnettasche: position=magDepthRel/magWidth · diameter=Innen-/Außen-Ø · wand=aus den Wänden abgeleitet (v, vasym, u, vv, delta)"},
    "pocketOuterD":        {"kind": "num", "lo": 10,   "hi": 2970, "def": 178,  "geom": True, "adv": True, "desc": "Taschen-Außendurchmesser [mm] (pocketMode=diameter)"},
    "pocketInnerD":        {"kind": "num", "lo": 5,    "hi": 2960, "def": 150,  "geom": True, "adv": True, "desc": "Taschen-Innendurchmesser [mm] (pocketMode=diameter)"},
    # Flusssperren
    "genFluxBarrierD":     {"kind": "bool", "def": False, "geom": True, "adv": True, "desc": "Flusssperre in der d-Achse erzeugen"},
    "genFluxBarrierQ":     {"kind": "bool", "def": False, "geom": True, "adv": True, "desc": "Flusssperre in der q-Achse erzeugen"},
    "fluxBarrierDepth":    {"kind": "num", "lo": 1,    "hi": 120,  "def": 10,   "geom": True, "adv": True, "desc": "Tiefe der Flusssperre [mm]"},
    "fluxBarrierWidth":    {"kind": "num", "lo": 0.5,  "hi": 40,   "def": 3,    "geom": True, "adv": True, "desc": "Breite der Flusssperre [mm]"},
    # Wuchtbohrungen (verdraengen Rotoreisen, daher in der Rechnung sichtbar)
    "genBalanceBolts":     {"kind": "bool", "def": False, "geom": True, "adv": True, "desc": "Wuchtbohrungen erzeugen"},
    "balanceBoltCircleD":  {"kind": "num", "lo": 0,    "hi": 3000, "def": 0,    "geom": True, "adv": True, "desc": "Lochkreis der Wuchtbohrungen [mm] (0 = automatisch)"},
    "balanceBoltOffsetDeg":{"kind": "num", "lo": -180, "hi": 180,  "def": 0,    "geom": True, "adv": True, "desc": "Winkelversatz der Wuchtbohrungen [°]"},
    "balanceBoltThread":   {"kind": "enum", "opts": _THREAD, "def": "M6", "geom": True, "adv": True, "desc": "Gewinde der Wuchtbohrungen"},
}


# ── Rechengüte: Entwurf gegen Detail ────────────────────────────────────────
#
# Gemessen am Projekt 20260827_170019_Alpenpass (vasym, p=3, 36 Nuten, Saettigung
# an), ``run_em_analysis`` ueber die Aufloesung:
#
#   N             120     150     200     240     300     400     600
#   Sekunden      0.54    1.13    3.53    4.79    9.18    20.9    68.75
#   B_gap [T]     0.477   0.477   0.477   0.477   0.477   0.477   0.477
#   Kt            0.031   0.031   0.031   0.031   0.031   0.031   0.031
#   Br-Grundwelle -92.0%  -83.7%  -72.1%  -52.5%  -2.8%   +8.2%   0
#
# Zwei Befunde tragen die Voreinstellungen:
#   1. ``B_gap`` und ``Kt`` haengen NICHT an N -- sie kommen aus
#      ``_analytical_Bgap``. Ein Entwurfslauf verliert also keinen Kennwert, nur
#      Bildschaerfe. Das ist der Grund, warum sich mit ``entwurf`` ueberhaupt
#      entscheiden laesst.
#   2. Die FORM der Luftspaltwelle knickt bei N=300 ein; darunter liegt sie um
#      die Haelfte daneben. Deshalb geht KEINE Stufe unter 300.
#
# **Warum das hier steht und nicht nur in ``ema.html``:** die Oberflaeche hatte
# diese Tabelle als ``CALC_PRESETS`` schon, die Kommandozeile nicht -- und die
# Schluessel stehen in KEINEM Schema. Ein Agent konnte die Guete also gar nicht
# waehlen (``--set fdm_resolution=300`` wurde als unbekannt abgewiesen) und
# rechnete jeden Entwurfsversuch in Detailgenauigkeit. ``test_steckbrief.py``
# nagelt die JS-Kopie gegen diese Tabelle fest, wie es ``test_topology.py`` fuer
# die Topologien tut.
GUETE = {
    "entwurf": {
        "label": "Entwurf",
        "zweck": "durchspielen, entscheiden, verwerfen — Minuten statt Stunden",
        "felder": {"n_frames": 12, "frame_resolution": 180, "fdm_resolution": 300,
                   "axial_schnitte": 5,
                   "rpm_step": 1000, "struct_solver": "ccx", "struct_mesh_mm": 4,
                   "struct_img_px": 1500, "struct_video": False,
                   "struct_frames": 20},
    },
    "detail": {
        "label": "Detail",
        "zweck": "die Zahl, die in den Bericht geht",
        "felder": {"n_frames": 36, "frame_resolution": 300, "fdm_resolution": 800,
                   "axial_schnitte": 9,
                   "rpm_step": 500, "struct_solver": "freecad",
                   "struct_mesh_mm": 2.5, "struct_img_px": 3000,
                   "struct_video": True, "struct_frames": 48},
    },
}


def guete_anwenden(payload: dict, stufe: str) -> dict:
    """Die Guetefelder in einen Payload schreiben. Gibt die gesetzten zurueck.

    Sie gehen NICHT durch die Schemapruefung: es sind Regler der Pipeline
    (Aufloesung, Netzweite, Bildzahl), keine Groessen der Maschine. Im Schema
    haetten sie nichts zu suchen -- dort steht, was die MASCHINE beschreibt.
    """
    stufe = str(stufe or "").lower()
    if stufe not in GUETE:
        raise ValueError(f"Unbekannte Guete '{stufe}'. Waehlbar: "
                         + ", ".join(GUETE))
    felder = GUETE[stufe]["felder"]
    payload.update(felder)
    return dict(felder)


def _extract_obj(txt: str):
    m = re.search(r"\{.*\}", txt, re.DOTALL)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except Exception:
        return {}


def _validate(raw: dict) -> dict:
    out = {}
    for key, spec in SCHEMA.items():
        if spec.get("adv"):
            continue          # Feinparameter: nicht erfragt, also auch nicht gefuellt —
        v = raw.get(key)      # sonst schriebe Text->Auslegung 22 Vorgaben in den Entwurf
        if spec["kind"] == "enum":
            out[key] = v if v in spec["opts"] else spec["def"]
        else:
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = spec["def"]
            v = max(spec["lo"], min(spec["hi"], v))
            out[key] = int(round(v)) if spec.get("int") else round(v, 3)
    # slots → nearest multiple of 3 (>=6)
    out["slots"] = max(6, int(round(out["slots"] / 3)) * 3)
    # ``magWidth = 0`` heisst „Slot fuellen" und gilt NUR im Wandmodus
    # (``pocketMode``, ein Feinparameter, den Text->Auslegung gar nicht erfragt).
    # Ohne den Modus waere die Null keine Ansage, sondern ein Magnet der Laenge
    # null -- die Untergrenze steht im Schema deshalb bei 0, die Bedeutung hier.
    if out.get("magWidth", 0) <= 0 and \
            str(raw.get("pocketMode", "") or "").strip().lower() != "wand":
        out["magWidth"] = SCHEMA["magWidth"]["def"]
    # Radiale Ordnung erzwingen -- je nach BAUFORM eine andere.
    #
    # Diese Zurechtrueckung war fest auf den Innenlaeufer geschrieben. An einem
    # Aussenlaeufer haette sie den Laeufer stillschweigend wieder nach innen
    # gezogen (rotorOD = statorID - 1,4) und damit die Bauform aufgehoben, ohne
    # dass irgendwo etwas dagegen gesagt haette.
    # Die Bauform steht in ``raw``, nicht in ``out``: ``rotorPosition`` ist ein
    # Feinparameter (``adv``) und wird von der Text->Auslegung gar nicht erst
    # erfragt. Wer sie aber im Payload mitbringt, darf sie hier nicht verlieren --
    # sonst zoege die Zurechtrueckung den Laeufer wieder nach innen.
    _bauform = str(raw.get("rotorPosition", "") or "innen").lower()
    if _bauform.startswith("a"):
        out["rotorPosition"] = "aussen"
        out["rotorID"] = float(raw.get("rotorID", 0) or 0)
        # Aussenlaeufer: shaftD < statorID < statorOD < rotorID < rotorOD
        if out["statorID"] >= out["statorOD"] - 10:
            out["statorID"] = round(out["statorOD"] - 40, 1)
        if out.get("rotorID", 0) <= out["statorOD"] + 0.4:
            out["rotorID"] = round(out["statorOD"] + 1.4, 1)    # ~0,7 mm Luftspalt
        if out["rotorOD"] <= out["rotorID"] + 4:
            out["rotorOD"] = round(out["rotorID"] + 12, 1)      # Ringwand
        if out["shaftD"] >= out["statorID"] - 5:
            out["shaftD"] = round(out["statorID"] * 0.5, 1)
    else:
        # Innenlaeufer: statorOD > statorID > rotorOD > shaftD > shaftBoreD
        if out["statorID"] >= out["statorOD"] - 10:
            out["statorID"] = round(out["statorOD"] - 40, 1)
        # Luftspalt IN DAS BAND ziehen, nicht nur nach oben deckeln. Der alte
        # Zweig fing allein den Fall „Laeufer zu gross" -- ein Laeufer, der 10 mm
        # zu klein geraten war, blieb unbeanstandet stehen, und die Feldstufe
        # rechnete ihn. Grenzen aus ema_grenzen.LUFTSPALT_MM, eine Quelle.
        import ema_grenzen as _gr
        _lo, _hi = _gr.LUFTSPALT_MM
        _spalt = (out["statorID"] - out["rotorOD"]) / 2.0
        if not (_lo <= _spalt <= _hi):
            _ziel = min(max(0.7, _lo), _hi)                     # 0,7 mm, im Band
            out["rotorOD"] = round(out["statorID"] - 2.0 * _ziel, 1)
        if out["shaftD"] >= out["rotorOD"] - 5:
            out["shaftD"] = round(out["rotorOD"] * 0.35, 1)
    if out["shaftBoreD"] >= out["shaftD"] - 2:
        out["shaftBoreD"] = 0
    if out["rpm_to"] <= out["rpm_from"]:
        out["rpm_to"] = out["rpm_from"] * 2
    # Den FLUSSWEG durchreichen, aus genau dem Grund, aus dem ``rotorPosition``
    # oben durchgereicht wird -- und hier waere das Verschwinden schlimmer.
    #
    # ``fluxPath`` ist ``adv``, wird also von der Schleife oben uebersprungen.
    # Damit verliert jeder Payload, der durch ``_validate`` laeuft (Text->
    # Auslegung, ``ema_design_ai``), die Angabe „axial" -- und wird still
    # radial. Dann feuert das Tor in ``ema_fluss`` nie, und genau der Fall, den
    # es abfangen soll, kommt als plausible Radialflussrechnung heraus.
    # Gemessen beim Bauen von Stufe 0 (``test_fluss.py``).
    #
    # NUR wenn vorhanden: ``_validate({})`` bleibt damit Zeichen fuer Zeichen
    # so lang wie bisher (``test_cae_cli.py`` nagelt die Laenge fest).
    #
    # Die radiale Zurechtrueckung oben laeuft dabei weiter und erzeugt fuer eine
    # Scheibe bedeutungslose ``statorID``/``rotorOD``. Das ist in Stufe 0
    # richtig: das Tor weist ab, es entsteht keine Zahl. Die eigene Ordnung des
    # Ringraums ist Stufe 1 (s. AXIALFLUSS.md §3).
    for _k in ("fluxPath", "axialAktivOD", "axialLambda", "axialSpalte",
               "axialBauform", "axialSpaltMm", "axialMagnetDicke",
               "axialPolbedeckung", "axialZahnform", "axialNabeD", "axialBminMm",
               "axialNutBreiteMm", "axialZahnLaengeMm", "axialJochStaenderMm",
               "axialJochLaeuferMm", "axialWickelkopfMm", "axialStapel",
               "axialLaeuferart", "axialMagSegUmfang", "axialMagSegRadial",
               "axialMagFugeMm", "axialLaeuferStaebe",
               "axialKlebeZulMpa", "axialBandageZulMpa"):
        if raw.get(_k) in (None, ""):
            continue
        _spec = SCHEMA[_k]
        _v = raw[_k]
        if _spec["kind"] == "enum":
            if _v in _spec["opts"]:
                out[_k] = _v
        else:
            try:
                _v = float(_v)
            except (TypeError, ValueError):
                continue
            _v = max(_spec["lo"], min(_spec["hi"], _v))
            out[_k] = int(round(_v)) if _spec.get("int") else round(_v, 4)
    return out


def _prompt(description: str, context: str = "") -> str:
    fields = "\n".join(
        f"  {k}: " + (f"einer von {s['opts']}" if s["kind"] == "enum"
                      else f"Zahl {s['lo']}–{s['hi']}") + f" — {s['desc']}"
        for k, s in SCHEMA.items() if not s.get("adv"))
    ref = ""
    if context:
        ref = ("REFERENZMASCHINEN (aus der Wissensbasis — als gut befundene Auslegungen; "
               "orientiere dich an plausiblen Werten, übernimm aber nicht blind):\n"
               f"{context}\n\n")
    return (
        "Du bist ein erfahrener Auslegungsingenieur für Innenpol-PM-Synchronmaschinen "
        "(IPM). Leite aus der folgenden Anwendungsbeschreibung einen sinnvollen, in sich "
        "stimmigen Parametersatz für eine erste Auslegung ab.\n\n"
        f"ANWENDUNG:\n{description}\n\n"
        + ref +
        "FELDER (Schlüssel: erlaubter Bereich/Auswahl — Bedeutung):\n" + fields + "\n\n"
        "Regeln: statorOD > statorID > rotorOD > shaftD; Luftspalt ~0,7 mm "
        "(rotorOD ≈ statorID − 1,4); slots ≈ 6·p; höhere Maximaldrehzahl → kleinerer "
        "Rotordurchmesser (Fliehkraft); hohes Drehmoment → größerer Durchmesser/Länge, "
        "stärkerer Magnet (n42/n50), kleinerer Öffnungswinkel; sparsam/günstig → Ferrit "
        "oder n35. Wähle die Kühlung passend zur Leistungsdichte.\n\n"
        "Antworte NUR mit einem JSON-Objekt: {\"params\": {<alle Felder>}, "
        "\"begruendung\": \"<2–4 Sätze, warum diese Wahl>\"}. Kein weiterer Text."
    )


def derive(description: str, timeout: int = 180, model: str | None = None) -> dict:
    """Return {params, begruendung, model}. params is always complete + valid."""
    if not (description or "").strip():
        raise ValueError("Leere Beschreibung")
    ziel_modell = (model or "").strip() or DEFAULT_MODEL
    # RAG: ground the derivation on deposited reference machines (category "maschinen").
    # Best effort — if the knowledge base / Ollama embeddings are unavailable, derive
    # still works without context.
    context = ""
    try:
        import ema_rag
        context = ema_rag.context_for(description, category=None, k=4)
    except Exception:
        context = ""
    body = json.dumps({
        "model": ziel_modell,
        "messages": [{"role": "user", "content": _prompt(description, context)}],
        "stream": False,
        "think": False,           # s. ema_report.call_ollama
        "options": {"temperature": 0.4, "num_ctx": DEFAULT_NUM_CTX,
                    "num_predict": 1200},
    }).encode("utf-8")
    # EINE Stelle fuer alle sechs Anlaufstellen (`ema_llm`): lokal geht der Rumpf
    # UNVERAENDERT weiter -- Byte fuer Byte dieselbe Anfrage wie vorher --, ein
    # API-Anbieter aus dem Katalog wird uebersetzt. Der Rumpf oben bleibt
    # absichtlich unangetastet: haette jeder Aufrufer eine neue Schnittstelle
    # bekommen, waere jede der sechs Stellen eine eigene Gelegenheit gewesen,
    # das lokale Verhalten zu verschieben.
    resp = _llm.senden(json.loads(body), "chat", timeout=timeout)
    txt = _THINK_RE.sub("", (resp.get("message", {}) or {}).get("content", "")).strip()
    obj = _extract_obj(txt)
    raw = obj.get("params", obj) if isinstance(obj, dict) else {}
    why = obj.get("begruendung") if isinstance(obj, dict) else ""
    if isinstance(why, (dict, list)):
        why = json.dumps(why, ensure_ascii=False)
    return {
        "params":      _validate(raw if isinstance(raw, dict) else {}),
        "begruendung": str(why or ""),
        "model":       ziel_modell,
        "rag_used":    bool(context),
    }
