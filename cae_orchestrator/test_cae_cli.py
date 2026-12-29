"""Tests für die Agent-Kommandozeile (`cae_cli`) — OHNE laufenden Server.

Geprüft wird der Teil, der still falsch sein kann: das Einsortieren und Prüfen von
``--set``-Zuweisungen. Ein Tippfehler, der als neuer Schlüssel im Payload landet, wird
vom Server anstandslos angenommen und ändert an der Rechnung nichts — der Aufrufer
bekommt ein Ergebnis, das nicht zu seiner Bestellung gehört. Genau das fangen diese
Tests ab.

Das Schema wird gestellt (kein HTTP), die Schlüsselnamen entsprechen aber dem echten
``/param_schema``; ``test_schema_vs_payload`` prüft gegen den Server, wenn einer läuft,
und wird sonst übersprungen."""

import json
import os
import re
import sys

import cae_cli


# Ausschnitt aus /param_schema — dieselben Felder, dieselbe Bedeutung.
SCHEMA = {
    "slotDepth": {"key": "slotDepth", "kind": "num", "in_geom": True,
                  "lo": 5, "hi": 60, "def": 25, "int": False},
    "p":         {"key": "p", "kind": "num", "in_geom": True,
                  "lo": 1, "hi": 40, "def": 4, "int": True},
    "magShape":  {"key": "magShape", "kind": "enum", "in_geom": True,
                  "options": [{"value": "v"}, {"value": "spm"}, {"value": "delta"}]},
    "axialLen":  {"key": "axialLen", "kind": "num", "in_geom": False,
                  "lo": 30, "hi": 300, "def": 80, "int": False},
    "load_nm":   {"key": "load_nm", "kind": "num", "in_geom": False,
                  "lo": 0, "hi": 2000, "def": 5, "int": False},
    # Feinparameter (adv) — seit der Schemaerweiterung gepruefte Schluessel
    "poleArcFrac":     {"key": "poleArcFrac", "kind": "num", "in_geom": True, "adv": True,
                        "lo": 0.5, "hi": 0.98, "def": 0.83, "int": False},
    "genFluxBarrierQ": {"key": "genFluxBarrierQ", "kind": "bool", "in_geom": True,
                        "adv": True, "def": False},
    "magOrient":       {"key": "magOrient", "kind": "enum", "in_geom": True, "adv": True,
                        "options": [{"value": "transverse"}, {"value": "longitudinal"}]},
    "windingType":     {"key": "windingType", "kind": "enum", "in_geom": True, "adv": True,
                        "options": [{"value": "hairpin"}, {"value": "rundraht"}]},
}


def _payload():
    return {"project_name": "Basis", "axial_len": 120, "load_nm": 5,
            "vehicle": {"mass_kg": 1600},
            "geom": {"slotDepth": 25, "p": 3, "magShape": "delta",
                     "axialLen": 120, "magLayers": 3}}


def _apply(sets, force=False):
    pl = _payload()
    applied, errors = cae_cli.apply_sets(pl, sets, url="<ungenutzt>", force=force)
    return pl, applied, errors


def _stub_schema():
    cae_cli._SCHEMA_CACHE = dict(SCHEMA)      # param_schema() fragt dann nicht


def test_placement():
    """Schemaparameter landen laut ``in_geom``, alles Übrige dort, wo es schon liegt."""
    _stub_schema()
    pl, applied, errors = _apply(["slotDepth=30", "load_nm=250",
                                  "magLayers=2", "vehicle.mass_kg=1750"])
    assert not errors, errors
    assert pl["geom"]["slotDepth"] == 30            # in_geom
    assert pl["load_nm"] == 250                     # obere Ebene
    assert "slotDepth" not in pl and "load_nm" not in pl["geom"]
    assert pl["geom"]["magLayers"] == 2             # nur im Payload, nicht im Schema
    assert pl["vehicle"]["mass_kg"] == 1750         # Punktpfad
    assert [a["geprueft"] for a in applied] == [True, True, False, False]
    print("✓ placement: in_geom / obere Ebene / Payload-Fund / Punktpfad")


def test_types_and_bounds():
    """Grenzen weisen ab, statt zu klemmen — und ALLE Fehler kommen auf einmal."""
    _stub_schema()
    pl, applied, errors = _apply(["slotDepth=999", "p=8.5", "magShape=banane",
                                  "slotDepth=abc"])
    assert len(errors) == 4, errors
    assert "Obergrenze 60" in errors[0]
    assert "ganze Zahl" in errors[1]
    assert "banane" in errors[2] and "spm" in errors[2]
    assert "Zahl erwartet" in errors[3]
    assert not applied and pl["geom"]["slotDepth"] == 25, "nichts darf gesetzt sein"
    # untere Grenze und der gültige Randfall
    _, _, e_lo = _apply(["slotDepth=4.9"]);  assert "Untergrenze 5" in e_lo[0]
    _, ok, e_ok = _apply(["slotDepth=5", "p=40"]); assert not e_ok and len(ok) == 2
    print("✓ types_and_bounds: Grenzen/Typen weisen ab, Ränder gelten, Sammelmeldung")


