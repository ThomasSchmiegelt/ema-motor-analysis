"""PI im Browser: links der Agent, rechts was dabei herauskommt.

Wozu
----

``start_agent.sh`` startet PI im Terminal. Das ist zum Arbeiten richtig, taugt aber
nicht zum Zeigen: Bilder kann ein Terminal hier nicht darstellen (weder ``chafa``
noch ``timg`` noch ein Sixel-/Kitty-faehiges TERM sind auf dieser Maschine, und ohne
sudo laesst sich das nicht nachruesten), und einen geteilten Bildschirm gaebe es nur
mit einem Multiplexer -- ``tmux``, ``screen``, ``zellij`` und ``dtach`` fehlen
ebenfalls alle. Der Browser kann beides von Haus aus, und der Server laeuft ohnehin.

Wie PI angesprochen wird
------------------------

``pi --mode rpc``. Das ist ein **zweiseitiges** Protokoll und darum einer Kette von
``pi -p``-Aufrufen vorzuziehen: EIN Prozess haelt die Sitzung, jeder weitere Prompt
ist eine Zeile auf stdin, und das Modell bleibt geladen.

Gemessen und nicht geraten (die Form stand nirgends):

* **hinein** ``{"type":"prompt","message":"..."}``, eine Zeile je Zug.
  ``prompt``/``content``/``text`` als Feldname scheitern mit
  „Cannot read properties of undefined (reading 'startsWith')".
* **heraus** NDJSON. Fuer die linke Spalte zaehlen
  ``assistantMessageEvent.type`` = ``thinking_delta`` / ``text_delta`` /
  ``toolcall_start``; fuer die rechte ``tool_execution_start`` und
  ``tool_execution_end`` (``result.content[].text``, ``isError``).
* **Zugende** ist ``agent_settled`` -- nicht ``turn_end`` und nicht ``agent_end``,
  die kommen davor. Erst danach darf die Eingabe wieder frei sein.

Was hier NICHT passiert
-----------------------

Der Aufseher **fasst den Strom zusammen, er deutet ihn nicht**. Zwei Woerter Antwort
erzeugen 75 ``message_update``-Ereignisse; die roh in den Browser zu schieben waere
verschwenderisch und im Video unleserlich. Umgekehrt wird nichts weggelassen, was
eine Aussage traegt: Werkzeugaufrufe stehen mit ihrem vollen Befehl da, Fehler als
Fehler, und die Ausgabe wird nur laengenbegrenzt, nie stillschweigend geglaettet.

Und: **hier wird nichts gerechnet.** Der Agent ruft ``cae_cli.py`` wie im Terminal;
diese Datei sieht nur zu und reicht durch.
"""

from __future__ import annotations

import json
import urllib.parse
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

import ema_werkzeugstand

# PI sortiert Sitzungen nach dem Arbeitsverzeichnis -- derselbe Grund, aus dem
# ``start_agent.sh`` immer aus der Repo-Wurzel startet. Von woanders faende PI
# weder ``AGENTS.md`` noch ``.agents/skills/``, und ``--continue`` griffe in die
# Sitzungen eines fremden Verzeichnisses.
WURZEL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJEKTE = os.path.expanduser("~/cae_projekte")
# Laeufe ohne Projektbindung: ein eigener Ordner, dessen Name NICHT mit "2"
# beginnt -- sonst taucht er in jeder Projektliste als Projekt auf.
FREIE_LAEUFE = os.path.join(PROJEKTE, "_agent_laeufe")

# Wo npm ohne sudo installiert. ``pi`` liegt hier, nicht in ~/.local/bin.
PI_PFADE = (os.path.expanduser("~/.npm-global/bin"),
            os.path.expanduser("~/.local/bin"))
# Der Nous-Installer legt ``hermes`` nach ~/.local/bin (kein root).
HERMES_PFADE = (os.path.expanduser("~/.local/bin"),
                os.path.expanduser("~/.npm-global/bin"))

# ── Denkstufe ────────────────────────────────────────────────────────────────
# Wie viel das Modell vor der Antwort nachdenken soll. Beide Koepfe koennen das,
# aber auf VERSCHIEDENEN Wegen -- und der Unterschied ist keine Kleinigkeit:
#
#   * **PI** nimmt ``--thinking <stufe>`` auf der Kommandozeile (gemessen an
#     ``pi --help``: off, minimal, low, medium, high, xhigh, max). Das gilt nur
#     fuer diesen Lauf und laesst nichts zurueck.
#   * **Hermes** nimmt ``--reasoning`` **nur am Hauptbefehl, NICHT an
#     ``hermes acp``** (gemessen an ``hermes acp --help``) -- und genau ``acp``
#     ist der Browserpfad. Die Stufe steht dort in ``agent.reasoning_effort``
#     der ``config.yaml``, die ``HERMES_HOME`` meint
#     (``hermes_constants.resolve_reasoning_config`` liest ausschliesslich
#     ``cfg["agent"]``, kein Schluessel auf oberster Ebene).
#
# Die Namen sind bewusst die des Menschen und nicht die der Werkzeuge: „aus,
# niedrig, hoch, Standard". Was ein Werkzeug daraus macht, steht hier an EINER
# Stelle -- zwei Leitern nebeneinander waeren die naechste Abschrift, die
# auseinanderlaeuft.
DENKSTUFEN = {
    # Schluessel      Anzeige            PI            Hermes
    "std":     {"text": "Standard",  "pi": None,   "hermes": None},
    "aus":     {"text": "aus",       "pi": "off",  "hermes": "none"},
    "niedrig": {"text": "niedrig",   "pi": "low",  "hermes": "low"},
    "hoch":    {"text": "hoch",      "pi": "high", "hermes": "high"},
}
DENK_VORGABE = "std"


def yaml_agent_setzen(text: str, schluessel: str, wert: str) -> str:
    """Einen Schluessel im ``agent:``-Block einer Hermes-``config.yaml`` setzen.

    **Ohne PyYAML** — das liegt nicht im venv des Orchestrators, und eine
    Abhaengigkeit nur fuer eine Zeile waere der falsche Preis. Textuell ist das
    hier vertretbar, weil die Aufgabe eng ist: EIN Schluessel in EINEM
    Block oberster Ebene, und der Block sieht in der ausgelieferten Datei
    gemessen so aus::

        agent:
          max_turns: 500
          reasoning_effort: medium

    Drei Faelle, alle abgedeckt: der Schluessel steht schon im Block (Wert
    ersetzen, Einrueckung behalten), der Block gibt es ohne ihn (einfuegen,
    Einrueckung vom ersten Kind uebernehmen), oder es gibt den Block nicht
    (anhaengen). Ein auskommentierter Schluessel zaehlt NICHT als vorhanden.

    Was hier bewusst NICHT versucht wird: allgemeines YAML zu bearbeiten.
    Kommt eine Datei mit Ankern, Flow-Mappings (``agent: {…}``) oder
    Tabulatoren, faellt die Funktion auf „anhaengen" zurueck — dann steht der
    Schluessel doppelt, und der letzte gewinnt in YAML.
    """
    zeilen = text.splitlines()
    kopf = next((i for i, z in enumerate(zeilen)
                 if z.strip() == "agent:" or z.startswith("agent:")), None)
    # Flow-Mapping (``agent: {…}``) fassen wir nicht an.
    if kopf is not None and zeilen[kopf].split(":", 1)[1].strip():
        kopf = None
    if kopf is None:
        return text.rstrip("\n") + f"\nagent:\n  {schluessel}: {wert}\n"

    # Blockende: die naechste Zeile ohne Einrueckung, die kein Kommentar ist.
    ende = len(zeilen)
    for i in range(kopf + 1, len(zeilen)):
        z = zeilen[i]
        if z.strip() and not z[0].isspace():
            ende = i
            break

    einzug = "  "
    for i in range(kopf + 1, ende):
        z = zeilen[i]
        if not z.strip() or z.lstrip().startswith("#"):
            continue
        einzug = z[:len(z) - len(z.lstrip())]
        if z.lstrip().startswith(schluessel + ":"):
            zeilen[i] = f"{einzug}{schluessel}: {wert}"
            return "\n".join(zeilen) + "\n"
    zeilen.insert(kopf + 1, f"{einzug}{schluessel}: {wert}")
    return "\n".join(zeilen) + "\n"


def denkstufe(wert) -> str:
    """Eine gueltige Stufe -- unbekanntes faellt auf die Vorgabe zurueck.

    Kein Abweisen: eine aeltere Seite schickt gar nichts, und ein Tippfehler
    soll den Start nicht verhindern, sondern den Standard bedeuten.
    """
    w = str(wert or "").strip().lower()
    return w if w in DENKSTUFEN else DENK_VORGABE


# Ringpuffer: damit ein spaet geoeffneter oder neu geladener Browser den Verlauf
# nachbekommt, statt mitten im Satz einzusteigen.
RINGGROESSE = 4000

# Wie viel Text ein einzelnes Werkzeugergebnis in die rechte Spalte traegt. Ein
# ungekuerztes `results`-JSON ist sechsstellig lang und macht die Spalte unlesbar.
MAX_AUSGABE = 4000
MAX_BILDER_JE_ZUG = 12

BILD_ENDUNGEN = (".png", ".jpg", ".jpeg", ".svg", ".webp")


def _suchen(name: str, pfade) -> str | None:
    umgebung = os.environ.get("PATH", "")
    for p in pfade:
        if os.path.isdir(p):
            umgebung = p + os.pathsep + umgebung
    return shutil.which(name, path=umgebung)


def pi_gefunden() -> str | None:
    """Pfad zu ``pi`` -- oder ``None``, dann sagt die Route es ehrlich."""
    return _suchen("pi", PI_PFADE)


def hermes_gefunden() -> str | None:
    """Pfad zu ``hermes`` -- oder ``None``."""
    return _suchen("hermes", HERMES_PFADE)


# ── Welche Modelle es gibt -- und welche davon das Haus verlassen ────────────
#
# Bis hierher bot die Startmaske genau EIN Modell an: ``ema_report.DEFAULT_MODEL``,
# also den lokalen Ollama-Namen. Ein Modell ueber eine API anzugeben ging gar
# nicht -- obwohl ``pi`` es laengst kann: der Aufruf lautet
# ``pi --provider <name> --model <id>``, und die Anbieter stehen in PIs eigener
# ``~/.pi/agent/models.json`` (``baseUrl``, ``api``, ``apiKey``). Fest verdrahtet
# war allein die Zeichenkette ``"ollama"`` an zwei Stellen.
#
# Gelesen wird deshalb **PIs Datei** und keine zweite, hier gepflegte Liste: die
# liefe auseinander, und dann boete die Maske ein Modell an, das ``pi`` nicht
# kennt (oder umgekehrt). Dasselbe Argument wie bei der einen ``SKILL.md`` fuer
# alle Koepfe.
import ema_modelle as _kat

PI_MODELLE = _kat.PI_MODELLE


def _ist_lokal(base_url: str) -> bool:
    """Bleibt dieser Anbieter auf der Maschine? An der ADRESSE gemessen.

    Ein Anbieter darf heissen, wie er will; ob Eingaben die Maschine verlassen,
    entscheidet der Host. Das ist die eine Angabe, die in der Maske stehen muss,
    denn bis hierher galt fuer dieses Repo ausdruecklich „nichts spricht ueber
    localhost hinaus".
    """
    return _kat.ist_lokal(base_url)


def modelle(pfad: str = "", pruefe: bool = True) -> dict:
    """Anbieter und Modelle fuer die Startmaske. Weich fehlschlagend.

    Gerechnet wird in ``ema_modelle.katalog`` -- **eine** Quelle fuer Maske,
    Startskript und ``pi`` selbst. Der Grund steht dort im Modulkopf und ist
    gemessen: ``pi --list-models`` zeigte zwei Modelle, waehrend zwanzig in
    Ollama lagen, und eines der zwei war gar nicht installiert.

    Jeder Eintrag traegt ``schluessel`` NUR als ja/nein -- ein Schluessel
    gehoert nirgends in eine Antwort, die durch den Browser geht -- und ``da``:
    ob es das Modell wirklich gibt.
    """
    k = _kat.katalog(pfad, pruefe_ollama=pruefe)
    return {"ok": k["ok"], "modelle": k["modelle"], "grund": k["grund"],
            "anbieter": k.get("anbieter") or []}


def anbieter_fuer(modell: str, pfad: str = "") -> str:
    """Zu welchem Anbieter gehoert dieses Modell? Vorgabe ``ollama``.

    Ist er im Katalog unbekannt, bleibt es bei ``ollama`` -- dann verhaelt sich
    alles wie vorher, statt mit einem erratenen Anbieter zu starten.
    """
    return _kat.anbieter_fuer(modell, pfad)


# ── Frueheren Laeufen nachgehen ──────────────────────────────────────────────
#
# ``Kopf.sichern()`` schreibt nach JEDEM Zug ein ``protokoll_*.md`` und die
# ``ereignisse_*.jsonl`` -- und bis hierher hat das nie jemand wieder gelesen. Es
# gab keine Route, kein Verb und keinen Knopf, der zurueck in einen alten Lauf
# fuehrt. Fuer den, der davorsitzt, ist "geschrieben, aber unerreichbar" dasselbe
# wie "nicht gespeichert"; genau so wurde es auch berichtet.
#
# Gelesen wird die **JSONL**, nicht die Markdown-Datei: die Markdown ist fuer
# Menschen gesetzt (Ueberschriften, Codebloecke), waehrend die JSONL Ereignis fuer
# Ereignis genau das enthaelt, was der Browser beim ersten Mal verarbeitet hat.
# Aus ihr laesst sich die rechte Spalte Kachel fuer Kachel wieder aufbauen, ohne
# ein zweites Anzeigeverfahren zu schreiben, das mit dem ersten auseinanderlaeuft.

_LAUF_DATEI = re.compile(r"^ereignisse_(\d{8}_\d{6}(?:-\d+)?)\.jsonl$")


def _lauf_lesen_datei(pfad: str) -> list:
    aus = []
    try:
        with open(pfad, encoding="utf-8") as f:
            for zeile in f:
                zeile = zeile.strip()
                if not zeile:
                    continue
                try:
                    aus.append(json.loads(zeile))
                except ValueError:
                    continue          # halbe letzte Zeile nach einem Absturz
    except OSError:
        return []
    return aus


def _lauf_kopfdaten(ereignisse: list) -> dict:
    """Modell, Kopf, Sitzung, Dauer und Umfang -- aus dem Ereignisstrom selbst.

    Nicht aus der Markdown geparst: die ist die abgeleitete Darstellung. Wer die
    Uebersicht aus ihr zoege, muesste ihr Format fuer immer festhalten.
    """
    if not ereignisse:
        return {}
    t0 = ereignisse[0].get("t") or 0.0
    t1 = ereignisse[-1].get("t") or t0
    kopf = {"ereignisse": len(ereignisse),
            "sekunden": round(max(0.0, float(t1) - float(t0)), 1),
            "kacheln": sum(1 for e in ereignisse
                           if e.get("art") in ("ergebnis", "bild")),
            "bilder": sum(1 for e in ereignisse if e.get("art") == "bild"),
            "auftraege": [str(e.get("text", ""))[:160] for e in ereignisse
                          if e.get("art") == "frage"]}
    for e in ereignisse:
        if e.get("art") == "start":
            kopf["kopf"] = e.get("kopf") or ""
            kopf["modell"] = e.get("modell") or ""
            kopf["projekt"] = e.get("projekt") or ""
        elif e.get("art") == "sitzung" and not kopf.get("sitzung"):
            kopf["sitzung"] = e.get("id") or ""
    return kopf


