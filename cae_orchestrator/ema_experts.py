"""Agentic multi-expert evaluation for E-machine analysis results.

Each expert receives a focused slice of results.json and returns a German
technical assessment as markdown text. Experts run sequentially (same Ollama
instance) and their outputs are later assembled into the full report.
"""

from __future__ import annotations
import json, math, os, re, urllib.request
from typing import Any, Callable

import ema_llm as _llm

from ema_topology import TOPOLOGY_LABELS
from ema_report import DEFAULT_MODEL, DEFAULT_NUM_CTX, DEFAULT_NUM_PREDICT


OLLAMA_URL   = "http://localhost:11434"
# Die Experten duerfen ein eigenes Modell bekommen (CAE_EXPERT_MODEL, etwa ein
# kleineres fuer die sechs sequentiellen Laeufe); ohne das ist es dasselbe wie fuer
# den Bericht. Der Import ist zyklusfrei: ema_report laedt ema_experts erst in der
# Funktion, nicht auf Modulebene.
EXPERT_MODEL = os.environ.get("CAE_EXPERT_MODEL") or DEFAULT_MODEL


# ── Paragraph normaliser (same logic as ema_report._normalize_paragraphs) ───

def _normalize_text(text: str) -> str:
    """Join lines the LLM broke mid-paragraph into proper prose paragraphs."""
    def _is_structural(line: str) -> bool:
        s = line.strip()
        return (s == ""
                or s.startswith("#")
                or bool(re.match(r"^\s*[-*+]|\s*\d+\.", line))
                or s.startswith("!["))

    def _one_pass(t: str) -> tuple[str, bool]:
        lines = t.split("\n")
        out: list[str] = []
        changed = False
        i = 0
        while i < len(lines):
            line = lines[i]
            if (not _is_structural(line)
                    and not line.rstrip().endswith((".", "!", "?", ":", ";"))
                    and i + 1 < len(lines)):
                nxt = lines[i + 1]
                if nxt.strip() and not _is_structural(nxt):
                    out.append(line.rstrip() + " " + nxt.lstrip())
                    changed = True
                    i += 2
                    continue
            out.append(line)
            i += 1
        return "\n".join(out), changed

    for _ in range(20):
        text, changed = _one_pass(text)
        if not changed:
            break
    return text


# ── Image mapping: expert key → ordered list of img_map keys ────────────────

_EXPERT_IMAGES: dict[str, list[str]] = {
    "em_feld":    ["airgap", "em_field", "em_field_load"],
    "kennlinien": ["em_curve"],
    "luftspalt":  ["airgap"],
    "em3d":       ["em3d_airgap_2d3d", "em3d_endeffect", "em3d_field3d",
                   "em3d_slice_mid", "em3d_model_iso"],
    "festigkeit": ["structural", "deformation"],
    "temperatur": ["thermal"],
    "kuehlung":   ["cfd_wetting", "oil_coverage", "oil_wetting", "oil_droplets"],
    "fahrzyklus": ["drivecycle", "drivecycle_vollast", "drivecycle_anhaenger"],
}


# ── LLM call ────────────────────────────────────────────────────────────────

def _call(prompt: str, model: str | None = None, timeout: int = 300) -> str:
    ziel_modell = model or os.environ.get("CAE_EXPERT_MODEL") or DEFAULT_MODEL
    body = json.dumps({
        "model":  ziel_modell,
        "prompt": prompt,
        "stream": False,
        "think":  False,          # s. ema_report.call_ollama
        "options": {
            "temperature": 0.3,
            "num_predict": DEFAULT_NUM_PREDICT,
            "num_ctx":     DEFAULT_NUM_CTX,
        },
    }).encode()
    # EINE Stelle fuer alle sechs Anlaufstellen (`ema_llm`): lokal geht der Rumpf
    # UNVERAENDERT weiter -- Byte fuer Byte dieselbe Anfrage wie vorher --, ein
    # API-Anbieter aus dem Katalog wird uebersetzt. Der Rumpf oben bleibt
    # absichtlich unangetastet: haette jeder Aufrufer eine neue Schnittstelle
    # bekommen, waere jede der sechs Stellen eine eigene Gelegenheit gewesen,
    # das lokale Verhalten zu verschieben.
    resp = _llm.senden(json.loads(body), "generate",
                       base_url="", timeout=timeout)
    raw = resp.get("response", "").strip() or resp.get("thinking", "").strip()
    # Strip <think> blocks (Qwen3 style)
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    # Strip inline thinking preambles that some model variants write without tags.
    # Detect the end of the thinking block: look for the first paragraph that
    # starts like an actual German technical sentence (starts with a capital letter
    # or a bullet) after a blank line that follows known thinking markers.
    preamble_markers = (
        "Here's a thinking process",
        "Here is a thinking process",
        "Let me analyze",
        "Let me think",
        "Okay, let me",
        "Alright, let",
        "**Analyze User Input",
        "**Analysis:**",
    )
    lower = raw.lower()
    for marker in preamble_markers:
        if marker.lower() in lower:
            # Find the last blank line before a paragraph that starts with a capital
            # German letter or a bullet — that is where the actual answer begins.
            paragraphs = re.split(r"\n{2,}", raw)
            # Drop leading paragraphs that look like English thinking
            answer_parts: list[str] = []
            in_answer = False
            for para in paragraphs:
                first = para.lstrip()
                is_german_start = (
                    bool(re.match(r"^[A-ZÄÖÜ]", first))
                    and not re.match(r"^(Here|Let|Okay|Alright|I'll|Sure|Of course|Now)", first)
                ) or first.startswith(("-", "*", "•"))
                if is_german_start:
                    in_answer = True
                if in_answer:
                    answer_parts.append(para)
            if answer_parts:
                raw = "\n\n".join(answer_parts)
            break
    return raw.strip()


# ── Data selectors ────────────────────────────────────────────────────────────

def _em3d_compact(results: dict) -> dict | None:
    """Kompakte 3D-Magnetfeld-Kennwerte (Elmer FEM) für die Experten — None, wenn für
    dieses Projekt kein 3D-Lauf vorliegt. Spiegelt ``ema_report.build_context['em3d']``."""
    e3 = results.get("em3d") or {}
    if not e3:
        return None
    cmp3 = e3.get("compare_2d") or {}
    bz   = e3.get("b_gap_axial") or []
    endeff = round(min(bz) / max(bz), 3) if (bz and max(bz) > 0) else None
    mesh = e3.get("mesh") or {}
    return {
        "B_gap_3D_Paketmitte_T": e3.get("b_gap_mid_peak"),
        "B_gap_2D_FDM_T":        cmp3.get("B_gap_2D"),
        "B_gap_3D_Vergleich_T":  cmp3.get("B_gap_3D_mid"),
        "endeffekt_rand_zu_mitte": endeff,   # <1 ⇒ Feldabfall zu den Stirnseiten
        "skew_deg":          e3.get("skew_deg"),
        "skew_segments":     e3.get("skew_segments"),
        "skew_step_deg":     e3.get("skew_step_deg"),
        "axial_mm":          e3.get("axial_mm"),
        "mesh_knoten":       mesh.get("n_nodes"),
        "n_flussbarrieren":  mesh.get("n_barriers"),
        "warnungen":         e3.get("warnings", []),
    }


