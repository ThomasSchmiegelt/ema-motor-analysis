"""Geschlossene Auslegungsschleife mit Varianten-Recorder & Wirkungs-Gedächtnis.

Warum dieses Modul existiert
----------------------------
Im Benchmark (29.12.2026) wurden fast alle schnellen Zwischenversuche
(`rotor-check`, `dry-run`, `leistung`) nach dem Zug verworfen — nur die großen
`run analyse`-Endläufe landeten in `rechnungen.db`. Das Modell begann deshalb
in der nächsten Runde ohne messbares Gefühl, welche Stellschraube **hier**
wirklich wirkt.

Dieses Modul schließt den Kreis aus drei Bausteinen:

1. **Varianten-Recorder (`varianten.jsonl`):** JEDE geprüfte Variante — auch
   verworfene! — wird samt Parametern, Kennwerten, Tor-Status, Kosten-Proxy
   und `werkzeug_hash` im Projekt (`<pid>/varianten.jsonl`) UND im globalen
   Trainingsspeicher (`~/cae_projekte/_db/varianten.jsonl`) protokolliert.
2. **Wirkungs-Gedächtnis (`sensitivitaeten`):** Berechnet aus den bisher
   gespeicherten Varianten echte, gemessene `ΔParam → ΔKennwert`-Steigungen
   und gibt sie dem LLM als kompakte Tabelle zurück.
3. **Schleifen-Treiber (`lauf_schleife`):** Fährt schnelle Innenschleifen
   (~0,2–0,5 s je Variante, ohne FreeCAD/FEM) mit `muse-glimmer-1.5:ctx100k`
   (oder deterministischem Rückfall), bis alle Tore grün sind und das Ziel
   (`P_kW`, `T_Nm`, `rpm_max`) dicht getroffen ist.

Keine eigene Physik: gerechnet wird ausschließlich mit den vorhandenen Modulen
`ema_analysis`, `ema_saettigung`, `ema_magnetlast`, `ema_thermal`,
`ema_pipeline`, `ema_screen`, `ema_sicherheit` und `ema_werkzeugstand`.
"""
from __future__ import annotations

import copy
import csv
import json
import math
import os
import random
import re
import time
import urllib.error
import urllib.request

GLOBAL_DB_DIR = os.path.expanduser("~/cae_projekte/_db")
GLOBAL_VARIANTEN = os.path.join(GLOBAL_DB_DIR, "varianten.jsonl")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_MODEL = os.environ.get("CAE_LLM_MODEL", "muse-glimmer-1.5:ctx100k")

# Freier Suchraum für schnelle Optimierungsschleifen (abgeglichen mit SCHEMA).
SEARCH_BOUNDS = {
    "statorOD": (180.0, 480.0, float),
    "statorID": (120.0, 340.0, float),
    "airgap": (0.6, 2.0, float),
    "axialLen": (60.0, 560.0, float),
    "slotDepth": (12.0, 50.0, float),
    "slotWidthRatio": (0.20, 0.65, float),
    "shaftBoreD": (0.0, 180.0, float),
    "magWidth": (16.0, 60.0, float),
    "magThick": (3.0, 14.0, float),
    "magAngle": (90.0, 150.0, float),
    "skew_deg": (0.0, 15.0, float),
    "p": (2, 10, int),
    "slots": (12, 72, int),
}
SEARCH_ENUMS = {
    "magShape": ["v", "vv", "u", "spoke"],
    "windingType": ["hairpin", "rundraht"],
    "magnet": ["ndfeb_n35", "ndfeb_n42", "ndfeb_n50", "ndfeb_n42sh", "ndfeb_n42uh", "ndfeb_n35eh", "ndfeb_n42eh", "ndfeb_n42ah", "ndfeb_n38vh", "smco_32h", "ferrite"],
    "rotor_lam": ["steel_42crmo4", "m270_35a", "m400_50a"],
    "stator_lam": ["no20", "no27", "no30", "m250_35a", "m270_35a", "m400_50a", "m800_65a"],
    "cooling": ["water", "oil"],
}
# Nuten, die sinnvoll mit Polpaarzahlen harmonieren.
VALID_SLOTS = (12, 18, 24, 30, 36, 42, 48, 54, 60, 72)

CSV_COLUMNS = [
    "ts", "projekt", "werkzeug_hash", "quelle", "runde",
    "machineType", "p", "slots", "magShape", "windingType",
    "statorOD", "statorID", "rotorOD", "airgap", "shaftD", "shaftBoreD",
    "axialLen", "slotDepth", "slotWidthRatio", "magWidth",
    "magThick", "magAngle", "magnet", "rotor_lam", "stator_lam", "cooling",
    "rpm_from", "rpm_to", "rpm_burst", "load_nm",
    "B_gap_T", "Kt_Nm_per_A", "T_peak_Nm", "P_max_kW",
    "max_safe_rpm", "sf_ring", "magnet_steg_sf",
    "T_winding_C", "T_magnet_C", "T_magnet_limit_C",
    "saettigung_pct", "saettigung_engstelle", "P_total_W",
    "mass_g", "preis_rel_eur",
    "g_festigkeit", "g_berst", "g_steg", "g_magnet_t", "g_wicklung_t",
    "g_saettigung", "g_nut_passt", "g_demag", "g_ziel_p", "g_ziel_t",
    "n_gates_ok", "n_gates_total", "all_ok", "score", "error",
]


