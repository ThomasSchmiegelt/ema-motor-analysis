"""Inferenzdienst des Surrogats — Flask auf :5300.

Eigenständiger lokaler HTTP-Dienst neben `pikogk` (:5266) und Ollama (:11434); der
`cae_orchestrator` spricht ihn per `urllib.request` an (`ema_surrogate.py`). Kein
Auth/TLS — bewusst, wie überall in diesem Monorepo (lokaler PoC-Scope).

Stufe 1 (`/predict/fdm`) nutzt den trainierten 2D-FDM-Checkpoint (`fdm_v2/fdm.mdlus`
bzw. per `SURROGATE_FDM_CKPT` wählbar) mit der **geteilten** Rasterisierung aus
`data/encode2d.py` und `ema_analysis._sample_airgap`. Jede Antwort trägt ausdrücklich
`"surrogate": true` und die gemessenen Checkpoint-Metriken — eine Vorhersage ist
keine Löser-Rechnung.
"""

import json
import os
import sys
import threading
import time

import numpy as np
from flask import Flask, jsonify, request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA_DIR = os.path.join(ROOT, "data")
MODELS_DIR = os.path.join(ROOT, "models")
TRAIN_DIR = os.path.join(ROOT, "train")
CHECKPOINTS = os.path.join(ROOT, "checkpoints")

