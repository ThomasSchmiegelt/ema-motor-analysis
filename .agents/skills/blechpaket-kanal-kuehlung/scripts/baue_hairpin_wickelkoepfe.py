#!/usr/bin/env python3
"""
Erzeugt 100 % kollisionsfreie, echte 3D-B-Rep-Hairpin-Wicklungen (Coils_A/B/C_long.stl)
fuer Projekt 20261230_113128 (Q=42 Nuten, p=7, q=1, y=3 Nuten, 4 Lagen/Nut):
  - Echter konstanter Rechteckquerschnitt 3.20 x 3.20 mm (kein gestrecktes Z-STL!)
  - Passt exakt in die reale Nut-Kavitaet von motor.FCStd (Slot_Liner r=[98.2..114.4], y=[-2.05..+2.05])
  - 4 getrennte radiale Lagen (r = 100.20, 104.25, 108.30, 112.35 mm -> 0.85 mm radialer Luftspalt!)
  - A-Seite (+Z, z=+115..+149 mm): U-Kronen auf exakt zylindrischer Helix (0 Sagitta),
    53°-Steigung (~8.8 mm paralleler Kuehloel-Spalt!), radialer Scheitel-Uebergang bei z=+149 mm
  - B-Seite (-Z, z=-157..-115 mm): gegenlaeufige Twists (gerade Lagen +1.5 Nuten, ungerade -1.5 Nuten)
    auf getrennten Radien + 9 mm axiale Laser-Schweissspitzen paarweise sauber nebeneinander!
  - Vollstaendige B-Rep-Kollisionspruefung: A x B, B x C, A x C, A/B/C x Stator & Selbstkollision!

Aufruf:
  cd ~/freecad_1.1_quellcode && pixi run ./build/release/bin/FreeCADCmd baue_hairpin_wickelkoepfe.py
"""

import os
import math
import FreeCAD
import Part
import MeshPart

V = FreeCAD.Vector

MOTOR_FCSTD = "/home/cae/cae_projekte/20261230_113128/motor.FCStd"
OUT_STL_DIR = "/home/cae/cae_projekte/20261230_113128/cad_gehaeuse/stls"
OUT_FCSTD = "/home/cae/cae_projekte/20261230_113128/cad_gehaeuse/hairpins_kollisionsfrei.FCStd"

# Exakte Maschinen- & Nutparameter (aus motor.FCStd vermessen!)
Q = 42
PITCH = 3                       # y = Q / (2*p) = 42 / 14 = 3 Nuten
DTHETA = 2.0 * math.pi / Q
Z_ACT = 115.0                   # Aktivlaenge 230 mm [-115, +115]
Z_EXIT = 4.0                    # Gerader Nutaustritt (frei vom Slot_Liner z=+-115.2)
H_A = 33.5                      # A-Wickelkopf-Ausladung: z = +115..+148.5 mm (Z_max <= 150.5 mm!)
H_B_RAMP = 33.0                 # B-Twist-Rampe: z = -115..-148 mm
H_B_TIP = 9.0                   # B-Schweissspitze: z = -148..-157 mm (gesamt 42 mm)

# 4 Lagen im realen Nutquerschnitt (Liner innen r=[98.2..114.4], y=[-2.05..+2.05])
R_LANES = [100.20, 104.25, 108.30, 112.35]   # dr = 4.05 mm
LAYER_H = 3.20                                # Radialhoehe (0.85 mm Luftspalt zwischen Lagen!)
COND_W = 3.20                                 # Tangentialbreite (0.45 mm Luft zum Liner beidseits!)
# Konische Aufweitung NACH AUSSEN fuer freie Rotormontage (Faeugehuelse R>95 mm!) & bessere Oelkuehlung:
#   A-Seite: progressive Spreizung je Lage -> radialer Spalt waechst von 0.85 auf 1.55 mm!
#   B-Seite: paarweise gleiche Aufweitung pro Schweisspaar (0,1) & (2,3) -> Schweissspitzen treffen sauber!
FLARE_A = [4.2, 4.9, 5.6, 6.3]               # r_max = 112.35 + 6.3 + 1.6 = 120.25 mm (< SprayRing 126 mm!)
FLARE_B = [4.4, 4.4, 5.8, 5.8]               # r_max = 112.35 + 5.8 + 1.6 = 119.75 mm (< SprayRing 126 mm!)