def _werkzeug_hash() -> str:
    try:
        import ema_werkzeugstand as W
        return str(W.stand().get("hash") or "")
    except Exception:
        return ""


def _clamp(v, lo, hi, typ):
    x = max(lo, min(hi, float(v)))
    return int(round(x)) if typ is int else round(x, 4)


def _snap_slots(slots: int, p: int) -> int:
    cands = [s for s in VALID_SLOTS if s >= 6 * p and s % 3 == 0]
    if not cands:
        cands = [s for s in VALID_SLOTS if s % 3 == 0]
    return min(cands, key=lambda s: abs(s - slots))


def _apply_cand(base_payload: dict, cand: dict, target: dict) -> dict:
    """Wendet einen Kandidaten-Parameterdict sauber auf eine Kopie des Payloads an."""
    p = copy.deepcopy(base_payload)
    g = p.setdefault("geom", {})
    p["rpm_from"] = float(target["rpm_basis"])
    p["rpm_to"] = float(target["rpm_max"])
    p["rpm_burst"] = float(target["rpm_burst"])
    p["load_nm"] = float(target["T_Nm"])

    for k, v in cand.items():
        if k == "airgap":
            continue  # wird unten konsistent auf rotorOD abgebildet
        if k in SEARCH_BOUNDS:
            lo, hi, typ = SEARCH_BOUNDS[k]
            vv = _clamp(v, lo, hi, typ)
            g[k] = vv
            if k == "axialLen":
                p["axial_len"] = vv
        elif k in SEARCH_ENUMS and v in SEARCH_ENUMS[k]:
            if k in ("magShape", "windingType"):
                g[k] = v
            else:
                p[k] = v

    # Bei hoher Berstdrehzahl bleibt der Rotorwerkstoff automatisch hochfest
    if float(target.get("rpm_burst") or 0.0) >= 16000.0:
        p["rotor_lam"] = "steel_42crmo4"

    # Geometrische Konsistenz sicherstellen (Luftspalt variabel 0.6..3.0 mm, Hohlwelle >=4 mm Wand)
    od = float(g.get("statorOD") or 300.0)
    sid = float(g.get("statorID") or 190.0)
    sid = max(100.0, min(sid, od - 40.0))
    gap = _clamp(cand.get("airgap", 0.7), 0.6, 2.0, float)
    g["statorOD"] = round(od, 2)
    g["statorID"] = round(sid, 2)
    g["rotorOD"] = round(sid - 2.0 * gap, 2)
    shaft_d = round(max(30.0, min(float(g.get("shaftD") or 60.0), sid * 0.42)), 2)
    g["shaftD"] = shaft_d
    # Hohlwelle explizit beruecksichtigen (min. 4 mm Wandstaerke -> shaftBoreD <= shaftD - 8)
    raw_bore = float(cand.get("shaftBoreD", g.get("shaftBoreD") or 0.0))
    g["shaftBoreD"] = round(max(0.0, min(raw_bore, max(0.0, shaft_d - 8.0))), 2)
    g.setdefault("windingType", "hairpin")
    max_sd = max(10.0, (od - sid) / 2.0 - 12.0)
    g["slotDepth"] = round(min(float(g.get("slotDepth") or 25.0), max_sd), 2)
    p["axial_len"] = float(g.get("axialLen") or p.get("axial_len") or 120.0)
    g["axialLen"] = p["axial_len"]
    g["p"] = int(g.get("p") or 4)
    g["slots"] = _snap_slots(int(g.get("slots") or 36), g["p"])
    if int(g.get("conductorsPerSlot") or 0) <= 0:
        g["conductorsPerSlot"] = 4
    # Pocket-Mode 'wand' bzw. 'position' sauber anpassen, damit magWidth passt
    if g.get("magShape") == "spoke":
        g["magWidth"] = round(min(float(g.get("magWidth") or 28.0), (g["rotorOD"] - g["shaftD"]) * 0.42), 2)
    else:
        g["magWidth"] = round(min(float(g.get("magWidth") or 30.0), g["rotorOD"] * math.pi / (2.2 * g["p"])), 2)
    return p


