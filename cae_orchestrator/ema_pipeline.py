"""Full E-machine analysis pipeline: Geometry → EM → Structural FEM → Post-processing."""

import math, io, base64, os, json, re, datetime, subprocess, shutil
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
from matplotlib.colors import PowerNorm
from matplotlib.lines import Line2D

from freecad_runner import run_freecad_script
from ema_freecad   import build_full_motor_script, build_rotor_fem_script
from ema_rotorcheck import rotor_layout_check, rotor_stress_check
from ema_rotorcheck import entlastung as rotor_entlastung, _bore_hoop_mpa
import ema_maschinenart


class AuslegungReisst(RuntimeError):
    """Ein Tor haelt den Lauf an — MIT gerechneten Auswegen.

    Gemeldet als: „wenn die Festigkeit nicht reicht, sagt er nur 'Analyse
    fehlgeschlagen'." Eine nackte Absage ist bei diesem Tor besonders aermlich,
    denn die Ringspannung ist eine geschlossene Formel: jeder Hebel darin laesst
    sich nach dem zulaessigen Wert aufloesen (``ema_rotorcheck.entlastung``).
    Die Ausnahme traegt die Wege deshalb mit, der Server reicht sie in den
    Zustand, und die Oberflaeche macht Knoepfe daraus.

    **Vorgeschlagen ist nicht gewaehlt.** Jeder Weg nennt seinen Preis; welcher
    gegangen wird, ist eine Auslegungsentscheidung und bleibt beim Menschen —
    dieselbe Haltung wie bei `ema_asm`s „nicht erreichbar, weil …".
    """

    def __init__(self, text, wege=None, befund="", tor="",
                 befunde=None, hinweise=None):
        super().__init__(text)
        self.wege = list(wege or [])
        self.befund = befund or ""
        self.tor = tor or ""
        # ALLES, was offen ist -- nicht nur das Tor, das angehalten hat.
        self.befunde = list(befunde or ([befund] if befund else []))
        self.hinweise = list(hinweise or [])


#: Was ein VOLLER Lauf anfasst. `stages=None` heisst „alles", und das Tor muss
#: dann auch alles pruefen -- sonst ginge genau der volle Lauf durch, der die
#: Scheibe durch CAD und Struktur-FEM schickt.
_ALLE_STUFEN = {"geometry", "field", "structural", "thermal", "drivecycle"}


def _gate_maschinenart(data: dict, state: dict | None = None,
                       stufe: str = "feld", stufen: set | None = None) -> None:
    """Tor VOR der Physik: traegt diese Pipeline die gewaehlte Maschinenart?

    Die ganze Rechenkette dieses Moduls -- Luftspaltfeld aus ``Br_NdFeB``,
    ``Kt = 1.5*p*psi_pm``, Entmagnetisierung, Kurzschlussstrom, Magnettaschen --
    setzt einen **Permanentmagneten** voraus. Wer hier eine Asynchron- oder
    Reluktanzmaschine hineinreicht, bekaeme ohne dieses Tor keine Fehlermeldung,
    sondern **PSM-Zahlen unter einem anderen Namen**: das Feld aus Magneten, die
    es nicht gibt, ein Moment ohne Schlupf, eine Entmagnetisierungsreserve fuer
    einen Laeufer aus Blech und Aluminium.

    Genau dieser Fehler ist beim Fahrzyklus schon einmal passiert (WLTP als
    Voreinstellung an einem Fahrrad) -- er faellt nicht auf, weil nichts
    widerspricht. Deshalb wird hier abgewiesen und nicht ersetzt.

    Analytisch (Paarvergleich, ``ema_asm``) ist die ASM getragen, und seit
    ``ema_em2d_harm`` auch die Feldstufe -- aber **nicht auf diesem Weg**. Die
    Feldstufe der Pipeline ist die 2-D-FDM: reell, linear, magnetostatisch, ohne
    sigma und ohne dA/dt. Ein Kaefiglaeufer ist darin grundsaetzlich nicht
    abbildbar; seine Feldstufe laeuft ueber Elmers harmonischen Loeser.
    Deshalb fragt das Tor auf der Feldstufe nicht nur, OB die Art ein Feld
    kennt, sondern ob sie es auf DIESEM Loeser kennt (``pruefe_feldweg``) -- und
    nennt sonst das richtige Werkzeug, statt nur abzuweisen.
    """
    code = ema_maschinenart.art_code(data or {})
    art = ema_maschinenart.hole(code)
    # Dasselbe Tor fuer die BAUFORM. Ein Aussenlaeufer, der durch die
    # Innenlaeufer-Kette laeuft, bekaeme keine Fehlermeldung, sondern Zahlen
    # unter fremdem Namen: ein Luftspalt aus den falschen zwei Flaechen, eine
    # Fliehkraft an einem Ring, den es nicht gibt, Magnete an einem Steg, der
    # sie gar nicht haelt. Analytisch ist der Aussenlaeufer getragen (Radien,
    # Luftspalt, Ringspannung, Magnethaltung), die Pipeline noch nicht.
    import ema_radien
    ema_radien.pruefe_bauform(data or {}, stufe)
    # Und dasselbe Tor fuer den FLUSSWEG. Eine Axialflussmaschine durch
    # diese Kette zu schicken gaebe keine Fehlermeldung, sondern Zahlen
    # unter fremdem Namen: `rated_torque` legt eine Zylinderformel auf eine
    # Scheibe, `psi_pm` nimmt `R_gap*L` fuer einen Ringraum (gemessen 1,49
    # bzw. 1,66 daneben), das Raster baut Ringe aus `hypot(X, Y)`. Zwoelf
    # solche Stellen, keine wirft einen Fehler -- BEFUNDE.md, 05.10.2026.
    import ema_fluss
    # Der LAUF wird beim Axialfluss nicht als Ganzes geprueft, sondern an
    # seinen Stufen: die Scheibe traegt Feld, Thermik und Fahrzyklus, aber
    # weder CAD noch Struktur-FEM. Den ganzen Satz abzuweisen hiesse, auch das
    # abzuweisen, was laengst geht (s. `ema_fluss.stufen_pruefen`).
    if stufe == "lauf" and ema_fluss.flussweg(data or {}) == "axial":
        # **Der Lauf wird AUFGETEILT, nicht abgewiesen** (07.10.2026). Hier
        # stand `stufen_pruefen(...)`, das wirft -- und `stages` ist aus dem
        # Browser immer `None`, also wurde der volle Satz geprueft und JEDER
        # Axiallauf aus der Oberflaeche brach an `geometry`/`structural` ab,
        # obwohl Feld, Thermik und Fahrzyklus tragen. Dieselbe Lehre wie bei den
        # Maschinenarten eine Ebene tiefer: ein Lauf, der an EINER fremden Stufe
        # haengt, rechnet nichts, statt das zu rechnen, was geht.
        # Die Verengung selbst macht `run_pipeline` (es besitzt `stages`); hier
        # wird nur protokolliert, was uebersprungen wird und was es stattdessen
        # rechnet -- stillschweigend weglassen waere schlimmer als abweisen.
        _tr, _off = ema_fluss.stufen_aufteilen(data or {}, stufen or _ALLE_STUFEN)
        if _off and state is not None:
            _log(state, "\u2299 Axialfluss: " + ", ".join(sorted(_tr))
                 + " laufen; uebersprungen " + ", ".join(sorted(_off)), 4)
            for _o in sorted(_off):
                _w = ema_fluss.STUFE_STATTDESSEN.get(_o)
                if _w:
                    _log(state, f"   \u2192 {_o}: {_w}", 4)
    else:
        ema_fluss.pruefe_flussweg(data or {}, stufe)
    if state is not None:
        _log(state, f"\U0001F6E1 Maschinenart: {art.label}", 4)
    if stufe == "feld":
        ema_maschinenart.pruefe_feldweg(code, "fdm")
        # Und dasselbe fuer den FLUSSWEG. Seit Stufe 2 traegt der Axialfluss die
        # Feldstufe -- aber ueber den abgewickelten Mehrschnitt, nicht ueber die
        # radiale FDM dieser Pipeline. Ohne diese Zeile liesse `STUFEN_AXIAL`
        # mit "feld" darin die Scheibe durch das hypot-Raster laufen.
        ema_fluss.pruefe_feldweg(data or {}, "fdm")
    elif stufe == "lauf":
        # **Der LAUF selbst wird nicht mehr an der Feldstufe abgewiesen.**
        # Gemeldet als „die Analyse kann nicht starten" -- und gemessen war es
        # genau das: von fuenf Bauarten brach die Pipeline bei VIER schon bei
        # 4 % ab, weil `_gate_maschinenart(data, state, "feld")` ganz oben
        # stand. Sie gatete damit den ganzen Lauf auf eine einzige Stufe.
        #
        # Das ist falsch, und zwar nach der eigenen Regel dieses Repos: ein
        # Weg, den nur die Kommandozeile hat, ist fuer den, der vor dem
        # Bildschirm sitzt, nicht vorhanden. Geometrie, analytische Kette,
        # Festigkeit, Thermik und Fahrzyklus traegt die Pipeline fuer ALLE
        # fuenf -- nur die quantitative Feldstufe liegt bei vieren woanders.
        # Der Lauf sagt das jetzt und rechnet weiter, statt anzuhalten.
        ema_maschinenart.pruefe_stufe(code, "analytisch")
    elif stufe == "em3d":
        # Auch "em3d" ist nicht gleich "em3d": die Pipeline rechnet hier
        # ``ema_em3d`` (magnetostatisch, Magnete als Quelle), der Kaefiglaeufer
        # dagegen ``ema_em3d_harm`` (harmonisch, Kurzschlussring als leitender
        # Koerper) -- und das ist das Verb ``feld3d``, nicht dieser Weg.
        ema_maschinenart.pruefe_em3d_weg(code, "elmer3d_stat")
    else:
        ema_maschinenart.pruefe_stufe(code, stufe)


#: Welche Maschinenart ihren Betriebspunkt selbst rechnet -- und in welchem
#: Modul. Die PSM fehlt mit Absicht: bei ihr IST der FDM die Quelle.
_ART_BETRIEBSPUNKT = {"asm": "ema_asm", "synrm": "ema_synrm",
                      "eesm": "ema_eesm", "gsm": "ema_gsm"}


def _perf_der_art(data: dict, geom: dict, axial: float, rpm: float,
                  last_nm: float, perf_fdm: dict,
                  state: dict | None = None) -> tuple:
    """Der Betriebspunkt aus dem Modul der MASCHINENART -- oder der des FDM.

    **Warum das noetig ist.** ``run_em_analysis`` eicht seine Amplitude auf
    ``_analytical_Bgap``, und die rechnet aus ``Br_NdFeB`` und ``magThick``.
    Gemessen am 20.09.2026 ueber alle fuenf Bauarten am frischen Payload kam
    deshalb fuenfmal dasselbe heraus -- ``B_gap`` 0,6300 T, ``Kt`` 0,0410 --,
    obwohl im Raster fuenf verschiedene Laeufer standen. Eine Formel ohne
    Magnet ist fuer eine magnetlose Maschine keine.

    Die vier anderen Arten rechnen ihren Betriebspunkt laengst selbst, mit
    allem, was der FDM gar nicht kennen kann: Schlupf und Magnetisierungsstrom
    (ASM), Reluktanzanteil (SynRM), Erregerstrom (EESM), Kommutierung (GSM).
    Genommen wird deshalb ihr ``perf`` -- und wo es Schluessel nicht fuehrt,
    bleibt der des FDM stehen statt einer Null.

    **Der FDM wird dabei NICHT uebersprungen** (seit dem Rasterumbau zeichnet
    er die richtige Geometrie) -- er bleibt das Bild, aus dem man sieht, wo der
    Fluss laeuft. Die Reihenfolge ist damit die beabsichtigte: erst FDM, dann
    Elmer, und die Kennzahlen dazwischen von der Art, die sie kennt.

    Gibt ``(perf, quelle)``.
    """
    try:
        import ema_maschinenart
        code = ema_maschinenart.art_code(geom)
    except Exception:                                        # noqa: BLE001
        return perf_fdm, "fdm"
    modul = _ART_BETRIEBSPUNKT.get(code)
    if not modul:
        return perf_fdm, "fdm"
    try:
        bp = __import__(modul).betriebspunkt(geom, axial, float(rpm),
                                             float(last_nm))
    except Exception as e:                                   # noqa: BLE001
        if state is not None:
            _log(state, f"\u26a0 Betriebspunkt aus {modul} nicht gerechnet "
                        f"({type(e).__name__}: {e}) \u2014 es bleibt beim "
                        f"FDM-Wert, und der ist fuer diese Bauart auf einen "
                        f"Magneten geeicht, den sie nicht hat.", 23)
        return perf_fdm, "fdm"

    # Die Module fuehren ihren Betriebspunkt teils als eigenes `perf`-Unterdict
    # (ASM/SynRM/EESM), teils flach (GSM). Beides wird gelesen; was sie NICHT
    # fuehren, bleibt beim FDM-Wert -- eine fehlende Zahl durch eine Null zu
    # ersetzen waere genau die stille Sorte Fehler, gegen die das hier steht.
    neu = dict(perf_fdm)
    quelle = dict(bp.get("perf") or {})
    for k in ("B_gap_T", "Kt_Nm_per_A", "psi_pm_Wb", "emf_peak_V",
              "emf_rms_V"):
        if k in quelle:
            neu[k] = quelle[k]
        elif k in bp:
            neu[k] = bp[k]
    if state is not None:
        _log(state,
             f"\U0001F9ED Betriebspunkt aus {modul}: B_gap "
             f"{neu.get('B_gap_T')} T, Kt {neu.get('Kt_Nm_per_A')} Nm/A "
             f"\u2014 der FDM daneben zeigt die Feldverteilung, seine "
             f"Amplitude ist auf einen Magneten geeicht und gilt fuer diese "
             f"Bauart nicht.", 23)
    return neu, modul


def _gate_laeufer(data: dict, state: dict | None = None,
                  fatal: bool = True) -> None:
    """Das Tor fuer Laeufer OHNE Magnete -- je Bauform die eigene Enge.

    ``rotor_layout_check`` prueft Magnettaschen; ein Kaefig- oder
    Schleifringlaeufer hat keine. Seine enge Stelle ist der **Steg ueber der
    Nut** (er haelt den Stab bzw. die Wicklung gegen die Fliehkraft), und die
    rechnet ``ema_asm.steg_check`` als beidseitig eingespannten Balken. Die
    Ringspannung an der Wellenbohrung gilt unveraendert weiter und wird vom
    naechsten Tor (``_gate_rotor_stress``) geprueft.
    """
    geom = (data or {}).get("geom") or {}
    art = None
    try:
        import ema_maschinenart as _MA
        art = _MA.art_code(geom)
    except Exception:                                        # noqa: BLE001
        return
    if art == "synrm":
        # Der Reluktanzlaeufer: seine enge Stelle ist weder eine Magnettasche
        # noch ein Nutsteg, sondern der **Tangentialsteg** zwischen dem Ende
        # einer Flussbarriere und dem Laeuferrand -- und davon gibt es mehrere
        # duenne in Reihe. Gerechnet wird hier, ob die Barrieren ueberhaupt in
        # das Blech passen (``ema_synrm_cad.barrieren`` -- dieselbe Funktion,
        # aus der gezeichnet wird); ob die Stege die Fliehkraft TRAGEN, rechnet
        # dieses Tor ausdruecklich NICHT, und das steht auch da.
        try:
            import ema_synrm_cad
            b = ema_synrm_cad.barrieren(geom, float(data.get("axial_len") or 80.0))
        except Exception as exc:                             # noqa: BLE001
            if state is not None:
                _log(state, f"\u26A0 Laeufertor (Flussbarrieren) nicht "
                            f"gerechnet: {type(exc).__name__}: {exc}")
            return
        for _f in (b.get("befund") or []):
            if state is not None:
                _log(state, f"\u26A0 Flussbarrieren: {_f}")
        if not b.get("passt") and not geom.get("barriereFreigabe"):
            _txt = ("Flussbarrieren nicht auslegbar: "
                    + str(b.get("grund")
                          or "; ".join(b.get("befund") or []) or "kein Platz")
                    + " \u2014 mit geom.barriereFreigabe=true trotzdem bauen.")
            if fatal:
                raise AuslegungReisst(_txt, tor="laeufer")
            if state is not None:
                _log(state, "\u26A0 " + _txt)
            return
        if state is not None:
            _log(state, f"\u2713 Flussbarrieren: {b['k']} je Pol, "
                        f"Isolationsgrad q-Achse {b['kw_ist']:.2f}, "
                        f"Tangentialsteg {b['steg_rand_mm']:.1f} mm "
                        f"(die Fliehkraft an den Stegen prueft dieses Tor "
                        f"NICHT \u2014 dafuer die Struktur-FEM)")
        return

    if art == "eesm":
        # Der Schenkelpol: Kern plus Erregerspule muessen auf die Polteilung
        # passen, und zwischen zwei Spulen muss Luft bleiben. Gerechnet in
        # ``ema_eesm_cad.koerper`` -- derselben Funktion, aus der gezeichnet
        # wird, damit das Tor nicht gegen eine andere Geometrie prueft als die,
        # die entsteht.
        try:
            import ema_eesm_cad
            k = ema_eesm_cad.koerper(geom, float(data.get("axial_len") or 80.0))
        except Exception as exc:                             # noqa: BLE001
            if state is not None:
                _log(state, f"\u26A0 Laeufertor (Schenkelpol) nicht gerechnet: "
                            f"{type(exc).__name__}: {exc}", 5)
            return
        if state is not None:
            _log(state, f"\U0001F6E1 Laeufertor (Schenkelpol): {k['poles']} Pole, "
                        f"Kern {k['b_kern_mm']} mm + 2 x {k['d_spule_mm']} mm "
                        f"Spule auf {k['tau_kern_mm']} mm Teilung, frei "
                        f"{k['frei_mm']} mm — "
                        f"{'OK' if k['passt'] else 'ABGELEHNT'}", 5)
        # Die NABE: seit der Polkoerper bis auf die Wellenbohrung durchlaeuft,
        # gibt es keinen Jochring mehr -- das Joch ist das, was die Polkoerper
        # nahe der Bohrung MITEINANDER bilden. Ob es den Fluss traegt, ist eine
        # Aussage ueber die Auslegung und kein Zeichenfehler: gemeldet wird sie,
        # abgewiesen wird deswegen nichts (ein zu duennes Joch saettigt, es
        # bricht nicht).
        if state is not None and k.get("r_nabe_mm") is not None:
            if not k.get("nabe_zusammen", True):
                _log(state, f"\u26A0 Nabe: die Polkoerper beruehren sich an der "
                            f"Bohrung NICHT (r_nabe {k['r_nabe_mm']} mm gegen "
                            f"Welle {k['r_welle_mm']} mm) — der Laeufer "
                            f"zerfaellt in Einzelarme", 5)
            elif not k.get("nabe_reicht", True):
                _log(state, f"\u26A0 Nabe: {k['h_nabe_mm']} mm hoch, der Fluss "
                            f"verlangt {k['h_joch_fluss_mm']} mm — B = "
                            f"{k.get('B_nabe_T')} T gegen "
                            f"{k['B_kern_grenze_T']} T. Das Joch saettigt; "
                            f"mehr Pole, breiterer Kern oder ein "
                            f"ausdrueckliches polHoeheAnteil helfen", 5)
            else:
                _log(state, f"\U0001F6E1 Nabe: {k['h_nabe_mm']} mm hoch, der "
                            f"Fluss verlangt {k['h_joch_fluss_mm']} mm — "
                            f"B = {k.get('B_nabe_T')} T — OK", 5)
        if state is not None and k.get("fuellung_hinweis"):
            _log(state, "\u2139 " + k["fuellung_hinweis"], 5)
        if state is not None and k.get("fuellung") == "max":
            _log(state, f"\U0001F6E1 Erregerspule aus dem BAURAUM bemessen: "
                        f"Wickelraum {k['A_wickelraum_mm2']} mm\u00b2, "
                        f"Polbedeckung wirksam {k.get('bedeckung_eff')} — "
                        f"Stromdichte und Erregerverlust folgen daraus", 5)

        # Die POLBEFESTIGUNG -- bis zum 19.09.2026 stand hier nur, dass sie
        # NICHT gerechnet wird. Ein Schenkelpol ist das einzige Bauteil dieses
        # Werkzeugs, das nicht aus dem Vollen kommt: er sitzt auf dem Joch und
        # wird dort gehalten, und bei hoher Drehzahl entscheidet ein
        # Querschnitt von wenigen Quadratzentimetern ueber den Laeufer.
        bef = daem = None
        try:
            import ema_schenkelpol
            n_max = float((data or {}).get("rpm_to")
                          or (data or {}).get("rpm_from") or 0.0)
            if n_max > 0:
                bef = ema_schenkelpol.befestigung(
                    geom, float(data.get("axial_len") or 80.0), n_max)
            if str(geom.get("daempferkaefig") or "nein") == "ja":
                daem = ema_schenkelpol.daempferkaefig(
                    geom, float(data.get("axial_len") or 80.0))
        except Exception as exc:                             # noqa: BLE001
            if state is not None:
                _log(state, f"\u26A0 Polbefestigung nicht gerechnet: "
                            f"{type(exc).__name__}: {exc}", 5)
        if bef is not None and state is not None:
            _log(state, f"\U0001F6E1 Polbefestigung ({bef['art']}): "
                        f"{bef['m_pol_kg']} kg je Pol ziehen bei "
                        f"{bef['rpm']:.0f} 1/min mit {bef['F_flieh_kN']} kN, "
                        f"Sicherheit {bef['SF']} (Ziel {bef['SF_ziel']}), "
                        f"zulaessig bis {bef['n_zulaessig_1pmin']:.0f} 1/min — "
                        f"{'OK' if bef['haelt'] else 'ABGELEHNT'}", 5)
            _log(state, "\u2139 Nicht geprueft: " + bef["ungeprueft"], 5)
        if daem is not None and state is not None:
            _log(state, f"\U0001F6E1 Daempferkaefig: {daem['n_stab_je_pol']} x "
                        f"{daem['d_stab_mm']} mm je Pol, Teilung "
                        f"{daem['teilung_mm']} mm "
                        f"({daem['teilungsverhaeltnis']} x Staendernut), "
                        f"{daem['masse_kg']} kg — "
                        f"{'OK' if daem['passt'] else 'ABGELEHNT'}", 5)
            _log(state, "\u2139 " + daem["wirkung"], 5)
            if daem["hinweis"]:
                _log(state, "\u26A0 " + daem["hinweis"], 5)
        # Ein gerissenes Tor sagt seit dem 03.10.2026 auch hier, was HILFT.
        # Vorher flogen diese drei Stellen als nacktes ``RuntimeError`` heraus,
        # waehrend der Flussbarrieren-Zweig elf Zeilen weiter oben laengst
        # ``AuslegungReisst`` warf -- und damit die ganze Kette bediente, die
        # schon existiert: ``server.py`` liest ``e.wege``, legt sie in den
        # Zustand, und die Oberflaeche macht Knoepfe daraus. Vom Platz davor
        # sah man deshalb nur einen Traceback.
        _ax = float((data or {}).get("axial_len") or 80.0)

        def _ent_pol():
            try:
                import ema_eesm_cad as _EC
                return _EC.entlastung(geom, _ax)
            except Exception:                                # noqa: BLE001
                return {"wege": [], "kombi": {}, "hinweise": []}

        def _ent_bef():
            try:
                import ema_schenkelpol as _SP
                _n = float((data or {}).get("rpm_to")
                           or (data or {}).get("rpm_from") or 0.0)
                return _SP.entlastung(geom, _ax, _n)
            except Exception:                                # noqa: BLE001
                return {"wege": [], "hinweise": []}

        def _reissen(titel, grund, ent):
            # Was GEFUNDEN wurde, ist eine Liste -- nicht nur der Befund des
            # Tors, das gerade gehalten hat. Gemeldet als „wieder steht
            # nirgends, was das Problem ist": der Laeufer zerfiel in
            # Einzelarme, waehrend der Lauf am Daempferkaefig stehenblieb.
            # Die Hinweise werden NICHT mehr an die Meldung geklebt (daraus
            # wurde ein Bandwurm) -- sie stehen im Kasten in eigenen Zeilen.
            wege, hinw, bef = [], [], [f"{titel}: {grund}"]
            for q in (ent, _ent_pol(), _ent_bef()):
                for w in (q.get("wege") or []):
                    if w not in wege:
                        wege.append(w)
                for h in (q.get("hinweise") or []):
                    if h not in hinw:
                        hinw.append(h)
                for b in (q.get("befunde") or []):
                    # Der Befund des haltenden Tors steht schon vorn -- die
                    # Quellen liefern ihn ohne Titel davor, deshalb wird gegen
                    # den GRUND verglichen und nicht gegen das Praefix.
                    if b in bef or str(grund) in b or b in str(grund):
                        continue
                    bef.append(b)
            raise AuslegungReisst(f"{titel}: {grund}", wege=wege,
                                  befund=str(grund), tor="laeufer",
                                  befunde=bef, hinweise=hinw)

        if not k["passt"]:
            if fatal:
                _reissen("Laeufertor (Schenkelpol)", k["grund"], _ent_pol())
            _log(state, "\u26A0 Laeufertor (Schenkelpol): " + k["grund"], 5)
        if bef is not None and not bef["haelt"]:
            if fatal:
                _reissen("Polbefestigung", bef["grund"], _ent_bef())
            _log(state, "\u26A0 Polbefestigung: " + bef["grund"], 5)
        if daem is not None and not daem["passt"]:
            if fatal:
                _reissen("Daempferkaefig", daem["grund"], _ent_bef())
            _log(state, "\u26A0 Daempferkaefig: " + daem["grund"], 5)
        return
    if art == "gsm":
        # Die Gleichstrommaschine wird nicht vom Eisen begrenzt, sondern vom
        # KOMMUTATOR. Das ist die eine Pruefung, die ihr eigen ist -- und sie
        # begrenzt die Drehzahl, nicht das Moment.
        try:
            import ema_gsm
            aw = ema_gsm.ankerwicklung(geom, float(data.get("axial_len") or 80.0))
            n_max = float(data.get("rpm_to") or data.get("rpm_from") or 0.0)
            komm = ema_gsm.kommutierung(
                geom, float(data.get("axial_len") or 80.0), n_max) if n_max > 0 else None
        except Exception as exc:                             # noqa: BLE001
            if state is not None:
                _log(state, f"\u26A0 Laeufertor (Anker) nicht gerechnet: "
                            f"{type(exc).__name__}: {exc}", 5)
            return
        if state is not None:
            _log(state, f"\U0001F6E1 Laeufertor (Anker): {aw['n_nut']} Nuten, "
                        f"{aw['z_leiter']} Leiter, {aw['k_lamellen']} Lamellen, "
                        f"Nut {aw['nut_tiefe_mm']} von {aw['nutraum_mm']} mm "
                        f"({aw['bemessung']}) — "
                        f"{'OK' if aw['passt'] else 'ABGELEHNT'}", 5)
            if komm:
                _log(state, f"\U0001F6E1 Kommutierung bei {n_max:.0f} 1/min: "
                            f"U_lamelle {komm['U_lamelle_mittel_V']} V (Spitze "
                            f"{komm['U_lamelle_spitze_V']}), v "
                            f"{komm['v_kommutator_mps']} m/s — bindend "
                            f"'{komm['bindend']}' bei "
                            f"{max(komm['ausnutzung'].values()) * 100:.0f} % — "
                            f"{'OK' if komm['ok'] else 'ABGELEHNT'}", 5)
                _log(state, "\u2139 " + komm["hinweis"], 5)
        # Der KOMMUTATOR als Bauteil -- nicht nur als Grenze. Gemessen am
        # frischen Payload braucht ein Ankerstrom von 800 A 80 cm^2
        # Buerstenflaeche; der Kommutator ist dort 24 mm lang und traegt
        # 149 mm Buerste nicht. `L_KOMM_ANTEIL` ist eine ZEICHENregel (ein
        # Anteil der Paketlaenge), und bei grossen Stroemen ist sie die
        # falsche: die Buerstenflaeche bemisst den Kommutator, nicht umgekehrt.
        try:
            kom_b = ema_gsm.kommutator(geom, float(data.get("axial_len") or 80.0),
                                       n_max) if n_max > 0 else None
        except Exception:                                    # noqa: BLE001
            kom_b = None
        if kom_b is not None and state is not None:
            _log(state, f"\U0001F6E1 Kommutator: {kom_b['k_lamellen']} Lamellen "
                        f"zu {kom_b['b_lamelle_mm']} mm, {kom_b['n_buerstenarme']} "
                        f"Buerstenarme zu {kom_b['A_buerste_arm_cm2']} cm² "
                        f"({kom_b['b_buerste_mm']} x {kom_b['l_buerste_mm']} mm, "
                        f"{kom_b['lamellen_je_buerste']} Lamellen breit) auf "
                        f"{kom_b['l_kommutator_mm']} mm Baulaenge — "
                        f"{'OK' if kom_b['passt'] else 'ABGELEHNT'}", 5)
            if kom_b.get("hinweis"):
                _log(state, "\u26A0 " + kom_b["hinweis"], 5)
            _log(state, "\u2139 " + kom_b["ungeprueft"], 5)
        if not aw["passt"] and fatal:
            raise RuntimeError("Laeufertor (Anker): die Ankerwicklung passt "
                               "nicht in ihre Nut")
        if kom_b is not None and not kom_b["passt"]:
            if fatal:
                raise RuntimeError("Kommutator: " + kom_b["grund"])
            _log(state, "\u26A0 Kommutator: " + kom_b["grund"], 5)
        if komm and not komm["ok"]:
            msg = "Kommutierung: " + "; ".join(komm["befunde"])
            if fatal:
                raise RuntimeError(msg)
            _log(state, "\u26A0 " + msg, 5)
        return
    if art != "asm":
        # Die SynRM hat eigene Enge (Flussbarrieren). Solange dafuer keine
        # Pruefung steht, wird das GESAGT statt ein gruenes Urteil ueber
        # Ungeprueftes abzugeben.
        if state is not None:
            _log(state, f"\u2139 Laeufertor: fuer die Art '{art}' gibt es noch "
                        f"keine eigene Engstellenpruefung — die Fliehkraft am "
                        f"Wellensitz wird geprueft, die Laeufergeometrie NICHT", 5)
        return
    import ema_asm
    mat = LAMINATES.get(data.get("rotor_lam") or "m270_35a",
                        LAMINATES["m270_35a"])
    n_max = float(data.get("rpm_to") or data.get("rpm_from") or 0.0)
    if n_max <= 0:
        return
    axial = float(data.get("axial_len") or 80.0)
    try:
        chk = ema_asm.steg_check(geom, axial, mat, n_max)
    except Exception as exc:                                 # noqa: BLE001
        if state is not None:
            _log(state, f"\u26A0 Laeufertor nicht gerechnet: "
                        f"{type(exc).__name__}: {exc}", 5)
        return
    if state is not None:
        _log(state, f"\U0001F6E1 Laeufertor ({ema_asm.laeufer_art(geom)}): "
                    f"Steg ueber der Nut {chk.get('steg_mm', '?')} mm, "
                    f"Sicherheit {chk.get('safety_factor', '?')} "
                    f"bei {n_max:.0f} 1/min — "
                    f"{'OK' if chk.get('ok') else 'ABGELEHNT'}", 5)
    if not chk.get("ok", True):
        msg = ("Laeufertor: der Steg ueber der Nut traegt die Fliehkraft nicht "
               f"(Sicherheit {chk.get('safety_factor', '?')} bei "
               f"{n_max:.0f} 1/min)")
        if fatal:
            raise RuntimeError(msg)
        _log(state, "\u26A0 " + msg, 5)


def _gate_rotor_layout(data: dict, state: dict | None = None,
                       fatal: bool = True) -> None:
    """Hard pre-CAD gate: reject rotor layouts whose magnet pockets collide,
    breach the bore/rim or leave webs thinner than the manufacturing minimum.
    Runs pure 2-D math on ema_topology records (milliseconds) and covers all
    entry points that build geometry (cad_preview + full analyse).

    ``fatal=False`` downgrades the rejection to a logged warning.  Used when an
    EXISTING project is only partially recomputed: its geometry was built before
    this gate existed, is already on disk and is not rebuilt — refusing the run
    there would lock the user out of recomputing thermal/drivecycle on a project
    that is otherwise perfectly loadable."""
    geom = (data or {}).get("geom") or {}
    if not geom:
        return
    # Ein Laeufer OHNE Magnete hat keine Magnettaschen -- dann prueft dieses Tor
    # eine Geometrie, die gar nicht gebaut wird, und das ist schlimmer als keine
    # Pruefung: es gaebe ein gruenes Urteil ueber etwas Nichtvorhandenes. An
    # seine Stelle tritt die Pruefung der jeweiligen Laeuferbauform.
    import ema_maschinenart as _MA
    if not _MA.hole(_MA.art_code(geom)).hat_magnete:
        _gate_laeufer(data, state, fatal)
        return
    chk = rotor_layout_check(geom)
    if chk.get("flussweg") == "axial":
        # Die Scheibe hat weder Magnettasche noch Steg gegen den Laeuferrand;
        # was sie statt dessen haelt (Klebung, Bandage, Durchbiegung unter dem
        # axialen Anzug), rechnet `ema_axial.bandage`/`ruecken` und nicht
        # dieses Tor. Es sagt das, statt ein gruenes oder rotes Urteil ueber
        # etwas Nichtvorhandenes zu faellen.
        for z in list(chk.get("fatal", [])) + list(chk.get("warnings", [])):
            if state is not None:
                _log(state, "\u2139 " + z, 5)
        return
    if state is not None:
        lay = chk["layout"]
        verdict = "OK" if chk["ok"] else "ABGELEHNT"
        _log(state, f"\U0001F6E1 Rotorlayout-Check: {lay['label']}, "
                    f"{lay['pockets_total']} Taschen, "
                    f"minimaler Abstand {lay['min_web_found_mm']} mm "
                    f"(mind. {lay['min_web_req_mm']} mm) - {verdict}", 5)
    if not chk["ok"]:
        msg = "Rotorlayout-Check fehlgeschlagen: " + "; ".join(chk["fatal"])
        if fatal:
            raise RuntimeError(msg)
        _log(state, "\u26A0 " + msg + " (Nachrechnen laeuft trotzdem weiter — "
                    "die Geometrie auf der Platte wird nicht neu gebaut.)", 5)
    for w in chk.get("warnings", []):
        if state is not None:
            _log(state, "\u26A0 " + w, 5)


def _gate_grenzen_axial(data: dict, state: dict | None, fatal: bool) -> None:
    """Die Grenzen der SCHEIBE -- die radialen bedeuten hier nichts.

    `ema_grenzen` prueft `statorID`/`rotorOD`, die Wickelkopfkrone gegen
    `statorOD` und die Nuttiefe gegen die Statorwand. Eine Scheibe hat von
    alledem nichts; die Werte stehen im Payload nur, weil der Schemagrundsatz
    sie fuellt. Gemessen meldete das Tor „Luftspalt 0,700 mm ✅" fuer eine
    Maschine mit 1,0 mm Spalt und „Stator 280,0 mm" fuer einen Ringraum von
    260 mm -- ein gruenes Urteil ueber Masse, die es nicht gibt, und das ist
    schlimmer als keine Pruefung.

    Geprueft wird statt dessen, was die Scheibe wirklich hat: der AXIALE
    Luftspalt gegen dieselbe Spanne, und die lambda-Schranke am Innenrand aus
    `ema_axial.lambda_grenze` -- dort wird die Nut am Innenrand zu schmal, und
    das ist die Grenze, die diese Bauart wirklich bindet.
    """
    import ema_grenzen, ema_axial
    geom = data.get("geom") or {}
    lo, hi = ema_grenzen.LUFTSPALT_MM
    spalt = float(geom.get("axialSpaltMm", 1.0))
    befunde = []
    if not (lo <= spalt <= hi):
        befunde.append(f"axialer Luftspalt {spalt:.3f} mm liegt ausserhalb "
                       f"{lo}…{hi} mm")
    try:
        lg = ema_axial.lambda_grenze(geom)
        lam = float(geom.get("axialLambda", 0.5774))
        if lg.get("lambda_min") and lam < float(lg["lambda_min"]):
            befunde.append(f"lambda {lam:.4f} unter der Zeichengrenze "
                           f"{float(lg['lambda_min']):.4f} — am Innenrand wird "
                           f"es nutseitig zu schmal")
        if state is not None:
            _log(state, "\U0001F6E1 Scheibe: axialer Luftspalt "
                        f"{spalt:.3f} mm, lambda {lam:.4f} "
                        f"(Grenze {float(lg.get('lambda_min', 0)):.4f})  "
                        + ("\u2705" if not befunde else "\u274C"), 4)
    except Exception as e:                        # noqa: BLE001
        if state is not None:
            _log(state, f"\u26A0 lambda-Schranke nicht gerechnet: "
                        f"{type(e).__name__}: {e}", 4)
    if befunde:
        msg = "Grenzen der Scheibe verletzt: " + "; ".join(befunde)
        if fatal:
            raise RuntimeError(msg)
        if state is not None:
            _log(state, "\u26A0 " + msg, 4)


def _gate_grenzen(data: dict, state: dict | None = None,
                  fatal: bool = True) -> None:
    """Die Grenzen, die IMMER gelten (``ema_grenzen``) -- Millisekunden, vor allem.

    Drei Dinge, die keine Auslegungsentscheidung sind: der Luftspalt liegt
    zwischen 0,1 und 2,0 mm, der Wickelkopf bleibt unter dem
    Statoraussendurchmesser, und die Nut frisst das Rueckenjoch nicht auf. Jede
    davon liesse sich bisher einstellen, ohne dass irgendwo etwas dagegen sagte —
    und jede ergibt eine Maschine, die es nicht gibt.

    Wer eine ausdruecklich will, setzt die Freigabe im Payload
    (``geom.luftspaltFreigabe`` und Geschwister); dann steht die Ueberschreitung
    als ⚠ im Protokoll, statt unbemerkt durchzugehen.

    ``fatal=False``: wie bei den Rotor-Toren — beim Nachrechnen eines
    bestehenden Projekts warnen statt verweigern, denn dessen Geometrie liegt
    schon auf der Platte und wird gar nicht neu gebaut."""
    # Die Scheibe hat ihre eigenen Grenzen -- die radialen bedeuten dort
    # nichts (s. `_gate_grenzen_axial`).
    import ema_fluss
    if ema_fluss.flussweg(data.get("geom") or {}) == "axial":
        _gate_grenzen_axial(data, state, fatal)
        return
    import ema_grenzen
    geom = (data or {}).get("geom") or {}
    if not geom:
        return
    erg = ema_grenzen.pruefe(data)
    if state is not None:
        for b in erg["befunde"]:
            if b.get("entfaellt"):
                continue
            if b["ok"]:
                _log(state, f"\U0001F6E1 {b['text']}  \u2705", 3)
            elif b.get("freigegeben"):
                _log(state, f"\U0001F6E1 {b['text']}  \u26A0\uFE0F "
                            f"ausdruecklich freigegeben", 3)
            else:
                _log(state, f"\U0001F6E1 {b['text']}  \u274C", 3)
    if erg["verletzt"] and fatal:
        raise ema_grenzen.GrenzeVerletzt(
            " · ".join(b["text"] for b in erg["verletzt"]))


def _gate_rotor_stress(data: dict, state: dict | None = None,
                       fatal: bool = True) -> None:
    """Hard pre-CAD centrifugal gate.  Reports BOTH 2-D plane states and gates on the
    CONSERVATIVE (plane-strain) bore hoop stress at n_max.

    Physical note (kept on the log so the number is never misread): a real IPM rotor
    has finite axial length and magnet pockets, so it sits BETWEEN the thin-disc
    (plane stress, optimistic) and the continuous-cylinder (plane strain, conservative)
    bounds.  Both are exact for their respective 2-D problems; the definitive, binding
    safety factor needs the 3-D FEM on the real rotor (Stage C). Pure math (msec).

    ``fatal=False``: see ``_gate_rotor_layout`` — warn instead of refuse when an
    existing project is only partially recomputed."""
    geom = (data or {}).get("geom") or {}
    if not geom:
        return
    mat = LAMINATES.get(data.get("rotor_lam", "m270_35a"),
                        LAMINATES["m270_35a"])
    tgt  = data.get("target") or {}
    nmax = float(tgt.get("n_max", data.get("rpm_to", 20000.0)))
    import ema_fluss as _FL
    try:
        st = rotor_stress_check(geom, mat, {"n_max": nmax})
    except _FL.FlusswegNichtUnterstuetzt as e:
        if state is not None:
            _log(state, "\u2139 Rotor-Festigkeit: " + str(e), 5)
            _log(state, "   Die Scheibe traegt zwei Lasten, die dieses Tor nicht "
                        "kennt: den axialen Anzug (Durchbiegung) und die "
                        "Fliehkraft IN der Scheibenebene. Beide rechnet "
                        "`cae_cli.py axial` ueber ema_axial.ruecken/bandage.", 5)
        return
    if state is not None:
        icon = {"PASS": "\u2705", "WARN": "\u26A0\uFE0F", "FAIL": "\u274C"}[st["level"]]
        mname = mat.get("label") or "rotor"
        _log(state,
             f"\U0001F6E1 Rotor-Festigkeit ({nmax:.0f} U/min, {mname}):  "
             f"Scheibe  \u03C3 {st['sigma_bore_plane_stress_MPa']:6.1f} MPa (SF {st['sf_plane_stress']:.2f}) | "
             f"Zylinder \u03C3 {st['sigma_bore_conservative_MPa']:6.1f} MPa (SF {st['safety_factor']:.2f}) | "
             f"Peak (Kt={st['kt_pocket']:.1f}) \u03C3 {st['sigma_peak_MPa']:.1f} MPa (SF {st['safety_factor_peak']:.2f}) | "
             f"Fliessgrenze {st['yield_mpa']:.0f} MPa {icon} {st['level']}", 5)
        _log(state, "   Tier-1 = Machbarkeits-Screen (hard-fail nur bei SF_peak < 1.0); "
                    "bindend ist Tier-2: 3D-FEM-P99 vs. Fliessgrenze (Stage 5).", 5)
    if st["safety_factor_peak"] < 1.0:
        _mkmsg = (
            f"Rotor-Festigkeitsgate nicht bestanden: Peak-Spannung (2D-Ring x Kt={st['kt_pocket']}) "
            f"{st['sigma_peak_MPa']:.1f} MPa an der Bohrung bei {nmax:.0f} U/min "
            f"gibt SF {st['safety_factor_peak']:.2f} < 1.0 - Rotor fliesst sicher. "
            f"(Fliess {st['yield_mpa']:.0f} MPa)")
        if fatal:
            # Nicht nur absagen: ausrechnen, WAS helfen wuerde. Jeder Weg wird
            # gegen dasselbe Tor nachgeprueft, bevor er vorgeschlagen wird.
            try:
                ent = rotor_entlastung(geom, mat, {"n_max": nmax}, SF_TARGET, LAMINATES)
                wege, befund = ent["wege"], ent["befund"]
            except Exception:                                # noqa: BLE001
                wege, befund = [], ""
            if wege and state is not None:
                _log(state, "   Was helfen wuerde (gerechnet, nicht geraten):", 5)
                for w in wege:
                    _log(state, "     • " + w["text"], 5)
            raise AuslegungReisst(_mkmsg, wege=wege, befund=befund,
                                  tor="fliehkraft")
        _log(state, "\u26A0 " + _mkmsg + " (Nachrechnen laeuft trotzdem weiter.)", 5)
    elif state is not None and not st["ok"]:
        _log(state, f"   ⚠ Tier-1: SF_peak {st['safety_factor_peak']:.2f} unter Ziel "
                    f"{st['sf_target']:.1f}, aber machbar -> entscheidet Tier-2 (3D-FEM).", 5)

import ema_analysis
import ema_thermal
import ema_drivecycle


# ── Project directory ─────────────────────────────────────────────────────────

def create_project_dir(root: str, name: str = "", *,
                       origin: str = "analyse", parent=None,
                       brief: str = "", tags=None) -> tuple[str, str]:
    """Create a fresh ~/cae_projekte/<timestamp>[_<name>]/ directory.
    Returns (full_path, project_id).

    Also lays down the Projektakte stub (``project.json``) *first*, so the manifest
    exists before any computation (``origin``/``parent`` record provenance/lineage) —
    and ``AUFTRAG.md``, das fortschreibbare Dokument der ABSICHT (s. ema_auftrag).
    Beides hier und nur hier, damit `/project/new`, `clone`, `import`, die
    CAD-Vorschau und der Pipelinelauf dieselbe Ablage bekommen."""
    ts   = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r'[^\w\-]+', '_', (name or "").strip())[:48].strip("_")
    pid  = f"{ts}_{safe}" if safe else ts
    full = os.path.join(root, pid)
    os.makedirs(full, exist_ok=True)
    for sub in ("cad_images", "charts", "frames"):
        os.makedirs(os.path.join(full, sub), exist_ok=True)
    try:
        import ema_projekt
        ema_projekt.init(full, pid, origin=origin, parent=parent, label=name or pid)
    except Exception:
        pass
    try:
        import ema_auftrag
        ema_auftrag.anlegen(full, titel=name or pid, brief=brief, tags=tags)
    except Exception:
        pass
    return full, pid


def _json_atomar(pfad: str, daten) -> None:
    """JSON atomar schreiben — erst vollstaendig daneben, dann umbenennen.

    ``os.replace`` ist innerhalb eines Dateisystems atomar: entweder steht die
    alte Datei da oder die neue, nie eine halbe. Dasselbe Muster wie
    ``ema_projekt._write``; hier fehlte es an den beiden groessten Dateien.
    """
    tmp = pfad + ".tmp"
    with open(tmp, "w") as f:
        json.dump(daten, f, indent=2, ensure_ascii=False)
    os.replace(tmp, pfad)


def eingaben_sichern(proj: str, data: dict, state: dict | None = None) -> bool:
    """Den EINGABEpayload sofort ablegen -- bevor irgendetwas gerechnet wird.

    **Gemessener Anlass (17.10.2026).** ``meta.json`` -- und damit der Payload,
    aus dem ``/project/<id>/template`` das Formular wiederherstellt -- entstand
    ausschliesslich im Speicherblock am ENDE von ``run_pipeline``. Reisst
    vorher irgendetwas (ein Tor, FreeCAD, der Loeser, ein Abbruch, ein
    Serverneustart), oder war es nie mehr als eine CAD-Vorschau, dann steht der
    Projektordner da **ohne eine einzige Eingabe**: ``/template`` liefert
    ``geom: {}``, ``applyPayload`` schreibt nichts, und die Maske zeigt ihre
    Vorgaben. Gemeldet als „immer wenn ich ein gespeichertes Projekt aufrufe,
    erscheint der Default-Geometriestand".

    Gezaehlt im Bestand: **224 von 369 Projekten haben keine ``meta.json``** --
    also knapp zwei Drittel. Darunter 47 ``*_cad_vorschau``-Ordner (die konnten
    es nie haben) und reihenweise benannte Auslegungen, bei denen jemand Maße
    eingetragen hat und sie nun nicht mehr findet.

    Geschrieben wird **nur, was der Mensch eingegeben hat**, und eine
    vorhandene Datei wird ERGAENZT, nicht ersetzt: nach einem gerechneten Lauf
    traegt sie Kennwerte, Werkstofflabel und ``rpm_range``, und die darf ein
    spaeterer Vorschauklick nicht wegnehmen. Der Speicherblock am Ende
    ueberschreibt sie danach ohnehin mit dem vollen Satz.

    ``results.json`` entsteht hier ausdruecklich NICHT -- ein Projekt mit
    Eingaben und ohne Ergebnis ist genau das, und jede Liste liest den
    Unterschied an dieser Datei ab.
    """
    try:
        pfad = os.path.join(proj, "meta.json")
        meta = {}
        if os.path.isfile(pfad):
            try:
                with open(pfad, encoding="utf-8") as f:
                    meta = json.load(f) or {}
            except (OSError, ValueError):
                meta = {}
        geom = dict((data or {}).get("geom") or {})
        meta.setdefault("created",
                        datetime.datetime.now().isoformat(timespec="seconds"))
        meta["label"] = (meta.get("label")
                         or (data or {}).get("project_name", "")
                         or os.path.basename(proj))
        meta["geom"] = geom
        if (data or {}).get("axial_len") is not None:
            meta["axial_len"] = data.get("axial_len")
        for schl in ("load_nm", "cooling", "T_ambient", "rpm_step"):
            if (data or {}).get(schl) is not None:
                meta[schl] = data.get(schl)
        try:
            meta["rpm_range"] = (f"{int(float(data['rpm_from']))}–"
                                 f"{int(float(data['rpm_to']))} U/min")
        except (KeyError, TypeError, ValueError):
            pass
        # Derselbe Filter wie im Speicherblock: ``cycle_csv`` ist eine
        # Einmal-Nutzlast (hunderte Zeilen) und gehoert in keine Vorlage.
        meta["payload"] = {k: v for k, v in (data or {}).items()
                           if k != "cycle_csv"}
        _json_atomar(pfad, meta)
        if state is not None:
            _log(state, f"💾 Eingaben gesichert ({len(geom)} Geometriewerte) — "
                        f"das Projekt ist ab jetzt als Vorlage ladbar, auch "
                        f"wenn dieser Lauf scheitert", 2)
        return True
    except Exception as e:                                   # noqa: BLE001
        if state is not None:
            _log(state, f"⚠ Eingaben nicht gesichert ({type(e).__name__}: {e})", 2)
        return False


def _save_png_b64(b64: str, path: str) -> None:
    """Decode a base64 PNG string and write to disk."""
    if not b64:
        return
    try:
        with open(path, "wb") as f:
            f.write(base64.b64decode(b64))
    except Exception:
        pass


# Field-visualisation modes → (frames bucket key, on-disk subdir). Must stay in
# sync with server.py FIELD_SUBDIRS and the ema.html mode selector.
FIELD_SUBDIRS = {"rotate": "frames", "react": "frames_react", "load": "frames_load"}


def _frames_raeumen(frames_dir: str) -> int:
    """Einen Frame-Ordner leeren, BEVOR neu hineingerendert wird.

    Der einzige Frame-Ordner hier, der das nicht tat -- ``ema_oilspray``,
    ``ema_paramstudy``, ``ema_em3d`` und ``ema_fluidx3d`` raeumen alle vor ihrem
    Lauf. Die Folge war stumm und falsch: ein Lauf mit weniger Frames als der
    vorige erbte dessen Reste (``frame_0031.png`` …), und ``_make_video`` nimmt
    ``frame_%04d.png`` ohne Obergrenze -- das Video zeigte hinten die alte
    Geometrie. Geraeumt wird NUR der Ordner der Modi, die auch wirklich neu
    gerechnet werden (im Teil-Nachrechnen bleibt er deshalb unberuehrt).
    """
    os.makedirs(frames_dir, exist_ok=True)
    n = 0
    for fn in os.listdir(frames_dir):
        if fn.startswith("frame_") and fn.endswith(".png") or fn == "anim.mp4":
            try:
                os.remove(os.path.join(frames_dir, fn))
                n += 1
            except OSError:
                pass
    return n


def _make_video(frames_dir: str, fps: int = 15) -> str | None:
    """Encode frame_%04d.png in frames_dir into anim.mp4 via ffmpeg. Returns path or None."""
    out = os.path.join(frames_dir, "anim.mp4")
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-framerate", str(fps),
             "-i", os.path.join(frames_dir, "frame_%04d.png"),
             "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", out],
            capture_output=True, text=True, timeout=180)
        return out if (r.returncode == 0 and os.path.exists(out)) else None
    except Exception:
        return None


# _export_step retained as fallback only — main path inlines STEP into the
# main FreeCAD subprocess via build_full_motor_script in ema_freecad.py.

# ── Material databases ────────────────────────────────────────────────────────

# Electrical steel laminations for rotor and stator
# specific_loss_Wkg: P [W/kg] at 1 T / 50 Hz (Bertotti reference)
# Elektroblech. ``mu_r`` ist NEU und der Grund, warum die Blechwahl die
# Feldloeser ueberhaupt erreicht: Elmer rechnete in allen drei Stufen mit einem
# fest verdrahteten 500, ``LAMINATES`` kam dort gar nicht vor -- wer M250-35A
# gegen M800-65A stellte, bekam dasselbe Feld.
#
# Gerechnet, nicht geschaetzt: ``mu_r = J/(mu0*H)`` bei H = 2500 A/m aus der
# garantierten Mindestpolarisation der Lieferliste (thyssenkrupp powercore,
# DIN EN 10106); die Punkte stehen als ``J_2500_T``/``J_5000_T``/``J_10000_T``
# daneben, damit die Herkunft nachrechenbar ist.
#
# **Der Befund daran ist die Richtung:** die GROBEN Sorten haben die HOEHERE
# Polarisation (mehr Eisen, weniger Silizium) -- M800-65A kommt auf 509, das
# feine M250-35A auf 474. Niedriger Ummagnetisierungsverlust wird also mit
# weniger Permeabilitaet bezahlt, und der Unterschied ist mit 7 % klein. Wer
# vom Blechwechsel ein deutlich anderes Feld erwartet, erwartet das Falsche:
# die Blechwahl bewegt den VERLUST. Nebenbei -- die frueher verdrahtete 500
# liegt genau in diesem Band und war keine schlechte Zahl, nur eine blinde.
#
# Die beiden Vollmaterialien stehen nicht in dieser Lieferliste; ihr ``mu_r``
# ist ausdruecklich ``"annahme"`` und nicht abgeleitet.
LAMINATES = {
    "no20":         {"label": "NO20 (Dünnblech, 0.20 mm)",      "specific_loss_Wkg": 2.0,  "B_sat_T": 1.65, "density": 7650, "E": 200000, "nu": 0.30, "yield_mpa": 480, "mu_r": 460, "magnet_beleg": "orientierung_iec60404_8_4"},
    "no27":         {"label": "NO27 (Dünnblech, 0.27 mm)",      "specific_loss_Wkg": 2.3,  "B_sat_T": 1.68, "density": 7650, "E": 200000, "nu": 0.30, "yield_mpa": 460, "mu_r": 468, "magnet_beleg": "orientierung_iec60404_8_4"},
    "no30":         {"label": "NO30 (Traktion, 0.30 mm)",       "specific_loss_Wkg": 2.6,  "B_sat_T": 1.68, "density": 7650, "E": 200000, "nu": 0.30, "yield_mpa": 450, "mu_r": 470, "magnet_beleg": "orientierung_iec60404_8_4"},
    "m250_35a":     {"label": "M250-35A (Premium, 0.35 mm)",   "specific_loss_Wkg": 2.5,  "B_sat_T": 1.65, "density": 7600, "E": 200000, "nu": 0.30, "yield_mpa": 350, "J_2500_T": 1.49, "J_5000_T": 1.6, "J_10000_T": 1.7, "mu_r": 474, "magnet_beleg": "thyssenkrupp powercore / DIN EN 10106"},
    "m270_35a":     {"label": "M270-35A (Standard, 0.35 mm)",  "specific_loss_Wkg": 2.7,  "B_sat_T": 1.70, "density": 7650, "E": 200000, "nu": 0.30, "yield_mpa": 340, "J_2500_T": 1.49, "J_5000_T": 1.6, "J_10000_T": 1.7, "mu_r": 474, "magnet_beleg": "thyssenkrupp powercore / DIN EN 10106"},
    "m400_50a":     {"label": "M400-50A (Günstig, 0.50 mm)",   "specific_loss_Wkg": 4.0,  "B_sat_T": 1.80, "density": 7700, "E": 200000, "nu": 0.30, "yield_mpa": 380, "J_2500_T": 1.53, "J_5000_T": 1.63, "J_10000_T": 1.73, "mu_r": 487, "magnet_beleg": "thyssenkrupp powercore / DIN EN 10106"},
    "m800_65a":     {"label": "M800-65A (Grob, 0.65 mm)",      "specific_loss_Wkg": 8.0,  "B_sat_T": 1.85, "density": 7800, "E": 210000, "nu": 0.30, "yield_mpa": 400, "J_2500_T": 1.6, "J_5000_T": 1.7, "J_10000_T": 1.78, "mu_r": 509, "magnet_beleg": "thyssenkrupp powercore / DIN EN 10106"},
    "cofe_hiperco50": {"label": "CoFe / Hiperco 50 (Orient.)", "specific_loss_Wkg": 2.2, "B_sat_T": 2.35, "density": 8120, "E": 207000, "nu": 0.30, "yield_mpa": 400, "mu_r": 1200, "magnet_beleg": "orientierung_literatur"},
    "steel_s235":   {"label": "Stahl S235 (Vollmaterial)",      "specific_loss_Wkg": 15.0, "B_sat_T": 2.00, "density": 7850, "E": 210000, "nu": 0.30, "yield_mpa": 235, "mu_r": 350, "magnet_beleg": "annahme"},
    "steel_42crmo4":{"label": "42CrMo4 vergütet (Vollmaterial)","specific_loss_Wkg": 12.0, "B_sat_T": 2.00, "density": 7850, "E": 210000, "nu": 0.30, "yield_mpa": 900, "mu_r": 300, "magnet_beleg": "annahme"},
}

# Copper / aluminium conductors for hairpin windings
# rho_el: electrical resistivity [Ω·m] at 20 °C
# Leiterwerkstoffe. ``rho_el`` gilt bei ``T_REF_LEITER_C`` (20 °C);
# ``alpha_20`` ist der Temperaturbeiwert des spezifischen Widerstands bei 20 °C
# nach IEC 60228 (Kupfer 0,00393/K, Aluminium 0,00403/K).
#
# **Warum der Beiwert ueberhaupt hier steht:** er fehlte, und damit rechnete
# JEDE Wicklung dieses Werkzeugs bei 20 °C. Eine Klasse-F-Wicklung liegt im
# Betrieb bei 155 °C und hat dort **53 % mehr Widerstand** — der ausgewiesene
# Kupferverlust war also um rund ein Drittel zu klein, und beim Kaefig
# verschiebt sich zusaetzlich der Schlupf, der direkt am Laeuferwiderstand
# haengt. Gerechnet wird ueber ``rho_bei``, nicht an fuenf Stellen einzeln.
#
# **Die beiden GUSS-Werkstoffe sind neu und der eigentliche Befund:** ein
# Kurzschlusskaefig wird gegossen, nicht aus Draht gebogen. Al 1350-H19 ist
# eine KNETlegierung mit 61 % IACS; ein echter Druckgusslaeufer erreicht
# gemessen nur **40–45 % IACS**, weil Lufteinschluesse und Oxide beim
# Druckgiessen die Leitfaehigkeit senken. Die Vorgabe des Kaefigs hiess
# ``al_1350`` und der Kommentar daneben „Aludruckguss" — Absicht und Wert
# waren also schon immer verschieden, und der Kaefigwiderstand lag um rund
# 40 % zu niedrig. Kupferdruckguss (90–100 % IACS) ist der Gegenentwurf fuer
# Hochwirkungsgradlaeufer.
#
# 100 % IACS = 1,7241e-8 Ohm*m; die Prozentangaben im Label sind daraus
# gerechnet und nicht abgeschrieben.
T_REF_LEITER_C = 20.0

HAIRPIN_MATS = {
    "cu_etp":   {"label": "Cu-ETP (Reinst-Kupfer, 99.9 %)", "rho_el": 1.72e-8, "density": 8900, "E": 120000, "nu": 0.34, "alpha_20": 0.00393},
    "cu_crZr":  {"label": "CuCrZr (Hochfest-Kupfer)",       "rho_el": 2.05e-8, "density": 8900, "E": 125000, "nu": 0.34, "alpha_20": 0.00393},
    "cu_ag01":  {"label": "CuAg0.1 (Silber-Kupfer)",        "rho_el": 1.75e-8, "density": 8930, "E": 120000, "nu": 0.34, "alpha_20": 0.00393},
    "al_1350":  {"label": "Al 1350-H19 (Aluminium, Draht)", "rho_el": 2.83e-8, "density": 2700, "E":  68000, "nu": 0.33, "alpha_20": 0.00403},
    "al_guss":  {"label": "Al-Druckguss (Kaefig, 43 % IACS)", "rho_el": 4.01e-8, "density": 2700, "E":  68000, "nu": 0.33, "alpha_20": 0.00403, "guss": True},
    "cu_guss":  {"label": "Cu-Druckguss (Kaefig, 91 % IACS)", "rho_el": 1.89e-8, "density": 8900, "E": 110000, "nu": 0.34, "alpha_20": 0.00393, "guss": True},
}


# Bei WELCHER Temperatur eine Wicklung gerechnet wird. Das ist eine **Annahme
# dieses Werkzeugs** und keine Normzahl -- belegt ist der Temperaturbeiwert
# (IEC 60228), nicht dieser Betriebspunkt. Gewaehlt ist der Auslegungspunkt
# einer Klasse-F-Wicklung (Grenze 155 °C); wer es anders will, setzt
# ``geom.tLeiterC``. Jede damit gerechnete Groesse NENNT die Temperatur, damit
# niemand sie fuer eine Messung haelt.
#
# Vorher stand hier nichts, und das hiess: 20 °C fuer jede Wicklung im ganzen
# Werkzeug -- Staender, Kaefig, Erregung, Anker. Ein Motor wird nicht bei 20 °C
# betrieben, und der ausgewiesene Kupferverlust war entsprechend zu klein.
T_LEITER_AUSLEGUNG_C = 115.0


def leitertemperatur(geom: dict | None = None) -> float:
    """Die Temperatur, bei der Leiterwiderstaende gerechnet werden [°C]."""
    try:
        t = float((geom or {}).get("tLeiterC") or 0.0)
    except Exception:                                        # noqa: BLE001
        t = 0.0
    return t if t > 0.0 else T_LEITER_AUSLEGUNG_C


# Die Blechsorte, auf die sich die bisher fest verdrahteten Permeabilitaeten
# beziehen. Sie ist die Vorgabe des Werkzeugs, und daran haengt die ganze
# Eichung der Feldstufen.
BLECH_BEZUG = "m270_35a"


def mu_r_faktor(mat: dict | None) -> float:
    """Permeabilitaet dieser Blechsorte RELATIV zur Bezugssorte.

    Warum relativ und nicht absolut: die Loeser tragen drei verschiedene fest
    verdrahtete Werte -- ``ema_em3d.MU_R_IRON = 500`` (magnetostatisch) und
    ``ema_em2d_harm.MU_R_EISEN = 5000`` (harmonisch, von der 3-D-Stufe
    mitbenutzt). Beide sind Betriebspunkte: 500 entspricht rund 2500 A/m,
    5000 entspricht rund 160 A/m. Das Datenblatt (thyssenkrupp powercore,
    DIN EN 10106) misst erst ab 2500 A/m -- die 5000 laesst sich daraus also
    **nicht** ableiten, und sie durch 474 zu ersetzen waere keine Verbesserung,
    sondern ein anderer Betriebspunkt unter altem Namen. Dazu haengt an diesen
    Zahlen die Validierung der ASM-Feldstufen (0,3 % / 0,14 %).

    Deshalb wird nur der UNTERSCHIED der Sorten durchgereicht: jeder Loeser
    behaelt seinen Betriebspunkt und multipliziert ihn mit diesem Faktor. Die
    Bezugssorte gibt exakt 1,0, jede bisher gerechnete Auslegung bleibt also
    Ziffer fuer Ziffer dieselbe -- und die Blechwahl wirkt trotzdem.

    Gemessen faellt der Faktor klein aus (1,000 / 1,027 / 1,074 ueber
    M270-35A / M400-50A / M800-65A), und das ist selbst die Aussage: die
    Blechwahl bewegt den Verlust, nicht das Feld.
    """
    bez = LAMINATES.get(BLECH_BEZUG, {}).get("mu_r") or 0.0
    hier = float((mat or {}).get("mu_r") or 0.0)
    if bez <= 0.0 or hier <= 0.0:
        return 1.0
    return hier / float(bez)


def rho_bei(mat: dict, t_c: float) -> float:
    """Spezifischer Widerstand bei ``t_c`` [°C] — die EINE Stelle dafuer.

    ``rho(T) = rho_20 * (1 + alpha_20 * (T - 20))`` (IEC 60228). Ohne
    ``alpha_20`` im Werkstoff bleibt der Wert stehen, statt eine Temperatur
    vorzutaeuschen, die das Datenblatt nicht hergibt.
    """
    rho = float(mat.get("rho_el") or 0.0)
    a = float(mat.get("alpha_20") or 0.0)
    if a <= 0.0:
        return rho
    return rho * (1.0 + a * (float(t_c) - T_REF_LEITER_C))

# T_op_max = max. continuous operating temp (irreversible-loss onset for the
# base "N" grade); T_curie = Curie temperature (magnet destroyed above).
# rho_el: electrical resistivity [Ω·m] (drives magnet-eddy skin depth);
# alpha_Br: remanence temperature coefficient [1/K] (Br(T) = Br·(1+alpha_Br·(T-20)))
# ``E``/``nu``/``zug_mpa``/``druck_mpa`` kamen am 22.10.2026 dazu, als die
# Struktur-FEM die Magnete als eigene KOERPER zu rechnen begann (``ema_kontakt``).
# Sie sind mit ``mech_beleg: "annahme"`` gekennzeichnet und NICHT gemessen:
# Groessenordnung der Werkstoffklasse aus der Literatur, so wie
# ``ema_referenz.GETRIEBE_WERKSTOFF`` es fuer die Verzahnung haelt. Entscheidend
# ist das Verhaeltnis -- gesinterte Magnete sind **sproede**: NdFeB traegt auf
# Druck rund das Dreizehnfache dessen, was es auf Zug traegt, und genau deshalb
# ist die groesste HauptZUGspannung im Magneten die Zahl, auf die es ankommt
# (nicht seine Vergleichsspannung).
#
# ``density`` [kg/m^3] ist seit dem 22.10.2026 Teil der Tabelle. Sie stand
# vorher an ZWEI Stellen als Konstante -- 7600 in ``ema_screen``, 7500 in
# ``ema_thermal`` -- und hier gar nicht; damit war **Ferrit genauso schwer wie
# NdFeB**, obwohl es rund 35 % leichter ist. Das war nicht nur eine Frage der
# Masse und des Preises: genau diese Masse haengt im Laeufer am Blechsteg, und
# seit ``ema_magnetlast`` die Fliehkraft der Magnete in die Struktur-FEM
# eintraegt, entscheidet sie ueber eine Spannung. Gelesen wird sie ueber
# ``ema_magnetlast.dichte`` -- eine Quelle, kein Literal daneben.
MAGNETS = {
    "ndfeb_n35":   {"label": "NdFeB N35",   "Br": 1.15,  "mu_r": 1.05, "T_op_max":  80, "T_curie": 310, "rho_el": 1.4e-6, "alpha_Br": -0.0012, "Hcj_kAm":  955, "beta_Hcj": -0.00750, "density": 7500, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    "ndfeb_n42":   {"label": "NdFeB N42",   "Br": 1.28,  "mu_r": 1.05, "T_op_max":  80, "T_curie": 310, "rho_el": 1.4e-6, "alpha_Br": -0.0012, "Hcj_kAm":  955, "beta_Hcj": -0.00750, "density": 7500, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    "ndfeb_n50":   {"label": "NdFeB N50",   "Br": 1.40,  "mu_r": 1.05, "T_op_max":  80, "T_curie": 310, "rho_el": 1.4e-6, "alpha_Br": -0.0012, "Hcj_kAm":  955, "beta_Hcj": -0.00750, "density": 7550, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    # Hochtemperatur-Klassen (Saint Langma Company Product Catalog S. 10-13):
    "ndfeb_n42sh": {"label": "NdFeB N42SH", "Br": 1.30,  "mu_r": 1.05, "T_op_max": 150, "T_curie": 330, "rho_el": 1.4e-6, "alpha_Br": -0.0011, "Hcj_kAm": 1592, "beta_Hcj": -0.00535, "density": 7500, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    "ndfeb_n42uh": {"label": "NdFeB N42UH", "Br": 1.295, "mu_r": 1.05, "T_op_max": 180, "T_curie": 340, "rho_el": 1.4e-6, "alpha_Br": -0.0010, "Hcj_kAm": 1990, "beta_Hcj": -0.00465, "density": 7550, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    "ndfeb_n35eh": {"label": "NdFeB N35EH", "Br": 1.195, "mu_r": 1.05, "T_op_max": 200, "T_curie": 350, "rho_el": 1.4e-6, "alpha_Br": -0.0010, "Hcj_kAm": 2388, "beta_Hcj": -0.00420, "density": 7600, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    "ndfeb_n42eh": {"label": "NdFeB N42EH", "Br": 1.295, "mu_r": 1.05, "T_op_max": 200, "T_curie": 350, "rho_el": 1.4e-6, "alpha_Br": -0.0010, "Hcj_kAm": 2388, "beta_Hcj": -0.00420, "density": 7600, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    "ndfeb_n42ah": {"label": "NdFeB N42AH", "Br": 1.31,  "mu_r": 1.05, "T_op_max": 220, "T_curie": 360, "rho_el": 1.4e-6, "alpha_Br": -0.0010, "Hcj_kAm": 2706, "beta_Hcj": -0.00393, "density": 7600, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    "ndfeb_n38vh": {"label": "NdFeB N38VH", "Br": 1.245, "mu_r": 1.05, "T_op_max": 250, "T_curie": 370, "rho_el": 1.4e-6, "alpha_Br": -0.0010, "Hcj_kAm": 3104, "beta_Hcj": -0.00393, "density": 7600, "E": 160000, "nu": 0.24, "zug_mpa": 80, "druck_mpa": 1050, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    "smco_32h":    {"label": "Sm2Co17-32H", "Br": 1.125, "mu_r": 1.05, "T_op_max": 350, "T_curie": 820, "rho_el": 8.5e-7, "alpha_Br": -0.00035,"Hcj_kAm": 1990, "beta_Hcj": -0.00250, "density": 8400, "E": 150000, "nu": 0.27, "zug_mpa": 40, "druck_mpa":  800, "mech_beleg": "annahme", "temp_beleg": "saint_langma_katalog"},
    # Ferrit Y30: positiver beta_Hcj -> Kälte-Entmagnetisierungsrisiko bei -40 °C!
    "ferrite":     {"label": "Ferrit Y30",  "Br": 0.40,  "mu_r": 1.07, "T_op_max": 250, "T_curie": 450, "rho_el": 1.0e4,  "alpha_Br": -0.0020, "Hcj_kAm":  250, "beta_Hcj":  0.00350, "density": 4900, "E": 150000, "nu": 0.28, "zug_mpa": 40, "druck_mpa":  700, "mech_beleg": "annahme", "temp_beleg": "orientierung_literatur"},
}

# Backward-compat alias for the structural FEM helper
MATERIALS = {k: {**v, "label": v["label"]} for k, v in LAMINATES.items()}

RPM_SWEEP = [500, 1000, 2000, 3000, 5000, 7000, 10000, 15000, 20000]


def _rpm_sweep_from_range(rpm_from: float, rpm_to: float, rpm_step: float) -> list[int]:
    """Build an RPM list from from/to/step, always including endpoints."""
    if rpm_step <= 0:
        rpm_step = 1000
    out = []
    r = rpm_from
    while r <= rpm_to + 1e-3:
        out.append(int(round(r)))
        r += rpm_step
    if not out or out[-1] < rpm_to:
        out.append(int(round(rpm_to)))
    return out


# ── Helpers ───────────────────────────────────────────────────────────────────

def _parse_frd(frd_path: str, yield_mpa: float = 0.0) -> dict:
    """Parse a CalculiX .frd file — scalars only (for summary dict)."""
    import math as _m
    disp: dict = {}
    stress_vm: dict = {}
    mode = None
    header_skip = 0

    try:
        with open(frd_path) as f:
            lines = f.readlines()
    except OSError:
        return {"solver_status": "FRD_NOT_FOUND", "frd_path": frd_path}

    for ln in lines:
        if " -4  DISP" in ln:
            mode = "disp"; header_skip = 4; continue
        if " -4  STRESS" in ln:
            mode = "stress"; header_skip = 6; continue
        if ln.startswith(" -4 ") and mode:
            mode = None; continue
        if header_skip > 0 and ln.startswith(" -5"):
            header_skip -= 1; continue

        if mode == "disp" and ln.startswith(" -1"):
            try:
                nid = int(ln[3:13])
                d1 = float(ln[13:25]); d2 = float(ln[25:37]); d3 = float(ln[37:49])
                mag = _m.sqrt(d1*d1 + d2*d2 + d3*d3)
                if mag < 1.0:
                    disp[nid] = mag
            except (ValueError, IndexError):
                pass
        elif mode == "stress" and ln.startswith(" -1"):
            try:
                nid = int(ln[3:13])
                sxx = float(ln[13:25]); syy = float(ln[25:37]); szz = float(ln[37:49])
                sxy = float(ln[49:61]); syz = float(ln[61:73]); szx = float(ln[73:85])
                vm = _m.sqrt(0.5 * ((sxx-syy)**2 + (syy-szz)**2 + (szz-sxx)**2
                                    + 6*(sxy*sxy + syz*syz + szx*szx)))
                stress_vm[nid] = vm
            except (ValueError, IndexError):
                pass

    valid_stress = {k: v for k, v in stress_vm.items() if k in disp}
    if not valid_stress:
        return {"solver_status": "NO_VALID_NODES", "frd_path": frd_path,
                "disp_nodes": len(disp), "stress_nodes": len(stress_vm)}

    max_vm = max(valid_stress.values())
    max_d  = max(disp.values()) if disp else 0.0
    sf = round(yield_mpa / max_vm, 2) if yield_mpa > 0 and max_vm > 0 else None

    return {
        "solver_status":       "OK",
        "max_von_mises_MPa":   round(max_vm, 2),
        "mean_von_mises_MPa":  round(sum(valid_stress.values()) / len(valid_stress), 2),
        "max_displacement_mm": round(max_d, 4),
        "max_displacement_um": round(max_d * 1e3, 3),
        "node_count":          len(valid_stress),
        "safety_factor":       sf,
    }


def _magnetlast_aus_stdout(stdout: str) -> dict:
    """Die ``MAGNETLAST:``-Marke des FreeCAD-Laufs — die LETZTE gilt.

    Das FEM-Skript faehrt eine Netzleiter (Grundmass → feiner → groeber) und
    traegt die Magnetlast je Versuch neu auf, weil ein anderes Netz andere
    Wandknoten hat. Gemeldet werden muss der Versuch, der GELOEST hat, also der
    letzte — die erste Marke gehoert zu einem Netz, das verworfen wurde.
    """
    treffer = re.findall(r"^MAGNETLAST:(\{.*\})\s*$", stdout or "", re.M)
    if not treffer:
        return {}
    try:
        return json.loads(treffer[-1])
    except (ValueError, TypeError):
        return {}


def _parse_frd_full(frd_path: str, yield_mpa: float = 0.0) -> dict:
    """Extended FRD parser — also returns per-node coords and displacements for plotting."""
    import math as _m

    nodes: dict[int, tuple[float,float,float]] = {}   # nid → (x, y, z) [mm]
    disp_vec: dict[int, tuple[float,float,float]] = {} # nid → (dx, dy, dz) [mm]
    disp_mag: dict[int, float] = {}
    stress_vm: dict[int, float] = {}
    # Elementtabelle. Sie stand bis zum 22.10.2026 nicht in diesem Parser, und
    # deshalb konnte das Ergebnis nur als PUNKTWOLKE gezeichnet werden: ohne
    # Knotenverbindungen gibt es keine Flaeche, keinen Schnitt und kein Loch an
    # der Stelle, wo die Magnettasche ist. Der Block steht in jeder .frd
    # ("    3C"), er wurde nur uebersprungen.
    elems: dict[int, tuple] = {}
    in_el_block = False
    el_offen = 0
    el_knoten: list = []
    mode = None
    header_skip = 0
    in_node_block = False

    try:
        with open(frd_path) as f:
            lines = f.readlines()
    except OSError:
        return {"solver_status": "FRD_NOT_FOUND"}

    for ln in lines:
        # Node-coordinate block starts with "    2C"
        if ln.startswith("    2C") or ln.startswith("  2C"):
            in_node_block = True; continue
        if in_node_block and ln.startswith(" -3"):
            in_node_block = False; continue
        if in_node_block and ln.startswith(" -1"):
            try:
                nid = int(ln[3:13])
                x = float(ln[13:25]); y = float(ln[25:37]); z = float(ln[37:49])
                nodes[nid] = (x, y, z)
            except (ValueError, IndexError):
                pass
            continue

        # Elementblock: "-1 <eid> <typ> <grp> <mat>", danach "-2"-Zeilen mit den
        # Knoten (Tet10 braucht zwei). Die Knotenzahl haengt am Typ: 3 = Tet4,
        # 6 = Tet10 (CalculiX-FRD-Elementtypen).
        if ln.startswith("    3C") or ln.startswith("  3C"):
            in_el_block = True; continue
        if in_el_block and ln.startswith(" -3"):
            in_el_block = False; el_offen = 0; continue
        if in_el_block:
            if ln.startswith(" -1"):
                w = ln.split()
                try:
                    eid = int(w[1]); typ = int(w[2])
                except (ValueError, IndexError):
                    el_offen = 0; continue
                el_offen = {3: 4, 6: 10, 1: 8, 4: 20, 2: 6, 5: 15}.get(typ, 0)
                el_knoten = []
                if el_offen:
                    elems[eid] = ()
                    el_aktuell = eid
                continue
            if ln.startswith(" -2") and el_offen:
                try:
                    el_knoten += [int(x) for x in ln.split()[1:]]
                except ValueError:
                    el_offen = 0; continue
                if len(el_knoten) >= el_offen:
                    elems[el_aktuell] = tuple(el_knoten[:el_offen])
                    el_offen = 0
                continue
            continue

        if " -4  DISP" in ln:
            mode = "disp"; header_skip = 4; continue
        if " -4  STRESS" in ln:
            mode = "stress"; header_skip = 6; continue
        if ln.startswith(" -4 ") and mode:
            mode = None; continue
        if header_skip > 0 and ln.startswith(" -5"):
            header_skip -= 1; continue

        if mode == "disp" and ln.startswith(" -1"):
            try:
                nid = int(ln[3:13])
                d1 = float(ln[13:25]); d2 = float(ln[25:37]); d3 = float(ln[37:49])
                mag = _m.sqrt(d1*d1 + d2*d2 + d3*d3)
                if mag < 1.0:
                    disp_vec[nid] = (d1, d2, d3)
                    disp_mag[nid] = mag
            except (ValueError, IndexError):
                pass
        elif mode == "stress" and ln.startswith(" -1"):
            try:
                nid = int(ln[3:13])
                sxx = float(ln[13:25]); syy = float(ln[25:37]); szz = float(ln[37:49])
                sxy = float(ln[49:61]); syz = float(ln[61:73]); szx = float(ln[73:85])
                vm = _m.sqrt(0.5 * ((sxx-syy)**2 + (syy-szz)**2 + (szz-sxx)**2
                                    + 6*(sxy*sxy + syz*syz + szx*szx)))
                stress_vm[nid] = vm
            except (ValueError, IndexError):
                pass

    valid = {k: v for k, v in stress_vm.items() if k in disp_mag}
    if not valid:
        return {"solver_status": "NO_VALID_NODES",
                "nodes": nodes, "disp_mag": disp_mag}
    elems = {e: ids for e, ids in elems.items() if ids}

    max_vm = max(valid.values())
    max_d  = max(disp_mag.values()) if disp_mag else 0.0
    # P99 = notch-toleranter Gate-Wert: das Rohmaximum an scharfen
    # Taschenkanten ist eine Gitter-Singularitaet; P99 ist der vertretbare
    # "schlechteste reale" Wert (verifiziert c2: FEM-P99 392 MPa ~ Kt x Lame 398).
    _sv   = sorted(valid.values())
    _i    = min(len(_sv) - 1, len(_sv) - 1 - len(_sv) // 100)
    notch_peak = _sv[_i]
    sf = round(yield_mpa / max_vm, 2) if yield_mpa > 0 and max_vm > 0 else None

    return {
        "solver_status":       "OK",
        "max_von_mises_MPa":   round(max_vm, 2),
        "notch_peak_MPa":      round(notch_peak, 2),
        "mean_von_mises_MPa":  round(sum(valid.values()) / len(valid), 2),
        "max_displacement_mm": round(max_d, 4),
        "max_displacement_um": round(max_d * 1e3, 3),
        "node_count":          len(valid),
        "element_count":       len(elems),
        "safety_factor":       sf,
        # Geometry data for plotting (not serialised to JSON)
        "_nodes":     nodes,
        "_elems":     elems,
        "_disp_vec":  disp_vec,
        "_disp_mag":  disp_mag,
        "_stress_vm": valid,
    }


def _fem_deformation_plot(frd_full: dict, geom: dict, rpm: float) -> tuple[str, dict]:
    """Generate deformation plot from parsed FRD data. Returns (base64_png, stats_dict)."""
    nodes    = frd_full.get("_nodes",    {})
    disp_vec = frd_full.get("_disp_vec", {})
    disp_mag = frd_full.get("_disp_mag", {})

    if not nodes or not disp_mag:
        return "", {}

    # Collect nodes that have both coordinates and valid displacement
    common = [nid for nid in disp_mag if nid in nodes]
    if not common:
        return "", {}

    xs  = np.array([nodes[n][0] for n in common])
    ys  = np.array([nodes[n][1] for n in common])
    um  = np.array([disp_mag[n] * 1e3 for n in common])   # mm → µm
    dxs = np.array([disp_vec[n][0] for n in common])
    dys = np.array([disp_vec[n][1] for n in common])

    u_max_um    = float(np.max(um))
    u_radial    = np.sqrt(xs**2 + ys**2)
    u_rad_disp  = np.abs(xs * dxs + ys * dys) / (u_radial + 1e-9)  # radial component
    u_radial_um = float(np.max(u_rad_disp) * 1e3)

    # Scale factor: exaggerate so the max deformation spans ~5% of rotor radius
    R_rot = geom["rotorOD"] / 2
    max_d_mm = float(np.max([disp_mag[n] for n in common]))
    scale_factor = max(1, int(R_rot * 0.05 / (max_d_mm + 1e-9)))
    scale_factor = min(scale_factor, 5000)

    xs_def = xs + dxs * scale_factor
    ys_def = ys + dys * scale_factor

    fig, axes = plt.subplots(1, 2, figsize=(13, 6), facecolor="#0d0d0d")

    for ax, (px, py, title_suffix) in zip(
            axes,
            [(xs,     ys,     f"Unverformt  (×1)"),
             (xs_def, ys_def, f"Verformt  (×{scale_factor})")]):
        ax.set_facecolor("#0d0d0d")
        sc = ax.scatter(px, py, c=um, cmap="plasma", s=2, vmin=0, vmax=max(u_max_um, 0.01))

        # Geometry reference circles
        th = np.linspace(0, 2*math.pi, 360)
        for r_mm, col in [(R_rot, "#aaa"), (geom["shaftD"]/2, "#888"),
                          (geom["statorID"]/2, "#555"), (geom["statorOD"]/2, "#444")]:
            ax.plot(r_mm*np.cos(th), r_mm*np.sin(th), col, lw=0.6, alpha=0.6)

        ax.set_aspect("equal")
        ax.set_title(f"{title_suffix}", color="#bbb", fontsize=9)
        ax.tick_params(colors="#666", labelsize=7)
        for sp in ax.spines.values(): sp.set_color("#333")
        ax.set_xlabel("x [mm]", color="#888", fontsize=8)
        ax.set_ylabel("y [mm]", color="#888", fontsize=8)

    cb = fig.colorbar(sc, ax=axes, pad=0.01, fraction=0.015)
    cb.set_label("Verschiebung [µm]", color="#aaa", fontsize=8)
    cb.ax.yaxis.set_tick_params(color="#666", labelsize=7)
    plt.setp(cb.ax.yaxis.get_ticklabels(), color="#aaa")

    fig.suptitle(
        f"FEM-Verformung Rotor  |  {rpm:,.0f} U/min  |  "
        f"u_max = {u_max_um:.2f} µm  |  Skalierung ×{scale_factor}".replace(",", "."),
        color="white", fontsize=10, y=1.01)
    fig.tight_layout()

    stats = {
        "u_max_um":     round(u_max_um, 3),
        "u_radial_um":  round(u_radial_um, 3),
        "scale_factor": scale_factor,
        "node_count":   len(common),
        "rpm":          rpm,
    }
    return _fig_b64(fig), stats


# ── Scaled deformation (single FEM solve → any RPM via rpm² linearity) ─────────
#
# A centrifugal load is a body force ∝ ω², and linear-elastic FEM is linear in the
# load, so BOTH the displacement field and the von-Mises stress scale exactly with
# (rpm/rpm_solve)².  We therefore solve CalculiX once (at rpm_solve, the worst-case
# max speed) and reconstruct the result at any other speed by this scale factor —
# used for the burst-speed estimate, the high-res single images (rated / max /
# burst) and every deformation-video frame, all from one solve.

def _deform_extract(frd_full: dict):
    """Pull node coords + displacement vectors from a parsed FRD into arrays.

    Returns (xs, ys, dxs, dys, dmag_mm) in mm, or None if no usable data.
    """
    nodes    = frd_full.get("_nodes",    {})
    disp_vec = frd_full.get("_disp_vec", {})
    disp_mag = frd_full.get("_disp_mag", {})
    common = [nid for nid in disp_mag if nid in nodes]
    if not common:
        return None
    xs   = np.array([nodes[n][0]    for n in common])
    ys   = np.array([nodes[n][1]    for n in common])
    dxs  = np.array([disp_vec[n][0] for n in common])
    dys  = np.array([disp_vec[n][1] for n in common])
    dmag = np.array([disp_mag[n]    for n in common])   # mm
    return xs, ys, dxs, dys, dmag


def _burst_rpm(sigma_solve_mpa: float, rpm_solve: float, yield_mpa: float) -> float | None:
    """Speed where the peak von-Mises stress reaches the yield limit (SF→1).

    σ ∝ rpm², so rpm_burst = rpm_solve · √(σ_yield / σ(rpm_solve)).
    """
    if sigma_solve_mpa <= 0 or rpm_solve <= 0 or yield_mpa <= 0:
        return None
    return rpm_solve * math.sqrt(yield_mpa / sigma_solve_mpa)


def _deform_title(title_prefix, rpm_target, u_max_um, sigma_t, sf_t, exagg):
    sf_txt = f"SF = {sf_t:.2f}" if sf_t is not None else "SF = –"
    if sf_t is not None and sf_t < 1.0:
        sf_txt += "  ⚠ Streckgrenze überschritten"
    return (f"{title_prefix}  |  {rpm_target:,.0f} U/min  |  u_max = {u_max_um:.2f} µm  |  "
            f"σ_v,max = {sigma_t:.0f} MPa  |  {sf_txt}  |  Überhöhung ×{exagg:.0f}"
            ).replace(",", ".")


def _render_deform_analytical(geom: dict, mat: dict, rpm_target: float, rpm_solve: float,
                              sigma_solve_mpa: float, yield_mpa: float, exagg: float,
                              px: int = 3000, max_um_clip: float | None = None,
                              title_prefix: str = "Verformung (analytisch)"
                              ) -> tuple[str, dict]:
    """Smooth render of the axisymmetric rotating-disc (Lamé) deformation.

    The analytical solution depends only on radius, so instead of a confusing
    scattered point cloud it is drawn as a SMOOTH filled annulus coloured by the
    radial displacement |u(r)|, with the undeformed rotor OD/bore outlines and the
    exaggerated deformed outlines (dashed) overlaid — so the radial growth reads at
    a glance and nobody mistakes it for a meshed FEM result.
    """
    a = max(geom["shaftD"] / 2.0, 1.0)                 # bore radius [mm]
    b = max(geom["rotorOD"] / 2.0, a + 1.0)            # OD radius [mm]
    E = float(mat["E"]) * 1e6; nu = float(mat["nu"]); rho = float(mat["density"])
    omega = rpm_target * 2 * math.pi / 60.0
    C  = rho * omega ** 2
    am, bm = a / 1000.0, b / 1000.0

    def _u_mm(r_mm):                                    # radial displacement [mm] at r
        rm = np.asarray(r_mm) / 1000.0; r2 = rm * rm
        with np.errstate(divide="ignore", invalid="ignore"):
            sr = (3 + nu) / 8.0 * C * (am * am + bm * bm - am * am * bm * bm / r2 - r2)
            st = C / 8.0 * ((3 + nu) * (am * am + bm * bm + am * am * bm * bm / r2)
                            - (1 + 3 * nu) * r2)
            return (rm / E * (st - nu * sr)) * 1000.0

    N = 520; ext = b * 1.12
    g = np.linspace(-ext, ext, N); X, Y = np.meshgrid(g, g)
    Rmm = np.hypot(X, Y)
    um_field = np.abs(_u_mm(Rmm)) * 1000.0             # mm → µm
    um_field = np.where((Rmm >= a) & (Rmm <= b), um_field, np.nan)
    u_max_um = float(np.nanmax(um_field)) if np.isfinite(um_field).any() else 0.0

    s       = (rpm_target / rpm_solve) ** 2 if rpm_solve > 0 else 0.0
    sigma_t = sigma_solve_mpa * s
    sf_t    = (yield_mpa / sigma_t) if sigma_t > 1e-6 else None
    vmax    = max_um_clip if (max_um_clip and max_um_clip > 0) else max(u_max_um, 0.01)

    fig_in = max(5.0, px / 600.0)
    fig, ax = plt.subplots(figsize=(fig_in, fig_in), facecolor="#0d0d0d")
    ax.set_facecolor("#0d0d0d")
    im = ax.imshow(um_field, extent=[-ext, ext, -ext, ext], origin="lower",
                   cmap="plasma", vmin=0, vmax=vmax, interpolation="bilinear")
    th = np.linspace(0, 2 * math.pi, 360); ct, st_ = np.cos(th), np.sin(th)
    for r_mm in (b, a):
        ax.plot(r_mm * ct, r_mm * st_, "#aaa", lw=0.8, alpha=0.6)        # undeformed
        rd = r_mm + float(_u_mm(r_mm)) * exagg
        ax.plot(rd * ct, rd * st_, "#00e5ff", lw=1.0, ls="--", alpha=0.9)  # deformed (×exagg)
    ax.set_aspect("equal"); ax.axis("off")

    cb = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.02)
    cb.set_label("Radiale Verschiebung |u| [µm]", color="#ddd", fontsize=10)
    cb.ax.tick_params(color="#666", labelcolor="#bbb", labelsize=8)
    cb.outline.set_edgecolor("#444")
    handles = [Line2D([0], [0], color="#aaa", lw=1.2, label="unverformt (OD/Bohrung)"),
               Line2D([0], [0], color="#00e5ff", lw=1.2, ls="--",
                      label=f"verformt ×{exagg:.0f}")]
    ax.legend(handles=handles, loc="lower left", fontsize=8, framealpha=0.6,
              facecolor="#0d0d0d", edgecolor="#444", labelcolor="#ddd")
    fig.suptitle(_deform_title(title_prefix, rpm_target, u_max_um, sigma_t, sf_t, exagg),
                 color="white", fontsize=11, y=0.98)
    fig.tight_layout()
    stats = {"rpm": round(rpm_target), "u_max_um": round(u_max_um, 3),
             "sigma_max_MPa": round(sigma_t, 1),
             "safety_factor": round(sf_t, 2) if sf_t is not None else None,
             "scale_factor": round(exagg)}
    dpi = max(90, int(px / fig_in))
    return _fig_b64(fig, dpi=dpi), stats


def _render_deform_single(arrays, geom: dict, rpm_target: float, rpm_solve: float,
                          sigma_solve_mpa: float, yield_mpa: float, exagg: float,
                          px: int = 3000, max_um_clip: float | None = None,
                          subsample: int | None = None,
                          title_prefix: str = "FEM-Verformung") -> tuple[str, dict]:
    """Render ONE deformed-rotor view at ``rpm_target`` from the single solve.

    arrays      : output of _deform_extract (solved at rpm_solve).
    exagg       : fixed displacement exaggeration factor (shared across all images
                  / video frames so the growth with speed is visually comparable).
    max_um_clip : fixed colour-scale ceiling [µm] for a consistent colour map.
    subsample   : plot every Nth node (video frames use this for speed).
    """
    xs, ys, dxs, dys, dmag = arrays
    if subsample and subsample > 1:
        xs, ys, dxs, dys, dmag = (a[::subsample] for a in (xs, ys, dxs, dys, dmag))

    s          = (rpm_target / rpm_solve) ** 2 if rpm_solve > 0 else 0.0   # rpm² scaling
    um         = dmag * s * 1e3                                            # mm → µm
    u_max_um   = float(np.max(um)) if um.size else 0.0
    sigma_t    = sigma_solve_mpa * s
    sf_t       = (yield_mpa / sigma_t) if sigma_t > 1e-6 else None

    xs_def = xs + dxs * s * exagg
    ys_def = ys + dys * s * exagg

    R_rot = geom["rotorOD"] / 2
    vmax  = max_um_clip if (max_um_clip and max_um_clip > 0) else max(u_max_um, 0.01)

    fig_in = max(5.0, px / 600.0)
    fig, ax = plt.subplots(figsize=(fig_in, fig_in), facecolor="#0d0d0d")
    ax.set_facecolor("#0d0d0d")
    sc = ax.scatter(xs_def, ys_def, c=um, cmap="plasma", s=3, vmin=0, vmax=vmax)
    th = np.linspace(0, 2 * math.pi, 360)
    for r_mm, col in [(R_rot, "#aaa"), (geom["shaftD"] / 2, "#888")]:
        ax.plot(r_mm * np.cos(th), r_mm * np.sin(th), col, lw=0.7, alpha=0.55)
    ax.set_aspect("equal"); ax.axis("off")

    cb = fig.colorbar(sc, ax=ax, fraction=0.046, pad=0.02)
    cb.set_label("Verschiebung [µm]", color="#ddd", fontsize=10)
    cb.ax.tick_params(color="#666", labelcolor="#bbb", labelsize=8)
    cb.outline.set_edgecolor("#444")

    fig.suptitle(_deform_title(title_prefix, rpm_target, u_max_um, sigma_t, sf_t, exagg),
                 color="white", fontsize=11, y=0.98)
    fig.tight_layout()

    stats = {
        "rpm":          round(rpm_target),
        "u_max_um":     round(u_max_um, 3),
        "sigma_max_MPa": round(sigma_t, 1),
        "safety_factor": round(sf_t, 2) if sf_t is not None else None,
        "scale_factor": round(exagg),
    }
    dpi = max(90, int(px / fig_in))
    return _fig_b64(fig, dpi=dpi), stats


def _deformation_video(arrays, geom: dict, rpm_max: float, rpm_solve: float,
                       sigma_solve_mpa: float, yield_mpa: float, exagg: float,
                       max_um_clip: float, frames_dir: str, n_frames: int = 30,
                       title_prefix: str = "FEM-Verformung",
                       smooth_mat: dict | None = None,
                       netz: dict | None = None) -> str | None:
    """Render an rpm 0→rpm_max deformation ramp (fixed exaggeration) → anim.mp4.

    The displacement grows with rpm² at the fixed exaggeration, so the rotor is
    seen visibly bulging out as speed rises — a feel for where/how it deforms.
    ``smooth_mat`` set → use the smooth analytical (Lamé) renderer instead of the
    FEM point-scatter (so the analytical video is a clean filled annulus too).

    ``netz`` (Knoten/Elemente/Werte aus dem ``.frd``) → die Rampe wird mit
    DEMSELBEN Schnitt gezeichnet wie die Standbilder. Sie dafuer bei der
    Punktwolke zu lassen waere der schlechtere von zwei Fehlern: dann zeigten
    Video und Standbild desselben Laufs zwei verschiedene Darstellungen
    derselben Zahlen, und man sucht den Unterschied in der Physik.
    """
    os.makedirs(frames_dir, exist_ok=True)
    # subsample nodes for speed (video frames are small); keep >= ~6k points
    npts = len(arrays[0])
    sub  = max(1, npts // 6000)
    rpms = np.linspace(0.0, rpm_max, max(2, n_frames))
    if netz:
        import ema_struktbild as _sbv
        for i, rpm in enumerate(rpms):
            _sk = ((float(rpm) / rpm_solve) ** 2) if rpm_solve > 0 else 0.0
            _sig = sigma_solve_mpa * _sk
            _sf = (yield_mpa / _sig) if _sig > 1e-6 else None
            b64, _st = _sbv.feldbild(
                netz["knoten"], netz["elemente"], geom, groesse="verformung",
                wert_knoten=netz["u_um"], verschiebung=netz["u_vec"],
                z=netz.get("z"), skal=_sk, exagg=exagg,
                vmin=0.0, vmax=max_um_clip, yield_mpa=yield_mpa,
                titel=(f"Verformung im Schnitt  |  {float(rpm):,.0f} U/min  |  "
                       f"σ_v,max = {_sig:.0f} MPa  |  "
                       + (f"SF = {_sf:.2f}" if _sf else "SF = –")
                       + f"  |  Überhöhung ×{exagg:.0f}").replace(",", "."),
                px=700)
            if b64:
                _save_png_b64(b64, os.path.join(frames_dir, f"frame_{i:04d}.png"))
        return _make_video(frames_dir, fps=12)
    for i, rpm in enumerate(rpms):
        if smooth_mat is not None:
            b64, _ = _render_deform_analytical(
                geom, smooth_mat, float(rpm), rpm_solve, sigma_solve_mpa, yield_mpa,
                exagg, px=700, max_um_clip=max_um_clip, title_prefix=title_prefix)
        else:
            b64, _ = _render_deform_single(
                arrays, geom, float(rpm), rpm_solve, sigma_solve_mpa, yield_mpa,
                exagg, px=700, max_um_clip=max_um_clip, subsample=sub,
                title_prefix=title_prefix)
        _save_png_b64(b64, os.path.join(frames_dir, f"frame_{i:04d}.png"))
    return _make_video(frames_dir, fps=12)


def _analytical_deform_arrays(geom: dict, mat: dict, rpm: float, n: int = 6000):
    """Rotating annular-disc (Lamé, plane stress) deformation — FEM-free fallback.

    Returns ((xs, ys, dxs, dys, dmag) in mm at ``rpm``, sigma_hoop_max_MPa).
    Used when CalculiX cannot solve the rotor (e.g. thin/disconnected iron bridges
    in aggressive multi-layer topologies) so the Verformung tab still shows the
    radial growth. Radial displacement u(r) = r/E·(σ_θ − ν·σ_r); the disc is the
    rotor annulus shaft→OD. Same arrays shape as _deform_extract, so the existing
    renderer/video (rpm² scaling) work unchanged.
    """
    a = max(geom["shaftD"] / 2.0, 1.0) / 1000.0     # inner radius [m]
    b = max(geom["rotorOD"] / 2.0, a * 1000 + 1) / 1000.0
    E   = float(mat["E"]) * 1e6                      # MPa → Pa
    nu  = float(mat["nu"]);  rho = float(mat["density"])
    omega = rpm * 2 * math.pi / 60.0
    C = rho * omega ** 2
    rng = np.random.default_rng(0)
    rr = np.sqrt(rng.uniform((a / b) ** 2, 1.0, n)) * b     # radius [m], area-uniform
    th = rng.uniform(0, 2 * math.pi, n)
    r2 = rr * rr
    sr = (3 + nu) / 8.0 * C * (a * a + b * b - a * a * b * b / r2 - r2)
    st = C / 8.0 * ((3 + nu) * (a * a + b * b + a * a * b * b / r2) - (1 + 3 * nu) * r2)
    u  = rr / E * (st - nu * sr)                            # radial displacement [m]
    rr_mm = rr * 1000.0;  ur_mm = u * 1000.0
    cx, cy = np.cos(th), np.sin(th)
    xs, ys = rr_mm * cx, rr_mm * cy
    dxs, dys = ur_mm * cx, ur_mm * cy
    dmag = np.abs(ur_mm)
    sigma_hoop_max = float(np.max(st)) / 1e6               # Pa → MPa (peak at bore)
    return (xs, ys, dxs, dys, dmag), sigma_hoop_max


def _log(state, msg, progress=None):
    state["log"].append(msg)
    if progress is not None:
        state["progress"] = int(progress)


def _mat_fc(m: dict) -> dict:
    return {
        "Name":          m["label"],
        "YoungsModulus": f"{m['E']} MPa",
        "PoissonRatio":  str(m["nu"]),
        "Density":       f"{m['density']} kg/m^3",
    }


def _fig_b64(fig, dpi: int = 90) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode()


# ── Field frame (single rotor angle) ─────────────────────────────────────────

# Physical display ceiling: electrical steel saturates ~2 T, so the colour scale
# and heatmap are capped here. The linear FDM can compute higher |B| at tooth
# corners (artefacts); the nonlinear saturation pass (run_em_analysis saturate=True)
# removes them physically, and this cap keeps even the linear frames honest.
IRON_B_SAT_DISPLAY = 2.1


def _field_vmax(B) -> float:
    """Display ceiling for the |B| heatmap.

    A plain percentile is dominated by the low-field air/gap pixels (vmax ends up
    ~0.7 T) so the iron — which runs 0.5–1.5 T — over-saturates to the top of the
    colour map.  Instead anchor vmax to the high field (99.9th percentile of the
    spike-clipped magnitude, ≈ the iron peak), floored to 1.6 T so weak-field
    designs stay legible — and capped at the physical saturation level so the
    scale never reads an unphysical >2 T.
    """
    Bc  = np.minimum(B, IRON_B_SAT_DISPLAY)
    pos = Bc[Bc > 1e-4]
    if pos.size == 0:
        return 1.6
    return min(IRON_B_SAT_DISPLAY, max(1.6, 1.4 * float(np.percentile(pos, 99.9))))


# Farbe je Rolle -- dieselbe Zuordnung wie `ema_laeufer.js FARBE`, aber als
# UMRISS: auf einem Feldbild soll das Teil erkennbar sein, ohne das Feld
# darunter zuzudecken.
_UMRISS_FARBE = {"pol": "#9fb4d8", "eisen": "#9fb4d8", "luft": "#cfd6e4",
                 "kupfer": "#e0a060", "alu": "#dfe3e8"}


def _draw_laeufer_umrisse(ax, geom: dict, sc: float, ctr: float,
                          rotor_angle: float = 0.0) -> None:
    """Umrisse dessen, was im Laeufer einer MAGNETLOSEN Bauart liegt.

    Kaefigstaebe, Flussbarrieren, Schenkelpole mit ihren Erregerspulen,
    Ankernuten -- gezeichnet aus ``ema_laeuferbild.teile()`` und
    ``ema_laeuferbild.umriss()``, also aus genau den Zahlen, die
    ``ema_analysis._rasterise`` ins Gitter stempelt. Damit kann das Bild dem
    Feld darunter nicht widersprechen; eine eigene Zeichenrechnung waere die
    vierte Fassung derselben Geometrie.
    """
    from matplotlib.patches import Polygon as MplPoly
    try:
        import ema_laeuferbild as _LB
        lb = _LB.teile(geom, float(geom.get("axialLen") or 80.0))
    except Exception:                                        # noqa: BLE001
        return
    c, s_ = math.cos(rotor_angle), math.sin(rotor_angle)
    for t in (lb.get("teile") or []):
        try:
            pts = _LB.umriss(t)
        except Exception:                                    # noqa: BLE001
            continue
        farbe = _UMRISS_FARBE.get(str(t.get("rolle")), "#9fb4d8")
        verts = [(ctr + (x * c - y * s_) * sc, ctr + (x * s_ + y * c) * sc)
                 for x, y in pts]
        ax.add_patch(MplPoly(verts, closed=True, fill=False, ec=farbe,
                             lw=0.7, alpha=0.85, zorder=11))
    # Der Staender der Gleichstrommaschine ist der einzige, der eigene Teile
    # hat -- und er dreht sich NICHT mit.
    for t in (lb.get("staender") or []):
        try:
            pts = _LB.umriss(t)
        except Exception:                                    # noqa: BLE001
            continue
        if str(t.get("rolle")) == "eisen":
            continue                                # der Vollring sagt nichts
        farbe = _UMRISS_FARBE.get(str(t.get("rolle")), "#9fb4d8")
        ax.add_patch(MplPoly([(ctr + x * sc, ctr + y * sc) for x, y in pts],
                             closed=True, fill=False, ec=farbe, lw=0.7,
                             alpha=0.85, zorder=11))


def _draw_magnet_outlines(ax, geom: dict, sc: float, ctr: float,
                          rotor_angle: float = 0.0) -> None:
    """Overlay each magnet's outline on a field frame, matching the rasteriser's
    placement (ema_analysis._rasterise). Interior/flat magnets are rectangles,
    surface magnets annular wedges; coloured red (N) / blue (S)."""
    from matplotlib.patches import Polygon as MplPoly
    from ema_topology import magnet_legs
    # **Eine Bauart ohne Magnete bekommt keine Magnetumrisse.** Diese Funktion
    # fragte die Maschinenart nicht und zeichnete deshalb auf JEDEM Feldbild
    # zwoelf rote und blaue Magnete -- auch auf dem einer Asynchronmaschine
    # (gemessen 20.09.2026: 12 Umrisse fuer alle fuenf Bauarten). Gemeldet als
    # „wenn ich die asm rechne, sind die magnete mit dargestellt": das Raster
    # unter dem Bild war seit dem 20.09. richtig, die Zeichnung darueber nicht.
    # Statt dessen wird gezeichnet, was WIRKLICH im Laeufer liegt -- aus
    # derselben `ema_laeuferbild.teile()`, aus der auch der Rasterer liest.
    import ema_maschinenart as _MAm
    if not _MAm.hole(_MAm.art_code(geom)).hat_magnete:
        _draw_laeufer_umrisse(ax, geom, sc, ctr, rotor_angle)
        return
    try:
        legs, _meta = magnet_legs(geom)
    except Exception:
        return
    poles = int(geom["p"]) * 2
    r_ro  = (geom["rotorOD"] / 2) * sc
    for p_i in range(poles):
        pole_ang = p_i * (2 * math.pi / poles) + rotor_angle
        sign     = 1 if p_i % 2 == 0 else -1
        cp, sp   = math.cos(pole_ang), math.sin(pole_ang)
        # Colour by the POLE's PHYSICAL polarity (red = N = net magnetisation pointing
        # radially OUT, blue = S = inward), summed over all legs of the pole. This is
        # the ONLY rule that means the same thing for every topology — pure pole-index
        # parity gives red=S for a V-pole but red=N for SPM (the V arms magnetise
        # inward), so red would mean different polarities in different motors. The
        # IDENTICAL net-radial rule runs in ema.html drawRotor(), so red = the same
        # physical pole in the canvas AND this FEM field plot. Falls back to index
        # parity only when the net radial component vanishes (e.g. spoke = tangential).
        net = 0.0
        for lg in legs:
            la = pole_ang + lg.tilt
            lx, ly = math.cos(la), math.sin(la)
            if lg.mag_mode == "tangential":
                mdx, mdy = -sp, cp
            elif lg.mag_mode == "radial":
                b = pole_ang + lg.mag_rot
                mdx, mdy = math.cos(b), math.sin(b)
            else:
                mdx, mdy = -ly, lx
            if geom.get("magOrient") == "longitudinal":
                mdx, mdy = -mdy, mdx
            amp = sign * lg.mag_sign
            if lg.placement == "surface":
                ca = pole_ang + lg.offset / (geom["rotorOD"] / 2)
                pax, pay = math.cos(ca), math.sin(ca)
            else:
                sx0 = lg.r_pos * cp - lg.offset * sp
                sy0 = lg.r_pos * sp + lg.offset * cp
                mx = sx0 + 0.5 * lg.length * lx
                my = sy0 + 0.5 * lg.length * ly
                rr = math.hypot(mx, my) or 1.0
                pax, pay = mx / rr, my / rr
            net += amp * (mdx * pax + mdy * pay)
        is_n = (net > 0) if abs(net) > 1e-6 else (sign >= 0)
        col  = "#ff5a5a" if is_n else "#4db8ff"
        for lg in legs:
            if lg.placement == "surface":
                magH = lg.thickness * sc
                cang = pole_ang + lg.offset / (geom["rotorOD"] / 2)
                harc = (lg.length / 2) / (geom["rotorOD"] / 2)
                a = np.linspace(cang - harc, cang + harc, 16)
                pts = [(ctr + r_ro * math.cos(t), ctr + r_ro * math.sin(t)) for t in a]
                pts += [(ctr + (r_ro - magH) * math.cos(t),
                         ctr + (r_ro - magH) * math.sin(t)) for t in a[::-1]]
            else:
                long_ang = pole_ang + lg.tilt
                lx, ly = math.cos(long_ang), math.sin(long_ang)
                sx = lg.r_pos * sc * cp - lg.offset * sc * sp
                sy = lg.r_pos * sc * sp + lg.offset * sc * cp
                w, h = lg.length * sc, lg.thickness * sc
                def P(l, t):
                    return (ctr + sx + l * lx + t * (-ly),
                            ctr + sy + l * ly + t * lx)
                pts = [P(0, -h / 2), P(w, -h / 2), P(w, h / 2), P(0, h / 2)]
            ax.add_patch(MplPoly(pts, closed=True, fill=False,
                                 edgecolor=col, lw=0.9, alpha=0.9, zorder=15))


def _field_frame(geom: dict, rotor_angle: float, N: int = 120,
                 iq: float = 0.0, id_: float = 0.0,
                 rpm: float = 0.0, vmax_clip: float | None = None,
                 sf_ref: float | None = None, out_px: int | None = None,
                 saturate: bool = False, b_ceiling: float | None = None,
                 magnet_outlines: bool = False) -> str:
    # b_ceiling overrides the physical display clip + colour-scale ceiling so the
    # user can widen/narrow the |B| scale (field_bmax). Falls back to the steel-
    # saturation default when not set.
    ceil = float(b_ceiling) if (b_ceiling and b_ceiling > 0) else IRON_B_SAT_DISPLAY
    em = ema_analysis.run_em_analysis(geom, N=N, rotor_angle=rotor_angle,
                                       iq=iq, id_=id_, fdm_iters=120,
                                       sf_ref=sf_ref, saturate=saturate)
    sc, ctr = em["scale"], em["center"]
    B, A    = em["B_mag"], em["A"]

    # out_px (preview) drives a larger, sharper output bitmap (fixed 5.2" figure,
    # higher dpi); the default animation frames keep the compact ~470 px size.
    fig, ax = plt.subplots(figsize=(5.2, 5.2), facecolor="#0d0d0d")
    ax.set_facecolor("#0d0d0d")

    # Clip |B| to the physical iron-saturation ceiling: the linear FDM produces
    # unphysical spikes at the stair-stepped iron/air corners; real steel can't
    # exceed ~2 T (the nonlinear saturate pass enforces this in the solve, this
    # clip also keeps the linear animation frames honest).
    B = np.minimum(B, ceil)

    # Mask everything OUTSIDE the stator OD. The FDM domain is padded with an air
    # margin out to an artificial A=0 (Dirichlet) boundary, so the vector potential
    # A still varies across that outer air ring even though the flux density |B|
    # there is essentially zero — drawing A-contours (field lines) in it gives the
    # misleading impression of lots of flux escaping the stator. Physically the
    # back-iron yoke (µr≈500 ≫ air) confines the flux, so we blank the housing/air
    # region beyond the stator OD: field lines + heatmap are limited to the machine.
    _ny, _nx = B.shape
    _yy, _xx = np.mgrid[0:_ny, 0:_nx]
    _r_mm    = np.hypot(_xx - ctr, _yy - ctr) / sc
    _outside = _r_mm > (geom["statorOD"] / 2.0) * 1.02
    B = np.where(_outside, np.nan, B)
    A = np.where(_outside, np.nan, A)
    vmax = (vmax_clip if (vmax_clip is not None and vmax_clip > 0)
            else (ceil if (b_ceiling and b_ceiling > 0) else _field_vmax(B)))
    # magma (black→purple→pink→white) + a γ=0.5 power norm: the air gap stays dark,
    # the iron spreads across purple→magenta→pink so the individual field steps are
    # visible instead of the whole rotor over-saturating to the pale top of the map.
    im = ax.imshow(B, origin="lower", cmap="magma",
                   norm=PowerNorm(0.5, vmin=0.0, vmax=vmax))

    # Field lines — percentile-spaced so equal flux tubes are shown, not equal A increments.
    # This concentrates more lines in the magnetically active regions (air gap, magnet pockets).
    # 28 levels stays legible at high resolution (50 turned the iron into a cyan mesh).
    # Levels from the INSIDE-the-stator field only (A is NaN outside now); contour
    # treats NaN as masked, so no field lines are drawn in the housing/air ring.
    pcts   = np.linspace(3, 97, 28)
    lvls   = np.unique(np.nanpercentile(A, pcts))
    lvls   = lvls[np.isfinite(lvls)]
    if lvls.size:
        ax.contour(A, levels=lvls, colors="#00e5ff", linewidths=0.5, alpha=0.75)

    # Geometry outlines
    th = np.linspace(0, 2 * math.pi, 360)
    for r_mm, col, lw in [
        (geom["statorOD"] / 2, "white", 0.8),
        (geom["statorID"] / 2, "white", 0.8),
        (geom["rotorOD"]  / 2, "#ccc",  0.7),
        (geom["shaftD"]   / 2, "#888",  0.6),
    ]:
        r_px = r_mm * sc
        ax.plot(ctr + r_px * np.cos(th), ctr + r_px * np.sin(th), col, lw=lw)

    # Magnet outlines (so the magnets are visibly delineated, not just implied by the
    # field). Same placement math as ema_analysis._rasterise; N=red / S=blue.
    if magnet_outlines:
        _draw_magnet_outlines(ax, geom, sc, ctr, rotor_angle)

    # Larger fonts on the high-resolution single-frame previews so the colour-bar
    # label / ticks / legend stay readable; compact on the small animation frames.
    big   = bool(out_px and out_px >= 1200)
    fs_t  = 11 if big else 8       # title
    fs_cb = 10 if big else 7       # colour-bar label
    fs_tk = 9  if big else 6       # colour-bar ticks
    fs_lg = 9  if big else 6       # legend

    # Colour bar — the heatmap encodes the flux-density magnitude |B| in Tesla.
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.02)
    cbar.set_label("Flussdichte |B|  (T)", color="#ddd", fontsize=fs_cb)
    cbar.ax.tick_params(color="#666", labelcolor="#bbb", labelsize=fs_tk)
    cbar.outline.set_edgecolor("#444")
    # Explicit ticks (PowerNorm spaces them non-linearly) up to the display ceiling.
    cb_ticks = np.round(np.linspace(0.0, vmax, 6), 2)
    cbar.set_ticks(cb_ticks)

    # Legend — explains the overlays (what the lines mean), with units in the labels.
    handles = [Line2D([0], [0], color="#00e5ff", lw=0.9,
                      label="Feldlinien (Vektorpot. A)")]
    handles += [Line2D([0], [0], color=c, lw=1.0, label=l) for c, l in
                [("white", "Stator (OD/ID)"), ("#ccc", "Rotor (OD)"), ("#888", "Welle")]]
    leg = ax.legend(handles=handles, loc="lower left", fontsize=fs_lg,
                    framealpha=0.6, facecolor="#0d0d0d", edgecolor="#444",
                    labelcolor="#ddd", borderpad=0.5, handlelength=1.4)
    leg.set_zorder(20)

    title_parts = [f"Magnetfeld  |  θ = {math.degrees(rotor_angle):.1f}°"]
    if rpm > 0:
        title_parts.append(f"{rpm:,.0f} U/min".replace(",", "."))
        title_parts.append(f"i_q={iq:.0f} i_d={id_:.0f} A")
    ax.set_title("  |  ".join(title_parts), color="#bbb", fontsize=fs_t, pad=3)
    ax.axis("off")
    fig.tight_layout(pad=0.1)
    dpi = max(90, int(out_px / 5.2)) if out_px else 90
    return _fig_b64(fig, dpi=dpi)


PREVIEW_N_MAX_DIRECT = 2500   # direct splu ceiling on a ~32 GB host (~15 GB peak)
PREVIEW_N_MAX_AMG    = 6000   # pyamg AMG ceiling (~5–6 GB at 5000, ~8–9 GB at 6000)


def _axial_preview_frame(data: dict, geom: dict) -> dict:
    """Ein Einzelbild der SCHEIBE: der abgewickelte Schnitt beim mittleren Radius.

    Dieselbe Zeichnung wie im Lauf (`ema_axial_fdm.schnitt_figur`), damit
    Vorschau und Ergebnis nicht zwei Bilder derselben Maschine zeigen.

    Was zurueckkommt, traegt dieselben Schluessel wie der radiale Weg
    (`png_b64`, `B_gap_T`, `iq`, `id`, `rpm`, `N`) -- die Anzeige im Browser ist
    eine. Dazu `flussweg: "axial"` und `radius_mm`, denn ein abgewickelter
    Schnitt OHNE den Radius, bei dem er liegt, ist keine Aussage: Polteilung und
    Nutteilung wachsen mit r, der kritische Punkt sitzt am INNENrand.
    """
    import base64 as _b64p
    import io as _iop

    import ema_axial_fdm as _AFP

    N       = int(data.get("frame_resolution", data.get("fdm_resolution", 360)))
    N       = max(160, min(900, N))      # der Schnitt ist ein eigenes Gitter
    rpm     = float(data.get("rpm", data.get("rpm_from", 3000.0)))
    last_nm = float(data.get("load_nm", 0.0) or 0.0)

    a = __import__("ema_axial").auslegung(geom)
    r_b = 0.5 * (a["r_innen_m"] + a["r_aussen_m"])

    iq = id_ = 0.0
    bp_grund = ""
    if last_nm > 0:
        try:
            bp = _AFP.betriebspunkt(geom, rpm, last_nm)
            iq, id_ = float(bp["i_q_A"]), float(bp["i_d_A"])
        except Exception as e:                                   # noqa: BLE001
            bp_grund = f"{type(e).__name__}: {e}"

    fig, sch = _AFP.schnitt_figur(geom, r_b, N, iq, id_)
    buf = _iop.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=_AFP.GRUND)
    try:
        import matplotlib.pyplot as _plt
        _plt.close(fig)
    except Exception:                                            # noqa: BLE001
        pass
    png = _b64p.b64encode(buf.getvalue()).decode()

    # Die Zahl kommt aus DIESEM Schnitt, nicht aus der analytischen Stufe 1:
    # ein Bild und eine Zahl nebeneinander muessen dieselbe Rechnung meinen.
    try:
        b_gap = float(_AFP.schnitt(geom, r_b, N, iq, id_)["b_n_grundwelle_T"])
    except Exception:                                            # noqa: BLE001
        b_gap = float(_AFP.eichung_magnet_grundwelle(geom))
    return {"png_b64": png, "B_gap_T": round(b_gap, 4),
            "iq": round(iq, 1), "id": round(id_, 1), "rpm": rpm, "N": N,
            "out_px": None, "rotor_angle_deg": 0.0,
            "flussweg": "axial", "radius_mm": round(r_b * 1000.0, 1),
            "bauform": sch.get("bauform"),
            "polteilungen": sch.get("n_polteilungen"),
            "hinweis": ("Abgewickelter Schnitt beim mittleren Radius "
                        f"(r = {r_b*1000:.1f} mm) — Mehrschnitt-Stufe, KEINE "
                        "3-D-Loesung. Die hellen Linien sind Hoehenlinien von A, "
                        "also die Feldlinien."
                        + (f" ⚠ Betriebspunkt nicht gerechnet: {bp_grund}"
                           if bp_grund else "")
                        + ("" if last_nm > 0 else " Leerlauf (keine Last gesetzt).")),
            }


def render_preview_frame(data: dict) -> dict:
    """Render exactly ONE field frame for a quick visual preview.

    No FreeCAD, no FEM, no animation — just the field setup of `run_pipeline`
    (magnet remanence/permeability override, open-circuit calibration, dq-current
    estimate) followed by a single FDM solve + render.  Useful to check geometry
    and the colour scale without a full multi-minute run.  Honours optional
    `rotor_angle_deg`, `rpm` and `load_nm` in `data`; resolution comes from
    `frame_resolution` (falls back to `fdm_resolution`).  Returns a dict with the
    base64 PNG plus the operating point used.

    Up to N≈2500 the exact direct factorisation is used (~M^1.1 memory: N=2000 ≈
    9 GB). Beyond that — if pyamg is installed — the CG-accelerated AMG branch
    takes over (~5–6 GB at 5000), so the grid is capped at `PREVIEW_N_MAX_AMG`;
    without pyamg the cap is `PREVIEW_N_MAX_DIRECT` to avoid OOM-ing the host.
    """
    geom    = data["geom"]
    mag     = MAGNETS.get(data.get("magnet", "ndfeb_n35"), MAGNETS["ndfeb_n35"])

    # ── Die Scheibe bekommt IHREN Schnitt ────────────────────────────────────
    # **Hier stand kein einziges Wort ueber den Flussweg**, und das ist der
    # ganze Fehler: alles darunter rastert ueber `ema_analysis._rasterise`, also
    # `hypot(X, Y)` und `ema_topology.magnet_legs` -- einen Zylinderquerschnitt
    # mit RADIALEN Magneten. Auf einen axialen Payload angewandt zeichnete die
    # Vorschau damit eine IPM-Maschine, die es nicht gibt; gemeldet als „es geht
    # eine Einzelbildberechnung, aber dann werden auch Radialmagnete mit
    # berechnet. Das ist ganz einfach falsch."
    #
    # Gezeichnet wird statt dessen derselbe abgewickelte Schnitt, den der Lauf
    # und der Bericht zeigen (`ema_axial_fdm.schnitt_figur`) -- eine zweite
    # Zeichenfassung waere die naechste Stelle, an der die beiden auseinander
    # laufen, ohne dass es jemand sieht.
    import ema_fluss as _FLSP        # lokal: `run_pipeline` importiert es selbst
    if _FLSP.flussweg(geom) == "axial":
        return _axial_preview_frame(data, geom)

    N       = int(data.get("frame_resolution", data.get("fdm_resolution", 200)))
    n_max   = PREVIEW_N_MAX_AMG if ema_analysis._HAVE_PYAMG else PREVIEW_N_MAX_DIRECT
    if N > n_max:
        if ema_analysis._HAVE_PYAMG:
            raise ValueError(
                f"Auflösung {N} px übersteigt das Limit ({n_max} px) des "
                f"Multigrid-Solvers auf dieser Maschine.")
        raise ValueError(
            f"Auflösung {N} px übersteigt das Limit des direkten Solvers "
            f"({n_max} px ≈ 15 GB RAM). Für höhere Auflösungen pyamg installieren "
            f"(pip install pyamg) — dann ist der Multigrid-Solver bis "
            f"{PREVIEW_N_MAX_AMG} px verfügbar.")
    rpm     = float(data.get("rpm", data.get("rpm_from", 5000.0)))
    load_nm = float(data.get("load_nm", 5.0))
    ang     = math.radians(float(data.get("rotor_angle_deg", 0.0)))

    _orig_Br, _orig_mu = ema_analysis.Br_NdFeB, ema_analysis.MU_R_MAG
    ema_analysis.Br_NdFeB = mag["Br"]
    ema_analysis.MU_R_MAG = mag["mu_r"]
    try:
        # B_gap (for the dq-current estimate) only needs a coarse grid — keep the
        # expensive high-N factorisation for the single displayed frame.
        em0   = ema_analysis.run_em_analysis(geom, N=min(N, 250), rotor_angle=0.0)
        b_gap = em0["performance"]["B_gap_T"]
        # ``rpm_base=rpm`` hiesse: dieser Punkt liegt per Definition an der
        # Eckdrehzahl, also NIE Feldschwaechung -- ein Vorschaubild bei
        # 20.000 min-1 saehe dann anders aus als derselbe Frame im Lauf.
        # ``rpm_base=None`` laesst ``estimate_dq_currents`` die Eckdrehzahl
        # selbst rechnen (dieselbe Formel, ``ema_analysis.eckdrehzahl``).
        iq, id_ = ema_analysis.estimate_dq_currents(
            geom, rpm, load_nm, b_gap_t=b_gap, rpm_base=None)
        # No sf_ref needed: run_em_analysis now calibrates the magnet and stator
        # fields separately (magnet → analytical B_gap, armature → analytical
        # B_arm), so both are physically scaled here and the magnets stay visible
        # under load. Output a large, sharp bitmap sized to the grid (1000–5000 px).
        out_px = int(min(5000, max(1000, N)))
        # Single high-res frame → run the nonlinear B-H saturation pass so the iron
        # shows physical (saturated, flux-redistributed) |B|, not linear >2 T spikes.
        b_ceiling = float(data.get("field_bmax", 0) or 0)
        png = _field_frame(geom, ang, N=N, iq=iq, id_=id_, rpm=rpm, out_px=out_px,
                           saturate=True, b_ceiling=b_ceiling, magnet_outlines=True)
        return {"png_b64": png, "B_gap_T": round(b_gap, 4),
                "iq": round(iq, 1), "id": round(id_, 1), "rpm": rpm, "N": N,
                "out_px": out_px, "rotor_angle_deg": round(math.degrees(ang), 1)}
    finally:
        ema_analysis.Br_NdFeB = _orig_Br
        ema_analysis.MU_R_MAG = _orig_mu
        ema_analysis.clear_lu_cache()


# ── Matplotlib charts ─────────────────────────────────────────────────────────

def _airgap_chart(em: dict) -> str:
    fig, ax = plt.subplots(figsize=(7, 2.8), facecolor="#111")
    ax.set_facecolor("#1a1a2e")
    th = np.degrees(em["theta"])
    Br = np.asarray(em["Br_gap"], dtype=float)
    Bt = np.asarray(em["Bt_gap"], dtype=float)
    # Br (radial) is the working air-gap flux density — robustly extracted via the
    # tangential derivative of A and calibrated to the analytical peak, so it is the
    # primary curve.  Bt (tangential) is a finite-difference across a gap that is at
    # best a few cells on the Cartesian grid; for some geometries it is only an
    # approximation, so it is shown secondary (dashed) and clipped to the physical
    # envelope |Bt| ≤ peak|Br| so a numerical spike can never spuriously dominate Br
    # (the air-gap tangential field cannot exceed the radial working flux there).
    pk = float(np.max(np.abs(Br))) if Br.size else 1.0
    Bt_disp = np.clip(Bt, -pk, pk)
    ax.plot(th, Br, color="#00d4ff", lw=2.0, label="B_r (radial)")
    ax.plot(th, Bt_disp, color="#ff7043", lw=1.0, ls="--", alpha=0.7,
            label="B_t (tangential, Näherung)")
    ax.axhline(0, color="#555", lw=0.5)
    ax.set_xlabel("Winkel [°]", color="#aaa", fontsize=9)
    ax.set_ylabel("B [T]",      color="#aaa", fontsize=9)
    ax.set_title("Luftspaltflussdichte B_r (offen, Rotorwinkel 0°)", color="white", fontsize=9)
    ax.tick_params(colors="#888", labelsize=8)
    for sp in ax.spines.values(): sp.set_color("#444")
    ax.legend(facecolor="#222", labelcolor="white", fontsize=8, framealpha=0.8)
    fig.tight_layout()
    return _fig_b64(fig)


def _em_sweep_chart(sweep: list) -> str:
    rpms = [s["rpm"]         for s in sweep]
    emfs = [s["emf_rms_V"]   for s in sweep]
    Kts  = [s["Kt_Nm_per_A"] for s in sweep]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9, 3), facecolor="#111")
    for ax in (ax1, ax2):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="#888", labelsize=8)
        for sp in ax.spines.values(): sp.set_color("#444")
        ax.set_xlabel("Drehzahl [U/min]", color="#aaa", fontsize=8)

    ax1.plot(rpms, emfs, color="#00d4ff", lw=2, marker="o", markersize=4)
    ax1.set_title("Strangspannung EMK (1 Wdg/Nut)", color="white", fontsize=9)
    ax1.set_ylabel("U_rms [V]", color="#aaa", fontsize=8)

    ax2.plot(rpms, Kts, color="#4caf50", lw=2, marker="o", markersize=4)
    ax2.set_title("Drehmomentkonstante Kt", color="white", fontsize=9)
    ax2.set_ylabel("Kt [Nm/A_pk]", color="#aaa", fontsize=8)

    fig.tight_layout()
    return _fig_b64(fig)


def _power_chart(env: dict) -> str:
    """Torque + power over speed (peak / continuous) — the capability envelope.

    Both curves share one x-axis with twin y-axes, because the two facts a reader
    wants are "how much torque up to which speed" and "where does the power peak",
    and separating them into two panels breaks the visual link at the base speed.
    """
    rpm  = np.asarray(env["rpm"], float)
    T_pk = np.asarray(env["T_peak_Nm"], float)
    T_co = np.asarray(env["T_cont_Nm"], float)
    P_pk = np.asarray(env["P_peak_kW"], float)
    P_co = np.asarray(env["P_cont_kW"], float)

    fig, ax = plt.subplots(figsize=(9, 3.6), facecolor="#111")
    ax.set_facecolor("#1a1a2e")
    ax.tick_params(colors="#888", labelsize=8)
    for sp in ax.spines.values(): sp.set_color("#444")
    ax.set_xlabel("Drehzahl [U/min]", color="#aaa", fontsize=8)
    ax.set_ylabel("Drehmoment [Nm]", color="#ff9f43", fontsize=8)
    ax.plot(rpm, T_pk, color="#ff9f43", lw=2, label="M Spitze")
    if not np.allclose(T_co, T_pk):
        ax.plot(rpm, T_co, color="#ff9f43", lw=1.4, ls="--", label="M Dauer (Kühlung)")
    ax.tick_params(axis="y", colors="#ff9f43")

    ax2 = ax.twinx()
    ax2.set_facecolor("none")
    ax2.set_ylabel("Leistung [kW]", color="#00d4ff", fontsize=8)
    ax2.tick_params(axis="y", colors="#00d4ff", labelsize=8)
    for sp in ax2.spines.values(): sp.set_color("#444")
    ax2.plot(rpm, P_pk, color="#00d4ff", lw=2, label="P Spitze")
    if not np.allclose(P_co, P_pk):
        ax2.plot(rpm, P_co, color="#00d4ff", lw=1.4, ls="--", label="P Dauer")

    ax2.plot([env["P_max_rpm"]], [env["P_max_kW"]], "o", color="#00d4ff", ms=6)
    ax2.annotate(f"{env['P_max_kW']:.0f} kW @ {env['P_max_rpm']:.0f} 1/min",
                 (env["P_max_rpm"], env["P_max_kW"]), textcoords="offset points",
                 xytext=(6, 8), color="#00d4ff", fontsize=8)
    ax.axvline(env["rpm_base"], color="#666", ls=":", lw=1)
    ax.annotate(f"Eckdrehzahl {env['rpm_base']:.0f}", (env["rpm_base"], 0.06),
                xycoords=("data", "axes fraction"), textcoords="offset points",
                xytext=(4, 0), color="#888", fontsize=7)

    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    leg = ax.legend(h1 + h2, l1 + l2, loc="lower center", ncol=4, fontsize=7,
                    facecolor="#1a1a2e", edgecolor="#444")
    for t in leg.get_texts(): t.set_color("#ccc")
    ax.set_title(f"Drehmoment-/Leistungskennfeld  (Grenzen {env['v_dc_V']:.0f} V, "
                 f"{env['i_max_A']:.0f} A, 1 Wdg/Nut, ungesättigt)",
                 color="white", fontsize=9)
    fig.tight_layout()
    return _fig_b64(fig)


def _drivecycle_chart(cyc: dict, drv: dict, res: dict) -> str:
    """4-panel chart: Verlauf, Betriebspunkte, kumulierte Energie, Verlustaufteilung.

    Die drei rechten/unteren Tafeln gelten fuer beide Lastfallarten unveraendert --
    sie leben von ``rpm`` und ``T``, die es immer gibt. Nur die erste Tafel und die
    Ueberschriften muessen wissen, ob gefahren oder nur gedreht wird: bei einem
    Lastspiel gibt es keine Geschwindigkeit, keinen Weg und kein kWh/100 km, und
    eine Ueberschrift, die trotzdem Kilometer nennt, ist genau der Fehler, den der
    Lastspiel-Zweig abstellt.
    """
    import matplotlib.gridspec as gs
    t        = np.asarray(cyc["t"])
    v        = np.asarray(cyc["v_kmh"])
    rpm      = np.asarray(drv["rpm_motor"])
    T_arr    = np.asarray(drv["T_motor"])
    lastspiel = res.get("art") == "lastspiel"

    fig = plt.figure(figsize=(14, 8), facecolor="#111")
    g = gs.GridSpec(2, 2, figure=fig, hspace=0.32, wspace=0.22)
    ax_v   = fig.add_subplot(g[0, 0])
    ax_map = fig.add_subplot(g[0, 1])
    ax_E   = fig.add_subplot(g[1, 0])
    ax_L   = fig.add_subplot(g[1, 1])
    for ax in (ax_v, ax_map, ax_E, ax_L):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="#aaa", labelsize=8)
        for sp in ax.spines.values(): sp.set_color("#444")

    # 1. Der Verlauf -- Geschwindigkeit beim Fahrzyklus, Welle beim Lastspiel
    if lastspiel:
        ax_v.plot(t, rpm, color="#00d4ff", lw=1.0, label="Drehzahl")
        ax_T = ax_v.twinx()
        ax_T.plot(t, T_arr, color="#ff9f43", lw=1.0, label="Moment")
        ax_T.axhline(0, color="#666", lw=0.5)
        ax_T.set_ylabel("T [Nm]", color="#ff9f43", fontsize=9)
        ax_T.tick_params(colors="#ff9f43", labelsize=8)
        for sp in ax_T.spines.values():
            sp.set_color("#444")
        ax_v.set_xlabel("Zeit [s]", color="#aaa", fontsize=9)
        ax_v.set_ylabel("n [1/min]", color="#00d4ff", fontsize=9)
        ax_v.set_title(f"{cyc['name']}  ·  n_max={res['rpm_max']:.0f} 1/min  ·  "
                       f"T_eff={res['T_rms']:.2f} Nm",
                       color="white", fontsize=10)
    else:
        ax_v.plot(t / 60, v, color="#00d4ff", lw=1.0)
        # Phase markers
        cum = 0
        for ph in cyc.get("phases", []):
            ax_v.axvline(ph["t_end"] / 60, color="#555", lw=0.5, ls=":")
            ax_v.text(((cum + ph["t_end"]) / 2) / 60, v.max() * 0.95,
                      ph["name"], color="#888", fontsize=7, ha="center")
            cum = ph["t_end"]
        ax_v.set_xlabel("Zeit [min]", color="#aaa", fontsize=9)
        ax_v.set_ylabel("v [km/h]",   color="#aaa", fontsize=9)
        ax_v.set_title(f"{cyc['name']}  ·  v_max={res['v_max_kmh']:.0f}  "
                       f"v_⌀={res['v_avg_kmh']:.0f} km/h",
                       color="white", fontsize=10)
    ax_v.grid(color="#333", lw=0.4)

    # 2. Operating-point cloud (rpm × T)
    P_loss = np.asarray(res["op_points"]["P_loss"])
    rpm_sub = np.asarray(res["op_points"]["rpm"])
    T_sub   = np.asarray(res["op_points"]["T"])
    sc = ax_map.scatter(rpm_sub, T_sub, c=P_loss, cmap="plasma",
                        s=6, alpha=0.75,
                        vmin=0, vmax=max(1, float(np.percentile(P_loss, 95))))
    ax_map.axhline(0, color="#666", lw=0.6)
    ax_map.set_xlabel("Drehzahl [U/min]", color="#aaa", fontsize=9)
    ax_map.set_ylabel("Drehmoment [Nm]",  color="#aaa", fontsize=9)
    ax_map.set_title("Betriebspunkte (Farbe = momentane Verluste)",
                     color="white", fontsize=10)
    cb = fig.colorbar(sc, ax=ax_map, pad=0.02, fraction=0.04)
    cb.set_label("P_loss [W]", color="#aaa", fontsize=8)
    cb.ax.tick_params(colors="#aaa", labelsize=7)

    # 3. Cumulative electric energy
    # P_elec = mech + losses (sign aware) — reconstruct quickly
    P_mech = T_arr * (rpm * 2 * math.pi / 60)
    # Recompute loss series at sub-sample resolution
    cum_elec = np.cumsum(np.where(P_mech > 0, P_mech, P_mech * 0.55)) * (t[1] - t[0]) / 3600
    cum_loss = np.linspace(0, res["losses"]["E_total_Wh"], len(t))
    ax_E.fill_between(t/60, 0, cum_elec, color="#00d4ff", alpha=0.5, label="Mech. Energie")
    ax_E.fill_between(t/60, cum_elec, cum_elec + cum_loss, color="#ff6b35",
                       alpha=0.7, label="Verluste")
    ax_E.set_xlabel("Zeit [min]", color="#aaa", fontsize=9)
    ax_E.set_ylabel("kumul. Energie [Wh]", color="#aaa", fontsize=9)
    ax_E.set_title(
        (f"Energie-Aufbau  ·  {res['losses']['E_total_Wh']:.1f} Wh Verlust je Spiel"
         if lastspiel else
         f"Energie-Aufbau  ·  {res['E_per_100km_kWh']:.1f} kWh/100 km"),
        color="white", fontsize=10)
    ax_E.legend(facecolor="#222", labelcolor="white", fontsize=8, framealpha=0.85, loc="upper left")
    ax_E.grid(color="#333", lw=0.4)

    # 4. Loss-budget pie
    L = res["losses"]
    sizes  = [L["E_Cu_Wh"], L["E_Fe_Wh"], L["E_Mag_Wh"], L["E_Bear_Wh"]]
    labels = ["Cu (i²R)", "Eisen", "Magnet Eddy", "Lager/Reibung"]
    colors = ["#ff6b35", "#3498db", "#e74c3c", "#95a5a6"]
    sizes_safe = [max(0.001, s) for s in sizes]
    ax_L.pie(sizes_safe, labels=labels, colors=colors, autopct="%1.0f%%",
              textprops={"color": "white", "fontsize": 9})
    ax_L.set_title(f"Verluste über Zyklus  ·  ⌀ η = {res['eta_drive']*100:.1f} %",
                   color="white", fontsize=10)

    fig.suptitle(
        (f"Lastspiel-Analyse  ·  {res['duration_s']:.0f} s je Spiel  ·  "
         f"T_eff = {res['T_rms']:.2f} Nm von {res['T_rated_Nm']:.2f} Nm Dauermoment  ·  "
         f"E_netto = {res['E_elec_net_Wh']:.0f} Wh"
         if lastspiel else
         f"Fahrzyklus-Analyse  ·  {res['distance_km']:.1f} km  ·  "
         f"E_netto = {res['E_elec_net_Wh']:.0f} Wh  ·  Regen = {res['E_regen_Wh']:.0f} Wh"),
        color="white", fontsize=11, y=0.995)
    return _fig_b64(fig)


def _thermal_chart(therm: dict) -> str:
    """Two-panel chart: steady-state bar + transient heat-up curves."""
    steady = therm["steady"]
    trans  = therm["transient"]
    nodes  = ["Wicklung", "Stator-Fe", "Rotor-Fe", "Magnet", "Welle", "Gehäuse"]
    T_ss   = [steady["T_winding"], steady["T_stator"], steady["T_rotor"],
              steady["T_magnet"],  steady["T_shaft"],  steady["T_housing"]]
    colors = ["#ff6b35", "#3498db", "#9b59b6", "#e74c3c", "#95a5a6", "#1abc9c"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 4.5), facecolor="#111",
                                    gridspec_kw={"width_ratios": [1, 1.6]})
    for ax in (ax1, ax2):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="#aaa", labelsize=8)
        for sp in ax.spines.values(): sp.set_color("#444")

    # Steady-state bar
    bars = ax1.bar(nodes, T_ss, color=colors, edgecolor="#222", lw=0.8)
    ax1.axhline(steady["T_ambient"], color="#666", lw=0.8, ls="--",
                label=f"T_amb = {steady['T_ambient']}°C")
    ax1.axhline(150, color="#f39c12", lw=0.8, ls=":", label="Magnet-Limit 150°C")
    ax1.axhline(180, color="#e74c3c", lw=0.8, ls=":", label="Klasse-H 180°C")
    ax1.set_ylabel("T [°C]", color="#aaa", fontsize=9)
    ax1.set_title(f"Endtemperaturen ({steady['cooling']})",
                  color="white", fontsize=10)
    ax1.legend(facecolor="#222", labelcolor="white", fontsize=7, framealpha=0.85, loc="upper left")
    for b, T in zip(bars, T_ss):
        ax1.text(b.get_x() + b.get_width()/2, T + 5, f"{T:.0f}",
                 ha="center", color="white", fontsize=8)
    ax1.set_ylim(0, max(220, max(T_ss) * 1.15))
    plt.setp(ax1.get_xticklabels(), rotation=35, ha="right")

    # Transient curves
    t_min = np.array(trans["t"]) / 60
    for key, lbl, col in zip(["T_winding","T_stator","T_rotor","T_magnet","T_shaft","T_housing"],
                              nodes, colors):
        ax2.plot(t_min, trans[key], color=col, lw=1.8, label=lbl)
    ax2.axhline(180, color="#e74c3c", lw=0.6, ls=":", alpha=0.6)
    ax2.axhline(150, color="#f39c12", lw=0.6, ls=":", alpha=0.6)
    ax2.set_xlabel("Zeit [min]", color="#aaa", fontsize=9)
    ax2.set_ylabel("T [°C]",    color="#aaa", fontsize=9)
    ax2.set_title("Aufheizverlauf (Stufenlast bis Endwert)",
                  color="white", fontsize=10)
    ax2.legend(facecolor="#222", labelcolor="white", fontsize=7,
               framealpha=0.85, ncol=2, loc="lower right")

    fig.tight_layout()
    return _fig_b64(fig)


def _struct_sweep_chart(sweep_fem: dict | None, sweep_analytical: list, yield_mpa: float) -> str:
    rpms = [s["rpm"]          for s in sweep_analytical]
    sigs = [s["sigma_max_MPa"] for s in sweep_analytical]
    sfs  = [s["safety_factor"] for s in sweep_analytical]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9, 3), facecolor="#111")
    for ax in (ax1, ax2):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="#888", labelsize=8)
        for sp in ax.spines.values(): sp.set_color("#444")
        ax.set_xlabel("Drehzahl [U/min]", color="#aaa", fontsize=8)

    ax1.plot(rpms, sigs, color="#ff7043", lw=2, marker="o", markersize=4, label="Analytisch")
    ax1.axhline(yield_mpa, color="#f44336", lw=1.2, ls="--", label=f"Re = {yield_mpa} MPa")
    if sweep_fem and sweep_fem.get("max_von_mises_MPa"):
        ax1.scatter([sweep_fem["rpm"]], [sweep_fem["max_von_mises_MPa"]],
                    color="#00d4ff", zorder=5, s=60, label="CalculiX FEM")
    ax1.set_title("Vergleichsspannung σ_v,max", color="white", fontsize=9)
    ax1.set_ylabel("σ [MPa]", color="#aaa", fontsize=8)
    ax1.legend(facecolor="#222", labelcolor="white", fontsize=7, framealpha=0.8)

    ax2.plot(rpms, sfs, color="#4caf50", lw=2, marker="o", markersize=4)
    ax2.axhline(2.0, color="#4caf50", lw=1, ls="--", alpha=0.5, label="SF = 2.0")
    ax2.axhline(1.0, color="#f44336", lw=1, ls="--", alpha=0.7, label="SF = 1.0")
    ax2.set_title("Sicherheitsfaktor", color="white", fontsize=9)
    ax2.set_ylabel("SF [-]", color="#aaa", fontsize=8)
    ax2.set_ylim(0, min(max(sfs) * 1.1, 20))
    ax2.legend(facecolor="#222", labelcolor="white", fontsize=7, framealpha=0.8)

    fig.tight_layout()
    return _fig_b64(fig)


def _axial_struktur(geom: dict, b_gap_t: float, rpm: float, lam: dict) -> dict:
    """Was die SCHEIBE traegt — und was daran nicht gerechnet ist.

    Die radiale Struktur-FEM vernetzt den ``"Rotor"``-Solid und laedt ihn mit
    Fliehkraft; die analytische Kennlinie daneben ist die Ringspannung eines
    rotierenden Rings. Beides geht an der Scheibe vorbei, und zwar nicht um
    Prozente: ihre **Hauptlast ist der axiale Anzug** (gemessen 345,8 kPa
    Normalspannung gegen 40 kPa momentbildenden Schub, also 8,6 : 1), und die
    zweite Last zieht die Magnete **IN der Scheibenebene** nach aussen, wo kein
    Blechsteg steht. Darum stand hier bis zum 09.10.2026 nur ein Satz, der auf
    ``cae_cli.py axial`` verwies — ein Weg, den nur die Kommandozeile hat, ist
    fuer den, der vor dem Bildschirm sitzt, nicht vorhanden (dieselbe Regel,
    die dieses Repo fuer die Agentenkoepfe aufstellt).

    Gerechnet wird **nichts Neues**: ``ema_axial.anzug``/``ruecken``/``bandage``
    sind die Quelle, wie ``ema_axial_fdm.felder`` es fuer die Feldstufe ist.
    Diese Funktion stellt sie zusammen und sagt, was fehlt.

    **Eine Drehzahlgrenze faellt dabei bewusst NICHT heraus.** Der Anzug haengt
    gar nicht an der Drehzahl (er kommt aus B_gap), und die Magnethaltung
    braeuchte eine zulaessige Spannung fuer Klebung oder Bandage — fuer beides
    fuehrt dieses Werkzeug keine Werkstofftabelle. Wer eine hat, traegt sie als
    ``axialKlebeZulMpa``/``axialBandageZulMpa`` ein und bekommt ein Urteil;
    ohne sie steht die Kraft da und kein erfundener Querschnitt.
    """
    import ema_axial as _AX

    g = dict(geom or {})
    kleb = float(g.get("axialKlebeZulMpa", 0) or 0.0)
    band = float(g.get("axialBandageZulMpa", 0) or 0.0)
    az = _AX.anzug(g, b_gap_t)
    rk = _AX.ruecken(g, b_gap_t, lam=lam)
    bd = _AX.bandage(g, float(rpm), sigma_zul_mpa=band, klebe_zul_mpa=kleb)

    # Die GEZEICHNETE Rueckenblechdicke gegen die noetige. `axialJochLaeuferMm`
    # ist, was im Reiter ⊙ Axialfluss steht; `t_soll_m` ist, was Fluss und
    # Durchbiegung verlangen. Die beiden auseinanderlaufen zu lassen, ohne es
    # zu sagen, waere eine Zeichnung, die ihre eigene Rechnung nicht kennt.
    t_ist = float(g.get("axialJochLaeuferMm", 0) or 0.0) / 1000.0
    reicht = (t_ist >= rk["t_soll_m"]) if t_ist > 0 else None
    w_ist = None
    if t_ist > 0:
        try:
            w_ist = _AX._platte(rk["nabe_r_m"],
                                _AX.auslegung(g)["r_aussen_m"], t_ist,
                                az["sigma_n_pa"], _AX.auslegung(g)["r_innen_m"],
                                e_pa=rk.get("e_pa", 200e9),
                                nu=rk.get("nu", 0.30))["w_max_m"]
        except ValueError:
            w_ist = None

    ungeprueft = [
        "Die Fliehkraftspannung der Scheibe SELBST (Ringspannung in ihrer "
        "Ebene, Blech gegen Streckgrenze) ist nicht gerechnet — hier steht die "
        "Last der MAGNETE auf ihrer Halterung, nicht die des Blechs auf sich.",
        "Kein Netz, kein Loeser: die Kreisringplatte ist achssymmetrisch "
        "geschlossen geloest (`ema_axial._platte`), kennt also weder Nuten noch "
        "Magnettaschen noch die Nabenverschraubung.",
        "Die Verbindung Scheibe–Nabe ist nicht bemessen; `ruecken` nimmt sie "
        "als starre Einspannung an, und genau dort sitzt der groesste Hebel.",
    ]
    if not kleb:
        ungeprueft.append(
            "Keine zulaessige Klebescherspannung angegeben (`axialKlebeZulMpa`) "
            "— die Scherspannung steht da, ein Urteil daruber nicht.")
    if not band:
        ungeprueft.append(
            "Keine zulaessige Bandagenspannung angegeben "
            "(`axialBandageZulMpa`) — deshalb wird keine Bandagendicke genannt.")

    g_spalt = _AX.auslegung(g)["luftspalt_m"]
    return {"anzug": az, "ruecken": rk, "bandage": bd,
            "t_ist_m": t_ist or None, "t_reicht": reicht, "w_bei_t_ist_m": w_ist,
            "w_anteil_spalt_ist": (w_ist / g_spalt) if w_ist else None,
            "luftspalt_m": g_spalt,
            "rpm": float(rpm), "ungeprueft": ungeprueft,
            "max_safe_rpm": None,
            "max_safe_rpm_grund": (
                "Aus diesen beiden Lasten folgt KEINE Hoechstdrehzahl: der "
                "Anzug haengt an B_gap und nicht an der Drehzahl, und die "
                "Magnethaltung braucht eine zulaessige Spannung, die in keiner "
                "Tabelle dieses Werkzeugs steht.")}


def _axial_struktur_chart(st: dict, geom: dict) -> str:
    """Drei Bilder: Dicke, durchgebogene Scheibe, Magnethaltung ueber n.

    Das mittlere ist das eigentliche: es zeigt die Scheibe im **Schnitt**, wie
    sie sich unter dem Anzug durchbiegt, mit dem Luftspalt als Massstab
    daneben. Eine Durchbiegung in Mikrometern sagt niemandem etwas, solange
    nicht danebensteht, dass der Luftspalt 1 mm ist.
    """
    import ema_axial as _AX

    a = _AX.auslegung(geom)
    rk, az, bd = st["ruecken"], st["anzug"], st["bandage"]
    ro, ri = a["r_aussen_m"], a["r_innen_m"]
    g_m = a["luftspalt_m"]

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(13.5, 3.4), facecolor="#111")
    for ax in (ax1, ax2, ax3):
        ax.set_facecolor("#1a1a2e")
        ax.tick_params(colors="#888", labelsize=8)
        for sp in ax.spines.values():
            sp.set_color("#444")

    # ① Durchbiegung ueber der Blechdicke
    t_max = max(rk["t_soll_m"], st["t_ist_m"] or 0.0) * 1.8 + 1e-3
    ts = np.linspace(max(0.4e-3, rk["t_soll_m"] * 0.25), t_max, 60)
    ws = []
    for t in ts:
        try:
            ws.append(_AX._platte(rk["nabe_r_m"], ro, float(t), az["sigma_n_pa"], ri,
                                  e_pa=rk.get("e_pa", 200e9),
                                  nu=rk.get("nu", 0.30))["w_max_m"] * 1e6)
        except ValueError:
            ws.append(np.nan)
    ax1.plot(ts * 1e3, ws, color="#4fc3f7", lw=2)
    ax1.axhline(rk["w_zul_m"] * 1e6, color="#ff7043", ls="--", lw=1.4,
                label=f"zulaessig {rk['w_zul_m'] * 1e6:.0f} µm "
                      f"(10 % Luftspalt)")
    ax1.axvline(rk["t_magnetisch_m"] * 1e3, color="#9ccc65", ls=":", lw=1.4,
                label=f"magnetisch {rk['t_magnetisch_m'] * 1e3:.1f} mm")
    ax1.axvline(rk["t_steifigkeit_m"] * 1e3, color="#ffb74d", ls=":", lw=1.4,
                label=f"Steifigkeit {rk['t_steifigkeit_m'] * 1e3:.1f} mm")
    if st["t_ist_m"]:
        ax1.axvline(st["t_ist_m"] * 1e3, color="#fff", lw=1.8,
                    label=f"gezeichnet {st['t_ist_m'] * 1e3:.1f} mm")
    ax1.set_yscale("log")
    ax1.set_xlabel("Rueckenblech [mm]", color="#aaa", fontsize=8)
    ax1.set_ylabel("Durchbiegung w_max [µm]", color="#aaa", fontsize=8)
    ax1.set_title(f"Bindend: {rk['bindet']}", color="#ddd", fontsize=9)
    ax1.legend(facecolor="#222", labelcolor="white", fontsize=6.5, framealpha=0.85)

    # ② Die durchgebogene Scheibe im Schnitt, mit dem Luftspalt als Massstab
    t_zeig = st["t_ist_m"] or rk["t_soll_m"]
    try:
        pl = _AX._platte(rk["nabe_r_m"], ro, t_zeig, az["sigma_n_pa"], ri,
                         e_pa=rk.get("e_pa", 200e9), nu=rk.get("nu", 0.30))
        ax2.plot(pl["r"] * 1e3, pl["w"] * 1e6, color="#4fc3f7", lw=2,
                 label=f"w(r) bei {t_zeig * 1e3:.1f} mm")
        ax2.fill_between(pl["r"] * 1e3, 0, pl["w"] * 1e6, color="#4fc3f7", alpha=0.18)
    except ValueError:
        pass
    # Der Luftspalt ist der Massstab — aber als Linie im Bild macht er die
    # Kurve platt, sobald die Scheibe steif ist (gemessen 62 µm gegen 1000).
    # Dann steht er in der Ueberschrift und die Kurve bleibt lesbar; liegt die
    # Durchbiegung in seiner Groessenordnung, wird er gezeichnet, weil DANN
    # das Verhaeltnis die Aussage ist.
    w_zeig = max((st["w_bei_t_ist_m"] or rk["w_bei_t_soll_m"]), rk["w_zul_m"])
    if w_zeig > 0.25 * g_m:
        ax2.axhline(g_m * 1e6, color="#666", lw=1.2,
                    label=f"Luftspalt {g_m * 1e3:.2f} mm")
    else:
        ax2.set_ylim(0, w_zeig * 1e6 * 1.35)
    ax2.axhline(rk["w_zul_m"] * 1e6, color="#ff7043", ls="--", lw=1.4, label="zulaessig")
    ax2.axvline(ri * 1e3, color="#888", ls=":", lw=1)
    ax2.axvline(ro * 1e3, color="#888", ls=":", lw=1)
    ax2.set_xlabel("Radius [mm]  (Einspannung an der Nabe)", color="#aaa", fontsize=8)
    ax2.set_ylabel("Durchbiegung [µm]", color="#aaa", fontsize=8)
    ax2.set_title(f"Anzug {az['sigma_n_pa'] / 1e3:.0f} kPa = "
                  f"{az['kraft_je_spalt_N'] / 1e3:.1f} kN je Spalt · "
                  f"Luftspalt {g_m * 1e6:.0f} µm",
                  color="#ddd", fontsize=9)
    ax2.legend(facecolor="#222", labelcolor="white", fontsize=6.5, framealpha=0.85)

    # ③ Magnethaltung ueber der Drehzahl — die Last waechst mit n^2
    n_max = max(1.0, st["rpm"]) * 1.3
    ns = np.linspace(0.0, n_max, 60)
    tau0 = bd["klebescherspannung_pa"] / 1e6
    taus = tau0 * (ns / st["rpm"]) ** 2 if st["rpm"] > 0 else ns * 0.0
    ax3.plot(ns, taus, color="#ba68c8", lw=2, label="Klebescherspannung")
    ax3.axvline(st["rpm"], color="#fff", lw=1.6,
                label=f"Betrieb {st['rpm']:.0f} 1/min")
    zul = bd.get("klebe_zul_mpa")
    if zul:
        ax3.axhline(zul, color="#ff7043", ls="--", lw=1.4,
                    label=f"zulaessig {zul:.1f} MPa")
    ax3.set_xlabel("Drehzahl [1/min]", color="#aaa", fontsize=8)
    ax3.set_ylabel("Scherspannung [MPa]", color="#aaa", fontsize=8)
    ax3.set_title(f"{bd['kraft_gesamt_N'] / 1e3:.1f} kN in der Scheibenebene"
                  + ("" if zul else "  (kein Werkstoff hinterlegt)"),
                  color="#ddd", fontsize=9)
    ax3.legend(facecolor="#222", labelcolor="white", fontsize=6.5, framealpha=0.85)

    fig.suptitle("⊙ Scheibenfestigkeit — KEINE FEM: Kreisringplatte "
                 "(geschlossen) + Fliehkraft der Magnete in der Scheibenebene",
                 color="#9ab", fontsize=8.5, y=0.995)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    return _fig_b64(fig)


# ── CAD cross-section images ──────────────────────────────────────────────────

def _schnittmasse(geom: dict) -> dict:
    """Abgeleitete Querschnittsmasse — eine Quelle fuer Quer- UND Axialschnitt.

    Beide Bilder rechneten dieselben zwoelf Groessen frueher jedes fuer sich aus. Seit
    ``render_cross_section`` eigenstaendig ist (der Bilddatensatz zeichnet damit ohne
    Beschriftung), waeren es drei Stellen gewesen, die auseinanderlaufen koennen.
    """
    import ema_wicklung
    ng       = ema_wicklung.nutgeometrie(geom)
    R_si     = geom["statorID"] / 2
    n_slots  = int(geom["slots"])
    slot_dep = float(geom["slotDepth"])
    dtheta_s = 2 * math.pi / n_slots
    slot_w   = ng["nut_breite_mm"]
    # Die Zeichnung zeigt jetzt so viele Leiterlagen, wie die Maschine WIRKLICH
    # hat. Vorher standen hier fest zwei -- der Schnitt zeigte bei acht Leitern
    # je Nut also zwei, und niemand konnte am Bild sehen, dass die Wicklung eine
    # andere ist als die gerechnete.
    return {"R_rot": geom["rotorOD"] / 2, "R_shaft": geom["shaftD"] / 2,
            "R_bore": float(geom.get("shaftBoreD", 0)) / 2,   # hollow shaft (0 = solid)
            "R_si": R_si, "R_so": geom["statorOD"] / 2,
            "n_poles": int(geom["p"]) * 2, "n_slots": n_slots,
            "slot_dep": slot_dep, "dtheta_s": dtheta_s, "slot_w": slot_w,
            "ins": ng["isolierung_mm"], "n_layers": ng["n_lagen"],
            "cond_w": ng["leiter_breite_mm"], "layer_h": ng["lage_hoehe_mm"]}


def render_cross_section(geom: dict, ax, *, beschriftung: bool = True) -> None:
    """Den XY-Querschnitt auf eine **vorhandene** Achse zeichnen.

    Herausgeloest aus ``_save_cad_images``, weil der Bilddatensatz
    (``ema_bilddaten``) genau dieses Bild braucht — und zwar ohne Titel, Masszeile
    und Legende: ein Bewertungsbild, das die Hauptmasse danebenschreibt, laesst den
    Betrachter Zahlen ablesen statt Gestalt sehen.

    Zeichnet ausschliesslich — speichert nichts, schliesst keine Figur.
    """
    import math as _m
    import numpy as np
    from matplotlib.patches import Wedge, Circle
    from matplotlib.patches import Polygon as MplPoly, Patch
    from ema_topology import magnet_legs, leg_center

    m = _schnittmasse(geom)
    R_rot, R_shaft, R_bore = m["R_rot"], m["R_shaft"], m["R_bore"]
    R_si, R_so       = m["R_si"], m["R_so"]
    n_poles, n_slots = m["n_poles"], m["n_slots"]
    slot_dep, dtheta_s, slot_w = m["slot_dep"], m["dtheta_s"], m["slot_w"]
    ins, n_layers    = m["ins"], m["n_layers"]
    cond_w, layer_h  = m["cond_w"], m["layer_h"]
    legs, _meta = magnet_legs(geom)                          # single source of truth

    def rot2d(pts, a):
        c, s = _m.cos(a), _m.sin(a)
        return [(x*c - y*s, x*s + y*c) for x, y in pts]

    def annulus(ax_, r_in, r_out, fc, ec='none', lw=0.5, alpha=1.0, n=360):
        th = np.linspace(0, 2*_m.pi, n)
        ox, oy = r_out*np.cos(th), r_out*np.sin(th)
        ix, iy = r_in*np.cos(th[::-1]), r_in*np.sin(th[::-1])
        verts = np.column_stack([np.hstack([ox, ix]), np.hstack([oy, iy])])
        ax_.add_patch(MplPoly(verts, closed=True, fc=fc, ec=ec, lw=lw, alpha=alpha))

    # ── cross-section (XY) ────────────────────────────────────────────────────
    ax.figure.patch.set_facecolor('#0d1117'); ax.set_facecolor('#0d1117')
    ax.set_aspect('equal'); ax.axis('off')
    lim = R_so * 1.15; ax.set_xlim(-lim, lim); ax.set_ylim(-lim, lim)

    import ema_maschinenart as _MAq0
    annulus(ax, R_bore, R_shaft, '#555555', ec='#888888', lw=1.2)
    if R_bore > 0:                                  # hollow shaft bore (air)
        ax.add_patch(Circle((0, 0), R_bore, fc='#0d1117', ec='#888888', lw=0.9))
    # Beim Schenkelpollaeufer wird der Rotorring NICHT als Vollring gezeichnet
    # — dort sitzt zwischen den Polen Luft, und die ist die Bauart.
    if _MAq0.art_code(geom) != "eesm":
        annulus(ax, R_shaft, R_rot, '#2d3748', ec='#4a5568', lw=0.8)
    else:
        annulus(ax, R_shaft, R_shaft + 0.1, '#2d3748', ec='none', lw=0.0)
    # Shaft–core connection profile outline (spline teeth / polygon lobes) so the
    # joint is visible in the 2D section too (plain circle for a press fit).
    _conn = str(geom.get("shaftConnection", "press"))
    if _conn == "spline":
        z = int(geom.get("splineTeeth", 10)); dep = float(geom.get("splineToothDepthMm", 2.0))
        tw = max(1.5, 2 * math.pi * R_shaft / z * 0.5)
        for i in range(z):
            a = 2 * math.pi * i / z
            local = [(R_shaft - 0.5, -tw / 2), (R_shaft + dep, -tw / 2),
                     (R_shaft + dep, tw / 2), (R_shaft - 0.5, tw / 2)]
            tooth = [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))
                     for x, y in local]
            ax.add_patch(MplPoly(tooth, closed=True, fc='#555555', ec='#888888', lw=0.6))
    elif _conn == "polygon":
        lobes = int(geom.get("polygonLobes", 3)); ecc = float(geom.get("polygonEccMm", 2.0))
        th = np.linspace(0, 2 * math.pi, 240)
        rr = R_shaft + ecc * np.cos(lobes * th)
        ax.plot(rr * np.cos(th), rr * np.sin(th), color='#aab', lw=1.0)
    # Balance-disc bolt holes (optional): symmetric circle, count = pole number.
    if bool(geom.get("genBalanceBolts", False)):
        _thr_d = {"M4": 4.0, "M5": 5.0, "M6": 6.0, "M8": 8.0, "M10": 10.0,
                  "M12": 12.0, "M16": 16.0, "M20": 20.0}
        _bnom = _thr_d.get(str(geom.get("balanceBoltThread", "M6")).upper(), 6.0)
        _bhr  = (_bnom + 0.4) / 2.0
        _bcd  = float(geom.get("balanceBoltCircleD", 0) or 0)
        _bpcr = _bcd / 2.0 if _bcd > 0 else R_shaft + (R_rot - R_shaft) * 0.5
        _boff = _m.radians(float(geom.get("balanceBoltOffsetDeg", 0)))
        _nb   = max(2, n_poles)
        for i in range(_nb):
            a = _boff + i * 2 * _m.pi / _nb
            ax.add_patch(Circle((_bpcr * _m.cos(a), _bpcr * _m.sin(a)), _bhr,
                                fc='#0d1117', ec='#9aa', lw=0.7))

    # Flux-barrier radial slots (optional): q-axis between poles, d-axis pole centre.
    if bool(geom.get("genFluxBarrierQ", False)) or bool(geom.get("genFluxBarrierD", False)):
        _fbw  = max(0.5, min(40.0, float(geom.get("fluxBarrierWidth", 3.0))))
        _fbd  = max(1.0, min(120.0, float(geom.get("fluxBarrierDepth", 10.0))))
        _rout = R_rot - 2.0
        _rin  = max(R_shaft + 1.0, _rout - _fbd)
        _fangs = []
        if bool(geom.get("genFluxBarrierD", False)):
            _fangs += [i * 2 * _m.pi / n_poles for i in range(n_poles)]
        if bool(geom.get("genFluxBarrierQ", False)):
            _fangs += [(i + 0.5) * 2 * _m.pi / n_poles for i in range(n_poles)]
        for a in _fangs:
            loc = [(_rin, -_fbw / 2), (_rout, -_fbw / 2), (_rout, _fbw / 2), (_rin, _fbw / 2)]
            poly = [(x * _m.cos(a) - y * _m.sin(a), x * _m.sin(a) + y * _m.cos(a))
                    for x, y in loc]
            ax.add_patch(MplPoly(poly, closed=True, fc='#0d1117', ec='#9aa', lw=0.7))

    # Custom (designer) barriers: thick polylines per pole.
    _cbars = geom.get("customBarriers") or []
    if _cbars:
        for p_i in range(n_poles):
            pa = p_i * 2 * _m.pi / n_poles
            ca, sa = _m.cos(pa), _m.sin(pa)
            for bar in _cbars:
                pts = bar.get("pts") or []
                hw  = max(0.5, float(bar.get("width", 3.0))) / 2.0
                gp  = [(x * ca - y * sa, x * sa + y * ca) for x, y in pts]
                xs_ = [p[0] for p in gp]; ys_ = [p[1] for p in gp]
                ax.plot(xs_, ys_, color='#9aa', lw=1.5, solid_capstyle='round',
                        solid_joinstyle='round')

    _ist_gsm = _MAq0.art_code(geom) == "gsm"
    if _ist_gsm:
        # Die Gleichstrommaschine ist die einzige Bauart hier, deren STAENDER
        # keine Nuten hat: Joch aussen, Schenkelpole nach innen, dazwischen
        # Luft. Ein genuteter Ring darueber waere die Nutung einer Maschine,
        # die es nicht gibt.
        try:
            import ema_gsm as _Gq
            _gq = _Gq.zeichenmasse(geom, float(geom.get("axialLen") or 80.0))
            annulus(ax, _gq["r_joch_innen_mm"], R_so, '#1e3a5f',
                    ec='#2e5f8a', lw=0.8)
            _hbq = _m.degrees((_gq["b_schuh_mm"] / 2.0) / max(R_si, 1e-9))
            _rki, _rji = _gq["r_kern_innen_mm"], _gq["r_joch_innen_mm"]
            for _i in range(int(_gq["poles"])):
                _g = 360.0 * _i / int(_gq["poles"])
                ax.add_patch(Wedge((0, 0), _rki, _g - _hbq, _g + _hbq,
                                   width=_rki - R_si, fc='#254a73',
                                   ec='#4a86c0', lw=0.9))
                _a = _m.radians(_g)
                _bk, _ds = _gq["b_kern_mm"], _gq["d_spule_mm"]
                for _rect, _fc, _ec in (
                        ((_rki, _rji, -_bk / 2, _bk / 2), '#254a73', '#4a86c0'),
                        ((_rki, _rji, _bk / 2, _bk / 2 + _ds), '#b87333', '#e0a060'),
                        ((_rki, _rji, -_bk / 2 - _ds, -_bk / 2), '#b87333', '#e0a060')):
                    _r0, _r1, _y0, _y1 = _rect
                    _loc = [(_r0, _y0), (_r1, _y0), (_r1, _y1), (_r0, _y1)]
                    _pts = [(x * _m.cos(_a) - y * _m.sin(_a),
                             x * _m.sin(_a) + y * _m.cos(_a)) for x, y in _loc]
                    ax.add_patch(MplPoly(_pts, closed=True, fc=_fc, ec=_ec, lw=0.6))
        except Exception:                                    # noqa: BLE001
            annulus(ax, R_si, R_so, '#1e3a5f', ec='#2e5f8a', lw=0.8)
    else:
        annulus(ax, R_si, R_so,  '#1e3a5f', ec='#2e5f8a', lw=0.8)
    ax.add_patch(Circle((0, 0), R_si, fill=False, ec='#333', lw=0.4, ls='--'))

    ph_colors = ['#e67e22', '#27ae60', '#3498db']
    for s in (() if _ist_gsm else range(n_slots)):
        ang = s * dtheta_s
        ha  = _m.atan2(slot_w / 2, R_si)
        ax.add_patch(Wedge((0,0), R_si+slot_dep, _m.degrees(ang-ha), _m.degrees(ang+ha),
                           width=slot_dep, fc='#0d1117', ec='none'))
        hc = _m.atan2(cond_w / 2, R_si)
        c1, c2 = _m.degrees(ang-hc), _m.degrees(ang+hc)
        for layer in range(n_layers):
            r0 = R_si + ins + layer * (layer_h + ins)
            ax.add_patch(Wedge((0,0), r0+layer_h, c1, c2, width=layer_h,
                               fc=ph_colors[s % 3], ec='none', alpha=0.85))

    # Clip magnets to rotor OD — prevents geometry extending into air gap
    _rotor_clip = Circle((0, 0), R_rot, fc='none', ec='none', lw=0)
    ax.add_patch(_rotor_clip)

    # Ohne Magnete keine Magnete. Diese Zeichnung ist die EINE Quelle fuer
    # CAD-Bild, Bilddatensatz und Saettigungsbild -- zeichnete sie einer
    # Asynchronmaschine einen Magnetlaeufer, saehe jeder dieser Wege eine
    # Maschine, die nicht gerechnet wurde.
    import ema_maschinenart as _MAq
    _art_q = _MAq.hole(_MAq.art_code(geom))
    for pole in (range(n_poles) if _art_q.hat_magnete else ()):
        pa = pole * 2 * _m.pi / n_poles
        is_n = (pole % 2 == 0)
        fc = '#c0392b' if is_n else '#2980b9'
        ec = '#ff6b6b' if is_n else '#74b9ff'
        for lg in legs:
            if lg.placement == "surface":
                ca = pa + lg.offset / R_rot
                ha = (lg.length / 2) / R_rot
                # outer band inside the rotor OD: Wedge width goes inward from R_rot
                ax.add_patch(Wedge((0, 0), R_rot,
                                   _m.degrees(ca - ha), _m.degrees(ca + ha),
                                   width=lg.thickness, fc=fc, ec=ec, lw=0.6, alpha=0.95))
                continue
            # Interior: obround pocket (Langloch) = magnet rectangle + 2 air end caps.
            cx_l, cy_l = leg_center(lg)
            c_h, s_h = _m.cos(lg.tilt), _m.sin(lg.tilt)
            hw, hh = lg.length / 2, lg.thickness / 2
            local = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
            rect = rot2d([(c_h*lx - s_h*ly + cx_l, s_h*lx + c_h*ly + cy_l)
                          for lx, ly in local], pa)
            # air end caps (flux barriers) — interior obround pockets only, not the
            # flat surface-mounted Halbach tiles ("surface_flat").
            if lg.placement == "interior":
                (e0x, e0y) = rot2d([(cx_l - hw*c_h, cy_l - hw*s_h)], pa)[0]
                (e1x, e1y) = rot2d([(cx_l + hw*c_h, cy_l + hw*s_h)], pa)[0]
                for (ex, ey) in [(e0x, e0y), (e1x, e1y)]:
                    cap = Circle((ex, ey), hh, fc='#0d1117', ec='#4a5568', lw=0.6)
                    ax.add_patch(cap); cap.set_clip_path(_rotor_clip)
            # magnet rectangle (fills the straight section)
            mp = MplPoly(rect, closed=True, fc=fc, ec=ec, lw=0.8, alpha=0.95)
            ax.add_patch(mp); mp.set_clip_path(_rotor_clip)

    # ── Laeufernuten der Asynchronmaschine ───────────────────────────────────
    # Die Masse kommen aus DENSELBEN Funktionen, aus denen ``ema_freecad``
    # zeichnet (``ema_asm.kaefig`` / ``laeuferwicklung``) -- eine zweite
    # Nutgeometrie waere die Stelle, an der Bild und Koerper auseinanderlaufen.
    _laeufer_leg = []
    if _ist_gsm:
        # Der ANKER traegt die Nuten — die einzige Bauart hier, bei der das so
        # ist. Die Masse kommen aus ema_gsm.ankerwicklung, derselben Funktion,
        # aus der das CAD zeichnet.
        try:
            import ema_gsm as _Gq2
            _aq = _Gq2.ankerwicklung(geom, float(geom.get("axialLen") or 80.0))
            _nq, _bq = int(_aq["n_nut"]), float(_aq["nut_breite_mm"])
            _tq = float(_aq["nut_tiefe_mm"])
            _riq = R_rot - _tq
            for _j in range(_nq):
                _aa = 2 * _m.pi * _j / max(_nq, 1)
                _loc = [(_riq, -_bq / 2), (_riq + _tq, -_bq / 2),
                        (_riq + _tq, _bq / 2), (_riq, _bq / 2)]
                _pts = [(x * _m.cos(_aa) - y * _m.sin(_aa),
                         x * _m.sin(_aa) + y * _m.cos(_aa)) for x, y in _loc]
                _mp = MplPoly(_pts, closed=True, fc='#b87333', ec='#e0a060',
                              lw=0.6, alpha=0.95)
                ax.add_patch(_mp); _mp.set_clip_path(_rotor_clip)
            _laeufer_leg = [Patch(fc='#b87333', ec='#e0a060',
                                  label=f'Ankerwicklung ({_nq} Nuten)')]
        except Exception:                                    # noqa: BLE001
            _laeufer_leg = []

    if _MAq.art_code(geom) == "eesm":
        # Schenkelpole: Joch-Aussenring, Kern, Schuh, zwei Spulenschnitte.
        # Die Masse kommen aus DERSELBEN Funktion wie das CAD.
        try:
            import ema_eesm_cad as _ECq
            _kq = _ECq.koerper(geom, float(geom.get("axialLen") or 80.0))
            _rj, _rk = _kq["r_joch_aussen_mm"], _kq["r_kern_aussen_mm"]
            # Zwischen den Polen ist LUFT — der Vollring darueber waere genau
            # der Reluktanzunterschied, der die Bauart ausmacht, zugemalt.
            # RING, keine Scheibe: die Bohrung ist da, und eine Scheibe
            # uebermalte die Welle, die eine Zeile vorher gezeichnet wurde.
            #
            # Einen JOCHRING gibt es nur noch fuer gespeicherte Masssaetze aus
            # der Zeit davor: der Polkoerper laeuft bis auf die Bohrung durch,
            # die Nabe entsteht dort, wo sich zwei Koerper ueberdecken.
            if _rj > R_shaft + 0.05:
                annulus(ax, R_shaft, _rj, '#2d3748', ec='#4a5568', lw=0.8)
            ax.add_patch(Circle((0, 0), R_rot, fill=False, ec='#4a5568',
                                lw=0.6, ls=':'))
            _hb = _m.degrees((_kq["b_schuh_mm"] / 2.0) / max(R_rot, 1e-9))
            for _i in range(int(_kq["poles"])):
                _g = 360.0 * _i / int(_kq["poles"])
                # Etwas heller als das Joch: die POLFORM ist hier die Aussage,
                # und in einer Farbe verschwindet sie im Rotorblech.
                ax.add_patch(Wedge((0, 0), R_rot, _g - _hb, _g + _hb,
                                   width=R_rot - _rk, fc='#3c4a60',
                                   ec='#6b7c99', lw=0.9))
                _a = _m.radians(_g)
                _ds = _kq["d_spule_mm"]
                # Zwei Breiten: innen (Joch) und aussen (unter dem Schuh). Bei
                # der Rechteckwicklung sind sie gleich und es entsteht genau
                # die bisherige Zeichnung. Beim Kegel folgt die SPULE der
                # Neigung des Kerns -- so steht es in WO2006026200A1, und so
                # baut es auch `ema_freecad`.
                _bi = _kq.get("b_kern_innen_mm", _kq["b_kern_mm"])
                _ba = _kq.get("b_kern_aussen_mm", _kq["b_kern_mm"])
                # Die SPULE endet weiter innen als der Kern: sie sitzt neben
                # ihm, und mit der Kernoberkante als Oberkante laege ihre Ecke
                # ausserhalb des Laeufers (s. ema_eesm_cad.RAND_LUFT_MM).
                _rs = _kq.get("r_spule_aussen_mm", _rk)
                _be = _kq.get("b_kern_spulenende_mm", _ba)
                # Der POLFUSS wird NICHT gezeichnet: er liegt UNTER
                # `r_fuss_mm`, also im Joch (Schwalbenschwanz in einer Nut,
                # `ema_schenkelpol.befestigung`), und Joch und Pol sind
                # dasselbe Eisen. Frueher oeffnete er sich OBERHALB des
                # Jochrings von der Kernbreite auf die halbe Polteilung und
                # stand als Keil im Zwischenpolraum. Der Fall bleibt fuer
                # aeltere Masssaetze stehen, in denen `r_fuss_mm` ueber dem
                # Joch lag.
                _rf = _kq.get("r_fuss_mm", _rj)
                _bf = _kq.get("b_fuss_mm", _bi)
                _rsi = _kq.get("r_spule_innen_mm", _rf)
                _bsi = _kq.get("b_kern_spuleanfang_mm", _bi)
                # Zwei Dicken: bei der ausgefuellten Spule innen duenner.
                _dsi = _kq.get("d_spule_innen_mm", _ds)
                _dsa = _kq.get("d_spule_aussen_mm", _ds)
                _fuss = ((((_rj, -_bf / 2), (_rf, -_bi / 2),
                           (_rf, _bi / 2), (_rj, _bf / 2)),
                          '#3c4a60', '#6b7c99'),) if _rf > _rj + 0.2 else ()
                for _ecken, _fc, _ec in _fuss + (
                        # Kern (Joch -> unter den Schuh)
                        (((_rf, -_bi / 2), (_rk, -_ba / 2),
                          (_rk, _ba / 2), (_rf, _bi / 2)), '#3c4a60', '#6b7c99'),
                        # Spule links und rechts: ein BUENDEL unter dem
                        # Polschuh, kein Film ueber den ganzen Kern.
                        (((_rsi, _bsi / 2), (_rs, _be / 2),
                          (_rs, _be / 2 + _dsa), (_rsi, _bsi / 2 + _dsi)),
                         '#b87333', '#e0a060'),
                        (((_rsi, -_bsi / 2 - _dsi), (_rs, -_be / 2 - _dsa),
                          (_rs, -_be / 2), (_rsi, -_bsi / 2)),
                         '#b87333', '#e0a060')):
                    _pts = [(x * _m.cos(_a) - y * _m.sin(_a),
                             x * _m.sin(_a) + y * _m.cos(_a)) for x, y in _ecken]
                    ax.add_patch(MplPoly(_pts, closed=True, fc=_fc, ec=_ec, lw=0.6))
            _laeufer_leg = [Patch(fc='#b87333', ec='#e0a060',
                                  label=f'Erregerspulen ({_kq["poles"]} Pole)')]
            # Der Daempferkaefig — dieselbe Quelle wie Leinwand und Tor.
            # Gezeichnet nur, wenn er auch PASST: Staebe zu zeigen, die das
            # Tor gerade abgewiesen hat, waere schlimmer als keine.
            try:
                import ema_schenkelpol as _SPq
                _dq = _SPq.daempferkaefig(geom, float(geom.get("axialLen") or 80.0))
            except Exception:                                # noqa: BLE001
                _dq = None
            if _dq and _dq["aktiv"] and _dq["passt"]:
                _rd, _nd = float(_dq["r_ring_mm"]), int(_dq["n_stab_je_pol"])
                _dd = float(_dq["d_stab_mm"])
                _hd = _m.degrees((float(_dq["teilung_mm"]) * (_nd - 1) / 2.0)
                                 / max(_rd, 1e-9))
                _fc = ('#b0b4bb' if "al" in str(_dq["werkstoff"]).lower()
                       else '#b87333')
                for _i in range(int(_kq["poles"])):
                    _g0 = 360.0 * _i / int(_kq["poles"])
                    for _j in range(_nd):
                        _fr = 0.0 if _nd == 1 else (_j / (_nd - 1.0) - 0.5) * 2.0
                        _aa = _m.radians(_g0 + _fr * _hd)
                        ax.add_patch(Circle((_rd * _m.cos(_aa),
                                             _rd * _m.sin(_aa)), _dd / 2.0,
                                            fc=_fc, ec='#e0a060', lw=0.5))
                _laeufer_leg.append(
                    Patch(fc=_fc, ec='#e0a060',
                          label=f'Daempferkaefig ({_dq["n_stab"]} Staebe)'))
        except Exception:                                    # noqa: BLE001
            _laeufer_leg = []

    if _MAq.art_code(geom) == "synrm":
        # Der Reluktanzlaeufer hatte hier gar keinen Zweig: `hat_magnete` ist
        # False, also zeichnete die Magnetschleife nichts, und uebrig blieb
        # eine LEERE Scheibe -- ausgerechnet fuer die Bauart, deren ganzes
        # Moment aus der Laeufergeometrie kommt.
        #
        # Seit dem 20.09.2026 kommen die Barrieren aus `ema_synrm_cad`
        # (Auslegungsregeln samt Quelle) und werden ueber
        # `ema_laeuferbild.teile()`/`umriss()` gezeichnet -- derselben Quelle
        # wie Leinwand und FDM-Raster. Vorher standen hier die gestanzten
        # IPM-Taschen aus `magnet_legs`, nur leer; gemeldet als „in der
        # reluktanzmaschine sind nur die magnete entfernt".
        try:
            import ema_laeuferbild as _LBq
            _lb_s = _LBq.teile(geom, float(geom.get("axialLen") or 80.0))
            for _t_s in (_lb_s.get("teile") or []):
                _mp = MplPoly(_LBq.umriss(_t_s), closed=True, fc='#11131c',
                              ec='#2b3a55', lw=0.6)
                ax.add_patch(_mp); _mp.set_clip_path(_rotor_clip)
            _laeufer_leg = [Patch(fc='#11131c', ec='#2b3a55',
                                  label=str(_lb_s.get("zaehlung")
                                            or "Flussbarrieren"))]
        except Exception:                                    # noqa: BLE001
            _laeufer_leg = []

    if _MAq.art_code(geom) == "asm":
        try:
            import ema_asm as _ASMq
            _Lq = float(geom.get("axialLen") or 80.0)
            if _ASMq.laeufer_art(geom) == "kaefig":
                _kq = _ASMq.kaefig(geom, _Lq)
                _nq, _bq, _tq = int(_kq["n_stab"]), _kq["stabbreite_mm"], _kq["nuttiefe_mm"]
                _riq = R_rot - _ASMq.KAEFIG_STEG_MM - _tq
                _fcq, _ecq, _lblq = '#b0b4bb', '#dfe3e8', f'Kaefigstaebe ({_nq})'
            else:
                _wq = _ASMq.laeuferwicklung(geom, _Lq)
                _nq, _bq, _tq = int(_wq["n_nut"]), _wq["nut_breite_mm"], _wq["nut_tiefe_mm"]
                _riq = float(_wq["r_nut_aussen_mm"]) - _tq
                _fcq, _ecq = '#b87333', '#e0a060'
                _lblq = f'Laeuferwicklung ({_nq} Nuten)'
            for _j in range(_nq):
                _aq = 2 * _m.pi * _j / max(_nq, 1)
                _loc = [(_riq, -_bq / 2), (_riq + _tq, -_bq / 2),
                        (_riq + _tq, _bq / 2), (_riq, _bq / 2)]
                _pq = [(x * _m.cos(_aq) - y * _m.sin(_aq),
                        x * _m.sin(_aq) + y * _m.cos(_aq)) for x, y in _loc]
                _mp = MplPoly(_pq, closed=True, fc=_fcq, ec=_ecq, lw=0.6, alpha=0.95)
                ax.add_patch(_mp); _mp.set_clip_path(_rotor_clip)
            _laeufer_leg = [Patch(fc=_fcq, ec=_ecq, label=_lblq)]
        except Exception:                                    # noqa: BLE001
            # Zeichnen darf nie der Grund sein, warum ein Lauf scheitert. Bleibt
            # die Nut aus, fehlt sie sichtbar -- besser als ein Abbruch.
            _laeufer_leg = []

    if beschriftung:
        _titel = _art_q.label.split("—")[0].strip() if _art_q else "IPM-Motor"
        if _MAq.art_code(geom) == "asm":
            import ema_asm as _ASMt
            _titel += (" (Kaefiglaeufer)" if _ASMt.laeufer_art(geom) == "kaefig"
                       else " (Schleifringlaeufer)")
        ax.text(0, lim*0.95, f"{_titel} — Querschnitt (XY)",
                color='white', fontsize=11, ha='center', va='top', fontweight='bold')
        ax.text(0, -lim*0.96,
                f"D_a={geom['statorOD']:.0f} mm  |  D_i={geom['statorID']:.0f} mm  |  "
                f"D_r={geom['rotorOD']:.0f} mm  |  d_w={geom['shaftD']:.0f} mm  |  "
                f"2p={n_poles}  |  Q={n_slots}",
                color='#888', fontsize=8, ha='center', va='top')
        _mag_leg = ([Patch(fc='#c0392b', ec='#ff6b6b', label='Magnet N'),
                     Patch(fc='#2980b9', ec='#74b9ff', label='Magnet S')]
                    if _art_q.hat_magnete else _laeufer_leg)
        ax.legend(handles=[
            Patch(fc='#555',    ec='#888',    label='Welle'),
            Patch(fc='#2d3748', ec='#4a5568', label='Rotorblech'),
            *_mag_leg,
            Patch(fc='#1e3a5f', ec='#2e5f8a', label='Statorblech'),
            *([] if _ist_gsm else
              [Patch(fc='#e67e22', label='Phase A'),
               Patch(fc='#27ae60', label='Phase B'),
               Patch(fc='#3498db', label='Phase C')]),
        ], loc='upper right', bbox_to_anchor=(1.0, 0.94),
           facecolor='#1a1a2e', labelcolor='white',
           fontsize=7.5, framealpha=0.9, ncol=2)


def _axial_bgap_chart(axfeld: dict, geom: dict) -> str:
    """``B_gap(r)`` der Scheibe als base64-PNG — gezeichnet in ``ema_axial_fdm``.

    **Hier stand bis zum 11.10.2026 eine ZWEITE Fassung dieser Zeichnung**, und
    sie hat nie ein Bild geliefert: sie las ``axfeld["r_schnitte_m"]``, waehrend
    ``ema_axial_fdm.felder`` den Radiusvektor unter ``radien_m`` zurueckgibt.
    Der Schluessel fehlte also immer, die Funktion gab ``None`` zurueck, und
    ``charts/airgap.png`` wurde beim Axiallauf nie geschrieben — im
    Ergebnis-Reiter blieb der Luftspalt-Untertab leer. Gemeldet als „auch wenn
    ich einen ganzen Durchlauf berechnen will, bekomme ich keine Darstellung wie
    bei einer PSM. gar nichts."

    Zwei Fassungen derselben Kurve sind die Ursache, nicht der Tippfehler;
    deshalb gibt es jetzt nur noch eine (`ema_axial_fdm.bgap_figur`), und die
    **wirft**, statt leer zurueckzukommen.
    """
    import ema_axial_fdm as _AF
    fig = _AF.bgap_figur(axfeld, geom)
    return _fig_b64(fig)


def _save_cad_images(geom: dict, axial: float, out_root: str) -> dict:
    """Render motor cross-section + side view to <out_root>/cad_images/*.png."""
    out_dir = os.path.join(out_root, "cad_images")
    os.makedirs(out_dir, exist_ok=True)

    m = _schnittmasse(geom)
    R_rot, R_shaft, R_bore = m["R_rot"], m["R_shaft"], m["R_bore"]
    R_si, R_so = m["R_si"], m["R_so"]
    ins, n_layers, layer_h = m["ins"], m["n_layers"], m["layer_h"]

    fig, ax = plt.subplots(figsize=(10, 10))
    render_cross_section(geom, ax)
    cross_path = os.path.join(out_dir, "motor_cross_section.png")
    fig.savefig(cross_path, dpi=130, bbox_inches='tight', facecolor='#0d1117')
    plt.close(fig)

    # ── side view (XZ axial cut) ───────────────────────────────────────────────
    fig2, ax2 = plt.subplots(figsize=(13, 5))
    fig2.patch.set_facecolor('#0d1117'); ax2.set_facecolor('#0d1117')
    ax2.set_aspect('equal'); ax2.axis('off')

    end_turn = 18.0; half_ax = axial / 2; total_ax = half_ax + end_turn

    def add_rect(xr, x0, x1, y0, y1, fc, ec='none', lw=0.5, alpha=1.0):
        from matplotlib.patches import Rectangle
        xr.add_patch(Rectangle((min(x0,x1), min(y0,y1)), abs(x1-x0), abs(y1-y0),
                                fc=fc, ec=ec, lw=lw, alpha=alpha))

    add_rect(ax2, -total_ax*1.1, total_ax*1.1, -R_shaft, R_shaft, '#555', ec='#888', lw=0.8)
    if R_bore > 0:                                  # hollow-shaft bore (air channel)
        add_rect(ax2, -total_ax*1.1, total_ax*1.1, -R_bore, R_bore, '#0d1117', ec='#888', lw=0.6)
    for sy in [1, -1]:
        add_rect(ax2, -half_ax, half_ax, sy*R_shaft, sy*R_rot, '#2d3748', ec='#4a5568', lw=0.8)
        add_rect(ax2, -half_ax, half_ax, sy*R_rot, sy*R_si, '#0d1117')
        add_rect(ax2, -half_ax, half_ax, sy*R_si, sy*R_so, '#1e3a5f', ec='#2e5f8a', lw=0.8)
        for layer in range(n_layers):
            r0 = R_si + ins + layer*(layer_h+ins); r1 = r0 + layer_h
            for sign in [+1, -1]:
                add_rect(ax2, -total_ax, -half_ax, sign*r0, sign*r1, '#b87333', ec='#d4a84b', lw=0.5, alpha=0.8)
                add_rect(ax2, half_ax, total_ax,   sign*r0, sign*r1, '#b87333', ec='#d4a84b', lw=0.5, alpha=0.8)

    ax2.axhline(0, color='#444', lw=0.5, ls='--')
    ax2.annotate('', xy=(half_ax, R_so+8), xytext=(-half_ax, R_so+8),
                 arrowprops=dict(arrowstyle='<->', color='#aaa', lw=0.8))
    ax2.text(0, R_so+12, f"Blechpaket  l = {axial:.0f} mm",
             color='#aaa', fontsize=8, ha='center', va='bottom')
    ax2.annotate('', xy=(total_ax*1.12+8, R_so), xytext=(total_ax*1.12+8, 0),
                 arrowprops=dict(arrowstyle='<->', color='#aaa', lw=0.8))
    ax2.text(total_ax*1.12+14, R_so/2, f"D_a/2\n{R_so:.0f} mm",
             color='#aaa', fontsize=7.5, ha='left', va='center')
    ax2.text(0, -R_so*1.15,
             f"IPM-Motor — Axialschnitt  |  Blechpaket {axial:.0f} mm  |  Wicklungsüberhang ~{end_turn:.0f} mm",
             color='#888', fontsize=8, ha='center', va='top')
    ax2.set_xlim(-total_ax*1.35, total_ax*1.45); ax2.set_ylim(-R_so*1.3, R_so*1.35)

    side_path = os.path.join(out_dir, "motor_side_view.png")
    fig2.savefig(side_path, dpi=130, bbox_inches='tight', facecolor='#0d1117')
    plt.close(fig2)

    return {"cross_section": "cad_images/motor_cross_section.png",
            "side_view":     "cad_images/motor_side_view.png"}


# ── Analytical structural sweep ────────────────────────────────────────────────

def _struct_sweep(geom: dict, mat: dict, rpms: list | None = None) -> list:
    """Lamé rotating annular disc + stress concentration at magnet pockets."""
    R   = geom["rotorOD"] / 2 / 1000
    r   = geom["shaftD"]  / 2 / 1000
    rho = mat["density"]
    nu  = mat["nu"]
    Sy  = mat["yield_mpa"]
    Kt  = 1.5   # conservative factor at pocket bridges

    out = []
    for rpm in (rpms or RPM_SWEEP):
        omega = rpm * 2 * math.pi / 60
        # Exact rotating-annulus solution (Lamé) in the CONSERVATIVE plane-strain
        # state — single source of truth ema_rotorcheck._bore_hoop_mpa (verified
        # <0.2 % against independent FEM).  Old /8 + (3+nu)R²+(1+nu)r² form
        # under-estimated by ~2x — fixed.
        sig_bore = _bore_hoop_mpa(r, R, rho, omega, nu / (1.0 - nu))
        sigma    = sig_bore * Kt
        sf       = Sy / sigma if sigma > 1e-3 else 9999
        out.append({"rpm": rpm,
                    "sigma_max_MPa": round(sigma, 2),
                    "safety_factor": round(sf, 2)})
    return out


# ── Shaft–laminated-core connection (analytical, no FEM) ───────────────────────

_SHAFT_E = 210e9; _SHAFT_NU = 0.30; _SHAFT_RHO = 7850.0   # steel shaft defaults
_FIT_MU  = 0.15                                            # friction steel/laminate (press)


def connection_assessment(geom: dict, mat: dict, rpm_max: float,
                          axial: float, cooling: str) -> dict:
    """Assess the rotor-core↔shaft connection analytically (no FEM).

    press   : thick-cylinder shrink fit (Lamé) → joint pressure, transmittable
              torque, and the loosening speed where centrifugal bore expansion
              cancels the interference (p→0).
    spline  : flank pressure / torque capacity (DIN-5480-style, load share φ=0.75).
    polygon : P3G surface pressure / capacity (DIN-32711 form factor).
    Torque reference is the cooling-based rated torque (ema_thermal.rated_torque).
    """
    conn = str(geom.get("shaftConnection", "press"))
    d    = max(geom["shaftD"] / 1000.0, 1e-3)                       # shaft/bore dia [m]
    rf   = d / 2.0
    L    = max(axial / 1000.0, 1e-3)                               # engagement length [m]
    ra   = max(geom["rotorOD"] / 2.0 / 1000.0, rf * 1.2)          # hub outer radius [m]
    ri   = max(float(geom.get("shaftBoreD", 0)) / 2.0 / 1000.0, 0.0)  # shaft inner (hollow)
    Eh   = float(mat["E"]) * 1e6; nuh = float(mat["nu"]); rho_h = float(mat["density"])
    Es, nus, rho_s = _SHAFT_E, _SHAFT_NU, _SHAFT_RHO
    yld  = float(mat.get("yield_mpa", 300)) * 1e6
    T_rated = ema_thermal.rated_torque(geom, axial, cooling)
    res = {"type": conn, "T_rated_Nm": round(T_rated, 1)}

    if conn == "spline":
        z  = int(geom.get("splineTeeth", 10))
        h  = float(geom.get("splineToothDepthMm", 2.0)) / 1000.0
        phi = 0.75                                                 # tooth load share
        p_zul = 0.9 * yld
        T_cap = p_zul * z * h * L * (d / 2.0) * phi
        p_act = (2.0 * T_rated / (z * h * L * d * phi)) if (z * h * L * d * phi) > 0 else 0.0
        util  = p_act / p_zul if p_zul > 0 else 0.0
        res.update({"teeth": z, "p_MPa": round(p_act / 1e6, 1),
                    "p_allow_MPa": round(p_zul / 1e6, 0),
                    "T_capacity_Nm": round(T_cap, 1), "utilization": round(util, 2),
                    "ok": bool(util <= 1.0), "note": "Keilwelle – Flankenpressung"})
    elif conn == "polygon":
        e  = float(geom.get("polygonEccMm", 2.0)) / 1000.0
        p_zul = 0.9 * yld
        gfac  = 0.75 * math.pi * d * e + 0.05 * d ** 2             # DIN 32711 form factor
        T_cap = p_zul * L * gfac
        p_act = (T_rated / (L * gfac)) if (L * gfac) > 0 else 0.0
        util  = p_act / p_zul if p_zul > 0 else 0.0
        res.update({"lobes": int(geom.get("polygonLobes", 3)), "p_MPa": round(p_act / 1e6, 1),
                    "p_allow_MPa": round(p_zul / 1e6, 0),
                    "T_capacity_Nm": round(T_cap, 1), "utilization": round(util, 2),
                    "ok": bool(util <= 1.0), "note": "Polygonprofil P3G – Flächenpressung"})
    else:  # press / shrink fit
        delta = float(geom.get("pressInterferenceUm", 40)) * 1e-6  # diametral interference [m]
        Ch = ((ra ** 2 + rf ** 2) / (ra ** 2 - rf ** 2) + nuh) / Eh
        Cs = (((rf ** 2 + ri ** 2) / (rf ** 2 - ri ** 2) - nus) / Es
              if (rf ** 2 - ri ** 2) > 1e-12 else (1 - nus) / Es)
        p0   = delta / (d * (Ch + Cs)) if (Ch + Cs) > 0 else 0.0   # static joint pressure [Pa]
        T_fit = _FIT_MU * p0 * math.pi * d * L * (d / 2.0)         # transmittable torque [Nm]
        # centrifugal loosening: net bore-vs-shaft radial growth per ω² (rotating disc)
        kh = rf / Eh * (rho_h / 4.0) * ((1 - nuh) * rf ** 2 + (3 + nuh) * ra ** 2)
        ks = rf / Es * (rho_s / 4.0) * ((1 - nus) * rf ** 2)
        k  = max(kh - ks, 1e-30)
        w_loose = math.sqrt((delta / 2.0) / k)
        loosening_rpm = w_loose * 60.0 / (2.0 * math.pi)
        util = T_rated / T_fit if T_fit > 1e-9 else 9.99
        res.update({"interference_um": round(delta * 1e6, 0), "p_MPa": round(p0 / 1e6, 1),
                    "T_capacity_Nm": round(T_fit, 1), "utilization": round(util, 2),
                    "loosening_rpm": round(loosening_rpm),
                    "ok": bool(T_fit >= T_rated and loosening_rpm >= rpm_max),
                    "note": "Querpressverband – Schrumpfsitz"})
    return res


def _connection_chart(res: dict, rpm_max: float) -> str:
    fig, ax = plt.subplots(figsize=(7, 3.0), facecolor="#111")
    ax.set_facecolor("#1a1a2e")
    if res.get("type") == "press" and res.get("loosening_rpm"):
        p0 = res["p_MPa"]; loose = float(res["loosening_rpm"])
        rpm = np.linspace(0, max(rpm_max, loose) * 1.1, 200)
        p   = np.clip(p0 * (1 - (rpm / max(loose, 1)) ** 2), 0, None)
        ax.plot(rpm, p, color="#00d4ff", lw=2, label="Fugendruck p(n)")
        ax.axvline(loose, color="#ff5252", ls="--", lw=1.4, label=f"Lösedrehzahl {loose:,.0f}".replace(",", "."))
        ax.axvline(rpm_max, color="#ffd54f", ls=":", lw=1.4, label=f"max. Drehzahl {rpm_max:,.0f}".replace(",", "."))
        ax.set_xlabel("Drehzahl [U/min]", color="#aaa"); ax.set_ylabel("Fugendruck [MPa]", color="#aaa")
    else:
        T_r = res.get("T_rated_Nm", 0); T_c = res.get("T_capacity_Nm", 0)
        bars = ax.bar(["Nennmoment", "Kapazität"], [T_r, T_c], color=["#ffd54f", "#00d4ff"])
        ax.bar_label(bars, fmt="%.0f", color="#ddd")
        ax.set_ylabel("Drehmoment [Nm]", color="#aaa")
    ax.set_title(res.get("note", "Wellenverbindung"), color="#ddd", fontsize=10)
    ax.tick_params(colors="#888");
    for sp in ax.spines.values(): sp.set_color("#444")
    leg = ax.legend(fontsize=7, facecolor="#1a1a2e", edgecolor="#444", labelcolor="#ccc") if res.get("type") == "press" else None
    fig.tight_layout()
    return _fig_b64(fig)


# ── Geometry-only preview (no EM/FEM/thermal) ───────────────────────────────────

def build_cad_preview(data: dict, state: dict, project_dir: str) -> dict:
    """Build ONLY the FreeCAD geometry (full motor assembly) + STEP + 2D CAD images,
    skipping all numerical analysis. Used by the "CAD-Geometrie ansehen" button so the
    user can inspect / open the model (incl. the per-component build toggles) before
    committing to the full pipeline. Writes ``motor.FCStd`` + ``motor.step`` into
    ``project_dir`` so the existing ``/open_freecad`` and ``/download_step`` routes work.
    """
    os.makedirs(os.path.join(project_dir, "cad_images"), exist_ok=True)
    # **Die Scheibe zuerst vervollstaendigen, dann die Tore.** Die Reihenfolge
    # ist nicht beliebig: die Tore unten lesen `geom`, und ohne `axialAktivOD`
    # stirbt der erste axiale Zugriff mit einem Traceback statt einer Auskunft.
    # Die Maske hat keine axialen Felder -- gezeichnet wird im Reiter
    # ⊙ Axialfluss --, also kommt `fluxPath="axial"` regelmaessig nackt an
    # (gemeldet am 09.10.2026). Ergaenzt wird MIT Auskunft; still zu fuellen
    # waere der Fehler, gegen den `ema_fluss` gebaut ist.
    import ema_fluss as _FLV
    if _FLV.flussweg(data.get("geom") or {}) == "axial":
        data["geom"], _erg_ax = _FLV.axial_ergaenzen(data["geom"])
        _log_axial_ergaenzt(state, data, _erg_ax, 4, _FLV.ERGAENZT_SATZ)
    geom  = data["geom"]
    axial = float(data.get("axial_len", 80.0))

    # Auch die reine Vorschau sichert die Eingaben: 47 der 224 Projekte ohne
    # `meta.json` heissen `*_cad_vorschau` -- sie konnten nie eine haben, weil
    # dieser Weg den Speicherblock von `run_pipeline` gar nicht erreicht.
    eingaben_sichern(project_dir, data, state)

    _gate_maschinenart(data, state, "cad")
    _gate_grenzen(data, state)
    _gate_rotor_layout(data, state)
    _gate_rotor_stress(data, state)
    # **Welches Modell gebaut wird, ist jetzt waehlbar** (`cad_modell`, Auswahl
    # in der Fussleiste, 07.10.2026). Vorher gab es genau einen Weg -- den
    # Vollmotor -- waehrend `ema_freecad.build_em_rotor_script` fertig dalag und
    # **keinen einzigen Aufrufer** hatte: wieder der Fall „vorhanden und
    # unerreichbar", den dieses Repo regelmaessig findet. Die Vorgabe bleibt der
    # Vollmotor, also aendert sich fuer jeden bestehenden Aufruf nichts.
    _modell = str(data.get("cad_modell") or "vollmotor").lower()
    fcstd = os.path.join(project_dir, "motor.FCStd")
    # **Die Scheibe hat ihren eigenen Erzeuger** (07.10.2026). Sie hier durch
    # `build_full_motor_script` zu schicken ergaebe keine Fehlermeldung, sondern
    # einen Zylinder mit Nuten im Mantel unter dem Namen „Axialfluss" -- genau
    # die stille Ersatzrechnung, gegen die `ema_fluss` gebaut ist. Welcher
    # Erzeuger gilt, sagt `ema_fluss.cad_weg` und nicht der Aufrufer.
    import ema_fluss as _FLC
    if _FLC.cad_weg(geom) == "scheibe":
        import ema_axial_cad as _AC
        _pr = _AC.pruefen(geom, axial)
        for _b in _pr["befunde"]:
            _log(state, f"   ! {_b}", 8)
        if not _pr["ok"]:
            raise RuntimeError("Scheibe nicht zeichenbar — " +
                               " | ".join(_pr["befunde"]))
        _t = _pr["teile"]
        if _pr["nutbreite"].get("hinweis"):
            _log(state, "   ⚠ " + _pr["nutbreite"]["hinweis"], 8)
        _log(state, f"⊙ Erzeuge die SCHEIBE in FreeCAD: {len(_t['teile'])} Teile "
                    f"({_t['n_magnet']} Magnete, {_t['slots']} Zaehne + Spulen, "
                    f"Zahnform {_t['zahnform']}), Bauhoehe "
                    f"{_t['hoehe_mm']:.1f} mm…", 10)
        code = _AC.baue_skript(geom, axial, fcstd)
        res = run_freecad_script(code, timeout=900)
        if not res.get("cad_success"):
            raise RuntimeError("Geometrie fehlgeschlagen: "
                               + (res.get("stderr", "")[:300]))
        out = {"volume_mm3": round(res.get("volume", 0), 0),
               "n_faces": len(res.get("faces", [])),
               "step": bool(res.get("step_path")
                            and os.path.exists(res.get("step_path", ""))),
               "fcstd": os.path.basename(fcstd), "modell": "scheibe",
               "axial": _AC.messung_aus_stdout(res.get("stdout") or ""),
               "ungeprueft": _pr["ungeprueft"]}
        _log(state, f"✓ Scheibe: {out['n_faces']} Flaechen, "
                    f"{out['volume_mm3']:.0f} mm³"
                    + (" · STEP exportiert" if out["step"] else ""), 70)
        _ax = out["axial"]
        if _ax.get("ueberlapp") is not None:
            _log(state, ("   ✓ " + str(_ax["ueberlapp_text"])) if not
                 _ax["ueberlapp"] else ("   ⚠ " + str(_ax["ueberlapp_text"])), 72)
        for _u in _pr["ungeprueft"]:
            _log(state, f"   ℹ {_u}", 74)
        # Das 2-D-Schnittbild zeichnet einen Zylinderquerschnitt -- fuer eine
        # Scheibe die falsche Ebene. Lieber keines als ein irrefuehrendes.
        out["cad_images"] = {}
        _log(state, "   ℹ Kein 2-D-Schnittbild: `render_cross_section` zeichnet "
                    "einen Querschnitt senkrecht zur Drehachse, und darin ist "
                    "eine Scheibe ein Ring ohne Merkmal. Die Zeichenansichten "
                    "liegen im Reiter ⊙ Axialfluss.", 76)
        return out
    if _modell == "laeufer":
        _log(state, "⚙ Erzeuge NUR den Laeufer in FreeCAD "
                    "(ema_freecad.build_em_rotor_script)…", 10)
        from ema_freecad import build_em_rotor_script
        code = build_em_rotor_script(geom, axial, fcstd)
    else:
        if _modell not in ("vollmotor", ""):
            _log(state, f"⚠ CAD-Modell '{_modell}' ist hier nicht gebaut — es "
                        f"wird der Vollmotor erzeugt.", 10)
        _log(state, "⚙ Erzeuge Motorgeometrie in FreeCAD…", 10)
        code = build_full_motor_script(geom, axial, fcstd)
    out_modell = _modell if _modell in ("laeufer",) else "vollmotor"
    res   = run_freecad_script(code, timeout=300)
    if not res.get("cad_success"):
        raise RuntimeError("Geometrie fehlgeschlagen: " + (res.get("stderr", "")[:300]))

    vol_mm3 = res.get("volume", 0)
    step_ok = bool(res.get("step_path") and os.path.exists(res.get("step_path", "")))
    out = {
        "volume_mm3": round(vol_mm3, 0),
        "n_faces":    len(res.get("faces", [])),
        "step":       step_ok,
        "fcstd":      os.path.basename(fcstd),
        "modell":     out_modell,
    }
    _log(state, f"✓ Geometrie: {out['n_faces']} Flächen, {vol_mm3:.0f} mm³"
                + (" · STEP exportiert" if step_ok else ""), 70)

    try:
        out["cad_images"] = _save_cad_images(geom, axial, project_dir)
        _log(state, "✓ CAD-Schnittbilder erzeugt", 95)
    except Exception as _e:
        out["cad_images"] = {}
        _log(state, f"⚠ CAD-Bilder fehlgeschlagen: {_e}", 95)
    _log(state, "✓ CAD-Vorschau fertig — Modell kann in FreeCAD geöffnet werden", 100)
    return out


# ── Main pipeline ─────────────────────────────────────────────────────────────

_THERMAL_TIME_S = 1800  # 30 min — long enough for housing to approach steady

# Bindender Struktur-Sicherheitsbeiwert (Tier-2-Gate). EINE Quelle: der Wert steht
# an zwei weit auseinanderliegenden Stellen im Lauf (FEM-Auswertung und
# Drehzahl-Derating) und wanderte als Literal auch in gespeicherte results.json —
# eine getrennt gepflegte Kopie wäre still auseinandergelaufen.
SF_TARGET = 1.3


def _struktur_eigener_satz(geom: dict, mat: dict, rpm: float, proj: str,
                           solver: str, mesh_mm: float, state: dict,
                           magnet_code: str | None = None) -> dict:
    """Rotor-Festigkeit ueber ``ema_deck`` statt ueber FreeCAD — mit bis zu DREI Loesern.

    Gibt einen Ergebnisblock in DERSELBEN Form zurueck wie der FreeCAD-Pfad, damit das
    Tier-2-Tor darunter unveraendert weiterlaeuft:
    ``max_von_mises_MPa`` (Rohmaximum) und ``notch_peak_MPa`` (P99, der kerbtolerante
    Wert, auf den das Tor stellt).

    Der Polsektor bleibt CalculiX vorbehalten — Z88 kennt weder zyklische Symmetrie
    noch schiefe Symmetrieebenen, und Code Aster bekommt die ``*EQUATION``-Paarung
    hier nicht geschrieben. Sobald ein zweiter Loeser mitlaeuft, wird deshalb der
    volle Rotor vernetzt, und dann rechnen alle bitgleich dasselbe Netz.

    ``solver``: ``ccx`` · ``z88`` · ``aster`` · ``beide`` (ccx+z88) · ``alle``.

    **Die Magnetfliehkraft laeuft mit** (``ema_deck.magnet_knotenlasten``), und
    zwar in ALLEN gewaehlten Loesern. Nur in einem von ihnen waere schlimmer als
    in keinem: der Loeservergleich stellt dieselben Kennzahlen nebeneinander und
    nennt die Differenz eine Loeserabweichung -- aus 0,01 % wuerden zweistellige
    Prozente, und die Aussage „zwei korrekte Direktloeser muessen auf einem Netz
    auf Rundungsniveau uebereinstimmen" waere zerstoert.
    """
    import ema_deck as _deck
    import ema_magnetlast as _ml

    gewuenscht = {"ccx": ("ccx",), "z88": ("z88",), "aster": ("aster",),
                  "beide": ("ccx", "z88"),
                  "alle": ("ccx", "z88", "aster")}.get(solver, ("ccx",))

    sektor = (gewuenscht == ("ccx",))
    netz = _deck.baue(geom, mesh_mm=mesh_mm, ordnung=1, sektoren=1 if sektor else 0)
    _log(state, f"   Netz: {netz.n_knoten:,} Knoten / {netz.n_elemente:,} Tet4, "
                f"{'ein Polsektor' if sektor else 'voller Rotor'}", 79)

    arbeit = os.path.join(proj, "eigener_satz")
    os.makedirs(arbeit, exist_ok=True)
    aus: dict = {"solver_status": "OK", "rechensatz": "eigen", "rpm": rpm,
                 "netz_knoten": netz.n_knoten, "netz_elemente": netz.n_elemente,
                 "netz_sektor": bool(sektor), "struct_mesh_mm": mesh_mm}

    # ── Magnetfliehkraft auf die Taschenwaende ────────────────────────────────
    maglast, magbericht, magwaende = {}, [], []
    try:
        maglast, magbericht, magwaende = _deck.magnet_knotenlasten(
            netz, geom, rpm, magnet_code=magnet_code)
    except Exception as _mle:                            # noqa: BLE001
        _log(state, f"   ⚠ Magnetlast nicht aufgetragen ({_mle}) — die FEM "
                    f"rechnet dann NUR die Fliehkraft des Blechs", 79)
    if magwaende:
        _ms = _ml.summe(magwaende,
                        poles=max(2, int(geom.get("p", 3)) * 2))
        _fehlt = _ml.fehlende_waende(magbericht)
        aus["magnetlast"] = {
            **_ms, "n_lastknoten": len(maglast),
            "n_waende_ohne_knoten": len(_fehlt),
            "nur_pol_0": bool(sektor),
            "grenzen": _ml.grenzen(),
        }
        _log(state, f"   Magnetfliehkraft: {_ms['n_magnete']} Magnete "
                    f"({_ms['magnet_kg']:.3f} kg), {_ms['kraft_je_pol_kN']:.1f} kN "
                    f"je Pol auf {len(maglast)} Knoten von {_ms['n_waende']} "
                    f"Taschenwaenden" + (" (Polsektor: nur Pol 0)" if sektor else ""), 79)
        if _fehlt:
            _log(state, f"   ⚠ {len(_fehlt)} Taschenwaende haben KEINEN Netzknoten "
                        f"getroffen — diese Last fehlt im Modell", 79)

    # Reihenfolge ist die Rangfolge: der erste, der Zahlen liefert, fuehrt.
    k: dict = {}

    if "ccx" in gewuenscht:
        pfad = _deck.schreibe_inp(netz, mat, rpm, os.path.join(arbeit, "rotor.inp"),
                                  zusatzlasten=maglast)
        r = _deck.loese_ccx(pfad)
        if r["solver_status"] != "OK":
            return {"solver_status": "FAILED", "rechensatz": "eigen", "rpm": rpm,
                    "log": str(r.get("meldung", ""))[:1500]}
        k["calculix"] = _deck.kennzahlen(netz, _deck.lies_dat_spannungen(r["dat"]),
                                         mat["yield_mpa"])

    if "z88" in gewuenscht:
        import ema_z88 as _z88
        ok, warum = _z88.verfuegbar()
        if not ok:
            _log(state, f"⚠ Z88 nicht einsatzbereit ({warum}) — uebersprungen", 79)
        else:
            zp = os.path.join(arbeit, "z88")
            _z88.schreibe_satz(netz, mat, rpm, zp, zusatzlasten=maglast)
            rz = _z88.loese(zp, netz=netz)
            if rz["solver_status"] == "OK":
                kz = _z88.kennzahlen_aus_lauf(netz, zp, mat["yield_mpa"])
                kz["solver"] = rz["solver"]
                k["z88"] = kz
            else:
                _log(state, f"⚠ Z88 ohne Ergebnis: {rz.get('meldung', '')}", 79)

    if "aster" in gewuenscht:
        import ema_aster as _aster
        ok, warum = _aster.verfuegbar()
        if not ok:
            _log(state, f"⚠ Code Aster nicht einsatzbereit ({warum}) — uebersprungen", 79)
        else:
            ra = _aster.loese(netz, mat, rpm,
                              ordner=os.path.join(arbeit, "aster"),
                              zusatzlasten=maglast)
            if ra["solver_status"] == "OK":
                k["code_aster"] = _aster.kennzahlen_aus_lauf(netz, ra,
                                                             mat["yield_mpa"])
            else:
                _log(state, f"⚠ Code Aster ohne Ergebnis: "
                            f"{str(ra.get('meldung', ''))[:200]}", 79)

    if not k:
        return {"solver_status": "FAILED", "rechensatz": "eigen", "rpm": rpm,
                "log": "kein Loeser hat Spannungen geliefert"}

    name, fuehrend = next(iter(k.items()))
    aus.update({"max_von_mises_MPa": fuehrend["stress_peak_MPa"],
                "notch_peak_MPa": fuehrend["stress_p99_MPa"],
                "mean_von_mises_MPa": fuehrend["stress_mean_MPa"],
                "bore_hoop_median_MPa": fuehrend.get("bore_hoop_median_MPa"),
                "node_count": netz.n_knoten,
                "solver_verwendet": {"calculix": "CalculiX", "z88": "Z88",
                                     "code_aster": "Code Aster"}[name]})
    if fuehrend.get("max_displacement_um") is not None:
        aus["max_displacement_um"] = fuehrend["max_displacement_um"]
        aus["max_displacement_mm"] = fuehrend.get("max_displacement_mm")

    if len(k) > 1:
        vergleich = dict(k)
        schlimmste = 0.0
        for schl in ("stress_peak_MPa", "stress_p99_MPa", "bore_hoop_median_MPa"):
            a = fuehrend.get(schl)
            if not a:
                continue
            for andere, kk in k.items():
                if andere == name:
                    continue
                b = kk.get(schl)
                if not b:
                    continue
                abw = round(100 * abs(a - b) / abs(a), 3)
                vergleich[f"abweichung_{andere}_{schl}_pct"] = abw
                schlimmste = max(schlimmste, abw)
        vergleich["hinweis"] = ("Gleiches Netz, gleiche Last, unabhaengige Loeser. "
                                "Das prueft Loeser und Rechensatz — NICHT das Netz und "
                                "nicht das Modell.")
        aus["loeservergleich"] = vergleich
        _log(state, f"✓ {len(k)} Loeser auf demselben Netz ({', '.join(k)}): "
                    f"hoechste Abweichung {schlimmste:.3f} %", 87)
    return aus


def _struktur_kontakt(geom: dict, mat: dict, mag: dict, rpm: float, proj: str,
                      mesh_mm: float, axial_mm: float, state: dict,
                      eben: bool = False) -> dict:
    """Mehrkoerper-Rotor ueber ``ema_kontakt`` -- Eisen UND Magnete.

    Gibt denselben Ergebnisblock zurueck wie die anderen Rechensaetze
    (``max_von_mises_MPa`` + ``notch_peak_MPa``), damit das Tier-2-Tor darunter
    unveraendert weiterlaeuft -- und zusaetzlich einen ``magnet``-Block, den
    vorher kein Weg liefern konnte: was im MAGNETEN los ist.

    Die Magnetlast aus ``ema_magnetlast`` wird hier ausdruecklich **nicht**
    aufgetragen. Die Magnete sind Koerper mit eigener Dichte; ``*DLOAD CENTRIF``
    wirkt auf sie wie auf das Blech. Beides zugleich waere die doppelte Last --
    und zwar eine, die man dem Ergebnis nicht ansieht.
    """
    import time

    import ema_deck as _deck
    import ema_kontakt as _kt

    t0 = time.time()
    if eben:
        # EBENE Scheibe. Der Lastfall ist planar, und der raeumliche Lauf
        # haelt ohnehin beide Stirnflaechen in z -- das IST der ebene
        # Verzerrungszustand. Gemessen kostet er 12 s statt 286 s und erlaubt
        # dafuer ein Anlagennetz, das die Spitze wirklich aufloest. Das
        # Grundnetz wird dabei auf die Haelfte genommen: in einer Scheibe ist
        # das bezahlbar, und `struct_mesh_mm` ist auf den raeumlichen Lauf
        # geeicht.
        netz = _kt.baue_eben(geom, axial_mm, mesh_mm=max(1.0, mesh_mm / 2.0))
    else:
        netz = _kt.baue(geom, axial_mm, mesh_mm=mesh_mm)
    kenn_anlage = _kt.anlage_kennzahlen(geom, axial_mm)
    _log(state, f"   Netz: {netz.n_knoten:,} Knoten / {netz.n_elemente:,} "
                f"{'Dreiecke' if eben else 'Tet4'}, "
                f"{netz.n_magnete} Magnetkoerper, {len(netz.kontakte)} "
                f"Kontaktpaare ueber {kenn_anlage['n_anlagen']} Anlageflaechen "
                f"({_t_s(time.time() - t0)})".replace(",", "."), 79)
    _log(state, f"   Anlagen tragen {kenn_anlage['anteil_an_der_wand_pct']:.1f} % "
                f"der Taschenwand" +
         (f"; der Endanschlag nimmt {kenn_anlage['endanschlag_anteil_luftkappe_pct']:.0f} % "
          f"der Luftkappe ein — das Feldmodell weiss davon NICHTS"
          if kenn_anlage.get("endanschlag") else
          "; ohne Endanschlag haelt den Magneten in Laengsrichtung nur Reibung"), 79)

    arbeit = os.path.join(proj, "mehrkoerper")
    os.makedirs(arbeit, exist_ok=True)
    pfad = _kt.schreibe_inp(netz, mat, mag, rpm,
                            os.path.join(arbeit, "kontakt.inp"),
                            reibung=_kt.anlage_vorgaben(geom)["reibung"],
                            mesh_mm=netz.netz_grund_mm or mesh_mm)
    t1 = time.time()
    r = _deck.loese_ccx(pfad, timeout=5400)
    if r["solver_status"] != "OK":
        return {"solver_status": "FAILED", "rechensatz": "kontakt", "rpm": rpm,
                "modell": ("eben" if eben else "raeumlich"),
                "log": str(r.get("meldung", ""))[:1500],
                "anlagen": kenn_anlage, "grenzen": _kt.grenzen(netz.dim)}
    k = _kt.kennzahlen(netz, _deck.lies_dat_spannungen(r["dat"]), mat, mag)
    _log(state, f"   geloest in {_t_s(time.time() - t1)} "
                f"(verschmiert braeuchte Sekunden — der Kontakt ist der Preis "
                f"fuer die oertliche Lastuebertragung)", 87)
    aus = {"solver_status": "OK", "rechensatz": "kontakt", "rpm": rpm,
           # Der Pfad bleibt im Ergebnis: Stufe 5b braucht die KNOTEN-Ergebnisse
           # aus der .frd (die .dat traegt Elementspannungen). Er liegt im
           # Projekt und nicht in einem transienten Arbeitsordner.
           "frd_datei": r.get("frd", ""),
           "netz_knoten": netz.n_knoten, "netz_elemente": netz.n_elemente,
           "n_magnetkoerper": netz.n_magnete,
           "n_kontaktpaare": len(netz.kontakte),
           "struct_mesh_mm": netz.netz_grund_mm or mesh_mm,
           # WELCHE Dimension gerechnet wurde. Ohne das liest sich eine ebene
           # Zahl wie eine raeumliche, und die beiden unterscheiden sich am
           # Blech-P99 gemessen um Faktor 1,7 -- nicht weil eine falsch ist,
           # sondern weil die ebene Scheibe die Spitze wirklich aufloest.
           "modell": ("eben" if eben else "raeumlich"),
           "ebener_zustand": (netz.ebener_zustand or None),
           "elementgrad": netz.ordnung,
           "max_von_mises_MPa": k["stress_peak_MPa"],
           "notch_peak_MPa": k["stress_p99_MPa"],
           "mean_von_mises_MPa": k["stress_mean_MPa"],
           "node_count": netz.n_knoten,
           "solver_verwendet": "CalculiX (Kontakt)",
           "anlagen": kenn_anlage,
           # WELCHE dieser Zahlen belastbar ist -- gemessen an einer
           # Konvergenzreihe ueber das Anlagennetz. `stress_peak_MPa` ist es
           # ausdruecklich NICHT (Singularitaet an der Anlagenkante).
           "konvergenz": _kt.konvergenz(netz.dim),
           # Warum die rpm²-Skalierung der Kette auch hier gelten DARF -- die
           # Frage stellt sich bei einem Kontaktproblem, und die Antwort ist
           # gemessen und nicht angenommen.
           "linearitaet": {
               "gilt": True,
               "grund": ("Die Anlagen liegen spaltfrei an, und die Fliehkraft "
                         "kann sie nur zudruecken -- der Kontaktzustand aendert "
                         "sich nicht, und ein immer geschlossener Kontakt ist "
                         "eine lineare Kopplung."),
               "gemessen": ("4,0001 / 3,9998 / 4,0000 / 4,0077 (Eisen Spitze / "
                            "P99 / Mittel / Magnet-Hauptzug) bei verdoppelter "
                            "Drehzahl, Abweichung 0,19 %"),
               "nachpruefen": "test_kontakt.py --echt"},
           "grenzen": _kt.grenzen(netz.dim)}
    # Das Schnittbild gehoert hierher und nicht in Stufe 5b: dort gibt es kein
    # `.frd` mit Knotenkoordinaten (der Kontaktlauf schreibt seine Spannungen
    # elementweise in die `.dat`), und das Netz samt Koerperzuordnung liegt nur
    # an dieser Stelle vor.
    try:
        import ema_struktbild as _sb
        _sg = _deck.lies_dat_spannungen(r["dat"])
        _vm = {e: _deck.von_mises(*v) for e, v in _sg.items()
               if netz.ist_eisen.get(e, True)}
        _zg = {e: _kt._hauptzug(v) for e, v in _sg.items()
               if not netz.ist_eisen.get(e, True)}
        _b64, _kb = _sb.feldbild_mehrkoerper(
            netz.knoten, netz.elemente, netz.ist_eisen, geom, _vm, _zg,
            yield_mpa=float(mat["yield_mpa"]),
            zug_grenze=float(mag.get("zug_mpa", 0.0)),
            titel=(f"Mehrkoerper: Blech + Magnete  |  {rpm:,.0f} U/min  |  "
                   f"Kontakt an {kenn_anlage['n_anlagen']} Anlageflaechen"
                   ).replace(",", "."))
        if _b64:
            _save_png_b64(_b64, os.path.join(proj, "charts", "mehrkoerper.png"))
            aus["bild"] = "mehrkoerper.png"
            aus["bild_kennzahlen"] = _kb
            _log(state, f"✓ Mehrkoerper-Schnitt: {_kb['n_polygone_eisen']} Blech- "
                        f"und {_kb['n_polygone_magnet']} Magnetflaechen", 88)
    except Exception as _be:                             # noqa: BLE001
        _log(state, f"   (Mehrkoerperbild uebersprungen: {_be})", 88)

    if k.get("magnet"):
        aus["magnet"] = dict(k["magnet"])
        m = aus["magnet"]
        # Der MAGNETKOERPER ist im raeumlichen Lauf kaum aufgeloest: das
        # Verfeinerungsfeld sitzt auf den Anlagen, und die liegen auf der
        # Eisenseite -- bei 6 mm Netz traegt ein 6 mm dicker Magnet etwa zwei
        # Elemente. Gemessen steigt `hauptzug_p99_MPa` von 7,18 auf 11,01 MPa
        # (+53 %), wenn nur das Magnetnetz auf 3 mm geht, waehrend sich das
        # Eisen um 0,07 % bewegt; der ebene Lauf belegt ~16,4 MPa auf drei
        # unabhaengigen Wegen. Die Zahl hier ist also zu OPTIMISTISCH, und das
        # muss an ihr stehen -- sonst liest sie sich wie ein Messwert.
        if netz.dim != 2 and netz.netz_magnet_mm >= netz.netz_grund_mm:
            m["aufloesung"] = (
                f"Magnetnetz {netz.netz_magnet_mm:.1f} mm = Grundnetz: der "
                f"Magnetkoerper ist kaum aufgeloest, und diese Zahl ist "
                f"deshalb zu OPTIMISTISCH (gemessen +53 % bei halbem "
                f"Magnetnetz, der ebene Lauf belegt ~16,4 MPa auf drei "
                f"Wegen). Fuer eine Aussage ueber den Magneten den ebenen "
                f"Lauf nehmen (struct_solver='kontakt_eben') oder "
                f"mesh_magnet_mm setzen.")
            _log(state, f"   ⚠ Magnetnetz = Grundnetz ({netz.netz_grund_mm:.1f} mm) "
                        f"— die Magnetspannung ist damit zu optimistisch; fuer "
                        f"den Magneten taugt der EBENE Lauf "
                        f"(struct_solver='kontakt_eben')", 87)
        _log(state, f"   Magnet ({m['werkstoff']}): groesste Hauptzugspannung "
                    f"{m['hauptzug_max_MPa']:.1f} MPa (P99 {m['hauptzug_p99_MPa']:.1f}) "
                    f"gegen {m['zug_grenze_MPa']:.0f} MPa Zugfestigkeit "
                    f"→ SF {m['sf_zug_p99']} — gesinterte Magnete sind sproede, "
                    f"massgebend ist der ZUG und nicht die Vergleichsspannung", 87)
    return aus


def _t_s(sek: float) -> str:
    return f"{sek:.0f} s" if sek < 90 else f"{sek / 60.0:.1f} min"


def _saettigung_summary(geom, axial_mm, perf, st_mat, rpm, last, rpm_base):
    """Saettigung am Auslegungspunkt -- als Summary-Felder.

    Weich: faellt sie aus, fehlen die Felder, und "fehlt" ist unterscheidbar von
    "geprueft und in Ordnung". Ein Nebenwert darf einen Pipelinelauf nicht
    kosten.
    """
    try:
        import ema_analysis
        import ema_saettigung
        b_gap = float(perf.get("B_gap_T") or 0.0)
        if b_gap <= 0:
            return {}
        iq = id_ = 0.0
        if float(rpm or 0) > 0 and float(last or 0) > 0:
            iq, id_ = ema_analysis.estimate_dq_currents(
                geom, float(rpm), float(last), b_gap_t=b_gap,
                rpm_base=float(rpm_base or rpm))
        e = ema_saettigung.bewerten(geom, float(axial_mm), b_gap, iq, id_, st_mat)
        return {"B_zahn_T": e["B_zahn_T"], "B_joch_T": e["B_joch_T"],
                "B_eisen_T": e["wert_T"], "saettigung_pct":
                round(e["ausnutzung"] * 100.0, 1),
                "saettigung_engstelle": e["engstelle"],
                "B_gap_last_T": e["B_gap_T"]}
    except Exception:                                            # noqa: BLE001
        return {}


def _log_axial_ergaenzt(state, data, erg, pct: int, satz: str) -> None:
    """Die ergaenzten axialen Masse ins Protokoll -- vollstaendig, aber kompakt.

    Vollstaendig, weil eine Vorgabe, die man nicht liest, eine fremde Maschine
    unter eigenem Namen ist. Kompakt, weil es bis zu 21 Schluessel sind: ein
    nackter Payload (``/cad_preview`` per Hand, die Warteschlange) fuellt alle,
    und 21 Protokollzeilen verdecken den Lauf, um den es geht. Ab fuenf
    Fundstuecken stehen sie deshalb in EINER Zeile.
    """
    zeilen = (data.get("axial_ergaenzt") or []) or (erg or [])
    if not zeilen:
        return
    if len(zeilen) <= 4:
        for z in zeilen:
            _log(state, f"   \u2299 ergaenzt: {z}", pct)
    else:
        _log(state, f"   \u2299 {len(zeilen)} axiale Masse ergaenzt: "
                    + " \u00b7 ".join(zeilen), pct)
    _log(state, "   \u2139 " + satz, pct)


def run_pipeline(data: dict, state: dict, frames: list,
                  workspace: str, project_dir: str | None = None,
                  stages: set | None = None):
    """Run the full analysis pipeline, or — when ``stages`` is given — only a SUBSET
    of stages on an existing project (selective "nachrechnen" of forgotten calcs).

    ``stages`` is a set drawn from {"geometry", "field", "structural", "thermal",
    "drivecycle"}. When it is ``None`` every stage runs (original behaviour). In
    partial mode the existing ``results.json`` is loaded first and only the selected
    (slow/optional) stages are recomputed and merged back; the cheap foundational
    stages (EM static field + speed sweep, structural sweep, shaft connection,
    advanced EM, material/summary) always run because everything downstream needs the
    EM operating point and they cost <1 s. Geometry (FreeCAD) is never rebuilt in
    partial mode — the existing ``motor.FCStd`` is reused.
    """
    # When no project_dir is given, fall back to workspace (legacy behaviour)
    proj = project_dir or workspace
    os.makedirs(proj, exist_ok=True)
    for sub in ("cad_images", "charts", "frames"):
        os.makedirs(os.path.join(proj, sub), exist_ok=True)

    partial = stages is not None
    # **Beim Axialfluss wird der Stufensatz VERENGT**, statt den Lauf
    # abzuweisen (s. `_gate_maschinenart`). `stages is None` heisst "alles", und
    # genau das ist der Fall aus dem Browser -- ohne diese Zeile liefe die
    # Scheibe entweder in das alte Tor oder, schlimmer, durch CAD und
    # Struktur-FEM. Der Satz wird AUSGESCHRIEBEN (nicht `None` gelassen), damit
    # `partial` unten weiter bedeutet "der Mensch hat eine Auswahl getroffen".
    import ema_fluss as _FLS
    _axial_lauf = _FLS.flussweg((data or {}).get("geom") or {}) == "axial"
    if _axial_lauf:
        _tr, _ = _FLS.stufen_aufteilen((data or {}).get("geom") or {},
                                       stages if stages is not None
                                       else _ALLE_STUFEN)
        stages = set(_tr)
        # **Was die Maske nicht hat, wird hier ergaenzt UND benannt.** Die
        # `axial*`-Masse werden im Reiter ⊙ Axialfluss gezeichnet; ② Geometrie
        # hat kein einziges Feld dafuer. `buildPayload` schickte deshalb
        # `fluxPath="axial"` ohne eine axiale Zahl, und der Lauf starb am
        # ersten Zugriff (`'axialAktivOD' fehlt`, 09.10.2026). Der Server
        # fuellt das schon beim Annehmen (`_axial_ergaenzen`); hier steht es
        # noch einmal, weil die Warteschlange und `cae_cli.py` denselben
        # Pipelineeinstieg mit einem rohen Payload benutzen -- und weil ein
        # zweiter Aufruf nichts ergaenzt, wenn der erste es schon tat.
        data["geom"], _erg_ax = _FLS.axial_ergaenzen(data["geom"])
        _log_axial_ergaenzt(state, data, _erg_ax, 1, _FLS.ERGAENZT_SATZ)

    def _do(name: str) -> bool:
        return (stages is None) or (name in stages)

    # Rotor-Tore VOR allem anderen — sie kosten Millisekunden und sparen im
    # Fehlerfall den 40-s-FreeCAD-Lauf. ``state`` wird durchgereicht, damit die
    # Diagnosezeile im Fortschrittsprotokoll steht und der Nutzer nicht nur einen
    # nackten Traceback sieht. Im Teil-Nachrechnen wird nur gewarnt, nicht
    # abgewiesen: die Geometrie liegt dort fertig auf der Platte und wird gar nicht
    # neu gebaut — ein hartes Tor würde ein ladbares Altprojekt unrechenbar machen.
    # **Die Eingaben zuerst auf die Platte, dann die Tore.** Ein Tor, das
    # reisst, ist genau der Fall, in dem der Mensch seine Maße behalten will --
    # und bis zum 17.10.2026 war es der Fall, in dem er sie verlor (s.
    # `eingaben_sichern`). Im TEIL-Nachrechnen nicht: dort liegt der Payload
    # per Definition schon da (`results.json` wurde geladen), und ihn vor einem
    # moeglichen Fehlschlag durch den gerade halb eingestellten zu ersetzen
    # waere eine Verschlechterung.
    if not partial:
        eingaben_sichern(proj, data, state)

    _gate_maschinenart(data, state, "lauf", stufen=stages)
    _gate_grenzen(data, state, fatal=not partial)
    _gate_rotor_layout(data, state, fatal=not partial)
    _gate_rotor_stress(data, state, fatal=not partial)

    # Projektakte: Lauf startet → Status laufend (billig, kein base64). Soft.
    try:
        import ema_projekt
        ema_projekt.update(proj, status="rechnet")
    except Exception:
        pass

    geom        = data["geom"]
    rotor_key   = data.get("rotor_lam",  data.get("material", "m270_35a"))
    stator_key  = data.get("stator_lam", rotor_key)
    hp_key      = data.get("hairpin_mat","cu_etp")
    mag_key     = data.get("magnet",     "ndfeb_n35")
    axial       = float(data.get("axial_len",    80.0))
    n_frames    = int(data.get("n_frames",        36))
    fdm_res     = int(data.get("fdm_resolution", 150))
    frame_res   = int(data.get("frame_resolution", 120))
    field_bmax  = float(data.get("field_bmax", 0) or 0)   # 0 = auto |B| colour scale
    load_nm     = float(data.get("load_nm",        5.0))
    rpm_from    = float(data.get("rpm_from",    5000.0))
    rpm_to      = float(data.get("rpm_to",     20000.0))
    rpm_step    = float(data.get("rpm_step",    1000.0))
    # Explicit fixed speed points (e.g. the ranged KI designer: 1000/5000/15000/20000);
    # falls back to the from/to/step sweep when not given. Endpoints set rpm_from/rpm_to
    # so the FEM worst case, deformation tags and thermal design point stay consistent.
    rpm_list    = data.get("rpm_list")
    if isinstance(rpm_list, (list, tuple)) and len(rpm_list) >= 2:
        sweep_rpms = sorted({int(round(float(r))) for r in rpm_list if float(r) > 0})
        rpm_from, rpm_to = float(sweep_rpms[0]), float(sweep_rpms[-1])
    else:
        sweep_rpms = _rpm_sweep_from_range(rpm_from, rpm_to, rpm_step)
    rpm_fem     = rpm_to   # FEM solved at maximum speed (worst case); other speeds scaled

    # Structural-analysis settings (mirrors the magnetic-analysis controls)
    struct_mesh_mm = float(data.get("struct_mesh_mm", 3.0))    # Gmsh char. length [mm]; smaller = finer
    # Welcher Rechensatz und welcher Loeser die Struktur-Stufe rechnet.
    #   "freecad" – der gewachsene Weg (FreeCAD baut das Netz, CalculiX loest). Vorgabe,
    #               und der EINZIGE, der die Verformungsbilder und das Rampenvideo
    #               speist (die brauchen Knotenkoordinaten aus der .frd).
    #   "ccx"     – eigener Rechensatz (ema_deck), Polsektor, CalculiX. Sekunden statt
    #               Minuten, aber ohne Verformungsbilder (5b faellt auf die
    #               analytische Naeherung zurueck — der Pfad existiert schon).
    #   "z88"     – eigener Rechensatz, voller Rotor, Z88Aurora.
    #   "beide"   – eigener Rechensatz, voller Rotor, BEIDE Loeser und die
    #               Gegenueberstellung in results["structural_fem"]["loeservergleich"].
    struct_solver  = str(data.get("struct_solver", "freecad")).lower()
    # Die Liste steht in ``ema_text2ema.STRUKTUR_LOESER`` -- derselben Quelle,
    # aus der ``/param_schema`` und damit ``cae_cli --set`` sie lesen. Zwei
    # Listen waeren die Stelle, an der ein Wert gesetzt und stillschweigend
    # verworfen wird.
    from ema_text2ema import STRUKTUR_LOESER as _LOESER
    if struct_solver not in _LOESER:
        struct_solver = "freecad"
    struct_video   = bool(data.get("struct_video",   True))    # render deformation ramp video
    struct_frames  = int(data.get("struct_frames",   30))      # video frame count
    struct_img_px  = int(min(5000, max(800, data.get("struct_img_px", 3000))))  # single-image px

    # Thermal inputs
    cooling     = str(data.get("cooling",         "water"))
    T_ambient   = float(data.get("T_ambient",     25.0))
    rpm_thermal = float(data.get("rpm_thermal",   rpm_to))     # design point for steady-state

    # Drive-cycle inputs (optional)
    cycle_kind   = str(data.get("cycle",          "wltp3"))    # "wltp3" | "stadtland" | "vollast" | "anhaenger" | "csv" | "lastspiel" | "off"
    cycle_csv    = data.get("cycle_csv",          "")
    vehicle_in   = data.get("vehicle",            {}) or {}

    mat    = LAMINATES.get(rotor_key,  LAMINATES["m270_35a"])
    st_mat = LAMINATES.get(stator_key, LAMINATES["m270_35a"])
    hp_mat = HAIRPIN_MATS.get(hp_key,  HAIRPIN_MATS["cu_etp"])
    mag    = MAGNETS.get(mag_key,      MAGNETS["ndfeb_n35"])

    # Override magnet properties in ema_analysis module
    _orig_Br  = ema_analysis.Br_NdFeB
    _orig_mu  = ema_analysis.MU_R_MAG
    ema_analysis.Br_NdFeB = mag["Br"]
    ema_analysis.MU_R_MAG = mag["mu_r"]

    results = {}
    try:
        # motor.FCStd path — always defined (reused by structural FEM + manual);
        # only (re)built when the geometry stage actually runs.
        fcstd = os.path.join(proj, "motor.FCStd")
        if partial:
            # Selective re-run: start from the saved results, recompute only the
            # chosen stages, and merge back. Unselected stages keep their output.
            try:
                with open(os.path.join(proj, "results.json")) as _rf:
                    results = json.load(_rf)
            except Exception as _re:
                _log(state, f"⚠ results.json nicht ladbar ({_re}) — starte leer", 4)
            _log(state, "↻ Teil-Neuberechnung: " + ", ".join(sorted(stages))
                        + " (übrige Ergebnisse bleiben erhalten)", 4)

        # ── 1. FreeCAD geometry (full motor assembly) ─────────────────────────
        # Importierte Geometrie (STEP-Import) NIE neu bauen: motor.FCStd existiert
        # bereits (mit benanntem "Rotor"-Solid) — der else-Zweig nutzt sie für die
        # Struktur-FEM, während die EM-Analyse auf den erkannten customLegs rechnet.
        imported = bool(data.get("imported")) and os.path.exists(fcstd)
        if _do("geometry") and not imported and _FLS.cad_weg(geom) == "scheibe":
            # **Die Scheibe hat ihren eigenen Erzeuger** -- derselbe Knopf, der
            # richtige Erzeuger, dieselbe Regel wie bei Feld und 3-D. Welcher
            # gilt, sagt `ema_fluss.cad_weg` und nicht der Aufrufer; sie hier
            # durch `build_full_motor_script` zu schicken ergaebe einen Zylinder
            # mit Nuten im Mantel unter dem Namen „Axialfluss".
            if True:
                import ema_axial_cad as _ACP
                _prc = _ACP.pruefen(geom, axial)
                for _b in _prc["befunde"]:
                    _log(state, f"   ! {_b}", 4)
                if _prc["nutbreite"].get("hinweis"):
                    _log(state, "   ⚠ " + _prc["nutbreite"]["hinweis"], 4)
                if not _prc["ok"]:
                    _log(state, "⊙ Scheibe NICHT gezeichnet — s. Befunde oben. "
                                "Der Lauf rechnet ohne CAD weiter.", 4)
                    results["geometry"] = {"ok": False,
                                           "grund": _prc["befunde"]}
                else:
                    _tc = _prc["teile"]
                    _log(state, f"⊙ Erzeuge die SCHEIBE in FreeCAD: "
                                f"{len(_tc['teile'])} Teile ({_tc['n_magnet']} "
                                f"Magnete, {_tc['slots']} Zaehne + Spulen, "
                                f"Zahnform {_tc['zahnform']})…", 4)
                    _resc = run_freecad_script(
                        _ACP.baue_skript(geom, axial, fcstd), timeout=900)
                    if not _resc.get("cad_success"):
                        _log(state, "⚠ Scheibe fehlgeschlagen:\n"
                             + (_resc.get("stderr") or "")[:400], 20)
                        results["geometry"] = {"ok": False, "grund": "FreeCAD"}
                    else:
                        _mz = _ACP.messung_aus_stdout(_resc.get("stdout") or "")
                        _vol = _resc.get("volume", 0)
                        results["geometry"] = {
                            "ok": True, "flussweg": "axial", "weg": "scheibe",
                            "n_faces": len(_resc.get("faces", [])),
                            "volume_mm3": round(_vol, 0),
                            "n_teile": _mz.get("n_teile"),
                            "ueberlapp": _mz.get("ueberlapp"),
                            "ueberlapp_text": _mz.get("ueberlapp_text"),
                            "ungueltig": _mz.get("ungueltig"),
                            "ungeprueft": _prc["ungeprueft"]}
                        _log(state, f"✓ Scheibe: {results['geometry']['n_faces']}"
                                    f" Flaechen, {_vol:.0f} mm³, "
                                    f"{_mz.get('n_teile')} Teile", 20)
                        if _mz.get("ueberlapp_text"):
                            _log(state, ("   ✓ " if not _mz.get("ueberlapp")
                                         else "   ⚠ ")
                                 + str(_mz["ueberlapp_text"]), 20)
                        for _u in _prc["ungeprueft"]:
                            _log(state, f"   ℹ {_u}", 21)
                        _log(state, "   ℹ Kein 2-D-Schnittbild: "
                                    "`render_cross_section` zeichnet einen "
                                    "Querschnitt senkrecht zur Drehachse, und "
                                    "darin ist eine Scheibe ein Ring ohne "
                                    "Merkmal. Die Ansichten liegen im Reiter "
                                    "⊙ Axialfluss.", 21)
                        results["cad_images"] = {}

        elif _do("geometry") and not imported:
            _log(state, "⚙ Erzeuge vollständige Motorgeometrie in FreeCAD...", 4)
            code  = build_full_motor_script(geom, axial, fcstd)
            res   = run_freecad_script(code, timeout=180)

            if not res.get("cad_success"):
                _log(state, "❌ Geometrie fehlgeschlagen:\n" + res.get("stderr", "")[:400])
                state["status"] = "error"
                return

            vol_mm3 = res.get("volume", 0)
            results["geometry"] = {
                "n_faces":   len(res.get("faces", [])),
                "volume_mm3": round(vol_mm3, 0),
                "mass_g":    round(vol_mm3 * mat["density"] * 1e-6, 1),
            }
            _log(state,
                 f"✓ Geometrie: {results['geometry']['n_faces']} Flächen, "
                 f"{vol_mm3:.0f} mm³, Masse ≈ {results['geometry']['mass_g']} g", 20)

            # Topology geometry warnings (e.g. surface-magnet thickness clamped to air gap)
            from ema_topology import magnet_legs as _mlegs
            _slg, _smeta = _mlegs(geom)
            if _smeta.warn:
                _log(state, f"⚠ {_smeta.warn}", 20)
            if _smeta.is_surface and not _smeta.warn:
                clr = geom["statorID"] / 2 - (geom["rotorOD"] / 2 + _slg[0].thickness)
                _log(state, f"✓ Oberflächenmagnet-Luftspalt: {clr:.1f} mm", 20)

            # ── 1a. STEP export (alongside FCStd, same FreeCAD subprocess) ──────
            step_path = res.get("step_path", "")
            if step_path and os.path.exists(step_path):
                results["step_path"] = step_path
                _log(state, f"✓ STEP exportiert: {os.path.basename(step_path)}", 20)
            else:
                err = res.get("step_error", "")
                _log(state, f"⚠ STEP-Export nicht verfügbar {('('+err+')') if err else ''}", 20)

            # ── 1b. CAD images ────────────────────────────────────────────────────
            try:
                cad_imgs = _save_cad_images(geom, axial, proj)
                results["cad_images"] = cad_imgs
                _log(state, "✓ CAD-Bilder gespeichert", 21)
            except Exception as _e:
                _log(state, f"⚠ CAD-Bilder fehlgeschlagen: {_e}", 21)
                results["cad_images"] = {}
        else:
            if not os.path.exists(fcstd):
                # Fuer die Scheibe ist "einmal die volle Berechnung ausfuehren"
                # ein falscher Rat: es gibt keinen CAD-Weg, der eine
                # Axialflussmaschine baut, also entsteht die Datei nie.
                if _axial_lauf:
                    _log(state, "⊙ Kein motor.FCStd — fuer die Scheibe gibt es "
                                "keinen CAD-Aufbau (ema_freecad zeichnet einen "
                                "Zylinder mit Nuten im Mantel). Gezeichnet wird "
                                "sie im Reiter ⊙ Axialfluss.", 20)
                else:
                    _log(state, "⚠ motor.FCStd fehlt — Struktur-FEM braucht die "
                                "Geometrie; bitte einmal die volle Berechnung "
                                "ausführen", 20)
            if imported:
                _log(state, "📥 Importierte STEP-Geometrie: motor.FCStd (Rotor) wird "
                            "direkt für die Festigkeits-FEM verwendet", 21)
            else:
                _log(state, "↩ Geometrie/CAD übersprungen (bestehende motor.FCStd verwendet)", 21)

        # ── 2. EM field (FDM, static at angle 0) ─────────────────────────────
        # The air-gap Br/Bt profile (chart) needs the thin gap resolved, so solve at
        # ≥ AIRGAP_PROFILE_N regardless of the (often low) user fdm_resolution — a
        # sub-pixel gap makes the sampled tangential field spuriously dominate the
        # radial one.  perf is N-robust and the captured sf_ref is unused downstream
        # (frames self-calibrate), so raising N here is safe.
        em_n   = max(fdm_res, ema_analysis.AIRGAP_PROFILE_N)
        # **Die SCHEIBE geht hier nicht durch, und das ist kein Mangel.**
        # Diese Feldstufe rastert `R = hypot(X, Y)` -- einen Zylinderschnitt.
        # Das Feld einer Scheibe rechnet `ema_axial_fdm` auf dem abgewickelten
        # Mehrschnitt (`ema_fluss.FELDWEG_AXIAL`), erreichbar ueber
        # `cae_cli.py axial` und den Reiter ⊙ Axialfluss. Was hier gebraucht
        # wird, ist nur der BETRIEBSPUNKT fuer Thermik und Fahrzyklus -- und
        # der kommt aus der Arbeitsgeraden der Scheibe, derselben Groesse, auf
        # die auch die Zeichenseite ihr Feld eicht.
        import ema_fluss as _FL
        if _FL.flussweg(geom) == "axial":
            # **Hier laeuft jetzt der Scheiben-Loeser selbst** (07.10.2026).
            # Bis dahin nahm diese Stufe nur die Arbeitsgerade und schrieb
            # daneben, das Feld rechne `cae_cli.py axial` -- ein Weg, den nur
            # die Kommandozeile hat, ist fuer den, der vor dem Bildschirm
            # sitzt, nicht vorhanden (dieselbe Regel, aus der `studie`,
            # `zielwert` und `bericht` Verben geworden sind, nur umgekehrt).
            # Die Einstellungen kommen aus DEMSELBEN Berechnungs-Reiter wie
            # radial: `fdm_resolution` ist das N des abgewickelten Gitters,
            # `axial_schnitte` die Zahl der Scheiben (Vorgabe aus
            # `ema_text2ema.GUETE`, Entwurf 5 / Detail 9).
            import ema_axial_fdm as _AF
            _bgap = float(_AF.eichung_magnet(geom))
            _ksch = max(2, int(data.get("axial_schnitte", 5) or 5))
            _nax = max(200, int(fdm_res))
            _log(state, f"⊙ Axialfluss: abgewickelter Mehrschnitt, "
                        f"{_ksch} Scheiben bei N = {_nax} "
                        f"(ema_axial_fdm.felder)…", 22)
            # **Gerechnet wird der LEERLAUF**, und das ist keine Sparmassnahme.
            # `B_gap_T` heisst in diesem Werkzeug ueberall das Leerlauffeld
            # (`_analytical_Bgap`, `run_em_analysis`s `sf_ref`); eine axiale
            # Zahl unter demselben Namen muss dasselbe meinen, sonst ist sie
            # mit der radialen nicht vergleichbar.
            #
            # Gemessen am 07.10.2026, und es war beinahe ein falsches Etikett:
            # bei 100 Nm meldete die Stufe fuer Ferrit 1,0844 T gegen 1,1225 T
            # fuer N35 -- 3,4 %, obwohl Br um 65 % faellt. Kein Fehler, sondern
            # die Ankerrueckwirkung: Ferrit braucht fuer dasselbe Moment 2,9x
            # den Strom (Kt ~ Br), und dann ist das Spaltfeld ueberwiegend
            # Ankerfeld. Im LEERLAUF skaliert es exakt mit Br (1,0656 ->
            # 0,3690 T, also x0,346 gegen Br x0,348). Als „Nutungsverlust"
            # beschriftet waere der Lastwert eine falsche Aussage gewesen.
            # Das Feld AM BETRIEBSPUNKT rechnet `cae_cli.py axial --last` und
            # der Reiter ⊙ Axialfluss, wo es auch so heisst.
            _axfeld = None
            try:
                _axfeld = _AF.felder(geom, k_schnitte=_ksch, N=_nax,
                                     rpm=float(rpm_to), last_nm=0.0,
                                     axial_mm=axial)
            except Exception as _e:                              # noqa: BLE001
                _log(state, f"⚠ Scheiben-Feldstufe fehlgeschlagen "
                            f"({type(_e).__name__}: {_e}) — der Betriebspunkt "
                            f"kommt aus der Arbeitsgeraden, das Feld fehlt.", 23)
            # **Der BETRIEBSPUNKT bleibt auf der Arbeitsgeraden**, und das ist
            # Absicht, kein Versehen: `compute_performance` rechnet
            # `psi = p*(2/pi)*B*A`, und ob dort die gemessene GRUNDWELLE oder
            # der flussgewichtete MITTELWERT hingehoert, ist der offene Befund
            # vom 06.10.2026 (`(2/pi)` auf einem schon gemittelten Wert, 36 %).
            # Ihn hier nebenbei zu entscheiden hiesse, Kt und jede Temperatur
            # jedes Axialprojekts an einer unbelegten Annahme zu verschieben.
            # Die gemessene Zahl steht deshalb NEBEN der analytischen, nicht
            # anstelle von ihr -- und beide tragen ihren Namen.
            perf = ema_analysis.compute_performance(geom, _bgap, rpm_to,
                                                    axial_mm=axial)
            sf_ref = 1.0
            # Die Schluessel des Rasterers werden NICHT erfunden: es gibt hier
            # kein Netz, dessen Luftspalt man vermessen koennte. Wer sie liest,
            # muss `.get` benutzen -- und wo das noetig ist, steht es unten.
            em0 = {"performance": perf, "sf_ref": 1.0, "axial": True,
                   "axfeld": _axfeld}
            if _axfeld:
                _bm = float(_axfeld.get("B_gap_grundwelle_mittel_T") or 0.0)
                _h1 = float(_AF.eichung_magnet_grundwelle(geom))
                _log(state,
                     f"   B_gap Grundwelle GEMESSEN (Leerlauf) {_bm:.4f} T "
                     f"(r-gewichtet ueber {_ksch} Scheiben) gegen die "
                     f"analytische Grundwelle {_h1:.4f} T "
                     f"({(_bm/_h1-1)*100:+.1f} % — ueberwiegend der "
                     f"Nutungsverlust, den die Arbeitsgerade nur als "
                     f"angenommenes KC = 1,15 kennt).", 23)
                _log(state,
                     f"   Der Betriebspunkt rechnet weiter mit dem MITTELWERT "
                     f"der Arbeitsgeraden ({_bgap:.4f} T): ob in "
                     f"`psi = p·(2/π)·B·A` eine Grundwelle oder ein Mittelwert "
                     f"gehoert, ist ein offener Befund (BEFUNDE.md).", 23)
                for _g in (_axfeld.get("grenzen") or []):
                    _log(state, f"   ℹ {_g}", 23)
            # Seit dem 07.10.2026 traegt die Scheibe ihr CAD (`ema_axial_cad`);
            # dieser Satz sagte noch das Gegenteil, und eine stehengelassene
            # Selbstaussage ist schlimmer als keine.
            _log(state, "   Die Struktur-FEM laeuft nicht: sie rechnet "
                        "Fliehkraft an einem Blechschnitt, die Hauptlast der "
                        "Scheibe ist der axiale ANZUG. Das CAD laeuft "
                        "(ema_axial_cad), die Festigkeit rechnet "
                        "`cae_cli.py axial` ueber ruecken/bandage.", 23)
        else:
            _log(state, f"🔬 Berechne EM-Feld (FDM {em_n}×{em_n})...", 22)
            em0    = ema_analysis.run_em_analysis(geom, N=em_n, rotor_angle=0.0,
                                                  axial_mm=axial)
            sf_ref = em0["sf_ref"]   # OC calibration — reused for loaded frames
            perf   = em0["performance"]
        # **Der FDM zeichnet das Feld; die ZAHLEN kommen von der Maschinenart.**
        #
        # Gemessen am 20.09.2026 ueber alle fuenf Bauarten am frischen Payload:
        # der FDM lieferte fuenf verschiedene Laeufer im Raster und dieselben
        # Kennzahlen -- B_gap 0,6300 T und Kt 0,0410, fuenfmal. Der Grund ist
        # die Eichung: `run_em_analysis` skaliert auf `_analytical_Bgap`, und
        # die rechnet aus `Br_NdFeB` und `magThick`. Eine Formel ohne Magnet
        # ist fuer eine magnetlose Maschine keine.
        #
        # Jede der vier anderen Arten bringt ihren eigenen Betriebspunkt mit
        # (`ema_asm`/`ema_synrm`/`ema_eesm`/`ema_gsm`, jeweils
        # `betriebspunkt(...)`), und der ist die belastbare Quelle: er kennt
        # Schlupf, Erregung, Reluktanzanteil und Kommutierung. Das FDM-Bild
        # bleibt daneben stehen -- es zeigt, WO der Fluss laeuft, und ist seit
        # dem Rasterumbau die richtige Geometrie.
        perf, _perf_quelle = _perf_der_art(data, geom, axial, rpm_to, load_nm,
                                           perf, state)
        # Welchen Luftspalt dieses Netz wirklich geoeffnet hat. Bei genuegend feinem
        # Netz ist das der gezeichnete und die Zeile faellt weg; sonst muss sie
        # dastehen, denn dann ist jede aus DIESEM Feld abgeleitete Groesse die einer
        # etwas anderen Maschine. Die analytischen Kennwerte (B_gap, Kt) haengen
        # nicht daran -- sie kommen aus der Formel, nicht aus dem Raster.
        if em0.get("air_gap_widened") and not em0.get("axial"):
            _log(state,
                 f"⚠ Luftspalt im FDM-Netz {em0['air_gap_effective_mm']:.3f} mm statt "
                 f"gezeichneter {em0['air_gap_drawn_mm']:.3f} mm — bei N={em_n} sind das "
                 f"nur {em0['air_gap_px']:.1f} Bildpunkte, und unter einem Bildpunkt "
                 f"beruehren sich Rotor- und Statoreisen. Feldbilder, Luftspaltprofil "
                 f"und T_maxwell gelten fuer den weiteren Spalt; B_gap und Kt nicht.", 23)
        results.setdefault("em", {})
        results.setdefault("em", {})
        if em0.get("axial"):
            # Kein Raster, also keine Netzmasse und KEIN Luftspaltprofil --
            # das kommt beim Axialfluss aus dem abgewickelten Mehrschnitt
            # (`cae_cli.py axial`). Hier etwas hinzuschreiben waere eine
            # Kurve, die niemand gerechnet hat.
            results["em"].update({
                "performance": perf,
                "flussweg": "axial",
                "hinweis": ("Der Betriebspunkt kommt aus dem MITTELWERT der "
                            "Arbeitsgeraden; das Feld ist gemessen und steht "
                            "unter `axial` daneben. Welche der beiden Zahlen in "
                            "psi gehoert, ist ein offener Befund."),
            })
            airgap_b64 = None
            _ax = em0.get("axfeld")
            if _ax:
                # Die gemessene Kurve gehoert ins Ergebnis -- gerechnet und
                # nicht abgelegt ist dasselbe wie nicht gerechnet. Schlank:
                # die rohen Felder je Scheibe (`bn`, `bt`, `raster`) bleiben
                # draussen, das sind Megabyte je Schnitt.
                _schlank = {k: v for k, v in _ax.items() if k != "schnitte"}
                _schlank["n_schnitte"] = len(_ax.get("schnitte") or [])
                results["em"]["axial"] = _schlank
                results["em"]["B_gap_gemessen_T"] = _ax.get(
                    "B_gap_grundwelle_mittel_T")
                results["em"]["B_gap_gemessen_art"] = "leerlauf"
                try:
                    airgap_b64 = _axial_bgap_chart(_ax, geom)
                    _save_png_b64(airgap_b64,
                                  os.path.join(proj, "charts", "airgap.png"))
                    # **Und in das Ergebnis, nicht nur auf die Platte.** Das
                    # Bild wurde gezeichnet (sobald der Schluesselfehler weg
                    # war) und landete trotzdem nirgends: der Zweig hier setzte
                    # `airgap_chart_b64` nie, das tat nur der radiale `else`.
                    # Gezeichnet und nicht ausgeliefert ist dasselbe wie nicht
                    # gezeichnet — der Untertab 📈 Luftspalt blieb leer.
                    results["em"]["airgap_chart_b64"] = airgap_b64
                    _log(state, "✓ B_gap(r) gezeichnet (Untertab 📈 Luftspalt)", 24)
                except Exception as _e:                          # noqa: BLE001
                    _log(state, f"⚠ Diagramm B_gap(r) nicht gezeichnet "
                                f"({type(_e).__name__}: {_e})", 24)
        else:
            results["em"].update({k: em0[k] for k in
                                  ("air_gap_drawn_mm", "air_gap_effective_mm",
                                   "air_gap_widened", "air_gap_px")})
            airgap_b64 = _airgap_chart(em0)
            _save_png_b64(airgap_b64, os.path.join(proj, "charts", "airgap.png"))
            # UPDATE (not replace) so a partial re-run keeps saved field-animation
            # metadata (rpm_list / field_modes / videos) when field is skipped.
            results["em"].update({
                "performance":      perf,
                "airgap_chart_b64": airgap_b64,
                "B_gap_data": {
                    "theta_deg": np.degrees(em0["theta"]).tolist()[::4],
                    "Br_T":      em0["Br_gap"].tolist()[::4],
                    "Bt_T":      em0["Bt_gap"].tolist()[::4],
                },
            })
        # ``T_maxwell_Nm`` sein darf None -- dann ist der Luftspalt im Raster
        # nicht aufgeloest (ema_analysis.setzt `T_maxwell_grund`), und genau das
        # muss anstelle einer Zahl hier stehen (Befund 08.09.2026, 17:13 Uhr).
        _tmax   = perf.get("T_maxwell_Nm")
        _tmax_s = (f"Maxwell-Moment ≈ {_tmax:.1f} Nm" if _tmax is not None
                   else f"Maxwell-Moment: {perf.get('T_maxwell_grund') or 'nicht berechnet'}")
        _log(state,
             f"✓ EM: B_gap = {perf['B_gap_T']:.3f} T | "
             f"Kt = {perf['Kt_Nm_per_A']:.3f} Nm/A | "
             f"{_tmax_s}", 38)

        # ── 3. Field animation(s) — one or more visualisation modes ──────────
        # rotate       : rotor turns (rotor_angle sweep), iq/id per RPM (existing)
        # current_angle: rotor fixed, stator current vector angle β sweeps (reaction)
        # load_ramp    : rotor fixed, load 0→full (iq/id scaled) at reference RPM
        n_rpms     = len(sweep_rpms)
        poles      = int(geom["p"]) * 2
        pole_pitch = 2 * math.pi / poles
        # Die ECKDREHZAHL, nicht die erste Zeile der Bilderliste. Hier stand
        # ``float(sweep_rpms[0])`` -- der vom Menschen gewaehlte Anfang des
        # Drehzahlbands der Feldanimation. Sie geht an JEDEN
        # ``estimate_dq_currents``-Aufruf dieses Laufs und an
        # ``cycle_loss_series``, und dort stellt sie die Feldschwaechung:
        # ``fw = clip((rpm - rpm_base)/rpm_base, 0, 1.5)``. Gemessen an einem
        # WLTP-Lauf mit Bandanfang 600 min-1 stand ``fw`` ueber den ganzen
        # Zyklus am Anschlag: Eisenverlust x0,20 und 98,9 % des ausgewiesenen
        # Kupferverlusts waren ein Feldschwaechstrom, den es nicht gibt --
        # die wirkliche Eckdrehzahl dieser Maschine liegt ueber 40.000 min-1.
        # Siehe BEFUNDE.md, 15.09.2026.
        rpm_base   = ema_analysis.eckdrehzahl(geom, float(perf["B_gap_T"]))
        _log(state, f"   Eckdrehzahl {rpm_base:.0f} U/min "
                    f"(darueber Feldschwaechung)", 38)
        # Always include rotate (the main viewer depends on its RPM machinery).
        # Field animation is a slow, selectively re-runnable stage: when not chosen
        # in a partial re-run, leave field_modes empty so every per-mode loop below
        # is skipped and the saved frames/metadata are kept untouched.
        field_modes = (list(dict.fromkeys(["rotate", *(data.get("field_modes") or [])]))
                       if _do("field") else [])

        angles    = np.linspace(0, pole_pitch, n_frames, endpoint=False)
        angle_deg = [round(math.degrees(a), 1) for a in angles]

        modes_meta = []
        videos = {}

        if field_modes:   # skip the extra reference solve entirely when no field work
            # **Der Farbdeckel-Referenzlauf gilt nur radial.** Er rastert
            # `hypot(X, Y)` und setzte fuer die Scheibe die Skala eines Bildes,
            # das nie gezeichnet wird — bei `frame_res` ein voller FDM-Lauf
            # samt Saettigungsdurchgang fuer nichts. Die Scheiben-Animation
            # haelt ihre Skala selbst am ersten Bild fest
            # (`ema_axial_fdm.frames`), sie braucht ihn nicht.
            vmax_ref = field_bmax if field_bmax > 0 else 0.0
            if not _axial_lauf:
                # vmax for a consistent colormap across all frames (from loaded base field)
                # Erste Drehzahl des Bandes als Betriebspunkt (das ist der Frame,
                # gegen den der Farbdeckel gesetzt wird), Eckdrehzahl als Eckdrehzahl.
                _iq0, _id0 = ema_analysis.estimate_dq_currents(
                    geom, float(sweep_rpms[0]), load_nm,
                    b_gap_t=perf["B_gap_T"], rpm_base=rpm_base)
                # saturate=True like the frames themselves — sonst leitet der Farbdeckel
                # aus einem LINEAREN Feld ab, das im Rotor 3…18 T zeigt (µr=500 ohne
                # Sättigungsknie), und die Frames werden gegen eine Skala normiert, die
                # es in der gezeigten Lösung gar nicht gibt.
                _em_ref = ema_analysis.run_em_analysis(
                    geom, N=frame_res, rotor_angle=0.0, iq=_iq0, id_=_id0, saturate=True)
                _B_ref  = _em_ref["B_mag"]
                # consistent display ceiling for all frames; user override wins
                vmax_ref = field_bmax if field_bmax > 0 else _field_vmax(_B_ref)

            # Reference operating point for the standstill modes (max speed, full load)
            rpm_ref = float(rpm_to)
            iq_full, id_full = ema_analysis.estimate_dq_currents(
                geom, rpm_ref, load_nm, b_gap_t=perf["B_gap_T"], rpm_base=rpm_base)
            Is_full = math.hypot(iq_full, id_full)

            # High-resolution FDM field maps for the PDF report (these colourful
            # |B| plots dress the report up far more than the line charts): one at
            # open circuit (magnet flux paths) and one at full load / max speed
            # (armature reaction). Saturated display so the iron caps at ~2 T.
            # **Die Scheibe bekommt IHRE Bilder, nicht die radialen.**
            # `_field_frame` rastert `hypot(X, Y)` -- einen Zylinderschnitt. Auf
            # einen axialen Payload angewandt zeichnete es bis zum 07.10.2026
            # ein Ringfeld und schrieb „em_field.png" darueber: ein Bild der
            # falschen Maschine, und das an der Stelle, an der man die Bauart
            # nachsieht. `ema_axial_fdm.bilder` zeichnet den abgewickelten
            # Schnitt und B_gap(r).
            if _axial_lauf:
                try:
                    import ema_axial_fdm as _AFB
                    # Betriebspunkt MITGEBEN: ohne ihn zeichnete das Standbild
                    # den Leerlauf, waehrend die Animation daneben unter Last
                    # lief — zwei Bilder derselben Maschine an verschiedenen
                    # Punkten, und nur die Bildunterschrift sagte es.
                    _bf = _AFB.bilder(geom, os.path.join(proj, "charts"),
                                      k_schnitte=max(3, int(
                                          data.get("axial_schnitte", 5) or 5)),
                                      N=int(min(600, max(300, frame_res * 2))),
                                      rpm=float(rpm_ref), last_nm=float(load_nm))
                    _log(state, "⊙ Scheibenbilder gerendert: "
                                + ", ".join(os.path.basename(str(x))
                                            for x in (_bf or []) if x), 74)
                    # **Die Bilder muessen auch im Ergebnis ANKOMMEN.** Sie
                    # lagen seit dem 07.10.2026 in `charts/`, wurden aber von
                    # keinem `results`-Schluessel genannt — der Ergebnis-Reiter
                    # kann nur zeigen, was ihm jemand nennt, und der Untertab
                    # ⚡ EM-Feld blieb deshalb leer. Gemeldet als „gar nichts".
                    import base64 as _b64m
                    for _schl, _dat in (("axial_schnitt_b64",
                                         "feld_axial_schnitt.png"),
                                        ("axial_bgap_bild_b64",
                                         "feld_axial_bgap_r.png")):
                        _pf = os.path.join(proj, "charts", _dat)
                        if os.path.isfile(_pf):
                            with open(_pf, "rb") as _fh:
                                results["em"][_schl] = _b64m.b64encode(
                                    _fh.read()).decode()
                except Exception as _fe:                         # noqa: BLE001
                    _log(state, f"⚠ Scheibenbilder fehlgeschlagen: {_fe}", 74)
                _log(state, "   ℹ Keine em_field.png: die radialen Feldbilder "
                            "rastern einen Zylinderschnitt und zeigten fuer "
                            "eine Scheibe die falsche Maschine. Gezeigt wird "
                            "statt dessen der abgewickelte Schnitt.", 74)
                # ── Und die Scheibe bekommt IHRE Animation ───────────────
                # **Es gab sie laengst.** `ema_axial_fdm.frames` dreht den
                # Laeufer durch den abgewickelten Schnitt, schreibt
                # `frame_XXXX.png` und kodiert das mp4 -- gerufen hat sie nur
                # `cae_cli.py`. Im Browser stand statt dessen ein Satz, die
                # Animation sei „eine neue Stufe und keine Reparatur"; die
                # Stufe war zu dem Zeitpunkt schon geschrieben. Gemeldet als
                # „auch wenn ich einen ganzen Durchlauf berechnen will,
                # bekomme ich keine Darstellung wie bei einer PSM. gar nichts."
                # **Und seit dem 17.10.2026 alle DREI Darstellungsarten.**
                # Angehakt waren `current_angle`/`load_ramp` schon immer
                # (zwei Haekchen in ④ Berechnung); gerechnet wurden sie nur
                # radial, denn die Schleife darunter laeuft
                # `if not _axial_lauf`. Still uebersprungen heisst: der
                # Mensch hakt an, wartet, und bekommt ein Ergebnis, das von
                # dem ohne Haekchen nicht zu unterscheiden ist. Gemeldet als
                # „auch wird das Feld-Darstellung … nicht gerechnet".
                _AX_SUB = {"rotate": "rotate", "current_angle": "react",
                           "load_ramp": "load"}
                _AX_ACHSE = {"rotate": ("Läuferwinkel [° mech]", "rotate"),
                             "current_angle": ("β [°]", "react"),
                             "load_ramp": ("Last [%]", "load")}
                for _art in field_modes:
                    if _art not in _AX_SUB:
                        continue
                    _key = _AX_SUB[_art]
                    try:
                        _subr = FIELD_SUBDIRS[_key]
                        _dirr = os.path.join(proj, _subr)
                        _frames_raeumen(_dirr)
                        frames[_key] = []
                        _log(state, f"⊙ Scheibe, {_AFB.ARTEN_BILD[_art]}: "
                                    f"{n_frames} Bilder…", 75)
                        _fr = _AFB.frames(
                            geom, _dirr, n_frames=n_frames,
                            N=int(min(600, max(240, frame_res))),
                            rpm=float(rpm_ref), last_nm=float(load_nm),
                            art=_art,
                            melde=lambda k, n: _log(state, f"  Scheibe [{k}/{n}]",
                                                    75 + 3.0 * k / max(n, 1)))
                        if _fr.get("grund"):
                            # Keine Bildreihe, und der Grund steht da statt
                            # eines leeren Ordners (Last 0 -> kein Strom).
                            _log(state, f"   ℹ {_fr['grund']}", 76)
                            continue
                        import base64 as _b64f
                        for _fp in _fr.get("dateien") or []:
                            with open(_fp, "rb") as _fh:
                                frames[_key].append(
                                    _b64f.b64encode(_fh.read()).decode())
                        _rb = round(float(_fr.get("r_bild_m") or 0.0) * 1000.0, 1)
                        # **Die Winkelachse ist die elektrische Periode**,
                        # nicht `pole_pitch`: ueber eine ganze Umdrehung waere
                        # es p-mal dasselbe Bild. Bei den beiden
                        # Stillstandsarten faehrt statt dessen der Strom, und
                        # die Achse kommt aus `frames` selbst.
                        _werte = [float(x) for x in (_fr.get("werte") or [])]
                        _achse, _ = _AX_ACHSE[_art]
                        if _art == "rotate":
                            _per = float(_fr.get("periode_grad") or 0.0)
                            results["em"].update({
                                "frames_per_rpm": len(frames[_key]),
                                "rpm_frame_count": len(frames[_key]),
                                "frame_angle_deg": _werte,
                                "rpm_list": [int(rpm_ref)],
                                "n_frames": len(frames[_key]),
                                "axial_frames_r_mm": _rb})
                            modes_meta.append({
                                "mode": "rotate",
                                "label": f"Läuferdrehung (abgewickelt bei "
                                         f"r = {_rb:.0f} mm)",
                                "frames_per_rpm": len(frames[_key]),
                                "rpm_list": [int(rpm_ref)],
                                "sweep_label": _achse,
                                "sweep_values": _werte})
                            _log(state, f"✓ Scheiben-Animation: "
                                        f"{len(frames[_key])} Bilder ueber "
                                        f"{_per:.1f}° mechanisch"
                                        + (" + anim.mp4" if _fr.get("video")
                                           else ""), 78)
                        else:
                            modes_meta.append({
                                "mode": _art,
                                "label": (f"{_AFB.ARTEN_BILD[_art]} "
                                          f"(abgewickelt bei r = {_rb:.0f} mm, "
                                          f"{math.hypot(float(_fr.get('i_q_A') or 0), float(_fr.get('i_d_A') or 0)):.0f} A)"),
                                "frames": len(frames[_key]),
                                "sweep_label": _achse,
                                "sweep_values": _werte})
                            _log(state, f"✓ Scheibe, {_AFB.ARTEN_BILD[_art]}: "
                                        f"{len(frames[_key])} Bilder"
                                        + (" + anim.mp4" if _fr.get("video")
                                           else ""), 78)
                        if _fr.get("video"):
                            videos[_key] = os.path.join(_subr, "anim.mp4")
                    except Exception as _ae:                     # noqa: BLE001
                        _log(state, f"⚠ Scheibe, {_art} fehlgeschlagen "
                                    f"({type(_ae).__name__}: {_ae})", 78)
                # **Das DREHZAHLBAND bewegt die Scheibenbilder nicht, und das
                # ist gemessen.** Radial faehrt die Rotationsreihe
                # `rpm_from…rpm_to` ab, weil `estimate_dq_currents` oberhalb
                # der Eckdrehzahl einen Feldschwaechstrom aufbaut und jedes
                # Band seinen eigenen Betriebspunkt hat.
                # `ema_axial_fdm.betriebspunkt` kennt die Drehzahl GAR NICHT:
                # es rechnet `i_q = T/Kt` und `i_d = 0` (Oberflaechenmagnete,
                # keine Salienz) und prueft keine Spannungsgrenze. Gemessen am
                # Vorgabe-Payload gibt es bei 500 und bei 30.000 1/min Ziffer
                # fuer Ziffer dieselben 489,8 A -- obwohl die Eckdrehzahl bei
                # 12.920 liegt. Ein Band waere also n gleiche Bilder, und das
                # waere schlimmer als keines: es sieht nach einer Messung aus.
                # Der fehlende Teil ist die Feldschwaechung der Scheibe; sie
                # steht als Befund in `BEFUNDE.md` (17.10.2026) und wird hier
                # NICHT nebenbei erfunden -- sie verschiebt jeden Strom, jede
                # Temperatur und jeden Verlust jedes Axialprojekts.
                if len(sweep_rpms) > 1:
                    _log(state,
                         f"   ℹ Drehzahlband {int(min(sweep_rpms))}–"
                         f"{int(max(sweep_rpms))} 1/min: die Bildreihe laeuft "
                         f"bei EINER Drehzahl ({rpm_ref:.0f} 1/min). "
                         f"`ema_axial_fdm.betriebspunkt` hat keinen "
                         f"Drehzahlterm (i_q = T/Kt, i_d = 0, keine "
                         f"Spannungsgrenze) — gemessen derselbe Strom bei 500 "
                         f"wie bei 30.000 1/min; {len(sweep_rpms)} Baender "
                         f"waeren {len(sweep_rpms)} gleiche Bilder. Die "
                         f"fehlende Feldschwaechung steht in BEFUNDE.md. Die "
                         f"analytische EM-Kennlinie darunter faehrt das Band "
                         f"sehr wohl ab.", 78)

            if not _axial_lauf:
              try:
                  _emf_N = int(min(600, max(300, frame_res * 2)))
                  _b_oc = _field_frame(geom, 0.0, N=_emf_N, iq=0.0, id_=0.0,
                                       out_px=1500, saturate=True, b_ceiling=field_bmax,
                                       magnet_outlines=True)
                  _save_png_b64(_b_oc, os.path.join(proj, "charts", "em_field.png"))
                  _b_ld = _field_frame(geom, 0.0, N=_emf_N, iq=iq_full, id_=id_full,
                                       rpm=rpm_ref, out_px=1500, saturate=True,
                                       b_ceiling=field_bmax, magnet_outlines=True)
                  _save_png_b64(_b_ld, os.path.join(proj, "charts", "em_field_load.png"))
                  _log(state, f"✓ EM-Feldbilder (Leerlauf + Last) für Bericht gerendert "
                              f"(FDM {_emf_N}²)", 74)
              except Exception as _fe:
                  _log(state, f"⚠ EM-Feldbilder für Bericht fehlgeschlagen: {_fe}", 74)

        def _persist(bucket_key, subdir, b64):
            bucket = frames.setdefault(bucket_key, [])
            bucket.append(b64)
            _save_png_b64(b64, os.path.join(proj, subdir, f"frame_{len(bucket)-1:04d}.png"))

        # Die radialen Modi bleiben beim Axialfluss aus: `_field_frame` rastert
        # einen Zylinderschnitt, und darin ist eine Scheibe ein Ring ohne
        # Merkmal. Ihre Animation steht oben und ist schon gelaufen.
        for mode in (field_modes if not _axial_lauf else []):
            if mode == "rotate":
                sub = FIELD_SUBDIRS["rotate"]; _frames_raeumen(os.path.join(proj, sub))
                frames["rotate"] = []
                total = n_rpms * n_frames; solved = 0
                rpm_list, rpm_stats = [], {}
                _log(state, f"🎞 Rotor-Rotation: {n_rpms} U/min × {n_frames} Frames = {total}...", 40)
                for rpm in sweep_rpms:
                    iq, id_ = ema_analysis.estimate_dq_currents(
                        geom, float(rpm), load_nm, b_gap_t=perf["B_gap_T"], rpm_base=rpm_base)
                    rpm_list.append(rpm)
                    rpm_stats[rpm] = {"iq": round(iq, 1), "id": round(id_, 1),
                                      "freq": round(float(rpm) * int(geom["p"]) / 60, 1)}
                    for ang in angles:
                        b64 = _field_frame(geom, float(ang), N=frame_res, iq=iq, id_=id_,
                                           rpm=float(rpm), vmax_clip=vmax_ref,
                                           saturate=True,
                                           b_ceiling=field_bmax, magnet_outlines=True)
                        _persist("rotate", sub, b64)
                        solved += 1
                        if solved % max(1, total // 15) == 0 or solved == total:
                            _log(state, f"  Rotation [{solved}/{total}]", 40 + solved / total * 18)
                results["em"]["frames_per_rpm"]  = n_frames
                results["em"]["rpm_frame_count"] = n_frames
                results["em"]["frame_angle_deg"] = angle_deg
                results["em"]["rpm_list"]        = rpm_list
                results["em"]["rpm_stats"]       = rpm_stats
                results["em"]["n_frames"]        = len(frames["rotate"])
                modes_meta.append({"mode": "rotate", "label": "Rotor-Rotation",
                                   "frames_per_rpm": n_frames, "rpm_list": rpm_list,
                                   "sweep_label": "Winkel [°]", "sweep_values": angle_deg})
            elif mode == "current_angle":
                sub = FIELD_SUBDIRS["react"]; _frames_raeumen(os.path.join(proj, sub))
                frames["react"] = []
                betas = np.linspace(0, math.pi / 2, n_frames)
                _log(state, f"🧲 Ankerrückwirkung (Stromwinkel β): {n_frames} Frames @ {rpm_ref:.0f} U/min...", 60)
                for b in betas:
                    b64 = _field_frame(geom, 0.0, N=frame_res, iq=Is_full * math.cos(b),
                                       id_=-Is_full * math.sin(b), rpm=rpm_ref,
                                       vmax_clip=vmax_ref, b_ceiling=field_bmax,
                                       saturate=True, magnet_outlines=True)
                    _persist("react", sub, b64)
                modes_meta.append({"mode": "current_angle", "label": "Stromwinkel (Ankerrückwirkung)",
                                   "frames": n_frames, "sweep_label": "β [°]",
                                   "sweep_values": [round(math.degrees(b), 1) for b in betas]})
                _log(state, f"✓ Ankerrückwirkung: {n_frames} Frames", 66)
            elif mode == "load_ramp":
                sub = FIELD_SUBDIRS["load"]; _frames_raeumen(os.path.join(proj, sub))
                frames["load"] = []
                fracs = np.linspace(0, 1, n_frames)
                _log(state, f"🧲 Last-Rampe 0→Volllast: {n_frames} Frames @ {rpm_ref:.0f} U/min...", 66)
                for fr in fracs:
                    b64 = _field_frame(geom, 0.0, N=frame_res, iq=fr * iq_full,
                                       id_=fr * id_full, rpm=rpm_ref,
                                       vmax_clip=vmax_ref, b_ceiling=field_bmax,
                                       saturate=True, magnet_outlines=True)
                    _persist("load", sub, b64)
                modes_meta.append({"mode": "load_ramp", "label": "Last-Rampe",
                                   "frames": n_frames, "sweep_label": "Last [%]",
                                   "sweep_values": [round(fr * 100) for fr in fracs]})
                _log(state, f"✓ Last-Rampe: {n_frames} Frames", 72)

        # Encode each frame set to mp4 (ffmpeg) for download
        # (die Scheibe kodiert ihr mp4 in `ema_axial_fdm.frames` selbst)
        for mode in (field_modes if not _axial_lauf else []):
            key = "react" if mode == "current_angle" else ("load" if mode == "load_ramp" else "rotate")
            sub = FIELD_SUBDIRS[key]
            vid = _make_video(os.path.join(proj, sub))
            if vid:
                videos[key] = os.path.join(sub, "anim.mp4")
        if _do("field"):
            results["em"]["field_modes"] = modes_meta
            results["em"]["videos"]      = videos
            if _axial_lauf:
                # Alle gerechneten Arten NENNEN, nicht nur die Drehung: wer
                # zwei Haken gesetzt hat, soll beide in der Abschlusszeile
                # wiederfinden (und die Null, wenn eine ausfiel).
                _zus = ", ".join(
                    f"{_m.get('label', _m['mode'])}: "
                    f"{_m.get('frames_per_rpm') or _m.get('frames') or 0} Bilder"
                    for _m in modes_meta)
                _log(state, f"✓ Feldstufe fertig — Scheiben-Animation "
                            f"({_zus or 'keine'}; "
                            f"{len(videos)} Video(s)), Schnitt und B_gap(r) "
                            f"im Ergebnis-Reiter", 75)
            else:
                _log(state, f"✓ Feld-Animation fertig ({len(field_modes)} "
                            f"Modus/Modi, Videos: {len(videos)})", 75)
        else:
            _log(state, "↩ Feld-Animation übersprungen (bestehende Frames behalten)", 75)

        # ── 4. EM speed sweep (analytical, for charts) ───────────────────────
        _log(state, "📈 EM-Kennlinie über Drehzahlbereich...", 75)
        from ema_analysis import compute_performance
        em_sweep = [compute_performance(geom, perf["B_gap_T"], float(r),
                                        axial_mm=axial) for r in sweep_rpms]
        results["em"]["speed_sweep"]        = em_sweep
        em_sweep_b64 = _em_sweep_chart(em_sweep)
        _save_png_b64(em_sweep_b64, os.path.join(proj, "charts", "em_curve.png"))
        results["em"]["em_sweep_chart_b64"] = em_sweep_b64
        _log(state, "✓ EM-Kennlinie fertig", 78)

        # ── 4c. Saettigungsbilder — analog zum Feldbild, aber aus anderer Quelle ──
        #
        # Sie landen in `charts/` wie die Feldbilder, weil dort die rechte Spalte
        # beider Agentenkoepfe ueber die Aenderungszeit nachsieht und weil der
        # Bericht von dort liest. Kosten gemessen 1,1 s fuer beide.
        #
        # Was sie NICHT sind: geloeste Felder. Sie kommen aus der Flusserhaltung
        # (ema_saettigung), und genau das steht in beiden Bildern drin -- ein
        # Bild, das wie ein Feldbild aussieht und keines ist, waere die
        # schlimmste Variante.
        try:
            import ema_saettigung
            _iqs, _ids = ema_analysis.estimate_dq_currents(
                geom, rpm_to, load_nm, b_gap_t=float(perf["B_gap_T"]),
                rpm_base=rpm_base) if (rpm_to > 0 and load_nm > 0) else (0.0, 0.0)
            # Die GEMESSENE Luftspaltkurve mitgeben: die Grundwelle kennt bei
            # q = 1 nur drei verschiedene Zahnwerte (Spreizung 2,0), die
            # gerechnete Kurve streut gemessen um Faktor 7,5. Fuer ein Bild, das
            # zeigen soll WELCHER Zahn eng wird, ist das der Unterschied
            # zwischen Aussage und Behauptung. Der Massstab bleibt der der
            # Formel -- die Kurve wird auf deren Spitzenwert normiert.
            _kurve = None
            try:
                _kurve = (em0["Br_gap"], em0["theta"])
            except Exception:                                    # noqa: BLE001
                _kurve = None
            _sb = ema_saettigung.bilder(
                geom, axial, float(perf["B_gap_T"]),
                os.path.join(proj, "charts"), rpm=rpm_to,
                i_q=_iqs, i_d=_ids, blech=st_mat, br_kurve=_kurve)
            results["em"]["saettigung_bilder"] = [os.path.basename(x) for x in _sb]
            _log(state, f"✓ Saettigungsbilder ({len(_sb)}) fertig", 79)
        except Exception as _exc:                                # noqa: BLE001
            _log(state, f"  ⚠ Saettigungsbilder uebersprungen: {_exc}", 79)

        # ── 5. Structural FEM (CalculiX, single solve @ rpm_to; other speeds scaled) ──
        # Slow, selectively re-runnable. When skipped (partial re-run), keep the saved
        # structural_fem result; frd_full is then unavailable so 5b uses the analytical
        # fallback (or, if a real FEM image already exists, 5b is skipped too).
        frd_full = None
        if _do("structural") and struct_solver in ("kontakt", "kontakt_eben"):
            # Mehrkoerper: Eisen UND Magnete gerechnet, verbunden ueber
            # Anlageflaechen. Die Magnetlast aus `ema_magnetlast` wird hier
            # NICHT aufgetragen -- die Magnete sind Koerper und bringen ihre
            # Fliehkraft selbst mit. Beides zugleich waere die doppelte Last.
            _eben = struct_solver == "kontakt_eben"
            _log(state, f"🏗 Strukturanalyse bei {rpm_fem:.0f} U/min "
                        f"(Mehrkoerper mit Kontakt, "
                        f"{'EBEN' if _eben else 'raeumlich'}, "
                        f"Netz {struct_mesh_mm:.1f} mm)...",
                 78)
            try:
                fem_r = _struktur_kontakt(geom, mat, mag, rpm_fem, proj,
                                          struct_mesh_mm, axial, state,
                                          eben=_eben)
            except Exception as _e:
                fem_r = {"solver_status": "FAILED", "rechensatz": "kontakt",
                         "rpm": rpm_fem, "log": f"{type(_e).__name__}: {_e}"}
                _log(state, f"⚠ Mehrkoerperlauf gescheitert: {_e}", 88)
            # Die KNOTEN-Ergebnisse des Kontaktlaufs an Stufe 5b weiterreichen.
            # Sie auf None zu lassen war ein Fehler der Verdrahtung: der Lauf
            # hat sehr wohl ein Ergebnis, und das Protokoll meldete trotzdem
            # „FEM ohne Ergebnis -- analytische Verformung wird dargestellt".
            # Das Netz traegt hier die MAGNETE mit, der Schnitt zeigt sie also
            # als Koerper statt als Loecher.
            frd_full = None
            _frd_k = fem_r.get("frd_datei") or ""
            if _frd_k and os.path.isfile(_frd_k):
                try:
                    frd_full = _parse_frd_full(_frd_k,
                                               yield_mpa=mat["yield_mpa"])
                    if frd_full.get("solver_status") != "OK":
                        frd_full = None
                except Exception as _fe:                 # noqa: BLE001
                    _log(state, f"   (.frd des Kontaktlaufs nicht lesbar: {_fe})", 88)
                    frd_full = None
            if fem_r.get("max_von_mises_MPa"):
                _notch = fem_r.get("notch_peak_MPa")
                _st5   = rotor_stress_check(geom, mat, {"n_max": rpm_fem})
                _pk_an = float(_st5["sigma_peak_MPa"])
                _pk_fm = float(_notch) if _notch else 0.0
                peak   = max(_pk_fm, _pk_an)
                sf_v   = mat["yield_mpa"] / peak if peak > 0 else None
                fem_r.update({"safety_factor": round(sf_v, 3) if sf_v else None,
                              "yield_mpa": mat["yield_mpa"],
                              "material":  mat["label"],
                              "stress_peak_gate_MPa": round(peak, 1),
                              "stress_peak_fem_p99_MPa": round(_pk_fm, 1),
                              "stress_peak_analytic_MPa": round(_pk_an, 1),
                              "structural_sf_target": SF_TARGET})
                _log(state,
                     f"✓ FEM (Tier-2, Mehrkoerper): Peak = max(P99 {_pk_fm:.1f}, "
                     f"Ring×Kt {_pk_an:.1f}) = {peak:.1f} MPa → SF = {sf_v:.2f} "
                     f"(Ziel ≥ {SF_TARGET})", 88)
            results["structural_fem"] = fem_r
        elif _do("structural") and struct_solver != "freecad":
            _log(state, f"🏗 Strukturanalyse bei {rpm_fem:.0f} U/min "
                        f"(eigener Rechensatz, {struct_solver}, "
                        f"Netz {struct_mesh_mm:.1f} mm)...", 78)
            try:
                fem_r = _struktur_eigener_satz(geom, mat, rpm_fem, proj, struct_solver,
                                               struct_mesh_mm, state,
                                               magnet_code=mag_key)
            except Exception as _e:
                fem_r = {"solver_status": "FAILED", "rechensatz": "eigen",
                         "rpm": rpm_fem, "log": f"{type(_e).__name__}: {_e}"}
                _log(state, f"⚠ eigener Rechensatz gescheitert: {_e}", 88)
            frd_full = None          # keine .frd -> 5b nimmt die analytische Naeherung
            if fem_r.get("max_von_mises_MPa"):
                _notch = fem_r.get("notch_peak_MPa")
                _st5   = rotor_stress_check(geom, mat, {"n_max": rpm_fem})
                _pk_an = float(_st5["sigma_peak_MPa"])
                _pk_fm = float(_notch) if _notch else 0.0
                peak   = max(_pk_fm, _pk_an)
                sf_v   = mat["yield_mpa"] / peak if peak > 0 else None
                fem_r.update({"safety_factor": round(sf_v, 3) if sf_v else None,
                              "yield_mpa": mat["yield_mpa"],
                              "material":  mat["label"],
                              "stress_peak_gate_MPa": round(peak, 1),
                              "stress_peak_fem_p99_MPa": round(_pk_fm, 1),
                              "stress_peak_analytic_MPa": round(_pk_an, 1),
                              "structural_sf_target": SF_TARGET})
                _log(state,
                     f"✓ FEM (Tier-2, eigener Satz): Peak = max(P99 {_pk_fm:.1f}, "
                     f"Ring×Kt {_pk_an:.1f}) = {peak:.1f} MPa → SF = {sf_v:.2f} "
                     f"(Ziel ≥ {SF_TARGET})", 88)
                _log(state, "   (keine Verformungsbilder — die brauchen den "
                            "FreeCAD-Rechensatz)", 88)
            results["structural_fem"] = fem_r
        elif _do("structural"):
            _log(state, f"🏗 Strukturanalyse bei {rpm_fem:.0f} U/min "
                        f"(FreeCAD + CalculiX, Netz {struct_mesh_mm:.1f} mm)...", 78)
            # Die Magnetfliehkraft auf die Taschenwaende. Ohne sie rechnet die
            # FEM nur das Blech -- und die Magnete sind das schwerste Einzelteil
            # im Laeufer, das am duennsten Steg haengt (s. ema_magnetlast).
            import ema_magnetlast as _ml
            try:
                _mwaende = _ml.waende(geom, axial, rpm_fem, magnet_code=mag_key)
                _msumme  = _ml.summe(_mwaende,
                                     poles=max(2, int(geom.get("p", 3)) * 2))
            except Exception as _mwe:                    # noqa: BLE001
                _mwaende, _msumme = [], {}
                _log(state, f"   ⚠ Magnetlast nicht bestimmbar ({_mwe}) — die FEM "
                            f"rechnet dann NUR die Fliehkraft des Blechs", 78)
            if _mwaende:
                _log(state, f"   Magnetfliehkraft: {_msumme['n_magnete']} Magnete "
                            f"({_msumme['magnet_kg']:.3f} kg), "
                            f"{_msumme['kraft_je_pol_kN']:.1f} kN je Pol auf "
                            f"{_msumme['n_waende']} Taschenwaende", 78)
            code_fem = build_rotor_fem_script(fcstd, rpm_fem, _mat_fc(mat), proj,
                                              mesh_mm=struct_mesh_mm,
                                              magnet_walls=_mwaende)
            # Finer meshes (2nd-order) take longer to mesh + solve — allow up to 20 min.
            res_fem  = run_freecad_script(code_fem, timeout=1200)
            fem_r    = res_fem.get("fem_result", {})

            frd_path = res_fem.get("frd_file", "")
            if frd_path and frd_path != "MISSING" and fem_r.get("solver_status") == "FRD_READY":
                frd_full = _parse_frd_full(frd_path, yield_mpa=mat["yield_mpa"])
                fem_r = {k: v for k, v in frd_full.items() if not k.startswith("_")}
                # Gegenprobe: sind die Magnettaschen in dem, was der Loeser bekam?
                # Ueber die CAD-Bilder ginge das NICHT — die werden aus denselben
                # Parametern gezeichnet wie die Geometrie und koennten einen
                # misslungenen Booleschen Schnitt gar nicht zeigen. Das Volumen der
                # geloesten .inp kann es. Weich: nur ein Vermerk, kein Abbruch.
                try:
                    import ema_deck as _deck
                    _inp = os.path.splitext(frd_path)[0] + ".inp"
                    if os.path.isfile(_inp):
                        _tc = _deck.pruefe_taschen(dict(geom, axialLen=axial), _inp)
                        fem_r["taschen_check"] = _tc
                        if _tc["ok"]:
                            _log(state, f"✓ Magnettaschen im vernetzten Modell bestaetigt "
                                        f"(Netz {_tc['volumen_netz_mm3']:.0f} mm³ gegen "
                                        f"parametrisch {_tc['volumen_taschen_mm3']:.0f} mm³, "
                                        f"{_tc['abw_zu_taschen_pct']:.1f} %)", 87)
                        elif _tc["befund"] == "taschen_fehlen":
                            _log(state, "⚠ Das vernetzte Modell ist der VOLLE RING — die "
                                        "Magnettaschen fehlen in der FEM-Geometrie!", 87)
                        else:
                            _log(state, f"⚠ Taschenpruefung unklar: Netz weicht "
                                        f"{_tc['abw_zu_taschen_pct']:.1f} % von der Parametrik "
                                        f"und {_tc['abw_zu_ring_pct']:.1f} % vom vollen Ring ab", 87)
                except Exception as _tce:                # noqa: BLE001
                    _log(state, f"   (Taschenpruefung uebersprungen: {_tce})", 87)

            # Was von der Magnetlast WIRKLICH im Modell gelandet ist -- aus der
            # Marke des Laufs gelesen, nicht aus dem, was mitgegeben wurde. Eine
            # Wand ohne Netzknoten ist eine verlorene Last, und ein Lauf mit
            # halber Magnetlast sieht aus wie einer mit voller.
            if _mwaende:
                _mmark = _magnetlast_aus_stdout(res_fem.get("stdout", ""))
                _mblock = {**_msumme, **_mmark, "grenzen": _ml.grenzen()}
                if fem_r is not None:
                    fem_r["magnetlast"] = _mblock
                if not _mmark:
                    _log(state, "   ⚠ keine MAGNETLAST-Marke im Lauf — die "
                                "Magnetfliehkraft ist womoeglich NICHT "
                                "aufgetragen worden", 87)
                elif _mmark.get("n_ohne_knoten"):
                    _log(state, f"   ⚠ {_mmark['n_ohne_knoten']} von "
                                f"{_mmark.get('n_waende', '?')} Taschenwaenden ohne "
                                f"Netzknoten: {_mmark.get('F_verloren_N', 0):.0f} N "
                                f"Magnetlast fehlen im Modell", 87)
                else:
                    _log(state, f"✓ Magnetlast aufgetragen: "
                                f"{_mmark.get('F_summe_N', 0) / 1e3:.1f} kN auf "
                                f"{_mmark.get('n_lastknoten', 0)} Knoten", 87)

            if fem_r and fem_r.get("max_von_mises_MPa"):
                # Tier-2-Gate (bindend): Peak = max(FEM-P99, 2D-Ring x Kt).
                # Rohmaximum (sichere Taschen-Ecke) wird NICHT als Gate verwendet.
                _notch = fem_r.get("notch_peak_MPa")
                _st5   = rotor_stress_check(geom, mat, {"n_max": rpm_fem})
                _pk_an = float(_st5["sigma_peak_MPa"])
                _pk_fm = float(_notch) if _notch else 0.0
                peak  = max(_pk_fm, _pk_an)
                sf_v  = mat["yield_mpa"] / peak if peak > 0 else None
                fem_r.update({"safety_factor": round(sf_v, 3) if sf_v else None,
                              "yield_mpa": mat["yield_mpa"],
                              "material":  mat["label"],
                              "rpm":       rpm_fem,
                              "stress_peak_gate_MPa": round(peak, 1),
                              "stress_peak_fem_p99_MPa": round(_pk_fm, 1),
                              "stress_peak_analytic_MPa": round(_pk_an, 1),
                              "structural_sf_target": SF_TARGET})
                u_um = fem_r.get("max_displacement_um", "?")
                _log(state,
                     f"✓ FEM (Tier-2): Peak = max(P99 {_pk_fm or 0:.1f}, Ring×Kt {_pk_an:.1f}) = "
                     f"{peak:.1f} MPa → SF = {sf_v:.2f} (Ziel ≥ {SF_TARGET}) | u_max = {u_um} µm", 88)
                if fem_r.get("max_von_mises_MPa"):
                    _log(state,
                         f"   (Rohmax {fem_r['max_von_mises_MPa']:.0f} MPa = Gitter-Singularitaet an "
                         f"scharfer Taschen-Ecke - kein Gate-Wert)", 88)
            else:
                _raw = res_fem.get("fem_result", {}) or {}
                _att = _raw.get("attempts") or []
                _err = (res_fem.get("stderr") or "").strip()
                # Den GRUND festhalten. Vorher wurde nur stdout gespeichert — und
                # genau der ist bei einer Zeitueberschreitung leer, waehrend der
                # Grund in stderr steht (freecad_runner.py:145). Gemessen an drei
                # Alpenpass-Laeufen vom 27.08.: attempts=[], log="", kein Hinweis,
                # obwohl schlicht der 1200-s-Deckel gerissen war.
                _grund = ("zeitueberschreitung" if "Timeout" in _err
                          else ("kein_rotor" if "no Rotor" in (res_fem.get("stdout") or "")
                                else ("solver" if _att else "unbekannt")))
                fem_r = {"solver_status": "FAILED",
                         "fehlgrund": _grund,
                         "attempts": _att,
                         "log": (res_fem.get("stdout", "") or "")[-1500:],
                         "fehlertext": _err[-500:],
                         "struct_mesh_mm": struct_mesh_mm,
                         "rpm": rpm_fem}
                frd_full = None
                if _grund == "zeitueberschreitung":
                    _log(state,
                         f"⚠ CalculiX ABGEBROCHEN: Zeitueberschreitung bei Netz "
                         f"{struct_mesh_mm} mm. Feinere Netze kosten ueberproportional "
                         f"Zeit (gemessen: 3 mm ≈ 7 min, 2 mm deutlich mehr als 20 min).", 88)
                    _log(state, "   Abhilfe: groeberes Netz — oder struct_solver='ccx', "
                                "der eigene Rechensatz rechnet denselben Fall in Sekunden.", 88)
                else:
                    _log(state,
                         f"⚠ CalculiX ohne Ergebnis ({_grund}"
                         + (f", {len(_att)} Netz-Versuche" if _att else ", kein Netz-Versuch")
                         + ")", 88)
                if _err:
                    _log(state, f"   Meldung: {_err[:200]}", 88)
                for _a in _att[:4]:
                    _log(state, f"   • {_a}", 88)
                # ── Zweiter Anlauf mit dem EIGENEN Rechensatz, bevor Lamé greift ──
                #
                # Gemeldet am 12.09.2026: „fuer die Festigkeit wurde nicht Code
                # Aster verwendet" — und das stimmte, aber der Grund lag davor.
                # Ohne `.frd` fiel die Kette DIREKT auf die rotierende Vollscheibe
                # zurueck: einen glatten Ring ohne Magnete und ohne Taschen, dem
                # genau das fehlt, worauf es ankommt — die Spannungsueberhoehung
                # an den duennen Eisenstegen ueber den Taschen.
                #
                # Dabei liegt der eigene Rechensatz daneben und braucht dafuer
                # SEKUNDEN (gemessen: 13.669 Elemente vernetzt in 0,4 s, ccx
                # 0,35 s — gegen Minuten plus 40 s FreeCAD-Start). Er wurde nur
                # nie gefragt, weil `struct_solver` eine Entweder-oder-Wahl war
                # statt einer Reihenfolge. Zwischen „FEM mit Taschen" und
                # „glatter Ring" liegt kein Abwaegen: der Rueckfall ist immer
                # schlechter, und er kostet nichts, ihn vorher zu versuchen.
                #
                # Gerechnet wird mit `ccx` auf dem Polsektor (der schnellste der
                # drei); die Gegenprobe mit Z88/Code Aster bleibt die
                # ausdrueckliche Wahl `beide`/`alle`, denn drei Loeser auf
                # demselben Netz pruefen den LOESER, und das ist hier nicht die
                # Frage — hier fehlt ueberhaupt ein Ergebnis.
                _log(state, "   → zweiter Anlauf mit dem eigenen Rechensatz (Gmsh + "
                            "CalculiX, Sekunden) statt sofort auf Lamé…", 88)
                try:
                    _zweit = _struktur_eigener_satz(geom, mat, rpm_fem, proj, "ccx",
                                                    struct_mesh_mm, state,
                                                    magnet_code=mag_key)
                except Exception as _e2:
                    _zweit = {"solver_status": "FAILED",
                              "log": f"{type(_e2).__name__}: {_e2}"}
                if _zweit.get("max_von_mises_MPa"):
                    _zweit["ersatz_fuer"] = "freecad"
                    _zweit["fehlgrund_freecad"] = _grund
                    # Dieselbe Sicherheitsfaktor-Berechnung wie im direkten
                    # eigener-Rechensatz-Zweig oben -- sonst bleibt
                    # summary.safety_factor_fem trotz gerechneter CalculiX-FEM null
                    # (s. BEFUNDE.md, 29.12.2026).
                    _notch = _zweit.get("notch_peak_MPa")
                    _st5 = rotor_stress_check(geom, mat, {"n_max": rpm_fem})
                    _pk_an = float(_st5["sigma_peak_MPa"])
                    _pk_fm = float(_notch) if _notch else 0.0
                    _peak = max(_pk_fm, _pk_an)
                    _sf_v = mat["yield_mpa"] / _peak if _peak > 0 else None
                    _zweit.update({
                        "safety_factor": round(_sf_v, 3) if _sf_v else None,
                        "yield_mpa": mat["yield_mpa"],
                        "material": mat["label"],
                        "rpm": rpm_fem,
                        "stress_peak_gate_MPa": round(_peak, 1),
                        "stress_peak_fem_p99_MPa": round(_pk_fm, 1),
                        "stress_peak_analytic_MPa": round(_pk_an, 1),
                        "structural_sf_target": SF_TARGET,
                    })
                    fem_r = _zweit
                    _log(state, f"✓ eigener Rechensatz eingesprungen: "
                                f"{_zweit['max_von_mises_MPa']:.0f} MPa Rohmax, "
                                f"P99 {_pk_fm:.0f} MPa, Ring×Kt {_pk_an:.0f} MPa → "
                                f"SF = {(_sf_v or 0):.2f} (Ziel ≥ {SF_TARGET}) — "
                                f"MIT Magnettaschen, im Gegensatz zu Lamé.", 88)
                else:
                    _log(state, "   auch der eigene Rechensatz lieferte nichts "
                                f"({_zweit.get('log', '')[:120]})", 88)
                    _log(state, "   → Verformung und Spannung kommen aus der analytischen "
                                "Naeherung (Lamé), NICHT aus der FEM.", 88)
            # Der Fehlschlagzweig legt `fem_r` neu an; die Magnetlast gehoert
            # auch dorthin -- sonst sieht ein gescheiterter FreeCAD-Lauf aus, als
            # waere sie nie gerechnet worden. Ein eingesprungener eigener Satz
            # bringt seine eigene mit und behaelt sie.
            if _mwaende and isinstance(fem_r, dict) and "magnetlast" not in fem_r:
                fem_r["magnetlast"] = _mblock
            results["structural_fem"] = fem_r
        else:
            fem_r = results.get("structural_fem", {}) or {}
            _log(state, "⊙ Struktur-FEM uebersprungen: sie vernetzt den "
                        "Zylinder-Rotor und laedt ihn mit Fliehkraft. Die "
                        "Scheibe bekommt statt dessen ihre eigenen zwei Lasten "
                        "(axialer Anzug → Durchbiegung, Fliehkraft IN der "
                        "Scheibenebene) — gleich unten, Abschnitt "
                        "⊙ Scheibenfestigkeit." if _axial_lauf else
                        "↩ Struktur-FEM übersprungen (bestehende Ergebnisse)", 88)

        # ── 5b. FEM deformation: burst speed + 3 high-res images + ramp video ──
        # One solve (above, at rpm_fem) is scaled by rpm² to every speed of interest.
        if _do("structural"):
            deform_result = {"chart_b64": "", "stats": {}, "images": [], "video": False,
                             "burst_rpm": None}
            try:
                yld = float(mat["yield_mpa"])
                # Primary: real CalculiX result. Fallback: analytical rotating-disc
                # (Lamé) deformation when ccx couldn't solve (thin/disconnected iron
                # bridges in aggressive topologies) — the Verformung tab always shows
                # the radial growth either way.
                fem_ok = bool(frd_full and frd_full.get("_nodes")
                              and fem_r.get("max_von_mises_MPa"))
                if fem_ok:
                    arrays      = _deform_extract(frd_full)
                    sigma_solve = float(fem_r.get("stress_peak_gate_MPa")
                                       or fem_r.get("max_von_mises_MPa") or 0.0)
                    title_pref  = "FEM-Verformung"
                    deform_result["source"] = "fem"
                else:
                    arrays, sig_hoop = _analytical_deform_arrays(geom, mat, rpm_fem)
                    sigma_solve = sig_hoop * 1.5          # Kt≈1.5, matches _struct_sweep
                    title_pref  = "Verformung (analytisch)"
                    deform_result["source"] = "analytical"
                    _log(state, "ℹ FEM ohne Ergebnis — analytische Verformung (Lamé) wird dargestellt", 88)
                burst       = _burst_rpm(sigma_solve, rpm_fem, yld)
                deform_result["burst_rpm"] = round(burst) if burst else None

                # Fixed exaggeration + colour ceiling from the WORST speed shown
                # (max(rpm_to, burst)) so all images/frames are directly comparable.
                R_rot     = geom["rotorOD"] / 2
                rpm_worst = max(rpm_fem, burst or 0.0)
                s_worst   = (rpm_worst / rpm_fem) ** 2 if rpm_fem > 0 else 1.0
                _, _, _, _, dmag = arrays
                d_worst_mm = float(np.max(dmag)) * s_worst
                exagg      = max(1.0, min(5000.0, R_rot * 0.08 / (d_worst_mm + 1e-9)))
                um_clip    = float(np.max(dmag)) * s_worst * 1e3   # µm ceiling at worst speed

                # Three operating points: rated (base) speed, max speed, burst speed
                pts = [("nennlast", "Nennlast (Grunddrehzahl)", rpm_from),
                       ("max",      "Maximaldrehzahl",          rpm_fem)]
                if burst:
                    pts.append(("burst", "Berstdrehzahl (SF→1)", burst))
                # ── Darstellung: SCHNITT durch das Netz, wenn es eines gibt ──
                #
                # Die Punktwolke (`_render_deform_single`) zeichnet ALLE Knoten
                # des Volumennetzes auf die xy-Ebene projiziert -- nicht einen
                # Schnitt. Die Magnettaschen, also die Stelle, auf die es
                # ankommt, sind darin von Stirnflaechenknoten zugedeckt, und
                # gezeigt wurde die Verschiebung (Mikrometer) statt der
                # Spannung, obwohl die im `.frd` steht. Liegt die Elementtabelle
                # vor, wird deshalb wirklich GESCHNITTEN und es gibt drei
                # Groessen statt einer. Ohne Elemente bleibt alles wie bisher --
                # die Punktwolke ist dann immer noch besser als nichts, und sie
                # sagt es im Untertitel.
                _hat_netz = bool(fem_ok and frd_full.get("_elems")
                                 and frd_full.get("_stress_vm"))
                deform_result["darstellung"] = (
                    "schnitt" if _hat_netz
                    else ("analytisch" if deform_result.get("source") == "analytical"
                          else "punktwolke"))
                if _hat_netz:
                    import ema_struktbild as _sb
                    _kn = frd_full["_nodes"]
                    _el = frd_full["_elems"]
                    _vm = frd_full["_stress_vm"]
                    _du = {k: v * 1e3 for k, v in frd_full["_disp_mag"].items()}
                    _zs = _sb.z_mitte(_kn)
                    # EINMAL schneiden, dann nur noch skalieren (s. feldbild).
                    _vorab_s = _sb.schnittpolygone(_kn, _el, _zs, wert_knoten=_vm)
                    _vorab_u = _sb.schnittpolygone(_kn, _el, _zs, wert_knoten=_du)
                    _s_worst = s_worst
                    # Die Farbskala haengt am 99,5. Hundertstel, NICHT am
                    # Maximum: das sitzt an einer scharfen Taschenecke und ist
                    # eine Gitter-Singularitaet (gemessen 4311 MPa Rohmax gegen
                    # 893 MPa P99 am selben Lauf). Daran skaliert waere das
                    # halbe Blech schwarz und die Stelle, auf die es ankommt --
                    # der Steg -- nicht zu unterscheiden. Dieselbe Begruendung,
                    # aus der das TOR auf P99 stellt und nicht auf das Rohmax.
                    _sig_hi = (float(np.percentile(_vorab_s[1], 99.5)) * _s_worst
                               if _vorab_s[1] else 1.0)
                    _u_hi = (max(_vorab_u[1]) * _s_worst) if _vorab_u[1] else 1.0
                    _groessen = [
                        ("spannung",  "Spannung",   _vorab_s, 0.0, _sig_hi),
                        ("sicherheit", "Sicherheit", _vorab_s, 0.0, 3.0),
                        ("verformung", "Verformung", None,     0.0, _u_hi),
                    ]
                    for _gk, _glabel, _vb, _lo, _hi in _groessen:
                        for tag, label, rpm_t in pts:
                            _sk = ((float(rpm_t) / rpm_fem) ** 2) if rpm_fem > 0 else 0.0
                            _sig_t = sigma_solve * _sk
                            _sf_t = (yld / _sig_t) if _sig_t > 1e-6 else None
                            _kopf = (f"{_glabel} im Schnitt  |  {float(rpm_t):,.0f} U/min"
                                     f"  |  σ_v,max = {_sig_t:.0f} MPa  |  "
                                     + (f"SF = {_sf_t:.2f}" if _sf_t else "SF = –")
                                     ).replace(",", ".")
                            if _gk == "verformung":
                                _kopf += f"  |  Überhöhung ×{exagg:.0f}"
                            b64, st = _sb.feldbild(
                                _kn, _el, geom, groesse=_gk,
                                wert_knoten=(_du if _gk == "verformung" else _vm),
                                verschiebung=(frd_full["_disp_vec"]
                                              if _gk == "verformung" else None),
                                z=_zs, skal=_sk,
                                exagg=(exagg if _gk == "verformung" else 0.0),
                                vmin=_lo, vmax=_hi, yield_mpa=yld,
                                titel=_kopf, px=struct_img_px, vorab=_vb)
                            if not b64:
                                continue
                            fname = f"struktur_{_gk}_{tag}.png"
                            _save_png_b64(b64, os.path.join(proj, "charts", fname))
                            st.update({"rpm": round(float(rpm_t)),
                                       "sigma_max_MPa": round(_sig_t, 1),
                                       "safety_factor": (round(_sf_t, 2)
                                                         if _sf_t else None),
                                       "scale_factor": round(exagg)})
                            if _gk == "verformung":
                                st["u_max_um"] = round(float(np.max(dmag)) * _sk * 1e3, 3)
                            deform_result["images"].append(
                                {"tag": tag, "label": label, "file": fname,
                                 "stats": st, "groesse": _gk,
                                 "groesse_label": _glabel})
                    deform_result["groessen"] = [
                        {"key": g[0], "label": g[1]} for g in _groessen]
                    _log(state, f"✓ Schnittbilder aus dem Rechennetz: "
                                f"{len(_vorab_s[0])} Schnittflaechen bei "
                                f"z = {_zs:.1f} mm, {len(deform_result['images'])} "
                                f"Bilder (Spannung / Sicherheit / Verformung)", 89)
                else:
                    # Analytical (Lamé) is axisymmetric → smooth filled-annulus render;
                    # FEM without an element table keeps the per-node scatter.
                    _smooth = mat if deform_result.get("source") == "analytical" else None
                    for tag, label, rpm_t in pts:
                        if _smooth is not None:
                            b64, st = _render_deform_analytical(
                                geom, _smooth, float(rpm_t), rpm_fem, sigma_solve, yld,
                                exagg, px=struct_img_px, max_um_clip=um_clip,
                                title_prefix=title_pref)
                        else:
                            b64, st = _render_deform_single(
                                arrays, geom, float(rpm_t), rpm_fem, sigma_solve, yld,
                                exagg, px=struct_img_px, max_um_clip=um_clip,
                                title_prefix=title_pref)
                        fname = f"deformation_{tag}.png"
                        _save_png_b64(b64, os.path.join(proj, "charts", fname))
                        deform_result["images"].append(
                            {"tag": tag, "label": label, "file": fname, "stats": st,
                             "groesse": "verformung", "groesse_label": "Verformung"})
                    deform_result["groessen"] = [{"key": "verformung",
                                                  "label": "Verformung"}]
                # Keep chart_b64 + charts/deformation.png as the max-speed image
                # for back-compat (PDF report [BILD:deformation], quick view).
                if deform_result["images"]:
                    # `[BILD:deformation]` im Bericht und die Schnellansicht
                    # erwarten EIN Bild -- es bleibt die Verformung bei
                    # Maximaldrehzahl, damit kein Altprojekt und kein
                    # Berichtsbaustein auf eine andere Groesse umspringt.
                    mx = next((im for im in deform_result["images"]
                               if im["tag"] == "max"
                               and im.get("groesse", "verformung") == "verformung"),
                              None) or next(
                        (im for im in deform_result["images"] if im["tag"] == "max"),
                        deform_result["images"][0])
                    mx_path = os.path.join(proj, "charts", mx["file"])
                    deform_result["chart_b64"] = base64.b64encode(
                        open(mx_path, "rb").read()).decode()
                    deform_result["stats"] = mx["stats"]
                    shutil.copyfile(mx_path, os.path.join(proj, "charts", "deformation.png"))
                _log(state,
                     f"✓ Verformung: Berstdrehzahl ≈ {deform_result['burst_rpm'] or '?'} U/min, "
                     f"{len(deform_result['images'])} Einzelbilder ({struct_img_px} px)", 89)

                if struct_video:
                    _log(state, f"🎞 Verformungs-Video (0→{rpm_fem:.0f} U/min, "
                                f"{struct_frames} Frames)...", 90)
                    vdir = os.path.join(proj, "frames_struct")
                    _netzv = None
                    if _hat_netz:
                        _netzv = {"knoten": frd_full["_nodes"],
                                  "elemente": frd_full["_elems"],
                                  "u_um": {k: v * 1e3
                                           for k, v in frd_full["_disp_mag"].items()},
                                  "u_vec": frd_full["_disp_vec"],
                                  "z": _zs}
                    vid = _deformation_video(arrays, geom, rpm_fem, rpm_fem, sigma_solve,
                                             yld, exagg, um_clip, vdir, n_frames=struct_frames,
                                             title_prefix=title_pref,
                                             smooth_mat=(None if _hat_netz else _smooth),
                                             netz=_netzv)
                    deform_result["video"] = bool(vid)
                    _log(state, f"✓ Verformungs-Video: {'erstellt' if vid else 'ffmpeg fehlt'}", 91)
            except Exception as _de:
                _log(state, f"⚠ Verformungsdarstellung fehlgeschlagen: {_de}", 91)
            results["deformation"] = deform_result

            # ── Das Lastbild: WO die Magnetfliehkraft angreift ───────────────
            # „Die Magnetlast ist jetzt drin" ist eine Behauptung, solange
            # niemand sieht, wo sie angreift und wie gross sie ist. Gezeichnet
            # wird genau die Liste, die in den Loeser gegangen ist -- eine Wand,
            # die hier fehlt, fehlt auch im Modell.
            try:
                import ema_magnetlast as _ml2
                import ema_struktbild as _sb2
                _wl2 = _ml2.waende(geom, axial, rpm_fem, magnet_code=mag_key)
                if _wl2:
                    _steg2 = _ml2.stegspannung(geom, mat, rpm_fem, axial,
                                               magnet_code=mag_key,
                                               sf_ziel=SF_TARGET)
                    _b2, _s2 = _sb2.lastbild(geom, _wl2, axial, rpm_fem,
                                             steg=_steg2,
                                             px=min(2400, struct_img_px))
                    _save_png_b64(_b2, os.path.join(proj, "charts",
                                                    "magnetlast.png"))
                    results["magnetlast"] = {**_s2, "rpm": rpm_fem,
                                             "steg": _steg2,
                                             "bild": "magnetlast.png",
                                             "grenzen": _ml2.grenzen()}
                    if _steg2.get("sigma_steg_MPa"):
                        _log(state,
                             f"   Steg-Richtwert: {_steg2['sigma_steg_MPa']:.0f} MPa "
                             f"aus der Magnetlast + {_steg2.get('sigma_ring_MPa') or 0:.0f} MPa "
                             f"Ringspannung = {_steg2.get('sigma_ueberlagert_MPa') or 0:.0f} MPa "
                             f"(SF {_steg2.get('sf_ueberlagert')}) bei "
                             f"{_steg2['s_rand_mm']:.2f} mm Randsteg", 91)
            except Exception as _mbe:                    # noqa: BLE001
                _log(state, f"   (Magnetlastbild uebersprungen: {_mbe})", 91)
        else:
            _log(state, "↩ Verformung übersprungen (bestehende Ergebnisse)", 91)

        # ── 6. Structural speed sweep (analytical) ────────────────────────────
        # **Die Scheibe geht hier NICHT durch** (07.10.2026). `_struct_sweep`
        # bildet die Ringspannung eines rotierenden RINGES (Lame); auf eine
        # Scheibe angewandt kam daraus eine „max. sichere Drehzahl", die mit der
        # Bauform nichts zu tun hat -- und sie landete in `summary` und im
        # Bericht. Das ist genau die stille Ersatzrechnung, gegen die
        # `ema_fluss` gebaut ist, nur an einer Stelle, die KEIN `_do("…")`
        # schuetzt (die billigen Grundstufen laufen immer).
        #
        # Was die Scheibe wirklich traegt, rechnet `ema_axial.ruecken` (axialer
        # Anzug -> Durchbiegung) und `ema_axial.bandage` (Fliehkraft IN der
        # Scheibenebene, die kein Blechsteg haelt). Bis zum 09.10.2026 stand
        # hier nur ein Verweis auf `cae_cli.py axial` -- ein Weg, den nur die
        # Kommandozeile hat, ist fuer den, der vor dem Bildschirm sitzt, nicht
        # vorhanden. Jetzt laeuft es MIT, ueber `_axial_struktur`, das die
        # beiden Funktionen aufruft und nichts nachbaut.
        if _axial_lauf:
            _log(state, "⊙ Strukturkennlinie uebersprungen: die Ringspannung "
                        "(Lame) gilt fuer einen rotierenden Ring. Statt dessen "
                        "rechnet die Scheibe ihre eigenen zwei Lasten:", 91)
            results["structural_sweep"] = []
            struct_sweep = []
            max_safe_rpm = None
            try:
                _axst = _axial_struktur(geom, perf["B_gap_T"], float(rpm_to), mat)
                _rk, _az, _bd = _axst["ruecken"], _axst["anzug"], _axst["bandage"]
                _log(state, f"   ⊙ Anzug {_az['sigma_n_pa'] / 1e3:.1f} kPa = "
                            f"{_az['kraft_je_spalt_N'] / 1e3:.2f} kN je Luftspalt"
                            + (f" (zwei Spalte heben sich auf, aber nur bei "
                               f"mittigem Staender: negative Steifigkeit "
                               f"{_az['negative_steifigkeit_N_per_m'] / 1e6:.1f} MN/m)"
                               if _az["hebt_sich_auf"] else ""), 91)
                _log(state, "   ⊙ Rueckenblech: " + _rk["aussage"], 91)
                if _axst["t_ist_m"]:
                    _log(state, f"   {'✓' if _axst['t_reicht'] else '⚠'} "
                                f"gezeichnet sind {_axst['t_ist_m'] * 1e3:.1f} mm"
                                + (f" → w = {_axst['w_bei_t_ist_m'] * 1e6:.1f} µm "
                                   f"= {_axst['w_anteil_spalt_ist'] * 100:.1f} % "
                                   f"des Luftspalts"
                                   if _axst["w_bei_t_ist_m"] else ""), 91)
                _log(state, "   ⊙ Magnethaltung: " + _bd["aussage"], 92)
                if _bd.get("klebung_haelt") is not None:
                    _log(state, ("   ✓ Klebung haelt" if _bd["klebung_haelt"]
                                 else "   ⛔ Klebung haelt NICHT")
                         + f" ({_bd['klebescherspannung_pa'] / 1e6:.2f} gegen "
                           f"{_bd['klebe_zul_mpa']:.1f} MPa zulaessig)", 92)
                try:
                    _b64 = _axial_struktur_chart(_axst, geom)
                    _save_png_b64(_b64, os.path.join(proj, "charts",
                                                     "axial_struktur.png"))
                    _axst["chart_b64"] = _b64
                except Exception as _ce:                         # noqa: BLE001
                    _log(state, f"   ⚠ Scheibenbild fehlgeschlagen: {_ce}", 92)
                for _u in _axst["ungeprueft"]:
                    _log(state, f"   ℹ {_u}", 92)
                results["axial_struktur"] = {k: v for k, v in _axst.items()
                                             if k != "chart_b64"}
                results["axial_struktur_chart_b64"] = _axst.get("chart_b64", "")
            except Exception as _ae:                             # noqa: BLE001
                _log(state, f"⚠ Scheibenfestigkeit fehlgeschlagen: {_ae}", 92)
        else:
            _log(state, "📈 Strukturkennlinie über Drehzahlbereich...", 91)
            struct_sweep = _struct_sweep(geom, mat, sweep_rpms)
            results["structural_sweep"] = struct_sweep
            struct_chart_b64 = _struct_sweep_chart(
                fem_r if fem_r.get("max_von_mises_MPa") else None,
                struct_sweep, mat["yield_mpa"]
            )
            _save_png_b64(struct_chart_b64,
                          os.path.join(proj, "charts", "structural_sweep.png"))
            results["structural_sweep_chart_b64"] = struct_chart_b64
            max_safe_rpm = next(
                (s["rpm"] for s in reversed(struct_sweep)
                 if s["safety_factor"] >= SF_TARGET),
                struct_sweep[0]["rpm"]
            )
        # ── Derate by the FEM result ──────────────────────────────────────────
        # The analytical Lamé rotating-disc model does NOT capture the stress
        # concentration at the thin iron bridges over the magnet pockets — the
        # CalculiX FEM does (and the Kt-factor approximates it, now on the
        # CORRECT plane-strain annulus formula). Since stress ∝ rpm² and the
        # solve is linear, the FEM-anchored safe speed (SF = target) is
        # rpm_solve·√(SF_fem/target). Always report the MORE CONSERVATIVE of the
        # two so the table is honest. Binding target for SF is 1.3 (requirement),
        # so "max. sichere Drehzahl" = speed where SF just reaches 1.3.
        sf_fem  = fem_r.get("safety_factor")
        rpm_fem = fem_r.get("rpm")
        structural_ok = True
        if max_safe_rpm is None and sf_fem and rpm_fem and sf_fem > 0:
            # Axial: es gibt keine analytische Kennlinie, auf die derated
            # werden koennte -- aber wenn eine FEM lief, ist ihr Wert der
            # einzige und wird genommen statt verworfen.
            max_safe_rpm = rpm_fem * math.sqrt(sf_fem / SF_TARGET)
        if max_safe_rpm is not None and sf_fem and rpm_fem and sf_fem > 0:
            max_safe_rpm_fem = rpm_fem * math.sqrt(sf_fem / SF_TARGET)
            if max_safe_rpm_fem < max_safe_rpm:
                _log(state, f"⚠ FEM derated max. sichere Drehzahl: analytisch "
                            f"{max_safe_rpm:.0f} → FEM {max_safe_rpm_fem:.0f} U/min "
                            f"(SF_FEM={sf_fem:.2f} @ {rpm_fem:.0f})", 92)
            max_safe_rpm = min(max_safe_rpm, max_safe_rpm_fem)
            # structurally OK only if the notch-tolerant FEM safety factor at the
            # operating max speed already meets the SF >= 1.3 requirement
            structural_ok = bool(sf_fem >= SF_TARGET)
        results["structural_ok"]      = structural_ok
        results["max_safe_rpm_fem"]   = (round(rpm_fem * math.sqrt(sf_fem / SF_TARGET))
                                         if (sf_fem and rpm_fem and sf_fem > 0) else None)
        # `None` heisst NICHT gerechnet und wird so gemeldet. Eine Zahl
        # hinzuschreiben, damit die Zeile huebsch aussieht, waere eine Aussage
        # ueber die Festigkeit, die niemand gerechnet hat.
        if max_safe_rpm is None:
            _axg = (results.get("axial_struktur") or {}).get("max_safe_rpm_grund")
            _log(state, "⊙ max. sichere Drehzahl: NICHT gerechnet. " + (
                _axg or "Die Scheibe traegt weder Lame-Ring noch Struktur-FEM."),
                 93)
        else:
            _log(state, f"✓ Strukturkennlinie: max. sichere Drehzahl ≈ "
                        f"{max_safe_rpm:.0f} U/min"
                        f"{'' if structural_ok else ' ⚠ FEM: Versagen im Betriebsbereich'}",
                 93)
        # Wo eine ZAHL gebraucht wird, um ueberhaupt weiterzurechnen (Kennfeld,
        # Fahrzyklus), tritt die angeforderte Hoechstdrehzahl ein -- und das ist
        # eine BETRIEBS- und keine Festigkeitsgrenze. `results["max_safe_rpm"]`
        # bleibt `None`, damit kein Bericht daraus einen Festigkeitsbefund macht.
        _rpm_grenze = max_safe_rpm if max_safe_rpm else float(rpm_to)

        # ── 6b. Shaft–core connection assessment (analytical) ─────────────────
        try:
            conn_res = connection_assessment(geom, mat, rpm_to, axial, cooling)
            conn_chart = _connection_chart(conn_res, rpm_to)
            _save_png_b64(conn_chart, os.path.join(proj, "charts", "connection.png"))
            conn_res["chart_b64"] = conn_chart
            results["connection"] = conn_res
            _flag = "" if conn_res.get("ok") else " ⚠"
            _extra = (f", Lösedrehzahl≈{conn_res.get('loosening_rpm')}"
                      if conn_res.get("type") == "press" else "")
            _log(state, f"🔗 Wellenverbindung ({conn_res['note']}): "
                        f"Auslastung {conn_res.get('utilization')}{_extra}{_flag}", 93)
        except Exception as _ce:
            _log(state, f"⚠ Wellenverbindung-Bewertung fehlgeschlagen: {_ce}", 93)

        # ── 7. Thermal LPTN analysis ──────────────────────────────────────────
        # CFD-Kopplung (opt-in): liegt für dieses Projekt eine OpenFOAM-VOF-Spritzölrechnung
        # vor UND ist Ölkühlung gewählt, treibt der GERECHNETE HTC die Wicklungskühlung statt
        # des Preset-h_eff. Der CFD-Lauf ist separat (schreibt results.json["cfd"]) → auch von
        # der Platte lesen, falls nicht schon im in-memory results.
        _htc_oil, _wetted_area, _htc_source = 0.0, 0.0, "preset"
        if cooling == "oil":
            _cfd = results.get("cfd")
            if not _cfd:
                try:
                    with open(os.path.join(proj, "results.json")) as _cf:
                        _cfd = json.load(_cf).get("cfd")
                except Exception:
                    _cfd = None
            if _cfd and _cfd.get("htc_eff"):
                _htc_oil = float(_cfd["htc_eff"])
                _wetted_area = float(_cfd.get("wetted_area_m2") or 0.0)
                _htc_source = "cfd"
        if _do("thermal"):
            _log(state, f"🌡 Thermisches Modell ({cooling}, {T_ambient}°C Umgebung)...", 93)
            if _htc_source == "cfd":
                _log(state, f"  🌊 CFD-Spritzöl-HTC {_htc_oil:.0f} W/m²·K (benetzt "
                            f"{_wetted_area*1e4:.1f} cm²) treibt die Wicklungskühlung", 93)
            try:
                therm = ema_thermal.run_thermal_analysis(
                    geom, axial, rpm_thermal, load_nm, perf,
                    mat, st_mat, hp_mat, mag,
                    cooling=cooling, T_amb=T_ambient, t_max=_THERMAL_TIME_S,
                    htc_oil=_htc_oil, wetted_area_m2=_wetted_area)
                therm["htc_source"] = _htc_source
                therm["htc_oil_Wm2K"] = round(_htc_oil, 1)
                therm_chart_b64 = _thermal_chart(therm)
                _save_png_b64(therm_chart_b64, os.path.join(proj, "charts", "thermal.png"))
                therm["chart_b64"] = therm_chart_b64
                results["thermal"] = therm
                ss = therm["steady"]
                _log(state,
                     f"✓ Thermal: T_w={ss['T_winding']:.0f}°C  T_M={ss['T_magnet']:.0f}°C  "
                     f"T_H={ss['T_housing']:.0f}°C  | P_ges={therm['losses']['P_total']:.0f} W", 96)
                for w in therm.get("warnings", []):
                    _log(state, f"  {w}", 96)

                # Magnet segmentation summary (eddy-loss reduction + skin-depth check)
                _ls = therm.get("losses") or {}
                results["segmentation"] = {
                    "n_ax":          _ls.get("n_ax", 1),
                    "n_circ":        _ls.get("n_circ", 1),
                    "k_seg":         _ls.get("k_seg", 1.0),
                    "delta_skin_mm": _ls.get("delta_skin_mm"),
                    "P_Mag_eddy_W":  _ls.get("P_Mag_eddy"),
                    "P_Mag_unseg_W": _ls.get("P_Mag_unseg"),
                    "warning":       _ls.get("seg_warning", False),
                }
                if _ls.get("n_ax", 1) > 1 or _ls.get("n_circ", 1) > 1:
                    _log(state,
                         f"  🧲 Segmentierung n_ax={_ls.get('n_ax')} n_circ={_ls.get('n_circ')}: "
                         f"P_Mag {_ls.get('P_Mag_unseg')}→{_ls.get('P_Mag_eddy')} W "
                         f"(×{_ls.get('k_seg')}), δ={_ls.get('delta_skin_mm')} mm", 96)
                if _ls.get("seg_warning"):
                    _log(state, "  ⚠ Segmentbreite > Skintiefe — Segmentierung kaum wirksam", 96)
            except Exception as _te:
                _log(state, f"⚠ Thermal-Analyse fehlgeschlagen: {_te}", 96)
                results["thermal"] = {"error": str(_te)}
        else:
            _log(state, "↩ Thermik übersprungen (bestehende Ergebnisse)", 96)

        # ── 7b. Advanced EM metrics (Ld/Lq, MTPA, Isc, demagnetisation) ───────
        try:
            _tmag = ((results.get("thermal") or {}).get("steady") or {}).get("T_magnet", 20.0)
            adv = ema_analysis.compute_advanced_em(
                geom, perf, axial, rpm_base, rpm_to, load_nm,
                mag=mag, magnet_temp_C=_tmag)
            results["em_advanced"] = adv
            _log(state,
                 f"✓ EM-Advanced: Ld={adv['Ld_mH']} Lq={adv['Lq_mH']} mH | "
                 f"Isc={adv['Isc_A']} A"
                 + (f" (an den Klemmen {adv['Isc_klemme_A']} A bei {adv['n_wdg']} Wdg/Nut)"
                    if adv.get("Isc_klemme_A") else "")
                 + f" | Demag-Reserve={adv['demag']['margin_T']} T"
                 + ("  ⚠ DEMAG-RISIKO" if adv['demag']['risk'] else ""), 96)
        except Exception as _ae:
            _log(state, f"⚠ EM-Advanced fehlgeschlagen: {_ae}", 96)
            results["em_advanced"] = {"error": str(_ae)}

        # ── 7c. Torque/power envelope — "was kann die Maschine maximal?" ──────
        # Deliberately placed HERE: it needs em_advanced (ψ/Ld/Lq), the cooling-based
        # rated torque and the structurally safe speed, i.e. all three domains. All
        # inputs are already computed, so this costs milliseconds.
        try:
            _T_rated = float((results.get("thermal") or {}).get("T_rated_Nm")
                             or (results.get("connection") or {}).get("T_rated_Nm") or 0.0)
            env = ema_analysis.power_envelope(
                geom, results.get("em_advanced") or {},
                rpm_max=_rpm_grenze, T_rated_Nm=_T_rated)
            results["power"] = env
            if "error" not in env:
                env_b64 = _power_chart(env)
                _save_png_b64(env_b64, os.path.join(proj, "charts", "power.png"))
                results["power"]["chart_b64"] = env_b64
                _log(state,
                     f"✓ Leistung: P_max ≈ {env['P_max_kW']:.0f} kW @ {env['P_max_rpm']:.0f} U/min | "
                     f"T_max ≈ {env['T_peak_max_Nm']:.0f} Nm bis {env['rpm_base']:.0f} U/min", 96)
            else:
                _log(state, f"⚠ Leistungskennlinie: {env['error']}", 96)
        except Exception as _pe:
            _log(state, f"⚠ Leistungskennlinie fehlgeschlagen: {_pe}", 96)
            results["power"] = {"error": str(_pe)}

        # ── 8. Drive-cycle analysis (optional; selectively re-runnable) ───────
        if _do("drivecycle") and cycle_kind != "off":
            vehicle    = {**ema_drivecycle.DEFAULT_VEHICLE, **vehicle_in}
            # User-settable trailer: total mass (incl. payload), axle count, max grade %
            trailer_in = data.get("trailer", {}) or {}
            tr_mass    = trailer_in.get("mass_kg")
            tr_axles   = trailer_in.get("n_axles")
            tr_grade   = float(trailer_in.get("grade_pct", ema_drivecycle.DEFAULT_TRAILER_GRADE_PCT))

            def _run_one_cycle(cyc_obj: dict, veh: dict, chart_key: str) -> dict:
                drv = ema_drivecycle.compute_drivetrain(cyc_obj, veh)
                # Die Koerper, aus denen die Verluste kommen, haengen am
                # Flussweg: Zylinderringe oder Kreisringscheiben. `netz`
                # entscheidet das an EINER Stelle.
                _vorgabe = ema_thermal.netz(geom, axial, cooling, rpm_base or 1000.0,
                                            mat, st_mat, hp_mat, mag)[2]
                series = ema_thermal.cycle_loss_series(
                    drv, geom, axial, perf, mat, st_mat, hp_mat, mag,
                    cooling=cooling, rpm_base=rpm_base,
                    massen_vorgabe=_vorgabe)
                res = ema_drivecycle.cycle_energy(drv, series, veh,
                                                  rpm_max_zul=max_safe_rpm)
                for _w in ([res.get("overload_warning"), res.get("speed_warning")]
                           + list(res.get("fahrzeug_warnungen") or [])):
                    if _w:
                        _log(state, f"   {_w}", 96)
                b64 = _drivecycle_chart(cyc_obj, drv, res)
                _save_png_b64(b64, os.path.join(proj, "charts", f"{chart_key}.png"))
                res["chart_b64"]  = b64
                res["cycle_name"] = cyc_obj["name"]
                res["vehicle"]    = veh
                # Per-cycle thermal analysis (transient peak + continuous steady)
                try:
                    cyc_therm = ema_thermal.thermal_for_cycle(
                        drv, res, series, geom, axial,
                        mat, st_mat, hp_mat, mag,
                        cooling=cooling, T_amb=T_ambient)
                    res["thermal"] = cyc_therm
                    avg, pk = cyc_therm["avg"], cyc_therm["peak"]
                    _log(state,
                         f"   🌡 Thermisch ({cyc_obj['name']}): "
                         f"Dauer T_W={avg['T_winding']:.0f}°C T_M={avg['T_magnet']:.0f}°C | "
                         f"Peak T_W={pk['T_winding']:.0f}°C T_M={pk['T_magnet']:.0f}°C "
                         f"(T_Nenn={cyc_therm.get('T_rated_Nm','?')} Nm)", 96)
                    for w in cyc_therm.get("warnings", []):
                        _log(state, f"     {w}", 96)
                except Exception as _cte:
                    _log(state, f"   ⚠ Zyklus-Thermik fehlgeschlagen: {_cte}", 96)
                    res["thermal"] = {"error": str(_cte)}
                return res

            # Primary cycle
            try:
                if cycle_kind in ("csv", "lastspiel") and cycle_csv:
                    # Beide lesen dieselbe Datei -- welche Art es ist, sagen die
                    # Punkte selbst (zwei Spalten Fahrt, drei Spalten Lastspiel),
                    # nicht der Schluessel. So kann ein alter Payload mit
                    # cycle="csv" ein Lastspiel tragen und wird trotzdem richtig
                    # gerechnet.
                    cyc_primary = ema_drivecycle.load_csv_cycle(cycle_csv)
                    veh_primary = {} if cyc_primary.get("art") == "lastspiel" else vehicle
                elif cycle_kind == "vollast":
                    cyc_primary = ema_drivecycle.fullload_cycle()
                    veh_primary = vehicle
                elif cycle_kind == "stadtland":
                    cyc_primary = ema_drivecycle.stadtland_cycle()
                    veh_primary = vehicle
                elif cycle_kind == "anhaenger":
                    cyc_primary = ema_drivecycle.trailer_mountain_cycle(tr_grade)
                    veh_primary = ema_drivecycle.trailer_vehicle(vehicle, tr_mass, tr_axles)
                else:
                    cyc_primary = ema_drivecycle.wltp_class3()
                    veh_primary = vehicle

                cyc_res = _run_one_cycle(cyc_primary, veh_primary, "drivecycle")
                results["drivecycle"] = cyc_res
                if cyc_res.get("art") == "lastspiel":
                    # Kein Weg, kein Verbrauch je 100 km -- die Welle faehrt
                    # nirgendwohin. Was hier steht, ist das, wonach ein Lastspiel
                    # ausgelegt wird: das effektive Moment gegen das Dauermoment.
                    _log(state,
                         f"⚙ Lastspiel ({cyc_primary['name']}): {cyc_res['duration_s']:.0f} s · "
                         f"n bis {cyc_res['rpm_max']:.0f} 1/min · "
                         f"T_eff {cyc_res['T_rms']:.2f} Nm von {cyc_res['T_rated_Nm']:.2f} Nm "
                         f"Dauermoment · Verlust {cyc_res['losses']['E_total_Wh']:.1f} Wh", 96)
                else:
                    _log(state,
                         f"🚗 Zyklus ({cyc_primary['name']}): {cyc_res['distance_km']:.1f} km · "
                         f"{cyc_res['E_per_100km_kWh']:.2f} kWh/100 km · "
                         f"η={cyc_res['eta_drive']*100:.1f}%", 96)
            except Exception as _ce:
                _log(state, f"⚠ Primärer Drive-Cycle fehlgeschlagen: {_ce}", 96)
                results["drivecycle"] = {"error": str(_ce)}

            # Autobahn-Vollgas when cycle_kind includes it
            if cycle_kind in ("both", "wltp3"):
                try:
                    cyc_vl = ema_drivecycle.fullload_cycle()
                    vl_res = _run_one_cycle(cyc_vl, vehicle, "drivecycle_vollast")
                    results["drivecycle_vollast"] = vl_res
                    _log(state,
                         f"🏎 Autobahn 220: {vl_res['distance_km']:.1f} km · "
                         f"{vl_res['E_per_100km_kWh']:.2f} kWh/100 km · "
                         f"η={vl_res['eta_drive']*100:.1f}%", 97)
                except Exception as _ve:
                    _log(state, f"⚠ Vollast-Zyklus fehlgeschlagen: {_ve}", 97)
                    results["drivecycle_vollast"] = {"error": str(_ve)}

            # Anhänger-Alpenpass always when "both" or "anhaenger_extra" flag set
            if cycle_kind in ("both",) or data.get("cycle_anhaenger"):
                try:
                    cyc_ah = ema_drivecycle.trailer_mountain_cycle(tr_grade)
                    veh_ah = ema_drivecycle.trailer_vehicle(vehicle, tr_mass, tr_axles)
                    ah_res = _run_one_cycle(cyc_ah, veh_ah, "drivecycle_anhaenger")
                    results["drivecycle_anhaenger"] = ah_res
                    _log(state,
                         f"⛰ Anhänger-Alpenpass: {ah_res['distance_km']:.1f} km · "
                         f"{ah_res['E_per_100km_kWh']:.2f} kWh/100 km · "
                         f"T_max={ah_res['T_max']:.0f} Nm", 98)
                except Exception as _ae:
                    _log(state, f"⚠ Anhänger-Zyklus fehlgeschlagen: {_ae}", 98)
                    results["drivecycle_anhaenger"] = {"error": str(_ae)}

        # ── Material estimates ────────────────────────────────────────────────
        # Nutfuellfaktor -- aus ``ema_wicklung``, der einen Quelle.
        #
        # Hier standen fest ZWEI Lagen. Der Fuellfaktor haing damit gar nicht an
        # ``conductorsPerSlot``: acht Leiter je Nut gaben denselben Wert wie
        # zwei. Er stand im Bericht, war plausibel und hatte mit der gerechneten
        # Wicklung nichts zu tun.
        import math as _m
        import ema_wicklung
        _wk       = ema_wicklung.wicklung(geom, axial)
        n_layers  = _wk["n_je_nut"]
        slot_w    = _wk["nut"]["nut_breite_mm"]
        slot_dep  = _wk["nut"]["nut_tiefe_mm"]
        dtheta_s  = 2 * _m.pi / int(geom["slots"])
        fill_factor = round(_wk["fuellfaktor"], 3)

        # Iron-loss estimate (Bertotti simplified, open-circuit no-load).
        #
        # `rpm_fem` ist None, sobald die Strukturstufe uebersprungen wurde --
        # also bei JEDEM Teil-Lauf, der sie nicht enthaelt. Gemessen brach der
        # Lauf dadurch ganz am Ende ab, NACHDEM Thermik und Fahrzyklen schon
        # gerechnet waren (radial wie axial, s. BEFUNDE.md 06.10.2026). Hier
        # genuegt irgendeine belastbare Drehzahl, und `rpm_to` ist die, auf die
        # sich der Rest der Zusammenfassung ohnehin bezieht.
        _rpm_eisen = rpm_fem if rpm_fem else rpm_to
        f_el      = _rpm_eisen * int(geom["p"]) / 60
        import ema_fluss as _FLm
        if _FLm.flussweg(geom) == "axial":
            # Kreisringscheibe statt Zylinderring -- dieselbe Quelle, aus der
            # auch das Scheiben-LPTN seine Massen nimmt.
            import ema_axial_thermik as _ATm
            mass_st_kg = max(0.01, _ATm.masse(geom, mat, st_mat, hp_mat,
                                              mag)["staendereisen"])
        else:
            R_si_m    = (geom["statorID"] / 2) / 1000
            R_so_m    = (geom["statorOD"] / 2) / 1000
            slot_area = slot_dep * slot_w * 1e-6   # m²
            V_st_m3   = (_m.pi * (R_so_m**2 - R_si_m**2) * (axial / 1000) -
                         int(geom["slots"]) * slot_area * (axial / 1000))
            mass_st_kg = max(0.01, V_st_m3 * st_mat["density"])
        P_fe_W    = (st_mat["specific_loss_Wkg"] *
                     (f_el / 50) * (perf["B_gap_T"] ** 2) * mass_st_kg)

        results["materials"] = {
            "rotor_lam":       mat["label"],
            "stator_lam":      st_mat["label"],
            "hairpin":         hp_mat["label"],
            "magnet":          mag["label"],
            "fill_factor":     fill_factor,
            "P_fe_W_est":      round(P_fe_W, 1),
            "rho_hairpin_Ohm_m": hp_mat["rho_el"],
            "hairpin_density": hp_mat["density"],
            "stator_B_sat_T":  st_mat["B_sat_T"],
            "rotor_B_sat_T":   mat["B_sat_T"],
        }

        # ── Summary ───────────────────────────────────────────────────────────
        therm_summary = results.get("thermal", {}) or {}
        ss             = (therm_summary.get("steady") or {})
        losses_summary = (therm_summary.get("losses") or {})
        results["summary"] = {
            "B_gap_T":         perf["B_gap_T"],
            "Kt_Nm_per_A":     perf["Kt_Nm_per_A"],
            # None (nicht aufgeloester Luftspalt) muss None bleiben: eine 0
            # liest sich wie eine Messung (Befund 08.09.2026, 17:13 Uhr).
            "T_maxwell_Nm":    perf.get("T_maxwell_Nm"),
            "lcm_slots_poles": perf["lcm_slots_poles"],
            "max_safe_rpm":    max_safe_rpm,
            "P_max_kW":        (results.get("power") or {}).get("P_max_kW"),
            "P_max_rpm":       (results.get("power") or {}).get("P_max_rpm"),
            "P_cont_max_kW":   (results.get("power") or {}).get("P_cont_max_kW"),
            "T_peak_max_Nm":   (results.get("power") or {}).get("T_peak_max_Nm"),
            # ── Saettigung: die vierte Grenze, im Summary, damit sie ANKOMMT ──
            #
            # Gerechnet in ema_saettigung ueber die FLUSSERHALTUNG aus B_gap und
            # nicht aus dem Feldbild (|B| im Statoreisen streut dort ueber
            # N = 300...800 um 56...73 %, s. BEFUNDE.md). Hier im Summary, weil
            # daran vier Verbraucher auf einmal haengen: Steckbrief (KENNWERTE),
            # Bericht (_single_md_tables), der Ergebnisreiter und ema_db. Ein
            # Kennwert, der nur im Bewerter steht, ist fuer sie alle nicht da.
            **_saettigung_summary(geom, axial, perf, st_mat,
                                  rpm_to, load_nm, rpm_base),
            "structural_ok":   structural_ok,
            # WORAUF die Festigkeitsaussage beruht. Ohne das steht ein gruenes
            # structural_ok auch dann da, wenn die FEM gar nicht gelaufen ist —
            # gemessen der Fall in allen drei Alpenpass-Laeufen vom 27.08.
            "structural_basis": ("scheibe" if _axial_lauf
                                 else "fem" if fem_r.get("max_von_mises_MPa")
                                 else "analytisch"),
            # Die Magnetfliehkraft im summary — daran haengen Steckbrief,
            # Bericht, Ergebnisreiter und ema_db auf einmal (dasselbe Argument
            # wie bei der Saettigung und den drei Zahlen der Scheibe).
            **({"magnet_kraft_je_pol_kN":
                    (results.get("magnetlast") or {}).get("kraft_je_pol_kN"),
                "magnet_steg_sigma_MPa":
                    ((results.get("magnetlast") or {}).get("steg") or {})
                    .get("sigma_steg_MPa"),
                "magnet_steg_sigma_ueberlagert_MPa":
                    ((results.get("magnetlast") or {}).get("steg") or {})
                    .get("sigma_ueberlagert_MPa"),
                "magnet_steg_sf":
                    ((results.get("magnetlast") or {}).get("steg") or {})
                    .get("sf_ueberlagert"),
                } if results.get("magnetlast") else {}),
            # ⊙ Die drei Zahlen der Scheibe im summary — denn daran haengen
            # Steckbrief, Bericht, Ergebnisreiter und `ema_db` auf einmal; ein
            # Kennwert, der nur in `results["axial_struktur"]` steht, ist fuer
            # sie alle nicht da (dasselbe Argument wie bei der Saettigung).
            **({"axial_w_max_um": round(
                    ((results.get("axial_struktur") or {}).get("w_bei_t_ist_m")
                     or (results.get("axial_struktur") or {})
                     .get("ruecken", {}).get("w_bei_t_soll_m") or 0.0) * 1e6, 1),
                "axial_w_anteil_spalt": round(
                    ((results.get("axial_struktur") or {}).get("w_anteil_spalt_ist")
                     or (results.get("axial_struktur") or {})
                     .get("ruecken", {}).get("w_anteil_spalt") or 0.0), 4),
                "axial_anzug_kPa": round(
                    (results.get("axial_struktur") or {})
                    .get("anzug", {}).get("sigma_n_pa", 0.0) / 1e3, 1),
                "axial_magnetkraft_kN": round(
                    (results.get("axial_struktur") or {})
                    .get("bandage", {}).get("kraft_gesamt_N", 0.0) / 1e3, 2),
                "axial_klebescher_MPa": round(
                    (results.get("axial_struktur") or {})
                    .get("bandage", {}).get("klebescherspannung_pa", 0.0) / 1e6, 3),
                "axial_ruecken_bindet": (results.get("axial_struktur") or {})
                    .get("ruecken", {}).get("bindet"),
                # Das URTEIL gehoert dazu, nicht nur die Spannung: wer eine
                # zulaessige Scherspannung eingetragen hat, soll es in
                # `sicherheit` und im Steckbrief wiederfinden und nicht dort
                # lesen, es fehle eine Angabe, die er gerade gemacht hat.
                # `None` = keine Angabe, also ausdruecklich kein Urteil.
                "axial_klebung_haelt": (results.get("axial_struktur") or {})
                    .get("bandage", {}).get("klebung_haelt"),
                "axial_klebe_zul_MPa": (results.get("axial_struktur") or {})
                    .get("bandage", {}).get("klebe_zul_mpa"),
               } if results.get("axial_struktur") else {}),
            "safety_factor_fem": fem_r.get("safety_factor"),
            "fem_rpm":         fem_r.get("rpm"),
            "fem_sigma_vm_MPa": fem_r.get("max_von_mises_MPa"),
            "rotor_lam":       mat["label"],
            "stator_lam":      st_mat["label"],
            "hairpin":         hp_mat["label"],
            "magnet":          mag["label"],
            "mass_g":          (results.get("geometry") or {}).get("mass_g"),
            "fill_factor":     fill_factor,
            "P_fe_W_est":      round(P_fe_W, 1),
            "T_winding_C":     ss.get("T_winding"),
            "T_magnet_C":      ss.get("T_magnet"),
            "T_housing_C":     ss.get("T_housing"),
            "P_total_W":       losses_summary.get("P_total"),
            "cooling":         therm_summary.get("cooling_label", ""),
            "htc_source":      (results.get("thermal") or {}).get("htc_source", "preset"),
            "htc_oil_Wm2K":    (results.get("thermal") or {}).get("htc_oil_Wm2K"),
            "cycle_kWh100km":  (results.get("drivecycle") or {}).get("E_per_100km_kWh"),
            "cycle_eta":       (results.get("drivecycle") or {}).get("eta_drive"),
            "cycle_name":      (results.get("drivecycle") or {}).get("cycle_name", ""),
            "vollast_kWh100km":(results.get("drivecycle_vollast") or {}).get("E_per_100km_kWh"),
            "vollast_eta":     (results.get("drivecycle_vollast") or {}).get("eta_drive"),
            "anhaenger_kWh100km":(results.get("drivecycle_anhaenger") or {}).get("E_per_100km_kWh"),
            "anhaenger_T_max_Nm":(results.get("drivecycle_anhaenger") or {}).get("T_max"),
        }
        results["manual"] = {
            "fcstd_path":  fcstd,
            "step_path":   results.get("step_path", ""),
            "open_cmd":    f"cd ~/freecad_1.1_quellcode && pixi run freecad-release \"{fcstd}\"",
        }
        results["project"] = {
            "id":         os.path.basename(proj),
            "dir":        proj,
            "n_frames":   len(frames),
        }

        # ── Persist project metadata + results to disk ───────────────────────
        try:
            meta = {
                "label":      data.get("project_name", "") or os.path.basename(proj),
                "created":    datetime.datetime.now().isoformat(timespec="seconds"),
                "rpm_range":  f"{int(rpm_from)}–{int(rpm_to)} U/min",
                "rpm_step":   int(rpm_step),
                "n_frames":   len(frames),
                "frames_per_rpm": n_frames,
                "materials":  {"rotor": mat["label"], "stator": st_mat["label"],
                               "hairpin": hp_mat["label"], "magnet": mag["label"]},
                "geom":       geom,
                "axial_len":  axial,
                "load_nm":    load_nm,
                "cooling":    cooling,
                "T_ambient":  T_ambient,
                "rpm_thermal": rpm_thermal,
                # KI-Auslegungs-Pfad: Aufgabe/Begründung/Quelle für das Trainingsfile
                # (fehlen bei Hand-Entwürfen → "hand").
                "design_brief":     data.get("design_brief", ""),
                "design_rationale": data.get("design_rationale", ""),
                "design_source":    data.get("design_source", "hand"),
                # Full input payload for "Projekt aus Vorlage erstellen" — lets the
                # form be repopulated exactly (minus the one-shot CSV upload).
                "payload":    {k: v for k, v in data.items() if k != "cycle_csv"},
            }
            # ATOMAR, wie ``project.json`` es seit jeher wird (tmp + os.replace).
            # Vorher ein blankes open(...,"w"): ``results.json`` ist bei einem
            # gerechneten Lauf gemessen bis 1,7 MB gross, und ein Abbruch
            # mittendrin (Neustart, voller Datentraeger) liess eine
            # ABGESCHNITTENE Datei liegen. Die ist schlimmer als gar keine --
            # jeder Leser hier faengt `json.load` weich ab und meldet dann
            # „nichts gerechnet" ueber einen Lauf, der gerechnet hat.
            _json_atomar(os.path.join(proj, "meta.json"), meta)
            _json_atomar(os.path.join(proj, "results.json"), results)
            _log(state, f"💾 Projekt gespeichert: {proj}", 99)
            # Rechnungsdatenbank nachfuehren. Weich: sie ist ein INDEX ueber
            # results.json und laesst sich jederzeit neu aufbauen ('cae_cli.py db
            # import'), also darf ein Fehler hier den Lauf nie scheitern lassen —
            # die maßgeblichen Daten liegen zwei Zeilen darueber bereits auf der Platte.
            try:
                import ema_db as _db
                _conn = _db.oeffne()
                _db.importiere_projekt(_conn, proj)
                _conn.close()
                _log(state, "🗃 Rechnungsdatenbank nachgefuehrt", 99)
            except Exception as _dbe:                        # noqa: BLE001
                _log(state, f"⚠ Rechnungsdatenbank nicht nachgefuehrt ({_dbe})", 99)
            # Fortlaufendes LLM-Trainingsfile: eine JSONL-Zeile je Berechnung
            # (Geometrie/Material → Kennwerte). Label "gut/schlecht" wird später
            # im Ergebnis-Tab gesetzt. Upsert per Projekt-ID (kein Duplikat beim
            # Nachrechnen). Soft — ein Fehler darf die Analyse nie abbrechen.
            try:
                import ema_training
                # Vom Nutzer korrigiertes/bestätigtes gut-schlecht-Urteil aus dem
                # Designer (KI-Varianten-Liste) → als MANUELLES Label übernehmen
                # (label_source="user"), sonst None (KI-Entwürfe werden in upsert
                # heuristisch vorsortiert, Hand-Entwürfe bleiben unbewertet).
                _dl = data.get("design_label")
                _dl = _dl if _dl in ("gut", "schlecht") else None
                ema_training.upsert(os.path.basename(proj), meta, results,
                                    label=_dl, project_dir=proj)
                _log(state, "📚 Trainingsdatensatz aktualisiert", 99)
            except Exception as _te:
                _log(state, f"⚠ Trainingsfile nicht geschrieben: {_te}", 99)
            # Projektakte fortschreiben: Evolutionsstufe anhängen (Eingabe-Diff +
            # Kennzahlen) und Datenblatt/Assets/Status aktualisieren. Die Action
            # unterscheidet Voll-/Teil-Lauf bzw. KI-Entwurf. Soft — Akte darf den
            # Lauf nie abbrechen.
            try:
                import ema_projekt
                if partial:
                    _action = "recompute:" + ",".join(sorted(stages))
                elif meta.get("design_source") == "ki":
                    _action = "design_ai"
                else:
                    _action = "analyse"
                ema_projekt.record_run(proj, os.path.basename(proj), meta, results,
                                       action=_action,
                                       note=str(data.get("evolution_note", "") or ""))
            except Exception as _ae:
                _log(state, f"⚠ Projektakte nicht geschrieben: {_ae}", 99)
        except Exception as _pe:
            _log(state, f"⚠ Projekt-Speichern fehlgeschlagen: {_pe}", 99)

        state["results"] = results
        state["status"]  = "done"
        _rpm_satz = (f"max. sicher: {max_safe_rpm:.0f} U/min" if max_safe_rpm
                     else "max. sichere Drehzahl: nicht gerechnet")
        _log(state,
             f"✅ Analyse abgeschlossen — "
             f"B_gap={perf['B_gap_T']:.3f} T, " + _rpm_satz, 100)

    except Exception as e:
        import traceback
        _log(state, f"❌ FEHLER: {e}\n{traceback.format_exc()[:600]}")
        state["status"] = "error"
    finally:
        ema_analysis.Br_NdFeB = _orig_Br
        ema_analysis.MU_R_MAG = _orig_mu
        ema_analysis.clear_lu_cache()   # free the LU factorisations for this run