def test_force_bypasses_checks():
    _stub_schema()
    pl, applied, errors = _apply(["slotDepth=999"], force=True)
    assert not errors and pl["geom"]["slotDepth"] == 999
    print("✓ force: --force hebt die Prüfung auf")


def test_typo_is_refused_with_suggestion():
    """Der eigentliche Zweck: ein erfundener Name darf NICHT im Payload landen."""
    _stub_schema()
    pl, applied, errors = _apply(["slotDepht=30", "quatsch=1", "p"])
    assert not applied and "slotDepht" not in pl["geom"] and "quatsch" not in pl
    assert "slotDepth" in errors[0], errors[0]      # Vorschlag
    assert "quatsch" in errors[1]
    assert "KEY=WERT" in errors[2]
    print("✓ typo: unbekannter Name wird abgewiesen, naher Treffer vorgeschlagen")


def test_axiallen_alias_and_mirror():
    """``axialLen`` heißt im Payload ``axial_len`` — sonst landet der Wert im Nichts."""
    _stub_schema()
    pl, applied, errors = _apply(["axialLen=150"])
    assert not errors, errors
    assert pl["axial_len"] == 150, "die Pipeline liest data['axial_len']"
    assert pl["geom"]["axialLen"] == 150, "der Spiegel muss mitgehen"
    assert "axialLen" not in pl, "kein toter Schlüssel auf der oberen Ebene"
    assert applied[0]["geprueft"] and "axial_len" in applied[0]["notiz"]
    # geprüft wird trotzdem gegen die Schemazeile von axialLen
    _, _, err = _apply(["axialLen=999"])
    assert "axialLen" in err[0] and "300" in err[0], err
    print("✓ alias: axialLen -> axial_len (+ Spiegel in geom), Grenzen greifen weiter")


def test_dotted_path_is_still_checked():
    """Der Punktpfad ist ein Umweg fuer die Ablage, kein Umweg um die Pruefung."""
    _stub_schema()
    pl, applied, errors = _apply(["geom.slotDepth=999"])
    assert errors and "Obergrenze 60" in errors[0], errors
    assert pl["geom"]["slotDepth"] == 25
    pl, applied, errors = _apply(["geom.slotDepth=30"])
    assert not errors and pl["geom"]["slotDepth"] == 30 and applied[0]["geprueft"]
    print("✓ punktpfad: umgeht die Ablage, nicht die Schemapruefung")


def test_value_parsing():
    _stub_schema()
    pl, _, errors = _apply(["magShape=v", "project_name=Test_1",
                            "vehicle.mass_kg=1750.5"])
    assert not errors, errors
    assert pl["geom"]["magShape"] == "v"            # nackter Text bleibt Text
    assert pl["project_name"] == "Test_1"
    assert pl["vehicle"]["mass_kg"] == 1750.5       # JSON-Zahl bleibt Zahl
    print("✓ parsing: JSON zuerst, sonst Text")


def test_run_routes_have_status_paths():
    """Jede Stufe braucht IHRE Statusroute — ``/status`` meldet nur die Pipeline."""
    for stage, entry in cae_cli.RUN_ROUTES.items():
        assert isinstance(entry, tuple) and len(entry) == 2, (stage, entry)
        start, status = entry
        assert start.startswith("/") and status.startswith("/"), (stage, entry)
    assert cae_cli.RUN_ROUTES["cad"][1] == "/cad_preview/status"
    assert cae_cli.RUN_ROUTES["analyse"][1] == "/status"
    print("✓ run_routes: Start- und Statusroute je Stufe getrennt gefuehrt")


