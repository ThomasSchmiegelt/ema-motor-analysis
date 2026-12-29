"""Sicherheitskriterien eines gerechneten Laufs — deterministisch, an einer Stelle.

Warum
-----

Die Pipeline **meldet** ihre Grenzwertverletzungen im Laufprotokoll, aber sie
haelt den Lauf nicht an, und das Ergebnis traegt sie nur verstreut: die
stationaeren Temperaturen in ``summary``, die je Zyklus in
``drivecycle*.thermal``, die Festigkeit in ``summary.safety_factor_fem`` — und ob
ueberhaupt eine FEM lief, steht in ``structural_basis``. Wer den Lauf nur ansieht,
liest „✅ Analyse abgeschlossen" und uebersieht darueber, dass der Magnet im
Zyklus 210 °C erreicht, wo 80 °C die Grenze waeren.

Dieses Modul zieht die Kriterien zusammen und faellt ein **hartes** Urteil:
bestanden oder nicht, je Kriterium mit Wert, Grenze und Herkunft.

Zwei Dinge, die hier anders sind als in der frueheren verstreuten Logik
-----------------------------------------------------------------------

* **Die Magnetgrenze kommt aus der Werkstofftabelle**, nicht aus einer festen
  Zahl. ``ema_report._variant_verdict`` prueft(e) gegen 150 °C — fuer NdFeB N35
  liegt die Dauergrenze aber bei **80 °C** (``ema_pipeline.MAGNETS``), und genau
  davor warnt die Thermikstufe auch. Ein Lauf mit 118 °C Magnettemperatur waere
  in der Berichtstabelle als „einsetzbar" durchgegangen, waehrend das
  Laufprotokoll daneben „irreversible Entmagnetisierung" schrieb.
* **Eine fehlende FEM ist ein eigener Befund**, kein bestandenes Kriterium.
  ``safety_factor_fem = null`` heisst nicht „sicher", sondern „nicht gerechnet";
  die Festigkeitsaussage ruht dann allein auf der analytischen Ringformel, die
  die Spannungsspitzen an den duennen Stegen ueber den Magnettaschen nicht kennt.
"""

from __future__ import annotations

# Isolierstoffklasse H — dieselbe Grenze, die ``ema_thermal`` im Laufprotokoll
# nennt. Eine zweite Zahl an dieser Stelle waere eine zweite Wahrheit.
ISOLIERKLASSE_C = 180.0
WICKLUNG_SPITZE_C = 200.0
SF_ZIEL = 1.5          # geforderter Sicherheitsfaktor
SF_VERSAGEN = 1.0      # darunter fliesst der Rotor

#: ⊙ Zulaessige Durchbiegung der Laeuferscheibe als Anteil des Luftspalts.
#: GEHOLT aus ``ema_axial.W_ZUL_ANTEIL`` und nicht abgeschrieben -- dort steht
#: die Begruendung (bei 10 % Versatz bleiben 41 % einer Spaltkraft als
#: destabilisierender Restschub stehen), und zwei Zahlen fuer dieselbe Grenze
#: sind eine zu viel. Faellt der Import aus, gilt der dort dokumentierte Wert.
try:                                                             # pragma: no cover
    from ema_axial import W_ZUL_ANTEIL
except Exception:                                                # noqa: BLE001
    W_ZUL_ANTEIL = 0.10


def _k(name, ok, text, wert=None, grenze=None, einheit="", schwere="verletzt",
       quelle=""):
    return {"name": name, "ok": bool(ok), "text": text, "wert": wert,
            "grenze": grenze, "einheit": einheit,
            "schwere": ("" if ok else schwere), "quelle": quelle}


def _magnetgrenze(magnet: str) -> tuple:
    """(Grenztemperatur, Bezeichnung) aus der Werkstofftabelle.

    Nimmt den Schluessel (``ndfeb_n35``) ODER die Bezeichnung (``NdFeB N35``):
    der Payload fuehrt den Schluessel, die Kennwertzeile des Vergleichsberichts
    die Bezeichnung. Ist beides unbekannt, gilt der strengste Wert der Tabelle —
    lieber ein Fehlalarm als eine uebersehene Entmagnetisierung.
    """
    try:
        from ema_pipeline import MAGNETS
    except Exception:                                        # noqa: BLE001
        return 80.0, str(magnet)
    m = MAGNETS.get(str(magnet))
    if m is None:
        m = next((v for v in MAGNETS.values()
                  if v["label"].lower() == str(magnet).strip().lower()), None)
    if m is None:
        m = min(MAGNETS.values(), key=lambda v: v["T_op_max"])
        return float(m["T_op_max"]), f"{m['label']} (Werkstoff unbekannt, konservativ)"
    return float(m["T_op_max"]), str(m["label"])