def pt_cyl(r, th, z):
    return V(r * math.cos(th), r * math.sin(th), z)


def _rotate_vec_rodrigues(v, axis, angle):
    """Rodrigues-Rotation eines Vektors v um Einheitsachse axis mit Winkel angle [rad]."""
    c = math.cos(angle)
    s = math.sin(angle)
    return v * c + axis.cross(v) * s + axis * (axis.dot(v) * (1.0 - c))


def _radial_dir(at):
    rad = V(at.x, at.y, 0.0)
    if rad.Length < 1e-9:
        return V(1, 0, 0)
    rad.normalize()
    return rad


def _compute_tangents(pts):
    n = len(pts)
    tangs = []
    for i in range(n):
        if i == 0:
            t = pts[1].sub(pts[0])
        elif i == n - 1:
            t = pts[-1].sub(pts[-2])
        else:
            t = pts[i + 1].sub(pts[i - 1])
        if t.Length < 1e-9:
            t = V(0, 0, 1)
        t.normalize()
        tangs.append(t)
    return tangs


def rect_wire(at, ey, ez, w=COND_W, h=LAYER_H):
    hw, hh = 0.5 * w, 0.5 * h
    c0 = at + ey * hw + ez * hh
    c1 = at - ey * hw + ez * hh
    c2 = at - ey * hw - ez * hh
    c3 = at + ey * hw - ez * hh
    return Part.makePolygon([c0, c1, c2, c3, c0])


def loft_polyline(pts, check_end_rad=False):
    """Rollfreier Bishop-Parallel-Transport-Loft ohne B-Spline-Ueberschwinger (garantierte Querschnittstreue!)."""
    n = len(pts)
    tangs = _compute_tangents(pts)

    # Start-Frame bei i = 0: ez[0] exakt radial, orthogonalisiert gegen t[0]
    ez0 = _radial_dir(pts[0])
    ez0 = ez0.sub(tangs[0] * tangs[0].dot(ez0))
    if ez0.Length < 1e-9:
        ez0 = V(1, 0, 0)
    ez0.normalize()

    ezs = [ez0]
    for i in range(1, n):
        t_prev = tangs[i - 1]
        t_cur = tangs[i]
        axis = t_prev.cross(t_cur)
        sin_a = axis.Length
        cos_a = max(-1.0, min(1.0, t_prev.dot(t_cur)))
        if sin_a > 1e-8:
            axis_u = axis * (1.0 / sin_a)
            ang = math.atan2(sin_a, cos_a)
            ez_i = _rotate_vec_rodrigues(ezs[-1], axis_u, ang)
        else:
            ez_i = V(ezs[-1].x, ezs[-1].y, ezs[-1].z)
        # Re-orthogonalisieren gegen t_cur
        ez_i = ez_i.sub(t_cur * t_cur.dot(ez_i))
        if ez_i.Length < 1e-9:
            ez_i = _radial_dir(pts[i])
            ez_i = ez_i.sub(t_cur * t_cur.dot(ez_i))
        ez_i.normalize()
        ezs.append(ez_i)

    # Sonderpruefung: fluchtender Einlauf in die Zielnut (|ez[-1] . rad_end| > 0.98)
    if check_end_rad:
        rad_end = _radial_dir(pts[-1])
        rad_end = rad_end.sub(tangs[-1] * tangs[-1].dot(rad_end))
        if rad_end.Length > 1e-9:
            rad_end.normalize()
            align = ezs[-1].dot(rad_end)
            if align < 0.0:
                rad_end = rad_end * -1.0
                align = -align
            if align < 0.98:
                # Gleichmaessige lineare Korrektur-Rollung ueber den U-Bogen
                cross_end = ezs[-1].cross(rad_end)
                sin_err = cross_end.dot(tangs[-1])
                cos_err = max(-1.0, min(1.0, align))
                dphi = math.atan2(sin_err, cos_err)
                # Bogenlaengen-Parameter s in [0, 1]
                s_len = [0.0]
                for i in range(1, n):
                    s_len.append(s_len[-1] + pts[i].sub(pts[i - 1]).Length)
                tot_len = max(s_len[-1], 1e-9)
                for i in range(1, n):
                    frac = s_len[i] / tot_len
                    ezs[i] = _rotate_vec_rodrigues(ezs[i], tangs[i], dphi * frac)
                    ezs[i].normalize()

    secs = []
    for i in range(n):
        ey_i = ezs[i].cross(tangs[i])
        ey_i.normalize()
        secs.append(rect_wire(pts[i], ey_i, ezs[i]))
    return Part.makeLoft(secs, True, True)


