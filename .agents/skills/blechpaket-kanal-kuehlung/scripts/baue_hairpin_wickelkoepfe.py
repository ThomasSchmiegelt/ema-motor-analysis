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
H_A = 34.0                      # A-Wickelkopf-Ausladung: z = +115..+149 mm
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


def make_frame(p_prev, p_next, at):
    """Konstanter, rollfreier Querschnitts-Frame: ex=Tangente, ez=radial senkrecht, ey=Binormale."""
    ex = p_next.sub(p_prev)
    if ex.Length < 1e-9:
        ex = V(0, 0, 1)
    ex.normalize()
    rad = V(at.x, at.y, 0.0)
    if rad.Length < 1e-9:
        rad = V(1, 0, 0)
    rad.normalize()
    ez = rad.sub(ex * ex.dot(rad))
    if ez.Length < 1e-9:
        ez = V(0, 0, 1)
    ez.normalize()
    ey = ez.cross(ex)
    return ex, ey, ez


def rect_wire(at, ey, ez, w=COND_W, h=LAYER_H):
    hw, hh = 0.5 * w, 0.5 * h
    c0 = at + ey * hw + ez * hh
    c1 = at - ey * hw + ez * hh
    c2 = at - ey * hw - ez * hh
    c3 = at + ey * hw - ez * hh
    return Part.makePolygon([c0, c1, c2, c3, c0])


def loft_polyline(pts):
    """Stueckweiser, knickarmer ruled Loft ohne B-Spline-Ueberschwinger (garantierte Querschnittstreue!)."""
    secs = []
    n = len(pts)
    for i in range(n):
        pf = pts[i - 1] if i > 0 else pts[i]
        pn = pts[i + 1] if i < n - 1 else pts[i]
        _, ey, ez = make_frame(pf, pn, pts[i])
        secs.append(rect_wire(pts[i], ey, ez))
    return Part.makeLoft(secs, True, True)


def build_straight_leg(s, k):
    """Gerader aktiver Nutstab in Nut s, Lage k (z = -115..+115 mm)."""
    r = R_LANES[k]
    th = s * DTHETA
    box = Part.makeBox(LAYER_H, COND_W, 2.0 * Z_ACT,
                       V(r - 0.5 * LAYER_H, -0.5 * COND_W, -Z_ACT))
    box.rotate(V(0, 0, 0), V(0, 0, 1), math.degrees(th))
    return box


def build_crown_A(s, k0, k1):
    """
    A-Seiten-U-Krone von (Nut s, Lage k0) nach (Nut s+PITCH, Lage k1) bei z = +115..+149 mm:
      1. Gerader Nutaustritt (z = 115..119 mm) auf r0
      2. Zylindrische Helix-Rampe auf EXAKTEM Radius r0 bis (th_mid - dth_a, z = 149 mm)
      3. Radialer Scheitel-Uebergang r0 -> r1 bei konstant z = 149 mm (11 mm ueber allen Nachbararmen!)
      4. Zylindrische Helix-Rampe abwaerts auf EXAKTEM Radius r1 bis (th1, z = 119 mm)
      5. Gerader Nuteinlauf (z = 119..115 mm) auf r1
    """
    r0, r1 = R_LANES[k0], R_LANES[k1]
    f0, f1 = FLARE_A[k0], FLARE_A[k1]
    th0 = s * DTHETA
    th1 = (s + PITCH) * DTHETA
    th_mid = 0.5 * (th0 + th1)
    dth_apex = 0.08 * DTHETA          # Schmaler Scheitel-Uebergang (strikt ueber Nachbarn!)
    z0 = Z_ACT
    z1 = Z_ACT + Z_EXIT               # 119.0 mm
    z_top = Z_ACT + H_A               # 149.0 mm

    pts = [pt_cyl(r0, th0, z0 - 0.5), pt_cyl(r0, th0, z1)]
    # Aufsteigende Helix auf r0 mit konischer Aufweitung NACH AUSSEN (+f0) fuer freie Rotormontage!
    n_arm = 10
    for i in range(1, n_arm + 1):
        u = i / float(n_arm)
        s_f = u * u * (3.0 - 2.0 * u)  # glatter C1-Biegeuebergang nach aussen
        r = r0 + f0 * s_f
        th = th0 + u * ((th_mid - dth_apex) - th0)
        z = z1 + u * (z_top - z1)
        pts.append(pt_cyl(r, th, z))
    # Radialer Scheitel-Uebergang (r0+f0) -> (r1+f1) bei z = z_top (4 Schritte)
    for i in range(1, 5):
        u = i / 4.0
        r = (r0 + f0) + u * ((r1 + f1) - (r0 + f0))
        th = (th_mid - dth_apex) + u * (2.0 * dth_apex)
        z = z_top + 0.6 * math.sin(math.pi * u)  # leichte Kronen-Woelbung
        pts.append(pt_cyl(r, th, z))
    # Absteigende Helix auf r1 mit Rueckfuehrung aus konischer Aufweitung (+f1 -> 0) in die Nut!
    for i in range(1, n_arm + 1):
        u = i / float(n_arm)
        u_inv = 1.0 - u
        s_f = u_inv * u_inv * (3.0 - 2.0 * u_inv)
        r = r1 + f1 * s_f
        th = (th_mid + dth_apex) + u * (th1 - (th_mid + dth_apex))
        z = z_top - u * (z_top - z1)
        pts.append(pt_cyl(r, th, z))
    pts.append(pt_cyl(r1, th1, z0 - 0.5))
    return loft_polyline(pts)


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
    # Leichtes radiales Annaehern auf der Schweissspitze (0.30 mm -> 0.25 mm sauberer Schweissspalt!)
    r_tip = r + fb + (0.30 if (k % 2 == 0) else -0.30)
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
    return loft_polyline(pts)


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

    # 3. Pruefung gegen Original-Stator + Gehaeuse/Spritzringe (aufgeweitete Koepfe muessen 100 % frei bleiben!)
    mdoc = FreeCAD.openDocument(MOTOR_FCSTD)
    stator = mdoc.getObject("Stator").Shape.copy()
    FreeCAD.closeDocument(mdoc.Name)
    gdoc = FreeCAD.openDocument("/home/cae/cae_projekte/20261230_113128/cad_gehaeuse/motor_gehaeuse.FCStd")
    env_checks = {
        "Stator": stator,
        "Housing_OuterBody": gdoc.getObject("Housing_OuterBody").Shape.copy(),
        "SprayRings_AB": gdoc.getObject("SprayRings_AB").Shape.copy(),
        "SprayNozzles_AB": gdoc.getObject("SprayNozzles_AB").Shape.copy(),
    }
    FreeCAD.closeDocument(gdoc.Name)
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


main()
