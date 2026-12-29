"""Target-value optimisation: LLM-steered search over a fast analytical evaluator.

The user fixes hard CONSTRAINTS (must hold), FREE parameters with ranges (may be
changed), and an OBJECTIVE metric (maximise / minimise / hit a target). Each
candidate design is scored by a FreeCAD/FEM-FREE fast evaluator (~0.5 s): EM field
at low resolution → analytical Kt / torque, steady-state LPTN thermal, analytical
structural sweep, analytical mass. A local LLM (see ema_report.DEFAULT_MODEL) reads the
(params→metrics) history and proposes the next batch of candidates; deterministic
clamping + feasibility filtering keep it safe. The best feasible design is returned
so the caller can run the FULL pipeline once on the winner.

There is no LLM in the analysis itself — the LLM only steers the search.
"""

import json
import math
import random
import re
import urllib.request

import ema_llm as _llm

import ema_analysis
import ema_thermal
from ema_report import OLLAMA_URL, DEFAULT_MODEL, DEFAULT_NUM_CTX

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)

# ── Free parameters the optimiser may vary ───────────────────────────────────
# key → geom field (or special), label, default range, numeric type
import ema_grenzen as _GRENZEN

FREE_PARAMS = {
    "magWidth":    {"geom": "magWidth",    "label": "Magnet-Länge [mm]",      "lo": 3,   "hi": 300, "type": float},
    "magThick":    {"geom": "magThick",    "label": "Magnet-Dicke [mm]",      "lo": 1,   "hi": 60,  "type": float},
    "magAngle":    {"geom": "magAngle",    "label": "Öffnungswinkel [°]",     "lo": 40,  "hi": 170, "type": float},
    "magAsym":     {"geom": "magAsym",     "label": "Asymmetrie V [°]",       "lo": -60, "hi": 60,  "type": float},
    "magDist":     {"geom": "magDist",     "label": "Steg-Abstand [mm]",      "lo": 0,   "hi": 80,  "type": float},
    "magDepthRel": {"geom": "magDepthRel", "label": "Position (Radius) [0–1]","lo": 0.3, "hi": 0.95,"type": float},
    "slotDepth":   {"geom": "slotDepth",   "label": "Nuttiefe [mm]",          "lo": 2,   "hi": 150, "type": float},
    "p":           {"geom": "p",           "label": "Polpaare",               "lo": 1,   "hi": 40,  "type": int},
    "axial":       {"special": "axial",    "label": "Blechpaketlänge [mm]",   "lo": 5,   "hi": 600, "type": float},
    "airgap":      {"special": "airgap",   "label": "Luftspalt Stator-Rotor [mm]",
                    # Grenzen aus ema_grenzen.LUFTSPALT_MM -- eine Quelle fuer alle Wege.
                    "lo": _GRENZEN.LUFTSPALT_MM[0], "hi": _GRENZEN.LUFTSPALT_MM[1], "type": float},
    # Der eine Hebel, der die SAETTIGUNG bewegt -- und er fehlte hier, waehrend
    # er im Schema (0,2...0,8) laengst stand. Weil `ema_wicklung.nutgeometrie`
    # die Nutbreite als festen Anteil der Nutteilung setzt, kuerzt sich die
    # Teilung aus B_zahn heraus: B_zahn = B_gap/((1-slotWidthRatio)*k_fe). Die
    # Nutzahl bewegt die Zahnflussdichte also NICHT (24/36/48/60 Nuten geben
    # gemessen alle 1,2500 T), dieser Wert dagegen von 0,962 auf 1,786 T. Ohne
    # ihn konnte eine Suche gegen die Saettigung gar nichts ausrichten.
    # Enger geklemmt als das Schema: unter 0,25 wird die Nut zum Schlitz (kein
    # Kupfer), ueber 0,7 der Zahn zum Steg.
    # Die Zahl der Leistungselektroniken. Ganzzahlig, und sie bewegt in diesem
    # Modell NUR die Spannungsreserve: die Durchflutung bleibt (s.
    # ema_umrichter). Als Studienachse ist gerade das die Auskunft -- bewegt
    # sich Kt darueber, ist die Bruecke in `umrichter()` falsch.
    "inverterAnzahl": {"geom": "inverterAnzahl", "label": "Leistungselektroniken",
                       "lo": 1, "hi": 8, "type": int},
    "slotWidthRatio": {"geom": "slotWidthRatio", "label": "Nutbreite/Nutteilung [-]",
                       "lo": 0.25, "hi": 0.70, "type": float},
    "magGap":      {"geom": "magGapMm",    "label": "Magnet-Luftspalt [mm]",  "lo": 0.05,"hi": 0.3, "type": float},
    # Welle und Wellenbohrung. `haelt_magnete` ist hier nicht Kosmetik: der
    # Wellendurchmesser bewegt in `pocketMode="position"` JEDE Bauform die
    # Magnete mit, und im Wandmodus immer noch Speiche, Bar und PMa-SynRM
    # (gemessen 12.09.2026). Eine Studie darueber verglich damit zwei Dinge auf
    # einmal — Welle UND Magnetlage — und die Kurve haette gezeigt, was man
    # nicht gefragt hat. Mit dem Merker friert `_apply_params` die Magnete auf
    # ihrer Ausgangslage ein, bevor es die Welle setzt.
    "shaftD":    {"geom": "shaftD", "label": "Wellendurchmesser [mm]",
                  "lo": 8.0, "hi": 400.0, "type": float, "haelt_magnete": True},
    "shaftBore": {"geom": "shaftBoreD", "label": "Wellenbohrung (innen) [mm]",
                  "lo": 0.0, "hi": 380.0, "type": float, "haelt_magnete": True},
}

