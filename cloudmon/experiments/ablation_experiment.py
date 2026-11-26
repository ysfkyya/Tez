"""
Ablasyon deneyi: Log özelliklerinin kapasite tahminine katkısı.

İki özellik uzayı, ana pipeline ile BİREBİR AYNI seçim prosedürüyle karşılaştırılır
(fold içi Pearson seçimi, aynı model ızgarası, TimeSeriesSplit CV, gap = h):

  • Temel   : yalnızca metrik + zaman özellikleri
  • Hibrit  : metrik + zaman + log özellikleri (sistemin kullandığı uzay)

Her uzayda seçilen kurulum tüm eğitim kümesiyle eğitilip test kümesinde
değerlendirilir. İki tahmin arasındaki fark Diebold–Mariano testi (HLN
düzeltmeli) ile sınanır. Karar ölçütü önce CV RMSE'dir (test seçimde
kullanılmaz); test sonuçları raporlama içindir.

Çıktılar (results/ablation/): results.csv, cv_grid_<uzay>.csv

Çalıştırma: venv/bin/python experiments/ablation_experiment.py
"""

import os
import sys
import json
import time
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from config import RAW_DIR, RESULTS_DIR, CAPACITY_TARGETS, FORECAST_HORIZONS
from src.preprocessing.feature_engineering import build_feature_matrix, prepare_capacity_dataset
from src.preprocessing.feature_selection import feature_category
from src.models.capacity_predictor import cv_select_scenario, fit_predict
from src.models.evaluation import point_metrics, mase_scale, diebold_mariano

OUT_DIR = os.path.join(RESULTS_DIR, "ablation")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    m = pd.read_csv(os.path.join(RAW_DIR, "metrics.csv"), parse_dates=["timestamp"])
    l = pd.read_csv(os.path.join(RAW_DIR, "log_features.csv"), parse_dates=["timestamp"])
    datasets = prepare_capacity_dataset(build_feature_matrix(m, l))

    rows, grids = [], {"temel": [], "hibrit": []}
    for h in FORECAST_HORIZONS:
        for col in CAPACITY_TARGETS:
            key = f"{col}_{h}h"
            ds = datasets[key]
            names = list(ds["feature_names"])
            X, y = ds["X_train"].astype(float), ds["y_train"].astype(float)
            X_te, y_te = ds["X_test"].astype(float), ds["y_test"].astype(float)
            scale = mase_scale(ds["y_now_train"], y)
            preds = {}
            for space in ["temel", "hibrit"]:
                keep = [i for i, n in enumerate(names)
                        if space == "hibrit" or feature_category(n) != "log"]
                sub_names = [names[i] for i in keep]
                t0 = time.time()
                grid, best = cv_select_scenario(X[:, keep], y, sub_names, h, scen=key)
                grids[space].append(grid.assign(space=space))
                pred, _, feats = fit_predict(best.model, json.loads(best.params), best.k_eff,
                                             X[:, keep], y, X_te[:, keep], sub_names)
                preds[space] = pred
                met = point_metrics(y_te, pred, scale)
                n_log = sum(feature_category(f) == "log" for f in feats)
                rows.append({"scenario": key, "space": space, "n_candidates": len(sub_names),
                             "model": best.model, "k": int(best.k_eff), "params": best.params,
                             "n_log_selected": n_log, "cv_rmse": round(best.cv_rmse, 4),
                             **{k: round(v, 4) for k, v in met.items()}})
                print(f"[{key} | {space:6s}] {best.model:17s} k={int(best.k_eff):3d} "
                      f"(log={n_log:3d})  CV-RMSE={best.cv_rmse:.3f}  test R²={met['R2']:.4f}  "
                      f"RMSE={met['RMSE']:.3f}  ({time.time() - t0:.0f}s)", flush=True)
            dm = diebold_mariano(y_te, preds["hibrit"], preds["temel"], h)
            rows[-1].update({"DM_hibrit_vs_temel": round(dm["DM"], 3), "p": dm["p"],
                             "ozdes_tahmin": bool(dm.get("identical", False))})
            print(f"    DM (hibrit − temel) = {dm['DM']:.3f}, p = {dm['p']:.3g}", flush=True)

    res = pd.DataFrame(rows)
    res.to_csv(os.path.join(OUT_DIR, "results.csv"), index=False)
    for space, g in grids.items():
        pd.concat(g).drop(columns="k").rename(columns={"k_eff": "k"}).to_csv(
            os.path.join(OUT_DIR, f"cv_grid_{space}.csv"), index=False)
    print(res.to_string(index=False))


if __name__ == "__main__":
    main()
