#!/usr/bin/env python3
"""Sammel-Testläufer für alle Offline-Tests unter cae_orchestrator/test_*.py.

Beispiele:
    python3 run_tests.py                       # alle Offline-Tests
    python3 run_tests.py --kern                # Kern-Suite (LLM, Modelle, Gremium, Oberfläche, CLI)
    python3 run_tests.py experten llm modelle  # Teilstrings als Filter
    python3 run_tests.py --timeout 90          # Timeout je Datei (s)
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
import time

HIER = os.path.dirname(os.path.abspath(__file__))

# Schnelle Kern-Suite für Berichte, Modelle, Gremium, Oberfläche, Werkzeugstand & CLI.
KERN_TESTS = [
    "test_experten_gremium.py",
    "test_sketch_bridge.py",
    "test_wissensgraph.py",
    "test_vkn.py",
    "test_fluidx3d_luftspalt.py",
    "test_llm.py",
    "test_modelle.py",
    "test_modellwahl.py",
    "test_oberflaeche.py",
    "test_werkzeugstand.py",
    "test_bericht.py",
    "test_berichtvorlage.py",
    "test_chat_werkzeuge.py",
    "test_cae_cli.py",
]


def _auswaehlen(filter_woerter: list[str], kern: bool) -> list[str]:
    alle = sorted(os.path.basename(p) for p in glob.glob(os.path.join(HIER, "test_*.py")))
    if kern:
        basis = [t for t in KERN_TESTS if t in alle]
    else:
        basis = alle
    if not filter_woerter:
        return basis
    fw = [w.lower() for w in filter_woerter]
    return [t for t in basis if any(w in t.lower() for w in fw)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sammel-Testläufer für cae_orchestrator")
    ap.add_argument("filter", nargs="*", help="optionale Teilstrings für Dateinamen")
    ap.add_argument("--kern", action="store_true",
                    help="nur die schnelle Kern-Suite (Modelle, Gremium, UI, CLI, Werkzeugstand)")
    ap.add_argument("--timeout", type=int, default=120,
                    help="Timeout pro Testdatei in Sekunden (Standard: 120)")
    ap.add_argument("--bail", action="store_true",
                    help="beim ersten Fehlschlag sofort abbrechen")
    args = ap.parse_args(argv)

    dateien = _auswaehlen(args.filter, args.kern)
    if not dateien:
        print("Keine passenden Testdateien gefunden.", file=sys.stderr)
        return 2

    t_ges = time.time()
    ok, fail, timed_out = [], [], []
    for name in dateien:
        t0 = time.time()
        try:
            proc = subprocess.run(
                [sys.executable, name],
                cwd=HIER,
                capture_output=True,
                text=True,
                timeout=args.timeout,
            )
            dt = time.time() - t0
            if proc.returncode == 0:
                ok.append((name, dt))
                print(f"  ✓ {name:<36} ({dt:4.1f} s)")
            else:
                fail.append((name, dt, proc.returncode, proc.stdout, proc.stderr))
                print(f"  ✗ {name:<36} (Exit {proc.returncode}, {dt:4.1f} s)")
                tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()[-8:]
                for line in tail:
                    print(f"      {line}")
                if args.bail:
                    break
        except subprocess.TimeoutExpired:
            dt = time.time() - t0
            timed_out.append((name, dt))
            print(f"  ⏱ {name:<36} (Timeout nach {args.timeout} s)")
            if args.bail:
                break

    ges = time.time() - t_ges
    print("=" * 64)
    print(f"{len(ok)} bestanden, {len(fail)} fehlgeschlagen, {len(timed_out)} Timeout "
          f"(von {len(dateien)}, {ges:.1f} s)")
    return 0 if (not fail and not timed_out) else 1


if __name__ == "__main__":
    sys.exit(main())