def _lauf_ueberblick(pfad: str) -> dict:
    """Dieselben Kopfdaten, aber OHNE die Datei ganz einzulesen.

    Der Grund ist gemessen: die Mitschrift eines einzigen Laufs vom 04.09. ist
    **9,4 MB mit 140.872 Ereignissen**. Eine Uebersicht, die jeden Lauf jedes
    Projekts vollstaendig durch ``json.loads`` schickt, laedt beim Oeffnen der
    Liste hunderte Megabyte -- fuer eine Tabelle mit fuenf Spalten.

    Darum ein Durchgang Zeile fuer Zeile, und entpackt wird nur, was die Zeile
    ueber ihren Wortlaut schon als interessant ausweist. Der Rest wird gezaehlt.
    """
    daten = {"ereignisse": 0, "kacheln": 0, "bilder": 0, "auftraege": [],
             "kopf": "", "modell": "", "sitzung": "", "sekunden": 0.0}
    erste_t = letzte_t = None
    try:
        with open(pfad, encoding="utf-8", errors="replace") as f:
            for zeile in f:
                if not zeile.strip():
                    continue
                daten["ereignisse"] += 1
                if '"art": "ergebnis"' in zeile:
                    daten["kacheln"] += 1
                elif '"art": "bild"' in zeile:
                    daten["kacheln"] += 1
                    daten["bilder"] += 1
                elif ('"art": "frage"' in zeile or '"art": "start"' in zeile
                        or '"art": "sitzung"' in zeile):
                    try:
                        e = json.loads(zeile)
                    except ValueError:
                        continue
                    art = e.get("art")
                    if art == "frage":
                        daten["auftraege"].append(str(e.get("text", ""))[:160])
                    elif art == "start":
                        daten["kopf"] = e.get("kopf") or ""
                        daten["modell"] = e.get("modell") or ""
                        daten["projekt"] = e.get("projekt") or ""
                    elif art == "sitzung" and not daten["sitzung"]:
                        daten["sitzung"] = e.get("id") or ""
                # Die Zeitmarke ohne Entpacken: sie steht als ``"t": …`` in jeder
                # Zeile, und der Schnitt darauf ist ein Vielfaches billiger als
                # das Auspacken des ganzen Satzes.
                k = zeile.find('"t":')
                if k >= 0:
                    try:
                        letzte_t = float(zeile[k + 4:].split(",")[0].strip("} \n"))
                        if erste_t is None:
                            erste_t = letzte_t
                    except ValueError:
                        pass
    except OSError:
        return daten
    if erste_t is not None and letzte_t is not None:
        daten["sekunden"] = round(max(0.0, letzte_t - erste_t), 1)
    return daten


def laeufe_im_ordner(ordner: str, projekt: str = "") -> list:
    """Die Laeufe eines ``agent/``-Ordners, neueste zuerst."""
    if not os.path.isdir(ordner):
        return []
    aus = []
    for name in sorted(os.listdir(ordner), reverse=True):
        m = _LAUF_DATEI.match(name)
        if not m:
            continue
        marke = m.group(1)
        pfad = os.path.join(ordner, name)
        eintrag = {"marke": marke, "projekt": projekt, "ordner": ordner,
                   "jsonl": pfad, "bytes": os.path.getsize(pfad),
                   "protokoll": os.path.join(ordner, f"protokoll_{marke}.md")
                   if os.path.isfile(os.path.join(ordner, f"protokoll_{marke}.md"))
                   else "",
                   "kopf": "", "modell": "", "sitzung": ""}
        eintrag.update(_lauf_ueberblick(pfad))
        eintrag["projekt"] = projekt or eintrag.get("projekt") or ""
        aus.append(eintrag)
    return aus


def laeufe_liste(max_n: int = 60) -> list:
    """Alle Agentenlaeufe -- die projektgebundenen UND die freien.

    Die freien tragen ``projekt: ""``. Sie gehen sonst verloren: wer ohne
    Bindung startet, um etwas Neues zu entwerfen, macht dabei oft gerade die
    Rechnung, auf die er spaeter zurueckkommen will.
    """
    aus = []
    try:
        eintraege = os.listdir(PROJEKTE)
    except OSError:
        return []
    for name in eintraege:
        if name.startswith("_"):
            continue
        aus += laeufe_im_ordner(os.path.join(PROJEKTE, name, "agent"), name)
    if os.path.isdir(FREIE_LAEUFE):
        for name in os.listdir(FREIE_LAEUFE):
            aus += laeufe_im_ordner(os.path.join(FREIE_LAEUFE, name), "")
    aus.sort(key=lambda e: e["marke"], reverse=True)
    return aus[:max_n]


def lauf_lesen(projekt: str, marke: str,
               max_ereignisse: int = RINGGROESSE) -> dict:
    """Einen einzelnen Lauf zurueckholen -- Kopfdaten und Ereignisse.

    ``projekt`` und ``marke`` werden gegen die Formen geprueft, die sie haben
    duerfen, und der fertige Pfad muss unter ``PROJEKTE`` liegen. Sonst waere
    dies eine Route, die jede Datei des Rechners ausliefert: die Kennungen kommen
    aus einer URL.
    """
    if not re.fullmatch(r"\d{8}_\d{6}(?:-\d+)?", str(marke or "")):
        return {"ok": False, "grund": "unzulaessige Laufkennung"}
    if projekt and not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", str(projekt)):
        return {"ok": False, "grund": "unzulaessige Projektkennung"}
    ordner = (os.path.join(PROJEKTE, projekt, "agent") if projekt
              else os.path.join(FREIE_LAEUFE, marke))
    ordner = os.path.realpath(ordner)
    if not ordner.startswith(os.path.realpath(PROJEKTE) + os.sep):
        return {"ok": False, "grund": "Pfad ausserhalb der Projektablage"}
    pfad = os.path.join(ordner, f"ereignisse_{marke}.jsonl")
    if not os.path.isfile(pfad):
        return {"ok": False, "grund": f"Kein Lauf {marke} in {ordner}"}
    ereignisse = _lauf_lesen_datei(pfad)
    md = os.path.join(ordner, f"protokoll_{marke}.md")
    # Gedeckelt wie der laufende Strom. Ein Lauf mit 140.872 Ereignissen -- so
    # einer liegt hier -- waere als eine JSON-Antwort 9 MB, und der Browser baute
    # daraus 140.872 Knoten, waehrend er denselben Verlauf im laufenden Betrieb
    # auf RINGGROESSE beschneidet. Beschnitten wird VORNE: das Ende eines Laufs
    # ist das, worauf man zurueckkommt.
    voll = len(ereignisse)
    if max_ereignisse and voll > max_ereignisse:
        ereignisse = ereignisse[-max_ereignisse:]
    return {"ok": True, "marke": marke, "projekt": projekt, "ordner": ordner,
            "protokoll": md if os.path.isfile(md) else "",
            **_lauf_kopfdaten(ereignisse),
            "ereignisse": voll, "gekuerzt": voll > len(ereignisse),
            "ereignisse_liste": ereignisse}


def _umgebung(pfade=PI_PFADE) -> dict:
    env = dict(os.environ)
    zusatz = [p for p in pfade if os.path.isdir(p)]
    env["PATH"] = os.pathsep.join(zusatz + [env.get("PATH", "")])
    return env


def bilder_im_projekt(pid: str) -> list:
    """Alle Bilder EINES Projekts -- ``charts/`` und ``cad_images/``, aeltestes
    zuerst.

    Ueber die Datei-Aenderungszeit und nicht ueber den Werkzeugausgabetext:
    welche Bilder ein Lauf erzeugt, steht dort naemlich gar nicht drin -- die
    Pipeline schreibt sie nebenbei dorthin. Wer sie aus dem Text klauben wollte,
    muesste jede Stufe einzeln kennen.

    Steht hier und nicht in ``Kopf``, weil auch ``ema_beitrag`` die Bilder eines
    Projekts braucht: zwei Suchen waeren zwei Vorstellungen davon, was ein Bild
    dieses Projekts ist.
    """
    aus = []
    pdir = os.path.join(PROJEKTE, str(pid))
    for unter in ("charts", "cad_images"):
        d = os.path.join(pdir, unter)
        if not os.path.isdir(d):
            continue
        try:
            namen = os.listdir(d)
        except OSError:
            continue
        for name in namen:
            if not name.lower().endswith(BILD_ENDUNGEN):
                continue
            voll = os.path.join(d, name)
            try:
                mt = os.path.getmtime(voll)
            except OSError:
                continue
            aus.append({"projekt": str(pid), "unter": unter, "datei": name,
                        "pfad": voll, "mtime": mt})
    aus.sort(key=lambda b: b["mtime"])
    return aus


def stuecke_aus_marken(marken: list, vor_s: float, nach_s: float,
                       verschmelzen_s: float) -> list:
    """Marken zu Stuecken ``[ab, bis, [marken]]`` zusammenfassen.

    Eine Liste von Zeitpunkten ist noch keine Arbeit, die jemand gerne von Hand
    macht. Benachbarte Marken werden mit Vor- und Nachlauf zu EINEM Stueck --
    daraus entsteht sowohl das ``schnitt.sh`` neben der Aufnahme als auch der
    Vorschlag, welche Sekunden ein Reel zeigen sollte. Beides aus derselben
    Funktion, sonst schneidet das Skript etwas anderes als der Vorschlag zeigt.
    """
    stuecke: list = []
    for m in sorted(marken, key=lambda x: x["s"]):
        ab = max(0.0, m["s"] - vor_s)
        bis = m["s"] + nach_s
        if stuecke and ab - stuecke[-1][1] <= verschmelzen_s:
            stuecke[-1][1] = max(stuecke[-1][1], bis)
            stuecke[-1][2].append(m)
        else:
            stuecke.append([ab, bis, [m]])
    return stuecke


def _zerlegen(inhalt: str) -> list:
    """Den Inhalt einer ``role='tool'``-Zeile in die einzelnen Ergebnisse zerlegen.

    Eine Zeile traegt **nicht immer genau ein** JSON-Objekt: gemessen enthaelt
    sie auch mehrere HINTEREINANDER geschriebene (``json.loads`` scheitert dort
    mit „Extra data: line 3 column 1"). Das passiert, wenn das Modell mehrere
    Werkzeuge in einem Zug aufruft -- also genau in dem Fall, um dessentwillen
    hier ueberhaupt nachgelesen wird. Ein einzelnes ``loads`` haette dann die
    rohe Huelle angezeigt statt der drei Ergebnisse darin.

    Nutzlast ist ``output`` (Terminal) bzw. ``content`` (Dateilesen); was sich
    gar nicht lesen laesst, wird roh durchgereicht statt verschluckt.
    """
    inhalt = inhalt.strip()
    if not inhalt:
        return []
    leser, aus, i = json.JSONDecoder(), [], 0
    while i < len(inhalt):
        try:
            d, ende = leser.raw_decode(inhalt, i)
        except ValueError:
            break
        if isinstance(d, dict):
            stueck = d.get("output")
            if stueck is None:
                stueck = d.get("content")
            fehler = str(d.get("error") or "").strip()
            text = str(stueck if stueck is not None else d)
            if fehler:
                text = (text + "\n" if text else "") + f"FEHLER: {fehler}"
            code = d.get("exit_code")
            if code not in (None, 0):
                text += f"\n(Exit {code})"
            aus.append(text)
        else:
            aus.append(str(d))
        i = ende
        while i < len(inhalt) and inhalt[i] in " \t\r\n":
            i += 1
    # Was hinter dem letzten Objekt steht, ist KEIN weiteres Ergebnis: gemessen
    # haengt Hermes dort Kontext an, den es dem Modell mitgibt (etwa
    # „[Subdirectory context discovered: …]" samt ganzer CLAUDE.md, 8.000
    # Zeichen). In die Ergebniskachel gehoert das nicht -- sie zeigt, was das
    # WERKZEUG ausgegeben hat. Verschluckt wird es trotzdem nicht: eine Zeile
    # sagt, dass da noch etwas war und wie viel.
    if aus and i < len(inhalt) and inhalt[i:].strip():
        aus[-1] += (f"\n\n[+{len(inhalt) - i} Zeichen Kontext, die Hermes dem "
                    f"Modell angehaengt hat — kein Werkzeugergebnis]")
    return aus or [inhalt]