def test_em3d_run_binds_its_project():
    """Ein 3D-Lauf gehoert in das Projekt, dessen Payload er rechnet.

    ``/em3d`` nimmt ohne ``project_id`` das im Server zuletzt aktive Projekt. Das
    muss nicht dasselbe sein: dann liegen 2D und 3D derselben Maschine in zwei
    Projekten, und ``em3d.compare_2d`` vergleicht zwei Fremde.
    """
    class Args:
        stage = "em3d"; frisch = False; payload_file = None; payload = None
        from_project = "PRJ_TEST"; url = None; set = []; force = False
        dry_run = True; json = True; wait = False
    import os, json as _json, tempfile
    wurzel = tempfile.mkdtemp(prefix="cli_em3d_")
    alt_root = cae_cli.PROJECTS_ROOT
    try:
        cae_cli.PROJECTS_ROOT = wurzel
        pdir = os.path.join(wurzel, "PRJ_TEST")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "meta.json"), "w", encoding="utf-8") as f:
            _json.dump({"payload": {"geom": {"p": 4}, "rpm": 3000}}, f)
        a = Args()
        pl = cae_cli._load_payload(a)
        assert getattr(a, "_pid", "") == "PRJ_TEST", "die Kennung muss haengenbleiben"
        # dieselbe Bindung, wie cmd_run sie vornimmt
        if a.stage in ("em3d", "em3d_sweep") and not pl.get("project_id"):
            pl["project_id"] = a._pid
        assert pl["project_id"] == "PRJ_TEST"
    finally:
        cae_cli.PROJECTS_ROOT = alt_root
        import shutil; shutil.rmtree(wurzel, ignore_errors=True)
    quelle = open(cae_cli.__file__, encoding="utf-8").read()
    assert 'if args.stage in ("em3d", "em3d_sweep"):' in quelle, \
        "cmd_run muss die Bindung wirklich vornehmen, nicht nur der Test"
    print("✓ em3d: der 3D-Lauf traegt die Projektkennung seines Payloads")


def test_rotor_check_verb_is_registered():
    """Das zehnte Verb muss im Parser stehen — und die Doku muss es kennen.

    ``rotor-check`` kam nach der Doku in den Baum: README, SKILL.md und dieser Test
    kannten es nicht. Ein Verb, das nur ``--help`` kennt, existiert fuer den Agenten
    nicht, denn der liest die Skill-Datei, nicht die Hilfe."""
    parser = cae_cli.build_parser()
    sub = [a for a in parser._actions if hasattr(a, "choices") and isinstance(a.choices, dict)]
    assert sub, "kein Unterbefehls-Parser gefunden"
    verbs = set(sub[0].choices)
    assert "rotor-check" in verbs, sorted(verbs)
    assert callable(getattr(cae_cli, "cmd_rotor_check", None)), "cmd_rotor_check fehlt"
    # Die Skill-Datei ist die einzige Quelle, aus der das lokale Modell Verben lernt.
    skill = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                         ".agents", "skills", "cae-orchestrator", "SKILL.md")
    if os.path.exists(skill):
        with open(skill, encoding="utf-8") as f:
            assert "rotor-check" in f.read(), \
                "SKILL.md kennt rotor-check nicht — der Agent sieht das Verb nicht"
    print(f"✓ rotor-check: im Parser registriert ({len(verbs)} Verben) und dokumentiert")


def test_rotor_check_runs_without_server():
    """Ohne ``--set`` darf ``rotor-check`` das Schema NICHT abrufen.

    ``apply_sets`` holt ``/param_schema`` nur, wenn es etwas zu pruefen gibt. Genau
    darauf beruht die Zusage 'laeuft ohne CAD und ohne Server' — sie waere still
    falsch, wenn der Pfad doch HTTP anfasst."""
    from ema_rotorcheck import rotor_layout_check

    def _explodiere(*a, **k):
        raise AssertionError("param_schema() darf hier nicht gerufen werden")

    alt = cae_cli.param_schema
    cae_cli.param_schema = _explodiere
    try:
        pl = _payload()
        applied, errors = cae_cli.apply_sets(pl, [], url="<ungenutzt>")
        assert applied == [] and errors == [], (applied, errors)
    finally:
        cae_cli.param_schema = alt

    # Und der Check selbst rechnet rein lokal.
    geom = {"statorOD": 280, "statorID": 190, "rotorOD": 188.6, "shaftD": 60,
            "slots": 36, "p": 3, "magShape": "delta", "magAngle": 94,
            "magAngle2": 94, "magDepthRel": 0.3, "magWidth": 37, "magThick": 6,
            "magDist": 13.5, "magLayers": 3, "magLayerGap": 13.5,
            "poleArcFrac": 0.83, "magGapMm": 0.1, "airGap": 0.7}
    chk = rotor_layout_check(geom)
    assert set(("ok", "fatal", "layout")) <= set(chk), sorted(chk)
    assert chk["ok"] is True, chk["fatal"]
    # Exit-Code-Vertrag: 0 = OK, 1 = abgelehnt.
    kaputt = rotor_layout_check(dict(geom, magLayerGap=0.0, magDist=0.0))
    assert kaputt["ok"] is False and kaputt["fatal"]
    print("✓ rotor-check: lokal, ohne HTTP, Ablehnung begruendet")