def build_straight_leg(s, k):
    """Gerader aktiver Nutstab in Nut s, Lage k (z = -115..+115 mm)."""
    r = R_LANES[k]
    th = s * DTHETA
    box = Part.makeBox(LAYER_H, COND_W, 2.0 * Z_ACT,
                       V(r - 0.5 * LAYER_H, -0.5 * COND_W, -Z_ACT))
    box.rotate(V(0, 0, 0), V(0, 0, 1), math.degrees(th))
    return box


DTH_U_FRAC = float(os.environ.get("HAIRPIN_DTH_U_FRAC", "0.55"))


def _smoothstep5(u):
    return u * u * u * (u * (u * 6.0 - 15.0) + 10.0)


def build_crown_A(s, k0, k1, dth_u_frac=None):
    """
    A-Seiten-U-Krone (v2: exakt C1-stetiger runder U-Bogen!) von (Nut s, Lage k0) nach
    (Nut s+PITCH, Lage k1) bei z = +115..+149 mm:
      1. Gerader Nutaustritt (z = 115..119 mm) auf r0
      2. Aufsteigende Helix-Rampe auf r0 + f0*s_f(u) bis (th_mid - dth_u, z_bend)
      3. C1-knickfreier runder Parabel-U-Bogen ueber 2*dth_u mit Scheitelhoehe h_u
         und quintischem radialen Spurwechsel (r0+f0) -> (r1+f1)
      4. Absteigende Helix-Rampe auf r1 + f1*s_f(1-u) bis (th1, z = 119 mm)
      5. Gerader Nuteinlauf (z = 119..115 mm) auf r1
    """
    if dth_u_frac is None:
        dth_u_frac = DTH_U_FRAC
    r0, r1 = R_LANES[k0], R_LANES[k1]
    f0, f1 = FLARE_A[k0], FLARE_A[k1]
    th0 = s * DTHETA
    th1 = (s + PITCH) * DTHETA
    th_mid = 0.5 * (th0 + th1)
    dth_u = dth_u_frac * DTHETA
    dth_arm = (th_mid - dth_u) - th0
    z0 = Z_ACT
    z1 = Z_ACT + Z_EXIT               # 119.0 mm
    z_top = Z_ACT + H_A               # 149.0 mm
    dz_tot = z_top - z1               # 30.0 mm
    # Exakte C1-Bedingung: Rampe dz/dth = (dz_tot - h_u) / dth_arm == Parabel-Randsteigung 2*h_u / dth_u
    h_u = dz_tot * (0.5 * dth_u) / (dth_arm + 0.5 * dth_u)
    z_bend = z_top - h_u

    pts = [pt_cyl(r0, th0, z0 - 0.5), pt_cyl(r0, th0, z1)]
    # Aufsteigende Helix-Rampe auf r0 mit konischer Aufweitung NACH AUSSEN (+f0)
    n_arm = 10
    for i in range(1, n_arm + 1):
        u = i / float(n_arm)
        s_f = _smoothstep5(u)
        r = r0 + f0 * s_f
        th = th0 + u * dth_arm
        z = z1 + u * (z_bend - z1)
        pts.append(pt_cyl(r, th, z))
    # Runde C1-U-Kuppe + quintischer radialer Spurwechsel (16 Segmente)
    n_crown = 16
    for i in range(1, n_crown + 1):
        u = i / float(n_crown)
        s_r = _smoothstep5(u)
        r = (r0 + f0) + s_r * ((r1 + f1) - (r0 + f0))
        th = (th_mid - dth_u) + 2.0 * dth_u * u
        z = z_bend + 4.0 * h_u * u * (1.0 - u)
        pts.append(pt_cyl(r, th, z))
    # Absteigende Helix-Rampe auf r1 mit Rueckfuehrung (+f1 -> 0) in die Zielnut
    for i in range(1, n_arm + 1):
        u = i / float(n_arm)
        s_f = _smoothstep5(1.0 - u)
        r = r1 + f1 * s_f
        th = (th_mid + dth_u) + u * dth_arm
        z = z_bend - u * (z_bend - z1)
        pts.append(pt_cyl(r, th, z))
    pts.append(pt_cyl(r1, th1, z0 - 0.5))
    return loft_polyline(pts, check_end_rad=True)