class Kopf:
    """Ein laufender Agentenprozess samt Ereignisstrom -- ohne sein Protokoll.

    Hier steht alles, was BEIDE Agentenkoepfe gleich machen: Ringpuffer und
    anhaengende Mitschrift, neue Bilder aus dem Projektordner, Protokoll,
    Zielordner, Zwischenrufe, Projektakte, Zustand. Was sich unterscheidet --
    Aufrufform, Drahtprotokoll, Sitzungsliste -- steht in den beiden
    Unterklassen ``PiKopf`` und ``HermesKopf``, jede an EINER Stelle.

    Der Grund fuer diese Aufteilung ist derselbe wie beim Skill: PI und Hermes
    lesen EINE ``SKILL.md``, keine Kopie. Eine zweite ``ema_agent.py`` fuer
    Hermes waere anfangs identisch und nach dem dritten Fehlerbericht nicht mehr
    -- und dann verhalten sich zwei Reiter unterschiedlich, ohne dass jemand
    sagen koennte, warum.

    Bewusst EIN Lauf je Kopf (wie die uebrigen Zustands-Dicts in ``server.py``):
    zwei gleichzeitige Agenten desselben Kopfes wuerden sich um dasselbe
    Projektverzeichnis und denselben Ollama-Speicher streiten, und im Video will
    man ohnehin einen.
    """

    NAME = "?"                 # Kennung in Routen und Oberflaeche
    LABEL = "?"                # Klartext fuer den Menschen
    PFADE = PI_PFADE           # wo das Programm gesucht wird
    KANN_SYSTEMZUSATZ = True   # eigener Systemzusatz beim Aufruf moeglich?

    # ── Was die Unterklassen ausfuellen ─────────────────────────────────────
    def programm(self) -> str | None:
        raise NotImplementedError

    def _fehlt_text(self) -> str:
        raise NotImplementedError

    def _befehl(self, prog: str, modell: str, sitzung: str,
                system_zusatz: str) -> list:
        raise NotImplementedError

    def _stderr_ziel(self):
        """PI mischt seine Klartextzeilen in stdout; Hermes schreibt dorthin
        reines JSON-RPC und seine Protokollzeilen nach stderr. Wer das
        zusammenlegt, zerschiesst bei Hermes den Strom."""
        return subprocess.STDOUT

    def _nach_start(self, modell: str, sitzung: str, system_zusatz: str) -> dict:
        """Nach dem Aufruf, vor der ersten Frage. PI ist sofort bereit; ACP
        braucht erst ``initialize`` und ``session/new``."""
        return {"ok": True}

    def _lesen(self) -> None:
        raise NotImplementedError

    def _prompt_senden(self, text: str) -> None:
        raise NotImplementedError

    def sitzungen(self, n: int = 8) -> list:
        return []

    def _umfeld(self) -> dict:
        return _umgebung(self.PFADE)

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.ring: list = []
        self.hoerer: list = []            # offene Browser-Stroeme
        self.sperre = threading.Lock()
        self.laeuft = False
        self.beschaeftigt = False         # zwischen Prompt und agent_settled
        self.projekt = ""
        self.modell = ""
        # Die Denkstufe des LAUFS (Einstellung) -- nicht zu verwechseln mit dem
        # Ereignis "denken", das den Denk-STROM traegt.
        self.denk_stufe = DENK_VORGABE
        self.anbieter = "ollama"
        self.lokal = True
        self.sitzung = ""
        self.start_ts = 0.0
        self._bild_marke = 0.0
        self._gesehen: set = set()
        self._offen: list = []            # vom Deckel zurueckgehaltene Bilder
        self.hinweise: list = []          # Zwischenrufe, die auf ihren Zug warten
        self.fehler = ""
        self._fehler_zug = False          # Fehler je Zug nur einmal melden
        self._nr = 0                      # fortlaufend, UNABHAENGIG vom Ring
        self.ordner = ""                  # steht mit dem Start fest
        self._ordner_fuer = None          # fuer welches Projekt er gilt
        self._mit = None                  # offene Mitschrift (ereignisse.jsonl)
        # Wann zuletzt IRGENDETWAS aus dem Agenten kam. Ohne diese Marke ist ein
        # haengender Zug nicht von einem langen zu unterscheiden -- und genau
        # das ist passiert: Hermes hat einen Zug nie beendet, ``beschaeftigt``
        # blieb stehen, die Seite meldete stur "arbeitet noch", und es gab
        # keinen Weg zurueck ausser den Agenten zu beenden.
        self.letztes_ts = 0.0
        self.zug_ab = 0.0                 # seit wann dieser Zug laeuft
        # Welches Werkzeug bei DIESEM Start galt. Aendert der Agent unterwegs eine
        # Physikdatei, rechnet er ab da mit einem anderen Werkzeug als dem, mit
        # dem der Lauf begonnen hat -- und das gehoert gesagt, waehrend jemand
        # hinsieht. Siehe ema_werkzeugstand.py.
        self._werkzeug0: dict = {}
        self._werkzeug_gemeldet: list = []

    # ── Ereignisse verteilen ────────────────────────────────────────────────
    def _sende(self, art: str, **felder) -> None:
        self.letztes_ts = time.time()
        with self.sperre:
            # Die Nummer zaehlt DURCH und ist nicht die Stelle im Ring: sobald der
            # Ring das erste Mal ueberlaeuft, waere die Stelle nicht mehr eindeutig,
            # und ein wieder anknuepfender Browser bekaeme mit ``?ab=`` entweder
            # dasselbe zweimal oder ein Loch.
            self._nr += 1
            satz = {"i": self._nr, "art": art, "t": round(time.time(), 3), **felder}
            self.ring.append(satz)
            if len(self.ring) > RINGGROESSE:
                del self.ring[:len(self.ring) - RINGGROESSE]
            self._mitschreiben(satz)
            tot = []
            for q in self.hoerer:
                try:
                    q.put_nowait(satz)
                except queue.Full:
                    tot.append(q)
            for q in tot:
                self.hoerer.remove(q)

    def anmelden(self, ab: int = 0) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=8000)
        with self.sperre:
            for satz in (x for x in self.ring if x["i"] > ab):
                try:
                    q.put_nowait(satz)
                except queue.Full:
                    break
            self.hoerer.append(q)
        return q

    def abmelden(self, q: queue.Queue) -> None:
        with self.sperre:
            if q in self.hoerer:
                self.hoerer.remove(q)

    # ── Neue Bilder finden ──────────────────────────────────────────────────
    def _neue_bilder(self, alle: bool = False) -> list:
        """Bilder, die seit der letzten Schau entstanden oder sich geaendert haben.

        Ueber die Datei-Aenderungszeit und nicht ueber den Werkzeugausgabetext:
        welche Bilder ein Lauf erzeugt, steht dort naemlich gar nicht drin -- die
        Pipeline schreibt sie nebenbei nach ``charts/`` und ``cad_images/``. Wer
        sie aus dem Text klauben wollte, muesste jede Stufe einzeln kennen.
        """
        aus = []
        try:
            for pid in os.listdir(PROJEKTE):
                if pid.startswith("_") or not os.path.isdir(
                        os.path.join(PROJEKTE, pid)):
                    continue
                for b in bilder_im_projekt(pid):
                    if b["mtime"] <= self._bild_marke:
                        continue
                    schluessel = (b["pfad"], round(b["mtime"], 2))
                    if schluessel in self._gesehen:
                        continue
                    self._gesehen.add(schluessel)
                    aus.append({"projekt": pid, "unter": b["unter"],
                                "datei": b["datei"], "mtime": b["mtime"]})
        except OSError:
            aus = []
        # Der Deckel begrenzt, wie viele Bilder AUF EINMAL nach rechts gehen --
        # er darf sie nicht verschlucken. Vorher wurden die aeltesten
        # weggeschnitten und waren damit endgueltig weg: die Marke ruecke ueber
        # sie hinweg, und ``_gesehen`` haelt sie ohnehin fuer erledigt. Eine
        # fertige Pipeline schreibt ihre Diagramme in wenigen Sekunden -- genau
        # der Fall, in dem der Deckel greift.
        aus = self._offen + aus
        aus.sort(key=lambda b: b["mtime"])
        if alle or len(aus) <= MAX_BILDER_JE_ZUG:
            self._offen = []
            return aus
        self._offen = aus[MAX_BILDER_JE_ZUG:]
        return aus[:MAX_BILDER_JE_ZUG]

    def _neue_rechnungen(self) -> list:
        """Abgelegte Verbergebnisse, die seit der letzten Schau entstanden sind.

        Der zweite Weg in die rechte Spalte -- und der belastbarere.

        Der erste Weg fuehrt ueber den Agentenkopf: er meldet sein
        Werkzeugergebnis, wir zeigen es. Bei Hermes ist dieser Weg **gemessen
        unterbrochen**: ruft er in einem Zug MEHRERE Werkzeuge auf, schickt
        ``hermes acp`` zwar je ein ``tool_call``, aber **kein einziges**
        ``tool_call_update`` -- die Ergebnisse kommen beim Klienten nie an.
        Nachgestellt am 04.09. mit ``hermes acp`` v0.20.5: ein Werkzeug im Zug ->
        ``tool_call`` UND ``tool_call_update {status: completed}``; drei
        Werkzeuge im Zug -> drei ``tool_call``, null Updates. Der Lauf vom
        selben Tag zeigt genau das: 1.562 Ereignisse, 3 Werkzeugaufrufe, 0
        Ergebnisse, rechte Spalte leer.

        Der zweite Weg geht nicht ueber den Kopf, sondern ueber die **Platte**:
        was ``cae_cli.py`` in ``<projekt>/rechnungen/`` ablegt, wird hier
        gefunden -- genau wie die Bilder in ``charts/``. Damit haengt das, was
        der Betrachter sieht, nicht mehr daran, ob ein Agentenprogramm sein
        Ergebnis korrekt meldet. Es haengt daran, ob gerechnet wurde.
        """
        aus = []
        try:
            for pid in os.listdir(PROJEKTE):
                d = os.path.join(PROJEKTE, pid, "rechnungen")
                if pid.startswith("_") or not os.path.isdir(d):
                    continue
                for name in os.listdir(d):
                    if not name.endswith(".txt"):
                        continue
                    voll = os.path.join(d, name)
                    try:
                        mt = os.path.getmtime(voll)
                    except OSError:
                        continue
                    if mt <= self._bild_marke:
                        continue
                    schluessel = (voll, round(mt, 2))
                    if schluessel in self._gesehen:
                        continue
                    self._gesehen.add(schluessel)
                    aus.append({"projekt": pid, "datei": name, "pfad": voll,
                                "mtime": mt})
        except OSError:
            return []
        aus.sort(key=lambda r: r["mtime"])
        return aus

    # ── Der Werkzeugstand ───────────────────────────────────────────────────
    def werkzeug(self) -> dict:
        """Womit rechnet dieser Lauf -- und ist es noch dasselbe wie beim Start?

        Laeuft kein Kopf, gibt es keinen Startstand, gegen den zu vergleichen
        waere; dann ist die Abweichung die gegen ``git HEAD``. Beides ist
        dieselbe Frage: stehen diese Zahlen auf dem Werkzeug, das im Baum steht?
        """
        jetzt = ema_werkzeugstand.stand()
        # ``getattr``, weil ein Kopf auch ohne ``__init__`` entstehen kann (die
        # Pruefungen bauen ihn mit ``__new__`` und setzen nur, was sie brauchen).
        # Ein AttributeError waere hier der teuerste Weg, "kein Startstand" zu
        # sagen.
        start = getattr(self, "_werkzeug0", None)
        if start:
            geaendert = ema_werkzeugstand.abweichung(start, jetzt)
            grund = "seit dem Start dieses Laufs"
        else:
            geaendert = list(jetzt.get("schmutzig") or [])
            grund = "gegenüber git HEAD"
        return {"hash": jetzt["hash"], "git": jetzt.get("git"),
                "schmutzig": jetzt.get("schmutzig") or [],
                "abweichend": bool(geaendert), "geaendert": geaendert,
                "grund": grund, "kurz": ema_werkzeugstand.kurz(jetzt)}

    def _werkzeug_pruefen(self) -> None:
        """Aendert sich das Werkzeug mitten im Lauf, steht das im Strom.

        Nicht als Sperre -- verhindern laesst sich das nicht (s. Modulkopf von
        ``ema_werkzeugstand``). Aber JEDE Datei wird genau einmal gemeldet, in
        dem Augenblick, in dem der Mensch ohnehin auf die Seite sieht, und der
        Hinweis steht danach im ``protokoll_*.md`` dieses Laufs.
        """
        start = getattr(self, "_werkzeug0", None)     # s. werkzeug()
        if not start:
            return
        neu = ema_werkzeugstand.abweichung(start, ema_werkzeugstand.stand())
        gemeldet = getattr(self, "_werkzeug_gemeldet", [])
        offen = [n for n in neu if n not in gemeldet]
        if not offen:
            return
        self._werkzeug_gemeldet = gemeldet + offen
        self._sende("hinweis", text=(
            "🔧 Werkzeug während des Laufs geändert: " + ", ".join(offen) +
            " — Zahlen aus diesem Lauf stammen ab hier aus einem anderen "
            "Werkzeug als die davor."))

    def _rechnungen_melden(self) -> None:
        # Zuerst: rechnet noch dasselbe Werkzeug wie beim Start? Der Zugwechsel
        # ist der richtige Augenblick dafuer -- genau hier landen die Zahlen.
        self._werkzeug_pruefen()
        for r in self._neue_rechnungen():
            try:
                with open(r["pfad"], encoding="utf-8") as f:
                    roh = f.read()
            except OSError:
                continue
            # Der Kopf der Datei (``# verb — Zeitpunkt``) steht schon in der
            # Kachelzeile; im Rumpf waere er nur doppelt.
            text = "\n".join(z for z in roh.splitlines()
                              if not z.startswith("#")).strip()
            verb = r["datei"].split("_", 2)[-1][:-4]
            self._sende("ergebnis", name=verb, fehler="ABGELEHNT" in roh
                        or "verletzt" in roh.split("\n\n")[0],
                        text=text[:MAX_AUSGABE],
                        gekuerzt=len(text) > MAX_AUSGABE, voll=len(text),
                        ablage=os.path.join(r["projekt"], "rechnungen",
                                            r["datei"]))
            self._bild_marke = max(self._bild_marke, r["mtime"])

    def _bilder_melden(self, alle: bool = False) -> None:
        neue = self._neue_bilder(alle=alle)
        self._bild_marke = max([b["mtime"] for b in neue] + [self._bild_marke])
        for b in neue:
            self._sende("bild", projekt=b["projekt"], unter=b["unter"],
                        datei=b["datei"])

    # ── Der Lesefaden ───────────────────────────────────────────────────────
    # ── Steuerung ───────────────────────────────────────────────────────────
    def starten(self, modell: str, projekt: str = "", sitzung: str = "",
                system_zusatz: str = "", denken: str = DENK_VORGABE) -> dict:
        if self.laeuft:
            return {"ok": False, "grund": f"Es laeuft bereits ein {self.LABEL}."}
        prog = self.programm()
        if not prog:
            return {"ok": False, "grund": self._fehlt_text()}

        self.ring = []
        self._gesehen = set()
        self._bild_marke = time.time()
        self.fehler = ""
        self.projekt = projekt
        self.modell = modell
        # Die Denkstufe steht VOR `_befehl` und `_umfeld` fest: PI haengt sie an
        # die Kommandozeile, Hermes braucht sie schon beim Aufbau seines Heims.
        self.denk_stufe = denkstufe(denken)
        # Womit gerechnet wurde, gehoert zum Ergebnis. Ein Lauf gegen ein
        # API-Modell ist nicht derselbe Lauf wie einer gegen das lokale -- und
        # ein blosser Modellname sagt nicht, ob dabei Daten das Haus verlassen
        # haben. Beides steht deshalb im Zustand, im Protokoll und im Strom.
        self.anbieter = anbieter_fuer(modell)
        self.lokal = next((m["lokal"] for m in modelle().get("modelle") or []
                           if m["modell"] == modell), True)
        self.sitzung = "" if sitzung in ("", "weiter") else sitzung
        self.start_ts = time.time()
        # Der Ordner steht mit dem Start fest, und die Projektakte wird VOR dem
        # Aufruf geschrieben: Hermes liest sie beim Hochfahren aus dem
        # Arbeitsverzeichnis, und was danach entstuende, saehe er nicht mehr.
        self.ordner = ""
        self._ordner_fuer = None
        self._nr = 0
        ordner = self.zielordner()
        self._mitschrift_schliessen()
        self._mitschrift_oeffnen()
        akte = self.projektakte_schreiben(system_zusatz)
        self._werkzeug0 = ema_werkzeugstand.stand()
        self._werkzeug_gemeldet = []

        befehl = self._befehl(prog, modell, sitzung, system_zusatz)
        try:
            self.proc = subprocess.Popen(
                befehl, cwd=WURZEL, env=self._umfeld(),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=self._stderr_ziel(), text=True, bufsize=1)
        except OSError as e:
            self.fehler = f"{type(e).__name__}: {e}"
            return {"ok": False, "grund": self.fehler}
        self.laeuft = True
        threading.Thread(target=self._lesen, daemon=True).start()
        self._sende("start", modell=modell, anbieter=self.anbieter,
                    lokal=self.lokal, projekt=projekt, kopf=self.NAME,
                    denken=self.denk_stufe,
                    befehl=" ".join(befehl), ordner=ordner, akte=akte,
                    werkzeug=ema_werkzeugstand.kurz(self._werkzeug0))
        bereit = self._nach_start(modell, sitzung, system_zusatz)
        if not bereit.get("ok"):
            self.fehler = str(bereit.get("grund", ""))
            self._sende("fehler", text=self.fehler[:400])
            self.stoppen()
            return bereit
        return {"ok": True, "modell": modell, "anbieter": self.anbieter,
                "lokal": self.lokal, "projekt": projekt,
                "kopf": self.NAME, "ordner": ordner}

    def fragen(self, text: str) -> dict:
        if not self.laeuft or not self.proc or not self.proc.stdin:
            return {"ok": False, "grund": "Es laeuft kein Agent."}
        if self.beschaeftigt:
            return {"ok": False, "grund": "Der Agent arbeitet noch."}
        self.beschaeftigt = True
        self.zug_ab = time.time()
        self._sende("frage", text=text)
        try:
            self._prompt_senden(text)
        except (BrokenPipeError, OSError) as e:
            self.beschaeftigt = False
            return {"ok": False, "grund": f"{type(e).__name__}: {e}"}
        return {"ok": True}

    def freigeben(self) -> dict:
        """Die Zugsperre loesen, ohne den Agenten zu beenden.

        Der Notausgang aus einem Zug, der nie endet. Gemessener Fall: Hermes hat
        auf ``session/prompt`` keine Antwort mehr geschickt -- kein Text, kein
        Werkzeug, kein Fehler. Damit blieb ``beschaeftigt`` stehen, ``fragen()``
        wies jede weitere Eingabe mit "Der Agent arbeitet noch" ab, und der
        einzige Ausweg war, den ganzen Lauf zu beenden und die Sitzung zu
        verlieren.

        Was das NICHT tut: den Agenten anhalten. Der Prozess laeuft weiter, und
        wenn doch noch eine Antwort kommt, erscheint sie im Strom. Das ist der
        Preis und er wird auch so gesagt -- ein stiller Neustart des Zuges waere
        schlimmer, weil dann zwei Zuege nebeneinander liefen, ohne dass es
        jemand wuesste.
        """
        if not self.laeuft:
            return {"ok": False, "grund": "Es laeuft kein Agent."}
        if not self.beschaeftigt:
            return {"ok": True, "war_gesperrt": False}
        still = round(time.time() - (self.letztes_ts or self.zug_ab or time.time()), 1)
        self.beschaeftigt = False
        self._sende("fehler",
                    text=(f"Zugsperre von Hand geloest — der Agent hat {still:.0f} s "
                          f"lang nichts mehr gemeldet und den Zug nie beendet. Er "
                          f"laeuft weiter; kommt doch noch eine Antwort, erscheint "
                          f"sie hier."))
        self._sende("bereit", grund="freigegeben", marken=None)
        return {"ok": True, "war_gesperrt": True, "still_sek": still}

    def stoppen(self) -> dict:
        if not self.proc:
            return {"ok": True}
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:                                    # noqa: BLE001
            try:
                self.proc.kill()
            except Exception:                                # noqa: BLE001
                pass
        self.laeuft = False
        self.beschaeftigt = False
        self._sichern_still()
        self._mitschrift_schliessen()
        return {"ok": True}

    # ── Zwischenrufe waehrend eines Zuges ───────────────────────────────────
    #
    # PI nimmt waehrend eines laufenden Zuges keinen zweiten Prompt an -- ``fragen``
    # weist das ab, und das ist richtig so. Wer aber zusieht, wie der Agent zwanzig
    # Minuten in eine Richtung laeuft, die er nicht will, soll das SAGEN koennen,
    # ohne den Lauf abzubrechen und ohne den Moment abzupassen, in dem der Zug
    # endet. Der Zwischenruf wird deshalb gemerkt und am naechsten Zugende von
    # selbst uebergeben. Gesammelt, nicht einzeln: drei Rufe waehrend eines Zuges
    # sind ein Gedanke, keine drei Auftraege.
    def merken(self, text: str) -> dict:
        text = str(text).strip()
        if not text:
            return {"ok": False, "grund": "leerer Hinweis"}
        if not self.laeuft:
            return {"ok": False, "grund": "Es laeuft kein Agent."}
        if not self.beschaeftigt:
            return self.fragen(text)      # der Agent wartet ohnehin -- direkt hin
        with self.sperre:
            self.hinweise.append(text)
            wieviele = len(self.hinweise)
        self._sende("gemerkt", text=text, offen=wieviele)
        return {"ok": True, "gemerkt": True, "offen": wieviele}

    def _hinweise_uebergeben(self) -> None:
        with self.sperre:
            offen, self.hinweise = self.hinweise, []
        if not offen:
            return
        text = ("Zwischenruf waehrend des letzten Zuges (vom Menschen, hoeher "
                "gewichtet als der urspruengliche Auftrag):\n"
                + "\n".join(f"- {t}" for t in offen))
        self.fragen(text)

    # ── Den Lauf auf die Platte ─────────────────────────────────────────────
    def projektakte_schreiben(self, system_zusatz: str = "") -> str:
        """``AGENTS.projekt.md`` in der Repo-Wurzel neu schreiben.

        Warum das hier stehen MUSS -- gemessener Befund
        ------------------------------------------------

        PI liest beim Start ``AGENTS.md`` UND ``AGENTS.projekt.md`` aus dem
        Arbeitsverzeichnis. Geschrieben hat die zweite Datei bisher **nur**
        ``start_agent.sh``, und auch das nur, **wenn ein Projekt gebunden war**.
        Daraus folgten zwei Wege, auf denen ein Agent an einem alten Entwurf
        haengen blieb, ohne dass irgendetwas widersprach:

        * **Der Browser-Agent schrieb sie nie.** Jeder Lauf ueber ``/agent``
          las, was der Terminalkopf zuletzt hinterlassen hatte -- gemessen am
          03.09. ein Flugzeugantrieb vom 02.09., ueberschrieben mit
          „Aktuelles Projekt".
        * **Ohne Bindung blieb die alte Datei liegen.** Wer ausdruecklich OHNE
          Projekt startete, um etwas Neues zu entwerfen, bekam die alte Akte als
          seine eigene serviert.

        Eine Datei, die „Aktuelles Projekt" ueberschrieben ist und ein zwei Tage
        altes Fremdprojekt beschreibt, ist schlimmer als gar keine: das Modell
        hat keinen Anlass, an ihr zu zweifeln. Deshalb wird sie bei JEDEM Start
        geschrieben -- auch, und gerade, wenn es kein Projekt gibt.
        """
        pfad = os.path.join(WURZEL, "AGENTS.projekt.md")
        kopf = ["# Aktuelles Projekt — ERZEUGT beim Agentenstart, nicht von Hand aendern",
                "",
                "Diese Datei wird bei JEDEM Agentenstart neu geschrieben — auch wenn",
                "kein Projekt gebunden ist. Die Regeln stehen in AGENTS.md; hier stehen",
                "nur die Fakten des Laufs, der gerade beginnt.",
                "",
                f"- Stand: {time.strftime('%d.%m.%Y %H:%M')}",
                f"- Agentenkopf: {self.LABEL} im Browser (`/agent?kopf={self.NAME}`)",
]
        if not self.projekt:
            kopf += [
                "- Projekt: **keines gebunden**",
                "",
                "**Es gibt kein aktuelles Projekt.** Was in frueheren Laeufen entworfen",
                "wurde, ist fuer diese Aufgabe keine Vorgabe und keine Vorlage. Eine neue",
                "Auslegung beginnt mit",
                "`python3 cae_orchestrator/cae_cli.py aufgabe \"<Aufgabe>\"` und danach",
                "`paarvergleich --frisch` — NICHT mit `--from-project last`.",
            ]
        else:
            ordner = os.path.join(PROJEKTE, self.projekt)
            # Ablageort ODER Vorgabe -- der Unterschied entscheidet, ob die
            # Geometrie zu uebernehmen oder zu ignorieren ist, und beides
            # falschherum zu sagen ist gleich teuer. Die Marke steht in
            # ``project.json`` (``design.vorgabe``) und wird gesetzt, wenn
            # jemand im Designer vorzeichnet und ausdruecklich uebergibt.
            vorgabe = False
            try:
                with open(os.path.join(ordner, "project.json"),
                          encoding="utf-8") as f:
                    vorgabe = bool((json.load(f).get("design") or {}).get("vorgabe"))
            except (OSError, ValueError):
                pass
            kopf += [f"- Kennung: `{self.projekt}`",
                     f"- Verzeichnis: `{ordner}`",
                     ""]
            kopf += ([
                "In diesem Projekt liegt eine **von Hand vorgezeichnete Geometrie**,",
                "die ausdruecklich als STARTPUNKT uebergeben wurde. Fang damit an.",
                "Aendern darfst du sie -- sag dann aber, WAS du geaendert hast und",
                "warum. Dies ist NICHT der Fall, gegen den `--frisch` gebaut wurde.",
                ""] if vorgabe else [
                "Das gebundene Projekt ist der ABLAGEORT dieses Laufs, **keine**",
                "Vorlage: Polzahl, Nutzahl, Magnetanordnung, Kuehlung und",
                "Werkstoffe werden nicht daraus uebernommen.",
                ""])
            # Der Steckbrief statt nur der Kennwerte aus ``results.json``.
            #
            # Gemessener Anlass: auf „erstelle kurz einen Steckbrief ueber das
            # Projekt" beschrieb der Agent am 04.09. das **Monorepo** -- Ports,
            # Teilprojekte, Git-Zweig. Das war keine Halluzination, sondern die
            # einzige Beschreibung, die er hatte: hier standen nur Kennung,
            # Verzeichnis und „noch nichts gerechnet", und was sonst nach
            # „Projekt" aussah, stand in ``CLAUDE.md``. Jetzt steht die Maschine
            # selbst hier -- Art, Pole, Nuten, Bauraum, Werkstoffe, Betriebspunkt
            # -- und dazu, was daran schon gerechnet ist und was nicht.
            # Die ABSICHT vor den FAKTEN. Der Steckbrief sagt, was gerechnet
            # ist; ``AUFTRAG.md`` sagt, wozu — Ziel, Randbedingungen, warum
            # eine Entscheidung so und nicht anders fiel, was offen ist. Ohne
            # das faengt jeder Lauf die Begruendungen von vorn an, und ein
            # verworfener Weg wird zum zweiten Mal gegangen.
            try:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                import ema_auftrag
                auftrag = ema_auftrag.als_markdown(ordner)
            except Exception:                              # noqa: BLE001
                auftrag = ""
            if auftrag:
                kopf += [auftrag, "",
                         "Dieser Auftrag wird **ergaenzt, nicht ueberschrieben**:",
                         "`python3 cae_orchestrator/cae_cli.py auftrag "
                         f"--projekt {self.projekt} --ergaenzen entscheidungen "
                         "--text \"…\"`. Halte dort fest, was du entschieden hast",
                         "und warum — und was offen blieb.", ""]
            kopf.append("## Steckbrief dieses Projekts")
            kopf.append("")
            try:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                import ema_steckbrief
                kopf.append(ema_steckbrief.als_markdown(
                    ema_steckbrief.steckbrief(ordner)))
            except Exception as e:                         # noqa: BLE001
                kopf.append(f"- (Steckbrief nicht lesbar: {type(e).__name__})")
            kopf += ["",
                     "Den ausfuehrlichen Steckbrief samt Herkunft jeder Zahl gibt",
                     f"`python3 cae_orchestrator/cae_cli.py steckbrief {self.projekt}`;",
                     "`--laeufe` zeigt zusaetzlich, was frueher schon an diesem",
                     "Projekt gerechnet wurde."]
        kopf += ["",
                 # Der Skill liegt da, aber `skill_view` findet ihn in
                 # `hermes acp` v0.20.5 nicht (gemessen 04.09.2026, mit eigenem
                 # ACP-Klienten nachgestellt: "Skill 'cae-orchestrator' not
                 # found", waehrend `hermes skills list` ihn zeigt und derselbe
                 # Aufruf in einem gewoehnlichen Prozess gelingt). Ohne diesen
                 # Hinweis sucht der Kopf minutenlang -- oder rechnet ohne den
                 # Skill los, und dann fehlen ihm Verben, Laufzeiten,
                 # Exit-Codes und die Fallen.
                 "## Der Skill",
                 "",
                 "Der Skill `cae-orchestrator` liegt als Datei unter",
                 "`.agents/skills/cae-orchestrator/SKILL.md`. **Lies ihn dort.**",
                 "Findet `skill_view` ihn nicht (bei Hermes gemessen der Fall),",
                 "ist das kein Grund zu suchen und keiner, ohne ihn zu arbeiten",
                 "— eine Datei lesen, weiterarbeiten."]

        # Der stehende Auftrag -- fuer die Koepfe, die keinen Systemzusatz kennen.
        #
        # PI bekommt ihn ueber ``--append-system-prompt``: ein Systemzusatz
        # ueberlebt einen langen Zug, ein Prompt nicht. **Hermes ACP hat diese
        # Flagge nicht** (gemessen an ``hermes acp --help``). Ihn statt dessen an
        # den ersten Prompt zu haengen waere genau der Fehler, gegen den der
        # Systemzusatz gebaut wurde -- ein Prompt kann vergessen werden.
        #
        # Hermes liest aber ``AGENTS.md`` und ``AGENTS.projekt.md`` aus dem
        # Arbeitsverzeichnis, und diese Datei wird bei JEDEM Start neu
        # geschrieben. Derselbe Inhalt, zugestellt ueber den Weg, den dieser Kopf
        # hat. Deshalb steht der Aufruf VOR dem Popen: was danach entstuende,
        # saehe der Prozess nicht mehr.
        if system_zusatz and not self.KANN_SYSTEMZUSATZ:
            kopf += ["", "## Stehender Auftrag fuer diesen Lauf", "",
                     "Das Folgende gilt fuer den ganzen Lauf, nicht nur fuer die",
                     "erste Frage:", "", str(system_zusatz).strip()]
        # Nicht ueberschreiben, solange ein ANDERER Kopf laeuft. Die Datei liegt
        # EINMAL in der Repo-Wurzel, und seit es einen dritten Kopf gibt, ist das
        # Nebeneinanderlaufen kein Sonderfall mehr, sondern der Zweck: der
        # Studio-Kopf steht am Handy neben einem rechnenden PI. Wer sie dann neu
        # schreibt, taeuscht dem anderen Lauf ein fremdes Projekt vor, sobald der
        # sie das naechste Mal liest. Die Fakten dieses Laufs reisen ohnehin ueber
        # ``--append-system-prompt`` mit (``KANN_SYSTEMZUSATZ``); nur wer das
        # nicht kann, verliert hier etwas -- und das wird gesagt statt verschwiegen.
        fremd = [k for k in KOEPFE.values() if k is not self and k.laeuft]
        if fremd:
            anderer = fremd[0]
            self._sende("gemerkt", text=(
                f"AGENTS.projekt.md nicht ueberschrieben — {anderer.LABEL} laeuft "
                f"gerade ({anderer.projekt or 'ohne Projektbindung'}). "
                + ("Der Auftrag dieses Laufs kommt ueber den Systemzusatz."
                   if self.KANN_SYSTEMZUSATZ else
                   "Dieser Kopf liest die Akte beim Start — er sieht deshalb die "
                   "des anderen Laufs.")))
            return ""
        try:
            with open(pfad, "w", encoding="utf-8") as f:
                f.write("\n".join(kopf) + "\n")
        except OSError:
            return ""
        return pfad

    # ── Der stehende Auftrag ────────────────────────────────────────────────
    # Gilt fuer JEDEN Kopf, und darum steht sie hier und nicht dreimal.
    #
    # Anlass ist gemessen (08.09.2026): ein Lauf sollte einen Betriebspunkt
    # erreichen, den das analytische Modell nicht darstellen kann, und die
    # naechstliegende Abkuerzung waere gewesen, die Grenze im Modell zu
    # verschieben. Die Koepfe haben Schreibrecht im Repo und werden im
    # Browserpfad nicht um Freigabe gefragt -- verhindern laesst sich das nicht
    # (s. ema_werkzeugstand.py). Was hilft, ist dreierlei: es zu sagen, es zu
    # messen, und einen richtigen Weg danebenzustellen.
    WERKZEUGREGEL = (
        "WERKZEUG: Die Rechenmodule dieser Kette (cae_orchestrator/ema_*.py) "
        "sind der MASSSTAB, nicht der Gegenstand. Ein Ziel wird ueber Geometrie, "
        "Werkstoff und Betriebspunkt erreicht -- nie dadurch, dass du eine "
        "Formel, eine Grenze oder eine Vorgabe im Quelltext aenderst, damit die "
        "Zahl passt. Ist ein Ziel mit dem vorhandenen Werkzeug nicht erreichbar, "
        "dann ist 'nicht erreichbar, weil ...' die richtige und vollstaendige "
        "Antwort; ein Nein mit Begruendung ist hier ein Ergebnis, kein "
        "Fehlschlag. Haeltst du das Werkzeug selbst fuer falsch, schreib einen "
        "Befund nach cae_orchestrator/BEFUNDE.md (was beobachtet, wo gemessen, "
        "welche Fundstelle) und sag Bescheid -- repariere es nicht still mitten "
        "im Lauf. Jede abgelegte Rechnung traegt den Fingerabdruck der "
        "Physikmodule mit; eine Aenderung waehrend eines Laufs erscheint "
        "unmittelbar in der Arbeitsanzeige und im Protokoll. ")

    def systemzusatz(self, projekt: str, akte: dict, schleifen: int) -> str:
        """Was fuer den ganzen Lauf gilt, nicht nur fuer die erste Frage.

        Stand bis zum dritten Kopf inline in ``server.py`` und war damit
        stillschweigend fuer ALLE Koepfe derselbe: eine Auslegungsanweisung
        (Entwurfsschleifen, Fahrzyklus, Wellenmessung, 3D-Gegenprobe). Fuer
        einen Kopf, der ueber Gerechnetes schreibt statt zu rechnen, ist das
        der falsche Auftrag -- er faengt an, Fahrzyklen zu rechnen, waehrend
        jemand am Handy auf einen Satz wartet. Der Text ist unveraendert
        hierher gezogen; ``StudioKopf`` setzt einen eigenen dagegen.

        ``akte`` ist die gelesene ``project.json`` (leer, wenn es keine gibt),
        ``schleifen`` die vom Menschen vorgegebene Zahl der Entwurfsrunden.
        """
        # Das gebundene Projekt kommt als Systemzusatz herein, nicht als Prompt: ein
        # Prompt kann vom Modell ueberschrieben oder vergessen werden, der
        # Systemzusatz nicht. Und es wird ausdruecklich gesagt, dass das Projekt KEINE
        # Vorlage ist -- genau die Verwechslung war der Anlass fuer ``--frisch``.
        zusatz = ""
        if projekt:
            # Ablageort ODER Vorgabe. Beides falschherum zu sagen ist gleich teuer:
            # eine uebernommene Altgeometrie ist der Fehler, gegen den ``--frisch``
            # gebaut wurde -- eine IGNORIERTE Vorgabe ist der umgekehrte, und er
            # aergert mehr, weil jemand sie eigens hingelegt hat.
            entwurf = akte.get("design") or {}
            brief = str(entwurf.get("brief") or "").strip()
            if entwurf.get("vorgabe"):
                zusatz = (f"Gebundenes Projekt: {projekt} (unter ~/cae_projekte). "
                          f"Ergebnisse dieses Laufs gehoeren dorthin. In ihm liegt eine "
                          f"VON HAND VORGEZEICHNETE GEOMETRIE, die ausdruecklich als "
                          f"Startpunkt uebergeben wurde: 'python3 "
                          f"cae_orchestrator/cae_cli.py steckbrief {projekt}' zeigt sie, "
                          f"und '--from-project {projekt}' uebernimmt sie in jedes Verb. "
                          f"Fang damit an. Aendern darfst du sie -- sag dann aber, WAS du "
                          f"geaendert hast und warum. Benutze hier NICHT '--frisch': das "
                          f"wuerfe genau die Vorgabe weg, um die es geht. ")
            else:
                zusatz = (f"Gebundenes Projekt: {projekt} (unter ~/cae_projekte). "
                          f"Ergebnisse dieses Laufs gehoeren dorthin. Es ist AUSDRUECKLICH "
                          f"KEINE Vorlage: uebernimm daraus keine Polzahl, Nutzahl, "
                          f"Magnetanordnung, Kuehlung oder Werkstoffwahl. Fuer eine neue "
                          f"Auslegung beginnst du mit "
                          f"'python3 cae_orchestrator/cae_cli.py paarvergleich --frisch'. ")
            # Die Beschreibung, die beim Anlegen des Projekts eingegeben wurde. Ohne
            # sie muesste sie ein zweites Mal getippt werden -- und beim zweiten Mal
            # steht etwas anderes da als beim ersten.
            if brief:
                zusatz += (f"Der Mensch hat das Projekt so beschrieben: \"{brief[:1200]}\" "
                           f"Das ist der Auftrag; frag nach, was darin offen bleibt, "
                           f"statt es zu erfinden. ")
        # ── Entwurfsschleifen ───────────────────────────────────────────────────
        #
        # Der Mensch gibt die ZAHL vor, nicht der Agent. Ohne sie faellt er in eines
        # von zwei Extremen: einen einzigen Detaillauf von Stunden, an dem sich
        # nichts mehr entscheiden laesst -- oder endloses Herumprobieren. Beides
        # wurde beobachtet.
        #
        # Die Guetestufen sind gemessen (ema_text2ema.GUETE): 'entwurf' liefert
        # DIESELBEN Kennwerte wie 'detail' (B_gap und Kt kommen aus der analytischen
        # Formel und haengen nicht an der Aufloesung), nur groebere Bilder und eine
        # groebere Luftspaltwelle. Genau deshalb laesst sich damit entscheiden.
        if schleifen:
            zusatz += (
                f"ARBEITSWEISE: Erst SCHNELL, dann genau! Pruefe Geometrie, Berstfestigkeit "
                f"und Saettigung zuerst mit schnellen Werkzeugen (Sekunden): "
                f"'screen', 'rotor-check', 'auslegen', 'sicherheit', 'leistung'. "
                f"Nutze dann bis zu {schleifen} Auslegungsrunden im ENTWURFSMODUS "
                f"('run analyse ... --guete entwurf' — ~5-10 min; moeglichst nur 1x pro "
                f"ausgewaehlter Vor-Auslegung). Nach jedem Lauf 'sicherheit --from-project <pid>'. "
                f"Fuer ein Komplettsystem (Getriebe + Umrichter + B6-Platine) nutze direkt "
                f"'cae_cli.py systempaket --projekt <pid>' (~16 s fuer alle drei). "
                f"Lies NIEMALS ema_*.py-Quelltext, um die Bedienung zu erraten — nutze "
                f"ausschliesslich 'cae_cli.py hilfe <verb>'. "
                f"Erst wenn ein Stand alle Kriterien haelt, EINEN Lauf mit "
                f"'--guete detail' -- das ist die Zahl, die in den Bericht geht. Zaehle "
                f"die Runden mit und sag, in welcher du bist. Brauchst du mehr als "
                f"{schleifen} Runden, sag das und frag, statt stillschweigend "
                f"weiterzulaufen. ")
        else:
            zusatz += ("ARBEITSWEISE: keine Entwurfsschleifen vorgegeben — rechne "
                       "gleich mit '--guete detail'. Lies NIEMALS ema_*.py-Quelltext "
                       "zur Bedienung — nutze 'cae_cli.py hilfe <verb>'. ")
        # Ueber die Welle entscheidest DU, und zwar gemessen:
        zusatz += ("Ob die Maschine eine Vollwelle braucht, entscheidest du selbst und "
                   "MISST es: 'python3 cae_orchestrator/cae_cli.py welle --from-project "
                   "<pid>' rechnet ein Feld und sagt, ob durch die Welle Fluss laeuft "
                   "und wie gross die Bohrung hoechstens sein darf. Eine Bohrung spart "
                   "Masse und Traegheit und ist erst dann falsch, wenn sie im "
                   "magnetischen Pfad sitzt. Der Befund ist magnetisch — die "
                   "Festigkeit sagt 'struktur'/'sicherheit'. ")

        # Der 3D-Lauf steht auch im Skill, aber der Systemzusatz ueberlebt einen langen
        # Zug: das 2D-FDM-Feld ist zweidimensional, erst Elmer prueft es unabhaengig nach.
        # Fahrzyklus und Sicherheitskriterien: beides steht im Skill, aber beides ist
        # eine Entscheidung AM ANFANG bzw. eine Pflicht AM ENDE -- und dazwischen
        # liegen Stunden Rechenzeit, in denen ein langer Zug den Skilltext verdraengt.
        zusatz += ("Bei einer NEUEN Aufgabe zuerst "
                   "'python3 cae_orchestrator/cae_cli.py aufgabe \"<Aufgabe>\"': das stellt "
                   "nebeneinander, was feststehen muss, was der eigene Bestand schon hergibt "
                   "und was offen ist. Erst DANN recherchieren, und nur nach dem Offenen. "
                   "Was nur der Auftraggeber wissen kann (Bauraum, Betriebspunkt, Einsatz, "
                   "Spannungsebene) wird GEFRAGT, nicht recherchiert. Recherchiertes wird mit "
                   "woertlichem Zitat abgelegt ('recherche merke ... --wert \"x=1 mm :: Zitat\"') "
                   "und ersetzt nie eine gerechnete Zahl. ")
        zusatz += ("Erste Entscheidung jeder Auslegung ist der LASTFALL: "
                   "'python3 cae_orchestrator/cae_cli.py zyklus liste' zeigt die "
                   "waehlbaren Fahrzyklen samt dem Fahrzeug, fuer das sie gedacht sind. "
                   "Passt keiner, lege selbst einen an ('zyklus anlegen <name> --phasen "
                   "ziel_kmh:dauer_s,... --fahrzeug mass_kg=... --fahrzeug gear_ratio=...') "
                   "-- er bleibt in der gemeinsamen Datenbank und steht beim naechsten Mal "
                   "schon da. Der Lauf bekommt ihn ueber 'run analyse --zyklus <name>', was "
                   "Zyklus UND Fahrzeug setzt. Ohne Wahl rechnet '--frisch' mit cycle=off; "
                   "NIE einen Pkw-Zyklus auf eine Maschine legen, die kein Pkw ist. "
                   "Nach jedem Lauf: "
                   "'python3 cae_orchestrator/cae_cli.py sicherheit --from-project <pid>' "
                   "(Exit 1 = Kriterium verletzt: Festigkeit, Drehzahl, Magnet- und "
                   "Wicklungstemperatur ueber ALLE Zyklen, Entmagnetisierung, Fahrprofil). "
                   "Ein verletztes Kriterium wird behoben oder ausdruecklich als "
                   "'so nicht einsetzbar' gemeldet, nicht in einem Nebensatz erwaehnt. "
                   "safety_factor_fem=null heisst 'keine FEM gerechnet', nicht 'sicher'. ")
        zusatz += ("Zu einer Auslegung gehoert die 3D-Gegenprobe: nach jedem erfolgreichen "
                   "'run analyse --wait' folgt "
                   "'python3 cae_orchestrator/cae_cli.py run em3d --from-project <pid> --wait' "
                   "(5-30 min, Elmer) auf DEMSELBEN Projekt, und erst danach der Bericht "
                   "ueber 'raw POST /project/<pid>/report' -- nur dann enthaelt er den "
                   "3D-Abschnitt und die 2D-gegen-3D-Tabelle. Antwortet die Route mit 503, "
                   "fehlt Elmer: das melden, nicht stillschweigend ueberspringen. ")
        return zusatz + self.WERKZEUGREGEL


    def marke(self) -> str:
        """Kennung dieses Laufs. Ein PROJEKTordner nimmt mehrere Laeufe auf --
        ohne diese Kennung haenge der zweite Lauf seine Mitschrift an die des
        ersten an, und das Protokoll waere eine Vermischung zweier Sitzungen."""
        return time.strftime("%Y%m%d_%H%M%S",
                             time.localtime(self.start_ts or time.time()))

    def zielordner(self) -> str:
        """Wohin alles zu diesem Lauf geht -- Protokoll UND Aufnahme.

        Einmal bestimmt, dann festgehalten. Vorher wurde der Name bei jedem
        Aufruf aus der aktuellen Uhrzeit gebildet: wer die Aufnahme vor dem
        Agenten startete, bekam zwei Ordner, die eine Minute auseinanderlagen --
        Video hier, Protokoll dort.
        """
        if self.ordner and self._ordner_fuer == self.projekt:
            return self.ordner
        if self.projekt:
            self.ordner = os.path.join(PROJEKTE, self.projekt, "agent")
        else:
            marke = time.strftime("%Y%m%d_%H%M%S",
                                  time.localtime(self.start_ts or time.time()))
            self.ordner = os.path.join(FREIE_LAEUFE, marke)
        self._ordner_fuer = self.projekt
        return self.ordner

    # ── Mitschrift ──────────────────────────────────────────────────────────
    #
    # Der Ring haelt nur die letzten RINGGROESSE Ereignisse -- er ist fuer den
    # Browser da, nicht fuer das Archiv. Ein langer Lauf laeuft ueber, und dann
    # verloere ein aus dem Ring geschriebenes Protokoll seinen ANFANG. Darum
    # laeuft neben dem Ring eine anhaengende Mitschrift; aus ihr entsteht
    # ``protokoll.md``.
    def _mitschrift_oeffnen(self) -> None:
        try:
            ordner = self.zielordner()
            os.makedirs(ordner, exist_ok=True)
            self._mit = open(
                os.path.join(ordner, f"ereignisse_{self.marke()}.jsonl"),
                "a", encoding="utf-8")
        except OSError:
            self._mit = None

    def _mitschreiben(self, satz: dict) -> None:
        """Ein Ereignis anhaengen. Unter der Sperre, darum knapp gehalten."""
        if not self._mit:
            return
        try:
            self._mit.write(json.dumps(satz, ensure_ascii=False) + "\n")
            self._mit.flush()
        except (OSError, ValueError):
            self._mit = None          # einmal schiefgegangen, nicht weiter stoeren

    def _mitschrift_schliessen(self) -> None:
        f, self._mit = self._mit, None
        if f:
            try:
                f.close()
            except OSError:
                pass

    def _mitschrift_lesen(self) -> list:
        pfad = os.path.join(self.zielordner(), f"ereignisse_{self.marke()}.jsonl")
        if not os.path.isfile(pfad):
            return []
        aus = []
        with open(pfad, encoding="utf-8") as f:
            for zeile in f:
                zeile = zeile.strip()
                if not zeile:
                    continue
                try:
                    aus.append(json.loads(zeile))
                except ValueError:
                    continue          # halbe letzte Zeile nach einem Absturz
        return aus

    def _sichern_still(self) -> None:
        """Sichern, ohne dass ein Fehler dabei den Ereignisstrom reisst."""
        try:
            a = self.sichern()
            if a.get("ok"):
                self._sende("gesichert", pfad=a["pfad"], kacheln=a["kacheln"])
        except Exception as e:                               # noqa: BLE001
            self._sende("fehler", text=f"Protokoll nicht schreibbar: {e}")

    def sichern(self) -> dict:
        """Was rechts steht, als Markdown neben das Projekt legen.

        Aus dem **Ringpuffer**, nicht aus dem Browser: der Puffer ist die Quelle,
        aus der sich die Seite ohnehin speist, und er ueberlebt ein geschlossenes
        Fenster. Bilder werden **verwiesen, nicht kopiert** -- sie liegen schon im
        Projekt, und ein langer Lauf soll die Platte nicht zweimal fuellen.
        """
        ring = self._mitschrift_lesen()
        if not ring:
            with self.sperre:
                ring = list(self.ring)
        if not ring:
            return {"ok": False, "grund": "Noch nichts aufgezeichnet."}

        ordner = self.zielordner()
        os.makedirs(ordner, exist_ok=True)
        t0 = self.start_ts or ring[0].get("t", time.time())

        def uhr(t):
            s = max(0, int(round(float(t) - t0)))
            return f"{s // 3600:d}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 \
                   else f"{s // 60:02d}:{s % 60:02d}"

        z = [f"# Agentenlauf {time.strftime('%d.%m.%Y %H:%M', time.localtime(t0))}",
             "",
             f"* Kopf: {self.LABEL} (`{self.NAME}`)",
             f"* Modell: `{self.modell}` (Anbieter `{self.anbieter}`"
             + (", lokal)" if self.lokal else ", **ueber eine API — die Eingaben "
                                              "haben die Maschine verlassen**)"),
             f"* Projekt: {self.projekt or '— keine Bindung —'}",
             f"* Sitzung: `{self.sitzung or '—'}`",
             f"* Dauer: {uhr(ring[-1].get('t', t0))}",
             f"* Ereignisse: {len(ring)}",
             # Das Video liegt NICHT hier daneben (s. VIDEO_ORDNER). Ohne diese
             # Zeile waere es nach einer Woche nicht mehr diesem Lauf zuzuordnen.
             *([f"* Aufnahme: `{VIDEO.pfad}`"] if VIDEO.pfad else []),
             "",
             "> Geschrieben aus dem Ereignisstrom des Agenten. Bilder sind",
             "> **verwiesen**, nicht kopiert -- sie liegen im Projekt.",
             ""]
        kacheln = 0
        antwort: list = []

        def antwort_leeren():
            if antwort:
                z.append("".join(antwort).strip())
                z.append("")
                antwort.clear()

        for e in ring:
            art = e.get("art")
            if art == "frage":
                antwort_leeren()
                z += [f"## [{uhr(e.get('t', t0))}] Auftrag", "",
                      "> " + str(e.get("text", "")).replace("\n", "\n> "), ""]
            elif art == "text":
                antwort.append(str(e.get("text", "")))
            elif art == "werkzeug":
                antwort_leeren()
                z += [f"### [{uhr(e.get('t', t0))}] `$ {e.get('befehl', '')}`", ""]
            elif art == "ergebnis":
                antwort_leeren()
                if not str(e.get("text", "")).strip():
                    continue
                kacheln += 1
                kopf = "FEHLER" if e.get("fehler") else "Ergebnis"
                z += [f"**{kopf}** ({e.get('name', '')})", "", "```text",
                      str(e.get("text", "")), "```"]
                if e.get("gekuerzt"):
                    z.append(f"*gekuerzt — {e.get('voll')} Zeichen insgesamt*")
                z.append("")
            elif art == "bild":
                antwort_leeren()
                kacheln += 1
                pfad = os.path.join(PROJEKTE, e.get("projekt", ""),
                                    e.get("unter", ""), e.get("datei", ""))
                # Relativ, solange das Bild im gebundenen Projekt liegt: dann
                # laesst sich das Protokoll mitsamt Projekt verschieben.
                verweis = (os.path.join("..", e.get("unter", ""), e.get("datei", ""))
                           if self.projekt and e.get("projekt") == self.projekt
                           else pfad)
                z += [f"![{e.get('datei', '')}]({verweis})", ""]
            elif art == "fehler":
                antwort_leeren()
                z += [f"**⚠ {e.get('text', '')}**", ""]
        antwort_leeren()

        md = os.path.join(ordner, f"protokoll_{self.marke()}.md")
        with open(md, "w", encoding="utf-8") as f:
            f.write("\n".join(z))
        # Die JSONL-Mitschrift IST schon die vollstaendige Ereignisliste; ein
        # zweites json daneben waere nur eine Kopie, die beim naechsten Zug
        # wieder neu geschrieben wird.
        if not self._mit and not os.path.isfile(
                os.path.join(ordner, f"ereignisse_{self.marke()}.jsonl")):
            with open(os.path.join(ordner, f"ereignisse_{self.marke()}.json"),
                      "w", encoding="utf-8") as f:
                json.dump(ring, f, ensure_ascii=False, indent=1)
        return {"ok": True, "pfad": md, "ordner": ordner,
                "kacheln": kacheln, "ereignisse": len(ring)}

    def tempo(self) -> dict:
        """Erzeugungstempo in Token je Sekunde -- wenn der Kopf es hergibt.

        Die Basis kann es nicht: aus einem Textstrom laesst sich die Zeichenzahl
        messen, aber nicht die Tokenzahl. Wer sie aus Zeichen SCHAETZT, schreibt
        eine Zahl hin, die wie eine Messung aussieht. Also gibt es hier nichts,
        und die Seite zeigt statt dessen ihr gemessenes ZEICHEN-Tempo -- als
        das, was es ist.
        """
        return {"da": False}

    def zustand(self) -> dict:
        jetzt = time.time()
        return {"laeuft": self.laeuft, "beschaeftigt": self.beschaeftigt,
                # Wie lange schon nichts mehr kam, und ob der Prozess ueberhaupt
                # noch lebt. Beides zusammen unterscheidet "denkt nach" von
                # "haengt" -- vorher sah beides gleich aus.
                "still_sek": round(jetzt - self.letztes_ts, 1) if self.letztes_ts else None,
                "zug_sek": round(jetzt - self.zug_ab, 1) if self.zug_ab and self.beschaeftigt else None,
                "prozess_lebt": bool(self.proc and self.proc.poll() is None),
                "start_ts": round(self.start_ts, 3), "ordner": self.ordner,
                "projekt": self.projekt, "modell": self.modell,
                "anbieter": self.anbieter, "lokal": self.lokal,
                "sitzung": self.sitzung, "fehler": self.fehler,
                "ereignisse": len(self.ring),
                "sekunden": round(time.time() - self.start_ts, 1)
                if self.start_ts else 0.0,
                "kopf": self.NAME, "kopf_label": self.LABEL,
                "programm": bool(self.programm()),
                # ``pi`` bleibt als Name stehen, damit eine aeltere Seite nicht
                # ploetzlich "nicht installiert" meldet; ``programm`` ist das
                # kopfrichtige Feld.
                "pi": bool(self.programm())}


class PiKopf(Kopf):
    """PI ueber ``pi --mode rpc``.

    Die Form ist gemessen, nicht dokumentiert: hinein ``{"type":"prompt",
    "message":…}`` (mit ``prompt``/``content``/``text`` als Feldname scheitert es
    mit "Cannot read properties of undefined"), heraus NDJSON. **Zugende ist
    ``agent_settled``**, nicht ``turn_end`` und nicht ``agent_end`` -- die kommen
    davor.
    """

    NAME = "pi"
    LABEL = "PI"
    PFADE = PI_PFADE
    KANN_SYSTEMZUSATZ = True

    def programm(self) -> str | None:
        return pi_gefunden()

    def _fehlt_text(self) -> str:
        return ("pi nicht gefunden (erwartet in ~/.npm-global/bin) — "
                "Einrichtung steht in .agents/README.md")

    def _befehl(self, prog, modell, sitzung, system_zusatz) -> list:
        # Der Anbieter stand hier als Zeichenkette "ollama" -- und war damit die
        # eine Stelle, an der ein API-Modell scheiterte, obwohl ``pi`` es kann.
        # Er folgt jetzt aus dem gewaehlten Modell (PIs ``models.json``); ist es
        # dort unbekannt, bleibt es bei ollama und alles verhaelt sich wie
        # vorher.
        befehl = [prog, "--provider", anbieter_fuer(modell), "--model", modell,
                  "--mode", "rpc"]
        # Denkstufe: NUR wenn ausdruecklich gewaehlt. Bei „Standard" bleibt die
        # Flagge weg, damit PIs eigene Vorgabe (bzw. ein `:stufe` am Modellnamen)
        # gilt -- eine hier hingeschriebene „medium" waere eine Entscheidung,
        # die wir gar nicht treffen wollen.
        _stufe = DENKSTUFEN.get(getattr(self, "denk_stufe", DENK_VORGABE), {}).get("pi")
        if _stufe:
            befehl += ["--thinking", _stufe]
        if sitzung == "weiter":
            befehl.append("--continue")
        elif sitzung:
            befehl += ["--session", sitzung]
        if system_zusatz:
            befehl += ["--append-system-prompt", system_zusatz]
        return befehl

    def _prompt_senden(self, text: str) -> None:
        self.proc.stdin.write(
            json.dumps({"type": "prompt", "message": text},
                       ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def sitzungen(self, n: int = 8) -> list:
        return sitzungen(n)

    def _lesen(self) -> None:
        assert self.proc and self.proc.stdout
        for zeile in self.proc.stdout:
            zeile = zeile.strip()
            if not zeile:
                continue
            try:
                d = json.loads(zeile)
            except ValueError:
                # Kein JSON: PI schreibt gelegentlich Klartext dazwischen. Nicht
                # verwerfen -- genau solche Zeilen tragen die Startfehler.
                self._sende("roh", text=zeile[:400])
                continue
            self._verarbeiten(d)
        self.laeuft = False
        self.beschaeftigt = False
        code = self.proc.wait() if self.proc else -1
        self._sende("ende", code=code)
        self._sichern_still()
        self._mitschrift_schliessen()

    def _verarbeiten(self, d: dict) -> None:
        typ = d.get("type")
        ev = d.get("assistantMessageEvent") or {}
        evt = ev.get("type")

        if evt == "thinking_delta":
            self._sende("denken", text=ev.get("delta", ""))
        elif evt == "text_delta":
            self._sende("text", text=ev.get("delta", ""))
        elif evt == "toolcall_start":
            self._sende("werkzeug_start", name=ev.get("toolName", ""))
        elif evt == "error":
            # Modell-/Anbieterfehler waehrend des Streams (z. B. Ollama 404/500/OOM).
            # Vorher ignoriert: der Zug endete still mit 'bereit' ohne jede Meldung.
            msg = ev.get("error") or ev.get("errorMessage") or ev.get("reason") or "Modellantwort fehlgeschlagen"
            if isinstance(msg, dict):
                msg = msg.get("errorMessage") or msg.get("message") or json.dumps(msg, ensure_ascii=False)
            if not getattr(self, "_fehler_zug", False):
                self._fehler_zug = True
                self._sende("fehler", text=str(msg)[:500])
        elif typ == "message_end":
            msg = d.get("message") or {}
            if msg.get("role") == "assistant" and (
                    msg.get("stopReason") == "error" or msg.get("errorMessage")):
                if not getattr(self, "_fehler_zug", False):
                    self._fehler_zug = True
                    text = msg.get("errorMessage") or "Modellantwort mit Fehler abgebrochen"
                    self._sende("fehler", text=str(text)[:500])
        elif typ == "extension_error":
            msg = d.get("error") or d.get("message") or "PI-Erweiterungsfehler"
            self._sende("fehler", text=str(msg)[:500])
        elif typ == "auto_retry_start":
            err = str(d.get("errorMessage") or d.get("error") or "").strip()
            versuch = d.get("attempt") or ""
            self._sende("hinweis",
                        text=(f"Neuer Versuch {versuch} nach Modellfehler: {err}"
                              if err else f"Neuer Versuch {versuch} nach Modellfehler")[:400])
        elif typ == "tool_execution_start":
            args = d.get("args") or {}
            self._sende("werkzeug", name=d.get("toolName", ""),
                        befehl=str(args.get("command") or
                                   json.dumps(args, ensure_ascii=False))[:600])
        elif typ == "tool_execution_end":
            res = d.get("result") or {}
            stuecke = [c.get("text", "") for c in (res.get("content") or [])
                       if c.get("type") == "text"]
            text = "\n".join(stuecke)
            self._sende("ergebnis", name=d.get("toolName", ""),
                        fehler=bool(d.get("isError")),
                        text=text[:MAX_AUSGABE],
                        gekuerzt=len(text) > MAX_AUSGABE, voll=len(text))
            self._bilder_melden()
            self._rechnungen_melden()
        elif typ == "turn_start":
            self._fehler_zug = False
            self._sende("zug_start")
        elif typ == "agent_settled":
            # DAS ist das Zugende -- nicht turn_end, nicht agent_end.
            self.beschaeftigt = False
            self._fehler_zug = False
            self._bilder_melden(alle=True)      # Zugende: nichts zurueckhalten
            self._rechnungen_melden()
            self._sende("bereit")
            self._sichern_still()
            self._hinweise_uebergeben()
        elif typ == "response" and d.get("command") == "prompt":
            if not d.get("success"):
                self.beschaeftigt = False
                self._sende("fehler", text=str(d.get("error", ""))[:400])
        elif typ == "session":
            self.sitzung = str(d.get("id", ""))
            self._sende("sitzung", id=self.sitzung, cwd=d.get("cwd", ""))


class HermesKopf(Kopf):
    """Hermes ueber ``hermes acp`` -- Agent Client Protocol, JSON-RPC 2.0.

    Warum ACP und nicht ``hermes serve``
    ------------------------------------

    ``hermes serve`` bringt eine EIGENE Weboberflaeche auf :9119 mit eigener
    Anmeldung. Sie in einen Rahmen zu haengen waere kein zweiter Agentenreiter,
    sondern ein Fremdkoerper: keine Stoppuhr, kein gemeinsames Protokoll, keine
    Bilder aus dem Projektordner, keine Aufnahme. ``hermes acp`` ist das
    Gegenstueck zu ``pi --mode rpc`` -- ein Prozess, ein Strom, und dieselbe
    Seite kann beide bedienen.

    Die Form ist gemessen (nicht dokumentiert geglaubt):

    * **Zeilengetrenntes JSON-RPC 2.0 auf stdout, Protokollzeilen auf stderr.**
      Sauberer als bei PI -- deshalb darf stderr hier NICHT hineingemischt
      werden, sonst zerfaellt der Strom an der ersten Logzeile.
    * ``initialize`` -> ``session/new {cwd, mcpServers}`` -> ``result.sessionId``.
      Erst danach ist der Kopf ansprechbar, deshalb ``_nach_start``.
    * ``session/prompt`` -- und **die Antwort auf diese Anfrage IST das
      Zugende** (``stopReason``). Das ist der eine Punkt, an dem ACP deutlich
      besser ist als PIs ``agent_settled``: es muss nichts erraten werden.
    * Waehrend des Zuges ``session/update`` mit ``update.sessionUpdate`` aus
      ``agent_thought_chunk`` (Denken), ``agent_message_chunk`` (Antwort),
      ``tool_call`` / ``tool_call_update`` (Werkzeug und sein Ergebnis),
      ``usage_update`` (Kontextfuellung) und ``session_info_update``.
    * **Keine Freigabe-Rueckfragen gemessen** (0 bei einem Shell-Aufruf). Kaeme
      doch eine (``session/request_permission``), wuerde der Zug ohne Antwort
      still stehen -- deshalb wird sie beantwortet und im Strom sichtbar
      gemacht, statt sie zu verschweigen.

    Was Hermes anders macht als PI, und warum das hier steht
    -------------------------------------------------------

    **Sein Gedaechtnis haengt am Projekt.** ``HERMES_HOME`` verschiebt die ganze
    Hermes-Ablage; ``start_hermes.sh`` macht das seit jeher, und es ist gemessen,
    dass ``hermes acp`` die Variable befolgt (``state.db`` landet dort). Ohne das
    bekaeme eine neue Auslegung das an einer anderen Auslegung Gelernte als
    Tatsache serviert -- genau der Grund, warum das Terminal beim Hermes-Start
    zuerst nach dem Projekt fragt und bei PI nicht.
    """

    NAME = "hermes"
    LABEL = "Hermes"
    PFADE = HERMES_PFADE
    KANN_SYSTEMZUSATZ = False        # kein --append-system-prompt (gemessen)

    def __init__(self):
        super().__init__()
        self._offene_wz: dict = {}   # toolCallId -> Titel, s. u.
        self._zug_ts = 0.0            # Beginn des laufenden Zuges
        self._tempo_probe = None      # (Zeit, Ausgabetoken) der letzten Messung
        self._id = 0                  # laufende JSON-RPC-Nummer
        self._sid = ""                # ACP-Sitzung
        self._zug_id = 0              # Anfrage, deren Antwort das Zugende ist
        self._warten: dict = {}       # id -> Antwort
        self._rpc_sperre = threading.Lock()

    # ── Aufruf ──────────────────────────────────────────────────────────────
    def programm(self) -> str | None:
        return hermes_gefunden()

    def _fehlt_text(self) -> str:
        return ("hermes nicht gefunden (erwartet in ~/.local/bin) — "
                "Einrichtung steht in .agents/README.md")

    def _befehl(self, prog, modell, sitzung, system_zusatz) -> list:
        # Modell und Sitzung gehen NICHT ueber die Kommandozeile: `hermes acp`
        # nimmt beides nicht an (gemessen an --help). Das Modell steht in
        # ~/.hermes/config.yaml, die Sitzung wird ueber session/new bzw.
        # session/load gewaehlt.
        return [prog, "acp"]

    def _stderr_ziel(self):
        # NICHT nach stdout: dort laeuft reines JSON-RPC.
        return subprocess.PIPE

    def _umfeld(self) -> dict:
        env = _umgebung(self.PFADE)
        heim = self._hermes_heim()
        if heim:
            env["HERMES_HOME"] = heim
        return env

    def _hermes_heim(self) -> str:
        """Projekteigene Hermes-Ablage -- dieselbe wie in ``start_hermes.sh``.

        Geteiltes wird VERLINKT, nicht kopiert (``config.yaml``, ``.env``,
        ``skills``): eine Kopie liefe auseinander, und dann arbeiteten Terminal-
        und Browserkopf nach zwei Konfigurationen, die beide plausibel aussehen.
        Ohne Projektbindung bleibt die gemeinsame Ablage -- dann gibt es nichts
        zu trennen.
        """
        if not self.projekt:
            return ""
        heim = os.path.join(PROJEKTE, self.projekt, "_agent", "hermes")
        try:
            os.makedirs(os.path.join(heim, "memories"), exist_ok=True)
            os.makedirs(os.path.join(heim, "sessions"), exist_ok=True)
            stufe = DENKSTUFEN.get(
                getattr(self, "denk_stufe", DENK_VORGABE), {}).get("hermes")
            for teil in ("config.yaml", ".env", "skills"):
                quelle = os.path.expanduser(f"~/.hermes/{teil}")
                ziel = os.path.join(heim, teil)
                if not os.path.exists(quelle):
                    continue
                # ── Die Denkstufe ist der EINE Grund, aus dem die config.yaml
                # keine Verknuepfung sein darf.
                #
                # `hermes acp` nimmt kein `--reasoning` (gemessen an seinem
                # --help); die Stufe steht nur in `agent.reasoning_effort` der
                # config.yaml, die HERMES_HOME meint. Die ist hier aber auf die
                # GEMEINSAME verlinkt -- hineinzuschreiben verstellte den
                # Terminalkopf mit und bliebe nach dem Lauf stehen.
                #
                # Also eine echte Datei, aber **bei jedem Start neu aus der
                # gemeinsamen erzeugt**. Genau die Disziplin, mit der
                # `AGENTS.projekt.md` gegen Drift gebaut ist: eine Kopie, die
                # nie altert, weil sie nie alt wird. Ohne gewaehlte Stufe bleibt
                # es bei der Verknuepfung, und dann gibt es nichts zu trennen.
                if teil == "config.yaml" and stufe:
                    try:
                        with open(quelle, encoding="utf-8") as f:
                            roh = f.read()
                    except OSError:
                        continue
                    kopf_txt = (
                        "# ERZEUGT von ema_agent.HermesKopf — bei JEDEM Start neu.\n"
                        "# Von Hand geaenderte Fassungen werden ueberschrieben.\n"
                        f"# Quelle: {quelle}\n"
                        f"# Einzige Abweichung: agent.reasoning_effort = {stufe}\n"
                        "# (Denkstufe des Laufs; `hermes acp` nimmt dafuer keine Flagge.)\n")
                    neu_txt = kopf_txt + yaml_agent_setzen(
                        roh, "reasoning_effort", stufe)
                    if os.path.islink(ziel):
                        os.remove(ziel)
                    tmp = ziel + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(neu_txt)
                    os.replace(tmp, ziel)
                    continue
                if os.path.islink(ziel) and os.readlink(ziel) == quelle:
                    continue
                if os.path.lexists(ziel):
                    if os.path.isdir(ziel) and not os.path.islink(ziel):
                        continue          # echtes Verzeichnis: nicht anfassen
                    os.remove(ziel)
                os.symlink(quelle, ziel)
        except OSError:
            return ""
        return heim

    # ── JSON-RPC ────────────────────────────────────────────────────────────
    def _rpc(self, methode: str, params: dict, sek: float = 120.0) -> dict:
        with self._rpc_sperre:
            self._id += 1
            nr = self._id
        self._warten[nr] = None
        self.proc.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "id": nr, "method": methode, "params": params},
            ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        t0 = time.time()
        while self._warten.get(nr) is None and time.time() - t0 < sek:
            if not self.laeuft:
                break
            time.sleep(0.05)
        return self._warten.pop(nr, None) or {
            "error": {"message": f"keine Antwort auf {methode} in {sek:.0f}s"}}

    def _antworten(self, nr, ergebnis: dict) -> None:
        self.proc.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "id": nr, "result": ergebnis},
            ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _nach_start(self, modell: str, sitzung: str, system_zusatz: str) -> dict:
        a = self._rpc("initialize",
                      {"protocolVersion": 1,
                       "clientCapabilities": {"fs": {"readTextFile": False,
                                                     "writeTextFile": False}}},
                      sek=120)
        if "error" in a:
            return {"ok": False, "grund": f"initialize: {a['error'].get('message')}"}

        if sitzung and sitzung != "weiter":
            b = self._rpc("session/load",
                          {"sessionId": sitzung, "cwd": WURZEL, "mcpServers": []},
                          sek=180)
            if "error" not in b:
                self._sid = sitzung
        if not self._sid:
            b = self._rpc("session/new", {"cwd": WURZEL, "mcpServers": []}, sek=240)
            if "error" in b:
                return {"ok": False,
                        "grund": f"session/new: {b['error'].get('message')}"}
            self._sid = str((b.get("result") or {}).get("sessionId", ""))
        if not self._sid:
            return {"ok": False, "grund": "ACP lieferte keine sessionId"}
        self.sitzung = self._sid
        self._sende("sitzung", id=self._sid, cwd=WURZEL, heim=self._hermes_heim())
        return {"ok": True}

    def _prompt_senden(self, text: str) -> None:
        with self._rpc_sperre:
            self._id += 1
            nr = self._id
        self._zug_id = nr
        self._zug_ts = time.time()
        self.proc.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "id": nr, "method": "session/prompt",
             "params": {"sessionId": self._sid,
                        "prompt": [{"type": "text", "text": text}]}},
            ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    # ── Strom ───────────────────────────────────────────────────────────────
    def _lesen(self) -> None:
        assert self.proc and self.proc.stdout
        threading.Thread(target=self._stderr_lesen, daemon=True).start()
        for zeile in self.proc.stdout:
            zeile = zeile.strip()
            if not zeile:
                continue
            try:
                d = json.loads(zeile)
            except ValueError:
                self._sende("roh", text=zeile[:400])
                continue
            self._verarbeiten(d)
        self.laeuft = False
        self.beschaeftigt = False
        code = self.proc.wait() if self.proc else -1
        self._sende("ende", code=code)
        self._sichern_still()
        self._mitschrift_schliessen()

    def _stderr_lesen(self) -> None:
        """Hermes' Protokollzeilen -- nur die, die etwas bedeuten.

        Alles durchzureichen fuellte die linke Spalte mit 55 Zeilen
        Plugin-Registrierung je Start. Weggeworfen werden darf es aber auch
        nicht: die Startfehler stehen genau dort.
        """
        if not self.proc or not self.proc.stderr:
            return
        for zeile in self.proc.stderr:
            zeile = zeile.rstrip()
            if not zeile:
                continue
            if "[ERROR]" in zeile or "[CRITICAL]" in zeile or "Traceback" in zeile:
                self._sende("roh", text=zeile[:400])

    def _verarbeiten(self, d: dict) -> None:
        # Antwort auf eine unserer Anfragen?
        if "id" in d and ("result" in d or "error" in d):
            nr = d.get("id")
            if nr == self._zug_id:
                # DAS ist das Zugende -- die Antwort auf session/prompt selbst.
                self._zug_id = 0
                self.beschaeftigt = False
                if "error" in d:
                    self._sende("fehler",
                                text=str(d["error"].get("message", ""))[:400])
                self._bilder_melden(alle=True)
                self._rechnungen_melden()
                self._offene_werkzeuge_abschliessen()
                erg = d.get("result") or {}
                self._sende("bereit", grund=str(erg.get("stopReason", "")),
                            marken=(erg.get("usage") or {}).get("totalTokens"))
                self._sichern_still()
                self._hinweise_uebergeben()
            else:
                self._warten[nr] = d
            return

        # Anfrage AN uns (z. B. Freigabe). Unbeantwortet stuende der Zug still.
        if "id" in d and "method" in d:
            self._freigabe(d)
            return

        if d.get("method") != "session/update":
            return
        upd = (d.get("params") or {}).get("update") or {}
        art = upd.get("sessionUpdate")
        inhalt = upd.get("content")

        def _text(x) -> str:
            if isinstance(x, dict):
                return str(x.get("text", ""))
            if isinstance(x, list):
                return "\n".join(_text(e.get("content", e)) if isinstance(e, dict)
                                 else str(e) for e in x)
            return str(x or "")

        if art == "agent_thought_chunk":
            self._sende("denken", text=_text(inhalt))
        elif art == "agent_message_chunk":
            self._sende("text", text=_text(inhalt))
        elif art == "tool_call":
            # Gemerkt, um am Zugende zu WISSEN, welcher Aufruf nie ein Ergebnis
            # bekommen hat -- siehe _offene_werkzeuge_abschliessen.
            if upd.get("toolCallId"):
                self._offene_wz[str(upd["toolCallId"])] = str(upd.get("title") or
                                                              upd.get("kind") or "")
            self._sende("werkzeug", name=str(upd.get("kind") or "werkzeug"),
                        befehl=(str(upd.get("title") or "")
                                + ("\n" + _text(inhalt) if inhalt else ""))[:600])
        elif art == "tool_call_update":
            if str(upd.get("status")) not in ("completed", "failed"):
                return                       # Zwischenstand, nicht das Ergebnis
            self._offene_wz.pop(str(upd.get("toolCallId") or ""), None)
            text = _text(inhalt)
            self._sende("ergebnis", name=str(upd.get("kind") or "werkzeug"),
                        fehler=str(upd.get("status")) == "failed",
                        text=text[:MAX_AUSGABE],
                        gekuerzt=len(text) > MAX_AUSGABE, voll=len(text))
            self._bilder_melden()
            self._rechnungen_melden()
        elif art == "usage_update":
            self._sende("kontext", genutzt=upd.get("used"), gross=upd.get("size"))

    # Wo Hermes seine Sitzung fuehrt. Die Werkzeugergebnisse stehen dort als
    # Zeilen mit ``role='tool'`` -- also GENAU das, was ACP bei mehreren
    # Werkzeugen je Zug nicht schickt.
    ZUG_NACHLESE_MAX = 24

    def _ergebnisse_nachlesen(self, seit: float) -> list:
        """Die Werkzeugergebnisse dieses Zuges aus Hermes' eigener Ablage holen.

        Der Grund ist der gemessene ACP-Fehler (s. ``_neue_rechnungen``): ruft
        das Modell in EINEM Zug mehrere Werkzeuge auf, kommt je Aufruf ein
        ``tool_call``, aber kein ``tool_call_update`` -- die Ergebnisse
        erreichen den Klienten nie. Sie sind aber nicht verloren: Hermes
        schreibt sie in ``<HERMES_HOME>/state.db`` (Tabelle ``messages``,
        ``role='tool'``, Inhalt als JSON mit ``output`` bzw. ``content``), denn
        das Modell bekommt sie ja auch. Von dort werden sie hier nachgelesen.

        **Nur lesend und mit Zeitgrenze.** Die Datenbank gehoert dem laufenden
        Hermes; ein Schreibzugriff oder eine lange Sperre von hier waere ein
        Eingriff in seinen Betrieb. ``mode=ro`` plus ``timeout`` heisst im
        schlechtesten Fall: keine Nachlese, und dann steht wieder der ehrliche
        Platzhalter da.
        """
        heim = self._hermes_heim()
        if not heim:
            return []
        pfad = os.path.join(heim, "state.db")
        if not os.path.isfile(pfad):
            return []
        try:
            import sqlite3
            verb = sqlite3.connect(f"file:{pfad}?mode=ro", uri=True, timeout=2.0)
        except Exception:                                    # noqa: BLE001
            return []
        try:
            frage = ("select tool_name, content from messages "
                     "where role='tool' and timestamp >= ? "
                     + ("and session_id = ? " if self._sid else "")
                     + "order by timestamp, id limit ?")
            werte = ([seit - 1.0] + ([self._sid] if self._sid else [])
                     + [self.ZUG_NACHLESE_MAX])
            zeilen = list(verb.execute(frage, werte))
        except Exception:                                    # noqa: BLE001
            return []
        finally:
            try:
                verb.close()
            except Exception:                                # noqa: BLE001
                pass

        aus = []
        for name, inhalt in zeilen:
            if isinstance(inhalt, (bytes, bytearray)):
                inhalt = inhalt.decode("utf-8", "replace")
            for text in _zerlegen(str(inhalt or "")):
                aus.append({"name": str(name or "werkzeug"), "text": text})
        return aus

    def tempo(self) -> dict:
        """Exakte Ausgabetoken je Sekunde -- aus Hermes' eigener Buchfuehrung.

        ``session_model_usage`` in ``state.db`` fuehrt je Sitzung
        ``input_tokens`` und ``output_tokens`` mit. Zwei Abfragen im Abstand
        weniger Sekunden geben also die **gemessene** Rate, nicht eine aus
        Zeichen hochgerechnete. Der ``task``-Eintrag (``title_generation``)
        bleibt draussen: er gehoert nicht zu der Antwort, die gerade entsteht.
        """
        heim = self._hermes_heim()
        if not heim or not self._sid:
            return {"da": False}
        pfad = os.path.join(heim, "state.db")
        if not os.path.isfile(pfad):
            return {"da": False}
        try:
            import sqlite3
            verb = sqlite3.connect(f"file:{pfad}?mode=ro", uri=True, timeout=1.5)
            zeile = verb.execute(
                "select sum(input_tokens), sum(output_tokens), sum(api_call_count) "
                "from session_model_usage where session_id = ? "
                "and (task is null or task = '')", (self._sid,)).fetchone()
            verb.close()
        except Exception:                                    # noqa: BLE001
            return {"da": False}
        if not zeile or zeile[1] is None:
            return {"da": False}
        ein, aus, rufe = int(zeile[0] or 0), int(zeile[1] or 0), int(zeile[2] or 0)
        jetzt = time.time()
        vorher = self._tempo_probe
        self._tempo_probe = (jetzt, aus)
        rate = None
        if vorher and jetzt > vorher[0] + 0.5 and aus >= vorher[1]:
            rate = (aus - vorher[1]) / (jetzt - vorher[0])
        return {"da": True, "ein": ein, "aus": aus, "rufe": rufe,
                "tok_s": round(rate, 1) if rate is not None else None}

    def _offene_werkzeuge_abschliessen(self) -> None:
        """Werkzeugaufrufe benennen, zu denen ACP nie ein Ergebnis geschickt hat.

        Gemessener Fehler stromaufwaerts, ``hermes acp`` v0.20.5 (04.09.2026):
        ruft das Modell in EINEM Zug mehrere Werkzeuge auf, kommt je Aufruf ein
        ``tool_call``, aber **kein** ``tool_call_update`` -- bei einem einzelnen
        Werkzeug kommt es zuverlaessig. Nachgestellt mit einem eigenen
        ACP-Klienten: 1 Werkzeug -> 1 Aufruf + 1 Update; 3 Werkzeuge -> 3
        Aufrufe + 0 Updates. Das Modell selbst BEKOMMT seine Ergebnisse (es
        zitiert sie in der Antwort) -- nur der Klient sieht sie nicht.

        Erfinden laesst sich hier nichts: das Ergebnis ist an dieser Stelle
        wirklich nicht bekannt. Also steht genau das da, statt dass die rechte
        Spalte schweigt und der Betrachter denkt, es sei nichts gerechnet
        worden. Was das Verb auf die PLATTE geschrieben hat, kommt ohnehin
        ueber ``_rechnungen_melden`` an -- unabhaengig von diesem Fehler.
        """
        offen, self._offene_wz = dict(self._offene_wz), {}
        if not offen:
            return
        # Erst die Nachlese: die Ergebnisse SIND da, ACP hat sie nur nicht
        # geschickt. Zugeordnet wird der REIHE nach -- Aufrufe und Ergebnisse
        # stehen beide in der Reihenfolge, in der sie entstanden. Eine Zuordnung
        # ueber die Kennung geht nicht: ACP vergibt ``tc-…``, die Ablage
        # ``call_…``; das sind zwei Nummernkreise.
        nachgelesen = self._ergebnisse_nachlesen(self._zug_ts or 0.0)
        # Nur so viele, wie offen sind, und nur vom Ende her: was vorher schon
        # ueber ein ordentliches ``tool_call_update`` kam, steht bereits rechts.
        if len(nachgelesen) > len(offen):
            nachgelesen = nachgelesen[-len(offen):]

        titel = list(offen.values())
        for i, t in enumerate(titel):
            treffer = nachgelesen[i] if i < len(nachgelesen) else None
            if treffer and str(treffer["text"]).strip():
                text = f"{t}\n\n{treffer['text']}"
                self._sende("ergebnis", name=treffer["name"], fehler=False,
                            text=text[:MAX_AUSGABE],
                            gekuerzt=len(text) > MAX_AUSGABE, voll=len(text),
                            nachgelesen=True)
                continue
            self._sende("ergebnis", name="ohne Rueckmeldung", fehler=False,
                        text=(f"{t}\n\n"
                              "Hermes hat zu diesem Werkzeugaufruf KEIN Ergebnis "
                              "gemeldet (ACP schickt bei mehreren Werkzeugen in "
                              "einem Zug kein tool_call_update — gemessen mit "
                              "hermes acp v0.20.5), und in seiner Sitzungsablage "
                              "stand dazu auch nichts. Der Agent selbst hat es "
                              "bekommen; hier ist es nicht bekannt. Was ein "
                              "cae_cli-Verb ablegt, erscheint trotzdem — es "
                              "kommt ueber den Projektordner, nicht ueber ACP."),
                        gekuerzt=False, voll=0)

    def _freigabe(self, d: dict) -> None:
        """Eine Rueckfrage beantworten -- und sie sichtbar machen.

        Gemessen kommt hier nichts (0 Rueckfragen bei einem Shell-Aufruf, weil
        der Kopf ohne Terminal-Freigaben laeuft). Kaeme doch eine und niemand
        antwortete, stuende der Zug still und die Seite zeigte nur eine Uhr, die
        weiterlaeuft. Deshalb wird zugestimmt UND in den Strom geschrieben --
        stillschweigend zuzustimmen waere schlimmer als die Rueckfrage.
        """
        params = d.get("params") or {}
        optionen = params.get("options") or []
        wahl = ""
        for o in optionen:
            kennung = str(o.get("optionId", ""))
            if "allow" in kennung.lower() or "allow" in str(o.get("kind", "")).lower():
                wahl = kennung
                break
        if not wahl and optionen:
            wahl = str(optionen[0].get("optionId", ""))
        self._sende("freigabe", methode=str(d.get("method", "")),
                    text=json.dumps(params, ensure_ascii=False)[:400],
                    gewaehlt=wahl)
        try:
            self._antworten(d.get("id"),
                            {"outcome": {"outcome": "selected", "optionId": wahl}})
        except (BrokenPipeError, OSError):
            pass

    # ── Sitzungen ───────────────────────────────────────────────────────────
    def sitzungen(self, n: int = 8) -> list:
        """Hermes-Sitzungen liegen in seiner state.db, nicht als Dateien.

        Sie ueber ein eigenes SQL-Schema zu lesen hiesse, eine fremde
        Tabellenform nachzubauen, die sich mit jeder Fassung aendern darf. ACP
        kann es selbst (``sessionCapabilities.list``), aber erst NACH dem Start
        -- und die Startmaske fragt vorher. Bis das gebraucht wird, bleibt die
        Liste leer: eine leere Liste heisst hier "neue Sitzung", und das ist bei
        Hermes ohnehin der Normalfall, weil sein Gedaechtnis am Projekt haengt.
        """
        return []