def test_adv_params():
    """Feinparameter werden wie jeder andere Schemaschluessel gepflegt.

    Der Punkt der Erweiterung: ``poleArcFrac`` stand in keinem Payload und fiel als
    Tippfehler durch; ``magLayers`` stand zufaellig drin und ging UNGEPRUEFT durch —
    beides falsch. Jetzt entscheidet das Schema, nicht der Zufall."""
    _stub_schema()
    pl, applied, errors = _apply(["poleArcFrac=0.9", "genFluxBarrierQ=true",
                                  "magOrient=longitudinal"])
    assert not errors, errors
    assert pl["geom"]["poleArcFrac"] == 0.9
    assert pl["geom"]["genFluxBarrierQ"] is True            # echtes Bool, keine "true"
    assert pl["geom"]["magOrient"] == "longitudinal"
    # ein Schluessel, den es vorher im Payload gar nicht gab, wird angelegt statt abgewiesen
    assert "poleArcFrac" not in _payload()["geom"]

    _, _, errors = _apply(["poleArcFrac=1.5"])
    assert errors and "Obergrenze" in errors[0], errors
    _, _, errors = _apply(["magOrient=quer"])
    assert errors and "transverse" in errors[0], errors
    print("✓ adv: Feinparameter gepflegt, Grenzen und Auswahllisten greifen")


def test_bool_kind_is_strict():
    """``genFluxBarrierQ=1`` wird abgewiesen — absichtlich.

    Die Pipeline liest den Schalter mit ``bool(...)``, und dort ist jede nichtleere
    Zeichenkette wahr. Waere 1/"ja"/"an" erlaubt, wirkte ein Tippfehler still."""
    _stub_schema()
    for schlecht in ["genFluxBarrierQ=1", "genFluxBarrierQ=0", "genFluxBarrierQ=ja"]:
        _, _, errors = _apply([schlecht])
        assert errors and "true oder false" in errors[0], (schlecht, errors)
    for gut, soll in [("genFluxBarrierQ=true", True), ("genFluxBarrierQ=false", False)]:
        pl, _, errors = _apply([gut])
        assert not errors, errors
        assert pl["geom"]["genFluxBarrierQ"] is soll
    print("✓ bool: nur true/false, kein 1/0/ja — sonst wirkt ein Tippfehler still")


def test_schreibweise_runddraht():
    """Die richtige deutsche Schreibweise darf nicht am Namen scheitern.

    Gemessen am Agentenlauf 20260907_074942: der zulaessige Wert heisst
    ``rundraht`` (ein „d"), das deutsche Wort ist ``Runddraht`` (zwei) — und
    ``ema_wicklung.ART_LABEL`` schreibt genau das hin. Der Agent gab die richtige
    Schreibweise ein, wurde abgewiesen und verbrachte danach rund 25 Minuten und
    ~60 Werkzeugaufrufe damit, sich den Unterschied zwischen zwei Zeichenketten
    vorzurechnen. Der Alias kostet drei Zeilen.
    """
    _stub_schema()
    pl, applied, errors = _apply(["windingType=runddraht"])
    assert not errors, errors
    assert pl["geom"]["windingType"] == "rundraht", pl["geom"]["windingType"]
    # und es wird GESAGT, dass umgeschrieben wurde — still waere schlimmer.
    assert applied and "rundraht" in (applied[0].get("notiz") or ""), applied
    print("✓ Schreibweise: 'runddraht' wird als 'rundraht' gelesen und gemeldet")


def test_enumwert_bekommt_vorschlag():
    """Ein unbekannter WERT bekommt denselben Vorschlag wie ein unbekannter NAME.

    Fuer Schluessel gab es den ``difflib``-Vorschlag laengst; fuer Werte fehlte er,
    und ein Tippfehler endete in „unbekannt. Zulaessig: …" ohne Hinweis darauf,
    welcher der aufgezaehlten Werte gemeint war.
    """
    _stub_schema()
    _, _, errors = _apply(["windingType=hairpn"])
    assert errors and "Meinten Sie 'hairpin'?" in errors[0], errors
    # Ein Wert, der nach nichts aussieht, bekommt keinen erfundenen Vorschlag.
    _, _, errors = _apply(["magShape=xyzzy"])
    assert errors and "Meinten Sie" not in errors[0], errors
    print("✓ Auswahllisten: Vorschlag bei Tippfehler, keiner bei Unsinn")


