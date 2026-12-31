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


def make_bolt_m8(x, y, z_head, length=32.0, dir_z=1.0):
    """ISO 4762 M8 Zylinderschraube mit Innensechskant."""
    # Kopf: d=13 mm, h=8 mm; Schaft: d=8 mm
    if dir_z > 0:
        head = Part.makeCylinder(6.5, 8.0, V(x, y, z_head), V(0, 0, 1))
        hex_p = Part.makePolygon([
            V(x + 3.4 * math.cos(a), y + 3.4 * math.sin(a), z_head + 3.5)
            for a in [k * math.pi / 3.0 for k in range(7)]
        ])
        hex_c = Part.Face(hex_p).extrude(V(0, 0, 5.0))
        shaft = Part.makeCylinder(4.0, length, V(x, y, z_head - length), V(0, 0, 1))
    else:
        head = Part.makeCylinder(6.5, 8.0, V(x, y, z_head - 8.0), V(0, 0, 1))
        hex_p = Part.makePolygon([
            V(x + 3.4 * math.cos(a), y + 3.4 * math.sin(a), z_head - 8.5)
            for a in [k * math.pi / 3.0 for k in range(7)]
        ])
        hex_c = Part.Face(hex_p).extrude(V(0, 0, 5.0))
        shaft = Part.makeCylinder(4.0, length, V(x, y, z_head), V(0, 0, 1))
    return head.cut(hex_c).fuse(shaft)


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
    # Winkel bei 15°, 45°, 75°, ... (damit KEINE Schraube direkt auf der Schnittebene X=0 liegt!)
    boss_angles = [math.radians(15.0 + k * 30.0) for k in range(12)]
    for ang in boss_angles:
        bx = R_PCD_SHIELD * math.cos(ang)
        by = R_PCD_SHIELD * math.sin(ang)
        # A-Boss
        ba = Part.makeCylinder(12.5, 22.0, V(bx, by, Z_CHAMBER_A - 22.0), V(0, 0, 1))
        # B-Boss
        bb = Part.makeCylinder(12.5, 22.0, V(bx, by, Z_CHAMBER_B), V(0, 0, 1))
        body = body.fuse(ba).fuse(bb)

    # 3. Verjüngte, geschwungene Guss-Laengsrippen (8 Stueck, seitlich/oben, NICHT im Sumpf!)
    for deg in (18.0, 42.0, 138.0, 162.0, 198.0, 222.0, 318.0, 342.0):
        rib = Part.makeBox(14.0, 6.0, 326.0, V(R_OUTER_BODY - 3.0, -3.0, -166.0))
        rib.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        body = body.fuse(rib)

    # 5 flache, trapezfoermige Umfangs-Versteifungsrippen im Mittelteil (oben & seitlich, nicht unten)
    for zf in (-80.0, -40.0, 0.0, 40.0, 80.0):
        fin_pts = [
            (R_OUTER_BODY - 1.0, zf - 4.5),
            (R_OUTER_BODY + 7.5, zf - 2.2),
            (R_OUTER_BODY + 7.5, zf + 2.2),
            (R_OUTER_BODY - 1.0, zf + 4.5),
        ]
        # Nur Bogen von 130° bis 410° (laesst 50°..130° = UNTEN sauber frei fuer Oelsumpf!)
        fin = revolve_rz(fin_pts, 280.0)
        fin.rotate(V(0, 0, 0), V(0, 0, 1), 130.0)
        body = body.fuse(fin)

    # 4. Oberer Inverter-Montageflansch (-Y = OBEN) mit 4 Anschraubdomen + HV-Phasendom (B-Seite)
    # Flache Auflageflaeche bei y = -168 mm (z = -162 .. +118 mm) -> laesst VORNE (+154) & HINTEN (-178) frei fuer A- & B-Entlueftung!
    inv_pad = Part.makeBox(184.0, 22.0, 280.0, V(-92.0, -168.0, -162.0))
    inv_pocket = Part.makeBox(136.0, 14.0, 178.0, V(-68.0, -170.0, -110.0))
    inv_pad = inv_pad.cut(inv_pocket)
    body = body.fuse(inv_pad)

    # 4 gefraeste Inverter-Anschraubdome (M8) an den Ecken (z = -150 & +104)
    for sx in (-80.0, 80.0):
        for sz in (-150.0, 104.0):
            dome = Part.makeCylinder(11.0, 16.0, V(sx, -172.0, sz), V(0, 1, 0))
            hole = Part.makeCylinder(4.2, 18.0, V(sx, -173.0, sz), V(0, 1, 0))
            body = body.fuse(dome).cut(hole)

    # HV-Phasendurchfuehrungs-Dom (B-Seite oben, z = -152 mm, kompakt vor der B-Entlueftung!)
    hv_dom = Part.makeBox(104.0, 30.0, 28.0, V(-52.0, -174.0, -166.0))
    body = body.fuse(hv_dom)

    # 5. 4 Automotive-Subframe-Aufhaengekonsolen (seitlich links/rechts bei X = +-184, Y = +44)
    for sx in (-1.0, 1.0):
        for sz in (-92.0, 92.0):
            arm = Part.makeBox(44.0, 36.0, 32.0,
                               V(sx * 144.0 if sx > 0 else -188.0, 26.0, sz - 16.0))
            eye = Part.makeCylinder(18.0, 34.0, V(sx * 184.0, 44.0, sz - 17.0), V(0, 0, 1))
            eye_bore = Part.makeCylinder(9.0, 40.0, V(sx * 184.0, 44.0, sz - 20.0), V(0, 0, 1))
            body = body.fuse(arm).fuse(eye).cut(eye_bore)

    # 6. Kuehlwasser-Zulauf & -Ablaufstutzen (DN 20, seitlich bei X = -182 mm, Y = -42 mm)
    for sz in (-80.0, 80.0):
        st = Part.makeCylinder(15.0, 42.0, V(-182.0, -42.0, sz), V(1, 0, 0))
        fl = Part.makeCylinder(20.0, 7.0, V(-182.0, -42.0, sz), V(1, 0, 0))
        bore = Part.makeCylinder(10.0, 52.0, V(-185.0, -42.0, sz), V(1, 0, 0))
        body = body.fuse(st).fuse(fl).cut(bore)

    # 7. Oberer Oel-Druckzulauf & ZWEI GETRENNTE ENTLUEFTUNGS-/ZYKLON-DOME (A- UND B-Seite, frei vom Inverterpad!)
    oil_in_a = Part.makeCylinder(10.0, 28.0, V(-72.0, -174.0, 160.0), V(0, 1, 0))
    oil_in_b = Part.makeCylinder(10.0, 28.0, V(-72.0, -174.0, -174.0), V(0, 1, 0))
    # A-Zyklon-Entlueftungsdom (z = +154 mm, x = -18 mm -> direkt ueber A-Kammer!)
    cyc_a = Part.makeCylinder(15.5, 44.0, V(-18.0, -198.0, 154.0), V(0, 1, 0))
    cyc_a_fl = Part.makeCylinder(22.0, 6.5, V(-18.0, -198.0, 154.0), V(0, 1, 0))
    # B-Zyklon-Entlueftungsdom (z = -176 mm, x = -18 mm -> direkt ueber B-Kammer, hinter HV-Dom & frei vom Inverterpad!)
    cyc_b = Part.makeCylinder(15.5, 44.0, V(-18.0, -198.0, -176.0), V(0, 1, 0))
    cyc_b_fl = Part.makeCylinder(22.0, 6.5, V(-18.0, -198.0, -176.0), V(0, 1, 0))
    body = body.fuse(oil_in_a).fuse(oil_in_b).fuse(cyc_a).fuse(cyc_a_fl).fuse(cyc_b).fuse(cyc_b_fl)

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
        # Integrierter Absaugstutzen-Hals nach unten (y = 196 .. 220 mm)
        port_neck = Part.makeCylinder(14.5, 24.0, V(-16.0, Y_SUMP_BOT, zc), V(0, 1, 0))
        port_fl = Part.makeCylinder(22.0, 7.0, V(-16.0, Y_SUMP_BOT + 17.0, zc), V(0, 1, 0))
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

    # c) Oel-Zulaufbohrungen oben (Ø 10 mm) & BEIDE Entlueftungs-Innenbohrungen (A- & B-Seite, Ø 19 mm!)
    for z_oil in (160.0, -174.0):
        ob = Part.makeCylinder(5.0, 56.0, V(-72.0, -178.0, z_oil), V(0, 1, 0))
        body = body.cut(ob)
    cyc_a_bore = Part.makeCylinder(9.5, 68.0, V(-18.0, -200.0, 154.0), V(0, 1, 0))
    cyc_b_bore = Part.makeCylinder(9.5, 68.0, V(-18.0, -200.0, -176.0), V(0, 1, 0))
    body = body.cut(cyc_a_bore).cut(cyc_b_bore)

    # d) 3 HV-Phasendurchfuehrungen (U, V, W) oben B-Seite (z = -152 mm, kompakt vor B-Entlueftung!)
    for hx in (-30.0, 0.0, 30.0):
        hb = Part.makeCylinder(9.5, 58.0, V(hx, -180.0, -152.0), V(0, 1, 0))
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

    return body


