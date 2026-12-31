#!/usr/bin/env python3
"""
Vollstaendiges Automotive-Alu-Druckguss-Gehaeuse fuer E-Motor 20261230_113128
mit getrennter Oelabsaugung auf A- UND B-Seite, Stator-Kuehlmantel,
Hybrid-Rillenkugellagern (6012), DIN-3760-RWDR, Endkragen-Labyrinthen,
A-/B-Spritzoelringen mit Duesen, Getriebe-Anschlussflansch (A),
Inverter-Montagepad & HV-Durchfuehrung (oben/-Y) sowie Sperrluft-Einlass (B).

Koordinatensystem (identisch zu motor.FCStd, in mm):
  Z  : Rotorachse (+Z = A-Seite / Getriebe / U-Kronen, -Z = B-Seite / Inverter / Schweissenden)
  +Y : UNTEN (Schwerkraft -> A- & B-Oelabsaugtaschen!)
  -Y : OBEN  (Inverter-Montageflansch, HV-Phasen, Oelzulauf, Zyklon-Dom)
  X  : Querachse (x <= 0 ist die sichtbare 180-Grad-Schnitthaelfte)

Ausfuehrung:
  cd ~/freecad_1.1_quellcode && pixi run ./build/release/bin/FreeCADCmd <dieses_skript.py>
"""

import os
import sys
import math
import json
import FreeCAD
import Part
import MeshPart

V = FreeCAD.Vector

MOTOR_FCSTD = "/home/cae/cae_projekte/20261230_113128/motor.FCStd"
OUT_DIR = "/home/cae/cae_projekte/20261230_113128/cad_gehaeuse"
STL_DIR = os.path.join(OUT_DIR, "stls")
os.makedirs(STL_DIR, exist_ok=True)

# ── Exakte Motor-Anschlussmasse (aus motor.FCStd & getriebe.FCStd, in mm) ───
R_SHAFT_IN = 21.0
R_SHAFT_OUT = 30.0
R_ROTOR_OUT = 93.0
R_STATOR_IN = 95.0
R_STATOR_OUT = 130.0
Z_ACT = 115.0           # Aktivteil [-115, +115]
Z_COIL_A = 149.4        # A-Wickelkopf U-Kronen (34.4 mm realer Ueberstand!)
Z_COIL_B = -157.3       # B-Wickelkopf Schweissenden (42.3 mm realer Ueberstand!)

# ── Gehaeuse-Hauptmasse (mm) ───────────────────────────────────────────────
R_INNER_SHELL_IN = 130.0    # Stator-Presssitz H7
R_INNER_SHELL_OUT = 137.0   # Innenwand Kuehlmantel (7 mm Wand)
R_JACKET_OUT = 144.5        # Aussenwand Kuehlkanal (7.5 mm radialer Kanal)
R_OUTER_BODY = 153.0        # Druckguss-Aussenmantel (8.5 mm Wand)
R_CHAMBER_IN = 134.5        # Wickelkopfkammer-Innenradius (frei um r_coil=120.9)
R_FLANGE_OUT = 172.0        # A-/B-Lagerschild-Flanschradius (PCD 324 -> r=162)
R_PCD_SHIELD = 162.0        # 12x M8 Verschraubungskreis A & B

Z_CHAMBER_A = 182.0         # Innenflaeche A-Lagerschild (Platz fuer 34.4-mm-A-Kopf + Spritzring!)
Z_CHAMBER_B = -190.0        # Innenflaeche B-Lagerschild (Platz fuer 42.3-mm-B-Kopf + Verschaltungsring + Spritzring!)
Z_SHIELD_A_OUT = 210.0      # Aussenflaeche A-Schild
Z_SHIELD_B_OUT = -216.0     # Aussenflaeche B-Schild

# Hybrid-Rillenkugellager 6012 (d=60, D=95, B=18 mm)
R_BEAR_IN = 30.0
R_BEAR_OUT = 47.5
B_BEAR = 18.0
Z_BEAR_A = 193.0            # [184, 202]
Z_BEAR_B = -199.0           # [-208, -190]

# RWDR DIN 3760 A 60x80x8 mm
R_RWDR_OUT = 40.0
B_RWDR = 8.0
Z_RWDR_A = 209.0            # [205, 213]
Z_RWDR_B = -215.0           # [-219, -211]

# A- & B-Oelabsaugtaschen (+Y = UNTEN, unter der vollen Laenge der langen A- & B-Wickelkoepfe!)
Z_SUMP_A_1, Z_SUMP_A_2 = 117.0, 180.0     # direkt unter langem A-Wickelkopf (63 mm)
Z_SUMP_B_1, Z_SUMP_B_2 = -188.0, -117.0   # direkt unter langem B-Wickelkopf (71 mm)
Y_SUMP_BOT = 186.0                        # Boden der Absaugtaschen
SUMP_HALF_X = 56.0                        # Breite 112 mm


def revolve_rz(pts_rz, angle=360.0):
    """Erzeugt einen Rotationskoerper aus geschlossener (r, z)-Punktliste um die Z-Achse."""
    vecs = [V(r, 0.0, z) for (r, z) in pts_rz]
    if (vecs[0] - vecs[-1]).Length > 1e-6:
        vecs.append(vecs[0])
    wire = Part.makePolygon(vecs)
    face = Part.Face(wire)
    return face.revolve(V(0, 0, 0), V(0, 0, 1), angle)


def safe_fillet(shape, edges, radius):
    if not edges:
        return shape
    try:
        res = shape.makeFillet(radius, edges)
        if res.isValid() and res.Volume > 0:
            return res
    except Exception:
        pass
    return shape


# 12 symmetrische Flanschschrauben-Winkel (PCD 324 -> r=162 mm), die unten die A-/B-Oelabsaugtaschen
# (x in [-56..+56]) UND oben die A-/B-Entlueftungsdome & HV-Bolzen 100 % frei lassen (volle Nuss-Zugaenglichkeit!):
SHIELD_BOLT_DEGS = [15.0, 45.0, 65.0, 115.0, 135.0, 165.0, 195.0, 225.0, 245.0, 295.0, 315.0, 345.0]
# 6 aussenliegende M8-Anschraubpunkte der LE-Wanne (100 % aussen an geschlossener IP6K9K-Wand -> volle Nuss-Zugaenglichkeit!)
INV_MOUNT_XZ = [(-106.0, -148.0), (106.0, -148.0), (-106.0, -22.0), (106.0, -22.0), (-106.0, 104.0), (106.0, 104.0)]


def make_bolt(x, y, z, d_nom=8.0, length=30.0, axis=(0, 0, 1)):
    """Normgerechte ISO 4762 Zylinderschraube mit Innensechskant entlang beliebiger Achse (X/Y/Z)."""
    r_sh = 0.5 * d_nom
    r_hd = 0.82 * d_nom
    h_hd = d_nom
    ax = V(*axis)
    # Lokale Schraube entlang +Z (Kopf z=[0..h_hd], Schaft z=[-length..0]), dann ausrichten
    head = Part.makeCylinder(r_hd, h_hd, V(0, 0, 0), V(0, 0, 1))
    r_hex = 0.42 * d_nom
    hex_p = Part.makePolygon([
        V(r_hex * math.cos(a), r_hex * math.sin(a), 0.45 * h_hd)
        for a in [k * math.pi / 3.0 for k in range(7)]
    ])
    hex_c = Part.Face(hex_p).extrude(V(0, 0, 0.6 * h_hd))
    shaft = Part.makeCylinder(r_sh, length, V(0, 0, -length), V(0, 0, 1))
    bolt = head.cut(hex_c).fuse(shaft)
    if ax.x > 0.5:
        bolt.rotate(V(0, 0, 0), V(0, 1, 0), 90.0)
    elif ax.x < -0.5:
        bolt.rotate(V(0, 0, 0), V(0, 1, 0), -90.0)
    elif ax.z < -0.5:
        bolt.rotate(V(0, 0, 0), V(1, 0, 0), 180.0)
    elif ax.y > 0.5:
        bolt.rotate(V(0, 0, 0), V(1, 0, 0), -90.0)
    elif ax.y < -0.5:
        bolt.rotate(V(0, 0, 0), V(1, 0, 0), 90.0)
    bolt.translate(V(x, y, z))
    return bolt


def make_oval_flange(cx, cy, cz, r, half_pitch, thick, axis="x"):
    """B-Rep-sauberer 2-Loch-Ovalflansch (Stadion-Kontur aus 2 Boegen + 2 Geraden, KEIN tangentiales Cylinder-Box-Fuse!)."""
    if axis == "x":
        p1 = V(cx, cy + r, cz - half_pitch)
        p2 = V(cx, cy + r, cz + half_pitch)
        p3 = V(cx, cy - r, cz + half_pitch)
        p4 = V(cx, cy - r, cz - half_pitch)
        m1 = V(cx, cy, cz + half_pitch + r)
        m2 = V(cx, cy, cz - half_pitch - r)
        w = Part.Wire([
            Part.makeLine(p1, p2),
            Part.Arc(p2, m1, p3).toShape(),
            Part.makeLine(p3, p4),
            Part.Arc(p4, m2, p1).toShape(),
        ])
        return Part.Face(w).extrude(V(thick, 0, 0))
    else:
        # axis == "y": Oval entlang X, extrudiert entlang +Y
        p1 = V(cx - half_pitch, cy, cz + r)
        p2 = V(cx + half_pitch, cy, cz + r)
        p3 = V(cx + half_pitch, cy, cz - r)
        p4 = V(cx - half_pitch, cy, cz - r)
        m1 = V(cx + half_pitch + r, cy, cz)
        m2 = V(cx - half_pitch - r, cy, cz)
        w = Part.Wire([
            Part.makeLine(p1, p2),
            Part.Arc(p2, m1, p3).toShape(),
            Part.makeLine(p3, p4),
            Part.Arc(p4, m2, p1).toShape(),
        ])
        return Part.Face(w).extrude(V(0, thick, 0))


def make_bolt_m8(x, y, z_head, length=32.0, dir_z=1.0):
    return make_bolt(x, y, z_head, d_nom=8.0, length=length, axis=(0, 0, 1 if dir_z > 0 else -1))


def build_inner_stator_sleeve():
    """
    Innengehaeuse / Stator-Kuehlmantel-Huelse (AlSi10Mg, eingeschrumpft in Aussenmantel):
    - Praezisions-Statorsitz R=130.0 mm ueber Z=[-115, +115]
    - 6 umlaufende Spiral-/Ring-Kuehlkanaele (R=136.5..144.5 mm) mit 5 Trennstegen
    - Je 2 O-Ring-Dichtnuten an A- und B-Seite (R=141.2..144.5 mm)
    """
    # Grundprofil der Innenhuelse (r, z): z = -126 .. +126 mm
    # Innenradius: 130.0 mm auf Aktivteil [-115, +115], konischer Auslauf 130->134.5 an beiden Enden
    pts = [
        (134.5, -126.0),
        (130.0, -118.0),
        (130.0, 118.0),
        (134.5, 126.0),
        (144.4, 126.0),
        (144.4, -126.0),
    ]
    sleeve = revolve_rz(pts)

    # 6 umlaufende Wasserkuehlmantel-Kanaele (je 26 mm breit, 7 mm Trennsteg)
    # Gesamtbereich Z = [-96, +96] -> 6 Kanaele: Breite 25 mm, Steg 7 mm -> 6*25 + 5*7 = 185 mm (-92.5..+92.5)
    z0 = -92.5
    for k in range(6):
        zk1 = z0 + k * 32.0
        zk2 = zk1 + 25.0
        ch = revolve_rz([
            (136.8, zk1),
            (145.0, zk1),
            (145.0, zk2),
            (136.8, zk2),
        ])
        sleeve = sleeve.cut(ch)

    # Je 2 O-Ring-Nuten (4 mm breit, 3.2 mm tief) an beiden Enden des Kuehlmantels
    for z_or in (-119.0, -109.0, 105.0, 115.0):
        groove = revolve_rz([
            (141.2, z_or),
            (145.0, z_or),
            (145.0, z_or + 4.0),
            (141.2, z_or + 4.0),
        ])
        sleeve = sleeve.cut(groove)

    return sleeve


def build_jacket_orings():
    """4 EPDM-O-Ringe (Ø 3.4 mm Schnurstaerke) dichten den Stator-Kuehlmantel ab."""
    rings = []
    for z_or in (-117.0, -107.0, 107.0, 117.0):
        tor = Part.makeTorus(142.7, 1.70, V(0, 0, z_or), V(0, 0, 1))
        rings.append(tor)
    return Part.makeCompound(rings)