def test_frischer_payload_baut_aus_waenden():
    """``--frisch`` liefert eine Tasche, die das Layouttor besteht — ohne Raten.

    Genau hier scheiterte der Agentenlauf viermal hintereinander: die Tasche stand
    2,45 / 0,15 / 1,96 mm ausserhalb des Rotors bzw. kollidierte um 0,77 mm mit dem
    Nachbarpol, und jeder Versuch war ein neuer Ratewurf auf ``magDepthRel``,
    ``magWidth`` und ``magDist``.
    """
    import ema_rotorcheck as RC
    import ema_topology as T
    g = cae_cli.frischer_payload()["geom"]
    assert g["pocketMode"] == "wand", g.get("pocketMode")
    chk = RC.rotor_layout_check(g, min_web_mm=T.WAND_QACHSE_MM)
    assert chk["ok"], chk["fatal"][:1]
    assert chk["layout"]["min_web_found_mm"] >= T.WAND_QACHSE_MM - 1e-6
    # Und der Sitz steht im Payload, nicht nur im Kopf des Bauers.
    assert g["magWidth"] > 0 and g["magDist"] > 0
    print(f"✓ --frisch: Tasche aus Waenden — magWidth {g['magWidth']} mm, "
          f"magDist {g['magDist']} mm, magDepthRel {g['magDepthRel']}")


def test_schema_has_no_second_geom_table():
    """``in_geom`` kommt aus dem Schema selbst, nicht aus einer Liste in server.py.

    Solange beide Seiten dieselbe Menge fuehrten, konnte ein neuer Schluessel im Schema
    bekannt und beim Payload-Bau unbekannt sein — der Wert landete dann still eine
    Ebene zu hoch. Prueft die Quelle, nicht die Route (laeuft ohne Server)."""
    import ema_text2ema as T2E
    # inverterVdc/inverterImax stehen bewusst auf der GRUNDebene und nicht bei den
    # Feinparametern: sie beschreiben nicht eine Feinheit der Maschine, sondern die
    # Quelle, an der sie haengt -- ohne sie ist jede Aussage ueber Spannungsgrenze,
    # Feldschwaechung und I_s die einer 800-V-Maschine.
    # ``pocketMode`` steht seit dem Wandmodus ebenfalls auf der Grundebene: er
    # entscheidet, ob ``magDepthRel``/``magDist`` Eingaben oder abgeleitete Werte
    # sind. Als Feinparameter waere er von Text->Auslegung und von der
    # Parametertabelle nicht erreichbar gewesen -- und genau die beiden Zahlen
    # daneben haetten dann etwas anderes bedeutet, als dort steht.
    alt = {"statorOD", "statorID", "rotorOD", "shaftD", "shaftBoreD", "slots",
           "slotDepth", "p", "magShape", "magAngle", "magDepthRel", "magWidth",
           "magThick", "magDist", "nAx", "nCirc", "inverterVdc", "inverterImax",
           "pocketMode"}
    basis = {k for k, v in T2E.SCHEMA.items() if v.get("geom") and not v.get("adv")}
    assert basis == alt, f"Basis-geom hat sich verschoben: {basis ^ alt}"
    assert all("geom" in v for v in T2E.SCHEMA.values() if v.get("adv")), \
        "jeder Feinparameter braucht eine ausdrueckliche Ebene"
    # Text->Auslegung darf von der Erweiterung nichts merken
    assert len(T2E._validate({})) == len(alt) + 10, "adv darf nicht in den Entwurf sickern"
    print(f"✓ ebenen: in_geom aus EINER Quelle, {sum(1 for v in T2E.SCHEMA.values() if v.get('adv'))} "
          f"Feinparameter halten Text->Auslegung heraus")


