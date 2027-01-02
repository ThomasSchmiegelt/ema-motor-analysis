#!/usr/bin/env python3
"""
Erzeugt den 20-Punkt-Latin-Hypercube-DoE-Datensatz (x 5 Tropfenklassen = 100 Zeilen)
fuer das PyTorch-Luftspalt-Mikro-Surrogat (Block 4).

WICHTIG: Gesamtes Skript EINMAL in gpu_exklusiv.sh einwickeln:
  bash .agents/skills/sperrluft-luftspalt-studie/scripts/gpu_exklusiv.sh \\
    python3 physics_surrogate/data/erzeuge_luftspalt_doe.py
"""

import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np


SCRIPT_MIKRO = Path("/home/cae/cae_projekte/hermes/ai-workspace/.agents/skills/sperrluft-luftspalt-studie/scripts/run_luftspalt_kopplung.py")
DEFAULT_OUT_CSV = Path("/home/cae/cae_projekte/hermes/ai-workspace/physics_surrogate/data/luftspalt_mikro_doe.csv")
DEFAULT_HANDOFF = Path("/home/cae/cae_projekte/20261230_113128/cfd_handoff/wickelkopf_to_luftspalt.json")


def latin_hypercube_points(n_lhs: int = 16, seed: int = 20270102):
    """4 feste Eck-/Validierungspunkte + n_lhs Latin-Hypercube-Punkte -> 20 CFD-Laeufe."""
    rng = np.random.default_rng(seed)
    # (rpm, spalt_mm, u_axial_ms)
    corners = [
        (20000.0, 2.0, 0.0),
        (20000.0, 2.0, 12.0),
        (2000.0, 0.8, 2.5),
        (20000.0, 0.8, 6.0),
    ]
    pts = list(corners)
    # 3D LHS
    u = np.zeros((n_lhs, 3))
    for j in range(3):
        perm = rng.permutation(n_lhs)
        u[:, j] = (perm + rng.random(n_lhs)) / float(n_lhs)
    for i in range(n_lhs):
        rpm = 2000.0 + u[i, 0] * (20000.0 - 2000.0)
        spalt = 0.8 + u[i, 1] * (2.0 - 0.8)
        u_ax = 0.0 + u[i, 2] * (12.0 - 0.0)
        pts.append((round(float(rpm), 0), round(float(spalt), 2), round(float(u_ax), 2)))
    return pts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--projekt", default="20261230_113128")
    ap.add_argument("--handoff", default=str(DEFAULT_HANDOFF))
    ap.add_argument("--out-csv", default=str(DEFAULT_OUT_CSV))
    ap.add_argument("--dauer-ms", type=float, default=1.0)
    ap.add_argument("--n-lhs", type=int, default=16)
    args = ap.parse_args()

    out_csv = Path(args.out_csv)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    tmp_json = out_csv.parent / "_tmp_doe_point.json"

    pts = latin_hypercube_points(n_lhs=args.n_lhs)
    rows = []
    t0 = time.time()

    fieldnames = [
        "run_id", "rpm", "spalt_mm", "u_axial_ms", "d_drop_um",
        "re_spalt", "taylor", "p_wind_cfd_W", "p_wind_wendt_W",
        "dp_sperrluft_mbar", "eta_abw", "eta_wand", "eta_durchbruch",
    ]

    for idx, (rpm, spalt, uax) in enumerate(pts):
        cmd = [
            sys.executable, str(SCRIPT_MIKRO),
            "--projekt", args.projekt,
            "--handoff", args.handoff,
            "--spalt-mm", str(spalt),
            "--u-axial", str(uax),
            "--rpm", str(rpm),
            "--dauer-ms", str(args.dauer_ms),
            "--kompakt", "--ohne-bild",
            "--out-json", str(tmp_json),
        ]
        subprocess.run(cmd, check=True)
        d = json.loads(tmp_json.read_text(encoding="utf-8"))
        r = d["ergebnisse"][0]
        for k in r["klassen"]:
            rows.append({
                "run_id": idx,
                "rpm": r["rpm"],
                "spalt_mm": r["spalt_mm"],
                "u_axial_ms": r["u_axial_ms"],
                "d_drop_um": k["d_um"],
                "re_spalt": r["re_spalt"],
                "taylor": r["taylor"],
                "p_wind_cfd_W": r["p_wind_cfd_W"],
                "p_wind_wendt_W": r["p_wind_wendt_W"],
                "dp_sperrluft_mbar": r["dp_sperrluft_mbar"],
                "eta_abw": k["eta_abw"],
                "eta_wand": k["eta_wand"],
                "eta_durchbruch": k["eta_durchbruch"],
            })
        print(f"[DOE {idx+1:02d}/{len(pts)}] rpm={int(rpm)} δ={spalt:.2f} u_ax={uax:.2f} "
              f"P_cfd={r['p_wind_cfd_W']}W dp={r['dp_sperrluft_mbar']}mbar", flush=True)

    with out_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

    if tmp_json.exists():
        tmp_json.unlink()
    print(f"[DOE] FERTIG: {len(pts)} CFD-Laeufe, {len(rows)} Zeilen in {time.time()-t0:.1f} s -> {out_csv}", flush=True)


if __name__ == "__main__":
    main()
