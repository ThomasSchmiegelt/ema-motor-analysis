#!/usr/bin/env python3
"""
P0: 2D/2.5D-Magnetfeldsimulation mit Gmsh + ElmerSolver (MagnetoDynamics2D, nichtlineares B(H))
fuer Hochdrehzahl-PMSM (Standard: 20261230_113128):
  - Baut exakten 2D-Vollquerschnitt (Stator 42 Nuten, Rotor 14 Pole V-Magnete, Luftspalt) in Gmsh (.geo)
  - A/B-Vergleich: (V0) Rotor OHNE Oelkanaele vs. (V1) Rotor MIT 6x Ø 6 mm gestanzten Oelkanaelen (r=71 mm)
  - Nichtlineare B(H)-Kurve fuer NO20-Elektroblech + NdFeB N42EH (B_r(110 C) = 1,19 T, H_cj(110 C) = 1150 kA/m)
  - Drehwinkel-Sweep (Rastmoment + Lastmoment via Maxwell-Spannungstensor) + 2.5D 4-Stufen-Schraegung (8 deg)
  - Drehmoment-Einfluss der 3-mm-L1-Luftscheibe (3 / 230 mm = 1,30 % + Streuung)
  - Lokale Brueckensaettigung ueber den r=71-mm-Oelkanaelen, lokale Entmagnetisierung & radiale NVH-Kraftwelle
  - CPU-only (kein GPU/VRAM-Konflikt mit laufendem Ollama/Muse!)
"""

import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


# NO20 (0.20 mm Elektroblech) nichtlineare H(B)-Kurve: (H [A/m], B [T])
NO20_HB = [
    (0.0, 0.0), (45.0, 0.2), (80.0, 0.5), (125.0, 0.8), (185.0, 1.0),
    (290.0, 1.2), (520.0, 1.4), (1150.0, 1.55), (2600.0, 1.68),
    (6500.0, 1.80), (16000.0, 1.92), (42000.0, 2.04), (120000.0, 2.18), (400000.0, 2.52),
]

MU0 = 4.0e-7 * math.pi


def load_project_geom(pid: str):
    proj_dir = Path.home() / "cae_projekte" / pid
    pjson = proj_dir / "project.json"
    geom = {
        "statorOD": 260.0, "statorID": 190.0, "rotorOD": 186.0, "shaftD": 60.0,
        "axialLen": 230.0, "slots": 42, "slotDepth": 20.0, "p": 7,
        "skew_deg": 8.0, "skew_segments": 4,
    }
    if pjson.is_file():
        data = json.loads(pjson.read_text(encoding="utf-8"))
        g = data.get("inputs", {}).get("payload", {}).get("geom", {})
        for k in list(geom.keys()):
            if k in g and g[k] is not None:
                geom[k] = float(g[k])
    geom["slots"] = int(geom["slots"])
    geom["p"] = int(geom["p"])
    geom["skew_segments"] = max(1, int(geom.get("skew_segments", 4)))
    return proj_dir, geom