def test_schema_vs_payload():
    """Gegen den laufenden Server: jeder Schemaschlüssel muss im Payload ankommen.

    Das ist der Test, der die _ALIAS-Tabelle ehrlich hält — driftet ``/param_schema``
    gegen das Payload-Vokabular, schlägt er an, statt dass Werte still verschwinden."""
    cae_cli._SCHEMA_CACHE = None          # sonst gewinnt das Stub-Schema der Tests davor
    try:
        schema = cae_cli.param_schema(cae_cli.DEFAULT_URL)
    except SystemExit:
        print("– schema_vs_payload: uebersprungen (kein Server auf :5000)")
        return
    except Exception:
        print("– schema_vs_payload: uebersprungen (kein Server auf :5000)")
        return
    root = cae_cli.PROJECTS_ROOT
    metas = [os.path.join(root, d, "meta.json") for d in os.listdir(root)
             if os.path.exists(os.path.join(root, d, "meta.json"))]
    if not metas:
        print("– schema_vs_payload: uebersprungen (kein Projekt mit meta.json)")
        return
    quelle = max(metas, key=os.path.getmtime)
    with open(quelle, encoding="utf-8") as f:
        pl = json.load(f)["payload"]

    def _fehlend(p):
        aus = []
        for key, spec in schema.items():
            name = cae_cli._ALIAS.get(key, key)
            wo = p.get("geom", {}) if (spec.get("in_geom") and name == key) else p
            if name not in wo:
                aus.append(f"{key} -> erwartet in {'geom' if wo is not p else 'payload'}")
        return aus

    roh = _fehlend(pl)

    # Zwei Ursachen, und sie brauchen zwei verschiedene Antworten:
    #
    #   (a) Der Payload ist AELTER als der Schemaschluessel. Dann fehlt der Wert
    #       in dieser einen Datei, aber jeder neue Lauf bringt ihn mit, weil
    #       ``server._payload_auffuellen`` aus denselben Schemavorgaben
    #       auffuellt, aus denen auch ``--frisch`` speist. Das ist kein Fehler,
    #       sondern das Alter der Datei — und ``_ALIAS`` nachzuziehen waere hier
    #       genau die falsche Antwort.
    #
    #   (b) Auch der aufgefuellte Payload kennt den Schluessel nicht. DANN sind
    #       Schema und Payload-Vokabular wirklich auseinander, und die Werte
    #       verschwinden still. Nur darauf schlaegt der Test an.
    try:
        import server
        voll = server._payload_auffuellen(pl)
    except Exception:                                        # noqa: BLE001
        voll = pl
    echt = _fehlend(voll)

    assert not echt, ("Schema und Payload driften: " + "; ".join(echt)
                      + " — auch nach dem Auffuellen aus den Schemavorgaben "
                        "fehlen sie. _ALIAS in cae_cli.py nachziehen oder den "
                        "Schluessel im Payload-Vokabular ergaenzen.")
    if roh:
        print(f"✓ schema_vs_payload: alle {len(schema)} Schemaschluessel kommen an. "
              f"{len(roh)} davon fehlen in {os.path.basename(os.path.dirname(quelle))}/"
              f"meta.json, weil diese Datei aelter ist als die Schluessel "
              f"({', '.join(k.split(' ->')[0] for k in roh)}) — jeder neue Lauf "
              f"bringt sie mit.")
    else:
        print(f"✓ schema_vs_payload: alle {len(schema)} Schemaschluessel im Payload gefunden")