for _p in (DATA_DIR, MODELS_DIR, TRAIN_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Modell-Registry: Stufe → Checkpoint-Datei. Existiert die Datei nicht, ist die Stufe
# nicht verfügbar und die Route antwortet 503 statt zu raten.
STAGES = {
    "fdm":  os.environ.get("SURROGATE_FDM_CKPT", os.path.join("fdm_v2", "fdm.mdlus")),
    "em3d": os.path.join("em3d", "em3d.mdlus"),  # Stufe 2/3 — 3D-Elmer (offen)
}

app = Flask(__name__)

_MODEL_CACHE: dict[str, tuple] = {}
_MODEL_LOCK = threading.Lock()


def _checkpoint(stage: str) -> str | None:
    """Pfad des Checkpoints, oder None wenn (noch) keiner da ist."""
    name = STAGES.get(stage)
    if not name:
        return None
    path = name if os.path.isabs(name) else os.path.join(CHECKPOINTS, name)
    return path if os.path.exists(path) else None


def _load_meta(cp: str) -> dict:
    mp = os.path.join(os.path.dirname(cp), "fdm.meta.json")
    if not os.path.isfile(mp):
        return {}
    try:
        with open(mp, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _load_fdm_model(cp: str):
    """Lädt den Checkpoint einmalig in den Cache (GPU falls verfügbar)."""
    with _MODEL_LOCK:
        if cp in _MODEL_CACHE:
            return _MODEL_CACHE[cp]
        import torch
        from physicsnemo import Module

        device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.bfloat16 if device == "cuda" else torch.float32
        model = Module.from_checkpoint(cp).to(device).eval()
        meta = _load_meta(cp)
        _MODEL_CACHE[cp] = (model, device, dtype, meta)
        return _MODEL_CACHE[cp]


def _device_info() -> dict:
    try:
        import torch
    except Exception as e:                                  # pragma: no cover
        return {"torch": None, "device": None, "error": str(e)[:200]}
    cuda = torch.cuda.is_available()
    return {
        "torch":  torch.__version__,
        "device": torch.cuda.get_device_name(0) if cuda else "cpu",
        "cuda":   cuda,
    }


def _version_info() -> dict:
    try:
        import physicsnemo
        pn = getattr(physicsnemo, "__version__", "?")
    except Exception as e:                                  # pragma: no cover
        pn = f"nicht importierbar: {str(e)[:80]}"
    return {"physicsnemo": pn}


@app.get("/health")
def health():
    """Zustand des Dienstes: welche Stufen bedienbar sind, auf welchem Gerät."""
    models = {}
    for stage in STAGES:
        cp = _checkpoint(stage)
        meta = _load_meta(cp) if (cp and stage == "fdm") else {}
        models[stage] = {
            "available": cp is not None,
            "checkpoint": os.path.relpath(cp, CHECKPOINTS) if cp else None,
            "epoch": meta.get("epoch"),
            "metrics": meta.get("metrics"),
            "trained_at": (__import__("datetime").datetime.fromtimestamp(
                os.path.getmtime(cp)).isoformat(timespec="seconds") if cp else None),
        }
    return jsonify({
        "status": "ok",
        "service": "physics_surrogate",
        "models": models,
        **_device_info(),
        **_version_info(),
    })


@app.post("/predict/fdm")
def predict_fdm():
    """Stufe 1 — 2D-FDM-Luftspaltvorhersage (Muster + analytische Kalibrierung).

    Erwartet JSON:
      {
        "geom": { ... },                 # Pflicht: Motorgeometrie (wie ema_analysis)
        "iq": 0.0, "id": 0.0,            # Optional: dq-Strom [A]
        "rotor_angle": 0.0,              # Optional: Rotorwinkel [deg]
        "include_field": false           # Optional: A-Muster stark heruntergesampelt (64x64)
      }
    """
    cp = _checkpoint("fdm")
    if not cp:
        return jsonify({
            "error": "Stufe 1 (2D-FDM) ist noch nicht trainiert — kein Checkpoint "
                     f"({os.path.join('checkpoints', STAGES['fdm'])}).",
        }), 503

    body = request.get_json(silent=True) or {}
    geom = body.get("geom")
    if not isinstance(geom, dict) or not geom.get("statorOD") or not geom.get("statorID"):
        return jsonify({"error": "JSON mit 'geom' (inkl. statorOD, statorID) erforderlich."}), 400

    iq = float(body.get("iq") or 0.0)
    id_ = float(body.get("id") or 0.0)
    rotor_angle = float(body.get("rotor_angle") or 0.0)
    include_field = bool(body.get("include_field", False))

    import torch
    import encode2d
    import ema_analysis as ea

    t0 = time.perf_counter()
    model, device, dtype, meta = _load_fdm_model(cp)
    n_grid = int(meta.get("grid") or 512)

    enc = encode2d.encode_geom(geom, n_grid, rotor_angle=rotor_angle, iq=iq, id_=id_)
    mu_arr = encode2d.mu_from_mat(enc["mat"])
    sc = encode2d.scale_px_per_mm(geom, n_grid)
    ctr = (n_grid - 1) / 2.0

    def _infer(x_np: np.ndarray) -> np.ndarray:
        x_t = torch.from_numpy(x_np[None]).to(device)
        with torch.no_grad(), torch.autocast(device, dtype=dtype, enabled=dtype != torch.float32):
            y_t = model(x_t)
        if device == "cuda":
            torch.cuda.synchronize()
        return y_t[0, 0].float().cpu().numpy()

    def _airgap_cal(a_pat: np.ndarray, b_target_t: float | None):
        br, bt, *_ = ea._sample_airgap(a_pat, geom, sc, ctr, n_grid, mu=mu_arr)
        br = np.asarray(br, dtype=float)
        bt = np.asarray(bt, dtype=float)
        pk = float(np.max(np.abs(br)))
        if b_target_t is not None and pk > 1e-30:
            sf = float(b_target_t) / pk
            br, bt = br * sf, bt * sf
        return br, bt

    x_mag, _alpha_m = enc["magnet"]
    a_mag = _infer(x_mag)
    try:
        b_mag_t = float(ea._analytical_Bgap(geom))
    except Exception:
        b_mag_t = None
    br_m, bt_m = _airgap_cal(a_mag, b_mag_t)

    br_s = bt_s = None
    if enc["stator"] is not None:
        x_st, _alpha_s = enc["stator"]
        a_st = _infer(x_st)
        try:
            i_pk = float(np.hypot(iq, id_))
            b_st_t = float(ea._analytical_Barm(geom, i_pk))
        except Exception:
            b_st_t = None
        br_s, bt_s = _airgap_cal(a_st, b_st_t)

    total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    n_pts = len(br_m)
    theta_deg = [round(360.0 * k / n_pts, 3) for k in range(n_pts)]

    resp = {
        "ok": True,
        "surrogate": True,
        "disclaimer": (
            "Surrogat-Vorhersage (2D-FDM-Muster, analytisch kalibriert) — "
            "KEIN Ersatz fuer einen echten Löserlauf (FDM/Elmer)."
        ),
        "stage": "fdm",
        "checkpoint": os.path.relpath(cp, CHECKPOINTS),
        "epoch": meta.get("epoch"),
        "metrics_meta": meta.get("metrics"),
        "device": device,
        "grid": n_grid,
        "latency_ms": total_ms,
        "B_gap_analytical_T": round(b_mag_t, 4) if b_mag_t is not None else None,
        "theta_deg": theta_deg,
        "Br_magnet_T": [round(float(v), 5) for v in br_m],
        "Bt_magnet_T": [round(float(v), 5) for v in bt_m],
        "has_stator_source": br_s is not None,
    }
    if br_s is not None and bt_s is not None:
        resp["Br_stator_T"] = [round(float(v), 5) for v in br_s]
        resp["Bt_stator_T"] = [round(float(v), 5) for v in bt_s]
        resp["Br_total_T"] = [round(float(a + b), 5) for a, b in zip(br_m, br_s)]
        resp["Bt_total_T"] = [round(float(a + b), 5) for a, b in zip(bt_m, bt_s)]
    if include_field:
        step = max(1, n_grid // 64)
        resp["A_magnet_pattern_64"] = np.round(a_mag[::step, ::step], 4).tolist()
    return jsonify(resp)


@app.post("/predict/em3d")
def predict_em3d():
    """Stufe 2/3 — 3D-Feld. Implementierung folgt in AP2.3."""
    return jsonify({
        "error": "Stufe 2 (3D-Elmer) ist noch nicht trainiert — kein Checkpoint "
                 f"({os.path.join('checkpoints', STAGES['em3d'])}). Siehe AP2.2/AP2.3.",
    }), 503


if __name__ == "__main__":
    os.makedirs(CHECKPOINTS, exist_ok=True)
    # threaded=False: die Inferenz läuft auf EINER GPU; parallele Requests würden sich
    # nur den VRAM zerlegen. Serielle Abarbeitung wie im pikogk-Worker.
    app.run(host="127.0.0.1", port=5300, threaded=False)
