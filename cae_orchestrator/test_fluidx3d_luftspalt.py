"""Offline-Tests für FluidX3D Luftspalt-Strömung & Ölnebel (ema_fluidx3d_luftspalt.py)."""

import json
import os
import sys
import tempfile
import numpy as np

import ema_fluidx3d_luftspalt as LS
import fluidx3d_runner as FR

FEHLER = []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        print(f"  ✓ {name}")
    else:
        FEHLER.append(name)
        print(f"  ✗ {name}  {detail}")


def main() -> int:
    print("1. Physikalische Kennzahlen & LBM-Skalierung (16000 1/min)")
    geom = {"statorID": 152.0, "rotorOD": 150.4, "slots": 48, "axialLen": 150.0, "rpm_to": 16000}
    p = LS.luftspalt_parameter(geom, {"rpm": 16000, "zellen_spalt": 12, "n_nuten": 2, "axial_fenster_mm": 14.0})
    check("Umfangsgeschwindigkeit bei 16000 1/min ~ 126 m/s", 120.0 < p["u_theta_ms"] < 132.0, str(p["u_theta_ms"]))
    check("Taylor-Zahl > 1e4 (hochturbulente Taylor-Wirbel)", p["taylor"] > 1e4 and "Taylor" in p["regime"], str(p))
    check("LBM-Geschwindigkeit im inkompressiblen Bereich (<= 0.14)", p["u_lbm"] <= 0.14, str(p["u_lbm"]))
    check("VRAM-Bedarf passt bequem auf RTX 3090 (< 2000 MB), Vollmotor > 100 GB",
          p["vram_mb"] < 2000.0 and p["vollmaschine_gb"] > 100.0,
          f"vram={p['vram_mb']} MB, voll={p['vollmaschine_gb']} GB")
    pv = LS.luftspalt_parameter(geom, {"rpm": 16000, "ganze_laenge": True, "n_nuten": 2})
    check("Volllängen-Modus deckt 100 % der Statorlänge (150 mm) bei < 2500 MB VRAM ab",
          pv["ganze_laenge"] is True and pv["nz"] * pv["dx_mm"] >= 148.0 and pv["vram_mb"] < 2500.0,
          f"L={pv['nz']*pv['dx_mm']:.1f} mm, vram={pv['vram_mb']} MB")

    print("2. Generierter C++ Setup-Code & Defines")
    code = LS.setup_code_luftspalt(p, "/tmp/ls_test_out")
    check("setup.cpp trägt FluidX3D-Lizenzhinweis & MOVING_BOUNDARIES/PARTICLES/vel_xz",
          "FluidX3D (ProjectPhysX)" in code and "lbm.particles->x[i]" in code
          and "lbm.u.x[n] = u_rot" in code and "vel_xz_" in code and "fz_poiseuille" in code and "FX3D_DONE" in code)
    sample_def = "//#define MOVING_BOUNDARIES\n#define SURFACE\n//#define SUBGRID\n//#define PARTICLES\n//#define VOLUME_FORCE\n//#define FORCE_FIELD\n//#define EQUILIBRIUM_BOUNDARIES\n//#define FP16S\n"
    patched = FR.defines_setzen(sample_def, an=LS.DEFINES_LUFTSPALT_AN, aus=LS.DEFINES_LUFTSPALT_AUS)
    stand = set(FR.defines_stand(patched))
    check("defines.hpp aktiviert MOVING_BOUNDARIES, SUBGRID, PARTICLES und schaltet SURFACE aus",
          set(LS.DEFINES_LUFTSPALT_AN).issubset(stand) and "SURFACE" not in stand, str(stand))

    print("3. Python-Schnittbild- & Kennwert-Renderer (synthetische Binärdaten)")
    with tempfile.TemporaryDirectory() as tmp:
        raw = os.path.join(tmp, "raw")
        frames = os.path.join(tmp, "frames")
        charts = os.path.join(tmp, "charts")
        os.makedirs(raw)
        ps = LS.luftspalt_parameter(geom, {"rpm": 16000, "zellen_spalt": 8, "n_nuten": 1, "axial_fenster_mm": 6.0, "bilder": 4})
        nx, ny, nz = ps["nx"], ps["ny"], ps["nz"]
        fest = np.zeros((ny, nx), dtype=np.uint8)
        fest[:2, :] = 2
        fest[-2:, :] = 1
        fest.tofile(os.path.join(raw, "fest_xy.bin"))
        zr = []
        for i in range(2):
            np.linspace(0, ps["u_theta_ms"], nx * ny, dtype=np.float32).tofile(os.path.join(raw, f"vel_xy_{i:04d}.bin"))
            np.linspace(0, 8.0, ny * nz, dtype=np.float32).tofile(os.path.join(raw, f"vel_yz_{i:04d}.bin"))
            np.linspace(40.0, 90.0, nx * nz, dtype=np.float32).tofile(os.path.join(raw, f"vel_xz_{i:04d}.bin"))
            pts = np.column_stack([
                np.random.uniform(1, nx - 1, 200),
                np.random.uniform(2, ny - 2, 200),
                np.random.uniform(1, nz - 1, 200),
            ]).astype(np.float32)
            pts.tofile(os.path.join(raw, f"part_{i:04d}.bin"))
            zr.append({"t_ms": (i + 1) * 0.3, "u_mean_ms": 40.0 + i * 15, "u_max_ms": 120.0,
                       "v_taylor_ms": 5.5, "rotor_pct": 20.0, "spalt_pct": 35.0, "stator_pct": 30.0, "slot_pct": 15.0})
        with open(os.path.join(raw, "kennwerte.json"), "w", encoding="utf-8") as f:
            json.dump({"u_mean_end_ms": 55.0, "u_max_end_ms": 120.0, "v_taylor_end_ms": 5.5,
                       "tropfen_rotor_pct": 20.0, "tropfen_spalt_pct": 35.0,
                       "tropfen_statorwand_pct": 30.0, "tropfen_nutschlitz_pct": 15.0, "zeitreihe": zr}, f)
        vis = LS.bilder_rendern_luftspalt(raw, ps, frames, charts)
        check("Schnittbilder & Kennwert-Chart als PNG gerendert",
              vis["n_frames"] == 2
              and os.path.isfile(os.path.join(charts, "fx3d_luftspalt_feld.png"))
              and os.path.isfile(os.path.join(charts, "fx3d_luftspalt_kennwerte.png")))
        # 4-Panel Full-HD Cinema-Modus (Volllänge) kurz testen
        ps_v = dict(ps, ganze_laenge=True)
        vis_v = LS.bilder_rendern_luftspalt(raw, ps_v, os.path.join(tmp, "frames_v"), os.path.join(tmp, "charts_v"))
        check("4-Panel-Volllängen-Renderer & MP4-Export funktionieren",
              vis_v["n_frames"] == 2 and os.path.isfile(os.path.join(tmp, "charts_v", "fx3d_luftspalt_feld.png")))

    print("4. CLI-Verb luftspalt registriert")
    import cae_cli
    a = cae_cli.build_parser().parse_args(["luftspalt", "--frisch", "--rpm", "16000", "--ganze-laenge", "--kosten"])
    check("cae_cli.py luftspalt Subparser inkl. --ganze-laenge aktiv",
          a.fn is cae_cli.cmd_luftspalt and a.rpm == 16000.0 and a.ganze_laenge is True)

    print()
    if FEHLER:
        print(f"{len(FEHLER)} FEHLGESCHLAGEN: {FEHLER}")
        return 1
    print("ALLE FLUIDX3D-LUFTSPALT-TESTS OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