def build_outer_housing_body():
    """
    Haupt-Druckgussgehaeuse (AlSi10Mg):
    - Organisch profilierter Aussenmantel mit ueberdrehtem Kuehlmantelsitz (R=144.5)
      und aufgeweiteten A-/B-Wickelkopfkammern (R_in=134.5, leicht konisch)
    - Vordere & hintere Anschlussflansche mit 12 angegossenen Schraubenaugen (Bolt Bosses)
    - Organische Guss-Versteifungsrippen (nur dort, wo kein Inverter/Sumpf stoert!)
    - 4 Automotive-Subframe-Aufhaengekonsolen mit Stahlbuchsen
    - Oberer Inverter-Montagesattel (-Y) mit 4 gefraesten Anschraubdomen & HV-Durchfuehrung
    - 2 seitliche/obere Kuehlwasser-Anschlussstutzen (Zulauf/Ablauf in den Kuehlmantel)
    - Oberer Oel-Zulaufverteiler (versorgt A- & B-Spritzring) + Zyklon-Entlueftungsdom
    - ZWEI GETRENNTE UNTERE OELABSAUGTASCHEN (+Y):
        * A-Absaugtasche (Z = +117..+162 mm) direkt unter A-Wickelkopf
        * B-Absaugtasche (Z = -166..-117 mm) direkt unter B-Wickelkopf
      mit schraegen Trichterwaenden, Ablauffenstern aus dem Kammerboden und
      angeformten Saugstutzen-Flanschen!
    """
    # 1. Grundkoerper (Rotationsprofil mit weichen Schraege-Uebergaengen & Endflanschen)
    outer_pts = [
        # Innenkontur von B nach A
        (R_CHAMBER_IN, Z_CHAMBER_B),
        (R_CHAMBER_IN, -126.0),
        (R_JACKET_OUT, -126.0),
        (R_JACKET_OUT, 126.0),
        (R_CHAMBER_IN, 126.0),
        (R_CHAMBER_IN, Z_CHAMBER_A),
        # A-Flansch Stirnflaeche & Rueckseite
        (R_FLANGE_OUT, Z_CHAMBER_A),
        (R_FLANGE_OUT, Z_CHAMBER_A - 16.0),
        (R_OUTER_BODY + 3.0, Z_CHAMBER_A - 24.0),
        # Leicht ballige Aussenkontur (Guss-Aushebeschraege!)
        (R_OUTER_BODY + 1.0, 118.0),
        (R_OUTER_BODY + 2.5, 0.0),
        (R_OUTER_BODY + 1.0, -118.0),
        # B-Flansch Rueckseite & Stirnflaeche
        (R_OUTER_BODY + 3.0, Z_CHAMBER_B + 24.0),
        (R_FLANGE_OUT, Z_CHAMBER_B + 16.0),
        (R_FLANGE_OUT, Z_CHAMBER_B),
    ]
    body = revolve_rz(outer_pts)

    # 2. 12 angegossene Schraubenaugen (Bolt Bosses) am A- und B-Flansch (PCD 324 -> r=162)
    # Symmetrische Teilung SHIELD_BOLT_DEGS laesst Sumpf unten & Entlueftungsdome oben 100 % frei!
    boss_angles = [math.radians(d) for d in SHIELD_BOLT_DEGS]
    for ang in boss_angles:
        bx = R_PCD_SHIELD * math.cos(ang)
        by = R_PCD_SHIELD * math.sin(ang)
        ba = Part.makeCylinder(12.5, 22.0, V(bx, by, Z_CHAMBER_A - 22.0), V(0, 0, 1))
        bb = Part.makeCylinder(12.5, 22.0, V(bx, by, Z_CHAMBER_B), V(0, 0, 1))
        body = body.fuse(ba).fuse(bb)

    # 3. Durchgehende Guss-Laengsrippen (8 Stueck, sauber von B-Flansch bis A-Flansch durchgezogen & 4 mm eingebettet!)
    for deg in (18.0, 42.0, 138.0, 162.0, 198.0, 222.0, 318.0, 342.0):
        rib = Part.makeBox(12.0, 6.0, (Z_CHAMBER_A - 4.0) - (Z_CHAMBER_B + 4.0),
                           V(R_OUTER_BODY - 4.0, -3.0, Z_CHAMBER_B + 4.0))
        rib.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        body = body.fuse(rib)

    # 5 trapezfoermige Umfangs-Versteifungsrippen im Mittelteil (4 mm tief eingebettet, sauber von 130°..410°)
    for zf in (-80.0, -40.0, 0.0, 40.0, 80.0):
        fin_pts = [
            (R_OUTER_BODY - 3.5, zf - 4.5),
            (R_OUTER_BODY + 7.5, zf - 2.2),
            (R_OUTER_BODY + 7.5, zf + 2.2),
            (R_OUTER_BODY - 3.5, zf + 4.5),
        ]
        # Nur Bogen von 130° bis 410° (laesst 50°..130° = UNTEN sauber frei fuer Oelsumpf!)
        fin = revolve_rz(fin_pts, 280.0)
        fin.rotate(V(0, 0, 0), V(0, 0, 1), 130.0)
        body = body.fuse(fin)

    # 4. Oberer Inverter-Montageflansch (-Y = OBEN) mit 6 aussenliegenden M8-Schraubdomen,
    #    2 Passstift-Augen & massivem internen Kuehlwasser-Uebergabedom (x=0, z=-80 -> Kanal 0!)
    inv_pad = Part.makeBox(200.0, 22.0, 280.0, V(-100.0, -168.0, -162.0))
    inv_pocket = Part.makeBox(148.0, 10.0, 184.0, V(-74.0, -169.0, -110.0))
    inv_pad = inv_pad.cut(inv_pocket)
    # Massiver interner Transfer-Dom im inv_pocket fuer O-Ring-gedichteten LE->Stator-Uebergabekanal (x=0, z=-80 mm!)
    trans_boss = Part.makeCylinder(18.0, 28.0, V(0.0, -168.0, -80.0), V(0, 1, 0))
    body = body.fuse(inv_pad).fuse(trans_boss)

    # 6 gefraeste M8-Gewindedome (x=+-106 mm, Einschraubtiefe 22 mm >= 2.75*d!) + 2 Passstiftbohrungen Ø 8 H7
    for sx, sz in INV_MOUNT_XZ:
        dome = Part.makeCylinder(12.5, 28.0, V(sx, -168.0, sz), V(0, 1, 0))
        gusset = Part.makeBox(20.0, 28.0, 18.0, V(sx - 20.0 if sx > 0 else sx, -168.0, sz - 9.0))
        hole = Part.makeCylinder(3.4, 22.0, V(sx, -169.0, sz), V(0, 1, 0))
        body = body.fuse(dome).fuse(gusset).cut(hole)
    for px, pz in ((-80.0, -138.0), (80.0, 102.0)):
        pin_h = Part.makeCylinder(4.0, 14.0, V(px, -169.0, pz), V(0, 1, 0))
        body = body.cut(pin_h)

    # HV-Phasendurchfuehrungs-Dom (B-Seite oben, z = -148 mm, schliesst plan an LE-Kuehlboden y=-168 an!)
    hv_dom = Part.makeBox(104.0, 24.0, 28.0, V(-52.0, -168.0, -162.0))
    body = body.fuse(hv_dom)

    # 5. 4 Schwerpunkt-optimierte Automotive-Subframe-Aufhaengekonsolen (z=-82/+116 mm -> balanciert inkl. Getriebe!)
    for sx in (-1.0, 1.0):
        for sz in (-82.0, 116.0):
            arm = Part.makeBox(44.0, 36.0, 32.0,
                               V(sx * 144.0 if sx > 0 else -188.0, 26.0, sz - 16.0))
            eye = Part.makeCylinder(18.0, 34.0, V(sx * 184.0, 44.0, sz - 17.0), V(0, 0, 1))
            eye_bore = Part.makeCylinder(9.0, 40.0, V(sx * 184.0, 44.0, sz - 20.0), V(0, 0, 1))
            body = body.fuse(arm).fuse(eye).cut(eye_bore)

    # 6. EINZIGER unterer Kuehlwasser-Auslassstutzen (Stator-Auslass DN 20, -X, z=+80, y=-42) mit 2-Loch-Ovalflansch (2x M6)!
    #    (Stator-Einlass z=-80 erfolgt jetzt 100 % INTERN ueber den O-Ring-Uebergabekanal von der LE!)
    st_out = Part.makeCylinder(15.0, 42.0, V(-182.0, -42.0, 80.0), V(1, 0, 0))
    st_fl = make_oval_flange(-182.0, -42.0, 80.0, r=13.0, half_pitch=21.0, thick=8.0, axis="x")
    st_bore = Part.makeCylinder(10.0, 52.0, V(-185.0, -42.0, 80.0), V(1, 0, 0))
    body = body.fuse(st_out).fuse(st_fl).cut(st_bore)
    for dz_b in (-21.0, 21.0):
        body = body.cut(Part.makeCylinder(2.6, 16.0, V(-183.0, -42.0, 80.0 + dz_b), V(1, 0, 0)))

    # 7. Sauber geflanschte horizontale Spritzoel-Zulaufaugen (-X, y=0, z=+161 / -169 -> direkt in Spritzringe!)
    #    & ZWEI GETRENNTE ENTLUEFTUNGS-/ZYKLON-DOME (A- UND B-Seite, frei von LE!)
    for z_oil in (161.0, -169.0):
        oboss = Part.makeCylinder(14.0, 32.0, V(-166.0, 0.0, z_oil), V(1, 0, 0))
        body = body.fuse(oboss)
    # A-Zyklon-Entlueftungsdom (z = +154 mm, x = -18 mm -> direkt ueber A-Kammer!)
    cyc_a = Part.makeCylinder(12.0, 44.0, V(-18.0, -198.0, 154.0), V(0, 1, 0))
    cyc_a_fl = Part.makeCylinder(14.5, 6.5, V(-18.0, -198.0, 154.0), V(0, 1, 0))
    # B-Zyklon-Entlueftungsdom (z = -178 mm, x = -18 mm -> direkt ueber B-Kammer, 1.5 mm frei hinter LE-Wanne z=-162!)
    cyc_b = Part.makeCylinder(12.0, 44.0, V(-18.0, -198.0, -178.0), V(0, 1, 0))
    cyc_b_fl = Part.makeCylinder(14.5, 6.5, V(-18.0, -198.0, -178.0), V(0, 1, 0))
    body = body.fuse(cyc_a).fuse(cyc_a_fl).fuse(cyc_b).fuse(cyc_b_fl)

    # 8. ZWEI GETRENNTE UNTERE OELABSAUGTASCHEN (A-Seite & B-Seite, +Y = UNTEN!)
    # Jede Tasche ist ein konischer Guss-Trichter (Loft von oberem Anschluss auf schmaleren Boden)
    # Direkt unter A-Wickelkopf (Z = 116..164) und B-Wickelkopf (Z = -168..-116)
    # MIT einer massiven Trocken-Sattelzone dazwischen (unter dem Stator!),
    # damit A- und B-Oel getrennt abgesaugt werden koennen!
    for tag, z1, z2 in (("A", Z_SUMP_A_1, Z_SUMP_A_2), ("B", Z_SUMP_B_1, Z_SUMP_B_2)):
        zc = 0.5 * (z1 + z2)
        dz = z2 - z1
        # Aeusserer Trichter-Loft (sauber innerhalb Z_CHAMBER_B..Z_CHAMBER_A!)
        zt1 = max(z1 - 4.0, Z_CHAMBER_B)
        zt2 = min(z2 + 4.0, Z_CHAMBER_A)
        w_top = Part.makePolygon([
            V(-SUMP_HALF_X - 8.0, 124.0, zt1),
            V( SUMP_HALF_X + 8.0, 124.0, zt1),
            V( SUMP_HALF_X + 8.0, 124.0, zt2),
            V(-SUMP_HALF_X - 8.0, 124.0, zt2),
            V(-SUMP_HALF_X - 8.0, 124.0, zt1),
        ])
        w_bot = Part.makePolygon([
            V(-SUMP_HALF_X + 10.0, Y_SUMP_BOT, z1 + 3.0),
            V( SUMP_HALF_X - 10.0, Y_SUMP_BOT, z1 + 3.0),
            V( SUMP_HALF_X - 10.0, Y_SUMP_BOT, z2 - 3.0),
            V(-SUMP_HALF_X + 10.0, Y_SUMP_BOT, z2 - 3.0),
            V(-SUMP_HALF_X + 10.0, Y_SUMP_BOT, z1 + 3.0),
        ])
        sump_outer = Part.makeLoft([w_top, w_bot], True, True)
        # Verstaerkungs-Bodenflansch fuer Saugstutzen-Anschluss
        sump_fl = Part.makeBox(84.0, 10.0, dz - 2.0,
                               V(-42.0, Y_SUMP_BOT - 2.0, z1 + 1.0))
        # Kompakter Absaugstutzen-Hals (+14 mm mehr Bodenfreiheit!) mit 2-Loch-Ovalflansch (x = -16 +- 22 mm)!
        port_neck = Part.makeCylinder(14.0, 14.0, V(-16.0, Y_SUMP_BOT, zc), V(0, 1, 0))
        port_fl = make_oval_flange(-16.0, Y_SUMP_BOT + 7.0, zc, r=11.0, half_pitch=22.0, thick=7.0, axis="y")
        body = body.fuse(sump_outer).fuse(sump_fl).fuse(port_neck).fuse(port_fl)

    # 9. INNENRAUM-KAVITAETEN SAUBER AUSSCHNEIDEN (kein Guss darf in Wickelkopf/Stator ragen!)
    # a) Haupt-Wickelkopfkammern & Stator-Kuehlmantelsitz wieder exakt freischneiden
    cav_b = Part.makeCylinder(R_CHAMBER_IN, abs(Z_CHAMBER_B) - 126.0 + 0.5, V(0, 0, Z_CHAMBER_B - 0.5))
    cav_a = Part.makeCylinder(R_CHAMBER_IN, Z_CHAMBER_A - 126.0 + 0.5, V(0, 0, 126.0))
    cav_mid = Part.makeCylinder(R_JACKET_OUT, 252.0, V(0, 0, -126.0))
    body = body.cut(cav_b).cut(cav_a).cut(cav_mid)

    # b) Innere Hohlraeume der A- und B-Oelabsaugtaschen (Trichter-Innenraum + Saugkanal-Bohrung!)
    for tag, z1, z2 in (("A", Z_SUMP_A_1, Z_SUMP_A_2), ("B", Z_SUMP_B_1, Z_SUMP_B_2)):
        zc = 0.5 * (z1 + z2)
        wi_top = Part.makePolygon([
            V(-SUMP_HALF_X, 120.0, z1 + 2.0),
            V( SUMP_HALF_X, 120.0, z1 + 2.0),
            V( SUMP_HALF_X, 120.0, z2 - 2.0),
            V(-SUMP_HALF_X, 120.0, z2 - 2.0),
            V(-SUMP_HALF_X, 120.0, z1 + 2.0),
        ])
        wi_bot = Part.makePolygon([
            V(-SUMP_HALF_X + 18.0, Y_SUMP_BOT - 8.0, z1 + 9.0),
            V( SUMP_HALF_X - 18.0, Y_SUMP_BOT - 8.0, z1 + 9.0),
            V( SUMP_HALF_X - 18.0, Y_SUMP_BOT - 8.0, z2 - 9.0),
            V(-SUMP_HALF_X + 18.0, Y_SUMP_BOT - 8.0, z2 - 9.0),
            V(-SUMP_HALF_X + 18.0, Y_SUMP_BOT - 8.0, z1 + 9.0),
        ])
        sump_cav = Part.makeLoft([wi_top, wi_bot], True, True)
        # Saugstutzen-Innenbohrung (Ø 18 mm -> 254 mm2 -> v_oel ~ 1.0 m/s bei 15 l/min!)
        port_bore = Part.makeCylinder(9.0, 46.0, V(-16.0, Y_SUMP_BOT - 16.0, zc), V(0, 1, 0))
        body = body.cut(sump_cav).cut(port_bore)

    # c) Horizontale Spritzoel-Zulaufbohrungen (-X, y=0, z=+161 / -169, Ø 8 mm direkt in Spritzringe!),
    #    INTERNER LE->Stator Kuehlwasser-Uebergabekanal (x=0, z=-80, Ø 16 mm direkt in Stator-Kanal 0!)
    #    & BEIDE Entlueftungs-Innenbohrungen (A- & B-Seite, Ø 17 mm!)
    for z_oil in (161.0, -169.0):
        ob = Part.makeCylinder(4.0, 38.0, V(-168.0, 0.0, z_oil), V(1, 0, 0))
        body = body.cut(ob)
    trans_bore = Part.makeCylinder(8.0, 30.0, V(0.0, -169.0, -80.0), V(0, 1, 0))
    body = body.cut(trans_bore)
    cyc_a_bore = Part.makeCylinder(8.5, 68.0, V(-18.0, -200.0, 154.0), V(0, 1, 0))
    cyc_b_bore = Part.makeCylinder(8.5, 68.0, V(-18.0, -200.0, -178.0), V(0, 1, 0))
    body = body.cut(cyc_a_bore).cut(cyc_b_bore)

    # d) 3 HV-Phasendurchfuehrungen (U, V, W) oben B-Seite (z = -152 mm, kompakt vor B-Entlueftung!)
    for hx in (-30.0, 0.0, 30.0):
        hb = Part.makeCylinder(8.5, 58.0, V(hx, -180.0, -148.0), V(0, 1, 0))
        body = body.cut(hb)

    # e) Gewindekernloecher M8 (Ø 6.8 mm) in allen 24 Schraubenaugen (A & B)
    for ang in boss_angles:
        bx = R_PCD_SHIELD * math.cos(ang)
        by = R_PCD_SHIELD * math.sin(ang)
        ha = Part.makeCylinder(3.4, 24.0, V(bx, by, Z_CHAMBER_A - 22.0), V(0, 0, 1))
        hb = Part.makeCylinder(3.4, 24.0, V(bx, by, Z_CHAMBER_B - 2.0), V(0, 0, 1))
        body = body.cut(ha).cut(hb)

    # f) A- und B-Flansch-Stirnflaechen exakt plan ueberfraesen (garantiert 0.000 mm3 Kollision mit Lagerschilden!)
    trim_a = Part.makeBox(500.0, 500.0, 80.0, V(-250.0, -250.0, Z_CHAMBER_A))
    trim_b = Part.makeBox(500.0, 500.0, 80.0, V(-250.0, -250.0, Z_CHAMBER_B - 80.0))
    body = body.cut(trim_a).cut(trim_b)
    return body.removeSplitter()