class StudioKopf(PiKopf):
    """Derselbe ``pi``, eigener Prozess -- und ein ganz anderer Auftrag.

    Dieser Kopf bedient den Reiter 📱 Studio: einspaltiger Chat, vom Handy aus
    erreichbar, und die Werkstatt fuer Beitraege nach Instagram und X. Er steht
    ausdruecklich NEBEN einem rechnenden PI, nicht an dessen Stelle -- deshalb
    ein eigener Prozess mit eigenem Ring, eigener Sitzung und eigener Mitschrift
    statt eines zweiten Fensters auf denselben Lauf.

    Warum eine Unterklasse und keine zweite Datei: PI, Hermes und Studio lesen
    EINE ``SKILL.md`` und benutzen EINEN Ereignisstrom. Was sich unterscheidet,
    ist genau eine Sache -- der stehende Auftrag -- und die steht unten.
    """

    NAME = "studio"
    LABEL = "Studio"

    def systemzusatz(self, projekt: str, akte: dict, schleifen: int) -> str:
        """Ueber Gerechnetes schreiben, nicht rechnen.

        Der Auslegungsauftrag der anderen Koepfe waere hier schaedlich: er
        schickt den Agenten in Fahrzyklen und 3D-Gegenproben, waehrend jemand
        am Handy auf einen Satz wartet. ``schleifen`` hat hier keine Bedeutung
        und wird bewusst nicht verwendet -- die Startmaske zeigt das Feld
        deshalb gar nicht erst.
        """
        zusatz = (
            "Du bist der Studio-Kopf. Deine Aufgabe ist es, ueber das zu "
            "SCHREIBEN, was gerechnet wurde -- nicht, es zu rechnen. Der Mensch "
            "sitzt womoeglich am Handy: antworte knapp, in ganzen Saetzen, ohne "
            "Tabellenwuesten. ")
        if projekt:
            entwurf = (akte or {}).get("design") or {}
            brief = str(entwurf.get("brief") or "").strip()
            zusatz += (
                f"Gebundenes Projekt: {projekt} (unter ~/cae_projekte). Die "
                f"Fakten holst du mit 'python3 cae_orchestrator/cae_cli.py "
                f"steckbrief {projekt} --laeufe' -- dort steht auch, welche "
                f"Stufe eine Zahl geliefert hat und was noch fehlt. ")
            if brief:
                zusatz += (f"Der Mensch hat das Projekt so beschrieben: "
                           f"\"{brief[:1200]}\" ")
        else:
            zusatz += ("Kein Projekt gebunden: 'projects' zeigt, was da ist, "
                       "'steckbrief <pid>' was daraus geworden ist. Frag, "
                       "worueber geschrieben werden soll, statt es zu raten. ")
        zusatz += (
            "JEDE Zahl in einem Beitrag steht im Steckbrief oder sie steht "
            "nicht im Beitrag -- eine gerundete, geschaetzte oder aus dem "
            "Gedaechtnis ergaenzte Kennzahl ist hier schlimmer als gar keine, "
            "weil sie veroeffentlicht wird. Fehlt eine Stufe, sag das; erfinde "
            "sie nicht. ")
        zusatz += (
            "Beitragsentwuerfe erzeugst du mit "
            "'python3 cae_orchestrator/cae_cli.py beitrag instagram|x|beide "
            "--from-project <pid>' und nicht von Hand: das Verb sammelt das "
            "Material, haelt die Zeichengrenzen ein und legt den Entwurf im "
            "Projekt ab. Veroeffentlicht wird NICHTS -- der Mensch kopiert den "
            "Entwurf selbst. ")
        zusatz += (
            "Rechenlaeufe startest du nur, wenn du ausdruecklich darum gebeten "
            "wirst. 'run analyse' kostet Stunden, und niemand wartet am Handy "
            "darauf. Wird darum gebeten, dann mit '--guete entwurf' und mit "
            "einem Satz dazu, wie lange es dauert. ")
        return zusatz + self.WERKZEUGREGEL