def _blechpaket_richtwerte(results: dict, meta: dict) -> dict:
    """Abgeleitete Blechpaket-Kennzahlen (Magnettaschen & Statornuten) samt
    Fertigungs-/Norm-Pruefhinweisen (IEC 60404-8-4, IEC 60664-1, IEC 60085).
    Aendert keine Rechenwerte; reichert lediglich den Expertenkontext an."""
    geom = (meta.get("geom") or {}) if isinstance(meta, dict) else {}
    if not geom:
        return {}
    info: dict[str, Any] = {}
    hinweise: list[str] = []

    # 1. Statornut & Wicklung (aus ema_wicklung — EINE Quelle)
    try:
        import ema_wicklung
        if all(k in geom for k in ("slots", "statorID", "statorOD", "slotDepth")):
            ng = ema_wicklung.nutgeometrie(geom)
            zahn_mm = round(float(ng.get("zahn_breite_m", 0.0)) * 1000.0, 2)
            nut_mm = round(float(ng.get("nut_breite_mm", 0.0)), 2)
            w_art = ema_wicklung.art(geom)
            info["statornut"] = {
                "wicklungsart": w_art,
                "nut_breite_mm": nut_mm,
                "zahn_breite_mm": zahn_mm,
                "nut_tiefe_mm": round(float(geom.get("slotDepth", 0.0)), 2),
                "hairpin_lagen": ng.get("n_lagen") if w_art == "hairpin" else None,
                "wicklung_passt": ng.get("passt"),
                "ueberfuellt_mm": ng.get("ueberfuellt_mm"),
                "zu_schmal_mm": ng.get("zu_schmal_mm"),
            }
            if zahn_mm > 0 and zahn_mm < 4.0:
                hinweise.append(
                    f"Schmaler Statorzahn ({zahn_mm:.2f} mm < 4 mm): Schnittkantenschädigung "
                    "(Stanzen/Laser 0,5–2 mm, IEC 60404-8-4) erhöht reale Eisenverluste."
                )
            if ng.get("passt") is False:
                hinweise.append(
                    f"Nut-Wicklungs-Konflikt: Wicklung passt nicht regulär in die Nut "
                    f"(überfüllt {ng.get('ueberfuellt_mm', 0)} mm, zu schmal {ng.get('zu_schmal_mm', 0)} mm)."
                )
            if w_art == "hairpin":
                hinweise.append(
                    "Hairpin-Nut (parallelflankig/offen): Rastmoment/Oberwellen über SMC-Nutkeile "
                    "oder Schrägung sowie AC-Verluste (Skin/Proximity, 4–8 Lagen) und "
                    "IEC-60664-1-Kriechstrecken am Nutausgang (2–5 mm) prüfen."
                )
            else:
                hinweise.append(
                    "Runddraht-Nut (k_cu typ. 35–45 %): halbgeschlossene Nut (b0 ≈ 2–4·δ, h0 ≈ 0,5–1,5 mm) "
                    "und Nutgrundradius ≥ 0,5–1,5 mm für Isolationspapier vorsehen."
                )
    except Exception:
        pass

    # 2. Rotor-Magnettaschen & Stege (aus ema_topology — EINE Quelle)
    try:
        import ema_topology
        steg_a, steg_i = ema_topology.stegbreite_mm(geom)
        offen = ema_topology.taschenoeffnung(geom)
        info["magnettasche"] = {
            "topologie": geom.get("magShape"),
            "pocket_mode": ema_topology.pocket_mode(geom),
            "taschenoeffnung": offen,
            "aussensteg_mm": round(float(steg_a), 2),
            "innensteg_mm": round(float(steg_i), 2),
            "fuegespalt_mm": geom.get("magGapMm"),
        }
        if offen in ("aussen", "beide") or steg_a <= 0.0:
            hinweise.append(
                "Außen offene Magnettasche (kein tragender Eisensteg): Magnete benötigen "
                "eine Haltebandage (z. B. CFK) oder formschlüssige Verklebung."
            )
        elif steg_a < 1.5:
            hinweise.append(
                f"Dünner Außensteg ({steg_a:.2f} mm): kritisch für Stanzgrat/"
                "Schnittkantenschädigung und Kerbspannung (a/r); Backlack statt Stanzpaketieren."
            )
        hinweise.append(
            "CAD-Detailstufe: Rechtecktaschen mit Eckradien r ≥ 0,5–1,5 mm (r/a ≈ 0,5–1,0) "
            "und Lufttaschen verrunden; Magnetfixierung per Federlaschen + Entlastungsnut + "
            "wärmeleitfähigem Epoxidverguss (λ > 0,3 W/(m·K), CTE-Ausgleich)."
        )
    except Exception:
        pass

    if hinweise:
        info["konstruktionshinweise"] = hinweise
    return info