def build_endshield_A():
    """
    A-Zwischenwand / Lagerschild zwischen E-Motor (A-Kammer) und integriertem Planetengetriebe (AlSi10Mg):
    - Motorseitig (z=182 mm): zentriert im Hauptgehaeuse (R=134.45), traegt Hybridlager 6012 (z=184..202) & A-RWDR (z=205..213)
    - Getriebeseitig (z=204 mm): plane Dichtflaeche (R=132..172 mm) + Zentrierbund (R=131.95, z=204..210)
      fuer das direkt angeflanschte Planetengetriebe-Gehaeuse (12x M8x55 Durchgangsschrauben auf PCD 324 mm!).
    """
    dz = Z_CHAMBER_A - 164.0  # +18.0 mm Versatz
    pts = [
        (33.5, 160.0 + dz),
        (33.5, 166.0 + dz),
        (R_BEAR_OUT, 166.0 + dz),
        (R_BEAR_OUT, 184.0 + dz),
        (38.0, 184.0 + dz),
        (38.0, 187.0 + dz),
        (R_RWDR_OUT, 187.0 + dz),
        (R_RWDR_OUT, 196.0 + dz),
        (58.0, 196.0 + dz),
        (66.0, 190.0 + dz),
        (131.92, 190.0 + dz),
        (131.92, 204.0),
        (R_FLANGE_OUT, 204.0),
        (R_FLANGE_OUT, Z_CHAMBER_A),
        (R_CHAMBER_IN - 0.15, Z_CHAMBER_A),
        (R_CHAMBER_IN - 0.15, Z_CHAMBER_A - 6.0),
        (124.0, Z_CHAMBER_A - 6.0),
        (122.0, Z_CHAMBER_A + 4.0),
        (60.0, 169.0 + dz),
        (56.0, 160.0 + dz),
    ]
    shield = revolve_rz(pts)

    for deg in SHIELD_BOLT_DEGS:
        ang = math.radians(deg)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        boss = Part.makeCylinder(12.5, 22.0, V(bx, by, Z_CHAMBER_A), V(0, 0, 1))
        hole = Part.makeCylinder(4.5, 28.0, V(bx, by, Z_CHAMBER_A - 3.0), V(0, 0, 1))
        shield = shield.fuse(boss).cut(hole)

    return shield.removeSplitter()


def build_endshield_B():
    """
    B-Lagerschild mit Resolver-Kammer und zentralem Sperrluft-Einlassstutzen (AlSi10Mg),
    angepasst an Z_CHAMBER_B = -190.0 mm (fuer lange 42.3-mm-B-Schweissenden + Verschaltungsring).
    """
    dz = Z_CHAMBER_B - (-168.0)  # -22.0 mm Versatz
    pts = [
        (33.5, -162.0 + dz),
        (33.5, -168.0 + dz),
        (R_BEAR_OUT, -168.0 + dz),
        (R_BEAR_OUT, -186.0 + dz),
        (38.0, -186.0 + dz),
        (38.0, -189.0 + dz),
        (R_RWDR_OUT, -189.0 + dz),
        (R_RWDR_OUT, -197.0 + dz),
        (21.0, -197.0 + dz),
        (21.0, -224.0 + dz),
        (42.0, -224.0 + dz),
        (42.0, -216.0 + dz),
        (30.0, -216.0 + dz),
        (30.0, -201.0 + dz),
        (58.0, -198.0 + dz),
        (64.0, -193.0 + dz),
        (148.0, -186.0 + dz),
        (R_FLANGE_OUT, -182.0 + dz),
        (R_FLANGE_OUT, Z_CHAMBER_B),
        (R_CHAMBER_IN - 0.15, Z_CHAMBER_B),
        (R_CHAMBER_IN - 0.15, Z_CHAMBER_B + 6.0),
        (124.0, Z_CHAMBER_B + 6.0),
        (122.0, Z_CHAMBER_B - 4.0),
        (60.0, -171.0 + dz),
        (56.0, -162.0 + dz),
    ]
    shield = revolve_rz(pts)

    # 8 durchgehende, der Konusform exakt folgende Guss-Radialrippen von Nabe (r=54) bis Flanschrand (r=154)!
    rib_prof_b = Part.makePolygon([
        V(54.0, -3.0, -219.0),
        V(154.0, -3.0, -211.0),
        V(154.0, -3.0, -198.0),
        V(54.0, -3.0, -203.0),
        V(54.0, -3.0, -219.0),
    ])
    rib_base_b = Part.Face(rib_prof_b).extrude(V(0, 6.0, 0))
    for k in range(8):
        deg = 22.5 + k * 45.0
        rib = rib_base_b.copy()
        rib.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        shield = shield.fuse(rib)

    for deg in SHIELD_BOLT_DEGS:
        ang = math.radians(deg)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        boss = Part.makeCylinder(12.5, 16.0, V(bx, by, Z_CHAMBER_B - 16.0), V(0, 0, 1))
        hole = Part.makeCylinder(4.5, 24.0, V(bx, by, Z_CHAMBER_B - 20.0), V(0, 0, 1))
        shield = shield.fuse(boss).cut(hole)

    for k in range(4):
        ang = math.radians(45.0 + k * 90.0)
        fx, fy = 35.0 * math.cos(ang), 35.0 * math.sin(ang)
        fh = Part.makeCylinder(3.2, 14.0, V(fx, fy, -226.0 + dz), V(0, 0, 1))
        shield = shield.cut(fh)

    return shield.removeSplitter()


def build_sump_internals():
    """
    A- und B-Oelabsaug-Einbauten (jeweils getrennt in A- und B-Tasche):
    1. Gelochtes Beruhigungs-/Schwallblech (Edelstahl, y = 148 mm)
    2. Schraeges Feinsieb / Strainer (Edelstahl-Mesh-Rahmen, y = 166..176 mm)
    3. Unterer Saug-Sammlerblock / 2-in-1-Trockensumpf-Saugleitung (Alu-Guss/Rohr)
       mit getrennten Anschlüssen A & B (fuer Tandem-Absaugung / kalibrierte Drosselung)
    """
    baffles = []
    strainers = []
    suction_pipes = []

    for tag, z1, z2 in (("A", Z_SUMP_A_1, Z_SUMP_A_2), ("B", Z_SUMP_B_1, Z_SUMP_B_2)):
        zc = 0.5 * (z1 + z2)
        dz = z2 - z1 - 8.0
        # 1. Schwallblech (2.5 mm stark, mit 3x2 Ablauf-Langloechern)
        bf = Part.makeBox(92.0, 2.5, dz, V(-46.0, 146.0, z1 + 4.0))
        for ix in (-28.0, 0.0, 28.0):
            for iz in (-9.0, 9.0):
                sl = Part.makeCylinder(5.5, 8.0, V(ix, 143.0, zc + iz), V(0, 1, 0))
                bf = bf.cut(sl)
        baffles.append(bf)

        # 2. Feinsieb-Rahmen (y = 162 mm, kompakt in der 186-mm-Tasche)
        st = Part.makeBox(78.0, 3.0, dz - 8.0, V(-39.0, 162.0, z1 + 8.0))
        for ix in (-24.0, -8.0, 8.0, 24.0):
            for iz in (-7.0, 7.0):
                op = Part.makeBox(10.0, 8.0, 8.0, V(ix - 5.0, 159.0, zc + iz - 4.0))
                st = st.cut(op)
        strainers.append(st)

        # 3. Kompakter 2-Loch-Oval-Saugflansch + Kniebogen (+14 mm angehoben -> y_pipe = 218 mm!)
        cf = make_oval_flange(-16.0, Y_SUMP_BOT + 14.0, zc, r=11.0, half_pitch=22.0, thick=6.0, axis="y")
        cf_b = Part.makeCylinder(9.5, 10.0, V(-16.0, Y_SUMP_BOT + 13.0, zc), V(0, 1, 0))
        drop = Part.makeCylinder(12.5, 14.0, V(-16.0, Y_SUMP_BOT + 20.0, zc), V(0, 1, 0))
        knee = Part.makeSphere(13.5, V(-16.0, Y_SUMP_BOT + 32.0, zc))
        drop_b = Part.makeCylinder(9.5, 22.0, V(-16.0, Y_SUMP_BOT + 18.0, zc), V(0, 1, 0))
        suction_pipes.append(cf.fuse(drop).fuse(knee).cut(cf_b).cut(drop_b))

    # 3. Getriebe-Trockensumpf-Saugstutzen (z = +255.0 mm) ebenfalls kompakt mit 2-Loch-Ovalflansch!
    zc_g = 255.0
    cf_g = make_oval_flange(-16.0, Y_SUMP_BOT + 14.0, zc_g, r=11.0, half_pitch=22.0, thick=6.0, axis="y")
    cf_gb = Part.makeCylinder(9.5, 10.0, V(-16.0, Y_SUMP_BOT + 13.0, zc_g), V(0, 1, 0))
    drop_g = Part.makeCylinder(12.5, 14.0, V(-16.0, Y_SUMP_BOT + 20.0, zc_g), V(0, 1, 0))
    knee_g = Part.makeSphere(13.5, V(-16.0, Y_SUMP_BOT + 32.0, zc_g))
    drop_gb = Part.makeCylinder(9.5, 22.0, V(-16.0, Y_SUMP_BOT + 18.0, zc_g), V(0, 1, 0))
    suction_pipes.append(cf_g.fuse(drop_g).fuse(knee_g).cut(cf_gb).cut(drop_gb))

    # Horizontale 3-in-1-Saug-Sammelgalerie (y_pipe = 218 mm -> +14 mm Bodenfreiheit!) mit 2-Loch-Pumpenflansch
    zc_b = 0.5 * (Z_SUMP_B_1 + Z_SUMP_B_2)
    y_pipe = Y_SUMP_BOT + 32.0
    pipe_ext = Part.makeCylinder(13.0, zc_g - zc_b, V(-16.0, y_pipe, zc_b), V(0, 0, 1))
    pipe_in = Part.makeCylinder(10.0, zc_g - zc_b + 8.0, V(-16.0, y_pipe, zc_b - 4.0), V(0, 0, 1))
    # Zylindrischer Verteilerkoerper in der Mitte (z = -23..+23) mit 2-Loch-Oval-Pumpenflansch (-X)
    t_cyl = Part.makeCylinder(18.0, 46.0, V(-16.0, y_pipe, -23.0), V(0, 0, 1))
    t_cap1 = Part.makeCone(18.0, 13.0, 7.0, V(-16.0, y_pipe, 23.0), V(0, 0, 1))
    t_cap2 = Part.makeCone(18.0, 13.0, 7.0, V(-16.0, y_pipe, -23.0), V(0, 0, -1))
    t_out = Part.makeCylinder(14.0, 30.0, V(-62.0, y_pipe, 0.0), V(1, 0, 0))
    t_fl = make_oval_flange(-62.0, y_pipe, 0.0, r=11.0, half_pitch=20.0, thick=7.0, axis="x")
    t_out_b = Part.makeCylinder(10.5, 50.0, V(-65.0, y_pipe, 0.0), V(1, 0, 0))
    manifold = pipe_ext.fuse(t_cyl).fuse(t_cap1).fuse(t_cap2).fuse(t_out).fuse(t_fl).cut(pipe_in).cut(t_out_b)
    for sp in suction_pipes:
        manifold = manifold.fuse(sp)
    for dz_p in (-20.0, 20.0):
        manifold = manifold.cut(Part.makeCylinder(3.2, 12.0, V(-64.0, y_pipe, dz_p), V(1, 0, 0)))

    return Part.makeCompound(baffles), Part.makeCompound(strainers), manifold


def build_spray_rings_and_nozzles():
    """A- und B-Spritzoelringe direkt vor den langen Wickelkoepfen (z=+161 / -169 mm) mit je 12 schraegen Messingduesen."""
    rings = []
    nozzles = []
    for side, zs, dz_aim in (("A", 161.0, -1.0), ("B", -169.0, 1.0)):
        ring = revolve_rz([
            (126.0, zs - 5.0),
            (134.0, zs - 5.0),
            (134.0, zs + 5.0),
            (126.0, zs + 5.0),
        ])
        rings.append(ring)
        for k in range(12):
            ang = math.radians(15.0 + k * 30.0)
            r_n = 125.5
            px, py = r_n * math.cos(ang), r_n * math.sin(ang)
            # Duese zielt schraeg-einwaerts direkt auf die langen 34..42-mm-Kupfer-Wickelkoepfe!
            dir_v = V(-0.78 * math.cos(ang), -0.78 * math.sin(ang), 0.62 * dz_aim)
            noz = Part.makeCylinder(2.4, 9.5, V(px, py, zs), dir_v)
            bore = Part.makeCylinder(0.8, 11.0, V(px, py, zs) - dir_v * 0.5, dir_v)
            nozzles.append(noz.cut(bore))
    return Part.makeCompound(rings), Part.makeCompound(nozzles)