def test_fehlendes_modul_ist_kein_geometriebefund():
    """Ein ModuleNotFoundError im Netzbau darf nicht wie eine Absage an die
    Auslegung aussehen.

    Gemessen am 11.09.2026 (s. BEFUNDE.md): ``python3 cae_cli.py struktur``
    meldete ``Vernetzung fehlgeschlagen: No module named 'gmsh'`` mit Exit 1.
    Exit 1 heisst in dieser CLI **Gegenstelle** -- also „das Werkzeug hat
    gerechnet und sagt Nein zu deiner Geometrie"; wer das liest, aendert
    ``magDist`` und bekommt denselben Satz. ``gmsh`` wird erst IM Aufruf
    importiert, der Fehler faellt deshalb genau in den Fang, der fuer „gmsh
    kommt mit dieser Geometrie nicht zurecht" gebaut ist.

    Und ``feld2d``/``feld3d`` gaben dafuer die nackte ``4`` zurueck -- in dieser
    CLI die **Zeitueberschreitung**, was zum Vergroebern des Netzes einlaedt und
    nichts hilft.
    """
    import io as _io
    import contextlib

    def melde(e, was):
        fehler = _io.StringIO()
        with contextlib.redirect_stderr(fehler):
            code = cae_cli._oertlicher_fehlschlag(e, was)
        return code, fehler.getvalue()

    # (1) Fehlendes Modul -> Bedienfehler, und der Text nennt den Interpreter.
    code, txt = melde(ModuleNotFoundError("No module named 'gmsh'", name="gmsh"),
                      "Vernetzung")
    assert code == cae_cli.EXIT_USAGE, f"fehlendes Modul -> Exit {code}, erwartet 2"
    assert code != cae_cli.EXIT_REMOTE, "darf NICHT als Gegenstelle gelten"
    assert code != cae_cli.EXIT_TIMEOUT, "und schon gar nicht als Zeitueberschreitung"
    assert "gmsh" in txt, "das fehlende Modul wird benannt"
    assert sys.executable in txt, "der Interpreter wird benannt — er ist die Ursache"
    assert "NICHT beanstandet" in txt, ("es muss dastehen, dass an der Auslegung "
                                        "nichts geprueft wurde")
    assert "fehlgeschlagen" not in txt, ("'fehlgeschlagen' waere die falsche "
                                          "Faehrte: der Schritt hat nie begonnen")

    # (2) Die Grossschreibung des Schrittes bleibt stehen — ein '.lower()' machte
    #     aus '3-D-Netzbau' ein '3-d-netzbau'.
    _, txt3 = melde(ModuleNotFoundError("x", name="gmsh"), "3-D-Netzbau")
    assert "3-D-Netzbau" in txt3, txt3

    # (3) Jeder ANDERE Fehler bleibt ein echter Fehlschlag der Rechnung.
    for fehler in (RuntimeError("Netz entartet"),
                   ValueError("Tasche ausserhalb des Rotors")):
        code, txt = melde(fehler, "Feldlauf")
        assert code == cae_cli.EXIT_REMOTE, f"{fehler!r} -> Exit {code}, erwartet 1"
        assert "Feldlauf fehlgeschlagen" in txt, txt
        assert type(fehler).__name__ in txt, "der Fehlertyp steht dabei"

    # (4) Kein Exit-Code als nackte Zahl mehr — genau diese zwei Literale waren
    #     die Ursache des Zeitueberschreitungs-Befunds.
    quelle = open(os.path.join(os.path.dirname(os.path.abspath(cae_cli.__file__)),
                               "cae_cli.py"), encoding="utf-8").read()
    nackt = re.findall(r"_die\(f?\"[^\"]*\",\s*\d\)", quelle)
    assert not nackt, f"Exit-Code als Literal statt als Konstante: {nackt}"

    # (5) Alle Fundstellen gehen durch DENSELBEN Helfer — mehrere Abschriften
    #     waeren die, die beim naechsten Mal auseinanderlaufen.
    #
    # **Gepruefte wird die EIGENSCHAFT, nicht die Anzahl** (geaendert am
    # 07.10.2026). Hier stand `rufe == 7`, und die Zahl war schon zweimal
    # gewandert, ohne dass sich an der Sache etwas geaendert haette: 5 -> 7 mit
    # dem zweiten Feldweg, dann 9, weil `axial` vier Fundstellen hat und
    # `maschinenart` eine, die in der Aufzaehlung fehlte. Ein roter Test, dessen
    # Meldung eine falsche Erwartung aufzaehlt, kostet beim naechsten Mal die
    # Zeit, die er sparen sollte. Gemeint ist: jedes Verb, das ein schweres
    # Modul ERST IM AUFRUF importiert, faengt seinen Fehlschlag mit diesem
    # Helfer — und es gibt keinen zweiten.
    rufe = quelle.count("return _oertlicher_fehlschlag(e")
    assert rufe >= 5, f"nur {rufe} Aufrufe — faengt ein Verb seinen Fehlschlag selbst?"
    # Jeder lokale Fang MUSS der Helfer sein: ein `except Exception` um einen
    # Loeser- oder Netzaufruf, das mit `_die(` endet, waere die Abschrift.
    _verben = set()
    for _m in re.finditer(r"_oertlicher_fehlschlag\(e", quelle):
        _vor = quelle[:_m.start()]
        _d = re.findall(r"^def (cmd_\w+)", _vor, re.M)
        if _d:
            _verben.add(_d[-1])
    assert {"cmd_struktur", "cmd_topopt", "cmd_feld2d", "cmd_feld3d",
            "cmd_axial"} <= _verben, (
        f"ein Verb mit spaetem Import fehlt: {sorted(_verben)}")
    assert "def _oertlicher_fehlschlag" in quelle, "und der Helfer ist EINER"
    print("✓ fehlendes Modul: Bedienfehler statt Geometriebefund, Interpreter "
          "genannt, echte Fehlschlaege bleiben Exit 1, keine nackten Exit-Codes")


def test_bericht_verb_ist_da():
    """Ein Knopf, den nur die Oberflaeche hat, ist fuer den Agenten nicht
    vorhanden — derselbe Grund, aus dem es `studie` und `zielwert` als Verben
    gibt. Die fuenf Berichtswege hingen alle an Knoepfen."""
    import cae_cli
    par = cae_cli._parser() if hasattr(cae_cli, "_parser") else None
    quelle = open(os.path.join(os.path.dirname(os.path.abspath(cae_cli.__file__)),
                               "cae_cli.py"), encoding="utf-8").read()
    assert "def cmd_bericht(" in quelle
    assert 'sub.add_parser("bericht"' in quelle
    for art in ("liste", "studie", "reihe", "elmer", "eigen"):
        assert '"%s"' % art in quelle, art
    # `run fluidx3d` ist erreichbar
    assert '"fluidx3d":   ("/fluidx3d"' in quelle, "run fluidx3d fehlt"
    # die Studie legt im Store ab (sonst sieht der Bericht sie nicht)
    assert "studie_anlegen" in quelle and "PS.ablegen" in quelle
    assert "--felder" in quelle
    # und `wait` gibt die gerechneten Auswege aus
    assert 'st.get("vorschlaege")' in quelle
    assert "Vorgeschlagen ist nicht gewaehlt" in quelle
    print("✓ CLI: bericht-Verb, run fluidx3d, Studien-Store, Wege im wait")