def _extract_params(payload: dict) -> dict:
    g = payload.get("geom") or {}
    return {
        "machineType": g.get("machineType", "pmsm"),
        "p": int(g.get("p") or 4),
        "slots": int(g.get("slots") or 36),
        "magShape": g.get("magShape", "v"),
        "windingType": g.get("windingType", "hairpin"),
        "statorOD": float(g.get("statorOD") or 280),
        "statorID": float(g.get("statorID") or 190),
        "rotorOD": float(g.get("rotorOD") or 188.6),
        "airgap": round((float(g.get("statorID") or 190) - float(g.get("rotorOD") or 188.6)) / 2.0, 3),
        "shaftD": float(g.get("shaftD") or 60),
        "shaftBoreD": float(g.get("shaftBoreD") or 0.0),
        "axialLen": float(g.get("axialLen") or payload.get("axial_len") or 120),
        "slotDepth": float(g.get("slotDepth") or 25),
        "slotWidthRatio": float(g.get("slotWidthRatio") or 0.5),
        "magWidth": float(g.get("magWidth") or 30),
        "magThick": float(g.get("magThick") or 6),
        "magAngle": float(g.get("magAngle") or 120),
        "magnet": payload.get("magnet", "ndfeb_n42"),
        "rotor_lam": payload.get("rotor_lam", "steel_42crmo4"),
        "stator_lam": payload.get("stator_lam", "m270_35a"),
        "cooling": payload.get("cooling", "water"),
        "rpm_from": float(payload.get("rpm_from") or 5500),
        "rpm_to": float(payload.get("rpm_to") or 20000),
        "rpm_burst": float(payload.get("rpm_burst") or 20000),
        "load_nm": float(payload.get("load_nm") or 350),
    }