def build_labyrinth_collars():
    """
    Kombinierte 2-Zahn-Labyrinth- & Gegenstrom-Oel-Schleuder-Endscheiben auf A- und B-Seite:
    - Innen (z = +-115.2..+-122.2 mm): 2-Zahn-Endkragen-Labyrinth (0.45 mm Dichtspalt zum Luftspalt)
    - Aussen dahinter (z = +-122.2..+-128.5 mm):
      Sammelring bei r = 68..74 mm (nimmt Oel aus den 3 ankommenden Gegenstrom-Kanaelen r=71 mm auf:
      auf A-Seite aus Kanal 3 [B->A], auf B-Seite aus Kanal 4 [A->B]!) +
      12 schraege Oel-Schleuderbohrungen (Ø 2.6 mm bis r=93.5 mm) -> spritzen auf die langen A- & B-Wickelkoepfe!
    """
    rot_collars = []
    stat_collars = []
    for z_sign in (-1.0, 1.0):
        z_in = z_sign * 115.2
        z_mid = z_sign * 122.2
        za, zb = min(z_in, z_mid), max(z_in, z_mid)
        if z_sign > 0:
            pts = [
                (R_SHAFT_OUT, 115.2), (94.45, 115.2), (94.45, 117.2), (92.4, 117.2),
                (92.4, 118.8), (94.45, 118.8), (94.45, 120.4), (92.4, 120.4),
                (92.4, 122.2), (93.5, 122.2), (93.5, 128.5), (R_SHAFT_OUT, 128.5),
            ]
        else:
            pts = [
                (R_SHAFT_OUT, -128.5), (93.5, -128.5), (93.5, -122.2), (92.4, -122.2),
                (92.4, -120.4), (94.45, -120.4), (94.45, -118.8), (92.4, -118.8),
                (92.4, -117.2), (94.45, -117.2), (94.45, -115.2), (R_SHAFT_OUT, -115.2),
            ]
        rc = revolve_rz(pts)
        # Innerer Oel-Sammelring auf r = 67.5 .. 74.5 mm (exakt auf Achse der Blechpaket-Oelkanaele r=71 mm!)
        z_s1 = z_sign * 115.0
        z_s2 = z_sign * 126.2
        ring_cav = revolve_rz([
            (67.5, min(z_s1, z_s2)), (74.5, min(z_s1, z_s2)),
            (74.5, max(z_s1, z_s2)), (67.5, max(z_s1, z_s2)),
        ])
        rc = rc.cut(ring_cav)
        # 12 schraege Oel-Schleuderbohrungen (Ø 2.6 mm) von r=71 mm nach aussen auf die langen Wickelkoepfe!
        z_jet = z_sign * 124.8
        for k in range(12):
            ang = math.radians(k * 30.0)
            p0 = V(70.0 * math.cos(ang), 70.0 * math.sin(ang), z_jet)
            dv = V(0.95 * math.cos(ang), 0.95 * math.sin(ang), 0.31 * z_sign)
            jb = Part.makeCylinder(1.3, 30.0, p0, dv)
            rc = rc.cut(jb)
        rot_collars.append(rc)

        sc = revolve_rz([(94.95, za), (99.5, za), (99.5, zb), (94.95, zb)])
        stat_collars.append(sc)
    return Part.makeCompound(rot_collars), Part.makeCompound(stat_collars)


def build_hybrid_bearings_and_rwdr():
    """
    2x Hybrid-Rillenkugellager 6012 (Ø 60 x 95 x 18 mm, 100Cr6-Ringe + 14x Si3N4-Keramikkugeln)
    2x Radial-Wellendichtringe DIN 3760 A 60x80x8 FKM mit Zugfeder
    """
    races = []
    balls = []
    rwdrs = []
    for zc in (Z_BEAR_A, Z_BEAR_B):
        # Innenring mit Laufbahn-Auskehlung
        ri = revolve_rz([
            (30.0, zc - 9.0), (35.5, zc - 9.0), (35.5, zc - 4.2),
            (33.8, zc - 2.0), (33.8, zc + 2.0), (35.5, zc + 4.2),
            (35.5, zc + 9.0), (30.0, zc + 9.0),
        ])
        # Aussenring mit Laufbahn-Auskehlung
        ro = revolve_rz([
            (42.0, zc - 9.0), (47.5, zc - 9.0), (47.5, zc + 9.0),
            (42.0, zc + 9.0), (42.0, zc + 4.2), (43.7, zc + 2.0),
            (43.7, zc - 2.0), (42.0, zc - 4.2),
        ])
        races.extend([ri, ro])
        # 14 Si3N4-Keramikkugeln (Ø 9.6 mm auf Teilkreis r=38.75 mm)
        for k in range(14):
            ang = math.radians(12.857 + k * (360.0 / 14.0))
            b = Part.makeSphere(4.8, V(38.75 * math.cos(ang), 38.75 * math.sin(ang), zc))
            balls.append(b)

    for zc in (Z_RWDR_A, Z_RWDR_B):
        # FKM-Dichtkoerper mit Dichtlippe an r=30.0 mm
        seal = revolve_rz([
            (30.1, zc - 3.8), (32.5, zc - 3.8), (32.5, zc - 1.5),
            (37.5, zc - 1.5), (37.5, zc - 4.0), (40.0, zc - 4.0),
            (40.0, zc + 4.0), (31.5, zc + 4.0), (30.1, zc + 2.0),
        ])
        rwdrs.append(seal)

    return Part.makeCompound(races), Part.makeCompound(balls), Part.makeCompound(rwdrs)


def build_stepped_shaft_airtube_and_stamped_rotor(orig_rotor_shape):
    """
    FERTIGUNGSGERECHTE 2.5D-STANZPAKET-KONSTRUKTION (OHNE ROEHRCHEN!):
    Bohrungen gibt es NUR in der Welle [1/2]. Alle Luft- und Gegenstrom-Oelkanaele im
    Rotorblechpaket werden wie im 3D-Druck durch 5 gestanzte/lasergeschnittene Blech-Typen
    (L1..L5, 0.20 mm NO20) gestapelt -> direkt als B-Rep-Hohlraeume aus dem echten Rotor
    herausgeschnitten!
      - L1 (z = -1..+1 mm, 10 Bleche): 6 radiale 2x2-mm-Luftspeichen (30°,90°,150°,210°,270°,330°)
                                       + 6 axiale Ø 6.0 mm Oel-Durchgaenge (20° versetzt)
      - L2 (|z| = 1..103 mm):          Standard-Aktivblech mit 6 axialen Ø 6.0 mm Oel-Stanzloechern (r=71 mm)
      - L3 (z = -109..-103 mm, 30 Bl.):3 radiale Oel-Speichenschlitze Typ 3 (B->A, 250°/10°/130°, 5x6 mm)
      - L4 (z = +103..+109 mm, 30 Bl.):3 radiale Oel-Speichenschlitze Typ 4 (A->B, 110°/230°/350°, 5x6 mm)
      - L5 (|z| = 109..115 mm, 30 Bl.):End-Deckbleche (schliessen radiale Schlitze ab; lassen nur
                                       Typ 3 an A [+115] und Typ 4 an B [-115] offen!)
    """
    R_STEP_IN = 12.0
    Z_STEP = 34.0
    R_OIL_AX = 71.0      # 4.77 mm unter Magnet-Unterkante (R_mag_min = 78.77 mm) -> 0.000 mm3 Kollision!
    Z_OIL_IN = 106.0     # Mitte der gestanzten Verteilerbleche L3 (-109..-103) & L4 (+103..+109)
    ANGLES_AIR = [30.0, 90.0, 150.0, 210.0, 270.0, 330.0]
    ANGLES_3 = [250.0, 10.0, 130.0]   # Typ 3 (B->A): 250° oben, 20° aus 270°-Schnitt gedreht
    ANGLES_4 = [110.0, 230.0, 350.0]  # Typ 4 (A->B): 110° unten, 20° aus 90°-Schnitt gedreht

    # 1. Einteilige abgestufte Hohlwelle [1 & 2] — laeuft rechts als Ø-44-mm-Steckverzahnung direkt ins Sonnenrad (z=+282)!
    shaft_pts = [
        (R_SHAFT_IN, -226.0), (R_SHAFT_OUT, -226.0), (R_SHAFT_OUT, 220.0),
        (22.0, 220.0), (22.0, 282.0), (16.0, 282.0),
        (16.0, 216.0), (R_SHAFT_IN, 212.0),
        (R_SHAFT_IN, Z_STEP), (R_STEP_IN, Z_STEP - 4.0),
        (R_STEP_IN, -Z_STEP + 4.0), (R_SHAFT_IN, -Z_STEP),
    ]
    shaft = revolve_rz(shaft_pts)
    # Umlaufende 3.2-mm-Luft-Verteilernut innen im Mittenabsatz (z = -1.6..+1.6 mm) fuer 6x(3x4mm)-Speichen!
    air_groove = revolve_rz([(11.5, -1.6), (14.2, -1.6), (14.2, 1.6), (11.5, 1.6)])
    shaft = shaft.cut(air_groove)
    for deg in ANGLES_AIR:
        ch = Part.makeBox(R_SHAFT_OUT - R_STEP_IN + 4.0, 4.0, 3.2, V(R_STEP_IN - 2.0, -2.0, -1.6))
        ch.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        shaft = shaft.cut(ch)
    for deg in ANGLES_3:
        ang = math.radians(deg)
        ob = Part.makeCylinder(2.6, 16.0, V(18.0 * math.cos(ang), 18.0 * math.sin(ang), -Z_OIL_IN),
                               V(math.cos(ang), math.sin(ang), 0.0))
        shaft = shaft.cut(ob)
    for deg in ANGLES_4:
        ang = math.radians(deg)
        ob = Part.makeCylinder(2.6, 16.0, V(18.0 * math.cos(ang), 18.0 * math.sin(ang), +Z_OIL_IN),
                               V(math.cos(ang), math.sin(ang), 0.0))
        shaft = shaft.cut(ob)

    # 2. Koaxiales Sperrluft-Rohr [5] (laeuft koaxial durch die hohle Getriebe-Abtriebswelle bis z=+376 mm, axial einstellbar!)
    tube_pts = [
        (0.0, -30.0), (11.85, -30.0), (11.85, 34.0),
        (10.8, 36.0), (10.8, 364.0),
        (15.5, 364.0), (15.5, 376.0),
        (8.2, 376.0), (8.2, -25.0), (0.0, -25.0),
    ]
    air_tube = revolve_rz(tube_pts)
    for z_or in (-21.0, 21.0):
        og = revolve_rz([(9.6, z_or - 1.4), (12.2, z_or - 1.4), (12.2, z_or + 1.4), (9.6, z_or + 1.4)])
        air_tube = air_tube.cut(og)
    for deg in ANGLES_AIR:
        ang = math.radians(deg)
        ap = Part.makeCylinder(1.6, 16.0, V(0, 0, 0.0), V(math.cos(ang), math.sin(ang), 0.0))
        air_tube = air_tube.cut(ap)

    tube_orings = Part.makeCompound([
        Part.makeTorus(10.85, 1.35, V(0, 0, -21.0), V(0, 0, 1)),
        Part.makeTorus(10.85, 1.35, V(0, 0, +21.0), V(0, 0, 1)),
    ])

    # 3. Gestanztes Mitten-Blechpaket L1 (z=-1.5..+1.5 mm, 15x 0.20 mm NO20-Bleche = 1.3 % Aktivlaenge):
    #    Optimierte 6 radiale 3x4-mm-Luftspeichen (72 mm2 -> Δp_AB,krit = 12.0 mbar, 333 W!)
    #    + 6 axiale Ø 6.0 mm Oel-Stanzloecher (20° versetzt)
    hub = revolve_rz([(R_SHAFT_OUT, -1.5), (R_ROTOR_OUT, -1.5), (R_ROTOR_OUT, 1.5), (R_SHAFT_OUT, 1.5)])
    for deg in ANGLES_AIR:
        ch = Part.makeBox(R_ROTOR_OUT - R_SHAFT_OUT + 4.0, 4.0, 3.2, V(R_SHAFT_OUT - 2.0, -2.0, -1.6))
        ch.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        hub = hub.cut(ch)
    for deg in ANGLES_3 + ANGLES_4:
        ang = math.radians(deg)
        ob = Part.makeCylinder(3.0, 5.0, V(R_OIL_AX * math.cos(ang), R_OIL_AX * math.sin(ang), -2.5), V(0, 0, 1))
        hub = hub.cut(ob)

    # 4. ECHTES GESTANZTES ROTOR-BLECHPAKET (L2 + L3 + L4 + L5):
    cut_tools = []
    # a) 3.0-mm-Mittenzone z=[-1.5..+1.5] freischneiden (dort sitzt das optimierte Blechpaket L1!)
    cut_tools.append(Part.makeCylinder(R_ROTOR_OUT + 2.0, 3.0, V(0, 0, -1.5), V(0, 0, 1)))
    # b) Typ 3 (B->A): 3 axiale Stanzkanaele (Ø 6.0 mm, r=71 mm, z=-109..+116 -> links durch Deckblech L5 ZU, rechts OFFEN!)
    #    + 3 radiale Stanz-Speichenschlitze in Blechtyp L3 (z=-109..-103 mm, 5 mm breit, r=28..71 mm!)
    for deg in ANGLES_3:
        ang = math.radians(deg)
        ca, sa = math.cos(ang), math.sin(ang)
        cut_tools.append(Part.makeCylinder(3.0, 116.0 - (-109.0), V(R_OIL_AX * ca, R_OIL_AX * sa, -109.0), V(0, 0, 1)))
        slot = Part.makeBox(R_OIL_AX - 28.0, 5.0, 6.0, V(28.0, -2.5, -109.0))
        slot.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        cut_tools.append(slot)
    # c) Typ 4 (A->B): 3 axiale Stanzkanaele (Ø 6.0 mm, r=71 mm, z=-116..+109 -> rechts durch Deckblech L5 ZU, links OFFEN!)
    #    + 3 radiale Stanz-Speichenschlitze in Blechtyp L4 (z=+103..+109 mm, 5 mm breit, r=28..71 mm!)
    for deg in ANGLES_4:
        ang = math.radians(deg)
        ca, sa = math.cos(ang), math.sin(ang)
        cut_tools.append(Part.makeCylinder(3.0, 109.0 - (-116.0), V(R_OIL_AX * ca, R_OIL_AX * sa, -116.0), V(0, 0, 1)))
        slot = Part.makeBox(R_OIL_AX - 28.0, 5.0, 6.0, V(28.0, -2.5, 103.0))
        slot.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        cut_tools.append(slot)

    stamped_rotor = orig_rotor_shape.cut(Part.makeCompound(cut_tools))
    oil_cavities_vis = Part.makeCompound(cut_tools[1:])  # Nur fuer Kollisionspruefung gegen Magnete!

    return shaft, air_tube, tube_orings, hub, stamped_rotor, oil_cavities_vis