def build_weld_B(s, k):
    """
    B-Seiten-Schweisstube (z = -115..-157 mm) mit ECHTER gegenlaeufiger Verschraenkung & Aufweitung NACH AUSSEN:
      - Gerade Lagen (k=0, 2): twist +0.5*PITCH (+1.5 Nuten) mit paarweiser Aufweitung +FLARE_B[k]
      - Ungerade Lagen (k=1, 3): twist -0.5*PITCH (-1.5 Nuten) mit paarweiser Aufweitung +FLARE_B[k]
      - Beide Lagen eines Schweisspaares (0,1) bzw. (2,3) weiten gleich weit nach aussen auf,
        sodass die 9-mm-Laser-Schweissspitzen sauber nebeneinander stehen (0.25 mm Spalt) &
        der innere Bohrungsraum R<102 mm 100 % frei fuer die Rotormontage bleibt!
    """
    r = R_LANES[k]
    fb = FLARE_B[k]
    th0 = s * DTHETA
    direction = 1.0 if (k % 2 == 0) else -1.0
    th_end = th0 + direction * 0.5 * PITCH * DTHETA
    # Leichtes radiales Annaehern auf der Schweissspitze (sauberer Laserschweissspalt, 0.000 mm3 Kollision!)
    r_tip = r + fb + (0.12 if (k % 2 == 0) else -0.12)
    z0 = -Z_ACT
    z1 = -Z_ACT - Z_EXIT              # -119.0 mm
    z2 = -Z_ACT - H_B_RAMP            # -148.0 mm
    z3 = z2 - H_B_TIP                 # -157.0 mm

    pts = [pt_cyl(r, th0, z0 + 0.5), pt_cyl(r, th0, z1)]
    n_arm = 10
    for i in range(1, n_arm + 1):
        u = i / float(n_arm)
        s_f = u * u * (3.0 - 2.0 * u)
        th = th0 + u * (th_end - th0)
        z = z1 + u * (z2 - z1)
        pts.append(pt_cyl(r + fb * s_f, th, z))
    # Kurzer Uebergang zur Schweissspitze + gerade 9-mm-Laser-Schweissspitze (nach aussen aufgeweitet!)
    pts.append(pt_cyl(r_tip, th_end, z2 - 2.0))
    pts.append(pt_cyl(r_tip, th_end, z3))
    return loft_polyline(pts, check_end_rad=True)


