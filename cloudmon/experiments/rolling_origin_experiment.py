"""
Kayan başlangıçlı (rolling-origin) değerlendirme — Tashman (2000).

Tek bir eğitim/test ayrımına bağlı sonuçların kararlılığını sınamak için,
ana pipeline'da CV ile seçilen kurulum (model, k, hiperparametreler) sabit
tutularak test dönemi aylık başlangıçlara bölünür:

  Başlangıç   Eğitim (genişleyen)          Değerlendirme
  2026-04-01  2025-01 … 2026-03            Nisan 2026
  2026-05-01  2025-01 … 2026-04            Mayıs 2026
  2026-06-01  2025-01 … 2026-05            Haziran 2026

Her başlangıçta eğitim kümesi arındırılır (hedef zamanı < başlangıç), filtre
sıralaması yeniden hesaplanır ve model yeniden eğitilir. Ayrıca her ay için
kapasite genişletmesinin değerlendirme penceresine düşüp düşmediği raporlanır.

Girdi : results/reports/capacity_summary.csv (main.py çıktısı)
Çıktı : results/rolling_origin/results.csv

Çalıştırma: venv/bin/python experiments/rolling_origin_experiment.py
"""

import os
import sys
import json
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from config import RAW_DIR, RESULTS_DIR, CAPACITY_TARGETS, FORECAST_HORIZONS
from src.preprocessing.feature_engineering import build_feature_matrix, _CAPACITY_RAW_COLS
from src.models.capacity_predictor import fit_predict, _CAPACITY_TOTAL_COL
from src.models.evaluation import point_metrics, diebold_mariano

OUT_DIR = os.path.join(RESULTS_DIR, "rolling_origin")
ORIGINS = ["2026-04-01", "2026-05-01", "2026-06-01", "2026-07-01"]


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    summ = pd.read_csv(os.path.join(RESULTS_DIR, "reports", "capacity_summary.csv"))
    m = pd.read_csv(os.path.join(RAW_DIR, "metrics.csv"), parse_dates=["timestamp"])
    l = pd.read_csv(os.path.join(RAW_DIR, "log_features.csv"), parse_dates=["timestamp"])
    fdf = build_feature_matrix(m, l)

    targets = {f"{c}_future_{h}h": fdf[c].shift(-h) for h in FORECAST_HORIZONS for c in CAPACITY_TARGETS}
    excluded = set(CAPACITY_TARGETS) | set(_CAPACITY_RAW_COLS)
    names = [c for c in fdf.columns if c not in excluded]
    fdf = fdf.dropna(subset=names)

    rows = []
    for _, r in summ.iterrows():
        col, h = r.kaynak, int(r.ufuk_h)
        y_all = targets[f"{col}_future_{h}h"].loc[fdf.index]
        params = json.loads(r.params)
        for o0, o1 in zip(ORIGINS[:-1], ORIGINS[1:]):
            o0, o1 = pd.Timestamp(o0), pd.Timestamp(o1)
            tgt_t = fdf.index + pd.Timedelta(hours=h)
            tr = (tgt_t < o0) & y_all.notna().values
            te = (fdf.index >= o0) & (fdf.index < o1) & y_all.notna().values
            X, y = fdf.loc[tr, names].values.astype(float), y_all[tr].values
            X_te, y_te = fdf.loc[te, names].values.astype(float), y_all[te].values
            pred, _, _ = fit_predict(r.model, params, r.k, X, y, X_te, names)
            naive = fdf.loc[te, col].values
            met, nmet = point_metrics(y_te, pred), point_metrics(y_te, naive)
            dm = diebold_mariano(y_te, pred, naive, h)
            tot = m.set_index("timestamp")[_CAPACITY_TOTAL_COL[col]]
            win = tot[(tot.index >= o0) & (tot.index < o1 + pd.Timedelta(hours=h))]
            expansion = bool(win.nunique() > 1)
            rows.append({"scenario": r.senaryo, "model": r.model, "origin": o0.date(),
                         "n_train": int(tr.sum()), "n_eval": int(te.sum()),
                         "expansion_in_window": expansion,
                         "R2": round(met["R2"], 4), "RMSE": round(met["RMSE"], 4),
                         "MAE": round(met["MAE"], 4),
                         "naive_R2": round(nmet["R2"], 4), "naive_RMSE": round(nmet["RMSE"], 4),
                         "DM": round(dm["DM"], 3), "p": dm["p"]})
            print(rows[-1], flush=True)

    res = pd.DataFrame(rows)
    res.to_csv(os.path.join(OUT_DIR, "results.csv"), index=False)
    agg = res.groupby("scenario").agg(R2_mean=("R2", "mean"), R2_std=("R2", "std"),
                                      RMSE_mean=("RMSE", "mean"), RMSE_std=("RMSE", "std"),
                                      naive_RMSE_mean=("naive_RMSE", "mean"),
                                      wins_vs_naive=("RMSE", lambda s: int((s.values < res.loc[s.index, "naive_RMSE"].values).sum())))
    agg.round(4).to_csv(os.path.join(OUT_DIR, "summary.csv"))
    print(agg.round(4).to_string())


if __name__ == "__main__":
    main()