def build_inverter_le_with_cooling():
    """
    VOLLSTAENDIGE 800-V-SiC-LEISTUNGSELEKTRONIK (LE) MIT INTEGRIERTER PIN-FIN-WASSERKUEHLUNG
    UND NORMGERECHTER VERSCHRAUBUNG (sitzt direkt auf dem oberen Montagepad y = -168 mm!):
      1. LE_CoolerHousing (AlSi10Mg-Druckgusswanne + integrierte Pin-Fin-Kuehlkammer):
         - Unterseite plan bei y = -168.0 mm (auf Motor-Montagepad)
         - Interne Wasserkuehlkammer (y = -173 .. -185 mm, 12 mm hoch) mit 60 stehenden Pin-Fins (Ø 5 mm)
           direkt unter den 6 SiC-Halbbruecken-Modulen + Einlassstutzen (DN 16, A-seitig) &
           Uebergabebogen (LE_CoolantBridge) direkt in den Stator-Wasserkuehlmantel (Reihenschaltung)!
         - 6 aussenliegende M8-Schraubaugen (x=+-98, z=-148/-22/+104 mm -> 100 % von oben frei zugaenglich!)
           + 2 Passstifte Ø 8 H7 (ISO 8734)
         - Durchbruch unten bei z=-152 mm fuer die 3 B-seitigen HV-Phasenbolzen (U/V/W)
         - Obere Rahmenwand bis y = -246 mm mit 12x M5-Deckel-Gewindeaugen & O-Ring-Dichtnut
      2. LE_PowerElectronics (reale 800-V-SiC-Komponenten):
         - 6x SiC-MOSFET-Leistungsmodule (U/V/W High-/Low-Side) auf TIM-Pad (y = -191..-203 mm) + 12x M4-Schrauben
         - 800-V-DC-Link-Folienkondensator-Block (130 x 56 x 34 mm) + HV-DC-Stecker (A-Stirnseite, orange)
         - 3x CNC-Kupfer-AC-Phasen-Busbars (U/V/W) mit Hall-Stromsensoren + 3x M6-Klemmverschraubung
           direkt auf den 3 HV-Motorbolzen (z = -152 mm)!
      3. LE_PCBs_Stack (2-Ebenen-Platinenstapel auf 8x M4-Messing-Abstandsbolzen):
         - Gate-Driver-Platine (180 x 112 x 1.8 mm, y = -218 mm) mit 6 isolierten Gate-Trafos
         - Control-/MCU-Platine (180 x 112 x 1.8 mm, y = -234 mm) + seitlicher LV-Stecker
      4. LE_TopCover + LE_CoverGasket + LE_Bolts_All:
         - Verrippter EMV-Alu-Druckgussdeckel (y = -246..-258 mm) + FKM-Dichtschnur
         - Alle Schrauben: 6x M8x30 (LE auf Motor), 12x M5x20 (Deckel), 12x M4x12 (SiC), 3x M6-Muttern (HV-Busbar),
           2x Ø 8 Passstifte!
    """
    Y0 = -168.0  # Planflaeche auf Motor-Gehaeuse

    # ── 1. HERMETISCH DICHTE LE-Wanne (IP6K9K) mit 6 aussen angegossenen M8-Ohren + 60-Pin-Fin-Kuehlkammer ─
    # Geschlossene Aussenwand: x in [-96..+96] (192 mm, 8 mm Wandstaerke -> innen [-88..+88] 100 % dicht!), z in [-162..+118]
    outer_box = Part.makeBox(192.0, 82.0, 280.0, V(-96.0, Y0 - 82.0, -162.0))
    # 6 aussen angegossene M8-Befestigungsohren (x=+-106 mm, 14 mm dick, 100 % frei von oben mit Stecknuss zugaenglich!)
    for sx, sz in INV_MOUNT_XZ:
        ear_cyl = Part.makeCylinder(12.5, 14.0, V(sx, Y0 - 14.0, sz), V(0, 1, 0))
        ear_web = Part.makeBox(16.0, 14.0, 20.0, V(sx - 16.0 if sx > 0 else sx, Y0 - 14.0, sz - 10.0))
        hole = Part.makeCylinder(4.5, 18.0, V(sx, Y0 - 16.0, sz), V(0, 1, 0))
        outer_box = outer_box.fuse(ear_cyl).fuse(ear_web).cut(hole)
    # 2 Passstift-Bohrungen Ø 8 H7 im massiven Kuehlboden (16 mm innen von Aussenwand -> 100 % dicht!)
    for px, pz in ((-80.0, -138.0), (80.0, 102.0)):
        outer_box = outer_box.cut(Part.makeCylinder(4.0, 12.0, V(px, Y0 - 12.0, pz), V(0, 1, 0)))

    # Elektronik-Innenraum der Wanne ausschneiden (ueber dem 25-mm-Kuehlboden: y = -193 .. -252 mm; 7 mm dichte Rueckwand z=-162..-155!)
    elec_cav = Part.makeBox(176.0, 60.0, 250.0, V(-88.0, Y0 - 84.0, -146.0))
    hv_cav = Part.makeBox(104.0, 60.0, 20.0, V(-52.0, Y0 - 84.0, -155.0))
    outer_box = outer_box.cut(elec_cav).cut(hv_cav)

    # 3 Durchgangsloecher im Boden fuer die 3 B-seitigen HV-Phasen-Isolatoren (z = -148 mm, r=8.4 -> 5.6 mm Wand bis z=-162!)
    for hx in (-30.0, 0.0, 30.0):
        outer_box = outer_box.cut(Part.makeCylinder(8.4, 30.0, V(hx, Y0 - 28.0, -148.0), V(0, 1, 0)))

    # INTEGRIERTE PIN-FIN-WASSERKUEHLKAMMER im Boden (y = -188 .. -176 mm, 12 mm hoch -> Stutzen bleibt 100 % oberhalb y=-168!)
    cool_cav = Part.makeBox(148.0, 12.0, 206.0, V(-74.0, Y0 - 20.0, -126.0))
    outer_box = outer_box.cut(cool_cav)
    pins = []
    for ix in range(6):
        px = -55.0 + ix * 22.0
        for iz in range(10):
            pz = -112.0 + iz * 20.0
            pins.append(Part.makeCylinder(2.6, 12.4, V(px, Y0 - 20.2, pz), V(0, 1, 0)))
    outer_box = outer_box.fuse(Part.makeCompound(pins))

    # 1. EINZIGER externer LE-Kaltwasser-Einlass (-X, z = +41 mm -> exakt mittig zwischen M8-Ohren z=-22 & +104!)
    #    als verschraubter 2-Loch-Ovalflansch (2x M6) + VDA-Stutzen (DN 16/20)!
    st = Part.makeCylinder(10.5, 24.0, V(-120.0, Y0 - 14.0, 41.0), V(1, 0, 0))
    le_fl = make_oval_flange(-120.0, Y0 - 14.0, 41.0, r=9.5, half_pitch=19.0, thick=7.0, axis="x")
    br = Part.makeCylinder(7.5, 58.0, V(-122.0, Y0 - 14.0, 41.0), V(1, 0, 0))
    outer_box = outer_box.fuse(st).fuse(le_fl).cut(br)
    for dz_b in (-19.0, 19.0):
        outer_box = outer_box.cut(Part.makeCylinder(2.6, 14.0, V(-121.0, Y0 - 14.0, 41.0 + dz_b), V(1, 0, 0)))

    # 2. INTERNER vertikaler LE->Stator Kuehlwasser-Uebergabekanal (x=0, z=-80 mm, Ø 16 mm -> genau in Stator-Kanal 0!)
    #    + gefraeste O-Ring-Nut in der Planflaeche y = -168.0 mm (KEINE externe Kuehlwasserbruecke mehr!)
    outer_box = outer_box.cut(Part.makeCylinder(8.0, 14.0, V(0.0, Y0 - 10.0, -80.0), V(0, 1, 0)))
    or_groove = Part.makeCylinder(12.8, 2.4, V(0.0, Y0 - 2.2, -80.0), V(0, 1, 0)).cut(
        Part.makeCylinder(9.8, 4.0, V(0.0, Y0 - 3.0, -80.0), V(0, 1, 0))
    )
    outer_box = outer_box.cut(or_groove)

    # Oberer umlaufender Deckel-Flanschkragen (x in [-102..+102], z in [-162..+118], y = -250..-236 mm, 14 mm hoch) mit 12x M5-Sacklochgewinden!
    top_flange = Part.makeBox(204.0, 14.0, 280.0, V(-102.0, Y0 - 82.0, -162.0)).cut(
        Part.makeBox(176.0, 18.0, 250.0, V(-88.0, Y0 - 84.0, -146.0))
    ).cut(Part.makeBox(104.0, 18.0, 20.0, V(-52.0, Y0 - 84.0, -155.0)))
    outer_box = outer_box.fuse(top_flange)

    cover_bolt_xz = [
        (-96.0, -152.0), (-96.0, -90.0), (-96.0, -22.0), (-96.0, 44.0), (-96.0, 108.0),
        ( 96.0, -152.0), ( 96.0, -90.0), ( 96.0, -22.0), ( 96.0, 44.0), ( 96.0, 108.0),
        (  0.0, -158.5), (  0.0,  113.0),
    ]
    for cx, cz in cover_bolt_xz:
        outer_box = outer_box.cut(Part.makeCylinder(2.1, 11.0, V(cx, Y0 - 82.0, cz), V(0, 1, 0)))

    # ── 2. Angeschraubte VDA-Kuehlwasser-Gegenflansche (LE-Einlass z=+41, Stator-Auslass z=+80) & 2x M16-Spritzoel-Stutzen ─
    # LE-Einlass-VDA-Stutzen (x = -150..-120, z = +41, y = -182)
    le_in_fl = (make_oval_flange(-126.0, Y0 - 14.0, 41.0, r=9.5, half_pitch=19.0, thick=6.0, axis="x")
                .fuse(Part.makeCylinder(10.0, 26.0, V(-146.0, Y0 - 14.0, 41.0), V(1, 0, 0)))
                .fuse(Part.makeTorus(10.8, 1.4, V(-142.0, Y0 - 14.0, 41.0), V(1, 0, 0)))
                .cut(Part.makeCylinder(7.5, 36.0, V(-150.0, Y0 - 14.0, 41.0), V(1, 0, 0))))
    # Stator-Auslass-VDA-Stutzen (x = -210..-182, z = +80, y = -42)
    st_out_fl = (make_oval_flange(-189.0, -42.0, 80.0, r=13.0, half_pitch=21.0, thick=7.0, axis="x")
                 .fuse(Part.makeCylinder(12.5, 26.0, V(-209.0, -42.0, 80.0), V(1, 0, 0)))
                 .fuse(Part.makeTorus(13.4, 1.5, V(-205.0, -42.0, 80.0), V(1, 0, 0)))
                 .cut(Part.makeCylinder(10.0, 36.0, V(-212.0, -42.0, 80.0), V(1, 0, 0))))
    # 2x eingeschraubte M16x1.5 Spritzoel-Stutzen auf -X (y=0, z=+161 / -169)
    oil_fittings = []
    for z_oil in (161.0, -169.0):
        hex_p = Part.makePolygon([V(-166.0, 11.0 * math.cos(a), z_oil + 11.0 * math.sin(a)) for a in [k * math.pi / 3.0 for k in range(7)]])
        fh = Part.Face(hex_p).extrude(V(-8.0, 0, 0))
        fn = Part.makeCylinder(7.5, 16.0, V(-184.0, 0.0, z_oil), V(1, 0, 0))
        fb = Part.makeCylinder(4.5, 30.0, V(-186.0, 0.0, z_oil), V(1, 0, 0))
        oil_fittings.append(fh.fuse(fn).cut(fb))
    # Gegenflansch + VDA-Stutzen am zentralen Pumpenabgang (-X, y = 218 mm, z = 0)
    pump_fl = (make_oval_flange(-68.0, Y_SUMP_BOT + 32.0, 0.0, r=11.0, half_pitch=20.0, thick=6.0, axis="x")
               .fuse(Part.makeCylinder(12.5, 22.0, V(-84.0, Y_SUMP_BOT + 32.0, 0.0), V(1, 0, 0)))
               .fuse(Part.makeTorus(13.4, 1.5, V(-80.0, Y_SUMP_BOT + 32.0, 0.0), V(1, 0, 0)))
               .cut(Part.makeCylinder(10.0, 32.0, V(-88.0, Y_SUMP_BOT + 32.0, 0.0), V(1, 0, 0))))
    coolant_bridge = Part.makeCompound([le_in_fl.removeSplitter(), st_out_fl.removeSplitter(), pump_fl.removeSplitter()] + oil_fittings)

    # ── 3. SiC-Leistungsmodule (6 Stueck), DC-Link-Kondensator & HV-DC-Stecker (seitlich +X -> A-Entlueftung 100 % frei!) ─
    sic_list = []
    sic_bolts = []
    for sx in (-46.0, 0.0, 46.0):
        for sz in (-104.0, -56.0):
            mod = Part.makeBox(34.0, 11.0, 38.0, V(sx - 17.0, Y0 - 36.0, sz - 19.0))
            fl = Part.makeBox(42.0, 3.0, 44.0, V(sx - 21.0, Y0 - 28.0, sz - 22.0))
            sic_list.append(mod.fuse(fl))
            for bx in (-18.0, 18.0):
                sic_bolts.append(make_bolt(sx + bx, Y0 - 28.0, sz, d_nom=4.0, length=10.0, axis=(0, -1, 0)))

    # 800-V-DC-Link-Folienkondensator-Block (A-Seite: z = -16..+88 mm, y = -227..-193 mm -> sauber unter der oberen Control-Platine!)
    dclink = Part.makeBox(136.0, 32.0, 102.0, V(-68.0, Y0 - 57.0, -16.0))
    # 2-poliger oranger HV-DC-Stecker seitlich an der +X-Flanke (z = +56 mm, y = -216..-242 mm -> A-Entlueftungsdom 100 % FREI!)
    hv_dc_conn = Part.makeBox(26.0, 28.0, 56.0, V(96.0, Y0 - 66.0, 28.0))
    hv_dc_p1 = Part.makeCylinder(9.5, 22.0, V(122.0, Y0 - 52.0, 42.0), V(1, 0, 0))
    hv_dc_p2 = Part.makeCylinder(9.5, 22.0, V(122.0, Y0 - 52.0, 70.0), V(1, 0, 0))
    hv_dc_orange = hv_dc_conn.fuse(hv_dc_p1).fuse(hv_dc_p2)

    # 3x CNC-Kupfer-AC-Phasen-Busbars (U/V/W) + 3x M6-Sechskantmuttern auf den 3 B-Motorbolzen
    ac_bars = []
    hv_nuts = []
    for x_sic, x_mot in ((-46.0, -30.0), (0.0, 0.0), (46.0, 30.0)):
        bar1 = Part.makeBox(12.0, 3.5, 96.0, V(x_sic - 6.0, Y0 - 40.0, -140.0))
        bar2 = Part.makeBox(abs(x_sic - x_mot) + 12.0, 3.5, 14.0,
                            V(min(x_sic, x_mot) - 6.0, Y0 - 40.0, -154.0))
        lug = Part.makeCylinder(7.2, 4.0, V(x_mot, Y0 - 40.0, -148.0), V(0, 1, 0)).cut(
            Part.makeCylinder(4.6, 8.0, V(x_mot, Y0 - 42.0, -148.0), V(0, 1, 0))
        )
        ac_bars.append(bar1.fuse(bar2).fuse(lug))
        nut_p = Part.makePolygon([
            V(x_mot + 6.5 * math.cos(a), Y0 - 40.0, -148.0 + 6.5 * math.sin(a))
            for a in [k * math.pi / 3.0 for k in range(7)]
        ])
        hv_nuts.append(Part.Face(nut_p).extrude(V(0, -6.0, 0)))

    # ── 4. 2-Ebenen-Platinenstapel OHNE Kollision mit DC-Link! ──────────────
    # Gate-Driver-Platine sitzt exakt ueber den 6 SiC-Modulen (z = -132..-24 mm, y = -222..-220 mm)!
    pcb_gate = Part.makeBox(164.0, 2.0, 108.0, V(-82.0, Y0 - 54.0, -132.0))
    # Obere Control-/MCU-Platine ueberspannt beide Zonen mit 10 mm Luft ueber DC-Link (y = -238..-236 mm)!
    pcb_ctrl = Part.makeBox(164.0, 2.0, 214.0, V(-82.0, Y0 - 70.0, -130.0))
    ics = []
    for sx in (-46.0, 0.0, 46.0):
        for sz in (-104.0, -56.0):
            ics.append(Part.makeBox(14.0, 7.0, 14.0, V(sx - 7.0, Y0 - 61.0, sz - 7.0)))
    ics.append(Part.makeBox(22.0, 4.0, 22.0, V(-11.0, Y0 - 74.0, 10.0)))
    standoffs = []
    for sx in (-74.0, 74.0):
        for sz in (-120.0, -34.0):
            standoffs.append(Part.makeCylinder(3.2, 46.0, V(sx, Y0 - 71.0, sz), V(0, 1, 0)))
        for sz in (36.0, 74.0):
            standoffs.append(Part.makeCylinder(3.2, 46.0, V(sx, Y0 - 71.0, sz), V(0, 1, 0)))

    # ── 5. Verrippter Alu-EMV-Deckel + FKM-Dichtschnur + alle LE-Schrauben ──
    cover = Part.makeBox(204.0, 10.0, 280.0, V(-102.0, Y0 - 92.0, -162.0))
    # 5 Rippen 3 mm tief in die Deckelplatte eingebettet (kein koplanarer Spalt!) + removeSplitter()
    for rz in (-120.0, -60.0, 0.0, 60.0, 100.0):
        cover = cover.fuse(Part.makeBox(176.0, 7.0, 5.0, V(-88.0, Y0 - 96.0, rz - 2.5)))
    le_bolts = list(sic_bolts)
    for cx, cz in cover_bolt_xz:
        cover = cover.cut(Part.makeCylinder(2.8, 16.0, V(cx, Y0 - 94.0, cz), V(0, 1, 0)))
        le_bolts.append(make_bolt(cx, Y0 - 92.0, cz, d_nom=5.0, length=20.0, axis=(0, -1, 0)))

    # 6x M8x30 Befestigungsschrauben (LE-Aussenohren auf Motor-Dome -> 100 % von oben mit Nuss zugaenglich!)
    for sx, sz in INV_MOUNT_XZ:
        le_bolts.append(make_bolt(sx, Y0 - 14.0, sz, d_nom=8.0, length=32.0, axis=(0, -1, 0)))
    for px, pz in ((-80.0, -138.0), (80.0, 102.0)):
        le_bolts.append(Part.makeCylinder(3.95, 20.0, V(px, Y0 - 10.0, pz), V(0, 1, 0)))

    # 2x M6 Flanschschrauben am LE-Kaltwasser-Einlass (z=+41) & 2x M6 am Stator-Auslass (z=+80), laengenbuendig!
    for dz_b in (-19.0, 19.0):
        le_bolts.append(make_bolt(-126.0, Y0 - 14.0, 41.0 + dz_b, d_nom=6.0, length=16.0, axis=(-1, 0, 0)))
    for dz_b in (-21.0, 21.0):
        le_bolts.append(make_bolt(-189.0, -42.0, 80.0 + dz_b, d_nom=6.0, length=15.0, axis=(-1, 0, 0)))

    gask_o = Part.makeBox(194.0, 2.2, 272.0, V(-97.0, Y0 - 83.0, -158.0))
    gask_i = Part.makeBox(186.0, 4.0, 264.0, V(-93.0, Y0 - 84.0, -154.0))
    # EPDM/FKM-Transfer-O-Ring in der Planflaeche y=-168 mm (x=0, z=-80) fuer internen LE->Stator-Kuehlkanal!
    trans_oring = Part.makeTorus(11.3, 1.5, V(0.0, Y0 - 0.8, -80.0), V(0, 1, 0))
    gasket = Part.makeCompound([gask_o.cut(gask_i), trans_oring])

    return (
        outer_box.removeSplitter(),
        coolant_bridge,
        Part.makeCompound(sic_list + [dclink] + ics),
        hv_dc_orange,
        Part.makeCompound(ac_bars),
        Part.makeCompound([pcb_gate, pcb_ctrl]),
        Part.makeCompound(standoffs + hv_nuts),
        cover.removeSplitter(),
        gasket,
        Part.makeCompound(le_bolts),
    )