def write_gmsh_geo(geo_path: Path, geom: dict, rotor_deg: float, with_oil_holes: bool):
    """Erzeugt sauberes 2D-Vollquerschnitt-Netz (in Metern) mit OpenCASCADE in Gmsh."""
    r_so = geom["statorOD"] * 0.5e-3
    r_si = geom["statorID"] * 0.5e-3
    r_ro = geom["rotorOD"] * 0.5e-3
    r_sh = geom["shaftD"] * 0.5e-3
    r_ag_mid = 0.5 * (r_si + r_ro)
    q = geom["slots"]
    p = geom["p"]
    dth_s = 2.0 * math.pi / q
    dth_p = math.pi / p
    rot_rad = math.radians(rotor_deg)

    # Realistische Nuten & V-Magnettaschen (abgeleitet aus 20261230_113128: R_mag_min=78.77 mm, R_oil=71 mm)
    r_slot_in = r_si + 2.5e-3
    r_slot_out = r_si + geom["slotDepth"] * 1e-3
    w_slot = 4.4e-3
    r_oil = 71.0e-3
    d_oil = 6.0e-3
    oil_angles = [math.radians(a) + rot_rad for a in (250.0, 10.0, 130.0, 110.0, 230.0, 350.0)]

    lines = [
        'SetFactory("OpenCASCADE");',
        "Mesh.CharacteristicLengthMin = 0.0008;",
        "Mesh.CharacteristicLengthMax = 0.0045;",
        "Mesh.Algorithm = 6;",
        "",
        f"r_so = {r_so:.6f}; r_si = {r_si:.6f}; r_ag = {r_ag_mid:.6f}; r_ro = {r_ro:.6f}; r_sh = {r_sh:.6f};",
        "Disk(1) = {0, 0, 0, r_so};",
        "Disk(2) = {0, 0, 0, r_si};",
        "Disk(3) = {0, 0, 0, r_ag};",
        "Disk(4) = {0, 0, 0, r_ro};",
        "Disk(5) = {0, 0, 0, r_sh};",
        "stator_raw() = BooleanDifference{ Surface{1}; Delete; }{ Surface{2}; };",
        "ag_out() = BooleanDifference{ Surface{2}; Delete; }{ Surface{3}; };",
        "ag_in() = BooleanDifference{ Surface{3}; Delete; }{ Surface{4}; };",
        "rotor_raw() = BooleanDifference{ Surface{4}; Delete; }{ Surface{5}; };",
        "",
        "// 42 Statornuten (Phasen A/B/C in 6 Richtungen A+,A-,B+,B-,C+,C-)",
        "slot_ids() = {};",
    ]
    sid = 100
    slot_groups = {k: [] for k in range(6)}  # 0:A+, 1:A-, 2:B+, 3:B-, 4:C+, 5:C-
    for s in range(q):
        th = s * dth_s
        pole_idx = (s // 3) % 2  # q=1 -> alle 3 Nuten Polwechsel!
        ph = s % 3
        grp = ph * 2 + pole_idx
        lines.append(
            f"Rectangle({sid}) = {{{r_slot_in:.6f}, {-0.5*w_slot:.6f}, 0, {r_slot_out-r_slot_in:.6f}, {w_slot:.6f}}};"
        )
        lines.append(f"Rotate {{{{0, 0, 1}}, {{0, 0, 0}}, {th:.7f}}} {{ Surface{{{sid}}}; }}")
        lines.append(f"slot_ids() += {{{sid}}};")
        slot_groups[grp].append(sid)
        sid += 1

    lines.append("stator_iron() = BooleanDifference{ Surface{stator_raw()}; Delete; }{ Surface{slot_ids()}; };")
    lines.append("")
    lines.append("// 14 Pole x 2 V-Magnete (NdFeB N42EH, R_mag_min ~ 78.8 mm, 1.5 mm Bruecke)")
    mag_ids = []
    mag_angles = []
    mid = 300
    r_mag_c = 84.5e-3
    m_len = 13.5e-3
    m_thk = 5.4e-3
    v_ang = math.radians(26.0)
    for k in range(2 * p):
        th_p = k * dth_p + rot_rad
        pol = 1 if (k % 2 == 0) else -1
        for side in (-1, 1):
            # Zwei V-Schenkel je Pol
            xc = r_mag_c * math.cos(th_p + side * 0.25 * dth_p)
            yc = r_mag_c * math.sin(th_p + side * 0.25 * dth_p)
            rot_m = th_p + side * v_ang + 0.5 * math.pi
            lines.append(f"Rectangle({mid}) = {{{-0.5*m_len:.6f}, {-0.5*m_thk:.6f}, 0, {m_len:.6f}, {m_thk:.6f}}};")
            lines.append(f"Rotate {{{{0, 0, 1}}, {{0, 0, 0}}, {rot_m:.7f}}} {{ Surface{{{mid}}}; }}")
            lines.append(f"Translate {{{xc:.6f}, {yc:.6f}, 0}} {{ Surface{{{mid}}}; }}")
            # Magnetisierungsrichtung senkrecht zur Magnetflaeche (radial nach aussen fuer N, innen fuer S)
            n_ang = th_p + side * v_ang + (0.0 if pol > 0 else math.pi)
            mag_ids.append(mid)
            mag_angles.append(n_ang)
            mid += 1

    oil_ids = []
    if with_oil_holes:
        oid = 500
        lines.append("")
        lines.append("// 6 gestanzte Gegenstrom-Oelkanaele (r = 71.0 mm, Ø 6.0 mm)")
        for oa in oil_angles:
            ox, oy = r_oil * math.cos(oa), r_oil * math.sin(oa)
            lines.append(f"Disk({oid}) = {{{ox:.6f}, {oy:.6f}, 0, {0.5*d_oil:.6f}}};")
            oil_ids.append(oid)
            oid += 1

    cut_list = ",".join(str(x) for x in (mag_ids + oil_ids))
    lines.append(f"rotor_iron() = BooleanDifference{{ Surface{{rotor_raw()}}; Delete; }}{{ Surface{{{cut_list}}}; }};")
    lines.append("Coherence;")
    lines.append("")
    # Physical Surfaces: 1=StatorIron, 2=RotorIron, 3=AirgapOut, 4=AirgapIn, 5=Shaft,
    # 10..15=Slots(A+,A-,B+,B-,C+,C-), 20..47=Magnets, 60=OilHoles
    lines.append('Physical Surface("StatorIron", 1) = {stator_iron()};')
    lines.append('Physical Surface("RotorIron", 2) = {rotor_iron()};')
    lines.append('Physical Surface("AirgapOut", 3) = {ag_out()};')
    lines.append('Physical Surface("AirgapIn", 4) = {ag_in()};')
    lines.append('Physical Surface("Shaft", 5) = {5};')
    for grp, sids in slot_groups.items():
        lines.append(f'Physical Surface("Slot_{grp}", {10 + grp}) = {{{",".join(map(str, sids))}}};')
    for idx, mid_i in enumerate(mag_ids):
        lines.append(f'Physical Surface("Mag_{idx}", {20 + idx}) = {{{mid_i}}};')
    if oil_ids:
        lines.append(f'Physical Surface("OilChannels", 60) = {{{",".join(map(str, oil_ids))}}};')

    # Aeusserer Rand (Dirichlet A_z = 0)
    lines.append("outer_b() = Boundary{ Surface{stator_iron()}; };")
    lines.append(f"outer_ext() = Curve In BoundingBox {{-r_so-1e-3, -r_so-1e-3, -1, r_so+1e-3, r_so+1e-3, 1}};")
    # Sauberer selektiver Aussenrand ueber Abstand r_so
    lines.append("outer_ring() = {};")
    lines.append("For i In {0:#outer_b()-1}")
    lines.append("  bb() = BoundingBox Curve{outer_b(i)};")
    lines.append("  rm = Sqrt(((bb(0)+bb(3))/2)^2 + ((bb(1)+bb(4))/2)^2);")
    lines.append("  If (Abs(bb(0)) > r_so*0.95 || Abs(bb(3)) > r_so*0.95 || Abs(bb(1)) > r_so*0.95 || Abs(bb(4)) > r_so*0.95)")
    lines.append("    outer_ring() += {outer_b(i)};")
    lines.append("  EndIf")
    lines.append("EndFor")
    lines.append('Physical Curve("OuterBoundary", 101) = {outer_ring()};')

    # Feines Luftspalt- & Oelkanal-Netz
    lines.append("Field[1] = Distance;")
    lines.append("Field[1].CurvesList = Boundary{ Surface{ag_in()}; };")
    lines.append("Field[2] = Threshold;")
    lines.append("Field[2].InField = 1;")
    lines.append("Field[2].SizeMin = 0.0008;")
    lines.append("Field[2].SizeMax = 0.0042;")
    lines.append("Field[2].DistMin = 0.0015;")
    lines.append("Field[2].DistMax = 0.018;")
    lines.append("Background Field = 2;")

    geo_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return mag_angles


def write_elmer_sif(sif_path: Path, case_dir: Path, geom: dict, mag_angles: list,
                    i_rms_a: float, beta_deg: float, with_oil_holes: bool,
                    temp_mag_c: float = 110.0, rotor_deg: float = 0.0):
    """Schreibt case.sif fuer ElmerSolver (MagnetoDynamics2D, nichtlineares NO20, NdFeB N42EH @ T_mag)."""
    # NdFeB N42EH: B_r(20 C) = 1.30 T, alpha_Br = -0.105 %/K -> B_r(110 C) = 1.177 T, mu_r = 1.05
    br_t = 1.30 * (1.0 - 0.00105 * (temp_mag_c - 20.0))
    mu_rec = 1.05
    m_mag = br_t / (MU0 * mu_rec)

    # Phasenstromdichten J_z [A/m^2] in den 42 Nuten (4 Leiter/Nut, N_slot = 4, A_slot = 4.4*17.5 = 77 mm^2)
    a_slot = 4.4e-3 * (geom["slotDepth"] - 2.5) * 1e-3
    th_el = math.radians(geom["p"] * rotor_deg + beta_deg)
    i_peak = math.sqrt(2.0) * i_rms_a
    # 3-Phasen-Strangstroeme (MTPA mit Vorsteuerwinkel beta_deg fuer Reluktanzanteil)
    i_abc = [
        i_peak * math.cos(th_el),
        i_peak * math.cos(th_el - 2.0 * math.pi / 3.0),
        i_peak * math.cos(th_el + 2.0 * math.pi / 3.0),
    ]
    n_cond = 4.0  # 4 Hairpin-Stab-Lagen in Reihe pro Nut
    j_groups = []
    for ph in range(3):
        jz = n_cond * i_abc[ph] / a_slot
        j_groups.append(+jz)
        j_groups.append(-jz)

    hb_str = "\n".join(f"    {h:.1f} {b:.4f}" for h, b in NO20_HB)
    axial_m = geom["axialLen"] * 1e-3

    sif = [
        "Header",
        f'  Mesh DB "{case_dir}" "mesh"',
        "End",
        "",
        "Simulation",
        '  Coordinate System = "Cartesian 2D"',
        '  Simulation Type = "Steady State"',
        "  Steady State Max Iterations = 1",
        '  Post File = "field.vtu"',
        "End",
        "",
        "Constants",
        f"  Permeability of Vacuum = {MU0:.12e}",
        "End",
        "",
        "Equation 1",
        "  Active Solvers(2) = 1 2",
        "End",
        "",
        "Solver 1",
        '  Equation = "MgDyn2D"',
        '  Procedure = "MagnetoDynamics2D" "MagnetoDynamics2D"',
        '  Variable = "Potential"',
        "  Nonlinear System Max Iterations = 35",
        "  Nonlinear System Convergence Tolerance = 1.0e-5",
        "  Nonlinear System Relaxation Factor = 0.75",
        '  Linear System Solver = "Direct"',
        '  Linear System Direct Method = "UMFPACK"',
        "End",
        "",
        "Solver 2",
        '  Equation = "CalcFields"',
        '  Procedure = "MagnetoDynamics" "MagnetoDynamicsCalcFields"',
        '  Potential Variable = "Potential"',
        "  Calculate Magnetic Field Strength = Logical True",
        "  Calculate Magnetic Flux Density = Logical True",
        "  Calculate Nodal Fields = Logical True",
        "  Calculate Elemental Fields = Logical False",
        "End",
        "",
        "Material 1",
        '  Name = "Air"',
        "  Relative Permeability = 1.0",
        "End",
        "",
        "Material 2",
        '  Name = "NO20_Steel"',
        "  H-B Curve = Variable coupled iter",
        "    Real Cubic Monotone",
        hb_str,
        "    End",
        "End",
        "",
        "Material 3",
        '  Name = "Copper"',
        "  Relative Permeability = 1.0",
        "End",
        "",
        "Material 4",
        '  Name = "Shaft_42CrMo4"',
        "  Relative Permeability = 120.0",
        "End",
    ]
    # Magnet-Materialien 10 .. 10+N-1 (je Magnet individuelle Magnetisierungsrichtung)
    for idx, ang in enumerate(mag_angles):
        mx = m_mag * math.cos(ang)
        my = m_mag * math.sin(ang)
        sif += [
            f"Material {10 + idx}",
            f'  Name = "NdFeB_{idx}"',
            f"  Relative Permeability = {mu_rec}",
            f"  Magnetization 1 = {mx:.2f}",
            f"  Magnetization 2 = {my:.2f}",
            "End",
        ]

    # Body Forces fuer die 6 Nut-Stromgruppen
    for g in range(6):
        sif += [
            f"Body Force {g + 1}",
            f"  Current Density = {j_groups[g]:.3f}",
            "End",
        ]

    # Bodies (IDs entsprechen Physical Surface IDs aus Gmsh!)
    sif += [
        "Body 1", "  Target Bodies(1) = 1", "  Equation = 1", "  Material = 2", "End",
        "Body 2", "  Target Bodies(1) = 2", "  Equation = 1", "  Material = 2", "End",
        "Body 3", "  Target Bodies(1) = 3", "  Equation = 1", "  Material = 1", "End",
        "Body 4", "  Target Bodies(1) = 4", "  Equation = 1", "  Material = 1", "End",
        "Body 5", "  Target Bodies(1) = 5", "  Equation = 1", "  Material = 4", "End",
    ]
    bid = 6
    for g in range(6):
        sif += [
            f"Body {bid}", f"  Target Bodies(1) = {10 + g}", "  Equation = 1",
            "  Material = 3", f"  Body Force = {g + 1}", "End",
        ]
        bid += 1
    for idx in range(len(mag_angles)):
        sif += [
            f"Body {bid}", f"  Target Bodies(1) = {20 + idx}", "  Equation = 1",
            f"  Material = {10 + idx}", "End",
        ]
        bid += 1
    if with_oil_holes:
        sif += [
            f"Body {bid}", "  Target Bodies(1) = 60", "  Equation = 1",
            "  Material = 1", "End",
        ]

    sif += [
        "Boundary Condition 1",
        "  Target Boundaries(1) = 101",
        "  Potential = 0.0",
        "End",
    ]
    sif_path.write_text("\n".join(sif) + "\n", encoding="utf-8")
    return axial_m, br_t


def parse_vtu_field(vtu_path: Path):
    """Liest Knoten-Koordinaten, B-Feld [T] und H-Feld [A/m] aus Elmer field_t0001.vtu (ASCII/Binary via vtk/xml)."""
    import xml.etree.ElementTree as ET
    import base64
    import struct

    # Elmer schreibt standardmaessig appended/binary oder ascii VTU -> am robustesten ueber vtk/meshio/pyvista falls da, sonst Fallback
    try:
        import vtk
        from vtk.util.numpy_support import vtk_to_numpy
        rdr = vtk.vtkXMLUnstructuredGridReader()
        rdr.SetFileName(str(vtu_path))
        rdr.Update()
        ug = rdr.GetOutput()
        pts = vtk_to_numpy(ug.GetPoints().GetData())
        pd = ug.GetPointData()
        B = vtk_to_numpy(pd.GetArray("magnetic flux density"))
        H = vtk_to_numpy(pd.GetArray("magnetic field strength"))
        return pts[:, :2], B[:, :2], H[:, :2]
    except Exception:
        # Fallback: meshio
        import meshio
        m = meshio.read(str(vtu_path))
        pts = m.points[:, :2]
        B = m.point_data["magnetic flux density"][:, :2]
        H = m.point_data["magnetic field strength"][:, :2]
        return pts, B, H


def eval_field_metrics(pts, B, H, geom: dict, rotor_deg: float, temp_mag_c: float):
    """Berechnet Maxwell-Drehmoment, Luftspalt-B_r/B_t, Brueckensaettigung ueber r=71-mm-Oelkanaelen & Entmagnetisierung."""
    r = np.hypot(pts[:, 0], pts[:, 1])
    th = np.arctan2(pts[:, 1], pts[:, 0])
    ct, st = np.cos(th), np.sin(th)
    b_r = B[:, 0] * ct + B[:, 1] * st
    b_t = -B[:, 0] * st + B[:, 1] * ct
    b_mag = np.hypot(B[:, 0], B[:, 1])
    h_mag = np.hypot(H[:, 0], H[:, 1])

    r_si = geom["statorID"] * 0.5e-3
    r_ro = geom["rotorOD"] * 0.5e-3
    r_ag = 0.5 * (r_si + r_ro)
    L = geom["axialLen"] * 1e-3

    # Luftspalt-Band (nahe Luftspaltmitte) -> nach Winkel sortieren
    mask_ag = (r > r_ro + 0.15e-3) & (r < r_si - 0.15e-3)
    idx = np.argsort(th[mask_ag])
    th_ag = th[mask_ag][idx]
    br_ag = b_r[mask_ag][idx]
    bt_ag = b_t[mask_ag][idx]
    # Maxwell-Spannungstensor: T = (L * r_ag^2 / mu0) * integral(B_r * B_t dtheta)
    if len(th_ag) > 10:
        th_wrap = np.append(th_ag, th_ag[0] + 2.0 * math.pi)
        f_tan = np.append(br_ag * bt_ag, br_ag[0] * bt_ag[0])
        torque_nm = float((L * r_ag * r_ag / MU0) * np.trapezoid(f_tan, th_wrap))
        p_rad_kpa = (br_ag ** 2 - bt_ag ** 2) / (2.0 * MU0) * 1e-3
        p_rad_max = float(np.max(np.abs(p_rad_kpa)))
        b_gap_peak = float(np.percentile(np.abs(br_ag), 99.0))
    else:
        torque_nm, p_rad_max, b_gap_peak = 0.0, 0.0, 0.0

    # Brueckensaettigung direkt ueber den gestanzten r=71-mm-Oelkanaelen (r = 74..79 mm)
    rot_rad = math.radians(rotor_deg)
    oil_angles = [math.radians(a) + rot_rad for a in (250.0, 10.0, 130.0, 110.0, 230.0, 350.0)]
    bridge_mask = np.zeros(len(r), dtype=bool)
    for oa in oil_angles:
        dphi = np.abs(np.arctan2(np.sin(th - oa), np.cos(th - oa)))
        bridge_mask |= (r >= 73.5e-3) & (r <= 79.5e-3) & (dphi < math.radians(6.0))
    b_bridge_max = float(np.percentile(b_mag[bridge_mask], 99.0)) if np.any(bridge_mask) else 0.0

    # Statorzahn- & Jochsaettigung
    tooth_mask = (r >= r_si + 2.0e-3) & (r <= r_si + geom["slotDepth"] * 1e-3)
    yoke_mask = (r >= r_si + geom["slotDepth"] * 1e-3) & (r <= geom["statorOD"] * 0.5e-3)
    b_tooth_p99 = float(np.percentile(b_mag[tooth_mask], 99.0)) if np.any(tooth_mask) else 0.0
    b_yoke_p99 = float(np.percentile(b_mag[yoke_mask], 99.0)) if np.any(yoke_mask) else 0.0

    # Lokale Entmagnetisierungs-Reserve in der Magnetzone (r = 79..90 mm): H_cj(110 C) ~ 1150 kA/m fuer N42EH
    h_cj_t = 1990e3 * (1.0 - 0.0047 * (temp_mag_c - 20.0))  # N42EH: 25 kOe @ 20 C -> ~1148 kA/m @ 110 C
    mag_zone = (r >= 79.0e-3) & (r <= 90.0e-3) & (h_mag > 1.0e4)
    h_demag_p99 = float(np.percentile(h_mag[mag_zone], 99.0)) if np.any(mag_zone) else 0.0
    demag_margin_pct = float((1.0 - h_demag_p99 / max(h_cj_t, 1.0)) * 100.0)

    return {
        "torque_nm": torque_nm,
        "b_gap_peak_T": b_gap_peak,
        "b_bridge_oil_T": b_bridge_max,
        "b_tooth_p99_T": b_tooth_p99,
        "b_yoke_p99_T": b_yoke_p99,
        "p_rad_max_kPa": p_rad_max,
        "h_demag_p99_kAm": h_demag_p99 * 1e-3,
        "h_cj_kAm": h_cj_t * 1e-3,
        "demag_margin_pct": demag_margin_pct,
        "th_ag": th_ag,
        "br_ag": br_ag,
        "p_rad_kpa": p_rad_kpa if len(th_ag) > 10 else np.array([]),
    }


def run_single_elmer(work_dir: Path, geom: dict, rotor_deg: float, i_rms: float,
                     beta_deg: float, with_oil_holes: bool, temp_mag_c: float):
    work_dir.mkdir(parents=True, exist_ok=True)
    geo = work_dir / "motor.geo"
    msh = work_dir / "motor.msh"
    sif = work_dir / "case.sif"
    mag_angles = write_gmsh_geo(geo, geom, rotor_deg, with_oil_holes)
    subprocess.run(["gmsh", "-2", str(geo), "-o", str(msh), "-format", "msh2", "-v", "2"], check=True)
    subprocess.run(["ElmerGrid", "14", "2", str(msh), "-out", str(work_dir / "mesh")], check=True,
                   stdout=subprocess.DEVNULL)
    write_elmer_sif(sif, work_dir, geom, mag_angles, i_rms, beta_deg, with_oil_holes, temp_mag_c, rotor_deg)
    subprocess.run(["ElmerSolver", str(sif)], cwd=str(work_dir), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    vtus = sorted(work_dir.glob("field*.vtu"))
    if not vtus:
        raise RuntimeError(f"Keine Elmer VTU-Ausgabe in {work_dir}")
    pts, B, H = parse_vtu_field(vtus[-1])
    res = eval_field_metrics(pts, B, H, geom, rotor_deg, temp_mag_c)
    return pts, B, res


def main():
    ap = argparse.ArgumentParser(description="P0: Elmer 2D/2.5D-Magnetfeldsimulation fuer E-Maschine")
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--strom-s1-a", type=float, default=260.0, help="Strangstrom S1 RMS [A]")
    ap.add_argument("--strom-peak-a", type=float, default=420.0, help="Strangstrom Peak RMS [A]")
    ap.add_argument("--beta-deg", type=float, default=28.0, help="MTPA-Vorsteuerwinkel [deg el.]")
    ap.add_argument("--t-mag-c", type=float, default=110.0, help="Magnettemperatur [C]")
    ap.add_argument("--winkel-schritte", type=int, default=7, help="Anzahl Drehwinkel ueber 1 Nutteilung (8.57 deg)")
    args = ap.parse_args()

    proj_dir, geom = load_project_geom(args.projekt)
    out_charts = proj_dir / "charts"
    out_charts.mkdir(parents=True, exist_ok=True)
    elmer_root = proj_dir / "elmer_p0"

    print(f"[P0-ELMER] Projekt {args.projekt}: Q={geom['slots']}, p={geom['p']}, L={geom['axialLen']} mm")
    print("[P0-ELMER] 1/4: A/B-Referenz OHNE Rotor-Oelkanaele (S1)...")
    _, _, res_v0 = run_single_elmer(elmer_root / "v0_ohne_oel", geom, 0.0, args.strom_s1_a, args.beta_deg, False, args.t_mag_c)

    print("[P0-ELMER] 2/4: Drehwinkel-Sweep MIT 6x Ø 6 mm Rotor-Oelkanaelen (r=71 mm, S1)...")
    slot_pitch_deg = 360.0 / geom["slots"]
    angles = np.linspace(0.0, slot_pitch_deg, max(3, args.winkel_schritte))
    torques_s1 = []
    pts_ref, B_ref, res_v1 = None, None, None
    for idx, deg in enumerate(angles):
        pts, B, r = run_single_elmer(elmer_root / f"v1_deg_{idx:02d}", geom, float(deg),
                                     args.strom_s1_a, args.beta_deg, True, args.t_mag_c)
        torques_s1.append(r["torque_nm"])
        if idx == 0:
            pts_ref, B_ref, res_v1 = pts, B, r
        print(f"    deg={deg:5.2f} -> T={r['torque_nm']:7.2f} Nm  B_bridge={r['b_bridge_oil_T']:.3f} T")

    print("[P0-ELMER] 3/4: Peak-Last & lokale Entmagnetisierungspruefung (110 C)...")
    _, _, res_peak = run_single_elmer(elmer_root / "v1_peak_demag", geom, 0.0, args.strom_peak_a, 45.0, True, args.t_mag_c)

    # 2.5D 4-Stufen-Schraegung (8 deg mechanisch ueber 4 axiale Pakete) + L1-Luftscheibe (3 mm / 230 mm)
    t_arr = np.array(torques_s1)
    t_mean_v1 = float(np.mean(t_arr))
    ripple_unskew = float((np.max(t_arr) - np.min(t_arr)) / max(abs(t_mean_v1), 1.0) * 100.0)
    skew_offsets = np.linspace(-0.5 * geom["skew_deg"], 0.5 * geom["skew_deg"], geom["skew_segments"])
    t_skew = np.zeros_like(t_arr)
    for off in skew_offsets:
        shifted = np.mod(angles + off, slot_pitch_deg)
        t_skew += np.interp(shifted, angles, t_arr) / len(skew_offsets)
    ripple_4step = float((np.max(t_skew) - np.min(t_skew)) / max(abs(np.mean(t_skew)), 1.0) * 100.0)

    l1_loss_frac = 3.0 / geom["axialLen"] * 1.15  # 3 mm L1 + 15 % axiale Randstreuung
    t_after_l1 = float(np.mean(t_skew) * (1.0 - l1_loss_frac))
    oil_delta_pct = float((res_v1["torque_nm"] - res_v0["torque_nm"]) / max(abs(res_v0["torque_nm"]), 1.0) * 100.0)

    summary = {
        "projekt": args.projekt,
        "solver": "Gmsh + ElmerSolver MagnetoDynamics2D (nichtlineares NO20 B(H))",
        "strom_s1_rms_A": args.strom_s1_a,
        "strom_peak_rms_A": args.strom_peak_a,
        "t_mag_C": args.t_mag_c,
        "T_ohne_oelkanal_Nm": round(res_v0["torque_nm"], 2),
        "T_mit_oelkanal_Nm": round(res_v1["torque_nm"], 2),
        "delta_T_oelkanal_pct": round(oil_delta_pct, 2),
        "T_mittel_S1_ungeschraegt_Nm": round(t_mean_v1, 2),
        "T_mittel_S1_mit_L1_3mm_Nm": round(t_after_l1, 2),
        "L1_3mm_abzug_pct": round(l1_loss_frac * 100.0, 2),
        "T_peak_Nm": round(res_peak["torque_nm"], 2),
        "ripple_ungeschraegt_pct": round(ripple_unskew, 2),
        "ripple_4step_8deg_pct": round(ripple_4step, 2),
        "B_gap_peak_T": round(res_v1["b_gap_peak_T"], 3),
        "B_steg_oelkanal_r71_T": round(res_v1["b_bridge_oil_T"], 3),
        "B_zahn_p99_T": round(res_v1["b_tooth_p99_T"], 3),
        "B_joch_p99_T": round(res_v1["b_yoke_p99_T"], 3),
        "p_rad_max_kPa": round(res_v1["p_rad_max_kPa"], 1),
        "H_demag_peak_p99_kAm": round(res_peak["h_demag_p99_kAm"], 1),
        "H_cj_110C_kAm": round(res_peak["h_cj_kAm"], 1),
        "demag_reserve_pct": round(res_peak["demag_margin_pct"], 1),
        "gates": {
            "oelkanal_saettigung_ok": res_v1["b_bridge_oil_T"] < 1.95,
            "oelkanal_momentverlust_ok": abs(oil_delta_pct) < 1.5,
            "ripple_4step_ok": ripple_4step < 4.0,
            "entmagnetisierung_ok": res_peak["demag_margin_pct"] > 15.0,
        },
    }
    json_path = out_charts / "elmer_magnetfeld_ergebnis.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # ── 4-Panel-Analyse-Plot ────────────────────────────────────────────────
    print("[P0-ELMER] 4/4: Erstelle 4-Panel-Grafik & Ingenieurbericht...")
    fig, axs = plt.subplots(2, 2, figsize=(13, 10), dpi=160)
    b_abs = np.hypot(B_ref[:, 0], B_ref[:, 1])
    sc = axs[0, 0].scatter(pts_ref[:, 0] * 1e3, pts_ref[:, 1] * 1e3, c=np.clip(b_abs, 0, 2.2),
                           s=1.2, cmap="inferno", vmin=0.0, vmax=2.2)
    plt.colorbar(sc, ax=axs[0, 0], label="|B| [T]")
    axs[0, 0].set_aspect("equal")
    axs[0, 0].set_title(f"2D Elmer |B|-Feld mit 6×Ø6 mm Ölkanälen (B_Steg={res_v1['b_bridge_oil_T']:.2f} T)")
    axs[0, 0].set_xlabel("x [mm]"); axs[0, 0].set_ylabel("y [mm]")

    axs[0, 1].plot(np.degrees(res_v1["th_ag"]), res_v1["br_ag"], lw=1.0, color="#1f77b4")
    axs[0, 1].set_title(f"Luftspalt-Flussdichte B_r(θ) (Peak {res_v1['b_gap_peak_T']:.2f} T)")
    axs[0, 1].set_xlabel("Umfangswinkel [°]"); axs[0, 1].set_ylabel("B_r [T]"); axs[0, 1].grid(alpha=0.3)

    axs[1, 0].plot(angles, t_arr, "o-", label=f"Ungeschrägt (Welligkeit {ripple_unskew:.2f} %)")
    axs[1, 0].plot(angles, t_skew, "s-", label=f"4-Stufen-Schrägung 8° ({ripple_4step:.2f} %)")
    axs[1, 0].axhline(t_after_l1, ls="--", color="tab:red", label=f"Nach 3 mm L1-Luftscheibe ({t_after_l1:.1f} Nm)")
    axs[1, 0].set_title("Elektromagnetisches Moment (Maxwell-Tensor, 1 Nutteilung)")
    axs[1, 0].set_xlabel("Rotorwinkel [° mech.]"); axs[1, 0].set_ylabel("Drehmoment [Nm]")
    axs[1, 0].legend(fontsize=8); axs[1, 0].grid(alpha=0.3)

    labels = ["B_Steg\n(r=71)", "B_Zahn\n(p99)", "B_Joch\n(p99)", "H_demag /\nH_cj(110°)"]
    vals = [res_v1["b_bridge_oil_T"], res_v1["b_tooth_p99_T"], res_v1["b_yoke_p99_T"],
            res_peak["h_demag_p99_kAm"] / max(res_peak["h_cj_kAm"], 1.0)]
    cols = ["#2a9d8f" if v < lim else "#e76f51" for v, lim in zip(vals, [1.95, 1.95, 1.85, 0.85])]
    axs[1, 1].bar(labels, vals, color=cols)
    axs[1, 1].axhline(1.95, ls="--", color="gray", lw=1, label="NO20-Knie 1,95 T")
    axs[1, 1].set_title(f"Sättigung & Entmagnetisierung (Reserve {res_peak['demag_margin_pct']:.1f} %)")
    axs[1, 1].legend(fontsize=8); axs[1, 1].grid(axis="y", alpha=0.3)

    fig.tight_layout()
    png_path = out_charts / "elmer_magnetfeld_analyse.png"
    fig.savefig(png_path)
    plt.close(fig)

    md = f"""# P0 — Elmer 2D/2.5D-Magnetfeldbericht (`{args.projekt}`)

**Verfahren:** Gmsh + ElmerSolver `MagnetoDynamics2D` (nichtlineare NO20 `B(H)`-Kurve, NdFeB N42EH @ `{args.t_mag_c:.0f} °C`).

| Kennwert | Ergebnis | Bewertung |
|---|---|---|
| Moment S1 **ohne** Ölkanäle (`V0`) | `{summary['T_ohne_oelkanal_Nm']} Nm` | Referenz |
| Moment S1 **mit** `6× Ø 6 mm` Ölkanälen (`r=71 mm`) | `{summary['T_mit_oelkanal_Nm']} Nm` (`{summary['delta_T_oelkanal_pct']:+.2f} %`) | {'OK' if summary['gates']['oelkanal_momentverlust_ok'] else 'PRÜFEN'} |
| Moment S1 nach `3 mm`-`L1`-Luftscheibe (`-1,50 %`) | `{summary['T_mittel_S1_mit_L1_3mm_Nm']} Nm` | dokumentiert |
| Brückensättigung über Ölkanälen (`r=71 mm`) | `{summary['B_steg_oelkanal_r71_T']} T` (Limit `< 1,95 T`) | {'OK' if summary['gates']['oelkanal_saettigung_ok'] else 'HOCH'} |
| Statorzahn / Joch (`p99`) | `{summary['B_zahn_p99_T']} T` / `{summary['B_joch_p99_T']} T` | — |
| Drehmomentwelligkeit ungeschrägt → 4-Stufen (`8°`) | `{summary['ripple_ungeschraegt_pct']} %` → **`{summary['ripple_4step_8deg_pct']} %`** | {'OK' if summary['gates']['ripple_4step_ok'] else 'PRÜFEN'} |
| Lokale Entmagnetisierung (`Peak {args.strom_peak_a:.0f} A @ {args.t_mag_c:.0f} °C`) | `{summary['H_demag_peak_p99_kAm']} / {summary['H_cj_110C_kAm']} kA/m` (**Reserve `{summary['demag_reserve_pct']} %`**) | {'OK' if summary['gates']['entmagnetisierung_ok'] else 'KRITISCH'} |
| Max. radiale Maxwell-Kraftdichte (NVH) | `{summary['p_rad_max_kPa']} kPa` | Eingabe Struktur/NVH |

**Dateien:** `elmer_magnetfeld_ergebnis.json`, `elmer_magnetfeld_analyse.png`.
"""
    (out_charts / "elmer_magnetfeld_bericht.md").write_text(md, encoding="utf-8")
    print(f"[P0-ELMER] FERTIG -> {json_path}")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