def _zyklus_temperaturen(results: dict) -> list:
    """Je Fahrzyklus die Dauer- und Spitzentemperaturen, sofern gerechnet."""
    aus = []
    for key, res in (results or {}).items():
        if not key.startswith("drivecycle") or not isinstance(res, dict):
            continue
        th = res.get("thermal") or {}
        avg, peak = th.get("avg") or {}, th.get("peak") or {}
        if not avg and not peak:
            continue
        aus.append({"zyklus": res.get("cycle_name") or key,
                    "T_w_dauer": avg.get("T_winding"), "T_m_dauer": avg.get("T_magnet"),
                    "T_w_peak": peak.get("T_winding"), "T_m_peak": peak.get("T_magnet")})
    return aus


def _zyklus_drehzahlen(results: dict) -> list:
    """Je Fahrzyklus die geforderte Hoechstdrehzahl samt Uebersetzung.

    Das Kriterium ``drehzahl`` prueft die vom Menschen EINGETRAGENE Betriebs-
    hoechstdrehzahl (``payload.rpm_to``). Was ein Fahrzyklus wirklich verlangt,
    stand dort nie: ``rpm_motor = v/(2*pi*r_rad) * i``, und die Uebersetzung ist
    ein freies Zahlenfeld ohne jede Pruefung (gemessen 80 bei einer Maske, die
    selbst ``max="20"`` sagt). Siehe BEFUNDE.md, 15.09.2026.
    """
    aus = []
    for key, res in (results or {}).items():
        if not key.startswith("drivecycle") or not isinstance(res, dict):
            continue
        n = res.get("rpm_max")
        if not isinstance(n, (int, float)) or n <= 0:
            continue
        veh = res.get("vehicle") or {}
        aus.append({"zyklus": res.get("cycle_name") or key, "rpm_max": float(n),
                    "i": veh.get("gear_ratio"), "r_rad": veh.get("r_wheel_m")})
    return aus


def _groesstes(werte):
    """Groesster Wert samt seiner Herkunft — ``(wert, woher)``, sonst (None, '')."""
    gefiltert = [(v, w) for v, w in werte if isinstance(v, (int, float))]
    if not gefiltert:
        return None, ""
    return max(gefiltert, key=lambda x: x[0])


def beurteile(row: dict) -> dict:
    """Die drei geteilten Kriterien auf einer FLACHEN Kennwertzeile.

    Von ``pruefen`` und von ``ema_report._variant_verdict`` benutzt, damit
    Bericht und Werkzeug nicht zwei verschiedene Urteile faellen.
    """
    warn, ok = [], True
    sf = row.get("safety_factor_fem")
    if isinstance(sf, (int, float)):
        if sf < SF_VERSAGEN:
            warn.append(f"MECHANISCHES VERSAGEN: FEM-Sicherheitsfaktor {sf:.2f} < "
                        f"{SF_VERSAGEN:.0f} (Rotor fliesst/berstet)")
            ok = False
        elif sf < SF_ZIEL:
            warn.append(f"Festigkeit unzureichend: FEM-Sicherheitsfaktor {sf:.2f} "
                        f"< {SF_ZIEL:.1f}")
            ok = False
    grenze, label = _magnetgrenze(row.get("magnet_key") or row.get("magnet") or "")
    tm = row.get("T_magnet_C")
    if isinstance(tm, (int, float)) and tm > grenze:
        warn.append(f"Magnettemperatur {tm:.0f} °C > Dauergrenze {grenze:.0f} °C "
                    f"({label}) — irreversible Entmagnetisierung")
        ok = False
    tw = row.get("T_winding_C")
    if isinstance(tw, (int, float)) and tw > ISOLIERKLASSE_C:
        warn.append(f"Wicklungstemperatur {tw:.0f} °C > {ISOLIERKLASSE_C:.0f} °C "
                    f"(Isolierklasse H)")
        ok = False
    return {"empfohlen": ok, "warnungen": warn}