def make_involute_gear_solid(z_teeth, module, width, z0, r_bore=None, r_outer=None,
                             internal=False, phase_rad=0.0, backlash_frac=0.018):
    """
    Erzeugt ein exaktes Evolventen-Zahnrad (aussen- oder innenverzahnt, alpha=20 deg) als B-Rep-Solid.
    - Exakte Phasenlage & DIN-3967-Flankenspiel -> 0.000 mm3 Kollision im B-Rep-Eingriff!
    """
    alpha = math.radians(20.0)
    inv_a = math.tan(alpha) - alpha
    r_p = 0.5 * module * z_teeth
    r_b = r_p * math.cos(alpha)
    pitch_ang = 2.0 * math.pi / z_teeth
    s_half = (0.25 * pitch_ang) * (1.0 - backlash_frac)

    pts = []
    if not internal:
        r_a = r_p + 1.0 * module
        r_f = r_p - 1.25 * module
        psi_b = s_half + inv_a
        t_max = math.sqrt(max((r_a / r_b) ** 2 - 1.0, 1e-6))
        t_min = math.sqrt(max((max(r_f, r_b) / r_b) ** 2 - 1.0, 0.0))
        n_flank = 4
        for k in range(z_teeth):
            th_c = phase_rad + k * pitch_ang
            th_f_r = th_c - min(psi_b + 0.06 * pitch_ang, 0.46 * pitch_ang)
            th_f_l = th_c + min(psi_b + 0.06 * pitch_ang, 0.46 * pitch_ang)
            pts.append(V(r_f * math.cos(th_f_r), r_f * math.sin(th_f_r), z0))
            for i in range(n_flank + 1):
                t = t_min + (t_max - t_min) * (i / n_flank)
                r = r_b * math.sqrt(1.0 + t * t)
                inv_t = t - math.atan(t)
                th = th_c - (psi_b - inv_t)
                pts.append(V(r * math.cos(th), r * math.sin(th), z0))
            for i in range(n_flank, -1, -1):
                t = t_min + (t_max - t_min) * (i / n_flank)
                r = r_b * math.sqrt(1.0 + t * t)
                inv_t = t - math.atan(t)
                th = th_c + (psi_b - inv_t)
                pts.append(V(r * math.cos(th), r * math.sin(th), z0))
            pts.append(V(r_f * math.cos(th_f_l), r_f * math.sin(th_f_l), z0))
        pts.append(pts[0])
        wire = Part.makePolygon(pts)
        face = Part.Face(wire)
        solid = face.extrude(V(0, 0, width))
        if r_bore is not None and r_bore > 0:
            solid = solid.cut(Part.makeCylinder(r_bore, width + 4.0, V(0, 0, z0 - 2.0), V(0, 0, 1)))
        return solid
    else:
        # Innenverzahntes Hohlrad: nach innen zeigende Zaehne bei th_c = phase_rad + k * pitch_ang!
        r_tip_in = r_p - 1.0 * module
        r_root_in = r_p + 1.25 * module
        t_tip = math.sqrt(max((r_tip_in / r_b) ** 2 - 1.0, 1e-6))
        t_root = math.sqrt(max((r_root_in / r_b) ** 2 - 1.0, 1e-6))
        n_flank = 3
        for k in range(z_teeth):
            th_c = phase_rad + k * pitch_ang
            # Rechts-Flanke (von Fuss r_root_in nach Zahnkopf r_tip_in) -> Zahn wird nach innen schmaler!
            for i in range(n_flank + 1):
                t = t_root + (t_tip - t_root) * (i / n_flank)
                r = r_b * math.sqrt(1.0 + t * t)
                inv_t = t - math.atan(t)
                half_w = s_half + (inv_t - inv_a)
                th = th_c - half_w
                pts.append(V(r * math.cos(th), r * math.sin(th), z0))
            # Links-Flanke (von Zahnkopf r_tip_in nach Fuss r_root_in)
            for i in range(n_flank, -1, -1):
                t = t_root + (t_tip - t_root) * (i / n_flank)
                r = r_b * math.sqrt(1.0 + t * t)
                inv_t = t - math.atan(t)
                half_w = s_half + (inv_t - inv_a)
                th = th_c + half_w
                pts.append(V(r * math.cos(th), r * math.sin(th), z0))
        pts.append(pts[0])
        inner_wire = Part.makePolygon(pts)
        inner_solid = Part.Face(inner_wire).extrude(V(0, 0, width + 4.0))
        inner_solid.translate(V(0, 0, -2.0))
        outer_cyl = Part.makeCylinder(r_outer, width, V(0, 0, z0), V(0, 0, 1))
        return outer_cyl.cut(inner_solid)