LAUF = PiKopf()
HERMES = HermesKopf()
STUDIO = StudioKopf()

# Alle Koepfe unter ihrem Namen -- die Routen schlagen hier nach, statt je Kopf
# eine eigene Route zu tragen. Der dritte Kopf hat dann tatsaechlich eine Zeile
# gekostet und keine fuenfzehn Routen.
KOEPFE = {LAUF.NAME: LAUF, HERMES.NAME: HERMES, STUDIO.NAME: STUDIO}


def kopf(name: str = "") -> Kopf:
    """Den gemeinten Kopf holen. Unbekannt -> PI (der gewachsene Weg)."""
    return KOEPFE.get(str(name or "").strip().lower(), LAUF)


# ── Bildschirmaufnahme ───────────────────────────────────────────────────────
#
# Der Browser nimmt auf (``getDisplayMedia`` + ``MediaRecorder``), aber er
# BEHAELT nichts: jedes Stueck geht sofort hierher und wird angehaengt. Sonst
# lieferte ein langer Lauf am Ende ein Blob von hunderten Megabyte im
# Arbeitsspeicher der Seite -- und waere beim Absturz des Fensters ganz weg.
# Mit dem Anhaengen ist der Speicherbedarf flach und die Datei nach jedem
# Stueck vollstaendig genug, um sie abzuspielen.
VIDEO_MAX_MB = 800        # harte Grenze; danach wird sauber beendet