# Metrics the evaluator produces (objective / constraints pick from these)
METRICS = {
    "Kt":           {"label": "Kt [Nm/A]",            "unit": "Nm/A"},
    "T_maxwell":    {"label": "Maxwell-Moment [Nm]",  "unit": "Nm"},
    "B_gap":        {"label": "B_gap [T]",            "unit": "T"},
    "max_safe_rpm": {"label": "max. sichere Drehzahl","unit": "U/min"},
    "mass_g":       {"label": "Rotor+Magnet-Masse",   "unit": "g"},
    "T_magnet":     {"label": "T_Magnet",             "unit": "°C"},
    "T_winding":    {"label": "T_Wicklung",           "unit": "°C"},
    "P_total":      {"label": "Verluste P_ges",       "unit": "W"},
    # Die vierte Grenze, seit 13.09.2026 gerechnet (``ema_saettigung``, ueber die
    # Flusserhaltung aus B_gap). Sie stand im gemeinsamen Bewerter, wurde aber
    # NIRGENDS angezeigt: `_STUDY_METRICS` filtert ueber genau diese Tabelle, und
    # `/optimize/meta` liefert sie an die Browser-Oberflaeche. Ein Kennwert, den
    # der Bewerter fuehrt und keine Tabelle kennt, ist fuer die Studie und fuer
    # die Zielwertsuche im Browser nicht vorhanden.
    "B_zahn":       {"label": "B_Zahn [T]", "unit": "T"},
    "B_joch":       {"label": "B_Joch [T]", "unit": "T"},
    "B_eisen":      {"label": "B_Eisen (Engstelle) [T]", "unit": "T"},
    "saettigung":   {"label": "Saettigung (Ausnutzung)", "unit": "-"},
}


def _materials(payload):
    import ema_pipeline as P
    mat    = P.LAMINATES.get(payload.get("rotor_lam", "m270_35a"),  P.LAMINATES["m270_35a"])
    st_mat = P.LAMINATES.get(payload.get("stator_lam", "m270_35a"), P.LAMINATES["m270_35a"])
    hp_mat = P.HAIRPIN_MATS.get(payload.get("hairpin_mat", "cu_etp"), P.HAIRPIN_MATS["cu_etp"])
    mag    = P.MAGNETS.get(payload.get("magnet", "ndfeb_n35"),       P.MAGNETS["ndfeb_n35"])
    return mat, st_mat, hp_mat, mag


def _clamp(params):
    out = {}
    for k, v in params.items():
        spec = FREE_PARAMS.get(k)
        if spec is None or v is None:
            continue
        try:
            v = spec["type"](v)
        except (TypeError, ValueError):
            continue
        out[k] = max(spec["lo"], min(spec["hi"], v))
    return out


def magnetlage(geom):
    """Die ABSOLUTE Lage der Magnete dieser Geometrie — Sitzradius, Versatz,
    Neigung, Laenge, Dicke je Schenkel. Zum Vergleichen, nicht zum Einsetzen."""
    import ema_topology
    try:
        legs, _ = ema_topology.magnet_legs(geom)
    except Exception:                                        # noqa: BLE001
        return None
    return [(round(l.r_pos, 6), round(l.offset, 6), round(l.tilt, 8),
             round(l.length, 6), round(l.thickness, 6)) for l in legs] or None


def magnete_halten(basis_geom, neu_geom):
    """Die Magnete an ihrer ABSOLUTEN Stelle halten, wenn sich die Welle
    geaendert hat — ohne das Modell anzufassen.

    Der Grund steht in `ema_topology._common`:

        r_pos = r_shaft + (r_rot - r_shaft) * magDepthRel

    ``magDepthRel`` ist eine RELATIVE Lage zwischen Welle und Rotorrand. Waechst
    die Welle, wandert der Sitz zwangslaeufig mit — nicht aus Versehen, sondern
    per Definition. Wer den Wellendurchmesser durchfaehrt und die Magnete stehen
    lassen will, muss also die relative Lage zurueckrechnen:

        magDepthRel_neu = (r_pos_alt - r_shaft_neu) / (r_rot - r_shaft_neu)

    **Ein erster Entwurf fror die Schenkel statt dessen als ``customLegs`` ein.
    Das war falsch** und faellt nur auf, wenn man nachmisst: fuer ``custom``
    kennt `estimate_saliency` kein Salienzband und `_analytical_Bgap` summiert
    anders — am selben Ausgangspunkt kamen bei U 0,711 statt 0,630 T heraus und
    bei der Speiche 0,469 statt 0,551 T. Eine Studie haette damit nicht die
    Welle gezeigt, sondern den Modellwechsel.

    **Wo es nicht geht, wird es gesagt:** bei Speiche und Bar spannt der Magnet
    den Ringraum zwischen Welle und Rand aus; eine dickere Welle MUSS ihn
    kuerzen, sonst raegte er in die Welle. Das ist Physik und kein Artefakt.
    Returns ``(geom, hinweis)`` — ``hinweis`` ist leer, wenn alles steht.
    """
    lage_alt = magnetlage(basis_geom)
    if lage_alt is None:
        return neu_geom, ""
    g = dict(neu_geom)
    try:
        r_rot = float(g["rotorOD"]) / 2.0
        r_sh_neu = float(g["shaftD"]) / 2.0
        r_pos_alt = float(lage_alt[0][0])
        spanne = r_rot - r_sh_neu
        if spanne > 1e-6:
            rel = (r_pos_alt - r_sh_neu) / spanne
            if 0.0 <= rel <= 1.0:
                g["magDepthRel"] = rel
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return neu_geom, ""
    lage_neu = magnetlage(g)
    if lage_neu == lage_alt:
        return g, ""
    if lage_neu is None:
        return neu_geom, ""
    # Was bleibt, ist echte Geometrie: benennen statt verschweigen.
    dr = max(abs(a[0] - b[0]) for a, b in zip(lage_alt, lage_neu))
    dl = max(abs(a[3] - b[3]) for a, b in zip(lage_alt, lage_neu))
    teile = []
    if dr > 0.01:
        teile.append("Sitzradius um bis zu %.2f mm" % dr)
    if dl > 0.01:
        teile.append("Magnetlaenge um bis zu %.2f mm" % dl)
    if not teile:
        return g, ""
    return g, ("Die Magnete lassen sich bei dieser Bauform (%s) nicht ganz "
               "halten — %s. Der Magnet spannt hier den Ringraum zwischen Welle "
               "und Rand aus; eine andere Welle aendert ihn zwangslaeufig."
               % (basis_geom.get("magShape", "?"), " und ".join(teile)))