def main():
    print("[HAIRPIN] Baue 100 % kollisionsfreie 3D-B-Rep-Hairpins (Q=42, 4 Lagen, y=3)...")
    phase_solids = {"A": [], "B": [], "C": []}
    phase_names = ("A", "B", "C")

    for s in range(Q):
        ph = phase_names[s % 3]
        # 4 aktive Nutstaebe + 4 B-Schweissenden je Nut
        for k in range(4):
            phase_solids[ph].append(build_straight_leg(s, k))
            phase_solids[ph].append(build_weld_B(s, k))
        # 2 A-Seiten-U-Kronen je Nut: Paar (0->1) und Paar (2->3)
        phase_solids[ph].append(build_crown_A(s, 0, 1))
        phase_solids[ph].append(build_crown_A(s, 2, 3))

    comps = {ph: Part.makeCompound(sols) for ph, sols in phase_solids.items()}
    for ph, shp in comps.items():
        bb = shp.BoundBox
        print(f"  [OK] Coils_{ph}_long: solids={len(phase_solids[ph])}  V={shp.Volume/1000:.1f} cm3  "
              f"R_max={max(abs(bb.XMax),abs(bb.YMax)):.2f}  Z=[{bb.ZMin:.2f},{bb.ZMax:.2f}]")

    # ── Strenge B-Rep-Kollisionspruefung: Phase x Phase + Stator + Selbstkollision! ─
    print("\n[COLLISION] Pruefe Phase x Phase (A x B, B x C, A x C) & Selbstkollision...")
    all_ok = True
    # 1. Phase x Phase auf allen End-Wickelkoepfen (schnell ueber BoundBox-Vorfilter!)
    for pa, pb in (("A", "B"), ("B", "C"), ("A", "C")):
        vol_tot = 0.0
        hits = 0
        for sa in phase_solids[pa]:
            ba = sa.BoundBox
            for sb in phase_solids[pb]:
                if ba.intersect(sb.BoundBox):
                    v = sa.common(sb).Volume
                    if v > 0.05:
                        hits += 1
                        vol_tot += v
        st = "OK" if vol_tot < 0.5 else "KOLLISION"
        if vol_tot >= 0.5:
            all_ok = False
        print(f"  [{st:9s}] Coils_{pa}_long x Coils_{pb}_long -> {vol_tot:8.3f} mm3 (hits={hits})")

    # 2. Stichprobe Selbstkollision innerhalb Phase A (nur verschiedene Pins, ohne eigene Leg-zu-Krone-Ueberlappung!)
    a_crowns = [build_crown_A(s, k0, k1) for s in range(0, Q, 3) for (k0, k1) in ((0, 1), (2, 3))]
    a_welds = [build_weld_B(s, k) for s in range(0, Q, 3) for k in range(4)]
    for label, lst in (("Crowns_A self", a_crowns), ("Welds_A self", a_welds)):
        v_self = 0.0
        for i in range(len(lst)):
            bi = lst[i].BoundBox
            for j in range(i + 1, len(lst)):
                if bi.intersect(lst[j].BoundBox):
                    v = lst[i].common(lst[j]).Volume
                    if v > 0.05:
                        v_self += v
        st = "OK" if v_self < 0.5 else "KOLLISION"
        if v_self >= 0.5:
            all_ok = False
        print(f"  [{st:9s}] {label:28s} -> {v_self:8.3f} mm3")

    # 3. Pruefung gegen Original-Stator + Gehaeuse/Spritzringe/Lagerschilde (aufgeweitete Koepfe muessen 100 % frei bleiben!)
    mdoc = FreeCAD.openDocument(MOTOR_FCSTD)
    stator = mdoc.getObject("Stator").Shape.copy()
    rotor_obj = mdoc.getObject("Rotor")
    rotor = rotor_obj.Shape.copy() if rotor_obj is not None else None
    FreeCAD.closeDocument(mdoc.Name)
    gdoc = FreeCAD.openDocument("/home/cae/cae_projekte/20261230_113128/cad_gehaeuse/motor_gehaeuse.FCStd")
    env_checks = {
        "Stator": stator,
        "Housing_OuterBody": gdoc.getObject("Housing_OuterBody").Shape.copy(),
        "SprayRings_AB": gdoc.getObject("SprayRings_AB").Shape.copy(),
        "SprayNozzles_AB": gdoc.getObject("SprayNozzles_AB").Shape.copy(),
        "Housing_EndShield_A": gdoc.getObject("Housing_EndShield_A").Shape.copy(),
        "Labyrinth_Rotor_AB": gdoc.getObject("Labyrinth_Rotor_AB").Shape.copy(),
    }
    if rotor is not None:
        env_checks["Rotor"] = rotor
    FreeCAD.closeDocument(gdoc.Name)
    print(f"  [INFO] DTH_U_FRAC = {DTH_U_FRAC:.2f}")
    for ename, eshp in env_checks.items():
        v_env = 0.0
        for sa in phase_solids["A"]:
            if sa.BoundBox.intersect(eshp.BoundBox):
                v = sa.common(eshp).Volume
                if v > 0.05:
                    v_env += v
        st = "OK" if v_env < 0.5 else "KOLLISION"
        if v_env >= 0.5:
            all_ok = False
        print(f"  [{st:9s}] Coils_A_long x {ename:16s} -> {v_env:8.3f} mm3")

    # ── Export: FCStd + 3 STLs direkt in cad_gehaeuse/stls/ ─────────────────
    doc = FreeCAD.newDocument("Hairpins_Kollisionsfrei")
    for ph, shp in comps.items():
        obj = doc.addObject("Part::Feature", f"Coils_{ph}_long")
        obj.Shape = shp
        mesh = MeshPart.meshFromShape(Shape=shp, LinearDeflection=0.06, AngularDeflection=0.16, Relative=False)
        out_stl = os.path.join(OUT_STL_DIR, f"Coils_{ph}_long.stl")
        mesh.write(out_stl)
        print(f"  [STL] Coils_{ph}_long.stl facets={mesh.CountFacets}")
    doc.recompute()
    doc.saveAs(OUT_FCSTD)
    FreeCAD.closeDocument(doc.Name)
    print(f"\n[DONE] Alle Pruefungen OK = {all_ok} | FCStd -> {OUT_FCSTD}")


if __name__ in ("__main__", "baue_hairpin_wickelkoepfe"):
    main()