def build_endshield_A():
    """
    A-Lagerschild mit integriertem Getriebe-Anschlussflansch (AlSi10Mg), angepasst an
    Z_CHAMBER_A = 182.0 mm (fuer lange 34.4-mm-A-U-Kronen + Spritzring).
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
        (98.0, 196.0 + dz),
        (98.0, 203.0 + dz),
        (114.0, 203.0 + dz),
        (114.0, 193.0 + dz),
        (150.0, 184.0 + dz),
        (R_FLANGE_OUT, 180.0 + dz),
        (R_FLANGE_OUT, Z_CHAMBER_A),
        (R_CHAMBER_IN - 0.15, Z_CHAMBER_A),
        (R_CHAMBER_IN - 0.15, Z_CHAMBER_A - 6.0),
        (124.0, Z_CHAMBER_A - 6.0),
        (122.0, Z_CHAMBER_A + 4.0),
        (60.0, 169.0 + dz),
        (56.0, 160.0 + dz),
    ]
    shield = revolve_rz(pts)

    for k in range(8):
        deg = 22.5 + k * 45.0
        rib = Part.makeBox(46.0, 6.0, 16.0, V(108.0, -3.0, 174.0 + dz))
        rib.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        shield = shield.fuse(rib)

    for k in range(12):
        ang = math.radians(15.0 + k * 30.0)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        boss = Part.makeCylinder(12.5, 16.0, V(bx, by, Z_CHAMBER_A), V(0, 0, 1))
        hole = Part.makeCylinder(4.5, 24.0, V(bx, by, Z_CHAMBER_A - 2.0), V(0, 0, 1))
        shield = shield.fuse(boss).cut(hole)

    for k in range(12):
        ang = math.radians(15.0 + k * 30.0)
        gx, gy = 106.0 * math.cos(ang), 106.0 * math.sin(ang)
        gh = Part.makeCylinder(4.2, 18.0, V(gx, gy, 186.0 + dz), V(0, 0, 1))
        shield = shield.cut(gh)

    return shield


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

    for k in range(8):
        deg = 22.5 + k * 45.0
        rib = Part.makeBox(82.0, 6.0, 14.0, V(62.0, -3.0, -191.0 + dz))
        rib.rotate(V(0, 0, 0), V(0, 0, 1), deg)
        shield = shield.fuse(rib)

    for k in range(12):
        ang = math.radians(15.0 + k * 30.0)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        boss = Part.makeCylinder(12.5, 16.0, V(bx, by, Z_CHAMBER_B - 16.0), V(0, 0, 1))
        hole = Part.makeCylinder(4.5, 24.0, V(bx, by, Z_CHAMBER_B - 20.0), V(0, 0, 1))
        shield = shield.fuse(boss).cut(hole)

    for k in range(4):
        ang = math.radians(45.0 + k * 90.0)
        fx, fy = 35.0 * math.cos(ang), 35.0 * math.sin(ang)
        fh = Part.makeCylinder(3.2, 14.0, V(fx, fy, -226.0 + dz), V(0, 0, 1))
        shield = shield.cut(fh)

    return shield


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

        # 3. Angeschraubter Saug-Kniebogen unter jedem Absaugstutzen (kompakt y = 210..236 mm)
        cf = Part.makeCylinder(22.0, 7.0, V(-16.0, Y_SUMP_BOT + 24.0, zc), V(0, 1, 0))
        cf_b = Part.makeCylinder(9.5, 10.0, V(-16.0, Y_SUMP_BOT + 23.0, zc), V(0, 1, 0))
        drop = Part.makeCylinder(12.5, 18.0, V(-16.0, Y_SUMP_BOT + 31.0, zc), V(0, 1, 0))
        knee = Part.makeSphere(13.5, V(-16.0, Y_SUMP_BOT + 46.0, zc))
        drop_b = Part.makeCylinder(9.5, 24.0, V(-16.0, Y_SUMP_BOT + 29.0, zc), V(0, 1, 0))
        suction_pipes.append(cf.fuse(drop).fuse(knee).cut(cf_b).cut(drop_b))

    # Horizontale Saug-Sammelgalerie mit zylindrischem Druckausgleichs-/Rueckschlag-Verteiler (KEIN Quader!)
    zc_a = 0.5 * (Z_SUMP_A_1 + Z_SUMP_A_2)
    zc_b = 0.5 * (Z_SUMP_B_1 + Z_SUMP_B_2)
    y_pipe = Y_SUMP_BOT + 46.0
    pipe_ext = Part.makeCylinder(13.0, zc_a - zc_b, V(-16.0, y_pipe, zc_b), V(0, 0, 1))
    pipe_in = Part.makeCylinder(10.0, zc_a - zc_b + 8.0, V(-16.0, y_pipe, zc_b - 4.0), V(0, 0, 1))
    # Zylindrischer Verteiler-/Ventilkoerper in der Mitte (z = -24..+24) mit Flansch & Pumpenstutzen (-X)
    t_cyl = Part.makeCylinder(19.0, 46.0, V(-16.0, y_pipe, -23.0), V(0, 0, 1))
    t_cap1 = Part.makeCone(19.0, 13.0, 7.0, V(-16.0, y_pipe, 23.0), V(0, 0, 1))
    t_cap2 = Part.makeCone(19.0, 13.0, 7.0, V(-16.0, y_pipe, -23.0), V(0, 0, -1))
    t_out = Part.makeCylinder(14.5, 30.0, V(-62.0, y_pipe, 0.0), V(1, 0, 0))
    t_fl = Part.makeCylinder(21.5, 7.0, V(-62.0, y_pipe, 0.0), V(1, 0, 0))
    t_out_b = Part.makeCylinder(10.5, 50.0, V(-65.0, y_pipe, 0.0), V(1, 0, 0))
    manifold = pipe_ext.fuse(t_cyl).fuse(t_cap1).fuse(t_cap2).fuse(t_out).fuse(t_fl).cut(pipe_in).cut(t_out_b)
    for sp in suction_pipes:
        manifold = manifold.fuse(sp)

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

    # 1. Einteilige abgestufte Hohlwelle [1 & 2] — EINZIGES Teil mit gebohrten Querbohrungen!
    shaft_pts = [
        (R_SHAFT_IN, -226.0), (R_SHAFT_OUT, -226.0), (R_SHAFT_OUT, 232.0), (R_SHAFT_IN, 232.0),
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

    # 2. Koaxiales Sperrluft-Rohr [5] (von rechts im Mittenabsatz, linkes Ende verschlossen, axial verschiebbar!)
    tube_pts = [
        (0.0, -30.0), (11.85, -30.0), (11.85, 34.0),
        (10.8, 36.0), (10.8, 248.0),
        (16.5, 248.0), (16.5, 258.0),
        (8.2, 258.0), (8.2, -25.0), (0.0, -25.0),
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


def build_bolts_hv_and_vent_baffles():
    """24x M8x30 Flanschschrauben, 3x HV-Durchfuehrungen + B-Verschaltungsring, A-/B-Entlueftungs-Prallbleche."""
    bolts = []
    for k in range(12):
        ang = math.radians(15.0 + k * 30.0)
        bx, by = R_PCD_SHIELD * math.cos(ang), R_PCD_SHIELD * math.sin(ang)
        bolts.append(make_bolt_m8(bx, by, Z_CHAMBER_A + 16.0, length=32.0, dir_z=1.0))
        bolts.append(make_bolt_m8(bx, by, Z_CHAMBER_B - 16.0, length=32.0, dir_z=-1.0))

    hv_ins = []
    hv_cu = []
    for hx in (-30.0, 0.0, 30.0):
        ins = Part.makeCylinder(9.2, 34.0, V(hx, -184.0, -152.0), V(0, 1, 0))
        cu = Part.makeCylinder(4.5, 76.0, V(hx, -196.0, -152.0), V(0, 1, 0))
        hv_ins.append(ins.cut(cu))
        hv_cu.append(cu)
    bus_ring_cu = revolve_rz([(105.0, -162.5), (115.5, -162.5), (115.5, -158.0), (105.0, -158.0)])
    bus_bridge = Part.makeBox(72.0, 8.0, 14.0, V(-36.0, -120.0, -161.0))
    bus_ring_ins = revolve_rz([(103.5, -164.0), (117.0, -164.0), (117.0, -157.6), (103.5, -157.6)]).cut(bus_ring_cu)
    hv_cu.append(bus_ring_cu.fuse(bus_bridge))
    hv_ins.append(bus_ring_ins)

    vent_baffles = []
    for zv in (154.0, -176.0):
        vb = Part.makeCylinder(9.2, 2.2, V(-18.0, -176.0, zv), V(0, 1, 0)).cut(
            Part.makeCylinder(4.8, 4.0, V(-18.0, -177.0, zv), V(0, 1, 0))
        )
        vb2 = Part.makeCylinder(9.2, 2.2, V(-18.0, -162.0, zv), V(0, 1, 0)).cut(
            Part.makeCylinder(4.8, 4.0, V(-18.0, -163.0, zv), V(0, 1, 0))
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
        lin = 0.05 if any(w in name for w in ("Bolt", "Nozzle", "Ball", "Labyrinth", "Air_Tube", "AirHub", "Stepped", "Stamped")) else 0.08
        ang = 0.14
        mesh = MeshPart.meshFromShape(Shape=shp, LinearDeflection=lin, AngularDeflection=ang, Relative=False)
        out_stl = os.path.join(STL_DIR, f"{name}.stl")
        mesh.write(out_stl)
        print(f"  [STL] {name:24s} facets={mesh.CountFacets:7d}")

    dens = {
        "Housing_InnerSleeve": 2.67, "Housing_OuterBody": 2.67,
        "Housing_EndShield_A": 2.67, "Housing_EndShield_B": 2.67,
        "Sump_SuctionManifold": 2.67, "SprayRings_AB": 2.67, "Labyrinth_Stator_AB": 2.67,
        "Sump_Baffles_AB": 7.90, "Sump_Strainers_AB": 7.90, "Labyrinth_Rotor_AB": 7.85,
        "Vent_Baffles_AB": 7.90, "Rotor_AirHub_6x2mm": 7.85, "Shaft_Stepped_12": 7.85,
        "Air_Tube_5": 7.90, "Rotor_Stamped_Channels": 7.65,
        "Bearings_6012_Races": 7.85, "Flange_Bolts_M8": 7.85,
        "Bearings_6012_Balls": 3.20, "SprayNozzles_AB": 8.50,
        "Jacket_ORings": 1.30, "AirTube_ORings": 1.85, "Seals_RWDR_AB": 1.85,
        "HV_Insulators_B": 2.20, "HV_Busbars_B": 8.96,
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