def _apply_params(base_geom, base_axial, params):
    geom = dict(base_geom)
    axial = float(base_axial)
    _halten = any((FREE_PARAMS.get(k) or {}).get("haelt_magnete") for k in params)
    for k, v in params.items():
        spec = FREE_PARAMS.get(k)
        if not spec:
            continue
        if spec.get("special") == "axial":
            axial = float(v)
            # Auch IN die Geometrie schreiben. Sonst traegt `geom` weiter die
            # Laenge des Ausgangsentwurfs, waehrend `axial` daneben die neue
            # fuehrt — und jeder Aufrufer, der nur `geom` bekommt, rechnet die
            # falsche Maschine (Befund 12.09.2026: `Kt` stand ueber 40…120 mm
            # still). Zwei Wahrheiten ueber dieselbe Groesse sind eine zu viel.
            geom["axialLen"] = axial
        elif spec.get("special") == "airgap":
            # stator-rotor air gap drives the stator bore: statorID = rotorOD + 2·gap
            geom["statorID"] = float(geom["rotorOD"]) + 2.0 * float(v)
        else:
            geom[spec["geom"]] = spec["type"](v)
    if _halten:
        # NACH dem Setzen: die relative Lage wird gegen die neue Welle
        # zurueckgerechnet, damit der absolute Sitzradius stehen bleibt.
        geom, _hin = magnete_halten(base_geom, geom)
        if _hin:
            geom["_magnetlage_hinweis"] = _hin
    return geom, axial


def _wickelbar(geom) -> dict:
    """Laesst sich die Wicklung in k Dreiphasensysteme teilen?

    Dasselbe Tor wie `_baubar` und `_stimmig`, nur fuer die Leistungselektronik:
    `slots % 3k`, bei `sektoriert` zusaetzlich eine ganze Polzahl je Sektor.
    Ohne das liefert eine Studie ueber `inverterAnzahl` auch fuer k = 5 und 7
    saubere Kennwerte, obwohl 36 Nuten sich darauf nicht teilen lassen -- und
    eine Kurve, die durch unbaubare Punkte laeuft, sieht aus wie ein Verlauf.

    Bei k = 1 ist nichts zu teilen; dann ist es immer wahr und kostet nichts.
    """
    try:
        import ema_umrichter
        if ema_umrichter.anzahl(geom) <= 1:
            return {"wickelbar": True, "wickelbar_grund": ""}
        w = ema_umrichter.wickelbar(geom)
        return {"wickelbar": bool(w["ok"]),
                "wickelbar_grund": (w.get("grund") or "")[:160]}
    except Exception:                                            # noqa: BLE001
        return {"wickelbar": True, "wickelbar_grund": ""}


def _stimmig(geom) -> dict:
    """Passen die Radien ueberhaupt ineinander? -- das Tor, das `_clamp` fehlt.

    ``_clamp`` klemmt jeden Parameter **einzeln** gegen sein ``lo``/``hi`` und
    kennt keine Beziehung zwischen ihnen. Eine Wellenbohrung von 190 mm in einer
    39-mm-Welle verletzt keine einzelne Schranke und ist trotzdem kein Bauteil.

    Gemessener Anlass (13.09.2026, s. ``BEFUNDE.md``): eine Suche auf
    Leistungsdichte fuhr ``shaftD`` von 96 auf 39,3 mm herunter und ``shaftBore``
    zugleich von 110 auf 190,1 mm hinauf. ``ema_screen.massen_und_kosten``
    rechnete daraus eine **negative** Wellenmasse (-49,05 kg), die Gesamtmasse
    fiel von 72,97 auf 35,24 kg, und der Zielwert stieg um Faktor 74. Der
    Optimierer hatte keine Maschine verbessert, sondern ein Loch im Massenmodell
    gefunden -- dieselbe Sorte Fehler wie das fehlende Layouttor und die
    fehlende Saettigung, nur eine Ebene tiefer.

    Die Regel wird **nicht neu erfunden**: ``ema_text2ema._validate`` erzwingt
    die radiale Ordnung seit jeher (statorOD > statorID > rotorOD > shaftD >
    shaftBoreD, Bohrung mindestens 2 mm unter der Welle). Sie lief nur auf dem
    Suchpfad nicht mit, weil ``_validate`` dort nie gerufen wird.

    Sitzt im **gemeinsamen** Bewerter, damit Zielwertsuche, Parameterstudie,
    Magnetfeinschliff und Ausreizen sie zugleich sehen -- nicht eine von vieren.
    Reine Algebra, Kosten null gegen den Feldlauf daneben.
    """
    try:
        so = float(geom.get("statorOD") or 0.0)
        si = float(geom.get("statorID") or 0.0)
        ro = float(geom.get("rotorOD") or 0.0)
        sd = float(geom.get("shaftD") or 0.0)
        sb = float(geom.get("shaftBoreD") or 0.0)
        for a, b, wie in ((so, si, "statorOD > statorID"),
                          (si, ro, "statorID > rotorOD"),
                          (ro, sd, "rotorOD > shaftD")):
            if a <= b:
                return {"stimmig": False,
                        "stimmig_grund": f"{wie} verletzt ({a:.2f} <= {b:.2f} mm)"}
        # Dieselbe Schranke wie ema_text2ema._validate: 2 mm Wand als Mindestmass.
        if sb > 0.0 and sb >= sd - 2.0:
            return {"stimmig": False,
                    "stimmig_grund": (f"Wellenbohrung {sb:.2f} mm passt nicht in "
                                      f"eine Welle von {sd:.2f} mm "
                                      f"(mindestens 2 mm Wand)")}
        return {"stimmig": True, "stimmig_grund": ""}
    except (TypeError, ValueError) as exc:                       # noqa: BLE001
        return {"stimmig": False, "stimmig_grund": f"Radien unlesbar: {exc}"}


