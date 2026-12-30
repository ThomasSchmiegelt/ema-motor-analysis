"""FreeCAD script builders for IPM rotor geometry and structural FEM."""

import math
import json

from ema_topology import magnet_legs, leg_records
import ema_magnetlast
import ema_purge


def build_em_rotor_script(geom: dict, axial_len: float, save_path: str) -> str:
    """Return FreeCAD Python code that creates IPM rotor with magnet pockets."""
    R_rot = geom["rotorOD"] / 2
    R_shaft = geom["shaftD"] / 2
    poles = int(geom["p"]) * 2

    # Magnet placement from the single source of truth (ema_topology).
    legs, _meta = magnet_legs(geom)
    recs_json = json.dumps(leg_records(legs))

    tol = 0.4   # pocket oversize for clean cut

    return f"""\
import FreeCAD as App
import Part
import math
import json as _json

doc = App.newDocument("Rotor")

R_rot    = {R_rot}
R_shaft  = {R_shaft}
axial    = {axial_len}
poles    = {poles}
tol      = {tol}
legs     = {recs_json}   # pole-local magnet placement records (ema_topology)

# Main rotor disc
rotor = Part.makeCylinder(R_rot, axial, App.Vector(0, 0, -axial / 2))
shaft = Part.makeCylinder(R_shaft, axial + 4, App.Vector(0, 0, -axial / 2 - 2))
rotor = rotor.cut(shaft)
if not rotor.isValid():
    raise RuntimeError("Rotor base invalid")

for i in range(poles):
    pole_ang = i * (2 * math.pi / poles)
    cos_p = math.cos(pole_ang)
    sin_p = math.sin(pole_ang)

    for rec in [lg for lg in legs if lg["placement"] == "interior"]:
        cx_l = rec["cx"]; cy_l = rec["cy"]; h_ang = rec["rot"]
        L = rec["length"]; T = rec["thick"]
        # Centre in global frame
        cx = cx_l * cos_p - cy_l * sin_p
        cy = cx_l * sin_p + cy_l * cos_p

        # Box centred at origin, long axis along X
        pkt = Part.makeBox(L + tol, T + tol, axial + 4,
                           App.Vector(-(L + tol) / 2, -(T + tol) / 2, -axial / 2 - 2))

        # Rotate by (pole_ang + h_ang)
        m = App.Matrix()
        m.rotateZ(pole_ang + h_ang)
        pkt = pkt.transformGeometry(m)

        # Translate to magnet centre
        pkt.translate(App.Vector(cx, cy, 0))

        rotor = rotor.cut(pkt)
        if not rotor.isValid():
            raise RuntimeError(f"Rotor invalid after pocket pole={{i}}")

result = rotor
obj = doc.addObject("Part::Feature", "Rotor")
obj.Shape = result
doc.recompute()

_faces = []
for _i, _f in enumerate(result.Faces):
    try:
        _n = _f.normalAt(0, 0)
        _c = _f.CenterOfMass
        _faces.append({{
            "index": _i,
            "area_mm2": round(_f.Area, 2),
            "centroid": {{"x": round(_c.x,2), "y": round(_c.y,2), "z": round(_c.z,2)}},
            "normal":   {{"x": round(_n.x,3), "y": round(_n.y,3), "z": round(_n.z,3)}},
        }})
    except Exception:
        pass

print("CAD_FACES:" + _json.dumps(_faces))
print(f"CAD_VOLUME:{{result.Volume:.2f}}")
doc.saveAs(r"{save_path}")
print("SAVED:{save_path}")
print("CAD_SUCCESS")
"""


def _ASM_kaefig_gewuenscht(geom: dict) -> bool:
    """Kaefig- oder Schleifringlaeufer? Die Entscheidung steht in ``ema_asm``."""
    import ema_asm as _ASM
    return _ASM.laeufer_art(geom) == "kaefig"