def _em_field_data(results: dict, meta: dict) -> dict:
    em  = results.get("em", {}) or {}
    perf = em.get("performance", {}) or {}
    gap  = em.get("B_gap_data", {}) or {}
    geom = (meta.get("geom") or {})
    # Subsample gap data to keep prompt compact
    br  = gap.get("Br_T", [])
    bt  = gap.get("Bt_T", [])
    th  = gap.get("theta_deg", [])
    step = max(1, len(br) // 60)
    out = {
        "performance":    perf,
        "B_gap_T":        perf.get("B_gap_T"),
        "Kt_Nm_per_A":    perf.get("Kt_Nm_per_A"),
        "T_maxwell_Nm":   perf.get("T_maxwell_Nm"),
        "lcm_slots_poles":perf.get("lcm_slots_poles"),
        "poles":          int(geom.get("p", 0)) * 2,
        "slots":          geom.get("slots"),
        "magnet":         meta.get("materials", {}).get("magnet", ""),
        "magTopologie":   TOPOLOGY_LABELS.get(geom.get("magShape", "v"), geom.get("magShape")),
        "em_erweitert":   results.get("em_advanced") or {},
        "airgap_mm":      geom.get("statorID", 0) - geom.get("rotorOD", 0) if geom else 0,
        "Br_T_samples":   [round(br[i], 4) for i in range(0, len(br), step)][:60],
        "Bt_T_samples":   [round(bt[i], 4) for i in range(0, len(bt), step)][:60],
        "theta_deg_samples": [round(th[i], 1) for i in range(0, len(th), step)][:60],
        "blechpaket_gestaltung": _blechpaket_richtwerte(results, meta),
    }
    # Hinweis: die echte 3D-Feldlösung (Elmer) hat einen EIGENEN 3D-Magnetfeld-Experten
    # (_em3d_data) — der EM-Feld-Experte bleibt beim 2D-FDM-Schnittmodell.
    return out


def _em3d_data(results: dict, meta: dict) -> dict:
    """Fachdaten für den 3D-Magnetfeld-Experten (Elmer FEM) — kompakte 3D-Kennwerte +
    2D-vs-3D-Vergleich + Endeffekt. Nur belegt, wenn ein 3D-Lauf vorliegt."""
    e3 = _em3d_compact(results) or {}
    geom = (meta.get("geom") or {})
    e3["poles"] = int(geom.get("p", 0)) * 2
    e3["slots"] = geom.get("slots")
    e3["magTopologie"] = TOPOLOGY_LABELS.get(geom.get("magShape", "v"), geom.get("magShape"))
    return e3


def _kuehlung_data(results: dict, meta: dict) -> dict:
    """Fachdaten für den Kühlungs-Experten: die QUANTITATIVE OpenFOAM-VOF-Rechnung (echter HTC,
    Stufe-1-Korrelation) UND/ODER die qualitative Spritzöl-Studie (Benetzungs-Proxys) im Kontext
    des analytischen LPTN-Thermikmodells."""
    oil    = results.get("oilspray") or {}
    om     = oil.get("metrics") or {}
    oc     = oil.get("config") or {}
    cfd    = results.get("cfd") or {}
    therm  = results.get("thermal") or {}
    steady = therm.get("steady") or {}
    losses = therm.get("losses") or {}
    out = {
        "spritzoel": {
            "benetzung_mittel_pct":   om.get("wetted_pct_mean"),
            "benetzung_spitze_pct":   om.get("wetted_pct_peak"),
            "tropfen_spitze":         om.get("droplets_peak"),
            "n_frames":               om.get("n_frames"),
            "strahl_zellen":          om.get("jet_cells"),
            "strahl_unteraufgeloest": om.get("jet_underres"),
            "voxel_mm":               om.get("voxel_mm"),
            "aufloesung":             oc.get("resolution"),
            "duesen":                 oc.get("nozzle_count"),
            "duesen_d_mm":            oc.get("nozzle_d_mm"),
            "druck_bar":              oc.get("pressure_bar"),
            "voller_ring":            oc.get("ring_full"),
            "einbaulage":             oc.get("orientation"),
            "hinweis_scope":          oil.get("note", ""),
        },
        "thermik_kontext": {
            "kuehlung":       therm.get("cooling_label", meta.get("cooling", "")),
            "htc_quelle":     therm.get("htc_source", "preset"),   # "cfd" ⇒ vom OpenFOAM getrieben
            "htc_oil_Wm2K":   therm.get("htc_oil_Wm2K"),
            "T_winding_C":    steady.get("T_winding"),
            "T_magnet_C":     steady.get("T_magnet"),
            "T_housing_C":    steady.get("T_housing"),
            "verluste_W":     losses,
            "T_ambient":      meta.get("T_ambient", 25),
        },
    }
    if cfd:
        hd = cfd.get("htc_detail") or {}
        out["openfoam_vof"] = {   # QUANTITATIVE OpenFOAM-VOF-Rechnung (interFoam)
            "htc_eff_Wm2K":         cfd.get("htc_eff"),
            "benetzung_mittel_pct": cfd.get("wetted_pct_mean"),
            "benetzung_spitze_pct": cfd.get("wetted_pct_peak"),
            "benetzte_flaeche_cm2": round((cfd.get("wetted_area_m2") or 0.0) * 1e4, 1),
            "Re_jet": hd.get("Re_jet"), "Pr": hd.get("Pr"), "Nu": hd.get("Nu"),
            "strahl_v_mps": (cfd.get("config") or {}).get("jet_v_mps"),
            "hinweis_scope": cfd.get("scope_note", ""),
        }
    return out


def _kennlinien_data(results: dict, meta: dict) -> dict:
    em    = results.get("em", {}) or {}
    sweep = em.get("speed_sweep", []) or []
    # Only pass key columns, not full objects
    compact = [
        {"rpm": s["rpm"], "emf_V": round(s.get("emf_rms_V", 0), 2),
         "Kt": round(s.get("Kt_Nm_per_A", 0), 4)}
        for s in sweep
    ]
    return {
        "speed_sweep": compact,
        "rpm_range":   meta.get("rpm_range", ""),
        "poles":       int((meta.get("geom") or {}).get("p", 0)) * 2,
        "slots":       (meta.get("geom") or {}).get("slots"),
        "Kt_ref":      (em.get("performance") or {}).get("Kt_Nm_per_A"),
        "B_gap_T":     (em.get("performance") or {}).get("B_gap_T"),
        "load_nm":     meta.get("load_nm"),
    }


def _luftspalt_data(results: dict, meta: dict) -> dict:
    em   = results.get("em", {}) or {}
    perf = em.get("performance", {}) or {}
    gap  = em.get("B_gap_data", {}) or {}
    geom = (meta.get("geom") or {})
    br   = gap.get("Br_T", [])
    bt   = gap.get("Bt_T", [])
    # Compute basic harmonic info (peak-to-peak, mean, std)
    import numpy as np
    br_arr = np.array(br) if br else np.array([0.0])
    bt_arr = np.array(bt) if bt else np.array([0.0])
    gap_mm = float(geom.get("statorID", 0) - geom.get("rotorOD", 0)) if geom else 0
    return {
        "B_gap_T":        perf.get("B_gap_T"),
        "lcm_slots_poles":perf.get("lcm_slots_poles"),
        "poles":          int(geom.get("p", 0)) * 2,
        "slots":          geom.get("slots"),
        "airgap_mm":      round(gap_mm, 2),
        "Br_peak_T":      round(float(br_arr.max()), 4),
        "Br_mean_T":      round(float(br_arr.mean()), 4),
        "Br_pp_T":        round(float(br_arr.max() - br_arr.min()), 4),
        "Bt_peak_T":      round(float(bt_arr.max()), 4),
        "T_maxwell_Nm":   perf.get("T_maxwell_Nm"),
        "magShape":       geom.get("magShape"),
        "magTopologie":   TOPOLOGY_LABELS.get(geom.get("magShape", "v"), geom.get("magShape")),
        "rotorOD_mm":     geom.get("rotorOD"),
        "statorID_mm":    geom.get("statorID"),
        "blechpaket_gestaltung": _blechpaket_richtwerte(results, meta),
    }


def _festigkeit_data(results: dict, meta: dict) -> dict:
    fem   = results.get("structural_fem", {}) or {}
    sweep = results.get("structural_sweep", []) or []
    deform = (results.get("deformation") or {}).get("stats", {}) or {}
    mat   = (meta.get("materials") or {}).get("rotor", "")
    geom  = (meta.get("geom") or {})
    return {
        "fem":         {k: v for k, v in fem.items() if not k.startswith("_")},
        "deformation": deform,
        "material":    mat,
        "yield_mpa":   fem.get("yield_mpa"),
        "safety_factor": fem.get("safety_factor"),
        "max_von_mises_MPa": fem.get("max_von_mises_MPa"),
        "max_displacement_um": fem.get("max_displacement_um"),
        "rpm_fem":     fem.get("rpm"),
        "max_safe_rpm": results.get("summary", {}).get("max_safe_rpm"),
        "struct_sweep_sample": sweep[::max(1, len(sweep)//8)] if sweep else [],
        "rotorOD_mm":  geom.get("rotorOD"),
        "shaftD_mm":   geom.get("shaftD"),
        "blechpaket_gestaltung": _blechpaket_richtwerte(results, meta),
    }


def _temperatur_data(results: dict, meta: dict) -> dict:
    therm  = results.get("thermal", {}) or {}
    steady = therm.get("steady", {}) or {}
    losses = therm.get("losses", {}) or {}
    trans  = therm.get("transient", {}) or {}
    segmentierung = results.get("segmentation") or {}
    em_adv = results.get("em_advanced") or {}
    demag  = (em_adv.get("demag") or {}) if not em_adv.get("error") else {}
    # Trim transient to ~10 time points
    t_raw  = trans.get("t", [])
    step   = max(1, len(t_raw) // 10)
    def _thin(key):
        arr = trans.get(key, [])
        return [round(arr[i], 1) for i in range(0, len(arr), step)]

    def _cycle_therm_summary(cyc_key: str) -> dict | None:
        cyc = results.get(cyc_key, {}) or {}
        ct  = cyc.get("thermal", {}) or {}
        if not ct or ct.get("error"):
            return None
        return {
            "T_rated_Nm":   ct.get("T_rated_Nm"),
            "J_rated_Apmm2": ct.get("J_rated_Apmm2"),
            "avg_T_Nm":  ct.get("avg_T_Nm"),
            "avg_rpm":   ct.get("avg_rpm"),
            "avg":       ct.get("avg", {}),
            "peak_T_Nm": ct.get("peak_T_Nm"),
            "peak_rpm":  ct.get("peak_rpm"),
            "peak":      ct.get("peak", {}),
            "warnings":  ct.get("warnings", []),
        }

    out = {
        "designpunkt": {
            "steady":    steady,
            "losses":    losses,
            "warnings":  therm.get("warnings", []),
            "cooling":   therm.get("cooling_label", meta.get("cooling", "")),
            "T_ambient": meta.get("T_ambient", 25),
            "rpm_thermal": meta.get("rpm_thermal"),
            "load_nm":   meta.get("load_nm"),
            "T_rated_Nm": therm.get("T_rated_Nm"),
            "J_Apmm2":   therm.get("J_Apmm2"),
        },
        "transient_t_s":     [round(t_raw[i], 0) for i in range(0, len(t_raw), step)],
        "transient_winding": _thin("T_winding"),
        "transient_magnet":  _thin("T_magnet"),
        "transient_housing": _thin("T_housing"),
        "segmentierung":     segmentierung,
        "demagnetisierung":  demag,
        "blechpaket_gestaltung": _blechpaket_richtwerte(results, meta),
    }
    for cyc_key, label in [("drivecycle", "wltp"),
                            ("drivecycle_vollast", "autobahn_220"),
                            ("drivecycle_anhaenger", "anhaenger")]:
        s = _cycle_therm_summary(cyc_key)
        if s:
            out[f"zyklus_{label}"] = s
    return out


def _fahrzyklus_data(results: dict, meta: dict) -> dict:
    cyc      = results.get("drivecycle", {}) or {}
    vollast  = results.get("drivecycle_vollast", {}) or {}
    anhaenger= results.get("drivecycle_anhaenger", {}) or {}

    def _clean(d: dict) -> dict:
        return {k: v for k, v in d.items()
                if k not in ("chart_b64", "op_points", "vehicle", "thermal")}

    veh = cyc.get("vehicle", meta.get("vehicle", {})) or {}
    out = {
        "wltp":    _clean(cyc),
        "vehicle": {k: veh[k] for k in
                    ("mass_kg","cwA_m2","cr","r_wheel_m","gear_ratio","eta_drive","regen_frac")
                    if k in veh},
        "summary": {k: results.get("summary", {}).get(k)
                    for k in ("cycle_kWh100km","cycle_eta",
                              "vollast_kWh100km","vollast_eta",
                              "anhaenger_kWh100km","anhaenger_T_max_Nm")},
    }
    if vollast and not vollast.get("error"):
        out["autobahn_220"] = _clean(vollast)
    if anhaenger and not anhaenger.get("error"):
        out["anhaenger_alpenpass"] = _clean(anhaenger)
    return out


# ── Expert definitions ────────────────────────────────────────────────────────

_EXPERTS: list[dict] = [
    {
        "key":   "em_feld",
        "title": "EM-Feld-Analyse",
        "role":  "EM-Feld-Experte für Permanentmagnet-Synchronmaschinen",
        "task":  (
            "Bewerte die Feldqualität im Luftspalt und im Rotor (2D-FDM-Schnittmodell). "
            "Beurteile: Höhe der Luftspaltflussdichte (B_gap), Gleichmäßigkeit von Br und Bt über "
            "den Umfang, sichtbare Oberwellenanteile in den Abtastwerten, "
            "Sättigungsrisiko im Blech (Zahn/Joch und Außensteg), Magnetschwächung (B_r-Wert) "
            "sowie den Einfluss der Blechpaket-Gestaltung (Stegbreite/Streufluss, schmale Zähne/"
            "Schnittkantenschädigung NO20/NO27 nach IEC 60404-8-4). "
            "Gib 3–5 konkrete Empfehlungen."
        ),
        "selector": _em_field_data,
        "section":  "## EM-Feld-Analyse\n\n",
    },
    {
        "key":   "kennlinien",
        "title": "Kennlinien-Analyse",
        "role":  "Experte für Drehzahl-Drehmoment-Kennlinien von E-Maschinen",
        "task":  (
            "Bewerte den Drehzahlbereich der Maschine anhand des EMF- und Kt-Verlaufs. "
            "Beurteile: Feldschwächungsbedarf (EMK steigt linear → Basis-Drehzahl), "
            "Drehmomentkonstante im Nennbereich, Verfügbarkeit über den gesamten Drehzahlsweep, "
            "Verhältnis Spitzen- zu Nenndrehmoment. "
            "Gib 3–5 konkrete Empfehlungen."
        ),
        "selector": _kennlinien_data,
        "section":  "## Kennlinien-Analyse\n\n",
    },
    {
        "key":   "luftspalt",
        "title": "Luftspalt-Analyse",
        "role":  "Experte für Luftspaltauslegung und Rastmoment",
        "task":  (
            "Bewerte die Luftspaltgeometrie und ihre Auswirkungen. "
            "Beurteile: Luftspaltweite (mechanisch, magnetisch), "
            "LCM(Nuten, Polpaare) als Maß für das Rastmoment "
            "(hohes LCM = geringes Rastmoment), Peak-to-Peak-Variation von Br "
            "als Harmonischen-Indikator, Tangentialfeldanteil (Bt/Br-Verhältnis) sowie "
            "Statornut-Öffnung/Zahnlippe (Hairpin offen vs. Runddraht halbgeschlossen, "
            "Nutkeile SMC, Schrägung). "
            "Gib 3–5 konkrete Empfehlungen."
        ),
        "selector": _luftspalt_data,
        "section":  "## Luftspalt-Analyse\n\n",
    },
    {
        "key":   "em3d",
        "title": "3D-Magnetfeld-Validierung (Elmer FEM)",
        "role":  "Experte für 3D-Magnetfeld-FEM (Endeffekte, Schrägung, finite Paketlänge)",
        "task":  (
            "Bewerte die echte 3D-Magnetfeldberechnung (Elmer FEM) im Vergleich zum schnellen "
            "2D-FDM-Schnittmodell. Beurteile: die mittige Luftspaltinduktion 3D "
            "('B_gap_3D_Paketmitte_T') gegen die 2D-FDM-Referenz ('B_gap_2D_FDM_T') — ist die "
            "2D-Näherung belastbar? Den Endeffekt ('endeffekt_rand_zu_mitte' < 1 ⇒ Feldabfall "
            "zu den Stirnseiten durch dreidimensionalen Flussschluss), seine Bedeutung für "
            "Drehmoment/Streuung bei kurzem Blechpaket. Falls Schrägung/Staffelung "
            "('skew_deg'/'skew_segments'/'skew_step_deg') aktiv ist: Wirkung auf Rastmoment "
            "und Oberwellen. Beziehe die Netzgüte ('mesh_knoten') und etwaige Warnungen ein. "
            "Gib 3–5 konkrete Empfehlungen (z. B. wann eine 3D-Rechnung nötig ist, Skew, "
            "Paketlänge)."
        ),
        "selector": _em3d_data,
        "section":  "## 3D-Magnetfeld-Validierung (Elmer FEM)\n\n",
        "condition": lambda results, meta: bool(results.get("em3d")),
    },
    {
        "key":   "festigkeit",
        "title": "Festigkeit und Verformung",
        "role":  "FEM-Experte für Rotor-Strukturmechanik",
        "task":  (
            "Bewerte die strukturmechanische Auslegung des Rotors. "
            "Beurteile: Vergleichsspannung σ_v,max vs. Streckgrenze, Sicherheitsfaktor, "
            "maximale Verschiebung (Luftspaltverengung), kritische Drehzahl, "
            "Übereinstimmung CalculiX vs. analytische Abschätzung sowie die "
            "Magnettaschen-Gestaltung (Außen-/Innensteg, Eckverrundung r/a gegen Kerbwirkung, "
            "Paketierverfahren Backlack vs. Stanzpaketieren, Federlaschen/Epoxidverguss). "
            "Gib 3–5 konkrete Empfehlungen mit Grenzdrehzahlen oder Materialvorschlägen."
        ),
        "selector": _festigkeit_data,
        "section":  "## Festigkeit und Verformung\n\n",
    },
    {
        "key":   "temperatur",
        "title": "Thermische Analyse",
        "role":  "Thermik-Experte für elektrische Antriebe",
        "task":  (
            "Bewerte das thermische Verhalten der Maschine – sowohl am Auslegungspunkt "
            "als auch für jeden vorhandenen Fahrzyklus. "
            "Unter 'designpunkt': Endtemperaturen aller Knoten vs. Isolationsklasse H "
            "(180 °C) und Magnet-Dauergrenze (T_op_max des gewählten Grades, NdFeB-N "
            "≈ 80 °C, Curie ≈ 310 °C), Aufheizzeitkonstante, Verlustaufteilung "
            "(Cu/Fe/Magnet), Kühlungseffizienz, Stromdichte J und Dauer-Nennmoment T_Nenn. "
            "Für jeden Zyklus (zyklus_wltp, zyklus_autobahn_220, zyklus_anhaenger): "
            "'avg' = Dauerbetrieb (stationär bei Ø-Verlust), 'peak' = realer "
            "Transienten-Peak auf warmgelaufener Maschine. Beachte besonders die "
            "Magnet-Peaktemperatur (Entmagnetisierung) und ob T_rms das größenbasierte "
            "Dauer-Nennmoment T_rated_Nm übersteigt (thermische Dauerüberlast). "
            "Vergleiche die thermische Belastung zwischen den Zyklen und berücksichtige "
            "Nutisolation/Kriechstrecken (IEC 60085 / IEC 60664-1), Hairpin-AC-Verluste "
            "sowie Magnet-Wärmeabfuhr über Vergussharz und CTE-Belastung in der Magnettasche. "
            "Gib 4–6 konkrete Empfehlungen inkl. zyklus-spezifischer Risiken."
        ),
        "selector": _temperatur_data,
        "section":  "## Thermische Analyse\n\n",
    },
    {
        "key":   "kuehlung",
        "title": "Kühlungs-Analyse (Spritzöl-Wickelkopfkühlung)",
        "role":  "Kühlungs-Experte für Spritzöl-/Fluidkühlung elektrischer Antriebe",
        "task":  (
            "Bewerte die Spritzöl-Wickelkopfkühlung im Zusammenhang mit dem Thermikmodell. "
            "Der Datensatz kann zwei Pfade enthalten: (A) 'openfoam_vof' — eine QUANTITATIVE "
            "OpenFOAM-VOF-Rechnung (interFoam) mit einem echten effektiven "
            "Wärmeübergangskoeffizienten ('htc_eff_Wm2K', Stufe-1-Prallstrahl-Korrelation über "
            "der gerechneten Benetzung; interFoam ist isotherm → kein aufgelöstes Temperaturfeld); "
            "(B) 'spritzoel' — eine QUALITATIVE FLIP-Studie (Blender/Mantaflow) mit rein "
            "geometrischen Benetzungs-Proxys (KEIN HTC). Benenne den Scope beider ehrlich. "
            "Bewerte: die Höhe des HTC und ob er physikalisch plausibel ist (Ölspray ~500–5000 "
            "W/m²·K), die benetzte Fläche (mittel/Spitze), Re/Pr/Nu; ob im Thermik-Kontext "
            "('thermik_kontext') der HTC vom CFD getrieben wird ('htc_quelle'=='cfd') und wie "
            "stark das die Wicklungstemperatur senkt; ob die Düsen-/Druckauslegung zur Benetzung "
            "passt. Empfehle, ob und wann die konjugierte CHT-Stufe nötig wäre. "
            "Gib 3–5 konkrete Empfehlungen (Düsen/Druck, Netz/Auflösung, nächste Stufe)."
        ),
        "selector": _kuehlung_data,
        "section":  "## Kühlungs-Analyse (Spritzöl-Wickelkopfkühlung)\n\n",
        "condition": lambda results, meta: bool(results.get("oilspray") or results.get("cfd")),
    },
    {
        "key":   "fahrzyklus",
        "title": "Fahrzyklus-Analyse",
        "role":  "Antriebsstrang-Experte für EV-Verbrauchsanalyse",
        "task":  (
            "Bewerte das Verhalten der Maschine in allen verfügbaren Fahrzyklen. "
            "Beurteile: Verbrauch kWh/100 km, Systemwirkungsgrad und Rekuperationsanteil "
            "für jeden vorhandenen Zyklus (WLTP, Autobahn 220 km/h, Anhänger-Alpenpass). "
            "Erkläre warum Autobahn 220 km/h vor allem die Feldschwächung und hohe Drehzahl "
            "belastet, während der Anhänger-Alpenpass die thermische Auslegung durch "
            "hohes Dauerdrehmoment bei niedrigen Drehzahlen stresst. "
            "Gib 3–5 konkrete Empfehlungen."
        ),
        "selector": _fahrzyklus_data,
        "section":  "## Fahrzyklus-Analyse\n\n",
    },
]


# ── Main function ─────────────────────────────────────────────────────────────

# ── Panel, Modell pro Experte, Score (übernommen vom Jury-Konzept des ai_framework) ──

class ReportAborted(RuntimeError):
    """Wird geworfen, wenn ein laufender Berichtslauf vom Nutzer abgebrochen wird."""


def _checkpoint_lesen(pfad: str | None) -> dict[str, Any]:
    """Gespeicherten Zwischenstand (expert_outputs.json) weich laden."""
    if not pfad or not os.path.isfile(pfad):
        return {}
    try:
        with open(pfad, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _checkpoint_schreiben(pfad: str | None, data: dict[str, Any]) -> None:
    """Zwischenstand atomar ablegen, damit bei Abbruch/Fehler nichts verloren geht."""
    if not pfad:
        return
    try:
        os.makedirs(os.path.dirname(pfad) or ".", exist_ok=True)
        tmp = pfad + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, pfad)
    except OSError:
        pass


def experten_uebersicht() -> list[dict[str, Any]]:
    """Metadaten aller Experten (Key, Titel, bedingt) für UI, API und CLI."""
    return [{"key": e["key"], "title": e["title"], "bedingt": bool(e.get("condition"))}
            for e in _EXPERTS]


def _env_aktiv(*namen: str, default: bool = True) -> bool:
    """Bool-Umgebungsvariable auswerten (erster gesetzter Name zählt)."""
    for name in namen:
        val = os.environ.get(name)
        if val is not None and val.strip() != "":
            return val.strip().lower() not in ("0", "false", "no", "nein", "off", "aus")
    return default


def _filter_panel_keys(
    aktiv: list[dict],
    keys: str | list[str] | tuple[str, ...] | None = None,
) -> list[dict]:
    """Filtert und ordnet `aktiv` nach expliziten Keys oder `CAE_EXPERT_KEYS` (dedupliziert)."""
    if keys is None:
        raw = (os.environ.get("CAE_EXPERT_KEYS") or "").strip()
        key_list = [k.strip() for k in raw.split(",") if k.strip()] if raw else []
    elif isinstance(keys, str):
        key_list = [k.strip() for k in keys.split(",") if k.strip()]
    else:
        key_list = [str(k).strip() for k in keys if str(k).strip()]
    if not key_list:
        return aktiv
    by_key = {e["key"]: e for e in aktiv}
    seen: set[str] = set()
    panel: list[dict] = []
    for k in key_list:
        if k in by_key and k not in seen:
            seen.add(k)
            panel.append(by_key[k])
    return panel or aktiv


def _panel_experts(
    results: dict,
    meta: dict,
    keys: str | list[str] | tuple[str, ...] | None = None,
) -> list[dict]:
    """Aktives Experten-Panel.

    Basis: alle Experten, deren ``condition`` erfüllt ist (bedingte Experten wie
    3D-FEM oder Kühlung nur, wenn die Daten da sind — sonst würde der Abschnitt
    leer bzw. halluziniert). Optional wählen ``keys`` oder ``CAE_EXPERT_KEYS``
    (kommagetrennte Keys) das Panel aus und setzen die Reihenfolge; unbekannte
    Keys werden ignoriert, Duplikate entfernt, leeres/ungültiges Ergebnis fällt
    auf die Basis zurück.
    """
    aktiv = [e for e in _EXPERTS
             if not e.get("condition") or e["condition"](results, meta)]
    return _filter_panel_keys(aktiv, keys)


def _rolle_modell(
    rolle: str,
    base_model: str | None = None,
    explizit: str | None = None,
) -> str:
    """Einheitliche Modell-Auflösung für alle Gremiumsrollen (<KEY>, SYNTHESE, QS).

    Vorrang: expliziter Parameter / Dict-Feld ``model`` →
    ``CAE_EXPERT_MODEL_<ROLLE>`` → übergebenes Basis-Modell →
    ``CAE_EXPERT_MODEL`` → ``ema_report.DEFAULT_MODEL``.
    """
    return (
        (explizit or "").strip()
        or (os.environ.get(f"CAE_EXPERT_MODEL_{rolle.upper()}") or "").strip()
        or (base_model or "").strip()
        or (os.environ.get("CAE_EXPERT_MODEL") or "").strip()
        or DEFAULT_MODEL
    )


def _expert_model(exp: dict, base_model: str | None = None) -> str:
    """Modell pro Experte: Dict-Feld ``model``, sonst ``CAE_EXPERT_MODEL_<KEY>``,
    sonst das Basis-Modell / ``CAE_EXPERT_MODEL`` / ``DEFAULT_MODEL``."""
    return _rolle_modell(exp["key"], base_model=base_model, explizit=exp.get("model"))


_FEHLER_PRAEFIXE = (
    "*Analyse nicht verfügbar:",
    "*Vergleichsanalyse nicht verfügbar:",
    "*Synthese nicht verfügbar:",
    "*QS-Prüfung nicht verfügbar:",
)


def _ist_fehlertext(text: str) -> bool:
    """Erkennt ausschließlich die eigenen Fehlerplatzhalter (nicht Markdown-Fettschrift/Bullets)."""
    s = (text or "").strip()
    return any(s.startswith(p) for p in _FEHLER_PRAEFIXE)


_SCORE_LINE_RE = re.compile(r"^\s*(?:[#>*+-]+\s*)*\*{0,2}Gesamtwertung\b.*$", re.I)
_SCORE_VAL_RE = re.compile(
    r"Gesamtwertung[\s*:=\-]{1,12}(?<![\d.,-])(\d+(?:[.,]\d+)?)(?![\d.,])\s*(?:/\s*10)?",
    re.I,
)


def _parse_score(text: str) -> float | None:
    """Letzte Gesamtwertung (0–10) aus dem Expertenbefund ziehen; None bei Fehlschlag."""
    ms = list(_SCORE_VAL_RE.finditer(text or ""))
    if not ms:
        return None
    try:
        v = float(ms[-1].group(1).replace(",", "."))
    except ValueError:
        return None
    return v if 0.0 <= v <= 10.0 else None


def _strip_score_line(text: str) -> str:
    """Score-Zeile(n) am Ende des Befunds entfernen (stehen im Report am Abschnittsende)."""
    lines = (text or "").rstrip().splitlines()
    while lines:
        if not lines[-1].strip():
            lines.pop()
            continue
        if _SCORE_LINE_RE.match(lines[-1]):
            lines.pop()
            continue
        break
    return "\n".join(lines).rstrip()


def _score_label(v: float | None) -> str:
    """7.5 -> '7,5/10' (deutsches Dezimalkomma)."""
    return f"{v:g}".replace(".", ",") + "/10" if v is not None else "k. A."


def _synthese_befunde(experts: list[dict], texts: dict[str, Any],
                      scores: dict[str, float | None], max_chars: int = 1500) -> str:
    """Kontext für den Gremiumsvorsitz: je Experte Titel, Score und gekürzter Befund."""
    blocks = []
    for exp in experts:
        text = texts.get(exp["key"], "")
        if not isinstance(text, str) or not text.strip() or _ist_fehlertext(text):
            continue
        s = scores.get(exp["key"])
        if len(text) > max_chars:
            text = text[:max_chars].rsplit(" ", 1)[0] + " …"
        blocks.append(f"### {exp['title']}\nGesamtwertung: {_score_label(s)}\n\n{text}")
    return "\n\n".join(blocks)


def _ordered_experts(expert_outputs: dict[str, Any]) -> list[dict]:
    """Experten in der Reihenfolge von ``expert_outputs`` (bewahrt ``CAE_EXPERT_KEYS``)."""
    by_key = {e["key"]: e for e in _EXPERTS}
    seen: set[str] = set()
    ordered: list[dict] = []
    for k in expert_outputs:
        if k in by_key and k not in seen:
            seen.add(k)
            ordered.append(by_key[k])
    return ordered


SCORE_HINT = (
    "ZUM SCHLUSS NENNE AUF DER LETZTEN ZEILE deine Gesamtwertung für den Zustand "
    "der Maschine in DEINEM Fachbereich im exakten Format (keine weitere Zeile danach):\n"
    "Gesamtwertung: <Zahl 0 bis 10>/10\n"
    "Bewerte konservativ: 10 = hervorragend, 5 = grenzwertig, 0 = kritisch."
)


def run_expert_agents(
    results: dict,
    meta: dict,
    model: str | None = None,
    progress_cb: Callable[[str, int | None], None] | None = None,
    synthese: bool | None = None,
    panel_keys: str | list[str] | tuple[str, ...] | None = None,
    synthese_model: str | None = None,
    checkpoint_path: str | None = None,
    resume: bool = False,
    abort_cb: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Run the expert panel and return {expert_key: markdown_text} plus meta keys:

    - ``__scores__``: {expert_key: 0–10 | None} (Score je Experte, Jury-Konzept)
    - ``__durchschnitt__``: Mittelwert der gültigen Scores (in Python gerechnet,
      NICHT vom LLM) oder None
    - ``__synthese__``: Befund des Gremiumsvorsitzes (Gesamtbewertung +
      Top-Risiken + Top-Empfehlungen); deaktivierbar via ``synthese=False``
      oder ``CAE_EXPERT_SYNTHESE=0`` (Alias ``CAE_EXPERT_SYNTHES=0``).

    Optional: ``checkpoint_path`` schreibt nach jedem Experten einen atomaren
    Zwischenstand; mit ``resume=True`` werden bereits gelungene Befunde daraus
    übernommen. ``abort_cb`` bricht zwischen den Schritten sauber ab.
    """
    def _log(msg, pct=None):
        if progress_cb:
            progress_cb(msg, pct)

    def _check_abort():
        if abort_cb and abort_cb():
            raise ReportAborted("Berichtslauf abgebrochen")

    prev = _checkpoint_lesen(checkpoint_path) if resume else {}
    prev_scores = prev.get("__scores__") if isinstance(prev.get("__scores__"), dict) else {}

    out: dict[str, Any] = {}
    experts = _panel_experts(results, meta, keys=panel_keys)
    n = len(experts)
    scores: dict[str, float | None] = {}
    failed: set[str] = set()

    for idx, exp in enumerate(experts):
        _check_abort()
        key = exp["key"]
        prev_txt = prev.get(key)
        if resume and isinstance(prev_txt, str) and prev_txt.strip() and not _ist_fehlertext(prev_txt):
            out[key] = prev_txt
            scores[key] = prev_scores.get(key)
            _log(f"♻ Experte {idx+1}/{n}: {exp['title']} aus Zwischenstand übernommen",
                 int(5 + (idx + 1) * 90 / n))
            continue

        _log(f"👤 Experte {idx+1}/{n}: {exp['title']}…", int(5 + idx * 90 / n))
        try:
            data = exp["selector"](results, meta)
            data_json = json.dumps(data, ensure_ascii=False, indent=2)
            exp_model = _expert_model(exp, model)

            prompt = (
                f"Du bist ein {exp['role']}. "
                f"Antworte auf Deutsch, sachlich und prägnant.\n\n"
                f"{exp['task']}\n\n"
                f"Analysedaten (JSON):\n```json\n{data_json}\n```\n\n"
                f"Schreibe deinen Befund als zusammenhängenden Fließtext mit 2–4 Absätzen, "
                f"gefolgt von einer Aufzählungsliste der Empfehlungen (3–5 Punkte).\n"
                f"FORMATIERUNGSREGELN – unbedingt einhalten:\n"
                f"- Jeder Absatz ist eine einzige zusammenhängende Textzeile oder mehrere "
                f"Sätze ohne harte Zeilenumbrüche mittendrin.\n"
                f"- Kein Zeilenumbruch nach einzelnen Wörtern, Zahlen oder Einheiten.\n"
                f"- Absätze werden durch genau eine Leerzeile getrennt.\n"
                f"- Keine Überschrift, keine Code-Blöcke, keine Einleitungsfloskeln.\n"
                f"Beginne direkt mit dem ersten Satz des Befunds.\n\n"
                f"{SCORE_HINT}"
            )
            text = _call(prompt, model=exp_model)
            scores[key] = _parse_score(text)
            out[key] = _strip_score_line(text)
            _log(f"  ✓ {exp['title']}: {len(text)} Zeichen, "
                 f"Wertung {scores[key] if scores[key] is not None else 'k. A.'}", None)
        except ReportAborted:
            raise
        except Exception as e:
            failed.add(key)
            scores[key] = None
            out[key] = f"*Analyse nicht verfügbar: {e}*"
            _log(f"  ⚠ {exp['title']} fehlgeschlagen: {e}", None)
        out["__scores__"] = dict(scores)
        _checkpoint_schreiben(checkpoint_path, out)

    out["__scores__"] = scores
    gültige = [v for v in scores.values() if v is not None]
    out["__durchschnitt__"] = round(sum(gültige) / len(gültige), 1) if gültige else None

    n_gelungen = sum(
        1 for k in scores
        if k not in failed and (out.get(k) or "").strip() and not _ist_fehlertext(out.get(k, ""))
    )
    synthese_aktiv = (
        _env_aktiv("CAE_EXPERT_SYNTHESE", "CAE_EXPERT_SYNTHES", default=True)
        if synthese is None else bool(synthese)
    )
    if synthese_aktiv and n_gelungen >= 2:
        _check_abort()
        prev_synth = prev.get("__synthese__")
        if resume and isinstance(prev_synth, str) and prev_synth.strip() and not _ist_fehlertext(prev_synth):
            out["__synthese__"] = prev_synth
            _log("♻ Gremiumsvorsitz aus Zwischenstand übernommen", 97)
        else:
            _log("🧑‍⚖️ Gremiumsvorsitz: Gesamtbewertung…", 97)
            try:
                ctx = _synthese_befunde(experts, out, scores)
                prompt = (
                    "Du bist der Vorsitz des Expertengremiums einer E-Maschinen-Auslegung. "
                    "Die Fachexperten haben unabhängig voneinander befunden (jeweils mit "
                    "Gesamtwertung 0–10). Fasse ihre Befunde zu einer Gesamtbewertung zusammen.\n\n"
                    f"{ctx}\n\n"
                    "Schreibe:\n"
                    "1. Zwei bis drei Absätze Fließtext: Gesamtbewertung des Maschinenkonzepts "
                    "aus Gremiumssicht — wo ist es stark, wo sind die kritischen Punkte, "
                    "wo widersprechen sich die Experten?\n"
                    "2. Danach die Aufzählung 'Top-Risiken' (3–5 Punkte).\n"
                    "3. Danach die Aufzählung 'Top-Empfehlungen' (3–5 Punkte, priorisiert).\n\n"
                    "Nutze NUR Aussagen und Zahlen aus den Befunden — erfinde keine neuen. "
                    "Keine Überschrift vor dem ersten Absatz, keine Markdown-Tabelle, keine Floskeln.\n"
                    f"Beginne direkt mit dem ersten Satz.\n"
                )
                s_model = _rolle_modell("SYNTHESE", base_model=model, explizit=synthese_model)
                out["__synthese__"] = _call(prompt, model=s_model)
                _log("  ✓ Synthese fertig", None)
            except ReportAborted:
                raise
            except Exception as e:
                out["__synthese__"] = f"*Synthese nicht verfügbar: {e}*"
                _log(f"  ⚠ Synthese fehlgeschlagen: {e}", None)

    _checkpoint_schreiben(checkpoint_path, out)
    _log(f"✓ Alle {n} Experten fertig", 98)
    return out


# ── Unabhängige QS-Prüfung (Muster: qs-pruefer, ~/hermes/batterie/.claude/agents/qs-pruefer.md) ──────

_QS_VERDICT_RE = re.compile(
    r"Prüfverdict[\s*:=\-]{0,12}(bestanden|beanstandet|nicht\s+prüfbar)", re.I
)
_QS_VERDICT_TAIL_RE = re.compile(
    r"(?:\n|^)\s*(?:[#>*+-]+\s*)*\*{0,2}Prüfverdict[\s*:=\-]{0,12}"
    r"(?:bestanden|beanstandet|nicht\s+prüfbar)\*{0,2}\s*$",
    re.I,
)


def parse_qs_verdict(text: str) -> str | None:
    """Das letzte Prüfverdict im Befund; None, wenn es fehlt oder ungültig ist."""
    ms = _QS_VERDICT_RE.findall(text or "")
    if not ms:
        return None
    v = re.sub(r"\s+", " ", ms[-1].strip().lower())
    if "prüfbar" in v and "nicht" in v:
        return "nicht prüfbar"
    return v if v in ("bestanden", "beanstandet") else None


def _strip_verdict_line(text: str) -> str:
    """Gültige Verdict-Zeile(n) am Ende entfernen (stehen im Report als Kopfzeile)."""
    s = (text or "").rstrip()
    while True:
        neu = _QS_VERDICT_TAIL_RE.sub("", s).rstrip()
        if neu == s:
            break
        s = neu
    return s


_QS_SKIP_KEYS = frozenset({
    "cad_images",
    "manual",
    "structural_sweep_chart_b64",
})


def _qs_rawdata(
    results: dict,
    meta: dict,
    max_list: int = 12,
    max_str: int = 200,
) -> dict:
    """Rohdaten für die QS: results/meta ohne Base64-Bilder/Handbuch-Blobs und mit
    gekürzten Sample-Listen, damit alle Kennwerte im Budget bleiben."""
    def klein(o):
        if isinstance(o, dict):
            out = {}
            for k, v in o.items():
                ks = str(k)
                if ks in _QS_SKIP_KEYS or ks.endswith(("_b64", "_png", "_jpg", "_jpeg", "_svg")):
                    continue
                out[k] = klein(v)
            return out
        if isinstance(o, (list, tuple)):
            if len(o) > max_list:
                return [klein(x) for x in o[:max_list]] + [f"… ({len(o)} Werte)"]
            return [klein(x) for x in o]
        if isinstance(o, str):
            if o.startswith("data:image/"):
                return "<Bild ausgelassen>"
            if len(o) > max_str:
                return o[:max_str] + f" … ({len(o)} Zeichen)"
        return o
    return klein({"results": results, "meta": meta})


def run_qs_pruefer(
    report_text: str,
    results: dict,
    meta: dict,
    model: str | None = None,
    progress_cb: Callable[[str, int | None], None] | None = None,
    max_report_chars: int = 40000,
    max_raw_chars: int = 40000,
    qs_model: str | None = None,
) -> dict[str, Any]:
    """Unabhängige QS-Stichprobe über den fertigen Bericht (Muster: qs-pruefer aus
    ~/hermes/batterie). Vergleicht Zahlenaussagen gegen die Rohdaten
    (results.json/meta.json) und stuft Befunde nach Schwere:
    A = Zahl falsch/ohne Grundlage (blockiert), B = unpräzise/mehrdeutig,
    C = Format. Es werden NUR Fundstellen genannt, keine neuen Rechnungen.

    Rückgabe: ``{"text": markdown, "verdict": "bestanden"|"beanstandet"|"nicht prüfbar"|None}``.
    Deaktivierbar: ``CAE_EXPERT_QS=0``; eigenes Modell: ``qs_model`` oder ``CAE_EXPERT_MODEL_QS``.
    """
    def _log(msg, pct=None):
        if progress_cb:
            progress_cb(msg, pct)

    report = (report_text or "").strip()
    if len(report) > max_report_chars:
        report = report[:max_report_chars].rsplit("\n", 1)[0] + "\n… (abgekürzt)"
    raw_json = json.dumps(
        _qs_rawdata(results, meta), ensure_ascii=False, separators=(",", ":")
    )
    if len(raw_json) > max_raw_chars:
        raw_json = raw_json[:max_raw_chars] + "\n… (abgekürzt)"

    prompt = (
        "Du bist eine unabhängige Qualitätssicherung (QS) für einen E-Maschinen-Auslegungsbericht. "
        "Du hast am Bericht NICHT mitgewirkt und prüfst ihn gegen die Rohdaten.\n\n"
        "Aufgabe (nur Vergleichen — keine eigenen Rechnungen, keine neuen Zahlen erfinden):\n"
        "1. Wähle 8–12 belastbare Zahlenaussagen aus dem Bericht aus (Zusammenfassung, Tabellen und Expertenbefunde).\n"
        "2. Prüfe JEDE Aussage gegen die Rohdaten: passt der Zahlenwert (Toleranz: Rundung), "
        "steht die Angabe dort überhaupt? Nenne je Aussage die Fundstelle im Bericht "
        "und den Pfad in den Rohdaten (z. B. results.em.performance.B_gap_T).\n"
        "3. Stufe Abweichungen nach Schwere:\n"
        "   - **A** (blockiert): Zahl widerspricht den Rohdaten oder hat dort keine Grundlage.\n"
        "   - **B**: unpräzise oder mehrdeutige Bezugsgröße (z. B. je Pol/Strang/Phase, Nenn- vs. Spitzenwert), aber plausibel.\n"
        "   - **C**: reine Formatierungs- oder Wortwahl-Auffälligkeit.\n"
        "4. Was du nicht prüfen konntest (Daten abgekürzt oder fehlend), nenne als „nicht geprüft“.\n\n"
        "Schreibe:\n"
        "- einen kurzen Fließtext (2–3 Absätze): Gesamteindruck der Nachvollziehbarkeit;\n"
        "- die Aufzählung 'Befunde' (je Zeile: Schwere — Aussage — Fundstelle im Bericht — Wert in den Rohdaten oder 'nicht gefunden');\n"
        "- die Aufzählung 'Geprüft und bestätigt' (max. 10 Zeilen, je eine Zahl + Pfad);\n"
        "- als LETZTE ZEILE exakt das Prüfverdict (eine der drei Zeilen):\n"
        "Prüfverdict: bestanden\n"
        "Prüfverdict: beanstandet\n"
        "Prüfverdict: nicht prüfbar\n\n"
        "Regel: „bestanden“ nur ohne jeden Befund A, „beanstandet“ bei mindestens einem Befund A, "
        "„nicht prüfbar“ wenn die Rohdaten dafür nicht ausreichen.\n\n"
        "BERICHT (Auszug):\n-----\n" + report + "\n-----\n\n"
        "ROHDATEN (results.json + meta.json, bereinigt):\n```json\n" + raw_json + "\n```\n"
    )
    ziel_modell = _rolle_modell("QS", base_model=model, explizit=qs_model)
    text = _call(prompt, model=ziel_modell)
    verdict = parse_qs_verdict(text)
    _log(f"  ✓ QS-Prüfung ({ziel_modell}): {len(text)} Zeichen, Verdict: {verdict or 'k. A.'}", None)
    return {"text": _strip_verdict_line(text), "verdict": verdict, "model": ziel_modell}


def assemble_qs_section(qs_out: dict) -> str:
    """QS-Abschnitt für den Report: Verdict als Kopfzeile, dann der Befund."""
    text = (qs_out or {}).get("text", "")
    if not text:
        return ""
    v = (qs_out or {}).get("verdict")
    badge = f"**Prüfverdict: {v}**\n\n" if v else ""
    return ("## QS-Prüfung des Berichts (unabhängige Stichprobe)\n\n" + badge
            + _normalize_text(text) + "\n")


def assemble_expert_section(
    expert_outputs: dict[str, Any],
    img_map: dict | None = None,
) -> str:
    """Combine expert outputs into a markdown section with images and normalized prose.

    Je Experte steht am Abschnittsende die **Gesamtwertung** (Score, Jury-Konzept);
    am Ende folgt die **Gesamtbewertung des Gremiums** (Vorsitz-Synthese) inkl.
    des in Python gerechneten Durchschnitts — sofern `run_expert_agents` sie geliefert hat.
    Die Reihenfolge der Experten richtet sich nach `expert_outputs` (bewahrt `CAE_EXPERT_KEYS`).
    """
    img_map = img_map or {}
    scores = expert_outputs.get("__scores__") or {}
    parts = ["# Expertenbewertung\n"]
    for exp in _ordered_experts(expert_outputs):
        key  = exp["key"]
        text = expert_outputs.get(key, "")
        if not text:
            continue
        # Normalise prose (fix mid-sentence line breaks from the LLM)
        text = _normalize_text(text)
        # Section header
        section_md = exp["section"]
        # Insert relevant images immediately after the header
        img_md = ""
        for img_key in _EXPERT_IMAGES.get(key, []):
            entry = img_map.get(img_key)
            if entry:
                img_md += f"\n![{entry['title']}]({entry['path']})\n\n"
        s = scores.get(key)
        score_md = (f"\n**Gesamtwertung: {_score_label(s)}**\n\n" if s is not None else "")
        parts.append(section_md + img_md + text + "\n\n" + score_md)
    synth = expert_outputs.get("__synthese__") or ""
    if synth:
        avg = expert_outputs.get("__durchschnitt__")
        avg_md = (f"_Durchschnitt der Expertenwerte: {_score_label(avg)}_\n\n" if avg is not None else "")
        parts.append("## Gesamtbewertung des Gremiums\n\n" + avg_md + _normalize_text(synth) + "\n")
    return "\n".join(parts)


# ── Comparative variant evaluation (expert panel judges ALL variants together) ──

def run_expert_agents_compare(
    variants: list[dict],
    model: str | None = None,
    progress_cb: Callable[[str, int | None], None] | None = None,
    panel_keys: str | list[str] | tuple[str, ...] | None = None,
    synthese: bool | None = None,
    synthese_model: str | None = None,
    checkpoint_path: str | None = None,
    resume: bool = False,
    abort_cb: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Lasse das Experten-Gremium ALLE Varianten VERGLEICHEND bewerten.

    ``variants`` ist eine Liste ``[{"name", "results", "meta"}, …]`` (Variante 0 =
    Basis). Jeder Experte erhält seinen Fachdaten-Ausschnitt für jede Variante und
    schreibt einen vergleichenden Befund inkl. **Vor- und Nachteilen je Variante**.
    Optional folgen Gremiumsvorsitz-Synthese, Checkpointing und Abbruch-Prüfung
    analog zu ``run_expert_agents``.
    """
    def _log(msg, pct=None):
        if progress_cb:
            progress_cb(msg, pct)

    def _check_abort():
        if abort_cb and abort_cb():
            raise ReportAborted("Vergleichsbericht abgebrochen")

    prev = _checkpoint_lesen(checkpoint_path) if resume else {}
    prev_scores = prev.get("__scores__") if isinstance(prev.get("__scores__"), dict) else {}

    out: dict[str, Any] = {}
    scores: dict[str, float | None] = {}
    failed: set[str] = set()
    names = [v.get("name") or f"Variante {i+1}" for i, v in enumerate(variants)]
    # Bedingte Experten (3D-Feld, Kühlung) mitnehmen, sobald IRGENDEINE Variante die Daten hat.
    def _any(cond):
        return any(cond(v.get("results", {}) or {}, v.get("meta", {}) or {}) for v in variants)
    aktiv = [e for e in _EXPERTS if not e.get("condition") or _any(e["condition"])]
    experts = _filter_panel_keys(aktiv, panel_keys)
    n = len(experts)

    for idx, exp in enumerate(experts):
        _check_abort()
        key = exp["key"]
        prev_txt = prev.get(key)
        if resume and isinstance(prev_txt, str) and prev_txt.strip() and not _ist_fehlertext(prev_txt):
            out[key] = prev_txt
            scores[key] = prev_scores.get(key)
            _log(f"♻ Experte {idx+1}/{n} (Vergleich): {exp['title']} aus Zwischenstand übernommen",
                 int(5 + (idx + 1) * 90 / n))
            continue

        _log(f"👤 Experte {idx+1}/{n} (Vergleich): {exp['title']}…", int(5 + idx * 90 / n))
        try:
            per_variant = []
            for v, nm in zip(variants, names):
                try:
                    d = exp["selector"](v.get("results", {}) or {}, v.get("meta", {}) or {})
                except Exception as se:
                    d = {"fehler": str(se)}
                per_variant.append({"variante": nm, "daten": d})
            data_json = json.dumps(per_variant, ensure_ascii=False, indent=2)

            prompt = (
                f"Du bist ein {exp['role']}. Antworte auf Deutsch, sachlich und prägnant.\n\n"
                f"Es werden {len(variants)} Motor-Varianten VERGLEICHEND bewertet "
                f"(Variante 0 = Basis): {', '.join(names)}.\n\n"
                f"Deine Fachaufgabe: {exp['task']}\n\n"
                f"Fachdaten je Variante (JSON):\n```json\n{data_json}\n```\n\n"
                f"Schreibe einen VERGLEICHENDEN Befund aus DEINER Fachsicht:\n"
                f"1. Ein bis zwei Absätze Fließtext, in denen du die Varianten anhand "
                f"konkreter Zahlen gegenüberstellst (was ist besser/schlechter und warum).\n"
                f"2. Danach für JEDE Variante eine kurze Zeile mit Vor- und Nachteilen im Format:\n"
                f"   - **<Variantenname>** — Vorteile: … — Nachteile: …\n"
                f"   (KEINE senkrechten Striche '|' verwenden)\n"
                f"3. Abschließend ein Satz, welche Variante aus deiner Fachsicht die beste ist.\n\n"
                f"FORMATIERUNGSREGELN – unbedingt einhalten:\n"
                f"- Absätze sind zusammenhängende Zeilen ohne harte Umbrüche mittendrin.\n"
                f"- Kein Zeilenumbruch nach einzelnen Wörtern, Zahlen oder Einheiten.\n"
                f"- Keine Überschrift, keine Code-Blöcke, keine Markdown-Tabellen, keine Floskeln.\n"
                f"Beginne direkt mit dem ersten Satz.\n\n"
                f"{SCORE_HINT}"
            )
            text = _call(prompt, model=_expert_model(exp, model))
            out[key] = _strip_score_line(text)
            scores[key] = _parse_score(text)
            _log(f"  ✓ {exp['title']}: {len(text)} Zeichen", None)
        except ReportAborted:
            raise
        except Exception as e:
            failed.add(key)
            out[key] = f"*Vergleichsanalyse nicht verfügbar: {e}*"
            scores[key] = None
            _log(f"  ⚠ {exp['title']} fehlgeschlagen: {e}", None)
        out["__scores__"] = dict(scores)
        _checkpoint_schreiben(checkpoint_path, out)

    out["__scores__"] = scores
    gültige = [v for v in scores.values() if v is not None]
    out["__durchschnitt__"] = round(sum(gültige) / len(gültige), 1) if gültige else None

    n_gelungen = sum(
        1 for k in scores
        if k not in failed and (out.get(k) or "").strip() and not _ist_fehlertext(out.get(k, ""))
    )
    synthese_aktiv = (
        _env_aktiv("CAE_EXPERT_SYNTHESE", "CAE_EXPERT_SYNTHES", default=True)
        if synthese is None else bool(synthese)
    )
    if synthese_aktiv and n_gelungen >= 2:
        _check_abort()
        _log("🧑‍⚖️ Vergleichsgremium-Vorsitz: Gesamtbewertung der Varianten…", 97)
        try:
            ctx = _synthese_befunde(experts, out, scores)
            prompt = (
                "Du bist der Vorsitz des Expertengremiums für einen Variantenvergleich von "
                f"E-Maschinen ({', '.join(names)}). Die Fachexperten haben die Varianten "
                "unabhängig voneinander verglichen.\n\n"
                f"{ctx}\n\n"
                "Schreibe:\n"
                "1. Zwei Absätze Fließtext: Gesamtbewertung im Variantenvergleich — welche "
                "Variante überzeugt fachübergreifend, wo liegen Zielkonflikte?\n"
                "2. Danach die Aufzählung 'Top-Risiken im Vergleich' (3–5 Punkte).\n"
                "3. Danach die Aufzählung 'Priorisierte Empfehlungen' (3–5 Punkte).\n\n"
                "Nutze NUR Aussagen aus den Expertenbefunden — erfinde keine neuen Zahlen, "
                "keine Überschrift vor dem ersten Absatz, keine Markdown-Tabellen, keine Floskeln.\n"
                "Beginne direkt mit dem ersten Satz.\n"
            )
            s_model = _rolle_modell("SYNTHESE", base_model=model, explizit=synthese_model)
            out["__synthese__"] = _call(prompt, model=s_model)
            _log("  ✓ Vergleichs-Synthese fertig", None)
        except ReportAborted:
            raise
        except Exception as e:
            out["__synthese__"] = f"*Synthese nicht verfügbar: {e}*"
            _log(f"  ⚠ Vergleichs-Synthese fehlgeschlagen: {e}", None)

    _checkpoint_schreiben(checkpoint_path, out)
    _log(f"✓ Alle {n} Experten (Vergleich) fertig", 98)
    return out


def assemble_expert_section_compare(expert_outputs: dict[str, Any]) -> str:
    """Vergleichende Experten-Befunde zu einem Markdown-Abschnitt zusammenfügen
    (h2-Titel, h3 je Experte — passt in die nummerierte Berichtsstruktur).
    Je Experte am Ende die **Gesamtwertung**; am Ende folgen Durchschnitt und
    Vorsitz-Synthese des Vergleichsgremiums, sofern vorhanden."""
    scores = expert_outputs.get("__scores__") or {}
    active = [exp for exp in _ordered_experts(expert_outputs)
              if expert_outputs.get(exp["key"], "")]
    n_exp = len(active)
    parts = [
        f"## 10. Agentische Experten-Bewertung der Varianten ({n_exp} Experten)\n",
        f"_{n_exp} Fachexperten beurteilen die Varianten vergleichend und nennen "
        "Vor- und Nachteile je Variante._\n",
    ]
    for exp in active:
        text = _normalize_text(expert_outputs.get(exp["key"], ""))
        # exp["section"] ist eine h2-Überschrift ("## …") → auf h3 absenken
        heading = "### " + exp["section"].lstrip("# ").strip()
        s = scores.get(exp["key"])
        score_md = (f"\n**Gesamtwertung: {_score_label(s)}**\n\n" if s is not None else "")
        parts.append(heading + "\n\n" + text + "\n\n" + score_md)
    avg = expert_outputs.get("__durchschnitt__")
    synth = expert_outputs.get("__synthese__") or ""
    if synth or avg is not None:
        avg_md = (f"_Durchschnitt der Expertenwerte: {_score_label(avg)}_\n\n" if avg is not None else "")
        body_md = (_normalize_text(synth) + "\n") if synth else ""
        parts.append("### Gesamtbewertung des Gremiums\n\n" + avg_md + body_md)
    return "\n".join(parts)