def _saettigung(geom, axial, perf, iq, id_, st_mat) -> dict:
    """Was das Eisen tragen MUSS -- die vierte Grenze, die bisher fehlte.

    Der FDM hier ist linear (``MU_R_IRON = 500``) und ``_analytical_Bgap`` hat
    keinen Eisenterm; das Moment waechst in diesem Bewerter also linear mit dem
    Strom weiter, als gaebe es kein Eisen. Fuer eine Zielwertsuche ist das
    dieselbe Falle wie das fehlende Layouttor: sie dreht den Strom hoch und
    bekommt Moment, weil das Einzige, was sie stoppen wuerde, nicht im Modell
    steht.

    Gerechnet wird ueber die FLUSSERHALTUNG (``ema_saettigung``), nicht aus dem
    Feldbild: |B| im Statoreisen ist bei den hier benutzten Aufloesungen
    **nicht konvergent** (gemessen 56...73 % Streuung ueber N = 300...800, s.
    ``BEFUNDE.md``), waehrend ``B_gap`` ausdruecklich aufloesungsunabhaengig ist.

    Additiv: ein neuer Schluessel, den niemand lesen MUSS. Wer ihn liest --
    ``ema_leistung``, die Parameterstudie, eine Nebenbedingung der
    Zielwertsuche -- bekommt die Saettigung ohne weiteres Zutun.
    """
    try:
        import ema_saettigung
        e = ema_saettigung.bewerten(geom, axial, float(perf["B_gap_T"]),
                                    iq, id_, st_mat or "m270_35a")
        return {"B_zahn": e["B_zahn_T"], "B_joch": e["B_joch_T"],
                "B_eisen": e["wert_T"], "B_sat": e["B_sat_T"],
                "saettigung": e["ausnutzung"], "engstelle": e["engstelle"]}
    except Exception:                                            # noqa: BLE001
        # Eine fehlende Nebenangabe darf den Bewerter nicht werfen -- sie fehlt
        # dann, und `None` ist unterscheidbar von "geprueft und in Ordnung".
        return {"B_zahn": None, "B_joch": None, "B_eisen": None,
                "B_sat": None, "saettigung": None, "engstelle": ""}


def _baubar(geom, axial_mm=None, rpm_to=None) -> dict:
    """Laesst sich diese Zeichnung ueberhaupt bauen? — das Layouttor in Millisekunden.

    Gemessener Anlass (13.09.2026, s. ``BEFUNDE.md``): eine Polpaar-Studie ueber
    p = 1…8 lieferte fuer JEDEN Punkt Kennwerte, obwohl bei p = 7 und p = 8 die
    Magnettaschen benachbarter Pole **einander durchdringen** (bei p = 8 um
    1,25 mm, Stegbreite −1,253 mm). Der schnelle Bewerter rechnet rein
    analytisch: ``alpha_i = n_legs·magWidth/pole_pitch`` ist ein VERHAELTNIS und
    merkt nichts davon, dass der Zaehler nicht mehr in den Nenner passt.

    Das ist nicht nur eine haessliche Kurve. ``_analytical_Bgap`` waechst mit
    genau dieser Ueberdeckung, also **belohnt die Zielgroesse das Unbaubare**:
    an derselben Maschine gemessen steigt Kt von 0,314 (letzter baubarer Punkt)
    auf 0,401 jenseits des Tors — die Zielwertsuche haette den Rotor mit
    ueberlappenden Taschen zum Sieger erklaert.

    Die Pruefung sitzt deshalb HIER, im gemeinsamen Bewertungskern: so sehen sie
    Parameterstudie, Zielwertsuche und Magnetfeinschliff zugleich, und nicht
    eine von dreien. Sie kostet nichts gegen den FDM-Lauf daneben (reine 2-D-
    Algebra) und ist dieselbe, die die Pipeline als Stufe 0 fuehrt — kein
    zweites Abstandsmass, das danebenlaufen koennte.
    """
    try:
        import ema_rotorcheck
        tor = ema_rotorcheck.rotor_layout_check(geom)
    except Exception as e:                                   # noqa: BLE001
        # Ein Tor, das selbst scheitert, darf keinen Bewerter mitreissen — aber
        # es darf auch nicht als „baubar" durchgehen.
        return {"baubar": None, "baubar_grund": f"nicht pruefbar: {type(e).__name__}"}
    if tor.get("flussweg") == "axial":
        # **Nicht „unbaubar" -- nicht ZUSTAENDIG.** Dieser ganze Bewerter
        # rechnet Zylinderringe mal Blechpaketlaenge; fuer eine Scheibe ist er
        # kein ungenaues Modell, sondern ein anderes. `baubar=False` bleibt
        # trotzdem richtig (jede unzulaessige Loesung rangiert unter jeder
        # zulaessigen), nur sagte der Grund bis zum 16.10.2026 etwas ueber
        # Magnettaschen, die es dort nicht gibt -- und `leistung` brach damit
        # mit „nicht baubar: Axialfluss: dieses Tor prueft Magnettaschen …" ab.
        # Derselbe Befund wie im 3-D-Pfad, eine Etage tiefer.
        return {"baubar": False, "baubar_art": "flussweg",
                "baubar_grund":
                    "Axialfluss: dieser schnelle Bewerter rechnet die "
                    "ZYLINDERmaschine (Ringe mal Blechpaketlaenge). Die "
                    "Scheibe rechnet `cae_cli.py axial` (Stufe 1 analytisch, "
                    "Stufe 2 abgewickelter Mehrschnitt); verglichen wird sie "
                    "mit `paarvergleich` ueber `ema_axial_vergleich`."}
    if not tor.get("ok"):
        grund = (tor.get("fatal") or tor.get("warnings")
                 or ["Layouttor nicht bestanden"])[0]
        return {"baubar": False, "baubar_grund": str(grund)[:200]}
    # **Und das Tor der MASCHINENART, dasselbe, das der Lauf fuehrt.**
    # ``rotor_layout_check`` prueft Magnettaschen, und ein Kaefig-,
    # Schenkelpol- oder Ankerlaeufer hat keine: fuer die vier magnetlosen
    # Bauarten war ``baubar = True`` hier also eine Aussage ueber Taschen, die
    # es nicht gibt -- leer bestanden. Genau dieser Fehler stand am 19.09.2026
    # schon einmal in ``cae_cli.py rotor-check`` („Layout OK" mit Exit 0,
    # waehrend der Lauf dieselbe Maschine an der Polbefestigung abwies), und
    # die Abhilfe ist dieselbe: das Tor der Pipeline RUFEN statt eine zweite
    # Fassung daneben zu halten.
    if axial_mm:
        try:
            import ema_pipeline as _PL
            # **Die Drehzahl MUSS mit.** Das Tor liest `rpm_to` und rechnet
            # die Polbefestigung nur, wenn sie > 0 ist -- ohne sie haette
            # dieser Aufruf genau den Teil uebersprungen, um den es geht
            # (gemessen: ein 2-x-M6-Schenkelpol ging ohne `rpm_to` als
            # „baubar" durch).
            _PL._gate_laeufer({"geom": geom, "axial_len": float(axial_mm),
                               "rpm_to": float(rpm_to or 0.0)},
                              None, fatal=True)
        except Exception as e:                               # noqa: BLE001
            # Das Tor sagt Nein auf ZWEI Weisen, und beide heissen Nein:
            # ``AuslegungReisst`` (Flussbarrieren, Schenkelpol, Kaefig -- mit
            # gerechneten Entlastungswegen) und ein nacktes ``RuntimeError``
            # (der GSM-Zweig: Ankerwicklung, Kommutator, Kommutierung; dort
            # ist der Umbau auf ``AuslegungReisst`` nie passiert, s.
            # BEFUNDE.md). Nur ``RuntimeError`` zu ignorieren hiesse, die
            # Gleichstrommaschine als die einzige ungeprueft durchzulassen.
            # Jeder ANDERE Fehlertyp ist ein nicht pruefbares Tor und wird als
            # solcher gemeldet, nicht als „baubar".
            if type(e).__name__ in ("AuslegungReisst", "RuntimeError"):
                return {"baubar": False, "baubar_art": "laeufer",
                        "baubar_grund": str(e)[:200]}
            return {"baubar": None,
                    "baubar_grund": f"Laeufertor nicht pruefbar: "
                                    f"{type(e).__name__}: {str(e)[:80]}"}
    return {"baubar": True, "baubar_grund": ""}