def bewerte_variante(
    payload: dict,
    target: dict,
    *,
    projekt: str = "",
    quelle: str = "schleife",
    runde: int = 0,
    w_hash: str = "",
) -> dict:
    """Schnelle (~0,2–0,5 s) Bewertung ohne FreeCAD/FEM inkl. aller Tore & Kosten-Proxy."""
    import ema_analysis as EA
    import ema_magnetlast as ML
    import ema_pipeline as P
    import ema_saettigung as ES
    import ema_screen as SC
    import ema_thermal as TH
    import ema_wicklung as WK

    params = _extract_params(payload)
    geom = payload["geom"]
    axial = params["axialLen"]
    rpm_basis = float(target["rpm_basis"])
    rpm_max = float(target["rpm_max"])
    rpm_burst = float(target["rpm_burst"])
    T_target = float(target["T_Nm"])
    P_target = float(target["P_kW"])
    T_amb = float(payload.get("T_ambient") or 25.0)

    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "projekt": projekt,
        "werkzeug_hash": w_hash or _werkzeug_hash(),
        "quelle": quelle,
        "runde": runde,
        "params": params,
        "metrics": {},
        "gates": {},
        "n_gates_ok": 0,
        "n_gates_total": 0,
        "all_ok": False,
        "score": -1e9,
        "error": "",
    }
    try:
        mat = P.LAMINATES.get(params["rotor_lam"], P.LAMINATES["m270_35a"])
        st_mat = P.LAMINATES.get(params["stator_lam"], P.LAMINATES["m270_35a"])
        hp_mat = P.HAIRPIN_MATS.get(payload.get("hairpin_mat", "cu_etp"), P.HAIRPIN_MATS["cu_etp"])
        mag = P.MAGNETS.get(params["magnet"], P.MAGNETS["ndfeb_n42"])

        _old_br, _old_mu = EA.Br_NdFeB, EA.MU_R_MAG
        try:
            EA.Br_NdFeB = mag["Br"]
            EA.MU_R_MAG = mag["mu_r"]
            b_gap = float(EA._analytical_Bgap(geom))
            perf = EA.compute_performance(geom, b_gap, rpm=rpm_basis, axial_mm=axial)
            iq, id_ = EA.estimate_dq_currents(
                geom, rpm_basis, T_target, b_gap_t=b_gap, rpm_base=rpm_basis
            )
            adv = EA.compute_advanced_em(
                geom, perf, axial, rpm_basis, rpm_max, T_target, mag=mag
            )
            env = EA.power_envelope(geom, adv, rpm_max, T_rated_Nm=T_target)
        finally:
            EA.Br_NdFeB, EA.MU_R_MAG = _old_br, _old_mu

        # Spitzenmoment / -leistung aus der analytischen Huellkurve
        p_max_kw = float(env.get("P_max_kW") or 0.0)
        t_peak_nm = float(env.get("T_peak_max_Nm") or 0.0)
        if p_max_kw <= 0 and t_peak_nm > 0:
            p_max_kw = t_peak_nm * (2 * math.pi * rpm_basis / 60.0) / 1000.0

        # Saettigung (Flusserhaltung, aufloesungsunabhaengig!)
        sa = ES.bewerten(geom, axial, b_gap, iq, id_, params["stator_lam"])
        sat_pct = float(sa.get("ausnutzung", 0.0)) * 100.0
        sat_eng = str(sa.get("engstelle") or "")

        # Thermik (stationaeres 6-Knoten-Netzwerk am Nennpunkt = P_target @ rpm_max)
        T_cont_hi = P_target * 1000.0 / max(1.0, 2 * math.pi * rpm_max / 60.0)
        iq_t, id_t = EA.estimate_dq_currents(
            geom, rpm_max, T_cont_hi, b_gap_t=b_gap, rpm_base=rpm_basis
        )
        losses = TH.compute_losses(geom, axial, rpm_max, iq_t, id_t, perf, mat, st_mat, hp_mat, mag)
        G = TH.conductances(geom, axial, params["cooling"], rpm_max)
        Tn = TH.solve_steady(G, losses, T_amb)
        caps = TH.compute_capacities(geom, axial, mat, st_mat, hp_mat, mag)
        masses = caps.get("_masses_g") or {}
        mass_g = float(sum(float(v) for v in masses.values() if isinstance(v, (int, float))))

        # Preis-Proxy (relativer Werkstoffpreis EUR aus ema_screen)
        preis_eur = (
            float(masses.get("magnet", 0)) / 1000.0 * SC.preis(payload, "magnet")
            + float(masses.get("winding", masses.get("copper", 0))) / 1000.0 * SC.preis(payload, "kupfer")
            + float(masses.get("rotor", 0)) / 1000.0 * SC.preis(payload, "stahl_rotor")
            + float(masses.get("stator", 0)) / 1000.0 * SC.preis(payload, "stahl_stator")
            + float(masses.get("shaft", 0)) / 1000.0 * SC.preis(payload, "stahl_welle")
        )

        # Struktur-Vorcheck (Ring x Kt) + Magnetsteg-Vorcheck bei Berstdrehzahl
        sw = P._struct_sweep(geom, mat, [rpm_basis, 12000, 16000, rpm_max, rpm_burst])
        sf_burst = float(sw[-1]["safety_factor"]) if sw else 0.0
        max_safe = max((float(x["rpm"]) for x in sw if x["safety_factor"] >= 1.5), default=0.0)
        try:
            steg_d = ML.stegspannung(geom, mat, rpm_burst, axial, magnet_code=params["magnet"])
            steg_sf = float(steg_d.get("sf_ueberlagert") or 0.0) if steg_d.get("steg_traegt") else 99.0
        except Exception:
            steg_sf = 0.0

        t_mag_lim = float(mag["T_op_max"])
        t_wind = float(Tn["T_winding"])
        t_mag = float(Tn["T_magnet"])

        metrics = {
            "B_gap_T": round(b_gap, 4),
            "Kt_Nm_per_A": round(float(perf.get("Kt_Nm_per_A") or 0.0), 4),
            "T_peak_Nm": round(t_peak_nm, 2),
            "P_max_kW": round(p_max_kw, 2),
            "max_safe_rpm": round(max_safe, 0),
            "sf_ring": round(sf_burst, 3),
            "magnet_steg_sf": round(steg_sf, 3),
            "T_winding_C": round(t_wind, 1),
            "T_magnet_C": round(t_mag, 1),
            "T_magnet_limit_C": t_mag_lim,
            "saettigung_pct": round(sat_pct, 1),
            "saettigung_engstelle": sat_eng,
            "P_total_W": round(float(losses.get("P_total") or 0.0), 1),
            "mass_g": round(mass_g, 0),
            "preis_rel_eur": round(preis_eur, 1),
        }
        # Nut-Passung pruefen (wie in der echten Pipeline — kein unbaubarer Hairpin!)
        try:
            nut = WK.nutgeometrie(geom)
            nut_passt = bool(nut.get("passt", True))
        except Exception:
            nut_passt = False

        # Entmagnetisierungs-Check bei berechneter Magnettemperatur (+ -40 °C für Ferrit)
        try:
            _adv_t = EA.compute_advanced_em(
                geom, perf, axial, rpm_basis, rpm_max, T_target, mag=mag, magnet_temp_C=t_mag
            )
            demag_ok = not bool((_adv_t.get("demag") or {}).get("risk", False))
            demag_margin_t = float((_adv_t.get("demag") or {}).get("margin_T", 0.0))
        except Exception:
            demag_ok = True
            demag_margin_t = 0.0
        metrics["demag_margin_T"] = round(demag_margin_t, 3)

        gates = {
            "g_festigkeit": sf_burst >= 1.5,
            "g_berst": max_safe >= rpm_burst,
            "g_steg": steg_sf >= 1.5,
            "g_magnet_t": t_mag <= t_mag_lim,
            "g_wicklung_t": t_wind <= 180.0,
            "g_saettigung": sat_pct <= 100.0,
            "g_nut_passt": nut_passt,
            "g_demag": demag_ok,
            "g_ziel_p": p_max_kw >= P_target * 0.95,
            "g_ziel_t": t_peak_nm >= T_target * 0.95,
        }
        n_ok = sum(1 for v in gates.values() if v)
        n_tot = len(gates)

        # Glatte Straffunktion (je kleiner der Abstand zu Ziel & Toren, desto hoeher der Score)
        pen = 0.0
        if not nut_passt:
            pen += 90.0
        if not demag_ok:
            pen += 80.0
        if sf_burst < 1.5:
            pen += 120.0 * (1.5 - sf_burst)
        if steg_sf < 1.5:
            pen += 100.0 * (1.5 - steg_sf)
        if t_mag > t_mag_lim:
            pen += 2.5 * (t_mag - t_mag_lim)
        if t_wind > 180.0:
            pen += 1.5 * (t_wind - 180.0)
        if sat_pct > 100.0:
            pen += 0.8 * (sat_pct - 100.0)
        # Zielnaehe (Ueberdimensionierung nur leicht bestrafen -> kompakt & guenstig!)
        pen += 80.0 * max(0.0, (P_target - p_max_kw) / max(1.0, P_target))
        pen += 12.0 * max(0.0, (p_max_kw - P_target) / max(1.0, P_target))
        pen += 80.0 * max(0.0, (T_target - t_peak_nm) / max(1.0, T_target))
        pen += 10.0 * max(0.0, (t_peak_nm - T_target) / max(1.0, T_target))
        # Leichtbau & Kosten (staerkere Masse-Gewichtung gegen 300-kg-Loesungen!)
        pen += 0.90 * (mass_g / 1000.0)
        pen += 0.04 * preis_eur

        rec["metrics"] = metrics
        rec["gates"] = gates
        rec["n_gates_ok"] = n_ok
        rec["n_gates_total"] = n_tot
        rec["all_ok"] = (n_ok == n_tot)
        rec["score"] = round(100.0 * n_ok - pen, 2)
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {e}"[:200]
    return rec


