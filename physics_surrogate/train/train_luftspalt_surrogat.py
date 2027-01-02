#!/usr/bin/env python3
"""
Trainiert das kompakte Residual-MLP-Surrogat auf luftspalt_mikro_doe.csv (Block 4).
- Gruppen-Split nach CFD-Lauf (16 Train / 4 komplett ungesehene Val — kein Data Leakage!).
- Physik-Encoding: log1p(P_wind), log1p(dp), sigmoid(eta_durchbruch).
- Monotonie-Pruefung ueber Drehzahl & Sperrluft.
- Speichert Checkpoint + Validierungs-Parity-Plot.
"""

import argparse
import csv
import json
import math
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn


class ResidualBlock(nn.Module):
    def __init__(self, dim: int):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(dim, dim),
            nn.SiLU(),
            nn.Linear(dim, dim),
        )
        self.act = nn.SiLU()

    def forward(self, x):
        return self.act(x + self.net(x))


class LuftspaltResidualMLP(nn.Module):
    def __init__(self, in_dim: int = 4, hidden: int = 64):
        super().__init__()
        self.inp = nn.Sequential(nn.Linear(in_dim, hidden), nn.SiLU())
        self.b1 = ResidualBlock(hidden)
        self.b2 = ResidualBlock(hidden)
        self.b3 = ResidualBlock(hidden)
        self.out = nn.Linear(hidden, 3)

    def forward(self, x):
        h = self.inp(x)
        h = self.b1(h)
        h = self.b2(h)
        h = self.b3(h)
        raw = self.out(h)
        # Physik-Encoding: log1p(P_wind) >= 0, log1p(dp) >= 0, eta_durchbruch in [0, 1]
        p_log = nn.functional.softplus(raw[:, 0:1])
        dp_log = nn.functional.softplus(raw[:, 1:2])
        eta_d = torch.sigmoid(raw[:, 2:3])
        return torch.cat([p_log, dp_log, eta_d], dim=1)


def encode_x(rpm, spalt_mm, u_axial_ms, d_drop_um):
    return np.stack([
        rpm / 20000.0,
        spalt_mm / 2.0,
        u_axial_ms / 12.0,
        np.log10(np.maximum(d_drop_um, 1.0)) / 3.5,
    ], axis=1).astype(np.float32)