def _eval_geom(geom, axial, mats, op, cooling, T_amb, sweep_rpms, N=140):
    """FreeCAD/FEM-free metric evaluation for an ALREADY-built geometry dict.

    This is the shared evaluation core: EM field at low resolution → analytical
    Kt/torque, steady-state LPTN thermal, analytical mass + structural sweep.
    ``evaluate_fast`` (parametric search) and the per-magnet layout optimiser
    (``ema_design_optimize``) both call this so the metrics stay identical. Works
    for any ``magShape`` incl. ``"custom"`` (the custom legs/barriers in ``geom``
    are honoured by ``run_em_analysis`` unchanged)."""
    mat, st_mat, hp_mat, mag = mats
    _Br, _mu = ema_analysis.Br_NdFeB, ema_analysis.MU_R_MAG
    ema_analysis.Br_NdFeB, ema_analysis.MU_R_MAG = mag["Br"], mag["mu_r"]
    try:
        # Die Baulaenge MIT hineingeben: sie wird hier neben der Geometrie
        # gefuehrt (`_apply_params` gibt sie getrennt zurueck), und ohne sie
        # rechnete `run_em_analysis` auf festen 80 mm — an diesem Bewerter
        # haengen Zielwertsuche, Parameterstudie, Magnet-Feinoptimierer und die
        # Vorsortierung der KI-Entwuerfe (s. `BEFUNDE.md`, 12.09.2026).
        em   = ema_analysis.run_em_analysis(geom, N=N, rotor_angle=0.0,
                                            axial_mm=axial)
        perf = em["performance"]
        rpm_t   = op["rpm_thermal"]
        # **Der Betriebspunkt der MASCHINENART, nicht der des FDM.**
        #
        # Gemessen am 17.10.2026 ueber alle fuenf Bauarten am frischen
        # Payload: dieser Bewerter gab fuenfmal Ziffer fuer Ziffer dasselbe
        # heraus -- ``Kt`` 0,0410 Nm/A und ``B_gap`` 0,6300 T --, waehrend der
        # Betriebspunkt der Art 0,041 / 0,052 / 0,018 / 0,052 / 0,0968 Nm/A
        # sagt (PSM / ASM / SynRM / EESM / GSM). Beim Reluktanzlaeufer war die
        # Studie damit um Faktor **2,3 zu hoch**, bei der Gleichstrommaschine
        # um **2,4 zu niedrig** -- und es war nicht zu sehen, denn eine Kurve
        # mit falschem Niveau sieht aus wie eine Kurve.
        #
        # Die Ursache ist dieselbe wie am 20.09.2026 eine Etage tiefer im
        # Rasterer: ``run_em_analysis`` eicht seine Amplitude auf
        # ``_analytical_Bgap``, und die rechnet aus ``Br_NdFeB`` und
        # ``magThick``. Eine Formel ohne Magnet ist fuer eine magnetlose
        # Maschine keine. Die Pipeline hat dafuer seit jenem Tag
        # ``_perf_der_art``; dieser Bewerter -- der Kern von Parameterstudie,
        # Zielwertsuche, ``screen``, ``leistung``, ``ausreizen`` und der
        # Vorsortierung der KI-Entwuerfe -- rief sie nicht. Gerufen wird
        # jetzt genau SIE und keine zweite Fassung daneben.
        #
        # Fuer die PSM aendert sich nichts (``quelle = "fdm"``, derselbe Wert
        # Ziffer fuer Ziffer); fuer die vier anderen verschieben sich Kt,
        # B_gap und jeder daraus gerechnete Strom -- in die richtige Richtung.
        #
        # **Was NICHT mitwandert, steht in ``perf_quelle``:** Verluste und
        # Temperaturen unten kommen weiter aus ``ema_thermal`` auf dem
        # PSM-Weg (Magnetwirbelstrom statt Kaefig-, Erreger- oder
        # Buerstenverlust). Das ist eine benannte Grenze und keine stille.
        perf_quelle = "fdm"
        try:
            import ema_pipeline as _PA
            perf, perf_quelle = _PA._perf_der_art(
                {}, geom, axial, rpm_t, op["load_nm"], perf)
        except Exception:                                    # noqa: BLE001
            # Ein Betriebspunkt, der selbst scheitert, darf den Bewerter nicht
            # mitreissen -- aber er darf auch nicht als geprueft durchgehen.
            perf_quelle = "fdm (Art nicht gerechnet)"
        iq, id_ = ema_analysis.estimate_dq_currents(
            geom, rpm_t, op["load_nm"], b_gap_t=perf["B_gap_T"], rpm_base=op["rpm_base"])

        # Kein zweiter, belasteter Solve fuer das Maxwell-Moment. Gemessen: die
        # Tangentialkomponente im Luftspalt ist bei diesen Aufloesungen
        # IDENTISCH NULL -- ``_sample_airgap`` faellt darauf zurueck, sobald das
        # aufgeloeste Luftband schmaler als 2,5 Bildpunkte ist, und das ist es
        # hier immer (N=140 ueber 350 mm Gebiet sind 2,5 mm je Punkt bei 0,7 mm
        # Spalt). Ein Lastlauf kostete also und lieferte garantiert 0,0.
        # ``T_maxwell`` bleibt deshalb das, was ``run_em_analysis`` sagt -- und
        # das ist jetzt ``None`` statt 0,0, wo es nicht aufgeloest ist.
        # Gibt es diesen Betriebspunkt ueberhaupt? `estimate_dq_currents` klemmt
        # den Strom still auf die Umrichtergrenze -- alles dahinter waere sonst
        # aus einem Anschlag gerechnet und saehe wie ein Betriebspunkt aus.
        # (Gemessen an einer Luftspalt-Studie: Verluste standen bei ~3900 W
        # still, waehrend B_gap um 28 % fiel, daneben 375 °C Magnettemperatur.)
        erb = ema_analysis.moment_erreichbar(
            geom, perf, axial, rpm_t, op["load_nm"], op["rpm_base"],
            max(sweep_rpms) if sweep_rpms else rpm_t, mag)
        if erb.get("erreichbar") is False:
            import ema_pipeline as _P
            ss = _P._struct_sweep(geom, mat, sweep_rpms)
            max_safe = next((x["rpm"] for x in reversed(ss)
                             if x["safety_factor"] >= 1.5), ss[0]["rpm"])
            caps = ema_thermal.compute_capacities(geom, axial, mat, st_mat,
                                                  hp_mat, mag)
            m = caps["_masses_g"]
            # Was NICHT vom Betriebspunkt abhaengt, bleibt stehen; was daran
            # haengt, ist `None` und nicht 0,0 -- eine Null liest sich wie ein
            # gerechnetes Ergebnis (dieselbe Regel wie in `ema_asm`).
            return {
                "Kt":           round(perf["Kt_Nm_per_A"], 4),
                "T_maxwell":    (None if perf.get("T_maxwell_Nm") is None
                                 else round(perf["T_maxwell_Nm"], 2)),
                "B_gap":        round(perf["B_gap_T"], 4),
                "max_safe_rpm": round(float(max_safe), 0),
                "mass_g":       round(float(m.get("rotor", 0) + m.get("magnet", 0)), 0),
                "T_magnet":     None,
                "T_winding":    None,
                "P_total":      None,
                "erreichbar":   False,
                "grund":        erb.get("grund", ""),
                "T_moeglich_Nm": erb.get("T_moeglich_Nm"),
                "perf_quelle":  perf_quelle,
                **_baubar(geom, axial, max(sweep_rpms) if sweep_rpms else None),
                **_stimmig(geom),
                **_wickelbar(geom),
            }

        losses = ema_thermal.compute_losses(geom, axial, rpm_t, iq, id_, perf,
                                            mat, st_mat, hp_mat, mag)
        G  = ema_thermal.conductances(geom, axial, cooling, rpm_t)
        Tn = ema_thermal.solve_steady(G, losses, T_amb)
        caps = ema_thermal.compute_capacities(geom, axial, mat, st_mat, hp_mat, mag)
        masses = caps["_masses_g"]
        mass = float(masses.get("rotor", 0) + masses.get("magnet", 0))
        import ema_pipeline as P
        ss = P._struct_sweep(geom, mat, sweep_rpms)
        max_safe = next((s["rpm"] for s in reversed(ss) if s["safety_factor"] >= 1.5),
                        ss[0]["rpm"])
        return {
            "Kt":           round(perf["Kt_Nm_per_A"], 4),
            "T_maxwell":    (None if perf.get("T_maxwell_Nm") is None
                             else round(perf["T_maxwell_Nm"], 2)),
            "B_gap":        round(perf["B_gap_T"], 4),
            "max_safe_rpm": round(float(max_safe), 0),
            "mass_g":       round(mass, 0),
            "T_magnet":     round(Tn["T_magnet"], 1),
            "T_winding":    round(Tn["T_winding"], 1),
            "P_total":      round(losses["P_total"], 1),
            # Woher Kt und B_gap kommen -- "fdm" oder das Modul der Bauart.
            # Ohne diese Angabe ist nicht zu sehen, ob eine Kurve auf dem
            # Betriebspunkt ihrer Maschinenart steht oder auf dem eines
            # Magneten, den die Maschine nicht hat.
            "perf_quelle":  perf_quelle,
            **_baubar(geom, axial, max(sweep_rpms) if sweep_rpms else None),
            **_stimmig(geom),
            **_wickelbar(geom),
            **_saettigung(geom, axial, perf, iq, id_, st_mat),
        }
    except Exception as e:
        return {"error": str(e)[:160]}
    finally:
        ema_analysis.Br_NdFeB, ema_analysis.MU_R_MAG = _Br, _mu