def build_full_motor_script(geom: dict, axial_len: float, save_path: str,
                            winding_debug: bool = False,
                            hairpin_slot_limit: int = 0) -> str:
    """Return FreeCAD Python code that creates a full IPM motor assembly:
    Shaft · Rotor iron · Magnets (N/S) · Stator iron · Hairpin conductors (3-phase).
    All parts are separate named objects with distinct colours.

    ``winding_debug=True`` emits each physical U-pin as its own ``Pin_NNN`` object
    (instead of three phase compounds) so a collision test can treat each pin as one
    conductor and check only *inter*-pin overlaps.
    """
    R_so      = geom["statorOD"] / 2
    R_si      = geom["statorID"] / 2
    R_rot     = geom["rotorOD"]  / 2
    R_shaft   = geom["shaftD"]   / 2
    poles     = int(geom["p"]) * 2
    n_slots   = int(geom["slots"])
    slot_dep  = float(geom["slotDepth"])
    sw_ratio  = float(geom.get("slotWidthRatio", 0.5))
    axial     = axial_len

    # Die MASCHINENART entscheidet, was ueberhaupt im Laeufer liegt -- nicht ein
    # Haekchen. ``genMagnets`` ist eine Anzeigewahl des Menschen ("zeig den
    # Rotor ohne Magnete"), ``hat_magnete`` eine Tatsache ueber die Bauart. Wer
    # die beiden zusammenwirft, zeichnet einer Asynchronmaschine Magnete in den
    # Kaefig: bis zum 18.09.2026 fragte dieser Erzeuger die Art gar nicht, und
    # ein ASM-Laeufer haette Magnettaschen UND Magnete UND einen Kaefig
    # bekommen -- ein Laeufer, den es nicht gibt.
    import ema_maschinenart as _MA
    _art = _MA.hole(_MA.art_code(geom))
    hat_magnete = bool(_art.hat_magnete)

    import math as _m
    import ema_wicklung
    _ng     = ema_wicklung.nutgeometrie(geom)
    dtheta  = 2 * _m.pi / n_slots
    slot_w  = _ng["nut_breite_mm"]
    slot_open_ratio = max(0.15, min(1.0, float(geom.get("slotOpeningRatio", 1.0) or 1.0)))
    tooth_tip_mm = max(0.0, min(6.0, float(geom.get("toothTipMm", 0.0) or 0.0)))
    slot_fillet_mm = max(0.0, min(4.0, float(geom.get("slotFilletMm", 0.0) or 0.0)))
    show_liner = bool(geom.get("showLiner", False))
    barrier_shape = str(geom.get("barrierShape", "obround") or "obround").lower()
    if barrier_shape not in ("obround", "contour"):
        barrier_shape = "obround"
    _bo = float(geom.get("bridgeOuterMm", 0.0) or 0.0)
    bridge_outer_mm = max(0.8, min(5.0, _bo)) if _bo > 0.0 else 1.3
    rotor_cool_hole_d = max(0.0, min(30.0, float(geom.get("rotorCoolHoleD", 0.0) or 0.0)))
    skew_deg_3d = float(geom.get("skew_deg", 0.0) or 0.0)
    skew_segs_3d = max(1, min(12, int(geom.get("skew_segments", 1) or 1)))

    # Magnet placement comes from the single source of truth (ema_topology).
    legs, _meta = magnet_legs(geom)
    recs_json = json.dumps(leg_records(legs))
    R_bore = float(geom.get("shaftBoreD", 0)) / 2   # hollow shaft (0 = solid)

    # Hairpin winding: C conductors/slot (even), coil pitch y in slot steps
    # (0/auto → full pitch = slots/poles, i.e. round(n_slots/poles)).
    n_layers  = int(geom.get("conductorsPerSlot", 2))
    n_layers  = max(2, min(12, n_layers + (n_layers % 2)))   # clamp to even 2..12
    coil_pitch = int(geom.get("coilPitch", 0) or 0)
    if coil_pitch <= 0:
        coil_pitch = max(1, round(n_slots / max(1, poles)))
    coil_pitch = max(1, min(n_slots - 1, coil_pitch))
    ins       = _ng["isolierung_mm"]
    cond_w    = _ng["leiter_breite_mm"]
    layer_h   = _ng["lage_hoehe_mm"]
    # Diese drei gehen mit VOLLER Genauigkeit ins Skript (``!r``), nicht mit vier
    # Nachkommastellen. Der Unterschied ist physikalisch nichts (0,1 um), aber er
    # machte die Zeichnung gegenueber dem Modell quantisiert: die importierbare
    # Zwillingsfassung ``ema_wicklung.hairpin_radien`` -- die das Tor „Wickelkopf
    # unter Stator-Aussendurchmesser" traegt -- konnte deshalb nie exakt dieselbe
    # Krone rechnen wie der Erzeuger, und ``test_grenzen.py`` hat genau das
    # gefunden (5e-6 mm Abweichung je Lage). Ein Anker, der um die letzte Stelle
    # danebenliegt, ist kein Anker.

    # Wicklungsart. Der Runddraht bekommt statt der Hairpin-Staebe ein Buendel
    # je Nut. Gezeichnet wird die AXIALE Ausladung des Wickelkopfs, nicht die
    # Leiterlaenge darin -- die beiden zu verwechseln gab gemessen 99 mm
    # Ueberhang an einem 150-mm-Paket. Der Weg einer Windung im Wickelkopf ist
    #     l_wk  ~  2 * h_axial  +  k * Spulenweite      (k ~ 1,1)
    # also  h_axial = (l_wk - 1,1 * tau) / 2, mindestens 0,4 Nuttiefen, weil der
    # Bogen selbst Platz braucht.
    # Kaefiglaeufer: nur bei machineType == "asm", und die Masse kommen aus
    # ``ema_asm.kaefig`` -- derselben Funktion, die den analytischen Widerstand
    # und das Feldnetz speist.
    cage_json = "None"
    wick_json = "None"
    if _MA.art_code(geom) == "asm" and _ASM_kaefig_gewuenscht(geom):
        import ema_asm as _ASM
        _kf = _ASM.kaefig(geom, axial_len)
        # Ein nicht auslegbarer Kaefig wird NICHT gezeichnet. ``kaefig`` faellt
        # in dem Fall auf den 2-mm-Fertigungsboden zurueck und liefert eine
        # breite, flache Nut -- gemessen misst der 2-D-Lauf daran ein Carter von
        # 3,2 statt 1,15 und ein Leerlauffeld von 0,29 statt 0,80 T. Eine
        # Zeichnung davon saehe aus wie eine Auslegung und waere keine;
        # ``ema_em2d_harm`` weigert sich aus demselben Grund zu vernetzen.
        if not _kf.get("erreichbar", True) and not geom.get("kaefigFreigabe"):
            raise ValueError(
                "Kaefiglaeufer nicht auslegbar, also nicht zeichenbar: "
                + str(_kf.get("grund") or "kein momentbildender Strom")
                + " — die Nuttiefe faellt sonst still auf den 2-mm-Fertigungs"
                  "boden zurueck. Mit geom.kaefigFreigabe=true trotzdem zeichnen.")
        # Aussenkante der Nut -- der Steg kommt aus `kaefig()` (Vorgabe
        # `laeuferStegMm`), nicht aus der Konstanten.
        _r_a = R_rot - float(_kf.get("steg_mm", _ASM.KAEFIG_STEG_MM))
        cage_json = json.dumps({
            "n": int(_kf["n_stab"]),
            "b": float(_kf["stabbreite_mm"]),
            "t": float(_kf["nuttiefe_mm"]),
            "r_i": round(_r_a - float(_kf["nuttiefe_mm"]), 4),
            "l_stab": float(_kf["l_stab_mm"]),
            # Schraegung: in GERADE Segmente um die Wellenachse zerlegt, nicht
            # als um die eigene Achse tordiertes Prisma. Dieselbe Entscheidung
            # wie in ``ema_em3d`` -- dort gemessen, dass die tordierte Schale
            # ``mesh.generate`` zum Scheitern bringt -- und ueberdies ist die
            # gestufte Schraegung die gebaute.
            "skew_deg": round(_ASM.schraegung_grad(geom), 4),
            "skew_segs": (int(_ASM.SCHRAEG_SEGMENTE)
                          if _ASM.schraegung_nutteilungen(geom) > 1e-9 else 1),
            # Ringquerschnitt A_ring als Rechteck: radiale Hoehe x axiale Breite,
            # Seitenverhaeltnis wie der Stab.
            "ring_h": round(math.sqrt(float(_kf["A_ring_mm2"])
                                      * float(_kf["nuttiefe_mm"])
                                      / max(float(_kf["stabbreite_mm"]), 0.1)), 3),
            "ring_w": round(math.sqrt(float(_kf["A_ring_mm2"])
                                      * float(_kf["stabbreite_mm"])
                                      / max(float(_kf["nuttiefe_mm"]), 0.1)), 3),
        })

    if _MA.art_code(geom) == "asm" and not _ASM_kaefig_gewuenscht(geom):
        import ema_asm as _ASM
        _lw = _ASM.laeuferwicklung(geom, axial_len)
        if not _lw["auslegbar"] and not geom.get("kaefigFreigabe"):
            raise ValueError("Laeuferwicklung nicht auslegbar: " + _lw["grund"])
        if not _lw.get("erreichbar", True) and not geom.get("kaefigFreigabe"):
            raise ValueError(
                "Schleifringlaeufer nicht auslegbar, also nicht zeichenbar: "
                + str(_lw.get("grund_strom") or "kein momentbildender Strom"))
        wick_json = json.dumps({
            "n": int(_lw["n_nut"]),
            "b": float(_lw["nut_breite_mm"]),
            "t": float(_lw["nut_tiefe_mm"]),
            "r_i": round(float(_lw["r_nut_aussen_mm"]) - float(_lw["nut_tiefe_mm"]), 4),
            "w": int(_lw["w_je_nut"]),
            "lage_h": float(_lw["lage_hoehe_mm"]),
            "leiter_b": float(_lw["leiter_breite_mm"]),
            "skew_deg": round(_ASM.schraegung_grad(geom), 4),
            "skew_segs": (int(_ASM.SCHRAEG_SEGMENTE)
                          if _ASM.schraegung_nutteilungen(geom) > 1e-9 else 1),
        })
        # Drei Schleifringe (Drehstrom), ausserhalb des Pakets auf der Welle.
        # Breite aus der Stromdichte am Buerstenkontakt, Durchmesser aus der
        # Welle -- beides in ``ema_asm.schleifringe``. Eingebettet werden NUR
        # die Zeichenmasse: das Urteil ueber die Umfangsgeschwindigkeit
        # (``v_ok``) ist ein Befund und gehoert ins Protokoll, nicht in ein
        # Zeichenskript -- und als JSON-``true``/``null`` waere es dort ohnehin
        # ein NameError, weil das erzeugte Skript Python ist und kein JSON.
        import ema_schleifring as _SR
        _rg = _ASM.schleifringe(geom, float(_lw["I2_eff_A"]))
        _w = json.loads(wick_json)
        _w["ringe"] = _SR.zeichenmasse(_rg)
        wick_json = json.dumps(_w)

    # ── Schenkelpollaeufer (EESM) ───────────────────────────────────────────
    # Die Masse kommen aus ``ema_eesm_cad.koerper`` -- derselben Funktion, aus
    # der auch das Querschnittsbild zeichnet. Sie wiederum liest
    # ``ema_eesm.polgeometrie``/``erregung``, also den Magnetkreis, der die
    # Maschine rechnet: der Polschuh ist so breit, wie die Polbedeckung sagt,
    # und die Spule so dick, wie der Kupferquerschnitt aus der Stromdichte es
    # verlangt -- nicht so dick, wie das Fenster hergibt.
    pol_json = "None"
    if _MA.art_code(geom) == "eesm":
        import ema_eesm_cad as _ECAD
        import ema_eesm as _EESM
        import ema_schleifring as _SR2
        _pk = _ECAD.koerper(geom, axial_len)
        if not _pk["passt"] and not geom.get("polFreigabe"):
            raise ValueError("Schenkelpollaeufer nicht zeichenbar: "
                             + _pk["grund"]
                             + " — mit geom.polFreigabe=true trotzdem zeichnen.")
        _pd = _ECAD.zeichenmasse(_pk)
        # ZWEI Ringe: der Erregerkreis ist ein Gleichstromkreis, kein Drehstrom.
        _pd["ringe"] = _SR2.zeichenmasse(
            _SR2.geometrie(geom, float(_pk["I_f_A"]), 2))
        # Der Daempferkaefig -- nur wenn er gerechnet UND baubar ist. Staebe zu
        # zeichnen, die das Tor abgewiesen hat, waere eine Zeichnung, die der
        # Rechnung widerspricht.
        try:
            import ema_schenkelpol as _SP2
            _dk = _SP2.daempferkaefig(geom, axial_len)
            if _dk["aktiv"] and _dk["passt"]:
                _pd["daempfer"] = _SP2.zeichenmasse(_dk)
                _pd["daempfer"]["A_ring_mm2"] = float(_dk["A_ring_mm2"])
        except Exception:                                    # noqa: BLE001
            pass
        pol_json = json.dumps(_pd)

    # ── Gleichstrommaschine: Schenkelpole am STAENDER, Anker am Laeufer ────
    # Die einzige Bauart hier, bei der der Staender KEINE Nuten hat und der
    # Laeufer sie traegt. ``GEN_STATOR``/``GEN_HAIRPIN`` werden deshalb
    # abgeschaltet: die Drehstromnutung und die Hairpin-Kronen gehoeren zu
    # einer Maschine, die es hier nicht gibt.
    gsm_json = "None"
    if _MA.art_code(geom) == "gsm":
        import ema_gsm as _GSM
        import ema_schleifring as _SR3
        _gd = _GSM.zeichenmasse(geom, axial_len)
        _aw = _GSM.ankerwicklung(geom, axial_len)
        if not _aw["passt"] and not geom.get("ankerFreigabe"):
            raise ValueError(
                "Ankerwicklung passt nicht in ihre Nut — mit geom.ankerFreigabe"
                "=true trotzdem zeichnen.")
        gsm_json = json.dumps(_gd)

    # Der Reluktanzlaeufer: die Flussbarrieren als POLYGONE, und zwar exakt
    # die, die `ema_laeuferbild.teile()` liefert — dieselbe Quelle, aus der die
    # Leinwand zeichnet und `ema_analysis._rasterise` stempelt. Ein eigener
    # Barrierenbauer hier waere die vierte Fassung derselben Geometrie, und
    # dann baute FreeCAD einen anderen Laeufer als das Feld rechnet.
    synrm_json = "None"
    if _MA.art_code(geom) == "synrm":
        import ema_synrm_cad as _SY
        import ema_laeuferbild as _LBf
        _sb = _SY.barrieren(geom, axial_len)
        if not _sb.get("passt") and not geom.get("barriereFreigabe"):
            raise ValueError(
                "Flussbarrieren nicht auslegbar: "
                + str(_sb.get("grund") or "; ".join(_sb.get("befund") or []))
                + " — mit geom.barriereFreigabe=true trotzdem zeichnen.")
        _lt = _LBf.teile(geom, axial_len)
        synrm_json = json.dumps([[[round(x, 4), round(y, 4)]
                                  for x, y in _LBf.umriss(_t)]
                                 for _t in (_lt.get("teile") or [])])

    _wk_dat   = ema_wicklung.wicklung(geom, axial_len)
    wind_art  = _wk_dat["art"]
    rd_fuell  = ema_wicklung.FUELL_RUNDDRAHT
    rd_wk_axial = max(0.4 * slot_dep,
                      1000.0 * (_wk_dat["l_wickelkopf_m"]
                                - 1.1 * _wk_dat["l_spulenweite_m"]) / 2.0)

    # Winding-head (Wickelkopf) shape: smooth loft "Zugkörper" flaring radially out.
    # windingHeadSpread = STUFENWEISE Spreizung je Lage in ° (0 = alle Lagen gleich, wie
    # bisher): innerste Lage 1·spread°, nächste 2·spread°, … → die Lagen fächern radial auf.
    wh_flare  = max(0.0, min(25.0, float(geom.get("windingHeadFlare", 6.0))))
    wh_spread = max(0.0, min(15.0, float(geom.get("windingHeadSpread", 0.0))))
    wh_style  = str(geom.get("windingHeadStyle", "sweep"))
    if wh_style not in ("sweep", "box"):
        wh_style = "sweep"

    # Shaft–laminated-core connection: press fit / spline / polygon (P3G).
    shaft_conn = str(geom.get("shaftConnection", "press"))
    if shaft_conn not in ("press", "spline", "polygon"):
        shaft_conn = "press"
    spline_teeth = max(3, min(40, int(geom.get("splineTeeth", 10))))
    spline_depth = max(0.5, min(8.0, float(geom.get("splineToothDepthMm", 2.0))))
    poly_lobes   = max(3, min(5, int(geom.get("polygonLobes", 3))))
    poly_ecc     = max(0.3, min(8.0, float(geom.get("polygonEccMm", 2.0))))

    # Stepwise geometry — per-component build toggles (CAD only; the EM/thermal/
    # structural solvers compute from parameters and are unaffected). Absent keys
    # default to the historical FULL build: all core parts on, with bearings and
    # winding-head insulation as new optional extras (off by default).
    gen_shaft   = bool(geom.get("genShaft",        True))
    gen_rotor   = bool(geom.get("genRotorIron",    True))
    gen_magnets = bool(geom.get("genMagnets",      True)) and hat_magnete
    # Die Gleichstrommaschine ist die einzige Bauart hier, bei der der STAENDER
    # keine Nuten hat und der LAEUFER sie traegt. Die Drehstromnutung und die
    # Hairpin-Kronen gehoeren zu einer Maschine, die es dort nicht gibt — beides
    # wird abgeschaltet, und zwar HIER (nach den Haekchen), nicht davor: die
    # Zuweisung unten haette es sonst still wieder eingeschaltet.
    _ist_gsm    = gsm_json != "None"
    gen_stator  = bool(geom.get("genStatorIron",   True)) and not _ist_gsm
    gen_hairpin = bool(geom.get("genHairpins",     True)) and not _ist_gsm
    gen_whead   = bool(geom.get("genWindingHeads", True)) and not _ist_gsm
    gen_bear_a  = bool(geom.get("genBearingA",     False))  # A-side bearing (−z)
    gen_bear_b  = bool(geom.get("genBearingB",     False))  # B-side bearing (+z)
    gen_insul   = bool(geom.get("genInsulation",   False))  # winding-head paper
    bearing_od  = max(0.0,  float(geom.get("bearingODmm",     0)))      # 0 = auto
    bearing_w   = max(2.0,  min(80.0,  float(geom.get("bearingWidthMm", 14))))
    bearing_gap = max(0.0,  min(120.0, float(geom.get("bearingGapMm",    5))))
    insul_thk   = max(0.1,  min(3.0,   float(geom.get("insulationThkMm", 0.4))))

    # Balance-disc bolts: optional through-holes (+ bolt solids) for the screws that
    # fasten the balancing discs through the WHOLE lamination stack. Count is coupled
    # to the pole count, fully symmetric on a pitch circle (adjustable diameter +
    # angular offset). Thread M4 and up → clearance hole = nominal Ø + 0.4 mm
    # (e.g. M6 → 6.4 mm). CAD-only (like the bearing/insulation extras), but the cut
    # lands in the "Rotor" solid so the centrifugal FEM sees the holes too.
    gen_balance  = bool(geom.get("genBalanceBolts", False))
    bal_thread   = str(geom.get("balanceBoltThread", "M6")).upper()
    bal_circle_d = max(0.0, float(geom.get("balanceBoltCircleD", 0)))    # 0 = auto
    bal_offset   = float(geom.get("balanceBoltOffsetDeg", 0))

    # Flux barriers: optional radial AIR slots cut into the rotor iron, independently
    # toggleable for the q-axis (between poles → cuts inter-pole leakage) and the
    # d-axis (pole centre, between a pole's two V-arms). One slot per pole each, fully
    # symmetric. Cut into the "Rotor" solid → the centrifugal FEM sees them too; the
    # FDM rasteriser carves the same slots so the magnetic simulation reflects them.
    gen_fb_q   = bool(geom.get("genFluxBarrierQ", False))
    gen_fb_d   = bool(geom.get("genFluxBarrierD", False))
    fb_width   = max(0.5, min(40.0, float(geom.get("fluxBarrierWidth", 3.0))))
    fb_depth   = max(1.0, min(120.0, float(geom.get("fluxBarrierDepth", 10.0))))

    # Custom (designer) free-form barriers: list of {pts:[[x,y],…] (pole-local mm),
    # width}. Replicated per pole, cut as air capsules into the rotor iron.
    custom_barriers = geom.get("customBarriers") or []
    custom_barriers_json = json.dumps(custom_barriers)

    # Magnet-to-pocket clearance per side [mm] (the visible air gap around magnets).
    mag_gap = max(0.05, min(0.3, float(geom.get("magGapMm", 0.1))))

    return f"""\
import FreeCAD as App
import Part
import math
import json as _json

doc = App.newDocument("Motor")

R_so      = {R_so};   R_si    = {R_si}
R_rot     = {R_rot};  R_shaft = {R_shaft}
R_bore    = {R_bore}
axial     = {axial}
poles     = {poles};  n_slots = {n_slots}
slot_dep  = {slot_dep}; slot_w = {slot_w!r}
SLOT_OPEN_RATIO = {slot_open_ratio!r}
TOOTH_TIP_MM    = {tooth_tip_mm!r}
SLOT_FILLET_MM  = {slot_fillet_mm!r}
SHOW_LINER      = {show_liner!r}
BARRIER_SHAPE   = {barrier_shape!r}
BRIDGE_OUTER_MM = {bridge_outer_mm!r}
ROTOR_COOL_HOLE_D = {rotor_cool_hole_d!r}
SKEW_DEG_3D = {skew_deg_3d!r}
SKEW_SEGS_3D = {skew_segs_3d!r}
legs      = {recs_json}   # pole-local magnet placement records (ema_topology)
n_layers  = {n_layers}; ins   = {ins}; cond_w = {cond_w!r}; layer_h = {layer_h!r}   # volle Genauigkeit, s. u.
coil_pitch = {coil_pitch}
WIND_DEBUG = {winding_debug!r}
WH_SLOT_LIMIT = {int(hairpin_slot_limit) if hairpin_slot_limit and hairpin_slot_limit > 0 else n_slots}
wh_flare  = {wh_flare}; wh_style = {wh_style!r}; wh_spread = {wh_spread}
shaft_conn = {shaft_conn!r}
spline_teeth = {spline_teeth}; spline_depth = {spline_depth}
poly_lobes = {poly_lobes}; poly_ecc = {poly_ecc}
GEN_SHAFT = {gen_shaft!r}; GEN_ROTOR = {gen_rotor!r}; GEN_MAGNETS = {gen_magnets!r}
GEN_STATOR = {gen_stator!r}; GEN_HAIRPIN = {gen_hairpin!r}; GEN_WHEAD = {gen_whead!r}
WINDING_TYPE = {wind_art!r}; RD_FUELL = {rd_fuell}; RD_WK_AXIAL = {rd_wk_axial:.3f}
CAGE = {cage_json}   # Kaefiglaeufer (ASM) aus ema_asm.kaefig — sonst None
ROTORWICKLUNG = {wick_json}   # Schleifringlaeufer (ASM) aus ema_asm.laeuferwicklung
POLLAEUFER = {pol_json}   # Schenkelpollaeufer (EESM) aus ema_eesm_cad.koerper
GSM = {gsm_json}   # Gleichstrommaschine aus ema_gsm.zeichenmasse
HAT_MAGNETE = {hat_magnete!r}   # Bauart-Tatsache, nicht Anzeigewahl
SYNRM_BARRIEREN = {synrm_json}   # Flussbarrieren (SynRM) aus ema_laeuferbild.umriss
GEN_BEAR_A = {gen_bear_a!r}; GEN_BEAR_B = {gen_bear_b!r}; GEN_INSUL = {gen_insul!r}
bearing_od = {bearing_od}; bearing_w = {bearing_w}; bearing_gap = {bearing_gap}
insul_thk  = {insul_thk}
GEN_BALANCE = {gen_balance!r}; BAL_THREAD = {bal_thread!r}
BAL_CIRCLE_D = {bal_circle_d}; BAL_OFFSET = {bal_offset}
GEN_FB_Q = {gen_fb_q!r}; GEN_FB_D = {gen_fb_d!r}
FB_WIDTH = {fb_width}; FB_DEPTH = {fb_depth}
CUSTOM_BARRIERS = {custom_barriers_json}
MAG_GAP = {mag_gap}
dtheta    = 2 * math.pi / n_slots

# Custom designer barriers: thick polyline (capsule) per pole, cut as air.
def _custom_barrier_solids():
    shapes = []
    for p_i in range(poles):
        pa = p_i * 2 * math.pi / poles
        ca, sa = math.cos(pa), math.sin(pa)
        for bar in CUSTOM_BARRIERS:
            pts = bar.get("pts") or []
            w = max(0.5, float(bar.get("width", 3.0)))
            gp = [(x * ca - y * sa, x * sa + y * ca) for x, y in pts]
            for i in range(len(gp) - 1):
                ax, ay = gp[i]; bx, by = gp[i + 1]
                dx, dy = bx - ax, by - ay
                seg = math.hypot(dx, dy)
                if seg < 1e-6:
                    continue
                ang = math.atan2(dy, dx)
                box = Part.makeBox(seg, w, axial + 4, App.Vector(0, -w / 2, -axial / 2 - 2))
                m = App.Matrix(); m.rotateZ(ang)
                box = box.transformGeometry(m); box.translate(App.Vector(ax, ay, 0))
                shapes.append(box)
                # rounded joint at the inner vertex
                cyl = Part.makeCylinder(w / 2, axial + 4, App.Vector(ax, ay, -axial / 2 - 2))
                shapes.append(cyl)
            if gp:
                ex, ey = gp[-1]
                shapes.append(Part.makeCylinder(w / 2, axial + 4, App.Vector(ex, ey, -axial / 2 - 2)))
    return shapes

# Flussbarrieren des Reluktanzlaeufers: je Barriere ein Prisma ueber die volle
# Paketlaenge, aus dem Laeuferblech geschnitten. Die Punkte kommen fertig
# gedreht aus `ema_laeuferbild.umriss` -- hier wird NICHTS nachgerechnet.
def _synrm_barrier_solids():
    shapes = []
    for pts in (SYNRM_BARRIEREN or []):
        if len(pts) < 3:
            continue
        vs = [App.Vector(float(x), float(y), -axial / 2 - 2) for x, y in pts]
        if (vs[0] - vs[-1]).Length > 1e-9:
            vs.append(vs[0])
        try:
            face = Part.Face(Part.Wire(Part.makePolygon(vs)))
            shapes.append(face.extrude(App.Vector(0, 0, axial + 4)))
        except Exception as e:
            print("WARN: Flussbarriere nicht baubar:", e)
    return shapes

# Flux-barrier radial slots (air). q-axis = between poles (i+0.5)·pitch, d-axis =
# pole centre i·pitch. Outer edge a bridge below the OD, depth inward. One per pole.
def _flux_barrier_slots():
    shapes = []
    bridge = 2.0
    r_out  = R_rot - bridge
    r_in   = max(R_shaft + 1.0, r_out - FB_DEPTH)
    depth  = max(0.5, r_out - r_in)
    angs = []
    if GEN_FB_D:
        angs += [i * 2 * math.pi / poles for i in range(poles)]
    if GEN_FB_Q:
        angs += [(i + 0.5) * 2 * math.pi / poles for i in range(poles)]
    for a in angs:
        box = Part.makeBox(depth, FB_WIDTH, axial + 4,
                           App.Vector(r_in, -FB_WIDTH / 2.0, -axial / 2 - 2))
        m = App.Matrix(); m.rotateZ(a)
        shapes.append(box.transformGeometry(m))
    return shapes

# Balance-bolt geometry (clearance hole + bolt circle). Count = poles, symmetric.
_THREAD_D = {{"M4": 4.0, "M5": 5.0, "M6": 6.0, "M8": 8.0, "M10": 10.0,
             "M12": 12.0, "M16": 16.0, "M20": 20.0}}
bal_nom    = _THREAD_D.get(BAL_THREAD, 6.0)
bal_hole_r = (bal_nom + 0.4) / 2.0          # clearance hole (M6 → 6.4 mm)
n_bolts    = max(2, poles)                  # one bolt per pole, fully symmetric
if BAL_CIRCLE_D > 0:
    bal_pcr = BAL_CIRCLE_D / 2.0
else:                                       # auto: midway between shaft and rotor OD
    bal_pcr = R_shaft + (R_rot - R_shaft) * 0.5

def _balance_positions():
    out = []
    for i in range(n_bolts):
        a = math.radians(BAL_OFFSET) + i * 2 * math.pi / n_bolts
        out.append((bal_pcr * math.cos(a), bal_pcr * math.sin(a)))
    return out

def _try_color(obj, rgb):
    try: obj.ViewObject.ShapeColor = rgb
    except Exception: pass

def _add(name, shape, rgb):
    o = doc.addObject("Part::Feature", name)
    o.Shape = shape
    _try_color(o, rgb)
    return o

def _bore_cutter(r, z0, h):
    # Shaft–core connection profile, used BOTH as the shaft outer body and as the
    # rotor bore-cut so the two always mate. press → plain cylinder; spline → cyl +
    # radial teeth (Keilwelle); polygon → P3G lobed profile r(φ)=r+ecc·cos(lobes·φ).
    if shaft_conn == "polygon":
        pts = []
        M = 240
        for i in range(M):
            phi = 2 * math.pi * i / M
            rr = r + poly_ecc * math.cos(poly_lobes * phi)
            pts.append(App.Vector(rr * math.cos(phi), rr * math.sin(phi), z0))
        pts.append(pts[0])
        face = Part.Face(Part.makePolygon(pts))
        return face.extrude(App.Vector(0, 0, h))
    if shaft_conn == "spline":
        body = Part.makeCylinder(r, h, App.Vector(0, 0, z0))
        tw = max(1.5, 2 * math.pi * r / spline_teeth * 0.5)      # tooth tangential width
        teeth = []
        for i in range(spline_teeth):
            a = 2 * math.pi * i / spline_teeth
            bx = Part.makeBox(spline_depth + 1.0, tw, h, App.Vector(r - 1.0, -tw / 2.0, z0))
            mm = App.Matrix(); mm.rotateZ(a)
            teeth.append(bx.transformGeometry(mm))
        return body.fuse(teeth) if teeth else body
    return Part.makeCylinder(r, h, App.Vector(0, 0, z0))          # press → plain cylinder

# ── 1. SHAFT (hollow if R_bore > 0; outer profile = connection type) ──────
if GEN_SHAFT:
    shaft_len = axial + 60
    shaft = _bore_cutter(R_shaft, -shaft_len / 2, shaft_len)
    if R_bore > 0:
        shaft = shaft.cut(Part.makeCylinder(R_bore, shaft_len + 4, App.Vector(0, 0, -shaft_len / 2 - 2)))
    _add("Shaft", shaft, (0.75, 0.75, 0.75))

# Die Laeufernuten als Koerper -- geschraegt in GERADE Segmenten. Eine
# Schraegung um die eigene Achse zu tordieren waere in OCC moeglich und in Gmsh
# nicht robust vernetzbar (in ema_em3d gemessen); gebaut wird sie ohnehin
# gestuft. BEIDE Laeuferbauformen teilen sich diesen Bauer, weil eine Nut eine
# Nut ist -- was darin liegt, entscheidet spaeter.
def _laeufernuten(LN, hoehe, z0):
    n = int(LN["n"])
    segs = max(1, int(LN.get("skew_segs", 1)))
    skew = float(LN.get("skew_deg", 0.0))
    aus = []
    dz = hoehe / segs
    for _j in range(n):
        _a0 = 360.0 * _j / n
        for _k in range(segs):
            # Segmentmitte: die Schraegung laeuft linear ueber die Laenge, der
            # Mittelwert ist damit 0 -- die Nut sitzt im Mittel dort, wo sie
            # ohne Schraegung saesse.
            _f = (_k + 0.5) / segs - 0.5
            _nut = Part.makeBox(LN["t"], LN["b"], dz + (0.02 if segs > 1 else 0.0),
                                App.Vector(LN["r_i"], -LN["b"] / 2.0, z0 + _k * dz))
            _nut.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), _a0 + _f * skew)
            aus.append(_nut)
    return aus


# Ein Schenkelpol: Schuh (Kreisbogensegment am Rand) + Kern (Rechteck darunter).
# Beides in der Polmitte gebaut und dann um `grad` gedreht -- dieselbe Ordnung
# wie bei den Magneten, damit Bild und Koerper dieselbe Polfolge zeigen.
# Die Teile muessen einander UEBERLAPPEN, nicht nur beruehren: OCCs `fuse`
# verschmilzt zwei Koerper, die sich nur eine Flaeche teilen, zu einem Verbund
# aus mehreren Solids statt zu einem. Gemessen kam der Laeufer so als 7 getrennte
# Koerper heraus (Joch + 6 Pole) -- und die Struktur-FEM vernetzt genau diesen
# `Rotor`, haette also einen zerfallenen Laeufer gerechnet. POL_UEBERLAPP_MM
# ist deshalb kein Schoenheitsmass, sondern der Unterschied zwischen einem
# Bauteil und sechs.
POL_UEBERLAPP_MM = 0.5

# Wo die Innenkante des Polkoerpers liegt [mm] -- ein Stueck JENSEITS der
# Achse. Davor bleibt zwischen zwei gegenueberliegenden Koerpern ein Schlitz
# ueber die ganze Bauhoehe stehen; bei ZWEI Polen liegen die Arme auf einer
# Geraden und er zerschneidet den Laeufer (gemessen 6 Festkoerper statt einem).
# Die Ueberlappung kostet nichts: innerhalb der Bohrung wird ohnehin abgezogen.
POL_ACHSE_MM = -0.5

# Luft zwischen Erregerspule und Polkern [mm]. Um diesen Betrag wird die Spule
# aufgeblasen, bevor sie aus dem Laeufer geschnitten wird -- dasselbe Muster
# wie der Klebespalt `magGapMm` der Magnettasche.
SPULE_ISOLIERLUFT_MM = 0.3

# Wie weit die Spulentasche seitlich UEBER die Schuhkante hinaus schneidet
# [mm]. Nur Luft -- sie sorgt dafuer, dass die flache Schuhunterseite wirklich
# bis an die Kante reicht und dort kein Bogenrest stehenbleibt.
TASCHE_UEBERSTAND_MM = 0.5

# Wie viel Polschuh ueber der Taschendecke stehenbleiben MUSS [mm].
TASCHE_STEG_MM = 1.0


# KEIN Docstring (erzeugter Text, s. unten).
# Die Kernbreite an einem beliebigen Radius -- die GERADE, nicht geklemmt.
# Beide Innenschneider (Spule und Spulentasche) reichen um 1 mm ueber den Kern
# hinaus, damit OCC sauber schneidet. Interpoliert man ihre Breite zwischen den
# beiden Endradien, bekommt der Schneider beim KEGELIGEN Pol eine andere
# Neigung als der Kern und schneidet in ihn hinein -- gemessen 0,03 mm3 Kupfer
# im Blech. Hier wird dieselbe Gerade ausgewertet, aus der auch der Kern
# gebaut ist.
def _b_kern_bei(PL, r):
    _rf = PL.get("r_fuss_mm", PL["r_joch_aussen_mm"])
    _bi = PL.get("b_kern_innen_mm", PL["b_kern_mm"])
    _ba = PL.get("b_kern_aussen_mm", PL["b_kern_mm"])
    _u = (r - _rf) / max(PL["r_kern_aussen_mm"] - _rf, 1e-9)
    return _bi + (_ba - _bi) * _u


def _pol_koerper(PL, grad, hoehe, z0):
    _rr, _rk = PL["r_rotor_mm"], PL["r_kern_aussen_mm"]
    _rj = PL["r_joch_aussen_mm"]
    _halb = math.degrees((PL["b_schuh_mm"] / 2.0) / max(_rr, 1e-9))
    _schuh = Part.makeCylinder(_rr, hoehe, App.Vector(0, 0, z0),
                               App.Vector(0, 0, 1), 2 * _halb)
    _innen = Part.makeCylinder(max(_rk - POL_UEBERLAPP_MM, 0.1), hoehe + 2,
                               App.Vector(0, 0, z0 - 1))
    _schuh = _schuh.cut(_innen)
    _m = App.Matrix(); _m.rotateZ(math.radians(grad - _halb))
    _schuh = _schuh.transformGeometry(_m)
    # Ohne Jochring laeuft der Koerper bis an die ACHSE; die Bohrung wird
    # danach abgezogen. Kurz davor enden zu lassen genuegt nicht: die
    # Stirnflaeche des Arms ist eine ebene Sehne und erreicht den
    # Bohrungskreis nur innerhalb von acos(r0/r_welle) um die eigene Achse --
    # bei r0 = 18,5 und r_welle = 19 sind das +-13,2 Grad gegen 22,5 Grad halbe
    # Polteilung, und die Bohrung kam als VIELZAHN heraus statt als Kreis.
    # Mit Jochring (gespeicherte Masssaetze) bleibt es beim Jochradius.
    if _rj > PL.get("r_welle_mm", 0.0) + 0.05:
        _r0 = max(_rj - POL_UEBERLAPP_MM, POL_ACHSE_MM)
    else:
        _r0 = POL_ACHSE_MM
    _hk = max(_rk - _r0, 0.5)
    # Innen- und Aussenbreite. Beim Rechteck sind sie gleich und es entsteht
    # genau der bisherige Quader -- Ziffer fuer Ziffer.
    #
    # Innen wird die Breite AUF DER KERNGERADEN ausgewertet und nicht am
    # Spulenanfang abgelesen: der Koerper beginnt an der WELLE, dort ist der
    # Kegel am schmalsten. Mit der Spulenanfangsbreite an der Unterkante bekam
    # er eine andere Neigung als `_b_kern_bei` -- gemessen 775 mm3 mehr Eisen
    # als in `bau_eesm`, obwohl beide dieselbe Quelle lesen. Solange der
    # Polfuss darueber lag, verdeckte er den Unterschied.
    _ba = PL.get("b_kern_aussen_mm", PL["b_kern_mm"])
    _bi = _b_kern_bei(PL, _r0)
    if abs(_bi - _ba) < 1e-6:
        _kern = Part.makeBox(_hk, _ba, hoehe, App.Vector(_r0, -_ba / 2.0, z0))
    else:
        # Kegeliger Pol: zur JOCHseite breiter. Gebaut als Zugkoerper zwischen
        # den beiden Rechtecken -- ein Quader mit zwei Breiten geht nicht.
        _kern = _prisma_trapez(_r0, _rk, _bi, _ba, hoehe, z0)
    _kern.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), grad)
    # Der POLFUSS wird NICHT gezeichnet: er liegt unter `r_fuss_mm`, also IM
    # Joch (Schwalbenschwanz in einer Nut, `ema_schenkelpol.befestigung`), und
    # Joch und Pol werden ohnehin zu EINEM Festkoerper -- eine Nut darin waere
    # im Schnitt unsichtbar. Frueher oeffnete er sich OBERHALB des Jochrings
    # von der Kernbreite auf die halbe Polteilung und stand damit als Keil im
    # Zwischenpolraum; gemeldet als "unten ist dort eine Art Keil". Der Zweig
    # bleibt fuer aeltere Masssaetze stehen, in denen `r_fuss_mm` noch ueber
    # dem Joch lag.
    _rf = PL.get("r_fuss_mm", _rj)
    _bf = PL.get("b_fuss_mm", _bi)
    _fuss = None
    if _rf > _rj + 0.2:
        _fuss = _prisma_trapez(_r0, _rf + POL_UEBERLAPP_MM, _bf, _bi,
                               hoehe, z0)
        _fuss.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), grad)
    return _schuh, _kern, _fuss


# Ein radial stehendes Trapez-Prisma: bei r0 die Breite b0, bei r1 die Breite
# b1, axial ueber `hoehe`. Vier Ecken je Stirnflaeche, dazwischen ein Loft.
# Wo die Daempferstaebe sitzen -- EINE Stelle fuer Bohrung UND Stab.
#
# KEIN Docstring: dieser Block wird als TEXT in das FreeCAD-Skript geschrieben,
# und ein dreifaches Anfuehrungszeichen beendet dort die umschliessende
# f-Zeichenkette (zweimal passiert, s. BEFUNDE.md).
def _daempfer_lagen(PL):
    _dk = PL.get("daempfer") or None
    if not _dk:
        return []
    _rd = float(_dk["r_ring_mm"]); _nd = int(_dk["n_stab_je_pol"])
    _tl = float(_dk["teilung_mm"])
    _hd = math.degrees((_tl * (_nd - 1) / 2.0) / max(_rd, 1e-9))
    _aus = []
    for _i in range(int(PL["poles"])):
        _g0 = 360.0 * _i / int(PL["poles"])
        for _j in range(_nd):
            _fr = 0.0 if _nd == 1 else (_j / (_nd - 1.0) - 0.5) * 2.0
            _aa = math.radians(_g0 + _fr * _hd)
            _aus.append((_rd * math.cos(_aa), _rd * math.sin(_aa)))
    return _aus


def _prisma_trapez(r0, r1, b0, b1, hoehe, z0):
    def _wire(z):
        _p = [App.Vector(r0, -b0 / 2.0, z), App.Vector(r1, -b1 / 2.0, z),
              App.Vector(r1, b1 / 2.0, z), App.Vector(r0, b0 / 2.0, z)]
        return Part.makePolygon(_p + [_p[0]])
    return Part.makeLoft([_wire(z0), _wire(z0 + hoehe)], True)


# Die Erregerspule: zwei Querschnitte links und rechts des Kerns, radial ueber
# die Kernhoehe. Der Polschuh haengt darueber und haelt sie gegen die Fliehkraft
# -- gerechnet wird das hier NICHT (s. ema_eesm_cad."ungeprueft").
# Die Erregerspule als GESCHLOSSENER Rahmen um den Polkern.
#
# Vorher waren es zwei getrennte Quader links und rechts des Kerns -- also zwei
# Leiterstaebe und keine Wicklung. Eine Spule ist eine geschlossene Schleife:
# sie laeuft um den Kern herum, und die beiden Stuecke an den STIRNSEITEN
# (z = z0 und z = z0+hoehe) fehlten ganz. Gemeldet als "im CAD muss die Spule
# geschlossen sein, das sind sie nicht".
#
# Gebaut als Aussenkoerper MINUS Innenkoerper -- ein Rahmen, ein EINZIGER
# Festkoerper je Pol statt zweier loser Bloecke; das war zugleich der Eindruck,
# der Rotor bestehe aus verschiedenen Bodies.
#
# Der Kern bleibt unberuehrt: geschnitten wird gegen einen eigenen Innenquader
# mit Spiel, nicht gegen den Rotor. Ein boolescher Schnitt an beruehrenden,
# kongruenten Flaechen erzeugt in OCC defekte Festkoerper (gemessen
# 18.09.2026, s. BEFUNDE.md).
#
# KEIN Docstring hier: dieser Block wird als TEXT in das FreeCAD-Skript
# geschrieben, und ein dreifaches Anfuehrungszeichen beendet dort die
# umschliessende f-Zeichenkette. Derselbe Fehler stand schon einmal in dieser
# Datei.
# Die vier RADIALEN Kanten eines Spulenkoerpers -- an ihnen sitzt die Rundung.
def _spulenkanten(s):
    # `getattr`, nicht `s.Edges`: der Stellvertreter-FreeCAD in
    # `test_laeufer_cad.py` fuehrt Formen ohne Kantenliste, und ein Zeichner
    # darf an einer fehlenden Eigenschaft nicht abbrechen.
    _aus = []
    for _e in (getattr(s, "Edges", None) or []):
        _v = _e.Vertexes
        if len(_v) != 2:
            continue
        _dx = abs(_v[0].X - _v[1].X)
        if _dx > abs(_v[0].Y - _v[1].Y) and _dx > abs(_v[0].Z - _v[1].Z):
            _aus.append(_e)
    return _aus


def _spule_runden(s, r):
    # Eine Spule ist GEWICKELT: an den Ecken laeuft der Draht im Bogen um den
    # Kern, nicht auf Gehrung. Scheitert das Runden an einem Radius, den die
    # Kante nicht hergibt, bleibt die scharfe Form stehen -- eine Spule ohne
    # Rundung ist schlechter als keine, ein Abbruch waere aber schlimmer.
    if r <= 0.05:
        return s
    _k = _spulenkanten(s)
    if not _k:
        return s
    # Leiter statt EIN Versuch: OCC scheitert am gestreckten Trapez-Zugkoerper
    # der ausgefuellten Spule mit grossem Radius, kommt mit einem kleineren
    # aber zurecht -- und eine ungerundete Spule steckt mit ihren scharfen
    # Ecken im Blech, weil die Tasche daneben gerundet ist.
    for _f in (1.0, 0.6, 0.35, 0.2):
        if r * _f <= 0.05:
            break
        try:
            return s.makeFillet(r * _f, _k)
        except Exception:
            pass
    return s


# KEIN Docstring (erzeugter Text). Der Innenradius der Wicklung -- EINE Formel
# fuer die Spule UND fuer die Tasche, die aus dem Laeufer geschnitten wird.
# Zwei Abschriften liefen um Hundertstel auseinander und liessen Kupfer im
# Blech stehen. 0,45 und NICHT 0,5: `0.5 * b` ist genau die halbe Breite, also
# der Radius, bei dem die Verrundung entartet -- OCC meldet dann "BRep_API:
# command not done" und die Ecke bleibt scharf.
def _spulenradius(PL, hoehe):
    _rk = PL["r_kern_aussen_mm"]
    _r0 = PL.get("r_spule_innen_mm", PL.get("r_fuss_mm", _rk) + 0.05)
    _r1 = max(min(PL.get("r_spule_aussen_mm", _rk), _rk - POL_UEBERLAPP_MM),
              _r0 + 0.6)
    _bi = PL.get("b_kern_spuleanfang_mm",
                 PL.get("b_kern_innen_mm", PL["b_kern_mm"]))
    _ba = PL.get("b_kern_spulenende_mm",
                 PL.get("b_kern_aussen_mm", PL["b_kern_mm"]))
    _r = min(0.45 * min(_bi, _ba), 0.45 * hoehe, 0.45 * (_r1 - _r0))
    return max(_r, 0.0)


def _pol_spule(PL, grad, hoehe, z0):
    _rk, _rj = PL["r_kern_aussen_mm"], PL["r_joch_aussen_mm"]
    # ZWEI Dicken: bei der Rechteckspule gleich, bei der ausgefuellten innen
    # duenner -- die Polteilung schrumpft nach innen. Axial zaehlt die
    # groessere (das ist der Wickelkopf).
    _ds_i = PL.get("d_spule_innen_mm", PL["d_spule_mm"])
    _ds_a = PL.get("d_spule_aussen_mm", PL["d_spule_mm"])
    _ds = max(_ds_i, _ds_a)
    # Die Kernbreite AM SPULENANFANG, nicht am Joch: der Koerper laeuft bis
    # auf die Bohrung durch, die Spule faengt aber viel weiter aussen an.
    _bi = PL.get("b_kern_spuleanfang_mm",
                 PL.get("b_kern_innen_mm", PL["b_kern_mm"]))
    # Die Spule endet weiter innen als der Kern -- sonst traete ihre ECKE aus
    # dem Laeufer (s. ema_eesm_cad.RAND_LUFT_MM). Am Spulenende ist der Kern
    # beim Kegel schmaler als an seiner Oberkante; beide Zahlen kommen aus
    # derselben Funktion, damit CAD, Querschnitt und Leinwand dieselbe Spule
    # zeigen.
    _rs = PL.get("r_spule_aussen_mm", _rk)
    _ba = PL.get("b_kern_spulenende_mm",
                 PL.get("b_kern_aussen_mm", PL["b_kern_mm"]))
    # Radial endet die Spule ausserdem POL_UEBERLAPP_MM innerhalb des
    # Kernradius', damit sie nicht in das Band [rk-0.5, rk] ragt, in dem sich
    # die Pole zum EINEN Solid ueberdecken.
    _r1 = max(min(_rs, _rk - POL_UEBERLAPP_MM), _rj + 0.6)
    # Die Spule ist ein BUENDEL unter dem Polschuh, kein Film am ganzen Kern.
    _r0 = PL.get("r_spule_innen_mm", PL.get("r_fuss_mm", _rj) + 0.05)
    _hk = max(_r1 - _r0, 0.5)
    _sp = 0.05                                   # Spiel zum Kern, damit OCC sauber schneidet

    # Aussen: Kern + Spulendicke ringsum, axial um die Dicke laenger (das sind
    # die Wickelkoepfe an den Stirnseiten).
    _aussen = _prisma_trapez(_r0, _r1, _bi + 2.0 * _ds_i, _ba + 2.0 * _ds_a,
                             hoehe + 2.0 * _ds, z0 - _ds)
    if abs(_bi - _ba) < 1e-6:
        _innen = Part.makeBox(_hk + 2.0, _ba + 2.0 * _sp, hoehe + 2.0 * _sp,
                              App.Vector(_r0 - 1.0, -(_ba / 2.0 + _sp), z0 - _sp))
    else:
        _innen = _prisma_trapez(_r0 - 1.0, _r1 + 1.0,
                                _b_kern_bei(PL, _r0 - 1.0) + 2.0 * _sp,
                                _b_kern_bei(PL, _r1 + 1.0) + 2.0 * _sp,
                                hoehe + 2.0 * _sp, z0 - _sp)
    # Aussen- UND Innenkontur runden, sonst waere nur der Umriss oval und das
    # Loch darin weiter eckig. Der AEUSSERE Radius ist nicht einfach
    # `r_in + ds`: er muss auf den Aussenumriss passen.
    _rr = _spulenradius(PL, hoehe)
    _aussen = _spule_runden(_aussen, min(
        _rr + min(_ds_i, _ds_a),
        0.45 * min(_bi + 2.0 * _ds_i, _ba + 2.0 * _ds_a, _r1 - _r0)))
    _innen = _spule_runden(_innen, _rr)
    _spule = _aussen.cut(_innen)
    _spule.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), grad)
    # EINE Liste, damit der Aufrufer unveraendert bleibt -- jetzt mit genau
    # einem Koerper je Pol statt zweien.
    return [_spule]


# KEIN Docstring (erzeugter Text, s. oben).
# Der Koerper, der aus dem LAEUFER geschnitten wird -- nicht die Spule selbst.
#
# Zwei Unterschiede, und beide sind gemessen:
#
#  * Er reicht radial bis unter den POLSCHUH (`r_kern_aussen`) und ist dort
#    ECKIG. Der Schuh ist der Querbalken des T; darunter darf kein Eisen
#    stehenbleiben, sonst sitzt die Wicklung in einer Nische statt unter ihrem
#    Ueberstand. Eine gerundete Tasche liesse dort einen Eisenwulst stehen.
#    Seitlich geht er dabei bis unter die SCHUHKANTE, nicht nur bis zur Spule:
#    der Schuh ist unten ein Bogen, die Tasche oben eine Ebene, und am
#    Taschenrand tauchte der Bogen gemessen 1,85 mm unter die Ebene und blieb
#    als Keil aus Schuheisen stehen. Nach unten endet er dort, wo die Spule
#    endet: der Zwischenpolraum darunter ist ohnehin leer, und bis zur Bohrung
#    durchgezogen schnitte die Tasche die NACHBARPOLE weg -- dort ueberdecken
#    sich die Koerper zur Nabe.
#  * Sein LOCH ist dasselbe wie das der Spule, einschliesslich Rundung. Sonst
#    blieb Eisen genau dort stehen, wo der Draht um die Ecke laeuft (der Draht
#    kann nicht scharf knicken, der gestanzte Kern war eckig) -- gemessen
#    4867 mm3 Kupfer im Blech je Polfolge. Mit demselben Loch schneidet die
#    Tasche dem Polkern die Rundung an, die er ohnehin braucht.
def _pol_spulentasche(PL, grad, hoehe, z0):
    _rk, _rj = PL["r_kern_aussen_mm"], PL["r_joch_aussen_mm"]
    _ds_i = PL.get("d_spule_innen_mm", PL["d_spule_mm"]) + SPULE_ISOLIERLUFT_MM
    _ds_a = PL.get("d_spule_aussen_mm", PL["d_spule_mm"]) + SPULE_ISOLIERLUFT_MM
    _ds = max(_ds_i, _ds_a)
    _ba = PL.get("b_kern_aussen_mm", PL["b_kern_mm"])
    _r0 = (PL.get("r_spule_innen_mm", PL.get("r_fuss_mm", _rj) + 0.05)
           - SPULE_ISOLIERLUFT_MM)
    _sp = 0.05
    _hw = min((PL["b_schuh_mm"] / 2.0) / max(PL["r_rotor_mm"], 1e-9),
              0.5 * math.pi - 1e-3)
    # Wie hoch die Taschendecke liegen darf: sie ist eine EBENE, der
    # Laeuferrand ein Kreis. Ueber der Breite, die die Spule braucht, muss
    # oberhalb der Decke noch Eisen stehen -- sonst schneidet die Tasche den
    # Polschuh in Stuecke (gemessen bei 2p = 2, halber Schuhwinkel 49,5 Grad:
    # vier abgetrennte Spitzen zu je 23.347 mm3). Und niemals so tief, dass
    # die Spule wieder im Eisen steckt (dort fehlten sonst 0,03 mm und es
    # blieben 25,95 mm3 Kupfer im Blech). Bei acht Polen bindet keines von
    # beidem, die Decke bleibt `r_kern_aussen`.
    _ya0 = _ba / 2.0 + _ds_a
    _r1 = min(_rk, math.sqrt(max(PL["r_rotor_mm"] ** 2 - _ya0 ** 2, 1.0))
              - TASCHE_STEG_MM)
    _r1 = max(_r1, min(_rk, PL.get("r_spule_aussen_mm", _rk)
                       + SPULE_ISOLIERLUFT_MM), _r0 + 1.0)
    _bi = _b_kern_bei(PL, _r0)
    _hk = max(_r1 - _r0, 0.5)
    # Halbe Taschenbreite an der Schuhunterseite: die Schuhflanke ist eine
    # radiale Ebene, also y = r1 * tan(halber Schuhwinkel). `tan` waechst dabei
    # ueber alle Grenzen (bei 2p = 2 auf 97 mm), deshalb derselbe Steg-Deckel
    # noch einmal.
    _ysmax = math.sqrt(
        max(PL["r_rotor_mm"] ** 2 - (_r1 + TASCHE_STEG_MM) ** 2, 0.0))
    _ya = max(_ya0, min(_r1 * math.tan(_hw) + TASCHE_UEBERSTAND_MM, _ysmax))
    _yi = max(_bi / 2.0 + _ds_i, _ya - (_r1 - _r0) * math.tan(_hw))

    _aussen = _prisma_trapez(_r0, _r1, 2.0 * _yi, 2.0 * _ya,
                             hoehe + 2.0 * _ds, z0 - _ds)
    if abs(_bi - _ba) < 1e-6:
        _innen = Part.makeBox(_hk + 2.0, _ba + 2.0 * _sp, hoehe + 2.0 * _sp,
                              App.Vector(_r0 - 1.0, -(_ba / 2.0 + _sp), z0 - _sp))
    else:
        _innen = _prisma_trapez(_r0 - 1.0, _r1 + 1.0,
                                _b_kern_bei(PL, _r0 - 1.0) + 2.0 * _sp,
                                _b_kern_bei(PL, _r1 + 1.0) + 2.0 * _sp,
                                hoehe + 2.0 * _sp, z0 - _sp)
    # NUR das Loch wird gerundet -- der Umriss bleibt eckig. Der Radius kommt
    # aus DERSELBEN Formel wie der der Spule, sonst bleibt Kupfer im Blech.
    _innen = _spule_runden(_innen, _spulenradius(PL, hoehe))
    _t = _aussen.cut(_innen)
    _t.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), grad)
    return [_t]


# ── 2. ROTOR IRON (with magnet pockets; bore = connection type) ───────────
if GEN_ROTOR:
    if POLLAEUFER:
        # Schenkelpollaeufer: der Rotor sind die POLE, nicht der volle Ring.
        # Waere er ein Vollzylinder, saesse zwischen den Polen Eisen, und der
        # ganze Reluktanzunterschied -- die Bauart -- waere weggezeichnet.
        #
        # Einen JOCHRING gibt es nur noch fuer gespeicherte Masssaetze aus der
        # Zeit davor: der Polkoerper laeuft bis auf die Wellenbohrung durch,
        # und zwei benachbarte Koerper ueberdecken sich nahe der Bohrung --
        # sie BILDEN dort das Joch (die Nabe, `r_nabe_mm`). Die Bohrung wird
        # deshalb erst nach dem Verschmelzen abgezogen.
        _pol_teile = []
        for _i in range(int(POLLAEUFER["poles"])):
            _g = 360.0 * _i / int(POLLAEUFER["poles"])
            _sh, _kn, _fs = _pol_koerper(POLLAEUFER, _g, axial, -axial / 2)
            _pol_teile += [_sh, _kn] + ([_fs] if _fs is not None else [])
        if POLLAEUFER["r_joch_aussen_mm"] > POLLAEUFER["r_welle_mm"] + 0.05:
            rotor_ring = Part.makeCylinder(POLLAEUFER["r_joch_aussen_mm"],
                                           axial, App.Vector(0, 0, -axial / 2))
            rotor_ring = rotor_ring.fuse(_pol_teile)
        else:
            rotor_ring = _pol_teile[0].fuse(_pol_teile[1:])
        # Die Daempferbohrungen: durch das ganze Paket, quer zur Polflaeche.
        _dk0 = POLLAEUFER.get("daempfer")
        if _dk0:
            _rb = float(_dk0["d_stab_mm"]) / 2.0
            for _cx, _cy in _daempfer_lagen(POLLAEUFER):
                _loch = Part.makeCylinder(_rb, axial + 4,
                                          App.Vector(_cx, _cy, -axial / 2 - 2))
                rotor_ring = rotor_ring.cut(_loch)
    else:
        rotor_ring  = Part.makeCylinder(R_rot,   axial,     App.Vector(0, 0, -axial / 2))
    bore_cut    = _bore_cutter(R_shaft, -axial / 2 - 2, axial + 4)
    rotor_solid = rotor_ring.cut(bore_cut)

    pocket_shapes = []
    # Nur eine Bauart MIT Magneten bekommt Magnettaschen. Das haengt an
    # HAT_MAGNETE und nicht an GEN_MAGNETS: wer die Magnete nur ausblendet,
    # will den Laeufer trotzdem mit seinen Taschen sehen (das ist der Sinn des
    # stufenweisen Aufbaus); eine Asynchronmaschine hat dagegen gar keine.
    for i in (range(poles) if HAT_MAGNETE else ()):
        pole_ang = i * (2 * math.pi / poles)
        cos_p = math.cos(pole_ang); sin_p = math.sin(pole_ang)
        for rec in [lg for lg in legs if lg["placement"] == "interior"]:
            cx_l = rec["cx"]; cy_l = rec["cy"]; h_ang = rec["rot"]
            L = rec["length"]; T = rec["thick"]
            cx = cx_l * cos_p - cy_l * sin_p
            cy = cx_l * sin_p + cy_l * cos_p
            m = App.Matrix(); m.rotateZ(pole_ang + h_ang)
            # obround pocket (Langloch): straight box + semicircular end caps (air
            # flux barriers). Straight length = magnet length, caps add air at ends.
            _pw = L + 2 * MAG_GAP; _pt = T + 2 * MAG_GAP    # pocket = magnet + gap/side
            pkt = Part.makeBox(_pw, _pt, axial + 4,
                               App.Vector(-_pw / 2, -_pt / 2, -axial / 2 - 2))
            pkt = pkt.transformGeometry(m); pkt.translate(App.Vector(cx, cy, 0))
            pocket_shapes.append(pkt)
            cap_r = _pt / 2
            for ex in (-L / 2, L / 2):
                cap = Part.makeCylinder(cap_r, axial + 4, App.Vector(ex, 0, -axial / 2 - 2))
                cap = cap.transformGeometry(m); cap.translate(App.Vector(cx, cy, 0))
                pocket_shapes.append(cap)
            if BARRIER_SHAPE == "contour":
                # Kompakte, tangential verjüngte Flussbarrieren-Entlastung (Abstand zu Außen- & Mittelsteg gewahrt)
                _ext_len = max(0.8, min(T * 0.65, (R_rot - BRIDGE_OUTER_MM) * 0.04))
                _ext_w   = max(0.8, _pt * 0.58)
                for _sgn in (-1.0, 1.0):
                    _ang_e = pole_ang + h_ang + _sgn * 0.22
                    _ex = cx + _sgn * (L / 2 + cap_r * 0.55) * math.cos(pole_ang + h_ang)
                    _ey = cy + _sgn * (L / 2 + cap_r * 0.55) * math.sin(pole_ang + h_ang)
                    if math.hypot(_ex, _ey) + _ext_w / 2.0 + BRIDGE_OUTER_MM + 0.3 < R_rot:
                        _eb = Part.makeBox(_ext_len, _ext_w, axial + 4,
                                           App.Vector(-_ext_len / 2.0, -_ext_w / 2.0, -axial / 2 - 2))
                        _me = App.Matrix(); _me.rotateZ(_ang_e)
                        _eb = _eb.transformGeometry(_me); _eb.translate(App.Vector(_ex, _ey, 0))
                        pocket_shapes.append(_eb)

    # Axiale Rotorjoch-Kühl-/Erleichterungsbohrungen (optional, zwischen Welle & Magneten)
    if ROTOR_COOL_HOLE_D > 0.5 and HAT_MAGNETE:
        _r_ch = ROTOR_COOL_HOLE_D / 2.0
        _pcr_ch = R_shaft + (R_rot - R_shaft) * 0.36
        if _pcr_ch - _r_ch > R_shaft + 3.0 and _pcr_ch + _r_ch < R_rot - 8.0:
            for _ci in range(poles):
                _ca = (_ci + 0.5) * (2.0 * math.pi / poles)
                _ch = Part.makeCylinder(_r_ch, axial + 4,
                                        App.Vector(_pcr_ch * math.cos(_ca), _pcr_ch * math.sin(_ca), -axial / 2 - 2))
                pocket_shapes.append(_ch)

    # Kaefignuten (ASM). Beim Kaefiglaeufer gibt es keine Magnettaschen, sondern
    # `n` Laeufernuten unter einem Blechsteg. Sie werden AUS DEMSELBEN
    # ``ema_asm.kaefig`` gezeichnet, aus dem auch der analytische Widerstand und
    # das 2-D-Feldnetz kommen -- eine zweite Nutgeometrie waere genau die
    # Vervielfaeltigung, gegen die ``ema_wicklung`` gerade angetreten ist.
    if CAGE or ROTORWICKLUNG:
        _LN = CAGE or ROTORWICKLUNG
        for _nut in _laeufernuten(_LN, axial + 4, -axial / 2 - 2):
            pocket_shapes.append(_nut)
    if GSM:
        # Die Ankernuten. Dieselbe Nutform wie beim Laeufer der ASM -- eine Nut
        # ist eine Nut; was darin liegt, entscheidet spaeter.
        _AN = {{"n": GSM["n_ankernuten"], "b": GSM["nut_breite_mm"],
               "t": GSM["nut_tiefe_mm"],
               "r_i": GSM["r_anker_mm"] - GSM["nut_tiefe_mm"],
               "skew_deg": 0.0, "skew_segs": 1}}
        for _nut in _laeufernuten(_AN, axial + 4, -axial / 2 - 2):
            pocket_shapes.append(_nut)

    rotor_base = rotor_solid                          # valid disc (ring − bore) — ultimate fallback
    if pocket_shapes:
        rotor_cut = rotor_solid.cut(Part.makeCompound(pocket_shapes))
        if rotor_cut.isValid() and rotor_cut.Volume > 1e-6:
            rotor_solid = rotor_cut
        else:
            # Aggressive multi-layer pockets sometimes leave degenerate/thin iron bridges →
            # an invalid solid. Do NOT abort the whole model (that lost Rotor AND shaft/
            # magnets/stator/hairpins — the "Rotor wird nicht erzeugt" bug). removeSplitter()
            # heals most; else cut each pocket individually off the valid base disc.
            _fx = None
            try:    _fx = rotor_cut.removeSplitter()
            except Exception: _fx = None
            if _fx is not None and _fx.isValid() and _fx.Volume > 1e-6:
                rotor_solid = _fx
            else:
                print("WARN: Magnettaschen-Schnitt ergab ungültiges Rotoreisen — "
                      "schneide die Taschen einzeln (robuster)")
                _rs = rotor_base
                for _pk in pocket_shapes:
                    try:
                        _c = _rs.cut(_pk)
                        if _c.isValid() and _c.Volume > 1e-6:
                            _rs = _c
                    except Exception:
                        pass
                rotor_solid = _rs
    # Balance-disc bolt holes through the whole stack (symmetric, count = poles).
    if GEN_BALANCE and bal_hole_r > 0:
        hole_shapes = []
        for (hx, hy) in _balance_positions():
            h = Part.makeCylinder(bal_hole_r, axial + 4, App.Vector(hx, hy, -axial / 2 - 2))
            hole_shapes.append(h)
        if hole_shapes:
            rotor_cut = rotor_solid.cut(Part.makeCompound(hole_shapes))
            if rotor_cut.isValid():
                rotor_solid = rotor_cut
            else:
                print("WARN: balance-bolt holes produced an invalid rotor — skipped")
    # Die Flussbarrieren des Reluktanzlaeufers (Luft im Blech).
    if SYNRM_BARRIEREN:
        sb_shapes = _synrm_barrier_solids()
        if sb_shapes:
            rotor_cut = rotor_solid.cut(Part.makeCompound(sb_shapes))
            if rotor_cut.isValid():
                rotor_solid = rotor_cut
                print("CAD_INFO: %d Flussbarrieren geschnitten" % len(sb_shapes))
            else:
                print("WARN: Flussbarrieren ergaben einen ungueltigen Rotor "
                      "— uebersprungen")
    # Flux-barrier radial air slots (q-/d-axis), cut into the rotor iron.
    if GEN_FB_Q or GEN_FB_D:
        fb_shapes = _flux_barrier_slots()
        if fb_shapes:
            rotor_cut = rotor_solid.cut(Part.makeCompound(fb_shapes))
            if rotor_cut.isValid():
                rotor_solid = rotor_cut
            else:
                print("WARN: flux-barrier slots produced an invalid rotor — skipped")
    # Custom designer barriers (free-form polylines), cut as air capsules.
    if CUSTOM_BARRIERS:
        cb_shapes = _custom_barrier_solids()
        if cb_shapes:
            rotor_cut = rotor_solid.cut(Part.makeCompound(cb_shapes))
            if rotor_cut.isValid():
                rotor_solid = rotor_cut
            else:
                print("WARN: custom barriers produced an invalid rotor — skipped")
    # ── Die ERREGERSPULEN werden aus dem Laeufer herausgeschnitten ────────
    #
    # Vorher wurden Spule und Pol nebeneinander gebaut und mussten sich von
    # selbst vertragen -- taten sie nicht: Trapezueberblendung, Rundung und
    # POL_UEBERLAPP_MM treffen sich nicht auf den Mikrometer. Gemessen an
    # einem 8-poligen Laeufer steckten **30.696 mm³** Kupfer im Eisen, also
    # rund ein Siebtel der ganzen Wicklung. Gemeldet als "die Wicklung
    # kollidiert mit dem Rotor".
    #
    # Jetzt entscheidet EIN Koerper, wie bei den Magnettaschen: der Laeufer
    # bekommt die Spule samt Isolierluft abgezogen, und damit KANN es keine
    # Durchdringung mehr geben.
    if POLLAEUFER:
        _sp_schnitt = []
        for _i in range(int(POLLAEUFER["poles"])):
            _sp_schnitt += _pol_spulentasche(
                POLLAEUFER, 360.0 * _i / int(POLLAEUFER["poles"]),
                axial, -axial / 2)
        for _s in _sp_schnitt:
            try:
                _rc = rotor_solid.cut(_s)
                if _rc.isValid() and _rc.Volume > 1e-6:
                    rotor_solid = _rc
            except Exception:
                pass
        try:
            rotor_solid = rotor_solid.removeSplitter()
        except Exception:
            pass

    if not rotor_solid.isValid():
        try:    rotor_solid = rotor_solid.removeSplitter()
        except Exception: pass
    if (not rotor_solid.isValid()) or rotor_solid.Volume < 1e-6:
        # Letzte Rückfallebene: die ungeschnittene Rotorscheibe. So entsteht IMMER ein
        # gültiges "Rotor"-Objekt → Modell wird gespeichert, Struktur-FEM hat einen Körper.
        print("WARN: Rotoreisen nach den Schnitten ungültig — nutze die ungeschnittene "
              "Rotorscheibe (Magnettaschen entfallen in der CAD-Darstellung)")
        rotor_solid = rotor_base
    # Optionale axiale Stufenschrägung (step skew) im 3D-Rotor
    if SKEW_SEGS_3D > 1 and abs(SKEW_DEG_3D) > 0.05 and HAT_MAGNETE:
        _dz = axial / SKEW_SEGS_3D
        _slices = []
        for _sk in range(SKEW_SEGS_3D):
            _z0 = -axial / 2.0 + _sk * _dz
            _box = Part.makeBox(2.4 * R_rot, 2.4 * R_rot, _dz,
                                App.Vector(-1.2 * R_rot, -1.2 * R_rot, _z0))
            _sl = rotor_solid.common(_box)
            _ang_sk = -SKEW_DEG_3D / 2.0 + (_sk + 0.5) * (SKEW_DEG_3D / SKEW_SEGS_3D)
            _ms = App.Matrix(); _ms.rotateZ(math.radians(_ang_sk))
            _slices.append(_sl.transformGeometry(_ms))
        if _slices:
            rotor_solid = Part.makeCompound(_slices)
    _add("Rotor", rotor_solid, (0.40, 0.40, 0.46))

    # Der Kaefig selbst: Staebe in den Nuten und die beiden Kurzschlussringe.
    # Der Ring ist der Grund, warum die analytische Stufe einen Zuschlag traegt
    # und das 2-D-Feld nicht -- ein Querschnitt hat keine Stirnseite. Hier ist
    # er zu sehen, und zwar mit dem Querschnitt, den ``ema_asm`` ansetzt.
    if CAGE:
        _l_st = CAGE["l_stab"]
        _stab = _laeufernuten(CAGE, _l_st, -_l_st / 2)
        _rings = []
        _rh = CAGE["ring_h"]; _rw = CAGE["ring_w"]
        for _sd in (-1.0, 1.0):
            _z0 = (_l_st / 2) if _sd > 0 else (-_l_st / 2 - _rw)
            _ro = Part.makeCylinder(CAGE["r_i"] + CAGE["t"], _rw, App.Vector(0, 0, _z0))
            _ri = Part.makeCylinder(max(CAGE["r_i"] + CAGE["t"] - _rh, 0.1), _rw + 2,
                                    App.Vector(0, 0, _z0 - 1))
            _rings.append(_ro.cut(_ri))
        _add("Cage_Bars", Part.makeCompound(_stab), (0.75, 0.75, 0.78))
        _add("Cage_Rings", Part.makeCompound(_rings), (0.70, 0.70, 0.74))

    # Die Gleichstrommaschine: Ankerwicklung, Kommutator, Buersten.
    if GSM:
        _ab = []
        _AN2 = {{"n": GSM["n_ankernuten"], "b": max(GSM["nut_breite_mm"] - 1.6, 0.5),
                "t": max(GSM["nut_tiefe_mm"] - 2.0, 0.5),
                "r_i": GSM["r_anker_mm"] - GSM["nut_tiefe_mm"] + 1.0,
                "skew_deg": 0.0, "skew_segs": 1}}
        _lw2 = axial + 2 * max(4.0, 0.12 * axial)
        _ab = _laeufernuten(_AN2, _lw2, -_lw2 / 2)
        _add("Armature_Winding", Part.makeCompound(_ab), (0.72, 0.45, 0.20))

        # Der Kommutator: k Lamellen auf der Welle, durch Glimmer getrennt.
        # Gezeichnet werden sie EINZELN -- ein glatter Ring saehe aus wie ein
        # Schleifring, und der Unterschied zwischen beiden ist der ganze Punkt.
        _kd = GSM["d_kommutator_mm"] / 2.0
        _kl = GSM["l_kommutator_mm"]
        _kz = axial / 2 + 10.0
        _nl = int(GSM["k_lamellen"])
        _dw = 360.0 / max(_nl, 1)
        _spalt_w = math.degrees(GSM["lamellenspalt_mm"] / max(_kd, 1e-9))
        _lam = []
        for _i in range(_nl):
            _w = max(_dw - _spalt_w, 0.05)
            _seg = Part.makeCylinder(_kd, _kl, App.Vector(0, 0, _kz),
                                     App.Vector(0, 0, 1), _w)
            _in = Part.makeCylinder(R_shaft, _kl + 2, App.Vector(0, 0, _kz - 1))
            _seg = _seg.cut(_in)
            _m = App.Matrix(); _m.rotateZ(math.radians(_dw * _i))
            _lam.append(_seg.transformGeometry(_m))
        _add("Commutator", Part.makeCompound(_lam), (0.80, 0.52, 0.22))

        # Die Buersten -- Masse aus `ema_gsm.kommutator`, nicht erfunden.
        #
        # Bis zum 20.09.2026 stand hier `_bb = 0.35 * _kl` und ein Quader
        # `_bb x _bb x 0.7*_kl`: die Buerste wuchs also mit der
        # Kommutatorlaenge statt mit dem Strom, den sie fuehrt. Gemessen an
        # einem echten Bau 615.887 mm^3 je Stueck, sechs davon **groesser als
        # der ganze Staender**. Jetzt: Breite in Umfangsrichtung und Laenge in
        # Achsrichtung aus der Stromdichte am Kohlekontakt, die Hoehe aus
        # `H_BUERSTE_MM` -- und so viele Arme, wie die Wicklungsart hat (bei
        # der Wellenwicklung sind es ZWEI, nicht 2p).
        _bu2 = []
        _bw = float(GSM.get("b_buerste_mm") or 8.0)
        _bl = min(float(GSM.get("l_buerste_mm") or _kl), _kl)
        _bh = float(GSM.get("h_buerste_mm") or 25.0)
        _na = max(int(GSM.get("n_buerstenarme") or GSM["poles"]), 1)
        for _i in range(_na):
            _g = 360.0 * (_i + 0.5) / _na
            _b = Part.makeBox(_bh, _bw, _bl,
                              App.Vector(_kd, -_bw / 2.0,
                                         _kz + (_kl - _bl) / 2.0))
            _b.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), _g)
            _bu2.append(_b)
        _add("Brushes", Part.makeCompound(_bu2), (0.15, 0.15, 0.17))

    # Der Schenkelpollaeufer: Erregerspulen + zwei Schleifringe.
    if POLLAEUFER:
        _sp_n, _sp_s = [], []
        for _i in range(int(POLLAEUFER["poles"])):
            _g = 360.0 * _i / int(POLLAEUFER["poles"])
            _ziel = _sp_n if _i % 2 == 0 else _sp_s
            _ziel += _pol_spule(POLLAEUFER, _g, axial, -axial / 2)
        # Nach der Polfolge eingefaerbt wie die Magnete: benachbarte Pole
        # tragen entgegengesetzte Erregung, und das ist die einzige Stelle, an
        # der man die Polfolge nachsieht.
        _add("Field_Coils_N", Part.makeCompound(_sp_n), (0.80, 0.42, 0.18))
        _add("Field_Coils_S", Part.makeCompound(_sp_s), (0.35, 0.55, 0.85))
        # Daempferkaefig: Staebe durch die Polschuhe, an beiden Stirnseiten
        # kurzgeschlossen. Ein Kaefig ohne seine Ringe waere kein Kaefig --
        # dieselbe Entscheidung wie beim Laeuferkaefig der ASM.
        _dk1 = POLLAEUFER.get("daempfer")
        if _dk1:
            _rb1 = float(_dk1["d_stab_mm"]) / 2.0
            _ue = 0.05 * axial
            _teile_d = []
            for _cx, _cy in _daempfer_lagen(POLLAEUFER):
                _teile_d.append(Part.makeCylinder(
                    _rb1, axial + 2 * _ue,
                    App.Vector(_cx, _cy, -axial / 2 - _ue)))
            _ar = float(_dk1.get("A_ring_mm2") or 0.0)
            if _ar > 0:
                _tax = 3.0 * _rb1
                _wr = max(_ar / max(_tax, 1e-9), 1.0)
                _rra = float(_dk1["r_ring_mm"]) + _wr / 2.0
                _rri = max(float(_dk1["r_ring_mm"]) - _wr / 2.0, 0.5)
                for _zz in (-axial / 2 - _ue - _tax, axial / 2 + _ue):
                    _ro1 = Part.makeCylinder(_rra, _tax, App.Vector(0, 0, _zz))
                    _ri1 = Part.makeCylinder(_rri, _tax + 2,
                                             App.Vector(0, 0, _zz - 1))
                    _teile_d.append(_ro1.cut(_ri1))
            _add("Damper_Cage", Part.makeCompound(_teile_d), (0.72, 0.45, 0.20))
        _rg2 = POLLAEUFER.get("ringe") or {{}}
        if _rg2:
            _rd2 = float(_rg2["d_ring_mm"]) / 2.0
            _rb2 = float(_rg2["b_ring_mm"]); _sp2 = float(_rg2["spalt_mm"])
            _r2, _b2 = [], []
            _z2 = axial / 2 + 12.0
            for _i in range(int(_rg2["n_ringe"])):
                _ro = Part.makeCylinder(_rd2, _rb2, App.Vector(0, 0, _z2))
                _ri = Part.makeCylinder(R_shaft, _rb2 + 2, App.Vector(0, 0, _z2 - 1))
                _r2.append(_ro.cut(_ri))
                _bl = 0.5 * _rb2
                _bu = Part.makeBox(_bl, _bl, _rb2, App.Vector(_rd2, -_bl / 2.0, _z2))
                _bu.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), 180.0 * _i)
                _b2.append(_bu)
                _z2 += _rb2 + _sp2
            _add("Slip_Rings", Part.makeCompound(_r2), (0.80, 0.55, 0.25))
            _add("Brushes", Part.makeCompound(_b2), (0.15, 0.15, 0.17))

    # Der Schleifringlaeufer: Wicklungsbuendel in denselben Nuten, dazu die drei
    # Ringe auf der Welle. Gezeichnet wird das Buendel und nicht jede Windung --
    # was zaehlt, ist der Kupferquerschnitt, und den fuehrt ema_asm.
    if ROTORWICKLUNG:
        _RW = ROTORWICKLUNG
        _lw_len = axial + 2 * max(4.0, 0.12 * axial)     # Wickelkopf beidseits
        _buendel = []
        _n = int(_RW["n"]); _segs = max(1, int(_RW.get("skew_segs", 1)))
        _skew = float(_RW.get("skew_deg", 0.0))
        _dz = _lw_len / _segs
        _bb = max(_RW["b"] - 1.6, 0.5)                   # Nutisolation je Seite
        _tt = max(_RW["t"] - 2.0, 0.5)                   # Nutgrund
        for _j in range(_n):
            _a0 = 360.0 * _j / _n
            for _k in range(_segs):
                _f = (_k + 0.5) / _segs - 0.5
                _bx = Part.makeBox(_tt, _bb, _dz + (0.02 if _segs > 1 else 0.0),
                                   App.Vector(_RW["r_i"] + 1.0, -_bb / 2.0,
                                              -_lw_len / 2 + _k * _dz))
                _bx.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1),
                           _a0 + _f * _skew)
                _buendel.append(_bx)
        _add("Rotor_Winding", Part.makeCompound(_buendel), (0.72, 0.45, 0.20))

        _rg = _RW.get("ringe") or {{}}
        if _rg:
            _rd = float(_rg["d_ring_mm"]) / 2.0
            _rb = float(_rg["b_ring_mm"]); _sp = float(_rg["spalt_mm"])
            _ringe, _buersten = [], []
            # Ausserhalb des Pakets, auf der B-Seite (+z), hinter dem Wickelkopf.
            _z = _lw_len / 2 + 8.0
            for _i in range(int(_rg["n_ringe"])):
                _ro = Part.makeCylinder(_rd, _rb, App.Vector(0, 0, _z))
                _ri = Part.makeCylinder(R_shaft, _rb + 2, App.Vector(0, 0, _z - 1))
                _ringe.append(_ro.cut(_ri))
                # Eine Kohlebuerste je Ring, radial aufliegend, um 120 Grad
                # versetzt -- so sieht man, dass jeder Ring seinen eigenen hat.
                # Die KONTAKTflaeche ist gerechnet (Ringbreite x Umfangslaenge,
                # aus der Stromdichte); wie hoch der Kohleklotz darueber steht,
                # ist eine Zeichenwahl und traegt nichts.
                _bl = 0.5 * _rb                          # radiale Hoehe
                _bt = 0.5 * _rb                          # in Umfangsrichtung
                _bu = Part.makeBox(_bl, _bt, _rb,
                                   App.Vector(_rd, -_bt / 2.0, _z))
                _bu.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), 120.0 * _i)
                _buersten.append(_bu)
                _z += _rb + _sp
            _add("Slip_Rings", Part.makeCompound(_ringe), (0.80, 0.55, 0.25))
            _add("Brushes", Part.makeCompound(_buersten), (0.15, 0.15, 0.17))

# ── 2b. BALANCE-DISC BOLTS (optional; through the whole stack) ─────────────
if GEN_BALANCE and bal_nom > 0:
    bolt_shapes = []
    head_h = max(2.5, 0.6 * bal_nom)        # head / nut height
    head_r = 0.9 * bal_nom                  # ≈ across-corners of a hex head
    z0 = -axial / 2 - head_h
    bolt_len = axial + 2 * head_h
    for (hx, hy) in _balance_positions():
        shank = Part.makeCylinder(bal_nom / 2.0, bolt_len, App.Vector(hx, hy, z0))
        head  = Part.makeCylinder(head_r, head_h, App.Vector(hx, hy, z0))
        nut   = Part.makeCylinder(head_r, head_h, App.Vector(hx, hy, -axial / 2 + axial))
        bolt_shapes += [shank, head, nut]
    if bolt_shapes:
        _add("BalanceBolts", Part.makeCompound(bolt_shapes), (0.30, 0.30, 0.33))

# ── 3. MAGNETS (N=red, S=blue) ───────────────────────────────────────────
if GEN_MAGNETS:
    mag_shapes = [[], []]
    for i in range(poles):
        pole_ang = i * (2 * math.pi / poles)
        cos_p = math.cos(pole_ang); sin_p = math.sin(pole_ang)
        pol = i % 2
        for rec in legs:
            cx_l = rec["cx"]; cy_l = rec["cy"]; h_ang = rec["rot"]
            L = rec["length"]; T = rec["thick"]
            cx = cx_l * cos_p - cy_l * sin_p
            cy = cx_l * sin_p + cy_l * cos_p
            if rec["placement"] == "surface":
                # Surface magnet: annular arc-shell sector on the rotor OD (no pocket).
                # L = arc length [mm]; rec["offset"] = tangential arc-length shift of
                # the segment centre from the pole centre (Halbach sub-segments).
                arc_rad = L / R_rot
                arc_deg = math.degrees(arc_rad)
                center_ang = pole_ang + rec["offset"] / R_rot
                # outer band INSIDE the rotor OD: [R_rot - T, R_rot]
                sector = Part.makeCylinder(R_rot, axial, App.Vector(0, 0, -axial / 2),
                                           App.Vector(0, 0, 1), arc_deg)
                bore = Part.makeCylinder(R_rot - T, axial + 2, App.Vector(0, 0, -axial / 2 - 1))
                mag = sector.cut(bore)
                mm = App.Matrix(); mm.rotateZ(center_ang - arc_rad / 2)
                mag = mag.transformGeometry(mm)
            else:
                mag = Part.makeBox(L, T, axial,
                                   App.Vector(-L / 2, -T / 2, -axial / 2))
                m = App.Matrix(); m.rotateZ(pole_ang + h_ang)
                mag = mag.transformGeometry(m)
                mag.translate(App.Vector(cx, cy, 0))
            mag_shapes[pol].append(mag)

    for (shapes, rgb, name) in zip(
            mag_shapes,
            [(0.90, 0.15, 0.15), (0.15, 0.30, 0.90)],
            ["Magnets_N", "Magnets_S"]):
        if shapes:
            compound = Part.makeCompound(shapes) if len(shapes) > 1 else shapes[0]
            if SKEW_SEGS_3D > 1 and abs(SKEW_DEG_3D) > 0.05:
                _dz_m = axial / SKEW_SEGS_3D
                _m_slices = []
                for _sk in range(SKEW_SEGS_3D):
                    _z0_m = -axial / 2.0 + _sk * _dz_m
                    _bx_m = Part.makeBox(2.4 * R_rot, 2.4 * R_rot, _dz_m,
                                         App.Vector(-1.2 * R_rot, -1.2 * R_rot, _z0_m))
                    _sl_m = compound.common(_bx_m)
                    _ang_m = -SKEW_DEG_3D / 2.0 + (_sk + 0.5) * (SKEW_DEG_3D / SKEW_SEGS_3D)
                    _mm = App.Matrix(); _mm.rotateZ(math.radians(_ang_m))
                    _m_slices.append(_sl_m.transformGeometry(_mm))
                if _m_slices:
                    compound = Part.makeCompound(_m_slices)
            _add(name, compound, rgb)

# ── 4b. STAENDER der Gleichstrommaschine: Joch + Schenkelpole nach INNEN ──
# Kein genuteter Ring: die Nuten sitzen bei dieser Bauart am Anker. Zwischen den
# Polen ist LUFT, und die ist so wenig Beiwerk wie beim Schenkelpollaeufer.
if GSM:
    _js = Part.makeCylinder(GSM["r_stator_aussen_mm"], axial,
                            App.Vector(0, 0, -axial / 2))
    _jl = Part.makeCylinder(GSM["r_joch_innen_mm"], axial + 4,
                            App.Vector(0, 0, -axial / 2 - 2))
    _staender = _js.cut(_jl)
    _sp_teile, _spu_a, _spu_b = [], [], []
    _rsi, _rki = GSM["r_stator_bohrung_mm"], GSM["r_kern_innen_mm"]
    _rji = GSM["r_joch_innen_mm"]
    _hb2 = math.degrees((GSM["b_schuh_mm"] / 2.0) / max(_rsi, 1e-9))
    for _i in range(int(GSM["poles"])):
        _g = 360.0 * _i / int(GSM["poles"])
        # Polschuh: Bogensegment an der Bohrung, nach innen zeigend.
        _sh = Part.makeCylinder(_rki + POL_UEBERLAPP_MM, axial,
                                App.Vector(0, 0, -axial / 2),
                                App.Vector(0, 0, 1), 2 * _hb2)
        _sh = _sh.cut(Part.makeCylinder(_rsi, axial + 2,
                                        App.Vector(0, 0, -axial / 2 - 1)))
        _m = App.Matrix(); _m.rotateZ(math.radians(_g - _hb2))
        _sp_teile.append(_sh.transformGeometry(_m))
        # Polkern: vom Schuh bis ins Joch (mit Ueberlappung, s. dort).
        _bk2 = GSM["b_kern_mm"]
        _hk2 = max(_rji - _rki + POL_UEBERLAPP_MM, 0.5)
        _kn = Part.makeBox(_hk2, _bk2, axial,
                           App.Vector(_rki, -_bk2 / 2.0, -axial / 2))
        _kn.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), _g)
        _sp_teile.append(_kn)
        # Erregerspule: zwei Querschnitte neben dem Kern.
        _ds2 = GSM["d_spule_mm"]
        for _vz in (-1.0, 1.0):
            _y = _vz * (_bk2 / 2.0 + _ds2 / 2.0)
            _sb = Part.makeBox(max(_rji - _rki, 0.5), _ds2, axial,
                               App.Vector(_rki, _y - _ds2 / 2.0, -axial / 2))
            _sb.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), _g)
            (_spu_a if _i % 2 == 0 else _spu_b).append(_sb)
    _staender = _staender.fuse(_sp_teile)
    _add("Stator", _staender, (0.30, 0.38, 0.52))
    _add("Field_Coils_N", Part.makeCompound(_spu_a), (0.80, 0.42, 0.18))
    _add("Field_Coils_S", Part.makeCompound(_spu_b), (0.35, 0.55, 0.85))


# ── 4. STATOR IRON (with slots) ──────────────────────────────────────────
if GEN_STATOR:
    stator_ring  = Part.makeCylinder(R_so, axial,     App.Vector(0, 0, -axial / 2))
    stator_bore  = Part.makeCylinder(R_si, axial + 4, App.Vector(0, 0, -axial / 2 - 2))
    stator_solid = stator_ring.cut(stator_bore)

    slot_shapes = []
    liner_shapes = []
    _use_profile = (SLOT_OPEN_RATIO < 0.99 or TOOTH_TIP_MM > 0.05 or SLOT_FILLET_MM > 0.05)
    for s in range(n_slots):
        ang = s * dtheta
        m = App.Matrix(); m.rotateZ(ang)
        if _use_profile:
            _b0 = max(0.8, slot_w * SLOT_OPEN_RATIO)
            _h0 = max(0.4, min(TOOTH_TIP_MM, slot_dep * 0.25)) if (SLOT_OPEN_RATIO < 0.99 or TOOTH_TIP_MM > 0.05) else 0.0
            _h1 = _h0 * 0.65
            _hw = slot_w / 2.0
            _hb = _b0 / 2.0
            _x0 = R_si - 0.5
            _x1 = R_si + _h0
            _x2 = R_si + _h0 + _h1
            _x3 = R_si + slot_dep
            _rf = max(0.0, min(SLOT_FILLET_MM, _hw * 0.85, max(0.0, (_x3 - _x2) * 0.45)))
            _pts = [App.Vector(_x0, -_hb, -axial / 2 - 2)]
            if _h0 > 0.0:
                _pts += [App.Vector(_x1, -_hb, -axial / 2 - 2), App.Vector(_x2, -_hw, -axial / 2 - 2)]
            else:
                _pts += [App.Vector(_x0, -_hw, -axial / 2 - 2)]
            if _rf > 0.15:
                _pts.append(App.Vector(_x3 - _rf, -_hw, -axial / 2 - 2))
                for _k in range(1, 5):
                    _a = -math.pi / 2.0 + _k * (math.pi / 8.0)
                    _pts.append(App.Vector(_x3 - _rf + _rf * math.sin(_a + math.pi / 2.0),
                                           -(_hw - _rf) - _rf * math.cos(_a + math.pi / 2.0), -axial / 2 - 2))
                _pts.append(App.Vector(_x3, _hw - _rf, -axial / 2 - 2))
                for _k in range(1, 5):
                    _a = _k * (math.pi / 8.0)
                    _pts.append(App.Vector(_x3 - _rf + _rf * math.cos(_a),
                                           (_hw - _rf) + _rf * math.sin(_a), -axial / 2 - 2))
                _pts.append(App.Vector(_x3 - _rf, _hw, -axial / 2 - 2))
            else:
                _pts += [App.Vector(_x3, -_hw, -axial / 2 - 2), App.Vector(_x3, _hw, -axial / 2 - 2)]
            if _h0 > 0.0:
                _pts += [App.Vector(_x2, _hw, -axial / 2 - 2), App.Vector(_x1, _hb, -axial / 2 - 2), App.Vector(_x0, _hb, -axial / 2 - 2)]
            else:
                _pts += [App.Vector(_x0, _hw, -axial / 2 - 2)]
            _pts.append(_pts[0])
            _wire = Part.makePolygon(_pts)
            _face = Part.Face(_wire)
            slot_box = _face.extrude(App.Vector(0, 0, axial + 4))
        else:
            slot_box = Part.makeBox(slot_dep + 1, slot_w, axial + 4,
                                    App.Vector(R_si - 0.5, -slot_w / 2, -axial / 2 - 2))
        slot_shapes.append(slot_box.transformGeometry(m))

        if SHOW_LINER:
            _lt = min(0.5, max(0.25, ins * 0.6))
            _x_l0 = R_si + (TOOTH_TIP_MM + 0.4 if SLOT_OPEN_RATIO < 0.99 else 0.3)
            _lw = max(1.0, slot_w - 0.05)
            _ld = max(2.0, (R_si + slot_dep - 0.3) - _x_l0)
            _lo = Part.makeBox(_ld, _lw, axial + 0.4, App.Vector(_x_l0, -_lw / 2.0, -axial / 2 - 0.2))
            _li = Part.makeBox(_ld - _lt, max(0.4, _lw - 2 * _lt), axial + 0.8,
                               App.Vector(_x_l0, -max(0.4, _lw - 2 * _lt) / 2.0, -axial / 2 - 0.4))
            liner_shapes.append(_lo.cut(_li).transformGeometry(m))

    stator_solid = stator_solid.cut(Part.makeCompound(slot_shapes))
    if not stator_solid.isValid():
        raise RuntimeError("Stator invalid after slot cuts")
    _add("Stator", stator_solid, (0.35, 0.35, 0.40))
    if liner_shapes:
        _add("Slot_Liner", Part.makeCompound(liner_shapes), (0.95, 0.92, 0.80))

# ── 5. HAIRPIN CONDUCTORS (C lanes/slot, U-crowns + weld tabs, 3-phase) ───
# Each slot holds n_layers radial conductor lanes. At the +z (crown) face a
# U-bridge connects (slot s, lane 2j) → (slot s+coil_pitch, lane 2j+1); at the
# -z face short weld tabs are added. Collision-free by construction:
#   • different lane-pairs occupy separate radial bands (radius increases per lane)
#   • within a band a triangular "chevron" rise guarantees a constant z-gap
#     2H/coil_pitch between tangential neighbours → set H so that exceeds the bar.
z_face  = axial / 2.0
thick   = max(layer_h, cond_w)
clr     = 0.6
# Chevron peak so neighbouring crowns in a lane clear: gap 2H/pitch >= bar + clr.
crown_H = max(10.0, 0.5 * coil_pitch * (thick + clr) * 1.6)
M_seg   = 6
_COL    = [(0.90, 0.45, 0.05), (0.05, 0.75, 0.20), (0.10, 0.30, 0.90)]

# Bahn-Konstanten der geschwungenen Krone (global, damit die Aufweitung je Lage exakt in
# einen Biegewinkel umgerechnet werden kann — sie hängen nur von coil_pitch/crown_H ab).
WH_EBEND = 0.08                                   # θ-Einlauf-Fenster an beiden Bahn-Enden
WH_WAPEX = min(0.18, 0.28 / max(1, coil_pitch)) * (1.0 - WH_EBEND)
WH_HEFF  = crown_H / (1.0 - WH_WAPEX)             # Höhen-Skalierung (Scheitel ≈ crown_H)

def _lane_flare(k):
    # Radiale Aufweitung der Krone für die EINZELNE Lage k (0 = innerste Lage).
    #   wh_spread = 0 → jede Lage bekommt dieselbe Aufweitung wh_flare (bisheriges Verhalten).
    #   wh_spread > 0 → STUFENWEISE Spreizung PRO LAGE: Lage 0 → 1·wh_spread°, Lage 1 →
    #     2·wh_spread°, Lage 2 → 3·…, Lage 3 → 4·… — JEDE Lage fächert um ihren EIGENEN
    #     Winkel auf (nicht mehr paarweise gleich; der Nutzer wollte, dass sich auch Lage 1
    #     und 2 im Winkel unterscheiden). Auf dem Kronen-Arm gilt dr/dz = f/H_eff, also
    #     f = H_eff·tan(α) für den Winkel α.
    # Kollisionsfreiheit bleibt: Hin-Arm (Lage k0) und Rück-Arm (Lage k1=k0+1) einer Krone
    # bekommen jetzt f0<f1; der radiale Kreuzungsabstand wächst dadurch (r1−r0)+(f1−f0)·g ≥
    # r1−r0 — die Bänder divergieren also nur zusätzlich, nie enger.
    if wh_spread <= 1e-9:
        return wh_flare
    a = math.radians(min(60.0, (int(k) + 1) * wh_spread))
    return min(80.0, wh_flare + WH_HEFF * math.tan(a))

wh_flare_max = max([_lane_flare(_k) for _k in range(max(1, n_layers))])

def _r_lane(k):
    _lip_off = (TOOTH_TIP_MM * 1.45 if (SLOT_OPEN_RATIO < 0.99 or TOOTH_TIP_MM > 0.05) else 0.0)
    return R_si + _lip_off + ins + k * (layer_h + ins) + layer_h / 2.0

def _pt(r, th, z):
    return App.Vector(r * math.cos(th), r * math.sin(th), z)

def _bar(p0, p1, w, h):
    # Oriented bar: length along p1-p0, height h along the (perpendicular) radial
    # direction, width w along the binormal — fixed cross-section orientation
    # (no free roll), so bars never wander across lane / axial clearances.
    d = p1.sub(p0); L = d.Length
    if L < 1e-6:
        return None
    ex = App.Vector(d); ex.normalize()
    rad = App.Vector((p0.x + p1.x) / 2.0, (p0.y + p1.y) / 2.0, 0.0)
    if rad.Length < 1e-9:
        rad = App.Vector(1, 0, 0)
    rad.normalize()
    ez = rad.sub(ex * ex.dot(rad))                 # radial part ⟂ length → height axis
    if ez.Length < 1e-9:
        ez = App.Vector(0, 0, 1)
    ez.normalize()
    ey = ez.cross(ex)                              # binormal → width axis
    box = Part.makeBox(L, w, h, App.Vector(0, -w / 2.0, -h / 2.0))
    box.Placement = App.Placement(App.Matrix(
        ex.x, ey.x, ez.x, p0.x,
        ex.y, ey.y, ez.y, p0.y,
        ex.z, ey.z, ez.z, p0.z,
        0, 0, 0, 1))
    return box

def _leg(s, k, out):
    r_in = R_si + ins + k * (layer_h + ins)
    cond = Part.makeBox(layer_h, cond_w, axial,
                        App.Vector(r_in, -cond_w / 2.0, -axial / 2.0))
    m = App.Matrix(); m.rotateZ(s * dtheta)
    out.append(cond.transformGeometry(m))

def _crown(s, k0, k1, out):
    # Hairpin crown: "go" arm rises on the inner lane radius r0, "return" arm
    # descends on the outer lane radius r1, with a short radial step at the apex.
    # Crossing arms of overlapping crowns are therefore always at different radii
    # (r0 vs r1) → no collision; parallel same-arm neighbours keep the z-gap
    # 2H/pitch. (A symmetric single-radius chevron would let go/return arms cross.)
    th0 = s * dtheta; th1 = (s + coil_pitch) * dtheta
    r0 = _r_lane(k0); r1 = _r_lane(k1)
    th_mid = th0 + 0.5 * (th1 - th0)
    half = max(2, M_seg // 2)
    pts = []
    for mseg in range(0, half + 1):                 # ascending arm @ r0
        t = 0.5 * mseg / half
        pts.append(_pt(r0, th0 + t * (th1 - th0), z_face + crown_H * 2.0 * t))
    pts.append(_pt(r1, th_mid, z_face + crown_H))    # radial step at the apex
    for mseg in range(1, half + 1):                 # descending arm @ r1
        t = 0.5 + 0.5 * mseg / half
        pts.append(_pt(r1, th0 + t * (th1 - th0), z_face + crown_H * 2.0 * (1.0 - t)))
    for a in range(len(pts) - 1):
        seg = _bar(pts[a], pts[a + 1], cond_w, layer_h)
        if seg is not None:
            out.append(seg)

def _crown_frame(p_from, p_to, at):
    # Orthonormal frame at a path point: ex=tangent, ez=radial⟂tangent (height),
    # ey=binormal (width) — keeps the conductor cross-section flat (no roll).
    ex = p_to.sub(p_from)
    ex = App.Vector(ex)
    if ex.Length < 1e-9:
        ex = App.Vector(0, 0, 1)
    ex.normalize()
    rad = App.Vector(at.x, at.y, 0.0)
    if rad.Length < 1e-9:
        rad = App.Vector(1, 0, 0)
    rad.normalize()
    ez = rad.sub(ex * ex.dot(rad))
    if ez.Length < 1e-9:
        ez = App.Vector(0, 0, 1)
    ez.normalize()
    return ex, ez.cross(ex), ez

def _crown_rect(at, ey, ez):
    cw2 = cond_w / 2.0; lh2 = layer_h / 2.0
    cs = [App.Vector(at.x + ey.x * cw2 + ez.x * lh2, at.y + ey.y * cw2 + ez.y * lh2, at.z + ey.z * cw2 + ez.z * lh2),
          App.Vector(at.x - ey.x * cw2 + ez.x * lh2, at.y - ey.y * cw2 + ez.y * lh2, at.z - ey.z * cw2 + ez.z * lh2),
          App.Vector(at.x - ey.x * cw2 - ez.x * lh2, at.y - ey.y * cw2 - ez.y * lh2, at.z - ey.z * cw2 - ez.z * lh2),
          App.Vector(at.x + ey.x * cw2 - ez.x * lh2, at.y + ey.y * cw2 - ez.y * lh2, at.z + ey.z * cw2 - ez.z * lh2)]
    return Part.makePolygon(cs + [cs[0]])

def _crown_swept(s, k0, k1, out):
    # Winding head as ONE continuous SMOOTH sweep (durchgezogener Zugkörper).
    # Path design (collision-safe by construction):
    #   • straight chevron arms (constant slope) keep the 2H/pitch z-gap between
    #     tangential same-lane neighbours exactly as the box chevron does;
    #   • the r0→r1 radial hand-over is a smoothstep inside a C1 parabolic apex
    #     window |t-0.5| <= w_apex < 1/(2·pitch), i.e. STRICTLY inside the
    #     innermost go/return arm crossing (at t = 0.5 ± m/(2·pitch)) — crossing
    #     arms therefore still sit on separate radii r0 vs r1;
    #   • the outward flare is a pure function of the height profile h(t)
    #     (identical on both arms at equal z), so the radial gap at any crossing
    #     stays exactly r1−r0 — the same invariant the old step-apex path had.
    # Sweep: SMOOTH loft (ruled=False) — the historical ballooning that forced
    # ruled=True came from the instantaneous r0→r1 apex step, which no longer
    # exists; an analytic volume gate (path length × cross-section) still catches
    # any overshoot. Fallbacks: ruled loft → box chevron _crown.
    if wh_style == "box":
        _crown(s, k0, k1, out); return
    th0 = s * dtheta; th1 = (s + coil_pitch) * dtheta
    r0 = _r_lane(k0); r1 = _r_lane(k1)
    f0 = _lane_flare(k0); f1 = _lane_flare(k1)     # per-Lage: Hin-Arm f0, Rück-Arm f1
    dr = r1 - r0
    e_bend = WH_EBEND                                # θ-easing window at both path ends
    # Apex window in t-space. The θ-easing compresses the mid region by (1−e), so a
    # t-window maps to a WIDER θ-window (×1/(1−e)) — scale by (1−e) so the window
    # stays clear of the innermost arm crossing at θ-fraction 0.5 − 1/(2·pitch)
    # (0.28/pitch leaves a 0.22/pitch θ-margin; 0.35 unscaled overlapped at s36).
    w_apex = WH_WAPEX
    H_eff = WH_HEFF                                  # cap-sag compensation → peak ≈ crown_H
    # Path samples grouped into 5 C²-clean segments: bend | arm | apex | arm | bend.
    # Each is lofted SEPARATELY below — one global smooth loft rings (the B-spline
    # interpolates ALL sections globally, and the end-bend curvature jumps made the
    # surface oscillate ±0.2–0.4 mm along the whole arm, eating the 0.8 mm lane
    # gaps → widespread pin grazes). Boundary sections are shared → seams are
    # tangent-continuous and invisible.
    e = e_bend; w = w_apex
    ts = []
    for (ta, tb, n_s) in ((0.0, e, 6), (e, 0.5 - w, 10), (0.5 - w, 0.5 + w, 9),
                          (0.5 + w, 1.0 - e, 10), (1.0 - e, 1.0, 6)):
        for i in range(n_s):
            ts.append(ta + (tb - ta) * i / float(n_s))
    ts.append(1.0)
    h_b = 2.0 * e_bend                               # h at the end of the θ-bend
    pts = [_pt(r0, th0, z_face - 1.2)]               # embedded in the own leg → seamless
    for t in ts:
        u = t - 0.5
        if abs(u) >= w_apex:                         # straight arm
            h = 1.0 - 2.0 * abs(u)
        else:                                        # C1 parabolic apex cap
            h = (1.0 - w_apex) - u * u / w_apex
        if u <= -w_apex:
            b = 0.0
        elif u >= w_apex:
            b = 1.0
        else:                                        # smoothstep radial hand-over
            q = (u + w_apex) / (2.0 * w_apex)
            b = q * q * (3.0 - 2.0 * q)
        # θ easing: s'(0)=s'(1)=0 → the crown LEAVES/ENTERS the slot bar exactly
        # vertically (tangent = leg axis, cross-section = leg cross-section), then
        # bends C1-continuously into the arm — no more kinked butt joint.
        if t < e_bend:
            s_t = t * t / (2.0 * e_bend) / (1.0 - e_bend)
        elif t > 1.0 - e_bend:
            tt = 1.0 - t
            s_t = 1.0 - tt * tt / (2.0 * e_bend) / (1.0 - e_bend)
        else:
            s_t = (t - 0.5 * e_bend) / (1.0 - e_bend)
        # Flare: LINEAR in h on the arms (pure function of h → equal flare on both
        # arms at equal z, so every crossing keeps its r1−r0 radial gap — the
        # behaviour the ruled baseline validated); only below the bend end (h<h_b,
        # no crossings there) it blends cubically to slope 0 so r'(0)=0 and the
        # slot exit stays truly straight.
        if h >= h_b:
            g = h
        else:
            x = h / h_b
            g = h_b * (2.0 * x * x - x * x * x)
        f = f0 + b * (f1 - f0)                    # Aufweitung folgt der Lage (Hin→Rück)
        pts.append(_pt(r0 + b * dr + f * g, th0 + s_t * (th1 - th0),
                       z_face + H_eff * h))
    pts.append(_pt(r1, th1, z_face - 1.2))           # embedded return-leg end
    try:
        n = len(pts); secs = []
        for i in range(n):
            pf = pts[i - 1] if i > 0 else pts[i]
            pn = pts[i + 1] if i < n - 1 else pts[i]
            _ex, ey, ez = _crown_frame(pf, pn, pts[i])
            secs.append(_crown_rect(pts[i], ey, ez))
        cuts = (0, 7, 17, 26, 36, n - 1)             # embed+bend | arm | apex | arm | bend+embed
        solids = []
        for a in range(len(cuts) - 1):
            sl = secs[cuts[a]:cuts[a + 1] + 1]
            pl = sum(pts[i + 1].sub(pts[i]).Length for i in range(cuts[a], cuts[a + 1]))
            v_ref = pl * cond_w * layer_h
            sol = None
            try:
                sol = Part.makeLoft(sl, True, False)  # smooth loft per segment
                if not (sol and sol.isValid()
                        and 0.6 * v_ref < sol.Volume < 1.6 * v_ref):
                    sol = None                        # balloon / degenerate
            except Exception:
                sol = None
            if sol is None:
                solids = None; break
            solids.append(sol)
        if solids:
            out.extend(solids); return
        solid = Part.makeLoft(secs, True, True)       # fallback: one ruled loft
        if solid and solid.isValid() and solid.Volume > 1e-6:
            out.append(solid); return
    except Exception:
        pass
    _crown(s, k0, k1, out)                            # fallback: box chevron

def _tab_box(s, k, out):
    # Fallback: single angled bar (the old look — overlaps the leg end visibly).
    th0 = s * dtheta; r = _r_lane(k)
    direction = 1.0 if (k % 2 == 0) else -1.0
    p0 = _pt(r, th0, -z_face)
    p1 = _pt(r, th0 + direction * 0.30 * dtheta, -z_face - (6.0 + k * 1.5))
    seg = _bar(p0, p1, cond_w, layer_h)
    if seg is not None:
        out.append(seg)

def _tab(s, k, out):
    # Weld side (Schweißseite) with the REAL hairpin twist: every leg end leaves
    # the slot straight down, bends into a sloped tangential ramp that twists it
    # by HALF a coil pitch (all lanes the SAME direction — the standard weld
    # twist), then runs STRAIGHT parallel to the motor axis as the weld tip.
    # After the y/2 twist the return leg of pin(s−pitch) (lane 2j+1) and the go
    # leg of pin(s) (lane 2j) — both in slot s — end SIDE BY SIDE at the same θ;
    # over the last ramp quarter the pair CONVERGES radially (even lane out, odd
    # lane in) to a 0.12 mm light gap, so the welded pair visibly meets without a
    # boolean overlap. Collision-free like the crown arms: the ramp slope equals
    # the crown-arm slope (H_w = crown_H over y/2 slots ⇒ z-gap 2H/pitch between
    # slot neighbours), all ramps in a lane are PARALLEL (same direction — they
    # never cross), lanes sit on separate radii, and a tip at θ = s+y/2 hangs
    # ≥ H_w/(y/2) below any ramp still passing overhead.
    if wh_style == "box":
        _tab_box(s, k, out); return
    th0 = s * dtheta; r = _r_lane(k)
    span = 0.5 * coil_pitch * dtheta                 # half coil pitch twist
    H_w = crown_H                                    # ⇒ ramp slope = crown-arm slope
    t_w = 8.0                                        # straight weld tip ∥ axis
    conv = (ins * 0.5 - 0.06) * (1.0 if (k % 2 == 0) else -1.0)
    # Spreizung AUCH auf der Schweißseite: die Lagen-PAARE fächern radial nach außen auf,
    # während die Rampe in −z abläuft (∝ Rampenhöhe, wie der Kronen-Arm). Beide Beine EINES
    # Schweißpaares (Lage 2j und 2j+1) teilen dieselbe Aufweitung f_weld → der Schweißpunkt
    # trifft weiterhin zusammen (per-Lage würde die zu verschweißenden Enden auseinander-
    # ziehen); verschiedene Paare fächern auf. 0 = aus (historisch parallel).
    if wh_spread > 1e-9:
        a_w = math.radians(min(60.0, (int(k) // 2 + 1) * wh_spread))
        f_weld = H_w * math.tan(a_w)
    else:
        f_weld = 0.0
    e = 0.22                                         # bend easing at ramp start/end
    ts = []
    for (ta, tb, n_s) in ((0.0, e, 4), (e, 1.0 - e, 7), (1.0 - e, 1.0, 4)):
        for i in range(n_s):
            ts.append(ta + (tb - ta) * i / float(n_s))
    ts.append(1.0)
    pts = [_pt(r, th0, -z_face + 1.2)]               # embedded in the own leg
    for t in ts:
        if t < e:                                    # vertical slot exit
            s_t = t * t / (2.0 * e) / (1.0 - e)
        elif t > 1.0 - e:                            # ease out → vertical tip
            tt = 1.0 - t
            s_t = 1.0 - tt * tt / (2.0 * e) / (1.0 - e)
        else:
            s_t = (t - 0.5 * e) / (1.0 - e)
        c = 0.0                                      # radial pair convergence
        if t > 0.75:
            q = (t - 0.75) / 0.25
            c = conv * q * q * (3.0 - 2.0 * q)
        fw = f_weld * (t * t * (3.0 - 2.0 * t))      # Spreizung wächst glatt mit der Rampe
        pts.append(_pt(r + c + fw, th0 + span * s_t, -z_face - H_w * t))
    pts.append(_pt(r + conv + f_weld, th0 + span, -z_face - H_w - t_w))   # weld tip end
    try:
        n = len(pts); secs = []
        for i in range(n):
            pf = pts[i - 1] if i > 0 else pts[i]
            pn = pts[i + 1] if i < n - 1 else pts[i]
            _ex, ey, ez = _crown_frame(pf, pn, pts[i])
            secs.append(_crown_rect(pts[i], ey, ez))
        cuts = (0, 5, 12, 16, n - 1)                 # bend | ramp | bend | tip
        solids = []
        for a in range(len(cuts) - 1):
            sl = secs[cuts[a]:cuts[a + 1] + 1]
            pl = sum(pts[i + 1].sub(pts[i]).Length for i in range(cuts[a], cuts[a + 1]))
            v_ref = pl * cond_w * layer_h
            sol = None
            try:
                sol = Part.makeLoft(sl, True, False)  # smooth loft per segment
                if not (sol and sol.isValid()
                        and 0.6 * v_ref < sol.Volume < 1.6 * v_ref):
                    sol = None
            except Exception:
                sol = None
            if sol is None:
                solids = None; break
            solids.append(sol)
        if solids:
            out.extend(solids); return
        solid = Part.makeLoft(secs, True, True)       # fallback: one ruled loft
        if solid and solid.isValid() and solid.Volume > 1e-6:
            out.append(solid); return
    except Exception:
        pass
    _tab_box(s, k, out)

# Build physical U-pins (each = one continuous conductor): leg(s,2j) + crown +
# leg(s+pitch,2j+1) + weld tabs. Pins partition all legs uniquely. The U-crown
# (winding head) is only added when GEN_WHEAD — otherwise the slot bars + weld
# tabs are emitted without the over-hang loop (straight conductors only).
# ── 5b. RUNDDRAHT — Nutbuendel statt einzelner Staebe ────────────────────────
#
# Eine gewickelte Maschine hat je Nut zwanzig bis zweihundert duenne Windungen.
# Sie einzeln zu zeichnen waere weder machbar noch aussagekraeftig: was an einer
# Runddrahtwicklung geometrisch zaehlt, ist das ausgefuellte Kupfervolumen in
# der Nut und der Wickelkopf, den es aussen braucht. Genau das wird gezeichnet
# -- ein Buendel je Nut (Querschnitt = Nutquerschnitt mal Fuellfaktor) und je
# Stirnseite ein Ring, dessen axiale Laenge aus ``ema_wicklung`` kommt.
#
# Das ist ausdruecklich KEINE Wicklung mit einzelnen Draehten, und es gibt sich
# auch nicht als eine aus: die Koerper heissen „Bundle" und „EndWinding".
if WINDING_TYPE == "rundraht" and GEN_HAIRPIN:
    _fill_h = slot_dep - 2.0 - ins            # nutzbare Nuttiefe
    _fill_w = slot_w - 2.0 * ins              # nutzbare Nutbreite
    # Der Fuellfaktor wird auf die TIEFE gelegt, nicht auf die Breite: eine
    # gewickelte Nut ist von unten her gefuellt, darueber sitzt der Nutkeil.
    # Der gezeichnete Querschnitt ist damit genau die Kupferflaeche aus
    # ``ema_wicklung`` -- und sieht auch so aus, wie er ist.
    _b_h = _fill_h * RD_FUELL
    _r0  = R_si + ins
    _bund, _wk = [], []
    for s in range(min(n_slots, WH_SLOT_LIMIT)):
        th = s * (2 * math.pi / n_slots)
        box = Part.makeBox(_b_h, _fill_w, axial,
                           App.Vector(_r0, -_fill_w / 2.0, -axial / 2.0))
        box.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), math.degrees(th))
        _bund.append(box)
    for _sd in (-1.0, 1.0):
        if not GEN_WHEAD:
            break
        z0 = (axial / 2.0) if _sd > 0 else (-axial / 2.0 - RD_WK_AXIAL)
        ring = Part.makeCylinder(_r0 + _b_h, RD_WK_AXIAL, App.Vector(0, 0, z0))
        ring = ring.cut(Part.makeCylinder(_r0, RD_WK_AXIAL + 2, App.Vector(0, 0, z0 - 1)))
        _wk.append(ring)
    if _bund:
        _add("Winding_Bundles", Part.makeCompound(_bund), _COL[0])
    if _wk:
        _add("Winding_EndWinding", Part.makeCompound(_wk), _COL[1])

if GEN_HAIRPIN and WINDING_TYPE != "rundraht":
    pins = []
    for s in range(min(n_slots, WH_SLOT_LIMIT)):
        for j in range(n_layers // 2):
            segs = []
            k0 = 2 * j; k1 = 2 * j + 1
            s2 = (s + coil_pitch) % n_slots
            _leg(s, k0, segs); _tab(s, k0, segs)
            if GEN_WHEAD:
                _crown_swept(s, k0, k1, segs)
            _leg(s2, k1, segs); _tab(s2, k1, segs)
            pins.append((s % 3, segs))

    if WIND_DEBUG:
        for _pi, (_ph, _segs) in enumerate(pins):
            if _segs:
                _add("Pin_%03d" % _pi, Part.makeCompound(_segs), _COL[_ph])
    else:
        ph_shapes = [[], [], []]
        for _ph, _segs in pins:
            ph_shapes[_ph].extend(_segs)
        for (shapes, rgb, name) in zip(ph_shapes, _COL,
                                       ["Coils_A", "Coils_B", "Coils_C"]):
            if shapes:
                compound = Part.makeCompound(shapes) if len(shapes) > 1 else shapes[0]
                _add(name, compound, rgb)

# ── 6. BEARINGS (A=−z / B=+z) — simplified ring on the shaft, outboard of stack ──
if GEN_BEAR_A or GEN_BEAR_B:
    b_or = (bearing_od / 2.0) if bearing_od > 0 else (R_shaft + 14.0)
    b_or = max(b_or, R_shaft + 4.0)
    for _sd, _flag, _nm in ((-1.0, GEN_BEAR_A, "Bearing_A"), (1.0, GEN_BEAR_B, "Bearing_B")):
        if not _flag:
            continue
        z0 = -(axial / 2.0 + bearing_gap + bearing_w) if _sd < 0 else (axial / 2.0 + bearing_gap)
        ring = Part.makeCylinder(b_or, bearing_w, App.Vector(0, 0, z0))
        ring = ring.cut(Part.makeCylinder(R_shaft, bearing_w + 2, App.Vector(0, 0, z0 - 1)))
        _add(_nm, ring, (0.55, 0.56, 0.60))

# ── 7. WINDING-HEAD INSULATION PAPER — thin shell hugging the crown OD (+z) ──
if GEN_INSUL and GEN_HAIRPIN and GEN_WHEAD and WINDING_TYPE != "rundraht":
    r_env = R_si + slot_dep + 2.0 * wh_flare_max + 1.5   # weiteste (äußerste) Lage umschließen
    z_lo  = z_face - insul_thk
    z_hi  = z_face + crown_H + insul_thk
    sleeve = Part.makeCylinder(r_env + insul_thk, z_hi - z_lo, App.Vector(0, 0, z_lo))
    sleeve = sleeve.cut(Part.makeCylinder(r_env, z_hi - z_lo + 2, App.Vector(0, 0, z_lo - 1)))
    _add("Insulation_WH", sleeve, (0.93, 0.86, 0.55))

# ── SAVE ─────────────────────────────────────────────────────────────────
doc.recompute()

_rotor_obj = doc.getObject("Rotor")   # may be absent (rotor iron toggled off)
if _rotor_obj is not None:
    _rotor_shape = _rotor_obj.Shape
    _faces = []
    for _i, _f in enumerate(_rotor_shape.Faces):
        try:
            _n = _f.normalAt(0, 0); _c = _f.CenterOfMass
            _faces.append({{"index": _i, "area_mm2": round(_f.Area, 2),
                            "centroid": {{"x": round(_c.x,2),"y": round(_c.y,2),"z": round(_c.z,2)}},
                            "normal":   {{"x": round(_n.x,3),"y": round(_n.y,3),"z": round(_n.z,3)}}}})
        except Exception:
            pass
    print("CAD_FACES:" + _json.dumps(_faces))
    print(f"CAD_VOLUME:{{_rotor_shape.Volume:.2f}}")
else:
    print("CAD_FACES:[]")
    print("CAD_VOLUME:0.00")
doc.saveAs(r"{save_path}")
print("SAVED:{save_path}")

# ── STEP export (alongside .FCStd) ───────────────────────────────────────
try:
    _step_path = r"{save_path}".rsplit(".", 1)[0] + ".step"
    _shapes = [o.Shape for o in doc.Objects
               if hasattr(o, "Shape") and o.Shape and not o.Shape.isNull()]
    if _shapes:
        Part.makeCompound(_shapes).exportStep(_step_path)
        print("STEP_SAVED:" + _step_path)
except Exception as _se:
    print("STEP_FAIL:" + str(_se))

print("CAD_SUCCESS")
"""