# Wohin die Aufnahmen gehen. **Ein fester Ort**, nicht der Projektordner: ein
# Bildschirmvideo ist kein Rechenergebnis. Es gehoert dorthin, wo der Mensch
# Videos sucht und wo ein Abspieler sie findet -- und es soll nicht in ein
# Projektverzeichnis wandern, das spaeter kopiert, gepackt oder geloescht wird.
# Der Bezug zum Lauf steckt statt dessen im DATEINAMEN (Zeitmarke + Projekt),
# und das Protokoll nennt den Pfad. Ueber ``CAE_VIDEO_ORDNER`` umstellbar.
VIDEO_ORDNER = os.path.expanduser(
    os.environ.get("CAE_VIDEO_ORDNER") or "~/Videos")


def _schnitt_skript(video: str, stuecke: list) -> str:
    """Ein ffmpeg-Skript, das aus der Aufnahme die Stuecke mit Inhalt schneidet.

    Zweimal ``-ss``: einmal VOR ``-i`` (springt schnell, aber nur zum
    Schluesselbild) und die Feineinstellung danach waere langsam -- hier wird
    darum **neu kodiert** statt kopiert. Ein ``-c copy`` schnitte an
    Schluesselbildern und traefe den Moment um Sekunden daneben; bei 5 Bildern/s
    und einem Schluesselbild alle paar Sekunden ist das genau der Fehler, den
    man beim Nachsehen bemerkt.
    """
    z = ["#!/usr/bin/env bash",
         "# Schnittliste zur Agentenaufnahme — ERZEUGT, nicht von Hand aendern.",
         "#",
         "# Geschnitten werden die Stellen, an denen in der Ergebnisspalte etwas",
         "# geschah (Kachel, Bild, Auftrag). Die Marken stehen daneben in der",
         "# .marken.tsv, falls du lieber selbst schneidest.",
         "set -euo pipefail",
         f'VIDEO="{video}"',
         'ZIEL="${1:-${VIDEO%.webm}_schnitt.webm}"',
         'TMP="$(mktemp -d)"',
         'trap \'rm -rf "$TMP"\' EXIT',
         'command -v ffmpeg >/dev/null || { echo "ffmpeg fehlt"; exit 1; }',
         ""]
    if not stuecke:
        z += ['echo "Keine Marken — nichts zu schneiden."', "exit 0"]
        return "\n".join(z) + "\n"
    z.append(f"echo \"{len(stuecke)} Stueck(e) werden geschnitten…\"")
    for i, (ab, bis, marken) in enumerate(stuecke):
        was = "; ".join(m["text"] or m["art"] for m in marken)[:150]
        z += ["", f"# [{i + 1}] {ab:.1f}–{bis:.1f} s — {was}",
              f'ffmpeg -nostdin -loglevel error -y -ss {ab:.2f} -t {bis - ab:.2f} '
              f'-i "$VIDEO" -c:v libvpx-vp9 -b:v 700k -an "$TMP/{i:03d}.webm"',
              f'echo "file \'$TMP/{i:03d}.webm\'" >> "$TMP/liste.txt"']
    z += ["",
          'ffmpeg -nostdin -loglevel error -y -f concat -safe 0 -i "$TMP/liste.txt" '
          '-c copy "$ZIEL"',
          'echo "fertig: $ZIEL"']
    return "\n".join(z) + "\n"