def evaluate_fast(base_geom, base_axial, params, mats, op,
                  cooling, T_amb, sweep_rpms, N=140):
    """FreeCAD/FEM-free metric evaluation for one candidate parameter set."""
    geom, axial = _apply_params(base_geom, base_axial, params)
    return _eval_geom(geom, axial, mats, op, cooling, T_amb, sweep_rpms, N=N)


# ── feasibility + fitness ────────────────────────────────────────────────────

def _violation(metrics, constraints):
    """0 if all constraints hold, else a positive normalised total violation."""
    if "error" in metrics:
        return 1e9
    if metrics.get("wickelbar") is False:
        # Eine Wicklung, die sich nicht in k Systeme teilen laesst, ist keine
        # Loesung -- rangiert wie das Unbaubare.
        return 1e8
    if metrics.get("stimmig") is False:
        # Radien, die nicht ineinander passen: rangiert wie das Unbaubare. Ohne
        # diese Zeile gewinnt der Kandidat mit der negativen Wellenmasse.
        return 1e8
    if metrics.get("baubar") is False:
        # Eine Zeichnung, die sich nicht bauen laesst, ist keine Loesung -- auch
        # dann nicht, wenn ihre Kennwerte die besten sind. Und sie SIND die
        # besten: `_analytical_Bgap` waechst mit der Polbedeckung
        # (`n_legs*magWidth/pole_pitch`), und genau die waechst, wenn die
        # Magnete einander zu durchdringen beginnen. Gemessen am 13.09.2026
        # (s. BEFUNDE.md) steigt Kt an einer 305-mm-Maschine von 0,314 am
        # letzten baubaren Punkt auf 0,401 jenseits des Tors: **die Zielgroesse
        # belohnte das Unbaubare**, und nichts widersprach.
        #
        # Rangiert wie eine unerreichbare Auslegung -- unter jeder gueltigen,
        # aber ueber einem echten Fehler (1e9): ein Kandidat, den man nur nicht
        # bauen kann, ist immer noch mehr als einer, der die Rechnung wirft.
        return 1e8
    if metrics.get("erreichbar") is False:
        # WICHTIG: ohne diese Zeile saehe eine unerreichbare Auslegung
        # BEDINGUNGSFREI aus -- ihre Kennzahlen sind `None`, und die Schleife
        # unten ueberspringt `None`. Sie wuerde also jede Nebenbedingung
        # "erfuellen" und koennte gewinnen. Sie rangiert stattdessen unter jeder
        # erreichbaren Loesung, aber ueber einem echten Fehler (1e9).
        return 1e8
    tot = 0.0
    for c in constraints:
        val = metrics.get(c["metric"])
        if val is None:
            continue
        v, lim = float(val), float(c["value"])
        scale = abs(lim) if abs(lim) > 1e-6 else 1.0
        if c["op"] == ">=" and v < lim:
            tot += (lim - v) / scale
        elif c["op"] == "<=" and v > lim:
            tot += (v - lim) / scale
    return tot