_COMPONENT_KEYS = ("shaft", "rotor", "stator", "magnets", "winding")


def build_winding_head_stl_script(geom: dict, axial_len: float, save_path: str,
                                  stl_dir: str, section_slots: int = 3,
                                  include_core: bool = True,
                                  wedge_margin_deg: float = 8.0,
                                  components: dict = None, cut: dict = None,
                                  view_mode: str = "section",
                                  hidden_pins=None, winding_full: bool = False) -> str:
    """FreeCAD-Skript, das einen (ggf. aufgeschnittenen) Motor baut und **je Bauteil-Klasse eine
    eigene STL-Datei** in ``stl_dir`` exportiert — Kollisions-/Kontextgeometrie für die Blender-
    Spritzöl-Simulation. Getrennte Dateien (statt EINER gemergten Compound) sind nötig, damit
    Blender jedem Bauteil sein ECHTES Material geben kann (Magnete unterscheiden sich sonst nicht
    vom Rotoreisen, Hairpin-Beine in den Nuten nicht vom Stator — eine reine Radius-/Achsheuristik
    auf einem gemergten Mesh kann das nicht).

    Bauteil-Steuerung (Nutzer-Häkchenlisten):
      * ``components`` — was GEBAUT/angezeigt wird: ``{shaft,rotor,stator,magnets,winding}`` bool.
        (Fällt auf ``include_core`` zurück, wenn None — Kern nur bei include_core, Wickelkopf immer.)
      * ``cut`` — welche der gebauten Bauteile AUFGESCHNITTEN werden (Rest bleibt ganz), gleiche Keys.
      * ``view_mode`` — ``"section"`` (Keil-Ausschnitt: geschnittene Bauteile werden auf das
        Tortenstück reduziert) oder ``"full"`` (voller 360°-Kern: geschnittene Bauteile bekommen ein
        Tortenstück HERAUSgeschnitten = klassischer Cutaway; Rest voller Ring).
      * ``hidden_pins`` — Menge von Pin-Indizes (``Pin_%03d``), die aus dem Wickelkopf AUSGESCHLOSSEN
        werden (Untermenü „einzelne Hairpins ein-/ausblenden").
      * ``winding_full`` — der Wickelkopf wird (wie die anderen Bauteile) als **voller 360°-Ring**
        aufgebaut (``hairpin_slot_limit = alle Nuten``) statt nur über den Ausschnitt
        (``section_slots``) — teurer (jede Nut ist ein eigener Hairpin-Lofting-Bau), aber „behandelt
        wie die anderen Bauteile".

    Marker ``STL_PARTS:<json>`` — ``{{"<key>": "<dateiname>.stl", …}}`` für jedes Bauteil mit Inhalt
    (nur die tatsächlich geschriebenen Dateien, relativ zu ``stl_dir``). Grobe ``MeshPart``-
    Tessellation (nicht ``exportStl`` default = Hunderte MB).
    """
    g = dict(geom)
    core = bool(include_core)
    comp = components if isinstance(components, dict) else None
    def _show(k, dflt):
        return bool(comp.get(k, dflt)) if comp is not None else dflt
    show_shaft   = _show("shaft",   core)
    show_rotor   = _show("rotor",   core)
    show_stator  = _show("stator",  core)
    show_magnets = _show("magnets", core)
    show_winding = _show("winding", True)
    g.update(genShaft=show_shaft, genRotorIron=show_rotor, genMagnets=show_magnets,
             genStatorIron=show_stator, genHairpins=show_winding, genWindingHeads=show_winding,
             genBearingA=False, genBearingB=False,
             genInsulation=False, genBalanceBolts=False,
             genFluxBarrierQ=False, genFluxBarrierD=False)
    # Welche Bauteile aufgeschnitten werden. Default = alle (reproduziert den bisherigen Keil).
    if cut is None:
        cut_keys = list(_COMPONENT_KEYS)
    else:
        cut_keys = [k for k in _COMPONENT_KEYS if bool(cut.get(k, True))]
    vm = "full" if str(view_mode) == "full" else "section"
    n_slots_total = int(geom.get("slots", 12))
    sec = n_slots_total if winding_full else max(1, min(n_slots_total, int(section_slots)))
    hidden = sorted({int(i) for i in (hidden_pins or [])})
    base = build_full_motor_script(g, axial_len, save_path, winding_debug=True,
                                   hairpin_slot_limit=sec)
    epilogue = f"""
# ── STL export: component-aware motor cutaway for the Blender oil-spray sim ──
import math as _m, json as _j, os as _os
try:
    import MeshPart
    _os.makedirs(r"{stl_dir}", exist_ok=True)
    _CUTSET = {cut_keys!r}
    _VIEW   = {vm!r}
    _HIDDEN_PINS = set({hidden!r})
    def _classify(_nm):
        if _nm == "Shaft":  return "shaft"
        if _nm == "Rotor":  return "rotor"
        if _nm == "Stator": return "stator"
        if _nm.startswith("Magnet"): return "magnets"
        if _nm.startswith("Pin_") or _nm.startswith("Coils"): return "winding"
        return None
    def _pin_index(_nm):
        if _nm.startswith("Pin_"):
            try: return int(_nm[4:])
            except ValueError: return None
        return None
    # Winkelbereich des Ausschnitts: rein GEOMETRISCH aus der Nutteilung (dtheta/n_slots) statt
    # aus den tatsaechlich gebauten Wickelkopf-Pins abgeleitet (frueher ".Shape.Vertexes" der
    # Pin-Objekte). Zwei Gruende: (1) bei winding_full=True existieren ALLE Nuten-Pins (nicht nur
    # der Ausschnitt) -- ihre Winkelspanne umspannt dann fast den vollen Kreis, der "Keil" wuerde
    # zum Vollzylinder und schneidet beim Cutaway (view_mode=full) den GESAMTEN Rotor/Stator/
    # Magnete weg (Volumen 0, komplett verschwunden -- reproduziert). (2) ".Vertexes" wertet die
    # Shape-Geometrie aus und konnte bei einer entarteten BSpline-Kronenflaeche denselben "Spline
    # curve: Knots interval values too close"-Fehler werfen wie die spaetere Vernetzung.
    # Die sichtbare Ausschnittgroesse folgt jetzt IMMER der angeforderten Nutenanzahl
    # ({section_slots!r}), UNABHAENGIG von winding_full, plus coil_pitch-Ueberhang fuer die
    # Wickelkopf-Kronen (Nut s -> Nut s+coil_pitch).
    _wedge_slots = max(1, min(n_slots, {int(section_slots)}))
    _hi_slot = (_wedge_slots - 1) + coil_pitch
    _mrg = _m.radians({float(wedge_margin_deg)})
    _th0 = 0.0 * dtheta - _mrg
    _span = min(358.0, _m.degrees((_hi_slot * dtheta + _mrg) - _th0))
    # Tortenstück (Sektor-Zylinder), zentriert auf den Wickelkopf-Ausschnitt.
    _R = R_so * 1.4
    _H = axial + 6.0 * crown_H
    _wedge = Part.makeCylinder(_R, _H, App.Vector(0, 0, -_H/2), App.Vector(0, 0, 1), _span)
    # Placement statt transformGeometry: der Tortenstück-Zylinder ist eine getrimmte
    # (Teil-)Zylinderflaeche, und transformGeometry baut die zugrundeliegende B-Rep-Geometrie
    # bei einem beliebigen (nicht-rechten) Rotationswinkel _th0 komplett neu -- das degeneriert
    # bei bestimmten Winkeln zu einer BSpline-Flaeche mit "Knots interval values too close"
    # (reproduziert: exakt diese Zeile, Part.OCCError). Placement ist eine reine Starrkoerper-
    # Transformation (nur Koordinatenrahmen, keine Geometrie-Neuberechnung) und daher robust --
    # bei achsparallelen Boxen (Magnete/Zaehne/Nuten) anderswo im Skript ist transformGeometry
    # unkritisch (rein planare Flaechen), NUR der teilzylindrische Keil ist betroffen.
    _wedge.Placement = App.Placement(App.Vector(0, 0, 0), App.Rotation(App.Vector(0, 0, 1), _m.degrees(_th0)))
    _kept_by_key = {{}}
    for _o in doc.Objects:
        if not (hasattr(_o, "Shape") and _o.Shape and not _o.Shape.isNull()):
            continue
        _cp = _classify(_o.Name)
        if _cp is None:
            continue
        if _cp == "winding":
            _pi = _pin_index(_o.Name)
            if _pi is not None and _pi in _HIDDEN_PINS:
                continue
        _in_cut = _cp in _CUTSET
        try:
            if _cp == "winding":
                # Wickelkopf ist ohnehin nur der Ausschnitt (bzw. der volle Ring bei winding_full):
                # im Keil-Modus auf das Tortenstück trimmen, im Voll-Modus so lassen.
                _s = _o.Shape.common(_wedge) if _VIEW == "section" and not {winding_full!r} else _o.Shape
            elif _VIEW == "section":
                # Keil-Ausschnitt: geschnittene Bauteile → nur das Tortenstück; Rest voller Ring.
                _s = _o.Shape.common(_wedge) if _in_cut else _o.Shape
            else:
                # Voller 360°-Kern: geschnittene Bauteile → Tortenstück HERAUSschneiden (Cutaway);
                # Rest voller Ring.
                _s = _o.Shape.cut(_wedge) if _in_cut else _o.Shape
            if _s is not None and not _s.isNull() and _s.Volume > 1e-3:
                _kept_by_key.setdefault(_cp, []).append(_s)
        except Exception:
            pass
    # Automatismus gegen entartete Einzel-Flaechen ("Spline curve: Knots interval values too
    # close" -- eine seltene degenerierte BSpline-Wickelkopf-Krone/-Lasche): frueher liess EIN
    # kaputtes Teil-Shape den GESAMTEN Bauteil-Export (und damit die ganze Oelspritz-Simulation)
    # scheitern. Jetzt: erst als Kompound versuchen (schnell, Normalfall); scheitert das, jedes
    # Teil-Shape EINZELN vernetzen und NUR die defekten ueberspringen statt das Bauteil zu
    # verwerfen; scheitert ein ganzes Bauteil (kein Teil-Shape vernetzbar), dieses Bauteil
    # ueberspringen statt den kompletten Export (alle anderen Bauteile) mitzureissen.
    _parts = {{}}
    for _key, _shapes in _kept_by_key.items():
        try:
            _shape = Part.makeCompound(_shapes) if len(_shapes) > 1 else _shapes[0]
            if _shape is None or _shape.isNull():
                continue
            _fname = _key + ".stl"
            _fpath = _os.path.join(r"{stl_dir}", _fname)
            try:
                _msh = MeshPart.meshFromShape(Shape=_shape, LinearDeflection=0.6,
                                              AngularDeflection=0.6, Relative=False)
                _msh.write(_fpath)
            except Exception as _me:
                print("STL_STAGE:MeshPart fehlgeschlagen fuer %s (%s), exportStl-Fallback" % (_key, _me))
                try:
                    _shape.exportStl(_fpath)
                except Exception as _ee:
                    print("STL_STAGE:exportStl fuer %s ebenfalls fehlgeschlagen (%s), "
                          "Teil-Shapes einzeln pruefen" % (_key, _ee))
                    _ok_shapes = []
                    for _si, _sh in enumerate(_shapes):
                        try:
                            _sm = MeshPart.meshFromShape(Shape=_sh, LinearDeflection=0.6,
                                                         AngularDeflection=0.6, Relative=False)
                            if _sm and _sm.CountPoints > 0:
                                _ok_shapes.append(_sh)
                            else:
                                print("STL_STAGE:Teil-Shape %d von %s leer vernetzt, uebersprungen"
                                      % (_si, _key))
                        except Exception:
                            print("STL_STAGE:Teil-Shape %d von %s uebersprungen (defekte Geometrie)"
                                  % (_si, _key))
                    if not _ok_shapes:
                        print("STL_STAGE:%s komplett uebersprungen (kein Teil-Shape vernetzbar)" % _key)
                        continue
                    _shape2 = Part.makeCompound(_ok_shapes) if len(_ok_shapes) > 1 else _ok_shapes[0]
                    _msh2 = MeshPart.meshFromShape(Shape=_shape2, LinearDeflection=0.6,
                                                   AngularDeflection=0.6, Relative=False)
                    _msh2.write(_fpath)
            _parts[_key] = _fname
        except Exception as _ke:
            print("STL_STAGE:Bauteil %s uebersprungen (%s)" % (_key, _ke))
    if _parts:
        print("STL_PARTS:" + _j.dumps(_parts))
    else:
        print("STL_FAIL:empty section")
except Exception as _se:
    print("STL_FAIL:" + str(_se))
"""
    return base + epilogue