def r2_score(y_true, y_pred):
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    return 1.0 - ss_res / max(ss_tot, 1e-12)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="/home/cae/cae_projekte/hermes/ai-workspace/physics_surrogate/data/luftspalt_mikro_doe.csv")
    ap.add_argument("--out-ckpt", default="/home/cae/cae_projekte/hermes/ai-workspace/physics_surrogate/checkpoints/luftspalt_mikro_mlp.pt")
    ap.add_argument("--out-plot", default="/home/cae/cae_projekte/20261230_113128/charts/sperrluft_surrogat_validierung.png")
    ap.add_argument("--epochs", type=int, default=1800)
    ap.add_argument("--seed", type=int, default=20270102)
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    rows = list(csv.DictReader(Path(args.csv).open("r", encoding="utf-8")))
    run_ids = np.array([int(r["run_id"]) for r in rows])
    rpm = np.array([float(r["rpm"]) for r in rows])
    spalt = np.array([float(r["spalt_mm"]) for r in rows])
    uax = np.array([float(r["u_axial_ms"]) for r in rows])
    d_um = np.array([float(r["d_drop_um"]) for r in rows])
    p_w = np.array([float(r["p_wind_cfd_W"]) for r in rows])
    dp_mbar = np.array([float(r["dp_sperrluft_mbar"]) for r in rows])
    eta_d = np.array([float(r["eta_durchbruch"]) for r in rows])

    X = encode_x(rpm, spalt, uax, d_um)
    Y = np.stack([
        np.log1p(np.maximum(p_w, 0.0)),
        np.log1p(np.maximum(dp_mbar, 0.0)),
        np.clip(eta_d, 0.0, 1.0),
    ], axis=1).astype(np.float32)

    # Gruppen-Split nach CFD-Lauf (16 Train / 4 ungesehene Val)
    uniq_runs = sorted(set(run_ids.tolist()))
    rng = np.random.default_rng(args.seed)
    perm_runs = list(uniq_runs)
    # 4 zufaellige aus dem Inneren (nicht alle Eckpunkte) als Val waehlen
    inner = [r for r in perm_runs if r >= 4]
    rng.shuffle(inner)
    val_runs = set(inner[:4])
    val_mask = np.isin(run_ids, list(val_runs))
    tr_mask = ~val_mask

    X_tr = torch.from_numpy(X[tr_mask]).to(device)
    Y_tr = torch.from_numpy(Y[tr_mask]).to(device)
    X_va = torch.from_numpy(X[val_mask]).to(device)
    Y_va = torch.from_numpy(Y[val_mask]).to(device)

    model = LuftspaltResidualMLP().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=3e-3, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs)
    loss_fn = nn.MSELoss()

    for ep in range(args.epochs):
        model.train()
        opt.zero_grad()
        pred = model(X_tr)
        # Leicht hoeheres Gewicht auf P_wind und eta_durchbruch
        w_loss = torch.tensor([1.0, 1.0, 3.0], device=device)
        loss = torch.mean(w_loss * (pred - Y_tr) ** 2)
        loss.backward()
        opt.step()
        sched.step()

    model.eval()
    with torch.no_grad():
        pred_va = model(X_va).cpu().numpy()
        # Inference-Zeit pro Betriebspunkt messen
        sample = X_va[:1]
        for _ in range(20):
            _ = model(sample)
        if device.type == "cuda":
            torch.cuda.synchronize()
        t0 = time.perf_counter()
        n_rep = 200
        for _ in range(n_rep):
            _ = model(sample)
        if device.type == "cuda":
            torch.cuda.synchronize()
        infer_ms = (time.perf_counter() - t0) * 1000.0 / n_rep

    p_true = p_w[val_mask]
    p_pred = np.expm1(pred_va[:, 0])
    dp_true = dp_mbar[val_mask]
    dp_pred = np.expm1(pred_va[:, 1])
    ed_true = eta_d[val_mask]
    ed_pred = pred_va[:, 2]

    metrics = {
        "device": str(device),
        "n_train": int(tr_mask.sum()),
        "n_val": int(val_mask.sum()),
        "val_runs": sorted(list(val_runs)),
        "r2_p_wind": round(r2_score(p_true, p_pred), 4),
        "mae_p_wind_W": round(float(np.mean(np.abs(p_true - p_pred))), 2),
        "r2_dp_mbar": round(r2_score(dp_true, dp_pred), 4),
        "mae_dp_mbar": round(float(np.mean(np.abs(dp_true - dp_pred))), 3),
        "r2_eta_durchbruch": round(r2_score(ed_true, ed_pred), 4),
        "mae_eta_durchbruch": round(float(np.mean(np.abs(ed_true - ed_pred))), 4),
        "infer_ms": round(infer_ms, 4),
    }

    # Monotonie-Pruefung ueber Drehzahl (P_wind steigend) & Sperrluft (eta_durchbruch fallend)
    rpms_g = np.linspace(2000.0, 20000.0, 19)
    uaxs_g = np.linspace(0.0, 12.0, 13)
    mono_viol_p = 0
    mono_tot_p = 0
    mono_viol_e = 0
    mono_tot_e = 0
    with torch.no_grad():
        for sp in (0.8, 1.4, 2.0):
            # P_wind vs rpm
            xg = encode_x(rpms_g, np.full_like(rpms_g, sp), np.full_like(rpms_g, 2.5), np.full_like(rpms_g, 60.0))
            yg = np.expm1(model(torch.from_numpy(xg).to(device)).cpu().numpy()[:, 0])
            diffs = np.diff(yg)
            mono_viol_p += int(np.sum(diffs < -0.02 * np.maximum(yg[:-1], 1.0)))
            mono_tot_p += len(diffs)
            # eta_durchbruch vs u_ax
            xe = encode_x(np.full_like(uaxs_g, 15000.0), np.full_like(uaxs_g, sp), uaxs_g, np.full_like(uaxs_g, 60.0))
            ye = model(torch.from_numpy(xe).to(device)).cpu().numpy()[:, 2]
            diffs_e = np.diff(ye)
            mono_viol_e += int(np.sum(diffs_e > 0.02))
            mono_tot_e += len(diffs_e)

    mono_err_pct = 100.0 * (mono_viol_p + mono_viol_e) / max(mono_tot_p + mono_tot_e, 1)
    metrics["monotonie_fehler_pct"] = round(mono_err_pct, 2)
    metrics["gates"] = {
        "r2_p_wind_ok": metrics["r2_p_wind"] >= 0.95,
        "r2_dp_ok": metrics["r2_dp_mbar"] >= 0.95,
        "r2_eta_ok": metrics["r2_eta_durchbruch"] >= 0.90,
        "infer_lt_1ms": metrics["infer_ms"] < 1.0,
        "monotonie_lt_2pct": metrics["monotonie_fehler_pct"] < 2.0,
    }
    metrics["alle_ok"] = all(metrics["gates"].values())

    ckpt_path = Path(args.out_ckpt)
    ckpt_path.parent.mkdir(parents=True, exist_ok=True)
    torch.save({
        "state_dict": model.state_dict(),
        "in_dim": 4,
        "hidden": 64,
        "metrics": metrics,
        "encoding": "rpm/20000, spalt/2.0, u_ax/12.0, log10(d_um)/3.5",
    }, ckpt_path)

    # Validierungs-Parity-Plot
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axs = plt.subplots(1, 3, figsize=(14.5, 4.8), dpi=140)
    fig.suptitle(f"PyTorch Residual-MLP Validierung (ungesehene CFD-Läufe, Inferenz {metrics['infer_ms']:.3f} ms/Pkt.)", fontsize=12, fontweight="bold")
    specs = [
        (axs[0], p_true, p_pred, "P_wind [W]", f"P_windage (R²={metrics['r2_p_wind']:.3f}, MAE={metrics['mae_p_wind_W']:.1f} W)"),
        (axs[1], dp_true, dp_pred, "Δp [mbar]", f"Sperrluft Δp (R²={metrics['r2_dp_mbar']:.3f}, MAE={metrics['mae_dp_mbar']:.3f} mbar)"),
        (axs[2], ed_true, ed_pred, "η_durchbruch [-]", f"Ölnebel-Durchbruch (R²={metrics['r2_eta_durchbruch']:.3f}, MAE={metrics['mae_eta_durchbruch']:.3f})"),
    ]
    for ax, yt, yp, lbl, title in specs:
        lo = min(float(np.min(yt)), float(np.min(yp)))
        hi = max(float(np.max(yt)), float(np.max(yp)))
        ax.scatter(yt, yp, s=55, alpha=0.85, color="#1f77b4", edgecolors="#0d3b66")
        ax.plot([lo, hi], [lo, hi], "--", color="#d62728", lw=1.6, label="Ideal (y = x)")
        ax.set_xlabel(f"CFD {lbl}"); ax.set_ylabel(f"KI-Surrogat {lbl}")
        ax.set_title(title, fontsize=10); ax.grid(True, alpha=0.3); ax.legend(fontsize=8)
    fig.tight_layout(rect=[0, 0, 1, 0.93])
    out_plot = Path(args.out_plot)
    out_plot.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_plot, dpi=140)
    plt.close(fig)

    print(json.dumps(metrics, indent=2, ensure_ascii=False))
    print(f"[CKPT] {ckpt_path}")
    print(f"[PLOT] {out_plot}")


if __name__ == "__main__":
    main()