def _fitness(metrics, objective, constraints):
    """Higher = better. Infeasible designs rank below every feasible one."""
    viol = _violation(metrics, constraints)
    if "error" in metrics:
        return -1e12
    if viol > 1e-9:
        return -1e9 - viol
    val = metrics.get(objective["metric"])
    if val is None:
        return -1e9
    val = float(val)
    goal = objective.get("goal", "max")
    if goal == "min":
        return -val
    if goal == "target":
        return -abs(val - float(objective.get("target", val)))
    return val


# ── LLM proposal ─────────────────────────────────────────────────────────────

def _ollama_chat(messages, timeout=120):
    body = json.dumps({"model": DEFAULT_MODEL, "messages": messages, "stream": False,
                       "think": False,          # s. ema_report.call_ollama
                       "options": {"temperature": 0.6, "num_ctx": DEFAULT_NUM_CTX,
                                   "num_predict": 900}}).encode()
    # EINE Stelle fuer alle sechs Anlaufstellen (`ema_llm`): lokal geht der Rumpf
    # UNVERAENDERT weiter -- Byte fuer Byte dieselbe Anfrage wie vorher --, ein
    # API-Anbieter aus dem Katalog wird uebersetzt. Der Rumpf oben bleibt
    # absichtlich unangetastet: haette jeder Aufrufer eine neue Schnittstelle
    # bekommen, waere jede der sechs Stellen eine eigene Gelegenheit gewesen,
    # das lokale Verhalten zu verschieben.
    resp = _llm.senden(json.loads(body), "chat", timeout=timeout)
    return _THINK_RE.sub("", (resp.get("message", {}) or {}).get("content", "")).strip()


def _extract_array(txt):
    m = re.search(r"\[.*\]", txt, re.DOTALL)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
        return [a for a in arr if isinstance(a, dict)]
    except Exception:
        return []


def _random_params(free):
    return {f["param"]: round(random.uniform(f["min"], f["max"]), 4) for f in free}


