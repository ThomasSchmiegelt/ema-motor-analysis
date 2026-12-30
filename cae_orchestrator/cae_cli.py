#!/usr/bin/env python3
"""Kommandozeile für den CAE-Orchestrator — die Werkzeugfläche für Agent-Harnesses.

Gedacht für PI (https://pi.dev) und verwandte Harnesses, die Werkzeuge als **CLI mit
README** einbinden statt als Tool-Schemata. Ein lokales Modell kann 135 Flask-Routen
nicht sinnvoll als 135 Werkzeuge halten; es kann aber `cae_cli.py run em3d` aufrufen
und die Antwort lesen. Deshalb: wenige benannte Verben für den Alltagspfad, plus
``raw`` als Notausgang auf jede beliebige Route.

Bewusste Eigenschaften:
  * **Nur stdlib** (urllib/json/argparse) — wie der Rest des Orchestrators, kein
    ``requests``. Die Datei läuft mit jedem Python 3.10+, auch ohne das venv.
  * **Nur localhost.** Es gibt keinen Weg, eine andere Gegenstelle zu setzen als
    ``--url``, und der Vorgabewert ist http://localhost:5000. Das Repo redet
    absichtlich mit nichts sonst.
  * **Kontextschonend.** Ergebnisse enthalten eingebettete PNGs (``*_b64``,
    ``chart_b64``, ``png``…) mit Megabytes an Base64. Die werden IMMER durch einen
    Platzhalter ersetzt, bevor etwas gedruckt wird — sonst ist der Kontext eines
    lokalen Modells nach einer Antwort voll. ``--full`` hebt nur die Längenkappung
    auf, nicht die Bildfilterung.
  * **Exit-Code als Signal.** 0 = ok, 1 = Fehler der Gegenstelle, 2 = Bedienfehler,
    3 = Server nicht erreichbar, 4 = Zeitüberschreitung beim Warten. Ein Agent soll
    den Zustand am Code erkennen, nicht am Fließtext.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

DEFAULT_URL = os.environ.get("CAE_URL", "http://localhost:5000")
TIMEOUT_S = 30

# Schlüssel, deren Werte eingebettete Binärdaten sind (Base64-PNG/VTP/PDF).
_BLOB_HINTS = ("_b64", "b64", "png", "image", "vtp", "pdf", "frames", "thumb")
EXIT_OK, EXIT_REMOTE, EXIT_USAGE, EXIT_DOWN, EXIT_TIMEOUT = 0, 1, 2, 3, 4


def _is_blob(key: str, val) -> bool:
    if not isinstance(val, str) or len(val) < 512:
        return False
    k = key.lower()
    return any(h in k for h in _BLOB_HINTS) or val[:20].isascii() and len(val) > 20000


def strip_blobs(obj, path=""):
    """Base64-Nutzlasten durch eine Notiz ersetzen. Rekursiv, formerhaltend."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if _is_blob(k, v):
                out[k] = f"<{len(v)} Zeichen Binärdaten entfernt — mit 'fetch' holen>"
            else:
                out[k] = strip_blobs(v, f"{path}.{k}")
        return out
    if isinstance(obj, list):
        if len(obj) > 200 and all(isinstance(x, (int, float)) for x in obj):
            return obj[:20] + [f"... {len(obj) - 20} weitere Zahlen"]
        if len(obj) > 40 and all(isinstance(x, str) and len(x) > 512 for x in obj):
            return [f"<{len(obj)} eingebettete Bilder entfernt>"]
        return [strip_blobs(x, path) for x in obj]
    return obj


def request(method: str, path: str, payload=None, url=DEFAULT_URL, timeout=TIMEOUT_S):
    if not path.startswith("/"):
        path = "/" + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url.rstrip("/") + path, data=data,
                                 headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            ct = r.headers.get("Content-Type", "")
            if "json" in ct:
                return r.status, json.loads(raw.decode() or "null")
            return r.status, {"_content_type": ct, "_bytes": len(raw)}
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, {"error": body[:500]}
    except urllib.error.URLError as e:
        raise SystemExit(_die(f"Server auf {url} nicht erreichbar ({e.reason}). "
                              f"Starten mit: cd cae_orchestrator && ./start.sh", EXIT_DOWN))
    except TimeoutError:
        raise SystemExit(_die(f"Zeitüberschreitung nach {timeout}s an {path}", EXIT_TIMEOUT))


def _die(msg: str, code: int) -> int:
    print(f"FEHLER: {msg}", file=sys.stderr)
    return code


def _oertlicher_fehlschlag(e: BaseException, was: str) -> int:
    """Einen Fehlschlag einer OERTLICHEN Rechnung einordnen und melden.

    Zwei Faelle, die verschieden zu behandeln sind und es bis zum 11.09.2026
    nicht waren (s. ``BEFUNDE.md``):

    * **Ein fehlendes Python-Modul ist kein Befund ueber die Auslegung.**
      ``gmsh`` wird erst IM Aufruf importiert, damit die CLI schlank startet --
      der ``ModuleNotFoundError`` faellt deshalb mitten im Netzbau an, genau
      dort, wo der Fang fuer „gmsh kommt mit dieser Geometrie nicht zurecht"
      steht. Gemeldet wurde „Vernetzung fehlgeschlagen" mit ``EXIT_REMOTE``, und
      das heisst in dieser CLI „Gegenstelle": das Werkzeug hat gerechnet und
      sagt Nein zu deiner Geometrie. Wer das liest, aendert ``magDist`` oder
      ``mesh_mm`` und bekommt denselben Satz. Richtig ist ``EXIT_USAGE`` und ein
      Text, der den **Interpreter** nennt -- ``gmsh`` steht in
      ``requirements.txt`` und liegt damit nur in der venv.
    * **Alles andere** ist ein echter Fehlschlag der Rechnung: ``EXIT_REMOTE``.

    Und an den beiden Feldstufen stand statt einer benannten Konstante die
    nackte ``4`` -- in dieser CLI die **Zeitueberschreitung**. Jeder Fehlschlag
    wurde also als „zu lang" gemeldet, was zum Vergroebern des Netzes oder zum
    Heraufsetzen der Zeitgrenze einlaedt und beides nichts hilft.

    ``was`` benennt den Schritt (``"Vernetzung"``, ``"Feldlauf"`` …) und steht
    nur im Text der ECHTEN Fehlschlaege; ein fehlendes Modul bekommt seinen
    eigenen Satz, weil der Schritt gar nicht angefangen hat.
    """
    modul = getattr(e, "name", None) if isinstance(e, ImportError) else None
    if not modul:
        return _die(f"{was} fehlgeschlagen: {type(e).__name__}: {e}", EXIT_REMOTE)

    venv = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "venv", "bin", "python")
    wie = (f"{venv} {os.path.basename(__file__)} …" if os.path.isfile(venv)
           else "dem Python der venv (s. requirements.txt)")
    return _die(
        f"Modul '{modul}' fehlt in diesem Python ({sys.executable}) — "
        f"{was} hat deshalb NICHT begonnen. Die Auslegung ist damit "
        f"NICHT beanstandet: an ihr wurde nichts geprueft. Aufruf mit {wie}",
        EXIT_USAGE)


def emit(obj, args) -> int:
    obj = strip_blobs(obj)
    text = json.dumps(obj, indent=2, ensure_ascii=False, default=str)
    limit = None if getattr(args, "full", False) else 12000
    if limit and len(text) > limit:
        text = (text[:limit] + f"\n... [{len(text) - limit} Zeichen gekürzt — "
                               f"engeren Abschnitt wählen oder --full]")
    print(text)
    return EXIT_OK


# ── Verben ──────────────────────────────────────────────────────────────────────

def cmd_status(args) -> int:
    code, st = request("GET", "/status", url=args.url)
    if args.json:
        return emit(st, args)
    print(f"Zustand   : {st.get('status')}")
    print(f"Fortschritt: {st.get('progress')} %")
    print(f"Projekt   : {st.get('project_id') or '—'}")
    for line in (st.get("log") or [])[-args.log_lines:]:
        print(f"  {line}")
    return EXIT_OK if code < 400 else EXIT_REMOTE


def _skill_pfad() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".agents", "skills",
                        "cae-orchestrator", "SKILL.md")


def hilfe_text(verb: str | None, max_zeichen: int = 6000) -> str:
    """Die Stellen des Skills zu EINEM Verb -- statt der ganzen Datei.

    SKILL.md ist rund 126 kB (etwa 39.000 Token); bei einem Kontextfenster von 98.304 Token
    waere ein einziges Lesen mehr als die Haelfte des Fensters, und gemessen sprang PIs
    Eingabe nach dem Skill von 8.000 auf 25.000 Token. Hier kommt nur, was zum Verb gehoert:
    zuerst seine Tabellenzeile, dann Ueberschriften, die es nennen, dann Absaetze mit
    ``cae_cli.py <verb>``. Ohne Verb: die Verbliste mit je einem Satz.
    """
    try:
        with open(_skill_pfad(), encoding="utf-8") as f:
            zeilen = f.read().split("\n")
    except OSError as e:
        return f"Skill nicht lesbar: {e}"
    if not verb:
        out = ["Verben (Details: cae_cli.py hilfe <verb>; Optionen: cae_cli.py <verb> --help):"]
        for z in zeilen:
            m = re.match(r"^\| `([a-z0-9_-]+)[^`]*` \| (.*)", z)
            if m and not z.startswith("| `pmsm") and len(out) < 80:
                satz = re.sub(r"[*`]", "", m.group(2)).split(". ")[0][:110]
                out.append(f"  {m.group(1):<14} {satz}")
        return "\n".join(out)
    v = verb.strip().lower()
    treffer: list[tuple[int, str]] = []
    # Absaetze: durch Leerzeilen getrennt; Tabellenzeilen zaehlen einzeln
    bloecke, akt = [], []
    for z in zeilen:
        if z.startswith("|") or not z.strip():
            if akt:
                bloecke.append("\n".join(akt)); akt = []
            if z.startswith("|"):
                bloecke.append(z)
        else:
            akt.append(z)
    if akt:
        bloecke.append("\n".join(akt))
    # Ueberschrift-Abschnitte: von der Ueberschrift bis zur naechsten gleicher oder hoeherer Stufe
    for i, z in enumerate(zeilen):
        m = re.match(r"^(#+) .*" + re.escape(v) + r"\b", z, re.I)
        if m:
            ende = len(zeilen)
            for j in range(i + 1, len(zeilen)):
                m2 = re.match(r"^(#+) ", zeilen[j])
                if m2 and len(m2.group(1)) <= len(m.group(1)):
                    ende = j
                    break
            treffer.append((1, "\n".join(zeilen[i:ende]).strip()))
    for b in bloecke:
        if re.match(rf"^\| `{re.escape(v)}[ `\]]", b):
            treffer.append((0, b))
        elif b.startswith("#"):
            continue
        elif f"cae_cli.py {v}" in b or re.search(rf"`{re.escape(v)}`", b):
            treffer.append((2, b))
    treffer.sort(key=lambda t: t[0])
    out, n = [], 0
    for _rang, b in treffer:
        b = b if len(b) <= 2500 else b[:2500] + " [...]"
        if n + len(b) > max_zeichen:
            break
        out.append(b); n += len(b)
    if not out:
        return f"Zu '{verb}' steht nichts im Skill. Verben: cae_cli.py hilfe — Optionen: cae_cli.py {verb} --help"
    out.append(f"\n(Optionen und Argumente: cae_cli.py {v} --help)")
    return "\n\n".join(out)


def cmd_hilfe(args) -> int:
    """Skill-Auszug zu einem Verb -- der Weg, den Skill NICHT ganz zu lesen."""
    print(hilfe_text(args.verb, max_zeichen=args.max))
    return EXIT_OK


def cmd_health(args) -> int:
    """Was ist überhaupt rechenbar? Fragt die Werkzeugketten ab."""
    code, st = request("GET", "/status", url=args.url)
    out = {"server": args.url, "erreichbar": code < 400, "pipeline": st.get("status")}
    for name, path in (("solver", "/param_schema"), ("projekte", "/projects")):
        c, b = request("GET", path, url=args.url)
        out[name] = "ok" if c < 400 else f"HTTP {c}"
        if name == "projekte" and c < 400:
            lst = b if isinstance(b, list) else b.get("projects", [])
            out["projekte_anzahl"] = len(lst)
    return emit(out, args)


def cmd_geom(args) -> int:
    """Parameterschema lesen — Namen, Grenzen, Vorgaben.

    Der Server liefert ``{"params": [{key, desc, lo, hi, def, kind, ...}, ...]}``.
    Gefiltert wird über Schlüssel UND Beschreibung, damit auch die deutsche
    Benennung trifft ("Magnet" findet magThick).
    """
    code, sch = request("GET", "/param_schema", url=args.url)
    if code >= 400:
        return emit(sch, args) or EXIT_REMOTE
    params = sch.get("params", sch) if isinstance(sch, dict) else sch
    if not isinstance(params, list):
        return emit(sch, args)
    if args.name:
        q = args.name.lower()
        params = [p for p in params
                  if q in str(p.get("key", "")).lower() or q in str(p.get("desc", "")).lower()]
        if not params:
            return _die(f"kein Parameter enthält '{args.name}' — "
                        f"'geom' ohne Argument listet alle", EXIT_USAGE)
    if args.json or args.full:
        return emit(params, args)
    for p in params:
        rng = (f"{p.get('lo')}…{p.get('hi')}" if p.get("kind") == "num"
               else "/".join(map(str, p.get("choices", []))) or p.get("kind", ""))
        print(f"{str(p.get('key','')):<22} {str(p.get('def','')):>10}   [{rng}]  {p.get('desc','')}")
    print(f"[{len(params)} Parameter]")
    return EXIT_OK


def frischer_payload(flussweg: str = "radial") -> dict:
    """Ein NEUTRALER Grundpayload aus den Schemavorgaben — ohne jedes Altprojekt.

    Warum es den geben muss
    -----------------------

    Bis hierher gab es genau drei Quellen fuer einen Payload: ``--payload`` (90
    Schluessel von Hand, die zuverlaessigste Art, einen Lauf zu verderben),
    ``--payload-file`` und ``--from-project``. Praktisch blieb damit nur
    ``--from-project last``, und daran haengt ein Verhalten, das niemand wollte:
    **jede neue Auslegung erbt Polzahl, Nutzahl, Magnetanordnung, Kuehlung und
    Werkstoffe der vorigen**, obwohl gerade das die Entscheidungen sind, die neu
    zu treffen waeren. Der Skill warnte davor in Prosa — und zeigte in JEDEM
    Beispiel ``--from-project last``, weil es nichts anderes gab. Ein Modell folgt
    den Beispielen, nicht der Warnung.

    ``--frisch`` schliesst die Luecke: die Vorgaben kommen aus
    ``ema_text2ema.SCHEMA``, **derselben** Quelle, aus der auch die Eingabemasken
    und ``/param_schema`` speisen — keine zweite Vorgabetabelle, die driften
    koennte. Das Ergebnis ist ein baubarer, absichtlich unentschiedener
    Ausgangspunkt: nichts daran ist optimiert, und genau deshalb muss danach der
    ``paarvergleich`` laufen.
    """
    import ema_text2ema as T2E

    payload: dict = {"geom": {}}
    for key, spec in T2E.SCHEMA.items():
        if "def" not in spec:
            continue
        wert = spec["def"]
        if spec.get("geom"):
            payload["geom"][key] = wert
        else:
            ziel = _ALIAS.get(key, key)
            payload[ziel] = wert
            spiegel = _MIRROR.get(ziel)
            if spiegel:                       # axial_len fuehrt geom.axialLen mit
                payload[spiegel[0]][spiegel[1]] = wert

    # Einpassen, sonst waere --frisch eine Sackgasse. Gemessen: die rohen
    # Schemavorgaben fallen durch das Layouttor (Taschenkollision, Ueberlappung
    # 4,37 mm) -- die Vorgaben sind je Feld sinnvoll, aber niemand hat sie je
    # ALS SATZ gegeneinander geprueft. Ein Startpunkt, den ``rotor-check`` sofort
    # ablehnt, treibt den Aufrufer genau dorthin zurueck, wovon ihn ``--frisch``
    # abbringen soll. ``ema_screen.einpassen`` ist dieselbe Einpassung, die auch
    # die Vorauswahl und der Paarvergleich fuer JEDE Option fahren -- also keine
    # zweite Vorstellung davon, was baubar heisst.
    # Fahrzyklus und Fahrzeug gehoeren SICHTBAR in den Payload. Fehlten sie, fiel
    # die Pipeline still auf ``cycle="wltp3"`` zurueck -- und das zieht zusaetzlich
    # die Autobahn-Volllastfahrt nach sich, gerechnet am 1600-kg-Pkw. Ein
    # Fahrrad-Nabenmotor bekam so 23 km WLTP und 220 km/h Autobahn, und
    # ``--set cycle=off`` wurde abgewiesen, weil der Schluessel nirgends stand.
    # Vorgabe ist "off": der Zyklus ist eine WAHL am Anfang (Verb ``zyklus``),
    # keine stille Voreinstellung.
    try:
        import ema_drivecycle
        payload["cycle"] = "off"
        payload["cycle_csv"] = ""
        payload["vehicle"] = dict(ema_drivecycle.DEFAULT_VEHICLE)
    except Exception:                                        # noqa: BLE001
        pass

    # Die Magnettasche wird aus ihren WAENDEN gebaut, nicht geraten. Der frueher
    # hier stehende Suchlauf ueber ``magDist`` (er steht unten weiter, fuer alles,
    # was den Wandmodus nicht kennt) drehte an drei Zahlen, von denen keine eine
    # Wand ist: ``magDepthRel``, ``magWidth``, ``magDist``. Gemessen am Agentenlauf
    # 20260907_074942 kostete das VIER Abbrueche am Layouttor hintereinander, jedes
    # Mal mit einem neuen Rateversuch. Im Wandmodus stehen Rand-, d-Achsen- und
    # q-Achsen-Wand fest, ``magDist``/``magDepthRel`` folgen daraus, und gesucht
    # wird nur noch die Laenge (``magWidth = 0`` heisst „Slot fuellen").
    # NUR im frischen Payload: bestehende Projekte tragen ``pocketMode`` in ihrem
    # gespeicherten Payload und aendern sich um keine Ziffer.
    # **Die Scheibe geht hier NICHT weiter.** Alles ab dieser Zeile ist radial:
    # Taschenwaende, Magnetlaenge, Layouttor. Gemessen am 07.10.2026 endete
    # `--frisch --set fluxPath=axial` deshalb mit „Wandmodus: Auch der kuerzeste
    # Magnet passt nicht zwischen die Waende" -- fuer den Agenten war die
    # Axialflussmaschine damit gar nicht anlegbar, obwohl fuenf Stufen sie
    # tragen. Eine Scheibe hat keine Magnettasche; `ema_fluss.axial_vorgabe` ist
    # die EINE Quelle ihrer Startwerte.
    if str(flussweg or "").lower() == "axial":
        import ema_fluss as _FLA
        payload["geom"] = _FLA.axial_vorgabe(payload["geom"])
        return payload

    payload["geom"]["pocketMode"] = "wand"
    payload["geom"]["magWidth"] = 0

    try:
        from ema_screen import einpassen, WAND_BAUFORMEN
        pas = einpassen(payload["geom"])
        if not pas["ok"] and payload["geom"].get("magShape") in WAND_BAUFORMEN:
            # Der Wandmodus kann ehrlich scheitern (zu viele Pole fuer den Laeufer).
            # Dann NICHT stillschweigend auf den Ratemodus zurueckfallen -- lieber
            # der alte Weg mit sichtbarem Grund, als eine Geometrie, die aussieht,
            # als waere sie aus Waenden gebaut.
            payload["geom"]["pocketMode"] = "position"
            payload["geom"]["magWidth"] = T2E.SCHEMA["magWidth"]["def"]
            pas = einpassen(payload["geom"])
        if not pas["ok"] or pas["s_koerper"] < 0.999:
            # Der Stegabstand wird aufgemacht, bis der Magnet UNGESCHMAELERT
            # hineinpasst -- nicht bis er irgendwie hineinpasst.
            #
            # Vorher stand hier ein Erst-Treffer-Abbruch, und der war der Grund
            # fuer die duennen Magnete: ``einpassen`` liefert zu JEDEM magDist das
            # groesstmoegliche ``s_koerper``, und dieser Massstab greift auf
            # ``magWidth`` UND ``magThick`` zugleich. Gemessen an den Vorgaben
            # (V, p=3, magAngle 120, Rotor-Aussen-Ø 188,6 mm):
            #
            #   magDist   s_koerper   magThick   magWidth
            #     2,5 mm     0,44       2,6 mm    19,7 mm   <- erster Treffer
            #     3,0 mm     0,60       3,6 mm    25,8 mm
            #     3,5 mm     0,77       4,6 mm    24,9 mm
            #     4,0 mm     1,00       6,0 mm    24,7 mm   <- ungeschmaelert
            #
            # Der erste Treffer nahm also 56 % der Magnetdicke weg, obwohl ein
            # halber Millimeter mehr Stegabstand den Magneten ganz gelassen
            # haette. Eine duenne Tasche kostet doppelt: ueber die Arbeitsgerade
            # ``h_m/(h_m + mu_r*k_c*g)`` faellt B_gap, und die
            # Entmagnetisierungsreserve faellt mit.
            d0 = float(payload["geom"].get("magDist", 2.0))
            schritt, grenze = 0.5, float(T2E.SCHEMA["magDist"]["hi"])
            bestes = pas if pas["ok"] else None
            d = d0
            while d < grenze:
                d += schritt
                versuch = einpassen(dict(payload["geom"], magDist=round(d, 2)))
                if not versuch["ok"]:
                    continue
                if bestes is None or versuch["s_koerper"] > bestes["s_koerper"] + 1e-9:
                    bestes = versuch
                if bestes["s_koerper"] >= 0.999:      # mehr geht nicht
                    break
            if bestes is not None:
                pas = bestes
        payload["geom"] = pas["geom"]
    except Exception:                          # noqa: BLE001 — lieber roh als gar nicht
        pass
    return payload


def _flussweg_aus_set(args) -> str:
    """Den gewuenschten Flussweg aus den ``--set``-Zuweisungen lesen.

    Er muss VOR dem Bau des frischen Payloads bekannt sein: ``--set`` wird
    danach angewandt, und bis dahin ist die halbe radiale Einpassung schon
    gelaufen (und bei einer Scheibe gescheitert). Deshalb hier ein Blick voraus
    statt einer zusaetzlichen Flagge -- der Agent soll EINEN Schluessel kennen
    (`fluxPath`), nicht zwei Wege, ihn zu setzen.
    """
    for z in (getattr(args, "set", None) or []):
        k, _, v = str(z).partition("=")
        if k.strip() in ("fluxPath", "geom.fluxPath"):
            w = v.strip().strip('"\'').lower()
            if w in ("axial", "afpm", "scheibe", "scheibenlaeufer"):
                return "axial"
    return "radial"


def _load_payload(args) -> dict:
    if getattr(args, "frisch", False):
        return frischer_payload(_flussweg_aus_set(args))
    if args.payload_file:
        with open(args.payload_file, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("payload", data)
    if args.payload:
        return json.loads(args.payload)
    if args.from_project:
        pid = _newest_project() if args.from_project == "last" else args.from_project
        args._pid = pid          # wer den Payload stellt, benennt auch das Projekt
        meta = os.path.join(PROJECTS_ROOT, pid, "meta.json")
        try:
            with open(meta, encoding="utf-8") as f:
                return json.load(f)["payload"]
        except FileNotFoundError:
            raise SystemExit(_die(f"Kein meta.json fuer Projekt '{pid}' — "
                                  f"'projects' zeigt die vorhandenen.", EXIT_USAGE))
    raise SystemExit(_die("Kein Payload: --payload, --payload-file oder --from-project "
                          "angeben.", EXIT_USAGE))


# ── Parameter setzen (--set) ────────────────────────────────────────────────────
#
# Der Payload eines Laufs hat ~90 Schlüssel (63 davon in ``geom``); ihn von Hand zu
# schreiben ist für ein Modell die verlässlichste Art, einen Lauf zu verderben.
# Deshalb: eine bestehende Auslegung als Grundlage nehmen und einzelne Werte ändern.
#
# Zwei Wissensquellen, bewusst verschieden behandelt:
#   * ``/param_schema`` — der kuratierte Satz mit Grenzen, Typen und Auswahllisten.
#     Wer dort steht, wird GEPRUEFT und automatisch nach ``geom`` bzw. auf die obere
#     Ebene einsortiert (Feld ``in_geom``). Seit der Schemaerweiterung deckt er auch
#     die Feinparameter ab (``adv``: magLayers, poleArcFrac, conductorsPerSlot,
#     Flusssperren, Wuchtbohrungen …) — genau die, die vorher nur deshalb durchgingen,
#     weil sie zufaellig schon im Grundpayload standen: ohne Grenze, ohne Typ.
#   * der Grundpayload selbst — alles Weitere (reine CAD-Schalter wie ``genBearingA``
#     oder ``splineTeeth``). Kein Schema, also keine Grenzen; gesetzt wird dort, wo der
#     Schluessel schon liegt. Erfundene Namen fallen genau hier durch.
#
# Grenzverletzungen werden ABGEWIESEN, nicht stillschweigend geklemmt: ein geklemmter
# Wert sieht für den Aufrufer wie ein angenommener aus, und der Bericht rechnet dann
# eine andere Maschine als die bestellte. ``--force`` hebt die Pruefung auf.

PROJECTS_ROOT = os.path.expanduser("~/cae_projekte")

# Der Schemaname ist NICHT ueberall der Payloadname: /param_schema spiegelt das
# Vokabular von ``ema_text2ema.SCHEMA`` (Text -> Entwurf), der Payload das der Pipeline.
# Gegen ein reales meta.json geprueft weicht genau EIN Schluessel ab:
#   axialLen — ``ema_pipeline`` liest ``data["axial_len"]`` (:1547, :1619) von der oberen
#   Ebene. ``geom["axialLen"]`` existiert als Spiegel und wird nur als Rueckfall gelesen
#   (``server.py:2093``); ohne diese Tabelle landete der Wert in einem toten Schluessel.
_ALIAS  = {"axialLen": "axial_len"}            # Schemaname -> Payloadname
_MIRROR = {"axial_len": ("geom", "axialLen")}  # Payloadname -> mitzufuehrender Spiegel

# Schreibweisen, die das Werkzeug SELBST benutzt, aber nicht als Wert annimmt.
# Anlass ist gemessen (Lauf 20260907_074942, [04:56] bis [30:44]): der zulaessige
# Wert heisst ``rundraht`` mit EINEM d, das deutsche Wort ist ``Runddraht`` mit
# zweien -- und ``ema_wicklung.ART_LABEL["rundraht"]`` schreibt genau das hin. Der
# Agent gab die richtige deutsche Schreibweise ein, wurde abgewiesen, und verbrachte
# danach rund 25 Minuten und ~60 Aufrufe damit, sich den Unterschied zwischen den
# beiden Zeichenketten vorzurechnen (``cand.count('d')``, ``[c for c in g]``, eine
# foermliche Zuruecknahme, dann derselbe Fehler wieder). Ein Wert, den das Werkzeug
# in seinen eigenen Beschriftungen so schreibt, darf nicht am Namen scheitern.
# Umbenannt wird der Enum-Wert NICHT: er steht in ``ema_wicklung.ARTEN``, im
# erzeugten FreeCAD-Skript, in vier Testdateien und in jeder gespeicherten
# meta.json. Ein Alias kostet drei Zeilen, eine Umbenennung bricht die Altprojekte.
_ALIAS_WERT = {
    "windingType": {"runddraht": "rundraht"},
}

_SCHEMA_CACHE: dict | None = None


def param_schema(url: str) -> dict:
    """{key: spec} aus /param_schema, einmal je Prozess geholt."""
    global _SCHEMA_CACHE
    if _SCHEMA_CACHE is None:
        code, body = request("GET", "/param_schema", url=url)
        if code >= 400:
            raise SystemExit(_die(f"Parameterschema nicht lesbar (HTTP {code})", EXIT_REMOTE))
        _SCHEMA_CACHE = {p["key"]: p for p in (body or {}).get("params", [])}
    return _SCHEMA_CACHE


def _parse_value(raw: str):
    """JSON zuerst — so bleiben 12, 1.5, true, null und [1,2] das, was sie sind.
    Alles Uebrige ist Text (``magShape=v`` muss ohne Anfuehrungszeichen gehen).

    ``@datei`` liest den Wert aus einer Datei. Das ist fuer genau einen Fall da,
    der sonst nicht geht: ein selbst definierter Fahrzyklus (``cycle_csv``) sind
    hunderte Zeilen und taugt nicht als Kommandozeilenargument.
    """
    if raw.startswith("@"):
        with open(os.path.expanduser(raw[1:]), encoding="utf-8") as f:
            return f.read()
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _check_value(key: str, val, spec: dict):
    """(bereinigter Wert, Fehlertext|None, Hinweis|None) gegen eine Schema-Zeile."""
    if spec.get("kind") == "bool":
        # Nur echte Booleans. "true"/1 waeren bequem, aber ``genFluxBarrierQ=1`` liest
        # sich wie eine Anzahl — und die Pipeline prueft mit ``bool(...)``, wo jede
        # nichtleere Zeichenkette wahr ist. Ein Tippfehler wuerde dann still wirken.
        if not isinstance(val, bool):
            return val, f"{key}: true oder false erwartet, '{val}' bekommen", None
        return val, None, None
    if spec.get("kind") == "num":
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return val, f"{key}: Zahl erwartet, '{val}' bekommen", None
        if spec.get("int"):
            if float(val) != int(val):
                return val, f"{key}: ganze Zahl erwartet, {val} bekommen", None
            val = int(val)
        lo, hi = spec.get("lo"), spec.get("hi")
        if lo is not None and val < lo:
            return val, f"{key}: {val} liegt unter der Untergrenze {lo}", None
        if hi is not None and val > hi:
            return val, f"{key}: {val} liegt ueber der Obergrenze {hi}", None
        return val, None, None
    opts = [o.get("value") for o in (spec.get("options") or [])]
    if not opts:
        return val, None, None
    if val in opts:
        return val, None, None
    # Erst die bekannten Schreibweisen (s. _ALIAS_WERT), dann ein Vorschlag. Fuer
    # unbekannte SCHLUESSEL gibt es den difflib-Vorschlag laengst (apply_sets);
    # fuer unbekannte WERTE fehlte er, und genau daran haengt der Lauf oben.
    kurz = str(key).rsplit(".", 1)[-1]
    ersatz = _ALIAS_WERT.get(kurz, {}).get(str(val).strip().lower())
    if ersatz is not None and ersatz in opts:
        return ersatz, None, f"'{val}' als '{ersatz}' gelesen"
    import difflib
    near = difflib.get_close_matches(str(val), [str(o) for o in opts], n=1, cutoff=0.6)
    tipp = f" Meinten Sie '{near[0]}'?" if near else ""
    return val, (f"{key}: '{val}' unbekannt.{tipp} "
                 f"Zulaessig: {', '.join(map(str, opts))}"), None


def _locate(key: str, payload: dict, schema: dict):
    """(Container, Name) — wohin der Wert gehoert; None, wenn der Name nirgends vorkommt."""
    if "." in key:                                    # expliziter Pfad, z. B. vehicle.mass_kg
        parts = key.split(".")
        node = payload
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return (node, parts[-1]) if isinstance(node, dict) else None
    spec = schema.get(key)
    if spec is not None:
        geom = payload.setdefault("geom", {})
        want, other = (geom, payload) if spec.get("in_geom") else (payload, geom)
        if key not in want and key in other:
            return "drift"          # Schema und Payload sind sich uneins — s. _ALIAS
        return want, key
    if key in payload:
        return payload, key
    geom = payload.get("geom")
    if isinstance(geom, dict) and key in geom:
        return geom, key
    return None


def echo_sets(applied) -> None:
    """Die angewandten ``--set`` ausgeben -- an EINER Stelle formatiert.

    Die Notiz gehoert dazu und stand frueher nur beim Verb ``run``: an den acht
    anderen Aufrufstellen war eine umgeschriebene Schreibweise (``runddraht`` ->
    ``rundraht``) oder ein aus den Waenden nachgezogener Sitz zwar wirksam, aber
    unsichtbar -- und eine Aenderung, die man nicht sieht, ist eine, die man beim
    naechsten Mal wieder nicht erwartet.
    """
    for a in applied or []:
        mark = "" if a.get("geprueft") else "  (ohne Schema, ungeprueft)"
        if a.get("notiz"):
            mark += f"  [{a['notiz']}]"
        print(f"  {a['key']}: {a['alt']} -> {a['neu']}{mark}")


def apply_sets(payload: dict, assignments, url: str, force: bool = False):
    """``--set`` anwenden. Sammelt ALLE Fehler, statt beim ersten abzubrechen —
    ein Agent soll in einem Durchgang erfahren, was falsch war."""
    import difflib
    schema = param_schema(url) if assignments else {}
    applied, errors = [], []
    for item in assignments or []:
        if "=" not in item:
            errors.append(f"'{item}': erwartet wird KEY=WERT")
            continue
        key, raw = item.split("=", 1)
        key = key.strip()
        spec_key = key                       # unter diesem Namen wird geprueft …
        key = _ALIAS.get(key, key)           # … unter diesem geschrieben
        target = _locate(key, payload, schema) if key == spec_key else (payload, key)
        if target == "drift":
            errors.append(f"'{key}': das Schema legt den Wert woanders ab, als der "
                          f"Payload ihn fuehrt — mit Punktpfad eindeutig setzen "
                          f"(geom.{key}=… oder einen anderen Grundpayload waehlen).")
            continue
        if target is None:
            pool = sorted(set(schema) | set(payload) | set(payload.get("geom") or {}))
            near = difflib.get_close_matches(key, pool, n=3, cutoff=0.6)
            errors.append(f"'{key}' steht weder im Schema noch im Grundpayload"
                          + (f" — gemeint war {', '.join(near)}?" if near
                             else " — 'geom' zeigt die bekannten Parameter"))
            continue
        container, name = target
        val = _parse_value(raw)
        # Auch der Punktpfad wird geprueft: 'geom.slotDepth=999' soll nicht stiller
        # an der Schemapruefung vorbeikommen als 'slotDepth=999'. Wer das braucht,
        # nimmt --force.
        spec = schema.get(spec_key.rsplit(".", 1)[-1])
        hinweis = None
        if spec is not None and not force:
            val, err, hinweis = _check_value(spec_key, val, spec)
            if err:
                errors.append(err)
                continue
        old = container.get(name, "<nicht gesetzt>")
        container[name] = val
        note = f"{spec_key} -> {name}" if spec_key != name else None
        if hinweis:
            note = f"{note} ({hinweis})" if note else hinweis
        mirror = _MIRROR.get(name)
        if mirror and isinstance(payload.get(mirror[0]), dict) \
                and mirror[1] in payload[mirror[0]]:
            payload[mirror[0]][mirror[1]] = val
            note = f"{note or name} (+ {mirror[0]}.{mirror[1]})"
        applied.append({"key": spec_key, "alt": old, "neu": val,
                        "geprueft": spec is not None, "notiz": note})

    # Im Wandmodus sind magDist/magDepthRel/magWidth ABGELEITET -- also muessen sie
    # nach JEDER Massaenderung neu abgeleitet werden, nicht nur beim frischen
    # Payload. Ohne das trug ein ``--frisch --set rotorOD=51`` die Magnetlaenge des
    # 188-mm-Laeufers in einen 51-mm-Laeufer: die Tasche stand dann 21,84 mm
    # ausserhalb des Rotors und 5,77 mm in der Bohrung -- also genau der Zustand,
    # gegen den der Wandmodus gebaut ist.
    if applied and isinstance(payload.get("geom"), dict) \
            and str(payload["geom"].get("pocketMode", "")).lower() == "wand":
        vorher = {k: payload["geom"].get(k)
                  for k in ("magDist", "magDepthRel", "magWidth", "magLayerGap")}
        try:
            from ema_screen import einpassen
            pas = einpassen(payload["geom"])
        except Exception as e:                                   # noqa: BLE001
            errors.append(f"Wandmodus: Sitz nicht nachziehbar ({e})")
        else:
            if pas["ok"]:
                payload["geom"] = pas["geom"]
                geaendert = [f"{k} {vorher[k]} -> {pas['geom'].get(k)}"
                             for k in vorher
                             if vorher[k] is not None
                             and abs(float(vorher[k] or 0)
                                     - float(pas["geom"].get(k) or 0)) > 1e-6]
                if geaendert:
                    applied.append({"key": "pocketMode=wand", "alt": "abgeleitet",
                                    "neu": "; ".join(geaendert), "geprueft": True,
                                    "notiz": "Sitz aus den Waenden nachgezogen"})
            else:
                errors.append(f"Wandmodus: {pas['grund']}")
    return applied, errors


def _newest_project() -> str:
    """Juengstes Projekt MIT meta.json — fuer ``--from-project last``.

    Die meta.json ist der Filter, nicht die Zierde: nur die volle Pipeline schreibt sie.
    Ein CAD-Vorschaulauf hinterlaesst ein Projektverzeichnis ohne Payload, und ohne
    diese Bedingung waehlte 'last' nach jedem ``run cad`` einen Ordner, aus dem sich
    kein Lauf ableiten laesst."""
    try:
        cands = [d for d in os.listdir(PROJECTS_ROOT)
                 if not d.startswith("_")
                 and os.path.exists(os.path.join(PROJECTS_ROOT, d, "meta.json"))]
    except OSError:
        cands = []
    if not cands:
        raise SystemExit(_die(
            f"Kein Projekt mit meta.json unter {PROJECTS_ROOT} — 'last' braucht eine "
            f"gerechnete Auslegung als Grundlage, eine CAD-Vorschau genuegt nicht.",
            EXIT_USAGE))
    return max(cands, key=lambda d: os.path.getmtime(os.path.join(PROJECTS_ROOT, d)))


# stage -> (Startroute, Statusroute). Die Statusroute ist NICHT ableitbar: jede Stufe
# hat ihren eigenen Zustand im Server (``_cad_state``, ``_em3d_state`` …), und nur die
# volle Pipeline meldet sich unter ``/status``. Wer hier ``/status`` fuer alle nimmt,
# bekommt beim CAD-Lauf den Zustand der Pipeline zurueck — also "idle" — und haelt den
# Lauf faelschlich fuer fertig.
RUN_ROUTES = {
    "analyse":    ("/analyse",     "/status"),   # volle Pipeline: CAD, 2D-Feld, Struktur, Thermik, Zyklus
    "cad":        ("/cad_preview", "/cad_preview/status"),   # nur die Geometrie bauen
    "em3d":       ("/em3d",        "/em3d/status"),          # 3D-Elmer-Feld
    "em3d_sweep": ("/em3d_sweep",  "/em3d/status"),
    "cfd":        ("/cfd",         "/cfd/status"),           # OpenFOAM-Kühlung
    "oilspray":   ("/oilspray",    "/oilspray/status"),      # Blender/Mantaflow-Ölnebel
    "fluidx3d":   ("/fluidx3d",    "/fluidx3d/status"),      # Lattice-Boltzmann auf der GPU
    "smoke":      ("/smoke_test",  "/smoke_test/status"),
}


def cmd_run(args) -> int:
    route = RUN_ROUTES.get(args.stage)
    if route is None:
        return _die(f"Unbekannte Stufe '{args.stage}'. Bekannt: "
                    f"{', '.join(sorted(RUN_ROUTES))}", EXIT_USAGE)
    path, status_path = route
    payload = _load_payload(args)

    # Rechenguete. Die Regler dafuer (Aufloesung, Netzweite, Bildzahl) stehen in
    # KEINEM Schema -- sie beschreiben nicht die Maschine, sondern wie genau
    # gerechnet wird. Genau deshalb konnte ein Agent sie bisher gar nicht
    # waehlen: '--set fdm_resolution=300' wurde als unbekannt abgewiesen, und
    # jeder Entwurfsversuch lief in Detailgenauigkeit. Die Oberflaeche hatte die
    # Tabelle laengst, die Kommandozeile nicht.
    if getattr(args, "guete", None):
        import ema_text2ema as T2E
        try:
            gesetzt = T2E.guete_anwenden(payload, args.guete)
        except ValueError as e:
            return _die(str(e), EXIT_USAGE)
        print(f"  Guete {T2E.GUETE[args.guete]['label']}: "
              + ", ".join(f"{k}={v}" for k, v in gesetzt.items()))

    # Ein 3D-Lauf gehoert in DAS Projekt, dessen Payload er rechnet. Ohne
    # ``project_id`` nimmt ``/em3d`` das im Server zuletzt aktive Projekt -- und
    # das muss nicht dasselbe sein; dann liegen 2D und 3D derselben Maschine in
    # zwei Projekten und ``em3d.compare_2d`` vergleicht zwei Fremde. Steht der
    # Schluessel erst einmal im Payload, ist er auch mit ``--set`` erreichbar.
    # Explizites Zielprojekt (`--projekt <id>`) in den Payload uebernehmen,
    # damit auch ``run analyse --frisch --projekt <id>`` oder ``run cad --projekt <id>``
    # direkt in ein vorher angelegtes Projekt schreiben (reuse_id in server.py).
    if getattr(args, "projekt", None):
        pdir_ziel = _projekt_pfad(args.projekt)
        if not pdir_ziel:
            return _die(f"Zielprojekt '{args.projekt}' nicht gefunden.", EXIT_USAGE)
        payload["project_id"] = os.path.basename(pdir_ziel)
    elif args.stage in ("em3d", "em3d_sweep"):
        pid = getattr(args, "_pid", "")
        if pid and not payload.get("project_id"):
            payload["project_id"] = pid

    # Fahrzyklus aus dem gemeinsamen Speicher (Verb ``zyklus``) einsetzen --
    # Zyklus UND Fahrzeug, nie einzeln.
    zyk = getattr(args, "zyklus", None)
    if zyk:
        import ema_zyklen
        try:
            ema_zyklen.anwenden(payload, zyk)
        except ValueError as e:
            return _die(str(e), EXIT_USAGE)

    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen — nichts gestartet.",
                    EXIT_USAGE)
    echo_sets(applied)
    if applied and args.stage not in ("cad", "smoke"):
        geom_touched = any(a["geprueft"] or "." in a["key"] for a in applied)
        if geom_touched:
            print("  Hinweis: die Schemagrenzen sagen NICHT, ob die Geometrie baubar "
                  "ist. Bei geaenderter Geometrie zuerst 'run cad --wait' (~1 min).")
    # Welcher Lastfall gerechnet wird, muss VOR dem Lauf dastehen und nicht erst
    # im Ergebnis: eine volle Analyse dauert Stunden, und ein Fahrzyklus, der
    # nicht zur Maschine passt, faellt sonst erst am Bericht auf.
    if args.stage in ("analyse",):
        print("  " + _lastfall_zeile(payload))
        # Schneller Saettigungs-Vorcheck (ms, vor ~8-10 min FreeCAD/FEM):
        # warnt bei >100 % Zahn-/Jochsaettigung und nennt passende Windungszahl.
        try:
            import ema_analysis as _EA
            import ema_saettigung as _ES
            import ema_fluss as _EF
            _g = payload.get("geom") or {}
            if _g and _EF.flussweg(_g) == "radial":
                _bg = float(_EA._analytical_Bgap(_g))
                _ax = float(payload.get("axial_len") or _g.get("axialLen") or 80.0)
                _rpm = float(payload.get("rpm_to") or payload.get("rpm_from") or 0.0)
                _last = float(payload.get("load_nm") or 0.0)
                _iq, _id = (0.0, 0.0)
                if _rpm > 0 and _last > 0:
                    _iq, _id = _EA.estimate_dq_currents(
                        _g, _rpm, _last, b_gap_t=_bg,
                        rpm_base=float(payload.get("rpm_from") or _rpm))
                _sa = _ES.bewerten(_g, _ax, _bg, _iq, _id, payload.get("stator_lam") or "m270_35a")
                if _sa.get("gesaettigt"):
                    print(
                        f"  ⚠ Saettigungs-Vorcheck: {_sa['engstelle'].upper()} bei "
                        f"{_sa['wert_T']:.2f} T / {_sa['B_sat_T']:.2f} T "
                        f"({_sa['ausnutzung'] * 100:.0f} % ausgenutzt, {_sa['blech']}) — "
                        f"lineares Modell wird zu optimistisch! Hebel: groesserer statorOD/axialLen, "
                        f"breiterer Zahn/groesseres Joch oder weniger B_gap/Magnet."
                    )
                if int(_g.get("turnsPerSlot") or 0) == 0:
                    print("  Hinweis: turnsPerSlot=0 (Bezugswicklung 1 Wdg/Nut) — "
                          "fuer Umrichter-Anpassung spaeter 'sicherheit' oder 'umrichter' pruefen.")
        except Exception:                                    # noqa: BLE001
            pass

    if getattr(args, "dry_run", False):
        print(f"[Probelauf — {path} NICHT aufgerufen]")
        return emit(payload, args)

    code, body = request("POST", path, payload, url=args.url)
    if code >= 400:
        emit(body, args)
        return EXIT_REMOTE
    print(json.dumps({"gestartet": args.stage, "route": path, **(body or {})},
                     ensure_ascii=False))
    if args.wait:
        return _wait(args, status_path=status_path)
    print(f"Laeuft. Fortschritt: cae_cli.py wait --status-path {status_path}")
    return EXIT_OK


def cmd_lernen(args) -> int:
    """Selbstlernfunktion: gemessene Regeln aus dem eigenen Bestand + belegte Erfahrungen.

    Exit: 0 = ok, 2 = Erfahrung ohne Beleg abgewiesen."""
    import ema_lernen as L

    if args.was == "zeige":
        if getattr(args, "json", False):
            return emit({"gemessen": L.gemessene_regeln(),
                         "erfahrungen": L.erfahrungen()}, args)
        print(L.als_text())
        return EXIT_OK

    if args.was == "merke":
        if not args.regel or not args.beleg:
            return _die("'lernen merke' braucht --regel und --beleg. "
                        "Eine Erfahrung ohne Beleg wird nicht angenommen.", EXIT_USAGE)
        try:
            satz = L.merke(args.regel, args.beleg, quelle=args.quelle or "")
        except L.OhneBeleg as e:
            return _die(str(e), EXIT_USAGE)
        emit(satz, args)
        print(f"  gemerkt: {satz['regel']}")
        return EXIT_OK

    if args.was == "probieren":
        # Der geplante Versuch. Bisher lernte dieses Modul nur aus dem, was zufaellig
        # gerechnet wurde -- was nie jemand ausprobiert hat, konnte es nicht wissen.
        # Hier wird der Raum absichtlich abgefahren: jede Bauform ueber jede Polzahl.
        import ema_screen as SC

        payload = _load_payload(args)
        if not payload.get("geom"):
            return _die("Keine Geometrie im Payload — probieren braucht geom.", EXIT_USAGE)
        achsen = dict(SC.VERSUCH_ACHSEN)
        for name, roh in (("p", args.pole), ("slots", args.nuten),
                          ("magShape", args.formen)):
            if roh:
                werte = [w.strip() for w in roh.split(",") if w.strip()]
                achsen[name] = werte if name == "magShape" else [int(w) for w in werte]

        befund = SC.durchprobieren(payload, achsen=achsen, n_max=args.n_max)
        if getattr(args, "json", False):
            emit(befund, args)
        else:
            print(SC.versuch_text(befund))

        if args.merken:
            aufgenommen = L.aus_versuch(befund, quelle=args.quelle or "lernen probieren")
            neu_n = sum(1 for a in aufgenommen if "abgewiesen" not in a)
            print(f"\n  {neu_n} Regeln in den Lernspeicher aufgenommen "
                  f"(sichtbar mit 'lernen zeige').")
            for a in aufgenommen:
                if "abgewiesen" in a:
                    print(f"    abgewiesen: {a['abgewiesen']}")
        else:
            print("\n  Nichts gemerkt. Mit --merken werden die Befunde als belegte "
                  "Regeln abgelegt.")
        return EXIT_OK

    if args.was == "pruefe":
        p = L.pruefe()
        emit(p, args)
        if not getattr(args, "json", False):
            print(f"  Bestand: {p['laeufe_jetzt']} Laeufe · "
                  f"{len(p['frisch'])} Erfahrungen frisch · "
                  f"{len(p['nachzupruefen'])} nachzupruefen")
            for x in p["nachzupruefen"]:
                print(f"    • {x['regel'][:70]} ({x['neue_laeufe_seither']} Laeufe seither)")
        return EXIT_OK

    return _die(f"unbekannt: {args.was}", EXIT_USAGE)


def cmd_recherche(args) -> int:
    """Internetrecherche — Websuche und Seitenabruf. Exit: 0 = ok, 1 = nichts gefunden."""
    import ema_recherche as R

    if args.was == "suche":
        if not args.frage:
            return _die("'recherche suche' braucht eine Frage.", EXIT_USAGE)
        try:
            t = R.suche(" ".join(args.frage), treffer=args.treffer)
        except Exception as e:                              # noqa: BLE001
            return _die(f"Suche fehlgeschlagen: {e}", EXIT_REMOTE)
        if not t:
            return _die("Keine Treffer.", EXIT_REMOTE)
        emit(t, args)
        if not getattr(args, "json", False):
            print(R.als_text(t, "suche"))
        return EXIT_OK

    if args.was == "hole":
        if not args.frage:
            return _die("'recherche hole' braucht eine Adresse.", EXIT_USAGE)
        try:
            d = R.hole(args.frage[0], max_zeichen=args.zeichen)
        except Exception as e:                              # noqa: BLE001
            return _die(f"Abruf fehlgeschlagen: {e}", EXIT_REMOTE)
        if d.get("fehler"):
            return _die(f"{d['fehler']} ({d['adresse']})", EXIT_REMOTE)
        emit(d, args)
        if not getattr(args, "json", False):
            print(R.als_text(d, "hole"))
        return EXIT_OK

    if args.was == "merke":
        adresse = args.adresse or (args.frage[0] if args.frage else None)
        if not args.projekt or not adresse:
            return _die("'recherche merke' braucht --projekt und --adresse.", EXIT_USAGE)
        pfad = _projekt_pfad(args.projekt)
        if not pfad:
            return _die(f"Projekt nicht gefunden: {args.projekt}", EXIT_USAGE)
        werte = []
        for w in (args.wert or []):
            # Form:  groesse=wert einheit :: Zitat
            try:
                kopf, zitat = w.split("::", 1)
                links, rechts = kopf.split("=", 1)
                stueck = rechts.strip().split(None, 1)
                werte.append({"groesse": links.strip(),
                              "wert": float(stueck[0].replace(",", ".")),
                              "einheit": stueck[1] if len(stueck) > 1 else "",
                              "zitat": zitat.strip()})
            except (ValueError, IndexError):
                return _die(f"--wert falsch aufgebaut: {w!r}\n"
                            "  Erwartet: \"groesse=ZAHL EINHEIT :: die Belegstelle\"",
                            EXIT_USAGE)
        try:
            import ema_recherche as R
            erg = R.speichere(pfad, adresse, notiz=args.notiz or "",
                              bilder=args.bild or [], werte=werte)
        except Exception as e:                              # noqa: BLE001
            return _die(f"Ablegen fehlgeschlagen: {e}", EXIT_REMOTE)
        if erg.get("fehler"):
            return _die(f"{erg['fehler']} ({erg.get('adresse')})", EXIT_REMOTE)
        emit(erg, args)
        print(f"  abgelegt unter {erg['abgelegt']}")
        print(f"  Bilder: {sum(1 for b in erg['bilder'] if b.get('datei'))} geladen, "
              f"Werte: {erg['werte_uebernommen']} in die Datenbank")
        for a in erg["werte_abgewiesen"]:
            print(f"  ABGEWIESEN: {a}")
        return EXIT_OK

    if args.was == "quellen":
        if not args.projekt:
            return _die("'recherche quellen' braucht --projekt.", EXIT_USAGE)
        pfad = _projekt_pfad(args.projekt)
        if not pfad:
            return _die(f"Projekt nicht gefunden: {args.projekt}", EXIT_USAGE)
        import ema_recherche as R
        q = R.quellen(pfad)
        if not q:
            return _die("Fuer dieses Projekt ist nichts abgelegt.", EXIT_REMOTE)
        emit(q, args)
        if not getattr(args, "json", False):
            print(R.quellen_markdown(pfad))
        return EXIT_OK

    return _die(f"unbekannt: {args.was}", EXIT_USAGE)


def _projekt_pfad(kennung: str) -> str | None:
    """Projekt-Id oder 'last' -> Pfad unter ~/cae_projekte.

    Die Aufloesung steht in ``ema_steckbrief`` und nicht hier, weil der Server
    sie ueber ``/agent/steckbrief`` genauso braucht. Zwei Auflegungen von 'last'
    waeren zwei, die auseinanderlaufen -- und ausgerechnet bei 'last' faellt das
    erst auf, wenn zwei Werkzeuge auf verschiedene Projekte zeigen.
    """
    import ema_steckbrief
    return ema_steckbrief.projekt_pfad(kennung) or None


def cmd_db(args) -> int:
    """Rechnungsdatenbank: importieren, auflisten, zeigen, vergleichen, Guete.

    Rein lokal — liest ~/cae_projekte und schreibt ~/cae_projekte/_db/rechnungen.db.
    Exit: 0 = ok, 1 = nichts gefunden."""
    import ema_db as DB

    conn = DB.oeffne()

    if args.was == "import":
        bilanz = DB.importiere_alle(conn)
        emit(bilanz, args)
        print(f"  {bilanz['vollstaendig']} vollstaendige, {bilanz['abgebrochen']} "
              f"abgebrochene Laeufe eingelesen")
        return EXIT_OK

    if args.was == "liste":
        zeilen = [dict(r) for r in DB.liste(conn, nur_vollstaendig=not args.alle)]
        if not zeilen:
            return _die("Keine Laeufe in der Datenbank — erst 'db import'.", EXIT_REMOTE)
        emit(zeilen, args)
        if not getattr(args, "json", False):
            for r in zeilen[:args.limit]:
                fest = {1: "gruen", 0: "rot"}.get(r["fest_ok"], "-")
                b = f"{r['b_gap']:.3f}" if r["b_gap"] else "-"
                pm = f"{r['p_max']:.0f}" if r["p_max"] else "-"
                print(f"  {r['lauf_id']:3d}  {(r['zeitpunkt'] or '')[:10]}  "
                      f"{(r['projekt_name'] or '')[:30]:32s} B_gap {b:>6s}  "
                      f"P {pm:>4s} kW  Festigkeit {fest:5s} {r['notiz'] or ''}")
        return EXIT_OK

    if args.was == "zeige":
        if not args.lauf:
            return _die("'db zeige' braucht --lauf <id|projekt_id>.", EXIT_USAGE)
        d = DB.zeige(conn, args.lauf)
        if not d:
            return _die(f"Lauf {args.lauf} nicht gefunden.", EXIT_REMOTE)
        emit(d, args)
        return EXIT_OK

    if args.was == "guete":
        if not args.lauf:
            return _die("'db guete' braucht --lauf <id|projekt_id>.", EXIT_USAGE)
        g = DB.guete(conn, args.lauf)
        if not g:
            return _die(f"Lauf {args.lauf} nicht gefunden.", EXIT_REMOTE)
        emit(g, args)
        if not getattr(args, "json", False):
            print(f"\n  Stufen gerechnet : {', '.join(g['stufen']) or 'KEINE (abgebrochen)'}")
            print(f"  Kennwerte je Verfahren:")
            for m, n in g["kennwerte_je_methode"].items():
                print(f"    {m:14s} {n:3d}   {DB.METHODEN.get(m, '')}")
            if g["fem_erwartet"]:
                print(f"  Festigkeit       : {g['fem_geliefert']}/{g['fem_erwartet']} "
                      f"Werte geliefert, Loeser {g['fem_loeser'] or '-'}, "
                      f"{g['fem_aufloesung'] or 'Aufloesung unbekannt'}")
            print(f"  Bilder vorhanden : {g['bilder_vorhanden']}")
            print(f"  Tore             : " +
                  ", ".join(f"{k}={'gruen' if v else 'rot'}" for k, v in g["tore"].items()))
        return EXIT_OK

    if args.was == "vergleich":
        groessen = args.groessen or ["B_gap_T", "Kt_Nm_per_A", "P_max_kW",
                                     "max_safe_rpm", "safety_factor_fem", "mass_g"]
        zeilen = DB.vergleiche(conn, groessen, args.lauf_liste)
        if not zeilen:
            return _die("Keine vergleichbaren Laeufe gefunden.", EXIT_REMOTE)
        emit(zeilen, args)
        if not getattr(args, "json", False):
            kopf = f"  {'Projekt':34s}" + "".join(f"{g[:13]:>15s}" for g in groessen)
            print(kopf); print("  " + "-" * (len(kopf) - 2))
            for z in zeilen:
                zeile = f"  {z['projekt'][:33]:34s}"
                for g in groessen:
                    v = z[g]
                    zeile += f"{v:>15.4g}" if isinstance(v, (int, float)) else f"{str(v)[:13]:>15s}"
                print(zeile)
            # Die Herkunft je Spalte dazu — sonst sehen ungleiche Zahlen gleich aus.
            print("\n  Herkunft der Spalten:")
            for g in groessen:
                m = next((z[g + "__methode"] for z in zeilen if z.get(g + "__methode")), "?")
                print(f"    {g:22s} {m:14s} {DB.METHODEN.get(m, '')}")
        return EXIT_OK

    return _die(f"unbekannt: {args.was}", EXIT_USAGE)


def _geom_und_material(args):
    """Payload -> (geom, mat, rpm). Gemeinsam fuer 'struktur' und 'topopt'."""
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        raise SystemExit(_die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE))
    echo_sets(applied)

    geom = payload.get("geom") or {}
    if not geom:
        raise SystemExit(_die("Keine Geometrie im Payload.", EXIT_USAGE))

    from ema_pipeline import LAMINATES
    mat = LAMINATES.get(payload.get("rotor_lam", "m270_35a"),
                        LAMINATES["m270_35a"])
    rpm = float(getattr(args, "rpm", None)
                or (payload.get("target") or {}).get("n_max") or 15000.0)
    return geom, mat, rpm


def _struktur_kontakt_verb(args, geom, mat, rpm) -> int:
    """``struktur --solver kontakt`` -- Mehrkoerper: Blech UND Magnete.

    Der einzige Weg, der etwas ueber den MAGNETEN sagt; die drei anderen
    vernetzen nur das Blech. Er kostet Minuten statt Sekunden, und seine
    Anlageflaechen sind eine ENTWURFSANNAHME -- beides steht in der Ausgabe,
    damit niemand die Zahl fuer teurer haelt, als sie ist.
    """
    import tempfile

    import ema_deck as D
    import ema_kontakt as K
    from ema_pipeline import MAGNETS

    mag = MAGNETS.get(args.magnet or "ndfeb_n35", MAGNETS["ndfeb_n35"])
    axial = float(geom.get("axialLen") or 80.0)
    if args.anlage_breite is not None:
        geom["anlageBreiteMm"] = args.anlage_breite
    if args.anlage_je_flanke is not None:
        geom["anlageProFlanke"] = args.anlage_je_flanke
    if args.anlage_ende is not None:
        geom["anlageEndeMm"] = args.anlage_ende
    if args.reibung is not None:
        geom["anlageReibung"] = args.reibung

    kenn = K.anlage_kennzahlen(geom, axial)
    print(f"  Anlagen: {kenn['n_anlagen']} ({kenn['n_anlagen_je_magnet']} je "
          f"Magnet), sie tragen {kenn['anteil_an_der_wand_pct']:.1f} % der "
          f"Taschenwand")
    if kenn.get("endanschlag"):
        print(f"  Endanschlag {kenn['ende_mm']:.1f} mm — nimmt "
              f"{kenn['endanschlag_anteil_luftkappe_pct']:.0f} % der Luftkappe "
              f"ein; das FELDMODELL weiss davon nichts")
    else:
        print("  ohne Endanschlag — in Laengsrichtung haelt nur Reibung "
              "(nachgerechnet reicht sie am V-Schenkel NICHT)")
    try:
        if args.modell == "eben":
            netz = K.baue_eben(geom, axial, mesh_mm=args.mesh,
                               mesh_anlage_mm=args.mesh_anlage,
                               ebener_zustand=args.ebener_zustand,
                               ordnung=args.ordnung)
        else:
            netz = K.baue(geom, axial, mesh_mm=args.mesh,
                          mesh_anlage_mm=args.mesh_anlage,
                          mesh_magnet_mm=args.mesh_magnet)
    except K.KontaktFehler as e:
        return _die(str(e), EXIT_USAGE)
    except Exception as e:                                  # gmsh meldet vielerlei
        return _oertlicher_fehlschlag(e, "Vernetzung")
    if netz.dim == 2:
        print(f"  Netz EBEN ({netz.ebener_zustand}): {netz.n_knoten:,} Knoten "
              f"/ {netz.n_elemente:,} Dreiecke, {netz.n_magnete} "
              f"Magnetflaechen, {len(netz.kontakte)} Kontaktpaare; Grundmass "
              f"{netz.netz_grund_mm:.1f} mm, an den Anlagen "
              f"{netz.netz_anlage_mm:.2f} mm, Dicke {netz.axial_len:.0f} mm"
              .replace(",", "."))
    else:
        print(f"  Netz: {netz.n_knoten:,} Knoten / {netz.n_elemente:,} Tet4, "
              f"{netz.n_magnete} Magnetkoerper, {len(netz.kontakte)} "
              f"Kontaktpaare; Grundmass {netz.netz_grund_mm:.1f} mm, an den "
              f"Anlagen {netz.netz_anlage_mm:.2f} mm, im Magneten "
              f"{netz.netz_magnet_mm:.2f} mm".replace(",", "."))

    ordner = args.out or tempfile.mkdtemp(prefix="cae_kontakt_")
    os.makedirs(ordner, exist_ok=True)
    pfad = K.schreibe_inp(netz, mat, mag, rpm, os.path.join(ordner, "kontakt.inp"),
                          reibung=K.anlage_vorgaben(geom)["reibung"],
                          mesh_mm=args.mesh)
    print(f"  CalculiX rechnet (Kontakt — Minuten, nicht Sekunden) …")
    r = D.loese_ccx(pfad, kerne=args.kerne, timeout=5400)
    if r["solver_status"] != "OK":
        return _die(f"CalculiX: {r.get('meldung', r['solver_status'])}", EXIT_REMOTE)
    k = K.kennzahlen(netz, D.lies_dat_spannungen(r["dat"]), mat, mag)
    ergebnis = {"rechensatz": "kontakt", "rpm": rpm, "werkstoff": mat["label"],
                "magnetwerkstoff": mag["label"], "ordner": ordner,
                "modell": ("eben" if netz.dim == 2 else "raeumlich"),
                "ebener_zustand": (netz.ebener_zustand or None),
                "netz": {"knoten": netz.n_knoten, "elemente": netz.n_elemente,
                         "grundmass_mm": netz.netz_grund_mm,
                         "anlagennetz_mm": netz.netz_anlage_mm,
                         "magnetnetz_mm": netz.netz_magnet_mm,
                         "magnetkoerper": netz.n_magnete,
                         "kontaktpaare": len(netz.kontakte)},
                "anlagen": kenn, "eisen": k,
                "grenzen": K.grenzen(netz.dim)}
    emit(ergebnis, args)

    sigy = float(mat["yield_mpa"])
    sf = sigy / k["stress_p99_MPa"] if k["stress_p99_MPa"] else None
    print("")
    if sf:
        print(f"  Blech  : max {k['stress_peak_MPa']:.1f} | P99 "
              f"{k['stress_p99_MPa']:.1f} | Mittel {k['stress_mean_MPa']:.1f} "
              f"MPa gegen {sigy:.0f} MPa -> SF {sf:.2f}")
    m = k.get("magnet") or {}
    if m:
        print(f"  Magnet : groesste HauptZUGspannung {m['hauptzug_max_MPa']:.1f} "
              f"(P99 {m['hauptzug_p99_MPa']:.1f}) gegen "
              f"{m['zug_grenze_MPa']:.0f} MPa -> SF {m['sf_zug_p99']}")
        print(f"           von Mises {m['von_mises_max_MPa']:.1f} MPa — "
              f"NACHRICHTLICH: ein gesinterter Magnet ist sproede, massgebend "
              f"ist der Zug")
    print("")
    print("  Was dieser Lauf NICHT ist:")
    for t in K.grenzen():
        print(f"    • {t}")
    _ablegen(args, "struktur-kontakt", "", daten=ergebnis,
             ok=bool(sf and sf >= 1.3))
    return 0 if (sf and sf >= 1.3) else 1


def cmd_struktur(args) -> int:
    """Rotor-Festigkeit auf dem EIGENEN Rechensatz — ohne FreeCAD, in Sekunden.

    Wahlweise mit CalculiX, Z88 oder Code Aster; 'beide' (ccx+z88) und 'alle'
    rechnen DASSELBE Netz mehrfach und stellen die Zahlen gegenueber. Das prueft
    Loeser und Rechensatz, NICHT das Netz und nicht das Modell — wo drei Loeser
    auf einem Netz dieselbe Zahl liefern, liegt ein Fehler mit Sicherheit
    woanders. Exit: 0 = gerechnet, 1 = ein Loeser hat nicht geliefert."""
    import tempfile

    geom, mat, rpm = _geom_und_material(args)
    import ema_deck as D

    if args.solver == "kontakt":
        return _struktur_kontakt_verb(args, geom, mat, rpm)

    LOESER = {"ccx": ("ccx",), "z88": ("z88",), "aster": ("aster",),
              "beide": ("ccx", "z88"), "alle": ("ccx", "z88", "aster")}
    gewuenscht = LOESER[args.solver]

    sektor = gewuenscht == ("ccx",) and not args.voll
    try:
        netz = D.baue(geom, mesh_mm=args.mesh, ordnung=args.ordnung,
                      sektoren=1 if sektor else 0)
    except Exception as e:                                  # gmsh meldet vielerlei
        return _oertlicher_fehlschlag(e, "Vernetzung")

    print(f"  Netz: {netz.n_knoten:,} Knoten, {netz.n_elemente:,} Tet"
          f"{4 if args.ordnung == 1 else 10}, "
          f"{'ein Polsektor' if sektor else 'voller Rotor'}, {rpm:.0f} min-1")

    ordner = args.out or tempfile.mkdtemp(prefix="cae_struktur_")
    os.makedirs(ordner, exist_ok=True)
    ergebnis = {"netz": {"knoten": netz.n_knoten, "elemente": netz.n_elemente,
                         "sektor": bool(sektor), "mesh_mm": args.mesh,
                         "ordnung": args.ordnung},
                "rpm": rpm, "werkstoff": mat["label"], "ordner": ordner}

    if "ccx" in gewuenscht:
        pfad = D.schreibe_inp(netz, mat, rpm, os.path.join(ordner, "rotor.inp"))
        r = D.loese_ccx(pfad, kerne=args.kerne)
        if r["solver_status"] != "OK":
            return _die(f"CalculiX: {r.get('meldung', r['solver_status'])}", EXIT_REMOTE)
        ergebnis["calculix"] = D.kennzahlen(
            netz, D.lies_dat_spannungen(r["dat"]), mat["yield_mpa"])

    if "z88" in gewuenscht:
        import ema_z88 as Z
        ok, warum = Z.verfuegbar()
        if not ok:
            return _die(f"Z88 nicht einsatzbereit: {warum}", EXIT_REMOTE)
        if sektor:
            return _die("Z88 kann keinen Polsektor rechnen (weder zyklische Symmetrie "
                        "noch schiefe Symmetrieebenen). --voll angeben.", EXIT_USAGE)
        zp = os.path.join(ordner, "z88")
        Z.schreibe_satz(netz, mat, rpm, zp, kerne=args.kerne)
        r = Z.loese(zp, netz=netz)
        if r["solver_status"] != "OK":
            return _die(f"Z88: {r.get('meldung', r['solver_status'])}", EXIT_REMOTE)
        ergebnis["z88"] = Z.kennzahlen_aus_lauf(netz, zp, mat["yield_mpa"])
        ergebnis["z88"]["solver"] = r["solver"]

    if "aster" in gewuenscht:
        import ema_aster as A
        ok, warum = A.verfuegbar()
        if not ok:
            return _die(f"Code Aster nicht einsatzbereit: {warum}", EXIT_REMOTE)
        if sektor:
            return _die("Code Aster rechnet hier nur den vollen Rotor — die zyklische "
                        "Symmetrie steht als CalculiX-*EQUATION im .inp und hat in der "
                        ".mail keine Entsprechung. --voll angeben.", EXIT_USAGE)
        ra = A.loese(netz, mat, rpm, ordner=os.path.join(ordner, "aster"))
        if ra["solver_status"] != "OK":
            return _die(f"Code Aster: {str(ra.get('meldung', ra['solver_status']))[:400]}",
                        EXIT_REMOTE)
        ergebnis["code_aster"] = A.kennzahlen_aus_lauf(netz, ra, mat["yield_mpa"])

    # Die analytische Formel als weitere, unabhaengige Zahl.
    from ema_rotorcheck import _bore_hoop_mpa
    w = 2 * math.pi * rpm / 60.0
    a_m, b_m = netz.r_shaft / 1e3, netz.r_rot / 1e3
    nu = float(mat["nu"])
    ergebnis["analytisch"] = {
        "bore_hoop_eb_spannung_MPa": round(
            _bore_hoop_mpa(a_m, b_m, mat["density"], w, nu), 2),
        "bore_hoop_eb_verzerrung_MPa": round(
            _bore_hoop_mpa(a_m, b_m, mat["density"], w, nu / (1 - nu)), 2),
        "hinweis": "frei rotierender Ring OHNE Magnettaschen"}

    emit(ergebnis, args)

    namen = [n for n in ("calculix", "z88", "code_aster") if n in ergebnis]
    if len(namen) > 1:
        kopf = "".join(f"{n:>14s}" for n in namen)
        print(f"\n  {'Groesse':28s}{kopf}   max. Abw.")
        for schl in ("stress_peak_MPa", "stress_p99_MPa",
                     "bore_hoop_median_MPa", "max_displacement_um",
                     "safety_factor_p99"):
            werte = [ergebnis[n].get(schl) for n in namen]
            if any(v is None for v in werte):
                continue
            d = 100 * (max(werte) - min(werte)) / max(abs(werte[0]), 1e-9)
            zeile = "".join(f"{v:14.3f}" for v in werte)
            print(f"  {schl:28s}{zeile} {d:9.3f} %")
        print("  Gleiches Netz, gleiche Last: das prueft die Loeser, nicht das Modell.")
    return EXIT_OK


def cmd_topopt(args) -> int:
    """Topologieoptimierung des Rotorblechs (SKO oder SIMP) auf dem Polsektor.

    Ergebnis ist ein DICHTEFELD, kein Bauteil. Exit: 0 = gelaufen."""
    import tempfile

    geom, mat, rpm = _geom_und_material(args)
    import ema_deck as D
    import ema_topopt as T

    try:
        netz = D.baue(geom, mesh_mm=args.mesh, ordnung=1,
                      sektoren=0 if args.solver == "z88" else 1)
    except Exception as e:
        return _oertlicher_fehlschlag(e, "Vernetzung")

    fest = T.sperrbereiche(netz, geom, bohrung_mm=args.fest_bohrung,
                           rand_mm=args.fest_rand, tasche_mm=args.fest_tasche)
    print(f"  Netz: {netz.n_elemente:,} Tets, davon {len(fest):,} gesperrt "
          f"({100*len(fest)/netz.n_elemente:.0f} %) -> "
          f"{netz.n_elemente-len(fest):,} optimierbar")
    if len(fest) >= netz.n_elemente:
        return _die("Die Sperrbereiche decken alles ab — --fest-* verkleinern.",
                    EXIT_USAGE)

    ordner = args.out or tempfile.mkdtemp(prefix="cae_topopt_")

    def melde(z):
        print(f"  Iter {z['iteration']:3d}  Volumenanteil {z['volumenanteil']:.3f}"
              f"  Spitze {z['stress_peak_MPa']:7.1f} MPa  {z['sekunden']:.2f}s")

    try:
        if args.verfahren == "sko":
            r = T.sko(netz, geom, mat, rpm, ordner, iterationen=args.iterationen,
                      vol_ziel=args.vol_ziel, loeser=args.solver, kerne=args.kerne,
                      sperr=fest, melde=melde)
        else:
            r = T.simp(netz, geom, mat, rpm, ordner,
                       vol_ziel=args.vol_ziel if args.vol_ziel is not None else 0.6,
                       iterationen=args.iterationen, loeser=args.solver,
                       kerne=args.kerne, sperr=fest, melde=melde)
    except T.TopOptFehler as e:
        return _die(str(e), EXIT_REMOTE)

    lese = T.ableseempfehlung(netz, geom, r)
    aus = {"verfahren": r["verfahren"], "loeser": r["loeser"], "rpm": rpm,
           "iterationen": len(r["verlauf"]), "verlauf": r["verlauf"],
           "sigma_ref_MPa": r.get("sigma_ref_MPa"), "ordner": ordner,
           "ableseempfehlung": lese}
    emit(aus, args)
    print(f"\n  {lese['empfehlung']}")
    print(f"  {lese['hinweis']}")
    return EXIT_OK


def _ist_lastspiel(csv_text) -> bool:
    """Drei Spalten heisst Lastspiel — ohne NumPy, die CLI laeuft im System-Python.

    Nur der Kopf wird angesehen: ``ema_drivecycle`` einzubinden zoege NumPy und
    SciPy in eine Kommandozeile, die ohne beides auskommt (der Kern ist bewusst
    stdlib-only).
    """
    for zeile in str(csv_text or "").splitlines():
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#"):
            continue
        trenner = ";" if zeile.count(";") > zeile.count(",") else ","
        return len([f for f in zeile.split(trenner) if f.strip()]) >= 3
    return False


def _lastfall_zeile(payload: dict) -> str:
    """Fahrzyklus und Fahrzeug in einer Zeile — der Lastfall auf einen Blick."""
    zyk = payload.get("cycle")
    fz = payload.get("vehicle") or {}
    if zyk is None:
        return ("Lastfall: KEIN Zyklus im Payload — die Pipeline nimmt dann 'wltp3' "
                "(+ Autobahn-Volllast) am 1600-kg-Pkw")
    if zyk == "off":
        return "Lastfall: kein Fahrzyklus (cycle=off) — nur Auslegungspunkt und Kennfeld"
    if zyk == "lastspiel" or (zyk == "csv" and _ist_lastspiel(payload.get("cycle_csv"))):
        return ("Lastfall: Lastspiel (Drehzahl und Moment der Welle) — kein Fahrzeug, "
                "kein Weg, kein Verbrauch je 100 km")
    name = zyk
    if zyk == "csv":
        name = "eigener Zyklus (csv)"
    elif zyk == "wltp3":
        name = "wltp3 (+ Autobahn-Volllast)"
    teile = [f"Lastfall: {name}"]
    if fz:
        teile.append(f"Fahrzeug {fz.get('mass_kg', '?')} kg, Rad "
                     f"{fz.get('r_wheel_m', '?')} m, Uebersetzung "
                     f"{fz.get('gear_ratio', '?')}")
    else:
        teile.append("Fahrzeug: Vorgabe (1600 kg Pkw, Uebersetzung 9,5)")
    return " · ".join(teile)


# Was VOR dem ersten Rechenlauf feststehen muss. Die Liste ist kurz und geschlossen:
# das sind genau die Angaben, ohne die ein Lauf zwar durchlaeuft, aber eine andere
# Maschine beschreibt als die bestellte. Je Punkt steht dabei, WOHER die Antwort
# kommen kann -- und ob es dafuer eine oertliche Quelle gibt oder nur die Rueckfrage
# bzw. die Recherche.
PFLICHTPUNKTE = [
    dict(name="einsatz", frage="Wofuer ist die Maschine? (Fahrzeug, Geraet, Pruefstand)",
         quelle="aufgabe", hinweis="steht in der Aufgabe oder wird erfragt"),
    # **Der Flussweg steht VOR der Maschinenart**, weil er mehr entscheidet:
    # Ringraum statt Zylinder, radiale statt axiale Nuten, ein anderer Feld-,
    # CAD- und 3-D-Loeser. Bis zum 07.10.2026 stand er hier gar nicht, und der
    # Agent konnte eine Axialflussmaschine nicht einmal anlegen -- `--frisch`
    # lief in die radiale Taschen-Einpassung und brach ab.
    dict(name="flussweg", frage="Radial- oder Axialfluss? (geom.fluxPath)",
         quelle="maschinenart",
         hinweis="Vorgabe radial. Axial = Scheibenlaeufer: der Luftspalt ist eine "
                 "RINGFLAECHE, die Nuten laufen radial, das Moment waechst mit "
                 "Ro^2 statt Ro. Anlegen mit `--frisch --set fluxPath=axial` "
                 "(ema_fluss.axial_vorgabe setzt die axialen Masse auf einen "
                 "tragfaehigen Startpunkt). Getragen: analytisch, feld "
                 "(Mehrschnitt), cad (ema_axial_cad), em3d (Ringsektor), "
                 "thermik, zyklus -- NICHT die Struktur-FEM (sie rechnet "
                 "Fliehkraft, die Hauptlast der Scheibe ist der axiale Anzug). "
                 "Das Verb `axial` rechnet die Scheibe eigens"),
    # Die erste Entscheidung ueberhaupt -- und die einzige, die ueber die
    # Bedeutung fast aller uebrigen entscheidet. Steht sie nicht in der Aufgabe,
    # ist die Voreinstellung PSM, und die ist dann eine ANNAHME, keine Wahl.
    dict(name="maschinenart", frage="PSM, ASM, SynRM oder EESM? (geom.machineType)",
         quelle="paarvergleich",
         hinweis="Vorgabe pmsm. 'paarvergleich --achse maschinenart' stellt sie "
                 "gegeneinander. Analytisch getragen: alle vier. Feld: pmsm "
                 "(FDM, in der Pipeline) und asm (Elmer harmonisch, 'feld2d'). "
                 "CAD und 3D bisher nur pmsm"),
    dict(name="betriebspunkt", frage="Moment und Drehzahl im Dauerbetrieb",
         quelle="aufgabe", hinweis="load_nm, rpm_from/rpm_to — nicht ableitbar"),
    # Die Frage lautet ZUERST "faehrt die Maschine ueberhaupt?" und erst danach
    # "welcher Zyklus?". Andersherum gefragt zwingt sie zu einer Antwort aus einer
    # Liste, in der nur Fahrzeuge stehen -- gemessen am 06.09.2026 an einem
    # Roboterarm, dessen Gelenk daraufhin als 14,2-km-Fahrt mit 345 kWh/100 km
    # herauskam, weil der Agent zum Ausdruecken von "2200 1/min" ein Rad erfinden
    # musste. Die drei Antworten stehen deshalb hier, nicht in einer Fussnote.
    dict(name="lastfall",
         frage="Faehrt die Maschine (Fahrzyklus) oder dreht sie nur (Lastspiel) "
               "— oder genuegt der Auslegungspunkt?",
         quelle="zyklen",
         hinweis="ERST entscheiden, DANN waehlen. 'zyklus liste' zeigt beides. "
                 "Fahrzeug auf Raedern -> Fahrzyklus (braucht Masse, Rad, "
                 "Uebersetzung; passt keiner der abgelegten: 'zyklus anlegen "
                 "--phasen'). Achse, Spindel, Pumpe, Luefter, Winde, Pruefstand "
                 "-> Lastspiel in Drehzahl und Moment ('zyklus anlegen "
                 "--lastspiel'). Weder noch -> 'off'. Ein Fahrzyklus fuer etwas, "
                 "das nicht faehrt, verlangt ein erfundenes Rad und liefert Weg "
                 "und kWh/100 km einer Maschine, die es nicht gibt"),
    dict(name="bauraum", frage="Aussendurchmesser, Baulaenge, Wellendurchmesser",
         quelle="aufgabe", hinweis="die Schemagrenzen sind die Suchbox, nicht der Bauraum"),
    dict(name="kuehlung", frage="Welche Kuehlung ist vorgesehen?",
         quelle="schema", hinweis="natural | air | water | oil"),
    dict(name="umgebung", frage="Umgebungstemperatur",
         quelle="schema", hinweis="T_ambient, Vorgabe 25 °C"),
    dict(name="werkstoffe", frage="Magnet- und Blechwerkstoff",
         quelle="schema", hinweis="entscheidet der Paarvergleich, wenn nichts vorgegeben ist"),
    dict(name="anordnung", frage="Magnetanordnung, Pol- und Nutzahl",
         quelle="paarvergleich", hinweis="'paarvergleich --frisch' entscheidet das"),
    dict(name="stromrichter", frage="Zwischenkreisspannung und Strangstromgrenze",
         quelle="schema",
         hinweis="--set inverterVdc=<V> --set inverterImax=<A_pk> (Klemmenwerte). "
                 "Vorgabe 800 V / 800 A. WICHTIG: das elektrische Modell rechnet mit "
                 "EINER Windung je Nut; sobald du eine Klemmenspannung vorgibst, wird "
                 "mit der wirklichen Windungszahl (turnsPerSlot, ersatzweise "
                 "conductorsPerSlot) umgerechnet. Passt sie nicht zur Spannung, sagt "
                 "'sicherheit' welche passen wuerde — bei 24 V sind 800 V-Windungszahlen "
                 "sinnlos"),
    dict(name="sicherheit", frage="Geforderter Sicherheitsfaktor, Isolierklasse, Grenztemperaturen",
         quelle="fest", hinweis="SF 1,5 · Klasse H 180 °C · Magnetgrenze aus der "
                                "Werkstofftabelle ('sicherheit' prueft danach)"),
]


def cmd_maschinenart(args) -> int:
    """Welche Maschinenarten es gibt und welche Rechenstufe jede heute traegt.

    Der Sinn ist die zweite Spalte: sie sagt, wo eine Art **aufhoert**. Ohne sie
    stuende die Wahl frei und der Lauf schluege erst spaeter fehl -- oder,
    schlimmer, er liefe durch und gaebe PSM-Zahlen unter fremdem Namen heraus.

    Exit: 0 = ok.
    """
    # **Der Flussweg gehoert hierher.** Der Agent fragt an dieser Stelle „was
    # kann ich bauen", und bis zum 07.10.2026 bekam er fuenf Maschinenarten und
    # kein Wort darueber, dass es den Scheibenlaeufer gibt -- `SKILL.md` nannte
    # ihn null mal. Eine Moeglichkeit, von der nichts erzaehlt, ist keine.
    import ema_fluss as _FLM
    print("Flusswege (Vorgabe: radial) — die Entscheidung VOR der Maschinenart")
    print()
    for _w in ("radial", "axial"):
        _g = {"fluxPath": _w}
        _st = (", ".join(_FLM.STUFEN_AXIAL) if _w == "axial"
               else "alle (analytisch, feld, cad, em3d, struktur, thermik, zyklus)")
        print(f"  {_w:7s} {_FLM.LABEL[_w]}")
        print(f"          getragene Stufen: {_st}")
        if _w == "axial":
            print(f"          Feld ueber {_FLM.FELDWEG_WERKZEUG[_FLM.FELDWEG_AXIAL]}")
            print(f"          3-D  ueber "
                  f"{_FLM.EM3D_WERKZEUG_FLUSS[_FLM.EM3D_WEG_AXIAL]}")
            print(f"          CAD  ueber {_FLM.CAD_WERKZEUG[_FLM.CAD_WEG_AXIAL]}")
            print("          NICHT getragen: struktur — die Struktur-FEM rechnet")
            print("          Fliehkraft, die Hauptlast der Scheibe ist der axiale")
            print("          ANZUG (gemessen 8,6 : 1 zum Schub). `axial` rechnet")
            print("          Durchbiegung und Bandage.")
            print("          Anlegen: --frisch --set fluxPath=axial")
            print("          Rechnen: `cae_cli.py axial` (eigenes Verb)")
    print()

    import ema_maschinenart as MA

    if getattr(args, "code", None):
        try:
            art = MA.hole(args.code)
        except MA.ArtNichtUnterstuetzt as e:
            print(e); return 2
        print(f"{art.code} — {art.label}")
        print(f"  Erregung:            {art.erregung}")
        print(f"  Permanentmagnete:    {'ja' if art.hat_magnete else 'nein'}")
        print(f"  Laeuferwicklung:     {'ja' if art.hat_laeuferwicklung else 'nein'}")
        print(f"  Schlupf:             {'ja' if art.hat_schlupf else 'nein'}")
        print(f"  Fluss einstellbar:   {'ja' if art.stellbarer_fluss else 'nein'}")
        for st in MA.STUFEN:
            zeichen = "getragen" if st in art.stufen else "NICHT getragen"
            print(f"  {MA.STUFEN_LABEL[st]:<34} {zeichen}")
        if art.ohne_bedeutung:
            print("  ohne Bedeutung fuer diese Art: " + ", ".join(art.ohne_bedeutung))
        if art.hinweis:
            print("  " + art.hinweis)
        return 0

    print(MA.uebersicht())
    print()
    print("Setzen:   --set geom.machineType=asm")
    print("Vergleich: paarvergleich --achse maschinenart")
    return 0


def _feld2d_magnetostatisch(args, payload: dict, art: str, arbeit: str,
                            kennung) -> int:
    """Elmer 2-D **magnetostatisch** -- der Weg der Reluktanz- UND der
    fremderregten Synchronmaschine.

    `ema_em2d_harm` ist harmonisch und fuer den Kaefig gebaut (Kreisfrequenz,
    Leitfaehigkeit je Koerper); ein Reluktanzlaeufer hat nichts davon. Gerechnet
    wird deshalb mit `ema_em2d_stat` -- und die Groesse, die dabei wirklich
    etwas sagt, ist das **Verhaeltnis** der Luftspaltwelle bei Staender-
    durchflutung laengs und quer zur Vorzugsrichtung: die Anisotropie, aus der
    das ganze Moment dieser Bauart kommt.

    Der glatte Laeufer laeuft als Bezug mit. Ohne ihn waere jede gemessene
    Anisotropie eine Aussage ueber einen Loeser, den niemand geprueft hat --
    er MUSS 1,000 ergeben, weil ein Vollzylinder keine Vorzugsrichtung hat.

    **Die EESM geht denselben Weg** (20.09.2026), und aus demselben Grund: ihr
    Schenkelpollaeufer ist ebenso anisotrop, und ihre Erregerwicklung fuehrt
    GLEICHstrom -- eine eingepraegte Gleichdurchflutung ist magnetostatisch
    exakt darstellbar. Dort kommt die Erregung als eigener Messschritt dazu,
    samt ihrer Linearitaetsprobe: mu_r ist konstant, also MUSS doppelte
    Erregung doppeltes Feld geben. Nicht darstellbar bleibt, was ZEITabhaengig
    ist -- Kaefig und kommutierter Anker; die GSM gehoert deshalb nicht hierher.
    """
    import ema_em2d_stat as ES
    geom = dict(payload.get("geom") or {})
    axial = float(getattr(args, "axial_mm", 0) or payload.get("axial_len")
                  or geom.get("axialLen") or 80.0)
    lagen = int(getattr(args, "gap_lagen", 0) or ES.GAP_LAGEN)
    i_pk = 300.0                       # Massstab; er kuerzt sich im Verhaeltnis

    def _log(t):
        print(f"  {t}")

    try:
        ctx = ES.vorbereiten(geom, arbeit, axial_mm=axial, gap_lagen=lagen,
                             melde=_log)
        # **Die Anisotropie wird OHNE Erregung gemessen** (`erregung=0.0`), und
        # das ist nicht beilaeufig: ``ES.loese`` hat die Vorgabe 1,0, und mit
        # erregtem Laeufer misst man nicht mehr die Antwort des EISENS auf den
        # Staenderstrom, sondern die Summe aus ihr und dem Laeuferfeld. Gemessen
        # am frischen EESM-Payload: mit Erregung kam eine "Anisotropie" von
        # 1,154 bei 70,1 % Klirranteil heraus, ohne sie 1,738 bei 16 % -- der
        # Klirranteil ist dabei der Zeigefinger, denn die Erregerwelle steht in
        # der d-Achse und sieht in der Summe wie eine Verzerrung aus. Bei der
        # SynRM faellt es nicht auf, sie hat keine Spulen; genau deshalb steht
        # es hier und nicht im EESM-Zweig.
        a1 = ES.loese(ctx, id_=i_pk, erregung=0.0)
        a2 = ES.loese(ctx, iq=i_pk, erregung=0.0)
        _log("Bezugsfall: derselbe Staender auf einem GLATTEN Laeufer…")
        cg = ES.vorbereiten(geom, arbeit + "_glatt", axial_mm=axial,
                            gap_lagen=lagen, teile=[])
        g1 = ES.loese(cg, id_=i_pk, erregung=0.0)
        g2 = ES.loese(cg, iq=i_pk, erregung=0.0)
        # **Die Erregung ist die Groesse, die die EESM von der SynRM trennt.**
        # Eine Anisotropie allein beschreibt einen Schenkelpollaeufer nur halb:
        # sein Feld kommt aus der Erregerwicklung, und ob die im Modell wirklich
        # eingepraegt ist, sagt nur eine Messung. Die Probe ist die LINEARITAET
        # -- mu_r ist konstant, also MUSS doppelte Erregung doppeltes Feld
        # geben; weicht das ab, ist nicht der Laeufer schuld, sondern der Lauf.
        err = None
        if art == "eesm":
            # Umgekehrt: Staender aus, Laeufer an -- das Erregerfeld allein.
            e0 = ES.loese(ctx, erregung=0.0)
            e1 = ES.loese(ctx, erregung=1.0)
            e2 = ES.loese(ctx, erregung=2.0)
            err = {"b0": e0["grundwelle"], "b1": e1["grundwelle"],
                   "b2": e2["grundwelle"], "klirr": e1["klirr_pct"]}
    except Exception as e:                                   # noqa: BLE001
        return _oertlicher_fehlschlag(e, "Feldlauf (magnetostatisch)")

    b_hoch = max(a1["grundwelle"], a2["grundwelle"])
    b_tief = min(a1["grundwelle"], a2["grundwelle"])
    xi = b_hoch / max(b_tief, 1e-12)
    xi_glatt = max(g1["grundwelle"], g2["grundwelle"]) \
        / max(min(g1["grundwelle"], g2["grundwelle"]), 1e-12)

    z = [f"Feld 2-D MAGNETOSTATISCH (Elmer) — {art}",
         f"  Netz            {ctx['netz']['dreiecke']} Dreiecke, "
         f"{ctx['netz']['knoten']} Knoten, {ctx['netz']['n_koerper']} Koerper",
         f"  Luftspaltwelle  {b_hoch:.4f} T laengs / {b_tief:.4f} T quer",
         f"  ANISOTROPIE     {xi:.3f}",
         f"  Klirranteil     {a1['klirr_pct']:.1f} % / {a2['klirr_pct']:.1f} %",
         "",
         f"  Bezugsfall glatter Laeufer: {xi_glatt:.4f} "
         f"(muss 1,000 sein — ein Vollzylinder hat keine Vorzugsrichtung)",
         "",
         "  Was diese Stufe NICHT sagt: die absolute Hoehe ist ein Ergebnis",
         "  DIESES Netzes und DIESER linearen Permeabilitaet (mu_r = "
         f"{ES.MU_R_EISEN:.0f}, wie im FDM, damit die Zahlen vergleichbar",
         "  bleiben) — Saettigung ist nicht gerechnet. Moment und Verluste",
         "  kommen weiterhin aus der analytischen Stufe."]
    # **Ein hoher Klirranteil relativiert die Zahl darueber.** Die Anisotropie
    # ist ein Verhaeltnis von GRUNDWELLEN; traegt die gemessene Welle nur zu
    # einem kleinen Teil ihre Grundwelle, ist sie kein Mass mehr fuer das, was
    # die Maschine an der Welle liefert. Gemessen am Schenkelpollaeufer
    # (2p = 8, Staender allein in der d-Achse): 84,4 % -- sechs Polschuhe mit
    # breiten Luecken dazwischen formen aus einer Sinusdurchflutung eine stark
    # gestufte Welle, das ist die Bauart und kein Fehler. Aber es steht da.
    _kl_max = max(a1["klirr_pct"] or 0.0, a2["klirr_pct"] or 0.0)
    if _kl_max > 40.0:
        z.append(f"  ⚠ Klirranteil bis {_kl_max:.0f} % — die Luftspaltwelle ist "
                 f"stark gestuft (ausgepraegte Pole mit Luecken dazwischen).")
        z.append("    Die Anisotropie oben vergleicht GRUNDWELLEN; bei dieser "
                 "Kurvenform sagt sie")
        z.append("    weniger ueber das Moment an der Welle als bei einer "
                 "sinusnahen Welle.")
    if abs(xi_glatt - 1.0) > 0.01:
        z.append(f"  \u26a0 Der Bezugsfall weicht um {100*abs(xi_glatt-1):.1f} % "
                 f"von 1 ab — dem gemessenen Verhaeltnis ist dann nicht zu trauen.")
    if err:
        lin = (err["b2"] / err["b1"]) if err["b1"] else None
        z[1:1] = [
            f"  ERREGUNG        {err['b1']:.4f} T bei Nennerregung "
            f"(Klirranteil {err['klirr']:.1f} %)",
            f"                  0-Erregung {err['b0']:.4f} T, doppelte "
            f"{err['b2']:.4f} T",
            f"                  Linearitaet {lin:.3f}x "
            f"(muss 2,000 sein — mu_r ist konstant)"
            if lin else "                  Linearitaet nicht messbar",
        ]
        if lin and abs(lin - 2.0) > 0.02:
            z.append(f"  ⚠ Die Erregung ist nicht linear ({lin:.3f}x statt "
                     f"2,000x) — in einem linearen Loeser ist das ein Befund "
                     f"ueber den LAUF, nicht ueber die Maschine.")
    text = "\n".join(z)
    print()
    print(text)
    _ablegen(args, "feld2d", text,
             daten={"art": art, "anisotropie": round(xi, 4),
                    "B_laengs_T": round(b_hoch, 5), "B_quer_T": round(b_tief, 5),
                    "anisotropie_glatt": round(xi_glatt, 5),
                    "klirr_pct": [a1["klirr_pct"], a2["klirr_pct"]],
                    "dreiecke": ctx["netz"]["dreiecke"],
                    "knoten": ctx["netz"]["knoten"],
                    **({"erregung": {k: (None if v is None else round(v, 5))
                                     for k, v in err.items()}} if err else {})},
             pid=kennung)
    return 0


def cmd_feld2d(args) -> int:
    """ASM-Feld harmonisch rechnen (Elmer 2-D) -- Stufe „feld" der Asynchronmaschine.

    Warum es dieses Verb ueberhaupt gibt
    -------------------------------------

    Die analytische ASM-Stufe (``ema_asm``) setzt den Schlupf aus einer
    Leistungsbilanz an und das Luftspaltfeld aus einem angenommenen
    Carter-Faktor. Beides sind **Annahmen**, und beide entscheiden ueber das
    Moment. Ob die gezeichnete Maschine sie einloest, kann nur ein Feld sagen.

    Gerechnet wird in drei Messschritten, und keiner davon setzt eine Zahl, die
    er auch messen koennte:

    1. **Steg saettigen** -- die Permeabilitaet des Blechstegs ueber der
       Kaefignut wird eingestellt, bis der Steg bei seiner Saettigung steht.
       Mit dem vollen mu_r des Blechs schliesst er das Hauptfeld kurz
       (gemessen 12 T im Steg gegen 0,07 T im Joch), mit mu_r = 1 ist die Nut
       offen und der Carter-Effekt frisst die Hauptinduktivitaet.
    2. **Leerlauf** -- der Carter-Faktor, den die GEZEICHNETE Nut wirklich hat.
    3. **Momenten-Schlupf-Kennlinie** -- bei welchem Schlupf das Feld das
       geforderte Moment traegt, und wo das Kippmoment liegt.

    Die Abweichung gegen die analytische Stufe wird ausgegeben, nicht
    weggerechnet.

    Exit: 0 = ok, 2 = Bedienfehler, 4 = Rechenfehler.
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)

    if not (payload.get("geom") or {}):
        return _die("Keine Geometrie im Payload -- feld2d braucht geom.", EXIT_USAGE)

    import ema_maschinenart as MA
    art = MA.art_code(payload)

    kennung = getattr(args, "projekt", None) or getattr(args, "_pid", None)
    pdir = _projekt_pfad(kennung) if kennung else ""
    import tempfile
    arbeit = os.path.join(pdir, "feld2d") if pdir else \
        os.path.join(tempfile.gettempdir(), f"feld2d_{os.getpid()}")

    rpm = float(getattr(args, "rpm", 0) or payload.get("rpm_to")
                or payload.get("rpm_from") or 3000.0)
    last = float(getattr(args, "last_nm", 0) or payload.get("load_nm") or 100.0)

    # **EIN Verb, der richtige Loeser.** Bis zum 20.09.2026 war `feld2d` die
    # Kaefiglaeuferstufe und wies alles andere ab -- auch die
    # Reluktanzmaschine, fuer die Elmer 2-D genau das richtige Werkzeug ist:
    # sie ist magnetostatisch, ihr Moment kommt allein aus der
    # Laeufergeometrie. Gemeldet als „elmer geht bei reluktanz nicht". Zwei
    # Verbnamen fuer „rechne das Feld in Elmer 2-D" waeren die schlechtere
    # Loesung: ein oertliches Modell (und ein Mensch) muss dann wissen, welcher
    # Loeser zu welcher Bauart gehoert -- und genau dafuer gibt es
    # `ema_maschinenart`.
    # Die EESM geht denselben Weg (20.09.2026). Ihre Erregerwicklung fuehrt
    # GLEICHstrom, und eine eingepraegte Gleichdurchflutung ist magnetostatisch
    # exakt darstellbar -- das ist gerade der Fall, den dieser Loeser kann.
    # Nicht darstellbar ist, was zeitabhaengig ist (Kaefig, kommutierter Anker),
    # und deshalb bleibt die GSM draussen.
    if art in ("synrm", "eesm"):
        return _feld2d_magnetostatisch(args, payload, art, arbeit, kennung)

    try:
        MA.pruefe_stufe(art, "feld")
    except MA.ArtNichtUnterstuetzt as e:
        return _die(str(e), EXIT_USAGE)
    if art != "asm":
        return _die(f"feld2d ist die Kaefiglaeufer-Stufe; '{art}' gehoert nicht "
                    f"hierher. 'maschinenart {art}' sagt, was diese Art traegt.",
                    EXIT_USAGE)

    import ema_em2d_harm as EH
    try:
        kz = EH.rechne(payload, rpm=rpm, last_nm=last, work_dir=arbeit,
                       gap_lagen=int(getattr(args, "gap_lagen", 0) or EH.GAP_LAGEN),
                       mu_r_steg=float(getattr(args, "mu_r_steg", 0) or 0.0),
                       schlupf_suche=not getattr(args, "ohne_kennlinie", False),
                       log=lambda t: print(f"  {t}"))
    except Exception as e:
        return _oertlicher_fehlschlag(e, "Feldlauf")

    text = EH.bericht(kz)
    print()
    print(text)
    _ablegen(args, "feld2d", text,
             daten={k: v for k, v in kz.items() if k != "analytisch"},
             pid=kennung)
    return 0


def cmd_feld3d(args) -> int:
    """ASM-Feld harmonisch in 3-D (Elmer) -- Stufe „em3d" der Asynchronmaschine.

    Wofuer es dieses Verb gibt, und wofuer nicht
    ---------------------------------------------

    Nicht fuer ein besseres Moment. Der Luftspalt (0,7 mm) laesst sich in einem
    bezahlbaren 3-D-Netz nicht aufloesen -- gemessen bricht das Vernetzen mit
    Verfeinerungsband nach 1 h 56 min ohne Ergebnis ab. Das absolute Moment aus
    diesem Netz waere keine Aussage, und ``feld2d`` bleibt die tragende
    Feldstufe der Asynchronmaschine.

    Es gibt dieses Verb fuer die EINE Groesse, die ein Querschnitt
    grundsaetzlich nicht hergeben kann: den **Kurzschlussring**. In 2-D sind die
    Kaefigstaebe ideal kurzgeschlossen; ``ema_asm`` schlaegt den Ring mit
    ``KURZSCHLUSSRING_ZUSCHLAG = 0,20`` auf den Stabverlust auf -- eine Zahl,
    die gesetzt und nie gemessen war. Dieses Verb hat sie gemessen, als
    Verhaeltnis auf EINEM Netz, in dem der Netzfehler in Zaehler und Nenner
    gleich steckt:

        L =  60 mm   Ring/Stab 87,6 %
        L = 120 mm   Ring/Stab 44,1 %

    Der Anteil ist also keine Konstante -- der Ring wird nicht laenger, wenn das
    Paket es wird. ``ema_asm.kurzschlussring_zuschlag`` rechnet ihn seitdem aus
    der Geometrie (klassische Umrechnung, unabhaengig hergeleitet) und trifft die
    3-D-Messung an beiden Laengen auf 12-13 %.

    ``--nur-netz`` baut nur das Netz und sagt, was der Lauf kosten wird. Das ist
    in 3-D die eigentliche Frage, und man soll sie beantworten koennen, BEVOR
    man eine Stunde wartet.

    Exit: 0 = ok, 2 = Bedienfehler, 4 = Rechenfehler.
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)

    if not (payload.get("geom") or {}):
        return _die("Keine Geometrie im Payload -- feld3d braucht geom.", EXIT_USAGE)

    import ema_maschinenart as MA
    art = MA.art_code(payload)
    try:
        MA.pruefe_stufe(art, "em3d")
    except MA.ArtNichtUnterstuetzt as e:
        return _die(str(e), EXIT_USAGE)
    if art != "asm":
        return _die(f"feld3d ist die Kaefiglaeufer-Stufe; '{art}' gehoert nicht "
                    f"hierher. 'maschinenart {art}' sagt, was diese Art traegt.",
                    EXIT_USAGE)

    kennung = getattr(args, "projekt", None) or getattr(args, "_pid", None)
    pdir = _projekt_pfad(kennung) if kennung else ""
    import tempfile
    arbeit = os.path.join(pdir, "feld3d") if pdir else \
        os.path.join(tempfile.gettempdir(), f"feld3d_{os.getpid()}")

    geom = payload.get("geom") or {}
    rpm = float(getattr(args, "rpm", 0) or payload.get("rpm_to")
                or payload.get("rpm_from") or 3000.0)
    last = float(getattr(args, "last_nm", 0) or payload.get("load_nm") or 100.0)
    axial = float(getattr(args, "axial_mm", 0) or geom.get("axialLen") or 80.0)

    import ema_asm
    import ema_em3d_harm as E3
    kf = dict(ema_asm.kaefig(geom, axial))
    kf["steg_mm"] = ema_asm.KAEFIG_STEG_MM
    # Ist der Kaefig gar nicht auslegbar, ist auch das 3-D-Netz sinnlos: es
    # vernetzt dann die Fertigungsuntergrenze und rechnet stundenlang an einer
    # Maschine, die es nicht gibt. Lieber ein begruendetes Nein in Sekunden.
    if not kf.get("erreichbar", True):
        print()
        print("Nicht gerechnet — " + ema_asm.nicht_erreichbar_text(kf))
        return 2
    try:
        if getattr(args, "nur_netz", False):
            nz = E3.netzkosten(geom, kf, axial, arbeit,
                               gap_lagen=int(getattr(args, "gap_lagen", 0) or 2),
                               lagen_axial=int(getattr(args, "lagen_paket", 0) or 4),
                               lagen_ring=int(getattr(args, "lagen_ring", 0) or 2),
                               lagen_stirn=int(getattr(args, "lagen_stirn", 0) or 2),
                               lc_eisen_mm=float(getattr(args, "lc_eisen_mm", 0) or 8.0),
                               log=lambda t: print(f"  {t}"))
            text = (f"3-D-Netz der Kaefiglaeufer-Stufe, {axial:.0f} mm Paket\n"
                    f"  {nz['knoten']} Knoten ({nz['tets']} Elemente), "
                    f"{nz['netzzeit_s']:.0f} s Netzzeit; Lagen "
                    f"{nz['lagen']['paket']} Paket / {nz['lagen']['ring']} Ring "
                    f"/ {nz['lagen']['stirn']} Stirn\n"
                    f"  kleinstes Element {1000 * nz['lc_gap_m']:.2f} mm bei "
                    f"{1000 * nz['gap_m']:.2f} mm Luftspalt -- der Spalt ist "
                    f"{'aufgeloest' if nz['lc_gap_m'] <= nz['gap_m'] else 'NICHT aufgeloest'}.\n"
                    f"  Aussenrand {nz['rand_mantel']} Mantel- und "
                    f"{nz['rand_deckel']} Stirnflaechen.\n"
                    f"  Der Loeser ist der teure Teil, nicht das Netz: das "
                    f"harmonische Kantenelement-System ist komplex und hat "
                    f"doppelt so viele Unbekannte wie das magnetostatische."
                    + (f"\n  ACHTUNG: ueber der gemessenen Grenze dieser "
                       f"Maschine ({E3.KNOTEN_WARNUNG} Knoten). Gemessen "
                       f"brauchen 102.918 Knoten 12,9 GB; bei rund 200.000 "
                       f"bricht MUMPS mit fehlendem Arbeitsspeicher ab — und "
                       f"Elmer meldet danach trotzdem 'FINISHED'."
                       if nz.get("zu_gross") else ""))
            print()
            print(text)
            _ablegen(args, "feld3d", text, daten=nz, pid=kennung)
            return 0
        kz = E3.ring_wirkung(payload, rpm=rpm, last_nm=last, work_dir=arbeit,
                             gap_lagen=int(getattr(args, "gap_lagen", 0) or 2),
                             lagen_axial=int(getattr(args, "lagen_paket", 0) or 4),
                             lagen_ring=int(getattr(args, "lagen_ring", 0) or 2),
                             lagen_stirn=int(getattr(args, "lagen_stirn", 0) or 2),
                             lc_eisen_mm=float(getattr(args, "lc_eisen_mm", 0) or 8.0),
                             mu_r_steg=float(getattr(args, "mu_r_steg", 0) or 0.0),
                             timeout=int(getattr(args, "timeout_s", 0) or 7200),
                             log=lambda t: print(f"  {t}"))
    except Exception as e:
        was = "Netzbau" if getattr(args, "nur_netz", False) else "Feldlauf"
        return _oertlicher_fehlschlag(e, f"3-D-{was}")

    text = E3.bericht(kz)
    print()
    print(text)
    _ablegen(args, "feld3d", text,
             daten={k: v for k, v in kz.items() if k != "analytisch"},
             pid=kennung)
    return 0


def cmd_aufgabe(args) -> int:
    """Eine neue Aufgabe zerlegen: was ist gefordert, was steht schon da, was fehlt.

    Der Schritt VOR der Recherche. Ins Netz zu gehen ist billig, aber ungezielt:
    ohne zu wissen, welche Angabe fehlt, sucht man nach dem, was man ohnehin schon
    hat. Deshalb wird hier zuerst der eigene Bestand befragt — abgelegte
    Fahrzyklen, gemessene Regeln, gerechnete Laeufe, die Wissensbasis und die
    recherchierten Vergleichswerte — und erst was dort NICHT steht, ist ein Grund
    fuer eine Suche oder eine Rueckfrage.

    Exit: 0 = ok, 2 = Bedienfehler.
    """
    text = " ".join(args.beschreibung or []).strip()
    if not text:
        return _die("'aufgabe' braucht die Aufgabenbeschreibung als Text.", EXIT_USAGE)

    bestand = {}

    # Was oertlich vorhanden ist -- jede Quelle einzeln, damit ein fehlendes
    # Teilstueck (kein Ollama, keine Datenbank) den Rest nicht mitnimmt.
    try:
        import ema_db
        import ema_zyklen
        conn = ema_db.oeffne()
        bestand["zyklen"] = [z for z in ema_zyklen.liste(conn) if z["herkunft"] == "eigen"]
        bestand["laeufe"] = len(ema_db.liste(conn))
    except Exception as e:                                   # noqa: BLE001
        bestand["zyklen"], bestand["laeufe"] = [], f"nicht lesbar ({e})"
    try:
        import ema_lernen
        bestand["regeln"] = len(ema_lernen.gemessene_regeln() or [])
        bestand["erfahrungen"] = len(ema_lernen.erfahrungen() or [])
    except Exception:                                        # noqa: BLE001
        bestand["regeln"] = bestand["erfahrungen"] = 0
    try:
        import ema_rag
        treffer = ema_rag.search(text, k=4) or []
        bestand["wissen"] = [{"dokument": t.get("doc") or t.get("title") or "?",
                              "auszug": (t.get("text") or "")[:160]} for t in treffer]
    except Exception as e:                                   # noqa: BLE001
        bestand["wissen"] = []
        bestand["wissen_fehler"] = str(e)

    offen = []
    zeilen = []
    for pkt in PFLICHTPUNKTE:
        stand, wie = "OFFEN", pkt["hinweis"]
        if pkt["quelle"] == "zyklen":
            # Der Bestand ERGAENZT die Entscheidung, er ersetzt sie nicht. Frueher
            # stand hier nur "abgelegt: <fuenf Namen> — passt einer?", und weil
            # alle fuenf Fahrzeuge waren, war die einzige angebotene Antwort ein
            # Fahrzeug. Nach Art getrennt ist auch das Fehlen eine Auskunft:
            # "Lastspiele: keines" sagt, dass ein Roboterarm eines BRAUCHT.
            stand = "PRUEFEN" if bestand["zyklen"] else "OFFEN"
            fahrten = [z["name"] for z in bestand["zyklen"] if z.get("art") != "lastspiel"]
            spiele = [z["name"] for z in bestand["zyklen"] if z.get("art") == "lastspiel"]
            wie = (pkt["hinweis"]
                   + "\n  abgelegte Fahrzyklen: " + (", ".join(fahrten[:5]) or "keine")
                   + "\n  abgelegte Lastspiele: " + (", ".join(spiele[:5]) or "keines"))
        elif pkt["quelle"] == "fest":
            # Nicht „ableitbar", sondern unverrueckbar: das sind Annahmen der
            # Toolchain, die man nur NENNEN, nicht einstellen kann.
            stand = "FEST"
        elif pkt["quelle"] in ("schema", "paarvergleich"):
            stand = "ABLEITBAR"
        zeilen.append((pkt["name"], stand, pkt["frage"], wie))
        if stand == "OFFEN":
            offen.append(pkt)

    if getattr(args, "json", False):
        return emit({"aufgabe": text, "bestand": bestand,
                     "punkte": [dict(name=n, stand=s, frage=f, hinweis=h)
                                for n, s, f, h in zeilen],
                     "offen": [p["name"] for p in offen]}, args)

    print(f"Aufgabe: {text}\n")
    print("Was vor dem ersten Lauf feststehen muss")
    print("-" * 72)
    for name, stand, frage, wie in zeilen:
        print(f"  [{stand:9}] {name:14} {frage}")
        print(f"{'':14} {wie}")
    print()
    print("Eigener Bestand")
    print("-" * 72)
    print(f"  gerechnete Laeufe in der Datenbank : {bestand['laeufe']}")
    print(f"  gemessene Regeln / Erfahrungen     : {bestand['regeln']} / {bestand['erfahrungen']}")
    print(f"  eigene Fahrzyklen                  : "
          f"{', '.join(z['name'] for z in bestand['zyklen']) or '— keine —'}")
    if bestand["wissen"]:
        print("  Wissensbasis passt an:")
        for t in bestand["wissen"]:
            print(f"    · {t['dokument']}: {t['auszug']}…")
    else:
        print("  Wissensbasis                       : kein Treffer"
              + (f" ({bestand.get('wissen_fehler')})" if bestand.get("wissen_fehler") else ""))
    print()
    print("Offen — dafuer Rueckfrage oder Recherche, NICHT raten")
    print("-" * 72)
    if not offen:
        print("  nichts offen.")
    else:
        for p in offen:
            print(f"  · {p['name']}: {p['frage']}")
        stichworte = " ".join(text.split()[:8])
        print()
        print("  Naechste Schritte:")
        print(f"    python3 cae_cli.py recherche suche \"{stichworte}\" --treffer 5")
        print( "    python3 cae_cli.py recherche hole <adresse>")
        print( "    python3 cae_cli.py recherche merke --projekt last --adresse <adresse> \\")
        print( "        --wert \"groesse=wert einheit :: woertliches Zitat\"")
        print( "    (was nur der Auftraggeber weiss — Bauraum, Moment, Einsatz — wird GEFRAGT,")
        print( "     nicht recherchiert)")
    return EXIT_OK


def cmd_zyklus(args) -> int:
    """Fahrzyklen nachsehen, bauen, ablegen — der Speicher ist die gemeinsame DB.

    Exit: 0 ok, 2 Bedienfehler.
    """
    import ema_db
    import ema_zyklen
    conn = ema_db.oeffne()
    was = args.was

    if was == "liste":
        eintraege = ema_zyklen.liste(conn)
        if getattr(args, "json", False):
            return emit(eintraege, args)
        # Die Liste beantwortet die zweite Frage. Die erste steht darueber, weil
        # sie sonst uebersprungen wird: wer nur Fahrzeuge sieht, waehlt ein
        # Fahrzeug -- auch fuer einen Roboterarm.
        print("Zuerst entscheiden, DANN waehlen:")
        print("  faehrt auf Raedern      -> Fahrzyklus (v ueber t) + Fahrzeug")
        print("  dreht nur (Achse, Spindel, Pumpe, Luefter, Winde, Pruefstand)")
        print("                          -> Lastspiel (Drehzahl und Moment ueber t)")
        print("  weder noch              -> 'off': Auslegungspunkt und Kennfeld genuegen")
        print("Passt nichts Abgelegtes, wird eines gebaut: 'zyklus anlegen "
              "--phasen ...' bzw. '--lastspiel ...'.\n")

        fahrten = [z for z in eintraege if z.get("art") == "fahrt"]
        spiele = [z for z in eintraege if z.get("art") == "lastspiel"]
        keiner = [z for z in eintraege if z.get("art") == "keiner"]

        print(f"FAHRZYKLEN — Geschwindigkeit ueber der Zeit, Moment aus dem Fahrzeug")
        print(f"{'Name':22} {'Herkunft':10} {'v_max':>7} {'Dauer':>7} {'Weg':>7}  gedacht fuer")
        for z in fahrten:
            print(f"{z['name']:22} {z['herkunft']:10} "
                  f"{z.get('v_max_kmh', '—'):>7} {z.get('dauer_s', '—'):>7} "
                  f"{z.get('weg_km', '—'):>7}  {z['gedacht_fuer']}")
            if z.get("achtung"):
                print(f"{'':22} ACHTUNG: {z['achtung']}")

        print(f"\nLASTSPIELE — Drehzahl und Moment der Welle, kein Fahrzeug")
        if not spiele:
            print("  (keines abgelegt — fuer eine Maschine, die dreht ohne zu fahren, "
                  "ist das die zu bauende Art)")
        print(f"{'Name':22} {'Herkunft':10} {'n_max':>7} {'Dauer':>7} {'T_eff':>7}  gedacht fuer")
        for z in spiele:
            print(f"{z['name']:22} {z['herkunft']:10} "
                  f"{z.get('n_max_rpm', '—'):>7} {z.get('dauer_s', '—'):>7} "
                  f"{z.get('T_rms_Nm', '—'):>7}  {z['gedacht_fuer']}")
        for z in keiner:
            print(f"\nKEIN LASTFALL\n{z['name']:22} {z['herkunft']:10}  {z['gedacht_fuer']}")
        return EXIT_OK

    if was == "zeigen":
        if args.name in ema_zyklen.EINGEBAUT:
            e = ema_zyklen.EINGEBAUT[args.name]
            return emit({"name": args.name, "herkunft": "eingebaut",
                         "beschreibung": e["beschreibung"],
                         "gedacht_fuer": e["gedacht_fuer"],
                         **ema_zyklen._kennzahlen(e["bauer"])}, args)
        z = ema_zyklen.holen(conn, args.name)
        if not z:
            return _die(f"Zyklus '{args.name}' nicht gefunden — 'zyklus liste' zeigt "
                        f"die vorhandenen.", EXIT_USAGE)
        if not getattr(args, "punkte", False):
            z = {k: v for k, v in z.items() if k != "punkte"}
        return emit(z, args)

    if was == "anlegen":
        # Genau EINE der beiden Arten. Beides zugleich waere zweierlei Wahrheit
        # ueber dieselbe Welle, keines von beidem eine leere Ablage.
        if bool(args.phasen) == bool(getattr(args, "lastspiel", None)):
            return _die(
                "Genau eines von beidem angeben:\n"
                "  --phasen   'ziel_kmh:dauer_s,...'      Fahrzyklus (braucht --fahrzeug)\n"
                "  --lastspiel 'rpm:Nm:dauer_s,...'       Lastspiel der Welle (kein Fahrzeug)\n"
                "Faehrt die Maschine auf Raedern, ist es das erste. Dreht sie nur "
                "(Roboterachse, Spindel, Pumpe, Luefter, Winde, Pruefstand), das zweite.",
                EXIT_USAGE)
        try:
            fahrzeug = {}
            for zuweisung in (args.fahrzeug or []):
                if "=" not in zuweisung:
                    return _die(f"'{zuweisung}': erwartet wird GROESSE=WERT", EXIT_USAGE)
                k, v = zuweisung.split("=", 1)
                fahrzeug[k.strip()] = float(v)
            if getattr(args, "lastspiel", None):
                csv = ema_zyklen.aus_lastspiel(ema_zyklen.lastspiel_lesen(args.lastspiel))
            else:
                csv = ema_zyklen.aus_phasen(ema_zyklen.phasen_lesen(args.phasen))
            z = ema_zyklen.speichern(conn, args.name, csv,
                                     beschreibung=args.beschreibung or "",
                                     fahrzeug_dict=fahrzeug)
        except ValueError as e:
            return _die(str(e), EXIT_USAGE)
        dauer = len(z["punkte"].splitlines()) - 1
        if z["art"] == "lastspiel":
            eck = next((x for x in ema_zyklen.liste(conn) if x["name"] == z["name"]), {})
            print(f"Lastspiel '{z['name']}' abgelegt ({dauer} s, bis "
                  f"{eck.get('n_max_rpm', 0):.0f} 1/min, {eck.get('T_max_Nm', 0):.2f} Nm "
                  f"Spitze, {eck.get('T_rms_Nm', 0):.2f} Nm effektiv). Kein Fahrzeug — "
                  f"kein Weg, kein Verbrauch je 100 km.\n"
                  f"Verwenden mit: run analyse --zyklus {z['name']}")
        else:
            print(f"Fahrzyklus '{z['name']}' abgelegt ({dauer} s, "
                  f"Fahrzeug {z['fahrzeug']['mass_kg']:.0f} kg). "
                  f"Verwenden mit: run analyse --zyklus {z['name']}")
        return EXIT_OK

    if was == "loeschen":
        if ema_zyklen.loeschen(conn, args.name):
            print(f"Zyklus '{args.name}' geloescht.")
            return EXIT_OK
        return _die(f"Zyklus '{args.name}' nicht gefunden.", EXIT_USAGE)

    return _die(f"Unbekannt: {was}", EXIT_USAGE)


def _ablegen(args, verb: str, text: str, *, daten=None, ok: bool = True,
             pid: str = "") -> None:
    """Das Ergebnis eines oertlichen Verbs bleibend ins Projekt legen.

    Warum ueberhaupt: von den oertlichen Verben schrieb bisher nur ``feldbild``
    etwas auf die Platte. ``paarvergleich``, ``screen``, ``rotor-check`` und
    ``sicherheit`` -- die Verben, mit denen ein Agent eine Auslegung tatsaechlich
    ENTSCHEIDET -- gaben ihr Ergebnis auf ``stdout`` aus. Im Agentenreiter stand
    es dann in der rechten Spalte, wanderte nach oben aus dem Bild und war beim
    naechsten Start weg. Die Begruendung eines Entwurfs ueberlebte den Entwurf
    nicht.

    Kein Projekt, keine Ablage: bei ``--frisch`` oder ``--payload`` gibt es
    schlicht keinen Ort dafuer, und ein Ordner „irgendwo" waere schlechter als
    keiner. Das wird gesagt, nicht verschwiegen.
    """
    if getattr(args, "ohne_ablage", False):
        return
    kennung = (pid or getattr(args, "projekt", "") or getattr(args, "_pid", "") or "")
    if not kennung:
        return
    pdir = _projekt_pfad(kennung)
    if not pdir:
        return
    import ema_steckbrief
    a = ema_steckbrief.ablegen(pdir, verb, text, daten=daten, ok=ok,
                               befehl=" ".join(sys.argv[1:])[:400])
    if a.get("ok"):
        print(f"  abgelegt: {os.path.relpath(a['datei'], os.path.dirname(pdir))}")
    else:
        print(f"  (nicht abgelegt: {a.get('grund')})", file=sys.stderr)


def cmd_aehnlich(args) -> int:
    """Welche anderen Projekte dieser Auslegung gleichen — und WORIN.

    Verknuepfen liess sich schon immer (``project.json``s ``links``), aber die
    Kennung musste man WISSEN. Bei 75 abgelegten Projekten heisst das: man
    verknuepft, woran man sich erinnert, und das ist selten das Aehnlichste.

    Verglichen wird ueber **dimensionslose** Merkmale — eine 75-mm-Maschine und
    eine 300-mm-Maschine koennen dieselbe Auslegung sein; wer ueber Absolutmasse
    vergleicht, findet nur, was zufaellig gleich gross ist. **Die Begruendung
    gehoert zum Treffer**: eine Rangliste ohne „worin gleich, worin anders" ist
    eine Behauptung.

    Exit: 0 = Treffer, 1 = keine.
    """
    import ema_projekt as PJ
    pdir = _projekt_pfad(args.projekt)
    if not pdir:
        return _die(f"Projekt '{args.projekt}' nicht gefunden.", EXIT_USAGE)
    treffer = PJ.aehnlich(pdir, n=getattr(args, "n", 5))
    if getattr(args, "json", False):
        emit({"ok": bool(treffer), "projekt": os.path.basename(pdir),
              "treffer": treffer}, args)
        return EXIT_OK if treffer else 1
    if not treffer:
        print(f"Keine vergleichbaren Projekte zu {os.path.basename(pdir)} "
              f"(hat es einen Payload?).")
        return 1
    print(f"Aehnlich zu {os.path.basename(pdir)}:\n")
    for e in treffer:
        marke = "  DUBLETTE — derselbe Payload" if e["dublette"] else ""
        print(f"  {e['id']}  {e['aehnlichkeit']:.0%}{marke}")
        if e["label"] != e["id"]:
            print(f"      {e['label']}  [{e['status']}]")
        print(f"      gleich: {', '.join(e['gleich']) or '—'}")
        print(f"      anders: {', '.join(e['anders'][:5]) or '—'}")
        kw = e.get("kennwerte") or {}
        if kw:
            print("      " + "  ".join(f"{k}={v}" for k, v in kw.items()))
        print("")
    print("  Einen Verweis festhalten: cae_cli.py raw POST /project/"
          f"{os.path.basename(pdir)}/links '{{\"id\": \"<Kennung>\"}}'")
    return EXIT_OK


def cmd_papierkorb(args) -> int:
    """Was entsorgt wurde, zurueckholen — oder endgueltig leeren.

    Geloescht wird in diesem Werkzeug nirgends mehr sofort: alles geht ueber
    ``ema_ablage`` in ``<projekt>/.papierkorb/``. Das hier ist der Gegenweg.
    Ohne ihn waere der Korb dasselbe wie die frueheren Agentenlaeufe vor
    ``/agent/laeufe`` -- aufgehoben und unerreichbar, und das ist von weg
    nicht zu unterscheiden.

    Exit: 0 = ok, 1 = leer bzw. nichts zurueckgeholt, 2 = Bedienfehler.
    """
    import ema_ablage as AB
    pdir = _projekt_pfad(args.projekt)
    if not pdir:
        return _die(f"Projekt '{args.projekt}' nicht gefunden.", EXIT_USAGE)

    if args.was == "zurueck":
        if not args.marke:
            return _die("'zurueck' braucht --marke (siehe 'papierkorb liste').",
                        EXIT_USAGE)
        r = AB.wiederherstellen(pdir, args.marke)
        if not r.get("ok"):
            return _die(r.get("grund", "nicht zurueckgeholt"), 1)
        emit(r, args)
        print(f"  zurueckgeholt: {r['pfad']}")
        if r.get("hinweis"):
            print(f"  {r['hinweis']}")
        return EXIT_OK

    if args.was == "leeren":
        # Die einzige Stelle im ganzen Werkzeug, nach der etwas wirklich weg
        # ist -- deshalb hier ein zweites ausdrueckliches Ja.
        r = AB.endgueltig(pdir, args.marke or "", bestaetigt=args.ja)
        if r.get("bestaetigung_noetig"):
            print(r["text"])
            print("  Zum Ausfuehren: --ja")
            return 1
        emit(r, args)
        print(f"  endgueltig geloescht: {r['geloescht']} Eintrag/Eintraege")
        return EXIT_OK

    eintraege = AB.inhalt(pdir)
    if getattr(args, "json", False):
        emit({"ok": True, "projekt": os.path.basename(pdir),
              "eintraege": eintraege}, args)
        return EXIT_OK if eintraege else 1
    if not eintraege:
        print(f"Papierkorb von {os.path.basename(pdir)} ist leer.")
        return 1
    print(f"Papierkorb von {os.path.basename(pdir)} — {len(eintraege)} Eintrag/Eintraege:")
    for e in eintraege:
        zustand = "" if e.get("da") else "  (nicht mehr da)"
        print(f"  {e['marke']}  {e['groesse']:>9s}  {e.get('herkunft') or e['name']}"
              + (f"  — {e['grund']}" if e.get("grund") else "") + zustand)
    print("\n  Zurueckholen: papierkorb zurueck --marke <Marke>")
    return EXIT_OK


def cmd_auftrag(args) -> int:
    """``AUFTRAG.md`` eines Projekts zeigen oder ERGAENZEN.

    Die Absicht hinter einer Auslegung stand nirgends. ``design.brief`` ist EIN
    Satz aus der Maske; warum eine Entscheidung so und nicht anders fiel, welche
    Randbedingung der Auftraggeber genannt hat und was noch offen ist, stand
    allein im Gespraech -- also nirgends, sobald das Fenster zu war. Ein
    Agentenlauf faengt die Begruendungen dann von vorn an und geht einen schon
    verworfenen Weg ein zweites Mal.

    **Ergaenzt wird, nicht ueberschrieben**: es gibt hier kein ``--ersetzen``.
    Eine ueberholte Entscheidung wird als ueberholt vermerkt, nicht getilgt --
    warum etwas verworfen wurde, ist selbst eine Auskunft.

    Exit: 0 = ok, 1 = es gibt (noch) keinen Auftrag, 2 = Bedienfehler.
    """
    import ema_auftrag as AU
    pdir = _projekt_pfad(args.projekt)
    if not pdir:
        return _die(f"Projekt '{args.projekt}' nicht gefunden — 'projects' zeigt "
                    f"die vorhandenen.", EXIT_USAGE)

    if getattr(args, "ergaenzen", None):
        text = (getattr(args, "text", "") or "").strip()
        if not text:
            return _die("--ergaenzen braucht --text \"…\" — was soll festgehalten "
                        "werden?", EXIT_USAGE)
        erg = AU.ergaenzen(pdir, args.ergaenzen, text,
                           quelle=getattr(args, "quelle", "") or "cae_cli")
        if not erg.get("ok"):
            return _die(erg.get("grund", "nicht ergaenzt"), EXIT_USAGE)
        emit(erg, args)
        print(f"  ergaenzt: {erg['abschnitt']} in {AU.pfad(pdir)}")
        return EXIT_OK

    txt = AU.lesen(pdir)
    if not txt.strip():
        # Ein fehlender Auftrag ist kein Fehler des Werkzeugs, sondern eine
        # Auskunft ueber das Projekt -- und der naechste Schritt steht dabei.
        print(f"Kein AUFTRAG.md in {pdir}.")
        print("  Anlegen geschieht bei der Projektanlage; nachtragen mit")
        print(f"  cae_cli.py auftrag --projekt {os.path.basename(pdir)} "
              f"--ergaenzen ziel --text \"…\"")
        return 1
    if getattr(args, "json", False):
        emit({"ok": True, "projekt": os.path.basename(pdir),
              "pfad": AU.pfad(pdir), "abschnitte": AU.abschnitte(pdir),
              "text": txt}, args)
        return EXIT_OK
    print(txt)
    return EXIT_OK


def cmd_steckbrief(args) -> int:
    """Was dieses Projekt IST und was daran gerechnet wurde -- in einem Absatz.

    Der Anlass war eine Beobachtung am fahrenden Agenten: auf „erstelle kurz
    einen Steckbrief ueber das Projekt" beschrieb er das **Monorepo** -- Ports,
    Teilprojekte, Git-Zweig -- statt der Maschine. Das war kein Fehlschluss,
    sondern die einzige Beschreibung, die er hatte: ueber die Maschine stand ihm
    nichts zur Verfuegung ausser einer ``results.json`` von 1,7 MB, und was sonst
    „Projekt" hiess, stand in ``CLAUDE.md``.

    Hier steht nichts Gerechnetes. Was auf der Platte fehlt, steht als fehlend
    da -- nicht als 0 und nicht als Naeherung -- und jeder Kennwert traegt seine
    Herkunft mit (``analytisch`` sieht sonst aus wie ``fdm2d``).

    Exit: 0 = Steckbrief steht, 1 = das Projekt hat eine Warnung (nichts
    gerechnet, Sicherheitskriterium verletzt, Festigkeit nur analytisch).
    """
    import ema_steckbrief as SB
    pdir = _projekt_pfad(args.projekt)
    if not pdir:
        return _die(f"Projekt '{args.projekt}' nicht gefunden — 'projects' zeigt "
                    f"die vorhandenen.", EXIT_USAGE)
    sb = SB.steckbrief(pdir)
    if not sb.get("ok"):
        return _die(sb.get("grund", "kein Steckbrief"), EXIT_USAGE)

    if getattr(args, "json", False):
        emit(sb, args)
        return EXIT_OK if not sb["warnungen"] else 1

    print(SB.als_text(sb, kurz=getattr(args, "kurz", False)))
    if getattr(args, "laeufe", False):
        print("")
        if sb.get("laeufe"):
            print(f"Fruehere Agentenlaeufe in diesem Projekt ({len(sb['laeufe'])}):")
            for l in sb["laeufe"]:
                dauer = int(l.get("sekunden") or 0)
                print(f"  {l['marke']}  {(l.get('kopf') or '?'):8s} "
                      f"{l.get('ereignisse', 0):5d} Ereignisse, "
                      f"{l.get('kacheln', 0):3d} Ergebnisse, {dauer // 60:02d}:"
                      f"{dauer % 60:02d}")
                for auftrag in (l.get("auftraege") or [])[:3]:
                    print(f"      > {auftrag}")
                if l.get("protokoll"):
                    print(f"      {l['protokoll']}")
        else:
            print("Fruehere Agentenlaeufe: keine.")
        print("")
        if sb["rechnungen"]:
            print(f"Abgelegte Rechnungen ({len(sb['rechnungen'])}):")
            for r in sb["rechnungen"]:
                print(f"  {r['marke']}  {r['verb']:14s} {r['ausgang']:22s} {r['datei']}")
        else:
            print("Abgelegte Rechnungen: keine.")
    return EXIT_OK if not sb["warnungen"] else 1


def cmd_beitrag(args) -> int:
    """Beitragsentwuerfe fuer Instagram und X aus einem gerechneten Projekt.

    Warum ein Verb und nicht nur ein Knopf im Studio-Reiter: was der Mensch
    tut, soll der Agent mit DEMSELBEN Werkzeug tun koennen. Ein Knopf, den nur
    die Oberflaeche hat, ist fuer den Agenten nicht vorhanden -- und ein Agent,
    der Beitraege von Hand schreibt, erfindet Zahlen.

    Veroeffentlicht wird nichts. Der Entwurf landet unter ``beitraege/`` im
    Projekt und im Terminal; kopiert und gepostet wird von Hand.

    Exit: 0 = Entwurf steht ohne Beanstandung, 1 = er steht, aber mit Hinweisen
    (ungedeckte Zahlen, nichts gerechnet) -- dasselbe Muster wie ``steckbrief``.
    """
    import ema_beitrag
    pdir = _projekt_pfad(args.projekt)
    if not pdir:
        return _die(f"Projekt '{args.projekt}' nicht gefunden — 'projects' zeigt "
                    f"die vorhandenen.", EXIT_USAGE)
    pid = os.path.basename(pdir.rstrip("/"))
    bilder = [b.strip() for b in (args.bilder or "").split(",") if b.strip()]
    kanaele = (["instagram", "x"] if args.kanal == "beide" else [args.kanal])

    ergebnisse, schlecht = [], False
    for kanal in kanaele:
        erg = ema_beitrag.erzeugen(pid, kanal, bilder=bilder or None,
                                   ton=args.ton, sprache=args.sprache,
                                   ablage=not getattr(args, "ohne_ablage", False))
        if not erg.get("ok"):
            return _die(erg.get("grund", "kein Entwurf"), EXIT_USAGE)
        ergebnisse.append(erg)
        schlecht = schlecht or bool(erg["hinweise"])

    if getattr(args, "json", False):
        emit(ergebnisse if len(ergebnisse) > 1 else ergebnisse[0], args)
        return 1 if schlecht else EXIT_OK

    for erg in ergebnisse:
        print(ema_beitrag.als_text(erg))
        ab = erg.get("ablage") or {}
        if ab.get("datei"):
            print(f"\nAbgelegt: {ab['datei']}")
        print("")
    return 1 if schlecht else EXIT_OK


def cmd_sicherheit(args) -> int:
    """Sicherheitskriterien eines gerechneten Projekts pruefen.

    Exit: 0 = alle bestanden, 1 = mindestens eines verletzt (Muster ``rotor-check``).
    """
    import ema_sicherheit
    pid = _newest_project() if args.projekt == "last" else args.projekt
    ordner = os.path.join(PROJECTS_ROOT, pid)
    try:
        with open(os.path.join(ordner, "results.json"), encoding="utf-8") as f:
            results = json.load(f)
    except FileNotFoundError:
        return _die(f"Kein results.json in '{pid}' — die Analyse ist nicht gelaufen.",
                    EXIT_USAGE)
    meta = {}
    try:
        with open(os.path.join(ordner, "meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
    except FileNotFoundError:
        pass

    befund = ema_sicherheit.pruefen(results, meta)
    text = ema_sicherheit.als_text(befund)
    if getattr(args, "json", False):
        emit({"projekt": pid, **befund}, args)
    else:
        print(f"Projekt: {pid}")
        print(text)
    _ablegen(args, "sicherheit", text, daten=befund, ok=befund["ok"], pid=pid)
    return EXIT_OK if befund["ok"] else 1


def cmd_feldbild(args) -> int:
    """Magnetfeldlinien-Bilder in den Projektordner legen -- durchsichtig, geschnitten.

    Warum als eigenes Verb und nicht als Nebenprodukt eines Laufs
    -------------------------------------------------------------

    Die rechte Spalte des Agentenreiters zeigt, was im Projekt an Bildern NEU
    entsteht (Aenderungszeit in ``charts/``/``cad_images/``). Sie zeigt also
    genau das, was gerechnet wurde -- und Feldbilder fallen bisher nur als
    Beiwerk eines vollen Pipelinelaufs ab (``em_field.png``, Minuten bis
    Stunden). Wer beim Zusehen sagt „zeig mir das Feld", will keinen neuen
    Pipelinelauf, sondern ein Bild aus der Geometrie, die gerade zur Debatte
    steht. Das kostet hier EINEN FDM-Lauf.

    Weil die Bilder ganz normal in ``charts/`` landen, braucht es dafuer
    **keinen eigenen Meldeweg je Agentenkopf**: PI und Hermes sehen sie beide
    ueber denselben Bilderpfad, und der Bericht findet sie spaeter auch.
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)

    geom = payload.get("geom") or {}
    if not geom:
        return _die("Keine Geometrie im Payload -- feldbild braucht geom.", EXIT_USAGE)

    kennung = getattr(args, "projekt", None) or getattr(args, "_pid", None)
    if not kennung:
        return _die("Kein Zielprojekt: --projekt <id> angeben (oder den Payload "
                    "mit --from-project holen, dann ist es dessen Projekt).",
                    EXIT_USAGE)
    pdir = _projekt_pfad(kennung)
    if not pdir:
        return _die(f"Projekt '{kennung}' nicht gefunden -- 'projects' zeigt die "
                    f"vorhandenen.", EXIT_USAGE)

    ansichten = [a.strip() for a in (args.ansicht or "").split(",") if a.strip()]
    import ema_feldbild as FB
    if not ansichten:
        ansichten = list(FB.ANSICHTEN)
    unbekannt = [a for a in ansichten if a not in FB.ANSICHTEN]
    if unbekannt:
        return _die(f"Unbekannte Ansicht(en): {', '.join(unbekannt)} -- waehlbar: "
                    f"{', '.join(FB.ANSICHTEN)}", EXIT_USAGE)

    # Betriebspunkt. --last leitet i_q/i_d aus Drehzahl und Last des Payloads ab,
    # ueber DIESELBE MTPA-Schaetzung, mit der auch die Pipeline ihre Lastbilder
    # rechnet -- ein eigener Stromansatz waere ein zweites Modell.
    iq = float(getattr(args, "iq", 0.0) or 0.0)
    id_ = float(getattr(args, "id_", 0.0) or 0.0)
    if getattr(args, "last", False) and abs(iq) + abs(id_) < 0.1:
        import ema_analysis as A
        rpm = float(payload.get("rpm_to") or payload.get("rpm_from") or 5000.0)
        last_nm = float(payload.get("load_nm") or 0.0)
        iq, id_ = A.estimate_dq_currents(geom, rpm, last_nm,
                                         b_gap_t=A._analytical_Bgap(geom))
        print(f"  Betriebspunkt aus dem Payload: {rpm:.0f} 1/min, {last_nm:.1f} Nm "
              f"-> i_q={iq:.0f} A, i_d={id_:.0f} A")

    sektor = tuple(float(x) for x in str(args.sektor).split(",")[:2])
    if len(sektor) != 2:
        return _die("--sektor braucht zwei Gradwerte, z.B. 25,115", EXIT_USAGE)

    ziel = os.path.join(pdir, "charts")
    # Die Scheibe hat ihre eigenen Bilder. Hier brach es bis zum 06.10.2026 mit
    # einem Traceback aus `_analytical_Bgap` ab -- ein Tor darf sagen „ich
    # rechne das nicht", aber nie als Absturz und nie ohne den Weg zu nennen.
    import ema_fluss as _FLb
    if _FLb.flussweg(geom) == "axial":
        return _die("Axialfluss: diese Bilder kommen aus der radialen FDM "
                    "(R = hypot(X, Y)) und meinen einen Zylinderschnitt. Die "
                    "Scheibe zeichnet `cae_cli.py axial --bilder --projekt "
                    f"{os.path.basename(pdir)}` (abgewickelter Schnitt und "
                    "B_gap ueber dem Radius), eine Bildreihe dazu mit "
                    "`--frames N`.", EXIT_USAGE)

    if int(getattr(args, "frames", 0) or 0) > 1:
        # Eine BILDREIHE ueber den Laeuferwinkel. Die Pipeline schreibt sie nur
        # fuer die PSM, weil `pruefe_feldweg` die radiale FDM fuer jede andere
        # Art als FELDWEG abweist -- vier von sechs Projektordnern blieben
        # dadurch leer. Hier ist es ausdruecklich ein BILD, und was der Art an
        # Physik fehlt, steht in jedem Frame.
        ordner = os.path.join(pdir, "frames_feld")
        fr = FB.frames(geom, ordner, n_frames=int(args.frames), N=int(args.n),
                       iq=iq, id_=id_,
                       rpm=float(payload.get("rpm_to") or 3000.0),
                       last_nm=float(payload.get("load_nm") or 0.0),
                       melde=lambda i, n: print(f"\r  Frame {i}/{n}",
                                                end="", flush=True))
        print()
        text = (f"{fr['n']} Frames ueber {fr['periode_grad']:.1f}\u00b0 mech "
                f"(eine Polteilung) nach {ordner}"
                + (f", Video {os.path.basename(fr['video'])}" if fr["video"]
                   else " (kein ffmpeg — kein Video)")
                + f"\n  Betriebspunkt i_q={fr['i_q_A']:.0f} A, i_d={fr['i_d_A']:.0f} A"
                + (f"\n  {fr['fussnote']}" if fr["fussnote"] else ""))
        print("ERGEBNIS: " + text)
        _ablegen(args, "feldbild", text, daten=fr, pid=os.path.basename(pdir))
        return EXIT_OK

    bilder = FB.feldbilder(
        geom, ziel, ansichten=ansichten, N=int(args.n),
        rotor_angle=math.radians(float(args.winkel)), iq=iq, id_=id_,
        axial_mm=float(payload.get("axial_len") or geom.get("axialLen") or 80.0),
        projekt_dir=pdir, vtu=getattr(args, "vtu", None), sektor=sektor)

    aus = {"projekt": os.path.basename(pdir), "ordner": ziel,
           "betriebspunkt": {"iq_A": round(iq, 1), "id_A": round(id_, 1),
                             "winkel_grad": float(args.winkel)},
           "bilder": bilder}
    text = "\n".join([f"{len(bilder)} Feldbild(er) in {ziel}",
                      f"Betriebspunkt: i_q={iq:.0f} A, i_d={id_:.0f} A, "
                      f"Rotorwinkel {float(args.winkel):.0f}°"]
                     + [f"  {b['ansicht']:8s} {b['datei']}"
                        + (f"   ({b['hinweis']})" if b.get("hinweis") else "")
                        for b in bilder])
    _ablegen(args, "feldbild", text, daten=aus, pid=os.path.basename(pdir))
    if getattr(args, "json", False):
        return emit(aus, args)
    print(f"ERGEBNIS: {len(bilder)} Bild(er) in {ziel}")
    for b in bilder:
        print(f"  {b['ansicht']:8s} {b['datei']}"
              + (f"   ({b['hinweis']})" if b.get("hinweis") else ""))
    return 0


def cmd_welle(args) -> int:
    """Vollwelle oder Hohlwelle -- am Feld entschieden, nicht am Gefuehl.

    Eine Bohrung spart Masse und Traegheit und nimmt Kuehlmittel oder eine
    Steckverzahnung auf; sie ist erst dann falsch, wenn durch die Welle Fluss
    laeuft. Genau das wird hier gemessen: ein FDM-Lauf, dann das radiale Profil
    von |B| im Rotor, und daraus der groesste Radius, unter dem nirgends Fluss
    steht.

    Exit: 0 = Hohlwelle moeglich, 1 = Vollwelle noetig.
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    geom = payload.get("geom") or {}
    if not geom:
        return _die("Keine Geometrie im Payload — welle braucht geom.", EXIT_USAGE)

    import ema_welle
    # Unter Last, wenn gewuenscht: der Ankerfluss verschiebt das Bild im Joch,
    # und genau dort entscheidet sich, ob noch etwas in die Welle laeuft.
    iq = float(getattr(args, "iq", 0.0) or 0.0)
    id_ = float(getattr(args, "id_", 0.0) or 0.0)
    if getattr(args, "last", False) and abs(iq) + abs(id_) < 0.1:
        import ema_analysis as A
        rpm = float(payload.get("rpm_to") or payload.get("rpm_from") or 5000.0)
        iq, id_ = A.estimate_dq_currents(geom, rpm, float(payload.get("load_nm") or 0.0),
                                         b_gap_t=A._analytical_Bgap(geom))
        print(f"  Betriebspunkt: {rpm:.0f} 1/min -> i_q={iq:.0f} A, i_d={id_:.0f} A")

    b = ema_welle.pruefen(geom, N=int(args.n), iq=iq, id_=id_,
                          schwelle=float(args.schwelle))
    if not b.get("ok"):
        return _die(b.get("grund", "kein Befund"), EXIT_USAGE)
    text = ema_welle.als_text(b)
    if getattr(args, "json", False):
        emit(b, args)
    else:
        print(text)
    _ablegen(args, "welle", text, daten=b,
             ok=(b["empfehlung"] == "hohlwelle"))
    return EXIT_OK if b["empfehlung"] == "hohlwelle" else 1


def cmd_axial(args) -> int:
    """Die Axialflussmaschine rechnen -- Stufe 1 analytisch, Stufe 2 im Feld.

    **Warum es dieses Verb gibt.** ``ema_axial`` (Stufe 1) und
    ``ema_axial_fdm`` (Stufe 2) standen seit ihrer Entstehung ohne einen
    einzigen Aufrufer ausserhalb ihrer eigenen Tests da: keine Route, kein
    Verb, kein Knopf. Gerechnet und unerreichbar ist dasselbe wie nicht
    gerechnet -- derselbe Befund wie bei den Agentenlaeufen vor
    ``/agent/laeufe`` und bei den Parameterstudien vor ihrer Ablage.

    **Woher B_gap kommt, ist die eine Entscheidung hier.** Stufe 1 rechnet es
    NICHT; sie bekommt es. ``--stufe analytisch`` nimmt die Arbeitsgerade
    (``ema_axial_fdm.eichung_magnet``), ``--stufe feld`` misst es im
    abgewickelten Mehrschnitt und reicht den MESSWERT an Stufe 1 weiter. Der
    Unterschied der beiden ist selbst eine Auskunft und wird deshalb genannt,
    statt dass eine der beiden Zahlen stillschweigend gewinnt.

    Exit: 0 = gerechnet, 1 = eine Grenze gerissen, 2 = Bedienfehler.
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    geom = payload.get("geom") or {}
    if not geom:
        return _die("Keine Geometrie im Payload — axial braucht geom.", EXIT_USAGE)

    try:
        import ema_fluss, ema_axial, ema_axial_fdm
    except ImportError as e:                       # fehlendes Modul ist kein Befund
        return _oertlicher_fehlschlag(e, "Axialfluss")

    # Das Tor zuerst -- und zwar dasselbe, das auch der Lauf fuehrt. Ein
    # radialer Payload hier durchzulassen hiesse, Ringraumzahlen aus
    # Zylindermassen zu rechnen; die saehen plausibel aus.
    if str(geom.get("fluxPath", "radial")) != "axial":
        return _die("Dieser Payload ist RADIAL (fluxPath = radial). Setze "
                    "--set fluxPath=axial, oder nimm einen Payload aus einem "
                    "Projekt, das ueber den Reiter ⊙ Axialfluss angelegt "
                    "wurde.", EXIT_USAGE)
    try:
        ema_fluss.pruefe_flussweg(geom, "analytisch")
    except Exception as e:                          # noqa: BLE001
        return _die(str(e), EXIT_USAGE)

    stufe = getattr(args, "stufe", "beides")
    axial_mm = float(geom.get("axialZahnLaengeMm")
                     or payload.get("axial_len") or 25.0)
    zeilen = [ema_fluss.uebersicht(geom, axial_mm), ""]
    daten = {"flaechen": ema_fluss.flaechen(geom, axial_mm)}

    b_gap = None
    if stufe in ("feld", "beides"):
        rpm = float(payload.get("rpm_to") or payload.get("rpm_from") or 1000.0)
        last = float(payload.get("load_nm") or 0.0)
        try:
            f = ema_axial_fdm.felder(geom, k_schnitte=int(args.schnitte),
                                     N=int(args.n), rpm=rpm, last_nm=last)
        except Exception as e:                      # noqa: BLE001
            return _oertlicher_fehlschlag(e, "Axialfluss-Feldstufe")
        b_gap = f["B_gap_grundwelle_mittel_T"]
        daten["feld"] = f
        # Nicht `ema_axial_fdm.uebersicht` rufen: die rechnete `felder` ein
        # ZWEITES Mal, und zwei Laeufe derselben Stufe koennen auseinanderliegen.
        zeilen.append(
                      f"Feldstufe: {f['k_schnitte']} abgewickelte Schnitte, N = {f['N']}\n"
                      f"  B_gap Grundwelle ueber r  "
                      + "  ".join(f"{b:.4f}" for b in f["B_gap_ueber_r_T"]) + " T\n"
                      f"  Mittel (r-gewichtet)      {b_gap:.4f} T\n"
                      f"  psi {f['psi_Wb']:.6f} Wb   Kt {f['Kt_Nm_per_A']:.4f} Nm/A   "
                      f"T_maxwell {f['T_maxwell_Nm']:.2f} Nm")
        for g in f.get("grenzen", []):
            zeilen.append(f"  ℹ {g}")
        zeilen.append("")

    analytisch = ema_axial_fdm_eichung(geom)
    if b_gap is None:
        b_gap = analytisch
        zeilen.append(f"B_gap = {b_gap:.4f} T aus der Arbeitsgeraden "
                      f"(nicht gemessen — mit --stufe feld wird es gemessen)")
    else:
        # **Verglichen werden muss GLEICHES mit GLEICHEM**, und bis zum
        # 07.10.2026 tat diese Zeile das nicht: `b_gap` ist die GRUNDWELLE des
        # gemessenen Spaltverlaufs, `eichung_magnet` ist der flussgewichtete
        # MITTELWERT der Arbeitsgeraden. Die beiden liegen schon bei idealer
        # Rechteckwelle um 1,46 auseinander, und die Zeile meldete daraus
        # +33,2 % — eine Zahl, die nichts bedeutet. Verglichen wird jetzt gegen
        # `eichung_magnet_grundwelle`; dann sind die -8 % der gemessene
        # Nutungsverlust und damit eine Aussage ueber die Maschine.
        _h1 = ema_axial_fdm_grundwelle(geom)
        abw = (b_gap / _h1 - 1.0) * 100.0 if _h1 else 0.0
        zeilen.append(f"B_gap Grundwelle gemessen {b_gap:.4f} T gegen die "
                      f"analytische Grundwelle {_h1:.4f} T  ({abw:+.1f} %)")
        zeilen.append(f"  (die Arbeitsgerade traegt drei Werte: Mittel "
                      f"{analytisch:.4f} \u00b7 Spitze "
                      f"{ema_axial_fdm_spitze(geom):.4f} \u00b7 Grundwelle "
                      f"{_h1:.4f} T — verwechselt kostet das 46 %)")
        # Dieser Hinweis sagte bis zum 06.10.2026, die Abweichung sei
        # "ueberwiegend das GITTER, nicht die Physik". Das war falsch -- sie kam
        # aus der Eichung (s. BEFUNDE.md), und seit deren Berichtigung
        # konvergiert die Stufe ueber N auf 0,1 %. Was uebrig bleibt, ist die
        # NUTUNG, und das ist eine Aussage ueber die Maschine: `eichung_magnet`
        # traegt den Carterfaktor als angenommene 1,15, der Loeser misst an
        # derselben Scheibe 1,096 und sieht zusaetzlich die Streuung, die eine
        # Permeanzformel nicht kennt.
        if abs(abw) > 3.0:
            zeilen.append("  ⓘ Diese Abweichung ist ueberwiegend die NUTUNG: "
                          "der Loeser sieht den offenen Nutschlitz, die "
                          "Arbeitsgerade kennt ihn nur als angenommenen "
                          "Carterfaktor KC = 1,15. Nachmessen mit "
                          "`ema_axial_fdm.carter`; die Stufe selbst "
                          "konvergiert ueber N auf 0,1 %.")
    zeilen.append("")
    zeilen.append(ema_axial.uebersicht(geom, b_gap,
                                       rpm=float(payload.get("rpm_to") or 0.0)))
    daten["b_gap_t"] = b_gap
    daten["b_gap_analytisch_t"] = analytisch

    if getattr(args, "bilder", False):
        kennung = getattr(args, "projekt", "") or getattr(args, "_pid", "") or ""
        ordner = _projekt_pfad(kennung) if kennung else ""
        if not ordner:
            print("  (kein Projekt gebunden — ohne --projekt keine Bilder)")
        else:
            import os as _os
            ziel = _os.path.join(ordner, "charts")
            _os.makedirs(ziel, exist_ok=True)
            try:
                bl = ema_axial_fdm.bilder(geom, ziel, k_schnitte=int(args.schnitte),
                                          N=int(args.n))
                zeilen.append("")
                zeilen.append(f"Bilder nach {ziel}: "
                              + ", ".join(_os.path.basename(x) for x in (bl or [])))
            except Exception as e:                  # noqa: BLE001
                zeilen.append(f"  ⚠ Bilder nicht geschrieben: {type(e).__name__}: {e}")

    if int(getattr(args, "frames", 0) or 0) > 1:
        kennung = getattr(args, "projekt", "") or getattr(args, "_pid", "") or ""
        ordner = _projekt_pfad(kennung) if kennung else ""
        if not ordner:
            print("  (kein Projekt gebunden — ohne --projekt keine Frames)")
        else:
            import os as _os
            ziel = _os.path.join(ordner, "frames_axial")
            try:
                fr = ema_axial_fdm.frames(
                    geom, ziel, n_frames=int(args.frames), N=int(args.n),
                    rpm=float(payload.get("rpm_to") or 1000.0),
                    last_nm=float(payload.get("load_nm") or 0.0),
                    melde=lambda i, n: print(f"\r  Frame {i}/{n}", end="", flush=True))
                print()
                zeilen.append("")
                zeilen.append(f"Frames: {fr['n']} Bilder ueber "
                              f"{fr['periode_grad']:.1f}\u00b0 mech (eine el. "
                              f"Periode) nach {ziel}"
                              + (f", Video {_os.path.basename(fr['video'])}"
                                 if fr["video"] else " (kein ffmpeg — kein Video)"))
            except Exception as e:                  # noqa: BLE001
                zeilen.append(f"  ⚠ Frames nicht geschrieben: {type(e).__name__}: {e}")

    if getattr(args, "sektor", False):
        # **Stufe 3.** Der eine Weg, auf dem sich die Mehrschnitt-Naeherung
        # nachmessen laesst statt sie zu glauben: derselbe Leerlauf, dasselbe
        # lineare Eisen, aber eine echte 3-D-Loesung mit Raendern bei Ri und Ro.
        kennung = getattr(args, "projekt", "") or getattr(args, "_pid", "") or ""
        ordner = _projekt_pfad(kennung) if kennung else ""
        import os as _os, tempfile as _tf
        ziel = _os.path.join(ordner, "axial_sektor") if ordner \
            else _tf.mkdtemp(prefix="axsektor_")
        try:
            import ema_axial_em3d as AE
        except ImportError as e:
            return _oertlicher_fehlschlag(e, "Axialfluss-Sektor")
        try:
            v = AE.vergleich(geom, ziel, k_schnitte=int(args.schnitte),
                             N=int(args.n), lc_mm=float(args.lc),
                             lc_spalt_mm=float(args.lc_spalt),
                             melde=lambda st, _p: print(f"  · {st}", flush=True))
        except Exception as e:                      # noqa: BLE001
            return _oertlicher_fehlschlag(e, "Axialfluss-Sektor")
        zeilen.append("")
        if not v.get("ok"):
            zeilen.append(f"Sektor (Stufe 3): {v.get('grund')}")
        else:
            n = v["drei"]["netz"]
            zeilen.append(f"Sektor (Stufe 3, Elmer): {n['knoten']} Knoten, "
                          f"{n['tets']} Tets, ein Pol "
                          f"({math.degrees(n['alpha']):.1f} Grad, anti-periodisch)")
            zeilen.append("  r [mm]   " + "  ".join(
                f"{r:7.1f}" for r in v["r_mm"][::4]))
            zeilen.append("  3-D  [T] " + "  ".join(
                f"{b:7.4f}" for b in v["B_3d_T"][::4]))
            zeilen.append("  Schnitt  " + "  ".join(
                f"{b:7.4f}" for b in v["B_2d_T"][::4]))
            if v.get("abw_mittel_pct") is not None:
                zeilen.append(f"  Abweichung Mehrschnitt gegen 3-D: "
                              f"{v['abw_mittel_pct']:+.1f} % im Mittel, "
                              f"{v['abw_max_pct']:.1f} % groesste")
            if v.get("rand_innen") is not None:
                zeilen.append(
                    f"  RANDABFALL (das, was der Mehrschnitt nicht kann): "
                    f"innen {v['rand_innen'] * 100:.0f} %, aussen "
                    f"{v['rand_aussen'] * 100:.0f} % der Spaltmitte")
            for gz in v.get("grenzen", []):
                zeilen.append(f"  ℹ {gz}")
            daten["sektor"] = {k: x for k, x in v.items() if k != "drei"}
            daten["sektor"]["ordner"] = ziel

    text = "\n".join(zeilen)
    if getattr(args, "json", False):
        emit(daten, args)
    else:
        print(text)
    _ablegen(args, "axial", text, daten=daten, ok=True)
    return EXIT_OK


def ema_axial_fdm_eichung(geom: dict) -> float:
    """Der MITTELWERT der Arbeitsgeraden (`Br*perm*alpha`) -- flussgewichtet.

    Die Arbeitsgerade traegt drei verschiedene Werte, und sie zu verwechseln
    kostete am 06.10.2026 45 % (s. ``BEFUNDE.md``). Deshalb hat jeder seinen
    eigenen Zugriff, statt dass der Aufrufer raten muss, welchen er bekommt.
    """
    import ema_axial_fdm
    return float(ema_axial_fdm.eichung_magnet(geom))


def ema_axial_fdm_spitze(geom: dict) -> float:
    """Die SPITZE der Arbeitsgeraden (`Br*perm`) -- der Flachdachwert."""
    import ema_axial_fdm
    return float(ema_axial_fdm.eichung_magnet_spitze(geom))


def ema_axial_fdm_grundwelle(geom: dict) -> float:
    """Die GRUNDWELLE der Arbeitsgeraden -- der Partner jeder gemessenen."""
    import ema_axial_fdm
    return float(ema_axial_fdm.eichung_magnet_grundwelle(geom))


def cmd_leistung(args) -> int:
    """Wieviel Leistung gibt diese Geometrie her -- und WAS begrenzt sie?

    Die umgekehrte Frage zu der, die die Pipeline beantwortet. Dort wird eine
    Last vorgegeben und gerechnet, was herauskommt; ``sicherheit`` sagt hinterher,
    ob das zulaessig war. Hier wird die Last GESUCHT: je Drehzahl das groesste
    Moment, bei dem keine Grenze ueber 100 % geht, und dazu die Ausnutzung jeder
    einzelnen Grenze -- eine bei 40 % ist verschenktes Material.

    Gerechnet wird auf dem schnellen Bewerter (kein FreeCAD, keine FEM), gemessen
    rund zwei Sekunden fuer eine ganze Kennlinie. Was dieser Pfad NICHT sieht --
    allen voran die Saettigung -- steht unter jeder Ausgabe.

    Exit: 0 = es gibt einen zulaessigen Betriebspunkt, 1 = keiner.
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    if not (payload.get("geom") or {}):
        return _die("Keine Geometrie im Payload — leistung braucht geom.", EXIT_USAGE)

    import ema_leistung
    rpms = None
    if getattr(args, "rpm", None):
        rpms = [float(x) for x in args.rpm]
    erg = ema_leistung.kennlinie(payload, rpms=rpms, N=int(args.n),
                                 melde=(None if getattr(args, "json", False)
                                        else lambda m, p=None: print(f"  … {m}")))
    if erg.get("error"):
        return _die(str(erg["error"]), EXIT_USAGE)
    # Bilder auf Zuruf -- ohne Pipelinelauf. Sie landen in `<projekt>/charts`,
    # wo die rechte Spalte beider Agentenkoepfe sie ueber die Aenderungszeit
    # findet; ein eigener Meldeweg waere die naechste Abschrift.
    bilder = []
    if getattr(args, "bilder", False):
        # Dieselbe Aufloesung wie in `_ablegen` -- eine zweite Regel, welches
        # Projekt gemeint ist, waere die Stelle, an der Bild und Ablage in zwei
        # verschiedenen Ordnern landen.
        pid = (getattr(args, "projekt", "") or getattr(args, "_pid", "") or "")
        pdir = _projekt_pfad(pid) if pid else ""
        if not pdir:
            print("  ⚠ --bilder braucht ein Projekt (--from-project/--projekt)",
                  file=sys.stderr)
        else:
            try:
                import ema_analysis as _EA
                import ema_saettigung
                geom = payload["geom"]
                axial = float(payload.get("axial_len")
                              or geom.get("axialLen") or 80.0)
                b0 = _EA._analytical_Bgap(geom)
                rpm = float(erg.get("P_max_rpm") or payload.get("rpm_to") or 0.0)
                iq = id_ = 0.0
                best = next((q for q in erg.get("punkte", [])
                             if q["rpm"] == erg.get("P_max_rpm")), None)
                if rpm > 0 and best and best.get("T_Nm"):
                    iq, id_ = _EA.estimate_dq_currents(
                        geom, rpm, float(best["T_Nm"]), b_gap_t=b0,
                        rpm_base=float(payload.get("rpm_from") or rpm))
                ziel = os.path.join(pdir, "charts")
                bilder = ema_saettigung.bilder(
                    geom, axial, b0, ziel, rpm=rpm, i_q=iq, i_d=id_,
                    blech=payload.get("stator_lam") or "m270_35a")
            except Exception as exc:                             # noqa: BLE001
                print(f"  ⚠ Bilder: {type(exc).__name__}: {exc}", file=sys.stderr)

    text = ema_leistung.als_text(erg)
    if bilder:
        text += ("\n\nBilder:\n  "
                 + "\n  ".join(os.path.basename(b) for b in bilder)
                 + f"\n  (in {pid}/charts — die rechte Spalte der Agentenseiten "
                   f"findet sie von selbst)")
    if getattr(args, "json", False):
        emit({**erg, "bilder": [os.path.basename(b) for b in bilder]}, args)
    else:
        print(text)
    ok = bool(erg.get("P_max_kW"))
    _ablegen(args, "leistung", text, daten=erg, ok=ok)
    return EXIT_OK if ok else 1


def cmd_ausreizen(args) -> int:
    """Die Auslegung ins Gleichgewicht bringen -- alle Grenzen ausreizen.

    Gleichgewicht ist kein Ziel, sondern ein Symptom: wer schlicht die Leistung
    maximiert, laesst jede nicht bindende Grenze liegen, wo sie ist. Maximiert
    man die LEISTUNGSDICHTE, wird aus einer brachliegenden Grenze entfernbares
    Material -- und das Gleichgewicht stellt sich von selbst ein.

    Gesucht wird deterministisch (Musterschritt, kein Sprachmodell): derselbe
    Payload ergibt denselben Entwurf, und welcher Griff welchen Gewinn gebracht
    hat, steht im Protokoll.

    Exit: 0 = ein besserer Entwurf gefunden, 1 = keiner (der Ausgangsentwurf
    bleibt der beste, oder er hat gar keinen zulaessigen Betriebspunkt).
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    if not (payload.get("geom") or {}):
        return _die("Keine Geometrie im Payload — ausreizen braucht geom.",
                    EXIT_USAGE)

    import ema_ausreizen
    frei = None
    if getattr(args, "frei", None):
        frei = [f.strip() for teil in args.frei for f in teil.split(",")
                if f.strip()]
    rpms = [float(x) for x in args.rpm] if getattr(args, "rpm", None) else None
    still = getattr(args, "json", False)
    melde = None if still else (lambda m, p=None: print(f"  … {m}"))
    try:
        erg = ema_ausreizen.ausreizen(payload, ziel=args.ziel, frei=frei,
                                      budget=int(args.budget), rpms=rpms,
                                      N=int(args.n), melde=melde)
    except ValueError as exc:
        return _die(str(exc), EXIT_USAGE)
    if erg.get("error"):
        return _die(str(erg["error"]), EXIT_USAGE)

    brach = None
    if not getattr(args, "ohne_empfindlichkeit", False):
        brach = ema_ausreizen.brachliegend(
            payload, erg["params"], erg["best"]["ausnutzung"], frei=frei,
            ziel=args.ziel, rpms=rpms, N=int(args.n), melde=melde)
    text = ema_ausreizen.als_text(erg, brach)
    if still:
        emit({**erg, "brachliegend": brach}, args)
    else:
        print(text)
    besser = erg["best"]["ziel"] > erg["start"]["ziel"] * (1 + 1e-6)
    _ablegen(args, "ausreizen", text,
             daten={"ziel": erg["ziel"], "params": erg["params"],
                    "start": {k: erg["start"].get(k)
                              for k in ("ziel", "P_kW", "masse_kg", "bindend")},
                    "best": {k: erg["best"].get(k)
                             for k in ("ziel", "P_kW", "masse_kg", "bindend",
                                       "rpm", "ausnutzung")},
                    "protokoll": erg["protokoll"],
                    "brachliegend": brach},
             ok=besser)
    return EXIT_OK if besser else 1


def cmd_umrichter(args) -> int:
    """Mehrere Leistungselektroniken: was jedes Modul liefern muss, ob die
    Wicklung sich teilen laesst, und was bei einem Ausfall bleibt.

    Aufteilen macht die Maschine NICHT staerker -- die Amperewindungen liegen
    durch Nut, Stromdichte und Kuehlung fest. Was man kauft, sind kleinere
    Halbleiter (1/k der Scheinleistung je Modul) und der n-1-Betrieb.

    Exit: 0 = Wicklung teilbar, 1 = nicht teilbar (mit Begruendung).
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    geom = payload.get("geom") or {}
    if not geom:
        return _die("Keine Geometrie im Payload — umrichter braucht geom.",
                    EXIT_USAGE)
    if getattr(args, "anzahl", None):
        geom["inverterAnzahl"] = int(args.anzahl)
    if getattr(args, "topologie", None):
        geom["inverterTopologie"] = args.topologie

    import ema_umrichter
    rpm = float(payload.get("rpm_to") or payload.get("rpm_from") or 0.0)
    z = ema_umrichter.zerlegung(geom, rpm)

    # Der Ausfall braucht die Huellkurve, also einen Feldlauf. Nur wenn es mehr
    # als ein Modul gibt -- bei k = 1 ist ein Ausfall der Totalausfall, und eine
    # Kurve darueber waere eine Behauptung ueber nichts.
    aus = None
    if z["k"] > 1 and not getattr(args, "ohne_ausfall", False):
        try:
            import ema_analysis as _EA
            import ema_thermal as _TH
            axial = float(payload.get("axial_len") or geom.get("axialLen") or 80.0)
            em = _EA.run_em_analysis(geom, N=int(args.n), rotor_angle=0.0,
                                     axial_mm=axial)
            adv = _EA.compute_advanced_em(
                geom, em["performance"], axial,
                float(payload.get("rpm_from") or rpm), rpm,
                float(payload.get("load_nm") or 0.0))
            aus = ema_umrichter.ausfall(
                geom, adv, rpm,
                _TH.rated_torque(geom, axial, payload.get("cooling", "water")))
        except Exception as exc:                                 # noqa: BLE001
            print(f"  ⚠ n-1 nicht gerechnet: {type(exc).__name__}: {exc}",
                  file=sys.stderr)

    bilder = []
    if getattr(args, "bilder", False):
        pid = (getattr(args, "projekt", "") or getattr(args, "_pid", "") or "")
        pdir = _projekt_pfad(pid) if pid else ""
        if not pdir:
            print("  ⚠ --bilder braucht ein Projekt (--from-project/--projekt)",
                  file=sys.stderr)
        else:
            try:
                bilder = ema_umrichter.bilder(
                    geom, os.path.join(pdir, "charts"), aus)
            except Exception as exc:                             # noqa: BLE001
                print(f"  ⚠ Bilder: {type(exc).__name__}: {exc}", file=sys.stderr)

    text = ema_umrichter.als_text(z, aus)
    if bilder:
        text += "\n\nBilder:\n  " + "\n  ".join(
            os.path.basename(b) for b in bilder)
    if getattr(args, "json", False):
        emit({**z, "ausfall": (aus or {}),
              "bilder": [os.path.basename(b) for b in bilder]}, args)
    else:
        print(text)
    ok = bool(z["wickelbar"]["ok"])
    _ablegen(args, "umrichter", text,
             daten={k: v for k, v in z.items() if k != "wickelbar"} |
                   {"wickelbar": z["wickelbar"],
                    "ausfall": {k: v for k, v in (aus or {}).items()
                                if k not in ("voll", "rest")}},
             ok=ok)
    return EXIT_OK if ok else 1


def cmd_entscheide(args) -> int:
    """Zwischen gerechneten Projekten entscheiden -- Tore, ein Ziel, ein Abstand.

    Kein Sprachmodell im Weg (``ema_entscheidung``). Exit: 0 = klarer Sieger,
    1 = kein Entwurf besteht, 3 = kein klarer Sieger (Abstand unter der Schwelle)."""
    import ema_entscheidung as EE
    ordner = []
    for k in args.projekte:
        pid = _newest_project() if k == "last" else k
        ordner.append(pid if os.path.isabs(pid) else os.path.join(os.path.expanduser("~/cae_projekte"), pid))
    try:
        e = EE.entscheide(ordner, args.ziel, mit_magnetschluss=not args.ohne_magnetschluss)
    except ValueError as ex:
        return _die(str(ex), EXIT_USAGE)
    emit(e, args)
    text = EE.als_text(e)
    print("ERGEBNIS:")
    print(text)
    _ablegen(args, "entscheide", text, daten=e, ok=e["gewinner"] is not None)
    if e["gewinner"] is None:
        return 1
    return 0 if e["klar"] else 3


def cmd_magnetschluss(args) -> int:
    """Magnetischer Kurzschluss im Laeufer: Zahl aus der Flussbilanz, Bild als Gegenlese.

    Die ZAHL entscheidet (``ema_magnetschluss.messen``); das Sehmodell liest das
    eigens gezeichnete Bild nur gegen und kann sie nie ersetzen. Exit: 0 = ok oder
    auffaellig, 1 = Kurzschluss, 2 = nicht messbar (keine Magnete im Raster)."""
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    geom = payload.get("geom") or {}
    if not geom:
        return _die("Keine Geometrie im Payload — magnetschluss braucht geom.", EXIT_USAGE)

    import ema_magnetschluss as MS
    ziel = getattr(args, "bild_dir", None) or os.path.join(
        os.path.expanduser("~/cae_projekte"), "_magnetschluss")
    os.makedirs(ziel, exist_ok=True)
    m = MS.urteil(geom, ziel_dir=ziel, mit_bild=not getattr(args, "ohne_bild", False),
                  N=getattr(args, "n", 300) or 300)
    emit(m, args)
    if not m.get("ok"):
        text = f"Magnetschluss: NICHT messbar — {m.get('grund')}"
        print("ERGEBNIS:\n" + text)
        _ablegen(args, "magnetschluss", text, daten=m, ok=True)
        return 2
    zeilen = [f"Magnetschluss: {m['stufe'].upper()} — {m['grund']}",
              f"  A_Magnet {m['A_magnet']} · A_Spalt {m['A_spalt']} · Streuanteil {m['streuanteil']:.1%} "
              f"(auffaellig ab {MS.STREU_AUFFAELLIG:.0%}, Kurzschluss ab {MS.STREU_KURZ:.0%})"]
    s = m.get("sehen")
    if s is not None:
        if s.get("ok"):
            zeilen.append(f"  Gegenlese ({s['modell']}): rot {s['anteil_rot']:.0%}, "
                          f"\"{s['urteil']}\"" + ("  ← WEICHT AB, die Messung gilt" if m.get("uneins") else ""))
        else:
            zeilen.append(f"  Gegenlese NICHT moeglich: {s.get('grund')}")
    zeilen.append("  Die Schwellen sind an drei Beispielgeometrien geeicht, nicht an einer gebauten Maschine.")
    text = "\n".join(zeilen)
    print("ERGEBNIS:")
    print(text)
    _ablegen(args, "magnetschluss", text, daten=m, ok=m["stufe"] != "kurzschluss")
    return 1 if m["stufe"] == "kurzschluss" else 0


def cmd_auslegen(args) -> int:
    """Phase 1 der Auslegung ohne Sprachmodell (``ema_auslegen``): Tore vorab mit
    Heilung, Magnetschluss/-suche nur an Magnetparametern, EIN Entwurfslauf,
    ``entscheide``. Haelt an, sobald eine Auslegungsentscheidung faellig ist.

    Exit: 0 = gerechnet und bestanden (oder mit --ohne-lauf vorbereitet),
    1 = begruendet angehalten, 2 = Bedienfehler."""
    payload, rc = _payload_fuer_lauf(args)
    if payload is None:
        return rc
    import ema_auslegen as AU
    basis = getattr(args, "_pid", "") or ""

    def _lauf(p):
        p = dict(p)
        p["project_name"] = ("ausgelegt_" + basis)[:60] if basis else "ausgelegt"
        p.pop("project_id", None)              # nie das Ausgangsprojekt ueberschreiben
        code, body = request("POST", "/analyse", p, url=args.url)
        if code >= 400:
            return None, f"/analyse antwortet {code}: {(body or {}).get('error', body)}"
        if _wait(args, status_path="/status") != EXIT_OK:
            return None, "Lauf mit Fehler beendet (s. Protokoll oben)"
        _c, st = request("GET", "/status", url=args.url)
        pid = (st or {}).get("project_id")
        if not pid:
            return None, "/status nennt kein Projekt"
        return os.path.join(PROJECTS_ROOT, pid), ""

    try:
        e = AU.auslegen(payload, ziel=args.ziel, guete=args.guete,
                        lauf=None if args.ohne_lauf else _lauf,
                        suche_kw={"messen": args.messen, "prozesse": args.prozesse},
                        log=lambda t: print(t, flush=True))
    except ValueError as ex:
        return _die(str(ex), EXIT_USAGE)
    text = AU.als_text(e)
    if getattr(args, "json", False):
        emit({k: v for k, v in e.items() if k != "payload"}, args)
    print("ERGEBNIS:")
    print(text)
    daten = {k: v for k, v in e.items() if k != "payload"}
    _ablegen(args, "auslegen", text, daten=daten, ok=e["ok"] is not False)
    if e.get("projekt"):
        _ablegen(args, "auslegen", text, daten=daten, ok=e["ok"] is not False, pid=e["projekt"])
    if basis and not getattr(args, "ohne_ablage", False):
        pdir = _projekt_pfad(basis)
        if pdir:
            import ema_auftrag
            ergebnis = ("bestanden in " + e["projekt"]) if e["ok"] else \
                       ("vorbereitet" if e["ok"] is None else f"angehalten bei {e['angehalten_bei']}")
            ema_auftrag.ergaenzen(pdir, "entscheidungen",
                                  f"auslegen (Ziel {e['ziel']}): {ergebnis}. "
                                  + "; ".join(s["text"] for s in e["schritte"] if s["ok"] is not None)[:1500],
                                  quelle="auslegen")
    return EXIT_OK if e["ok"] is not False else 1


def cmd_erfahrung(args) -> int:
    """Erfahrungsdatenbank abfragen (``ema_erfahrung``): Symptom -> Hebel, an DIESER
    Geometrie nachgerechnet und gegeneinander gewichtet. Kein Tor: Exit 0, auch
    wenn eine Erfahrung anschlaegt; 2 nur bei Bedienfehlern."""
    import ema_erfahrung as E
    if args.was == "liste":
        for eid, e in E.ERFAHRUNGEN.items():
            print(f"{eid}  [{', '.join(e['gilt_fuer'])}]  {e['symptom']}")
            print("    Hebel: " + ", ".join(h["id"] for h in e["hebel"]))
            z = E.zaehler(eid)
            if z:
                print("    bisher: " + "; ".join(f"{h} hilft {c['hilft']}/Konflikt {c['konflikt']}/reicht nicht {c['reicht_nicht']}"
                                              for h, c in z.items()))
            print(f"    Beleg: {e['beleg_start']}")
        return EXIT_OK
    payload, rc = _payload_fuer_lauf(args)
    if payload is None:
        return rc
    fest = [f for f in (args.fest or "").split(",") if f.strip()]
    try:
        r = E.ohne_intern(E.pruefe(payload, fest=fest, merken=args.merken, quelle="cae_cli erfahrung"))
    except ValueError as ex:
        return _die(str(ex), EXIT_USAGE)
    if getattr(args, "json", False):
        emit(r, args)
    text = E.als_text(r)
    print("ERGEBNIS:")
    print(text)
    _ablegen(args, "erfahrung", text, daten=r, ok=True)
    return EXIT_OK


def cmd_lernprogramm(args) -> int:
    """Lernprogramm (``ema_lernprogramm``): nach Zeitplan oder Anzahl PSM-Entwuerfe
    ziehen (Trainingsplan Bauform x Polpaare reihum), jede Erfahrung mit allen Hebeln
    und allen Hebelpaaren pruefen, Bericht nach ``~/cae_projekte/_lernen/lernlaeufe/<marke>/``.
    ``--zeit 60`` lernt hoechstens 45 min und haelt 15 fuer die Auswertung frei; stabile
    Gewichte beenden frueher. Qwen kommentiert jede Runde und deutet den Bericht in der
    Restzeit (``deutung_qwen.md``), ``--ohne-qwen`` laesst das weg."""
    import ema_lernprogramm as LP
    v = LP.naechster_vorschlag()
    if args.bereich is None:
        # „Was soll ich heute lernen?" -- gefragt nur am Terminal; ein Agent (ohne TTY)
        # bekommt den gespeicherten Vorschlag, sonst „bauformen".
        vorgabe = (v or {}).get("bereich", "bauformen")
        if sys.stdin.isatty():
            print("Was soll ich heute lernen?")
            for k, txt in LP.BEREICHE.items():
                print(f"  {k:12s} {txt}" + ("   <- Vorschlag" if k == vorgabe else ""))
            if v:
                for g in v["gruende"]:
                    print(f"     · {g}")
            antwort = input(f"Bereich [{vorgabe}]: ").strip() or vorgabe
            if antwort not in LP.BEREICHE:
                print(f"unbekannt: {antwort}")
                return EXIT_USAGE
            args.bereich = antwort
            if args.zeit is None and args.n is None and args.bereich != "bericht":
                z = input(f"Dauer in Minuten [{(v or {}).get('minuten', 60):g}]: ").strip()
                args.zeit = float(z) if z else float((v or {}).get("minuten", 60))
        else:
            args.bereich = vorgabe
    if args.zeit is None and args.n is None:
        args.n = LP.MIN_ENTWUERFE
    r = LP.lauf(minuten=args.zeit, auswertung_anteil=args.auswertung / 100.0, n=args.n,
                seed=args.seed, preisprobe=not args.ohne_preisprobe,
                kombinieren=not args.ohne_kombinationen, deuten_mit_qwen=not args.ohne_qwen,
                bereich=args.bereich, log=lambda t: print(t, flush=True))
    if getattr(args, "json", False):
        emit(r, args)
    print("ERGEBNIS:")
    print(r["text"] if r.get("bereich") == "bericht" else LP.als_text(r))
    print(f"\nabgelegt: {r['ordner']}/bericht.md")
    if r.get("vorschlag"):
        print(f"Naechstes Training: {r['vorschlag']['bereich']}, {r['vorschlag']['minuten']:g} min "
              f"(gespeichert in naechster_vorschlag.json)")
    if r.get("deutung"):
        print(f"Deutung durch qwen: {r['ordner']}/deutung_qwen.md")
    return EXIT_OK


def cmd_magnetsuche(args) -> int:
    """Magnetanordnung systematisch suchen statt von Hand probieren.

    Zieht Kandidaten aus Bereichen, filtert sie mit dem Layouttor (ms), misst die am weitesten
    auseinanderliegenden parallel (``ema_magnetschluss``) und ordnet nach Stufe, dann ``B_gap``.
    Exit: 0 = mindestens eine Anordnung mit Stufe ok, 1 = keine ok (beste steht trotzdem da),
    2 = kein gueltiges Layout im Bereich. Sagt NICHTS ueber Sicherheit, Leistung oder Kosten."""
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    geom = payload.get("geom") or {}
    if not geom:
        return _die("Keine Geometrie im Payload — magnetsuche braucht geom.", EXIT_USAGE)
    bereiche = {}
    for b in getattr(args, "bereich", None) or []:
        m = re.fullmatch(r"(\w+)=(-?[\d.]+):(-?[\d.]+)", b.strip())
        if not m:
            return _die(f"--bereich '{b}': erwartet KEY=VON:BIS (z. B. magWidth=20:40).", EXIT_USAGE)
        bereiche[m.group(1)] = (float(m.group(2)), float(m.group(3)))
    import ema_magnetsuche as MSU
    r = MSU.suche(geom, bereiche or None, kandidaten=args.kandidaten, messen=args.messen, wellen=args.wellen,
                  seed=args.seed, prozesse=args.prozesse, n=args.n, nur_planen=args.nur_planen,
                  log=lambda t: print(t, flush=True))
    if getattr(args, "json", False):
        emit({k: v for k, v in r.items() if k != "ergebnisse"} | {"n_ergebnisse": len(r.get("ergebnisse", []))}, args)
    p = r["plan"]
    z = [f"Magnetsuche ({geom.get('magShape')}): {p['gezogen']} gezogen, {p['gueltig']} mit gueltigem Layout, "
         f"{p['abgelehnt_layout']} am Layouttor abgewiesen; geplant {p['messungen_geplant']} Messungen (~{p['geschaetzt_min']} min).",
         "  Bereiche: " + ", ".join(f"{k} {v[0]}…{v[1]}" for k, v in p["bereiche"].items())]
    if p.get("warnung"):
        z.append("  ⚠ " + p["warnung"])
    if not r["ok"]:
        z.append("  Kein gueltiges Layout in diesen Bereichen: Bereiche aendern oder Polzahl/Bauform wechseln.")
        text = "\n".join(z)
        print("ERGEBNIS:\n" + text)
        _ablegen(args, "magnetsuche", text, daten=p, ok=False)
        return 2
    if args.nur_planen:
        print("ERGEBNIS (nur Plan):\n" + "\n".join(z))
        return 0
    z.append(f"  {'Stufe':<12}{'Streu':>7}{'B_gap':>8}  Einstellung")
    for e in r["ergebnisse"][:12]:
        z.append(f"  {e['stufe']:<12}{(e['streu'] or 0):>7.0%}{(e['B_gap_T'] or 0):>8.3f}  "
                 + " ".join(f"--set {k}={v}" for k, v in e["set"].items()))
    if r.get("nicht_messbar"):
        z.append(f"  {len(r['nicht_messbar'])} Kandidat(en) nicht messbar.")
    b = r["beste"]
    ok = bool(b and b["stufe"] == "ok")
    z.append("  " + ("Beste (Stufe ok, hoechstes B_gap): " if ok else "KEINE Anordnung mit Stufe ok — beste verfuegbare: ")
             + (" ".join(f"--set {k}={v}" for k, v in b["set"].items()) if b else "—"))
    z.append("  Das ist nur Magnetschluss + Layout. Danach: run analyse, sicherheit, entscheide.")
    text = "\n".join(z)
    print("ERGEBNIS:\n" + text)
    _ablegen(args, "magnetsuche", text, daten={"plan": p, "beste": b and {k: v for k, v in b.items() if k != "geom"}}, ok=ok)
    return 0 if ok else 1


def cmd_rotor_check(args) -> int:
    """Die Stufe-0-Tore lokal ausfuehren — ohne CAD, ohne serverseitige Pipeline.

    Geprueft wird, was die Pipeline vor jedem Geometriebau prueft: die Grenzen
    (Luftspalt, Wickelkopf, Nuttiefe, Hairpin), das **Layout** (Taschen-
    kollision, Mindeststeg, Lage im Ring) und die **Fliehkraft** an der Bohrung
    bei n_max. Exit: 0 = alle drei bestanden, 1 = mindestens eines abgelehnt."""
    payload = _load_payload(args)

    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)

    geom = payload.get("geom") or {}
    if not geom:
        return _die("Keine Geometrie im Payload — rotor-check braucht geom.", EXIT_USAGE)

    from ema_rotorcheck import rotor_layout_check
    import ema_grenzen

    chk = rotor_layout_check(geom, min_web_mm=getattr(args, "web", None))

    # Die Grenzen, die IMMER gelten — dieselben, die die Pipeline vor jedem
    # Geometriebau prueft. Sie stehen hier, weil dies das Verb ist, mit dem man
    # eine Geometrie OHNE Lauf beurteilt: es waere widersinnig, dafuer erst
    # vierzig Sekunden FreeCAD zu starten.
    gr = ema_grenzen.pruefe(payload)

    zeilen = []
    zeilen.append("Grenzen (Luftspalt · Wickelkopf · Nuttiefe):")
    zeilen.append(ema_grenzen.als_text(gr))
    zeilen.append("")
    # **Die Scheibe wird hier weder angenommen noch abgelehnt.** Dieses Tor
    # sucht Magnettaschen in einem Querschnitt senkrecht zur Drehachse und
    # misst Stege gegen den Laeuferrand; ein Scheibenlaeufer hat beides nicht,
    # und `rotor_layout_check` sagt das auch (``flussweg == "axial"``, ein
    # ``fatal`` damit niemand es als gruenes Urteil liest).
    #
    # Nur machte dieses Verb daraus „Layout ABGELEHNT" **mit Exit 1** --
    # waehrend zehn Zeilen tiefer das Fliehkrafttor denselben Fall sauber als
    # ℹ meldet und sagt, was statt dessen rechnet. Eine Ausgabe, die in ihrer
    # oberen Haelfte eine Zeichnung verwirft, die sie in der unteren gar nicht
    # beurteilt, ist schlechter als keine; und ein Agent liest den Exit-Code.
    # Gemeldet am 16.10.2026 zusammen mit demselben Fehler im 3-D-Pfad.
    layout_ok = True
    if chk.get("flussweg") == "axial":
        layout_ok = None                       # nicht zustaendig, nicht beurteilt
        zeilen.append("Layout: NICHT zustaendig (Axialfluss)")
        zeilen += ["  \u2139 " + m for m in
                   (list(chk.get("fatal") or []) + list(chk.get("warnings") or []))]
        zeilen.append("  Geprueft wird die Scheibe mit `cae_cli.py axial` "
                      "(Bandage, Rueckenblech, Durchbiegung unter dem axialen "
                      "Anzug) \u2014 das ist keine Aussage ueber die Zeichnung.")
    elif chk["ok"]:
        zeilen.append("Layout OK — keine Kollision, Stege ueber Grenze, Taschen im Ring.")
    else:
        layout_ok = False
        zeilen.append("Layout ABGELEHNT:")
        zeilen += ["  ✗ " + m for m in chk["fatal"]]
        try:
            import ema_magnetheilung
            _h = ema_magnetheilung.heile(geom)
            zeilen.append("  → " + (("naechste gueltige Einstellung: " + " ".join(f"--set {x}" for x in _h["set"]))
                                    if _h["set"] else _h["hinweis"])
                          + ("  (nur Geometrie geprueft)" if _h["set"] else ""))
        except Exception:                                         # noqa: BLE001
            pass

    if getattr(args, "cad_feld", False):
        axial = float(getattr(args, "axial_mm", 0) or geom.get("axialLen")
                      or payload.get("axial_len") or 80.0)
        vgl = ema_grenzen.cad_gegen_feld(payload, axial)
        chk["cad_gegen_feld"] = vgl
        zeilen.append("")
        zeilen.append("Zeichnet das CAD dieselbe Maschine, die das Feld rechnet?")
        zeilen.append(ema_grenzen.cad_gegen_feld_text(vgl))

    # Die FLIEHKRAFT gehoert dazu, und sie fehlte. Die Pipeline fuehrt vor jedem
    # Geometriebau ZWEI harte Tore -- Layout und Fliehkraft --, dieses Verb nur
    # das erste. Gemessen am frischen Payload (Rotor 188,6 / Welle 60, 20.000
    # 1/min): `rotor-check` meldete "Layout OK" mit Exit 0, und derselbe Payload
    # wurde vom Lauf mit SF 0,87 und "Rotor fliesst sicher" abgewiesen -- fuer
    # JEDE Maschinenart gleich, die PSM eingeschlossen. Ein Verb, das es einem
    # ersparen soll, vierzig Sekunden FreeCAD zu starten, und dabei genau das
    # Tor auslaesst, an dem der Lauf scheitert, kehrt seinen Zweck um.
    #
    # Gerufen wird das Tor der Pipeline SELBST und keine zweite Fassung: dort
    # sitzen die Drehzahlregel (`target.n_max` vor `rpm_to`), der Werkstoff aus
    # LAMINATES, der Wortlaut und -- der eigentliche Gewinn -- die gerechneten
    # Entlastungswege, die `ema_rotorcheck.entlastung` gegen DASSELBE Tor
    # nachprueft, bevor es sie vorschlaegt.
    fliehkraft_ok = True
    try:
        import ema_pipeline as _PL
        _st = {"log": [], "progress": 0}
        try:
            _PL._gate_rotor_stress(payload, _st)
        except _PL.AuslegungReisst as e:
            fliehkraft_ok = False
            chk["fliehkraft"] = {"ok": False, "grund": str(e),
                                 "wege": getattr(e, "wege", []) or []}
        else:
            chk["fliehkraft"] = {"ok": True, "wege": []}
        # Das Protokoll des Tores wird UNVERAENDERT uebernommen -- es traegt die
        # Messung, den Tier-1/Tier-2-Vorbehalt und die Entlastungswege bereits.
        # Eingefuegt wird nur das Urteil, und zwar VOR den Vorschlaegen: erst
        # was nicht geht, dann was helfen wuerde.
        _log_z = ["  " + z for z in _st["log"]]
        if not fliehkraft_ok:
            _urteil = "  ✗ " + chk["fliehkraft"]["grund"]
            _i = next((i for i, z in enumerate(_log_z) if "Was helfen wuerde" in z),
                      len(_log_z))
            _log_z.insert(_i, _urteil)
        zeilen.append("")
        zeilen.append("Fliehkraft an der Bohrung:")
        zeilen += _log_z
    except Exception as e:                                   # noqa: BLE001
        # Ein fehlendes schweres Modul ist kein Befund ueber die Auslegung.
        chk["fliehkraft"] = {"ok": None, "grund": f"nicht geprueft: {e}"}
        zeilen.append("")
        zeilen.append(f"Fliehkraft: NICHT geprueft ({e}) — das ist keine Aussage "
                      f"ueber die Festigkeit.")

    # Und das Tor der BAUART. `rotor_layout_check` prueft Magnettaschen -- ein
    # Kaefig-, Schenkelpol- oder Ankerlaeufer hat keine, und seine enge Stelle
    # ist eine andere: der Steg ueber der Kaefignut, der Polfuss samt seiner
    # Fliehkraft, die Ankernut, der Kommutator. Die Pipeline fuehrt sie seit
    # jeher (`_gate_laeufer`), dieses Verb nicht -- also meldete es einer
    # fremderregten Maschine "Layout OK", waehrend der Lauf sie an der
    # Polbefestigung abwies. Derselbe Fehler wie beim Fliehkrafttor, und die
    # Abhilfe ist dieselbe: das Tor der Pipeline SELBST rufen, keine zweite
    # Fassung. `fatal=False`, weil das Urteil hier aus dem Protokoll kommt und
    # nicht aus einer Ausnahme.
    laeufer_ok = True
    try:
        import ema_pipeline as _PL2
        import ema_maschinenart as _MA2
        if _MA2.art_code(geom) != "pmsm":
            _st2 = {"log": [], "progress": 0}
            _PL2._gate_laeufer(payload, _st2, fatal=False)
            if _st2["log"]:
                # Geurteilt wird an "ABGELEHNT" und NICHT am Warnzeichen:
                # jede harte Pruefung des Tores schreibt ihr Urteil so hin,
                # waehrend ein ⚠ auch ein BEFUND sein kann, der nichts
                # verbietet (ein Kommutator laenger als das Blechpaket, eine
                # Stabteilung nahe der Nutteilung). Die beiden zu vermengen
                # hiesse, einen Hinweis wie ein Nein zu lesen — derselbe
                # Fehler, den `ema_eesm_cad`s Befunde schon einmal gemacht
                # haben.
                laeufer_ok = not any("ABGELEHNT" in z for z in _st2["log"])
                chk["laeufer"] = {"ok": laeufer_ok, "protokoll": _st2["log"]}
                zeilen.append("")
                zeilen.append(f"Laeufer ({_MA2.hole(_MA2.art_code(geom)).label}):")
                zeilen += ["  " + z for z in _st2["log"]]
    except Exception as e:                                   # noqa: BLE001
        chk["laeufer"] = {"ok": None, "grund": f"nicht geprueft: {e}"}
        zeilen.append("")
        zeilen.append(f"Laeufertor: NICHT geprueft ({e}) — das ist keine "
                      f"Aussage ueber die Bauart.")

    # ── Was die MAGNETE dem Steg zumuten ─────────────────────────────────────
    #
    # Das Fliehkrafttor darueber rechnet die Ringspannung eines GLATTEN
    # rotierenden Ringes und gibt ihr einen Kerbfaktor fuer die scharfe
    # Taschenecke mit. Was darin nicht vorkommt, ist das GEWICHT der Magnete --
    # und das haengt an der duennsten Stelle des Laeufers. Gemessen am frischen
    # Payload ist es dort der GROESSERE Posten (168 MPa aus der Magnetlast gegen
    # 94 MPa Ringspannung bei 12.000 1/min). Es ist ein Richtwert und sagt das;
    # bindend ist die FEM des Laufs. In den Exit-Code geht er NICHT ein: ein
    # Richtwert mit einer Annahme ueber die Stegzahl darf ein Tor nicht
    # schliessen, das die FEM anders beurteilen kann.
    magsteg_ok = None
    try:
        import ema_magnetlast as _ML
        from ema_pipeline import LAMINATES as _LAM
        _mat = _LAM.get(payload.get("rotor_lam", "m270_35a"), _LAM["m270_35a"])
        _axl = float(geom.get("axialLen") or payload.get("axial_len") or 80.0)
        _nmax = float((payload.get("target") or {}).get("n_max")
                      or payload.get("rpm_to") or 0.0)
        if _nmax > 0:
            _stg = _ML.stegspannung(geom, _mat, _nmax, _axl,
                                    magnet_code=payload.get("magnet"))
            chk["magnetsteg"] = _stg
            zeilen.append("")
            zeilen.append(f"Magnetfliehkraft auf den Blechsteg (bei {_nmax:.0f} 1/min):")
            if not _stg.get("steg_traegt"):
                zeilen.append(f"  ℹ {_stg.get('grund', '')}")
            elif _stg.get("sigma_steg_MPa") is None:
                zeilen.append(f"  ⚠ {_stg.get('grund', '')}")
            else:
                magsteg_ok = bool(_stg.get("ok"))
                zeilen.append(
                    f"  {_stg['n_magnete']} Magnete ({_stg['magnet_kg']:.3f} kg), "
                    f"{_stg['kraft_je_pol_kN']:.1f} kN je Pol")
                zeilen.append(
                    f"  Randsteg {_stg['s_rand_mm']:.2f} mm x "
                    f"{_stg['n_stege_je_pol']} je Pol = "
                    f"{_stg['flaeche_steg_mm2']:.0f} mm²")
                zeilen.append(
                    f"  {'✓' if magsteg_ok else '✗'} sigma = "
                    f"{_stg['sigma_steg_MPa']:.0f} MPa (Magnet) + "
                    f"{_stg['sigma_ring_MPa']:.0f} MPa (Ring) = "
                    f"{_stg['sigma_ueberlagert_MPa']:.0f} MPa gegen "
                    f"{_stg['yield_mpa']:.0f} MPa -> SF "
                    f"{_stg['sf_ueberlagert']} (Ziel {_stg['sf_ziel']})")
                zeilen.append(f"  Annahme: {_stg['annahme']}")
    except Exception as e:                                   # noqa: BLE001
        chk["magnetsteg"] = {"ok": None, "grund": f"nicht geprueft: {e}"}
        zeilen.append("")
        zeilen.append(f"Magnetsteg: NICHT geprueft ({e}) — das ist keine Aussage "
                      f"ueber die Magnethaltung.")

    chk["grenzen"] = gr
    # ``layout_ok is None`` heisst „nicht zustaendig" und zaehlt wie jedes
    # andere nicht gefuehrte Tor hier weder dafuer noch dagegen.
    ok = (layout_ok is not False) and bool(gr["ok"]) and fliehkraft_ok and laeufer_ok
    emit(chk, args)
    text = "\n".join(zeilen)
    print("ERGEBNIS:")
    print(text)
    _ablegen(args, "rotor-check", text, daten=chk, ok=ok)
    return 0 if ok else 1


# Die baubaren Magnetanordnungen. Aus ema_topology geholt statt abgeschrieben, damit
# die Liste nicht veraltet -- ein Agent, der eine erfundene Bauform uebergibt, bekommt
# sonst erst am Ende eine unverstaendliche Meldung. Der Import ist lokal gehalten, weil
# der Rest der CLI ohne die schweren Module auskommen soll.
def _magshapes() -> list[str]:
    try:
        from ema_topology import _BUILDERS
        return [k for k in _BUILDERS if k != "custom"]
    except Exception:                                        # noqa: BLE001
        return ["v", "vasym", "bar", "u", "vv", "delta", "pmasynrm", "spm",
                "halbach", "spoke"]


def _freie_param_hilfe() -> str:
    try:
        import ema_optimize as O
        return ", ".join(sorted(O.FREE_PARAMS))
    except Exception:                                        # noqa: BLE001
        return "(ema_optimize nicht ladbar)"


def _ziel_hilfe() -> str:
    try:
        import ema_optimize as O
        return ", ".join(sorted(O.METRICS))
    except Exception:                                        # noqa: BLE001
        return "(ema_optimize nicht ladbar)"


_MAGSHAPES = _magshapes()
_VERSUCH_P = [2, 3, 4, 5, 6, 8]


# Die Bildkante des Datensatzes steht in ema_bilddaten; hier nur geholt, damit sie in
# der Hilfe steht, ohne dass `--help` matplotlib laedt.
def _bd_px() -> int:
    try:
        from ema_bilddaten import PX
        return PX
    except Exception:                                        # noqa: BLE001
        return 384


_BD_PX = _bd_px()


def _pv_achsen() -> str:
    try:
        from ema_paarvergleich import ACHSEN
        return ", ".join(ACHSEN)
    except Exception:                                        # noqa: BLE001
        return ("anordnung, hairpins, magnetwerkstoff, blech, leiterwerkstoff, "
                "kuehlung, durchmesser, laenge")


_PV_ACHSEN = _pv_achsen()


def _av_achsen() -> str:
    """Die AXIALEN Achsen -- derselbe weiche Weg wie `_pv_achsen`.

    Weich, weil dieser Hilfetext beim Bauen des Parsers entsteht: ein
    Importfehler duerfte nicht die ganze CLI nehmen, nur weil ein Hilfetext
    nicht vollstaendig ist.
    """
    try:
        from ema_axial_vergleich import ACHSEN
        return ", ".join(ACHSEN)
    except Exception:                                        # noqa: BLE001
        return ("bauform, lambda, polzahl, nutzahl, zahnform, magnetwerkstoff, "
                "magnetdicke, luftspalt, polbedeckung, zahnlaenge, "
                "rueckenblech, stapel, kuehlung, blech")


_AV_ACHSEN = _av_achsen()


def _payload_fuer_lauf(args):
    """Payload laden, ``--set`` anwenden, Geometrie pruefen. Gemeinsam fuer
    ``studie`` und ``zielwert`` — zwei Abschriften waeren zwei Vorstellungen
    davon, was ein gueltiger Ausgangspunkt ist."""
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return None, _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    if not payload.get("geom"):
        return None, _die("Keine Geometrie im Payload.", EXIT_USAGE)
    return payload, 0


def _chart_ablegen(b64: str, name: str, args) -> str:
    """Ein Diagramm in ``<projekt>/charts/`` legen — dort findet es die rechte
    Spalte der Agentenseiten von selbst (ueber die Datei-Aenderungszeit, wie jedes
    andere Projektbild). Ohne Projekt: nichts, und das wird gesagt."""
    kennung = getattr(args, "projekt", "") or getattr(args, "_pid", "") or ""
    if not b64 or not kennung or getattr(args, "ohne_ablage", False):
        return ""
    pdir = _projekt_pfad(kennung)
    if not pdir:
        return ""
    import base64
    ordner = os.path.join(pdir, "charts")
    try:
        os.makedirs(ordner, exist_ok=True)
        pfad = os.path.join(ordner, name)
        with open(pfad, "wb") as f:
            f.write(base64.b64decode(b64))
    except (OSError, ValueError):
        return ""
    return pfad


def _getriebe_uebernehmen(pdir: str, erg: dict) -> str:
    """Die Auslegung in den Payload des Projekts schreiben — und zwar dorthin,
    wo der Fahrzyklus sie liest.

    Ohne diesen Schritt bleibt die Auslegung ein Werkzeug, das nichts beruehrt:
    ``ema_drivecycle.compute_drivetrain`` liest ``vehicle["getriebe"]``, und
    geschrieben hat den Schluessel bis dahin **niemand** — weder Verb noch Route
    noch Oberflaeche. Gerechnet wurde also weiter mit ``gear_ratio`` 9,5 und
    ``eta_drive`` 0,95, waehrend daneben eine gerechnete Uebersetzung lag.

    ``gear_ratio`` wird mitgesetzt, damit die skalare Angabe nicht etwas anderes
    behauptet als das Getriebe daneben.
    """
    import ema_steckbrief
    pfad = os.path.join(pdir, "meta.json")
    try:
        with open(pfad, encoding="utf-8") as f:
            meta = json.load(f) or {}
    except (OSError, ValueError) as e:
        return f"meta.json nicht lesbar ({type(e).__name__}) — nichts uebernommen"
    payload = meta.get("payload")
    if not isinstance(payload, dict):
        return ("dieses Projekt hat keinen gespeicherten Payload — es gibt "
                "nichts, worin das Getriebe stehen koennte")
    fz = payload.setdefault("vehicle", {})
    fz["getriebe"] = erg
    if erg.get("i_ist"):
        fz["gear_ratio"] = round(float(erg["i_ist"]), 4)
    try:
        with open(pfad, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1, default=str)
    except OSError as e:
        return f"meta.json nicht schreibbar ({type(e).__name__}) — nichts uebernommen"
    return ""


def cmd_getriebe(args) -> int:
    """Getriebe auslegen -- und, je nach Bauart, in die Welle legen.

    Das Getriebe war in dieser Kette zwei Konstanten (``gear_ratio``,
    ``eta_drive``). Dieses Verb rechnet statt dessen: Stufenteilung,
    Zaehnezahlen, Modul, Tragfaehigkeit, lastabhaengiger Wirkungsgrad, Masse und
    die auf die Motorwelle bezogene Traegheit.

    Bei ``--einbau in_welle`` wird ZUSAETZLICH gemessen, ob das Hohlrad in die
    Wellenbohrung passt -- und zwar nicht nur in die gezeichnete, sondern in die
    magnetisch zulaessige: ``ema_welle.pruefen`` rechnet dafuer ein Feld. Das
    kostet ein paar Sekunden und ist der einzige Weg, die Frage zu beantworten,
    statt sie zu vermuten.

    Exit: 0 = haelt und passt, 1 = haelt nicht / passt nicht, 2 = Bedienfehler.
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    geom = payload.get("geom") or {}

    import ema_getriebe as GT

    T_mot = float(args.moment if args.moment is not None
                  else (payload.get("load_nm") or 0.0))
    n_mot = float(args.drehzahl if args.drehzahl is not None
                  else (payload.get("rpm_to") or payload.get("rpm_from") or 0.0))
    if T_mot <= 0:
        return _die("Kein Moment: weder --moment noch load_nm im Payload.", EXIT_USAGE)
    if n_mot <= 0:
        return _die("Keine Drehzahl: weder --drehzahl noch rpm_to im Payload.",
                    EXIT_USAGE)

    spec = {
        "art": args.art, "einbau": args.einbau, "stufen": args.stufen,
        "T_motor_Nm": T_mot, "n_motor_1pmin": n_mot,
        "werkstoff": args.werkstoff, "geom": geom,
        "n_planeten": args.planeten, "beta_grad": args.schraegung,
        "verzahnung": getattr(args, "verzahnung", "gerade"),
        "laenge_verfuegbar_mm": args.bauraum_axial,
    }
    if args.i:
        spec["i"] = args.i
    elif args.n_ab:
        spec["n_ab_1pmin"] = args.n_ab
    else:
        return _die("Weder --i noch --n-ab gegeben — die Uebersetzung muss "
                    "irgendwoher kommen.", EXIT_USAGE)

    # Ab hier rechnet ``GT.lauf`` -- dieselbe Kette, die auch ``POST /getriebe``
    # fuehrt. Zwei Abschriften waeren zwei Wege, die beim ersten Fehlerbericht
    # auseinanderlaufen.
    pdir = _projekt_pfad(getattr(args, "projekt", "")
                         or getattr(args, "_pid", "") or "")
    if args.cad and not pdir:
        print("  (kein Projekt gebunden — ohne Projektordner wird nichts "
              "gezeichnet)")
    erg = GT.lauf(spec, pdir,
                  mit_feld=not args.ohne_feld,
                  mit_bild=not args.ohne_cad,
                  mit_cad=bool(args.cad) and not args.ohne_cad,
                  melde=lambda t: print(f"  {t}"))

    text = GT.als_text(erg)
    if args.json:
        print(json.dumps(erg, ensure_ascii=False, indent=1, default=str))
    else:
        print()
        print(text)

    ok = GT.bestanden(erg)

    # In den Payload uebernehmen -- der einzige Schritt, der die Auslegung
    # wirksam macht. Die VERZAHNUNG muss dafuer tragen; ob der Satz an den
    # gewaehlten Ort passt, ist eine Einbaufrage und geht den Fahrzyklus nichts
    # an (er kennt nur Uebersetzung, Wirkungsgrad, Masse und Traegheit).
    if getattr(args, "uebernehmen", False):
        if not erg.get("ok"):
            print("  NICHT uebernommen: es gibt keine gueltige Auslegung.")
        elif erg.get("haelt") is False:
            print("  NICHT uebernommen: die Verzahnung traegt nicht. Ein "
                  "Getriebe, das nicht haelt, hat auch keinen Wirkungsgrad, "
                  "mit dem sich rechnen liesse.")
        elif not pdir:
            print("  NICHT uebernommen: kein Projekt gebunden "
                  "(--from-project/--projekt).")
        else:
            fehler = _getriebe_uebernehmen(pdir, erg)
            if fehler:
                print(f"  NICHT uebernommen: {fehler}")
            else:
                print(f"  Uebernommen: vehicle.getriebe + gear_ratio = "
                      f"{erg['i_ist']} in meta.json. Der naechste "
                      f"'run analyse --from-project {os.path.basename(pdir)}' "
                      f"rechnet mit dieser Uebersetzung und mit eta(T, n) "
                      f"statt mit den Konstanten.")
                if erg.get("passt") is False:
                    print("  (Der EINBAU ist damit nicht geloest — der "
                          "Fahrzyklus kennt nur Uebersetzung, Wirkungsgrad, "
                          "Masse und Traegheit, nicht den Ort.)")

    _ablegen(args, "getriebe", text, daten=erg, ok=ok)
    if not erg.get("ok"):
        return EXIT_USAGE if "gibt es nicht" in str(erg.get("grund", "")) else 1
    return 0 if ok else 1


def cmd_studie(args) -> int:
    """EINEN Parameter von x nach y durchfahren und ALLE Kennwerte mitschreiben.

    Es gab das schon — im Berechnungs-Reiter des Browsers. Fuer einen Agenten
    existiert ein Knopf, den nur die Oberflaeche hat, nicht: er bedient die Kette
    ueber dieses CLI. Damit genuegt EIN Verb fuer alle drei Koepfe (PI, Hermes,
    Studio) — sie lesen dieselbe SKILL.md.

    Die Ausgabe ist eine TABELLE und kein Bild: ein Modell kann ein PNG nicht
    lesen, und Base64 wuerde ohnehin herausgefiltert. Das Diagramm wandert
    trotzdem ins Projekt, wo es die rechte Spalte findet.

    Exit: 0 = gerechnet, 1 = kein Punkt brauchbar, 2 = Bedienfehler.
    """
    payload, rc = _payload_fuer_lauf(args)
    if payload is None:
        return rc

    import ema_optimize as O
    import ema_paramstudy as PS
    if args.param not in O.FREE_PARAMS:
        moegl = ", ".join(sorted(O.FREE_PARAMS))
        return _die(f"Unbekannter Parameter '{args.param}'. Bekannt: {moegl}",
                    EXIT_USAGE)
    spec = O.FREE_PARAMS[args.param]
    von = args.von if args.von is not None else spec["lo"]
    bis = args.bis if args.bis is not None else spec["hi"]
    if von == bis:
        return _die("--von und --bis duerfen nicht gleich sein.", EXIT_USAGE)

    print(f"Parameterstudie: {spec['label']}  {von:g} → {bis:g} "
          f"in {args.punkte} Schritten")

    # EIGENER Ordner je Studie — derselbe Store, den auch der Browser benutzt.
    # Ohne das haette der Agent zwar gerechnet, aber seine Studie waere in der
    # Uebersicht, im Studienbericht und in der Reihenauswertung nicht
    # aufgetaucht: die lesen alle den Store. Ein Ergebnis, das nur der eine Weg
    # sieht, ist ein halbes.
    _pdir = _projekt_pfad(getattr(args, "projekt", "")
                          or getattr(args, "_pid", "") or "")
    _pfad = _kennung = None
    if _pdir and not getattr(args, "ohne_ablage", False):
        _wurzel = PS.studien_wurzel(_pdir)
        _kennung, _pfad = PS.studie_anlegen(_wurzel, args.param)
        print(f"  Studienordner: {os.path.relpath(_pfad, os.path.dirname(_pdir))}")
    erg = PS.run_study(payload, args.param, von, bis, steps=args.punkte,
                       rpm=args.rpm, out_dir=_pfad,
                       field_frames=int(getattr(args, "felder", 0) or 0),
                       progress_cb=(lambda m, p=None: None) if args.json
                                   else (lambda m, p=None: print(f"  {m}")))
    if _pfad:
        _abl = PS.ablegen(erg, _pfad, payload=payload,
                          notiz="cae_cli studie " + args.param)
        erg["kennung"] = _kennung
        erg["gespeichert"] = bool(_abl.get("ok"))
        if _abl.get("ok"):
            print(f"  Studie abgelegt: {_kennung} "
                  f"(studie.json, studie.csv, verlauf.png)")

    zeilen = _studie_tabelle(erg, spec)
    text = "\n".join(zeilen)
    if args.json:
        # Ohne die Kurven: eine Studie mit 200 Punkten x 8 Kennwerten ist als
        # JSON groesser als der Kontext eines Modells.
        schlank = {k: v for k, v in erg.items()
                   if k not in ("chart_b64", "field_images")}
        print(json.dumps(schlank, ensure_ascii=False, indent=1, default=str))
    else:
        print()
        print(text)

    bild = _chart_ablegen(erg.get("chart_b64"), f"studie_{args.param}.png", args)
    if bild:
        print(f"  Diagramm: {os.path.relpath(bild, os.path.dirname(os.path.dirname(bild)))}")
    _ablegen(args, "studie", text,
             daten={k: v for k, v in erg.items()
                    if k not in ("chart_b64", "field_images")},
             ok=bool(erg.get("n_ok")))
    return 0 if erg.get("n_ok") else 1


def cmd_platine(args) -> int:
    """Leistungselektronik (3-Phasen-B6-Inverter) fuer ein Motor-Projekt im
    Platinendesigner bauen, live rendern und ins Projekt ablegen.

    Erzeugt schrittweise die 3-Platinen-Anordnung (P1 HV-ZK, P2 B6-Bruecke,
    P3 FOC-Controller), legt die V-Modell-Projektkarte an, optimiert den
    Schaltplan (H/V-Routing), fuehrt optional das HV/LV-PCB-Placement aus und
    schreibt die drei Bilder ``charts/platine_anordnung.png``,
    ``charts/platine_schaltplan.png`` und ``charts/platine_pcb.png`` ins
    Projekt — damit erscheinen Bauverlauf und Live-Platinendesigner direkt
    im rechten Lauffenster von PI, Hermes und Studio.

    Exit: 0 = fertig, 1 = nicht verfuegbar/fehlerhaft, 2 = Bedienfehler.
    """
    import ema_sketch_bridge as SB
    import ema_leistungselektronik as LE

    aktion = args.aktion
    if aktion == "status":
        port = SB.DEFAULT_SKETCH_PORT
        cfg = SB._probe_sketch_server(port)
        st = {
            "available": os.path.isdir(os.path.join(SB.DEFAULT_SKETCH_DIR, "sketch_to_prompt")),
            "running": cfg is not None,
            "port": port,
            "url_designer": f"http://127.0.0.1:{port}/designer",
            "url_sketch": f"http://127.0.0.1:{port}/",
        }
        if args.json:
            emit(st, args)
        else:
            print(f"Platinendesigner: {'aktiv' if st['running'] else 'gestoppt'} "
                  f"(verfuegbar={st['available']}, {st['url_designer']})")
        return EXIT_OK if st["available"] else EXIT_DOWN

    pid_arg = getattr(args, "projekt", "") or getattr(args, "from_project", "") or getattr(args, "_pid", "") or ""
    pdir = _projekt_pfad(pid_arg)
    if not pdir:
        return _die("Fuer 'platine' braucht es ein Projekt: --projekt <id> (oder --from-project / 'last').", EXIT_USAGE)
    pid = os.path.basename(pdir)

    if aktion == "kontext":
        ctx = SB.motor_ecad_context(pdir, pid)
        if args.json:
            emit(ctx, args)
        else:
            print(ctx.get("prompt_text") or json.dumps(ctx, ensure_ascii=False, indent=1))
        return EXIT_OK

    layout_map = {
        "rohr": "tube_radial", "tube_radial": "tube_radial",
        "linear": "linear",
        "stapel": "stack", "stack": "stack",
    }
    layout_mode = layout_map.get(args.layout, "tube_radial")
    optimize_pcb = not getattr(args, "ohne_pcb", False)
    render_charts = not getattr(args, "ohne_bilder", False)

    # Bevorzugt ueber den laufenden CAE-Server (:5000), damit der Server den
    # :8765-Kindprozess sauber besitzt; sonst lokaler Direktstart als Rueckfall.
    res = None
    server_url = getattr(args, "url", None) or DEFAULT_URL
    try:
        req = urllib.request.Request(
            server_url.rstrip("/") + "/sketch_bridge/build_inverter",
            data=json.dumps({
                "project_id": pid,
                "layout_mode": layout_mode,
                "project_name": args.name or None,
                "beautify": True,
                "optimize_pcb": optimize_pcb,
                "render_charts": render_charts,
            }, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=90.0) as r:
            res = json.loads(r.read().decode("utf-8"))
    except Exception:
        ok, err = SB.ensure_sketch_server_started(
            projects_root=os.path.dirname(pdir),
            sketch_port=SB.DEFAULT_SKETCH_PORT,
        )
        if not ok:
            return _die(f"Platinendesigner konnte nicht gestartet werden: {err}", EXIT_DOWN)
        try:
            res = LE.execute_inverter_build(
                pdir, pid,
                sketch_port=SB.DEFAULT_SKETCH_PORT,
                layout_mode=layout_mode,
                project_name=args.name or None,
                beautify=True,
                optimize_pcb=optimize_pcb,
                render_charts=render_charts,
                step_delay_s=0.05,
            )
        except Exception as e:
            return _die(f"Leistungselektronik-Bau fehlgeschlagen: {e}", EXIT_REMOTE)

    if not res or not res.get("ok"):
        return _die(f"Leistungselektronik-Bau fehlgeschlagen: {(res or {}).get('error', 'unbekannt')}", EXIT_REMOTE)

    sp = res.get("specs") or {}
    cl = res.get("inverter_class") or {}
    pcb = res.get("pcb_metrics") or {}
    charts = res.get("charts") or []
    zeilen = [
        f"LEISTUNGSELEKTRONIK  {res.get('project_name')}  (Motor: {pid})",
        f"Spannungsklasse:  {cl.get('klasse', '?')}  ({sp.get('v_dc_V', '?')} V DC / {sp.get('i_max_A', '?')} A je Modul, k={sp.get('k_module', 1)})",
        f"Leistung / Freq.: S={sp.get('S_gesamt_kVA', '?')} kVA · f_el={sp.get('f_el_Hz', '?')} Hz @ {sp.get('rpm_max', '?')} 1/min · f_sw={res.get('f_sw_kHz', '?')} kHz",
        f"Halbleiter / DRV: 6x {cl.get('fet', '?')} · 3x {cl.get('drv', '?')} · STM32G474 · ISO1042",
        f"Isolation:        Luft-/Kriechstrecke >= {cl.get('clearance_mm', '?')} mm ({cl.get('norms', '')})",
        f"3-Platinen-Bau:   P1 HV-ZK/DC-DC · P2 B6-Leistungsstufe U/V/W · P3 FOC-Controller ({layout_mode})",
        f"Schaltplan:       {res.get('n_components', 0)} Bauteile · {res.get('n_wires', 0)} H/V-Leitungen · {res.get('n_junctions', 0)} Knoten"
        + (" (H/V-optimiert)" if res.get("beautified") else ""),
    ]
    if pcb:
        gap = pcb.get("min_hv_lv_gap_mm")
        zeilen.append(
            f"PCB-Placement:    {pcb.get('board_w_mm', '?')}x{pcb.get('board_h_mm', '?')} mm · "
            f"HV/LV-Abstand={gap if gap is not None else '?'} mm (Soll >= {pcb.get('hv_target_mm', '?')} mm) · "
            f"Ratsnest {pcb.get('ratsnest_before_mm', '?')} -> {pcb.get('ratsnest_after_mm', '?')} mm"
        )
    if charts:
        zeilen.append("Live-Grafiken:    " + ", ".join(charts))
    zeilen.append(f"Platinendesigner: {res.get('url')}")
    zeilen.append(f"Wissensgraph:     /project/{pid}/wissensgraph")
    text = "\n".join(zeilen)

    _ablegen(args, "platine", text, daten=res, ok=True, pid=pid)
    if args.json:
        emit(res, args)
    else:
        print(text)
    return EXIT_OK


def cmd_systempaket(args) -> int:
    """Komplettsystem-Abschluss in einem Aufruf: Getriebe + Umrichter + B6-Platine.

    Spart drei getrennte Runden nach dem Motorlauf (~16 s zusammen):
      1) getriebe --from-project <pid> --uebernehmen
      2) umrichter --from-project <pid> --bilder
      3) platine --projekt <pid> --aktion bauen --layout <layout>
    """
    pid_raw = getattr(args, "projekt", None) or getattr(args, "from_project", None) or ""
    if not pid_raw:
        return _die("Bitte --projekt <pid> angeben.", EXIT_USAGE)
    pdir = _projekt_pfad(pid_raw)
    if not pdir:
        return _die(f"Projekt '{pid_raw}' nicht gefunden.", EXIT_USAGE)
    pid = os.path.basename(pdir)

    meta_pfad = os.path.join(pdir, "meta.json")
    res_pfad = os.path.join(pdir, "results.json")
    payload: dict = {}
    summary: dict = {}
    if os.path.isfile(meta_pfad):
        try:
            payload = (json.load(open(meta_pfad, encoding="utf-8")) or {}).get("payload") or {}
        except (OSError, ValueError):
            payload = {}
    if os.path.isfile(res_pfad):
        try:
            summary = (json.load(open(res_pfad, encoding="utf-8")) or {}).get("summary") or {}
        except (OSError, ValueError):
            summary = {}

    # Moment & Drehzahl sinnvoll bestimmen (explizit > results/meta)
    T_mot = args.moment
    if T_mot is None:
        T_mot = float(summary.get("T_peak_max_Nm") or payload.get("load_nm") or 0.0)
    n_mot = args.drehzahl
    if n_mot is None:
        n_mot = float(payload.get("rpm_to") or summary.get("max_safe_rpm")
                      or payload.get("rpm_from") or 0.0)
    i_gear = float(args.i or ((payload.get("vehicle") or {}).get("gear_ratio") or 9.5))

    zeilen = [f"SYSTEMPAKET  {pid}",
              f"  Basis: T={T_mot:.1f} Nm, n={n_mot:.0f} 1/min, Getriebe {args.art} i={i_gear:.2f}"]
    ergebnisse: dict = {"projekt": pid, "basis": {"T_Nm": T_mot, "n_1pmin": n_mot, "i": i_gear}}
    gesamt_ok = True

    def _run_sub(sub_args: list[str], name: str) -> tuple[int, str]:
        _venv_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venv", "bin", "python")
        py_bin = _venv_py if (name == "platine" and os.path.isfile(_venv_py)) else sys.executable
        cmd = [py_bin, os.path.abspath(__file__), "--url", args.url] + sub_args
        r = subprocess.run(cmd, cwd=os.path.dirname(os.path.abspath(__file__)),
                           capture_output=True, text=True, timeout=180)
        out = (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip()
        ergebnisse[name] = {"rc": r.returncode, "ausgabe": out[-3000:]}
        return r.returncode, out

    # 1) Getriebe
    if T_mot > 0 and n_mot > 0:
        g_args = ["getriebe", "--from-project", pid, "--art", args.art,
                  "--stufen", str(args.stufen), "--i", str(i_gear),
                  "--verzahnung", args.verzahnung,
                  "--moment", str(T_mot), "--drehzahl", str(n_mot),
                  "--uebernehmen"]
        rc_g, out_g = _run_sub(g_args, "getriebe")
        zeilen += ["", f"--- 1) GETRIEBE (rc={rc_g}) ---", out_g[-1800:]]
        if rc_g != 0:
            gesamt_ok = False
    else:
        zeilen += ["", "--- 1) GETRIEBE uebersprungen (kein Moment/Drehzahl) ---"]
        gesamt_ok = False

    # 2) Umrichter
    u_args = ["umrichter", "--from-project", pid, "--anzahl", str(args.anzahl), "--bilder"]
    rc_u, out_u = _run_sub(u_args, "umrichter")
    zeilen += ["", f"--- 2) UMRICHTER (rc={rc_u}) ---", out_u[-1200:]]
    if rc_u != 0:
        gesamt_ok = False

    # 3) Platine (B6-Leistungselektronik)
    p_args = ["platine", "--projekt", pid, "--aktion", "bauen", "--layout", args.layout]
    rc_p, out_p = _run_sub(p_args, "platine")
    zeilen += ["", f"--- 3) PLATINE (rc={rc_p}) ---", out_p[-1600:]]
    if rc_p != 0:
        gesamt_ok = False

    text = "\n".join(zeilen)
    _ablegen(args, "systempaket", text, daten=ergebnisse, ok=gesamt_ok, pid=pid)
    if args.json:
        emit({"ok": gesamt_ok, **ergebnisse}, args)
    else:
        print(text)
    return EXIT_OK if gesamt_ok else 1


def cmd_schleife(args) -> int:
    """Geschlossene schnelle Auslegungsschleife mit muse-glimmer, Varianten-Recorder & Wirkungs-Gedaechtnis."""
    import ema_schleife as SL

    payload = _load_payload(args)
    pid_raw = getattr(args, "projekt", None) or getattr(args, "from_project", None) or ""
    pdir = _projekt_pfad(pid_raw) if pid_raw else ""
    pid = os.path.basename(pdir) if pdir else ""

    target = {
        "P_kW": float(args.ziel_kw),
        "T_Nm": float(args.ziel_nm),
        "rpm_basis": float(args.rpm_basis),
        "rpm_max": float(args.rpm_max),
        "rpm_burst": float(args.rpm_burst),
    }
    res = SL.lauf_schleife(
        payload, target,
        pid=pid, pdir=pdir,
        runden=args.runden, batch=args.batch,
        model=args.modell, ohne_llm=bool(args.ohne_llm),
    )
    if args.csv and pdir:
        SL.exportiere_csv(os.path.join(pdir, "varianten.jsonl"), args.csv)
    b = res["best"]
    print("\n=== BESTE VARIANTE ===")
    print(SL._kurz_zeile(b))
    print(f"Gespeichert: {res['n_varianten']} Varianten -> {res['global_varianten']}")
    if res["csv_pfad"]:
        print(f"Trainings-CSV: {res['csv_pfad']}")
    if res["sensitivitaeten"]:
        print("\nGemessene Wirkungen:")
        for z in res["sensitivitaeten"]:
            print(z)
    print(f"\nBestaetigungslauf:\n  {res['empfohlener_lauf']}")

    if args.json:
        emit(res, args)
    return EXIT_OK if res["all_ok"] else 1


def cmd_luftspalt(args) -> int:
    """FluidX3D-Luftspaltstroemung + Oelnebel (Taylor-Couette, MOVING_BOUNDARIES + SUBGRID + PARTICLES)."""
    import ema_fluidx3d_luftspalt as LS

    payload = _load_payload(args)
    geom = payload.get("geom") or {}
    cfg = {
        "rpm": args.rpm,
        "n_nuten": args.nuten,
        "ganze_laenge": bool(getattr(args, "ganze_laenge", False)),
    }
    if args.zellen_spalt is not None:
        cfg["zellen_spalt"] = args.zellen_spalt
    if not cfg["ganze_laenge"] and args.axial_mm is not None:
        cfg["axial_fenster_mm"] = args.axial_mm
    if args.u_axial is not None:
        cfg["u_axial_ms"] = args.u_axial
    if args.partikel is not None:
        cfg["n_partikel"] = args.partikel
    if args.dauer_ms is not None:
        cfg["dauer_ms"] = args.dauer_ms
    if args.bilder is not None:
        cfg["bilder"] = args.bilder
    if getattr(args, "fps", None) is not None:
        cfg["fps"] = args.fps
    params = LS.luftspalt_parameter(geom, cfg)
    if args.kosten:
        if args.json:
            emit(params, args)
        else:
            print(f"LUFTSPALT-LBM (Vorschau)  n={params['rpm']} 1/min  u_theta={params['u_theta_ms']} m/s (Ma={params['mach']})")
            print(f"Spalt={params['spalt_mm']} mm · Re={params['re_spalt']} · Ta={params['taylor']} ({params['regime']})")
            print(f"Gitter={params['nx']}x{params['ny']}x{params['nz']} ({params['zellen']/1e6:.2f} Mio. Zellen, {params['vram_mb']} MB VRAM; Vollmotor={params['vollmaschine_gb']} GB)")
            print(f"P_Windage(Luft, ref)={params['p_wind_luft_W']} W · Schritte={params['schritte_gesamt']} ({params['dauer_ms']} ms)")
        return EXIT_OK

    pid_arg = getattr(args, "projekt", "") or getattr(args, "from_project", "") or getattr(args, "_pid", "") or ""
    pdir = _projekt_pfad(pid_arg)
    if not pdir:
        return _die("Fuer den FluidX3D-Luftspaltlauf braucht es ein Zielprojekt: --projekt <id> (oder --from-project).", EXIT_USAGE)
    pid = os.path.basename(pdir)
    try:
        res = LS.run_fluidx3d_luftspalt(
            {"geom": geom, "luftspalt": cfg}, pdir,
            progress_cb=(lambda m, p=None: None) if args.json else (lambda m, p=None: print(f"  {m}")),
        )
    except Exception as e:
        return _die(f"FluidX3D-Luftspaltlauf fehlgeschlagen: {e}", EXIT_REMOTE)
    m = res.get("metrics") or {}
    text = (
        f"FLUIDX3D LUFTSPALT + OELNEBEL  {pid}  ({params['rpm']:.0f} 1/min, u_theta={params['u_theta_ms']} m/s)\n"
        f"Re={params['re_spalt']} · Ta={params['taylor']} ({params['regime']}) · P_Windage(Luft,ref)={params['p_wind_luft_W']} W\n"
        f"u_Mittel={m.get('u_mean_end_ms')} m/s · Taylor |u_r|={m.get('v_taylor_end_ms')} m/s · "
        f"Troepfchen: Rotor={m.get('tropfen_rotor_pct')}% / Spalt={m.get('tropfen_spalt_pct')}% / "
        f"Statorwand={m.get('tropfen_statorwand_pct')}% / Nutschlitz={m.get('tropfen_nutschlitz_pct')}%\n"
        f"Charts: {', '.join(res.get('charts') or [])}"
    )
    _ablegen(args, "luftspalt", text, daten={k: v for k, v in res.items() if not k.endswith("_b64")}, ok=True, pid=pid)
    if args.json:
        emit({k: v for k, v in res.items() if not k.endswith("_b64")}, args)
    else:
        print(text)
    return EXIT_OK


def cmd_wickelkopf(args) -> int:
    """Hybrid-Wickelkopf-Spritzoelkuehlung: FluidX3D GPU Dauerstrahl + VTK-Isoflaeche + Blender 4 Cycles 3D-Video."""
    import ema_fluidx3d_wickelkopf_3d as WK3D

    payload = _load_payload(args)
    geom = payload.get("geom") or {}
    cfg = {
        "n_duesen": args.duesen,
        "pressure_bar": args.druck,
        "nozzle_d_mm": args.duese_mm,
        "dauer_ms": args.dauer_ms,
        "bilder": args.bilder,
        "fps": args.fps,
        "samples_video": args.samples,
    }
    params = WK3D.wickelkopf_3d_parameter(geom, cfg)
    if args.kosten:
        if args.json:
            emit(params, args)
        else:
            print(f"WICKELKOPF-3D HYBRID (Vorschau)  {params['n_duesen']} Duesen Ø{params['nozzle_d_mm']} mm @ {params['pressure_bar']} bar ({params['jet_speed_mps']} m/s)")
            print(f"Gitter={params['nx']}x{params['ny']}x{params['nz']} ({params['zellen']/1e6:.2f} Mio. Zellen, {params['vram_mb']} MB VRAM, {params['zellen_je_bohrung']} Zellen/Duese)")
            print(f"Re={params['re_jet']:.0f} · We={params['we_jet']:.0f} · {params['schritte_gesamt']} Schritte ({params['dauer_ms']} ms) -> {params['bilder']} 3D-Frames @ {params['fps']} fps")
        return EXIT_OK

    pid_arg = getattr(args, "projekt", "") or getattr(args, "from_project", "") or getattr(args, "_pid", "") or ""
    pdir = _projekt_pfad(pid_arg)
    if not pdir:
        return _die("Fuer den Wickelkopf-3D-Lauf braucht es ein Zielprojekt: --projekt <id> (oder --from-project).", EXIT_USAGE)
    pid = os.path.basename(pdir)
    try:
        res = WK3D.run_fluidx3d_wickelkopf_3d(
            {"geom": geom, "wickelkopf_3d": cfg}, pdir,
            progress_cb=(lambda m, p=None: None) if args.json else (lambda m, p=None: print(f"  {m}")),
        )
    except Exception as e:
        return _die(f"Wickelkopf-3D-Lauf fehlgeschlagen: {e}", EXIT_REMOTE)
    bil = res.get("bilanz") or {}
    lz = res.get("laufzeiten_s") or {}
    text = (
        f"FLUIDX3D + BLENDER 4 CYCLES WICKELKOPF-3D  {pid}\n"
        f"{params['n_duesen']} Duesen Ø{params['nozzle_d_mm']} mm @ {params['pressure_bar']} bar ({params['jet_speed_mps']} m/s) · "
        f"Re={params['re_jet']:.0f} · We={params['we_jet']:.0f}\n"
        f"Oel max={bil.get('oel_max_mm3')} mm3 · Benetzte Kupferzellen max={bil.get('am_kupfer_max')} · "
        f"Laufzeit: GPU {lz.get('gpu_lbm')}s + VTK {lz.get('vtk_mesh')}s + Blender {lz.get('blender_3d')}s\n"
        f"Charts: {', '.join(res.get('charts') or [])}"
    )
    _ablegen(args, "wickelkopf", text, daten=res, ok=True, pid=pid)
    if args.json:
        emit(res, args)
    else:
        print(text)
    return EXIT_OK


def cmd_plan(args) -> int:
    """Vorgangsknotenplan (VKN nach DIN 69900 / REFA) & autonomer Fach-Subagenten-Autopilot.

    Steuert den phasen- und domaenenorientierten E-Maschinen-Ablauf
    (V00-ZIEL -> V10-KONZEPT -> V20-ELMAG -> V30-MECH -> V40-THERM ->
    V50-EM3D -> V60-PLATINE -> V70-QS) samt expliziten Feedback-Loops.

    Exit: 0 = ok, 1 = Fehler, 2 = Bedienfehler.
    """
    import ema_vkn as VKN
    import ema_vkn_runner as VR

    pid_arg = getattr(args, "projekt", "") or getattr(args, "from_project", "") or getattr(args, "_pid", "") or ""
    pdir = _projekt_pfad(pid_arg)
    if not pdir:
        return _die("Fuer 'plan' braucht es ein Projekt: --projekt <id> (oder --from-project / 'last').", EXIT_USAGE)
    pid = os.path.basename(pdir)
    aktion = args.aktion
    scope = args.scope

    if aktion in ("pruefe", "nachfordern", "uebergeben"):
        if not args.von or not args.nach:
            return _die(f"Fuer '--aktion {aktion}' sind --von und --nach erforderlich.", EXIT_USAGE)
        try:
            vkn = VKN.update_edge_status(pdir, von=args.von, nach=args.nach, aktion=aktion, notiz=args.notiz or "")
        except ValueError as e:
            return _die(str(e), EXIT_USAGE)
        if args.json:
            emit({"ok": True, "projekt": pid, "vkn": vkn}, args)
        else:
            print(f"VKN-Kante aktualisiert: {args.von} -> {args.nach} ({aktion})")
        return EXIT_OK

    if aktion == "export":
        out = VKN.export_html(pdir)
        rel = os.path.relpath(out, os.path.dirname(pdir))
        text = f"VKN EXPORT  {pid}\nOffline-HTML: {rel}\nLive-Ansicht: /project/{pid}/vkn"
        _ablegen(args, "plan", text, daten={"path": rel}, ok=True, pid=pid)
        print(json.dumps({"ok": True, "path": rel}, ensure_ascii=False) if args.json else text)
        return EXIT_OK

    if aktion == "auftrag":
        vkn = VKN.sync_from_project(pdir, scope=scope, save=True)
        nid = args.knoten
        if not nid:
            ready = VKN.next_ready_nodes(vkn)
            if not ready:
                print(f"Keine offenen/startbereiten Knoten im Scope '{scope}' fuer {pid}.")
                return EXIT_OK
            nid = ready[0]["id"]
        try:
            brief = VKN.build_subagent_brief(pdir, vkn, nid, user_goal=args.ziel or "")
        except ValueError as e:
            return _die(str(e), EXIT_USAGE)
        if args.json:
            emit(brief, args)
        else:
            print(brief["task_prompt"])
        return EXIT_OK

    if aktion == "stop":
        server_url = getattr(args, "url", None) or DEFAULT_URL
        stopped = False
        try:
            req = urllib.request.Request(
                f"{server_url.rstrip('/')}/project/{pid}/vkn/auto_stop",
                data=b"{}", headers={"Content-Type": "application/json"}, method="POST",
            )
            with urllib.request.urlopen(req, timeout=10.0) as r:
                stopped = bool(json.loads(r.read().decode("utf-8")).get("stopped"))
        except Exception:
            stopped = VR.stop_autopilot(pid)
        print(f"VKN-Autopilot {pid}: {'gestoppt' if stopped else 'lief nicht'}")
        return EXIT_OK

    if aktion == "auto":
        # Bei laufendem Server ueber HTTP im Server-Hintergrund starten, sonst lokal ausfuehren
        server_url = getattr(args, "url", None) or DEFAULT_URL
        payload = {
            "scope": scope,
            "engine": args.modus,
            "model": args.modell or "",
            "goal": args.ziel or "",
            "node_id": args.knoten or None,
        }
        started_remote = False
        if not args.lokal:
            try:
                req = urllib.request.Request(
                    f"{server_url.rstrip('/')}/project/{pid}/vkn/auto_start",
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10.0) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                    started_remote = bool(resp.get("ok"))
            except Exception:
                started_remote = False

        if started_remote:
            msg = (
                f"VKN-Autopilot im Server-Hintergrund gestartet: {pid} "
                f"(Scope={scope}, Modus={args.modus})\nLive-Ansicht: /project/{pid}/vkn"
            )
            if args.wait:
                ab = 0
                while True:
                    time.sleep(1.5)
                    try:
                        with urllib.request.urlopen(
                            f"{server_url.rstrip('/')}/project/{pid}/vkn/status?ab={ab}", timeout=10.0
                        ) as r:
                            st = json.loads(r.read().decode("utf-8"))
                    except Exception:
                        break
                    for ev in st.get("events") or []:
                        if not args.json:
                            print(f"  [{ev.get('zeit')}] {ev.get('symbol')} {ev.get('knoten')}: {ev.get('text', '').splitlines()[0][:120]}")
                    ab = int(st.get("next_idx", ab))
                    if not st.get("running"):
                        break
            if args.json:
                emit({"ok": True, "projekt": pid, "remote": True, "url": f"/project/{pid}/vkn"}, args)
            else:
                print(msg)
            return EXIT_OK

        # Lokaler Hintergrund-Lauf (wartet im Prozess bis fertig)
        try:
            runner = VR.start_autopilot(
                pdir,
                scope=scope,
                engine=args.modus,
                model=args.modell or "",
                goal=args.ziel or "",
                single_node=args.knoten or None,
            )
        except RuntimeError as e:
            return _die(str(e), EXIT_REMOTE)
        ab = 0
        while runner.running:
            time.sleep(0.4)
            st = runner.status_dict(ab=ab)
            for ev in st["events"]:
                if not args.json:
                    first = (ev.get("text") or "").splitlines()[0][:120] if ev.get("text") else ""
                    print(f"  [{ev['zeit']}] {ev['symbol']} {ev['knoten']}: {first}")
            ab = st["next_idx"]
        st = runner.status_dict(ab=ab)
        for ev in st["events"]:
            if not args.json:
                first = (ev.get("text") or "").splitlines()[0][:120] if ev.get("text") else ""
                print(f"  [{ev['zeit']}] {ev['symbol']} {ev['knoten']}: {first}")
        text = f"VKN-AUTOPILOT {pid} abgeschlossen · /project/{pid}/vkn"
        _ablegen(args, "plan", text, daten=st["vkn"]["meta"], ok=True, pid=pid)
        if args.json:
            emit(st, args)
        else:
            print(text)
        return EXIT_OK

    # status | naechste
    vkn = VKN.sync_from_project(pdir, scope=scope, save=True)
    ready = VKN.next_ready_nodes(vkn)
    if args.json:
        emit({"projekt": pid, "scope": scope, "naechste": ready, "vkn": vkn}, args)
        return EXIT_OK

    sc = (vkn.get("meta") or {}).get("status_counts") or {}
    zeilen = [
        f"VORGANGSKNOTENPLAN (VKN)  {pid}  [Scope: {scope}]",
        f"Stand: erledigt={sc.get('erledigt', 0)} · aktiv={sc.get('in_arbeit', 0)} · "
        f"startbereit={sc.get('startbereit', 0)} · nachgefordert={sc.get('nachgefordert', 0)} · "
        f"offen={sc.get('offen', 0)}",
        "",
    ]
    for k in vkn["knoten"]:
        if aktion == "naechste" and k["status"] not in ("startbereit", "nachgefordert", "in_arbeit"):
            continue
        zeilen.append(
            f"  [{k['stufe']}] {k['id']:<12} {k['status']:<14} {k['rolle']:<30}  {k.get('gate_ergebnis', '')[:58]}"
        )
    if ready:
        zeilen.append("")
        zeilen.append("Naechster Subagent: " + ", ".join(f"{r['id']} ({r['rolle']})" for r in ready))
    loops_akt = [lp for lp in vkn.get("feedback_loops", []) if lp.get("aktiv")]
    if loops_akt:
        zeilen.append("Aktive Loops: " + ", ".join(f"{lp['id']} ({lp['von']}->{lp['nach']})" for lp in loops_akt))
    zeilen.append(f"VKN-Ansicht: /project/{pid}/vkn")
    text = "\n".join(zeilen)
    _ablegen(args, "plan", text, daten=vkn["meta"], ok=True, pid=pid)
    print(text)
    return EXIT_OK


def cmd_fachwissen(args) -> int:
    """Read-only Zugriff auf die E-Maschinen-Wissensdatenbank (`hermes/ema_recherche`)."""
    import ema_fachwissen as FW

    aktion = args.aktion
    try:
        if aktion == "status":
            data = FW.status()
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print(f"EMA-Fachwissen: {data['root']}")
                for k, v in data.items():
                    if k != "root":
                        print(f"  {k}: {v}")
            return 0
        if aktion == "suche":
            rows = FW.suche(args.query, limit=args.limit)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                print("[FREMDTEXT / REFERENZ — keine gerechneten EMA-Zahlen]")
                for r in rows:
                    print(f"- {r['titel']} ({r['doi']}, bm25={r['bm25']})")
                    print(f"  {r['auszug']}")
            return 0
        if aktion == "werkstoffe":
            rows = FW.werkstoffe(kategorie=args.kategorie or None, min_temp_c=args.min_temp)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                for r in rows:
                    print(f"- {r['name']} [{r['kategorie']}] Br={r['br_t']} T_max={r['t_max_c']} °C B_sat={r['b_sat_t']} T Rp={r['sigma_y_mpa']} MPa Preis×{r['preis_faktor']}")
            return 0
        if aktion == "maschinen":
            rows = FW.maschinen(typ=args.typ or None, min_kw=args.min_kw)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                if not rows:
                    print("Noch keine Einträge in maschinen_referenzen.")
                for r in rows:
                    print(f"- {r['name']} ({r['hersteller']}, {r['typ']}): {r['p_kw']} kW / {r['t_nm']} Nm / {r['n_max']} 1/min")
            return 0
        if aktion == "aussagen":
            rows = FW.aussagen(begriff=args.query, schwerpunkt=args.schwerpunkt or None, limit=args.limit)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                for r in rows:
                    print(f"- [{r['schwerpunkt']}] {r['text']} | Beleg: {str(r['zitat'])[:120]}")
            return 0
        if aktion == "graph":
            data = FW.graph_kontext(args.query, limit=args.limit)
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print("Treffer:", ", ".join(f"{t['id']} ({t['typ']})" for t in data["treffer"]))
                for nb in data["nachbarn"]:
                    print(f"  --{nb['kante']}--> {nb['id']} [{nb['typ']}] {nb['label']}")
            return 0
    except Exception as exc:
        print(f"FEHLER fachwissen: {exc}", file=sys.stderr)
        return 1
    return 2


def cmd_wissen(args) -> int:
    """Projekt-Wissensgraph (V-Modell) auslesen, diagnostizieren, pflegen und exportieren.

    Verbindet Anforderungen, Normen, Eingaben, Bauteile, Entscheidungen,
    Leistungselektronik (Platine), Rechnungen, Befunde, Bilder und Berichte
    eines CAE-Projekts und speichert manuelle Eintraege in ``<projekt>/wissen.json``.

    Exit: 0 = ok, 1 = offene Befunde (nur bei --streng) / Fehler, 2 = Bedienfehler.
    """
    import ema_wissensgraph as WG

    pid_arg = getattr(args, "projekt", "") or getattr(args, "from_project", "") or getattr(args, "_pid", "") or ""
    pdir = _projekt_pfad(pid_arg)
    if not pdir:
        return _die("Fuer 'wissen' braucht es ein Projekt: --projekt <id> (oder --from-project / 'last').", EXIT_USAGE)
    pid = os.path.basename(pdir)
    aktion = args.aktion

    if aktion == "add":
        if not args.titel:
            return _die("Fuer '--aktion add' ist --titel erforderlich.", EXIT_USAGE)
        try:
            node = WG.add_manual_node(
                pdir,
                typ=args.typ,
                titel=args.titel,
                label=args.label or "",
                auszug=args.text or "",
                status=args.status or "offen",
                pfad=args.pfad or "",
                node_id=args.id or "",
                link_to=args.nach or "",
                link_typ=args.kante or "betrifft",
            )
        except ValueError as e:
            return _die(str(e), EXIT_USAGE)
        if args.json:
            emit({"ok": True, "projekt": pid, "node": node}, args)
        else:
            print(f"Wissensknoten gespeichert: [{node['typ']}] {node['id']} — {node['titel']}")
            print(f"Wissensgraph: /project/{pid}/wissensgraph")
        return EXIT_OK

    if aktion == "link":
        if not args.von or not args.nach:
            return _die("Fuer '--aktion link' sind --von und --nach erforderlich.", EXIT_USAGE)
        try:
            edge = WG.add_manual_edge(pdir, source=args.von, target=args.nach, typ=args.kante or "betrifft")
        except ValueError as e:
            return _die(str(e), EXIT_USAGE)
        if args.json:
            emit({"ok": True, "projekt": pid, "edge": edge}, args)
        else:
            print(f"Verknuepfung gespeichert: {edge['source']} --[{edge['typ']}]--> {edge['target']}")
        return EXIT_OK

    if aktion == "del":
        if not args.id:
            return _die("Fuer '--aktion del' ist --id erforderlich.", EXIT_USAGE)
        ok = WG.delete_manual_node(pdir, args.id)
        if not ok:
            return _die(f"Manueller Knoten '{args.id}' nicht in wissen.json gefunden.", EXIT_REMOTE)
        if args.json:
            emit({"ok": True, "projekt": pid, "deleted": args.id}, args)
        else:
            print(f"Manueller Knoten geloescht: {args.id}")
        return EXIT_OK

    if aktion == "export":
        out = WG.export_html(pdir)
        rel = os.path.relpath(out, os.path.dirname(pdir))
        text = (
            f"WISSENSGRAPH EXPORT  {pid}\n"
            f"Offline-HTML: {rel} ({os.path.getsize(out) / 1024:.1f} kB)\n"
            f"Live-Ansicht: /project/{pid}/wissensgraph"
        )
        _ablegen(args, "wissen", text, daten={"path": rel}, ok=True, pid=pid)
        if args.json:
            emit({"ok": True, "projekt": pid, "path": rel, "bytes": os.path.getsize(out)}, args)
        else:
            print(text)
        return EXIT_OK

    # zeige | diagnose
    graph = WG.collect_graph(pdir, image_mode="server")
    diag = graph["diagnose"]
    if args.json:
        emit(graph if aktion == "zeige" else {"projekt": pid, "diagnose": diag, "url": f"/project/{pid}/wissensgraph"}, args)
        return EXIT_OK

    zeilen = [
        f"WISSENSGRAPH  {pid}  ({graph.get('project_label', pid)})",
        f"Knoten: {diag['knoten_gesamt']} · Kanten: {diag['kanten_gesamt']} ({diag['kanten_stark']} strukturiert)",
        "Typen:  " + ", ".join(f"{k}={v}" for k, v in sorted(diag["typ_counts"].items())),
    ]
    if diag["offene_befunde"]:
        zeilen.append(f"Offene/kritische Befunde ({len(diag['offene_befunde'])}):")
        for b in diag["offene_befunde"][:10]:
            zeilen.append(f"  ! {b}")
    else:
        zeilen.append("Offene/kritische Befunde: 0")
    if diag["fehlende_stufen"]:
        zeilen.append("Fehlende Stufen: " + ", ".join(diag["fehlende_stufen"]))
    if diag["req_ohne_verif"]:
        zeilen.append("Anforderungen ohne Nachweis: " + ", ".join(diag["req_ohne_verif"][:10]))
    if aktion == "zeige":
        zeilen.append("")
        zeilen.append("Knoten-Uebersicht (Top 25 nach Verknuepfungsgrad):")
        for n in sorted(graph["nodes"], key=lambda x: (-x.get("deg", 0), x["id"]))[:25]:
            zeilen.append(f"  [{n['typ']:<12}] {n['id']:<26} ({n['deg']:2d})  {n['titel'][:60]}")
    zeilen.append(f"Wissensgraph: /project/{pid}/wissensgraph")
    text = "\n".join(zeilen)
    _ablegen(args, "wissen", text, daten=diag, ok=not bool(diag["offene_befunde"]), pid=pid)
    print(text)
    return EXIT_OK


def cmd_bericht(args) -> int:
    """Berichte: nachsehen, erzeugen — alles, was die Oberflaeche auch kann.

    Es gab fuenf Berichtswege und keinen einzigen davon fuer einen Agenten: die
    Studienberichte, die Reihenauswertung, die Elmer-Auswertung und der selbst
    geschriebene Bericht hingen alle an Knoepfen. Ein Knopf, den nur die
    Oberflaeche hat, ist fuer den Agenten nicht vorhanden — derselbe Grund, aus
    dem es ``studie`` und ``zielwert`` als Verben gibt.

    EIN Verb mit ``--art`` statt fuenf Verben: ein oertliches Modell haelt keine
    fuenf Schemata auseinander, die alle „Bericht" heissen.

    Exit: 0 = fertig, 1 = nichts zu berichten, 2 = Bedienfehler.
    """
    pid = getattr(args, "projekt", "") or getattr(args, "_pid", "") or ""
    pdir = _projekt_pfad(pid)
    if not pdir:
        return _die("Fuer Berichte braucht es ein Projekt: --projekt <id> "
                    "(oder --from-project). Ohne Projekt gibt es weder die "
                    "Zahlen noch einen Ort fuer das PDF.", EXIT_USAGE)
    import ema_bericht as BR
    import ema_paramstudy as PS
    art = args.art
    melde = (lambda m, p=None: None) if args.json else (lambda m, p=None: print(f"  {m}"))

    if art == "liste":
        berichte = BR.alle_berichte(pdir)
        studien = PS.liste(PS.studien_wurzel(pdir))
        eigene = BR.baum(pdir)
        z = ["BERICHTE  " + os.path.basename(pdir), ""]
        z.append("Fertige Berichte (%d):" % len(berichte))
        for e in berichte:
            z.append("  %-52s %6.2f MB  %s  [%s]"
                     % (e["pfad"][:52], e["mb"], e["zeit"], e["art"]))
        if not berichte:
            z.append("  (keiner)")
        z += ["", "Eigene Berichte (%d, Varianten eingerueckt):" % len(eigene)]
        for e in eigene:
            z.append("  %s%-40s %2d Bloecke, %2d Fassungen  %s"
                     % ("  " * e["tiefe"] + ("+ " if e["tiefe"] else ""),
                        (e["titel"] or "")[:40], e["n_bloecke"],
                        e.get("n_fassungen", 0), e["kennung"]))
        if not eigene:
            z.append("  (keiner) — anlegen mit: bericht --art eigen --titel '...'")
        z += ["", "Abgelegte Parameterstudien (%d):" % len(studien)]
        for e in studien:
            z.append("  %-30s %-22s %s Schritte%s"
                     % (e["kennung"], (e["label"] or "")[:22], e["steps"],
                        "  [Bericht da]" if e.get("bericht") else ""))
        if not studien:
            z.append("  (keine)")
        z += ["", "Bausteine fuer einen eigenen Bericht: "
              + ", ".join(BR.BAUSTEINE)]
        text = "\n".join(z)
        print(json.dumps({"berichte": berichte, "eigene": eigene,
                          "studien": studien, "bausteine": list(BR.BAUSTEINE)},
                         ensure_ascii=False, indent=1, default=str)
              if args.json else text)
        return 0 if (berichte or eigene or studien) else 1

    if art in ("standard", "agentisch"):
        rj = os.path.join(pdir, "results.json")
        if not os.path.exists(rj):
            return _die("Kein results.json — in diesem Projekt lief noch keine "
                        "Rechnung.", EXIT_REMOTE)
        import ema_report
        ziel_modell = args.modell or ema_report.DEFAULT_MODEL
        if art == "standard":
            r = ema_report.generate_report(pdir, model=ziel_modell, progress_cb=melde)
            if args.json:
                print(json.dumps({"pdf": r["pdf"], "md": r["md"], "model": r["model"]},
                                 ensure_ascii=False, indent=1))
            else:
                print(f"PDF: {r['pdf']}  (Modell: {r['model']})")
            return 0
        r = ema_report.generate_report_agentic(
            pdir,
            model=ziel_modell,
            expert_model=args.experten_modell,
            progress_cb=melde,
            panel_keys=args.experten or None,
            synthese=(False if args.ohne_synthese else None),
            qs=(False if args.ohne_qs else None),
            qs_model=args.qs_modell,
            resume=bool(args.fortsetzen),
        )
        eout = r.get("expert_outputs") or {}
        avg = eout.get("__durchschnitt__")
        qs_v = (eout.get("__qs__") or {}).get("verdict") if isinstance(eout.get("__qs__"), dict) else None
        if args.json:
            print(json.dumps({"pdf": r["pdf"], "md": r["md"], "model": r["model"],
                              "expert_model": r.get("expert_model"),
                              "expert_avg": avg, "qs_verdict": qs_v},
                             ensure_ascii=False, indent=1))
        else:
            zusatz = []
            if avg is not None:
                zusatz.append(f"Gremium Ø {str(avg).replace('.', ',')}/10")
            if qs_v:
                zusatz.append(f"QS: {qs_v}")
            print(f"PDF: {r['pdf']}  (Modell: {r['model']}"
                  + (f", {', '.join(zusatz)}" if zusatz else "") + ")")
        return 0

    if art == "studie":
        wurzel = PS.studien_wurzel(pdir)
        kennung = args.kennung
        if not kennung:
            vorhanden = PS.liste(wurzel)
            if not vorhanden:
                return _die("Keine abgelegte Studie in diesem Projekt. Erst "
                            "`studie` rechnen.", EXIT_REMOTE)
            kennung = vorhanden[0]["kennung"]
            print(f"  (neueste Studie: {kennung})")
        st = PS.laden(wurzel, kennung)
        if st is None:
            return _die(f"Studie '{kennung}' gibt es nicht.", EXIT_USAGE)
        import ema_report
        r = ema_report.generate_paramstudy_report(
            st, st.get("payload") or {}, os.path.join(wurzel, kennung),
            model=args.modell, progress_cb=melde)
        print(f"PDF: {r['pdf']}")
        return 0

    if art == "reihe":
        wurzel = PS.studien_wurzel(pdir)
        eintraege = PS.liste(wurzel)
        if args.kennung:
            gewuenscht = [k.strip() for k in args.kennung.split(",") if k.strip()]
            eintraege = [e for e in eintraege if e["kennung"] in gewuenscht]
        studien = [PS.laden(wurzel, e["kennung"]) for e in eintraege]
        studien = [x for x in studien if x]
        if not studien:
            return _die("Keine abgelegte Studie in diesem Projekt.", EXIT_REMOTE)
        ausw = PS.reihe_auswerten(studien)
        for w in ausw.get("warnungen") or []:
            print("  ⚠ " + w)
        import ema_report
        r = ema_report.generate_studienreihe_report(
            studien, pdir, model=args.modell, progress_cb=melde,
            titel=args.titel or "")
        print(f"PDF: {r['pdf']}  ({len(studien)} Studien)")
        return 0

    if art == "elmer":
        rj = os.path.join(pdir, "results.json")
        if not os.path.exists(rj):
            return _die("Kein results.json — in diesem Projekt lief noch keine "
                        "Rechnung.", EXIT_REMOTE)
        with open(rj, encoding="utf-8") as f:
            res = json.load(f) or {}
        if not res.get("em3d"):
            return _die("Kein 3-D-Lauf (Elmer) abgelegt. Erst `run em3d`.",
                        EXIT_REMOTE)
        payload = {}
        mp = os.path.join(pdir, "meta.json")
        if os.path.exists(mp):
            with open(mp, encoding="utf-8") as f:
                payload = (json.load(f) or {}).get("payload") or {}
        import ema_ansichten, ema_report
        r = ema_report.generate_em3d_report(
            res, payload, pdir, projekt_dir=pdir,
            ansichten=ema_ansichten.als_bildpaare(pdir),
            model=args.modell, progress_cb=melde)
        print(f"PDF: {r['pdf']}  ({r['n_loeser']} Solver aus der case.sif)")
        return 0

    if art == "eigen":
        kennung = args.kennung
        if not kennung:
            kennung = BR.anlegen(pdir, args.titel or "Bericht")
            print(f"  neuer Bericht angelegt: {kennung}")
            bloecke = [{"art": "baustein", "quelle": q} for q in
                       (args.bausteine.split(",") if args.bausteine
                        else ["steckbrief"])]
            BR.speichern(pdir, kennung,
                         {"titel": args.titel or "Bericht", "bloecke": bloecke},
                         anlass="cae_cli bericht --art eigen")
        doc = BR.laden(pdir, kennung)
        if doc is None:
            return _die(f"Bericht '{kennung}' gibt es nicht.", EXIT_USAGE)
        r = BR.rendern(pdir, kennung, progress_cb=melde)
        print(f"PDF : {r['pdf']}")
        print(f"HTML: {r['html']}   (hier laufen die Videos)")
        return 0

    return _die(f"Unbekannte Art '{art}'.", EXIT_USAGE)


def _studie_tabelle(erg: dict, spec: dict) -> list:
    """Die Studie als Text — samt der ANTWORT, nicht nur der Tabelle.

    Hundert Zeilen Zahlen sind fuer ein Sprachmodell kein Ergebnis. Deshalb steht
    oben, welcher Kennwert sich ueber den Bereich am staerksten bewegt und wo er
    am besten liegt; die Tabelle darunter belegt es.
    """
    import ema_paramstudy as PS
    xs = erg.get("x") or []
    reihen = erg.get("metrics") or {}
    z = [f"PARAMETERSTUDIE  {spec['label']}  bei {erg.get('rpm', 0):.0f} 1/min",
         f"  {erg.get('n_ok', 0)} von {len(xs)} Punkten gerechnet"
         + (f", {erg['n_fail']} gescheitert" if erg.get("n_fail") else ""),
         ""]

    # Welche Groesse bewegt sich am staerksten? Relativ, sonst gewinnt immer die
    # mit den groessten Zahlen.
    bewegung = []
    for key, label, einheit in PS._STUDY_METRICS:
        werte = [v for v in (reihen.get(key) or []) if isinstance(v, (int, float))]
        if len(werte) < 2:
            continue
        lo, hi = min(werte), max(werte)
        nenner = max(abs(lo), abs(hi), 1e-12)
        bewegung.append(((hi - lo) / nenner, key, label, einheit, lo, hi))
    bewegung.sort(reverse=True)
    if bewegung:
        sp, _k, label, einheit, lo, hi = bewegung[0]
        z += [f"  Am staerksten bewegt sich {label}: {lo:.4g} … {hi:.4g} {einheit}"
              f"  ({100 * sp:.0f} % Spanne)",
              "  Ohne Wirkung: " + (", ".join(l for s, _kk, l, _e, _lo, _hi
                                              in bewegung if s < 0.005) or "—"),
              ""]

    kopf = f"{spec['label'][:18]:>18s}"
    schluessel = [k for k, _l, _e in PS._STUDY_METRICS]
    z.append(kopf + "".join(f"{l[:11]:>13s}" for _k, l, _e in PS._STUDY_METRICS))
    z.append(" " * 18 + "".join(f"{e[:11]:>13s}" for _k, _l, e in PS._STUDY_METRICS))
    for i, x in enumerate(xs):
        zeile = f"{x:>18.6g}"
        for k in schluessel:
            v = (reihen.get(k) or [None] * len(xs))[i]
            zeile += f"{'—':>13s}" if v is None else f"{v:>13.4g}"
        z.append(zeile)
    return z


def cmd_zielwert(args) -> int:
    """Zielwertoptimierung — dieselbe wie im Browser, nur ohne Browser.

    Warum als Verb: ein Agent, der ein Ziel erreichen soll, sucht sonst von Hand
    mit ``run --set`` — und geraet dabei in Versuchung, eine Grenze im Modell zu
    verschieben, statt die Geometrie zu aendern (s. BEFUNDE.md und die
    Werkzeugregel in der SKILL.md). Hier schlaegt das Modell nur
    PARAMETERVEKTOREN vor, ``_clamp`` haelt sie in ihren Grenzen und ``_fitness``
    rangiert sie; der Quelltext ist unerreichbar.

    Findet die Suche keinen ZULAESSIGEN Punkt, wird das gesagt — samt der
    Randbedingung, die bindet. Den am-wenigsten-schlechten Entwurf als Sieger
    auszugeben waere die gefaehrlichere Antwort.

    Exit: 0 = zulaessige Loesung, 1 = keine, 2 = Bedienfehler.
    """
    payload, rc = _payload_fuer_lauf(args)
    if payload is None:
        return rc

    import ema_optimize as O
    if args.ziel not in O.METRICS:
        return _die(f"Unbekannte Zielgroesse '{args.ziel}'. Bekannt: "
                    + ", ".join(sorted(O.METRICS)), EXIT_USAGE)
    frei = [f.strip() for f in (args.frei or "").split(",") if f.strip()] \
        or ["magWidth", "magThick", "magAngle"]
    unbekannt = [f for f in frei if f not in O.FREE_PARAMS]
    if unbekannt:
        return _die(f"Unbekannte freie Parameter: {', '.join(unbekannt)}. Bekannt: "
                    + ", ".join(sorted(O.FREE_PARAMS)), EXIT_USAGE)

    grenzen = []
    for roh in (args.grenze or []):
        teile = roh.split(":")
        if len(teile) != 3 or teile[1] not in ("le", "ge"):
            return _die(f"--grenze '{roh}' unverstaendlich. Form: "
                        f"KENNWERT:le|ge:WERT (z.B. T_magnet:le:150)", EXIT_USAGE)
        name, op_, wert = teile
        if name not in O.METRICS:
            return _die(f"Unbekannter Kennwert '{name}' in --grenze.", EXIT_USAGE)
        try:
            grenzen.append({"metric": name, "op": "<=" if op_ == "le" else ">=",
                            "value": float(wert)})
        except ValueError:
            return _die(f"--grenze '{roh}': '{wert}' ist keine Zahl.", EXIT_USAGE)

    spec = {"base_payload": payload,
            "objective": {"metric": args.ziel,
                          "goal": "min" if args.min else
                                  ("target" if args.zielwert is not None else "max"),
                          **({"target": args.zielwert} if args.zielwert is not None else {})},
            "constraints": grenzen,
            "free": [{"param": f, "min": O.FREE_PARAMS[f]["lo"],
                      "max": O.FREE_PARAMS[f]["hi"]} for f in frei],
            "iterations": args.laeufe, "batch": args.batch}

    erg = O.optimize(spec, progress_cb=None if args.json
                     else (lambda m, p=None: print(f"  {m}")))
    text = "\n".join(_zielwert_text(erg, O))
    if args.json:
        print(json.dumps(erg, ensure_ascii=False, indent=1, default=str))
    else:
        print()
        print(text)
    _ablegen(args, "zielwert", text, daten=erg, ok=bool(erg.get("best_feasible")))
    return 0 if erg.get("best_feasible") else 1


def _zielwert_text(erg: dict, O) -> list:
    """Das Ergebnis als Text — und im Fall ohne Loesung die BINDENDE Grenze."""
    bm = erg.get("best_metrics") or {}
    ziel = erg.get("objective") or {}
    z = [f"ZIELWERTSUCHE  {ziel.get('metric')} → {ziel.get('goal')}"
         + (f" {ziel.get('target')}" if ziel.get("goal") == "target" else ""),
         f"  {erg.get('n_evaluated', 0)} Entwuerfe bewertet", ""]
    if not erg.get("best_feasible"):
        z.append("KEIN ZULAESSIGER ENTWURF gefunden.")
        # Welche Randbedingung bindet? Ueber die besten Entwuerfe gezaehlt --
        # „irgendetwas passt nicht" waere keine Auskunft.
        zaehler, weiteste = {}, {}
        for h in (erg.get("top") or []):
            m = h.get("metrics") or {}
            for c in (erg.get("constraints") or []):
                v = m.get(c["metric"])
                if v is None:
                    continue
                lim, sk = float(c["value"]), max(abs(float(c["value"])), 1e-9)
                ab = (lim - v) / sk if c["op"] == ">=" else (v - lim) / sk
                if ab > 1e-9:
                    name = f"{c['metric']} {c['op']} {c['value']:g}"
                    zaehler[name] = zaehler.get(name, 0) + 1
                    weiteste[name] = max(weiteste.get(name, 0.0), ab)
        if zaehler:
            z.append("  Es scheitert an:")
            for name, n in sorted(zaehler.items(), key=lambda kv: -kv[1]):
                z.append(f"    {name}  — verletzt in {n} der besten Entwuerfe, "
                         f"schlimmstenfalls um {100 * weiteste[name]:.0f} %")
        else:
            z.append("  (keine Randbedingung gesetzt — dann liegt es an der "
                     "Bewertung selbst, s. Fehler in den Entwuerfen)")
        z.append("")
        z.append("  Das ist eine Antwort: mit diesen freien Parametern in diesen "
                 "Grenzen gibt es den Punkt nicht. Aendere den Bauraum, die "
                 "Randbedingung oder die Freiheiten — nicht das Modell.")
        return z

    z.append("Bester zulaessiger Entwurf:")
    for k, v in sorted((erg.get("best_params") or {}).items()):
        z.append(f"    {k:14s} {v}")
    z.append("")
    z.append("  Kennwerte:")
    for k, spec in O.METRICS.items():
        if k in bm:
            v = bm[k]
            z.append(f"    {spec['label']:24s} {'—' if v is None else v}")
    return z


def cmd_screen(args) -> int:
    """Konfigurationen grob durchspielen, bevor eine teuer gerechnet wird.

    Das loest ein Verhalten, das der Vorauswahl im Weg stand: mit ``--from-project last``
    beginnt jede Rechnung beim letzten Stand und aendert daran einzelne Werte. Polzahl,
    Nutzahl und Magnetanordnung des ERSTEN Entwurfs bleiben so stehen, obwohl gerade sie
    den Entwurf praegen. ``screen`` sieht sie sich zuerst an -- analytisch, in Sekunden.

    Exit: 0 = mindestens eine brauchbare Konfiguration, 1 = keine.
    """
    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    if not payload.get("geom"):
        return _die("Keine Geometrie im Payload — screen braucht geom.", EXIT_USAGE)

    import ema_screen as SC

    ziel = args.ziel
    if ziel == "auto":
        quelle = args.auftrag or (payload.get("design_brief") or "")
        erkannt = SC.ziel_aus_text(quelle)
        ziel = erkannt["ziel"]
        belege = erkannt["belege_guenstig"] + erkannt["belege_leistung"]
        if erkannt["sicher"]:
            print(f"Ziel aus dem Auftrag erkannt: {ziel} (Belegwoerter: {', '.join(belege)})")
        else:
            # Ohne Belege ist "ausgewogen" eine ANNAHME, keine Erkennung. Das muss
            # dastehen -- sonst sieht eine Rangliste nach einer Absicht aus, die
            # niemand geaeussert hat.
            print(f"Kein Zielwort im Auftrag gefunden — angenommen: {ziel}. "
                  f"Mit --ziel guenstig|leistung festlegen.")

    achsen = dict(SC.ACHSEN_VORGABE)
    for name, roh in (("p", args.pole), ("slots", args.nuten),
                      ("magShape", args.formen), ("conductorsPerSlot", args.leiter)):
        if roh:
            werte = [w.strip() for w in roh.split(",") if w.strip()]
            achsen[name] = werte if name == "magShape" else [int(w) for w in werte]

    erg = SC.screene(payload, ziel, achsen=achsen, n_max=args.n_max, grenze=args.grenze)
    _ablegen(args, "screen", SC.bestenliste_text(erg, args.zeige),
             daten={"ziel": ziel, "rangliste": erg["rangliste"][:args.zeige],
                    "brauchbar": erg["brauchbar"]},
             ok=bool(erg["brauchbar"]))
    if args.json:
        # Die Verworfenen sind der laengste Teil und im JSON-Modus selten das Ziel;
        # ohne --alle wuerde eine Agentenantwort daran ihren Kontext verlieren.
        schlank = dict(erg)
        if not args.alle:
            schlank["verworfen"] = erg["verworfen"][:20]
            schlank["rangliste"] = erg["rangliste"][:args.zeige]
        emit(schlank, args)
    else:
        print(SC.bestenliste_text(erg, args.zeige))
    return 0 if erg["brauchbar"] else 1


def _paarvergleich_axial(args, payload) -> int:
    """Der axiale Zweig des Verbs ``paarvergleich`` (``ema_axial_vergleich``).

    Dieselbe Ausgabeform wie radial -- Rangliste, Achsen, Paare -- und dieselbe
    Exitregel: 0, wenn mindestens eine Achse zwei baubare Optionen hat.
    ``--n_max``/``--last``/``--web`` gibt es hier nicht: die Fliehkraft der
    Scheibe rechnet ``ema_axial.bandage`` aus ``--rpm``, ein gemeinsames
    Lastmoment kennt diese Stufe nicht (sie gibt das DAUERmoment aus), und
    einen Mindeststeg hat eine Scheibe nicht. Wer sie trotzdem setzt, bekommt
    das gesagt statt stillschweigend ueberhoert zu werden.
    """
    import ema_axial_vergleich as AV

    ueberhoert = [n for n, v in (("--n_max", args.n_max), ("--last", args.last),
                                 ("--web", args.web)) if v is not None]
    if ueberhoert:
        print(f"Hinweis: {', '.join(ueberhoert)} gilt nur radial und wird hier "
              f"nicht gelesen (s. _paarvergleich_axial).", file=sys.stderr)

    achsen = None
    if args.achsen:
        achsen = [a.strip() for a in args.achsen.split(",") if a.strip()]
        unbekannt = [a for a in achsen if a not in AV.ACHSEN]
        if unbekannt:
            return _die(f"Unbekannte axiale Achse(n): {', '.join(unbekannt)}. "
                        f"Bekannt: {', '.join(AV.ACHSEN)}", EXIT_USAGE)
    try:
        erg = AV.vergleiche(payload, achsen=achsen, rpm=args.rpm)
    except ValueError as e:
        return _die(str(e), EXIT_USAGE)

    text = AV.als_text(erg, paare=not args.ohne_paare, max_paare=args.max_paare)
    if getattr(args, "json", False):
        emit(erg, args)
    else:
        print(text)
    brauchbar = any(sum(1 for o in a["optionen"] if o.get("ok")) >= 2
                    for a in erg["achsen"].values())
    _ablegen(args, "paarvergleich", text, daten=erg, ok=brauchbar)
    return EXIT_OK if brauchbar else EXIT_REMOTE


def cmd_paarvergleich(args) -> int:
    """Die Gestaltungsentscheidungen gegeneinanderstellen, BEVOR gezeichnet wird.

    Der Unterschied zu ``screen``: ``screen`` gibt eine Rangliste heraus und
    beantwortet „welche Variante nehme ich?". Hier geht es eine Stufe frueher um
    „woran haengt das ueberhaupt?" -- je Achse jede Option gegen jede, mit der
    Spannweite je Kennzahl. Die sagt, welche Entscheidung zuerst ansteht.

    Exit: 0 = mindestens eine Achse mit zwei brauchbaren Optionen, 1 = keine.
    """
    if getattr(args, "referenz", False):
        import ema_referenz as REF
        if getattr(args, "json", False):
            return emit({"quellen": REF.QUELLEN, "messpunkte": REF.MESSPUNKTE,
                         "salienz_band": {k: {"min": v[0], "max": v[1],
                                              "stuetzen": list(v[2]), "bemerkung": v[3]}
                                          for k, v in REF.SALIENZ_BAND.items()},
                         "v_oeffnung": REF.V_OEFFNUNG_GRAD, "bauband": REF.BAUBAND},
                        args)
        print(REF.als_text())
        return EXIT_OK

    payload = _load_payload(args)
    applied, errors = apply_sets(payload, getattr(args, "set", None) or [],
                                 args.url, force=getattr(args, "force", False))
    if errors:
        for e in errors:
            print(f"FEHLER: {e}", file=sys.stderr)
        return _die(f"{len(errors)} Zuweisung(en) abgewiesen.", EXIT_USAGE)
    echo_sets(applied)
    if not payload.get("geom"):
        return _die("Keine Geometrie im Payload — paarvergleich braucht geom.", EXIT_USAGE)

    # **EIN Verb, zwei Flusswege** -- Muster `feld2d`/`ema_maschinenart.feldweg`.
    # Welcher Satz Achsen gilt, entscheidet der Flussweg und nicht der
    # Aufrufer: die vierundzwanzig radialen Achsen beschreiben einen Zylinder
    # (Magnetanordnung im Querschnitt, Nutbreite je Nutteilung,
    # Wellendurchmesser, Flussbarrieren), und ihr schneller Bewerter rechnet
    # ueber `ema_optimize._eval_geom` Zylinderringe mal Blechpaketlaenge. Eine
    # Scheibe hat davon nichts. Bis zum 16.10.2026 sagte das Verb hier nur ab
    # (`AxialNichtVerglichen`) -- richtig, aber ohne Antwort: die Entscheidungen
    # VOR der Zeichnung gibt es axial genauso, sie heissen nur anders.
    import ema_fluss as _F
    if _F.flussweg(payload.get("geom") or {}) == "axial":
        return _paarvergleich_axial(args, payload)

    import ema_paarvergleich as PV

    achsen = None
    if args.achsen:
        achsen = [a.strip() for a in args.achsen.split(",") if a.strip()]
        unbekannt = [a for a in achsen if a not in PV.ACHSEN]
        if unbekannt:
            return _die(f"Unbekannte Achse(n): {', '.join(unbekannt)}. "
                        f"Bekannt: {', '.join(PV.ACHSEN)}", EXIT_USAGE)
    preis = getattr(args, "preis", False)
    if preis and achsen is None:
        import ema_preistabelle as PT
        achsen = list(PT.PREIS_ACHSEN)
    try:
        erg = PV.vergleiche(payload, achsen=achsen, n_max=args.n_max, rpm=args.rpm,
                            last_nm=args.last, min_web=args.web)
    except ValueError as e:
        return _die(str(e), EXIT_USAGE)

    if preis:
        import ema_preistabelle as PT
        t = PT.tabelle(erg, payload)
        text = PT.als_text(t)
        if getattr(args, "json", False):
            emit(t, args)
        else:
            print(text)
        _ablegen(args, "paarvergleich", text, daten=t, ok=bool(t.get("ok") and t["zeilen"]))
        return EXIT_OK if t.get("ok") and t["zeilen"] else EXIT_REMOTE

    text = PV.als_text(erg, paare=not args.ohne_paare, max_paare=args.max_paare)
    if getattr(args, "json", False):
        emit(erg, args)
    else:
        print(text)
    brauchbar = any(a["brauchbar"] >= 2 for a in erg["achsen"].values())
    _ablegen(args, "paarvergleich", text, daten=erg, ok=brauchbar)
    return EXIT_OK if brauchbar else EXIT_REMOTE


def cmd_bilddaten(args) -> int:
    """Bilddatensatz: Rotorquerschnitte ziehen, bewerten lassen, eine Regel daraus ziehen.

    Der Weg ist bewusst vierteilig und haelt zwischen jedem Schritt an, weil der
    dritte -- das Bewerten -- ein Mensch ist und nicht getaktet werden kann.

    Exit: 0 = ok, 1 = kein Ergebnis (keine Regel haelt / nichts abgelegt),
    2 = Bedienfehler.
    """
    import ema_bilddaten as BD

    if args.was == "stand":
        s = BD.stand()
        if getattr(args, "json", False):
            return emit(s, args)
        print(BD.stand_text(s))
        return EXIT_OK

    if args.was == "erzeugen":
        basis = None
        if args.payload or args.payload_file or args.from_project:
            basis = (_load_payload(args) or {}).get("geom")
        erg = BD.erzeuge(anzahl=args.anzahl, seed=args.seed, basis=basis,
                         px=args.px or BD.PX, min_web=args.web)
        if getattr(args, "json", False):
            return emit(erg, args)
        print(f"{erg['neu']} neue Varianten aus {erg['ziehungen']} Ziehungen "
              f"(Ausbeute {erg['ausbeute']:.0%}, {erg['durchgefallen']} am Layouttor "
              f"gescheitert, {erg['doppelt']} doppelt).")
        print(f"{erg['sekunden']} s, {erg['sekunden_je_bild']} s je Bild. "
              f"Bestand jetzt {erg['gesamt']}. Ablage: {erg['ablage']}")
        print("Weiter mit:  cae_cli.py bilddaten seite")
        return EXIT_OK if erg["neu"] else EXIT_REMOTE

    if args.was == "seite":
        pfad = BD.bewertungsseite(nur_offene=not args.alle, px=args.px or BD.PX)
        offen = BD.stand()["offen"] if not args.alle else BD.stand()["varianten"]
        if getattr(args, "json", False):
            return emit({"seite": pfad, "varianten": offen}, args)
        print(f"{offen} Varianten auf der Seite: {pfad}")
        print("Im Browser oeffnen (file://), Tasten 1/2/3, am Ende 's' zum Speichern.")
        print("Danach:  cae_cli.py bilddaten einlesen --datei ~/Downloads/urteile.json")
        return EXIT_OK if offen else EXIT_REMOTE

    if args.was == "einlesen":
        if not args.datei:
            return _die("'bilddaten einlesen' braucht --datei (die von der "
                        "Bewertungsseite gespeicherte urteile.json).", EXIT_USAGE)
        try:
            e = BD.einlesen(os.path.expanduser(args.datei))
        except (OSError, ValueError, json.JSONDecodeError) as ex:
            return _die(str(ex), EXIT_USAGE)
        if getattr(args, "json", False):
            return emit(e, args)
        print(f"{e['gesetzt']} Urteile uebernommen, {e['unveraendert']} unveraendert, "
              f"{e['unbekannt']} unbekannte Kennung, {e['ungueltig']} ungueltig.")
        print(f"Bewertet insgesamt: {e['bewertet_gesamt']}")
        return EXIT_OK

    # was == "regel"
    befund = BD.regel_suchen(mittel_als=args.mittel_als)
    if getattr(args, "json", False):
        emit(befund, args)
    else:
        print(BD.regel_text(befund))
    if args.merken:
        r = BD.merke_regel(befund, quelle=args.quelle or "bilddaten")
        if r["abgelegt"]:
            print(f"\n  gemerkt: {r['regel']}")
        else:
            print(f"\n  nichts abgelegt: {r['grund']}")
            return EXIT_REMOTE
    return EXIT_OK if befund.get("genug") and any(
        r["haelt"] for r in befund.get("regeln", [])) else EXIT_REMOTE


# ``idle`` ist zweideutig: es heisst "nichts laeuft" — und das ist unmittelbar nach dem
# Start genauso wahr wie lange nach dem Ende. Wer es sofort als Abschluss liest, meldet
# einen vierstuendigen Lauf nach 0 s als fertig. Deshalb gilt idle erst als Abschluss,
# nachdem einmal ein laufender Zustand gesehen wurde; davor ist es nur ein Hinweis
# darauf, dass der Start nicht gegriffen hat (Meldung nach ``_IDLE_GRACE_S``).
_DONE_STATES = ("done", "error", "fertig", "abgebrochen")
_IDLE_GRACE_S = 30.0


def _wait(args, status_path="/status") -> int:
    t0, last, seen_running = time.time(), None, False
    while time.time() - t0 < args.timeout:
        code, st = request("GET", status_path, url=args.url)
        s = st.get("status")
        if s != last:
            print(f"[{time.time()-t0:6.0f}s] {s} {st.get('progress', '')}%", flush=True)
            last = s
        if s not in _DONE_STATES + ("idle", None):
            seen_running = True
        if s in _DONE_STATES or (s == "idle" and seen_running):
            for line in (st.get("log") or [])[-args.log_lines:]:
                print(f"  {line}")
            if st.get("error"):
                print(f"FEHLER: {st['error']}", file=sys.stderr)
            # Ein gerissenes Tor kennt gerechnete Auswege (`AuslegungReisst`).
            # Sie NICHT auszugeben hiesse, den Agenten raten zu lassen — und er
            # raet dann an derselben Stelle wie der Mensch vorher: „irgendwas
            # kleiner machen". Jeder Weg ist gegen dasselbe Tor nachgeprueft.
            wege = st.get("vorschlaege") or []
            if wege:
                if st.get("befund"):
                    print("\n" + st["befund"], file=sys.stderr)
                print("Was helfen wuerde (gerechnet, jeder Weg nachgeprueft):",
                      file=sys.stderr)
                for w in wege:
                    print("  * " + w.get("text", ""), file=sys.stderr)
                    if w.get("schluessel"):
                        print("      --set %s=%s   (%s)"
                              % (w["schluessel"], w["wert"], w.get("preis", "")),
                              file=sys.stderr)
                print("  Vorgeschlagen ist nicht gewaehlt: welcher Weg gegangen "
                      "wird, ist eine Auslegungsentscheidung.", file=sys.stderr)
            return EXIT_REMOTE if (s == "error" or st.get("error")) else EXIT_OK
        if s == "idle" and not seen_running and time.time() - t0 > _IDLE_GRACE_S:
            return _die(f"{status_path} steht nach {_IDLE_GRACE_S:.0f}s noch auf 'idle' "
                        f"— der Lauf ist offenbar nicht angesprungen.", EXIT_REMOTE)
        time.sleep(args.poll)
    return _die(f"Kein Abschluss innerhalb {args.timeout}s (Zustand '{last}'). "
                f"Der Lauf läuft weiter — erneut mit 'wait' anhängen.", EXIT_TIMEOUT)


def cmd_wait(args) -> int:
    return _wait(args, status_path=args.status_path)


def cmd_results(args) -> int:
    if args.project:
        # 'last' bedeutet hier dasselbe wie bei ``run --from-project last``. Ohne diese
        # Zeile hiess dieselbe Kennung an zwei Stellen Verschiedenes: dort das juengste
        # Projekt, hier ein Verzeichnis namens "last" — und die Fehlermeldung ("existiert
        # nicht") half nicht weiter, weil sie den Tippfehler nahelegte statt der Ursache.
        pid = _newest_project() if args.project == "last" else args.project
        p = os.path.join(PROJECTS_ROOT, pid, "results.json")
        if not os.path.exists(p):
            return _die(f"{p} existiert nicht", EXIT_USAGE)
        with open(p, encoding="utf-8") as f:
            body = json.load(f)
        code = 200
    else:
        code, body = request("GET", "/results", url=args.url)
    if code >= 400:
        return emit(body, args) or EXIT_REMOTE
    if args.section:
        cur = body
        for part in args.section.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return _die(f"Abschnitt '{args.section}' fehlt. Vorhanden: "
                            f"{', '.join(sorted(body))}", EXIT_USAGE)
            cur = cur[part]
        return emit(cur, args)
    if args.sections:
        return emit(sorted(body) if isinstance(body, dict) else type(body).__name__, args)
    return emit(body, args)


def cmd_projects(args) -> int:
    code, body = request("GET", "/projects", url=args.url)
    if code >= 400:
        return emit(body, args) or EXIT_REMOTE
    lst = body if isinstance(body, list) else body.get("projects", [])
    if args.json:
        return emit(lst, args)
    for p in lst[: args.limit]:
        pid = p.get("id") or p.get("project_id") or p
        print(f"{pid}   {p.get('label', '') if isinstance(p, dict) else ''}")
    print(f"[{len(lst)} Projekte]")
    return EXIT_OK


def cmd_raw(args) -> int:
    payload = json.loads(args.data) if args.data else None
    code, body = request(args.method.upper(), args.path, payload,
                         url=args.url, timeout=args.timeout)
    emit(body, args)
    return EXIT_OK if code < 400 else EXIT_REMOTE


def cmd_routes(args) -> int:
    """Alle Routen des Servers auflisten — die Landkarte für 'raw'."""
    import re
    here = os.path.dirname(os.path.abspath(__file__))
    src = open(os.path.join(here, "server.py"), encoding="utf-8").read()
    found = re.findall(r'@app\.route\("([^"]+)"(?:\s*,\s*methods=(\[[^\]]*\]))?\)', src)
    rows = [(p, (m or "['GET']").replace('"', "'")) for p, m in found]
    if args.grep:
        rows = [r for r in rows if args.grep.lower() in r[0].lower()]
    for p, m in sorted(rows):
        print(f"{m:<28} {p}")
    print(f"[{len(rows)} Routen]")
    return EXIT_OK


def _add_ablage(s) -> None:
    """``--ohne-ablage`` fuer die Verben, deren Ergebnis im Projekt bleibt.

    Die Ablage ist die Vorgabe und nicht die Ausnahme: das Ergebnis, das man
    spaeter sucht, ist immer eines, das man beim Rechnen fuer nebensaechlich
    hielt. Wer nur eben etwas ausprobiert, schaltet sie ab.
    """
    s.add_argument("--ohne-ablage", dest="ohne_ablage", action="store_true",
                   help="Ergebnis NICHT ins Projekt schreiben (nur ansehen)")


def _add_globals(sp, json_hilfe: str | None = None) -> None:
    """Dieselben Schalter auch NACH dem Verb annehmen. Ohne das quittiert argparse
    ``run analyse --full`` mit einer nackten usage-Zeile — der haeufigste Fehlgriff,
    wenn ein Modell die Reihenfolge raet. ``SUPPRESS`` ist wesentlich: ein nicht
    angegebener Schalter setzt dann NICHTS und ueberschreibt den Wert des
    Hauptparsers nicht mit seinem eigenen Vorgabewert."""
    sp.add_argument("--url", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sp.add_argument("--full", action="store_true", default=argparse.SUPPRESS,
                    help=argparse.SUPPRESS)
    # Normalerweise ausgeblendet (ein Schalter, den jedes Verb hat, muss nicht in jeder
    # Hilfe stehen). Wo die Hilfe aber auf einen "JSON-Modus" VERWEIST, muss er
    # auffindbar sein: in einem echten Agentenlauf suchte das Modell ihn in
    # `screen --help`, fand ihn nicht und wich auf einen rohen HTTP-Aufruf aus.
    sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                    help=json_hilfe or argparse.SUPPRESS)
    sp.add_argument("--log-lines", type=int, default=argparse.SUPPRESS,
                    help=argparse.SUPPRESS)


# ── Argumentbaum ────────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cae_cli.py",
        description="CAE-Orchestrator von der Kommandozeile bedienen (nur localhost).")
    p.add_argument("--url", default=DEFAULT_URL, help=f"Vorgabe {DEFAULT_URL}")
    p.add_argument("--full", action="store_true",
                   help="Ausgabe nicht kürzen (Bilddaten bleiben trotzdem entfernt)")
    p.add_argument("--json", action="store_true", help="immer JSON statt Fließtext")
    p.add_argument("--log-lines", type=int, default=12)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("status", help="Zustand der laufenden Pipeline")
    _add_globals(s)
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("hilfe", help="Skill-Auszug zu EINEM Verb (statt der ganzen 126-kB-Datei zu lesen); "
                                      "ohne Verb: Liste aller Verben")
    s.add_argument("verb", nargs="?", help="Verb, z.B. paarvergleich")
    s.add_argument("--max", type=int, default=6000, help="hoechstens so viele Zeichen (Vorgabe 6000)")
    s.set_defaults(fn=cmd_hilfe)

    s = sub.add_parser("health", help="Was ist erreichbar und rechenbar?")
    _add_globals(s)
    s.set_defaults(fn=cmd_health)

    s = sub.add_parser("geom", help="Parameterschema (Namen, Grenzen, Vorgaben)")
    s.add_argument("name", nargs="?", help="nur Parameter, die diesen Text enthalten")
    _add_globals(s)
    s.set_defaults(fn=cmd_geom)

    s = sub.add_parser("run", help="Rechenstufe starten")
    s.add_argument("stage", choices=sorted(RUN_ROUTES))
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes) — "
                        "erbt ALLE Entscheidungen dieses Projekts")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben, ohne Altprojekt "
                        "— der richtige Start fuer eine NEUE Auslegung")
    s.add_argument("--projekt",
                   help="bestehendes Zielprojekt (Ordner unter ~/cae_projekte/<id>), "
                        "in das gerechnet wird — auch zusammen mit --frisch")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar. Geprueft gegen "
                        "'geom'. Punktpfade erlaubt (vehicle.mass_kg=1600)")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--zyklus", metavar="NAME",
                   help="Fahrzyklus UND sein Fahrzeug einsetzen ('zyklus liste' zeigt "
                        "die waehlbaren; 'off' rechnet ohne Zyklus)")
    s.add_argument("--dry-run", action="store_true",
                   help="Payload nur bauen und zeigen, nichts starten")
    s.add_argument("--wait", action="store_true", help="bis zum Abschluss warten")
    s.add_argument("--timeout", type=int, default=7200)
    s.add_argument("--poll", type=float, default=5.0)
    s.add_argument("--guete", choices=["entwurf", "detail"],
                   help="Rechenguete: 'entwurf' spielt durch (Minuten, gleiche "
                        "Kennwerte, groebere Bilder), 'detail' rechnet die Zahl, "
                        "die in den Bericht geht")
    _add_globals(s)
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("aufgabe",
                       help="eine neue Aufgabe zerlegen: was muss feststehen, was steht "
                            "schon im eigenen Bestand, was fehlt (der Schritt VOR der Recherche)")
    s.add_argument("beschreibung", nargs="+", help="die Aufgabe in eigenen Worten")
    _add_globals(s)
    s.set_defaults(fn=cmd_aufgabe)

    s = sub.add_parser("zyklus",
                       help="Fahrzyklen: nachsehen, eigene bauen und in der gemeinsamen "
                            "Datenbank behalten")
    zs = s.add_subparsers(dest="was", required=True)
    z1 = zs.add_parser("liste", help="alle waehlbaren Zyklen mit ihrem gedachten Fahrzeug")
    _add_globals(z1)
    z2 = zs.add_parser("zeigen", help="einen Zyklus im Einzelnen")
    z2.add_argument("name")
    z2.add_argument("--punkte", action="store_true", help="auch die CSV-Punkte ausgeben")
    _add_globals(z2)
    z3 = zs.add_parser("anlegen", help="eigenen Lastfall bauen und ablegen — "
                                       "Fahrzyklus (--phasen) ODER Lastspiel (--lastspiel)")
    z3.add_argument("name")
    z3.add_argument("--phasen", metavar="ZIEL:DAUER,...",
                    help="FAHRZYKLUS: Phasen als ziel_kmh:dauer_s, z. B. "
                         "'0:5,25:20,25:300,0:15' — in jeder Phase laeuft v linear "
                         "auf das Ziel. Braucht --fahrzeug")
    z3.add_argument("--lastspiel", metavar="RPM:NM:DAUER,...",
                    help="LASTSPIEL: Phasen als drehzahl:moment:dauer_s, z. B. "
                         "'0:0:5,2200:6:4,2200:6:20,0:-3:4' — fuer alles, was dreht, "
                         "ohne zu fahren (Roboterachse, Spindel, Pumpe, Pruefstand). "
                         "Kein Fahrzeug, negatives Moment ist Bremsen")
    z3.add_argument("--fahrzeug", action="append", metavar="GROESSE=WERT",
                    help="nur zum Fahrzyklus: mass_kg, r_wheel_m, gear_ratio, cwA_m2, "
                         "cr, eta_drive, regen_frac, slope_deg — mehrfach angebbar")
    z3.add_argument("--beschreibung", default="")
    _add_globals(z3)
    z4 = zs.add_parser("loeschen", help="abgelegten Zyklus entfernen")
    z4.add_argument("name")
    _add_globals(z4)
    s.set_defaults(fn=cmd_zyklus)

    s = sub.add_parser("maschinenart",
                       help="Maschinenarten (PSM/ASM/SynRM/EESM) und welche "
                            "Rechenstufe jede heute traegt")
    s.add_argument("code", nargs="?", help="eine Art im Einzelnen (pmsm|asm|synrm|eesm)")
    _add_globals(s)
    s.set_defaults(fn=cmd_maschinenart)

    s = sub.add_parser("feld2d",
                       help="ASM-Feld harmonisch rechnen (Elmer 2-D): Steg "
                            "saettigen, Carter messen, Momenten-Schlupf-Kennlinie")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes); "
                        "dieses Projekt ist dann auch das Ziel der Ablage")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--projekt",
                   help="Zielprojekt der Ablage (Vorgabe: das Projekt des Payloads)")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar (gegen 'geom' geprueft)")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--rpm", type=float, default=0.0,
                   help="synchrone Drehzahl (Vorgabe: rpm_to aus dem Payload)")
    s.add_argument("--last-nm", dest="last_nm", type=float, default=0.0,
                   help="gefordertes Moment (Vorgabe: load_nm aus dem Payload)")
    s.add_argument("--gap-lagen", dest="gap_lagen", type=int, default=0,
                   help="Elementlagen im Luftspalt (Vorgabe 3)")
    s.add_argument("--mu-r-steg", dest="mu_r_steg", type=float, default=0.0,
                   help="feste Steg-Permeabilitaet statt der gemessenen Saettigung")
    s.add_argument("--ohne-kennlinie", dest="ohne_kennlinie", action="store_true",
                   help="nur den analytischen Schlupf rechnen, keine Kennlinie")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_feld2d)

    s = sub.add_parser("feld3d",
                       help="ASM-Feld harmonisch in 3-D (Elmer): was der "
                            "Kurzschlussring wirklich kostet")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes); "
                        "dieses Projekt ist dann auch das Ziel der Ablage")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--projekt",
                   help="Zielprojekt der Ablage (Vorgabe: das Projekt des Payloads)")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar (gegen 'geom' geprueft)")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--rpm", type=float, default=0.0,
                   help="synchrone Drehzahl (Vorgabe: rpm_to aus dem Payload)")
    s.add_argument("--last-nm", dest="last_nm", type=float, default=0.0,
                   help="gefordertes Moment (Vorgabe: load_nm aus dem Payload)")
    s.add_argument("--axial-mm", dest="axial_mm", type=float, default=0.0,
                   help="Paketlaenge (Vorgabe: axialLen aus der Geometrie). Der "
                        "Ringanteil haengt daran: der Ring wird nicht laenger, "
                        "wenn das Paket es wird")
    s.add_argument("--gap-lagen", dest="gap_lagen", type=int, default=0,
                   help="Elementlagen im Luftspalt (Vorgabe 2). Seit das Netz "
                        "aus Scheiben eines vernetzten Querschnitts gebaut wird, "
                        "kostet das Dreiecke statt Tetraeder und ist bezahlbar")
    s.add_argument("--lagen-paket", dest="lagen_paket", type=int, default=0,
                   help="axiale Elementlagen ueber dem Blechpaket (Vorgabe 4)")
    s.add_argument("--lagen-ring", dest="lagen_ring", type=int, default=0,
                   help="axiale Lagen im Kurzschlussring (Vorgabe 2). Der Knopf, "
                        "der den gemessenen Ringanteil am staerksten bewegt")
    s.add_argument("--lagen-stirn", dest="lagen_stirn", type=int, default=0,
                   help="axiale Lagen in der Stirnluft (Vorgabe 2). Gemessen "
                        "wirkungslos — mehr Lagen dort sind verschenkt")
    s.add_argument("--lc-eisen-mm", dest="lc_eisen_mm", type=float, default=0.0,
                   help="groesstes Element im Eisen (Vorgabe 8 mm)")
    s.add_argument("--mu-r-steg", dest="mu_r_steg", type=float, default=0.0,
                   help="feste Steg-Permeabilitaet statt der Vorgabe")
    s.add_argument("--timeout-s", dest="timeout_s", type=int, default=0,
                   help="Zeitdeckel je Loeserlauf in Sekunden (Vorgabe 7200)")
    s.add_argument("--nur-netz", dest="nur_netz", action="store_true",
                   help="nur vernetzen und die Kosten melden, nicht loesen — "
                        "die Frage, die man VOR einem 3-D-Lauf beantwortet haben will")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_feld3d)

    s = sub.add_parser("aehnlich",
                       help="welche anderen Projekte dieser Auslegung gleichen — "
                            "ueber dimensionslose Merkmale, samt Begruendung "
                            "(worin gleich, worin anders)")
    s.add_argument("--projekt", "--from-project", dest="projekt", default="last",
                   help="Projektkennung oder 'last' (Vorgabe)")
    s.add_argument("--n", type=int, default=5, help="wie viele Treffer (Vorgabe 5)")
    _add_globals(s)
    s.set_defaults(fn=cmd_aehnlich)

    s = sub.add_parser("papierkorb",
                       help="was entsorgt wurde: auflisten, zurueckholen, "
                            "endgueltig leeren (geloescht wird hier nie sofort)")
    s.add_argument("was", nargs="?", default="liste",
                   choices=["liste", "zurueck", "leeren"],
                   help="liste (Vorgabe) | zurueck --marke … | leeren [--ja]")
    s.add_argument("--projekt", "--from-project", dest="projekt", default="last",
                   help="Projektkennung oder 'last' (Vorgabe)")
    s.add_argument("--marke", default="",
                   help="welcher Eintrag (aus 'papierkorb liste')")
    s.add_argument("--ja", action="store_true",
                   help="bei 'leeren': ausdrueckliche Bestaetigung — danach ist "
                        "es wirklich weg")
    _add_globals(s)
    s.set_defaults(fn=cmd_papierkorb)

    # Die Abschnittsnamen kommen aus dem Modul und nicht aus einer zweiten
    # Liste hier: eine Abschrift waere beim ersten neuen Abschnitt veraltet.
    # ``ema_auftrag`` ist reines stdlib und laeuft deshalb auch im System-Python.
    import ema_auftrag as _AU
    s = sub.add_parser("auftrag",
                       help="AUFTRAG.md eines Projekts zeigen oder ergaenzen — "
                            "Ziel, Randbedingungen, Entscheidungen samt "
                            "Begruendung, offene Punkte (ergaenzen, nie ersetzen)")
    s.add_argument("--projekt", "--from-project", dest="projekt", default="last",
                   help="Projektkennung oder 'last' (Vorgabe)")
    s.add_argument("--zeigen", action="store_true",
                   help="den Auftrag ausgeben (Vorgabe, wenn nichts anderes steht)")
    s.add_argument("--ergaenzen", metavar="ABSCHNITT",
                   choices=[k for k, _ in _AU.ABSCHNITTE]
                           + [t for _, t in _AU.ABSCHNITTE],
                   help="Abschnitt, unter den der Eintrag gehaengt wird: "
                        "ziel | randbedingungen | entscheidungen | offen | verweise")
    s.add_argument("--text", default="",
                   help="was festgehalten werden soll (bei --ergaenzen Pflicht)")
    s.add_argument("--quelle", default="",
                   help="wer das festhaelt (z. B. 'pi', 'Mensch') — steht im Eintrag")
    _add_globals(s)
    s.set_defaults(fn=cmd_auftrag)

    s = sub.add_parser("steckbrief",
                       help="was ein Projekt IST und was daran gerechnet wurde — "
                            "Maschine, Stufen, Kennwerte samt Herkunft, offene Punkte")
    s.add_argument("projekt", nargs="?", default="last",
                   help="Projektkennung oder 'last' (Vorgabe)")
    s.add_argument("--laeufe", action="store_true",
                   help="zusaetzlich die frueheren Agentenlaeufe und die "
                        "abgelegten Rechnungen dieses Projekts auflisten")
    s.add_argument("--kurz", action="store_true",
                   help="ohne den Warnblock (nur die Fakten)")
    _add_globals(s)
    s.set_defaults(fn=cmd_steckbrief)

    s = sub.add_parser("beitrag",
                       help="Beitragsentwurf fuer Instagram/X aus einem gerechneten "
                            "Projekt — Text, Hashtags, Bildauswahl, Alternativtexte "
                            "(veroeffentlicht wird nichts)")
    s.add_argument("kanal", choices=["instagram", "x", "beide"],
                   help="wohin der Entwurf soll")
    s.add_argument("--from-project", dest="projekt", default="last",
                   help="Projektkennung oder 'last' (Vorgabe)")
    s.add_argument("--bilder", default="",
                   help="Dateinamen aus charts/ bzw. cad_images/, mit Komma "
                        "getrennt; ohne Angabe waehlt das Werkzeug bis zu vier")
    s.add_argument("--ton", choices=["sachlich", "begeistert", "trocken"],
                   default="sachlich", help="Tonlage des Entwurfs")
    s.add_argument("--sprache", choices=["de", "en"], default="de")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_beitrag)

    s = sub.add_parser("sicherheit",
                       help="Sicherheitskriterien eines gerechneten Projekts pruefen "
                            "(Festigkeit, Temperaturen, Entmagnetisierung, Fahrprofil)")
    s.add_argument("--from-project", dest="projekt", default="last",
                   help="Projektkennung oder 'last' (Vorgabe)")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_sicherheit)

    s = sub.add_parser("leistung",
                       help="Wieviel Leistung gibt diese Geometrie her? Sucht je "
                            "Drehzahl das groesste zulaessige Moment und nennt die "
                            "bindende Grenze samt Ausnutzung aller uebrigen")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--n", type=int, default=140,
                   help="Rasterweite des Feldlaufs (Vorgabe 140 — der schnelle "
                        "Bewerter; B_gap und Kt kommen ohnehin aus der Formel)")
    s.add_argument("--rpm", action="append", type=float, metavar="N",
                   help="Drehzahl von Hand, mehrfach angebbar (Vorgabe: zehn "
                        "Stuetzstellen bis zur SICHEREN Drehzahl)")
    s.add_argument("--bilder", action="store_true",
                   help="Saettigungsbilder nach <projekt>/charts schreiben: "
                        "Querschnitt nach Eisenausnutzung eingefaerbt und die "
                        "Kennlinie B_Zahn/B_Joch ueber dem Moment")
    s.add_argument("--projekt", help="Zielprojekt fuer die Ablage")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_leistung)

    s = sub.add_parser("ausreizen",
                       help="Die Auslegung ins Gleichgewicht bringen: sucht den "
                            "Entwurf, der ALLE Grenzen ausnutzt, und sagt, was "
                            "danach noch brachliegt und welcher Griff es hebt")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--ziel", choices=sorted(("dichte", "leistung")),
                   default="dichte",
                   help="dichte = P_max/Masse (Vorgabe; das Gleichgewicht faellt "
                        "dabei an) | leistung = P_max (fester Bauraum)")
    s.add_argument("--frei", action="append", metavar="P1,P2",
                   help="welche Parameter bewegt werden duerfen (Vorgabe: alle "
                        "aus ema_optimize.FREE_PARAMS), mehrfach angebbar")
    s.add_argument("--budget", type=int, default=200,
                   help="hoechstens so viele Auswertungen (Vorgabe 200, "
                        "gemessen 0,24-0,41 s je Stueck)")
    s.add_argument("--rpm", action="append", type=float, metavar="N",
                   help="Drehzahl-Stuetzstellen von Hand, mehrfach angebbar")
    s.add_argument("--n", type=int, default=110,
                   help="Rasterweite des Feldlaufs waehrend der Suche (Vorgabe 110)")
    s.add_argument("--ohne-empfindlichkeit", action="store_true",
                   dest="ohne_empfindlichkeit",
                   help="die Messung, welcher Parameter eine brachliegende "
                        "Grenze hebt, weglassen (spart rund 2*Parameterzahl "
                        "Auswertungen)")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--projekt", help="Zielprojekt fuer die Ablage")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_ausreizen)

    s = sub.add_parser("umrichter",
                       help="Mehrere Leistungselektroniken (A1..Ak, B1..Bk, "
                            "C1..Ck): was jedes Modul liefern muss, ob die "
                            "Wicklung sich teilen laesst, was ein Ausfall kostet")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--anzahl", type=int, metavar="K",
                   help="Zahl der Leistungselektroniken (1-8); ohne Angabe die "
                        "aus dem Payload")
    s.add_argument("--topologie", choices=("verschachtelt", "sektoriert"),
                   help="verschachtelt = jedes System in jeder Nut (Ausfall "
                        "symmetrisch) | sektoriert = eigene Nuten (einseitiger "
                        "Magnetzug im Fehlerfall)")
    s.add_argument("--bilder", action="store_true",
                   help="Bilder nach <projekt>/charts: Querschnitt mit den "
                        "Systemen und die n-1-Kennlinie")
    s.add_argument("--ohne-ausfall", action="store_true", dest="ohne_ausfall",
                   help="die n-1-Rechnung weglassen (spart den Feldlauf)")
    s.add_argument("--n", type=int, default=140,
                   help="Rasterweite des Feldlaufs fuer die Huellkurve (140)")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--projekt", help="Zielprojekt fuer die Ablage")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_umrichter)

    s = sub.add_parser("axial",
                       help="Axialflussmaschine / Scheibenlaeufer rechnen: Ringraum, "
                            "Stufe 1 (analytisch) und Stufe 2 (abgewickeltes Feld)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--stufe", choices=("analytisch", "feld", "beides"),
                   default="beides",
                   help="analytisch = B_gap aus der Arbeitsgeraden; feld = im "
                        "abgewickelten Mehrschnitt MESSEN; beides (Vorgabe) "
                        "rechnet das Feld und nennt die Abweichung")
    s.add_argument("--schnitte", type=int, default=5,
                   help="Zahl der abgewickelten Schnitte ueber dem Radius (Vorgabe 5)")
    s.add_argument("--n", type=int, default=360,
                   help="Rasterweite je Schnitt (Vorgabe 360)")
    s.add_argument("--bilder", action="store_true",
                   help="Feldbilder nach <projekt>/charts/ schreiben "
                        "(braucht --projekt)")
    s.add_argument("--frames", type=int, default=0, metavar="N",
                   help="N Bilder ueber den LAEUFERWINKEL nach "
                        "<projekt>/frames_axial/ samt anim.mp4 (braucht "
                        "--projekt). Eine elektrische Periode, nicht eine "
                        "mechanische Umdrehung")
    s.add_argument("--sektor", action="store_true",
                   help="Stufe 3: EIN Polsektor des Ringraums in Elmer 3-D "
                        "(anti-periodisch) und der Vergleich gegen den "
                        "Mehrschnitt. Minuten, braucht Elmer")
    s.add_argument("--lc", type=float, default=0.0,
                   help="Zellgroesse im Groben [mm] (0 = aus der Geometrie)")
    s.add_argument("--lc-spalt", type=float, default=0.0, dest="lc_spalt",
                   help="Zellgroesse im Luftspalt [mm] (0 = aus der Spaltweite)")
    s.add_argument("--projekt", help="Zielprojekt fuer die Ablage")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_axial)

    s = sub.add_parser("welle",
                       help="Vollwelle oder Hohlwelle? Misst am Feld, ob durch die "
                            "Welle Fluss laeuft, und wie gross die Bohrung darf")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--n", type=int, default=420,
                   help="Rasterweite des Feldlaufs (Vorgabe 420)")
    s.add_argument("--schwelle", type=float, default=0.05,
                   help="ab welcher Flussdichte [T] ein Bereich als flussfuehrend "
                        "gilt (Vorgabe 0.05)")
    s.add_argument("--last", action="store_true",
                   help="unter Last statt im Leerlauf messen (i_q/i_d aus dem Payload)")
    s.add_argument("--iq", type=float, default=0.0, help="q-Strom [A] von Hand")
    s.add_argument("--id", type=float, default=0.0, dest="id_",
                   help="d-Strom [A] von Hand")
    s.add_argument("--projekt", help="Zielprojekt fuer die Ablage")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_welle)

    s = sub.add_parser("entscheide",
                       help="Zwischen gerechneten Projekten entscheiden: Tore (Sicherheit, Magnetschluss), "
                            "EIN Ziel, Abstand — deterministisch, mit Begruendung")
    s.add_argument("projekte", nargs="+", help="Projektkennungen ('last' = juengstes)")
    s.add_argument("--ziel", default="leistungsdichte",
                   help="leistungsdichte (Vorgabe) | moment | leicht | guenstig (EUR je kW Spitzenleistung, relativ) — gehoert in AUFTRAG.md")
    s.add_argument("--ohne-magnetschluss", dest="ohne_magnetschluss", action="store_true",
                   help="Streuanteil nicht mitmessen (spart ~6 s je Projekt)")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_entscheide)

    s = sub.add_parser("magnetschluss",
                       help="Magnetischer Kurzschluss im Laeufer: Streuanteil gemessen (Flussbilanz), "
                            "Feldlinienbild vom Sehmodell gegengelesen — die Zahl entscheidet")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project", help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true", help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--set", action="append", metavar="KEY=WERT", help="einzelnen Parameter aendern")
    s.add_argument("--force", action="store_true", help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--ohne-bild", dest="ohne_bild", action="store_true",
                   help="nur die Zahl, kein Sehmodell (Sekunden statt einer halben Minute)")
    s.add_argument("--n", type=int, default=300, help="FDM-Aufloesung (Vorgabe 300; darunter wird die Welle ungenau)")
    s.add_argument("--bild-dir", dest="bild_dir", default=None, help="wohin das Bild kommt")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_magnetschluss)

    s = sub.add_parser("auslegen",
                       help="Phase 1 ohne Sprachmodell: Tore (mit Heilung), Magnetschluss/-suche, EIN Entwurfslauf, "
                            "entscheide — haelt an, wo eine Auslegungsentscheidung faellig ist")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project", help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true", help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--set", action="append", metavar="KEY=WERT", help="Parameter vorab setzen")
    s.add_argument("--force", action="store_true", help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--ziel", default="leistungsdichte", help="Ziel fuer entscheide (leistungsdichte|moment|leicht|guenstig)")
    s.add_argument("--guete", default="entwurf", choices=["entwurf", "detail"], help="Rechenguete des Laufs")
    s.add_argument("--ohne-lauf", dest="ohne_lauf", action="store_true",
                   help="nur Tore und Magnetschluss, keinen Rechenlauf starten")
    s.add_argument("--messen", type=int, default=8, help="Messungen der Magnetsuche (Vorgabe 8)")
    s.add_argument("--prozesse", type=int, default=8)
    s.add_argument("--timeout", type=float, default=14400, help="Wartezeit auf den Lauf in s")
    s.add_argument("--poll", type=float, default=10.0)
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_auslegen)

    s = sub.add_parser("erfahrung",
                       help="Erfahrungsdatenbank: welches Symptom zeigt diese Geometrie, welche Hebel helfen HIER "
                            "(nachgerechnet, gewichtet, mit Preis) — Hinweis, kein Tor; erst PSM")
    s.add_argument("was", choices=["pruefe", "liste"])
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project", help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true", help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--set", action="append", metavar="KEY=WERT", help="eigene Idee vorher setzen, dann pruefen")
    s.add_argument("--force", action="store_true", help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--fest", default="", help="Parameter, die der Auftrag festlegt (Komma), z. B. statorOD,axialLen")
    s.add_argument("--merken", action="store_true", help="Ergebnis je Hebel als Beleg in den Laufzeitspeicher")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_erfahrung)

    s = sub.add_parser("lernprogramm",
                       help="Trainingsplan: Erfahrungen an vielen PSM-Entwuerfen pruefen (Bauform x p reihum, Einzelhebel "
                            "und Paare), Bericht mitschreiben, qwen deutet — nach Zeitplan (--zeit 60 = 45 min "
                            "lernen, 15 auswerten) oder Anzahl")
    s.add_argument("--zeit", type=float, default=None, help="Zeitplan in Minuten (endet frueher, wenn die Gewichte stabil sind)")
    s.add_argument("--auswertung", type=float, default=25.0, help="Anteil der Zeit fuer die Auswertung in %% (Vorgabe 25)")
    s.add_argument("--n", type=int, default=None, help="so viele GUELTIGE Entwuerfe (ohne --zeit: 1000)")
    s.add_argument("--seed", type=int, default=None, help="Vorgabe: aus der Uhrzeit, steht im Bericht")
    s.add_argument("--ohne-preisprobe", dest="ohne_preisprobe", action="store_true",
                   help="Kt und Spitzenmoment nicht gegeneinander ordnen")
    s.add_argument("--ohne-kombinationen", dest="ohne_kombinationen", action="store_true",
                   help="nur Einzelhebel, keine Hebelpaare")
    s.add_argument("--bereich", choices=("bauformen", "materialien", "bericht"), default=None,
                   help="was gelernt wird; ohne Angabe fragt es am Terminal (Vorschlag des letzten Laufs vorbelegt)")
    s.add_argument("--ohne-qwen", dest="ohne_qwen", action="store_true",
                   help="keine Rundenkommentare und keine Deutung durch das lokale Modell")
    _add_globals(s)
    s.set_defaults(fn=cmd_lernprogramm)

    s = sub.add_parser("magnetsuche",
                       help="Magnetanordnung SYSTEMATISCH suchen: ziehen, am Layouttor filtern, die besten parallel "
                            "messen (Magnetschluss), ordnen — statt von Hand zu probieren")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project", help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
    g.add_argument("--frisch", action="store_true", help="neutraler Grundpayload aus den Schemavorgaben")
    s.add_argument("--set", action="append", metavar="KEY=WERT", help="Parameter FEST setzen (z. B. magShape=v, p=5)")
    s.add_argument("--force", action="store_true", help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--bereich", action="append", metavar="KEY=VON:BIS",
                   help="Suchbereich eines Parameters (mehrfach); Vorgabe: Schemagrenzen der Magnetparameter")
    s.add_argument("--kandidaten", type=int, default=400, help="wie viele gezogen werden (Vorgabe 400)")
    s.add_argument("--messen", type=int, default=8, help="Messungen je Welle (Vorgabe 8)")
    s.add_argument("--wellen", type=int, default=1, help="hoechstens so viele Wellen; endet frueher, sobald eine Stufe ok da ist")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--prozesse", type=int, default=8)
    s.add_argument("--n", type=int, default=300, help="FDM-Aufloesung (Vorgabe 300)")
    s.add_argument("--nur-planen", dest="nur_planen", action="store_true", help="nur ziehen und filtern, nichts messen")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_magnetsuche)

    s = sub.add_parser("rotor-check",
                       help="2D Rotorlayout-Check (Taschen: Kollision/Stege/Containment) — ohne CAD, in ms")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes) — "
                        "erbt ALLE Entscheidungen dieses Projekts")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben, ohne Altprojekt "
                        "— der richtige Start fuer eine NEUE Auslegung")
    s.add_argument("--projekt",
                   help="bestehendes Zielprojekt (Ordner unter ~/cae_projekte/<id>), "
                        "in das gerechnet wird — auch zusammen mit --frisch")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar (Geometrie-Test)")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--web", type=float, default=None,
                   help="Mindeststege in mm (Vorgabe: ema_topology.BRIDGE_MM = 2.0)")
    _add_ablage(s)
    _add_globals(s)
    s.add_argument("--cad-feld", dest="cad_feld", action="store_true",
                   help="zusaetzlich die Geometrie BEIDER Wege gegenueberstellen — "
                        "was das CAD zeichnet gegen das, was der Loeser rastert")
    s.add_argument("--axial-mm", dest="axial_mm", type=float, default=0.0,
                   help="Paketlaenge fuer den Vergleich (Vorgabe: axialLen aus dem Payload)")
    s.set_defaults(fn=cmd_rotor_check)

    s = sub.add_parser("feldbild",
                       help="Magnetfeldlinien als Bilder ins Projekt legen (durchsichtig, "
                            "aufgeschnitten, ein Pol, Laengsschnitt)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes); "
                        "dieses Projekt ist dann auch das Ziel der Bilder")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben (braucht dann --projekt)")
    s.add_argument("--projekt",
                   help="Zielprojekt fuer die Bilder (Vorgabe: das Projekt des Payloads)")
    s.add_argument("--ansicht", default="",
                   help="Auswahl mit Komma: linien,schnitt,pol,laengs (Vorgabe: alle vier)")
    s.add_argument("--n", type=int, default=560,
                   help="FDM-Aufloesung des einen Feldlaufs (Vorgabe 560)")
    s.add_argument("--winkel", type=float, default=0.0, help="Rotorwinkel in Grad")
    s.add_argument("--last", action="store_true",
                   help="Lastfall: i_q/i_d aus Drehzahl und Last des Payloads (MTPA)")
    s.add_argument("--iq", type=float, default=0.0, help="q-Strom in A (statt --last)")
    s.add_argument("--id", dest="id_", type=float, default=0.0, help="d-Strom in A")
    s.add_argument("--sektor", default="25,115",
                   help="Schnittsektor in Grad (von,bis) fuer die Schnittdarstellung")
    s.add_argument("--frames", type=int, default=0, metavar="N",
                   help="statt der Einzelbilder eine BILDREIHE ueber den "
                        "Laeuferwinkel nach <projekt>/frames_feld/ samt "
                        "anim.mp4 (eine Polteilung, nicht eine Umdrehung)")
    s.add_argument("--vtu",
                   help="3D-Elmer-VTU fuer den Laengsschnitt (Vorgabe: juengste im Projekt)")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    _add_ablage(s)
    _add_globals(s)
    s.set_defaults(fn=cmd_feldbild)

    s = sub.add_parser("screen",
                       help="viele Konfigurationen (Pole/Nuten/Magnetform/Leiter) grob durchspielen und rangieren")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes) — "
                        "erbt ALLE Entscheidungen dieses Projekts")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben, ohne Altprojekt "
                        "— der richtige Start fuer eine NEUE Auslegung")
    s.add_argument("--projekt",
                   help="bestehendes Zielprojekt (Ordner unter ~/cae_projekte/<id>), "
                        "in das gerechnet wird — auch zusammen mit --frisch")
    s.add_argument("--ziel", choices=["auto", "guenstig", "leistung", "ausgewogen"],
                   default="auto",
                   help="Auslegungsziel; auto liest es aus --auftrag bzw. dem design_brief")
    s.add_argument("--auftrag", default="",
                   help="Auslegungsauftrag im Klartext (Quelle fuer --ziel auto)")
    # Der Schalter nimmt POLPAARE (p), die Rangliste zeigt zusaetzlich die Polzahl
    # (2p) -- beide Spalten stehen jetzt nebeneinander, weil genau diese Verwechslung
    # in einem Agentenlauf zu "--pole 2,3 ergibt Pole 6 und 4? seltsam" gefuehrt hat.
    s.add_argument("--polpaare", "--pole", dest="pole",
                   help="Polpaarzahlen p, z.B. 2,3,4,5 (die Maschine hat dann 2p Pole)")
    s.add_argument("--nuten", help="Statornutzahlen, z.B. 24,36,48,60")
    s.add_argument("--formen",
                   help="Magnetanordnungen, mit Komma: " + ", ".join(_MAGSHAPES))
    s.add_argument("--leiter", help="Leiter je Nut, z.B. 4,6,8")
    s.add_argument("--n_max", type=float, default=None,
                   help="Hoechstdrehzahl fuer das Fliehkrafttor (Vorgabe: aus dem Payload)")
    s.add_argument("--zeige", type=int, default=12, help="Laenge der Bestenliste")
    s.add_argument("--alle", action="store_true",
                   help="im JSON-Modus auch alle Verworfenen ausgeben")
    s.add_argument("--grenze", type=int, default=400,
                   help="Obergrenze der Kombinationen (Schutz vor versehentlichen Riesenlaeufen)")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter der Basis aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    _add_ablage(s)
    _add_globals(s, json_hilfe="vollstaendig als JSON — je Zeile mit der EINGEPASSTEN "
                               "Geometrie, aus der sich die Variante nachbauen laesst")
    s.set_defaults(fn=cmd_screen)

    # ── studie / zielwert: Rechenlaeufe, die es nur im Browser gab ───────────
    def _basis(sp):
        g = sp.add_mutually_exclusive_group()
        g.add_argument("--payload", help="JSON direkt")
        g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
        g.add_argument("--from-project",
                       help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes)")
        g.add_argument("--frisch", action="store_true",
                       help="neutraler Grundpayload aus den Schemavorgaben")
        sp.add_argument("--set", action="append", metavar="KEY=WERT",
                        help="einzelnen Parameter der Basis aendern, mehrfach angebbar")
        sp.add_argument("--force", action="store_true",
                        help="Grenzen und Typen aus dem Schema nicht pruefen")

    s = sub.add_parser("getriebe",
                       help="Getriebe auslegen (Stirnrad/Planeten/Kegelrad/Schnecke) — "
                            "mit Tragfaehigkeit, Wirkungsgrad, Masse; Planetensatz auch IN der Welle")
    _basis(s)
    s.add_argument("--art", default="stirnrad",
                   choices=["stirnrad", "planeten", "kegelrad", "schnecke"],
                   help="Bauart (Vorgabe stirnrad)")
    s.add_argument("--einbau", default="",
                   choices=["", "achsparallel", "koaxial", "in_welle"],
                   help="Einbauort. 'in_welle' geht nur beim Planetensatz und "
                        "prueft die Bohrung magnetisch mit (ein Feldlauf)")
    s.add_argument("--stufen", type=int, default=1, choices=[1, 2],
                   help="Zahl der Stufen (Vorgabe 1). Stirnrad und "
                        "Planetensatz; zwei Planetenstufen liegen koaxial "
                        "hintereinander und passen damit auch in die Hohlwelle")
    s.add_argument("--i", type=float, default=None, help="Gesamtuebersetzung")
    s.add_argument("--n-ab", dest="n_ab", type=float, default=None,
                   help="Abtriebsdrehzahl 1/min — daraus folgt i")
    s.add_argument("--moment", type=float, default=None,
                   help="Eingangsmoment Nm (Vorgabe: load_nm aus dem Payload)")
    s.add_argument("--drehzahl", type=float, default=None,
                   help="Eingangsdrehzahl 1/min (Vorgabe: rpm_to)")
    s.add_argument("--werkstoff", default="einsatzgehaertet",
                   help="Schluessel aus ema_referenz.GETRIEBE_WERKSTOFF")
    s.add_argument("--planeten", type=int, default=3,
                   help="Zahl der Planeten (Vorgabe 3)")
    s.add_argument("--verzahnung", default="gerade",
                   choices=["gerade", "schraeg", "pfeil"],
                   help="Verzahnungsart. Die Schraegung ist im Fahrzeuggetriebe "
                        "der Normalfall (mehr Ueberdeckung, leiser) und kostet "
                        "eine Axialkraft; die Pfeilverzahnung hebt sie durch "
                        "ihre zweite, gegenlaeufige Haelfte wieder auf")
    s.add_argument("--schraegung", type=float, default=0.0,
                   help="Schraegungswinkel Grad. 0 heisst: der Vorgabewert der "
                        "gewaehlten Verzahnungsart (gerade 0, sonst 15)")
    s.add_argument("--bauraum-axial", dest="bauraum_axial", type=float, default=0.0,
                   help="verfuegbare Baulaenge mm (nur fuer --einbau in_welle)")
    s.add_argument("--ohne-feld", dest="ohne_feld", action="store_true",
                   help="bei 'in_welle' den Feldlauf ueberspringen — dann bleibt "
                        "die magnetische Grenze der Bohrung UNGEPRUEFT")
    s.add_argument("--cad", action="store_true",
                   help="zusaetzlich die Raeder zeichnen (FreeCAD + FCGear) und "
                        "als FCStd/STEP ins Projekt legen")
    s.add_argument("--ohne-cad", dest="ohne_cad", action="store_true",
                   help="auch das Querschnittsbild weglassen")
    s.add_argument("--uebernehmen", action="store_true",
                   help="die Auslegung in meta.json schreiben (vehicle.getriebe "
                        "+ gear_ratio) — erst dann rechnet der Fahrzyklus mit "
                        "ihr statt mit den Konstanten")
    _add_ablage(s)
    _add_globals(s, json_hilfe="vollstaendig als JSON")
    s.set_defaults(fn=cmd_getriebe)

    s = sub.add_parser("studie",
                       help="EINEN Parameter von x nach y durchfahren und alle Kennwerte mitschreiben")
    _basis(s)
    s.add_argument("--param", required=True,
                   help="welcher Parameter, z.B. magAngle. Bekannt: " + _freie_param_hilfe())
    s.add_argument("--von", type=float, default=None,
                   help="Anfang (Vorgabe: untere Schemagrenze)")
    s.add_argument("--bis", type=float, default=None,
                   help="Ende (Vorgabe: obere Schemagrenze)")
    s.add_argument("--punkte", type=int, default=60,
                   help="Zahl der Stuetzstellen (2-500, Vorgabe 60; ~0,5 s je Punkt)")
    s.add_argument("--rpm", type=float, default=None,
                   help="feste Drehzahl fuer die Studie (Vorgabe: rpm_to des Payloads)")
    s.add_argument("--felder", type=int, default=0,
                   help="zusaetzlich N Feldbilder ueber den Bereich rendern "
                        "(0 = keine; ab 2 entsteht auch ein Video). Kostet "
                        "~8 s je Bild bei N=300.")
    _add_ablage(s)
    _add_globals(s, json_hilfe="vollstaendig als JSON (ohne die Bilder)")
    s.set_defaults(fn=cmd_studie)

    s = sub.add_parser("platine",
                       help="3-Phasen-B6-Leistungselektronik im Platinendesigner bauen "
                            "(inkl. Live-Grafiken im Agenten-Lauffenster)")
    _basis(s)
    s.add_argument("--projekt",
                   help="Motor-Projektkennung ('last' = juengstes Projekt)")
    s.add_argument("--aktion", default="bauen",
                   choices=("bauen", "kontext", "status"),
                   help="bauen = komplette 3-Platinen-B6-Leistungselektronik anlegen & rendern; "
                        "kontext = Motor-Eckdaten fuer ECAD; status = Dienst-Status")
    s.add_argument("--layout", default="rohr",
                   choices=("rohr", "linear", "stapel", "tube_radial", "stack"),
                   help="Anordnung der 3 Platinen P1/P2/P3 (Vorgabe: rohr um Motor)")
    s.add_argument("--name", default="",
                   help="optionaler Name fuer das Platinen-Projekt (Vorgabe: inverter_<pid>)")
    s.add_argument("--ohne-pcb", action="store_true",
                   help="PCB-Placement-Optimierung & PCB-Bild ueberspringen")
    s.add_argument("--ohne-bilder", action="store_true",
                   help="keine PNG-Grafiken nach <projekt>/charts/ schreiben")
    _add_ablage(s)
    _add_globals(s, json_hilfe="Ausgabe als JSON")
    s.set_defaults(fn=cmd_platine)

    s = sub.add_parser("systempaket",
                       help="Komplettsystem-Abschluss: Getriebe + Umrichter + B6-Platine in einem Aufruf (~16 s)")
    _basis(s)
    s.add_argument("--projekt", help="Motor-Projektkennung ('last' = juengstes Projekt)")
    s.add_argument("--art", default="planeten",
                   choices=("stirnrad", "planeten", "kegelrad", "schnecke"))
    s.add_argument("--stufen", type=int, default=1, choices=(1, 2))
    s.add_argument("--i", type=float, default=None, help="Getriebeuebersetzung (Vorgabe: meta oder 9.5)")
    s.add_argument("--verzahnung", default="schraeg", choices=("gerade", "schraeg", "pfeil"))
    s.add_argument("--moment", type=float, default=None, help="Eingangsmoment Nm (Vorgabe: results/meta)")
    s.add_argument("--drehzahl", type=float, default=None, help="Eingangsdrehzahl 1/min (Vorgabe: results/meta)")
    s.add_argument("--anzahl", type=int, default=1, help="Anzahl Umrichtermodule (1-8)")
    s.add_argument("--layout", default="rohr",
                   choices=("rohr", "linear", "stapel", "tube_radial", "stack"))
    _add_ablage(s)
    _add_globals(s, json_hilfe="Ausgabe als JSON")
    s.set_defaults(fn=cmd_systempaket)

    s = sub.add_parser("schleife",
                       help="Geschlossene Auslegungsschleife (muse-glimmer + Varianten-Recorder + Sensitivitaeten)")
    _basis(s)
    s.add_argument("--projekt", help="Projektkennung fuer varianten.jsonl / varianten.csv")
    s.add_argument("--ziel-kw", type=float, default=200.0, help="Zielleistung kW (200)")
    s.add_argument("--ziel-nm", type=float, default=350.0, help="Zielmoment Nm (350)")
    s.add_argument("--rpm-basis", type=float, default=5500.0, help="Eckdrehzahl 1/min (5500)")
    s.add_argument("--rpm-max", type=float, default=20000.0, help="Maximaldrehzahl 1/min (20000)")
    s.add_argument("--rpm-burst", type=float, default=20000.0, help="Berstdrehzahl 1/min (20000)")
    s.add_argument("--runden", type=int, default=8, help="Zahl der LLM-Schleifenrunden (8)")
    s.add_argument("--batch", type=int, default=4, help="Varianten je Runde (4)")
    s.add_argument("--modell", default=os.environ.get("CAE_LLM_MODEL", "muse-glimmer-1.5:ctx100k"))
    s.add_argument("--ohne-llm", action="store_true", help="nur deterministische Heuristik (ohne Ollama)")
    s.add_argument("--csv", default="", help="optionaler zusaetzlicher CSV-Exportpfad")
    _add_globals(s, json_hilfe="vollstaendig als JSON")
    s.set_defaults(fn=cmd_schleife)

    s = sub.add_parser("luftspalt",
                       help="FluidX3D Luftspalt-Stroemung & Oelnebel (Taylor-Couette + PARTICLES)")
    _basis(s)
    s.add_argument("--projekt", help="Zielprojekt fuer Charts & Video")
    s.add_argument("--rpm", type=float, default=16000.0, help="Rotordrehzahl in 1/min (Vorgabe 16000)")
    s.add_argument("--ganze-laenge", action="store_true",
                   help="gesamte Stator-Axiallaenge (z. B. 150 mm) inkl. 4-Panel-Full-HD-Video rechnen")
    s.add_argument("--zellen-spalt", type=int, default=None, help="Zellen quer zum Luftspalt (8..20)")
    s.add_argument("--nuten", type=int, default=2, help="Statornutteilungen im Ausschnitt (1..4)")
    s.add_argument("--axial-mm", type=float, default=None, help="Axialfenster in mm (ohne --ganze-laenge: 14 mm)")
    s.add_argument("--u-axial", type=float, default=None, help="axiale Durchstroemung in m/s")
    s.add_argument("--partikel", type=int, default=None, help="Anzahl Oeltroepfchen")
    s.add_argument("--dauer-ms", type=float, default=None, help="simulierte Zeit in ms")
    s.add_argument("--bilder", type=int, default=None, help="Anzahl Video-Einzelbilder (4..180)")
    s.add_argument("--fps", type=int, default=None, help="Bildrate des MP4-Videos (2..30 fps)")
    s.add_argument("--kosten", action="store_true", help="nur Kennzahlen/Gitter/VRAM berechnen (ohne GPU-Lauf)")
    _add_ablage(s)
    _add_globals(s, json_hilfe="Ausgabe als JSON")
    s.set_defaults(fn=cmd_luftspalt)

    s = sub.add_parser("wickelkopf",
                       help="Hybrid Wickelkopf-Spritzoel 3D (FluidX3D GPU Dauerstrahl + Blender 4 Cycles)")
    _basis(s)
    s.add_argument("--projekt", help="Zielprojekt fuer 3D-Video & Hero-Bild")
    s.add_argument("--duesen", type=int, default=3, help="Anzahl Spritzring-Duesen (1..5, Vorgabe 3)")
    s.add_argument("--druck", type=float, default=2.5, help="Oeldruck in bar (0.3..6.0, Vorgabe 2.5)")
    s.add_argument("--duese-mm", type=float, default=1.8, help="Duesenbohrung in mm (0.8..3.0, Vorgabe 1.8)")
    s.add_argument("--dauer-ms", type=float, default=10.0, help="simulierte Realzeit in ms")
    s.add_argument("--bilder", type=int, default=60, help="Anzahl 3D-Video-Frames (6..120, Vorgabe 60)")
    s.add_argument("--fps", type=int, default=24, help="Video-Bildrate (8..30 fps)")
    s.add_argument("--samples", type=int, default=48, help="Blender-Cycles-Samples pro Video-Frame")
    s.add_argument("--kosten", action="store_true", help="nur Gitter/VRAM/Kennzahlen berechnen")
    _add_ablage(s)
    _add_globals(s, json_hilfe="Ausgabe als JSON")
    s.set_defaults(fn=cmd_wickelkopf)

    s = sub.add_parser("plan",
                       help="Vorgangsknotenplan (VKN) & autonomer Fach-Subagenten-Autopilot")
    _basis(s)
    s.add_argument("--projekt",
                   help="Projektkennung ('last' = juengstes Projekt)")
    s.add_argument("--aktion", default="status",
                   choices=("status", "naechste", "auftrag", "auto", "stop",
                            "pruefe", "nachfordern", "uebergeben", "export"),
                   help="status/naechste = Stand abfragen; auftrag = Fach-Brief fuer Knoten; "
                        "auto/stop = Hintergrund-Subagenten-Autopilot starten/stoppen; export = Offline-HTML")
    s.add_argument("--scope", default="standard",
                   choices=("standard", "schnell", "komplett"),
                   help="Umfang des VKN-Durchlaufs (Vorgabe: standard ohne 3D-Elmer)")
    s.add_argument("--modus", default="auto",
                   choices=("auto", "direkt"),
                   help="auto = isolierte Fach-Subagenten + Direkt-Tools; direkt = nur deterministische Tools")
    s.add_argument("--modell", default="", help="LLM-Modell fuer Fach-Subagenten (Vorgabe: DEFAULT_MODEL)")
    s.add_argument("--ziel", default="", help="optionales Auslegungsziel fuer AUFTRAG.md & Subagenten")
    s.add_argument("--knoten", default="", help="einzelner VKN-Knoten (z. B. V20-ELMAG, V60-PLATINE)")
    s.add_argument("--von", default="", help="Quellknoten fuer Kantenaktion")
    s.add_argument("--nach", default="", help="Zielknoten fuer Kantenaktion")
    s.add_argument("--notiz", default="", help="Notiz fuer Kantenaktion")
    s.add_argument("--wait", action="store_true", help="bei Remote-Autopilot auf Abschluss warten")
    s.add_argument("--lokal", action="store_true", help="Autopilot direkt in diesem Prozess ausfuehren")
    _add_ablage(s)
    _add_globals(s, json_hilfe="Ausgabe als JSON")
    s.set_defaults(fn=cmd_plan)

    s = sub.add_parser("wissen",
                       help="Projekt-Wissensgraph (V-Modell) abfragen, pflegen & exportieren")
    _basis(s)
    s.add_argument("--projekt",
                   help="Projektkennung ('last' = juengstes Projekt)")
    s.add_argument("--aktion", default="diagnose",
                   choices=("diagnose", "zeige", "add", "link", "del", "export"),
                   help="diagnose = Luecken & Befunde; zeige = Knotenliste; add/link/del = "
                        "wissen.json pflegen; export = Offline-HTML wissensgraph.html")
    s.add_argument("--typ", default="Entscheidung",
                   help="Knotentyp bei --aktion add (z. B. Anforderung, Norm, Annahme, Entscheidung, Quelle, Befund)")
    s.add_argument("--titel", default="", help="Titel / Aussage bei --aktion add")
    s.add_argument("--label", default="", help="Kurzlabel (optional)")
    s.add_argument("--text", default="", help="Begruendung / Auszug / Belegstelle")
    s.add_argument("--status", default="offen", help="Status (offen, geprueft, verbindlich, verworfen)")
    s.add_argument("--pfad", default="", help="optionaler Dateiverweis")
    s.add_argument("--id", default="", help="Knoten-ID (fuer add-Update oder del)")
    s.add_argument("--von", default="", help="Quellknoten-ID fuer --aktion link")
    s.add_argument("--nach", default="", help="Zielknoten-ID fuer --aktion link oder add")
    s.add_argument("--kante", default="betrifft",
                   help="Kantentyp (betrifft, verifiziert_durch, legt_fest, belegt_durch, realisiert, eingabe_fuer)")
    _add_ablage(s)
    _add_globals(s, json_hilfe="Ausgabe als JSON")
    s.set_defaults(fn=cmd_wissen)

    s = sub.add_parser("fachwissen",
                       help="Read-only Abfrage der E-Maschinen-Wissensdatenbank (hermes/ema_recherche)")
    s.add_argument("aktion", choices=("status", "suche", "werkstoffe", "maschinen", "aussagen", "graph"))
    s.add_argument("query", nargs="?", default="", help="Suchbegriff (für suche, aussagen, graph)")
    s.add_argument("--kategorie", default="", help="Werkstoff-Kategorie (magnet, elektroblech, rotorstahl)")
    s.add_argument("--min-temp", type=float, default=None, help="Mindest-Einsatztemperatur [°C]")
    s.add_argument("--typ", default="", help="Maschinentyp (pmsm, ipm, synrm, asm, afm, eesm)")
    s.add_argument("--min-kw", type=float, default=None, help="Mindestleistung [kW]")
    s.add_argument("--schwerpunkt", default="", help="Schwerpunkt-ID (z. B. S01, S08)")
    s.add_argument("--limit", type=int, default=8, help="Max. Treffer")
    _add_globals(s, json_hilfe="Ausgabe als JSON")
    s.set_defaults(fn=cmd_fachwissen)

    s = sub.add_parser("bericht",
                       help="Berichte nachsehen und erzeugen (Standard, Experten-Gremium, "
                            "Studie, Reihe, Elmer, eigener Bericht)")
    _basis(s)
    s.add_argument("--projekt",
                   help="Projektkennung ('last' = juengstes). Ohne Projekt gibt "
                        "es weder die Zahlen noch einen Ort fuer das PDF.")
    s.add_argument("--art", default="liste",
                   choices=("liste", "standard", "agentisch", "studie", "reihe", "elmer", "eigen"),
                   help="liste = was da ist; standard/agentisch = Auslegungsbericht "
                        "(Standard / Experten-Gremium + QS); studie/reihe/elmer = PDF; "
                        "eigen = selbst geschriebener Bericht (PDF + HTML)")
    s.add_argument("--kennung", default="",
                   help="welche Studie bzw. welcher Bericht (bei --art reihe "
                        "auch mehrere, durch Komma getrennt). Ohne Angabe: die "
                        "neueste bzw. alle.")
    s.add_argument("--titel", default="", help="Titel (bei --art reihe/eigen)")
    s.add_argument("--bausteine", default="",
                   help="bei --art eigen und neuem Bericht: gerechnete "
                        "Abschnitte einsetzen, durch Komma getrennt "
                        "(steckbrief,getriebe,elmer,studien,sicherheit)")
    s.add_argument("--modell", default=None,
                   help="LLM fuer die Prosa (Vorgabe: CAE_LLM_MODEL / DEFAULT_MODEL)")
    s.add_argument("--experten-modell", default=None,
                   help="eigenes Modell fuer das Experten-Gremium (bei --art agentisch)")
    s.add_argument("--experten", default="",
                   help="Panel-Auswahl/-Reihenfolge als Kommaliste, z. B. temperatur,festigkeit")
    s.add_argument("--ohne-synthese", action="store_true",
                   help="Gremiumsvorsitz (Synthese) bei --art agentisch auslassen")
    s.add_argument("--ohne-qs", action="store_true",
                   help="QS-Pruefung bei --art agentisch auslassen")
    s.add_argument("--qs-modell", default=None,
                   help="eigenes Modell fuer den QS-Pruefer (bei --art agentisch)")
    s.add_argument("--fortsetzen", action="store_true",
                   help="vorhandene Experten-Zwischenstaende (expert_outputs.json) fortsetzen")
    _add_ablage(s)
    _add_globals(s, json_hilfe="Ausgabe als JSON")
    s.set_defaults(fn=cmd_bericht)

    s = sub.add_parser("zielwert",
                       help="Zielwertoptimierung: freie Parameter suchen lassen, bis Ziel und Randbedingungen halten")
    _basis(s)
    s.add_argument("--ziel", required=True,
                   help="Zielgroesse, z.B. Kt. Bekannt: " + _ziel_hilfe())
    s.add_argument("--max", action="store_true", help="Zielgroesse maximieren (Vorgabe)")
    s.add_argument("--min", action="store_true", help="Zielgroesse minimieren")
    s.add_argument("--zielwert", type=float, default=None,
                   help="einen WERT treffen statt maximieren/minimieren")
    s.add_argument("--grenze", action="append", metavar="KENNWERT:le|ge:WERT",
                   help="Randbedingung, mehrfach angebbar, z.B. T_magnet:le:150")
    s.add_argument("--frei", default="",
                   help="freie Parameter mit Komma (Vorgabe: magWidth,magThick,magAngle)")
    s.add_argument("--laeufe", type=int, default=24,
                   help="Zahl der bewerteten Entwuerfe (Vorgabe 24)")
    s.add_argument("--batch", type=int, default=6,
                   help="wie viele Vorschlaege je Runde (Vorgabe 6)")
    _add_ablage(s)
    _add_globals(s, json_hilfe="vollstaendig als JSON")
    s.set_defaults(fn=cmd_zielwert)

    s = sub.add_parser("paarvergleich",
                       help="Gestaltungsentscheidungen gegeneinanderstellen (Anordnung, V-Öffnungswinkel, Hairpins, Material, Kühlung, Durchmesser, Länge, Welle) — vor der Geometrie")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes) — "
                        "erbt ALLE Entscheidungen dieses Projekts")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben, ohne Altprojekt "
                        "— der richtige Start fuer eine NEUE Auslegung")
    s.add_argument("--projekt",
                   help="bestehendes Zielprojekt (Ordner unter ~/cae_projekte/<id>), "
                        "in das gerechnet wird — auch zusammen mit --frisch")
    s.add_argument("--achsen",
                   help="nur diese Achsen, mit Komma. Vorgabe: alle. Bekannt (radial): "
                        + _PV_ACHSEN + ". Bei fluxPath=axial gilt der AXIALE Satz "
                        "(" + _AV_ACHSEN + ") — welcher, entscheidet der Flussweg")
    s.add_argument("--n_max", type=float, default=None,
                   help="Hoechstdrehzahl fuer das Fliehkrafttor (Vorgabe: aus dem Payload) "
                        "— nur radial")
    s.add_argument("--rpm", type=float, default=None,
                   help="Drehzahl des gemeinsamen Betriebspunkts (Vorgabe: rpm_from)")
    s.add_argument("--last", type=float, default=None,
                   help="Moment des gemeinsamen Betriebspunkts in Nm (Vorgabe: load_nm)")
    s.add_argument("--web", type=float, default=None,
                   help="Mindeststege in mm fuer die Einpassung (Vorgabe: BRIDGE_MM)")
    s.add_argument("--preis", action="store_true",
                   help="statt der Achsen-Tabellen EINE grosse Preistabelle: alle Material- und "
                        "Bauartoptionen (alle Maschinenarten) nach Kosten sortiert, teurer/billiger "
                        "gegen die Grundgeometrie, Kosten nach Magnet/Leiter/Eisen, EUR je Nm "
                        "Dauermoment, und ob die Zeile im Eisen gilt (radial)")
    s.add_argument("--ohne-paare", dest="ohne_paare", action="store_true",
                   help="nur die Tabellen zeigen, die Paarliste weglassen")
    s.add_argument("--max-paare", dest="max_paare", type=int, default=10,
                   help="wie viele Paare je Achse gezeigt werden (Vorgabe 10)")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter der Basis aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true",
                   help="Grenzen und Typen aus dem Schema nicht pruefen")
    s.add_argument("--referenz", action="store_true",
                   help="nur die recherchierten Vergleichswerte zeigen (Salienzband je "
                        "Anordnung, V-Oeffnungswinkel, Bauverhaeltnisse) — Fremdtext "
                        "mit Quellen, ohne Payload")
    _add_ablage(s)
    _add_globals(s, json_hilfe="der vollstaendige Vergleich als JSON — je Achse "
                               "Optionen, Paare und Spannweiten")
    s.set_defaults(fn=cmd_paarvergleich)

    s = sub.add_parser("bilddaten",
                       help="Rotorquerschnitte zeichnen, optisch bewerten lassen und eine Regel daraus ziehen")
    s.add_argument("was", choices=["erzeugen", "stand", "seite", "einlesen", "regel"])
    s.add_argument("--anzahl", type=int, default=500,
                   help="erzeugen: wie viele Varianten, die das Layouttor BESTEHEN")
    s.add_argument("--seed", type=int, default=None,
                   help="erzeugen: Startwert des Zufalls (gleicher Wert, gleiche Ziehung)")
    s.add_argument("--px", type=int, default=None,
                   help=f"Bildkante in Pixeln (Vorgabe {_BD_PX})")
    s.add_argument("--web", type=float, default=None,
                   help="erzeugen: Mindeststege in mm fuer das Tor (Vorgabe: BRIDGE_MM)")
    s.add_argument("--alle", action="store_true",
                   help="seite: auch die schon bewerteten Varianten zeigen")
    s.add_argument("--datei", help="einlesen: die von der Seite gespeicherte urteile.json")
    s.add_argument("--mittel-als", dest="mittel_als",
                   choices=["aus", "gut", "schlecht"], default="aus",
                   help="regel: was mit den mittleren Urteilen geschieht (Vorgabe: weglassen)")
    s.add_argument("--merken", action="store_true",
                   help="regel: die beste Schranke als belegte Erfahrung ablegen — "
                        "nur wenn sie den Pruefteil haelt")
    s.add_argument("--quelle", dest="quelle", help="regel --merken: Herkunftsvermerk")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="erzeugen: JSON direkt (Basis fuer die nicht gezogenen Werte)")
    g.add_argument("--payload-file", help="erzeugen: Datei mit JSON")
    g.add_argument("--from-project",
                   help="erzeugen: Basis aus ~/cae_projekte/<id>/meta.json ('last')")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben statt eines "
                        "Altprojekts")
    _add_globals(s, json_hilfe="der vollstaendige Befund als JSON")
    s.set_defaults(fn=cmd_bilddaten)

    s = sub.add_parser("lernen",
                       help="was die Toolchain aus ihren eigenen Laeufen weiss (gemessen + belegte Erfahrungen)")
    s.add_argument("was", choices=["zeige", "merke", "pruefe", "probieren"])
    s.add_argument("--regel", help="die Erfahrung in einem Satz")
    s.add_argument("--beleg", help="woran sie nachpruefbar ist — Lauf-Kennung, Zahl, Ausgabe")
    s.add_argument("--quelle", help="woher (z. B. Projekt-Id oder Befehl)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="probieren: JSON direkt")
    g.add_argument("--payload-file", help="probieren: Datei mit JSON")
    g.add_argument("--from-project",
                   help="probieren: Basis aus ~/cae_projekte/<id>/meta.json ('last')")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben statt eines "
                        "Altprojekts")
    s.add_argument("--merken", action="store_true",
                   help="probieren: die Befunde als belegte Regeln ablegen")
    s.add_argument("--polpaare", "--pole", dest="pole",
                   help="probieren: Polpaarzahlen, sonst " + str(_VERSUCH_P))
    s.add_argument("--nuten", help="probieren: Nutzahlen")
    s.add_argument("--formen", help="probieren: Bauformen, sonst alle: "
                                    + ", ".join(_MAGSHAPES))
    s.add_argument("--n_max", type=float, default=None,
                   help="probieren: Hoechstdrehzahl fuer das Fliehkrafttor")
    _add_globals(s, json_hilfe="der vollstaendige Befund als JSON")
    s.set_defaults(fn=cmd_lernen)

    s = sub.add_parser("recherche",
                       help="Internetrecherche: Websuche und Seitenabruf (fuer die Agenten)")
    s.add_argument("was", choices=["suche", "hole", "merke", "quellen"])
    s.add_argument("frage", nargs="*", help="Suchbegriffe bzw. die Adresse")
    s.add_argument("--treffer", type=int, default=5, help="Zahl der Suchtreffer (max 10)")
    s.add_argument("--zeichen", type=int, default=6000,
                   help="Hoechstlaenge des geholten Textes")
    s.add_argument("--projekt", help="Projekt-Id oder 'last' (fuer merke/quellen)")
    s.add_argument("--adresse", help="die abzulegende Seite (fuer merke)")
    s.add_argument("--notiz", help="wofuer die Quelle herangezogen wurde")
    s.add_argument("--bild", action="append", metavar="ADRESSE",
                   help="Bildadresse zum Mitladen, mehrfach angebbar")
    s.add_argument("--wert", action="append", metavar="G=ZAHL EINHEIT :: ZITAT",
                   help="entnommener Referenzwert MIT Belegstelle, mehrfach angebbar")
    _add_globals(s)
    s.set_defaults(fn=cmd_recherche)

    s = sub.add_parser("db",
                       help="Rechnungsdatenbank: Eingaben, Kennwerte MIT Herkunft, Bilder, Guete")
    s.add_argument("was", choices=["import", "liste", "zeige", "guete", "vergleich"],
                   help="import = ~/cae_projekte einlesen · liste · zeige · guete · vergleich")
    s.add_argument("--lauf", help="Lauf-Id oder Projekt-Id (fuer zeige/guete)")
    s.add_argument("--lauf-liste", nargs="*", dest="lauf_liste",
                   help="Projekt-Ids fuer den Vergleich (ohne Angabe: alle)")
    s.add_argument("--groessen", nargs="*",
                   help="Kennwerte fuer den Vergleich (ohne Angabe: die sechs wichtigsten)")
    s.add_argument("--alle", action="store_true",
                   help="auch abgebrochene Laeufe auflisten")
    s.add_argument("--limit", type=int, default=20, help="Zeilen in der Liste")
    _add_globals(s)
    s.set_defaults(fn=cmd_db)

    s = sub.add_parser("struktur",
                       help="Rotor-Festigkeit auf dem eigenen Rechensatz (ccx | z88 | aster | beide | alle) — ohne FreeCAD")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes) — "
                        "erbt ALLE Entscheidungen dieses Projekts")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben, ohne Altprojekt "
                        "— der richtige Start fuer eine NEUE Auslegung")
    s.add_argument("--projekt",
                   help="bestehendes Zielprojekt (Ordner unter ~/cae_projekte/<id>), "
                        "in das gerechnet wird — auch zusammen mit --frisch")
    s.add_argument("--set", action="append", metavar="KEY=WERT",
                   help="einzelnen Parameter aendern, mehrfach angebbar")
    s.add_argument("--force", action="store_true", help="Schemagrenzen nicht pruefen")
    s.add_argument("--solver",
                   choices=["ccx", "z88", "aster", "beide", "alle", "kontakt"],
                   default="ccx",
                   help="Loeser. 'beide' = ccx+z88, 'alle' = ccx+z88+Code Aster: "
                        "dasselbe Netz mehrfach gerechnet und gegenuebergestellt. "
                        "'kontakt' = MEHRKOERPER: Blech UND Magnete als eigene "
                        "Koerper, gekoppelt ueber kleine Anlageflaechen — der "
                        "einzige Weg, der etwas ueber den Magneten sagt. Kostet "
                        "Minuten statt Sekunden; nur CalculiX")
    s.add_argument("--mesh-anlage", dest="mesh_anlage", type=float, default=None,
                   help="Netzweite AN den Anlageflaechen [mm] (nur --solver "
                        "kontakt). Vorgabe: ein Drittel von --mesh. Dort sitzt "
                        "die Spannungsspitze, deretwegen es den Lauf gibt")
    s.add_argument("--modell", choices=("raeumlich", "eben"),
                   default="raeumlich",
                   help="Mehrkoerperlauf raeumlich (Tet4, Vorgabe) oder EBEN "
                        "(Dreiecke, ein Querschnitt mit der Paketlaenge als "
                        "Dicke). Der Lastfall ist planar und der raeumliche "
                        "Lauf haelt ohnehin beide Stirnflaechen in z -- eben "
                        "kostet gemessen 12 s statt 286 s und erlaubt dafuer "
                        "ein Anlagennetz von 0,4 statt 1,25 mm. Keine Aussage "
                        "ueber die Stirnseiten und keine Schraegung")
    s.add_argument("--ebener-zustand", dest="ebener_zustand",
                   choices=("dehnung", "spannung"), default="dehnung",
                   help="nur --modell eben: 'dehnung' (CPE3, eps_z = 0 — der "
                        "Fall, den der raeumliche Lauf rechnet, Vorgabe) oder "
                        "'spannung' (CPS3, sig_z = 0, duenne Scheibe). Beide "
                        "klammern die Antwort ein")
    s.add_argument("--mesh-magnet", dest="mesh_magnet", type=float, default=None,
                   help="Netzweite IM MAGNETKOERPER [mm] (nur --solver "
                        "kontakt). Vorgabe: wie --mesh. Das Anlagenfeld sitzt "
                        "auf den Anlagen, und die liegen auf der Eisenseite — "
                        "der Magnet selbst bleibt sonst auf dem Grundmass, "
                        "also bei 6 mm Netz etwa EIN Element ueber seine 6 mm "
                        "Dicke")
    s.add_argument("--anlage-breite", dest="anlage_breite", type=float, default=None,
                   help="Breite einer Flanken-Anlageflaeche [mm] (kontakt)")
    s.add_argument("--anlage-je-flanke", dest="anlage_je_flanke", type=int,
                   default=None, help="Anlageflaechen je Taschenflanke (kontakt)")
    s.add_argument("--anlage-ende", dest="anlage_ende", type=float, default=None,
                   help="Hoehe des Endanschlags [mm]; 0 = keiner (kontakt)")
    s.add_argument("--reibung", type=float, default=None,
                   help="Reibbeiwert Blech/Magnet — ANNAHME (kontakt)")
    s.add_argument("--magnet", default=None,
                   help="Magnetwerkstoff fuer den Mehrkoerperlauf "
                        "(ndfeb_n35 | ndfeb_n42 | ndfeb_n50 | ferrite)")
    s.add_argument("--voll", action="store_true",
                   help="voller Rotor statt Polsektor (ausser bei reinem ccx zwingend)")
    s.add_argument("--mesh", type=float, default=6.0, help="Netzweite in mm (Vorgabe 6)")
    s.add_argument("--ordnung", type=int, choices=[1, 2], default=1,
                   help="1 = Tet4 (schnell), 2 = Tet10 (genauer, nur ccx). "
                        "Bei --modell eben: CPE3/CPS3 gegen CPE6/CPS6 — die "
                        "zweite Ordnung erreicht am GROBEN Netz, was die "
                        "erste erst sechsfach feiner erreicht (Magnet-Zug "
                        "P99 16,07 gegen 13,56 MPa am selben Netz)")
    s.add_argument("--rpm", type=float, default=None,
                   help="Drehzahl (Vorgabe: target.n_max aus dem Payload)")
    s.add_argument("--kerne", type=int, default=4, help="CPU-Kerne")
    s.add_argument("--out", default=None, help="Arbeitsverzeichnis behalten")
    _add_globals(s)
    s.set_defaults(fn=cmd_struktur)

    s = sub.add_parser("topopt",
                       help="Topologieoptimierung des Rotorblechs (SKO/SIMP) — Ergebnis ist ein Dichtefeld")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--payload", help="JSON direkt")
    g.add_argument("--payload-file", help="Datei mit JSON (meta.json wird erkannt)")
    g.add_argument("--from-project",
                   help="Payload aus ~/cae_projekte/<id>/meta.json ('last' = juengstes) — "
                        "erbt ALLE Entscheidungen dieses Projekts")
    g.add_argument("--frisch", action="store_true",
                   help="neutraler Grundpayload aus den Schemavorgaben, ohne Altprojekt "
                        "— der richtige Start fuer eine NEUE Auslegung")
    s.add_argument("--projekt",
                   help="bestehendes Zielprojekt (Ordner unter ~/cae_projekte/<id>), "
                        "in das gerechnet wird — auch zusammen mit --frisch")
    s.add_argument("--set", action="append", metavar="KEY=WERT")
    s.add_argument("--force", action="store_true")
    s.add_argument("--verfahren", choices=["sko", "simp"], default="sko",
                   help="sko = spannungsgetrieben (Vorgabe, fuer ein Blech das passende), "
                        "simp = Nachgiebigkeit unter Volumenschranke")
    s.add_argument("--solver", choices=["ccx", "z88"], default="ccx")
    s.add_argument("--mesh", type=float, default=6.0, help="Netzweite in mm")
    s.add_argument("--iterationen", type=int, default=30)
    s.add_argument("--vol-ziel", type=float, default=None, dest="vol_ziel",
                   help="Volumenanteil, bei dem abgebrochen wird (SIMP: Schranke)")
    s.add_argument("--rpm", type=float, default=None)
    s.add_argument("--fest-bohrung", type=float, default=3.0, dest="fest_bohrung",
                   help="Sperrsaum am Wellensitz in mm")
    s.add_argument("--fest-rand", type=float, default=2.0, dest="fest_rand",
                   help="Sperrsaum am Rotoraussenrand in mm")
    s.add_argument("--fest-tasche", type=float, default=1.5, dest="fest_tasche",
                   help="Sperrsaum um jede Magnettasche in mm")
    s.add_argument("--kerne", type=int, default=4)
    s.add_argument("--out", default=None)
    _add_globals(s)
    s.set_defaults(fn=cmd_topopt)

    s = sub.add_parser("wait", help="auf den Abschluss eines laufenden Vorgangs warten")
    s.add_argument("--status-path", default="/status")
    s.add_argument("--timeout", type=int, default=7200)
    s.add_argument("--poll", type=float, default=5.0)
    _add_globals(s)
    s.set_defaults(fn=cmd_wait)

    s = sub.add_parser("results", help="Ergebnisse lesen (Abschnitt wählen!)")
    s.add_argument("section", nargs="?", help="Punktpfad, z. B. em.performance")
    s.add_argument("--project", help="aus ~/cae_projekte/<id>/results.json statt live; "
                                     "'last' = juengstes Projekt mit meta.json")
    s.add_argument("--sections", action="store_true", help="nur die Abschnittsnamen")
    _add_globals(s)
    s.set_defaults(fn=cmd_results)

    s = sub.add_parser("projects", help="gespeicherte Projekte auflisten")
    s.add_argument("--limit", type=int, default=30)
    _add_globals(s)
    s.set_defaults(fn=cmd_projects)

    s = sub.add_parser("raw", help="beliebige Route aufrufen (Notausgang)")
    s.add_argument("method", choices=["GET", "POST", "get", "post"])
    s.add_argument("path")
    s.add_argument("--data", help="JSON-Rumpf")
    s.add_argument("--timeout", type=int, default=TIMEOUT_S)
    _add_globals(s)
    s.set_defaults(fn=cmd_raw)

    s = sub.add_parser("routes", help="alle Routen auflisten")
    s.add_argument("--grep", help="filtern")
    _add_globals(s)
    s.set_defaults(fn=cmd_routes)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