def speichere_variante(rec: dict, pdir: str = "") -> None:
    """Schreibt jede Variante (auch verworfene!) in den globalen & projektlokalen Speicher."""
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    try:
        os.makedirs(GLOBAL_DB_DIR, exist_ok=True)
        with open(GLOBAL_VARIANTEN, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass
    if pdir and os.path.isdir(pdir):
        try:
            with open(os.path.join(pdir, "varianten.jsonl"), "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


def lade_varianten(pfad: str) -> list[dict]:
    if not pfad or not os.path.isfile(pfad):
        return []
    out = []
    with open(pfad, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def exportiere_csv(jsonl_pfad: str, csv_pfad: str) -> int:
    """Exportiert varianten.jsonl als flache Trainings-CSV."""
    recs = lade_varianten(jsonl_pfad)
    os.makedirs(os.path.dirname(csv_pfad) or ".", exist_ok=True)
    with open(csv_pfad, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for r in recs:
            p = r.get("params") or {}
            m = r.get("metrics") or {}
            g = r.get("gates") or {}
            row = {
                "ts": r.get("ts"), "projekt": r.get("projekt"),
                "werkzeug_hash": r.get("werkzeug_hash"), "quelle": r.get("quelle"),
                "runde": r.get("runde"), "n_gates_ok": r.get("n_gates_ok"),
                "n_gates_total": r.get("n_gates_total"), "all_ok": r.get("all_ok"),
                "score": r.get("score"), "error": r.get("error", ""),
            }
            row.update({k: p.get(k) for k in p if k in CSV_COLUMNS})
            row.update({k: m.get(k) for k in m if k in CSV_COLUMNS})
            row.update({k: g.get(k) for k in g if k in CSV_COLUMNS})
            w.writerow(row)
    return len(recs)


def sensitivitaeten(varianten: list[dict], max_zeilen: int = 8) -> list[str]:
    """Misst echte ΔParam → ΔKennwert-Wirkungen aus den bereits gerechneten Varianten."""
    gueltig = [v for v in varianten if not v.get("error") and v.get("metrics")]
    if len(gueltig) < 3:
        return []
    key_metrics = [
        ("saettigung_pct", "Sätt%", 1.0),
        ("P_max_kW", "P_kW", 1.0),
        ("T_peak_Nm", "T_Nm", 1.0),
        ("T_magnet_C", "T_mag°C", 1.0),
        ("magnet_steg_sf", "StegSF", 0.05),
        ("mass_g", "m_kg", 1000.0),
    ]
    zeilen = []
    # 1) Numerische Parameter: einfache Korrelation / lineare Steigung über echte Stichproben
    for pk in ("statorOD", "axialLen", "slotWidthRatio", "slotDepth", "magWidth", "magThick", "p", "slots"):
        xs = [float((v["params"] or {}).get(pk, 0)) for v in gueltig]
        x_mean = sum(xs) / len(xs)
        var_x = sum((x - x_mean) ** 2 for x in xs)
        if var_x < 1e-6:
            continue
        step = 0.05 if pk == "slotWidthRatio" else (1.0 if pk in ("p", "magThick") else (6.0 if pk == "slots" else 20.0))
        effects = []
        for mk, label, scale in key_metrics:
            ys = [float((v["metrics"] or {}).get(mk, 0)) / scale for v in gueltig]
            y_mean = sum(ys) / len(ys)
            cov = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
            slope = cov / var_x
            delta = slope * step
            var_y = sum((y - y_mean) ** 2 for y in ys)
            r = cov / math.sqrt(var_x * var_y) if var_y > 1e-9 else 0.0
            if abs(r) >= 0.35 and abs(delta) >= 0.05:
                effects.append((abs(r), f"{label} {delta:+.1f}"))
        if effects:
            effects.sort(reverse=True)
            eff_txt = ", ".join(t for _, t in effects[:3])
            zeilen.append(f"  {pk} {step:+g} → {eff_txt}")
    return zeilen[:max_zeilen]


def _kurz_zeile(r: dict) -> str:
    p, m, g = r["params"], r["metrics"], r["gates"]
    if r.get("error"):
        return f"FEHLER: {r['error']}"
    offen = [k[2:] for k, ok in g.items() if not ok]
    return (
        f"score={r['score']:6.1f} [{r['n_gates_ok']}/{r['n_gates_total']}] "
        f"{p['magShape']} p={p['p']} Q={p['slots']} OD={p['statorOD']:.0f} ID={p['statorID']:.0f} "
        f"L={p['axialLen']:.0f} swr={p['slotWidthRatio']:.2f} sd={p['slotDepth']:.0f} "
        f"mw={p['magWidth']:.0f} mt={p['magThick']:.1f} {p['magnet']} {p['rotor_lam']} {p['cooling']} | "
        f"P={m['P_max_kW']:.0f}kW T={m['T_peak_Nm']:.0f}Nm m={m['mass_g']/1000:.1f}kg "
        f"SF={m['sf_ring']:.2f} Steg={m['magnet_steg_sf']:.2f} "
        f"Tm={m['T_magnet_C']:.0f}/{m['T_magnet_limit_C']:.0f}C Tw={m['T_winding_C']:.0f}C "
        f"Sätt={m['saettigung_pct']:.0f}% | offen: {','.join(offen) or 'KEINE'}"
    )


def _ollama_vorschlaege(
    model: str,
    target: dict,
    history: list[dict],
    sens: list[str],
    n: int,
) -> list[dict]:
    """Fragt muse-glimmer (oder konfiguriertes Modell) nach n gezielten neuen Varianten."""
    top = sorted([h for h in history if not h.get("error")], key=lambda r: r["score"], reverse=True)[:5]
    recent = history[-5:]
    prompt = (
        f"Du optimierst einen kompakten, guenstigen E-Motor in einer schnellen Schleife.\n"
        f"ZIEL: P_max≈{target['P_kW']} kW, T_peak≈{target['T_Nm']} Nm, "
        f"n_basis={target['rpm_basis']} 1/min, n_max={target['rpm_max']} 1/min, "
        f"Berst={target['rpm_burst']} 1/min.\n"
        f"HARTE TORE: festigkeit SF>=1.5, berst>={target['rpm_burst']}, steg>=1.5, "
        f"magnet_t<=Limit (ndfeb_n35/n42/n50: 80C, ndfeb_n42sh: 150C, ndfeb_n42uh: 180C, "
        f"ndfeb_n35eh: 200C, ferrite: 250C), wicklung_t<=180C, saettigung<=100%.\n\n"
        f"GEMESSENE WIRKUNGEN aus bisherigen Varianten:\n"
        + ("\n".join(sens) if sens else "  (noch zu wenige Varianten)") + "\n\n"
        f"BESTE BISHERIGE VARIANTEN:\n"
        + "\n".join(f"  - {_kurz_zeile(r)}" for r in top) + "\n\n"
        f"ZULETZT GETESTET:\n"
        + "\n".join(f"  - {_kurz_zeile(r)}" for r in recent) + "\n\n"
        f"Schlage genau {n} VERSCHIEDENE, GEZIELTE neue Kandidaten als JSON-Array vor "
        f"(NUR das JSON-Array, kein Text davor/danach!). Erlaubte Keys:\n"
        f"statorOD (180..480), statorID (120..340), airgap (0.6..2.0), axialLen (60..560), "
        f"slotDepth (12..50), slotWidthRatio (0.20..0.65), shaftBoreD (0..180, Hohlwelle spart Gewicht!), "
        f"magWidth (16..60), magThick (3..14), magAngle (90..150), "
        f"p (2..10), slots (12,18,24,30,36,42,48,54,60,72), "
        f"magShape (v|vv|u|spoke), windingType (hairpin|rundraht), "
        f"magnet (ndfeb_n35|ndfeb_n42|ndfeb_n50|ndfeb_n42sh|ndfeb_n42uh|ndfeb_n35eh|ferrite), "
        f"rotor_lam ({'steel_42crmo4' if float(target.get('rpm_burst') or 0) >= 16000 else 'steel_42crmo4|m270_35a|m400_50a'}), "
        f"stator_lam (m250_35a|m270_35a|m400_50a|m800_65a), cooling (water|oil).\n"
        f"Physik-Hinweis: Leichtbau-Optima (<100 kg, alle 9 Tore gruen) entstehen mit "
        f"groesserem Luftspalt (airgap 1.2..2.0 mm gegen Ankerrueckwirkung/Saettigung!), "
        f"Hohlwelle (shaftBoreD ~40..48 mm bei shaftD=60 mm), rundraht bei schmalen Nuten "
        f"und Ferrit oder N35EH; bei >=16000 1/min muss statorID <= ~225 mm bleiben (SF>=1.5)."
    )
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        "options": {"temperature": 0.45, "num_predict": 1200},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/chat", data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.loads(r.read().decode("utf-8"))
        txt = ((d.get("message") or {}).get("content") or "").strip()
        m = re.search(r"\[[\s\S]*\]", txt)
        if not m:
            return []
        arr = json.loads(m.group(0))
        return [x for x in arr if isinstance(x, dict)][:n]
    except Exception:
        return []


def _heuristik_mutation(best: dict, n: int, rng: random.Random) -> list[dict]:
    """Deterministischer Rueckfall: gezielte Mutationen an den aktuell verletzten Toren."""
    out = []
    bp = best.get("params") or {}
    bm = best.get("metrics") or {}
    bg = best.get("gates") or {}
    for _ in range(n):
        c = dict(bp)
        if not bg.get("g_nut_passt", True):
            c["windingType"] = "rundraht"
            c["slotWidthRatio"] = min(0.50, float(c.get("slotWidthRatio", 0.30)) + rng.uniform(0.04, 0.10))
        if not bg.get("g_saettigung", True):
            c["airgap"] = min(2.0, float(c.get("airgap", 1.2)) + rng.uniform(0.2, 0.5))
            c["slotWidthRatio"] = max(0.20, float(c.get("slotWidthRatio", 0.35)) - rng.uniform(0.03, 0.06))
            c["axialLen"] = min(560.0, float(c.get("axialLen", 220)) + rng.choice([20, 40, 60]))
            c["p"] = max(6, min(8, int(c.get("p", 6)) + rng.choice([0, 1])))
            c["slots"] = _snap_slots(6 * c["p"], c["p"])
            c["stator_lam"] = rng.choice(["m250_35a", "m270_35a"])
        if not bg.get("g_magnet_t", True):
            c["magnet"] = rng.choice(["ndfeb_n42uh", "ndfeb_n35eh", "ndfeb_n42sh"])
            c["magWidth"] = max(16.0, float(c.get("magWidth", 24)) - rng.choice([0, 2, 4]))
            c["cooling"] = "oil"
        if not bg.get("g_steg", True) or not bg.get("g_berst", True) or not bg.get("g_festigkeit", True):
            c["rotor_lam"] = "steel_42crmo4"
            c["magThick"] = max(3.0, float(c.get("magThick", 5.0)) - rng.uniform(0.5, 1.5))
            c["statorID"] = max(120.0, float(c.get("statorID", 190)) - rng.choice([0, 10, 20]))
        if not bg.get("g_ziel_p", True) or not bg.get("g_ziel_t", True):
            c["axialLen"] = min(560.0, float(c.get("axialLen", 240)) + rng.choice([25, 45, 70]))
            c["magWidth"] = min(60.0, float(c.get("magWidth", 24)) + rng.choice([2, 5]))
        # Kleine zufaellige Variation gegen Plateaus (und leicht kompakter bei bereits gruenen Toren)
        if all(bg.values()):
            c["axialLen"] = max(200.0, float(c.get("axialLen", 400)) - rng.choice([15, 30, 45]))
        c["slotDepth"] = float(c.get("slotDepth", 24)) + rng.choice([-3, 0, 3])
        c["p"] = max(3, min(8, int(c.get("p", 5)) + rng.choice([-1, 0, 1])))
        c["slots"] = _snap_slots(int(c.get("slots", 36)) + rng.choice([-6, 0, 6]), c["p"])
        out.append(c)
    return out


def lauf_schleife(
    base_payload: dict,
    target: dict,
    *,
    pid: str = "",
    pdir: str = "",
    runden: int = 8,
    batch: int = 4,
    model: str = DEFAULT_MODEL,
    ohne_llm: bool = False,
    melde=None,
) -> dict:
    """Fuehrt die geschlossene Schleife aus und speichert JEDE Variante."""
    say = melde or (lambda t: print(t, flush=True))
    w_hash = _werkzeug_hash()
    rng = random.Random(42)

    # Start-Seeds (Leichtbau-Spektrum: Hohlwelle, variabler Luftspalt, rundraht-tauglich, Ferrit + N35EH/UH)
    seeds = [
        {"magShape": "vv",    "windingType": "rundraht", "p": 8, "slots": 48, "statorOD": 260, "statorID": 190, "airgap": 1.8, "shaftBoreD": 42, "axialLen": 220, "slotWidthRatio": 0.41, "slotDepth": 15.2, "magWidth": 32, "magThick": 3, "magnet": "ferrite",     "rotor_lam": "steel_42crmo4", "stator_lam": "m270_35a", "cooling": "oil"},
        {"magShape": "spoke", "windingType": "rundraht", "p": 8, "slots": 54, "statorOD": 230, "statorID": 160, "airgap": 2.0, "shaftBoreD": 42, "axialLen": 320, "slotWidthRatio": 0.36, "slotDepth": 17.8, "magWidth": 26, "magThick": 5, "magnet": "ferrite",     "rotor_lam": "steel_42crmo4", "stator_lam": "m250_35a", "cooling": "oil"},
        {"magShape": "v",     "windingType": "rundraht", "p": 7, "slots": 42, "statorOD": 260, "statorID": 190, "airgap": 2.0, "shaftBoreD": 42, "axialLen": 240, "slotWidthRatio": 0.34, "slotDepth": 17.0, "magWidth": 22, "magThick": 3, "magnet": "ndfeb_n35eh", "rotor_lam": "steel_42crmo4", "stator_lam": "m270_35a", "cooling": "oil"},
        {"magShape": "u",     "windingType": "hairpin",  "p": 6, "slots": 36, "statorOD": 300, "statorID": 200, "airgap": 2.0, "shaftBoreD": 42, "axialLen": 240, "slotWidthRatio": 0.32, "slotDepth": 24.0, "magWidth": 24, "magThick": 4, "magnet": "ndfeb_n35eh", "rotor_lam": "steel_42crmo4", "stator_lam": "m250_35a", "cooling": "oil"},
    ]

    history: list[dict] = []
    say(f"Starte Schleife ({runden} Runden x {batch}, Modell={'heuristik' if ohne_llm else model})")
    say(f"Ziel: {target['P_kW']} kW | {target['T_Nm']} Nm | {target['rpm_max']} 1/min (Berst {target['rpm_burst']})")

    for i, sc in enumerate(seeds[:max(2, batch)]):
        pay = _apply_cand(base_payload, sc, target)
        rec = bewerte_variante(pay, target, projekt=pid, quelle="seed", runde=0, w_hash=w_hash)
        speichere_variante(rec, pdir)
        history.append(rec)
        say(f"  [Seed {i+1}] {_kurz_zeile(rec)}")

    best = max(history, key=lambda r: r["score"])
    for r_idx in range(1, runden + 1):
        sens = sensitivitaeten(history)
        cands = [] if ohne_llm else _ollama_vorschlaege(model, target, history, sens, batch)
        quelle = f"llm:{model}"
        if not cands:
            cands = _heuristik_mutation(best, batch, rng)
            quelle = "heuristik"
        elif len(cands) < batch:
            cands += _heuristik_mutation(best, batch - len(cands), rng)

        say(f"\n— Runde {r_idx}/{runden} ({quelle}) —")
        if sens:
            say("  Gemessene Wirkungen: " + " | ".join(s.strip() for s in sens[:4]))
        for c in cands:
            pay = _apply_cand(base_payload, c, target)
            rec = bewerte_variante(pay, target, projekt=pid, quelle=quelle, runde=r_idx, w_hash=w_hash)
            speichere_variante(rec, pdir)
            history.append(rec)
            say(f"  {_kurz_zeile(rec)}")
            if rec["score"] > best["score"]:
                best = rec
                say(f"    ↳ NEUER BESTER: score={best['score']:.1f} [{best['n_gates_ok']}/{best['n_gates_total']}]")

        if best.get("all_ok") and r_idx >= 2:
            say(f"\n✓ ALLE {best['n_gates_total']} TORE GRUEN erreicht in Runde {r_idx}!")
            break

    sens_final = sensitivitaeten(history)
    csv_pfad = ""
    if pdir and os.path.isdir(pdir):
        csv_pfad = os.path.join(pdir, "varianten.csv")
        exportiere_csv(os.path.join(pdir, "varianten.jsonl"), csv_pfad)

    best_params = best.get("params") or {}
    set_flags = " ".join(
        f"--set {k}={best_params[k]}"
        for k in ("p", "slots", "magShape", "windingType", "statorOD", "statorID",
                  "rotorOD", "shaftBoreD", "axialLen",
                  "slotDepth", "slotWidthRatio", "magWidth", "magThick", "magAngle",
                  "magnet", "rotor_lam", "stator_lam", "cooling",
                  "rpm_from", "rpm_to", "rpm_burst", "load_nm")
        if k in best_params
    )
    return {
        "ok": True,
        "all_ok": bool(best.get("all_ok")),
        "n_varianten": len(history),
        "best": best,
        "sensitivitaeten": sens_final,
        "csv_pfad": csv_pfad,
        "global_varianten": GLOBAL_VARIANTEN,
        "empfohlener_lauf": f"cae_cli.py run analyse --frisch --projekt {pid or '<pid>'} --guete entwurf {set_flags} --wait",
    }