def _llm_propose(objective, constraints, free, history, k):
    ranges = {f["param"]: [f["min"], f["max"]] for f in free}
    # compact history: only params + objective metric + feasibility
    hist = [{"params": h["params"],
             "metrics": {mk: h["metrics"].get(mk) for mk in
                         ({objective["metric"]} | {c["metric"] for c in constraints})
                         if mk in h["metrics"]},
             "feasible": h["feasible"]}
            for h in history[-18:]]
    sys = (
        "Du bist ein Optimierungs-Assistent für E-Maschinen-Auslegung. Du schlägst "
        "neue Parameter-Kandidaten vor, um ein Ziel zu erreichen.\n"
        f"FREIE PARAMETER mit erlaubten Bereichen [min,max]: {json.dumps(ranges)}\n"
        f"ZIEL: {objective['goal']} von '{objective['metric']}'"
        + (f" → Zielwert {objective.get('target')}" if objective.get('goal') == 'target' else "") + "\n"
        f"HARTE RANDBEDINGUNGEN (müssen gelten): {json.dumps(constraints)}\n"
        f"BISHERIGE VERSUCHE (params→metrics, feasible): {json.dumps(hist, ensure_ascii=False)}\n\n"
        f"Schlage GENAU {k} neue, vielversprechende Parameter-Kombinationen vor "
        "(nutze die Trends; erkunde auch unerprobte Bereiche). Halte jeden Wert "
        "strikt im erlaubten Bereich. Antworte NUR mit einem JSON-Array aus "
        "Objekten, jedes mit genau den freien Parametern als Schlüssel. Kein Text."
    )
    try:
        arr = _extract_array(_ollama_chat([{"role": "system", "content": sys},
                                           {"role": "user", "content": "Nächste Kandidaten als JSON-Array:"}]))
    except Exception:
        arr = []
    out = [_clamp(a) for a in arr if a]
    out = [a for a in out if a]
    while len(out) < k:                     # pad with random if the LLM under-delivered
        out.append(_clamp(_random_params(free)))
    return out[:k]


# ── main loop ────────────────────────────────────────────────────────────────

def optimize(spec, progress_cb=None):
    """spec = {base_payload, objective:{metric,goal,target?}, constraints:[{metric,op,value}],
    free:[{param,min,max}], iterations, batch}. Returns result dict."""
    def log(msg, pct=None):
        if progress_cb:
            progress_cb(msg, pct)

    payload    = spec["base_payload"]
    objective  = spec["objective"]
    constraints = spec.get("constraints", [])
    free       = [f for f in spec.get("free", []) if f.get("param") in FREE_PARAMS]
    if not free:
        raise ValueError("Keine freien Parameter gewählt")
    budget = int(spec.get("iterations", 24))
    k      = max(2, int(spec.get("batch", 6)))

    base_geom  = payload["geom"]
    base_axial = float(payload.get("axial_len", base_geom.get("axialLen", 80)))
    mats       = _materials(payload)
    cooling    = payload.get("cooling", "water")
    T_amb      = float(payload.get("T_ambient", 25))
    op = {"rpm_thermal": float(payload.get("rpm_to", 20000)),
          "rpm_base":    float(payload.get("rpm_from", 5000)),
          "load_nm":     float(payload.get("load_nm", 5))}
    rpm_hi     = float(payload.get("rpm_to", 20000))
    sweep_rpms = [round(rpm_hi * f) for f in (0.2, 0.35, 0.5, 0.65, 0.8, 0.9, 1.0)]

    history = []
    best = {"fitness": -1e18, "params": None, "metrics": None}

    def consider(params):
        m = evaluate_fast(base_geom, base_axial, params, mats, op,
                          cooling, T_amb, sweep_rpms)
        fit = _fitness(m, objective, constraints)
        feasible = ("error" not in m) and _violation(m, constraints) <= 1e-9
        history.append({"params": params, "metrics": m, "feasible": feasible, "fitness": fit})
        nonlocal best
        if fit > best["fitness"]:
            best = {"fitness": fit, "params": params, "metrics": m, "feasible": feasible}
        return m, feasible

    # Round 0: base design + random seeds
    base_params = {}
    for f in free:
        spc = FREE_PARAMS[f["param"]]
        if spc.get("special") == "axial":
            cur = base_axial
        elif spc.get("special") == "airgap":
            sid, rod = base_geom.get("statorID"), base_geom.get("rotorOD")
            cur = (float(sid) - float(rod)) / 2.0 if (sid is not None and rod is not None) else None
        else:
            cur = base_geom.get(spc["geom"])
        if cur is not None:
            base_params[f["param"]] = spc["type"](cur)
    seeds = [_clamp(base_params)] + [_clamp(_random_params(free)) for _ in range(k - 1)]
    log(f"Starte Optimierung: {len(free)} freie Parameter, {len(constraints)} Randbedingungen, Budget {budget}", 5)
    for i, p in enumerate(seeds):
        consider(p)
        log(f"Seed {i+1}/{len(seeds)} bewertet", 5 + int(10 * (i + 1) / len(seeds)))

    # LLM-steered rounds
    done = len(history)
    while done < budget:
        n = min(k, budget - done)
        log(f"LLM schlägt {n} neue Kandidaten vor… ({done}/{budget})",
            15 + int(80 * done / budget))
        cands = _llm_propose(objective, constraints, free, history, n)
        for p in cands:
            m, feas = consider(p)
            done += 1
            tag = "✓" if feas else "✗"
            ov = m.get(objective["metric"], "—") if "error" not in m else "FEHLER"
            log(f"  {tag} {objective['metric']}={ov}  [{done}/{budget}]",
                15 + int(80 * done / budget))

    # Best result
    bm = best["metrics"] or {}
    log(f"Fertig. Beste {'zulässige ' if best['feasible'] else ''}Lösung: "
        f"{objective['metric']}={bm.get(objective['metric'],'—')} "
        f"(feasible={best['feasible']})", 100)
    history_sorted = sorted(history, key=lambda h: h["fitness"], reverse=True)
    return {
        "best_params":   best["params"],
        "best_metrics":  best["metrics"],
        "best_feasible": best["feasible"],
        "objective":     objective,
        "constraints":   constraints,
        "n_evaluated":   len(history),
        "top":           history_sorted[:10],
    }