def build_integrated_planetary_gearbox():
    """
    VOLLSTAENDIG IM GEHAEUSE INTEGRIERTES KOAXIALES PLANETENGETRIEBE (i = 5.000, DIN 3990):
      - Verzahnung: m = 2.25 mm, z_S = 28, z_P = 42 (4 Planeten @ 0/90/180/270 deg), z_H = 112
        -> i = 1 + 112/28 = 5.000, (z_S+z_H)/4 = 35 (exakt!), b = 46 mm, 18CrNiMo7-6 (60 HRC)
        -> T_in = 320 Nm @ 20.000 rpm -> T_out = 1.600 Nm @ 4.000 rpm (SF_H = 2.49 S1!)
      - Integriertes AlSi10Mg-Druckguss-Getriebegehaeuse (Gearbox_Housing_A, z=204..304 mm, R_out=148.5 mm):
        * Buendig am A-Zwischenschild (PCD 324 mm, 12x M8x55 Durchgangsschrauben mit 100 % Nuss-Freigang!)
        * Integrierte untere Getriebe-Oelabsaugtasche (z=224..286, y_bot=186 mm -> 3-in-1-Saug-Sammler!)
        * Oberer M18-Oeleinfuell-/Pruefstopfen + interner Getriebe-Spritzoelring (4 Duesen auf Eingriff!)
      - Integrierter Getriebe-Frontdeckel (Gearbox_Cover_A, z=304..340 mm, 12x M8x32 auf PCD 324 mm):
        * Axialer Hohlrad-Haltebund, Abtriebs-Rillenkugellager 6016 (Ø 80x125x22) & Abtriebs-RWDR 80x100x10
      - Planetentraeger + hohle Abtriebswelle (R_in=17 mm -> koaxialer Freigang fuer Air_Tube_5!)
        + 6-Loch-Abtriebsflansch (Ø 124 mm, 6x M10x25 auf PCD 104 mm)!
    """
    M = 2.25
    Z_S, Z_P, Z_H = 28, 42, 112
    R_ORB = 0.5 * M * (Z_S + Z_P)  # 78.75 mm
    Z_G1, Z_G2 = 236.0, 282.0      # b = 46.0 mm
    B_G = Z_G2 - Z_G1

    # ── 1. Echte Evolventen-Verzahnung: Sonne, 4x Planeten (0/90/180/270°), Hohlrad ─
    sun = make_involute_gear_solid(Z_S, M, B_G, Z_G1, r_bore=22.05, internal=False, phase_rad=0.0)

    planets = []
    for deg in (0.0, 90.0, 180.0, 270.0):
        ang = math.radians(deg)
        p = make_involute_gear_solid(Z_P, M, B_G, Z_G1, r_bore=16.0, internal=False,
                                     phase_rad=ang + math.pi / Z_P)
        p.translate(V(R_ORB * math.cos(ang), R_ORB * math.sin(ang), 0.0))
        planets.append(p)
    planets_comp = Part.makeCompound(planets)

    ring_gear = make_involute_gear_solid(Z_H, M, B_G + 2.0, Z_G1 - 1.0, r_outer=139.0,
                                         internal=True, phase_rad=0.0)
    # 12 aussere Verdrehsicherungs-Mitnehmerzaehne am Hohlrad (greifen in Nuten des Getriebegehaeuses!)
    for k in range(12):
        deg = 15.0 + k * 30.0
        key = Part.makeBox(4.0, 8.0, B_G + 2.0, V(137.5, -4.0, Z_G1 - 1.0))
        key.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        ring_gear = ring_gear.fuse(key)

    # ── 2. Planetentraeger + hohle Abtriebswelle + 6-Loch-Abtriebsflansch ───
    # Hintere Wange (z=222..234), vordere Wange (z=284..298), Abtriebswelle (z=298..360), Flansch (z=346..360)
    cheek_r = revolve_rz([(38.0, 222.0), (104.0, 222.0), (104.0, 234.0), (38.0, 234.0)])
    front_pts = [
        (17.0, 284.0), (104.0, 284.0), (104.0, 298.0),
        (46.0, 298.0), (46.0, 304.0),
        (40.0, 304.0), (40.0, 346.0),
        (62.0, 346.0), (62.0, 360.0),
        (36.0, 360.0), (36.0, 355.0),
        (17.0, 355.0),
    ]
    carrier = cheek_r.fuse(revolve_rz(front_pts))
    # 4 Stege zwischen den Wangen bei 45/135/225/315° (sauber 7 mm frei von allen 4 Planeten!)
    for deg in (45.0, 135.0, 225.0, 315.0):
        web = Part.makeBox(20.0, 18.0, 52.0, V(82.0, -9.0, 233.0))
        web.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        carrier = carrier.fuse(web)
    # 4 Planetenbolzen-Aufnahmebohrungen Ø 24 mm in beiden Wangen
    for deg in (0.0, 90.0, 180.0, 270.0):
        ang = math.radians(deg)
        carrier = carrier.cut(Part.makeCylinder(12.0, 82.0, V(R_ORB * math.cos(ang), R_ORB * math.sin(ang), 220.0), V(0, 0, 1)))
    # 6x M10 Durchgangsbohrungen im Abtriebsflansch (PCD 104 mm -> r=52 mm)
    for k in range(6):
        ang = math.radians(30.0 + k * 60.0)
        carrier = carrier.cut(Part.makeCylinder(5.4, 20.0, V(52.0 * math.cos(ang), 52.0 * math.sin(ang), 344.0), V(0, 0, 1)))

    # ── 3. Planetenbolzen, Nadellager, Abtriebslager 6016 (Ø 80x125x22) & Abtriebs-RWDR ─
    pins_bearings = []
    for deg in (0.0, 90.0, 180.0, 270.0):
        ang = math.radians(deg)
        px, py = R_ORB * math.cos(ang), R_ORB * math.sin(ang)
        pins_bearings.append(Part.makeCylinder(11.95, 76.0, V(px, py, 222.0), V(0, 0, 1)))
        # Nadellager-Kranz (14 Nadeln Ø 3.6 x 42 mm)
        for kn in range(14):
            na = math.radians(kn * 360.0 / 14.0)
            pins_bearings.append(Part.makeCylinder(1.8, 43.0, V(px + 14.0 * math.cos(na), py + 14.0 * math.sin(na), 237.5), V(0, 0, 1)))
    # Abtriebslager 6016 (R=40..62.5, z=304..326 mm)
    b_in = revolve_rz([(40.05, 304.2), (47.5, 304.2), (47.5, 325.8), (40.05, 325.8)])
    b_out = revolve_rz([(55.0, 304.2), (62.45, 304.2), (62.45, 325.8), (55.0, 325.8)])
    pins_bearings.extend([b_in, b_out])
    for kb in range(18):
        ba = math.radians(kb * 20.0)
        pins_bearings.append(Part.makeSphere(5.7, V(51.25 * math.cos(ba), 51.25 * math.sin(ba), 315.0)))

    # Abtriebs-RWDR DIN 3760 A 80x100x10 FKM (z=330..340 mm)
    out_rwdr = revolve_rz([(40.1, 330.0), (49.95, 330.0), (49.95, 340.0), (40.1, 340.0)])

    # ── 4. Integriertes AlSi10Mg-Getriebegehaeuse (Gearbox_Housing_A, z=204..304 mm) ─
    gh_pts = [
        (132.0, 204.0), (R_FLANGE_OUT, 204.0), (R_FLANGE_OUT, 218.0),
        (148.5, 222.0), (148.5, 286.0),
        (R_FLANGE_OUT, 290.0), (R_FLANGE_OUT, 304.0),
        (139.08, 304.0), (139.08, 234.8), (132.0, 234.8),
    ]
    gh = revolve_rz(gh_pts)
    # 3 umlaufende + 8 durchgehende axiale Versteifungsrippen (4 mm tief eingebettet, von Flansch zu Flansch!)
    for zr in (236.0, 254.0, 272.0):
        fin = revolve_rz([(144.5, zr - 2.5), (153.0, zr - 1.5), (153.0, zr + 1.5), (144.5, zr + 2.5)], 280.0)
        fin.rotate(V(0, 0, 0), V(0, 0, 1), 130.0)
        gh = gh.fuse(fin)
    for k in range(8):
        deg = 22.5 + k * 45.0
        if 60.0 < deg < 120.0:
            continue  # Unten frei fuer Getriebe-Oelsumpf!
        lrib = Part.makeBox(9.0, 5.0, 92.0, V(144.5, -2.5, 208.0))
        lrib.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        gh = gh.fuse(lrib)
    # Integrierte untere Getriebe-Oelabsaugtasche (z=224..286, y_bot=186 mm -> exakt fluchtend mit Motor-Suempfen!)
    gw_top = Part.makePolygon([
        V(-52.0, 128.0, 224.0), V(52.0, 128.0, 224.0), V(52.0, 128.0, 286.0), V(-52.0, 128.0, 286.0), V(-52.0, 128.0, 224.0)
    ])
    gw_bot = Part.makePolygon([
        V(-38.0, Y_SUMP_BOT, 230.0), V(38.0, Y_SUMP_BOT, 230.0), V(38.0, Y_SUMP_BOT, 280.0), V(-38.0, Y_SUMP_BOT, 280.0), V(-38.0, Y_SUMP_BOT, 230.0)
    ])
    g_sump = Part.makeLoft([gw_top, gw_bot], True, True)
    g_fl = Part.makeBox(76.0, 10.0, 52.0, V(-38.0, Y_SUMP_BOT - 2.0, 229.0))
    # Kompakter Getriebe-Saugstutzen (+14 mm Bodenfreiheit!) mit 2-Loch-Ovalflansch (x = -16 +- 22 mm)!
    g_neck = Part.makeCylinder(14.0, 14.0, V(-16.0, Y_SUMP_BOT, 255.0), V(0, 1, 0))
    g_pfl = make_oval_flange(-16.0, Y_SUMP_BOT + 7.0, 255.0, r=11.0, half_pitch=22.0, thick=7.0, axis="y")
    gh = gh.fuse(g_sump).fuse(g_fl).fuse(g_neck).fuse(g_pfl)
    # Oberer Oeleinfuell-/Pruefstopfen-Dom (DIN 908 M18x1.5 bei z=255 mm, -Y oben -> mit echter Gewindebohrung!)
    fill_boss = Part.makeCylinder(14.0, 22.0, V(-18.0, -162.0, 255.0), V(0, 1, 0))
    gh = gh.fuse(fill_boss).cut(Part.makeCylinder(8.2, 34.0, V(-18.0, -164.0, 255.0), V(0, 1, 0)))
    # Sumpf-Innenkavitaet & Saugbohrung ausschneiden
    gwi_top = Part.makePolygon([
        V(-44.0, 122.0, 230.0), V(44.0, 122.0, 230.0), V(44.0, 122.0, 280.0), V(-44.0, 122.0, 280.0), V(-44.0, 122.0, 230.0)
    ])
    gwi_bot = Part.makePolygon([
        V(-30.0, Y_SUMP_BOT - 8.0, 236.0), V(30.0, Y_SUMP_BOT - 8.0, 236.0), V(30.0, Y_SUMP_BOT - 8.0, 274.0), V(-30.0, Y_SUMP_BOT - 8.0, 274.0), V(-30.0, Y_SUMP_BOT - 8.0, 236.0)
    ])
    gh = gh.cut(Part.makeLoft([gwi_top, gwi_bot], True, True))
    gh = gh.cut(Part.makeCylinder(9.0, 46.0, V(-16.0, Y_SUMP_BOT - 16.0, 255.0), V(0, 1, 0)))
    # Hohlrad-Sitz & 12 Mitnehmernuten sauber freischneiden (0.1 mm Spiel -> 0 Kollision!)
    gh = gh.cut(Part.makeCylinder(139.08, 72.0, V(0, 0, 234.8), V(0, 0, 1)))
    gh = gh.cut(Part.makeCylinder(132.0, 34.0, V(0, 0, 203.0), V(0, 0, 1)))
    for k in range(12):
        deg = 15.0 + k * 30.0
        knut = Part.makeBox(4.5, 8.4, 72.0, V(137.5, -4.2, 234.8))
        knut.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        gh = gh.cut(knut)
    # 12x M8 Flansch-Augen hinten (Durchgang) & vorne (Sacklochgewinde) auf SHIELD_BOLT_DEGS!
    for deg in SHIELD_BOLT_DEGS:
        ang = math.radians(deg)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        b_r = Part.makeCylinder(12.5, 14.0, V(bx, by, 204.0), V(0, 0, 1))
        h_r = Part.makeCylinder(4.5, 20.0, V(bx, by, 202.0), V(0, 0, 1))
        b_f = Part.makeCylinder(12.5, 14.0, V(bx, by, 290.0), V(0, 0, 1))
        h_f = Part.makeCylinder(3.4, 18.0, V(bx, by, 288.0), V(0, 0, 1))
        gh = gh.fuse(b_r).fuse(b_f).cut(h_r).cut(h_f)

    # ── 5. Integrierter Getriebe-Frontdeckel (Gearbox_Cover_A, z=304..340 mm) ─
    cov_pts = [
        (46.0, 304.0), (R_BEAR_OUT + 15.0, 304.0),  # 62.5 mm Lagersitz 6016
        (62.5, 326.0), (50.0, 326.0),
        (50.0, 340.0), (76.0, 340.0),
        (82.0, 332.0), (144.0, 320.0),
        (R_FLANGE_OUT, 318.0), (R_FLANGE_OUT, 304.0),
        (138.95, 304.0), (138.95, 283.4), (130.0, 283.4),  # Axialer Hohlrad-Haltebund!
        (130.0, 298.0), (108.0, 301.0), (46.0, 301.0),
    ]
    gcov = revolve_rz(cov_pts)
    # 8 durchgehende, konisch angepasste Radialrippen von Lagernabe (r=72) bis Aussenflansch (r=154)!
    rib_prof_g = Part.makePolygon([
        V(72.0, -3.0, 338.0),
        V(154.0, -3.0, 323.0),
        V(154.0, -3.0, 308.0),
        V(72.0, -3.0, 316.0),
        V(72.0, -3.0, 338.0),
    ])
    rib_base_g = Part.Face(rib_prof_g).extrude(V(0, 6.0, 0))
    for k in range(8):
        deg = 22.5 + k * 45.0
        rib = rib_base_g.copy()
        rib.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        gcov = gcov.fuse(rib)
    for deg in SHIELD_BOLT_DEGS:
        ang = math.radians(deg)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        boss = Part.makeCylinder(12.5, 14.0, V(bx, by, 304.0), V(0, 0, 1))
        hole = Part.makeCylinder(4.5, 20.0, V(bx, by, 302.0), V(0, 0, 1))
        gcov = gcov.fuse(boss).cut(hole)

    # ── 6. Interner Getriebe-Oelspritzring + 4 Eingriffsduesen (z=227 mm) + Cu-Dichtring fuer M18-Stopfen ─
    g_ring = revolve_rz([(115.0, 224.0), (121.0, 224.0), (121.0, 230.0), (115.0, 230.0)])
    cu_washer = Part.makeCylinder(12.0, 1.8, V(-18.0, -163.8, 255.0), V(0, 1, 0)).cut(
        Part.makeCylinder(8.5, 3.0, V(-18.0, -164.5, 255.0), V(0, 1, 0))
    )
    jets = [g_ring, cu_washer]
    for deg in (45.0, 135.0, 225.0, 315.0):
        ang = math.radians(deg)
        dv = V(-0.65 * math.cos(ang), -0.65 * math.sin(ang), 0.76)
        jets.append(Part.makeCylinder(2.2, 10.0, V(115.0 * math.cos(ang), 115.0 * math.sin(ang), 227.0), dv))

    # ── 7. Alle Getriebe-Schrauben (12x M8x55 hinten, 12x M8x32 vorne, 6x M10 Flansch, 2x M6 Sumpf, DIN 908 M18-Stopfen) ─
    g_bolts = []
    for deg in SHIELD_BOLT_DEGS:
        ang = math.radians(deg)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        g_bolts.append(make_bolt_m8(bx, by, 218.0, length=55.0, dir_z=1.0))
        g_bolts.append(make_bolt_m8(bx, by, 318.0, length=32.0, dir_z=1.0))
    for k in range(6):
        ang = math.radians(30.0 + k * 60.0)
        g_bolts.append(make_bolt(52.0 * math.cos(ang), 52.0 * math.sin(ang), 360.0, d_nom=10.0, length=14.0, axis=(0, 0, 1)))
    for sx in (-38.0, 6.0):
        g_bolts.append(make_bolt(sx, Y_SUMP_BOT + 20.0, 255.0, d_nom=6.0, length=13.0, axis=(0, 1, 0)))
    # DIN 908 M18x1.5 Oeleinfuell-Verschlussschraube oben am Getriebe (z=255, y=-162)
    plug_sh = Part.makeCylinder(8.1, 14.0, V(-18.0, -163.8, 255.0), V(0, 1, 0))
    plug_fl = Part.makeCylinder(12.2, 3.0, V(-18.0, -166.8, 255.0), V(0, 1, 0))
    plug_hx = Part.Face(Part.makePolygon([
        V(-18.0 + 9.5 * math.cos(a), -166.8, 255.0 + 9.5 * math.sin(a))
        for a in [k * math.pi / 3.0 for k in range(7)]
    ])).extrude(V(0, -7.0, 0))
    g_bolts.append(plug_sh.fuse(plug_fl).fuse(plug_hx))

    return (
        gh.removeSplitter(), gcov.removeSplitter(), sun, planets_comp, ring_gear, carrier.removeSplitter(),
        Part.makeCompound(pins_bearings), out_rwdr,
        Part.makeCompound(jets), Part.makeCompound(g_bolts),
    )


def build_b_oilfeed_cover():
    """
    Verschraubter B-seitiger Druckoel-Einspeisedeckel (AlSi10Mg) auf Housing_EndShield_B (z = -246 mm):
    - Schliesst die statische Druckoel-Vorkammer vor der offenen Hohlwelle (z=-226..-246 mm) dicht ab
    - Zentrischer DN-14-Oelzulaufstutzen (z=-272..-256 mm) + 4x M6 Durchgangsbohrungen (r=35 mm)!
    """
    pts = [
        (7.0, -272.0), (11.0, -272.0), (11.0, -267.0), (13.0, -267.0),
        (13.0, -264.0), (11.0, -264.0), (11.0, -256.0),
        (42.0, -256.0), (42.0, -246.0),
        (20.85, -246.0), (20.85, -242.0), (14.0, -242.0), (7.0, -249.0),
    ]
    cov = revolve_rz(pts)
    for k in range(4):
        ang = math.radians(45.0 + k * 90.0)
        cov = cov.cut(Part.makeCylinder(3.3, 14.0, V(35.0 * math.cos(ang), 35.0 * math.sin(ang), -258.0), V(0, 0, 1)))
    return cov.removeSplitter()