def build_rotor_fem_script(fcstd_path: str, rpm: float,
                            material_props: dict, save_dir: str,
                            mesh_mm: float = 4.0,
                            magnet_walls: list | None = None,
                            magnet_tol_mm: float = 0.12) -> str:
    """Return FreeCAD Python code for centrifugal structural FEM of the rotor.

    mesh_mm : Gmsh CharacteristicLengthMax [mm] — smaller = finer mesh = higher
              spatial resolution (esp. at the magnet-pocket bridges where the peak
              stress concentrates). Default 4.0. The element ORDER is left at
              FreeCAD's default (2nd-order tets); setting it explicitly was found to
              make CalculiX emit a results-less .frd.

    magnet_walls : die belasteten Magnettaschenwaende aus
              ``ema_magnetlast.waende(geom, axial, rpm)``. **Ohne sie rechnet die
              FEM nur die Fliehkraft des BLECHS** — die Magnete sind in diesem
              Modell Luft, obwohl der Magnet das schwerste Einzelteil im Laeufer
              ist und sein Gewicht am duennsten Steg haengt (gemessen am frischen
              Payload: 17,5 kN je Magnet bei 12.000 1/min gegen eine
              Ringspannung von 93,6 MPa — die vergessene Last ist der groessere
              Posten). Die Knotenauswahl laeuft mit DEMSELBEN Quelltext wie im
              Hauptprozess (``ema_magnetlast.KERN``, hier woertlich eingesetzt);
              eine Abschrift waere die Stelle, an der die beiden Rechensaetze
              auseinanderlaufen, ohne dass es jemand merkt.
    """
    mat_json = json.dumps(material_props)
    mesh_mm  = max(0.8, min(8.0, float(mesh_mm)))   # clamp to a sane build range
    walls_json = json.dumps(magnet_walls or [])
    # Density in t/mm³ for CalculiX (mm/N/MPa unit system)
    density_str = material_props.get("Density", "7700 kg/m^3")
    density_kg_m3 = float(str(density_str).split()[0])
    density_t_mm3 = density_kg_m3 / 1e12  # 1 kg/m³ = 1e-12 t/mm³

    return (f"""\
import FreeCAD as App
import ObjectsFem
import json, os, sys, traceback

doc = App.openDocument(r"{fcstd_path}")
# Rotor strength only: mesh EXCLUSIVELY the rotor iron ("Rotor"). The winding
# heads (stator hairpin conductors), stator iron and magnets must NOT be part of
# the centrifugal FEM, so never fall back to another Part::Feature (Stator / Pin_*
# / Shaft) — if "Rotor" is missing, fail cleanly instead of meshing the wrong body.
part = doc.getObject("Rotor")
if not part:
    print("ERROR: no Rotor object for structural FEM")
    print("FEM_RESULT:" + json.dumps({{"solver_status": "FAILED", "error": "no Rotor part"}}))
    sys.exit(1)

analysis = ObjectsFem.makeAnalysis(doc, "Analysis")

mat = ObjectsFem.makeMaterialSolid(doc, "Material")
mat.Material = {mat_json}
analysis.addObject(mat)

# Fix the bore (shaft seat). Works for ANY connection profile (cylinder / spline /
# polygon): the bore faces are the innermost ones — pick every face whose largest
# vertex radius is within 1.5× of the smallest such radius. (A non-cylindrical bore
# has no single Cylinder face, so the old "smallest Cylinder.Radius" search fails.)
def _face_max_r(f):
    try:
        return max((v.Point.x ** 2 + v.Point.y ** 2) ** 0.5 for v in f.Vertexes)
    except Exception:
        return 1e9
_fr = [(_face_max_r(f), i) for i, f in enumerate(part.Shape.Faces)]
_rmin = min((r for r, _ in _fr), default=0.0)
fixed_refs = [(part, f"Face{{i+1}}") for r, i in _fr if r <= _rmin * 1.5 + 0.5]
if not fixed_refs:
    fixed_refs = [(part, "Face1")]
print(f"BORE_FIX_FACES: {{len(fixed_refs)}} (rmin={{_rmin:.2f}} mm)")

fixed = ObjectsFem.makeConstraintFixed(doc, "Fixed")
fixed.References = fixed_refs
analysis.addObject(fixed)

# Mesh + solve with a ROBUSTNESS LADDER. Thin iron bridges between aggressive
# multi-layer magnet pockets make a single Gmsh+CalculiX attempt flaky (degenerate
# tets → CalculiX writes a results-less .frd). Mitigations: (a) turn ON Gmsh's
# Netgen + standard mesh optimisers, a curvature-based size and a minimum element
# length so the thin bridges get well-shaped elements; (b) RETRY with finer/coarser
# mesh sizes until the .frd actually contains a DISP result block. Element ORDER is
# left at FreeCAD's default (setting it explicitly produced a results-less .frd).
import math as _m
from femmesh.gmshtools import GmshTools
from femtools.ccxtools import FemToolsCcx

mesh = ObjectsFem.makeMeshGmsh(doc, "Mesh")
mesh.Shape = part
analysis.addObject(mesh)
solver = ObjectsFem.makeSolverCalculiXCcxTools(doc, "CalculiX")
analysis.addObject(solver)
doc.recompute()

_omega  = {rpm} * 2 * _m.pi / 60     # rad/s
_omega2 = _omega ** 2                  # rad²/s² (CalculiX CENTRIF unit)
_rho    = {density_t_mm3:.6e}          # t/mm³  (CalculiX density unit)
_work   = os.path.join(r"{save_dir}", "ccx_rotor")
os.makedirs(_work, exist_ok=True)
_ml_tol = {magnet_tol_mm!r}
_ml_lasten = {{}}
_ml_bericht = []
""" + ema_purge._STANDALONE
        + "\n_ML_WAENDE = " + walls_json + "\n"
        + ema_magnetlast.KERN
        + '''

def _ml_auftragen():
    """Magnetfliehkraft auf die Taschenwaende legen -- Knotenkraefte sammeln."""
    global _ml_lasten, _ml_bericht
    _ml_lasten = {}
    _ml_bericht = []
    if not _ML_WAENDE:
        return
    _kn = {}
    try:
        for _nid, _v in mesh.FemMesh.Nodes.items():
            _kn[_nid] = (_v.x, _v.y, _v.z)
    except Exception as _e:
        print("MAGNETLAST_KEINE_KNOTEN: " + repr(_e))
        return
    for _w in _ML_WAENDE:
        _ids = _ml_wandknoten(_kn, _w, _ml_tol)
        _fx, _fy = _ml_knotenkraft(_w, len(_ids))
        for _i in _ids:
            _p = _ml_lasten.get(_i)
            if _p is None:
                _p = [0.0, 0.0]
                _ml_lasten[_i] = _p
            _p[0] += _fx
            _p[1] += _fy
        _ml_bericht.append({"pol": _w["pol"], "leg": _w["leg"], "art": _w["art"],
                            "n_knoten": len(_ids), "F_N": round(_w["F_N"], 1)})


def _ml_cload_zeilen():
    """Die *CLOAD-Zeilen -- leer, wenn keine Magnetlast aufzutragen ist."""
    if not _ml_lasten:
        return []
    _z = ["*CLOAD\\n"]
    for _i in sorted(_ml_lasten):
        _fx, _fy = _ml_lasten[_i]
        if abs(_fx) > 1e-12:
            _z.append("%d, 1, %.9g\\n" % (_i, _fx))
        if abs(_fy) > 1e-12:
            _z.append("%d, 2, %.9g\\n" % (_i, _fy))
    return _z
'''
        + f"""

def _set_opts(_cl):
    # Quality flags help Gmsh build solvable tets on the thin pocket bridges:
    #   OptimizeStd           – Gmsh's own tet-quality optimiser (fewer nonpositive
    #                           Jacobians, the usual cause of a results-less .frd);
    #   MeshSizeFromCurvature – more elements on the curved pocket caps;
    #   CharacteristicLengthMin – floor so thin bridges keep a few elements across.
    # (OptimizeNetgen is intentionally NOT set — in this Gmsh build it yields a mesh
    # with 0 nodes.)
    mesh.CharacteristicLengthMax = _cl
    for _a, _v in (("CharacteristicLengthMin", max(0.0, _cl * 0.15)),
                   ("OptimizeStd", True),
                   ("MeshSizeFromCurvature", 14)):
        try: setattr(mesh, _a, _v)
        except Exception: pass

def _patch_inp(_inp):
    # FreeCAD 1.x omits *DENSITY and the centrifugal *DLOAD — inject both.
    # Dazu die MAGNETFLIEHKRAFT als Knotenkraefte auf den Taschenwaenden: die
    # Magnete sind in diesem Modell Luft (nur das Rotoreisen ist vernetzt), ihr
    # Gewicht haengt aber am duennsten Steg der ganzen Maschine.
    if not (_inp and os.path.exists(_inp)):
        print("CENTRIF_INP_MISSING:", _inp); return
    with open(_inp) as _f: _lines = _f.readlines()
    _out = []; _ae = False
    for _ln in _lines:
        if _ln.strip().upper() == '*END STEP':
            _out.append('*DLOAD\\n')
            _out.append(f'Evolumes, CENTRIF, {{_omega2:.3f}}, 0., 0., 0., 0., 0., 1.\\n')
            _out.extend(_ml_cload_zeilen())
        _out.append(_ln)
        if _ae:
            _out.append('*DENSITY\\n'); _out.append(f'{{_rho}},\\n'); _ae = False
        if _ln.strip().upper().startswith('*ELASTIC'):
            _ae = True
    with open(_inp, 'w') as _f: _f.writelines(_out)

def _frd_has_disp(_frd):
    # A real result .frd contains a " -4  DISP" displacement dataset; a results-less
    # one (degenerate mesh) does not — this is how we know an attempt truly succeeded.
    try:
        with open(_frd, 'r', errors='ignore') as _f:
            return ' -4  DISP' in _f.read()
    except Exception:
        return False

_clamp  = lambda x: max(0.4, min(8.0, x))
_ladder = [{mesh_mm}, {mesh_mm} * 0.65, {mesh_mm} * 1.4]   # base → finer → coarser
_attempts = []; _frd = ""; _ok = False; _nodes = 0
for _ai, _cl0 in enumerate(_ladder):
    _cl = _clamp(_cl0)
    try:
        _set_opts(_cl); doc.recompute()
        _warn = GmshTools(mesh).create_mesh()
        _nodes = mesh.FemMesh.NodeCount if mesh.FemMesh else 0
        print(f"MESH_TRY[{{_ai}}] clmax={{_cl:.2f}} -> {{_nodes}} Knoten" + (f" warn={{_warn}}" if _warn else ""))
        if _nodes < 50:
            _attempts.append(f"clmax={{_cl:.2f}}: nur {{_nodes}} Knoten"); continue
        # Magnetlast NACH dem Vernetzen (sie braucht die Knoten) und VOR dem
        # Schreiben der .inp (sie steht darin). Je Netzversuch neu — ein anderes
        # Netz hat andere Wandknoten.
        _ml_auftragen()
        _ml_fehlt = [_b for _b in _ml_bericht if _b["n_knoten"] == 0]
        print("MAGNETLAST:" + json.dumps({{
            "n_waende": len(_ml_bericht), "n_ohne_knoten": len(_ml_fehlt),
            "n_lastknoten": len(_ml_lasten),
            "F_summe_N": round(sum(_b["F_N"] for _b in _ml_bericht), 1),
            "F_verloren_N": round(sum(_b["F_N"] for _b in _ml_fehlt), 1),
            "tol_mm": _ml_tol, "clmax": round(_cl, 3)}}))
        doc.recompute()
        fea = FemToolsCcx(analysis, solver)
        fea.update_objects(); fea.setup_working_dir(_work)
        fea.ccx_binary = "ccx"; fea.ccx_binary_present = True; fea.setup_ccx()
        fea.write_inp_file()
        _inp = fea.inp_file_name
        _patch_inp(_inp)
        try:                                            # flache/invertierte Tets entfernen (bewiesene Fix, .inp-Textebene)
            purge_slivers_inp(_inp)
        except Exception as _pe:
            print("SLIVER_PURGE_ERR: " + repr(_pe))
        _frd = (os.path.splitext(_inp)[0] + ".frd") if _inp else ""
        try:
            if _frd and os.path.exists(_frd): os.remove(_frd)   # avoid stale FRD from a prior try
        except Exception: pass
        fea.ccx_run(); sys.stdout.flush()
        if _frd_has_disp(_frd):
            _ok = True; print(f"SOLVE_OK[{{_ai}}] clmax={{_cl:.2f}}, {{_nodes}} Knoten"); break
        _attempts.append(f"clmax={{_cl:.2f}}, {{_nodes}} Knoten: FRD ohne DISP-Ergebnis")
        print(f"SOLVE_NORESULT[{{_ai}}] clmax={{_cl:.2f}}")
    except Exception as _e:
        _attempts.append(f"clmax={{_cl:.2f}}: {{_e}}")
        print(f"ATTEMPT_FAIL[{{_ai}}]: {{_e}}"); traceback.print_exc()

sys.stdout.flush()
if _ok and _frd and os.path.exists(_frd):
    print(f"\\nFRD_FILE:{{_frd}}")
    print("FEM_RESULT:" + json.dumps({{"solver_status": "FRD_READY", "nodes": _nodes}}) + "\\n")
else:
    print("\\nFRD_FILE:MISSING")
    print("FEM_RESULT:" + json.dumps({{"solver_status": "FAILED", "attempts": _attempts[:8]}}) + "\\n")
sys.stdout.flush()
"""
)