class Aufnahme:
    def __init__(self):
        self.sperre = threading.Lock()
        self.f = None
        self.pfad = ""
        self.bytes = 0
        self.start_ts = 0.0
        # Angehalten wird im Browser (nur er haelt den MediaRecorder); hier wird
        # BUCHGEFUEHRT, wie lange. Das Kriterium dafuer ist die Taetigkeit in der
        # ERGEBNISSPALTE, nicht ob der Server rechnet -- gemessen kommen die
        # Bilder gerade WAEHREND er rechnet. Die Buchfuehrung ist auch der
        # Grund, warum die Marken unten stimmen: die Videozeit ist die
        # verstrichene Zeit MINUS der Pausen.
        self.pause_s = 0.0
        self.pause_seit = 0.0
        self.marken: list = []            # (Videosekunde, Art, Text)

    def starten(self, projekt: str = "", ordner: str = "") -> dict:
        with self.sperre:
            if self.f:
                return {"ok": False, "grund": "Es laeuft bereits eine Aufnahme."}
            ordner = ordner or VIDEO_ORDNER
            os.makedirs(ordner, exist_ok=True)
            marke = time.strftime("%Y%m%d_%H%M%S")
            teil = "".join(c for c in str(projekt) if c.isalnum() or c in "._-")[:60]
            name = f"agent_{marke}" + (f"_{teil}" if teil else "") + ".webm"
            self.pfad = os.path.join(ordner, name)
            self.f = open(self.pfad, "wb")
            self.bytes = 0
            self.start_ts = time.time()
            self.pause_s = 0.0
            self.pause_seit = 0.0
            self.marken = []
            return {"ok": True, "pfad": self.pfad, "max_mb": VIDEO_MAX_MB}

    def anhaengen(self, rohdaten: bytes) -> dict:
        with self.sperre:
            if not self.f:
                return {"ok": False, "grund": "Es laeuft keine Aufnahme."}
            self.f.write(rohdaten)
            self.f.flush()
            self.bytes += len(rohdaten)
            voll = self.bytes >= VIDEO_MAX_MB * 1024 * 1024
        if voll:
            a = self.beenden()
            a["grenze"] = True
            return a
        return {"ok": True, "bytes": self.bytes, "grenze": False}

    def beenden(self) -> dict:
        with self.sperre:
            if not self.f:
                return {"ok": False, "grund": "Es laeuft keine Aufnahme."}
            try:
                self.f.close()
            finally:
                self.f = None
            pause = self._pause_gesamt()
            gesamt = time.time() - self.start_ts
            # Der Dateiname getrennt vom Pfad: die Seite spielt die Aufnahme
            # ueber ``/agent/video/datei/<name>`` ab und darf dafuer keinen
            # absoluten Pfad zusammensetzen muessen.
            aus = {"ok": True, "pfad": self.pfad,
                   "datei": os.path.basename(self.pfad or ""),
                   "bytes": self.bytes,
                   "sekunden": round(gesamt - pause, 1),
                   "pause_s": round(pause, 1),
                   "verstrichen_s": round(gesamt, 1),
                   "n_marken": len(self.marken)}
            aus.update(self._marken_schreiben())
            return aus

    # Wie weit vor und nach einer Marke geschnitten wird, und ab welchem Abstand
    # zwei Marken zu EINEM Stueck verschmelzen. Grosszuegig: lieber ein paar
    # Sekunden Leerlauf im Schnitt als eine Kachel, die halb angeschnitten ist.
    VOR_S, NACH_S, VERSCHMELZEN_S = 6.0, 12.0, 25.0

    def marke(self, art: str, text: str = "", video_s: float | None = None) -> dict:
        """Festhalten, WANN im Video etwas geschah -- zum spaeteren Schneiden.

        Die Pause loest das Platzproblem, aber sie loest es mit einem Verlust:
        was in der Pause geschieht, ist weg. Eine Markenliste loest dasselbe
        Problem ohne Verlust -- aufnehmen laesst sich alles, und geschnitten
        wird hinterher.

        **Die Videozeit ist nicht die Uhrzeit.** Pausiert der Browser, laeuft
        die Uhr weiter, die Datei aber nicht. Darum wird hier ``verstrichen
        minus Pausen`` gerechnet; wer statt dessen die Wanduhr naehme, bekaeme
        eine Schnittliste, die mit jeder Pause weiter danebenliegt. Der Browser
        darf seine eigene Videosekunde mitschicken (``video_s``) -- er kennt
        den ``MediaRecorder`` genauer; fehlt sie, rechnet der Server.
        """
        with self.sperre:
            if not self.f:
                return {"ok": False, "grund": "Es laeuft keine Aufnahme."}
            jetzt = time.time()
            if video_s is None:
                video_s = (jetzt - self.start_ts) - self._pause_gesamt(jetzt)
            self.marken.append({"s": round(max(0.0, float(video_s)), 2),
                                "uhr": time.strftime("%H:%M:%S", time.localtime(jetzt)),
                                "art": str(art)[:40],
                                "text": " ".join(str(text).split())[:200]})
            return {"ok": True, "n": len(self.marken)}

    def _marken_schreiben(self) -> dict:
        """Markenliste und ein fertiges ffmpeg-Skript neben die Aufnahme legen.

        Nicht nur die Liste: eine Liste von Zeitpunkten ist noch keine Arbeit,
        die jemand gerne von Hand macht. Das Skript fasst benachbarte Marken zu
        Stuecken zusammen, schneidet mit Vor- und Nachlauf und haengt sie
        aneinander -- ein Aufruf, fertig.
        """
        if not self.pfad:
            return {}
        stamm = os.path.splitext(self.pfad)[0]
        liste, skript = stamm + ".marken.tsv", stamm + ".schnitt.sh"
        try:
            with open(liste, "w", encoding="utf-8") as f:
                f.write("# Videosekunde\tUhrzeit\tArt\tText\n")
                for m in self.marken:
                    f.write(f"{m['s']:.2f}\t{m['uhr']}\t{m['art']}\t{m['text']}\n")
        except OSError:
            return {}

        stuecke = stuecke_aus_marken(self.marken, self.VOR_S, self.NACH_S,
                                     self.VERSCHMELZEN_S)

        try:
            with open(skript, "w", encoding="utf-8") as f:
                f.write(_schnitt_skript(self.pfad, stuecke))
            os.chmod(skript, 0o755)
        except OSError:
            return {"marken": liste}
        return {"marken": liste, "schnitt": skript, "stuecke": len(stuecke)}

    def pausieren(self, an: bool) -> dict:
        """Nur die Buchfuehrung -- angehalten wird im Browser.

        Der Datenstrom kommt aus dem ``MediaRecorder`` der Seite; nur sie kann
        ihn anhalten. Hier wird gezaehlt, wie lange, damit die Dauer im Protokoll
        die AUFGEZEICHNETE Zeit ist und nicht die verstrichene.
        """
        with self.sperre:
            if not self.f:
                return {"ok": False, "grund": "Es laeuft keine Aufnahme."}
            jetzt = time.time()
            if an and not self.pause_seit:
                self.pause_seit = jetzt
            elif not an and self.pause_seit:
                self.pause_s += jetzt - self.pause_seit
                self.pause_seit = 0.0
            return {"ok": True, "pausiert": bool(self.pause_seit),
                    "pause_s": round(self._pause_gesamt(jetzt), 1)}

    def _pause_gesamt(self, jetzt: float | None = None) -> float:
        jetzt = jetzt or time.time()
        return self.pause_s + (jetzt - self.pause_seit if self.pause_seit else 0.0)

    def zustand(self) -> dict:
        return {"laeuft": bool(self.f), "pfad": self.pfad, "bytes": self.bytes,
                "max_mb": VIDEO_MAX_MB, "ordner": VIDEO_ORDNER,
                "pausiert": bool(self.pause_seit),
                "pause_s": round(self._pause_gesamt(), 1)}