def build_bolts_hv_and_vent_baffles():
    """12x M8x32 B-Schild, 4x M6 B-Oeldeckel, 4x M6 A-/B-Sumpf-Ovalflansche, 2x M6 Pumpenabgang, 3x HV-Bolzen, Entlueftungs-Prallbleche."""
    bolts = []
    for deg in SHIELD_BOLT_DEGS:
        ang = math.radians(deg)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        bolts.append(make_bolt_m8(bx, by, Z_CHAMBER_B - 16.0, length=32.0, dir_z=-1.0))

    # 4x M6x18 Schrauben fuer den B-seitigen Druckoel-Einspeisedeckel (z = -256 mm, r = 35 mm, buendig!)
    for k in range(4):
        ang = math.radians(45.0 + k * 90.0)
        bolts.append(make_bolt(35.0 * math.cos(ang), 35.0 * math.sin(ang), -256.0, d_nom=6.0, length=18.0, axis=(0, 0, -1)))

    # 4x M6x13 Flanschschrauben an den kompakten A- & B-Oval-Oelabsaugstutzen (x = -38 / +6, y = 206 -> 193 buendig!)
    for zc in (0.5 * (Z_SUMP_A_1 + Z_SUMP_A_2), 0.5 * (Z_SUMP_B_1 + Z_SUMP_B_2)):
        for sx in (-38.0, 6.0):
            bolts.append(make_bolt(sx, Y_SUMP_BOT + 20.0, zc, d_nom=6.0, length=13.0, axis=(0, 1, 0)))
    # 2x M6x14 Flanschschrauben am zentralen Pumpenabgang-Gegenflansch (-X, y = 218 mm, z = +-20 mm)
    for dz_p in (-20.0, 20.0):
        bolts.append(make_bolt(-68.0, Y_SUMP_BOT + 32.0, dz_p, d_nom=6.0, length=13.0, axis=(-1, 0, 0)))

    hv_ins = []
    hv_cu = []
    for hx in (-30.0, 0.0, 30.0):
        ins = Part.makeCylinder(8.0, 34.0, V(hx, -184.0, -148.0), V(0, 1, 0))
        # Kupferbolzen reichen jetzt exakt bis in die LE-Klemmaugen + M6-Mutter (y = -210 mm)!
        cu = Part.makeCylinder(4.5, 92.0, V(hx, -212.0, -148.0), V(0, 1, 0))
        hv_ins.append(ins.cut(cu))
        hv_cu.append(cu)
    bus_ring_cu = revolve_rz([(105.0, -162.5), (115.5, -162.5), (115.5, -158.0), (105.0, -158.0)])
    bus_bridge = Part.makeBox(72.0, 8.0, 18.0, V(-36.0, -120.0, -161.0))
    bus_ring_ins = revolve_rz([(103.5, -164.0), (117.0, -164.0), (117.0, -157.6), (103.5, -157.6)]).cut(bus_ring_cu)
    hv_cu.append(bus_ring_cu.fuse(bus_bridge))
    hv_ins.append(bus_ring_ins)

    vent_baffles = []
    for zv in (154.0, -178.0):
        vb = Part.makeCylinder(8.2, 2.2, V(-18.0, -176.0, zv), V(0, 1, 0)).cut(
            Part.makeCylinder(4.4, 4.0, V(-18.0, -177.0, zv), V(0, 1, 0))
        )
        vb2 = Part.makeCylinder(8.2, 2.2, V(-18.0, -162.0, zv), V(0, 1, 0)).cut(
            Part.makeCylinder(4.4, 4.0, V(-18.0, -163.0, zv), V(0, 1, 0))
        )
        vent_baffles.append(vb.fuse(vb2))

    return (
        Part.makeCompound(bolts),
        Part.makeCompound(hv_ins),
        Part.makeCompound(hv_cu),
        Part.makeCompound(vent_baffles),
    )


def main():
    print("[CAD] Baue vollstaendiges E-Motor-Gehaeuse + gestanzte Blechpaket-Kanaele (OHNE Roehrchen)...")
    mdoc = FreeCAD.openDocument(MOTOR_FCSTD)
    motor_shapes = {}
    for o in mdoc.Objects:
        if hasattr(o, "Shape") and not o.Shape.isNull() and o.Name in (
            "Stator", "Rotor", "Magnets_N", "Magnets_S", "Coils_A", "Coils_B", "Coils_C", "Shaft"
        ):
            motor_shapes[o.Name] = o.Shape.copy()
    FreeCAD.closeDocument(mdoc.Name)

    doc = FreeCAD.newDocument("Motor_Mit_Gehaeuse")

    parts = {}
    parts["Housing_InnerSleeve"] = build_inner_stator_sleeve()
    parts["Jacket_ORings"] = build_jacket_orings()
    parts["Housing_OuterBody"] = build_outer_housing_body()
    parts["Housing_EndShield_A"] = build_endshield_A()
    parts["Housing_EndShield_B"] = build_endshield_B()
    parts["B_OilFeed_Cover"] = build_b_oilfeed_cover()
    baffles, strainers, manifold = build_sump_internals()
    parts["Sump_Baffles_AB"] = baffles
    parts["Sump_Strainers_AB"] = strainers
    parts["Sump_SuctionManifold"] = manifold
    srings, nozzles = build_spray_rings_and_nozzles()
    parts["SprayRings_AB"] = srings
    parts["SprayNozzles_AB"] = nozzles
    r_col, s_col = build_labyrinth_collars()
    parts["Labyrinth_Rotor_AB"] = r_col
    parts["Labyrinth_Stator_AB"] = s_col
    races, balls, rwdrs = build_hybrid_bearings_and_rwdr()
    parts["Bearings_6012_Races"] = races
    parts["Bearings_6012_Balls"] = balls
    parts["Seals_RWDR_AB"] = rwdrs
    bolts, hv_ins, hv_cu, vent_baf = build_bolts_hv_and_vent_baffles()
    shaft_st, air_tube, tube_or, airhub, stamped_rotor, oil_cavs = build_stepped_shaft_airtube_and_stamped_rotor(motor_shapes["Rotor"])
    parts["Shaft_Stepped_12"] = shaft_st
    parts["Air_Tube_5"] = air_tube
    parts["AirTube_ORings"] = tube_or
    parts["Rotor_AirHub_6x2mm"] = airhub
    parts["Rotor_Stamped_Channels"] = stamped_rotor
    parts["Vent_Baffles_AB"] = vent_baf
    parts["Flange_Bolts_M8"] = bolts
    parts["HV_Insulators_B"] = hv_ins
    parts["HV_Busbars_B"] = hv_cu
    le_h, le_br, le_sic, le_hvdc, le_ac, le_pcb, le_st, le_cov, le_gask, le_blt = build_inverter_le_with_cooling()
    parts["LE_CoolerHousing"] = le_h
    parts["LE_CoolantBridge"] = le_br
    parts["LE_SiC_DCLink"] = le_sic
    parts["LE_HV_DC_Connector"] = le_hvdc
    parts["LE_AC_Busbars"] = le_ac
    parts["LE_PCBs_Stack"] = le_pcb
    parts["LE_Standoffs_Nuts"] = le_st
    parts["LE_TopCover"] = le_cov
    parts["LE_CoverGasket"] = le_gask
    parts["LE_Bolts_All"] = le_blt
    g_h, g_cov, g_sun, g_pl, g_rg, g_car, g_pb, g_rwdr, g_jet, g_blt = build_integrated_planetary_gearbox()
    parts["Gearbox_Housing_A"] = g_h
    parts["Gearbox_Cover_A"] = g_cov
    parts["Gearbox_Sun"] = g_sun
    parts["Gearbox_Planets"] = g_pl
    parts["Gearbox_RingGear"] = g_rg
    parts["Gearbox_Carrier"] = g_car
    parts["Gearbox_Pins_Bearings"] = g_pb
    parts["Gearbox_OutputSeal"] = g_rwdr
    parts["Gearbox_OilJet"] = g_jet
    parts["Gearbox_Bolts_All"] = g_blt

    for name, shp in parts.items():
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shp
        vol_cm3 = shp.Volume / 1000.0
        bb = shp.BoundBox
        print(f"  [OK] {name:24s} V={vol_cm3:8.1f} cm3  "
              f"X=[{bb.XMin:6.1f},{bb.XMax:6.1f}] Y=[{bb.YMin:6.1f},{bb.YMax:6.1f}] Z=[{bb.ZMin:6.1f},{bb.ZMax:6.1f}]")

    # ── B-Rep-Kollisionspruefung gegen Original-Motor & Stanzkanaele ─────────
    print("\n[COLLISION] Pruefe B-Rep-Kollisionen (Grenzwert < 1.0 mm3)...")
    extra_shapes = {"Oil_Stamped_Cavities": oil_cavs}
    check_pairs = [
        ("Housing_OuterBody", "Stator"),
        ("Housing_OuterBody", "Coils_A"),
        ("Housing_OuterBody", "Coils_B"),
        ("Housing_OuterBody", "Coils_C"),
        ("Housing_InnerSleeve", "Coils_A"),
        ("Housing_EndShield_A", "Coils_A"),
        ("Housing_EndShield_B", "Coils_B"),
        ("Sump_Baffles_AB", "Coils_A"),
        ("Sump_Baffles_AB", "Coils_B"),
        ("SprayRings_AB", "Coils_A"),
        ("SprayRings_AB", "Coils_B"),
        ("Labyrinth_Stator_AB", "Rotor_Stamped_Channels"),
        ("Labyrinth_Rotor_AB", "Stator"),
        ("Housing_OuterBody", "Housing_EndShield_A"),
        ("Housing_OuterBody", "Housing_EndShield_B"),
        ("Housing_InnerSleeve", "Housing_OuterBody"),
        ("Shaft_Stepped_12", "Air_Tube_5"),
        ("Oil_Stamped_Cavities", "Magnets_N"),
        ("Oil_Stamped_Cavities", "Magnets_S"),
        ("Rotor_Stamped_Channels", "Rotor_AirHub_6x2mm"),
        ("LE_CoolerHousing", "Housing_OuterBody"),
        ("LE_CoolerHousing", "Housing_EndShield_A"),
        ("LE_CoolerHousing", "Housing_EndShield_B"),
        ("LE_TopCover", "LE_CoolerHousing"),
        ("LE_SiC_DCLink", "LE_CoolerHousing"),
        ("LE_SiC_DCLink", "LE_PCBs_Stack"),
        ("LE_HV_DC_Connector", "Housing_OuterBody"),
        ("LE_PCBs_Stack", "LE_CoolerHousing"),
        ("LE_PCBs_Stack", "LE_TopCover"),
        ("Gearbox_Sun", "Gearbox_Planets"),
        ("Gearbox_Planets", "Gearbox_RingGear"),
        ("Gearbox_Carrier", "Gearbox_Planets"),
        ("Gearbox_Carrier", "Gearbox_Sun"),
        ("Gearbox_Carrier", "Gearbox_RingGear"),
        ("Gearbox_Housing_A", "Housing_EndShield_A"),
        ("Gearbox_Cover_A", "Gearbox_Housing_A"),
        ("Gearbox_Cover_A", "Gearbox_Carrier"),
        ("Gearbox_Carrier", "Air_Tube_5"),
        ("Gearbox_Housing_A", "Gearbox_RingGear"),
        ("B_OilFeed_Cover", "Housing_EndShield_B"),
        ("B_OilFeed_Cover", "Shaft_Stepped_12"),
    ]
    collisions = []
    for a_name, b_name in check_pairs:
        sa = parts[a_name] if a_name in parts else extra_shapes[a_name]
        sb = parts[b_name] if b_name in parts else motor_shapes[b_name]
        if not sa.BoundBox.intersect(sb.BoundBox):
            vol = 0.0
        else:
            try:
                vol = sa.common(sb).Volume
            except Exception as exc:
                vol = -1.0
                print(f"  [WARN] {a_name} x {b_name}: {exc}")
        status = "OK" if 0.0 <= vol < 1.0 else "KOLLISION"
        print(f"  [{status:9s}] {a_name:24s} x {b_name:24s} -> {vol:8.3f} mm3")
        if vol >= 1.0 or vol < 0:
            collisions.append((a_name, b_name, vol))

    # ── Export: FCStd + STEP + Einzel-STLs ──────────────────────────────────
    doc.recompute()
    fcstd_path = os.path.join(OUT_DIR, "motor_gehaeuse.FCStd")
    doc.saveAs(fcstd_path)

    step_path = os.path.join(OUT_DIR, "motor_gehaeuse.step")
    Part.export(list(doc.Objects), step_path)
    print(f"\n[EXPORT] FCStd -> {fcstd_path}")
    print(f"[EXPORT] STEP  -> {step_path}")

    for name, shp in parts.items():
        lin = 0.04 if any(w in name for w in ("Gearbox_Sun", "Gearbox_Planet", "Gearbox_Ring")) else (
            0.05 if any(w in name for w in ("Bolt", "Nozzle", "Ball", "Labyrinth", "Air_Tube", "AirHub", "Stepped", "Stamped")) else 0.08
        )
        ang = 0.14
        mesh = MeshPart.meshFromShape(Shape=shp, LinearDeflection=lin, AngularDeflection=ang, Relative=False)
        out_stl = os.path.join(STL_DIR, f"{name}.stl")
        mesh.write(out_stl)
        print(f"  [STL] {name:24s} facets={mesh.CountFacets:7d}")

    dens = {
        "Housing_InnerSleeve": 2.67, "Housing_OuterBody": 2.67,
        "Housing_EndShield_A": 2.67, "Housing_EndShield_B": 2.67, "B_OilFeed_Cover": 2.67,
        "Sump_SuctionManifold": 2.67, "SprayRings_AB": 2.67, "Labyrinth_Stator_AB": 2.67,
        "Sump_Baffles_AB": 7.90, "Sump_Strainers_AB": 7.90, "Labyrinth_Rotor_AB": 7.85,
        "Vent_Baffles_AB": 7.90, "Rotor_AirHub_6x2mm": 7.85, "Shaft_Stepped_12": 7.85,
        "Air_Tube_5": 7.90, "Rotor_Stamped_Channels": 7.65,
        "Bearings_6012_Races": 7.85, "Flange_Bolts_M8": 7.85,
        "Bearings_6012_Balls": 3.20, "SprayNozzles_AB": 8.50,
        "Jacket_ORings": 1.30, "AirTube_ORings": 1.85, "Seals_RWDR_AB": 1.85,
        "HV_Insulators_B": 2.20, "HV_Busbars_B": 8.96,
        "LE_CoolerHousing": 2.67, "LE_CoolantBridge": 2.67, "LE_TopCover": 2.67,
        "LE_SiC_DCLink": 2.10, "LE_HV_DC_Connector": 1.60, "LE_AC_Busbars": 8.96,
        "LE_PCBs_Stack": 1.95, "LE_Standoffs_Nuts": 8.50, "LE_CoverGasket": 1.50, "LE_Bolts_All": 7.85,
        "Gearbox_Housing_A": 2.67, "Gearbox_Cover_A": 2.67,
        "Gearbox_Sun": 7.85, "Gearbox_Planets": 7.85, "Gearbox_RingGear": 7.85,
        "Gearbox_Carrier": 7.85, "Gearbox_Pins_Bearings": 7.85, "Gearbox_OutputSeal": 1.85,
        "Gearbox_OilJet": 8.50, "Gearbox_Bolts_All": 7.85,
    }
    mass_kg = {}
    for k, shp in parts.items():
        mass_kg[k] = round((shp.Volume / 1000.0) * dens.get(k, 2.67) / 1000.0, 3)
    summary = {
        "total_housing_assembly_kg": round(sum(mass_kg.values()), 2),
        "parts_kg": mass_kg,
        "collisions": collisions,
        "a_sump_z_mm": [Z_SUMP_A_1, Z_SUMP_A_2],
        "b_sump_z_mm": [Z_SUMP_B_1, Z_SUMP_B_2],
        "sump_bottom_y_mm": Y_SUMP_BOT,
        "stator_cooling_jacket_channels": 6,
    }
    with open(os.path.join(OUT_DIR, "gehaeuse_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(f"\n[MASSE] Gehaeuse-Baugruppe gesamt: {summary['total_housing_assembly_kg']:.2f} kg | Kollisionen: {len(collisions)}")
    FreeCAD.closeDocument(doc.Name)


main()