def test_skill_kennt_die_neuen_wege():
    """Die drei Koepfe lesen EINE SKILL.md. Steht ein Verb nicht darin, wird es
    nicht benutzt — auch wenn es existiert."""
    # ..../ai-workspace/cae_orchestrator/test_cae_cli.py -> ai-workspace/.agents/…
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     ".agents", "skills", "cae-orchestrator", "SKILL.md")
    if not os.path.exists(p):
        print("• SKILL.md nicht gefunden — uebersprungen")
        return
    t = open(p, encoding="utf-8").read()
    for was in ("`bericht`", "--art reihe", "--bausteine", "fluidx3d",
                "shaftBore", "--felder", "jeder Weg nachgeprueft"):
        assert was in t, was
    print("✓ SKILL.md: Bericht, fluidx3d, Wellenparameter und die Tor-Wege stehen drin")


def test_systempaket_verb_und_subprocess():
    import argparse
    import tempfile
    from unittest.mock import patch, MagicMock
    # Sicherstellen, dass subprocess im Modul importiert ist (Regression E-94)
    assert hasattr(cae_cli, "subprocess"), "subprocess fehlt in cae_cli.py"
    with tempfile.TemporaryDirectory() as tmp:
        pid = "20261229_Test_Syspaket"
        pdir = os.path.join(tmp, pid)
        os.makedirs(pdir)
        with open(os.path.join(pdir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"payload": {"load_nm": 350, "rpm_from": 5500, "rpm_to": 20000}}, f)
        with open(os.path.join(pdir, "results.json"), "w", encoding="utf-8") as f:
            json.dump({"summary": {"T_peak_max_Nm": 350.0, "max_safe_rpm": 20000}}, f)
        calls = []

        def fake_run(cmd, **kw):
            if any("cae_cli.py" in str(x) for x in cmd):
                calls.append(cmd)
                verb = cmd[4]
            else:
                verb = "other"
            m = MagicMock()
            m.returncode = 0
            m.stdout = f"OK {verb}"
            m.stderr = ""
            return m

        args = argparse.Namespace(
            projekt=pid, from_project=None, url="http://127.0.0.1:5000",
            art="planeten", stufen=1, i=9.5, verzahnung="schraeg",
            moment=None, drehzahl=None, anzahl=1, layout="rohr",
            ohne_ablage=False, json=False,
        )
        alt_proj = cae_cli._projekt_pfad
        cae_cli._projekt_pfad = lambda name: pdir if name == pid else None
        try:
            with patch.object(cae_cli.subprocess, "run", side_effect=fake_run):
                rc = cae_cli.cmd_systempaket(args)
        finally:
            cae_cli._projekt_pfad = alt_proj
        assert rc == 0, f"systempaket rc={rc}"
        assert [c[4] for c in calls] == ["getriebe", "umrichter", "platine"], calls
        rechn = os.path.join(pdir, "rechnungen")
        assert os.path.isdir(rechn) and any("systempaket" in fn for fn in os.listdir(rechn))
    print("✓ CLI: systempaket ruft getriebe, umrichter, platine sauber in Reihenfolge auf (E-94)")


if __name__ == "__main__":
    test_placement()
    test_types_and_bounds()
    test_force_bypasses_checks()
    test_typo_is_refused_with_suggestion()
    test_axiallen_alias_and_mirror()
    test_dotted_path_is_still_checked()
    test_value_parsing()
    test_run_routes_have_status_paths()
    test_em3d_run_binds_its_project()
    test_rotor_check_verb_is_registered()
    test_rotor_check_runs_without_server()
    test_adv_params()
    test_bool_kind_is_strict()
    test_schreibweise_runddraht()
    test_enumwert_bekommt_vorschlag()
    test_frischer_payload_baut_aus_waenden()
    test_schema_has_no_second_geom_table()
    test_schema_vs_payload()
    test_fehlendes_modul_ist_kein_geometriebefund()
    test_bericht_verb_ist_da()
    test_skill_kennt_die_neuen_wege()
    test_systempaket_verb_und_subprocess()
    print("\nALLE CAE-CLI-TESTS BESTANDEN ✅")