def pruefen(results: dict, meta: dict | None = None) -> dict:
    """Alle Kriterien gegen einen gerechneten Lauf."""
    results = results or {}
    s = results.get("summary") or {}
    payload = (meta or {}).get("payload") or {}
    krit = []

    # ── Festigkeit ───────────────────────────────────────────────────────────
    sf = s.get("safety_factor_fem")
    _sf_quelle = "summary.safety_factor_fem"
    if not isinstance(sf, (int, float)):
        _sf_fb = (results.get("structural_fem") or {}).get("safety_factor")
        if isinstance(_sf_fb, (int, float)):
            sf = _sf_fb
            _sf_quelle = "structural_fem.safety_factor"
    basis = s.get("structural_basis") or ""
    if isinstance(sf, (int, float)):
        if sf < SF_VERSAGEN:
            krit.append(_k("festigkeit", False,
                           f"FEM-Sicherheitsfaktor {sf:.2f} — der Rotor fliesst bei "
                           f"{s.get('fem_rpm', '?')} U/min", sf, SF_VERSAGEN,
                           schwere="versagen", quelle=_sf_quelle))
        else:
            krit.append(_k("festigkeit", sf >= SF_ZIEL,
                           f"FEM-Sicherheitsfaktor {sf:.2f} (gefordert {SF_ZIEL:.1f})",
                           sf, SF_ZIEL, quelle=_sf_quelle))
    elif basis == "scheibe":
        # ⊙ Die SCHEIBE hat keine Struktur-FEM und braucht auch keine: ihre
        # beiden Lasten sind andere (axialer Anzug -> Durchbiegung,
        # Fliehkraft IN der Scheibenebene), und beide sind gerechnet. Der
        # Satz darueber -- „ruht auf der Ringformel, die die Spannungsspitzen
        # an den Stegen ueber den Magnettaschen nicht kennt" -- waere hier
        # Wort fuer Wort falsch: es gibt weder Ringformel noch Magnettaschen
        # noch Stege. Gemeldet wird deshalb, was WIRKLICH offen ist.
        anteil = s.get("axial_w_anteil_spalt")
        if isinstance(anteil, (int, float)) and anteil > 0:
            krit.append(_k("durchbiegung", anteil <= W_ZUL_ANTEIL,
                           f"Die Laeuferscheibe biegt sich unter dem axialen Anzug "
                           f"({s.get('axial_anzug_kPa', '?')} kPa) um "
                           f"{s.get('axial_w_max_um', '?')} um = "
                           f"{anteil * 100:.1f} % des Luftspalts "
                           f"(zulaessig {W_ZUL_ANTEIL * 100:.0f} %)",
                           anteil, W_ZUL_ANTEIL,
                           quelle="summary.axial_w_anteil_spalt"))
        krit.append(_k("festigkeit", False,
                       "Axialfluss: die Scheibe traegt keine Struktur-FEM, und ihre "
                       "beiden eigenen Lasten SIND gerechnet (Anzug/Durchbiegung "
                       "ueber die Kreisringplatte, Magnetfliehkraft in der "
                       "Scheibenebene). Offen bleibt die Fliehkraftspannung des "
                       "Blechs gegen seine Streckgrenze — die rechnet hier niemand",
                       None, SF_ZIEL, schwere="hinweis",
                       quelle="summary.structural_basis"))
        tau = s.get("axial_klebescher_MPa")
        haelt, zul = s.get("axial_klebung_haelt"), s.get("axial_klebe_zul_MPa")
        if isinstance(tau, (int, float)) and tau > 0:
            # Mit Angabe ist es ein echtes Kriterium, ohne Angabe ein Hinweis.
            # Beides „magnethaltung" zu nennen und gleich zu behandeln waere
            # genau die Verwechslung, gegen die `ema_sicherheit` seine Schweren
            # fuehrt: eine fehlende Angabe ist kein bestandener Nachweis.
            if haelt is not None and zul:
                krit.append(_k("magnethaltung", bool(haelt),
                               f"Die Magnete einer Scheibe ziehen mit "
                               f"{s.get('axial_magnetkraft_kN', '?')} kN IN der "
                               f"Scheibenebene, wo kein Blechsteg steht; die Klebung "
                               f"traegt dabei {tau:.2f} MPa gegen {zul:.1f} MPa "
                               f"zulaessig",
                               tau, float(zul), "MPa",
                               quelle="summary.axial_klebung_haelt"))
            else:
                krit.append(_k("magnethaltung", False,
                               f"In der Scheibenebene haelt den Sektormagneten KEIN "
                               f"Blechsteg: {s.get('axial_magnetkraft_kN', '?')} kN "
                               f"ziehen nach aussen, die Klebung traegt dabei "
                               f"{tau:.2f} MPa Scherspannung. Ob das haelt, sagt erst "
                               f"eine zulaessige Spannung — `axialKlebeZulMpa` bzw. "
                               f"`axialBandageZulMpa`; eine Werkstofftabelle dafuer "
                               f"hat dieses Werkzeug nicht",
                               tau, None, "MPa", schwere="hinweis",
                               quelle="summary.axial_klebescher_MPa"))
    else:
        krit.append(_k("festigkeit", False,
                       f"KEINE Struktur-FEM gerechnet (Basis: {basis or 'unbekannt'}) — "
                       f"die Festigkeitsaussage ruht auf der Ringformel, die die "
                       f"Spannungsspitzen an den Stegen ueber den Magnettaschen nicht "
                       f"kennt", None, SF_ZIEL, schwere="hinweis",
                       quelle="summary.structural_basis"))

    # ── Der MAGNET selbst ────────────────────────────────────────────────────
    #
    # Nur der Mehrkoerperlauf (`struct_solver="kontakt"`) liefert das: dort ist
    # der Magnet ein gerechneter Koerper und kein Ersatzlastvektor. Geprueft
    # wird die groesste HauptZUGspannung und NICHT die Vergleichsspannung --
    # ein gesinterter Magnet ist sproede und traegt auf Druck rund das
    # Dreizehnfache dessen, was er auf Zug traegt; von Mises ist das Kriterium
    # eines zaehen Werkstoffs und waere hier das falsche.
    _fem = results.get("structural_fem") or {}
    _mag = _fem.get("magnet") or {}
    _sfz = _mag.get("sf_zug_p99")
    # In WELCHER Dimension gerechnet wurde. Die beiden Wege unterscheiden sich
    # am Magneten gemessen um mehr als Faktor 2 (raeumlich 7,2 gegen eben 16,5
    # MPa Hauptzug P99) -- und der raeumliche Wert ist der optimistischere,
    # weil sein Netz den Magnetkoerper kaum aufloest. Ohne diese Angabe liest
    # sich die eine Zahl wie die andere.
    _dim = {"eben": " [EBEN gerechnet]",
            "raeumlich": " [raeumlich gerechnet]"}.get(_fem.get("modell"), "")
    if isinstance(_sfz, (int, float)):
        krit.append(_k("magnetbruch", _sfz >= SF_ZIEL,
                       f"{_mag.get('werkstoff', 'Magnet')}{_dim}: groesste "
                       f"Hauptzugspannung {_mag.get('hauptzug_p99_MPa', '?')} MPa "
                       f"(P99, Spitze {_mag.get('hauptzug_max_MPa', '?')}) gegen "
                       f"{_mag.get('zug_grenze_MPa', '?')} MPa Zugfestigkeit — "
                       f"sproeder Werkstoff, massgebend ist der ZUG. Die "
                       f"Festigkeit ist eine Literaturannahme der Werkstoffklasse "
                       f"(MAGNETS[...]['mech_beleg'] = "
                       f"'{_mag.get('beleg', '?')}')",
                       _sfz, SF_ZIEL,
                       schwere=("versagen" if _sfz < SF_VERSAGEN else "verletzt"),
                       quelle="structural_fem.magnet.sf_zug_p99"))

    # ── Der Blechsteg unter der Magnetfliehkraft ─────────────────────────────
    #
    # Eigenes Kriterium und nicht Teil von `festigkeit`: das FEM-Tor stellt auf
    # die Vergleichsspannung im ganzen Blech, hier geht es um die EINE Stelle,
    # an der ein Versagen die Magnete freisetzt. Und es ist ausdruecklich ein
    # RICHTWERT (Mittelwert ueber einen angenommenen Stegquerschnitt, keine
    # Spitzenspannung), deshalb unterhalb der Fliessgrenze nur ein `hinweis`:
    # eine harte Absage auf eine Zahl mit Annahme waere eine Ueberforderung des
    # Richtwerts. Faellt er UNTER 1,0, hilft keine Annahme mehr -- dann steht
    # schon der Mittelwert ueber der Fliessgrenze.
    _steg = (results.get("magnetlast") or {}).get("steg") or {}
    _sfs = _steg.get("sf_ueberlagert")
    if _steg.get("steg_traegt") and isinstance(_sfs, (int, float)):
        _ml = results.get("magnetlast") or {}
        _txt = (f"Der Blechsteg haelt {_ml.get('kraft_je_pol_kN', '?')} kN je Pol "
                f"Magnetfliehkraft bei {_steg.get('s_rand_mm', '?')} mm Randsteg: "
                f"{_steg.get('sigma_steg_MPa', '?')} MPa daraus plus "
                f"{_steg.get('sigma_ring_MPa', '?')} MPa Ringspannung = "
                f"{_steg.get('sigma_ueberlagert_MPa', '?')} MPa gegen "
                f"{_steg.get('yield_mpa', '?')} MPa Fliessgrenze (Richtwert, "
                f"bindend ist die FEM)")
        krit.append(_k("magnetsteg", _sfs >= SF_ZIEL, _txt, _sfs, SF_ZIEL,
                       schwere=("versagen" if _sfs < SF_VERSAGEN else "hinweis"),
                       quelle="magnetlast.steg.sf_ueberlagert"))

    # ── Drehzahlreserve ──────────────────────────────────────────────────────
    msr, rpm_to = s.get("max_safe_rpm"), payload.get("rpm_to")
    if isinstance(msr, (int, float)) and isinstance(rpm_to, (int, float)):
        krit.append(_k("drehzahl", msr >= rpm_to,
                       f"sichere Drehzahl {msr:.0f} 1/min gegen Betriebsmaximum "
                       f"{rpm_to:.0f} 1/min", msr, rpm_to, "1/min",
                       quelle="summary.max_safe_rpm"))

    # ── Berstdrehzahl (optional explizit oder als 1,2 × rpm_to pruefbar) ─────
    rpm_burst = payload.get("rpm_burst")
    if isinstance(rpm_burst, (int, float)) and rpm_burst > 0:
        if isinstance(msr, (int, float)) and msr > 0:
            ok_b = msr >= rpm_burst
            krit.append(_k("berstdrehzahl", ok_b,
                           f"sichere Drehzahl {msr:.0f} 1/min gegen geforderte "
                           f"Berstdrehzahl {rpm_burst:.0f} 1/min"
                           + ("" if ok_b else " — Rotorwerkstoff pruefen (z. B. steel_42crmo4) "
                              "oder Betriebs-rpm_to / Rotor-OD absenken"),
                           msr, float(rpm_burst), "1/min",
                           schwere=("verletzt" if not ok_b else "hinweis"),
                           quelle="summary.max_safe_rpm / payload.rpm_burst"))
        elif isinstance(rpm_to, (int, float)) and rpm_to > rpm_burst:
            krit.append(_k("berstdrehzahl", False,
                           f"Betriebsmaximum {rpm_to:.0f} 1/min liegt UEBER der "
                           f"Berstdrehzahl {rpm_burst:.0f} 1/min",
                           float(rpm_to), float(rpm_burst), "1/min",
                           schwere="versagen",
                           quelle="payload.rpm_to / payload.rpm_burst"))

    # ── Drehzahl, die der Fahrzyklus WIRKLICH verlangt ───────────────────────
    if isinstance(msr, (int, float)) and msr > 0:
        zdn = _zyklus_drehzahlen(results)
        if zdn:
            schlimmster = max(zdn, key=lambda z: z["rpm_max"])
            n_ist = schlimmster["rpm_max"]
            txt = (f"{schlimmster['zyklus']} verlangt {n_ist:.0f} 1/min gegen "
                   f"sichere {msr:.0f} 1/min")
            if n_ist > msr and isinstance(schlimmster.get("i"), (int, float)) \
                    and schlimmster["i"] > 0:
                txt += (f" — Uebersetzung {schlimmster['i']:.1f}, zulaessig waere "
                        f"hoechstens {schlimmster['i'] * msr / n_ist:.1f}")
            krit.append(_k("zyklusdrehzahl", n_ist <= msr, txt, n_ist, msr, "1/min",
                           quelle="drivecycle*.rpm_max / summary.max_safe_rpm"))

    # ── Temperaturen: stationaer UND in jedem gerechneten Zyklus ─────────────
    grenze, label = _magnetgrenze(payload.get("magnet") or "")
    zyk = _zyklus_temperaturen(results)
    tm, woher_m = _groesstes([(s.get("T_magnet_C"), "Auslegungspunkt")] +
                             [(z["T_m_dauer"], f"{z['zyklus']} (Dauer)") for z in zyk])
    if tm is not None:
        krit.append(_k("magnet_dauer", tm <= grenze,
                       f"Magnettemperatur {tm:.0f} °C ({woher_m}) gegen Dauergrenze "
                       f"{grenze:.0f} °C ({label})", tm, grenze, "°C",
                       quelle="thermal/drivecycle*.thermal.avg"))
    tmp, woher_mp = _groesstes([(z["T_m_peak"], z["zyklus"]) for z in zyk])
    if tmp is not None:
        krit.append(_k("magnet_spitze", tmp <= grenze,
                       f"Magnet-Spitzentemperatur {tmp:.0f} °C ({woher_mp}) gegen "
                       f"{grenze:.0f} °C — teilweise irreversibel", tmp, grenze, "°C",
                       quelle="drivecycle*.thermal.peak"))
    tw, woher_w = _groesstes([(s.get("T_winding_C"), "Auslegungspunkt")] +
                             [(z["T_w_dauer"], f"{z['zyklus']} (Dauer)") for z in zyk])
    if tw is not None:
        krit.append(_k("wicklung_dauer", tw <= ISOLIERKLASSE_C,
                       f"Wicklungstemperatur {tw:.0f} °C ({woher_w}) gegen "
                       f"{ISOLIERKLASSE_C:.0f} °C (Isolierklasse H)",
                       tw, ISOLIERKLASSE_C, "°C", quelle="thermal.steady"))
    twp, woher_wp = _groesstes([(z["T_w_peak"], z["zyklus"]) for z in zyk])
    if twp is not None:
        krit.append(_k("wicklung_spitze", twp <= WICKLUNG_SPITZE_C,
                       f"Wicklungs-Spitzentemperatur {twp:.0f} °C ({woher_wp}) gegen "
                       f"{WICKLUNG_SPITZE_C:.0f} °C", twp, WICKLUNG_SPITZE_C, "°C",
                       quelle="drivecycle*.thermal.peak"))

    # ── Saettigung: was das Eisen tragen muss ────────────────────────────────
    #
    # Die vierte Auslegungsgrenze, und bis zum 13.09.2026 die einzige, die hier
    # gar nicht vorkam. Sie wird NICHT aus dem Feldbild gelesen -- |B| im
    # Statoreisen streut dort ueber N = 300...800 um 56...73 % (s. BEFUNDE.md) --,
    # sondern ueber die Flusserhaltung aus ``B_gap``, der aufloesungsunabhaengigen
    # Groesse dieser Kette.
    #
    # Gerechnet wird der ANGEFORDERTE Betriebspunkt des Laufs, nicht der
    # Leerlauf: unter Last traegt der Zahn Magnet- UND Ankerfluss, und das ist
    # der Fall, um den es geht.
    try:
        import ema_analysis
        import ema_saettigung
        geom = payload.get("geom") or {}
        b_gap = (s.get("B_gap_T") or
                 ((results.get("em") or {}).get("performance") or {}).get("B_gap_T"))
        if geom and b_gap:
            axial = float(payload.get("axial_len") or geom.get("axialLen") or 80.0)
            rpm = float(payload.get("rpm_to") or payload.get("rpm_from") or 0.0)
            last = float(payload.get("load_nm") or 0.0)
            iq = id_ = 0.0
            if rpm > 0 and last > 0:
                iq, id_ = ema_analysis.estimate_dq_currents(
                    geom, rpm, last, b_gap_t=float(b_gap),
                    rpm_base=float(payload.get("rpm_from") or rpm))
            _lam = payload.get("stator_lam") or "m270_35a"
            sa = ema_saettigung.bewerten(geom, axial, float(b_gap), iq, id_, _lam)
            # Der Rotorsteg bekommt KEIN eigenes Saettigungskriterium -- er ist
            # planmaessig gesaettigt, das ist sein Zweck. Gemeldet wird nur der
            # eine Fall, in dem die angenommene Stegstreuung physikalisch NICHT
            # durch ihn passt: dann sind B_gap und Kt zu niedrig, und das ist
            # eine Aussage ueber das MODELL, nicht ueber die Auslegung.
            _st = sa.get("steg") or {}
            if _st.get("ok") and _st.get("annahme_unmoeglich"):
                krit.append(_k(
                    "stegstreuung", False,
                    f"Der Steg ({_st['steg_mm']:.2f} mm) laesst hoechstens "
                    f"{_st['streuanteil_hoechstens'] * 100:.1f} % Streuung durch, "
                    f"das Modell nimmt "
                    f"{(1 - _st['k_leak_steg_angenommen']) * 100:.1f} % an — "
                    f"B_gap und Kt sind damit ZU NIEDRIG (s. BEFUNDE.md)",
                    _st["k_leak_steg_angenommen"], _st["k_leak_steg_mindestens"],
                    "", schwere="hinweis",
                    quelle="ema_saettigung.rotorsteg (Flusserhaltung)"))
            krit.append(_k(
                "saettigung", not sa["gesaettigt"],
                f"{sa['engstelle'].upper()} bei {sa['wert_T']:.2f} T gegen "
                f"{sa['B_sat_T']:.2f} T ({sa['blech']}) — "
                f"{sa['ausnutzung'] * 100:.0f} % ausgenutzt"
                + ("; das lineare Modell verlangt vom Eisen mehr, als es hergibt "
                   "— Kt, Moment und Leistung sind hier zu optimistisch"
                   if sa["gesaettigt"] else ""),
                sa["wert_T"], sa["B_sat_T"], "T",
                # KEIN Versagen: die Maschine bleibt nicht stehen, sie liefert
                # weniger Moment als gerechnet. Das ist ein anderer Befund als
                # ein fliessender Rotor, und er wird auch anders benannt.
                schwere="hinweis",
                quelle="ema_saettigung (Flusserhaltung aus B_gap)"))
    except Exception:                                            # noqa: BLE001
        pass

    # ── Entmagnetisierung durch Ankerrueckwirkung ────────────────────────────
    dem = (results.get("em_advanced") or {}).get("demag") or {}
    if dem:
        risk = bool(dem.get("risk"))
        krit.append(_k("entmagnetisierung", not risk,
                       f"Arbeitspunkt {dem.get('B_operating_T', '?')} T, Abstand zum "
                       f"Knie {dem.get('margin_T', '?')} T bei "
                       f"{dem.get('magnet_temp_C', '?')} °C",
                       dem.get("margin_T"), 0.0, "T", quelle="em_advanced.demag"))

    # ── Rastmoment ──────────────────────────────────────────────────────────
    # Kein Tor mit fester Schranke: ob Rasten stoert, entscheidet der Einsatz. An
    # einer Roboterachse sind 3 % unbrauchbar, an einer Pumpe belanglos. Beanstandet
    # wird deshalb nur, was fuer JEDEN geregelten Antrieb zu grob ist; darunter
    # steht die Stufe als Einordnung da.
    _t_dauer = s.get("T_dauer_Nm") or s.get("T_rated_Nm") or payload.get("load_nm")
    if isinstance(_t_dauer, (int, float)) and _t_dauer > 0:
        try:
            import ema_analysis
            import ema_rastmoment
            _g = {**payload, **(payload.get("geom") or {})}
            _b = ema_rastmoment.bewerte(
                _g, float(s.get("B_gap_T") or ema_analysis._analytical_Bgap(_g)),
                float(payload.get("axial_len") or _g.get("axialLen") or 0.0),
                float(_t_dauer))
        except Exception:                                    # noqa: BLE001
            _b = None
        if _b:
            krit.append(_k(
                "rastmoment", _b["stufe"] != "grob",
                f"Rastmoment {_b['T_rast_Nm']:.3f} Nm = {_b['anteil_pct']:.2f} % von "
                f"{_b['T_nenn_Nm']:.2f} Nm — {_b['stufe']}: {_b['stufe_text']} "
                f"(kgV {_b['ordnung']['n_c']}, "
                + ("nicht geschraegt" if _b["schraegung"]["faktor"] >= 0.999
                   else f"{_b['schraegung']['skew_grad']:.2f}° geschraegt")
                + "). GESCHAETZT, nicht gemessen — s. ema_rastmoment",
                _b["anteil_pct"], ema_rastmoment.BAND_TRAKTION, "%",
                schwere="hinweis" if _b["stufe"] != "grob" else "verletzt",
                quelle="ema_rastmoment.bewerte"))

    # ── Umrichter und Wicklung passen zueinander ────────────────────────────
    # Die Wicklung ist der Umrechnungsschluessel zwischen Klemme und Rechnung: bei
    # fester Geometrie tauscht die Windungszahl Strom gegen Spannung. Wer die
    # Spannung stellt und die Windungszahl stehen laesst, rechnet eine Maschine, die
    # ihren Umrichter entweder nie ausnutzt oder ihn schon im Leerlauf sprengt --
    # beides laeuft klaglos durch und ist an keiner Kennzahl zu sehen.
    _rpm_to = payload.get("rpm_to")
    if isinstance(_rpm_to, (int, float)) and _rpm_to > 0:
        try:
            import ema_analysis
            _g = {**payload, **(payload.get("geom") or {})}
            _u = ema_analysis.umrichter_passt(_g, float(_rpm_to))
        except Exception:                                    # noqa: BLE001
            _u = None
        if _u and _u.get("bezug_fehlt"):
            krit.append(_k("umrichter", False, _u["text"], None, None,
                           schwere="verletzt", quelle="ema_analysis.umrichter_passt"))
        elif _u and "unbestimmt" not in _u and _u["n_quelle"] == "wicklung":
            _a = _u["spannungsausnutzung"]
            krit.append(_k(
                "umrichter", _u["ok"],
                f"Gegen-EMK bei {_rpm_to:.0f} 1/min belegt {_a*100:.0f} % der "
                f"Klemmenspannung ({_u['v_dc_V']:.0f} V bei {_u['n_wdg']} Wdg/Nut)"
                + ("" if _u["ok"] else
                   f" — passend waeren {_u['n_soll']} Wdg/Nut "
                   f"(--set turnsPerSlot={_u['n_soll']}); "
                   + ("die Maschine erreicht diese Drehzahl nicht"
                      if _a > 1.0 else
                      "so bleibt der Umrichter ungenutzt und es fliesst unnoetig Strom")),
                _a, _u["reserve"], quelle="ema_analysis.umrichter_passt"))

    # ── Fahrzyklus und Fahrzeug ─────────────────────────────────────────────
    zyklus = payload.get("cycle")
    fahrzeug = payload.get("vehicle")
    if zyklus is None and fahrzeug is None:
        krit.append(_k("fahrprofil", False,
                       "Weder Fahrzyklus noch Fahrzeug im Payload — gerechnet wurde "
                       "mit der Vorgabe (WLTP + Autobahn-Volllast am 1600-kg-Pkw). "
                       "Das beschreibt ein Auto, unabhaengig von dieser Maschine",
                       None, None, schwere="verletzt", quelle="meta.payload"))
    elif zyklus and zyklus != "off":
        m = (fahrzeug or {}).get("mass_kg")
        # Ein LASTSPIEL hat kein Fahrzeug -- hier stand sonst „Fahrzeug 1600 kg"
        # unter einer Roboterachse, also wieder das Auto, das dieser Zweig
        # eigentlich abstellen soll. Ob es eines ist, sagen die Punkte selbst.
        _ls = (zyklus == "lastspiel"
               or (results.get("drivecycle") or {}).get("art") == "lastspiel")
        krit.append(_k("fahrprofil", True,
                       (f"Lastspiel '{s.get('cycle_name') or zyklus}' — kein Fahrzeug, "
                        f"Drehzahl und Moment der Welle sind vorgegeben") if _ls else
                       f"Zyklus '{s.get('cycle_name') or zyklus}'"
                       + (f", Fahrzeug {m:.0f} kg" if isinstance(m, (int, float))
                          else ", Fahrzeug: Vorgabe (1600 kg Pkw)"),
                       quelle="meta.payload.cycle"))

    # ── Geltungsbereich ─────────────────────────────────────────────────────
    # Kein Tor, sondern ein Hinweis: ausserhalb heisst nicht falsch, sondern
    # "dafuer ist diese Kette nicht geeicht". Er steht hier, weil `sicherheit`
    # der Ort ist, an dem nach jedem Lauf nachgesehen wird -- und weil eine
    # Zahl aus einer fremden Klasse jedes Kriterium darueber mittraegt.
    try:
        import ema_referenz
        for e in ema_referenz.geltung_pruefen(payload.get("geom") or {}, payload):
            # Nur echte Abweichungen. Dass kein Umrichter GESETZT ist, ist der
            # Normalfall dieses Bestandes (die Vorgabe gilt) und gehoert in den
            # Steckbrief, nicht in eine Pruefung, die sonst bei fast jedem
            # Projekt mit Exit 1 endete.
            if e.get("befund") != "ausserhalb":
                continue
            krit.append(_k("geltungsbereich", False,
                           f"{e['feld']}: {e['text']}", None, None,
                           schwere="hinweis", quelle="ema_referenz.GELTUNG"))
    except Exception:                                        # noqa: BLE001
        pass

    verletzt = [x for x in krit if not x["ok"]]
    return {"ok": not verletzt, "kriterien": krit,
            "n_verletzt": len(verletzt),
            "versagen": any(x["schwere"] == "versagen" for x in verletzt)}


def als_text(befund: dict) -> str:
    zeilen = []
    for k in befund["kriterien"]:
        marke = "✓" if k["ok"] else ("✗✗" if k["schwere"] == "versagen"
                                     else "⚠" if k["schwere"] == "hinweis" else "✗")
        zeilen.append(f"  {marke:2} {k['name']:18} {k['text']}")
    kopf = ("BESTANDEN" if befund["ok"]
            else f"{befund['n_verletzt']} Kriterium/Kriterien verletzt"
                 + (" — MECHANISCHES VERSAGEN" if befund["versagen"] else ""))
    return "Sicherheitskriterien: " + kopf + "\n" + "\n".join(zeilen)