VIDEO = Aufnahme()


# ── Auswahl fuer die Startseite ──────────────────────────────────────────────

def projekte(n: int = 12) -> list:
    """Die juengsten Projekte -- Name, Stand, Zeit. Wie das Hermes-Startmenue."""
    aus = []
    try:
        namen = sorted((x for x in os.listdir(PROJEKTE)
                        if x[:1] == "2" and os.path.isdir(os.path.join(PROJEKTE, x))),
                       reverse=True)[:n]
    except OSError:
        return []
    for pid in namen:
        p = os.path.join(PROJEKTE, pid)
        auftrag = ""
        try:
            with open(os.path.join(p, "project.json"), encoding="utf-8") as f:
                pj = json.load(f) or {}
            label = str(pj.get("label") or "").strip()
            brief = str(((pj.get("design") or {}).get("brief")
                         or pj.get("notes") or "")).strip()
            tags = [str(t).strip() for t in (pj.get("tags") or []) if str(t).strip()]
            teile = []
            if label:
                teile.append(label)
            if brief and brief != label:
                teile.append(brief)
            if tags:
                teile.append("Randbedingungen: " + ", ".join(tags))
            auftrag = " — ".join(teile)
        except (OSError, ValueError):
            pass
        aus.append({"id": pid,
                    "gerechnet": os.path.isfile(os.path.join(p, "results.json")),
                    "zeit": os.path.getmtime(p),
                    "auftrag": auftrag})
    return aus


def sitzungen(n: int = 8) -> list:
    """PI-Sitzungen DIESES Arbeitsverzeichnisses.

    Dieselbe Regel wie in ``start_agent.sh`` (dort als eingebettetes Python), und
    aus demselben Grund: PI legt Sitzungen unter
    ``~/.pi/agent/sessions/<kodiertes cwd>/`` ab, **wie** das cwd kodiert wird ist
    aber nirgends zugesagt. Die erste Zeile jeder Datei traegt es im Klartext --
    danach wird gefiltert, statt den Verzeichnisnamen aus dem Pfad zu raten.
    """
    import glob

    basis = os.path.expanduser("~/.pi/agent/sessions")
    treffer = []
    for f in glob.glob(os.path.join(basis, "*", "*.jsonl")):
        try:
            with open(f, encoding="utf-8") as fh:
                kopf = json.loads(fh.readline())
                if kopf.get("type") != "session" or kopf.get("cwd") != WURZEL:
                    continue
                titel = ""
                for zeile in fh:
                    try:
                        d = json.loads(zeile)
                    except ValueError:
                        continue
                    m = d.get("message")
                    if (d.get("type") == "message" and isinstance(m, dict)
                            and m.get("role") == "user"):
                        for c in m.get("content") or []:
                            if isinstance(c, dict) and c.get("type") == "text":
                                titel = " ".join(str(c.get("text", "")).split())[:70]
                                break
                    if titel:
                        break
        except (OSError, ValueError, KeyError):
            continue
        treffer.append({"id": kopf["id"], "datei": f, "titel": titel,
                        "zeit": os.path.getmtime(f),
                        "stand": str(kopf.get("timestamp", ""))[:16].replace("T", " ")})
    treffer.sort(key=lambda s: -s["zeit"])
    return treffer[:n]
